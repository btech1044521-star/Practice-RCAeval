"""Domain ontology for the Online Boutique (RE2-OB) system.

Encodes two kinds of prior knowledge used by the hypothesis-testing step:

1. The service call graph (who calls whom). A fault in a downstream service tends to
   make its upstream callers look symptomatic too, so the graph lets us discount
   "victim" services and favour the true source.
2. Per-fault-type signatures: which metric families, log keywords, and trace patterns
   typically indicate each fault type (cpu / mem / disk / delay / loss / socket).
"""
from __future__ import annotations

import networkx as nx

# Infrastructure & platform components (shared dependencies).
INFRA_COMPONENTS = [
    "redis", "rabbitmq", "postgres", "aws", "secrets", "s3",
    "dns", "tls", "ratelimit", "circuit", "config", "network",
    "memory", "cpu", "disk", "deploy",
]

# Which microservice owns / is first to surface each dependency failure.
COMPONENT_OWNERS: dict[str, str] = {
    "redis": "cartservice",
    "postgres": "paymentservice",
    "rabbitmq": "checkoutservice",
    "aws": "paymentservice",
    "secrets": "paymentservice",
    "s3": "paymentservice",
    "dns": "frontend",
    "tls": "frontend",
    "ratelimit": "frontend",
    "circuit": "checkoutservice",
    "config": "paymentservice",
    "network": "checkoutservice",
    "memory": "cartservice",
    "cpu": "checkoutservice",
    "disk": "paymentservice",
    "deploy": "cartservice",
}

# Service → infrastructure dependencies.
SERVICE_DEPS: dict[str, list[str]] = {
    "frontend": ["dns", "tls", "ratelimit"],
    "cartservice": ["redis"],
    "paymentservice": ["postgres", "secrets", "aws", "s3", "config"],
    "checkoutservice": ["postgres", "rabbitmq", "circuit", "network"],
}

INFRA_SIGNATURES: dict[str, dict] = {
    "redis": {
        "log_keywords": [
            "redis", "connection refused", "cache unavailable", "econnrefused",
            "maxmemory", "evicted", "redis oom", "cache miss",
        ],
        "fault": "loss",
    },
    "postgres": {
        "log_keywords": [
            "postgres", "connection pool", "db timeout", "sql", "query timeout",
            "deadline exceeded", "too many connections", "deadlock", "40p01",
        ],
        "fault": "delay",
    },
    "rabbitmq": {
        "log_keywords": [
            "rabbitmq", "amqp", "queue", "broker unreachable", "channel closed",
            "backpressure", "resource_alarm",
        ],
        "fault": "loss",
    },
    "aws": {
        "log_keywords": [
            "aws", "serviceunavailable", "regional endpoint", "sts",
        ],
        "fault": "loss",
    },
    "secrets": {
        "log_keywords": [
            "secret", "misconfigured", "resourcenotfound", "secretsmanager",
        ],
        "fault": "loss",
    },
    "s3": {
        "log_keywords": [
            "s3", "object store", "nosuchbucket", "connection reset",
        ],
        "fault": "loss",
    },
    "dns": {
        "log_keywords": [
            "nxdomain", "name resolution", "dns", "getaddrinfo", "no such host",
        ],
        "fault": "loss",
    },
    "tls": {
        "log_keywords": [
            "certificate expired", "ssl", "x509", "handshake failure",
            "certificate_verify_failed",
        ],
        "fault": "loss",
    },
    "ratelimit": {
        "log_keywords": [
            "429", "rate limit", "too many requests", "throttled",
        ],
        "fault": "delay",
    },
    "circuit": {
        "log_keywords": [
            "circuit breaker", "circuit open", "bulkhead", "fail fast",
        ],
        "fault": "loss",
    },
    "config": {
        "log_keywords": [
            "config", "environment variable", "not set", "missing required",
        ],
        "fault": "loss",
    },
    "network": {
        "log_keywords": [
            "connection timed out", "i/o timeout", "deadline exceeded",
            "network partition", "no route to host",
        ],
        "fault": "delay",
    },
    "memory": {
        "log_keywords": [
            "oomkilled", "out of memory", "heap exhausted", "memory pressure",
        ],
        "fault": "mem",
    },
    "cpu": {
        "log_keywords": [
            "cpu throttled", "cfs throttled", "high cpu", "request throttled",
        ],
        "fault": "cpu",
    },
    "disk": {
        "log_keywords": [
            "no space left", "disk full", "enospc", "write error",
        ],
        "fault": "disk",
    },
    "deploy": {
        "log_keywords": [
            "crashloopbackoff", "imagepullbackoff", "readiness probe failed",
            "liveness probe failed",
        ],
        "fault": "loss",
    },
}

SERVICES = [
    "adservice",
    "cartservice",
    "checkoutservice",
    "currencyservice",
    "emailservice",
    "frontend",
    "paymentservice",
    "productcatalogservice",
    "recommendationservice",
    "shippingservice",
]

# Directed edges: caller -> callee.
CALL_EDGES = [
    ("frontend", "adservice"),
    ("frontend", "cartservice"),
    ("frontend", "checkoutservice"),
    ("frontend", "currencyservice"),
    ("frontend", "productcatalogservice"),
    ("frontend", "recommendationservice"),
    ("frontend", "shippingservice"),
    ("checkoutservice", "cartservice"),
    ("checkoutservice", "paymentservice"),
    ("checkoutservice", "shippingservice"),
    ("checkoutservice", "emailservice"),
    ("checkoutservice", "currencyservice"),
    ("checkoutservice", "productcatalogservice"),
    ("recommendationservice", "productcatalogservice"),
]

# Each signature maps a fault type to evidence hints.
#   metric_suffixes : metric column suffixes whose spike implies this fault
#   log_keywords    : substrings in log messages implying this fault
#   trace           : trace symptom ("latency" or "errors")
FAULT_SIGNATURES: dict[str, dict] = {
    "cpu": {
        "metric_suffixes": ["cpu", "cpu_usage", "cpu_user", "cpu_system"],
        "log_keywords": ["cpu", "throttle", "throttled", "load"],
        "trace": "latency",
    },
    "mem": {
        "metric_suffixes": ["mem", "memory", "rss", "working_set"],
        "log_keywords": ["outofmemory", "oom", "heap", "memory"],
        "trace": "latency",
    },
    "disk": {
        "metric_suffixes": ["disk", "io", "fs", "filesystem"],
        "log_keywords": ["disk", "io", "write", "fsync", "no space"],
        "trace": "latency",
    },
    "delay": {
        "metric_suffixes": ["latency", "duration", "rt"],
        "log_keywords": ["timeout", "timed out", "slow", "deadline"],
        "trace": "latency",
    },
    "loss": {
        "metric_suffixes": ["latency", "error", "retransmit", "drop"],
        "log_keywords": ["reset", "connection", "packet", "unreachable", "refused"],
        "trace": "errors",
    },
    "socket": {
        "metric_suffixes": ["socket", "conn", "fd", "tcp"],
        "log_keywords": ["socket", "too many open", "file descriptor", "ephemeral"],
        "trace": "errors",
    },
}

_GRAPH: nx.DiGraph | None = None


def service_graph() -> nx.DiGraph:
    global _GRAPH
    if _GRAPH is None:
        g = nx.DiGraph()
        g.add_nodes_from(SERVICES)
        g.add_edges_from(CALL_EDGES)
        _GRAPH = g
    return _GRAPH


def callers(service: str) -> list[str]:
    """Services that directly call ``service`` (its upstream)."""
    g = service_graph()
    return list(g.predecessors(service)) if service in g else []


def callees(service: str) -> list[str]:
    """Services that ``service`` directly calls (its downstream)."""
    g = service_graph()
    return list(g.successors(service)) if service in g else []


def downstream_depth(service: str) -> int:
    """How deep the service sits in the call graph (frontend = 0).

    A genuine root cause is usually deeper (more downstream) than its symptomatic
    callers, so this is used as a mild tie-breaker.
    """
    g = service_graph()
    if service not in g or "frontend" not in g:
        return 0
    try:
        return nx.shortest_path_length(g, "frontend", service)
    except nx.NetworkXNoPath:
        return 0


def known_service(name: str) -> bool:
    return name in set(SERVICES)


def component_owner(component: str) -> str | None:
    return COMPONENT_OWNERS.get(component)


def service_dependencies(service: str) -> list[str]:
    return list(SERVICE_DEPS.get(service, []))


def fault_for_metric(metric_column: str) -> str | None:
    """Guess the fault type implied by an anomalous metric column name."""
    low = metric_column.lower()
    for fault, sig in FAULT_SIGNATURES.items():
        if any(low.endswith(suf) or f"_{suf}" in low for suf in sig["metric_suffixes"]):
            return fault
    return None


def fault_for_log(message: str) -> str | None:
    low = message.lower()
    for fault, sig in FAULT_SIGNATURES.items():
        if any(kw in low for kw in sig["log_keywords"]):
            return fault
    return None
