import type { Investigation, InvestigationStep } from './api';
import { groupStepsByHypothesis } from './investigationUtils';
import type { WorkflowEvent, WorkflowTimeline } from './workflowTimeline';

export type Verdict = 'confirmed' | 'ruled_out' | 'open' | 'inconclusive' | 'info';

export type NodeAnalysis = {
  id: string;
  title: string;
  kind: string;
  /** plain-English summary of what this node represents */
  summary: string;
  hypothesis?: string;
  /** why the planner chose this branch */
  rationale?: string;
  probeCommand?: string;
  output?: string;
  verdict: Verdict;
  verdictLabel: string;
  component?: string;
  nodeId?: string;
  plannerSource?: string;
  elapsedLabel?: string;
  slaRemainingLabel?: string;
  slaPctUsed?: number;
  latencyMs?: number;
  spawnedCount?: number;
};

function verdictFromState(state?: string, passed?: boolean | null): { v: Verdict; label: string } {
  if (state === 'closed_failed' || passed === false) return { v: 'confirmed', label: 'Fault confirmed' };
  if (state === 'closed_healthy' || state === 'closed_expand') return { v: 'ruled_out', label: 'Healthy — ruled out' };
  if (passed === true) return { v: 'ruled_out', label: 'Check passed' };
  if (state === 'open') return { v: 'open', label: 'Open / in progress' };
  if (state === 'closed_inconclusive') return { v: 'inconclusive', label: 'Inconclusive' };
  return { v: 'info', label: 'Step' };
}

function kindSummary(event: WorkflowEvent | undefined, label: string): string {
  switch (event?.kind) {
    case 'incident_arrival':
      return 'Incident alert arrived and the investigation SLA clock started.';
    case 'decision':
      return `The planner evaluated "${label}" and decided which hypotheses to pursue next.`;
    case 'branch_fork':
      return `Parallel hypotheses were spawned from "${label}" to explore multiple causes at once.`;
    case 'hypothesis_open':
      return `A new hypothesis "${label}" was opened and queued for a health check.`;
    case 'health_check':
      return `A read-only health probe was executed against "${label}".`;
    case 'hypothesis_close':
      return `Hypothesis "${label}" was closed after its health check returned.`;
    case 'backtrack':
      return `All branches under "${label}" were ruled out, so the agent backtracked to the parent decision.`;
    case 'orphan_close':
      return 'Remaining open hypotheses were pruned once the root cause was confirmed.';
    case 'resolved':
      return 'Root cause confirmed — incident resolved and report generated.';
    default:
      return `Investigation step on "${label}".`;
  }
}

/** Find the richest matching step (probe/close) for a hypothesis or node id. */
function findStep(steps: InvestigationStep[], id: string): InvestigationStep | undefined {
  const group = groupStepsByHypothesis(steps).find((g) => g.id === id || g.nodeId === id);
  if (!group) {
    return [...steps].reverse().find((s) => s.hypothesis_id === id || s.node_id === id);
  }
  const ordered = [...group.steps].reverse();
  return (
    ordered.find((s) => s.action === 'close') ||
    ordered.find((s) => s.action === 'probe') ||
    ordered.find((s) => s.output || s.probe_command) ||
    ordered[0]
  );
}

/**
 * Build a developer-readable analysis for a clicked node/event id.
 * `id` may be a hypothesis_id, a node_id, or a synthetic event id (core:arrival, snap:*).
 */
export function analyzeNode(
  investigation: Investigation | null,
  workflow: WorkflowTimeline | null,
  id: string | null,
): NodeAnalysis | null {
  if (!id || !investigation) return null;
  const steps = investigation.steps || [];

  const event =
    workflow?.events.find((e) => e.id === id || e.hypothesis_id === id) ||
    workflow?.events.find((e) => e.node_id === id);

  const step = findStep(steps, id);
  const group = groupStepsByHypothesis(steps).find((g) => g.id === id || g.nodeId === id);

  const label = group?.label || event?.label || step?.label || step?.node_id || 'Investigation node';
  const state = group?.state || step?.state;
  const passed = group?.passed ?? step?.passed;
  const { v, label: verdictLabel } = verdictFromState(state, passed);

  const hypothesis =
    group?.steps.find((s) => s.hypothesis)?.hypothesis || step?.hypothesis;

  const planSteps = group?.steps.filter((s) => s.planner_reason) || [];
  const rationale = planSteps[planSteps.length - 1]?.planner_reason || step?.planner_reason || event?.detail;

  const probeStep = [...(group?.steps || [])].reverse().find((s) => s.probe_command);
  const probeCommand = probeStep?.probe_command || step?.probe_command;

  const outputStep = [...(group?.steps || steps)].reverse().find((s) => s.output && s.action !== 'think');
  const output = outputStep?.output || step?.output;

  const spawnedCount =
    group?.steps.reduce((acc, s) => Math.max(acc, s.spawned?.length || 0), 0) ||
    event?.spawned?.length ||
    0;

  return {
    id,
    title: label,
    kind: event?.kind || step?.action || 'node',
    summary: kindSummary(event, label),
    hypothesis,
    rationale,
    probeCommand,
    output,
    verdict: v,
    verdictLabel,
    component: group?.component || step?.component,
    nodeId: group?.nodeId || step?.node_id,
    plannerSource: step?.planner_source || (event as { planner_source?: string } | undefined)?.planner_source,
    elapsedLabel: event?.elapsed_label,
    slaRemainingLabel: event?.sla_remaining_label,
    slaPctUsed: event?.sla_pct_used,
    latencyMs: probeStep?.latency_ms ?? step?.latency_ms,
    spawnedCount,
  };
}
