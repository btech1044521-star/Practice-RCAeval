"""Log Agent.

Tracks the per-service ERROR/WARN rate and compares the anomaly window against the
baseline. A surge in error/warn volume implicates a service; log message keywords
are matched against fault signatures to guess the fault type.
"""
from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from typing import Any

from rca import ontology
from rca.agents.base import BaseAgent

_BAD_LEVELS = {"ERROR", "WARN", "WARNING", "FATAL", "CRITICAL"}


def _bad_count(by_service: dict[str, dict[str, int]], svc: str) -> int:
    levels = by_service.get(svc, {})
    return sum(n for lvl, n in levels.items() if str(lvl).upper() in _BAD_LEVELS)


class LogAgent(BaseAgent):
    modality = "logs"
    name = "log"

    def score(self, baseline: list[dict], anomaly: list[dict]) -> dict[str, Any]:
        services: set[str] = set()
        for w in baseline + anomaly:
            services.update((w.get("by_service") or {}).keys())

        base_rates: dict[str, list[float]] = defaultdict(list)
        anom_rates: dict[str, list[float]] = defaultdict(list)
        for w in baseline:
            bs = w.get("by_service") or {}
            for svc in services:
                base_rates[svc].append(float(_bad_count(bs, svc)))
        for w in anomaly:
            bs = w.get("by_service") or {}
            for svc in services:
                anom_rates[svc].append(float(_bad_count(bs, svc)))

        # Collect fault keywords and infra signals from anomaly-window samples.
        kw_counter: Counter[str] = Counter()
        signals: list[dict] = []
        for w in anomaly:
            for raw in (w.get("samples") or []):
                msg = str(raw)
                svc_hint = None
                body = msg
                if ": " in msg and not msg.startswith("http"):
                    parts = msg.split(": ", 1)
                    if parts[0] in services:
                        svc_hint, body = parts[0], parts[1]
                fault = ontology.fault_for_log(body)
                if fault:
                    kw_counter[fault] += 1
                for component, sig in ontology.INFRA_SIGNATURES.items():
                    if any(kw in body.lower() for kw in sig["log_keywords"]):
                        owner = ontology.component_owner(component) or svc_hint or "unknown"
                        signals.append({
                            "type": f"{component}_fault",
                            "component": component,
                            "service": owner,
                            "message": body[:220],
                            "fault_hint": sig.get("fault"),
                        })
                        if sig.get("fault"):
                            kw_counter[sig["fault"]] += 1

        svc_score: dict[str, float] = {}
        svc_detail: dict[str, str] = {}
        for svc in services:
            b = statistics.fmean(base_rates[svc]) if base_rates[svc] else 0.0
            a = statistics.fmean(anom_rates[svc]) if anom_rates[svc] else 0.0
            delta = a - b
            if delta > 0:
                svc_score[svc] = delta
                svc_detail[svc] = f"error/warn rate {b:.1f} -> {a:.1f} per window"

        # Boost dependency owners when infra signals point at them.
        for sig in signals:
            owner = sig.get("service")
            if owner in services:
                svc_score[owner] = svc_score.get(owner, 0.0) + 2.0
                svc_detail[owner] = (
                    f"infra signal: {sig.get('component')} — {sig.get('message', '')[:80]}"
                )

        suspected_fault = kw_counter.most_common(1)[0][0] if kw_counter else None
        return {
            "scores": svc_score,
            "details": svc_detail,
            "suspected_fault": suspected_fault,
            "signals": signals[:8],
        }


if __name__ == "__main__":
    LogAgent().run()
