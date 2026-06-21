"""KG hypothesis investigator: traverse fault graph, execute probes, find leaf root cause."""
from __future__ import annotations

import time
import uuid
from typing import Any

import networkx as nx

from rca.kg.graph import build_fault_graph, neighbors, node_info
from rca.probes.catalog import NODE_PROBE_MAP, format_probe_command, probe_for_node
from rca.probes.executor import run_probe
from rca.production_faults import get_fault
from rca.slm import pick_next_node


def run_kg_investigation(
    *,
    run_id: str | None = None,
    start_node: str = "symptom:checkout",
    scenario: str | None = None,
    inject_fault: str | None = None,
    max_steps: int = 14,
) -> dict[str, Any]:
    """Walk KG: hypothesis → probe → expand neighbors → terminal leaf."""
    run_id = run_id or f"inv-{uuid.uuid4().hex[:8]}"
    g = build_fault_graph()
    fault_def = get_fault(inject_fault) if inject_fault else None
    if fault_def and fault_def.kg_entry_node in g:
        start_node = fault_def.kg_entry_node
    executed: list[dict[str, Any]] = []
    visited: set[str] = set()
    frontier: list[str] = [start_node]
    if fault_def:
        owner_node = f"node:{fault_def.owner_service}"
        if owner_node in g and owner_node not in frontier:
            frontier.insert(0, owner_node)
    root_cause: dict[str, Any] | None = None

    t0 = time.time()

    for step in range(max_steps):
        # Build frontier candidates with metadata.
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
            break

        # SLM / rules pick next node.
        plan = pick_next_node(candidates, executed, symptom=scenario or "checkout failure")
        next_id = plan.get("node_id") or candidates[0]["id"]

        visited.add(next_id)
        info = node_info(g, next_id)
        probe_id = info.get("probe_id") or NODE_PROBE_MAP.get(next_id)

        step_record: dict[str, Any] = {
            "step": len(executed) + 1,
            "action": "plan",
            "node_id": next_id,
            "label": info.get("label", next_id),
            "node_type": info.get("type", ""),
            "component": info.get("component", ""),
            "hypothesis": f"Checking {info.get('label', next_id)}",
            "probe_id": probe_id,
            "status": "planned",
            "passed": None,
            "output": "",
            "planner_source": plan.get("source", "rules"),
            "planner_reason": plan.get("reason", ""),
            "frontier": plan.get("frontier") or [c["id"] for c in candidates],
        }

        if probe_id:
            result = run_probe(probe_id)
            step_record.update({
                "action": "probe",
                "status": result.get("status", "error"),
                "passed": result.get("passed"),
                "output": result.get("output", "")[:2000],
                "latency_ms": result.get("latency_ms"),
                "probe_label": result.get("label"),
                "probe_kind": result.get("kind"),
                "probe_command": format_probe_command(probe_id),
            })
        else:
            # Symptom / grouping node — no probe, expand only.
            step_record.update({
                "action": "expand",
                "status": "info",
                "passed": True,
                "output": f"Expanding fault region from {next_id}",
            })

        executed.append(step_record)

        # Terminal leaf: failed infra probe with no unexplored upstream.
        if step_record.get("passed") is False and info.get("type") == "infrastructure":
            nbrs = [n for n in neighbors(g, next_id) if n not in visited]
            if not nbrs or step >= max_steps - 2:
                root_cause = {
                    "node_id": next_id,
                    "component": info.get("component"),
                    "label": info.get("label"),
                    "fault_evidence": step_record.get("output", "")[:500],
                    "terminal": True,
                }
                break

        # Expand frontier: neighbors of failed nodes, else downstream from current.
        new_frontier: list[str] = []
        if step_record.get("passed") is False:
            new_frontier.extend(neighbors(g, next_id))
        else:
            new_frontier.extend(neighbors(g, next_id))

        # Always keep sibling services in checkout path.
        for n in list(g.successors(start_node)):
            if n not in visited:
                new_frontier.append(n)

        frontier = [n for n in new_frontier if n not in visited]

    if not root_cause and executed:
        # Last failed step as root.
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

    kg_export = _export_kg_state(g, executed, visited)

    return {
        "run_id": run_id,
        "scenario": scenario,
        "steps": executed,
        "step_count": len(executed),
        "root_cause": root_cause,
        "root_component": root_cause.get("component") if root_cause else None,
        "root_label": root_cause.get("label") if root_cause else None,
        "latency_sec": round(time.time() - t0, 2),
        "kg": kg_export,
        "explanation": _build_explanation(executed, root_cause),
    }


def _export_kg_state(g: nx.DiGraph, executed: list, visited: set) -> dict:
    status_map = {e["node_id"]: e.get("status") for e in executed}
    nodes = []
    for nid in visited:
        if nid not in g:
            continue
        d = dict(g.nodes[nid])
        nodes.append({
            "id": nid,
            "label": d.get("label", nid),
            "type": d.get("type"),
            "component": d.get("component"),
            "status": status_map.get(nid, "visited"),
        })
    edges = [{"from": u, "to": v} for u, v in g.edges() if u in visited or v in visited]
    return {"nodes": nodes, "edges": edges}


def _build_explanation(executed: list, root_cause: dict | None) -> str:
    if not root_cause:
        return "Investigation inconclusive — no terminal fault leaf identified."
    lines = [
        f"**KG Investigation complete.** Terminal node: **{root_cause.get('label')}** "
        f"({root_cause.get('component')}).",
        f"Evidence: `{root_cause.get('fault_evidence', '')[:200]}`",
        f"Executed {len(executed)} probe steps across the fault graph.",
    ]
    return " ".join(lines)
