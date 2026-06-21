"""Enterprise graph investigation — think, spawn, probe, close at each node."""
from __future__ import annotations

import time
import uuid
from typing import Any

from rca.config import settings
from rca.harness.fixes import suggest_fixes
from rca.harness.graph_store import save_final_snapshot, save_progress, save_step_snapshot, build_investigation_graph_from_steps
from rca.kg.graph import build_fault_graph, node_info
from rca.kg.neo4j_investigation import (
    CLOSED_EXPAND,
    CLOSED_FAILED,
    CLOSED_HEALTHY,
    CLOSED_INCONCLUSIVE,
    OPEN,
    create_run,
    exists_for_kg,
    export_investigation_graph,
    finalize_run,
    list_all,
    close_all_open,
    list_open,
    neighbor_candidates,
    record_probe,
    set_state,
    spawn_hypothesis,
)
from rca.kg.neo4j_store import available as neo4j_available, ensure_seeded
from rca.probes.catalog import NODE_PROBE_MAP, PROBES, format_probe_command
from rca.probes.executor import run_probe
from rca.production_faults import get_fault, PRODUCTION_FAULTS
from rca.slm import plan_hypothesis_branch


def _classify_close(node_type: str, passed: bool | None, probe_status: str) -> str:
    """Map probe outcome → hypothesis terminal state."""
    if passed is True:
        if node_type in ("symptom", "service"):
            return CLOSED_EXPAND
        return CLOSED_HEALTHY
    if passed is False:
        return CLOSED_FAILED
    return CLOSED_INCONCLUSIVE


def _run_probe_for_kg(kg_node_id: str, g) -> dict[str, Any]:
    info = node_info(g, kg_node_id)
    probe_id = info.get("probe_id") or NODE_PROBE_MAP.get(kg_node_id, "")
    if not probe_id:
        return {
            "probe_id": "", "probe_command": "", "status": "info",
            "passed": True, "output": f"No probe — expand from {kg_node_id}",
            "kind": "expand",
        }
    result = run_probe(probe_id)
    probe_def = PROBES.get(probe_id)
    return {
        "probe_id": probe_id,
        "probe_command": format_probe_command(probe_id),
        "status": result.get("status", "error"),
        "passed": result.get("passed"),
        "output": (result.get("output") or "")[:2000],
        "latency_ms": result.get("latency_ms"),
        "kind": result.get("kind") or (probe_def.kind if probe_def else ""),
    }


def _hypothesis_to_step(h: dict, probe: dict, *, action: str, step_num: int) -> dict[str, Any]:
    return {
        "step": step_num,
        "action": action,
        "hypothesis_id": h.get("id"),
        "node_id": h.get("kg_node_id"),
        "label": h.get("label"),
        "component": h.get("component"),
        "node_type": h.get("node_type"),
        "hypothesis": h.get("hypothesis"),
        "state": h.get("state"),
        "planner_source": h.get("planner_source"),
        "planner_reason": h.get("planner_reason"),
        "probe_id": probe.get("probe_id"),
        "probe_command": probe.get("probe_command"),
        "probe_kind": probe.get("kind"),
        "status": probe.get("status") if action == "probe" else h.get("state"),
        "passed": probe.get("passed"),
        "output": probe.get("output", ""),
        "latency_ms": probe.get("latency_ms"),
    }


def run_graph_investigation(
    *,
    run_id: str | None = None,
    scenario: str = "checkout_failure",
    symptom: str = "checkout failure",
    start_kg_node: str = "symptom:checkout",
    failure_event: dict | None = None,
    max_steps: int = 18,
    max_branch: int = 4,
) -> dict[str, Any]:
    """
    Enterprise loop:
      1. THINK at active hypothesis — SLM spawns parallel child hypotheses
      2. PROBE — health check closes or expands each node
      3. Repeat until root confirmed or frontier empty
    """
    run_id = run_id or f"inv-{uuid.uuid4().hex[:8]}"
    t0 = time.time()

    if not neo4j_available():
        ensure_seeded()
    if not neo4j_available():
        from rca.harness.orchestrator import run_agent_investigation
        return run_agent_investigation(
            run_id=run_id,
            scenario=scenario,
            failure_event=failure_event,
            max_steps=max_steps,
            _linear_only=True,
        )

    ensure_seeded()
    g = build_fault_graph()

    # Always enter via symptom — builds proper parent→child tree (fault hint boosts priority only)
    effective_fault = (failure_event or {}).get("fault_hint")
    fault_def = get_fault(effective_fault) if effective_fault else None
    preferred_kg = fault_def.kg_entry_node if fault_def and fault_def.kg_entry_node in g else None

    sym_text = (failure_event or {}).get("message") or symptom
    create_run(run_id, scenario=scenario, symptom=sym_text)
    save_progress(run_id, {
        "run_id": run_id,
        "mode": "graph_investigation",
        "scenario": scenario,
        "status": "running",
        "steps": [],
        "step_count": 0,
        "investigation_graph": export_investigation_graph(run_id),
    })

    visited_kg: set[str] = set()
    executed: list[dict] = []
    root_hypothesis: dict | None = None

    # Root hypothesis
    root = spawn_hypothesis(
        run_id, start_kg_node, step=0,
        hypothesis_text=f"Incident entry: {sym_text[:120]}",
        planner_source="engine", planner_reason="Root symptom node",
        priority=1.0,
    )
    visited_kg.add(start_kg_node)

    for step in range(max_steps):
        open_hyps = list_open(run_id)
        if not open_hyps:
            break

        # Pick highest-priority OPEN hypothesis
        current = open_hyps[0]
        hyp_id = current["id"]
        kg_id = current["kg_node_id"]
        info = node_info(g, kg_id)

        # ── THINK: spawn parallel child hypotheses from KG neighbors ──
        candidates = neighbor_candidates(kg_id, visited_kg)
        closed_summary = [
            {"kg": h.get("kg_node_id"), "state": h.get("state"), "component": h.get("component")}
            for h in executed[-12:]
        ]
        branch_plan = plan_hypothesis_branch(
            current_hypothesis=current,
            neighbor_candidates=candidates,
            closed_hypotheses=closed_summary,
            symptom=sym_text,
            max_spawn=max_branch,
            preferred_kg_node=preferred_kg,
        )

        spawned_ids: list[str] = []
        for spawn in branch_plan.get("spawn", [])[:max_branch]:
            child_kg = spawn.get("kg_node_id") or spawn.get("id")
            if not child_kg or child_kg in visited_kg or exists_for_kg(run_id, child_kg):
                continue
            child = spawn_hypothesis(
                run_id, child_kg, parent_id=hyp_id, step=step + 1,
                hypothesis_text=spawn.get("hypothesis", f"Check {child_kg}"),
                planner_source=branch_plan.get("source", "rules"),
                planner_reason=spawn.get("reason", branch_plan.get("reasoning", "")),
                priority=float(spawn.get("priority", 0.5)),
            )
            visited_kg.add(child_kg)
            spawned_ids.append(child["id"])
            executed.append(_hypothesis_to_step(child, {}, action="spawn", step_num=len(executed) + 1))

        think_step = _hypothesis_to_step(current, {}, action="think", step_num=len(executed) + 1)
        think_step["spawned"] = spawned_ids
        think_step["planner_reason"] = branch_plan.get("reasoning", think_step.get("planner_reason"))
        think_step["frontier"] = [c["id"] for c in candidates[:8]]
        executed.append(think_step)

        # ── PROBE current hypothesis ──
        probe = _run_probe_for_kg(kg_id, g)
        record_probe(
            hyp_id,
            probe_id=probe.get("probe_id", ""),
            probe_command=probe.get("probe_command", ""),
            status=probe.get("status", ""),
            passed=probe.get("passed"),
            output=probe.get("output", ""),
            latency_ms=probe.get("latency_ms"),
        )

        close_state = _classify_close(info.get("type", ""), probe.get("passed"), probe.get("status", ""))
        verdict = branch_plan.get("verdict") or probe.get("output", "")[:200]
        set_state(hyp_id, close_state, verdict=verdict, probe_output=probe.get("output", ""))

        probe_step = _hypothesis_to_step({**current, "state": close_state}, probe, action="probe", step_num=len(executed) + 1)
        executed.append(probe_step)

        close_step = _hypothesis_to_step(
            {**current, "state": close_state, "planner_reason": verdict},
            probe,
            action="close",
            step_num=len(executed) + 1,
        )
        executed.append(close_step)

        # Track strongest failed infra candidate as provisional root
        if close_state == CLOSED_FAILED and info.get("type") == "infrastructure":
            root_hypothesis = {**current, "state": close_state, "probe_output": probe.get("output")}

        # Save snapshot
        graph_export = export_investigation_graph(run_id)
        save_step_snapshot(
            run_id, step + 1,
            nodes=graph_export.get("nodes", []),
            edges=graph_export.get("edges", []),
            evidence=[{"step": s.get("step"), "node": s.get("node_id"), "status": s.get("status")} for s in executed[-5:]],
            hypothesis=think_step.get("planner_reason", ""),
        )
        save_progress(run_id, {
            "run_id": run_id,
            "mode": "graph_investigation",
            "scenario": scenario,
            "status": "running",
            "steps": executed,
            "step_count": len(executed),
            "root_cause": root_hypothesis,
            "root_component": (root_hypothesis or {}).get("component"),
            "investigation_graph": graph_export,
            "kg_full": graph_export,
            "failure_event": failure_event,
            "started_at": t0,
        })

    # Close orphan hypotheses once root is confirmed
    open_remaining = list_open(run_id)
    if root_hypothesis and open_remaining:
        orphan_verdict = f"Pruned — root confirmed at {root_hypothesis.get('label')}"
        close_all_open(run_id, verdict=orphan_verdict)
        orphan_step = {
            "step": len(executed) + 1,
            "action": "orphan_close",
            "hypothesis_id": None,
            "label": "orphan cleanup",
            "planner_source": "engine",
            "planner_reason": f"Closed {len(open_remaining)} orphan hypotheses after root confirmed",
            "orphan_count": len(open_remaining),
            "orphan_ids": [h.get("id") for h in open_remaining],
        }
        executed.append(orphan_step)
        for h in open_remaining:
            executed.append(_hypothesis_to_step(
                {**h, "state": CLOSED_INCONCLUSIVE, "planner_reason": orphan_verdict},
                {},
                action="close",
                step_num=len(executed) + 1,
            ))
        graph_export = export_investigation_graph(run_id)
        save_progress(run_id, {
            "run_id": run_id,
            "mode": "graph_investigation",
            "scenario": scenario,
            "status": "running",
            "steps": executed,
            "step_count": len(executed),
            "root_cause": root_hypothesis,
            "root_component": (root_hypothesis or {}).get("component"),
            "investigation_graph": graph_export,
            "kg_full": graph_export,
            "failure_event": failure_event,
            "started_at": t0,
        })

    # Resolve root cause from last CLOSED_FAILED infra
    if not root_hypothesis:
        for h in reversed(executed):
            if h.get("state") == CLOSED_FAILED or h.get("passed") is False:
                root_hypothesis = h
                break

    root_cause = None
    if root_hypothesis:
        root_cause = {
            "node_id": root_hypothesis.get("node_id") or root_hypothesis.get("kg_node_id"),
            "hypothesis_id": root_hypothesis.get("hypothesis_id"),
            "component": root_hypothesis.get("component"),
            "label": root_hypothesis.get("label"),
            "fault_evidence": (root_hypothesis.get("output") or "")[:500],
            "terminal": True,
        }

    fixes = suggest_fixes(
        root_cause.get("component") if root_cause else None,
        effective_fault,
    )

    graph_export = export_investigation_graph(run_id)
    finalize_run(run_id, root_hyp_id=root_hypothesis.get("hypothesis_id") if root_hypothesis else None)

    result = {
        "run_id": run_id,
        "mode": "graph_investigation",
        "scenario": scenario,
        "failure_event": failure_event,
        "started_at": t0,
        "observability_mode": settings.observability_mode,
        "steps": executed,
        "step_count": len(executed),
        "hypotheses": graph_export.get("hypotheses", []),
        "investigation_graph": graph_export,
        "root_cause": root_cause,
        "root_component": root_cause.get("component") if root_cause else None,
        "fixes": fixes,
        "latency_sec": round(time.time() - t0, 2),
        "explanation": _explain(graph_export, root_cause),
        "kg": graph_export,
        "kg_full": graph_export,
    }
    save_final_snapshot(run_id, result)
    save_progress(run_id, {**result, "status": "complete"})
    return result


def _explain(graph: dict, root: dict | None) -> str:
    stats = graph.get("stats", {})
    if not root:
        return f"Graph investigation inconclusive — {stats.get('total', 0)} hypotheses, {stats.get('open', 0)} still open."
    return (
        f"Graph investigation closed **{root.get('label')}** ({root.get('component')}) "
        f"after probing {stats.get('total', 0)} hypotheses "
        f"({stats.get('closed_failed', 0)} failed paths confirmed)."
    )
