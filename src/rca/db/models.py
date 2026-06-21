"""Run persistence: Postgres when available, SQLite fallback otherwise.

Postgres (via ``make up``) is the primary store. If it is unreachable — e.g. port
5432 is already taken by another database — runs are saved to ``artifacts/runs.db``
so offline tests and the dashboard still have history.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from rca.config import REPO_ROOT, settings

SQLITE_PATH = REPO_ROOT / "artifacts" / "runs.db"
_backend: str | None = None  # "postgres" | "sqlite"


def _hit(predicted: list[str], ground_truth: Optional[str], k: int) -> bool:
    if not ground_truth or not predicted:
        return False
    return ground_truth in predicted[:k]


def _row_dict(
    run_id: str,
    case_id: str,
    result: dict[str, Any],
    *,
    root_cause_gt: Optional[str],
    fault_type_gt: Optional[str],
    latency_sec: float,
    agent_findings: Optional[dict],
    merged_evidence: Optional[dict],
) -> dict[str, Any]:
    top_k = result.get("top_k", [])
    return {
        "run_id": run_id,
        "case_id": case_id,
        "root_cause_gt": root_cause_gt,
        "fault_type_gt": fault_type_gt,
        "predicted_top1": result.get("top_service"),
        "predicted_topk": json.dumps(top_k),
        "suspected_fault": result.get("suspected_fault"),
        "hit_at_1": _hit(top_k, root_cause_gt, 1),
        "hit_at_3": _hit(top_k, root_cause_gt, 3),
        "hit_at_5": _hit(top_k, root_cause_gt, 5),
        "latency_sec": latency_sec,
        "explanation": result.get("explanation"),
        "graph_path": result.get("graph_path"),
        "merged_evidence": json.dumps(merged_evidence or {}),
        "agent_findings": json.dumps(agent_findings or {}),
    }


@lru_cache
def _postgres_engine() -> Engine:
    return create_engine(settings.postgres_url, pool_pre_ping=True, future=True)


def _postgres_reachable() -> bool:
    try:
        with _postgres_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def _active_backend() -> str:
    global _backend
    if _backend:
        return _backend
    if _postgres_reachable():
        _backend = "postgres"
    else:
        _backend = "sqlite"
    return _backend


# --------------------------------------------------------------------------- #
# SQLite fallback
# --------------------------------------------------------------------------- #
def _ensure_sqlite() -> None:
    SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(SQLITE_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS runs (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id          TEXT NOT NULL UNIQUE,
                case_id         TEXT NOT NULL,
                root_cause_gt   TEXT,
                fault_type_gt   TEXT,
                predicted_top1  TEXT,
                predicted_topk  TEXT,
                suspected_fault TEXT,
                hit_at_1        INTEGER,
                hit_at_3        INTEGER,
                hit_at_5        INTEGER,
                latency_sec     REAL,
                explanation     TEXT,
                graph_path      TEXT,
                merged_evidence TEXT,
                agent_findings  TEXT,
                created_at      TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)


def _save_sqlite(row: dict[str, Any]) -> int:
    _ensure_sqlite()
    with sqlite3.connect(SQLITE_PATH) as conn:
        cur = conn.execute(
            """
            INSERT INTO runs (
                run_id, case_id, root_cause_gt, fault_type_gt,
                predicted_top1, predicted_topk, suspected_fault,
                hit_at_1, hit_at_3, hit_at_5,
                latency_sec, explanation, graph_path,
                merged_evidence, agent_findings
            ) VALUES (
                :run_id, :case_id, :root_cause_gt, :fault_type_gt,
                :predicted_top1, :predicted_topk, :suspected_fault,
                :hit_at_1, :hit_at_3, :hit_at_5,
                :latency_sec, :explanation, :graph_path,
                :merged_evidence, :agent_findings
            )
            """,
            {
                **row,
                "hit_at_1": int(row["hit_at_1"]),
                "hit_at_3": int(row["hit_at_3"]),
                "hit_at_5": int(row["hit_at_5"]),
            },
        )
        return int(cur.lastrowid)


def _list_sqlite(limit: int) -> list[dict[str, Any]]:
    _ensure_sqlite()
    with sqlite3.connect(SQLITE_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT run_id, case_id, root_cause_gt, predicted_top1,
                   suspected_fault, hit_at_1, hit_at_3, hit_at_5,
                   latency_sec, created_at
            FROM runs ORDER BY created_at DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def _get_sqlite(run_id: str) -> Optional[dict[str, Any]]:
    _ensure_sqlite()
    with sqlite3.connect(SQLITE_PATH) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    return dict(row) if row else None


# --------------------------------------------------------------------------- #
# Postgres
# --------------------------------------------------------------------------- #
def _ensure_postgres() -> None:
    schema_path = Path(__file__).with_name("schema.sql")
    engine = _postgres_engine()
    with engine.begin() as conn:
        exists = conn.execute(text("SELECT to_regclass('public.runs')")).scalar()
        if exists:
            return
        with open(schema_path) as f:
            conn.execute(text(f.read()))


def _save_postgres(row: dict[str, Any]) -> int:
    engine = _postgres_engine()
    with engine.begin() as conn:
        res = conn.execute(
            text("""
                INSERT INTO runs (
                    run_id, case_id, root_cause_gt, fault_type_gt,
                    predicted_top1, predicted_topk, suspected_fault,
                    hit_at_1, hit_at_3, hit_at_5,
                    latency_sec, explanation, graph_path,
                    merged_evidence, agent_findings
                ) VALUES (
                    :run_id, :case_id, :root_cause_gt, :fault_type_gt,
                    :predicted_top1, :predicted_topk, :suspected_fault,
                    :hit_at_1, :hit_at_3, :hit_at_5,
                    :latency_sec, :explanation, :graph_path,
                    CAST(:merged_evidence AS jsonb), CAST(:agent_findings AS jsonb)
                )
                RETURNING id
            """),
            row,
        )
        return int(res.scalar_one())


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def ensure_schema() -> str:
    """Ensure the active backend schema exists. Returns backend name."""
    backend = _active_backend()
    if backend == "postgres":
        _ensure_postgres()
    else:
        _ensure_sqlite()
    return backend


def save_run(
    run_id: str,
    case_id: str,
    result: dict[str, Any],
    *,
    root_cause_gt: Optional[str] = None,
    fault_type_gt: Optional[str] = None,
    latency_sec: float = 0.0,
    agent_findings: Optional[dict] = None,
    merged_evidence: Optional[dict] = None,
) -> tuple[int, str]:
    """Insert a run row. Returns (row_id, backend_name)."""
    row = _row_dict(
        run_id, case_id, result,
        root_cause_gt=root_cause_gt,
        fault_type_gt=fault_type_gt,
        latency_sec=latency_sec,
        agent_findings=agent_findings,
        merged_evidence=merged_evidence,
    )
    backend = ensure_schema()
    if backend == "postgres":
        return _save_postgres(row), backend
    return _save_sqlite(row), backend


def list_runs(limit: int = 25) -> list[dict[str, Any]]:
    if _active_backend() == "postgres":
        engine = _postgres_engine()
        with engine.connect() as conn:
            rows = conn.execute(
                text("""
                    SELECT run_id, case_id, root_cause_gt, predicted_top1,
                           suspected_fault, hit_at_1, hit_at_3, hit_at_5,
                           latency_sec, created_at
                    FROM runs ORDER BY created_at DESC LIMIT :lim
                """),
                {"lim": limit},
            ).mappings().all()
        return [dict(r) for r in rows]
    return _list_sqlite(limit)


def get_run(run_id: str) -> Optional[dict[str, Any]]:
    if _active_backend() == "postgres":
        engine = _postgres_engine()
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT * FROM runs WHERE run_id = :rid"),
                {"rid": run_id},
            ).mappings().first()
        return dict(row) if row else None
    return _get_sqlite(run_id)
