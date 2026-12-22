import { useEffect, useRef, useState } from "react";
import { Pause, Play, RotateCcw } from "lucide-react";

interface GraphNode {
  id: string;
  label: string;
  kind: "ui" | "route" | "controller" | "service" | "data" | "test" | "symbol";
  x: number;
  y: number;
  z: number;
  focal?: boolean;
  summary: string;
}

interface GraphEdge {
  from: string;
  to: string;
  rel: string;
  accent?: boolean;
}

const NODES: GraphNode[] = [
  { id: "ui", label: "CheckoutButton.tsx", kind: "ui", x: -1.55, y: -0.65, z: 0.45, summary: "React component triggering checkout submission" },
  { id: "api", label: "api/payment.ts", kind: "route", x: -0.85, y: -0.15, z: 0.85, summary: "HTTP client posting to /api/payments" },
  { id: "route", label: "POST /api/payments", kind: "route", x: -0.1, y: 0.25, z: 0.5, focal: true, summary: "Express route boundary linking client to backend" },
  { id: "ctrl", label: "paymentController.ts", kind: "controller", x: 0.65, y: -0.25, z: 0.15, summary: "Validates request auth and delegates charging" },
  { id: "auth", label: "authenticateUser()", kind: "symbol", x: 0.2, y: -0.95, z: -0.35, summary: "Shared auth symbol inspected during impact analysis" },
  { id: "svc", label: "paymentService.ts", kind: "service", x: 1.25, y: 0.2, z: -0.45, focal: true, summary: "Core domain logic orchestrating order state" },
  { id: "model", label: "models/Order.ts", kind: "data", x: 0.9, y: 0.95, z: -0.85, summary: "Persistent Order entity accessed by chargeOrder" },
  { id: "test", label: "tests/payment.test.ts", kind: "test", x: -0.45, y: 0.95, z: -0.4, summary: "Unit test covering auth and order charging" },
  { id: "cfg", label: "authMiddleware.ts", kind: "service", x: -1.1, y: -0.95, z: -0.55, summary: "Session guard wired ahead of protected routes" },
  { id: "err", label: "HttpError", kind: "symbol", x: 1.65, y: -0.75, z: 0.35, summary: "Typed error surfaced in stack traces" },
  { id: "idx", label: "index.ts", kind: "controller", x: -1.45, y: 0.55, z: -0.1, summary: "Application entry point registering routes" },
];

const EDGES: GraphEdge[] = [
  { from: "ui", to: "api", rel: "UI_LINK", accent: true },
  { from: "api", to: "route", rel: "HTTP_LINK", accent: true },
  { from: "route", to: "ctrl", rel: "CALLS", accent: true },
  { from: "ctrl", to: "auth", rel: "CALLS" },
  { from: "ctrl", to: "svc", rel: "IMPORTS", accent: true },
  { from: "svc", to: "model", rel: "ACCESSES_DATA", accent: true },
  { from: "svc", to: "err", rel: "CALLS" },
  { from: "test", to: "svc", rel: "TESTS" },
  { from: "test", to: "auth", rel: "TESTS" },
  { from: "idx", to: "route", rel: "CONTAINS" },
  { from: "cfg", to: "auth", rel: "IMPORTS" },
  { from: "cfg", to: "ctrl", rel: "IMPORTS" },
  { from: "idx", to: "ui", rel: "IMPORTS" },
];

const DEFAULT_ROT = { yaw: -0.35, pitch: 0.24 };

export default function HeroGraph() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const rotRef = useRef({ ...DEFAULT_ROT });
  const velRef = useRef({ yaw: 0.0022, pitch: 0 });
  const dragRef = useRef<{ active: boolean; x: number; y: number }>({ active: false, x: 0, y: 0 });
  const hoverRef = useRef<string | null>(null);
  const projRef = useRef<Array<{ id: string; sx: number; sy: number; depth: number; r: number }>>([]);
  const visibleRef = useRef(true);

  const [paused, setPaused] = useState(false);
  const [reduced, setReduced] = useState(false);
  const [selectedId, setSelectedId] = useState<string>("svc");

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const syncReduced = () => {
      setReduced(mq.matches);
      if (mq.matches) setPaused(true);
    };
    syncReduced();
    mq.addEventListener("change", syncReduced);
    return () => mq.removeEventListener("change", syncReduced);
  }, []);

  useEffect(() => {
    const wrap = wrapRef.current;
    const canvas = canvasRef.current;
    if (!wrap || !canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let raf = 0;
    let width = 480;
    let height = 420;

    const resize = () => {
      const rect = wrap.getBoundingClientRect();
      width = Math.max(260, Math.floor(rect.width));
      height = Math.max(260, Math.floor(rect.height));
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      draw();
    };

    const draw = () => {
      const styles = getComputedStyle(document.documentElement);
      const ink = styles.getPropertyValue("--graph-ink").trim() || "#FAF9F5";
      const muted = styles.getPropertyValue("--graph-muted").trim() || "#B8B7B0";
      const border = styles.getPropertyValue("--graph-border").trim() || "#2C2C29";
      const surface = styles.getPropertyValue("--graph-bg").trim() || "#080808";
      const accent = styles.getPropertyValue("--accent-clay").trim() || "#D97757";
      const mono = styles.getPropertyValue("--font-mono").trim() || "monospace";

      ctx.clearRect(0, 0, width, height);

      // Subtle architectural graticule ring
      const cx = width * 0.5;
      const cy = height * 0.48;
      const narrow = width < 480;
      const scale = Math.min(width, height) * (narrow ? 0.195 : 0.24);
      ctx.save();
      ctx.strokeStyle = border;
      ctx.lineWidth = 1;
      ctx.setLineDash([2, 6]);
      ctx.beginPath();
      ctx.arc(cx, cy, scale * 1.55, 0, Math.PI * 2);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.restore();

      const { yaw, pitch } = rotRef.current;
      const cyaw = Math.cos(yaw);
      const syaw = Math.sin(yaw);
      const cp = Math.cos(pitch);
      const sp = Math.sin(pitch);

      const projected = NODES.map((n) => {
        const x1 = n.x * cyaw - n.z * syaw;
        const z1 = n.x * syaw + n.z * cyaw;
        const y2 = n.y * cp - z1 * sp;
        const z2 = n.y * sp + z1 * cp;
        const persp = 4.6 / (4.6 + z2);
        return {
          ...n,
          sx: cx + x1 * scale * persp,
          sy: cy + y2 * scale * persp,
          depth: z2,
          persp,
          r: (n.focal ? 6.5 : 4.5) * persp + 1.2,
        };
      });
      projRef.current = projected.map((p) => ({
        id: p.id,
        sx: p.sx,
        sy: p.sy,
        depth: p.depth,
        r: p.r + 10,
      }));
      const byId = new Map(projected.map((p) => [p.id, p]));
      const active = hoverRef.current ?? selectedId;

      // Draw edges
      for (const edge of EDGES) {
        const a = byId.get(edge.from);
        const b = byId.get(edge.to);
        if (!a || !b) continue;
        const connected = active === edge.from || active === edge.to;
        ctx.beginPath();
        ctx.moveTo(a.sx, a.sy);
        ctx.lineTo(b.sx, b.sy);
        if (connected) {
          ctx.strokeStyle = accent;
          ctx.lineWidth = 1.65;
          ctx.globalAlpha = 0.95;
        } else if (edge.accent) {
          ctx.strokeStyle = accent;
          ctx.lineWidth = 1.05;
          ctx.globalAlpha = 0.35;
        } else {
          ctx.strokeStyle = muted;
          ctx.lineWidth = 0.85;
          ctx.globalAlpha = 0.28;
        }
        ctx.stroke();

        // Directed midpoint tick on connected edges
        if (connected) {
          const mx = a.sx + (b.sx - a.sx) * 0.62;
          const my = a.sy + (b.sy - a.sy) * 0.62;
          const ang = Math.atan2(b.sy - a.sy, b.sx - a.sx);
          ctx.beginPath();
          ctx.moveTo(mx, my);
          ctx.lineTo(mx - 6 * Math.cos(ang - 0.45), my - 6 * Math.sin(ang - 0.45));
          ctx.moveTo(mx, my);
          ctx.lineTo(mx - 6 * Math.cos(ang + 0.45), my - 6 * Math.sin(ang + 0.45));
          ctx.stroke();
        }
      }
      ctx.globalAlpha = 1;

      // Draw nodes back-to-front
      const sorted = [...projected].sort((a, b) => b.depth - a.depth);
      for (const n of sorted) {
        const isActive = n.id === active;
        const isNeighbor = EDGES.some(
          (e) => (e.from === active && e.to === n.id) || (e.to === active && e.from === n.id)
        );
        ctx.beginPath();
        ctx.arc(n.sx, n.sy, n.r, 0, Math.PI * 2);
        if (isActive) {
          ctx.fillStyle = accent;
          ctx.fill();
          ctx.beginPath();
          ctx.arc(n.sx, n.sy, n.r + 5, 0, Math.PI * 2);
          ctx.strokeStyle = accent;
          ctx.lineWidth = 1;
          ctx.globalAlpha = 0.45;
          ctx.stroke();
          ctx.globalAlpha = 1;
        } else if (n.focal || isNeighbor) {
          ctx.fillStyle = surface;
          ctx.fill();
          ctx.strokeStyle = n.focal ? accent : ink;
          ctx.lineWidth = 1.5;
          ctx.stroke();
        } else {
          ctx.fillStyle = ink;
          ctx.globalAlpha = Math.max(0.32, Math.min(0.85, 0.68 - n.depth * 0.22));
          ctx.fill();
          ctx.globalAlpha = 1;
        }

        if (isActive || isNeighbor || n.focal) {
          const shortLabel = narrow ? (n.label.split("/").pop() ?? n.label) : n.label;
          ctx.font = `${isActive ? "500" : "400"} ${narrow ? 10 : 11}px ${mono}`;
          ctx.textBaseline = "middle";
          const tw = ctx.measureText(shortLabel).width;
          const goRight = n.sx <= cx;
          let lx = goRight ? n.sx + n.r + 7 : n.sx - n.r - 7;
          let align: CanvasTextAlign = goRight ? "left" : "right";
          if (align === "left" && lx + tw > width - 8) {
            align = "right";
            lx = Math.max(tw + 8, n.sx - n.r - 7);
          } else if (align === "right" && lx - tw < 8) {
            align = "left";
            lx = Math.min(width - tw - 8, n.sx + n.r + 7);
          }
          ctx.textAlign = align;
          ctx.lineJoin = "round";
          ctx.lineWidth = 4;
          ctx.strokeStyle = surface;
          ctx.strokeText(shortLabel, lx, n.sy);
          ctx.fillStyle = isActive ? ink : muted;
          ctx.fillText(shortLabel, lx, n.sy);
        }
      }
    };

    const tick = () => {
      if (visibleRef.current && !paused && !reduced && !dragRef.current.active) {
        rotRef.current.yaw += velRef.current.yaw;
      }
      draw();
      raf = window.requestAnimationFrame(tick);
    };

    const ro = new ResizeObserver(resize);
    ro.observe(wrap);
    const io = new IntersectionObserver(
      (entries) => {
        visibleRef.current = entries.some((e) => e.isIntersecting);
      },
      { threshold: 0.05 }
    );
    io.observe(wrap);

    const themeObs = new MutationObserver(draw);
    themeObs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

    resize();
    raf = window.requestAnimationFrame(tick);

    return () => {
      window.cancelAnimationFrame(raf);
      ro.disconnect();
      io.disconnect();
      themeObs.disconnect();
    };
  }, [paused, reduced, selectedId]);

  function findNodeAt(clientX: number, clientY: number): string | null {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const x = clientX - rect.left;
    const y = clientY - rect.top;
    let best: { id: string; dist: number } | null = null;
    for (const p of projRef.current) {
      const dist = Math.hypot(x - p.sx, y - p.sy);
      if (dist <= p.r && (!best || dist < best.dist)) {
        best = { id: p.id, dist };
      }
    }
    return best ? best.id : null;
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLDivElement>) {
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      rotRef.current.yaw -= 0.16;
      setPaused(true);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      rotRef.current.yaw += 0.16;
      setPaused(true);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      rotRef.current.pitch = Math.max(-0.9, rotRef.current.pitch - 0.12);
      setPaused(true);
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      rotRef.current.pitch = Math.min(0.9, rotRef.current.pitch + 0.12);
      setPaused(true);
    } else if (e.key.toLowerCase() === "r") {
      rotRef.current = { ...DEFAULT_ROT };
    }
  }

  const selected = NODES.find((n) => n.id === selectedId) ?? NODES[5];
  const connectedEdges = EDGES.filter((e) => e.from === selected.id || e.to === selected.id);

  return (
    <div
      className="og-panel"
      style={{
        display: "flex",
        flexDirection: "column",
        overflow: "hidden",
        minWidth: 0,
      }}
    >
      <div
        ref={wrapRef}
        tabIndex={0}
        role="img"
        aria-label="Interactive dependency graph. Drag or use arrow keys to rotate. Select a node below to inspect its relationships."
        onKeyDown={handleKeyDown}
        onPointerDown={(e) => {
          dragRef.current = { active: true, x: e.clientX, y: e.clientY };
          (e.currentTarget as HTMLDivElement).setPointerCapture(e.pointerId);
        }}
        onPointerMove={(e) => {
          if (dragRef.current.active) {
            const dx = e.clientX - dragRef.current.x;
            const dy = e.clientY - dragRef.current.y;
            dragRef.current.x = e.clientX;
            dragRef.current.y = e.clientY;
            rotRef.current.yaw += dx * 0.009;
            rotRef.current.pitch = Math.max(-0.9, Math.min(0.9, rotRef.current.pitch + dy * 0.007));
          } else {
            hoverRef.current = findNodeAt(e.clientX, e.clientY);
          }
        }}
        onPointerUp={(e) => {
          const wasDrag = dragRef.current.active;
          dragRef.current.active = false;
          if (wasDrag) {
            const hit = findNodeAt(e.clientX, e.clientY);
            if (hit) setSelectedId(hit);
          }
        }}
        onPointerLeave={() => {
          hoverRef.current = null;
          dragRef.current.active = false;
        }}
        style={{
          position: "relative",
          width: "100%",
          height: "clamp(290px, 34vw, 390px)",
          cursor: dragRef.current.active ? "grabbing" : "grab",
          background: "var(--graph-bg)",
          touchAction: "none",
        }}
      >
        <canvas ref={canvasRef} style={{ display: "block", width: "100%", height: "100%" }}>
          <svg viewBox="0 0 360 280" width="360" height="280">
            <line x1="70" y1="80" x2="180" y2="140" stroke="#B94F32" strokeWidth="1.5" />
            <line x1="180" y1="140" x2="290" y2="120" stroke="#B94F32" strokeWidth="1.5" />
            <circle cx="70" cy="80" r="5" fill="#24231F" />
            <circle cx="180" cy="140" r="6" fill="#B94F32" />
            <circle cx="290" cy="120" r="5" fill="#24231F" />
          </svg>
        </canvas>

        <div
          style={{
            position: "absolute",
            top: "12px",
            right: "12px",
            display: "flex",
            gap: "6px",
          }}
        >
          <button
            type="button"
            onClick={() => setPaused((p) => !p)}
            aria-label={paused ? "Resume graph rotation" : "Pause graph rotation"}
            style={{
              width: "34px",
              height: "34px",
              borderRadius: "var(--radius-md)",
              border: "1px solid var(--graph-border)",
              background: "rgba(31, 31, 29, 0.85)",
              color: "var(--graph-ink)",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              cursor: "pointer",
            }}
          >
            {paused ? <Play size={14} aria-hidden="true" /> : <Pause size={14} aria-hidden="true" />}
          </button>
          <button
            type="button"
            onClick={() => {
              rotRef.current = { ...DEFAULT_ROT };
              setSelectedId("svc");
            }}
            aria-label="Reset graph view"
            style={{
              width: "34px",
              height: "34px",
              borderRadius: "var(--radius-md)",
              border: "1px solid var(--graph-border)",
              background: "rgba(31, 31, 29, 0.85)",
              color: "var(--graph-ink)",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              cursor: "pointer",
            }}
          >
            <RotateCcw size={14} aria-hidden="true" />
          </button>
        </div>
      </div>

      <div
        style={{
          borderTop: "1px solid var(--border)",
          background: "var(--surface-sunk)",
          padding: "0.85rem 1rem",
          display: "flex",
          flexDirection: "column",
          gap: "0.45rem",
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.75rem", flexWrap: "wrap" }}>
          <span className="font-mono" style={{ fontSize: "0.82rem", fontWeight: 500, color: "var(--text)" }}>
            {selected.label}
          </span>
          <span style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
            {connectedEdges.length} direct {connectedEdges.length === 1 ? "edge" : "edges"} · illustrative checkout graph
          </span>
        </div>
        <p style={{ margin: 0, fontSize: "0.82rem", color: "var(--text-muted)" }}>{selected.summary}</p>
        <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap", paddingTop: "0.15rem" }}>
          {NODES.filter((n) => ["ui", "route", "svc", "model", "test"].includes(n.id)).map((n) => (
            <button
              key={n.id}
              type="button"
              onClick={() => setSelectedId(n.id)}
              aria-pressed={selectedId === n.id}
              className="font-mono"
              style={{
                fontSize: "0.72rem",
                padding: "0.2rem 0.5rem",
                minHeight: "28px",
                borderRadius: "var(--radius-sm)",
                border: `1px solid ${selectedId === n.id ? "var(--accent)" : "var(--border)"}`,
                background: selectedId === n.id ? "var(--accent-soft)" : "var(--surface)",
                color: selectedId === n.id ? "var(--accent-text)" : "var(--text-muted)",
                cursor: "pointer",
              }}
            >
              {n.label.split("/").pop()}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
