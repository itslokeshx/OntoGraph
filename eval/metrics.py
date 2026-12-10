from __future__ import annotations

import math
import re
from typing import Any, Mapping, Sequence

_DIFF_FILE_RE = re.compile(r"^\+\+\+\s+b/(.+)$", re.MULTILINE)
_DIFF_OLD_RE = re.compile(r"^---\s+a/(.+)$", re.MULTILINE)


def parse_gold_files_from_patch(patch: str) -> list[str]:
    if not patch:
        return []
    files: list[str] = []
    seen: set[str] = set()
    for match in _DIFF_FILE_RE.finditer(patch):
        path = match.group(1).strip()
        if path and path != "/dev/null" and path not in seen:
            files.append(path)
            seen.add(path)
    for match in _DIFF_OLD_RE.finditer(patch):
        path = match.group(1).strip()
        if path and path != "/dev/null" and path not in seen:
            files.append(path)
            seen.add(path)
    return files


def compute_instance_metrics(
    ranked_paths: Sequence[str],
    gold_files: Sequence[str],
    ks: Sequence[int] = (1, 3, 5, 10),
) -> dict[str, Any]:
    gold = set(gold_files)
    if not gold:
        return {
            "eligible": False,
            "mrr": 0.0,
            "recall": {str(k): 0.0 for k in ks},
            "hit": {str(k): 0.0 for k in ks},
            "first_gold_rank": None,
        }

    first_rank: int | None = None
    for idx, path in enumerate(ranked_paths, start=1):
        if path in gold:
            first_rank = idx
            break

    mrr = 1.0 / first_rank if first_rank is not None else 0.0
    recall: dict[str, float] = {}
    hit: dict[str, float] = {}
    for k in ks:
        top_k = set(ranked_paths[:k])
        found = len(gold & top_k)
        recall[str(k)] = found / len(gold)
        hit[str(k)] = 1.0 if found > 0 else 0.0

    return {
        "eligible": True,
        "mrr": mrr,
        "recall": recall,
        "hit": hit,
        "first_gold_rank": first_rank,
    }


def aggregate_metrics(
    records: Sequence[Mapping[str, Any]],
    ks: Sequence[int] = (1, 3, 5, 10),
) -> dict[str, Any]:
    eligible = [r for r in records if r.get("eligible", True)]
    n = len(eligible)
    if n == 0:
        return {
            "count": 0,
            "mrr": 0.0,
            "recall": {str(k): 0.0 for k in ks},
            "hit": {str(k): 0.0 for k in ks},
        }
    out_recall: dict[str, float] = {}
    out_hit: dict[str, float] = {}
    for k in ks:
        sk = str(k)
        out_recall[sk] = round(sum(float(r["recall"][sk]) for r in eligible) / n, 4)
        out_hit[sk] = round(sum(float(r["hit"][sk]) for r in eligible) / n, 4)
    mrr = round(sum(float(r["mrr"]) for r in eligible) / n, 4)
    return {
        "count": n,
        "mrr": mrr,
        "recall": out_recall,
        "hit": out_hit,
    }


def compute_coverage_summary(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    eligible = [r for r in records if r.get("eligible", True) and r.get("gold_files")]
    n = len(eligible)
    if n == 0:
        return {
            "count": 0,
            "gold_file_fraction": 0.0,
            "any_gold_in_graph_rate": 0.0,
            "all_gold_in_graph_rate": 0.0,
            "pre_expansion_any_rate": 0.0,
            "pre_cap_any_rate": 0.0,
            "post_cap_any_rate": 0.0,
        }

    total_gold = 0
    total_present = 0
    any_present = 0
    all_present = 0
    pre_exp_any = 0
    pre_cap_any = 0

    for r in eligible:
        g = set(r["gold_files"])
        in_graph = set(r.get("ego_files", []))
        seeds = set(r.get("seed_files", []))
        pre_cap = set(r.get("pre_cap_files", []))
        total_gold += len(g)
        present = len(g & in_graph)
        total_present += present
        if present > 0:
            any_present += 1
        if present == len(g):
            all_present += 1
        if len(g & seeds) > 0:
            pre_exp_any += 1
        if len(g & pre_cap) > 0:
            pre_cap_any += 1

    return {
        "count": n,
        "gold_file_fraction": round(total_present / max(1, total_gold), 4),
        "any_gold_in_graph_rate": round(any_present / n, 4),
        "all_gold_in_graph_rate": round(all_present / n, 4),
        "pre_expansion_any_rate": round(pre_exp_any / n, 4),
        "pre_cap_any_rate": round(pre_cap_any / n, 4),
        "post_cap_any_rate": round(any_present / n, 4),
    }


def bootstrap_ci(
    values: Sequence[float], n_boot: int = 500, seed: int = 42
) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    import random

    rng = random.Random(seed)
    n = len(values)
    means: list[float] = []
    for _ in range(n_boot):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
    means.sort()
    lo = means[max(0, int(0.025 * n_boot))]
    hi = means[min(n_boot - 1, int(0.975 * n_boot))]
    return round(lo, 4), round(hi, 4)
