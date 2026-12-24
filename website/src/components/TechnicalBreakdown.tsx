import { useEffect, useState } from "react";
import { Pause, Play } from "lucide-react";
import metrics from "../data/metrics.json";

type TabId = "demo" | "ontology" | "features" | "compiler";

const TABS: Array<{ id: TabId; label: string }> = [
  { id: "demo", label: "Interactive Demo" },
  { id: "ontology", label: "Ontology 6 / 9 / 18" },
  { id: "features", label: "features-v1 & GNN" },
  { id: "compiler", label: "Compiler & MCP" },
];

const DEMO_STEPS = [
  {
    step: "01",
    title: "Sync & Parse",
    subtitle: "Merkle · parallel AST · inotify",
    metric: "61.6 ms",
    metricLabel: "50K 1-file update",
    summary: "Detects changed files via directory-Merkle hashes or git status, parses ASTs in parallel, and never modifies source or executes code.",
    terminal: [
      "$ ontograph sync --workspace .",
      "dirty_paths: 1 modified (49,999 skipped via Merkle)",
      "parse: parallel Tree-sitter (4 workers) -> 1 file",
      "cas: packed SHA-256 blob stored (read-only)",
      "status: READY in 61.6 ms  |  torch_imported = false",
    ],
    accentLine: 4,
  },
  {
    step: "02",
    title: "Compile OGCSR Graph",
    subtitle: "6 node kinds · 18 directional edges",
    metric: "1.32 ms",
    metricLabel: "body-edit reuse",
    summary: "Compiles trusted imports, calls, HTTP routes, and data accesses into an immutable mmap-backed CSR graph. Unresolved refs stay quarantined.",
    terminal: [
      "graph_compile: payload_reused = true (1.32 ms)",
      "nodes: FILE · SYMBOL · ROUTE · DATA_ENTITY · TEST",
      "edges: UI_LINK -> HTTP_LINK -> CALLS -> ACCESSES_DATA",
      "quarantine: 40 unresolved/ambiguous refs excluded",
      "callee_sql (75K PostHog): CROSS JOIN -> 0.12 ms",
    ],
    accentLine: 2,
  },
  {
    step: "03",
    title: "Retrieve Candidates",
    subtitle: "Lanes A–D · single-scan FTS5",
    metric: "98.4%",
    metricLabel: "Any-Gold pool recall",
    summary: "Combines protected anchors, weighted BM25, and 1–2 hop hub-dampened ontology traversal into a bounded ≤ 512-node subgraph.",
    terminal: [
      "query: \"duplicate charge on concurrent checkout retry\"",
      "lane_a (anchors): POST /api/payments [protected]",
      "lane_b (fts5):    paymentService.ts, stripeAdapter.ts",
      "lane_c (graph):   +2 hop -> models/Order.ts, idem.test",
      "pool: 38 candidates (All-Gold lifted +2.90 pp)",
    ],
    accentLine: 3,
  },
  {
    step: "04",
    title: "Pure-NumPy GNN Rank",
    subtitle: "compact_gnn · 126K params",
    metric: "10.5 ms",
    metricLabel: "cold model init",
    summary: "Scores all candidates over frozen 40-slot features-v1 using float32 NumPy/SciPy Rel-GATv2 directly from verified .npz weights.",
    terminal: [
      "backend: numpy_gnn (float32, 511.6 KB .npz)",
      "parity vs torch: max_abs_diff = 2.44e-6",
      "#1  paymentService.ts      0.97  (CALLS + ACCESSES_DATA)",
      "#2  POST /api/payments     0.88  (HTTP_LINK bridge)",
      "#3  paymentController.ts   0.81  (1-hop caller)",
    ],
    accentLine: 2,
  },
  {
    step: "05",
    title: "Fold & Deliver via MCP",
    subtitle: "Markdown ≤ 9.8 KiB · 3 tools",
    metric: "2,101 B",
    metricLabel: "compact MCP schema",
    summary: "AST-folds unrelated branches, bundles 1-hop callees, blocks duplicate deliveries, and returns clean Markdown below 10 KiB spill limits.",
    terminal: [
      "## #1 paymentService.ts [COMPLETE] L42-L78",
      "async function chargeOrder(orderId, idemKey) {",
      "  /* ... folded L46-L61 (16 lines) [exp_8a2f] ... */",
      "  return tx.update(Order, { status: 'charged' });",
      "sent: 4,812 B inline (<= 9,800 B cap) · 0 spills · 1 call",
    ],
    accentLine: 4,
  },
];

const NODE_KINDS = [
  { name: "PACKAGE", color: "#9c9b95", desc: "Workspace package or monorepo unit boundary." },
  { name: "FILE", color: "#d8d7d0", desc: "Source module with content hash & parse tier." },
  { name: "SYMBOL", color: "#e07b58", desc: "Function, class, method, or behavioral closure." },
  { name: "ROUTE", color: "#7ab3df", desc: "Mounted HTTP endpoint with normalized :param segments." },
  { name: "DATA_ENTITY", color: "#74d49b", desc: "Model, schema, or persistent data store target." },
  { name: "UNRESOLVED", color: "#6e6e68", desc: "Quarantined external/ambiguous refs (excluded from GNN)." },
];

const RELATIONS = [
  { fam: "CONTAINS", dir: "fwd + rev", note: "File/class ownership" },
  { fam: "IMPORTS", dir: "fwd + rev", note: "Static module import bindings" },
  { fam: "CALLS", dir: "fwd + rev", note: "Level A + Universal Tags calls" },
  { fam: "INHERITS", dir: "fwd + rev", note: "Inheritance & interface links" },
  { fam: "UI_LINK", dir: "fwd + rev", note: "Component & handler links" },
  { fam: "HTTP_LINK", dir: "fwd + rev", note: "Client URL to mounted route" },
  { fam: "ACCESSES_DATA", dir: "fwd + rev", note: "Service reads/writes to models" },
  { fam: "TESTS", dir: "fwd + rev", note: "Suppressed if include_tests=false" },
  { fam: "CO_CHANGE", dir: "disabled v1", note: "Reserved for zero-leakage protocol" },
];

const FEATURE_COLORS: Record<string, string> = {
  "Lexical / BM25": "#f0efe9",
  "Exact & Diagnostics": "#7ab3df",
  Semantic: "#26262c",
  "Graph Structure": "#e07b58",
  "File Properties": "#74d49b",
  "Meta / History": "#e8bd7a",
};

export default function TechnicalBreakdown() {
  const [tab, setTab] = useState<TabId>("demo");
  const [activeStep, setActiveStep] = useState(0);
  const [playing, setPlaying] = useState(true);

  useEffect(() => {
    if (tab !== "demo" || !playing) return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (mq.matches) {
      setPlaying(false);
      return;
    }
    const id = window.setInterval(() => {
      setActiveStep((s) => (s + 1) % DEMO_STEPS.length);
    }, 3400);
    return () => window.clearInterval(id);
  }, [tab, playing]);

  const step = DEMO_STEPS[activeStep];

  return (
    <div style={{ display: "grid", gap: "1.75rem" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
        <div className="og-seg" role="tablist" aria-label="Technical breakdown sections">
          {TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={tab === t.id}
              className="og-seg-btn"
              onClick={() => setTab(t.id)}
            >
              {t.label}
            </button>
          ))}
        </div>

        {tab === "demo" ? (
          <button
            type="button"
            onClick={() => setPlaying((p) => !p)}
            className="og-btn og-btn-secondary"
            style={{ minHeight: "34px", paddingInline: "0.95rem", fontSize: "0.78rem" }}
          >
            {playing ? <Pause size={13} aria-hidden="true" /> : <Play size={13} aria-hidden="true" />}
            <span>{playing ? "Pause demo" : "Play demo"}</span>
          </button>
        ) : (
          <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
            features-v1: 1347d8e6…552bb2
          </span>
        )}
      </div>

      {/* TAB 1: PLAYABLE HOW-IT-WORKS DEMO */}
      {tab === "demo" && (
        <div className="og-panel" style={{ overflow: "hidden" }}>
          {/* Horizontal Stepper Strip */}
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(5, minmax(0, 1fr))",
              borderBottom: "1px solid var(--border)",
              background: "rgba(255,255,255,0.015)",
            }}
            className="og-stepper"
          >
            {DEMO_STEPS.map((item, idx) => {
              const active = idx === activeStep;
              return (
                <button
                  key={item.step}
                  type="button"
                  onClick={() => {
                    setActiveStep(idx);
                    setPlaying(false);
                  }}
                  style={{
                    position: "relative",
                    textAlign: "left",
                    padding: "1.1rem 1.2rem",
                    background: active ? "rgba(255,255,255,0.035)" : "transparent",
                    border: "none",
                    borderRight: idx < DEMO_STEPS.length - 1 ? "1px solid var(--border)" : "none",
                    cursor: "pointer",
                    display: "grid",
                    gap: "0.2rem",
                    overflow: "hidden",
                  }}
                >
                  <span className="font-mono" style={{ fontSize: "0.68rem", color: active ? "var(--accent-text)" : "var(--text-muted)" }}>
                    {item.step}
                  </span>
                  <span style={{ fontSize: "0.88rem", fontWeight: active ? 600 : 450, color: active ? "var(--text)" : "var(--text-muted)" }}>
                    {item.title}
                  </span>
                  {active && playing && (
                    <span
                      key={activeStep}
                      style={{
                        position: "absolute",
                        left: 0,
                        bottom: 0,
                        height: "2px",
                        width: "100%",
                        background: "var(--accent)",
                        transformOrigin: "left",
                        animation: "og-progress 3.4s linear forwards",
                      }}
                    />
                  )}
                  {active && !playing && (
                    <span style={{ position: "absolute", left: 0, bottom: 0, height: "2px", width: "100%", background: "var(--accent)" }} />
                  )}
                </button>
              );
            })}
          </div>

          {/* Live Split View: Plain-English + Simulated Real Output */}
          <div className="og-split-grid" style={{ display: "grid", gridTemplateColumns: "minmax(0, 0.95fr) minmax(0, 1.25fr)" }}>
            <div style={{ padding: "2.25rem", display: "grid", gap: "1.35rem", alignContent: "center", borderRight: "1px solid var(--border)" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "1rem", flexWrap: "wrap" }}>
                <div>
                  <div className="og-eyebrow">Step {step.step} · {step.subtitle}</div>
                  <h3 style={{ margin: "0.45rem 0 0", fontSize: "1.85rem", lineHeight: 1.08 }}>{step.title}</h3>
                </div>
                <div style={{ textAlign: "right" }}>
                  <div className="og-stat-value" style={{ fontSize: "2.15rem", color: "var(--accent-text)" }}>{step.metric}</div>
                  <div className="font-mono" style={{ fontSize: "0.68rem", color: "var(--text-muted)" }}>{step.metricLabel}</div>
                </div>
              </div>
              <p style={{ margin: 0, fontSize: "0.96rem", color: "var(--text-secondary)", lineHeight: 1.64 }}>
                {step.summary}
              </p>
            </div>

            <div style={{ padding: "2rem 2.25rem", background: "#050507", display: "grid", alignContent: "center", gap: "0.85rem" }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                <span className="font-mono" style={{ fontSize: "0.68rem", color: "var(--text-muted)", letterSpacing: "0.06em", textTransform: "uppercase" }}>
                  Live Execution Trace (Illustrative)
                </span>
                <span className="og-live-dot" aria-hidden="true" />
              </div>
              <pre
                className="font-mono"
                style={{
                  margin: 0,
                  padding: "1.2rem 1.3rem",
                  borderRadius: "12px",
                  background: "rgba(255,255,255,0.02)",
                  border: "1px solid var(--border)",
                  fontSize: "0.8rem",
                  lineHeight: 1.8,
                  overflowX: "auto",
                }}
              >
                {step.terminal.map((line, i) => (
                  <div
                    key={line}
                    style={{
                      color:
                        i === step.accentLine
                          ? "#f3a384"
                          : line.startsWith("$")
                            ? "#f6f6f3"
                            : "#a5a59e",
                      fontWeight: i === step.accentLine ? 500 : 400,
                    }}
                  >
                    {line}
                  </div>
                ))}
              </pre>
            </div>
          </div>
        </div>
      )}

      {/* TAB 2: ONTOLOGY */}
      {tab === "ontology" && (
        <div style={{ display: "grid", gap: "1.25rem", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))" }}>
          <div className="og-panel" style={{ padding: "1.8rem", display: "grid", gap: "1rem", alignContent: "start" }}>
            <div>
              <div className="og-eyebrow">6 Node Kinds</div>
              <h3 style={{ margin: "0.35rem 0 0", fontSize: "1.45rem" }}>Typed graph entities</h3>
            </div>
            <div style={{ display: "grid", gap: "0.65rem" }}>
              {NODE_KINDS.map((k) => (
                <div
                  key={k.name}
                  style={{
                    display: "grid",
                    gridTemplateColumns: "14px minmax(0, 1fr)",
                    gap: "0.7rem",
                    alignItems: "start",
                    paddingBottom: "0.6rem",
                    borderBottom: "1px solid var(--border)",
                  }}
                >
                  <span style={{ width: "8.5px", height: "8.5px", borderRadius: "999px", background: k.color, marginTop: "6px" }} />
                  <div>
                    <div className="font-mono" style={{ fontSize: "0.8rem", fontWeight: 500 }}>{k.name}</div>
                    <div style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>{k.desc}</div>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="og-panel" style={{ padding: "1.8rem", display: "grid", gap: "1rem", alignContent: "start" }}>
            <div>
              <div className="og-eyebrow">9 Forward + 9 Reverse = 18 Directions</div>
              <h3 style={{ margin: "0.35rem 0 0", fontSize: "1.45rem" }}>Typed relation families</h3>
            </div>
            <div style={{ display: "grid", gap: "0.55rem" }}>
              {RELATIONS.map((r) => (
                <div
                  key={r.fam}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "baseline",
                    gap: "0.75rem",
                    paddingBottom: "0.5rem",
                    borderBottom: "1px solid var(--border)",
                    flexWrap: "wrap",
                  }}
                >
                  <div>
                    <span className="font-mono" style={{ fontSize: "0.79rem", fontWeight: 500 }}>{r.fam}</span>
                    <span style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginLeft: "0.5rem" }}>{r.note}</span>
                  </div>
                  <span className="og-badge">{r.dir}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: FEATURES-V1 & GNN */}
      {tab === "features" && (
        <div className="og-panel" style={{ padding: "2rem", display: "grid", gap: "1.75rem" }}>
          <div style={{ display: "grid", gap: "0.75rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: "0.5rem" }}>
              <h3 style={{ margin: 0, fontSize: "1.5rem" }}>Frozen 40-slot tensor (<code>features-v1</code>)</h3>
              <span className="font-mono" style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>33 active · 7 reserved (0.0)</span>
            </div>

            <div style={{ display: "flex", width: "100%", height: "32px", borderRadius: "9px", overflow: "hidden", border: "1px solid var(--border-strong)" }}>
              {metrics.features_v1.map((f) => {
                const isDisabled = f.status === "disabled";
                const textColor = isDisabled ? "#f6f6f3" : "#050506";
                return (
                  <div
                    key={f.group}
                    title={`${f.group} (slots ${f.slots}, ${f.count} slots, ${f.status})`}
                    style={{
                      width: `${(f.count / 40) * 100}%`,
                      background: FEATURE_COLORS[f.group],
                      borderRight: "1px solid #050506",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                    }}
                  >
                    <span className="font-mono" style={{ fontSize: "0.7rem", color: textColor, fontWeight: 600 }}>
                      {f.count}
                    </span>
                  </div>
                );
              })}
            </div>

            <div className="og-feat-legend" style={{ display: "grid", gap: "0.85rem 1.4rem", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", paddingTop: "0.35rem" }}>
              {metrics.features_v1.map((f) => (
                <div key={f.group} style={{ display: "flex", alignItems: "center", gap: "0.6rem", fontSize: "0.83rem" }}>
                  <span
                    style={{
                      width: "10px",
                      height: "10px",
                      borderRadius: "3px",
                      background: FEATURE_COLORS[f.group],
                      border: f.status === "disabled" ? "1px solid rgba(255,255,255,0.34)" : "none",
                      flexShrink: 0,
                    }}
                  />
                  <div>
                    <div style={{ fontWeight: 500, lineHeight: 1.2 }}>{f.group}</div>
                    <div className="font-mono" style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>slots {f.slots} · {f.status}</div>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div style={{ borderTop: "1px solid var(--border)", paddingTop: "1.25rem", overflowX: "auto" }}>
            <table className="og-table">
              <thead>
                <tr>
                  <th>Ranker</th>
                  <th>Architecture</th>
                  <th>Runtime</th>
                  <th className="num">Size</th>
                  <th className="num">Init</th>
                  <th className="num">nDCG@10</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td><strong><code>compact_gnn</code></strong> <span className="og-badge og-badge-accent">default</span></td>
                  <td>2L sparse Rel-GATv2 (H=64, 4h, 126K params)</td>
                  <td><code>numpy + scipy</code></td>
                  <td className="num font-mono">511.6 KB</td>
                  <td className="num font-mono">10.5 ms</td>
                  <td className="num font-mono"><strong>0.6116</strong></td>
                </tr>
                <tr>
                  <td><code>lgb_tuned</code></td>
                  <td>LightGBM LambdaMART (366 trees)</td>
                  <td><code>lightgbm</code></td>
                  <td className="num font-mono">976.5 KB</td>
                  <td className="num font-mono">optional</td>
                  <td className="num font-mono">0.6051</td>
                </tr>
                <tr>
                  <td><code>light_c1</code></td>
                  <td>Anchors + BM25 + 1–2 hop typed graph</td>
                  <td>Core only</td>
                  <td className="num font-mono">0 KB</td>
                  <td className="num font-mono">0 ms</td>
                  <td className="num font-mono">0.5490</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* TAB 4: COMPILER & MCP */}
      {tab === "compiler" && (
        <div style={{ display: "grid", gap: "1.25rem", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))" }}>
          <div className="og-panel" style={{ padding: "1.8rem", display: "grid", gap: "1.25rem", alignContent: "start" }}>
            <div>
              <div className="og-eyebrow">MCP Tool Surface</div>
              <h3 style={{ margin: "0.35rem 0 0", fontSize: "1.45rem" }}>79% smaller than pre-Phase 6</h3>
            </div>
            <div style={{ display: "grid", gap: "1rem" }}>
              {metrics.schema_slimming.map((s) => (
                <div key={s.label} style={{ display: "grid", gap: "0.32rem" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.84rem" }}>
                    <span>{s.label}</span>
                    <span className="font-mono" style={{ fontWeight: 500 }}>{s.bytes.toLocaleString()} B</span>
                  </div>
                  <div style={{ height: "12px", borderRadius: "999px", background: "rgba(255,255,255,0.05)", overflow: "hidden" }}>
                    <div
                      style={{
                        width: `${s.pct}%`,
                        height: "100%",
                        borderRadius: "999px",
                        background: s.bytes === 2101 ? "var(--accent)" : s.bytes === 5017 ? "var(--text)" : "rgba(255,255,255,0.22)",
                      }}
                    />
                  </div>
                </div>
              ))}
            </div>
            <p style={{ margin: 0, fontSize: "0.84rem", color: "var(--text-muted)" }}>
              <code>compact</code> ships 3 tools: <code>locate_bug</code>, batched <code>inspect_symbol(symbols=[...])</code>, and <code>expand_context</code>.
            </p>
          </div>

          <div className="og-panel" style={{ padding: "1.8rem", display: "grid", gap: "0.85rem", alignContent: "start" }}>
            <div>
              <div className="og-eyebrow">Context Compiler</div>
              <h3 style={{ margin: "0.35rem 0 0", fontSize: "1.45rem" }}>Zero-spill Markdown (≤ 9,800 B)</h3>
            </div>
            <ul style={{ margin: 0, paddingLeft: "1.1rem", display: "grid", gap: "0.65rem", fontSize: "0.88rem", color: "var(--text-secondary)" }}>
              <li><strong>Handler-aware AST selection:</strong> Keeps substantive <code>&gt;= 4</code>-line closures while demoting trivial callbacks.</li>
              <li><strong>3-pass branch folding:</strong> Collapses unrelated <code>&gt;= 8</code>-line blocks into exact line-numbered handles.</li>
              <li><strong>Concave knapsack bundling:</strong> Optimizes <code>cost^0.35</code> with 1-hop cross-file callers/callees.</li>
              <li><strong>Anti-churn memory:</strong> Prevents duplicate deliveries across tools via <code>ALREADY DELIVERED</code> guards.</li>
              <li><strong>Spill-free ceiling:</strong> Stays strictly below <code>10 KiB</code> client disk-spill extra LLM turns.</li>
            </ul>
          </div>
        </div>
      )}

      <style>{`
        @media (max-width: 860px) {
          .og-stepper {
            grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
          }
          .og-split-grid {
            grid-template-columns: minmax(0, 1fr) !important;
          }
          .og-split-grid > div:first-child {
            border-right: none !important;
            border-bottom: 1px solid var(--border);
          }
          .og-feat-legend {
            grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
          }
        }
      `}</style>
    </div>
  );
}
