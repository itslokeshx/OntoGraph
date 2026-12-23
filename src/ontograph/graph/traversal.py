from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ontograph.graph.ontology import (
    DIRECTIONAL_RELATION_NAMES,
    REVERSE_OFFSET,
    RelationFamily,
    relation_family_from_directional,
)
from ontograph.graph.reader import GraphReader


@dataclass(frozen=True)
class NeighborHit:
    src_db_id: int
    dst_db_id: int
    directional_id: int
    relation_name: str
    family: RelationFamily
    direction: str
    confidence: float
    dampened_weight: float


@dataclass(frozen=True)
class TraversalStep:
    db_node_id: int
    hop: int
    score: float
    via_src_db_id: int
    directional_id: int
    relation_name: str
    confidence: float


def _collect_vectorized_slice(
    reader: GraphReader,
    db_node_id: int,
    deg_u: int,
    start: int,
    end: int,
    *,
    is_rev: bool,
    dir_label: str,
    allowed_dir_ids: np.ndarray | None,
    min_confidence: float,
    limit: int,
) -> list[NeighborHit]:
    if end <= start or limit <= 0:
        return []
    et_slice = reader.rev_edge_type[start:end] if is_rev else reader.edge_type[start:end]
    cf_slice = reader.rev_conf[start:end] if is_rev else reader.conf[start:end]
    idx_slice = reader.rev_indices[start:end] if is_rev else reader.indices[start:end]

    mask = np.ones(end - start, dtype=np.bool_)
    if allowed_dir_ids is not None:
        if len(allowed_dir_ids) == 1:
            mask &= et_slice == allowed_dir_ids[0]
        else:
            mask &= np.isin(et_slice, allowed_dir_ids)
    if min_confidence > 0.0:
        mask &= cf_slice.astype(np.float64) >= min_confidence
    if not np.any(mask):
        return []

    sel_et = et_slice[mask]
    sel_cf = cf_slice[mask].astype(np.float64)
    sel_idx = idx_slice[mask]
    deg_v = (
        (reader.indptr[sel_idx + 1] - reader.indptr[sel_idx]).astype(np.float64)
        + (reader.rev_indptr[sel_idx + 1] - reader.rev_indptr[sel_idx]).astype(np.float64)
    )
    sel_damp = sel_cf / np.sqrt((1.0 + float(deg_u)) * (1.0 + deg_v))
    sel_dst = reader.node_ids[sel_idx]

    n_sel = len(sel_cf)
    if n_sel > limit:
        order = np.lexsort((sel_dst, sel_et, -sel_damp, -sel_cf))[:limit]
    else:
        order = np.lexsort((sel_dst, sel_et, -sel_damp, -sel_cf))

    out: list[NeighborHit] = []
    for pos in order.tolist():
        did = int(sel_et[pos])
        fam = relation_family_from_directional(did) if is_rev else RelationFamily(did)
        out.append(
            NeighborHit(
                src_db_id=db_node_id,
                dst_db_id=int(sel_dst[pos]),
                directional_id=did,
                relation_name=DIRECTIONAL_RELATION_NAMES[did],
                family=fam,
                direction=dir_label,
                confidence=float(sel_cf[pos]),
                dampened_weight=float(sel_damp[pos]),
            )
        )
    return out


def neighbors_for_node(
    reader: GraphReader,
    db_node_id: int,
    *,
    direction: str = "both",
    relations: set[RelationFamily] | None = None,
    min_confidence: float = 0.0,
    limit: int = 128,
) -> list[NeighborHit]:
    if direction not in ("out", "in", "both"):
        raise ValueError(f"Unsupported direction: {direction!r}")
    if limit <= 0:
        return []
    dense = reader.dense_index(db_node_id)
    if dense is None:
        return []

    out_start = int(reader.indptr[dense])
    out_end = int(reader.indptr[dense + 1])
    in_start = int(reader.rev_indptr[dense])
    in_end = int(reader.rev_indptr[dense + 1])
    out_deg = out_end - out_start
    in_deg = in_end - in_start
    deg_u = out_deg + in_deg

    total_scan = 0
    if direction in ("out", "both"):
        total_scan += out_deg
    if direction in ("in", "both"):
        total_scan += in_deg
    if direction == "out" and (relations is None or RelationFamily.CO_CHANGE in relations):
        total_scan += in_deg
    elif direction == "in" and (relations is None or RelationFamily.CO_CHANGE in relations):
        total_scan += out_deg

    if total_scan > max(64, limit * 2):
        hits: list[NeighborHit] = []
        if direction in ("out", "both") and out_deg > 0:
            out_ids = (
                np.fromiter((int(r) for r in relations), dtype=np.uint8)
                if relations is not None
                else None
            )
            hits.extend(
                _collect_vectorized_slice(
                    reader,
                    db_node_id,
                    deg_u,
                    out_start,
                    out_end,
                    is_rev=False,
                    dir_label="out",
                    allowed_dir_ids=out_ids,
                    min_confidence=min_confidence,
                    limit=limit,
                )
            )
        if direction in ("in", "both") and in_deg > 0:
            in_ids = (
                np.fromiter((int(r) + REVERSE_OFFSET for r in relations), dtype=np.uint8)
                if relations is not None
                else None
            )
            hits.extend(
                _collect_vectorized_slice(
                    reader,
                    db_node_id,
                    deg_u,
                    in_start,
                    in_end,
                    is_rev=True,
                    dir_label="in",
                    allowed_dir_ids=in_ids,
                    min_confidence=min_confidence,
                    limit=limit,
                )
            )
        if direction == "out" and in_deg > 0 and (
            relations is None or RelationFamily.CO_CHANGE in relations
        ):
            hits.extend(
                _collect_vectorized_slice(
                    reader,
                    db_node_id,
                    deg_u,
                    in_start,
                    in_end,
                    is_rev=True,
                    dir_label="sym",
                    allowed_dir_ids=np.array(
                        [int(RelationFamily.CO_CHANGE) + REVERSE_OFFSET], dtype=np.uint8
                    ),
                    min_confidence=min_confidence,
                    limit=limit,
                )
            )
        elif direction == "in" and out_deg > 0 and (
            relations is None or RelationFamily.CO_CHANGE in relations
        ):
            hits.extend(
                _collect_vectorized_slice(
                    reader,
                    db_node_id,
                    deg_u,
                    out_start,
                    out_end,
                    is_rev=False,
                    dir_label="sym",
                    allowed_dir_ids=np.array([int(RelationFamily.CO_CHANGE)], dtype=np.uint8),
                    min_confidence=min_confidence,
                    limit=limit,
                )
            )
        hits.sort(
            key=lambda h: (-h.confidence, -h.dampened_weight, h.directional_id, h.dst_db_id)
        )
        return hits[:limit]

    hits = []

    def _collect_out() -> None:
        for pos in range(out_start, out_end):
            rel_id = int(reader.edge_type[pos])
            fam = RelationFamily(rel_id)
            if relations is not None and fam not in relations:
                continue
            c = float(reader.conf[pos])
            if c < min_confidence:
                continue
            dst_dense = int(reader.indices[pos])
            deg_v = reader.out_degree(dst_dense) + reader.in_degree(dst_dense)
            damp = c / math.sqrt((1 + deg_u) * (1 + deg_v))
            hits.append(
                NeighborHit(
                    src_db_id=db_node_id,
                    dst_db_id=reader.db_node_id(dst_dense),
                    directional_id=rel_id,
                    relation_name=DIRECTIONAL_RELATION_NAMES[rel_id],
                    family=fam,
                    direction="out",
                    confidence=c,
                    dampened_weight=damp,
                )
            )

    def _collect_in() -> None:
        for pos in range(in_start, in_end):
            rev_id = int(reader.rev_edge_type[pos])
            fam = relation_family_from_directional(rev_id)
            if relations is not None and fam not in relations:
                continue
            c = float(reader.rev_conf[pos])
            if c < min_confidence:
                continue
            src_dense = int(reader.rev_indices[pos])
            deg_v = reader.out_degree(src_dense) + reader.in_degree(src_dense)
            damp = c / math.sqrt((1 + deg_u) * (1 + deg_v))
            hits.append(
                NeighborHit(
                    src_db_id=db_node_id,
                    dst_db_id=reader.db_node_id(src_dense),
                    directional_id=rev_id,
                    relation_name=DIRECTIONAL_RELATION_NAMES[rev_id],
                    family=fam,
                    direction="in",
                    confidence=c,
                    dampened_weight=damp,
                )
            )

    if direction in ("out", "both"):
        _collect_out()
    if direction in ("in", "both"):
        _collect_in()

    if direction == "out" and (relations is None or RelationFamily.CO_CHANGE in relations):
        for pos in range(in_start, in_end):
            rev_id = int(reader.rev_edge_type[pos])
            if rev_id == int(RelationFamily.CO_CHANGE) + REVERSE_OFFSET:
                c = float(reader.rev_conf[pos])
                if c >= min_confidence:
                    src_dense = int(reader.rev_indices[pos])
                    deg_v = reader.out_degree(src_dense) + reader.in_degree(src_dense)
                    damp = c / math.sqrt((1 + deg_u) * (1 + deg_v))
                    hits.append(
                        NeighborHit(
                            src_db_id=db_node_id,
                            dst_db_id=reader.db_node_id(src_dense),
                            directional_id=rev_id,
                            relation_name=DIRECTIONAL_RELATION_NAMES[rev_id],
                            family=RelationFamily.CO_CHANGE,
                            direction="sym",
                            confidence=c,
                            dampened_weight=damp,
                        )
                    )
    elif direction == "in" and (relations is None or RelationFamily.CO_CHANGE in relations):
        for pos in range(out_start, out_end):
            rel_id = int(reader.edge_type[pos])
            if rel_id == int(RelationFamily.CO_CHANGE):
                c = float(reader.conf[pos])
                if c >= min_confidence:
                    dst_dense = int(reader.indices[pos])
                    deg_v = reader.out_degree(dst_dense) + reader.in_degree(dst_dense)
                    damp = c / math.sqrt((1 + deg_u) * (1 + deg_v))
                    hits.append(
                        NeighborHit(
                            src_db_id=db_node_id,
                            dst_db_id=reader.db_node_id(dst_dense),
                            directional_id=rel_id,
                            relation_name=DIRECTIONAL_RELATION_NAMES[rel_id],
                            family=RelationFamily.CO_CHANGE,
                            direction="sym",
                            confidence=c,
                            dampened_weight=damp,
                        )
                    )

    hits.sort(key=lambda h: (-h.confidence, -h.dampened_weight, h.directional_id, h.dst_db_id))
    return hits[:limit]


def bounded_traverse(
    reader: GraphReader,
    seed_db_ids: list[int],
    *,
    depth: int = 2,
    direction: str = "both",
    relations: set[RelationFamily] | None = None,
    min_confidence: float = 0.0,
    max_nodes: int = 256,
    max_edges: int = 2048,
    per_node_fanout: int = 32,
) -> list[TraversalStep]:
    if depth < 1:
        return []

    visited: set[int] = {nid for nid in seed_db_ids if reader.dense_index(nid) is not None}
    frontier: list[tuple[int, float]] = [(nid, 1.0) for nid in sorted(visited)]
    results: dict[int, TraversalStep] = {}
    edges_used = 0

    for hop in range(1, depth + 1):
        next_frontier: list[tuple[int, float]] = []
        for cur_id, cur_score in frontier:
            if len(results) >= max_nodes or edges_used >= max_edges:
                break
            nbrs = neighbors_for_node(
                reader,
                cur_id,
                direction=direction,
                relations=relations,
                min_confidence=min_confidence,
                limit=per_node_fanout,
            )
            for hit in nbrs:
                if edges_used >= max_edges:
                    break
                edges_used += 1
                cand_score = cur_score * hit.dampened_weight
                dst = hit.dst_db_id
                if dst not in visited:
                    if len(visited) >= max_nodes:
                        continue
                    visited.add(dst)
                    results[dst] = TraversalStep(
                        db_node_id=dst,
                        hop=hop,
                        score=cand_score,
                        via_src_db_id=cur_id,
                        directional_id=hit.directional_id,
                        relation_name=hit.relation_name,
                        confidence=hit.confidence,
                    )
                    next_frontier.append((dst, cand_score))
                elif dst in results and cand_score > results[dst].score and hop <= results[dst].hop:
                    results[dst] = TraversalStep(
                        db_node_id=dst,
                        hop=hop,
                        score=cand_score,
                        via_src_db_id=cur_id,
                        directional_id=hit.directional_id,
                        relation_name=hit.relation_name,
                        confidence=hit.confidence,
                    )
        frontier = sorted(next_frontier, key=lambda x: (-x[1], x[0]))
        if not frontier or len(results) >= max_nodes or edges_used >= max_edges:
            break

    steps = list(results.values())
    steps.sort(key=lambda s: (s.hop, -s.score, s.db_node_id))
    return steps
