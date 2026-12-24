import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";

type FileKind = "ui" | "route" | "service" | "data" | "test";

interface RepoFile {
  id: string;
  name: string;
  path: string;
  kind: FileKind;
  pos: [number, number, number];
  score: number;
  role: string;
}

interface FileLink {
  from: string;
  to: string;
  verb: string;
  kind: "call" | "http" | "data" | "test" | "import";
}

interface Scenario {
  id: string;
  label: string;
  focus: string;
  activeIds: string[];
  summary: string;
}

// 12 crystal-clear files in an intimate, playable 3D constellation
const FILES: RepoFile[] = [
  { id: "checkout_btn", name: "CheckoutButton.tsx", path: "web/CheckoutButton.tsx", kind: "ui", pos: [-2.45, 0.92, 0.35], score: 0.68, role: "Triggers checkout submit from user click" },
  { id: "use_pay", name: "usePayment.ts", path: "web/hooks/usePayment.ts", kind: "ui", pos: [-1.45, 1.38, -0.35], score: 0.74, role: "Sends POST request with idempotency key" },
  { id: "cart_view", name: "CartDrawer.tsx", path: "web/CartDrawer.tsx", kind: "ui", pos: [-2.25, -0.82, -0.55], score: 0.14, role: "Unrelated sidebar displaying bag totals" },

  { id: "route_pay", name: "POST /api/payments", path: "api/routes/payments.ts", kind: "route", pos: [-0.35, 0.95, 0.55], score: 0.89, role: "HTTP route connecting frontend to controller" },
  { id: "auth_mw", name: "authMiddleware.ts", path: "api/middleware/auth.ts", kind: "route", pos: [-0.62, -0.25, -0.95], score: 0.52, role: "Validates bearer token before protected handlers" },

  { id: "pay_ctrl", name: "paymentController.ts", path: "api/paymentController.ts", kind: "service", pos: [0.22, 0.12, 0.32], score: 0.83, role: "Validates body and delegates chargeOrder()" },
  { id: "pay_svc", name: "paymentService.ts", path: "core/paymentService.ts", kind: "service", pos: [0.95, 0.55, -0.25], score: 0.97, role: "Executes gateway charge and order state commit" },
  { id: "idem_svc", name: "idempotencyGuard.ts", path: "core/idempotencyGuard.ts", kind: "service", pos: [0.82, -0.95, 0.52], score: 0.79, role: "Locks duplicate retry keys during settlement" },
  { id: "mail_svc", name: "emailQueue.ts", path: "workers/emailQueue.ts", kind: "service", pos: [2.15, 1.25, -0.68], score: 0.12, role: "Unrelated async receipt email worker" },

  { id: "order_model", name: "Order.ts", path: "db/models/Order.ts", kind: "data", pos: [2.25, 0.08, 0.28], score: 0.81, role: "Persistent Order model mutated on charge" },
  { id: "ledger_model", name: "LedgerEntry.ts", path: "db/models/LedgerEntry.ts", kind: "data", pos: [2.05, -1.08, -0.45], score: 0.41, role: "Append-only settlement journal table" },

  { id: "pay_test", name: "payment.test.ts", path: "tests/payment.test.ts", kind: "test", pos: [0.15, -1.45, -0.18], score: 0.45, role: "Integration suite covering retries and auth" },
];

const LINKS: FileLink[] = [
  { from: "checkout_btn", to: "use_pay", verb: "calls", kind: "call" },
  { from: "cart_view", to: "use_pay", verb: "imports", kind: "import" },
  { from: "use_pay", to: "route_pay", verb: "http post", kind: "http" },
  { from: "auth_mw", to: "route_pay", verb: "guards", kind: "import" },
  { from: "auth_mw", to: "pay_ctrl", verb: "guards", kind: "import" },
  { from: "route_pay", to: "pay_ctrl", verb: "routes to", kind: "http" },
  { from: "pay_ctrl", to: "pay_svc", verb: "calls", kind: "call" },
  { from: "pay_ctrl", to: "idem_svc", verb: "calls", kind: "call" },
  { from: "pay_svc", to: "idem_svc", verb: "checks", kind: "call" },
  { from: "pay_svc", to: "order_model", verb: "writes", kind: "data" },
  { from: "pay_svc", to: "ledger_model", verb: "appends", kind: "data" },
  { from: "pay_svc", to: "mail_svc", verb: "enqueues", kind: "import" },
  { from: "pay_test", to: "pay_svc", verb: "tests", kind: "test" },
  { from: "pay_test", to: "idem_svc", verb: "tests", kind: "test" },
  { from: "pay_test", to: "auth_mw", verb: "tests", kind: "test" },
];

const SCENARIOS: Scenario[] = [
  {
    id: "double_charge",
    label: "Duplicate charge bug",
    focus: "pay_svc",
    activeIds: ["pay_svc", "pay_ctrl", "idem_svc", "order_model"],
    summary: "OntoGraph traces the retry path and returns 4 linked files in one call, skipping 8 unrelated files.",
  },
  {
    id: "route_db",
    label: "Frontend to database",
    focus: "route_pay",
    activeIds: ["checkout_btn", "use_pay", "route_pay", "pay_ctrl", "pay_svc", "order_model"],
    summary: "Stitches UI hook calls across the HTTP route straight into the controller and database model.",
  },
  {
    id: "auth_impact",
    label: "Auth change impact",
    focus: "auth_mw",
    activeIds: ["auth_mw", "route_pay", "pay_ctrl", "pay_test"],
    summary: "Finds every guarded endpoint, handler, and test affected before you edit a shared middleware.",
  },
];

const KIND_HEX: Record<FileKind, number> = {
  ui: 0xe6eaf2,
  route: 0x94cbff,
  service: 0xff6a3d,
  data: 0x72e0a2,
  test: 0x8a909c,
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

export default function FileRelationGraph() {
  const stageRef = useRef<HTMLDivElement | null>(null);
  const reticleRef = useRef<HTMLDivElement | null>(null);
  const labelLayerRef = useRef<HTMLDivElement | null>(null);

  const [selectedId, setSelectedId] = useState<string>("pay_svc");
  const [scenarioId, setScenarioId] = useState<string | null>("double_charge");
  const [webglOk, setWebglOk] = useState(true);

  const selectedRef = useRef(selectedId);
  selectedRef.current = selectedId;
  const scenarioRef = useRef(scenarioId);
  scenarioRef.current = scenarioId;
  const hoverRef = useRef<string | null>(null);
  const rotRef = useRef({ x: 0.14, y: -0.2 });
  const dragRef = useRef({ active: false, x: 0, y: 0, moved: false });
  const scrollUnfoldRef = useRef(1);

  const activeSet = useMemo(() => {
    if (scenarioId) {
      const sc = SCENARIOS.find((s) => s.id === scenarioId);
      if (sc) return new Set(sc.activeIds);
    }
    const s = new Set<string>([selectedId]);
    for (const l of LINKS) {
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
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "high-performance" });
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
    const flameLight = new THREE.PointLight(0xff6a3d, 2.2, 14);
    flameLight.position.set(1.2, 0.6, 3.2);
    scene.add(flameLight);
    const frostLight = new THREE.PointLight(0x94cbff, 1.5, 14);
    frostLight.position.set(-2.5, 1.2, 2.5);
    scene.add(frostLight);

    const rig = new THREE.Group();
    scene.add(rig);

    const disposables: Array<{ dispose: () => void }> = [];

    // Subtle background coordinate ring giving depth
    const ringGeo = new THREE.RingGeometry(2.85, 2.865, 96);
    const ringMat = new THREE.MeshBasicMaterial({
      color: 0xffffff,
      transparent: true,
      opacity: 0.08,
      side: THREE.DoubleSide,
      depthWrite: false,
    });
    const ring = new THREE.Mesh(ringGeo, ringMat);
    ring.rotation.x = Math.PI * 0.44;
    rig.add(ring);
    disposables.push(ringGeo, ringMat);

    // Glow textures
    const flameGlow = makeSoftGlow("#ff6a3d");
    const frostGlow = makeSoftGlow("#94cbff");
    const okGlow = makeSoftGlow("#72e0a2");
    const whiteGlow = makeSoftGlow("#ffffff");
    disposables.push(flameGlow, frostGlow, okGlow, whiteGlow);

    const fileById = new Map(FILES.map((f) => [f.id, f]));
    const nodeGeo = new THREE.SphereGeometry(0.115, 28, 28);
    const routeGeo = new THREE.OctahedronGeometry(0.135, 0);
    const hitGeo = new THREE.SphereGeometry(0.32, 12, 12);
    const hitMat = new THREE.MeshBasicMaterial({ visible: false });
    disposables.push(nodeGeo, routeGeo, hitGeo, hitMat);

    const meshes = new Map<string, THREE.Mesh>();
    const mats = new Map<string, THREE.MeshStandardMaterial>();
    const glows = new Map<string, THREE.Sprite>();
    const baseVecs = new Map<string, THREE.Vector3>();
    const hitTargets: THREE.Mesh[] = [];

    for (const f of FILES) {
      const col = KIND_HEX[f.kind];
      const mat = new THREE.MeshStandardMaterial({
        color: col,
        roughness: 0.22,
        metalness: 0.35,
        emissive: col,
        emissiveIntensity: 0.3,
        transparent: true,
        opacity: 1,
      });
      const mesh = new THREE.Mesh(f.kind === "route" ? routeGeo : nodeGeo, mat);
      mesh.position.set(...f.pos);
      rig.add(mesh);
      meshes.set(f.id, mesh);
      mats.set(f.id, mat);
      baseVecs.set(f.id, new THREE.Vector3(...f.pos));
      disposables.push(mat);

      const hit = new THREE.Mesh(hitGeo, hitMat);
      hit.position.set(...f.pos);
      hit.userData = { id: f.id };
      rig.add(hit);
      hitTargets.push(hit);

      const gTex =
        f.kind === "service"
          ? flameGlow
          : f.kind === "route"
            ? frostGlow
            : f.kind === "data"
              ? okGlow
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

    // Curved splines + light sparks
    interface EdgeVis {
      link: FileLink;
      curve: THREE.CatmullRomCurve3;
      tubeMat: THREE.MeshBasicMaterial;
      spark: THREE.Mesh;
      sparkMat: THREE.MeshBasicMaterial;
      phase: number;
    }
    const edges: EdgeVis[] = [];
    const sparkGeo = new THREE.SphereGeometry(0.036, 10, 10);
    disposables.push(sparkGeo);

    for (let i = 0; i < LINKS.length; i++) {
      const link = LINKS[i];
      const va = new THREE.Vector3(...fileById.get(link.from)!.pos);
      const vb = new THREE.Vector3(...fileById.get(link.to)!.pos);
      const mid = va.clone().lerp(vb, 0.5);
      mid.z += (i % 2 === 0 ? 1 : -1) * 0.32;
      mid.y += (i % 3 === 0 ? 0.16 : -0.12);
      const curve = new THREE.CatmullRomCurve3([va, mid, vb]);
      const tGeo = new THREE.TubeGeometry(curve, 24, 0.01, 6, false);
      const tMat = new THREE.MeshBasicMaterial({
        color: 0xff6a3d,
        transparent: true,
        opacity: 0.2,
        depthWrite: false,
      });
      rig.add(new THREE.Mesh(tGeo, tMat));

      const spMat = new THREE.MeshBasicMaterial({
        color: 0xffffff,
        transparent: true,
        opacity: 0,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      });
      const spark = new THREE.Mesh(sparkGeo, spMat);
      rig.add(spark);
      edges.push({ link, curve, tubeMat: tMat, spark, sparkMat: spMat, phase: (i * 0.19) % 1 });
      disposables.push(tGeo, tMat, spMat);
    }

    // Floating crisp labels
    const labelEls = new Map<string, HTMLDivElement>();
    labelLayer.innerHTML = "";
    for (const f of FILES) {
      const el = document.createElement("div");
      el.className = "font-mono";
      el.style.cssText =
        "position:absolute;left:0;top:0;font-size:11px;line-height:1.25;padding:3px 8px;border-radius:999px;white-space:nowrap;pointer-events:none;background:rgba(0,0,0,0.82);border:1px solid rgba(255,255,255,0.12);color:#ffffff;opacity:0;transition:opacity 140ms cubic-bezier(0.22,1,0.36,1);";
      labelLayer.appendChild(el);
      labelEls.set(f.id, el);
    }

    renderer.domElement.style.display = "block";
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    stage.appendChild(renderer.domElement);

    let width = 680;
    let height = 440;
    const resize = () => {
      const r = stage.getBoundingClientRect();
      width = Math.max(280, Math.floor(r.width));
      height = Math.max(320, Math.floor(r.height));
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.position.z = width < 520 ? 9.6 : 7.45;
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

    // Scroll-linked unfold smoothly opening the constellation as user scrolls into #graph
    const onScroll = () => {
      const rect = stage.getBoundingClientRect();
      const vh = window.innerHeight || 800;
      const progress = Math.max(0, Math.min(1, (vh - rect.top) / (vh * 0.65)));
      scrollUnfoldRef.current = reduced ? 1 : 0.65 + progress * 0.35;
    };

    let visible = true;
    const io = new IntersectionObserver((entries) => {
      visible = entries.some((e) => e.isIntersecting);
    }, { threshold: 0.05 });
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
      if (visible) {
        const dt = Math.max(0, (now - t0) * 0.001);
        if (!reduced && !dragRef.current.active && !hoverRef.current) {
          rotRef.current.y += 0.0014;
        }
        const unfold = scrollUnfoldRef.current;
        rig.scale.lerp(tempV.set(unfold, unfold, unfold), 0.1);
        rig.rotation.x += (rotRef.current.x - rig.rotation.x) * 0.08;
        rig.rotation.y += (rotRef.current.y - rig.rotation.y) * 0.08;

        const focusId = hoverRef.current ?? selectedRef.current;
        const litSet = hoverRef.current
          ? (() => {
              const s = new Set<string>([hoverRef.current!]);
              for (const l of LINKS) {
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
            const isOut = ev.link.from === focusId;
            ev.tubeMat.opacity = 0.88;
            ev.tubeMat.color.setHex(
              ev.link.kind === "http" ? 0x94cbff : ev.link.kind === "data" ? 0x72e0a2 : isOut ? 0xff6a3d : 0xff9c54
            );
            const rawU = (dt * 0.42 + ev.phase) % 1;
            const u = Math.max(0.001, Math.min(0.999, rawU < 0 ? rawU + 1 : rawU));
            ev.curve.getPointAt(u, pTemp);
            ev.spark.position.copy(pTemp);
            ev.sparkMat.opacity = 0.96;
          } else {
            ev.tubeMat.opacity = 0.075;
            ev.tubeMat.color.setHex(0x4b505c);
            ev.sparkMat.opacity = 0;
          }
        }

        const cands: Array<{ id: string; text: string; x: number; y: number; hot: boolean; prio: number }> = [];
        for (const f of FILES) {
          const mesh = meshes.get(f.id)!;
          const mat = mats.get(f.id)!;
          const glow = glows.get(f.id)!;
          const isFocus = f.id === focusId;
          const isLit = litSet.has(f.id);

          if (f.kind === "route" && !reduced) mesh.rotation.y = dt * 0.6;
          mat.opacity = isLit ? 1.0 : 0.16;
          mat.emissiveIntensity = isFocus ? 0.95 : isLit ? 0.4 : 0.04;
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

          // Fynli-inspired precision reticle snapping smoothly around focused file
          if (isFocus && tempV.z < 1) {
            reticle.style.opacity = "1";
            reticle.style.transform = `translate3d(${(sx - 34).toFixed(1)}px, ${(sy - 34).toFixed(1)}px, 0)`;
            const tag = reticle.querySelector("[data-score]") as HTMLElement | null;
            if (tag) tag.textContent = f.score.toFixed(2);
          }

          if (isLit && tempV.z < 1) {
            cands.push({ id: f.id, text: f.name, x: sx, y: sy, hot: isFocus, prio: isFocus ? 10 : 4 });
          }
        }

        // Collision-free labels
        cands.sort((a, b) => b.prio - a.prio);
        const placed: Array<{ x: number; y: number; w: number; h: number }> = [];
        const shown = new Set<string>();
        for (const c of cands) {
          const lw = c.text.length * 6.8 + 20;
          const lh = 23;
          let lx = c.x > width * 0.62 ? Math.max(12, c.x - lw - 16) : Math.max(12, Math.min(width - lw - 12, c.x + 16));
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
          el.textContent = c.text;
          el.style.transform = `translate3d(${lx.toFixed(1)}px, ${ly.toFixed(1)}px, 0)`;
          el.style.opacity = "1";
          el.style.borderColor = c.hot ? "rgba(255,106,61,0.72)" : "rgba(255,255,255,0.14)";
          el.style.color = c.hot ? "#ffffff" : "#c8ccd4";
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
  }, []);

const PASSIVE_VERB: Record<string, string> = {
  calls: "called by",
  imports: "imported by",
  "http post": "called via http",
  guards: "guarded by",
  "routes to": "routed from",
  checks: "checked by",
  writes: "written by",
  appends: "appended by",
  enqueues: "enqueued by",
  tests: "tested by",
};

  const selectedFile = useMemo(() => FILES.find((f) => f.id === selectedId) ?? FILES[6], [selectedId]);
  const directLinks = useMemo(() => {
    return LINKS.filter((l) => l.from === selectedId || l.to === selectedId).map((l) => {
      const outgoing = l.from === selectedId;
      const other = FILES.find((f) => f.id === (outgoing ? l.to : l.from))!;
      return {
        other,
        relation: outgoing ? l.verb : (PASSIVE_VERB[l.verb] ?? `${l.verb} by`),
        outgoing,
      };
    });
  }, [selectedId]);

  const activeScenario = SCENARIOS.find((s) => s.id === scenarioId) ?? null;
  const savedPct = Math.round((1 - activeSet.size / FILES.length) * 100);

  return (
    <div style={{ display: "grid", gap: "1.75rem" }}>
      {/* Clean tactile scenario switcher */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
        <div className="og-seg" role="tablist" aria-label="Sample file queries">
          {SCENARIOS.map((sc) => {
            const active = scenarioId === sc.id;
            return (
              <button
                key={sc.id}
                type="button"
                role="tab"
                aria-selected={active}
                className="og-seg-btn"
                onClick={() => {
                  setScenarioId(sc.id);
                  setSelectedId(sc.focus);
                }}
              >
                {sc.label}
              </button>
            );
          })}
        </div>
        <span style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>
          Drag to orbit, click any file to trace its edges
        </span>
      </div>

      {/* Compact, playable 2-column studio split */}
      <div
        className="og-glass og-graph-split"
        style={{
          display: "grid",
          gridTemplateColumns: "minmax(0, 1.32fr) minmax(0, 0.88fr)",
          overflow: "hidden",
        }}
      >
        {/* Left: Compact interactive 3D constellation */}
        <div
          style={{
            position: "relative",
            height: "clamp(360px, 40vw, 450px)",
            background: "var(--bg)",
            borderRight: "1px solid var(--border)",
          }}
        >
          {webglOk ? (
            <>
              <div
                ref={stageRef}
                role="img"
                aria-label="Interactive 3D file relationship graph. Drag to rotate and click any file to inspect its connected files."
                style={{ width: "100%", height: "100%", touchAction: "none", cursor: "grab" }}
              />
              {/* Fynli-style precision hairline corner reticle */}
              <div
                ref={reticleRef}
                aria-hidden="true"
                style={{
                  position: "absolute",
                  left: 0,
                  top: 0,
                  width: "68px",
                  height: "68px",
                  pointerEvents: "none",
                  opacity: 0,
                  border: "1px solid var(--reticle)",
                  transition: "opacity 160ms var(--ease-out)",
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
            <div style={{ padding: "2rem", color: "var(--text-muted)", fontSize: "0.9rem" }}>
              Select any file on the right to inspect its graph links.
            </div>
          )}
        </div>

        {/* Right: Clean borderless relationship inspector */}
        <div style={{ padding: "1.75rem 2rem", display: "flex", flexDirection: "column", justifyContent: "space-between", gap: "1.35rem" }}>
          <div style={{ display: "grid", gap: "1rem" }}>
            <div style={{ display: "grid", gap: "0.3rem" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.5rem" }}>
                <h3 className="font-mono" style={{ margin: 0, fontSize: "1.05rem", fontWeight: 500 }}>
                  {selectedFile.name}
                </h3>
                <span className="og-pill-tag">{selectedFile.kind}</span>
              </div>
              <span className="font-mono" style={{ fontSize: "0.75rem", color: "var(--text-dim)" }}>
                {selectedFile.path}
              </span>
              <p style={{ margin: "0.25rem 0 0", fontSize: "0.9rem", color: "var(--text-secondary)" }}>
                {selectedFile.role}
              </p>
            </div>

            <div style={{ borderTop: "1px solid var(--border)", paddingTop: "1rem", display: "grid", gap: "0.55rem" }}>
              <span style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>
                Direct file connections ({directLinks.length})
              </span>
              <div style={{ display: "grid", gap: "0.25rem" }}>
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
                      padding: "0.48rem 0.65rem",
                      borderRadius: "var(--radius-sm)",
                      background: "transparent",
                      border: "1px solid transparent",
                      color: "var(--text)",
                      cursor: "pointer",
                      textAlign: "left",
                      transition: "background-color 140ms var(--ease-out), border-color 140ms var(--ease-out)",
                    }}
                    onMouseEnter={(e) => {
                      e.currentTarget.style.backgroundColor = "var(--surface-hover)";
                      e.currentTarget.style.borderColor = "var(--border)";
                    }}
                    onMouseLeave={(e) => {
                      e.currentTarget.style.backgroundColor = "transparent";
                      e.currentTarget.style.borderColor = "transparent";
                    }}
                  >
                    <span className="font-mono" style={{ fontSize: "0.8rem" }}>{other.name}</span>
                    <span
                      className="font-mono"
                      style={{
                        fontSize: "0.72rem",
                        color: outgoing ? "var(--accent-text)" : "var(--frost)",
                      }}
                    >
                      {relation}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div style={{ borderTop: "1px solid var(--border)", paddingTop: "1rem", display: "grid", gap: "0.35rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.75rem" }}>
              <span className="font-mono" style={{ fontSize: "0.84rem", color: "var(--text)" }}>
                {activeSet.size} of {FILES.length} files needed
              </span>
              <span className="og-pill-tag og-pill-ok">{savedPct}% skipped</span>
            </div>
            <p style={{ margin: 0, fontSize: "0.82rem", color: "var(--text-muted)" }}>
              {activeScenario
                ? activeScenario.summary
                : "Click any neighbor above or pick a scenario to see how OntoGraph follows static edges."}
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
