"""Frozen 40-slot float32 Feature Schema v1, shared extractor, and safe .npz export/loader."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.retrieval.baseline import RawCandidateState
from ontograph.retrieval.contracts import FEATURE_SCHEMA_VERSION, GraphProjection
from ontograph.retrieval.lexical import is_doc_path, is_test_path, is_vendor_or_example_path


@dataclass(frozen=True)
class FeatureSlot:
    """Single immutable ordered feature slot specification for Phase 3 parity."""

    index: int
    name: str
    group: str
    transform: str
    denominator: str
    null_rule: str
    clip_min: float
    clip_max: float
    source: str
    provenance: str


FEATURE_SCHEMA_V1: tuple[FeatureSlot, ...] = (
    # Lexical (0..7)
    FeatureSlot(
        0,
        "bm25_raw_neg_norm",
        "lexical",
        "min_max_pool",
        "pool_bm25_span",
        "0.0",
        0.0,
        1.0,
        "fts5",
        "snapshot",
    ),
    FeatureSlot(
        1,
        "bm25_recip_rank",
        "lexical",
        "1/(10+rank)",
        "rank+10",
        "0.0",
        0.0,
        1.0,
        "fts5",
        "snapshot",
    ),
    FeatureSlot(
        2,
        "bm25_margin_top1",
        "lexical",
        "max_minus_self",
        "pool_bm25_span",
        "1.0",
        0.0,
        1.0,
        "fts5",
        "snapshot",
    ),
    FeatureSlot(
        3, "path_field_hit", "lexical", "binary", "1", "0.0", 0.0, 1.0, "fts5_fields", "snapshot"
    ),
    FeatureSlot(
        4, "ident_field_hit", "lexical", "binary", "1", "0.0", 0.0, 1.0, "fts5_fields", "snapshot"
    ),
    FeatureSlot(
        5, "literal_field_hit", "lexical", "binary", "1", "0.0", 0.0, 1.0, "fts5_fields", "snapshot"
    ),
    FeatureSlot(
        6, "body_field_hit", "lexical", "binary", "1", "0.0", 0.0, 1.0, "fts5_fields", "snapshot"
    ),
    FeatureSlot(
        7,
        "query_term_coverage",
        "lexical",
        "ratio",
        "len(query_terms)",
        "0.0",
        0.0,
        1.0,
        "lexical_match",
        "request",
    ),
    # Exact & Diagnostics (8..15)
    FeatureSlot(
        8, "is_direct_anchor", "exact", "binary", "1", "0.0", 0.0, 1.0, "channel_a", "request"
    ),
    FeatureSlot(
        9, "is_stack_frame", "exact", "binary", "1", "0.0", 0.0, 1.0, "diagnostics", "request"
    ),
    FeatureSlot(
        10, "is_explicit_path", "exact", "binary", "1", "0.0", 0.0, 1.0, "channel_a", "request"
    ),
    FeatureSlot(
        11, "is_exact_symbol", "exact", "binary", "1", "0.0", 0.0, 1.0, "channel_a", "snapshot"
    ),
    FeatureSlot(
        12, "is_exact_route", "exact", "binary", "1", "0.0", 0.0, 1.0, "channel_a", "snapshot"
    ),
    FeatureSlot(
        13, "is_literal_anchor", "exact", "binary", "1", "0.0", 0.0, 1.0, "channel_a", "request"
    ),
    FeatureSlot(
        14, "anchor_ambiguous", "exact", "binary", "1", "0.0", 0.0, 1.0, "channel_a", "snapshot"
    ),
    FeatureSlot(
        15,
        "log_frame_count_norm",
        "exact",
        "log1p/log1p(16)",
        "log1p(16)",
        "0.0",
        0.0,
        1.0,
        "diagnostics",
        "request",
    ),
    # Optional Semantic (16..21)
    FeatureSlot(
        16,
        "sem_t1_score",
        "semantic",
        "cosine_clip",
        "1",
        "0.0",
        -1.0,
        1.0,
        "encoder_t1",
        "optional",
    ),
    FeatureSlot(
        17,
        "sem_t1_recip_rank",
        "semantic",
        "1/(10+rank)",
        "rank+10",
        "0.0",
        0.0,
        1.0,
        "encoder_t1",
        "optional",
    ),
    FeatureSlot(
        18, "sem_t1_available", "semantic", "binary", "1", "0.0", 0.0, 1.0, "encoder_t1", "optional"
    ),
    FeatureSlot(
        19,
        "sem_t2_score",
        "semantic",
        "cosine_clip",
        "1",
        "0.0",
        -1.0,
        1.0,
        "encoder_t2",
        "optional",
    ),
    FeatureSlot(
        20,
        "sem_t2_recip_rank",
        "semantic",
        "1/(10+rank)",
        "rank+10",
        "0.0",
        0.0,
        1.0,
        "encoder_t2",
        "optional",
    ),
    FeatureSlot(
        21, "sem_t2_available", "semantic", "binary", "1", "0.0", 0.0, 1.0, "encoder_t2", "optional"
    ),
    # Graph Topology & Discovery (22..31)
    FeatureSlot(
        22, "in_projected_graph", "graph", "binary", "1", "0.0", 0.0, 1.0, "projection", "snapshot"
    ),
    FeatureSlot(
        23, "graph_discovered", "graph", "binary", "1", "0.0", 0.0, 1.0, "channel_c", "snapshot"
    ),
    FeatureSlot(
        24, "graph_hop_inv", "graph", "1/(1+hop)", "1+hop", "0.0", 0.0, 1.0, "channel_c", "snapshot"
    ),
    FeatureSlot(
        25, "graph_dampened_score", "graph", "clip01", "1", "0.0", 0.0, 1.0, "ogcsr_v1", "snapshot"
    ),
    FeatureSlot(
        26,
        "graph_out_deg_log",
        "graph",
        "log1p/log1p(256)",
        "log1p(256)",
        "0.0",
        0.0,
        1.0,
        "ogcsr_v1",
        "snapshot",
    ),
    FeatureSlot(
        27,
        "graph_in_deg_log",
        "graph",
        "log1p/log1p(256)",
        "log1p(256)",
        "0.0",
        0.0,
        1.0,
        "ogcsr_v1",
        "snapshot",
    ),
    FeatureSlot(
        28,
        "graph_total_deg_log",
        "graph",
        "log1p/log1p(512)",
        "log1p(512)",
        "0.0",
        0.0,
        1.0,
        "ogcsr_v1",
        "snapshot",
    ),
    FeatureSlot(
        29, "rel_calls_touch", "graph", "binary", "1", "0.0", 0.0, 1.0, "ogcsr_v1", "snapshot"
    ),
    FeatureSlot(
        30, "rel_http_ui_touch", "graph", "binary", "1", "0.0", 0.0, 1.0, "ogcsr_v1", "snapshot"
    ),
    FeatureSlot(
        31, "rel_import_data_touch", "graph", "binary", "1", "0.0", 0.0, 1.0, "ogcsr_v1", "snapshot"
    ),
    # File Metadata, Protection & Pre-base History (32..39)
    FeatureSlot(
        32,
        "log_file_size_norm",
        "file",
        "log1p/log1p(1e6)",
        "log1p(1e6)",
        "0.0",
        0.0,
        1.0,
        "files_tbl",
        "snapshot",
    ),
    FeatureSlot(
        33, "is_parsed_ok", "file", "binary", "1", "0.0", 0.0, 1.0, "files_tbl", "snapshot"
    ),
    FeatureSlot(
        34, "is_partial_parse", "file", "binary", "1", "0.0", 0.0, 1.0, "files_tbl", "snapshot"
    ),
    FeatureSlot(
        35, "is_test_file", "file", "binary", "1", "0.0", 0.0, 1.0, "path_policy", "snapshot"
    ),
    FeatureSlot(
        36, "is_doc_file", "file", "binary", "1", "0.0", 0.0, 1.0, "path_policy", "snapshot"
    ),
    FeatureSlot(
        37, "is_vendor_example", "file", "binary", "1", "0.0", 0.0, 1.0, "path_policy", "snapshot"
    ),
    FeatureSlot(
        38, "channel_count_norm", "meta", "ratio", "5", "0.0", 0.0, 1.0, "union_pool", "request"
    ),
    FeatureSlot(
        39,
        "cochange_prebase_score",
        "history",
        "clip01",
        "1",
        "0.0",
        0.0,
        1.0,
        "prebase_git",
        "prebase_only",
    ),
)

FEATURE_DIM = 40
assert len(FEATURE_SCHEMA_V1) == FEATURE_DIM
assert [s.index for s in FEATURE_SCHEMA_V1] == list(range(FEATURE_DIM))


def schema_as_dict() -> dict[str, Any]:
    return {
        "schema_version": FEATURE_SCHEMA_VERSION,
        "dtype": "float32",
        "feature_dim": FEATURE_DIM,
        "slots": [asdict(s) for s in FEATURE_SCHEMA_V1],
    }


def compute_feature_schema_digest() -> str:
    payload = json.dumps(schema_as_dict(), sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


FEATURE_SCHEMA_DIGEST = compute_feature_schema_digest()


def _clip(val: float, slot: FeatureSlot) -> float:
    if not math.isfinite(val):
        return float(slot.null_rule)
    return max(slot.clip_min, min(slot.clip_max, val))


def extract_feature_matrix(
    *,
    ordered_states: list[RawCandidateState],
    query_term_count: int,
    file_sizes: dict[int, int],
    file_degrees: dict[int, tuple[int, int]],
    file_touch_families: dict[int, set[int]],
    file_dampened_scores: dict[int, float],
    projected_file_ids: set[int],
    frame_hits_by_file: dict[int, int] | None = None,
    semantic_tier: str = "tier0_disabled",
    cochange_prebase: dict[int, float] | None = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Shared deterministic online/offline 40-slot float32 extractor (zero label leakage)."""
    n = len(ordered_states)
    mat = np.zeros((n, FEATURE_DIM), dtype=np.float32)
    top_bm25_norm = max((st.bm25_norm for st in ordered_states), default=0.0)
    log16 = math.log1p(16.0)
    log256 = math.log1p(256.0)
    log512 = math.log1p(512.0)
    log1m = math.log1p(1_000_000.0)
    frames_map = frame_hits_by_file or {}
    coch_map = cochange_prebase or {}
    sem_t1_on = semantic_tier in ("tier1", "test_double")
    sem_t2_on = semantic_tier == "tier2"

    for row_idx, st in enumerate(ordered_states):
        vals = [0.0] * FEATURE_DIM
        vals[0] = st.bm25_norm
        vals[1] = 1.0 / (10.0 + st.bm25_rank) if st.bm25_rank is not None else 0.0
        vals[2] = max(0.0, top_bm25_norm - st.bm25_norm) if st.bm25_raw_score is not None else 1.0
        fset = set(st.matched_fields)
        vals[3] = 1.0 if "path" in fset else 0.0
        vals[4] = 1.0 if "identifiers" in fset else 0.0
        vals[5] = 1.0 if "literals" in fset else 0.0
        vals[6] = 1.0 if "body" in fset else 0.0
        vals[7] = (len(st.matched_terms) / query_term_count) if query_term_count > 0 else 0.0

        vals[8] = 1.0 if st.is_direct_anchor else 0.0
        vals[9] = 1.0 if st.is_stack_frame else 0.0
        vals[10] = 1.0 if st.is_explicit_path else 0.0
        vals[11] = 1.0 if st.is_exact_symbol else 0.0
        vals[12] = 1.0 if st.is_exact_route else 0.0
        vals[13] = 1.0 if st.is_literal_anchor else 0.0
        vals[14] = 1.0 if st.ambiguous else 0.0
        vals[15] = math.log1p(frames_map.get(st.file_id, 0)) / log16

        if sem_t1_on and st.semantic_rank is not None:
            vals[16] = st.semantic_score or 0.0
            vals[17] = 1.0 / (10.0 + st.semantic_rank)
            vals[18] = 1.0
        if sem_t2_on and st.semantic_rank is not None:
            vals[19] = st.semantic_score or 0.0
            vals[20] = 1.0 / (10.0 + st.semantic_rank)
            vals[21] = 1.0

        vals[22] = 1.0 if st.file_id in projected_file_ids else 0.0
        vals[23] = 1.0 if "graph" in st.channels else 0.0
        vals[24] = 1.0 / (1.0 + st.graph_hop) if st.graph_hop is not None else 0.0
        vals[25] = file_dampened_scores.get(st.file_id, st.graph_score or 0.0)
        deg_out, deg_in = file_degrees.get(st.file_id, (0, 0))
        vals[26] = math.log1p(deg_out) / log256
        vals[27] = math.log1p(deg_in) / log256
        vals[28] = math.log1p(deg_out + deg_in) / log512
        touches = file_touch_families.get(st.file_id, set())
        vals[29] = 1.0 if 2 in touches else 0.0  # CALLS
        vals[30] = 1.0 if (4 in touches or 5 in touches) else 0.0  # UI_LINK / HTTP_LINK
        vals[31] = 1.0 if (1 in touches or 6 in touches) else 0.0  # IMPORTS / ACCESSES_DATA

        fsize = max(0, file_sizes.get(st.file_id, 0))
        vals[32] = math.log1p(fsize) / log1m
        vals[33] = 1.0 if st.parse_status == "PARSED" else 0.0
        vals[34] = 1.0 if st.parse_status == "PARTIAL" else 0.0
        vals[35] = 1.0 if is_test_path(st.path) else 0.0
        vals[36] = 1.0 if is_doc_path(st.path) else 0.0
        vals[37] = 1.0 if is_vendor_or_example_path(st.path) else 0.0
        vals[38] = len(st.channels) / 5.0
        # Slot 39: strictly 0.0 unless verified pre-base co-change is explicitly supplied.
        vals[39] = coch_map.get(st.file_id, 0.0)

        for col_idx, slot in enumerate(FEATURE_SCHEMA_V1):
            mat[row_idx, col_idx] = _clip(vals[col_idx], slot)

    manifest: dict[str, Any] = {
        "schema_version": FEATURE_SCHEMA_VERSION,
        "schema_digest": FEATURE_SCHEMA_DIGEST,
        "dtype": "float32",
        "num_rows": n,
        "num_cols": FEATURE_DIM,
        "file_ids": [st.file_id for st in ordered_states],
        "paths": [st.path for st in ordered_states],
        "cochange_verified_prebase": bool(cochange_prebase),
    }
    return mat, manifest


def save_feature_bundle(
    out_dir: Path,
    *,
    stem: str,
    features: np.ndarray,
    manifest: dict[str, Any],
    projection: GraphProjection | None = None,
) -> tuple[Path, Path]:
    """Save safe float32 `.npz` (no pickle) + JSON manifest with sorted edge index."""
    if features.ndim != 2 or features.shape[1] != FEATURE_DIM:
        raise ValueError(f"Expected shape (N, {FEATURE_DIM}), got {features.shape}")
    if features.dtype != np.float32:
        features = features.astype(np.float32)
    if not np.all(np.isfinite(features)):
        raise ValueError("Non-finite values detected in feature matrix")

    out_dir.mkdir(parents=True, exist_ok=True)
    npz_path = out_dir / f"{stem}.npz"
    json_path = out_dir / f"{stem}.manifest.json"

    arrays: dict[str, np.ndarray] = {
        "features": features,
        "file_ids": np.asarray(manifest["file_ids"], dtype=np.int64),
    }
    if projection is not None:
        arrays["node_db_ids"] = np.asarray(projection.node_db_ids, dtype=np.int64)
        arrays["node_kinds"] = np.asarray(projection.node_kinds, dtype=np.int8)
        arrays["file_mask"] = np.asarray(projection.file_mask, dtype=np.int8)
        arrays["selected_file_ids"] = np.asarray(projection.selected_file_ids, dtype=np.int64)
        node_fids = (
            projection.node_file_ids
            if projection.node_file_ids
            else tuple(-1 for _ in projection.node_db_ids)
        )
        arrays["node_file_ids"] = np.asarray(node_fids, dtype=np.int64)
        arrays["edge_src"] = np.asarray(projection.edge_src, dtype=np.int32)
        arrays["edge_dst"] = np.asarray(projection.edge_dst, dtype=np.int32)
        arrays["edge_rel"] = np.asarray(projection.edge_rel, dtype=np.int8)
        arrays["edge_conf"] = np.asarray(projection.edge_conf, dtype=np.float32)

    np.savez(npz_path, **arrays)  # type: ignore[arg-type]
    full_manifest: dict[str, Any] = {
        **manifest,
        "npz_file": npz_path.name,
        "has_projection": projection is not None,
    }
    if projection is not None:
        full_manifest.update(
            {
                "selected_file_ids": list(projection.selected_file_ids),
                "node_keys": list(projection.node_keys),
                "truncated_nodes": projection.truncated_nodes,
                "truncated_protected_nodes": projection.truncated_protected_nodes,
                "truncated_edges": projection.truncated_edges,
                "isolated_count": projection.isolated_count,
                "context_reserved": projection.context_reserved,
                "include_reverse_edges": projection.include_reverse_edges,
            }
        )
    json_path.write_text(json.dumps(full_manifest, indent=2), encoding="utf-8")
    return npz_path, json_path


def load_feature_bundle(
    npz_path: Path, json_path: Path
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """Safely reload `.npz` (no pickle) and verify Feature Schema v1 digest & finiteness."""
    manifest = json.loads(json_path.read_text(encoding="utf-8"))
    if manifest.get("schema_digest") != FEATURE_SCHEMA_DIGEST:
        raise ValueError("Feature schema digest mismatch")
    if manifest.get("schema_version") != FEATURE_SCHEMA_VERSION:
        raise ValueError("Feature schema version mismatch")
    data: dict[str, np.ndarray] = {}
    with np.load(npz_path, allow_pickle=False) as loaded:
        for k in loaded.files:
            data[k] = loaded[k].copy()
    feats = data["features"]
    if feats.dtype != np.float32 or feats.ndim != 2 or feats.shape[1] != FEATURE_DIM:
        raise ValueError(f"Invalid feature array spec: {feats.shape} {feats.dtype}")
    if not np.all(np.isfinite(feats)):
        raise ValueError("Non-finite values in reloaded feature array")
    if "edge_dst" in data and len(data["edge_dst"]) > 1:
        keys = list(
            zip(
                data["edge_dst"].tolist(),
                data["edge_rel"].tolist(),
                data["edge_src"].tolist(),
                strict=True,
            )
        )
        if keys != sorted(keys):
            raise ValueError("Projection edges are not deterministically sorted by (dst, rel, src)")
    return data, manifest
