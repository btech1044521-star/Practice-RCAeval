"""Built-in free monitor — HTTP health + container state → SQS.

No Datadog, no API keys. Runs inside the event watcher.
"""
from __future__ import annotations

import time
from typing import Any

from rca.harness.discovery import service_health_urls
from rca.harness.docker_health import _inspect_container, container_for_service
from rca.harness.network import _probe_url
from rca.integrations.alerts import normalize_event

# service → last known healthy
_health_state: dict[str, bool] = {}
_container_state: dict[str, str] = {}


def check_service_health() -> list[dict[str, Any]]:
    """Probe /health on live microservices; return new failure events."""
    events: list[dict[str, Any]] = []
    for service, url in service_health_urls().items():
        probe = _probe_url(url)
        ok = bool(probe.get("ok"))
        prev = _health_state.get(service)
        _health_state[service] = ok
        if prev is not False and not ok:
            err = probe.get("error", "health check failed")
            events.append(normalize_event(
                source="builtin_health",
                service=service,
                message=f"{service} /health failing: {err}",
                severity="critical",
                monitor_name=f"{service}_health",
                fault_hint=_health_hint(service),
            ))
        elif prev is False and ok:
            pass  # recovered — no auto-investigate
    return events


def check_container_state() -> list[dict[str, Any]]:
    """Alert when infra containers stop or pause."""
    events: list[dict[str, Any]] = []
    for service in ("redis", "postgres", "rabbitmq", "frontend", "checkoutservice", "cartservice", "paymentservice"):
        container = container_for_service(service)
        if not container:
            continue
        info = _inspect_container(container)
        status = info.get("status", "unknown")
        prev = _container_state.get(container)
        _container_state[container] = status
        if prev in (None, "running") and status not in ("running",):
            events.append(normalize_event(
                source="builtin_container",
                service=service,
                message=f"Container {container} state={status} (paused={info.get('paused')}, oom={info.get('oom_killed')})",
                severity="critical",
                monitor_name=f"{service}_container",
                fault_hint=_health_hint(service),
            ))
    return events


def _health_hint(service: str) -> str | None:
    hints = {
        "cartservice": "redis_down",
        "paymentservice": "postgres_down",
        "checkoutservice": "postgres_down",
        "frontend": "dns_failure",
        "redis": "redis_down",
        "postgres": "postgres_down",
        "rabbitmq": "rabbitmq_down",
    }
    return hints.get(service)


def run_builtin_checks() -> list[dict[str, Any]]:
    """Return new failure events (does not publish — caller routes to SQS)."""
    return check_service_health() + check_container_state()
