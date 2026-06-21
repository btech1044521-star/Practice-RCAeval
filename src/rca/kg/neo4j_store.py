"""Neo4j knowledge graph — canonical fault topology + investigation state."""
from __future__ import annotations

import logging
from typing import Any, Optional

import networkx as nx

from rca.config import settings
from rca.kg.graph import FAULT_GRAPH_EDGES, NODE_META, neighbors as nx_neighbors
from rca.probes.catalog import NODE_PROBE_MAP
from rca.production_faults import PRODUCTION_FAULTS

log = logging.getLogger(__name__)

_driver = None


def _uri() -> str:
    if settings.neo4j_uri:
        return settings.neo4j_uri
    host = settings.neo4j_host
    return f"bolt://{host}:7687"


def available() -> bool:
    if not settings.neo4j_enabled:
        return False
    try:
        with get_driver().session() as s:
            s.run("RETURN 1")
        return True
    except Exception:
        return False


def get_driver():
    global _driver
    if _driver is None:
        from neo4j import GraphDatabase
        _driver = GraphDatabase.driver(_uri(), auth=(settings.neo4j_user, settings.neo4j_password))
    return _driver


def close() -> None:
    global _driver
    if _driver:
        _driver.close()
        _driver = None


def node_count() -> int:
    with get_driver().session() as s:
        rec = s.run("MATCH (n:KGNode) RETURN count(n) AS c").single()
        return int(rec["c"]) if rec else 0


def ensure_seeded() -> bool:
    """Seed canonical KG from static graph if Neo4j is empty."""
    if not available():
        return False
    if node_count() > 0:
        return True
    g = _build_memory_graph()
    with get_driver().session() as s:
        for nid in g.nodes:
            meta = dict(g.nodes[nid])
            s.run(
                """
                MERGE (n:KGNode {id: $id})
                SET n.label = $label, n.type = $type, n.component = $component,
                    n.probe_id = $probe_id
                """,
                id=nid,
                label=meta.get("label", nid),
                type=meta.get("type", ""),
                component=meta.get("component", ""),
                probe_id=meta.get("probe_id", ""),
            )
        for u, v in g.edges:
            s.run(
                """
                MATCH (a:KGNode {id: $from}), (b:KGNode {id: $to})
                MERGE (a)-[:DEPENDS_ON]->(b)
                """,
                **{"from": u, "to": v},
            )
    log.info("Seeded Neo4j KG with %d nodes", g.number_of_nodes())
    return True


def _build_memory_graph() -> nx.DiGraph:
    g = nx.DiGraph()
    for nid, meta in NODE_META.items():
        g.add_node(nid, **meta, probe_id=NODE_PROBE_MAP.get(nid, ""))
    g.add_edges_from(FAULT_GRAPH_EDGES)
    for fault in PRODUCTION_FAULTS.values():
        entry = fault.kg_entry_node
        owner = f"node:{fault.owner_service}" if f"node:{fault.owner_service}" in NODE_META else None
        if entry in NODE_META and owner and not g.has_edge(owner, entry):
            g.add_edge(owner, entry)
    return g


def load_as_networkx() -> nx.DiGraph:
    g = nx.DiGraph()
    with get_driver().session() as s:
        for rec in s.run("MATCH (n:KGNode) RETURN n"):
            n = dict(rec["n"])
            nid = n.pop("id")
            g.add_node(nid, **n)
        for rec in s.run("MATCH (a:KGNode)-[:DEPENDS_ON]->(b:KGNode) RETURN a.id AS f, b.id AS t"):
            g.add_edge(rec["f"], rec["t"])
    return g


def get_node(node_id: str) -> Optional[dict[str, Any]]:
    with get_driver().session() as s:
        rec = s.run("MATCH (n:KGNode {id: $id}) RETURN n", id=node_id).single()
        if not rec:
            return None
        data = dict(rec["n"])
        data["id"] = data.pop("id", node_id)
        if not data.get("probe_id"):
            data["probe_id"] = NODE_PROBE_MAP.get(node_id, "")
        return data


def get_neighbors(node_id: str, g: nx.DiGraph | None = None) -> list[str]:
    """Neighbors from Neo4j edges + ontology expansion."""
    if g is None:
        g = load_as_networkx()
    return nx_neighbors(g, node_id)


def export_graph() -> dict[str, Any]:
    if not available():
        return {"nodes": [], "edges": [], "source": "unavailable"}
    ensure_seeded()
    nodes = []
    with get_driver().session() as s:
        for rec in s.run("MATCH (n:KGNode) RETURN n ORDER BY n.type, n.component"):
            n = dict(rec["n"])
            nid = n.get("id", "")
            nodes.append({
                "id": nid,
                "label": n.get("label", nid),
                "type": n.get("type"),
                "component": n.get("component"),
                "probe_id": n.get("probe_id", ""),
            })
        edges = [
            {"from": rec["f"], "to": rec["t"], "relation": "depends_on"}
            for rec in s.run("MATCH (a:KGNode)-[:DEPENDS_ON]->(b:KGNode) RETURN a.id AS f, b.id AS t")
        ]
    return {"nodes": nodes, "edges": edges, "node_count": len(nodes), "edge_count": len(edges), "source": "neo4j"}


def record_step(
    run_id: str,
    step: int,
    node_id: str,
    *,
    status: str = "",
    probe_command: str = "",
    planner_source: str = "",
    planner_reason: str = "",
) -> None:
    if not available():
        return
    with get_driver().session() as s:
        s.run(
            """
            MERGE (r:Investigation {run_id: $run_id})
            MERGE (n:KGNode {id: $node_id})
            MERGE (r)-[:VISITED {step: $step, status: $status, probe_command: $probe_command,
                planner_source: $planner_source, planner_reason: $planner_reason}]->(n)
            SET n.last_status = $status, n.last_run_id = $run_id
            """,
            run_id=run_id,
            node_id=node_id,
            step=step,
            status=status,
            probe_command=probe_command,
            planner_source=planner_source,
            planner_reason=planner_reason,
        )
