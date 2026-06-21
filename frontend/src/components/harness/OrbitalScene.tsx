import { useRef, useMemo } from 'react';
import { Canvas, useFrame } from '@react-three/fiber';
import { OrbitControls, Html, Float, Stars, MeshDistortMaterial, Line } from '@react-three/drei';
import * as THREE from 'three';
import { PROBE_NODES, RING_RADIUS } from '../../lib/api';

export type NodeStatus = 'idle' | 'pass' | 'fail' | 'probe' | 'active';

type Props = {
  probeResults: Record<string, NodeStatus>;
  activeNode: string | null;
  investigating: boolean;
  onSelectNode: (id: string) => void;
};

const STATUS_COLOR: Record<NodeStatus, string> = {
  idle: '#64748b',
  pass: '#34d399',
  fail: '#f87171',
  probe: '#22d3ee',
  active: '#818cf8',
};

function nodePosition(index: number, total: number, ring: string): THREE.Vector3 {
  const r = RING_RADIUS[ring] || 3;
  const angle = (index / total) * Math.PI * 2 - Math.PI / 2;
  return new THREE.Vector3(Math.cos(angle) * r, 0, Math.sin(angle) * r);
}

function AnimatedPath({
  end,
  status,
}: {
  end: THREE.Vector3;
  status: NodeStatus;
  investigating: boolean;
}) {
  const color = STATUS_COLOR[status];

  const points = useMemo(() => {
    const start = new THREE.Vector3(0, 0, 0);
    const mid = new THREE.Vector3(
      (start.x + end.x) / 2,
      0.8 + end.length() * 0.08,
      (start.z + end.z) / 2,
    );
    const c = new THREE.CatmullRomCurve3([start, mid, end]);
    return c.getPoints(64);
  }, [end]);

  return (
    <Line
      points={points}
      color={color}
      lineWidth={status === 'idle' ? 1 : 2}
      dashed
      dashSize={0.12}
      gapSize={0.06}
      transparent
      opacity={status === 'idle' ? 0.2 : 0.9}
    />
  );
}

function ProbeNodeMesh({
  node,
  position,
  status,
  active,
  onClick,
}: {
  node: (typeof PROBE_NODES)[0];
  position: THREE.Vector3;
  status: NodeStatus;
  active: boolean;
  onClick: () => void;
}) {
  const meshRef = useRef<THREE.Mesh>(null);
  const color = STATUS_COLOR[active ? 'active' : status];

  useFrame((state) => {
    if (!meshRef.current) return;
    if (status === 'probe') {
      meshRef.current.scale.setScalar(1 + Math.sin(state.clock.elapsedTime * 4) * 0.08);
    } else {
      meshRef.current.scale.setScalar(active ? 1.15 : 1);
    }
  });

  return (
    <group position={position}>
      <Float speed={2} rotationIntensity={0.1} floatIntensity={0.4}>
        <mesh ref={meshRef} onClick={(e) => { e.stopPropagation(); onClick(); }}>
          <boxGeometry args={[0.45, 0.45, 0.45]} />
          <meshStandardMaterial
            color={color}
            emissive={color}
            emissiveIntensity={active || status !== 'idle' ? 0.6 : 0.15}
            metalness={0.8}
            roughness={0.2}
          />
        </mesh>
      </Float>
      <Html
        center
        distanceFactor={8}
        style={{ pointerEvents: 'none', userSelect: 'none' }}
      >
        <div
          className={`rounded-lg border px-2 py-1 text-center backdrop-blur-md transition ${
            active ? 'border-accent-glow bg-accent/30' : 'border-white/10 bg-black/60'
          }`}
        >
          <div className="text-sm">{node.icon}</div>
          <div className="text-[9px] font-semibold text-white/80 whitespace-nowrap">{node.label}</div>
        </div>
      </Html>
    </group>
  );
}

function CoreAgent({ investigating }: { investigating: boolean }) {
  const ref = useRef<THREE.Mesh>(null);
  useFrame((state) => {
    if (ref.current) ref.current.rotation.y = state.clock.elapsedTime * 0.3;
  });

  return (
    <Float speed={1.5} floatIntensity={0.3}>
      <mesh ref={ref}>
        <icosahedronGeometry args={[0.7, 1]} />
        <MeshDistortMaterial
          color={investigating ? '#22d3ee' : '#6366f1'}
          emissive={investigating ? '#22d3ee' : '#6366f1'}
          emissiveIntensity={0.5}
          distort={investigating ? 0.35 : 0.2}
          speed={2}
          roughness={0.1}
          metalness={0.9}
        />
      </mesh>
      <Html center distanceFactor={6}>
        <div className="text-center pointer-events-none">
          <div className="text-xs font-bold text-white">RCA Harness</div>
          <div className="text-[9px] text-accent-cyan">SLM · KG Router</div>
        </div>
      </Html>
    </Float>
  );
}

function OrbitalRings() {
  const radii = Object.values(RING_RADIUS) as number[];
  return (
    <>
      {radii.map((r, i) => (
        <mesh key={`ring-${r}`} rotation={[-Math.PI / 2, 0, 0]} position={[0, -0.05, 0]}>
          <ringGeometry args={[r - 0.02, r + 0.02, 128]} />
          <meshBasicMaterial
            color="#6366f1"
            transparent
            opacity={0.08 + i * 0.02}
            side={THREE.DoubleSide}
          />
        </mesh>
      ))}
    </>
  );
}

function SceneContent({ probeResults, activeNode, investigating, onSelectNode }: Props) {
  const positions = useMemo(
    () =>
      PROBE_NODES.map((node, i: number) => ({
        node,
        pos: nodePosition(i, PROBE_NODES.length, node.ring),
      })),
    [],
  );

  return (
    <>
      <ambientLight intensity={0.4} />
      <pointLight position={[10, 10, 10]} intensity={1.2} color="#818cf8" />
      <pointLight position={[-8, 4, -6]} intensity={0.6} color="#22d3ee" />
      <Stars radius={80} depth={40} count={1200} factor={3} fade speed={0.5} />

      <OrbitalRings />
      <CoreAgent investigating={investigating} />

      {positions.map(({ node, pos }) => (
        <AnimatedPath
          key={`path-${node.id}`}
          end={pos}
          status={probeResults[node.id] || 'idle'}
          investigating={false}
        />
      ))}

      {positions.map(({ node, pos }) => (
        <ProbeNodeMesh
          key={node.id}
          node={node}
          position={pos}
          status={probeResults[node.id] || 'idle'}
          active={activeNode === node.id}
          onClick={() => onSelectNode(node.id)}
        />
      ))}

      <OrbitControls
        enablePan={false}
        minDistance={6}
        maxDistance={14}
        maxPolarAngle={Math.PI / 2.1}
        minPolarAngle={Math.PI / 6}
      />
    </>
  );
}

export default function OrbitalScene(props: Props) {
  return (
    <div className="h-full w-full min-h-[420px] rounded-2xl overflow-hidden bg-gradient-to-b from-surface-raised to-surface">
      <Canvas camera={{ position: [0, 5.5, 8], fov: 45 }} dpr={[1, 2]} gl={{ antialias: true, alpha: true }}>
        <fog attach="fog" args={['#0a0a0f', 12, 28]} />
        <SceneContent {...props} />
      </Canvas>
    </div>
  );
}
