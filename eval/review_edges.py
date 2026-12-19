"""Stratified edge sampling and independent adjudication scoring (Wilson 95% CIs)."""

from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

from ontograph.api import pin_snapshot, sample_edges_for_review


def wilson_ci(
    successes: int, total: int, z: float = 1.959963984540054
) -> tuple[float, float] | None:
    """Return 95% Wilson score confidence interval (lower, upper) for a binomial proportion."""
    if total <= 0:
        return None
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def score_review_queue(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Score an independent review queue without ever treating pending/uncertain as correct."""
    sampled = len(items)
    counts = {"CORRECT": 0, "INCORRECT": 0, "UNCERTAIN": 0, "SKIPPED": 0, "PENDING": 0}
    def _empty_bucket() -> dict[str, int]:
        return {"correct": 0, "incorrect": 0, "other": 0}

    by_lang: dict[str, dict[str, int]] = defaultdict(_empty_bucket)
    by_rel: dict[str, dict[str, int]] = defaultdict(_empty_bucket)
    by_tier: dict[str, dict[str, int]] = defaultdict(_empty_bucket)

    for item in items:
        verdict = item.get("verdict")
        v = str(verdict).upper() if verdict else "PENDING"
        if v not in counts:
            v = "UNCERTAIN"
        counts[v] += 1

        lang = str(item.get("language", "unknown"))
        rel = str(item.get("relation_family", "unknown"))
        tier = str(item.get("resolver_tier", "unknown"))
        for bucket in (by_lang[lang], by_rel[rel], by_tier[tier]):
            if v == "CORRECT":
                bucket["correct"] += 1
            elif v == "INCORRECT":
                bucket["incorrect"] += 1
            else:
                bucket["other"] += 1

    adjudicated = counts["CORRECT"] + counts["INCORRECT"]
    precision = round(counts["CORRECT"] / adjudicated, 4) if adjudicated > 0 else None
    ci = wilson_ci(counts["CORRECT"], adjudicated)
    coverage = round(adjudicated / sampled, 4) if sampled > 0 else 0.0

    def _summarize_group(group: dict[str, dict[str, int]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, b in sorted(group.items()):
            tot = b["correct"] + b["incorrect"]
            out[k] = {
                "correct": b["correct"],
                "incorrect": b["incorrect"],
                "other": b["other"],
                "precision": round(b["correct"] / tot, 4) if tot > 0 else None,
                "ci_95": wilson_ci(b["correct"], tot),
            }
        return out

    if adjudicated == 0 or adjudicated < 100:
        gate = "PENDING_INDEPENDENT_REVIEW"
    elif precision is None or precision < 0.95:
        gate = "FAIL"
    else:
        gate = "PASS"

    return {
        "gate_status": gate,
        "sampled": sampled,
        "reviewed": adjudicated,
        "correct": counts["CORRECT"],
        "incorrect": counts["INCORRECT"],
        "uncertain": counts["UNCERTAIN"],
        "skipped": counts["SKIPPED"],
        "pending": counts["PENDING"],
        "adjudication_coverage": coverage,
        "precision": precision,
        "ci_95": ci,
        "by_language": _summarize_group(by_lang),
        "by_relation": _summarize_group(by_rel),
        "by_tier": _summarize_group(by_tier),
    }


def write_review_queue(
    repo_caches: list[tuple[Path, Path | None]],
    out_jsonl: Path,
    *,
    per_repo_n: int = 40,
    seed: int = 42,
) -> dict[str, Any]:
    """Generate a combined stratified independent review queue with blank verdicts."""
    all_items: list[dict[str, Any]] = []
    for idx, (repo, cdir) in enumerate(repo_caches):
        with pin_snapshot(repo, cache_dir=cdir) as snap:
            items = sample_edges_for_review(snap, n=per_repo_n, seed=seed + idx)
            all_items.extend(items)
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    out_jsonl.write_text(
        "\n".join(json.dumps(it) for it in all_items) + ("\n" if all_items else ""),
        encoding="utf-8",
    )
    return score_review_queue(all_items)
