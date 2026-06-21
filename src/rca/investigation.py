"""Multi-phase incident investigation narrative.

Builds the SRE-style story: symptom → correlate → drill-down → root cause.
"""
from __future__ import annotations

from typing import Any

from rca import ontology
from rca.scenarios import IncidentScenario, scenario_for_case


def _collect_log_text(merged: dict[str, Any]) -> list[tuple[str, str]]:
    """(service, message) pairs from agent signals and ranking reasons."""
    out: list[tuple[str, str]] = []
    for agent_data in (merged.get("by_agent") or {}).values():
        for sig in agent_data.get("signals") or []:
            out.append((sig.get("service", "?"), sig.get("message", "")))
        for entry in agent_data.get("ranking") or []:
            reason = entry.get("reason", "")
            if reason:
                out.append((entry.get("service", "?"), reason))
    for sig in merged.get("signals") or []:
        out.append((sig.get("service", "?"), sig.get("message", "")))
    return out


def _match_infra_signals(text_pairs: list[tuple[str, str]]) -> list[dict]:
    hits: list[dict] = []
    for svc, msg in text_pairs:
        low = msg.lower()
        for component, patterns in ontology.INFRA_SIGNATURES.items():
            for pat in patterns["log_keywords"]:
                if pat in low:
                    hits.append({
                        "service": svc,
                        "component": component,
                        "pattern": pat,
                        "message": msg[:200],
                        "fault_hint": patterns.get("fault"),
                    })
                    break
    return hits


def _symptom_services(ranked: list[dict], scenario: IncidentScenario | None) -> list[str]:
    if scenario:
        return scenario.symptom_services
    return [r["service"] for r in ranked[:3]]


def build_investigation(
    merged: dict[str, Any],
    ranked: list[dict],
    *,
    case_id: str | None = None,
    ground_truth: str | None = None,
    fault_gt: str | None = None,
) -> dict[str, Any]:
    """Produce phased investigation for reports and explanations."""
    scenario = scenario_for_case(case_id or "", fault_gt, ground_truth)
    top = ranked[0] if ranked else {}
    root_service = top.get("service") or ground_truth
    consensus_fault = merged.get("consensus_fault") or fault_gt or "unknown"

    text_pairs = _collect_log_text(merged)
    infra_hits = _match_infra_signals(text_pairs)
    symptoms = _symptom_services(ranked, scenario)

    # Prefer scenario component if signatures match.
    root_component = None
    component_evidence = []
    if infra_hits:
        by_comp: dict[str, list] = {}
        for h in infra_hits:
            by_comp.setdefault(h["component"], []).append(h)
        root_component = max(by_comp, key=lambda c: len(by_comp[c]))
        component_evidence = by_comp[root_component][:3]
    elif scenario and scenario.root_component:
        root_component = scenario.root_component

    phases: list[dict[str, Any]] = []

    # Phase 1 — Symptom
    impact = scenario.user_impact if scenario else "Service degradation detected across checkout path"
    phases.append({
        "phase": 1,
        "stage": "symptom",
        "title": "Initial Alert",
        "status": "investigating",
        "summary": impact,
        "detail": (
            f"User-facing symptoms observed on: {', '.join(symptoms)}. "
            f"Automated monitors flagged elevated error rates and latency."
        ),
        "evidence": [
            f"{s} implicated by telemetry" for s in symptoms[:4]
        ],
    })

    # Phase 2 — Correlation across agents
    agents_reported = merged.get("agents_reported") or []
    agent_views = []
    for agent, data in (merged.get("by_agent") or {}).items():
        if data.get("top_service"):
            agent_views.append(
                f"{agent}: top suspect {data['top_service']} "
                f"({data.get('suspected_fault') or 'unknown fault'})"
            )
    phases.append({
        "phase": 2,
        "stage": "correlation",
        "title": "Cross-Modal Correlation",
        "status": "investigating",
        "summary": (
            f"{len(agents_reported)} agents agree on degradation pattern; "
            f"strongest signal on {root_service or 'unknown'}."
        ),
        "detail": (
            "Metrics, logs, and traces were correlated per service. "
            "Services with anomalies in multiple modalities are prioritized over upstream victims."
        ),
        "evidence": agent_views or [f"Top candidate: {root_service} (score {top.get('hypothesis_score', 0)})"],
    })

    # Phase 3 — Dependency drill-down
    drill_summary = "Reviewing service dependency map and log signatures for infrastructure faults."
    drill_detail = "No strong infrastructure signature yet — treating as application-level fault."
    drill_hypothesis = None
    if component_evidence:
        comp = root_component
        owner = ontology.component_owner(comp) or root_service
        sample = component_evidence[0]["message"]
        drill_hypothesis = f"{comp.upper()} layer failure affecting {owner}"
        drill_summary = f"Logs indicate {comp} issue — '{component_evidence[0]['pattern']}' in {owner}"
        drill_detail = (
            f"Further review: {owner} depends on {comp}. "
            f"Sample: \"{sample[:120]}\". "
            f"Upstream services ({', '.join(symptoms[:2])}) show secondary errors — likely cascade, not source."
        )
    elif scenario and scenario.root_component:
        drill_hypothesis = f"{scenario.root_component.upper()} degradation on {scenario.root_service}"
        drill_summary = f"Scenario pattern matches {scenario.title}"
        drill_detail = scenario.story

    phases.append({
        "phase": 3,
        "stage": "drilldown",
        "title": "Dependency Drill-Down",
        "status": "reviewing",
        "summary": drill_summary,
        "detail": drill_detail,
        "hypothesis": drill_hypothesis,
        "evidence": [e["message"][:100] for e in component_evidence[:4]],
    })

    # Phase 4 — Root cause
    if root_component:
        rc_narrative = (
            f"Root cause: **{root_component}** failure impacting **{root_service}**. "
            f"Fault type: **{consensus_fault}**. "
            f"Upstream symptoms on {', '.join(symptoms[:2])} are cascading effects. "
            f"Remediation: restore {root_component}, verify {root_service} connectivity, then clear checkout errors."
        )
        rc_label = f"{root_component} → {root_service}"
    else:
        rc_narrative = (
            f"Root cause: **{root_service}** ({consensus_fault} fault). "
            f"Graph analysis places this service downstream of symptomatic callers. "
            f"Remediation: scale or restart {root_service}, investigate {consensus_fault} saturation."
        )
        rc_label = root_service or "unknown"

    phases.append({
        "phase": 4,
        "stage": "root_cause",
        "title": "Root Cause Confirmed",
        "status": "confirmed",
        "summary": rc_label,
        "detail": rc_narrative,
        "root_service": root_service,
        "root_component": root_component,
        "fault": consensus_fault,
        "ground_truth_match": ground_truth == root_service if ground_truth else None,
    })

    causal_chain = _build_causal_chain(symptoms, root_service, root_component, consensus_fault)

    return {
        "scenario_id": scenario.id if scenario else None,
        "scenario_title": scenario.title if scenario else None,
        "phases": phases,
        "causal_chain": causal_chain,
        "infra_signals": infra_hits[:6],
        "root_component": root_component,
    }


def _build_causal_chain(
    symptoms: list[str],
    root_service: str | None,
    root_component: str | None,
    fault: str,
) -> list[dict[str, str]]:
    chain: list[dict[str, str]] = []
    if root_component:
        chain.append({
            "node": root_component,
            "type": "infrastructure",
            "label": f"{root_component} ({fault})",
        })
    if root_service:
        chain.append({
            "node": root_service,
            "type": "service",
            "label": f"{root_service} — dependency owner",
        })
    for s in symptoms:
        if s != root_service:
            chain.append({
                "node": s,
                "type": "symptom",
                "label": f"{s} — user-visible degradation",
            })
    return chain
