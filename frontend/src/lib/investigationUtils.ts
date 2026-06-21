import type { Investigation, InvestigationStep, KGGraph, KGNode, IncidentReport } from './api';

export type HypothesisGroup = {
  id: string;
  label: string;
  nodeId?: string;
  component?: string;
  state?: string;
  passed?: boolean | null;
  steps: InvestigationStep[];
  /** Ruled-out branches start collapsed */
  collapsedDefault: boolean;
};

export function nodeKey(step: InvestigationStep): string {
  return step.hypothesis_id || step.node_id || `step-${step.step}`;
}

export function groupStepsByHypothesis(steps: InvestigationStep[]): HypothesisGroup[] {
  const map = new Map<string, HypothesisGroup>();

  for (const s of steps) {
    if (s.action === 'backtrack') continue;
    const id = nodeKey(s);
    const g = map.get(id) || {
      id,
      label: s.label || s.node_id || id,
      nodeId: s.node_id,
      component: s.component,
      steps: [],
      collapsedDefault: false,
    };
    g.steps.push(s);
    if (s.label) g.label = s.label;
    if (s.node_id) g.nodeId = s.node_id;
    if (s.component) g.component = s.component;
    if (s.state) g.state = s.state;
    if (s.passed !== undefined && s.passed !== null) g.passed = s.passed;
    if (s.action === 'probe' && s.passed !== undefined) g.passed = s.passed;
    if (s.action === 'close' && s.state) g.state = s.state;
    map.set(id, g);
  }

  return Array.from(map.values()).map((g) => ({
    ...g,
    collapsedDefault:
      g.state === 'closed_healthy' ||
      g.state === 'closed_expand' ||
      (g.passed === true && g.state !== 'closed_failed'),
  }));
}

export function isRootCauseProven(investigation: Investigation | null, investigating: boolean): boolean {
  const root = investigation?.root_cause;
  const steps = investigation?.steps || [];
  if (!root) return false;

  const failed = steps.some(
    (s) =>
      s.state === 'closed_failed' ||
      (s.action === 'probe' && s.passed === false) ||
      (s.action === 'close' && s.state === 'closed_failed'),
  );

  if (failed) return true;
  if (!investigating && Boolean(root.fault_evidence?.trim())) return true;
  return false;
}

export function openHypothesisCount(
  investigation: Investigation | null,
  kgGraph: KGGraph | null,
): number {
  const statsOpen = kgGraph?.stats?.open;
  if (typeof statsOpen === 'number') return statsOpen;
  return (investigation?.steps || []).filter((s) => s.state === 'open').length;
}

export function isInvestigationConcluded(
  investigation: Investigation | null,
  kgGraph: KGGraph | null,
  report: IncidentReport | null,
): boolean {
  if (!investigation) return false;
  if (!isRootCauseProven(investigation, false)) return false;
  if (openHypothesisCount(investigation, kgGraph) > 0) return false;
  const hasReport = Boolean(report?.run_id || report?.explanation || report?.kg_root);
  const statusComplete =
    investigation.status === 'complete' ||
    Boolean(investigation.explanation && investigation.root_cause);
  return hasReport || statusComplete;
}

export type InvestigationStage =
  | 'idle'
  | 'starting'
  | 'thinking'
  | 'spawning'
  | 'probing'
  | 'closing'
  | 'orphan_closing'
  | 'reporting'
  | 'done'
  | 'inconclusive';
export type StatusSnapshot = {
  phase: InvestigationStage;
  label: string;
  detail: string;
  openCount: number;
  nodeCount: number;
  currentNode?: string;
};

export function buildStatusSnapshot(
  investigation: Investigation | null,
  kgGraph: KGGraph | null,
  investigating: boolean,
  phase: string,
  report?: IncidentReport | null,
): StatusSnapshot {
  const steps = investigation?.steps || [];
  const stats = kgGraph?.stats;
  const openCount = stats?.open ?? steps.filter((s) => s.state === 'open').length;
  const nodeCount = stats?.total ?? kgGraph?.nodes?.length ?? new Set(steps.map(nodeKey)).size;
  const last = steps[steps.length - 1];
  const currentNode = last?.label || last?.node_id;

  if (!investigating && phase === 'complete' && investigation?.root_cause) {
    return {
      phase: 'done',
      label: 'Root cause identified',
      detail: investigation.root_cause.label || investigation.root_cause.component || '',
      openCount: 0,
      nodeCount,
      currentNode: investigation.root_cause.label,
    };
  }

  if (!investigating && phase === 'error') {
    return {
      phase: 'inconclusive',
      label: 'Inconclusive',
      detail: 'No proven root cause — review ops log',
      openCount,
      nodeCount,
    };
  }

  if (investigating && !steps.length) {
    return {
      phase: 'starting',
      label: 'Starting investigation',
      detail: 'Creating run in Neo4j…',
      openCount: 0,
      nodeCount: 0,
    };
  }

  if (!investigating) {
    return {
      phase: 'idle',
      label: 'Ready',
      detail: 'Start a scenario or enter a symptom',
      openCount: 0,
      nodeCount: 0,
    };
  }

  if (investigating && isRootCauseProven(investigation, true) && openCount > 0) {
    return {
      phase: 'orphan_closing',
      label: 'Closing orphan branches',
      detail: `${openCount} open hypotheses · root confirmed`,
      openCount,
      nodeCount,
      currentNode,
    };
  }

  if (investigating && isRootCauseProven(investigation, true) && openCount === 0 && !report) {
    return {
      phase: 'reporting',
      label: 'Generating report',
      detail: 'Root confirmed — assembling postmortem',
      openCount: 0,
      nodeCount,
      currentNode: investigation?.root_cause?.label,
    };
  }

  const action = last?.action;
  let snapPhase: StatusSnapshot['phase'] = 'probing';
  let label = 'Investigating';
  if (action === 'think' || action === 'plan') {
    snapPhase = 'thinking';
    label = 'Planning next branches';
  } else if (action === 'spawn') {
    snapPhase = 'spawning';
    label = 'Spawned hypothesis';
  } else if (action === 'close') {
    snapPhase = 'closing';
    label = 'Closed hypothesis';
  } else if (action === 'orphan_close') {
    snapPhase = 'orphan_closing';
    label = 'Closing orphan hypotheses';
  } else if (action === 'probe') {
    snapPhase = 'probing';
    label = 'Health check';
  }

  return {
    phase: snapPhase,
    label,
    detail: currentNode ? `${currentNode}${openCount ? ` · ${openCount} open` : ''}` : `${nodeCount} nodes`,
    openCount,
    nodeCount,
    currentNode,
  };
}

/** Merge graph node + steps into detail view model */
export function nodeDetail(
  nodeId: string,
  graph: KGGraph | null,
  steps: InvestigationStep[],
): {
  node: KGNode | null;
  group: HypothesisGroup | null;
  probeCommand?: string;
  output?: string;
} {
  const nodes = graph?.nodes?.length ? graph.nodes : graph?.hypotheses || [];
  const node = nodes.find((n) => n.id === nodeId) || null;
  const groups = groupStepsByHypothesis(steps);
  const group = groups.find((g) => g.id === nodeId || g.nodeId === nodeId) || null;

  const probeStep = [...(group?.steps || steps)]
    .reverse()
    .find((s) => s.probe_command || s.action === 'probe');
  const outputStep = [...(group?.steps || steps)]
    .reverse()
    .find((s) => s.output && s.action !== 'think');

  return {
    node,
    group,
    probeCommand: probeStep?.probe_command || node?.probe_command,
    output: outputStep?.output || probeStep?.output,
  };
}
