"""Ranking metrics, baseline reproduction, slice evaluation, and cluster bootstrap CIs."""

from __future__ import annotations

import math
import random
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np

# Deterministic checkpoint selection order: primary nDCG@10, then MRR, Hit@1, lower val loss.
SELECTION_PRIMARY_METRIC = "ndcg@10"


def ndcg_at_k_from_ranks(gold_ranks: Sequence[int | None], gold_count: int, k: int = 10) -> float:
    """Compute binary nDCG@K matching Phase 2/3C definitions exactly."""
    if gold_count <= 0:
        return 0.0
    dcg = 0.0
    for r in gold_ranks:
        if r is not None and 1 <= r <= k:
            dcg += 1.0 / math.log2(r + 1.0)
    ideal_hits = min(gold_count, k)
    idcg = sum(1.0 / math.log2(i + 1.0) for i in range(1, ideal_hits + 1))
    return (dcg / idcg) if idcg > 0.0 else 0.0


def mrr_from_ranks(gold_ranks: Sequence[int | None]) -> float:
    """Compute reciprocal rank of the earliest hit (0.0 if no gold file ranked)."""
    best: int | None = None
    for r in gold_ranks:
        if r is not None and r >= 1 and (best is None or r < best):
            best = r
    return (1.0 / best) if best is not None else 0.0


def per_case_metrics_from_ranks(
    *,
    gold_ranks: Sequence[int | None],
    gold_count: int,
    in_pool_count: int,
    in_proj_count: int | None = None,
    top_k_coverage: int = 10,
) -> dict[str, float]:
    """Compute full per-case metric dictionary matching Phase 3C reporting conventions."""
    valid_ranks = [r for r in gold_ranks if r is not None and r >= 1]
    denom = max(1, gold_count)
    any_pool = 1.0 if in_pool_count > 0 else 0.0
    all_pool = 1.0 if (gold_count > 0 and in_pool_count >= gold_count) else 0.0
    in_top10 = sum(1 for r in valid_ranks if r <= top_k_coverage)
    out: dict[str, float] = {
        "gold_count": float(gold_count),
        "gold_in_pool": float(in_pool_count),
        "hit@1": 1.0 if any(r <= 1 for r in valid_ranks) else 0.0,
        "hit@3": 1.0 if any(r <= 3 for r in valid_ranks) else 0.0,
        "hit@5": 1.0 if any(r <= 5 for r in valid_ranks) else 0.0,
        "hit@10": 1.0 if any(r <= 10 for r in valid_ranks) else 0.0,
        "mrr": mrr_from_ranks(gold_ranks),
        "ndcg@5": ndcg_at_k_from_ranks(gold_ranks, gold_count, 5),
        "ndcg@10": ndcg_at_k_from_ranks(gold_ranks, gold_count, 10),
        "recall@5": (sum(1 for r in valid_ranks if r <= 5) / denom if gold_count > 0 else 0.0),
        "recall@10": (sum(1 for r in valid_ranks if r <= 10) / denom if gold_count > 0 else 0.0),
        "any_gold_recall": any_pool,
        "all_gold_recall": all_pool,
        "all_gold_top10_coverage": (1.0 if (gold_count > 0 and in_top10 >= gold_count) else 0.0),
        "first_gold_rank": float(min(valid_ranks)) if valid_ranks else 0.0,
    }
    if in_proj_count is not None:
        out["gold_in_proj"] = float(in_proj_count)
        out["proj_any_gold_recall"] = 1.0 if in_proj_count > 0 else 0.0
        out["proj_all_gold_recall"] = (
            1.0 if (gold_count > 0 and in_proj_count >= gold_count) else 0.0
        )
    return out


def ranks_from_scores(
    scores: np.ndarray,
    labels: np.ndarray,
    *,
    total_gold_count: int,
) -> tuple[list[int | None], int]:
    """Deterministically rank candidates by (-score, original_idx) and extract gold ranks."""
    if scores.ndim != 1 or labels.shape != scores.shape:
        raise ValueError("Expected matching 1D arrays for scores and labels")
    if scores.size == 0:
        return [None] * total_gold_count, 0
    if not np.all(np.isfinite(scores)):
        raise ValueError("Non-finite prediction scores encountered")
    # Deterministic stable tie-break by original candidate index (preserves C1 order on ties).
    order = np.argsort(-scores.astype(np.float64), kind="mergesort")
    pos_ranks: list[int | None] = []
    for rank_idx, cand_idx in enumerate(order.tolist(), start=1):
        if int(labels[cand_idx]) == 1:
            pos_ranks.append(rank_idx)
    in_pool = len(pos_ranks)
    gold_total = max(total_gold_count, in_pool)
    if len(pos_ranks) < gold_total:
        pos_ranks.extend([None] * (gold_total - len(pos_ranks)))
    return pos_ranks, in_pool


def aggregate_case_metrics(
    per_case_rows: Sequence[Mapping[str, float]],
    *,
    failed_count: int = 0,
) -> dict[str, Any]:
    """Aggregate per-case metrics, optionally including failed cases as zero-credit misses."""
    n_ok = len(per_case_rows)
    denom = n_ok + failed_count
    if denom == 0:
        return {"count_succeeded": 0, "count_failures_in_denom": 0, "denominator": 0}
    keys = (
        "hit@1",
        "hit@3",
        "hit@5",
        "hit@10",
        "mrr",
        "ndcg@5",
        "ndcg@10",
        "recall@5",
        "recall@10",
        "any_gold_recall",
        "all_gold_recall",
        "all_gold_top10_coverage",
    )
    out: dict[str, Any] = {
        "count_succeeded": n_ok,
        "count_failures_in_denom": failed_count,
        "denominator": denom,
    }
    for k in keys:
        out[k] = round(sum(float(r.get(k, 0.0)) for r in per_case_rows) / denom, 4)
    total_gold = sum(float(r.get("gold_count", 0.0)) for r in per_case_rows)
    total_in_pool = sum(float(r.get("gold_in_pool", 0.0)) for r in per_case_rows)
    out["gold_micro_recall"] = round((total_in_pool / total_gold) if total_gold > 0.0 else 0.0, 4)
    out["zero_positive_in_pool"] = sum(
        1 for r in per_case_rows if float(r.get("gold_in_pool", 0.0)) <= 0.0
    )
    if any("proj_any_gold_recall" in r for r in per_case_rows):
        out["proj_any_gold_recall"] = round(
            sum(float(r.get("proj_any_gold_recall", 0.0)) for r in per_case_rows) / denom, 4
        )
        out["proj_all_gold_recall"] = round(
            sum(float(r.get("proj_all_gold_recall", 0.0)) for r in per_case_rows) / denom, 4
        )
        total_proj = sum(float(r.get("gold_in_proj", 0.0)) for r in per_case_rows)
        out["proj_gold_micro_recall"] = round(
            (total_proj / total_gold) if total_gold > 0.0 else 0.0, 4
        )
        out["gold_files_lost_in_projection"] = int(round(total_in_pool - total_proj))
    first_hits = [
        float(r["first_gold_rank"]) for r in per_case_rows if r.get("first_gold_rank", 0) > 0
    ]
    out["mean_rank_first_gold_when_hit"] = (
        round(sum(first_hits) / len(first_hits), 2) if first_hits else 0.0
    )
    return out


def score_predictions_by_case(
    scores_by_case: Sequence[np.ndarray],
    labels_by_case: Sequence[np.ndarray],
    case_metas: Sequence[Mapping[str, Any]],
    *,
    failed_cases: Sequence[Mapping[str, Any]] = (),
    in_proj_counts: Sequence[int | None] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """Compute per-case rows plus both succeeded-only and end-to-end aggregates."""
    if not (len(scores_by_case) == len(labels_by_case) == len(case_metas)):
        raise ValueError("Mismatched lengths across scores, labels, and case metadata")
    per_case: list[dict[str, Any]] = []
    for i, (sc, lb, meta) in enumerate(
        zip(scores_by_case, labels_by_case, case_metas, strict=True)
    ):
        gcount = int(meta.get("gold_file_count", int(np.sum(lb))))
        ranks, in_pool = ranks_from_scores(sc, lb, total_gold_count=gcount)
        in_proj = in_proj_counts[i] if in_proj_counts is not None else meta.get("c1_in_proj")
        row = per_case_metrics_from_ranks(
            gold_ranks=ranks,
            gold_count=gcount,
            in_pool_count=in_pool,
            in_proj_count=int(in_proj) if in_proj is not None else None,
        )
        per_case.append({"instance_id": str(meta["instance_id"]), **row})
    succ_agg = aggregate_case_metrics(per_case, failed_count=0)
    # For end-to-end denominator, also add failed cases' gold_count when unavailable (0 proxy).
    e2e_agg = aggregate_case_metrics(per_case, failed_count=len(failed_cases))
    return per_case, succ_agg, e2e_agg


def reproduce_saved_baselines(
    case_metas: Sequence[Mapping[str, Any]],
    *,
    failed_count: int = 0,
) -> dict[str, dict[str, Any]]:
    """Reproduce exact Phase 3C Weighted BM25 and Graph-Assisted baselines from saved metadata."""
    bm25_rows: list[dict[str, float]] = []
    ga_rows: list[dict[str, float]] = []
    for meta in case_metas:
        gcount = int(meta.get("gold_file_count", 0))
        bm_ranks = list(meta.get("bm25_gold_ranks", ()))
        bm_in_pool = sum(1 for r in bm_ranks if r is not None)
        bm25_rows.append(
            per_case_metrics_from_ranks(
                gold_ranks=bm_ranks, gold_count=gcount, in_pool_count=bm_in_pool
            )
        )
        ga_ranks = list(meta.get("c1_gold_ranks", ()))
        ga_in_pool = int(meta.get("c1_in_pool", sum(1 for r in ga_ranks if r is not None)))
        ga_in_proj = int(meta.get("c1_in_proj", ga_in_pool))
        ga_rows.append(
            per_case_metrics_from_ranks(
                gold_ranks=ga_ranks,
                gold_count=gcount,
                in_pool_count=ga_in_pool,
                in_proj_count=ga_in_proj,
            )
        )
    return {
        "weighted_bm25_succeeded": aggregate_case_metrics(bm25_rows, failed_count=0),
        "weighted_bm25_end_to_end": aggregate_case_metrics(bm25_rows, failed_count=failed_count),
        "graph_assisted_succeeded": aggregate_case_metrics(ga_rows, failed_count=0),
        "graph_assisted_end_to_end": aggregate_case_metrics(ga_rows, failed_count=failed_count),
    }


def paired_cluster_bootstrap_ci(
    rows_a: Sequence[Mapping[str, Any]],
    rows_b: Sequence[Mapping[str, Any]],
    cluster_by_id: Mapping[str, str],
    metric: str,
    *,
    n_resamples: int = 2000,
    seed: int = 42,
) -> dict[str, Any]:
    """Paired repository-family-clustered bootstrap 95% CI for `mean(A - B)`."""
    map_a = {str(r["instance_id"]): float(r[metric]) for r in rows_a}
    map_b = {str(r["instance_id"]): float(r[metric]) for r in rows_b}
    shared_ids = sorted(set(map_a) & set(map_b))
    if not shared_ids:
        return {"mean_diff": 0.0, "ci_low": 0.0, "ci_high": 0.0, "clusters": 0, "status": "EMPTY"}

    clusters: dict[str, list[float]] = defaultdict(list)
    for iid in shared_ids:
        fam = cluster_by_id.get(iid, "unknown")
        clusters[fam].append(map_a[iid] - map_b[iid])

    fam_keys = sorted(clusters)
    k_n = len(fam_keys)
    all_diffs = [d for k in fam_keys for d in clusters[k]]
    obs = sum(all_diffs) / len(all_diffs)

    rng = random.Random(seed)
    # Precompute cluster sums and counts for fast vectorized resampling.
    c_sums = np.array([sum(clusters[k]) for k in fam_keys], dtype=np.float64)
    c_cnts = np.array([len(clusters[k]) for k in fam_keys], dtype=np.float64)
    boot = np.empty(n_resamples, dtype=np.float64)
    for b in range(n_resamples):
        idx = [rng.randrange(k_n) for _ in range(k_n)]
        boot[b] = c_sums[idx].sum() / c_cnts[idx].sum()
    boot.sort()
    lo = float(boot[int(0.025 * (n_resamples - 1))])
    hi = float(boot[int(0.975 * (n_resamples - 1))])
    p_gt = float(np.mean(boot > 0.0))
    return {
        "metric": metric,
        "num_cases": len(shared_ids),
        "clusters": k_n,
        "mean_diff": round(obs, 5),
        "ci_low": round(lo, 5),
        "ci_high": round(hi, 5),
        "frac_resamples_gt_zero": round(p_gt, 4),
        "statistically_positive_95": bool(lo > 0.0),
        "statistically_negative_95": bool(hi < 0.0),
        "resamples": n_resamples,
        "seed": seed,
        "status": "CONSOLIDATED" if k_n >= 5 else "INCONCLUSIVE_FEW_CLUSTERS",
    }


def compute_selection_key(metrics: Mapping[str, Any], val_loss: float = 0.0) -> tuple[float, ...]:
    """Deterministic checkpoint selection key: (nDCG@10, MRR, Hit@1, -val_loss)."""
    return (
        float(metrics.get("ndcg@10", 0.0)),
        float(metrics.get("mrr", 0.0)),
        float(metrics.get("hit@1", 0.0)),
        -float(val_loss),
    )


def _bucket_size(val: int, lo: int, hi: int, labels: tuple[str, str, str]) -> str:
    if val <= lo:
        return labels[0]
    if val <= hi:
        return labels[1]
    return labels[2]


def compute_slice_metrics(
    per_case_rows: Sequence[Mapping[str, Any]],
    case_metas: Sequence[Mapping[str, Any]],
    *,
    min_reliable_n: int = 20,
) -> dict[str, dict[str, Any]]:
    """Evaluate trustworthy generalization slices without fabricating framework metadata."""
    by_id = {str(r["instance_id"]): r for r in per_case_rows}
    groups: dict[str, dict[str, list[Mapping[str, Any]]]] = {
        "language": defaultdict(list),
        "framework": defaultdict(list),
        "issue_structure": defaultdict(list),
        "query_regime": defaultdict(list),
        "anchor_presence": defaultdict(list),
        "repo_role": defaultdict(list),
        "verification_tier": defaultdict(list),
        "statement_origin": defaultdict(list),
        "graph_density": defaultdict(list),
        "candidate_pool_size": defaultdict(list),
    }
    for meta in case_metas:
        iid = str(meta["instance_id"])
        row = by_id.get(iid)
        if row is None:
            continue
        groups["language"][str(meta.get("primary_language_bucket") or "Other")].append(row)
        fws: set[str] = set()
        for fkey in ("frontend_frameworks", "backend_frameworks", "databases_and_orms"):
            for fw in meta.get(fkey) or ():
                if fw:
                    fws.add(str(fw))
        for fw in sorted(fws):
            groups["framework"][fw].append(row)

        if meta.get("gt_is_cross_stack"):
            groups["issue_structure"]["cross_stack"].append(row)
        else:
            groups["issue_structure"]["single_stack"].append(row)
        if meta.get("gt_is_multi_file"):
            groups["issue_structure"]["multi_file"].append(row)
        else:
            groups["issue_structure"]["single_file"].append(row)

        groups["query_regime"][str(meta.get("regime") or "unknown")].append(row)
        has_anchor = int(meta.get("protected_direct_count", 0)) > 0
        groups["anchor_presence"]["has_direct_anchor" if has_anchor else "no_direct_anchor"].append(
            row
        )
        groups["repo_role"][str(meta.get("repo_role") or "unknown")].append(row)
        groups["verification_tier"][str(meta.get("verification_tier") or "unknown")].append(row)
        groups["statement_origin"][str(meta.get("statement_origin") or "unknown")].append(row)

        nedges = int(meta.get("num_edges", 0))
        groups["graph_density"][
            _bucket_size(nedges, 300, 1000, ("sparse_<=300", "medium_301_1000", "dense_>1000"))
        ].append(row)
        ncands = int(meta.get("num_cands", 0))
        groups["candidate_pool_size"][
            _bucket_size(ncands, 60, 140, ("small_<=60", "medium_61_140", "large_>140"))
        ].append(row)

    out: dict[str, dict[str, Any]] = {}
    for gname, gdict in groups.items():
        out[gname] = {}
        for sname in sorted(gdict):
            rows = gdict[sname]
            agg = aggregate_case_metrics(rows, failed_count=0)
            agg["low_sample_warning"] = len(rows) < min_reliable_n
            out[gname][sname] = agg
    return out


def summarize_iterable(values: Iterable[float]) -> dict[str, float]:
    """Return compact percentile summary (count, mean, p50, p95, max)."""
    arr = np.asarray(list(values), dtype=np.float64)
    if arr.size == 0:
        return {"count": 0.0, "mean": 0.0, "p50": 0.0, "p95": 0.0, "max": 0.0}
    return {
        "count": float(arr.size),
        "mean": round(float(np.mean(arr)), 4),
        "p50": round(float(np.percentile(arr, 50)), 4),
        "p95": round(float(np.percentile(arr, 95)), 4),
        "max": round(float(np.max(arr)), 4),
    }
