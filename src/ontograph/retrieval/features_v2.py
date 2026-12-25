"""Versioned features-v2 schema (48 slots) extending frozen 40-slot features-v1 additively.

Frozen Phase 1-3 `features.py` (40 slots) is imported read-only and NEVER mutated.
`features-v2` appends 8 lifted multi-hop structural features (slots 40..47) computed from
`ontograph.graph.lifted` while activating semantic slots (16..21) and git co-change (39).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ontograph.graph.lifted import (
    LiftedFileGraph,
    compute_lifted_node_features,
)
from ontograph.retrieval.features import FEATURE_SCHEMA_V1

FEATURE_V1_NAMES: tuple[str, ...] = tuple(slot.name for slot in FEATURE_SCHEMA_V1)

FEATURE_V2_VERSION = "features-v2"

LIFTED_EXTRA_FEATURE_NAMES: tuple[str, ...] = (
    "lifted_call_in_score",
    "lifted_call_out_score",
    "lifted_http_bridge_score",
    "lifted_data_bridge_score",
    "lifted_inherit_score",
    "lifted_2hop_ppr_score",
    "lifted_degree_norm",
    "lifted_symbol_density",
)

FEATURE_V2_NAMES: tuple[str, ...] = FEATURE_V1_NAMES + LIFTED_EXTRA_FEATURE_NAMES
FEATURE_V2_DIM = len(FEATURE_V2_NAMES)
assert FEATURE_V2_DIM == 48

FEATURE_V2_SCHEMA_DIGEST = hashlib.sha256(
    json.dumps(
        {"version": FEATURE_V2_VERSION, "names": list(FEATURE_V2_NAMES)},
        separators=(",", ":"),
    ).encode("utf-8")
).hexdigest()


@dataclass(frozen=True)
class FeatureV2Bundle:
    """Additive v2 candidate feature matrix paired with its lifted FILE <-> FILE graph."""

    schema_version: str
    schema_digest: str
    file_ids: tuple[int, ...]
    features_v2: np.ndarray  # float32 [N, 48]
    lifted_graph: LiftedFileGraph


def extract_feature_matrix_v2(
    v1_features: np.ndarray,
    lifted_graph: LiftedFileGraph,
    file_ids: Sequence[int],
    seed_scores: dict[int, float],
) -> FeatureV2Bundle:
    """Extend a frozen 40-slot feature matrix into 48-slot features-v2."""
    v1 = np.asarray(v1_features, dtype=np.float32)
    n = len(file_ids)
    if v1.ndim != 2 or v1.shape[0] != n or v1.shape[1] != 40:
        raise ValueError(f"Expected v1_features shape ({n}, 40), got {v1.shape}")
    extra = compute_lifted_node_features(lifted_graph, file_ids, seed_scores)
    combined = np.concatenate([v1, extra], axis=1).astype(np.float32, copy=False)
    return FeatureV2Bundle(
        schema_version=FEATURE_V2_VERSION,
        schema_digest=FEATURE_V2_SCHEMA_DIGEST,
        file_ids=tuple(int(f) for f in file_ids),
        features_v2=combined,
        lifted_graph=lifted_graph,
    )


__all__ = [
    "FEATURE_V2_DIM",
    "FEATURE_V2_NAMES",
    "FEATURE_V2_SCHEMA_DIGEST",
    "FEATURE_V2_VERSION",
    "LIFTED_EXTRA_FEATURE_NAMES",
    "FeatureV2Bundle",
    "extract_feature_matrix_v2",
]
