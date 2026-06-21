"""Production investigation KG — symptom → services → infra → probes."""
from __future__ import annotations

from typing import Any

import networkx as nx

from rca import ontology
from rca.probes.catalog import NODE_PROBE_MAP, probe_for_node
from rca.production_faults import PRODUCTION_FAULTS

NODE_META: dict[str, dict[str, str]] = {
    "symptom:checkout": {"label": "Checkout / cart / payment failure", "type": "symptom", "component": "checkout_path"},
    "node:frontend": {"label": "frontend", "type": "service", "component": "frontend"},
    "node:checkoutservice": {"label": "checkoutservice", "type": "service", "component": "checkoutservice"},
    "node:cartservice": {"label": "cartservice", "type": "service", "component": "cartservice"},
    "node:paymentservice": {"label": "paymentservice", "type": "service", "component": "paymentservice"},
    "node:postgres": {"label": "PostgreSQL", "type": "infrastructure", "component": "postgres"},
    "node:postgres_pool": {"label": "DB connection pool", "type": "infrastructure", "component": "postgres"},
    "node:postgres_deadlock": {"label": "DB deadlocks", "type": "infrastructure", "component": "postgres"},
    "node:postgres_slow": {"label": "Slow queries", "type": "infrastructure", "component": "postgres"},
    "node:redis": {"label": "Redis cache", "type": "infrastructure", "component": "redis"},
    "node:redis_mem": {"label": "Redis memory", "type": "infrastructure", "component": "redis"},
    "node:redis_container": {"label": "Redis container", "type": "infrastructure", "component": "redis"},
    "node:rabbitmq": {"label": "RabbitMQ broker", "type": "infrastructure", "component": "rabbitmq"},
    "node:rabbitmq_queue": {"label": "RabbitMQ queues", "type": "infrastructure", "component": "rabbitmq"},
    "node:aws": {"label": "AWS API", "type": "infrastructure", "component": "aws"},
    "node:secrets": {"label": "Secrets Manager", "type": "infrastructure", "component": "secrets"},
    "node:iam": {"label": "IAM / RBAC", "type": "infrastructure", "component": "aws"},
    "node:s3": {"label": "S3 object store", "type": "infrastructure", "component": "s3"},
    "node:dns": {"label": "DNS / service discovery", "type": "infrastructure", "component": "dns"},
    "node:tls": {"label": "TLS certificates", "type": "infrastructure", "component": "tls"},
    "node:ratelimit": {"label": "Rate limiting", "type": "infrastructure", "component": "ratelimit"},
    "node:network_timeout": {"label": "Network timeouts", "type": "infrastructure", "component": "network"},
    "node:partition": {"label": "Network partition", "type": "infrastructure", "component": "network"},
    "node:oom": {"label": "OOM / memory", "type": "infrastructure", "component": "memory"},
    "node:cpu": {"label": "CPU throttling", "type": "infrastructure", "component": "cpu"},
    "node:disk": {"label": "Disk full", "type": "infrastructure", "component": "disk"},
    "node:circuit": {"label": "Circuit breaker", "type": "infrastructure", "component": "circuit"},
    "node:config": {"label": "Config / env", "type": "infrastructure", "component": "config"},
    "node:deploy": {"label": "Deployment health", "type": "infrastructure", "component": "deploy"},
    "node:cartservice_logs": {"label": "cartservice logs", "type": "probe", "component": "cartservice"},
    "node:paymentservice_logs": {"label": "paymentservice logs", "type": "probe", "component": "paymentservice"},
    "node:checkoutservice_logs": {"label": "checkoutservice logs", "type": "probe", "component": "checkoutservice"},
}

FAULT_GRAPH_EDGES = [
    ("symptom:checkout", "node:frontend"),
    ("symptom:checkout", "node:checkoutservice"),
    ("symptom:checkout", "node:cartservice"),
    ("symptom:checkout", "node:paymentservice"),
    ("node:frontend", "node:dns"),
    ("node:frontend", "node:tls"),
    ("node:frontend", "node:ratelimit"),
    ("node:frontend", "node:checkoutservice"),
    ("node:checkoutservice", "node:cartservice"),
    ("node:checkoutservice", "node:paymentservice"),
    ("node:checkoutservice", "node:postgres"),
    ("node:checkoutservice", "node:postgres_pool"),
    ("node:checkoutservice", "node:postgres_deadlock"),
    ("node:checkoutservice", "node:postgres_slow"),
    ("node:checkoutservice", "node:rabbitmq"),
    ("node:checkoutservice", "node:rabbitmq_queue"),
    ("node:checkoutservice", "node:circuit"),
    ("node:checkoutservice", "node:network_timeout"),
    ("node:checkoutservice", "node:partition"),
    ("node:checkoutservice", "node:cpu"),
    ("node:checkoutservice", "node:checkoutservice_logs"),
    ("node:cartservice", "node:redis"),
    ("node:cartservice", "node:redis_mem"),
    ("node:cartservice", "node:redis_container"),
    ("node:cartservice", "node:oom"),
    ("node:cartservice", "node:deploy"),
    ("node:cartservice", "node:cartservice_logs"),
    ("node:paymentservice", "node:postgres"),
    ("node:paymentservice", "node:postgres_pool"),
    ("node:paymentservice", "node:secrets"),
    ("node:paymentservice", "node:iam"),
    ("node:paymentservice", "node:aws"),
    ("node:paymentservice", "node:s3"),
    ("node:paymentservice", "node:disk"),
    ("node:paymentservice", "node:config"),
    ("node:paymentservice", "node:paymentservice_logs"),
    ("node:secrets", "node:aws"),
]


def build_fault_graph() -> nx.DiGraph:
    """Build KG — Neo4j when enabled, else in-memory NetworkX."""
    from rca.config import settings
    if settings.neo4j_enabled:
        try:
            from rca.kg import neo4j_store
            if neo4j_store.available():
                neo4j_store.ensure_seeded()
                g = neo4j_store.load_as_networkx()
                if g.number_of_nodes():
                    return g
        except Exception as exc:
            print(f"[kg] Neo4j fallback to memory: {exc}")
    return _build_fault_graph_memory()


def _build_fault_graph_memory() -> nx.DiGraph:
    g = nx.DiGraph()
    for nid, meta in NODE_META.items():
        g.add_node(nid, **meta, probe_id=NODE_PROBE_MAP.get(nid, ""))
    g.add_edges_from(FAULT_GRAPH_EDGES)
    # Link production fault entry nodes to their owner service.
    for fault in PRODUCTION_FAULTS.values():
        entry = fault.kg_entry_node
        owner = f"node:{fault.owner_service}" if f"node:{fault.owner_service}" in NODE_META else None
        if entry in NODE_META and owner and not g.has_edge(owner, entry):
            g.add_edge(owner, entry)
    return g


def neighbors(g: nx.DiGraph, node_id: str) -> list[str]:
    out = list(g.successors(node_id))
    meta = g.nodes.get(node_id, {})
    comp = meta.get("component", "")
    if comp in ontology.SERVICE_DEPS:
        for dep in ontology.SERVICE_DEPS[comp]:
            dep_node = f"node:{dep}"
            if dep_node in g and dep_node not in out:
                out.append(dep_node)
    return out


def node_info(g: nx.DiGraph, node_id: str) -> dict[str, Any]:
    data = dict(g.nodes[node_id])
    data["id"] = node_id
    if not data.get("probe_id"):
        data["probe_id"] = NODE_PROBE_MAP.get(node_id, "")
    return data
