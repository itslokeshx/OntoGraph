import { useEffect, useMemo, useRef, useState } from "react";
import { FastForward, Pause, Play, RotateCcw } from "lucide-react";
import rawTrace from "../../data/demo-trace.json";
import FileConstellationStage from "./FileConstellationStage";
import type { DemoTrace } from "./xrayTypes";

const TRACE = rawTrace as unknown as DemoTrace;

interface StoryChapter {
  index: number;
  code: string;
  phase: string;
  heading: string;
  body: string;
  detail: string;
  badge: string;
}

const CHAPTERS: StoryChapter[] = [
  {
    index: 0,
    code: "01",
    phase: "Understand the repository",
    heading: "Every file has a place.",
    body: "OntoGraph indexes source files locally into SQLite/FTS5 and a read-only dependency graph (OGCSR v1). Symbols, imports, HTTP routes, and data accesses form clear structural clusters.",
    detail: "Representative 10-module slice of the verified full-stack fixture — real repositories scale to tens of thousands of files without loading full bodies into prompt context.",
    badge: "AST + FTS5 + Static Graph",
  },
  {
    index: 1,
    code: "02",
    phase: "Understand the question",
    heading: "Start with the problem.",
    body: "When an agent investigates a bug or question, OntoGraph parses symbols, stack frames, routes, and diagnostic terms, highlighting direct matches while dimming unrelated modules.",
    detail: "Routing is adaptive: exact identifier lookups finish directly via lightweight structural search without invoking heavier ranking passes.",
    badge: "Adaptive Candidate Discovery",
  },
  {
    index: 2,
    code: "03",
    phase: "Follow the connections",
    heading: "See what connects.",
    body: "Static graph edges trace execution across frontend clicks, HTTP endpoints, controllers, core services, and data tables — exposing multi-hop relationships text search misses.",
    detail: "ontograph-mcp>=2.1.0 bundles verified minimal NPZ Pure-NumPy Rel-GATv2 weights to rerank complex multi-hop bug candidates locally with zero PyTorch, falling back cleanly to deterministic light_c1 when unavailable.",
    badge: "Cross-File Dependency Trace",
  },
  {
    index: 3,
    code: "04",
    phase: "Remove the noise",
    heading: "Keep what matters.",
    body: "Instead of dumping whole files, the evidence compiler extracts focused behavioral functions, preserves key dependencies, and folds unrelated sibling branches behind expandable handles.",
    detail: "Recorded demo trace compiles 10 candidates into a single 2,504 B Markdown packet (illustrative fixture trace; live provider token impact varies by task and host).",
    badge: "Behavioral Evidence Compiler",
  },
  {
    index: 4,
    code: "05",
    phase: "Deliver the evidence",
    heading: "Ready for your coding agent.",
    body: "The coding agent receives verified, redacted source code with exact line ranges, dependency links, and expand handles strictly within the 9,800 B inline ceiling.",
    detail: "If more context is ever needed, the agent calls expand_context on a specific handle instead of re-reading entire files.",
    badge: "Inline Zero-Spill Delivery",
  },
];

export default function HowItWorksStory() {
  const [activeChapter, setActiveChapter] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [manualInspect, setManualInspect] = useState(false);
  const [resetSignal, setResetSignal] = useState(0);
  const [isMobile, setIsMobile] = useState(false);
  const chapterRefs = useRef<Array<HTMLElement | null>>([]);
  const summaryRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const check = () => setIsMobile(window.innerWidth < 960);
    check();
    window.addEventListener("resize", check, { passive: true });
    return () => window.removeEventListener("resize", check);
  }, []);

  useEffect(() => {
    if (isMobile || manualInspect || playing) return;
    const els = chapterRefs.current.filter((el): el is HTMLElement => el !== null);
    if (!els.length) return;
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            const idx = Number(entry.target.getAttribute("data-chapter"));
            if (Number.isFinite(idx)) setActiveChapter(idx);
          }
        }
      },
      { rootMargin: "-28% 0px -46% 0px", threshold: 0.15 }
    );
    for (const el of els) io.observe(el);
    return () => io.disconnect();
  }, [isMobile, manualInspect, playing]);

  useEffect(() => {
    if (!playing || manualInspect) return;
    if (typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setPlaying(false);
      return;
    }
    const id = window.setInterval(() => {
      setActiveChapter((cur) => {
        if (cur >= CHAPTERS.length - 1) {
          setPlaying(false);
          return cur;
        }
        return cur + 1;
      });
    }, 3600);
    return () => window.clearInterval(id);
  }, [playing, manualInspect]);

  const topRanked = useMemo(() => TRACE.retrieval.candidates_final.slice(0, 5), []);
  const packetSnippet = useMemo(() => {
    const raw = TRACE.delivery?.packet_markdown ?? "";
    const lines = raw.split("\n").slice(0, 22).join("\n");
    return `${lines}\n...`;
  }, []);

  const selectChapter = (idx: number, scrollCard = false) => {
    setPlaying(false);
    setManualInspect(false);
    setResetSignal((n) => n + 1);
    setActiveChapter(idx);
    if (scrollCard && !isMobile) {
      chapterRefs.current[idx]?.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  };

  const skipToFinal = () => {
    setPlaying(false);
    setManualInspect(false);
    setResetSignal((n) => n + 1);
    setActiveChapter(CHAPTERS.length - 1);
    summaryRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
  };

  return (
    <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "1.25rem" }}>
      <div
        className="og-glass"
        style={{
          padding: "0.75rem 1rem",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "0.75rem",
          flexWrap: "wrap",
        }}
      >
        <div className="og-tabs-quiet" role="tablist" aria-label="How It Works chapters">
          {CHAPTERS.map((ch) => (
            <button
              key={ch.code}
              type="button"
              role="tab"
              aria-selected={activeChapter === ch.index}
              className="og-tab-quiet"
              onClick={() => selectChapter(ch.index, true)}
              style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem" }}
            >
              <span className="font-mono" style={{ fontSize: "0.72rem", opacity: 0.72 }}>
                {ch.code}
              </span>
              <span>{ch.phase}</span>
            </button>
          ))}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "0.4rem", flexWrap: "wrap" }}>
          <button
            type="button"
            className="og-btn og-btn-secondary og-btn-sm"
            onClick={() => {
              setManualInspect(false);
              setResetSignal((n) => n + 1);
              setPlaying((v) => !v);
            }}
            style={{ gap: "0.35rem", minHeight: "32px", fontSize: "0.78rem" }}
          >
            {playing ? <Pause size={13} aria-hidden="true" /> : <Play size={13} aria-hidden="true" />}
            <span>{playing ? "Pause" : "Auto-advance"}</span>
          </button>
          <button
            type="button"
            className="og-btn og-btn-secondary og-btn-sm"
            onClick={() => selectChapter(0, true)}
            aria-label="Replay from chapter 1"
            style={{ minHeight: "32px", paddingInline: "0.6rem" }}
          >
            <RotateCcw size={13} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="og-btn og-btn-secondary og-btn-sm"
            onClick={skipToFinal}
            style={{ gap: "0.35rem", minHeight: "32px", fontSize: "0.78rem" }}
          >
            <FastForward size={13} aria-hidden="true" />
            <span>Skip animation</span>
          </button>
        </div>
      </div>

      <div
        className="og-story-grid"
        style={{
          display: "grid",
          gridTemplateColumns: isMobile ? "minmax(0, 1fr)" : "minmax(310px, 0.76fr) minmax(0, 1.24fr)",
          gap: "1.35rem",
          alignItems: "start",
        }}
      >
        <div
          style={{
            display: "grid",
            gap: "0.95rem",
            order: isMobile ? 2 : 1,
            minWidth: 0,
          }}
        >
          {CHAPTERS.map((ch) => {
            const on = activeChapter === ch.index;
            return (
              <article
                key={ch.code}
                ref={(el) => {
                  chapterRefs.current[ch.index] = el;
                }}
                data-chapter={ch.index}
                onClick={() => selectChapter(ch.index, false)}
                style={{
                  padding: "1.25rem 1.35rem",
                  borderRadius: "var(--radius-lg)",
                  backgroundColor: on ? "rgba(8, 13, 27, 0.94)" : "rgba(5, 8, 17, 0.72)",
                  border: `1px solid ${on ? "var(--signal-line)" : "var(--border)"}`,
                  cursor: "pointer",
                  display: "grid",
                  gap: "0.6rem",
                  opacity: on ? 1 : 0.74,
                  transition:
                    "border-color var(--dur-standard) var(--ease-standard), background-color var(--dur-standard) var(--ease-standard), opacity var(--dur-standard) var(--ease-standard)",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                  <span className="font-mono" style={{ fontSize: "0.72rem", color: on ? "var(--signal-text)" : "var(--text-dim)" }}>
                    Chapter {ch.code} · {ch.phase}
                  </span>
                  <span className="og-chip font-mono" style={{ fontSize: "0.68rem" }}>
                    {ch.badge}
                  </span>
                </div>

                <h2 style={{ margin: 0, fontSize: "1.28rem", lineHeight: 1.18, fontWeight: 500 }}>
                  {ch.heading}
                </h2>

                <p style={{ margin: 0, fontSize: "0.9rem", color: "var(--text-secondary)", lineHeight: 1.58 }}>
                  {ch.body}
                </p>

                <p style={{ margin: 0, fontSize: "0.8rem", color: "var(--text-muted)", lineHeight: 1.52 }}>
                  {ch.detail}
                </p>

                {ch.index === 1 && (
                  <div
                    style={{
                      marginTop: "0.2rem",
                      padding: "0.65rem 0.8rem",
                      borderRadius: "var(--radius-md)",
                      backgroundColor: "var(--surface-sunk)",
                      border: "1px solid var(--border)",
                      display: "grid",
                      gap: "0.25rem",
                    }}
                  >
                    <span className="font-mono" style={{ fontSize: "0.68rem", color: "var(--signal-text)" }}>
                      Recorded symptom query
                    </span>
                    <span className="font-mono" style={{ fontSize: "0.76rem", color: "var(--text)" }}>
                      &ldquo;{TRACE.symptom.query}&rdquo;
                    </span>
                  </div>
                )}

                {ch.index === 2 && (
                  <div
                    style={{
                      marginTop: "0.2rem",
                      padding: "0.65rem 0.8rem",
                      borderRadius: "var(--radius-md)",
                      backgroundColor: "var(--surface-sunk)",
                      border: "1px solid var(--border)",
                      display: "grid",
                      gap: "0.3rem",
                    }}
                  >
                    <span className="font-mono" style={{ fontSize: "0.68rem", color: "var(--text-dim)" }}>
                      Recorded fixture rankings (demo-trace.json)
                    </span>
                    {topRanked.map((c) => (
                      <div
                        key={c.path}
                        className="font-mono"
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          gap: "0.5rem",
                          fontSize: "0.72rem",
                          color: c.rank <= 3 ? "var(--text-secondary)" : "var(--text-dim)",
                        }}
                      >
                        <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          #{c.rank} {c.path.split("/").slice(-1)[0]}
                        </span>
                        <span style={{ flexShrink: 0, color: c.anchor ? "var(--signal-text)" : "var(--text-dim)" }}>
                          {c.channels.join(" + ")}
                        </span>
                      </div>
                    ))}
                  </div>
                )}

                {ch.index === 4 && (
                  <div
                    ref={summaryRef}
                    style={{
                      marginTop: "0.35rem",
                      paddingTop: "0.8rem",
                      borderTop: "1px solid var(--border)",
                      display: "grid",
                      gap: "0.75rem",
                    }}
                  >
                    <div style={{ display: "grid", gap: "0.28rem", minWidth: 0 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.72rem", color: "var(--text-muted)" }}>
                        <span>Recorded inline Markdown packet</span>
                        <span className="font-mono">{TRACE.delivery.wire_bytes.toLocaleString("en-US")} B (≤ 9,800 B cap)</span>
                      </div>
                      <pre
                        className="og-code-excerpt"
                        style={{ margin: 0, padding: "0.6rem 0.7rem", fontSize: "0.69rem", maxHeight: "145px" }}
                      >
                        <code>{packetSnippet}</code>
                      </pre>
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: "0.85rem", flexWrap: "wrap" }}>
                      <a href="/setup" className="og-btn og-btn-primary og-btn-sm">
                        <span>Get started</span>
                        <span className="og-arrow" aria-hidden="true">→</span>
                      </a>
                      <a href="/docs" className="og-inline-link" style={{ fontSize: "0.8rem" }}>
                        <span>Architecture docs</span>
                        <span className="og-arrow" aria-hidden="true">→</span>
                      </a>
                    </div>
                  </div>
                )}
              </article>
            );
          })}
        </div>

        <div
          style={{
            position: isMobile ? "relative" : "sticky",
            top: isMobile ? "auto" : "calc(var(--header-h) + 1.25rem)",
            order: isMobile ? 1 : 2,
            minWidth: 0,
          }}
        >
          <FileConstellationStage
            chapterIndex={activeChapter}
            embedded
            compactStatic={isMobile}
            resetSignal={resetSignal}
            onManualInteract={() => {
              setPlaying(false);
              setManualInspect(true);
            }}
          />
        </div>
      </div>
    </div>
  );
}
