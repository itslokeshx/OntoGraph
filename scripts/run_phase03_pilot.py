"""Checkpointed, bounded-concurrency Phase 3B Step 3 pilot runner & metrics generator.

Processes eligible pilot cases from data/phase03/eligibility/eligible_cases.jsonl,
validates every serialized graph, compares weighted BM25 vs graph-assisted retrieval,
records performance/RAM/disk statistics, and estimates full 17,124-case resource needs.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import shutil
import threading
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from prepare_phase03_graphs import (
    DEFAULT_DATASET_DIR,
    DEFAULT_ELIGIBILITY_DIR,
    DEFAULT_WORK_ROOT,
    _dir_size_bytes,
    load_case_rows_batch,
    process_single_case,
    validate_serialized_case,
)

DEFAULT_REPORTS_DIR = Path("reports/phase03")
MIN_FREE_DISK_BYTES = 10 * 1024**3  # 10 GiB safety floor
MIN_AVAIL_RAM_BYTES = 2 * 1024**3  # 2 GiB safety floor


def _read_system_ram() -> dict[str, int]:
    info: dict[str, int] = {}
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].endswith(":"):
                key = parts[0].rstrip(":")
                info[key] = int(parts[1]) * 1024
    total = info.get("MemTotal", 0)
    avail = info.get("MemAvailable", 0)
    return {"total_bytes": total, "avail_bytes": avail, "used_bytes": max(0, total - avail)}


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    pos = (len(ordered) - 1) * (pct / 100.0)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return round(ordered[lo], 3)
    frac = pos - lo
    return round(ordered[lo] * (1.0 - frac) + ordered[hi] * frac, 3)


def _stats_summary(values: list[float]) -> dict[str, float]:
    if not values:
        return {"count": 0, "p50": 0.0, "mean": 0.0, "p95": 0.0, "min": 0.0, "max": 0.0}
    return {
        "count": len(values),
        "p50": _percentile(values, 50.0),
        "mean": round(sum(values) / len(values), 3),
        "p95": _percentile(values, 95.0),
        "min": round(min(values), 3),
        "max": round(max(values), 3),
    }


def _repo_size_bucket(indexed_files: int) -> str:
    if indexed_files < 200:
        return "<200_files"
    if indexed_files < 1000:
        return "200-999_files"
    if indexed_files < 5000:
        return "1000-4999_files"
    return ">=5000_files"


def _dcg_at_k(ranks: list[int | None], k: int = 10) -> float:
    dcg = 0.0
    for r in ranks:
        if r is not None and 1 <= r <= k:
            dcg += 1.0 / math.log2(r + 1.0)
    return dcg


def _ndcg_at_k(ranks: list[int | None], total_gold: int, k: int = 10) -> float:
    if total_gold <= 0:
        return 0.0
    ideal_hits = min(total_gold, k)
    idcg = sum(1.0 / math.log2(i + 2.0) for i in range(ideal_hits))
    if idcg <= 0.0:
        return 0.0
    return _dcg_at_k(ranks, k) / idcg


def _score_case_arm(gold_ranks: list[int | None], total_gold: int) -> dict[str, float]:
    valid_ranks = [r for r in gold_ranks if r is not None]
    first_rank = min(valid_ranks) if valid_ranks else None
    return {
        "any_gold_pool": 1.0 if valid_ranks else 0.0,
        "all_gold_pool": 1.0 if (total_gold > 0 and len(valid_ranks) == total_gold) else 0.0,
        "gold_in_pool_count": float(len(valid_ranks)),
        "gold_total_count": float(total_gold),
        "hit@1": 1.0 if (first_rank is not None and first_rank <= 1) else 0.0,
        "hit@3": 1.0 if (first_rank is not None and first_rank <= 3) else 0.0,
        "hit@5": 1.0 if (first_rank is not None and first_rank <= 5) else 0.0,
        "hit@10": 1.0 if (first_rank is not None and first_rank <= 10) else 0.0,
        "recall@5": (
            sum(1 for r in valid_ranks if r <= 5) / total_gold if total_gold > 0 else 0.0
        ),
        "recall@10": (
            sum(1 for r in valid_ranks if r <= 10) / total_gold if total_gold > 0 else 0.0
        ),
        "mrr": (1.0 / first_rank) if first_rank is not None else 0.0,
        "ndcg@10": _ndcg_at_k(gold_ranks, total_gold, 10),
    }


def _aggregate_metrics(records: list[dict[str, Any]], *, arm: str) -> dict[str, Any]:
    n = len(records)
    if n == 0:
        return {"count": 0}
    sums: Counter[str] = Counter()
    proj_any = 0
    proj_all = 0
    proj_gold = 0
    lost_gold_files = 0
    lost_gold_cases = 0
    total_gold_all = 0
    pool_gold_all = 0

    for rec in records:
        if rec["status"] != "ok":
            # Processing failures remain in denominators scored as 0.0.
            total_gold_all += int(rec.get("gold_file_count", 0))
            continue
        meta = rec["meta"]
        gold_paths = list(meta["ground_truth_post_hoc"]["gold_paths"])
        total_gold = len(gold_paths)
        total_gold_all += total_gold
        if arm == "graph_assisted":
            details = meta["ground_truth_post_hoc"]["gold_details"]
            ranks = [d["candidate_rank"] for d in details]
            in_proj = sum(1 for d in details if d["in_graph_projection"])
            in_pool = sum(1 for d in details if d["in_candidate_pool"])
            lost = in_pool - in_proj
            proj_gold += in_proj
            pool_gold_all += in_pool
            if in_proj > 0:
                proj_any += 1
            if total_gold > 0 and in_proj == total_gold:
                proj_all += 1
            if lost > 0:
                lost_gold_files += lost
                lost_gold_cases += 1
        else:
            bm25 = meta["bm25_baseline"]
            ranks = [bm25["gold_ranks"].get(gp) for gp in gold_paths]
            pool_gold_all += sum(1 for r in ranks if r is not None)

        sc = _score_case_arm(ranks, total_gold)
        for k, v in sc.items():
            sums[k] += v

    out: dict[str, Any] = {
        "count": n,
        "succeeded": sum(1 for r in records if r["status"] == "ok"),
        "failed": sum(1 for r in records if r["status"] != "ok"),
        "candidate_any_gold_coverage": round(sums["any_gold_pool"] / n, 4),
        "candidate_all_gold_coverage": round(sums["all_gold_pool"] / n, 4),
        "candidate_gold_fraction_recovered_micro": (
            round(pool_gold_all / total_gold_all, 4) if total_gold_all > 0 else 0.0
        ),
        "candidate_gold_fraction_recovered_macro": round(
            sum(
                (
                    len(
                        [
                            d
                            for d in r["meta"]["ground_truth_post_hoc"]["gold_details"]
                            if d["in_candidate_pool"]
                        ]
                    )
                    / max(1, len(r["meta"]["ground_truth_post_hoc"]["gold_paths"]))
                )
                if arm == "graph_assisted"
                else (
                    r["meta"]["bm25_baseline"]["gold_in_pool"]
                    / max(1, r["meta"]["bm25_baseline"]["gold_file_count"])
                )
                for r in records
                if r["status"] == "ok"
            )
            / n,
            4,
        ),
        "hit@1": round(sums["hit@1"] / n, 4),
        "hit@3": round(sums["hit@3"] / n, 4),
        "hit@5": round(sums["hit@5"] / n, 4),
        "hit@10": round(sums["hit@10"] / n, 4),
        "recall@5": round(sums["recall@5"] / n, 4),
        "recall@10": round(sums["recall@10"] / n, 4),
        "mrr": round(sums["mrr"] / n, 4),
        "ndcg@10": round(sums["ndcg@10"] / n, 4),
    }
    if arm == "graph_assisted":
        out.update(
            {
                "projected_graph_any_gold_coverage": round(proj_any / n, 4),
                "projected_graph_all_gold_coverage": round(proj_all / n, 4),
                "projected_graph_gold_fraction_micro": (
                    round(proj_gold / total_gold_all, 4) if total_gold_all > 0 else 0.0
                ),
                "gold_files_lost_in_projection": lost_gold_files,
                "cases_with_gold_lost_in_projection": lost_gold_cases,
                "total_gold_files": total_gold_all,
                "total_gold_in_pool": pool_gold_all,
                "total_gold_in_projection": proj_gold,
            }
        )
    return out


def _worker_task(payload: dict[str, Any]) -> dict[str, Any]:
    iid = str(payload["instance_id"])
    t0 = time.perf_counter()
    try:
        meta = process_single_case(
            instance_id=iid,
            dataset_dir=Path(payload["dataset_dir"]),
            eligibility_dir=Path(payload["eligibility_dir"]),
            work_root=Path(payload["work_root"]),
            deadline_ms=float(payload["deadline_ms"]),
            force=bool(payload["force"]),
            preloaded_row=payload["row"],
            preloaded_elig=payload["elig"],
            include_bm25_baseline=True,
        )
        # Re-validate saved artifacts independently.
        val = validate_serialized_case(Path(meta["artifact_dir"]))
        meta["validation"] = val
        if not val["valid"]:
            return {
                "instance_id": iid,
                "split": payload["elig"]["split"],
                "status": "validation_failed",
                "error": f"validation_errors:{val['errors']}",
                "gold_file_count": len(payload["row"]["gt_gold_paths"]),
                "worker_elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "meta": meta,
            }
        if not meta["determinism"]["identical"]:
            return {
                "instance_id": iid,
                "split": payload["elig"]["split"],
                "status": "determinism_failed",
                "error": "determinism_sha256_mismatch",
                "gold_file_count": len(payload["row"]["gt_gold_paths"]),
                "worker_elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "meta": meta,
            }
        return {
            "instance_id": iid,
            "split": payload["elig"]["split"],
            "status": "ok",
            "gold_file_count": len(payload["row"]["gt_gold_paths"]),
            "worker_elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "meta": meta,
        }
    except Exception as exc:
        return {
            "instance_id": iid,
            "split": payload["elig"]["split"],
            "status": "processing_failed",
            "error": f"{type(exc).__name__}: {str(exc)[:500]}",
            "gold_file_count": len(payload["row"]["gt_gold_paths"]),
            "canonical_repo": str(payload["row"]["canonical_repo"]),
            "base_commit": str(payload["row"]["base_commit"]),
            "worker_elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
        }


def _build_reports(
    *,
    results: list[dict[str, Any]],
    pilot_elig: list[dict[str, Any]],
    work_root: Path,
    reports_dir: Path,
    wall_elapsed_s: float,
    peak_sys_ram_bytes: int,
    peak_disk_bytes: int,
    max_workers: int,
) -> dict[str, Any]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    ok_recs = [r for r in results if r["status"] == "ok"]
    fail_recs = [r for r in results if r["status"] != "ok"]

    # Failures JSONL (separate from retrieval misses).
    fail_path = reports_dir / "pilot_failures.jsonl"
    with fail_path.open("w", encoding="utf-8") as fh:
        for fr in sorted(fail_recs, key=lambda x: x["instance_id"]):
            fh.write(
                json.dumps(
                    {
                        "instance_id": fr["instance_id"],
                        "split": fr["split"],
                        "status": fr["status"],
                        "error": fr.get("error", ""),
                        "canonical_repo": fr.get("canonical_repo", ""),
                        "base_commit": fr.get("base_commit", ""),
                    },
                    sort_keys=True,
                )
                + "\n"
            )

    # Metrics: overall, train, validation (all eligible in denom; succeeded_only also included).
    by_split_recs: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in results:
        by_split_recs[rec["split"]].append(rec)

    def _pair_metrics(recs: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "weighted_bm25": _aggregate_metrics(recs, arm="weighted_bm25"),
            "graph_assisted": _aggregate_metrics(recs, arm="graph_assisted"),
        }

    breakdowns: dict[str, dict[str, Any]] = {
        "language": {},
        "framework": {},
        "repo_size": {},
        "file_multiplicity": {},
        "stack_scope": {},
        "verification_tier": {},
    }
    groups: dict[str, dict[str, list[dict[str, Any]]]] = {k: defaultdict(list) for k in breakdowns}
    for rec in results:
        if rec["status"] != "ok":
            continue
        m = rec["meta"]
        groups["language"][str(m["primary_language_bucket"])].append(rec)
        fws = sorted(
            {
                str(fw)
                for fw in (
                    *(m.get("frontend_frameworks") or []),
                    *(m.get("backend_frameworks") or []),
                )
            }
        )
        if not fws:
            groups["framework"]["none_detected"].append(rec)
        else:
            for fw in fws:
                groups["framework"][fw].append(rec)
        groups["repo_size"][_repo_size_bucket(int(m["index_stats"]["indexed_files"]))].append(rec)
        groups["file_multiplicity"][
            "multi_file" if len(m["ground_truth_post_hoc"]["gold_paths"]) >= 2 else "single_file"
        ].append(rec)
        groups["stack_scope"][
            "cross_stack" if bool(m.get("gt_is_cross_stack")) else "same_stack"
        ].append(rec)
        groups["verification_tier"][str(m["verification_tier"])].append(rec)

    for bname, gmap in groups.items():
        for gkey, grecs in sorted(gmap.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            breakdowns[bname][gkey] = _pair_metrics(grecs)

    split_counts = Counter(r["split"] for r in pilot_elig)
    pilot_metrics = {
        "generated_at_utc": datetime.now(tz=UTC).isoformat(),
        "pilot_scope_note": (
            "Pilot is deliberately full-stack-heavy (100% application, 93/99 multi-file, "
            "72/99 cross-stack). Do NOT generalize pilot metrics as representative of all "
            "17,124 eligible cases."
        ),
        "counts": {
            "pilot_eligible_total": len(pilot_elig),
            "accounted_for": len(results),
            "succeeded": len(ok_recs),
            "failed": len(fail_recs),
            "by_split_eligible": dict(sorted(split_counts.items())),
        },
        "overall_all_eligible_denom": _pair_metrics(results),
        "overall_succeeded_only": _pair_metrics(ok_recs),
        "by_split_all_eligible_denom": {
            s: _pair_metrics(by_split_recs[s]) for s in sorted(by_split_recs)
        },
        "breakdowns_succeeded_cases": breakdowns,
    }
    (reports_dir / "pilot_metrics.json").write_text(
        json.dumps(pilot_metrics, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    # Performance benchmarks (fresh non-resumed runs separated where meaningful + overall).
    timing_keys = (
        "fetch_ms",
        "checkout_verify_ms",
        "index_ms",
        "retrieve_ms",
        "projection_ms",
        "serialize_ms",
        "total_case_ms",
    )
    timings_all: dict[str, list[float]] = {k: [] for k in timing_keys}
    timings_fresh: dict[str, list[float]] = {k: [] for k in timing_keys}
    row_load_vals: list[float] = []
    nodes_vals: list[float] = []
    edges_vals: list[float] = []
    cands_vals: list[float] = []
    artifact_bytes_vals: list[float] = []
    repo_bytes_vals: list[float] = []
    cache_bytes_vals: list[float] = []
    vm_hwm_vals: list[float] = []
    repo_reused_cnt = 0
    index_noop_cnt = 0
    retried_cnt = 0
    resumed_cnt = 0
    val_errors_total = 0

    for rec in ok_recs:
        m = rec["meta"]
        tm = m["timings_ms"]
        res = m["resources"]
        val = m["validation"]
        if not val["valid"]:
            val_errors_total += 1
        if m.get("resumed_skip"):
            resumed_cnt += 1
        ch = m.get("cache_hits") or {}
        if ch.get("repo_reused"):
            repo_reused_cnt += 1
        if ch.get("index_noop"):
            index_noop_cnt += 1
        if (m.get("fetch") or {}).get("retried"):
            retried_cnt += 1
        if "row_load_ms" in tm:
            row_load_vals.append(float(tm["row_load_ms"]))
        for k in timing_keys:
            if k in tm:
                timings_all[k].append(float(tm[k]))
                if not m.get("resumed_skip"):
                    timings_fresh[k].append(float(tm[k]))
        nodes_vals.append(float(val["num_nodes"]))
        edges_vals.append(float(val["num_edges"]))
        cands_vals.append(float(val["num_candidates"]))
        artifact_bytes_vals.append(float(res["serialized_case_bytes"]))
        repo_bytes_vals.append(float(res["repo_checkout_bytes"]))
        cache_bytes_vals.append(float(res["ontograph_cache_allocated_bytes"]))
        vm_hwm_vals.append(float(res["vm_hwm_bytes"]))

    disk_repos = _dir_size_bytes(work_root / "repos")
    disk_caches = _dir_size_bytes(work_root / "caches")
    disk_graphs = _dir_size_bytes(work_root / "graphs")
    cur_disk_total = disk_repos + disk_caches + disk_graphs

    pilot_perf = {
        "generated_at_utc": datetime.now(tz=UTC).isoformat(),
        "max_workers": max_workers,
        "total_wall_elapsed_s": round(wall_elapsed_s, 3),
        "cases_total": len(results),
        "cases_succeeded": len(ok_recs),
        "cases_resumed_reused": resumed_cnt,
        "cases_retried_fetch": retried_cnt,
        "cases_failed": len(fail_recs),
        "cache_hit_rate": {
            "repo_reused_count": repo_reused_cnt,
            "repo_reused_rate": round(repo_reused_cnt / max(1, len(ok_recs)), 4),
            "index_noop_count": index_noop_cnt,
            "index_noop_rate": round(index_noop_cnt / max(1, len(ok_recs)), 4),
        },
        "timings_ms_all_ok": {k: _stats_summary(v) for k, v in timings_all.items()},
        "timings_ms_fresh_only": {k: _stats_summary(v) for k, v in timings_fresh.items()},
        "row_load_ms": _stats_summary(row_load_vals),
        "graph_size": {
            "nodes": _stats_summary(nodes_vals),
            "directed_edges": _stats_summary(edges_vals),
            "candidates": _stats_summary(cands_vals),
        },
        "memory_bytes": {
            "peak_system_used_bytes": peak_sys_ram_bytes,
            "worker_vm_hwm_bytes": _stats_summary(vm_hwm_vals),
        },
        "disk_bytes": {
            "peak_work_root_bytes": max(peak_disk_bytes, cur_disk_total),
            "repos_bytes": disk_repos,
            "caches_bytes": disk_caches,
            "graphs_bytes": disk_graphs,
            "per_case_artifact_bytes": _stats_summary(artifact_bytes_vals),
            "per_case_repo_bytes": _stats_summary(repo_bytes_vals),
            "per_case_cache_allocated_bytes": _stats_summary(cache_bytes_vals),
        },
        "integrity_violations": val_errors_total,
    }
    (reports_dir / "pilot_performance.json").write_text(
        json.dumps(pilot_perf, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    # Full 17,124-case estimate based strictly on measured fresh-case means & medians.
    total_eligible_full = 17124
    mean_case_s = (
        pilot_perf["timings_ms_fresh_only"]["total_case_ms"]["mean"] / 1000.0
        if timings_fresh["total_case_ms"]
        else pilot_perf["timings_ms_all_ok"]["total_case_ms"]["mean"] / 1000.0
    )
    p50_case_s = (
        pilot_perf["timings_ms_fresh_only"]["total_case_ms"]["p50"] / 1000.0
        if timings_fresh["total_case_ms"]
        else pilot_perf["timings_ms_all_ok"]["total_case_ms"]["p50"] / 1000.0
    )
    mean_art_b = pilot_perf["disk_bytes"]["per_case_artifact_bytes"]["mean"]
    mean_repo_b = pilot_perf["disk_bytes"]["per_case_repo_bytes"]["mean"]
    mean_cache_b = pilot_perf["disk_bytes"]["per_case_cache_allocated_bytes"]["mean"]
    # Effective speedup factor conservative at 0.75 * max_workers due to I/O & network jitter.
    eff_par_2 = 1.5
    eff_par_4 = 3.0
    full_est = {
        "generated_at_utc": datetime.now(tz=UTC).isoformat(),
        "basis": "measured_pilot_fresh_cases",
        "pilot_sample_size": len(timings_fresh["total_case_ms"]),
        "target_eligible_cases": total_eligible_full,
        "caveat": (
            "Extrapolated from 99 full-stack application pilot cases (100% unique repos). "
            "In the full 17,124 corpus (~4,724 unique repos), repo fetch & index reuse across "
            "multiple tasks per repo will reduce wall time and raw checkout disk if cached, "
            "while large monorepos may raise tail p95 latency and RAM."
        ),
        "estimated_wall_hours": {
            "serial_mean_based": round((total_eligible_full * mean_case_s) / 3600.0, 2),
            "serial_p50_based": round((total_eligible_full * p50_case_s) / 3600.0, 2),
            "bounded_2_workers_eff_1_5x": round(
                (total_eligible_full * mean_case_s) / (3600.0 * eff_par_2), 2
            ),
            "bounded_4_workers_eff_3_0x": round(
                (total_eligible_full * mean_case_s) / (3600.0 * eff_par_4), 2
            ),
        },
        "estimated_storage_gb": {
            "serialized_graphs_only": round((total_eligible_full * mean_art_b) / (1024**3), 2),
            "if_ephemeral_repos_and_caches_deleted_after_each_repo_peak": round(
                ((total_eligible_full * mean_art_b) + (4 * (mean_repo_b + mean_cache_b)))
                / (1024**3),
                2,
            ),
            "if_all_17124_checkouts_and_caches_kept": round(
                (total_eligible_full * (mean_art_b + mean_repo_b + mean_cache_b)) / (1024**3), 2
            ),
            "free_disk_available_gb": round(shutil.disk_usage(work_root).free / (1024**3), 2),
        },
        "per_case_basis": {
            "mean_total_case_s": round(mean_case_s, 3),
            "p50_total_case_s": round(p50_case_s, 3),
            "mean_serialized_bytes": round(mean_art_b, 1),
            "mean_repo_bytes": round(mean_repo_b, 1),
            "mean_cache_allocated_bytes": round(mean_cache_b, 1),
        },
    }
    (reports_dir / "full_generation_estimate.json").write_text(
        json.dumps(full_est, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return {"metrics": pilot_metrics, "performance": pilot_perf, "estimate": full_est}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run checkpointed Phase 3B Step 3 pilot.")
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    parser.add_argument("--eligibility-dir", type=Path, default=DEFAULT_ELIGIBILITY_DIR)
    parser.add_argument("--work-root", type=Path, default=DEFAULT_WORK_ROOT)
    parser.add_argument("--reports-dir", type=Path, default=DEFAULT_REPORTS_DIR)
    parser.add_argument("--max-workers", type=int, default=1)
    parser.add_argument("--deadline-ms", type=float, default=10000.0)
    parser.add_argument("--instance-ids", nargs="*", help="Optional subset of pilot instance IDs.")
    parser.add_argument("--checkpoint", type=Path, default=Path("data/phase03/pilot_ckpt.jsonl"))
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--summarize-only", action="store_true")
    args = parser.parse_args()

    elig_path = args.eligibility_dir / "eligible_cases.jsonl"
    pilot_elig = [
        json.loads(line)
        for line in elig_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    pilot_elig = [r for r in pilot_elig if r["in_pilot_100"]]
    elig_by_id = {str(r["instance_id"]): r for r in pilot_elig}

    if args.instance_ids:
        target_ids = list(args.instance_ids)
        for tid in target_ids:
            if tid not in elig_by_id:
                raise ValueError(f"Requested ID not in eligible pilot_100: {tid}")
    else:
        target_ids = sorted(elig_by_id.keys())

    # Load existing checkpoint records.
    ckpt_records: dict[str, dict[str, Any]] = {}
    if args.checkpoint.is_file() and not args.force:
        for line in args.checkpoint.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                ckpt_records[str(rec["instance_id"])] = rec

    rows_by_id = load_case_rows_batch(
        args.dataset_dir, set(target_ids), splits=("train", "validation")
    )

    t_wall = time.perf_counter()
    peak_sys_ram = _read_system_ram()["used_bytes"]
    peak_disk = _dir_size_bytes(args.work_root)

    if not args.summarize_only:
        pending_ids = [
            tid
            for tid in target_ids
            if args.force
            or tid not in ckpt_records
            or ckpt_records[tid].get("status") != "ok"
            or not (args.work_root / "graphs" / tid / "metadata.json").is_file()
        ]
        print(
            f"pilot_eligible={len(pilot_elig)} target={len(target_ids)} "
            f"already_ok={len(target_ids) - len(pending_ids)} pending={len(pending_ids)} "
            f"max_workers={args.max_workers}",
            flush=True,
        )

        lock = threading.Lock()
        args.checkpoint.parent.mkdir(parents=True, exist_ok=True)

        def _record_result(res: dict[str, Any]) -> None:
            nonlocal peak_sys_ram, peak_disk
            with lock:
                ckpt_records[res["instance_id"]] = res
                with args.checkpoint.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(res, sort_keys=True) + "\n")
                peak_sys_ram = max(peak_sys_ram, _read_system_ram()["used_bytes"])
                idx_s = (
                    res["meta"]["index_stats"]["indexed_files"]
                    if res["status"] == "ok"
                    else -1
                )
                print(
                    f"[{len(ckpt_records)}/{len(target_ids)}] {res['instance_id']} "
                    f"status={res['status']} files={idx_s} "
                    f"ms={res['worker_elapsed_ms']}",
                    flush=True,
                )

        if pending_ids:
            payloads = [
                {
                    "instance_id": tid,
                    "dataset_dir": str(args.dataset_dir),
                    "eligibility_dir": str(args.eligibility_dir),
                    "work_root": str(args.work_root),
                    "deadline_ms": args.deadline_ms,
                    "force": args.force,
                    "row": rows_by_id[tid],
                    "elig": elig_by_id[tid],
                }
                for tid in pending_ids
            ]

            if args.max_workers <= 1:
                for p in payloads:
                    free_b = shutil.disk_usage(args.work_root).free
                    avail_ram = _read_system_ram()["avail_bytes"]
                    if free_b < MIN_FREE_DISK_BYTES:
                        raise RuntimeError(f"Low disk space floor hit: {free_b} B")
                    if avail_ram < MIN_AVAIL_RAM_BYTES:
                        raise RuntimeError(f"Low available RAM floor hit: {avail_ram} B")
                    _record_result(_worker_task(p))
            else:
                with concurrent.futures.ProcessPoolExecutor(
                    max_workers=args.max_workers
                ) as pool:
                    in_flight: set[concurrent.futures.Future[dict[str, Any]]] = set()
                    queue = list(payloads)
                    while queue or in_flight:
                        while queue and len(in_flight) < args.max_workers:
                            free_b = shutil.disk_usage(args.work_root).free
                            avail_ram = _read_system_ram()["avail_bytes"]
                            if free_b < MIN_FREE_DISK_BYTES:
                                raise RuntimeError(f"Low disk space floor hit: {free_b} B")
                            if avail_ram < MIN_AVAIL_RAM_BYTES:
                                raise RuntimeError(f"Low available RAM floor hit: {avail_ram} B")
                            in_flight.add(pool.submit(_worker_task, queue.pop(0)))
                        done, in_flight = concurrent.futures.wait(
                            in_flight, return_when=concurrent.futures.FIRST_COMPLETED
                        )
                        for fut in done:
                            _record_result(fut.result())

    peak_disk = max(peak_disk, _dir_size_bytes(args.work_root))
    wall_elapsed_s = time.perf_counter() - t_wall
    selected_results = [ckpt_records[tid] for tid in target_ids if tid in ckpt_records]
    if not args.instance_ids:
        summary = _build_reports(
            results=selected_results,
            pilot_elig=pilot_elig,
            work_root=args.work_root,
            reports_dir=args.reports_dir,
            wall_elapsed_s=wall_elapsed_s,
            peak_sys_ram_bytes=peak_sys_ram,
            peak_disk_bytes=peak_disk,
            max_workers=args.max_workers,
        )
        print(
            json.dumps(
                {
                    "counts": summary["metrics"]["counts"],
                    "overall": summary["metrics"]["overall_all_eligible_denom"],
                    "wall_elapsed_s": summary["performance"]["total_wall_elapsed_s"],
                    "peak_disk_gb": round(
                        summary["performance"]["disk_bytes"]["peak_work_root_bytes"] / (1024**3),
                        3,
                    ),
                },
                indent=2,
            )
        )
    else:
        print(
            json.dumps(
                {
                    "smoke_count": len(selected_results),
                    "ok": sum(1 for r in selected_results if r["status"] == "ok"),
                    "failed": sum(1 for r in selected_results if r["status"] != "ok"),
                    "wall_elapsed_s": round(wall_elapsed_s, 3),
                    "peak_sys_ram_mb": round(peak_sys_ram / 1e6, 1),
                    "peak_disk_mb": round(peak_disk / 1e6, 1),
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
