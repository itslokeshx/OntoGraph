"""Resumable PyTorch trainer for Rel-GATv2 (compact/primary) and MLP control with T4 AMP."""

from __future__ import annotations

import json
import math
import random
import time
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.training.batching import (
    RelationMode,
    batch_inputs_to_torch,
    batch_labels_to_torch,
    collate_graph_batch,
    make_budgeted_batches,
)
from ontograph.training.checkpoints import (
    capture_rng_state,
    load_checkpoint_verified,
    restore_rng_state,
    save_checkpoint_atomic,
)
from ontograph.training.dataset import PackedGraphDataset
from ontograph.training.features import FeaturePreprocessor, PreprocessMode
from ontograph.training.gnn import GNNConfig, build_model, count_parameters
from ontograph.training.losses import compute_ranking_loss
from ontograph.training.metrics import (
    compute_selection_key,
    score_predictions_by_case,
)
from ontograph.training.schema import get_git_head_sha


@dataclass(frozen=True)
class TrainConfig:
    """Training hyperparameters and runtime safety settings."""

    experiment_id: str = "gnn_primary_s42"
    seed: int = 42
    epochs: int = 50
    early_stopping_patience: int = 8
    learning_rate: float = 1e-3
    weight_decay: float = 1e-4
    warmup_epochs: int = 2
    gradient_clip_norm: float = 1.0
    max_graphs_per_batch: int = 32
    max_nodes_per_batch: int = 12288
    max_edges_per_batch: int = 98304
    gradient_accumulation_steps: int = 1
    use_amp_fp16: bool = True
    preprocess_mode: PreprocessMode = "standardize"
    relation_mode: RelationMode = "typed"
    use_edge_conf: bool = True
    shuffle_edges: bool = False
    w_listwise: float = 1.0
    w_pairwise: float = 0.2
    w_residual_reg: float = 0.005
    w_no_answer: float = 0.0
    pairwise_margin: float = 0.2
    top_k_hard_negatives: int = 16
    checkpoint_every_steps: int = 0
    max_steps_per_epoch: int = 0  # 0 = full epoch; >0 for smoke test
    device: str = "auto"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def seed_everything(seed: int) -> None:
    """Seed Python, NumPy, and PyTorch deterministically."""
    import torch

    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def resolve_device(requested: str = "auto") -> Any:
    """Select CUDA if available on 'auto', else CPU."""
    import torch

    if requested == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if requested == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA requested but not available on this runtime")
    return torch.device(requested)


def _cosine_lr(
    base_lr: float,
    epoch: int,
    total_epochs: int,
    warmup_epochs: int,
) -> float:
    if warmup_epochs > 0 and epoch < warmup_epochs:
        return base_lr * float(epoch + 1) / float(warmup_epochs)
    if total_epochs <= warmup_epochs:
        return base_lr
    progress = float(epoch - warmup_epochs) / float(max(1, total_epochs - warmup_epochs))
    return base_lr * 0.5 * (1.0 + math.cos(math.pi * min(1.0, progress)))


def fit_train_preprocessor(
    dataset: PackedGraphDataset,
    mode: PreprocessMode,
) -> FeaturePreprocessor:
    """Fit FeaturePreprocessor strictly on train split candidate rows."""
    tr_idx = dataset.split_indices("train")
    x_tr, _, _, _ = dataset.flat_candidate_matrix(tr_idx, drop_zero_positive=False)
    return FeaturePreprocessor.fit(x_tr, mode=mode, fit_split="train")


def evaluate_model(
    model: Any,
    dataset: PackedGraphDataset,
    preprocessor: FeaturePreprocessor,
    indices: list[int],
    *,
    device: Any,
    train_cfg: TrainConfig,
    disable_graph: bool = False,
) -> dict[str, Any]:
    """Deterministic validation pass returning loss, per-case scores, and aggregates."""
    import torch

    model.eval()
    batches = make_budgeted_batches(
        indices,
        dataset.cand_counts,
        dataset.node_counts,
        dataset.edge_counts,
        max_graphs=train_cfg.max_graphs_per_batch,
        max_nodes=train_cfg.max_nodes_per_batch,
        max_edges=train_cfg.max_edges_per_batch,
        shuffle=False,
    )
    preds_by_idx: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    loss_weighted_sum = 0.0
    valid_q_total = 0.0
    zero_q_total = 0.0
    t0 = time.perf_counter()

    with torch.no_grad():
        for b_idx in batches:
            b_in, b_lb = collate_graph_batch(
                dataset,
                b_idx,
                preprocessor,
                relation_mode=train_cfg.relation_mode,
                use_edge_conf=train_cfg.use_edge_conf,
                shuffle_edges=train_cfg.shuffle_edges,
                edge_shuffle_seed=train_cfg.seed,
            )
            t_in = batch_inputs_to_torch(b_in, device)
            t_lb = batch_labels_to_torch(b_lb, device)
            scores = model(t_in, disable_graph=disable_graph)
            loss, stats = compute_ranking_loss(
                scores,
                t_lb["cand_labels"],
                t_lb["cand_offsets"],
                t_in["cand_base_scores"],
                sample_weights=t_lb["sample_weights"],
                w_listwise=train_cfg.w_listwise,
                w_pairwise=train_cfg.w_pairwise,
                w_residual_reg=train_cfg.w_residual_reg,
                w_no_answer=train_cfg.w_no_answer,
                pairwise_margin=train_cfg.pairwise_margin,
                top_k_hard_negatives=train_cfg.top_k_hard_negatives,
            )
            _ = loss
            vq = stats["num_valid_queries"]
            loss_weighted_sum += stats["total_loss"] * vq
            valid_q_total += vq
            zero_q_total += stats["num_zero_pos_queries"]

            s_cpu = scores.detach().float().cpu().numpy()
            y_cpu = b_lb.cand_labels.astype(np.int8)
            offsets = b_lb.cand_offsets
            for pos, c_idx in enumerate(b_idx):
                c0, c1 = int(offsets[pos]), int(offsets[pos + 1])
                preds_by_idx[c_idx] = (s_cpu[c0:c1], y_cpu[c0:c1])

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    ordered_p = [preds_by_idx[i][0] for i in indices]
    ordered_y = [preds_by_idx[i][1] for i in indices]
    ordered_m = [dataset.case_metas[i] for i in indices]
    failed_val = dataset.failed_by_split.get("validation", [])
    per_case, succ_agg, e2e_agg = score_predictions_by_case(
        ordered_p, ordered_y, ordered_m, failed_cases=failed_val
    )
    mean_loss = (loss_weighted_sum / valid_q_total) if valid_q_total > 0.0 else 0.0
    return {
        "val_loss": round(mean_loss, 6),
        "val_succeeded": succ_agg,
        "val_end_to_end": e2e_agg,
        "per_case": per_case,
        "scores_by_case": ordered_p,
        "labels_by_case": ordered_y,
        "case_metas": ordered_m,
        "num_valid_queries": int(valid_q_total),
        "num_zero_pos_queries": int(zero_q_total),
        "elapsed_ms": round(elapsed_ms, 2),
        "ms_per_case": round(elapsed_ms / max(1, len(indices)), 4),
    }


def train_gnn_experiment(
    dataset: PackedGraphDataset,
    model_cfg: GNNConfig,
    train_cfg: TrainConfig,
    *,
    checkpoint_dir: Path,
    local_temp_dir: Path | None = None,
    resume: bool = False,
    preprocessor: FeaturePreprocessor | None = None,
    sample_weights: Mapping[int, float] | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Train Rel-GATv2 or MLP control with atomic checkpointing, AMP safety, and OOM retry."""
    import torch

    device = resolve_device(train_cfg.device)
    amp_enabled = bool(train_cfg.use_amp_fp16 and device.type == "cuda")
    seed_everything(train_cfg.seed)

    prep = preprocessor or fit_train_preprocessor(dataset, train_cfg.preprocess_mode)
    prep_digest = prep.digest()
    model = build_model(model_cfg).to(device)
    param_info = count_parameters(model)

    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=train_cfg.learning_rate,
        weight_decay=train_cfg.weight_decay,
    )
    scaler = torch.amp.GradScaler("cuda", enabled=amp_enabled)

    last_ckpt_path = checkpoint_dir / "last_checkpoint.pt"
    best_ckpt_path = checkpoint_dir / "best_checkpoint.pt"
    expected_hashes = {
        "dataset_digest": dataset.dataset_digest,
        "schema_digest": str(dataset.manifest["schema_digest"]),
        "ontology_schema_hash": str(dataset.manifest["ontology_schema_hash"]),
        "preprocessing_digest": prep_digest,
        "model_variant": model_cfg.variant,
    }
    code_rev = get_git_head_sha(repo_root)

    start_epoch = 0
    global_step = 0
    best_key: tuple[float, ...] | None = None
    best_epoch = -1
    best_metrics: dict[str, Any] = {}
    epochs_no_improve = 0
    history: list[dict[str, Any]] = []

    if resume and last_ckpt_path.is_file():
        ckpt = load_checkpoint_verified(last_ckpt_path, expected_hashes=expected_hashes)
        model.load_state_dict(ckpt["model_state"])
        optimizer.load_state_dict(ckpt["optimizer_state"])
        if amp_enabled and "scaler_state" in ckpt and ckpt["scaler_state"] is not None:
            scaler.load_state_dict(ckpt["scaler_state"])
        start_epoch = int(ckpt["epoch"]) + 1
        global_step = int(ckpt["global_step"])
        best_key = tuple(float(v) for v in ckpt["best_key"]) if ckpt.get("best_key") else None
        best_epoch = int(ckpt.get("best_epoch", -1))
        best_metrics = dict(ckpt.get("best_metrics", {}))
        epochs_no_improve = int(ckpt.get("epochs_no_improve", 0))
        history = list(ckpt.get("history", []))
        restore_rng_state(ckpt.get("rng_state"))

    train_indices = dataset.split_indices("train")
    val_indices = dataset.split_indices("validation")
    cur_max_graphs = train_cfg.max_graphs_per_batch
    cur_max_nodes = train_cfg.max_nodes_per_batch
    cur_max_edges = train_cfg.max_edges_per_batch

    run_t0 = time.perf_counter()
    epoch = start_epoch
    while epoch < train_cfg.epochs:
        epoch_t0 = time.perf_counter()
        lr = _cosine_lr(train_cfg.learning_rate, epoch, train_cfg.epochs, train_cfg.warmup_epochs)
        for pg in optimizer.param_groups:
            pg["lr"] = lr

        batches = make_budgeted_batches(
            train_indices,
            dataset.cand_counts,
            dataset.node_counts,
            dataset.edge_counts,
            max_graphs=cur_max_graphs,
            max_nodes=cur_max_nodes,
            max_edges=cur_max_edges,
            shuffle=True,
            seed=train_cfg.seed + epoch * 1009,
        )
        if train_cfg.max_steps_per_epoch > 0:
            batches = batches[: train_cfg.max_steps_per_epoch]

        model.train()
        optimizer.zero_grad(set_to_none=True)
        loss_w_sum = 0.0
        valid_q_sum = 0.0
        zero_q_sum = 0.0
        cands_processed = 0
        graphs_processed = 0
        oom_triggered = False
        accum = max(1, train_cfg.gradient_accumulation_steps)

        for step_idx, b_idx in enumerate(batches, start=1):
            try:
                b_in, b_lb = collate_graph_batch(
                    dataset,
                    b_idx,
                    prep,
                    relation_mode=train_cfg.relation_mode,
                    use_edge_conf=train_cfg.use_edge_conf,
                    shuffle_edges=train_cfg.shuffle_edges,
                    edge_shuffle_seed=train_cfg.seed,
                    sample_weights=sample_weights,
                )
                t_in = batch_inputs_to_torch(b_in, device)
                t_lb = batch_labels_to_torch(b_lb, device)

                with torch.amp.autocast("cuda", dtype=torch.float16, enabled=amp_enabled):
                    scores = model(t_in)
                    loss, stats = compute_ranking_loss(
                        scores,
                        t_lb["cand_labels"],
                        t_lb["cand_offsets"],
                        t_in["cand_base_scores"],
                        sample_weights=t_lb["sample_weights"],
                        w_listwise=train_cfg.w_listwise,
                        w_pairwise=train_cfg.w_pairwise,
                        w_residual_reg=train_cfg.w_residual_reg,
                        w_no_answer=train_cfg.w_no_answer,
                        pairwise_margin=train_cfg.pairwise_margin,
                        top_k_hard_negatives=train_cfg.top_k_hard_negatives,
                    )
                if not math.isfinite(stats["total_loss"]):
                    raise FloatingPointError(
                        f"Non-finite training loss at epoch={epoch} step={step_idx}: {stats}"
                    )
                if stats["num_valid_queries"] > 0:
                    scaled_loss = loss / float(accum)
                    scaler.scale(scaled_loss).backward()
                    if (step_idx % accum == 0) or (step_idx == len(batches)):
                        scaler.unscale_(optimizer)
                        torch.nn.utils.clip_grad_norm_(
                            model.parameters(), train_cfg.gradient_clip_norm
                        )
                        scaler.step(optimizer)
                        scaler.update()
                        optimizer.zero_grad(set_to_none=True)
                        global_step += 1

                vq = stats["num_valid_queries"]
                loss_w_sum += stats["total_loss"] * vq
                valid_q_sum += vq
                zero_q_sum += stats["num_zero_pos_queries"]
                cands_processed += int(b_in.cand_features.shape[0])
                graphs_processed += int(b_in.num_graphs)

                if (
                    train_cfg.checkpoint_every_steps > 0
                    and global_step > 0
                    and global_step % train_cfg.checkpoint_every_steps == 0
                ):
                    mid_state = _build_ckpt_payload(
                        model,
                        optimizer,
                        scaler if amp_enabled else None,
                        epoch=epoch - 1,
                        global_step=global_step,
                        best_key=best_key,
                        best_epoch=best_epoch,
                        best_metrics=best_metrics,
                        epochs_no_improve=epochs_no_improve,
                        history=history,
                        model_cfg=model_cfg,
                        train_cfg=train_cfg,
                        param_count=param_info["trainable_total"],
                        expected_hashes=expected_hashes,
                        code_rev=code_rev,
                    )
                    save_checkpoint_atomic(mid_state, last_ckpt_path, temp_dir=local_temp_dir)
            except torch.cuda.OutOfMemoryError:
                optimizer.zero_grad(set_to_none=True)
                torch.cuda.empty_cache()
                if cur_max_graphs <= 1:
                    raise
                cur_max_graphs = max(1, cur_max_graphs // 2)
                cur_max_nodes = max(512, cur_max_nodes // 2)
                cur_max_edges = max(8192, cur_max_edges // 2)
                oom_triggered = True
                break

        if oom_triggered:
            # Restart current epoch cleanly with smaller budget (never skips difficult graphs!).
            continue

        train_loss = (loss_w_sum / valid_q_sum) if valid_q_sum > 0.0 else 0.0
        val_res = evaluate_model(
            model, dataset, prep, val_indices, device=device, train_cfg=train_cfg
        )
        sel_key = compute_selection_key(val_res["val_succeeded"], val_res["val_loss"])
        improved = best_key is None or sel_key > best_key
        if improved:
            best_key = sel_key
            best_epoch = epoch
            best_metrics = {
                "val_loss": val_res["val_loss"],
                "val_succeeded": val_res["val_succeeded"],
                "val_end_to_end": val_res["val_end_to_end"],
            }
            epochs_no_improve = 0
        else:
            epochs_no_improve += 1

        epoch_s = time.perf_counter() - epoch_t0
        elapsed_s = time.perf_counter() - run_t0
        epochs_done = epoch - start_epoch + 1
        epochs_left = max(0, train_cfg.epochs - epoch - 1)
        eta_s = (elapsed_s / max(1, epochs_done)) * epochs_left
        gpu_mem_mb = (
            round(torch.cuda.max_memory_allocated(device) / (1024 * 1024), 2)
            if device.type == "cuda"
            else 0.0
        )
        rec = {
            "epoch": epoch,
            "train_loss": round(train_loss, 6),
            "val_loss": val_res["val_loss"],
            "val_ndcg@10": val_res["val_succeeded"].get("ndcg@10", 0.0),
            "val_mrr": val_res["val_succeeded"].get("mrr", 0.0),
            "val_hit@1": val_res["val_succeeded"].get("hit@1", 0.0),
            "val_hit@5": val_res["val_succeeded"].get("hit@5", 0.0),
            "val_hit@10": val_res["val_succeeded"].get("hit@10", 0.0),
            "lr": round(lr, 7),
            "gpu_mem_mb": gpu_mem_mb,
            "epoch_s": round(epoch_s, 3),
            "elapsed_s": round(elapsed_s, 2),
            "eta_s": round(eta_s, 2),
            "graphs_per_s": round(graphs_processed / max(1e-6, epoch_s), 2),
            "cands_per_s": round(cands_processed / max(1e-6, epoch_s), 1),
            "num_valid_train_queries": int(valid_q_sum),
            "num_zero_pos_train_queries": int(zero_q_sum),
            "improved": improved,
            "batch_max_graphs": cur_max_graphs,
        }
        history.append(rec)

        ckpt_payload = _build_ckpt_payload(
            model,
            optimizer,
            scaler if amp_enabled else None,
            epoch=epoch,
            global_step=global_step,
            best_key=best_key,
            best_epoch=best_epoch,
            best_metrics=best_metrics,
            epochs_no_improve=epochs_no_improve,
            history=history,
            model_cfg=model_cfg,
            train_cfg=train_cfg,
            param_count=param_info["trainable_total"],
            expected_hashes=expected_hashes,
            code_rev=code_rev,
        )
        save_checkpoint_atomic(ckpt_payload, last_ckpt_path, temp_dir=local_temp_dir)
        if improved:
            save_checkpoint_atomic(ckpt_payload, best_ckpt_path, temp_dir=local_temp_dir)

        (checkpoint_dir / "training_history.json").write_text(
            json.dumps(history, indent=2), encoding="utf-8"
        )
        if epochs_no_improve >= train_cfg.early_stopping_patience:
            break
        epoch += 1

    # Reload best weights for final return value.
    if best_ckpt_path.is_file():
        best_ckpt = load_checkpoint_verified(best_ckpt_path, expected_hashes=expected_hashes)
        model.load_state_dict(best_ckpt["model_state"])

    return {
        "model": model,
        "model_config": model_cfg,
        "train_config": train_cfg,
        "preprocessor": prep,
        "parameter_info": param_info,
        "best_epoch": best_epoch,
        "best_metrics": best_metrics,
        "history": history,
        "checkpoint_dir": str(checkpoint_dir),
        "best_checkpoint_path": str(best_ckpt_path),
        "last_checkpoint_path": str(last_ckpt_path),
        "device": str(device),
        "amp_fp16": amp_enabled,
        "code_revision": code_rev,
    }


def _build_ckpt_payload(
    model: Any,
    optimizer: Any,
    scaler: Any | None,
    *,
    epoch: int,
    global_step: int,
    best_key: tuple[float, ...] | None,
    best_epoch: int,
    best_metrics: Mapping[str, Any],
    epochs_no_improve: int,
    history: list[dict[str, Any]],
    model_cfg: GNNConfig,
    train_cfg: TrainConfig,
    param_count: int,
    expected_hashes: Mapping[str, str],
    code_rev: str,
) -> dict[str, Any]:
    return {
        "model_state": {k: v.detach().cpu() for k, v in model.state_dict().items()},
        "optimizer_state": optimizer.state_dict(),
        "scaler_state": scaler.state_dict() if scaler is not None else None,
        "epoch": epoch,
        "global_step": global_step,
        "best_key": list(best_key) if best_key is not None else None,
        "best_epoch": best_epoch,
        "best_metrics": dict(best_metrics),
        "epochs_no_improve": epochs_no_improve,
        "history": list(history),
        "model_config": model_cfg.to_dict(),
        "train_config": train_cfg.to_dict(),
        "parameter_count": param_count,
        "code_revision": code_rev,
        "experiment_id": train_cfg.experiment_id,
        "rng_state": capture_rng_state(),
        **expected_hashes,
    }
