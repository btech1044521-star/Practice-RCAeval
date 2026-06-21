import { useEffect, useMemo, useRef, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { Brain, Terminal, Loader2, GitBranch, Stethoscope, ChevronDown, ChevronRight, CheckCircle2 } from 'lucide-react';
import type { InvestigationStep } from '../../lib/api';
import { groupStepsByHypothesis, type HypothesisGroup } from '../../lib/investigationUtils';

type Props = {
  steps: InvestigationStep[];
  investigating: boolean;
  selectedNodeId?: string | null;
  onSelectNode?: (nodeId: string | null) => void;
};

function groupStatus(g: HypothesisGroup): { label: string; cls: string } {
  if (g.state === 'closed_failed' || g.passed === false) {
    return { label: 'FAILED', cls: 'text-red-400' };
  }
  if (g.state === 'closed_healthy' || g.state === 'closed_expand' || g.passed === true) {
    return { label: 'RULED OUT', cls: 'text-emerald-400/80' };
  }
  if (g.state === 'open') return { label: 'OPEN', cls: 'text-cyan-400' };
  return { label: 'PROBING', cls: 'text-white/50' };
}

function GroupCard({
  group,
  expanded,
  onToggle,
  onSelect,
  selected,
}: {
  group: HypothesisGroup;
  expanded: boolean;
  onToggle: () => void;
  onSelect: () => void;
  selected: boolean;
}) {
  const st = groupStatus(group);
  const probe = [...group.steps].reverse().find((s) => s.probe_command);
  const verdict = [...group.steps].reverse().find((s) => s.output && s.action !== 'think');

  return (
    <motion.div
      layout
      initial={{ opacity: 0, x: -6 }}
      animate={{ opacity: 1, x: 0 }}
      className={`rounded-xl border overflow-hidden ${
        selected ? 'border-amber-500/40 bg-amber-500/5' : 'border-white/8 bg-black/25'
      }`}
    >
      <button
        type="button"
        className="w-full flex items-center gap-2 p-3 text-left hover:bg-white/[0.02]"
        onClick={() => {
          onSelect();
          if (!group.collapsedDefault || !expanded) onToggle();
        }}
      >
        {expanded ? (
          <ChevronDown className="h-3.5 w-3.5 text-white/30 shrink-0" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 text-white/30 shrink-0" />
        )}
        <span className="font-sans font-semibold text-white/80 text-[11px] truncate flex-1">
          {group.label}
        </span>
        <span className={`text-[10px] font-bold shrink-0 ${st.cls}`}>{st.label}</span>
        {group.collapsedDefault && !expanded && (
          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500/60 shrink-0" />
        )}
      </button>

      <AnimatePresence>
        {expanded && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            className="border-t border-white/5 px-3 pb-3 space-y-2 font-mono text-[10px]"
          >
            {group.steps
              .filter((s) => s.action === 'think' || s.action === 'spawn')
              .map((s, i) => (
                <div key={i} className="text-white/45 font-sans text-[10px] flex gap-2 pt-2">
                  <Brain className="h-3 w-3 shrink-0 text-fuchsia-400/60" />
                  <span>{s.planner_reason || s.hypothesis || 'Planning…'}</span>
                </div>
              ))}

            {group.steps.some((s) => s.spawned?.length) && (
              <div className="flex items-center gap-1.5 text-indigo-300/70 font-sans text-[10px]">
                <GitBranch className="h-3 w-3" />
                spawned{' '}
                {group.steps.find((s) => s.spawned?.length)?.spawned?.length ?? 0} children
              </div>
            )}

            {probe?.probe_command && (
              <div className="rounded-lg bg-black/40 border border-white/5 px-2 py-1.5 text-cyan-200/90 flex gap-2">
                <Stethoscope className="h-3 w-3 shrink-0 opacity-70" />
                <span>$ {probe.probe_command}</span>
              </div>
            )}

            {verdict?.output && (
              <pre className="text-white/45 whitespace-pre-wrap break-all max-h-24 overflow-y-auto leading-relaxed">
                {verdict.output.slice(0, 800)}
              </pre>
            )}

            {probe?.latency_ms != null && (
              <div className="text-white/25">{probe.latency_ms}ms</div>
            )}
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
}

export default function AgentOpsPanel({ steps, investigating, selectedNodeId, onSelectNode }: Props) {
  const bottomRef = useRef<HTMLDivElement>(null);
  const groups = useMemo(() => groupStepsByHypothesis(steps), [steps]);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  useEffect(() => {
    setExpanded((prev) => {
      const next = { ...prev };
      groups.forEach((g) => {
        if (!(g.id in next)) {
          next[g.id] = !g.collapsedDefault;
        }
      });
      return next;
    });
  }, [groups]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [groups.length]);

  useEffect(() => {
    if (selectedNodeId) {
      setExpanded((prev) => ({ ...prev, [selectedNodeId]: true }));
    }
  }, [selectedNodeId]);

  return (
    <div className="flex flex-col h-full min-h-[360px]">
      <div className="flex items-center justify-between mb-3">
        <h2 className="text-sm font-semibold flex items-center gap-2">
          <Terminal className="h-4 w-4 text-cyan-400" />
          Investigation log
        </h2>
        <span className="text-[10px] text-white/35">{groups.length} hypotheses</span>
      </div>

      <div className="flex-1 overflow-y-auto space-y-2 pr-1">
        {!groups.length && !investigating && (
          <p className="text-white/35 text-xs font-sans">
            Each hypothesis groups think → spawn → health check → close. Ruled-out branches collapse automatically.
          </p>
        )}
        {investigating && !groups.length && (
          <div className="text-cyan-400/80 text-xs font-sans animate-pulse flex items-center gap-2">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            Creating investigation run…
          </div>
        )}

        {groups.map((g) => (
          <GroupCard
            key={g.id}
            group={g}
            expanded={expanded[g.id] ?? !g.collapsedDefault}
            selected={selectedNodeId === g.id}
            onToggle={() => setExpanded((prev) => ({ ...prev, [g.id]: !prev[g.id] }))}
            onSelect={() => onSelectNode?.(selectedNodeId === g.id ? null : g.id)}
          />
        ))}
        <div ref={bottomRef} />
      </div>
    </div>
  );
}
