import { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { api, type NetworkDiagram, type NetworkHop } from '../../lib/api';

const LAYOUT: Record<string, { x: number; y: number }> = {
  client: { x: 8, y: 50 },
  frontend: { x: 24, y: 50 },
  checkoutservice: { x: 42, y: 50 },
  cartservice: { x: 62, y: 32 },
  paymentservice: { x: 62, y: 68 },
  redis: { x: 84, y: 32 },
  postgres: { x: 84, y: 68 },
};

const EDGES: [string, string][] = [
  ['client', 'frontend'],
  ['frontend', 'checkoutservice'],
  ['checkoutservice', 'cartservice'],
  ['checkoutservice', 'paymentservice'],
  ['cartservice', 'redis'],
  ['paymentservice', 'postgres'],
];

function nodeColor(hop: NetworkHop | undefined): string {
  if (!hop) return 'border-white/20 bg-white/5';
  if (hop.state === 'down') return 'border-red-500/60 bg-red-500/15 shadow-[0_0_20px_rgba(248,113,113,0.2)]';
  if (hop.state === 'up') return 'border-emerald-500/50 bg-emerald-500/10';
  return 'border-amber-500/40 bg-amber-500/10';
}

function statusDot(hop: NetworkHop | undefined): string {
  if (!hop || hop.state === 'unknown') return 'bg-amber-400';
  return hop.state === 'up' ? 'bg-emerald-400' : 'bg-red-400';
}

export default function BlastRadiusMap({
  highlightId,
  onSelectNode,
}: {
  highlightId?: string | null;
  onSelectNode?: (id: string) => void;
}) {
  const [network, setNetwork] = useState<NetworkDiagram | null>(null);

  useEffect(() => {
    const load = () =>
      api<NetworkDiagram>('/api/harness/network')
        .then(setNetwork)
        .catch(() => {});
    load();
    const iv = setInterval(load, 8000);
    return () => clearInterval(iv);
  }, []);

  const hopMap = Object.fromEntries((network?.hops || []).map((h) => [h.id, h]));

  return (
    <div className="relative w-full aspect-[2/1] min-h-[220px] rounded-xl bg-black/30 border border-white/5 overflow-hidden">
      <svg className="absolute inset-0 w-full h-full" viewBox="0 0 100 100" preserveAspectRatio="none">
        {EDGES.map(([from, to]) => {
          const a = LAYOUT[from];
          const b = LAYOUT[to];
          if (!a || !b) return null;
          const fromHop = hopMap[from];
          const toHop = hopMap[to];
          const broken = fromHop?.state === 'down' || toHop?.state === 'down';
          return (
            <motion.line
              key={`${from}-${to}`}
              x1={a.x}
              y1={a.y}
              x2={b.x}
              y2={b.y}
              stroke={broken ? '#f87171' : 'rgba(99,102,241,0.35)'}
              strokeWidth={broken ? 0.35 : 0.2}
              strokeDasharray={broken ? '1 0.8' : undefined}
              initial={{ pathLength: 0, opacity: 0 }}
              animate={{ pathLength: 1, opacity: 1 }}
              transition={{ duration: 0.8 }}
            />
          );
        })}
      </svg>

      {Object.entries(LAYOUT).map(([id, pos]) => {
        const hop = hopMap[id];
        const isHighlight = highlightId === id || network?.broken_hop === id;
        return (
          <motion.button
            key={id}
            type="button"
            initial={{ scale: 0.8, opacity: 0 }}
            animate={{ scale: isHighlight ? 1.05 : 1, opacity: 1 }}
            whileHover={{ scale: 1.06 }}
            onClick={() => onSelectNode?.(id)}
            className={`absolute -translate-x-1/2 -translate-y-1/2 rounded-xl border px-3 py-2 text-left transition min-w-[88px] ${nodeColor(hop)} ${
              isHighlight ? 'ring-2 ring-accent/50' : ''
            }`}
            style={{ left: `${pos.x}%`, top: `${pos.y}%` }}
          >
            <div className="flex items-center gap-1.5">
              <span className={`h-2 w-2 rounded-full shrink-0 ${statusDot(hop)}`} />
              <span className="text-[11px] font-semibold text-white/90 truncate">
                {hop?.label || id}
              </span>
            </div>
            {hop?.probe?.latency_ms != null && (
              <div className="text-[9px] text-white/40 mt-0.5 font-mono">
                {hop.probe.latency_ms}ms
              </div>
            )}
            {hop?.type === 'datastore' && (
              <div className="text-[9px] text-white/35 mt-0.5">datastore</div>
            )}
          </motion.button>
        );
      })}

      <div className="absolute bottom-2 left-3 flex gap-3 text-[10px] text-white/40">
        <span className="flex items-center gap-1">
          <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" /> healthy
        </span>
        <span className="flex items-center gap-1">
          <span className="h-1.5 w-1.5 rounded-full bg-red-400" /> degraded
        </span>
        {!network?.path_healthy && network?.broken_hop && (
          <span className="text-red-400/80 font-medium">
            blast radius: {network.broken_hop}
          </span>
        )}
      </div>
    </div>
  );
}
