import { useState } from "react";
import { motion, useReducedMotion } from "motion/react";

type ScaleId = "small" | "medium" | "huge" | "all";
type HugeMode = "inline" | "full18";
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
      note: "Total in+out: -14.8% · T1 unguided cumul: -22.2%",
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
    "Unseen Python codebase (697 files, .git-stripped, n=1 × 2 tasks per arm). Includes 1 lazy agy schema read turn; eager MCP hosts inject the 2.1 KB schema at Turn 0.",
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
      note: "Unguided arm also won: -15.7% cumul, -32.7% faster, 100% Call-1",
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
    "Unseen TypeScript monorepo (2,761 files, .git-stripped, n=1 × 2 tasks per arm). Both guided (-37.0% cumulative) and unguided (-15.7% cumulative, -32.7% faster) beat baseline at 100% accuracy.",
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
    "73,771-file polyglot monorepo (.git-stripped). Phase 7.6 zero-spill inline verification (Task 1, 2/2 runs). Toggle '75K 18-Run Suite' to view the full 3-task × 2-repeat benchmark.",
};

const HUGE_FULL18: ScaleBenchmark = {
  id: "huge",
  label: "Huge",
  filesLabel: "73,771 files",
  repo: "PostHog/posthog",
  stack: "Python + TypeScript",
  split: "18-run full suite",
  commit: "28e51a8",
  runs: "18 / 18 runs OK",
  correctnessWith: "100%",
  correctnessWithout: "99.0%",
  metrics: [
    {
      id: "fresh",
      label: "Fresh input tokens",
      shortLabel: "Fresh input",
      withoutVal: 46735,
      withVal: 35532,
      withoutText: "46.7k",
      withText: "35.5k",
      deltaText: "-24.0%",
      improved: true,
    },
    {
      id: "cumul",
      label: "Cumulative input",
      shortLabel: "Cumulative",
      withoutVal: 252669,
      withVal: 241468,
      withoutText: "252.7k",
      withText: "241.5k",
      deltaText: "-4.4%",
      improved: true,
      note: "Unguided median cumulative: -10.7% at 100% Call-1 adoption",
    },
    {
      id: "speed",
      label: "Wall time (speed)",
      shortLabel: "Wall time",
      withoutVal: 44.2,
      withVal: 46.2,
      withoutText: "44.2s",
      withText: "46.2s",
      deltaText: "+4.5%",
      improved: false,
      note: "Unguided arm finished faster than baseline at 42.4s (-4.1%)",
    },
    {
      id: "native",
      label: "Native tool calls",
      shortLabel: "Native calls",
      withoutVal: 11.0,
      withVal: 4.8,
      withoutText: "11.0",
      withText: "4.8",
      deltaText: "-56.1%",
      improved: true,
    },
  ],
  footnote:
    "Full 18-run 3-task × 2-repeat benchmark on 73,771-file PostHog prior to the <=9.8 KiB inline spill cap. Accuracy improved from 99.0% (baseline) to 100% (assisted).",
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
  const [hugeMode, setHugeMode] = useState<HugeMode>("inline");
  const [allMetric, setAllMetric] = useState<MetricKey>("cumul");
  const reduced = useReducedMotion();

  const hugeData = hugeMode === "inline" ? HUGE_INLINE : HUGE_FULL18;
  const active: ScaleBenchmark =
    scale === "small" ? SMALL_DATA : scale === "huge" ? hugeData : MEDIUM_DATA;

  const allScales = [SMALL_DATA, MEDIUM_DATA, hugeData];
  const chartHeight = 230;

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
                Commit {active.commit} · {active.runs} · Correctness {active.correctnessWith} vs {active.correctnessWithout}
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

          <div style={{ display: "flex", alignItems: "center", gap: "1.2rem", flexWrap: "wrap" }}>
            <div style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem", fontSize: "0.8rem", color: "var(--text-muted)" }}>
              <span style={{ width: "10px", height: "10px", borderRadius: "3px", background: "rgba(186, 214, 255, 0.28)" }} />
              Without OntoGraph
            </div>
            <div style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem", fontSize: "0.8rem", color: "var(--text)" }}>
              <span
                style={{
                  width: "10px",
                  height: "10px",
                  borderRadius: "3px",
                  background: "linear-gradient(180deg, var(--amber), var(--signal))",
                }}
              />
              With OntoGraph (lower is better)
            </div>
          </div>
        </div>

        {scale !== "all" ? (
          <>
            <div
              style={{
                position: "relative",
                paddingTop: "0.5rem",
                paddingBottom: "0.5rem",
              }}
            >
              <div
                aria-hidden="true"
                style={{
                  position: "absolute",
                  left: 0,
                  right: 0,
                  top: "2.4rem",
                  height: `${chartHeight}px`,
                  display: "flex",
                  flexDirection: "column",
                  justifyContent: "space-between",
                  pointerEvents: "none",
                }}
              >
                {[0, 1, 2, 3].map((line) => (
                  <div
                    key={line}
                    style={{
                      width: "100%",
                      borderTop: line === 3 ? "1px solid var(--border-strong)" : "1px dashed rgba(186, 214, 255, 0.09)",
                    }}
                  />
                ))}
              </div>

              <div
                style={{
                  position: "relative",
                  zIndex: 1,
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
                  gap: "clamp(1rem, 2.8vw, 2.2rem)",
                  alignItems: "end",
                }}
              >
                {active.metrics.map((m, idx) => {
                  const maxV = Math.max(m.withoutVal, m.withVal) * 1.06;
                  const hWithout = Math.max(18, Math.round((m.withoutVal / maxV) * chartHeight));
                  const hWith = Math.max(18, Math.round((m.withVal / maxV) * chartHeight));
                  return (
                    <div
                      key={`${active.id}-${hugeMode}-${m.id}`}
                      style={{
                        display: "grid",
                        gridTemplateColumns: "minmax(0, 1fr)",
                        gap: "0.65rem",
                        justifyItems: "center",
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
                          height: `${chartHeight}px`,
                          width: "100%",
                          maxWidth: "152px",
                          display: "grid",
                          gridTemplateColumns: "1fr 1fr",
                          gap: "0.6rem",
                          alignItems: "end",
                        }}
                      >
                        <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "flex-end", height: "100%", gap: "0.35rem" }}>
                          <span className="font-mono" style={{ fontSize: "0.74rem", color: "var(--text-muted)", fontVariantNumeric: "tabular-nums" }}>
                            {m.withoutText}
                          </span>
                          <motion.div
                            initial={reduced ? { height: hWithout } : { height: 0 }}
                            animate={{ height: hWithout }}
                            transition={{ duration: 0.62, delay: idx * 0.05, ease: [0.22, 1, 0.36, 1] }}
                            style={{
                              width: "100%",
                              borderRadius: "8px 8px 3px 3px",
                              background: "linear-gradient(180deg, rgba(186, 214, 255, 0.32) 0%, rgba(186, 214, 255, 0.14) 100%)",
                              border: "1px solid rgba(186, 214, 255, 0.16)",
                              borderBottom: "none",
                            }}
                          />
                        </div>

                        <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "flex-end", height: "100%", gap: "0.35rem" }}>
                          <span className="font-mono" style={{ fontSize: "0.76rem", color: "var(--text)", fontWeight: 500, fontVariantNumeric: "tabular-nums" }}>
                            {m.withText}
                          </span>
                          <motion.div
                            initial={reduced ? { height: hWith } : { height: 0 }}
                            animate={{ height: hWith }}
                            transition={{ duration: 0.72, delay: idx * 0.05 + 0.08, ease: [0.22, 1, 0.36, 1] }}
                            style={{
                              width: "100%",
                              borderRadius: "8px 8px 3px 3px",
                              background: m.improved
                                ? "linear-gradient(180deg, var(--amber) 0%, var(--signal) 78%, rgba(255, 107, 61, 0.55) 100%)"
                                : "linear-gradient(180deg, var(--structure-text) 0%, var(--structure) 80%, rgba(91, 158, 255, 0.5) 100%)",
                              boxShadow: m.improved
                                ? "0 -4px 22px rgba(255, 107, 61, 0.24)"
                                : "0 -4px 18px rgba(91, 158, 255, 0.20)",
                            }}
                          />
                        </div>
                      </div>

                      <div style={{ textAlign: "center", display: "grid", gap: "0.18rem" }}>
                        <span style={{ fontSize: "0.84rem", fontWeight: 500, color: "var(--text)" }}>
                          {m.shortLabel}
                        </span>
                        {m.note && (
                          <span style={{ fontSize: "0.7rem", color: "var(--text-dim)", maxWidth: "22ch", lineHeight: 1.35 }}>
                            {m.note}
                          </span>
                        )}
                      </div>
                    </div>
                  );
                })}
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
            <div style={{ position: "relative", paddingTop: "0.5rem", paddingBottom: "0.5rem" }}>
              <div
                aria-hidden="true"
                style={{
                  position: "absolute",
                  left: 0,
                  right: 0,
                  top: "2.4rem",
                  height: `${chartHeight}px`,
                  display: "flex",
                  flexDirection: "column",
                  justifyContent: "space-between",
                  pointerEvents: "none",
                }}
              >
                {[0, 1, 2, 3].map((line) => (
                  <div
                    key={line}
                    style={{
                      width: "100%",
                      borderTop: line === 3 ? "1px solid var(--border-strong)" : "1px dashed rgba(186, 214, 255, 0.09)",
                    }}
                  />
                ))}
              </div>

              <div
                style={{
                  position: "relative",
                  zIndex: 1,
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
                  gap: "clamp(1.25rem, 3.2vw, 2.5rem)",
                  alignItems: "end",
                }}
              >
                {(() => {
                  const rows = allScales.map((sc) => ({
                    sc,
                    m: sc.metrics.find((x) => x.id === allMetric) ?? sc.metrics[0],
                  }));
                  const globalMax = Math.max(...rows.flatMap((r) => [r.m.withoutVal, r.m.withVal])) * 1.06;
                  return rows.map(({ sc, m }, idx) => {
                    const h0 = Math.max(18, Math.round((m.withoutVal / globalMax) * chartHeight));
                    const h1 = Math.max(18, Math.round((m.withVal / globalMax) * chartHeight));
                    return (
                      <div
                        key={`${sc.id}-${hugeMode}-${allMetric}`}
                        style={{
                          display: "grid",
                          gridTemplateColumns: "minmax(0, 1fr)",
                          gap: "0.65rem",
                          justifyItems: "center",
                          minWidth: 0,
                        }}
                      >
                        <span
                          className={m.improved ? "og-chip og-chip-signal font-mono" : "og-chip og-chip-structure font-mono"}
                          style={{ fontSize: "0.76rem" }}
                        >
                          {m.deltaText}
                        </span>

                        <div
                          style={{
                            height: `${chartHeight}px`,
                            width: "100%",
                            maxWidth: "168px",
                            display: "grid",
                            gridTemplateColumns: "1fr 1fr",
                            gap: "0.65rem",
                            alignItems: "end",
                          }}
                        >
                          <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "flex-end", height: "100%", gap: "0.35rem" }}>
                            <span className="font-mono" style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                              {m.withoutText}
                            </span>
                            <motion.div
                              initial={reduced ? { height: h0 } : { height: 0 }}
                              animate={{ height: h0 }}
                              transition={{ duration: 0.62, delay: idx * 0.06, ease: [0.22, 1, 0.36, 1] }}
                              style={{
                                width: "100%",
                                borderRadius: "8px 8px 3px 3px",
                                background: "linear-gradient(180deg, rgba(186, 214, 255, 0.32) 0%, rgba(186, 214, 255, 0.14) 100%)",
                                border: "1px solid rgba(186, 214, 255, 0.16)",
                                borderBottom: "none",
                              }}
                            />
                          </div>

                          <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "flex-end", height: "100%", gap: "0.35rem" }}>
                            <span className="font-mono" style={{ fontSize: "0.76rem", color: "var(--text)", fontWeight: 500 }}>
                              {m.withText}
                            </span>
                            <motion.div
                              initial={reduced ? { height: h1 } : { height: 0 }}
                              animate={{ height: h1 }}
                              transition={{ duration: 0.72, delay: idx * 0.06 + 0.08, ease: [0.22, 1, 0.36, 1] }}
                              style={{
                                width: "100%",
                                borderRadius: "8px 8px 3px 3px",
                                background: m.improved
                                  ? "linear-gradient(180deg, var(--amber) 0%, var(--signal) 78%, rgba(255, 107, 61, 0.55) 100%)"
                                  : "linear-gradient(180deg, var(--structure-text) 0%, var(--structure) 80%, rgba(91, 158, 255, 0.5) 100%)",
                                boxShadow: m.improved
                                  ? "0 -4px 22px rgba(255, 107, 61, 0.24)"
                                  : "0 -4px 18px rgba(91, 158, 255, 0.20)",
                              }}
                            />
                          </div>
                        </div>

                        <div style={{ textAlign: "center", display: "grid", gap: "0.18rem" }}>
                          <span style={{ fontSize: "0.88rem", fontWeight: 500, color: "var(--text)" }}>
                            {sc.label} · {sc.filesLabel}
                          </span>
                          <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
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
              Headless agy A/B harness (gemini-helium-medium, .git-stripped repos, Pure-NumPy compact_gnn, compact 3-tool Markdown). Full receipts live in reports/phase07_universal/phase07_final_report.md.
            </p>
          </>
        )}
      </div>
    </div>
  );
}
