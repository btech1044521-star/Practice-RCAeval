"""Redis pub/sub event bus for autonomous harness reactions."""
from __future__ import annotations

import json
import time
from typing import Any

from rca.store import get_redis

EVENT_CHANNEL = "rca:events"
EVENTS_LIST = "watcher:events"
MAX_EVENTS = 200


def publish_event(event: dict[str, Any]) -> None:
    """Push to pub/sub channel and durable recent-events list."""
    payload = {**event, "ts": event.get("ts", time.time())}
    try:
        r = get_redis()
        body = json.dumps(payload)
        r.publish(EVENT_CHANNEL, body)
        r.lpush(EVENTS_LIST, body)
        r.ltrim(EVENTS_LIST, 0, MAX_EVENTS - 1)
    except Exception:
        pass


def list_events(limit: int = 30) -> list[dict[str, Any]]:
    try:
        r = get_redis()
        raw = r.lrange(EVENTS_LIST, 0, max(0, limit - 1))
        out: list[dict[str, Any]] = []
        for item in raw:
            try:
                out.append(json.loads(item))
            except Exception:
                pass
        return out
    except Exception:
        return []
