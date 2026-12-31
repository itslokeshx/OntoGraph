from __future__ import annotations

import math
import re
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from ontograph.context_packing.p3_policy import active_p3_policy
from ontograph.context_packing.selection import _fast_doc_tokens
from ontograph.graph.ontology import RelationFamily
from ontograph.graph.traversal import neighbors_for_node
from ontograph.mcp.auth import is_secret_relative_path
from ontograph.retrieval.source_classifier import (
    SourceCategory,
    classify_source_path,
    is_test_path,
    is_vendor_or_example_path,
)

_SYNTH_CALLBACK_RE = re.compile(r"<[A-Za-z_][A-Za-z0-9_]*@\d+>")
_LOW_PRIORITY_CATS: frozenset[SourceCategory] = frozenset(
    {
        SourceCategory.GENERATED,
        SourceCategory.FIXTURE_MOCK,
        SourceCategory.VENDOR,
        SourceCategory.EXAMPLE_TUTORIAL,
        SourceCategory.DOCS,
    }
)

GraphEvidenceMode = Literal["one_hop", "typed_bfs", "local_ppr", "none"]

_RELATION_WEIGHTS: dict[str, float] = {
    "CALLS": 1.0,
    "REV_CALLS": 0.9,
    "HTTP_LINK": 1.0,
    "REV_HTTP_LINK": 0.95,
    "UI_LINK": 0.95,
    "REV_UI_LINK": 0.9,
    "INHERITS": 0.75,
    "REV_INHERITS": 0.65,
    "ACCESSES_DATA": 0.6,
    "REV_ACCESSES_DATA": 0.55,
    "IMPORTS": 0.25,
    "REV_IMPORTS": 0.2,
}

_ALLOWED_FAMILIES: frozenset[RelationFamily] = frozenset(
    {
        RelationFamily.CALLS,
        RelationFamily.HTTP_LINK,
        RelationFamily.UI_LINK,
        RelationFamily.INHERITS,
        RelationFamily.ACCESSES_DATA,
        RelationFamily.IMPORTS,
        RelationFamily.TESTS,
    }
)


@dataclass(frozen=True)
class PPRResult:
    scores: dict[int, float]
    iterations: int
    converged: bool
    l1_delta: float
    mass_sum: float


@dataclass(frozen=True)
class RankedGraphNode:
    node_id: int
    qualname: str
    path: str
    line_start: int
    hop: int
    score: float
    is_seed: bool
    via_relation: str


@dataclass(frozen=True)
class GraphEvidenceBundle:
    mode: GraphEvidenceMode
    edges: tuple[tuple[str, str, str, str, str, str], ...]
    related_tests: tuple[tuple[str, str], ...]
    ranked_nodes: tuple[RankedGraphNode, ...]
    edges_examined: int
    edges_returned: int
    nodes_visited: int
    elapsed_ms: float
    ppr_iterations: int = 0
    timed_out: bool = False
    direct_callers: tuple[tuple[str, str, int], ...] = ()
    direct_callees: tuple[tuple[str, str, int], ...] = ()


def run_local_ppr(
    node_ids: list[int],
    weighted_edges: list[tuple[int, int, float]],
    seed_weights: dict[int, float],
    *,
    damping: float = 0.75,
    max_iters: int = 12,
    tol: float = 1e-5,
) -> PPRResult:
    if not node_ids or not seed_weights:
        return PPRResult({}, 0, True, 0.0, 0.0)
    idx_of = {nid: i for i, nid in enumerate(node_ids)}
    n = len(node_ids)
    s = np.zeros(n, dtype=np.float64)
    for nid, w in seed_weights.items():
        if nid in idx_of and w > 0.0 and math.isfinite(w):
            s[idx_of[nid]] += float(w)
    s_sum = float(s.sum())
    if s_sum <= 0.0:
        return PPRResult({}, 0, True, 0.0, 0.0)
    s /= s_sum

    w_mat = np.zeros((n, n), dtype=np.float64)
    for u, v, w in weighted_edges:
        iu = idx_of.get(u)
        iv = idx_of.get(v)
        if iu is not None and iv is not None and iu != iv and w > 0.0 and math.isfinite(w):
            w_mat[iu, iv] += float(w)
    row_sums = w_mat.sum(axis=1)
    dangling = row_sums <= 0.0
    nz = ~dangling
    if np.any(nz):
        w_mat[nz] /= row_sums[nz, None]
    w_t = w_mat.T

    p = s.copy()
    delta = 0.0
    iters = 0
    converged = False
    for it in range(1, max(1, int(max_iters)) + 1):
        iters = it
        dm = float(p[dangling].sum()) if np.any(dangling) else 0.0
        p_next = (1.0 - damping) * s + damping * (w_t @ p + dm * s)
        if not np.all(np.isfinite(p_next)):
            p_next = s.copy()
            break
        delta = float(np.abs(p_next - p).sum())
        p = p_next
        if delta < tol:
            converged = True
            break

    total_mass = float(p.sum())
    if total_mass > 0.0 and math.isfinite(total_mass):
        p /= total_mass
        total_mass = float(p.sum())
    scores = {node_ids[i]: float(p[i]) for i in range(n)}
    return PPRResult(
        scores=scores,
        iterations=iters,
        converged=converged,
        l1_delta=delta,
        mass_sum=total_mass,
    )


def collect_graph_evidence(
    snap: Any,
    *,
    seed_node_ids: list[int],
    query_terms: set[str],
    pool_paths: set[str],
    mode: GraphEvidenceMode = "typed_bfs",
    max_hops: int = 2,
    per_seed_neighbors: int = 16,
    max_nodes: int = 128,
    max_edges: int = 512,
    include_tests: bool = False,
    deadline: float | None = None,
) -> GraphEvidenceBundle:
    t0 = time.perf_counter()
    if mode == "none" or not seed_node_ids or snap.graph is None:
        return GraphEvidenceBundle(
            mode=mode,
            edges=(),
            related_tests=(),
            ranked_nodes=(),
            edges_examined=0,
            edges_returned=0,
            nodes_visited=0,
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    eff_hops = 1 if mode == "one_hop" else max(1, min(2, int(max_hops)))
    seed_list = [
        int(nid)
        for nid in dict.fromkeys(seed_node_ids)
        if snap.graph.dense_index(int(nid)) is not None
    ]
    if not seed_list:
        return GraphEvidenceBundle(
            mode=mode,
            edges=(),
            related_tests=(),
            ranked_nodes=(),
            edges_examined=0,
            edges_returned=0,
            nodes_visited=0,
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    visited: dict[int, int] = {nid: 0 for nid in seed_list}
    via_rel: dict[int, str] = {nid: "SEED" for nid in seed_list}
    queue: deque[tuple[int, int]] = deque((nid, 0) for nid in seed_list)
    raw_edges: list[tuple[int, int, str, float, str, int, float]] = []
    seen_directed: set[tuple[int, int, str]] = set()
    edges_examined = 0
    timed_out = False

    while queue:
        if deadline is not None and time.perf_counter() >= deadline:
            timed_out = True
            break
        cur, hop = queue.popleft()
        if hop >= eff_hops:
            continue
        nbrs = neighbors_for_node(
            snap.graph,
            cur,
            direction="both",
            relations=set(_ALLOWED_FAMILIES),
            min_confidence=0.6,
            limit=per_seed_neighbors,
        )
        for nb in nbrs:
            edges_examined += 1
            if len(raw_edges) >= max_edges:
                break
            dst = int(nb.dst_db_id)
            if dst == cur:
                continue
            rname = nb.relation_name
            dkey = (cur, dst, rname)
            if dkey in seen_directed:
                continue
            seen_directed.add(dkey)
            ev = "c" if nb.confidence >= 0.7 else "i"
            raw_edges.append(
                (cur, dst, rname, float(nb.confidence), ev, hop + 1, float(nb.dampened_weight))
            )
            if (
                rname not in ("TESTS", "REV_TESTS")
                and dst not in visited
                and len(visited) < max_nodes
            ):
                visited[dst] = hop + 1
                via_rel[dst] = rname
                if hop + 1 < eff_hops:
                    queue.append((dst, hop + 1))

    all_ids = sorted(set(visited.keys()) | {e[1] for e in raw_edges})
    node_meta: dict[int, tuple[str, str, int]] = {}
    if all_ids:
        ph = ",".join("?" for _ in all_ids)
        for nr in snap.conn.execute(
            f"SELECT node_id, qualname, file_path, line_start FROM nodes "
            f"WHERE node_id IN ({ph}) AND file_path IS NOT NULL",
            all_ids,
        ).fetchall():
            fp = str(nr[2])
            if not is_secret_relative_path(fp):
                node_meta[int(nr[0])] = (str(nr[1]), fp, int(nr[3] or 0))

    rel_tests: list[tuple[str, str]] = []
    seen_tests: set[str] = set()
    filtered_edges: list[tuple[int, int, str, float, str, int, float]] = []
    for u, v, rname, conf, ev, hop, dw in raw_edges:
        um = node_meta.get(u)
        vm = node_meta.get(v)
        if um is None or vm is None:
            continue
        up = um[1]
        dp = vm[1]
        if rname in ("TESTS", "REV_TESTS"):
            tp = dp if is_test_path(dp) else (up if is_test_path(up) else dp)
            if tp not in seen_tests and len(rel_tests) < 4:
                seen_tests.add(tp)
                rel_tests.append((tp, ev))
            if not include_tests:
                continue
        elif (is_test_path(dp) or is_test_path(up)) and not include_tests:
            tp = dp if is_test_path(dp) else up
            if tp not in seen_tests and len(rel_tests) < 4:
                seen_tests.add(tp)
                rel_tests.append((tp, ev))
            continue
        filtered_edges.append((u, v, rname, conf, ev, hop, dw))

    ppr_scores: dict[int, float] = {}
    ppr_iters = 0
    if mode == "local_ppr" and not timed_out:
        sub_nodes = sorted(nid for nid in visited if nid in node_meta)
        seed_w = {nid: 1.0 for nid in seed_list if nid in node_meta}
        w_edges: list[tuple[int, int, float]] = []
        for u, v, rname, conf, _ev, _hop, dw in filtered_edges:
            if u not in node_meta or v not in node_meta:
                continue
            if rname in ("TESTS", "REV_TESTS"):
                continue
            rw = _RELATION_WEIGHTS.get(rname, 0.3)
            w_val = rw * max(0.05, dw) * max(0.5, conf)
            v_cat = classify_source_path(node_meta[v][1])
            if is_vendor_or_example_path(node_meta[v][1]) or v_cat in _LOW_PRIORITY_CATS:
                w_val *= 0.35
            w_edges.append((u, v, w_val))
        ppr_res = run_local_ppr(sub_nodes, w_edges, seed_w, damping=0.75, max_iters=12, tol=1e-5)
        ppr_scores = ppr_res.scores
        ppr_iters = ppr_res.iterations

    bfs_scores: dict[int, float] = {nid: 1.0 for nid in seed_list if nid in node_meta}
    for _u, v, rname, conf, _ev, hop, dw in filtered_edges:
        if v not in node_meta or rname in ("TESTS", "REV_TESTS"):
            continue
        rw = _RELATION_WEIGHTS.get(rname, 0.3)
        vq, vp, _vln = node_meta[v]
        q_hit = 1.35 if (_fast_doc_tokens(vq) & query_terms) else 1.0
        pool_b = 1.25 if vp in pool_paths else 1.0
        hop_d = 1.0 if hop == 1 else 0.55
        sc_add = rw * dw * conf * q_hit * pool_b * hop_d
        vp_cat = classify_source_path(vp)
        if is_vendor_or_example_path(vp) or vp_cat in _LOW_PRIORITY_CATS:
            sc_add *= 0.35
        bfs_scores[v] = max(bfs_scores.get(v, 0.0), sc_add)

    seed_set = set(seed_list)
    ranked_nodes_list: list[RankedGraphNode] = []
    for nid, hop in visited.items():
        meta = node_meta.get(nid)
        if meta is None:
            continue
        qname, fpath, lstart = meta
        if not include_tests and is_test_path(fpath) and nid not in seed_set:
            continue
        sc_val = (
            ppr_scores.get(nid, 0.0)
            if mode == "local_ppr" and ppr_scores
            else bfs_scores.get(nid, 0.0)
        )
        ranked_nodes_list.append(
            RankedGraphNode(
                node_id=nid,
                qualname=qname,
                path=fpath,
                line_start=lstart,
                hop=hop,
                score=round(sc_val, 6),
                is_seed=nid in seed_set,
                via_relation=via_rel.get(nid, ""),
            )
        )
    ranked_nodes_list.sort(
        key=lambda n: (0 if n.is_seed else 1, -n.score, n.path, n.qualname, n.line_start, n.node_id)
    )

    p3 = active_p3_policy()
    scored_edges: list[tuple[float, str, str, str, str, str, str]] = []
    seen_canon: set[tuple[str, str, str, str, str]] = set()
    for u, v, rname, conf, ev, hop, dw in filtered_edges:
        if rname in ("IMPORTS", "REV_IMPORTS", "TESTS", "REV_TESTS"):
            continue
        uq, up, _ = node_meta[u]
        vq, vp, _ = node_meta[v]
        if up == vp and uq == vq:
            continue
        is_anon_edge = "<anon" in uq or "<anon" in vq
        is_synth_cb = bool(
            is_anon_edge
            or (
                p3.causal_evidence
                and (_SYNTH_CALLBACK_RE.search(uq) or _SYNTH_CALLBACK_RE.search(vq))
            )
        )
        is_same_file_ctor = up == vp and vq.endswith(".constructor")
        if is_synth_cb and is_same_file_ctor:
            continue
        is_ui_http = rname in ("UI_LINK", "REV_UI_LINK", "HTTP_LINK", "REV_HTTP_LINK")
        has_q_overlap = bool(_fast_doc_tokens(f"{uq} {vq}") & query_terms)
        e_sc = _RELATION_WEIGHTS.get(rname, 0.3) * 6.0 * conf
        if up != vp:
            e_sc += 2.5 if p3.causal_evidence else 2.0
        if vp in pool_paths:
            e_sc += 6.0
        if hop == 1:
            e_sc += 2.0
        if has_q_overlap:
            e_sc += 3.0
        if mode == "local_ppr" and ppr_scores:
            e_sc += 8.0 * ppr_scores.get(v, 0.0)
        else:
            e_sc += 2.0 * dw
        if is_synth_cb:
            if up == vp and not has_q_overlap and not is_ui_http:
                # Selectively demote irrelevant same-file boilerplate callback noise without
                # deleting cross-file, query-relevant, or UI/HTTP callback relationships.
                e_sc -= 8.0 if p3.causal_evidence else 5.0
            elif not has_q_overlap and not is_ui_http:
                e_sc -= 2.0
        if is_same_file_ctor:
            e_sc -= 6.0
        vp_cat = classify_source_path(vp)
        if is_vendor_or_example_path(vp) or (
            p3.source_classification and vp_cat in _LOW_PRIORITY_CATS and vp not in pool_paths
        ):
            e_sc -= 4.5 if p3.source_classification else 3.0
        scored_edges.append((-e_sc, uq, up, rname, vq, vp, ev))
    scored_edges.sort()

    edge_limit = 12 if p3.causal_evidence else 8
    out_edges: list[tuple[str, str, str, str, str, str]] = []
    for _neg, uq, up, rname, vq, vp, ev in scored_edges:
        canon = (vp, vq, rname[4:], up, uq) if rname.startswith("REV_") else (up, uq, rname, vp, vq)
        if canon in seen_canon:
            continue
        seen_canon.add(canon)
        out_edges.append((uq, up, rname, vq, vp, ev))
        if len(out_edges) >= edge_limit:
            break

    if len(out_edges) < edge_limit and not timed_out:
        from ontograph.resolve.literals import find_shared_literal_links

        seed_paths = list(dict.fromkeys(node_meta[nid][1] for nid in seed_list if nid in node_meta))
        lit_edges = find_shared_literal_links(
            snap,
            seed_paths=seed_paths,
            pool_paths=pool_paths,
            max_links=min(4 if p3.causal_evidence else 3, edge_limit - len(out_edges)),
            deadline=deadline,
        )
        for le in lit_edges:
            if le[0] == le[3] and le[1] == le[4]:
                continue
            canon_l = (le[1], le[0], le[2], le[4], le[3])
            if canon_l not in seen_canon:
                seen_canon.add(canon_l)
                out_edges.append(le)
                if len(out_edges) >= edge_limit:
                    break

    primary_seed_path = (
        node_meta[seed_list[0]][1] if seed_list and seed_list[0] in node_meta else ""
    )
    primary_seed_ids = {
        nid
        for nid in seed_list
        if nid in node_meta and (not primary_seed_path or node_meta[nid][1] == primary_seed_path)
    }
    caller_cands: list[tuple[float, str, str, int]] = []
    seen_callers: set[tuple[str, str, int]] = set()
    for u, v, rname, conf, _ev, hop, dw in filtered_edges:
        if hop != 1 or rname not in ("REV_CALLS", "CALLS"):
            continue
        if rname == "REV_CALLS" and u in primary_seed_ids and v not in primary_seed_ids:
            caller_meta = node_meta.get(v)
        elif rname == "CALLS" and v in primary_seed_ids and u not in primary_seed_ids:
            caller_meta = node_meta.get(u)
        else:
            continue
        if caller_meta is None:
            continue
        cq, cp, cln = caller_meta
        if not cp or cln <= 0 or (not include_tests and is_test_path(cp)):
            continue
        ckey = (cq, cp, cln)
        if ckey in seen_callers:
            continue
        seen_callers.add(ckey)
        c_sc = conf * max(0.2, dw)
        if cp != primary_seed_path:
            c_sc += 1.5
        if cp in pool_paths:
            c_sc += 2.0
        if is_vendor_or_example_path(cp):
            c_sc -= 3.0
        caller_cands.append((-c_sc, cq, cp, cln))
    caller_cands.sort(key=lambda t: (t[0], t[2], t[3], t[1]))
    direct_callers = tuple((cq, cp, cln) for _sc, cq, cp, cln in caller_cands[:3])

    callee_cands: list[tuple[float, str, str, int]] = []
    seen_callees: set[tuple[str, str, int]] = set()
    for u, v, rname, conf, _ev, hop, dw in filtered_edges:
        if hop != 1 or rname not in ("CALLS", "REV_CALLS"):
            continue
        if rname == "CALLS" and u in primary_seed_ids and v not in primary_seed_ids:
            callee_meta = node_meta.get(v)
        elif rname == "REV_CALLS" and v in primary_seed_ids and u not in primary_seed_ids:
            callee_meta = node_meta.get(u)
        else:
            continue
        if callee_meta is None:
            continue
        dq, dp, dln = callee_meta
        if not dp or dln <= 0 or (not include_tests and is_test_path(dp)):
            continue
        if dp == primary_seed_path and _SYNTH_CALLBACK_RE.search(dq):
            continue
        dkey_c = (dq, dp, dln)
        if dkey_c in seen_callees:
            continue
        seen_callees.add(dkey_c)
        d_sc = conf * max(0.2, dw)
        if dp != primary_seed_path:
            d_sc += 1.5
        if dp in pool_paths:
            d_sc += 2.0
        if is_vendor_or_example_path(dp) or classify_source_path(dp) in _LOW_PRIORITY_CATS:
            d_sc -= 3.5
        callee_cands.append((-d_sc, dq, dp, dln))
    callee_cands.sort(key=lambda t: (t[0], t[2], t[3], t[1]))
    direct_callees = tuple((dq, dp, dln) for _sc, dq, dp, dln in callee_cands[:4])

    return GraphEvidenceBundle(
        mode=mode,
        edges=tuple(out_edges),
        related_tests=tuple(rel_tests),
        ranked_nodes=tuple(ranked_nodes_list),
        edges_examined=edges_examined,
        edges_returned=len(out_edges),
        nodes_visited=len(visited),
        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        ppr_iterations=ppr_iters,
        timed_out=timed_out,
        direct_callers=direct_callers,
        direct_callees=direct_callees,
    )


__all__ = [
    "GraphEvidenceBundle",
    "GraphEvidenceMode",
    "PPRResult",
    "RankedGraphNode",
    "collect_graph_evidence",
    "run_local_ppr",
]
