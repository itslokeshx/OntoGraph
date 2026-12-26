"""Deterministic zero-mock self-test for the shipped Pure-NumPy Compact Rel-GATv2 GNN."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.inference.config import (
    EXPECTED_COMPACT_GNN_ARCH,
    EXPECTED_COMPACT_GNN_PARAM_COUNT,
    InferenceConfig,
    resolve_compact_gnn_bundle_source,
)
from ontograph.inference.contracts import CandidateGraphInputs
from ontograph.inference.gnn_ranker import CompactGNNRanker, resolve_gnn_backend
from ontograph.training.features import compute_c1_baseline_score


def _build_selftest_inputs() -> CandidateGraphInputs:
    feats = np.zeros((3, 40), dtype=np.float32)
    # Candidate 0: moderate lexical hit, weak graph connectivity
    feats[0, 0] = 0.82
    feats[0, 1] = 1.0 / 10.0
    feats[0, 2] = 0.0
    feats[0, 4] = 1.0
    feats[0, 6] = 1.0
    feats[0, 7] = 0.50
    feats[0, 22] = 1.0
    feats[0, 24] = 0.25
    feats[0, 32] = 3.1
    # Candidate 1: slightly lower lexical hit, strong multi-hop graph centrality + test neighbor
    feats[1, 0] = 0.72
    feats[1, 1] = 1.0 / 11.0
    feats[1, 2] = 0.10
    feats[1, 3] = 1.0
    feats[1, 4] = 1.0
    feats[1, 6] = 1.0
    feats[1, 7] = 0.67
    feats[1, 22] = 1.0
    feats[1, 23] = 1.0
    feats[1, 24] = 1.0
    feats[1, 25] = 0.85
    feats[1, 26] = 2.4
    feats[1, 27] = 2.1
    feats[1, 29] = 1.0
    feats[1, 30] = 1.0
    feats[1, 32] = 4.2
    # Candidate 2: weak decoy outside strong call cluster
    feats[2, 0] = 0.35
    feats[2, 1] = 1.0 / 12.0
    feats[2, 2] = 0.47
    feats[2, 6] = 1.0
    feats[2, 7] = 0.25
    feats[2, 22] = 1.0
    feats[2, 32] = 2.0

    # 5-node graph: 3 FILE candidates + 1 SYMBOL hub + 1 TEST file node, 6 typed directional edges
    node_kinds = np.asarray([1, 1, 1, 2, 1], dtype=np.int64)
    node_file_mask = np.asarray([1, 1, 1, 0, 1], dtype=np.int8)
    node_to_cand = np.asarray([0, 1, 2, -1, -1], dtype=np.int64)
    cand_to_node = np.asarray([0, 1, 2], dtype=np.int64)
    edge_src = np.asarray([0, 3, 1, 3, 4, 1], dtype=np.int64)
    edge_dst = np.asarray([3, 0, 3, 1, 1, 4], dtype=np.int64)
    edge_rel = np.asarray([2, 11, 1, 10, 7, 16], dtype=np.int64)
    edge_conf = np.asarray([0.9, 0.9, 0.95, 0.95, 1.0, 1.0], dtype=np.float32)

    return CandidateGraphInputs(
        query_id="gnn_selftest_v1",
        file_ids=(10, 20, 30),
        paths=("pkg/entry.py", "pkg/core_logic.py", "pkg/helper.py"),
        features=feats,
        cand_to_node=cand_to_node,
        node_kinds=node_kinds,
        node_file_mask=node_file_mask,
        node_to_cand=node_to_cand,
        edge_src=edge_src,
        edge_dst=edge_dst,
        edge_rel=edge_rel,
        edge_conf=edge_conf,
    )


SELFTEST_REFERENCE_SCORES: tuple[float, ...] = (-0.5461651, -0.5214776, -0.6860741)


def run_gnn_self_test(
    *,
    config: InferenceConfig | None = None,
    reference_scores: tuple[float, ...] | None = SELFTEST_REFERENCE_SCORES,
    atol: float = 1e-5,
    rtol: float = 1e-4,
) -> dict[str, Any]:
    """Verify bundled/configured GNN integrity, load, real inference, and causal ranking use."""
    inf_cfg = config if config is not None else InferenceConfig()
    bdir, source = resolve_compact_gnn_bundle_source(inf_cfg)
    backend = resolve_gnn_backend()
    result: dict[str, Any] = {
        "ok": False,
        "state": "FAILED",
        "lifecycle": {
            "AVAILABLE": bdir is not None and bdir.is_dir(),
            "VERIFIED": False,
            "LOADED": False,
            "EXECUTED": False,
            "APPLIED": False,
            "BYPASSED": False,
            "DEGRADED": False,
            "FAILED": True,
        },
        "model_source": source,
        "bundle_dir": str(bdir) if bdir is not None else None,
        "model_id": None,
        "model_version": None,
        "architecture": EXPECTED_COMPACT_GNN_ARCH,
        "backend": backend,
        "parameter_count": 0,
        "weights_load_ms": 0.0,
        "inference_ms": 0.0,
        "scores_finite": False,
        "delta_from_c1_max_abs": 0.0,
        "scores": [],
        "c1_scores": [],
        "max_abs_diff_vs_reference": None,
        "torch_loaded": "torch" in sys.modules,
        "error": None,
    }
    if bdir is None or not bdir.is_dir():
        result["error"] = "compact_gnn bundle not found"
        return result

    ranker = CompactGNNRanker(inf_cfg, backend=backend)
    try:
        bundle = ranker.load()
        result["lifecycle"]["VERIFIED"] = True
        result["lifecycle"]["LOADED"] = True
        result["model_id"] = bundle.model_id
        result["model_version"] = bundle.model_version
        result["parameter_count"] = bundle.parameter_count
        result["weights_load_ms"] = round(ranker.load_ms, 4)

        if (
            inf_cfg.require_compact_param_count
            and bundle.parameter_count != EXPECTED_COMPACT_GNN_PARAM_COUNT
        ):
            raise ValueError(
                f"Unexpected parameter count {bundle.parameter_count} != "
                f"{EXPECTED_COMPACT_GNN_PARAM_COUNT}"
            )

        inputs = _build_selftest_inputs()
        c1 = np.asarray(compute_c1_baseline_score(inputs.features), dtype=np.float32)
        t0 = time.perf_counter()
        scores = np.asarray(ranker.score(inputs), dtype=np.float32)
        inf_ms = (time.perf_counter() - t0) * 1000.0

        if scores.shape != (inputs.num_candidates,):
            raise RuntimeError(f"Unexpected output shape: {scores.shape}")
        if not bool(np.all(np.isfinite(scores))):
            raise RuntimeError("Non-finite GNN scores produced")

        max_delta = float(np.max(np.abs(scores - c1)))
        applied = max_delta > 1e-6
        result["inference_ms"] = round(inf_ms, 4)
        result["scores_finite"] = True
        result["delta_from_c1_max_abs"] = round(max_delta, 6)
        result["scores"] = [round(float(x), 7) for x in scores]
        result["c1_scores"] = [round(float(x), 7) for x in c1]
        result["lifecycle"]["EXECUTED"] = True
        result["lifecycle"]["APPLIED"] = applied
        result["torch_loaded"] = "torch" in sys.modules

        if reference_scores is not None and source == "bundled_package":
            ref = np.asarray(reference_scores, dtype=np.float32)
            diff = float(np.max(np.abs(scores - ref)))
            result["max_abs_diff_vs_reference"] = round(diff, 8)
            if not bool(np.allclose(scores, ref, atol=atol, rtol=rtol)):
                raise RuntimeError(
                    f"Self-test output drifted from reference (max_abs_diff={diff:.8f})"
                )

        if not applied:
            raise RuntimeError("GNN output identical to deterministic c1 baseline")
        if backend == "numpy" and result["torch_loaded"]:
            raise RuntimeError("torch was unexpectedly imported on Pure-NumPy path")

        result["ok"] = True
        result["state"] = "APPLIED"
        result["lifecycle"]["FAILED"] = False
        return result
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["torch_loaded"] = "torch" in sys.modules
        return result


def resolve_reference_dir_for_parity() -> Path | None:
    cand = (
        Path(__file__).resolve().parents[3]
        / "artifacts"
        / "models"
        / "compact_typed_s42_full_v1"
    )
    return cand if cand.is_dir() else None


__all__ = ["run_gnn_self_test", "resolve_reference_dir_for_parity"]
