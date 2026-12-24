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
  vec2 m = uMouse * aspect * 0.36;

  float t = uTime * 0.22;
  float s = uScroll;
  float vel = clamp(uVelocity, -1.8, 1.8);

  float tilt = mix(-0.34, 0.26, smoothstep(0.0, 0.55, s));
  tilt = mix(tilt, -0.14, smoothstep(0.55, 1.0, s));
  tilt += m.x * 0.16;

  float cs = cos(tilt);
  float sn = sin(tilt);
  vec2 rp = mat2(cs, -sn, sn, cs) * (p - vec2(m.x * 0.18, m.y * 0.14));

  float pinchX = mix(0.12, -0.16, smoothstep(0.0, 0.5, s)) + m.x * 0.22;
  float twist = exp(-pow((rp.x - pinchX) * 2.1, 2.0));
  float arch = -pow(rp.x - pinchX * 0.5, 2.0) * mix(0.16, 0.38, smoothstep(0.35, 0.95, s));
  float drift = sin(rp.x * 1.85 - t * 1.35 + s * 4.4) * (0.065 + abs(vel) * 0.025);
  float foldOffset = mix(0.06, -0.06, smoothstep(0.0, 0.65, s)) + mix(0.0, -0.16, smoothstep(0.65, 1.0, s));

  float creaseY = arch + drift + foldOffset + (rp.x - pinchX) * 0.08 * (1.0 - twist);
  float dy = rp.y - creaseY;

  float warp = (fbm(rp * 1.9 + vec2(t * 0.35, -t * 0.22 + s * 1.6)) - 0.5) * 0.14;
  float d = dy + warp * (0.35 + 0.65 * smoothstep(0.02, 0.35, abs(dy)));

  float upperSpread = mix(0.28, 0.42, smoothstep(0.15, 0.75, s));
  float lowerSpread = mix(0.34, 0.20, smoothstep(0.55, 1.0, s));
  float upperMask = smoothstep(-0.04, 0.08, d);
  float lowerMask = 1.0 - smoothstep(-0.08, 0.04, d);

  float cobaltUpper = exp(-max(0.0, d) / upperSpread) * upperMask;
  float cobaltLower = exp(-max(0.0, -d) / lowerSpread) * lowerMask;
  float broadCobalt = exp(-pow(d / 0.52, 2.0)) * 0.42;

  float sharpSpine = exp(-pow(d / (0.036 + (1.0 - twist) * 0.028), 2.0));
  float coralZone = exp(-pow((d + 0.022) / 0.048, 2.0)) * (0.38 + 0.82 * twist + 0.35 * smoothstep(0.62, 1.0, s));
  float coralWide = exp(-pow((d + 0.04) / 0.13, 2.0)) * (0.18 + 0.45 * twist);
  float mintZone = exp(-pow((d - 0.055) / 0.065, 2.0)) * (0.28 + 0.45 * sin(s * 3.14159) + 0.2 * smoothstep(-0.4, 0.5, rp.x));

  float eclipseShadow = smoothstep(-0.01, -0.22, d) * smoothstep(0.58, 0.98, s);
  float foldShadow = smoothstep(0.0, 0.12, -d) * exp(-pow((rp.x - pinchX + 0.25) * 1.4, 2.0)) * (1.0 - smoothstep(0.55, 0.9, s));

  vec3 spaceVoid = vec3(0.014, 0.021, 0.048);
  vec3 deepIndigo = vec3(0.042, 0.105, 0.295);
  vec3 cobalt = vec3(0.105, 0.345, 0.855);
  vec3 iceBlue = vec3(0.42, 0.70, 0.98);
  vec3 prismMint = vec3(0.24, 0.78, 0.64);
  vec3 coral = vec3(0.98, 0.38, 0.20);
  vec3 peach = vec3(1.0, 0.68, 0.46);

  vec3 col = spaceVoid;
  col += deepIndigo * (0.38 + broadCobalt * 0.85 + 0.25 * fbm(p * 1.5 + vec2(0.0, s * 1.2)));
  col += cobalt * (cobaltUpper * 0.72 + cobaltLower * 0.56);
  col += iceBlue * sharpSpine * 0.56;
  col += prismMint * mintZone * 0.34;
  col += coral * coralWide * 0.55;
  col += mix(coral, peach, 0.48) * coralZone * 0.82;

  float cursorDist = length(p - m * 1.5);
  float cursorAura = exp(-cursorDist * 2.1) * 0.16;
  col += mix(cobalt, coral, 0.35) * cursorAura;

  col *= (1.0 - foldShadow * 0.52);
  col *= (1.0 - eclipseShadow * 0.78);

  float vig = smoothstep(1.35, 0.18, length(p * vec2(0.72, 0.95)));
  col *= (0.48 + 0.52 * vig);

  float pageLift = mix(0.86, 0.62, smoothstep(0.06, 0.28, s));
  pageLift = mix(pageLift, 0.72, smoothstep(0.68, 0.94, s));
  float dimFactor = mix(1.0, 0.68, uDim);
  col *= pageLift * dimFactor;

  col = col / (vec3(1.0) + col * 0.62);

  float grain = (hash12(gl_FragCoord.xy + fract(uTime * 0.35) * 47.0) - 0.5) * 0.046;
  col = max(vec3(0.012, 0.017, 0.036), col + vec3(grain));

  gl_FragColor = vec4(col, 1.0);
}
`;

function createStarFlareTexture(): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = 64;
  c.height = 64;
  const ctx = c.getContext("2d")!;
  ctx.clearRect(0, 0, 64, 64);

  const rad = ctx.createRadialGradient(32, 32, 0, 32, 32, 16);
  rad.addColorStop(0, "rgba(255, 250, 244, 1)");
  rad.addColorStop(0.28, "rgba(212, 232, 255, 0.65)");
  rad.addColorStop(1, "rgba(134, 197, 255, 0)");
  ctx.fillStyle = rad;
  ctx.fillRect(0, 0, 64, 64);

  const horiz = ctx.createLinearGradient(0, 32, 64, 32);
  horiz.addColorStop(0, "rgba(255,255,255,0)");
  horiz.addColorStop(0.5, "rgba(255,255,255,0.92)");
  horiz.addColorStop(1, "rgba(255,255,255,0)");
  ctx.fillStyle = horiz;
  ctx.fillRect(2, 31, 60, 2);

  const vert = ctx.createLinearGradient(32, 0, 32, 64);
  vert.addColorStop(0, "rgba(255,255,255,0)");
  vert.addColorStop(0.5, "rgba(255,255,255,0.92)");
  vert.addColorStop(1, "rgba(255,255,255,0)");
  ctx.fillStyle = vert;
  ctx.fillRect(31, 2, 2, 60);

  const tex = new THREE.CanvasTexture(c);
  tex.needsUpdate = true;
  return tex;
}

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

    const bgScene = new THREE.Scene();
    const bgCam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);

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
    bgScene.add(new THREE.Mesh(quadGeo, quadMat));

    const fxScene = new THREE.Scene();
    const fxCam = new THREE.PerspectiveCamera(45, 1, 0.1, 50);
    fxCam.position.set(0, 0, 6.2);

    const fxRig = new THREE.Group();
    fxScene.add(fxRig);

    const isNarrow = window.innerWidth < 768;
    const dustCount = isNarrow ? 340 : 780;
    const dustBase = new Float32Array(dustCount * 3);
    const dustPos = new Float32Array(dustCount * 3);
    const dustCol = new Float32Array(dustCount * 3);
    const cStar = new THREE.Color(0xebf3ff);
    const cCobalt = new THREE.Color(0x6eaeff);
    const cCoral = new THREE.Color(0xff8e66);
    const tmpC = new THREE.Color();

    for (let i = 0; i < dustCount; i++) {
      const u = (i * 0.6180339887) % 1;
      const v = ((i * 0.3819660113 + Math.sin(i * 2.1) * 0.25) % 1 + 1) % 1;
      const bx = (u - 0.5) * 11.5;
      const by = (v - 0.5) * 6.8;
      const bz = -2.2 + ((i % 29) / 29) * 3.4;
      dustBase[i * 3] = bx;
      dustBase[i * 3 + 1] = by;
      dustBase[i * 3 + 2] = bz;
      dustPos[i * 3] = bx;
      dustPos[i * 3 + 1] = by;
      dustPos[i * 3 + 2] = bz;

      if (i % 7 === 0) tmpC.copy(cCoral);
      else if (i % 3 === 0) tmpC.copy(cCobalt);
      else tmpC.copy(cStar);

      dustCol[i * 3] = tmpC.r;
      dustCol[i * 3 + 1] = tmpC.g;
      dustCol[i * 3 + 2] = tmpC.b;
    }

    const dustGeo = new THREE.BufferGeometry();
    const dustAttr = new THREE.BufferAttribute(dustPos, 3);
    dustGeo.setAttribute("position", dustAttr);
    dustGeo.setAttribute("color", new THREE.BufferAttribute(dustCol, 3));
    const dustMat = new THREE.PointsMaterial({
      size: 0.026,
      vertexColors: true,
      transparent: true,
      opacity: 0.56,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const dustPoints = new THREE.Points(dustGeo, dustMat);
    fxRig.add(dustPoints);

    const flareTex = createStarFlareTexture();
    const flareSprites: Array<{ sp: THREE.Sprite; base: THREE.Vector3; phase: number; size: number }> = [];
    const flareCount = isNarrow ? 7 : 14;
    const flareMats: THREE.SpriteMaterial[] = [];

    for (let i = 0; i < flareCount; i++) {
      const u = (i + 0.5) / flareCount;
      const mat = new THREE.SpriteMaterial({
        map: flareTex,
        color: i % 4 === 0 ? 0xffcaa8 : 0xe4f1ff,
        transparent: true,
        opacity: 0.55,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      });
      const sp = new THREE.Sprite(mat);
      const bx = (u - 0.5) * 9.2 + Math.sin(i * 3.1) * 0.6;
      const by = Math.cos(i * 2.3) * 1.45 - 0.1;
      const bz = -0.6 + (i % 5) * 0.25;
      const sz = i === 4 || i === 9 ? 0.58 : 0.28 + (i % 3) * 0.11;
      sp.position.set(bx, by, bz);
      sp.scale.set(sz, sz, 1);
      fxRig.add(sp);
      flareMats.push(mat);
      flareSprites.push({ sp, base: new THREE.Vector3(bx, by, bz), phase: i * 1.37, size: sz });
    }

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
      fxCam.aspect = w / h;
      fxCam.updateProjectionMatrix();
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

    const renderFrame = () => {
      renderer.autoClear = true;
      renderer.render(bgScene, bgCam);
      renderer.autoClear = false;
      renderer.clearDepth();
      renderer.render(fxScene, fxCam);
    };

    const onRouteSync = () => {
      lastScrollY = window.scrollY;
      velocity = 0;
      resize();
      onScroll();
      if (!contextLost && !renderer.getContext().isContextLost()) {
        renderFrame();
      }
    };

    const onVisibility = () => {
      if (!document.hidden && !contextLost) {
        if (renderer.getContext().isContextLost()) {
          setMountKey((k) => k + 1);
        } else {
          resize();
          renderFrame();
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

        fxRig.position.x = -sharedMouse.x * 0.32;
        fxRig.position.y = -sharedMouse.y * 0.22 + (scrollCur - 0.5) * 0.85;
        fxRig.rotation.z = Math.sin(scrollCur * Math.PI) * 0.06;

        if (!reduced) {
          const mx = sharedMouse.x * 4.4;
          const my = sharedMouse.y * 2.6;
          for (let i = 0; i < dustCount; i++) {
            const i3 = i * 3;
            const bx = dustBase[i3];
            const by = dustBase[i3 + 1];
            const bz = dustBase[i3 + 2];
            const dx = bx - mx;
            const dy = by - my;
            const push = Math.min(0.32, 0.16 / (dx * dx + dy * dy + 0.55));
            dustPos[i3] = bx + dx * push;
            dustPos[i3 + 1] = by + Math.sin(elapsed * 0.45 + bx * 0.8 + scrollCur * 4.0) * 0.08 + dy * push;
            dustPos[i3 + 2] = bz;
          }
          dustAttr.needsUpdate = true;
        }

        const dimScale = 1 - uniforms.uDim.value * 0.35;
        dustMat.opacity = 0.52 * dimScale;

        for (let i = 0; i < flareSprites.length; i++) {
          const f = flareSprites[i];
          const twinkle = reduced ? 0.65 : 0.42 + 0.58 * (0.5 + 0.5 * Math.sin(elapsed * 1.45 + f.phase));
          const sm = f.sp.material as THREE.SpriteMaterial;
          sm.opacity = twinkle * 0.72 * dimScale;
          const sc = f.size * (0.85 + twinkle * 0.28);
          f.sp.scale.set(sc, sc, 1);
          f.sp.position.y = f.base.y + Math.sin(scrollCur * Math.PI * 1.5 + f.phase) * 0.28;
        }

        if (barRef.current) {
          barRef.current.style.transform = `scaleX(${Math.max(0, Math.min(1, scrollCur)).toFixed(4)})`;
        }

        renderFrame();
      }
      raf = window.requestAnimationFrame(tick);
    };

    renderFrame();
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
      dustGeo.dispose();
      dustMat.dispose();
      flareTex.dispose();
      for (const fm of flareMats) fm.dispose();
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
            ? "radial-gradient(ellipse 74% 46% at 62% 48%, rgba(255, 109, 63, 0.24), rgba(30, 92, 230, 0.34) 36%, rgba(10, 26, 66, 0.45) 66%, #04060d 100%)"
            : "#04060d",
        }}
      >
        <div ref={hostRef} style={{ position: "absolute", inset: 0 }} />
        <div
          style={{
            position: "absolute",
            inset: 0,
            background:
              "linear-gradient(90deg, rgba(4, 6, 13, 0.52) 0%, rgba(4, 6, 13, 0.16) 44%, rgba(4, 6, 13, 0.04) 100%)",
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
