import { useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { ChevronDown, CheckCircle2, XCircle, Loader2, Circle } from 'lucide-react';
import type { InvestigationStep } from '../../lib/api';

const STATUS_ICON: Record<string, typeof CheckCircle2> = {
  pass: CheckCircle2,
  fail: XCircle,
};

function StepIcon({ status }: { status?: string }) {
  if (status === 'pass') return <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" />;
  if (status === 'fail') return <XCircle className="h-4 w-4 text-red-400 shrink-0" />;
  if (status === 'probe' || status === 'skipped') return <Loader2 className="h-4 w-4 text-cyan-400 animate-spin shrink-0" />;
  return <Circle className="h-4 w-4 text-white/30 shrink-0" />;
}

function phaseLabel(step: InvestigationStep, index: number): string {
  if (index === 0) return 'Symptom';
  if (step.probe_id) return 'Probe';
  if (step.hypothesis) return 'Hypothesis';
  return 'Step';
}

export default function InvestigationTimeline({
  steps,
  investigating,
}: {
  steps: InvestigationStep[];
  investigating: boolean;
}) {
  const [expanded, setExpanded] = useState<number | null>(null);

  if (!steps.length && !investigating) {
    return (
      <div className="py-10 text-center text-sm text-white/35">
        Start an investigation — timeline fills as the copilot runs probes.
      </div>
    );
  }

  if (!steps.length && investigating) {
    return (
      <div className="flex items-center gap-3 py-8 px-4 text-sm text-cyan-400/80">
        <Loader2 className="h-5 w-5 animate-spin" />
        Copilot is injecting fault and walking the service graph…
      </div>
    );
  }

  return (
    <div className="space-y-0">
      {steps.map((step, i) => {
        const isOpen = expanded === step.step;
        const isLast = i === steps.length - 1 && !investigating;
        return (
          <div key={step.step} className="relative flex gap-3">
            {/* connector */}
            {i < steps.length - 1 && (
              <div className="absolute left-[11px] top-8 bottom-0 w-px bg-white/10" />
            )}
            <div className="mt-1 z-10">
              <StepIcon status={step.status} />
            </div>
            <motion.div
              layout
              className={`flex-1 mb-3 rounded-xl border transition ${
                step.status === 'fail'
                  ? 'border-red-500/30 bg-red-500/5'
                  : step.status === 'pass'
                    ? 'border-emerald-500/20 bg-emerald-500/5'
                    : 'border-white/8 bg-white/[0.02]'
              } ${isLast ? 'ring-1 ring-accent/30' : ''}`}
            >
              <button
                type="button"
                className="w-full flex items-start justify-between gap-2 p-3 text-left"
                onClick={() => setExpanded(isOpen ? null : step.step)}
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-[10px] font-bold uppercase tracking-wider text-white/35">
                      {phaseLabel(step, i)} {step.step}
                    </span>
                    <span className="text-sm font-semibold text-white/90">
                      {step.label || step.node_id}
                    </span>
                  </div>
                  {step.hypothesis && (
                    <p className="text-xs text-white/45 mt-1 line-clamp-2">{step.hypothesis}</p>
                  )}
                  {step.probe_id && (
                    <p className="text-[11px] font-mono text-accent-cyan/70 mt-1">
                      {step.probe_id}
                      {step.latency_ms != null ? ` · ${step.latency_ms}ms` : ''}
                    </p>
                  )}
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <span
                    className={`text-[10px] font-bold uppercase px-2 py-0.5 rounded-full ${
                      step.status === 'pass'
                        ? 'bg-emerald-500/15 text-emerald-400'
                        : step.status === 'fail'
                          ? 'bg-red-500/15 text-red-400'
                          : 'bg-white/10 text-white/50'
                    }`}
                  >
                    {step.status || 'pending'}
                  </span>
                  {step.output && (
                    <ChevronDown
                      className={`h-4 w-4 text-white/30 transition ${isOpen ? 'rotate-180' : ''}`}
                    />
                  )}
                </div>
              </button>
              <AnimatePresence>
                {isOpen && step.output && (
                  <motion.pre
                    initial={{ height: 0, opacity: 0 }}
                    animate={{ height: 'auto', opacity: 1 }}
                    exit={{ height: 0, opacity: 0 }}
                    className="overflow-hidden mx-3 mb-3 p-3 rounded-lg bg-black/40 text-[10px] font-mono text-white/55 whitespace-pre-wrap break-all border border-white/5"
                  >
                    {step.output.slice(0, 1200)}
                  </motion.pre>
                )}
              </AnimatePresence>
            </motion.div>
          </div>
        );
      })}
      {investigating && steps.length > 0 && (
        <div className="flex items-center gap-2 pl-7 text-xs text-cyan-400/70">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          Running next probe…
        </div>
      )}
    </div>
  );
}
