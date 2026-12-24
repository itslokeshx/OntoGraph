import { useEffect, useRef, useState } from "react";
import * as THREE from "three";

const RIBBON_VERT = `
uniform float uTime;
uniform float uScroll;
uniform float uVelocity;
uniform vec2 uMouse;
uniform float uLayer;
varying vec2 vUv;
varying float vCrest;

void main() {
  vUv = uv;
  vec3 pos = position;
  float x = pos.x;
  float y = pos.y;
  float phase = uScroll * 4.2 + uLayer * 1.35;
  float velBoost = clamp(abs(uVelocity), 0.0, 2.5);
  float bend = exp(-pow((x - 0.15 + sin(uScroll * 3.14159) * 1.1) * 0.44, 2.0)) * (1.6 + velBoost * 0.25);
  float waveA = sin(x * 1.32 - uTime * (0.52 + uLayer * 0.16) + phase) * (0.36 + velBoost * 0.14);
  float waveB = cos(y * 1.6 + x * 0.88 - uTime * 0.36 - uScroll * 2.4 + uLayer) * 0.26;
  float sweep = (x + 2.6) * (x + 2.6) * (0.075 - uLayer * 0.018);

  pos.y += sweep * 0.48 + waveA * (0.45 + uv.x * 0.65) + cos(uScroll * 3.14159) * 0.28;
  pos.z += bend + waveB + sin(uv.y * 3.14159) * 0.72;
  pos.x += (uMouse.x * 0.28) * uv.x;
  pos.y += (uMouse.y * 0.22) * uv.y;

  vCrest = clamp(0.5 + waveA * 1.15 + bend * 0.32 + velBoost * 0.15, 0.0, 1.0);
  gl_Position = projectionMatrix * modelViewMatrix * vec4(pos, 1.0);
}
`;

const RIBBON_FRAG = `
precision highp float;
uniform float uTime;
uniform float uScroll;
uniform float uVelocity;
uniform float uDim;
uniform float uLayer;
varying vec2 vUv;
varying float vCrest;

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
  float vel = clamp(abs(uVelocity), 0.0, 2.0);
  vec2 st = vec2(vUv.x * 3.2 - uTime * (0.14 + uLayer * 0.05) - uScroll * 1.65, vUv.y * 12.5);
  float streak1 = sin(st.y + noise(st * 1.25) * 4.2);
  float streak2 = sin(st.y * 2.15 - uTime * 0.48 + noise(st * 2.35) * 3.0);
  float silk = smoothstep(-0.22, 0.96, streak1 * 0.6 + streak2 * 0.4);

  float coreBand = exp(-pow((vUv.y - 0.5) * 2.85, 2.0));
  float upperFlameBand = exp(-pow((vUv.y - 0.72) * 4.3, 2.0));
  float lowerFrostBand = exp(-pow((vUv.y - 0.32) * 3.8, 2.0));

  float leftMask = smoothstep(0.08, 0.56, vUv.x);
  float rightSoft = 1.0 - smoothstep(0.90, 1.0, vUv.x) * 0.24;

  vec3 molten = vec3(1.0, 0.34, 0.14);
  vec3 amber  = vec3(1.0, 0.64, 0.30);
  vec3 whiteCore = vec3(0.98, 0.99, 1.0);
  vec3 frost  = vec3(0.50, 0.80, 1.0);

  vec3 col = vec3(0.0);
  if (uLayer < 0.5) {
    col += molten * upperFlameBand * (0.84 + 0.52 * silk);
    col += amber * smoothstep(0.42, 0.78, vUv.y) * coreBand * (0.58 + 0.46 * silk);
    col += whiteCore * coreBand * (0.56 + 0.50 * silk) * smoothstep(0.20, 0.86, vUv.x);
    col += frost * lowerFrostBand * (0.52 + 0.48 * silk);
  } else {
    col += frost * coreBand * (0.64 + 0.45 * silk);
    col += molten * lowerFrostBand * (0.48 + 0.42 * silk);
    col += amber * upperFlameBand * (0.34 + 0.36 * silk);
  }

  float scrollIntensity = mix(1.0, 0.68, smoothstep(0.08, 0.34, uScroll));
  scrollIntensity = mix(scrollIntensity, 0.80, smoothstep(0.56, 0.82, uScroll));
  scrollIntensity = mix(scrollIntensity, 0.52, smoothstep(0.88, 1.0, uScroll));

  float layerWeight = uLayer < 0.5 ? 1.0 : 0.42;
  float alpha = (coreBand * 0.92 + upperFlameBand * 0.72 + lowerFrostBand * 0.52) * leftMask * rightSoft;
  alpha *= scrollIntensity * layerWeight * (1.0 - uDim * 0.34) * (1.0 + vel * 0.12);

  gl_FragColor = vec4(col * (0.94 + vCrest * 0.34), clamp(alpha, 0.0, 0.92));
}
`;

export default function PersistentBackdrop() {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const barRef = useRef<HTMLDivElement | null>(null);
  const dimTargetRef = useRef(0);
  const [dimmed, setDimmed] = useState(false);
  const [fallbackCss, setFallbackCss] = useState(false);
  const [mountKey, setMountKey] = useState(0);

  useEffect(() => {
    const syncDim = () => {
      const isDim = document.body.dataset.backdropDim === "true";
      dimTargetRef.current = isDim ? 1 : 0;
      setDimmed(isDim);
    };
    syncDim();
    document.addEventListener("astro:page-load", syncDim);
    document.addEventListener("astro:after-swap", syncDim);
    return () => {
      document.removeEventListener("astro:page-load", syncDim);
      document.removeEventListener("astro:after-swap", syncDim);
    };
  }, []);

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
        preserveDrawingBuffer: false,
      });
    } catch {
      setFallbackCss(true);
      mq.removeEventListener("change", onMq);
      return;
    }

    setFallbackCss(false);
    renderer.setClearColor(0x030305, 0);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.1;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 100);
    camera.position.set(0.15, 0.08, 6.5);

    const rig = new THREE.Group();
    scene.add(rig);

    const sharedMouse = new THREE.Vector2(0, 0);
    const uniformsPrimary = {
      uTime: { value: 0 },
      uScroll: { value: 0 },
      uVelocity: { value: 0 },
      uDim: { value: dimTargetRef.current },
      uMouse: { value: sharedMouse },
      uLayer: { value: 0 },
    };
    const uniformsSecondary = {
      uTime: uniformsPrimary.uTime,
      uScroll: uniformsPrimary.uScroll,
      uVelocity: uniformsPrimary.uVelocity,
      uDim: uniformsPrimary.uDim,
      uMouse: uniformsPrimary.uMouse,
      uLayer: { value: 1 },
    };

    const isNarrow = window.innerWidth < 768;
    const ribbonGeo = new THREE.PlaneGeometry(12.6, 5.8, isNarrow ? 56 : 120, isNarrow ? 20 : 42);
    const ribbonMat = new THREE.ShaderMaterial({
      vertexShader: RIBBON_VERT,
      fragmentShader: RIBBON_FRAG,
      uniforms: uniformsPrimary,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      side: THREE.DoubleSide,
    });
    const ribbonMesh = new THREE.Mesh(ribbonGeo, ribbonMat);
    ribbonMesh.position.set(isNarrow ? 2.25 : 1.8, -0.25, -0.45);
    ribbonMesh.rotation.set(-0.2, -0.24, 0.14);
    rig.add(ribbonMesh);

    const secondaryGeo = new THREE.PlaneGeometry(13.2, 4.6, isNarrow ? 44 : 84, isNarrow ? 14 : 26);
    const secondaryMat = new THREE.ShaderMaterial({
      vertexShader: RIBBON_VERT,
      fragmentShader: RIBBON_FRAG,
      uniforms: uniformsSecondary,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      side: THREE.DoubleSide,
    });
    const secondaryMesh = new THREE.Mesh(secondaryGeo, secondaryMat);
    secondaryMesh.position.set(-1.1, 0.65, -1.85);
    secondaryMesh.rotation.set(0.32, 0.26, -0.22);
    rig.add(secondaryMesh);

    const mirrorGeo = new THREE.PlaneGeometry(11.0, 3.2, isNarrow ? 34 : 68, isNarrow ? 12 : 20);
    const mirrorMat = new THREE.ShaderMaterial({
      vertexShader: RIBBON_VERT,
      fragmentShader: RIBBON_FRAG,
      uniforms: uniformsPrimary,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      side: THREE.DoubleSide,
    });
    const mirrorMesh = new THREE.Mesh(mirrorGeo, mirrorMat);
    mirrorMesh.position.set(1.4, -2.5, -1.15);
    mirrorMesh.rotation.set(1.26, -0.18, 0.08);
    mirrorMesh.scale.set(1.0, 0.52, 1.0);
    rig.add(mirrorMesh);

    const orbitRingGeo = new THREE.RingGeometry(3.45, 3.475, 112);
    const orbitRingMat = new THREE.MeshBasicMaterial({
      color: 0x86c5ff,
      transparent: true,
      opacity: 0.09,
      side: THREE.DoubleSide,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    const orbitRing = new THREE.Mesh(orbitRingGeo, orbitRingMat);
    orbitRing.position.set(0.9, -0.1, -1.5);
    orbitRing.rotation.set(1.12, 0.24, 0.18);
    rig.add(orbitRing);

    const pCount = isNarrow ? 520 : 1320;
    const pPos = new Float32Array(pCount * 3);
    const pCol = new Float32Array(pCount * 3);
    const cFlame = new THREE.Color(0xff6b3d);
    const cFrost = new THREE.Color(0x86c5ff);
    const cWhite = new THREE.Color(0xf7f8fa);
    const tmpC = new THREE.Color();

    for (let i = 0; i < pCount; i++) {
      const u = (i * 0.6180339887) % 1;
      const v = ((i * 0.3819660113 + Math.sin(i * 1.7) * 0.16) % 1 + 1) % 1;
      pPos[i * 3] = -2.2 + u * 8.6;
      pPos[i * 3 + 1] = -2.1 + Math.pow(u, 1.45) * 4.2 + (v - 0.5) * 3.1;
      pPos[i * 3 + 2] = -2.2 + Math.sin(u * Math.PI) * 2.1 + ((i % 19) / 19 - 0.5) * 1.8;

      if (v > 0.62) tmpC.copy(cFlame).lerp(cWhite, 0.22);
      else if (v < 0.36) tmpC.copy(cFrost).lerp(cWhite, 0.3);
      else tmpC.copy(cWhite);

      pCol[i * 3] = tmpC.r;
      pCol[i * 3 + 1] = tmpC.g;
      pCol[i * 3 + 2] = tmpC.b;
    }

    const ptsGeo = new THREE.BufferGeometry();
    ptsGeo.setAttribute("position", new THREE.BufferAttribute(pPos, 3));
    ptsGeo.setAttribute("color", new THREE.BufferAttribute(pCol, 3));
    const ptsMat = new THREE.PointsMaterial({
      size: 0.034,
      vertexColors: true,
      transparent: true,
      opacity: 0.48,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const points = new THREE.Points(ptsGeo, ptsMat);
    rig.add(points);

    const canvas = renderer.domElement;
    canvas.style.display = "block";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    host.innerHTML = "";
    host.appendChild(canvas);

    let contextLost = false;
    const onContextLost = (e: Event) => {
      e.preventDefault();
      contextLost = true;
      setFallbackCss(true);
    };
    const onContextRestored = () => {
      contextLost = false;
      setFallbackCss(false);
      setMountKey((k) => k + 1);
    };
    canvas.addEventListener("webglcontextlost", onContextLost, false);
    canvas.addEventListener("webglcontextrestored", onContextRestored, false);

    const resize = () => {
      const w = Math.max(320, window.innerWidth);
      const h = Math.max(320, window.innerHeight);
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.position.z = w < 640 ? 8.1 : 6.45;
      camera.updateProjectionMatrix();
    };

    const mouseTarget = new THREE.Vector2(0, 0);
    let scrollTarget = 0;
    let scrollCur = 0;
    let lastScrollY = window.scrollY;
    let velocity = 0;

    const onMove = (e: PointerEvent) => {
      mouseTarget.x = (e.clientX / Math.max(1, window.innerWidth)) * 2 - 1;
      mouseTarget.y = -((e.clientY / Math.max(1, window.innerHeight)) * 2 - 1);
    };

    const onScroll = () => {
      const maxScroll = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
      const y = window.scrollY;
      const dy = y - lastScrollY;
      lastScrollY = y;
      velocity = Math.max(-2.4, Math.min(2.4, velocity + dy * 0.012));
      scrollTarget = Math.min(1, Math.max(0, y / maxScroll));
      if (!Number.isFinite(scrollTarget)) scrollTarget = 0;
    };

    const onRouteSync = () => {
      lastScrollY = window.scrollY;
      velocity = 0;
      resize();
      onScroll();
      if (!contextLost && !renderer.getContext().isContextLost()) {
        renderer.render(scene, camera);
      }
    };

    const onVisibility = () => {
      if (!document.hidden && !contextLost) {
        if (renderer.getContext().isContextLost()) {
          setMountKey((k) => k + 1);
        } else {
          resize();
          renderer.render(scene, camera);
        }
      }
    };

    window.addEventListener("resize", resize, { passive: true });
    window.addEventListener("pointermove", onMove, { passive: true });
    window.addEventListener("scroll", onScroll, { passive: true });
    document.addEventListener("astro:page-load", onRouteSync);
    document.addEventListener("astro:after-swap", onRouteSync);
    document.addEventListener("visibilitychange", onVisibility);

    resize();
    onScroll();

    let raf = 0;
    let prevNow = performance.now();
    let elapsed = 0;

    const tick = (now: number) => {
      const step = Math.min(0.05, Math.max(0.001, (now - prevNow) * 0.001));
      prevNow = now;

      if (!document.hidden && !contextLost) {
        if (renderer.getContext().isContextLost()) {
          contextLost = true;
          setFallbackCss(true);
          return;
        }
        if (!reduced) elapsed += step;

        scrollCur += (scrollTarget - scrollCur) * (reduced ? 1 : Math.min(1, step * 7.5));
        velocity *= reduced ? 0 : Math.pow(0.08, step);

        uniformsPrimary.uTime.value = reduced ? 0.9 : elapsed;
        uniformsPrimary.uScroll.value = reduced ? scrollTarget * 0.35 : scrollCur;
        uniformsPrimary.uVelocity.value = reduced ? 0 : velocity;
        uniformsPrimary.uDim.value += (dimTargetRef.current - uniformsPrimary.uDim.value) * Math.min(1, step * 6.0);
        sharedMouse.lerp(reduced ? new THREE.Vector2(0, 0) : mouseTarget, Math.min(1, step * 4.5));

        const s = scrollCur;
        const arcX = Math.sin(s * Math.PI * 1.65) * 1.15;
        const arcY = Math.cos(s * Math.PI * 1.1) * 0.32 - 0.15;

        rig.rotation.y = -0.1 + Math.sin(s * Math.PI * 1.35) * 0.44 + sharedMouse.x * 0.08;
        rig.rotation.x = Math.sin(s * Math.PI) * 0.24 - sharedMouse.y * 0.05;
        rig.rotation.z = Math.sin(s * Math.PI * 2.0) * 0.07;
        rig.position.x = -arcX;
        rig.position.y = arcY;

        secondaryMesh.position.x = -1.1 + Math.sin(s * Math.PI * 1.4 + 0.6) * 1.6;
        secondaryMesh.rotation.z = -0.22 + s * 0.55;

        orbitRing.rotation.z = 0.18 + (reduced ? 0 : elapsed * 0.08) + s * 1.45;
        orbitRing.scale.setScalar(1 + Math.sin(s * Math.PI) * 0.18);
        orbitRingMat.opacity = 0.07 + Math.sin(s * Math.PI) * 0.06;

        points.rotation.z = (reduced ? 0 : elapsed * 0.024) + s * 0.72;
        points.rotation.y = sharedMouse.x * 0.1 + s * 0.35;
        ptsMat.opacity = Math.max(0.24, 0.52 * (1 - uniformsPrimary.uDim.value * 0.3));

        if (barRef.current) {
          barRef.current.style.transform = `scaleX(${Math.max(0, Math.min(1, s)).toFixed(4)})`;
        }

        renderer.render(scene, camera);
      }
      raf = window.requestAnimationFrame(tick);
    };

    renderer.render(scene, camera);
    raf = window.requestAnimationFrame(tick);

    return () => {
      window.cancelAnimationFrame(raf);
      mq.removeEventListener("change", onMq);
      canvas.removeEventListener("webglcontextlost", onContextLost);
      canvas.removeEventListener("webglcontextrestored", onContextRestored);
      window.removeEventListener("resize", resize);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("scroll", onScroll);
      document.removeEventListener("astro:page-load", onRouteSync);
      document.removeEventListener("astro:after-swap", onRouteSync);
      document.removeEventListener("visibilitychange", onVisibility);
      ribbonGeo.dispose();
      ribbonMat.dispose();
      secondaryGeo.dispose();
      secondaryMat.dispose();
      mirrorGeo.dispose();
      mirrorMat.dispose();
      orbitRingGeo.dispose();
      orbitRingMat.dispose();
      ptsGeo.dispose();
      ptsMat.dispose();
      renderer.dispose();
      if (canvas.parentNode === host) host.removeChild(canvas);
    };
  }, [mountKey]);

  return (
    <>
      <div
        aria-hidden="true"
        style={{
          position: "fixed",
          inset: 0,
          zIndex: 0,
          pointerEvents: "none",
          overflow: "hidden",
          backgroundColor: "var(--bg)",
        }}
      >
        <div
          style={{
            position: "absolute",
            inset: 0,
            opacity: fallbackCss ? 0.92 : dimmed ? 0.24 : 0.32,
            transition: "opacity var(--dur-panel) var(--ease-standard)",
            background:
              "radial-gradient(ellipse 68% 54% at 78% 34%, rgba(255, 93, 46, 0.28), rgba(255, 156, 84, 0.12) 34%, rgba(134, 197, 255, 0.14) 56%, rgba(3, 3, 5, 0) 80%)",
          }}
        />
        <div ref={hostRef} style={{ position: "absolute", inset: 0 }} />
        <div
          style={{
            position: "absolute",
            inset: 0,
            background:
              "linear-gradient(90deg, rgba(3, 3, 5, 0.84) 0%, rgba(3, 3, 5, 0.56) 24%, transparent 56%)",
          }}
        />
        <div
          style={{
            position: "absolute",
            inset: 0,
            backgroundColor: "var(--bg)",
            opacity: dimmed ? 0.26 : 0,
            transition: "opacity var(--dur-panel) var(--ease-standard)",
          }}
        />
      </div>
      <div
        aria-hidden="true"
        style={{
          position: "fixed",
          top: 0,
          left: 0,
          right: 0,
          height: "2px",
          zIndex: 60,
          pointerEvents: "none",
          background: "transparent",
        }}
      >
        <div
          ref={barRef}
          style={{
            width: "100%",
            height: "100%",
            transformOrigin: "left center",
            transform: "scaleX(0)",
            background: "linear-gradient(90deg, var(--signal) 0%, var(--amber) 52%, var(--structure) 100%)",
            opacity: 0.85,
          }}
        />
      </div>
    </>
  );
}
