"""Standalone READ-ONLY held-out test evaluator for Phase 3 frozen models & baselines.

Strictly preserves `src/ontograph/training/schema.py` (`validate_split_allowed('test')` untouched),
does zero retraining / zero test-based tuning, verifies frozen protocol hash + test release
`SHA256SUMS`, includes both failed test cases in the end-to-end denominator (1,892), and writes
complete JSON + Markdown evaluation receipts to `reports/phase03/test_final_evaluation.{json,md}`.

Supports `--rss-probe <model_id>` to measure isolated cold-process peak RSS (`ru_maxrss`) per model.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import resource
import subprocess
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ontograph.training.batching import batch_inputs_to_torch, collate_graph_batch  # noqa: E402
from ontograph.training.dataset import CaseRecord, iter_safe_tar_cases  # noqa: E402
from ontograph.training.features import (  # noqa: E402
    FeaturePreprocessor,
    compute_c1_baseline_score,
    enforce_direct_anchor_protection,
)
from ontograph.training.gnn import GNNConfig, build_model, count_parameters  # noqa: E402
from ontograph.training.metrics import (  # noqa: E402
    aggregate_case_metrics,
    compute_slice_metrics,
    paired_cluster_bootstrap_ci,
    per_case_metrics_from_ranks,
    ranks_from_scores,
    reproduce_saved_baselines,
    summarize_iterable,
)
from ontograph.training.schema import (  # noqa: E402
    FEATURE_DIM,
    MAX_PROJECTION_EDGES,
    MAX_PROJECTION_NODES,
    NUM_DIRECTIONAL_RELATIONS,
    NUM_NODE_KINDS,
    RELATION_PAIR_MAP,
    SLOT_IS_DIRECT_ANCHOR,
    assert_schema_compatibility,
)

TEST_RELEASE_DIR = REPO_ROOT / "data/phase03_test_release_OntoGraph_20K_graphs_v1"
TEST_PARQUET = REPO_ROOT / "Corpus/OntoGraph-20K-v1.1/test.parquet"
MODELS_DIR = REPO_ROOT / "artifacts/models"
REPORTS_DIR = REPO_ROOT / "reports/phase03"
PROTOCOL_PATH = REPORTS_DIR / "test_evaluation_protocol.md"
EXPECTED_PROTOCOL_SHA256 = "94cc6ef1fab0d55b314f640a16d6a9913ca557cd5674befffcc6d9ba3e930375"
EXPECTED_TRAIN_VAL_DIGEST = "c48d1f6c8771c38b3717c037f9575b109b7522cbae59ad2210b5516e29a8ecb1"

MODEL_SPECS: tuple[dict[str, str], ...] = (
    {
        "id": "lgb_default",
        "dir": "lightgbm_lambdamart_s42",
        "kind": "lightgbm",
        "weights": "lightgbm_model.txt",
    },
    {
        "id": "lgb_tuned",
        "dir": "lightgbm_lambdamart_s42_tuned",
        "kind": "lightgbm",
        "weights": "lightgbm_model.txt",
    },
    {
        "id": "mlp_control",
        "dir": "mlp_control_typed_s42_full_v1",
        "kind": "neural",
        "weights": "ontograph_mlp_control.npz",
        "safetensors": "ontograph_mlp_control.safetensors",
    },
    {
        "id": "compact_gnn",
        "dir": "compact_typed_s42_full_v1",
        "kind": "neural",
        "weights": "ontograph_compact.npz",
        "safetensors": "ontograph_compact.safetensors",
    },
    {
        "id": "primary_gnn",
        "dir": "primary_typed_s42_full_v1",
        "kind": "neural",
        "weights": "ontograph_gnn_1m.npz",
        "safetensors": "ontograph_gnn_1m.safetensors",
    },
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _verify_test_release_checksums() -> str:
    sums_path = TEST_RELEASE_DIR / "SHA256SUMS"
    root = TEST_RELEASE_DIR.resolve()
    for ln in sums_path.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        exp_h, raw_rel = ln.split(None, 1)
        target = (TEST_RELEASE_DIR / raw_rel.strip()).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise RuntimeError(f"Invalid or missing file in test SHA256SUMS: {raw_rel}")
        if _sha256_file(target) != exp_h.lower():
            raise RuntimeError(f"Test release checksum mismatch: {raw_rel}")
    return _sha256_file(sums_path)


def _load_parquet_metadata() -> dict[str, dict[str, Any]]:
    import pyarrow.parquet as pq

    cols = [
        "instance_id",
        "repo_family_id",
        "held_out_provenance",
        "primary_language_bucket",
        "frontend_frameworks",
        "backend_frameworks",
        "databases_and_orms",
        "repo_role",
        "verification_tier",
        "statement_origin",
        "query_regime",
        "has_explicit_gold_path",
        "gt_is_cross_stack",
        "gt_is_multi_file",
        "gt_is_mixed_language",
        "canonical_repo",
    ]
    tbl = pq.read_table(TEST_PARQUET, columns=cols)
    return {str(r["instance_id"]): r for r in tbl.to_pylist()}


def _validate_test_case(
    *,
    instance_id: str,
    f_npz: dict[str, np.ndarray],
    l_npz: dict[str, np.ndarray],
    f_man: dict[str, Any],
) -> CaseRecord:
    assert_schema_compatibility(
        schema_version=f_man.get("schema_version"),
        schema_digest=f_man.get("schema_digest"),
    )
    feats = np.asarray(f_npz["features"], dtype=np.float32)
    fids = np.asarray(f_npz["file_ids"], dtype=np.int64)
    nk = np.asarray(f_npz["node_kinds"], dtype=np.int8)
    fm = np.asarray(f_npz["file_mask"], dtype=np.int8)
    es = np.asarray(f_npz["edge_src"], dtype=np.int32)
    ed = np.asarray(f_npz["edge_dst"], dtype=np.int32)
    er = np.asarray(f_npz["edge_rel"], dtype=np.int8)
    ec = np.asarray(f_npz["edge_conf"], dtype=np.float32)
    c2n = np.asarray(l_npz["cand_to_proj_node"], dtype=np.int32)
    n2c = np.asarray(l_npz["node_to_cand_idx"], dtype=np.int32)
    clab = np.asarray(l_npz["gt_cand_label"], dtype=np.int8)
    nlab = np.asarray(l_npz["gt_node_label"], dtype=np.int8)

    if feats.ndim != 2 or feats.shape[1] != FEATURE_DIM:
        raise ValueError(f"{instance_id}: bad feature shape {feats.shape}")
    if nk.shape[0] > MAX_PROJECTION_NODES or es.shape[0] > MAX_PROJECTION_EDGES:
        raise ValueError(f"{instance_id}: exceeds projection caps")
    if not np.all(np.isfinite(feats)) or not np.all(np.isfinite(ec)):
        raise ValueError(f"{instance_id}: non-finite values")
    if nk.size > 0 and (int(nk.min()) < 0 or int(nk.max()) >= NUM_NODE_KINDS):
        raise ValueError(f"{instance_id}: bad node kind")
    if er.size > 0 and (int(er.min()) < 0 or int(er.max()) >= NUM_DIRECTIONAL_RELATIONS):
        raise ValueError(f"{instance_id}: bad edge rel")
    return CaseRecord(
        instance_id=instance_id,
        split="test",
        cand_features=feats,
        cand_file_ids=fids,
        cand_to_node=c2n,
        cand_labels=clab,
        node_kinds=nk,
        node_file_mask=fm,
        node_to_cand=n2c,
        node_labels=nlab,
        edge_src=es,
        edge_dst=ed,
        edge_rel=er,
        edge_conf=ec,
    )


class _TestDatasetAdapter:
    def __init__(self, records: list[CaseRecord], metas: list[dict[str, Any]]) -> None:
        self.records = records
        self.case_metas = metas

    def get_case(self, idx: int) -> CaseRecord:
        return self.records[idx]


def _load_test_dataset(
    *, pq_meta: dict[str, dict[str, Any]] | None = None
) -> tuple[_TestDatasetAdapter, list[dict[str, Any]]]:
    idx_obj = json.loads(
        (TEST_RELEASE_DIR / "manifests/test_dataset_index.json").read_text(encoding="utf-8")
    )
    if not idx_obj.get("test_split_only") or idx_obj.get("train_or_val_included"):
        raise RuntimeError("Release index is not strictly test-split-only!")

    records: list[CaseRecord] = []
    metas: list[dict[str, Any]] = []
    for sh in idx_obj["splits"]["test"]["shards"]:
        tar_p = TEST_RELEASE_DIR / str(sh["shard_file"])
        for cid, blobs in iter_safe_tar_cases(tar_p):
            fman = json.loads(blobs["features.manifest.json"].decode("utf-8"))
            md = json.loads(blobs["metadata.json"].decode("utf-8"))
            if str(md.get("split")) != "test":
                raise RuntimeError(f"Non-test case leaked into test release: {cid}")
            with np.load(io.BytesIO(blobs["features.npz"]), allow_pickle=False) as fnz:
                f_arr = {k: fnz[k].copy() for k in fnz.files}
            with np.load(io.BytesIO(blobs["alignment_and_labels.npz"]), allow_pickle=False) as lnz:
                l_arr = {k: lnz[k].copy() for k in lnz.files}
            rec = _validate_test_case(instance_id=cid, f_npz=f_arr, l_npz=l_arr, f_man=fman)
            gt_ph = md.get("ground_truth_post_hoc") or {}
            det = list(gt_ph.get("gold_details") or ())
            gpaths = list(gt_ph.get("gold_paths") or ())
            bm_base = md.get("bm25_baseline") or {}
            bm_ranks_map = bm_base.get("gold_ranks") or {}
            ret_st = md.get("retrieval") or {}
            pm = (pq_meta or {}).get(cid, {})
            canon = str(md.get("canonical_repo", pm.get("canonical_repo", "")))
            fam_id = str(pm.get("repo_family_id") or canon.lower())
            cmeta = {
                "instance_id": cid,
                "split": "test",
                "canonical_repo": canon,
                "repo_owner": canon.lower().split("/")[0] if "/" in canon else canon.lower(),
                "repo_family_id": fam_id,
                "held_out_provenance": str(pm.get("held_out_provenance") or "unknown"),
                "primary_language_bucket": str(
                    md.get("primary_language_bucket")
                    or pm.get("primary_language_bucket")
                    or "Other"
                ),
                "frontend_frameworks": list(
                    md.get("frontend_frameworks") or pm.get("frontend_frameworks") or ()
                ),
                "backend_frameworks": list(
                    md.get("backend_frameworks") or pm.get("backend_frameworks") or ()
                ),
                "databases_and_orms": list(
                    md.get("databases_and_orms") or pm.get("databases_and_orms") or ()
                ),
                "repo_role": str(md.get("repo_role") or pm.get("repo_role") or "unknown"),
                "verification_tier": str(
                    md.get("verification_tier") or pm.get("verification_tier") or "unknown"
                ),
                "statement_origin": str(
                    md.get("statement_origin") or pm.get("statement_origin") or "unknown"
                ),
                "query_regime_corpus": str(pm.get("query_regime") or "unknown"),
                "has_explicit_gold_path": bool(pm.get("has_explicit_gold_path", False)),
                "gt_is_cross_stack": bool(
                    md.get("gt_is_cross_stack", pm.get("gt_is_cross_stack", False))
                ),
                "gt_is_multi_file": bool(
                    md.get("gt_is_multi_file", pm.get("gt_is_multi_file", False))
                ),
                "gt_is_mixed_language": bool(pm.get("gt_is_mixed_language", False)),
                "regime": str(ret_st.get("regime") or "unknown"),
                "protected_direct_count": int(ret_st.get("protected_direct_count", 0)),
                "num_cands": int(rec.cand_features.shape[0]),
                "num_nodes": int(rec.node_kinds.shape[0]),
                "num_edges": int(rec.edge_src.shape[0]),
                "gold_file_count": int(gt_ph.get("gold_file_count", len(gpaths))),
                "c1_in_pool": sum(1 for d in det if d.get("in_candidate_pool")),
                "c1_in_proj": sum(1 for d in det if d.get("in_graph_projection")),
                "c1_gold_ranks": [d.get("candidate_rank") for d in det],
                "bm25_gold_ranks": [bm_ranks_map.get(gp) for gp in gpaths],
            }
            records.append(rec)
            metas.append(cmeta)

    order = sorted(range(len(records)), key=lambda i: records[i].instance_id)
    records = [records[i] for i in order]
    metas = [metas[i] for i in order]

    failed_rows = [
        json.loads(ln)
        for ln in (TEST_RELEASE_DIR / "failures.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    for fr in failed_rows:
        cid = str(fr["instance_id"])
        pm = (pq_meta or {}).get(cid, {})
        canon = str(fr.get("canonical_repo") or pm.get("canonical_repo") or "")
        fr["repo_family_id"] = str(pm.get("repo_family_id") or canon.lower())
        fr["primary_language_bucket"] = str(pm.get("primary_language_bucket") or "Other")
    return _TestDatasetAdapter(records, metas), failed_rows


def _shuffle_edges_degree_type_preserving(rec: CaseRecord, *, seed: int) -> CaseRecord:
    """Deterministic inference-time diagnostic: preserve in/out degree & relation types."""
    e_cnt = int(rec.edge_src.shape[0])
    if e_cnt < 4:
        return rec
    rng = np.random.default_rng(seed)
    # Collect forward edges only (0..8), permute dst within each relation family, mirror reverse.
    fwd_mask = rec.edge_rel < 9
    fwd_src = rec.edge_src[fwd_mask]
    fwd_dst = rec.edge_dst[fwd_mask]
    fwd_rel = rec.edge_rel[fwd_mask]
    fwd_conf = rec.edge_conf[fwd_mask]

    new_dst = fwd_dst.copy()
    for r in np.unique(fwd_rel):
        idx = np.flatnonzero(fwd_rel == r)
        if idx.size >= 2:
            new_dst[idx] = fwd_dst[rng.permutation(idx)]

    rev_src = new_dst
    rev_dst = fwd_src
    rev_rel = np.asarray([RELATION_PAIR_MAP[int(r)] for r in fwd_rel.tolist()], dtype=np.int8)
    rev_conf = fwd_conf

    return CaseRecord(
        instance_id=rec.instance_id,
        split=rec.split,
        cand_features=rec.cand_features,
        cand_file_ids=rec.cand_file_ids,
        cand_to_node=rec.cand_to_node,
        cand_labels=rec.cand_labels,
        node_kinds=rec.node_kinds,
        node_file_mask=rec.node_file_mask,
        node_to_cand=rec.node_to_cand,
        node_labels=rec.node_labels,
        edge_src=np.concatenate([fwd_src, rev_src]).astype(np.int32),
        edge_dst=np.concatenate([new_dst, rev_dst]).astype(np.int32),
        edge_rel=np.concatenate([fwd_rel, rev_rel]).astype(np.int8),
        edge_conf=np.concatenate([fwd_conf, rev_conf]).astype(np.float32),
    )


def _zero_fail_rows(failed_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for fr in failed_rows:
        out.append(
            {
                "instance_id": str(fr["instance_id"]),
                "gold_count": 0.0,
                "gold_in_pool": 0.0,
                "hit@1": 0.0,
                "hit@3": 0.0,
                "hit@5": 0.0,
                "hit@10": 0.0,
                "mrr": 0.0,
                "ndcg@5": 0.0,
                "ndcg@10": 0.0,
                "recall@5": 0.0,
                "recall@10": 0.0,
                "any_gold_recall": 0.0,
                "all_gold_recall": 0.0,
                "all_gold_top10_coverage": 0.0,
                "first_gold_rank": 0.0,
            }
        )
    return out


def _score_system(
    scores_by_case: list[np.ndarray],
    ds: _TestDatasetAdapter,
    failed_rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    per_case_succ: list[dict[str, Any]] = []
    for sc, rec, meta in zip(scores_by_case, ds.records, ds.case_metas, strict=True):
        gcount = int(meta["gold_file_count"])
        ranks, in_pool = ranks_from_scores(sc, rec.cand_labels, total_gold_count=gcount)
        row = per_case_metrics_from_ranks(
            gold_ranks=ranks,
            gold_count=gcount,
            in_pool_count=in_pool,
            in_proj_count=int(meta["c1_in_proj"]),
        )
        per_case_succ.append({"instance_id": rec.instance_id, **row})
    succ_agg = aggregate_case_metrics(per_case_succ, failed_count=0)
    e2e_agg = aggregate_case_metrics(per_case_succ, failed_count=len(failed_rows))
    per_case_e2e = [*per_case_succ, *_zero_fail_rows(failed_rows)]
    return per_case_succ, per_case_e2e, succ_agg, e2e_agg


def _baseline_per_case_rows(
    ds: _TestDatasetAdapter,
    failed_rows: list[dict[str, Any]],
    *,
    kind: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    for meta in ds.case_metas:
        gcount = int(meta["gold_file_count"])
        ranks = list(meta["bm25_gold_ranks"] if kind == "bm25" else meta["c1_gold_ranks"])
        in_pool = sum(1 for r in ranks if r is not None)
        in_proj = int(meta["c1_in_proj"]) if kind == "c1" else None
        pm = per_case_metrics_from_ranks(
            gold_ranks=ranks,
            gold_count=gcount,
            in_pool_count=in_pool,
            in_proj_count=in_proj,
        )
        rows.append({"instance_id": meta["instance_id"], **pm})
    return rows, [*rows, *_zero_fail_rows(failed_rows)]


def _load_neural_bundle(
    spec: dict[str, str],
) -> tuple[Any, GNNConfig, FeaturePreprocessor, dict[str, Any]]:
    import torch

    mdir = MODELS_DIR / spec["dir"]
    mf = json.loads((mdir / "gnn_model_manifest.json").read_text(encoding="utf-8"))
    cfg_raw = json.loads((mdir / "gnn_config.json").read_text(encoding="utf-8"))["model_config"]
    prep_raw = json.loads((mdir / "gnn_preprocessing.json").read_text(encoding="utf-8"))
    fschema = json.loads((mdir / "gnn_feature_schema.json").read_text(encoding="utf-8"))
    assert_schema_compatibility(
        schema_version=fschema.get("schema_version"),
        schema_digest=mf["schema_digest"],
        ontology_hash=mf["ontology_schema_hash"],
    )
    if mf["dataset_digest"] != EXPECTED_TRAIN_VAL_DIGEST:
        raise ValueError(f"{spec['id']}: dataset_digest mismatch")
    prep = FeaturePreprocessor.from_dict(prep_raw)
    if prep.digest() != mf["preprocessing_digest"]:
        raise ValueError(f"{spec['id']}: preprocessing digest mismatch")
    cfg = GNNConfig.from_dict(cfg_raw)
    model = build_model(cfg).eval()
    with np.load(mdir / spec["weights"], allow_pickle=False) as z:
        sd = {k: torch.from_numpy(z[k].copy()) for k in z.files}
    model.load_state_dict(sd, strict=True)
    if count_parameters(model)["trainable_total"] != int(mf["parameter_count"]):
        raise ValueError(f"{spec['id']}: parameter count mismatch")
    return model, cfg, prep, mf


def _run_rss_probe(model_id: str) -> None:
    """Measure isolated cold-process peak RSS (MiB) + single-case latency on all 1,890 cases."""
    spec = next(s for s in MODEL_SPECS if s["id"] == model_id)
    ds, _failed = _load_test_dataset(pq_meta=None)
    t_load0 = time.perf_counter()
    if spec["kind"] == "lightgbm":
        import lightgbm as lgb

        mdir = MODELS_DIR / spec["dir"]
        mf = json.loads((mdir / "lightgbm_model_manifest.json").read_text(encoding="utf-8"))
        booster = lgb.Booster(model_file=str(mdir / spec["weights"]))
        best_iter = int(mf["best_iteration"])
        load_ms = (time.perf_counter() - t_load0) * 1000.0
        for rec in ds.records:
            if rec.cand_features.shape[0] > 0:
                _ = booster.predict(rec.cand_features, num_iteration=best_iter)
    else:
        import torch

        model, _cfg, prep, _mf = _load_neural_bundle(spec)
        load_ms = (time.perf_counter() - t_load0) * 1000.0
        cpu = torch.device("cpu")
        with torch.no_grad():
            for i in range(len(ds.records)):
                bi, _ = collate_graph_batch(ds, [i], prep)
                ti = batch_inputs_to_torch(bi, cpu)
                _ = model(ti).numpy()
    rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(
        json.dumps(
            {
                "model_id": model_id,
                "load_ms": round(load_ms, 2),
                "peak_rss_mib": round(rss_kb / 1024.0, 2),
                "cases": len(ds.records),
            }
        )
    )


def _measure_isolated_rss(model_id: str) -> dict[str, Any]:
    out = subprocess.check_output(
        [sys.executable, str(Path(__file__).resolve()), "--rss-probe", model_id],
        text=True,
    )
    return dict(json.loads(out.strip().splitlines()[-1]))


def _infer_neural(
    model: Any,
    ds: _TestDatasetAdapter,
    prep: FeaturePreprocessor,
    *,
    disable_graph: bool = False,
) -> tuple[list[np.ndarray], list[float], list[float], float]:
    import torch

    cpu = torch.device("cpu")
    n_cases = len(ds.records)
    preds: list[np.ndarray] = []
    lat_all: list[float] = []
    lat_512: list[float] = []
    with torch.no_grad():
        for i in range(n_cases):
            t0 = time.perf_counter()
            bi, _ = collate_graph_batch(ds, [i], prep)
            ti = batch_inputs_to_torch(bi, cpu)
            sc = model(ti, disable_graph=disable_graph).numpy().astype(np.float32)
            dt_ms = (time.perf_counter() - t0) * 1000.0
            preds.append(sc)
            lat_all.append(dt_ms)
            if ds.records[i].node_kinds.shape[0] >= 512:
                lat_512.append(dt_ms)
        # Batched throughput (64-case chunks)
        tb0 = time.perf_counter()
        for start in range(0, n_cases, 64):
            idxs = list(range(start, min(n_cases, start + 64)))
            bb, _ = collate_graph_batch(ds, idxs, prep)
            tb = batch_inputs_to_torch(bb, cpu)
            _ = model(tb, disable_graph=disable_graph).numpy()
        batch_ms_per_case = ((time.perf_counter() - tb0) * 1000.0) / max(1, n_cases)
    return preds, lat_all, lat_512, batch_ms_per_case


def _verify_npz_safetensors_parity(
    spec: dict[str, str],
    ds: _TestDatasetAdapter,
    prep: FeaturePreprocessor,
    cfg: GNNConfig,
    model_npz: Any,
) -> dict[str, Any]:
    import torch
    from safetensors.numpy import load_file as st_load_numpy

    mdir = MODELS_DIR / spec["dir"]
    sd_np = st_load_numpy(str(mdir / spec["safetensors"]))
    m_st = build_model(cfg).eval()
    m_st.load_state_dict({k: torch.from_numpy(v.copy()) for k, v in sd_np.items()}, strict=True)

    # First 50 + 50 evenly spaced cases = 100 test cases verified <= 1e-5
    n = len(ds.records)
    idxs = sorted(set(list(range(min(50, n))) + [int(i * (n - 1) / 49) for i in range(50)]))[:100]
    cpu = torch.device("cpu")
    with torch.no_grad():
        bi, _ = collate_graph_batch(ds, idxs, prep)
        ti = batch_inputs_to_torch(bi, cpu)
        s1 = model_npz(ti).numpy()
        s2 = m_st(ti).numpy()
    max_diff = float(np.max(np.abs(s1 - s2))) if s1.size else 0.0
    if max_diff > 1e-5:
        raise AssertionError(f"{spec['id']}: .npz vs .safetensors parity failed: {max_diff}")
    return {"cases_checked": len(idxs), "max_abs_diff": max_diff, "atol": 1e-5, "verified": True}


def _compute_held_out_provenance_slice(
    per_case_succ: list[dict[str, Any]], metas: list[dict[str, Any]]
) -> dict[str, Any]:
    by_id = {str(r["instance_id"]): r for r in per_case_succ}
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for m in metas:
        buckets[str(m.get("held_out_provenance") or "unknown")].append(by_id[m["instance_id"]])
    out: dict[str, Any] = {}
    for k in sorted(buckets):
        agg = aggregate_case_metrics(buckets[k], failed_count=0)
        agg["low_sample_warning"] = len(buckets[k]) < 20
        out[k] = agg
    return out


def _fmt_table_row(name: str, e2e: dict[str, Any], succ: dict[str, Any], extra: str = "") -> str:
    return (
        f"| `{name}` | `{e2e['ndcg@10']:.4f}` | `{e2e['mrr']:.4f}` | `{e2e['hit@1']:.4f}` | "
        f"`{e2e['hit@3']:.4f}` | `{e2e['hit@5']:.4f}` | `{e2e['hit@10']:.4f}` | "
        f"`{e2e['any_gold_recall']:.4f}` | `{e2e['all_gold_recall']:.4f}` | "
        f"`{succ['ndcg@10']:.4f}` | {extra} |"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Standalone read-only Phase 3 test evaluator.")
    parser.add_argument("--rss-probe", default=None, help="Internal cold-process RSS probe mode.")
    args = parser.parse_args()
    if args.rss_probe:
        _run_rss_probe(args.rss_probe)
        return

    import lightgbm as lgb
    import torch

    # 1. Verify frozen protocol and test release SHA256SUMS.
    proto_sha = _sha256_file(PROTOCOL_PATH)
    if proto_sha != EXPECTED_PROTOCOL_SHA256:
        raise RuntimeError(
            f"Frozen protocol SHA mismatch: {proto_sha} != {EXPECTED_PROTOCOL_SHA256}"
        )
    rel_sums_sha = _verify_test_release_checksums()

    # 2. Load test release + safe non-label parquet metadata.
    pq_meta = _load_parquet_metadata()
    ds, failed_rows = _load_test_dataset(pq_meta=pq_meta)
    n_succ = len(ds.records)
    n_fail = len(failed_rows)
    n_e2e = n_succ + n_fail
    if n_e2e != 1892 or n_succ != 1890 or n_fail != 2:
        raise RuntimeError(f"Unexpected test counts: succ={n_succ}, fail={n_fail}, total={n_e2e}")

    cluster_by_id: dict[str, str] = {m["instance_id"]: m["repo_family_id"] for m in ds.case_metas}
    for fr in failed_rows:
        cluster_by_id[str(fr["instance_id"])] = str(fr.get("repo_family_id") or fr["instance_id"])

    # 3. Baselines (exact saved BM25 & C1 + verify C1 score formula parity).
    saved_base = reproduce_saved_baselines(ds.case_metas, failed_count=n_fail)
    bm25_succ_rows, bm25_e2e_rows = _baseline_per_case_rows(ds, failed_rows, kind="bm25")
    c1_succ_rows, c1_e2e_rows = _baseline_per_case_rows(ds, failed_rows, kind="c1")

    c1_formula_scores = [compute_c1_baseline_score(r.cand_features) for r in ds.records]
    _c1f_succ_rows, _c1f_e2e_rows, c1f_succ, c1f_e2e = _score_system(
        c1_formula_scores, ds, failed_rows
    )
    c1_parity_diff = abs(c1f_e2e["ndcg@10"] - saved_base["graph_assisted_end_to_end"]["ndcg@10"])

    # 4. Evaluate all 5 frozen models natively + matched anchor + ablations + latency + RSS.
    systems_e2e: dict[str, dict[str, Any]] = {
        "weighted_bm25": saved_base["weighted_bm25_end_to_end"],
        "graph_assisted_c1": saved_base["graph_assisted_end_to_end"],
    }
    systems_succ: dict[str, dict[str, Any]] = {
        "weighted_bm25": saved_base["weighted_bm25_succeeded"],
        "graph_assisted_c1": saved_base["graph_assisted_succeeded"],
    }
    per_case_e2e: dict[str, list[dict[str, Any]]] = {
        "weighted_bm25": bm25_e2e_rows,
        "graph_assisted_c1": c1_e2e_rows,
    }
    per_case_succ: dict[str, list[dict[str, Any]]] = {
        "weighted_bm25": bm25_succ_rows,
        "graph_assisted_c1": c1_succ_rows,
    }
    anchor_hard_band_e2e: dict[str, dict[str, Any]] = {}
    anchor_hard_band_rows: dict[str, list[dict[str, Any]]] = {}
    anchor_off_e2e: dict[str, dict[str, Any]] = {}
    anchor_off_rows: dict[str, list[dict[str, Any]]] = {}
    model_meta: dict[str, Any] = {}
    slices_by_system: dict[str, Any] = {
        "weighted_bm25": compute_slice_metrics(bm25_succ_rows, ds.case_metas),
        "graph_assisted_c1": compute_slice_metrics(c1_succ_rows, ds.case_metas),
    }
    held_out_prov_slices: dict[str, Any] = {
        "weighted_bm25": _compute_held_out_provenance_slice(bm25_succ_rows, ds.case_metas),
        "graph_assisted_c1": _compute_held_out_provenance_slice(c1_succ_rows, ds.case_metas),
    }
    parity_checks: dict[str, Any] = {}

    # Pre-build deterministic edge-shuffled test adapter ONCE (same rewiring for compact & primary).
    shuf_records = [
        _shuffle_edges_degree_type_preserving(r, seed=42 + i) for i, r in enumerate(ds.records)
    ]
    ds_shuf = _TestDatasetAdapter(shuf_records, ds.case_metas)

    for spec in MODEL_SPECS:
        mid = spec["id"]
        mdir = MODELS_DIR / spec["dir"]
        wpath = mdir / spec["weights"]
        size_bytes = wpath.stat().st_size

        if spec["kind"] == "lightgbm":
            mf = json.loads((mdir / "lightgbm_model_manifest.json").read_text(encoding="utf-8"))
            cfg = json.loads((mdir / "lightgbm_config.json").read_text(encoding="utf-8"))
            fschema = json.loads(
                (mdir / "lightgbm_feature_schema.json").read_text(encoding="utf-8")
            )
            assert_schema_compatibility(
                schema_version=fschema.get("schema_version"),
                schema_digest=mf["schema_digest"],
                ontology_hash=mf["ontology_schema_hash"],
            )
            if mf["dataset_digest"] != EXPECTED_TRAIN_VAL_DIGEST:
                raise ValueError(f"{mid}: dataset_digest mismatch")
            booster = lgb.Booster(model_file=str(wpath))
            best_iter = int(mf["best_iteration"])
            preds_native: list[np.ndarray] = []
            lat_all: list[float] = []
            lat_512: list[float] = []
            for rec in ds.records:
                t0 = time.perf_counter()
                if rec.cand_features.shape[0] > 0:
                    sc = booster.predict(rec.cand_features, num_iteration=best_iter).astype(
                        np.float32
                    )
                else:
                    sc = np.zeros((0,), dtype=np.float32)
                dt_ms = (time.perf_counter() - t0) * 1000.0
                preds_native.append(sc)
                lat_all.append(dt_ms)
                if rec.node_kinds.shape[0] >= 512:
                    lat_512.append(dt_ms)
            # Batched throughput
            x_all = np.concatenate([r.cand_features for r in ds.records], axis=0)
            tb0 = time.perf_counter()
            p_all = booster.predict(x_all, num_iteration=best_iter).astype(np.float32)
            batch_ms_per_case = ((time.perf_counter() - tb0) * 1000.0) / n_succ
            # Verify single-case vs batch parity
            concat_single = np.concatenate(preds_native, axis=0)
            p_diff = float(np.max(np.abs(concat_single - p_all)))
            parity_checks[mid] = {
                "single_vs_batch_max_diff": p_diff,
                "verified": bool(p_diff <= 1e-5),
            }
            rss_info = _measure_isolated_rss(mid)
            native_protect = bool(cfg.get("protect_direct_anchors", False))
            model_meta[mid] = {
                "bundle_dir": spec["dir"],
                "architecture": "LightGBM LambdaMART",
                "trees_or_params": int(booster.num_trees()),
                "best_iter_or_epoch": best_iter,
                "artifact_size_bytes": size_bytes,
                "meets_2mb_target": size_bytes < 2 * 1024 * 1024,
                "native_protect_direct_anchors": native_protect,
                "latency_single_case_ms": summarize_iterable(lat_all),
                "latency_512_nodes_ms": summarize_iterable(lat_512),
                "latency_batched_ms_per_case": round(batch_ms_per_case, 4),
                "meets_50ms_p95_512_target": (
                    summarize_iterable(lat_512)["p95"] < 50.0 if lat_512 else None
                ),
                "isolated_rss_probe": rss_info,
            }
            # Anchor-off for LightGBM is identical to native (already False)
            preds_off = preds_native
        else:
            model_npz, cfg_n, prep, mf = _load_neural_bundle(spec)
            parity_checks[mid] = _verify_npz_safetensors_parity(spec, ds, prep, cfg_n, model_npz)
            preds_native, lat_all, lat_512, batch_ms_per_case = _infer_neural(
                model_npz, ds, prep, disable_graph=False
            )
            rss_info = _measure_isolated_rss(mid)
            model_meta[mid] = {
                "bundle_dir": spec["dir"],
                "architecture": str(mf["model_architecture"]),
                "trees_or_params": int(mf["parameter_count"]),
                "best_iter_or_epoch": int(mf["best_epoch"]),
                "artifact_size_bytes": size_bytes,
                "meets_2mb_target": size_bytes < 2 * 1024 * 1024,
                "native_protect_direct_anchors": bool(cfg_n.protect_direct_anchors),
                "latency_single_case_ms": summarize_iterable(lat_all),
                "latency_512_nodes_ms": summarize_iterable(lat_512),
                "latency_batched_ms_per_case": round(batch_ms_per_case, 4),
                "meets_50ms_p95_512_target": (
                    summarize_iterable(lat_512)["p95"] < 50.0 if lat_512 else None
                ),
                "isolated_rss_probe": rss_info,
            }
            # Diagnostic: identical frozen weights with protect_direct_anchors=False
            cfg_off = GNNConfig.from_dict({**cfg_n.to_dict(), "protect_direct_anchors": False})
            m_off = build_model(cfg_off).eval()
            m_off.load_state_dict(model_npz.state_dict(), strict=True)
            preds_off, _, _, _ = _infer_neural(m_off, ds, prep, disable_graph=False)

            # Inference-time graph-disabled & edge-shuffled diagnostics for GNN models ONLY
            if mid in ("compact_gnn", "primary_gnn"):
                p_dis, _, _, _ = _infer_neural(model_npz, ds, prep, disable_graph=True)
                ds_r, de_r, ds_a, de_a = _score_system(p_dis, ds, failed_rows)
                dk = f"{mid}_graph_disabled_G"
                systems_e2e[dk], systems_succ[dk] = de_a, ds_a
                per_case_e2e[dk], per_case_succ[dk] = de_r, ds_r

                p_sh, _, _, _ = _infer_neural(model_npz, ds_shuf, prep, disable_graph=False)
                ss_r, se_r, ss_a, se_a = _score_system(p_sh, ds, failed_rows)
                sk = f"{mid}_edge_shuffled_diag"
                systems_e2e[sk], systems_succ[sk] = se_a, ss_a
                per_case_e2e[sk], per_case_succ[sk] = se_r, ss_r

        # Primary native evaluation
        s_rows, e_rows, s_agg, e_agg = _score_system(preds_native, ds, failed_rows)
        systems_e2e[mid], systems_succ[mid] = e_agg, s_agg
        per_case_e2e[mid], per_case_succ[mid] = e_rows, s_rows
        slices_by_system[mid] = compute_slice_metrics(s_rows, ds.case_metas)
        held_out_prov_slices[mid] = _compute_held_out_provenance_slice(s_rows, ds.case_metas)

        # Matched anchor-protection: hard-band ON identically across all 5 models (diagnostic)
        preds_hard = [
            enforce_direct_anchor_protection(sc, rec.cand_features[:, SLOT_IS_DIRECT_ANCHOR])
            if sc.size > 0
            else sc
            for sc, rec in zip(preds_native, ds.records, strict=True)
        ]
        _, eh_rows, _, eh_agg = _score_system(preds_hard, ds, failed_rows)
        anchor_hard_band_e2e[mid] = eh_agg
        anchor_hard_band_rows[mid] = eh_rows

        # Matched anchor-protection: OFF identically across all 5 models (diagnostic)
        _, eo_rows, _, eo_agg = _score_system(preds_off, ds, failed_rows)
        anchor_off_e2e[mid] = eo_agg
        anchor_off_rows[mid] = eo_rows

    # 5. Pre-registered paired repo-family-clustered bootstrap 95% CIs (E2E n=1,892).
    ci_pairs: list[tuple[str, str]] = [
        *[
            (mid, base)
            for mid in (s["id"] for s in MODEL_SPECS)
            for base in ("graph_assisted_c1", "weighted_bm25")
        ],
        ("compact_gnn", "lgb_tuned"),
        ("compact_gnn", "mlp_control"),
        ("compact_gnn", "primary_gnn"),
        ("primary_gnn", "lgb_tuned"),
        ("primary_gnn", "mlp_control"),
        ("lgb_tuned", "mlp_control"),
        ("lgb_tuned", "lgb_default"),
        ("compact_gnn", "compact_gnn_graph_disabled_G"),
        ("primary_gnn", "primary_gnn_graph_disabled_G"),
        ("compact_gnn", "compact_gnn_edge_shuffled_diag"),
        ("primary_gnn", "primary_gnn_edge_shuffled_diag"),
    ]
    ci_metrics = ("ndcg@10", "mrr", "hit@1", "hit@5", "hit@10")
    paired_cis: dict[str, dict[str, Any]] = {}
    for a, b in ci_pairs:
        pkey = f"{a}_minus_{b}"
        paired_cis[pkey] = {
            m: paired_cluster_bootstrap_ci(
                per_case_e2e[a],
                per_case_e2e[b],
                cluster_by_id,
                m,
                n_resamples=2000,
                seed=42,
            )
            for m in ci_metrics
        }

    # Matched anchor-protection paired CIs (compact_gnn vs lgb_tuned & mlp_control).
    matched_anchor_cis = {
        "hard_band_on": {
            "compact_gnn_minus_lgb_tuned": paired_cluster_bootstrap_ci(
                anchor_hard_band_rows["compact_gnn"],
                anchor_hard_band_rows["lgb_tuned"],
                cluster_by_id,
                "ndcg@10",
                n_resamples=2000,
                seed=42,
            ),
            "compact_gnn_minus_mlp_control": paired_cluster_bootstrap_ci(
                anchor_hard_band_rows["compact_gnn"],
                anchor_hard_band_rows["mlp_control"],
                cluster_by_id,
                "ndcg@10",
                n_resamples=2000,
                seed=42,
            ),
        },
        "anchor_off": {
            "compact_gnn_minus_lgb_tuned": paired_cluster_bootstrap_ci(
                anchor_off_rows["compact_gnn"],
                anchor_off_rows["lgb_tuned"],
                cluster_by_id,
                "ndcg@10",
                n_resamples=2000,
                seed=42,
            ),
            "compact_gnn_minus_mlp_control": paired_cluster_bootstrap_ci(
                anchor_off_rows["compact_gnn"],
                anchor_off_rows["mlp_control"],
                cluster_by_id,
                "ndcg@10",
                n_resamples=2000,
                seed=42,
            ),
        },
    }

    # 6. Pre-registered ranking & provisional recommendation logic (strictly mechanical!).
    ranking_order = sorted(
        [s["id"] for s in MODEL_SPECS],
        key=lambda m: (
            -systems_e2e[m]["ndcg@10"],
            -systems_e2e[m]["mrr"],
            -systems_e2e[m]["hit@1"],
            model_meta[m]["latency_single_case_ms"]["p95"],
        ),
    )
    top_model = ranking_order[0]
    def _ci_pos(a: str, b: str) -> bool:
        return bool(paired_cis[f"{a}_minus_{b}"]["ndcg@10"]["statistically_positive_95"])

    gnn_wins = {
        g: {
            "beats_c1_95": _ci_pos(g, "graph_assisted_c1"),
            "beats_lgb_tuned_95": _ci_pos(g, "lgb_tuned"),
            "beats_mlp_control_95": _ci_pos(g, "mlp_control"),
            "beats_graph_disabled_95": _ci_pos(g, f"{g}_graph_disabled_G"),
            "beats_edge_shuffled_diag_95": _ci_pos(g, f"{g}_edge_shuffled_diag"),
        }
        for g in ("compact_gnn", "primary_gnn")
    }
    if all(
        gnn_wins["compact_gnn"][k]
        for k in (
            "beats_c1_95",
            "beats_lgb_tuned_95",
            "beats_mlp_control_95",
            "beats_graph_disabled_95",
        )
    ):
        recommendation = "PROVISIONAL_SINGLE_SEED_COMPACT_GNN_PENDING_MULTISEED_G3"
    elif all(
        gnn_wins["primary_gnn"][k]
        for k in (
            "beats_c1_95",
            "beats_lgb_tuned_95",
            "beats_mlp_control_95",
            "beats_graph_disabled_95",
        )
    ):
        recommendation = "PROVISIONAL_SINGLE_SEED_PRIMARY_GNN_PENDING_MULTISEED_G3"
    elif _ci_pos("lgb_tuned", "graph_assisted_c1"):
        recommendation = "PROVISIONAL_FALLBACK_LGB_TUNED_OR_C1_GNN_BAR_NOT_MET"
    else:
        recommendation = "SHIP_C1_DETERMINISTIC_FLOOR"

    nodes_512_count = sum(1 for r in ds.records if r.node_kinds.shape[0] >= 512)
    payload: dict[str, Any] = {
        "evaluated_at_utc": datetime.now(tz=UTC).isoformat(),
        "protocol_path": str(PROTOCOL_PATH.relative_to(REPO_ROOT)),
        "protocol_sha256": proto_sha,
        "test_release_sha256sums_sha256": rel_sums_sha,
        "runtime_versions": {
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "torch": torch.__version__,
            "lightgbm": lgb.__version__,
        },
        "denominators": {
            "eligible_total": n_e2e,
            "succeeded": n_succ,
            "failed_in_e2e_denom": n_fail,
            "failed_ids": [str(r["instance_id"]) for r in failed_rows],
            "nodes_512_count": nodes_512_count,
            "repo_family_clusters": len(set(cluster_by_id.values())),
        },
        "c1_formula_parity_ndcg10_abs_diff": round(c1_parity_diff, 6),
        "parity_checks": parity_checks,
        "model_metadata": model_meta,
        "end_to_end_metrics": systems_e2e,
        "succeeded_metrics": systems_succ,
        "matched_anchor_protection": {
            "note": (
                "Diagnostic-only sensitivity checks; primary results use each frozen bundle's "
                "native protect_direct_anchors setting without post-hoc tuning."
            ),
            "all_hard_band_on_e2e": anchor_hard_band_e2e,
            "all_anchor_off_e2e": anchor_off_e2e,
            "paired_cis_ndcg10": matched_anchor_cis,
        },
        "paired_cluster_bootstrap_95_cis": paired_cis,
        "slices_succeeded_by_system": slices_by_system,
        "held_out_provenance_slices": held_out_prov_slices,
        "ranking_order": ranking_order,
        "top_ranked_model": top_model,
        "gnn_promotion_checks": gnn_wins,
        "deployment_recommendation": recommendation,
        "explicit_limitations": [
            "Single random seed (seed=42) across all 5 full models; "
            "Blueprint Gate G3 (>=3 seeds) is NOT yet satisfied.",
            "Homogenized (untyped) GNN experiment was intentionally skipped; "
            "DO NOT claim typed relations outperform untyped relations.",
            "No retrained edge-shuffled GNN control exists; "
            "edge_shuffled_diag and graph_disabled_G are inference-time diagnostics only.",
            "lgb_default stopped at best_iteration=2 (underfit default hyperparameters).",
            "Native anchor protection differs: LightGBM=False vs neural=True; "
            "matched checks reported separately.",
            "All 1,892 eligible test cases carry license_commit_verified=False; "
            "1,216 lack source_url; 1,888 lack issue_url.",
            "Runtime skew vs Colab training: torch 2.14.1+cu130 -> 2.16.0+cpu, "
            "lightgbm 4.6.0 -> 4.7.0 (0.00e+00 parity verified).",
            "primary_gnn (4.31 MB) and mlp_control (2.13 MB) exceed the <2 MB weight target.",
            "Deep AST extractors cover Python/TS/TSX/JS/JSX (~68.8%); "
            "remaining languages use lexical/basic extraction.",
        ],
    }

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_json = REPORTS_DIR / "test_final_evaluation.json"
    out_md = REPORTS_DIR / "test_final_evaluation.md"
    out_json.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # Build concise, accurate Markdown report.
    md_lines = [
        "# OntoGraph Phase 3 — Final Held-Out Test Evaluation Report",
        "",
        f"- **Evaluated (UTC):** `{payload['evaluated_at_utc']}`",
        f"- **Protocol:** `{payload['protocol_path']}` (`SHA-256`: `{proto_sha}`)",
        f"- **Test Release `SHA256SUMS`:** `{rel_sums_sha}`",
        f"- **Denominator:** **`{n_e2e}` eligible** (`{n_succ}` succeeded, "
        f"`{n_fail}` failed counted as `0.0` misses; "
        f"`{len(set(cluster_by_id.values()))}` `repo_family_id` clusters)",
        f"- **Runtime:** Python `{sys.version.split()[0]}`, NumPy `{np.__version__}`, "
        f"PyTorch `{torch.__version__}`, LightGBM `{lgb.__version__}`",
        f"- **Top Model (pre-registered tie-break):** **`{top_model}`**",
        f"- **Deployment Recommendation:** **`{recommendation}`**",
        "",
        "> **Scope notice:** The homogenized (untyped) GNN experiment was intentionally skipped. "
        "**No claim is made that typed relations outperform untyped relations.** "
        "All five full models use a single seed (`seed=42`); Blueprint Gate G3 (`>= 3` seeds) "
        "remains open until multi-seed runs are completed.",
        "",
        "## 1. Main Results — End-to-End (`n=1,892`, Native Exported Policies)",
        "",
        "| System | E2E `nDCG@10` | `MRR` | `Hit@1` | `Hit@3` | `Hit@5` | `Hit@10` | "
        "`Any-Gold` | `All-Gold` | Succ `nDCG@10` | Anchor Prot |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        _fmt_table_row(
            "weighted_bm25",
            systems_e2e["weighted_bm25"],
            systems_succ["weighted_bm25"],
            "n/a",
        ),
        _fmt_table_row(
            "graph_assisted_c1",
            systems_e2e["graph_assisted_c1"],
            systems_succ["graph_assisted_c1"],
            "`True` (band)",
        ),
    ]
    for s in MODEL_SPECS:
        mid = s["id"]
        md_lines.append(
            _fmt_table_row(
                mid,
                systems_e2e[mid],
                systems_succ[mid],
                f"`{model_meta[mid]['native_protect_direct_anchors']}`",
            )
        )
    md_lines.extend(["", "### Inference-Time Diagnostic Ablations *(NOT retrained controls)*", ""])
    md_lines.append(
        "| Diagnostic | E2E `nDCG@10` | `MRR` | `Hit@1` | `Hit@3` | `Hit@5` | `Hit@10` | "
        "`Any-Gold` | `All-Gold` | Succ `nDCG@10` | Type |"
    )
    md_lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
    for dk in (
        "compact_gnn_graph_disabled_G",
        "compact_gnn_edge_shuffled_diag",
        "primary_gnn_graph_disabled_G",
        "primary_gnn_edge_shuffled_diag",
    ):
        md_lines.append(_fmt_table_row(dk, systems_e2e[dk], systems_succ[dk], "inference-time"))

    md_lines.extend(
        [
            "",
            "## 2. Paired Repository-Family-Clustered Bootstrap 95% CIs "
            "(`E2E n=1,892`, `2,000` resamples)",
            "",
            "| Comparison (`A - B`) | `Δ nDCG@10` | 95% CI | Sig `+`? | "
            "`Δ MRR` [CI] | `Δ Hit@1` [CI] |",
            "| --- | ---: | --- | --- | --- | --- |",
        ]
    )
    for pkey in (
        "compact_gnn_minus_graph_assisted_c1",
        "compact_gnn_minus_weighted_bm25",
        "compact_gnn_minus_lgb_tuned",
        "compact_gnn_minus_mlp_control",
        "compact_gnn_minus_primary_gnn",
        "compact_gnn_minus_compact_gnn_graph_disabled_G",
        "compact_gnn_minus_compact_gnn_edge_shuffled_diag",
        "primary_gnn_minus_graph_assisted_c1",
        "primary_gnn_minus_lgb_tuned",
        "primary_gnn_minus_mlp_control",
        "primary_gnn_minus_primary_gnn_graph_disabled_G",
        "primary_gnn_minus_primary_gnn_edge_shuffled_diag",
        "lgb_tuned_minus_graph_assisted_c1",
        "lgb_tuned_minus_mlp_control",
        "lgb_tuned_minus_lgb_default",
        "mlp_control_minus_graph_assisted_c1",
        "lgb_default_minus_graph_assisted_c1",
    ):
        c_n = paired_cis[pkey]["ndcg@10"]
        c_m = paired_cis[pkey]["mrr"]
        c_h = paired_cis[pkey]["hit@1"]
        md_lines.append(
            f"| `{pkey}` | `{c_n['mean_diff']:+.4f}` | "
            f"`[{c_n['ci_low']:+.4f}, {c_n['ci_high']:+.4f}]` | "
            f"`{c_n['statistically_positive_95']}` | "
            f"`{c_m['mean_diff']:+.4f}` `[{c_m['ci_low']:+.4f}, {c_m['ci_high']:+.4f}]` | "
            f"`{c_h['mean_diff']:+.4f}` `[{c_h['ci_low']:+.4f}, {c_h['ci_high']:+.4f}]` |"
        )

    md_lines.extend(
        [
            "",
            "## 3. Matched Anchor-Protection Sensitivity *(Diagnostic Only)*",
            "",
            "| Model | Native `nDCG@10` | All Hard-Band `ON` | All Anchor `OFF` | "
            "`no_direct_anchor` | `has_direct_anchor` |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for s in MODEL_SPECS:
        mid = s["id"]
        no_a = slices_by_system[mid]["anchor_presence"]["no_direct_anchor"]
        ha_a = slices_by_system[mid]["anchor_presence"]["has_direct_anchor"]
        md_lines.append(
            f"| `{mid}` | `{systems_e2e[mid]['ndcg@10']:.4f}` | "
            f"`{anchor_hard_band_e2e[mid]['ndcg@10']:.4f}` | "
            f"`{anchor_off_e2e[mid]['ndcg@10']:.4f}` | "
            f"`{no_a['ndcg@10']:.4f}` (`n={no_a['denominator']}`) | "
            f"`{ha_a['ndcg@10']:.4f}` (`n={ha_a['denominator']}`) |"
        )

    md_lines.extend(
        [
            "",
            "Matched anchor-protection paired bootstrap 95% CIs (`nDCG@10`, `E2E n=1,892`):",
            *[
                f"- `{mode}` `{pair}`: "
                f"`{ci['mean_diff']:+.4f}` `[{ci['ci_low']:+.4f}, {ci['ci_high']:+.4f}]` "
                f"(sig `+`: `{ci['statistically_positive_95']}`)"
                for mode, pmap in matched_anchor_cis.items()
                for pair, ci in pmap.items()
            ],
            "",
            "## 4. CPU Latency, Isolated Peak RSS & Artifact Size",
            "",
            "| Model | Size | `< 2 MB`? | Single `mean/p50/p95/max` (ms) | "
            "`512`-node `p95` (ms) | Batched (ms/case) | Peak RSS (MiB) |",
            "| --- | ---: | --- | --- | ---: | ---: | ---: |",
        ]
    )
    for s in MODEL_SPECS:
        mid = s["id"]
        mm = model_meta[mid]
        ls = mm["latency_single_case_ms"]
        l5 = mm["latency_512_nodes_ms"]
        l5_str = f"{l5['p95']:.2f} (`n={int(l5['count'])}`)" if l5["count"] > 0 else "n/a"
        md_lines.append(
            f"| `{mid}` | `{mm['artifact_size_bytes'] / 1024:.1f} KB` | "
            f"`{mm['meets_2mb_target']}` | "
            f"`{ls['mean']:.2f} / {ls['p50']:.2f} / {ls['p95']:.2f} / {ls['max']:.2f}` | "
            f"{l5_str} | `{mm['latency_batched_ms_per_case']:.4f}` | "
            f"`{mm['isolated_rss_probe']['peak_rss_mib']:.1f}` |"
        )

    md_lines.extend(
        [
            "",
            "## 5. Language Slices (`nDCG@10`, Succeeded `n=1,890`)",
            "",
            "| Language | `n` | `C1` | `lgb_tuned` | `mlp_control` | "
            "`compact_gnn` | `primary_gnn` | Low `n`? |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for lang in sorted(slices_by_system["graph_assisted_c1"]["language"]):
        c1_l = slices_by_system["graph_assisted_c1"]["language"][lang]
        md_lines.append(
            f"| `{lang}` | `{c1_l['denominator']}` | `{c1_l['ndcg@10']:.4f}` | "
            f"`{slices_by_system['lgb_tuned']['language'][lang]['ndcg@10']:.4f}` | "
            f"`{slices_by_system['mlp_control']['language'][lang]['ndcg@10']:.4f}` | "
            f"`{slices_by_system['compact_gnn']['language'][lang]['ndcg@10']:.4f}` | "
            f"`{slices_by_system['primary_gnn']['language'][lang]['ndcg@10']:.4f}` | "
            f"`{c1_l['low_sample_warning']}` |"
        )

    md_lines.extend(
        [
            "",
            "## 6. Explicit Limitations",
            *[f"- {lim}" for lim in payload["explicit_limitations"]],
            "",
        ]
    )
    out_md.write_text("\n".join(md_lines), encoding="utf-8")
    print(f"Wrote {out_json} and {out_md}")
    print(
        json.dumps(
            {
                "ranking_order": ranking_order,
                "recommendation": recommendation,
                "gnn_promotion_checks": gnn_wins,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
