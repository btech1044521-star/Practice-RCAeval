"""Investigation workflow timeline — SLA snapshots, hypothesis phases, backtrack."""
from __future__ import annotations

import time
from typing import Any

DEFAULT_SLA_MINUTES = 30


def _fmt_elapsed(sec: float) -> str:
    if sec < 60:
        return f"{int(sec)}s"
    m, s = divmod(int(sec), 60)
    return f"{m}m {s}s"


def build_workflow(investigation: dict[str, Any]) -> dict[str, Any]:
    """Build workflow-style event timeline from investigation steps + graph."""
    run_id = investigation.get("run_id", "")
    steps: list[dict] = investigation.get("steps") or []
    failure = investigation.get("failure_event") or {}
    graph = investigation.get("investigation_graph") or investigation.get("kg_full") or {}

    t0 = float(failure.get("ts") or investigation.get("started_at") or time.time())
    sla_budget_sec = DEFAULT_SLA_MINUTES * 60
    now_elapsed = float(investigation.get("latency_sec") or 0)
    if steps and not now_elapsed:
        now_elapsed = max(1.0, len(steps) * 2.5)

    events: list[dict[str, Any]] = []
    snapshots: list[dict[str, Any]] = []

    def elapsed_at(idx: int) -> float:
        return min(now_elapsed, (idx + 1) * (now_elapsed / max(len(steps), 1)))

    def sla_meta(elapsed: float) -> dict[str, Any]:
        remaining = max(0, sla_budget_sec - elapsed)
        pct = min(100, round(elapsed / sla_budget_sec * 100))
        return {
            "elapsed_sec": round(elapsed, 1),
            "elapsed_label": _fmt_elapsed(elapsed),
            "sla_budget_sec": sla_budget_sec,
            "sla_remaining_sec": round(remaining, 1),
            "sla_remaining_label": _fmt_elapsed(remaining),
            "sla_pct_used": pct,
            "sla_breached": elapsed > sla_budget_sec,
        }

    # ── Incident arrival ──
    events.append({
        "id": f"{run_id}:evt:arrival",
        "kind": "incident_arrival",
        "phase": "intake",
        "title": "Incident detected",
        "detail": failure.get("message", investigation.get("scenario", "checkout failure"))[:200],
        "service": failure.get("service"),
        "severity": failure.get("severity", "critical"),
        "hypothesis_id": None,
        **sla_meta(0),
    })

    snapshots.append({
        "id": f"{run_id}:snap:0",
        "label": "T+0 SLA snapshot",
        "trigger": "incident_arrival",
        **sla_meta(0),
        "open_hypotheses": 0,
        "stats": {"total": 0, "open": 0, "failed": 0},
    })

    # Track spawn batches for backtrack detection
    spawn_batches: list[dict[str, Any]] = []
    hyp_state: dict[str, str] = {}
    seq = 0

    for i, s in enumerate(steps):
        seq += 1
        elapsed = elapsed_at(i)
        sla = sla_meta(elapsed)
        hyp_id = s.get("hypothesis_id")
        action = s.get("action", "")
        label = s.get("label") or s.get("node_id") or "node"
        state = s.get("state")

        if action == "backtrack":
            events.append({
                "id": f"{run_id}:evt:{seq}",
                "kind": "backtrack",
                "phase": "recovery",
                "title": "Backtrack — wrong branch",
                "detail": s.get("output") or s.get("planner_reason") or f"Reverting from {label}",
                "hypothesis_id": hyp_id,
                "node_id": s.get("node_id"),
                "label": label,
                **sla,
            })
            snapshots.append({
                "id": f"{run_id}:snap:{seq}",
                "label": f"Backtrack snapshot · {_fmt_elapsed(elapsed)}",
                "trigger": "backtrack",
                **sla,
                "open_hypotheses": sum(1 for v in hyp_state.values() if v == "open"),
                "stats": _graph_stats(hyp_state),
            })
            continue

        if action == "orphan_close":
            events.append({
                "id": f"{run_id}:evt:{seq}",
                "kind": "orphan_close",
                "phase": "cleanup",
                "title": f"Close {s.get('orphan_count', 0)} orphan hypotheses",
                "detail": s.get("planner_reason") or "Root confirmed — pruning open branches",
                "hypothesis_id": hyp_id,
                "orphan_ids": s.get("orphan_ids") or [],
                **sla,
            })
            snapshots.append({
                "id": f"{run_id}:snap:{seq}",
                "label": f"Orphan close · {_fmt_elapsed(elapsed)}",
                "trigger": "orphan_close",
                **sla,
                "open_hypotheses": 0,
                "stats": _graph_stats(hyp_state),
            })
            continue

        if action == "think":
            spawned = s.get("spawned") or []
            if spawned:
                spawn_batches.append({
                    "parent_id": hyp_id,
                    "parent_label": label,
                    "child_ids": list(spawned),
                    "resolved": set(),
                    "step_idx": i,
                })
            events.append({
                "id": f"{run_id}:evt:{seq}",
                "kind": "decision",
                "phase": "think",
                "title": f"Planner decision · {label}",
                "detail": s.get("planner_reason") or "Evaluating next branches",
                "hypothesis_id": hyp_id,
                "node_id": s.get("node_id"),
                "label": label,
                "spawned": spawned,
                "planner_source": s.get("planner_source"),
                **sla,
            })
            if spawned:
                events.append({
                    "id": f"{run_id}:evt:{seq}b",
                    "kind": "branch_fork",
                    "phase": "branch",
                    "title": f"Spawn {len(spawned)} parallel hypotheses",
                    "detail": f"From {label}",
                    "hypothesis_id": hyp_id,
                    "spawned": spawned,
                    **sla,
                })
            continue

        if action == "spawn":
            hyp_state[hyp_id or ""] = "open"
            events.append({
                "id": f"{run_id}:evt:{seq}",
                "kind": "hypothesis_open",
                "phase": "working",
                "title": f"Open · {label}",
                "detail": s.get("hypothesis") or s.get("planner_reason") or "",
                "hypothesis_id": hyp_id,
                "node_id": s.get("node_id"),
                "label": label,
                "state": "open",
                **sla,
            })
            continue

        if action == "probe":
            events.append({
                "id": f"{run_id}:evt:{seq}",
                "kind": "health_check",
                "phase": "working",
                "title": f"Health check · {label}",
                "detail": s.get("probe_command") or "",
                "hypothesis_id": hyp_id,
                "node_id": s.get("node_id"),
                "label": label,
                "passed": s.get("passed"),
                "output": (s.get("output") or "")[:300],
                "latency_ms": s.get("latency_ms"),
                **sla,
            })
            continue

        if action == "close":
            close_state = state or "closed_inconclusive"
            hyp_state[hyp_id or ""] = close_state
            kind = "hypothesis_close"
            if close_state == "closed_failed":
                phase = "confirmed"
                title = f"Confirmed fault · {label}"
            elif close_state in ("closed_healthy", "closed_expand"):
                phase = "ruled_out"
                title = f"Ruled out · {label}"
            else:
                phase = "close"
                title = f"Closed · {label}"

            events.append({
                "id": f"{run_id}:evt:{seq}",
                "kind": kind,
                "phase": phase,
                "title": title,
                "detail": s.get("planner_reason") or (s.get("output") or "")[:200],
                "hypothesis_id": hyp_id,
                "node_id": s.get("node_id"),
                "label": label,
                "state": close_state,
                "passed": s.get("passed"),
                **sla,
            })

            # Mark batch resolution
            for batch in spawn_batches:
                if hyp_id in batch["child_ids"]:
                    batch["resolved"].add(hyp_id)

            # SLA snapshot on confirmed fault or every 3 closes
            if close_state == "closed_failed" or seq % 3 == 0:
                snapshots.append({
                    "id": f"{run_id}:snap:{seq}",
                    "label": f"SLA snapshot · {_fmt_elapsed(elapsed)}",
                    "trigger": "confirmed_fault" if close_state == "closed_failed" else "checkpoint",
                    **sla,
                    "open_hypotheses": sum(1 for v in hyp_state.values() if v == "open"),
                    "stats": _graph_stats(hyp_state),
                    "last_closed": label,
                })
            continue

        # Linear orchestrator steps
        if action in ("plan", "expand", "probe"):
            events.append({
                "id": f"{run_id}:evt:{seq}",
                "kind": "health_check" if action == "probe" else "decision",
                "phase": "working",
                "title": f"{action} · {label}",
                "detail": s.get("planner_reason") or s.get("output", "")[:200],
                "hypothesis_id": hyp_id,
                "node_id": s.get("node_id"),
                "label": label,
                **sla,
            })

    # Detect implicit backtracks: all children in batch ruled out, no failure yet
    backtrack_seq = seq
    for batch in spawn_batches:
        if len(batch["resolved"]) >= len(batch["child_ids"]) and batch["child_ids"]:
            all_healthy = all(
                hyp_state.get(cid) in ("closed_healthy", "closed_expand", "open")
                for cid in batch["child_ids"]
            )
            any_failed = any(hyp_state.get(cid) == "closed_failed" for cid in batch["child_ids"])
            if all_healthy and not any_failed and not any(e["kind"] == "backtrack" for e in events):
                backtrack_seq += 1
                el = elapsed_at(batch["step_idx"])
                sla = sla_meta(el)
                events.append({
                    "id": f"{run_id}:evt:bt-{backtrack_seq}",
                    "kind": "backtrack",
                    "phase": "recovery",
                    "title": f"Backtrack from {batch['parent_label']}",
                    "detail": "All spawned branches ruled out — revisiting decision tree",
                    "hypothesis_id": batch["parent_id"],
                    "label": batch["parent_label"],
                    "spawned": batch["child_ids"],
                    **sla,
                })
                snapshots.append({
                    "id": f"{run_id}:snap:bt-{backtrack_seq}",
                    "label": "Backtrack SLA snapshot",
                    "trigger": "branch_exhausted",
                    **sla,
                    "open_hypotheses": sum(1 for v in hyp_state.values() if v == "open"),
                    "stats": _graph_stats(hyp_state),
                })

    # Orphan open nodes at end
    open_hyps = [hid for hid, st in hyp_state.items() if st == "open" and hid]
    if open_hyps and investigation.get("root_cause"):
        backtrack_seq += 1
        el = now_elapsed
        events.append({
            "id": f"{run_id}:evt:orphan",
            "kind": "orphan_close",
            "phase": "cleanup",
            "title": f"Close {len(open_hyps)} orphan hypotheses",
            "detail": "Root confirmed — pruning remaining open branches",
            "orphan_ids": open_hyps,
            **sla_meta(el),
        })

    # Resolution
    root = investigation.get("root_cause")
    if root:
        events.append({
            "id": f"{run_id}:evt:resolved",
            "kind": "resolved",
            "phase": "done",
            "title": f"Incident resolved · {root.get('label') or root.get('component')}",
            "detail": (root.get("fault_evidence") or "")[:200],
            **sla_meta(now_elapsed),
        })

    events.sort(key=lambda e: e.get("elapsed_sec", 0))

    return {
        "run_id": run_id,
        "sla": {
            "budget_minutes": DEFAULT_SLA_MINUTES,
            "budget_sec": sla_budget_sec,
            "elapsed_sec": round(now_elapsed, 1),
            "remaining_sec": max(0, round(sla_budget_sec - now_elapsed, 1)),
            "pct_used": min(100, round(now_elapsed / sla_budget_sec * 100)),
            "breached": now_elapsed > sla_budget_sec,
        },
        "events": events,
        "snapshots": snapshots,
        "graph": {
            "nodes": graph.get("nodes", []),
            "edges": [e for e in graph.get("edges", []) if e.get("relation") == "spawned"],
        },
    }


def _graph_stats(hyp_state: dict[str, str]) -> dict[str, int]:
    total = len(hyp_state)
    open_n = sum(1 for v in hyp_state.values() if v == "open")
    failed = sum(1 for v in hyp_state.values() if v == "closed_failed")
    ruled = sum(1 for v in hyp_state.values() if v in ("closed_healthy", "closed_expand"))
    return {"total": total, "open": open_n, "failed": failed, "ruled_out": ruled}
