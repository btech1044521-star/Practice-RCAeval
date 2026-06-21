import { useState } from 'react';
import { RefreshCw } from 'lucide-react';
import Sidebar from './components/layout/Sidebar';
import Logo from './components/layout/Logo';
import InvestigationCockpit from './components/copilot/InvestigationCockpit';
import { useTelemetry } from './hooks/useTelemetry';
import { useIncident } from './hooks/useIncident';
import { api } from './lib/api';
import { BRAND } from './lib/brand';

const PHASE_PILL: Record<string, { label: string; cls: string }> = {
  idle: { label: 'Ready', cls: 'border-white/15 bg-white/5 text-white/50' },
  investigating: { label: 'Investigating', cls: 'border-cyan-500/30 bg-cyan-500/10 text-cyan-300' },
  complete: { label: 'Resolved', cls: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300' },
  error: { label: 'Inconclusive', cls: 'border-amber-500/30 bg-amber-500/10 text-amber-300' },
};

export default function App() {
  const [watcherOn, setWatcherOn] = useState(true);
  const [symptomInput, setSymptomInput] = useState('');
  const { telemetry, connected } = useTelemetry();
  const incident = useIncident();

  const toggleWatcher = async (on: boolean) => {
    try {
      await api('/api/watcher/toggle', {
        method: 'POST',
        body: JSON.stringify({ enabled: on }),
      });
      setWatcherOn(on);
    } catch {
      /* ignore */
    }
  };

  const handleStart = (faultId: string | null, symptom: string) => {
    setSymptomInput(symptom);
    incident.start(faultId, symptom);
  };

  const handleStartScenario = (scenarioId: string, title: string, story: string) => {
    setSymptomInput(`${title} — ${story.slice(0, 80)}`);
    incident.startScenario(scenarioId, title, story);
  };

  return (
    <div className="h-screen flex flex-col bg-surface overflow-hidden">
      <div className="h-0.5 bg-gradient-to-r from-transparent via-accent to-transparent opacity-70" />

      <div className="flex flex-1 min-h-0">
        <Sidebar watcherOn={watcherOn} connected={connected} />

        <main className="flex-1 flex flex-col min-w-0 overflow-hidden">
          <header className="shrink-0 flex items-center justify-between px-6 py-3.5 border-b border-white/5 bg-surface-raised/50">
            <div className="flex items-center gap-3">
              <Logo size={30} />
              <div>
                <h1 className="text-base font-bold tracking-tight leading-none">
                  {BRAND.name}
                  <span className="ml-1 text-white/35 font-medium">{BRAND.suffix}</span>
                </h1>
                <p className="text-[11px] text-white/40 mt-0.5">{BRAND.tagline}</p>
              </div>
              {(() => {
                const pill = PHASE_PILL[incident.phase] || PHASE_PILL.idle;
                return (
                  <span
                    className={`ml-2 inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold ${pill.cls}`}
                  >
                    <span className="h-1.5 w-1.5 rounded-full bg-current opacity-80" />
                    {pill.label}
                  </span>
                );
              })()}
            </div>
            <div className="flex items-center gap-3">
              <div className="flex rounded-lg border border-white/10 bg-white/5 p-0.5">
                <button
                  type="button"
                  onClick={() => toggleWatcher(true)}
                  className={`rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                    watcherOn ? 'bg-accent text-white shadow-glow' : 'text-white/50'
                  }`}
                >
                  Auto-probe
                </button>
                <button
                  type="button"
                  onClick={() => toggleWatcher(false)}
                  className={`rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                    !watcherOn ? 'bg-white/10 text-white' : 'text-white/50'
                  }`}
                >
                  Manual
                </button>
              </div>
              <button
                type="button"
                className="btn-ghost p-2"
                onClick={() => window.location.reload()}
                title="Refresh"
              >
                <RefreshCw className="h-4 w-4" />
              </button>
            </div>
          </header>

          <div className="flex-1 overflow-y-auto p-6">
            <InvestigationCockpit
              phase={incident.phase}
              symptom={incident.symptom || symptomInput}
              runId={incident.runId}
              report={incident.report}
              investigation={incident.investigation}
              kgGraph={incident.kgGraph}
              onSymptomChange={setSymptomInput}
              onStart={handleStart}
              onStartScenario={handleStartScenario}
              onReset={incident.reset}
              faultId={incident.faultId}
            />
          </div>
        </main>
      </div>
    </div>
  );
}
