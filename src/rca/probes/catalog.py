"""Production probe catalog — grep, CLI, HTTP checks for every infra layer."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ProbeDef:
    id: str
    label: str
    component: str
    kind: str
    target: str
    command: list[str] = field(default_factory=list)
    grep: str = ""
    success_pattern: str = ""
    fail_patterns: list[str] = field(default_factory=list)


def _p(
    id: str,
    label: str,
    component: str,
    kind: str,
    target: str,
    **kw: Any,
) -> ProbeDef:
    return ProbeDef(id=id, label=label, component=component, kind=kind, target=target, **kw)


PROBES: dict[str, ProbeDef] = {
    # Cache
    "redis_ping": _p("redis_ping", "Redis PING", "redis", "docker_exec", "rca_redis",
                     command=["redis-cli", "ping"], success_pattern="PONG",
                     fail_patterns=["connection refused", "could not connect"]),
    "redis_memory": _p("redis_memory", "Redis memory", "redis", "docker_exec", "rca_redis",
                        command=["redis-cli", "INFO", "memory"], success_pattern="used_memory",
                        fail_patterns=["OOM", "maxmemory", "evicted"]),

    # Database
    "postgres_ping": _p("postgres_ping", "Postgres ready", "postgres", "docker_exec", "rca_postgres",
                         command=["pg_isready", "-U", "rca"], success_pattern="accepting",
                         fail_patterns=["no response", "rejecting"]),
    "postgres_connections": _p("postgres_connections", "Postgres connections", "postgres", "http",
                               "http://mock-infra:4566/postgres/health", success_pattern="ok",
                               fail_patterns=["too many", "pool exhausted", "too many clients"]),
    "postgres_deadlock_check": _p("postgres_deadlock_check", "Postgres deadlock", "postgres", "http",
                                  "http://mock-infra:4566/postgres/deadlock", success_pattern="ok",
                                  fail_patterns=["deadlock", "40P01"]),
    "postgres_slow_check": _p("postgres_slow_check", "Postgres slow query", "postgres", "http",
                              "http://mock-infra:4566/postgres/slow", success_pattern="ok",
                              fail_patterns=["timeout", "canceling statement"]),

    # Messaging
    "rabbitmq_ping": _p("rabbitmq_ping", "RabbitMQ ping", "rabbitmq", "docker_exec", "rca_rabbitmq",
                        command=["rabbitmq-diagnostics", "ping"], success_pattern="Ping succeeded",
                        fail_patterns=["failed", "refused"]),
    "rabbitmq_queues": _p("rabbitmq_queues", "RabbitMQ queues", "rabbitmq", "http",
                          "http://mock-infra:4566/rabbitmq/queues", success_pattern="ok",
                          fail_patterns=["queue full", "RESOURCE_ALARM", "backpressure"]),

    # Cloud
    "aws_sts_check": _p("aws_sts_check", "AWS STS", "aws", "http",
                        "http://mock-infra:4566/sts/get-caller-identity", success_pattern="Account",
                        fail_patterns=["503", "ServiceUnavailable", "unreachable"]),
    "aws_secret_check": _p("aws_secret_check", "Secrets Manager", "secrets", "http",
                           "http://mock-infra:4566/secretsmanager/get?secret=checkout/db",
                           success_pattern="SecretString",
                           fail_patterns=["ResourceNotFound", "misconfigured", "not found"]),
    "aws_iam_check": _p("aws_iam_check", "IAM permissions", "aws", "http",
                        "http://mock-infra:4566/iam/check", success_pattern="allowed",
                        fail_patterns=["AccessDenied", "403", "denied"]),
    "s3_health_check": _p("s3_health_check", "S3 health", "s3", "http",
                          "http://mock-infra:4566/s3/health", success_pattern="ok",
                          fail_patterns=["reset", "unreachable", "S3"]),

    # Network
    "dns_resolve_check": _p("dns_resolve_check", "DNS resolve", "dns", "http",
                            "http://mock-infra:4566/dns/resolve?name=checkoutservice", success_pattern="ip",
                            fail_patterns=["NXDOMAIN", "resolution failed"]),
    "tls_check": _p("tls_check", "TLS cert", "tls", "http",
                    "http://mock-infra:4566/tls/check", success_pattern="valid",
                    fail_patterns=["CERTIFICATE", "expired", "SSL"]),
    "rate_limit_check": _p("rate_limit_check", "Rate limit", "ratelimit", "http",
                           "http://mock-infra:4566/ratelimit/check", success_pattern="remaining",
                           fail_patterns=["429", "Too Many Requests"]),

    # Services health
    "health_cartservice": _p("health_cartservice", "cartservice /health", "cartservice", "http",
                             "http://cartservice:8080/health", success_pattern="ok",
                             fail_patterns=["503", "500", "cache"]),
    "health_paymentservice": _p("health_paymentservice", "paymentservice /health", "paymentservice", "http",
                              "http://paymentservice:8080/health", success_pattern="ok",
                              fail_patterns=["503", "secret", "misconfigured"]),
    "health_checkoutservice": _p("health_checkoutservice", "checkoutservice /health", "checkoutservice", "http",
                               "http://checkoutservice:8080/health", success_pattern="ok",
                               fail_patterns=["503", "500", "timeout"]),
    "health_frontend": _p("health_frontend", "frontend /health", "frontend", "http",
                          "http://frontend:8080/health", success_pattern="ok",
                          fail_patterns=["503", "429", "DNS"]),

    # Log greps
    "grep_cartservice_redis": _p("grep_cartservice_redis", "Cart Redis logs", "cartservice", "docker_logs_grep",
                                 "rca_live_cartservice", grep="redis|cache unavailable|connection refused|OOM",
                                 fail_patterns=["connection refused", "cache unavailable", "redis"]),
    "grep_cartservice_oom": _p("grep_cartservice_oom", "Cart OOM logs", "cartservice", "docker_logs_grep",
                               "rca_live_cartservice", grep="oom|out of memory|heap|killed|memory pressure",
                               fail_patterns=["oom", "out of memory", "killed"]),
    "grep_checkout_errors": _p("grep_checkout_errors", "Checkout errors", "checkoutservice", "docker_logs_grep",
                               "rca_live_checkoutservice", grep="error|failed|timeout|deadlock|postgres|amqp",
                               fail_patterns=["failed", "error", "timeout", "deadlock"]),
    "grep_checkout_db_errors": _p("grep_checkout_db_errors", "Checkout DB logs", "checkoutservice", "docker_logs_grep",
                                  "rca_live_checkoutservice", grep="postgres|connection pool|FATAL|too many",
                                  fail_patterns=["postgres", "pool", "FATAL", "too many"]),
    "grep_checkout_mq_errors": _p("grep_checkout_mq_errors", "Checkout MQ logs", "checkoutservice", "docker_logs_grep",
                                  "rca_live_checkoutservice", grep="rabbitmq|amqp|broker|queue full|channel",
                                  fail_patterns=["rabbitmq", "amqp", "broker", "queue"]),
    "grep_checkout_cpu": _p("grep_checkout_cpu", "Checkout CPU logs", "checkoutservice", "docker_logs_grep",
                            "rca_live_checkoutservice", grep="cpu|throttl|exhaustion",
                            fail_patterns=["cpu", "throttl"]),
    "grep_checkout_circuit": _p("grep_checkout_circuit", "Circuit breaker logs", "checkoutservice", "docker_logs_grep",
                                "rca_live_checkoutservice", grep="circuit breaker|circuit open|fail fast|bulkhead",
                                fail_patterns=["circuit", "fail fast"]),
    "grep_payment_secrets": _p("grep_payment_secrets", "Payment secret logs", "paymentservice", "docker_logs_grep",
                               "rca_live_paymentservice", grep="secret|misconfigured|denied|aws|AccessDenied",
                               fail_patterns=["secret", "misconfigured", "denied"]),
    "grep_payment_db_errors": _p("grep_payment_db_errors", "Payment DB logs", "paymentservice", "docker_logs_grep",
                               "rca_live_paymentservice", grep="postgres|query timeout|pool|sql|deadlock",
                               fail_patterns=["timeout", "pool", "postgres", "deadlock"]),
    "grep_payment_disk": _p("grep_payment_disk", "Payment disk logs", "paymentservice", "docker_logs_grep",
                            "rca_live_paymentservice", grep="no space|disk full|ENOSPC|write error",
                            fail_patterns=["no space", "disk full", "ENOSPC"]),
    "grep_payment_config": _p("grep_payment_config", "Payment config logs", "paymentservice", "docker_logs_grep",
                             "rca_live_paymentservice", grep="config|environment variable|not set|missing required",
                             fail_patterns=["not set", "missing", "misconfigured"]),
    "grep_frontend_dns_errors": _p("grep_frontend_dns_errors", "Frontend DNS logs", "frontend", "docker_logs_grep",
                                   "rca_live_frontend", grep="NXDOMAIN|name resolution|no such host|getaddrinfo",
                                   fail_patterns=["NXDOMAIN", "resolution", "no such host"]),
    "grep_frontend_tls_errors": _p("grep_frontend_tls_errors", "Frontend TLS logs", "frontend", "docker_logs_grep",
                                  "rca_live_frontend", grep="SSL|certificate|TLS|x509|handshake",
                                  fail_patterns=["certificate", "SSL", "handshake"]),
    "grep_frontend_rate_errors": _p("grep_frontend_rate_errors", "Frontend 429 logs", "frontend", "docker_logs_grep",
                                    "rca_live_frontend", grep="429|rate limit|too many requests|throttled",
                                    fail_patterns=["429", "rate limit"]),

    # Container state
    "container_redis_state": _p("container_redis_state", "Redis container", "redis", "docker_inspect", "rca_redis",
                              success_pattern="running", fail_patterns=["paused", "exited", "dead"]),
    "container_checkout_state": _p("container_checkout_state", "Checkout container", "checkoutservice",
                                   "docker_inspect", "rca_live_checkoutservice",
                                   success_pattern="running", fail_patterns=["paused", "exited"]),
    "container_cart_state": _p("container_cart_state", "Cart container", "cartservice", "docker_inspect",
                               "rca_live_cartservice", success_pattern="running",
                               fail_patterns=["paused", "exited", "CrashLoop"]),
    "disk_usage_check": _p("disk_usage_check", "Disk usage", "disk", "docker_exec", "rca_live_paymentservice",
                           command=["df", "-h", "/"], success_pattern="/",
                           fail_patterns=["100%", "9[0-9]%"]),
}


# KG node → primary probe
NODE_PROBE_MAP: dict[str, str] = {
    "symptom:checkout": "",
    "node:postgres": "postgres_ping",
    "node:postgres_pool": "postgres_connections",
    "node:postgres_deadlock": "postgres_deadlock_check",
    "node:postgres_slow": "postgres_slow_check",
    "node:redis": "redis_ping",
    "node:redis_mem": "redis_memory",
    "node:redis_container": "container_redis_state",
    "node:rabbitmq": "rabbitmq_ping",
    "node:rabbitmq_queue": "rabbitmq_queues",
    "node:aws": "aws_sts_check",
    "node:secrets": "aws_secret_check",
    "node:iam": "aws_iam_check",
    "node:s3": "s3_health_check",
    "node:dns": "dns_resolve_check",
    "node:tls": "tls_check",
    "node:ratelimit": "rate_limit_check",
    "node:network_timeout": "grep_checkout_errors",
    "node:partition": "container_checkout_state",
    "node:oom": "grep_cartservice_oom",
    "node:cpu": "grep_checkout_cpu",
    "node:disk": "grep_payment_disk",
    "node:circuit": "grep_checkout_circuit",
    "node:config": "grep_payment_config",
    "node:deploy": "container_cart_state",
    "node:checkoutservice": "health_checkoutservice",
    "node:cartservice": "health_cartservice",
    "node:paymentservice": "health_paymentservice",
    "node:frontend": "health_frontend",
    "node:cartservice_logs": "grep_cartservice_redis",
    "node:paymentservice_logs": "grep_payment_secrets",
    "node:checkoutservice_logs": "grep_checkout_errors",
}


def probe_for_node(node_id: str) -> ProbeDef | None:
    pid = NODE_PROBE_MAP.get(node_id, "")
    return PROBES.get(pid) if pid else None


def list_probes() -> list[dict[str, Any]]:
    return [{"id": p.id, "label": p.label, "component": p.component, "kind": p.kind} for p in PROBES.values()]


def format_probe_command(probe_id: str) -> str:
    """Human-readable harness command for UI / reports."""
    probe = PROBES.get(probe_id)
    if not probe:
        return probe_id
    if probe.kind == "docker_exec":
        return f"docker exec {probe.target} {' '.join(probe.command)}"
    if probe.kind == "docker_logs_grep":
        pat = probe.grep or "error"
        return f"docker logs --tail 80 {probe.target} | grep -iE '{pat}'"
    if probe.kind == "docker_inspect":
        return f"docker inspect {probe.target}"
    if probe.kind == "http":
        return f"curl -sf {probe.target}"
    if probe.command:
        return " ".join(probe.command)
    return probe.target


def export_kg_graph() -> dict[str, Any]:
    """Full KG for UI — Neo4j when available, else in-memory."""
    from rca.config import settings
    if settings.neo4j_enabled:
        try:
            from rca.kg.neo4j_store import export_graph
            g = export_graph()
            if g.get("node_count", 0) > 0:
                return g
        except Exception:
            pass
    from rca.kg.graph import build_fault_graph

    g = build_fault_graph()
    nodes = []
    for nid in g.nodes:
        data = dict(g.nodes[nid])
        data["id"] = nid
        data["probe_command"] = format_probe_command(data.get("probe_id", "")) if data.get("probe_id") else ""
        nodes.append(data)
    edges = [{"from": u, "to": v, "relation": "depends_on"} for u, v in g.edges]
    return {"nodes": nodes, "edges": edges, "node_count": len(nodes), "edge_count": len(edges)}
