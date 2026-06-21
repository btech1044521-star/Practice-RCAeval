"""Harness eval suite — run all production faults, score Hit@1."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from rca.config import REPO_ROOT
from rca.harness.orchestrator import run_agent_investigation
from rca.production_faults import PRODUCTION_FAULTS

EVAL_PATH = REPO_ROOT / "artifacts" / "eval_scoreboard.json"


def _component_match(predicted: str | None, fault_id: str) -> bool:
    from rca.production_faults import get_fault
    fdef = get_fault(fault_id)
    if not fdef or not predicted:
        return False
    pred = predicted.lower()
    return (
        fdef.component.lower() in pred
        or fdef.owner_service.lower() in pred
        or (fdef.label and fdef.label.lower() in pred)
    )


def run_eval_suite(
    fault_ids: list[str] | None = None,
    *,
    max_faults: int = 5,
    quick: bool = True,
) -> dict[str, Any]:
    """Run investigations across faults and build scoreboard."""
    faults = fault_ids or list(PRODUCTION_FAULTS.keys())
    if quick:
        faults = faults[:max_faults]

    results: list[dict] = []
    hits = 0
    t0 = time.time()

    for fault_id in faults:
        fdef = PRODUCTION_FAULTS[fault_id]
        try:
            inv = run_agent_investigation(
                inject_fault=fault_id,
                max_steps=10 if quick else 16,
                max_retries=2,
            )
            predicted = inv.get("root_component") or (inv.get("root_cause") or {}).get("component")
            hit = _component_match(predicted, fault_id)
            if hit:
                hits += 1
            results.append({
                "fault_id": fault_id,
                "label": fdef.label,
                "icon": fdef.icon,
                "category": fdef.category,
                "predicted": predicted,
                "expected_component": fdef.component,
                "hit": hit,
                "run_id": inv.get("run_id"),
                "latency_sec": inv.get("latency_sec"),
            })
        except Exception as exc:
            results.append({
                "fault_id": fault_id,
                "label": fdef.label,
                "hit": False,
                "error": str(exc),
            })

    scoreboard = {
        "ts": time.time(),
        "total": len(results),
        "hits": hits,
        "hit_rate": round(hits / len(results), 3) if results else 0,
        "latency_sec": round(time.time() - t0, 1),
        "results": results,
    }
    EVAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    EVAL_PATH.write_text(json.dumps(scoreboard, indent=2))
    return scoreboard


def load_scoreboard() -> dict[str, Any]:
    if not EVAL_PATH.exists():
        return {"total": 0, "hits": 0, "hit_rate": 0, "results": []}
    return json.loads(EVAL_PATH.read_text())
