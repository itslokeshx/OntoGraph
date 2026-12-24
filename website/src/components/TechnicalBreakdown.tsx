import { useState } from "react";
import metrics from "../data/metrics.json";

type TabId = "pipeline" | "ontology" | "features" | "compiler";

const TABS: Array<{ id: TabId; label: string }> = [
  { id: "pipeline", label: "Pipeline" },
  { id: "ontology", label: "Ontology 6 / 9 / 18" },
  { id: "features", label: "features-v1 & GNN" },
  { id: "compiler", label: "Context Compiler & MCP" },
];

const PIPELINE = [
  {
    step: "01",
    title: "Read-Only Indexing & Sync",
    subtitle: "WorkspaceJail · Merkle · Linux inotify",
    detail:
      "Scans authorized source files without ever modifying the repo or executing code. Parallel Tree-sitter extraction handles Python, JS/JSX, and TS/TSX; optional Universal Tags ([grammars]) cover 11 more languages with @reference.call resolution. Directory-Merkle hashes and git dirty_paths sync 1-file body edits on 50K repos in 61.6–107.3 ms.",
    metric: "13.70 s",
    metricLabel: "50K cold index",
    guard: "O_NOFOLLOW · O_NONBLOCK · secret exclusions",
  },
  {
    step: "02",
    title: "SQLite FTS5 & OGCSR v1 Graph",
    subtitle: "Atomic snapshots · packed SHA-256 CAS",
    detail:
      "Stores external-content FTS5 tables alongside an immutable mmap-backed binary CSR graph (OGCSR v1). Ambiguous or unresolved references stay quarantined inside refs and never pollute trusted message-passing arrays. Body-only edits reuse existing graph payloads in 1.32 ms.",
    metric: "0.12 ms",
    metricLabel: "75K callee SQL",
    guard: "Snapshot pinning · reader leases · zero pickle",
  },
  {
    step: "03",
    title: "4-Lane Retrieval & Intent Routing",
    subtitle: "9 intents · zero ML on general tasks",
    detail:
      "General architecture, symbol, and trace queries route deterministically to single-scan weighted BM25 plus hub-dampened typed BFS. Bug localization runs Lanes A–D (protected anchors, flat FTS5, 1–2 hop trusted graph discovery, and broadened fallback) into a bounded <= 512-node projection.",
    metric: "98.4%",
    metricLabel: "Any-Gold pool recall",
    guard: "All-Gold lifted +2.90 pp (89.4% → 92.3%)",
  },
  {
    step: "04",
    title: "Pure-NumPy Rel-GATv2 Ranking",
    subtitle: "compact_gnn · 126K params · 511.6 KB",
    detail:
      "Scores candidate files on the frozen 40-slot features-v1 tensor using exact float32 NumPy + SciPy RelGATv2Reranker.forward directly from verified .npz weights. Zero PyTorch imports on the default MCP read path. Automatically falls back to lgb_tuned or deterministic light_c1.",
    metric: "10.54 ms",
    metricLabel: "cold model init",
    guard: "2.44e-6 max diff vs PyTorch · 115 MiB MCP RSS",
  },
  {
    step: "05",
    title: "Context Compiler & Lean MCP",
    subtitle: "AST folding · Markdown ≤ 9.8 KiB",
    detail:
      "Selects behavioral handlers (AST-aware <anon> closure scoring), folds unrelated branches across 3 stopword-aware passes, compacts verbose docstrings, bundles 1-hop callers/callees via concave knapsack (cost^0.35), tracks cross-tool anti-churn delivery, and renders Token-Native Markdown strictly below 10 KiB client disk-spill limits.",
    metric: "2,101 B",
    metricLabel: "compact 3-tool schema",
    guard: "32/32 MCP conformance · read-only annotations",
  },
];

const NODE_KINDS = [
  { name: "PACKAGE", color: "#9c9b95", desc: "Workspace package or monorepo unit boundary." },
  { name: "FILE", color: "#d9d7ce", desc: "Source module with content hash & parse tier." },
  { name: "SYMBOL", color: "#d97757", desc: "Function, class, method, or behavioral closure." },
  { name: "ROUTE", color: "#7cb0d8", desc: "Mounted HTTP endpoint with normalized :param segments." },
  { name: "DATA_ENTITY", color: "#7fd4a0", desc: "Model, schema, or persistent data store target." },
  { name: "UNRESOLVED", color: "#66635b", desc: "Quarantined external/ambiguous refs (excluded from GNN)." },
];

const RELATIONS = [
  { fam: "CONTAINS", dir: "fwd + rev", note: "File/class ownership (hidden in trace by default)" },
  { fam: "IMPORTS", dir: "fwd + rev", note: "Static module import & re-export bindings" },
  { fam: "CALLS", dir: "fwd + rev", note: "Level A + Universal Tags @reference.call edges" },
  { fam: "INHERITS", dir: "fwd + rev", note: "Class inheritance & interface implementation" },
  { fam: "UI_LINK", dir: "fwd + rev", note: "Component render & handler invocation links" },
  { fam: "HTTP_LINK", dir: "fwd + rev", note: "Client request URL to mounted route prefix" },
  { fam: "ACCESSES_DATA", dir: "fwd + rev", note: "Service/controller reads & writes to models" },
  { fam: "TESTS", dir: "fwd + rev", note: "Suppressed when include_tests=false" },
  { fam: "CO_CHANGE", dir: "disabled v1", note: "Reserved slot; disabled for zero-leakage protocol" },
];

const FEATURE_COLORS: Record<string, string> = {
  "Lexical / BM25": "var(--text)",
  "Exact & Diagnostics": "var(--cool)",
  Semantic: "var(--border-strong)",
  "Graph Structure": "var(--accent)",
  "File Properties": "var(--ok-text)",
  "Meta / History": "var(--warn-text)",
};

export default function TechnicalBreakdown() {
  const [tab, setTab] = useState<TabId>("pipeline");
  const [activeStep, setActiveStep] = useState(3);
  const step = PIPELINE[activeStep];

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
        <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
          Schema SHA-256: 1347d8e6…552bb2 · Ontology: 9e4fbd6f…bed1ebc
        </span>
      </div>

      {tab === "pipeline" && (
        <div
          className="og-panel og-split-grid"
          style={{
            display: "grid",
            gridTemplateColumns: "minmax(0, 0.95fr) minmax(0, 1.25fr)",
            overflow: "hidden",
          }}
        >
          <div style={{ borderRight: "1px solid var(--border)", display: "grid" }}>
            {PIPELINE.map((item, idx) => {
              const selected = idx === activeStep;
              return (
                <button
                  key={item.step}
                  type="button"
                  onClick={() => setActiveStep(idx)}
                  aria-pressed={selected}
                  style={{
                    textAlign: "left",
                    padding: "1.05rem 1.3rem",
                    background: selected ? "var(--surface-hover)" : "transparent",
                    border: "none",
                    borderBottom: idx < PIPELINE.length - 1 ? "1px solid var(--border)" : "none",
                    cursor: "pointer",
                    display: "grid",
                    gap: "0.2rem",
                    borderLeft: `2px solid ${selected ? "var(--accent)" : "transparent"}`,
                    transition: "background-color 140ms, border-color 140ms",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.5rem" }}>
                    <span style={{ fontWeight: selected ? 600 : 500, fontSize: "0.94rem", color: "var(--text)" }}>
                      <span className="font-mono" style={{ fontSize: "0.72rem", color: selected ? "var(--accent-text)" : "var(--text-muted)", marginRight: "0.6rem" }}>
                        {item.step}
                      </span>
                      {item.title}
                    </span>
                  </div>
                  <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)", paddingLeft: "1.65rem" }}>
                    {item.subtitle}
                  </span>
                </button>
              );
            })}
          </div>

          <div style={{ padding: "2rem 2.1rem", display: "grid", gap: "1.35rem", alignContent: "center" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "1rem", flexWrap: "wrap" }}>
              <div>
                <div className="og-eyebrow" style={{ marginBottom: "0.45rem" }}>Stage {step.step}</div>
                <h3 style={{ margin: 0, fontSize: "1.8rem", lineHeight: 1.1 }}>{step.title}</h3>
              </div>
              <div style={{ textAlign: "right" }}>
                <div className="og-stat-value" style={{ fontSize: "2.1rem", color: "var(--accent-text)" }}>{step.metric}</div>
                <div className="font-mono" style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>{step.metricLabel}</div>
              </div>
            </div>
            <p style={{ margin: 0, color: "var(--text-secondary)", fontSize: "0.96rem", lineHeight: 1.65, maxWidth: "56ch" }}>
              {step.detail}
            </p>
            <div style={{ paddingTop: "0.9rem", borderTop: "1px solid var(--border)", display: "flex", gap: "0.6rem", flexWrap: "wrap", alignItems: "center" }}>
              <span className="font-mono" style={{ fontSize: "0.7rem", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--text-muted)" }}>
                Invariant
              </span>
              <span className="og-badge">{step.guard}</span>
            </div>
          </div>
        </div>
      )}

      {tab === "ontology" && (
        <div style={{ display: "grid", gap: "1.25rem", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))" }}>
          <div className="og-panel" style={{ padding: "1.6rem", display: "grid", gap: "1rem", alignContent: "start" }}>
            <div>
              <div className="og-eyebrow">6 Node Kinds</div>
              <h3 style={{ margin: "0.35rem 0 0", fontSize: "1.4rem" }}>Typed graph entities</h3>
            </div>
            <div style={{ display: "grid", gap: "0.65rem" }}>
              {NODE_KINDS.map((k) => (
                <div
                  key={k.name}
                  style={{
                    display: "grid",
                    gridTemplateColumns: "14px minmax(0, 1fr)",
                    gap: "0.65rem",
                    alignItems: "start",
                    paddingBottom: "0.6rem",
                    borderBottom: "1px solid var(--border)",
                  }}
                >
                  <span style={{ width: "9px", height: "9px", borderRadius: "999px", background: k.color, marginTop: "6px" }} />
                  <div>
                    <div className="font-mono" style={{ fontSize: "0.8rem", fontWeight: 500 }}>{k.name}</div>
                    <div style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>{k.desc}</div>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="og-panel" style={{ padding: "1.6rem", display: "grid", gap: "1rem", alignContent: "start" }}>
            <div>
              <div className="og-eyebrow">9 Forward + 9 Reverse = 18 Directions</div>
              <h3 style={{ margin: "0.35rem 0 0", fontSize: "1.4rem" }}>Typed relation families</h3>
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

      {tab === "features" && (
        <div className="og-panel" style={{ padding: "1.8rem", display: "grid", gap: "1.6rem" }}>
          <div style={{ display: "grid", gap: "0.65rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: "0.5rem" }}>
              <h3 style={{ margin: 0, fontSize: "1.45rem" }}>Frozen 40-slot feature tensor (<code>features-v1</code>)</h3>
              <span className="font-mono" style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>33 active · 7 disabled (0.0)</span>
            </div>

            {/* Proportional segmented bar */}
            <div style={{ display: "flex", width: "100%", height: "30px", borderRadius: "8px", overflow: "hidden", border: "1px solid var(--border)" }}>
              {metrics.features_v1.map((f) => {
                const isDisabled = f.status === "disabled";
                const textColor = isDisabled
                  ? "var(--text)"
                  : f.group === "Lexical / BM25"
                    ? "var(--bg)"
                    : "#0b0b0c";
                return (
                  <div
                    key={f.group}
                    title={`${f.group} (slots ${f.slots}, ${f.count} slots, ${f.status})`}
                    style={{
                      width: `${(f.count / 40) * 100}%`,
                      background: isDisabled ? "var(--surface-sunk)" : FEATURE_COLORS[f.group],
                      opacity: isDisabled ? 1 : 0.92,
                      borderRight: "1px solid var(--bg)",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                    }}
                  >
                    <span className="font-mono" style={{ fontSize: "0.7rem", color: textColor, fontWeight: 600 }}>
                      {f.count >= 2 ? f.count : ""}
                    </span>
                  </div>
                );
              })}
            </div>

            <div className="og-feat-legend" style={{ display: "grid", gap: "0.75rem 1.25rem", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", paddingTop: "0.4rem" }}>
              {metrics.features_v1.map((f) => (
                <div key={f.group} style={{ display: "flex", alignItems: "center", gap: "0.5rem", fontSize: "0.82rem" }}>
                  <span style={{ width: "9px", height: "9px", borderRadius: "2px", background: FEATURE_COLORS[f.group], opacity: f.status === "disabled" ? 0.4 : 1, flexShrink: 0 }} />
                  <div style={{ minWidth: 0 }}>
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
                  <th>Mode / Ranker</th>
                  <th>Architecture</th>
                  <th>Runtime</th>
                  <th className="num">Size</th>
                  <th className="num">Cold Init</th>
                  <th className="num">nDCG@10</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td><strong><code>compact_gnn</code></strong> <span className="og-badge og-badge-accent">default</span></td>
                  <td>2L sparse Rel-GATv2 (H=64, 4h, 126,151 params)</td>
                  <td><code>numpy + scipy</code></td>
                  <td className="num font-mono">511.6 KB</td>
                  <td className="num font-mono">10.54 ms</td>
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

      {tab === "compiler" && (
        <div style={{ display: "grid", gap: "1.25rem", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))" }}>
          <div className="og-panel" style={{ padding: "1.6rem", display: "grid", gap: "1.15rem", alignContent: "start" }}>
            <div>
              <div className="og-eyebrow">MCP Tool Surface</div>
              <h3 style={{ margin: "0.35rem 0 0", fontSize: "1.4rem" }}>−58.1% schema tax (79% off pre-Phase 6)</h3>
            </div>
            <div style={{ display: "grid", gap: "0.9rem" }}>
              {metrics.schema_slimming.map((s) => (
                <div key={s.label} style={{ display: "grid", gap: "0.3rem" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.84rem" }}>
                    <span>{s.label}</span>
                    <span className="font-mono" style={{ fontWeight: 500 }}>{s.bytes.toLocaleString()} B</span>
                  </div>
                  <div style={{ height: "12px", borderRadius: "999px", background: "var(--surface-sunk)", border: "1px solid var(--border)", overflow: "hidden" }}>
                    <div
                      style={{
                        width: `${s.pct}%`,
                        height: "100%",
                        borderRadius: "999px",
                        background: s.bytes === 2101 ? "var(--accent)" : s.bytes === 5017 ? "var(--text)" : "var(--text-muted)",
                      }}
                    />
                  </div>
                </div>
              ))}
            </div>
            <p style={{ margin: "0.35rem 0 0", fontSize: "0.83rem", color: "var(--text-muted)" }}>
              <code>compact</code> profile ships 3 tools: <code>locate_bug</code> (bugs, tasks, architecture), batched <code>inspect_symbol(symbols=[...])</code> (up to 8), and <code>expand_context</code>.
            </p>
          </div>

          <div className="og-panel" style={{ padding: "1.6rem", display: "grid", gap: "0.85rem", alignContent: "start" }}>
            <div>
              <div className="og-eyebrow">Phase 7 Token Compiler</div>
              <h3 style={{ margin: "0.35rem 0 0", fontSize: "1.4rem" }}>Zero-spill Markdown (≤ 9,800 B)</h3>
            </div>
            <ul style={{ margin: 0, paddingLeft: "1.1rem", display: "grid", gap: "0.6rem", fontSize: "0.88rem", color: "var(--text-secondary)" }}>
              <li><strong>Handler-aware selection:</strong> AST inspection keeps substantive <code>&gt;= 4</code>-line closures while demoting tiny inline callbacks.</li>
              <li><strong>3-pass AST branch folding:</strong> Collapses unrelated <code>&gt;= 8</code>-line sibling blocks with exact line-numbered markers + <code>expand_context</code> handles.</li>
              <li><strong>Concave knapsack bundling:</strong> Optimizes <code>cost^0.35</code> with 1-hop intra/cross-file caller &amp; callee auto-bundling.</li>
              <li><strong>Strict test suppression:</strong> Filters test files and <code>TESTS</code> edges when <code>include_tests=false</code>.</li>
              <li><strong>Anti-churn session memory:</strong> Blocks duplicate deliveries across tools via <code>ALREADY DELIVERED</code> &amp; repeat-query Jaccard guards.</li>
              <li><strong>Client spill cap:</strong> Hard ceiling at <code>9,800 B</code> eliminates <code>10 KiB</code> MCP disk-spill extra LLM turns.</li>
            </ul>
          </div>
        </div>
      )}

      <style>{`
        @media (max-width: 860px) {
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
