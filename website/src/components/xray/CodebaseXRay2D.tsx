import { useMemo } from "react";
import {
  PLANE_ORDER,
  RELATION_STYLE,
  type DemoTrace,
  type PlaneName,
  type RelationName,
  type XRayLayout,
} from "./xrayTypes";

interface CodebaseXRay2DProps {
  trace: DemoTrace;
  layout: XRayLayout;
  visibleIds: Set<string>;
  activeEdgeIds: Set<string>;
  signalIds: Set<string>;
  selectedId: string | null;
  packageOnly: boolean;
  allowedRelations: Set<RelationName>;
  demoScene?: number;
  onSelectNode: (id: string) => void;
  onSelectPackage: (pkgId: string) => void;
}

export default function CodebaseXRay2D({
  trace,
  layout,
  visibleIds,
  activeEdgeIds,
  signalIds,
  selectedId,
  packageOnly,
  allowedRelations,
  demoScene,
  onSelectNode,
  onSelectPackage,
}: CodebaseXRay2DProps) {
  const byPlane = useMemo(() => {
    const map: Record<PlaneName, typeof layout.entityNodes> = {
      Interface: [],
      Routes: [],
      Code: [],
      Data: [],
    };
    for (const n of layout.entityNodes) {
      if (!packageOnly && visibleIds.size > 0 && !visibleIds.has(n.id)) continue;
      const pl = layout.positions.get(n.id)?.plane ?? "Code";
      map[pl].push(n);
    }
    return map;
  }, [layout, visibleIds, packageOnly]);

  const activeEdges = useMemo(
    () =>
      layout.semanticEdges.filter(
        (e) =>
          allowedRelations.has(e.relation) &&
          (activeEdgeIds.size === 0 || activeEdgeIds.has(e.id))
      ),
    [layout, allowedRelations, activeEdgeIds]
  );

  const rankedByPath = useMemo(() => {
    const m = new Map<string, { rank: number; score: number }>();
    for (const r of trace.retrieval.candidates_final) {
      m.set(r.path, { rank: r.rank, score: r.score });
    }
    return m;
  }, [trace]);

  return (
    <div
      role="region"
      aria-label="Layered codebase schematic (2D view)"
      style={{
        display: "grid",
        gridTemplateColumns: "minmax(0, 1fr)",
        gap: "0.75rem",
        padding: "1rem",
        background: "rgba(5, 6, 10, 0.86)",
        minHeight: "360px",
      }}
    >
      {packageOnly ? (
        <div style={{ display: "grid", gap: "0.75rem" }}>
          <div style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>
            Packages in this snapshot — select one to expand its planes and relations
          </div>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))",
              gap: "0.75rem",
            }}
          >
            {layout.packageSummaries.map((pkg) => {
              const hasSignal = pkg.nodeIds.some((id) => signalIds.has(id));
              return (
                <button
                  key={pkg.id}
                  type="button"
                  onClick={() => onSelectPackage(pkg.id)}
                  style={{
                    textAlign: "left",
                    padding: "0.95rem 1rem",
                    borderRadius: "var(--radius-md)",
                    border: `1px solid ${hasSignal ? "var(--signal-line)" : "var(--structure-line)"}`,
                    background: hasSignal ? "var(--signal-soft)" : "var(--structure-soft)",
                    color: "var(--text)",
                    cursor: "pointer",
                    display: "grid",
                    gap: "0.3rem",
                  }}
                >
                  <span className="font-mono" style={{ fontSize: "0.86rem", fontWeight: 500 }}>
                    {pkg.name}
                  </span>
                  <span style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                    {pkg.plane} plane, {pkg.fileCount} files, {pkg.symbolCount} symbols
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      ) : (
        PLANE_ORDER.map((plane) => {
          const nodes = byPlane[plane];
          const tiles = layout.fileTiles.filter(
            (t) =>
              t.plane === plane &&
              t.memberIds.some((id) => visibleIds.size === 0 || visibleIds.has(id))
          );

          return (
            <div
              key={plane}
              style={{
                border: "1px solid var(--border)",
                borderRadius: "var(--radius-md)",
                padding: "0.75rem 0.9rem",
                background: "rgba(11, 14, 22, 0.62)",
                display: "grid",
                gridTemplateColumns: "minmax(0, 1fr)",
                gap: "0.55rem",
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: "0.5rem",
                }}
              >
                <span style={{ fontSize: "0.8rem", fontWeight: 500, color: "var(--structure-text)" }}>
                  {plane}
                </span>
                <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-dim)" }}>
                  {nodes.length} nodes
                </span>
              </div>

              {tiles.length === 0 ? (
                <div style={{ fontSize: "0.78rem", color: "var(--text-dim)" }}>
                  No matching nodes in this plane
                </div>
              ) : (
                <div style={{ display: "flex", flexWrap: "wrap", gap: "0.55rem" }}>
                  {tiles.map((tile) => {
                    const tileNodes = nodes.filter((n) => tile.memberIds.includes(n.id));
                    if (!tileNodes.length) return null;
                    const rankInfo = tile.file ? rankedByPath.get(tile.file) : undefined;
                    return (
                      <div
                        key={tile.id}
                        style={{
                          border: "1px solid var(--border)",
                          borderRadius: "var(--radius-sm)",
                          padding: "0.45rem 0.55rem",
                          background: "rgba(5, 6, 10, 0.72)",
                          display: "grid",
                          gap: "0.35rem",
                          minWidth: 0,
                          maxWidth: "100%",
                        }}
                      >
                        <div
                          style={{
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "space-between",
                            gap: "0.5rem",
                          }}
                        >
                          <span
                            className="font-mono"
                            style={{ fontSize: "0.7rem", color: "var(--text-dim)" }}
                          >
                            {tile.label}
                          </span>
                          {demoScene === 4 && rankInfo && (
                            <span
                              className="font-mono"
                              style={{ fontSize: "0.68rem", color: "var(--signal-text)" }}
                            >
                              #{rankInfo.rank}
                            </span>
                          )}
                        </div>
                        <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem" }}>
                          {tileNodes.map((n) => {
                            const isSelected = n.id === selectedId;
                            const isSignal = signalIds.has(n.id);
                            const isUnres = n.kind === "UNRESOLVED";
                            return (
                              <button
                                key={n.id}
                                type="button"
                                onClick={() => onSelectNode(n.id)}
                                aria-pressed={isSelected}
                                className="font-mono"
                                style={{
                                  padding: "0.26rem 0.55rem",
                                  borderRadius: "var(--radius-sm)",
                                  fontSize: "0.74rem",
                                  cursor: "pointer",
                                  borderStyle: isUnres ? "dashed" : "solid",
                                  borderWidth: "1px",
                                  borderColor: isSelected
                                    ? "var(--text)"
                                    : isUnres
                                      ? "var(--border-control)"
                                      : isSignal
                                        ? "var(--signal-line)"
                                        : "var(--structure-line)",
                                  background: isUnres
                                    ? "transparent"
                                    : isSignal
                                      ? "var(--signal-soft)"
                                      : "var(--structure-soft)",
                                  color: isUnres
                                    ? "var(--text-muted)"
                                    : isSignal
                                      ? "var(--signal-text)"
                                      : "var(--text)",
                                  maxWidth: "100%",
                                  overflow: "hidden",
                                  textOverflow: "ellipsis",
                                  whiteSpace: "nowrap",
                                }}
                              >
                                {n.label}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })
      )}

      {!packageOnly && activeEdges.length > 0 && (
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: "0.5rem 0.9rem",
            paddingTop: "0.35rem",
            borderTop: "1px solid var(--border)",
            fontSize: "0.74rem",
            color: "var(--text-muted)",
          }}
        >
          {Array.from(new Set(activeEdges.map((e) => e.relation))).map((rel) => {
            const st = RELATION_STYLE[rel];
            return (
              <span
                key={rel}
                style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem" }}
              >
                <svg width="20" height="6" viewBox="0 0 20 6" aria-hidden="true">
                  <line
                    x1="0"
                    y1="3"
                    x2="20"
                    y2="3"
                    stroke={st.cssColor}
                    strokeWidth="1.6"
                    strokeDasharray={st.svgDash || undefined}
                  />
                </svg>
                <span>{st.label}</span>
              </span>
            );
          })}
          <span style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem" }}>
            <svg width="20" height="6" viewBox="0 0 20 6" aria-hidden="true">
              <line
                x1="0"
                y1="3"
                x2="20"
                y2="3"
                stroke="#8a91a5"
                strokeWidth="1.4"
                strokeDasharray="3 4"
              />
            </svg>
            <span>Unresolved (hollow)</span>
          </span>
        </div>
      )}
    </div>
  );
}
