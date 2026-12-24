export type PlaneName = "Interface" | "Routes" | "Code" | "Data";

export type NodeKindName =
  | "PACKAGE"
  | "FILE"
  | "SYMBOL"
  | "ROUTE"
  | "DATA_ENTITY"
  | "UNRESOLVED";

export type RelationName =
  | "CONTAINS"
  | "IMPORTS"
  | "CALLS"
  | "INHERITS"
  | "UI_LINK"
  | "HTTP_LINK"
  | "ACCESSES_DATA"
  | "TESTS";

export interface ExcerptInfo {
  path: string;
  line_start: number;
  line_end: number;
  code: string;
}

export interface TraceNode {
  id: string;
  kind: NodeKindName;
  subtype: string;
  qualname: string;
  label: string;
  file: string | null;
  package: string;
  plane: PlaneName | "Group";
  line_start: number;
  line_end: number;
  excerpt: ExcerptInfo | null;
}

export interface TraceEdge {
  id: string;
  src: string;
  dst: string;
  relation: RelationName;
  subtype: string;
  confidence: number;
  tier: string;
  trusted: boolean;
  source_file: string;
}

export interface RankedCandidate {
  rank: number;
  path: string;
  score: number;
  c1_rank?: number;
  lexical_score?: number;
  graph_score?: number;
  anchor?: boolean;
  protected?: boolean;
  channels: string[];
  reasons?: string[];
}

export interface DemoTrace {
  label: string;
  engine_version: string;
  snapshot_id: string;
  generation: number;
  sync_ms: number;
  indexed_files: number;
  disabled_relations: string[];
  plane_notes: string[];
  symptom: {
    query: string;
    stack: string;
  };
  graph: {
    nodes: TraceNode[];
    edges: TraceEdge[];
  };
  retrieval: {
    ranker: string;
    mode: string;
    lanes: {
      direct_anchors: string[];
      text_search: string[];
      graph: string[];
      recovery: string[];
    };
    candidates_c1: RankedCandidate[];
    candidates_final: RankedCandidate[];
    bug_path_nodes: string[];
  };
  delivery: {
    wire_bytes: number;
    est_tokens: number;
    packet_markdown: string;
    packet_paths: string[];
  };
}

export const PLANE_ORDER: PlaneName[] = ["Interface", "Routes", "Code", "Data"];

export const PLANE_Y: Record<PlaneName, number> = {
  Interface: 1.65,
  Routes: 0.55,
  Code: -0.55,
  Data: -1.65,
};

export const ENABLED_RELATIONS: RelationName[] = [
  "UI_LINK",
  "HTTP_LINK",
  "CALLS",
  "ACCESSES_DATA",
  "IMPORTS",
  "INHERITS",
  "TESTS",
];

export const RELATION_STYLE: Record<
  RelationName,
  {
    label: string;
    dash: [number, number] | null;
    svgDash: string;
    colorHex: number;
    signalHex: number;
    cssColor: string;
  }
> = {
  UI_LINK: {
    label: "UI link",
    dash: [0.06, 0.06],
    svgDash: "3 3",
    colorHex: 0xa8d6ff,
    signalHex: 0xff8c66,
    cssColor: "#a8d6ff",
  },
  HTTP_LINK: {
    label: "HTTP link",
    dash: [0.16, 0.07],
    svgDash: "8 4",
    colorHex: 0x86c5ff,
    signalHex: 0xff5d2e,
    cssColor: "#86c5ff",
  },
  CALLS: {
    label: "Calls",
    dash: null,
    svgDash: "",
    colorHex: 0xc5cad4,
    signalHex: 0xff5d2e,
    cssColor: "#c5cad4",
  },
  ACCESSES_DATA: {
    label: "Data access",
    dash: [0.11, 0.06],
    svgDash: "6 3",
    colorHex: 0xff9c54,
    signalHex: 0xff5d2e,
    cssColor: "#ff9c54",
  },
  IMPORTS: {
    label: "Imports",
    dash: null,
    svgDash: "",
    colorHex: 0x6f7787,
    signalHex: 0xd96e4b,
    cssColor: "#888e9c",
  },
  INHERITS: {
    label: "Inherits",
    dash: [0.2, 0.05],
    svgDash: "10 3",
    colorHex: 0x86c5ff,
    signalHex: 0xff8c66,
    cssColor: "#86c5ff",
  },
  TESTS: {
    label: "Tests",
    dash: [0.04, 0.08],
    svgDash: "2 5",
    colorHex: 0x7b8394,
    signalHex: 0xe68463,
    cssColor: "#888e9c",
  },
  CONTAINS: {
    label: "Contains",
    dash: null,
    svgDash: "",
    colorHex: 0x2c3650,
    signalHex: 0x994b34,
    cssColor: "#5c6478",
  },
};

export interface PlaneTile {
  id: string;
  label: string;
  file: string | null;
  kind: "PACKAGE" | "FILE";
  plane: PlaneName;
  pkg: string;
  x: number;
  y: number;
  z: number;
  w: number;
  d: number;
  memberIds: string[];
}

export interface NodePosition {
  id: string;
  node: TraceNode;
  plane: PlaneName;
  x: number;
  y: number;
  z: number;
}

export interface XRayLayout {
  positions: Map<string, NodePosition>;
  fileTiles: PlaneTile[];
  packageTiles: PlaneTile[];
  entityNodes: TraceNode[];
  semanticEdges: TraceEdge[];
  packageSummaries: Array<{
    id: string;
    name: string;
    plane: PlaneName;
    fileCount: number;
    symbolCount: number;
    nodeIds: string[];
    x: number;
    y: number;
    z: number;
  }>;
}

export function normalizePlane(p: PlaneName | "Group"): PlaneName {
  if (p === "Interface" || p === "Routes" || p === "Code" || p === "Data") return p;
  return "Code";
}

export function buildXRayLayout(trace: DemoTrace): XRayLayout {
  const nodes = trace.graph.nodes;
  const edges = trace.graph.edges;
  const byId = new Map(nodes.map((n) => [n.id, n]));

  const entityNodes = nodes.filter(
    (n) =>
      n.kind === "SYMBOL" ||
      n.kind === "ROUTE" ||
      n.kind === "DATA_ENTITY" ||
      n.kind === "UNRESOLVED"
  );

  const semanticEdges = edges.filter(
    (e) =>
      e.relation !== "CONTAINS" &&
      byId.has(e.src) &&
      byId.has(e.dst)
  );

  const entityByPlane: Record<PlaneName, TraceNode[]> = {
    Interface: [],
    Routes: [],
    Code: [],
    Data: [],
  };

  const keptUnresolvedIds = new Set<string>();
  const unresolvedSorted = entityNodes.filter((n) => n.kind === "UNRESOLVED");
  for (const u of unresolvedSorted) {
    if (
      u.label.includes("externalStripeSdk") ||
      u.label.includes("smtpTransport") ||
      u.label === "captureIntent" ||
      u.label === "sendMail" ||
      u.label === "fetch"
    ) {
      keptUnresolvedIds.add(u.id);
    }
  }
  for (const u of unresolvedSorted) {
    if (keptUnresolvedIds.size < 5) keptUnresolvedIds.add(u.id);
  }

  const visibleEntities = entityNodes.filter(
    (n) => n.kind !== "UNRESOLVED" || keptUnresolvedIds.has(n.id)
  );

  const filteredDataEntities = visibleEntities.filter(
    (n) => !(n.kind === "DATA_ENTITY" && (n.file ?? "").endsWith("package.json"))
  );

  for (const n of filteredDataEntities) {
    const plane = normalizePlane(n.plane);
    entityByPlane[plane].push(n);
  }

  const positions = new Map<string, NodePosition>();
  const fileTiles: PlaneTile[] = [];
  const packageTiles: PlaneTile[] = [];

  for (const plane of PLANE_ORDER) {
    const list = entityByPlane[plane];
    const groups = new Map<string, TraceNode[]>();
    for (const n of list) {
      const gKey = n.file ?? `${plane}:${n.package}`;
      const arr = groups.get(gKey) ?? [];
      arr.push(n);
      groups.set(gKey, arr);
    }

    const groupKeys = Array.from(groups.keys()).sort();
    const cols = Math.max(1, Math.min(4, Math.ceil(Math.sqrt(groupKeys.length * 1.4))));
    const rows = Math.max(1, Math.ceil(groupKeys.length / cols));
    const spanX = 4.6;
    const spanZ = 2.5;
    const cellW = spanX / cols;
    const cellD = spanZ / rows;

    const pkgBounds = new Map<
      string,
      { minX: number; maxX: number; minZ: number; maxZ: number; members: string[] }
    >();

    groupKeys.forEach((gk, gIdx) => {
      const members = groups.get(gk)!;
      const col = gIdx % cols;
      const row = Math.floor(gIdx / cols);
      const cx = -spanX / 2 + cellW * (col + 0.5);
      const cz = -spanZ / 2 + cellD * (row + 0.5);
      const tileW = Math.max(0.75, cellW - 0.24);
      const tileD = Math.max(0.58, cellD - 0.22);
      const y = PLANE_Y[plane];
      const pkg = members[0].package;

      const fileLabel = gk.includes("/") ? gk.split("/").pop() ?? gk : gk;
      fileTiles.push({
        id: `tile:file:${plane}:${gk}`,
        label: fileLabel,
        file: members[0].file,
        kind: "FILE",
        plane,
        pkg,
        x: cx,
        y,
        z: cz,
        w: tileW,
        d: tileD,
        memberIds: members.map((m) => m.id),
      });

      const b = pkgBounds.get(pkg) ?? {
        minX: Infinity,
        maxX: -Infinity,
        minZ: Infinity,
        maxZ: -Infinity,
        members: [],
      };
      b.minX = Math.min(b.minX, cx - tileW / 2);
      b.maxX = Math.max(b.maxX, cx + tileW / 2);
      b.minZ = Math.min(b.minZ, cz - tileD / 2);
      b.maxZ = Math.max(b.maxZ, cz + tileD / 2);
      b.members.push(...members.map((m) => m.id));
      pkgBounds.set(pkg, b);

      const mCols = Math.max(1, Math.ceil(Math.sqrt(members.length)));
      const mRows = Math.max(1, Math.ceil(members.length / mCols));
      members.forEach((m, mIdx) => {
        const mc = mIdx % mCols;
        const mr = Math.floor(mIdx / mCols);
        const ox =
          mCols === 1 ? 0 : ((mc / (mCols - 1)) - 0.5) * Math.min(tileW * 0.62, 0.72);
        const oz =
          mRows === 1 ? 0 : ((mr / (mRows - 1)) - 0.5) * Math.min(tileD * 0.58, 0.45);
        positions.set(m.id, {
          id: m.id,
          node: m,
          plane,
          x: cx + ox,
          y: y + 0.08,
          z: cz + oz,
        });
      });
    });

    for (const [pkg, b] of pkgBounds.entries()) {
      packageTiles.push({
        id: `tile:pkg:${plane}:${pkg}`,
        label: pkg.replace(/^packages\//, "@demo/"),
        file: null,
        kind: "PACKAGE",
        plane,
        pkg,
        x: (b.minX + b.maxX) / 2,
        y: PLANE_Y[plane],
        z: (b.minZ + b.maxZ) / 2,
        w: b.maxX - b.minX + 0.2,
        d: b.maxZ - b.minZ + 0.18,
        memberIds: b.members,
      });
    }
  }

  const pkgGroups = new Map<string, TraceNode[]>();
  for (const n of filteredDataEntities) {
    const arr = pkgGroups.get(n.package) ?? [];
    arr.push(n);
    pkgGroups.set(n.package, arr);
  }

  const packageSummaries = Array.from(pkgGroups.entries())
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([pkg, members]) => {
      const files = new Set(members.map((m) => m.file).filter(Boolean));
      const planeCounts = new Map<PlaneName, number>();
      let sx = 0;
      let sy = 0;
      let sz = 0;
      let cnt = 0;
      for (const m of members) {
        const pos = positions.get(m.id);
        if (pos) {
          sx += pos.x;
          sy += pos.y;
          sz += pos.z;
          cnt++;
          planeCounts.set(pos.plane, (planeCounts.get(pos.plane) ?? 0) + 1);
        }
      }
      let bestPlane: PlaneName = "Code";
      let bestCnt = -1;
      for (const [pl, c] of planeCounts.entries()) {
        if (c > bestCnt) {
          bestCnt = c;
          bestPlane = pl;
        }
      }
      return {
        id: `pkg:${pkg}`,
        name: pkg.replace(/^packages\//, "@demo/"),
        plane: bestPlane,
        fileCount: files.size,
        symbolCount: members.filter((m) => m.kind !== "UNRESOLVED").length,
        nodeIds: members.map((m) => m.id),
        x: cnt ? sx / cnt : 0,
        y: cnt ? sy / cnt : PLANE_Y[bestPlane],
        z: cnt ? sz / cnt : 0,
      };
    });

  const validIds = new Set(positions.keys());
  const cleanedEdges = semanticEdges.filter((e) => validIds.has(e.src) && validIds.has(e.dst));

  return {
    positions,
    fileTiles,
    packageTiles,
    entityNodes: filteredDataEntities,
    semanticEdges: cleanedEdges,
    packageSummaries,
  };
}

export function computeNeighborhood(
  layout: XRayLayout,
  focusId: string | null,
  allowedRelations: Set<RelationName>,
  maxVisible = 150
): {
  visibleIds: Set<string>;
  upstreamIds: Set<string>;
  downstreamIds: Set<string>;
  activeEdgeIds: Set<string>;
} {
  const visibleIds = new Set<string>();
  const upstreamIds = new Set<string>();
  const downstreamIds = new Set<string>();
  const activeEdgeIds = new Set<string>();

  if (!focusId || !layout.positions.has(focusId)) {
    return { visibleIds, upstreamIds, downstreamIds, activeEdgeIds };
  }

  visibleIds.add(focusId);

  const bfs = (dir: "up" | "down") => {
    const queue: Array<{ id: string; depth: number }> = [{ id: focusId, depth: 0 }];
    const seen = new Set<string>([focusId]);
    while (queue.length && visibleIds.size < maxVisible) {
      const cur = queue.shift()!;
      if (cur.depth >= 3) continue;
      for (const e of layout.semanticEdges) {
        if (!allowedRelations.has(e.relation)) continue;
        const match = dir === "down" ? e.src === cur.id : e.dst === cur.id;
        if (!match) continue;
        const next = dir === "down" ? e.dst : e.src;
        activeEdgeIds.add(e.id);
        if (!seen.has(next) && visibleIds.size < maxVisible) {
          seen.add(next);
          visibleIds.add(next);
          if (dir === "down") downstreamIds.add(next);
          else upstreamIds.add(next);
          queue.push({ id: next, depth: cur.depth + 1 });
        }
      }
    }
  };

  bfs("up");
  bfs("down");

  return { visibleIds, upstreamIds, downstreamIds, activeEdgeIds };
}
