import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { Activity, RotateCcw } from "lucide-react";
import rawTrace from "../../data/demo-trace.json";
import type { DemoTrace } from "./xrayTypes";

type KindKey = "ui" | "route" | "code" | "data" | "test";

interface ConstellationFile {
  id: string;
  name: string;
  path: string;
  kind: KindKey;
  pos: [number, number, number];
  role: string;
  score: string;
  excerpt: string | null;
  lines: string | null;
  focusNodeId: string | null;
}

interface ConstellationLink {
  from: string;
  to: string;
  verb: string;
  passive: string;
  hotKind: "signal" | "frost";
}

interface ScenarioItem {
  id: string;
  label: string;
  focus: string;
  activeIds: string[];
  summary: string;
}

interface ChapterPreset {
  focus: string;
  activeIds: string[];
  rotX: number;
  rotY: number;
  pulseChain: string[];
}

export interface FileConstellationStageProps {
  chapterIndex?: number;
  embedded?: boolean;
  compactStatic?: boolean;
  onManualInteract?: () => void;
  resetSignal?: number;
}

const FILE_SPECS: Array<{
  id: string;
  name: string;
  path: string;
  kind: KindKey;
  pos: [number, number, number];
  role: string;
  symbolHint: string;
}> = [
  {
    id: "checkout",
    name: "CheckoutButton.tsx",
    path: "packages/web/src/CheckoutButton.tsx",
    kind: "ui",
    pos: [-2.35, 0.92, 0.35],
    role: "Submits payment click from checkout UI",
    symbolHint: "CheckoutButton",
  },
  {
    id: "client",
    name: "paymentClient.ts",
    path: "packages/web/src/paymentClient.ts",
    kind: "ui",
    pos: [-1.35, 1.32, -0.35],
    role: "Posts payment payload to backend route",
    symbolHint: "submitPayment",
  },
  {
    id: "route",
    name: "POST /api/payments",
    path: "packages/api/src/routes/payments.ts",
    kind: "route",
    pos: [-0.25, 0.9, 0.55],
    role: "HTTP route bridging frontend to controller",
    symbolHint: "POST /api/payments",
  },
  {
    id: "controller",
    name: "paymentController.ts",
    path: "packages/api/src/controllers/paymentController.ts",
    kind: "code",
    pos: [0.32, 0.05, 0.3],
    role: "Authenticates request and invokes chargeOrder",
    symbolHint: "handleCreatePayment",
  },
  {
    id: "service",
    name: "paymentService.ts",
    path: "packages/core/src/services/paymentService.ts",
    kind: "code",
    pos: [1.05, 0.52, -0.22],
    role: "Settles gateway charge and writes order status",
    symbolHint: "chargeOrder",
  },
  {
    id: "guard",
    name: "idempotencyGuard.ts",
    path: "packages/core/src/services/idempotencyGuard.ts",
    kind: "code",
    pos: [0.88, -0.95, 0.5],
    role: "Upserts and releases idempotency lock rows",
    symbolHint: "acquirePaymentLock",
  },
  {
    id: "gateway",
    name: "stripeGateway.ts",
    path: "packages/core/src/services/stripeGateway.ts",
    kind: "code",
    pos: [2.1, 1.15, -0.62],
    role: "Extends BaseGateway and captures payment intent",
    symbolHint: "StripeGateway",
  },
  {
    id: "orders",
    name: "orders (Prisma)",
    path: "packages/core/src/services/paymentService.ts",
    kind: "data",
    pos: [2.25, -0.05, 0.3],
    role: "Persistent orders table updated on settlement",
    symbolHint: "orders",
  },
  {
    id: "test",
    name: "payment.test.ts",
    path: "packages/tests/src/payment.test.ts",
    kind: "test",
    pos: [-0.15, -1.35, -0.25],
    role: "Verifies duplicate charge lock behavior",
    symbolHint: "testDuplicateChargeGuard",
  },
  {
    id: "mailer",
    name: "receiptMailer.ts",
    path: "packages/core/src/workers/receiptMailer.ts",
    kind: "code",
    pos: [-2.1, -0.9, -0.58],
    role: "Background email worker outside checkout path",
    symbolHint: "sendPaymentReceipt",
  },
];

const FILE_LINKS: ConstellationLink[] = [
  { from: "checkout", to: "client", verb: "calls", passive: "called by", hotKind: "signal" },
  { from: "client", to: "route", verb: "http post", passive: "called over http", hotKind: "frost" },
  { from: "route", to: "controller", verb: "routes to", passive: "routed from", hotKind: "frost" },
  { from: "controller", to: "service", verb: "calls", passive: "called by", hotKind: "signal" },
  { from: "service", to: "guard", verb: "locks with", passive: "acquired by", hotKind: "signal" },
  { from: "service", to: "gateway", verb: "settles via", passive: "invoked by", hotKind: "frost" },
  { from: "service", to: "orders", verb: "writes", passive: "written by", hotKind: "signal" },
  { from: "mailer", to: "orders", verb: "reads", passive: "read by", hotKind: "frost" },
  { from: "test", to: "service", verb: "tests", passive: "tested by", hotKind: "frost" },
  { from: "test", to: "guard", verb: "tests", passive: "tested by", hotKind: "frost" },
];

const SCENARIOS: ScenarioItem[] = [
  {
    id: "bug",
    label: "Duplicate charge path",
    focus: "service",
    activeIds: ["checkout", "client", "route", "controller", "service", "guard", "orders"],
    summary: "Traces the retry failure from checkout click to paymentService and orders while skipping unrelated workers.",
  },
  {
    id: "fullstack",
    label: "Frontend to database",
    focus: "route",
    activeIds: ["checkout", "client", "route", "controller", "service", "orders"],
    summary: "Follows static HTTP links across client fetch, Express route, controller, and Prisma writes.",
  },
  {
    id: "impact",
    label: "Guard change impact",
    focus: "guard",
    activeIds: ["guard", "service", "test"],
    summary: "Shows every caller and test affected before editing shared lock logic.",
  },
];

const CHAPTER_PRESETS: ChapterPreset[] = [
  {
    focus: "route",
    activeIds: ["checkout", "client", "route", "controller", "service", "guard", "gateway", "orders", "test", "mailer"],
    rotX: 0.14,
    rotY: -0.2,
    pulseChain: ["checkout", "client", "route", "controller", "service", "orders"],
  },
  {
    focus: "client",
    activeIds: ["checkout", "client", "service"],
    rotX: 0.1,
    rotY: -0.34,
    pulseChain: ["checkout", "client", "route"],
  },
  {
    focus: "service",
    activeIds: ["checkout", "client", "route", "controller", "service", "guard", "orders"],
    rotX: 0.14,
    rotY: 0.06,
    pulseChain: ["checkout", "client", "route", "controller", "service", "guard", "orders"],
  },
  {
    focus: "service",
    activeIds: ["client", "checkout", "service", "guard"],
    rotX: 0.08,
    rotY: 0.22,
    pulseChain: ["client", "route", "controller", "service", "guard"],
  },
  {
    focus: "client",
    activeIds: ["client", "checkout", "service", "orders"],
    rotX: 0.1,
    rotY: -0.1,
    pulseChain: ["checkout", "client", "route", "controller", "service", "orders"],
  },
];

const KIND_HEX: Record<KindKey, number> = {
  ui: 0xf7faff,
  route: 0x9eb8de,
  code: 0x64b8ff,
  data: 0x6ed4c8,
  test: 0x8c9db8,
};

function makeSoftGlow(hex: string): THREE.CanvasTexture {
  const s = 128;
  const c = document.createElement("canvas");
  c.width = s;
  c.height = s;
  const ctx = c.getContext("2d")!;
  const g = ctx.createRadialGradient(s / 2, s / 2, 0, s / 2, s / 2, s / 2);
  g.addColorStop(0, `${hex}ee`);
  g.addColorStop(0.28, `${hex}66`);
  g.addColorStop(0.62, `${hex}14`);
  g.addColorStop(1, `${hex}00`);
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, s, s);
  const t = new THREE.CanvasTexture(c);
  t.needsUpdate = true;
  return t;
}

export default function FileConstellationStage({
  chapterIndex,
  embedded = false,
  compactStatic = false,
  onManualInteract,
  resetSignal = 0,
}: FileConstellationStageProps = {}) {
  const trace = rawTrace as unknown as DemoTrace;
  const isChapterControlled = typeof chapterIndex === "number";

  const files = useMemo<ConstellationFile[]>(() => {
    const scoreByPath = new Map<string, number>();
    for (const c of trace.retrieval.candidates_final) {
      scoreByPath.set(c.path, c.score);
    }
    return FILE_SPECS.map((sp) => {
      const matchedNode = trace.graph.nodes.find(
        (n) => n.label === sp.symbolHint || n.qualname.endsWith(sp.symbolHint)
      );
      const sc = scoreByPath.get(sp.path);
      return {
        id: sp.id,
        name: sp.name,
        path: sp.path,
        kind: sp.kind,
        pos: sp.pos,
        role: sp.role,
        score: sc !== undefined ? sc.toFixed(2) : "0.00",
        excerpt: matchedNode?.excerpt?.code ?? null,
        lines: matchedNode?.excerpt
          ? `L${matchedNode.excerpt.line_start}-L${matchedNode.excerpt.line_end}`
          : null,
        focusNodeId: matchedNode?.id ?? null,
      };
    });
  }, [trace]);

  const stageRef = useRef<HTMLDivElement | null>(null);
  const reticleRef = useRef<HTMLDivElement | null>(null);
  const labelLayerRef = useRef<HTMLDivElement | null>(null);

  const [selectedId, setSelectedId] = useState<string>("service");
  const [scenarioId, setScenarioId] = useState<string | null>("bug");
  const [manualLock, setManualLock] = useState(false);
  const [webglOk, setWebglOk] = useState(true);
  const [pulseCount, setPulseCount] = useState(0);

  const selectedRef = useRef(selectedId);
  selectedRef.current = selectedId;
  const hoverRef = useRef<string | null>(null);
  const rotRef = useRef({ x: 0.14, y: -0.22 });
  const dragRef = useRef({ active: false, x: 0, y: 0, moved: false });
  const pulseStartRef = useRef<number | null>(null);

  const chapterPreset = isChapterControlled
    ? CHAPTER_PRESETS[Math.max(0, Math.min(CHAPTER_PRESETS.length - 1, chapterIndex))]
    : null;

  useEffect(() => {
    if (resetSignal > 0) {
      setManualLock(false);
    }
  }, [resetSignal]);

  useEffect(() => {
    if (chapterPreset && !manualLock) {
      setSelectedId(chapterPreset.focus);
      rotRef.current = { x: chapterPreset.rotX, y: chapterPreset.rotY };
    }
  }, [chapterIndex, chapterPreset, manualLock]);

  const activeSet = useMemo(() => {
    if (chapterPreset && !manualLock) {
      return new Set(chapterPreset.activeIds);
    }
    if (!isChapterControlled && scenarioId) {
      const sc = SCENARIOS.find((s) => s.id === scenarioId);
      if (sc) return new Set(sc.activeIds);
    }
    const s = new Set<string>([selectedId]);
    for (const l of FILE_LINKS) {
      if (l.from === selectedId || l.to === selectedId) {
        s.add(l.from);
        s.add(l.to);
      }
    }
    return s;
  }, [chapterPreset, manualLock, isChapterControlled, selectedId, scenarioId]);

  const activeSetRef = useRef(activeSet);
  activeSetRef.current = activeSet;

  const pulseChainRef = useRef<string[]>(CHAPTER_PRESETS[2].pulseChain);
  pulseChainRef.current = chapterPreset
    ? chapterPreset.pulseChain
    : SCENARIOS[0].activeIds;

  const triggerSignalPulse = () => {
    if (typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      return;
    }
    pulseStartRef.current = performance.now();
    setPulseCount((c) => c + 1);
  };

  const handleManualPick = (id: string) => {
    setManualLock(true);
    setScenarioId(null);
    setSelectedId(id);
    onManualInteract?.();
  };

  useEffect(() => {
    if (compactStatic) return;
    const stage = stageRef.current;
    const reticle = reticleRef.current;
    const labelLayer = labelLayerRef.current;
    if (!stage || !reticle || !labelLayer) return;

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
      setWebglOk(false);
      mq.removeEventListener("change", onMq);
      return;
    }

    renderer.setClearColor(0x000000, 0);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.16;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 100);
    camera.position.set(0, 0, 7.6);

    scene.add(new THREE.AmbientLight(0xdbe2f0, 0.72));
    const key = new THREE.DirectionalLight(0xffffff, 1.45);
    key.position.set(4, 6, 5);
    scene.add(key);
    const flameLight = new THREE.PointLight(0x64b8ff, 2.3, 14);
    flameLight.position.set(1.2, 0.6, 3.2);
    scene.add(flameLight);
    const frostLight = new THREE.PointLight(0xd4ecff, 1.5, 14);
    frostLight.position.set(-2.5, 1.2, 2.5);
    scene.add(frostLight);

    const rig = new THREE.Group();
    scene.add(rig);

    const disposables: Array<{ dispose: () => void }> = [];

    const ringGeo = new THREE.RingGeometry(2.85, 2.865, 96);
    const ringMat = new THREE.MeshBasicMaterial({
      color: 0xf7f8fa,
      transparent: true,
      opacity: 0.08,
      side: THREE.DoubleSide,
      depthWrite: false,
    });
    const ring = new THREE.Mesh(ringGeo, ringMat);
    ring.rotation.x = Math.PI * 0.44;
    rig.add(ring);
    disposables.push(ringGeo, ringMat);

    const flameGlow = makeSoftGlow("#64b8ff");
    const frostGlow = makeSoftGlow("#9eb8de");
    const amberGlow = makeSoftGlow("#6ed4c8");
    const whiteGlow = makeSoftGlow("#f7faff");
    disposables.push(flameGlow, frostGlow, amberGlow, whiteGlow);

    const fileById = new Map(files.map((f) => [f.id, f]));
    const nodeGeo = new THREE.SphereGeometry(0.115, 28, 28);
    const routeGeo = new THREE.OctahedronGeometry(0.14, 0);
    const hitGeo = new THREE.SphereGeometry(0.32, 12, 12);
    const hitMat = new THREE.MeshBasicMaterial({ visible: false });
    disposables.push(nodeGeo, routeGeo, hitGeo, hitMat);

    const meshes = new Map<string, THREE.Mesh>();
    const mats = new Map<string, THREE.MeshStandardMaterial>();
    const glows = new Map<string, THREE.Sprite>();
    const hitTargets: THREE.Mesh[] = [];

    for (const f of files) {
      const col = KIND_HEX[f.kind];
      const mat = new THREE.MeshStandardMaterial({
        color: col,
        roughness: 0.22,
        metalness: 0.35,
        emissive: col,
        emissiveIntensity: 0.32,
        transparent: true,
        opacity: 1,
      });
      const mesh = new THREE.Mesh(f.kind === "route" ? routeGeo : nodeGeo, mat);
      mesh.position.set(...f.pos);
      rig.add(mesh);
      meshes.set(f.id, mesh);
      mats.set(f.id, mat);
      disposables.push(mat);

      const hit = new THREE.Mesh(hitGeo, hitMat);
      hit.position.set(...f.pos);
      hit.userData = { id: f.id };
      rig.add(hit);
      hitTargets.push(hit);

      const gTex =
        f.kind === "code"
          ? flameGlow
          : f.kind === "route"
            ? frostGlow
            : f.kind === "data"
              ? amberGlow
              : whiteGlow;
      const sMat = new THREE.SpriteMaterial({
        map: gTex,
        blending: THREE.AdditiveBlending,
        transparent: true,
        opacity: 0.35,
        depthWrite: false,
      });
      const sp = new THREE.Sprite(sMat);
      sp.position.set(...f.pos);
      sp.scale.set(0.85, 0.85, 1);
      rig.add(sp);
      glows.set(f.id, sp);
      disposables.push(sMat);
    }

    interface EdgeVis {
      link: ConstellationLink;
      curve: THREE.CatmullRomCurve3;
      tubeMat: THREE.MeshBasicMaterial;
      spark: THREE.Mesh;
      sparkMat: THREE.MeshBasicMaterial;
      phase: number;
    }

    const edges: EdgeVis[] = [];
    const sparkGeo = new THREE.SphereGeometry(0.036, 10, 10);
    const pulseWaveGeo = new THREE.SphereGeometry(0.068, 12, 12);
    const pulseWaveMat = new THREE.MeshBasicMaterial({
      color: 0xbfe4ff,
      transparent: true,
      opacity: 0,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const pulseWaveMesh = new THREE.Mesh(pulseWaveGeo, pulseWaveMat);
    rig.add(pulseWaveMesh);
    disposables.push(sparkGeo, pulseWaveGeo, pulseWaveMat);

    FILE_LINKS.forEach((link, i) => {
      const va = new THREE.Vector3(...fileById.get(link.from)!.pos);
      const vb = new THREE.Vector3(...fileById.get(link.to)!.pos);
      const mid = va.clone().lerp(vb, 0.5);
      mid.z += (i % 2 === 0 ? 1 : -1) * 0.3;
      mid.y += i % 3 === 0 ? 0.16 : -0.12;
      const curve = new THREE.CatmullRomCurve3([va, mid, vb]);
      const tGeo = new THREE.TubeGeometry(curve, 24, 0.01, 6, false);
      const tMat = new THREE.MeshBasicMaterial({
        color: 0x64b8ff,
        transparent: true,
        opacity: 0.2,
        depthWrite: false,
      });
      rig.add(new THREE.Mesh(tGeo, tMat));

      const spMat = new THREE.MeshBasicMaterial({
        color: 0xf7f8fa,
        transparent: true,
        opacity: 0,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      });
      const spark = new THREE.Mesh(sparkGeo, spMat);
      rig.add(spark);
      edges.push({ link, curve, tubeMat: tMat, spark, sparkMat: spMat, phase: (i * 0.19) % 1 });
      disposables.push(tGeo, tMat, spMat);
    });

    const labelEls = new Map<string, HTMLDivElement>();
    labelLayer.innerHTML = "";
    for (const f of files) {
      const el = document.createElement("div");
      el.className = "font-mono";
      el.style.cssText =
        "position:absolute;left:0;top:0;font-size:11px;line-height:1.25;padding:3px 8px;border-radius:6px;white-space:nowrap;pointer-events:none;background:rgba(4,6,13,0.88);border:1px solid rgba(210,230,255,0.14);color:#f7f8fa;opacity:0;transition:opacity 140ms cubic-bezier(0.22,1,0.36,1);";
      el.textContent = f.name;
      labelLayer.appendChild(el);
      labelEls.set(f.id, el);
    }

    renderer.domElement.style.display = "block";
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    stage.innerHTML = "";
    stage.appendChild(renderer.domElement);

    let contextLost = false;
    const onLost = (e: Event) => {
      e.preventDefault();
      contextLost = true;
      stopLoop();
      setWebglOk(false);
    };
    const onRestored = () => {
      contextLost = false;
      setWebglOk(true);
      startLoop();
    };
    renderer.domElement.addEventListener("webglcontextlost", onLost, false);
    renderer.domElement.addEventListener("webglcontextrestored", onRestored, false);

    let width = 640;
    let height = 440;
    let resizeRaf = 0;
    const resize = () => {
      const r = stage.getBoundingClientRect();
      width = Math.max(280, Math.floor(r.width));
      height = Math.max(300, Math.floor(r.height));
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.position.z = width < 520 ? 9.4 : 7.5;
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
    const ptr = new THREE.Vector2();
    const tempV = new THREE.Vector3();
    const pTemp = new THREE.Vector3();

    const onMove = (e: PointerEvent) => {
      const r = stage.getBoundingClientRect();
      const nx = ((e.clientX - r.left) / Math.max(1, r.width)) * 2 - 1;
      const ny = -(((e.clientY - r.top) / Math.max(1, r.height)) * 2 - 1);
      if (dragRef.current.active) {
        const dx = e.clientX - dragRef.current.x;
        const dy = e.clientY - dragRef.current.y;
        if (Math.abs(dx) + Math.abs(dy) > 2) {
          dragRef.current.moved = true;
          setManualLock(true);
          onManualInteract?.();
        }
        rotRef.current.y += dx * 0.0075;
        rotRef.current.x = Math.max(-0.65, Math.min(0.65, rotRef.current.x + dy * 0.006));
        dragRef.current.x = e.clientX;
        dragRef.current.y = e.clientY;
        stage.style.cursor = "grabbing";
        return;
      }
      ptr.set(nx, ny);
      raycaster.setFromCamera(ptr, camera);
      const hits = raycaster.intersectObjects(hitTargets);
      hoverRef.current = hits.length ? String(hits[0].object.userData.id) : null;
      stage.style.cursor = hoverRef.current ? "pointer" : "grab";
    };

    const onDown = (e: PointerEvent) => {
      dragRef.current = { active: true, x: e.clientX, y: e.clientY, moved: false };
      stage.setPointerCapture(e.pointerId);
    };

    const onUp = (e: PointerEvent) => {
      const click = !dragRef.current.moved;
      dragRef.current.active = false;
      if (click) {
        const r = stage.getBoundingClientRect();
        ptr.set(
          ((e.clientX - r.left) / Math.max(1, r.width)) * 2 - 1,
          -(((e.clientY - r.top) / Math.max(1, r.height)) * 2 - 1)
        );
        raycaster.setFromCamera(ptr, camera);
        const hits = raycaster.intersectObjects(hitTargets);
        if (hits.length) {
          handleManualPick(String(hits[0].object.userData.id));
        }
      }
      stage.style.cursor = hoverRef.current ? "pointer" : "grab";
    };

    const onDblClick = () => {
      triggerSignalPulse();
    };

    const onLeave = () => {
      hoverRef.current = null;
      dragRef.current.active = false;
    };

    let visible = true;
    let raf = 0;
    let running = false;
    const t0 = performance.now();

    const stopLoop = () => {
      if (running) {
        window.cancelAnimationFrame(raf);
        raf = 0;
        running = false;
      }
    };

    const renderFrame = (now: number) => {
      const dt = Math.max(0, (now - t0) * 0.001);
      rig.rotation.x += (rotRef.current.x - rig.rotation.x) * 0.08;
      rig.rotation.y += (rotRef.current.y - rig.rotation.y) * 0.08;

      const focusId = hoverRef.current ?? selectedRef.current;
      const litSet = hoverRef.current
        ? (() => {
            const s = new Set<string>([hoverRef.current!]);
            for (const l of FILE_LINKS) {
              if (l.from === hoverRef.current || l.to === hoverRef.current) {
                s.add(l.from);
                s.add(l.to);
              }
            }
            return s;
          })()
        : activeSetRef.current;

      const pulseDur = 1050;
      const pulseElapsed =
        !reduced && pulseStartRef.current !== null ? now - pulseStartRef.current : -1;
      const pulseActive = pulseElapsed >= 0 && pulseElapsed <= pulseDur;
      if (pulseStartRef.current !== null && pulseElapsed > pulseDur) {
        pulseStartRef.current = null;
      }

      const chain = pulseChainRef.current;
      const pulseSegCount = Math.max(1, chain.length - 1);
      const pulseT = pulseActive ? pulseElapsed / pulseDur : -1;
      const pulseSegFloat = pulseT * pulseSegCount;
      const pulseSegIdx = Math.min(pulseSegCount - 1, Math.floor(Math.max(0, pulseSegFloat)));
      const pulseLocalU = Math.max(0.01, Math.min(0.99, pulseSegFloat - pulseSegIdx));
      const pulseFromId = pulseActive ? chain[pulseSegIdx] : null;
      const pulseToId = pulseActive ? chain[pulseSegIdx + 1] : null;
      let wavePositioned = false;

      for (const ev of edges) {
        const on = hoverRef.current
          ? ev.link.from === focusId || ev.link.to === focusId
          : litSet.has(ev.link.from) && litSet.has(ev.link.to);
        const isPulseEdge =
          pulseActive &&
          ((ev.link.from === pulseFromId && ev.link.to === pulseToId) ||
            (ev.link.to === pulseFromId && ev.link.from === pulseToId));

        if (isPulseEdge) {
          ev.tubeMat.opacity = 1.0;
          ev.tubeMat.color.setHex(0xbfe4ff);
          const uDir = ev.link.from === pulseFromId ? pulseLocalU : 1 - pulseLocalU;
          ev.curve.getPointAt(Math.max(0.01, Math.min(0.99, uDir)), pTemp);
          pulseWaveMesh.position.copy(pTemp);
          pulseWaveMat.opacity = Math.sin(pulseT * Math.PI) * 0.98;
          wavePositioned = true;
        } else if (on) {
          ev.tubeMat.opacity = 0.82;
          ev.tubeMat.color.setHex(ev.link.hotKind === "frost" ? 0xaec8ea : 0x64b8ff);
          if (!reduced) {
            const rawU = (dt * 0.36 + ev.phase) % 1;
            const u = Math.max(0.01, Math.min(0.99, rawU < 0 ? rawU + 1 : rawU));
            ev.curve.getPointAt(u, pTemp);
            ev.spark.position.copy(pTemp);
            ev.sparkMat.opacity = 0.9;
          } else {
            ev.sparkMat.opacity = 0;
          }
        } else {
          ev.tubeMat.opacity = 0.07;
          ev.tubeMat.color.setHex(0x4a505d);
          ev.sparkMat.opacity = 0;
        }
      }
      if (!wavePositioned) {
        pulseWaveMat.opacity = 0;
      }

      const cands: Array<{ id: string; text: string; x: number; y: number; hot: boolean; prio: number }> = [];
      let reticleBox: { x: number; y: number; w: number; h: number } | null = null;

      for (const f of files) {
        const mesh = meshes.get(f.id)!;
        const mat = mats.get(f.id)!;
        const glow = glows.get(f.id)!;
        const isFocus = f.id === focusId;
        const isLit = litSet.has(f.id);
        const pulseNodeBoost =
          pulseActive && (f.id === pulseFromId || f.id === pulseToId) ? 0.55 : 0;

        if (f.kind === "route" && !reduced) mesh.rotation.y = dt * 0.48;
        mat.opacity = isLit ? 1.0 : 0.14;
        mat.emissiveIntensity = (isFocus ? 0.95 : isLit ? 0.42 : 0.04) + pulseNodeBoost;
        const sc = (isFocus ? 1.38 : isLit ? 1.06 : 0.78) + pulseNodeBoost * 0.28;
        mesh.scale.lerp(tempV.set(sc, sc, sc), 0.14);

        const sm = glow.material as THREE.SpriteMaterial;
        sm.opacity = Math.min(1, (isFocus ? 0.88 : isLit ? 0.26 : 0.02) + pulseNodeBoost * 0.7);
        const gs = (isFocus ? 1.12 : 0.66) + pulseNodeBoost * 0.5;
        glow.scale.set(gs, gs, 1);

        mesh.getWorldPosition(tempV);
        tempV.project(camera);
        const sx = (tempV.x * 0.5 + 0.5) * width;
        const sy = (-tempV.y * 0.5 + 0.5) * height;

        if (isFocus && tempV.z < 1) {
          reticle.style.opacity = "1";
          reticle.style.transform = `translate3d(${(sx - 28).toFixed(1)}px, ${(sy - 28).toFixed(1)}px, 0)`;
          const tag = reticle.querySelector("[data-score]") as HTMLElement | null;
          if (tag) tag.textContent = f.score;
          reticleBox = { x: sx - 34, y: sy - 46, w: 68, h: 78 };
        }

        if (isLit && tempV.z < 1) {
          cands.push({ id: f.id, text: f.name, x: sx, y: sy, hot: isFocus, prio: isFocus ? 10 : 4 });
        }
      }

      cands.sort((a, b) => b.prio - a.prio);
      const placed: Array<{ x: number; y: number; w: number; h: number }> = [];
      if (reticleBox) placed.push(reticleBox);
      const shown = new Set<string>();

      for (const c of cands) {
        const lw = c.text.length * 6.8 + 20;
        const lh = 22;
        const offsetX = c.hot ? 38 : 18;
        const lx =
          c.x > width * 0.58
            ? Math.max(12, c.x - lw - offsetX)
            : Math.max(12, Math.min(width - lw - 12, c.x + offsetX));
        let ly = Math.max(14, Math.min(height - lh - 14, c.y - lh / 2));
        let blocked = false;
        for (const p of placed) {
          if (!(lx + lw + 6 < p.x || lx > p.x + p.w + 6 || ly + lh + 4 < p.y || ly > p.y + p.h + 4)) {
            ly = p.y + p.h + 6;
            if (ly + lh > height - 10) {
              ly = Math.max(12, p.y - lh - 6);
            }
            if (ly < 10 || ly + lh > height - 10) blocked = true;
          }
        }
        if (blocked && !c.hot) continue;
        placed.push({ x: lx, y: ly, w: lw, h: lh });
        shown.add(c.id);
        const el = labelEls.get(c.id)!;
        el.style.transform = `translate3d(${lx.toFixed(1)}px, ${ly.toFixed(1)}px, 0)`;
        el.style.opacity = "1";
        el.style.borderColor = c.hot ? "rgba(100,184,255,0.78)" : "rgba(210,230,255,0.16)";
        el.style.color = c.hot ? "#f7f8fa" : "#c5cad4";
      }
      for (const [id, el] of labelEls.entries()) {
        if (!shown.has(id)) el.style.opacity = "0";
      }

      renderer.render(scene, camera);
    };

    const tick = (now: number) => {
      if (!visible || document.hidden || contextLost) {
        running = false;
        raf = 0;
        return;
      }
      renderFrame(now);
      raf = window.requestAnimationFrame(tick);
    };

    const startLoop = () => {
      if (running || !visible || document.hidden || contextLost) return;
      running = true;
      raf = window.requestAnimationFrame(tick);
    };

    const io = new IntersectionObserver(
      (entries) => {
        visible = entries.some((e) => e.isIntersecting);
        if (visible) startLoop();
        else stopLoop();
      },
      { threshold: 0.04 }
    );
    io.observe(stage);

    const onVisibility = () => {
      if (document.hidden) stopLoop();
      else startLoop();
    };
    document.addEventListener("visibilitychange", onVisibility);

    const ro = new ResizeObserver(scheduleResize);
    ro.observe(stage);

    stage.addEventListener("pointermove", onMove);
    stage.addEventListener("pointerdown", onDown);
    stage.addEventListener("pointerup", onUp);
    stage.addEventListener("dblclick", onDblClick);
    stage.addEventListener("pointerleave", onLeave);

    resize();
    try {
      renderFrame(performance.now());
    } catch {
      setWebglOk(false);
      return;
    }
    startLoop();

    return () => {
      stopLoop();
      if (resizeRaf) window.cancelAnimationFrame(resizeRaf);
      mq.removeEventListener("change", onMq);
      document.removeEventListener("visibilitychange", onVisibility);
      renderer.domElement.removeEventListener("webglcontextlost", onLost);
      renderer.domElement.removeEventListener("webglcontextrestored", onRestored);
      ro.disconnect();
      io.disconnect();
      stage.removeEventListener("pointermove", onMove);
      stage.removeEventListener("pointerdown", onDown);
      stage.removeEventListener("pointerup", onUp);
      stage.removeEventListener("dblclick", onDblClick);
      stage.removeEventListener("pointerleave", onLeave);
      for (const d of disposables) d.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === stage) stage.removeChild(renderer.domElement);
    };
  }, [files, compactStatic]);

  const selectedFile = useMemo(
    () => files.find((f) => f.id === selectedId) ?? files[4],
    [files, selectedId]
  );

  const directLinks = useMemo(() => {
    return FILE_LINKS.filter((l) => l.from === selectedId || l.to === selectedId).map((l) => {
      const outgoing = l.from === selectedId;
      const other = files.find((f) => f.id === (outgoing ? l.to : l.from))!;
      return {
        other,
        relation: outgoing ? l.verb : l.passive,
        outgoing,
      };
    });
  }, [files, selectedId]);

  const activeScenario = !isChapterControlled
    ? (SCENARIOS.find((s) => s.id === scenarioId) ?? null)
    : null;
  const skippedPct = Math.round((1 - activeSet.size / files.length) * 100);
  const showWebgl = !compactStatic && webglOk;

  return (
    <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "1rem" }}>
      {!embedded && (
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: "1rem",
            flexWrap: "wrap",
          }}
        >
          <div className="og-tabs-quiet" role="tablist" aria-label="Sample file queries">
            {SCENARIOS.map((sc) => (
              <button
                key={sc.id}
                type="button"
                role="tab"
                aria-selected={scenarioId === sc.id}
                className="og-tab-quiet"
                onClick={() => {
                  setManualLock(false);
                  setScenarioId(sc.id);
                  setSelectedId(sc.focus);
                }}
              >
                {sc.label}
              </button>
            ))}
          </div>

          <a href="/how-it-works" className="og-btn og-btn-secondary og-btn-sm">
            Deep dive: How it works
          </a>
        </div>
      )}

      <div
        className="og-glass og-graph-split"
        style={{
          display: "grid",
          gridTemplateColumns: embedded ? "minmax(0, 1fr)" : "minmax(0, 1.28fr) minmax(0, 0.92fr)",
        }}
      >
        <div
          style={{
            position: "relative",
            height: showWebgl ? (embedded ? "clamp(320px, 34vw, 410px)" : "clamp(360px, 42vw, 470px)") : "auto",
            background: "rgba(3, 4, 8, 0.78)",
            borderRight: embedded ? "none" : "1px solid var(--border)",
            borderBottom: embedded ? "1px solid var(--border)" : "none",
            minWidth: 0,
          }}
        >
          {showWebgl ? (
            <>
              <div
                ref={stageRef}
                role="img"
                aria-label="Interactive 3D file relationship graph. Drag to orbit, click any file to inspect its connected files, or trigger a signal pulse."
                style={{ width: "100%", height: "100%", touchAction: "none", cursor: "grab" }}
              />
              <div
                ref={reticleRef}
                aria-hidden="true"
                style={{
                  position: "absolute",
                  left: 0,
                  top: 0,
                  width: "56px",
                  height: "56px",
                  pointerEvents: "none",
                  opacity: 0,
                  border: "1px solid var(--reticle)",
                  transition: "opacity var(--dur-feedback) var(--ease-standard)",
                }}
              >
                <span
                  data-score
                  className="font-mono"
                  style={{
                    position: "absolute",
                    top: "-17px",
                    right: 0,
                    fontSize: "10px",
                    color: "var(--text-muted)",
                  }}
                />
              </div>
              <div
                ref={labelLayerRef}
                aria-hidden="true"
                style={{ position: "absolute", inset: 0, pointerEvents: "none", overflow: "hidden" }}
              />
              <div
                style={{
                  position: "absolute",
                  left: "0.85rem",
                  right: "0.85rem",
                  bottom: "0.75rem",
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: "0.5rem",
                  flexWrap: "wrap",
                  pointerEvents: "none",
                }}
              >
                <span className="font-mono" style={{ fontSize: "0.7rem", color: "var(--text-dim)" }}>
                  Drag to orbit · click file to inspect · double-click for signal pulse
                </span>
                <div style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem", pointerEvents: "auto" }}>
                  {manualLock && isChapterControlled && (
                    <button
                      type="button"
                      onClick={() => setManualLock(false)}
                      className="og-btn og-btn-secondary og-btn-sm"
                      style={{ minHeight: "28px", paddingInline: "0.6rem", fontSize: "0.72rem", gap: "0.3rem" }}
                    >
                      <RotateCcw size={12} aria-hidden="true" />
                      <span>Follow story</span>
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={triggerSignalPulse}
                    aria-label="Send cobalt signal pulse along active dependency path"
                    data-pulse-count={pulseCount}
                    className="og-btn og-btn-secondary og-btn-sm"
                    style={{ minHeight: "28px", paddingInline: "0.65rem", fontSize: "0.72rem", gap: "0.32rem" }}
                  >
                    <Activity size={12} aria-hidden="true" style={{ color: "var(--signal)" }} />
                    <span>Signal pulse</span>
                  </button>
                </div>
              </div>
            </>
          ) : (
            <div style={{ padding: "1.1rem", display: "grid", gap: "0.5rem" }}>
              <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-dim)" }}>
                Interactive module map ({activeSet.size} of {files.length} active)
              </span>
              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem" }}>
                {files.map((f) => {
                  const active = f.id === selectedId;
                  const lit = activeSet.has(f.id);
                  return (
                    <button
                      key={f.id}
                      type="button"
                      onClick={() => handleManualPick(f.id)}
                      className="font-mono"
                      style={{
                        textAlign: "left",
                        padding: "0.38rem 0.62rem",
                        borderRadius: "var(--radius-sm)",
                        border: `1px solid ${active ? "var(--signal-line)" : lit ? "var(--border-strong)" : "var(--border)"}`,
                        background: active ? "var(--signal-soft)" : "var(--surface-sunk)",
                        color: active ? "var(--text)" : lit ? "var(--text-secondary)" : "var(--text-dim)",
                        fontSize: "0.75rem",
                        cursor: "pointer",
                      }}
                    >
                      {f.name}
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>

        <div
          style={{
            padding: embedded ? "1.15rem 1.3rem" : "1.5rem 1.65rem",
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
            gap: "0.95rem",
            minWidth: 0,
            background: "rgba(6, 8, 14, 0.88)",
          }}
        >
          <div style={{ display: "grid", gap: "0.8rem", minWidth: 0 }}>
            <div style={{ display: "grid", gap: "0.22rem", minWidth: 0 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.5rem" }}>
                <h3 className="font-mono" style={{ margin: 0, fontSize: "0.96rem", fontWeight: 500 }}>
                  {selectedFile.name}
                </h3>
                <span className="og-chip">{selectedFile.kind}</span>
              </div>
              <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-dim)", wordBreak: "break-all" }}>
                {selectedFile.path}
              </span>
              <p style={{ margin: "0.15rem 0 0", fontSize: "0.84rem", color: "var(--text-secondary)" }}>
                {selectedFile.role}
              </p>
            </div>

            <div style={{ borderTop: "1px solid var(--border)", paddingTop: "0.75rem", display: "grid", gap: "0.35rem" }}>
              <span style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                Connected files ({directLinks.length})
              </span>
              <div style={{ display: "grid", gap: "0.15rem" }}>
                {directLinks.map(({ other, relation, outgoing }) => (
                  <button
                    key={`${other.id}-${relation}`}
                    type="button"
                    onClick={() => handleManualPick(other.id)}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: "0.75rem",
                      width: "100%",
                      padding: "0.38rem 0.55rem",
                      borderRadius: "var(--radius-sm)",
                      background: "transparent",
                      border: "1px solid transparent",
                      color: "var(--text)",
                      cursor: "pointer",
                      textAlign: "left",
                      transition: "background-color var(--dur-feedback) var(--ease-standard)",
                    }}
                    onMouseEnter={(e) => {
                      e.currentTarget.style.backgroundColor = "var(--surface-hover)";
                    }}
                    onMouseLeave={(e) => {
                      e.currentTarget.style.backgroundColor = "transparent";
                    }}
                  >
                    <span className="font-mono" style={{ fontSize: "0.76rem", overflow: "hidden", textOverflow: "ellipsis" }}>
                      {other.name}
                    </span>
                    <span
                      className="font-mono"
                      style={{
                        fontSize: "0.7rem",
                        color: outgoing ? "var(--signal-text)" : "var(--structure-text)",
                        flexShrink: 0,
                      }}
                    >
                      {relation}
                    </span>
                  </button>
                ))}
              </div>
            </div>

            {selectedFile.excerpt && (
              <div style={{ borderTop: "1px solid var(--border)", paddingTop: "0.75rem", display: "grid", gap: "0.3rem", minWidth: 0 }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.74rem", color: "var(--text-muted)" }}>
                  <span>Redacted excerpt</span>
                  {selectedFile.lines && <span className="font-mono">{selectedFile.lines}</span>}
                </div>
                <pre
                  className="og-code-excerpt"
                  style={{ margin: 0, padding: "0.58rem 0.7rem", fontSize: "0.71rem", maxHeight: "104px" }}
                >
                  <code>{selectedFile.excerpt}</code>
                </pre>
              </div>
            )}
          </div>

          <div style={{ borderTop: "1px solid var(--border)", paddingTop: "0.7rem", display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
            <span className="font-mono" style={{ fontSize: "0.78rem", color: "var(--text-secondary)" }}>
              {activeSet.size} of {files.length} representative files active
            </span>
            <span className="og-chip og-chip-signal font-mono">{skippedPct}% skipped in trace</span>
            {activeScenario && (
              <p style={{ margin: 0, width: "100%", fontSize: "0.78rem", color: "var(--text-muted)" }}>
                {activeScenario.summary}
              </p>
            )}
          </div>
        </div>
      </div>

      <style>{`
        @media (max-width: 880px) {
          .og-graph-split {
            grid-template-columns: minmax(0, 1fr) !important;
          }
          .og-graph-split > div:first-child {
            border-right: none !important;
            border-bottom: 1px solid var(--border);
          }
        }
      `}</style>
    </div>
  );
}
