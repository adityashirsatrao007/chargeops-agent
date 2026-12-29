"""Join the shard files from one evaluation: `python -m evals.merge --split test --out F A B`."""

import argparse
import json
from pathlib import Path

from evals.cases import DEV, TEST
from evals.run import summarise


def merge(paths: list[Path], split: str) -> dict:
    rows = {row["id"]: row for path in paths for row in json.loads(path.read_text())["cases"]}
    order = [case.id for case in (DEV if split == "dev" else TEST)]
    missing = [name for name in order if name not in rows]
    if missing:
        raise SystemExit(f"Missing results for: {missing}")
    cases = [rows[name] for name in order]
    return {"summary": summarise(cases, split), "cases": cases}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev", "test"], required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("shards", nargs="+", type=Path)
    args = parser.parse_args()
    report = merge(args.shards, args.split)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["summary"], indent=2))
