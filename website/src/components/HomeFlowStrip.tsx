import { useEffect, useRef, useState } from "react";
import { motion, useInView, useReducedMotion } from "motion/react";

const FLOW_STEPS = [
  {
    code: "01",
    label: "Repository",
    sub: "AST & dependency graph",
    detail: "Tree-sitter extracts symbols, routes, and data edges into an mmap OGCSR v1 graph + SQLite FTS5 store on CPU.",
    metric: "18 typed edge kinds",
  },
  {
    code: "02",
    label: "Question",
    sub: "Adaptive routing",
    detail: "Classifies exact lookups, vague bugs, or stack traces and selects the cheapest sufficient retrieval path automatically.",
    metric: "0.15 ms router p95",
  },
  {
    code: "03",
    label: "Connections",
    sub: "Cross-file paths",
    detail: "Personalized PageRank and optional Pure-NumPy Rel-GATv2 trace callers, HTTP routes, and data models across files.",
    metric: "10.5 ms CPU GNN",
  },
  {
    code: "04",
    label: "Evidence",
    sub: "Behavioral excerpts",
    detail: "Selects edit-ready line-numbered functions, folds boilerplate, redacts secrets, and skips already-delivered ranges.",
    metric: "≤ 9.8 KiB inline",
  },
  {
    code: "05",
    label: "Agent",
    sub: "Compact inline delivery",
    detail: "Streams grounded evidence over a 3-tool compact MCP schema alongside automatic terminal log compression.",
    metric: "1,605 B tool catalog",
  },
];

const STEP_DURATION_MS = 2800;

export default function HomeFlowStrip() {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const inView = useInView(wrapRef, { amount: 0.2 });
  const reduced = useReducedMotion();

  const [active, setActive] = useState(0);
  const [stepProgress, setStepProgress] = useState(0);
  const [paused, setPaused] = useState(false);

  useEffect(() => {
    if (!inView || paused || reduced) return;
    let start = performance.now();
    let raf = 0;

    const tick = (now: number) => {
      const elapsed = now - start;
      if (elapsed >= STEP_DURATION_MS) {
        start = now;
        setStepProgress(0);
        setActive((cur) => (cur + 1) % FLOW_STEPS.length);
      } else {
        setStepProgress(elapsed / STEP_DURATION_MS);
      }
      raf = window.requestAnimationFrame(tick);
    };

    raf = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(raf);
  }, [inView, paused, reduced, active]);

  const current = FLOW_STEPS[active];
  const completionPct = reduced || paused
    ? Math.round(((active + 1) / FLOW_STEPS.length) * 100)
    : Math.min(100, Math.round(((active + stepProgress) / FLOW_STEPS.length) * 100));

  return (
    <div
      ref={wrapRef}
      className="og-glass"
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      style={{
        padding: "clamp(1.4rem, 3.2vw, 2.3rem)",
        display: "grid",
        gridTemplateColumns: "minmax(0, 1fr)",
        gap: "1.35rem",
      }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-end",
          gap: "1.1rem",
          flexWrap: "wrap",
        }}
      >
        <div style={{ display: "grid", gap: "0.4rem", maxWidth: "56ch", minWidth: 0 }}>
          <h2 style={{ fontSize: "var(--text-h2)", lineHeight: 1.08, margin: 0 }}>
            From repository graph to compact evidence.
          </h2>
          <p style={{ margin: 0, fontSize: "0.95rem", color: "var(--text-secondary)", lineHeight: 1.56 }}>
            Hover or click any stage to pause and inspect, or open the unified four-plane walkthrough.
          </p>
        </div>

        <a href="/how-it-works" className="og-btn og-btn-secondary og-btn-sm">
          <span>Explore how it works</span>
          <span className="og-arrow" aria-hidden="true">→</span>
        </a>
      </div>

      <div style={{ display: "grid", gap: "0.85rem", paddingTop: "0.9rem", borderTop: "1px solid var(--border)" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "0.7rem" }}>
          <div
            aria-hidden="true"
            style={{
              flex: 1,
              position: "relative",
              height: "3px",
              borderRadius: "999px",
              backgroundColor: "rgba(196, 220, 255, 0.12)",
              overflow: "hidden",
            }}
          >
            <div
              style={{
                width: `${completionPct}%`,
                height: "100%",
                backgroundColor: "#64b8ff",
                transition: paused || reduced ? "width 240ms cubic-bezier(0.22, 1, 0.36, 1)" : "none",
              }}
            />
          </div>
          <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--signal-text)", minWidth: "36px", textAlign: "right" }}>
            {completionPct}%
          </span>
        </div>

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
            gap: "0.6rem",
          }}
        >
          {FLOW_STEPS.map((st, idx) => {
            const on = active === idx;
            const passed = idx <= active;
            return (
              <motion.button
                key={st.code}
                type="button"
                aria-pressed={on}
                onMouseEnter={() => {
                  setPaused(true);
                  setStepProgress(1);
                  setActive(idx);
                }}
                onFocus={() => {
                  setPaused(true);
                  setStepProgress(1);
                  setActive(idx);
                }}
                onBlur={() => setPaused(false)}
                onClick={() => {
                  setPaused(true);
                  setStepProgress(1);
                  setActive(idx);
                }}
                initial={reduced ? false : { opacity: 0, y: 12 }}
                whileInView={{ opacity: 1, y: 0 }}
                viewport={{ once: true, amount: 0.25 }}
                transition={{
                  duration: reduced ? 0 : 0.42,
                  delay: reduced ? 0 : idx * 0.055,
                  ease: [0.22, 1, 0.36, 1],
                }}
                style={{
                  position: "relative",
                  textAlign: "left",
                  padding: "0.88rem 0.95rem",
                  borderRadius: "var(--radius-md)",
                  backgroundColor: on ? "rgba(100, 184, 255, 0.08)" : "var(--surface-sunk)",
                  border: `1px solid ${on ? "rgba(100, 184, 255, 0.44)" : "var(--border)"}`,
                  display: "grid",
                  gap: "0.2rem",
                  minWidth: 0,
                  cursor: "pointer",
                  transition: "background-color 140ms ease, border-color 140ms ease",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.4rem" }}>
                  <span
                    className="font-mono"
                    style={{
                      fontSize: "0.7rem",
                      color: passed ? "var(--signal-text)" : "var(--text-dim)",
                    }}
                  >
                    {st.code}
                  </span>
                  <span
                    aria-hidden="true"
                    style={{
                      width: "6px",
                      height: "6px",
                      borderRadius: "999px",
                      backgroundColor: on ? "#64b8ff" : passed ? "rgba(100, 184, 255, 0.42)" : "rgba(196, 220, 255, 0.16)",
                      transition: "background-color 160ms ease",
                    }}
                  />
                </div>
                <span style={{ fontSize: "0.9rem", fontWeight: 500, color: on ? "var(--text)" : "var(--text-secondary)" }}>
                  {st.label}
                </span>
                <span style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>
                  {st.sub}
                </span>
              </motion.button>
            );
          })}
        </div>

        <div
          role="status"
          aria-live="polite"
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.75rem",
            flexWrap: "wrap",
            padding: "0.62rem 0.85rem",
            borderRadius: "var(--radius-md)",
            backgroundColor: "var(--surface-sunk)",
            border: "1px solid var(--border)",
          }}
        >
          <span style={{ fontSize: "0.82rem", color: "var(--text-secondary)" }}>
            <strong className="font-mono" style={{ color: "var(--signal-text)", fontWeight: 500, marginRight: "0.45rem" }}>
              {current.code} · {current.label}
            </strong>
            {current.detail}
          </span>
          <span
            className="font-mono"
            style={{
              fontSize: "0.71rem",
              padding: "0.14rem 0.5rem",
              borderRadius: "4px",
              backgroundColor: "rgba(100, 184, 255, 0.1)",
              border: "1px solid rgba(100, 184, 255, 0.28)",
              color: "var(--signal-text)",
              whiteSpace: "nowrap",
            }}
          >
            {current.metric}
          </span>
        </div>
      </div>
    </div>
  );
}
