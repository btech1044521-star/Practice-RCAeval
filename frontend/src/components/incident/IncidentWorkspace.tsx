import { useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  Download,
  RotateCcw,
  Target,
  Box,
  Loader2,
  CheckCircle2,
  AlertTriangle,
} from 'lucide-react';
import IncidentIntake from './IncidentIntake';
import BlastRadiusMap from './BlastRadiusMap';
import InvestigationTimeline from './InvestigationTimeline';
import FixPanel from './FixPanel';
import EventStream from '../harness/EventStream';
import OrbitalScene, { type NodeStatus } from '../harness/OrbitalScene';
import type { Telemetry } from '../../lib/api';
import { buildPostmortemMarkdown } from '../../lib/api';
import type { IncidentPhase } from '../../hooks/useIncident';
import type { IncidentReport, Investigation } from '../../lib/api';

type Props = {
  phase: IncidentPhase;
  symptom: string;
  runId: string | null;
  report: IncidentReport | null;
  investigation: Investigation | null;
  telemetry: Telemetry;
  onSymptomChange: (s: string) => void;
  onStart: (faultId: string | null, symptom: string) => void;
  onReset: () => void;
};

export default function IncidentWorkspace({
  phase,
  symptom,
  runId,
  report,
  investigation,
  telemetry,
  onSymptomChange,
  onStart,
  onReset,
}: Props) {
  const [view, setView] = useState<'map' | '3d'>('map');
  const investigating = phase === 'investigating';
  const steps = investigation?.steps || [];
  const root = investigation?.root_cause;
  const fixes = investigation?.fixes || [];
  const rootComponent = investigation?.root_component || root?.component;

  const exportPostmortem = () => {
    if (!report && !investigation) return;
    const md = buildPostmortemMarkdown(
      report || {
        run_id: runId || 'draft',
        summary: {
          root_component: rootComponent,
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

  const statusBanner = () => {
    if (investigating) {
      return (
        <div className="flex items-center gap-2 text-sm text-cyan-400 bg-cyan-500/10 border border-cyan-500/20 rounded-xl px-4 py-2.5">
          <Loader2 className="h-4 w-4 animate-spin" />
          Copilot investigating — {symptom.slice(0, 80)}
          {runId && <span className="font-mono text-xs text-white/40 ml-auto">{runId}</span>}
        </div>
      );
    }
    if (phase === 'complete' && root) {
      return (
        <div className="flex items-center gap-2 text-sm text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 rounded-xl px-4 py-2.5">
          <CheckCircle2 className="h-4 w-4" />
          Root cause: <strong className="text-white">{root.label || root.component}</strong>
          {investigation?.latency_sec != null && (
            <span className="text-white/40 ml-auto font-mono text-xs">
              {investigation.latency_sec}s
            </span>
          )}
        </div>
      );
    }
    if (phase === 'error') {
      return (
        <div className="flex items-center gap-2 text-sm text-amber-400 bg-amber-500/10 border border-amber-500/20 rounded-xl px-4 py-2.5">
          <AlertTriangle className="h-4 w-4" />
          Investigation finished without a clear root cause — review timeline evidence.
        </div>
      );
    }
    return (
      <div className="text-sm text-white/40 bg-white/[0.02] border border-white/5 rounded-xl px-4 py-2.5">
        No active incident — describe a symptom or pick a demo scenario below.
      </div>
    );
  };

  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="flex flex-col gap-4 max-w-6xl">
      <IncidentIntake
        symptom={symptom}
        onSymptomChange={onSymptomChange}
        onStart={onStart}
        disabled={investigating}
      />

      {statusBanner()}

      <div className="grid grid-cols-1 lg:grid-cols-[1.15fr_0.85fr] gap-4">
        {/* Left: blast radius + root cause */}
        <div className="flex flex-col gap-4">
          <div className="glass-panel p-4">
            <div className="flex items-center justify-between mb-3">
              <h2 className="text-sm font-semibold flex items-center gap-2">
                <Target className="h-4 w-4 text-accent-cyan" />
                Blast radius
              </h2>
              <div className="flex rounded-lg border border-white/10 p-0.5 text-[11px]">
                <button
                  type="button"
                  onClick={() => setView('map')}
                  className={`px-2.5 py-1 rounded-md font-medium ${view === 'map' ? 'bg-accent/20 text-white' : 'text-white/40'}`}
                >
                  2D Map
                </button>
                <button
                  type="button"
                  onClick={() => setView('3d')}
                  className={`px-2.5 py-1 rounded-md font-medium ${view === '3d' ? 'bg-accent/20 text-white' : 'text-white/40'}`}
                >
                  3D Infra
                </button>
              </div>
            </div>
            <AnimatePresence mode="wait">
              {view === 'map' ? (
                <motion.div key="map" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
                  <BlastRadiusMap highlightId={rootComponent || root?.component} />
                </motion.div>
              ) : (
                <motion.div key="3d" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="min-h-[280px]">
                  <OrbitalScene
                    probeResults={{} as Record<string, NodeStatus>}
                    activeNode={null}
                    investigating={investigating}
                    onSelectNode={() => {}}
                  />
                </motion.div>
              )}
            </AnimatePresence>
          </div>

          {(phase === 'complete' || phase === 'error') && (
            <motion.div
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              className="glass-panel p-4"
            >
              <div className="flex items-center justify-between mb-3">
                <h2 className="text-sm font-semibold">Root cause</h2>
                <div className="flex gap-2">
                  <button type="button" className="btn-ghost text-xs py-1.5" onClick={onReset}>
                    <RotateCcw className="h-3.5 w-3.5 inline mr-1" />
                    New incident
                  </button>
                  <button
                    type="button"
                    className="btn-primary text-xs py-1.5"
                    onClick={exportPostmortem}
                    disabled={!steps.length}
                  >
                    <Download className="h-3.5 w-3.5 inline mr-1" />
                    Export postmortem
                  </button>
                </div>
              </div>
              {root ? (
                <div className="rounded-xl border border-emerald-500/25 bg-emerald-500/5 p-4">
                  <div className="text-lg font-bold text-white">{root.label || root.component}</div>
                  <div className="text-xs text-white/45 mt-1 font-mono">{root.node_id}</div>
                  {root.fault_evidence && (
                    <pre className="mt-3 text-[10px] font-mono text-white/50 bg-black/30 rounded-lg p-3 overflow-auto max-h-32">
                      {root.fault_evidence.slice(0, 600)}
                    </pre>
                  )}
                  {investigation?.explanation && (
                    <p className="text-sm text-white/60 mt-3 leading-relaxed">
                      {investigation.explanation.replace(/\*\*/g, '')}
                    </p>
                  )}
                </div>
              ) : (
                <p className="text-sm text-white/40">No terminal root cause — check timeline for evidence.</p>
              )}
            </motion.div>
          )}
        </div>

        {/* Right: timeline + watcher + fixes */}
        <div className="flex flex-col gap-4">
          <div className="glass-panel p-4 flex-1 min-h-[320px]">
            <h2 className="text-sm font-semibold mb-3 flex items-center gap-2">
              <Box className="h-4 w-4 text-accent" />
              Investigation timeline
            </h2>
            <InvestigationTimeline steps={steps} investigating={investigating} />
          </div>

          <div className="glass-panel p-4">
            <h2 className="text-sm font-semibold mb-2 text-xs uppercase tracking-wider text-white/40">
              Copilot activity
            </h2>
            <EventStream events={telemetry.watcher_events || []} />
          </div>

          {(fixes.length > 0 || phase === 'complete') && (
            <div className="glass-panel p-4">
              <h2 className="text-sm font-semibold mb-3">Suggested fixes</h2>
              <FixPanel fixes={fixes} component={rootComponent} />
            </div>
          )}
        </div>
      </div>
    </motion.div>
  );
}
