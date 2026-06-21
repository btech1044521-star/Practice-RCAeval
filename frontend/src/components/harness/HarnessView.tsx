import { useState, useCallback, useEffect } from 'react';
import { motion } from 'framer-motion';
import { Play, Crosshair, Sparkles } from 'lucide-react';
import OrbitalScene, { type NodeStatus } from './OrbitalScene';
import EventStream from './EventStream';
import ProbeTerminal from './ProbeTerminal';
import { api, PROBE_NODES } from '../../lib/api';
import type { Telemetry } from '../../lib/api';

type Props = {
  telemetry: Telemetry;
  onInvestigate: (faultId: string | null) => void;
  investigating: boolean;
  terminalLines: string[];
  onTerminalLine: (line: string) => void;
};

export default function HarnessView({
  telemetry,
  onInvestigate,
  investigating,
  terminalLines,
  onTerminalLine,
}: Props) {
  const [probeResults, setProbeResults] = useState<Record<string, NodeStatus>>({});
  const [activeNode, setActiveNode] = useState<string | null>(null);
  const [faults, setFaults] = useState<{ id: string; label: string; icon: string; category: string }[]>([]);
  const [health, setHealth] = useState('checking…');

  useEffect(() => {
    api<{ overall: string }>('/api/harness/health')
      .then((h) => setHealth(h.overall))
      .catch(() => setHealth('unknown'));
    api<{ faults: { id: string; label: string; icon: string; category: string }[] }>(
      '/api/production-faults',
    )
      .then((r) => setFaults(r.faults?.slice(0, 12) || []))
      .catch(() => {});
  }, []);

  // React to watcher events in terminal + orbital
  useEffect(() => {
    const events = telemetry.watcher_events || [];
    events.slice(0, 3).forEach((ev) => {
      if (ev.type === 'probe_done' && ev.fault_id) {
        const st: NodeStatus = ev.any_fail ? 'fail' : 'pass';
        const comp = ev.fault_id.replace(/_down|_failure|_expired/g, '');
        PROBE_NODES.forEach((n) => {
          if (n.component === comp || n.id.includes(comp)) {
            setProbeResults((prev) => ({ ...prev, [n.id]: st }));
          }
        });
      }
    });
  }, [telemetry.watcher_events]);

  const runProbe = useCallback(
    async (nodeId: string) => {
      setActiveNode(nodeId);
      setProbeResults((prev) => ({ ...prev, [nodeId]: 'probe' }));
      onTerminalLine(`[probe] ${nodeId}…`);
      try {
        const r = await api<{ probes: { probe_id: string; passed: boolean; status: string }[] }>(
          `/api/harness/probe-node/${nodeId}`,
          { method: 'POST' },
        );
        const anyFail = r.probes?.some((p) => !p.passed);
        setProbeResults((prev) => ({ ...prev, [nodeId]: anyFail ? 'fail' : 'pass' }));
        r.probes?.forEach((p) =>
          onTerminalLine(`${p.probe_id}: ${p.passed ? 'pass' : 'fail'}`),
        );
      } catch (e) {
        setProbeResults((prev) => ({ ...prev, [nodeId]: 'fail' }));
        onTerminalLine(`[error] ${e}`);
      }
    },
    [onTerminalLine],
  );

  const watcher = telemetry.watcher;

  return (
    <motion.div
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      className="flex flex-col gap-4 h-full"
    >
      {/* Stats bar */}
      <div className="flex flex-wrap gap-3">
        {[
          { label: 'Health', val: health },
          { label: 'Watcher', val: watcher?.enabled ? `${watcher.events_seen} events` : 'off' },
          { label: 'Probes', val: watcher?.probes_run ?? 0 },
          { label: 'Mode', val: investigating ? 'Investigating' : 'Standby' },
        ].map((s) => (
          <motion.div
            key={s.label}
            whileHover={{ scale: 1.02 }}
            className="glass-panel px-4 py-2 min-w-[100px]"
          >
            <div className="text-[10px] uppercase tracking-wider text-white/40 font-semibold">{s.label}</div>
            <div className="text-sm font-bold text-white/90">{s.val}</div>
          </motion.div>
        ))}
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-[1.2fr_0.8fr] gap-4 flex-1 min-h-0">
        {/* 3D Control plane */}
        <motion.div
          layout
          className="glass-panel p-4 flex flex-col"
        >
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-sm font-semibold flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-accent-cyan" />
              3D Control Plane
            </h2>
            <div className="flex gap-2">
              <button
                type="button"
                className="btn-ghost text-xs py-1.5"
                onClick={() => activeNode && runProbe(activeNode)}
                disabled={!activeNode}
              >
                <Crosshair className="h-3.5 w-3.5 inline mr-1" />
                Probe node
              </button>
              <button
                type="button"
                className="btn-primary text-xs py-1.5"
                onClick={() => onInvestigate(null)}
              >
                <Play className="h-3.5 w-3.5 inline mr-1" />
                Investigate
              </button>
            </div>
          </div>
          <div className="flex-1 min-h-[420px]">
            <OrbitalScene
              probeResults={probeResults}
              activeNode={activeNode}
              investigating={investigating}
              onSelectNode={(id) => {
                setActiveNode(id);
                onTerminalLine(`[select] ${id}`);
              }}
            />
          </div>
        </motion.div>

        {/* Right column */}
        <div className="flex flex-col gap-4 min-h-0">
          <motion.div layout className="glass-panel p-4">
            <h2 className="text-sm font-semibold mb-3">Event Stream</h2>
            <EventStream events={telemetry.watcher_events || []} />
          </motion.div>

          <motion.div layout className="glass-panel p-4 flex-1">
            <h2 className="text-sm font-semibold mb-3">Probe Terminal</h2>
            <ProbeTerminal lines={terminalLines} />
          </motion.div>
        </div>
      </div>

      {/* Fault rail */}
      <motion.div layout className="glass-panel p-4">
        <h2 className="text-sm font-semibold mb-3">Inject & Investigate</h2>
        <div className="flex gap-2 overflow-x-auto pb-1 scrollbar-thin">
          {faults.map((f) => (
            <motion.button
              key={f.id}
              type="button"
              whileHover={{ scale: 1.04, y: -2 }}
              whileTap={{ scale: 0.98 }}
              onClick={() => onInvestigate(f.id)}
              className="shrink-0 rounded-xl border border-white/10 bg-white/5 px-4 py-3 text-left hover:border-accent/50 hover:shadow-glow transition min-w-[130px]"
            >
              <span className="text-lg">{f.icon}</span>
              <div className="text-xs font-semibold mt-1">{f.label}</div>
              <div className="text-[10px] text-white/40">{f.category}</div>
            </motion.button>
          ))}
        </div>
      </motion.div>
    </motion.div>
  );
}
