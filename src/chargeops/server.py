"""MCP server: the tools the agent is allowed to use.

Run it alone with `python -m chargeops.server` (stdio), or set MCP_TRANSPORT=streamable-http.
Any MCP client can use it, not only this project's agent.
"""

import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from chargeops.data import AS_OF, build

DB_PATH = Path(os.environ.get("CHARGEOPS_DB", "chargeops.db"))
MAX_ROWS = 50
SQL_SECONDS = 2.0
PAYBACK_DAYS = 90
UNDERPERFORMING = 0.90  # flag chargers that deliver under 90% of expected energy

READ = ToolAnnotations(readOnlyHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False)

mcp = MCPServer("chargeops", instructions="EV charging station data and work orders.")

LAST_WEEK = """
SELECT a.charger_id, a.site_id, a.rated_kw, a.replacement_cost_inr, s.margin_inr_per_kwh,
       SUM(g.expected_kwh) AS expected, SUM(g.actual_kwh) AS actual
FROM chargers a JOIN sites s USING (site_id) JOIN daily_energy g USING (charger_id)
WHERE g.day > date(?, '-7 days')
GROUP BY a.charger_id
"""


def _connect(readonly: bool = True) -> sqlite3.Connection:
    mode = "ro" if readonly else "rw"
    db = sqlite3.connect(f"file:{DB_PATH}?mode={mode}", uri=True)
    db.row_factory = sqlite3.Row
    return db


def _query(sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    db = _connect()
    try:
        return [dict(row) for row in db.execute(sql, params)]
    finally:
        db.close()


def _last_week(charger_id: str) -> dict[str, Any]:
    rows = [r for r in _query(LAST_WEEK, (AS_OF.isoformat(),)) if r["charger_id"] == charger_id]
    if not rows:
        raise ToolError(f"Unknown charger '{charger_id}'. Charger ids look like PUN-3.")
    return rows[0]


@mcp.tool(annotations=READ)
def list_sites() -> list[dict[str, Any]]:
    """List every charging site with its id, name, state, margin, charger count and total rated kW."""
    return _query(
        "SELECT s.*, COUNT(*) AS chargers, SUM(a.rated_kw) AS total_rated_kw "
        "FROM sites s JOIN chargers a USING (site_id) GROUP BY s.site_id"
    )


@mcp.tool(annotations=READ)
def find_underperforming(site_id: str) -> dict[str, Any]:
    """Find chargers at one site that delivered under 90% of expected energy in the last 7 days.

    Expected energy already accounts for bookings, so a quiet week alone does not flag a charger.
    Use get_charger_details next to find the cause.
    """
    rows = [r for r in _query(LAST_WEEK, (AS_OF.isoformat(),)) if r["site_id"] == site_id]
    if not rows:
        raise ToolError(f"Unknown site '{site_id}'. Call list_sites to see valid ids.")
    flagged = [
        {
            "charger_id": r["charger_id"],
            "percent_of_expected": round(100 * r["actual"] / r["expected"]),
        }
        for r in rows
        if r["actual"] / r["expected"] < UNDERPERFORMING
    ]
    return {"site_id": site_id, "chargers_checked": len(rows), "underperforming": flagged}


@mcp.tool(annotations=READ)
def get_charger_details(charger_id: str) -> dict[str, Any]:
    """Get the evidence for one charger: recent energy, inspection, fault codes, open orders.

    The connector verdict is a technician's judgement and can be wrong when confidence is low.
    """
    week = _last_week(charger_id)
    return {
        "charger_id": charger_id,
        "rated_kw": week["rated_kw"],
        "last_7_days_percent_of_expected": round(100 * week["actual"] / week["expected"]),
        "latest_inspection": _query(
            "SELECT day, connector, confidence, note FROM inspections WHERE charger_id=? "
            "ORDER BY day DESC LIMIT 1",
            (charger_id,),
        ),
        "fault_events": _query(
            "SELECT day, code, message FROM fault_events WHERE charger_id=?", (charger_id,)
        ),
        "open_work_orders": _query(
            "SELECT order_id, kind, created_on FROM work_orders WHERE charger_id=? AND status='open'",
            (charger_id,),
        ),
    }


@mcp.tool(annotations=READ)
def estimate_replacement_value(charger_id: str) -> dict[str, Any]:
    """Estimate whether a new connector pays for itself within 90 days.

    worth_replacing is true only if the last inspection found the connector worn and the energy
    it would recover is worth more than the part. A new connector does not fix a power module.
    """
    week = _last_week(charger_id)
    lost_per_day = max(0.0, (week["expected"] - week["actual"]) / 7)
    recovered = lost_per_day * PAYBACK_DAYS * week["margin_inr_per_kwh"]
    connector = _query(
        "SELECT connector FROM inspections WHERE charger_id=? ORDER BY day DESC LIMIT 1",
        (charger_id,),
    )[0]["connector"]
    return {
        "charger_id": charger_id,
        "connector": connector,
        "lost_kwh_per_day": round(lost_per_day, 1),
        "recovered_inr_in_90_days": round(recovered) if connector == "worn" else 0,
        "replacement_cost_inr": week["replacement_cost_inr"],
        "worth_replacing": connector == "worn" and recovered > week["replacement_cost_inr"],
    }


def _only_reads(action: int, *_: Any) -> int:
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
    return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY


@mcp.tool(annotations=READ)
def run_sql(query: str) -> dict[str, Any]:
    """Run one read-only SQLite SELECT, for questions the other tools do not answer.

    Tables:
    sites(site_id, name, state, margin_inr_per_kwh)
    chargers(charger_id, site_id, rated_kw, replacement_cost_inr)
    daily_energy(charger_id, day, expected_kwh, actual_kwh)
    inspections(charger_id, day, connector, confidence, note)
    fault_events(charger_id, day, code, message)
    work_orders(order_id, charger_id, kind, reason, status, created_on)
    connector is 'good' or 'worn'. confidence is 'high' or 'low'.
    Days are text such as '2026-11-30'. At most 50 rows are returned.
    """
    db = _connect()
    db.set_authorizer(_only_reads)
    deadline = time.monotonic() + SQL_SECONDS
    db.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)
    try:
        rows = [dict(r) for r in db.execute(query).fetchmany(MAX_ROWS + 1)]
    except sqlite3.Error as error:
        raise ToolError(f"SQL error: {error}") from error
    finally:
        db.close()
    return {"rows": rows[:MAX_ROWS], "truncated": len(rows) > MAX_ROWS}


@mcp.tool(annotations=WRITE)
def create_work_order(
    charger_id: str,
    kind: Literal["connector_replacement", "power_module_repair", "inspection"],
    reason: str,
) -> dict[str, Any]:
    """Create a work order that sends a crew to one charger. This changes data and costs money."""
    _last_week(charger_id)  # raises if the charger does not exist
    db = _connect(readonly=False)
    try:
        duplicate = db.execute(
            "SELECT order_id FROM work_orders WHERE charger_id=? AND kind=? AND status='open'",
            (charger_id, kind),
        ).fetchone()
        if duplicate:
            raise ToolError(f"{charger_id} already has open {kind} order #{duplicate['order_id']}.")
        cursor = db.execute(
            "INSERT INTO work_orders (charger_id, kind, reason, status, created_on) "
            "VALUES (?,?,?,'open',?)",
            (charger_id, kind, reason, AS_OF.isoformat()),
        )
        db.commit()
        return {
            "order_id": cursor.lastrowid,
            "charger_id": charger_id,
            "kind": kind,
            "status": "open",
        }
    finally:
        db.close()


def main() -> None:
    if not DB_PATH.exists():
        build(DB_PATH)
    mcp.run(transport=os.environ.get("MCP_TRANSPORT", "stdio"))


if __name__ == "__main__":
    main()
