"""Blinded Phase 2 evaluation arms (A..H), metrics, cluster bootstrap, and bundle validator."""

from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ontograph.retrieval.contracts import RetrievalProfile, RetrievalRequest
from ontograph.retrieval.service import RetrievalService

# Evaluation arms per OntoGraph v1.1 Phase 2 specification:
# A=plain_bm25, B=weighted_bm25, C=exact+weighted, D=lexical_recovery,
# E=default_c1 (with graph), F/G=optional T1/T2 (NOT_RUN if no local weights),
# H=equal-budget lexical matching E's unique pool size.
DEFAULT_ARMS: tuple[str, ...] = ("A", "B", "C", "D", "E", "H")


@dataclass(frozen=True)
class EvalIssue:
    """Blinded predictor input separated cleanly from gold labels."""

    issue_id: str
    repo_family: str
    workspace_root: str
    cache_dir: str | None
    query_text: str
    explicit_paths: tuple[str, ...] = ()
    explicit_symbols: tuple[str, ...] = ()
    explicit_routes: tuple[str, ...] = ()
    stack_text: str = ""
    log_path: str | None = None
    authorized_log_roots: tuple[str, ...] = ()
    cohort: str = "synthetic"  # "synthetic" | "real_pilot" | "no_answer"


@dataclass(frozen=True)
class EvalGold:
    """Separate evaluation-only gold proxy labels (never passed into RetrievalRequest)."""

    issue_id: str
    gold_paths: tuple[str, ...]  # pre-fix paths (renames/deletes mapped to pre-fix)
    creation_only: bool = False
    no_answer: bool = False
    notes: str = ""


def _ndcg_at_k(ranked_paths: list[str], gold: set[str], k: int = 10) -> float:
    if not gold:
        return 0.0
    dcg = 0.0
    for idx, p in enumerate(ranked_paths[:k], start=1):
        if p in gold:
            dcg += 1.0 / math.log2(idx + 1.0)
    ideal_hits = min(len(gold), k)
    idcg = sum(1.0 / math.log2(idx + 1.0) for idx in range(1, ideal_hits + 1))
    return (dcg / idcg) if idcg > 0 else 0.0


def _mrr(ranked_paths: list[str], gold: set[str]) -> float:
    for idx, p in enumerate(ranked_paths, start=1):
        if p in gold:
            return 1.0 / idx
    return 0.0


def _pool_recalls(paths: list[str], gold: set[str]) -> dict[str, float]:
    if not gold:
        return {"any_gold": 0.0, "all_gold": 0.0, "frac_gold": 0.0}
    hit_n = len(set(paths) & gold)
    return {
        "any_gold": 1.0 if hit_n > 0 else 0.0,
        "all_gold": 1.0 if hit_n == len(gold) else 0.0,
        "frac_gold": hit_n / len(gold),
    }


def score_single_prediction(pred: dict[str, Any], gold: EvalGold) -> dict[str, Any]:
    """Compute per-issue metrics separating ranked, visible, pool, and no-answer events."""
    gold_set = set(gold.gold_paths)
    ranked_paths: list[str] = list(pred["ranked_paths"])
    visible_paths: list[str] = list(pred["visible_paths"])
    pool_paths: list[str] = list(pred["pool_paths"])
    broad_paths: list[str] = list(pred.get("broadened_paths", pool_paths))

    if gold.no_answer:
        return {
            "issue_id": gold.issue_id,
            "no_answer": True,
            "false_confident": pred["status"] == "OK" and pred["evidence_strength"] == "strong",
            "status": pred["status"],
            "evidence_strength": pred["evidence_strength"],
            "response_bytes": pred["response_bytes"],
            "elapsed_ms": pred["elapsed_ms"],
        }

    p_rec = _pool_recalls(pool_paths, gold_set)
    b_rec = _pool_recalls(broad_paths, gold_set)
    v_rec = _pool_recalls(visible_paths, gold_set)
    return {
        "issue_id": gold.issue_id,
        "no_answer": False,
        "creation_only": gold.creation_only,
        "gold_count": len(gold_set),
        "pool_size": len(pool_paths),
        "visible_count": len(visible_paths),
        "ndcg@10": _ndcg_at_k(ranked_paths, gold_set, 10),
        "mrr": _mrr(ranked_paths, gold_set),
        "hit@1": 1.0 if any(p in gold_set for p in ranked_paths[:1]) else 0.0,
        "hit@3": 1.0 if any(p in gold_set for p in ranked_paths[:3]) else 0.0,
        "hit@5": 1.0 if any(p in gold_set for p in ranked_paths[:5]) else 0.0,
        "hit@10": 1.0 if any(p in gold_set for p in ranked_paths[:10]) else 0.0,
        "recall@5": len(set(ranked_paths[:5]) & gold_set) / len(gold_set) if gold_set else 0.0,
        "recall@10": len(set(ranked_paths[:10]) & gold_set) / len(gold_set) if gold_set else 0.0,
        "pool_any_gold": p_rec["any_gold"],
        "pool_all_gold": p_rec["all_gold"],
        "pool_frac_gold": p_rec["frac_gold"],
        "broadened_any_gold": b_rec["any_gold"],
        "broadened_frac_gold": b_rec["frac_gold"],
        "visible_any_gold": v_rec["any_gold"],
        "visible_frac_gold": v_rec["frac_gold"],
        "response_bytes": pred["response_bytes"],
        "elapsed_ms": pred["elapsed_ms"],
        "status": pred["status"],
        "evidence_strength": pred["evidence_strength"],
    }


def cluster_bootstrap_ci(
    rows: list[dict[str, Any]],
    metric: str,
    repo_family_by_issue: dict[str, str],
    *,
    n_resamples: int = 10_000,
    seed: int = 42,
) -> dict[str, Any]:
    """Seeded repository-family cluster bootstrap 95% CI (honestly marks <5 clusters)."""
    clusters: dict[str, list[float]] = {}
    for r in rows:
        if r.get("no_answer") or r.get("creation_only"):
            continue
        fam = repo_family_by_issue.get(str(r["issue_id"]), "unknown")
        clusters.setdefault(fam, []).append(float(r[metric]))
    fam_keys = sorted(clusters.keys())
    if not fam_keys:
        return {"mean": 0.0, "ci_low": 0.0, "ci_high": 0.0, "clusters": 0, "status": "EMPTY"}

    all_vals = [v for k in fam_keys for v in clusters[k]]
    obs_mean = sum(all_vals) / len(all_vals)
    rng = random.Random(seed)
    means: list[float] = []
    k_n = len(fam_keys)
    for _ in range(n_resamples):
        picked = [fam_keys[rng.randrange(k_n)] for _ in range(k_n)]
        vals = [v for pk in picked for v in clusters[pk]]
        means.append(sum(vals) / len(vals))
    means.sort()
    lo_idx = int(0.025 * (n_resamples - 1))
    hi_idx = int(0.975 * (n_resamples - 1))
    return {
        "mean": round(obs_mean, 4),
        "ci_low": round(means[lo_idx], 4),
        "ci_high": round(means[hi_idx], 4),
        "clusters": k_n,
        "resamples": n_resamples,
        "seed": seed,
        "status": "CONSOLIDATED" if k_n >= 5 else "INCONCLUSIVE_FEW_CLUSTERS",
    }


def predict_arm(
    service: RetrievalService,
    issue: EvalIssue,
    arm: str,
    *,
    equal_budget_k: int | None = None,
) -> dict[str, Any]:
    """Run blind pre-fix prediction using strictly runtime fields (zero gold/patch leakage)."""
    prof_map = {
        "A": RetrievalProfile.PLAIN_BM25,
        "B": RetrievalProfile.LEXICAL,
        "C": RetrievalProfile.LEXICAL,
        "D": RetrievalProfile.LEXICAL_RECOVERY,
        "E": RetrievalProfile.DEFAULT,
        "H": RetrievalProfile.LEXICAL,
    }
    if arm not in prof_map:
        raise ValueError(f"Unsupported evaluation arm: {arm}")
    profile = prof_map[arm]
    use_explicit = arm != "A" and arm != "B"
    req = RetrievalRequest(
        workspace_root=issue.workspace_root,
        cache_dir=issue.cache_dir,
        query_text=issue.query_text,
        explicit_paths=issue.explicit_paths if use_explicit else (),
        explicit_symbols=issue.explicit_symbols if use_explicit else (),
        explicit_routes=issue.explicit_routes if use_explicit else (),
        stack_text=issue.stack_text if use_explicit else "",
        log_path=issue.log_path if use_explicit else None,
        authorized_log_roots=issue.authorized_log_roots if use_explicit else (),
        profile=profile,
        limit=5,
        emit_receipt=True,
    )
    if arm == "H" and equal_budget_k is not None:
        resp, _packed, _ = service.retrieve(
            req, explicit_broaden=False, broaden_cap=max(1, equal_budget_k)
        )
        # Re-run direct FTS limit match to guarantee exact equal-budget lexical control
        pool_paths = [c.path for c in resp.full_pool[:equal_budget_k]]
        ranked_paths = pool_paths
    else:
        resp, _packed, _ = service.retrieve(req)
        pool_paths = [c.path for c in resp.full_pool]
        ranked_paths = [c.path for c in resp.full_pool]

    broadened_paths = list(pool_paths)
    if arm == "E" and resp.pagination.broaden_token:
        bresp, _bp = service.broaden(resp.pagination.broaden_token)
        broadened_paths = list(dict.fromkeys([*pool_paths, *(c.path for c in bresp.full_pool)]))

    return {
        "issue_id": issue.issue_id,
        "arm": arm,
        "workspace_id": resp.workspace_id,
        "generation": resp.generation,
        "snapshot_id": resp.snapshot_id,
        "status": resp.status.value,
        "evidence_strength": resp.evidence_strength.value,
        "ranked_paths": ranked_paths,
        "visible_paths": [c.path for c in resp.results],
        "pool_paths": pool_paths,
        "broadened_paths": broadened_paths,
        "response_bytes": resp.serialized_bytes,
        "elapsed_ms": resp.receipt.total_elapsed_ms if resp.receipt else 0.0,
        "graph_added": resp.counts.graph_added,
        "pool_size": len(pool_paths),
    }


def _canonical_predictions_for_seal(
    sealed_preds: dict[str, list[dict[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    """Strip volatile runtime timings so sealed prediction SHA-256 is deterministic."""
    out: dict[str, list[dict[str, Any]]] = {}
    for arm, items in sealed_preds.items():
        out[arm] = [
            {k: v for k, v in p.items() if k != "elapsed_ms"}
            for p in items
        ]
    return out


def run_blinded_evaluation(
    issues: list[EvalIssue],
    golds: list[EvalGold],
    *,
    arms: tuple[str, ...] = DEFAULT_ARMS,
    n_resamples: int = 10_000,
    seed: int = 42,
    service: RetrievalService | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run blinded predictor -> seal predictions SHA-256 -> score against separate gold."""
    svc = service or RetrievalService()
    gold_by_id = {g.issue_id: g for g in golds}
    fam_by_id = {i.issue_id: i.repo_family for i in issues}

    # Phase 1: strictly blind predictions (no gold access in this loop)
    sealed_preds: dict[str, list[dict[str, Any]]] = {a: [] for a in arms}
    e_pool_sizes: dict[str, int] = {}
    for issue in issues:
        for arm in arms:
            if arm == "H":
                continue
            pred = predict_arm(svc, issue, arm)
            sealed_preds[arm].append(pred)
            if arm == "E":
                e_pool_sizes[issue.issue_id] = pred["pool_size"]
        if "H" in arms:
            sealed_preds["H"].append(
                predict_arm(svc, issue, "H", equal_budget_k=e_pool_sizes.get(issue.issue_id, 48))
            )

    sealed_bytes = json.dumps(
        _canonical_predictions_for_seal(sealed_preds),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    sealed_sha = hashlib.sha256(sealed_bytes).hexdigest()
    sealed_bundle = {
        "sealed_sha256": sealed_sha,
        "arms": list(arms),
        "issue_count": len(issues),
        "predictions": sealed_preds,
    }

    # Phase 2: score sealed predictions against separate gold map
    arm_summaries: dict[str, Any] = {}
    per_issue: dict[str, list[dict[str, Any]]] = {}
    for arm in arms:
        scored_rows = [
            score_single_prediction(p, gold_by_id[p["issue_id"]])
            for p in sealed_preds[arm]
            if p["issue_id"] in gold_by_id
        ]
        per_issue[arm] = scored_rows
        pos_rows = [r for r in scored_rows if not r.get("no_answer") and not r.get("creation_only")]
        na_rows = [r for r in scored_rows if r.get("no_answer")]
        arm_summaries[arm] = {
            "count_total": len(scored_rows),
            "count_scored": len(pos_rows),
            "count_no_answer": len(na_rows),
            "no_answer_false_confident": sum(1 for r in na_rows if r.get("false_confident")),
            "ndcg@10": cluster_bootstrap_ci(
                pos_rows, "ndcg@10", fam_by_id, n_resamples=n_resamples, seed=seed
            ),
            "mrr": cluster_bootstrap_ci(
                pos_rows, "mrr", fam_by_id, n_resamples=n_resamples, seed=seed
            ),
            "hit@1": round(sum(r["hit@1"] for r in pos_rows) / len(pos_rows), 4)
            if pos_rows
            else 0.0,
            "hit@3": round(sum(r["hit@3"] for r in pos_rows) / len(pos_rows), 4)
            if pos_rows
            else 0.0,
            "hit@5": round(sum(r["hit@5"] for r in pos_rows) / len(pos_rows), 4)
            if pos_rows
            else 0.0,
            "hit@10": round(sum(r["hit@10"] for r in pos_rows) / len(pos_rows), 4)
            if pos_rows
            else 0.0,
            "pool_any_gold": round(sum(r["pool_any_gold"] for r in pos_rows) / len(pos_rows), 4)
            if pos_rows
            else 0.0,
            "pool_all_gold": round(sum(r["pool_all_gold"] for r in pos_rows) / len(pos_rows), 4)
            if pos_rows
            else 0.0,
            "pool_frac_gold": round(sum(r["pool_frac_gold"] for r in pos_rows) / len(pos_rows), 4)
            if pos_rows
            else 0.0,
            "broadened_any_gold": round(
                sum(r["broadened_any_gold"] for r in pos_rows) / len(pos_rows), 4
            )
            if pos_rows
            else 0.0,
            "visible_any_gold": round(
                sum(r["visible_any_gold"] for r in pos_rows) / len(pos_rows), 4
            )
            if pos_rows
            else 0.0,
            "mean_response_bytes": round(
                sum(r["response_bytes"] for r in scored_rows) / len(scored_rows), 1
            )
            if scored_rows
            else 0.0,
            "max_response_bytes": max((r["response_bytes"] for r in scored_rows), default=0),
            "mean_elapsed_ms": round(
                sum(r["elapsed_ms"] for r in scored_rows) / len(scored_rows), 3
            )
            if scored_rows
            else 0.0,
        }

    # Include honest NOT_RUN entries for optional pretrained model arms F/G
    arm_summaries["F"] = {
        "status": "NOT_RUN",
        "reason": "No local blink-code-16M-int8 weights installed.",
    }
    arm_summaries["G"] = {
        "status": "NOT_RUN",
        "reason": "No local bge-small-en-v1.5 weights installed.",
    }

    eval_results = {
        "sealed_predictions_sha256": sealed_sha,
        "arms": arm_summaries,
        "per_issue": per_issue,
    }
    return sealed_bundle, eval_results


def validate_phase02_bundle(report_dir: Path) -> dict[str, Any]:
    """Read-only validator checking Phase 2 v1.1 deliverable integrity & anti-leakage."""
    required = [
        "baseline_preflight.json",
        "baseline_probe.json",
        "integration_map.md",
        "protocol.md",
        "ledger.json",
        "feature_schema_v1.json",
        "eval_manifest.json",
        "predictions_sealed.json",
        "eval_results.json",
        "benchmarks.json",
        "log_benchmark.json",
        "g2_gate_table.json",
        "decision_report.md",
        "reproduce.md",
        "phase03_handoff.md",
        "cli_demo.md",
    ]
    errors: list[str] = []
    missing = [f for f in required if not (report_dir / f).is_file()]
    if missing:
        errors.append(f"missing_files:{missing}")

    # Verify sealed prediction hash matches eval_results.json
    sealed_path = report_dir / "predictions_sealed.json"
    eval_path = report_dir / "eval_results.json"
    if sealed_path.is_file() and eval_path.is_file():
        sb = json.loads(sealed_path.read_text(encoding="utf-8"))
        er = json.loads(eval_path.read_text(encoding="utf-8"))
        recomp = hashlib.sha256(
            json.dumps(
                _canonical_predictions_for_seal(sb["predictions"]),
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        if recomp != sb.get("sealed_sha256"):
            errors.append("sealed_predictions_sha256_mismatch")
        if sb.get("sealed_sha256") != er.get("sealed_predictions_sha256"):
            errors.append("eval_results_sealed_sha256_mismatch")

    # Verify G1-G remains preserved as PENDING_INDEPENDENT_REVIEW in gate table
    gate_path = report_dir / "g2_gate_table.json"
    if gate_path.is_file():
        gt = json.loads(gate_path.read_text(encoding="utf-8"))
        if gt.get("g1_g_status") != "PENDING_INDEPENDENT_REVIEW":
            errors.append("g1_g_status_mutated")
        for forbidden in ("gold_paths", "patch_hash", "solution_text"):
            if forbidden in json.dumps(gt.get("runtime_request_fields", [])):
                errors.append(f"forbidden_runtime_field:{forbidden}")

    # Verify eval manifest strictly forbids gold fields in runtime issue entries
    man_path = report_dir / "eval_manifest.json"
    if man_path.is_file():
        man = json.loads(man_path.read_text(encoding="utf-8"))
        for entry in man.get("issues", []):
            for bad in ("gold_paths", "patch_hash", "solution_text", "commit_diff"):
                if bad in entry:
                    errors.append(f"label_leak_in_manifest_issue:{bad}")
                    break

    return {"valid": not errors, "errors": errors, "missing": missing}
