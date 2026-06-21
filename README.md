# RCA Eval Agent

An event-driven, multi-agent **Root Cause Analysis (RCA)** system built on top of the
[RCAEval](https://github.com/phamquiluan/RCAEval) benchmark (RE2 Online Boutique).

A **Replay Engine** streams an incident snapshot (metrics / logs / traces) through
**RabbitMQ** as if it were happening live. Three specialist agents (Metrics, Log, Trace),
each backed by a local **Ollama** LLM, consume their stream, detect anomalies, and write
findings to **Redis**. The findings are merged, fused with a service **ontology**, and run
through a **graphical hypothesis-testing** step that ranks candidate root-cause services.
The final result is stored in **Postgres** and shown on a **web dashboard**.

```
RCAEval RE2-OB
      |
Incident Snapshot (metrics.json, logs.csv, traces.csv, inject_time.txt)
      |
Replay Engine  --publish-->  RabbitMQ
                                |  (metrics / logs / traces routing keys)
              +----------------+-----------------+
              v                v                 v
        Metrics Agent      Log Agent        Trace Agent      (each + Ollama)
              \                |                 /
               \               v                /
                +----------> Redis <-----------+
                                |
                          merge_results
                                |
              Ontology  --->  Hypothesis Testing (graphical ranking)
                                |
                          Final Result --> Postgres + Streamlit dashboard
```

## Architecture mapping (from the design diagram)

| Diagram block | Implementation |
| --- | --- |
| RCAeval (CSV) | `scripts/download_data.py` downloads RE2-OB into `data/` |
| Incident snapshot | `src/rca/snapshot.py` |
| Replay Engine | `src/rca/replay_engine.py` |
| RabbitMQ | `src/rca/bus.py` (topic exchange `rca.telemetry`) |
| Metrics / Log / Trace Agent | `src/rca/agents/*.py` |
| Redis | `src/rca/store.py` |
| merge_results | `src/rca/merge.py` |
| Ontology Block | `src/rca/ontology.py` |
| Hypothesis Testing (Graphical) | `src/rca/hypothesis.py` |
| Final result / Postgres | `src/rca/pipeline.py`, `src/rca/db/` |
| Dashboard | `web/` + `src/rca/api/server.py` (FastAPI) |

## Prerequisites

- Python 3.10+ (3.12 recommended)
- **Docker + Docker Compose** — only needed for the full live stack (RabbitMQ / Redis / Postgres).
  Offline mode works without Docker.
- [Ollama](https://ollama.com) running on the host with a model pulled, e.g.:

  ```bash
  ollama pull llama3.1
  ```

  The agents degrade gracefully to a deterministic statistical fallback if Ollama is
  unavailable (set `OLLAMA_ENABLED=0` to force this).

## Setup

```bash
cp .env.example .env                 # adjust if needed
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install -e .                     # makes the `rca` package importable

# Synthetic dataset (fast, no download):
python scripts/download_data.py --synthetic

# Check your environment:
make doctor
```

### Quick start — no Docker required

```bash
make run-offline CASE=checkoutservice_cpu/1
```

Run history is saved to `artifacts/runs.db`. View it with `make dashboard` → **Run History**.

### Full live stack (Docker)

```bash
make up                              # RabbitMQ + Redis + Postgres (port 5433)
make data                            # download the real RE2-OB dataset (~a few GB)
```

### Live faults (real Docker — replaces static replay)

Run a **real** microservices demo in Docker, inject faults with `stress-ng`, and stream
live telemetry to the same agents. Supports **7 fault types**: cpu, mem, disk, io,
socket, delay, fork.

```bash
make up && make live-up    # infra + 4 microservices + loadgen
make agents                # start metrics/log/trace consumers
make dashboard             # web UI → http://localhost:8088

make live-run                                    # CPU hog on checkoutservice
make live-run SERVICE=frontend FAULT=mem         # memory leak on frontend
make chaos                                       # continuous random faults
```

**Web dashboard** (`http://localhost:8088`):
- Live service CPU/memory gauges (SSE stream)
- Inject any fault type with one click
- **Chaos mode** — random stress-ng faults every 25s
- Trigger live RCA runs and view hypothesis graphs
- Run history from Postgres

Microservice health check: http://localhost:18080/checkout

**macOS Docker not found?** Docker Desktop is often missing from `PATH`. Add this to `~/.zshrc`:

```bash
export PATH="/Applications/Docker.app/Contents/Resources/bin:$PATH"
```

Then `source ~/.zshrc` and run `make doctor` again. The Makefile also auto-detects this path.

## Run an incident

In one terminal, start the three agents:

```bash
make agents          # background; logs in .logs/
# or run them in separate terminals:
#   make metrics-agent
#   make log-agent
#   make trace-agent
```

In another terminal, replay a case end-to-end (root cause = the service in the folder name):

```bash
make run CASE=checkoutservice_cpu/1     # the "CPU_hog" live-error test
```

Then open the dashboard:

```bash
make dashboard
```

## Dataset layout

Each RE2-OB case folder follows `{service}_{fault}/{rep}/`:

```
data/re2-ob/checkoutservice_cpu/1/
  metrics.json        # (or simple_metrics.csv) time-series metrics
  logs.csv            # log lines
  traces.csv          # spans
  inject_time.txt     # unix timestamp of fault injection
```

- The window **before** `inject_time` is the "static training" baseline (normal behaviour).
- The window **after** `inject_time` is the anomaly the agents must diagnose.
- The root-cause service is parsed from the folder name and used only for scoring.

## Configuration

All knobs live in `.env` (see `.env.example`): broker/store/db connection details,
`OLLAMA_MODEL`, `REPLAY_SPEEDUP`, and `REPLAY_WINDOW_SECONDS`.
