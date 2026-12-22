"""PyTorch & LightGBM integration tests (executed when optional ML deps are installed)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from tests.phase03.test_training_core import _make_synthetic_case, _write_mini_release

from ontograph.training.batching import (
    batch_inputs_to_torch,
    batch_labels_to_torch,
    collate_graph_batch,
)
from ontograph.training.checkpoints import (
    CheckpointMismatchError,
    load_checkpoint_verified,
)
from ontograph.training.dataset import PackedGraphDataset, build_packed_cache
from ontograph.training.export import export_gnn_bundle
from ontograph.training.gnn import (
    build_model,
    compact_gnn_config,
    count_parameters,
    mlp_control_config,
    primary_gnn_config,
)
from ontograph.training.lightgbm_ranker import export_lightgbm_bundle, train_lightgbm_ranker
from ontograph.training.losses import compute_ranking_loss
from ontograph.training.trainer import TrainConfig, fit_train_preprocessor, train_gnn_experiment


def _build_demo_dataset(tmp_path: Path) -> PackedGraphDataset:
    rel = tmp_path / "rel"
    tr = [
        (
            f"t{i}",
            *_make_synthetic_case(
                instance_id=f"t{i}",
                split="train",
                n_cands=6 + (i % 3),
                n_ctx=2,
                zero_edges=(i == 0),
                zero_pos=(i == 1),
                gold_indices=(1, 2) if i % 2 == 0 else (2,),
                canonical_repo=f"o{i}/r{i}",
                seed=10 + i,
            ),
        )
        for i in range(6)
    ]
    va = [
        (
            f"v{i}",
            *_make_synthetic_case(
                instance_id=f"v{i}",
                split="validation",
                n_cands=6,
                n_ctx=2,
                gold_indices=(1,),
                canonical_repo=f"vo{i}/vr{i}",
                seed=50 + i,
            ),
        )
        for i in range(3)
    ]
    _write_mini_release(
        rel,
        train_cases=tr,
        val_cases=va,
        val_failures=[{"instance_id": "v_fail", "split": "validation"}],
    )
    cache_dir = tmp_path / "cache"
    build_packed_cache(rel, cache_dir, verify_checksums=True)
    return PackedGraphDataset(cache_dir)


def test_parameter_budgets_and_gnn_invariants(tmp_path: Path) -> None:
    torch = pytest.importorskip("torch")
    ds = _build_demo_dataset(tmp_path)
    prep = fit_train_preprocessor(ds, "standardize")

    c_info = count_parameters(build_model(compact_gnn_config()))
    p_info = count_parameters(build_model(primary_gnn_config()))
    m_info = count_parameters(build_model(mlp_control_config()))

    assert 100_000 <= c_info["trainable_total"] <= 160_000, c_info
    assert 900_000 <= p_info["trainable_total"] <= 1_100_000, p_info
    assert m_info["trainable_total"] > 50_000

    # Forward + backward + finite nonzero gradients (including zero-edge & zero-pos cases!).
    cfg = compact_gnn_config()
    model = build_model(cfg)
    model.train()
    b_in, b_lb = collate_graph_batch(ds, ds.split_indices("train"), prep)
    t_in = batch_inputs_to_torch(b_in, torch.device("cpu"))
    t_lb = batch_labels_to_torch(b_lb, torch.device("cpu"))
    scores = model(t_in)
    assert scores.shape == (b_in.cand_features.shape[0],)
    assert torch.isfinite(scores).all()

    loss, stats = compute_ranking_loss(
        scores, t_lb["cand_labels"], t_lb["cand_offsets"], t_in["cand_base_scores"]
    )
    assert stats["num_zero_pos_queries"] == 1
    assert stats["num_valid_queries"] == 5
    assert torch.isfinite(loss)
    loss.backward()
    grads = [p.grad.norm().item() for p in model.parameters() if p.grad is not None]
    assert grads and all(np.isfinite(g) for g in grads) and max(grads) > 0.0

    # Graph-disabled ablation equals exact baseline + non-graph head.
    model.eval()
    with torch.no_grad():
        s_on = model(t_in, disable_graph=False)
        s_off = model(t_in, disable_graph=True)
    assert s_on.shape == s_off.shape and torch.isfinite(s_off).all()

    # Zero-pos-only loss stays finite with zero NaN.
    zp_in, zp_lb = collate_graph_batch(ds, [1], prep)
    zp_sc = model(batch_inputs_to_torch(zp_in, torch.device("cpu")))
    zp_loss, zp_stats = compute_ranking_loss(
        zp_sc,
        batch_labels_to_torch(zp_lb, torch.device("cpu"))["cand_labels"],
        batch_labels_to_torch(zp_lb, torch.device("cpu"))["cand_offsets"],
    )
    assert torch.isfinite(zp_loss) and zp_stats["num_valid_queries"] == 0


def test_node_permutation_consistency(tmp_path: Path) -> None:
    torch = pytest.importorskip("torch")
    ds = _build_demo_dataset(tmp_path)
    prep = fit_train_preprocessor(ds, "standardize")
    cfg = compact_gnn_config()
    model = build_model(cfg)
    model.eval()

    # Permute non-candidate / all graph nodes of case 0 (keeping candidate order identical).
    case = ds.get_case(2)  # has edges
    m = case.node_kinds.shape[0]
    perm = np.array(list(reversed(range(m))), dtype=np.int64)
    inv_perm = np.argsort(perm)

    class _SingleDS:
        def __init__(self, c: object) -> None:
            self._c = c

        def get_case(self, _i: int) -> object:
            return self._c

    from ontograph.training.dataset import CaseRecord

    p_c2n = np.where(case.cand_to_node >= 0, inv_perm[np.maximum(case.cand_to_node, 0)], -1).astype(
        np.int32
    )
    perm_case = CaseRecord(
        instance_id=case.instance_id,
        split=case.split,
        cand_features=case.cand_features,
        cand_file_ids=case.cand_file_ids,
        cand_to_node=p_c2n,
        cand_labels=case.cand_labels,
        node_kinds=case.node_kinds[perm],
        node_file_mask=case.node_file_mask[perm],
        node_to_cand=case.node_to_cand[perm],
        node_labels=case.node_labels[perm],
        edge_src=inv_perm[case.edge_src].astype(np.int32),
        edge_dst=inv_perm[case.edge_dst].astype(np.int32),
        edge_rel=case.edge_rel,
        edge_conf=case.edge_conf,
    )
    b1, _ = collate_graph_batch(_SingleDS(case), [0], prep)
    b2, _ = collate_graph_batch(_SingleDS(perm_case), [0], prep)
    with torch.no_grad():
        s1 = model(batch_inputs_to_torch(b1, torch.device("cpu"))).numpy()
        s2 = model(batch_inputs_to_torch(b2, torch.device("cpu"))).numpy()
    assert np.allclose(s1, s2, atol=1e-5, rtol=1e-5)


def test_training_resume_and_safe_export(tmp_path: Path) -> None:
    pytest.importorskip("torch")
    ds = _build_demo_dataset(tmp_path)
    cfg = compact_gnn_config()
    ckpt_dir = tmp_path / "ckpts"

    tcfg_1 = TrainConfig(
        experiment_id="smoke_resume",
        epochs=2,
        max_graphs_per_batch=3,
        use_amp_fp16=False,
        device="cpu",
        seed=42,
    )
    res1 = train_gnn_experiment(ds, cfg, tcfg_1, checkpoint_dir=ckpt_dir, resume=False)
    assert len(res1["history"]) == 2
    assert (ckpt_dir / "last_checkpoint.pt").is_file()
    assert (ckpt_dir / "best_checkpoint.pt").is_file()

    # Mismatched hash must fail loudly.
    with pytest.raises(CheckpointMismatchError):
        load_checkpoint_verified(
            ckpt_dir / "last_checkpoint.pt",
            expected_hashes={"schema_digest": "wrong_hash"},
        )

    # Resume to epoch 3 appends cleanly without restarting from 0.
    tcfg_2 = TrainConfig(
        experiment_id="smoke_resume",
        epochs=3,
        max_graphs_per_batch=3,
        use_amp_fp16=False,
        device="cpu",
        seed=42,
    )
    res2 = train_gnn_experiment(ds, cfg, tcfg_2, checkpoint_dir=ckpt_dir, resume=True)
    assert len(res2["history"]) == 3
    assert res2["history"][-1]["epoch"] == 2

    # Export safe pickle-free deployment bundle + CPU reload equivalence.
    export_dir = tmp_path / "export_gnn"
    manifest = export_gnn_bundle(res2, ds, export_dir, verify_cpu_reload=True, atol=1e-5)
    assert manifest["cpu_reload_check"]["verified"] is True
    assert manifest["parameter_count"] == count_parameters(res2["model"])["trainable_total"]
    assert (export_dir / "gnn_model_manifest.json").is_file()
    assert (export_dir / "gnn_preprocessing.json").is_file()


def test_lightgbm_train_export_and_reload(tmp_path: Path) -> None:
    pytest.importorskip("lightgbm")
    ds = _build_demo_dataset(tmp_path)
    res = train_lightgbm_ranker(
        ds,
        params={"min_data_in_leaf": 2, "num_leaves": 7, "n_jobs": 1},
        smoke_test=True,
    )
    assert res["best_iteration"] >= 1
    assert res["val_end_to_end_metrics"]["denominator"] == 4  # 3 val ok + 1 failed
    assert res["val_succeeded_metrics"]["denominator"] == 3
    out_dir = tmp_path / "export_lgb"
    manifest = export_lightgbm_bundle(res, ds, out_dir)
    assert manifest["reload_verified"] is True
    assert (out_dir / "lightgbm_model.txt").is_file()
    assert (out_dir / "lightgbm_model_manifest.json").is_file()
