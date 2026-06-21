import { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { Clock, Layers, Shuffle, Zap } from 'lucide-react';
import { api } from '../../lib/api';

export type InfraScenarioSummary = {
  id: string;
  title: string;
  story: string;
  user_impact: string;
  difficulty: string;
  duration_sec: number;
  expected_root: string;
  expected_component: string;
  phase_count: number;
  tags: string[];
};

type Props = {
  onRun: (scenarioId: string, title: string, story: string) => void;
  disabled: boolean;
};

const DIFF_COLOR: Record<string, string> = {
  easy: 'text-emerald-400 border-emerald-500/30 bg-emerald-500/10',
  medium: 'text-amber-400 border-amber-500/30 bg-amber-500/10',
  hard: 'text-red-400 border-red-500/30 bg-red-500/10',
};

export default function ScenarioGallery({ onRun, disabled }: Props) {
  const [scenarios, setScenarios] = useState<InfraScenarioSummary[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api<{ scenarios: InfraScenarioSummary[] }>('/api/infra-scenarios')
      .then((r) => setScenarios(r.scenarios || []))
      .catch(() => setScenarios([]))
      .finally(() => setLoading(false));
  }, []);

  const runRandom = async () => {
    try {
      const r = await api<{ scenario_id: string; title: string }>(
        '/api/infra-scenarios/random/run',
        { method: 'POST', body: JSON.stringify({}) },
      );
      const sc = scenarios.find((s) => s.id === r.scenario_id);
      onRun(r.scenario_id, r.title, sc?.story || r.title);
    } catch {
      /* ignore */
    }
  };

  if (loading) {
    return <div className="text-xs text-white/35 py-4">Loading scenario catalog…</div>;
  }

  return (
    <div>
      <div className="flex items-center justify-between mb-3">
        <p className="text-[11px] text-white/35 flex items-center gap-1">
          <Layers className="h-3 w-3" />
          Realistic multi-phase incidents — mock-infra timelines
        </p>
        <button
          type="button"
          disabled={disabled}
          onClick={runRandom}
          className="btn-ghost text-[10px] py-1 px-2 flex items-center gap-1"
        >
          <Shuffle className="h-3 w-3" />
          Random
        </button>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 max-h-[420px] overflow-y-auto pr-1">
        {scenarios.map((s) => (
          <motion.button
            key={s.id}
            type="button"
            whileHover={{ y: -2 }}
            whileTap={{ scale: 0.99 }}
            disabled={disabled}
            onClick={() => onRun(s.id, s.title, s.story)}
            className="rounded-xl border border-white/10 bg-white/[0.03] p-4 text-left hover:border-accent/40 hover:bg-accent/5 transition disabled:opacity-50"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="text-sm font-semibold text-white/90 leading-snug">{s.title}</div>
              <span
                className={`shrink-0 rounded-md border px-2 py-0.5 text-[10px] font-bold uppercase ${DIFF_COLOR[s.difficulty] || DIFF_COLOR.medium}`}
              >
                {s.difficulty}
              </span>
            </div>
            <p className="text-[11px] text-white/45 mt-2 line-clamp-2 leading-relaxed">{s.story}</p>
            <p className="text-[10px] text-amber-400/70 mt-1.5">{s.user_impact}</p>
            <div className="flex flex-wrap gap-2 mt-3 text-[10px] text-white/35">
              <span className="flex items-center gap-1">
                <Clock className="h-3 w-3" />
                ~{Math.round(s.duration_sec / 60)}m
              </span>
              <span className="flex items-center gap-1">
                <Zap className="h-3 w-3" />
                {s.phase_count} phases
              </span>
              <span className="font-mono text-cyan-400/60">{s.expected_component}</span>
            </div>
            {s.tags.length > 0 && (
              <div className="flex flex-wrap gap-1 mt-2">
                {s.tags.slice(0, 4).map((t) => (
                  <span key={t} className="rounded bg-white/5 px-1.5 py-0.5 text-[9px] text-white/30">
                    {t}
                  </span>
                ))}
              </div>
            )}
          </motion.button>
        ))}
      </div>
    </div>
  );
}
