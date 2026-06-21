import { useCallback, useEffect, useRef, useState } from 'react';
import {
  api,
  type IncidentReport,
  type Investigation,
  type KGGraph,
} from '../lib/api';
import { isInvestigationConcluded } from '../lib/investigationUtils';

export type IncidentPhase = 'idle' | 'investigating' | 'complete' | 'error';

const FAULT_SERVICE: Record<string, string> = {
  dns_failure: 'frontend',
  redis_down: 'cartservice',
  postgres_down: 'paymentservice',
  rabbitmq_down: 'checkoutservice',
  secrets_misconfig: 'paymentservice',
};

function investigationFromSnapshot(snap: Investigation, rid: string): Investigation {
  const graph = snap.investigation_graph || snap.kg_full;
  return {
    run_id: rid,
    steps: snap.steps,
    root_cause: snap.root_cause,
    root_component: snap.root_component,
    fixes: snap.fixes,
    explanation: snap.explanation,
    latency_sec: snap.latency_sec,
    backtrack_count: snap.backtrack_count,
    kg_full: graph,
    investigation_graph: graph,
    kg_state: snap.kg_state,
    failure_event: snap.failure_event,
    started_at: snap.started_at,
    status: snap.status,
  };
}

function pickGraph(snap: Investigation): KGGraph | null {
  const g = snap.investigation_graph || snap.kg_full;
  if (!g) return null;
  // Prefer tree-shaped graphs (spawned edges) over flat canonical topology
  const hasTree = (g.edges || []).some((e) => e.relation === 'spawned');
  const hasHypotheses = Boolean(g.hypotheses?.length) || g.source === 'neo4j_investigation' || g.source === 'live_progress';
  if (g.nodes?.length && (hasTree || hasHypotheses)) return g;
  if (g.hypotheses?.length) return g;
  return g.nodes?.length ? g : null;
}

async function pollLive(rid: string): Promise<{ inv: Investigation | null; graph: KGGraph | null }> {
  try {
    const live = await api<Investigation>(`/api/harness/graph/${rid}/live`);
    const inv = investigationFromSnapshot(live, rid);
    let graph = pickGraph(live);
    if (!graph) {
      try {
        graph = await api<KGGraph>(`/api/harness/investigation/${rid}/graph`);
      } catch {
        /* optional */
      }
    }
    return { inv, graph };
  } catch {
    try {
      const snap = await api<Investigation>(`/api/harness/graph/${rid}`);
      return { inv: investigationFromSnapshot(snap, rid), graph: pickGraph(snap) };
    } catch {
      return { inv: null, graph: null };
    }
  }
}

export function useIncident() {
  const [phase, setPhase] = useState<IncidentPhase>('idle');
  const [symptom, setSymptom] = useState('');
  const [faultId, setFaultId] = useState<string | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [runId, setRunId] = useState<string | null>(null);
  const [report, setReport] = useState<IncidentReport | null>(null);
  const [investigation, setInvestigation] = useState<Investigation | null>(null);
  const [kgGraph, setKgGraph] = useState<KGGraph | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, []);

  const stopPoll = useCallback(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  const startPoll = useCallback(
    (rid: string, job_id: string) => {
      stopPoll();
      pollRef.current = setInterval(async () => {
        try {
          const { inv, graph } = await pollLive(rid);
          if (inv) setInvestigation(inv);
          if (graph) setKgGraph(graph);

          const j = await api<{ status: string; run_id?: string }>(`/api/jobs/${job_id}`);
          let latestReport: IncidentReport | null = null;
          let latestInv = inv;

          if (j.status === 'done' || j.status === 'failed' || j.status === 'error') {
            try {
              const rep = await api<IncidentReport>(`/api/reports/${rid}`);
              latestReport = rep;
              setReport(rep);
              const invMeta = rep.investigation || {};
              latestInv = {
                run_id: rid,
                steps: rep.kg_steps || invMeta.steps,
                root_cause: rep.kg_root || invMeta.root_cause,
                root_component: rep.summary?.root_component || invMeta.root_component,
                fixes: rep.fixes || invMeta.fixes,
                explanation: rep.explanation || invMeta.explanation,
                latency_sec: rep.summary?.latency_sec || invMeta.latency_sec,
                backtrack_count: invMeta.backtrack_count,
                kg_full: invMeta.investigation_graph || invMeta.kg_full,
                investigation_graph: invMeta.investigation_graph || invMeta.kg_full,
                status: 'complete',
              };
              setInvestigation(latestInv);
              const g = invMeta.investigation_graph || invMeta.kg_full;
              if (g) setKgGraph(g);
              else {
                const live = await pollLive(rid);
                if (live.graph) setKgGraph(live.graph);
                if (live.inv) latestInv = live.inv;
              }
            } catch {
              const live = await pollLive(rid);
              if (live.inv) {
                latestInv = live.inv;
                setInvestigation(live.inv);
              }
              if (live.graph) setKgGraph(live.graph);
            }

            const concluded =
              j.status === 'done' &&
              isInvestigationConcluded(latestInv, graph, latestReport);

            if (j.status !== 'done') {
              stopPoll();
              setPhase('error');
            } else if (concluded) {
              stopPoll();
              setPhase('complete');
            }
            // else: job finished but orphans/report pending — keep polling live graph
          }
        } catch {
          stopPoll();
          setPhase('error');
        }
      }, 1500);
    },
    [stopPoll],
  );

  const launchAgent = useCallback(
    async (failureEvent: Record<string, unknown>) => {
      const r = await api<{ job_id: string; run_id: string }>('/api/harness/agent', {
        method: 'POST',
        body: JSON.stringify({
          scenario: 'checkout_failure',
          failure_event: failureEvent,
        }),
      });
      setJobId(r.job_id);
      setRunId(r.run_id);
      // Immediate first poll so graph appears without waiting for interval
      pollLive(r.run_id).then(({ inv, graph }) => {
        if (inv) setInvestigation(inv);
        if (graph) setKgGraph(graph);
      });
      startPoll(r.run_id, r.job_id);
    },
    [startPoll],
  );

  const startScenario = useCallback(
    async (scenarioId: string, title: string, story: string) => {
      setPhase('investigating');
      setSymptom(`${title} — ${story.slice(0, 120)}`);
      setFaultId(scenarioId);
      setReport(null);
      setInvestigation(null);
      setRunId(null);
      setKgGraph(null);

      try {
        const scn = await api<{
          run_id: string;
          expected_root: string;
        }>(`/api/infra-scenarios/${scenarioId}/run`, { method: 'POST' });

        await new Promise((r) => setTimeout(r, 3500));

        await launchAgent({
          source: 'scenario_engine',
          service: scn.expected_root,
          message: story.slice(0, 240),
          severity: 'critical',
          scenario_id: scenarioId,
          scenario_run_id: scn.run_id,
        });
      } catch {
        setPhase('error');
      }
    },
    [launchAgent],
  );

  const start = useCallback(
    async (injectFault: string | null, symptomText: string) => {
      setPhase('investigating');
      setSymptom(symptomText);
      setFaultId(injectFault);
      setReport(null);
      setInvestigation(null);
      setRunId(null);
      setKgGraph(null);

      const service = injectFault ? FAULT_SERVICE[injectFault] || 'checkoutservice' : 'checkoutservice';

      try {
        if (injectFault) {
          await api('/api/integrations/alerts/simulate', {
            method: 'POST',
            body: JSON.stringify({
              service,
              message: symptomText,
              monitor_name: `${service} health`,
              severity: 'critical',
              fault_hint: injectFault,
              source: 'simulate',
            }),
          });
        }

        await launchAgent(
          injectFault
            ? {
                source: 'datadog',
                service,
                message: symptomText,
                fault_hint: injectFault,
                severity: 'critical',
              }
            : {
                source: 'manual',
                service,
                message: symptomText,
                severity: 'warning',
              },
        );
      } catch {
        setPhase('error');
      }
    },
    [launchAgent],
  );

  const reset = useCallback(() => {
    stopPoll();
    setPhase('idle');
    setSymptom('');
    setFaultId(null);
    setJobId(null);
    setRunId(null);
    setReport(null);
    setInvestigation(null);
    setKgGraph(null);
  }, [stopPoll]);

  return {
    phase,
    symptom,
    faultId,
    jobId,
    runId,
    report,
    investigation,
    kgGraph,
    start,
    startScenario,
    reset,
  };
}
