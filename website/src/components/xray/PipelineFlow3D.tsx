import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { Eye, Focus, Pause, Play, RotateCcw, SkipBack, SkipForward, ZoomIn, ZoomOut } from "lucide-react";
import rawTrace from "../../data/demo-trace.json";
import type { DemoTrace } from "./xrayTypes";

const TRACE = rawTrace as unknown as DemoTrace;

interface PipelineStage {
  index: number;
  code: string;
  title: string;
  subtitle: string;
  metric: string;
  colorHex: number;
  accentCss: string;
  position: [number, number, number];
  cameraFocus: [number, number, number];
  details: string[];
  showPacket?: boolean;
}

const STAGES: PipelineStage[] = [
  {
    index: 0,
    code: "01",
    title: "SQLite Index",
    subtitle: "Offline AST extraction, FTS5 lexical index, and immutable OGCSR v1 graph.",
    metric: "13.7 s / 50K cold · 62–107 ms dirty sync",
    colorHex: 0x5b9eff,
    accentCss: "var(--structure-text)",
    position: [-5.4, 0.15, 0.0],
    cameraFocus: [-5.1, 1.35, 4.4],
    details: [
      "Parallel Tree-sitter ASTs (Python, JS/TS) + Universal Tags across 11 extra languages.",
      "Directory-Merkle + git dirty-path fast sync with Linux inotify watching.",
      "SHA-256 content-addressed source cache; strictly read-only on target files.",
    ],
  },
  {
    index: 1,
    code: "02",
    title: "Ranking Engine",
    subtitle: "Deterministic light_c1 by default; optional Pure-NumPy Rel-GATv2 when local weights are provisioned.",
    metric: "10.54 ms cold init · 63.36 MiB RSS · torch=False",
    colorHex: 0x94c8ff,
    accentCss: "var(--structure-text)",
    position: [-2.7, -0.05, 0.25],
    cameraFocus: [-2.5, 1.25, 4.3],
    details: [
      "MIT wheel runs deterministic light_c1 locally without bundling external model weights.",
      "Optional Pure-NumPy Rel-GATv2 matches PyTorch float32 outputs within 2.44e-6 (torch=False).",
      "40-slot frozen features-v1 combining lexical, anchor, and typed graph topology.",
    ],
  },
  {
    index: 2,
    code: "03",
    title: "Multi-Method Pack",
    subtitle: "Behavioral AST selector and concave knapsack compile connected symbols.",
    metric: "1-hop callers/callees + branch folding",
    colorHex: 0x64b8ff,
    accentCss: "var(--signal-text)",
    position: [0.0, 0.18, -0.15],
    cameraFocus: [0.0, 1.28, 4.2],
    details: [
      "Auto-bundles primary behavioral handlers with compact 1-hop intra/cross-file callees.",
      "Folds unrelated sibling blocks into exact line-numbered expand_context handles.",
      "Suppresses test files and passive type noise unless explicitly requested.",
    ],
  },
  {
    index: 3,
    code: "04",
    title: "≤ 9.8 KiB Zero-Spill Markdown",
    subtitle: "Token-native wire format stays strictly below the 10 KiB client disk-spill cap.",
    metric: "0 extra disk-spill turns · -28%+ BPE vs JSON",
    colorHex: 0xd4ecff,
    accentCss: "var(--amber)",
    position: [2.7, -0.04, 0.2],
    cameraFocus: [2.5, 1.2, 4.3],
    details: [
      "Compiles redacted source excerpts and exact 1-based line ranges into clean Markdown.",
      "Avoids client stdout-to-file spill (>10 KiB) that otherwise forces an extra read turn.",
      "Records delivered ranges post-pack so repeat queries never resend identical lines.",
    ],
    showPacket: true,
  },
  {
    index: 4,
    code: "05",
    title: "Coding Agent",
    subtitle: "Delivers verified code straight into your MCP host on Call 1.",
    metric: "1,605 B 3-tool result · 32/32 conformance",
    colorHex: 0x5b9eff,
    accentCss: "var(--structure-text)",
    position: [5.4, 0.15, 0.0],
    cameraFocus: [5.1, 1.35, 4.4],
    details: [
      "Works over STDIO or loopback Streamable HTTP across 13 MCP coding editors.",
      "Session anti-churn memory blocks redundant polls and duplicate edge replays.",
      "Follow-up inspect_symbol calls batch up to 8 symbols in a single round trip.",
    ],
    showPacket: true,
  },
];

export default function PipelineFlow3D() {
  const stageRef = useRef<HTMLDivElement | null>(null);
  const [activeIdx, setActiveIdx] = useState(0);
  const [playing, setPlaying] = useState(true);
  const [camMode, setCamMode] = useState<"overview" | "focus">("overview");
  const [zoom, setZoom] = useState(1.0);
  const [progress, setProgress] = useState(0);
  const [webglOk, setWebglOk] = useState(true);
  const [isMobile, setIsMobile] = useState(false);

  const activeIdxRef = useRef(0);
  const playingRef = useRef(true);
  const camModeRef = useRef<"overview" | "focus">("overview");
  const zoomRef = useRef(1.0);
  const progressRef = useRef(0);
  const orbitRef = useRef({ yaw: 0, pitch: 0 });
  const dragRef = useRef({ active: false, x: 0, y: 0, moved: false });
  const hoverIdxRef = useRef<number | null>(null);

  activeIdxRef.current = activeIdx;
  playingRef.current = playing;
  camModeRef.current = camMode;
  zoomRef.current = zoom;

  const adjustZoom = (delta: number) => {
    setZoom((prev) => {
      const next = Math.max(0.6, Math.min(1.85, Number((prev + delta).toFixed(2))));
      zoomRef.current = next;
      return next;
    });
  };

  useEffect(() => {
    const check = () => setIsMobile(window.innerWidth < 768);
    check();
    window.addEventListener("resize", check, { passive: true });
    return () => window.removeEventListener("resize", check);
  }, []);

  const selectStage = (idx: number, pauseAuto = true) => {
    const clamped = Math.max(0, Math.min(STAGES.length - 1, idx));
    const p = clamped / (STAGES.length - 1);
    progressRef.current = p;
    setProgress(p);
    setActiveIdx(clamped);
    if (pauseAuto) setPlaying(false);
  };

  useEffect(() => {
    if (isMobile) return;
    const host = stageRef.current;
    if (!host) return;

    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    let reduced = mq.matches;
    const onMq = () => {
      reduced = mq.matches;
      if (reduced) setPlaying(false);
    };
    mq.addEventListener("change", onMq);
    if (reduced) setPlaying(false);

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: "high-performance",
      });
    } catch {
      setWebglOk(false);
      mq.removeEventListener("change", onMq);
      return;
    }

    setWebglOk(true);
    renderer.setClearColor(0x000000, 0);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.18;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 100);
    camera.position.set(0, 2.55, 14.2);

    scene.add(new THREE.AmbientLight(0xdce8ff, 0.85));
    const keyLight = new THREE.DirectionalLight(0xffffff, 1.5);
    keyLight.position.set(5, 8, 6);
    scene.add(keyLight);

    const coralLight = new THREE.PointLight(0x64b8ff, 3.0, 14);
    coralLight.position.set(0, 1.1, 2.2);
    scene.add(coralLight);

    const cobaltLight = new THREE.PointLight(0xd4ecff, 2.0, 20);
    cobaltLight.position.set(-5.2, 1.8, 3.0);
    scene.add(cobaltLight);

    const rig = new THREE.Group();
    scene.add(rig);

    const disposables: Array<{ dispose: () => void }> = [];

    const grid = new THREE.GridHelper(20, 32, 0x243b66, 0x10182b);
    grid.position.set(0, -1.25, 0);
    const gmats = Array.isArray(grid.material) ? grid.material : [grid.material];
    for (const gm of gmats) {
      gm.transparent = true;
      gm.opacity = 0.34;
    }
    rig.add(grid);

    const stageVecs = STAGES.map((s) => new THREE.Vector3(...s.position));
    const spline = new THREE.CatmullRomCurve3(stageVecs, false, "catmullrom", 0.28);

    const railGeo = new THREE.TubeGeometry(spline, 128, 0.024, 10, false);
    const railMat = new THREE.MeshBasicMaterial({
      color: 0x5b9eff,
      transparent: true,
      opacity: 0.45,
      depthWrite: false,
    });
    rig.add(new THREE.Mesh(railGeo, railMat));

    const auraGeo = new THREE.TubeGeometry(spline, 128, 0.068, 8, false);
    const auraMat = new THREE.MeshBasicMaterial({
      color: 0x64b8ff,
      transparent: true,
      opacity: 0.18,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    rig.add(new THREE.Mesh(auraGeo, auraMat));
    disposables.push(railGeo, railMat, auraGeo, auraMat);

    const baseDiskGeo = new THREE.RingGeometry(0.72, 0.78, 48);
    const hitGeo = new THREE.SphereGeometry(1.05, 12, 12);
    const hitMat = new THREE.MeshBasicMaterial({ visible: false });
    disposables.push(baseDiskGeo, hitGeo, hitMat);

    interface ModuleRig {
      root: THREE.Group;
      spinner: THREE.Group;
      baseMat: THREE.MeshBasicMaterial;
      emissives: THREE.MeshStandardMaterial[];
      wires: THREE.MeshBasicMaterial[];
    }

    const modules: ModuleRig[] = [];
    const hitTargets: THREE.Mesh[] = [];

    const slabGeo = new THREE.BoxGeometry(0.95, 0.08, 0.65);
    const nodeGeo = new THREE.SphereGeometry(0.11, 16, 16);
    const bracketGeo = new THREE.TorusGeometry(0.62, 0.022, 10, 48);
    const cardGeo = new THREE.BoxGeometry(0.86, 1.08, 0.08);
    const lineGeo = new THREE.BoxGeometry(0.56, 0.055, 0.09);
    const portalGeo = new THREE.TorusGeometry(0.68, 0.04, 16, 64);
    const coreGeo = new THREE.OctahedronGeometry(0.32, 1);
    disposables.push(slabGeo, nodeGeo, bracketGeo, cardGeo, lineGeo, portalGeo, coreGeo);

    for (const st of STAGES) {
      const root = new THREE.Group();
      root.position.set(...st.position);
      rig.add(root);

      const baseMat = new THREE.MeshBasicMaterial({
        color: st.colorHex,
        transparent: true,
        opacity: 0.35,
        side: THREE.DoubleSide,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      });
      const disk = new THREE.Mesh(baseDiskGeo, baseMat);
      disk.rotation.x = -Math.PI / 2;
      disk.position.y = -0.95;
      root.add(disk);

      const spinner = new THREE.Group();
      root.add(spinner);

      const emissives: THREE.MeshStandardMaterial[] = [];
      const wires: THREE.MeshBasicMaterial[] = [];

      if (st.index === 0) {
        for (let k = 0; k < 4; k++) {
          const mat = new THREE.MeshStandardMaterial({
            color: 0x5b9eff,
            emissive: 0x5b9eff,
            emissiveIntensity: 0.36,
            roughness: 0.25,
            metalness: 0.35,
            transparent: true,
            opacity: 0.85,
          });
          const slab = new THREE.Mesh(slabGeo, mat);
          slab.position.y = -0.42 + k * 0.28;
          slab.rotation.y = k * 0.14;
          spinner.add(slab);
          emissives.push(mat);
          disposables.push(mat);
        }
      } else if (st.index === 1) {
        const pts: THREE.Vector3[] = [];
        for (let k = 0; k < 7; k++) {
          const ang = (k / 7) * Math.PI * 2;
          const r = k === 0 ? 0 : 0.56;
          const y = k === 0 ? 0 : (k % 2 === 0 ? 0.26 : -0.26);
          const v = new THREE.Vector3(Math.cos(ang) * r, y, Math.sin(ang) * r);
          pts.push(v);
          const mat = new THREE.MeshStandardMaterial({
            color: k === 0 ? 0xd8eeff : 0x64b8ff,
            emissive: k === 0 ? 0x64b8ff : 0x3b82f6,
            emissiveIntensity: 0.58,
            roughness: 0.2,
            metalness: 0.3,
          });
          const m = new THREE.Mesh(nodeGeo, mat);
          m.position.copy(v);
          if (k === 0) m.scale.setScalar(1.45);
          spinner.add(m);
          emissives.push(mat);
          disposables.push(mat);
        }
        const edgePts: number[] = [];
        for (let k = 1; k < pts.length; k++) {
          edgePts.push(pts[0].x, pts[0].y, pts[0].z, pts[k].x, pts[k].y, pts[k].z);
          const nxt = pts[k === pts.length - 1 ? 1 : k + 1];
          edgePts.push(pts[k].x, pts[k].y, pts[k].z, nxt.x, nxt.y, nxt.z);
        }
        const lg = new THREE.BufferGeometry();
        lg.setAttribute("position", new THREE.Float32BufferAttribute(edgePts, 3));
        const lm = new THREE.LineBasicMaterial({ color: 0x94c8ff, transparent: true, opacity: 0.55 });
        spinner.add(new THREE.LineSegments(lg, lm));
        disposables.push(lg, lm);
      } else if (st.index === 2) {
        const coreMat = new THREE.MeshStandardMaterial({
          color: 0x64b8ff,
          emissive: 0x64b8ff,
          emissiveIntensity: 0.68,
          roughness: 0.2,
          metalness: 0.35,
        });
        spinner.add(new THREE.Mesh(coreGeo, coreMat));
        emissives.push(coreMat);
        disposables.push(coreMat);

        for (let k = 0; k < 2; k++) {
          const wm = new THREE.MeshBasicMaterial({
            color: k === 0 ? 0xd4ecff : 0x5b9eff,
            transparent: true,
            opacity: 0.55,
            blending: THREE.AdditiveBlending,
            depthWrite: false,
          });
          const ring = new THREE.Mesh(bracketGeo, wm);
          ring.rotation.set(k === 0 ? 0.65 : -0.65, k * 1.2, 0.3);
          spinner.add(ring);
          wires.push(wm);
          disposables.push(wm);
        }
      } else if (st.index === 3) {
        const cardMat = new THREE.MeshStandardMaterial({
          color: 0x162442,
          emissive: 0x5b9eff,
          emissiveIntensity: 0.22,
          roughness: 0.25,
          metalness: 0.45,
          transparent: true,
          opacity: 0.88,
        });
        spinner.add(new THREE.Mesh(cardGeo, cardMat));
        emissives.push(cardMat);
        disposables.push(cardMat);

        for (let k = 0; k < 5; k++) {
          const lm = new THREE.MeshStandardMaterial({
            color: k === 1 ? 0x64b8ff : 0xf7faff,
            emissive: k === 1 ? 0x64b8ff : 0x9eb8de,
            emissiveIntensity: 0.62,
            roughness: 0.2,
          });
          const bar = new THREE.Mesh(lineGeo, lm);
          bar.position.set(k % 2 === 0 ? -0.05 : 0.04, 0.34 - k * 0.17, 0.02);
          bar.scale.x = k === 0 ? 0.72 : k === 4 ? 0.55 : 1.0;
          spinner.add(bar);
          emissives.push(lm);
          disposables.push(lm);
        }
      } else {
        const pm = new THREE.MeshStandardMaterial({
          color: 0x5b9eff,
          emissive: 0x5b9eff,
          emissiveIntensity: 0.52,
          roughness: 0.22,
          metalness: 0.4,
        });
        spinner.add(new THREE.Mesh(portalGeo, pm));
        const cm = new THREE.MeshStandardMaterial({
          color: 0xd8eeff,
          emissive: 0x64b8ff,
          emissiveIntensity: 0.72,
          roughness: 0.18,
          metalness: 0.3,
        });
        const core = new THREE.Mesh(coreGeo, cm);
        core.scale.setScalar(0.82);
        spinner.add(core);
        emissives.push(pm, cm);
        disposables.push(pm, cm);
      }

      const hit = new THREE.Mesh(hitGeo, hitMat);
      hit.userData = { stageIndex: st.index };
      root.add(hit);
      hitTargets.push(hit);

      disposables.push(baseMat);
      modules.push({ root, spinner, baseMat, emissives, wires });
    }

    const pulseCount = 48;
    const pulseGeo = new THREE.SphereGeometry(0.058, 10, 10);
    const pulseMat = new THREE.MeshBasicMaterial({
      color: 0xffffff,
      transparent: true,
      opacity: 0.96,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const pulses = new THREE.InstancedMesh(pulseGeo, pulseMat, pulseCount);
    const cCoral = new THREE.Color(0x64b8ff);
    const cAmber = new THREE.Color(0xd8eeff);
    const cCobalt = new THREE.Color(0x9eb8de);
    const tmpC = new THREE.Color();
    for (let i = 0; i < pulseCount; i++) {
      const f = i / pulseCount;
      if (f < 0.36) tmpC.copy(cCobalt);
      else if (f < 0.72) tmpC.copy(cCoral);
      else tmpC.copy(cAmber);
      pulses.setColorAt(i, tmpC);
    }
    if (pulses.instanceColor) pulses.instanceColor.needsUpdate = true;
    rig.add(pulses);
    disposables.push(pulseGeo, pulseMat);

    const canvas = renderer.domElement;
    canvas.style.display = "block";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    host.innerHTML = "";
    host.appendChild(canvas);

    let contextLost = false;
    const onLost = (e: Event) => {
      e.preventDefault();
      contextLost = true;
      setWebglOk(false);
    };
    const onRestored = () => {
      contextLost = false;
      setWebglOk(true);
    };
    canvas.addEventListener("webglcontextlost", onLost, false);
    canvas.addEventListener("webglcontextrestored", onRestored, false);

    let resizeRaf = 0;
    const resize = () => {
      const r = host.getBoundingClientRect();
      const w = Math.max(280, Math.floor(r.width));
      const h = Math.max(280, Math.floor(r.height));
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    };
    const scheduleResize = () => {
      if (resizeRaf) window.cancelAnimationFrame(resizeRaf);
      resizeRaf = window.requestAnimationFrame(() => {
        resizeRaf = 0;
        resize();
      });
    };

    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();

    const onDown = (e: PointerEvent) => {
      dragRef.current = { active: true, x: e.clientX, y: e.clientY, moved: false };
      host.setPointerCapture(e.pointerId);
      host.style.cursor = "grabbing";
    };
    const onMove = (e: PointerEvent) => {
      const r = host.getBoundingClientRect();
      pointer.set(
        ((e.clientX - r.left) / Math.max(1, r.width)) * 2 - 1,
        -(((e.clientY - r.top) / Math.max(1, r.height)) * 2 - 1)
      );
      if (dragRef.current.active) {
        const dx = e.clientX - dragRef.current.x;
        const dy = e.clientY - dragRef.current.y;
        if (Math.abs(dx) + Math.abs(dy) > 2) dragRef.current.moved = true;
        orbitRef.current.yaw = Math.max(-0.55, Math.min(0.55, orbitRef.current.yaw + dx * 0.0045));
        orbitRef.current.pitch = Math.max(-0.35, Math.min(0.35, orbitRef.current.pitch + dy * 0.004));
        dragRef.current.x = e.clientX;
        dragRef.current.y = e.clientY;
        return;
      }
      raycaster.setFromCamera(pointer, camera);
      const hits = raycaster.intersectObjects(hitTargets);
      hoverIdxRef.current = hits.length > 0 ? Number(hits[0].object.userData.stageIndex) : null;
      host.style.cursor = hoverIdxRef.current !== null ? "pointer" : "grab";
    };
    const onUp = (e: PointerEvent) => {
      const clicked = !dragRef.current.moved;
      dragRef.current.active = false;
      if (clicked) {
        const r = host.getBoundingClientRect();
        pointer.set(
          ((e.clientX - r.left) / Math.max(1, r.width)) * 2 - 1,
          -(((e.clientY - r.top) / Math.max(1, r.height)) * 2 - 1)
        );
        raycaster.setFromCamera(pointer, camera);
        const hits = raycaster.intersectObjects(hitTargets);
        if (hits.length > 0) {
          const hitIdx = Number(hits[0].object.userData.stageIndex);
          if (Number.isFinite(hitIdx)) selectStage(hitIdx, true);
        }
      }
      host.style.cursor = hoverIdxRef.current !== null ? "pointer" : "grab";
    };

    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      adjustZoom(e.deltaY > 0 ? 0.14 : -0.14);
    };

    host.addEventListener("pointerdown", onDown);
    host.addEventListener("pointermove", onMove);
    host.addEventListener("pointerup", onUp);
    host.addEventListener("wheel", onWheel, { passive: false });

    let visible = true;
    let raf = 0;
    let running = false;
    let prevNow = performance.now();
    let elapsed = 0;
    let uiSyncAccum = 0;

    const stopLoop = () => {
      if (running) {
        window.cancelAnimationFrame(raf);
        raf = 0;
        running = false;
      }
    };

    const dummy = new THREE.Object3D();
    const pt = new THREE.Vector3();
    const targetCamPos = new THREE.Vector3();
    const targetLookAt = new THREE.Vector3();
    const currentLookAt = new THREE.Vector3(0, 0, 0);

    const tick = (now: number) => {
      if (!visible || document.hidden || contextLost) {
        running = false;
        raf = 0;
        return;
      }
      const step = Math.min(0.05, Math.max(0.001, (now - prevNow) * 0.001));
      prevNow = now;
      if (!reduced) elapsed += step;

      if (playingRef.current && !reduced) {
        progressRef.current = (progressRef.current + step * 0.062) % 1;
        uiSyncAccum += step;
        if (uiSyncAccum >= 0.07) {
          uiSyncAccum = 0;
          const p = progressRef.current;
          setProgress(p);
          const nextIdx = Math.min(STAGES.length - 1, Math.round(p * (STAGES.length - 1)));
          if (nextIdx !== activeIdxRef.current) setActiveIdx(nextIdx);
        }
      }

      const p = progressRef.current;
      const floatIdx = p * (STAGES.length - 1);
      const i0 = Math.floor(floatIdx);
      const i1 = Math.min(STAGES.length - 1, i0 + 1);
      const frac = floatIdx - i0;
      const smoothFrac = frac * frac * (3 - 2 * frac);
      const s0 = STAGES[i0];
      const s1 = STAGES[i1];

      const zFactor = zoomRef.current;
      if (camModeRef.current === "overview") {
        targetCamPos.set(
          orbitRef.current.yaw * 5.2 + Math.sin(elapsed * 0.25) * 0.35,
          2.45 * zFactor - orbitRef.current.pitch * 2.6,
          14.2 * zFactor
        );
        targetLookAt.set(0, -0.05, 0);
      } else {
        targetCamPos.set(
          THREE.MathUtils.lerp(s0.cameraFocus[0], s1.cameraFocus[0], smoothFrac) + orbitRef.current.yaw * 3.0,
          THREE.MathUtils.lerp(s0.cameraFocus[1], s1.cameraFocus[1], smoothFrac) * zFactor - orbitRef.current.pitch * 2.0,
          THREE.MathUtils.lerp(s0.cameraFocus[2], s1.cameraFocus[2], smoothFrac) * 1.25 * zFactor
        );
        targetLookAt.set(
          THREE.MathUtils.lerp(s0.position[0], s1.position[0], smoothFrac),
          THREE.MathUtils.lerp(s0.position[1], s1.position[1], smoothFrac),
          THREE.MathUtils.lerp(s0.position[2], s1.position[2], smoothFrac)
        );
      }

      const damp = 1 - Math.exp(-step * 5.6);
      camera.position.lerp(targetCamPos, damp);
      currentLookAt.lerp(targetLookAt, damp);
      camera.lookAt(currentLookAt);

      spline.getPointAt(Math.max(0.01, Math.min(0.99, p)), pt);
      coralLight.position.lerp(new THREE.Vector3(pt.x, pt.y + 1.15, pt.z + 2.1), damp);

      for (let i = 0; i < modules.length; i++) {
        const mod = modules[i];
        const dist = Math.abs(floatIdx - i);
        const hovered = hoverIdxRef.current === i;
        const focus = Math.max(hovered ? 0.85 : 0, 1 - dist * 1.1);
        const targetSc = 0.88 + focus * 0.32;
        mod.root.scale.lerp(pt.set(targetSc, targetSc, targetSc), damp);
        mod.spinner.rotation.y = (reduced ? 0.3 : elapsed * (0.42 + focus * 0.55)) + i * 0.55;
        mod.spinner.position.y = Math.sin((reduced ? 0 : elapsed * 1.4) + i * 1.1) * (0.06 + focus * 0.05);
        mod.baseMat.opacity = 0.22 + focus * 0.62;
        for (const em of mod.emissives) em.emissiveIntensity = 0.28 + focus * 0.72;
        for (const wm of mod.wires) wm.opacity = 0.28 + focus * 0.55;
      }

      for (let i = 0; i < pulseCount; i++) {
        const u = ((i / pulseCount) + (reduced ? p : elapsed * 0.16)) % 1;
        spline.getPointAt(u, pt);
        const wave = Math.sin(u * Math.PI * 7 + elapsed * 3.4) * 0.065;
        dummy.position.set(pt.x, pt.y + wave, pt.z + Math.cos(u * Math.PI * 5 + i) * 0.055);
        const headBoost = Math.abs(u - p) < 0.07 ? 1.7 : 0.82;
        dummy.scale.setScalar(headBoost);
        dummy.updateMatrix();
        pulses.setMatrixAt(i, dummy.matrix);
      }
      pulses.instanceMatrix.needsUpdate = true;

      renderer.render(scene, camera);
      raf = window.requestAnimationFrame(tick);
    };

    const startLoop = () => {
      if (running || !visible || document.hidden || contextLost) return;
      running = true;
      prevNow = performance.now();
      raf = window.requestAnimationFrame(tick);
    };

    const io = new IntersectionObserver(
      (entries) => {
        visible = entries.some((e) => e.isIntersecting);
        if (visible) startLoop();
        else stopLoop();
      },
      { threshold: 0.05 }
    );
    io.observe(host);

    const onVisibility = () => {
      if (document.hidden) stopLoop();
      else startLoop();
    };
    document.addEventListener("visibilitychange", onVisibility);

    const ro = new ResizeObserver(scheduleResize);
    ro.observe(host);
    resize();

    renderer.render(scene, camera);
    startLoop();

    return () => {
      stopLoop();
      if (resizeRaf) window.cancelAnimationFrame(resizeRaf);
      mq.removeEventListener("change", onMq);
      document.removeEventListener("visibilitychange", onVisibility);
      canvas.removeEventListener("webglcontextlost", onLost);
      canvas.removeEventListener("webglcontextrestored", onRestored);
      host.removeEventListener("pointerdown", onDown);
      host.removeEventListener("pointermove", onMove);
      host.removeEventListener("pointerup", onUp);
      host.removeEventListener("wheel", onWheel);
      ro.disconnect();
      io.disconnect();
      for (const d of disposables) d.dispose();
      renderer.dispose();
      if (canvas.parentNode === host) host.removeChild(canvas);
    };
  }, [isMobile]);

  const stage = STAGES[activeIdx];
  const packetPreview = useMemo(() => {
    const raw = TRACE.delivery?.packet_markdown ?? "";
    return raw.length > 760 ? `${raw.slice(0, 760)}\n...` : raw;
  }, []);

  return (
    <div className="og-glass" style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)" }}>
      <div
        style={{
          padding: "1rem 1.25rem",
          borderBottom: "1px solid var(--border)",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "0.85rem",
          flexWrap: "wrap",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "0.55rem", flexWrap: "wrap" }}>
          <span className="og-chip og-chip-signal font-mono">Stage {stage.code} / 05</span>
          <span style={{ fontSize: "0.95rem", fontWeight: 500 }}>{stage.title}</span>
          <span className="font-mono" style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
            {stage.metric}
          </span>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "0.35rem", flexWrap: "wrap" }}>
          {!isMobile && (
            <>
              <button
                type="button"
                className="og-btn og-btn-secondary og-btn-sm"
                onClick={() => adjustZoom(-0.18)}
                aria-label="Zoom in"
                title="Zoom in"
                style={{ paddingInline: "0.58rem" }}
              >
                <ZoomIn size={14} aria-hidden="true" />
              </button>
              <button
                type="button"
                className="og-btn og-btn-secondary og-btn-sm"
                onClick={() => adjustZoom(0.18)}
                aria-label="Zoom out"
                title="Zoom out"
                style={{ paddingInline: "0.58rem" }}
              >
                <ZoomOut size={14} aria-hidden="true" />
              </button>
              <button
                type="button"
                className="og-btn og-btn-secondary og-btn-sm"
                onClick={() => setCamMode((m) => (m === "overview" ? "focus" : "overview"))}
                style={{ gap: "0.35rem" }}
              >
                {camMode === "overview" ? <Focus size={14} aria-hidden="true" /> : <Eye size={14} aria-hidden="true" />}
                <span>{camMode === "overview" ? "Focus stage" : "Wide flow"}</span>
              </button>
            </>
          )}
          <button
            type="button"
            className="og-btn og-btn-secondary og-btn-sm"
            onClick={() => selectStage(activeIdx - 1, true)}
            aria-label="Previous stage"
            style={{ paddingInline: "0.6rem" }}
          >
            <SkipBack size={14} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="og-btn og-btn-primary og-btn-sm"
            onClick={() => setPlaying((v) => !v)}
            style={{ gap: "0.35rem" }}
          >
            {playing ? <Pause size={14} aria-hidden="true" /> : <Play size={14} aria-hidden="true" />}
            <span>{playing ? "Pause" : "Play"}</span>
          </button>
          <button
            type="button"
            className="og-btn og-btn-secondary og-btn-sm"
            onClick={() => selectStage(activeIdx + 1, true)}
            aria-label="Next stage"
            style={{ paddingInline: "0.6rem" }}
          >
            <SkipForward size={14} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="og-btn og-btn-secondary og-btn-sm"
            onClick={() => {
              orbitRef.current = { yaw: 0, pitch: 0 };
              setZoom(1.0);
              zoomRef.current = 1.0;
              selectStage(0, false);
              setPlaying(true);
            }}
            aria-label="Replay pipeline"
            style={{ paddingInline: "0.6rem" }}
          >
            <RotateCcw size={14} aria-hidden="true" />
          </button>
        </div>
      </div>

      <div
        className="og-pipe-split"
        style={{
          display: "grid",
          gridTemplateColumns: "minmax(0, 1.38fr) minmax(0, 0.92fr)",
        }}
      >
        <div
          style={{
            position: "relative",
            height: isMobile ? "auto" : "clamp(350px, 38vw, 450px)",
            background: "rgba(4, 6, 13, 0.78)",
            borderRight: "1px solid var(--border)",
            minWidth: 0,
          }}
        >
          {!isMobile && webglOk ? (
            <>
              <div
                ref={stageRef}
                role="img"
                aria-label="Interactive 3D OntoGraph architectural pipeline flowing from SQLite Index through Pure-NumPy GNN to coding agent."
                style={{ width: "100%", height: "100%", cursor: "grab", touchAction: "none" }}
              />
              <div
                style={{
                  position: "absolute",
                  left: "1rem",
                  right: "1rem",
                  bottom: "0.85rem",
                  display: "flex",
                  justifyContent: "space-between",
                  gap: "0.5rem",
                  alignItems: "center",
                  pointerEvents: "none",
                }}
              >
                <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                  Drag to orbit · Ctrl+scroll or +/− to zoom · click any 3D module
                </span>
                <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--structure-text)" }}>
                  {camMode === "overview" ? "Wide 5-stage view" : `Focused on ${stage.code}`}
                </span>
              </div>
            </>
          ) : (
            <div style={{ padding: "1.25rem", display: "grid", gap: "0.55rem" }}>
              {STAGES.map((st) => {
                const on = st.index === activeIdx;
                return (
                  <button
                    key={st.code}
                    type="button"
                    onClick={() => selectStage(st.index, true)}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: "0.75rem",
                      padding: "0.7rem 0.9rem",
                      borderRadius: "var(--radius-md)",
                      background: on ? "var(--signal-soft)" : "var(--surface-sunk)",
                      border: `1px solid ${on ? "var(--signal-line)" : "var(--border)"}`,
                      color: "var(--text)",
                      textAlign: "left",
                      cursor: "pointer",
                    }}
                  >
                    <span className="font-mono" style={{ fontSize: "0.8rem" }}>
                      {st.code} · {st.title}
                    </span>
                    <span style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>{on ? "Active" : "View"}</span>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div
          style={{
            padding: "1.5rem 1.65rem",
            background: "rgba(5, 8, 18, 0.88)",
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
            gap: "1.1rem",
            minWidth: 0,
          }}
        >
          <div style={{ display: "grid", gap: "0.95rem", minWidth: 0 }}>
            <div style={{ display: "grid", gap: "0.35rem" }}>
              <span className="font-mono" style={{ fontSize: "0.74rem", color: stage.accentCss }}>
                Stage {stage.code}
              </span>
              <h3 style={{ margin: 0, fontSize: "1.22rem", fontWeight: 500 }}>{stage.title}</h3>
              <p style={{ margin: 0, fontSize: "0.88rem", color: "var(--text-secondary)", lineHeight: 1.55 }}>
                {stage.subtitle}
              </p>
            </div>

            <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: "0.55rem" }}>
              {stage.details.map((d) => (
                <li
                  key={d}
                  style={{
                    display: "flex",
                    alignItems: "baseline",
                    gap: "0.55rem",
                    fontSize: "0.84rem",
                    color: "var(--text-muted)",
                    lineHeight: 1.5,
                  }}
                >
                  <span style={{ color: "var(--signal)", flexShrink: 0 }}>→</span>
                  <span>{d}</span>
                </li>
              ))}
            </ul>

            {stage.showPacket && packetPreview && (
              <div style={{ display: "grid", gap: "0.35rem", minWidth: 0 }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.74rem", color: "var(--text-muted)" }}>
                  <span>Recorded zero-spill Markdown packet</span>
                  <span className="font-mono">{TRACE.delivery?.wire_bytes ?? 2504} B</span>
                </div>
                <pre
                  className="og-code-excerpt"
                  style={{ margin: 0, padding: "0.65rem 0.75rem", fontSize: "0.7rem", maxHeight: "120px" }}
                >
                  <code>{packetPreview}</code>
                </pre>
              </div>
            )}
          </div>

          <div style={{ borderTop: "1px solid var(--border)", paddingTop: "0.8rem", display: "grid", gap: "0.35rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.76rem", color: "var(--text-muted)" }}>
              <span>Flow position</span>
              <span className="font-mono">{Math.round(progress * 100)}%</span>
            </div>
            <input
              type="range"
              min={0}
              max={1000}
              value={Math.round(progress * 1000)}
              aria-label="Scrub pipeline stage progress"
              className="og-range"
              style={{ width: "100%" }}
              onChange={(e) => {
                const p = Number(e.target.value) / 1000;
                progressRef.current = p;
                setProgress(p);
                setPlaying(false);
                setActiveIdx(Math.min(STAGES.length - 1, Math.round(p * (STAGES.length - 1))));
              }}
            />
          </div>
        </div>
      </div>

      <div
        style={{
          padding: "0.9rem 1.25rem",
          borderTop: "1px solid var(--border)",
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
          gap: "0.5rem",
        }}
      >
        {STAGES.map((st) => {
          const on = st.index === activeIdx;
          return (
            <button
              key={st.code}
              type="button"
              onClick={() => selectStage(st.index, true)}
              style={{
                padding: "0.58rem 0.75rem",
                borderRadius: "var(--radius-md)",
                border: `1px solid ${on ? "var(--signal-line)" : "var(--border)"}`,
                background: on ? "var(--signal-soft)" : "var(--surface-sunk)",
                color: on ? "var(--text)" : "var(--text-muted)",
                fontSize: "0.78rem",
                textAlign: "left",
                cursor: "pointer",
                transition: "border-color var(--dur-feedback) var(--ease-standard), color var(--dur-feedback) var(--ease-standard), background-color var(--dur-feedback) var(--ease-standard)",
              }}
            >
              <span className="font-mono" style={{ opacity: 0.72, marginRight: "0.35rem" }}>{st.code}</span>
              <span>{st.title}</span>
            </button>
          );
        })}
      </div>

      <style>{`
        @media (max-width: 900px) {
          .og-pipe-split {
            grid-template-columns: minmax(0, 1fr) !important;
          }
          .og-pipe-split > div:first-child {
            border-right: none !important;
            border-bottom: 1px solid var(--border);
          }
        }
      `}</style>
    </div>
  );
}
