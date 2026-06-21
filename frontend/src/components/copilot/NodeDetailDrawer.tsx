import { X, Stethoscope, Brain } from 'lucide-react';
import type { KGNode } from '../../lib/api';
import type { HypothesisGroup } from '../../lib/investigationUtils';

type Props = {
  node: KGNode | null;
  group: HypothesisGroup | null;
  probeCommand?: string;
  output?: string;
  onClose: () => void;
};

function stateLabel(state?: string) {
  if (!state) return 'unknown';
  return state.replace(/_/g, ' ');
}

export default function NodeDetailDrawer({ node, group, probeCommand, output, onClose }: Props) {
  if (!node && !group) return null;

  const label = node?.label || group?.label || 'Hypothesis';
  const state = node?.state || group?.state;
  const hypothesis = node?.hypothesis || group?.steps.find((s) => s.hypothesis)?.hypothesis;

  return (
    <div className="mt-3 rounded-xl border border-cyan-500/20 bg-cyan-500/5 p-3 text-xs animate-in fade-in slide-in-from-top-1">
      <div className="flex items-start justify-between gap-2 mb-2">
        <div>
          <div className="font-semibold text-white/90">{label}</div>
          <div className="text-[10px] text-white/40 font-mono mt-0.5">
            {node?.kg_node_id || group?.nodeId}
            {node?.component || group?.component ? ` · ${node?.component || group?.component}` : ''}
          </div>
        </div>
        <button type="button" onClick={onClose} className="text-white/30 hover:text-white/60 p-0.5" aria-label="Close">
          <X className="h-4 w-4" />
        </button>
      </div>

      {state && (
        <div
          className={`inline-block rounded-md px-2 py-0.5 text-[10px] font-bold mb-2 ${
            state === 'closed_failed'
              ? 'bg-red-500/20 text-red-300'
              : state === 'open'
                ? 'bg-cyan-500/20 text-cyan-300'
                : 'bg-emerald-500/20 text-emerald-300'
          }`}
        >
          {stateLabel(state)}
        </div>
      )}

      {hypothesis && (
        <div className="flex gap-2 text-white/55 mb-2 leading-relaxed">
          <Brain className="h-3.5 w-3.5 shrink-0 mt-0.5 text-fuchsia-400/70" />
          <span>{hypothesis}</span>
        </div>
      )}

      {probeCommand && (
        <div className="rounded-lg bg-black/40 border border-white/5 px-2 py-1.5 font-mono text-cyan-200/90 mb-2 flex gap-2">
          <Stethoscope className="h-3.5 w-3.5 shrink-0 opacity-70" />
          <span className="break-all">$ {probeCommand}</span>
        </div>
      )}

      {output && (
        <pre className="text-[10px] text-white/45 whitespace-pre-wrap break-all max-h-32 overflow-y-auto bg-black/25 rounded-lg p-2">
          {output.slice(0, 1500)}
        </pre>
      )}

      {!probeCommand && !output && !hypothesis && (
        <p className="text-white/30 italic">No probe yet — waiting for health check</p>
      )}
    </div>
  );
}
