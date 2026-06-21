"""Graphical hypothesis testing.

Takes merged multi-agent evidence and the service ontology to rank root-cause
candidates. Each candidate is scored on:

  - evidence_score   : fused anomaly signal from the three agents
  - agent_count      : how many modalities implicated the service
  - graph_depth      : downstream depth in the call graph (source > victim)
  - upstream_penalty : mild discount if the service has anomalous downstream deps

The top-ranked service becomes the final RCA result. A hypothesis graph image is
rendered for the dashboard.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from rca import llm, ontology
from rca.config import REPO_ROOT
from rca.investigation import build_investigation

# Keep matplotlib cache inside the repo (writable in sandboxes / CI).
os.environ.setdefault("MPLCONFIGDIR", str(REPO_ROOT / ".mplconfig"))

import matplotlib.pyplot as plt
import networkx as nx

ARTIFACTS_DIR = REPO_ROOT / "artifacts"


def _graph_bonus(service: str, candidates: list[dict]) -> float:
    """Reward services that are downstream of other anomalous services."""
    g = ontology.service_graph()
    score_map = {c["service"]: c["evidence_score"] for c in candidates}
    bonus = 0.0
    for callee in ontology.callees(service):
        if score_map.get(callee, 0) > 0.3:
            bonus += 0.15
    # Mild penalty if this service has strong upstream callers with similar scores
    # (it may be a victim rather than the source).
    penalty = 0.0
    for caller in ontology.callers(service):
        if score_map.get(caller, 0) > score_map.get(service, 0) * 0.8:
            penalty += 0.1
    return bonus - penalty


def rank_candidates(merged: dict[str, Any], top_k: int = 5) -> list[dict]:
    """Score and rank root-cause candidates using evidence + ontology."""
    candidates = merged.get("candidates", [])
    consensus_fault = merged.get("consensus_fault")
    if not candidates:
        return []

    max_evidence = max(c["evidence_score"] for c in candidates) or 1.0
    ranked: list[dict] = []

    for c in candidates:
        svc = c["service"]
        norm_evidence = c["evidence_score"] / max_evidence
        agent_bonus = 0.1 * c.get("agent_count", 0)
        depth_bonus = 0.05 * ontology.downstream_depth(svc)
        graph_adj = _graph_bonus(svc, candidates)

        hypothesis_score = (
            0.55 * norm_evidence
            + 0.20 * agent_bonus
            + 0.10 * depth_bonus
            + 0.15 * graph_adj
        )
        ranked.append({
            "service": svc,
            "hypothesis_score": round(max(0.0, hypothesis_score), 4),
            "evidence_score": c["evidence_score"],
            "agents": c.get("agents", []),
            "agent_count": c.get("agent_count", 0),
            "graph_depth": ontology.downstream_depth(svc),
            "suspected_fault": consensus_fault,
        })

    ranked.sort(key=lambda x: x["hypothesis_score"], reverse=True)
    return ranked[:top_k]


def render_hypothesis_graph(
    ranked: list[dict],
    run_id: str,
    highlight_top: int = 3,
) -> Path:
    """Render the service call graph with candidate scores as node colours."""
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    out = ARTIFACTS_DIR / f"{run_id}_hypothesis.png"

    g = ontology.service_graph()
    score_map = {r["service"]: r["hypothesis_score"] for r in ranked}
    top_services = {r["service"] for r in ranked[:highlight_top]}

    fig, ax = plt.subplots(figsize=(12, 8))
    pos = nx.spring_layout(g, seed=42, k=1.5)

    node_colors = []
    node_sizes = []
    for node in g.nodes():
        s = score_map.get(node, 0.0)
        node_colors.append(s)
        node_sizes.append(800 + s * 2000)

    nx.draw_networkx_edges(g, pos, ax=ax, arrows=True, arrowsize=15,
                           edge_color="#888888", alpha=0.6)
    nodes = nx.draw_networkx_nodes(
        g, pos, ax=ax, node_color=node_colors, node_size=node_sizes,
        cmap=plt.cm.Reds, vmin=0, vmax=1, alpha=0.9,
    )
    labels = {n: n.replace("service", "") for n in g.nodes()}
    nx.draw_networkx_labels(g, pos, labels=labels, ax=ax, font_size=7)

    for svc in top_services:
        if svc in pos:
            x, y = pos[svc]
            ax.annotate(
                f"#{ranked.index(next(r for r in ranked if r['service']==svc))+1}",
                (x, y), fontsize=10, fontweight="bold", color="darkred",
                ha="center", va="bottom",
            )

    plt.colorbar(nodes, ax=ax, label="Hypothesis score", shrink=0.7)
    ax.set_title(f"RCA Hypothesis Graph — {run_id}")
    ax.axis("off")
    fig.tight_layout()
    fig.savefig(out, dpi=120, bbox_inches="tight")
    plt.close(fig)
    return out


def build_explanation(
    merged: dict[str, Any],
    ranked: list[dict],
    investigation: dict[str, Any] | None = None,
) -> str:
    """Produce a human-readable RCA explanation (LLM if available, else template)."""
    if not ranked:
        return "No root cause candidates identified."

    top = ranked[0]
    consensus_fault = merged.get("consensus_fault", "unknown")
    agents_str = ", ".join(top.get("agents", [])) or "none"
    inv = investigation or {}
    root_comp = inv.get("root_component")
    phases = inv.get("phases") or []
    drill = next((p for p in phases if p.get("stage") == "drilldown"), {})
    root_phase = next((p for p in phases if p.get("stage") == "root_cause"), {})

    prompt = (
        f"Root cause analysis for a microservice incident.\n"
        f"Top candidate: {top['service']} (score={top['hypothesis_score']:.2f})\n"
        f"Infrastructure component: {root_comp or 'none'}\n"
        f"Suspected fault: {consensus_fault}\n"
        f"Drill-down: {drill.get('summary', '')}\n"
        f"Implicated by agents: {agents_str}\n"
        f"Investigation phases: {json.dumps(phases, indent=2)}\n\n"
        "Write a concise 4-5 sentence RCA for an on-call engineer. "
        "Include: initial symptom, what deeper review found, and confirmed root cause."
    )
    llm_text = llm.summarize(
        "You are an SRE writing a root cause analysis report. Be concise and factual.",
        prompt,
    )
    if llm_text:
        return llm_text

    if root_comp:
        return (
            f"**Symptom:** {phases[0]['summary'] if phases else 'Checkout degradation'}. "
            f"**Investigation:** {drill.get('summary', 'Dependency review')}. "
            f"**Root cause:** **{root_comp}** failure impacting **{top['service']}** "
            f"({consensus_fault}). Upstream errors are cascading effects. "
            f"{root_phase.get('detail', '')}"
        )

    return (
        f"**Symptom:** Checkout path degraded across multiple services. "
        f"**Investigation:** Cross-modal correlation implicated **{top['service']}** "
        f"(score {top['hypothesis_score']:.2f}, fault: **{consensus_fault}**). "
        f"Evidence from: {agents_str}. "
        f"**Root cause:** Application-level {consensus_fault} fault on **{top['service']}** — "
        f"downstream in call graph, not an upstream victim."
    )


def run_hypothesis_testing(
    merged: dict[str, Any],
    run_id: str,
    top_k: int = 5,
    *,
    case_id: str | None = None,
    ground_truth: str | None = None,
    fault_gt: str | None = None,
) -> dict[str, Any]:
    """Full hypothesis-testing step: rank, render graph, explain."""
    ranked = rank_candidates(merged, top_k=top_k)
    graph_path = render_hypothesis_graph(ranked, run_id) if ranked else None
    investigation = build_investigation(
        merged, ranked,
        case_id=case_id,
        ground_truth=ground_truth,
        fault_gt=fault_gt,
    )
    explanation = build_explanation(merged, ranked, investigation)

    return {
        "ranked": ranked,
        "top_service": ranked[0]["service"] if ranked else None,
        "top_k": [r["service"] for r in ranked],
        "suspected_fault": merged.get("consensus_fault"),
        "explanation": explanation,
        "graph_path": str(graph_path) if graph_path else None,
        "investigation": investigation,
        "root_component": investigation.get("root_component"),
    }
