"""The scorer itself needs tests: a broken checker makes every score meaningless."""

import sqlite3

from evals.cases import DEV, TEST, Case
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
