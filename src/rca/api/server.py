"""RCA Eval Agent — FastAPI dashboard server.

Serves the web UI and REST/SSE APIs for live monitoring, fault injection,
and RCA run management.

Run:
    python -m rca.api.server
    # or: make dashboard
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from rca.config import REPO_ROOT, settings
from rca.events import list_events
from rca.db import models as db
from rca.fault_injector import (
    FAULT_META,
    FAULT_TYPES,
    SERVICES,
    chaos_status,
    get_fault_feed,
    inject_fault,
    inject_random,
    start_chaos,
    stop_chaos,
)
from rca.live_collector import scrape_metrics, scrape_logs, scrape_traces
from rca.api.reports import build_report, list_report_summaries
from rca.fault_injector import INFRA_FAULTS, inject_infra_fault
from rca.harness.eval import load_scoreboard, run_eval_suite
from rca.harness.docker_health import get_container_health
from rca.harness.discovery import discover_stack
from rca.harness.event_watcher import get_watcher
from rca.harness.fixes import apply_fix, suggest_fixes
from rca.harness.graph_store import load_snapshot, load_live_snapshot, load_progress, list_snapshots
from rca.harness.network import network_hop_diagram
from rca.harness.orchestrator import ORBIT_PROBE_MAP, run_agent_investigation, run_orbit_probes
from rca.kg.investigator import run_kg_investigation
from rca.pipeline import run_investigation
from rca.probes import list_probes, run_probe
from rca.probes.catalog import export_kg_graph
from rca.production_faults import faults_by_category, list_faults
from rca.scenarios import list_scenarios
from rca.store import RunState, list_runs as redis_list_runs

FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"
WEB_DIR = REPO_ROOT / "web"
ARTIFACTS = REPO_ROOT / "artifacts"


def _ui_dir() -> Path:
    """Prefer Vite-built React UI; fall back to legacy vanilla web/."""
    if (FRONTEND_DIST / "index.html").exists():
        return FRONTEND_DIST
    return WEB_DIR

app = FastAPI(title="RCA Eval Agent", version="1.0.0")

# Track in-flight RCA jobs
_jobs: dict[str, dict] = {}


@app.on_event("startup")
async def _startup() -> None:
    get_watcher().start()
    if settings.neo4j_enabled:
        try:
            from rca.kg.neo4j_store import ensure_seeded
            ensure_seeded()
        except Exception as exc:
            print(f"[startup] Neo4j seed skipped: {exc}")
    if settings.sqs_enabled:
        try:
            from rca.integrations.sqs import ensure_queue
            ensure_queue()
        except Exception as exc:
            print(f"[startup] SQS queue skipped: {exc}")


# --------------------------------------------------------------------------- #
# Models
# --------------------------------------------------------------------------- #
class WatcherToggleRequest(BaseModel):
    enabled: bool = True


class InjectRequest(BaseModel):
    service: str = "checkoutservice"
    fault: str = "cpu"
    duration_sec: int = 45


class LiveRunRequest(BaseModel):
    service: str = "checkoutservice"
    fault: str = "cpu"


class ChaosRequest(BaseModel):
    interval_sec: float = 25.0
    fault_duration_sec: int = 35


class ReplayRequest(BaseModel):
    case: str = "checkoutservice_cpu/1"
    offline: bool = False


# --------------------------------------------------------------------------- #
# Static files + SPA fallback
# --------------------------------------------------------------------------- #
_assets = FRONTEND_DIST / "assets"
if _assets.is_dir():
    app.mount("/assets", StaticFiles(directory=str(_assets)), name="assets")

if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


@app.get("/")
async def index():
    index_path = _ui_dir() / "index.html"
    if not index_path.exists():
        raise HTTPException(404, "UI not built — run: make ui-build")
    return FileResponse(index_path)


@app.get("/artifacts/{filename}")
async def artifact(filename: str):
    path = ARTIFACTS / filename
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path)


# --------------------------------------------------------------------------- #
# Live telemetry
# --------------------------------------------------------------------------- #
@app.get("/api/telemetry")
async def telemetry():
    return {
        "metrics": scrape_metrics(),
        "logs": scrape_logs(15),
        "traces": scrape_traces(15),
        "services": SERVICES,
        "fault_types": FAULT_TYPES,
        "fault_meta": FAULT_META,
    }


@app.get("/api/faults/feed")
async def fault_feed(limit: int = 40):
    return get_fault_feed(limit)


# --------------------------------------------------------------------------- #
# Fault injection
# --------------------------------------------------------------------------- #
@app.post("/api/faults/inject")
async def api_inject(req: InjectRequest):
    try:
        if req.fault in INFRA_FAULTS:
            return inject_infra_fault(req.fault, req.duration_sec)
        return inject_fault(req.service, req.fault, req.duration_sec)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


class ScenarioRunRequest(BaseModel):
    scenario: str = "redis_cache_down"
    offline: bool = True


class InvestigateRequest(BaseModel):
    inject_fault: str | None = None
    scenario: str = "checkout_failure"
    failure_event: dict | None = None


class DatadogSimulateRequest(BaseModel):
    service: str = "checkoutservice"
    message: str = "Elevated error rate detected"
    monitor_name: str = ""
    severity: str = "critical"
    fault_hint: str | None = None


class AlertSimulateRequest(BaseModel):
    service: str = "checkoutservice"
    message: str = "Service health check failing"
    monitor_name: str = ""
    severity: str = "critical"
    fault_hint: str | None = None
    source: str = "simulate"


@app.get("/api/probes")
async def api_probes():
    return list_probes()


@app.post("/api/probes/{probe_id}")
async def api_run_probe(probe_id: str):
    return run_probe(probe_id)


# --------------------------------------------------------------------------- #
# Harness control plane
# --------------------------------------------------------------------------- #
@app.get("/api/harness/health")
async def api_harness_health():
    return get_container_health()


@app.get("/api/harness/investigation/{run_id}/workflow")
async def api_investigation_workflow(run_id: str):
    """Workflow timeline — SLA snapshots, hypothesis phases, backtrack."""
    from rca.harness.workflow import build_workflow
    live = load_live_snapshot(run_id)
    if not live:
        raise HTTPException(404, f"No investigation for {run_id}")
    return build_workflow(live)


@app.get("/api/harness/investigation/{run_id}/graph")
async def api_investigation_graph(run_id: str):
    """Neo4j hypothesis tree for a run — live progress fallback."""
    from rca.kg.neo4j_investigation import export_investigation_graph
    graph = export_investigation_graph(run_id)
    if graph.get("hypotheses"):
        return graph
    live = load_live_snapshot(run_id)
    if live:
        return (
            live.get("investigation_graph")
            or live.get("kg_full")
            or live
        )
    raise HTTPException(404, f"No investigation graph for {run_id}")


@app.get("/api/harness/graph/{run_id}/live")
async def api_harness_graph_live(run_id: str):
    """Incremental investigation progress for live UI polling."""
    live = load_live_snapshot(run_id)
    if not live:
        raise HTTPException(404, f"No live progress for {run_id}")
    return live


@app.get("/api/harness/kg-graph")
async def api_harness_kg_graph():
    """Full knowledge graph — Neo4j primary, NetworkX fallback."""
    return export_kg_graph()


# --------------------------------------------------------------------------- #
# Observability integrations — free monitors / Datadog → SQS → RCA agent
# --------------------------------------------------------------------------- #
@app.get("/api/integrations/status")
async def api_integrations_status():
    from rca.kg import neo4j_store
    from rca.integrations import sqs as sqs_mod
    return {
        "observability_mode": settings.observability_mode,
        "failure_pipeline": settings.failure_pipeline,
        "neo4j": {
            "enabled": settings.neo4j_enabled,
            "available": neo4j_store.available(),
            "nodes": neo4j_store.node_count() if neo4j_store.available() else 0,
        },
        "sqs": {
            "enabled": settings.sqs_enabled,
            "available": sqs_mod.available(),
            "queue": settings.sqs_failure_queue,
        },
        "monitors": {
            "builtin_health": {
                "enabled": settings.builtin_monitor_enabled,
                "poll_sec": settings.builtin_health_poll_sec,
                "cost": "free",
                "description": "HTTP /health + container state → SQS",
            },
            "log_watcher": {
                "enabled": True,
                "cost": "free",
                "description": "Docker ERROR logs → SQS",
            },
            "prometheus": {
                "enabled": False,
                "cost": "free",
                "description": "Optional: make stack-monitoring (Alertmanager → webhook)",
                "webhook": "/api/integrations/alerts/webhook",
            },
            "datadog": {
                "enabled": bool(settings.datadog_api_key),
                "cost": "paid",
                "webhook": "/api/integrations/datadog/webhook",
            },
        },
    }


@app.post("/api/integrations/alerts/webhook")
async def api_alerts_webhook(body: dict):
    """Free monitor webhooks: Prometheus Alertmanager, Grafana, Uptime Kuma, generic."""
    from rca.integrations.alerts import enqueue_alerts
    return enqueue_alerts(body)


@app.post("/api/integrations/alerts/simulate")
async def api_alerts_simulate(req: AlertSimulateRequest):
    """Simulate any monitor alert → SQS (no Datadog needed)."""
    from rca.integrations.alerts import simulate_alert
    return simulate_alert(
        service=req.service,
        message=req.message,
        monitor_name=req.monitor_name,
        severity=req.severity,
        fault_hint=req.fault_hint,
        source=req.source,
    )


@app.post("/api/integrations/datadog/webhook")
async def api_datadog_webhook(body: dict):
    from rca.integrations.datadog import handle_webhook
    return handle_webhook(body)


@app.post("/api/integrations/datadog/simulate")
async def api_datadog_simulate(req: DatadogSimulateRequest):
    """Legacy alias — prefer /api/integrations/alerts/simulate."""
    from rca.integrations.alerts import simulate_alert
    return simulate_alert(
        service=req.service,
        message=req.message,
        monitor_name=req.monitor_name,
        severity=req.severity,
        fault_hint=req.fault_hint,
        source="datadog_simulate",
    )


@app.post("/api/integrations/sqs/publish")
async def api_sqs_publish(body: dict):
    from rca.integrations.sqs import publish_failure_event
    return publish_failure_event(body)


# --------------------------------------------------------------------------- #
# Realistic infra scenario generation (multi-phase mock-infra timelines)
# --------------------------------------------------------------------------- #
@app.get("/api/infra-scenarios")
async def api_infra_scenarios():
    from rca.integrations.infra_scenarios import list_infra_scenarios
    return {"scenarios": list_infra_scenarios(), "count": len(list_infra_scenarios())}


@app.get("/api/infra-scenarios/{scenario_id}")
async def api_infra_scenario_detail(scenario_id: str):
    from rca.integrations.infra_scenarios import scenario_detail
    detail = scenario_detail(scenario_id)
    if not detail:
        raise HTTPException(404, f"Unknown scenario: {scenario_id}")
    return detail


class ScenarioRunRequest(BaseModel):
    difficulty: str | None = None


@app.post("/api/infra-scenarios/random/run")
async def api_infra_scenario_random(req: ScenarioRunRequest):
    from rca.integrations.scenario_runner import start_scenario
    return start_scenario(difficulty=req.difficulty)


@app.post("/api/infra-scenarios/{scenario_id}/run")
async def api_infra_scenario_run(scenario_id: str):
    from rca.integrations.scenario_runner import start_scenario
    try:
        return start_scenario(scenario_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/infra-scenarios/runs/{run_id}")
async def api_infra_scenario_run_status(run_id: str):
    from rca.integrations.scenario_runner import get_run
    run = get_run(run_id)
    if not run:
        raise HTTPException(404, f"No scenario run: {run_id}")
    return run


@app.get("/api/infra-scenarios/runs")
async def api_infra_scenario_runs(limit: int = 10):
    from rca.integrations.scenario_runner import list_runs
    return {"runs": list_runs(limit)}


@app.post("/api/infra-scenarios/runs/{run_id}/cancel")
async def api_infra_scenario_cancel(run_id: str):
    from rca.integrations.scenario_runner import cancel_run
    return cancel_run(run_id)


@app.get("/api/harness/discovery")
async def api_harness_discovery():
    return discover_stack()


@app.get("/api/harness/network")
async def api_harness_network():
    return network_hop_diagram()


@app.get("/api/harness/orbit-probes")
async def api_harness_orbit_probes():
    return ORBIT_PROBE_MAP


@app.post("/api/harness/probe-node/{orbit_id}")
async def api_harness_probe_node(orbit_id: str):
    results = run_orbit_probes(orbit_id)
    return {"orbit_id": orbit_id, "probes": results}


@app.get("/api/watcher/status")
async def api_watcher_status():
    return get_watcher().status()


@app.get("/api/watcher/events")
async def api_watcher_events(limit: int = 20):
    return {"events": list_events(limit)}


@app.post("/api/watcher/toggle")
async def api_watcher_toggle(req: WatcherToggleRequest):
    get_watcher().set_enabled(req.enabled)
    return get_watcher().status()


@app.post("/api/harness/agent")
async def api_harness_agent(req: InvestigateRequest, bg: BackgroundTasks):
    """Full agent orchestrator: discover → reach → probe → backtrack → fixes."""
    job_id = f"job-{uuid.uuid4().hex[:8]}"
    run_id = f"inv-{uuid.uuid4().hex[:8]}"
    _jobs[job_id] = {
        "status": "queued",
        "type": "harness_agent",
        "run_id": run_id,
        **req.model_dump(),
    }
    bg.add_task(_run_investigation_job, job_id, run_id, req.scenario, req.inject_fault, req.failure_event)
    return {
        "job_id": job_id,
        "run_id": run_id,
        "message": "Harness agent investigation started",
    }


@app.get("/api/harness/agent/preview")
async def api_harness_agent_preview(inject_fault: str | None = None):
    return run_agent_investigation(inject_fault=inject_fault)


@app.get("/api/harness/graph/{run_id}")
async def api_harness_graph(run_id: str):
    snap = load_live_snapshot(run_id)
    if not snap:
        raise HTTPException(404, f"No graph snapshot for {run_id}")
    return snap


@app.get("/api/harness/graphs")
async def api_harness_graphs(limit: int = 20):
    return list_snapshots(limit)


@app.get("/api/harness/fixes")
async def api_harness_fixes(component: str | None = None, fault: str | None = None):
    return suggest_fixes(component, fault)


class FixRequest(BaseModel):
    action: str
    dry_run: bool = True


class ConsoleExecRequest(BaseModel):
    command: str


class SelfHealRequest(BaseModel):
    component: str | None = None
    fault_id: str | None = None
    dry_run: bool = False


@app.post("/api/harness/fix")
async def api_harness_fix(req: FixRequest):
    return apply_fix(req.action, dry_run=req.dry_run)


@app.post("/api/harness/console/exec")
async def api_console_exec(req: ConsoleExecRequest):
    from rca.harness.console import run_console_command
    return run_console_command(req.command)


@app.post("/api/harness/console/probe/{probe_id}")
async def api_console_probe(probe_id: str):
    from rca.harness.console import run_probe_by_id
    return run_probe_by_id(probe_id)


@app.post("/api/harness/self-heal")
async def api_self_heal(req: SelfHealRequest):
    from rca.harness.console import self_heal
    return self_heal(component=req.component, fault_id=req.fault_id, dry_run=req.dry_run)


@app.post("/api/harness/eval")
async def api_harness_eval(quick: bool = True, max_faults: int = 5):
    job_id = f"job-{uuid.uuid4().hex[:8]}"
    _jobs[job_id] = {"status": "queued", "type": "harness_eval"}

    def _run():
        _jobs[job_id]["status"] = "running"
        try:
            sb = run_eval_suite(max_faults=max_faults, quick=quick)
            _jobs[job_id].update({"status": "done", "scoreboard": sb})
        except Exception as exc:
            _jobs[job_id].update({"status": "error", "error": str(exc)})

    import threading
    threading.Thread(target=_run, daemon=True).start()
    return {"job_id": job_id, "message": "Eval suite started"}


@app.get("/api/harness/eval/scoreboard")
async def api_harness_eval_scoreboard():
    return load_scoreboard()


@app.post("/api/investigate")
async def api_investigate(req: InvestigateRequest, bg: BackgroundTasks):
    """KG investigation with optional fault injection (Docker-local)."""
    job_id = f"job-{uuid.uuid4().hex[:8]}"
    args = ["--investigate", "--scenario", req.scenario]
    if req.inject_fault:
        args.extend(["--inject-fault", req.inject_fault])
    _jobs[job_id] = {"status": "queued", "type": "kg_investigate", **req.model_dump()}
    bg.add_task(_run_pipeline, args, job_id)
    return {"job_id": job_id, "message": "KG investigation started"}


@app.get("/api/investigate/preview")
async def api_investigate_preview():
    """Synchronous single-shot KG probe walk (no job queue)."""
    return run_kg_investigation()


@app.post("/api/rca/scenario")
async def api_rca_scenario(req: ScenarioRunRequest, bg: BackgroundTasks):
    """Run a curated incident scenario (offline replay or live)."""
    from rca.scenarios import SCENARIOS, SCENARIO_CASES
    sc = SCENARIOS.get(req.scenario)
    if not sc:
        raise HTTPException(400, f"Unknown scenario: {req.scenario}")
    case = SCENARIO_CASES.get(req.scenario)
    if not case:
        raise HTTPException(400, f"No case mapped for scenario: {req.scenario}")
    job_id = f"job-{uuid.uuid4().hex[:8]}"
    args = ["--case", case]
    if req.offline:
        args.append("--offline")
    _jobs[job_id] = {"status": "queued", "type": "scenario", "scenario": req.scenario}
    bg.add_task(_run_pipeline, args, job_id)
    return {"job_id": job_id, "scenario": req.scenario, "case": case}


@app.post("/api/faults/random")
async def api_random(duration_sec: int = 40):
    return inject_random(duration_sec)


@app.post("/api/chaos/start")
async def api_chaos_start(req: ChaosRequest):
    return start_chaos(req.interval_sec, req.fault_duration_sec)


@app.post("/api/chaos/stop")
async def api_chaos_stop():
    return stop_chaos()


@app.get("/api/chaos/status")
async def api_chaos_status():
    return chaos_status()


# --------------------------------------------------------------------------- #
# Runs & agent status
# --------------------------------------------------------------------------- #
@app.get("/api/runs")
async def api_runs(limit: int = 30):
    try:
        db.ensure_schema()
        rows = db.list_runs(limit)
        if rows:
            return rows
    except Exception:
        pass
    # Fallback: Redis run list
    ids = redis_list_runs(limit)
    return [{"run_id": rid} for rid in ids]


@app.get("/api/scenarios")
async def api_scenarios():
    return list_scenarios()


@app.get("/api/production-faults")
async def api_production_faults():
    return {"faults": list_faults(), "by_category": faults_by_category()}


@app.get("/api/reports")
async def api_reports(limit: int = 30):
    return list_report_summaries(limit)


@app.get("/api/reports/{run_id}")
async def api_report_detail(run_id: str):
    report = build_report(run_id)
    if not report:
        raise HTTPException(404, f"Report for {run_id} not found")
    return report


@app.get("/api/runs/{run_id}")
async def api_run_detail(run_id: str):
    try:
        row = db.get_run(run_id)
        if row:
            return dict(row)
    except Exception:
        pass
    meta = RunState(run_id).get_meta()
    if meta:
        return meta
    raise HTTPException(404, f"Run {run_id} not found")


@app.get("/api/status/{run_id}")
async def api_status(run_id: str):
    state = RunState(run_id)
    return {
        "meta": state.get_meta(),
        "agents": state.all_status(),
        "findings": state.all_findings(),
    }


@app.get("/api/runs/active")
async def api_active_runs():
    ids = redis_list_runs(10)
    out = []
    for rid in ids:
        meta = RunState(rid).get_meta()
        if meta and not meta.get("finished_at"):
            out.append({"run_id": rid, **meta})
    return out


def _agent_process_alive(agent: str) -> bool:
    """Detect running agent via pgrep (pid files are often stale)."""
    module = {"metrics": "rca.agents.metrics_agent",
              "log": "rca.agents.log_agent",
              "trace": "rca.agents.trace_agent"}[agent]
    try:
        out = subprocess.run(
            ["pgrep", "-f", module], capture_output=True, text=True, timeout=3,
        )
        if out.returncode == 0 and out.stdout.strip():
            return True
    except Exception:
        pass
    # Fallback: pid file from make agents
    pid_map = {"metrics": "metrics_agent", "log": "log_agent", "trace": "trace_agent"}
    pid_file = REPO_ROOT / ".logs" / f"{pid_map[agent]}.pid"
    if pid_file.exists():
        try:
            os.kill(int(pid_file.read_text().strip()), 0)
            return True
        except Exception:
            pass
    return False


@app.get("/api/agents/status")
async def api_agents_status():
    """Combined agent status: process health + in-progress run state from Redis."""
    import json
    from rca.store import AGENTS, get_redis

    agents_out: dict[str, Any] = {}
    run_id = None
    alive = {a: _agent_process_alive(a) for a in AGENTS}
    any_alive = any(alive.values())

    # Only surface run status when agents are running AND actively analyzing (recent).
    now = time.time()
    try:
        if any_alive:
            for rid in redis_list_runs(8):
                meta = RunState(rid).get_meta()
                statuses = RunState(rid).all_status()
                if meta.get("finished_at"):
                    continue
                latest_ts = max(
                    (statuses[a].get("ts", 0) for a in AGENTS if statuses.get(a)), default=0,
                )
                if now - latest_ts > 300:  # ignore stale runs (>5 min old)
                    continue
                if any(statuses.get(a, {}).get("state") == "analyzing" for a in AGENTS):
                    run_id = rid
                    for a in AGENTS:
                        if statuses.get(a):
                            agents_out[a] = statuses[a]
                    break

        r = get_redis()
        for a in AGENTS:
            if a in agents_out:
                continue
            raw = r.get(f"agent:heartbeat:{a}")
            if raw:
                try:
                    hb = json.loads(raw)
                    if alive[a] or hb.get("state") == "listening":
                        agents_out[a] = hb
                        continue
                except Exception:
                    pass
    except Exception:
        pass

    for a in AGENTS:
        if a in agents_out:
            continue
        if alive[a]:
            agents_out[a] = {
                "state": "listening",
                "message": "connected to RabbitMQ, waiting for incident",
                "progress": 0.0,
            }
        else:
            agents_out[a] = {
                "state": "offline",
                "message": "not running — run: make stop-agents && make agents",
                "progress": 0.0,
            }

    return {"run_id": run_id, "agents": agents_out, "processes_alive": alive}


# --------------------------------------------------------------------------- #
# Trigger RCA (background)
# --------------------------------------------------------------------------- #
def _extract_run_id(stdout: str) -> str | None:
    import re
    m = re.search(r"run_id\s*:\s*(\S+)", stdout)
    return m.group(1) if m else None


def _run_investigation_job(
    job_id: str,
    run_id: str,
    scenario: str,
    inject_fault: str | None,
    failure_event: dict | None,
) -> None:
    _jobs[job_id]["status"] = "running"
    _jobs[job_id]["run_id"] = run_id
    try:
        out = run_investigation(
            fault=inject_fault,
            scenario=scenario,
            failure_event=failure_event,
            run_id=run_id,
        )
        _jobs[job_id].update({
            "status": "done",
            "run_id": out.get("run_id") or run_id,
            "stdout": f"run_id: {out.get('run_id') or run_id}",
        })
    except Exception as exc:
        _jobs[job_id].update({"status": "error", "error": str(exc), "run_id": run_id})


def _run_pipeline(args: list[str], job_id: str) -> None:
    _jobs[job_id]["status"] = "running"
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "rca.pipeline", *args],
            capture_output=True, text=True,
            cwd=str(REPO_ROOT), timeout=600,
        )
        run_id = _extract_run_id(proc.stdout or "")
        _jobs[job_id].update({
            "status": "done" if proc.returncode == 0 else "failed",
            "exit_code": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "run_id": run_id,
        })
    except Exception as exc:
        _jobs[job_id].update({"status": "error", "error": str(exc)})


@app.post("/api/rca/live")
async def api_rca_live(req: LiveRunRequest, bg: BackgroundTasks):
    job_id = f"job-{uuid.uuid4().hex[:8]}"
    _jobs[job_id] = {"status": "queued", "type": "live", **req.model_dump()}
    bg.add_task(_run_pipeline,
                ["--live", "--service", req.service, "--fault", req.fault], job_id)
    return {"job_id": job_id, "message": f"Live RCA started for {req.service}/{req.fault}"}


@app.post("/api/rca/replay")
async def api_rca_replay(req: ReplayRequest, bg: BackgroundTasks):
    job_id = f"job-{uuid.uuid4().hex[:8]}"
    args = ["--case", req.case]
    if req.offline:
        args.append("--offline")
    _jobs[job_id] = {"status": "queued", "type": "replay", **req.model_dump()}
    bg.add_task(_run_pipeline, args, job_id)
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
async def api_job(job_id: str):
    if job_id not in _jobs:
        raise HTTPException(404)
    return _jobs[job_id]


# --------------------------------------------------------------------------- #
# SSE — live telemetry stream
# --------------------------------------------------------------------------- #
@app.get("/api/stream/telemetry")
async def stream_telemetry():
    async def gen():
        while True:
            # Agent status (lazy import to avoid circular deps at module load).
            try:
                agent_data = await api_agents_status()
            except Exception:
                agent_data = {"agents": {}}
            payload = {
                "metrics": scrape_metrics(),
                "logs": scrape_logs(10),
                "traces": scrape_traces(10),
                "chaos": chaos_status(),
                "fault_feed": get_fault_feed(8),
                "agents": agent_data.get("agents", {}),
                "active_run_id": agent_data.get("run_id"),
                "watcher": get_watcher().status(),
                "watcher_events": get_watcher().recent_events(10),
            }
            yield f"data: {json.dumps(payload)}\n\n"
            await asyncio.sleep(3)

    return StreamingResponse(gen(), media_type="text/event-stream")


def main():
    uvicorn.run(
        "rca.api.server:app",
        host="0.0.0.0",
        port=8088,
        reload=False,
    )


if __name__ == "__main__":
    main()
