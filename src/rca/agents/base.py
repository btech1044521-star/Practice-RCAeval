"""Base class shared by the three specialist agents.

Lifecycle (driven by Replay Engine envelopes on the agent's queue):
    start  -> reset per-run state, mark "listening"
    data   -> buffer the window, mark "analyzing" with progress
    end    -> split buffered windows into baseline vs anomaly, score each service,
              optionally refine with the LLM, write the finding to Redis, mark "done"

Agents never receive the injection time. The earliest ``baseline_fraction`` of the
windows is treated as the "static training" baseline (FR #1); the rest is the live
anomaly to diagnose.
"""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import Any

from rca import llm
from rca.bus import consume
from rca.store import RunState

BASELINE_FRACTION = 0.4


def normalize_scores(scores: dict[str, float]) -> dict[str, float]:
    """Min-max normalize a {service: score} dict into [0, 1]."""
    if not scores:
        return {}
    vals = list(scores.values())
    lo, hi = min(vals), max(vals)
    if hi - lo < 1e-9:
        return {k: (1.0 if v > 0 else 0.0) for k, v in scores.items()}
    return {k: (v - lo) / (hi - lo) for k, v in scores.items()}


class BaseAgent(ABC):
    #: routing-key modality this agent consumes ("metrics" | "logs" | "traces")
    modality: str = ""
    #: short agent name used in Redis ("metrics" | "log" | "trace")
    name: str = ""

    def __init__(self):
        self.run_id: str | None = None
        self.case_id: str | None = None
        self.windows: list[dict[str, Any]] = []
        self.n_windows_expected: int = 0
        self.state: RunState | None = None

    # ----- per-modality hooks implemented by subclasses ----------------- #
    @abstractmethod
    def score(self, baseline: list[dict], anomaly: list[dict]) -> dict[str, Any]:
        """Return {"scores": {svc: float}, "details": {...}, "suspected_fault": str|None}."""

    def llm_system(self) -> str:
        return (
            f"You are the {self.name} RCA agent for a microservice system. "
            "You analyze one telemetry modality and identify the single most likely "
            "root-cause service. Respond ONLY with JSON."
        )

    def llm_prompt(self, ranking: list[dict], suspected_fault: str | None) -> str:
        top = ranking[:5]
        return (
            f"Modality: {self.modality}. Suspected fault type: {suspected_fault}.\n"
            f"Ranked anomalous services (service, score, reason):\n"
            + "\n".join(f"- {r['service']} {r['score']:.3f} :: {r['reason']}" for r in top)
            + "\n\nReturn JSON: {\"service\": <name>, \"fault\": <type or null>, "
            "\"confidence\": <0..1>, \"reason\": <one sentence>}."
        )

    # ----- lifecycle ---------------------------------------------------- #
    def _reset(self, envelope: dict) -> None:
        self.run_id = envelope["run_id"]
        self.case_id = envelope.get("case_id")
        self.windows = []
        self.n_windows_expected = int(envelope.get("payload", {}).get("n_windows", 0))
        self.state = RunState(self.run_id)
        self.state.set_status(self.name, "listening", "incident started", 0.0)

    def _on_data(self, envelope: dict) -> None:
        if self.state is None or envelope["run_id"] != self.run_id:
            # A data event without a preceding start (e.g. agent joined mid-run).
            self._reset({"run_id": envelope["run_id"], "case_id": envelope.get("case_id"),
                         "payload": {}})
        rec = dict(envelope["payload"])
        rec["sim_time"] = envelope.get("sim_time", 0)
        self.windows.append(rec)
        progress = (len(self.windows) / self.n_windows_expected) if self.n_windows_expected else 0.0
        self.state.set_status(self.name, "analyzing",
                              f"received {len(self.windows)} windows", min(progress, 0.99))

    def _split(self) -> tuple[list[dict], list[dict]]:
        if not self.windows:
            return [], []
        ordered = sorted(self.windows, key=lambda w: w.get("sim_time", 0))
        cut = max(1, int(len(ordered) * BASELINE_FRACTION))
        return ordered[:cut], ordered[cut:]

    def _finalize(self) -> None:
        if self.state is None:
            return
        baseline, anomaly = self._split()
        result = self.score(baseline, anomaly)
        scores = result.get("scores", {})
        norm = normalize_scores(scores)
        details = result.get("details", {})
        ranking = [
            {
                "service": svc,
                "score": round(norm.get(svc, 0.0), 4),
                "raw": round(scores.get(svc, 0.0), 4),
                "reason": details.get(svc, ""),
            }
            for svc in sorted(scores, key=lambda s: scores[s], reverse=True)
        ]
        suspected_fault = result.get("suspected_fault")

        finding: dict[str, Any] = {
            "agent": self.name,
            "modality": self.modality,
            "case_id": self.case_id,
            "ranking": ranking,
            "top_service": ranking[0]["service"] if ranking else None,
            "suspected_fault": suspected_fault,
            "signals": result.get("signals") or [],
            "ts": time.time(),
        }

        # Optional LLM refinement on top of the statistical ranking.
        if ranking:
            opinion = llm.reason_json(self.llm_system(), self.llm_prompt(ranking, suspected_fault))
            if opinion:
                finding["llm"] = opinion

        self.state.set_finding(self.name, finding)
        self.state.set_status(
            self.name, "done",
            f"root cause guess: {finding['top_service']} ({suspected_fault})", 1.0,
            top_service=finding["top_service"], suspected_fault=suspected_fault,
        )
        self._set_listening()

    def handle(self, envelope: dict) -> None:
        etype = envelope.get("event_type")
        try:
            if etype == "start":
                self._reset(envelope)
            elif etype == "data":
                self._on_data(envelope)
            elif etype == "end":
                self._finalize()
        except Exception as exc:  # keep the consumer alive on a single bad message
            if self.state is not None:
                self.state.set_status(self.name, "error", str(exc))
            print(f"[{self.name}] error handling {etype}: {exc}")

    def _set_listening(self) -> None:
        """Persist a heartbeat so the dashboard shows 'listening' between runs."""
        try:
            from rca.store import get_redis
            import json, time
            get_redis().set(
                f"agent:heartbeat:{self.name}",
                json.dumps({"state": "listening", "message": "waiting for incident",
                            "progress": 0.0, "ts": time.time()}),
            )
        except Exception:
            pass

    def run(self) -> None:
        print(f"[{self.name}] consuming '{self.modality}' queue. Waiting for incidents...")
        self._set_listening()
        # stop_on_end=False so the agent keeps serving successive incidents.
        consume(self.modality, self.handle, stop_on_end=False)
