"""Safe deployment exporter & CPU reload equivalence verification for trained GNN models."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.training.batching import batch_inputs_to_torch, collate_graph_batch
from ontograph.training.checkpoints import save_deployment_weights_safe
from ontograph.training.dataset import PackedGraphDataset
from ontograph.training.features import FeaturePreprocessor
from ontograph.training.gnn import GNNConfig, build_model, count_parameters
from ontograph.training.metrics import compute_slice_metrics
from ontograph.training.schema import full_feature_schema_payload, sha256_file
from ontograph.training.trainer import TrainConfig, evaluate_model


def export_gnn_bundle(
    train_result: Mapping[str, Any],
    dataset: PackedGraphDataset,
    out_dir: Path,
    *,
    stem: str | None = None,
    verify_cpu_reload: bool = True,
    verify_cases: int = 16,
    atol: float = 1e-5,
) -> dict[str, Any]:
    """Export safe pickle-free GNN deployment artifacts + complete provenance manifest."""
    import torch

    out_dir.mkdir(parents=True, exist_ok=True)
    model = train_result["model"]
    model_cfg: GNNConfig = train_result["model_config"]
    train_cfg: TrainConfig = train_result["train_config"]
    prep: FeaturePreprocessor = train_result["preprocessor"]
    param_info = count_parameters(model)

    weight_stem = stem or (
        "ontograph_gnn_1m" if model_cfg.variant == "primary" else f"ontograph_{model_cfg.variant}"
    )
    weight_info = save_deployment_weights_safe(model.state_dict(), out_dir, stem=weight_stem)

    # Full validation evaluation (including graph-disabled diagnostic + slices) on CPU/device.
    val_indices = dataset.split_indices("validation")
    device = next(model.parameters()).device
    val_eval = evaluate_model(model, dataset, prep, val_indices, device=device, train_cfg=train_cfg)
    slices = compute_slice_metrics(val_eval["per_case"], val_eval["case_metas"])

    cfg_path = out_dir / "gnn_config.json"
    schema_path = out_dir / "gnn_feature_schema.json"
    prep_path = out_dir / "gnn_preprocessing.json"
    metrics_path = out_dir / "gnn_validation_metrics.json"
    history_path = out_dir / "gnn_training_history.json"
    manifest_path = out_dir / "gnn_model_manifest.json"

    cfg_path.write_text(
        json.dumps(
            {"model_config": model_cfg.to_dict(), "train_config": train_cfg.to_dict()},
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    schema_path.write_text(
        json.dumps(full_feature_schema_payload(), indent=2, sort_keys=True), encoding="utf-8"
    )
    prep_path.write_text(json.dumps(prep.to_dict(), indent=2, sort_keys=True), encoding="utf-8")
    metrics_path.write_text(
        json.dumps(
            {
                "val_loss": val_eval["val_loss"],
                "val_succeeded": val_eval["val_succeeded"],
                "val_end_to_end": val_eval["val_end_to_end"],
                "ms_per_case": val_eval["ms_per_case"],
                "slices": slices,
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    history_path.write_text(json.dumps(train_result["history"], indent=2), encoding="utf-8")

    reload_check: dict[str, Any] = {"verified": False}
    if verify_cpu_reload and val_indices:
        check_idx = val_indices[: min(verify_cases, len(val_indices))]
        reload_check = verify_gnn_reload_equivalence(
            model,
            model_cfg,
            out_dir / str(weight_info["npz_file"]),
            dataset,
            prep,
            check_idx,
            atol=atol,
        )

    files = [cfg_path, schema_path, prep_path, metrics_path, history_path]
    file_hashes = {p.name: sha256_file(p) for p in files}
    file_hashes[str(weight_info["npz_file"])] = str(weight_info["npz_sha256"])
    if weight_info.get("safetensors_file"):
        file_hashes[str(weight_info["safetensors_file"])] = str(weight_info["safetensors_sha256"])

    manifest = {
        "model_architecture": (
            "FeatureOnlyMLPReranker" if model_cfg.variant == "mlp_control" else "RelGATv2Reranker"
        ),
        "model_variant": model_cfg.variant,
        "parameter_count": param_info["trainable_total"],
        "parameter_breakdown": param_info["by_module"],
        "input_feature_dim": model_cfg.input_dim,
        "hidden_dim": model_cfg.hidden_dim,
        "num_layers": model_cfg.num_layers,
        "num_heads": model_cfg.num_heads,
        "num_relations": model_cfg.num_relations,
        "num_node_kinds": model_cfg.num_node_kinds,
        "preprocessing_mode": prep.mode,
        "preprocessing_digest": prep.digest(),
        "baseline_and_residual_policy": {
            "base_score": "2.0*is_direct_anchor + 1.0/(1.0 + 0.1*c1_rank)",
            "formula": "base_score + eta * sigmoid(gate) * tanh(delta)",
            "max_residual": model_cfg.max_residual,
            "anchor_safe_max_residual": model_cfg.anchor_safe_max_residual,
            "protect_direct_anchors": model_cfg.protect_direct_anchors,
        },
        "schema_digest": dataset.manifest["schema_digest"],
        "ontology_schema_hash": dataset.manifest["ontology_schema_hash"],
        "dataset_digest": dataset.dataset_digest,
        "training_code_commit": train_result["code_revision"],
        "seed": train_cfg.seed,
        "best_epoch": int(train_result["best_epoch"]),
        "best_metrics": train_result["best_metrics"],
        "val_end_to_end": val_eval["val_end_to_end"],
        "cpu_reload_check": reload_check,
        "weights_npz_size_bytes": int(weight_info["npz_size_bytes"]),
        "safetensors_exported": bool(weight_info.get("safetensors_file")),
        "torch_version": torch.__version__,
        "files": file_hashes,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return manifest


def verify_gnn_reload_equivalence(
    orig_model: Any,
    model_cfg: GNNConfig,
    weights_npz_path: Path,
    dataset: PackedGraphDataset,
    prep: FeaturePreprocessor,
    case_indices: list[int],
    *,
    atol: float = 1e-5,
) -> dict[str, Any]:
    """Reload pickle-free `.npz` weights into a fresh CPU model and verify numerical parity."""
    import torch

    cpu = torch.device("cpu")
    orig_cpu = build_model(model_cfg).to(cpu)
    orig_cpu.load_state_dict({k: v.detach().cpu() for k, v in orig_model.state_dict().items()})
    orig_cpu.eval()

    reloaded = build_model(model_cfg).to(cpu)
    with np.load(weights_npz_path, allow_pickle=False) as z:
        sd = {k: torch.from_numpy(z[k].copy()) for k in z.files}
    reloaded.load_state_dict(sd, strict=True)
    reloaded.eval()

    b_in, _ = collate_graph_batch(dataset, case_indices, prep)
    t_in = batch_inputs_to_torch(b_in, cpu)
    with torch.no_grad():
        s1 = orig_cpu(t_in).numpy()
        s2 = reloaded(t_in).numpy()
    max_diff = float(np.max(np.abs(s1 - s2))) if s1.size > 0 else 0.0
    if max_diff > atol:
        raise AssertionError(f"GNN CPU reload mismatch: max_abs_diff={max_diff} > {atol}")
    return {
        "verified": True,
        "cases_checked": len(case_indices),
        "candidates_checked": int(s1.size),
        "max_abs_diff": max_diff,
        "atol": atol,
    }
