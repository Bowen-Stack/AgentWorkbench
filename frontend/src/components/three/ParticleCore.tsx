import { Canvas, useFrame, useThree } from '@react-three/fiber'
import { useMemo, useRef, type MutableRefObject } from 'react'
import * as THREE from 'three'

const COUNT = 7000

const VERT = /* glsl */ `
attribute vec3 aA;
attribute vec3 aB;
attribute vec3 aC;
attribute float aSize;
attribute float aRand;
uniform float uMorph;
uniform float uTime;
uniform float uPulse;
uniform float uPx;
varying float vH;
varying float vSpark;
void main() {
  vec3 pos = uMorph < 1.0
    ? mix(aA, aB, smoothstep(0.0, 1.0, uMorph))
    : mix(aB, aC, smoothstep(0.0, 1.0, uMorph - 1.0));
  float twist = uTime * 0.04 + pos.y * 0.05;
  float c = cos(twist); float s = sin(twist);
  pos.xz = mat2(c, -s, s, c) * pos.xz;
  pos += 0.025 * vec3(
    sin(uTime * 0.7 + pos.y * 3.1),
    sin(uTime * 0.9 + pos.x * 2.3),
    cos(uTime * 0.6 + pos.z * 2.7)
  ) * (1.0 + uPulse * 1.6);
  vH = clamp((pos.y + 1.6) / 4.0, 0.0, 1.0);
  vSpark = step(0.992, fract(aRand * 7.13 + uTime * (0.12 + uPulse * 0.25)));
  vec4 mv = modelViewMatrix * vec4(pos, 1.0);
  gl_PointSize = min(
    aSize * (1.0 + vSpark * 1.8) * (1.0 + uPulse * 0.3) * (22.0 * uPx / -mv.z),
    7.0 * uPx
  );
  gl_Position = projectionMatrix * mv;
}
`

const FRAG = /* glsl */ `
uniform vec3 uDeep;
uniform vec3 uMid;
uniform vec3 uTip;
varying float vH;
varying float vSpark;
void main() {
  float d = length(gl_PointCoord - 0.5);
  float alpha = smoothstep(0.5, 0.06, d);
  vec3 col = mix(uDeep, uMid, smoothstep(0.05, 0.6, vH));
  col = mix(col, uTip, smoothstep(0.62, 1.0, vH));
  col += vSpark * 0.7;
  gl_FragColor = vec4(col, alpha * 0.9);
}
`

const WATER_VERT = /* glsl */ `
varying vec2 vUv;
void main() {
  vUv = uv;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}
`

const WATER_FRAG = /* glsl */ `
uniform float uTime;
uniform float uPulse;
varying vec2 vUv;
void main() {
  float d = length(vUv - 0.5) * 30.0;
  float rings = sin(d * 2.1 - uTime * (1.1 + uPulse * 1.4)) * exp(-d * 0.30);
  float glow = exp(-d * 0.42);
  vec3 col = vec3(0.006, 0.016, 0.038);
  col += vec3(0.10, 0.45, 0.95) * max(rings, 0.0) * 0.055;
  col += vec3(0.08, 0.42, 0.90) * glow * 0.12;
  gl_FragColor = vec4(col, 1.0);
}
`

function gauss(): number {
  return (Math.random() + Math.random() + Math.random() - 1.5) * 0.8
}

function buildShapes(): { a: Float32Array; b: Float32Array; c: Float32Array } {
  const a = new Float32Array(COUNT * 3)
  const b = new Float32Array(COUNT * 3)
  const c = new Float32Array(COUNT * 3)
  const workers = [0.5, 2.6, 4.7].map((ang) => [Math.cos(ang) * 2.3, 0.15, Math.sin(ang) * 2.3])

  for (let i = 0; i < COUNT; i++) {
    const i3 = i * 3
    // A — core orb: shell + inner volume
    const theta = Math.random() * Math.PI * 2
    const phi = Math.acos(2 * Math.random() - 1)
    const r = i % 5 === 0 ? Math.cbrt(Math.random()) * 1.15 : 1.55 + Math.random() * 0.14
    a[i3] = r * Math.sin(phi) * Math.cos(theta)
    a[i3 + 1] = r * Math.cos(phi) + 0.2
    a[i3 + 2] = r * Math.sin(phi) * Math.sin(theta)

    // B — neural tree: trunk + 4 branches with canopy blobs
    const pick = Math.random()
    if (pick < 0.2) {
      const y = -1.6 + Math.random() * 2.5
      const rad = 0.17 * (1 - (y + 1.6) / 3.6) + 0.03
      const ang = Math.random() * Math.PI * 2
      b[i3] = Math.cos(ang) * rad
      b[i3 + 1] = y
      b[i3 + 2] = Math.sin(ang) * rad
    } else {
      const branch = Math.floor(Math.random() * 4)
      const ang = branch * (Math.PI / 2) + 0.45
      const baseY = 0.35 + branch * 0.3
      const t = Math.random()
      const endX = Math.cos(ang) * 1.55
      const endZ = Math.sin(ang) * 1.55
      const endY = baseY + 1.15
      if (Math.random() < 0.55) {
        b[i3] = endX * t + gauss() * 0.07
        b[i3 + 1] = baseY + (endY - baseY) * t + gauss() * 0.07
        b[i3 + 2] = endZ * t + gauss() * 0.07
      } else {
        b[i3] = endX + gauss() * 0.5
        b[i3 + 1] = endY + gauss() * 0.42 + 0.15
        b[i3 + 2] = endZ + gauss() * 0.5
      }
    }

    // C — supervised topology: center + 3 worker clusters + sagging edges
    const slot = Math.random()
    if (slot < 0.22) {
      c[i3] = gauss() * 0.42
      c[i3 + 1] = 0.15 + gauss() * 0.42
      c[i3 + 2] = gauss() * 0.42
    } else if (slot < 0.76) {
      const w = workers[Math.floor(Math.random() * 3)]
      c[i3] = w[0] + gauss() * 0.36
      c[i3 + 1] = w[1] + gauss() * 0.36
      c[i3 + 2] = w[2] + gauss() * 0.36
    } else {
      const w = workers[Math.floor(Math.random() * 3)]
      const t = Math.random()
      c[i3] = w[0] * t + gauss() * 0.04
      c[i3 + 1] = 0.15 + (w[1] - 0.15) * t - Math.sin(t * Math.PI) * 0.3
      c[i3 + 2] = w[2] * t + gauss() * 0.04
    }
  }
  // 开场即粒子树（对标 Anchor）：a=tree → b=topology → c=core
  return { a: b, b: c, c: a }
}

function dotTexture(): THREE.CanvasTexture {
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = 64
  const ctx = canvas.getContext('2d')!
  const gradient = ctx.createRadialGradient(32, 32, 0, 32, 32, 32)
  gradient.addColorStop(0, 'rgba(255,255,255,1)')
  gradient.addColorStop(0.4, 'rgba(255,255,255,0.4)')
  gradient.addColorStop(1, 'rgba(255,255,255,0)')
  ctx.fillStyle = gradient
  ctx.fillRect(0, 0, 64, 64)
  return new THREE.CanvasTexture(canvas)
}

interface SceneProps {
  morphRef: MutableRefObject<number>
  pulseRef: MutableRefObject<number>
}

type Shapes = { a: Float32Array; b: Float32Array; c: Float32Array }

// 随机粒子几何在模块级构建（同 buildShapes），渲染期只做一次性 memo，保证重渲染稳定。
function buildParticleGeometry(shapes: Shapes): THREE.BufferGeometry {
  const geometry = new THREE.BufferGeometry()
  geometry.setAttribute('position', new THREE.BufferAttribute(shapes.a, 3))
  geometry.setAttribute('aA', new THREE.BufferAttribute(shapes.a, 3))
  geometry.setAttribute('aB', new THREE.BufferAttribute(shapes.b, 3))
  geometry.setAttribute('aC', new THREE.BufferAttribute(shapes.c, 3))
  const sizes = new Float32Array(COUNT)
  const rands = new Float32Array(COUNT)
  for (let i = 0; i < COUNT; i++) {
    sizes[i] = 0.5 + Math.random() * 0.9
    rands[i] = Math.random()
  }
  geometry.setAttribute('aSize', new THREE.BufferAttribute(sizes, 1))
  geometry.setAttribute('aRand', new THREE.BufferAttribute(rands, 1))
  return geometry
}

function buildStarGeometry(): THREE.BufferGeometry {
  const count = 900
  const positions = new Float32Array(count * 3)
  for (let i = 0; i < count; i++) {
    const r = 18 + Math.random() * 18
    const theta = Math.random() * Math.PI * 2
    const phi = Math.acos(2 * Math.random() - 1)
    positions[i * 3] = r * Math.sin(phi) * Math.cos(theta)
    positions[i * 3 + 1] = r * Math.cos(phi) * 0.6
    positions[i * 3 + 2] = r * Math.sin(phi) * Math.sin(theta)
  }
  const g = new THREE.BufferGeometry()
  g.setAttribute('position', new THREE.BufferAttribute(positions, 3))
  return g
}

function Scene({ morphRef, pulseRef }: SceneProps) {
  const material = useRef<THREE.ShaderMaterial>(null)
  const water = useRef<THREE.ShaderMaterial>(null)
  const stars = useRef<THREE.Points>(null)
  const shapes = useMemo(() => buildShapes(), [])
  const texture = useMemo(() => dotTexture(), [])
  const geometry = useMemo(() => buildParticleGeometry(shapes), [shapes])
  const starGeometry = useMemo(() => buildStarGeometry(), [])

  const dpr = useThree((state) => state.gl.getPixelRatio())
  const uniforms = useMemo(
    () => ({
      uMorph: { value: 0 },
      uTime: { value: 0 },
      uPulse: { value: 0 },
      uPx: { value: dpr },
      uDeep: { value: new THREE.Color('#0A2A6B') },
      uMid: { value: new THREE.Color('#2E9BFF') },
      uTip: { value: new THREE.Color('#CFEFFF') },
    }),
    [dpr],
  )
  const waterUniforms = useMemo(() => ({ uTime: { value: 0 }, uPulse: { value: 0 } }), [])

  useFrame((state, delta) => {
    const t = state.clock.elapsedTime
    if (material.current) {
      const u = material.current.uniforms
      u.uTime.value = t
      u.uMorph.value = THREE.MathUtils.lerp(u.uMorph.value, morphRef.current, 0.06)
      u.uPulse.value = THREE.MathUtils.lerp(u.uPulse.value, pulseRef.current, 0.05)
    }
    if (water.current) {
      water.current.uniforms.uTime.value = t
      water.current.uniforms.uPulse.value = pulseRef.current
    }
    if (stars.current) stars.current.rotation.y += delta * 0.008
    const morph = material.current?.uniforms.uMorph.value ?? 0
    state.camera.position.z = THREE.MathUtils.lerp(state.camera.position.z, 6.6 - morph * 0.5, 0.05)
    state.camera.position.y = THREE.MathUtils.lerp(
      state.camera.position.y,
      0.85 - morph * 0.35,
      0.05,
    )
    state.camera.position.x = THREE.MathUtils.lerp(
      state.camera.position.x,
      state.pointer.x * 0.5,
      0.03,
    )
    state.camera.lookAt(0, 0.45 - morph * 0.175, 0)
  })

  return (
    <>
      <points geometry={geometry} frustumCulled={false}>
        <shaderMaterial
          ref={material}
          vertexShader={VERT}
          fragmentShader={FRAG}
          uniforms={uniforms}
          transparent
          depthWrite={false}
          blending={THREE.AdditiveBlending}
        />
      </points>
      <mesh rotation-x={-Math.PI / 2} position-y={-1.8}>
        <circleGeometry args={[16, 64]} />
        <shaderMaterial
          ref={water}
          vertexShader={WATER_VERT}
          fragmentShader={WATER_FRAG}
          uniforms={waterUniforms}
        />
      </mesh>
      <points ref={stars} geometry={starGeometry}>
        <pointsMaterial
          map={texture}
          color="#8FB6D9"
          size={0.32}
          transparent
          opacity={0.5}
          sizeAttenuation
          depthWrite={false}
          blending={THREE.AdditiveBlending}
        />
      </points>
    </>
  )
}

export function ParticleCore({ morphRef, pulseRef }: SceneProps) {
  return (
    <Canvas
      camera={{ position: [0, 0.5, 6.6], fov: 42 }}
      dpr={[1, 1.5]}
      gl={{ alpha: true, antialias: true }}
    >
      <Scene morphRef={morphRef} pulseRef={pulseRef} />
    </Canvas>
  )
}

export default ParticleCore
