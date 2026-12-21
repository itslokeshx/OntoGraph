"""Build the derived Phase 3 eligibility manifest without modifying the frozen dataset.

Preserves Corpus/OntoGraph-20K-v1.1/ and its SHA256SUMS untouched, quarantines
evaluation rows with cross-split historical or fork-parent owner overlap (never
migrating held-out cases into training), excludes `nativescript__nativescript-11582`
from training inputs, and records missing provenance flags explicitly.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pyarrow.parquet as pq  # type: ignore[import-untyped]

DEFAULT_DATASET_DIR = Path("Corpus/OntoGraph-20K-v1.1")
DEFAULT_OUT_DIR = Path("data/phase03/eligibility")
EXCLUDED_TRAIN_IDS: dict[str, str] = {
    "nativescript__nativescript-11582": (
        "problem_statement_contains_fenced_diff_snippet_audit_discrepancy"
    ),
}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_owners(row: dict[str, Any]) -> list[tuple[str, str]]:
    owners: list[tuple[str, str]] = []
    co = str(row.get("canonical_owner") or "").strip().lower()
    if co:
        owners.append(("canonical", co))
    orepo = str(row.get("original_repo") or "").strip()
    if "/" in orepo:
        owners.append(("original_repo", orepo.split("/", 1)[0].lower()))
    surl = str(row.get("source_url") or "").strip()
    src = str(row.get("source") or "").lower()
    if surl and "bugsjs" not in src:
        parsed = urlparse(surl)
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parsed.netloc.lower().endswith("github.com"):
            owners.append(("source_url", parts[0].lower()))
    return owners


def _extract_limitations(row: dict[str, Any]) -> list[str]:
    lims: list[str] = []
    surl = str(row.get("source_url") or "").strip()
    iurl = str(row.get("issue_url") or "").strip()
    if not surl:
        lims.append("missing_source_url")
    if not iurl:
        lims.append("missing_issue_url")
    if not bool(row.get("license_commit_verified")):
        lims.append("license_unverified_at_commit")
    if surl and "bugsjs" not in str(row.get("source") or "").lower():
        parsed = urlparse(surl)
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parsed.netloc.lower().endswith("github.com"):
            url_repo = f"{parts[0]}/{parts[1]}".removesuffix(".git").lower()
            crepo = str(row.get("canonical_repo") or "").strip().lower()
            if url_repo != crepo:
                lims.append("renamed_or_fork_source_url_mismatch")
    if str(row.get("held_out_provenance") or "").startswith("overflow_"):
        lims.append(str(row["held_out_provenance"]))
    if "bugsjs" in str(row.get("source") or "").lower():
        lims.append("bugsjs_isolated_train_only")
    return sorted(set(lims))


def build_eligibility_manifest(dataset_dir: Path, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    sha_file = dataset_dir / "SHA256SUMS"
    frozen_sha = _sha256_file(sha_file) if sha_file.is_file() else ""

    splits: dict[str, list[dict[str, Any]]] = {}
    for s in ("train", "validation", "test"):
        splits[s] = pq.read_table(dataset_dir / f"{s}.parquet").to_pylist()
    pilot_rows = pq.read_table(dataset_dir / "pilot_100.parquet").to_pylist()
    pilot_ids = {str(r["instance_id"]) for r in pilot_rows}

    # Index all owners (canonical, original_repo, PR source_url excl. BugsJS) by split.
    all_owners_by_split: dict[str, set[str]] = {s: set() for s in splits}
    for s, rows in splits.items():
        for r in rows:
            for _kind, ow in _extract_owners(r):
                all_owners_by_split[s].add(ow)

    # Identify cross-split owner overlaps involving any non-canonical owner.
    # Both sides of any eval overlap are quarantined symmetrically so eligible eval
    # rows have zero canonical, original_repo, or PR source_url owner overlap with other splits.
    eval_eligible_counts: Counter[str] = Counter()
    train_eligible_count = 0
    exclusions: list[dict[str, Any]] = []
    eligible_records: list[dict[str, Any]] = []
    limitation_counts: Counter[str] = Counter()
    exclusion_reason_counts: Counter[str] = Counter()
    eligible_owners: dict[str, set[str]] = {s: set() for s in splits}

    for s in ("train", "validation", "test"):
        other_splits = [o for o in splits if o != s]
        for r in splits[s]:
            iid = str(r["instance_id"])
            crepo = str(r["canonical_repo"])
            lims = _extract_limitations(r)
            reasons: list[str] = []

            if s == "train":
                if iid in EXCLUDED_TRAIN_IDS:
                    reasons.append(EXCLUDED_TRAIN_IDS[iid])
                status = "excluded_train" if reasons else "eligible"
            else:
                # Quarantine eval rows if ANY of their owners (canonical, original_repo,
                # or PR source_url) appear in ANY other split's owner index.
                for kind, ow in sorted(set(_extract_owners(r))):
                    for o in other_splits:
                        if ow in all_owners_by_split[o]:
                            reasons.append(f"{kind}_owner:{ow}_in_{o}")
                status = "quarantined_eval_leakage_risk" if reasons else "eligible"

            if reasons:
                reasons = sorted(set(reasons))
                for rsn in reasons:
                    exclusion_reason_counts[rsn.split(":", 1)[0]] += 1
                exclusions.append(
                    {
                        "instance_id": iid,
                        "split": s,
                        "in_pilot_100": iid in pilot_ids,
                        "canonical_repo": crepo,
                        "original_repo": str(r.get("original_repo") or ""),
                        "source_url": str(r.get("source_url") or ""),
                        "repo_family_id": str(r.get("repo_family_id") or ""),
                        "status": status,
                        "reasons": reasons,
                        "migrated_to_train": False,
                    }
                )
            else:
                for lim in lims:
                    limitation_counts[lim] += 1
                for _kind, ow in _extract_owners(r):
                    eligible_owners[s].add(ow)
                if s == "train":
                    train_eligible_count += 1
                else:
                    eval_eligible_counts[s] += 1
                eligible_records.append(
                    {
                        "instance_id": iid,
                        "split": s,
                        "in_pilot_100": iid in pilot_ids,
                        "canonical_repo": crepo,
                        "base_commit": str(r["base_commit"]),
                        "verification_tier": str(r.get("verification_tier") or ""),
                        "statement_origin": str(r.get("statement_origin") or ""),
                        "license": str(r.get("license") or ""),
                        "license_commit_verified": bool(r.get("license_commit_verified")),
                        "status": "eligible",
                        "limitations": lims,
                    }
                )

    # Post-check: eligible validation/test must have ZERO owner overlap of any kind vs other splits.
    eval_post_overlaps = {
        "eligible_val_vs_eligible_train": len(
            eligible_owners["validation"] & eligible_owners["train"]
        ),
        "eligible_test_vs_eligible_train": len(eligible_owners["test"] & eligible_owners["train"]),
        "eligible_val_vs_eligible_test": len(
            eligible_owners["validation"] & eligible_owners["test"]
        ),
    }

    excl_path = out_dir / "eligibility_exclusions.jsonl"
    elig_path = out_dir / "eligible_cases.jsonl"
    manifest_path = out_dir / "eligibility_manifest.json"

    with excl_path.open("w", encoding="utf-8") as fh:
        for rec in exclusions:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    with elig_path.open("w", encoding="utf-8") as fh:
        for rec in eligible_records:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")

    excl_by_split = Counter(x["split"] for x in exclusions)
    manifest: dict[str, Any] = {
        "manifest_version": "phase03-eligibility-v1",
        "generated_at_utc": datetime.now(tz=UTC).isoformat(),
        "source_dataset_dir": str(dataset_dir),
        "source_sha256sums_file_sha256": frozen_sha,
        "frozen_dataset_modified": False,
        "held_out_migrated_to_train": 0,
        "totals": {
            "source_rows": sum(len(v) for v in splits.values()),
            "eligible_rows": len(eligible_records),
            "excluded_or_quarantined_rows": len(exclusions),
        },
        "by_split": {
            "train": {
                "source": len(splits["train"]),
                "eligible": train_eligible_count,
                "excluded": excl_by_split.get("train", 0),
            },
            "validation": {
                "source": len(splits["validation"]),
                "eligible": eval_eligible_counts.get("validation", 0),
                "quarantined": excl_by_split.get("validation", 0),
            },
            "test": {
                "source": len(splits["test"]),
                "eligible": eval_eligible_counts.get("test", 0),
                "quarantined": excl_by_split.get("test", 0),
            },
        },
        "pilot_100": {
            "total": len(pilot_ids),
            "eligible": sum(1 for r in eligible_records if r["in_pilot_100"]),
            "excluded_or_quarantined": sum(1 for r in exclusions if r["in_pilot_100"]),
            "excluded_ids": sorted(x["instance_id"] for x in exclusions if x["in_pilot_100"]),
        },
        "exclusion_reason_prefixes": dict(sorted(exclusion_reason_counts.items())),
        "eligible_limitation_counts": dict(sorted(limitation_counts.items())),
        "post_quarantine_owner_overlaps": eval_post_overlaps,
        "provenance_note": (
            "Rows with missing_source_url, missing_issue_url, or license_unverified_at_commit "
            "are retained as explicit limitations and are NOT claimed to be independently verified."
        ),
        "artifacts": {
            "manifest": str(manifest_path),
            "exclusions_jsonl": str(excl_path),
            "eligible_cases_jsonl": str(elig_path),
        },
    }
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Build derived Phase 3 eligibility manifest.")
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args()
    manifest = build_eligibility_manifest(args.dataset_dir, args.out_dir)
    print(json.dumps(manifest, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
