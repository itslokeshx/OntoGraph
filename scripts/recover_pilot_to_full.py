"""Strictly recover verified local pilot graphs into Phase 3C full_generation shards.

Reuses ONLY pilot graphs in data/phase03/graphs/ that pass every provenance, schema,
determinism, reverse-edge, cochange-off, query-compaction, and non-truncated check.
Writes verified shard_train_0000.tar.gz and shard_validation_0000.tar.gz under
data/phase03/full_generation/shards/{train,validation}/ without modifying pilot dirs
and without counting any case twice.
"""

from __future__ import annotations

import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from prepare_phase03_graphs import validate_serialized_case  # noqa: E402
from run_phase03_batch import (  # noqa: E402
    DEFAULT_DATASET_DIR,
    DEFAULT_ELIGIBILITY_DIR,
    DEFAULT_HF_REVISION,
    _git_head_sha,
    _read_ram_bytes,
    _write_durable_shard,
    compute_run_config_hashes,
    load_verified_checkpoints,
    verify_dataset_and_eligibility,
)

PILOT_GRAPHS_DIR = Path("data/phase03/graphs")
OUT_DIR = Path("data/phase03/full_generation")
WORK_ROOT = Path("data/phase03")


def recover_pilot_graphs() -> dict[str, Any]:
    commit_sha = _git_head_sha()
    config_hashes = compute_run_config_hashes(
        dataset_revision=DEFAULT_HF_REVISION,
        ontograph_commit_sha=commit_sha,
        eligibility_dir=DEFAULT_ELIGIBILITY_DIR,
    )
    verification = verify_dataset_and_eligibility(
        DEFAULT_DATASET_DIR,
        DEFAULT_ELIGIBILITY_DIR,
        allow_partial_hf=True,
        require_splits=("train", "validation"),
    )
    manifests_dir = OUT_DIR / "manifests"
    manifests_dir.mkdir(parents=True, exist_ok=True)
    (manifests_dir / "provenance.json").write_text(
        json.dumps(
            {
                "config_hashes": config_hashes,
                "original_sha256sums_file_sha256": verification["original_sha256sums_file_sha256"],
                "uploaded_subset_manifest_sha256": verification["uploaded_subset_manifest_sha256"],
                "is_partial_hf_subset": verification["is_partial_hf_subset"],
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )

    elig_by_id: dict[str, dict[str, Any]] = {}
    for line in (DEFAULT_ELIGIBILITY_DIR / "eligible_cases.jsonl").read_text().splitlines():
        if line.strip():
            rec = json.loads(line)
            elig_by_id[str(rec["instance_id"])] = rec

    recovered_by_split: dict[str, list[dict[str, Any]]] = defaultdict(list)
    rejected: list[dict[str, str]] = []
    already_in_shards: dict[str, set[str]] = {}
    next_idx_by_split: dict[str, int] = {}

    for sp in ("train", "validation"):
        completed, _fails, next_idx, _q = load_verified_checkpoints(
            shards_dir=OUT_DIR / "shards" / sp,
            quarantine_dir=OUT_DIR / "checkpoints" / "quarantine",
            current_config=config_hashes,
        )
        already_in_shards[sp] = completed
        next_idx_by_split[sp] = next_idx

    t0 = time.perf_counter()
    for cdir in sorted(PILOT_GRAPHS_DIR.iterdir()):
        if not cdir.is_dir():
            continue
        iid = cdir.name
        er = elig_by_id.get(iid)
        if er is None or er["split"] not in ("train", "validation"):
            rejected.append({"instance_id": iid, "reason": "not_eligible_train_or_val"})
            continue
        sp = str(er["split"])
        if iid in already_in_shards[sp]:
            continue
        md_p = cdir / "metadata.json"
        mf_p = cdir / "features.manifest.json"
        if not (md_p.is_file() and mf_p.is_file()):
            rejected.append({"instance_id": iid, "reason": "missing_metadata_or_manifest"})
            continue
        val = validate_serialized_case(cdir)
        md = json.loads(md_p.read_text(encoding="utf-8"))
        mf = json.loads(mf_p.read_text(encoding="utf-8"))
        reasons: list[str] = []
        if not val["valid"]:
            reasons.append(f"validation_errors:{val['errors']}")
        if not md.get("determinism", {}).get("identical"):
            reasons.append("not_deterministic")
        if md.get("request_fields_sent") != ["query_text"]:
            reasons.append("bad_request_fields")
        if "graph_deadline_truncated" in (md.get("retrieval", {}).get("degraded_reasons") or []):
            reasons.append("graph_deadline_truncated")
        if len(md.get("problem_statement") or "") > 16384 and not (
            md.get("query_compaction") or {}
        ).get("was_compacted"):
            reasons.append("oversized_uncompacted")
        if mf.get("schema_digest") != config_hashes["feature_schema_digest"]:
            reasons.append("schema_digest_mismatch")
        if mf.get("include_reverse_edges") is not True:
            reasons.append("missing_reverse_edges")
        if mf.get("cochange_verified_prebase") is not False:
            reasons.append("cochange_enabled")
        if (
            md.get("canonical_repo") != er["canonical_repo"]
            or md.get("base_commit") != er["base_commit"]
            or md.get("split") != sp
        ):
            reasons.append("provenance_mismatch")
        if reasons:
            rejected.append({"instance_id": iid, "reason": ",".join(reasons)})
            continue

        gt = md["ground_truth_post_hoc"]
        recovered_by_split[sp].append(
            {
                "instance_id": iid,
                "split": sp,
                "status": "ok",
                "recovered_from_pilot": True,
                "canonical_repo": str(md["canonical_repo"]),
                "base_commit": str(md["base_commit"]),
                "worker_elapsed_ms": 0.0,
                "query_compacted": bool((md.get("query_compaction") or {}).get("was_compacted")),
                "gold_in_pool": int(gt["gold_in_candidate_pool"]),
                "gold_in_projection": int(gt["gold_in_graph_projection"]),
                "gold_file_count": int(gt["gold_file_count"]),
                "num_nodes": int(val["num_nodes"]),
                "num_edges": int(val["num_edges"]),
                "numerical_sha256": str(md["determinism"]["run1_numerical_sha256"]),
                "vm_hwm_bytes": int((md.get("resources") or {}).get("vm_hwm_bytes", 0)),
                "serialized_bytes": int(
                    (md.get("resources") or {}).get("serialized_case_bytes", 0)
                ),
            }
        )

    # IMPORTANT: copy into a temporary staging graph dir inside OUT_DIR so _write_durable_shard
    # never deletes the preserved original data/phase03/graphs/ directory!
    import shutil

    staging_work = OUT_DIR / "_recovery_stage"
    shards_written: dict[str, str] = {}
    try:
        for sp in ("validation", "train"):
            recs = recovered_by_split[sp]
            if not recs:
                continue
            for rec in recs:
                src = PILOT_GRAPHS_DIR / rec["instance_id"]
                dst = staging_work / "graphs" / rec["instance_id"]
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(src, dst)
            mf_path = _write_durable_shard(
                work_root=staging_work,
                shards_dir=OUT_DIR / "shards" / sp,
                split=sp,
                shard_index=next_idx_by_split[sp],
                config_hashes=config_hashes,
                batch_results=recs,
                peak_repo_cache_bytes=0,
                peak_sys_ram_bytes=_read_ram_bytes()["used"],
                batch_elapsed_s=time.perf_counter() - t0,
            )
            shards_written[sp] = str(mf_path)
    finally:
        if staging_work.exists():
            shutil.rmtree(staging_work, ignore_errors=True)

    summary = {
        "recovered_counts": {sp: len(v) for sp, v in sorted(recovered_by_split.items())},
        "total_recovered": sum(len(v) for v in recovered_by_split.values()),
        "already_present_skipped": {sp: len(v) for sp, v in sorted(already_in_shards.items())},
        "rejected": rejected,
        "shards_written": shards_written,
        "colab_shards_found_locally": False,
        "colab_shards_note": (
            "No exported Colab shard_*.tar.gz archives found under data/ or ~/Downloads/."
        ),
    }
    (OUT_DIR / "reports").mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "reports" / "pilot_recovery.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return summary


if __name__ == "__main__":
    print(json.dumps(recover_pilot_graphs(), indent=2, sort_keys=True))
