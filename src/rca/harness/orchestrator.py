"""Autonomous RCA orchestrator — discover, probe, backtrack, graph snapshots, fixes."""
from __future__ import annotations

import time
import uuid
from typing import Any

from rca.harness.discovery import discover_stack, service_health_urls
from rca.harness.fixes import suggest_fixes
from rca.harness.graph_store import (
    build_investigation_graph_from_steps,
    save_final_snapshot,
    save_progress,
    save_step_snapshot,
)
from rca.harness.network import network_hop_diagram
from rca.kg.graph import build_fault_graph, neighbors, node_info
from rca.kg.investigator import run_kg_investigation
from rca.probes.catalog import NODE_PROBE_MAP, PROBES, export_kg_graph, format_probe_command
from rca.probes.executor import run_probe
from rca.production_faults import get_fault, PRODUCTION_FAULTS
from rca.slm import pick_next_node

# Orbit node id → probe ids for manual harness clicks
ORBIT_PROBE_MAP: dict[str, list[str]] = {
    "docker-grep": ["grep_checkout_errors", "grep_cartservice_redis", "grep_payment_secrets"],
    "docker-cli": ["redis_ping", "postgres_ping", "rabbitmq_ping"],
    "network": ["grep_checkout_errors", "health_checkoutservice"],
    "dns": ["dns_resolve_check", "grep_frontend_dns_errors"],
    "tls": ["tls_check", "grep_frontend_tls_errors"],
    "postgres": ["postgres_ping", "postgres_connections", "grep_checkout_db_errors"],
    "redis": ["redis_ping", "redis_memory", "grep_cartservice_redis"],
    "rabbitmq": ["rabbitmq_ping", "rabbitmq_queues", "grep_checkout_mq_errors"],
    "aws": ["aws_sts_check", "aws_iam_check"],
    "secrets": ["aws_secret_check", "grep_payment_secrets"],
    "s3": ["s3_health_check"],
    "circuit": ["grep_checkout_circuit", "health_checkoutservice"],
    "config": ["grep_payment_config", "health_paymentservice"],
    "ratelimit": ["rate_limit_check", "grep_frontend_rate_errors"],
}

REACH_PLANS = [
    {"name": "direct_health", "desc": "HTTP /health on service"},
    {"name": "container_inspect", "desc": "docker inspect container state"},
    {"name": "log_grep", "desc": "grep recent error logs"},
]


def run_orbit_probes(orbit_id: str) -> list[dict[str, Any]]:
    probe_ids = ORBIT_PROBE_MAP.get(orbit_id, [])
    if not probe_ids:
        return [{"error": f"No probes mapped for orbit node: {orbit_id}"}]
    return [run_probe(pid) for pid in probe_ids[:3]]


def _try_reach_service(service: str, plan: dict, max_retries: int = 3) -> dict[str, Any]:
    urls = service_health_urls()
    url = urls.get(service)
    attempts = []
    for i in range(max_retries):
        if plan["name"] == "direct_health" and url:
            from rca.harness.network import _probe_url
            result = _probe_url(url)
            attempts.append({"plan": plan["name"], "attempt": i + 1, **result})
            if result.get("ok"):
                return {"reachable": True, "plan": plan["name"], "attempts": attempts}
        elif plan["name"] == "log_grep":
            probe_id = f"grep_{service.replace('service', '')}_errors" if "checkout" in service else f"grep_{service}_redis"
            if probe_id not in PROBES:
                probe_id = "grep_checkout_errors"
            r = run_probe(probe_id)
            attempts.append({"plan": plan["name"], "attempt": i + 1, "probe": probe_id, **r})
            if r.get("passed"):
                return {"reachable": True, "plan": plan["name"], "attempts": attempts}
        time.sleep(0.5 * (i + 1))
    return {"reachable": False, "attempts": attempts}


def run_agent_investigation(
    *,
    run_id: str | None = None,
    inject_fault: str | None = None,
    failure_event: dict[str, Any] | None = None,
    scenario: str = "checkout_failure",
    max_steps: int = 16,
    max_retries: int = 3,
    use_backtrack: bool = True,
    _linear_only: bool = False,
) -> dict[str, Any]:
    """Full harness agent loop — graph investigation when Neo4j enabled."""
    from rca.config import settings

    if (
        not _linear_only
        and settings.investigation_engine == "graph"
        and settings.neo4j_enabled
    ):
        from rca.kg.investigation_engine import run_graph_investigation
        return run_graph_investigation(
            run_id=run_id,
            scenario=scenario,
            symptom=scenario.replace("_", " "),
            failure_event=failure_event,
            max_steps=max_steps,
        )

    run_id = run_id or f"inv-{uuid.uuid4().hex[:8]}"
    t0 = time.time()

    fault_hint = (failure_event or {}).get("fault_hint") if failure_event else None
    effective_fault = inject_fault or fault_hint

    if inject_fault and not settings.observability_mode:
        from rca.fault_injector import inject_production_fault
        inject_production_fault(inject_fault)
        time.sleep(6)

    discovery = discover_stack()
    net = network_hop_diagram()
    g = build_fault_graph()
    fault_def = get_fault(effective_fault) if effective_fault else None
    if failure_event and failure_event.get("service") and not fault_def:
        svc = failure_event["service"]
        for fid, fdef in PRODUCTION_FAULTS.items():
            if fdef.owner_service == svc or svc.endswith(fdef.owner_service):
                fault_def = fdef
                effective_fault = fid
                break

    start = fault_def.kg_entry_node if fault_def and fault_def.kg_entry_node in g else "symptom:checkout"
    visited: set[str] = set()
    frontier: list[str] = [start]
    if fault_def:
        owner = f"node:{fault_def.owner_service}"
        if owner in g:
            frontier.insert(0, owner)

    executed: list[dict] = []
    evidence: list[dict] = []
    backtrack_stack: list[str] = []
    hypotheses: list[dict] = []
    root_cause: dict | None = None
    backtrack_events = 0

    save_progress(run_id, {
        "run_id": run_id,
        "mode": "agent_orchestrator",
        "scenario": scenario,
        "status": "running",
        "steps": [],
        "step_count": 0,
        "investigation_graph": build_investigation_graph_from_steps([]),
    })

    for step in range(max_steps):
        candidates = []
        for nid in frontier:
            if nid in visited or nid not in g:
                continue
            info = node_info(g, nid)
            candidates.append({
                "id": nid,
                "label": info.get("label", nid),
                "type": info.get("type", ""),
                "component": info.get("component", ""),
                "probe_id": info.get("probe_id", ""),
            })

        if not candidates:
            if use_backtrack and backtrack_stack:
                bt_node = backtrack_stack.pop()
                bt_info = node_info(g, bt_node)
                backtrack_events += 1
                executed.append({
                    "step": len(executed) + 1,
                    "action": "backtrack",
                    "node_id": bt_node,
                    "label": bt_info.get("label", bt_node),
                    "component": bt_info.get("component", ""),
                    "status": "backtrack",
                    "passed": None,
                    "output": f"Dead end — backtracking to {bt_info.get('label', bt_node)}",
                    "planner_source": "harness",
                    "planner_reason": "Frontier exhausted without terminal root cause",
                    "frontier": [],
                })
                frontier = [bt_node]
                continue
            break

        plan = pick_next_node(candidates, executed, symptom=scenario)
        next_id = plan.get("node_id") or candidates[0]["id"]

        visited.add(next_id)
        info = node_info(g, next_id)
        comp = info.get("component", "")
        probe_id = info.get("probe_id") or NODE_PROBE_MAP.get(next_id, "")

        hyp = {
            "step": step + 1,
            "node_id": next_id,
            "hypothesis": f"{info.get('label')} may explain checkout failure",
            "component": comp,
            "confidence": 0.5 + 0.05 * step,
        }
        hypotheses.append(hyp)

        step_rec: dict[str, Any] = {
            "step": len(executed) + 1,
            "action": "plan",
            "node_id": next_id,
            "label": info.get("label", next_id),
            "node_type": info.get("type", ""),
            "component": comp,
            "hypothesis": hyp["hypothesis"],
            "probe_id": probe_id,
            "status": "planned",
            "passed": None,
            "output": "",
            "reach_attempts": [],
            "planner_source": plan.get("source", "rules"),
            "planner_reason": plan.get("reason", ""),
            "frontier": plan.get("frontier") or [c["id"] for c in candidates],
        }

        # Service nodes: try reachability with multiple plans before deep probes.
        if info.get("type") == "service" and comp in service_health_urls():
            health_url = service_health_urls().get(comp, "")
            for plan in REACH_PLANS:
                reach = _try_reach_service(comp, plan, max_retries=max_retries)
                step_rec["reach_attempts"].append(reach)
                if plan["name"] == "direct_health" and health_url:
                    step_rec["probe_command"] = f"curl -sf {health_url}"
                    step_rec["probe_kind"] = "http"
                elif plan["name"] == "log_grep":
                    gid = f"grep_{comp.replace('service', '')}_errors" if "checkout" in comp else f"grep_{comp}_redis"
                    if gid not in PROBES:
                        gid = "grep_checkout_errors"
                    step_rec["probe_command"] = format_probe_command(gid)
                    step_rec["probe_kind"] = "docker_logs_grep"
                if reach.get("reachable"):
                    step_rec["status"] = "pass"
                    step_rec["passed"] = True
                    step_rec["output"] = f"Service reachable via {reach.get('plan')}"
                    step_rec["action"] = "probe"
                    break
            if step_rec["passed"] is None:
                step_rec.update({
                    "action": "probe",
                    "status": "fail",
                    "passed": False,
                    "output": "Service unreachable after retries — escalating to logs/network",
                })

        if probe_id and step_rec.get("passed") is not False:
            result = run_probe(probe_id)
            probe_def = PROBES.get(probe_id)
            step_rec.update({
                "action": "probe",
                "status": result.get("status", "error"),
                "passed": result.get("passed"),
                "output": (result.get("output") or "")[:2000],
                "latency_ms": result.get("latency_ms"),
                "probe_label": result.get("label"),
                "probe_kind": result.get("kind") or (probe_def.kind if probe_def else ""),
                "probe_command": format_probe_command(probe_id),
            })
        elif not probe_id and step_rec.get("passed") is None:
            step_rec.update({
                "action": "expand",
                "status": "info",
                "passed": True,
                "output": f"Expanding from {next_id}",
            })

        executed.append(step_rec)
        try:
            from rca.kg import neo4j_store
            if neo4j_store.available():
                neo4j_store.record_step(
                    run_id, step_rec["step"], next_id,
                    status=step_rec.get("status", ""),
                    probe_command=step_rec.get("probe_command", ""),
                    planner_source=step_rec.get("planner_source", ""),
                    planner_reason=step_rec.get("planner_reason", ""),
                )
        except Exception:
            pass
        evidence.append({
            "step": step + 1,
            "node": next_id,
            "probe": probe_id,
            "status": step_rec.get("status"),
            "snippet": (step_rec.get("output") or "")[:300],
        })

        # Graph snapshot per step
        kg_nodes = [{"id": e["node_id"], "label": e.get("label"), "status": e.get("status"),
                     "component": e.get("component")} for e in executed]
        kg_edges = [{"from": executed[i]["node_id"], "to": executed[i + 1]["node_id"]}
                    for i in range(len(executed) - 1)]
        save_step_snapshot(run_id, step + 1, nodes=kg_nodes, edges=kg_edges,
                           evidence=evidence, hypothesis=hyp["hypothesis"])
        inv_graph = build_investigation_graph_from_steps(executed)
        save_progress(run_id, {
            "run_id": run_id,
            "mode": "agent_orchestrator",
            "scenario": scenario,
            "status": "running",
            "steps": executed,
            "step_count": len(executed),
            "root_cause": root_cause,
            "root_component": root_cause.get("component") if root_cause else None,
            "investigation_graph": inv_graph,
            "kg_full": inv_graph,
            "failure_event": failure_event,
            "started_at": t0,
        })

        # Terminal leaf
        if step_rec.get("passed") is False and info.get("type") in ("infrastructure", "service"):
            nbrs = [n for n in neighbors(g, next_id) if n not in visited]
            if not nbrs or step >= max_steps - 2:
                root_cause = {
                    "node_id": next_id,
                    "component": comp,
                    "label": info.get("label"),
                    "fault_evidence": step_rec.get("output", "")[:500],
                    "terminal": True,
                }
                break

        # Expand frontier or backtrack
        new_frontier = list(neighbors(g, next_id))
        if step_rec.get("passed") is True:
            frontier = [n for n in new_frontier if n not in visited]
        else:
            if use_backtrack:
                backtrack_stack.extend(n for n in frontier if n not in visited and n != next_id)
            frontier = [n for n in new_frontier if n not in visited]

    if not root_cause:
        for rec in reversed(executed):
            if rec.get("passed") is False:
                root_cause = {
                    "node_id": rec["node_id"],
                    "component": rec.get("component"),
                    "label": rec.get("label"),
                    "fault_evidence": rec.get("output", "")[:500],
                    "terminal": True,
                }
                break

    fixes = suggest_fixes(
        root_cause.get("component") if root_cause else None,
        effective_fault,
    )

    result = {
        "run_id": run_id,
        "scenario": scenario,
        "inject_fault": effective_fault,
        "failure_event": failure_event,
        "observability_mode": settings.observability_mode,
        "mode": "agent_orchestrator",
        "discovery": discovery,
        "network": net,
        "hypotheses": hypotheses,
        "steps": executed,
        "step_count": len(executed),
        "evidence": evidence,
        "root_cause": root_cause,
        "root_component": root_cause.get("component") if root_cause else None,
        "fixes": fixes,
        "backtrack_count": backtrack_events,
        "latency_sec": round(time.time() - t0, 2),
        "explanation": _explain(executed, root_cause, fixes),
    }
    kg_full = export_kg_graph()
    visited_ids = list(visited)
    for n in kg_full["nodes"]:
        nid = n["id"]
        if nid in visited_ids:
            n["visit_state"] = "visited"
            for rec in executed:
                if rec.get("node_id") == nid and rec.get("action") != "backtrack":
                    n["status"] = rec.get("status")
                    break
        elif nid in frontier:
            n["visit_state"] = "frontier"
        else:
            n["visit_state"] = "unvisited"
    result["kg_full"] = kg_full
    result["kg_state"] = {"visited": visited_ids, "frontier": frontier}
    result["kg"] = {
        "nodes": [{"id": e["node_id"], "label": e.get("label"), "status": e.get("status"),
                   "component": e.get("component")} for e in executed],
        "edges": [{"from": executed[i]["node_id"], "to": executed[i + 1]["node_id"]}
                  for i in range(len(executed) - 1)],
    }
    result["investigation_graph"] = build_investigation_graph_from_steps(executed)
    result["status"] = "complete"
    result["started_at"] = t0
    result["failure_event"] = failure_event
    save_final_snapshot(run_id, result)
    save_progress(run_id, result)
    return result


def _explain(executed: list, root: dict | None, fixes: list) -> str:
    if not root:
        return "Agent investigation inconclusive — review evidence and re-run with fault context."
    fix_txt = "; ".join(f["label"] for f in fixes[:2]) if fixes else "manual triage"
    return (
        f"Harness agent identified **{root.get('label')}** ({root.get('component')}) "
        f"after {len(executed)} steps. Suggested fixes: {fix_txt}."
    )
