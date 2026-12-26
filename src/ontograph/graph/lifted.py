"""OGCSR v2 lifted file-to-file typed graph projection, multi-hop propagation, and RepoMap.

Builds direct weighted FILE <-> FILE typed edges by lifting multi-hop symbol, route, and data
paths from the frozen OGCSR v1 / SQLite snapshot without mutating `ontology.py` or `features.py`:
  - FILE_IMPORTS: direct file-to-file imports
  - FILE_CALLS: FILE_A -> CONTAINS -> Sym_A -> CALLS -> Sym_B -> REV_CONTAINS -> FILE_B (3 hops)
  - FILE_INHERITS: FILE_A -> CONTAINS -> Sym_A -> INHERITS -> Sym_B -> REV_CONTAINS -> FILE_B
  - FILE_HTTP_LINK: FILE_FE -> HTTP_LINK -> ROUTE <- HTTP_LINK <- FILE_BE (4 hops -> 1)
  - FILE_ACCESSES_DATA: FILE_A -> ACCESSES_DATA -> DATA <- ACCESSES_DATA <- FILE_B
  - FILE_TESTS: TEST_FILE -> ... -> TESTS -> ... -> PROD_FILE
  - FILE_COCHANGE: direct pre-base co-change links when available
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from enum import IntEnum
from typing import Any

import numpy as np

from ontograph.graph.ontology import NodeKind, RelationFamily

_STRUCT_CACHE_LOCK = threading.Lock()
_STRUCT_HUBS_CACHE: OrderedDict[
    tuple[Any, ...], list[tuple[int, str, str, str, str]]
] = OrderedDict()
_REPO_MAP_CACHE: OrderedDict[tuple[Any, ...], list[RepoMapEntry]] = OrderedDict()
_STRUCT_CACHE_MAX = 16


def _snap_cache_prefix(conn: Any, snap: Any | None = None) -> str:
    if snap is not None:
        cdir = getattr(snap, "cache_dir", None)
        sid = str(getattr(snap, "snapshot_id", ""))
        if cdir is not None and sid.startswith("gen:"):
            return f"{cdir}|{sid}"
        return ""
    try:
        row = conn.execute("PRAGMA database_list").fetchone()
        db_path = str(row[2]) if row and len(row) >= 3 else ""
        if not db_path:
            return ""
        gr = conn.execute("SELECT MAX(gen) FROM generations").fetchone()
        g = int(gr[0]) if gr and gr[0] is not None else 0
        return f"{db_path}|gen:{g}" if g > 0 else ""
    except Exception:
        return ""


def clear_lifted_caches() -> None:
    """Clear snapshot-scoped lifted structural caches (used in tests/ablation)."""
    with _STRUCT_CACHE_LOCK:
        _STRUCT_HUBS_CACHE.clear()
        _REPO_MAP_CACHE.clear()

_NON_CODE_ASSET_SUFFIXES: tuple[str, ...] = (
    ".json",
    ".lock",
    ".svg",
    ".map",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".csv",
    ".tsv",
    ".xml",
    ".txt",
    ".md",
    ".rst",
    ".html",
    ".css",
    ".scss",
    ".less",
)


def select_top_structural_file_ids(
    conn: Any,
    *,
    limit: int = 1000,
    include_tests: bool = False,
    include_docs: bool = False,
    skip_data_assets: bool = True,
) -> list[tuple[int, str, str, str, str]]:
    """Select top source files ranked by graph edge degree + symbol count (NEVER alphabetical).

    Returns `[(file_id, path, language, sha256, parse_status), ...]`.
    """
    from ontograph.retrieval.lexical import (
        is_doc_path,
        is_test_path,
        is_vendor_or_example_path,
    )

    cap = max(1, int(limit))
    ckey_pref = _snap_cache_prefix(conn)
    ckey = (ckey_pref, cap, bool(include_tests), bool(include_docs), bool(skip_data_assets))
    if ckey_pref:
        with _STRUCT_CACHE_LOCK:
            hit = _STRUCT_HUBS_CACHE.get(ckey)
            if hit is not None:
                _STRUCT_HUBS_CACHE.move_to_end(ckey)
                return list(hit)
    # Compute structural importance in SQL: 2 * file-touching edges + symbol count.
    # Uses UNION ALL endpoints joined against nodes(node_id) PK instead of an OR join scan.
    rows = conn.execute(
        """
        WITH sym_cnt AS (
            SELECT file_id, COUNT(*) AS sc
            FROM nodes
            WHERE file_id IS NOT NULL AND kind = ?
            GROUP BY file_id
        ),
        edge_endpoints AS (
            SELECT src_id AS nid FROM edges WHERE trusted = 1 AND family != ?
            UNION ALL
            SELECT dst_id AS nid FROM edges WHERE trusted = 1 AND family != ?
        ),
        edge_deg AS (
            SELECT n.file_id AS fid, COUNT(*) AS dc
            FROM edge_endpoints ep
            JOIN nodes n ON n.node_id = ep.nid
            WHERE n.file_id IS NOT NULL
            GROUP BY n.file_id
        )
        SELECT f.file_id, f.path, f.language, f.sha256, f.parse_status,
               COALESCE(ed.dc, 0) * 2 + COALESCE(sc.sc, 0) AS imp
        FROM files f
        LEFT JOIN sym_cnt sc ON sc.file_id = f.file_id
        LEFT JOIN edge_deg ed ON ed.fid = f.file_id
        ORDER BY imp DESC, f.size DESC, f.file_id ASC
        LIMIT ?
        """,
        (
            int(NodeKind.SYMBOL),
            int(RelationFamily.CONTAINS),
            int(RelationFamily.CONTAINS),
            cap * 3,
        ),
    ).fetchall()

    selected: list[tuple[int, str, str, str, str]] = []
    fallback: list[tuple[int, str, str, str, str]] = []
    for r in rows:
        fid = int(r[0])
        fp = str(r[1])
        lang = str(r[2])
        sha = str(r[3])
        pstat = str(r[4])
        low_p = fp.lower()
        if not include_docs and is_doc_path(fp):
            continue
        if not include_tests and is_test_path(fp):
            continue
        if skip_data_assets and low_p.endswith(_NON_CODE_ASSET_SUFFIXES):
            continue
        if is_vendor_or_example_path(fp):
            if len(fallback) < cap:
                fallback.append((fid, fp, lang, sha, pstat))
            continue
        selected.append((fid, fp, lang, sha, pstat))
        if len(selected) >= cap:
            break
    if len(selected) < cap and fallback:
        selected.extend(fallback[: cap - len(selected)])
    if ckey_pref:
        with _STRUCT_CACHE_LOCK:
            while len(_STRUCT_HUBS_CACHE) >= _STRUCT_CACHE_MAX:
                _STRUCT_HUBS_CACHE.popitem(last=False)
            _STRUCT_HUBS_CACHE[ckey] = list(selected)
    return selected


class LiftedRelation(IntEnum):
    """Typed file-to-file relation families in the lifted OGCSR v2 projection."""

    FILE_IMPORTS = 0
    FILE_CALLS = 1
    FILE_INHERITS = 2
    FILE_HTTP_LINK = 3
    FILE_ACCESSES_DATA = 4
    FILE_TESTS = 5
    FILE_COCHANGE = 6


LIFTED_REVERSE_OFFSET = 7
NUM_LIFTED_DIRECTIONAL_RELATIONS = 14

LIFTED_RELATION_WEIGHTS: dict[LiftedRelation, float] = {
    LiftedRelation.FILE_CALLS: 1.00,
    LiftedRelation.FILE_HTTP_LINK: 0.95,
    LiftedRelation.FILE_INHERITS: 0.85,
    LiftedRelation.FILE_ACCESSES_DATA: 0.75,
    LiftedRelation.FILE_IMPORTS: 0.65,
    LiftedRelation.FILE_COCHANGE: 0.70,
    LiftedRelation.FILE_TESTS: 0.45,
}


@dataclass(frozen=True)
class LiftedEdge:
    src_file_id: int
    dst_file_id: int
    relation: LiftedRelation
    count: int
    max_confidence: float
    weight: float


@dataclass(frozen=True)
class LiftedFileGraph:
    """Compact typed FILE <-> FILE graph over a candidate/seed neighborhood."""

    file_ids: tuple[int, ...]
    file_to_idx: dict[int, int]
    edges: tuple[LiftedEdge, ...]
    edge_src: np.ndarray  # int32 [E_dir] (forward + reverse)
    edge_dst: np.ndarray  # int32 [E_dir]
    edge_rel: np.ndarray  # int8  [E_dir] in [0..13]
    edge_weight: np.ndarray  # float32 [E_dir]
    file_symbol_counts: dict[int, int]
    file_active_symbol_counts: dict[int, int]


@dataclass(frozen=True)
class RepoMapEntry:
    file_id: int
    path: str
    language: str
    rank_score: float
    in_degree: int
    out_degree: int
    symbols: tuple[str, ...]


@dataclass(frozen=True)
class PageRankResult:
    """Result of sparse power-iteration PageRank with explicit convergence & mass accounting."""

    scores: np.ndarray  # float64 [N]
    converged: bool
    iterations: int
    l1_delta: float
    mass_sum: float
    graph_transfer: np.ndarray | None = None  # float64 [N]: pure alpha * (P^T p) without restart


def compute_sparse_pagerank(
    num_nodes: int,
    edge_src: Sequence[int] | np.ndarray,
    edge_dst: Sequence[int] | np.ndarray,
    edge_weights: Sequence[float] | np.ndarray,
    *,
    personalization: Sequence[float] | np.ndarray | None = None,
    alpha: float = 0.85,
    max_iter: int = 100,
    tol: float = 1e-7,
    allow_self_loops: bool = False,
    deadline_monotonic: float | None = None,
    cancel_event: threading.Event | None = None,
) -> PageRankResult:
    """Sparse PageRank with exact dangling-node mass redistribution:

    p_{t+1} = alpha * (P^T p_t + dangling_mass * v) + (1 - alpha) * v
    """
    n = int(num_nodes)
    if n <= 0:
        return PageRankResult(np.zeros(0, dtype=np.float64), True, 0, 0.0, 0.0)
    a = min(0.99, max(0.0, float(alpha)))
    if not math.isfinite(a):
        a = 0.85

    if personalization is not None:
        v_raw = np.asarray(personalization, dtype=np.float64)
        if v_raw.shape != (n,):
            raise ValueError(f"personalization length {v_raw.shape} != num_nodes ({n})")
        v_clean = np.where(np.isfinite(v_raw) & (v_raw > 0.0), v_raw, 0.0)
        v_sum = float(np.sum(v_clean))
        v = (v_clean / v_sum) if v_sum > 1e-15 else np.full(n, 1.0 / n, dtype=np.float64)
    else:
        v = np.full(n, 1.0 / n, dtype=np.float64)

    if n == 1:
        return PageRankResult(np.array([1.0], dtype=np.float64), True, 0, 0.0, 1.0)

    # Deduplicate and sanitize directed edges into a sparse transition table (never N x N).
    agg_w: dict[tuple[int, int], float] = {}
    u_in = np.asarray(edge_src, dtype=np.int64)
    v_in = np.asarray(edge_dst, dtype=np.int64)
    w_in = np.asarray(edge_weights, dtype=np.float64)
    if not (u_in.shape == v_in.shape == w_in.shape):
        raise ValueError("edge_src, edge_dst, and edge_weights must have identical lengths")
    for u_i, d_i, w_f in zip(u_in.tolist(), v_in.tolist(), w_in.tolist(), strict=True):
        if u_i < 0 or u_i >= n or d_i < 0 or d_i >= n:
            continue
        if not allow_self_loops and u_i == d_i:
            continue
        if not math.isfinite(w_f) or w_f <= 0.0:
            continue
        key = (u_i, d_i)
        agg_w[key] = agg_w.get(key, 0.0) + w_f

    if not agg_w:
        return PageRankResult(v.copy(), True, 0, 0.0, float(np.sum(v)))

    u_arr = np.fromiter((k[0] for k in agg_w), dtype=np.int32, count=len(agg_w))
    d_arr = np.fromiter((k[1] for k in agg_w), dtype=np.int32, count=len(agg_w))
    w_arr = np.fromiter(agg_w.values(), dtype=np.float64, count=len(agg_w))
    out_w = np.zeros(n, dtype=np.float64)
    np.add.at(out_w, u_arr, w_arr)
    trans_w = w_arr / np.maximum(out_w[u_arr], 1e-15)
    dangling = out_w <= 0.0
    has_dangling = bool(np.any(dangling))

    pr = v.copy()
    iters = 0
    l1 = 0.0
    converged = False
    cap_iter = max(1, int(max_iter))
    for it in range(1, cap_iter + 1):
        if cancel_event is not None and cancel_event.is_set():
            break
        if deadline_monotonic is not None and it > 1 and time.monotonic() >= deadline_monotonic:
            break
        iters = it
        d_mass = float(np.sum(pr[dangling])) if has_dangling else 0.0
        nxt = ((1.0 - a) + a * d_mass) * v
        np.add.at(nxt, d_arr, a * pr[u_arr] * trans_w)
        l1 = float(np.sum(np.abs(nxt - pr)))
        pr = nxt
        if l1 <= tol:
            converged = True
            break

    mass = float(np.sum(pr))
    if mass > 0.0 and abs(mass - 1.0) > 1e-12:
        pr = pr / mass
        mass = float(np.sum(pr))
    g_flow = np.zeros(n, dtype=np.float64)
    np.add.at(g_flow, d_arr, a * pr[u_arr] * trans_w)
    return PageRankResult(pr, converged, iters, l1, mass, graph_transfer=g_flow)


def _empty_lifted_graph(file_ids: Sequence[int]) -> LiftedFileGraph:
    ordered = tuple(dict.fromkeys(int(fid) for fid in file_ids))
    return LiftedFileGraph(
        file_ids=ordered,
        file_to_idx={fid: i for i, fid in enumerate(ordered)},
        edges=(),
        edge_src=np.zeros(0, dtype=np.int32),
        edge_dst=np.zeros(0, dtype=np.int32),
        edge_rel=np.zeros(0, dtype=np.int8),
        edge_weight=np.zeros(0, dtype=np.float32),
        file_symbol_counts={},
        file_active_symbol_counts={},
    )


def build_lifted_file_subgraph(
    snap: Any,
    candidate_file_ids: Sequence[int],
    *,
    max_edges: int = 8192,
    max_nodes_per_file: int = 128,
    deadline_monotonic: float | None = None,
    cancel_event: threading.Event | None = None,
) -> LiftedFileGraph:
    """Lift multi-hop symbol/route/data relations into direct weighted FILE <-> FILE edges."""
    ordered_fids = tuple(dict.fromkeys(int(fid) for fid in candidate_file_ids))
    if len(ordered_fids) < 2 or (cancel_event is not None and cancel_event.is_set()):
        return _empty_lifted_graph(ordered_fids)

    cand_set = set(ordered_fids)
    conn = snap.conn

    # 1. Fetch bounded nodes belonging to candidate files (FILE + SYMBOL + ROUTE/DATA if owned).
    node_to_file: dict[int, int] = {}
    file_sym_counts: dict[int, int] = defaultdict(int)
    file_node_counts: dict[int, int] = defaultdict(int)
    node_ids: list[int] = []
    for start in range(0, len(ordered_fids), 400):
        if cancel_event is not None and cancel_event.is_set():
            break
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            break
        chunk = ordered_fids[start : start + 400]
        ph = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"SELECT node_id, file_id, kind FROM nodes WHERE file_id IN ({ph}) "
            f"ORDER BY file_id ASC, kind ASC, line_start ASC",
            chunk,
        ).fetchall()
        for r in rows:
            nid = int(r[0])
            fid = int(r[1])
            kind = int(r[2])
            if kind == int(NodeKind.SYMBOL):
                file_sym_counts[fid] += 1
            if kind != int(NodeKind.FILE) and file_node_counts[fid] >= max_nodes_per_file:
                continue
            file_node_counts[fid] += 1
            node_to_file[nid] = fid
            node_ids.append(nid)

    if not node_ids:
        return _empty_lifted_graph(ordered_fids)

    # 2. Scan outgoing & incoming trusted edges touching candidate nodes (excluding CONTAINS).
    target_families = (
        int(RelationFamily.IMPORTS),
        int(RelationFamily.CALLS),
        int(RelationFamily.INHERITS),
        int(RelationFamily.HTTP_LINK),
        int(RelationFamily.ACCESSES_DATA),
        int(RelationFamily.TESTS),
        int(RelationFamily.CO_CHANGE),
    )
    fam_ph = ",".join("?" for _ in target_families)

    # Accumulate direct lifted (src_file, dst_file, LiftedRelation) -> [count, max_conf]
    agg: dict[tuple[int, int, LiftedRelation], list[float]] = {}
    active_syms_by_file: dict[int, set[int]] = defaultdict(set)
    # Track bridge nodes (ROUTE / DATA / external intermediate nodes) for 4-hop lifting
    http_bridge_files: dict[int, dict[int, float]] = defaultdict(dict)
    data_bridge_files: dict[int, dict[int, float]] = defaultdict(dict)

    fam_to_lifted: dict[int, LiftedRelation] = {
        int(RelationFamily.IMPORTS): LiftedRelation.FILE_IMPORTS,
        int(RelationFamily.CALLS): LiftedRelation.FILE_CALLS,
        int(RelationFamily.INHERITS): LiftedRelation.FILE_INHERITS,
        int(RelationFamily.HTTP_LINK): LiftedRelation.FILE_HTTP_LINK,
        int(RelationFamily.ACCESSES_DATA): LiftedRelation.FILE_ACCESSES_DATA,
        int(RelationFamily.TESTS): LiftedRelation.FILE_TESTS,
        int(RelationFamily.CO_CHANGE): LiftedRelation.FILE_COCHANGE,
    }

    def _record_edge(sf: int, df: int, rel: LiftedRelation, conf: float) -> None:
        if sf == df or sf not in cand_set or df not in cand_set:
            return
        key = (sf, df, rel)
        cur = agg.get(key)
        if cur is None:
            agg[key] = [1.0, conf]
        else:
            cur[0] += 1.0
            if conf > cur[1]:
                cur[1] = conf

    # Query edges where src_id is in candidate nodes.
    seen_edge_keys: set[tuple[int, int, int]] = set()
    for start in range(0, len(node_ids), 400):
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            break
        n_chunk = node_ids[start : start + 400]
        ph = ",".join("?" for _ in n_chunk)
        rows = conn.execute(
            f"SELECT src_id, dst_id, family, confidence FROM edges "
            f"WHERE src_id IN ({ph}) AND family IN ({fam_ph}) AND trusted = 1 "
            f"LIMIT ?",
            (*n_chunk, *target_families, max_edges * 2),
        ).fetchall()
        for r in rows:
            s_id, d_id, fam, conf = int(r[0]), int(r[1]), int(r[2]), float(r[3])
            ek = (s_id, d_id, fam)
            if ek in seen_edge_keys:
                continue
            seen_edge_keys.add(ek)
            sf = node_to_file.get(s_id)
            df = node_to_file.get(d_id)
            if sf is None:
                continue
            if df is not None and sf != df:
                lrel = fam_to_lifted.get(fam)
                if lrel is not None:
                    _record_edge(sf, df, lrel, conf)
                    active_syms_by_file[sf].add(s_id)
                    active_syms_by_file[df].add(d_id)
            elif fam == int(RelationFamily.HTTP_LINK):
                prev_c = http_bridge_files[d_id].get(sf, 0.0)
                if conf > prev_c:
                    http_bridge_files[d_id][sf] = conf
                active_syms_by_file[sf].add(s_id)
            elif fam == int(RelationFamily.ACCESSES_DATA):
                prev_c = data_bridge_files[d_id].get(sf, 0.0)
                if conf > prev_c:
                    data_bridge_files[d_id][sf] = conf
                active_syms_by_file[sf].add(s_id)

    # Also capture incoming HTTP_LINK / ACCESSES_DATA edges pointing from shared ROUTE/DATA nodes.
    for start in range(0, len(node_ids), 400):
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            break
        in_chunk = node_ids[start : start + 400]
        ph = ",".join("?" for _ in in_chunk)
        rows = conn.execute(
            f"SELECT src_id, dst_id, family, confidence FROM edges "
            f"WHERE dst_id IN ({ph}) AND family IN (?, ?) AND trusted = 1 "
            f"LIMIT ?",
            (
                *in_chunk,
                int(RelationFamily.HTTP_LINK),
                int(RelationFamily.ACCESSES_DATA),
                max_edges,
            ),
        ).fetchall()
        for r in rows:
            s_id, d_id, fam, conf = int(r[0]), int(r[1]), int(r[2]), float(r[3])
            df = node_to_file.get(d_id)
            if df is None:
                continue
            if fam == int(RelationFamily.HTTP_LINK):
                prev_c = http_bridge_files[s_id].get(df, 0.0)
                if conf > prev_c:
                    http_bridge_files[s_id][df] = conf
                active_syms_by_file[df].add(d_id)
            elif fam == int(RelationFamily.ACCESSES_DATA):
                prev_c = data_bridge_files[s_id].get(df, 0.0)
                if conf > prev_c:
                    data_bridge_files[s_id][df] = conf
                active_syms_by_file[df].add(d_id)

    # 3. Lift 4-hop shared ROUTE and DATA bridges into direct FILE <-> FILE edges.
    for bridge_map, lrel in (
        (http_bridge_files, LiftedRelation.FILE_HTTP_LINK),
        (data_bridge_files, LiftedRelation.FILE_ACCESSES_DATA),
    ):
        for _bridge_nid, f_confs in bridge_map.items():
            # Skip ultra-high-fanout generic hubs (e.g., global table/root route in >20 files)
            if len(f_confs) < 2 or len(f_confs) > 20:
                continue
            items = sorted(f_confs.items())
            for i in range(len(items)):
                fa, ca = items[i]
                for j in range(i + 1, len(items)):
                    fb, cb = items[j]
                    pair_conf = min(ca, cb)
                    _record_edge(fa, fb, lrel, pair_conf)
                    _record_edge(fb, fa, lrel, pair_conf)

    if not agg:
        return _empty_lifted_graph(ordered_fids)

    # 4. Hub-dampened weights and compact bidirectional arrays.
    deg: dict[int, int] = defaultdict(int)
    for sf, df, _rel in agg:
        deg[sf] += 1
        deg[df] += 1

    lifted_edges: list[LiftedEdge] = []
    for (sf, df, rel), (cnt_f, max_c) in sorted(
        agg.items(), key=lambda kv: (-kv[1][1] * math.log1p(kv[1][0]), kv[0][0], kv[0][1], kv[0][2])
    ):
        if len(lifted_edges) >= max_edges // 2:
            break
        rel_w = LIFTED_RELATION_WEIGHTS.get(rel, 0.5)
        damp = 1.0 / math.sqrt((1.0 + deg[sf]) * (1.0 + deg[df]))
        w = float(rel_w * max_c * math.log1p(cnt_f) * damp)
        lifted_edges.append(
            LiftedEdge(
                src_file_id=sf,
                dst_file_id=df,
                relation=rel,
                count=int(cnt_f),
                max_confidence=float(max_c),
                weight=w,
            )
        )

    f2i = {fid: i for i, fid in enumerate(ordered_fids)}
    n_e = len(lifted_edges)
    e_src = np.empty(n_e * 2, dtype=np.int32)
    e_dst = np.empty(n_e * 2, dtype=np.int32)
    e_rel = np.empty(n_e * 2, dtype=np.int8)
    e_w = np.empty(n_e * 2, dtype=np.float32)

    for idx, le in enumerate(lifted_edges):
        u = f2i[le.src_file_id]
        v = f2i[le.dst_file_id]
        e_src[idx] = u
        e_dst[idx] = v
        e_rel[idx] = int(le.relation)
        e_w[idx] = le.weight

        r_idx = n_e + idx
        e_src[r_idx] = v
        e_dst[r_idx] = u
        e_rel[r_idx] = int(le.relation) + LIFTED_REVERSE_OFFSET
        e_w[r_idx] = le.weight * 0.85

    return LiftedFileGraph(
        file_ids=ordered_fids,
        file_to_idx=f2i,
        edges=tuple(lifted_edges),
        edge_src=e_src,
        edge_dst=e_dst,
        edge_rel=e_rel,
        edge_weight=e_w,
        file_symbol_counts=dict(file_sym_counts),
        file_active_symbol_counts={fid: len(s) for fid, s in active_syms_by_file.items()},
    )


def compute_personalized_lifted_pagerank(
    lifted: LiftedFileGraph,
    seed_weights: dict[int, float],
    *,
    alpha: float = 0.65,
    reverse_weight: float = 0.35,
    max_iter: int = 60,
    tol: float = 1e-5,
    deadline_monotonic: float | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[dict[int, float], PageRankResult]:
    """Run query-personalized sparse PageRank over canonical + dampened reverse lifted edges.

    Distinguishes canonical directed edges from generated reverse edges so genuine reciprocal
    dependencies are preserved without double-counting synthetic reverse edges, and dampens
    transitions into ultra-high-in-degree generic hubs.
    """
    n = len(lifted.file_ids)
    if n == 0 or not lifted.edges or not seed_weights:
        empty = PageRankResult(np.zeros(n, dtype=np.float64), True, 0, 0.0, 0.0)
        return {}, empty

    v = np.zeros(n, dtype=np.float64)
    for fid, sc in seed_weights.items():
        idx = lifted.file_to_idx.get(int(fid))
        if idx is not None and math.isfinite(sc) and sc > 0.0:
            v[idx] = float(sc)
    if float(np.sum(v)) <= 1e-15:
        empty = PageRankResult(np.zeros(n, dtype=np.float64), True, 0, 0.0, 0.0)
        return {}, empty

    # Aggregate parallel canonical relations cleanly (diminishing returns on multi-rel pairs).
    canon_pair: dict[tuple[int, int], float] = {}
    canon_in_deg: dict[int, int] = defaultdict(int)
    for le in lifted.edges:
        u = lifted.file_to_idx.get(le.src_file_id)
        d = lifted.file_to_idx.get(le.dst_file_id)
        if u is None or d is None or u == d:
            continue
        w = max(0.02, float(le.weight))
        prev = canon_pair.get((u, d))
        if prev is None:
            canon_in_deg[d] += 1
            canon_pair[(u, d)] = w
        else:
            canon_pair[(u, d)] = max(prev, w) + 0.25 * min(prev, w)

    # Hub control (D.9): dampen transitions flowing into high-in-degree utility hubs.
    pair_w: dict[tuple[int, int], float] = {}
    for (u, d), w in canon_pair.items():
        hub_factor = 1.0 / math.sqrt(max(1.0, float(canon_in_deg.get(d, 1))))
        pair_w[(u, d)] = w * hub_factor

    rev_scale = max(0.0, min(1.0, float(reverse_weight)))
    if rev_scale > 0.0:
        for (u, d), w in canon_pair.items():
            # Only synthesize reverse transition when (d, u) is not already a real canonical edge.
            if (d, u) not in canon_pair:
                hub_src = 1.0 / math.sqrt(max(1.0, float(canon_in_deg.get(d, 1))))
                pair_w[(d, u)] = w * rev_scale * hub_src

    u_list = [k[0] for k in pair_w]
    d_list = [k[1] for k in pair_w]
    w_list = list(pair_w.values())
    res = compute_sparse_pagerank(
        n,
        u_list,
        d_list,
        w_list,
        personalization=v,
        alpha=alpha,
        max_iter=max_iter,
        tol=tol,
        deadline_monotonic=deadline_monotonic,
        cancel_event=cancel_event,
    )
    scores = {
        lifted.file_ids[i]: float(res.scores[i])
        for i in range(n)
        if res.scores[i] > 1e-9
    }
    return scores, res


def propagate_lifted_scores(
    lifted: LiftedFileGraph,
    seed_scores: dict[int, float],
    *,
    steps: int = 2,
    alpha: float = 0.22,
    reverse_weight: float = 0.55,
) -> dict[int, float]:
    """Run bounded non-backtracking message passing over lifted FILE <-> FILE typed edges.

    Prevents synthetic generated reverse edges from bouncing a seed's own score back to itself
    (while preserving real reciprocal canonical edges and true cycles).
    """
    n = len(lifted.file_ids)
    if n == 0 or not lifted.edges or not seed_scores:
        return {}

    s0 = np.zeros(n, dtype=np.float64)
    for fid, sc in seed_scores.items():
        idx = lifted.file_to_idx.get(fid)
        if idx is not None and math.isfinite(sc) and sc > 0.0:
            s0[idx] = float(sc)

    max_s0 = float(np.max(s0))
    if max_s0 <= 1e-12:
        return {}
    s_norm = s0 / max_s0

    canon_pair: dict[tuple[int, int], float] = {}
    for le in lifted.edges:
        u = lifted.file_to_idx.get(le.src_file_id)
        d = lifted.file_to_idx.get(le.dst_file_id)
        if u is None or d is None or u == d:
            continue
        w = max(0.02, float(le.weight))
        prev = canon_pair.get((u, d))
        canon_pair[(u, d)] = w if prev is None else max(prev, w) + 0.25 * min(prev, w)

    if not canon_pair:
        return {}

    e_src_l: list[int] = []
    e_dst_l: list[int] = []
    e_w_l: list[float] = []
    synth_rev_pairs: list[tuple[int, int]] = []  # (orig_u, orig_v) where (v->u) is synthetic
    rev_scale = max(0.0, min(1.0, float(reverse_weight)))
    for (u, d), w in canon_pair.items():
        e_src_l.append(u)
        e_dst_l.append(d)
        e_w_l.append(w)
        if rev_scale > 0.0 and (d, u) not in canon_pair:
            e_src_l.append(d)
            e_dst_l.append(u)
            e_w_l.append(w * rev_scale)
            synth_rev_pairs.append((u, d))

    src_arr = np.asarray(e_src_l, dtype=np.int32)
    dst_arr = np.asarray(e_dst_l, dtype=np.int32)
    w_arr = np.asarray(e_w_l, dtype=np.float64)

    in_sum = np.zeros(n, dtype=np.float64)
    np.add.at(in_sum, dst_arr, w_arr)
    norm_w = w_arr / np.maximum(in_sum[dst_arr], 1e-9)
    edge_norm_map: dict[tuple[int, int], float] = {
        (int(u), int(d)): float(nw)
        for u, d, nw in zip(src_arr.tolist(), dst_arr.tolist(), norm_w.tolist(), strict=True)
    }

    state = s_norm.copy()
    prev_state = np.zeros(n, dtype=np.float64)
    n_steps = max(1, min(4, int(steps)))
    for step_i in range(n_steps):
        msg = np.zeros(n, dtype=np.float64)
        np.add.at(msg, dst_arr, state[src_arr] * norm_w)
        # Cancel immediate 2-hop synthetic reverse echo back to pure origin nodes.
        if step_i >= 1 and synth_rev_pairs:
            for orig_u, orig_v in synth_rev_pairs:
                w_fwd = edge_norm_map.get((orig_u, orig_v), 0.0)
                w_rev = edge_norm_map.get((orig_v, orig_u), 0.0)
                echo_u = alpha * prev_state[orig_u] * w_fwd * w_rev
                if echo_u > 0.0:
                    msg[orig_u] = max(0.0, msg[orig_u] - echo_u)
                echo_v = alpha * prev_state[orig_v] * w_rev * w_fwd
                if echo_v > 0.0:
                    msg[orig_v] = max(0.0, msg[orig_v] - echo_v)
        prev_state = state
        state = (1.0 - alpha) * s_norm + alpha * msg

    prop = np.maximum(0.0, state - (1.0 - alpha) * s_norm)
    max_p = float(np.max(prop))
    if max_p <= 1e-12:
        return {}
    prop = np.clip(prop / max_p, 0.0, 1.0)
    return {
        lifted.file_ids[i]: float(prop[i])
        for i in range(n)
        if prop[i] > 1e-6
    }


def compute_lifted_node_features(
    lifted: LiftedFileGraph,
    candidate_file_ids: Sequence[int],
    seed_scores: dict[int, float],
) -> np.ndarray:
    """Compute the 8 lifted structural features (slots 40..47 of features-v2)."""
    n = len(candidate_file_ids)
    out = np.zeros((n, 8), dtype=np.float32)
    if n == 0 or not lifted.edges:
        return out

    max_seed = max((float(v) for v in seed_scores.values() if math.isfinite(v)), default=0.0)
    norm_seed = {
        fid: (max(0.0, float(v)) / max_seed if max_seed > 1e-12 else 0.0)
        for fid, v in seed_scores.items()
    }
    ppr = propagate_lifted_scores(lifted, norm_seed, steps=2, alpha=0.25)

    call_in: dict[int, float] = defaultdict(float)
    call_out: dict[int, float] = defaultdict(float)
    http_sig: dict[int, float] = defaultdict(float)
    data_sig: dict[int, float] = defaultdict(float)
    inh_sig: dict[int, float] = defaultdict(float)
    deg: dict[int, int] = defaultdict(int)

    for le in lifted.edges:
        deg[le.src_file_id] += 1
        deg[le.dst_file_id] += 1
        s_src = norm_seed.get(le.src_file_id, 0.0)
        s_dst = norm_seed.get(le.dst_file_id, 0.0)
        if le.relation == LiftedRelation.FILE_CALLS:
            call_in[le.dst_file_id] += le.weight * s_src
            call_out[le.src_file_id] += le.weight * s_dst
        elif le.relation == LiftedRelation.FILE_HTTP_LINK:
            http_sig[le.dst_file_id] += le.weight * s_src
            http_sig[le.src_file_id] += le.weight * s_dst
        elif le.relation == LiftedRelation.FILE_ACCESSES_DATA:
            data_sig[le.dst_file_id] += le.weight * s_src
            data_sig[le.src_file_id] += le.weight * s_dst
        elif le.relation == LiftedRelation.FILE_INHERITS:
            inh_sig[le.dst_file_id] += le.weight * s_src
            inh_sig[le.src_file_id] += le.weight * s_dst

    for i, fid in enumerate(candidate_file_ids):
        tot_syms = max(1, lifted.file_symbol_counts.get(fid, 0))
        act_syms = lifted.file_active_symbol_counts.get(fid, 0)
        out[i, 0] = float(min(1.0, math.log1p(call_in.get(fid, 0.0))))
        out[i, 1] = float(min(1.0, math.log1p(call_out.get(fid, 0.0))))
        out[i, 2] = float(min(1.0, math.log1p(http_sig.get(fid, 0.0))))
        out[i, 3] = float(min(1.0, math.log1p(data_sig.get(fid, 0.0))))
        out[i, 4] = float(min(1.0, math.log1p(inh_sig.get(fid, 0.0))))
        out[i, 5] = float(ppr.get(fid, 0.0))
        out[i, 6] = float(min(1.0, math.log1p(deg.get(fid, 0)) / 6.0))
        out[i, 7] = float(min(1.0, act_syms / tot_syms))

    return out


def rank_lifted_repo_map(
    snap: Any,
    *,
    max_files: int = 40,
    max_symbols_per_file: int = 6,
    seed_weights: dict[int, float] | None = None,
    deadline_monotonic: float | None = None,
) -> list[RepoMapEntry]:
    """Compute a deterministic, mass-conserving PageRank RepoMap over structural hubs.

    When `seed_weights` is None, computes global structural PageRank and caches per immutable
    snapshot. When `seed_weights` is provided, computes query-personalized PageRank without
    polluting the global snapshot cache.
    """
    ckey_pref = _snap_cache_prefix(snap.conn, snap)
    rm_key = (ckey_pref, int(max_files), int(max_symbols_per_file))
    if seed_weights is None and ckey_pref:
        with _STRUCT_CACHE_LOCK:
            cached = _REPO_MAP_CACHE.get(rm_key)
            if cached is not None:
                _REPO_MAP_CACHE.move_to_end(rm_key)
                return list(cached)

    top_rows = select_top_structural_file_ids(
        snap.conn,
        limit=1000,
        include_tests=False,
        include_docs=False,
        skip_data_assets=True,
    )
    if not top_rows:
        fallback_rows = snap.conn.execute(
            "SELECT file_id, path, language, sha256, parse_status "
            "FROM files ORDER BY size DESC, file_id ASC LIMIT ?",
            (max(max_files, 64),),
        ).fetchall()
        top_rows = [
            (int(r[0]), str(r[1]), str(r[2]), str(r[3]), str(r[4])) for r in fallback_rows
        ]
    if not top_rows:
        return []

    fids = [r[0] for r in top_rows]
    meta_by_id = {r[0]: (r[1], r[2]) for r in top_rows}
    if seed_weights:
        missing_seeds = [int(fid) for fid in seed_weights if int(fid) not in meta_by_id][:64]
        if missing_seeds:
            ph_ms = ",".join("?" for _ in missing_seeds)
            for mr in snap.conn.execute(
                f"SELECT file_id, path, language FROM files WHERE file_id IN ({ph_ms})",
                missing_seeds,
            ).fetchall():
                mfid = int(mr[0])
                fids.append(mfid)
                meta_by_id[mfid] = (str(mr[1]), str(mr[2]))

    lifted = build_lifted_file_subgraph(
        snap, fids, max_edges=16384, deadline_monotonic=deadline_monotonic
    )

    n = len(fids)
    f2i = {fid: i for i, fid in enumerate(fids)}
    in_deg: dict[int, int] = defaultdict(int)
    out_deg: dict[int, int] = defaultdict(int)

    # Deduplicate canonical (u, v) pairs with diminishing returns for multi-relation links.
    pair_w: dict[tuple[int, int], float] = {}
    for le in lifted.edges:
        u = f2i.get(le.src_file_id)
        v = f2i.get(le.dst_file_id)
        if u is None or v is None or u == v:
            continue
        out_deg[le.src_file_id] += 1
        in_deg[le.dst_file_id] += 1
        w = max(0.05, float(le.weight))
        prev = pair_w.get((u, v))
        pair_w[(u, v)] = w if prev is None else max(prev, w) + 0.25 * min(prev, w)

    pers_vec: np.ndarray | None = None
    if seed_weights:
        pers_vec = np.zeros(n, dtype=np.float64)
        for fid, sc in seed_weights.items():
            idx = f2i.get(int(fid))
            if idx is not None and math.isfinite(sc) and sc > 0.0:
                pers_vec[idx] = float(sc)
        if float(np.sum(pers_vec)) <= 1e-15:
            pers_vec = None

    pr_res = compute_sparse_pagerank(
        n,
        [k[0] for k in pair_w],
        [k[1] for k in pair_w],
        list(pair_w.values()),
        personalization=pers_vec,
        alpha=0.85,
        max_iter=100,
        tol=1e-7,
        deadline_monotonic=deadline_monotonic,
    )
    pr = pr_res.scores

    ranked_indices = sorted(
        range(n),
        key=lambda i: (-float(pr[i]), -in_deg.get(fids[i], 0), meta_by_id[fids[i]][0]),
    )[:max_files]
    top_fids = [fids[i] for i in ranked_indices]

    syms_by_file: dict[int, list[str]] = defaultdict(list)
    if top_fids:
        ph = ",".join("?" for _ in top_fids)
        sym_rows = snap.conn.execute(
            f"SELECT file_id, qualname, subtype, line_start FROM nodes "
            f"WHERE file_id IN ({ph}) AND +kind = ? "
            f"ORDER BY file_id ASC, line_start ASC",
            (*top_fids, int(NodeKind.SYMBOL)),
        ).fetchall()
        for sr in sym_rows:
            fid = int(sr[0])
            qn = str(sr[1])
            if qn.startswith("_") and not qn.startswith("__init__"):
                continue
            if len(syms_by_file[fid]) < max_symbols_per_file:
                syms_by_file[fid].append(f"{qn}:L{int(sr[3])}")

    entries: list[RepoMapEntry] = []
    for i in ranked_indices:
        fid = fids[i]
        fp, lang = meta_by_id[fid]
        entries.append(
            RepoMapEntry(
                file_id=fid,
                path=fp,
                language=lang,
                rank_score=round(float(pr[i]), 6),
                in_degree=in_deg.get(fid, 0),
                out_degree=out_deg.get(fid, 0),
                symbols=tuple(syms_by_file.get(fid, ())),
            )
        )
    if seed_weights is None and ckey_pref:
        with _STRUCT_CACHE_LOCK:
            while len(_REPO_MAP_CACHE) >= _STRUCT_CACHE_MAX:
                _REPO_MAP_CACHE.popitem(last=False)
            _REPO_MAP_CACHE[rm_key] = list(entries)
    return entries


__all__ = [
    "LIFTED_RELATION_WEIGHTS",
    "LIFTED_REVERSE_OFFSET",
    "NUM_LIFTED_DIRECTIONAL_RELATIONS",
    "LiftedEdge",
    "LiftedFileGraph",
    "LiftedRelation",
    "PageRankResult",
    "RepoMapEntry",
    "build_lifted_file_subgraph",
    "clear_lifted_caches",
    "compute_lifted_node_features",
    "compute_personalized_lifted_pagerank",
    "compute_sparse_pagerank",
    "propagate_lifted_scores",
    "rank_lifted_repo_map",
    "select_top_structural_file_ids",
]
