import * as THREE from 'three';
import type { SlaSnapshot, WorkflowEventKind, WorkflowTimeline } from './workflowTimeline';

export type GraphNode3D = {
  id: string;
  kind: WorkflowEventKind | 'sla_snapshot';
  title: string;
  detail?: string;
  position: THREE.Vector3;
  elapsed_label: string;
  sla_pct_used: number;
  sla_remaining_label: string;
  active: boolean;
  phase?: string;
  hypothesis_id?: string | null;
  passed?: boolean | null;
};

export type GraphEdge3D = {
  id: string;
  from: string;
  to: string;
  edgeKind: 'sequential' | 'branch' | 'backtrack' | 'snapshot';
};

const KIND_Y: Partial<Record<WorkflowEventKind | 'sla_snapshot', number>> = {
  incident_arrival: 0,
  decision: 0.4,
  branch_fork: 0.8,
  hypothesis_open: -0.3,
  health_check: -0.6,
  hypothesis_close: 0.2,
  backtrack: 1.2,
  orphan_close: -1,
  resolved: 0,
  sla_snapshot: 2.2,
};

const KIND_COLOR: Record<string, string> = {
  incident_arrival: '#fbbf24',
  decision: '#e879f9',
  branch_fork: '#818cf8',
  hypothesis_open: '#22d3ee',
  health_check: '#06b6d4',
  hypothesis_close: '#34d399',
  backtrack: '#a78bfa',
  orphan_close: '#94a3b8',
  resolved: '#4ade80',
  sla_snapshot: '#fcd34d',
};

export function kindColor(kind: string): string {
  return KIND_COLOR[kind] || '#64748b';
}

/** Spatial layout for 3D SLA workflow graph */
export function buildWorkflowGraph3D(
  workflow: WorkflowTimeline,
  activeEventId?: string | null,
): { nodes: GraphNode3D[]; edges: GraphEdge3D[]; sla: WorkflowTimeline['sla'] } {
  const nodes: GraphNode3D[] = [];
  const edges: GraphEdge3D[] = [];
  const laneByHyp = new Map<string, number>();
  let laneCounter = 0;
  let lastMainId = 'core:arrival';
  let branchAnchorId: string | null = null;

  const corePos = new THREE.Vector3(0, 0, 0);
  nodes.push({
    id: 'core:arrival',
    kind: 'incident_arrival',
    title: 'Incident SLA start',
    detail: 'T+0',
    position: corePos.clone(),
    elapsed_label: '0s',
    sla_pct_used: 0,
    sla_remaining_label: `${workflow.sla.budget_minutes}m`,
    active: false,
    phase: 'intake',
  });

  workflow.events.forEach((event, i) => {
    if (event.kind === 'incident_arrival') return;

    const lane =
      (event.hypothesis_id && laneByHyp.get(event.hypothesis_id)) ??
      (event.spawned?.length ? laneCounter++ : Math.floor(laneCounter / 2));

    if (event.hypothesis_id && !laneByHyp.has(event.hypothesis_id)) {
      laneByHyp.set(event.hypothesis_id, lane);
    }
    event.spawned?.forEach((sid, si) => {
      if (!laneByHyp.has(sid)) laneByHyp.set(sid, lane + si + 1);
    });

    const x = 2.2 + i * 1.85;
    const y = (lane - 1) * 1.15 + (KIND_Y[event.kind] ?? 0);
    const z = Math.sin(i * 0.55) * 0.65 + (event.kind === 'backtrack' ? 0.8 : 0);

    nodes.push({
      id: event.id,
      kind: event.kind,
      title: event.title,
      detail: event.detail,
      position: new THREE.Vector3(x, y, z),
      elapsed_label: event.elapsed_label,
      sla_pct_used: event.sla_pct_used,
      sla_remaining_label: event.sla_remaining_label,
      active: activeEventId === event.id,
      phase: event.phase,
      hypothesis_id: event.hypothesis_id,
      passed: event.passed,
    });

    if (event.kind === 'branch_fork') {
      branchAnchorId = event.id;
      edges.push({
        id: `e:${lastMainId}:${event.id}`,
        from: lastMainId,
        to: event.id,
        edgeKind: 'branch',
      });
      event.spawned?.forEach((sid) => {
        const child = workflow.events.find((e) => e.hypothesis_id === sid && e.kind === 'hypothesis_open');
        if (child) {
          edges.push({
            id: `e:${event.id}:${child.id}`,
            from: event.id,
            to: child.id,
            edgeKind: 'branch',
          });
        }
      });
    } else if (event.kind === 'backtrack') {
      const parent = branchAnchorId || lastMainId;
      edges.push({
        id: `e:${event.id}:bt`,
        from: event.id,
        to: parent,
        edgeKind: 'backtrack',
      });
    } else {
      edges.push({
        id: `e:${lastMainId}:${event.id}`,
        from: lastMainId,
        to: event.id,
        edgeKind: event.kind === 'hypothesis_open' ? 'branch' : 'sequential',
      });
    }

    if (event.kind !== 'branch_fork') lastMainId = event.id;
  });

  // SLA snapshot satellites
  workflow.snapshots.forEach((snap, si) => {
    const anchor =
      nodes.find((n) => n.elapsed_label === snap.elapsed_label && n.kind !== 'sla_snapshot') ||
      nodes[Math.min(si + 1, nodes.length - 1)];
    const pos = anchor.position.clone().add(new THREE.Vector3(0, 1.8, 1.4 + si * 0.15));
    const snapId = `snap:${snap.id}`;
    nodes.push({
      id: snapId,
      kind: 'sla_snapshot',
      title: snap.label,
      detail: snap.stats ? `${snap.stats.open} open · ${snap.stats.failed} fail` : snap.trigger,
      position: pos,
      elapsed_label: snap.elapsed_label,
      sla_pct_used: snap.sla_pct_used,
      sla_remaining_label: snap.sla_remaining_label,
      active: false,
    });
    edges.push({
      id: `e:${snapId}:${anchor.id}`,
      from: snapId,
      to: anchor.id,
      edgeKind: 'snapshot',
    });
  });

  return { nodes, edges, sla: workflow.sla };
}

export function graphBounds(nodes: GraphNode3D[]): { center: THREE.Vector3; span: number } {
  if (!nodes.length) return { center: new THREE.Vector3(), span: 12 };
  const box = new THREE.Box3();
  nodes.forEach((n) => box.expandByPoint(n.position));
  const center = new THREE.Vector3();
  box.getCenter(center);
  const size = new THREE.Vector3();
  box.getSize(size);
  return { center, span: Math.max(size.x, size.y, size.z, 8) + 6 };
}
