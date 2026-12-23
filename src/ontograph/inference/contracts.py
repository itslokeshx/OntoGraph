"""Strictly label-free typed contracts and pure alignment helpers for Phase 4A inference."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import numpy as np

from ontograph.errors import OntoGraphError
from ontograph.training.schema import (
    DISABLED_FEATURE_INDICES,
    FEATURE_DIM,
    MAX_PROJECTION_EDGES,
    MAX_PROJECTION_NODES,
    NUM_DIRECTIONAL_RELATIONS,
    NUM_NODE_KINDS,
    SLOT_IS_DIRECT_ANCHOR,
)


class ArtifactVerificationError(OntoGraphError):
    """Raised when a model bundle fails path, hash, schema, or weight integrity checks."""


class ModelHealth(StrEnum):
    """Explicit readiness/health status reported by rankers and the inference engine."""

    READY = "ready"
    UNAVAILABLE = "unavailable"
    DEGRADED = "degraded"
    DISABLED = "disabled"


@dataclass(frozen=True)
class CandidateGraphInputs:
    """Strictly label-free live candidate features and projected graph for one query."""

    query_id: str
    features: np.ndarray  # (N, 40) float32 (raw unnormalized features-v1)
    file_ids: tuple[int, ...]
    paths: tuple[str, ...]
    cand_to_node: np.ndarray  # (N,) int32 (-1 if outside 512-node cap)
    node_kinds: np.ndarray  # (M,) int8 (0..5)
    node_file_mask: np.ndarray  # (M,) int8 {0, 1}
    node_to_cand: np.ndarray  # (M,) int32 (-1 if context/non-cand)
    edge_src: np.ndarray  # (E,) int32
    edge_dst: np.ndarray  # (E,) int32
    edge_rel: np.ndarray  # (E,) int8 (0..17)
    edge_conf: np.ndarray  # (E,) float32 in [0, 1]

    def validate(self) -> None:
        """Enforce every schema, shape, finiteness, disabled-slot, and index invariant."""
        feats = self.features
        if feats.ndim != 2 or feats.shape[1] != FEATURE_DIM:
            raise ValueError(f"Expected features shape (N, {FEATURE_DIM}), got {feats.shape}")
        n_cands = int(feats.shape[0])
        if len(self.file_ids) != n_cands or len(self.paths) != n_cands:
            raise ValueError("file_ids and paths lengths must match candidate feature row count")
        if self.cand_to_node.ndim != 1 or int(self.cand_to_node.shape[0]) != n_cands:
            raise ValueError("cand_to_node shape must match candidate count")
        if not np.all(np.isfinite(feats)):
            raise ValueError("Non-finite values detected in live feature matrix")
        if n_cands > 0:
            disabled = feats[:, list(DISABLED_FEATURE_INDICES)]
            if float(np.max(np.abs(disabled))) != 0.0:
                raise ValueError(
                    f"Disabled v1 feature slots {list(DISABLED_FEATURE_INDICES)} must remain 0.0"
                )

        if self.node_kinds.ndim != 1:
            raise ValueError("node_kinds must be 1D")
        n_nodes = int(self.node_kinds.shape[0])
        if n_nodes > MAX_PROJECTION_NODES:
            raise ValueError(
                f"Projected node count {n_nodes} exceeds "
                f"MAX_PROJECTION_NODES={MAX_PROJECTION_NODES}"
            )
        if self.node_file_mask.shape != (n_nodes,) or self.node_to_cand.shape != (n_nodes,):
            raise ValueError("node_file_mask and node_to_cand must match node count")
        if n_nodes > 0 and (
            int(self.node_kinds.min()) < 0 or int(self.node_kinds.max()) >= NUM_NODE_KINDS
        ):
            raise ValueError(f"node_kinds out of range [0, {NUM_NODE_KINDS - 1}]")
        if n_nodes > 0 and (
            int(self.node_to_cand.min()) < -1 or int(self.node_to_cand.max()) >= n_cands
        ):
            raise ValueError("node_to_cand contains out-of-bounds candidate index")
        if n_cands > 0 and (
            int(self.cand_to_node.min()) < -1 or int(self.cand_to_node.max()) >= n_nodes
        ):
            raise ValueError("cand_to_node contains out-of-bounds node index")

        if self.edge_src.ndim != 1:
            raise ValueError("edge arrays must be 1D")
        n_edges = int(self.edge_src.shape[0])
        if n_edges > MAX_PROJECTION_EDGES:
            raise ValueError(
                f"Projected edge count {n_edges} exceeds "
                f"MAX_PROJECTION_EDGES={MAX_PROJECTION_EDGES}"
            )
        if (
            self.edge_dst.shape != (n_edges,)
            or self.edge_rel.shape != (n_edges,)
            or self.edge_conf.shape != (n_edges,)
        ):
            raise ValueError("Edge array shapes must match edge_src")
        if n_edges > 0:
            if n_nodes == 0:
                raise ValueError("Edges present with zero projected nodes")
            if int(self.edge_src.min()) < 0 or int(self.edge_src.max()) >= n_nodes:
                raise ValueError("edge_src out of bounds")
            if int(self.edge_dst.min()) < 0 or int(self.edge_dst.max()) >= n_nodes:
                raise ValueError("edge_dst out of bounds")
            if (
                int(self.edge_rel.min()) < 0
                or int(self.edge_rel.max()) >= NUM_DIRECTIONAL_RELATIONS
            ):
                raise ValueError(f"edge_rel out of range [0, {NUM_DIRECTIONAL_RELATIONS - 1}]")
            if not np.all(np.isfinite(self.edge_conf)):
                raise ValueError("Non-finite edge_conf detected")
            if float(self.edge_conf.min()) < 0.0 or float(self.edge_conf.max()) > 1.0:
                raise ValueError("edge_conf must lie in [0.0, 1.0]")

    @property
    def num_candidates(self) -> int:
        return int(self.features.shape[0])

    @property
    def num_nodes(self) -> int:
        return int(self.node_kinds.shape[0])

    @property
    def num_edges(self) -> int:
        return int(self.edge_src.shape[0])

    @property
    def is_direct_anchor(self) -> np.ndarray:
        return np.asarray(self.features[:, SLOT_IS_DIRECT_ANCHOR], dtype=np.float32)


def build_alignment_arrays(
    file_ids: Sequence[int],
    node_file_ids: Sequence[int],
    file_mask: Sequence[int],
) -> tuple[np.ndarray, np.ndarray]:
    """Build exact bidirectional mappings between candidate rows (0..N-1) and graph nodes (0..M-1).

    Matches `scripts/prepare_phase03_graphs.py:build_alignment_arrays` exactly.
    """
    n_cands = len(file_ids)
    n_nodes = len(node_file_ids)
    fid_to_cand = {int(fid): idx for idx, fid in enumerate(file_ids)}
    cand_to_proj = np.full(n_cands, -1, dtype=np.int32)
    node_to_cand = np.full(n_nodes, -1, dtype=np.int32)

    for node_idx, (nfid, fm) in enumerate(zip(node_file_ids, file_mask, strict=True)):
        if int(fm) == 1 and int(nfid) in fid_to_cand:
            cand_idx = fid_to_cand[int(nfid)]
            cand_to_proj[cand_idx] = node_idx
            node_to_cand[node_idx] = cand_idx
    return cand_to_proj, node_to_cand


def build_inputs_from_retrieval(
    *,
    query_id: str,
    feature_bundle: Mapping[str, Any],
) -> CandidateGraphInputs:
    """Construct strictly label-free `CandidateGraphInputs` from a Phase 2 feature bundle."""
    feats = np.asarray(feature_bundle["features"], dtype=np.float32)
    fman = feature_bundle["manifest"]
    proj = feature_bundle.get("projection")
    file_ids = tuple(int(fid) for fid in fman["file_ids"])
    paths = tuple(str(p) for p in fman["paths"])

    if proj is None:
        c2n = np.full(len(file_ids), -1, dtype=np.int32)
        nk = np.zeros(0, dtype=np.int8)
        nfm = np.zeros(0, dtype=np.int8)
        n2c = np.zeros(0, dtype=np.int32)
        es = np.zeros(0, dtype=np.int32)
        ed = np.zeros(0, dtype=np.int32)
        er = np.zeros(0, dtype=np.int8)
        ec = np.zeros(0, dtype=np.float32)
    else:
        c2n, n2c = build_alignment_arrays(file_ids, proj.node_file_ids, proj.file_mask)
        nk = np.asarray(proj.node_kinds, dtype=np.int8)
        nfm = np.asarray(proj.file_mask, dtype=np.int8)
        es = np.asarray(proj.edge_src, dtype=np.int32)
        ed = np.asarray(proj.edge_dst, dtype=np.int32)
        er = np.asarray(proj.edge_rel, dtype=np.int8)
        ec = np.asarray(proj.edge_conf, dtype=np.float32)

    inputs = CandidateGraphInputs(
        query_id=query_id,
        features=feats,
        file_ids=file_ids,
        paths=paths,
        cand_to_node=c2n,
        node_kinds=nk,
        node_file_mask=nfm,
        node_to_cand=n2c,
        edge_src=es,
        edge_dst=ed,
        edge_rel=er,
        edge_conf=ec,
    )
    inputs.validate()
    return inputs


def deterministic_rank_order(scores: np.ndarray) -> np.ndarray:
    """Return deterministic descending rank indices via stable mergesort (-score, orig_idx)."""
    if scores.ndim != 1:
        raise ValueError(f"Expected 1D score array, got shape {scores.shape}")
    if scores.size == 0:
        return np.zeros(0, dtype=np.int64)
    if not np.all(np.isfinite(scores)):
        raise ValueError("Non-finite prediction scores encountered")
    return np.argsort(-scores.astype(np.float64), kind="mergesort")


@dataclass(frozen=True)
class RankedCandidate:
    """Internal ranked candidate identity and score (not the final MCP response schema)."""

    rank: int
    file_id: int
    path: str
    score: float
    base_score: float
    c1_rank: int
    is_direct_anchor: bool
    anchor_retained_in_pool: bool
    in_projected_graph: bool
    channels: tuple[str, ...]
    protection: str
    parse_status: str
    sha256: str


@dataclass(frozen=True)
class RankingMetadata:
    """Explicit routing, provenance, health, and fallback metadata for every ranking call."""

    requested_mode: str
    actual_ranker: str  # "lgb_tuned" | "compact_gnn" | "light_c1"
    model_id: str
    model_version: str
    health_status: ModelHealth
    degraded: bool
    fallback_reason: str | None
    protect_direct_anchors: bool  # final score/rank protection policy of actual ranker
    anchor_retention_enforced: bool  # Phase 2 Lane A candidate-pool anchor retention
    schema_digest: str
    ontology_schema_hash: str
    dataset_digest: str | None
    ranking_ms: float
    weights_load_ms: float
    artifact_size_bytes: int
    selection_reason: str | None = None


@dataclass(frozen=True)
class RankerHealthReport:
    """Non-mutating readiness report for one ranker adapter."""

    mode: str
    model_id: str
    health_status: ModelHealth
    bundle_dir: str | None
    loaded: bool
    reason: str | None = None
    artifact_size_bytes: int = 0
    runtime_available: bool = True
    bundle_available: bool = False
    bundle_verified: bool = False
    active: bool = False


@dataclass(frozen=True)
class LocateResult:
    """Internal result of live retrieval + production ranking (pre-Phase 4B context packing)."""

    snapshot_id: str
    generation: int
    workspace_id: str
    retrieval_status: str
    evidence_strength: str
    regime: str
    degraded_reasons: tuple[str, ...]
    candidates: tuple[RankedCandidate, ...]
    ranking: RankingMetadata
    retrieval_ms: float
    total_ms: float
    projected_nodes: int
    projected_edges: int
    total_pool_size: int
    query_compacted: bool
    input_summary: dict[str, Any] | None = None


__all__ = [
    "ArtifactVerificationError",
    "CandidateGraphInputs",
    "LocateResult",
    "ModelHealth",
    "RankedCandidate",
    "RankerHealthReport",
    "RankingMetadata",
    "build_alignment_arrays",
    "build_inputs_from_retrieval",
    "deterministic_rank_order",
]
