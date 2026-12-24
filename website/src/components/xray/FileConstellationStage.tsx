import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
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

export default function FileConstellationStage() {
  const trace = rawTrace as unknown as DemoTrace;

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
  const [webglOk, setWebglOk] = useState(true);

  const selectedRef = useRef(selectedId);
  selectedRef.current = selectedId;
  const hoverRef = useRef<string | null>(null);
  const rotRef = useRef({ x: 0.14, y: -0.22 });
  const dragRef = useRef({ active: false, x: 0, y: 0, moved: false });
  const unfoldRef = useRef(1);

  const activeSet = useMemo(() => {
    if (scenarioId) {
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
  }, [selectedId, scenarioId]);

  const activeSetRef = useRef(activeSet);
  activeSetRef.current = activeSet;

  useEffect(() => {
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
    disposables.push(sparkGeo);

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
        "position:absolute;left:0;top:0;font-size:11px;line-height:1.25;padding:3px 8px;border-radius:999px;white-space:nowrap;pointer-events:none;background:rgba(3,3,5,0.84);border:1px solid rgba(247,248,250,0.12);color:#f7f8fa;opacity:0;transition:opacity 140ms cubic-bezier(0.22,1,0.36,1);";
      el.textContent = f.name;
      labelLayer.appendChild(el);
      labelEls.set(f.id, el);
    }

    renderer.domElement.style.display = "block";
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    stage.appendChild(renderer.domElement);

    let width = 640;
    let height = 440;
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
        if (Math.abs(dx) + Math.abs(dy) > 2) dragRef.current.moved = true;
        rotRef.current.y += dx * 0.0075;
        rotRef.current.x = Math.max(-0.7, Math.min(0.7, rotRef.current.x + dy * 0.006));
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
          setScenarioId(null);
          setSelectedId(String(hits[0].object.userData.id));
        }
      }
      stage.style.cursor = hoverRef.current ? "pointer" : "grab";
    };

    const onLeave = () => {
      hoverRef.current = null;
      dragRef.current.active = false;
    };

    const onScroll = () => {
      const rect = stage.getBoundingClientRect();
      const vh = window.innerHeight || 800;
      const progress = Math.max(0, Math.min(1, (vh - rect.top) / (vh * 0.65)));
      unfoldRef.current = reduced ? 1 : 0.72 + progress * 0.28;
    };

    let visible = true;
    const io = new IntersectionObserver(
      (entries) => {
        visible = entries.some((e) => e.isIntersecting);
      },
      { threshold: 0.04 }
    );
    io.observe(stage);

    const ro = new ResizeObserver(resize);
    ro.observe(stage);

    stage.addEventListener("pointermove", onMove);
    stage.addEventListener("pointerdown", onDown);
    stage.addEventListener("pointerup", onUp);
    stage.addEventListener("pointerleave", onLeave);
    window.addEventListener("scroll", onScroll, { passive: true });

    resize();
    onScroll();

    let raf = 0;
    const t0 = performance.now();

    const render = (now: number) => {
      if (visible && !document.hidden) {
        const dt = Math.max(0, (now - t0) * 0.001);
        const unfold = unfoldRef.current;
        rig.scale.lerp(tempV.set(unfold, unfold, unfold), 0.1);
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

        for (const ev of edges) {
          const on = hoverRef.current
            ? ev.link.from === focusId || ev.link.to === focusId
            : litSet.has(ev.link.from) && litSet.has(ev.link.to);
          if (on) {
            ev.tubeMat.opacity = 0.86;
            ev.tubeMat.color.setHex(ev.link.hotKind === "frost" ? 0xaec8ea : 0x64b8ff);
            if (!reduced) {
              const rawU = (dt * 0.4 + ev.phase) % 1;
              const u = Math.max(0.01, Math.min(0.99, rawU < 0 ? rawU + 1 : rawU));
              ev.curve.getPointAt(u, pTemp);
              ev.spark.position.copy(pTemp);
              ev.sparkMat.opacity = 0.96;
            } else {
              ev.sparkMat.opacity = 0;
            }
          } else {
            ev.tubeMat.opacity = 0.07;
            ev.tubeMat.color.setHex(0x4a505d);
            ev.sparkMat.opacity = 0;
          }
        }

        const cands: Array<{ id: string; text: string; x: number; y: number; hot: boolean; prio: number }> = [];
        for (const f of files) {
          const mesh = meshes.get(f.id)!;
          const mat = mats.get(f.id)!;
          const glow = glows.get(f.id)!;
          const isFocus = f.id === focusId;
          const isLit = litSet.has(f.id);

          if (f.kind === "route" && !reduced) mesh.rotation.y = dt * 0.5;
          mat.opacity = isLit ? 1.0 : 0.16;
          mat.emissiveIntensity = isFocus ? 0.95 : isLit ? 0.42 : 0.04;
          const sc = isFocus ? 1.38 : isLit ? 1.06 : 0.78;
          mesh.scale.lerp(tempV.set(sc, sc, sc), 0.14);

          const sm = glow.material as THREE.SpriteMaterial;
          sm.opacity = isFocus ? 0.92 : isLit ? 0.28 : 0.02;
          const gs = isFocus ? 1.15 : 0.68;
          glow.scale.set(gs, gs, 1);

          mesh.getWorldPosition(tempV);
          tempV.project(camera);
          const sx = (tempV.x * 0.5 + 0.5) * width;
          const sy = (-tempV.y * 0.5 + 0.5) * height;

          if (isFocus && tempV.z < 1) {
            reticle.style.opacity = "1";
            reticle.style.transform = `translate3d(${(sx - 32).toFixed(1)}px, ${(sy - 32).toFixed(1)}px, 0)`;
            const tag = reticle.querySelector("[data-score]") as HTMLElement | null;
            if (tag) tag.textContent = f.score;
          }

          if (isLit && tempV.z < 1) {
            cands.push({ id: f.id, text: f.name, x: sx, y: sy, hot: isFocus, prio: isFocus ? 10 : 4 });
          }
        }

        cands.sort((a, b) => b.prio - a.prio);
        const placed: Array<{ x: number; y: number; w: number; h: number }> = [];
        const shown = new Set<string>();
        for (const c of cands) {
          const lw = c.text.length * 6.8 + 20;
          const lh = 22;
          const lx =
            c.x > width * 0.62
              ? Math.max(12, c.x - lw - 16)
              : Math.max(12, Math.min(width - lw - 12, c.x + 16));
          let ly = Math.max(14, Math.min(height - lh - 14, c.y - lh / 2));
          let blocked = false;
          for (const p of placed) {
            if (!(lx + lw + 6 < p.x || lx > p.x + p.w + 6 || ly + lh + 4 < p.y || ly > p.y + p.h + 4)) {
              ly = p.y + p.h + 6;
              if (ly + lh > height - 10) blocked = true;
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
      }
      raf = window.requestAnimationFrame(render);
    };

    try {
      render(performance.now());
    } catch {
      setWebglOk(false);
      return;
    }
    raf = window.requestAnimationFrame(render);

    return () => {
      window.cancelAnimationFrame(raf);
      mq.removeEventListener("change", onMq);
      window.removeEventListener("scroll", onScroll);
      ro.disconnect();
      io.disconnect();
      stage.removeEventListener("pointermove", onMove);
      stage.removeEventListener("pointerdown", onDown);
      stage.removeEventListener("pointerup", onUp);
      stage.removeEventListener("pointerleave", onLeave);
      for (const d of disposables) d.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === stage) stage.removeChild(renderer.domElement);
    };
  }, [files]);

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

  const activeScenario = SCENARIOS.find((s) => s.id === scenarioId) ?? null;
  const skippedPct = Math.round((1 - activeSet.size / files.length) * 100);

  return (
    <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "1.5rem" }}>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "1rem",
          flexWrap: "wrap",
        }}
      >
        <div className="og-seg" role="tablist" aria-label="Sample file queries">
          {SCENARIOS.map((sc) => (
            <button
              key={sc.id}
              type="button"
              role="tab"
              aria-selected={scenarioId === sc.id}
              className="og-seg-btn"
              onClick={() => {
                setScenarioId(sc.id);
                setSelectedId(sc.focus);
              }}
            >
              {sc.label}
            </button>
          ))}
        </div>

        <a
          href="/how-it-works"
          className="og-btn og-btn-secondary og-btn-sm"
        >
          Deep dive: How it works
        </a>
      </div>

      <div
        className="og-glass og-graph-split"
        style={{
          display: "grid",
          gridTemplateColumns: "minmax(0, 1.28fr) minmax(0, 0.92fr)",
        }}
      >
        <div
          style={{
            position: "relative",
            height: "clamp(360px, 42vw, 470px)",
            background: "rgba(3, 3, 5, 0.72)",
            borderRight: "1px solid var(--border)",
            minWidth: 0,
          }}
        >
          {webglOk ? (
            <>
              <div
                ref={stageRef}
                role="img"
                aria-label="Interactive 3D file relationship graph. Drag to orbit and click any file to inspect its connected files."
                style={{ width: "100%", height: "100%", touchAction: "none", cursor: "grab" }}
              />
              <div
                ref={reticleRef}
                aria-hidden="true"
                style={{
                  position: "absolute",
                  left: 0,
                  top: 0,
                  width: "64px",
                  height: "64px",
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
                    top: "-18px",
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
            </>
          ) : (
            <div style={{ padding: "1.5rem", display: "grid", gap: "0.5rem" }}>
              {files.map((f) => (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => {
                    setScenarioId(null);
                    setSelectedId(f.id);
                  }}
                  className="font-mono"
                  style={{
                    textAlign: "left",
                    padding: "0.45rem 0.65rem",
                    borderRadius: "var(--radius-sm)",
                    border: `1px solid ${f.id === selectedId ? "var(--signal-line)" : "var(--border)"}`,
                    background: f.id === selectedId ? "var(--signal-soft)" : "transparent",
                    color: "var(--text)",
                    fontSize: "0.78rem",
                    cursor: "pointer",
                  }}
                >
                  {f.name}
                </button>
              ))}
            </div>
          )}
        </div>

        <div
          style={{
            padding: "1.6rem 1.75rem",
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
            gap: "1.2rem",
            minWidth: 0,
            background: "rgba(6, 7, 11, 0.84)",
          }}
        >
          <div style={{ display: "grid", gap: "1rem", minWidth: 0 }}>
            <div style={{ display: "grid", gap: "0.28rem", minWidth: 0 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.5rem" }}>
                <h3 className="font-mono" style={{ margin: 0, fontSize: "1rem", fontWeight: 500 }}>
                  {selectedFile.name}
                </h3>
                <span className="og-chip">{selectedFile.kind}</span>
              </div>
              <span className="font-mono" style={{ fontSize: "0.74rem", color: "var(--text-dim)", wordBreak: "break-all" }}>
                {selectedFile.path}
              </span>
              <p style={{ margin: "0.2rem 0 0", fontSize: "0.88rem", color: "var(--text-secondary)" }}>
                {selectedFile.role}
              </p>
            </div>

            <div style={{ borderTop: "1px solid var(--border)", paddingTop: "0.9rem", display: "grid", gap: "0.45rem" }}>
              <span style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                Connected files ({directLinks.length})
              </span>
              <div style={{ display: "grid", gap: "0.2rem" }}>
                {directLinks.map(({ other, relation, outgoing }) => (
                  <button
                    key={`${other.id}-${relation}`}
                    type="button"
                    onClick={() => {
                      setScenarioId(null);
                      setSelectedId(other.id);
                    }}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: "0.75rem",
                      width: "100%",
                      padding: "0.44rem 0.6rem",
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
                    <span className="font-mono" style={{ fontSize: "0.78rem", overflow: "hidden", textOverflow: "ellipsis" }}>
                      {other.name}
                    </span>
                    <span
                      className="font-mono"
                      style={{
                        fontSize: "0.72rem",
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
              <div style={{ borderTop: "1px solid var(--border)", paddingTop: "0.85rem", display: "grid", gap: "0.35rem", minWidth: 0 }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.76rem", color: "var(--text-muted)" }}>
                  <span>Redacted excerpt</span>
                  {selectedFile.lines && <span className="font-mono">{selectedFile.lines}</span>}
                </div>
                <pre
                  className="og-code-well"
                  style={{ margin: 0, padding: "0.65rem 0.75rem", fontSize: "0.72rem", maxHeight: "115px", overflow: "auto" }}
                >
                  <code>{selectedFile.excerpt}</code>
                </pre>
              </div>
            )}
          </div>

          <div style={{ borderTop: "1px solid var(--border)", paddingTop: "0.85rem", display: "grid", gap: "0.3rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.75rem" }}>
              <span className="font-mono" style={{ fontSize: "0.82rem", color: "var(--text)" }}>
                {activeSet.size} of {files.length} files loaded
              </span>
              <span className="og-chip og-chip-signal">{skippedPct}% skipped</span>
            </div>
            <p style={{ margin: 0, fontSize: "0.8rem", color: "var(--text-muted)" }}>
              {activeScenario
                ? activeScenario.summary
                : "Drag the graph to orbit or click any connected file to trace its static neighbors."}
            </p>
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
