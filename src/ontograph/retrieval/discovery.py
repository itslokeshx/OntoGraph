"""Directed 18-type OGCSR v1 graph discovery and bounded 512-node / 8,192-edge projection."""

from __future__ import annotations

import math
import threading
import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field

from ontograph.graph.ontology import (
    DIRECTIONAL_RELATION_NAMES,
    NodeKind,
    RelationFamily,
    is_reverse_relation,
    relation_family_from_directional,
    reverse_relation_id,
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


def _priority_families(
    regime_hint: str,
    has_failing_test: bool,
    has_ui_hint: bool,
    task_hint: str | None = None,
) -> set[int]:
    """Return prioritized forward RelationFamily IDs (all trusted families remain eligible)."""
    if task_hint in ("refactoring", "change_impact"):
        return {
            int(RelationFamily.CALLS),
            int(RelationFamily.IMPORTS),
            int(RelationFamily.INHERITS),
            int(RelationFamily.TESTS),
        }
    if task_hint in ("feature", "feature_implementation"):
        return {
            int(RelationFamily.IMPORTS),
            int(RelationFamily.INHERITS),
            int(RelationFamily.CALLS),
            int(RelationFamily.HTTP_LINK),
            int(RelationFamily.UI_LINK),
        }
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
    if regime_hint == "verified_path_or_trace" or task_hint == "diagnostic":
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
    seed_weights: dict[int, float] | None = None,
    task_hint: str | None = None,
    max_new_files: int = 64,
    max_hops: int = 2,
    per_node_fanout: int = MAX_FANOUT_PER_NODE,
    per_family_fanout: int = MAX_PER_FAMILY_FANOUT,
    max_scan_edges: int = MAX_SCAN_EDGES_DEFAULT,
    max_visited_nodes: int = 1024,
    hub_degree_cap: int = 64,
    regime_hint: str = "ordinary_nl",
    has_failing_test: bool = False,
    has_ui_hint: bool = False,
    deadline_monotonic: float | None = None,
    cancel_event: threading.Event | None = None,
) -> DiscoveryOutput:
    """Perform bounded directed traversal over OGCSR v1, skipping self-loops and invalid nodes."""
    t0 = time.perf_counter()
    out = DiscoveryOutput()
    if max_new_files <= 0 or not seed_file_ids:
        return out
    if cancel_event is not None and cancel_event.is_set():
        return out
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        out.stats.deadline_hit = True
        return out

    reader = snap.graph
    conn = snap.conn

    # Lazy bounded SQLite caches: avoid loading full files/nodes tables on large repositories.
    file_meta: dict[int, tuple[str, str, str, str]] = {}
    node_info: dict[int, tuple[int | None, int, str]] = {}
    file_to_file_node: dict[int, int] = {}
    file_to_sym_nodes: dict[int, list[int]] = defaultdict(list)

    def _load_file_meta(fids: set[int] | list[int]) -> None:
        missing = sorted({int(f) for f in fids if int(f) not in file_meta})
        for start in range(0, len(missing), 400):
            chunk = missing[start : start + 400]
            ph = ",".join("?" for _ in chunk)
            for fr in conn.execute(
                f"SELECT file_id, path, language, sha256, parse_status FROM files "
                f"WHERE file_id IN ({ph})",
                chunk,
            ).fetchall():
                file_meta[int(fr[0])] = (str(fr[1]), str(fr[2]), str(fr[3]), str(fr[4]))

    def _load_nodes_by_ids(nids: set[int] | list[int]) -> None:
        missing = sorted({int(n) for n in nids if int(n) not in node_info})
        for start in range(0, len(missing), 400):
            chunk = missing[start : start + 400]
            ph = ",".join("?" for _ in chunk)
            for nr in conn.execute(
                f"SELECT node_id, file_id, kind, symbol_key FROM nodes WHERE node_id IN ({ph})",
                chunk,
            ).fetchall():
                nid_i = int(nr[0])
                fid_i = int(nr[1]) if nr[1] is not None else None
                kind_i = int(nr[2])
                node_info[nid_i] = (fid_i, kind_i, str(nr[3]))

    def _load_nodes_for_files(fids: set[int] | list[int], *, include_symbols: bool) -> None:
        uniq = sorted({int(f) for f in fids})
        if not include_symbols:
            _load_file_meta(uniq)
            skeys_map: dict[str, int] = {}
            missing_meta: list[int] = []
            for fid_i in uniq:
                fm = file_meta.get(fid_i)
                if fm is not None:
                    skeys_map[f"file:{fm[0]}"] = fid_i
                else:
                    missing_meta.append(fid_i)
            skeys = list(skeys_map.keys())
            found_fids: set[int] = set()
            for start in range(0, len(skeys), 400):
                chunk_k = skeys[start : start + 400]
                ph = ",".join("?" for _ in chunk_k)
                for nr in conn.execute(
                    f"SELECT node_id, file_id, kind, symbol_key FROM nodes "
                    f"WHERE symbol_key IN ({ph})",
                    chunk_k,
                ).fetchall():
                    nid_i = int(nr[0])
                    fid_opt = int(nr[1]) if nr[1] is not None else None
                    kind_i = int(nr[2])
                    node_info[nid_i] = (fid_opt, kind_i, str(nr[3]))
                    if fid_opt is not None and kind_i == int(NodeKind.FILE):
                        found_fids.add(fid_opt)
                        if reader.dense_index(nid_i) is not None:
                            file_to_file_node[fid_opt] = nid_i
            fallback = [f for f in uniq if f not in found_fids]
            if not fallback:
                return
            uniq = fallback
        for start in range(0, len(uniq), 400):
            chunk = uniq[start : start + 400]
            ph = ",".join("?" for _ in chunk)
            if include_symbols:
                sql = (
                    f"SELECT node_id, file_id, kind, symbol_key FROM nodes "
                    f"WHERE file_id IN ({ph})"
                )
                params: list[int] = chunk
            else:
                sql = (
                    f"SELECT node_id, file_id, kind, symbol_key FROM nodes "
                    f"WHERE +kind = ? AND file_id IN ({ph})"
                )
                params = [int(NodeKind.FILE), *chunk]
            for nr in conn.execute(sql, params).fetchall():
                nid_i = int(nr[0])
                fid_opt = int(nr[1]) if nr[1] is not None else None
                kind_i = int(nr[2])
                node_info[nid_i] = (fid_opt, kind_i, str(nr[3]))
                if fid_opt is None or reader.dense_index(nid_i) is None:
                    continue
                if kind_i == int(NodeKind.FILE):
                    file_to_file_node[fid_opt] = nid_i
                elif (
                    include_symbols
                    and kind_i in (int(NodeKind.SYMBOL), int(NodeKind.ROUTE))
                    and nid_i not in file_to_sym_nodes[fid_opt]
                ):
                    file_to_sym_nodes[fid_opt].append(nid_i)

    def _record_file_degrees(fids: set[int] | list[int]) -> None:
        missing = [int(f) for f in fids if int(f) not in out.file_degrees]
        if not missing:
            return
        need_lookup = [f for f in missing if f not in file_to_file_node]
        if need_lookup:
            _load_nodes_for_files(need_lookup, include_symbols=False)
        for fid_i in missing:
            fnid = file_to_file_node.get(fid_i)
            if fnid is None:
                continue
            d = reader.dense_index(fnid)
            if d is not None:
                out.file_degrees[fid_i] = (reader.out_degree(d), reader.in_degree(d))

    top_seed_fids = list(seed_file_ids[:MAX_SEED_FILES])
    _load_nodes_for_files(top_seed_fids, include_symbols=True)
    if evidence_symbol_ids:
        _load_nodes_by_ids(list(evidence_symbol_ids))
    # Record file-level graph degrees for existing + seed files (discovered files recorded below).
    _record_file_degrees(existing_file_ids | set(top_seed_fids))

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

    priority = _priority_families(regime_hint, has_failing_test, has_ui_hint, task_hint=task_hint)
    prefer_incoming = task_hint in ("refactoring", "change_impact")
    norm_seed_w: dict[int, float] = {}
    if seed_weights:
        max_sw = max(
            (float(v) for v in seed_weights.values() if math.isfinite(v) and v > 0.0),
            default=0.0,
        )
        if max_sw > 1e-12:
            norm_seed_w = {
                int(k): max(0.15, min(1.0, float(v) / max_sw))
                for k, v in seed_weights.items()
                if math.isfinite(v) and v > 0.0
            }
    visited_nodes: set[int] = {nid for nid, _ in seed_nodes}
    # (node_id, origin_file_id, score, edge_sequence, last_step=(prev_node, fam, was_rev) | None)
    frontier: list[
        tuple[int, int, float, tuple[str, ...], tuple[int, int, bool] | None]
    ] = [
        (nid, orig_fid, norm_seed_w.get(orig_fid, 1.0), (), None)
        for nid, orig_fid in seed_nodes
    ]
    discovered_files: dict[int, DiscoveredFile] = {}
    out.visited_node_ids = [nid for nid, _ in seed_nodes]

    def _collect_incident(
        cur_id: int, last_step: tuple[int, int, bool] | None
    ) -> list[tuple[int, int, float, float]]:
        """Collect (dst_node_id, directional_id, conf, dampened_weight), skipping self-loops
        and immediate synthetic inverse-edge bounce-backs."""
        dense = reader.dense_index(cur_id)
        if dense is None:
            return []
        deg_u = reader.out_degree(dense) + reader.in_degree(dense)
        raw: list[tuple[int, int, float, float]] = []
        seen_inc: set[tuple[int, int]] = set()
        hcap = max(8, int(hub_degree_cap))

        def _hub_damp(c_val: float, deg_v: int) -> float:
            d_base = c_val / math.sqrt((1 + deg_u) * (1 + deg_v))
            if deg_v > hcap:
                d_base *= math.sqrt(hcap / float(deg_v))
            return d_base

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
            fam = int(relation_family_from_directional(rel_id))
            if (
                last_step is not None
                and dst_id == last_step[0]
                and fam == last_step[1]
                and last_step[2]
            ):
                # Block immediate reverse->forward bounce along the exact same canonical edge.
                continue
            inc_k = (dst_id, rel_id)
            if inc_k in seen_inc:
                continue
            seen_inc.add(inc_k)
            c = float(reader.conf[pos])
            deg_v = reader.out_degree(dst_dense) + reader.in_degree(dst_dense)
            raw.append((dst_id, rel_id, c, _hub_damp(c, deg_v)))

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
                fam = int(relation_family_from_directional(rev_id))
                if (
                    last_step is not None
                    and src_id == last_step[0]
                    and fam == last_step[1]
                    and not last_step[2]
                ):
                    # Block immediate forward->synthetic-reverse bounce on the exact same edge.
                    continue
                inc_k = (src_id, rev_id)
                if inc_k in seen_inc:
                    continue
                seen_inc.add(inc_k)
                c = float(reader.rev_conf[pos])
                deg_v = reader.out_degree(src_dense) + reader.in_degree(src_dense)
                damp_v = _hub_damp(c, deg_v)
                if prefer_incoming:
                    damp_v *= 1.15
                raw.append((src_id, rev_id, c, damp_v))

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
        # Batch-load metadata strictly for non-CONTAINS neighbors before filtering.
        need_nodes = [
            item[0]
            for item in raw
            if int(relation_family_from_directional(item[1])) != int(RelationFamily.CONTAINS)
            and item[0] not in node_info
        ]
        if need_nodes:
            _load_nodes_by_ids(need_nodes)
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
        if (
            out.stats.scan_cap_hit
            or len(discovered_files) >= max_new_files
            or len(visited_nodes) >= max_visited_nodes
        ):
            break
        next_frontier: list[
            tuple[int, int, float, tuple[str, ...], tuple[int, int, bool] | None]
        ] = []

        for cur_id, orig_fid, cur_score, seq, last_step in frontier:
            if cancel_event is not None and cancel_event.is_set():
                break
            if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
                out.stats.deadline_hit = True
                break
            if out.stats.scan_cap_hit or len(visited_nodes) >= max_visited_nodes:
                break
            neighbors = _collect_incident(cur_id, last_step)
            cand_fids = [
                d_f
                for dst_id, _rel_id, _conf, _damp in neighbors
                if (d_f := node_info[dst_id][0]) is not None
            ]
            if cand_fids:
                _load_file_meta(cand_fids)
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
                            if prev is None and len(discovered_files) >= max_new_files * 3:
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

                if dst_id not in visited_nodes and len(visited_nodes) < max_visited_nodes:
                    visited_nodes.add(dst_id)
                    out.visited_node_ids.append(dst_id)
                    if hop < max_hops and len(next_frontier) < max_new_files * 6:
                        next_frontier.append(
                            (
                                dst_id,
                                orig_fid,
                                step_score,
                                (*seq, rel_name),
                                (cur_id, fam, is_reverse_relation(rel_id)),
                            )
                        )

        next_frontier.sort(key=lambda t: (-t[2], t[0]))
        frontier = next_frontier

    if discovered_files:
        _record_file_degrees(set(discovered_files.keys()))
    out.discovered = sorted(
        discovered_files.values(),
        key=lambda d: (d.hop, -d.score, d.path.encode("utf-8"), d.file_id),
    )[:max_new_files]
    out.stats.elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return out


_EDGE_FAMILY_RELEVANCE: dict[int, int] = {
    int(RelationFamily.CALLS): 0,
    int(RelationFamily.HTTP_LINK): 0,
    int(RelationFamily.UI_LINK): 0,
    int(RelationFamily.ACCESSES_DATA): 0,
    int(RelationFamily.IMPORTS): 1,
    int(RelationFamily.INHERITS): 1,
    int(RelationFamily.TESTS): 2,
    int(RelationFamily.CO_CHANGE): 3,
    int(RelationFamily.CONTAINS): 4,
}


def _dedup_preserve_order(items: Sequence[int]) -> list[int]:
    out: list[int] = []
    seen: set[int] = set()
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def build_graph_projection(
    snap: SnapshotHandle,
    candidate_file_ids: Sequence[int],
    *,
    protected_file_ids: Sequence[int] = (),
    extra_context_node_ids: Sequence[int] = (),
    max_nodes: int = MAX_PROJECTION_NODES,
    max_edges: int = MAX_PROJECTION_EDGES,
    context_reserve: int = 64,
    include_reverse_edges: bool = False,
) -> GraphProjection:
    """Build deterministic bounded subgraph projection (<=512 nodes, <=8,192 directed edges).

    Protected direct anchors are admitted before non-protected candidates and may consume
    context reserve before being dropped. Nodes are sorted by (file_mask desc, node_id asc).
    Edges are selected by relevance and confidence prior to applying `max_edges` (keeping
    canonical forward+reverse pairs together when `include_reverse_edges=True`), then emitted
    in deterministic `(dst, rel, src)` order. Self-loops are excluded.
    """
    reader = snap.graph
    conn = snap.conn

    protected_ordered = _dedup_preserve_order(protected_file_ids)
    protected_set = set(protected_ordered)
    ordered_candidates = _dedup_preserve_order([*protected_ordered, *candidate_file_ids])
    fid_to_node: dict[int, tuple[int, str, int]] = {}
    for start in range(0, len(ordered_candidates), 400):
        chunk = ordered_candidates[start : start + 400]
        ph = ",".join("?" for _ in chunk)
        for r in conn.execute(
            f"SELECT file_id, node_id, symbol_key, kind FROM nodes "
            f"WHERE file_id IN ({ph}) AND +kind = ?",
            [*chunk, int(NodeKind.FILE)],
        ).fetchall():
            if r[0] is not None:
                fid_to_node[int(r[0])] = (int(r[1]), str(r[2]), int(r[3]))
    protected_in_graph = [
        fid
        for fid in protected_ordered
        if (entry := fid_to_node.get(fid)) is not None and reader.dense_index(entry[0]) is not None
    ]

    # Reserve context slots when feasible, but allow protected anchors to consume reserve first.
    base_file_cap = max(0, max_nodes - context_reserve)
    file_cap = min(max_nodes, max(base_file_cap, len(protected_in_graph)))

    # (node_id, key, kind, is_file_mask, file_id_or_neg1)
    selected_nodes: list[tuple[int, str, int, int, int]] = []
    seen_db_ids: set[int] = set()
    truncated_nodes = 0
    truncated_protected_nodes = 0

    for fid in ordered_candidates:
        entry = fid_to_node.get(fid)
        if entry is None:
            continue
        nid, skey, kind = entry
        if nid in seen_db_ids or reader.dense_index(nid) is None:
            continue
        if len(selected_nodes) >= file_cap:
            truncated_nodes += 1
            if fid in protected_set:
                truncated_protected_nodes += 1
            continue
        seen_db_ids.add(nid)
        selected_nodes.append((nid, skey, kind, 1, fid))

    # Fill remaining context slots with visited symbol/route/data nodes (never PACKAGE/UNRESOLVED).
    ctx_reserved_used = 0
    if extra_context_node_ids and len(selected_nodes) < max_nodes:
        ctx_ids = _dedup_preserve_order(extra_context_node_ids)[:256]
        ph = ",".join("?" for _ in ctx_ids)
        ctx_rows = conn.execute(
            f"SELECT node_id, file_id, symbol_key, kind FROM nodes WHERE node_id IN ({ph}) "
            "ORDER BY node_id ASC",
            ctx_ids,
        ).fetchall()
        for r in ctx_rows:
            nid = int(r[0])
            nfid = int(r[1]) if r[1] is not None else -1
            skey = str(r[2])
            kind = int(r[3])
            if kind in (int(NodeKind.PACKAGE), int(NodeKind.UNRESOLVED)):
                continue
            if nid in seen_db_ids or reader.dense_index(nid) is None:
                continue
            if len(selected_nodes) >= max_nodes:
                truncated_nodes += 1
                continue
            seen_db_ids.add(nid)
            is_file = 1 if kind == int(NodeKind.FILE) else 0
            selected_nodes.append((nid, skey, kind, is_file, nfid))
            ctx_reserved_used += 1

    # Actually sort deterministically by (is_file desc, node_id asc) for stable dense indexing.
    selected_nodes.sort(key=lambda t: (-t[3], t[0]))
    selected_file_ids = [t[4] for t in selected_nodes if t[3] == 1 and t[4] >= 0]
    db_to_proj: dict[int, int] = {
        nid: idx for idx, (nid, _k, _kd, _m, _fid) in enumerate(selected_nodes)
    }
    protected_proj: set[int] = {
        idx
        for idx, (_nid, _k, _kd, m, fid) in enumerate(selected_nodes)
        if m == 1 and fid in protected_set
    }
    file_proj: set[int] = {
        idx for idx, (_nid, _k, _kd, m, _fid) in enumerate(selected_nodes) if m == 1
    }

    # Collect canonical forward induced edges within retained nodes (skip self-loops).
    # Deduplicate (src_proj, dst_proj, rel_id) keeping highest confidence.
    canon_edges: dict[tuple[int, int, int], float] = {}
    for src_proj, (src_db, _skey, _kind, _m, _fid) in enumerate(selected_nodes):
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
            key = (src_proj, dst_proj, rel_id)
            prev_c = canon_edges.get(key)
            if prev_c is None or conf > prev_c:
                canon_edges[key] = conf

    def _edge_priority(
        item: tuple[tuple[int, int, int], float],
    ) -> tuple[int, int, float, int, int, int]:
        (s_p, d_p, r_id), conf = item
        if s_p in protected_proj or d_p in protected_proj:
            band = 0
        elif s_p in file_proj and d_p in file_proj:
            band = 1
        elif s_p in file_proj or d_p in file_proj:
            band = 2
        else:
            band = 3
        fam = int(relation_family_from_directional(r_id))
        rel_rank = _EDGE_FAMILY_RELEVANCE.get(fam, 9)
        return (band, rel_rank, -conf, d_p, r_id, s_p)

    ranked_canon = sorted(canon_edges.items(), key=_edge_priority)
    pair_cap = (max_edges // 2) if include_reverse_edges else max_edges
    kept_canon = ranked_canon[: max(0, pair_cap)]
    dropped_canon = len(ranked_canon) - len(kept_canon)
    truncated_edges = dropped_canon * (2 if include_reverse_edges else 1)

    # Build emitted directed edges (optional reverse pairs) and sort strictly by (dst, rel, src).
    edge_tuples: list[tuple[int, int, int, float]] = []  # (dst, rel, src, conf)
    for (src_proj, dst_proj, rel_id), conf in kept_canon:
        edge_tuples.append((dst_proj, rel_id, src_proj, conf))
        if include_reverse_edges:
            rev_rel = reverse_relation_id(rel_id)
            edge_tuples.append((src_proj, rev_rel, dst_proj, conf))
    edge_tuples.sort(key=lambda t: (t[0], t[1], t[2]))

    # Count isolated vertices in the projected subgraph.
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
        node_file_ids=tuple(t[4] for t in selected_nodes),
        truncated_protected_nodes=truncated_protected_nodes,
        include_reverse_edges=include_reverse_edges,
    )
