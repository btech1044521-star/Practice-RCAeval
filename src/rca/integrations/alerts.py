"""Unified alert ingestion — free monitors → SQS failure events.

Supports:
  - Built-in health + log watcher (default, no API keys)
  - Prometheus Alertmanager webhooks
  - Grafana alert webhooks
  - Generic JSON
  - Datadog (via datadog.py)
"""
from __future__ import annotations

import re
import time
import uuid
from typing import Any, Optional

from rca.integrations.sqs import publish_failure_event
from rca.production_faults import PRODUCTION_FAULTS

_HINT_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"dns|resolve|hostname", re.I), "dns_failure"),
    (re.compile(r"redis|cache", re.I), "redis_down"),
    (re.compile(r"postgres|database|\bdb\b", re.I), "postgres_down"),
    (re.compile(r"rabbit|mq", re.I), "rabbitmq_down"),
    (re.compile(r"secret|credential", re.I), "secrets_misconfig"),
    (re.compile(r"tls|cert", re.I), "tls_expired"),
]


def _hint_from_text(*parts: str) -> Optional[str]:
    blob = " ".join(p for p in parts if p)
    for pat, fault_id in _HINT_PATTERNS:
        if pat.search(blob):
            return fault_id
    return None


def _service_from_labels(labels: dict[str, str]) -> str:
    for key in ("service", "job", "instance", "container", "name"):
        val = labels.get(key, "")
        if not val:
            continue
        val = val.replace("http://", "").replace("https://", "")
        val = val.split("/")[0].split(":")[0]
        if "checkoutservice" in val:
            return "checkoutservice"
        if "cartservice" in val:
            return "cartservice"
        if "paymentservice" in val:
            return "paymentservice"
        if "frontend" in val:
            return "frontend"
        return val
    return ""


def normalize_event(
    *,
    source: str,
    message: str,
    service: str = "",
    severity: str = "warning",
    monitor_name: str = "",
    fault_hint: str | None = None,
    tags: list[str] | None = None,
    alert_id: str | None = None,
) -> dict[str, Any]:
    hint = fault_hint or _hint_from_text(message, monitor_name, service, " ".join(tags or []))
    if not hint and service:
        for fid, fdef in PRODUCTION_FAULTS.items():
            if fdef.owner_service == service:
                hint = fid
                break
    return {
        "event_id": alert_id or f"alert-{uuid.uuid4().hex[:12]}",
        "source": source,
        "alert_id": alert_id,
        "monitor_name": monitor_name or f"{service or 'stack'} alert",
        "service": service,
        "severity": severity,
        "message": message[:500],
        "tags": tags or [],
        "fault_hint": hint,
        "ts": time.time(),
    }


def parse_alertmanager(body: dict[str, Any]) -> list[dict[str, Any]]:
    """Prometheus Alertmanager webhook (free, self-hosted)."""
    events: list[dict[str, Any]] = []
    for alert in body.get("alerts") or []:
        if alert.get("status") != "firing":
            continue
        labels = alert.get("labels") or {}
        ann = alert.get("annotations") or {}
        service = _service_from_labels(labels)
        msg = ann.get("summary") or ann.get("description") or labels.get("alertname", "Alert firing")
        sev = labels.get("severity", "critical")
        events.append(normalize_event(
            source="prometheus",
            message=msg,
            service=service,
            severity=sev,
            monitor_name=labels.get("alertname", "prometheus_alert"),
            alert_id=alert.get("fingerprint"),
            tags=[f"{k}:{v}" for k, v in labels.items()],
        ))
    return events


def parse_grafana(body: dict[str, Any]) -> list[dict[str, Any]]:
    """Grafana unified alerting webhook (free self-hosted or cloud free tier)."""
    events: list[dict[str, Any]] = []
    alerts = body.get("alerts") or ([body] if body.get("status") else [])
    for alert in alerts:
        if alert.get("status") not in ("firing", "alerting", None):
            continue
        labels = alert.get("labels") or {}
        ann = alert.get("annotations") or {}
        service = _service_from_labels(labels)
        msg = ann.get("summary") or ann.get("description") or body.get("title", "Grafana alert")
        events.append(normalize_event(
            source="grafana",
            message=msg,
            service=service,
            severity=labels.get("severity", "warning"),
            monitor_name=labels.get("alertname") or body.get("ruleName", "grafana_alert"),
            alert_id=alert.get("fingerprint") or body.get("ruleId"),
            tags=[f"{k}:{v}" for k, v in labels.items()],
        ))
    return events


def parse_generic(body: dict[str, Any]) -> dict[str, Any]:
    """Uptime Kuma, custom scripts, manual POST."""
    return normalize_event(
        source=body.get("source", "webhook"),
        message=body.get("message") or body.get("text") or body.get("title", "Alert"),
        service=body.get("service") or body.get("host", ""),
        severity=body.get("severity") or body.get("alert_type", "warning"),
        monitor_name=body.get("monitor_name") or body.get("name", ""),
        fault_hint=body.get("fault_hint"),
        tags=body.get("tags") if isinstance(body.get("tags"), list) else [],
        alert_id=body.get("alert_id") or body.get("event_id"),
    )


def detect_and_parse(body: dict[str, Any]) -> list[dict[str, Any]]:
    if body.get("alerts") and body.get("groupLabels") is not None:
        return parse_alertmanager(body)
    if body.get("alerts") or body.get("ruleName") or body.get("state") == "alerting":
        parsed = parse_grafana(body)
        if parsed:
            return parsed
    if body.get("alerts"):
        return parse_alertmanager(body)
    return [parse_generic(body)]


def enqueue_alerts(body: dict[str, Any]) -> dict[str, Any]:
    events = detect_and_parse(body)
    results = []
    for ev in events:
        results.append(publish_failure_event(ev))
    return {"ok": True, "count": len(events), "events": events, "sqs": results}


def simulate_alert(
    *,
    service: str,
    message: str,
    monitor_name: str = "",
    severity: str = "critical",
    fault_hint: str | None = None,
    source: str = "simulate",
) -> dict[str, Any]:
    ev = normalize_event(
        source=source,
        message=message,
        service=service,
        severity=severity,
        monitor_name=monitor_name or f"{service} health",
        fault_hint=fault_hint,
    )
    sqs = publish_failure_event(ev)
    return {"ok": True, "event": ev, "sqs": sqs}
