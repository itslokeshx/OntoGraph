import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { Play, Pause, ArrowRight, RotateCcw } from "lucide-react";
import rawTrace from "../../data/demo-trace.json";
import type { DemoTrace, PlaneName, RelationName, TraceNode } from "./xrayTypes";

type StageId = 0 | 1 | 2 | 3 | 4;

interface StageMeta {
  id: StageId;
  code: string;
  short: string;
  title: string;
  summary: string;
  stat: string;
}

interface CanvasNodeSpec {
  id: string;
  label: string;
  sub: string;
  plane: PlaneName;
  x: number;
  y: number;
  onBugPath: boolean;
  rank?: number;
}

interface CanvasEdgeSpec {
  id: string;
  src: string;
  dst: string;
  relation: RelationName;
  onBugPath: boolean;
}

const STAGES: StageMeta[] = [
  {
    id: 0,
    code: "01",
    short: "Pipeline",
    title: "Local index across four ontology planes",
    summary: "Tree-sitter extracts symbols, routes, and data models into an mmap OGCSR graph and SQLite FTS5 store on CPU.",
    stat: "15 files · 128 ms sync",
  },
  {
    id: 1,
    code: "02",
    short: "Query",
    title: "Adaptive routing narrows the search space",
    summary: "A vague bug report and stack trace hit lexical FTS5, graph PPR, and Pure-NumPy Rel-GATv2 without embedding whole files.",
    stat: "0.15 ms route · 10.5 ms CPU rank",
  },
  {
    id: 2,
    code: "03",
    short: "Connected",
    title: "Cross-file causal path from click to ledger",
    summary: "Static UI, HTTP, call, and data edges connect the retry button through the API route into the missing idempotency guard.",
    stat: "7 hops · 4 planes bridged",
  },
  {
    id: 3,
    code: "04",
    short: "4 Planes",
    title: "Inspect planes and relation types directly",
    summary: "Filter Interface, Routes, Code, or Data layers — and toggle static CALLS, HTTP_LINK, UI_LINK, ACCESSES_DATA, and TESTS edges.",
    stat: "4 planes · 5 relation types",
  },
  {
    id: 4,
    code: "05",
    short: "Pack",
    title: "Minimal sufficient evidence delivered inline",
    summary: "Noise dims away. Only ranked line-numbered code, redacted secrets, and static links enter the agent context under 9.8 KiB.",
    stat: "2,504 B wire · ~835 tok",
  },
];

const STAGE_DURATION_MS = 3800;

const PLANES: Array<{ name: PlaneName; y: number; h: number; color: string; desc: string }> = [
  { name: "Interface", y: 20, h: 96, color: "#7cc8ff", desc: "UI components & API clients" },
  { name: "Routes", y: 130, h: 88, color: "#a5d4ff", desc: "HTTP endpoints & routers" },
  { name: "Code", y: 232, h: 120, color: "#64b8ff", desc: "Controllers, services & tests" },
  { name: "Data", y: 366, h: 92, color: "#4f9ad8", desc: "Models, ledgers & locks" },
];

const RELATIONS: Array<{ name: RelationName; label: string; color: string; dashed?: boolean }> = [
  { name: "UI_LINK", label: "UI", color: "#8ed1ff" },
  { name: "CALLS", label: "Calls", color: "#64b8ff" },
  { name: "HTTP_LINK", label: "HTTP", color: "#b6dcff" },
  { name: "ACCESSES_DATA", label: "Data", color: "#55a3e0" },
  { name: "TESTS", label: "Tests", color: "#7f92b3", dashed: true },
];

const CANVAS_NODES: CanvasNodeSpec[] = [
  {
    id: "sym:packages/web/src/CheckoutButton.tsx:CheckoutButton:component",
    label: "CheckoutButton",
    sub: "CheckoutButton.tsx",
    plane: "Interface",
    x: 165,
    y: 68,
    onBugPath: true,
    rank: 2,
  },
  {
    id: "sym:packages/web/src/paymentClient.ts:submitPayment:function",
    label: "submitPayment",
    sub: "paymentClient.ts",
    plane: "Interface",
    x: 410,
    y: 68,
    onBugPath: true,
    rank: 1,
  },
  {
    id: "sym:packages/web/src/CartSummary.tsx:CartSummary:component",
    label: "CartSummary",
    sub: "CartSummary.tsx",
    plane: "Interface",
    x: 635,
    y: 68,
    onBugPath: false,
  },
  {
    id: "route:packages/api::packages/api/src/routes/payments.ts#paymentRouter:POST:/api/payments",
    label: "POST /api/payments",
    sub: "routes/payments.ts",
    plane: "Routes",
    x: 330,
    y: 174,
    onBugPath: true,
    rank: 5,
  },
  {
    id: "route:packages/api::packages/api/src/routes/payments.ts#paymentRouter:GET:/api/orders/:param",
    label: "GET /api/orders/:id",
    sub: "routes/payments.ts",
    plane: "Routes",
    x: 605,
    y: 174,
    onBugPath: false,
  },
  {
    id: "sym:packages/api/src/controllers/paymentController.ts:handleCreatePayment:function",
    label: "handleCreatePayment",
    sub: "paymentController.ts",
    plane: "Code",
    x: 175,
    y: 282,
    onBugPath: true,
    rank: 4,
  },
  {
    id: "sym:packages/core/src/services/paymentService.ts:chargeOrder:function",
    label: "chargeOrder",
    sub: "paymentService.ts",
    plane: "Code",
    x: 405,
    y: 282,
    onBugPath: true,
    rank: 3,
  },
  {
    id: "sym:packages/core/src/services/idempotencyGuard.ts:acquirePaymentLock:function",
    label: "acquirePaymentLock",
    sub: "idempotencyGuard.ts",
    plane: "Code",
    x: 625,
    y: 282,
    onBugPath: true,
    rank: 7,
  },
  {
    id: "sym:packages/tests/src/payments.test.ts:testDuplicateChargeGuard:function",
    label: "testDuplicateCharge",
    sub: "payments.test.ts",
    plane: "Code",
    x: 520,
    y: 332,
    onBugPath: false,
  },
  {
    id: "data:prisma:model:orders",
    label: "orders",
    sub: "prisma model",
    plane: "Data",
    x: 245,
    y: 412,
    onBugPath: true,
  },
  {
    id: "data:prisma:model:payment_ledger",
    label: "payment_ledger",
    sub: "prisma model",
    plane: "Data",
    x: 445,
    y: 412,
    onBugPath: true,
  },
  {
    id: "data:prisma:model:idempotency_keys",
    label: "idempotency_keys",
    sub: "prisma model",
    plane: "Data",
    x: 635,
    y: 412,
    onBugPath: true,
  },
];

const CANVAS_EDGES: CanvasEdgeSpec[] = [
  {
    id: "e-ui-call",
    src: "sym:packages/web/src/CheckoutButton.tsx:CheckoutButton:component",
    dst: "sym:packages/web/src/paymentClient.ts:submitPayment:function",
    relation: "UI_LINK",
    onBugPath: true,
  },
  {
    id: "e-http-req",
    src: "sym:packages/web/src/paymentClient.ts:submitPayment:function",
    dst: "route:packages/api::packages/api/src/routes/payments.ts#paymentRouter:POST:/api/payments",
    relation: "HTTP_LINK",
    onBugPath: true,
  },
  {
    id: "e-http-ctrl",
    src: "route:packages/api::packages/api/src/routes/payments.ts#paymentRouter:POST:/api/payments",
    dst: "sym:packages/api/src/controllers/paymentController.ts:handleCreatePayment:function",
    relation: "HTTP_LINK",
    onBugPath: true,
  },
  {
    id: "e-ctrl-svc",
    src: "sym:packages/api/src/controllers/paymentController.ts:handleCreatePayment:function",
    dst: "sym:packages/core/src/services/paymentService.ts:chargeOrder:function",
    relation: "CALLS",
    onBugPath: true,
  },
  {
    id: "e-svc-lock",
    src: "sym:packages/core/src/services/paymentService.ts:chargeOrder:function",
    dst: "sym:packages/core/src/services/idempotencyGuard.ts:acquirePaymentLock:function",
    relation: "CALLS",
    onBugPath: true,
  },
  {
    id: "e-svc-orders",
    src: "sym:packages/core/src/services/paymentService.ts:chargeOrder:function",
    dst: "data:prisma:model:orders",
    relation: "ACCESSES_DATA",
    onBugPath: true,
  },
  {
    id: "e-svc-ledger",
    src: "sym:packages/core/src/services/paymentService.ts:chargeOrder:function",
    dst: "data:prisma:model:payment_ledger",
    relation: "ACCESSES_DATA",
    onBugPath: true,
  },
  {
    id: "e-lock-keys",
    src: "sym:packages/core/src/services/idempotencyGuard.ts:acquirePaymentLock:function",
    dst: "data:prisma:model:idempotency_keys",
    relation: "ACCESSES_DATA",
    onBugPath: true,
  },
  {
    id: "e-cart-orders",
    src: "sym:packages/web/src/CartSummary.tsx:CartSummary:component",
    dst: "route:packages/api::packages/api/src/routes/payments.ts#paymentRouter:GET:/api/orders/:param",
    relation: "HTTP_LINK",
    onBugPath: false,
  },
  {
    id: "e-test-charge",
    src: "sym:packages/tests/src/payments.test.ts:testDuplicateChargeGuard:function",
    dst: "sym:packages/core/src/services/paymentService.ts:chargeOrder:function",
    relation: "TESTS",
    onBugPath: false,
  },
  {
    id: "e-test-lock",
    src: "sym:packages/tests/src/payments.test.ts:testDuplicateChargeGuard:function",
    dst: "sym:packages/core/src/services/idempotencyGuard.ts:acquirePaymentLock:function",
    relation: "TESTS",
    onBugPath: false,
  },
];

function makeCurvePath(a: CanvasNodeSpec, b: CanvasNodeSpec): string {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  if (Math.abs(dy) < 18) {
    const mx = (a.x + b.x) / 2;
    const arch = a.plane === "Interface" ? -20 : -16;
    return `M ${a.x} ${a.y} Q ${mx} ${a.y + arch} ${b.x} ${b.y}`;
  }
  const c1x = a.x + dx * 0.12;
  const c1y = a.y + dy * 0.56;
  const c2x = b.x - dx * 0.12;
  const c2y = b.y - dy * 0.44;
  return `M ${a.x} ${a.y} C ${c1x} ${c1y}, ${c2x} ${c2y}, ${b.x} ${b.y}`;
}

export default function HowItWorksUnified() {
  const trace = rawTrace as unknown as DemoTrace;
  const reduced = useReducedMotion();

  const [stage, setStage] = useState<StageId>(0);
  const [stageProgress, setStageProgress] = useState(0);
  const [selectedId, setSelectedId] = useState<string>(
    "sym:packages/core/src/services/paymentService.ts:chargeOrder:function"
  );
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [planeFilter, setPlaneFilter] = useState<PlaneName | "All">("All");
  const [enabledRelations, setEnabledRelations] = useState<Set<RelationName>>(
    () => new Set<RelationName>(["UI_LINK", "CALLS", "HTTP_LINK", "ACCESSES_DATA", "TESTS"])
  );
  const [playing, setPlaying] = useState(true);
  const containerRef = useRef<HTMLDivElement | null>(null);

  const traceNodeMap = useMemo(() => {
    const map = new Map<string, TraceNode>();
    for (const n of trace.graph.nodes) {
      map.set(n.id, n);
    }
    return map;
  }, [trace]);

  const canvasNodeMap = useMemo(() => {
    const map = new Map<string, CanvasNodeSpec>();
    for (const n of CANVAS_NODES) map.set(n.id, n);
    return map;
  }, []);

  useEffect(() => {
    if (!playing || reduced) return;
    let start = performance.now();
    let raf = 0;

    const tick = (now: number) => {
      const elapsed = now - start;
      if (elapsed >= STAGE_DURATION_MS) {
        start = now;
        setStageProgress(0);
        setStage((cur) => ((cur + 1) % 5) as StageId);
      } else {
        setStageProgress(elapsed / STAGE_DURATION_MS);
      }
      raf = window.requestAnimationFrame(tick);
    };

    raf = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(raf);
  }, [playing, reduced, stage]);

  useEffect(() => {
    if (stage === 1) {
      setSelectedId("sym:packages/web/src/paymentClient.ts:submitPayment:function");
    } else if (stage === 2) {
      setSelectedId("sym:packages/core/src/services/paymentService.ts:chargeOrder:function");
    } else if (stage === 4) {
      setSelectedId("sym:packages/web/src/paymentClient.ts:submitPayment:function");
    }
    if (stage !== 3) {
      setPlaneFilter("All");
    }
  }, [stage]);

  const selectStageManual = useCallback((next: StageId) => {
    setPlaying(false);
    setStageProgress(1);
    setStage(next);
  }, []);

  const onStageKey = useCallback((e: React.KeyboardEvent) => {
    if (e.key === "ArrowRight") {
      e.preventDefault();
      selectStageManual(Math.min(4, stage + 1) as StageId);
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      selectStageManual(Math.max(0, stage - 1) as StageId);
    }
  }, [stage, selectStageManual]);

  const toggleRelation = (rel: RelationName) => {
    setEnabledRelations((prev) => {
      const next = new Set(prev);
      if (next.has(rel)) {
        if (next.size > 1) next.delete(rel);
      } else {
        next.add(rel);
      }
      return next;
    });
  };

  const activeNodeSpec = canvasNodeMap.get(hoveredId ?? selectedId) ?? CANVAS_NODES[6];
  const activeTraceNode = traceNodeMap.get(activeNodeSpec.id);
  const activeStage = STAGES[stage];

  const completionPct =
    playing && !reduced
      ? Math.min(100, Math.round(((stage + stageProgress) / STAGES.length) * 100))
      : Math.round(((stage + 1) / STAGES.length) * 100);

  const neighborEdges = useMemo(() => {
    return CANVAS_EDGES.filter(
      (e) => e.src === activeNodeSpec.id || e.dst === activeNodeSpec.id
    );
  }, [activeNodeSpec.id]);

  const isNodeActive = (n: CanvasNodeSpec) => {
    if (planeFilter !== "All" && n.plane !== planeFilter) return false;
    if (stage === 1) return Boolean(n.rank && n.rank <= 4);
    if (stage === 2) return n.onBugPath;
    if (stage === 4) return n.rank === 1 || n.rank === 2 || n.rank === 3;
    return true;
  };

  const isEdgeVisible = (e: CanvasEdgeSpec) => {
    if (!enabledRelations.has(e.relation)) return false;
    const a = canvasNodeMap.get(e.src);
    const b = canvasNodeMap.get(e.dst);
    if (!a || !b) return false;
    if (planeFilter !== "All" && a.plane !== planeFilter && b.plane !== planeFilter) {
      return false;
    }
    return true;
  };

  const isEdgeHighlighted = (e: CanvasEdgeSpec) => {
    if (hoveredId && (e.src === hoveredId || e.dst === hoveredId)) return true;
    if (stage === 2) return e.onBugPath;
    if (stage === 4) {
      return (
        e.id === "e-ui-call" ||
        e.id === "e-http-req" ||
        e.id === "e-ctrl-svc"
      );
    }
    if (e.src === selectedId || e.dst === selectedId) return true;
    return stage === 0 && e.onBugPath;
  };

  const deliveryPreview = useMemo(() => {
    const lines = trace.delivery.packet_markdown.split("\n");
    return lines.slice(0, 17).join("\n");
  }, [trace]);

  const resetView = () => {
    setStage(0);
    setStageProgress(0);
    setPlaneFilter("All");
    setEnabledRelations(new Set<RelationName>(["UI_LINK", "CALLS", "HTTP_LINK", "ACCESSES_DATA", "TESTS"]));
    setSelectedId("sym:packages/core/src/services/paymentService.ts:chargeOrder:function");
    setPlaying(!reduced);
  };

  return (
    <div
      ref={containerRef}
      onKeyDown={onStageKey}
      className="og-glass"
      style={{
        display: "grid",
        gridTemplateColumns: "minmax(0, 1fr)",
        overflow: "hidden",
      }}
    >
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "0.75rem",
          flexWrap: "wrap",
          padding: "0.85rem clamp(1rem, 2.4vw, 1.5rem)",
          backgroundColor: "rgba(4, 7, 15, 0.7)",
        }}
      >
        <div
          role="tablist"
          aria-label="How OntoGraph works stages"
          style={{
            display: "flex",
            alignItems: "center",
            gap: "0.28rem",
            flexWrap: "wrap",
          }}
        >
          {STAGES.map((st) => {
            const on = stage === st.id;
            return (
              <button
                key={st.code}
                type="button"
                role="tab"
                aria-selected={on}
                onClick={() => selectStageManual(st.id)}
                style={{
                  position: "relative",
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "0.4rem",
                  minHeight: "34px",
                  padding: "0 0.8rem",
                  borderRadius: "8px",
                  border: "1px solid transparent",
                  background: "transparent",
                  color: on ? "var(--text)" : "var(--text-muted)",
                  fontSize: "0.82rem",
                  fontWeight: on ? 500 : 400,
                  cursor: "pointer",
                  transition: "color var(--dur-feedback) var(--ease-standard)",
                }}
              >
                {on && (
                  <motion.span
                    layoutId="hiw-stage-pill"
                    transition={reduced ? { duration: 0 } : { type: "spring", stiffness: 460, damping: 36 }}
                    style={{
                      position: "absolute",
                      inset: 0,
                      borderRadius: "8px",
                      backgroundColor: "rgba(100, 184, 255, 0.14)",
                      border: "1px solid rgba(100, 184, 255, 0.36)",
                      zIndex: 0,
                    }}
                  />
                )}
                <span className="font-mono" style={{ position: "relative", zIndex: 1, fontSize: "0.7rem", color: on ? "var(--signal-text)" : "var(--text-dim)" }}>
                  {st.code}
                </span>
                <span style={{ position: "relative", zIndex: 1 }}>{st.short}</span>
              </button>
            );
          })}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
          <span
            className="font-mono"
            aria-label={`Walkthrough progress ${completionPct} percent`}
            style={{
              fontSize: "0.73rem",
              color: "var(--signal-text)",
              minWidth: "36px",
              textAlign: "right",
            }}
          >
            {completionPct}%
          </span>

          {!reduced && (
            <button
              type="button"
              onClick={() => {
                setPlaying((p) => !p);
                setStageProgress(0);
              }}
              aria-pressed={playing}
              className="og-tab-quiet"
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "0.32rem",
                border: "1px solid var(--border)",
              }}
            >
              {playing ? <Pause size={13} aria-hidden="true" /> : <Play size={13} aria-hidden="true" />}
              <span>{playing ? "Pause" : "Auto-play"}</span>
            </button>
          )}

          <button
            type="button"
            onClick={resetView}
            aria-label="Reset diagram"
            className="og-tab-quiet"
            style={{
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              paddingInline: "0.55rem",
              border: "1px solid var(--border)",
            }}
          >
            <RotateCcw size={13} aria-hidden="true" />
          </button>

          <a
            href="/explorer"
            className="og-inline-link"
            style={{ fontSize: "0.78rem", marginLeft: "0.15rem" }}
          >
            <span>3D explorer</span>
            <span className="og-arrow" aria-hidden="true">↗</span>
          </a>
        </div>
      </div>

      <div
        role="progressbar"
        aria-valuenow={completionPct}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label="Pipeline walkthrough completion"
        style={{
          height: "2.5px",
          width: "100%",
          backgroundColor: "rgba(196, 220, 255, 0.1)",
          borderBottom: "1px solid var(--border)",
          overflow: "hidden",
        }}
      >
        <div
          style={{
            height: "100%",
            width: `${completionPct}%`,
            backgroundColor: "#64b8ff",
            transition: playing && !reduced ? "none" : "width 240ms cubic-bezier(0.22, 1, 0.36, 1)",
          }}
        />
      </div>

      <div className="og-hiw-grid">
        <div
          style={{
            position: "relative",
            padding: "clamp(0.9rem, 2vw, 1.35rem)",
            backgroundColor: "rgba(5, 8, 17, 0.82)",
            display: "grid",
            gridTemplateRows: "auto 1fr auto",
            gap: "0.75rem",
            minWidth: 0,
          }}
        >
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "0.65rem",
              flexWrap: "wrap",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: "0.32rem", flexWrap: "wrap" }}>
              <span className="font-mono" style={{ fontSize: "0.68rem", color: "var(--text-dim)", textTransform: "uppercase", letterSpacing: "0.06em", marginRight: "0.2rem" }}>
                Planes
              </span>
              {(["All", "Interface", "Routes", "Code", "Data"] as Array<PlaneName | "All">).map((pl) => {
                const active = planeFilter === pl;
                return (
                  <button
                    key={pl}
                    type="button"
                    aria-pressed={active}
                    onClick={() => {
                      setPlaying(false);
                      setPlaneFilter(pl);
                    }}
                    className="font-mono"
                    style={{
                      fontSize: "0.71rem",
                      padding: "0.18rem 0.55rem",
                      borderRadius: "6px",
                      border: `1px solid ${active ? "rgba(100, 184, 255, 0.42)" : "var(--border)"}`,
                      backgroundColor: active ? "rgba(100, 184, 255, 0.14)" : "transparent",
                      color: active ? "var(--text)" : "var(--text-muted)",
                      cursor: "pointer",
                      transition: "border-color 140ms ease, background-color 140ms ease, color 140ms ease",
                    }}
                  >
                    {pl}
                  </button>
                );
              })}
            </div>

            <div style={{ display: "flex", alignItems: "center", gap: "0.28rem", flexWrap: "wrap" }}>
              {RELATIONS.map((rel) => {
                const on = enabledRelations.has(rel.name);
                return (
                  <button
                    key={rel.name}
                    type="button"
                    aria-pressed={on}
                    onClick={() => toggleRelation(rel.name)}
                    className="font-mono"
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      gap: "0.28rem",
                      fontSize: "0.68rem",
                      padding: "0.16rem 0.48rem",
                      borderRadius: "5px",
                      border: `1px solid ${on ? "rgba(196, 220, 255, 0.24)" : "rgba(196, 220, 255, 0.08)"}`,
                      backgroundColor: on ? "rgba(196, 220, 255, 0.06)" : "transparent",
                      color: on ? "var(--text-secondary)" : "var(--text-dim)",
                      opacity: on ? 1 : 0.55,
                      cursor: "pointer",
                    }}
                  >
                    <span
                      aria-hidden="true"
                      style={{
                        width: "7px",
                        height: "2px",
                        backgroundColor: rel.color,
                        display: "inline-block",
                      }}
                    />
                    <span>{rel.label}</span>
                  </button>
                );
              })}
            </div>
          </div>

          <div style={{ width: "100%", overflowX: "auto" }}>
            <svg
              viewBox="0 0 760 476"
              role="img"
              aria-label="Interactive four-plane OntoGraph repository dependency graph"
              style={{
                width: "100%",
                minWidth: "560px",
                height: "auto",
                display: "block",
              }}
            >
              <defs>
                <marker
                  id="og-arrow-lit"
                  viewBox="0 0 8 8"
                  refX="7"
                  refY="4"
                  markerWidth="6"
                  markerHeight="6"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 1 L 7 4 L 0 7 z" fill="#64b8ff" />
                </marker>
                <marker
                  id="og-arrow-dim"
                  viewBox="0 0 8 8"
                  refX="7"
                  refY="4"
                  markerWidth="5"
                  markerHeight="5"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 1 L 7 4 L 0 7 z" fill="rgba(196, 220, 255, 0.28)" />
                </marker>
              </defs>

              {PLANES.map((pl) => {
                const planeFocused = planeFilter === "All" || planeFilter === pl.name;
                return (
                  <g
                    key={pl.name}
                    style={{
                      opacity: planeFocused ? 1 : 0.22,
                      transition: "opacity 220ms cubic-bezier(0.22, 1, 0.36, 1)",
                      cursor: "pointer",
                    }}
                    onClick={() => {
                      setPlaying(false);
                      setPlaneFilter((cur) => (cur === pl.name ? "All" : pl.name));
                    }}
                  >
                    <rect
                      x={12}
                      y={pl.y}
                      width={736}
                      height={pl.h}
                      rx={10}
                      fill={planeFilter === pl.name ? "rgba(100, 184, 255, 0.08)" : "rgba(16, 24, 44, 0.42)"}
                      stroke={planeFilter === pl.name ? "rgba(100, 184, 255, 0.42)" : "rgba(196, 220, 255, 0.11)"}
                      strokeWidth={1}
                    />
                    <text
                      x={26}
                      y={pl.y + 20}
                      fill={pl.color}
                      fontSize="10.5"
                      fontFamily="var(--font-mono)"
                      fontWeight="600"
                      letterSpacing="0.06em"
                    >
                      {pl.name.toUpperCase()}
                    </text>
                    <text
                      x={26}
                      y={pl.y + 34}
                      fill="rgba(196, 220, 255, 0.42)"
                      fontSize="9.5"
                      fontFamily="var(--font-sans)"
                    >
                      {pl.desc}
                    </text>
                  </g>
                );
              })}

              {CANVAS_EDGES.map((edge, idx) => {
                if (!isEdgeVisible(edge)) return null;
                const a = canvasNodeMap.get(edge.src);
                const b = canvasNodeMap.get(edge.dst);
                if (!a || !b) return null;
                const d = makeCurvePath(a, b);
                const lit = isEdgeHighlighted(edge);
                const relMeta = RELATIONS.find((r) => r.name === edge.relation);

                return (
                  <g key={edge.id}>
                    <path
                      d={d}
                      fill="none"
                      stroke={lit ? (relMeta?.color ?? "#64b8ff") : "rgba(196, 220, 255, 0.16)"}
                      strokeWidth={lit ? 1.85 : 1.05}
                      strokeDasharray={relMeta?.dashed ? "4 4" : undefined}
                      markerEnd={lit ? "url(#og-arrow-lit)" : "url(#og-arrow-dim)"}
                      style={{
                        transition: "stroke 220ms ease, stroke-width 220ms ease, opacity 220ms ease",
                        opacity: lit ? 0.94 : 0.45,
                      }}
                    />

                    {lit && !reduced && (
                      <motion.path
                        d={d}
                        fill="none"
                        stroke="#dbeeff"
                        strokeWidth={2.35}
                        strokeLinecap="round"
                        initial={{ pathLength: 0.14, pathOffset: 0, opacity: 0 }}
                        animate={{
                          pathLength: [0.14, 0.22, 0.14],
                          pathOffset: [0, 0.86],
                          opacity: [0, 1, 1, 0],
                        }}
                        transition={{
                          duration: 1.35,
                          delay: (idx % 6) * 0.18,
                          repeat: Infinity,
                          repeatDelay: 0.75,
                          ease: [0.22, 1, 0.36, 1],
                        }}
                      />
                    )}
                  </g>
                );
              })}

              {CANVAS_NODES.map((node) => {
                const active = isNodeActive(node);
                const selected = selectedId === node.id;
                const hovered = hoveredId === node.id;
                const w = Math.max(122, node.label.length * 7.2 + 28);
                const h = 42;
                const rx = node.x - w / 2;
                const ry = node.y - h / 2;

                return (
                  <g
                    key={node.id}
                    tabIndex={0}
                    role="button"
                    aria-label={`${node.label} in ${node.plane} plane`}
                    aria-pressed={selected}
                    onClick={() => {
                      setPlaying(false);
                      setSelectedId(node.id);
                    }}
                    onMouseEnter={() => setHoveredId(node.id)}
                    onMouseLeave={() => setHoveredId((cur) => (cur === node.id ? null : cur))}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        setPlaying(false);
                        setSelectedId(node.id);
                      }
                    }}
                    style={{
                      cursor: "pointer",
                      opacity: active ? 1 : 0.24,
                      transition: "opacity 220ms cubic-bezier(0.22, 1, 0.36, 1)",
                      outline: "none",
                    }}
                  >
                    {(selected || hovered) && (
                      <rect
                        x={rx - 4}
                        y={ry - 4}
                        width={w + 8}
                        height={h + 8}
                        rx={11}
                        fill="none"
                        stroke="#64b8ff"
                        strokeOpacity={selected ? 0.68 : 0.38}
                        strokeWidth={1.25}
                      />
                    )}

                    <rect
                      x={rx}
                      y={ry}
                      width={w}
                      height={h}
                      rx={8}
                      fill={
                        selected
                          ? "rgba(16, 36, 68, 0.96)"
                          : node.onBugPath && stage >= 2
                            ? "rgba(11, 24, 46, 0.94)"
                            : "rgba(9, 14, 28, 0.94)"
                      }
                      stroke={
                        selected
                          ? "#64b8ff"
                          : node.onBugPath
                            ? "rgba(100, 184, 255, 0.44)"
                            : "rgba(196, 220, 255, 0.2)"
                      }
                      strokeWidth={selected ? 1.5 : 1}
                    />

                    <circle
                      cx={rx + 12}
                      cy={node.y}
                      r={3.5}
                      fill={selected || (node.onBugPath && stage >= 2) ? "#64b8ff" : "rgba(196, 220, 255, 0.45)"}
                    />

                    <text
                      x={rx + 22}
                      y={node.y - 3}
                      fill={selected || active ? "#f4f7fc" : "rgba(210, 224, 248, 0.65)"}
                      fontSize="11.5"
                      fontFamily="var(--font-mono)"
                      fontWeight={selected ? "600" : "500"}
                    >
                      {node.label}
                    </text>

                    <text
                      x={rx + 22}
                      y={node.y + 11}
                      fill="rgba(182, 200, 232, 0.62)"
                      fontSize="9.5"
                      fontFamily="var(--font-sans)"
                    >
                      {node.sub}
                    </text>

                    {node.rank && (stage === 1 || stage === 4) && (
                      <g>
                        <rect
                          x={rx + w - 26}
                          y={ry - 7}
                          width={24}
                          height={15}
                          rx={4}
                          fill={node.rank <= 2 ? "#64b8ff" : "#1c2c4a"}
                          stroke={node.rank <= 2 ? "#64b8ff" : "rgba(100, 184, 255, 0.45)"}
                          strokeWidth={0.8}
                        />
                        <text
                          x={rx + w - 14}
                          y={ry + 3.5}
                          textAnchor="middle"
                          fill={node.rank <= 2 ? "#04070f" : "#cfe6ff"}
                          fontSize="9"
                          fontFamily="var(--font-mono)"
                          fontWeight="600"
                        >
                          #{node.rank}
                        </text>
                      </g>
                    )}
                  </g>
                );
              })}
            </svg>
          </div>

          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "0.75rem",
              flexWrap: "wrap",
              paddingTop: "0.55rem",
              borderTop: "1px solid var(--border)",
              fontSize: "0.74rem",
              color: "var(--text-dim)",
            }}
          >
            <span className="font-mono">
              Recorded trace · {trace.indexed_files} files · {trace.graph.nodes.length} nodes · {trace.graph.edges.length} edges
            </span>
            <span className="font-mono">
              Click any node or plane · ← → step
            </span>
          </div>
        </div>

        <aside
          aria-live="polite"
          style={{
            padding: "clamp(1rem, 2.2vw, 1.4rem)",
            display: "flex",
            flexDirection: "column",
            gap: "0.95rem",
            borderLeft: "1px solid var(--border)",
            backgroundColor: "rgba(8, 12, 24, 0.88)",
            minWidth: 0,
          }}
        >
          <AnimatePresence mode="wait">
            <motion.div
              key={activeStage.code}
              initial={reduced ? false : { opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={reduced ? undefined : { opacity: 0, y: -4 }}
              transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
              style={{ display: "grid", gap: "0.45rem" }}
            >
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.5rem" }}>
                <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--signal-text)", letterSpacing: "0.05em" }}>
                  STAGE {activeStage.code} / 05
                </span>
                <span
                  className="font-mono"
                  style={{
                    fontSize: "0.7rem",
                    padding: "0.14rem 0.48rem",
                    borderRadius: "5px",
                    backgroundColor: "rgba(100, 184, 255, 0.1)",
                    border: "1px solid rgba(100, 184, 255, 0.28)",
                    color: "var(--signal-text)",
                  }}
                >
                  {activeStage.stat}
                </span>
              </div>

              <h2 style={{ margin: 0, fontSize: "1.08rem", lineHeight: 1.25, letterSpacing: "-0.02em" }}>
                {activeStage.title}
              </h2>

              <p style={{ margin: 0, fontSize: "0.84rem", color: "var(--text-secondary)", lineHeight: 1.54 }}>
                {activeStage.summary}
              </p>
            </motion.div>
          </AnimatePresence>

          {stage === 1 && (
            <div
              style={{
                padding: "0.7rem 0.8rem",
                borderRadius: "var(--radius-md)",
                backgroundColor: "var(--surface-sunk)",
                border: "1px solid var(--border)",
                display: "grid",
                gap: "0.35rem",
              }}
            >
              <span className="font-mono" style={{ fontSize: "0.68rem", color: "var(--text-dim)", textTransform: "uppercase" }}>
                Incoming symptom
              </span>
              <span style={{ fontSize: "0.8rem", color: "var(--text)" }}>
                “{trace.symptom.query}”
              </span>
            </div>
          )}

          {stage === 4 ? (
            <div style={{ display: "grid", gap: "0.55rem", minWidth: 0 }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.5rem" }}>
                <span className="font-mono" style={{ fontSize: "0.7rem", color: "var(--signal-text)", textTransform: "uppercase" }}>
                  Delivered inline packet
                </span>
                <span className="font-mono" style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>
                  {trace.delivery.wire_bytes.toLocaleString()} B · ~{trace.delivery.est_tokens} tok
                </span>
              </div>
              <pre
                className="og-code-excerpt"
                style={{
                  margin: 0,
                  padding: "0.75rem",
                  maxHeight: "235px",
                  fontSize: "0.7rem",
                  color: "var(--text-secondary)",
                }}
              >
                {deliveryPreview}
              </pre>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.5rem", paddingTop: "0.2rem" }}>
                <span className="font-mono" style={{ fontSize: "0.7rem", color: "var(--text-dim)" }}>
                  Secrets redacted · ≤ 9.8 KiB cap
                </span>
                <a href="/setup" className="og-btn og-btn-primary og-btn-sm">
                  <span>Get started</span>
                  <ArrowRight size={13} aria-hidden="true" />
                </a>
              </div>
            </div>
          ) : (
            <div
              style={{
                display: "grid",
                gap: "0.6rem",
                paddingTop: "0.8rem",
                borderTop: "1px solid var(--border)",
                minWidth: 0,
              }}
            >
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.5rem" }}>
                <span className="font-mono" style={{ fontSize: "0.7rem", color: "var(--text-dim)", textTransform: "uppercase" }}>
                  Inspected node
                </span>
                <span
                  className="font-mono"
                  style={{
                    fontSize: "0.68rem",
                    padding: "0.12rem 0.45rem",
                    borderRadius: "4px",
                    backgroundColor: "var(--surface-sunk)",
                    border: "1px solid var(--border)",
                    color: "var(--signal-text)",
                  }}
                >
                  {activeNodeSpec.plane}
                </span>
              </div>

              <div style={{ display: "grid", gap: "0.14rem", minWidth: 0 }}>
                <span className="font-mono" style={{ fontSize: "0.88rem", fontWeight: 500, color: "var(--text)", overflowWrap: "anywhere" }}>
                  {activeNodeSpec.label}
                </span>
                <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)", overflowWrap: "anywhere" }}>
                  {activeTraceNode?.file ?? activeNodeSpec.sub}
                  {activeTraceNode?.excerpt ? `:${activeTraceNode.excerpt.line_start}-${activeTraceNode.excerpt.line_end}` : ""}
                </span>
              </div>

              {neighborEdges.length > 0 && (
                <div style={{ display: "flex", flexWrap: "wrap", gap: "0.3rem" }}>
                  {neighborEdges.slice(0, 4).map((e) => {
                    const out = e.src === activeNodeSpec.id;
                    const peer = canvasNodeMap.get(out ? e.dst : e.src);
                    if (!peer) return null;
                    return (
                      <button
                        key={e.id}
                        type="button"
                        onClick={() => {
                          setPlaying(false);
                          setSelectedId(peer.id);
                        }}
                        className="font-mono"
                        style={{
                          fontSize: "0.68rem",
                          padding: "0.16rem 0.46rem",
                          borderRadius: "5px",
                          backgroundColor: "var(--surface-sunk)",
                          border: "1px solid var(--border)",
                          color: "var(--text-secondary)",
                          cursor: "pointer",
                        }}
                      >
                        {out ? "→" : "←"} {e.relation.toLowerCase()} {peer.label}
                      </button>
                    );
                  })}
                </div>
              )}

              {activeTraceNode?.excerpt && (
                <pre
                  className="og-code-excerpt"
                  style={{
                    margin: 0,
                    padding: "0.7rem 0.8rem",
                    maxHeight: "178px",
                    fontSize: "0.71rem",
                    color: "var(--text-secondary)",
                  }}
                >
                  {activeTraceNode.excerpt.code}
                </pre>
              )}
            </div>
          )}

          <div
            style={{
              marginTop: "auto",
              paddingTop: "0.75rem",
              borderTop: "1px solid var(--border)",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "0.5rem",
            }}
          >
            <button
              type="button"
              disabled={stage === 0}
              onClick={() => selectStageManual(Math.max(0, stage - 1) as StageId)}
              className="og-tab-quiet"
              style={{ border: "1px solid var(--border)", opacity: stage === 0 ? 0.4 : 1 }}
            >
              ← Prev
            </button>

            <div style={{ display: "flex", gap: "0.35rem" }} aria-hidden="true">
              {STAGES.map((st) => (
                <span
                  key={st.code}
                  style={{
                    width: stage === st.id ? "18px" : "6px",
                    height: "5px",
                    borderRadius: "999px",
                    backgroundColor: stage === st.id ? "#64b8ff" : "rgba(196, 220, 255, 0.2)",
                    transition: "width 220ms cubic-bezier(0.22, 1, 0.36, 1), background-color 220ms ease",
                  }}
                />
              ))}
            </div>

            <button
              type="button"
              disabled={stage === 4}
              onClick={() => selectStageManual(Math.min(4, stage + 1) as StageId)}
              className="og-tab-quiet"
              style={{
                border: "1px solid rgba(100, 184, 255, 0.34)",
                color: stage === 4 ? "var(--text-dim)" : "var(--text)",
                opacity: stage === 4 ? 0.4 : 1,
              }}
            >
              Next →
            </button>
          </div>
        </aside>
      </div>

      <style>{`
        .og-hiw-grid {
          display: grid;
          grid-template-columns: minmax(0, 1.72fr) minmax(290px, 1fr);
        }
        @media (max-width: 960px) {
          .og-hiw-grid {
            grid-template-columns: minmax(0, 1fr);
          }
          .og-hiw-grid aside {
            border-left: none !important;
            border-top: 1px solid var(--border);
          }
        }
      `}</style>
    </div>
  );
}
