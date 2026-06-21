"""Datadog integration — webhook alerts → SQS failure events."""
from __future__ import annotations

import re
import time
import uuid
from typing import Any, Optional

from rca.config import settings
from rca.integrations.sqs import publish_failure_event
from rca.production_faults import PRODUCTION_FAULTS

# Map Datadog monitor / tag patterns → KG fault hints
_MONITOR_HINTS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"dns|resolve|hostname", re.I), "dns_failure"),
    (re.compile(r"redis|cache", re.I), "redis_down"),
    (re.compile(r"postgres|database|db", re.I), "postgres_down"),
    (re.compile(r"rabbit|mq", re.I), "rabbitmq_down"),
    (re.compile(r"secret|credential", re.I), "secrets_misconfig"),
    (re.compile(r"tls|cert", re.I), "tls_expired"),
    (re.compile(r"rate.?limit", re.I), "rate_limit_exceeded"),
]


def _hint_from_text(*parts: str) -> Optional[str]:
    blob = " ".join(p for p in parts if p)
    for pat, fault_id in _MONITOR_HINTS:
        if pat.search(blob):
            return fault_id
    return None


def parse_webhook(body: dict[str, Any]) -> dict[str, Any]:
    """Normalize Datadog monitor webhook payload."""
    # Datadog webhook v1/v2 shapes vary; accept common fields.
    title = body.get("title") or body.get("alert_title") or body.get("event_title") or ""
    text = body.get("text") or body.get("body") or body.get("event_msg") or body.get("message") or ""
    monitor = body.get("monitor_name") or body.get("alert_metric") or title
    alert_id = str(body.get("id") or body.get("alert_id") or body.get("event_id") or uuid.uuid4().hex[:12])
    tags = body.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]

    service = body.get("service") or body.get("host") or ""
    for tag in tags:
        if tag.startswith("service:"):
            service = tag.split(":", 1)[1]
        elif tag.startswith("kube_service:"):
            service = tag.split(":", 1)[1]

    severity = (body.get("alert_type") or body.get("priority") or body.get("severity") or "warning").lower()
    if severity in ("error", "critical", "high"):
        severity = "critical"
    elif severity in ("warn", "warning", "medium"):
        severity = "warning"
    else:
        severity = "info"

    fault_hint = _hint_from_text(monitor, text, title, service, " ".join(tags))
    if not fault_hint and service:
        for fid, fdef in PRODUCTION_FAULTS.items():
            if fdef.owner_service == service.replace("rca_live_", "").replace("service", "service"):
                fault_hint = fid
                break

    return {
        "event_id": f"dd-{alert_id}",
        "source": "datadog",
        "alert_id": alert_id,
        "monitor_name": monitor,
        "service": service.replace("rca_live_", ""),
        "severity": severity,
        "message": (text or title)[:500],
        "tags": tags,
        "fault_hint": fault_hint,
        "ts": time.time(),
    }


def handle_webhook(body: dict[str, Any], *, secret: str | None = None) -> dict[str, Any]:
    """Validate optional secret, parse, enqueue to SQS."""
    expected = secret or settings.datadog_webhook_secret
    if expected and body.get("secret") not in (expected, None) and body.get("token") != expected:
        # Allow header-based auth passed in body by our simulate endpoint
        if body.get("_auth") != expected:
            return {"ok": False, "error": "invalid webhook secret"}

    event = parse_webhook(body)
    result = publish_failure_event(event)
    return {"ok": True, "event": event, "sqs": result}


def simulate_alert(
    *,
    service: str,
    message: str,
    monitor_name: str = "",
    severity: str = "critical",
    fault_hint: str | None = None,
) -> dict[str, Any]:
    """Demo/local: simulate a Datadog monitor firing without real DD infra."""
    return handle_webhook({
        "title": monitor_name or f"[{severity.upper()}] {service} anomaly",
        "text": message,
        "monitor_name": monitor_name or f"{service} error rate",
        "service": service,
        "alert_type": severity,
        "tags": [f"service:{service}", "env:local", "source:simulate"],
        "fault_hint": fault_hint,
        "_auth": settings.datadog_webhook_secret,
    })
