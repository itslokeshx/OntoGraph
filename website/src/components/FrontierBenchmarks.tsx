import { useState } from "react";
import { motion, useReducedMotion } from "motion/react";

type ScaleId = "small" | "medium" | "huge" | "all";
type HugeMode = "inline" | "full18";

interface MetricRow {
  id: string;
  label: string;
  unit: string;
  withoutVal: number;
  withVal: number;
  withoutText: string;
  withText: string;
  deltaText: string;
  improved: boolean;
  lowerIsBetter: boolean;
  note?: string;
}

interface ScaleBenchmark {
  id: Exclude<ScaleId, "all">;
  label: string;
  filesLabel: string;
  repo: string;
  stack: string;
  split: string;
  commit: string;
  runs: string;
  correctnessWith: string;
  correctnessWithout: string;
  headlineStat: string;
  headlineCaption: string;
  metrics: MetricRow[];
  footnote: string;
}

const SMALL_DATA: ScaleBenchmark = {
  id: "small",
  label: "Small",
  filesLabel: "697 files",
  repo: "sqlalchemy/sqlalchemy",
  stack: "Python",
  split: "Unseen holdout",
  commit: "bed55b4",
  runs: "6 / 6 runs OK (n=1 × 2 tasks)",
  correctnessWith: "100%",
  correctnessWithout: "100%",
  headlineStat: "-14.3%",
  headlineCaption: "fresh input tokens · -10.5% wall time · 100% accuracy",
  metrics: [
    {
      id: "fresh",
      label: "Fresh input tokens",
      unit: "tokens",
      withoutVal: 31912,
      withVal: 27355,
      withoutText: "31,912",
      withText: "27,355",
      deltaText: "-14.3%",
      improved: true,
      lowerIsBetter: true,
    },
    {
      id: "cumul",
      label: "Cumulative input (in + cache)",
      unit: "tokens",
      withoutVal: 89935,
      withVal: 93569,
      withoutText: "89,935",
      withText: "93,569",
      deltaText: "+4.0%",
      improved: false,
      lowerIsBetter: true,
      note: "Total in+out: -14.8% (32,203 vs 37,793); Task 1 unguided cumul: -22.2%",
    },
    {
      id: "speed",
      label: "End-to-end wall time",
      unit: "seconds",
      withoutVal: 31.2,
      withVal: 27.9,
      withoutText: "31.2 s",
      withText: "27.9 s",
      deltaText: "-10.5%",
      improved: true,
      lowerIsBetter: true,
    },
    {
      id: "native",
      label: "Native shell / read calls",
      unit: "calls",
      withoutVal: 6.0,
      withVal: 5.0,
      withoutText: "6.0",
      withText: "5.0",
      deltaText: "-16.7%",
      improved: true,
      lowerIsBetter: true,
    },
  ],
  footnote:
    "Unseen Python codebase (697 files, .git-stripped). Assisted runs include 1 lazy agy schema read turn; eager MCP hosts inject the 2.1 KB compact schema at Turn 0.",
};

const MEDIUM_DATA: ScaleBenchmark = {
  id: "medium",
  label: "Medium",
  filesLabel: "2,761 files",
  repo: "nestjs/nest",
  stack: "TypeScript",
  split: "Unseen holdout",
  commit: "bed55b4",
  runs: "6 / 6 runs OK (n=1 × 2 tasks)",
  correctnessWith: "100%",
  correctnessWithout: "100%",
  headlineStat: "-37.0%",
  headlineCaption: "cumulative input tokens · -27.4% wall time · 100% accuracy",
  metrics: [
    {
      id: "fresh",
      label: "Fresh input tokens",
      unit: "tokens",
      withoutVal: 37702,
      withVal: 30729,
      withoutText: "37,702",
      withText: "30,729",
      deltaText: "-18.5%",
      improved: true,
      lowerIsBetter: true,
    },
    {
      id: "cumul",
      label: "Cumulative input (in + cache)",
      unit: "tokens",
      withoutVal: 182054,
      withVal: 114656,
      withoutText: "182,054",
      withText: "114,656",
      deltaText: "-37.0%",
      improved: true,
      lowerIsBetter: true,
      note: "Unguided arm also won: -15.7% cumulative, -32.7% wall time, 100% Call-1 adoption",
    },
    {
      id: "speed",
      label: "End-to-end wall time",
      unit: "seconds",
      withoutVal: 51.7,
      withVal: 37.5,
      withoutText: "51.7 s",
      withText: "37.5 s",
      deltaText: "-27.4%",
      improved: true,
      lowerIsBetter: true,
    },
    {
      id: "native",
      label: "Native shell / read calls",
      unit: "calls",
      withoutVal: 18.0,
      withVal: 10.0,
      withoutText: "18.0",
      withText: "10.0",
      deltaText: "-44.4%",
      improved: true,
      lowerIsBetter: true,
    },
  ],
  footnote:
    "Unseen TypeScript monorepo (2,761 files, .git-stripped). Both guided (-37.0% cumulative) and unguided (-15.7% cumulative, -32.7% faster) outperformed baseline at 1.000 accuracy.",
};

const HUGE_INLINE: ScaleBenchmark = {
  id: "huge",
  label: "Huge",
  filesLabel: "73,771 files",
  repo: "PostHog/posthog",
  stack: "Python + TypeScript",
  split: "Phase 7.6 inline check (Task 1)",
  commit: "53cf37e",
  runs: "2 / 2 runs OK (Task 1 zero-spill)",
  correctnessWith: "100%",
  correctnessWithout: "100%",
  headlineStat: "-45.7%",
  headlineCaption: "cumulative input · -32.0% fresh · -31.7% wall time",
  metrics: [
    {
      id: "fresh",
      label: "Fresh input tokens",
      unit: "tokens",
      withoutVal: 63333,
      withVal: 43094,
      withoutText: "63,333",
      withText: "43,094",
      deltaText: "-32.0%",
      improved: true,
      lowerIsBetter: true,
    },
    {
      id: "cumul",
      label: "Cumulative input (in + cache)",
      unit: "tokens",
      withoutVal: 256987,
      withVal: 139466,
      withoutText: "256,987",
      withText: "139,466",
      deltaText: "-45.7%",
      improved: true,
      lowerIsBetter: true,
    },
    {
      id: "speed",
      label: "End-to-end wall time",
      unit: "seconds",
      withoutVal: 42.6,
      withVal: 29.1,
      withoutText: "42.6 s",
      withText: "29.1 s",
      deltaText: "-31.7%",
      improved: true,
      lowerIsBetter: true,
    },
    {
      id: "native",
      label: "Native shell / read calls",
      unit: "calls",
      withoutVal: 7.0,
      withVal: 2.0,
      withoutText: "7.0",
      withText: "2.0",
      deltaText: "-71.4%",
      improved: true,
      lowerIsBetter: true,
    },
  ],
  footnote:
    "73,771-file polyglot monorepo (.git-stripped). Phase 7.6 1-shot inline Markdown verification (Task 1, 2/2 runs). Toggle '18-run full suite' to inspect the complete 3-task multi-repeat run.",
};

const HUGE_FULL18: ScaleBenchmark = {
  id: "huge",
  label: "Huge",
  filesLabel: "73,771 files",
  repo: "PostHog/posthog",
  stack: "Python + TypeScript",
  split: "18-run full suite (3 tasks × 2 repeats)",
  commit: "28e51a8",
  runs: "18 / 18 runs OK (3 arms)",
  correctnessWith: "100%",
  correctnessWithout: "99.0%",
  headlineStat: "-24.0%",
  headlineCaption: "fresh input · -56.1% native calls · 100% vs 99.0% accuracy",
  metrics: [
    {
      id: "fresh",
      label: "Fresh input tokens",
      unit: "tokens",
      withoutVal: 46735,
      withVal: 35532,
      withoutText: "46,735",
      withText: "35,532",
      deltaText: "-24.0%",
      improved: true,
      lowerIsBetter: true,
    },
    {
      id: "cumul",
      label: "Cumulative input (in + cache)",
      unit: "tokens",
      withoutVal: 252669,
      withVal: 241468,
      withoutText: "252,669",
      withText: "241,468",
      deltaText: "-4.4%",
      improved: true,
      lowerIsBetter: true,
      note: "Unguided median cumulative: -10.7% with 100% Call-1 adoption",
    },
    {
      id: "speed",
      label: "End-to-end wall time",
      unit: "seconds",
      withoutVal: 44.2,
      withVal: 46.2,
      withoutText: "44.2 s",
      withText: "46.2 s",
      deltaText: "+4.5%",
      improved: false,
      lowerIsBetter: true,
      note: "Unguided arm finished faster than baseline at 42.4 s (-4.1%)",
    },
    {
      id: "native",
      label: "Native shell / read calls",
      unit: "calls",
      withoutVal: 11.0,
      withVal: 4.8,
      withoutText: "11.0",
      withText: "4.8",
      deltaText: "-56.1%",
      improved: true,
      lowerIsBetter: true,
    },
  ],
  footnote:
    "Full 18-run 3-task × 2-repeat A/B benchmark on 73,771-file PostHog prior to the <=9.8 KiB inline spill cap. Accuracy rose from 99.0% (baseline) to 100% (both assisted arms).",
};

const TABS: Array<{ id: ScaleId; label: string; sub: string }> = [
  { id: "medium", label: "Medium", sub: "2,761 files" },
  { id: "small", label: "Small", sub: "697 files" },
  { id: "huge", label: "Huge", sub: "73,771 files" },
  { id: "all", label: "All 3 scales", sub: "Side-by-side" },
];

export default function FrontierBenchmarks() {
  const [scale, setScale] = useState<ScaleId>("medium");
  const [hugeMode, setHugeMode] = useState<HugeMode>("inline");
  const reduced = useReducedMotion();

  const hugeData = hugeMode === "inline" ? HUGE_INLINE : HUGE_FULL18;
  const active: ScaleBenchmark =
    scale === "small" ? SMALL_DATA : scale === "huge" ? hugeData : MEDIUM_DATA;

  const allScales = [SMALL_DATA, MEDIUM_DATA, hugeData];

  return (
    <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "1.35rem" }}>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "1rem",
          flexWrap: "wrap",
        }}
      >
        <div className="og-seg" role="tablist" aria-label="Repository scale benchmark selector">
          {TABS.map((t) => {
            const selected = scale === t.id;
            return (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={selected}
                onClick={() => setScale(t.id)}
                className="og-seg-btn"
                style={{
                  position: "relative",
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "0.45rem",
                  background: selected ? "var(--btn-primary-bg)" : "transparent",
                  color: selected ? "var(--btn-primary-fg)" : "var(--text-muted)",
                }}
              >
                <span>{t.label}</span>
                <span
                  className="font-mono"
                  style={{
                    fontSize: "0.72rem",
                    opacity: selected ? 0.72 : 0.65,
                  }}
                >
                  {t.sub}
                </span>
              </button>
            );
          })}
        </div>

        {(scale === "huge" || scale === "all") && (
          <div className="og-seg" role="group" aria-label="PostHog benchmark split">
            <button
              type="button"
              aria-pressed={hugeMode === "inline"}
              onClick={() => setHugeMode("inline")}
              className="og-seg-btn"
              style={{ fontSize: "0.76rem", minHeight: "30px", paddingInline: "0.75rem" }}
            >
              75K Inline (53cf37e)
            </button>
            <button
              type="button"
              aria-pressed={hugeMode === "full18"}
              onClick={() => setHugeMode("full18")}
              className="og-seg-btn"
              style={{ fontSize: "0.76rem", minHeight: "30px", paddingInline: "0.75rem" }}
            >
              75K 18-Run Suite (28e51a8)
            </button>
          </div>
        )}
      </div>

      {scale !== "all" ? (
        <div
          className="og-glass"
          style={{
            padding: "clamp(1.35rem, 3.2vw, 2.25rem)",
            display: "grid",
            gridTemplateColumns: "minmax(0, 1fr)",
            gap: "1.75rem",
          }}
        >
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "flex-end",
              gap: "1.25rem",
              flexWrap: "wrap",
              paddingBottom: "1.25rem",
              borderBottom: "1px solid var(--border)",
            }}
          >
            <div style={{ display: "grid", gap: "0.35rem", minWidth: 0 }}>
              <div style={{ display: "flex", alignItems: "center", gap: "0.55rem", flexWrap: "wrap" }}>
                <h3 className="font-mono" style={{ margin: 0, fontSize: "1.08rem", fontWeight: 500 }}>
                  {active.repo}
                </h3>
                <span className="og-chip">{active.filesLabel}</span>
                <span className="og-chip">{active.stack}</span>
                <span className="og-chip og-chip-structure">{active.split}</span>
              </div>
              <p className="font-mono" style={{ margin: 0, fontSize: "0.76rem", color: "var(--text-muted)" }}>
                Commit {active.commit} · {active.runs} · Pure-NumPy compact_gnn · compact Markdown
              </p>
            </div>

            <div style={{ display: "flex", alignItems: "center", gap: "1.25rem", flexWrap: "wrap" }}>
              <div style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem", fontSize: "0.8rem", color: "var(--text-muted)" }}>
                <span style={{ width: "10px", height: "10px", borderRadius: "2px", background: "rgba(247, 248, 250, 0.28)" }} />
                Without OntoGraph
              </div>
              <div style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem", fontSize: "0.8rem", color: "var(--text)" }}>
                <span
                  style={{
                    width: "10px",
                    height: "10px",
                    borderRadius: "2px",
                    background: "linear-gradient(90deg, var(--signal), var(--amber))",
                  }}
                />
                With OntoGraph
              </div>
            </div>
          </div>

          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(175px, 1fr))",
              gap: "1rem",
            }}
          >
            {[
              { label: "Fresh input", value: active.metrics[0].deltaText, sub: `${active.metrics[0].withText} vs ${active.metrics[0].withoutText}`, hot: active.metrics[0].improved },
              { label: "Cumulative input", value: active.metrics[1].deltaText, sub: `${active.metrics[1].withText} vs ${active.metrics[1].withoutText}`, hot: active.metrics[1].improved },
              { label: "Speed (wall time)", value: active.metrics[2].deltaText, sub: `${active.metrics[2].withText} vs ${active.metrics[2].withoutText}`, hot: active.metrics[2].improved },
              { label: "Task correctness", value: active.correctnessWith, sub: `Baseline ${active.correctnessWithout} · 0 regressions`, hot: true },
            ].map((kpi) => (
              <div
                key={kpi.label}
                style={{
                  padding: "0.95rem 1.05rem",
                  borderRadius: "var(--radius-md)",
                  background: "var(--surface-sunk)",
                  border: "1px solid var(--border)",
                  display: "grid",
                  gap: "0.28rem",
                  minWidth: 0,
                }}
              >
                <span style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>{kpi.label}</span>
                <span
                  className="font-mono"
                  style={{
                    fontSize: "clamp(1.45rem, 2.3vw, 1.85rem)",
                    fontWeight: 500,
                    letterSpacing: "-0.03em",
                    color: kpi.hot ? "var(--text)" : "var(--text-secondary)",
                    fontVariantNumeric: "tabular-nums",
                  }}
                >
                  {kpi.value}
                </span>
                <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-dim)" }}>
                  {kpi.sub}
                </span>
              </div>
            ))}
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "1.25rem" }}>
            {active.metrics.map((m) => {
              const maxV = Math.max(m.withoutVal, m.withVal) * 1.04;
              const withoutPct = Math.max(4, (m.withoutVal / maxV) * 100);
              const withPct = Math.max(4, (m.withVal / maxV) * 100);
              return (
                <div
                  key={`${active.id}-${hugeMode}-${m.id}`}
                  style={{
                    display: "grid",
                    gridTemplateColumns: "minmax(0, 1fr)",
                    gap: "0.52rem",
                    paddingBottom: "1rem",
                    borderBottom: "1px solid var(--border)",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.75rem", flexWrap: "wrap" }}>
                    <span style={{ fontSize: "0.9rem", fontWeight: 500, color: "var(--text)" }}>{m.label}</span>
                    <span
                      className={m.improved ? "og-chip og-chip-signal font-mono" : "og-chip font-mono"}
                      style={{ fontSize: "0.75rem" }}
                    >
                      {m.deltaText}
                    </span>
                  </div>

                  <div style={{ display: "grid", gap: "0.42rem" }}>
                    <div style={{ display: "grid", gridTemplateColumns: "130px minmax(0, 1fr) 78px", alignItems: "center", gap: "0.75rem" }}>
                      <span style={{ fontSize: "0.76rem", color: "var(--text-dim)" }}>Without</span>
                      <div style={{ height: "10px", borderRadius: "999px", background: "var(--bar-track)", overflow: "hidden" }}>
                        <motion.div
                          initial={reduced ? { width: `${withoutPct}%` } : { width: 0 }}
                          animate={{ width: `${withoutPct}%` }}
                          transition={{ duration: 0.65, ease: [0.22, 1, 0.36, 1] }}
                          style={{
                            height: "100%",
                            borderRadius: "999px",
                            background: "rgba(247, 248, 250, 0.26)",
                          }}
                        />
                      </div>
                      <span className="font-mono" style={{ fontSize: "0.78rem", color: "var(--text-muted)", textAlign: "right" }}>
                        {m.withoutText}
                      </span>
                    </div>

                    <div style={{ display: "grid", gridTemplateColumns: "130px minmax(0, 1fr) 78px", alignItems: "center", gap: "0.75rem" }}>
                      <span style={{ fontSize: "0.76rem", color: "var(--text-secondary)", fontWeight: 500 }}>With OntoGraph</span>
                      <div style={{ height: "10px", borderRadius: "999px", background: "var(--bar-track)", overflow: "hidden" }}>
                        <motion.div
                          initial={reduced ? { width: `${withPct}%` } : { width: 0 }}
                          animate={{ width: `${withPct}%` }}
                          transition={{ duration: 0.75, delay: 0.06, ease: [0.22, 1, 0.36, 1] }}
                          style={{
                            height: "100%",
                            borderRadius: "999px",
                            background: m.improved
                              ? "linear-gradient(90deg, var(--signal) 0%, var(--amber) 100%)"
                              : "linear-gradient(90deg, var(--structure) 0%, #c6e2ff 100%)",
                            boxShadow: m.improved ? "0 0 18px rgba(255, 93, 46, 0.35)" : "none",
                          }}
                        />
                      </div>
                      <span className="font-mono" style={{ fontSize: "0.8rem", color: "var(--text)", fontWeight: 500, textAlign: "right" }}>
                        {m.withText}
                      </span>
                    </div>
                  </div>

                  {m.note && (
                    <p style={{ margin: "0.15rem 0 0", fontSize: "0.76rem", color: "var(--text-muted)" }}>
                      {m.note}
                    </p>
                  )}
                </div>
              );
            })}
          </div>

          <p style={{ margin: 0, fontSize: "0.78rem", color: "var(--text-muted)", lineHeight: 1.55 }}>
            {active.footnote}
          </p>
        </div>
      ) : (
        <div
          className="og-glass"
          style={{
            padding: "clamp(1.35rem, 3.2vw, 2.25rem)",
            display: "grid",
            gridTemplateColumns: "minmax(0, 1fr)",
            gap: "1.5rem",
          }}
        >
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: "1.25rem" }}>
            {allScales.map((sc) => (
              <div
                key={`${sc.id}-${sc.commit}`}
                style={{
                  padding: "1.25rem",
                  borderRadius: "var(--radius-lg)",
                  background: "var(--surface-sunk)",
                  border: "1px solid var(--border)",
                  display: "grid",
                  gap: "1rem",
                  alignContent: "start",
                  minWidth: 0,
                }}
              >
                <div style={{ display: "grid", gap: "0.25rem" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
                    <span style={{ fontWeight: 600, fontSize: "0.95rem" }}>{sc.label}</span>
                    <span className="og-chip font-mono">{sc.filesLabel}</span>
                  </div>
                  <span className="font-mono" style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                    {sc.repo} · {sc.stack}
                  </span>
                </div>

                <div style={{ display: "grid", gap: "0.75rem" }}>
                  {sc.metrics.slice(0, 3).map((m) => {
                    const maxV = Math.max(m.withoutVal, m.withVal);
                    const w0 = (m.withoutVal / maxV) * 100;
                    const w1 = (m.withVal / maxV) * 100;
                    return (
                      <div key={m.id} style={{ display: "grid", gap: "0.28rem" }}>
                        <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.76rem" }}>
                          <span style={{ color: "var(--text-muted)" }}>{m.label}</span>
                          <span className="font-mono" style={{ color: m.improved ? "var(--signal-text)" : "var(--structure-text)" }}>
                            {m.deltaText}
                          </span>
                        </div>
                        <div style={{ display: "grid", gap: "0.2rem" }}>
                          <div style={{ height: "6px", borderRadius: "999px", background: "var(--bar-track)", overflow: "hidden" }}>
                            <div style={{ width: `${w0}%`, height: "100%", background: "rgba(247,248,250,0.26)", borderRadius: "999px" }} />
                          </div>
                          <div style={{ height: "6px", borderRadius: "999px", background: "var(--bar-track)", overflow: "hidden" }}>
                            <motion.div
                              initial={reduced ? { width: `${w1}%` } : { width: 0 }}
                              animate={{ width: `${w1}%` }}
                              transition={{ duration: 0.65, ease: [0.22, 1, 0.36, 1] }}
                              style={{
                                height: "100%",
                                borderRadius: "999px",
                                background: m.improved
                                  ? "linear-gradient(90deg, var(--signal), var(--amber))"
                                  : "var(--structure)",
                              }}
                            />
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>

                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    paddingTop: "0.75rem",
                    borderTop: "1px solid var(--border)",
                    fontSize: "0.78rem",
                  }}
                >
                  <span style={{ color: "var(--text-muted)" }}>Correctness</span>
                  <span className="font-mono" style={{ color: "var(--text)", fontWeight: 500 }}>
                    {sc.correctnessWith} ({sc.commit})
                  </span>
                </div>
              </div>
            ))}
          </div>

          <p style={{ margin: 0, fontSize: "0.78rem", color: "var(--text-muted)" }}>
            Headless agy A/B harness (gemini-helium-medium, .git-stripped repos, Pure-NumPy compact_gnn, compact 3-tool Markdown). Full receipts live in reports/phase07_universal/phase07_final_report.md.
          </p>
        </div>
      )}
    </div>
  );
}
