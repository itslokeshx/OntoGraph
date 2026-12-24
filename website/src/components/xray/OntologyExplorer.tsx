import { Suspense, lazy, useCallback, useEffect, useMemo, useState } from "react";
import { LayoutGrid, Layers, RotateCcw, Search, ZoomIn, ZoomOut } from "lucide-react";
import rawTrace from "../../data/demo-trace.json";
import CodebaseXRay2D from "./CodebaseXRay2D";
import NodeInspector from "./NodeInspector";
import type { XRayCameraCommand } from "./CodebaseXRayCanvas";
import {
  ENABLED_RELATIONS,
  RELATION_STYLE,
  buildXRayLayout,
  computeNeighborhood,
  type DemoTrace,
  type RelationName,
} from "./xrayTypes";

const LazyCanvas = lazy(() => import("./CodebaseXRayCanvas"));

interface OntologyExplorerProps {
  variant?: "preview" | "full";
}

const MAX_VISIBLE_NODES = 150;

export default function OntologyExplorer({ variant = "full" }: OntologyExplorerProps) {
  const trace = rawTrace as unknown as DemoTrace;
  const layout = useMemo(() => buildXRayLayout(trace), [trace]);

  const [mounted, setMounted] = useState(false);
  const [viewMode, setViewMode] = useState<"3d" | "2d">("2d");
  const [webglFailed, setWebglFailed] = useState(false);
  const [packageOnly, setPackageOnly] = useState(true);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [activePackageId, setActivePackageId] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [allowedRelations, setAllowedRelations] = useState<Set<RelationName>>(
    () => new Set<RelationName>(ENABLED_RELATIONS)
  );
  const [camCmd, setCamCmd] = useState<XRayCameraCommand>({ seq: 0 });

  useEffect(() => {
    setMounted(true);
    const isPhone = window.innerWidth < 768;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    setViewMode(isPhone || reduced ? "2d" : "3d");

    const params = new URLSearchParams(window.location.search);
    const focus = params.get("focus");
    if (focus && layout.positions.has(focus)) {
      setPackageOnly(false);
      setSelectedId(focus);
    }
  }, [layout]);

  const signalIds = useMemo(
    () => new Set<string>(trace.retrieval.bug_path_nodes),
    [trace]
  );

  const searchMatches = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return [];
    return layout.entityNodes
      .filter(
        (n) =>
          n.label.toLowerCase().includes(q) ||
          n.qualname.toLowerCase().includes(q) ||
          (n.file ?? "").toLowerCase().includes(q)
      )
      .slice(0, 8);
  }, [layout, searchQuery]);

  const { visibleIds, activeEdgeIds } = useMemo(() => {
    if (packageOnly) {
      return { visibleIds: new Set<string>(), activeEdgeIds: new Set<string>() };
    }

    if (selectedId && layout.positions.has(selectedId)) {
      const nb = computeNeighborhood(layout, selectedId, allowedRelations, MAX_VISIBLE_NODES);
      return { visibleIds: nb.visibleIds, activeEdgeIds: nb.activeEdgeIds };
    }

    if (activePackageId) {
      const pkg = layout.packageSummaries.find((p) => p.id === activePackageId);
      if (pkg) {
        const vis = new Set<string>(pkg.nodeIds.slice(0, MAX_VISIBLE_NODES));
        const edges = new Set<string>();
        for (const e of layout.semanticEdges) {
          if (!allowedRelations.has(e.relation)) continue;
          if (vis.has(e.src) || vis.has(e.dst)) {
            edges.add(e.id);
            if (vis.size < MAX_VISIBLE_NODES) vis.add(e.src);
            if (vis.size < MAX_VISIBLE_NODES) vis.add(e.dst);
          }
        }
        return { visibleIds: vis, activeEdgeIds: edges };
      }
    }

    const bugSet = new Set<string>(trace.retrieval.bug_path_nodes.slice(0, MAX_VISIBLE_NODES));
    const bugEdges = new Set<string>();
    for (const e of layout.semanticEdges) {
      if (!allowedRelations.has(e.relation)) continue;
      if (bugSet.has(e.src) && bugSet.has(e.dst)) bugEdges.add(e.id);
    }
    return { visibleIds: bugSet, activeEdgeIds: bugEdges };
  }, [packageOnly, selectedId, activePackageId, layout, allowedRelations, trace]);

  const navigableNodes = useMemo(() => {
    if (packageOnly) return layout.entityNodes.slice(0, MAX_VISIBLE_NODES);
    return layout.entityNodes.filter((n) => visibleIds.size === 0 || visibleIds.has(n.id));
  }, [layout, visibleIds, packageOnly]);

  const selectedNode = useMemo(
    () => (selectedId ? layout.entityNodes.find((n) => n.id === selectedId) ?? null : null),
    [layout, selectedId]
  );

  const selectNode = useCallback((id: string) => {
    setPackageOnly(false);
    setActivePackageId(null);
    setSelectedId(id);
  }, []);

  const selectPackage = useCallback(
    (pkgId: string) => {
      setPackageOnly(false);
      setActivePackageId(pkgId);
      const pkg = layout.packageSummaries.find((p) => p.id === pkgId);
      setSelectedId(pkg?.nodeIds[0] ?? null);
    },
    [layout]
  );

  const toggleRelation = (rel: RelationName) => {
    setAllowedRelations((prev) => {
      const next = new Set(prev);
      if (next.has(rel)) {
        if (next.size > 1) next.delete(rel);
      } else {
        next.add(rel);
      }
      return next;
    });
  };

  const resetView = () => {
    setPackageOnly(true);
    setActivePackageId(null);
    setSelectedId(null);
    setSearchQuery("");
    setAllowedRelations(new Set<RelationName>(ENABLED_RELATIONS));
    setCamCmd((c) => ({ reset: true, seq: c.seq + 1 }));
  };

  const showBugPath = () => {
    setPackageOnly(false);
    setActivePackageId(null);
    const target =
      trace.retrieval.bug_path_nodes.find((id) => id.includes("chargeOrder")) ??
      trace.retrieval.bug_path_nodes[0] ??
      null;
    setSelectedId(target);
  };

  const handleStageKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape") {
      e.preventDefault();
      resetView();
      return;
    }
    if (e.key === "ArrowRight" || e.key === "ArrowDown") {
      e.preventDefault();
      if (!navigableNodes.length) return;
      const idx = selectedId ? navigableNodes.findIndex((n) => n.id === selectedId) : -1;
      const next = navigableNodes[(idx + 1) % navigableNodes.length];
      selectNode(next.id);
    } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!navigableNodes.length) return;
      const idx = selectedId ? navigableNodes.findIndex((n) => n.id === selectedId) : 0;
      const next = navigableNodes[(idx - 1 + navigableNodes.length) % navigableNodes.length];
      selectNode(next.id);
    }
  };

  const effective2D = !mounted || webglFailed || viewMode === "2d";
  const stageHeight = variant === "full" ? "clamp(440px, 58vh, 620px)" : "clamp(360px, 44vw, 460px)";

  return (
    <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "1rem" }}>
      <div
        className="og-glass"
        style={{
          padding: "0.9rem 1rem",
          display: "grid",
          gridTemplateColumns: "minmax(0, 1fr)",
          gap: "0.8rem",
        }}
      >
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.65rem",
          }}
        >
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "0.5rem" }}>
            <div className="og-seg" role="tablist" aria-label="Explorer scope">
              <button
                type="button"
                role="tab"
                aria-selected={packageOnly}
                className="og-seg-btn"
                onClick={() => {
                  setPackageOnly(true);
                  setActivePackageId(null);
                  setSelectedId(null);
                }}
              >
                Packages
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={!packageOnly}
                className="og-seg-btn"
                onClick={showBugPath}
              >
                Bug path
              </button>
            </div>

            <div style={{ position: "relative", minWidth: "190px", flex: "1 1 200px" }}>
              <label htmlFor={`og-search-${variant}`} className="sr-only">
                Search symbols, routes, files, or data entities
              </label>
              <Search
                size={14}
                aria-hidden="true"
                style={{
                  position: "absolute",
                  left: "0.7rem",
                  top: "50%",
                  transform: "translateY(-50%)",
                  color: "var(--text-dim)",
                  pointerEvents: "none",
                }}
              />
              <input
                id={`og-search-${variant}`}
                type="search"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search symbol, route, or file…"
                className="og-input"
                style={{ width: "100%", paddingLeft: "2.1rem", minHeight: "36px" }}
              />
              {searchMatches.length > 0 && (
                <div
                  role="listbox"
                  aria-label="Matching graph nodes"
                  style={{
                    position: "absolute",
                    left: 0,
                    right: 0,
                    top: "calc(100% + 4px)",
                    zIndex: 30,
                    background: "var(--surface-solid)",
                    border: "1px solid var(--border-strong)",
                    borderRadius: "var(--radius-md)",
                    overflow: "hidden",
                    boxShadow: "0 14px 34px rgba(0, 0, 0, 0.5)",
                  }}
                >
                  {searchMatches.map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      role="option"
                      aria-selected={m.id === selectedId}
                      onClick={() => {
                        selectNode(m.id);
                        setSearchQuery("");
                      }}
                      style={{
                        width: "100%",
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: "0.5rem",
                        padding: "0.5rem 0.75rem",
                        border: "none",
                        borderBottom: "1px solid var(--border)",
                        background: "transparent",
                        color: "var(--text)",
                        cursor: "pointer",
                        textAlign: "left",
                      }}
                    >
                      <span className="font-mono" style={{ fontSize: "0.78rem" }}>
                        {m.label}
                      </span>
                      <span style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                        {m.plane}, {m.kind}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>

          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "0.4rem" }}>
            <button
              type="button"
              className="og-btn og-btn-secondary og-btn-sm"
              onClick={() => setViewMode((v) => (v === "3d" ? "2d" : "3d"))}
              disabled={webglFailed}
              aria-pressed={effective2D}
            >
              {effective2D ? <Layers size={14} aria-hidden="true" /> : <LayoutGrid size={14} aria-hidden="true" />}
              <span>{effective2D ? "3D planes" : "2D flat"}</span>
            </button>

            {!effective2D && (
              <>
                <button
                  type="button"
                  className="og-btn og-btn-secondary og-btn-sm"
                  aria-label="Zoom in"
                  onClick={() => setCamCmd((c) => ({ zoomDelta: -1.4, seq: c.seq + 1 }))}
                >
                  <ZoomIn size={14} aria-hidden="true" />
                </button>
                <button
                  type="button"
                  className="og-btn og-btn-secondary og-btn-sm"
                  aria-label="Zoom out"
                  onClick={() => setCamCmd((c) => ({ zoomDelta: 1.4, seq: c.seq + 1 }))}
                >
                  <ZoomOut size={14} aria-hidden="true" />
                </button>
              </>
            )}

            <button
              type="button"
              className="og-btn og-btn-secondary og-btn-sm"
              onClick={resetView}
              aria-label="Reset explorer view"
            >
              <RotateCcw size={14} aria-hidden="true" />
              <span>Reset</span>
            </button>

            {variant === "preview" && (
              <a
                href={selectedId ? `/explorer?focus=${encodeURIComponent(selectedId)}` : "/explorer"}
                className="og-btn og-btn-primary og-btn-sm"
              >
                Open full explorer
              </a>
            )}
          </div>
        </div>

        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.5rem",
            paddingTop: "0.55rem",
            borderTop: "1px solid var(--border)",
          }}
        >
          <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem" }} role="group" aria-label="Filter by relation">
            {ENABLED_RELATIONS.map((rel) => {
              const on = allowedRelations.has(rel);
              const st = RELATION_STYLE[rel];
              return (
                <button
                  key={rel}
                  type="button"
                  aria-pressed={on}
                  onClick={() => toggleRelation(rel)}
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: "0.35rem",
                    padding: "0.22rem 0.6rem",
                    borderRadius: "var(--radius-pill)",
                    fontSize: "0.74rem",
                    border: `1px solid ${on ? "var(--structure-line)" : "var(--border)"}`,
                    background: on ? "var(--structure-soft)" : "transparent",
                    color: on ? "var(--text)" : "var(--text-dim)",
                    cursor: "pointer",
                  }}
                >
                  <svg width="16" height="6" viewBox="0 0 16 6" aria-hidden="true">
                    <line
                      x1="0"
                      y1="3"
                      x2="16"
                      y2="3"
                      stroke={on ? st.cssColor : "#5c6478"}
                      strokeWidth="1.6"
                      strokeDasharray={st.svgDash || undefined}
                    />
                  </svg>
                  <span>{st.label}</span>
                </button>
              );
            })}
          </div>

          <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-dim)" }}>
            {packageOnly
              ? `${layout.packageSummaries.length} packages`
              : `${visibleIds.size} of ${layout.entityNodes.length} nodes (cap ${MAX_VISIBLE_NODES})`}
          </span>
        </div>
      </div>

      <div
        className="og-glass og-explorer-grid"
        style={{
          display: "grid",
          gridTemplateColumns: "minmax(0, 1.45fr) minmax(0, 0.9fr)",
          overflow: "hidden",
        }}
      >
        <div
          tabIndex={0}
          onKeyDown={handleStageKeyDown}
          aria-label="Interactive codebase planes. Use arrow keys to step through nodes and Escape to reset."
          style={{
            position: "relative",
            borderRight: "1px solid var(--border)",
            background: "rgba(5, 6, 10, 0.78)",
            minWidth: 0,
          }}
        >
          {effective2D ? (
            <CodebaseXRay2D
              trace={trace}
              layout={layout}
              visibleIds={visibleIds}
              activeEdgeIds={activeEdgeIds}
              signalIds={signalIds}
              selectedId={selectedId}
              packageOnly={packageOnly}
              allowedRelations={allowedRelations}
              onSelectNode={selectNode}
              onSelectPackage={selectPackage}
            />
          ) : (
            <Suspense
              fallback={
                <CodebaseXRay2D
                  trace={trace}
                  layout={layout}
                  visibleIds={visibleIds}
                  activeEdgeIds={activeEdgeIds}
                  signalIds={signalIds}
                  selectedId={selectedId}
                  packageOnly={packageOnly}
                  allowedRelations={allowedRelations}
                  onSelectNode={selectNode}
                  onSelectPackage={selectPackage}
                />
              }
            >
              <LazyCanvas
                mode="explorer"
                trace={trace}
                layout={layout}
                visibleIds={visibleIds}
                activeEdgeIds={activeEdgeIds}
                signalIds={signalIds}
                selectedId={selectedId}
                packageOnly={packageOnly}
                allowedRelations={allowedRelations}
                cameraCommand={camCmd}
                heightCss={stageHeight}
                onSelectNode={selectNode}
                onSelectPackage={selectPackage}
                onWebGLFail={() => {
                  setWebglFailed(true);
                  setViewMode("2d");
                }}
              />
            </Suspense>
          )}

          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              justifyContent: "space-between",
              gap: "0.5rem",
              padding: "0.55rem 0.9rem",
              borderTop: "1px solid var(--border)",
              fontSize: "0.74rem",
              color: "var(--text-muted)",
              background: "rgba(5, 6, 10, 0.85)",
            }}
          >
            <span>
              {effective2D
                ? "Click any tile or node. Arrow keys navigate, Escape resets."
                : "Drag to orbit, Ctrl+scroll or +/- to zoom, click any tile or node."}
            </span>
            <span className="font-mono" style={{ color: "var(--text-dim)" }}>
              CO_CHANGE hidden (disabled in v1)
            </span>
          </div>
        </div>

        <NodeInspector
          node={selectedNode}
          layout={layout}
          signalIds={signalIds}
          onSelectNode={selectNode}
          onClose={selectedId ? () => setSelectedId(null) : undefined}
        />
      </div>

      <style>{`
        @media (max-width: 900px) {
          .og-explorer-grid {
            grid-template-columns: minmax(0, 1fr) !important;
          }
          .og-explorer-grid > div:first-child {
            border-right: none !important;
            border-bottom: 1px solid var(--border);
          }
        }
      `}</style>
    </div>
  );
}
