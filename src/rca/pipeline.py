"""End-to-end RCA pipeline orchestrator.

Runs one incident case through the full flow:
    snapshot -> replay -> wait for agents -> merge -> hypothesis -> persist

Usage:
    python -m rca.pipeline --case checkoutservice_cpu/1
    python -m rca.pipeline --case checkoutservice_cpu/1 --no-wait-agents  # offline test
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
import uuid

from rca.bus import channel, purge_queues
from rca.config import settings
from rca.db import models as db
from rca.hypothesis import run_hypothesis_testing
from rca.merge import collect_and_merge, merge_findings
from rca.fault_injector import inject_infra_fault, make_injector
from rca.harness.orchestrator import run_agent_investigation
from rca.live_collector import run_live_collection
from rca.replay_engine import replay
from rca.snapshot import load_snapshot
from rca.store import RunState


def _score_offline(snapshot) -> dict:
    """Run agents in-process (no RabbitMQ) for offline / CI testing."""
    import math
    from rca import replay_engine as re
    from rca.agents.metrics_agent import MetricsAgent
    from rca.agents.log_agent import LogAgent
    from rca.agents.trace_agent import TraceAgent

    start, end = snapshot.time_bounds()
    W = settings.replay_window_seconds
    n = max(1, math.ceil((end - start) / W))

    def build(fn, df):
        wins = []
        for i in range(n):
            ws = start + i * W
            p = fn(df, ws, ws + W)
            if p:
                p["sim_time"] = ws
                wins.append(p)
        cut = max(1, int(len(wins) * 0.4))
        return wins[:cut], wins[cut:]

    findings = {}
    for Agent, fn, df in [
        (MetricsAgent, re._metrics_payload, snapshot.metrics_df),
        (LogAgent, re._logs_payload, snapshot.logs_df),
        (TraceAgent, re._traces_payload, snapshot.traces_df),
    ]:
        b, a = build(fn, df)
        res = Agent().score(b, a)
        scores = res.get("scores", {})
        from rca.agents.base import normalize_scores
        norm = normalize_scores(scores)
        details = res.get("details", {})
        ranking = [
            {"service": svc, "score": round(norm.get(svc, 0.0), 4),
             "raw": round(scores.get(svc, 0.0), 4), "reason": details.get(svc, "")}
            for svc in sorted(scores, key=lambda s: scores[s], reverse=True)
        ]
        findings[Agent().name] = {
            "agent": Agent().name,
            "modality": Agent().modality,
            "case_id": snapshot.case_id,
            "ranking": ranking,
            "top_service": ranking[0]["service"] if ranking else None,
            "suspected_fault": res.get("suspected_fault"),
            "signals": res.get("signals") or [],
            "ts": time.time(),
        }
    return findings


def run_live(
    service: str = "checkoutservice",
    fault: str = "cpu",
    run_id: str | None = None,
    agent_timeout: float = 180.0,
) -> dict:
    """Run RCA against a live Docker CPU hog (no static RCAEval files)."""
    t0 = time.time()
    run_id = run_id or f"live-{uuid.uuid4().hex[:8]}"
    case_id = f"live_{service}_{fault}"

    print("=== RCA Pipeline (LIVE) ===")
    print(f"  run_id      : {run_id}")
    print(f"  case        : {case_id}")
    print(f"  fault target: {service} ({fault})")
    print(f"  mode        : live Docker -> RabbitMQ -> agents")

    state = RunState(run_id)
    state.set_meta({
        "case_id": case_id,
        "root_cause_gt": service,
        "fault_type_gt": fault,
        "mode": "live",
        "started_at": t0,
    })

    inject = make_injector(fault, service, duration_sec=settings.live_fault_duration_sec)
    purge_queues()
    emitted = run_live_collection(
        run_id, case_id,
        baseline_sec=settings.live_baseline_sec,
        anomaly_sec=settings.live_anomaly_sec,
        window_seconds=settings.replay_window_seconds,
        inject_fn=inject,
    )
    print(f"  collected {emitted} live events")

    print(f"  waiting for agents (timeout={agent_timeout}s)...")
    agent_findings = RunState(run_id).wait_for_findings(timeout=agent_timeout)
    missing = [a for a, f in agent_findings.items() if not f]
    if missing:
        raise RuntimeError(f"Agents did not report findings: {missing}. Run `make agents` first.")

    merged = merge_findings(agent_findings)
    print("  running hypothesis testing...")
    result = run_hypothesis_testing(
        merged, run_id,
        case_id=case_id,
        ground_truth=service,
        fault_gt=fault,
    )

    latency = time.time() - t0
    hit1 = service == result.get("top_service")
    hitk = service in (result.get("top_k") or [])

    print(f"\n--- RCA Result (LIVE) ---")
    print(f"  predicted   : {result.get('top_service')} (fault: {result.get('suspected_fault')})")
    print(f"  injected at : {service} ({fault})")
    print(f"  hit@1       : {hit1}")
    print(f"  hit@k       : {hitk}  top_k={result.get('top_k')}")
    print(f"  latency     : {latency:.1f}s")
    if result.get("graph_path"):
        print(f"  graph       : {result['graph_path']}")
    print(f"\n  {result.get('explanation', '')[:300]}")

    try:
        row_id, backend = db.save_run(
            run_id, case_id, result,
            root_cause_gt=service,
            fault_type_gt=fault,
            latency_sec=latency,
            agent_findings=agent_findings,
            merged_evidence=merged,
        )
        print(f"  saved to {backend} (id={row_id})")
    except Exception as exc:
        print(f"  run history save failed: {exc}")

    state.set_meta({
        "case_id": case_id,
        "root_cause_gt": service,
        "fault_type_gt": fault,
        "mode": "live",
        "result": result,
        "merged": merged,
        "latency_sec": latency,
        "finished_at": time.time(),
    })

    return {
        "run_id": run_id,
        "case_id": case_id,
        "ground_truth": service,
        "result": result,
        "hit_at_1": hit1,
        "latency_sec": latency,
    }


def run_case(
    case: str,
    run_id: str | None = None,
    *,
    offline: bool = False,
    speedup: float | None = None,
    agent_timeout: float = 120.0,
) -> dict:
    """Execute the full RCA pipeline for one case folder."""
    t0 = time.time()
    run_id = run_id or f"run-{uuid.uuid4().hex[:8]}"
    case_path = settings.data_path / settings.dataset / case
    snapshot = load_snapshot(case_path)

    print(f"=== RCA Pipeline ===")
    print(f"  run_id     : {run_id}")
    print(f"  case       : {snapshot.case_id}")
    print(f"  ground truth: {snapshot.root_cause_service} ({snapshot.fault_type})")
    print(f"  inject_time: {snapshot.inject_time}")

    state = RunState(run_id)
    state.set_meta({
        "case_id": snapshot.case_id,
        "root_cause_gt": snapshot.root_cause_service,
        "fault_type_gt": snapshot.fault_type,
        "inject_time": snapshot.inject_time,
        "started_at": t0,
    })

    agent_findings: dict = {}
    merged: dict = {}

    if offline:
        print("  mode: offline (in-process scoring, no broker)")
        agent_findings = _score_offline(snapshot)
        merged = merge_findings(agent_findings)
    else:
        print("  mode: live (replay -> RabbitMQ -> agents)")
        purge_queues()
        with channel() as ch:
            emitted = replay(snapshot, run_id, ch, speedup=speedup)
            print(f"  replayed {emitted} events")
        print(f"  waiting for agents (timeout={agent_timeout}s)...")
        agent_findings = RunState(run_id).wait_for_findings(timeout=agent_timeout)
        missing = [a for a, f in agent_findings.items() if not f]
        if missing:
            print(f"  WARNING: no findings from {missing}; falling back to offline scoring")
            agent_findings = _score_offline(snapshot)
        merged = merge_findings(agent_findings)

    print("  running hypothesis testing...")
    result = run_hypothesis_testing(
        merged, run_id,
        case_id=snapshot.case_id,
        ground_truth=snapshot.root_cause_service,
        fault_gt=snapshot.fault_type,
    )

    latency = time.time() - t0
    hit1 = snapshot.root_cause_service == result.get("top_service")
    hitk = snapshot.root_cause_service in (result.get("top_k") or [])

    print(f"\n--- RCA Result ---")
    print(f"  predicted   : {result.get('top_service')} (fault: {result.get('suspected_fault')})")
    print(f"  ground truth: {snapshot.root_cause_service} ({snapshot.fault_type})")
    print(f"  hit@1       : {hit1}")
    print(f"  hit@k       : {hitk}  top_k={result.get('top_k')}")
    print(f"  latency     : {latency:.1f}s")
    if result.get("graph_path"):
        print(f"  graph       : {result['graph_path']}")
    print(f"\n  {result.get('explanation', '')[:300]}")

    # Persist run history (Postgres if reachable, else SQLite fallback).
    try:
        row_id, backend = db.save_run(
            run_id, snapshot.case_id, result,
            root_cause_gt=snapshot.root_cause_service,
            fault_type_gt=snapshot.fault_type,
            latency_sec=latency,
            agent_findings=agent_findings,
            merged_evidence=merged,
        )
        if backend == "postgres":
            print(f"  saved to Postgres (run_id={run_id}, id={row_id})")
        else:
            from rca.db.models import SQLITE_PATH
            print(f"  saved to SQLite: {SQLITE_PATH} (id={row_id})")
            if not offline:
                print(
                    f"  tip: for Postgres run history, start infra with `make up` "
                    f"(port {settings.postgres_port}). Offline runs use SQLite automatically."
                )
    except Exception as exc:
        print(f"  run history save failed: {exc}")

    # Also cache the final result in Redis for the dashboard.
    state.set_meta({
        "case_id": snapshot.case_id,
        "root_cause_gt": snapshot.root_cause_service,
        "fault_type_gt": snapshot.fault_type,
        "result": result,
        "merged": merged,
        "latency_sec": latency,
        "finished_at": time.time(),
    })

    return {
        "run_id": run_id,
        "case_id": snapshot.case_id,
        "ground_truth": snapshot.root_cause_service,
        "result": result,
        "merged": merged,
        "agent_findings": agent_findings,
        "hit_at_1": hit1,
        "latency_sec": latency,
    }


def run_investigation(
    fault: str | None = None,
    scenario: str = "checkout_failure",
    run_id: str | None = None,
    settle_sec: float = 8.0,
    failure_event: dict | None = None,
) -> dict:
    """KG investigation — observability-first (Datadog/SQS), optional legacy inject."""
    from rca.config import settings

    t0 = time.time()
    run_id = run_id or f"inv-{uuid.uuid4().hex[:8]}"

    print("=== Harness Agent Investigation ===")
    print(f"  run_id      : {run_id}")
    print(f"  scenario : {scenario}")
    if failure_event:
        print(f"  event    : {failure_event.get('source')} / {failure_event.get('service')}")
    elif fault:
        print(f"  fault    : {fault}")

    inject = fault if fault and not settings.observability_mode else None
    inv = run_agent_investigation(
        run_id=run_id,
        inject_fault=inject,
        failure_event=failure_event,
        scenario=scenario,
    )
    latency = time.time() - t0

    root = inv.get("root_cause") or {}
    predicted = root.get("component") or root.get("label") or "unknown"
    case_id = f"kg_{scenario}_{fault or 'probe'}"

    result = {
        "top_service": predicted,
        "top_k": [predicted],
        "suspected_fault": fault or "unknown",
        "explanation": inv.get("explanation", ""),
        "investigation": inv,
        "kg_investigation": inv,
        "root_component": inv.get("root_component"),
    }

    print(f"\n--- Harness Agent Result ---")
    print(f"  root cause : {predicted}")
    print(f"  component  : {inv.get('root_component')}")
    print(f"  steps      : {inv.get('step_count')}")
    print(f"  fixes      : {len(inv.get('fixes', []))}")
    print(f"  latency    : {latency:.1f}s")
    for step in inv.get("steps", [])[:6]:
        print(f"    [{step.get('step')}] {step.get('label')}: {step.get('status')} "
              f"({step.get('probe_id', '—')})")

    try:
        RunState(run_id).set_meta({
            "case_id": case_id,
            "mode": "kg_investigate",
            "fault_type_gt": fault,
            "result": result,
            "latency_sec": latency,
            "finished_at": time.time(),
        })
    except Exception as exc:
        print(f"  redis meta skipped: {exc}")

    try:
        db.save_run(
            run_id, case_id, result,
            root_cause_gt=predicted,
            fault_type_gt=fault,
            latency_sec=latency,
            merged_evidence={
                "kg": inv.get("kg"),
                "steps": inv.get("steps"),
                "investigation": inv,
                "fixes": inv.get("fixes"),
                "hypotheses": inv.get("hypotheses"),
            },
        )
    except Exception as exc:
        print(f"  save failed: {exc}")

    return {"run_id": run_id, "result": result, "investigation": inv, "latency_sec": latency}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the RCA Eval Agent pipeline")
    parser.add_argument("--case", default="checkoutservice_cpu/1")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--offline", action="store_true",
                        help="score in-process without RabbitMQ/agents")
    parser.add_argument("--live", action="store_true",
                        help="use live Docker demo instead of RCAEval replay")
    parser.add_argument("--service", default="checkoutservice",
                        help="live fault target service")
    parser.add_argument("--fault", default="cpu",
                        help="live fault type: cpu, mem, disk, io, socket, delay, fork")
    parser.add_argument("--speedup", type=float, default=None)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--investigate", action="store_true",
                        help="KG probe investigation (Docker-local)")
    parser.add_argument("--scenario", default="checkout_failure")
    parser.add_argument("--inject-fault", default=None,
                        help="inject production fault before KG investigate (e.g. postgres_down, dns_failure, tls_expired, redis_down)")
    args = parser.parse_args()

    if args.investigate:
        outcome = run_investigation(
            fault=args.inject_fault,
            scenario=args.scenario,
            run_id=args.run_id,
        )
        sys.exit(0 if outcome.get("investigation", {}).get("root_cause") else 1)
    elif args.live:
        outcome = run_live(
            service=args.service,
            fault=args.fault,
            run_id=args.run_id,
            agent_timeout=args.timeout,
        )
    else:
        outcome = run_case(
            args.case,
            run_id=args.run_id,
            offline=args.offline,
            speedup=args.speedup,
            agent_timeout=args.timeout,
        )
    sys.exit(0 if outcome.get("hit_at_1") else 1)


if __name__ == "__main__":
    main()
