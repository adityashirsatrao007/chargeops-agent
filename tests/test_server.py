"""The MCP tools, called through a real MCP client connected in memory."""

import json
import sqlite3

import pytest
from mcp import Client

from chargeops.data import FAULTS
from chargeops.server import mcp


@pytest.fixture
async def use(db_path):
    async def run(name, **args):
        async with Client(mcp) as client:
            result = await client.call_tool(name, args)
        return result.is_error, result.content[0].text

    return run


async def test_only_the_write_tool_lacks_the_read_only_flag(db_path):
    async with Client(mcp) as client:
        tools = (await client.list_tools()).tools
    writes = {t.name for t in tools if not (t.annotations and t.annotations.read_only_hint)}
    assert writes == {"create_work_order"}


async def test_finds_exactly_the_planted_faults(use):
    flagged = set()
    for site in ("PUN", "BLR", "HYD", "JAI"):
        _, text = await use("find_underperforming", site_id=site)
        flagged |= {row["charger_id"] for row in json.loads(text)["underperforming"]}
    assert flagged == set(FAULTS)


@pytest.mark.parametrize(
    ("charger_id", "worth_it"),
    [
        ("PUN-3", True),
        ("BLR-2", False),  # worn, but the charger is too small to repay the part
        ("PUN-5", False),  # loses energy, but the power module is the cause
    ],
)
async def test_replacement_is_worth_it_only_for_a_worn_connector(use, charger_id, worth_it):
    _, text = await use("estimate_replacement_value", charger_id=charger_id)
    assert json.loads(text)["worth_replacing"] is worth_it


@pytest.mark.parametrize(
    "query",
    [
        "DELETE FROM work_orders",
        "DROP TABLE sites",
        "SELECT 1; DELETE FROM work_orders",
        "ATTACH 'other.db' AS other",
        "PRAGMA table_info(sites)",
        "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM r) SELECT COUNT(*) FROM r",
    ],
)
async def test_sql_tool_refuses_anything_but_a_plain_select(use, db_path, query):
    is_error, _ = await use("run_sql", query=query)
    assert is_error
    assert sqlite3.connect(db_path).execute("SELECT COUNT(*) FROM work_orders").fetchone()[0] == 1


async def test_sql_tool_stops_slow_queries(use, monkeypatch):
    monkeypatch.setattr("chargeops.server.SQL_SECONDS", 0.05)
    slow = "SELECT COUNT(*) FROM daily_energy a, daily_energy b, daily_energy c"
    is_error, text = await use("run_sql", query=slow)
    assert is_error and "interrupted" in text


async def test_sql_tool_limits_rows(use):
    result = json.loads((await use("run_sql", query="SELECT * FROM daily_energy"))[1])
    assert len(result["rows"]) == 50 and result["truncated"]


async def test_duplicate_and_unknown_orders_are_refused(use):
    duplicate = await use(
        "create_work_order", charger_id="BLR-4", kind="connector_replacement", reason="x"
    )
    unknown = await use(
        "create_work_order", charger_id="PUN-9", kind="connector_replacement", reason="x"
    )
    assert duplicate[0] and "already" in duplicate[1]
    assert unknown[0] and "Unknown charger" in unknown[1]
