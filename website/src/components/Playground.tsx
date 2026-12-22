import { useState } from "react";
import { FileCode2, FolderGit2, Layers, TestTube2 } from "lucide-react";
import demo from "../data/playground_demo.json";

type ViewMode = "readable" | "json";

export default function Playground() {
  const [taskId, setTaskId] = useState(demo.tasks[1]?.id ?? demo.tasks[0].id);
  const [view, setView] = useState<ViewMode>("readable");
  const [showExpansion, setShowExpansion] = useState(false);

  const task = demo.tasks.find((t) => t.id === taskId) ?? demo.tasks[0];
  const packed = task.packed as Record<string, unknown>;
  const tok = (packed.tok ?? {}) as Record<string, unknown>;
  const activeSet = new Set(task.active_files);
  const testSet = new Set(task.related_tests);
  const hasExpansion = Boolean(task.expansion);

  return (
    <div className="og-panel" style={{ overflow: "hidden" }}>
      <div
        style={{
          padding: "0.85rem 1.25rem",
          borderBottom: "1px solid var(--border)",
          background: "var(--surface-sunk)",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "0.75rem",
          flexWrap: "wrap",
        }}
      >
        <div style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem", fontSize: "0.84rem", color: "var(--text-muted)" }}>
          <FolderGit2 size={15} aria-hidden="true" />
          <span>checkout-demo (precomputed with real OntoGraph {demo.engine_version}, light mode)</span>
        </div>
        <div role="tablist" aria-label="Output format" style={{ display: "flex", gap: "0.3rem" }}>
          {(["readable", "json"] as ViewMode[]).map((m) => (
            <button
              key={m}
              type="button"
              role="tab"
              aria-selected={view === m}
              onClick={() => setView(m)}
              style={{
                minHeight: "32px",
                paddingInline: "0.7rem",
                borderRadius: "var(--radius-sm)",
                fontSize: "0.8rem",
                border: `1px solid ${view === m ? "var(--text)" : "var(--border)"}`,
                background: view === m ? "var(--surface)" : "transparent",
                color: view === m ? "var(--text)" : "var(--text-muted)",
                cursor: "pointer",
              }}
            >
              {m === "readable" ? "Readable" : "MCP JSON"}
            </button>
          ))}
        </div>
      </div>

      <div style={{ padding: "1.1rem 1.25rem", borderBottom: "1px solid var(--border)", display: "flex", flexWrap: "wrap", gap: "0.45rem" }}>
        {demo.tasks.map((t) => {
          const active = t.id === taskId;
          return (
            <button
              key={t.id}
              type="button"
              aria-pressed={active}
              onClick={() => {
                setTaskId(t.id);
                setShowExpansion(false);
              }}
              style={{
                minHeight: "38px",
                paddingInline: "0.85rem",
                borderRadius: "var(--radius-md)",
                fontSize: "0.84rem",
                border: `1px solid ${active ? "var(--accent)" : "var(--border-control)"}`,
                background: active ? "var(--accent-soft)" : "var(--surface)",
                color: active ? "var(--accent-text)" : "var(--text)",
                fontWeight: active ? 500 : 400,
                cursor: "pointer",
                transition: "background-color 150ms cubic-bezier(0.2,0,0,1), border-color 150ms cubic-bezier(0.2,0,0,1)",
              }}
            >
              {t.prompt}
            </button>
          );
        })}
      </div>

      <div className="og-pg-grid" style={{ display: "grid", gridTemplateColumns: "minmax(0, 260px) minmax(0, 1fr)" }}>
        <aside
          style={{
            borderRight: "1px solid var(--border)",
            padding: "1rem 1.1rem",
            background: "var(--bg)",
          }}
        >
          <p style={{ margin: "0 0 0.65rem", fontSize: "0.8rem", fontWeight: 600, color: "var(--text-muted)" }}>
            Sample repository
          </p>
          <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: "0.28rem" }}>
            {demo.files.map((fp) => {
              const hit = activeSet.has(fp);
              const isTest = testSet.has(fp);
              return (
                <li
                  key={fp}
                  className="font-mono"
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: "0.45rem",
                    padding: "0.35rem 0.5rem",
                    borderRadius: "var(--radius-sm)",
                    fontSize: "0.75rem",
                    background: hit ? "var(--accent-soft)" : "transparent",
                    color: hit ? "var(--accent-text)" : isTest ? "var(--ok-text)" : "var(--text-muted)",
                    borderLeft: `2px solid ${hit ? "var(--accent)" : isTest ? "var(--ok-text)" : "transparent"}`,
                    transition: "background-color 180ms cubic-bezier(0.2,0,0,1), color 180ms cubic-bezier(0.2,0,0,1)",
                    overflowWrap: "anywhere",
                  }}
                >
                  {fp.startsWith("tests/") ? (
                    <TestTube2 size={13} aria-hidden="true" style={{ flexShrink: 0 }} />
                  ) : (
                    <FileCode2 size={13} aria-hidden="true" style={{ flexShrink: 0 }} />
                  )}
                  <span>{fp}</span>
                </li>
              );
            })}
          </ul>
        </aside>

        <div style={{ padding: "1.15rem 1.25rem", display: "grid", gap: "1rem", alignContent: "start", minWidth: 0 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "0.5rem" }} aria-live="polite">
            <div style={{ fontSize: "0.84rem" }}>
              <span className="font-mono" style={{ fontWeight: 500 }}>{task.tool}</span>
              <span style={{ color: "var(--text-muted)", marginLeft: "0.6rem" }}>
                status: <strong style={{ color: packed.st === "OK" ? "var(--ok-text)" : "var(--warn-text)" }}>{String(packed.st ?? "OK")}</strong>
              </span>
            </div>
            <div className="font-mono" style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>
              {String(tok.b ?? 0)} B · ~{String(tok.t ?? 0)} / {String(tok.tcap ?? 1600)} est. tokens
            </div>
          </div>

          {view === "readable" ? (
            <div style={{ display: "grid", gap: "0.85rem" }}>
              {task.active_files.length > 0 ? (
                <div>
                  <p style={{ margin: "0 0 0.4rem", fontSize: "0.82rem", fontWeight: 600 }}>Ranked context &amp; evidence</p>
                  <ol style={{ margin: 0, paddingLeft: "1.25rem", display: "grid", gap: "0.3rem", fontSize: "0.85rem" }}>
                    {task.active_files.map((fp) => (
                      <li key={fp} className="font-mono" style={{ fontSize: "0.82rem" }}>{fp}</li>
                    ))}
                  </ol>
                </div>
              ) : (
                <p style={{ margin: 0, fontSize: "0.9rem", color: "var(--text-muted)" }}>
                  No matching files found in this sample repository. OntoGraph returns explicit uncertainty (<code>NO_MATCH</code>) rather than inventing files that do not exist.
                </p>
              )}

              <div>
                <p style={{ margin: "0 0 0.35rem", fontSize: "0.82rem", fontWeight: 600 }}>Related tests</p>
                <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                  {task.related_tests.map((tf) => (
                    <span key={tf} className="font-mono" style={{ fontSize: "0.76rem", padding: "0.2rem 0.5rem", borderRadius: "var(--radius-sm)", background: "var(--ok-soft)", color: "var(--ok-text)" }}>
                      {tf}
                    </span>
                  ))}
                </div>
              </div>

              {hasExpansion && (
                <div>
                  <button
                    type="button"
                    onClick={() => setShowExpansion((v) => !v)}
                    className="og-btn og-btn-secondary"
                    style={{ minHeight: "36px", fontSize: "0.8125rem" }}
                  >
                    <Layers size={14} aria-hidden="true" />
                    <span>{showExpansion ? "Hide expanded context" : "Expand context handle"}</span>
                  </button>
                  {showExpansion && (
                    <pre className="og-code-well" style={{ margin: "0.65rem 0 0", padding: "0.85rem", maxHeight: "220px" }}>
                      <code>{JSON.stringify(task.expansion, null, 2)}</code>
                    </pre>
                  )}
                </div>
              )}
            </div>
          ) : (
            <pre className="og-code-well" style={{ margin: 0, padding: "0.9rem", maxHeight: "340px" }}>
              <code>{JSON.stringify(showExpansion && hasExpansion ? task.expansion : task.packed, null, 2)}</code>
            </pre>
          )}
        </div>
      </div>

      <style>{`
        @media (max-width: 780px) {
          .og-pg-grid {
            grid-template-columns: minmax(0, 1fr) !important;
          }
          .og-pg-grid aside {
            border-right: none !important;
            border-bottom: 1px solid var(--border);
          }
        }
      `}</style>
    </div>
  );
}
