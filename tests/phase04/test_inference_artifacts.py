"""Artifact integrity, security, provenance, and schema rejection tests (Phase 4A)."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from ontograph.inference.artifacts import (
    load_gnn_weights_numpy,
    verify_compact_gnn_bundle,
    verify_lightgbm_bundle,
)
from ontograph.inference.config import (
    EXPECTED_COMPACT_GNN_PARAM_COUNT,
    EXPECTED_COMPACT_GNN_WEIGHTS_SIZE_BYTES,
    EXPECTED_LIGHTGBM_BEST_ITERATION,
    EXPECTED_TRAINING_DATASET_DIGEST,
    InferenceConfig,
)
from ontograph.inference.contracts import ArtifactVerificationError
from ontograph.training.schema import sha256_bytes

REPO_ROOT = Path(__file__).resolve().parents[2]
LGB_BUNDLE = REPO_ROOT / "artifacts" / "models" / "lightgbm_lambdamart_s42_tuned"
GNN_BUNDLE = REPO_ROOT / "artifacts" / "models" / "compact_typed_s42_full_v1"
PRIMARY_BUNDLE = REPO_ROOT / "artifacts" / "models" / "primary_typed_s42_full_v1"
MLP_BUNDLE = REPO_ROOT / "artifacts" / "models" / "mlp_control_typed_s42_full_v1"


def _copy_bundle(src: Path, dst: Path) -> Path:
    shutil.copytree(src, dst)
    return dst


def _rehash_manifest(bundle_dir: Path, manifest_name: str, extra_updates: dict[str, Any]) -> None:
    mf_path = bundle_dir / manifest_name
    mf = json.loads(mf_path.read_text(encoding="utf-8"))
    mf.update(extra_updates)
    new_files: dict[str, str] = {}
    for fname in mf["files"]:
        new_files[fname] = sha256_bytes((bundle_dir / fname).read_bytes())
    mf["files"] = new_files
    mf_path.write_text(json.dumps(mf, indent=2), encoding="utf-8")


@pytest.mark.skipif(not LGB_BUNDLE.is_dir(), reason="LightGBM bundle not present locally")
def test_real_lightgbm_bundle_verifies() -> None:
    cfg = InferenceConfig()
    bundle = verify_lightgbm_bundle(LGB_BUNDLE, cfg)
    raw = (LGB_BUNDLE / "lightgbm_model.txt").read_bytes()
    assert bundle.best_iteration == EXPECTED_LIGHTGBM_BEST_ITERATION
    assert bundle.protect_direct_anchors is False
    assert bundle.dataset_digest == EXPECTED_TRAINING_DATASET_DIGEST
    assert bundle.model_size_bytes == 999_910
    assert bundle.model_size_bytes < cfg.max_artifact_bytes
    assert bundle.model_sha256 == sha256_bytes(raw)
    assert bundle.model_text == raw.decode("utf-8", errors="strict")
    assert "tree\nversion=" not in repr(bundle)


@pytest.mark.skipif(not GNN_BUNDLE.is_dir(), reason="Compact GNN bundle not present locally")
def test_real_compact_gnn_bundle_verifies_npz_and_safetensors() -> None:
    cfg_npz = InferenceConfig(prefer_safetensors=False)
    b_npz = verify_compact_gnn_bundle(GNN_BUNDLE, cfg_npz)
    assert b_npz.weights_format == "npz"
    assert b_npz.parameter_count == EXPECTED_COMPACT_GNN_PARAM_COUNT
    assert b_npz.weights_size_bytes == EXPECTED_COMPACT_GNN_WEIGHTS_SIZE_BYTES
    assert b_npz.model_config["protect_direct_anchors"] is True
    assert b_npz.expected_tensors is not None
    arrs_npz = load_gnn_weights_numpy(b_npz)
    assert len(arrs_npz) == len(b_npz.expected_tensors)
    assert all(str(v.dtype) == "float32" and np.all(np.isfinite(v)) for v in arrs_npz.values())

    cfg_st = InferenceConfig(prefer_safetensors=True)
    b_st = verify_compact_gnn_bundle(GNN_BUNDLE, cfg_st)
    assert b_st.weights_format == "safetensors"
    assert b_st.weights_size_bytes < cfg_st.max_artifact_bytes
    pytest.importorskip("safetensors")
    arrs_st = load_gnn_weights_numpy(b_st)
    assert set(arrs_st.keys()) == set(arrs_npz.keys())
    for k in arrs_npz:
        np.testing.assert_allclose(arrs_st[k], arrs_npz[k], atol=0.0, rtol=0.0)


@pytest.mark.skipif(
    not (PRIMARY_BUNDLE.is_dir() and MLP_BUNDLE.is_dir()),
    reason="Research GNN bundles not present locally",
)
def test_non_compact_research_bundles_rejected() -> None:
    cfg = InferenceConfig()
    with pytest.raises(ArtifactVerificationError, match="Unsupported production GNN bundle"):
        verify_compact_gnn_bundle(PRIMARY_BUNDLE, cfg)
    with pytest.raises(ArtifactVerificationError, match="Unsupported production GNN bundle"):
        verify_compact_gnn_bundle(MLP_BUNDLE, cfg)


@pytest.mark.skipif(not LGB_BUNDLE.is_dir(), reason="LightGBM bundle not present locally")
def test_lightgbm_tampering_and_security_rejections(tmp_path: Path) -> None:
    cfg = InferenceConfig()

    # Missing directory
    with pytest.raises(ArtifactVerificationError, match="does not exist"):
        verify_lightgbm_bundle(tmp_path / "missing_bundle", cfg)

    # Symlinked bundle directory
    real_dir = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_real")
    sym_dir = tmp_path / "lgb_symlink"
    os.symlink(real_dir, sym_dir)
    with pytest.raises(ArtifactVerificationError, match="symlinked"):
        verify_lightgbm_bundle(sym_dir, cfg)

    # Missing manifest
    b_nomf = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_nomf")
    (b_nomf / "lightgbm_model_manifest.json").unlink()
    with pytest.raises(ArtifactVerificationError, match="Cannot safely open"):
        verify_lightgbm_bundle(b_nomf, cfg)

    # Corrupted SHA-256 on model file
    b_badsha = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_badsha")
    mfile = b_badsha / "lightgbm_model.txt"
    mfile.write_bytes(mfile.read_bytes() + b"\n")
    with pytest.raises(ArtifactVerificationError, match="SHA-256 mismatch"):
        verify_lightgbm_bundle(b_badsha, cfg)

    # Forbidden pickle / checkpoint file placed in bundle dir
    b_pkl = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_pkl")
    (b_pkl / "evil.pkl").write_bytes(b"pickle")
    with pytest.raises(ArtifactVerificationError, match="Forbidden pickle/checkpoint"):
        verify_lightgbm_bundle(b_pkl, cfg)

    b_pt = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_pt")
    (b_pt / "checkpoint.pt").write_bytes(b"torch")
    with pytest.raises(ArtifactVerificationError, match="Forbidden pickle/checkpoint"):
        verify_lightgbm_bundle(b_pt, cfg)

    # Path traversal in manifest files map
    b_trav = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_trav")
    mf_path = b_trav / "lightgbm_model_manifest.json"
    mf = json.loads(mf_path.read_text(encoding="utf-8"))
    mf["files"]["../escape.txt"] = "0" * 64
    mf_path.write_text(json.dumps(mf), encoding="utf-8")
    with pytest.raises(ArtifactVerificationError, match="Unsafe manifest filename"):
        verify_lightgbm_bundle(b_trav, cfg)

    # Symlinked member file inside bundle (pointing outside)
    b_symf = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_symf")
    outside = tmp_path / "outside_model.txt"
    outside.write_bytes((b_symf / "lightgbm_model.txt").read_bytes())
    (b_symf / "lightgbm_model.txt").unlink()
    os.symlink(outside, b_symf / "lightgbm_model.txt")
    with pytest.raises(
        ArtifactVerificationError, match="escapes bundle directory|Cannot safely open"
    ):
        verify_lightgbm_bundle(b_symf, cfg)

    # In-bundle symlink member (caught by O_NOFOLLOW)
    b_symin = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_symin")
    in_target = b_symin / "lightgbm_model_real.txt"
    in_target.write_bytes((b_symin / "lightgbm_model.txt").read_bytes())
    (b_symin / "lightgbm_model.txt").unlink()
    os.symlink(in_target, b_symin / "lightgbm_model.txt")
    with pytest.raises(ArtifactVerificationError, match="Cannot safely open"):
        verify_lightgbm_bundle(b_symin, cfg)

    # Schema digest mismatch
    b_schema = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_schema")
    _rehash_manifest(b_schema, "lightgbm_model_manifest.json", {"schema_digest": "a" * 64})
    with pytest.raises(ArtifactVerificationError, match="schema"):
        verify_lightgbm_bundle(b_schema, cfg)

    # Ontology hash mismatch
    b_onto = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_onto")
    _rehash_manifest(b_onto, "lightgbm_model_manifest.json", {"ontology_schema_hash": "b" * 64})
    with pytest.raises(ArtifactVerificationError, match="[Oo]ntology"):
        verify_lightgbm_bundle(b_onto, cfg)

    # Training dataset digest mismatch
    b_ds = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_ds")
    _rehash_manifest(b_ds, "lightgbm_model_manifest.json", {"dataset_digest": "c" * 64})
    with pytest.raises(ArtifactVerificationError, match="dataset_digest"):
        verify_lightgbm_bundle(b_ds, cfg)

    # Invalid best_iteration
    b_iter = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_iter")
    _rehash_manifest(b_iter, "lightgbm_model_manifest.json", {"best_iteration": 0})
    with pytest.raises(ArtifactVerificationError, match="best_iteration"):
        verify_lightgbm_bundle(b_iter, cfg)

    # Missing tree header
    b_notree = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_notree")
    (b_notree / "lightgbm_model.txt").write_text("not a lightgbm booster\n", encoding="utf-8")
    _rehash_manifest(b_notree, "lightgbm_model_manifest.json", {})
    with pytest.raises(ArtifactVerificationError, match="tree header"):
        verify_lightgbm_bundle(b_notree, cfg)

    # Invalid UTF-8 byte beyond byte 512 (manifest rehashed so strict full decode triggers)
    b_utf8 = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_utf8")
    m_utf8 = b_utf8 / "lightgbm_model.txt"
    m_utf8.write_bytes(m_utf8.read_bytes() + b"\xff\xfe")
    _rehash_manifest(b_utf8, "lightgbm_model_manifest.json", {})
    with pytest.raises(ArtifactVerificationError, match="valid UTF-8"):
        verify_lightgbm_bundle(b_utf8, cfg)

    # Oversized artifact rejected by max_artifact_bytes / size cap
    with pytest.raises(ArtifactVerificationError, match="max_artifact_bytes|exceeds size cap"):
        verify_lightgbm_bundle(LGB_BUNDLE, InferenceConfig(max_artifact_bytes=1024))


@pytest.mark.skipif(not LGB_BUNDLE.is_dir(), reason="LightGBM bundle not present locally")
def test_lightgbm_toctou_file_replacement_uses_verified_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lgb = pytest.importorskip("lightgbm")
    from ontograph.inference import lightgbm_ranker as lgb_mod
    from ontograph.inference.contracts import CandidateGraphInputs
    from ontograph.training.schema import (
        DISABLED_FEATURE_INDICES,
        FEATURE_DIM,
        SLOT_BM25_NORM,
        SLOT_BM25_RECIP_RANK,
    )

    ref_booster = lgb.Booster(model_file=str(LGB_BUNDLE / "lightgbm_model.txt"))
    feats = np.zeros((6, FEATURE_DIM), dtype=np.float32)
    feats[:, SLOT_BM25_NORM] = np.linspace(1.0, 0.1, 6, dtype=np.float32)
    feats[:, SLOT_BM25_RECIP_RANK] = 1.0 / np.arange(1, 7, dtype=np.float32)
    for d in DISABLED_FEATURE_INDICES:
        feats[:, d] = 0.0
    sample = CandidateGraphInputs(
        query_id="toctou_q0",
        features=feats,
        file_ids=tuple(range(1, 7)),
        paths=tuple(f"src/f{i}.py" for i in range(6)),
        cand_to_node=np.arange(6, dtype=np.int32),
        node_kinds=np.zeros(6, dtype=np.int8),
        node_file_mask=np.ones(6, dtype=np.int8),
        node_to_cand=np.arange(6, dtype=np.int32),
        edge_src=np.zeros(0, dtype=np.int32),
        edge_dst=np.zeros(0, dtype=np.int32),
        edge_rel=np.zeros(0, dtype=np.int8),
        edge_conf=np.zeros(0, dtype=np.float32),
    )
    expected_scores = np.asarray(
        ref_booster.predict(feats, num_iteration=EXPECTED_LIGHTGBM_BEST_ITERATION, num_threads=2),
        dtype=np.float32,
    )

    orig_verify = lgb_mod.verify_lightgbm_bundle
    orig_booster = lgb.Booster
    seen_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def _spy_booster(*args: Any, **kwargs: Any) -> Any:
        seen_calls.append((args, dict(kwargs)))
        assert "model_file" not in kwargs, "LightGBM must not reopen model_file after verify"
        assert "model_str" in kwargs, "LightGBM must initialize from verified model_str"
        return orig_booster(*args, **kwargs)

    monkeypatch.setattr(lgb, "Booster", _spy_booster)

    # Case 1: file overwritten with corrupt payload between verify and lgb.Booster init
    b_swap = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_swap")

    def _verify_then_corrupt(bundle_dir: Path, config: InferenceConfig) -> Any:
        res = orig_verify(bundle_dir, config)
        (bundle_dir / "lightgbm_model.txt").write_bytes(b"corrupted post-verify payload\n")
        return res

    monkeypatch.setattr(lgb_mod, "verify_lightgbm_bundle", _verify_then_corrupt)
    ranker_swap = lgb_mod.LightGBMRanker(InferenceConfig(lightgbm_bundle_dir=b_swap))
    ranker_swap.load()
    np.testing.assert_allclose(ranker_swap.score(sample), expected_scores, atol=0.0, rtol=0.0)
    assert len(seen_calls) == 1
    assert sha256_bytes(seen_calls[0][1]["model_str"].encode("utf-8")) == sha256_bytes(
        (LGB_BUNDLE / "lightgbm_model.txt").read_bytes()
    )

    # Case 2: file deleted between verify and lgb.Booster init
    b_del = _copy_bundle(LGB_BUNDLE, tmp_path / "lgb_del")

    def _verify_then_unlink(bundle_dir: Path, config: InferenceConfig) -> Any:
        res = orig_verify(bundle_dir, config)
        (bundle_dir / "lightgbm_model.txt").unlink()
        return res

    monkeypatch.setattr(lgb_mod, "verify_lightgbm_bundle", _verify_then_unlink)
    ranker_del = lgb_mod.LightGBMRanker(InferenceConfig(lightgbm_bundle_dir=b_del))
    ranker_del.load()
    np.testing.assert_allclose(ranker_del.score(sample), expected_scores, atol=0.0, rtol=0.0)
    assert len(seen_calls) == 2

    # Case 3: Booster(model_str=...) failure triggers explicit degraded fast -> light fallback
    from ontograph.inference.config import RankingMode
    from ontograph.inference.contracts import ModelHealth
    from ontograph.inference.engine import InferenceEngine

    def _fail_booster(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("simulated Booster model_str parse failure")

    monkeypatch.setattr(lgb_mod, "verify_lightgbm_bundle", orig_verify)
    monkeypatch.setattr(lgb, "Booster", _fail_booster)
    eng = InferenceEngine(InferenceConfig(lightgbm_bundle_dir=LGB_BUNDLE))
    _scores, meta = eng.rank(sample, mode=RankingMode.FAST)
    assert meta.requested_mode == "fast"
    assert meta.actual_ranker == "light_c1"
    assert meta.degraded is True
    assert meta.health_status == ModelHealth.DEGRADED
    assert meta.fallback_reason is not None and "fast_unavailable:" in meta.fallback_reason


@pytest.mark.skipif(not GNN_BUNDLE.is_dir(), reason="Compact GNN bundle not present locally")
def test_compact_gnn_tampering_and_weight_rejections(tmp_path: Path) -> None:
    cfg = InferenceConfig()

    # Wrong parameter count in manifest
    b_pc = _copy_bundle(GNN_BUNDLE, tmp_path / "gnn_pc")
    _rehash_manifest(b_pc, "gnn_model_manifest.json", {"parameter_count": 12345})
    with pytest.raises(ArtifactVerificationError, match="parameter count"):
        verify_compact_gnn_bundle(b_pc, cfg)

    # Unsupported relation_mode in train_config
    b_rel = _copy_bundle(GNN_BUNDLE, tmp_path / "gnn_rel")
    cfg_p = b_rel / "gnn_config.json"
    cdoc = json.loads(cfg_p.read_text(encoding="utf-8"))
    cdoc["train_config"]["relation_mode"] = "homogenized"
    cfg_p.write_text(json.dumps(cdoc), encoding="utf-8")
    _rehash_manifest(b_rel, "gnn_model_manifest.json", {})
    with pytest.raises(ArtifactVerificationError, match="relation_mode"):
        verify_compact_gnn_bundle(b_rel, cfg)

    # Tampered preprocessing digest
    b_prep = _copy_bundle(GNN_BUNDLE, tmp_path / "gnn_prep")
    prep_p = b_prep / "gnn_preprocessing.json"
    pdoc = json.loads(prep_p.read_text(encoding="utf-8"))
    pdoc["mean"][0] = float(pdoc["mean"][0]) + 1.0
    prep_p.write_text(json.dumps(pdoc), encoding="utf-8")
    _rehash_manifest(b_prep, "gnn_model_manifest.json", {})
    with pytest.raises(ArtifactVerificationError, match="preprocessing digest"):
        verify_compact_gnn_bundle(b_prep, cfg)

    # NaN weight inside NPZ (with rehashed manifest & sidecar so value check triggers!)
    b_nan = _copy_bundle(GNN_BUNDLE, tmp_path / "gnn_nan")
    npz_path = b_nan / "ontograph_compact.npz"
    with np.load(npz_path, allow_pickle=False) as z:
        arrays = {k: z[k].copy() for k in z.files}
    first_key = sorted(arrays.keys())[0]
    arrays[first_key].flat[0] = np.nan
    np.savez(npz_path, **arrays)
    sc_path = b_nan / "ontograph_compact_tensors.json"
    sc = json.loads(sc_path.read_text(encoding="utf-8"))
    sc["npz_sha256"] = sha256_bytes(npz_path.read_bytes())
    sc_path.write_text(json.dumps(sc), encoding="utf-8")
    _rehash_manifest(b_nan, "gnn_model_manifest.json", {})
    verified_nan = verify_compact_gnn_bundle(b_nan, cfg)
    with pytest.raises(ArtifactVerificationError, match="Non-finite"):
        load_gnn_weights_numpy(verified_nan)

    # Invalid dtype (float64) inside NPZ
    b_dt = _copy_bundle(GNN_BUNDLE, tmp_path / "gnn_dt")
    npz_dt = b_dt / "ontograph_compact.npz"
    arrays_dt = dict(arrays)
    arrays_dt[first_key] = np.zeros_like(arrays_dt[first_key], dtype=np.float64)
    np.savez(npz_dt, **arrays_dt)
    sc_dt = b_dt / "ontograph_compact_tensors.json"
    scd = json.loads(sc_dt.read_text(encoding="utf-8"))
    scd["npz_sha256"] = sha256_bytes(npz_dt.read_bytes())
    sc_dt.write_text(json.dumps(scd), encoding="utf-8")
    _rehash_manifest(b_dt, "gnn_model_manifest.json", {})
    verified_dt = verify_compact_gnn_bundle(b_dt, cfg)
    with pytest.raises(ArtifactVerificationError, match="dtype mismatch"):
        load_gnn_weights_numpy(verified_dt)

    # Sidecar SHA-256 mismatch
    b_sc = _copy_bundle(GNN_BUNDLE, tmp_path / "gnn_sc")
    sc_bad = b_sc / "ontograph_compact_tensors.json"
    scb = json.loads(sc_bad.read_text(encoding="utf-8"))
    scb["npz_sha256"] = "0" * 64
    sc_bad.write_text(json.dumps(scb), encoding="utf-8")
    with pytest.raises(ArtifactVerificationError, match="sidecar"):
        verify_compact_gnn_bundle(b_sc, cfg)
