"""Realistic multi-phase infra scenarios — production-like incident timelines.

Each scenario models how real outages unfold: trigger → cascade → user impact.
Phases activate mock-infra faults on a schedule and emit monitor alerts → SQS.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ScenarioPhase:
    delay_sec: float
    fault_id: str
    duration_sec: int = 60
    title: str = ""
    narrative: str = ""
    alert_message: str = ""
    monitor_name: str = ""
    severity: str = "warning"


@dataclass(frozen=True)
class InfraScenario:
    id: str
    title: str
    story: str
    user_impact: str
    difficulty: str  # easy | medium | hard
    duration_sec: int
    expected_root: str
    expected_component: str
    symptom_services: list[str]
    phases: list[ScenarioPhase]
    tags: list[str] = field(default_factory=list)
    traffic_burst: int = 0  # extra checkout requests at start


INFRA_SCENARIOS: dict[str, InfraScenario] = {}


def _s(
    id: str,
    title: str,
    story: str,
    user_impact: str,
    difficulty: str,
    expected_root: str,
    expected_component: str,
    symptom_services: list[str],
    phases: list[ScenarioPhase],
    **kwargs: Any,
) -> InfraScenario:
    duration = int(max(p.delay_sec for p in phases) + max(p.duration_sec for p in phases) + 30)
    return InfraScenario(
        id=id,
        title=title,
        story=story,
        user_impact=user_impact,
        difficulty=difficulty,
        duration_sec=duration,
        expected_root=expected_root,
        expected_component=expected_component,
        symptom_services=symptom_services,
        phases=phases,
        tags=kwargs.get("tags", []),
        traffic_burst=kwargs.get("traffic_burst", 0),
    )


# ── Register scenarios ──────────────────────────────────────────────────────

INFRA_SCENARIOS["black_friday_cart_meltdown"] = _s(
    "black_friday_cart_meltdown",
    "Black Friday — Cart Cache Meltdown",
    "Traffic spike overwhelms Redis memory. Evictions begin, cart reads miss, checkout latency "
    "breaches SLO. On-call sees cart 500s before Redis goes fully red.",
    "Checkout error rate >15%, cart add fails for 40% of users",
    "hard",
    "cartservice",
    "redis",
    ["frontend", "cartservice", "checkoutservice"],
    [
        ScenarioPhase(0, "redis_oom", 90, "Traffic surge",
                      "Loadgen at 2× — Redis memory climbing",
                      "Redis memory >90% on cart cluster", "redis_memory_pressure", "warning"),
        ScenarioPhase(45, "redis_down", 75, "Cache hard down",
                      "Eviction storm → connection timeouts → Redis unreachable",
                      "Cart service: redis connection refused", "redis_connection_errors", "critical"),
    ],
    tags=["cascade", "cache", "traffic"],
    traffic_burst=40,
)

INFRA_SCENARIOS["payment_db_cascade"] = _s(
    "payment_db_cascade",
    "Payment Path — DB Pool Cascade",
    "Deploy leaves a connection leak. Pool exhausts under steady checkout traffic. "
    "Payments queue, checkout circuit opens, frontend returns 503.",
    "Payment step fails after 30s timeout — checkout abandoned",
    "hard",
    "paymentservice",
    "postgres",
    ["checkoutservice", "paymentservice", "frontend"],
    [
        ScenarioPhase(0, "postgres_slow_query", 60, "Slow queries",
                      "Statement timeouts appear in payment logs",
                      "Postgres p95 query latency >2s", "postgres_slow_queries", "warning"),
        ScenarioPhase(40, "postgres_pool_exhausted", 75, "Pool exhausted",
                      "HikariPool timeout — all connections in use",
                      "paymentservice: connection pool exhausted", "postgres_pool_exhausted", "critical"),
        ScenarioPhase(70, "circuit_breaker_open", 50, "Circuit opens",
                      "Checkout stops calling payment — fail fast",
                      "checkoutservice circuit breaker open", "checkout_circuit_open", "critical"),
    ],
    tags=["cascade", "database", "circuit"],
)

INFRA_SCENARIOS["ingress_dns_cert_outage"] = _s(
    "ingress_dns_cert_outage",
    "Ingress — DNS + TLS Double Fault",
    "Bad cert rotation coincides with stale CoreDNS cache. Frontend cannot resolve "
    "or establish TLS to checkout. External monitors fire before internal ones.",
    "100% checkout unavailable from external probes",
    "medium",
    "frontend",
    "dns",
    ["frontend", "checkoutservice"],
    [
        ScenarioPhase(0, "dns_failure", 70, "DNS failure",
                      "CoreDNS NXDOMAIN for checkoutservice.internal",
                      "External synthetics: DNS resolution failed", "dns_resolution_failure", "critical"),
        ScenarioPhase(25, "tls_expired", 70, "TLS expired",
                      "Cert expired 2h ago — handshakes fail",
                      "SSL certificate verify failed on ingress", "tls_cert_expired", "critical"),
    ],
    tags=["network", "dns", "tls"],
)

INFRA_SCENARIOS["secrets_deploy_regression"] = _s(
    "secrets_deploy_regression",
    "Bad Deploy — Secrets + Config Regression",
    "New payment revision ships without PAYMENT_API_KEY and wrong secret ARN. "
    "Pod starts but payment DB creds missing — silent until first checkout.",
    "Payment step 500 — secrets ResourceNotFound",
    "medium",
    "paymentservice",
    "secrets",
    ["paymentservice", "checkoutservice", "frontend"],
    [
        ScenarioPhase(0, "config_missing", 55, "Config missing",
                      "PAYMENT_API_KEY not set in new pod spec",
                      "paymentservice: required env var missing", "config_missing", "warning"),
        ScenarioPhase(20, "secrets_misconfig", 65, "Secrets broken",
                      "Secret checkout/db returns ResourceNotFound",
                      "Secrets Manager: secret not found", "secrets_misconfig", "critical"),
    ],
    tags=["deploy", "secrets", "config"],
)

INFRA_SCENARIOS["message_bus_backpressure"] = _s(
    "message_bus_backpressure",
    "Checkout Events — RabbitMQ Backpressure",
    "Async checkout events flood a single queue. Broker hits memory alarm, "
    "publishers get nack'd, checkout appears to hang waiting for confirmation.",
    "Checkout completes but order confirmation delayed >5min",
    "medium",
    "checkoutservice",
    "rabbitmq",
    ["checkoutservice", "frontend"],
    [
        ScenarioPhase(0, "rabbitmq_queue_full", 80, "Queue backpressure",
                      "checkout.events queue at memory limit",
                      "RabbitMQ: queue full / resource alarm", "rabbitmq_queue_pressure", "warning"),
        ScenarioPhase(50, "rabbitmq_down", 60, "Broker down",
                      "Broker restart during alarm — AMQP connection refused",
                      "RabbitMQ broker unreachable", "rabbitmq_down", "critical"),
    ],
    tags=["messaging", "async"],
    traffic_burst=25,
)

INFRA_SCENARIOS["aws_region_impairment"] = _s(
    "aws_region_impairment",
    "AWS Region — STS + S3 Impairment",
    "Regional AWS endpoint degradation. STS fails, secrets cache stale, "
    "receipt upload to S3 fails. Payment service degrades gracefully then hard-fails.",
    "Receipts not persisted — payment marked failed",
    "hard",
    "paymentservice",
    "aws",
    ["paymentservice", "checkoutservice"],
    [
        ScenarioPhase(0, "aws_down", 55, "AWS API degraded",
                      "STS GetCallerIdentity returning 503",
                      "AWS regional endpoint unreachable", "aws_sts_errors", "warning"),
        ScenarioPhase(30, "iam_denied", 50, "IAM denied",
                      "Temporary creds expired — AccessDenied on secrets",
                      "IAM AccessDenied: secretsmanager:GetSecretValue", "iam_denied", "critical"),
        ScenarioPhase(55, "s3_unreachable", 50, "S3 down",
                      "Receipt bucket connection reset",
                      "S3 upload failures on payment receipts", "s3_unreachable", "critical"),
    ],
    tags=["cloud", "cascade"],
)

INFRA_SCENARIOS["network_partition_checkout"] = _s(
    "network_partition_checkout",
    "Network Partition — Checkout Isolated",
    "CNI misconfiguration isolates checkout pod from cart/payment subnet. "
    "Health checks pass locally but cross-service calls timeout.",
    "Checkout 503 — downstream unreachable",
    "hard",
    "checkoutservice",
    "network",
    ["checkoutservice", "frontend", "cartservice"],
    [
        ScenarioPhase(0, "connection_timeout", 65, "Downstream timeouts",
                      "i/o timeout calling cartservice:8080",
                      "checkoutservice: connection timed out", "checkout_downstream_timeout", "warning"),
        ScenarioPhase(35, "network_partition", 70, "Partition",
                      "Checkout pod isolated — no route to payment",
                      "Network partition detected on checkout pod", "network_partition", "critical"),
    ],
    tags=["network", "partition"],
)

INFRA_SCENARIOS["bad_rollout_crashloop"] = _s(
    "bad_rollout_crashloop",
    "Bad Rollout — Cart CrashLoop",
    "New cart image fails readiness (Redis sidecar misconfigured). "
    "Rolling update stalls at 50%, checkout hits unhealthy cart endpoints.",
    "Intermittent cart 503 — 50% of requests fail",
    "medium",
    "cartservice",
    "deploy",
    ["cartservice", "checkoutservice", "frontend"],
    [
        ScenarioPhase(0, "bad_deployment", 80, "CrashLoop",
                      "cartservice readiness probe failing — CrashLoopBackOff",
                      "Kubernetes: cartservice pods not ready", "cart_crashloop", "critical"),
        ScenarioPhase(40, "redis_down", 50, "Redis also down",
                      "Compounding: Redis maintenance overlapped rollout",
                      "Redis connection refused", "redis_down", "critical"),
    ],
    tags=["deploy", "kubernetes"],
)

INFRA_SCENARIOS["rate_limit_ddos"] = _s(
    "rate_limit_ddos",
    "Edge Rate Limit — Checkout Throttled",
    "Abusive traffic pattern triggers WAF rate limits. Legitimate checkout "
    "requests get 429'd at the edge before reaching services.",
    "429 on /checkout — users see 'try again'",
    "easy",
    "frontend",
    "ratelimit",
    ["frontend"],
    [
        ScenarioPhase(0, "rate_limit_429", 70, "Rate limited",
                      "Edge returning 429 Too Many Requests",
                      "Frontend: rate limit exceeded on checkout", "rate_limit_429", "critical"),
    ],
    tags=["edge", "application"],
    traffic_burst=60,
)

INFRA_SCENARIOS["postgres_primary_failover"] = _s(
    "postgres_primary_failover",
    "Database — Primary Hard Down",
    "Postgres primary container stops accepting connections mid-checkout. "
    "Classic on-call: connection refused in checkout and payment logs.",
    "Checkout persistence fails — orders not saved",
    "easy",
    "checkoutservice",
    "postgres",
    ["checkoutservice", "paymentservice", "frontend"],
    [
        ScenarioPhase(0, "postgres_down", 90, "Postgres down",
                      "FATAL: connection to postgres:5432 refused",
                      "PostgreSQL primary unreachable", "postgres_down", "critical"),
    ],
    tags=["database", "single-fault"],
)


def get_scenario(scenario_id: str) -> InfraScenario | None:
    return INFRA_SCENARIOS.get(scenario_id)


def list_infra_scenarios() -> list[dict[str, Any]]:
    return [
        {
            "id": s.id,
            "title": s.title,
            "story": s.story,
            "user_impact": s.user_impact,
            "difficulty": s.difficulty,
            "duration_sec": s.duration_sec,
            "expected_root": s.expected_root,
            "expected_component": s.expected_component,
            "symptom_services": s.symptom_services,
            "phase_count": len(s.phases),
            "tags": s.tags,
            "traffic_burst": s.traffic_burst,
        }
        for s in INFRA_SCENARIOS.values()
    ]


def scenario_detail(scenario_id: str) -> dict[str, Any] | None:
    s = get_scenario(scenario_id)
    if not s:
        return None
    base = next(x for x in list_infra_scenarios() if x["id"] == scenario_id)
    return {
        **base,
        "phases": [
            {
                "delay_sec": p.delay_sec,
                "fault_id": p.fault_id,
                "duration_sec": p.duration_sec,
                "title": p.title,
                "narrative": p.narrative,
                "alert_message": p.alert_message,
                "monitor_name": p.monitor_name,
                "severity": p.severity,
            }
            for p in s.phases
        ],
    }


def pick_random_scenario(difficulty: str | None = None) -> InfraScenario:
    import random
    pool = list(INFRA_SCENARIOS.values())
    if difficulty:
        pool = [s for s in pool if s.difficulty == difficulty]
    return random.choice(pool) if pool else next(iter(INFRA_SCENARIOS.values()))
