import { motion, AnimatePresence } from 'framer-motion';
import type { WatcherEvent } from '../../lib/api';

const TYPE_COLORS: Record<string, string> = {
  error_detected: 'border-l-red-400',
  fault_injected: 'border-l-amber-400',
  probe_started: 'border-l-cyan-400',
  probe_done: 'border-l-emerald-400',
  investigation_started: 'border-l-violet-400',
  investigation_done: 'border-l-emerald-500',
};

export default function EventStream({ events }: { events: WatcherEvent[] }) {
  if (!events?.length) {
    return (
      <p className="text-xs text-white/40 py-4 text-center">
        Watching logs & fault feed — auto-probes on match
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-1.5 max-h-[200px] overflow-y-auto pr-1">
      <AnimatePresence initial={false}>
        {events.slice(0, 12).map((ev, i) => {
          const border = TYPE_COLORS[ev.type] || 'border-l-white/20';
          const ts = ev.ts ? new Date(ev.ts * 1000).toLocaleTimeString() : '';
          const body =
            ev.message ||
            ev.fault_id ||
            ev.probe_ids?.join(', ') ||
            ev.type;
          return (
            <motion.div
              key={`${ev.type}-${ev.ts}-${i}`}
              initial={{ opacity: 0, x: -12, height: 0 }}
              animate={{ opacity: 1, x: 0, height: 'auto' }}
              exit={{ opacity: 0 }}
              transition={{ type: 'spring', stiffness: 400, damping: 30 }}
              className={`rounded-lg border border-white/5 bg-white/5 border-l-2 ${border} px-3 py-2`}
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <span className="text-[10px] font-bold uppercase tracking-wider text-white/40">
                    {ev.type.replace(/_/g, ' ')}
                  </span>
                  <p className="text-xs text-white/80 mt-0.5">
                    {ev.service ? `${ev.service} · ` : ''}
                    {body}
                  </p>
                </div>
                <span className="text-[10px] text-white/30 font-mono shrink-0">{ts}</span>
              </div>
            </motion.div>
          );
        })}
      </AnimatePresence>
    </div>
  );
}
