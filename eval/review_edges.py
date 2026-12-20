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


VALID_VERDICTS: frozenset[str] = frozenset({"CORRECT", "INCORRECT", "UNCERTAIN", "SKIPPED"})
TRUSTED_SITE_TIERS: frozenset[str] = frozenset(
    {
        "EXACT_BINDING",
        "IMPORT_BINDING",
        "TYPED_MEMBER",
        "LEXICAL_SCOPE",
        "INHERITED",
        "ROUTE_MATCH",
    }
)


def compute_site_counts_reconciliation(
    refs_by_tier: dict[str, int],
    *,
    distinct_canonical_trusted_edges: int = 0,
) -> dict[str, Any]:
    """Reconcile raw reference sites into mutually exclusive v1.1 outcome buckets."""
    trusted_internal = sum(int(refs_by_tier.get(t, 0)) for t in TRUSTED_SITE_TIERS)
    speculative = int(refs_by_tier.get("SPECULATIVE", 0))
    ambiguous = int(refs_by_tier.get("AMBIGUOUS", 0))
    external = int(refs_by_tier.get("EXTERNAL", 0))
    unresolved = int(refs_by_tier.get("UNRESOLVED", 0))
    other_tiers = {
        k: int(v)
        for k, v in refs_by_tier.items()
        if k not in TRUSTED_SITE_TIERS
        and k not in ("SPECULATIVE", "AMBIGUOUS", "EXTERNAL", "UNRESOLVED")
    }
    other_sum = sum(other_tiers.values())
    total_raw = sum(int(v) for v in refs_by_tier.values())
    bucket_sum = trusted_internal + speculative + ambiguous + external + unresolved + other_sum
    # Legacy conflated count for explicit comparison against M13 reports
    legacy_resolved_non_unresolved = total_raw - unresolved
    return {
        "total_raw_sites": total_raw,
        "trusted_internal_sites": trusted_internal,
        "speculative_sites": speculative,
        "ambiguous_sites": ambiguous,
        "external_sites": external,
        "unresolved_sites": unresolved,
        "other_tier_sites": other_sum,
        "other_tiers_detail": other_tiers,
        "bucket_sum": bucket_sum,
        "reconciled": total_raw == bucket_sum,
        "legacy_non_unresolved_conflated": legacy_resolved_non_unresolved,
        "legacy_inflation_delta": legacy_resolved_non_unresolved - trusted_internal,
        "distinct_canonical_trusted_edges": int(distinct_canonical_trusted_edges),
        "directional_graph_edges": 2 * int(distinct_canonical_trusted_edges),
    }


def score_review_queue(
    items: list[dict[str, Any]],
    *,
    strict_rubric: bool = False,
) -> dict[str, Any]:
    """Score an independent review queue without ever treating pending/uncertain as correct."""
    sampled = len(items)
    counts = {"CORRECT": 0, "INCORRECT": 0, "UNCERTAIN": 0, "SKIPPED": 0, "PENDING": 0}
    invalid_verdicts: list[str] = []

    def _empty_bucket() -> dict[str, int]:
        return {"correct": 0, "incorrect": 0, "other": 0}

    by_lang: dict[str, dict[str, int]] = defaultdict(_empty_bucket)
    by_rel: dict[str, dict[str, int]] = defaultdict(_empty_bucket)
    by_tier: dict[str, dict[str, int]] = defaultdict(_empty_bucket)
    by_repo: dict[str, dict[str, int]] = defaultdict(_empty_bucket)

    for item in items:
        verdict = item.get("verdict")
        if verdict is None or str(verdict).strip() == "":
            v = "PENDING"
        else:
            v_raw = str(verdict).strip().upper()
            if v_raw not in VALID_VERDICTS:
                if strict_rubric:
                    raise ValueError(
                        f"Invalid verdict {verdict!r} for {item.get('review_id')}; "
                        f"expected one of {sorted(VALID_VERDICTS)}"
                    )
                invalid_verdicts.append(v_raw)
                v = "UNCERTAIN"
            else:
                v = v_raw
        counts[v] += 1

        lang = str(item.get("language", "unknown"))
        rel = str(item.get("relation_family", "unknown"))
        tier = str(item.get("resolver_tier", "unknown"))
        repo_name = str(item.get("repository_name") or item.get("repository") or "unknown")
        for bucket in (by_lang[lang], by_rel[rel], by_tier[tier], by_repo[repo_name]):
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
        "invalid_verdicts": invalid_verdicts,
        "adjudication_coverage": coverage,
        "precision": precision,
        "ci_95": ci,
        "by_language": _summarize_group(by_lang),
        "by_relation": _summarize_group(by_rel),
        "by_tier": _summarize_group(by_tier),
        "by_repository": _summarize_group(by_repo),
    }


def _save_queue_atomic(path: Path, items: list[dict[str, Any]]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        "\n".join(json.dumps(it) for it in items) + ("\n" if items else ""),
        encoding="utf-8",
    )
    tmp.replace(path)


def run_interactive_handcheck(
    queue_path: Path,
    *,
    reviewer: str,
    resume: bool = True,
    input_fn: Any = input,
    output_fn: Any = print,
) -> dict[str, Any]:
    """Offline interactive adjudication loop with resume and per-item atomic persistence."""
    items = [
        json.loads(line)
        for line in queue_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    key_map = {"c": "CORRECT", "i": "INCORRECT", "u": "UNCERTAIN", "s": "SKIPPED"}
    for idx, item in enumerate(items, start=1):
        if resume and item.get("verdict") in VALID_VERDICTS:
            continue
        output_fn(
            f"\n[{idx}/{len(items)}] {item.get('review_id')} "
            f"({item.get('repository_name') or item.get('repository')}) "
            f"[{item.get('language')}/{item.get('relation_family')}/{item.get('resolver_tier')}]"
        )
        output_fn(
            f"  {item.get('caller_symbol')} "
            f"({item.get('caller_path')}:{item.get('caller_line_start')})"
            f" -> {item.get('callee_symbol')} "
            f"({item.get('callee_path')}:{item.get('callee_line_start')})"
        )
        if item.get("caller_context"):
            output_fn("  CALLER:\n" + str(item["caller_context"]))
        if item.get("callee_context"):
            output_fn("  CALLEE:\n" + str(item["callee_context"]))
        try:
            prompt = "Verdict [c=CORRECT, i=INCORRECT, u=UNCERTAIN, s=SKIPPED, q=quit]: "
            ans = str(input_fn(prompt))
        except EOFError:
            break
        low = ans.strip().lower()
        if low in ("q", "quit", ""):
            break
        if low not in key_map:
            output_fn(f"  Ignored unrecognized input {ans!r}; stopping safely.")
            break
        item["verdict"] = key_map[low]
        item["reviewer"] = reviewer
        _save_queue_atomic(queue_path, items)
    return score_review_queue(items, strict_rubric=True)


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
