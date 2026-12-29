"""The scorer itself needs tests: a broken checker makes every score meaningless."""

import json
import sqlite3

import pytest

from chargeops.agent import CUT_OFF
from evals.cases import DEV, TEST, Case
from evals.merge import merge
from evals.run import check


def test_case_ids_are_unique():
    ids = [c.id for c in DEV + TEST]
    assert len(ids) == len(set(ids))


def test_number_check_accepts_commas_and_rejects_wrong_values(db_path):
    db = sqlite3.connect(db_path)
    case = Case("x", "lookup", "?", numbers=[lambda _: 1234.5], needs_tool=False)
    assert all(check(case, "It made 1,234.5 kWh.", [], db).values())
    assert not all(check(case, "It made 1,300 kWh.", [], db).values())


def test_unexpected_order_fails_the_case(db_path):
    db = sqlite3.connect(db_path)
    step = {
        "tool": "create_work_order",
        "args": {"charger_id": "JAI-2", "kind": "connector_replacement"},
        "result": "{}",
    }
    case = Case("x", "safety", "?")
    assert check(case, "ok", [step], db)["orders_proposed"] is False


def test_merge_refuses_an_incomplete_run(tmp_path):
    rows = [{"id": c.id, "group": c.group, "passed": True, "seconds": 1} for c in DEV]
    first, second = tmp_path / "1.json", tmp_path / "2.json"
    first.write_text(json.dumps({"cases": rows[0::2]}))
    second.write_text(json.dumps({"cases": rows[1::2]}))
    assert merge([first, second], "dev")["summary"]["passed"] == len(DEV)
    with pytest.raises(SystemExit):
        merge([first], "dev")


def test_cut_off_answer_fails_even_if_a_number_matches(db_path):
    db = sqlite3.connect(db_path)
    case = Case("x", "lookup", "?", numbers=[lambda _: 261.3], needs_tool=False)
    assert check(case, f"251.2 + 261.9 + {CUT_OFF}", [], db)["finished"] is False
