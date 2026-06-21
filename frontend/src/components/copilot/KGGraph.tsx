import { useMemo } from 'react';
import { GitBranch } from 'lucide-react';
import type { KGGraph as KGGraphType, InvestigationStep, KGNode } from '../../lib/api';

type Props = {
  graph: KGGraphType | null;
  steps: InvestigationStep[];
  activeNodeId?: string | null;
  selectedNodeId?: string | null;
  onSelectNode?: (nodeId: string | null) => void;
};

type LayoutNode = KGNode & { x: number; y: number; depth: number };
type LayoutEdge = {
  from: { x: number; y: number };
  to: { x: number; y: number };
  relation: string;
};

const TIER_Y: Record<string, number> = {
  symptom: 36,
  service: 120,
  infrastructure: 210,
  probe: 280,
};

const TYPE_COLOR: Record<string, string> = {
  symptom: '#22d3ee',
  service: '#818cf8',
  infrastructure: '#f59e0b',
  probe: '#64748b',
};

const STATE_STYLE: Record<string, { fill: string; ring: string; opacity: number }> = {
  frontier: { fill: '#0e7490', ring: '#22d3ee', opacity: 1 },
  active: { fill: '#06b6d4', ring: '#67e8f9', opacity: 1 },
  pass: { fill: '#059669', ring: '#34d399', opacity: 1 },
  fail: { fill: '#dc2626', ring: '#f87171', opacity: 1 },
  info: { fill: '#475569', ring: '#94a3b8', opacity: 0.85 },
  unvisited: { fill: '#1e293b', ring: '#334155', opacity: 0.45 },
};

const NODE_R = 19;
const ROW_H = 108;
const COL_W = 104;

function isInvestigationGraph(graph: KGGraphType): boolean {
  return (
    graph.source === 'neo4j_investigation' ||
    graph.source === 'live_progress' ||
    Boolean(graph.hypotheses?.length) ||
    graph.nodes.some((n) => Boolean(n.state))
  );
}

function dedupeNodes(raw: KGNode[]): KGNode[] {
  const map = new Map<string, KGNode>();
  raw.forEach((n) => {
    if (n.id) map.set(n.id, { ...map.get(n.id), ...n });
  });
  return Array.from(map.values());
}

/** Reingold-Tilford style: parent centered over children, no overlapping subtrees. */
function layoutInvestigationTree(graph: KGGraphType) {
  const rawNodes = graph.nodes?.length ? graph.nodes : graph.hypotheses || [];
  const nodes = dedupeNodes(rawNodes);
  const nodeIds = new Set(nodes.map((n) => n.id));

  const treeEdges = (graph.edges || []).filter(
    (e) => (e.relation === 'spawned' || !e.relation) && nodeIds.has(e.from) && nodeIds.has(e.to),
  );

  const children = new Map<string, string[]>();
  const parentOf = new Map<string, string>();
  treeEdges.forEach((e) => {
    children.set(e.from, [...(children.get(e.from) || []), e.to]);
    parentOf.set(e.to, e.from);
  });

  const roots = nodes.filter((n) => !parentOf.has(n.id)).map((n) => n.id);
  if (!roots.length && nodes.length) roots.push(nodes[0].id);

  const widthCache = new Map<string, number>();

  function subtreeWidth(id: string): number {
    if (widthCache.has(id)) return widthCache.get(id)!;
    const kids = children.get(id) || [];
    const w = kids.length ? kids.reduce((s, k) => s + subtreeWidth(k), 0) : 1;
    widthCache.set(id, w);
    return w;
  }

  roots.forEach(subtreeWidth);

  const posMap: Record<string, { x: number; y: number; depth: number }> = {};

  function assign(id: string, depth: number, left: number): number {
    const kids = children.get(id) || [];
    if (!kids.length) {
      const x = (left + 0.5) * COL_W + 48;
      posMap[id] = { x, y: 44 + depth * ROW_H, depth };
      return left + 1;
    }
    let cursor = left;
    const childCenters: number[] = [];
    for (const kid of kids) {
      cursor = assign(kid, depth + 1, cursor);
      childCenters.push(posMap[kid].x);
    }
    const x = (childCenters[0] + childCenters[childCenters.length - 1]) / 2;
    posMap[id] = { x, y: 44 + depth * ROW_H, depth };
    return cursor;
  }

  let cursor = 0;
  roots.forEach((root) => {
    cursor = assign(root, 0, cursor);
    cursor += 0.35;
  });

  nodes.forEach((n) => {
    if (!posMap[n.id]) {
      posMap[n.id] = { x: 48 + cursor * COL_W, y: 44, depth: 0 };
      cursor += 1;
    }
  });

  const positioned: LayoutNode[] = nodes.map((n) => ({ ...n, ...posMap[n.id] }));
  const totalW = Math.max(420, cursor * COL_W + 96);
  const maxDepth = Math.max(0, ...positioned.map((n) => n.depth));
  const totalH = Math.max(300, 72 + (maxDepth + 1) * ROW_H);

  const edges: LayoutEdge[] = treeEdges
    .map((e) => {
      const a = posMap[e.from];
      const b = posMap[e.to];
      if (!a || !b) return null;
      return { from: a, to: b, relation: 'spawned' };
    })
    .filter(Boolean) as LayoutEdge[];

  return { nodes: positioned, edges, w: totalW, h: totalH };
}

function edgePath(from: { x: number; y: number }, to: { x: number; y: number }): string {
  const y1 = from.y + NODE_R;
  const y2 = to.y - NODE_R;
  const mid = (y1 + y2) / 2;
  return `M ${from.x} ${y1} C ${from.x} ${mid}, ${to.x} ${mid}, ${to.x} ${y2}`;
}

function layoutCanonicalTier(graph: KGGraphType) {
  const tiers: Record<string, KGNode[]> = {};
  graph.nodes.forEach((n) => {
    const t = n.type || 'infrastructure';
    (tiers[t] ||= []).push(n);
  });
  Object.values(tiers).forEach((arr) =>
    arr.sort((a, b) => (a.component || '').localeCompare(b.component || '')),
  );

  const positioned = graph.nodes.map((n) => {
    const tier = n.type || 'infrastructure';
    const group = tiers[tier] || [n];
    const idx = group.indexOf(n);
    const count = group.length;
    const w = 520;
    const x = ((idx + 1) / (count + 1)) * w;
    const y = TIER_Y[tier] ?? 240;
    return { ...n, x, y, depth: 0 };
  });

  const posMap = Object.fromEntries(positioned.map((n) => [n.id, n]));
  const edges = (graph.edges || [])
    .filter((e) => e.relation !== 'spawned' && e.relation !== 'targets')
    .map((e) => {
      const a = posMap[e.from];
      const b = posMap[e.to];
      if (!a || !b) return null;
      return { from: a, to: b, relation: e.relation || 'depends' };
    })
    .filter(Boolean) as LayoutEdge[];

  return { nodes: positioned as LayoutNode[], edges, w: 520, h: 320 };
}

function nodeStateFromSteps(
  id: string,
  steps: InvestigationStep[],
  activeNodeId?: string | null,
): { fill: string; ring: string; opacity: number } {
  if (activeNodeId === id) return STATE_STYLE.active;
  const step = [...steps].reverse().find((s) => (s.hypothesis_id || s.node_id) === id);
  if (!step) return STATE_STYLE.unvisited;
  if (step.state === 'closed_failed' || step.passed === false) return STATE_STYLE.fail;
  if (step.state === 'closed_healthy' || step.state === 'closed_expand' || step.passed === true) {
    return STATE_STYLE.pass;
  }
  if (step.action === 'spawn' || step.action === 'think') return STATE_STYLE.frontier;
  return { fill: '#334155', ring: '#64748b', opacity: 0.85 };
}

export default function KGGraph({ graph, steps, activeNodeId, selectedNodeId, onSelectNode }: Props) {
  const layout = useMemo(() => {
    if (!graph?.nodes?.length && !graph?.hypotheses?.length) {
      return { nodes: [], edges: [], w: 520, h: 320, mode: 'empty' as const };
    }
    if (isInvestigationGraph(graph)) {
      return { ...layoutInvestigationTree(graph), mode: 'investigation' as const };
    }
    return { ...layoutCanonicalTier(graph), mode: 'canonical' as const };
  }, [graph]);

  if (!graph) {
    return (
      <div className="flex h-full min-h-[280px] flex-col items-center justify-center gap-2 text-xs text-white/35">
        <GitBranch className="h-8 w-8 text-white/15" />
        <span>Start an investigation to see the hypothesis tree</span>
        <span className="text-[10px] text-white/25">symptom → services → infra (connected parent→child)</span>
      </div>
    );
  }

  const stats = graph.stats;
  const edgeCount = layout.edges.length;

  return (
    <div className="relative h-full min-h-[280px]">
      <div className="mb-2 flex flex-wrap gap-2 text-[10px] text-white/40">
        {layout.mode === 'investigation' ? (
          <>
            <span className="flex items-center gap-1">
              <span className="h-2 w-2 rounded-full bg-cyan-400" /> open
            </span>
            <span className="flex items-center gap-1">
              <span className="h-2 w-2 rounded-full bg-emerald-500" /> ruled out
            </span>
            <span className="flex items-center gap-1">
              <span className="h-2 w-2 rounded-full bg-red-500" /> confirmed fault
            </span>
            {stats && (
              <span className="ml-auto text-white/30">
                {stats.total} nodes · {edgeCount} parent→child · {stats.open} open
              </span>
            )}
          </>
        ) : (
          <>
            <span className="flex items-center gap-1">
              <span className="h-2 w-2 rounded-full bg-cyan-400" /> active
            </span>
            <span className="flex items-center gap-1">
              <span className="h-2 w-2 rounded-full bg-emerald-500" /> probed OK
            </span>
            <span className="flex items-center gap-1">
              <span className="h-2 w-2 rounded-full bg-red-500" /> failed
            </span>
          </>
        )}
      </div>
      <svg viewBox={`0 0 ${layout.w} ${layout.h}`} className="w-full h-auto min-h-[280px]">
        <defs>
          <marker id="tree-arrow" markerWidth="8" markerHeight="8" refX="6" refY="4" orient="auto">
            <path d="M0,0 L8,4 L0,8 Z" fill="rgba(34,211,238,0.55)" />
          </marker>
        </defs>

        {/* Edges behind nodes */}
        {layout.edges.map((e, i) => (
          <path
            key={i}
            d={edgePath(e.from, e.to)}
            fill="none"
            stroke={e.relation === 'spawned' ? 'rgba(34,211,238,0.45)' : 'rgba(255,255,255,0.15)'}
            strokeWidth={e.relation === 'spawned' ? 2 : 1}
            markerEnd="url(#tree-arrow)"
          />
        ))}

        {layout.nodes.map((n) => {
          const isSelected = selectedNodeId === n.id;
          const isActive = activeNodeId === n.id;
          const st =
            layout.mode === 'investigation' && n.visit_state
              ? STATE_STYLE[n.visit_state] || STATE_STYLE.unvisited
              : nodeStateFromSteps(n.id, steps, isActive ? n.id : activeNodeId);
          const color = TYPE_COLOR[n.type || 'infrastructure'] || '#64748b';
          const rawTitle = n.label || n.kg_node_id || n.id;
          const title = rawTitle.length > 24 ? `${rawTitle.slice(0, 23)}…` : rawTitle;
          const isRoot = layout.mode === 'investigation' && n.depth === 0;
          const ring = isSelected ? '#fbbf24' : isActive ? st.ring : st.ring;

          return (
            <g
              key={n.id}
              opacity={st.opacity}
              className={onSelectNode ? 'cursor-pointer' : undefined}
              onClick={() => onSelectNode?.(isSelected ? null : n.id)}
              role={onSelectNode ? 'button' : undefined}
              aria-label={title}
            >
              {(isRoot || isSelected) && (
                <circle
                  cx={n.x}
                  cy={n.y}
                  r={NODE_R + 6}
                  fill="none"
                  stroke={isSelected ? 'rgba(251,191,36,0.5)' : 'rgba(34,211,238,0.2)'}
                  strokeWidth={isSelected ? 2 : 1}
                  strokeDasharray={isSelected ? undefined : '3 2'}
                />
              )}
              <circle cx={n.x} cy={n.y} r={NODE_R + 8} fill="transparent" />
              <circle cx={n.x} cy={n.y} r={NODE_R} fill={st.fill} stroke={ring} strokeWidth={isSelected ? 3.5 : 2.5} />
              <circle cx={n.x} cy={n.y} r={NODE_R + 4} fill="none" stroke={color} strokeWidth={1} opacity={0.35} />
              <text x={n.x} y={n.y + 4} textAnchor="middle" fill="white" fontSize={10} fontWeight="bold" opacity={0.95}>
                {n.state === 'open' ? '?' : n.state === 'closed_failed' ? '✕' : n.state === 'closed_healthy' ? '✓' : '·'}
              </text>
              <text
                x={n.x}
                y={n.y + NODE_R + 16}
                textAnchor="middle"
                fill="rgba(255,255,255,0.82)"
                fontSize={10}
                fontWeight={isSelected || isActive ? 700 : 500}
              >
                {title}
              </text>
              {n.component && (
                <text x={n.x} y={n.y + NODE_R + 28} textAnchor="middle" fill="rgba(255,255,255,0.4)" fontSize={8.5} fontFamily="ui-monospace, monospace">
                  {n.component}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      <p className="mt-2 text-[10px] text-white/30 leading-relaxed">
        {layout.mode === 'investigation'
          ? 'Click a node for hypothesis details, command output, and verdict.'
          : `${graph.source === 'neo4j' ? 'Neo4j' : 'In-memory'} canonical KG — symptom → services → infra.`}
      </p>
    </div>
  );
}
