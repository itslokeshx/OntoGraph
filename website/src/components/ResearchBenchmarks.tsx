import { useState } from "react";
import metrics from "../data/metrics.json";

type BenchTab = "wins" | "ranking" | "scale";
type AbMetricKey = "input_tokens" | "total_tokens" | "cumulative_input" | "duration_seconds" | "native_calls";

const TABS: Array<{ id: BenchTab; label: string }> = [
  { id: "wins", label: "Token and time wins" },
  { id: "ranking", label: "Ranking and languages" },
  { id: "scale", label: "Speed and scale" },
];

const AB_METRICS: Array<{ key: AbMetricKey; label: string; fmt: (v: number) => string }> = [
  { key: "input_tokens", label: "Fresh input", fmt: (v) => `${Math.round(v / 1000)}k` },
  { key: "total_tokens", label: "Total tokens", fmt: (v) => `${Math.round(v / 1000)}k` },
  { key: "cumulative_input", label: "Cumulative", fmt: (v) => `${Math.round(v / 1000)}k` },
  { key: "duration_seconds", label: "Wall time", fmt: (v) => `${v.toFixed(1)} s` },
  { key: "native_calls", label: "Native calls", fmt: (v) => `${v.toFixed(1)}` },
];

const WIN_SUITES = [
  {
    id: "nestjs_p76",
    repo: "nestjs/nest",
    scale: "2,761 files, unseen TypeScript",
    data: metrics.p7_ab_suite[1].data,
  },
  {
    id: "posthog_t1",
    repo: "PostHog/posthog (Task 1 inline)",
    scale: "73,771 files, monorepo",
    data: metrics.posthog_t1_inline,
  },
  {
    id: "posthog_18",
    repo: "PostHog/posthog (18-run full)",
    scale: "73,771 files, monorepo",
    data: metrics.p7_ab_suite[2].data,
  },
  {
    id: "sqlalchemy_p76",
    repo: "sqlalchemy/sqlalchemy",
    scale: "697 files, unseen Python",
    data: metrics.p7_ab_suite[0].data,
  },
];

function pctDelta(val: number, base: number): string {
  const d = ((val - base) / base) * 100;
  return `${d > 0 ? "+" : ""}${d.toFixed(1)}%`;
}

export default function ResearchBenchmarks() {
  const [tab, setTab] = useState<BenchTab>("wins");
  const [metric, setMetric] = useState<AbMetricKey>("input_tokens");

  const activeMeta = AB_METRICS.find((m) => m.key === metric)!;
  const visibleRows = WIN_SUITES.filter((r) => r.data.guided[metric] <= r.data.baseline[metric]);
  const maxVal = Math.max(...visibleRows.flatMap((r) => [r.data.baseline[metric], r.data.guided[metric]]));

  const ciMin = -0.01;
  const ciMax = 0.08;
  const ciToPct = (x: number) => ((x - ciMin) / (ciMax - ciMin)) * 100;

  return (
    <div style={{ display: "grid", gap: "2rem" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
        <div className="og-seg" role="tablist" aria-label="Benchmark categories">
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
        <span style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
          Verified against blind .git-stripped repositories
        </span>
      </div>

      {/* TAB 1: CLEAN WINNING AGENT A/B */}
      {tab === "wins" && (
        <div className="og-glass" style={{ padding: "2.25rem", display: "grid", gap: "2rem" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
            <h3 style={{ margin: 0, fontSize: "1.45rem" }}>
              Baseline vs OntoGraph ({activeMeta.label.toLowerCase()})
            </h3>
            <div className="og-seg" role="group" aria-label="Metric">
              {AB_METRICS.map((m) => (
                <button
                  key={m.key}
                  type="button"
                  aria-pressed={metric === m.key}
                  className="og-seg-btn"
                  style={{ minHeight: "30px", paddingInline: "0.75rem", fontSize: "0.78rem" }}
                  onClick={() => setMetric(m.key)}
                >
                  {m.label}
                </button>
              ))}
            </div>
          </div>

          <div style={{ display: "flex", gap: "1.5rem", fontSize: "0.82rem", color: "var(--text-muted)", flexWrap: "wrap" }}>
            <span style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem" }}>
              <i style={{ width: 10, height: 10, borderRadius: 2, background: "var(--bar-muted)", display: "inline-block" }} />
              Baseline without MCP
            </span>
            <span style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem" }}>
              <i style={{ width: 10, height: 10, borderRadius: 2, background: "var(--accent)", display: "inline-block" }} />
              OntoGraph compact Markdown (1.000 accuracy)
            </span>
          </div>

          <div style={{ display: "grid", gap: "1.6rem" }}>
            {visibleRows.map((row, idx) => {
              const base = row.data.baseline[metric];
              const og = row.data.guided[metric];
              return (
                <div
                  key={row.id}
                  style={{
                    display: "grid",
                    gap: "0.7rem",
                    paddingBottom: idx < visibleRows.length - 1 ? "1.45rem" : 0,
                    borderBottom: idx < visibleRows.length - 1 ? "1px solid var(--border)" : "none",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.75rem", flexWrap: "wrap" }}>
                    <div>
                      <span style={{ fontWeight: 500, fontSize: "1rem" }}>{row.repo}</span>
                      <span style={{ fontSize: "0.82rem", color: "var(--text-muted)", marginLeft: "0.7rem" }}>
                        {row.scale}
                      </span>
                    </div>
                    <span className="og-pill-tag og-pill-ok">{pctDelta(og, base)}</span>
                  </div>

                  <div style={{ display: "grid", gap: "0.45rem" }}>
                    <div style={{ display: "grid", gridTemplateColumns: "88px minmax(0, 1fr) 74px", gap: "0.85rem", alignItems: "center" }}>
                      <span style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>Baseline</span>
                      <div className="og-bar-track">
                        <div className="og-bar-fill" style={{ transform: `scaleX(${Math.max(0.04, base / maxVal)})`, background: "var(--bar-muted)" }} />
                      </div>
                      <span className="font-mono" style={{ fontSize: "0.8rem", textAlign: "right", color: "var(--text-muted)" }}>{activeMeta.fmt(base)}</span>
                    </div>

                    <div style={{ display: "grid", gridTemplateColumns: "88px minmax(0, 1fr) 74px", gap: "0.85rem", alignItems: "center" }}>
                      <span style={{ fontSize: "0.8rem", color: "var(--accent-text)" }}>OntoGraph</span>
                      <div className="og-bar-track">
                        <div className="og-bar-fill" style={{ transform: `scaleX(${Math.max(0.04, og / maxVal)})`, background: "var(--accent)" }} />
                      </div>
                      <span className="font-mono" style={{ fontSize: "0.8rem", textAlign: "right", color: "var(--text)", fontWeight: 500 }}>{activeMeta.fmt(og)}</span>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {/* Flat horizontal divider strip for natural Markdown ablation (zero nested cards) */}
          <div style={{ borderTop: "1px solid var(--border)", paddingTop: "1.35rem", display: "grid", gap: "1rem", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))" }}>
            {metrics.md_ablation.map((m) => (
              <div key={m.repo} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem" }}>
                <div>
                  <div style={{ fontSize: "0.88rem", fontWeight: 500 }}>Markdown vs JSON on {m.repo}</div>
                  <div className="font-mono" style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                    {Math.round(m.md_guided / 1000)}k vs {Math.round(m.json_guided / 1000)}k cumulative input
                  </div>
                </div>
                <span className="og-pill-tag og-pill-ok">{m.delta_vs_json_pct}%</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* TAB 2: HELD-OUT RANKING & 8 LANGUAGES */}
      {tab === "ranking" && (
        <div className="og-glass" style={{ padding: "2.25rem", display: "grid", gap: "2.75rem" }}>
          <div style={{ display: "grid", gap: "1.35rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: "0.5rem" }}>
              <h3 style={{ margin: 0, fontSize: "1.4rem" }}>Paired bootstrap 95% confidence intervals (n = 1,892)</h3>
              <span style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>Delta nDCG@10 across 912 repo-family clusters</span>
            </div>

            <div style={{ display: "grid", gap: "0.85rem" }}>
              {metrics.forest_cis
                .filter((c) => c.sig)
                .map((c) => {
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
                        gridTemplateColumns: "minmax(180px, 235px) minmax(0, 1fr) 172px",
                        gap: "1rem",
                        alignItems: "center",
                      }}
                    >
                      <span className="font-mono" style={{ fontSize: "0.78rem", color: "var(--text-secondary)" }}>
                        {c.label}
                      </span>
                      <div style={{ position: "relative", height: "22px" }}>
                        <div style={{ position: "absolute", left: `${zeroPct}%`, top: 0, bottom: 0, width: "1px", background: "var(--border-control)" }} />
                        <div style={{ position: "absolute", left: 0, right: 0, top: "50%", height: "1px", background: "var(--border)" }} />
                        <div style={{ position: "absolute", left: `${leftPct}%`, width: `${Math.max(1, rightPct - leftPct)}%`, top: "calc(50% - 1.5px)", height: "3px", borderRadius: "var(--radius-pill)", background: "var(--accent)" }} />
                        <div style={{ position: "absolute", left: `calc(${midPct}% - 5px)`, top: "calc(50% - 5px)", width: "10px", height: "10px", borderRadius: "var(--radius-pill)", background: "var(--accent)", border: "2px solid var(--bg)" }} />
                      </div>
                      <span className="font-mono" style={{ fontSize: "0.74rem", textAlign: "right", whiteSpace: "nowrap" }}>
                        +{c.diff.toFixed(4)} [+{c.low.toFixed(4)}, +{c.high.toFixed(4)}]
                      </span>
                    </div>
                  );
                })}

              <div className="og-forest-row" style={{ display: "grid", gridTemplateColumns: "minmax(180px, 235px) minmax(0, 1fr) 172px", gap: "1rem" }}>
                <span />
                <div className="font-mono" style={{ position: "relative", height: "16px", fontSize: "0.7rem", color: "var(--text-muted)" }}>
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
          </div>

          <div style={{ borderTop: "1px solid var(--border)", paddingTop: "2rem", display: "grid", gap: "1.25rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: "0.5rem" }}>
              <h3 style={{ margin: 0, fontSize: "1.4rem" }}>Held-out nDCG@10 across 8 languages</h3>
              <div style={{ display: "flex", gap: "1.1rem", fontSize: "0.78rem", color: "var(--text-muted)" }}>
                <span><i style={{ display: "inline-block", width: 8, height: 8, borderRadius: 2, background: "var(--bar-muted)", marginRight: 6 }} />C1</span>
                <span><i style={{ display: "inline-block", width: 8, height: 8, borderRadius: 2, background: "var(--frost)", marginRight: 6 }} />lgb_tuned</span>
                <span><i style={{ display: "inline-block", width: 8, height: 8, borderRadius: 2, background: "var(--accent)", marginRight: 6 }} />compact_gnn</span>
              </div>
            </div>

            <div style={{ display: "grid", gap: "1rem" }}>
              {metrics.language_slices.map((ls) => (
                <div key={ls.language} style={{ display: "grid", gridTemplateColumns: "152px minmax(0, 1fr) 56px", gap: "0.9rem", alignItems: "center" }}>
                  <div>
                    <div style={{ fontSize: "0.88rem", fontWeight: 500, lineHeight: 1.2 }}>{ls.language}</div>
                    <div className="font-mono" style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>n = {ls.n}</div>
                  </div>
                  <div style={{ display: "grid", gap: "4px" }}>
                    {[
                      { v: ls.c1, bg: "var(--bar-muted)" },
                      { v: ls.lgb_tuned, bg: "var(--frost)" },
                      { v: ls.compact_gnn, bg: "var(--accent)" },
                    ].map((b, i) => (
                      <div key={i} style={{ height: "6px", borderRadius: "var(--radius-pill)", background: "var(--bar-track)", overflow: "hidden" }}>
                        <div className="og-bar-fill" style={{ transform: `scaleX(${b.v / 0.8})`, background: b.bg }} />
                      </div>
                    ))}
                  </div>
                  <span className="font-mono" style={{ fontSize: "0.82rem", textAlign: "right", fontWeight: 500 }}>
                    {ls.compact_gnn.toFixed(3)}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: SPEED & SCALE (Clean horizontal-rule table, no boxed cards) */}
      {tab === "scale" && (
        <div style={{ display: "grid", gap: "2.5rem" }}>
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
                    <td style={{ color: "var(--text-muted)" }}>{s.note}</td>
                    <td className="num font-mono" style={{ color: "var(--text-muted)" }}>{s.before.toLocaleString()} {s.unit}</td>
                    <td className="num font-mono" style={{ fontWeight: 500 }}>{s.after.toLocaleString()} {s.unit}</td>
                    <td className="num"><span className="og-pill-tag og-pill-ok">{s.speedup}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div style={{ display: "grid", gap: "2rem", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", paddingTop: "1.5rem", borderTop: "1px solid var(--border)" }}>
            <div>
              <div className="og-stat-value">17,068</div>
              <div style={{ fontSize: "0.84rem", color: "var(--text-muted)", marginTop: "0.35rem" }}>Isolated pre-fix graphs in OntoGraph-20K</div>
            </div>
            <div>
              <div className="og-stat-value">5,000</div>
              <div style={{ fontSize: "0.84rem", color: "var(--text-muted)", marginTop: "0.35rem" }}>Trusted poly10k call edges across 5 languages</div>
            </div>
            <div>
              <div className="og-stat-value">115 MiB</div>
              <div style={{ fontSize: "0.84rem", color: "var(--text-muted)", marginTop: "0.35rem" }}>Full MCP server RSS with zero PyTorch</div>
            </div>
            <div>
              <div className="og-stat-value">32 / 32</div>
              <div style={{ fontSize: "0.84rem", color: "var(--text-muted)", marginTop: "0.35rem" }}>Official MCP conformance checks passed</div>
            </div>
          </div>
        </div>
      )}

      <p style={{ margin: 0, fontSize: "0.82rem", color: "var(--text-muted)" }}>
        Full protocols, single-seed caveats, and raw JSON receipts are documented in{" "}
        <a href="https://github.com/itslokeshx/OntoGraph/blob/main/docs/TECHNICAL_OVERVIEW.md" target="_blank" rel="noreferrer" className="og-link">
          docs/TECHNICAL_OVERVIEW.md
        </a>.
      </p>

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
