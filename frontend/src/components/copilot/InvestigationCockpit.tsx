import { useEffect, useMemo, useState } from 'react';
import { motion } from 'framer-motion';
import { Boxes, GitBranch, RotateCcw, Workflow } from 'lucide-react';
import ScenarioIntake from './ScenarioIntake';
import KGGraph from './KGGraph';
import WorkflowEventViewer from './WorkflowEventViewer';
import SlaWorkflowGraph3D from './SlaWorkflowGraph3D';
import AgentOpsPanel from './AgentOpsPanel';
import LiveReport from './LiveReport';
import StatusStrip from './StatusStrip';
import NodeAnalysisPanel from './NodeAnalysisPanel';
import Logo from '../layout/Logo';
import { Tabs } from '../ui/tabs';
import { Button } from '../ui/button';
import type { IncidentPhase } from '../../hooks/useIncident';
import type { IncidentReport, Investigation, KGGraph as KGGraphType } from '../../lib/api';
import { buildStatusSnapshot, isInvestigationConcluded } from '../../lib/investigationUtils';
import { buildWorkflowTimeline } from '../../lib/workflowTimeline';
import { analyzeNode } from '../../lib/eventAnalysis';
import { BRAND } from '../../lib/brand';

type Props = {
  phase: IncidentPhase;
  symptom: string;
  runId: string | null;
  report: IncidentReport | null;
  investigation: Investigation | null;
  kgGraph: KGGraphType | null;
  onSymptomChange: (s: string) => void;
  onStart: (faultId: string | null, symptom: string) => void;
  onStartScenario: (scenarioId: string, title: string, story: string) => void;
  onReset: () => void;
  faultId?: string | null;
};

type CanvasView = 'sla3d' | 'workflow' | 'tree';
type Inspector = 'overview' | 'inspect' | 'ops';

/** Tab label with a subtle keyboard-shortcut hint */
function KbdView({ label, k }: { label: string; k: string }) {
  return (
    <span className="flex items-center gap-1.5">
      {label}
      <kbd className="hidden sm:inline rounded border border-white/15 bg-white/5 px-1 text-[8px] font-mono text-white/40">
        {k}
      </kbd>
    </span>
  );
}

export default function InvestigationCockpit({
  phase,
  symptom,
  runId,
  report,
  investigation,
  kgGraph,
  onSymptomChange,
  onStart,
  onStartScenario,
  onReset,
  faultId,
}: Props) {
  const investigating = phase === 'investigating';
  const active = phase !== 'idle';
  const steps = investigation?.steps || [];
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [canvasView, setCanvasView] = useState<CanvasView>('sla3d');
  const [inspector, setInspector] = useState<Inspector>('overview');

  const activeNodeId = steps.length
    ? steps[steps.length - 1]?.hypothesis_id || steps[steps.length - 1]?.node_id
    : null;

  useEffect(() => {
    if (!selectedNodeId && activeNodeId && investigating) setSelectedNodeId(activeNodeId);
  }, [activeNodeId, investigating, selectedNodeId]);

  useEffect(() => {
    if (phase === 'idle') {
      setSelectedNodeId(null);
      setInspector('overview');
    }
  }, [phase]);

  const handleSelectNode = (id: string | null) => {
    setSelectedNodeId(id);
    setInspector(id ? 'inspect' : 'overview');
  };

  // Keyboard shortcuts: 1/2/3 switch canvas views, Esc deselects
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === '1') setCanvasView('sla3d');
      else if (e.key === '2') setCanvasView('workflow');
      else if (e.key === '3') setCanvasView('tree');
      else if (e.key === 'Escape') {
        setSelectedNodeId(null);
        setInspector('overview');
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const status = useMemo(
    () => buildStatusSnapshot(investigation, kgGraph, investigating, phase, report),
    [investigation, kgGraph, investigating, phase, report],
  );
  const stillWorking = investigating && !isInvestigationConcluded(investigation, kgGraph, report);
  const workflow = useMemo(() => buildWorkflowTimeline(investigation), [investigation]);
  const analysis = useMemo(
    () => analyzeNode(investigation, workflow, selectedNodeId),
    [investigation, workflow, selectedNodeId],
  );

  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="flex flex-col gap-4 h-full">
      {/* Intake — full when idle, slim once a run is active */}
      {active ? (
        <div className="glass-panel flex items-center gap-3 px-4 py-2.5">
          <Logo size={22} />
          <p className="flex-1 truncate text-xs text-white/70">{symptom || 'Investigation in progress'}</p>
          <Button variant="subtle" size="sm" onClick={onReset} disabled={investigating}>
            <RotateCcw className="h-3 w-3" /> New investigation
          </Button>
        </div>
      ) : (
        <ScenarioIntake
          symptom={symptom}
          onSymptomChange={onSymptomChange}
          onStartManual={(s) => onStart(null, s)}
          onStartScenario={onStartScenario}
          disabled={investigating}
        />
      )}

      <StatusStrip snapshot={status} runId={runId} investigating={stillWorking} />

      {/* Hero canvas + contextual inspector */}
      <div className="grid grid-cols-1 lg:grid-cols-5 gap-4 flex-1 min-h-0">
        {/* Canvas (hero) */}
        <section className="glass-panel p-4 flex flex-col min-h-[420px] lg:col-span-3 lg:min-h-0">
          <div className="mb-3 flex items-center justify-between shrink-0">
            <h2 className="flex items-center gap-2 text-sm font-semibold">
              {canvasView === 'sla3d' ? (
                <Boxes className="h-4 w-4 text-amber-400" />
              ) : canvasView === 'workflow' ? (
                <Workflow className="h-4 w-4 text-cyan-400" />
              ) : (
                <GitBranch className="h-4 w-4 text-indigo-400" />
              )}
              {canvasView === 'sla3d'
                ? 'SLA workflow'
                : canvasView === 'workflow'
                  ? 'Event timeline'
                  : 'Hypothesis tree'}
            </h2>
            <Tabs
              value={canvasView}
              onValueChange={(v) => setCanvasView(v as CanvasView)}
              items={[
                { value: 'sla3d', label: <KbdView label="3D SLA" k="1" /> },
                { value: 'workflow', label: <KbdView label="Timeline" k="2" /> },
                { value: 'tree', label: <KbdView label="Tree" k="3" /> },
              ]}
            />
          </div>

          <div className="relative min-h-0 flex-1 overflow-auto">
            {!active && !investigation ? (
              <div className="flex h-full min-h-[340px] flex-col items-center justify-center gap-3 text-center">
                <Logo size={56} className="opacity-90" />
                <div>
                  <h3 className="text-lg font-bold tracking-tight">
                    {BRAND.name} <span className="text-white/35">{BRAND.suffix}</span>
                  </h3>
                  <p className="mx-auto mt-1 max-w-sm text-xs leading-relaxed text-white/45">
                    {BRAND.subtitle}
                  </p>
                </div>
                <p className="text-[11px] text-white/30">
                  Pick a scenario or describe a symptom above to begin.
                </p>
              </div>
            ) : canvasView === 'sla3d' ? (
              <SlaWorkflowGraph3D
                investigation={investigation}
                investigating={stillWorking}
                selectedNodeId={selectedNodeId}
                onSelectNode={handleSelectNode}
              />
            ) : canvasView === 'workflow' ? (
              <WorkflowEventViewer
                investigation={investigation}
                selectedNodeId={selectedNodeId}
                onSelectNode={handleSelectNode}
              />
            ) : (
              <KGGraph
                graph={kgGraph}
                steps={steps}
                activeNodeId={activeNodeId}
                selectedNodeId={selectedNodeId}
                onSelectNode={handleSelectNode}
              />
            )}
          </div>
        </section>

        {/* Inspector — one calm contextual panel */}
        <aside className="glass-panel p-4 flex flex-col min-h-[420px] lg:col-span-2 lg:min-h-0">
          <div className="mb-3 flex items-center justify-between shrink-0">
            <Tabs
              value={inspector}
              onValueChange={(v) => setInspector(v as Inspector)}
              items={[
                { value: 'overview', label: 'Overview' },
                { value: 'inspect', label: 'Inspect' },
                { value: 'ops', label: 'Ops log' },
              ]}
            />
          </div>

          <div className="min-h-0 flex-1 overflow-hidden">
            {inspector === 'overview' ? (
              <LiveReport
                symptom={symptom}
                runId={runId}
                investigation={investigation}
                report={report}
                investigating={stillWorking}
                kgOpenCount={status.openCount}
                kgGraph={kgGraph}
                onReset={onReset}
                faultId={faultId}
              />
            ) : inspector === 'inspect' ? (
              <NodeAnalysisPanel analysis={analysis} onClose={() => handleSelectNode(null)} />
            ) : (
              <AgentOpsPanel
                steps={steps}
                investigating={stillWorking}
                selectedNodeId={selectedNodeId}
                onSelectNode={handleSelectNode}
              />
            )}
          </div>
        </aside>
      </div>
    </motion.div>
  );
}
