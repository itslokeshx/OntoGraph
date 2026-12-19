"""Directed 18-type OGCSR v1 graph discovery and bounded 512-node / 8,192-edge projection."""

from __future__ import annotations

import math
import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field

from ontograph.graph.ontology import (
    DIRECTIONAL_RELATION_NAMES,
    NodeKind,
    RelationFamily,
    relation_family_from_directional,
)
from ontograph.retrieval.contracts import GraphProjection
from ontograph.snapshots import SnapshotHandle

MAX_FANOUT_PER_NODE = 32
MAX_PER_FAMILY_FANOUT = 16
MAX_SCAN_EDGES_DEFAULT = 4096
MAX_SEED_FILES = 24
MAX_SYMBOLS_PER_SEED_FILE = 8
MAX_PROJECTION_NODES = 512
MAX_PROJECTION_EDGES = 8192


@dataclass(frozen=True)
class DiscoveredFile:
    """Graph-discovered file with true edge hop count, provenance, and dampened score."""

    file_id: int
    path: str
    language: str
    sha256: str
    parse_status: str
    hop: int  # Actual canonical edge hops (file->symbol / symbol->file lifts tracked separately)
    score: float
    via_file_id: int
    directional_id: int
    relation_name: str
    confidence: float
    edge_sequence: tuple[str, ...]


@dataclass
class DiscoveryStats:
    """Diagnostics explaining seed lifts, skips, self-loops dropped, and caps hit."""

    seed_files_used: int = 0
    seed_nodes_used: int = 0
    seed_lifts: int = 0
    owner_lifts: int = 0
    edges_scanned: int = 0
    self_loops_skipped: int = 0
    ineligible_nodes_skipped: int = 0
    fanout_capped: int = 0
    scan_cap_hit: bool = False
    deadline_hit: bool = False
    discovered_by_family: dict[str, int] = field(default_factory=dict)
    elapsed_ms: float = 0.0


@dataclass
class DiscoveryOutput:
    """Combined discovery hits, node/file touch metadata, and traversal stats."""

    discovered: list[DiscoveredFile] = field(default_factory=list)
    file_touch_families: dict[int, set[int]] = field(default_factory=dict)
    file_degrees: dict[int, tuple[int, int]] = field(default_factory=dict)
    file_dampened_scores: dict[int, float] = field(default_factory=dict)
    seed_node_ids: list[int] = field(default_factory=list)
    visited_node_ids: list[int] = field(default_factory=list)
    stats: DiscoveryStats = field(default_factory=DiscoveryStats)


def _priority_families(regime_hint: str, has_failing_test: bool, has_ui_hint: bool) -> set[int]:
    """Return prioritized forward RelationFamily IDs (all trusted families remain eligible)."""
    if has_failing_test:
        return {
            int(RelationFamily.TESTS),
            int(RelationFamily.CALLS),
            int(RelationFamily.IMPORTS),
            int(RelationFamily.INHERITS),
        }
    if has_ui_hint:
        return {
            int(RelationFamily.UI_LINK),
            int(RelationFamily.HTTP_LINK),
            int(RelationFamily.CALLS),
            int(RelationFamily.IMPORTS),
        }
    if regime_hint == "verified_path_or_trace":
        return {
            int(RelationFamily.CALLS),
            int(RelationFamily.HTTP_LINK),
            int(RelationFamily.UI_LINK),
            int(RelationFamily.IMPORTS),
            int(RelationFamily.INHERITS),
            int(RelationFamily.ACCESSES_DATA),
        }
    return {int(f) for f in RelationFamily if f != RelationFamily.CONTAINS}


def discover_graph_candidates(
    snap: SnapshotHandle,
    seed_file_ids: list[int],
    *,
    existing_file_ids: set[int],
    evidence_symbol_ids: Sequence[int] = (),
    max_new_files: int = 64,
    max_hops: int = 2,
    per_node_fanout: int = MAX_FANOUT_PER_NODE,
    per_family_fanout: int = MAX_PER_FAMILY_FANOUT,
    max_scan_edges: int = MAX_SCAN_EDGES_DEFAULT,
    regime_hint: str = "ordinary_nl",
    has_failing_test: bool = False,
    has_ui_hint: bool = False,
    deadline_monotonic: float | None = None,
) -> DiscoveryOutput:
    """Perform bounded directed traversal over OGCSR v1, skipping self-loops and invalid nodes."""
    t0 = time.perf_counter()
    out = DiscoveryOutput()
    if max_new_files <= 0 or not seed_file_ids:
        return out

    reader = snap.graph
    conn = snap.conn

    # Load file table metadata for fast mapping without per-hop SQL queries.
    file_meta: dict[int, tuple[str, str, str, str]] = {}
    for fr in conn.execute(
        "SELECT file_id, path, language, sha256, parse_status FROM files"
    ).fetchall():
        file_meta[int(fr[0])] = (str(fr[1]), str(fr[2]), str(fr[3]), str(fr[4]))

    # Cache node metadata for nodes reachable in graph (file_id, kind, symbol_key).
    node_info: dict[int, tuple[int | None, int, str]] = {}
    for nr in conn.execute("SELECT node_id, file_id, kind, symbol_key FROM nodes").fetchall():
        fid = int(nr[1]) if nr[1] is not None else None
        node_info[int(nr[0])] = (fid, int(nr[2]), str(nr[3]))

    # Map file_id -> FILE node and specific SYMBOL/ROUTE nodes (capped per file).
    file_to_file_node: dict[int, int] = {}
    file_to_sym_nodes: dict[int, list[int]] = defaultdict(list)
    for nid, (fid, kind, _skey) in node_info.items():
        if fid is None or reader.dense_index(nid) is None:
            continue
        if kind == int(NodeKind.FILE):
            file_to_file_node[fid] = nid
        elif kind in (int(NodeKind.SYMBOL), int(NodeKind.ROUTE)):
            file_to_sym_nodes[fid].append(nid)

    # Record file-level graph degrees for all existing + seed files (used by feature extraction).
    for fid, fnid in file_to_file_node.items():
        d = reader.dense_index(fnid)
        if d is not None:
            out.file_degrees[fid] = (reader.out_degree(d), reader.in_degree(d))

    # Build deterministic seed nodes: evidence-bearing symbols first, then file nodes + top symbols.
    seed_nodes: list[tuple[int, int]] = []  # (node_id, origin_file_id)
    seen_seed_nodes: set[int] = set()
    used_seed_files: set[int] = set()

    for snid in evidence_symbol_ids:
        if snid in seen_seed_nodes or reader.dense_index(snid) is None:
            continue
        info = node_info.get(snid)
        if info is None or info[0] is None:
            continue
        if info[1] in (int(NodeKind.PACKAGE), int(NodeKind.UNRESOLVED)):
            continue
        seen_seed_nodes.add(snid)
        seed_nodes.append((snid, info[0]))
        used_seed_files.add(info[0])
        if len(seed_nodes) >= 64:
            break

    for fid in seed_file_ids[:MAX_SEED_FILES]:
        used_seed_files.add(fid)
        seed_fnid = file_to_file_node.get(fid)
        if seed_fnid is not None and seed_fnid not in seen_seed_nodes:
            seen_seed_nodes.add(seed_fnid)
            seed_nodes.append((seed_fnid, fid))
        # Deterministic lift: pick highest-degree non-trivial symbols/routes in this file
        syms = file_to_sym_nodes.get(fid, [])
        if syms:
            def _sym_deg(nid: int) -> int:
                d_idx = reader.dense_index(nid)
                if d_idx is None:
                    return 0
                return reader.out_degree(d_idx) + reader.in_degree(d_idx)

            syms_sorted = sorted(syms, key=lambda nid: (-_sym_deg(nid), nid))
            for snid in syms_sorted[:MAX_SYMBOLS_PER_SEED_FILE]:
                if snid not in seen_seed_nodes:
                    seen_seed_nodes.add(snid)
                    seed_nodes.append((snid, fid))
                    out.stats.seed_lifts += 1

    out.stats.seed_files_used = len(used_seed_files)
    out.stats.seed_nodes_used = len(seed_nodes)
    out.seed_node_ids = [nid for nid, _ in seed_nodes]

    priority = _priority_families(regime_hint, has_failing_test, has_ui_hint)
    visited_nodes: set[int] = {nid for nid, _ in seed_nodes}
    frontier: list[tuple[int, int, float, tuple[str, ...]]] = [
        (nid, orig_fid, 1.0, ()) for nid, orig_fid in seed_nodes
    ]
    discovered_files: dict[int, DiscoveredFile] = {}
    out.visited_node_ids = [nid for nid, _ in seed_nodes]

    def _collect_incident(cur_id: int) -> list[tuple[int, int, float, float]]:
        """Collect (dst_node_id, directional_id, conf, dampened_weight), skipping self-loops."""
        dense = reader.dense_index(cur_id)
        if dense is None:
            return []
        deg_u = reader.out_degree(dense) + reader.in_degree(dense)
        raw: list[tuple[int, int, float, float]] = []

        # Outgoing CSR
        s_out = int(reader.indptr[dense])
        e_out = int(reader.indptr[dense + 1])
        for pos in range(s_out, e_out):
            out.stats.edges_scanned += 1
            if out.stats.edges_scanned > max_scan_edges:
                out.stats.scan_cap_hit = True
                break
            dst_dense = int(reader.indices[pos])
            if dst_dense == dense:
                out.stats.self_loops_skipped += 1
                continue
            dst_id = reader.db_node_id(dst_dense)
            if dst_id == cur_id:
                out.stats.self_loops_skipped += 1
                continue
            rel_id = int(reader.edge_type[pos])
            c = float(reader.conf[pos])
            deg_v = reader.out_degree(dst_dense) + reader.in_degree(dst_dense)
            damp = c / math.sqrt((1 + deg_u) * (1 + deg_v))
            raw.append((dst_id, rel_id, c, damp))

        # Incoming CSC
        if not out.stats.scan_cap_hit:
            s_in = int(reader.rev_indptr[dense])
            e_in = int(reader.rev_indptr[dense + 1])
            for pos in range(s_in, e_in):
                out.stats.edges_scanned += 1
                if out.stats.edges_scanned > max_scan_edges:
                    out.stats.scan_cap_hit = True
                    break
                src_dense = int(reader.rev_indices[pos])
                if src_dense == dense:
                    out.stats.self_loops_skipped += 1
                    continue
                src_id = reader.db_node_id(src_dense)
                if src_id == cur_id:
                    out.stats.self_loops_skipped += 1
                    continue
                rev_id = int(reader.rev_edge_type[pos])
                c = float(reader.rev_conf[pos])
                deg_v = reader.out_degree(src_dense) + reader.in_degree(src_dense)
                damp = c / math.sqrt((1 + deg_u) * (1 + deg_v))
                raw.append((src_id, rev_id, c, damp))

        # Deterministic ordering: priority family first, then dampened weight, confidence, rel, id
        raw.sort(
            key=lambda t: (
                0 if int(relation_family_from_directional(t[1])) in priority else 1,
                -t[3],
                -t[2],
                t[1],
                t[0],
            )
        )
        # Apply per-family cap and total per-node fanout cap (excluding self/CONTAINS noise)
        fam_counts: dict[int, int] = defaultdict(int)
        selected: list[tuple[int, int, float, float]] = []
        for item in raw:
            dst_id, rel_id, _c, _damp = item
            fam = int(relation_family_from_directional(rel_id))
            if fam == int(RelationFamily.CONTAINS):
                continue
            dinfo = node_info.get(dst_id)
            if dinfo is None or dinfo[1] in (int(NodeKind.PACKAGE), int(NodeKind.UNRESOLVED)):
                out.stats.ineligible_nodes_skipped += 1
                continue
            if fam_counts[fam] >= per_family_fanout:
                out.stats.fanout_capped += 1
                continue
            fam_counts[fam] += 1
            selected.append(item)
            if len(selected) >= per_node_fanout:
                if len(raw) > len(selected):
                    out.stats.fanout_capped += len(raw) - len(selected)
                break
        return selected

    for hop in range(1, max_hops + 1):
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            out.stats.deadline_hit = True
            break
        if out.stats.scan_cap_hit or len(discovered_files) >= max_new_files:
            break
        next_frontier: list[tuple[int, int, float, tuple[str, ...]]] = []

        for cur_id, orig_fid, cur_score, seq in frontier:
            if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
                out.stats.deadline_hit = True
                break
            if out.stats.scan_cap_hit:
                break
            neighbors = _collect_incident(cur_id)
            for dst_id, rel_id, conf, damp in neighbors:
                fam = int(relation_family_from_directional(rel_id))
                rel_name = DIRECTIONAL_RELATION_NAMES[rel_id]
                d_fid, d_kind, _d_key = node_info[dst_id]
                step_score = cur_score * max(0.05, damp)

                if d_fid is not None:
                    out.file_touch_families.setdefault(d_fid, set()).add(fam)
                    prev_damp = out.file_dampened_scores.get(d_fid, 0.0)
                    if step_score > prev_damp:
                        out.file_dampened_scores[d_fid] = step_score
                    if d_kind in (int(NodeKind.SYMBOL), int(NodeKind.ROUTE)):
                        out.stats.owner_lifts += 1

                    if d_fid not in existing_file_ids and d_fid in file_meta:
                        prev = discovered_files.get(d_fid)
                        if (
                            prev is None
                            or (hop < prev.hop)
                            or (hop == prev.hop and step_score > prev.score)
                        ):
                            if prev is None and len(discovered_files) >= max_new_files:
                                continue
                            fpath, flang, fsha, fparse = file_meta[d_fid]
                            discovered_files[d_fid] = DiscoveredFile(
                                file_id=d_fid,
                                path=fpath,
                                language=flang,
                                sha256=fsha,
                                parse_status=fparse,
                                hop=hop,
                                score=step_score,
                                via_file_id=orig_fid,
                                directional_id=rel_id,
                                relation_name=rel_name,
                                confidence=conf,
                                edge_sequence=(*seq, rel_name),
                            )
                            if prev is None:
                                out.stats.discovered_by_family[rel_name] = (
                                    out.stats.discovered_by_family.get(rel_name, 0) + 1
                                )

                if dst_id not in visited_nodes:
                    visited_nodes.add(dst_id)
                    out.visited_node_ids.append(dst_id)
                    if hop < max_hops and len(next_frontier) < max_new_files * 6:
                        next_frontier.append((dst_id, orig_fid, step_score, (*seq, rel_name)))

        next_frontier.sort(key=lambda t: (-t[2], t[0]))
        frontier = next_frontier

    out.discovered = sorted(
        discovered_files.values(),
        key=lambda d: (d.hop, -d.score, d.path.encode("utf-8"), d.file_id),
    )[:max_new_files]
    out.stats.elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return out


def build_graph_projection(
    snap: SnapshotHandle,
    candidate_file_ids: list[int],
    *,
    extra_context_node_ids: Sequence[int] = (),
    max_nodes: int = MAX_PROJECTION_NODES,
    max_edges: int = MAX_PROJECTION_EDGES,
    context_reserve: int = 64,
) -> GraphProjection:
    """Build deterministic bounded subgraph projection (<=512 nodes, <=8,192 directed edges).

    All emitted edge endpoints are valid dense indices into `node_db_ids`. Self-loops are excluded.
    """
    reader = snap.graph
    conn = snap.conn

    # Load file node IDs for candidate files in priority order.
    file_node_rows = conn.execute(
        "SELECT file_id, node_id, symbol_key, kind FROM nodes WHERE kind = ?",
        (int(NodeKind.FILE),),
    ).fetchall()
    fid_to_node: dict[int, tuple[int, str, int]] = {
        int(r[0]): (int(r[1]), str(r[2]), int(r[3])) for r in file_node_rows if r[0] is not None
    }

    selected_nodes: list[tuple[int, str, int, int]] = []  # (node_id, key, kind, is_file_mask)
    selected_file_ids: list[int] = []
    seen_db_ids: set[int] = set()
    file_cap = max(0, max_nodes - context_reserve)
    truncated_nodes = 0

    for fid in candidate_file_ids:
        entry = fid_to_node.get(fid)
        if entry is None:
            continue
        nid, skey, kind = entry
        if nid in seen_db_ids or reader.dense_index(nid) is None:
            continue
        if len(selected_nodes) >= file_cap:
            truncated_nodes += 1
            continue
        seen_db_ids.add(nid)
        selected_nodes.append((nid, skey, kind, 1))
        selected_file_ids.append(fid)

    # Fill reserved context slots with visited symbol/route/data nodes (never PACKAGE/UNRESOLVED).
    ctx_reserved_used = 0
    if extra_context_node_ids and len(selected_nodes) < max_nodes:
        ph = ",".join("?" for _ in extra_context_node_ids[:256])
        ctx_rows = conn.execute(
            f"SELECT node_id, symbol_key, kind FROM nodes WHERE node_id IN ({ph}) "
            "ORDER BY node_id ASC",
            extra_context_node_ids[:256],
        ).fetchall()
        for r in ctx_rows:
            nid, skey, kind = int(r[0]), str(r[1]), int(r[2])
            if kind in (int(NodeKind.PACKAGE), int(NodeKind.UNRESOLVED)):
                continue
            if nid in seen_db_ids or reader.dense_index(nid) is None:
                continue
            if len(selected_nodes) >= max_nodes:
                truncated_nodes += 1
                continue
            seen_db_ids.add(nid)
            is_file = 1 if kind == int(NodeKind.FILE) else 0
            selected_nodes.append((nid, skey, kind, is_file))
            ctx_reserved_used += 1

    # Re-sort deterministically by (is_file desc, node_id asc) for stable dense indexing.
    db_to_proj: dict[int, int] = {nid: idx for idx, (nid, _k, _kd, _m) in enumerate(selected_nodes)}

    # Collect directed induced edges within the retained projection nodes (skip self-loops).
    edge_tuples: list[tuple[int, int, int, float]] = []  # (dst, rel, src, conf)
    truncated_edges = 0
    for src_proj, (src_db, _skey, _kind, _m) in enumerate(selected_nodes):
        dense = reader.dense_index(src_db)
        if dense is None:
            continue
        s_out = int(reader.indptr[dense])
        e_out = int(reader.indptr[dense + 1])
        for pos in range(s_out, e_out):
            dst_dense = int(reader.indices[pos])
            if dst_dense == dense:
                continue
            dst_db = reader.db_node_id(dst_dense)
            dst_proj = db_to_proj.get(dst_db)
            if dst_proj is None or dst_proj == src_proj:
                continue
            rel_id = int(reader.edge_type[pos])
            conf = float(reader.conf[pos])
            if not math.isfinite(conf):
                conf = 0.0
            edge_tuples.append((dst_proj, rel_id, src_proj, conf))

    # Deterministic edge order: (dst, rel, src)
    edge_tuples.sort(key=lambda t: (t[0], t[1], t[2]))
    if len(edge_tuples) > max_edges:
        truncated_edges = len(edge_tuples) - max_edges
        edge_tuples = edge_tuples[:max_edges]

    # Count isolated vertices in the projected subgraph
    active_verts: set[int] = set()
    for dst_p, _rel, src_p, _c in edge_tuples:
        active_verts.add(src_p)
        active_verts.add(dst_p)
    isolated_count = len(selected_nodes) - len(active_verts)

    return GraphProjection(
        node_db_ids=tuple(t[0] for t in selected_nodes),
        node_keys=tuple(t[1] for t in selected_nodes),
        node_kinds=tuple(t[2] for t in selected_nodes),
        file_mask=tuple(t[3] for t in selected_nodes),
        selected_file_ids=tuple(selected_file_ids),
        edge_src=tuple(t[2] for t in edge_tuples),
        edge_dst=tuple(t[0] for t in edge_tuples),
        edge_rel=tuple(t[1] for t in edge_tuples),
        edge_conf=tuple(t[3] for t in edge_tuples),
        truncated_nodes=truncated_nodes,
        truncated_edges=truncated_edges,
        isolated_count=isolated_count,
        context_reserved=ctx_reserved_used,
    )
