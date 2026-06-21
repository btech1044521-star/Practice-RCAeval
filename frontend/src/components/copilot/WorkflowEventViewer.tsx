import { useMemo } from 'react';
import { motion } from 'framer-motion';
import {
  AlertTriangle,
  ArrowRight,
  Brain,
  Camera,
  CheckCircle2,
  GitBranch,
  RotateCcw,
  Stethoscope,
  Timer,
  Zap,
} from 'lucide-react';
import type { Investigation } from '../../lib/api';
import {
  buildWorkflowTimeline,
  eventStyle,
  type WorkflowEvent,
  type WorkflowEventKind,
} from '../../lib/workflowTimeline';

type Props = {
  investigation: Investigation | null;
  selectedNodeId?: string | null;
  onSelectNode?: (id: string | null) => void;
};

function EventIcon({ kind }: { kind: WorkflowEventKind }) {
  const cls = 'h-3.5 w-3.5 shrink-0';
  switch (kind) {
    case 'incident_arrival':
      return <Zap className={cls} />;
    case 'decision':
      return <Brain className={cls} />;
    case 'branch_fork':
      return <GitBranch className={cls} />;
    case 'health_check':
      return <Stethoscope className={cls} />;
    case 'backtrack':
      return <RotateCcw className={cls} />;
    case 'resolved':
      return <CheckCircle2 className={cls} />;
    default:
      return <ArrowRight className={cls} />;
  }
}

function EventCard({
  event,
  selected,
  onSelect,
}: {
  event: WorkflowEvent;
  selected: boolean;
  onSelect: () => void;
}) {
  const st = eventStyle(event.kind);
  const isConfirmed = event.phase === 'confirmed' || event.state === 'closed_failed';
  const isRuledOut = event.phase === 'ruled_out';

  return (
    <motion.button
      type="button"
      layout
      onClick={onSelect}
      className={`shrink-0 w-[168px] text-left rounded-xl border p-2.5 transition ${
        selected ? 'ring-2 ring-amber-400/50 ' : ''
      }${st.border} ${st.bg} ${isConfirmed ? '!border-red-500/40 !bg-red-500/10' : ''} ${
        isRuledOut ? 'opacity-60' : ''
      }`}
    >
      <div className="flex items-center gap-1.5 mb-1">
        <EventIcon kind={event.kind} />
        <span className="text-[9px] font-mono text-white/35">{event.elapsed_label}</span>
        {event.sla_breached && <AlertTriangle className="h-3 w-3 text-red-400 ml-auto" />}
      </div>
      <div className="text-[11px] font-semibold text-white/85 leading-snug mb-1">{event.title}</div>
      {event.detail && (
        <div className="text-[9px] text-white/40 line-clamp-2 leading-relaxed">{event.detail}</div>
      )}
      <div className="mt-1.5 flex items-center justify-between text-[8px] font-mono text-white/30">
        <span>SLA {event.sla_remaining_label} left</span>
        <span>{event.sla_pct_used}%</span>
      </div>
    </motion.button>
  );
}

export default function WorkflowEventViewer({ investigation, selectedNodeId, onSelectNode }: Props) {
  const workflow = useMemo(() => buildWorkflowTimeline(investigation), [investigation]);

  if (!workflow) {
    return (
      <div className="flex h-full min-h-[280px] flex-col items-center justify-center gap-2 text-xs text-white/35">
        <Timer className="h-8 w-8 text-white/15" />
        <span>Workflow timeline appears when investigation starts</span>
        <span className="text-[10px] text-white/25">SLA · arrival · branches · backtrack · close</span>
      </div>
    );
  }

  const { sla, events, snapshots } = workflow;
  const pct = sla.pct_used;

  return (
    <div className="flex flex-col gap-3 h-full min-h-[280px]">
      {/* SLA bar */}
      <div className="rounded-xl border border-white/10 bg-black/30 p-3 shrink-0">
        <div className="flex items-center justify-between mb-2 text-[10px]">
          <span className="flex items-center gap-1.5 text-white/50">
            <Timer className="h-3.5 w-3.5" />
            Incident SLA · {sla.budget_minutes}m budget
          </span>
          <span className={sla.breached ? 'text-red-400 font-semibold' : 'text-cyan-400/80'}>
            {sla.breached ? 'SLA BREACHED' : `${Math.round(sla.remaining_sec / 60)}m remaining`}
          </span>
        </div>
        <div className="h-2 rounded-full bg-white/10 overflow-hidden">
          <div
            className={`h-full rounded-full transition-all ${
              pct > 90 ? 'bg-red-500' : pct > 70 ? 'bg-amber-500' : 'bg-cyan-500'
            }`}
            style={{ width: `${pct}%` }}
          />
        </div>
        <div className="flex justify-between mt-1 text-[9px] font-mono text-white/30">
          <span>T+0 arrival</span>
          <span>T+{Math.round(sla.elapsed_sec)}s elapsed</span>
        </div>
      </div>

      {/* SLA snapshots row */}
      {snapshots.length > 0 && (
        <div className="flex gap-2 overflow-x-auto pb-1 shrink-0">
          {snapshots.map((snap) => (
            <div
              key={snap.id}
              className="shrink-0 flex items-center gap-1.5 rounded-lg border border-white/8 bg-white/[0.03] px-2 py-1 text-[9px] text-white/45"
            >
              <Camera className="h-3 w-3 text-white/30" />
              <span>{snap.label}</span>
              <span className="text-cyan-400/60">{snap.sla_remaining_label}</span>
              {snap.stats && (
                <span className="text-white/25">
                  · {snap.stats.open} open / {snap.stats.failed} fail
                </span>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Horizontal workflow */}
      <div className="flex-1 min-h-0 overflow-x-auto overflow-y-hidden">
        <div className="flex items-start gap-1 pb-2 min-w-min">
          {events.map((event, i) => (
            <div key={event.id} className="flex items-center gap-1 shrink-0">
              <EventCard
                event={event}
                selected={selectedNodeId === event.hypothesis_id}
                onSelect={() =>
                  onSelectNode?.(
                    selectedNodeId === event.hypothesis_id ? null : event.hypothesis_id || null,
                  )
                }
              />
              {i < events.length - 1 && (
                <ArrowRight className="h-4 w-4 text-white/15 shrink-0 mx-0.5" />
              )}
            </div>
          ))}
        </div>
      </div>

      <p className="text-[10px] text-white/30 shrink-0">
        Workflow mode — incident arrival → SLA snapshots → hypothesis decisions → branch spawn → health checks →
        close orphans · backtrack on wrong decisions
      </p>
    </div>
  );
}
