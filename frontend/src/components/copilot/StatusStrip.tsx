import { Loader2, Brain, GitBranch, Stethoscope, XCircle, CheckCircle2, AlertTriangle, Scissors } from 'lucide-react';
import type { StatusSnapshot } from '../../lib/investigationUtils';

type Props = {
  snapshot: StatusSnapshot;
  runId: string | null;
  investigating: boolean;
};

const PHASE_ICON = {
  idle: null,
  starting: Loader2,
  thinking: Brain,
  spawning: GitBranch,
  probing: Stethoscope,
  closing: XCircle,
  orphan_closing: Scissors,
  reporting: Loader2,
  done: CheckCircle2,
  inconclusive: AlertTriangle,
} as const;

const PHASE_COLOR = {
  idle: 'text-white/40 border-white/10 bg-white/5',
  starting: 'text-cyan-400 border-cyan-500/25 bg-cyan-500/10',
  thinking: 'text-fuchsia-400 border-fuchsia-500/25 bg-fuchsia-500/10',
  spawning: 'text-indigo-400 border-indigo-500/25 bg-indigo-500/10',
  probing: 'text-cyan-400 border-cyan-500/25 bg-cyan-500/10',
  closing: 'text-slate-300 border-slate-500/25 bg-slate-500/10',
  orphan_closing: 'text-violet-300 border-violet-500/25 bg-violet-500/10',
  reporting: 'text-amber-300 border-amber-500/25 bg-amber-500/10',
  done: 'text-emerald-400 border-emerald-500/25 bg-emerald-500/10',
  inconclusive: 'text-amber-400 border-amber-500/25 bg-amber-500/10',
};

export default function StatusStrip({ snapshot, runId, investigating }: Props) {
  if (snapshot.phase === 'idle') return null;

  const Icon = PHASE_ICON[snapshot.phase];
  const color = PHASE_COLOR[snapshot.phase];

  return (
    <div className={`flex flex-wrap items-center gap-x-4 gap-y-1 rounded-xl border px-4 py-2.5 text-sm ${color}`}>
      {Icon && (
        <Icon
          className={`h-4 w-4 shrink-0 ${
            investigating && (snapshot.phase === 'starting' || snapshot.phase === 'reporting') && Icon === Loader2
              ? 'animate-spin'
              : ''
          }`}
        />
      )}
      <div className="min-w-0 flex-1">
        <span className="font-semibold">{snapshot.label}</span>
        {snapshot.detail && (
          <span className="text-white/55 font-normal ml-2 truncate">{snapshot.detail}</span>
        )}
      </div>
      {snapshot.nodeCount > 0 && (
        <span className="text-[11px] font-mono text-white/35 shrink-0">
          {snapshot.nodeCount} nodes
          {snapshot.openCount > 0 ? ` · ${snapshot.openCount} open` : ''}
        </span>
      )}
      {runId && (
        <span className="font-mono text-[10px] text-white/30 shrink-0">{runId}</span>
      )}
    </div>
  );
}
