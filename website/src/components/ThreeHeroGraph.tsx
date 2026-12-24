import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { Pause, Play, RotateCcw } from "lucide-react";
import HeroGraph from "./HeroGraph";

type NodeKind = "FILE" | "SYMBOL" | "ROUTE" | "DATA_ENTITY" | "TEST";
type GraphMode = "ontology" | "bug_trace" | "cross_stack" | "impact";

interface ArchNode {
  id: string;
  label: string;
  short: string;
  kind: NodeKind;
  layer: number; // 0 tests, 1 data, 2 services, 3 routes, 4 ui
  pos: [number, number, number];
  gnnScore: number; // illustrative rank illustration for the demo checkout repo
  summary: string;
  traceRank?: number;
}

interface ArchEdge {
  from: string;
  to: string;
  rel: "UI_LINK" | "HTTP_LINK" | "CALLS" | "IMPORTS" | "ACCESSES_DATA" | "TESTS" | "CONTAINS";
  bugTrace?: boolean;
  crossStack?: boolean;
  impact?: boolean;
}

const LAYERS = [
  { id: 4, label: "L4 · CLIENT UI", y: 1.92 },
  { id: 3, label: "L3 · ROUTES & AUTH", y: 0.96 },
  { id: 2, label: "L2 · SERVICES & AST", y: 0.0 },
  { id: 1, label: "L1 · DATA & MODELS", y: -0.96 },
  { id: 0, label: "L0 · TESTS & SPECS", y: -1.92 },
];

const NODES: ArchNode[] = [
  // L4: UI
  { id: "ui_btn", label: "CheckoutButton.tsx", short: "CheckoutButton", kind: "FILE", layer: 4, pos: [-1.45, 1.92, 0.55], gnnScore: 0.64, summary: "React trigger invoking checkout API on submit", traceRank: 4 },
  { id: "ui_hook", label: "usePayment.ts", short: "usePayment", kind: "SYMBOL", layer: 4, pos: [0.15, 1.92, 0.85], gnnScore: 0.52, summary: "Client hook managing optimistic state & retries" },
  { id: "ui_cart", label: "CartDrawer.tsx", short: "CartDrawer", kind: "FILE", layer: 4, pos: [1.45, 1.92, -0.35], gnnScore: 0.19, summary: "Sibling UI drawer displaying line-item totals" },

  // L3: Routes & Auth
  { id: "rt_pay", label: "POST /api/payments", short: "POST /payments", kind: "ROUTE", layer: 3, pos: [-0.85, 0.96, 0.52], gnnScore: 0.86, summary: "Cross-boundary HTTP route linking client to controller", traceRank: 2 },
  { id: "rt_ord", label: "GET /api/orders/:id", short: "GET /orders/:id", kind: "ROUTE", layer: 3, pos: [1.18, 0.96, 0.35], gnnScore: 0.24, summary: "Order status endpoint queried after redirect" },
  { id: "mw_auth", label: "authMiddleware.ts", short: "authMiddleware", kind: "FILE", layer: 3, pos: [-0.15, 0.96, -0.95], gnnScore: 0.41, summary: "Bearer session verification ahead of protected handlers" },

  // L2: Services & AST
  { id: "ctrl_pay", label: "paymentController.ts", short: "paymentController", kind: "FILE", layer: 2, pos: [-1.05, 0.0, 0.28], gnnScore: 0.78, summary: "Validates request payload and delegates chargeOrder", traceRank: 3 },
  { id: "svc_pay", label: "paymentService.ts", short: "paymentService", kind: "FILE", layer: 2, pos: [0.18, 0.0, 0.15], gnnScore: 0.97, summary: "Primary suspect — orchestrates charge state & idempotency", traceRank: 1 },
  { id: "sym_chg", label: "chargeOrder()", short: "chargeOrder()", kind: "SYMBOL", layer: 2, pos: [0.95, 0.0, -0.68], gnnScore: 0.91, summary: "Behavioral function executing gateway charge & state commit" },
  { id: "sym_val", label: "validateCart()", short: "validateCart()", kind: "SYMBOL", layer: 2, pos: [-1.62, 0.0, -0.78], gnnScore: 0.27, summary: "Checks inventory quantities before payment initiation" },
  { id: "sym_err", label: "HttpError", short: "HttpError", kind: "SYMBOL", layer: 2, pos: [1.68, 0.0, 0.62], gnnScore: 0.33, summary: "Typed exception surfaced in stack traces" },

  // L1: Data & Models
  { id: "db_ord", label: "models/Order.ts", short: "Order.ts", kind: "DATA_ENTITY", layer: 1, pos: [0.22, -0.96, 0.48], gnnScore: 0.73, summary: "Persistent Order entity mutated inside chargeOrder", traceRank: 5 },
  { id: "db_led", label: "models/LedgerEntry.ts", short: "LedgerEntry", kind: "DATA_ENTITY", layer: 1, pos: [1.42, -0.96, -0.42], gnnScore: 0.38, summary: "Append-only settlement record created on success" },
  { id: "ext_gw", label: "stripeClient.ts", short: "stripeClient", kind: "FILE", layer: 1, pos: [-1.18, -0.96, -0.45], gnnScore: 0.44, summary: "Payment adapter handling idempotency keys & timeouts" },

  // L0: Tests
  { id: "t_pay", label: "tests/payment.test.ts", short: "payment.test", kind: "TEST", layer: 0, pos: [-0.45, -1.92, 0.25], gnnScore: 0.35, summary: "Integration test covering auth & duplicate charge guards" },
  { id: "t_ord", label: "tests/orders.spec.ts", short: "orders.spec", kind: "TEST", layer: 0, pos: [1.12, -1.92, -0.2], gnnScore: 0.16, summary: "Regression suite verifying order serialization" },
];

const EDGES: ArchEdge[] = [
  { from: "ui_btn", to: "ui_hook", rel: "CALLS", bugTrace: true },
  { from: "ui_cart", to: "ui_hook", rel: "IMPORTS" },
  { from: "ui_hook", to: "rt_pay", rel: "HTTP_LINK", bugTrace: true, crossStack: true },
  { from: "ui_cart", to: "rt_ord", rel: "HTTP_LINK", crossStack: true },
  { from: "ui_btn", to: "rt_pay", rel: "UI_LINK", crossStack: true },
  { from: "mw_auth", to: "ctrl_pay", rel: "IMPORTS", impact: true },
  { from: "rt_pay", to: "ctrl_pay", rel: "CALLS", bugTrace: true, crossStack: true },
  { from: "rt_ord", to: "svc_pay", rel: "CALLS", crossStack: true, impact: true },
  { from: "ctrl_pay", to: "sym_val", rel: "CALLS" },
  { from: "ctrl_pay", to: "svc_pay", rel: "IMPORTS", bugTrace: true, impact: true },
  { from: "svc_pay", to: "sym_chg", rel: "CONTAINS", bugTrace: true, impact: true },
  { from: "svc_pay", to: "sym_err", rel: "CALLS" },
  { from: "sym_chg", to: "db_ord", rel: "ACCESSES_DATA", bugTrace: true, crossStack: true, impact: true },
  { from: "sym_chg", to: "db_led", rel: "ACCESSES_DATA", crossStack: true, impact: true },
  { from: "svc_pay", to: "db_ord", rel: "ACCESSES_DATA", crossStack: true, impact: true },
  { from: "svc_pay", to: "ext_gw", rel: "IMPORTS", impact: true },
  { from: "t_pay", to: "svc_pay", rel: "TESTS", impact: true },
  { from: "t_pay", to: "db_ord", rel: "TESTS", impact: true },
  { from: "t_ord", to: "db_ord", rel: "TESTS", impact: true },
  { from: "t_ord", to: "rt_ord", rel: "TESTS" },
];

const MODE_OPTIONS: Array<{ id: GraphMode; label: string }> = [
  { id: "ontology", label: "Ontology" },
  { id: "bug_trace", label: "Locate bug" },
  { id: "cross_stack", label: "Cross-stack" },
  { id: "impact", label: "Impact" },
];

const KIND_COLOR: Record<NodeKind, number> = {
  FILE: 0xd9d7ce,
  SYMBOL: 0xd97757,
  ROUTE: 0x7cb0d8,
  DATA_ENTITY: 0x8dc9a4,
  TEST: 0x8b8a82,
};

const REL_COLOR: Record<ArchEdge["rel"], number> = {
  UI_LINK: 0xe39072,
  HTTP_LINK: 0x7cb0d8,
  CALLS: 0xd97757,
  IMPORTS: 0x77766f,
  ACCESSES_DATA: 0x7fd4a0,
  TESTS: 0x6c6b65,
  CONTAINS: 0x5c5b55,
};

function makeGlowTexture(hex: string): THREE.CanvasTexture {
  const size = 128;
  const c = document.createElement("canvas");
  c.width = size;
  c.height = size;
  const ctx = c.getContext("2d")!;
  const grad = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  grad.addColorStop(0, `${hex}cc`);
  grad.addColorStop(0.26, `${hex}55`);
  grad.addColorStop(0.62, `${hex}14`);
  grad.addColorStop(1, `${hex}00`);
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, size, size);
  const tex = new THREE.CanvasTexture(c);
  tex.needsUpdate = true;
  return tex;
}

function makePlaneTexture(label: string): THREE.CanvasTexture {
  const w = 512;
  const h = 384;
  const c = document.createElement("canvas");
  c.width = w;
  c.height = h;
  const ctx = c.getContext("2d")!;
  ctx.clearRect(0, 0, w, h);

  // Subtle smoked glass fill
  ctx.fillStyle = "rgba(255,255,255,0.018)";
  ctx.fillRect(10, 10, w - 20, h - 20);

  // Crisp subtle dot matrix
  ctx.fillStyle = "rgba(255,255,255,0.075)";
  for (let x = 36; x < w - 24; x += 28) {
    for (let y = 36; y < h - 24; y += 28) {
      ctx.beginPath();
      ctx.arc(x, y, 1.15, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  // Hairline perimeter border
  ctx.strokeStyle = "rgba(255,255,255,0.14)";
  ctx.lineWidth = 1.5;
  ctx.strokeRect(10, 10, w - 20, h - 20);

  // Corner registration ticks (OpenAI/Anthropic technical blueprint feel)
  ctx.strokeStyle = "rgba(217,119,87,0.48)";
  ctx.lineWidth = 2;
  const tk = 14;
  const corners = [
    [10, 10, 1, 1],
    [w - 10, 10, -1, 1],
    [10, h - 10, 1, -1],
    [w - 10, h - 10, -1, -1],
  ];
  for (const [cx, cy, dx, dy] of corners) {
    ctx.beginPath();
    ctx.moveTo(cx, cy + dy * tk);
    ctx.lineTo(cx, cy);
    ctx.lineTo(cx + dx * tk, cy);
    ctx.stroke();
  }

  // Etched layer label in front-left corner
  ctx.font = '500 18px "IBM Plex Mono", ui-monospace, monospace';
  ctx.fillStyle = "rgba(245,244,239,0.44)";
  ctx.fillText(label, 28, h - 28);

  const tex = new THREE.CanvasTexture(c);
  tex.anisotropy = 4;
  tex.needsUpdate = true;
  return tex;
}

const DEFAULT_ROT = { x: 0.34, y: -0.58 };

export default function ThreeHeroGraph() {
  const mountRef = useRef<HTMLDivElement | null>(null);
  const labelLayerRef = useRef<HTMLDivElement | null>(null);
  const rotRef = useRef({ ...DEFAULT_ROT });
  const targetParallaxRef = useRef({ x: 0, y: 0 });
  const dragRef = useRef({ active: false, x: 0, y: 0, moved: false });
  const visibleRef = useRef(true);
  const hoverIdRef = useRef<string | null>(null);

  const [webglFailed, setWebglFailed] = useState(false);
  const [paused, setPaused] = useState(false);
  const [reduced, setReduced] = useState(false);
  const [mode, setMode] = useState<GraphMode>("bug_trace");
  const [selectedId, setSelectedId] = useState("svc_pay");

  const modeRef = useRef<GraphMode>(mode);
  modeRef.current = mode;
  const selectedRef = useRef(selectedId);
  selectedRef.current = selectedId;

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => {
      setReduced(mq.matches);
      if (mq.matches) setPaused(true);
    };
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);

  useEffect(() => {
    const mount = mountRef.current;
    const labelLayer = labelLayerRef.current;
    if (!mount || !labelLayer) return;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: "high-performance",
      });
    } catch {
      setWebglFailed(true);
      return;
    }

    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.12;
    renderer.setClearColor(0x000000, 0);

    const scene = new THREE.Scene();
    scene.fog = new THREE.FogExp2(0x060607, 0.048);

    const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 100);
    camera.position.set(0, 0.4, 9.6);

    // Studio three-point lighting
    scene.add(new THREE.AmbientLight(0xd8d5cc, 0.65));
    const keyLight = new THREE.DirectionalLight(0xfff4ea, 1.45);
    keyLight.position.set(5, 7, 6);
    scene.add(keyLight);
    const rimLight = new THREE.PointLight(0x7cb0d8, 1.25, 18);
    rimLight.position.set(-5.5, 2.5, -4);
    scene.add(rimLight);
    const warmLight = new THREE.PointLight(0xd97757, 1.8, 12);
    warmLight.position.set(1.8, -0.4, 3.6);
    scene.add(warmLight);

    const group = new THREE.Group();
    scene.add(group);

    // Subtle vertical spine axes at corners linking all 5 architectural planes
    const cornerLineMat = new THREE.LineBasicMaterial({
      color: 0xffffff,
      transparent: true,
      opacity: 0.08,
    });
    const planeW = 4.65;
    const planeD = 3.25;
    const cornerCoords = [
      [-planeW / 2, -planeD / 2],
      [planeW / 2, -planeD / 2],
      [-planeW / 2, planeD / 2],
      [planeW / 2, planeD / 2],
    ];
    for (const [cx, cz] of cornerCoords) {
      const geo = new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(cx, -1.96, cz),
        new THREE.Vector3(cx, 1.96, cz),
      ]);
      group.add(new THREE.Line(geo, cornerLineMat));
    }

    // 5 Architectural smoked-glass layers
    const disposables: Array<{ dispose: () => void }> = [cornerLineMat];
    const planeMeshes: THREE.Mesh[] = [];
    for (const layer of LAYERS) {
      const tex = makePlaneTexture(layer.label);
      const geo = new THREE.PlaneGeometry(planeW, planeD);
      const mat = new THREE.MeshBasicMaterial({
        map: tex,
        transparent: true,
        opacity: 0.72,
        side: THREE.DoubleSide,
        depthWrite: false,
      });
      const plane = new THREE.Mesh(geo, mat);
      plane.rotation.x = -Math.PI / 2;
      plane.position.y = layer.y - 0.08;
      group.add(plane);
      planeMeshes.push(plane);
      disposables.push(tex, geo, mat);
    }

    // Ambient distant depth particles (golden spiral, deterministic)
    const starCount = 140;
    const starPos = new Float32Array(starCount * 3);
    for (let i = 0; i < starCount; i++) {
      const t = i / starCount;
      const phi = Math.acos(1 - 2 * t);
      const theta = Math.PI * (1 + Math.sqrt(5)) * i;
      const r = 4.2 + ((i * 29) % 19) * 0.14;
      starPos[i * 3] = r * Math.sin(phi) * Math.cos(theta);
      starPos[i * 3 + 1] = r * Math.cos(phi) * 0.85;
      starPos[i * 3 + 2] = r * Math.sin(phi) * Math.sin(theta);
    }
    const starGeo = new THREE.BufferGeometry();
    starGeo.setAttribute("position", new THREE.BufferAttribute(starPos, 3));
    const starMat = new THREE.PointsMaterial({
      color: 0xbcbab2,
      size: 0.028,
      transparent: true,
      opacity: 0.24,
      depthWrite: false,
    });
    const starField = new THREE.Points(starGeo, starMat);
    scene.add(starField);
    disposables.push(starGeo, starMat);

    // Procedural glow textures
    const clayGlowTex = makeGlowTexture("#d97757");
    const coolGlowTex = makeGlowTexture("#7cb0d8");
    const greenGlowTex = makeGlowTexture("#7fd4a0");
    disposables.push(clayGlowTex, coolGlowTex, greenGlowTex);

    // Geometries per ontology NodeKind
    const fileGeo = new THREE.OctahedronGeometry(0.145, 0);
    const symGeo = new THREE.SphereGeometry(0.118, 28, 28);
    const routeGeo = new THREE.TorusGeometry(0.135, 0.036, 16, 36);
    const dataGeo = new THREE.CylinderGeometry(0.125, 0.125, 0.18, 24);
    const testGeo = new THREE.BoxGeometry(0.17, 0.17, 0.17);
    const hitGeo = new THREE.SphereGeometry(0.28, 12, 12);
    const haloGeo = new THREE.RingGeometry(0.215, 0.248, 48);
    const testEdgesGeo = new THREE.EdgesGeometry(testGeo);
    disposables.push(fileGeo, symGeo, routeGeo, dataGeo, testGeo, hitGeo, haloGeo, testEdgesGeo);

    const nodeById = new Map(NODES.map((n) => [n.id, n]));
    const nodeMeshes = new Map<string, THREE.Mesh>();
    const nodeMats = new Map<string, THREE.MeshStandardMaterial>();
    const hitTargets: THREE.Mesh[] = [];
    const nodeGlows = new Map<string, THREE.Sprite>();
    const nodeHalos = new Map<string, THREE.Mesh>();

    const hitMat = new THREE.MeshBasicMaterial({ visible: false });
    disposables.push(hitMat);

    for (const n of NODES) {
      const baseColor = KIND_COLOR[n.kind];
      const mat = new THREE.MeshStandardMaterial({
        color: baseColor,
        roughness: n.kind === "SYMBOL" ? 0.22 : 0.34,
        metalness: n.kind === "FILE" || n.kind === "DATA_ENTITY" ? 0.48 : 0.25,
        emissive: baseColor,
        emissiveIntensity: n.id === "svc_pay" ? 0.55 : 0.18,
        transparent: true,
        opacity: 1,
      });
      disposables.push(mat);
      const geo =
        n.kind === "FILE"
          ? fileGeo
          : n.kind === "ROUTE"
            ? routeGeo
            : n.kind === "DATA_ENTITY"
              ? dataGeo
              : n.kind === "TEST"
                ? testGeo
                : symGeo;
      const mesh = new THREE.Mesh(geo, mat);
      mesh.position.set(...n.pos);
      if (n.kind === "ROUTE") mesh.rotation.x = Math.PI / 2;
      group.add(mesh);
      nodeMeshes.set(n.id, mesh);
      nodeMats.set(n.id, mat);

      if (n.kind === "TEST") {
        const wireMat = new THREE.LineBasicMaterial({ color: 0xa6a59e, transparent: true, opacity: 0.45 });
        const wire = new THREE.LineSegments(testEdgesGeo, wireMat);
        mesh.add(wire);
        disposables.push(wireMat);
      }

      const hit = new THREE.Mesh(hitGeo, hitMat);
      hit.position.set(...n.pos);
      hit.userData = { id: n.id };
      group.add(hit);
      hitTargets.push(hit);

      const glowTex =
        n.kind === "ROUTE" ? coolGlowTex : n.kind === "DATA_ENTITY" ? greenGlowTex : clayGlowTex;
      const sMat = new THREE.SpriteMaterial({
        map: glowTex,
        blending: THREE.AdditiveBlending,
        transparent: true,
        opacity: 0.35,
        depthWrite: false,
      });
      const sprite = new THREE.Sprite(sMat);
      sprite.position.set(...n.pos);
      sprite.scale.set(0.95, 0.95, 1);
      group.add(sprite);
      nodeGlows.set(n.id, sprite);
      disposables.push(sMat);

      const hMat = new THREE.MeshBasicMaterial({
        color: 0xd97757,
        side: THREE.DoubleSide,
        transparent: true,
        opacity: 0,
      });
      const halo = new THREE.Mesh(haloGeo, hMat);
      halo.position.set(...n.pos);
      group.add(halo);
      nodeHalos.set(n.id, halo);
      disposables.push(hMat);
    }

    // Smooth curved 3D spline edges + traveling signal photons
    interface EdgeVisual {
      edge: ArchEdge;
      curve: THREE.CatmullRomCurve3;
      tubeMat: THREE.MeshBasicMaterial;
      tube: THREE.Mesh;
      photon: THREE.Mesh;
      photonMat: THREE.MeshBasicMaterial;
      phase: number;
    }
    const edgeVisuals: EdgeVisual[] = [];
    const photonGeo = new THREE.SphereGeometry(0.036, 12, 12);
    disposables.push(photonGeo);

    for (let i = 0; i < EDGES.length; i++) {
      const edge = EDGES[i];
      const na = nodeById.get(edge.from)!;
      const nb = nodeById.get(edge.to)!;
      const va = new THREE.Vector3(...na.pos);
      const vb = new THREE.Vector3(...nb.pos);
      const mid = va.clone().lerp(vb, 0.5);
      // Graceful architectural arc bowing outward along X/Z
      const bow = 0.24 + (i % 3) * 0.06;
      const dir = new THREE.Vector3(vb.x - va.x, 0, vb.z - va.z);
      if (dir.lengthSq() > 0.001) {
        const perp = new THREE.Vector3(-dir.z, 0, dir.x).normalize();
        mid.addScaledVector(perp, (i % 2 === 0 ? 1 : -1) * bow);
      } else {
        mid.x += (i % 2 === 0 ? 1 : -1) * 0.3;
      }
      const curve = new THREE.CatmullRomCurve3([va, mid, vb]);
      const tubeGeo = new THREE.TubeGeometry(curve, 24, edge.bugTrace || edge.crossStack ? 0.011 : 0.0075, 6, false);
      const relColor = REL_COLOR[edge.rel];
      const tubeMat = new THREE.MeshBasicMaterial({
        color: relColor,
        transparent: true,
        opacity: 0.25,
        depthWrite: false,
      });
      const tube = new THREE.Mesh(tubeGeo, tubeMat);
      group.add(tube);

      const pMat = new THREE.MeshBasicMaterial({
        color: 0xffd7c2,
        transparent: true,
        opacity: 0,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      });
      const photon = new THREE.Mesh(photonGeo, pMat);
      group.add(photon);

      edgeVisuals.push({
        edge,
        curve,
        tubeMat,
        tube,
        photon,
        photonMat: pMat,
        phase: (i * 0.17) % 1,
      });
      disposables.push(tubeGeo, tubeMat, pMat);
    }

    // DOM labels (rendered cleanly with collision avoidance)
    const labelEls = new Map<string, HTMLDivElement>();
    labelLayer.innerHTML = "";
    for (const n of NODES) {
      const el = document.createElement("div");
      el.className = "font-mono";
      el.style.cssText =
        "position:absolute;left:0;top:0;font-size:10.5px;line-height:1.2;padding:2.5px 7px;border-radius:999px;white-space:nowrap;pointer-events:none;border:1px solid rgba(255,255,255,0.12);background:rgba(10,10,12,0.82);color:#f5f4ef;backdrop-filter:blur(6px);opacity:0;transition:opacity 140ms cubic-bezier(0.22,1,0.36,1);";
      labelLayer.appendChild(el);
      labelEls.set(n.id, el);
    }

    const raycaster = new THREE.Raycaster();
    const ptr = new THREE.Vector2();
    const tempV = new THREE.Vector3();
    const pTemp = new THREE.Vector3();
    let width = 640;
    let height = 520;

    const resize = () => {
      const rect = mount.getBoundingClientRect();
      width = Math.max(280, Math.floor(rect.width));
      height = Math.max(320, Math.floor(rect.height));
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      const narrow = width < 520;
      camera.position.z = narrow ? 11.4 : width < 820 ? 9.8 : 9.15;
      camera.updateProjectionMatrix();
    };
    renderer.domElement.style.display = "block";
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    mount.appendChild(renderer.domElement);

    const onPointerMove = (e: PointerEvent) => {
      const rect = mount.getBoundingClientRect();
      const nx = ((e.clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1;
      const ny = -(((e.clientY - rect.top) / Math.max(1, rect.height)) * 2 - 1);
      targetParallaxRef.current = { x: ny * 0.08, y: nx * 0.14 };
      if (dragRef.current.active) {
        const dx = e.clientX - dragRef.current.x;
        const dy = e.clientY - dragRef.current.y;
        if (Math.abs(dx) + Math.abs(dy) > 2) dragRef.current.moved = true;
        rotRef.current.y += dx * 0.0075;
        rotRef.current.x = Math.max(-0.85, Math.min(1.05, rotRef.current.x + dy * 0.0065));
        dragRef.current.x = e.clientX;
        dragRef.current.y = e.clientY;
        mount.style.cursor = "grabbing";
        return;
      }
      ptr.set(nx, ny);
      raycaster.setFromCamera(ptr, camera);
      const hits = raycaster.intersectObjects(hitTargets);
      hoverIdRef.current = hits.length ? String(hits[0].object.userData.id) : null;
      mount.style.cursor = hoverIdRef.current ? "pointer" : "grab";
    };

    const onPointerDown = (e: PointerEvent) => {
      dragRef.current = { active: true, x: e.clientX, y: e.clientY, moved: false };
      mount.setPointerCapture(e.pointerId);
    };

    const onPointerUp = (e: PointerEvent) => {
      const wasClick = !dragRef.current.moved;
      dragRef.current.active = false;
      if (wasClick) {
        const rect = mount.getBoundingClientRect();
        ptr.set(
          ((e.clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1,
          -(((e.clientY - rect.top) / Math.max(1, rect.height)) * 2 - 1)
        );
        raycaster.setFromCamera(ptr, camera);
        const hits = raycaster.intersectObjects(hitTargets);
        if (hits.length) setSelectedId(String(hits[0].object.userData.id));
      }
      mount.style.cursor = hoverIdRef.current ? "pointer" : "grab";
    };

    const onLeave = () => {
      hoverIdRef.current = null;
      dragRef.current.active = false;
      targetParallaxRef.current = { x: 0, y: 0 };
    };

    mount.addEventListener("pointermove", onPointerMove);
    mount.addEventListener("pointerdown", onPointerDown);
    mount.addEventListener("pointerup", onPointerUp);
    mount.addEventListener("pointerleave", onLeave);

    const ro = new ResizeObserver(resize);
    ro.observe(mount);
    const io = new IntersectionObserver(
      (entries) => {
        visibleRef.current = entries.some((e) => e.isIntersecting);
      },
      { threshold: 0.05 }
    );
    io.observe(mount);

    let raf = 0;
    const t0 = performance.now();
    const isEdgeActive = (e: ArchEdge, m: GraphMode, activeId: string) => {
      if (hoverIdRef.current) return e.from === activeId || e.to === activeId;
      if (m === "bug_trace") return Boolean(e.bugTrace);
      if (m === "cross_stack") return Boolean(e.crossStack);
      if (m === "impact") return Boolean(e.impact);
      return e.from === activeId || e.to === activeId;
    };

    const render = (now: number) => {
      if (visibleRef.current) {
        const dt = Math.max(0, (now - t0) * 0.001);
        if (!paused && !reduced && !dragRef.current.active) {
          rotRef.current.y += 0.0016;
        }
        starField.rotation.y = reduced ? 0 : dt * 0.015;
        group.rotation.x += (rotRef.current.x + targetParallaxRef.current.x - group.rotation.x) * 0.075;
        group.rotation.y += (rotRef.current.y + targetParallaxRef.current.y - group.rotation.y) * 0.075;

        const m = modeRef.current;
        const activeId = hoverIdRef.current ?? selectedRef.current;

        const highlightedNodeIds = new Set<string>([activeId]);
        for (const ev of edgeVisuals) {
          const edgeOn = isEdgeActive(ev.edge, m, activeId);
          if (edgeOn) {
            highlightedNodeIds.add(ev.edge.from);
            highlightedNodeIds.add(ev.edge.to);
            ev.tubeMat.opacity = m === "ontology" && !hoverIdRef.current ? 0.85 : 0.92;
            ev.tubeMat.color.setHex(
              m === "bug_trace" ? 0xe68462 : REL_COLOR[ev.edge.rel]
            );
            const rawU = (dt * (m === "bug_trace" ? 0.36 : 0.25) + ev.phase) % 1;
            const u = Math.max(0.001, Math.min(0.999, rawU < 0 ? rawU + 1 : rawU));
            ev.curve.getPointAt(u, pTemp);
            ev.photon.position.copy(pTemp);
            ev.photonMat.opacity = 0.92;
            ev.photonMat.color.setHex(m === "cross_stack" ? 0xa3d4f5 : m === "impact" ? 0xa7ebc2 : 0xffcbb3);
          } else {
            ev.tubeMat.opacity = m === "ontology" ? 0.2 : 0.065;
            ev.tubeMat.color.setHex(REL_COLOR[ev.edge.rel]);
            ev.photonMat.opacity = 0;
          }
        }

        // Update nodes, glow sprites, halos & collect label candidates
        const labelCandidates: Array<{ id: string; text: string; x: number; y: number; priority: number; active: boolean }> = [];
        for (const n of NODES) {
          const mesh = nodeMeshes.get(n.id)!;
          const mat = nodeMats.get(n.id)!;
          const glow = nodeGlows.get(n.id)!;
          const halo = nodeHalos.get(n.id)!;

          const isSelected = n.id === activeId;
          const isLit = m === "ontology" && !hoverIdRef.current ? true : highlightedNodeIds.has(n.id);
          const isBugTop = m === "bug_trace" && n.traceRank === 1;

          // Subtle floating life for route diamonds
          if (n.kind === "ROUTE" && !reduced) {
            mesh.rotation.z = dt * 0.45;
          }
          if (n.kind === "FILE" && !reduced) {
            mesh.rotation.y = dt * 0.35;
          }

          mat.opacity = isLit ? 1.0 : 0.24;
          mat.emissiveIntensity = isSelected || isBugTop ? 0.85 : isLit ? 0.28 : 0.04;
          const sc = isSelected ? 1.24 : isBugTop ? 1.15 : isLit ? 1.0 : 0.86;
          mesh.scale.lerp(tempV.set(sc, sc, sc), 0.14);

          const sMat = glow.material as THREE.SpriteMaterial;
          sMat.opacity = isSelected || isBugTop ? 0.82 : isLit ? 0.26 : 0.03;
          const gScale = isSelected || isBugTop ? 1.15 + (reduced ? 0 : Math.sin(dt * 2.6) * 0.08) : 0.78;
          glow.scale.set(gScale, gScale, 1);

          halo.lookAt(camera.position);
          const hm = halo.material as THREE.MeshBasicMaterial;
          hm.opacity = isSelected ? 0.82 : isBugTop ? 0.55 + (reduced ? 0 : Math.sin(dt * 2.8) * 0.18) : 0;

          // Determine if this node merits a crisp floating label
          const showLabel =
            isSelected ||
            (m === "bug_trace" && Boolean(n.traceRank) && n.traceRank! <= 5) ||
            (m === "cross_stack" && (n.kind === "ROUTE" || n.kind === "DATA_ENTITY" || n.id === "ui_hook")) ||
            (m === "impact" && (n.id === "svc_pay" || n.id === "db_ord" || n.id === "t_pay")) ||
            (m === "ontology" && (n.id === "svc_pay" || n.id === "rt_pay" || n.id === "db_ord"));

          if (showLabel) {
            mesh.getWorldPosition(tempV);
            tempV.project(camera);
            if (tempV.z < 1) {
              const sx = (tempV.x * 0.5 + 0.5) * width;
              const sy = (-tempV.y * 0.5 + 0.5) * height;
              labelCandidates.push({
                id: n.id,
                text:
                  m === "bug_trace" && n.traceRank
                    ? `#${n.traceRank} ${n.short}`
                    : n.short,
                x: sx,
                y: sy,
                priority: isSelected ? 10 : n.traceRank ? 8 - n.traceRank : 3,
                active: isSelected || isBugTop,
              });
            }
          }
        }

        // Collision-free screen-space label placement
        labelCandidates.sort((a, b) => b.priority - a.priority);
        const placed: Array<{ x: number; y: number; w: number; h: number }> = [];
        const shownIds = new Set<string>();
        const narrow = width < 520;
        const maxLabels = narrow ? 3 : 6;

        for (const cand of labelCandidates) {
          if (placed.length >= maxLabels && !cand.active) continue;
          const lw = cand.text.length * 6.8 + 18;
          const lh = 22;
          let lx = Math.max(12, Math.min(width - lw - 12, cand.x + 14));
          let ly = Math.max(54, Math.min(height - lh - 12, cand.y - lh / 2));
          if (cand.x > width * 0.64) {
            lx = Math.max(12, cand.x - lw - 14);
          }
          let collides = false;
          for (const p of placed) {
            if (!(lx + lw + 6 < p.x || lx > p.x + p.w + 6 || ly + lh + 4 < p.y || ly > p.y + p.h + 4)) {
              ly = p.y + p.h + 6;
              if (ly + lh > height - 12) collides = true;
            }
          }
          if (collides && !cand.active) continue;
          placed.push({ x: lx, y: ly, w: lw, h: lh });
          shownIds.add(cand.id);
          const el = labelEls.get(cand.id)!;
          el.textContent = cand.text;
          el.style.transform = `translate3d(${lx.toFixed(1)}px, ${ly.toFixed(1)}px, 0)`;
          el.style.opacity = "1";
          el.style.borderColor = cand.active ? "rgba(217,119,87,0.65)" : "rgba(255,255,255,0.14)";
          el.style.color = cand.active ? "#ffd7c2" : "#e9e8e2";
        }
        for (const [id, el] of labelEls.entries()) {
          if (!shownIds.has(id)) el.style.opacity = "0";
        }

        renderer.render(scene, camera);
      }
      raf = window.requestAnimationFrame(render);
    };

    resize();
    try {
      render(performance.now());
    } catch {
      setWebglFailed(true);
      return;
    }
    raf = window.requestAnimationFrame(render);

    return () => {
      window.cancelAnimationFrame(raf);
      ro.disconnect();
      io.disconnect();
      mount.removeEventListener("pointermove", onPointerMove);
      mount.removeEventListener("pointerdown", onPointerDown);
      mount.removeEventListener("pointerup", onPointerUp);
      mount.removeEventListener("pointerleave", onLeave);
      for (const d of disposables) d.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === mount) mount.removeChild(renderer.domElement);
    };
  }, [paused, reduced]);

  const selected = useMemo(
    () => NODES.find((n) => n.id === selectedId) ?? NODES[7],
    [selectedId]
  );

  const selectedEdges = useMemo(
    () => EDGES.filter((e) => e.from === selected.id || e.to === selected.id),
    [selected.id]
  );

  if (webglFailed) return <HeroGraph />;

  function handleKeyDown(e: React.KeyboardEvent<HTMLDivElement>) {
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      rotRef.current.y -= 0.16;
      setPaused(true);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      rotRef.current.y += 0.16;
      setPaused(true);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      rotRef.current.x = Math.max(-0.85, rotRef.current.x - 0.12);
      setPaused(true);
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      rotRef.current.x = Math.min(1.05, rotRef.current.x + 0.12);
      setPaused(true);
    } else if (e.key.toLowerCase() === "r") {
      rotRef.current = { ...DEFAULT_ROT };
    }
  }

  return (
    <div
      style={{
        position: "relative",
        borderRadius: "var(--radius-xl)",
        border: "1px solid var(--graph-border)",
        background: "radial-gradient(circle at 50% 42%, #141213 0%, #070708 66%, #040405 100%)",
        overflow: "hidden",
        boxShadow: "0 28px 80px rgba(0, 0, 0, 0.36)",
      }}
    >
      {/* Top minimal chrome bar */}
      <div
        style={{
          position: "absolute",
          top: 0,
          left: 0,
          right: 0,
          zIndex: 5,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "0.75rem",
          padding: "0.9rem 1.05rem",
          flexWrap: "wrap",
          pointerEvents: "none",
        }}
      >
        <div
          role="tablist"
          aria-label="Graph visualization mode"
          style={{
            display: "inline-flex",
            gap: "0.18rem",
            padding: "0.2rem",
            borderRadius: "999px",
            background: "rgba(18, 18, 20, 0.78)",
            border: "1px solid rgba(255,255,255,0.1)",
            backdropFilter: "blur(10px)",
            pointerEvents: "auto",
            flexWrap: "wrap",
          }}
        >
          {MODE_OPTIONS.map((opt) => {
            const active = mode === opt.id;
            return (
              <button
                key={opt.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => {
                  setMode(opt.id);
                  if (opt.id === "bug_trace") setSelectedId("svc_pay");
                  if (opt.id === "cross_stack") setSelectedId("rt_pay");
                  if (opt.id === "impact") setSelectedId("db_ord");
                }}
                style={{
                  minHeight: "28px",
                  paddingInline: "0.72rem",
                  borderRadius: "999px",
                  fontSize: "0.75rem",
                  fontWeight: active ? 500 : 400,
                  border: "none",
                  background: active ? "#f5f4ef" : "transparent",
                  color: active ? "#0b0b0c" : "rgba(245,244,239,0.7)",
                  cursor: "pointer",
                  transition: "background-color 140ms, color 140ms",
                }}
              >
                {opt.label}
              </button>
            );
          })}
        </div>

        <div style={{ display: "inline-flex", gap: "0.35rem", pointerEvents: "auto" }}>
          <button
            type="button"
            onClick={() => setPaused((p) => !p)}
            aria-label={paused ? "Resume 3D orbit" : "Pause 3D orbit"}
            style={{
              width: "30px",
              height: "30px",
              borderRadius: "999px",
              border: "1px solid rgba(255,255,255,0.12)",
              background: "rgba(18, 18, 20, 0.78)",
              color: "#f5f4ef",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              cursor: "pointer",
              backdropFilter: "blur(10px)",
            }}
          >
            {paused ? <Play size={12} aria-hidden="true" /> : <Pause size={12} aria-hidden="true" />}
          </button>
          <button
            type="button"
            onClick={() => {
              rotRef.current = { ...DEFAULT_ROT };
              setSelectedId("svc_pay");
              setMode("bug_trace");
            }}
            aria-label="Reset 3D view"
            style={{
              width: "30px",
              height: "30px",
              borderRadius: "999px",
              border: "1px solid rgba(255,255,255,0.12)",
              background: "rgba(18, 18, 20, 0.78)",
              color: "#f5f4ef",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              cursor: "pointer",
              backdropFilter: "blur(10px)",
            }}
          >
            <RotateCcw size={12} aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* Main WebGL canvas */}
      <div
        style={{
          position: "relative",
          width: "100%",
          height: "clamp(380px, 46vw, 560px)",
        }}
      >
        <div
          ref={mountRef}
          tabIndex={0}
          role="img"
          aria-label="Interactive 5-layer 3D OntoGraph ontology graph. Drag or use arrow keys to rotate, click nodes to inspect typed edges."
          onKeyDown={handleKeyDown}
          style={{ width: "100%", height: "100%", touchAction: "none", cursor: "grab" }}
        />
        <div
          ref={labelLayerRef}
          aria-hidden="true"
          style={{ position: "absolute", inset: 0, pointerEvents: "none", overflow: "hidden" }}
        />
      </div>

      {/* Sleek bottom node inspector bar */}
      <div
        style={{
          borderTop: "1px solid rgba(255,255,255,0.09)",
          background: "rgba(10, 10, 12, 0.92)",
          padding: "0.95rem 1.2rem",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "1rem",
          flexWrap: "wrap",
          color: "#f5f4ef",
        }}
      >
        <div style={{ display: "grid", gap: "0.22rem", minWidth: 0 }}>
          <div style={{ display: "flex", alignItems: "center", gap: "0.55rem", flexWrap: "wrap" }}>
            <span className="font-mono" style={{ fontSize: "0.84rem", fontWeight: 500 }}>
              {selected.label}
            </span>
            <span
              className="font-mono"
              style={{
                fontSize: "0.66rem",
                padding: "0.14rem 0.48rem",
                borderRadius: "999px",
                border: "1px solid rgba(217,119,87,0.38)",
                color: "#ef9c7f",
                background: "rgba(217,119,87,0.12)",
              }}
            >
              {selected.kind}
            </span>
            <span className="font-mono" style={{ fontSize: "0.7rem", color: "#9c9b95" }}>
              {selectedEdges.length} edges · demo score {selected.gnnScore.toFixed(2)}
            </span>
          </div>
          <p style={{ margin: 0, fontSize: "0.8rem", color: "#a1a09a" }}>{selected.summary}</p>
        </div>

        {/* Minimal legend */}
        <div className="font-mono" style={{ display: "flex", gap: "0.85rem", flexWrap: "wrap", fontSize: "0.68rem", color: "#9c9b95" }}>
          {[
            { label: "FILE", color: "#d9d7ce" },
            { label: "SYMBOL", color: "#d97757" },
            { label: "ROUTE", color: "#7cb0d8" },
            { label: "DATA", color: "#8dc9a4" },
            { label: "TEST", color: "#8b8a82" },
          ].map((k) => (
            <span key={k.label} style={{ display: "inline-flex", alignItems: "center", gap: "0.32rem" }}>
              <span style={{ width: "7px", height: "7px", borderRadius: "999px", background: k.color, display: "inline-block" }} />
              {k.label}
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}
