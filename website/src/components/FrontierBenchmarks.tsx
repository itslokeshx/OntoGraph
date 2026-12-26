import { useEffect, useMemo, useRef, useState } from "react";
import { motion, useInView, useReducedMotion } from "motion/react";

type TabId = "live" | "small" | "medium" | "huge" | "all";
type ScaleMetricId = "cumul" | "fresh" | "speed" | "native";
type ViewMode = "chart" | "table";

interface PairMetric {
  id: string;
  label: string;
  sublabel?: string;
  withoutVal: number;
  withVal: number;
  withoutText: string;
  withText: string;
  deltaText: string;
  improved: boolean;
  higherIsBetter?: boolean;
  detail: string;
}

interface TabDataset {
  id: Exclude<TabId, "all">;
  label: string;
  sub: string;
  heading: string;
  scope: string;
  footnote: string;
  metrics: PairMetric[];
}

const LIVE_V2: TabDataset = {
  id: "live",
  label: "Live V2",
  sub: "V2 Hybrid",
  heading: "Live coding-agent evaluation (V2 Hybrid)",
  scope: "OpenCode v2.6.6 · MiMo V2.6 Flash Free · 48 matched trials · Lower is better (except Solved)",
  footnote:
    "Matched cohort (48/96 trials; 37 free-tier provider rate-limit exits; -3.80% TPST across all 96). Phase K checks also observed +14.3% on a 38-file bug fix and -57.4% on a multi-file trace.",
  metrics: [
    {
      id: "tpst",
      label: "Total tokens",
      sublabel: "per solved task",
      withoutVal: 71574.9,
      withVal: 51783.2,
      withoutText: "71.6k",
      withText: "51.8k",
      deltaText: "-27.7%",
      improved: true,
      detail: "Tokens per solved task (TPST): 51,783.2 with OntoGraph V2 Hybrid vs 71,574.9 native (-27.65%).",
    },
    {
      id: "fresh",
      label: "Fresh input",
      sublabel: "per solved task",
      withoutVal: 10939.4,
      withVal: 5657.0,
      withoutText: "10.9k",
      withText: "5.7k",
      deltaText: "-48.3%",
      improved: true,
      detail: "Fresh input per solved task: 5,657.0 with OntoGraph V2 Hybrid vs 10,939.4 native (-48.29%).",
    },
    {
      id: "terminal",
      label: "Terminal output",
      sublabel: "delivered bytes",
      withoutVal: 68043,
      withVal: 7432,
      withoutText: "68.0 KB",
      withText: "7.4 KB",
      deltaText: "-89.1%",
      improved: true,
      detail: "Terminal output delivered to model: 7,432 B with OntoGraph V2 Hybrid vs 68,043 B native (-89.1%).",
    },
    {
      id: "solved",
      label: "Tasks solved",
      sublabel: "higher is better",
      withoutVal: 10,
      withVal: 12,
      withoutText: "10/12",
      withText: "12/12",
      deltaText: "+2 solved",
      improved: true,
      higherIsBetter: true,
      detail: "Objective task completion: 12/12 solved with OntoGraph V2 Hybrid vs 10/12 native (88.7% cache hit rate).",
    },
  ],
};

const SMALL_DATA: TabDataset = {
  id: "small",
  label: "Small",
  sub: "697 files",
  heading: "sqlalchemy/sqlalchemy · 697 files",
  scope: "Python · Unseen holdout · Commit bed55b4 · 6/6 runs OK · Lower is better",
  footnote: "Unseen Python repository (.git-stripped, headless agy A/B, n=1×2 tasks per arm). Total in+out tokens dropped 14.8%.",
  metrics: [
    {
      id: "fresh",
      label: "Fresh input",
      withoutVal: 31912,
      withVal: 27355,
      withoutText: "31.9k",
      withText: "27.4k",
      deltaText: "-14.3%",
      improved: true,
      detail: "SQLAlchemy fresh input: 27,355 with OntoGraph vs 31,912 without (-14.3%).",
    },
    {
      id: "cumul",
      label: "Cumulative",
      withoutVal: 89935,
      withVal: 93569,
      withoutText: "89.9k",
      withText: "93.6k",
      deltaText: "+4.0%",
      improved: false,
      detail: "SQLAlchemy cumulative input: 93,569 with OntoGraph vs 89,935 without (+4.0%).",
    },
    {
      id: "speed",
      label: "Wall time",
      withoutVal: 31.2,
      withVal: 27.9,
      withoutText: "31.2s",
      withText: "27.9s",
      deltaText: "-10.5%",
      improved: true,
      detail: "SQLAlchemy wall time: 27.9s with OntoGraph vs 31.2s without (-10.5%).",
    },
    {
      id: "native",
      label: "Native calls",
      withoutVal: 6.0,
      withVal: 5.0,
      withoutText: "6.0",
      withText: "5.0",
      deltaText: "-16.7%",
      improved: true,
      detail: "SQLAlchemy native tool calls: 5.0 with OntoGraph vs 6.0 without (-16.7%).",
    },
  ],
};

const MEDIUM_DATA: TabDataset = {
  id: "medium",
  label: "Medium",
  sub: "2,761 files",
  heading: "nestjs/nest · 2,761 files",
  scope: "TypeScript · Train-overlap repo (Phase J.5) · Commit bed55b4 · 6/6 runs OK · Lower is better",
  footnote: "TypeScript monorepo (.git-stripped, headless agy A/B, n=1×2 tasks per arm). Phase J.5 audit found train-split overlap with OntoGraph-20K.",
  metrics: [
    {
      id: "fresh",
      label: "Fresh input",
      withoutVal: 37702,
      withVal: 30729,
      withoutText: "37.7k",
      withText: "30.7k",
      deltaText: "-18.5%",
      improved: true,
      detail: "NestJS fresh input: 30,729 with OntoGraph vs 37,702 without (-18.5%).",
    },
    {
      id: "cumul",
      label: "Cumulative",
      withoutVal: 182054,
      withVal: 114656,
      withoutText: "182.1k",
      withText: "114.7k",
      deltaText: "-37.0%",
      improved: true,
      detail: "NestJS cumulative input: 114,656 with OntoGraph vs 182,054 without (-37.0%).",
    },
    {
      id: "speed",
      label: "Wall time",
      withoutVal: 51.7,
      withVal: 37.5,
      withoutText: "51.7s",
      withText: "37.5s",
      deltaText: "-27.4%",
      improved: true,
      detail: "NestJS wall time: 37.5s with OntoGraph vs 51.7s without (-27.4%).",
    },
    {
      id: "native",
      label: "Native calls",
      withoutVal: 18.0,
      withVal: 10.0,
      withoutText: "18.0",
      withText: "10.0",
      deltaText: "-44.4%",
      improved: true,
      detail: "NestJS native tool calls: 10.0 with OntoGraph vs 18.0 without (-44.4%).",
    },
  ],
};

const HUGE_DATA: TabDataset = {
  id: "huge",
  label: "Huge",
  sub: "73,771 files",
  heading: "PostHog/posthog · 73,771 files",
  scope: "Python + TypeScript · Unseen · Phase 7.6 inline (53cf37e) · 2/2 runs OK · Lower is better",
  footnote: "73,771-file polyglot monorepo (.git-stripped, headless agy A/B Task 1). Zero-spill inline verification matched baseline on 2/2 runs.",
  metrics: [
    {
      id: "fresh",
      label: "Fresh input",
      withoutVal: 63333,
      withVal: 43094,
      withoutText: "63.3k",
      withText: "43.1k",
      deltaText: "-32.0%",
      improved: true,
      detail: "PostHog fresh input: 43,094 with OntoGraph vs 63,333 without (-32.0%).",
    },
    {
      id: "cumul",
      label: "Cumulative",
      withoutVal: 256987,
      withVal: 139466,
      withoutText: "257.0k",
      withText: "139.5k",
      deltaText: "-45.7%",
      improved: true,
      detail: "PostHog cumulative input: 139,466 with OntoGraph vs 256,987 without (-45.7%).",
    },
    {
      id: "speed",
      label: "Wall time",
      withoutVal: 42.6,
      withVal: 29.1,
      withoutText: "42.6s",
      withText: "29.1s",
      deltaText: "-31.7%",
      improved: true,
      detail: "PostHog wall time: 29.1s with OntoGraph vs 42.6s without (-31.7%).",
    },
    {
      id: "native",
      label: "Native calls",
      withoutVal: 7.0,
      withVal: 2.0,
      withoutText: "7.0",
      withText: "2.0",
      deltaText: "-71.4%",
      improved: true,
      detail: "PostHog native tool calls: 2.0 with OntoGraph vs 7.0 without (-71.4%).",
    },
  ],
};

const TABS: Array<{ id: TabId; label: string; sub: string }> = [
  { id: "live", label: "Live V2", sub: "Hybrid" },
  { id: "small", label: "Small", sub: "697f" },
  { id: "medium", label: "Medium", sub: "2.7K" },
  { id: "huge", label: "Huge", sub: "73.7K" },
  { id: "all", label: "All 3 scales", sub: "Combo" },
];

const ALL_METRICS: Array<{ id: ScaleMetricId; label: string }> = [
  { id: "cumul", label: "Cumulative" },
  { id: "fresh", label: "Fresh input" },
  { id: "speed", label: "Wall time" },
  { id: "native", label: "Native calls" },
];

export default function FrontierBenchmarks() {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const inView = useInView(wrapRef, { once: true, amount: 0.16 });
  const reduced = useReducedMotion();

  const [tab, setTab] = useState<TabId>("live");
  const [allMetric, setAllMetric] = useState<ScaleMetricId>("cumul");
  const [viewMode, setViewMode] = useState<ViewMode>("chart");
  const [activeId, setActiveId] = useState<string | null>(null);

  useEffect(() => {
    if (activeId === null) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setActiveId(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [activeId]);

  const datasetMap: Record<Exclude<TabId, "all">, TabDataset> = {
    live: LIVE_V2,
    small: SMALL_DATA,
    medium: MEDIUM_DATA,
    huge: HUGE_DATA,
  };

  const view = useMemo(() => {
    if (tab !== "all") {
      const ds = datasetMap[tab];
      return {
        heading: ds.heading,
        scope: ds.scope,
        footnote: ds.footnote,
        sharedScale: false,
        items: ds.metrics,
      };
    }
    const repos = [SMALL_DATA, MEDIUM_DATA, HUGE_DATA];
    const items: PairMetric[] = repos.map((r) => {
      const m = r.metrics.find((x) => x.id === allMetric) ?? r.metrics[0];
      return {
        ...m,
        id: `${r.id}-${allMetric}`,
        label: `${r.label} · ${r.sub}`,
        sublabel: r.heading.split(" · ")[0],
      };
    });
    const metricTitle = ALL_METRICS.find((x) => x.id === allMetric)?.label ?? "Cumulative";
    return {
      heading: `All 3 scales — ${metricTitle}`,
      scope: "Zero-based shared axis · Headless agy A/B across 697, 2,761, and 73,771 files · Lower is better",
      footnote: "Shared quantitative axis across SQLAlchemy (unseen), NestJS (Phase J.5 train-overlap), and PostHog (unseen inline).",
      sharedScale: true,
      items,
    };
  }, [tab, allMetric]);

  const activeItem = useMemo(
    () => view.items.find((x) => x.id === activeId) ?? null,
    [view.items, activeId]
  );

  const globalMax = useMemo(
    () => Math.max(...view.items.flatMap((m) => [m.withoutVal, m.withVal])),
    [view.items]
  );

  const shouldAnimate = inView || Boolean(reduced);
  const plotH = 224;
  const barCap = 196;

  return (
    <div ref={wrapRef} style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "0.9rem" }}>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "0.75rem",
          flexWrap: "wrap",
        }}
      >
        <div className="og-tabs-quiet" role="tablist" aria-label="Benchmark view selector">
          {TABS.map((t) => {
            const selected = tab === t.id;
            return (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={selected}
                className="og-tab-quiet"
                onClick={() => {
                  setTab(t.id);
                  setActiveId(null);
                }}
                style={{
                  position: "relative",
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "0.4rem",
                  backgroundColor: "transparent",
                  borderColor: "transparent",
                }}
              >
                {selected && (
                  <motion.span
                    layoutId="og-bench-tab-pill"
                    transition={reduced ? { duration: 0 } : { type: "spring", stiffness: 460, damping: 36 }}
                    style={{
                      position: "absolute",
                      inset: 0,
                      borderRadius: "6px",
                      backgroundColor: "rgba(196, 220, 255, 0.13)",
                      border: "1px solid var(--border-strong)",
                      zIndex: 0,
                    }}
                  />
                )}
                <span style={{ position: "relative", zIndex: 1 }}>{t.label}</span>
                <span className="font-mono" style={{ position: "relative", zIndex: 1, fontSize: "0.69rem", opacity: 0.68 }}>
                  {t.sub}
                </span>
              </button>
            );
          })}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "0.7rem", flexWrap: "wrap" }}>
          <div className="og-tabs-quiet" role="group" aria-label="Chart or table view">
            {(["chart", "table"] as ViewMode[]).map((vm) => (
              <button
                key={vm}
                type="button"
                aria-pressed={viewMode === vm}
                className="og-tab-quiet"
                onClick={() => setViewMode(vm)}
                style={{ textTransform: "capitalize" }}
              >
                {vm}
              </button>
            ))}
          </div>
          <a href="/benchmarks" className="og-inline-link" style={{ fontSize: "0.79rem" }}>
            <span>Full data</span>
            <span className="og-arrow" aria-hidden="true">↗</span>
          </a>
        </div>
      </div>

      <div
        className="og-glass"
        style={{
          padding: "clamp(1.2rem, 2.6vw, 1.9rem)",
          display: "grid",
          gridTemplateColumns: "minmax(0, 1fr)",
          gap: "1.25rem",
        }}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "flex-end",
            gap: "0.85rem",
            flexWrap: "wrap",
            paddingBottom: "0.9rem",
            borderBottom: "1px solid var(--border)",
          }}
        >
          <div style={{ display: "grid", gap: "0.2rem", minWidth: 0 }}>
            <h3 style={{ margin: 0, fontSize: "1.02rem", fontWeight: 500, letterSpacing: "-0.015em" }}>
              {view.heading}
            </h3>
            <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-dim)" }}>
              {view.scope}
            </span>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
            {tab === "all" && (
              <div className="og-tabs-quiet" role="tablist" aria-label="All-scale metric">
                {ALL_METRICS.map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    role="tab"
                    aria-selected={allMetric === m.id}
                    className="og-tab-quiet"
                    onClick={() => {
                      setAllMetric(m.id);
                      setActiveId(null);
                    }}
                    style={{ fontSize: "0.75rem", minHeight: "28px", paddingInline: "0.65rem" }}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
            )}

            <div style={{ display: "inline-flex", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: "0.42rem", fontSize: "0.78rem", color: "var(--text-muted)" }}>
                <span
                  aria-hidden="true"
                  style={{
                    width: "10px",
                    height: "10px",
                    borderRadius: "2px",
                    backgroundColor: "#364156",
                    border: "1px solid rgba(196, 220, 255, 0.22)",
                  }}
                />
                Without OntoGraph
              </span>
              <span style={{ display: "inline-flex", alignItems: "center", gap: "0.42rem", fontSize: "0.78rem", color: "var(--text)" }}>
                <span
                  aria-hidden="true"
                  style={{
                    width: "10px",
                    height: "10px",
                    borderRadius: "2px",
                    backgroundColor: "#64b8ff",
                  }}
                />
                With OntoGraph
              </span>
            </div>
          </div>
        </div>

        {viewMode === "chart" ? (
          <div style={{ display: "grid", gap: "0.85rem", minWidth: 0 }}>
            <div style={{ position: "relative" }}>
              <div
                aria-hidden="true"
                style={{
                  position: "absolute",
                  left: 0,
                  right: 0,
                  top: "2.35rem",
                  height: `${plotH}px`,
                  display: "flex",
                  flexDirection: "column",
                  justifyContent: "space-between",
                  pointerEvents: "none",
                }}
              >
                {[0, 1, 2, 3, 4].map((lineIdx) => (
                  <div
                    key={lineIdx}
                    style={{
                      width: "100%",
                      borderTop:
                        lineIdx === 4
                          ? "1px solid rgba(196, 220, 255, 0.28)"
                          : "1px dotted rgba(196, 220, 255, 0.13)",
                    }}
                  />
                ))}
              </div>

              <div
                className={tab === "all" ? "og-vbars-3" : "og-vbars-4"}
                onMouseLeave={() => setActiveId(null)}
                style={{
                  position: "relative",
                  zIndex: 1,
                  display: "grid",
                  gridTemplateColumns: tab === "all" ? "repeat(3, minmax(0, 1fr))" : "repeat(4, minmax(0, 1fr))",
                  gap: "clamp(0.75rem, 2.2vw, 1.75rem)",
                  alignItems: "start",
                }}
              >
                {view.items.map((m, idx) => {
                  const maxV = view.sharedScale ? globalMax : Math.max(m.withoutVal, m.withVal);
                  const hWithout = Math.max(16, Math.round((m.withoutVal / maxV) * barCap));
                  const hWith = Math.max(16, Math.round((m.withVal / maxV) * barCap));
                  const focused = activeId === m.id;
                  const dimmed = activeId !== null && !focused;
                  const withoutInside = hWithout >= 42;
                  const withInside = hWith >= 42;

                  return (
                    <button
                      key={`${tab}-${m.id}`}
                      type="button"
                      aria-pressed={focused}
                      onMouseEnter={() => setActiveId(m.id)}
                      onFocus={() => setActiveId(m.id)}
                      onBlur={() => setActiveId((cur) => (cur === m.id ? null : cur))}
                      onClick={() => setActiveId((cur) => (cur === m.id ? null : m.id))}
                      style={{
                        display: "grid",
                        gridTemplateRows: `28px ${plotH}px auto`,
                        justifyItems: "center",
                        alignItems: "center",
                        gap: "0.45rem",
                        width: "100%",
                        padding: "0.2rem 0.25rem",
                        border: "none",
                        background: "transparent",
                        cursor: "pointer",
                        opacity: dimmed ? 0.52 : 1,
                        transition: "opacity var(--dur-feedback) var(--ease-standard)",
                        minWidth: 0,
                      }}
                    >
                      <span
                        className="font-mono"
                        style={{
                          fontSize: "0.74rem",
                          fontWeight: 500,
                          color: m.improved ? "var(--signal-text)" : "var(--text-muted)",
                          padding: "0.14rem 0.5rem",
                          borderRadius: "4px",
                          backgroundColor: m.improved ? "rgba(100, 184, 255, 0.12)" : "rgba(196, 220, 255, 0.08)",
                          border: `1px solid ${m.improved ? "rgba(100, 184, 255, 0.3)" : "var(--border)"}`,
                        }}
                      >
                        {m.deltaText}
                      </span>

                      <div
                        style={{
                          height: `${plotH}px`,
                          width: "100%",
                          maxWidth: "152px",
                          display: "grid",
                          gridTemplateColumns: "1fr 1fr",
                          gap: "0.48rem",
                          alignItems: "end",
                        }}
                      >
                        <div
                          style={{
                            display: "flex",
                            flexDirection: "column",
                            alignItems: "center",
                            justifyContent: "flex-end",
                            height: "100%",
                            gap: "0.25rem",
                          }}
                        >
                          {!withoutInside && (
                            <span className="font-mono" style={{ fontSize: "0.71rem", color: "var(--text-muted)" }}>
                              {m.withoutText}
                            </span>
                          )}
                          <motion.div
                            initial={reduced ? { height: hWithout } : { height: 0 }}
                            animate={{ height: shouldAnimate ? hWithout : 0 }}
                            transition={{
                              duration: reduced ? 0 : 0.58,
                              delay: reduced ? 0 : idx * 0.05,
                              ease: [0.22, 1, 0.36, 1],
                            }}
                            style={{
                              width: "100%",
                              borderRadius: "5px 5px 0 0",
                              backgroundColor: "#364156",
                              border: "1px solid rgba(196, 220, 255, 0.18)",
                              borderBottom: "none",
                              display: "flex",
                              alignItems: "center",
                              justifyContent: "center",
                              overflow: "hidden",
                            }}
                          >
                            {withoutInside && (
                              <span className="font-mono" style={{ fontSize: "0.73rem", fontWeight: 500, color: "#e6eefc" }}>
                                {m.withoutText}
                              </span>
                            )}
                          </motion.div>
                        </div>

                        <div
                          style={{
                            display: "flex",
                            flexDirection: "column",
                            alignItems: "center",
                            justifyContent: "flex-end",
                            height: "100%",
                            gap: "0.25rem",
                          }}
                        >
                          {!withInside && (
                            <span className="font-mono" style={{ fontSize: "0.72rem", fontWeight: 600, color: "var(--signal-text)" }}>
                              {m.withText}
                            </span>
                          )}
                          <motion.div
                            initial={reduced ? { height: hWith } : { height: 0 }}
                            animate={{ height: shouldAnimate ? hWith : 0 }}
                            transition={{
                              duration: reduced ? 0 : 0.66,
                              delay: reduced ? 0 : idx * 0.05 + 0.06,
                              ease: [0.22, 1, 0.36, 1],
                            }}
                            style={{
                              width: "100%",
                              borderRadius: "5px 5px 0 0",
                              backgroundColor: m.improved ? "#64b8ff" : "#8ba3c4",
                              display: "flex",
                              alignItems: "center",
                              justifyContent: "center",
                              overflow: "hidden",
                            }}
                          >
                            {withInside && (
                              <span className="font-mono" style={{ fontSize: "0.74rem", fontWeight: 600, color: "#04070f" }}>
                                {m.withText}
                              </span>
                            )}
                          </motion.div>
                        </div>
                      </div>

                      <div style={{ textAlign: "center", display: "grid", gap: "0.08rem", paddingTop: "0.25rem" }}>
                        <span style={{ fontSize: "0.84rem", fontWeight: 500, color: "var(--text)" }}>
                          {m.label}
                        </span>
                        {m.sublabel && (
                          <span className="font-mono" style={{ fontSize: "0.69rem", color: "var(--text-dim)" }}>
                            {m.sublabel}
                          </span>
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>

            {activeItem && (
              <div
                role="status"
                aria-live="polite"
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: "0.75rem",
                  flexWrap: "wrap",
                  padding: "0.45rem 0.75rem",
                  borderRadius: "var(--radius-sm)",
                  backgroundColor: "var(--surface-sunk)",
                  border: "1px solid var(--border)",
                  fontSize: "0.75rem",
                  color: "var(--text-secondary)",
                }}
              >
                <span className="font-mono">{activeItem.detail}</span>
                <button
                  type="button"
                  onClick={() => setActiveId(null)}
                  className="font-mono"
                  style={{
                    background: "transparent",
                    border: "none",
                    color: "var(--text-muted)",
                    fontSize: "0.72rem",
                    cursor: "pointer",
                    padding: 0,
                  }}
                >
                  Clear
                </button>
              </div>
            )}
          </div>
        ) : (
          <div className="og-table-wrap">
            <table className="og-table">
              <thead>
                <tr>
                  <th>Metric</th>
                  <th className="num">Without OntoGraph</th>
                  <th className="num">With OntoGraph</th>
                  <th className="num">Delta</th>
                </tr>
              </thead>
              <tbody>
                {view.items.map((m) => (
                  <tr key={m.id}>
                    <td>
                      <span style={{ fontWeight: 500, color: "var(--text)" }}>{m.label}</span>
                      {m.sublabel && (
                        <span className="font-mono" style={{ marginLeft: "0.45rem", fontSize: "0.72rem", color: "var(--text-dim)" }}>
                          {m.sublabel}
                        </span>
                      )}
                    </td>
                    <td className="num font-mono" style={{ color: "var(--text-muted)" }}>{m.withoutText}</td>
                    <td className="num font-mono" style={{ color: "var(--text)", fontWeight: 500 }}>{m.withText}</td>
                    <td className="num font-mono" style={{ color: m.improved ? "var(--signal-text)" : "var(--text-muted)" }}>
                      {m.deltaText}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <p style={{ margin: 0, paddingTop: "0.8rem", borderTop: "1px solid var(--border)", fontSize: "0.76rem", color: "var(--text-muted)", lineHeight: 1.55 }}>
          {view.footnote}
        </p>
      </div>

      <style>{`
        @media (max-width: 720px) {
          .og-vbars-4 {
            grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
            row-gap: 1.5rem !important;
          }
          .og-vbars-3 {
            grid-template-columns: minmax(0, 1fr) !important;
            row-gap: 1.5rem !important;
          }
        }
      `}</style>
    </div>
  );
}
