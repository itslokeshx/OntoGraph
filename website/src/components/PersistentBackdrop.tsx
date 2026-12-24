import { useEffect, useRef, useState } from "react";
import * as THREE from "three";

const PRISM_VERT = `
varying vec2 vUv;
void main() {
  vUv = uv;
  gl_Position = vec4(position.xy, 0.0, 1.0);
}
`;

const PRISM_FRAG = `
precision highp float;
uniform vec2 uRes;
uniform float uTime;
uniform float uScroll;
uniform float uVelocity;
uniform vec2 uMouse;
uniform float uDim;
varying vec2 vUv;

float hash12(vec2 p) {
  vec3 p3 = fract(vec3(p.xyx) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}

float noise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(
    mix(hash12(i), hash12(i + vec2(1.0, 0.0)), u.x),
    mix(hash12(i + vec2(0.0, 1.0)), hash12(i + vec2(1.0, 1.0)), u.x),
    u.y
  );
}

float fbm(vec2 p) {
  float v = 0.0;
  float a = 0.5;
  mat2 rot = mat2(0.8, 0.6, -0.6, 0.8);
  for (int i = 0; i < 4; i++) {
    v += a * noise(p);
    p = rot * p * 2.02;
    a *= 0.5;
  }
  return v;
}

void main() {
  vec2 aspect = vec2(uRes.x / max(1.0, uRes.y), 1.0);
  vec2 p = (vUv - 0.5) * aspect;
  vec2 m = uMouse * aspect * 0.38;

  float t = uTime * 0.24;
  float s = uScroll;
  float vel = clamp(uVelocity, -1.8, 1.8);

  float tilt = mix(-0.30, 0.22, smoothstep(0.0, 0.52, s));
  tilt = mix(tilt, -0.12, smoothstep(0.52, 1.0, s));
  tilt += m.x * 0.18;

  float cs = cos(tilt);
  float sn = sin(tilt);
  vec2 rp = mat2(cs, -sn, sn, cs) * (p - vec2(m.x * 0.20, m.y * 0.14));

  float pinchX = mix(0.16, -0.18, smoothstep(0.0, 0.52, s)) + m.x * 0.26;
  float twist = exp(-pow((rp.x - pinchX) * 1.95, 2.0));
  float arch = -pow(rp.x - pinchX * 0.45, 2.0) * mix(0.15, 0.42, smoothstep(0.30, 0.95, s));
  float wave = sin(rp.x * 1.75 - t * 1.3 + s * 4.6) * (0.068 + abs(vel) * 0.028);
  float shiftY = mix(0.05, -0.05, smoothstep(0.0, 0.62, s)) + mix(0.0, -0.18, smoothstep(0.62, 1.0, s));

  float creaseY = arch + wave + shiftY + (rp.x - pinchX) * 0.09 * (1.0 - twist);
  float dy = rp.y - creaseY;

  float silkWarp = (fbm(rp * 1.75 + vec2(t * 0.38, -t * 0.24 + s * 1.8)) - 0.5) * 0.15;
  float d = dy + silkWarp * (0.32 + 0.68 * smoothstep(0.02, 0.34, abs(dy)));

  float upperSpread = mix(0.32, 0.46, smoothstep(0.12, 0.72, s));
  float lowerSpread = mix(0.36, 0.22, smoothstep(0.55, 1.0, s));
  float upperMask = smoothstep(-0.04, 0.08, d);
  float lowerMask = 1.0 - smoothstep(-0.08, 0.04, d);

  float cobaltUpper = exp(-max(0.0, d) / upperSpread) * upperMask;
  float cobaltLower = exp(-max(0.0, -d) / lowerSpread) * lowerMask;
  float deepWash = exp(-pow(d / 0.58, 2.0)) * 0.48;

  float secondArcY = -pow(rp.x + 0.25, 2.0) * 0.32 + 0.26 + sin(rp.x * 1.3 + t * 0.9 + s * 3.1) * 0.05;
  float d2 = rp.y - secondArcY + silkWarp * 0.55;
  float auroraArc = exp(-pow(d2 / 0.16, 2.0)) * smoothstep(0.15, 0.75, sin(s * 3.14159) * 0.7 + 0.35);

  float spineWidth = 0.040 + (1.0 - twist) * 0.032;
  float iceSpine = exp(-pow(d / spineWidth, 2.0));
  float coralCrease = exp(-pow((d + 0.024) / 0.052, 2.0)) * (0.44 + 0.82 * twist + 0.38 * smoothstep(0.58, 1.0, s));
  float coralHalo = exp(-pow((d + 0.045) / 0.15, 2.0)) * (0.22 + 0.46 * twist);
  float aquaRim = exp(-pow((d - 0.062) / 0.072, 2.0)) * (0.26 + 0.42 * auroraArc + 0.18 * smoothstep(-0.4, 0.5, rp.x));

  float eclipseMask = smoothstep(-0.01, -0.24, d) * smoothstep(0.58, 0.98, s);
  float foldShade = smoothstep(0.0, 0.13, -d) * exp(-pow((rp.x - pinchX + 0.24) * 1.35, 2.0)) * (1.0 - smoothstep(0.55, 0.9, s));

  vec3 spaceVoid = vec3(0.016, 0.024, 0.052);
  vec3 midnightBlue = vec3(0.048, 0.118, 0.335);
  vec3 royalCobalt = vec3(0.125, 0.385, 0.920);
  vec3 iceCyan = vec3(0.420, 0.725, 1.000);
  vec3 prismMint = vec3(0.240, 0.800, 0.680);
  vec3 moltenCoral = vec3(1.000, 0.405, 0.220);
  vec3 warmPeach = vec3(1.000, 0.675, 0.455);

  vec3 col = spaceVoid;
  col += midnightBlue * (0.44 + deepWash * 0.92 + 0.24 * fbm(p * 1.45 + vec2(t * 0.12, s * 1.1)));
  col += royalCobalt * (cobaltUpper * 0.78 + cobaltLower * 0.62 + auroraArc * 0.32);
  col += iceCyan * (iceSpine * 0.54 + auroraArc * 0.16);
  col += prismMint * (aquaRim * 0.32 + auroraArc * 0.12);
  col += moltenCoral * coralHalo * 0.52;
  col += mix(moltenCoral, warmPeach, 0.46) * coralCrease * 0.84;

  float cursorDist = length(p - m * 1.45);
  float cursorField = exp(-cursorDist * 1.95) * 0.18;
  col += mix(royalCobalt, moltenCoral, 0.32 + 0.25 * twist) * cursorField;

  col *= (1.0 - foldShade * 0.54);
  col *= (1.0 - eclipseMask * 0.78);

  float vig = smoothstep(1.42, 0.16, length(p * vec2(0.70, 0.92)));
  col *= (0.48 + 0.52 * vig);

  float pageLift = mix(0.84, 0.62, smoothstep(0.06, 0.28, s));
  pageLift = mix(pageLift, 0.74, smoothstep(0.66, 0.92, s));
  float dimFactor = mix(1.0, 0.66, uDim);
  col *= pageLift * dimFactor;

  col = col / (vec3(1.0) + col * 0.68);

  float grain = (hash12(gl_FragCoord.xy + fract(uTime * 0.28) * 37.0) - 0.5) * 0.042;
  col = max(vec3(0.014, 0.020, 0.042), col + vec3(grain));

  gl_FragColor = vec4(col, 1.0);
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
        antialias: false,
        alpha: false,
        powerPreference: "high-performance",
        preserveDrawingBuffer: false,
      });
    } catch {
      setFallbackCss(true);
      mq.removeEventListener("change", onMq);
      return;
    }

    setFallbackCss(false);
    renderer.setClearColor(0x04060d, 1);

    const scene = new THREE.Scene();
    const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);

    const sharedMouse = new THREE.Vector2(0, 0);
    const uniforms = {
      uRes: { value: new THREE.Vector2(window.innerWidth, window.innerHeight) },
      uTime: { value: 0 },
      uScroll: { value: 0 },
      uVelocity: { value: 0 },
      uMouse: { value: sharedMouse },
      uDim: { value: dimTargetRef.current },
    };

    const quadGeo = new THREE.PlaneGeometry(2, 2);
    const quadMat = new THREE.ShaderMaterial({
      vertexShader: PRISM_VERT,
      fragmentShader: PRISM_FRAG,
      uniforms,
      depthWrite: false,
      depthTest: false,
    });
    scene.add(new THREE.Mesh(quadGeo, quadMat));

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
      const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      renderer.setPixelRatio(dpr);
      renderer.setSize(w, h, false);
      uniforms.uRes.value.set(w * dpr, h * dpr);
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
      velocity = Math.max(-2.0, Math.min(2.0, velocity + dy * 0.012));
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

        scrollCur += (scrollTarget - scrollCur) * (reduced ? 1 : Math.min(1, step * 7.0));
        velocity *= reduced ? 0 : Math.pow(0.08, step);

        uniforms.uTime.value = reduced ? 1.2 : elapsed;
        uniforms.uScroll.value = reduced ? scrollTarget * 0.35 : scrollCur;
        uniforms.uVelocity.value = reduced ? 0 : velocity;
        uniforms.uDim.value += (dimTargetRef.current - uniforms.uDim.value) * Math.min(1, step * 6.0);
        sharedMouse.lerp(reduced ? new THREE.Vector2(0, 0) : mouseTarget, Math.min(1, step * 4.5));

        if (barRef.current) {
          barRef.current.style.transform = `scaleX(${Math.max(0, Math.min(1, scrollCur)).toFixed(4)})`;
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
      quadGeo.dispose();
      quadMat.dispose();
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
          background: fallbackCss
            ? "radial-gradient(ellipse 74% 46% at 62% 48%, rgba(255, 107, 61, 0.24), rgba(32, 98, 235, 0.34) 38%, rgba(12, 30, 84, 0.46) 68%, #04060d 100%)"
            : "#04060d",
        }}
      >
        <div ref={hostRef} style={{ position: "absolute", inset: 0 }} />
        <div
          style={{
            position: "absolute",
            inset: 0,
            background:
              "linear-gradient(90deg, rgba(4, 6, 13, 0.56) 0%, rgba(4, 6, 13, 0.18) 44%, rgba(4, 6, 13, 0.04) 100%)",
          }}
        />
        <div
          style={{
            position: "absolute",
            inset: 0,
            backgroundColor: "#04060d",
            opacity: dimmed ? 0.22 : 0,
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
            background: "linear-gradient(90deg, var(--structure) 0%, var(--signal) 56%, var(--amber) 100%)",
            opacity: 0.85,
          }}
        />
      </div>
    </>
  );
}
