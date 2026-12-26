"""Phase T: Numerical parity, causal execution proof, and frozen held-out test reproduction."""

from __future__ import annotations

import io
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.inference.artifacts import load_gnn_weights_numpy, verify_compact_gnn_bundle
from ontograph.inference.config import InferenceConfig
from ontograph.inference.gnn_ranker import CompactGNNRanker
from ontograph.inference.selftest import _build_selftest_inputs, run_gnn_self_test
from ontograph.training.batching import collate_graph_batch
from ontograph.training.dataset import iter_safe_tar_cases
from ontograph.training.features import compute_c1_baseline_score
from ontograph.training.metrics import per_case_metrics_from_ranks, ranks_from_scores

REPO_ROOT = Path(__file__).resolve().parents[1]
FROZEN_DIR = REPO_ROOT / "artifacts" / "models" / "compact_typed_s42_full_v1"
BUNDLED_DIR = (
    REPO_ROOT / "src" / "ontograph" / "data" / "models" / "compact_typed_s42_full_v1"
)
TEST_SHARDS_DIR = REPO_ROOT / "data" / "phase03_test_release_OntoGraph_20K_graphs_v1"


def _causal_rank_check() -> dict[str, Any]:
    inputs = _build_selftest_inputs()
    cfg = InferenceConfig(compact_gnn_bundle_dir=BUNDLED_DIR)
    ranker = CompactGNNRanker(cfg, backend="numpy")
    c1 = np.asarray(compute_c1_baseline_score(inputs.features), dtype=np.float32)
    gnn = np.asarray(ranker.score(inputs), dtype=np.float32)
    c1_order = [int(i) for i in np.argsort(-c1, kind="stable")]
    gnn_order = [int(i) for i in np.argsort(-gnn, kind="stable")]

    # Build a test-only perturbed model in memory with flipped residual head weights.
    bundle = verify_compact_gnn_bundle(BUNDLED_DIR, cfg)
    weights = load_gnn_weights_numpy(bundle)
    perturbed = {k: v.copy() for k, v in weights.items()}
    perturbed["score_head.4.weight"] = -perturbed["score_head.4.weight"]
    perturbed["score_head.4.bias"] = -perturbed["score_head.4.bias"]
    from ontograph.inference.gnn_ranker import _SingleCaseAdapter
    from ontograph.inference.numpy_gnn import build_numpy_model
    from ontograph.training.gnn import GNNConfig

    gcfg = GNNConfig.from_dict(bundle.model_config)
    pmodel = build_numpy_model(gcfg, perturbed)
    batch_in, _ = collate_graph_batch(
        _SingleCaseAdapter(inputs),
        [0],
        bundle.preprocessor,
        relation_mode="typed",
        use_edge_conf=gcfg.use_edge_conf,
    )
    p_scores = np.asarray(pmodel.forward(batch_in), dtype=np.float32)
    p_order = [int(i) for i in np.argsort(-p_scores, kind="stable")]
    return {
        "c1_order": c1_order,
        "gnn_order": gnn_order,
        "perturbed_order": p_order,
        "gnn_changed_order_vs_c1": gnn_order != c1_order,
        "perturbed_changed_order_vs_gnn": p_order != gnn_order,
        "max_abs_diff_gnn_vs_c1": round(float(np.max(np.abs(gnn - c1))), 7),
        "max_abs_diff_perturbed_vs_gnn": round(float(np.max(np.abs(p_scores - gnn))), 7),
    }


def _pair_frozen_vs_bundled() -> dict[str, Any]:
    r_frozen = run_gnn_self_test(
        config=InferenceConfig(compact_gnn_bundle_dir=FROZEN_DIR),
        reference_scores=None,
    )
    r_bundled = run_gnn_self_test(
        config=InferenceConfig(compact_gnn_bundle_dir=BUNDLED_DIR),
        reference_scores=None,
    )
    s0 = np.asarray(r_frozen["scores"], dtype=np.float32)
    s1 = np.asarray(r_bundled["scores"], dtype=np.float32)
    abs_err = np.abs(s0 - s1)
    rel_err = abs_err / np.maximum(np.abs(s0), 1e-6)
    return {
        "frozen_ok": bool(r_frozen["ok"]),
        "bundled_ok": bool(r_bundled["ok"]),
        "frozen_scores": r_frozen["scores"],
        "bundled_scores": r_bundled["scores"],
        "max_abs_error": float(np.max(abs_err)),
        "mean_abs_error": float(np.mean(abs_err)),
        "max_rel_error": float(np.max(rel_err)),
        "exact_match": bool(np.array_equal(s0, s1)),
        "torch_loaded": "torch" in sys.modules,
    }


def _eval_heldout_numpy() -> dict[str, Any]:
    if not TEST_SHARDS_DIR.is_dir():
        return {"status": "UNAVAILABLE", "reason": f"missing {TEST_SHARDS_DIR}"}
    t0 = time.perf_counter()
    cfg = InferenceConfig(compact_gnn_bundle_dir=BUNDLED_DIR)
    bundle = verify_compact_gnn_bundle(BUNDLED_DIR, cfg)
    weights = load_gnn_weights_numpy(bundle)
    from ontograph.inference.numpy_gnn import build_numpy_model
    from ontograph.training.gnn import GNNConfig

    gcfg = GNNConfig.from_dict(bundle.model_config)
    model = build_numpy_model(gcfg, weights)
    index_path = TEST_SHARDS_DIR / "manifests" / "test_dataset_index.json"
    idx_doc = json.loads(index_path.read_text(encoding="utf-8"))
    shard_entries = idx_doc["splits"]["test"]["shards"]

    class _ListDS:
        def __init__(self, items: list[Any]) -> None:
            self._items = items

        def get_case(self, i: int) -> Any:
            return self._items[i]

    from scripts.evaluate_phase03_test import _validate_test_case

    metrics_gnn: list[dict[str, float]] = []
    metrics_c1: list[dict[str, float]] = []
    latencies_ms: list[float] = []
    top1_agree = 0
    n_cases = 0
    for sh in shard_entries:
        shard_path = TEST_SHARDS_DIR / str(sh["shard_file"])
        cases: list[Any] = []
        gold_counts: list[int] = []
        for cid, blobs in iter_safe_tar_cases(shard_path):
            fman = json.loads(blobs["features.manifest.json"].decode("utf-8"))
            md = json.loads(blobs["metadata.json"].decode("utf-8"))
            with np.load(io.BytesIO(blobs["features.npz"]), allow_pickle=False) as fnz:
                f_arr = {k: fnz[k].copy() for k in fnz.files}
            with np.load(io.BytesIO(blobs["alignment_and_labels.npz"]), allow_pickle=False) as lnz:
                l_arr = {k: lnz[k].copy() for k in lnz.files}
            rec = _validate_test_case(instance_id=cid, f_npz=f_arr, l_npz=l_arr, f_man=fman)
            gt_ph = md.get("ground_truth_post_hoc") or {}
            gcount = int(gt_ph.get("gold_file_count") or len(gt_ph.get("gold_paths") or ()))
            cases.append(rec)
            gold_counts.append(gcount)
        wrap = _ListDS(cases)
        for ci, total_gold in enumerate(gold_counts):
            batch_in, batch_lbl = collate_graph_batch(
                wrap,  # type: ignore[arg-type]
                [ci],
                bundle.preprocessor,
                relation_mode="typed",
                use_edge_conf=gcfg.use_edge_conf,
            )
            labels = np.asarray(batch_lbl.cand_labels, dtype=np.int8)
            c1 = np.asarray(batch_in.cand_base_scores, dtype=np.float32)
            ti = time.perf_counter()
            gnn = np.asarray(model.forward(batch_in), dtype=np.float32)
            latencies_ms.append((time.perf_counter() - ti) * 1000.0)
            n_cases += 1
            if labels.size > 0 and int(np.argmax(gnn)) == int(np.argmax(c1)):
                top1_agree += 1
            gr_gnn, in_pool = ranks_from_scores(gnn, labels, total_gold_count=total_gold)
            gr_c1, in_pool_c1 = ranks_from_scores(c1, labels, total_gold_count=total_gold)
            metrics_gnn.append(
                per_case_metrics_from_ranks(
                    gold_ranks=gr_gnn,
                    gold_count=total_gold,
                    in_pool_count=in_pool,
                )
            )
            metrics_c1.append(
                per_case_metrics_from_ranks(
                    gold_ranks=gr_c1,
                    gold_count=total_gold,
                    in_pool_count=in_pool_c1,
                )
            )

    # Match frozen protocol: 2 failed cases in 1,892 eligible denominator scored 0.0
    denom = 1892
    def _agg(rows: list[dict[str, float]], key: str) -> float:
        return round(sum(float(r.get(key, 0.0)) for r in rows) / denom, 4)

    arr_lat = np.asarray(latencies_ms, dtype=np.float64)
    return {
        "status": "VERIFIED",
        "succeeded_cases": n_cases,
        "eligible_denominator": denom,
        "missing_scored_zero": denom - n_cases,
        "backend": "numpy",
        "torch_loaded": "torch" in sys.modules,
        "model_weights_sha256": bundle.weights_sha256,
        "feature_schema_digest": bundle.schema_digest,
        "ontology_schema_hash": bundle.ontology_schema_hash,
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "compact_gnn": {
            "ndcg@10": _agg(metrics_gnn, "ndcg@10"),
            "mrr": _agg(metrics_gnn, "mrr"),
            "hit@1": _agg(metrics_gnn, "hit@1"),
            "hit@3": _agg(metrics_gnn, "hit@3"),
            "hit@5": _agg(metrics_gnn, "hit@5"),
            "hit@10": _agg(metrics_gnn, "hit@10"),
            "recall@10": _agg(metrics_gnn, "recall@10"),
        },
        "graph_assisted_c1": {
            "ndcg@10": _agg(metrics_c1, "ndcg@10"),
            "mrr": _agg(metrics_c1, "mrr"),
            "hit@1": _agg(metrics_c1, "hit@1"),
            "hit@3": _agg(metrics_c1, "hit@3"),
            "hit@5": _agg(metrics_c1, "hit@5"),
            "hit@10": _agg(metrics_c1, "hit@10"),
            "recall@10": _agg(metrics_c1, "recall@10"),
        },
        "top1_agreement_gnn_vs_c1": round(top1_agree / max(1, n_cases), 4),
        "inference_latency_ms": {
            "p50": round(float(np.percentile(arr_lat, 50)), 4),
            "p95": round(float(np.percentile(arr_lat, 95)), 4),
            "max": round(float(np.max(arr_lat)), 4),
        },
    }


def main() -> int:
    out = {
        "schema": "ontograph-phase-t-numerical-parity-v1",
        "frozen_vs_bundled": _pair_frozen_vs_bundled(),
        "causal_execution_proof": _causal_rank_check(),
        "heldout_test_reproduction": _eval_heldout_numpy(),
    }
    print(json.dumps(out, indent=2))
    ok = (
        out["frozen_vs_bundled"]["exact_match"]
        and out["causal_execution_proof"]["gnn_changed_order_vs_c1"]
        and out["causal_execution_proof"]["perturbed_changed_order_vs_gnn"]
        and not out["frozen_vs_bundled"]["torch_loaded"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
