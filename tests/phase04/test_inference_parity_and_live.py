"""Live feature parity & >=100-case validation numerical parity tests (Phase 4A)."""

from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path

import numpy as np
import pytest

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.inference import (
    CandidateGraphInputs,
    InferenceConfig,
    InferenceEngine,
    RankingMode,
    build_alignment_arrays,
    deterministic_rank_order,
)
from ontograph.inference.artifacts import verify_compact_gnn_bundle
from ontograph.inference.gnn_ranker import CompactGNNRanker
from ontograph.inference.lightgbm_ranker import LightGBMRanker
from ontograph.retrieval.contracts import RetrievalProfile, RetrievalRequest
from ontograph.retrieval.query_compaction import compact_query_text
from ontograph.retrieval.service import RetrievalService
from ontograph.training.batching import batch_inputs_to_torch, collate_graph_batch
from ontograph.training.features import FeaturePreprocessor
from ontograph.training.gnn import GNNConfig, build_model
from ontograph.training.metrics import per_case_metrics_from_ranks, ranks_from_scores
from ontograph.training.schema import DISABLED_FEATURE_INDICES, FEATURE_DIM

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_REPO = REPO_ROOT / "tests" / "fixtures" / "full_stack_web"
MODELS_ROOT = REPO_ROOT / "artifacts" / "models"
VAL_SHARDS_DIR = (
    REPO_ROOT
    / "data"
    / "phase03"
    / "release_OntoGraph_20K_graphs_v1"
    / "shards"
    / "validation"
)
LGB_VAL_PER_CASE = (
    REPO_ROOT
    / "artifacts"
    / "reports"
    / "lightgbm_lambdamart_s42_tuned"
    / "lightgbm_per_case_val.json"
)


def _load_validation_cases(limit: int = 150) -> list[tuple[CandidateGraphInputs, np.ndarray]]:
    """Load `limit` verified validation cases (strictly validation, never held-out test)."""
    shards = sorted(VAL_SHARDS_DIR.glob("*.tar.gz"))
    if not shards:
        return []
    cases: list[tuple[CandidateGraphInputs, np.ndarray]] = []
    # Sample evenly across shards for representative graph-size diversity.
    for sh in shards:
        if len(cases) >= limit:
            break
        with tarfile.open(sh, "r:gz") as tf:
            by_id: dict[str, dict[str, bytes]] = {}
            for m in tf.getmembers():
                if not m.isfile() or "/" not in m.name:
                    continue
                cid, fname = m.name.split("/", 1)
                if fname in ("features.npz", "alignment_and_labels.npz", "features.manifest.json"):
                    ef = tf.extractfile(m)
                    if ef is not None:
                        by_id.setdefault(cid, {})[fname] = ef.read()
        for cid in sorted(by_id.keys()):
            if len(cases) >= limit:
                break
            entry = by_id[cid]
            if len(entry) != 3:
                continue
            fman = json.loads(entry["features.manifest.json"])
            with np.load(io.BytesIO(entry["features.npz"]), allow_pickle=False) as fz:
                feats = fz["features"].astype(np.float32)
                nk = fz["node_kinds"].astype(np.int8)
                nfm = fz["file_mask"].astype(np.int8)
                es = fz["edge_src"].astype(np.int32)
                ed = fz["edge_dst"].astype(np.int32)
                er = fz["edge_rel"].astype(np.int8)
                ec = fz["edge_conf"].astype(np.float32)
            with np.load(io.BytesIO(entry["alignment_and_labels.npz"]), allow_pickle=False) as az:
                c2n = az["cand_to_proj_node"].astype(np.int32)
                n2c = az["node_to_cand_idx"].astype(np.int32)
                gt_labels = az["gt_cand_label"].astype(np.int8)
            inp = CandidateGraphInputs(
                query_id=cid,
                features=feats,
                file_ids=tuple(int(x) for x in fman["file_ids"]),
                paths=tuple(str(p) for p in fman["paths"]),
                cand_to_node=c2n,
                node_kinds=nk,
                node_file_mask=nfm,
                node_to_cand=n2c,
                edge_src=es,
                edge_dst=ed,
                edge_rel=er,
                edge_conf=ec,
            )
            inp.validate()
            cases.append((inp, gt_labels))
    return cases


def test_live_feature_and_graph_parity_matches_phase03_pipeline(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    sync(
        FIXTURE_REPO,
        SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache_dir),
    )
    query = "orders submit route handler"
    compacted = compact_query_text(query).text

    # Frozen Phase 3 graph generation call path
    svc = RetrievalService()
    req = RetrievalRequest(
        workspace_root=str(FIXTURE_REPO),
        cache_dir=str(cache_dir),
        query_text=compacted,
        profile=RetrievalProfile.DEFAULT,
        include_tests=False,
        include_docs=False,
        enable_semantic=False,
        deadline_ms=1500.0,
        limit=10,
    )
    resp, _packed, feat_bundle = svc.retrieve(
        req,
        emit_projection=True,
        emit_features=True,
        include_reverse_edges=True,
        deterministic_offline=True,
    )
    assert feat_bundle is not None
    ref_feats = np.asarray(feat_bundle["features"], dtype=np.float32)
    ref_fman = feat_bundle["manifest"]
    ref_proj = feat_bundle["projection"]
    ref_c2n, ref_n2c = build_alignment_arrays(
        ref_fman["file_ids"], ref_proj.node_file_ids, ref_proj.file_mask
    )

    assert ref_feats.shape[1] == FEATURE_DIM
    assert float(np.max(np.abs(ref_feats[:, list(DISABLED_FEATURE_INDICES)]))) == 0.0

    # Production InferenceEngine live path
    from ontograph.inference.contracts import build_inputs_from_retrieval

    prod_inputs = build_inputs_from_retrieval(query_id=resp.request_id, feature_bundle=feat_bundle)
    assert prod_inputs.num_candidates > 0
    assert prod_inputs.num_nodes > 0
    assert prod_inputs.num_edges > 0
    np.testing.assert_array_equal(prod_inputs.features, ref_feats)
    assert prod_inputs.file_ids == tuple(int(x) for x in ref_fman["file_ids"])
    assert prod_inputs.paths == tuple(str(p) for p in ref_fman["paths"])
    np.testing.assert_array_equal(prod_inputs.cand_to_node, ref_c2n)
    np.testing.assert_array_equal(prod_inputs.node_to_cand, ref_n2c)
    np.testing.assert_array_equal(prod_inputs.node_kinds, np.asarray(ref_proj.node_kinds))
    np.testing.assert_array_equal(prod_inputs.node_file_mask, np.asarray(ref_proj.file_mask))
    np.testing.assert_array_equal(prod_inputs.edge_src, np.asarray(ref_proj.edge_src))
    np.testing.assert_array_equal(prod_inputs.edge_dst, np.asarray(ref_proj.edge_dst))
    np.testing.assert_array_equal(prod_inputs.edge_rel, np.asarray(ref_proj.edge_rel))
    np.testing.assert_array_equal(prod_inputs.edge_conf, np.asarray(ref_proj.edge_conf))

    # End-to-end locate matches direct rank() on identical live inputs
    eng = InferenceEngine(InferenceConfig(model_root=Path("/nonexistent_models")))
    loc = eng.locate(FIXTURE_REPO, query=query, mode=RankingMode.LIGHT, cache_dir=cache_dir)
    assert loc.total_pool_size == prod_inputs.num_candidates
    assert loc.projected_nodes == prod_inputs.num_nodes
    assert loc.projected_edges == prod_inputs.num_edges
    scores, _ = eng.rank(prod_inputs, mode=RankingMode.LIGHT)
    order = deterministic_rank_order(scores)
    assert [c.file_id for c in loc.candidates] == [prod_inputs.file_ids[i] for i in order[:10]]


@pytest.mark.skipif(not VAL_SHARDS_DIR.is_dir(), reason="Validation shards not present locally")
def test_lightgbm_numerical_parity_over_150_validation_cases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lgb = pytest.importorskip("lightgbm")
    lgb_dir = MODELS_ROOT / "lightgbm_lambdamart_s42_tuned"
    if not lgb_dir.is_dir():
        pytest.skip("LightGBM bundle not present locally")

    cases = _load_validation_cases(limit=150)
    assert len(cases) >= 100

    cfg = InferenceConfig(lightgbm_bundle_dir=lgb_dir, cpu_threads=2)
    ranker = LightGBMRanker(cfg)
    bundle = ranker.load()
    ref_booster = lgb.Booster(model_file=str(lgb_dir / "lightgbm_model.txt"))

    # Confirm LightGBM receives raw unnormalized features (spy on predict input).
    seen_raw: list[np.ndarray] = []
    orig_predict = ranker._booster.predict

    def _spy_predict(x: np.ndarray, **kwargs: object) -> np.ndarray:
        seen_raw.append(np.asarray(x, dtype=np.float32).copy())
        return orig_predict(x, **kwargs)

    monkeypatch.setattr(ranker._booster, "predict", _spy_predict)

    saved_per_case: dict[str, dict[str, float]] = {}
    if LGB_VAL_PER_CASE.is_file():
        for row in json.loads(LGB_VAL_PER_CASE.read_text(encoding="utf-8")):
            saved_per_case[str(row["instance_id"])] = row

    max_diff = 0.0
    max_metric_diff = 0.0
    for inp, gt_labels in cases:
        prod_scores = ranker.score(inp)
        np.testing.assert_array_equal(seen_raw[-1], inp.features)
        ref_scores = np.asarray(
            ref_booster.predict(inp.features, num_iteration=bundle.best_iteration, num_threads=2),
            dtype=np.float32,
        )
        diff = float(np.max(np.abs(prod_scores - ref_scores))) if prod_scores.size else 0.0
        max_diff = max(max_diff, diff)
        assert deterministic_rank_order(prod_scores).tolist() == (
            deterministic_rank_order(ref_scores).tolist()
        )
        if inp.query_id in saved_per_case:
            ref_row = saved_per_case[inp.query_id]
            gold_count = int(ref_row["gold_count"])
            gold_ranks, in_pool = ranks_from_scores(
                prod_scores, gt_labels, total_gold_count=gold_count
            )
            m = per_case_metrics_from_ranks(
                gold_ranks=gold_ranks,
                gold_count=gold_count,
                in_pool_count=in_pool,
            )
            max_metric_diff = max(
                max_metric_diff,
                abs(float(m["ndcg@10"]) - float(ref_row["ndcg@10"])),
                abs(float(m["mrr"]) - float(ref_row["mrr"])),
            )

    assert max_diff <= 1e-5, f"LightGBM max_abs_diff={max_diff}"
    assert max_metric_diff <= 1e-5, f"LightGBM val metric drift={max_metric_diff}"


@pytest.mark.skipif(not VAL_SHARDS_DIR.is_dir(), reason="Validation shards not present locally")
def test_compact_gnn_numerical_parity_over_150_validation_cases() -> None:
    torch = pytest.importorskip("torch")
    pytest.importorskip("safetensors")
    gnn_dir = MODELS_ROOT / "compact_typed_s42_full_v1"
    if not gnn_dir.is_dir():
        pytest.skip("Compact GNN bundle not present locally")

    cases = _load_validation_cases(limit=150)
    assert len(cases) >= 100

    # Production NPZ & Safetensors rankers
    r_npz = CompactGNNRanker(
        InferenceConfig(compact_gnn_bundle_dir=gnn_dir, prefer_safetensors=False, cpu_threads=2)
    )
    r_st = CompactGNNRanker(
        InferenceConfig(compact_gnn_bundle_dir=gnn_dir, prefer_safetensors=True, cpu_threads=2)
    )
    b_npz = r_npz.load()
    r_st.load()

    # Independent reference reconstruction from raw bundle files
    verified = verify_compact_gnn_bundle(gnn_dir, InferenceConfig(compact_gnn_bundle_dir=gnn_dir))
    prep_doc = json.loads((gnn_dir / "gnn_preprocessing.json").read_text(encoding="utf-8"))
    ref_prep = FeaturePreprocessor.from_dict(prep_doc)
    assert ref_prep.digest() == b_npz.preprocessor.digest()
    cfg_doc = json.loads((gnn_dir / "gnn_config.json").read_text(encoding="utf-8"))
    ref_cfg = GNNConfig.from_dict(cfg_doc["model_config"])
    ref_model = build_model(ref_cfg)
    with np.load(gnn_dir / "ontograph_compact.npz", allow_pickle=False) as z:
        ref_sd = {k: torch.from_numpy(z[k].copy()) for k in z.files}
    ref_model.load_state_dict(ref_sd, strict=True)
    ref_model.eval()
    assert verified.weights_format == "npz"

    class _RefCase:
        def __init__(self, inp: CandidateGraphInputs) -> None:
            self.instance_id = inp.query_id
            self.cand_features = inp.features
            self.cand_to_node = inp.cand_to_node
            self.node_kinds = inp.node_kinds
            self.node_file_mask = inp.node_file_mask
            self.node_to_cand = inp.node_to_cand
            self.edge_src = inp.edge_src
            self.edge_dst = inp.edge_dst
            self.edge_rel = inp.edge_rel
            self.edge_conf = inp.edge_conf
            self.cand_labels = np.zeros(inp.num_candidates, dtype=np.int8)

        def get_case(self, _idx: int) -> _RefCase:
            return self

    max_diff_ref = 0.0
    max_diff_st = 0.0
    for inp, _gt in cases:
        s_npz = r_npz.score(inp)
        s_st = r_st.score(inp)
        rc = _RefCase(inp)
        bi, _ = collate_graph_batch(
            rc, [0], ref_prep, relation_mode="typed", use_edge_conf=ref_cfg.use_edge_conf
        )
        ti = batch_inputs_to_torch(bi, torch.device("cpu"))
        with torch.inference_mode():
            s_ref = ref_model(ti).detach().cpu().numpy().astype(np.float32)

        if s_ref.size:
            max_diff_ref = max(max_diff_ref, float(np.max(np.abs(s_npz - s_ref))))
            max_diff_st = max(max_diff_st, float(np.max(np.abs(s_npz - s_st))))
        assert deterministic_rank_order(s_npz).tolist() == deterministic_rank_order(s_ref).tolist()
        assert deterministic_rank_order(s_npz).tolist() == deterministic_rank_order(s_st).tolist()

    assert max_diff_ref <= 1e-5, f"Compact GNN NPZ vs ref max_abs_diff={max_diff_ref}"
    assert max_diff_st <= 1e-5, f"Compact GNN NPZ vs safetensors max_abs_diff={max_diff_st}"
