"""Metrics Agent.

Compares each metric column's anomaly-window mean against its baseline mean/std
(a robust z-score). Spikes are attributed to a service (column prefix) and a fault
family (cpu / mem / latency...). The service with the strongest spike wins.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from typing import Any

from rca import ontology
from rca.agents.base import BaseAgent


def column_to_service(col: str) -> str:
    """Map a metric column to its owning service.

    Prefers an exact known-service prefix (e.g. "checkoutservice_cpu" ->
    "checkoutservice"); otherwise falls back to the token before the first "_".
    """
    for svc in ontology.SERVICES:
        if col == svc or col.startswith(svc + "_"):
            return svc
    return col.split("_")[0] if "_" in col else col


class MetricsAgent(BaseAgent):
    modality = "metrics"
    name = "metrics"

    def score(self, baseline: list[dict], anomaly: list[dict]) -> dict[str, Any]:
        base_vals: dict[str, list[float]] = defaultdict(list)
        anom_vals: dict[str, list[float]] = defaultdict(list)
        for w in baseline:
            for col, v in (w.get("metrics") or {}).items():
                base_vals[col].append(float(v))
        for w in anomaly:
            for col, v in (w.get("metrics") or {}).items():
                anom_vals[col].append(float(v))

        svc_score: dict[str, float] = defaultdict(float)
        svc_detail: dict[str, str] = {}
        svc_fault: dict[str, str] = {}

        for col, a_vals in anom_vals.items():
            b_vals = base_vals.get(col, [])
            if not a_vals or not b_vals:
                continue
            b_mean = statistics.fmean(b_vals)
            b_std = statistics.pstdev(b_vals) if len(b_vals) > 1 else 0.0
            a_mean = statistics.fmean(a_vals)
            denom = b_std if b_std > 1e-6 else max(abs(b_mean) * 0.1, 1e-6)
            z = (a_mean - b_mean) / denom
            if z <= 0:
                continue
            svc = column_to_service(col)
            if z > svc_score[svc]:
                svc_score[svc] = z
                pct = (a_mean - b_mean) / (abs(b_mean) + 1e-9) * 100
                svc_detail[svc] = f"{col} +{pct:.0f}% (z={z:.1f})"
                fault = ontology.fault_for_metric(col)
                if fault:
                    svc_fault[svc] = fault

        top = max(svc_score, key=svc_score.get, default=None)
        suspected_fault = svc_fault.get(top) if top else None
        return {"scores": dict(svc_score), "details": svc_detail, "suspected_fault": suspected_fault}


if __name__ == "__main__":
    MetricsAgent().run()
