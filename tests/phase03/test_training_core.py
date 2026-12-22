"""Core (NumPy/stdlib-only) Phase 3D-3F training infrastructure regression tests."""

from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path

import numpy as np
import pytest

from ontograph.training.batching import (
    collate_graph_batch,
    make_budgeted_batches,
)
from ontograph.training.dataset import (
    PackedGraphDataset,
    build_packed_cache,
    iter_safe_tar_cases,
    safe_extract_tar,
    validate_case_arrays,
    validate_tar_member_name,
    verify_release_checksums,
)
from ontograph.training.features import (
    FeaturePreprocessor,
    compute_c1_baseline_score,
    enforce_direct_anchor_protection,
)
from ontograph.training.metrics import (
    aggregate_case_metrics,
    paired_cluster_bootstrap_ci,
    per_case_metrics_from_ranks,
    reproduce_saved_baselines,
    score_predictions_by_case,
)
from ontograph.training.schema import (
    DISABLED_FEATURE_INDICES,
    FEATURE_DIM,
    FEATURE_SCHEMA_DIGEST,
    FEATURE_SCHEMA_VERSION,
    NUM_DIRECTIONAL_RELATIONS,
    RELATION_PAIR_MAP,
    NodeKind,
    RelationFamily,
    reverse_relation_id,
    sha256_file,
    validate_split_allowed,
)


def _make_synthetic_case(
    *,
    instance_id: str = "org__repo-1",
    split: str = "train",
    n_cands: int = 5,
    n_ctx: int = 2,
    zero_edges: bool = False,
    zero_pos: bool = False,
    direct_anchor_idx: int | None = 0,
    gold_indices: tuple[int, ...] = (1,),
    canonical_repo: str = "org/repo",
    seed: int = 0,
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], dict[str, object], dict[str, object]]:
    rng = np.random.default_rng(seed)
    feats = rng.uniform(0.0, 1.0, size=(n_cands, FEATURE_DIM)).astype(np.float32)
    # Disabled slots intentionally zero.
    feats[:, list(DISABLED_FEATURE_INDICES)] = 0.0
    # Clear binary flags to valid 0/1.
    for col in (3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14, 22, 23, 29, 30, 31, 33, 34, 35, 36, 37):
        feats[:, col] = (feats[:, col] > 0.5).astype(np.float32)
    feats[:, 8] = 0.0
    if direct_anchor_idx is not None and direct_anchor_idx < n_cands:
        feats[direct_anchor_idx, 8] = 1.0
    feats[:, 22] = 1.0

    file_ids = np.arange(10, 10 + n_cands, dtype=np.int64)
    n_nodes = n_cands + n_ctx
    node_db_ids = np.arange(100, 100 + n_nodes, dtype=np.int64)
    node_kinds = np.array(
        [int(NodeKind.FILE)] * n_cands + [int(NodeKind.SYMBOL)] * n_ctx, dtype=np.int8
    )
    file_mask = np.array([1] * n_cands + [0] * n_ctx, dtype=np.int8)
    node_file_ids = np.array(
        list(file_ids) + [int(file_ids[0]) if n_cands else -1] * n_ctx, dtype=np.int64
    )
    selected_file_ids = file_ids.copy()

    cand_to_node = np.arange(n_cands, dtype=np.int32)
    node_to_cand = np.array(list(range(n_cands)) + [-1] * n_ctx, dtype=np.int32)

    gt_cand = np.zeros(n_cands, dtype=np.int8)
    if not zero_pos:
        for gi in gold_indices:
            if gi < n_cands:
                gt_cand[gi] = 1
    gt_node = np.zeros(n_nodes, dtype=np.int8)
    gt_node[:n_cands] = gt_cand

    if zero_edges or n_nodes < 2:
        edge_src = np.zeros(0, dtype=np.int32)
        edge_dst = np.zeros(0, dtype=np.int32)
        edge_rel = np.zeros(0, dtype=np.int8)
        edge_conf = np.zeros(0, dtype=np.float32)
    else:
        fwd = [(0, 1, int(RelationFamily.IMPORTS), 0.9)]
        if n_nodes > n_cands:
            fwd.append((0, n_cands, int(RelationFamily.CONTAINS), 1.0))
            fwd.append((n_cands, 1, int(RelationFamily.CALLS), 0.85))
        src_l, dst_l, rel_l, conf_l = [], [], [], []
        for s, d, r, cf in fwd:
            src_l.append(s)
            dst_l.append(d)
            rel_l.append(r)
            conf_l.append(cf)
            src_l.append(d)
            dst_l.append(s)
            rel_l.append(reverse_relation_id(r))
            conf_l.append(cf)
        edge_src = np.array(src_l, dtype=np.int32)
        edge_dst = np.array(dst_l, dtype=np.int32)
        edge_rel = np.array(rel_l, dtype=np.int8)
        edge_conf = np.array(conf_l, dtype=np.float32)

    f_npz = {
        "features": feats,
        "file_ids": file_ids,
        "node_db_ids": node_db_ids,
        "node_kinds": node_kinds,
        "file_mask": file_mask,
        "selected_file_ids": selected_file_ids,
        "node_file_ids": node_file_ids,
        "edge_src": edge_src,
        "edge_dst": edge_dst,
        "edge_rel": edge_rel,
        "edge_conf": edge_conf,
    }
    l_npz = {
        "cand_to_proj_node": cand_to_node,
        "node_to_cand_idx": node_to_cand,
        "gt_cand_label": gt_cand,
        "gt_node_label": gt_node,
    }
    f_man = {
        "schema_version": FEATURE_SCHEMA_VERSION,
        "schema_digest": FEATURE_SCHEMA_DIGEST,
        "include_reverse_edges": True,
    }
    g_paths = [f"src/f{gi}.py" for gi in gold_indices] if not zero_pos else ["src/missing.py"]
    md = {
        "split": split,
        "canonical_repo": canonical_repo,
        "primary_language_bucket": "Python",
        "modified_languages": ["Python"],
        "frontend_frameworks": [],
        "backend_frameworks": ["FastAPI"],
        "databases_and_orms": [],
        "gt_is_cross_stack": False,
        "gt_is_multi_file": len(g_paths) > 1,
        "repo_role": "application",
        "verification_tier": "verified_executable",
        "statement_origin": "github_linked_issue",
        "retrieval": {
            "regime": "ordinary_nl",
            "evidence_strength": "moderate",
            "protected_direct_count": 1 if direct_anchor_idx is not None else 0,
        },
        "ground_truth_post_hoc": {
            "gold_file_count": len(g_paths),
            "gold_paths": g_paths,
            "gold_details": [
                {
                    "path": p,
                    "candidate_rank": (None if zero_pos else int(gi) + 1),
                    "in_candidate_pool": not zero_pos,
                    "in_graph_projection": not zero_pos,
                }
                for gi, p in enumerate(g_paths)
            ],
        },
        "bm25_baseline": {
            "gold_ranks": {p: (None if zero_pos else int(gi) + 1) for gi, p in enumerate(g_paths)}
        },
    }
    return f_npz, l_npz, f_man, md


def _npz_bytes(arrays: dict[str, np.ndarray]) -> bytes:
    buf = io.BytesIO()
    np.savez(buf, **arrays)  # type: ignore[arg-type]
    return buf.getvalue()


def _write_mini_release(
    root: Path,
    *,
    train_cases: list[tuple[str, dict, dict, dict, dict]],
    val_cases: list[tuple[str, dict, dict, dict, dict]],
    val_failures: list[dict] | None = None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "manifests").mkdir(exist_ok=True)
    shards_info: dict[str, dict] = {}
    for sp, cases in (("train", train_cases), ("validation", val_cases)):
        sp_dir = root / "shards" / sp
        sp_dir.mkdir(parents=True, exist_ok=True)
        tar_path = sp_dir / f"shard_{sp}_0000.tar.gz"
        with tarfile.open(tar_path, "w:gz") as tf:
            for cid, f_npz, l_npz, f_man, md in cases:
                for fname, raw in (
                    ("features.npz", _npz_bytes(f_npz)),
                    ("alignment_and_labels.npz", _npz_bytes(l_npz)),
                    ("features.manifest.json", json.dumps(f_man).encode("utf-8")),
                    ("metadata.json", json.dumps(md).encode("utf-8")),
                ):
                    info = tarfile.TarInfo(name=f"{cid}/{fname}")
                    info.size = len(raw)
                    tf.addfile(info, io.BytesIO(raw))
        shards_info[sp] = {
            "shard_count": 1,
            "succeeded": len(cases),
            "shards": [{"shard_file": f"shards/{sp}/{tar_path.name}"}],
        }
    (root / "manifests" / "training_dataset_index.json").write_text(
        json.dumps({"test_split_included": False, "splits": shards_info}), encoding="utf-8"
    )
    fails = val_failures or []
    (root / "failures.jsonl").write_text(
        "\n".join(json.dumps(f) for f in fails) + ("\n" if fails else ""), encoding="utf-8"
    )
    # Write SHA256SUMS covering all files.
    sum_lines = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.name != "SHA256SUMS":
            rel = p.relative_to(root).as_posix()
            sum_lines.append(f"{sha256_file(p)}  {rel}")
    (root / "SHA256SUMS").write_text("\n".join(sum_lines) + "\n", encoding="utf-8")
    return root


def test_test_split_strictly_blocked() -> None:
    assert validate_split_allowed("train") == "train"
    assert validate_split_allowed("validation") == "validation"
    with pytest.raises(ValueError, match="forbidden"):
        validate_split_allowed("test")


def test_relation_mapping_symmetry() -> None:
    assert len(RELATION_PAIR_MAP) == NUM_DIRECTIONAL_RELATIONS == 18
    for r in range(NUM_DIRECTIONAL_RELATIONS):
        assert RELATION_PAIR_MAP[RELATION_PAIR_MAP[r]] == r
    assert RELATION_PAIR_MAP[int(RelationFamily.CALLS)] == reverse_relation_id(RelationFamily.CALLS)


def test_safe_tar_rejects_traversal_and_symlinks(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        validate_tar_member_name("../escape/file.npz")
    with pytest.raises(ValueError):
        validate_tar_member_name("/abs/file.npz")

    bad_tar = tmp_path / "bad.tar.gz"
    with tarfile.open(bad_tar, "w:gz") as tf:
        info = tarfile.TarInfo(name="case1/link")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tf.addfile(info)
    with pytest.raises(ValueError, match="non-regular"):
        iter_safe_tar_cases(bad_tar)
    with pytest.raises(ValueError, match="non-regular"):
        safe_extract_tar(bad_tar, tmp_path / "out")


def test_validate_case_rejects_bad_edges_and_context_mapping() -> None:
    f_npz, l_npz, f_man, _ = _make_synthetic_case()
    # Valid passes cleanly.
    rec = validate_case_arrays(
        instance_id="ok-1",
        split="train",
        features_npz=f_npz,
        labels_npz=l_npz,
        features_manifest=f_man,
    )
    assert rec.cand_features.shape == (5, 40)

    # Out-of-bounds edge rejected.
    bad_f = {**f_npz, "edge_dst": f_npz["edge_dst"].copy()}
    bad_f["edge_dst"][0] = 999
    with pytest.raises(ValueError, match="edge_dst out of bounds"):
        validate_case_arrays(
            instance_id="bad-edge",
            split="train",
            features_npz=bad_f,
            labels_npz=l_npz,
            features_manifest=f_man,
        )

    # Missing reverse edge rejected.
    asym_f = {
        **f_npz,
        "edge_src": f_npz["edge_src"][:1],
        "edge_dst": f_npz["edge_dst"][:1],
        "edge_rel": f_npz["edge_rel"][:1],
        "edge_conf": f_npz["edge_conf"][:1],
    }
    with pytest.raises(ValueError, match="asymmetric"):
        validate_case_arrays(
            instance_id="asym",
            split="train",
            features_npz=asym_f,
            labels_npz=l_npz,
            features_manifest=f_man,
        )

    # Context node mapped to candidate row rejected.
    bad_l = {**l_npz, "node_to_cand_idx": l_npz["node_to_cand_idx"].copy()}
    bad_l["node_to_cand_idx"][-1] = 0
    with pytest.raises(ValueError, match="context node mapped"):
        validate_case_arrays(
            instance_id="bad-ctx",
            split="train",
            features_npz=f_npz,
            labels_npz=bad_l,
            features_manifest=f_man,
        )

    # Schema digest mismatch rejected.
    with pytest.raises(ValueError, match="digest mismatch"):
        validate_case_arrays(
            instance_id="bad-schema",
            split="train",
            features_npz=f_npz,
            labels_npz=l_npz,
            features_manifest={**f_man, "schema_digest": "deadbeef"},
        )


def test_release_checksum_cache_grouping_and_batching(tmp_path: Path) -> None:
    rel_dir = tmp_path / "release"
    tr = [
        (
            "t1",
            *_make_synthetic_case(instance_id="t1", split="train", canonical_repo="a/r1", seed=1),
        ),
        (
            "t2",
            *_make_synthetic_case(
                instance_id="t2", split="train", canonical_repo="a/r1", zero_edges=True, seed=2
            ),
        ),
        (
            "t3",
            *_make_synthetic_case(
                instance_id="t3", split="train", canonical_repo="b/r2", zero_pos=True, seed=3
            ),
        ),
    ]
    va = [
        (
            "v1",
            *_make_synthetic_case(
                instance_id="v1",
                split="validation",
                canonical_repo="c/r3",
                gold_indices=(1, 2),
                seed=4,
            ),
        ),
        (
            "v2",
            *_make_synthetic_case(
                instance_id="v2", split="validation", canonical_repo="d/r4", seed=5
            ),
        ),
    ]
    val_fails = [{"instance_id": "v_fail", "split": "validation", "root_cause": "http_404"}]
    _write_mini_release(rel_dir, train_cases=tr, val_cases=va, val_failures=val_fails)

    ver = verify_release_checksums(rel_dir)
    assert ver["verified"] and ver["entries_verified"] >= 4

    cache_dir = tmp_path / "cache"
    build_packed_cache(rel_dir, cache_dir, verify_checksums=True)
    ds = PackedGraphDataset(cache_dir)
    assert len(ds) == 5
    assert ds.manifest["test_split_included"] is False
    assert ds.manifest["zero_pos_cases"] == 1

    # LightGBM group alignment.
    x_tr, y_tr, g_tr, kept_tr = ds.flat_candidate_matrix(
        ds.split_indices("train"), drop_zero_positive=True
    )
    assert len(kept_tr) == 2
    assert int(g_tr.sum()) == x_tr.shape[0] == y_tr.shape[0]

    # Train-only preprocessor keeps disabled slots strictly 0.0 and refuses non-train fit.
    prep = FeaturePreprocessor.fit(x_tr, mode="standardize", fit_split="train")
    with pytest.raises(ValueError, match="train"):
        FeaturePreprocessor.fit(x_tr, mode="standardize", fit_split="validation")
    x_t = prep.transform(x_tr)
    assert np.all(x_t[:, list(DISABLED_FEATURE_INDICES)] == 0.0)
    # Round-trip JSON digest parity.
    assert FeaturePreprocessor.from_dict(prep.to_dict()).digest() == prep.digest()

    # Disconnected batching never creates cross-case edges.
    tr_idx = ds.split_indices("train")
    batches = make_budgeted_batches(
        tr_idx, ds.cand_counts, ds.node_counts, ds.edge_counts, max_graphs=3, shuffle=False
    )
    b_in, b_lb = collate_graph_batch(ds, batches[0], prep)
    for e_i in range(b_in.edge_src.shape[0]):
        s = int(b_in.edge_src[e_i])
        d = int(b_in.edge_dst[e_i])
        assert b_in.node_batch_idx[s] == b_in.node_batch_idx[d]
    assert np.all(b_in.node_to_cand[b_in.node_file_mask == 0] == -1)
    assert b_lb.cand_labels.shape[0] == b_in.cand_features.shape[0]

    # Validation denominator includes failed cases as misses.
    va_idx = ds.split_indices("validation")
    scores = [compute_c1_baseline_score(ds.get_case(i).cand_features) for i in va_idx]
    labels = [ds.get_case(i).cand_labels for i in va_idx]
    metas = [ds.case_metas[i] for i in va_idx]
    per_case, suc, e2e = score_predictions_by_case(
        scores, labels, metas, failed_cases=ds.failed_by_split["validation"]
    )
    assert suc["denominator"] == 2
    assert e2e["denominator"] == 3
    assert e2e["count_failures_in_denom"] == 1
    assert e2e["any_gold_recall"] < suc["any_gold_recall"]

    # Saved baseline reproduction works.
    rep = reproduce_saved_baselines(metas, failed_count=1)
    assert rep["graph_assisted_end_to_end"]["denominator"] == 3

    # Cluster bootstrap CI & direct-anchor protection.
    ci = paired_cluster_bootstrap_ci(
        per_case, per_case, {"v1": "c/r3", "v2": "d/r4"}, "ndcg@10", n_resamples=200, seed=42
    )
    assert ci["mean_diff"] == 0.0 and ci["status"] == "INCONCLUSIVE_FEW_CLUSTERS"

    raw_sc = np.array([0.1, 0.9, 0.8], dtype=np.float32)
    anc = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    prot = enforce_direct_anchor_protection(raw_sc, anc)
    assert prot[0] > prot[1] and prot[0] > prot[2]

    # Tampered SHA256SUMS fails verification.
    (rel_dir / "failures.jsonl").write_text('{"tampered": true}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="checksum verification failed"):
        verify_release_checksums(rel_dir)


def test_metrics_edge_cases() -> None:
    r = per_case_metrics_from_ranks(gold_ranks=[None, 2], gold_count=2, in_pool_count=1)
    assert r["hit@1"] == 0.0 and r["hit@3"] == 1.0 and r["all_gold_recall"] == 0.0
    agg = aggregate_case_metrics([r], failed_count=1)
    assert agg["denominator"] == 2
