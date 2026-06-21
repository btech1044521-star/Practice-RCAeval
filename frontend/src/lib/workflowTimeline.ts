import type { Investigation } from './api';

export type WorkflowEventKind =
  | 'incident_arrival'
  | 'decision'
  | 'branch_fork'
  | 'hypothesis_open'
  | 'health_check'
  | 'hypothesis_close'
  | 'backtrack'
  | 'orphan_close'
  | 'resolved';

export type WorkflowEvent = {
  id: string;
  kind: WorkflowEventKind;
  phase: string;
  title: string;
  detail?: string;
  label?: string;
  hypothesis_id?: string | null;
  node_id?: string;
  state?: string;
  passed?: boolean | null;
  spawned?: string[];
  elapsed_sec: number;
  elapsed_label: string;
  sla_remaining_label: string;
  sla_pct_used: number;
  sla_breached?: boolean;
};

export type SlaSnapshot = {
  id: string;
  label: string;
  trigger: string;
  elapsed_label: string;
  sla_remaining_label: string;
  sla_pct_used: number;
  open_hypotheses?: number;
  stats?: { total: number; open: number; failed: number; ruled_out: number };
};

export type WorkflowTimeline = {
  run_id: string;
  sla: {
    budget_minutes: number;
    elapsed_sec: number;
    remaining_sec: number;
    pct_used: number;
    breached: boolean;
  };
  events: WorkflowEvent[];
  snapshots: SlaSnapshot[];
};

const SLA_BUDGET_SEC = 30 * 60;

function fmtElapsed(sec: number): string {
  if (sec < 60) return `${Math.floor(sec)}s`;
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}m ${s}s`;
}

function slaMeta(elapsed: number) {
  const remaining = Math.max(0, SLA_BUDGET_SEC - elapsed);
  return {
    elapsed_sec: elapsed,
    elapsed_label: fmtElapsed(elapsed),
    sla_remaining_label: fmtElapsed(remaining),
    sla_pct_used: Math.min(100, Math.round((elapsed / SLA_BUDGET_SEC) * 100)),
    sla_breached: elapsed > SLA_BUDGET_SEC,
  };
}

function statsFrom(hypState: Record<string, string>) {
  const vals = Object.values(hypState);
  return {
    total: vals.length,
    open: vals.filter((v) => v === 'open').length,
    failed: vals.filter((v) => v === 'closed_failed').length,
    ruled_out: vals.filter((v) => v === 'closed_healthy' || v === 'closed_expand').length,
  };
}

/** Client-side workflow builder (mirrors backend harness/workflow.py) */
export function buildWorkflowTimeline(investigation: Investigation | null): WorkflowTimeline | null {
  if (!investigation?.steps?.length && !investigation?.run_id) return null;

  const run_id = investigation.run_id || 'draft';
  const steps = investigation.steps || [];
  const failure = investigation.failure_event;
  const nowElapsed = investigation.latency_sec ?? Math.max(1, steps.length * 2.5);

  const events: WorkflowEvent[] = [];
  const snapshots: SlaSnapshot[] = [];
  const hypState: Record<string, string> = {};
  const spawnBatches: {
    parent_id?: string;
    parent_label: string;
    child_ids: string[];
    resolved: Set<string>;
    step_idx: number;
  }[] = [];

  events.push({
    id: `${run_id}:arrival`,
    kind: 'incident_arrival',
    phase: 'intake',
    title: 'Incident detected',
    detail: failure?.message?.slice(0, 200) || 'Alert received',
    hypothesis_id: null,
    ...slaMeta(0),
  });

  snapshots.push({
    id: `${run_id}:snap:0`,
    label: 'T+0 SLA snapshot',
    trigger: 'incident_arrival',
    ...slaMeta(0),
    open_hypotheses: 0,
    stats: { total: 0, open: 0, failed: 0, ruled_out: 0 },
  });

  let seq = 0;
  steps.forEach((s, i) => {
    seq += 1;
    const elapsed = Math.min(nowElapsed, ((i + 1) / Math.max(steps.length, 1)) * nowElapsed);
    const sla = slaMeta(elapsed);
    const hypId = s.hypothesis_id;
    const label = s.label || s.node_id || 'node';
    const action = s.action;

    if (action === 'backtrack') {
      events.push({
        id: `${run_id}:${seq}`,
        kind: 'backtrack',
        phase: 'recovery',
        title: 'Backtrack — wrong branch',
        detail: s.output || s.planner_reason,
        hypothesis_id: hypId,
        label,
        ...sla,
      });
      return;
    }

    if (action === 'orphan_close') {
      events.push({
        id: `${run_id}:${seq}`,
        kind: 'orphan_close',
        phase: 'cleanup',
        title: 'Close orphan hypotheses',
        detail: s.planner_reason,
        hypothesis_id: hypId,
        label: label || 'orphan cleanup',
        ...sla,
      });
      snapshots.push({
        id: `${run_id}:snap:orphan:${seq}`,
        label: `SLA · ${fmtElapsed(elapsed)}`,
        trigger: 'orphan_close',
        ...sla,
        open_hypotheses: 0,
        stats: statsFrom(hypState),
      });
      return;
    }

    if (action === 'think') {
      const spawned = s.spawned || [];
      if (spawned.length) {
        spawnBatches.push({
          parent_id: hypId,
          parent_label: label,
          child_ids: spawned,
          resolved: new Set(),
          step_idx: i,
        });
        events.push({
          id: `${run_id}:${seq}fork`,
          kind: 'branch_fork',
          phase: 'branch',
          title: `Spawn ${spawned.length} branches`,
          detail: s.planner_reason,
          hypothesis_id: hypId,
          label,
          spawned,
          ...sla,
        });
      }
      events.push({
        id: `${run_id}:${seq}`,
        kind: 'decision',
        phase: 'think',
        title: `Decision · ${label}`,
        detail: s.planner_reason,
        hypothesis_id: hypId,
        label,
        spawned,
        ...sla,
      });
      return;
    }

    if (action === 'spawn') {
      if (hypId) hypState[hypId] = 'open';
      events.push({
        id: `${run_id}:${seq}`,
        kind: 'hypothesis_open',
        phase: 'working',
        title: `Working · ${label}`,
        detail: s.hypothesis,
        hypothesis_id: hypId,
        label,
        state: 'open',
        ...sla,
      });
      return;
    }

    if (action === 'probe') {
      events.push({
        id: `${run_id}:${seq}`,
        kind: 'health_check',
        phase: 'working',
        title: `Health check · ${label}`,
        detail: s.probe_command,
        hypothesis_id: hypId,
        label,
        passed: s.passed,
        ...sla,
      });
      return;
    }

    if (action === 'close') {
      const st = s.state || 'closed_inconclusive';
      if (hypId) hypState[hypId] = st;
      spawnBatches.forEach((b) => {
        if (hypId && b.child_ids.includes(hypId)) b.resolved.add(hypId);
      });
      const confirmed = st === 'closed_failed';
      events.push({
        id: `${run_id}:${seq}`,
        kind: 'hypothesis_close',
        phase: confirmed ? 'confirmed' : st.includes('healthy') || st === 'closed_expand' ? 'ruled_out' : 'close',
        title: confirmed ? `Confirmed · ${label}` : st.includes('healthy') || st === 'closed_expand' ? `Ruled out · ${label}` : `Closed · ${label}`,
        detail: s.planner_reason || s.output?.slice(0, 200),
        hypothesis_id: hypId,
        label,
        state: st,
        passed: s.passed,
        ...sla,
      });
      if (confirmed || seq % 3 === 0) {
        snapshots.push({
          id: `${run_id}:snap:${seq}`,
          label: `SLA · ${fmtElapsed(elapsed)}`,
          trigger: confirmed ? 'confirmed_fault' : 'checkpoint',
          ...sla,
          open_hypotheses: Object.values(hypState).filter((v) => v === 'open').length,
          stats: statsFrom(hypState),
        });
      }
      return;
    }

    if (action === 'plan' || action === 'expand') {
      events.push({
        id: `${run_id}:${seq}`,
        kind: 'decision',
        phase: 'working',
        title: `${action} · ${label}`,
        detail: s.planner_reason || s.output?.slice(0, 200),
        hypothesis_id: hypId,
        label,
        passed: s.passed,
        ...sla,
      });
    }
  });

  spawnBatches.forEach((batch, bi) => {
    if (batch.child_ids.length && batch.resolved.size >= batch.child_ids.length) {
      const allHealthy = batch.child_ids.every((id) =>
        ['closed_healthy', 'closed_expand', 'open'].includes(hypState[id] || ''),
      );
      const anyFailed = batch.child_ids.some((id) => hypState[id] === 'closed_failed');
      if (allHealthy && !anyFailed && !events.some((e) => e.kind === 'backtrack')) {
        const el = slaMeta((batch.step_idx / Math.max(steps.length, 1)) * nowElapsed);
        events.push({
          id: `${run_id}:bt:${bi}`,
          kind: 'backtrack',
          phase: 'recovery',
          title: `Backtrack · ${batch.parent_label}`,
          detail: 'All branches ruled out — revisiting decision tree',
          hypothesis_id: batch.parent_id,
          label: batch.parent_label,
          spawned: batch.child_ids,
          ...el,
        });
      }
    }
  });

  const openHyps = Object.entries(hypState).filter(([, st]) => st === 'open');
  if (openHyps.length && investigation.root_cause) {
    events.push({
      id: `${run_id}:orphan`,
      kind: 'orphan_close',
      phase: 'cleanup',
      title: `Close ${openHyps.length} orphan hypotheses`,
      detail: 'Root confirmed — pruning open branches',
      ...slaMeta(nowElapsed),
    });
  }

  const root = investigation.root_cause;
  if (root) {
    events.push({
      id: `${run_id}:resolved`,
      kind: 'resolved',
      phase: 'done',
      title: `Resolved · ${root.label || root.component}`,
      detail: root.fault_evidence?.slice(0, 200),
      ...slaMeta(nowElapsed),
    });
  }

  return {
    run_id,
    sla: {
      budget_minutes: 30,
      elapsed_sec: nowElapsed,
      remaining_sec: Math.max(0, SLA_BUDGET_SEC - nowElapsed),
      pct_used: Math.min(100, Math.round((nowElapsed / SLA_BUDGET_SEC) * 100)),
      breached: nowElapsed > SLA_BUDGET_SEC,
    },
    events,
    snapshots,
  };
}

export function eventStyle(kind: WorkflowEventKind): { border: string; bg: string; dot: string } {
  switch (kind) {
    case 'incident_arrival':
      return { border: 'border-amber-500/30', bg: 'bg-amber-500/10', dot: 'bg-amber-400' };
    case 'decision':
      return { border: 'border-fuchsia-500/25', bg: 'bg-fuchsia-500/5', dot: 'bg-fuchsia-400' };
    case 'branch_fork':
      return { border: 'border-indigo-500/30', bg: 'bg-indigo-500/10', dot: 'bg-indigo-400' };
    case 'hypothesis_open':
    case 'health_check':
      return { border: 'border-cyan-500/25', bg: 'bg-cyan-500/5', dot: 'bg-cyan-400' };
    case 'hypothesis_close':
      return { border: 'border-emerald-500/20', bg: 'bg-emerald-500/5', dot: 'bg-emerald-400' };
    case 'backtrack':
      return { border: 'border-violet-500/35', bg: 'bg-violet-500/10', dot: 'bg-violet-400' };
    case 'orphan_close':
      return { border: 'border-slate-500/25', bg: 'bg-slate-500/10', dot: 'bg-slate-400' };
    case 'resolved':
      return { border: 'border-emerald-500/40', bg: 'bg-emerald-500/15', dot: 'bg-emerald-300' };
    default:
      return { border: 'border-white/10', bg: 'bg-white/5', dot: 'bg-white/40' };
  }
}
