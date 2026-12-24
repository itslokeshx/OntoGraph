import { useState } from "react";
import metrics from "../data/metrics.json";

type BenchTab = "ab" | "ranking" | "ablations" | "scale";
type AbMetricKey = "input_tokens" | "cumulative_input" | "total_tokens" | "duration_seconds" | "native_calls";

const TABS: Array<{ id: BenchTab; label: string }> = [
  { id: "ab", label: "Live Agent A/B" },
  { id: "ranking", label: "Held-Out Ranking (n=1,892)" },
  { id: "ablations", label: "Causal Ablations & Runtime" },
  { id: "scale", label: "Scale & Corpus" },
];

const AB_METRICS: Array<{ key: AbMetricKey; label: string; unit: string; fmt: (v: number) => string }> = [
  { key: "cumulative_input", label: "Cumulative Input", unit: "tokens", fmt: (v) => `${Math.round(v / 1000)}k` },
  { key: "input_tokens", label: "Fresh Input", unit: "tokens", fmt: (v) => `${Math.round(v / 1000)}k` },
  { key: "total_tokens", label: "Total (in + out)", unit: "tokens", fmt: (v) => `${Math.round(v / 1000)}k` },
  { key: "duration_seconds", label: "Wall Time", unit: "s", fmt: (v) => `${v.toFixed(1)}s` },
  { key: "native_calls", label: "Native Calls", unit: "calls", fmt: (v) => `${v.toFixed(1)}` },
];

function pctDelta(val: number, base: number): string {
  const d = ((val - base) / base) * 100;
  return `${d > 0 ? "+" : ""}${d.toFixed(1)}%`;
}

export default function ResearchBenchmarks() {
  const [tab, setTab] = useState<BenchTab>("ab");
  const [abMetric, setAbMetric] = useState<AbMetricKey>("cumulative_input");

  const activeAbMeta = AB_METRICS.find((m) => m.key === abMetric)!;
  const maxAbVal = Math.max(
    ...metrics.p7_ab_suite.flatMap((r) => [
      r.data.baseline[abMetric],
      r.data.guided[abMetric],
      r.data.unguided[abMetric],
    ])
  );

  // Forest plot domain
  const ciMin = -0.01;
  const ciMax = 0.08;
  const ciToPct = (x: number) => ((x - ciMin) / (ciMax - ciMin)) * 100;

  return (
    <div style={{ display: "grid", gap: "1.75rem" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
        <div className="og-seg" role="tablist" aria-label="Benchmark views">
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
          All values exported verbatim from reports/phase03–07/
        </span>
      </div>

      {/* TAB 1: LIVE AGENT A/B */}
      {tab === "ab" && (
        <div style={{ display: "grid", gap: "1.25rem" }}>
          <div className="og-panel" style={{ padding: "1.75rem", display: "grid", gap: "1.5rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "1rem", flexWrap: "wrap" }}>
              <div>
                <div className="og-eyebrow">Phase 7 · Blind Headless agy CLI (.git-stripped)</div>
                <h3 style={{ margin: "0.35rem 0 0", fontSize: "1.5rem" }}>
                  Lower is better — {activeAbMeta.label} across 3 codebase scales
                </h3>
              </div>
              <div className="og-seg" role="group" aria-label="A/B metric selector">
                {AB_METRICS.map((m) => (
                  <button
                    key={m.key}
                    type="button"
                    aria-pressed={abMetric === m.key}
                    className="og-seg-btn"
                    style={{ minHeight: "28px", paddingInline: "0.7rem", fontSize: "0.76rem" }}
                    onClick={() => setAbMetric(m.key)}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Clean Legend */}
            <div className="font-mono" style={{ display: "flex", gap: "1.25rem", flexWrap: "wrap", fontSize: "0.72rem", color: "var(--text-muted)" }}>
              {[
                { label: "baseline (no MCP)", bg: "var(--border-strong)" },
                { label: "guided (compact + markdown)", bg: "var(--accent)" },
                { label: "unguided (100% Call-1 via rules)", bg: "var(--cool)" },
              ].map((l) => (
                <span key={l.label} style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem" }}>
                  <span style={{ width: "10px", height: "10px", borderRadius: "2px", background: l.bg, display: "inline-block" }} />
                  {l.label}
                </span>
              ))}
            </div>

            {/* Horizontal Grouped Comparison Bars */}
            <div style={{ display: "grid", gap: "1.5rem" }}>
              {metrics.p7_ab_suite.map((row) => {
                const base = row.data.baseline[abMetric];
                const guid = row.data.guided[abMetric];
                const ung = row.data.unguided[abMetric];
                const bars = [
                  { name: "baseline", val: base, bg: "var(--border-strong)", delta: null },
                  { name: "guided", val: guid, bg: "var(--accent)", delta: pctDelta(guid, base) },
                  { name: "unguided", val: ung, bg: "var(--cool)", delta: pctDelta(ung, base) },
                ];
                return (
                  <div key={row.id} style={{ display: "grid", gap: "0.6rem", paddingBottom: "1.2rem", borderBottom: "1px solid var(--border)" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: "0.5rem" }}>
                      <div>
                        <span style={{ fontWeight: 600, fontSize: "0.96rem" }}>{row.repo}</span>
                        <span className="font-mono" style={{ fontSize: "0.74rem", color: "var(--text-muted)", marginLeft: "0.65rem" }}>
                          {row.scale} · {row.note}
                        </span>
                      </div>
                      <span className="og-badge og-badge-ok">Score {row.data.guided.score.toFixed(3)} · Call-1 {row.data.unguided.call_1_pct}%</span>
                    </div>

                    <div style={{ display: "grid", gap: "0.45rem" }}>
                      {bars.map((b) => {
                        const isWin = b.delta !== null && b.delta.startsWith("-");
                        return (
                          <div key={b.name} style={{ display: "grid", gridTemplateColumns: "82px minmax(0, 1fr) 128px", gap: "0.75rem", alignItems: "center" }}>
                            <span className="font-mono" style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>{b.name}</span>
                            <div style={{ height: "14px", borderRadius: "999px", background: "var(--surface-sunk)", overflow: "hidden" }}>
                              <div
                                style={{
                                  width: `${Math.max(4, (b.val / maxAbVal) * 100)}%`,
                                  height: "100%",
                                  borderRadius: "999px",
                                  background: b.bg,
                                  transition: "width 280ms cubic-bezier(0.22,1,0.36,1)",
                                }}
                              />
                            </div>
                            <div className="font-mono" style={{ fontSize: "0.76rem", textAlign: "right", whiteSpace: "nowrap" }}>
                              <span>{activeAbMeta.fmt(b.val)}</span>
                              {b.delta && (
                                <span style={{ marginLeft: "0.45rem", color: isWin ? "var(--ok-text)" : "var(--warn-text)", fontWeight: 500 }}>
                                  {b.delta}
                                </span>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>

            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "0.75rem", fontSize: "0.82rem", color: "var(--text-muted)" }}>
              <span>
                <strong>PostHog Task 1 zero-spill check (<code>53cf37e</code>):</strong> <code>guided</code> hit{" "}
                <span className="font-mono" style={{ color: "var(--ok-text)" }}>−45.7%</span> cumulative input,{" "}
                <span className="font-mono" style={{ color: "var(--ok-text)" }}>−32.0%</span> fresh, and{" "}
                <span className="font-mono" style={{ color: "var(--ok-text)" }}>−31.7%</span> wall time (<code>sch=1, mcp=1</code>).
              </span>
              <span className="font-mono" style={{ fontSize: "0.72rem" }}>gemini-helium-medium · zero PyTorch</span>
            </div>
          </div>

          {/* Natural Markdown vs Escaped JSON Ablation */}
          <div className="og-panel" style={{ padding: "1.6rem", display: "grid", gap: "1.1rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: "0.5rem" }}>
              <div>
                <div className="og-eyebrow">Natural Wire-Format Ablation</div>
                <h3 style={{ margin: "0.3rem 0 0", fontSize: "1.35rem" }}>Token-Native Markdown vs Escaped JSON (guided cumulative input)</h3>
              </div>
              <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>Same compact profile &amp; rules</span>
            </div>
            <div style={{ display: "grid", gap: "1.1rem", gridTemplateColumns: "repeat(auto-fit, minmax(290px, 1fr))" }}>
              {metrics.md_ablation.map((m) => {
                const max = Math.max(m.baseline, m.json_guided, m.md_guided);
                return (
                  <div key={m.repo} className="og-panel-subtle" style={{ padding: "1.1rem", display: "grid", gap: "0.65rem" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
                      <strong style={{ fontSize: "0.92rem" }}>{m.repo}</strong>
                      <span className="og-badge og-badge-ok">{m.delta_vs_json_pct}% vs JSON</span>
                    </div>
                    {[
                      { label: "JSON guided", val: m.json_guided, bg: "var(--border-strong)" },
                      { label: "Markdown guided", val: m.md_guided, bg: "var(--accent)" },
                    ].map((b) => (
                      <div key={b.label} style={{ display: "grid", gridTemplateColumns: "110px minmax(0, 1fr) 56px", gap: "0.6rem", alignItems: "center" }}>
                        <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>{b.label}</span>
                        <div style={{ height: "12px", borderRadius: "999px", background: "var(--surface-sunk)", overflow: "hidden" }}>
                          <div style={{ width: `${(b.val / max) * 100}%`, height: "100%", borderRadius: "999px", background: b.bg }} />
                        </div>
                        <span className="font-mono" style={{ fontSize: "0.74rem", textAlign: "right" }}>{Math.round(b.val / 1000)}k</span>
                      </div>
                    ))}
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}

      {/* TAB 2: HELD-OUT RANKING (FOREST PLOT + LANGUAGE SLICES + MATRIX) */}
      {tab === "ranking" && (
        <div style={{ display: "grid", gap: "1.25rem" }}>
          {/* Paired Bootstrap 95% CI Forest Plot */}
          <div className="og-panel" style={{ padding: "1.75rem", display: "grid", gap: "1.25rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: "0.5rem" }}>
              <div>
                <div className="og-eyebrow">Paired Cluster Bootstrap 95% CIs (2,000 resamples)</div>
                <h3 style={{ margin: "0.3rem 0 0", fontSize: "1.45rem" }}>Δ nDCG@10 across 912–914 repo-family clusters</h3>
              </div>
              <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>Filled dot = CI strictly &gt; 0 · Hollow = crosses 0</span>
            </div>

            <div style={{ display: "grid", gap: "0.7rem" }}>
              {metrics.forest_cis.map((c) => {
                const leftPct = Math.max(0, ciToPct(c.low));
                const rightPct = Math.min(100, ciToPct(c.high));
                const midPct = ciToPct(c.diff);
                const zeroPct = ciToPct(0);
                return (
                  <div
                    key={c.id}
                    className="og-forest-row"
                    style={{
                      display: "grid",
                      gridTemplateColumns: "minmax(180px, 240px) minmax(0, 1fr) 170px",
                      gap: "1rem",
                      alignItems: "center",
                    }}
                  >
                    <span className="font-mono" style={{ fontSize: "0.76rem", color: "var(--text-secondary)" }}>
                      {c.label}
                    </span>
                    <div style={{ position: "relative", height: "22px" }}>
                      {/* Zero vertical line */}
                      <div
                        style={{
                          position: "absolute",
                          left: `${zeroPct}%`,
                          top: 0,
                          bottom: 0,
                          width: "1px",
                          background: "var(--border-control)",
                        }}
                      />
                      {/* Horizontal rail */}
                      <div style={{ position: "absolute", left: 0, right: 0, top: "50%", height: "1px", background: "var(--border)" }} />
                      {/* CI bar */}
                      <div
                        style={{
                          position: "absolute",
                          left: `${leftPct}%`,
                          width: `${Math.max(1, rightPct - leftPct)}%`,
                          top: "calc(50% - 1.5px)",
                          height: "3px",
                          borderRadius: "999px",
                          background: c.sig ? "var(--accent)" : "var(--text-muted)",
                        }}
                      />
                      {/* Point estimate dot */}
                      <div
                        style={{
                          position: "absolute",
                          left: `calc(${midPct}% - 5px)`,
                          top: "calc(50% - 5px)",
                          width: "10px",
                          height: "10px",
                          borderRadius: "999px",
                          background: c.sig ? "var(--accent)" : "var(--surface)",
                          border: `2px solid ${c.sig ? "var(--accent)" : "var(--text-muted)"}`,
                        }}
                      />
                    </div>
                    <span className="font-mono" style={{ fontSize: "0.73rem", textAlign: "right", color: c.sig ? "var(--text)" : "var(--text-muted)", whiteSpace: "nowrap" }}>
                      {c.diff >= 0 ? "+" : ""}{c.diff.toFixed(4)} [{c.low >= 0 ? "+" : ""}{c.low.toFixed(4)}, {c.high >= 0 ? "+" : ""}{c.high.toFixed(4)}]
                    </span>
                  </div>
                );
              })}
              {/* Exact coordinate-aligned axis ticks */}
              <div className="og-forest-row" style={{ display: "grid", gridTemplateColumns: "minmax(180px, 240px) minmax(0, 1fr) 170px", gap: "1rem" }}>
                <span />
                <div className="font-mono" style={{ position: "relative", height: "16px", fontSize: "0.68rem", color: "var(--text-muted)" }}>
                  {[
                    { v: -0.01, t: "−0.01" },
                    { v: 0, t: "0.00" },
                    { v: 0.02, t: "+0.02" },
                    { v: 0.04, t: "+0.04" },
                    { v: 0.06, t: "+0.06" },
                    { v: 0.08, t: "+0.08" },
                  ].map((tk) => (
                    <span
                      key={tk.v}
                      style={{
                        position: "absolute",
                        left: `${ciToPct(tk.v)}%`,
                        transform: tk.v === -0.01 ? "translateX(0)" : tk.v === 0.08 ? "translateX(-100%)" : "translateX(-50%)",
                        whiteSpace: "nowrap",
                      }}
                    >
                      {tk.t}
                    </span>
                  ))}
                </div>
                <span />
              </div>
            </div>
            <p style={{ margin: 0, fontSize: "0.78rem", color: "var(--text-muted)" }}>
              *Inference-time diagnostic ablations from Phase 6 R0 (not retrained controls). Native <code>compact_gnn − lgb_tuned</code> crosses 0 by <code>0.0001</code> under single seed 42; <code>R1</code> fusion tied standalone <code>compact_gnn</code> and was not promoted.
            </p>
          </div>

          {/* 8-Language Grouped Chart */}
          <div className="og-panel" style={{ padding: "1.75rem", display: "grid", gap: "1.2rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: "0.5rem" }}>
              <div>
                <div className="og-eyebrow">Cross-Language Generalization (n = 1,890 succeeded)</div>
                <h3 style={{ margin: "0.3rem 0 0", fontSize: "1.4rem" }}>nDCG@10 across all 8 languages</h3>
              </div>
              <div className="font-mono" style={{ display: "flex", gap: "1rem", fontSize: "0.72rem", color: "var(--text-muted)" }}>
                <span><i style={{ display: "inline-block", width: 8, height: 8, borderRadius: 2, background: "var(--border-strong)", marginRight: 5 }} />C1</span>
                <span><i style={{ display: "inline-block", width: 8, height: 8, borderRadius: 2, background: "var(--cool)", marginRight: 5 }} />lgb_tuned</span>
                <span><i style={{ display: "inline-block", width: 8, height: 8, borderRadius: 2, background: "var(--accent)", marginRight: 5 }} />compact_gnn</span>
              </div>
            </div>
            <div style={{ display: "grid", gap: "0.9rem" }}>
              {metrics.language_slices.map((ls) => (
                <div key={ls.language} style={{ display: "grid", gridTemplateColumns: "145px minmax(0, 1fr) 56px", gap: "0.85rem", alignItems: "center" }}>
                  <div>
                    <div style={{ fontSize: "0.84rem", fontWeight: 500, lineHeight: 1.15 }}>{ls.language}</div>
                    <div className="font-mono" style={{ fontSize: "0.68rem", color: "var(--text-muted)" }}>n = {ls.n}</div>
                  </div>
                  <div style={{ display: "grid", gap: "3px" }}>
                    {[
                      { v: ls.c1, bg: "var(--border-strong)" },
                      { v: ls.lgb_tuned, bg: "var(--cool)" },
                      { v: ls.compact_gnn, bg: "var(--accent)" },
                    ].map((b, i) => (
                      <div key={i} style={{ height: "6px", borderRadius: "999px", background: "var(--surface-sunk)", overflow: "hidden" }}>
                        <div style={{ width: `${(b.v / 0.8) * 100}%`, height: "100%", borderRadius: "999px", background: b.bg }} />
                      </div>
                    ))}
                  </div>
                  <span className="font-mono" style={{ fontSize: "0.78rem", textAlign: "right", fontWeight: 500 }}>
                    {ls.compact_gnn.toFixed(3)}
                  </span>
                </div>
              ))}
            </div>
          </div>

          {/* Full Model Matrix */}
          <div className="og-panel" style={{ padding: "1.4rem", overflowX: "auto" }}>
            <table className="og-table">
              <thead>
                <tr>
                  <th>System</th>
                  <th>Deps</th>
                  <th className="num">nDCG@10</th>
                  <th className="num">MRR</th>
                  <th className="num">Hit@1</th>
                  <th className="num">Hit@3</th>
                  <th className="num">Hit@5</th>
                  <th className="num">Hit@10</th>
                  <th className="num">Any-Gold</th>
                  <th className="num">All-Gold</th>
                </tr>
              </thead>
              <tbody>
                {metrics.ranking_matrix.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <strong style={{ fontWeight: r.id === "compact_gnn" ? 600 : 500 }}>{r.label}</strong>
                      <span className="font-mono" style={{ fontSize: "0.7rem", color: "var(--text-muted)", marginLeft: "0.5rem" }}>{r.size_note}</span>
                    </td>
                    <td className="font-mono" style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>{r.dep}</td>
                    <td className="num font-mono" style={{ color: r.id === "compact_gnn" ? "var(--accent-text)" : "var(--text)", fontWeight: r.id === "compact_gnn" ? 600 : 400 }}>{r.ndcg10.toFixed(4)}</td>
                    <td className="num font-mono">{r.mrr.toFixed(4)}</td>
                    <td className="num font-mono">{r.hit1.toFixed(4)}</td>
                    <td className="num font-mono">{r.hit3.toFixed(4)}</td>
                    <td className="num font-mono">{r.hit5.toFixed(4)}</td>
                    <td className="num font-mono">{r.hit10.toFixed(4)}</td>
                    <td className="num font-mono">{r.any_gold.toFixed(4)}</td>
                    <td className="num font-mono">{r.all_gold.toFixed(4)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* TAB 3: CAUSAL ABLATIONS & RUNTIME */}
      {tab === "ablations" && (
        <div style={{ display: "grid", gap: "1.25rem", gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))" }}>
          <div className="og-panel" style={{ padding: "1.7rem", display: "grid", gap: "1.1rem" }}>
            <div>
              <div className="og-eyebrow">Phase 6 R0 · Inference-Time Controls</div>
              <h3 style={{ margin: "0.35rem 0 0", fontSize: "1.4rem" }}>Why typed edges matter (nDCG@10)</h3>
            </div>
            <div style={{ display: "grid", gap: "0.75rem" }}>
              {metrics.ablation_bars.map((a) => {
                const bg =
                  a.kind === "primary"
                    ? "var(--accent)"
                    : a.kind === "neutral"
                      ? "var(--cool)"
                      : a.kind === "ablation"
                        ? "var(--warn-text)"
                        : "var(--border-strong)";
                const pct = ((a.ndcg10 - 0.52) / (0.63 - 0.52)) * 100;
                return (
                  <div key={a.id} style={{ display: "grid", gap: "0.24rem" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.82rem", gap: "0.5rem" }}>
                      <span>{a.label}</span>
                      <span className="font-mono" style={{ fontWeight: 500 }}>{a.ndcg10.toFixed(4)}</span>
                    </div>
                    <div style={{ height: "10px", borderRadius: "999px", background: "var(--surface-sunk)", overflow: "hidden" }}>
                      <div style={{ width: `${Math.max(5, Math.min(100, pct))}%`, height: "100%", borderRadius: "999px", background: bg }} />
                    </div>
                  </div>
                );
              })}
            </div>
            <p style={{ margin: "0.35rem 0 0", fontSize: "0.78rem", color: "var(--text-muted)" }}>
              Axis zoomed to <code>0.52–0.63</code> for visibility. *Inference-time ablations only; retrained 3-seed Gate G3 remains <code>PENDING_GPU_TRAINING</code> (<code>python scripts/run_phase06_r0_r1.py --all --device cuda</code>).
            </p>
          </div>

          <div className="og-panel" style={{ padding: "1.7rem", display: "grid", gap: "1.25rem", alignContent: "start" }}>
            <div>
              <div className="og-eyebrow">Phase 6 P0 · Pure-NumPy Runtime</div>
              <h3 style={{ margin: "0.35rem 0 0", fontSize: "1.4rem" }}>Zero PyTorch on default read path</h3>
            </div>

            <div style={{ display: "grid", gap: "1rem" }}>
              {[
                { label: "Cold model init", before: "1,113.52 ms", after: "10.54 ms", pct: (10.54 / 1113.52) * 100, badge: "105.6× faster" },
                { label: "Steady RSS (MCP server)", before: "831.3 MiB*", after: "115.04 MiB", pct: (115.04 / 831.3) * 100, badge: "−86.2% RAM" },
              ].map((m) => (
                <div key={m.label} className="og-panel-subtle" style={{ padding: "1.05rem", display: "grid", gap: "0.55rem" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <span style={{ fontWeight: 500, fontSize: "0.9rem" }}>{m.label}</span>
                    <span className="og-badge og-badge-ok">{m.badge}</span>
                  </div>
                  <div style={{ display: "grid", gridTemplateColumns: "82px minmax(0,1fr) 82px", gap: "0.6rem", alignItems: "center", fontSize: "0.75rem" }} className="font-mono">
                    <span style={{ color: "var(--text-muted)" }}>PyTorch</span>
                    <div style={{ height: "10px", borderRadius: "999px", background: "var(--border-strong)" }} />
                    <span style={{ textAlign: "right" }}>{m.before}</span>
                  </div>
                  <div style={{ display: "grid", gridTemplateColumns: "82px minmax(0,1fr) 82px", gap: "0.6rem", alignItems: "center", fontSize: "0.75rem" }} className="font-mono">
                    <span style={{ color: "var(--accent-text)" }}>NumPy</span>
                    <div style={{ height: "10px", borderRadius: "999px", background: "var(--surface-sunk)", overflow: "hidden" }}>
                      <div style={{ width: `${Math.max(3, m.pct)}%`, height: "100%", borderRadius: "999px", background: "var(--accent)" }} />
                    </div>
                    <span style={{ textAlign: "right", color: "var(--accent-text)", fontWeight: 600 }}>{m.after}</span>
                  </div>
                </div>
              ))}
            </div>

            <div style={{ display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: "0.85rem", paddingTop: "0.3rem" }}>
              <div>
                <div className="og-stat-value" style={{ fontSize: "1.9rem" }}>2.44e-6</div>
                <div className="font-mono" style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>max diff vs PyTorch (1,951 val)</div>
              </div>
              <div>
                <div className="og-stat-value" style={{ fontSize: "1.9rem" }}>8.58 ms</div>
                <div className="font-mono" style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>warm locate_bug median</div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* TAB 4: SCALE & CORPUS */}
      {tab === "scale" && (
        <div style={{ display: "grid", gap: "1.25rem" }}>
          <div className="og-panel" style={{ padding: "1.7rem", display: "grid", gap: "1.15rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: "0.5rem" }}>
              <div>
                <div className="og-eyebrow">Phase 6 &amp; 7 Systems Performance</div>
                <h3 style={{ margin: "0.3rem 0 0", fontSize: "1.45rem" }}>Before vs after engineering optimizations</h3>
              </div>
              <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>poly10k: 0 → 5,000 trusted call edges</span>
            </div>
            <div style={{ overflowX: "auto" }}>
              <table className="og-table">
                <thead>
                  <tr>
                    <th>Workload</th>
                    <th>Mechanism</th>
                    <th className="num">Before</th>
                    <th className="num">After</th>
                    <th className="num">Speedup</th>
                  </tr>
                </thead>
                <tbody>
                  {metrics.systems_perf.map((s) => (
                    <tr key={s.id}>
                      <td style={{ fontWeight: 500 }}>{s.label}</td>
                      <td style={{ color: "var(--text-muted)", fontSize: "0.82rem" }}>{s.note}</td>
                      <td className="num font-mono" style={{ color: "var(--text-muted)" }}>{s.before.toLocaleString()} {s.unit}</td>
                      <td className="num font-mono" style={{ fontWeight: 600 }}>{s.after.toLocaleString()} {s.unit}</td>
                      <td className="num"><span className="og-badge og-badge-ok">{s.speedup}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div style={{ display: "grid", gap: "1.25rem", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))" }}>
            <div className="og-panel" style={{ padding: "1.6rem", display: "grid", gap: "0.95rem" }}>
              <div>
                <div className="og-eyebrow">OntoGraph-20K v1.1 (Private)</div>
                <h3 style={{ margin: "0.3rem 0 0", fontSize: "1.35rem" }}>17,068 isolated pre-fix graphs</h3>
              </div>
              <div style={{ display: "grid", gap: "0.75rem" }}>
                {metrics.dataset_splits.map((ds) => (
                  <div key={ds.split} style={{ display: "grid", gap: "0.25rem" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.84rem" }}>
                      <span><strong>{ds.split}</strong> ({ds.failed} failed scored 0.0)</span>
                      <span className="font-mono">{ds.succeeded.toLocaleString()} / {ds.eligible.toLocaleString()} ({ds.pct}%)</span>
                    </div>
                    <div style={{ height: "10px", borderRadius: "999px", background: "var(--surface-sunk)", overflow: "hidden" }}>
                      <div style={{ width: `${ds.pct}%`, height: "100%", borderRadius: "999px", background: ds.split === "Held-Out Test" ? "var(--accent)" : "var(--text)" }} />
                    </div>
                  </div>
                ))}
              </div>
              <p style={{ margin: 0, fontSize: "0.78rem", color: "var(--text-muted)" }}>
                Zero overlap across repo, owner, family, commit, statement hash, and patch hash. SHA256SUMS verified.
              </p>
            </div>

            <div className="og-panel" style={{ padding: "1.6rem", display: "grid", gap: "0.7rem", alignContent: "start" }}>
              <div>
                <div className="og-eyebrow">Explicit Limitations</div>
                <h3 style={{ margin: "0.3rem 0 0", fontSize: "1.35rem" }}>Honest scope boundaries</h3>
              </div>
              <ul style={{ margin: 0, paddingLeft: "1.1rem", display: "grid", gap: "0.45rem", fontSize: "0.84rem", color: "var(--text-secondary)" }}>
                <li>Frozen Phase 3 models use single <code>seed=42</code>; retrained multi-seed Gate G3 awaits GPU execution.</li>
                <li><code>R1</code> fusion (<code>0.35·gnn + 0.65·lgb</code>) tied standalone <code>compact_gnn</code> and was not promoted.</li>
                <li>Final <code>bed55b4</code> unseen A/B runs use <code>n=1</code> repeat/task (2 tasks per repo).</li>
                <li>Linux local verified; macOS CI, native Windows NTFS parity, and remote OAuth remain unverified.</li>
              </ul>
            </div>
          </div>
        </div>
      )}

      <style>{`
        @media (max-width: 720px) {
          .og-forest-row {
            grid-template-columns: minmax(0, 1fr) !important;
            gap: 0.3rem !important;
          }
        }
      `}</style>
    </div>
  );
}
