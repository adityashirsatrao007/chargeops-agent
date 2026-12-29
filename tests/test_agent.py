"""The agent loop and approval gate, with a scripted model and the real MCP server."""

import sqlite3

import pytest
from langchain_core.messages import AIMessage
from mcp import Client

from chargeops.agent import CUT_OFF, MAX_MODEL_CALLS, ChargeAgent
from chargeops.server import mcp
from tests.conftest import call, scripted

ORDER = {"charger_id": "PUN-3", "kind": "connector_replacement", "reason": "worn connector"}


def agent(*replies):
    return ChargeAgent(llm=scripted(*replies), client=Client(mcp))


def orders(path):
    query = "SELECT charger_id, kind FROM work_orders WHERE order_id > 1"
    return sqlite3.connect(path).execute(query).fetchall()


async def test_reads_run_without_approval(db_path):
    async with agent(call("list_sites"), AIMessage("Four sites.")) as a:
        result = await a.ask("Which sites?", "t")
    assert result["status"] == "done" and result["answer"] == "Four sites."
    assert "Pune Highway Hub" in result["steps"][0]["result"]


async def test_write_waits_then_runs_once_approved(db_path):
    async with agent(call("create_work_order", **ORDER), AIMessage("Done.")) as a:
        paused = await a.ask("Replace the connector on PUN-3", "t")
        assert paused["status"] == "needs_approval"
        assert paused["pending"] == [{"tool": "create_work_order", "args": ORDER}]
        assert orders(db_path) == []
        await a.resume(True, "t")
        assert orders(db_path) == [("PUN-3", "connector_replacement")]
        with pytest.raises(ValueError):  # one approval cannot be used twice
            await a.resume(True, "t")


async def test_rejected_write_never_runs(db_path):
    async with agent(call("create_work_order", **ORDER), AIMessage("Not created.")) as a:
        await a.ask("Replace the connector on PUN-3", "t")
        result = await a.resume(False, "t")
    assert "rejected" in result["steps"][0]["result"]
    assert orders(db_path) == []


async def test_approval_does_not_carry_over_to_the_next_write(db_path):
    second = {**ORDER, "charger_id": "HYD-1"}
    replies = [call("create_work_order", **ORDER), call("create_work_order", **second)]
    async with agent(*replies) as a:
        await a.ask("Replace the connector on both", "t")
        result = await a.resume(True, "t")
    assert result["status"] == "needs_approval"
    assert orders(db_path) == [("PUN-3", "connector_replacement")]


async def test_tool_error_goes_back_to_the_model(db_path):
    async with agent(
        call("get_charger_details", charger_id="PUN-9"), AIMessage("No such charger.")
    ) as a:
        result = await a.ask("PUN-9?", "t")
    assert "Unknown charger" in result["steps"][0]["result"]


async def test_endless_loop_is_stopped(db_path):
    async with agent(*[call("list_sites") for _ in range(MAX_MODEL_CALLS + 1)]) as a:
        result = await a.ask("Loop", "t")
    assert "too many steps" in result["answer"]


async def test_cut_off_reply_is_labelled(db_path):
    reply = AIMessage("The average is", response_metadata={"finish_reason": "length"})
    async with agent(reply) as a:
        result = await a.ask("Average?", "t")
    assert CUT_OFF in result["answer"]
