import { motion } from 'framer-motion';
import { Search, Zap } from 'lucide-react';
import { DEMO_SCENARIOS } from '../../lib/api';

type Props = {
  symptom: string;
  onSymptomChange: (v: string) => void;
  onStart: (faultId: string | null, symptom: string) => void;
  disabled: boolean;
  hideScenarios?: boolean;
};

export default function IncidentIntake({ symptom, onSymptomChange, onStart, disabled, hideScenarios }: Props) {
  return (
    <div className="glass-panel p-5">
      <label className="block text-sm font-semibold text-white/90 mb-2">
        What&apos;s broken?
      </label>
      <div className="flex gap-2">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-white/30" />
          <input
            type="text"
            value={symptom}
            onChange={(e) => onSymptomChange(e.target.value)}
            placeholder="e.g. Checkout returning 503, cart cache errors…"
            className="w-full rounded-xl border border-white/10 bg-black/30 pl-10 pr-4 py-3 text-sm text-white placeholder:text-white/30 focus:outline-none focus:border-accent/50 focus:ring-1 focus:ring-accent/30"
            disabled={disabled}
          />
        </div>
        <button
          type="button"
          className="btn-primary shrink-0 px-5"
          disabled={disabled || !symptom.trim()}
          onClick={() => onStart(null, symptom.trim())}
        >
          Investigate
        </button>
      </div>

      {!hideScenarios && (
        <>
      <p className="text-[11px] text-white/35 mt-3 mb-3 flex items-center gap-1">
        <Zap className="h-3 w-3" />
        Quick alerts — or pick a full scenario below
      </p>
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
        {DEMO_SCENARIOS.map((s) => (
          <motion.button
            key={s.id}
            type="button"
            whileHover={{ y: -2 }}
            whileTap={{ scale: 0.98 }}
            disabled={disabled}
            onClick={() => {
              onSymptomChange(s.symptom);
              onStart(s.id, s.symptom);
            }}
            className="rounded-xl border border-white/10 bg-white/[0.03] p-4 text-left hover:border-accent/40 hover:bg-accent/5 transition disabled:opacity-50"
          >
            <span className="text-xl">{s.icon}</span>
            <div className="text-sm font-semibold mt-2">{s.label}</div>
            <div className="text-[11px] text-white/40 mt-1 line-clamp-2">{s.symptom}</div>
            <div className="text-[10px] text-accent-cyan/60 mt-2 font-mono">{s.eta}</div>
          </motion.button>
        ))}
      </div>
        </>
      )}
    </div>
  );
}
