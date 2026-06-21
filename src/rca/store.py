"""State stores: Redis for live agent status / partial findings, plus a cached
SQLAlchemy engine factory for Postgres (the durable run history).

Redis key layout (all namespaced by run_id):
    run:{run_id}:meta              -> JSON incident metadata
    run:{run_id}:status:{agent}    -> JSON live status for one agent
    run:{run_id}:finding:{agent}   -> JSON finished finding for one agent
    runs                           -> sorted set of run_ids (score = start ts)
"""
from __future__ import annotations

import json
import time
from functools import lru_cache
from typing import Any, Optional

import redis
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from rca.config import settings

AGENTS = ("metrics", "log", "trace")


@lru_cache
def get_redis() -> redis.Redis:
    return redis.Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        db=settings.redis_db,
        decode_responses=True,
        socket_connect_timeout=3,
        socket_timeout=3,
    )


def redis_available() -> bool:
    try:
        get_redis().ping()
        return True
    except Exception:
        return False


@lru_cache
def get_engine() -> Engine:
    return create_engine(settings.postgres_url, pool_pre_ping=True, future=True)


# --------------------------------------------------------------------------- #
# Redis-backed run state.
# --------------------------------------------------------------------------- #
class RunState:
    """Convenience wrapper around the Redis keys for a single run."""

    def __init__(self, run_id: str, r: Optional[redis.Redis] = None):
        self.run_id = run_id
        self.r = r or get_redis()

    def _get(self, key: str) -> Optional[str]:
        try:
            return self.r.get(key)
        except Exception:
            return None

    def _set(self, key: str, value: str) -> None:
        self.r.set(key, value)

    # ---- meta ----
    def set_meta(self, meta: dict[str, Any]) -> None:
        self._set(f"run:{self.run_id}:meta", json.dumps(meta))
        try:
            self.r.zadd("runs", {self.run_id: time.time()})
        except Exception:
            pass

    def get_meta(self) -> dict[str, Any]:
        raw = self._get(f"run:{self.run_id}:meta")
        return json.loads(raw) if raw else {}

    # ---- status ----
    def set_status(self, agent: str, state: str, message: str = "",
                   progress: float = 0.0, **extra: Any) -> None:
        payload = {
            "agent": agent,
            "state": state,           # idle | listening | analyzing | done | error
            "message": message,
            "progress": round(progress, 3),
            "ts": time.time(),
            **extra,
        }
        try:
            self._set(f"run:{self.run_id}:status:{agent}", json.dumps(payload))
        except Exception:
            pass

    def get_status(self, agent: str) -> dict[str, Any]:
        raw = self._get(f"run:{self.run_id}:status:{agent}")
        return json.loads(raw) if raw else {}

    def all_status(self) -> dict[str, dict[str, Any]]:
        return {a: self.get_status(a) for a in AGENTS}

    # ---- findings ----
    def set_finding(self, agent: str, finding: dict[str, Any]) -> None:
        try:
            self._set(f"run:{self.run_id}:finding:{agent}", json.dumps(finding))
        except Exception:
            pass

    def get_finding(self, agent: str) -> dict[str, Any]:
        raw = self._get(f"run:{self.run_id}:finding:{agent}")
        return json.loads(raw) if raw else {}

    def all_findings(self) -> dict[str, dict[str, Any]]:
        return {a: self.get_finding(a) for a in AGENTS}

    def wait_for_findings(self, agents: tuple[str, ...] = AGENTS,
                          timeout: float = 120.0, poll: float = 0.5) -> dict[str, dict]:
        """Block until every agent has written a finding (or timeout)."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            findings = {a: self.get_finding(a) for a in agents}
            if all(findings[a] for a in agents):
                return findings
            time.sleep(poll)
        return {a: self.get_finding(a) for a in agents}

    def clear(self) -> None:
        keys = self.r.keys(f"run:{self.run_id}:*")
        if keys:
            self.r.delete(*keys)


def list_runs(limit: int = 25) -> list[str]:
    r = get_redis()
    return r.zrevrange("runs", 0, limit - 1)
