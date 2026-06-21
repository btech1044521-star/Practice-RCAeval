"""Trace Agent.

Compares per-service p95 latency and error rate from spans in the anomaly window
against the baseline. Latency-dominant spikes suggest cpu/mem/delay faults; error-rate
spikes suggest loss/socket faults.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from typing import Any

from rca.agents.base import BaseAgent


class TraceAgent(BaseAgent):
    modality = "traces"
    name = "trace"

    def score(self, baseline: list[dict], anomaly: list[dict]) -> dict[str, Any]:
        services: set[str] = set()
        for w in baseline + anomaly:
            services.update((w.get("by_service") or {}).keys())

        def collect(windows, svc, key):
            out = []
            for w in windows:
                rec = (w.get("by_service") or {}).get(svc)
                if rec and rec.get(key) is not None:
                    out.append(float(rec[key]))
            return out

        svc_score: dict[str, float] = {}
        svc_detail: dict[str, str] = {}
        latency_votes = 0
        error_votes = 0

        for svc in services:
            b_lat = collect(baseline, svc, "p95_ms")
            a_lat = collect(anomaly, svc, "p95_ms")
            b_err = collect(baseline, svc, "error_rate")
            a_err = collect(anomaly, svc, "error_rate")

            lat_score = 0.0
            if b_lat and a_lat:
                bm = statistics.fmean(b_lat)
                am = statistics.fmean(a_lat)
                bsd = statistics.pstdev(b_lat) if len(b_lat) > 1 else 0.0
                denom = bsd if bsd > 1e-6 else max(bm * 0.1, 1e-6)
                lat_score = max(0.0, (am - bm) / denom)

            err_score = 0.0
            if a_err:
                bm = statistics.fmean(b_err) if b_err else 0.0
                am = statistics.fmean(a_err)
                err_score = max(0.0, (am - bm)) * 10.0  # scale rate delta to be comparable

            combined = max(lat_score, err_score)
            if combined > 0:
                svc_score[svc] = combined
                if lat_score >= err_score:
                    svc_detail[svc] = f"p95 latency spike (z={lat_score:.1f})"
                    latency_votes += 1
                else:
                    svc_detail[svc] = f"error-rate spike (+{err_score/10:.2f})"
                    error_votes += 1

        suspected_fault = None
        if svc_score:
            suspected_fault = "delay" if latency_votes >= error_votes else "loss"
        return {"scores": svc_score, "details": svc_detail, "suspected_fault": suspected_fault}


if __name__ == "__main__":
    TraceAgent().run()
