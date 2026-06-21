import { useCallback, useEffect, useState } from 'react';
import type { Telemetry } from '../lib/api';

export function useTelemetry() {
  const [telemetry, setTelemetry] = useState<Telemetry>({});
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    const es = new EventSource('/api/stream/telemetry');
    es.onmessage = (e) => {
      try {
        setTelemetry((prev) => ({ ...prev, ...JSON.parse(e.data) }));
        setConnected(true);
      } catch {
        /* ignore */
      }
    };
    es.onerror = () => setConnected(false);
    return () => es.close();
  }, []);

  return { telemetry, connected };
}

export function useInvestigation() {
  const [jobId, setJobId] = useState<string | null>(null);
  const [status, setStatus] = useState<'idle' | 'running' | 'done' | 'error'>('idle');
  const [stdout, setStdout] = useState('');

  const run = useCallback(async (injectFault: string | null) => {
    setStatus('running');
    setStdout('');
    try {
      const { api } = await import('../lib/api');
      const r = await api<{ job_id: string }>('/api/investigate', {
        method: 'POST',
        body: JSON.stringify({ inject_fault: injectFault, scenario: 'checkout_failure' }),
      });
      setJobId(r.job_id);
      const poll = setInterval(async () => {
        const j = await api<{
          status: string;
          stdout?: string;
          stderr?: string;
        }>(`/api/jobs/${r.job_id}`);
        if (j.status === 'done') {
          clearInterval(poll);
          setStdout(j.stdout || '');
          setStatus('done');
        } else if (j.status === 'failed' || j.status === 'error') {
          clearInterval(poll);
          setStdout((j.stdout || '') + (j.stderr || ''));
          setStatus('error');
        }
      }, 3000);
    } catch {
      setStatus('error');
    }
  }, []);

  return { run, jobId, status, stdout };
}
