import { AnimatePresence, motion } from "motion/react";
import { X } from "lucide-react";
import {
  RELATION_STYLE,
  type TraceEdge,
  type TraceNode,
  type XRayLayout,
} from "./xrayTypes";

interface NodeInspectorProps {
  node: TraceNode | null;
  layout: XRayLayout;
  signalIds: Set<string>;
  onSelectNode: (id: string) => void;
  onClose?: () => void;
}

export default function NodeInspector({
  node,
  layout,
  signalIds,
  onSelectNode,
  onClose,
}: NodeInspectorProps) {
  const byId = new Map(layout.entityNodes.map((n) => [n.id, n]));

  const relations: Array<{
    edge: TraceEdge;
    other: TraceNode;
    direction: "upstream" | "downstream";
  }> = [];

  if (node) {
    for (const e of layout.semanticEdges) {
      if (e.src === node.id && byId.has(e.dst)) {
        relations.push({ edge: e, other: byId.get(e.dst)!, direction: "downstream" });
      } else if (e.dst === node.id && byId.has(e.src)) {
        relations.push({ edge: e, other: byId.get(e.src)!, direction: "upstream" });
      }
    }
  }

  const upstream = relations.filter((r) => r.direction === "upstream");
  const downstream = relations.filter((r) => r.direction === "downstream");

  return (
    <aside
      aria-label="Node inspector"
      style={{
        display: "flex",
        flexDirection: "column",
        minWidth: 0,
        height: "100%",
        background: "rgba(9, 11, 18, 0.88)",
      }}
    >
      <AnimatePresence mode="wait">
        {!node ? (
          <motion.div
            key="empty"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.15 }}
            style={{
              padding: "1.5rem",
              display: "grid",
              gap: "0.75rem",
              alignContent: "start",
              color: "var(--text-muted)",
              fontSize: "0.88rem",
            }}
          >
            <p style={{ margin: 0, color: "var(--text)", fontWeight: 500 }}>
              Select a package or symbol
            </p>
            <p style={{ margin: 0 }}>
              Click any tile or node on the planes to inspect its path, line range, confirmed and
              unresolved relations, and redacted source excerpt.
            </p>
          </motion.div>
        ) : (
          <motion.div
            key={node.id}
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
            style={{
              padding: "1.35rem 1.4rem",
              display: "grid",
              gap: "1.05rem",
              alignContent: "start",
              overflowY: "auto",
              minWidth: 0,
            }}
          >
            <div style={{ display: "grid", gap: "0.35rem", minWidth: 0 }}>
              <div
                style={{
                  display: "flex",
                  alignItems: "flex-start",
                  justifyContent: "space-between",
                  gap: "0.5rem",
                }}
              >
                <motion.h3
                  layoutId={`node-title-${node.id}`}
                  className="font-mono"
                  style={{
                    margin: 0,
                    fontSize: "1rem",
                    fontWeight: 500,
                    color: "var(--text)",
                    wordBreak: "break-word",
                  }}
                >
                  {node.label}
                </motion.h3>
                {onClose && (
                  <button
                    type="button"
                    onClick={onClose}
                    aria-label="Close inspector"
                    style={{
                      width: "28px",
                      height: "28px",
                      borderRadius: "var(--radius-sm)",
                      border: "1px solid var(--border)",
                      background: "transparent",
                      color: "var(--text-muted)",
                      display: "inline-flex",
                      alignItems: "center",
                      justifyContent: "center",
                      cursor: "pointer",
                      flexShrink: 0,
                    }}
                  >
                    <X size={14} aria-hidden="true" />
                  </button>
                )}
              </div>

              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem" }}>
                <span
                  className={`og-chip ${
                    node.kind === "UNRESOLVED"
                      ? ""
                      : signalIds.has(node.id)
                        ? "og-chip-signal"
                        : "og-chip-structure"
                  }`}
                >
                  {node.kind}
                </span>
                <span className="og-chip">{node.plane} plane</span>
                {node.kind === "UNRESOLVED" && <span className="og-chip">Unconfirmed</span>}
              </div>

              {node.file && (
                <div
                  className="font-mono"
                  style={{
                    fontSize: "0.75rem",
                    color: "var(--text-muted)",
                    wordBreak: "break-all",
                    marginTop: "0.15rem",
                  }}
                >
                  {node.file}
                  {node.line_start > 0
                    ? `:${node.line_start}${node.line_end > node.line_start ? `-${node.line_end}` : ""}`
                    : ""}
                </div>
              )}
            </div>

            <div
              style={{
                borderTop: "1px solid var(--border)",
                paddingTop: "0.85rem",
                display: "grid",
                gap: "0.7rem",
                minWidth: 0,
              }}
            >
              <div style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>
                Upstream ({upstream.length}) and downstream ({downstream.length})
              </div>

              {relations.length === 0 ? (
                <div style={{ fontSize: "0.8rem", color: "var(--text-dim)" }}>
                  No semantic edges for active filters.
                </div>
              ) : (
                <div style={{ display: "grid", gap: "0.3rem", maxHeight: "190px", overflowY: "auto" }}>
                  {relations.map(({ edge, other, direction }) => {
                    const st = RELATION_STYLE[edge.relation];
                    const isUncertain = !edge.trusted || other.kind === "UNRESOLVED";
                    return (
                      <button
                        key={`${edge.id}-${direction}`}
                        type="button"
                        onClick={() => onSelectNode(other.id)}
                        style={{
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "space-between",
                          gap: "0.6rem",
                          width: "100%",
                          padding: "0.42rem 0.55rem",
                          borderRadius: "var(--radius-sm)",
                          border: `1px ${isUncertain ? "dashed" : "solid"} var(--border)`,
                          background: "rgba(5, 6, 10, 0.52)",
                          color: "var(--text)",
                          cursor: "pointer",
                          textAlign: "left",
                          minWidth: 0,
                        }}
                      >
                        <span
                          className="font-mono"
                          style={{
                            fontSize: "0.76rem",
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                            whiteSpace: "nowrap",
                            color: isUncertain ? "var(--text-muted)" : "var(--text)",
                          }}
                        >
                          {direction === "upstream" ? "← " : "→ "}
                          {other.label}
                        </span>
                        <span
                          className="font-mono"
                          style={{
                            fontSize: "0.69rem",
                            color: isUncertain
                              ? "var(--text-dim)"
                              : signalIds.has(other.id) && signalIds.has(node.id)
                                ? "var(--signal-text)"
                                : st.cssColor,
                            flexShrink: 0,
                          }}
                        >
                          {st.label} ({isUncertain ? "unresolved" : edge.confidence.toFixed(2)})
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>

            <div
              style={{
                borderTop: "1px solid var(--border)",
                paddingTop: "0.85rem",
                display: "grid",
                gap: "0.45rem",
                minWidth: 0,
              }}
            >
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "baseline",
                  gap: "0.5rem",
                }}
              >
                <span style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>
                  Redacted excerpt
                </span>
                {node.excerpt && (
                  <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-dim)" }}>
                    L{node.excerpt.line_start}-L{node.excerpt.line_end}
                  </span>
                )}
              </div>

              {node.excerpt ? (
                <pre
                  className="og-code-well"
                  style={{
                    margin: 0,
                    padding: "0.75rem 0.85rem",
                    fontSize: "0.74rem",
                    lineHeight: 1.58,
                    maxHeight: "220px",
                    overflow: "auto",
                    whiteSpace: "pre",
                  }}
                >
                  <code>{node.excerpt.code}</code>
                </pre>
              ) : (
                <div style={{ fontSize: "0.78rem", color: "var(--text-dim)" }}>
                  Unresolved external reference — no local source file in snapshot.
                </div>
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </aside>
  );
}
