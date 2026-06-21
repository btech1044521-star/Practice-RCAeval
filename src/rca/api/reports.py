"""Curated RCA report builder for the dashboard."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from rca.config import REPO_ROOT
from rca.db import models as db
from rca.store import RunState


def _parse_json(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, (dict, list)):
        return val
    if isinstance(val, str):
        try:
            return json.loads(val)
        except Exception:
            return val
    return val


def _graph_url(path: str | None) -> str | None:
    if not path:
        return None
    fname = Path(path).name
    if (REPO_ROOT / "artifacts" / fname).exists():
        return f"/artifacts/{fname}"
    return None


def build_report(run_id: str) -> Optional[dict[str, Any]]:
    """Assemble a curated report from Postgres/SQLite + Redis."""
    row = None
    try:
        db.ensure_schema()
        row = db.get_run(run_id)
    except Exception:
        pass

    meta = RunState(run_id).get_meta() or {}
    result = meta.get("result") or {}
    merged = meta.get("merged") or _parse_json(row.get("merged_evidence") if row else None) or {}
    agent_findings = _parse_json(row.get("agent_findings") if row else None) or {}

    # Redis may have fresher agent findings if DB row is partial.
    redis_findings = RunState(run_id).all_findings()
    for k, v in redis_findings.items():
        if v:
            agent_findings[k] = v

    if not row and not meta:
        return None

    predicted = (
        row.get("predicted_top1") if row else None
    ) or result.get("top_service")
    ground_truth = (
        row.get("root_cause_gt") if row else None
    ) or meta.get("root_cause_gt")
    fault_gt = (
        row.get("fault_type_gt") if row else None
    ) or meta.get("fault_type_gt")
    suspected = (
        row.get("suspected_fault") if row else None
    ) or result.get("suspected_fault")

    top_k = _parse_json(row.get("predicted_topk") if row else None) or result.get("top_k") or []
    ranked = result.get("ranked") or merged.get("candidates") or []
    explanation = (
        row.get("explanation") if row else None
    ) or result.get("explanation") or ""
    graph_path = row.get("graph_path") if row else None
    graph_url = _graph_url(graph_path or result.get("graph_path"))

    hit1 = row.get("hit_at_1") if row else (predicted == ground_truth if ground_truth else None)
    hit3 = row.get("hit_at_3") if row else (ground_truth in top_k[:3] if ground_truth else None)
    hit5 = row.get("hit_at_5") if row else (ground_truth in top_k[:5] if ground_truth else None)

    top_score = ranked[0].get("hypothesis_score", ranked[0].get("evidence_score", 0)) if ranked else 0

    agents_curated = {}
    agent_meta = {
        "metrics": {"label": "Metrics Agent", "icon": "chart", "color": "#6366f1"},
        "log":     {"label": "Log Agent",     "icon": "list",  "color": "#06b6d4"},
        "trace":   {"label": "Trace Agent",   "icon": "link",  "color": "#a855f7"},
    }
    for name, info in agent_meta.items():
        f = agent_findings.get(name) or {}
        agents_curated[name] = {
            **info,
            "top_service": f.get("top_service"),
            "suspected_fault": f.get("suspected_fault"),
            "ranking": (f.get("ranking") or [])[:5],
            "llm": f.get("llm"),
            "has_data": bool(f.get("ranking")),
        }

    investigation = result.get("investigation") or result.get("kg_investigation") or {}
    if not investigation and merged.get("investigation"):
        investigation = merged["investigation"]
    elif not investigation and merged.get("steps"):
        investigation = {"steps": merged["steps"]}
    if not investigation and merged:
        from rca.investigation import build_investigation
        investigation = build_investigation(
            merged, ranked,
            case_id=(row.get("case_id") if row else None) or meta.get("case_id"),
            ground_truth=ground_truth,
            fault_gt=fault_gt,
        )

    return {
        "run_id": run_id,
        "case_id": (row.get("case_id") if row else None) or meta.get("case_id"),
        "mode": meta.get("mode", "replay"),
        "created_at": str(row.get("created_at")) if row and row.get("created_at") else None,
        "scenario_title": investigation.get("scenario_title"),
        "summary": {
            "verdict": predicted,
            "suspected_fault": suspected,
            "ground_truth": ground_truth,
            "fault_injected": fault_gt,
            "confidence": round(float(top_score), 3) if top_score else None,
            "latency_sec": row.get("latency_sec") if row else meta.get("latency_sec"),
            "hit_at_1": bool(hit1) if hit1 is not None else None,
            "hit_at_3": bool(hit3) if hit3 is not None else None,
            "hit_at_5": bool(hit5) if hit5 is not None else None,
            "root_component": result.get("root_component") or investigation.get("root_component"),
        },
        "explanation": explanation,
        "investigation": investigation,
        "kg_steps": (investigation.get("steps") if investigation else None) or [],
        "kg_root": investigation.get("root_cause") if investigation else None,
        "fixes": investigation.get("fixes") or merged.get("fixes") or [],
        "hypotheses": investigation.get("hypotheses") or merged.get("hypotheses") or [],
        "graph_url": graph_url,
        "top_k": top_k,
        "ranked": ranked[:8],
        "agents": agents_curated,
        "merged": {
            "candidates": merged.get("candidates", [])[:8],
            "fault_votes": merged.get("fault_votes", {}),
            "consensus_fault": merged.get("consensus_fault"),
            "agents_reported": merged.get("agents_reported", []),
        },
    }


def list_report_summaries(limit: int = 30) -> list[dict]:
    rows = []
    try:
        db.ensure_schema()
        rows = db.list_runs(limit)
    except Exception:
        pass
    out = []
    for r in rows:
        report = build_report(r["run_id"])
        if report:
            out.append({
                "run_id": report["run_id"],
                "case_id": report["case_id"],
                "verdict": report["summary"]["verdict"],
                "ground_truth": report["summary"]["ground_truth"],
                "suspected_fault": report["summary"]["suspected_fault"],
                "hit_at_1": report["summary"]["hit_at_1"],
                "confidence": report["summary"]["confidence"],
                "latency_sec": report["summary"]["latency_sec"],
                "created_at": report["created_at"],
                "mode": report["mode"],
            })
    return out
