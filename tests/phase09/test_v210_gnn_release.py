"""Phase Q/R/S/T/X release gates for OntoGraph V2.1.0 bundled Pure-NumPy Compact GNN."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest

from ontograph.cli import main as cli_main
from ontograph.inference.artifacts import load_gnn_weights_numpy, verify_compact_gnn_bundle
from ontograph.inference.config import (
    InferenceConfig,
    RankingMode,
    resolve_compact_gnn_bundle_source,
)
from ontograph.inference.engine import InferenceEngine
from ontograph.inference.gnn_ranker import _SingleCaseAdapter
from ontograph.inference.numpy_gnn import build_numpy_model
from ontograph.inference.selftest import _build_selftest_inputs, run_gnn_self_test
from ontograph.runtime_manager import (
    BUNDLED_COMPACT_GNN_FILE_SHA256,
    verify_bundled_compact_gnn_digests,
)
from ontograph.training.batching import collate_graph_batch
from ontograph.training.features import compute_c1_baseline_score
from ontograph.training.gnn import GNNConfig

REPO_ROOT = Path(__file__).resolve().parents[2]
BUNDLED_GNN = REPO_ROOT / "src" / "ontograph" / "data" / "models" / "compact_typed_s42_full_v1"
FROZEN_GNN = REPO_ROOT / "artifacts" / "models" / "compact_typed_s42_full_v1"


def test_bundled_gnn_digests_and_untrusted_cwd_cannot_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert verify_bundled_compact_gnn_digests(BUNDLED_GNN) == BUNDLED_COMPACT_GNN_FILE_SHA256

    fake_cwd = tmp_path / "untrusted repo with spaces & café"
    evil_dir = fake_cwd / "artifacts" / "models" / "compact_typed_s42_full_v1"
    evil_dir.mkdir(parents=True)
    (evil_dir / "gnn_model_manifest.json").write_text('{"evil": true}', encoding="utf-8")

    monkeypatch.chdir(fake_cwd)
    for var in (
        "ONTOGRAPH_MODELS_DIR",
        "ONTOGRAPH_COMPACT_GNN_MODEL_DIR",
        "ONTOGRAPH_HOME",
        "ONTOGRAPH_ALLOW_CWD_MODELS",
        "XDG_DATA_HOME",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "empty_xdg"))

    bdir, source = resolve_compact_gnn_bundle_source(InferenceConfig())
    assert source == "bundled_package"
    assert bdir is not None and bdir.resolve() == BUNDLED_GNN.resolve()


def test_doctor_gnn_selftest_and_causal_ranking_proof() -> None:
    rep = run_gnn_self_test()
    assert rep["ok"] is True
    assert rep["state"] == "APPLIED"
    assert rep["model_source"] == "bundled_package"
    assert rep["parameter_count"] == 126_151
    assert rep["torch_loaded"] is False
    assert rep["scores_finite"] is True
    assert rep["delta_from_c1_max_abs"] > 0.1
    assert rep["lifecycle"]["AVAILABLE"] is True
    assert rep["lifecycle"]["VERIFIED"] is True
    assert rep["lifecycle"]["LOADED"] is True
    assert rep["lifecycle"]["EXECUTED"] is True
    assert rep["lifecycle"]["APPLIED"] is True

    proc = subprocess.run(
        [sys.executable, "-m", "ontograph.cli", "doctor", "--gnn", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    doc = json.loads(proc.stdout)
    assert doc["ok"] is True
    assert doc["gnn"]["state"] == "APPLIED"
    assert doc["gnn"]["torch_loaded"] is False

    # Causal proof: flipping final residual head weights flips final candidate order.
    inputs = _build_selftest_inputs()
    cfg = InferenceConfig(compact_gnn_bundle_dir=BUNDLED_GNN)
    eng = InferenceEngine(cfg)
    c1 = np.asarray(compute_c1_baseline_score(inputs.features), dtype=np.float32)
    gnn_scores, meta = eng.rank(inputs, mode=RankingMode.AUTO)
    assert meta.actual_ranker == "compact_gnn"
    tel = eng.gnn_telemetry()
    assert tel["gnn_invocation_count"] == 1
    assert tel["gnn_applied_count"] == 1
    assert tel["last_gnn_outcome"] == "APPLIED"
    assert int(np.argmax(gnn_scores)) != int(np.argmax(c1))

    bundle = verify_compact_gnn_bundle(BUNDLED_GNN, cfg)
    weights = load_gnn_weights_numpy(bundle)
    perturbed = {k: v.copy() for k, v in weights.items()}
    perturbed["score_head.4.weight"] = -perturbed["score_head.4.weight"]
    perturbed["score_head.4.bias"] = -perturbed["score_head.4.bias"]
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
    assert int(np.argmax(p_scores)) != int(np.argmax(gnn_scores))

    # Explicit light mode increments bypass counter cleanly without calling GNN.
    _, m_light = eng.rank(inputs, mode=RankingMode.LIGHT)
    assert m_light.actual_ranker == "light_c1"
    tel2 = eng.gnn_telemetry()
    assert tel2["gnn_bypass_count"] == 1
    assert tel2["last_gnn_outcome"] == "BYPASSED"


def test_doctor_gnn_fails_on_missing_or_tampered_model(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing_root = tmp_path / "missing_models"
    missing_root.mkdir()
    rc = cli_main(["doctor", "--gnn", "--model-dir", str(missing_root), "--json"])
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False
    assert out["gnn"]["state"] == "FAILED"

    bad_root = tmp_path / "tampered_models"
    bad_bundle = bad_root / "compact_typed_s42_full_v1"
    shutil.copytree(BUNDLED_GNN, bad_bundle)
    (bad_bundle / "ontograph_compact.npz").write_bytes(b"corrupt")
    rc2 = cli_main(["doctor", "--gnn", "--model-dir", str(bad_root), "--json"])
    assert rc2 == 1
    out2 = json.loads(capsys.readouterr().out)
    assert out2["ok"] is False
    assert out2["gnn"]["state"] == "FAILED"


def test_archive_hygiene_negative_release_gates(tmp_path: Path) -> None:
    from scripts.verify_release_install import (
        BUNDLED_GNN_PREFIX,
        check_archive_hygiene,
    )

    good_whl = tmp_path / "good.whl"
    with zipfile.ZipFile(good_whl, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(BUNDLED_GNN.iterdir()):
            zf.write(p, arcname=f"{BUNDLED_GNN_PREFIX}{p.name}")
    res = check_archive_hygiene(good_whl)
    assert res["bundled_gnn_verified"] is True
    assert res["bundled_gnn_file_count"] == 9

    # Missing weights wheel must fail
    missing_whl = tmp_path / "missing.whl"
    with zipfile.ZipFile(missing_whl, "w") as zf:
        zf.writestr("ontograph/__init__.py", "__version__ = '2.1.0'\n")
    with pytest.raises(SystemExit):
        check_archive_hygiene(missing_whl)

    # Tampered model digest wheel must fail
    tampered_whl = tmp_path / "tampered.whl"
    with zipfile.ZipFile(tampered_whl, "w") as zf:
        for p in sorted(BUNDLED_GNN.iterdir()):
            data = b"bad" if p.name == "ontograph_compact.npz" else p.read_bytes()
            zf.write(p, arcname=f"{BUNDLED_GNN_PREFIX}{p.name}") if data != b"bad" else zf.writestr(
                f"{BUNDLED_GNN_PREFIX}{p.name}", data
            )
    with pytest.raises(SystemExit):
        check_archive_hygiene(tampered_whl)

    # Duplicate .safetensors wheel must fail
    dup_whl = tmp_path / "dup.whl"
    with zipfile.ZipFile(dup_whl, "w") as zf:
        for p in sorted(BUNDLED_GNN.iterdir()):
            zf.write(p, arcname=f"{BUNDLED_GNN_PREFIX}{p.name}")
        zf.writestr(f"{BUNDLED_GNN_PREFIX}ontograph_compact.safetensors", b"dup")
    with pytest.raises(SystemExit):
        check_archive_hygiene(dup_whl)

    # Unpinned .npz outside model dir must fail
    extra_whl = tmp_path / "extra.whl"
    with zipfile.ZipFile(extra_whl, "w") as zf:
        for p in sorted(BUNDLED_GNN.iterdir()):
            zf.write(p, arcname=f"{BUNDLED_GNN_PREFIX}{p.name}")
        zf.writestr("ontograph/leak.npz", b"extra")
    with pytest.raises(SystemExit):
        check_archive_hygiene(extra_whl)
