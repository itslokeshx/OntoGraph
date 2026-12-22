"""Unified evaluation harness comparing Arms A-H, exact baseline reproduction, and CIs."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ontograph.training.dataset import PackedGraphDataset
from ontograph.training.metrics import (
    compute_slice_metrics,
    paired_cluster_bootstrap_ci,
    reproduce_saved_baselines,
)


def evaluate_saved_baselines_for_dataset(dataset: PackedGraphDataset) -> dict[str, Any]:
    """Reproduce exact Phase 3C Weighted BM25 and Graph-Assisted metrics on validation."""
    val_idx = dataset.split_indices("validation")
    val_metas = [dataset.case_metas[i] for i in val_idx]
    failed_val = dataset.failed_by_split.get("validation", [])
    return {
        "validation": reproduce_saved_baselines(val_metas, failed_count=len(failed_val)),
        "note": (
            "Exact reproduction from metadata.json bm25_baseline.gold_ranks and "
            "ground_truth_post_hoc.gold_details; full non-gold BM25 raw ranks are not "
            "stored in release shards, so paired BM25 comparison uses saved gold ranks."
        ),
        "validation_succeeded_count": len(val_metas),
        "validation_failed_count": len(failed_val),
        "validation_end_to_end_denom": len(val_metas) + len(failed_val),
    }


def compare_arms(
    arm_results: Mapping[str, Mapping[str, Any]],
    *,
    reference_arm: str,
    case_metas: Sequence[Mapping[str, Any]],
    primary_metric: str = "ndcg@10",
    n_resamples: int = 2000,
    seed: int = 42,
) -> dict[str, Any]:
    """Compare experimental arms side-by-side with paired repo-family-clustered 95% CIs."""
    cluster_by_id = {
        str(m["instance_id"]): str(m.get("repo_family_id") or m.get("canonical_repo") or "unknown")
        for m in case_metas
    }
    ref = arm_results.get(reference_arm)
    summary: dict[str, Any] = {}
    for arm_name, res in arm_results.items():
        entry: dict[str, Any] = {
            "val_succeeded": dict(res.get("val_succeeded", {})),
            "val_end_to_end": dict(res.get("val_end_to_end", {})),
            "ms_per_case": res.get("ms_per_case"),
            "parameter_count": res.get("parameter_count"),
            "model_size_bytes": res.get("model_size_bytes"),
        }
        if (
            ref is not None
            and arm_name != reference_arm
            and "per_case" in res
            and "per_case" in ref
        ):
            entry[f"paired_vs_{reference_arm}"] = {
                m: paired_cluster_bootstrap_ci(
                    res["per_case"],
                    ref["per_case"],
                    cluster_by_id,
                    m,
                    n_resamples=n_resamples,
                    seed=seed,
                )
                for m in (primary_metric, "mrr", "hit@1", "hit@5", "hit@10")
            }
        if "per_case" in res:
            entry["slices"] = compute_slice_metrics(res["per_case"], case_metas)
        summary[arm_name] = entry
    return summary


def write_comparison_report(
    out_dir: Path,
    comparison: Mapping[str, Any],
    *,
    stem: str = "arm_comparison",
) -> tuple[Path, Path]:
    """Write machine-readable JSON and concise Markdown summary table."""
    out_dir.mkdir(parents=True, exist_ok=True)
    jpath = out_dir / f"{stem}.json"
    mpath = out_dir / f"{stem}.md"
    jpath.write_text(json.dumps(comparison, indent=2, sort_keys=True), encoding="utf-8")

    lines = [
        "# OntoGraph Phase 3 Model Comparison (Validation)",
        "",
        (
            "| Arm | E2E nDCG@10 | E2E MRR | E2E Hit@1 | E2E Hit@5 | E2E Hit@10 "
            "| Succeeded nDCG@10 | Params | ms/case |"
        ),
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm_name, entry in comparison.items():
        e2e = entry.get("val_end_to_end", {})
        suc = entry.get("val_succeeded", {})
        lines.append(
            f"| `{arm_name}` | `{e2e.get('ndcg@10', 0.0):.4f}` | `{e2e.get('mrr', 0.0):.4f}` | "
            f"`{e2e.get('hit@1', 0.0):.4f}` | `{e2e.get('hit@5', 0.0):.4f}` | "
            f"`{e2e.get('hit@10', 0.0):.4f}` | `{suc.get('ndcg@10', 0.0):.4f}` | "
            f"{entry.get('parameter_count', '-')} | {entry.get('ms_per_case', '-')} |"
        )
    mpath.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return jpath, mpath
