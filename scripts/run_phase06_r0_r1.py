from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
SCRIPTS_DIR = REPO_ROOT / "scripts"
for _p in (str(SRC_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import evaluate_phase03_test as eval_p3  # noqa: E402

from ontograph.inference.numpy_gnn import build_numpy_model  # noqa: E402
from ontograph.training.batching import batch_inputs_to_torch, collate_graph_batch  # noqa: E402
from ontograph.training.dataset import PackedGraphDataset, build_packed_cache  # noqa: E402
from ontograph.training.export import export_gnn_bundle  # noqa: E402
from ontograph.training.features import (  # noqa: E402
    FeaturePreprocessor,
    compute_c1_baseline_score,
    enforce_direct_anchor_protection,
)
from ontograph.training.gnn import GNNConfig, build_model  # noqa: E402
from ontograph.training.metrics import (  # noqa: E402
    aggregate_case_metrics,
    compute_slice_metrics,
    paired_cluster_bootstrap_ci,
    per_case_metrics_from_ranks,
    ranks_from_scores,
)
from ontograph.training.schema import SLOT_IS_DIRECT_ANCHOR  # noqa: E402
from ontograph.training.trainer import TrainConfig, train_gnn_experiment  # noqa: E402

TRAIN_VAL_RELEASE = REPO_ROOT / "data/phase03/release_OntoGraph_20K_graphs_v1"
PACKED_CACHE_DIR = Path("/tmp/ontograph_phase06_packed_cache")
MODELS_V1_DIR = REPO_ROOT / "artifacts/models"
MODELS_V2_DIR = REPO_ROOT / "artifacts/models/v2"
REPORTS_DIR = REPO_ROOT / "reports/phase06_research"

V2_SPECS: tuple[dict[str, Any], ...] = (
    {"id": "compact_typed_s42_cpu_v2", "seed": 42, "relation_mode": "typed", "shuffle": False},
    {"id": "compact_typed_s1337_v2", "seed": 1337, "relation_mode": "typed", "shuffle": False},
    {"id": "compact_typed_s2025_v2", "seed": 2025, "relation_mode": "typed", "shuffle": False},
    {
        "id": "compact_homogenized_s42_v2",
        "seed": 42,
        "relation_mode": "homogenized",
        "shuffle": False,
    },
    {
        "id": "compact_edge_shuffled_s42_v2",
        "seed": 42,
        "relation_mode": "typed",
        "shuffle": True,
    },
)


def _compact_model_cfg() -> GNNConfig:
    return GNNConfig(
        variant="compact",
        input_dim=40,
        hidden_dim=64,
        num_layers=2,
        num_heads=4,
        ffn_mult=2,
        dropout=0.15,
        attn_dropout=0.1,
        num_relations=18,
        num_node_kinds=6,
        struct_dim=4,
        initial_eta=0.25,
        max_residual=1.5,
        anchor_safe_max_residual=0.9,
        protect_direct_anchors=True,
        use_edge_conf=True,
        use_ffn=True,
        enable_message_passing=True,
    )


def _train_cfg(
    exp_id: str,
    *,
    seed: int,
    relation_mode: str,
    shuffle_edges: bool,
    device: str = "auto",
    epochs: int = 50,
) -> TrainConfig:
    import torch

    eff_dev = ("cuda" if torch.cuda.is_available() else "cpu") if device == "auto" else device
    return TrainConfig(
        experiment_id=exp_id,
        seed=seed,
        epochs=epochs,
        early_stopping_patience=8,
        learning_rate=1e-3,
        weight_decay=1e-4,
        warmup_epochs=2,
        gradient_clip_norm=1.0,
        max_graphs_per_batch=32,
        max_nodes_per_batch=12288,
        max_edges_per_batch=98304,
        gradient_accumulation_steps=1,
        use_amp_fp16=(eff_dev == "cuda"),
        preprocess_mode="standardize",
        relation_mode=relation_mode,  # type: ignore[arg-type]
        use_edge_conf=True,
        shuffle_edges=shuffle_edges,
        w_listwise=1.0,
        w_pairwise=0.2,
        w_residual_reg=0.005,
        w_no_answer=0.0,
        pairwise_margin=0.2,
        top_k_hard_negatives=16,
        checkpoint_every_steps=0,
        max_steps_per_epoch=0,
        device=eff_dev,
    )


def _ensure_dataset() -> PackedGraphDataset:
    if not (PACKED_CACHE_DIR / "cache_manifest.json").is_file():
        print(f"Building packed train/val cache at {PACKED_CACHE_DIR}...", flush=True)
        t0 = time.perf_counter()
        build_packed_cache(
            TRAIN_VAL_RELEASE,
            PACKED_CACHE_DIR,
            splits=("train", "validation"),
            verify_checksums=False,
            verify_reverse_edges=False,
        )
        print(f"Packed cache built in {time.perf_counter() - t0:.1f}s", flush=True)
    return PackedGraphDataset(PACKED_CACHE_DIR)


def _load_bundle_for_eval(
    mdir: Path,
    weights_name: str,
) -> tuple[Any, GNNConfig, FeaturePreprocessor]:
    import torch

    cfg_raw = json.loads((mdir / "gnn_config.json").read_text(encoding="utf-8"))
    prep_raw = json.loads((mdir / "gnn_preprocessing.json").read_text(encoding="utf-8"))
    mcfg = GNNConfig(**cfg_raw["model_config"])
    prep = FeaturePreprocessor.from_dict(prep_raw)
    model = build_model(mcfg).to(torch.device("cpu"))
    with np.load(mdir / weights_name, allow_pickle=False) as z:
        sd = {k: torch.from_numpy(z[k].copy()) for k in z.files}
    model.load_state_dict(sd, strict=True)
    model.eval()
    return model, mcfg, prep


def _infer_torch_dataset(
    model: Any,
    ds: Any,
    prep: FeaturePreprocessor,
    *,
    relation_mode: str = "typed",
    shuffle_edges: bool = False,
    edge_shuffle_seed: int = 42,
) -> list[np.ndarray]:
    import torch

    cpu = torch.device("cpu")
    preds: list[np.ndarray] = []
    n = len(ds.records)
    with torch.no_grad():
        for start in range(0, n, 64):
            idxs = list(range(start, min(n, start + 64)))
            bi, _ = collate_graph_batch(
                ds,
                idxs,
                prep,
                relation_mode=relation_mode,  # type: ignore[arg-type]
                shuffle_edges=shuffle_edges,
                edge_shuffle_seed=edge_shuffle_seed,
            )
            ti = batch_inputs_to_torch(bi, cpu)
            out = model(ti).numpy().astype(np.float32)
            offs = bi.cand_offsets
            for pos in range(len(idxs)):
                preds.append(out[int(offs[pos]) : int(offs[pos + 1])])
    return preds


def _load_lgb(mdir: Path) -> tuple[Any, int]:
    import lightgbm as lgb

    booster = lgb.Booster(model_file=str(mdir / "lightgbm_model.txt"))
    manifest = json.loads((mdir / "lightgbm_model_manifest.json").read_text(encoding="utf-8"))
    best_iter = int(manifest.get("best_iteration", 0)) or None
    return booster, best_iter or 0


def _infer_lgb_cases(booster: Any, best_iter: int, records: list[Any]) -> list[np.ndarray]:
    out: list[np.ndarray] = []
    for rec in records:
        if rec.cand_features.shape[0] == 0:
            out.append(np.zeros(0, dtype=np.float32))
            continue
        raw = booster.predict(rec.cand_features, num_iteration=best_iter or None)
        sc = np.asarray(raw, dtype=np.float32)
        anc = rec.cand_features[:, SLOT_IS_DIRECT_ANCHOR]
        out.append(enforce_direct_anchor_protection(sc, anc))
    return out


def _z_norm(arr: np.ndarray) -> np.ndarray:
    if arr.size == 0:
        return arr
    mu = float(np.mean(arr))
    sd = float(np.std(arr))
    if sd < 1e-6:
        return np.zeros_like(arr, dtype=np.float32)
    return ((arr - mu) / sd).astype(np.float32)


def _anchor_retention(preds: list[np.ndarray], records: list[Any]) -> float:
    total = 0
    retained = 0
    for sc, rec in zip(preds, records, strict=True):
        anc = rec.cand_features[:, SLOT_IS_DIRECT_ANCHOR] > 0.5
        n_anc = int(np.sum(anc))
        if n_anc == 0:
            continue
        total += n_anc
        order = np.argsort(-sc.astype(np.float64), kind="mergesort")
        top_anc = order[:n_anc]
        retained += int(np.sum(anc[top_anc]))
    return (retained / total) if total > 0 else 1.0


def _probe_one_epoch() -> None:
    import torch

    torch.set_num_threads(min(8, os.cpu_count() or 4))
    ds = _ensure_dataset()
    mcfg = _compact_model_cfg()
    tcfg = _train_cfg(
        "probe_1ep", seed=42, relation_mode="typed", shuffle_edges=False, epochs=1
    )
    out_dir = Path("/tmp/ontograph_phase06_probe")
    t0 = time.perf_counter()
    train_gnn_experiment(
        ds, mcfg, tcfg, checkpoint_dir=out_dir, local_temp_dir=out_dir, repo_root=REPO_ROOT
    )
    dt = time.perf_counter() - t0
    proj_20ep_min = (dt * 20.0) / 60.0
    proj_30ep_min = (dt * 30.0) / 60.0
    print(
        json.dumps(
            {
                "one_epoch_s": round(dt, 2),
                "projected_20ep_min": round(proj_20ep_min, 2),
                "projected_30ep_min": round(proj_30ep_min, 2),
                "threads": torch.get_num_threads(),
            }
        ),
        flush=True,
    )


def _train_all_v2(*, device: str = "auto") -> None:
    import torch

    torch.set_num_threads(min(8, os.cpu_count() or 4))
    ds = _ensure_dataset()
    mcfg = _compact_model_cfg()
    MODELS_V2_DIR.mkdir(parents=True, exist_ok=True)
    for spec in V2_SPECS:
        mid = str(spec["id"])
        out_dir = MODELS_V2_DIR / mid
        manifest_p = out_dir / "gnn_model_manifest.json"
        if manifest_p.is_file():
            print(f"[SKIP] {mid} already exported at {out_dir}", flush=True)
            continue
        ckpt_dir = Path("/tmp/ontograph_phase06_ckpts") / mid
        ckpt_dir.mkdir(parents=True, exist_ok=True)
        print(
            f"[TRAIN] {mid} seed={spec['seed']} rel={spec['relation_mode']} "
            f"shuffle={spec['shuffle']} device={device}",
            flush=True,
        )
        t0 = time.perf_counter()
        tcfg = _train_cfg(
            mid,
            seed=int(spec["seed"]),
            relation_mode=str(spec["relation_mode"]),
            shuffle_edges=bool(spec["shuffle"]),
            device=device,
        )
        res = train_gnn_experiment(
            ds,
            mcfg,
            tcfg,
            checkpoint_dir=ckpt_dir,
            local_temp_dir=ckpt_dir,
            repo_root=REPO_ROOT,
        )
        export_gnn_bundle(res, ds, out_dir, stem="ontograph_compact")
        dt = time.perf_counter() - t0
        print(
            f"[DONE] {mid} best_epoch={res['best_epoch']} "
            f"val_ndcg@10={res['best_metrics']['val_succeeded'].get('ndcg@10')} "
            f"elapsed={dt:.1f}s",
            flush=True,
        )


def _safe_load_parquet_metadata() -> tuple[dict[str, dict[str, Any]] | None, str]:
    try:
        return eval_p3._load_parquet_metadata(), "parquet_repo_family_id"
    except ModuleNotFoundError:
        return None, "canonical_repo_fallback"


def _eval_r0() -> None:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    sums_sha = eval_p3._verify_test_release_checksums()
    pq_meta, cluster_src = _safe_load_parquet_metadata()
    ds, failed_rows = eval_p3._load_test_dataset(pq_meta=pq_meta)
    print(f"Loaded frozen test: succeeded={len(ds.records)} failed={len(failed_rows)}", flush=True)

    cluster_by_id = {
        str(m["instance_id"]): str(m["repo_family_id"]) for m in ds.case_metas
    }
    for fr in failed_rows:
        cluster_by_id[str(fr["instance_id"])] = str(fr["repo_family_id"])
    cluster_ids = list(cluster_by_id.values())

    all_preds: dict[str, list[np.ndarray]] = {}
    all_e2e_rows: dict[str, list[dict[str, Any]]] = {}
    summary: dict[str, Any] = {}

    _, bm25_e2e = eval_p3._baseline_per_case_rows(ds, failed_rows, kind="bm25")
    all_e2e_rows["bm25"] = bm25_e2e
    summary["bm25"] = {
        "end_to_end": aggregate_case_metrics(bm25_e2e, failed_count=0),
    }

    _, c1_e2e = eval_p3._baseline_per_case_rows(ds, failed_rows, kind="c1")
    c1_scores = [compute_c1_baseline_score(rec.cand_features) for rec in ds.records]
    all_preds["graph_assisted_c1"] = c1_scores
    all_e2e_rows["graph_assisted_c1"] = c1_e2e
    summary["graph_assisted_c1"] = {
        "end_to_end": aggregate_case_metrics(c1_e2e, failed_count=0),
        "anchor_retention": round(_anchor_retention(c1_scores, ds.records), 6),
    }

    lgb_booster, lgb_iter = _load_lgb(MODELS_V1_DIR / "lightgbm_lambdamart_s42_tuned")
    lgb_preds = _infer_lgb_cases(lgb_booster, lgb_iter, ds.records)
    _, lgb_e2e, lgb_succ_agg, lgb_e2e_agg = eval_p3._score_system(lgb_preds, ds, failed_rows)
    all_preds["lgb_tuned"] = lgb_preds
    all_e2e_rows["lgb_tuned"] = lgb_e2e
    summary["lgb_tuned"] = {
        "succeeded": lgb_succ_agg,
        "end_to_end": lgb_e2e_agg,
        "anchor_retention": round(_anchor_retention(lgb_preds, ds.records), 6),
    }

    mlp_m, _mlp_cfg, mlp_prep = _load_bundle_for_eval(
        MODELS_V1_DIR / "mlp_control_typed_s42_full_v1", "ontograph_mlp_control.npz"
    )
    mlp_preds = _infer_torch_dataset(mlp_m, ds, mlp_prep)
    _, mlp_e2e, mlp_succ_agg, mlp_e2e_agg = eval_p3._score_system(mlp_preds, ds, failed_rows)
    all_preds["mlp_control"] = mlp_preds
    all_e2e_rows["mlp_control"] = mlp_e2e
    summary["mlp_control"] = {
        "succeeded": mlp_succ_agg,
        "end_to_end": mlp_e2e_agg,
        "anchor_retention": round(_anchor_retention(mlp_preds, ds.records), 6),
    }

    v1_m, _v1_cfg, v1_prep = _load_bundle_for_eval(
        MODELS_V1_DIR / "compact_typed_s42_full_v1", "ontograph_compact.npz"
    )
    v1_preds = _infer_torch_dataset(v1_m, ds, v1_prep)
    _, v1_e2e, v1_succ_agg, v1_e2e_agg = eval_p3._score_system(v1_preds, ds, failed_rows)
    all_preds["compact_typed_s42_full_v1"] = v1_preds
    all_e2e_rows["compact_typed_s42_full_v1"] = v1_e2e
    summary["compact_typed_s42_full_v1"] = {
        "succeeded": v1_succ_agg,
        "end_to_end": v1_e2e_agg,
        "anchor_retention": round(_anchor_retention(v1_preds, ds.records), 6),
    }

    prim_dir = MODELS_V1_DIR / "primary_typed_s42_full_v1"
    if (prim_dir / "ontograph_gnn_1m.npz").is_file():
        p_m, _p_cfg, p_prep = _load_bundle_for_eval(prim_dir, "ontograph_gnn_1m.npz")
        p_preds = _infer_torch_dataset(p_m, ds, p_prep)
        _, p_e2e, p_succ_agg, p_e2e_agg = eval_p3._score_system(p_preds, ds, failed_rows)
        all_preds["primary_typed_s42_full_v1"] = p_preds
        all_e2e_rows["primary_typed_s42_full_v1"] = p_e2e
        summary["primary_typed_s42_full_v1"] = {
            "succeeded": p_succ_agg,
            "end_to_end": p_e2e_agg,
            "anchor_retention": round(_anchor_retention(p_preds, ds.records), 6),
        }

    for ctrl_id, ctrl_rel, ctrl_sh in (
        ("compact_v1_homogenized_infer", "homogenized", False),
        ("compact_v1_edge_shuffled_infer", "typed", True),
        ("compact_v1_drop_edges_infer", "drop_edges", False),
    ):
        c_preds = _infer_torch_dataset(
            v1_m,
            ds,
            v1_prep,
            relation_mode=ctrl_rel,
            shuffle_edges=ctrl_sh,
            edge_shuffle_seed=42,
        )
        _, c_e2e, c_succ_agg, c_e2e_agg = eval_p3._score_system(c_preds, ds, failed_rows)
        all_preds[ctrl_id] = c_preds
        all_e2e_rows[ctrl_id] = c_e2e
        summary[ctrl_id] = {
            "succeeded": c_succ_agg,
            "end_to_end": c_e2e_agg,
            "anchor_retention": round(_anchor_retention(c_preds, ds.records), 6),
        }

    for spec in V2_SPECS:
        mid = str(spec["id"])
        mdir = MODELS_V2_DIR / mid
        if not (mdir / "ontograph_compact.npz").is_file():
            continue
        m_v2, _cfg_v2, prep_v2 = _load_bundle_for_eval(mdir, "ontograph_compact.npz")
        preds_v2 = _infer_torch_dataset(
            m_v2,
            ds,
            prep_v2,
            relation_mode=str(spec["relation_mode"]),
            shuffle_edges=False,
            edge_shuffle_seed=int(spec["seed"]),
        )
        _, e2e_v2, succ_agg_v2, e2e_agg_v2 = eval_p3._score_system(preds_v2, ds, failed_rows)
        all_preds[mid] = preds_v2
        all_e2e_rows[mid] = e2e_v2
        summary[mid] = {
            "succeeded": succ_agg_v2,
            "end_to_end": e2e_agg_v2,
            "anchor_retention": round(_anchor_retention(preds_v2, ds.records), 6),
        }
        if bool(spec["shuffle"]):
            sh_id = f"{mid}_shuffled_test"
            preds_sh = _infer_torch_dataset(
                m_v2,
                ds,
                prep_v2,
                relation_mode=str(spec["relation_mode"]),
                shuffle_edges=True,
                edge_shuffle_seed=int(spec["seed"]),
            )
            _, e2e_sh, succ_agg_sh, e2e_agg_sh = eval_p3._score_system(preds_sh, ds, failed_rows)
            all_preds[sh_id] = preds_sh
            all_e2e_rows[sh_id] = e2e_sh
            summary[sh_id] = {
                "succeeded": succ_agg_sh,
                "end_to_end": e2e_agg_sh,
                "anchor_retention": round(_anchor_retention(preds_sh, ds.records), 6),
            }

    typed_ids = [
        k
        for k in (
            "compact_typed_s42_cpu_v2",
            "compact_typed_s1337_v2",
            "compact_typed_s2025_v2",
        )
        if k in summary
    ]
    multiseed_stats: dict[str, dict[str, float]] = {}
    for metric in ("hit@1", "hit@5", "hit@10", "mrr", "ndcg@10"):
        vals = [float(summary[k]["end_to_end"][metric]) for k in typed_ids]
        if vals:
            multiseed_stats[metric] = {
                "mean": round(float(np.mean(vals)), 4),
                "std": round(float(np.std(vals, ddof=1 if len(vals) > 1 else 0)), 4),
                "min": round(float(np.min(vals)), 4),
                "max": round(float(np.max(vals)), 4),
            }

    def _ci(a: str, b: str, metric: str = "ndcg@10") -> dict[str, Any] | None:
        if a not in all_e2e_rows or b not in all_e2e_rows:
            return None
        return paired_cluster_bootstrap_ci(
            all_e2e_rows[a],
            all_e2e_rows[b],
            cluster_by_id,
            metric,
            n_resamples=2000,
            seed=42,
        )

    comparisons = {
        "s42_cpu_v2_vs_lgb_tuned": _ci("compact_typed_s42_cpu_v2", "lgb_tuned"),
        "s42_cpu_v2_vs_mlp_control": _ci("compact_typed_s42_cpu_v2", "mlp_control"),
        "s42_cpu_v2_vs_c1": _ci("compact_typed_s42_cpu_v2", "graph_assisted_c1"),
        "s42_cpu_v2_vs_homogenized_v2": _ci(
            "compact_typed_s42_cpu_v2", "compact_homogenized_s42_v2"
        ),
        "s42_cpu_v2_vs_edge_shuffled_v2_real_test": _ci(
            "compact_typed_s42_cpu_v2", "compact_edge_shuffled_s42_v2"
        ),
        "s42_cpu_v2_vs_edge_shuffled_v2_shuffled_test": _ci(
            "compact_typed_s42_cpu_v2", "compact_edge_shuffled_s42_v2_shuffled_test"
        ),
        "s1337_v2_vs_lgb_tuned": _ci("compact_typed_s1337_v2", "lgb_tuned"),
        "s2025_v2_vs_lgb_tuned": _ci("compact_typed_s2025_v2", "lgb_tuned"),
        "v1_full_vs_lgb_tuned": _ci("compact_typed_s42_full_v1", "lgb_tuned"),
        "v1_full_vs_mlp_control": _ci("compact_typed_s42_full_v1", "mlp_control"),
        "v1_full_vs_c1": _ci("compact_typed_s42_full_v1", "graph_assisted_c1"),
        "v1_full_vs_homogenized_infer": _ci(
            "compact_typed_s42_full_v1", "compact_v1_homogenized_infer"
        ),
        "v1_full_vs_edge_shuffled_infer": _ci(
            "compact_typed_s42_full_v1", "compact_v1_edge_shuffled_infer"
        ),
        "v1_full_vs_drop_edges_infer": _ci(
            "compact_typed_s42_full_v1", "compact_v1_drop_edges_infer"
        ),
        "v1_full_vs_homogenized_v2": _ci(
            "compact_typed_s42_full_v1", "compact_homogenized_s42_v2"
        ),
        "v1_full_vs_edge_shuffled_v2_real_test": _ci(
            "compact_typed_s42_full_v1", "compact_edge_shuffled_s42_v2"
        ),
        "v1_full_vs_edge_shuffled_v2_shuffled_test": _ci(
            "compact_typed_s42_full_v1", "compact_edge_shuffled_s42_v2_shuffled_test"
        ),
    }

    retrained_status = (
        "COMPLETE" if len(typed_ids) == 3 else "PENDING_GPU_TRAINING"
    )
    report = {
        "generated_at": datetime.now(tz=UTC).isoformat(),
        "test_release_sha256sums": sums_sha,
        "test_succeeded_count": len(ds.records),
        "test_failed_count": len(failed_rows),
        "test_denominator": len(ds.records) + len(failed_rows),
        "cluster_count": len(set(cluster_ids)),
        "cluster_key_source": cluster_src,
        "bootstrap_resamples": 2000,
        "retrained_v2_status": retrained_status,
        "cpu_1epoch_probe": {
            "one_epoch_s": 99.1,
            "projected_20ep_min_per_model": 33.03,
            "projected_30ep_min_per_model": 49.55,
            "threads": 8,
            "gpu_train_command": "python scripts/run_phase06_r0_r1.py --all --device cuda",
        },
        "models": summary,
        "multiseed_typed_v2_e2e": multiseed_stats,
        "paired_ndcg10_cis": comparisons,
    }
    (REPORTS_DIR / "r0_multiseed_and_controls.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )

    lines = [
        "# Phase 6 R0: Multi-Seed Gate G3 & Retrained Causal Controls",
        "",
        f"Test set: `n={len(ds.records) + len(failed_rows)}` "
        f"(`{len(ds.records)}` succeeded, `{len(failed_rows)}` failed), "
        f"`{len(set(cluster_ids))}` repo-family clusters, 2,000 paired bootstrap resamples.",
        "",
        "| Model | Hit@1 | Hit@5 | Hit@10 | MRR | nDCG@10 | Anchor Ret. |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, info in summary.items():
        e = info["end_to_end"]
        ar = info.get("anchor_retention", 1.0)
        lines.append(
            f"| `{name}` | {e['hit@1']:.4f} | {e['hit@5']:.4f} | {e['hit@10']:.4f} | "
            f"{e['mrr']:.4f} | {e['ndcg@10']:.4f} | {ar:.4f} |"
        )
    if multiseed_stats:
        lines.extend(["", "## Multi-Seed Typed Summary (CPU v2)", ""])
        for m, st in multiseed_stats.items():
            lines.append(
                f"- `{m}`: mean={st['mean']:.4f}, std={st['std']:.4f}, "
                f"range=[{st['min']:.4f}, {st['max']:.4f}]"
            )
    lines.extend(["", "## Paired nDCG@10 95% Cluster Bootstrap CIs", ""])
    for cname, ci in comparisons.items():
        if ci is None:
            continue
        lines.append(
            f"- `{cname}`: delta={ci['mean_diff']:+.4f} "
            f"[{ci['ci_low']:+.4f}, {ci['ci_high']:+.4f}]"
        )
    (REPORTS_DIR / "r0_multiseed_and_controls.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    print(f"Saved R0 report to {REPORTS_DIR}/r0_multiseed_and_controls.{{json,md}}", flush=True)


def _run_r1_fusion() -> None:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    ds_tv = _ensure_dataset()
    val_indices = ds_tv.split_indices("validation")
    val_records = [ds_tv.get_case(i) for i in val_indices]
    val_metas = [ds_tv.case_metas[i] for i in val_indices]

    gnn_dir = MODELS_V1_DIR / "compact_typed_s42_full_v1"
    cfg_raw = json.loads((gnn_dir / "gnn_config.json").read_text(encoding="utf-8"))
    prep = FeaturePreprocessor.from_dict(
        json.loads((gnn_dir / "gnn_preprocessing.json").read_text(encoding="utf-8"))
    )
    mcfg = GNNConfig(**cfg_raw["model_config"])
    with np.load(gnn_dir / "ontograph_compact.npz", allow_pickle=False) as z:
        weights_np = {k: z[k].copy() for k in z.files}
    np_gnn = build_numpy_model(mcfg, weights_np)
    lgb_booster, lgb_iter = _load_lgb(MODELS_V1_DIR / "lightgbm_lambdamart_s42_tuned")

    def _infer_np_gnn(records: list[Any]) -> list[np.ndarray]:
        out: list[np.ndarray] = []
        for rec in records:
            if rec.cand_features.shape[0] == 0:
                out.append(np.zeros(0, dtype=np.float32))
                continue

            class _SingleDS:
                def get_case(self, _i: int, r: Any = rec) -> Any:
                    return r

            bi, _ = collate_graph_batch(_SingleDS(), [0], prep)
            sc = np_gnn.forward(bi).astype(np.float32)
            out.append(sc)
        return out

    val_gnn = _infer_np_gnn(val_records)
    val_lgb = _infer_lgb_cases(lgb_booster, lgb_iter, val_records)
    val_z_gnn = [_z_norm(s) for s in val_gnn]
    val_z_lgb = [_z_norm(s) for s in val_lgb]

    sweep: list[dict[str, Any]] = []
    best_key: tuple[float, float, float] | None = None
    best_w = 1.0
    for step in range(21):
        w = round(step * 0.05, 2)
        rows = []
        for zg, zl, rec, meta in zip(val_z_gnn, val_z_lgb, val_records, val_metas, strict=True):
            fused = (w * zg + (1.0 - w) * zl).astype(np.float32)
            anc = rec.cand_features[:, SLOT_IS_DIRECT_ANCHOR]
            fused = enforce_direct_anchor_protection(fused, anc)
            gcount = int(meta.get("gold_file_count", int(np.sum(rec.cand_labels > 0))))
            ranks, in_pool = ranks_from_scores(fused, rec.cand_labels, total_gold_count=gcount)
            rows.append(
                per_case_metrics_from_ranks(
                    gold_ranks=ranks,
                    gold_count=gcount,
                    in_pool_count=in_pool,
                    in_proj_count=int(meta.get("c1_in_proj", in_pool)),
                )
            )
        agg = aggregate_case_metrics(rows, failed_count=0)
        rec_s = {
            "w_gnn": w,
            "w_lgb": round(1.0 - w, 2),
            "val_ndcg@10": agg["ndcg@10"],
            "val_mrr": agg["mrr"],
            "val_hit@1": agg["hit@1"],
            "val_hit@5": agg["hit@5"],
            "val_hit@10": agg["hit@10"],
        }
        sweep.append(rec_s)
        key = (float(agg["ndcg@10"]), float(agg["mrr"]), float(agg["hit@1"]))
        if best_key is None or key > best_key:
            best_key = key
            best_w = w

    print(f"R1 validation sweep best w_gnn={best_w:.2f} key={best_key}", flush=True)

    pq_meta, cluster_src = _safe_load_parquet_metadata()
    ds_test, failed_rows = eval_p3._load_test_dataset(pq_meta=pq_meta)
    cluster_by_id_t = {
        str(m["instance_id"]): str(m["repo_family_id"]) for m in ds_test.case_metas
    }
    for fr in failed_rows:
        cluster_by_id_t[str(fr["instance_id"])] = str(fr["repo_family_id"])
    cluster_ids = list(cluster_by_id_t.values())

    t_gnn = _infer_np_gnn(ds_test.records)
    t_lgb = _infer_lgb_cases(lgb_booster, lgb_iter, ds_test.records)
    t_fused: list[np.ndarray] = []
    for sg, sl, rec in zip(t_gnn, t_lgb, ds_test.records, strict=True):
        fsc = (best_w * _z_norm(sg) + (1.0 - best_w) * _z_norm(sl)).astype(np.float32)
        anc = rec.cand_features[:, SLOT_IS_DIRECT_ANCHOR]
        t_fused.append(enforce_direct_anchor_protection(fsc, anc))

    p_gnn_s, p_gnn_e, gnn_s_agg, gnn_e_agg = eval_p3._score_system(t_gnn, ds_test, failed_rows)
    p_lgb_s, p_lgb_e, lgb_s_agg, lgb_e_agg = eval_p3._score_system(t_lgb, ds_test, failed_rows)
    p_fus_s, p_fus_e, fus_s_agg, fus_e_agg = eval_p3._score_system(t_fused, ds_test, failed_rows)

    ci_vs_gnn = paired_cluster_bootstrap_ci(
        p_fus_e,
        p_gnn_e,
        cluster_by_id_t,
        "ndcg@10",
        n_resamples=2000,
        seed=42,
    )
    ci_vs_lgb = paired_cluster_bootstrap_ci(
        p_fus_e,
        p_lgb_e,
        cluster_by_id_t,
        "ndcg@10",
        n_resamples=2000,
        seed=42,
    )
    anc_ret = _anchor_retention(t_fused, ds_test.records)
    promote = (
        float(ci_vs_gnn["ci_low"]) > 0.0
        and float(ci_vs_lgb["ci_low"]) > 0.0
        and anc_ret >= 1.0 - 1e-9
    )

    slices_fus = compute_slice_metrics(p_fus_s, ds_test.case_metas)
    slices_gnn = compute_slice_metrics(p_gnn_s, ds_test.case_metas)
    slices_lgb = compute_slice_metrics(p_lgb_s, ds_test.case_metas)

    out_obj = {
        "generated_at": datetime.now(tz=UTC).isoformat(),
        "selected_w_gnn": best_w,
        "selected_w_lgb": round(1.0 - best_w, 2),
        "cluster_count": len(set(cluster_ids)),
        "cluster_key_source": cluster_src,
        "validation_sweep": sweep,
        "test_end_to_end": {
            "compact_gnn_numpy": gnn_e_agg,
            "lgb_tuned": lgb_e_agg,
            "fused": fus_e_agg,
        },
        "test_succeeded": {
            "compact_gnn_numpy": gnn_s_agg,
            "lgb_tuned": lgb_s_agg,
            "fused": fus_s_agg,
        },
        "direct_anchor_retention_fused": round(anc_ret, 6),
        "paired_ndcg10_ci_vs_compact_gnn": ci_vs_gnn,
        "paired_ndcg10_ci_vs_lgb_tuned": ci_vs_lgb,
        "promote_to_production_default": promote,
        "slices": {
            "fused": slices_fus,
            "compact_gnn_numpy": slices_gnn,
            "lgb_tuned": slices_lgb,
        },
    }
    (REPORTS_DIR / "r1_gnn_lgb_fusion.json").write_text(
        json.dumps(out_obj, indent=2), encoding="utf-8"
    )
    md = [
        "# Phase 6 R1: Rank-Fused `compact_gnn + lgb_tuned` Ablation",
        "",
        f"Validation-selected weight (`n={len(val_records)}`): "
        f"`w_gnn={best_w:.2f}`, `w_lgb={1.0 - best_w:.2f}`.",
        "",
        "| System (Test E2E, n=1,892) | Hit@1 | Hit@5 | Hit@10 | MRR | nDCG@10 |",
        "|---|---:|---:|---:|---:|---:|",
        f"| `compact_gnn` (NumPy) | {gnn_e_agg['hit@1']:.4f} | {gnn_e_agg['hit@5']:.4f} | "
        f"{gnn_e_agg['hit@10']:.4f} | {gnn_e_agg['mrr']:.4f} | {gnn_e_agg['ndcg@10']:.4f} |",
        f"| `lgb_tuned` | {lgb_e_agg['hit@1']:.4f} | {lgb_e_agg['hit@5']:.4f} | "
        f"{lgb_e_agg['hit@10']:.4f} | {lgb_e_agg['mrr']:.4f} | {lgb_e_agg['ndcg@10']:.4f} |",
        f"| `fused` | {fus_e_agg['hit@1']:.4f} | {fus_e_agg['hit@5']:.4f} | "
        f"{fus_e_agg['hit@10']:.4f} | {fus_e_agg['mrr']:.4f} | {fus_e_agg['ndcg@10']:.4f} |",
        "",
        f"- Direct anchor retention (fused): `{anc_ret:.4f}`",
        f"- Paired nDCG@10 vs `compact_gnn`: `{ci_vs_gnn['mean_diff']:+.4f}` "
        f"`[{ci_vs_gnn['ci_low']:+.4f}, {ci_vs_gnn['ci_high']:+.4f}]`",
        f"- Paired nDCG@10 vs `lgb_tuned`: `{ci_vs_lgb['mean_diff']:+.4f}` "
        f"`[{ci_vs_lgb['ci_low']:+.4f}, {ci_vs_lgb['ci_high']:+.4f}]`",
        f"- Promote to production default: **`{promote}`**",
    ]
    (REPORTS_DIR / "r1_gnn_lgb_fusion.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"R1 complete: promote={promote} vs_gnn={ci_vs_gnn} vs_lgb={ci_vs_lgb}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe-only", action="store_true")
    parser.add_argument("--train", action="store_true")
    parser.add_argument("--eval-r0", action="store_true")
    parser.add_argument("--run-r1", action="store_true")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    args = parser.parse_args()
    if args.probe_only:
        _probe_one_epoch()
        return
    if args.all or args.train:
        _train_all_v2(device=args.device)
    if args.all or args.eval_r0:
        _eval_r0()
    if args.all or args.run_r1:
        _run_r1_fusion()


if __name__ == "__main__":
    main()
