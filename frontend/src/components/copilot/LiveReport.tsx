import { Download, RotateCcw, FileText, ShieldAlert, Activity, Clock, GitBranch, Loader2, CheckCircle2, XCircle, CircleDot } from 'lucide-react';
import type { IncidentReport, Investigation, FixSuggestion, KGGraph } from '../../lib/api';
import { buildPostmortemMarkdown } from '../../lib/api';
import { groupStepsByHypothesis, isRootCauseProven, isInvestigationConcluded } from '../../lib/investigationUtils';
import FixPanel from '../incident/FixPanel';
import RepairConsole from './RepairConsole';
import { Card } from '../ui/card';
import { Badge } from '../ui/badge';
import { Button } from '../ui/button';
import { ScrollArea } from '../ui/scroll-area';

type Props = {
  symptom: string;
  runId: string | null;
  investigation: Investigation | null;
  report: IncidentReport | null;
  investigating: boolean;
  onReset: () => void;
  faultId?: string | null;
  kgOpenCount?: number;
  kgGraph?: KGGraph | null;
};

type ChainItem = {
  label: string;
  verdict: 'confirmed' | 'ruled_out' | 'open' | 'neutral';
  component?: string;
  id: string;
};

function buildChain(investigation: Investigation | null): ChainItem[] {
  return groupStepsByHypothesis(investigation?.steps || [])
    .filter((g) => g.label)
    .map((g) => {
      let verdict: ChainItem['verdict'] = 'neutral';
      if (g.state === 'closed_failed' || g.passed === false) verdict = 'confirmed';
      else if (g.passed === true || g.state === 'closed_healthy' || g.state === 'closed_expand')
        verdict = 'ruled_out';
      else if (g.state === 'open') verdict = 'open';
      return { label: g.label, verdict, component: g.component, id: g.id };
    });
}

function ChainIcon({ verdict }: { verdict: ChainItem['verdict'] }) {
  const cls = 'h-3.5 w-3.5 shrink-0';
  if (verdict === 'confirmed') return <XCircle className={`${cls} text-red-400`} />;
  if (verdict === 'ruled_out') return <CheckCircle2 className={`${cls} text-emerald-400`} />;
  if (verdict === 'open') return <Loader2 className={`${cls} text-cyan-400 animate-spin`} />;
  return <CircleDot className={`${cls} text-white/30`} />;
}

function Metric({ icon: Icon, label, value }: { icon: typeof Activity; label: string; value: string }) {
  return (
    <div className="flex items-center gap-2 rounded-lg border border-white/8 bg-white/[0.03] px-2.5 py-2">
      <Icon className="h-3.5 w-3.5 text-white/35" />
      <div className="min-w-0">
        <div className="text-[9px] uppercase tracking-wider text-white/35">{label}</div>
        <div className="truncate text-xs font-semibold text-white/85">{value}</div>
      </div>
    </div>
  );
}

export default function LiveReport({
  symptom,
  runId,
  investigation,
  report,
  investigating,
  onReset,
  faultId,
  kgOpenCount = 0,
  kgGraph = null,
}: Props) {
  const steps = investigation?.steps || [];
  const root = investigation?.root_cause;
  const rootProven = isRootCauseProven(investigation, investigating);
  const concluded = isInvestigationConcluded(investigation, kgGraph, report);
  const stillWorking = investigating && !concluded;
  const fixes: FixSuggestion[] = concluded ? investigation?.fixes || report?.fixes || [] : [];

  const chain = buildChain(investigation);
  const backtracks = steps.filter((s) => s.action === 'backtrack').length;
  const slmPlans = steps.filter((s) => s.planner_source === 'slm').length;
  const hypotheses = chain.length;
  const ruledOut = chain.filter((c) => c.verdict === 'ruled_out').length;

  const exportMd = () => {
    const md = buildPostmortemMarkdown(
      report || {
        run_id: runId || 'draft',
        summary: {
          root_component: investigation?.root_component,
          verdict: root?.label,
          latency_sec: investigation?.latency_sec,
        },
        kg_steps: steps,
        kg_root: root,
        fixes,
        explanation: investigation?.explanation,
      },
      symptom,
    );
    const blob = new Blob([md], { type: 'text/markdown' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `postmortem-${runId || 'draft'}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="flex flex-col h-full min-h-[360px]">
      <div className="flex items-center justify-between mb-3 shrink-0">
        <h2 className="text-sm font-semibold flex items-center gap-2">
          <FileText className="h-4 w-4 text-indigo-400" />
          Analysis report
        </h2>
        <div className="flex gap-1">
          <Button variant="ghost" size="sm" onClick={onReset} disabled={investigating}>
            <RotateCcw className="h-3 w-3" /> New
          </Button>
          <Button variant="subtle" size="sm" onClick={exportMd} disabled={!steps.length}>
            <Download className="h-3 w-3" /> Export
          </Button>
        </div>
      </div>

      <ScrollArea className="flex-1 space-y-3 pr-1">
        {/* Symptom + verdict header */}
        <Card>
          <div className="p-3">
            <div className="mb-2 flex flex-wrap items-center gap-2">
              {concluded ? (
                <Badge variant="success">RESOLVED</Badge>
              ) : stillWorking ? (
                <Badge variant="info">INVESTIGATING</Badge>
              ) : (
                <Badge variant="muted">IDLE</Badge>
              )}
              {investigation?.root_component && (
                <Badge variant="accent">{investigation.root_component}</Badge>
              )}
              {runId && <span className="font-mono text-[10px] text-white/30">{runId}</span>}
            </div>
            <div className="text-[10px] uppercase tracking-wider text-white/35">Symptom</div>
            <p className="text-xs leading-relaxed text-white/75">{symptom || '—'}</p>
          </div>
        </Card>

        {/* Live progress note */}
        {stillWorking && steps.length > 0 && (
          <div className="rounded-lg border border-cyan-500/20 bg-cyan-500/5 px-3 py-2 text-xs text-cyan-300 flex items-center gap-2">
            <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" />
            {rootProven && kgOpenCount > 0
              ? `Closing ${kgOpenCount} orphan branches before report…`
              : rootProven
                ? 'Root confirmed — generating postmortem…'
                : 'Gathering evidence — root cause shown after a failed health check confirms the fault.'}
          </div>
        )}

        {/* Metrics grid */}
        {steps.length > 0 && (
          <div className="grid grid-cols-2 gap-2">
            <Metric icon={GitBranch} label="Hypotheses" value={`${hypotheses} · ${ruledOut} ruled out`} />
            <Metric icon={Activity} label="Planner" value={slmPlans > 0 ? `${slmPlans} SLM plans` : 'rule-based'} />
            <Metric icon={RotateCcw} label="Backtracks" value={String(backtracks)} />
            <Metric
              icon={Clock}
              label="Latency"
              value={investigation?.latency_sec != null ? `${investigation.latency_sec}s` : '—'}
            />
          </div>
        )}

        {/* Root cause */}
        {rootProven && concluded && root && (
          <Card className="border-emerald-500/25 bg-emerald-500/[0.06]">
            <div className="p-3">
              <h3 className="mb-1 flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-emerald-400/80">
                <ShieldAlert className="h-3 w-3" /> Proven root cause
              </h3>
              <div className="text-base font-bold text-white">{root.label || root.component}</div>
              <div className="mt-0.5 font-mono text-[10px] text-white/40">{root.node_id}</div>
              {root.fault_evidence && (
                <pre className="mt-2 max-h-28 overflow-y-auto whitespace-pre-wrap break-all rounded-lg border border-white/8 bg-black/40 p-2 font-mono text-[10px] text-white/55">
                  {root.fault_evidence.slice(0, 600)}
                </pre>
              )}
            </div>
          </Card>
        )}

        {/* Causal chain */}
        {chain.length > 0 && (
          <Card>
            <div className="p-3">
              <h3 className="mb-2 text-[10px] font-semibold uppercase tracking-wider text-white/40">
                Investigation path
              </h3>
              <ol className="space-y-1.5">
                {chain.map((item, i) => (
                  <li key={item.id} className="flex items-center gap-2 text-xs">
                    <span className="w-4 text-right font-mono text-[10px] text-white/25">{i + 1}</span>
                    <ChainIcon verdict={item.verdict} />
                    <span
                      className={
                        item.verdict === 'confirmed'
                          ? 'font-semibold text-red-300'
                          : item.verdict === 'ruled_out'
                            ? 'text-white/45 line-through decoration-white/15'
                            : 'text-white/75'
                      }
                    >
                      {item.label}
                    </span>
                    {item.component && (
                      <span className="ml-auto font-mono text-[9px] text-white/25">{item.component}</span>
                    )}
                  </li>
                ))}
              </ol>
            </div>
          </Card>
        )}

        {/* Summary */}
        {rootProven && concluded && investigation?.explanation && (
          <Card>
            <div className="p-3">
              <h3 className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-white/40">
                What happened
              </h3>
              <p className="text-xs leading-relaxed text-white/65">
                {investigation.explanation.replace(/\*\*/g, '')}
              </p>
            </div>
          </Card>
        )}

        {/* Fixes */}
        {rootProven && concluded && fixes.length > 0 && (
          <Card>
            <div className="p-3">
              <h3 className="mb-2 text-[10px] font-semibold uppercase tracking-wider text-white/40">
                Suggested fixes
              </h3>
              <FixPanel fixes={fixes} component={investigation?.root_component} />
            </div>
          </Card>
        )}

        {/* Repair console */}
        {(stillWorking || concluded) && (steps.length > 0 || fixes.length > 0) && (
          <Card className="border-amber-500/15 bg-amber-500/[0.04]">
            <div className="p-3">
              <h3 className="mb-2 text-[10px] font-semibold uppercase tracking-wider text-amber-400/70">
                Repair console
              </h3>
              <RepairConsole fixes={fixes} component={investigation?.root_component} faultId={faultId} />
            </div>
          </Card>
        )}

        {!rootProven && !investigating && steps.length > 0 && (
          <p className="text-xs text-amber-400/80">
            Inconclusive — no failed probe confirmed a root cause. Review the investigation path above.
          </p>
        )}
      </ScrollArea>
    </div>
  );
}
