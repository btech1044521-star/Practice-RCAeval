import { useMemo, useRef, useState } from 'react';
import { Canvas, useFrame } from '@react-three/fiber';
import { Html, Line, OrbitControls } from '@react-three/drei';
import * as THREE from 'three';
import type { Investigation } from '../../lib/api';
import { buildWorkflowTimeline } from '../../lib/workflowTimeline';
import {
  buildWorkflowGraph3D,
  graphBounds,
  kindColor,
  type GraphEdge3D,
  type GraphNode3D,
} from '../../lib/workflowGraph3d';
import ShaderBackdrop from './ShaderBackdrop';

type Props = {
  investigation: Investigation | null;
  investigating: boolean;
  selectedNodeId?: string | null;
  onSelectNode?: (id: string | null) => void;
};

function FlowEdge({ edge, nodeMap }: { edge: GraphEdge3D; nodeMap: Map<string, GraphNode3D> }) {
  const from = nodeMap.get(edge.from);
  const to = nodeMap.get(edge.to);

  const points = useMemo(() => {
    if (!from || !to) return [];
    const a = from.position.clone();
    const b = to.position.clone();
    const mid = a.clone().lerp(b, 0.5);
    if (edge.edgeKind === 'backtrack') {
      mid.y += 2.4;
      mid.z += 1;
      return new THREE.QuadraticBezierCurve3(a, mid, b).getPoints(48);
    }
    mid.y += edge.edgeKind === 'snapshot' ? 0 : 0.35;
    return new THREE.QuadraticBezierCurve3(a, mid, b).getPoints(32);
  }, [from, to, edge.edgeKind]);

  if (!from || !to || points.length === 0) return null;

  const color =
    edge.edgeKind === 'backtrack'
      ? '#a78bfa'
      : edge.edgeKind === 'snapshot'
        ? '#fcd34d'
        : edge.edgeKind === 'branch'
          ? '#6366f1'
          : '#3b475e';

  return (
    <Line
      points={points}
      color={color}
      lineWidth={edge.edgeKind === 'sequential' ? 1.5 : 2.2}
      dashed={edge.edgeKind !== 'sequential'}
      dashSize={0.16}
      gapSize={0.09}
      transparent
      opacity={edge.edgeKind === 'snapshot' ? 0.4 : 0.85}
    />
  );
}

function EventNode({
  node,
  selected,
  investigating,
  onSelect,
}: {
  node: GraphNode3D;
  selected: boolean;
  investigating: boolean;
  onSelect: () => void;
}) {
  const meshRef = useRef<THREE.Mesh>(null);
  const ringRef = useRef<THREE.Mesh>(null);
  const [hovered, setHovered] = useState(false);
  const color = kindColor(node.kind);
  const isSnap = node.kind === 'sla_snapshot';
  const isCore = node.id === 'core:arrival';
  const baseScale = isCore ? 1.15 : isSnap ? 0.5 : 0.7;

  useFrame((state) => {
    if (meshRef.current) {
      const pulse = node.active && investigating ? 1 + Math.sin(state.clock.elapsedTime * 5) * 0.12 : 1;
      const target = baseScale * pulse * (selected || hovered ? 1.25 : 1);
      meshRef.current.scale.setScalar(THREE.MathUtils.lerp(meshRef.current.scale.x, target, 0.2));
      meshRef.current.rotation.y += 0.004;
    }
    if (ringRef.current) {
      ringRef.current.rotation.z = state.clock.elapsedTime * 0.8;
    }
  });

  return (
    <group position={node.position}>
      {(selected || node.active) && (
        <mesh ref={ringRef} rotation={[Math.PI / 2, 0, 0]}>
          <torusGeometry args={[baseScale + 0.35, 0.03, 8, 48]} />
          <meshBasicMaterial color={selected ? '#fbbf24' : color} transparent opacity={0.85} />
        </mesh>
      )}
      <mesh
        ref={meshRef}
        onClick={(e) => {
          e.stopPropagation();
          onSelect();
        }}
        onPointerOver={(e) => {
          e.stopPropagation();
          setHovered(true);
          document.body.style.cursor = 'pointer';
        }}
        onPointerOut={() => {
          setHovered(false);
          document.body.style.cursor = 'auto';
        }}
      >
        {isSnap ? (
          <octahedronGeometry args={[0.34, 0]} />
        ) : isCore ? (
          <icosahedronGeometry args={[0.55, 1]} />
        ) : node.kind === 'resolved' ? (
          <dodecahedronGeometry args={[0.46, 0]} />
        ) : node.kind === 'backtrack' ? (
          <tetrahedronGeometry args={[0.5, 0]} />
        ) : (
          <boxGeometry args={[0.5, 0.5, 0.5]} />
        )}
        <meshStandardMaterial
          color={color}
          emissive={color}
          emissiveIntensity={selected || node.active || hovered ? 0.85 : 0.32}
          metalness={0.8}
          roughness={0.18}
          transparent={node.phase === 'ruled_out'}
          opacity={node.phase === 'ruled_out' ? 0.5 : 1}
        />
      </mesh>

      {(hovered || selected || isCore || isSnap || node.active) && (
        <Html center distanceFactor={11} style={{ pointerEvents: 'none' }} zIndexRange={[20, 0]}>
          <div
            className={`min-w-[96px] max-w-[150px] rounded-lg border px-2 py-1 text-center backdrop-blur-md ${
              selected
                ? 'border-amber-400/60 bg-amber-500/20'
                : 'border-white/12 bg-black/75'
            }`}
          >
            <div className="text-[8px] font-mono text-white/40">{node.elapsed_label}</div>
            <div className="text-[9px] font-semibold leading-tight text-white/90 line-clamp-2">
              {node.title}
            </div>
            {isSnap && (
              <div className="mt-0.5 text-[7px] text-amber-300/80">SLA {node.sla_remaining_label}</div>
            )}
          </div>
        </Html>
      )}
    </group>
  );
}

function SlaRing({ pct }: { pct: number }) {
  const full = useMemo(() => {
    const c = new THREE.EllipseCurve(0, 0, 5, 5, 0, Math.PI * 2, false, 0);
    return c.getPoints(96).map((p) => new THREE.Vector3(p.x, -3, p.y));
  }, []);
  const used = useMemo(() => {
    const c = new THREE.EllipseCurve(0, 0, 5, 5, 0, Math.PI * 2 * Math.min(pct / 100, 1), false, 0);
    return c.getPoints(96).map((p) => new THREE.Vector3(p.x, -3, p.y));
  }, [pct]);

  return (
    <>
      <Line points={full} color="#1e293b" lineWidth={3} transparent opacity={0.5} />
      {used.length > 1 && (
        <Line points={used} color={pct > 90 ? '#ef4444' : pct > 70 ? '#f59e0b' : '#22d3ee'} lineWidth={4} />
      )}
    </>
  );
}

function SceneContent({ investigation, investigating, selectedNodeId, onSelectNode }: Props) {
  const workflow = useMemo(() => buildWorkflowTimeline(investigation), [investigation]);
  const activeId = useMemo(() => {
    if (!investigating || !workflow?.events.length) return null;
    return workflow.events[workflow.events.length - 1]?.id ?? null;
  }, [investigating, workflow]);

  const layout = useMemo(
    () => (workflow ? buildWorkflowGraph3D(workflow, activeId) : null),
    [workflow, activeId],
  );

  const nodeMap = useMemo(() => {
    const m = new Map<string, GraphNode3D>();
    layout?.nodes.forEach((n) => m.set(n.id, n));
    return m;
  }, [layout]);

  const bounds = useMemo(() => graphBounds(layout?.nodes || []), [layout]);
  const breach = layout ? Math.max(0, (layout.sla.pct_used - 70) / 30) : 0;
  const activity = investigating ? 0.85 : 0.4;

  return (
    <>
      <ShaderBackdrop breach={breach} activity={activity} />
      <ambientLight intensity={0.4} />
      <pointLight position={[12, 9, 10]} intensity={1.4} color="#818cf8" />
      <pointLight position={[-10, 4, -8]} intensity={0.7} color="#22d3ee" />

      {layout && (
        <>
          <SlaRing pct={layout.sla.pct_used} />
          {layout.edges.map((e) => (
            <FlowEdge key={e.id} edge={e} nodeMap={nodeMap} />
          ))}
          {layout.nodes.map((node) => (
            <EventNode
              key={node.id}
              node={{ ...node, active: node.active || node.id === activeId }}
              selected={
                selectedNodeId != null &&
                (selectedNodeId === node.hypothesis_id || selectedNodeId === node.id)
              }
              investigating={investigating}
              onSelect={() => {
                const target = node.hypothesis_id || node.id;
                onSelectNode?.(selectedNodeId === target ? null : target);
              }}
            />
          ))}
          <OrbitControls
            target={bounds.center}
            enablePan
            minDistance={bounds.span * 0.3}
            maxDistance={bounds.span * 2}
            maxPolarAngle={Math.PI / 1.7}
            minPolarAngle={Math.PI / 9}
          />
        </>
      )}
    </>
  );
}

const LEGEND = [
  'incident_arrival',
  'branch_fork',
  'health_check',
  'hypothesis_close',
  'backtrack',
  'sla_snapshot',
  'resolved',
] as const;

export default function SlaWorkflowGraph3D(props: Props) {
  const workflow = buildWorkflowTimeline(props.investigation);

  if (!workflow) {
    return (
      <div className="flex h-full min-h-[320px] flex-col items-center justify-center gap-2 text-xs text-white/35">
        <span>3D SLA workflow appears when an investigation starts</span>
        <span className="text-[10px] text-white/25">
          arrival · snapshots · branches · backtrack · resolve
        </span>
      </div>
    );
  }

  const { sla } = workflow;
  const pct = sla.pct_used;

  return (
    <div className="flex h-full min-h-[320px] flex-col gap-2">
      <div className="shrink-0 rounded-lg border border-white/10 bg-black/40 px-3 py-2">
        <div className="mb-1.5 flex items-center justify-between text-[10px]">
          <span className="text-white/50">Incident SLA · {sla.budget_minutes}m budget</span>
          <span className={sla.breached ? 'font-semibold text-red-400' : 'text-cyan-400/90'}>
            {sla.breached
              ? 'SLA BREACHED'
              : `${Math.round(sla.remaining_sec / 60)}m left · ${workflow.events.length} events · ${workflow.snapshots.length} snapshots`}
          </span>
        </div>
        <div className="h-1.5 overflow-hidden rounded-full bg-white/10">
          <div
            className={`h-full rounded-full transition-all ${
              pct > 90 ? 'bg-red-500' : pct > 70 ? 'bg-amber-500' : 'bg-cyan-500'
            }`}
            style={{ width: `${pct}%` }}
          />
        </div>
      </div>

      <div className="min-h-[260px] flex-1 overflow-hidden rounded-xl border border-white/5 bg-black/60">
        <Canvas
          camera={{ position: [0, 6, 15], fov: 42 }}
          dpr={[1, 2]}
          gl={{ antialias: true, alpha: false }}
          onPointerMissed={() => props.onSelectNode?.(null)}
        >
          <fog attach="fog" args={['#0a0a0f', 22, 50]} />
          <SceneContent {...props} />
        </Canvas>
      </div>

      <div className="flex shrink-0 gap-1.5 overflow-x-auto pb-0.5">
        {LEGEND.map((k) => (
          <span
            key={k}
            className="flex shrink-0 items-center gap-1 rounded-md border border-white/8 px-1.5 py-0.5 text-[8px] text-white/45"
          >
            <span className="h-2 w-2 rounded-full" style={{ background: kindColor(k) }} />
            {k.replace(/_/g, ' ')}
          </span>
        ))}
      </div>
    </div>
  );
}
