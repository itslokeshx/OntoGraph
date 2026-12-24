import { useState } from "react";
import { Shield, Cpu, Layers } from "lucide-react";

interface Stage {
  id: string;
  label: string;
  role: string;
  group: "core" | "retrieval" | "optional_ml" | "delivery";
  summary: string;
  guard: string;
}

const STAGES: Stage[] = [
  {
    id: "source",
    label: "Source code",
    role: "read-only",
    group: "core",
    summary: "Your repository stays untouched on disk. OntoGraph reads saved files strictly inside the authorized workspace boundary.",
    guard: "WorkspaceJail rejects path traversal, symlinks, non-regular files, and secret config files.",
  },
  {
    id: "index",
    label: "Local indexing",
    role: "SQLite + CAS",
    group: "core",
    summary: "Builds an incremental index under ~/.cache/ontograph/ with SHA-256 content-addressed snapshots and atomic generation swaps.",
    guard: "Reader leases prevent cleanup from deleting files held by an active query.",
  },
  {
    id: "parse",
    label: "AST + Universal Tags + SCIP",
    role: "deterministic",
    group: "core",
    summary: "Parallel Tree-sitter extracts Python, JS/JSX, and TS/TSX ASTs alongside optional Universal Tags call resolution, passive SCIP discovery, and single-scan FTS5.",
    guard: "Never executes repository code or build scripts. Unsupported languages fall back to lexical search.",
  },
  {
    id: "graph",
    label: "Typed dependency graph",
    role: "OGCSR v1",
    group: "core",
    summary: "Compiles 6 node kinds and 18 directional edge types (9 forward + 9 reverse) into immutable mmap-backed binary arrays.",
    guard: "Ambiguous or unresolved references stay isolated from trusted graph traversal.",
  },
  {
    id: "retrieve",
    label: "Task-aware retrieval",
    role: "9 intents",
    group: "retrieval",
    summary: "Routes general tasks (architecture, feature context, symbol lookup, trace/impact) to deterministic lexical + hub-dampened graph traversal.",
    guard: "Non-bug tasks never import PyTorch or LightGBM.",
  },
  {
    id: "rerank",
    label: "Pure-NumPy GNN reranking",
    role: "zero PyTorch on read path",
    group: "optional_ml",
    summary: "On locate_bug, default auto mode runs compact_gnn (float32 NumPy/SciPy, 10.54 ms cold init) on frozen 40-slot features, with optional lgb_tuned and deterministic light_c1 fallbacks.",
    guard: "Zero PyTorch imports during serving. Explicit missing overrides degrade transparently (deg: true, ranker: light_c1).",
  },
  {
    id: "pack",
    label: "Token-native context compiler",
    role: "≤ 9.8 KiB Markdown",
    group: "delivery",
    summary: "AST branch folding, docstring compaction, 1-hop bundling, concave knapsack selection, and cross-tool anti-churn render Token-Native Markdown capped below 10 KiB client spill limits.",
    guard: "Never silently drops evidence; emits folded/partial markers, untrusted flags, and opaque expansion handles.",
  },
  {
    id: "mcp",
    label: "MCP coding agent",
    role: "compact 3 / full 7 tools",
    group: "delivery",
    summary: "Delivers Markdown or JSON over STDIO (default, zero open ports) or loopback Streamable HTTP via mcp==2.4.0. Compact profile cuts schema overhead 58.1% (2,101 B vs 5,017 B).",
    guard: "Rejects unknown tool arguments, validates Host/Origin headers, and disables proxy header trust.",
  },
];

export default function ArchitectureDiagram() {
  const [activeId, setActiveId] = useState<string>("retrieve");
  const active = STAGES.find((s) => s.id === activeId) ?? STAGES[0];

  return (
    <div style={{ display: "grid", gap: "1.25rem", gridTemplateColumns: "minmax(0, 1.35fr) minmax(0, 1fr)", alignItems: "start" }} className="og-arch-grid">
      <div className="og-panel" style={{ padding: "1.1rem", display: "grid", gap: "0.45rem" }}>
        {STAGES.map((stage, i) => {
          const isSelected = stage.id === activeId;
          const isFocal = stage.id === "rerank" || stage.id === "graph";
          return (
            <div key={stage.id}>
              <button
                type="button"
                onClick={() => setActiveId(stage.id)}
                aria-pressed={isSelected}
                style={{
                  width: "100%",
                  textAlign: "left",
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: "0.75rem",
                  minHeight: "48px",
                  padding: "0.65rem 0.9rem",
                  borderRadius: "var(--radius-md)",
                  border: `1px solid ${isSelected ? "var(--accent)" : isFocal ? "var(--border-control)" : "var(--border)"}`,
                  background: isSelected ? "var(--accent-soft)" : "var(--bg)",
                  color: "var(--text)",
                  cursor: "pointer",
                  transition: "background-color 150ms cubic-bezier(0.2,0,0,1), border-color 150ms cubic-bezier(0.2,0,0,1)",
                }}
              >
                <span style={{ fontWeight: isSelected ? 600 : 500, fontSize: "0.92rem" }}>
                  {stage.label}
                </span>
                <span className="font-mono" style={{ fontSize: "0.76rem", color: isSelected ? "var(--accent-text)" : "var(--text-muted)" }}>
                  {stage.role}
                </span>
              </button>
              {i < STAGES.length - 1 && (
                <div aria-hidden="true" style={{ display: "flex", justifyContent: "center", height: "12px" }}>
                  <div style={{ width: "1px", height: "100%", background: "var(--border-control)" }} />
                </div>
              )}
            </div>
          );
        })}
      </div>

      <div className="og-panel" style={{ padding: "1.4rem", display: "grid", gap: "1rem", position: "sticky", top: "calc(var(--header-h) + 20px)" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", color: "var(--accent-text)", fontSize: "0.82rem", fontWeight: 500 }}>
          {active.group === "optional_ml" ? <Cpu size={16} aria-hidden="true" /> : <Layers size={16} aria-hidden="true" />}
          <span>{active.group === "optional_ml" ? "Bug localization only (optional ML)" : "General deterministic pipeline"}</span>
        </div>
        <h3 style={{ margin: 0, fontSize: "1.65rem", lineHeight: 1.15 }}>{active.label}</h3>
        <p style={{ margin: 0, color: "var(--text)", fontSize: "0.95rem" }}>{active.summary}</p>
        <div style={{ borderTop: "1px solid var(--border)", paddingTop: "0.85rem", display: "flex", gap: "0.55rem", alignItems: "flex-start" }}>
          <Shield size={16} aria-hidden="true" style={{ color: "var(--text-muted)", flexShrink: 0, marginTop: "3px" }} />
          <p style={{ margin: 0, fontSize: "0.85rem", color: "var(--text-muted)" }}>
            <strong style={{ color: "var(--text)" }}>Guard &amp; failure path:</strong> {active.guard}
          </p>
        </div>
      </div>

      <style>{`
        @media (max-width: 820px) {
          .og-arch-grid {
            grid-template-columns: minmax(0, 1fr) !important;
          }
        }
      `}</style>
    </div>
  );
}
