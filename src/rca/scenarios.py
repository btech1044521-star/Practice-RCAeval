"""Realistic incident scenarios for demo and RCA narrative.

Each scenario models how an on-call engineer would progress:
  symptom → correlation → dependency drill-down → root cause
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class IncidentScenario:
    id: str
    title: str
    story: str
    root_service: str
    root_component: str | None  # redis, postgres, rabbitmq, or None
    fault: str
    symptom_services: list[str]
    log_signatures: list[str]
    metric_hints: list[str] = field(default_factory=list)
    user_impact: str = "Checkout latency SLO breach"


SCENARIOS: dict[str, IncidentScenario] = {
    "checkout_cpu": IncidentScenario(
        id="checkout_cpu",
        title="Checkout Slow — CPU Exhaustion",
        story="Shoppers report slow checkout. CPU saturation on the payment path.",
        root_service="checkoutservice",
        root_component=None,
        fault="cpu",
        symptom_services=["frontend", "checkoutservice"],
        log_signatures=["high cpu", "throttle", "cpu utilisation"],
        metric_hints=["cpu", "latency"],
        user_impact="Checkout p95 latency > 2s",
    ),
    "redis_cache_down": IncidentScenario(
        id="redis_cache_down",
        title="Cart Errors — Redis Cache Unavailable",
        story="Cart operations fail intermittently. Logs show Redis connection refused.",
        root_service="cartservice",
        root_component="redis",
        fault="loss",
        symptom_services=["frontend", "checkoutservice", "cartservice"],
        log_signatures=[
            "redis connection refused",
            "redis unavailable",
            "cache unavailable",
            "econnrefused",
            "connection reset",
        ],
        metric_hints=["error", "latency"],
        user_impact="Add-to-cart and checkout return 500 errors",
    ),
    "memory_overload": IncidentScenario(
        id="memory_overload",
        title="Service Crash Loop — Memory Overload",
        story="Pod restart loop detected. Heap exhaustion and OOM killer events.",
        root_service="cartservice",
        root_component=None,
        fault="mem",
        symptom_services=["cartservice", "checkoutservice", "frontend"],
        log_signatures=["outofmemory", "oom", "heap exhausted", "memory pressure"],
        metric_hints=["mem", "memory", "rss"],
        user_impact="Cart service unavailable — cascading checkout failures",
    ),
    "redis_memory_pressure": IncidentScenario(
        id="redis_memory_pressure",
        title="Cache Evictions — Redis Memory Pressure",
        story="Redis hit maxmemory; evictions spike and cart reads degrade.",
        root_service="cartservice",
        root_component="redis",
        fault="mem",
        symptom_services=["cartservice", "checkoutservice"],
        log_signatures=[
            "redis oom",
            "maxmemory",
            "evicted",
            "cache miss storm",
            "memory pressure",
        ],
        metric_hints=["mem", "latency"],
        user_impact="Cart reads slow; checkout times out waiting on cart",
    ),
    "payment_timeout": IncidentScenario(
        id="payment_timeout",
        title="Payment Timeouts — Downstream DB Latency",
        story="Payments hang then fail. Connection pool exhaustion to Postgres.",
        root_service="paymentservice",
        root_component="postgres",
        fault="delay",
        symptom_services=["checkoutservice", "frontend", "paymentservice"],
        log_signatures=[
            "connection pool exhausted",
            "db timeout",
            "postgres",
            "query timeout",
            "deadline exceeded",
        ],
        metric_hints=["latency", "duration"],
        user_impact="Checkout completes cart step but payment step fails",
    ),
}

# Map case_id patterns / fault combos to scenarios.
CASE_SCENARIO_MAP: dict[str, str] = {
    "checkoutservice_cpu": "checkout_cpu",
    "cartservice_mem": "memory_overload",
    "cartservice_redis": "redis_cache_down",
    "cartservice_redis_mem": "redis_memory_pressure",
    "paymentservice_delay": "payment_timeout",
    "live_checkoutservice_cpu": "checkout_cpu",
    "live_cartservice_mem": "memory_overload",
    "live_cartservice_redis": "redis_cache_down",
    "live_cartservice_redis_down": "redis_cache_down",
    "live_paymentservice_delay": "payment_timeout",
}

SCENARIO_CASES: dict[str, str] = {
    "checkout_cpu": "checkoutservice_cpu/1",
    "redis_cache_down": "cartservice_redis/1",
    "memory_overload": "cartservice_mem/1",
    "redis_memory_pressure": "cartservice_redis_mem/1",
    "payment_timeout": "paymentservice_delay/1",
}


def scenario_for_case(case_id: str, fault: str | None = None, service: str | None = None) -> IncidentScenario | None:
    """Resolve the best scenario for a run."""
    if not case_id:
        return None
    for key, sid in CASE_SCENARIO_MAP.items():
        if key in case_id:
            return SCENARIOS.get(sid)
    if service and fault:
        guess = f"{service}_{fault}"
        if guess in CASE_SCENARIO_MAP:
            return SCENARIOS.get(CASE_SCENARIO_MAP[guess])
    return None


def list_scenarios() -> list[dict[str, Any]]:
    return [
        {
            "id": s.id,
            "title": s.title,
            "story": s.story,
            "root_service": s.root_service,
            "root_component": s.root_component,
            "fault": s.fault,
            "user_impact": s.user_impact,
        }
        for s in SCENARIOS.values()
    ]
