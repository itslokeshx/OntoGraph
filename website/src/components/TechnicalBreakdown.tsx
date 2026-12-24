import { useEffect, useState } from "react";
import { Pause, Play } from "lucide-react";
import metrics from "../data/metrics.json";

type TabId = "demo" | "ontology" | "features" | "compiler";

const TABS: Array<{ id: TabId; label: string }> = [
  { id: "demo", label: "Interactive walkthrough" },
  { id: "ontology", label: "Ontology" },
  { id: "features", label: "Features and GNN" },
  { id: "compiler", label: "Compiler and MCP" },
];

const DEMO_STEPS = [
  {
    id: "sync",
    title: "Sync",
    metric: "61.6 ms",
    metricNote: "50K repo 1-file update",
    summary: "Detects changed files using directory-Merkle hashes or git status, parses ASTs in parallel, and never edits source or executes repository code.",
    trace: [
      "$ ontograph sync --workspace .",
      "dirty_paths: 1 modified, 49,999 skipped by Merkle",
      "parse: parallel Tree-sitter (4 workers)",
      "cas: packed SHA-256 blob stored read-only",
      "ready in 61.6 ms (torch_imported = false)",
    ],
    highlight: 4,
  },
  {
    id: "graph",
    title: "Graph",
    metric: "1.32 ms",
    metricNote: "body-edit graph reuse",
    summary: "Compiles imports, calls, HTTP routes, and data accesses into an immutable mmap-backed CSR graph. Unresolved references stay isolated.",
    trace: [
      "graph_compile: payload_reused = true (1.32 ms)",
      "nodes: package, file, symbol, route, data_entity",
      "edges: ui_link, http_link, calls, accesses_data",
      "quarantine: ambiguous refs excluded from GNN",
      "75K callee SQLite query: 0.12 ms via CROSS JOIN",
    ],
    highlight: 2,
  },
  {
    id: "retrieve",
    title: "Retrieve",
    metric: "98.4%",
    metricNote: "Any-Gold pool recall",
    summary: "Blends protected stack anchors, single-scan BM25 FTS5, and 1 to 2 hop hub-dampened graph discovery into a bounded 512-node subgraph.",
    trace: [
      "query: duplicate charge on concurrent checkout retry",
      "lane A (anchors): POST /api/payments protected",
      "lane B (FTS5): paymentService.ts, stripeAdapter.ts",
      "lane C (graph): +2 hop pulls Order.ts and idempotencyGuard.ts",
      "pool: 38 candidates, All-Gold lifted +2.90 pp",
    ],
    highlight: 3,
  },
  {
    id: "rank",
    title: "Rank",
    metric: "10.5 ms",
    metricNote: "Pure-NumPy GNN cold init",
    summary: "Scores candidates on frozen 40-slot features-v1 using float32 NumPy and SciPy Rel-GATv2 directly from verified .npz weights with zero PyTorch.",
    trace: [
      "backend: numpy_gnn (126,151 params, 511.6 KB .npz)",
      "parity vs PyTorch: 2.44e-6 max diff across 1,951 graphs",
      "#1  paymentService.ts     0.97  calls + accesses_data",
      "#2  POST /api/payments    0.88  http_link bridge",
      "#3  paymentController.ts  0.81  1-hop caller",
    ],
    highlight: 2,
  },
  {
    id: "deliver",
    title: "Deliver",
    metric: "2,101 B",
    metricNote: "compact 3-tool MCP schema",
    summary: "AST-folds unrelated sibling blocks, bundles 1-hop callees, suppresses duplicate deliveries, and returns Markdown strictly under 9,800 B.",
    trace: [
      "## #1 paymentService.ts [COMPLETE] L42-L78",
      "async function chargeOrder(orderId, idemKey) {",
      "  /* folded L46-L61 (16 lines) handle: exp_8a2f */",
      "  return tx.update(Order, { status: 'charged' });",
      "delivered: 4,812 B inline (under 9,800 B cap)",
    ],
    highlight: 4,
  },
];

const NODE_KINDS = [
  { name: "PACKAGE", color: "var(--text-muted)", desc: "Workspace package or monorepo unit boundary." },
  { name: "FILE", color: "var(--text)", desc: "Source module with SHA-256 hash and parse tier." },
  { name: "SYMBOL", color: "var(--accent)", desc: "Function, class, method, or behavioral closure." },
  { name: "ROUTE", color: "var(--frost)", desc: "Mounted HTTP endpoint with normalized :param segments." },
  { name: "DATA_ENTITY", color: "var(--ok-text)", desc: "Model, schema, or persistent storage entity." },
  { name: "UNRESOLVED", color: "var(--text-dim)", desc: "Quarantined external or ambiguous refs excluded from GNN." },
];

const RELATIONS = [
  { fam: "CONTAINS", dir: "forward + reverse", note: "File and class ownership" },
  { fam: "IMPORTS", dir: "forward + reverse", note: "Static module import bindings" },
  { fam: "CALLS", dir: "forward + reverse", note: "Tree-sitter and Universal Tags call edges" },
  { fam: "INHERITS", dir: "forward + reverse", note: "Inheritance and interface implementation" },
  { fam: "UI_LINK", dir: "forward + reverse", note: "Component render and handler bindings" },
  { fam: "HTTP_LINK", dir: "forward + reverse", note: "Client URL matched to mounted route prefix" },
  { fam: "ACCESSES_DATA", dir: "forward + reverse", note: "Service reads and writes to data models" },
  { fam: "TESTS", dir: "forward + reverse", note: "Suppressed when include_tests is false" },
  { fam: "CO_CHANGE", dir: "disabled in v1", note: "Reserved for zero-leakage split isolation" },
];

const FEATURE_COLORS: Record<string, string> = {
  "Lexical / BM25": "var(--text)",
  "Exact & Diagnostics": "var(--frost)",
  Semantic: "var(--surface-solid)",
  "Graph Structure": "var(--accent)",
  "File Properties": "var(--ok-text)",
  "Meta / History": "var(--warn-text)",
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
    }, 3600);
    return () => window.clearInterval(id);
  }, [tab, playing]);

  const step = DEMO_STEPS[activeStep];

  return (
    <div style={{ display: "grid", gap: "2rem" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
        <div className="og-seg" role="tablist" aria-label="Architecture views">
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

        {tab === "demo" && (
          <button
            type="button"
            onClick={() => setPlaying((p) => !p)}
            className="og-btn og-btn-secondary"
            style={{ minHeight: "36px", paddingInline: "1rem", fontSize: "0.82rem" }}
          >
            {playing ? <Pause size={13} aria-hidden="true" /> : <Play size={13} aria-hidden="true" />}
            <span>{playing ? "Pause" : "Play"}</span>
          </button>
        )}
      </div>

      {/* TAB 1: PLAYABLE WALKTHROUGH */}
      {tab === "demo" && (
        <div className="og-glass" style={{ overflow: "hidden" }}>
          <div
            className="og-stepper"
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(5, minmax(0, 1fr))",
              borderBottom: "1px solid var(--border)",
            }}
          >
            {DEMO_STEPS.map((item, idx) => {
              const active = idx === activeStep;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    setActiveStep(idx);
                    setPlaying(false);
                  }}
                  style={{
                    position: "relative",
                    textAlign: "left",
                    padding: "1.1rem 1.25rem",
                    background: active ? "var(--surface-hover)" : "transparent",
                    border: "none",
                    borderRight: idx < DEMO_STEPS.length - 1 ? "1px solid var(--border)" : "none",
                    cursor: "pointer",
                    display: "flex",
                    alignItems: "baseline",
                    gap: "0.55rem",
                    overflow: "hidden",
                    transition: "background-color 150ms var(--ease-out)",
                  }}
                >
                  <span className="font-mono" style={{ fontSize: "0.75rem", color: active ? "var(--accent-text)" : "var(--text-dim)" }}>
                    0{idx + 1}
                  </span>
                  <span style={{ fontSize: "0.9rem", fontWeight: active ? 500 : 400, color: active ? "var(--text)" : "var(--text-muted)" }}>
                    {item.title}
                  </span>
                  {active && (
                    <span
                      key={`${activeStep}-${playing}`}
                      style={{
                        position: "absolute",
                        left: 0,
                        bottom: 0,
                        height: "2px",
                        width: "100%",
                        background: "var(--accent)",
                        transformOrigin: "left",
                        animation: playing ? "og-step-progress 3.6s linear forwards" : "none",
                      }}
                    />
                  )}
                </button>
              );
            })}
          </div>

          <div className="og-split-grid" style={{ display: "grid", gridTemplateColumns: "minmax(0, 0.92fr) minmax(0, 1.28fr)" }}>
            <div style={{ padding: "2.25rem", display: "grid", gap: "1.25rem", alignContent: "center", borderRight: "1px solid var(--border)" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "1rem", flexWrap: "wrap" }}>
                <h3 style={{ margin: 0, fontSize: "1.65rem", lineHeight: 1.1 }}>{step.title}</h3>
                <div style={{ textAlign: "right" }}>
                  <div className="og-stat-value" style={{ fontSize: "1.95rem", color: "var(--accent-text)" }}>{step.metric}</div>
                  <div style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>{step.metricNote}</div>
                </div>
              </div>
              <p style={{ margin: 0, fontSize: "0.96rem", color: "var(--text-secondary)", lineHeight: 1.65 }}>
                {step.summary}
              </p>
            </div>

            <div style={{ padding: "2rem 2.25rem", background: "var(--bg)", display: "grid", alignContent: "center" }}>
              <pre
                className="font-mono"
                style={{
                  margin: 0,
                  fontSize: "0.8rem",
                  lineHeight: 1.85,
                  whiteSpace: "pre-wrap",
                  wordBreak: "break-word",
                }}
              >
                {step.trace.map((line, i) => (
                  <div
                    key={line}
                    style={{
                      color:
                        i === step.highlight
                          ? "var(--accent-text)"
                          : line.startsWith("$")
                            ? "var(--text)"
                            : "var(--text-muted)",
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

      {/* TAB 2: ONTOLOGY (Flat hairline layout, zero nested cards) */}
      {tab === "ontology" && (
        <div className="og-glass og-split-grid" style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1.2fr)" }}>
          <div style={{ padding: "2rem", borderRight: "1px solid var(--border)", display: "grid", gap: "1rem", alignContent: "start" }}>
            <h3 style={{ margin: 0, fontSize: "1.3rem" }}>Six node kinds</h3>
            <dl style={{ margin: 0, display: "grid", gap: "0.8rem" }}>
              {NODE_KINDS.map((k) => (
                <div key={k.name} style={{ display: "grid", gridTemplateColumns: "12px minmax(0, 1fr)", gap: "0.75rem", paddingBottom: "0.75rem", borderBottom: "1px solid var(--border)" }}>
                  <span style={{ width: "8px", height: "8px", borderRadius: "var(--radius-pill)", background: k.color, marginTop: "7px" }} />
                  <div>
                    <dt className="font-mono" style={{ fontSize: "0.82rem", fontWeight: 500, color: "var(--text)" }}>{k.name}</dt>
                    <dd style={{ margin: "0.15rem 0 0", fontSize: "0.84rem", color: "var(--text-muted)" }}>{k.desc}</dd>
                  </div>
                </div>
              ))}
            </dl>
          </div>

          <div style={{ padding: "2rem", display: "grid", gap: "1rem", alignContent: "start" }}>
            <h3 style={{ margin: 0, fontSize: "1.3rem" }}>Nine forward and nine reverse relation families</h3>
            <div style={{ display: "grid", gap: "0.65rem" }}>
              {RELATIONS.map((r) => (
                <div key={r.fam} style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.75rem", paddingBottom: "0.6rem", borderBottom: "1px solid var(--border)", flexWrap: "wrap" }}>
                  <div>
                    <span className="font-mono" style={{ fontSize: "0.8rem", fontWeight: 500, color: "var(--text)" }}>{r.fam}</span>
                    <span style={{ fontSize: "0.82rem", color: "var(--text-muted)", marginLeft: "0.6rem" }}>{r.note}</span>
                  </div>
                  <span style={{ fontSize: "0.76rem", color: "var(--text-dim)" }}>{r.dir}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: FEATURES-V1 & GNN */}
      {tab === "features" && (
        <div className="og-glass" style={{ padding: "2rem", display: "grid", gap: "2rem" }}>
          <div style={{ display: "grid", gap: "0.85rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: "0.5rem" }}>
              <h3 style={{ margin: 0, fontSize: "1.35rem" }}>Frozen 40-slot feature tensor (features-v1)</h3>
              <span className="font-mono" style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>33 active, 7 reserved at 0.0</span>
            </div>

            <div style={{ display: "flex", width: "100%", height: "32px", borderRadius: "var(--radius-sm)", overflow: "hidden", border: "1px solid var(--border-strong)" }}>
              {metrics.features_v1.map((f) => (
                <div
                  key={f.group}
                  title={`${f.group} (${f.count} slots, ${f.status})`}
                  style={{
                    width: `${(f.count / 40) * 100}%`,
                    background: FEATURE_COLORS[f.group],
                    borderRight: "1px solid var(--bg)",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                  }}
                >
                  <span className="font-mono" style={{ fontSize: "0.72rem", fontWeight: 600, color: f.status === "disabled" ? "var(--text)" : "var(--bg)" }}>
                    {f.count}
                  </span>
                </div>
              ))}
            </div>

            <div className="og-feat-legend" style={{ display: "grid", gap: "0.9rem 1.5rem", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", paddingTop: "0.25rem" }}>
              {metrics.features_v1.map((f) => (
                <div key={f.group} style={{ display: "flex", alignItems: "center", gap: "0.6rem" }}>
                  <span
                    style={{
                      width: "10px",
                      height: "10px",
                      borderRadius: "2px",
                      background: FEATURE_COLORS[f.group],
                      border: f.status === "disabled" ? "1px solid var(--border-control)" : "none",
                      flexShrink: 0,
                    }}
                  />
                  <div>
                    <div style={{ fontSize: "0.84rem", fontWeight: 500, lineHeight: 1.2 }}>{f.group}</div>
                    <div className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>slots {f.slots} ({f.status})</div>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div style={{ overflowX: "auto" }}>
            <table className="og-table">
              <thead>
                <tr>
                  <th>Ranker</th>
                  <th>Architecture</th>
                  <th>Runtime</th>
                  <th className="num">Size</th>
                  <th className="num">Cold init</th>
                  <th className="num">nDCG@10</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td><strong className="font-mono">compact_gnn</strong> <span className="og-pill-tag og-pill-accent" style={{ marginLeft: "0.4rem" }}>default</span></td>
                  <td>2-layer sparse Rel-GATv2 (H=64, 4 heads, 126K params)</td>
                  <td className="font-mono">numpy, scipy</td>
                  <td className="num font-mono">511.6 KB</td>
                  <td className="num font-mono">10.5 ms</td>
                  <td className="num font-mono"><strong>0.6116</strong></td>
                </tr>
                <tr>
                  <td className="font-mono">lgb_tuned</td>
                  <td>LightGBM LambdaMART (366 trees)</td>
                  <td className="font-mono">lightgbm</td>
                  <td className="num font-mono">976.5 KB</td>
                  <td className="num font-mono">optional</td>
                  <td className="num font-mono">0.6051</td>
                </tr>
                <tr>
                  <td className="font-mono">light_c1</td>
                  <td>Anchors, BM25, and 1 to 2 hop typed graph</td>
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
        <div className="og-glass og-split-grid" style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1.1fr)" }}>
          <div style={{ padding: "2rem", borderRight: "1px solid var(--border)", display: "grid", gap: "1.35rem", alignContent: "start" }}>
            <h3 style={{ margin: 0, fontSize: "1.35rem" }}>79% smaller MCP tool schema</h3>
            <div style={{ display: "grid", gap: "1rem" }}>
              {metrics.schema_slimming.map((s) => (
                <div key={s.label} style={{ display: "grid", gap: "0.35rem" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.86rem" }}>
                    <span>{s.label}</span>
                    <span className="font-mono">{s.bytes.toLocaleString()} B</span>
                  </div>
                  <div className="og-bar-track">
                    <div
                      className="og-bar-fill"
                      style={{
                        transform: `scaleX(${s.pct / 100})`,
                        background: s.bytes === 2101 ? "var(--accent)" : s.bytes === 5017 ? "var(--text)" : "var(--bar-muted)",
                      }}
                    />
                  </div>
                </div>
              ))}
            </div>
            <p style={{ margin: 0, fontSize: "0.86rem", color: "var(--text-muted)" }}>
              The compact profile exposes 3 tools: <code>locate_bug</code>, batched <code>inspect_symbol</code> (up to 8 symbols), and <code>expand_context</code>.
            </p>
          </div>

          <div style={{ padding: "2rem", display: "grid", gap: "0.9rem", alignContent: "start" }}>
            <h3 style={{ margin: 0, fontSize: "1.35rem" }}>Zero-spill Markdown compiler</h3>
            <dl style={{ margin: 0, display: "grid", gap: "0.8rem" }}>
              {[
                ["Handler-aware selection", "AST analysis keeps substantive behavioral closures while demoting trivial callbacks."],
                ["Three-pass AST folding", "Collapses unrelated blocks into exact line-numbered expansion handles."],
                ["Concave knapsack bundling", "Packs primary code plus 1-hop cross-file callers and callees jointly under budget."],
                ["Cross-tool anti-churn", "Tracks delivered spans across tools so agents never re-read the same lines twice."],
                ["Inline 9,800 B ceiling", "Stays strictly under 10 KiB MCP client disk-spill thresholds to avoid extra turns."],
              ].map(([title, desc]) => (
                <div key={title} style={{ paddingBottom: "0.7rem", borderBottom: "1px solid var(--border)" }}>
                  <dt style={{ fontSize: "0.88rem", fontWeight: 500, color: "var(--text)" }}>{title}</dt>
                  <dd style={{ margin: "0.18rem 0 0", fontSize: "0.84rem", color: "var(--text-muted)" }}>{desc}</dd>
                </div>
              ))}
            </dl>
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
