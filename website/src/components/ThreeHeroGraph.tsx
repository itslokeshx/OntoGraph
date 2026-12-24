import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { Pause, Play, RotateCcw } from "lucide-react";
import HeroGraph from "./HeroGraph";

type NodeKind = "FILE" | "SYMBOL" | "ROUTE" | "DATA_ENTITY" | "TEST";
type GraphMode = "repo" | "edges" | "bug" | "impact";

interface ArchNode {
  id: string;
  label: string;
  short: string;
  kind: NodeKind;
  layer: number;
  pos: [number, number, number];
  score: number;
  summary: string;
  traceRank?: number;
}

interface ArchEdge {
  from: string;
  to: string;
  rel: "UI_LINK" | "HTTP_LINK" | "CALLS" | "IMPORTS" | "ACCESSES_DATA" | "TESTS" | "CONTAINS";
  bug?: boolean;
  cross?: boolean;
  impact?: boolean;
}

// Compact vertical pitch (0.76) creates a dense, sculptural architectural monolith.
const LAYERS = [
  { id: 4, label: "L4 · UI", y: 1.52 },
  { id: 3, label: "L3 · ROUTES", y: 0.76 },
  { id: 2, label: "L2 · SERVICES", y: 0.0 },
  { id: 1, label: "L1 · DATA", y: -0.76 },
  { id: 0, label: "L0 · TESTS", y: -1.52 },
];

const NODES: ArchNode[] = [
  // L4 · UI (9 nodes)
  { id: "ui_app", label: "src/App.tsx", short: "App.tsx", kind: "FILE", layer: 4, pos: [-1.85, 1.52, -0.95], score: 0.14, summary: "Root router shell mounting checkout & cart views" },
  { id: "ui_page", label: "CheckoutPage.tsx", short: "CheckoutPage", kind: "FILE", layer: 4, pos: [-0.92, 1.52, -0.45], score: 0.44, summary: "Orchestrates checkout submission flow" },
  { id: "ui_btn", label: "CheckoutButton.tsx", short: "CheckoutButton", kind: "FILE", layer: 4, pos: [-1.22, 1.52, 0.78], score: 0.68, summary: "Primary action button firing payment request", traceRank: 4 },
  { id: "ui_cart", label: "CartDrawer.tsx", short: "CartDrawer", kind: "FILE", layer: 4, pos: [0.65, 1.52, -1.05], score: 0.21, summary: "Slide-over bag summary and coupon field" },
  { id: "ui_stat", label: "OrderStatus.tsx", short: "OrderStatus", kind: "FILE", layer: 4, pos: [1.72, 1.52, -0.35], score: 0.18, summary: "Post-checkout confirmation polling view" },
  { id: "ui_upay", label: "usePayment()", short: "usePayment()", kind: "SYMBOL", layer: 4, pos: [-0.08, 1.52, 0.92], score: 0.59, summary: "Mutation hook submitting idempotency key" },
  { id: "ui_ucart", label: "useCart()", short: "useCart()", kind: "SYMBOL", layer: 4, pos: [0.22, 1.52, -0.15], score: 0.28, summary: "Client cart reducer & subtotal selector" },
  { id: "ui_api", label: "apiClient.ts", short: "apiClient", kind: "FILE", layer: 4, pos: [1.18, 1.52, 0.85], score: 0.51, summary: "Typed fetch wrapper with auth bearer injection" },
  { id: "ui_fmt", label: "formatMoney()", short: "formatMoney", kind: "SYMBOL", layer: 4, pos: [1.88, 1.52, 0.48], score: 0.09, summary: "Locale currency formatter utility" },

  // L3 · ROUTES & AUTH (8 nodes)
  { id: "rt_idx", label: "routes/index.ts", short: "routes/index", kind: "FILE", layer: 3, pos: [-1.85, 0.76, -0.25], score: 0.29, summary: "Express/Fastify route mounting table" },
  { id: "rt_pay", label: "POST /api/payments", short: "POST /payments", kind: "ROUTE", layer: 3, pos: [-0.65, 0.76, 0.65], score: 0.88, summary: "Normalized endpoint bridging UI to controller", traceRank: 2 },
  { id: "rt_ord", label: "GET /api/orders/:id", short: "GET /orders/:id", kind: "ROUTE", layer: 3, pos: [1.15, 0.76, -0.22], score: 0.31, summary: "Parameterized order status lookup route" },
  { id: "rt_wh", label: "POST /api/webhooks", short: "POST /webhooks", kind: "ROUTE", layer: 3, pos: [0.52, 0.76, 1.05], score: 0.41, summary: "Async gateway settlement webhook receiver" },
  { id: "rt_cart", label: "GET /api/cart", short: "GET /cart", kind: "ROUTE", layer: 3, pos: [0.18, 0.76, -1.08], score: 0.16, summary: "Active session cart hydration route" },
  { id: "mw_auth", label: "authMiddleware.ts", short: "authMiddleware", kind: "FILE", layer: 3, pos: [-1.05, 0.76, -1.02], score: 0.46, summary: "JWT verification guard on protected routes" },
  { id: "mw_rate", label: "rateLimiter.ts", short: "rateLimiter", kind: "FILE", layer: 3, pos: [-1.72, 0.76, 0.92], score: 0.19, summary: "Sliding-window Redis request throttle" },
  { id: "mw_val", label: "validateSchema()", short: "validateSchema", kind: "SYMBOL", layer: 3, pos: [1.75, 0.76, 0.68], score: 0.34, summary: "Zod payload validator before handlers" },

  // L2 · SERVICES & AST (11 nodes)
  { id: "ctrl_pay", label: "paymentController.ts", short: "paymentCtrl", kind: "FILE", layer: 2, pos: [-1.15, 0.0, 0.42], score: 0.81, summary: "Parses request body and delegates chargeOrder", traceRank: 3 },
  { id: "ctrl_ord", label: "orderController.ts", short: "orderCtrl", kind: "FILE", layer: 2, pos: [1.28, 0.0, -0.58], score: 0.27, summary: "Maps order entities to response DTOs" },
  { id: "ctrl_wh", label: "webhookHandler.ts", short: "webhookHandler", kind: "FILE", layer: 2, pos: [0.95, 0.0, 0.98], score: 0.49, summary: "Verifies HMAC signature and settles ledger" },
  { id: "svc_pay", label: "paymentService.ts", short: "paymentService", kind: "FILE", layer: 2, pos: [0.02, 0.0, 0.12], score: 0.97, summary: "Primary root-cause suspect — charge orchestration", traceRank: 1 },
  { id: "sym_chg", label: "chargeOrder()", short: "chargeOrder()", kind: "SYMBOL", layer: 2, pos: [-0.28, 0.0, 0.98], score: 0.92, summary: "Executes gateway charge & commits state" },
  { id: "sym_ref", label: "refundOrder()", short: "refundOrder()", kind: "SYMBOL", layer: 2, pos: [-0.72, 0.0, -0.62], score: 0.39, summary: "Issues compensating reversal on failure" },
  { id: "sym_idem", label: "idempotencyGuard()", short: "idempotency", kind: "SYMBOL", layer: 2, pos: [-1.62, 0.0, -0.42], score: 0.72, summary: "Prevents double charges under concurrent retries" },
  { id: "svc_ord", label: "orderService.ts", short: "orderService", kind: "FILE", layer: 2, pos: [0.78, 0.0, 0.15], score: 0.56, summary: "Order state machine transitions & invariants" },
  { id: "svc_inv", label: "inventoryService.ts", short: "inventorySvc", kind: "FILE", layer: 2, pos: [0.18, 0.0, -1.08], score: 0.32, summary: "Reserves and releases SKU stock counts" },
  { id: "svc_not", label: "notifyService.ts", short: "notifySvc", kind: "FILE", layer: 2, pos: [1.82, 0.0, 0.28], score: 0.15, summary: "Enqueues transactional receipt emails" },
  { id: "sym_err", label: "HttpError", short: "HttpError", kind: "SYMBOL", layer: 2, pos: [-1.85, 0.0, 0.65], score: 0.36, summary: "Structured error captured in stack traces" },

  // L1 · DATA & ADAPTERS (9 nodes)
  { id: "db_schema", label: "schema.prisma", short: "schema.prisma", kind: "DATA_ENTITY", layer: 1, pos: [-1.75, -0.76, -0.88], score: 0.22, summary: "Canonical relational schema & foreign keys" },
  { id: "db_ord", label: "models/Order.ts", short: "Order.ts", kind: "DATA_ENTITY", layer: 1, pos: [0.22, -0.76, 0.35], score: 0.76, summary: "Order aggregate mutated inside chargeOrder", traceRank: 5 },
  { id: "db_pay", label: "models/Payment.ts", short: "Payment.ts", kind: "DATA_ENTITY", layer: 1, pos: [-0.82, -0.76, 0.88], score: 0.65, summary: "Attempt record keyed by idempotency hash" },
  { id: "db_led", label: "models/LedgerEntry.ts", short: "LedgerEntry", kind: "DATA_ENTITY", layer: 1, pos: [1.22, -0.76, 0.72], score: 0.42, summary: "Append-only accounting journal entry" },
  { id: "db_inv", label: "models/Inventory.ts", short: "Inventory.ts", kind: "DATA_ENTITY", layer: 1, pos: [0.85, -0.76, -0.92], score: 0.28, summary: "Optimistic-locked SKU stock table" },
  { id: "ad_db", label: "dbClient.ts", short: "dbClient", kind: "FILE", layer: 1, pos: [-0.32, -0.76, -0.62], score: 0.34, summary: "Pooled Postgres transaction helper" },
  { id: "ad_red", label: "redisCache.ts", short: "redisCache", kind: "FILE", layer: 1, pos: [-1.62, -0.76, 0.38], score: 0.41, summary: "Distributed lock & rate-limit cache" },
  { id: "ad_str", label: "stripeAdapter.ts", short: "stripeAdapter", kind: "FILE", layer: 1, pos: [-0.15, -0.76, -1.12], score: 0.47, summary: "External gateway HTTP client & retries" },
  { id: "ad_mail", label: "emailQueue.ts", short: "emailQueue", kind: "FILE", layer: 1, pos: [1.82, -0.76, -0.18], score: 0.11, summary: "Background receipt dispatch worker" },

  // L0 · TESTS & SPECS (7 nodes)
  { id: "t_pay", label: "payment.test.ts", short: "payment.test", kind: "TEST", layer: 0, pos: [-0.42, -1.52, 0.45], score: 0.38, summary: "Unit & integration tests for chargeOrder" },
  { id: "t_e2e", label: "checkout.e2e.ts", short: "checkout.e2e", kind: "TEST", layer: 0, pos: [-1.52, -1.52, 0.72], score: 0.24, summary: "Full checkout flow Playwright spec" },
  { id: "t_ord", label: "orders.spec.ts", short: "orders.spec", kind: "TEST", layer: 0, pos: [0.88, -1.52, -0.25], score: 0.21, summary: "Order state machine regression suite" },
  { id: "t_wh", label: "webhooks.test.ts", short: "webhooks.test", kind: "TEST", layer: 0, pos: [0.82, -1.52, 0.92], score: 0.18, summary: "HMAC & duplicate webhook replay tests" },
  { id: "t_auth", label: "auth.test.ts", short: "auth.test", kind: "TEST", layer: 0, pos: [-1.35, -1.52, -0.72], score: 0.14, summary: "Token expiry & guard coverage" },
  { id: "t_idem", label: "idempotency.test.ts", short: "idem.test", kind: "TEST", layer: 0, pos: [-0.28, -1.52, -0.88], score: 0.29, summary: "Concurrent duplicate request test" },
  { id: "t_fix", label: "fixtures.ts", short: "fixtures.ts", kind: "TEST", layer: 0, pos: [1.72, -1.52, 0.18], score: 0.08, summary: "Shared factory builders for tests" },
];

const EDGES: ArchEdge[] = [
  // L4 internal
  { from: "ui_app", to: "ui_page", rel: "IMPORTS" },
  { from: "ui_app", to: "ui_cart", rel: "IMPORTS" },
  { from: "ui_page", to: "ui_btn", rel: "UI_LINK" },
  { from: "ui_page", to: "ui_stat", rel: "UI_LINK" },
  { from: "ui_btn", to: "ui_upay", rel: "CALLS", bug: true },
  { from: "ui_cart", to: "ui_ucart", rel: "CALLS" },
  { from: "ui_cart", to: "ui_fmt", rel: "CALLS" },
  { from: "ui_upay", to: "ui_api", rel: "CALLS" },
  { from: "ui_stat", to: "ui_api", rel: "IMPORTS" },
  { from: "ui_ucart", to: "ui_api", rel: "IMPORTS" },
  // L4 -> L3 cross-stack
  { from: "ui_upay", to: "rt_pay", rel: "HTTP_LINK", bug: true, cross: true },
  { from: "ui_btn", to: "rt_pay", rel: "UI_LINK", cross: true },
  { from: "ui_api", to: "rt_pay", rel: "HTTP_LINK", cross: true },
  { from: "ui_api", to: "rt_ord", rel: "HTTP_LINK", cross: true },
  { from: "ui_ucart", to: "rt_cart", rel: "HTTP_LINK", cross: true },
  // L3 internal
  { from: "rt_idx", to: "rt_pay", rel: "CONTAINS" },
  { from: "rt_idx", to: "rt_ord", rel: "CONTAINS" },
  { from: "rt_idx", to: "rt_wh", rel: "CONTAINS" },
  { from: "rt_idx", to: "rt_cart", rel: "CONTAINS" },
  { from: "mw_auth", to: "rt_pay", rel: "IMPORTS" },
  { from: "mw_auth", to: "rt_ord", rel: "IMPORTS" },
  { from: "mw_rate", to: "rt_pay", rel: "IMPORTS" },
  { from: "mw_val", to: "rt_wh", rel: "CALLS" },
  // L3 -> L2
  { from: "rt_pay", to: "ctrl_pay", rel: "CALLS", bug: true, cross: true },
  { from: "rt_ord", to: "ctrl_ord", rel: "CALLS", cross: true },
  { from: "rt_wh", to: "ctrl_wh", rel: "CALLS", cross: true },
  { from: "mw_auth", to: "ctrl_pay", rel: "IMPORTS", impact: true },
  { from: "mw_rate", to: "ad_red", rel: "IMPORTS" },
  // L2 internal
  { from: "ctrl_pay", to: "svc_pay", rel: "IMPORTS", bug: true, impact: true },
  { from: "ctrl_pay", to: "sym_err", rel: "CALLS" },
  { from: "ctrl_ord", to: "svc_ord", rel: "IMPORTS" },
  { from: "ctrl_wh", to: "svc_pay", rel: "CALLS", impact: true },
  { from: "ctrl_wh", to: "svc_ord", rel: "CALLS" },
  { from: "svc_pay", to: "sym_chg", rel: "CONTAINS", bug: true, impact: true },
  { from: "svc_pay", to: "sym_ref", rel: "CONTAINS" },
  { from: "svc_pay", to: "sym_idem", rel: "CALLS", impact: true },
  { from: "svc_pay", to: "svc_ord", rel: "CALLS", impact: true },
  { from: "svc_pay", to: "svc_inv", rel: "CALLS" },
  { from: "svc_pay", to: "sym_err", rel: "CALLS" },
  { from: "svc_ord", to: "svc_not", rel: "CALLS" },
  { from: "ctrl_pay", to: "sym_idem", rel: "CALLS" },
  // L2 -> L1 cross-stack
  { from: "sym_chg", to: "db_ord", rel: "ACCESSES_DATA", bug: true, cross: true, impact: true },
  { from: "sym_chg", to: "db_pay", rel: "ACCESSES_DATA", cross: true, impact: true },
  { from: "sym_chg", to: "ad_str", rel: "CALLS", cross: true },
  { from: "sym_ref", to: "db_led", rel: "ACCESSES_DATA", cross: true },
  { from: "sym_idem", to: "ad_red", rel: "CALLS", cross: true },
  { from: "svc_pay", to: "db_ord", rel: "ACCESSES_DATA", cross: true, impact: true },
  { from: "svc_ord", to: "db_ord", rel: "ACCESSES_DATA", cross: true, impact: true },
  { from: "svc_ord", to: "db_led", rel: "ACCESSES_DATA", cross: true, impact: true },
  { from: "svc_inv", to: "db_inv", rel: "ACCESSES_DATA", cross: true },
  { from: "svc_not", to: "ad_mail", rel: "CALLS", cross: true },
  { from: "db_ord", to: "ad_db", rel: "IMPORTS" },
  { from: "db_pay", to: "ad_db", rel: "IMPORTS" },
  { from: "db_led", to: "ad_db", rel: "IMPORTS" },
  { from: "db_inv", to: "ad_db", rel: "IMPORTS" },
  { from: "db_schema", to: "db_ord", rel: "CONTAINS" },
  { from: "db_schema", to: "db_pay", rel: "CONTAINS" },
  // L0 tests
  { from: "t_pay", to: "svc_pay", rel: "TESTS", impact: true },
  { from: "t_pay", to: "db_ord", rel: "TESTS", impact: true },
  { from: "t_pay", to: "db_pay", rel: "TESTS", impact: true },
  { from: "t_e2e", to: "ui_btn", rel: "TESTS" },
  { from: "t_e2e", to: "rt_pay", rel: "TESTS" },
  { from: "t_ord", to: "svc_ord", rel: "TESTS", impact: true },
  { from: "t_ord", to: "db_ord", rel: "TESTS", impact: true },
  { from: "t_wh", to: "ctrl_wh", rel: "TESTS" },
  { from: "t_auth", to: "mw_auth", rel: "TESTS" },
  { from: "t_idem", to: "sym_idem", rel: "TESTS", impact: true },
  { from: "t_fix", to: "t_pay", rel: "IMPORTS" },
  { from: "t_fix", to: "t_ord", rel: "IMPORTS" },
];

const DEMO_SEQUENCE: Array<{ id: GraphMode; label: string; caption: string; focus: string }> = [
  {
    id: "repo",
    label: "1 · Index",
    caption: "Maps 44 files, symbols, routes, data models & tests across 5 architectural layers",
    focus: "svc_pay",
  },
  {
    id: "edges",
    label: "2 · Graph",
    caption: "Resolves typed cross-stack edges (UI_LINK, HTTP_LINK, CALLS, ACCESSES_DATA)",
    focus: "rt_pay",
  },
  {
    id: "bug",
    label: "3 · Locate bug",
    caption: "Pure-NumPy GNN traces the symptom and ranks #1 paymentService.ts in 10.5 ms",
    focus: "svc_pay",
  },
  {
    id: "impact",
    label: "4 · Impact",
    caption: "Finds reverse callers, data mutations & exact covering tests in one call",
    focus: "db_ord",
  },
];

const KIND_COLOR: Record<NodeKind, number> = {
  FILE: 0xd8d7d0,
  SYMBOL: 0xe07b58,
  ROUTE: 0x7ab3df,
  DATA_ENTITY: 0x74d49b,
  TEST: 0x7e7e78,
};

const REL_COLOR: Record<ArchEdge["rel"], number> = {
  UI_LINK: 0xe8906e,
  HTTP_LINK: 0x7ab3df,
  CALLS: 0xe07b58,
  IMPORTS: 0x5c5c58,
  ACCESSES_DATA: 0x74d49b,
  TESTS: 0x595955,
  CONTAINS: 0x474744,
};

function makeGlowTexture(hex: string): THREE.CanvasTexture {
  const size = 128;
  const c = document.createElement("canvas");
  c.width = size;
  c.height = size;
  const ctx = c.getContext("2d")!;
  const grad = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  grad.addColorStop(0, `${hex}dd`);
  grad.addColorStop(0.24, `${hex}62`);
  grad.addColorStop(0.6, `${hex}15`);
  grad.addColorStop(1, `${hex}00`);
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, size, size);
  const tex = new THREE.CanvasTexture(c);
  tex.needsUpdate = true;
  return tex;
}

function makePlaneTexture(label: string): THREE.CanvasTexture {
  const w = 640;
  const h = 440;
  const c = document.createElement("canvas");
  c.width = w;
  c.height = h;
  const ctx = c.getContext("2d")!;
  ctx.clearRect(0, 0, w, h);

  ctx.fillStyle = "rgba(255,255,255,0.015)";
  ctx.fillRect(10, 10, w - 20, h - 20);

  // Fine architectural dot matrix
  ctx.fillStyle = "rgba(255,255,255,0.065)";
  for (let x = 32; x < w - 22; x += 26) {
    for (let y = 32; y < h - 22; y += 26) {
      ctx.beginPath();
      ctx.arc(x, y, 1.05, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  ctx.strokeStyle = "rgba(255,255,255,0.12)";
  ctx.lineWidth = 1.25;
  ctx.strokeRect(10, 10, w - 20, h - 20);

  ctx.strokeStyle = "rgba(224,123,88,0.52)";
  ctx.lineWidth = 2;
  const tk = 16;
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

  ctx.font = '500 18px "IBM Plex Mono", ui-monospace, monospace';
  ctx.fillStyle = "rgba(246,246,243,0.42)";
  ctx.fillText(label, 28, h - 26);

  const tex = new THREE.CanvasTexture(c);
  tex.anisotropy = 4;
  tex.needsUpdate = true;
  return tex;
}

const DEFAULT_ROT = { x: 0.34, y: -0.52 };

export default function ThreeHeroGraph() {
  const mountRef = useRef<HTMLDivElement | null>(null);
  const labelLayerRef = useRef<HTMLDivElement | null>(null);
  const rotRef = useRef({ ...DEFAULT_ROT });
  const targetParallaxRef = useRef({ x: 0, y: 0 });
  const zoomRef = useRef(8.25);
  const dragRef = useRef({ active: false, x: 0, y: 0, moved: false });
  const visibleRef = useRef(true);
  const hoverIdRef = useRef<string | null>(null);

  const [webglFailed, setWebglFailed] = useState(false);
  const [paused, setPaused] = useState(false);
  const [autoTour, setAutoTour] = useState(true);
  const [reduced, setReduced] = useState(false);
  const [mode, setMode] = useState<GraphMode>("bug");
  const [selectedId, setSelectedId] = useState("svc_pay");

  const modeRef = useRef<GraphMode>(mode);
  modeRef.current = mode;
  const selectedRef = useRef(selectedId);
  selectedRef.current = selectedId;

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => {
      setReduced(mq.matches);
      if (mq.matches) {
        setPaused(true);
        setAutoTour(false);
      }
    };
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);

  // Auto-playing 4-step story for instant 1-second comprehension
  useEffect(() => {
    if (!autoTour || paused || reduced) return;
    const id = window.setInterval(() => {
      setMode((cur) => {
        const idx = DEMO_SEQUENCE.findIndex((s) => s.id === cur);
        const next = DEMO_SEQUENCE[(idx + 1) % DEMO_SEQUENCE.length];
        setSelectedId(next.focus);
        return next.id;
      });
    }, 4200);
    return () => window.clearInterval(id);
  }, [autoTour, paused, reduced]);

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
    renderer.toneMappingExposure = 1.15;
    renderer.setClearColor(0x000000, 0);

    const scene = new THREE.Scene();
    scene.fog = new THREE.FogExp2(0x030304, 0.045);

    const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 100);
    camera.position.set(0, 0.25, zoomRef.current);

    scene.add(new THREE.AmbientLight(0xdcdbd4, 0.68));
    const keyLight = new THREE.DirectionalLight(0xfff5ec, 1.55);
    keyLight.position.set(5.5, 7, 6.5);
    scene.add(keyLight);
    const rimLight = new THREE.PointLight(0x7ab3df, 1.5, 20);
    rimLight.position.set(-5.8, 2.6, -4.2);
    scene.add(rimLight);
    const warmLight = new THREE.PointLight(0xe07b58, 2.1, 14);
    warmLight.position.set(1.6, -0.3, 4.0);
    scene.add(warmLight);

    const group = new THREE.Group();
    scene.add(group);

    const disposables: Array<{ dispose: () => void }> = [];
    const planeW = 4.6;
    const planeD = 3.05;

    // Corner structural spines binding the 5 layers
    const cornerLineMat = new THREE.LineBasicMaterial({
      color: 0xffffff,
      transparent: true,
      opacity: 0.085,
    });
    disposables.push(cornerLineMat);
    for (const [cx, cz] of [
      [-planeW / 2, -planeD / 2],
      [planeW / 2, -planeD / 2],
      [-planeW / 2, planeD / 2],
      [planeW / 2, planeD / 2],
    ]) {
      const geo = new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(cx, -1.62, cz),
        new THREE.Vector3(cx, 1.54, cz),
      ]);
      group.add(new THREE.Line(geo, cornerLineMat));
      disposables.push(geo);
    }

    // 5 Architectural glass planes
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
      disposables.push(tex, geo, mat);
    }

    // Subtle spatial depth starfield
    const starCount = 190;
    const starPos = new Float32Array(starCount * 3);
    for (let i = 0; i < starCount; i++) {
      const t = i / starCount;
      const phi = Math.acos(1 - 2 * t);
      const theta = Math.PI * (1 + Math.sqrt(5)) * i;
      const r = 4.5 + ((i * 31) % 21) * 0.14;
      starPos[i * 3] = r * Math.sin(phi) * Math.cos(theta);
      starPos[i * 3 + 1] = r * Math.cos(phi) * 0.8;
      starPos[i * 3 + 2] = r * Math.sin(phi) * Math.sin(theta);
    }
    const starGeo = new THREE.BufferGeometry();
    starGeo.setAttribute("position", new THREE.BufferAttribute(starPos, 3));
    const starMat = new THREE.PointsMaterial({
      color: 0xc2c1b8,
      size: 0.026,
      transparent: true,
      opacity: 0.22,
      depthWrite: false,
    });
    const starField = new THREE.Points(starGeo, starMat);
    scene.add(starField);
    disposables.push(starGeo, starMat);

    // Glow textures
    const clayGlow = makeGlowTexture("#e07b58");
    const coolGlow = makeGlowTexture("#7ab3df");
    const greenGlow = makeGlowTexture("#74d49b");
    disposables.push(clayGlow, coolGlow, greenGlow);

    // Compact, sharp geometry per ontology NodeKind
    const fileGeo = new THREE.OctahedronGeometry(0.105, 0);
    const symGeo = new THREE.SphereGeometry(0.084, 24, 24);
    const routeGeo = new THREE.TorusGeometry(0.105, 0.028, 14, 32);
    const dataGeo = new THREE.CylinderGeometry(0.095, 0.095, 0.135, 22);
    const testGeo = new THREE.BoxGeometry(0.125, 0.125, 0.125);
    const testEdgesGeo = new THREE.EdgesGeometry(testGeo);
    const hitGeo = new THREE.SphereGeometry(0.22, 10, 10);
    const haloGeo = new THREE.RingGeometry(0.165, 0.195, 48);
    const hitMat = new THREE.MeshBasicMaterial({ visible: false });
    disposables.push(fileGeo, symGeo, routeGeo, dataGeo, testGeo, testEdgesGeo, hitGeo, haloGeo, hitMat);

    const nodeById = new Map(NODES.map((n) => [n.id, n]));
    const nodeMeshes = new Map<string, THREE.Mesh>();
    const nodeMats = new Map<string, THREE.MeshStandardMaterial>();
    const nodeGlows = new Map<string, THREE.Sprite>();
    const nodeHalos = new Map<string, THREE.Mesh>();
    const hitTargets: THREE.Mesh[] = [];

    for (const n of NODES) {
      const col = KIND_COLOR[n.kind];
      const mat = new THREE.MeshStandardMaterial({
        color: col,
        roughness: n.kind === "SYMBOL" ? 0.2 : 0.34,
        metalness: n.kind === "FILE" || n.kind === "DATA_ENTITY" ? 0.5 : 0.26,
        emissive: col,
        emissiveIntensity: n.id === "svc_pay" ? 0.65 : 0.18,
        transparent: true,
        opacity: 1,
      });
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
      disposables.push(mat);

      if (n.kind === "TEST") {
        const wMat = new THREE.LineBasicMaterial({ color: 0xa6a59e, transparent: true, opacity: 0.42 });
        mesh.add(new THREE.LineSegments(testEdgesGeo, wMat));
        disposables.push(wMat);
      }

      const hit = new THREE.Mesh(hitGeo, hitMat);
      hit.position.set(...n.pos);
      hit.userData = { id: n.id };
      group.add(hit);
      hitTargets.push(hit);

      const gTex = n.kind === "ROUTE" ? coolGlow : n.kind === "DATA_ENTITY" ? greenGlow : clayGlow;
      const sMat = new THREE.SpriteMaterial({
        map: gTex,
        blending: THREE.AdditiveBlending,
        transparent: true,
        opacity: 0.25,
        depthWrite: false,
      });
      const sprite = new THREE.Sprite(sMat);
      sprite.position.set(...n.pos);
      sprite.scale.set(0.68, 0.68, 1);
      group.add(sprite);
      nodeGlows.set(n.id, sprite);
      disposables.push(sMat);

      const hMat = new THREE.MeshBasicMaterial({
        color: 0xe07b58,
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

    // Smooth curved spline edges + traveling photons
    interface EdgeVisual {
      edge: ArchEdge;
      curve: THREE.CatmullRomCurve3;
      tubeMat: THREE.MeshBasicMaterial;
      photon: THREE.Mesh;
      photonMat: THREE.MeshBasicMaterial;
      phase: number;
    }
    const edgeVisuals: EdgeVisual[] = [];
    const photonGeo = new THREE.SphereGeometry(0.029, 10, 10);
    disposables.push(photonGeo);

    for (let i = 0; i < EDGES.length; i++) {
      const edge = EDGES[i];
      const na = nodeById.get(edge.from)!;
      const nb = nodeById.get(edge.to)!;
      const va = new THREE.Vector3(...na.pos);
      const vb = new THREE.Vector3(...nb.pos);
      const mid = va.clone().lerp(vb, 0.5);
      const bow = 0.16 + (i % 3) * 0.045;
      const dir = new THREE.Vector3(vb.x - va.x, 0, vb.z - va.z);
      if (dir.lengthSq() > 0.001) {
        const perp = new THREE.Vector3(-dir.z, 0, dir.x).normalize();
        mid.addScaledVector(perp, (i % 2 === 0 ? 1 : -1) * bow);
      } else {
        mid.x += (i % 2 === 0 ? 1 : -1) * 0.22;
      }
      const curve = new THREE.CatmullRomCurve3([va, mid, vb]);
      const radius = edge.bug ? 0.011 : edge.cross ? 0.0075 : 0.0052;
      const tubeGeo = new THREE.TubeGeometry(curve, 18, radius, 5, false);
      const tubeMat = new THREE.MeshBasicMaterial({
        color: REL_COLOR[edge.rel],
        transparent: true,
        opacity: 0.2,
        depthWrite: false,
      });
      group.add(new THREE.Mesh(tubeGeo, tubeMat));

      const pMat = new THREE.MeshBasicMaterial({
        color: 0xffd2bd,
        transparent: true,
        opacity: 0,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      });
      const photon = new THREE.Mesh(photonGeo, pMat);
      group.add(photon);

      edgeVisuals.push({ edge, curve, tubeMat, photon, photonMat: pMat, phase: (i * 0.13) % 1 });
      disposables.push(tubeGeo, tubeMat, pMat);
    }

    // Minimal collision-free floating labels
    const labelEls = new Map<string, HTMLDivElement>();
    labelLayer.innerHTML = "";
    for (const n of NODES) {
      const el = document.createElement("div");
      el.className = "font-mono";
      el.style.cssText =
        "position:absolute;left:0;top:0;font-size:10px;line-height:1.2;padding:2.5px 7px;border-radius:999px;white-space:nowrap;pointer-events:none;border:1px solid rgba(255,255,255,0.12);background:rgba(6,6,8,0.84);color:#f6f6f3;backdrop-filter:blur(8px);opacity:0;transition:opacity 160ms cubic-bezier(0.22,1,0.36,1);";
      labelLayer.appendChild(el);
      labelEls.set(n.id, el);
    }

    const raycaster = new THREE.Raycaster();
    const ptr = new THREE.Vector2();
    const tempV = new THREE.Vector3();
    const pTemp = new THREE.Vector3();
    let width = 800;
    let height = 560;

    const resize = () => {
      const rect = mount.getBoundingClientRect();
      width = Math.max(280, Math.floor(rect.width));
      height = Math.max(360, Math.floor(rect.height));
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      zoomRef.current = width < 520 ? 11.2 : width < 860 ? 9.1 : 7.85;
      camera.position.z = zoomRef.current;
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
      targetParallaxRef.current = { x: ny * 0.06, y: nx * 0.1 };
      if (dragRef.current.active) {
        const dx = e.clientX - dragRef.current.x;
        const dy = e.clientY - dragRef.current.y;
        if (Math.abs(dx) + Math.abs(dy) > 2) dragRef.current.moved = true;
        rotRef.current.y += dx * 0.007;
        rotRef.current.x = Math.max(-0.85, Math.min(1.05, rotRef.current.x + dy * 0.006));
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
      setAutoTour(false);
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

    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      zoomRef.current = Math.max(5.8, Math.min(12.8, zoomRef.current + e.deltaY * 0.004));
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
    mount.addEventListener("wheel", onWheel, { passive: false });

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

    const render = (now: number) => {
      if (visibleRef.current) {
        const dt = Math.max(0, (now - t0) * 0.001);
        if (!paused && !reduced && !dragRef.current.active) {
          rotRef.current.y += 0.0018;
        }
        starField.rotation.y = reduced ? 0 : dt * 0.012;
        group.rotation.x += (rotRef.current.x + targetParallaxRef.current.x - group.rotation.x) * 0.075;
        group.rotation.y += (rotRef.current.y + targetParallaxRef.current.y - group.rotation.y) * 0.075;
        camera.position.z += (zoomRef.current - camera.position.z) * 0.1;

        const m = modeRef.current;
        const activeId = hoverIdRef.current ?? selectedRef.current;
        const litNodes = new Set<string>([activeId]);

        for (const ev of edgeVisuals) {
          const isHoverEdge = Boolean(hoverIdRef.current) && (ev.edge.from === activeId || ev.edge.to === activeId);
          const on = isHoverEdge
            ? true
            : !hoverIdRef.current &&
              (m === "bug"
                ? Boolean(ev.edge.bug)
                : m === "edges"
                  ? Boolean(ev.edge.cross)
                  : m === "impact"
                    ? Boolean(ev.edge.impact)
                    : false);

          if (on) {
            litNodes.add(ev.edge.from);
            litNodes.add(ev.edge.to);
            ev.tubeMat.opacity = 0.92;
            ev.tubeMat.color.setHex(
              m === "bug" && !hoverIdRef.current
                ? 0xe98a68
                : m === "impact" && !hoverIdRef.current && ev.edge.rel === "TESTS"
                  ? 0x74d49b
                  : REL_COLOR[ev.edge.rel]
            );
            const rawU = (dt * (m === "bug" ? 0.4 : 0.28) + ev.phase) % 1;
            const u = Math.max(0.001, Math.min(0.999, rawU < 0 ? rawU + 1 : rawU));
            ev.curve.getPointAt(u, pTemp);
            ev.photon.position.copy(pTemp);
            ev.photonMat.opacity = 0.95;
            ev.photonMat.color.setHex(
              m === "edges" ? 0x9cd1f7 : m === "impact" ? 0x9cebb9 : 0xffccb3
            );
          } else {
            ev.tubeMat.opacity = m === "repo" ? 0.28 : m === "edges" ? 0.14 : 0.06;
            ev.tubeMat.color.setHex(REL_COLOR[ev.edge.rel]);
            ev.photonMat.opacity = 0;
          }
        }

        const labelCandidates: Array<{ id: string; text: string; x: number; y: number; prio: number; hot: boolean }> = [];
        for (const n of NODES) {
          const mesh = nodeMeshes.get(n.id)!;
          const mat = nodeMats.get(n.id)!;
          const glow = nodeGlows.get(n.id)!;
          const halo = nodeHalos.get(n.id)!;

          const isSel = n.id === activeId;
          const isLit = m === "repo" && !hoverIdRef.current ? true : litNodes.has(n.id);
          const isTop = m === "bug" && n.traceRank === 1;

          if (n.kind === "ROUTE" && !reduced) mesh.rotation.z = dt * 0.4;
          if (n.kind === "FILE" && !reduced) mesh.rotation.y = dt * 0.3;

          mat.opacity = isLit ? 1.0 : m === "edges" ? 0.38 : 0.22;
          mat.emissiveIntensity = isSel || isTop ? 0.9 : isLit ? 0.32 : 0.04;
          const sc = isSel ? 1.32 : isTop ? 1.22 : isLit ? 1.04 : 0.84;
          mesh.scale.lerp(tempV.set(sc, sc, sc), 0.14);

          const sMat = glow.material as THREE.SpriteMaterial;
          sMat.opacity = isSel || isTop ? 0.88 : isLit ? 0.22 : 0.025;
          const gs = isSel || isTop ? 0.98 + (reduced ? 0 : Math.sin(dt * 2.8) * 0.08) : 0.56;
          glow.scale.set(gs, gs, 1);

          halo.lookAt(camera.position);
          const hm = halo.material as THREE.MeshBasicMaterial;
          hm.opacity = isSel ? 0.82 : isTop ? 0.58 + (reduced ? 0 : Math.sin(dt * 3) * 0.18) : 0;

          const showLbl =
            isSel ||
            (m === "bug" && Boolean(n.traceRank) && n.traceRank! <= 5) ||
            (m === "edges" && (n.id === "rt_pay" || n.id === "db_ord" || n.id === "ui_upay")) ||
            (m === "impact" && (n.id === "svc_pay" || n.id === "db_ord" || n.id === "t_pay")) ||
            (m === "repo" && (n.id === "svc_pay" || n.id === "rt_pay" || n.id === "ui_btn"));

          if (showLbl) {
            mesh.getWorldPosition(tempV);
            tempV.project(camera);
            if (tempV.z < 1) {
              labelCandidates.push({
                id: n.id,
                text: m === "bug" && n.traceRank ? `#${n.traceRank} ${n.short}` : n.short,
                x: (tempV.x * 0.5 + 0.5) * width,
                y: (-tempV.y * 0.5 + 0.5) * height,
                prio: isSel ? 10 : n.traceRank ? 8 - n.traceRank : 3,
                hot: isSel || isTop,
              });
            }
          }
        }

        labelCandidates.sort((a, b) => b.prio - a.prio);
        const placed: Array<{ x: number; y: number; w: number; h: number }> = [];
        const shown = new Set<string>();
        const maxLbl = width < 520 ? 3 : 5;

        for (const cand of labelCandidates) {
          if (placed.length >= maxLbl && !cand.hot) continue;
          const lw = cand.text.length * 6.4 + 18;
          const lh = 22;
          let lx = cand.x > width * 0.62 ? Math.max(12, cand.x - lw - 14) : Math.max(12, Math.min(width - lw - 12, cand.x + 14));
          let ly = Math.max(58, Math.min(height - lh - 14, cand.y - lh / 2));
          let blocked = false;
          for (const p of placed) {
            if (!(lx + lw + 6 < p.x || lx > p.x + p.w + 6 || ly + lh + 4 < p.y || ly > p.y + p.h + 4)) {
              ly = p.y + p.h + 6;
              if (ly + lh > height - 12) blocked = true;
            }
          }
          if (blocked && !cand.hot) continue;
          placed.push({ x: lx, y: ly, w: lw, h: lh });
          shown.add(cand.id);
          const el = labelEls.get(cand.id)!;
          el.textContent = cand.text;
          el.style.transform = `translate3d(${lx.toFixed(1)}px, ${ly.toFixed(1)}px, 0)`;
          el.style.opacity = "1";
          el.style.borderColor = cand.hot ? "rgba(224,123,88,0.68)" : "rgba(255,255,255,0.14)";
          el.style.color = cand.hot ? "#ffd6c2" : "#e8e8e2";
        }
        for (const [id, el] of labelEls.entries()) {
          if (!shown.has(id)) el.style.opacity = "0";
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
      mount.removeEventListener("wheel", onWheel);
      for (const d of disposables) d.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === mount) mount.removeChild(renderer.domElement);
    };
  }, [paused, reduced]);

  const selected = useMemo(() => NODES.find((n) => n.id === selectedId) ?? NODES[20], [selectedId]);
  const selectedEdges = useMemo(
    () => EDGES.filter((e) => e.from === selected.id || e.to === selected.id),
    [selected.id]
  );
  const activeStep = DEMO_SEQUENCE.find((s) => s.id === mode) ?? DEMO_SEQUENCE[2];

  if (webglFailed) return <HeroGraph />;

  function handleKeyDown(e: React.KeyboardEvent<HTMLDivElement>) {
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      rotRef.current.y -= 0.16;
      setAutoTour(false);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      rotRef.current.y += 0.16;
      setAutoTour(false);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      rotRef.current.x = Math.max(-0.85, rotRef.current.x - 0.12);
      setAutoTour(false);
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      rotRef.current.x = Math.min(1.05, rotRef.current.x + 0.12);
      setAutoTour(false);
    } else if (e.key.toLowerCase() === "r") {
      rotRef.current = { ...DEFAULT_ROT };
      zoomRef.current = 7.85;
    }
  }

  return (
    <div
      style={{
        position: "relative",
        borderRadius: "22px",
        border: "1px solid rgba(255,255,255,0.09)",
        background:
          "radial-gradient(circle at 50% 42%, rgba(30,22,20,0.65) 0%, #060608 58%, #020203 100%)",
        overflow: "hidden",
        boxShadow: "0 40px 110px rgba(0,0,0,0.75), inset 0 1px 0 rgba(255,255,255,0.06)",
      }}
    >
      {/* Top interactive mode bar */}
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
          padding: "1rem 1.2rem",
          flexWrap: "wrap",
          pointerEvents: "none",
        }}
      >
        <div
          role="tablist"
          aria-label="Interactive repository demo step"
          style={{
            display: "inline-flex",
            gap: "0.18rem",
            padding: "0.22rem",
            borderRadius: "999px",
            background: "rgba(10,10,12,0.8)",
            border: "1px solid rgba(255,255,255,0.1)",
            backdropFilter: "blur(12px)",
            pointerEvents: "auto",
            flexWrap: "wrap",
          }}
        >
          {DEMO_SEQUENCE.map((opt) => {
            const active = mode === opt.id;
            return (
              <button
                key={opt.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => {
                  setAutoTour(false);
                  setMode(opt.id);
                  setSelectedId(opt.focus);
                }}
                style={{
                  minHeight: "28px",
                  paddingInline: "0.78rem",
                  borderRadius: "999px",
                  fontSize: "0.75rem",
                  fontWeight: active ? 500 : 400,
                  border: "none",
                  background: active ? "#f6f6f3" : "transparent",
                  color: active ? "#050506" : "rgba(246,246,243,0.68)",
                  cursor: "pointer",
                  transition: "background-color 140ms, color 140ms",
                }}
              >
                {opt.label}
              </button>
            );
          })}
        </div>

        <div style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem", pointerEvents: "auto" }}>
          <span className="font-mono hidden sm:inline" style={{ fontSize: "0.68rem", color: "rgba(246,246,243,0.5)", marginRight: "0.35rem" }}>
            44 nodes · {EDGES.length} typed edges
          </span>
          <button
            type="button"
            onClick={() => {
              const nextPaused = !paused;
              setPaused(nextPaused);
              if (!nextPaused) setAutoTour(true);
            }}
            aria-label={paused ? "Play interactive demo" : "Pause interactive demo"}
            style={{
              width: "30px",
              height: "30px",
              borderRadius: "999px",
              border: "1px solid rgba(255,255,255,0.12)",
              background: "rgba(10,10,12,0.8)",
              color: "#f6f6f3",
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
              zoomRef.current = 7.85;
              setSelectedId("svc_pay");
              setMode("bug");
              setPaused(false);
              setAutoTour(true);
            }}
            aria-label="Reset 3D demo"
            style={{
              width: "30px",
              height: "30px",
              borderRadius: "999px",
              border: "1px solid rgba(255,255,255,0.12)",
              background: "rgba(10,10,12,0.8)",
              color: "#f6f6f3",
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

      {/* Main WebGL canvas — grand flagship height */}
      <div style={{ position: "relative", width: "100%", height: "clamp(440px, 54vw, 660px)" }}>
        <div
          ref={mountRef}
          tabIndex={0}
          role="img"
          aria-label="Interactive 44-node 3D OntoGraph repository ontology graph across 5 stack layers. Drag to rotate, scroll to zoom, click any node to inspect edges."
          onKeyDown={handleKeyDown}
          style={{ width: "100%", height: "100%", touchAction: "none", cursor: "grab" }}
        />
        <div
          ref={labelLayerRef}
          aria-hidden="true"
          style={{ position: "absolute", inset: 0, pointerEvents: "none", overflow: "hidden" }}
        />
      </div>

      {/* Auto-tour thin progress line */}
      {autoTour && !paused && !reduced && (
        <div style={{ height: "1px", width: "100%", background: "rgba(255,255,255,0.06)", overflow: "hidden" }}>
          <div
            key={mode}
            style={{
              height: "100%",
              width: "100%",
              background: "var(--accent)",
              transformOrigin: "left",
              animation: "og-progress 4.2s linear forwards",
            }}
          />
        </div>
      )}

      {/* Ultra-clean 1-line narration & inspector footer */}
      <div
        style={{
          borderTop: "1px solid rgba(255,255,255,0.08)",
          background: "rgba(6,6,8,0.94)",
          padding: "1rem 1.3rem",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "1rem",
          flexWrap: "wrap",
          color: "#f6f6f3",
        }}
      >
        <div style={{ display: "grid", gap: "0.22rem", minWidth: 0 }}>
          <div style={{ display: "flex", alignItems: "center", gap: "0.55rem", flexWrap: "wrap" }}>
            <span className="og-live-dot" aria-hidden="true" />
            <span style={{ fontSize: "0.86rem", fontWeight: 500 }}>{activeStep.caption}</span>
          </div>
          <div className="font-mono" style={{ fontSize: "0.72rem", color: "#8a8a84" }}>
            Selected: <span style={{ color: "#f6f6f3" }}>{selected.label}</span> ({selected.kind}) · {selectedEdges.length} edges · {selected.summary}
          </div>
        </div>

        <div className="font-mono" style={{ display: "flex", gap: "0.85rem", flexWrap: "wrap", fontSize: "0.68rem", color: "#8a8a84" }}>
          {[
            { label: "FILE", color: "#d8d7d0" },
            { label: "SYMBOL", color: "#e07b58" },
            { label: "ROUTE", color: "#7ab3df" },
            { label: "DATA", color: "#74d49b" },
            { label: "TEST", color: "#7e7e78" },
          ].map((k) => (
            <span key={k.label} style={{ display: "inline-flex", alignItems: "center", gap: "0.32rem" }}>
              <span style={{ width: "6.5px", height: "6.5px", borderRadius: "999px", background: k.color, display: "inline-block" }} />
              {k.label}
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}
