import { useState } from "react";
import { motion, useReducedMotion } from "motion/react";

type ScaleId = "small" | "medium" | "huge" | "all";
type MetricKey = "fresh" | "cumul" | "speed" | "native";

interface MetricRow {
  id: MetricKey;
  label: string;
  shortLabel: string;
  withoutVal: number;
  withVal: number;
  withoutText: string;
  withText: string;
  deltaText: string;
  improved: boolean;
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
  runs: "6 / 6 runs OK",
  correctnessWith: "100%",
  correctnessWithout: "100%",
  metrics: [
    {
      id: "fresh",
      label: "Fresh input tokens",
      shortLabel: "Fresh input",
      withoutVal: 31912,
      withVal: 27355,
      withoutText: "31.9k",
      withText: "27.4k",
      deltaText: "-14.3%",
      improved: true,
    },
    {
      id: "cumul",
      label: "Cumulative input",
      shortLabel: "Cumulative",
      withoutVal: 89935,
      withVal: 93569,
      withoutText: "89.9k",
      withText: "93.6k",
      deltaText: "+4.0%",
      improved: false,
    },
    {
      id: "speed",
      label: "Wall time (speed)",
      shortLabel: "Wall time",
      withoutVal: 31.2,
      withVal: 27.9,
      withoutText: "31.2s",
      withText: "27.9s",
      deltaText: "-10.5%",
      improved: true,
    },
    {
      id: "native",
      label: "Native tool calls",
      shortLabel: "Native calls",
      withoutVal: 6.0,
      withVal: 5.0,
      withoutText: "6.0",
      withText: "5.0",
      deltaText: "-16.7%",
      improved: true,
    },
  ],
  footnote:
    "Unseen Python codebase (697 files, .git-stripped, n=1 × 2 tasks per arm). Total in+out tokens dropped 14.8% (32,203 vs 37,793).",
};

const MEDIUM_DATA: ScaleBenchmark = {
  id: "medium",
  label: "Medium",
  filesLabel: "2,761 files",
  repo: "nestjs/nest",
  stack: "TypeScript",
  split: "Unseen holdout",
  commit: "bed55b4",
  runs: "6 / 6 runs OK",
  correctnessWith: "100%",
  correctnessWithout: "100%",
  metrics: [
    {
      id: "fresh",
      label: "Fresh input tokens",
      shortLabel: "Fresh input",
      withoutVal: 37702,
      withVal: 30729,
      withoutText: "37.7k",
      withText: "30.7k",
      deltaText: "-18.5%",
      improved: true,
    },
    {
      id: "cumul",
      label: "Cumulative input",
      shortLabel: "Cumulative",
      withoutVal: 182054,
      withVal: 114656,
      withoutText: "182.1k",
      withText: "114.7k",
      deltaText: "-37.0%",
      improved: true,
    },
    {
      id: "speed",
      label: "Wall time (speed)",
      shortLabel: "Wall time",
      withoutVal: 51.7,
      withVal: 37.5,
      withoutText: "51.7s",
      withText: "37.5s",
      deltaText: "-27.4%",
      improved: true,
    },
    {
      id: "native",
      label: "Native tool calls",
      shortLabel: "Native calls",
      withoutVal: 18.0,
      withVal: 10.0,
      withoutText: "18.0",
      withText: "10.0",
      deltaText: "-44.4%",
      improved: true,
    },
  ],
  footnote:
    "Unseen TypeScript monorepo (2,761 files, .git-stripped, n=1 × 2 tasks per arm). Guided arm shown; unguided arm also improved cumulative input by 15.7% and speed by 32.7%.",
};

const HUGE_INLINE: ScaleBenchmark = {
  id: "huge",
  label: "Huge",
  filesLabel: "73,771 files",
  repo: "PostHog/posthog",
  stack: "Python + TypeScript",
  split: "Phase 7.6 inline (Task 1)",
  commit: "53cf37e",
  runs: "2 / 2 runs OK",
  correctnessWith: "100%",
  correctnessWithout: "100%",
  metrics: [
    {
      id: "fresh",
      label: "Fresh input tokens",
      shortLabel: "Fresh input",
      withoutVal: 63333,
      withVal: 43094,
      withoutText: "63.3k",
      withText: "43.1k",
      deltaText: "-32.0%",
      improved: true,
    },
    {
      id: "cumul",
      label: "Cumulative input",
      shortLabel: "Cumulative",
      withoutVal: 256987,
      withVal: 139466,
      withoutText: "257.0k",
      withText: "139.5k",
      deltaText: "-45.7%",
      improved: true,
    },
    {
      id: "speed",
      label: "Wall time (speed)",
      shortLabel: "Wall time",
      withoutVal: 42.6,
      withVal: 29.1,
      withoutText: "42.6s",
      withText: "29.1s",
      deltaText: "-31.7%",
      improved: true,
    },
    {
      id: "native",
      label: "Native tool calls",
      shortLabel: "Native calls",
      withoutVal: 7.0,
      withVal: 2.0,
      withoutText: "7.0",
      withText: "2.0",
      deltaText: "-71.4%",
      improved: true,
    },
  ],
  footnote:
    "73,771-file polyglot monorepo (.git-stripped). Phase 7.6 zero-spill inline verification (Task 1, 2/2 runs at 100% accuracy).",
};

const TABS: Array<{ id: ScaleId; label: string; sub: string }> = [
  { id: "medium", label: "Medium", sub: "2,761 files" },
  { id: "small", label: "Small", sub: "697 files" },
  { id: "huge", label: "Huge", sub: "73,771 files" },
  { id: "all", label: "All 3 scales", sub: "Compare" },
];

const METRIC_BTNS: Array<{ id: MetricKey; label: string }> = [
  { id: "cumul", label: "Cumulative input" },
  { id: "fresh", label: "Fresh input" },
  { id: "speed", label: "Wall time" },
  { id: "native", label: "Native calls" },
];

export default function FrontierBenchmarks() {
  const [scale, setScale] = useState<ScaleId>("medium");
  const [allMetric, setAllMetric] = useState<MetricKey>("cumul");
  const [hoverId, setHoverId] = useState<string | null>(null);
  const reduced = useReducedMotion();

  const active: ScaleBenchmark =
    scale === "small" ? SMALL_DATA : scale === "huge" ? HUGE_INLINE : MEDIUM_DATA;

  const allScales = [SMALL_DATA, MEDIUM_DATA, HUGE_INLINE];
  const plotH = 240;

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
                onClick={() => {
                  setScale(t.id);
                  setHoverId(null);
                }}
                className="og-seg-btn"
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "0.45rem",
                  background: selected ? "var(--btn-primary-bg)" : "transparent",
                  color: selected ? "var(--btn-primary-fg)" : "var(--text-muted)",
                }}
              >
                <span>{t.label}</span>
                <span className="font-mono" style={{ fontSize: "0.72rem", opacity: selected ? 0.72 : 0.65 }}>
                  {t.sub}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      <div
        className="og-glass"
        style={{
          padding: "clamp(1.4rem, 3.2vw, 2.35rem)",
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
            paddingBottom: "1.15rem",
            borderBottom: "1px solid var(--border)",
          }}
        >
          {scale !== "all" ? (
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
                Commit {active.commit} · {active.runs} · Lower bar = fewer tokens / faster run
              </p>
            </div>
          ) : (
            <div style={{ display: "flex", alignItems: "center", gap: "0.6rem", flexWrap: "wrap" }}>
              <span style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>Metric:</span>
              <div className="og-seg" role="tablist" aria-label="All-scale metric comparison">
                {METRIC_BTNS.map((mb) => (
                  <button
                    key={mb.id}
                    type="button"
                    role="tab"
                    aria-selected={allMetric === mb.id}
                    onClick={() => setAllMetric(mb.id)}
                    className="og-seg-btn"
                    style={{ fontSize: "0.76rem", minHeight: "30px", paddingInline: "0.75rem" }}
                  >
                    {mb.label}
                  </button>
                ))}
              </div>
            </div>
          )}

          <div style={{ display: "flex", alignItems: "center", gap: "1.25rem", flexWrap: "wrap" }}>
            <div style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem", fontSize: "0.8rem", color: "var(--text-muted)" }}>
              <span style={{ width: "10px", height: "10px", borderRadius: "2px", background: "rgba(186, 214, 255, 0.30)" }} />
              Without OntoGraph
            </div>
            <div style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem", fontSize: "0.8rem", color: "var(--text)" }}>
              <span
                style={{
                  width: "10px",
                  height: "10px",
                  borderRadius: "2px",
                  background: "linear-gradient(180deg, var(--amber), var(--signal))",
                }}
              />
              With OntoGraph
            </div>
          </div>
        </div>

        {scale !== "all" ? (
          <>
            <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "0.85rem" }}>
              <div style={{ position: "relative" }}>
                <div
                  aria-hidden="true"
                  style={{
                    position: "absolute",
                    left: 0,
                    right: 0,
                    top: "2.65rem",
                    height: `${plotH}px`,
                    display: "flex",
                    flexDirection: "column",
                    justifyContent: "space-between",
                    pointerEvents: "none",
                  }}
                >
                  {["100%", "75%", "50%", "25%", "0%"].map((tick, tIdx) => (
                    <div
                      key={tick}
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: "0.5rem",
                        width: "100%",
                      }}
                    >
                      <span
                        className="font-mono hidden sm:inline"
                        style={{
                          fontSize: "0.66rem",
                          color: "var(--text-dim)",
                          width: "34px",
                          textAlign: "right",
                          flexShrink: 0,
                          transform: "translateY(-1px)",
                        }}
                      >
                        {tick}
                      </span>
                      <div
                        style={{
                          flex: 1,
                          borderTop: tIdx === 4 ? "1px solid var(--border-strong)" : "1px dashed rgba(186, 214, 255, 0.08)",
                        }}
                      />
                    </div>
                  ))}
                </div>

                <div
                  className="og-bench-cols"
                  style={{
                    position: "relative",
                    zIndex: 1,
                    paddingLeft: "42px",
                    display: "grid",
                    gridTemplateColumns: "repeat(4, minmax(0, 1fr))",
                    gap: "clamp(0.85rem, 2.4vw, 2rem)",
                    alignItems: "start",
                  }}
                >
                  {active.metrics.map((m, idx) => {
                    const maxV = Math.max(m.withoutVal, m.withVal);
                    const barCap = plotH - 30;
                    const hWithout = Math.max(20, Math.round((m.withoutVal / maxV) * barCap));
                    const hWith = Math.max(20, Math.round((m.withVal / maxV) * barCap));
                    const dimmed = hoverId !== null && hoverId !== m.id;
                    return (
                      <div
                        key={`${active.id}-${m.id}`}
                        onMouseEnter={() => setHoverId(m.id)}
                        onMouseLeave={() => setHoverId(null)}
                        style={{
                          display: "grid",
                          gridTemplateRows: `34px ${plotH}px 32px`,
                          justifyItems: "center",
                          alignItems: "center",
                          opacity: dimmed ? 0.45 : 1,
                          transition: "opacity var(--dur-feedback) var(--ease-standard)",
                          minWidth: 0,
                        }}
                      >
                        <span
                          className={m.improved ? "og-chip og-chip-signal font-mono" : "og-chip og-chip-structure font-mono"}
                          style={{ fontSize: "0.74rem" }}
                        >
                          {m.deltaText}
                        </span>

                        <div
                          style={{
                            height: `${plotH}px`,
                            width: "100%",
                            maxWidth: "148px",
                            display: "grid",
                            gridTemplateColumns: "1fr 1fr",
                            gap: "0.55rem",
                            alignItems: "end",
                            paddingTop: "8px",
                          }}
                        >
                          <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "flex-end", height: "100%", gap: "0.32rem" }}>
                            <span className="font-mono" style={{ fontSize: "0.74rem", color: "var(--text-muted)", fontVariantNumeric: "tabular-nums" }}>
                              {m.withoutText}
                            </span>
                            <motion.div
                              initial={reduced ? { height: hWithout } : { height: 0 }}
                              animate={{ height: hWithout }}
                              transition={{ duration: 0.62, delay: idx * 0.05, ease: [0.22, 1, 0.36, 1] }}
                              style={{
                                width: "100%",
                                borderRadius: "6px 6px 0 0",
                                background: "linear-gradient(180deg, rgba(186, 214, 255, 0.34) 0%, rgba(186, 214, 255, 0.12) 100%)",
                                borderTop: "2px solid rgba(186, 214, 255, 0.45)",
                              }}
                            />
                          </div>

                          <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "flex-end", height: "100%", gap: "0.32rem" }}>
                            <span className="font-mono" style={{ fontSize: "0.76rem", color: "var(--text)", fontWeight: 500, fontVariantNumeric: "tabular-nums" }}>
                              {m.withText}
                            </span>
                            <motion.div
                              initial={reduced ? { height: hWith } : { height: 0 }}
                              animate={{ height: hWith }}
                              transition={{ duration: 0.72, delay: idx * 0.05 + 0.08, ease: [0.22, 1, 0.36, 1] }}
                              style={{
                                width: "100%",
                                borderRadius: "6px 6px 0 0",
                                background: m.improved
                                  ? "linear-gradient(180deg, var(--amber) 0%, var(--signal) 70%, rgba(255, 107, 61, 0.38) 100%)"
                                  : "linear-gradient(180deg, var(--structure-text) 0%, var(--structure) 72%, rgba(91, 158, 255, 0.35) 100%)",
                                borderTop: m.improved ? "2px solid #ffd2b8" : "2px solid #cbe4ff",
                                boxShadow: m.improved
                                  ? "0 -6px 24px rgba(255, 107, 61, 0.24)"
                                  : "0 -6px 20px rgba(91, 158, 255, 0.20)",
                              }}
                            />
                          </div>
                        </div>

                        <span style={{ fontSize: "0.84rem", fontWeight: 500, color: "var(--text)", textAlign: "center", paddingTop: "0.55rem" }}>
                          {m.shortLabel}
                        </span>
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>

            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: "1rem",
                flexWrap: "wrap",
                paddingTop: "1rem",
                borderTop: "1px solid var(--border)",
              }}
            >
              <p style={{ margin: 0, fontSize: "0.78rem", color: "var(--text-muted)", maxWidth: "74ch", lineHeight: 1.55 }}>
                {active.footnote}
              </p>
              <span className="og-chip og-chip-structure font-mono">
                Correctness: {active.correctnessWith}
              </span>
            </div>
          </>
        ) : (
          <>
            <div style={{ position: "relative" }}>
              <div
                aria-hidden="true"
                style={{
                  position: "absolute",
                  left: 0,
                  right: 0,
                  top: "2.65rem",
                  height: `${plotH}px`,
                  display: "flex",
                  flexDirection: "column",
                  justifyContent: "space-between",
                  pointerEvents: "none",
                }}
              >
                {["100%", "75%", "50%", "25%", "0%"].map((tick, tIdx) => (
                  <div key={tick} style={{ display: "flex", alignItems: "center", gap: "0.5rem", width: "100%" }}>
                    <span className="font-mono hidden sm:inline" style={{ fontSize: "0.66rem", color: "var(--text-dim)", width: "34px", textAlign: "right", flexShrink: 0 }}>
                      {tick}
                    </span>
                    <div style={{ flex: 1, borderTop: tIdx === 4 ? "1px solid var(--border-strong)" : "1px dashed rgba(186, 214, 255, 0.08)" }} />
                  </div>
                ))}
              </div>

              <div
                className="og-bench-cols-3"
                style={{
                  position: "relative",
                  zIndex: 1,
                  paddingLeft: "42px",
                  display: "grid",
                  gridTemplateColumns: "repeat(3, minmax(0, 1fr))",
                  gap: "clamp(1rem, 3vw, 2.5rem)",
                  alignItems: "start",
                }}
              >
                {(() => {
                  const rows = allScales.map((sc) => ({
                    sc,
                    m: sc.metrics.find((x) => x.id === allMetric) ?? sc.metrics[0],
                  }));
                  const globalMax = Math.max(...rows.flatMap((r) => [r.m.withoutVal, r.m.withVal]));
                  const barCap = plotH - 30;
                  return rows.map(({ sc, m }, idx) => {
                    const h0 = Math.max(20, Math.round((m.withoutVal / globalMax) * barCap));
                    const h1 = Math.max(20, Math.round((m.withVal / globalMax) * barCap));
                    const dimmed = hoverId !== null && hoverId !== sc.id;
                    return (
                      <div
                        key={`${sc.id}-${allMetric}`}
                        onMouseEnter={() => setHoverId(sc.id)}
                        onMouseLeave={() => setHoverId(null)}
                        style={{
                          display: "grid",
                          gridTemplateRows: `34px ${plotH}px 46px`,
                          justifyItems: "center",
                          alignItems: "center",
                          opacity: dimmed ? 0.45 : 1,
                          transition: "opacity var(--dur-feedback) var(--ease-standard)",
                          minWidth: 0,
                        }}
                      >
                        <span
                          className={m.improved ? "og-chip og-chip-signal font-mono" : "og-chip og-chip-structure font-mono"}
                          style={{ fontSize: "0.75rem" }}
                        >
                          {m.deltaText}
                        </span>

                        <div
                          style={{
                            height: `${plotH}px`,
                            width: "100%",
                            maxWidth: "168px",
                            display: "grid",
                            gridTemplateColumns: "1fr 1fr",
                            gap: "0.65rem",
                            alignItems: "end",
                            paddingTop: "8px",
                          }}
                        >
                          <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "flex-end", height: "100%", gap: "0.32rem" }}>
                            <span className="font-mono" style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                              {m.withoutText}
                            </span>
                            <motion.div
                              initial={reduced ? { height: h0 } : { height: 0 }}
                              animate={{ height: h0 }}
                              transition={{ duration: 0.62, delay: idx * 0.06, ease: [0.22, 1, 0.36, 1] }}
                              style={{
                                width: "100%",
                                borderRadius: "6px 6px 0 0",
                                background: "linear-gradient(180deg, rgba(186, 214, 255, 0.34) 0%, rgba(186, 214, 255, 0.12) 100%)",
                                borderTop: "2px solid rgba(186, 214, 255, 0.45)",
                              }}
                            />
                          </div>

                          <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "flex-end", height: "100%", gap: "0.32rem" }}>
                            <span className="font-mono" style={{ fontSize: "0.76rem", color: "var(--text)", fontWeight: 500 }}>
                              {m.withText}
                            </span>
                            <motion.div
                              initial={reduced ? { height: h1 } : { height: 0 }}
                              animate={{ height: h1 }}
                              transition={{ duration: 0.72, delay: idx * 0.06 + 0.08, ease: [0.22, 1, 0.36, 1] }}
                              style={{
                                width: "100%",
                                borderRadius: "6px 6px 0 0",
                                background: m.improved
                                  ? "linear-gradient(180deg, var(--amber) 0%, var(--signal) 70%, rgba(255, 107, 61, 0.38) 100%)"
                                  : "linear-gradient(180deg, var(--structure-text) 0%, var(--structure) 72%, rgba(91, 158, 255, 0.35) 100%)",
                                borderTop: m.improved ? "2px solid #ffd2b8" : "2px solid #cbe4ff",
                                boxShadow: m.improved
                                  ? "0 -6px 24px rgba(255, 107, 61, 0.24)"
                                  : "0 -6px 20px rgba(91, 158, 255, 0.20)",
                              }}
                            />
                          </div>
                        </div>

                        <div style={{ textAlign: "center", display: "grid", gap: "0.14rem", paddingTop: "0.55rem" }}>
                          <span style={{ fontSize: "0.86rem", fontWeight: 500, color: "var(--text)" }}>
                            {sc.label} · {sc.filesLabel}
                          </span>
                          <span className="font-mono" style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>
                            {sc.repo} · {sc.correctnessWith} OK
                          </span>
                        </div>
                      </div>
                    );
                  });
                })()}
              </div>
            </div>

            <p style={{ margin: 0, paddingTop: "0.9rem", borderTop: "1px solid var(--border)", fontSize: "0.78rem", color: "var(--text-muted)" }}>
              Headless agy A/B harness (gemini-helium-medium, .git-stripped repos, Pure-NumPy compact_gnn, compact 3-tool Markdown). Full receipts in reports/phase07_universal/phase07_final_report.md.
            </p>
          </>
        )}
      </div>

      <style>{`
        @media (max-width: 720px) {
          .og-bench-cols {
            padding-left: 0 !important;
            grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
            row-gap: 2rem !important;
          }
          .og-bench-cols-3 {
            padding-left: 0 !important;
            grid-template-columns: minmax(0, 1fr) !important;
            row-gap: 2rem !important;
          }
        }
      `}</style>
    </div>
  );
}
