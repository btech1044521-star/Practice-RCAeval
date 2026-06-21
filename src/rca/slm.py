"""Small Language Model planner for KG investigation (Docker-local Ollama).

Uses a small model (default qwen2.5:1.5b) for next-node routing.
Falls back to deterministic rules when SLM is unavailable.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from rca.config import settings


def slm_available() -> bool:
    if not settings.slm_enabled:
        return False
    try:
        import ollama
        ollama.Client(host=settings.ollama_host).list()
        return True
    except Exception:
        return False


def _client():
    import ollama
    return ollama.Client(host=settings.ollama_host)


def pick_next_node(
    frontier: list[dict[str, Any]],
    executed: list[dict[str, Any]],
    symptom: str = "checkout failure",
) -> dict[str, Any]:
    """Return plan: node_id, source (slm|rules), reason, frontier snapshot."""
    if not frontier:
        return {"node_id": None, "source": "none", "reason": "Empty frontier", "frontier": []}

    frontier_ids = [f["id"] for f in frontier[:12]]

    if slm_available():
        result = _slm_pick(frontier, executed, symptom)
        if result and result.get("node_id"):
            result["frontier"] = frontier_ids
            return result

    node_id = _rules_pick(frontier, executed)
    reason = _rules_reason(node_id, frontier, executed)
    return {
        "node_id": node_id,
        "source": "rules",
        "reason": reason,
        "frontier": frontier_ids,
    }


def _slm_pick(frontier: list[dict], executed: list[dict], symptom: str) -> Optional[dict[str, Any]]:
    prompt = json.dumps({
        "symptom": symptom,
        "task": "Pick the single best next investigation node. Prefer infrastructure "
                "(postgres, rabbitmq, redis, secrets, aws, dns, tls, s3, ratelimit, "
                "circuit, config, network, memory, cpu, disk) when service health is ambiguous. "
                "Return JSON: {\"node_id\": \"...\", \"reason\": \"...\"}",
        "frontier": frontier[:12],
        "executed_summary": [
            {"node": e.get("node_id"), "status": e.get("status"), "component": e.get("component")}
            for e in executed[-8:]
        ],
    }, indent=2)
    try:
        resp = _client().chat(
            model=settings.slm_model,
            messages=[
                {"role": "system", "content": "You are an SRE investigation router. Output JSON only."},
                {"role": "user", "content": prompt},
            ],
            format="json",
            options={"temperature": 0.05, "num_predict": 120},
        )
        content = resp.get("message", {}).get("content", "")
        data = json.loads(content) if content.strip().startswith("{") else None
        if not data:
            from rca.llm import _extract_json
            data = _extract_json(content)
        if data and data.get("node_id"):
            nid = data["node_id"]
            if any(f["id"] == nid for f in frontier):
                return {
                    "node_id": nid,
                    "source": "slm",
                    "reason": data.get("reason") or f"SLM routed to {nid}",
                }
    except Exception as exc:
        print(f"[slm] planner fallback ({exc})")
    return None


def _rules_pick(frontier: list[dict], executed: list[dict]) -> Optional[str]:
    """Deterministic: infra first, then failed service neighbors."""
    priority = [
        "postgres", "rabbitmq", "redis", "secrets", "aws", "dns", "tls",
        "s3", "ratelimit", "circuit", "config", "network", "memory", "cpu", "disk",
        "cartservice", "paymentservice", "checkoutservice", "frontend",
    ]
    for comp in priority:
        for f in frontier:
            if f.get("component") == comp and f.get("type") == "infrastructure":
                return f["id"]
    for comp in priority:
        for f in frontier:
            if f.get("component") == comp:
                return f["id"]
    return frontier[0]["id"] if frontier else None


def _rules_reason(node_id: Optional[str], frontier: list[dict], executed: list[dict]) -> str:
    if not node_id:
        return "No candidates"
    cand = next((f for f in frontier if f["id"] == node_id), {})
    failed = [e.get("component") for e in executed if e.get("status") == "fail"]
    if cand.get("type") == "infrastructure":
        return f"Rules: probe infra `{cand.get('component')}` — upstream of failed path ({', '.join(failed[:2]) or 'symptom'})"
    return f"Rules: expand service `{cand.get('label', node_id)}` on checkout path"


def plan_hypothesis_branch(
    *,
    current_hypothesis: dict[str, Any],
    neighbor_candidates: list[dict[str, Any]],
    closed_hypotheses: list[dict[str, Any]],
    symptom: str = "checkout failure",
    max_spawn: int = 4,
    preferred_kg_node: str | None = None,
) -> dict[str, Any]:
    """
    Enterprise think step: spawn multiple parallel hypothesis nodes to probe.
    Returns {reasoning, spawn: [{kg_node_id, hypothesis, reason, priority}], source}
    """
    if not neighbor_candidates:
        return {"reasoning": "No unexplored neighbors", "spawn": [], "source": "engine"}

    if slm_available():
        result = _slm_branch(
            current_hypothesis, neighbor_candidates, closed_hypotheses, symptom, max_spawn,
            preferred_kg_node,
        )
        if result:
            result["source"] = "slm"
            return result

    return _rules_branch(
        current_hypothesis, neighbor_candidates, closed_hypotheses, max_spawn, preferred_kg_node,
    )


def _slm_branch(
    current: dict,
    candidates: list[dict],
    closed: list[dict],
    symptom: str,
    max_spawn: int,
    preferred_kg_node: str | None = None,
) -> Optional[dict[str, Any]]:
    prompt = json.dumps({
        "symptom": symptom,
        "preferred_kg_node": preferred_kg_node,
        "task": (
            "You are an SRE investigation planner. At the current hypothesis node, "
            "spawn up to N parallel child hypotheses from the neighbor candidates. "
            "Prefer infra nodes when services are ambiguous. Assign priority 0.0-1.0. "
            'Return JSON: {"reasoning": "...", "spawn": [{"kg_node_id": "...", '
            '"hypothesis": "...", "reason": "...", "priority": 0.8}]}'
        ),
        "current": {
            "kg_node_id": current.get("kg_node_id"),
            "label": current.get("label"),
            "component": current.get("component"),
        },
        "neighbors": candidates[:10],
        "closed": closed[-10:],
        "max_spawn": max_spawn,
    }, indent=2)
    try:
        resp = _client().chat(
            model=settings.slm_model,
            messages=[
                {"role": "system", "content": "SRE graph planner. Output JSON only."},
                {"role": "user", "content": prompt},
            ],
            format="json",
            options={"temperature": 0.08, "num_predict": 280},
        )
        content = resp.get("message", {}).get("content", "")
        data = json.loads(content) if content.strip().startswith("{") else None
        if not data:
            from rca.llm import _extract_json
            data = _extract_json(content)
        if not data:
            return None
        spawn = []
        valid_ids = {c["id"] for c in candidates}
        for item in (data.get("spawn") or [])[:max_spawn]:
            nid = item.get("kg_node_id") or item.get("id")
            if nid in valid_ids:
                spawn.append({
                    "kg_node_id": nid,
                    "hypothesis": item.get("hypothesis", f"Investigate {nid}"),
                    "reason": item.get("reason", ""),
                    "priority": float(item.get("priority", 0.5)),
                })
        return {
            "reasoning": data.get("reasoning", "SLM branch plan"),
            "spawn": spawn,
        }
    except Exception as exc:
        print(f"[slm] branch fallback ({exc})")
    return None


def _rules_branch(
    current: dict,
    candidates: list[dict],
    closed: list[dict],
    max_spawn: int,
    preferred_kg_node: str | None = None,
) -> dict[str, Any]:
    failed_comps = {c.get("component") for c in closed if c.get("state") == "closed_failed"}
    priority_order = [
        "postgres", "rabbitmq", "redis", "secrets", "aws", "dns", "tls",
        "cartservice", "paymentservice", "checkoutservice", "frontend",
    ]

    def score(c: dict) -> float:
        comp = c.get("component", "")
        s = 0.3
        if c.get("type") == "infrastructure":
            s += 0.35
        if preferred_kg_node and c.get("id") == preferred_kg_node:
            s += 0.45
        if comp in failed_comps or any(comp in p for p in failed_comps if p):
            s += 0.2
        try:
            s += (len(priority_order) - priority_order.index(comp)) / len(priority_order) * 0.3
        except ValueError:
            pass
        return s

    ranked = sorted(candidates, key=score, reverse=True)[:max_spawn]
    spawn = [{
        "kg_node_id": c["id"],
        "hypothesis": f"{c.get('label')} may explain downstream failures",
        "reason": f"Rules: branch to {c.get('component')} ({c.get('type')})",
        "priority": score(c),
    } for c in ranked]
    return {
        "reasoning": f"Rules: spawn {len(spawn)} parallel hypotheses from {current.get('label')}",
        "spawn": spawn,
        "source": "rules",
    }
