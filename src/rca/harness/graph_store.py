"""Investigation graph snapshots — JSON artifacts + optional Neo4j."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import requests

from rca.config import REPO_ROOT, settings

GRAPHS_DIR = REPO_ROOT / "artifacts" / "graphs"


def _graph_dir(run_id: str) -> Path:
    d = GRAPHS_DIR / run_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_progress(run_id: str, investigation: dict[str, Any]) -> str:
    """Incremental progress for live UI + Neo4j polling before final snapshot."""
    investigation = {**investigation, "run_id": run_id, "ts": time.time()}
    path = _graph_dir(run_id) / "progress.json"
    path.write_text(json.dumps(investigation, indent=2, default=str))
    return str(path)


def load_progress(run_id: str) -> dict[str, Any] | None:
    path = _graph_dir(run_id) / "progress.json"
    if path.exists():
        return json.loads(path.read_text())
    return None


def load_live_snapshot(run_id: str) -> dict[str, Any] | None:
    """Best available snapshot: final > progress > latest step file."""
    snap = load_snapshot(run_id)
    if snap:
        return snap
    prog = load_progress(run_id)
    if prog:
        return prog
    steps = _list_step_files(run_id)
    if not steps:
        return None
    latest = json.loads(steps[-1].read_text())
    return {
        "run_id": run_id,
        "step_count": latest.get("step", 0),
        "steps": latest.get("evidence", []),
        "investigation_graph": {
            "run_id": run_id,
            "source": "step_file",
            "nodes": latest.get("nodes", []),
            "edges": latest.get("edges", []),
        },
        "kg_full": {"nodes": latest.get("nodes", []), "edges": latest.get("edges", []), "source": "step_file"},
    }


def _list_step_files(run_id: str) -> list[Path]:
    d = GRAPHS_DIR / run_id
    if not d.exists():
        return []
    return sorted(d.glob("step_*.json"))


def build_investigation_graph_from_steps(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """Build deduplicated hypothesis tree — one node per hypothesis, spawned parent→child edges."""
    by_id: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, str]] = []
    seen_edges: set[tuple[str, str]] = set()
    visit_order: list[str] = []

    def upsert(hid: str, s: dict[str, Any]) -> None:
        passed = s.get("passed")
        state = s.get("state") or (
            "closed_failed" if passed is False
            else "closed_healthy" if passed is True
            else "open" if s.get("action") in ("think", "spawn", "plan") else "probing"
        )
        visit = {
            "open": "frontier",
            "probing": "active",
            "closed_failed": "fail",
            "closed_healthy": "pass",
            "closed_expand": "pass",
            "closed_inconclusive": "info",
        }.get(state, "unvisited")
        existing = by_id.get(hid)
        if existing and s.get("action") in ("think", "spawn", "plan") and existing.get("state") != "open":
            state = existing.get("state", state)
            visit = existing.get("visit_state", visit)
        by_id[hid] = {
            "id": hid,
            "kg_node_id": s.get("node_id"),
            "label": s.get("label") or s.get("node_id"),
            "type": s.get("node_type") or s.get("type"),
            "component": s.get("component"),
            "state": state,
            "visit_state": visit,
            "status": s.get("status", state),
            "hypothesis": s.get("hypothesis") or s.get("planner_reason"),
            "action": s.get("action"),
        }
        if hid not in visit_order:
            visit_order.append(hid)

    for s in steps:
        hid = s.get("hypothesis_id")
        action = s.get("action", "")

        if action == "think":
            if hid:
                upsert(hid, s)
                for child in s.get("spawned") or []:
                    key = (hid, child)
                    if key not in seen_edges:
                        edges.append({"from": hid, "to": child, "relation": "spawned"})
                        seen_edges.add(key)
            continue

        if action == "spawn" and hid:
            upsert(hid, s)
            continue

        if hid and action in ("probe", "close", "plan", "expand"):
            upsert(hid, s)
            continue

        # Linear orchestrator — one node per KG node_id
        if not hid and s.get("node_id") and action not in ("backtrack",):
            nid = f"kg:{s['node_id']}"
            fake = {**s, "hypothesis_id": nid}
            upsert(nid, fake)

    # Linear path: chain visited KG nodes in order
    if not edges and len(visit_order) > 1:
        for i in range(len(visit_order) - 1):
            a, b = visit_order[i], visit_order[i + 1]
            if (a, b) not in seen_edges:
                edges.append({"from": a, "to": b, "relation": "spawned"})
                seen_edges.add((a, b))

    nodes = [by_id[i] for i in visit_order if i in by_id]
    open_n = sum(1 for n in nodes if n.get("state") == "open")
    failed_n = sum(1 for n in nodes if n.get("state") == "closed_failed")
    return {
        "run_id": "",
        "source": "live_progress",
        "nodes": nodes,
        "hypotheses": nodes,
        "edges": edges,
        "stats": {"total": len(nodes), "open": open_n, "closed_failed": failed_n},
    }


def save_step_snapshot(
    run_id: str,
    step: int,
    *,
    nodes: list[dict],
    edges: list[dict],
    evidence: list[dict],
    hypothesis: str = "",
) -> str:
    """Persist one investigation step; returns file path."""
    payload = {
        "run_id": run_id,
        "step": step,
        "ts": time.time(),
        "hypothesis": hypothesis,
        "nodes": nodes,
        "edges": edges,
        "evidence": evidence,
    }
    path = _graph_dir(run_id) / f"step_{step:03d}.json"
    path.write_text(json.dumps(payload, indent=2))
    _push_neo4j(run_id, step, payload)
    return str(path)


def save_final_snapshot(run_id: str, investigation: dict[str, Any]) -> str:
    path = _graph_dir(run_id) / "snapshot.json"
    path.write_text(json.dumps(investigation, indent=2, default=str))
    return str(path)


def load_snapshot(run_id: str) -> dict[str, Any] | None:
    path = _graph_dir(run_id) / "snapshot.json"
    if not path.exists():
        return None
    return json.loads(path.read_text())


def list_snapshots(limit: int = 20) -> list[dict]:
    if not GRAPHS_DIR.exists():
        return []
    out = []
    for d in sorted(GRAPHS_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not d.is_dir():
            continue
        snap = d / "snapshot.json"
        if snap.exists():
            try:
                data = json.loads(snap.read_text())
                out.append({
                    "run_id": d.name,
                    "root": data.get("root_cause", {}).get("component"),
                    "steps": data.get("step_count", 0),
                    "fault": data.get("inject_fault"),
                })
            except Exception:
                out.append({"run_id": d.name})
        if len(out) >= limit:
            break
    return out


def _push_neo4j(run_id: str, step: int, payload: dict) -> None:
    """Best-effort Neo4j write via HTTP API."""
    uri = getattr(settings, "neo4j_http_url", None) or ""
    if not uri:
        return
    auth = (settings.neo4j_user, settings.neo4j_password)
    url = f"{uri.rstrip('/')}/db/neo4j/tx/commit"
    statements = []
    for node in payload.get("nodes", []):
        statements.append({
            "statement": (
                "MERGE (r:Investigation {run_id: $run_id}) "
                "MERGE (n:Node {id: $id, run_id: $run_id}) "
                "SET n.label = $label, n.status = $status, n.component = $component, n.step = $step "
                "MERGE (r)-[:HAS_NODE]->(n)"
            ),
            "parameters": {
                "run_id": run_id,
                "id": node.get("id"),
                "label": node.get("label", ""),
                "status": node.get("status", ""),
                "component": node.get("component", ""),
                "step": step,
            },
        })
    for edge in payload.get("edges", []):
        statements.append({
            "statement": (
                "MATCH (a:Node {id: $from, run_id: $run_id}), (b:Node {id: $to, run_id: $run_id}) "
                "MERGE (a)-[:RELATES_TO {step: $step}]->(b)"
            ),
            "parameters": {"run_id": run_id, "from": edge.get("from"), "to": edge.get("to"), "step": step},
        })
    if not statements:
        return
    try:
        requests.post(url, json={"statements": statements}, auth=auth, timeout=5)
    except Exception:
        pass
