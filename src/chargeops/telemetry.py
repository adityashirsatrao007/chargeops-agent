"""Monitoring: one JSON log line per step, plus counters that Prometheus can scrape.

Cloud Run and most log tools parse JSON lines on stdout, so no extra agent is needed.
"""

import json
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from prometheus_client import Counter, Histogram

STEPS = Counter("agent_steps_total", "Model and tool calls", ["kind", "name", "status"])
SECONDS = Histogram(
    "agent_step_seconds",
    "Time per model or tool call",
    ["kind", "name"],
    buckets=(0.01, 0.05, 0.25, 1, 2.5, 5, 10, 30, 60, 120),
)
TOKENS = Counter("agent_tokens_total", "Tokens used", ["direction"])
APPROVALS = Counter("agent_approvals_total", "Human decisions on write actions", ["decision"])


@contextmanager
def step(run_id: str, kind: str, name: str) -> Iterator[dict[str, Any]]:
    """Time one step. The caller adds details to the yielded dict, such as tokens or status."""
    record: dict[str, Any] = {"run_id": run_id, "kind": kind, "name": name, "status": "ok"}
    start = time.perf_counter()
    try:
        yield record
    except Exception as error:
        record["status"] = "error"
        record["error"] = type(error).__name__
        raise
    finally:
        record["seconds"] = round(time.perf_counter() - start, 3)
        STEPS.labels(kind, name, record["status"]).inc()
        SECONDS.labels(kind, name).observe(record["seconds"])
        for direction in ("input", "output"):
            TOKENS.labels(direction).inc(record.get(f"{direction}_tokens", 0))
        print(json.dumps(record), file=sys.stdout, flush=True)
