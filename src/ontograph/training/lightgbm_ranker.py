"""LightGBM LambdaMART ranking baseline (Arm C) with export, slices, and reload parity."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.training.dataset import PackedGraphDataset
from ontograph.training.features import (
    audit_feature_distributions,
    compute_c1_baseline_score,
    enforce_direct_anchor_protection,
)
from ontograph.training.metrics import (
    compute_slice_metrics,
    score_predictions_by_case,
)
from ontograph.training.schema import (
    FEATURE_NAMES,
    SLOT_IS_DIRECT_ANCHOR,
    full_feature_schema_payload,
    get_git_head_sha,
    sha256_file,
)

DEFAULT_LGBM_CONFIG: dict[str, Any] = {
    "objective": "lambdarank",
    "metric": "ndcg",
    "eval_at": [1, 5, 10],
    "learning_rate": 0.03,
    "num_leaves": 31,
    "max_depth": 8,
    "min_data_in_leaf": 30,
    "feature_fraction": 0.85,
    "bagging_fraction": 0.85,
    "bagging_freq": 1,
    "lambda_l1": 0.1,
    "lambda_l2": 1.0,
    "verbosity": -1,
    "num_boost_round": 1000,
    "early_stopping_rounds": 75,
    "seed": 42,
    "deterministic": True,
    "force_row_wise": True,
    "n_jobs": 2,
}


def train_lightgbm_ranker(
    dataset: PackedGraphDataset,
    *,
    params: Mapping[str, Any] | None = None,
    protect_direct_anchors: bool = False,
    drop_zero_pos_train: bool = True,
    smoke_test: bool = False,
) -> dict[str, Any]:
    """Train query-grouped LightGBM LambdaMART on raw features-v1 (zero standardization)."""
    import lightgbm as lgb

    cfg = {**DEFAULT_LGBM_CONFIG, **(dict(params) if params else {})}
    if smoke_test:
        cfg["num_boost_round"] = min(int(cfg["num_boost_round"]), 40)
        cfg["early_stopping_rounds"] = min(int(cfg["early_stopping_rounds"]), 15)
        cfg["min_data_in_leaf"] = min(int(cfg["min_data_in_leaf"]), 5)

    train_idx = dataset.split_indices("train")
    val_idx = dataset.split_indices("validation")

    x_tr, y_tr, g_tr, kept_tr = dataset.flat_candidate_matrix(
        train_idx, drop_zero_positive=drop_zero_pos_train
    )
    x_va_fit, y_va_fit, g_va_fit, kept_va_fit = dataset.flat_candidate_matrix(
        val_idx, drop_zero_positive=True
    )
    if x_tr.shape[0] == 0 or x_va_fit.shape[0] == 0:
        raise ValueError("Insufficient positive-bearing queries to train LightGBM ranker")

    zero_pos_tr = len(train_idx) - len(kept_tr)
    zero_pos_va = len(val_idx) - len(kept_va_fit)

    lgb_params = {
        k: v for k, v in cfg.items() if k not in ("num_boost_round", "early_stopping_rounds")
    }
    # LightGBM expects `ndcg_eval_at` or `eval_at` depending on version; pass `ndcg_eval_at`.
    if "eval_at" in lgb_params:
        lgb_params["ndcg_eval_at"] = lgb_params.pop("eval_at")
    lgb_params["feature_pre_filter"] = False

    dtrain = lgb.Dataset(
        x_tr,
        label=y_tr,
        group=g_tr,
        feature_name=list(FEATURE_NAMES),
        free_raw_data=False,
    )
    dval = lgb.Dataset(
        x_va_fit,
        label=y_va_fit,
        group=g_va_fit,
        feature_name=list(FEATURE_NAMES),
        reference=dtrain,
        free_raw_data=False,
    )

    t0 = time.perf_counter()
    evals_result: dict[str, Any] = {}
    callbacks = [
        lgb.early_stopping(int(cfg["early_stopping_rounds"]), verbose=False),
        lgb.record_evaluation(evals_result),
    ]
    booster = lgb.train(
        lgb_params,
        dtrain,
        num_boost_round=int(cfg["num_boost_round"]),
        valid_sets=[dval],
        valid_names=["validation"],
        callbacks=callbacks,
    )
    train_elapsed_s = time.perf_counter() - t0
    best_iter = int(booster.best_iteration or cfg["num_boost_round"])

    # Evaluate on ALL validation cases (including zero-positive cases + failed cases for E2E).
    val_preds, val_labels, val_metas, val_ms = predict_lightgbm_by_case(
        booster,
        dataset,
        val_idx,
        best_iteration=best_iter,
        protect_direct_anchors=protect_direct_anchors,
    )
    failed_val = dataset.failed_by_split.get("validation", [])
    per_case, succ_agg, e2e_agg = score_predictions_by_case(
        val_preds, val_labels, val_metas, failed_cases=failed_val
    )
    slices = compute_slice_metrics(per_case, val_metas)

    # Feature importance (gain + split) and sample contribution summary.
    gain_imp = booster.feature_importance(importance_type="gain", iteration=best_iter)
    split_imp = booster.feature_importance(importance_type="split", iteration=best_iter)
    importance_rows: list[dict[str, Any]] = [
        {
            "index": i,
            "name": FEATURE_NAMES[i],
            "gain": round(float(gain_imp[i]), 4),
            "split": int(split_imp[i]),
        }
        for i in range(len(FEATURE_NAMES))
    ]
    importance = sorted(
        importance_rows,
        key=lambda r: (-float(r["gain"]), -int(r["split"]), int(r["index"])),
    )

    sample_n = min(2048, x_va_fit.shape[0])
    contrib = booster.predict(x_va_fit[:sample_n], pred_contrib=True, num_iteration=best_iter)
    mean_abs_contrib = np.mean(np.abs(contrib[:, :-1]), axis=0)
    contrib_rows: list[dict[str, Any]] = [
        {
            "index": i,
            "name": FEATURE_NAMES[i],
            "mean_abs_contrib": round(float(mean_abs_contrib[i]), 5),
        }
        for i in range(len(FEATURE_NAMES))
    ]
    contrib_summary = sorted(
        contrib_rows,
        key=lambda r: (-float(r["mean_abs_contrib"]), int(r["index"])),
    )

    return {
        "booster": booster,
        "config": cfg,
        "best_iteration": best_iter,
        "train_elapsed_s": round(train_elapsed_s, 3),
        "val_inference_ms_total": round(val_ms, 2),
        "val_inference_ms_per_case": round(val_ms / max(1, len(val_idx)), 4),
        "train_groups": int(len(g_tr)),
        "train_rows": int(x_tr.shape[0]),
        "train_zero_pos_skipped": int(zero_pos_tr),
        "val_zero_pos_cases": int(zero_pos_va),
        "val_succeeded_metrics": succ_agg,
        "val_end_to_end_metrics": e2e_agg,
        "per_case_val": per_case,
        "slices": slices,
        "feature_importance": importance,
        "pred_contrib_summary": contrib_summary,
        "feature_audit_train": audit_feature_distributions(x_tr, split="train"),
        "evals_result": evals_result,
        "lightgbm_version": lgb.__version__,
        "protect_direct_anchors": protect_direct_anchors,
    }


def predict_lightgbm_by_case(
    booster: Any,
    dataset: PackedGraphDataset,
    indices: Sequence[int],
    *,
    best_iteration: int | None = None,
    protect_direct_anchors: bool = False,
) -> tuple[list[np.ndarray], list[np.ndarray], list[dict[str, Any]], float]:
    """Run batch LightGBM prediction and return per-case aligned arrays + wall ms."""
    x_all, y_all, g_all, kept = dataset.flat_candidate_matrix(indices, drop_zero_positive=False)
    t0 = time.perf_counter()
    preds_all = (
        booster.predict(x_all, num_iteration=best_iteration)
        if x_all.shape[0] > 0
        else np.zeros((0,), dtype=np.float64)
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    preds_by_kept: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    cur = 0
    for idx, grp_len in zip(kept, g_all.tolist(), strict=True):
        sc = preds_all[cur : cur + grp_len].astype(np.float32)
        if protect_direct_anchors:
            anc = x_all[cur : cur + grp_len, SLOT_IS_DIRECT_ANCHOR]
            sc = enforce_direct_anchor_protection(sc, anc)
        preds_by_kept[idx] = (sc, y_all[cur : cur + grp_len])
        cur += grp_len

    out_p: list[np.ndarray] = []
    out_y: list[np.ndarray] = []
    out_m: list[dict[str, Any]] = []
    for idx in indices:
        if idx in preds_by_kept:
            sc, lb = preds_by_kept[idx]
        else:
            sc = np.zeros((0,), dtype=np.float32)
            lb = np.zeros((0,), dtype=np.int8)
        out_p.append(sc)
        out_y.append(lb)
        out_m.append(dataset.case_metas[idx])
    return out_p, out_y, out_m, elapsed_ms


def export_lightgbm_bundle(
    result: Mapping[str, Any],
    dataset: PackedGraphDataset,
    out_dir: Path,
    *,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Export LightGBM model, schema, metrics, and checksummed manifest + reload check."""
    import lightgbm as lgb

    out_dir.mkdir(parents=True, exist_ok=True)
    booster = result["booster"]
    best_iter = int(result["best_iteration"])

    model_path = out_dir / "lightgbm_model.txt"
    booster.save_model(str(model_path), num_iteration=best_iter)

    # Verify reload equivalence immediately.
    reloaded = lgb.Booster(model_file=str(model_path))
    val_idx = dataset.split_indices("validation")[
        : min(20, len(dataset.split_indices("validation")))
    ]
    x_chk, _, _, _ = dataset.flat_candidate_matrix(val_idx, drop_zero_positive=False)
    max_diff = 0.0
    if x_chk.shape[0] > 0:
        p1 = booster.predict(x_chk, num_iteration=best_iter)
        p2 = reloaded.predict(x_chk)
        max_diff = float(np.max(np.abs(p1 - p2)))
        if max_diff > 1e-6:
            raise AssertionError(f"LightGBM reload mismatch: max_abs_diff={max_diff}")

    cfg_path = out_dir / "lightgbm_config.json"
    schema_path = out_dir / "lightgbm_feature_schema.json"
    metrics_path = out_dir / "lightgbm_validation_metrics.json"
    manifest_path = out_dir / "lightgbm_model_manifest.json"

    cfg_payload = {
        "params": result["config"],
        "best_iteration": best_iter,
        "protect_direct_anchors": bool(result["protect_direct_anchors"]),
        "baseline_score_formula": "2.0*is_direct_anchor + 1.0/(1.0 + 0.1*c1_rank)",
        "example_baseline_sample_count": int(compute_c1_baseline_score(x_chk).shape[0])
        if x_chk.shape[0]
        else 0,
    }
    cfg_path.write_text(json.dumps(cfg_payload, indent=2, sort_keys=True), encoding="utf-8")
    schema_path.write_text(
        json.dumps(full_feature_schema_payload(), indent=2, sort_keys=True), encoding="utf-8"
    )
    metrics_payload = {
        "val_succeeded": result["val_succeeded_metrics"],
        "val_end_to_end": result["val_end_to_end_metrics"],
        "slices": result["slices"],
        "feature_importance": result["feature_importance"],
        "pred_contrib_summary": result["pred_contrib_summary"],
        "feature_audit_train": result["feature_audit_train"],
        "train_elapsed_s": result["train_elapsed_s"],
        "val_inference_ms_per_case": result["val_inference_ms_per_case"],
        "train_zero_pos_skipped": result["train_zero_pos_skipped"],
        "val_zero_pos_cases": result["val_zero_pos_cases"],
    }
    metrics_path.write_text(json.dumps(metrics_payload, indent=2, sort_keys=True), encoding="utf-8")

    files = [model_path, cfg_path, schema_path, metrics_path]
    manifest = {
        "model_family": "lightgbm_lambdamart",
        "lightgbm_version": result["lightgbm_version"],
        "ontograph_commit_sha": get_git_head_sha(repo_root),
        "dataset_digest": dataset.dataset_digest,
        "schema_digest": dataset.manifest["schema_digest"],
        "ontology_schema_hash": dataset.manifest["ontology_schema_hash"],
        "seed": int(result["config"]["seed"]),
        "best_iteration": best_iter,
        "model_size_bytes": model_path.stat().st_size,
        "reload_max_abs_diff": max_diff,
        "reload_verified": True,
        "files": {p.name: sha256_file(p) for p in files},
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return manifest
