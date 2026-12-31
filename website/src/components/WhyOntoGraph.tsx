import { useEffect, useState } from "react";
import { motion, useReducedMotion } from "motion/react";

const PAIRS = [
  {
    id: "search",
    problem: "Repeated searches across unrelated files pull noisy snippets into every turn.",
    solution: "Structural retrieval locates relevant modules through AST symbols, FTS5, and static graph edges.",
    proof: "-71.4% calls",
  },
  {
    id: "reads",
    problem: "Large file reads consume context window space even for targeted edits.",
    solution: "Focused behavioral evidence delivers exact line-numbered functions with folded surrounding blocks.",
    proof: "≤ 9.8 KiB",
  },
  {
    id: "terminal",
    problem: "Long test and build logs flood model input before the real failure appears.",
    solution: "Compressed diagnostics summarize noisy terminal output automatically on supported hosts.",
    proof: "-89.1% logs",
  },
  {
    id: "repeat",
    problem: "Repeated investigation across turns re-reads code already seen earlier.",
    solution: "Verified conversation-scoped context reuse tracks delivered ranges and deduplicates follow-up queries without cross-session poisoning.",
    proof: "0% false dedup",
  },
];

const INVARIANTS = [
  { metric: "0", label: "External LLM calls or API keys" },
  { metric: "≤ 9.8 KiB", label: "Inline Markdown ceiling" },
  { metric: "1,636 B", label: "Compact 3-tool MCP result" },
  { metric: "0", label: "PyTorch imports on read path" },
];

export default function WhyOntoGraph() {
  const reduced = useReducedMotion();
  const [activeRow, setActiveRow] = useState<number | null>(null);

  useEffect(() => {
    if (activeRow === null) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setActiveRow(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [activeRow]);

  return (
    <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "1.25rem" }}>
      <div
        className="og-glass"
        onMouseLeave={() => setActiveRow(null)}
        style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)" }}
      >
        <div
          className="og-why-header"
          style={{
            display: "grid",
            gridTemplateColumns: "minmax(0, 1fr) 36px minmax(0, 1fr)",
            alignItems: "center",
            padding: "1rem clamp(1.15rem, 2.8vw, 2rem)",
            borderBottom: "1px solid var(--border)",
            backgroundColor: "rgba(4, 7, 15, 0.58)",
          }}
        >
          <span className="font-mono" style={{ fontSize: "0.74rem", letterSpacing: "0.06em", textTransform: "uppercase", color: "var(--text-muted)" }}>
            Without OntoGraph
          </span>
          <div aria-hidden="true" />
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.75rem" }}>
            <span className="font-mono" style={{ fontSize: "0.74rem", letterSpacing: "0.06em", textTransform: "uppercase", color: "var(--signal-text)" }}>
              With OntoGraph
            </span>
            <span className="font-mono" style={{ fontSize: "0.68rem", color: "var(--text-dim)" }}>
              Hover or click a row
            </span>
          </div>
        </div>

        <div role="list" style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)" }}>
          {PAIRS.map((pair, idx) => {
            const on = activeRow === idx;
            const dimmed = activeRow !== null && !on;
            return (
              <motion.button
                key={pair.id}
                type="button"
                role="listitem"
                aria-pressed={on}
                onMouseEnter={() => setActiveRow(idx)}
                onFocus={() => setActiveRow(idx)}
                onBlur={() => setActiveRow((cur) => (cur === idx ? null : cur))}
                onClick={() => setActiveRow((cur) => (cur === idx ? null : idx))}
                initial={reduced ? false : { opacity: 0, y: 14 }}
                whileInView={{ opacity: 1, y: 0 }}
                viewport={{ once: true, amount: 0.25 }}
                transition={{
                  duration: reduced ? 0 : 0.46,
                  delay: reduced ? 0 : idx * 0.065,
                  ease: [0.22, 1, 0.36, 1],
                }}
                className="og-why-row"
                style={{
                  position: "relative",
                  display: "grid",
                  gridTemplateColumns: "minmax(0, 1fr) 36px minmax(0, 1fr)",
                  alignItems: "center",
                  gap: "0.5rem",
                  width: "100%",
                  textAlign: "left",
                  padding: "1.05rem clamp(1.15rem, 2.8vw, 2rem)",
                  backgroundColor: on ? "rgba(100, 184, 255, 0.065)" : "transparent",
                  border: "none",
                  borderTop: idx > 0 ? "1px solid var(--border)" : "none",
                  cursor: "pointer",
                  opacity: dimmed ? 0.54 : 1,
                  transition:
                    "background-color var(--dur-feedback) var(--ease-standard), opacity var(--dur-standard) var(--ease-standard)",
                }}
              >
                {on && (
                  <motion.span
                    layoutId="og-why-rail"
                    aria-hidden="true"
                    transition={reduced ? { duration: 0 } : { type: "spring", stiffness: 460, damping: 36 }}
                    style={{
                      position: "absolute",
                      left: 0,
                      top: "8px",
                      bottom: "8px",
                      width: "2.5px",
                      borderRadius: "0 2px 2px 0",
                      backgroundColor: "#64b8ff",
                    }}
                  />
                )}

                <div style={{ display: "grid", gap: "0.2rem", minWidth: 0 }}>
                  <span className="og-why-mob-lbl font-mono">Without OntoGraph</span>
                  <span
                    style={{
                      fontSize: "0.92rem",
                      lineHeight: 1.52,
                      color: on ? "var(--text-secondary)" : "var(--text-muted)",
                      transition: "color var(--dur-feedback) var(--ease-standard)",
                    }}
                  >
                    {pair.problem}
                  </span>
                </div>

                <div
                  aria-hidden="true"
                  className="og-why-connector"
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    color: on ? "var(--signal)" : "var(--text-dim)",
                    transform: on ? "translateX(3px)" : "translateX(0)",
                    transition:
                      "color var(--dur-feedback) var(--ease-standard), transform var(--dur-feedback) var(--ease-standard)",
                  }}
                >
                  <span className="font-mono" style={{ fontSize: "0.88rem" }}>→</span>
                </div>

                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: "0.75rem",
                    minWidth: 0,
                  }}
                >
                  <div style={{ display: "grid", gap: "0.2rem", minWidth: 0 }}>
                    <span className="og-why-mob-lbl font-mono" style={{ color: "var(--signal-text)" }}>
                      With OntoGraph
                    </span>
                    <span
                      style={{
                        fontSize: "0.92rem",
                        lineHeight: 1.52,
                        fontWeight: on ? 500 : 400,
                        color: on ? "var(--text)" : "var(--text-secondary)",
                        transition: "color var(--dur-feedback) var(--ease-standard)",
                      }}
                    >
                      {pair.solution}
                    </span>
                  </div>

                  <span
                    className="font-mono og-why-proof"
                    style={{
                      flexShrink: 0,
                      fontSize: "0.7rem",
                      padding: "0.16rem 0.48rem",
                      borderRadius: "4px",
                      border: `1px solid ${on ? "rgba(100, 184, 255, 0.42)" : "var(--border)"}`,
                      backgroundColor: on ? "rgba(100, 184, 255, 0.14)" : "var(--surface-sunk)",
                      color: on ? "var(--signal-text)" : "var(--text-dim)",
                      transition: "border-color 140ms ease, background-color 140ms ease, color 140ms ease",
                    }}
                  >
                    {pair.proof}
                  </span>
                </div>
              </motion.button>
            );
          })}
        </div>
      </div>

      <div
        className="og-glass og-inv-strip"
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(4, minmax(0, 1fr))",
        }}
      >
        {INVARIANTS.map((item, idx) => (
          <motion.div
            key={item.label}
            className="og-inv-cell"
            initial={reduced ? false : { opacity: 0, y: 10 }}
            whileInView={{ opacity: 1, y: 0 }}
            viewport={{ once: true, amount: 0.3 }}
            transition={{
              duration: reduced ? 0 : 0.4,
              delay: reduced ? 0 : idx * 0.05,
              ease: [0.22, 1, 0.36, 1],
            }}
            style={{
              padding: "1.05rem 1.25rem",
              borderLeft: idx > 0 ? "1px solid var(--border)" : "none",
              display: "grid",
              gap: "0.22rem",
              minWidth: 0,
            }}
          >
            <span
              className="font-mono"
              style={{
                fontSize: "clamp(1.15rem, 1.8vw, 1.42rem)",
                fontWeight: 500,
                color: "var(--text)",
                letterSpacing: "-0.025em",
              }}
            >
              {item.metric}
            </span>
            <span style={{ fontSize: "0.79rem", color: "var(--text-muted)", lineHeight: 1.4 }}>
              {item.label}
            </span>
          </motion.div>
        ))}
      </div>

      <div style={{ display: "flex", justifyContent: "flex-start", paddingTop: "0.15rem" }}>
        <a href="/how-it-works" className="og-inline-link">
          <span>See how it works</span>
          <span className="og-arrow" aria-hidden="true">↗</span>
        </a>
      </div>

      <style>{`
        .og-why-mob-lbl {
          display: none;
          font-size: 0.68rem;
          letter-spacing: 0.05em;
          text-transform: uppercase;
          color: var(--text-dim);
        }
        @media (max-width: 720px) {
          .og-why-header {
            display: none !important;
          }
          .og-why-row {
            grid-template-columns: minmax(0, 1fr) !important;
            gap: 0.65rem !important;
          }
          .og-why-connector {
            display: none !important;
          }
          .og-why-mob-lbl {
            display: block;
          }
          .og-why-proof {
            display: none;
          }
          .og-inv-strip {
            grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
          }
          .og-inv-cell:nth-child(3) {
            border-left: none !important;
          }
          .og-inv-cell:nth-child(3),
          .og-inv-cell:nth-child(4) {
            border-top: 1px solid var(--border);
          }
        }
      `}</style>
    </div>
  );
}
