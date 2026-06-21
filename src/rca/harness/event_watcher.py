"""Autonomous event watcher — subscribes to errors/faults and auto-runs probes.

Sources:
  - SQS ``rca-failure-events`` (Datadog webhooks, log bridge — primary)
  - Redis pub/sub ``rca:events`` (legacy fault injection when disabled)
  - ``fault_feed`` Redis list (legacy)
  - Live Docker log scrape → SQS in observability mode
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from typing import Any

from rca.config import settings
from rca.events import EVENT_CHANNEL, publish_event
from rca.fault_injector import get_fault_feed
from rca.live_collector import scrape_logs
from rca.probes.executor import run_probe
from rca.production_faults import PRODUCTION_FAULTS
from rca.store import get_redis

DEBOUNCE_SEC = 55
LOG_POLL_SEC = 5
FAULT_POLL_SEC = 4
SQS_POLL_SEC = 2
HEALTH_POLL_SEC = 15


def _match_fault(text: str, service: str = "") -> str | None:
    blob = f"{service} {text}".lower()
    best: tuple[int, str] | None = None
    for fault_id, fdef in PRODUCTION_FAULTS.items():
        for sig in fdef.log_signatures:
            if sig.lower() in blob:
                score = len(sig)
                if fdef.owner_service and fdef.owner_service.lower() in blob:
                    score += 20
                if not best or score > best[0]:
                    best = (score, fault_id)
    return best[1] if best else None


def _default_probes(service: str) -> list[str]:
    svc = service.lower().replace("rca_live_", "")
    defaults = {
        "checkoutservice": ["health_checkoutservice", "grep_checkout_errors"],
        "cartservice": ["grep_cartservice_redis", "redis_ping"],
        "paymentservice": ["grep_payment_secrets", "postgres_ping"],
        "frontend": ["grep_frontend_dns_errors", "dns_resolve_check"],
    }
    return defaults.get(svc, ["grep_checkout_errors", "health_checkoutservice"])


class EventWatcher:
    def __init__(self) -> None:
        self._enabled = True
        self._lock = threading.Lock()
        self._seen_log_lines: set[str] = set()
        self._seen_fault_ts: set[str] = set()
        self._cooldown: dict[str, float] = {}
        self._recent: list[dict[str, Any]] = []
        self._stats = {
            "events_seen": 0,
            "probes_run": 0,
            "investigations": 0,
            "sqs_events": 0,
            "health_checks": 0,
            "last_event_ts": None,
            "last_fault_id": None,
        }
        self._threads: list[threading.Thread] = []
        self._running = False
        self._pubsub_thread: threading.Thread | None = None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._pubsub_thread = threading.Thread(target=self._pubsub_loop, daemon=True, name="watcher-pubsub")
        self._pubsub_thread.start()
        loops = [
            (self._log_poll_loop, "watcher-logs"),
        ]
        if settings.builtin_monitor_enabled:
            loops.append((self._health_poll_loop, "watcher-health"))
        if settings.failure_pipeline == "sqs" and settings.sqs_enabled:
            loops.append((self._sqs_poll_loop, "watcher-sqs"))
        if not settings.observability_mode:
            loops.append((self._fault_poll_loop, "watcher-faults"))
        for target, name in loops:
            t = threading.Thread(target=target, daemon=True, name=name)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._running = False
        self._enabled = False

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self._enabled,
                "running": self._running,
                **self._stats,
                "recent_count": len(self._recent),
            }

    def recent_events(self, limit: int = 12) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._recent[:limit])

    def _record(self, event: dict[str, Any]) -> None:
        with self._lock:
            self._recent.insert(0, event)
            self._recent = self._recent[:40]
            self._stats["events_seen"] += 1
            self._stats["last_event_ts"] = event.get("ts")
            if event.get("fault_id"):
                self._stats["last_fault_id"] = event["fault_id"]

    def _cooldown_ok(self, key: str) -> bool:
        now = time.time()
        last = self._cooldown.get(key, 0)
        if now - last < DEBOUNCE_SEC:
            return False
        self._cooldown[key] = now
        return True

    def _pubsub_loop(self) -> None:
        while self._running:
            try:
                r = get_redis()
                pubsub = r.pubsub(ignore_subscribe_messages=True)
                pubsub.subscribe(EVENT_CHANNEL)
                for message in pubsub.listen():
                    if not self._running:
                        break
                    if message.get("type") != "message":
                        continue
                    try:
                        event = json.loads(message["data"])
                    except Exception:
                        continue
                    if event.get("type") == "fault_injected" and self._enabled:
                        self._on_fault_injected(event)
            except Exception:
                time.sleep(3)

    def _log_poll_loop(self) -> None:
        while self._running:
            if self._enabled:
                try:
                    self._scan_logs()
                except Exception:
                    pass
            time.sleep(LOG_POLL_SEC)

    def _fault_poll_loop(self) -> None:
        while self._running:
            if self._enabled:
                try:
                    self._scan_fault_feed()
                except Exception:
                    pass
            time.sleep(FAULT_POLL_SEC)

    def _scan_logs(self) -> None:
        data = scrape_logs(since_sec=LOG_POLL_SEC + 2)
        for sample in data.get("samples", []):
            if sample in self._seen_log_lines:
                continue
            self._seen_log_lines.add(sample)
            if len(self._seen_log_lines) > 500:
                self._seen_log_lines = set(list(self._seen_log_lines)[-300:])
            service = sample.split(":", 1)[0].strip() if ":" in sample else ""
            msg = sample.split(":", 1)[-1].strip()
            fault_id = _match_fault(msg, service)
            if not fault_id:
                continue
            if settings.observability_mode and settings.failure_pipeline == "sqs":
                try:
                    from rca.integrations.sqs import publish_failure_event
                    publish_failure_event({
                        "source": "logs",
                        "service": service,
                        "message": msg[:240],
                        "severity": "warning",
                        "fault_hint": fault_id,
                    })
                except Exception:
                    pass
                continue
            key = f"log:{fault_id}:{service}"
            if not self._cooldown_ok(key):
                continue
            self._react(
                source="logs",
                fault_id=fault_id,
                service=service,
                message=msg[:240],
                event_type="error_detected",
            )

    def _scan_fault_feed(self) -> None:
        for entry in get_fault_feed(6):
            ts = str(entry.get("ts", ""))
            fault = entry.get("fault", "")
            svc = entry.get("service", "")
            dedupe = f"{ts}:{fault}:{svc}"
            if dedupe in self._seen_fault_ts:
                continue
            self._seen_fault_ts.add(dedupe)
            if len(self._seen_fault_ts) > 200:
                self._seen_fault_ts = set(list(self._seen_fault_ts)[-120:])
            key = f"feed:{fault}:{svc}"
            if not self._cooldown_ok(key):
                continue
            self._react(
                source="fault_feed",
                fault_id=fault,
                service=svc,
                message=entry.get("label", fault),
                event_type="fault_injected",
            )

    def _health_poll_loop(self) -> None:
        interval = max(5, settings.builtin_health_poll_sec)
        while self._running:
            if self._enabled:
                try:
                    from rca.integrations.builtin_monitor import run_builtin_checks
                    from rca.integrations.sqs import publish_failure_event

                    events = run_builtin_checks()
                    with self._lock:
                        self._stats["health_checks"] += 1
                    for ev in events:
                        key = f"health:{ev.get('service')}:{ev.get('monitor_name')}"
                        if not self._cooldown_ok(key):
                            continue
                        if settings.failure_pipeline == "sqs" and settings.sqs_enabled:
                            publish_failure_event(ev)
                        else:
                            self._react_failure_event(ev, source=ev.get("source", "builtin_health"))
                except Exception:
                    pass
            time.sleep(interval)

    def _sqs_poll_loop(self) -> None:
        while self._running:
            if self._enabled:
                try:
                    self._poll_sqs()
                except Exception:
                    pass
            time.sleep(SQS_POLL_SEC)

    def _poll_sqs(self) -> None:
        from rca.integrations.sqs import ack_event, receive_failure_events

        for event in receive_failure_events(max_messages=5, wait_sec=1):
            event_id = event.get("event_id", "")
            key = f"sqs:{event_id}"
            if not self._cooldown_ok(key):
                ack_event(event)
                continue
            with self._lock:
                self._stats["sqs_events"] += 1
            self._react_failure_event(event, source=event.get("source", "sqs"))
            ack_event(event)

    def _react_failure_event(self, event: dict[str, Any], *, source: str) -> None:
        fault_id = event.get("fault_hint") or _match_fault(
            event.get("message", ""), event.get("service", "")
        ) or ""
        self._react(
            source=source,
            fault_id=fault_id,
            service=event.get("service", ""),
            message=event.get("message", "")[:240],
            event_type="failure_detected",
            failure_event=event,
            inject_fault=not settings.observability_mode and bool(fault_id),
        )

    def _on_fault_injected(self, event: dict[str, Any]) -> None:
        if settings.observability_mode:
            return
        fault_id = event.get("fault_id") or event.get("fault", "")
        service = event.get("service", "")
        key = f"pub:{fault_id}:{service}"
        if not self._cooldown_ok(key):
            return
        self._react(
            source="pubsub",
            fault_id=fault_id,
            service=service,
            message=event.get("message", event.get("label", "")),
            event_type="fault_injected",
            inject_fault=True,
        )

    def _react(
        self,
        *,
        source: str,
        fault_id: str,
        service: str,
        message: str,
        event_type: str,
        failure_event: dict[str, Any] | None = None,
        inject_fault: bool = False,
    ) -> None:
        fdef = PRODUCTION_FAULTS.get(fault_id) if fault_id else None
        probe_ids = (fdef.probe_ids[:3] if fdef else []) or _default_probes(service)
        run_id = f"watcher-{uuid.uuid4().hex[:8]}"

        detected = {
            "type": event_type,
            "source": source,
            "fault_id": fault_id,
            "service": service,
            "message": message,
            "probe_ids": probe_ids,
            "run_id": run_id,
            "auto": True,
        }
        publish_event(detected)
        self._record(detected)

        if not probe_ids:
            return

        publish_event({
            "type": "probe_started",
            "fault_id": fault_id,
            "service": service,
            "probe_ids": probe_ids,
            "run_id": run_id,
            "auto": True,
        })

        results: list[dict[str, Any]] = []
        any_fail = False
        for pid in probe_ids:
            try:
                res = run_probe(pid)
                results.append(res)
                if not res.get("passed", True):
                    any_fail = True
            except Exception as exc:
                results.append({"probe_id": pid, "passed": False, "error": str(exc)})
                any_fail = True

        with self._lock:
            self._stats["probes_run"] += len(probe_ids)

        done = {
            "type": "probe_done",
            "fault_id": fault_id,
            "service": service,
            "probe_ids": probe_ids,
            "results": results,
            "any_fail": any_fail,
            "run_id": run_id,
            "auto": True,
        }
        publish_event(done)
        self._record(done)

        if any_fail or (failure_event and event_type == "failure_detected"):
            threading.Thread(
                target=self._escalate,
                args=(fault_id, run_id, failure_event, inject_fault),
                daemon=True,
                name=f"watcher-inv-{run_id}",
            ).start()

    def _escalate(
        self,
        fault_id: str,
        parent_run_id: str,
        failure_event: dict[str, Any] | None = None,
        inject_fault: bool = False,
    ) -> None:
        try:
            from rca.harness.orchestrator import run_agent_investigation

            publish_event({
                "type": "investigation_started",
                "fault_id": fault_id,
                "parent_run_id": parent_run_id,
                "auto": True,
                "source": (failure_event or {}).get("source", "watcher"),
            })
            with self._lock:
                self._stats["investigations"] += 1
            inv = run_agent_investigation(
                inject_fault=fault_id if inject_fault else None,
                failure_event=failure_event,
                max_steps=10,
                max_retries=2,
            )
            publish_event({
                "type": "investigation_done",
                "fault_id": fault_id,
                "parent_run_id": parent_run_id,
                "run_id": inv.get("run_id"),
                "root_component": inv.get("root_component"),
                "step_count": inv.get("step_count"),
                "auto": True,
            })
            self._record({
                "type": "investigation_done",
                "fault_id": fault_id,
                "root_component": inv.get("root_component"),
                "run_id": inv.get("run_id"),
            })
        except Exception as exc:
            publish_event({
                "type": "investigation_error",
                "fault_id": fault_id,
                "error": str(exc),
                "auto": True,
            })


_watcher: EventWatcher | None = None


def get_watcher() -> EventWatcher:
    global _watcher
    if _watcher is None:
        _watcher = EventWatcher()
    return _watcher
