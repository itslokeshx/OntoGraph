"""Routing, fallback, isolation, lazy caching, no-PyTorch, and CLI smoke tests (Phase 4A)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.cli import main as cli_main
from ontograph.inference import (
    CandidateGraphInputs,
    InferenceConfig,
    InferenceEngine,
    ModelHealth,
    RankingMode,
    deterministic_rank_order,
)
from ontograph.training.features import compute_c1_baseline_score
from ontograph.training.schema import (
    DISABLED_FEATURE_INDICES,
    FEATURE_DIM,
    SLOT_BM25_NORM,
    SLOT_BM25_RECIP_RANK,
    SLOT_IS_DIRECT_ANCHOR,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_REPO = REPO_ROOT / "tests" / "fixtures" / "full_stack_web"
MODELS_ROOT = REPO_ROOT / "artifacts" / "models"


def _make_sample_inputs(n_cands: int = 8) -> CandidateGraphInputs:
    feats = np.zeros((n_cands, FEATURE_DIM), dtype=np.float32)
    for i in range(n_cands):
        feats[i, SLOT_BM25_NORM] = float(n_cands - i) / float(max(1, n_cands))
        feats[i, SLOT_BM25_RECIP_RANK] = 1.0 / float(i + 1)
        feats[i, SLOT_IS_DIRECT_ANCHOR] = 1.0 if i == 0 else 0.0
        feats[i, 2] = float(n_cands - i) / float(max(1, n_cands))
    for d in DISABLED_FEATURE_INDICES:
        feats[:, d] = 0.0
    c2n = np.arange(n_cands, dtype=np.int32)
    nk = np.zeros(n_cands, dtype=np.int8)
    nfm = np.ones(n_cands, dtype=np.int8)
    n2c = np.arange(n_cands, dtype=np.int32)
    edge_src = np.array([0, 1], dtype=np.int32) if n_cands >= 2 else np.zeros(0, dtype=np.int32)
    edge_dst = np.array([1, 0], dtype=np.int32) if n_cands >= 2 else np.zeros(0, dtype=np.int32)
    edge_rel = np.array([0, 9], dtype=np.int8) if n_cands >= 2 else np.zeros(0, dtype=np.int8)
    edge_conf = np.array([0.9, 0.9], dtype=np.float32) if n_cands >= 2 else np.zeros(
        0, dtype=np.float32
    )
    return CandidateGraphInputs(
        query_id="unit_q0",
        features=feats,
        file_ids=tuple(i + 1 for i in range(n_cands)),
        paths=tuple(f"src/f{i}.py" for i in range(n_cands)),
        cand_to_node=c2n,
        node_kinds=nk,
        node_file_mask=nfm,
        node_to_cand=n2c,
        edge_src=edge_src,
        edge_dst=edge_dst,
        edge_rel=edge_rel,
        edge_conf=edge_conf,
    )


def _snapshot_tree_digests(root: Path) -> dict[str, tuple[str, int]]:
    out: dict[str, tuple[str, int]] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            rel = str(p.relative_to(root))
            out[rel] = (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
    return out


def test_deterministic_rank_order_and_empty_inputs() -> None:
    ties = np.array([1.0, 2.0, 2.0, 0.5, 2.0], dtype=np.float32)
    order = deterministic_rank_order(ties)
    assert order.tolist() == [1, 2, 4, 0, 3]
    with pytest.raises(ValueError, match="Non-finite"):
        deterministic_rank_order(np.array([1.0, np.nan], dtype=np.float32))

    eng = InferenceEngine(InferenceConfig(model_root=Path("/nonexistent_ontograph_models")))
    empty = _make_sample_inputs(0)
    scores, meta = eng.rank(empty, mode=RankingMode.LIGHT)
    assert scores.shape == (0,)
    assert meta.actual_ranker == "light_c1"
    assert meta.degraded is False
    assert meta.health_status == ModelHealth.READY
    assert meta.protect_direct_anchors is True
    assert meta.anchor_retention_enforced is True


def test_input_validation_rejects_disabled_slot_nonzero_and_bad_edges() -> None:
    bad = _make_sample_inputs(4)
    bad_feats = bad.features.copy()
    bad_feats[0, DISABLED_FEATURE_INDICES[0]] = 1.0
    bad_inp = CandidateGraphInputs(
        **{**bad.__dict__, "features": bad_feats},
    )
    eng = InferenceEngine(InferenceConfig(model_root=Path("/nonexistent_ontograph_models")))
    with pytest.raises(ValueError, match="Disabled v1 feature slots"):
        eng.rank(bad_inp, mode=RankingMode.LIGHT)


def test_fallback_paths_explicit_and_honest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sample = _make_sample_inputs(6)
    expected_c1 = compute_c1_baseline_score(sample.features)

    # Both learned bundles missing: fast -> light, graph -> light
    missing_root = tmp_path / "no_models"
    missing_root.mkdir()
    eng = InferenceEngine(InferenceConfig(model_root=missing_root))

    health = eng.health()
    assert health["light"].health_status == ModelHealth.READY
    assert health["fast"].health_status == ModelHealth.UNAVAILABLE
    assert health["graph"].health_status == ModelHealth.UNAVAILABLE

    s_light, m_light = eng.rank(sample, mode=RankingMode.LIGHT)
    np.testing.assert_allclose(s_light, expected_c1, atol=0.0)
    assert m_light.actual_ranker == "light_c1"
    assert m_light.degraded is False

    s_fast, m_fast = eng.rank(sample, mode=RankingMode.FAST)
    np.testing.assert_allclose(s_fast, expected_c1, atol=0.0)
    assert m_fast.requested_mode == "fast"
    assert m_fast.actual_ranker == "light_c1"
    assert m_fast.degraded is True
    assert m_fast.health_status == ModelHealth.DEGRADED
    assert m_fast.fallback_reason is not None and "fast_unavailable:" in m_fast.fallback_reason

    s_graph, m_graph = eng.rank(sample, mode=RankingMode.GRAPH)
    np.testing.assert_allclose(s_graph, expected_c1, atol=0.0)
    assert m_graph.requested_mode == "graph"
    assert m_graph.actual_ranker == "light_c1"
    assert m_graph.degraded is True
    assert m_graph.fallback_reason is not None
    assert "graph_unavailable:" in m_graph.fallback_reason
    assert "fast_unavailable:" in m_graph.fallback_reason

    # Non-finite score raised by ranker adapter triggers explicit degraded fallback
    def _boom_lgb(_inputs: CandidateGraphInputs) -> np.ndarray:
        raise RuntimeError("LightGBM produced non-finite prediction scores")

    monkeypatch.setattr(eng._lgb, "score", _boom_lgb)
    s_nf, m_nf = eng.rank(sample, mode=RankingMode.FAST)
    np.testing.assert_allclose(s_nf, expected_c1, atol=0.0)
    assert m_nf.degraded is True
    assert m_nf.actual_ranker == "light_c1"
    assert m_nf.fallback_reason is not None and "non-finite" in m_nf.fallback_reason


def test_graph_falls_back_to_fast_when_gnn_unavailable(tmp_path: Path) -> None:
    pytest.importorskip("lightgbm")
    lgb_dir = MODELS_ROOT / "lightgbm_lambdamart_s42_tuned"
    if not lgb_dir.is_dir():
        pytest.skip("LightGBM bundle not present")

    cfg = InferenceConfig(
        lightgbm_bundle_dir=lgb_dir,
        compact_gnn_bundle_dir=tmp_path / "missing_gnn",
    )
    eng = InferenceEngine(cfg)
    sample = _make_sample_inputs(8)
    scores, meta = eng.rank(sample, mode=RankingMode.GRAPH)
    assert scores.shape == (8,)
    assert np.all(np.isfinite(scores))
    assert meta.requested_mode == "graph"
    assert meta.actual_ranker == "lgb_tuned"
    assert meta.degraded is True
    assert meta.health_status == ModelHealth.DEGRADED
    assert meta.fallback_reason is not None and "graph_unavailable:" in meta.fallback_reason
    assert meta.protect_direct_anchors is False
    assert meta.anchor_retention_enforced is True

    # Warm reuse: second fast call must not reload weights
    _, meta2 = eng.rank(sample, mode=RankingMode.FAST)
    assert meta2.actual_ranker == "lgb_tuned"
    assert meta2.weights_load_ms == 0.0
    assert meta2.degraded is False


def test_no_pytorch_import_in_package_light_and_fast() -> None:
    code_import = """
import sys
import ontograph.inference
assert "torch" not in sys.modules, "torch imported on package import"
assert "lightgbm" not in sys.modules, "lightgbm imported on package import"
print("IMPORT_OK")
"""
    r0 = subprocess.run([sys.executable, "-c", code_import], capture_output=True, text=True)
    assert r0.returncode == 0, r0.stderr

    code_light = """
import sys
import numpy as np
from ontograph.inference import CandidateGraphInputs, InferenceConfig, InferenceEngine, RankingMode
from ontograph.training.schema import FEATURE_DIM
eng = InferenceEngine(InferenceConfig(model_root=None))
inp = CandidateGraphInputs(
    query_id="q",
    features=np.zeros((2, FEATURE_DIM), dtype=np.float32),
    file_ids=(1, 2),
    paths=("a.py", "b.py"),
    cand_to_node=np.array([0, 1], dtype=np.int32),
    node_kinds=np.zeros(2, dtype=np.int8),
    node_file_mask=np.ones(2, dtype=np.int8),
    node_to_cand=np.array([0, 1], dtype=np.int32),
    edge_src=np.zeros(0, dtype=np.int32),
    edge_dst=np.zeros(0, dtype=np.int32),
    edge_rel=np.zeros(0, dtype=np.int8),
    edge_conf=np.zeros(0, dtype=np.float32),
)
_, meta = eng.rank(inp, mode=RankingMode.LIGHT)
assert meta.actual_ranker == "light_c1"
assert "torch" not in sys.modules
assert "lightgbm" not in sys.modules
print("LIGHT_OK")
"""
    r1 = subprocess.run([sys.executable, "-c", code_light], capture_output=True, text=True)
    assert r1.returncode == 0, r1.stderr

    code_fast = f"""
import sys
from pathlib import Path
import numpy as np
from ontograph.inference import CandidateGraphInputs, InferenceConfig, InferenceEngine, RankingMode
from ontograph.training.schema import FEATURE_DIM
eng = InferenceEngine(InferenceConfig(model_root=Path({str(MODELS_ROOT)!r})))
inp = CandidateGraphInputs(
    query_id="q",
    features=np.zeros((3, FEATURE_DIM), dtype=np.float32),
    file_ids=(1, 2, 3),
    paths=("a.py", "b.py", "c.py"),
    cand_to_node=np.array([0, 1, 2], dtype=np.int32),
    node_kinds=np.zeros(3, dtype=np.int8),
    node_file_mask=np.ones(3, dtype=np.int8),
    node_to_cand=np.array([0, 1, 2], dtype=np.int32),
    edge_src=np.zeros(0, dtype=np.int32),
    edge_dst=np.zeros(0, dtype=np.int32),
    edge_rel=np.zeros(0, dtype=np.int8),
    edge_conf=np.zeros(0, dtype=np.float32),
)
_, meta = eng.rank(inp, mode=RankingMode.FAST)
assert "torch" not in sys.modules, f"torch imported in fast mode! ranker={{meta.actual_ranker}}"
assert meta.actual_ranker in ("lgb_tuned", "light_c1")
print("FAST_OK", meta.actual_ranker)
"""
    r2 = subprocess.run([sys.executable, "-c", code_fast], capture_output=True, text=True)
    assert r2.returncode == 0, r2.stderr


def test_inference_source_does_not_reference_corpora_or_checkpoints() -> None:
    inf_dir = REPO_ROOT / "src" / "ontograph" / "inference"
    forbidden_tokens = (
        "Corpus/",
        "test.parquet",
        "train.parquet",
        "validation.parquet",
        "best_checkpoint.pt",
        "PackedGraphDataset",
        "gt_cand_label",
        "gt_node_label",
        "/home/loki",
    )
    for py_file in sorted(inf_dir.glob("*.py")):
        src = py_file.read_text(encoding="utf-8")
        for tok in forbidden_tokens:
            if tok == "PackedGraphDataset" and py_file.name == "gnn_ranker.py":
                continue  # appears only in docstring saying "without PackedGraphDataset"
            assert tok not in src, f"Forbidden token {tok!r} found in {py_file.name}"


def test_cli_locate_smoke_all_modes_and_repo_untouched(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cache_dir = tmp_path / "cache"
    before = _snapshot_tree_digests(FIXTURE_REPO)
    sync(
        FIXTURE_REPO,
        SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache_dir),
    )

    modes: list[tuple[str, bool]] = [("light", True)]
    try:
        import lightgbm  # noqa: F401

        if (MODELS_ROOT / "lightgbm_lambdamart_s42_tuned").is_dir():
            modes.append(("fast", False))
    except ImportError:
        pass
    try:
        import torch  # noqa: F401

        if (MODELS_ROOT / "compact_typed_s42_full_v1").is_dir():
            modes.append(("graph", False))
    except ImportError:
        pass

    for mode, expect_light in modes:
        rc = cli_main(
            [
                "locate",
                str(FIXTURE_REPO),
                "--query",
                "orders submit route handler fails",
                "--mode",
                mode,
                "--model-dir",
                str(MODELS_ROOT),
                "--cache-dir",
                str(cache_dir),
                "--limit",
                "5",
                "--json",
            ]
        )
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["ranking"]["requested_mode"] == mode
        assert out["ranking"]["degraded"] is False
        assert out["total_pool_size"] > 0
        assert out["projected_edges"] > 0
        assert len(out["candidates"]) > 0
        if expect_light:
            assert out["ranking"]["actual_ranker"] == "light_c1"
        elif mode == "fast":
            assert out["ranking"]["actual_ranker"] == "lgb_tuned"
        else:
            assert out["ranking"]["actual_ranker"] == "compact_gnn"
        for c in out["candidates"]:
            assert (FIXTURE_REPO / c["path"]).is_file()
            assert np.isfinite(float(c["score"]))

        # Text output smoke check
        rc_txt = cli_main(
            [
                "locate",
                str(FIXTURE_REPO),
                "--query",
                "orders submit route handler fails",
                "--mode",
                mode,
                "--model-dir",
                str(MODELS_ROOT),
                "--cache-dir",
                str(cache_dir),
                "--limit",
                "3",
            ]
        )
        assert rc_txt == 0
        txt = capsys.readouterr().out
        assert f"mode={mode}" in txt

        # Determinism check
        rc2 = cli_main(
            [
                "locate",
                str(FIXTURE_REPO),
                "--query",
                "orders submit route handler fails",
                "--mode",
                mode,
                "--model-dir",
                str(MODELS_ROOT),
                "--cache-dir",
                str(cache_dir),
                "--limit",
                "5",
                "--json",
            ]
        )
        assert rc2 == 0
        out2: dict[str, Any] = json.loads(capsys.readouterr().out)
        assert [c["path"] for c in out2["candidates"]] == [c["path"] for c in out["candidates"]]
        assert [c["score"] for c in out2["candidates"]] == [c["score"] for c in out["candidates"]]

    after = _snapshot_tree_digests(FIXTURE_REPO)
    assert after == before, "Fixture repository was mutated by locate!"
