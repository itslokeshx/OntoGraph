"""Frozen ontology, feature schema, config loader, and provenance helpers for training."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

from ontograph.graph.ontology import (
    DIRECTIONAL_RELATION_NAMES,
    NUM_DIRECTIONAL_RELATIONS,
    NUM_FORWARD_RELATIONS,
    ONTOLOGY_SCHEMA_HASH,
    REVERSE_OFFSET,
    NodeKind,
    RelationFamily,
    is_reverse_relation,
    relation_family_from_directional,
    reverse_relation_id,
)
from ontograph.retrieval.contracts import FEATURE_SCHEMA_VERSION
from ontograph.retrieval.discovery import MAX_PROJECTION_EDGES, MAX_PROJECTION_NODES
from ontograph.retrieval.features import (
    FEATURE_DIM,
    FEATURE_SCHEMA_DIGEST,
    FEATURE_SCHEMA_V1,
    FeatureSlot,
    schema_as_dict,
)

# Strictly forbidden during Phase 3D-3F development, tuning, and calibration.
ALLOWED_SPLITS: tuple[str, ...] = ("train", "validation")
ISOLATED_TEST_SPLIT = "test"

# Expected frozen Phase 3C release contract.
EXPECTED_RELEASE_SCHEMA_DIGEST = "1347d8e6ea62edae0af02394c5b8e55cfff2b26488c85db3ce6ce3fb95552bb2"
EXPECTED_ELIGIBLE_COUNTS: dict[str, int] = {"train": 13277, "validation": 1955}
EXPECTED_SUCCEEDED_COUNTS: dict[str, int] = {"train": 13227, "validation": 1951}
EXPECTED_TEST_ELIGIBLE_COUNT = 1892

# Intentionally disabled slots in Phase 3C (tier-1/tier-2 semantic + pre-base co-change).
DISABLED_FEATURE_INDICES: tuple[int, ...] = (16, 17, 18, 19, 20, 21, 39)
ACTIVE_FEATURE_INDICES: tuple[int, ...] = tuple(
    i for i in range(FEATURE_DIM) if i not in DISABLED_FEATURE_INDICES
)
BINARY_FEATURE_INDICES: tuple[int, ...] = tuple(
    s.index for s in FEATURE_SCHEMA_V1 if s.transform == "binary"
)
CONTINUOUS_ACTIVE_INDICES: tuple[int, ...] = tuple(
    i for i in ACTIVE_FEATURE_INDICES if i not in BINARY_FEATURE_INDICES
)
FEATURE_NAMES: tuple[str, ...] = tuple(s.name for s in FEATURE_SCHEMA_V1)

# Key slot positions referenced by baseline / direct-anchor protection logic.
SLOT_BM25_NORM = 0
SLOT_BM25_RECIP_RANK = 1
SLOT_IS_DIRECT_ANCHOR = 8
SLOT_IS_LITERAL_ANCHOR = 13
SLOT_IN_PROJECTED_GRAPH = 22

# Exact directional relation pairing derived from ontology.py (never guessed).
NUM_NODE_KINDS = len(NodeKind)
NODE_KIND_NAMES: tuple[str, ...] = tuple(k.name for k in NodeKind)
RELATION_PAIR_MAP: dict[int, int] = {
    rid: (reverse_relation_id(rid) if rid < NUM_FORWARD_RELATIONS else rid - REVERSE_OFFSET)
    for rid in range(NUM_DIRECTIONAL_RELATIONS)
}
DISABLED_RELATION_IDS: tuple[int, ...] = (
    int(RelationFamily.CO_CHANGE),
    reverse_relation_id(RelationFamily.CO_CHANGE),
)

PACKED_CACHE_VERSION = "packed-csr-v1"
TRAINING_MANIFEST_VERSION = "ontograph-training-manifest-v1"


def validate_split_allowed(split: str) -> str:
    """Enforce strict isolation of the held-out test split during model development."""
    norm = split.strip().lower()
    if norm == ISOLATED_TEST_SPLIT:
        raise ValueError(
            "Access to held-out 'test' split is forbidden during Phase 3D-3F training, "
            "hyperparameter selection, preprocessing, or calibration."
        )
    if norm not in ALLOWED_SPLITS:
        raise ValueError(f"Unsupported split {split!r}; expected one of {ALLOWED_SPLITS}")
    return norm


def assert_schema_compatibility(
    *,
    schema_version: str | None,
    schema_digest: str | None,
    ontology_hash: str | None = None,
) -> None:
    """Raise ValueError if a dataset, cache, or checkpoint schema disagrees with code."""
    if schema_version != FEATURE_SCHEMA_VERSION:
        raise ValueError(
            f"Feature schema version mismatch: {schema_version!r} != {FEATURE_SCHEMA_VERSION!r}"
        )
    if schema_digest != FEATURE_SCHEMA_DIGEST:
        raise ValueError(
            f"Feature schema digest mismatch: {schema_digest!r} != {FEATURE_SCHEMA_DIGEST!r}"
        )
    if ontology_hash is not None and ontology_hash != ONTOLOGY_SCHEMA_HASH:
        raise ValueError(
            f"Ontology schema hash mismatch: {ontology_hash!r} != {ONTOLOGY_SCHEMA_HASH!r}"
        )


def sha256_bytes(data: bytes) -> str:
    """Return lowercase hex SHA-256 of bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    """Compute streaming SHA-256 of a file on disk."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def sha256_json(payload: Any) -> str:
    """Deterministic SHA-256 digest of a JSON-serializable object."""
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256_bytes(raw)


def load_config_file(path: Path) -> dict[str, Any]:
    """Load a `.json` or `.yaml`/`.yml` configuration file into a dict."""
    text = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()
    if suffix == ".json":
        obj = json.loads(text)
    elif suffix in (".yaml", ".yml"):
        try:
            import yaml
        except ImportError as exc:
            raise RuntimeError(
                f"PyYAML is required to load {path.name}. Install 'pyyaml' or use JSON config."
            ) from exc
        obj = yaml.safe_load(text)
    else:
        raise ValueError(f"Unsupported config extension {suffix!r} for {path}")
    if not isinstance(obj, dict):
        raise ValueError(f"Config root must be a mapping in {path}, got {type(obj).__name__}")
    return obj


def get_git_head_sha(repo_root: Path | None = None) -> str:
    """Return HEAD commit SHA if inside a git repo, otherwise 'unknown'."""
    cwd = str(repo_root) if repo_root is not None else None
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=cwd, stderr=subprocess.DEVNULL, text=True
        )
        return out.strip()
    except Exception:
        return "unknown"


def full_feature_schema_payload() -> dict[str, Any]:
    """Return serializable schema metadata for exported models and manifests."""
    base = schema_as_dict()
    base.update(
        {
            "schema_digest": FEATURE_SCHEMA_DIGEST,
            "ontology_schema_hash": ONTOLOGY_SCHEMA_HASH,
            "num_node_kinds": NUM_NODE_KINDS,
            "node_kind_names": list(NODE_KIND_NAMES),
            "num_directional_relations": NUM_DIRECTIONAL_RELATIONS,
            "directional_relation_names": list(DIRECTIONAL_RELATION_NAMES),
            "relation_pair_map": {str(k): v for k, v in RELATION_PAIR_MAP.items()},
            "disabled_feature_indices": list(DISABLED_FEATURE_INDICES),
            "active_feature_indices": list(ACTIVE_FEATURE_INDICES),
            "binary_feature_indices": list(BINARY_FEATURE_INDICES),
            "continuous_active_indices": list(CONTINUOUS_ACTIVE_INDICES),
            "disabled_relation_ids": list(DISABLED_RELATION_IDS),
            "max_projection_nodes": MAX_PROJECTION_NODES,
            "max_projection_edges": MAX_PROJECTION_EDGES,
        }
    )
    return base


__all__ = [
    "ACTIVE_FEATURE_INDICES",
    "ALLOWED_SPLITS",
    "BINARY_FEATURE_INDICES",
    "CONTINUOUS_ACTIVE_INDICES",
    "DIRECTIONAL_RELATION_NAMES",
    "DISABLED_FEATURE_INDICES",
    "DISABLED_RELATION_IDS",
    "EXPECTED_ELIGIBLE_COUNTS",
    "EXPECTED_RELEASE_SCHEMA_DIGEST",
    "EXPECTED_SUCCEEDED_COUNTS",
    "EXPECTED_TEST_ELIGIBLE_COUNT",
    "FEATURE_DIM",
    "FEATURE_NAMES",
    "FEATURE_SCHEMA_DIGEST",
    "FEATURE_SCHEMA_V1",
    "FEATURE_SCHEMA_VERSION",
    "FeatureSlot",
    "ISOLATED_TEST_SPLIT",
    "MAX_PROJECTION_EDGES",
    "MAX_PROJECTION_NODES",
    "NODE_KIND_NAMES",
    "NUM_DIRECTIONAL_RELATIONS",
    "NUM_FORWARD_RELATIONS",
    "NUM_NODE_KINDS",
    "NodeKind",
    "ONTOLOGY_SCHEMA_HASH",
    "PACKED_CACHE_VERSION",
    "RELATION_PAIR_MAP",
    "REVERSE_OFFSET",
    "RelationFamily",
    "SLOT_BM25_NORM",
    "SLOT_BM25_RECIP_RANK",
    "SLOT_IN_PROJECTED_GRAPH",
    "SLOT_IS_DIRECT_ANCHOR",
    "SLOT_IS_LITERAL_ANCHOR",
    "TRAINING_MANIFEST_VERSION",
    "assert_schema_compatibility",
    "full_feature_schema_payload",
    "get_git_head_sha",
    "is_reverse_relation",
    "load_config_file",
    "relation_family_from_directional",
    "reverse_relation_id",
    "sha256_bytes",
    "sha256_file",
    "sha256_json",
    "validate_split_allowed",
]
