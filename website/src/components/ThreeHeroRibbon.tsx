import { useEffect, useRef } from "react";
import * as THREE from "three";

const RIBBON_VERT = `
uniform float uTime;
uniform float uScroll;
uniform vec2 uMouse;
varying vec2 vUv;
varying float vCrest;
varying float vDepth;

void main() {
  vUv = uv;
  vec3 pos = position;

  // Sweeping optical portal curve arcing from lower-center up toward upper-right (Monoio / Halo energy)
  float x = pos.x;
  float y = pos.y;

  float bend = exp(-pow((x - 0.15) * 0.52, 2.0)) * 1.45;
  float waveA = sin(x * 1.45 - uTime * 0.55 + uScroll * 2.4) * 0.34;
  float waveB = cos(y * 1.8 + x * 0.9 - uTime * 0.38 - uScroll * 1.8) * 0.22;
  float sweep = (x + 2.8) * (x + 2.8) * 0.085;

  pos.y += sweep * 0.55 + waveA * (0.45 + uv.x * 0.65) - uScroll * 0.85;
  pos.z += bend + waveB + sin(uv.y * 3.14159) * 0.65 - uScroll * 0.7;
  pos.x += (uMouse.x * 0.28) * uv.x;
  pos.y += (uMouse.y * 0.22) * uv.y;

  vCrest = clamp(0.5 + waveA * 1.15 + bend * 0.35, 0.0, 1.0);
  vDepth = pos.z;

  gl_Position = projectionMatrix * modelViewMatrix * vec4(pos, 1.0);
}
`;

const RIBBON_FRAG = `
precision highp float;
uniform float uTime;
uniform float uScroll;
varying vec2 vUv;
varying float vCrest;
varying float vDepth;

float hash(vec2 p) {
  return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
}

float noise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(
    mix(hash(i), hash(i + vec2(1.0, 0.0)), u.x),
    mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x),
    u.y
  );
}

void main() {
  // Silk optical filaments streaming along the swept ribbon
  vec2 st = vec2(vUv.x * 3.2 - uTime * 0.14 - uScroll * 0.9, vUv.y * 14.0);
  float streak1 = sin(st.y + noise(st * 1.2) * 4.5);
  float streak2 = sin(st.y * 2.15 - uTime * 0.45 + noise(st * 2.4) * 3.2);
  float silk = smoothstep(-0.2, 0.95, streak1 * 0.6 + streak2 * 0.4);

  // Soft curved ribbon profile across vUv.y
  float coreBand = exp(-pow((vUv.y - 0.5) * 3.1, 2.0));
  float upperFlameBand = exp(-pow((vUv.y - 0.72) * 4.8, 2.0));
  float lowerFrostBand = exp(-pow((vUv.y - 0.36) * 4.2, 2.0));

  // Keep left text column pure dark void for AAA legibility while right 65% blazes
  float leftMask = smoothstep(0.22, 0.64, vUv.x);
  float rightSoft = 1.0 - smoothstep(0.92, 1.0, vUv.x) * 0.25;

  // Optical palette from reference images: molten coral-orange, radiant amber, luminous white core, frost cyan
  vec3 molten = vec3(1.0, 0.29, 0.12);
  vec3 amber  = vec3(1.0, 0.62, 0.28);
  vec3 whiteCore = vec3(0.98, 0.99, 1.0);
  vec3 frost  = vec3(0.48, 0.79, 1.0);

  vec3 col = vec3(0.0);
  col += molten * upperFlameBand * (0.75 + 0.55 * silk);
  col += amber * smoothstep(0.46, 0.78, vUv.y) * coreBand * (0.55 + 0.45 * silk);
  col += whiteCore * coreBand * (0.55 + 0.55 * silk) * smoothstep(0.25, 0.85, vUv.x);
  col += frost * lowerFrostBand * (0.42 + 0.5 * silk);

  // Subtle floor reflection bloom
  float alpha = (coreBand * 0.92 + upperFlameBand * 0.72 + lowerFrostBand * 0.45) * leftMask * rightSoft;
  alpha *= (1.0 - clamp(uScroll * 0.55, 0.0, 0.85));

  gl_FragColor = vec4(col * (0.9 + vCrest * 0.35), clamp(alpha, 0.0, 0.95));
}
`;

export default function ThreeHeroRibbon() {
  const hostRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;

    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    let reduced = mq.matches;
    const onMq = () => {
      reduced = mq.matches;
    };
    mq.addEventListener("change", onMq);

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: "high-performance",
      });
    } catch {
      mq.removeEventListener("change", onMq);
      return;
    }

    renderer.setClearColor(0x000000, 0);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.08;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 100);
    camera.position.set(0.2, 0.15, 6.4);

    const rig = new THREE.Group();
    scene.add(rig);

    const uniforms = {
      uTime: { value: 0 },
      uScroll: { value: 0 },
      uMouse: { value: new THREE.Vector2(0, 0) },
    };

    // Primary sweeping luminous optical curtain
    const ribbonGeo = new THREE.PlaneGeometry(11.5, 5.4, 140, 48);
    const ribbonMat = new THREE.ShaderMaterial({
      vertexShader: RIBBON_VERT,
      fragmentShader: RIBBON_FRAG,
      uniforms,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      side: THREE.DoubleSide,
    });
    const ribbonMesh = new THREE.Mesh(ribbonGeo, ribbonMat);
    ribbonMesh.position.set(1.95, -0.35, -0.55);
    ribbonMesh.rotation.set(-0.22, -0.28, 0.14);
    rig.add(ribbonMesh);

    // Secondary soft reflected lower sheen (Monoio floor reflection echo)
    const mirrorGeo = new THREE.PlaneGeometry(10.5, 3.2, 80, 24);
    const mirrorMat = new THREE.ShaderMaterial({
      vertexShader: RIBBON_VERT,
      fragmentShader: RIBBON_FRAG,
      uniforms,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      side: THREE.DoubleSide,
    });
    const mirrorMesh = new THREE.Mesh(mirrorGeo, mirrorMat);
    mirrorMesh.position.set(1.5, -2.55, -1.2);
    mirrorMesh.rotation.set(1.28, -0.18, 0.08);
    mirrorMesh.scale.set(1.0, 0.55, 1.0);
    rig.add(mirrorMesh);

    // Voyid-inspired crisp spatial halftone point field drifting along the arc
    const pCount = 1100;
    const pPos = new Float32Array(pCount * 3);
    const pCol = new Float32Array(pCount * 3);
    const cFlame = new THREE.Color(0xff6b3d);
    const cFrost = new THREE.Color(0x94cbff);
    const cWhite = new THREE.Color(0xffffff);
    const tmpC = new THREE.Color();

    for (let i = 0; i < pCount; i++) {
      // Deterministic Halton-like distribution concentrated along the right luminous arc
      const u = ((i * 0.6180339887) % 1);
      const v = ((i * 0.3819660113 + Math.sin(i * 1.7) * 0.14) % 1 + 1) % 1;
      const x = -0.7 + u * 6.8;
      const arcY = -1.4 + Math.pow(u, 1.55) * 3.4 + (v - 0.5) * 2.5;
      const z = -1.8 + Math.sin(u * Math.PI) * 1.8 + ((i % 17) / 17 - 0.5) * 1.4;
      pPos[i * 3] = x;
      pPos[i * 3 + 1] = arcY;
      pPos[i * 3 + 2] = z;

      if (v > 0.62) tmpC.copy(cFlame).lerp(cWhite, 0.25);
      else if (v < 0.34) tmpC.copy(cFrost).lerp(cWhite, 0.35);
      else tmpC.copy(cWhite);

      pCol[i * 3] = tmpC.r;
      pCol[i * 3 + 1] = tmpC.g;
      pCol[i * 3 + 2] = tmpC.b;
    }

    const ptsGeo = new THREE.BufferGeometry();
    ptsGeo.setAttribute("position", new THREE.BufferAttribute(pPos, 3));
    ptsGeo.setAttribute("color", new THREE.BufferAttribute(pCol, 3));
    const ptsMat = new THREE.PointsMaterial({
      size: 0.032,
      vertexColors: true,
      transparent: true,
      opacity: 0.42,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const points = new THREE.Points(ptsGeo, ptsMat);
    rig.add(points);

    renderer.domElement.style.display = "block";
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    host.appendChild(renderer.domElement);

    const resize = () => {
      const r = host.getBoundingClientRect();
      const w = Math.max(320, Math.floor(r.width));
      const h = Math.max(320, Math.floor(r.height));
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.position.z = w < 640 ? 8.2 : 6.4;
      camera.updateProjectionMatrix();
    };

    const mouseTarget = new THREE.Vector2(0, 0);
    let scrollTarget = 0;
    let scrollCur = 0;
    let active = true;

    const onMove = (e: PointerEvent) => {
      mouseTarget.x = (e.clientX / Math.max(1, window.innerWidth)) * 2 - 1;
      mouseTarget.y = -((e.clientY / Math.max(1, window.innerHeight)) * 2 - 1);
    };

    const onScroll = () => {
      scrollTarget = Math.min(1.6, window.scrollY / Math.max(1, window.innerHeight));
    };

    const io = new IntersectionObserver(
      (entries) => {
        active = entries.some((e) => e.isIntersecting);
      },
      { threshold: 0.01 }
    );
    io.observe(host);

    const ro = new ResizeObserver(resize);
    ro.observe(host);
    window.addEventListener("pointermove", onMove, { passive: true });
    window.addEventListener("scroll", onScroll, { passive: true });

    resize();
    onScroll();

    let raf = 0;
    const t0 = performance.now();

    const tick = (now: number) => {
      if (active) {
        const dt = Math.max(0, (now - t0) * 0.001);
        scrollCur += (scrollTarget - scrollCur) * 0.08;
        uniforms.uTime.value = reduced ? 0.8 : dt;
        uniforms.uScroll.value = reduced ? 0 : scrollCur;
        uniforms.uMouse.value.lerp(reduced ? new THREE.Vector2(0, 0) : mouseTarget, 0.06);

        // Scroll-driven Three.js camera & field choreography
        rig.rotation.y = -0.08 + scrollCur * 0.28 + uniforms.uMouse.value.x * 0.07;
        rig.rotation.x = scrollCur * 0.14 - uniforms.uMouse.value.y * 0.05;
        points.rotation.z = reduced ? 0 : dt * 0.02 + scrollCur * 0.22;
        ptsMat.opacity = Math.max(0.06, 0.42 * (1 - scrollCur * 0.55));

        renderer.render(scene, camera);
      }
      raf = window.requestAnimationFrame(tick);
    };

    renderer.render(scene, camera);
    raf = window.requestAnimationFrame(tick);

    return () => {
      window.cancelAnimationFrame(raf);
      mq.removeEventListener("change", onMq);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("scroll", onScroll);
      ro.disconnect();
      io.disconnect();
      ribbonGeo.dispose();
      ribbonMat.dispose();
      mirrorGeo.dispose();
      mirrorMat.dispose();
      ptsGeo.dispose();
      ptsMat.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === host) host.removeChild(renderer.domElement);
    };
  }, []);

  return (
    <div
      aria-hidden="true"
      style={{
        position: "absolute",
        inset: 0,
        pointerEvents: "none",
        overflow: "hidden",
        maskImage: "linear-gradient(to bottom, black 74%, transparent 100%)",
        WebkitMaskImage: "linear-gradient(to bottom, black 74%, transparent 100%)",
      }}
    >
      <div ref={hostRef} style={{ position: "absolute", inset: 0 }} />
      <div
        style={{
          position: "absolute",
          inset: 0,
          background:
            "linear-gradient(90deg, var(--bg) 0%, var(--bg) 28%, transparent 58%)",
        }}
      />
    </div>
  );
}
