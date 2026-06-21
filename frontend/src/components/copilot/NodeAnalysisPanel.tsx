import { useState } from 'react';
import { Brain, Check, Copy, Stethoscope, Terminal, Timer, X, Zap } from 'lucide-react';
import type { NodeAnalysis, Verdict } from '../../lib/eventAnalysis';
import { Badge } from '../ui/badge';
import { Card } from '../ui/card';
import { Button } from '../ui/button';

const VERDICT_BADGE: Record<Verdict, { variant: 'success' | 'danger' | 'info' | 'muted' | 'warning'; label: string }> = {
  confirmed: { variant: 'danger', label: 'ROOT CAUSE' },
  ruled_out: { variant: 'success', label: 'RULED OUT' },
  open: { variant: 'info', label: 'OPEN' },
  inconclusive: { variant: 'warning', label: 'INCONCLUSIVE' },
  info: { variant: 'muted', label: 'INFO' },
};

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      variant="ghost"
      size="icon"
      onClick={() => {
        navigator.clipboard?.writeText(text);
        setCopied(true);
        setTimeout(() => setCopied(false), 1200);
      }}
      title="Copy"
    >
      {copied ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
    </Button>
  );
}

export default function NodeAnalysisPanel({
  analysis,
  onClose,
}: {
  analysis: NodeAnalysis | null;
  onClose: () => void;
}) {
  if (!analysis) {
    return (
      <Card className="flex h-full flex-col items-center justify-center gap-2 border-dashed py-10 text-center">
        <Brain className="h-7 w-7 text-white/15" />
        <p className="text-xs text-white/40">Click any node in the 3D graph</p>
        <p className="text-[10px] text-white/25">to inspect its hypothesis, probe, and verdict</p>
      </Card>
    );
  }

  const vb = VERDICT_BADGE[analysis.verdict];

  return (
    <Card className="flex h-full flex-col overflow-hidden">
      <div className="flex items-start justify-between gap-2 border-b border-white/8 p-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <Badge variant={vb.variant}>{vb.label}</Badge>
            <span className="truncate text-[10px] font-mono text-white/35">{analysis.kind}</span>
          </div>
          <h3 className="mt-1.5 truncate text-sm font-semibold text-white/90">{analysis.title}</h3>
          {analysis.nodeId && (
            <p className="truncate text-[10px] font-mono text-white/35">
              {analysis.nodeId}
              {analysis.component ? ` · ${analysis.component}` : ''}
            </p>
          )}
        </div>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close">
          <X className="h-4 w-4" />
        </Button>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto p-3">
        <p className="text-xs leading-relaxed text-white/70">{analysis.summary}</p>

        <div className="flex flex-wrap gap-2 text-[10px]">
          {analysis.elapsedLabel && (
            <span className="inline-flex items-center gap-1 rounded-md border border-white/10 bg-white/5 px-2 py-1 text-white/50">
              <Timer className="h-3 w-3" /> T+{analysis.elapsedLabel}
            </span>
          )}
          {analysis.slaRemainingLabel && (
            <span className="inline-flex items-center gap-1 rounded-md border border-cyan-500/20 bg-cyan-500/10 px-2 py-1 text-cyan-300/80">
              SLA {analysis.slaRemainingLabel} left
            </span>
          )}
          {typeof analysis.latencyMs === 'number' && (
            <span className="inline-flex items-center gap-1 rounded-md border border-white/10 bg-white/5 px-2 py-1 text-white/50">
              {analysis.latencyMs}ms probe
            </span>
          )}
          {analysis.plannerSource && (
            <span className="inline-flex items-center gap-1 rounded-md border border-fuchsia-500/20 bg-fuchsia-500/10 px-2 py-1 text-fuchsia-300/80">
              <Zap className="h-3 w-3" /> {analysis.plannerSource}
            </span>
          )}
          {analysis.spawnedCount ? (
            <span className="inline-flex items-center gap-1 rounded-md border border-indigo-500/20 bg-indigo-500/10 px-2 py-1 text-indigo-300/80">
              {analysis.spawnedCount} branches
            </span>
          ) : null}
        </div>

        {analysis.hypothesis && (
          <section>
            <h4 className="mb-1 flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-white/40">
              <Brain className="h-3 w-3 text-fuchsia-400/70" /> Hypothesis
            </h4>
            <p className="text-xs leading-relaxed text-white/65">{analysis.hypothesis}</p>
          </section>
        )}

        {analysis.rationale && analysis.rationale !== analysis.hypothesis && (
          <section>
            <h4 className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-white/40">
              Planner rationale
            </h4>
            <p className="text-xs leading-relaxed text-white/55">{analysis.rationale}</p>
          </section>
        )}

        {analysis.probeCommand && (
          <section>
            <h4 className="mb-1 flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-white/40">
              <Stethoscope className="h-3 w-3 text-cyan-400/70" /> Health check
            </h4>
            <div className="flex items-center gap-1 rounded-lg border border-white/8 bg-black/50 px-2 py-1.5">
              <Terminal className="h-3.5 w-3.5 shrink-0 text-white/30" />
              <code className="flex-1 break-all font-mono text-[11px] text-cyan-200/90">
                {analysis.probeCommand}
              </code>
              <CopyButton text={analysis.probeCommand} />
            </div>
          </section>
        )}

        {analysis.output && (
          <section>
            <h4 className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-white/40">
              Probe output
            </h4>
            <pre className="max-h-44 overflow-y-auto whitespace-pre-wrap break-all rounded-lg border border-white/8 bg-black/40 p-2 font-mono text-[10px] leading-relaxed text-white/55">
              {analysis.output.slice(0, 2000)}
            </pre>
          </section>
        )}

        {!analysis.hypothesis && !analysis.probeCommand && !analysis.output && (
          <p className="text-xs italic text-white/30">
            No probe output yet — this node is still being worked or is a workflow marker.
          </p>
        )}
      </div>
    </Card>
  );
}
