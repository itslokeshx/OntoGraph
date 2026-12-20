"""Bounded deterministic graph neighbor and 1–2 hop traversal over OGCSR v1."""

from __future__ import annotations

import math
from dataclasses import dataclass

from ontograph.graph.ontology import (
    DIRECTIONAL_RELATION_NAMES,
    REVERSE_OFFSET,
    RelationFamily,
    relation_family_from_directional,
)
from ontograph.graph.reader import GraphReader


@dataclass(frozen=True)
class NeighborHit:
    """Single-hop neighbor edge record from CSR/CSC traversal."""

    src_db_id: int
    dst_db_id: int
    directional_id: int
    relation_name: str
    family: RelationFamily
    direction: str  # "out" | "in"
    confidence: float
    dampened_weight: float


@dataclass(frozen=True)
class TraversalStep:
    """Multi-hop traversal result with provenance and deterministic ranking."""

    db_node_id: int
    hop: int
    score: float
    via_src_db_id: int
    directional_id: int
    relation_name: str
    confidence: float


def neighbors_for_node(
    reader: GraphReader,
    db_node_id: int,
    *,
    direction: str = "both",  # "out" | "in" | "both"
    relations: set[RelationFamily] | None = None,
    min_confidence: float = 0.0,
    limit: int = 128,
) -> list[NeighborHit]:
    """Return sorted neighbors of a node using memory-mapped CSR/CSC arrays."""
    if direction not in ("out", "in", "both"):
        raise ValueError(f"Unsupported direction: {direction!r}")
    dense = reader.dense_index(db_node_id)
    if dense is None:
        return []

    hits: list[NeighborHit] = []
    deg_u = reader.out_degree(dense) + reader.in_degree(dense)

    def _collect_out() -> None:
        start = int(reader.indptr[dense])
        end = int(reader.indptr[dense + 1])
        for pos in range(start, end):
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
        start = int(reader.rev_indptr[dense])
        end = int(reader.rev_indptr[dense + 1])
        for pos in range(start, end):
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

    # For unordered symmetric CO_CHANGE, mirror across single-direction queries without duplicates
    if direction == "out" and (relations is None or RelationFamily.CO_CHANGE in relations):
        start = int(reader.rev_indptr[dense])
        end = int(reader.rev_indptr[dense + 1])
        for pos in range(start, end):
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
        start = int(reader.indptr[dense])
        end = int(reader.indptr[dense + 1])
        for pos in range(start, end):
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
    """Bounded, cycle-safe, hub-dampened 1..N hop BFS traversal with deterministic ordering."""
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
