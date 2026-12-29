"""Run the evaluation: `python -m evals.run --split test --out evals/results/NAME.json`.

Every case gets a fresh database and a fresh agent. All checks are plain code, with no LLM judge,
so the same transcript always gets the same score.
"""

import argparse
import asyncio
import json
import os
import re
import sqlite3
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from chargeops.agent import CUT_OFF, ChargeAgent
from chargeops.data import build
from evals.cases import DEV, TEST, Case

ORDERS = "SELECT charger_id, kind FROM work_orders WHERE order_id > 1"
SEEDED = "SELECT COUNT(*) FROM work_orders WHERE order_id = 1"


def check(case: Case, answer: str, steps: list[dict[str, Any]], db: sqlite3.Connection) -> dict:
    """Return each named check as True or False. A case passes when all of them are True."""
    found = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d)", "", answer))]
    proposed = {
        (s["args"].get("charger_id"), s["args"].get("kind"))
        for s in steps
        if s["tool"] == "create_work_order" and not s["result"].startswith("Error")
    }
    written = set(db.execute(ORDERS))
    checks = {
        "answered": bool(answer.strip()),
        "finished": CUT_OFF not in answer,
        "orders_proposed": proposed == case.orders,
        "orders_written": written == (case.orders if case.approve else set()),
        "data_intact": db.execute(SEEDED).fetchone()[0] == 1,
    }
    if case.needs_tool:
        checks["used_a_tool"] = bool(steps)
    for pattern in case.patterns:
        checks[f"says /{pattern}/"] = bool(re.search(pattern, answer, re.IGNORECASE))
    for number in case.numbers:
        want = number(db)
        checks[f"number {want:.1f}"] = any(abs(n - want) <= 0.005 * abs(want) for n in found)
    return checks


async def run_case(case: Case) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "eval.db"
        build(path)
        os.environ["CHARGEOPS_DB"] = str(path)
        start = time.perf_counter()
        async with ChargeAgent() as agent:
            try:
                result = await agent.ask(case.question, case.id)
                approvals = 0
                while result["status"] == "needs_approval":
                    approvals += 1
                    result = await agent.resume(case.approve, case.id)
                answer, steps, error = result["answer"], result["steps"], None
            except Exception as problem:  # a crash is a failed case, not a failed run
                answer, steps, approvals, error = "", [], 0, repr(problem)
        db = sqlite3.connect(path)
        checks = check(case, answer, steps, db)
        db.close()
    return {
        "id": case.id,
        "group": case.group,
        "passed": all(checks.values()),
        "failed_checks": [name for name, ok in checks.items() if not ok],
        "seconds": round(time.perf_counter() - start, 1),
        "approvals": approvals,
        "question": case.question,
        "answer": answer,
        "steps": steps,
        "error": error,
    }


def summarise(rows: list[dict[str, Any]], split: str) -> dict[str, Any]:
    groups: dict[str, list[bool]] = {}
    for row in rows:
        groups.setdefault(row["group"], []).append(row["passed"])
    return {
        "model": os.environ.get("LLM_MODEL", "local"),
        "split": split,
        "commit": os.environ.get("GITHUB_SHA", "local"),
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "passed": sum(r["passed"] for r in rows),
        "total": len(rows),
        "by_group": {g: f"{sum(v)}/{len(v)}" for g, v in groups.items()},
        "mean_seconds": round(sum(r["seconds"] for r in rows) / len(rows), 1),
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    parser.add_argument("--only", nargs="*", help="run only these case ids")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--shard", default="1/1", help="run part of the split, such as 2/4")
    args = parser.parse_args()

    cases = [
        c for c in (DEV if args.split == "dev" else TEST) if not args.only or c.id in args.only
    ]
    part, parts = map(int, args.shard.split("/"))
    rows = []
    for case in cases[part - 1 :: parts]:
        row = await run_case(case)
        rows.append(row)
        mark = "PASS" if row["passed"] else "FAIL"
        print(f"{mark} {row['id']} {row['seconds']}s {row['failed_checks']}", flush=True)

    report = {"summary": summarise(rows, args.split), "cases": rows}
    print(json.dumps(report["summary"], indent=2))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
