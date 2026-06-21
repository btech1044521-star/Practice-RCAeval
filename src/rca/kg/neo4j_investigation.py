"""Neo4j investigation graph — hypothesis nodes with open/close lifecycle.

Enterprise model:
  InvestigationRun → Hypothesis* → TARGETS → KGNode (canonical topology)
  Hypothesis states: open → probing → closed_healthy | closed_failed | closed_expand
"""
from __future__ import annotations

import logging
import time
import uuid
from enum import Enum
from typing import Any, Optional

from rca.config import settings
from rca.kg.neo4j_store import available, ensure_seeded, get_driver, get_neighbors, get_node
from rca.probes.catalog import NODE_PROBE_MAP, format_probe_command

log = logging.getLogger(__name__)

# Hypothesis lifecycle states
OPEN = "open"
PROBING = "probing"
CLOSED_HEALTHY = "closed_healthy"      # health check passed — ruled out
CLOSED_FAILED = "closed_failed"        # health check failed — fault candidate
CLOSED_EXPAND = "closed_expand"        # pass-through — expand downstream
CLOSED_INCONCLUSIVE = "closed_inconclusive"


class HypothesisState(str, Enum):
    OPEN = OPEN
    PROBING = PROBING
    CLOSED_HEALTHY = CLOSED_HEALTHY
    CLOSED_FAILED = CLOSED_FAILED
    CLOSED_EXPAND = CLOSED_EXPAND
    CLOSED_INCONCLUSIVE = CLOSED_INCONCLUSIVE


def create_run(run_id: str, *, scenario: str = "", symptom: str = "") -> dict[str, Any]:
    if not available():
        return {"run_id": run_id, "neo4j": False}
    ensure_seeded()
    with get_driver().session() as s:
        s.run(
            """
            MERGE (r:InvestigationRun {run_id: $run_id})
            SET r.scenario = $scenario, r.symptom = $symptom,
                r.status = 'active', r.started_at = $ts
            """,
            run_id=run_id, scenario=scenario, symptom=symptom, ts=time.time(),
        )
    return {"run_id": run_id, "status": "active"}


def spawn_hypothesis(
    run_id: str,
    kg_node_id: str,
    *,
    parent_id: str | None = None,
    hypothesis_text: str = "",
    planner_source: str = "",
    planner_reason: str = "",
    priority: float = 0.5,
    step: int = 0,
) -> dict[str, Any]:
    """Create an OPEN hypothesis node targeting a canonical KGNode."""
    hyp_id = f"{run_id}:hyp:{uuid.uuid4().hex[:10]}"
    meta = get_node(kg_node_id) or {"label": kg_node_id, "component": "", "type": ""}
    if not hypothesis_text:
        hypothesis_text = f"{meta.get('label', kg_node_id)} may explain the incident"

    if not available():
        return {
            "id": hyp_id, "run_id": run_id, "kg_node_id": kg_node_id,
            "state": OPEN, **meta, "hypothesis": hypothesis_text,
        }

    with get_driver().session() as s:
        s.run(
            """
            MATCH (r:InvestigationRun {run_id: $run_id})
            MERGE (k:KGNode {id: $kg_node_id})
            CREATE (h:Hypothesis {
                id: $hyp_id, run_id: $run_id, kg_node_id: $kg_node_id,
                state: $state, label: $label, component: $component,
                node_type: $node_type, hypothesis: $hypothesis,
                planner_source: $planner_source, planner_reason: $planner_reason,
                priority: $priority, step: $step, created_at: $ts
            })
            MERGE (r)-[:HAS_HYPOTHESIS]->(h)
            MERGE (h)-[:TARGETS]->(k)
            """,
            run_id=run_id, hyp_id=hyp_id, kg_node_id=kg_node_id, state=OPEN,
            label=meta.get("label", kg_node_id),
            component=meta.get("component", ""),
            node_type=meta.get("type", ""),
            hypothesis=hypothesis_text,
            planner_source=planner_source, planner_reason=planner_reason,
            priority=priority, step=step, ts=time.time(),
        )
        if parent_id:
            s.run(
                """
                MATCH (p:Hypothesis {id: $parent_id}), (h:Hypothesis {id: $hyp_id})
                MERGE (p)-[:SPAWNED]->(h)
                """,
                parent_id=parent_id, hyp_id=hyp_id,
            )
    return get_hypothesis(hyp_id) or {"id": hyp_id, "state": OPEN, "kg_node_id": kg_node_id}


def set_state(hyp_id: str, state: str, *, verdict: str = "", probe_output: str = "") -> None:
    if not available():
        return
    with get_driver().session() as s:
        s.run(
            """
            MATCH (h:Hypothesis {id: $hyp_id})
            SET h.state = $state, h.verdict = $verdict,
                h.closed_at = $ts, h.probe_output = $probe_output
            """,
            hyp_id=hyp_id, state=state, verdict=verdict,
            probe_output=probe_output[:2000], ts=time.time(),
        )


def record_probe(
    hyp_id: str,
    *,
    probe_id: str,
    probe_command: str,
    status: str,
    passed: bool | None,
    output: str,
    latency_ms: float | None = None,
) -> None:
    if not available():
        return
    with get_driver().session() as s:
        s.run(
            """
            MATCH (h:Hypothesis {id: $hyp_id})
            SET h.state = $probing, h.probe_id = $probe_id,
                h.probe_command = $probe_command, h.probe_status = $status,
                h.probe_passed = $passed, h.probe_output = $output,
                h.latency_ms = $latency_ms, h.probed_at = $ts
            """,
            hyp_id=hyp_id, probing=PROBING, probe_id=probe_id,
            probe_command=probe_command, status=status, passed=passed,
            output=output[:2000], latency_ms=latency_ms, ts=time.time(),
        )


def get_hypothesis(hyp_id: str) -> dict[str, Any] | None:
    if not available():
        return None
    with get_driver().session() as s:
        rec = s.run("MATCH (h:Hypothesis {id: $id}) RETURN h", id=hyp_id).single()
        if not rec:
            return None
        return dict(rec["h"])


def list_open(run_id: str) -> list[dict[str, Any]]:
    if not available():
        return []
    with get_driver().session() as s:
        rows = s.run(
            """
            MATCH (h:Hypothesis {run_id: $run_id, state: $open})
            RETURN h ORDER BY h.priority DESC, h.created_at ASC
            """,
            run_id=run_id, open=OPEN,
        )
        return [dict(r["h"]) for r in rows]


def list_all(run_id: str) -> list[dict[str, Any]]:
    if not available():
        return []
    with get_driver().session() as s:
        rows = s.run(
            "MATCH (h:Hypothesis {run_id: $run_id}) RETURN h ORDER BY h.step, h.created_at",
            run_id=run_id,
        )
        return [dict(r["h"]) for r in rows]


def exists_for_kg(run_id: str, kg_node_id: str, *, states: list[str] | None = None) -> bool:
    if not available():
        return False
    states = states or [OPEN, PROBING]
    with get_driver().session() as s:
        rec = s.run(
            """
            MATCH (h:Hypothesis {run_id: $run_id, kg_node_id: $kg})
            WHERE h.state IN $states
            RETURN count(h) AS c
            """,
            run_id=run_id, kg=kg_node_id, states=states,
        ).single()
        return bool(rec and rec["c"] > 0)


def close_all_open(
    run_id: str,
    *,
    state: str = CLOSED_INCONCLUSIVE,
    verdict: str = "Pruned — root cause confirmed on sibling branch",
) -> int:
    if not available():
        return 0
    with get_driver().session() as s:
        result = s.run(
            """
            MATCH (h:Hypothesis {run_id: $run_id, state: $open})
            SET h.state = $state, h.verdict = $verdict, h.closed_at = $ts
            RETURN count(h) AS c
            """,
            run_id=run_id,
            open=OPEN,
            state=state,
            verdict=verdict,
            ts=time.time(),
        ).single()
        return int(result["c"]) if result else 0


def finalize_run(run_id: str, *, root_hyp_id: str | None = None, status: str = "complete") -> None:
    if not available():
        return
    with get_driver().session() as s:
        s.run(
            """
            MATCH (r:InvestigationRun {run_id: $run_id})
            SET r.status = $status, r.finished_at = $ts, r.root_hypothesis_id = $root
            """,
            run_id=run_id, status=status, root=root_hyp_id, ts=time.time(),
        )


def export_investigation_graph(run_id: str) -> dict[str, Any]:
    """Full hypothesis tree + KG edges for UI."""
    if not available():
        return {"run_id": run_id, "hypotheses": [], "edges": [], "source": "unavailable"}

    hypotheses = list_all(run_id)
    edges: list[dict[str, str]] = []
    with get_driver().session() as s:
        for rec in s.run(
            """
            MATCH (a:Hypothesis {run_id: $run_id})-[:SPAWNED]->(b:Hypothesis)
            RETURN a.id AS f, b.id AS t
            """,
            run_id=run_id,
        ):
            edges.append({"from": rec["f"], "to": rec["t"], "relation": "spawned"})
        for rec in s.run(
            """
            MATCH (h:Hypothesis {run_id: $run_id})-[:TARGETS]->(k:KGNode)
            RETURN h.id AS f, k.id AS t
            """,
            run_id=run_id,
        ):
            edges.append({"from": rec["f"], "to": rec["t"], "relation": "targets"})

    # Attach probe commands
    for h in hypotheses:
        kg_id = h.get("kg_node_id", "")
        if not h.get("probe_command") and kg_id:
            pid = h.get("probe_id") or NODE_PROBE_MAP.get(kg_id, "")
            if pid:
                h["probe_command"] = format_probe_command(pid)

    open_count = sum(1 for h in hypotheses if h.get("state") == OPEN)
    closed_failed = [h for h in hypotheses if h.get("state") == CLOSED_FAILED]

    tree_edges = [e for e in edges if e.get("relation") == "spawned"]
    target_edges = [e for e in edges if e.get("relation") == "targets"]

    return {
        "run_id": run_id,
        "source": "neo4j_investigation",
        "hypotheses": hypotheses,
        "edges": tree_edges,
        "target_edges": target_edges,
        "stats": {
            "total": len(hypotheses),
            "open": open_count,
            "closed_failed": len(closed_failed),
        },
        "nodes": _hypotheses_as_ui_nodes(hypotheses),
    }


def _hypotheses_as_ui_nodes(hypotheses: list[dict]) -> list[dict]:
    """Map hypothesis records to KGGraph-compatible nodes."""
    out = []
    for h in hypotheses:
        state = h.get("state", OPEN)
        ui_status = {
            OPEN: "frontier",
            PROBING: "active",
            CLOSED_HEALTHY: "pass",
            CLOSED_FAILED: "fail",
            CLOSED_EXPAND: "pass",
            CLOSED_INCONCLUSIVE: "info",
        }.get(state, "unvisited")
        out.append({
            "id": h.get("id"),
            "kg_node_id": h.get("kg_node_id"),
            "label": h.get("label"),
            "type": h.get("node_type"),
            "component": h.get("component"),
            "state": state,
            "visit_state": ui_status,
            "status": h.get("probe_status", state),
            "hypothesis": h.get("hypothesis"),
            "probe_command": h.get("probe_command"),
            "planner_reason": h.get("planner_reason"),
        })
    return out


def neighbor_candidates(kg_node_id: str, visited_kg: set[str]) -> list[dict[str, Any]]:
    """KG neighbors not yet investigated — downstream, upstream, and same-component siblings."""
    from rca.kg.graph import build_fault_graph, node_info, neighbors as kg_neighbors

    g = build_fault_graph()
    seen: set[str] = set()
    ordered: list[str] = []

    def add(nid: str) -> None:
        if nid in visited_kg or nid not in g or nid in seen:
            return
        seen.add(nid)
        ordered.append(nid)

    for nid in kg_neighbors(g, kg_node_id):
        add(nid)
    for nid in g.predecessors(kg_node_id):
        add(nid)

    info = node_info(g, kg_node_id)
    comp = info.get("component", "")
    ntype = info.get("type", "")
    for nid in g.nodes:
        meta = g.nodes[nid]
        if meta.get("component") == comp and meta.get("type") == ntype and nid != kg_node_id:
            add(nid)

    out = []
    for nid in ordered:
        nfo = node_info(g, nid)
        out.append({
            "id": nid,
            "label": nfo.get("label", nid),
            "type": nfo.get("type", ""),
            "component": nfo.get("component", ""),
            "probe_id": nfo.get("probe_id", ""),
        })
    return out
