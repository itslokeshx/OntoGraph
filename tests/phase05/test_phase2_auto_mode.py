from __future__ import annotations

import json
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.cli import main as cli_main
from ontograph.context_packing.packers import pack_bug_localization
from ontograph.inference import (
    CandidateGraphInputs,
    InferenceConfig,
    InferenceEngine,
    ModelHealth,
    RankingMode,
)
from ontograph.inference.config import (
    DEFAULT_COMPACT_GNN_BUNDLE_REL,
    DEFAULT_LIGHTGBM_BUNDLE_REL,
)
from ontograph.mcp.client_configs import generate_client_config
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_get_index_status, handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import IndexStatusArgs, LocateBugArgs
from ontograph.training.features import compute_c1_baseline_score
from ontograph.training.schema import (
    DISABLED_FEATURE_INDICES,
    FEATURE_DIM,
    SLOT_BM25_NORM,
    SLOT_BM25_RECIP_RANK,
    SLOT_IS_DIRECT_ANCHOR,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MODELS_ROOT = REPO_ROOT / "artifacts" / "models"
LGB_BUNDLE = MODELS_ROOT / DEFAULT_LIGHTGBM_BUNDLE_REL
GNN_BUNDLE = MODELS_ROOT / DEFAULT_COMPACT_GNN_BUNDLE_REL


def _sample(n: int = 6) -> CandidateGraphInputs:
    feats = np.zeros((n, FEATURE_DIM), dtype=np.float32)
    for i in range(n):
        feats[i, SLOT_BM25_NORM] = float(n - i) / float(max(1, n))
        feats[i, SLOT_BM25_RECIP_RANK] = 1.0 / float(i + 1)
        feats[i, SLOT_IS_DIRECT_ANCHOR] = 1.0 if i == 0 else 0.0
    for d in DISABLED_FEATURE_INDICES:
        feats[:, d] = 0.0
    c2n = np.arange(n, dtype=np.int32)
    edge_src = np.array([0, 1], dtype=np.int32) if n >= 2 else np.zeros(0, dtype=np.int32)
    edge_dst = np.array([1, 0], dtype=np.int32) if n >= 2 else np.zeros(0, dtype=np.int32)
    edge_rel = np.array([1, 10], dtype=np.int8) if n >= 2 else np.zeros(0, dtype=np.int8)
    edge_conf = np.array([0.8, 0.8], dtype=np.float32) if n >= 2 else np.zeros(0, dtype=np.float32)
    return CandidateGraphInputs(
        query_id="auto_q",
        features=feats,
        file_ids=tuple(i + 1 for i in range(n)),
        paths=tuple(f"src/f{i}.py" for i in range(n)),
        cand_to_node=c2n,
        node_kinds=np.zeros(n, dtype=np.int8),
        node_file_mask=np.ones(n, dtype=np.int8),
        node_to_cand=c2n.copy(),
        edge_src=edge_src,
        edge_dst=edge_dst,
        edge_rel=edge_rel,
        edge_conf=edge_conf,
    )


def _make_repo(tmp_path: Path, name: str) -> tuple[Path, Path]:
    repo = tmp_path / name
    cache = tmp_path / f"{name}_cache"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "svc.py").write_text("def check_auth(tok):\n    return bool(tok)\n", encoding="utf-8")
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    return repo, cache


def _extract(res: Any) -> dict[str, Any]:
    if res.structured_content is not None:
        return dict(res.structured_content)
    return dict(json.loads(res.content[0].text))


def test_auto_zero_ml_and_explicit_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty_models = tmp_path / "empty_models"
    empty_models.mkdir()
    sample = _sample(5)
    expected_c1 = compute_c1_baseline_score(sample.features)

    monkeypatch.setattr("ontograph.inference.engine._module_available", lambda _m: False)
    eng = InferenceEngine(InferenceConfig(model_root=empty_models))
    assert eng.config.default_mode == RankingMode.AUTO
    assert eng.active_ranker is None

    s_auto, m_auto = eng.rank(sample)
    np.testing.assert_allclose(s_auto, expected_c1, atol=0.0)
    assert m_auto.requested_mode == "auto"
    assert m_auto.actual_ranker == "light_c1"
    assert m_auto.degraded is False
    assert m_auto.health_status == ModelHealth.READY
    assert m_auto.fallback_reason is None
    assert m_auto.selection_reason is not None
    assert m_auto.selection_reason.startswith("auto_selected_light_c1:")
    assert eng.active_ranker == "light_c1"

    s_light, m_light = eng.rank(sample, mode=RankingMode.LIGHT)
    np.testing.assert_allclose(s_light, expected_c1, atol=0.0)
    assert m_light.degraded is False
    assert m_light.selection_reason == "explicit_light"

    _, m_fast = eng.rank(sample, mode=RankingMode.FAST)
    assert m_fast.requested_mode == "fast"
    assert m_fast.actual_ranker == "light_c1"
    assert m_fast.degraded is True
    assert m_fast.health_status == ModelHealth.DEGRADED
    assert m_fast.fallback_reason is not None

    _, m_graph = eng.rank(sample, mode=RankingMode.GRAPH)
    assert m_graph.requested_mode == "graph"
    assert m_graph.actual_ranker == "light_c1"
    assert m_graph.degraded is True
    assert m_graph.health_status == ModelHealth.DEGRADED
    assert m_graph.fallback_reason is not None

    repo, cache = _make_repo(tmp_path, "auto_mcp_zero")
    st = MCPAppState(MCPServerConfig(workspace=repo, cache_dir=cache, model_root=empty_models))
    try:
        idx_before = _extract(handle_get_index_status(st, IndexStatusArgs()))
        caps_b = idx_before["caps"]
        assert caps_b["default"] == "auto"
        assert caps_b["active_ranker"] is None
        assert "auto" in caps_b["modes"] and "light" in caps_b["modes"]
        for rk in ("light", "fast", "graph"):
            ent = caps_b["rankers"][rk]
            for k in (
                "runtime_available",
                "bundle_available",
                "bundle_verified",
                "loaded",
                "active",
            ):
                assert k in ent
        assert caps_b["rankers"]["fast"]["loaded"] is False
        assert caps_b["rankers"]["graph"]["loaded"] is False

        lb_auto = _extract(handle_locate_bug(st, LocateBugArgs(query="check_auth")))
        assert lb_auto["mode"] == "auto"
        assert lb_auto["ranker"] == "light_c1"
        assert lb_auto["deg"] is False
        assert lb_auto.get("sel", "").startswith("auto_selected_light_c1:")
        assert "fb" not in lb_auto

        lb_fast = _extract(handle_locate_bug(st, LocateBugArgs(query="check_auth", mode="fast")))
        assert lb_fast["ranker"] == "light_c1"
        assert lb_fast["deg"] is True
        assert lb_fast.get("fb")

        idx_after = _extract(handle_get_index_status(st, IndexStatusArgs()))
        assert idx_after["caps"]["active_ranker"] == "light_c1"
        assert idx_after["caps"]["rankers"]["light"]["active"] is True
        assert idx_after["caps"]["rankers"]["fast"]["active"] is False
    finally:
        st.close()


def test_auto_corrupted_schema_mismatch_and_runtime_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not (LGB_BUNDLE.is_dir() and GNN_BUNDLE.is_dir()):
        pytest.skip("Model bundles not present")

    sample = _sample(5)
    bad_gnn_root = tmp_path / "corrupt_gnn_root"
    bad_gnn = bad_gnn_root / DEFAULT_COMPACT_GNN_BUNDLE_REL
    shutil.copytree(GNN_BUNDLE, bad_gnn)
    (bad_gnn / "gnn_config.json").write_text("{corrupt", encoding="utf-8")

    monkeypatch.setattr("ontograph.inference.engine._module_available", lambda _m: True)
    eng_c = InferenceEngine(
        InferenceConfig(
            compact_gnn_bundle_dir=bad_gnn,
            lightgbm_bundle_dir=tmp_path / "missing_lgb",
        )
    )
    h_c = eng_c.health()
    assert h_c["graph"].runtime_available is True
    assert h_c["graph"].bundle_available is True
    assert h_c["graph"].bundle_verified is False
    assert h_c["graph"].loaded is False
    assert h_c["fast"].bundle_available is False
    _, m_c = eng_c.rank(sample)
    assert m_c.actual_ranker == "light_c1"
    assert m_c.degraded is True
    assert m_c.fallback_reason is not None and "graph_bundle_invalid:" in m_c.fallback_reason

    mis_root = tmp_path / "mismatch_root"
    mis_gnn = mis_root / DEFAULT_COMPACT_GNN_BUNDLE_REL
    shutil.copytree(GNN_BUNDLE, mis_gnn)
    fschema_p = mis_gnn / "gnn_feature_schema.json"
    fd = json.loads(fschema_p.read_text(encoding="utf-8"))
    fd["schema_version"] = "invalid-v99"
    fschema_p.write_text(json.dumps(fd), encoding="utf-8")

    eng_m = InferenceEngine(
        InferenceConfig(
            compact_gnn_bundle_dir=mis_gnn,
            lightgbm_bundle_dir=tmp_path / "missing_lgb",
        )
    )
    assert eng_m.health()["graph"].bundle_verified is False
    _, m_m = eng_m.rank(sample)
    assert m_m.actual_ranker == "light_c1"
    assert m_m.degraded is True
    assert m_m.fallback_reason is not None and "graph_bundle_invalid:" in m_m.fallback_reason

    def _boom(_inputs: CandidateGraphInputs) -> np.ndarray:
        raise RuntimeError("simulated inference crash")

    eng_rt = InferenceEngine(
        InferenceConfig(
            compact_gnn_bundle_dir=GNN_BUNDLE,
            lightgbm_bundle_dir=tmp_path / "missing_lgb",
        )
    )
    monkeypatch.setattr(eng_rt._gnn, "score", _boom)
    _, m_rt = eng_rt.rank(sample)
    assert m_rt.actual_ranker == "light_c1"
    assert m_rt.degraded is True
    assert m_rt.fallback_reason is not None and "graph_runtime_error:" in m_rt.fallback_reason

    repo, cache = _make_repo(tmp_path, "rt_pack_repo")
    st = MCPAppState(
        MCPServerConfig(
            workspace=repo,
            cache_dir=cache,
            gnn_dir=GNN_BUNDLE,
            lightgbm_dir=tmp_path / "missing_lgb",
        )
    )
    try:
        eng_s = st.get_bug_engine()
        monkeypatch.setattr(eng_s._gnn, "score", _boom)
        loc = eng_s.locate(repo, query="check_auth", cache_dir=cache)
        doc, _raw, _ = pack_bug_localization(loc)
        assert doc["deg"] is True
        assert doc["fb"] == "model_runtime_error_using_light_c1"
        assert doc["ranker"] == "light_c1"
    finally:
        st.close()


def test_auto_with_real_models_priority_resource_budget_and_concurrency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("torch")
    pytest.importorskip("lightgbm")
    if not (LGB_BUNDLE.is_dir() and GNN_BUNDLE.is_dir()):
        pytest.skip("Model bundles not present")

    sample = _sample(8)

    eng_both = InferenceEngine(InferenceConfig(model_root=MODELS_ROOT))
    h0 = eng_both.health()
    assert h0["graph"].runtime_available is True and h0["graph"].bundle_verified is True
    assert h0["graph"].loaded is False and h0["fast"].loaded is False
    assert eng_both.active_ranker is None

    s1, m1 = eng_both.rank(sample)
    assert m1.requested_mode == "auto"
    assert m1.actual_ranker == "compact_gnn"
    assert m1.degraded is False
    assert m1.health_status == ModelHealth.READY
    assert m1.selection_reason == "auto_selected_compact_gnn"
    assert eng_both._gnn.loaded is True
    assert eng_both._lgb.loaded is False
    assert eng_both.active_ranker == "compact_gnn"

    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(eng_both.rank, sample) for _ in range(8)]
        outs = [f.result() for f in futs]
    for scores, meta in outs:
        np.testing.assert_allclose(scores, s1, atol=0.0)
        assert meta.actual_ranker == "compact_gnn"
        assert meta.weights_load_ms == 0.0
        assert meta.degraded is False

    eng_gnn_only = InferenceEngine(
        InferenceConfig(
            compact_gnn_bundle_dir=GNN_BUNDLE,
            lightgbm_bundle_dir=tmp_path / "no_lgb",
        )
    )
    _, mg = eng_gnn_only.rank(sample)
    assert mg.actual_ranker == "compact_gnn"
    assert mg.degraded is False

    eng_lgb_only = InferenceEngine(
        InferenceConfig(
            compact_gnn_bundle_dir=tmp_path / "no_gnn",
            lightgbm_bundle_dir=LGB_BUNDLE,
        )
    )
    _, ml = eng_lgb_only.rank(sample)
    assert ml.actual_ranker == "lgb_tuned"
    assert ml.degraded is False
    assert ml.selection_reason == "auto_selected_lgb_tuned:gnn_bundle_missing"

    eng_dis = InferenceEngine(InferenceConfig(model_root=MODELS_ROOT, allow_gnn=False))
    _, md = eng_dis.rank(sample)
    assert md.actual_ranker == "lgb_tuned"
    assert md.degraded is False
    assert md.selection_reason == "auto_selected_lgb_tuned:gnn_disabled_by_policy"
    assert eng_dis._gnn.loaded is False

    eng_nodes = InferenceEngine(InferenceConfig(model_root=MODELS_ROOT, max_gnn_nodes=2))
    _, mn = eng_nodes.rank(sample)
    assert mn.actual_ranker == "lgb_tuned"
    assert mn.degraded is False
    assert mn.selection_reason == "auto_selected_lgb_tuned:gnn_resource_budget_nodes"
    assert eng_nodes._gnn.loaded is False

    eng_edges = InferenceEngine(InferenceConfig(model_root=MODELS_ROOT, max_gnn_edges=0))
    _, me = eng_edges.rank(sample)
    assert me.actual_ranker == "lgb_tuned"
    assert me.degraded is False
    assert me.selection_reason == "auto_selected_lgb_tuned:gnn_resource_budget_edges"
    assert eng_edges._gnn.loaded is False

    def _boom_gnn(_inputs: CandidateGraphInputs) -> np.ndarray:
        raise RuntimeError("gnn forward boom")

    eng_fb = InferenceEngine(InferenceConfig(model_root=MODELS_ROOT))
    monkeypatch.setattr(eng_fb._gnn, "score", _boom_gnn)
    _, mfb = eng_fb.rank(sample)
    assert mfb.actual_ranker == "lgb_tuned"
    assert mfb.degraded is True
    assert mfb.fallback_reason is not None and "graph_runtime_error:" in mfb.fallback_reason
    assert eng_fb.active_ranker == "lgb_tuned"


def test_gnn_npz_requires_torch_and_non_bug_stays_ml_free() -> None:
    if not GNN_BUNDLE.is_dir():
        pytest.skip("GNN bundle not present")
    probe_np = f"""
import sys
from pathlib import Path
import numpy as np
from ontograph.inference.config import InferenceConfig
from ontograph.inference.gnn_ranker import CompactGNNRanker
from ontograph.inference.contracts import CandidateGraphInputs
from ontograph.training.schema import FEATURE_DIM
sys.modules["torch"] = None
r = CompactGNNRanker(InferenceConfig(compact_gnn_bundle_dir=Path({str(GNN_BUNDLE)!r})))
assert r.backend == "numpy"
r.load()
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
scores = r.score(inp)
assert scores.shape == (2,)
assert sys.modules.get("torch") is None
print("NUMPY_GNN_TORCH_FREE_OK")
"""
    p_np = subprocess.run([sys.executable, "-c", probe_np], capture_output=True, text=True)
    assert p_np.returncode == 0, p_np.stderr
    assert "NUMPY_GNN_TORCH_FREE_OK" in p_np.stdout

    probe_torch = f"""
import os
import sys
from pathlib import Path
os.environ["ONTOGRAPH_GNN_BACKEND"] = "torch"
from ontograph.inference.config import InferenceConfig
from ontograph.inference.gnn_ranker import CompactGNNRanker
from ontograph.inference.contracts import ArtifactVerificationError
sys.modules["torch"] = None
r = CompactGNNRanker(InferenceConfig(compact_gnn_bundle_dir=Path({str(GNN_BUNDLE)!r})))
assert r.backend == "torch"
try:
    r.load()
except ArtifactVerificationError as exc:
    assert "torch" in str(exc).lower()
    print("TORCH_REQUIRED_OK")
else:
    raise SystemExit("Expected ArtifactVerificationError when torch backend lacks torch")
"""
    p = subprocess.run([sys.executable, "-c", probe_torch], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert "TORCH_REQUIRED_OK" in p.stdout

    probe_auto_np = f"""
import sys
from pathlib import Path
import numpy as np
from ontograph.inference.config import InferenceConfig
from ontograph.inference.engine import InferenceEngine
from ontograph.inference.contracts import CandidateGraphInputs
from ontograph.training.schema import FEATURE_DIM
sys.modules["torch"] = None
eng = InferenceEngine(InferenceConfig(model_root=Path({str(MODELS_ROOT)!r})))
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
_, meta = eng.rank(inp)
assert meta.degraded is False
assert meta.actual_ranker == "compact_gnn"
print("NO_TORCH_AUTO_OK", meta.actual_ranker)
"""
    p2 = subprocess.run([sys.executable, "-c", probe_auto_np], capture_output=True, text=True)
    assert p2.returncode == 0, p2.stderr
    assert "NO_TORCH_AUTO_OK" in p2.stdout


def test_doctor_and_backward_compatible_cli_and_mcp_configs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, _cache = _make_repo(tmp_path, "doc_repo")
    cfg_def = MCPServerConfig(workspace=repo)
    assert cfg_def.default_bug_mode == "auto"
    for explicit in ("auto", "graph", "fast", "light"):
        assert MCPServerConfig(workspace=repo, default_bug_mode=explicit).default_bug_mode == (
            explicit
        )

    cc_def = generate_client_config("generic", repo)
    assert '"auto"' in cc_def.content
    cc_fast = generate_client_config("generic", repo, bug_mode="fast")
    assert '"fast"' in cc_fast.content

    rc = cli_main(["doctor", "--mcp", "--json"])
    assert rc == 0
    doc = json.loads(capsys.readouterr().out)
    mcp_info = doc["mcp"]
    assert mcp_info["default_bug_mode"] == "auto"
    assert mcp_info["active_ranker"] is None
    assert mcp_info["compact_gnn_numpy_torch_free"] is True
    for rk in ("light", "fast", "graph"):
        ent = mcp_info["rankers"][rk]
        for k in (
            "runtime_available",
            "bundle_available",
            "bundle_verified",
            "loaded",
            "active",
        ):
            assert k in ent
    assert mcp_info["rankers"]["fast"]["loaded"] is False
    assert mcp_info["rankers"]["graph"]["loaded"] is False
