"""Run realistic multi-phase infra scenarios — mock-infra + alerts + optional traffic."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import uuid
from typing import Any

from rca.config import settings
from rca.integrations.alerts import normalize_event
from rca.integrations.infra_scenarios import InfraScenario, get_scenario, pick_random_scenario
from rca.integrations.sqs import publish_failure_event
from rca.production_faults import get_fault

_active: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


def _docker() -> str:
    for path in (os.environ.get("DOCKER", ""), "docker",
                 "/Applications/Docker.app/Contents/Resources/bin/docker"):
        if path and (path == "docker" or os.path.isfile(path)):
            return path
    return "docker"


def _traffic_burst(count: int) -> None:
    if count <= 0:
        return
    target = "http://frontend:8080/checkout"

    def _burst():
        for _ in range(count):
            subprocess.run(
                [_docker(), "exec", "rca_live_loadgen", "python", "-c",
                 f"import urllib.request; urllib.request.urlopen('{target}', timeout=5)"],
                capture_output=True, timeout=10, check=False,
            )
            time.sleep(0.05)

    threading.Thread(target=_burst, daemon=True, name="scenario-traffic").start()


def _inject_phase(fault_id: str, duration_sec: int) -> None:
    from rca.fault_injector import inject_production_fault
    if fault_id in ("redis_oom", "postgres_slow_query", "rabbitmq_queue_full"):
        try:
            import urllib.request
            params = "latency_ms=200&error_rate_pct=20" if fault_id == "redis_oom" else "latency_ms=400&error_rate_pct=10"
            urllib.request.urlopen(
                urllib.request.Request(
                    f"{settings.mock_infra_url.rstrip('/')}/admin/degrade?{params}",
                    method="POST",
                ),
                timeout=5,
            )
        except Exception:
            pass
    inject_production_fault(fault_id, duration_sec=duration_sec)


def _emit_alert(scenario: InfraScenario, phase_idx: int, phase, run_id: str) -> None:
    fdef = get_fault(phase.fault_id)
    service = fdef.owner_service if fdef else scenario.expected_root
    msg = phase.alert_message or phase.narrative or phase.title
    ev = normalize_event(
        source="scenario_engine",
        message=msg,
        service=service,
        severity=phase.severity,
        monitor_name=phase.monitor_name or f"{scenario.id}_phase_{phase_idx}",
        fault_hint=phase.fault_id,
        alert_id=f"{run_id}-p{phase_idx}",
        tags=[f"scenario:{scenario.id}", f"phase:{phase_idx}", f"difficulty:{scenario.difficulty}"],
    )
    if settings.failure_pipeline == "sqs" and settings.sqs_enabled:
        publish_failure_event(ev)
    from rca.events import publish_event
    publish_event({
        "type": "scenario_phase",
        "run_id": run_id,
        "scenario_id": scenario.id,
        "phase": phase_idx,
        "fault_id": phase.fault_id,
        "title": phase.title,
        "message": msg,
        "service": service,
    })


def _run_timeline(scenario: InfraScenario, run_id: str) -> None:
    t0 = time.time()
    with _lock:
        _active[run_id]["status"] = "running"
        _active[run_id]["started_at"] = t0

    if scenario.traffic_burst:
        _traffic_burst(scenario.traffic_burst)

    for idx, phase in enumerate(scenario.phases):
        elapsed = time.time() - t0
        wait = max(0, phase.delay_sec - elapsed)
        if wait:
            time.sleep(wait)
        with _lock:
            if _active.get(run_id, {}).get("cancelled"):
                _active[run_id]["status"] = "cancelled"
                return
            _active[run_id]["current_phase"] = idx
            _active[run_id]["phases_done"] = idx

        try:
            _inject_phase(phase.fault_id, phase.duration_sec)
            _emit_alert(scenario, idx, phase, run_id)
        except Exception as exc:
            with _lock:
                _active[run_id]["errors"] = _active[run_id].get("errors", []) + [str(exc)]

    with _lock:
        _active[run_id]["status"] = "complete"
        _active[run_id]["finished_at"] = time.time()


def start_scenario(scenario_id: str | None = None, *, difficulty: str | None = None) -> dict[str, Any]:
    scenario = get_scenario(scenario_id) if scenario_id else pick_random_scenario(difficulty)
    if not scenario:
        raise ValueError(f"Unknown scenario: {scenario_id}")

    run_id = f"scn-{uuid.uuid4().hex[:8]}"
    record = {
        "run_id": run_id,
        "scenario_id": scenario.id,
        "title": scenario.title,
        "status": "queued",
        "phase_count": len(scenario.phases),
        "phases_done": 0,
        "current_phase": -1,
        "expected_root": scenario.expected_root,
        "expected_component": scenario.expected_component,
        "duration_sec": scenario.duration_sec,
    }
    with _lock:
        _active[run_id] = record

    threading.Thread(
        target=_run_timeline,
        args=(scenario, run_id),
        daemon=True,
        name=f"scenario-{run_id}",
    ).start()

    from rca.events import publish_event
    publish_event({
        "type": "scenario_started",
        "run_id": run_id,
        "scenario_id": scenario.id,
        "title": scenario.title,
        "story": scenario.story,
        "user_impact": scenario.user_impact,
    })

    return record


def get_run(run_id: str) -> dict[str, Any] | None:
    with _lock:
        return dict(_active.get(run_id) or {})


def list_runs(limit: int = 10) -> list[dict[str, Any]]:
    with _lock:
        runs = sorted(_active.values(), key=lambda r: r.get("started_at", 0), reverse=True)
    return runs[:limit]


def cancel_run(run_id: str) -> dict[str, Any]:
    with _lock:
        if run_id in _active:
            _active[run_id]["cancelled"] = True
            return {"run_id": run_id, "cancelled": True}
    return {"run_id": run_id, "cancelled": False}
