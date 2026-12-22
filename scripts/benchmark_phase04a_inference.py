"""Phase 4A CPU inference benchmark & full 1,951-case validation parity receipt generator.

Measures each ranking mode (`light`, `fast`, `graph`, `graph_safetensors`) in an isolated
subprocess so cold init, PyTorch import absence, and RSS/memory figures are uncontaminated.
Uses strictly the validation split (`data/phase03/release_OntoGraph_20K_graphs_v1/shards/
validation/`) — never the held-out test split.
"""

from __future__ import annotations

import argparse
import io
import json
import platform
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
VAL_SHARDS_DIR = (
    REPO_ROOT
    / "data"
    / "phase03"
    / "release_OntoGraph_20K_graphs_v1"
    / "shards"
    / "validation"
)
MODELS_ROOT = REPO_ROOT / "artifacts" / "models"
FIXTURE_REPO = REPO_ROOT / "tests" / "fixtures" / "full_stack_web"
LGB_VAL_PER_CASE = (
    REPO_ROOT
    / "artifacts"
    / "reports"
    / "lightgbm_lambdamart_s42_tuned"
    / "lightgbm_per_case_val.json"
)
GNN_VAL_METRICS = (
    REPO_ROOT
    / "artifacts"
    / "models"
    / "compact_typed_s42_full_v1"
    / "gnn_validation_metrics.json"
)


def _read_proc_mem_mib() -> dict[str, float]:
    out: dict[str, float] = {}
    status_path = Path("/proc/self/status")
    if status_path.is_file():
        for line in status_path.read_text(encoding="utf-8").splitlines():
            for key in ("VmRSS", "VmHWM"):
                if line.startswith(f"{key}:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        out[key] = round(int(parts[1]) / 1024.0, 3)
    return out


def _percentiles(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0, "mean_ms": None, "p50_ms": None, "p95_ms": None, "max_ms": None}
    arr = np.asarray(values, dtype=np.float64)
    return {
        "n": int(arr.size),
        "mean_ms": round(float(arr.mean()), 4),
        "p50_ms": round(float(np.percentile(arr, 50)), 4),
        "p95_ms": round(float(np.percentile(arr, 95)), 4),
        "max_ms": round(float(arr.max()), 4),
    }


def _node_bucket(n_nodes: int) -> str:
    if n_nodes < 64:
        return "0-63"
    if n_nodes < 128:
        return "64-127"
    if n_nodes < 256:
        return "128-255"
    if n_nodes < 512:
        return "256-511"
    return "512"


def _load_all_validation_cases() -> list[tuple[Any, np.ndarray, dict[str, Any]]]:
    from ontograph.inference.contracts import CandidateGraphInputs

    shards = sorted(VAL_SHARDS_DIR.glob("*.tar.gz"))
    cases: list[tuple[CandidateGraphInputs, np.ndarray, dict[str, Any]]] = []
    for sh in shards:
        with tarfile.open(sh, "r:gz") as tf:
            by_id: dict[str, dict[str, bytes]] = {}
            for m in tf.getmembers():
                if not m.isfile() or "/" not in m.name:
                    continue
                cid, fname = m.name.split("/", 1)
                if fname in (
                    "features.npz",
                    "alignment_and_labels.npz",
                    "features.manifest.json",
                    "metadata.json",
                ):
                    ef = tf.extractfile(m)
                    if ef is not None:
                        by_id.setdefault(cid, {})[fname] = ef.read()
        for cid in sorted(by_id.keys()):
            entry = by_id[cid]
            if len(entry) < 4:
                continue
            fman = json.loads(entry["features.manifest.json"])
            meta = json.loads(entry["metadata.json"])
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
            cases.append((inp, gt_labels, meta))
    return cases


def _make_synthetic_512_case(n_edges: int, seed: int) -> Any:
    from ontograph.inference.contracts import CandidateGraphInputs
    from ontograph.training.schema import (
        DISABLED_FEATURE_INDICES,
        FEATURE_DIM,
        NUM_DIRECTIONAL_RELATIONS,
        NUM_NODE_KINDS,
        SLOT_BM25_NORM,
        SLOT_BM25_RECIP_RANK,
        SLOT_IN_PROJECTED_GRAPH,
        SLOT_IS_DIRECT_ANCHOR,
    )

    rng = np.random.default_rng(seed)
    n_nodes = 512
    n_cands = 256
    feats = np.abs(rng.standard_normal((n_cands, FEATURE_DIM))).astype(np.float32) * 0.25
    feats[:, SLOT_BM25_NORM] = np.linspace(1.0, 0.05, n_cands, dtype=np.float32)
    feats[:, SLOT_BM25_RECIP_RANK] = 1.0 / np.arange(1, n_cands + 1, dtype=np.float32)
    feats[:, SLOT_IS_DIRECT_ANCHOR] = 0.0
    feats[:3, SLOT_IS_DIRECT_ANCHOR] = 1.0
    feats[:, SLOT_IN_PROJECTED_GRAPH] = 1.0
    for d in DISABLED_FEATURE_INDICES:
        feats[:, d] = 0.0

    c2n = np.arange(n_cands, dtype=np.int32)
    nk = rng.integers(0, NUM_NODE_KINDS, size=n_nodes, dtype=np.int8)
    nk[:n_cands] = 0
    nfm = np.zeros(n_nodes, dtype=np.int8)
    nfm[:n_cands] = 1
    n2c = np.full(n_nodes, -1, dtype=np.int32)
    n2c[:n_cands] = np.arange(n_cands, dtype=np.int32)

    half_e = n_edges // 2
    fwd_src = rng.integers(0, n_nodes, size=half_e, dtype=np.int32)
    fwd_dst = rng.integers(0, n_nodes, size=half_e, dtype=np.int32)
    fwd_rel = rng.integers(0, 9, size=half_e, dtype=np.int8)
    fwd_conf = rng.uniform(0.3, 1.0, size=half_e).astype(np.float32)
    es = np.concatenate([fwd_src, fwd_dst])
    ed = np.concatenate([fwd_dst, fwd_src])
    er = np.concatenate([fwd_rel, (fwd_rel + 9).astype(np.int8)])
    ec = np.concatenate([fwd_conf, fwd_conf])
    assert int(er.max()) < NUM_DIRECTIONAL_RELATIONS

    inp = CandidateGraphInputs(
        query_id=f"synthetic_512_e{n_edges}_s{seed}",
        features=feats,
        file_ids=tuple(range(1, n_cands + 1)),
        paths=tuple(f"src/file_{i}.py" for i in range(n_cands)),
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
    return inp


def _run_mode_worker(mode_label: str, cpu_threads: int) -> dict[str, Any]:
    from ontograph.api import IndexPolicy, SyncOptions, sync
    from ontograph.inference import InferenceConfig, InferenceEngine, RankingMode

    mem_before = _read_proc_mem_mib()
    prefer_st = mode_label == "graph_safetensors"
    req_mode = RankingMode.GRAPH if mode_label.startswith("graph") else RankingMode(mode_label)
    cfg = InferenceConfig(
        default_mode=req_mode,
        model_root=MODELS_ROOT,
        prefer_safetensors=prefer_st,
        cpu_threads=cpu_threads,
    )
    eng = InferenceEngine(cfg)
    cases = _load_all_validation_cases()
    assert len(cases) > 0, "No validation cases found"

    # Explicit cold model initialization measurement (without query scoring)
    t_init = time.perf_counter()
    if req_mode == RankingMode.FAST:
        b = eng._lgb.load()
        artifact_size = b.model_size_bytes
        model_id = b.model_id
    elif req_mode == RankingMode.GRAPH:
        gb = eng._gnn.load()
        artifact_size = gb.weights_size_bytes
        model_id = gb.model_id
    else:
        artifact_size = 0
        model_id = "deterministic_c1"
    cold_init_ms = (time.perf_counter() - t_init) * 1000.0
    mem_after_init = _read_proc_mem_mib()

    torch_imported = "torch" in sys.modules
    lgb_imported = "lightgbm" in sys.modules

    # Measure first-query latency on a fresh engine instance so init+first forward are captured
    eng_cold = InferenceEngine(cfg)
    t_fq = time.perf_counter()
    _, fq_meta = eng_cold.rank(cases[0][0], mode=req_mode)
    first_query_ms = (time.perf_counter() - t_fq) * 1000.0
    del eng_cold

    # Warm ranking-only latencies across ALL validation cases
    warm_all: list[float] = []
    by_bucket: dict[str, list[float]] = {
        "0-63": [],
        "64-127": [],
        "128-255": [],
        "256-511": [],
        "512": [],
    }
    largest_inp = cases[0][0]
    for inp, _gt, _meta in cases:
        t0 = time.perf_counter()
        _, rmeta = eng.rank(inp, mode=req_mode)
        dt = (time.perf_counter() - t0) * 1000.0
        assert not rmeta.degraded, f"Unexpected fallback in {mode_label}: {rmeta.fallback_reason}"
        warm_all.append(dt)
        by_bucket[_node_bucket(inp.num_nodes)].append(dt)
        if inp.num_nodes > largest_inp.num_nodes:
            largest_inp = inp

    # Synthetic 512-node stress tests (clearly labeled synthetic!)
    synth_512: dict[str, Any] = {}
    for edge_cnt in (2048, 4096, 8192):
        inp512 = _make_synthetic_512_case(edge_cnt, seed=100 + edge_cnt)
        # 5 warmup iterations
        for _ in range(5):
            eng.rank(inp512, mode=req_mode)
        lats: list[float] = []
        for _ in range(50):
            t0 = time.perf_counter()
            eng.rank(inp512, mode=req_mode)
            lats.append((time.perf_counter() - t0) * 1000.0)
        synth_512[f"512n_256c_{edge_cnt}e"] = _percentiles(lats)

    # Full live retrieval + ranking benchmark on tests/fixtures/full_stack_web
    live_full_ms: list[float] = []
    live_ret_ms: list[float] = []
    live_rank_ms: list[float] = []
    with tempfile.TemporaryDirectory() as td:
        cdir = Path(td) / "cache"
        sync(FIXTURE_REPO, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cdir))
        # 5 warmups
        for _ in range(5):
            eng.locate(
                FIXTURE_REPO,
                query="orders submit route handler",
                mode=req_mode,
                cache_dir=cdir,
            )
        for _ in range(50):
            res = eng.locate(
                FIXTURE_REPO,
                query="orders submit route handler",
                mode=req_mode,
                cache_dir=cdir,
            )
            live_full_ms.append(res.total_ms)
            live_ret_ms.append(res.retrieval_ms)
            live_rank_ms.append(res.ranking.ranking_ms)

    # Repeated-query memory stability test (500 queries on largest real validation graph)
    rss_trace: dict[str, float] = {}
    for q_idx in range(1, 501):
        eng.rank(largest_inp, mode=req_mode)
        if q_idx in (50, 250, 500):
            rss_trace[f"rss_after_{q_idx}_mib"] = _read_proc_mem_mib().get("VmRSS", 0.0)
    rss_delta = round(rss_trace["rss_after_500_mib"] - rss_trace["rss_after_50_mib"], 3)
    mem_final = _read_proc_mem_mib()

    return {
        "mode_label": mode_label,
        "requested_mode": req_mode.value,
        "actual_ranker": fq_meta.actual_ranker,
        "model_id": model_id,
        "artifact_size_bytes": artifact_size,
        "under_2mib_target": artifact_size < 2 * 1024 * 1024,
        "cpu_threads": cpu_threads,
        "torch_imported": torch_imported,
        "lightgbm_imported": lgb_imported,
        "cold_model_init_ms": round(cold_init_ms, 4),
        "first_query_with_init_ms": round(first_query_ms, 4),
        "validation_ranking_only": _percentiles(warm_all),
        "validation_by_node_bucket": {k: _percentiles(v) for k, v in by_bucket.items()},
        "synthetic_512_node_stress": synth_512,
        "live_fixture_full_stack_web_13_files": {
            "full_total": _percentiles(live_full_ms),
            "retrieval_only": _percentiles(live_ret_ms),
            "ranking_only": _percentiles(live_rank_ms),
        },
        "memory_mib": {
            "baseline_before_init": mem_before,
            "after_init": mem_after_init,
            "final": mem_final,
            "repeat_500_queries_node_count": largest_inp.num_nodes,
            "repeat_500_queries_edge_count": largest_inp.num_edges,
            **rss_trace,
            "rss_delta_50_to_500_mib": rss_delta,
        },
    }


def _run_full_parity(cpu_threads: int) -> dict[str, Any]:
    import lightgbm as lgb
    import torch

    from ontograph.inference import InferenceConfig, deterministic_rank_order
    from ontograph.inference.artifacts import verify_compact_gnn_bundle
    from ontograph.inference.gnn_ranker import CompactGNNRanker
    from ontograph.inference.lightgbm_ranker import LightGBMRanker
    from ontograph.training.batching import batch_inputs_to_torch, collate_graph_batch
    from ontograph.training.features import FeaturePreprocessor
    from ontograph.training.gnn import GNNConfig, build_model
    from ontograph.training.metrics import (
        aggregate_case_metrics,
        per_case_metrics_from_ranks,
        ranks_from_scores,
    )

    cases = _load_all_validation_cases()
    total_cands = sum(inp.num_candidates for inp, _gt, _m in cases)

    # 1. LightGBM parity across ALL 1,951 validation cases
    lgb_dir = MODELS_ROOT / "lightgbm_lambdamart_s42_tuned"
    lgb_ranker = LightGBMRanker(
        InferenceConfig(lightgbm_bundle_dir=lgb_dir, cpu_threads=cpu_threads)
    )
    lgb_bundle = lgb_ranker.load()
    ref_booster = lgb.Booster(model_file=str(lgb_dir / "lightgbm_model.txt"))
    saved_lgb_rows = {
        str(r["instance_id"]): r
        for r in json.loads(LGB_VAL_PER_CASE.read_text(encoding="utf-8"))
    }
    lgb_max_diff = 0.0
    lgb_rank_mismatches = 0
    lgb_metric_max_drift = 0.0
    lgb_case_metrics: list[dict[str, float]] = []
    for inp, gt, _meta in cases:
        s_prod = lgb_ranker.score(inp)
        s_ref = np.asarray(
            ref_booster.predict(
                inp.features, num_iteration=lgb_bundle.best_iteration, num_threads=cpu_threads
            ),
            dtype=np.float32,
        )
        if s_ref.size:
            lgb_max_diff = max(lgb_max_diff, float(np.max(np.abs(s_prod - s_ref))))
        if deterministic_rank_order(s_prod).tolist() != deterministic_rank_order(s_ref).tolist():
            lgb_rank_mismatches += 1
        ref_r = saved_lgb_rows[inp.query_id]
        gc = int(ref_r["gold_count"])
        ranks, in_pool = ranks_from_scores(s_prod, gt, total_gold_count=gc)
        m = per_case_metrics_from_ranks(gold_ranks=ranks, gold_count=gc, in_pool_count=in_pool)
        lgb_case_metrics.append(m)
        for mk in ("ndcg@10", "mrr", "hit@1", "hit@10"):
            lgb_metric_max_drift = max(
                lgb_metric_max_drift, abs(float(m[mk]) - float(ref_r[mk]))
            )
    lgb_agg = aggregate_case_metrics(lgb_case_metrics, failed_count=0)

    # 2. Compact GNN parity (NPZ & Safetensors) across ALL 1,951 validation cases
    gnn_dir = MODELS_ROOT / "compact_typed_s42_full_v1"
    r_npz = CompactGNNRanker(
        InferenceConfig(
            compact_gnn_bundle_dir=gnn_dir, prefer_safetensors=False, cpu_threads=cpu_threads
        )
    )
    r_st = CompactGNNRanker(
        InferenceConfig(
            compact_gnn_bundle_dir=gnn_dir, prefer_safetensors=True, cpu_threads=cpu_threads
        )
    )
    b_npz = r_npz.load()
    r_st.load()
    verify_compact_gnn_bundle(gnn_dir, InferenceConfig(compact_gnn_bundle_dir=gnn_dir))
    ref_prep = FeaturePreprocessor.from_dict(
        json.loads((gnn_dir / "gnn_preprocessing.json").read_text(encoding="utf-8"))
    )
    ref_cfg = GNNConfig.from_dict(
        json.loads((gnn_dir / "gnn_config.json").read_text(encoding="utf-8"))["model_config"]
    )
    ref_model = build_model(ref_cfg)
    with np.load(gnn_dir / "ontograph_compact.npz", allow_pickle=False) as z:
        ref_model.load_state_dict({k: torch.from_numpy(z[k].copy()) for k in z.files}, strict=True)
    ref_model.eval()

    class _RefCase:
        def __init__(self, inp: Any) -> None:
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

    gnn_max_diff_ref = 0.0
    gnn_max_diff_st = 0.0
    gnn_rank_mismatches_ref = 0
    gnn_rank_mismatches_st = 0
    gnn_case_metrics: list[dict[str, float]] = []
    for inp, gt, meta in cases:
        s_npz = r_npz.score(inp)
        s_st = r_st.score(inp)
        bi, _ = collate_graph_batch(
            _RefCase(inp),
            [0],
            ref_prep,
            relation_mode="typed",
            use_edge_conf=ref_cfg.use_edge_conf,
        )
        ti = batch_inputs_to_torch(bi, torch.device("cpu"))
        with torch.inference_mode():
            s_ref = ref_model(ti).detach().cpu().numpy().astype(np.float32)
        if s_ref.size:
            gnn_max_diff_ref = max(gnn_max_diff_ref, float(np.max(np.abs(s_npz - s_ref))))
            gnn_max_diff_st = max(gnn_max_diff_st, float(np.max(np.abs(s_npz - s_st))))
        ord_npz = deterministic_rank_order(s_npz).tolist()
        if ord_npz != deterministic_rank_order(s_ref).tolist():
            gnn_rank_mismatches_ref += 1
        if ord_npz != deterministic_rank_order(s_st).tolist():
            gnn_rank_mismatches_st += 1
        gt_ph = meta.get("ground_truth_post_hoc", {})
        gc = int(gt_ph.get("gold_file_count", int(gt.sum())))
        ranks, in_pool = ranks_from_scores(s_npz, gt, total_gold_count=gc)
        gnn_case_metrics.append(
            per_case_metrics_from_ranks(gold_ranks=ranks, gold_count=gc, in_pool_count=in_pool)
        )

    gnn_agg = aggregate_case_metrics(gnn_case_metrics, failed_count=0)
    gnn_saved = json.loads(GNN_VAL_METRICS.read_text(encoding="utf-8"))["val_succeeded"]

    return {
        "split": "validation",
        "cases_checked": len(cases),
        "candidates_checked": total_cands,
        "atol": 1e-5,
        "lightgbm_version_runtime": lgb.__version__,
        "torch_version_runtime": torch.__version__,
        "lightgbm": {
            "model_id": lgb_bundle.model_id,
            "best_iteration": lgb_bundle.best_iteration,
            "max_abs_diff_vs_ref_booster": lgb_max_diff,
            "rank_mismatches_vs_ref_booster": lgb_rank_mismatches,
            "max_metric_drift_vs_saved_val_per_case": lgb_metric_max_drift,
            "val_succeeded_reproduced": {
                k: round(float(lgb_agg[k]), 4)
                for k in ("ndcg@10", "mrr", "hit@1", "hit@3", "hit@5", "hit@10")
            },
            "passed": (
                lgb_max_diff <= 1e-5
                and lgb_rank_mismatches == 0
                and lgb_metric_max_drift <= 1e-5
            ),
        },
        "compact_gnn": {
            "model_id": b_npz.model_id,
            "parameter_count": b_npz.parameter_count,
            "max_abs_diff_npz_vs_ref": gnn_max_diff_ref,
            "max_abs_diff_npz_vs_safetensors": gnn_max_diff_st,
            "rank_mismatches_npz_vs_ref": gnn_rank_mismatches_ref,
            "rank_mismatches_npz_vs_safetensors": gnn_rank_mismatches_st,
            "val_succeeded_reproduced": {
                k: round(float(gnn_agg[k]), 4)
                for k in ("ndcg@10", "mrr", "hit@1", "hit@3", "hit@5", "hit@10")
            },
            "val_succeeded_saved_manifest": {
                k: gnn_saved[k]
                for k in ("ndcg@10", "mrr", "hit@1", "hit@3", "hit@5", "hit@10")
            },
            "passed": (
                gnn_max_diff_ref <= 1e-5
                and gnn_max_diff_st <= 1e-5
                and gnn_rank_mismatches_ref == 0
                and gnn_rank_mismatches_st == 0
            ),
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", default=None)
    ap.add_argument("--parity-only", action="store_true")
    ap.add_argument("--cpu-threads", type=int, default=2)
    ap.add_argument(
        "--out-dir",
        type=Path,
        default=REPO_ROOT / "reports" / "phase04",
    )
    args = ap.parse_args()

    if args.worker:
        print(json.dumps(_run_mode_worker(args.worker, args.cpu_threads)))
        return 0
    if args.parity_only:
        print(json.dumps(_run_full_parity(args.cpu_threads)))
        return 0

    args.out_dir.mkdir(parents=True, exist_ok=True)
    modes = ("light", "fast", "graph", "graph_safetensors")
    mode_results: dict[str, Any] = {}
    for m in modes:
        proc = subprocess.run(
            [sys.executable, __file__, "--worker", m, "--cpu-threads", str(args.cpu_threads)],
            capture_output=True,
            text=True,
            check=True,
        )
        mode_results[m] = json.loads(proc.stdout.strip().splitlines()[-1])

    p_proc = subprocess.run(
        [sys.executable, __file__, "--parity-only", "--cpu-threads", str(args.cpu_threads)],
        capture_output=True,
        text=True,
        check=True,
    )
    parity = json.loads(p_proc.stdout.strip().splitlines()[-1])

    bench_payload = {
        "hardware": {
            "platform": platform.platform(),
            "python": sys.version.split()[0],
            "cpu_threads_configured": args.cpu_threads,
        },
        "validation_split_note": (
            "Measured strictly on the 1,951 succeeded validation graphs "
            "(never held-out test). Zero real validation graphs reach 512 nodes "
            "(max real nodes=446), so 512-node results are synthetic stress benchmarks."
        ),
        "modes": mode_results,
    }
    (args.out_dir / "phase04a_benchmarks.json").write_text(
        json.dumps(bench_payload, indent=2) + "\n", encoding="utf-8"
    )
    (args.out_dir / "phase04a_parity.json").write_text(
        json.dumps(parity, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Wrote {args.out_dir / 'phase04a_benchmarks.json'}")
    print(f"Wrote {args.out_dir / 'phase04a_parity.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
