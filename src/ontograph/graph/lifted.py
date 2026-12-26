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
import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from enum import IntEnum
from typing import Any

import numpy as np

from ontograph.graph.ontology import NodeKind, RelationFamily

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
    # Compute structural importance in SQL: 2 * file-touching edges + symbol count.
    rows = conn.execute(
        """
        WITH sym_cnt AS (
            SELECT file_id, COUNT(*) AS sc
            FROM nodes
            WHERE file_id IS NOT NULL AND kind = ?
            GROUP BY file_id
        ),
        edge_deg AS (
            SELECT n.file_id AS fid, COUNT(*) AS dc
            FROM edges e
            JOIN nodes n ON n.node_id = e.src_id OR n.node_id = e.dst_id
            WHERE n.file_id IS NOT NULL AND e.trusted = 1 AND e.family != ?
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
        (int(NodeKind.SYMBOL), int(RelationFamily.CONTAINS), cap * 3),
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
) -> LiftedFileGraph:
    """Lift multi-hop symbol/route/data relations into direct weighted FILE <-> FILE edges."""
    ordered_fids = tuple(dict.fromkeys(int(fid) for fid in candidate_file_ids))
    if len(ordered_fids) < 2:
        return _empty_lifted_graph(ordered_fids)

    cand_set = set(ordered_fids)
    conn = snap.conn

    # 1. Fetch bounded nodes belonging to candidate files (FILE + SYMBOL + ROUTE/DATA if owned).
    node_to_file: dict[int, int] = {}
    file_sym_counts: dict[int, int] = defaultdict(int)
    file_node_counts: dict[int, int] = defaultdict(int)
    node_ids: list[int] = []
    for start in range(0, len(ordered_fids), 400):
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


def propagate_lifted_scores(
    lifted: LiftedFileGraph,
    seed_scores: dict[int, float],
    *,
    steps: int = 2,
    alpha: float = 0.22,
) -> dict[int, float]:
    """Run bounded 2-hop personalized message passing over lifted FILE <-> FILE typed edges."""
    n = len(lifted.file_ids)
    if n == 0 or lifted.edge_src.size == 0 or not seed_scores:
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

    # Row-normalize incoming lifted edge weights per destination node to prevent hub runaway.
    in_sum = np.zeros(n, dtype=np.float64)
    np.add.at(in_sum, lifted.edge_dst, lifted.edge_weight.astype(np.float64))
    norm_w = lifted.edge_weight.astype(np.float64) / np.maximum(in_sum[lifted.edge_dst], 1e-6)

    state = s_norm.copy()
    for _ in range(max(1, min(4, steps))):
        msg = np.zeros(n, dtype=np.float64)
        np.add.at(msg, lifted.edge_dst, state[lifted.edge_src] * norm_w)
        state = (1.0 - alpha) * s_norm + alpha * msg

    # Return strictly the incremental graph-propagated delta in [0, 1]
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
) -> list[RepoMapEntry]:
    """Compute a deterministic Aider-style PageRank RepoMap over degree-ranked structural hubs."""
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
    lifted = build_lifted_file_subgraph(snap, fids, max_edges=16384)

    n = len(fids)
    f2i = {fid: i for i, fid in enumerate(fids)}
    pr = np.full(n, 1.0 / max(1, n), dtype=np.float64)
    in_deg: dict[int, int] = defaultdict(int)
    out_deg: dict[int, int] = defaultdict(int)

    if lifted.edges:
        out_w = np.zeros(n, dtype=np.float64)
        e_u: list[int] = []
        e_v: list[int] = []
        e_w: list[float] = []
        for le in lifted.edges:
            u = f2i.get(le.src_file_id)
            v = f2i.get(le.dst_file_id)
            if u is None or v is None:
                continue
            out_deg[le.src_file_id] += 1
            in_deg[le.dst_file_id] += 1
            e_u.append(u)
            e_v.append(v)
            e_w.append(max(0.05, le.weight))
            out_w[u] += max(0.05, le.weight)
        if e_u:
            u_arr = np.asarray(e_u, dtype=np.int32)
            v_arr = np.asarray(e_v, dtype=np.int32)
            w_arr = np.asarray(e_w, dtype=np.float64) / np.maximum(out_w[u_arr], 1e-9)
            damping = 0.85
            base_pr = (1.0 - damping) / n
            for _ in range(12):
                nxt = np.full(n, base_pr, dtype=np.float64)
                np.add.at(nxt, v_arr, damping * pr[u_arr] * w_arr)
                pr = nxt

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
            f"WHERE file_id IN ({ph}) AND kind = ? "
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
    return entries


__all__ = [
    "LIFTED_RELATION_WEIGHTS",
    "LIFTED_REVERSE_OFFSET",
    "NUM_LIFTED_DIRECTIONAL_RELATIONS",
    "LiftedEdge",
    "LiftedFileGraph",
    "LiftedRelation",
    "RepoMapEntry",
    "build_lifted_file_subgraph",
    "compute_lifted_node_features",
    "propagate_lifted_scores",
    "rank_lifted_repo_map",
    "select_top_structural_file_ids",
]
