"""Production-grade fault catalog — real errors SREs see on-call.

All faults are injectable locally via Docker (mock-infra + stress-ng + container pause).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ProductionFault:
    id: str
    label: str
    category: str
    icon: str
    component: str
    owner_service: str
    log_signatures: list[str]
    probe_ids: list[str]
    kg_entry_node: str
    inject: str  # flag | docker_pause | stress | admin
    inject_target: str = ""
    description: str = ""


# fmt: off
PRODUCTION_FAULTS: dict[str, ProductionFault] = {
    # ── Database ──
    "postgres_down": ProductionFault(
        "postgres_down", "Postgres Down", "database", "🗄", "postgres", "checkoutservice",
        ["connection refused", "could not connect to server", "postgres", "FATAL"],
        ["postgres_ping", "grep_checkout_db_errors"], "node:postgres", "docker_pause", "rca_postgres",
        "Primary DB unreachable — checkout persistence fails",
    ),
    "postgres_pool_exhausted": ProductionFault(
        "postgres_pool_exhausted", "Connection Pool Exhausted", "database", "🏊", "postgres", "paymentservice",
        ["connection pool exhausted", "too many connections", "pool timeout", "HikariPool"],
        ["postgres_connections", "grep_payment_db_errors"], "node:postgres_pool", "flag", "",
        "All DB connections in use — payment queries queue indefinitely",
    ),
    "postgres_deadlock": ProductionFault(
        "postgres_deadlock", "DB Deadlock", "database", "🔒", "postgres", "checkoutservice",
        ["deadlock detected", "40P01", "transaction rollback", "lock timeout"],
        ["postgres_deadlock_check", "grep_checkout_db_errors"], "node:postgres_deadlock", "flag", "",
        "Concurrent checkout transactions deadlocking",
    ),
    "postgres_slow_query": ProductionFault(
        "postgres_slow_query", "Slow Query / DB Latency", "database", "🐢", "postgres", "paymentservice",
        ["query timeout", "statement timeout", "slow query", "canceling statement"],
        ["postgres_slow_check", "grep_payment_db_errors"], "node:postgres_slow", "flag", "",
        "Queries exceeding statement_timeout — payment step hangs",
    ),

    # ── Cache ──
    "redis_down": ProductionFault(
        "redis_down", "Redis Down", "cache", "🛑", "redis", "cartservice",
        ["redis connection refused", "cache unavailable", "ECONNREFUSED", "NOAUTH"],
        ["redis_ping", "grep_cartservice_redis"], "node:redis", "docker_pause", "rca_redis",
        "Cart session cache unreachable",
    ),
    "redis_oom": ProductionFault(
        "redis_oom", "Redis OOM / Eviction", "cache", "💥", "redis", "cartservice",
        ["maxmemory", "OOM", "evicted", "cache miss storm"],
        ["redis_memory", "grep_cartservice_redis"], "node:redis_mem", "redis_oom", "rca_redis",
        "Redis hit maxmemory — keys evicted, cart reads miss",
    ),

    # ── Messaging ──
    "rabbitmq_down": ProductionFault(
        "rabbitmq_down", "RabbitMQ Broker Down", "messaging", "📨", "rabbitmq", "checkoutservice",
        ["broker unreachable", "amqp", "connection refused", "rabbitmq", "channel closed"],
        ["rabbitmq_ping", "grep_checkout_mq_errors"], "node:rabbitmq", "docker_pause", "rca_rabbitmq",
        "Event bus offline — async checkout events not published",
    ),
    "rabbitmq_queue_full": ProductionFault(
        "rabbitmq_queue_full", "Queue Full / Backpressure", "messaging", "📬", "rabbitmq", "checkoutservice",
        ["queue full", "backpressure", "publisher confirm nack", "resource alarm"],
        ["rabbitmq_queues", "grep_checkout_mq_errors"], "node:rabbitmq_queue", "flag", "",
        "Broker memory/disk alarm — publishers throttled",
    ),

    # ── Cloud / secrets ──
    "aws_down": ProductionFault(
        "aws_down", "AWS API / Region Down", "cloud", "☁", "aws", "paymentservice",
        ["ServiceUnavailable", "regional endpoint", "aws", "503"],
        ["aws_sts_check"], "node:aws", "flag", "aws_down",
        "STS/Secrets endpoints unreachable",
    ),
    "secrets_misconfig": ProductionFault(
        "secrets_misconfig", "Secrets Misconfigured", "cloud", "🔑", "secrets", "paymentservice",
        ["secret", "misconfigured", "ResourceNotFound", "not found", "CHECKOUT_DB_SECRET"],
        ["aws_secret_check", "grep_payment_secrets"], "node:secrets", "flag", "secrets_ok",
        "Secret ARN wrong or not mounted — payment DB creds missing",
    ),
    "iam_denied": ProductionFault(
        "iam_denied", "IAM Access Denied", "cloud", "🚫", "aws", "paymentservice",
        ["AccessDenied", "not authorized", "403", "UnauthorizedOperation"],
        ["aws_iam_check", "grep_payment_secrets"], "node:iam", "flag", "iam_denied",
        "Service role lacks secretsmanager:GetSecretValue",
    ),
    "s3_unreachable": ProductionFault(
        "s3_unreachable", "S3 / Object Store Down", "cloud", "📦", "s3", "paymentservice",
        ["s3", "NoSuchBucket", "connection reset", "object store"],
        ["s3_health_check", "grep_payment_secrets"], "node:s3", "flag", "s3_down",
        "Receipt artifact upload fails",
    ),

    # ── Network / DNS / TLS ──
    "dns_failure": ProductionFault(
        "dns_failure", "DNS Resolution Failure", "network", "🌐", "dns", "frontend",
        ["NXDOMAIN", "name resolution", "no such host", "DNS", "getaddrinfo failed"],
        ["dns_resolve_check", "grep_frontend_dns_errors"], "node:dns", "flag", "dns_failure",
        "Service discovery broken — upstream hostname does not resolve",
    ),
    "connection_timeout": ProductionFault(
        "connection_timeout", "Connection Timeout", "network", "⏱", "network", "checkoutservice",
        ["connection timed out", "i/o timeout", "deadline exceeded", "context deadline"],
        ["grep_checkout_errors", "health_checkoutservice"], "node:network_timeout", "flag", "conn_timeout",
        "TCP connect hangs — downstream never accepts",
    ),
    "tls_expired": ProductionFault(
        "tls_expired", "TLS Certificate Expired", "network", "🔐", "tls", "frontend",
        ["certificate expired", "SSL", "x509", "handshake failure", "CERTIFICATE_VERIFY_FAILED"],
        ["tls_check", "grep_frontend_tls_errors"], "node:tls", "flag", "tls_expired",
        "mTLS/HTTPS handshake fails on ingress or sidecar",
    ),
    "network_partition": ProductionFault(
        "network_partition", "Network Partition", "network", "🧱", "network", "checkoutservice",
        ["network partition", "split brain", "unreachable", "no route to host"],
        ["grep_checkout_errors", "container_checkout_state"], "node:partition", "docker_pause", "rca_live_checkoutservice",
        "Checkout pod isolated from cart/payment network",
    ),

    # ── Resources ──
    "oom_killed": ProductionFault(
        "oom_killed", "OOM Killed (Pod)", "resources", "💀", "memory", "cartservice",
        ["OOMKilled", "out of memory", "heap exhausted", "memory pressure", "killed"],
        ["grep_cartservice_oom", "health_cartservice"], "node:oom", "stress", "rca_live_cartservice",
        "Container exceeded memory limit — kubelet OOMKill",
    ),
    "cpu_throttle": ProductionFault(
        "cpu_throttle", "CPU Throttling", "resources", "🔥", "cpu", "checkoutservice",
        ["cpu throttled", "CFS throttled", "high cpu", "request throttled"],
        ["grep_checkout_cpu", "health_checkoutservice"], "node:cpu", "stress", "rca_live_checkoutservice",
        "CPU limit reached — latency spikes under load",
    ),
    "disk_full": ProductionFault(
        "disk_full", "Disk Full", "resources", "💿", "disk", "paymentservice",
        ["no space left", "disk full", "write error", "ENOSPC"],
        ["grep_payment_disk", "disk_usage_check"], "node:disk", "stress", "rca_live_paymentservice",
        "Ephemeral volume full — logs/receipts cannot write",
    ),

    # ── Application ──
    "rate_limit_429": ProductionFault(
        "rate_limit_429", "Rate Limited (429)", "application", "🚦", "ratelimit", "frontend",
        ["429", "rate limit", "too many requests", "throttled"],
        ["rate_limit_check", "grep_frontend_rate_errors"], "node:ratelimit", "flag", "rate_limit",
        "Upstream API quota exceeded — checkout rejected",
    ),
    "circuit_breaker_open": ProductionFault(
        "circuit_breaker_open", "Circuit Breaker Open", "application", "⚡", "circuit", "checkoutservice",
        ["circuit breaker", "circuit open", "bulkhead", "fail fast", "503"],
        ["grep_checkout_circuit", "health_checkoutservice"], "node:circuit", "flag", "circuit_open",
        "Downstream failures tripped breaker — fast-fail without retry",
    ),
    "config_missing": ProductionFault(
        "config_missing", "Config / Env Missing", "application", "⚙", "config", "paymentservice",
        ["config", "environment variable", "not set", "missing required", "misconfigured"],
        ["grep_payment_config", "health_paymentservice"], "node:config", "flag", "config_missing",
        "Required env var absent after deploy — service refuses to start",
    ),
    "bad_deployment": ProductionFault(
        "bad_deployment", "Bad Rollout / CrashLoop", "application", "🔄", "deploy", "cartservice",
        ["CrashLoopBackOff", "ImagePullBackOff", "readiness probe failed", "liveness probe failed"],
        ["container_cart_state", "health_cartservice"], "node:deploy", "docker_pause", "rca_live_cartservice",
        "New revision unhealthy — pods restart loop",
    ),
}
# fmt: on

FAULT_CATEGORIES = [
    ("database", "Database", "🗄"),
    ("cache", "Cache", "🛑"),
    ("messaging", "Messaging", "📨"),
    ("cloud", "Cloud & Secrets", "☁"),
    ("network", "Network / DNS / TLS", "🌐"),
    ("resources", "CPU / Memory / Disk", "💀"),
    ("application", "App / Config / Deploy", "⚙"),
]


def list_faults() -> list[dict[str, Any]]:
    return [
        {
            "id": f.id,
            "label": f.label,
            "category": f.category,
            "icon": f.icon,
            "component": f.component,
            "owner_service": f.owner_service,
            "description": f.description,
            "probe_ids": f.probe_ids,
        }
        for f in PRODUCTION_FAULTS.values()
    ]


def faults_by_category() -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {c[0]: [] for c in FAULT_CATEGORIES}
    for f in PRODUCTION_FAULTS.values():
        out.setdefault(f.category, []).append({
            "id": f.id,
            "label": f.label,
            "icon": f.icon,
            "description": f.description,
        })
    return out


def get_fault(fault_id: str) -> ProductionFault | None:
    return PRODUCTION_FAULTS.get(fault_id)
