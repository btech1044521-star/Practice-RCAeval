import { useMemo, useRef } from 'react';
import { useFrame, useThree } from '@react-three/fiber';
import * as THREE from 'three';

/**
 * Fullscreen-ish WebGL shader backdrop — animated nebula + grid glow.
 * Rendered as a large plane behind the workflow graph.
 */
const vertexShader = /* glsl */ `
  varying vec2 vUv;
  void main() {
    vUv = uv;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

const fragmentShader = /* glsl */ `
  precision highp float;
  varying vec2 vUv;
  uniform float uTime;
  uniform vec2 uResolution;
  uniform float uBreach;   // 0..1 SLA pressure
  uniform float uActivity; // 0..1 investigation activity

  // hash + value noise
  float hash(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
  float noise(vec2 p){
    vec2 i = floor(p); vec2 f = fract(p);
    vec2 u = f*f*(3.0-2.0*f);
    return mix(mix(hash(i), hash(i+vec2(1.0,0.0)), u.x),
               mix(hash(i+vec2(0.0,1.0)), hash(i+vec2(1.0,1.0)), u.x), u.y);
  }
  float fbm(vec2 p){
    float v = 0.0; float a = 0.5;
    for(int i=0;i<5;i++){ v += a*noise(p); p *= 2.0; a *= 0.5; }
    return v;
  }

  void main(){
    vec2 uv = vUv;
    vec2 p = (uv - 0.5) * vec2(uResolution.x/uResolution.y, 1.0);

    float t = uTime * 0.04;
    float n = fbm(p*2.2 + vec2(t, -t*0.6));
    n += 0.5 * fbm(p*4.5 - vec2(t*0.8, t));

    // base palette: deep indigo -> cyan, shifts to red under SLA breach
    vec3 deep = vec3(0.04, 0.04, 0.09);
    vec3 indigo = vec3(0.20, 0.18, 0.55);
    vec3 cyan = vec3(0.10, 0.55, 0.70);
    vec3 danger = vec3(0.55, 0.10, 0.16);

    vec3 col = mix(deep, indigo, smoothstep(0.2, 0.9, n));
    col = mix(col, cyan, smoothstep(0.55, 1.0, n) * (0.4 + 0.6*uActivity));
    col = mix(col, danger, uBreach * smoothstep(0.3, 0.8, n));

    // subtle grid
    vec2 grid = abs(fract(uv * vec2(26.0, 16.0)) - 0.5);
    float line = smoothstep(0.0, 0.04, min(grid.x, grid.y));
    col += (1.0 - line) * 0.025 * vec3(0.4, 0.6, 1.0);

    // vignette
    float vig = smoothstep(1.15, 0.25, length(uv - 0.5) * 1.6);
    col *= vig;

    gl_FragColor = vec4(col, 1.0);
  }
`;

type Props = { breach?: number; activity?: number };

export default function ShaderBackdrop({ breach = 0, activity = 0.5 }: Props) {
  const matRef = useRef<THREE.ShaderMaterial>(null);
  const { size } = useThree();

  const uniforms = useMemo(
    () => ({
      uTime: { value: 0 },
      uResolution: { value: new THREE.Vector2(size.width, size.height) },
      uBreach: { value: breach },
      uActivity: { value: activity },
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  useFrame((state) => {
    if (!matRef.current) return;
    matRef.current.uniforms.uTime.value = state.clock.elapsedTime;
    matRef.current.uniforms.uResolution.value.set(size.width, size.height);
    matRef.current.uniforms.uBreach.value = THREE.MathUtils.lerp(
      matRef.current.uniforms.uBreach.value,
      breach,
      0.05,
    );
    matRef.current.uniforms.uActivity.value = THREE.MathUtils.lerp(
      matRef.current.uniforms.uActivity.value,
      activity,
      0.05,
    );
  });

  return (
    <mesh position={[0, 0, -14]} scale={[60, 36, 1]}>
      <planeGeometry args={[1, 1]} />
      <shaderMaterial
        ref={matRef}
        vertexShader={vertexShader}
        fragmentShader={fragmentShader}
        uniforms={uniforms}
        depthWrite={false}
      />
    </mesh>
  );
}
