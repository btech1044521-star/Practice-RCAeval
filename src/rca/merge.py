"""merge_results.

Combines the three agents' findings (read from Redis) into a single evidence object:
a per-service aggregated anomaly score, which agents implicated each service, and a
weighted vote over the suspected fault type. This is the input to hypothesis testing.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from rca.store import AGENTS, RunState

# Modality weights when fusing scores (metrics are the most direct RCA signal).
AGENT_WEIGHTS = {"metrics": 1.0, "log": 0.8, "trace": 0.9}


def merge_findings(findings: dict[str, dict]) -> dict[str, Any]:
    combined: dict[str, float] = defaultdict(float)
    votes: dict[str, list[str]] = defaultdict(list)
    fault_votes: dict[str, float] = defaultdict(float)
    by_agent: dict[str, Any] = {}

    for agent, finding in findings.items():
        if not finding:
            by_agent[agent] = {}
            continue
        weight = AGENT_WEIGHTS.get(agent, 1.0)
        by_agent[agent] = {
            "top_service": finding.get("top_service"),
            "suspected_fault": finding.get("suspected_fault"),
            "ranking": finding.get("ranking", [])[:5],
            "llm": finding.get("llm"),
            "signals": finding.get("signals") or [],
        }
        for entry in finding.get("ranking", []):
            svc = entry["service"]
            combined[svc] += weight * float(entry.get("score", 0.0))
            if entry.get("score", 0.0) > 0:
                votes[svc].append(agent)
        fault = finding.get("suspected_fault")
        if fault:
            fault_votes[fault] += weight
        # The LLM's own pick also nudges the fault vote.
        llm = finding.get("llm") or {}
        if llm.get("fault"):
            fault_votes[str(llm["fault"])] += 0.5 * weight

    candidates = [
        {
            "service": svc,
            "evidence_score": round(score, 4),
            "agents": sorted(votes.get(svc, [])),
            "agent_count": len(votes.get(svc, [])),
        }
        for svc, score in sorted(combined.items(), key=lambda x: -x[1])
    ]

    consensus_fault = max(fault_votes, key=fault_votes.get) if fault_votes else None

    all_signals: list[dict] = []
    for finding in findings.values():
        if finding:
            all_signals.extend(finding.get("signals") or [])

    return {
        "candidates": candidates,
        "by_agent": by_agent,
        "service_votes": {k: v for k, v in votes.items()},
        "fault_votes": dict(fault_votes),
        "consensus_fault": consensus_fault,
        "agents_reported": [a for a in AGENTS if findings.get(a)],
        "signals": all_signals[:12],
    }


def collect_and_merge(run_id: str, timeout: float = 120.0) -> dict[str, Any]:
    """Wait for all agents to finish for ``run_id`` then merge their findings."""
    state = RunState(run_id)
    findings = state.wait_for_findings(AGENTS, timeout=timeout)
    return merge_findings(findings)
