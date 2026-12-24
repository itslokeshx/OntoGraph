import { ScrollReveal } from "./ScrollMotion";

const PROBLEM_POINTS = [
  "Blind grep and ripgrep loops pull unrelated files into every agent turn.",
  "Agents re-read the same 400-line modules repeatedly across multi-hop fixes.",
  "Outputs exceeding 10 KiB spill to temp files, forcing extra read turns.",
  "Cross-file HTTP routes, callbacks, and data writes stay invisible to text search.",
];

const SOLUTION_POINTS = [
  "Indexes the repo offline into SQLite/FTS5 plus an immutable OGCSR dependency graph.",
  "Ranks candidates locally with Pure-NumPy compact_gnn — zero PyTorch, zero cloud APIs.",
  "Bundles primary methods, 1-hop callers/callees, and folded branches in one response.",
  "Compiles token-native Markdown strictly under 9.8 KiB inline with anti-churn memory.",
];

const INVARIANTS = [
  { metric: "0", label: "External LLM calls or API keys" },
  { metric: "10.5 ms", label: "Pure-NumPy GNN cold init on CPU" },
  { metric: "63.4 MiB", label: "Steady model RSS (no PyTorch)" },
  { metric: "2.1 KB", label: "Compact 3-tool MCP schema (-58.1%)" },
];

export default function WhyOntoGraph() {
  return (
    <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "1.5rem" }}>
      <ScrollReveal>
        <div
          className="og-glass og-why-grid"
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))",
          }}
        >
          <div
            style={{
              padding: "clamp(1.5rem, 3.5vw, 2.5rem)",
              borderRight: "1px solid var(--border)",
              display: "grid",
              gap: "1.1rem",
              alignContent: "start",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.75rem" }}>
              <h3 style={{ margin: 0, fontSize: "1.12rem", fontWeight: 500, color: "var(--text-secondary)" }}>
                Without structural context
              </h3>
              <span className="og-chip font-mono">Raw search</span>
            </div>
            <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: "0.75rem" }}>
              {PROBLEM_POINTS.map((pt) => (
                <li
                  key={pt}
                  style={{
                    display: "flex",
                    alignItems: "baseline",
                    gap: "0.65rem",
                    fontSize: "0.92rem",
                    color: "var(--text-muted)",
                    lineHeight: 1.55,
                  }}
                >
                  <span style={{ color: "var(--text-dim)", flexShrink: 0 }}>—</span>
                  <span>{pt}</span>
                </li>
              ))}
            </ul>
          </div>

          <div
            style={{
              padding: "clamp(1.5rem, 3.5vw, 2.5rem)",
              background: "rgba(6, 7, 11, 0.65)",
              display: "grid",
              gap: "1.1rem",
              alignContent: "start",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.75rem" }}>
              <h3 style={{ margin: 0, fontSize: "1.12rem", fontWeight: 500, color: "var(--text)" }}>
                With OntoGraph MCP
              </h3>
              <span className="og-chip og-chip-signal font-mono">Local compiler</span>
            </div>
            <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: "0.75rem" }}>
              {SOLUTION_POINTS.map((pt) => (
                <li
                  key={pt}
                  style={{
                    display: "flex",
                    alignItems: "baseline",
                    gap: "0.65rem",
                    fontSize: "0.92rem",
                    color: "var(--text-secondary)",
                    lineHeight: 1.55,
                  }}
                >
                  <span style={{ color: "var(--signal)", flexShrink: 0 }}>→</span>
                  <span>{pt}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </ScrollReveal>

      <ScrollReveal delay={0.08}>
        <div
          className="og-glass"
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))",
          }}
        >
          {INVARIANTS.map((item, idx) => (
            <div
              key={item.label}
              style={{
                padding: "1.15rem 1.35rem",
                borderLeft: idx > 0 ? "1px solid var(--border)" : "none",
                display: "grid",
                gap: "0.28rem",
                minWidth: 0,
              }}
            >
              <span
                className="font-mono"
                style={{
                  fontSize: "clamp(1.25rem, 2vw, 1.55rem)",
                  fontWeight: 500,
                  color: "var(--text)",
                  letterSpacing: "-0.025em",
                }}
              >
                {item.metric}
              </span>
              <span style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>{item.label}</span>
            </div>
          ))}
        </div>
      </ScrollReveal>

      <style>{`
        @media (max-width: 640px) {
          .og-why-grid > div:first-child {
            border-right: none !important;
            border-bottom: 1px solid var(--border);
          }
        }
      `}</style>
    </div>
  );
}
