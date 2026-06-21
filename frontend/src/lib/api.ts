import { BRAND, BRAND_FULL } from './brand';

export async function api<T = unknown>(path: string, opts: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...opts.headers },
    ...opts,
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json() as Promise<T>;
}

export type WatcherEvent = {
  type: string;
  ts?: number;
  fault_id?: string;
  service?: string;
  message?: string;
  probe_ids?: string[];
  any_fail?: boolean;
  auto?: boolean;
  root_component?: string;
};

export type Telemetry = {
  metrics?: Record<string, number>;
  logs?: { samples?: string[] };
  chaos?: { running: boolean };
  watcher?: { enabled: boolean; events_seen: number; probes_run: number };
  watcher_events?: WatcherEvent[];
  agents?: Record<string, { state: string; message?: string; progress?: number }>;
};

export type NetworkHop = {
  id: string;
  label: string;
  type: 'client' | 'service' | 'datastore';
  state?: 'up' | 'down' | 'unknown';
  probe?: { ok: boolean; latency_ms?: number; error?: string };
};

export type NetworkDiagram = {
  hops: NetworkHop[];
  edges: { from: string; to: string; type: string }[];
  broken_hop?: string | null;
  path_healthy: boolean;
};

export type InvestigationStep = {
  step: number;
  action?: 'plan' | 'probe' | 'expand' | 'backtrack' | 'think' | 'spawn' | 'close' | 'orphan_close';
  hypothesis_id?: string;
  node_id?: string;
  label?: string;
  component?: string;
  node_type?: string;
  hypothesis?: string;
  state?: string;
  probe_id?: string;
  probe_kind?: string;
  probe_command?: string;
  status?: string;
  passed?: boolean | null;
  output?: string;
  latency_ms?: number;
  planner_source?: 'slm' | 'rules' | 'harness' | 'engine' | 'none';
  planner_reason?: string;
  frontier?: string[];
  spawned?: string[];
};

export type KGNode = {
  id: string;
  kg_node_id?: string;
  label?: string;
  type?: string;
  component?: string;
  probe_id?: string;
  probe_command?: string;
  visit_state?: string;
  status?: string;
  state?: string;
  hypothesis?: string;
  planner_reason?: string;
};

export type KGGraph = {
  nodes: KGNode[];
  edges: { from: string; to: string; relation?: string }[];
  hypotheses?: KGNode[];
  stats?: { total?: number; open?: number; closed_failed?: number };
  node_count?: number;
  edge_count?: number;
  source?: string;
  run_id?: string;
};

export type RootCause = {
  node_id?: string;
  component?: string;
  label?: string;
  fault_evidence?: string;
};

export type FixSuggestion = {
  action: string;
  label: string;
  command: string;
  auto_safe?: boolean;
};

export type Investigation = {
  run_id?: string;
  steps?: InvestigationStep[];
  root_cause?: RootCause;
  root_component?: string;
  fixes?: FixSuggestion[];
  explanation?: string;
  network?: NetworkDiagram;
  latency_sec?: number;
  backtrack_count?: number;
  kg_full?: KGGraph;
  kg_state?: { visited?: string[]; frontier?: string[] };
  investigation_graph?: KGGraph;
  failure_event?: {
    ts?: number;
    message?: string;
    service?: string;
    severity?: string;
    fault_hint?: string;
  };
  started_at?: number;
  status?: 'running' | 'complete' | 'error';
};

export type IncidentReport = {
  run_id: string;
  summary: {
    verdict?: string;
    root_component?: string;
    suspected_fault?: string;
    confidence?: number;
    latency_sec?: number;
  };
  explanation?: string;
  investigation?: Investigation;
  kg_steps?: InvestigationStep[];
  kg_root?: RootCause;
  fixes?: FixSuggestion[];
};

export const DEMO_SCENARIOS = [
  {
    id: 'dns_failure',
    label: 'DNS / frontend',
    symptom: 'Health monitor: checkout failing — hostname does not resolve',
    icon: '🔍',
    eta: '~60s',
  },
  {
    id: 'redis_down',
    label: 'Redis / cart',
    symptom: 'Health monitor: cart errors — cache connection refused',
    icon: '🛑',
    eta: '~45s',
  },
  {
    id: 'postgres_down',
    label: 'Postgres / payment',
    symptom: 'Health monitor: payments failing — database unreachable',
    icon: '🗄',
    eta: '~50s',
  },
] as const;

export function extractRunId(text: string): string | null {
  const m = text.match(/run_id\s*:\s*(\S+)/);
  return m ? m[1] : null;
}

export function buildPostmortemMarkdown(report: IncidentReport, symptom: string): string {
  const steps = report.kg_steps || report.investigation?.steps || [];
  const root = report.kg_root || report.investigation?.root_cause;
  const fixes = report.fixes || report.investigation?.fixes || [];
  const backtracks = steps.filter((s) => s.action === 'backtrack').length;
  const slmPlans = steps.filter((s) => s.planner_source === 'slm').length;
  const generatedAt = new Date().toISOString();
  const lines = [
    `# ${BRAND_FULL} — Incident Postmortem`,
    '',
    `> ${BRAND.tagline}`,
    '',
    `**Run ID:** \`${report.run_id}\``,
    `**Generated:** ${generatedAt}`,
    `**Symptom:** ${symptom}`,
    `**Root cause:** ${root?.label || root?.component || report.summary.verdict || 'Unknown'}`,
    `**Component:** ${report.summary.root_component || root?.component || '—'}`,
    `**Time to resolve:** ${report.summary.latency_sec ?? report.investigation?.latency_sec ?? '—'}s`,
    `**Hypotheses explored:** ${steps.filter((s) => s.action === 'spawn' || s.action === 'think').length}` +
      ` · **SLM plans:** ${slmPlans} · **Backtracks:** ${backtracks}`,
    '',
    '## Timeline',
    '',
  ];
  steps.forEach((s) => {
    lines.push(
      `### Step ${s.step} — ${s.label || s.node_id}`,
      s.action ? `- Action: **${s.action}**` : '',
      s.planner_source ? `- Planner: **${s.planner_source}** — ${s.planner_reason || ''}` : '',
      `- Status: **${s.status}**`,
      s.probe_command ? `- Command: \`${s.probe_command}\`` : s.probe_id ? `- Probe: \`${s.probe_id}\`` : '',
      s.hypothesis ? `- Hypothesis: ${s.hypothesis}` : '',
      s.output ? `\n\`\`\`\n${s.output.slice(0, 800)}\n\`\`\`` : '',
      '',
    );
  });
  if (root?.fault_evidence) {
    lines.push('## Evidence', '', '```', root.fault_evidence.slice(0, 1000), '```', '');
  }
  if (fixes.length) {
    lines.push('## Suggested fixes', '');
    fixes.forEach((f) => {
      lines.push(`- **${f.label}**${f.auto_safe ? ' (auto-safe)' : ''}`, `  \`${f.command}\``, '');
    });
  }
  if (report.explanation) {
    lines.push('## Summary', '', report.explanation.replace(/\*\*/g, ''), '');
  }
  lines.push('---', `*Generated by ${BRAND_FULL} — ${BRAND.engine}*`);
  return lines.filter(Boolean).join('\n');
}

// Legacy 3D orbital data
export type ProbeNode = {
  id: string;
  label: string;
  icon: string;
  ring: 'inner' | 'mid' | 'outer' | 'far';
  component?: string;
};

export const PROBE_NODES: ProbeNode[] = [
  { id: 'docker-grep', label: 'Docker Grep', icon: '📋', ring: 'inner' },
  { id: 'docker-cli', label: 'Docker CLI', icon: '⌘', ring: 'inner' },
  { id: 'network', label: 'Network', icon: '🌐', ring: 'mid', component: 'network' },
  { id: 'dns', label: 'DNS', icon: '🔍', ring: 'mid', component: 'dns' },
  { id: 'tls', label: 'TLS', icon: '🔐', ring: 'mid', component: 'tls' },
  { id: 'postgres', label: 'Postgres', icon: '🗄', ring: 'outer', component: 'postgres' },
  { id: 'redis', label: 'Redis', icon: '🛑', ring: 'outer', component: 'redis' },
  { id: 'rabbitmq', label: 'RabbitMQ', icon: '📨', ring: 'outer', component: 'rabbitmq' },
  { id: 'aws', label: 'AWS', icon: '☁', ring: 'outer', component: 'aws' },
  { id: 'secrets', label: 'Secrets', icon: '🔑', ring: 'outer', component: 'secrets' },
  { id: 's3', label: 'S3', icon: '📦', ring: 'far', component: 's3' },
  { id: 'circuit', label: 'Circuit', icon: '⚡', ring: 'far', component: 'circuit' },
  { id: 'config', label: 'Config', icon: '⚙', ring: 'far', component: 'config' },
  { id: 'ratelimit', label: 'Rate Limit', icon: '🚦', ring: 'far', component: 'ratelimit' },
];

export const RING_RADIUS: Record<string, number> = {
  inner: 2.2,
  mid: 3.2,
  outer: 4.2,
  far: 5.2,
};
