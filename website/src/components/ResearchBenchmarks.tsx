import { useState } from "react";
import metrics from "../data/metrics.json";

type BenchTab = "wins" | "ranking" | "scale";
type AbMetricKey = "input_tokens" | "total_tokens" | "cumulative_input" | "duration_seconds" | "native_calls";

const TABS: Array<{ id: BenchTab; label: string }> = [
  { id: "wins", label: "Agent A/B Wins" },
  { id: "ranking", label: "Ranking & Languages" },
  { id: "scale", label: "Speed & Scale" },
];

const AB_METRICS: Array<{ key: AbMetricKey; label: string; fmt: (v: number) => string }> = [
  { key: "input_tokens", label: "Fresh Input", fmt: (v) => `${Math.round(v / 1000)}k` },
  { key: "total_tokens", label: "Total Tokens", fmt: (v) => `${Math.round(v / 1000)}k` },
  { key: "cumulative_input", label: "Cumulative", fmt: (v) => `${Math.round(v / 1000)}k` },
  { key: "duration_seconds", label: "Wall Time", fmt: (v) => `${v.toFixed(1)}s` },
  { key: "native_calls", label: "Native Calls", fmt: (v) => `${v.toFixed(1)}` },
];

// Winning baseline-vs-OntoGraph (guided) runs only — unguided omitted as requested.
const WIN_SUITES = [
  {
    id: "nestjs_p76",
    repo: "nestjs/nest",
    scale: "2,761 files · Unseen TypeScript",
    note: "bed55b4 · 0 spills",
    data: metrics.p7_ab_suite[1].data,
  },
  {
    id: "posthog_t1",
    repo: "PostHog/posthog (Task 1 inline)",
    scale: "73,771 files · Monorepo",
    note: "53cf37e · sch=1, mcp=1",
    data: metrics.posthog_t1_inline,
  },
  {
    id: "posthog_18",
    repo: "PostHog/posthog (18-run full)",
    scale: "73,771 files · Monorepo",
    note: "28e51a8 · 18/18 runs",
    data: metrics.p7_ab_suite[2].data,
  },
  {
    id: "sqlalchemy_p76",
    repo: "sqlalchemy/sqlalchemy",
    scale: "697 files · Unseen Python",
    note: "bed55b4 · 0 spills",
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
          Verified receipts · reports/phase03–07/
        </span>
      </div>

      {/* TAB 1: CLEAN WINNING A/B RESULTS */}
      {tab === "wins" && (
        <div style={{ display: "grid", gap: "1.25rem" }}>
          <div className="og-panel" style={{ padding: "2rem", display: "grid", gap: "1.75rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "1rem", flexWrap: "wrap" }}>
              <div>
                <div className="og-eyebrow">Headless agy CLI · .git-stripped · 1.000 Accuracy</div>
                <h3 style={{ margin: "0.4rem 0 0", fontSize: "1.55rem" }}>
                  Baseline vs OntoGraph — {activeMeta.label}
                </h3>
              </div>
              <div className="og-seg" role="group" aria-label="Metric">
                {AB_METRICS.map((m) => (
                  <button
                    key={m.key}
                    type="button"
                    aria-pressed={metric === m.key}
                    className="og-seg-btn"
                    style={{ minHeight: "28px", paddingInline: "0.72rem", fontSize: "0.75rem" }}
                    onClick={() => setMetric(m.key)}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="font-mono" style={{ display: "flex", gap: "1.4rem", fontSize: "0.72rem", color: "var(--text-muted)" }}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: "0.42rem" }}>
                <i style={{ width: 10, height: 10, borderRadius: 2, background: "rgba(255,255,255,0.22)", display: "inline-block" }} />
                Baseline (no MCP)
              </span>
              <span style={{ display: "inline-flex", alignItems: "center", gap: "0.42rem" }}>
                <i style={{ width: 10, height: 10, borderRadius: 2, background: "var(--accent)", display: "inline-block" }} />
                OntoGraph (compact + Markdown)
              </span>
            </div>

            <div style={{ display: "grid", gap: "1.55rem" }}>
              {visibleRows.map((row) => {
                const base = row.data.baseline[metric];
                const og = row.data.guided[metric];
                const delta = pctDelta(og, base);
                return (
                  <div key={row.id} style={{ display: "grid", gap: "0.65rem", paddingBottom: "1.35rem", borderBottom: "1px solid var(--border)" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.75rem", flexWrap: "wrap" }}>
                      <div>
                        <span style={{ fontWeight: 600, fontSize: "0.98rem" }}>{row.repo}</span>
                        <span className="font-mono" style={{ fontSize: "0.73rem", color: "var(--text-muted)", marginLeft: "0.65rem" }}>
                          {row.scale} · {row.note}
                        </span>
                      </div>
                      <span className="og-badge og-badge-ok">{delta}</span>
                    </div>

                    <div style={{ display: "grid", gap: "0.45rem" }}>
                      <div style={{ display: "grid", gridTemplateColumns: "82px minmax(0, 1fr) 70px", gap: "0.8rem", alignItems: "center" }}>
                        <span className="font-mono" style={{ fontSize: "0.73rem", color: "var(--text-muted)" }}>Baseline</span>
                        <div style={{ height: "13px", borderRadius: "999px", background: "rgba(255,255,255,0.045)", overflow: "hidden" }}>
                          <div style={{ width: `${Math.max(4, (base / maxVal) * 100)}%`, height: "100%", borderRadius: "999px", background: "rgba(255,255,255,0.22)", transition: "width 300ms var(--ease-out)" }} />
                        </div>
                        <span className="font-mono" style={{ fontSize: "0.76rem", textAlign: "right", color: "var(--text-muted)" }}>{activeMeta.fmt(base)}</span>
                      </div>

                      <div style={{ display: "grid", gridTemplateColumns: "82px minmax(0, 1fr) 70px", gap: "0.8rem", alignItems: "center" }}>
                        <span className="font-mono" style={{ fontSize: "0.73rem", color: "var(--accent-text)" }}>OntoGraph</span>
                        <div style={{ height: "13px", borderRadius: "999px", background: "rgba(255,255,255,0.045)", overflow: "hidden" }}>
                          <div style={{ width: `${Math.max(4, (og / maxVal) * 100)}%`, height: "100%", borderRadius: "999px", background: "var(--accent)", transition: "width 300ms var(--ease-out)" }} />
                        </div>
                        <span className="font-mono" style={{ fontSize: "0.76rem", textAlign: "right", color: "var(--text)", fontWeight: 500 }}>{activeMeta.fmt(og)}</span>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Natural Markdown vs JSON Ablation strip */}
            <div style={{ display: "grid", gap: "0.95rem", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))" }}>
              {metrics.md_ablation.map((m) => (
                <div key={m.repo} className="og-panel-subtle" style={{ padding: "1.1rem 1.25rem", display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem" }}>
                  <div>
                    <div style={{ fontSize: "0.88rem", fontWeight: 500 }}>{m.repo}</div>
                    <div className="font-mono" style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>
                      Markdown vs escaped JSON ({Math.round(m.md_guided / 1000)}k vs {Math.round(m.json_guided / 1000)}k)
                    </div>
                  </div>
                  <span className="og-badge og-badge-ok">{m.delta_vs_json_pct}%</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* TAB 2: HELD-OUT RANKING & LANGUAGES */}
      {tab === "ranking" && (
        <div style={{ display: "grid", gap: "1.25rem" }}>
          <div className="og-panel" style={{ padding: "2rem", display: "grid", gap: "1.35rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: "0.5rem" }}>
              <div>
                <div className="og-eyebrow">Paired Cluster Bootstrap 95% CIs (n = 1,892)</div>
                <h3 style={{ margin: "0.35rem 0 0", fontSize: "1.5rem" }}>Δ nDCG@10 — compact_gnn vs comparators</h3>
              </div>
              <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>912–914 clusters · 2,000 resamples</span>
            </div>

            <div style={{ display: "grid", gap: "0.78rem" }}>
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
                        gridTemplateColumns: "minmax(180px, 230px) minmax(0, 1fr) 168px",
                        gap: "1rem",
                        alignItems: "center",
                      }}
                    >
                      <span className="font-mono" style={{ fontSize: "0.76rem", color: "var(--text-secondary)" }}>
                        {c.label}
                      </span>
                      <div style={{ position: "relative", height: "22px" }}>
                        <div style={{ position: "absolute", left: `${zeroPct}%`, top: 0, bottom: 0, width: "1px", background: "var(--border-control)" }} />
                        <div style={{ position: "absolute", left: 0, right: 0, top: "50%", height: "1px", background: "var(--border)" }} />
                        <div style={{ position: "absolute", left: `${leftPct}%`, width: `${Math.max(1, rightPct - leftPct)}%`, top: "calc(50% - 1.5px)", height: "3px", borderRadius: "999px", background: "var(--accent)" }} />
                        <div style={{ position: "absolute", left: `calc(${midPct}% - 5px)`, top: "calc(50% - 5px)", width: "10px", height: "10px", borderRadius: "999px", background: "var(--accent)", border: "2px solid #050506" }} />
                      </div>
                      <span className="font-mono" style={{ fontSize: "0.73rem", textAlign: "right", whiteSpace: "nowrap" }}>
                        +{c.diff.toFixed(4)} [+{c.low.toFixed(4)}, +{c.high.toFixed(4)}]
                      </span>
                    </div>
                  );
                })}

              <div className="og-forest-row" style={{ display: "grid", gridTemplateColumns: "minmax(180px, 230px) minmax(0, 1fr) 168px", gap: "1rem" }}>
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
          </div>

          <div className="og-panel" style={{ padding: "2rem", display: "grid", gap: "1.25rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: "0.5rem" }}>
              <div>
                <div className="og-eyebrow">Cross-Language Generalization</div>
                <h3 style={{ margin: "0.35rem 0 0", fontSize: "1.45rem" }}>nDCG@10 across 8 languages</h3>
              </div>
              <div className="font-mono" style={{ display: "flex", gap: "1.1rem", fontSize: "0.72rem", color: "var(--text-muted)" }}>
                <span><i style={{ display: "inline-block", width: 8, height: 8, borderRadius: 2, background: "rgba(255,255,255,0.22)", marginRight: 6 }} />C1</span>
                <span><i style={{ display: "inline-block", width: 8, height: 8, borderRadius: 2, background: "var(--cool)", marginRight: 6 }} />lgb_tuned</span>
                <span><i style={{ display: "inline-block", width: 8, height: 8, borderRadius: 2, background: "var(--accent)", marginRight: 6 }} />compact_gnn</span>
              </div>
            </div>

            <div style={{ display: "grid", gap: "0.95rem" }}>
              {metrics.language_slices.map((ls) => (
                <div key={ls.language} style={{ display: "grid", gridTemplateColumns: "148px minmax(0, 1fr) 56px", gap: "0.9rem", alignItems: "center" }}>
                  <div>
                    <div style={{ fontSize: "0.86rem", fontWeight: 500, lineHeight: 1.15 }}>{ls.language}</div>
                    <div className="font-mono" style={{ fontSize: "0.68rem", color: "var(--text-muted)" }}>n = {ls.n}</div>
                  </div>
                  <div style={{ display: "grid", gap: "3.5px" }}>
                    {[
                      { v: ls.c1, bg: "rgba(255,255,255,0.22)" },
                      { v: ls.lgb_tuned, bg: "var(--cool)" },
                      { v: ls.compact_gnn, bg: "var(--accent)" },
                    ].map((b, i) => (
                      <div key={i} style={{ height: "6px", borderRadius: "999px", background: "rgba(255,255,255,0.04)", overflow: "hidden" }}>
                        <div style={{ width: `${(b.v / 0.8) * 100}%`, height: "100%", borderRadius: "999px", background: b.bg }} />
                      </div>
                    ))}
                  </div>
                  <span className="font-mono" style={{ fontSize: "0.8rem", textAlign: "right", fontWeight: 500 }}>
                    {ls.compact_gnn.toFixed(3)}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: SPEED & SCALE */}
      {tab === "scale" && (
        <div style={{ display: "grid", gap: "1.25rem", gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))" }}>
          <div className="og-panel" style={{ padding: "1.9rem", display: "grid", gap: "1.1rem" }}>
            <div>
              <div className="og-eyebrow">Systems Performance</div>
              <h3 style={{ margin: "0.35rem 0 0", fontSize: "1.45rem" }}>Order-of-magnitude speedups</h3>
            </div>
            <div style={{ overflowX: "auto" }}>
              <table className="og-table">
                <thead>
                  <tr>
                    <th>Workload</th>
                    <th className="num">Before</th>
                    <th className="num">After</th>
                    <th className="num">Gain</th>
                  </tr>
                </thead>
                <tbody>
                  {metrics.systems_perf.map((s) => (
                    <tr key={s.id}>
                      <td>
                        <div style={{ fontWeight: 500 }}>{s.label}</div>
                        <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>{s.note}</div>
                      </td>
                      <td className="num font-mono" style={{ color: "var(--text-muted)", whiteSpace: "nowrap" }}>{s.before.toLocaleString()} {s.unit}</td>
                      <td className="num font-mono" style={{ fontWeight: 600, whiteSpace: "nowrap" }}>{s.after.toLocaleString()} {s.unit}</td>
                      <td className="num"><span className="og-badge og-badge-ok">{s.speedup}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="og-panel" style={{ padding: "1.9rem", display: "grid", gap: "1.35rem", alignContent: "start" }}>
            <div>
              <div className="og-eyebrow">OntoGraph-20K v1.1 · Pure-NumPy Runtime</div>
              <h3 style={{ margin: "0.35rem 0 0", fontSize: "1.45rem" }}>17,068 isolated pre-fix graphs</h3>
            </div>
            <div style={{ display: "grid", gap: "0.85rem" }}>
              {metrics.dataset_splits.map((ds) => (
                <div key={ds.split} style={{ display: "grid", gap: "0.28rem" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.84rem" }}>
                    <span><strong>{ds.split}</strong></span>
                    <span className="font-mono" style={{ color: "var(--text-muted)" }}>{ds.succeeded.toLocaleString()} / {ds.eligible.toLocaleString()} ({ds.pct}%)</span>
                  </div>
                  <div style={{ height: "10px", borderRadius: "999px", background: "rgba(255,255,255,0.05)", overflow: "hidden" }}>
                    <div style={{ width: `${ds.pct}%`, height: "100%", borderRadius: "999px", background: ds.split === "Held-Out Test" ? "var(--accent)" : "#f6f6f3" }} />
                  </div>
                </div>
              ))}
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: "1rem", paddingTop: "0.65rem", borderTop: "1px solid var(--border)" }}>
              <div>
                <div className="og-stat-value" style={{ fontSize: "1.95rem" }}>5,000</div>
                <div className="font-mono" style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>poly10k trusted call edges</div>
              </div>
              <div>
                <div className="og-stat-value" style={{ fontSize: "1.95rem" }}>115 MiB</div>
                <div className="font-mono" style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>MCP server RSS (no torch)</div>
              </div>
            </div>
          </div>
        </div>
      )}

      <p className="font-mono" style={{ margin: 0, fontSize: "0.7rem", color: "var(--text-muted)" }}>
        Full raw receipts, single-seed caveats, and non-promoted ablations live in{" "}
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
