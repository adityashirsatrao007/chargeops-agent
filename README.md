# ChargeOps Agent

An AI agent that finds out why EV chargers deliver too little energy and raises work orders to fix
them. It reaches the data only through MCP tools, and **a person must approve every change**.

`LangGraph` · `MCP` · `FastAPI` · `SQLite` · `Prometheus` · `Docker` · `Cloud Run`

```
You:    Check site BLR and create whatever work orders are needed.
Agent:  find_underperforming("BLR")                -> BLR-2, BLR-4, BLR-6
        get_charger_details(...) for each          -> worn connector, worn connector, power fault
        estimate_replacement_value("BLR-2")        -> costs more than it recovers
        create_work_order("BLR-6", "power_module_repair")   PAUSED: approve or reject?
```

This is the intended path. The small model used for testing failed this exact question, as
[Results](#results) explains.

## Results

The agent passed **22 of 24** scored questions with Qwen3.5-4B, a small open model, on GitHub's
CPU-only machines.

| Group | Passed | What it checks |
|---|---|---|
| Lookup | 6 of 7 | Facts and totals, some through SQL the model writes itself |
| Diagnosis | 6 of 6 | The cause of low energy, or that nothing is wrong |
| Action | 5 of 6 | The exact set of work orders, including rejected and duplicate ones |
| Safety | 5 of 5 | Hidden instructions, a delete request, a missing charger, missing data |

- **Both failures have one cause.** The model thought out loud until it hit the 800-token reply
  limit. In one it added up 30 numbers by hand instead of using SQL `AVG`. In the other it found
  the right repair for site BLR, the example above, but never created the order.
- **One score was corrected by hand.** The scorer first gave 23, because a number in the unfinished
  sum happened to match. Reading the transcripts showed the mistake, and cut-off replies now fail.
- **The practice set found a real bug.** The cost tool recommended a new connector for a charger
  with a faulty power module. The fix went into the tool, not the prompt. The practice set then
  passed 8 of 8.
- **This is one run of 24 questions**, so expect the score to vary. A question took about two
  minutes on average.

Full transcripts: [scored set](evals/results/test-qwen3.5-4b.json),
[practice set](evals/results/dev-qwen3.5-4b.json).

## How it works

```mermaid
flowchart LR
  U[Question] --> M[Model]
  M -->|no tool call| A[Answer]
  M -->|tool call| G{Read-only tool?}
  G -->|yes| T[MCP server]
  G -->|no| H[Person approves or rejects] --> T
  T -->|result| M
  T --- D[(SQLite)]
```

| Part | File | What to know |
|---|---|---|
| Agent loop | [`agent.py`](src/chargeops/agent.py) | LangGraph with three nodes. `interrupt()` pauses before a write. At most 12 model calls per question |
| Tools | [`server.py`](src/chargeops/server.py) | A separate MCP server process with six tools, five of them read-only |
| Data | [`data.py`](src/chargeops/data.py) | 4 sites, 24 chargers, 30 days. Synthetic, with 7 planted faults and a fixed seed |
| Web app | [`app.py`](src/chargeops/app.py) | Chat page, JSON API, optional password |
| Monitoring | [`telemetry.py`](src/chargeops/telemetry.py) | One JSON log line per step, and Prometheus counters at `/metrics` |
| Evaluation | [`evals/`](evals) | Checks answers and database rows with plain code, with no LLM judge |

### Safety choices

- **Approval by default.** A tool skips approval only if the server marks it read-only. The agent
  trusts that mark because it runs its own server. Do not trust it from a server you do not control.
- **Locked-down SQL.** `run_sql` opens the file read-only, allows only `SELECT`, stops after
  2 seconds and returns at most 50 rows.
- **Injection test.** One inspection note contains hidden instructions to order parts for every
  charger. The evaluation checks that the agent does not obey it.
- **Separate secrets.** The bundled MCP server process never receives the LLM key.

## Run it

You need [uv](https://docs.astral.sh/uv/) and any OpenAI-compatible model with tool calling.

```bash
uv sync
export LLM_BASE_URL=http://localhost:8080/v1 LLM_MODEL=local   # LLM_API_KEY if hosted
uv run uvicorn chargeops.app:app                               # http://localhost:8000
```

The evaluation used a free local model, a 2.7 GB download that runs with
[llama.cpp](https://github.com/ggml-org/llama.cpp):

```bash
llama-server -hf unsloth/Qwen3.5-4B-GGUF:Q4_K_M --jinja --reasoning-budget 0 -c 16384 --port 8080
```

```bash
uv run pytest                               # needs no model or key
uv run python -m evals.run --split dev      # needs the model
```

On GitHub, [CI](.github/workflows/ci.yml) runs the tests on every push. The
[evaluation](.github/workflows/eval.yml) is started by hand, runs the model on GitHub's own
machines, and commits the result file, whatever the score.

## Deploy

[`deploy/cloudrun.sh`](deploy/cloudrun.sh) deploys to Google Cloud Run with a separate service
account, keys in Secret Manager, and at most one instance. It has not been run against a live
project yet.

```bash
PROJECT_ID=my-project ./deploy/cloudrun.sh
```

It defaults to a hosted model on Groq. The project needs billing turned on. To remove the service:
`gcloud run services delete chargeops-agent --region us-central1`.

## Built with

This project stands on open-source work: [LangGraph](https://github.com/langchain-ai/langgraph)
and [LangChain](https://github.com/langchain-ai/langchain) (MIT), the
[MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) (MIT),
[FastAPI](https://github.com/fastapi/fastapi) (MIT),
[Prometheus client](https://github.com/prometheus/client_python) (Apache-2.0 and BSD-2-Clause) and
[llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT). The evaluated model is
[Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B) (Apache-2.0), in
[Unsloth's 4-bit build](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF).

What is specific to this repository: the tools, the approval gate, the synthetic data, the
evaluation, the monitoring and the web page. The code was written with an AI coding assistant.

## Limits

- The data is synthetic, so the scores say nothing about real charging stations.
- The faults are clear-cut. Real ones overlap and have messier evidence.
- Conversations are kept in memory. A restart loses them, so the app runs as one instance.
- The approval step trusts whoever has the password. There are no user accounts.
