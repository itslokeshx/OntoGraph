"""Final verifier, SHA256SUMS, training index, and metrics builder for Phase 3C full shards."""

from __future__ import annotations

import hashlib
import io
import json
import math
import sys
import tarfile
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from run_phase03_batch import DEFAULT_ELIGIBILITY_DIR, verify_shard  # noqa: E402

OUT_DIR = Path("data/phase03/full_generation")
REPORTS_DIR = Path("reports/phase03")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _dcg_at_k(ranks: list[int | None], k: int = 10) -> float:
    return sum(1.0 / math.log2(r + 1.0) for r in ranks if r is not None and 1 <= r <= k)


def _ndcg_at_k(ranks: list[int | None], total_gold: int, k: int = 10) -> float:
    if total_gold <= 0:
        return 0.0
    idcg = sum(1.0 / math.log2(i + 2.0) for i in range(min(total_gold, k)))
    return (_dcg_at_k(ranks, k) / idcg) if idcg > 0 else 0.0


def _score(ranks: list[int | None], total_gold: int) -> dict[str, float]:
    valid = [r for r in ranks if r is not None]
    first = min(valid) if valid else None
    return {
        "any_gold": 1.0 if valid else 0.0,
        "all_gold": 1.0 if (total_gold > 0 and len(valid) == total_gold) else 0.0,
        "hit@1": 1.0 if (first is not None and first <= 1) else 0.0,
        "hit@3": 1.0 if (first is not None and first <= 3) else 0.0,
        "hit@5": 1.0 if (first is not None and first <= 5) else 0.0,
        "hit@10": 1.0 if (first is not None and first <= 10) else 0.0,
        "recall@5": sum(1 for r in valid if r <= 5) / total_gold if total_gold > 0 else 0.0,
        "recall@10": sum(1 for r in valid if r <= 10) / total_gold if total_gold > 0 else 0.0,
        "mrr": (1.0 / first) if first is not None else 0.0,
        "ndcg@10": _ndcg_at_k(ranks, total_gold, 10),
    }


def _agg(items: list[dict[str, Any]], *, arm: str) -> dict[str, Any]:
    n = len(items)
    if n == 0:
        return {"count": 0}
    sums: Counter[str] = Counter()
    tot_gold = pool_gold = proj_gold = proj_any = proj_all = lost_files = 0
    for md in items:
        gt = md["ground_truth_post_hoc"]
        gpaths = list(gt["gold_paths"])
        ng = len(gpaths)
        tot_gold += ng
        if arm == "graph_assisted":
            det = gt["gold_details"]
            ranks = [d["candidate_rank"] for d in det]
            inp = sum(1 for d in det if d["in_candidate_pool"])
            inpr = sum(1 for d in det if d["in_graph_projection"])
            pool_gold += inp
            proj_gold += inpr
            lost_files += inp - inpr
            if inpr > 0:
                proj_any += 1
            if ng > 0 and inpr == ng:
                proj_all += 1
        else:
            bm = md.get("bm25_baseline") or {}
            gmap = bm.get("gold_ranks") or {}
            ranks = [gmap.get(gp) for gp in gpaths]
            pool_gold += sum(1 for r in ranks if r is not None)
        for k, v in _score(ranks, ng).items():
            sums[k] += v
    out: dict[str, Any] = {
        "count": n,
        "candidate_any_gold_coverage": round(sums["any_gold"] / n, 4),
        "candidate_all_gold_coverage": round(sums["all_gold"] / n, 4),
        "candidate_gold_micro_recall": round(pool_gold / tot_gold, 4) if tot_gold else 0.0,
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
                "projected_graph_gold_micro_recall": round(proj_gold / tot_gold, 4)
                if tot_gold
                else 0.0,
                "gold_files_lost_in_projection": lost_files,
            }
        )
    return out


def finalize(out_dir: Path = OUT_DIR, reports_dir: Path = REPORTS_DIR) -> dict[str, Any]:
    elig_rows = [
        json.loads(ln)
        for ln in (DEFAULT_ELIGIBILITY_DIR / "eligible_cases.jsonl").read_text().splitlines()
        if ln.strip()
    ]
    elig_by_split: dict[str, set[str]] = {
        sp: {r["instance_id"] for r in elig_rows if r["split"] == sp}
        for sp in ("train", "validation")
    }

    bad_shards: list[dict[str, Any]] = []
    seen_ids: dict[str, set[str]] = {"train": set(), "validation": set()}
    dup_ids = 0
    membership_errors: list[str] = []
    metas_by_split: dict[str, list[dict[str, Any]]] = {"train": [], "validation": []}
    fails_by_split: dict[str, dict[str, dict[str, Any]]] = {"train": {}, "validation": {}}
    index_splits: dict[str, Any] = {}
    sha_entries: list[str] = []

    for sp in ("train", "validation"):
        sdir = out_dir / "shards" / sp
        shards_list: list[dict[str, Any]] = []
        for mf_p in sorted(sdir.glob("shard_*.manifest.json")):
            ver = verify_shard(mf_p)
            if not ver["valid"]:
                bad_shards.append({"split": sp, "manifest": mf_p.name, **ver})
                continue
            mf = json.loads(mf_p.read_text(encoding="utf-8"))
            tar_p = sdir / mf["shard_file"]
            sha_entries.append(f"{mf['shard_sha256']}  shards/{sp}/{mf['shard_file']}")
            sha_entries.append(f"{_sha256_file(mf_p)}  shards/{sp}/{mf_p.name}")
            shards_list.append(
                {
                    "shard_file": f"shards/{sp}/{mf['shard_file']}",
                    "manifest_file": f"shards/{sp}/{mf_p.name}",
                    "shard_sha256": mf["shard_sha256"],
                    "shard_size_bytes": mf["shard_size_bytes"],
                    "succeeded_count": len(mf["succeeded_ids"]),
                    "failed_count": len(mf.get("failed_records", [])),
                }
            )
            for iid in mf["succeeded_ids"]:
                if iid in seen_ids[sp]:
                    dup_ids += 1
                seen_ids[sp].add(iid)
                if iid not in elig_by_split[sp]:
                    membership_errors.append(f"{sp}:{iid}")
            for frec in mf.get("failed_records", []):
                fails_by_split[sp][str(frec["instance_id"])] = frec
            with tarfile.open(tar_p, "r:gz") as tf:
                for member in tf.getmembers():
                    if member.name.endswith("/metadata.json"):
                        fobj = tf.extractfile(member)
                        if fobj is not None:
                            metas_by_split[sp].append(json.loads(io.BytesIO(fobj.read()).read()))
        index_splits[sp] = {
            "target_eligible": len(elig_by_split[sp]),
            "succeeded": len(seen_ids[sp]),
            "failed_unresolved": len(
                [k for k in fails_by_split[sp] if k not in seen_ids[sp]]
            ),
            "shard_count": len(shards_list),
            "shards": shards_list,
        }

    cross_overlap = len(seen_ids["train"] & seen_ids["validation"])
    prov_p = out_dir / "manifests" / "provenance.json"
    prov = json.loads(prov_p.read_text()) if prov_p.is_file() else {}
    train_idx = {
        "index_version": "phase03c-local-training-index-v1",
        "created_at_utc": datetime.now(tz=UTC).isoformat(),
        "provenance": prov,
        "test_split_included": False,
        "duplicate_ids": dup_ids,
        "train_val_overlap": cross_overlap,
        "bad_shards": bad_shards,
        "membership_errors": membership_errors,
        "splits": index_splits,
    }
    (out_dir / "manifests").mkdir(parents=True, exist_ok=True)
    idx_path = out_dir / "manifests" / "training_dataset_index.json"
    idx_path.write_text(json.dumps(train_idx, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    sha_entries.append(f"{_sha256_file(idx_path)}  manifests/training_dataset_index.json")
    (out_dir / "SHA256SUMS").write_text("\n".join(sorted(sha_entries)) + "\n", encoding="utf-8")

    all_metas = metas_by_split["train"] + metas_by_split["validation"]
    by_lang: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_fw: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for md in all_metas:
        by_lang[str(md.get("primary_language_bucket", "unknown"))].append(md)
        for fw in {
            *(md.get("frontend_frameworks") or []),
            *(md.get("backend_frameworks") or []),
        }:
            by_fw[str(fw)].append(md)

    metrics = {
        "generated_at_utc": datetime.now(tz=UTC).isoformat(),
        "integrity": {
            "bad_shards": len(bad_shards),
            "duplicate_ids": dup_ids,
            "train_val_overlap": cross_overlap,
            "membership_errors": len(membership_errors),
        },
        "counts": {
            sp: {
                "target": len(elig_by_split[sp]),
                "succeeded": len(seen_ids[sp]),
                "unresolved_failed": index_splits[sp]["failed_unresolved"],
                "remaining": len(elig_by_split[sp]) - len(seen_ids[sp]),
            }
            for sp in ("train", "validation")
        },
        "overall_succeeded": {
            "weighted_bm25": _agg(all_metas, arm="weighted_bm25"),
            "graph_assisted": _agg(all_metas, arm="graph_assisted"),
        },
        "by_split_succeeded": {
            sp: {
                "weighted_bm25": _agg(metas_by_split[sp], arm="weighted_bm25"),
                "graph_assisted": _agg(metas_by_split[sp], arm="graph_assisted"),
            }
            for sp in ("train", "validation")
        },
        "by_language_succeeded": {
            k: _agg(v, arm="graph_assisted")
            for k, v in sorted(by_lang.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        },
        "by_framework_succeeded": {
            k: _agg(v, arm="graph_assisted")
            for k, v in sorted(by_fw.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:25]
        },
    }
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / "full_generation_metrics.json").write_text(
        json.dumps(metrics, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    ov = metrics["overall_succeeded"]["graph_assisted"]
    tc = metrics["counts"]["train"]
    vc = metrics["counts"]["validation"]
    md_lines = [
        "# OntoGraph Phase 3C — Full Local Graph Generation Report",
        "",
        f"- **Generated (UTC):** `{metrics['generated_at_utc']}`",
        (
            f"- **Train:** `{tc['succeeded']}/{tc['target']}` succeeded, "
            f"`{tc['unresolved_failed']}` unresolved failed"
        ),
        (
            f"- **Validation:** `{vc['succeeded']}/{vc['target']}` succeeded, "
            f"`{vc['unresolved_failed']}` unresolved failed"
        ),
        (
            f"- **Integrity:** `bad_shards={len(bad_shards)}`, `duplicate_ids={dup_ids}`, "
            f"`train_val_overlap={cross_overlap}`, `membership_errors={len(membership_errors)}`"
        ),
        "",
        "## Overall Succeeded Coverage & Ranking (Graph-Assisted)",
        (
            f"- Any-gold pool/graph: `{ov.get('candidate_any_gold_coverage', 0)}` / "
            f"`{ov.get('projected_graph_any_gold_coverage', 0)}`"
        ),
        (
            f"- All-gold pool/graph: `{ov.get('candidate_all_gold_coverage', 0)}` / "
            f"`{ov.get('projected_graph_all_gold_coverage', 0)}`"
        ),
        (
            f"- Gold micro recall: `{ov.get('projected_graph_gold_micro_recall', 0)}` "
            f"(lost in proj: `{ov.get('gold_files_lost_in_projection', 0)}`)"
        ),
        (
            f"- Hit@1 / Hit@5 / Hit@10: `{ov.get('hit@1', 0)}` / "
            f"`{ov.get('hit@5', 0)}` / `{ov.get('hit@10', 0)}`"
        ),
        f"- MRR / nDCG@10: `{ov.get('mrr', 0)}` / `{ov.get('ndcg@10', 0)}`",
        "",
        "Held-out `test` split (`1,892` eligible cases) remains strictly excluded.",
        "No LightGBM or GNN training performed.",
    ]
    (reports_dir / "full_generation_report.md").write_text(
        "\n".join(md_lines) + "\n", encoding="utf-8"
    )
    return metrics


if __name__ == "__main__":
    print(json.dumps(finalize(), indent=2, sort_keys=True))
