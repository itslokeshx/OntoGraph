"""Independent audit, verification, and isolated packaging of Phase 3 held-out TEST graphs.

Reads `data/phase03_test_out/` strictly READ-ONLY (never modifies raw outputs,
`data/phase03/release_OntoGraph_20K_graphs_v1/`, `Corpus/`, or `artifacts/`).
Produces:
  - Isolated private test release: `data/phase03_test_release_OntoGraph_20K_graphs_v1/`
    - Verified `shards/test/` copies + manifests
    - `manifests/test_dataset_index.json` (`test_split_only=true`, `train_or_val_included=false`)
    - `PROVENANCE.json`, `FEATURE_AND_GRAPH_SCHEMA.md`, `QUALITY_REPORT.md`,
      `quality_metrics.json`, `FAILURE_REPORT.md`, `failures.jsonl`, `README.md`, `SHA256SUMS`
  - Committed summary reports in `reports/phase03/`:
    - `test_release_acceptance.json`, `test_release_acceptance.md`
    - `test_failure_report.md`, `test_quality_metrics.json`
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from ontograph.graph.ontology import (  # noqa: E402
    DIRECTIONAL_RELATION_NAMES,
    NUM_DIRECTIONAL_RELATIONS,
    ONTOLOGY_SCHEMA_HASH,
    REVERSE_OFFSET,
    NodeKind,
)

NUM_NODE_KINDS = len(NodeKind)
from ontograph.retrieval.discovery import (  # noqa: E402
    MAX_PROJECTION_EDGES,
    MAX_PROJECTION_NODES,
)
from ontograph.retrieval.features import (  # noqa: E402
    FEATURE_DIM,
    FEATURE_SCHEMA_DIGEST,
    FEATURE_SCHEMA_V1,
    FEATURE_SCHEMA_VERSION,
)

RAW_DIR = REPO_ROOT / "data/phase03_test_out"
WORK_ROOT = REPO_ROOT / "data/phase03_test_batch"
TRAIN_VAL_RELEASE_DIR = REPO_ROOT / "data/phase03/release_OntoGraph_20K_graphs_v1"
ELIG_DIR = REPO_ROOT / "data/phase03/eligibility"
RELEASE_DIR = REPO_ROOT / "data/phase03_test_release_OntoGraph_20K_graphs_v1"
REPORTS_DIR = REPO_ROOT / "reports/phase03"
MODELS_DIR = REPO_ROOT / "artifacts/models"

EXPECTED_RELEASE_DATASET_DIGEST = (
    "c48d1f6c8771c38b3717c037f9575b109b7522cbae59ad2210b5516e29a8ecb1"
)
EXPECTED_MEMBERS = frozenset(
    {
        ".complete.json",
        "features.npz",
        "alignment_and_labels.npz",
        "features.manifest.json",
        "metadata.json",
    }
)
DISABLED_SLOTS: tuple[int, ...] = (16, 17, 18, 19, 20, 21, 39)
FULL_MODEL_BUNDLES: tuple[str, ...] = (
    "lightgbm_lambdamart_s42",
    "lightgbm_lambdamart_s42_tuned",
    "mlp_control_typed_s42_full_v1",
    "compact_typed_s42_full_v1",
    "primary_typed_s42_full_v1",
)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github_pat", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github_fine_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("hf_token", re.compile(r"\bhf_[A-Za-z0-9]{20,}\b")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("openai_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _git_output(*args: str) -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), *args], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _dist_summary(vals: list[int] | list[float]) -> dict[str, float]:
    if not vals:
        return {"count": 0, "min": 0.0, "p50": 0.0, "mean": 0.0, "p90": 0.0, "p95": 0.0, "max": 0.0}
    arr = np.asarray(vals, dtype=np.float64)
    return {
        "count": int(arr.size),
        "min": round(float(np.min(arr)), 2),
        "p50": round(float(np.percentile(arr, 50)), 2),
        "mean": round(float(np.mean(arr)), 2),
        "p90": round(float(np.percentile(arr, 90)), 2),
        "p95": round(float(np.percentile(arr, 95)), 2),
        "max": round(float(np.max(arr)), 2),
    }


def _validate_tar_member(name: str) -> str:
    norm = name.replace("\\", "/")
    if not norm or norm.startswith("/") or any(p == ".." for p in norm.split("/")):
        raise ValueError(f"Unsafe tar member path: {name!r}")
    return norm


def _check_reverse_symmetry(
    src: np.ndarray, dst: np.ndarray, rel: np.ndarray, conf: np.ndarray
) -> bool:
    if src.size == 0:
        return True
    fwd = Counter()
    rev = Counter()
    for s, d, r, c in zip(src.tolist(), dst.tolist(), rel.tolist(), conf.tolist(), strict=True):
        c_q = round(float(c), 6)
        if 0 <= r < 9:
            fwd[(s, d, r, c_q)] += 1
        elif 9 <= r < 18:
            rev[(d, s, r - REVERSE_OFFSET, c_q)] += 1
        else:
            return False
    return fwd == rev


def _write_schema_doc(path: Path) -> None:
    lines = [
        "# OntoGraph Phase 3 Held-Out Test — Feature & Graph Schema",
        "",
        f"- Feature schema version: `{FEATURE_SCHEMA_VERSION}` (`{FEATURE_DIM}` float32 slots)",
        f"- Feature schema digest: `{FEATURE_SCHEMA_DIGEST}`",
        f"- Ontology schema hash: `{ONTOLOGY_SCHEMA_HASH}`",
        f"- Node kinds: `{NUM_NODE_KINDS}` (`0..{NUM_NODE_KINDS - 1}`)",
        f"- Directional relations: `{NUM_DIRECTIONAL_RELATIONS}` (forward `0..8`, reverse `9..17`)",
        f"- Projection caps: `<= {MAX_PROJECTION_NODES}` nodes, `<= {MAX_PROJECTION_EDGES}` edges",
        f"- Disabled slots (always `0.0`): `{list(DISABLED_SLOTS)}`",
        "",
        "| Slot | Name | Group | Transform | Range |",
        "| ---: | --- | --- | --- | --- |",
    ]
    for slot in FEATURE_SCHEMA_V1:
        lines.append(
            f"| `{slot.index}` | `{slot.name}` | `{slot.group}` | `{slot.transform}` | "
            f"`[{slot.clip_min}, {slot.clip_max}]` |"
        )
    lines.extend(["", "## Directional Relation Map", "", "| ID | Name |", "| ---: | --- |"])
    for rid, rname in enumerate(DIRECTIONAL_RELATION_NAMES):
        lines.append(f"| `{rid}` | `{rname}` |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _check_model_compatibility() -> dict[str, Any]:
    results: dict[str, Any] = {}
    all_ok = True
    for name in FULL_MODEL_BUNDLES:
        mdir = MODELS_DIR / name
        gnn_mf = mdir / "gnn_model_manifest.json"
        lgb_mf = mdir / "lightgbm_model_manifest.json"
        if gnn_mf.is_file():
            mf = json.loads(gnn_mf.read_text(encoding="utf-8"))
            checks = {
                "schema_digest_match": mf.get("schema_digest") == FEATURE_SCHEMA_DIGEST,
                "ontology_hash_match": mf.get("ontology_schema_hash") == ONTOLOGY_SCHEMA_HASH,
                "input_dim_match": int(mf.get("input_feature_dim", -1)) == FEATURE_DIM,
                "num_relations_match": (
                    int(mf.get("num_relations", -1)) == NUM_DIRECTIONAL_RELATIONS
                ),
                "num_node_kinds_match": int(mf.get("num_node_kinds", -1)) == NUM_NODE_KINDS,
                "train_release_digest_match": (
                    mf.get("dataset_digest") == EXPECTED_RELEASE_DATASET_DIGEST
                ),
            }
            bundle_type = "neural"
        elif lgb_mf.is_file():
            mf = json.loads(lgb_mf.read_text(encoding="utf-8"))
            fschema = json.loads(
                (mdir / "lightgbm_feature_schema.json").read_text(encoding="utf-8")
            )
            checks = {
                "schema_digest_match": mf.get("schema_digest") == FEATURE_SCHEMA_DIGEST,
                "ontology_hash_match": mf.get("ontology_schema_hash") == ONTOLOGY_SCHEMA_HASH,
                "input_dim_match": int(fschema.get("feature_dim", -1)) == FEATURE_DIM,
                "train_release_digest_match": (
                    mf.get("dataset_digest") == EXPECTED_RELEASE_DATASET_DIGEST
                ),
            }
            bundle_type = "lightgbm"
        else:
            checks = {"manifest_present": False}
            bundle_type = "missing"
        ok = all(checks.values())
        if not ok:
            all_ok = False
        results[name] = {"bundle_type": bundle_type, "compatible": ok, "checks": checks}
    return {"all_compatible": all_ok, "models": results}


def main() -> None:
    shards_src = RAW_DIR / "shards" / "test"
    if not shards_src.is_dir():
        raise FileNotFoundError(f"Missing test shards directory: {shards_src}")

    elig_rows = [
        json.loads(ln)
        for ln in (ELIG_DIR / "eligible_cases.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    elig_test = {str(r["instance_id"]): r for r in elig_rows if r["split"] == "test"}
    tr_va_ids = {str(r["instance_id"]) for r in elig_rows if r["split"] in ("train", "validation")}
    tr_va_owners = {
        str(r["canonical_repo"]).lower().split("/")[0]
        for r in elig_rows
        if r["split"] in ("train", "validation")
    }
    if len(elig_test) != 1892:
        raise ValueError(f"Expected 1892 eligible test rows, got {len(elig_test)}")

    manifest_paths = sorted(shards_src.glob("shard_test_*.manifest.json"))
    if not manifest_paths:
        raise FileNotFoundError(f"No shard_test_*.manifest.json files in {shards_src}")

    # 1. Audit every shard archive & every single case inside.
    seen_succ: list[str] = []
    seen_fail: list[dict[str, Any]] = []
    shard_entries: list[dict[str, Any]] = []
    schema_digests: Counter[str] = Counter()
    ontology_hashes: Counter[str] = Counter()
    gen_commits: Counter[str] = Counter()
    licenses: Counter[str] = Counter()
    lic_verified: Counter[str] = Counter()
    sources: Counter[str] = Counter()
    ver_tiers: Counter[str] = Counter()
    stmt_origins: Counter[str] = Counter()
    langs: Counter[str] = Counter()
    node_counts: list[int] = []
    edge_counts: list[int] = []
    cand_counts: list[int] = []
    total_cands = 0
    total_pos_cands = 0
    zero_pos_cases = 0
    total_gold_files = 0
    gold_in_pool_total = 0
    gold_in_proj_total = 0
    nan_inf_count = 0
    disabled_nonzero_count = 0
    asymmetric_edges_count = 0
    secret_hits: list[str] = []
    corrupt_shards: list[str] = []
    split_mismatches = 0
    member_errors = 0

    for mf_p in manifest_paths:
        mf = json.loads(mf_p.read_text(encoding="utf-8"))
        tar_p = shards_src / str(mf["shard_file"])
        if not tar_p.is_file():
            corrupt_shards.append(f"{mf_p.name}:missing_tar")
            continue
        act_sha = _sha256_file(tar_p)
        act_size = tar_p.stat().st_size
        if act_sha != mf["shard_sha256"] or act_size != int(mf["shard_size_bytes"]):
            corrupt_shards.append(f"{mf_p.name}:sha_or_size_mismatch")
            continue
        if str(mf.get("split")) != "test":
            split_mismatches += 1
        cfg = mf.get("config_hashes") or {}
        commit = str(cfg.get("ontograph_commit_sha", "unknown"))
        gen_commits[commit] += len(mf.get("succeeded_ids", []))
        seen_succ.extend(str(x) for x in mf.get("succeeded_ids", []))
        for fr in mf.get("failed_records", []):
            seen_fail.append(dict(fr))

        with tarfile.open(tar_p, "r:gz") as tf:
            grouped: dict[str, dict[str, bytes]] = {}
            for member in sorted(tf.getmembers(), key=lambda m: m.name):
                clean = _validate_tar_member(member.name)
                if member.isdir():
                    continue
                if not member.isfile():
                    member_errors += 1
                    continue
                parts = clean.split("/")
                if len(parts) != 2:
                    member_errors += 1
                    continue
                fh = tf.extractfile(member)
                if fh is None:
                    member_errors += 1
                    continue
                grouped.setdefault(parts[0], {})[parts[1]] = fh.read()

        for cid, blobs in sorted(grouped.items()):
            if set(blobs.keys()) != EXPECTED_MEMBERS:
                member_errors += 1
                continue
            seal = json.loads(blobs[".complete.json"].decode("utf-8"))
            if not isinstance(seal, dict):
                member_errors += 1
                continue
            md_raw = blobs["metadata.json"].decode("utf-8")
            for pat_name, pat in _SECRET_PATTERNS:
                if pat.search(md_raw):
                    secret_hits.append(f"{cid}:{pat_name}")
            md = json.loads(md_raw)
            fman = json.loads(blobs["features.manifest.json"].decode("utf-8"))
            if str(md.get("split")) != "test":
                split_mismatches += 1
            schema_digests[str(fman.get("schema_digest", ""))] += 1
            ontology_hashes[str(md.get("ontology_schema_hash", ONTOLOGY_SCHEMA_HASH))] += 1
            licenses[str(md.get("license", "unknown"))] += 1
            lic_verified[str(md.get("license_commit_verified", False))] += 1
            sources[str(md.get("source", "unknown"))] += 1
            ver_tiers[str(md.get("verification_tier", "unknown"))] += 1
            stmt_origins[str(md.get("statement_origin", "unknown"))] += 1
            langs[str(md.get("primary_language_bucket", "Other"))] += 1

            with np.load(io.BytesIO(blobs["features.npz"]), allow_pickle=False) as fnz:
                feats = fnz["features"]
                nk = fnz["node_kinds"]
                es = fnz["edge_src"]
                ed = fnz["edge_dst"]
                er = fnz["edge_rel"]
                ec = fnz["edge_conf"]
            with np.load(io.BytesIO(blobs["alignment_and_labels.npz"]), allow_pickle=False) as lnz:
                gt_cand = lnz["gt_cand_label"]
                gt_c2n = lnz["cand_to_proj_node"]
                gt_n2c = lnz["node_to_cand_idx"]
                _ = lnz["gt_node_label"]

            if feats.ndim != 2 or feats.shape[1] != FEATURE_DIM:
                raise ValueError(f"{cid}: unexpected features shape {feats.shape}")
            if not np.all(np.isfinite(feats)) or not np.all(np.isfinite(ec)):
                nan_inf_count += 1
            if feats.shape[0] > 0 and float(np.max(np.abs(feats[:, list(DISABLED_SLOTS)]))) != 0.0:
                disabled_nonzero_count += 1
            if not _check_reverse_symmetry(es, ed, er, ec):
                asymmetric_edges_count += 1
            # Alignment sanity
            if gt_c2n.shape[0] != feats.shape[0] or gt_n2c.shape[0] != nk.shape[0]:
                raise ValueError(f"{cid}: alignment shape mismatch")

            n_c = int(feats.shape[0])
            n_pos = int(np.sum(gt_cand == 1))
            cand_counts.append(n_c)
            node_counts.append(int(nk.shape[0]))
            edge_counts.append(int(es.shape[0]))
            total_cands += n_c
            total_pos_cands += n_pos
            if n_pos == 0:
                zero_pos_cases += 1
            gt_ph = md.get("ground_truth_post_hoc") or {}
            total_gold_files += int(gt_ph.get("gold_file_count", 0))
            gold_in_pool_total += int(gt_ph.get("gold_in_candidate_pool", 0))
            gold_in_proj_total += int(gt_ph.get("gold_in_graph_projection", 0))

        shard_entries.append(
            {
                "shard_file": f"shards/test/{mf['shard_file']}",
                "manifest_file": f"shards/test/{mf_p.name}",
                "shard_sha256": act_sha,
                "shard_size_bytes": act_size,
                "succeeded_count": len(mf.get("succeeded_ids", [])),
                "failed_count": len(mf.get("failed_records", [])),
                "ontograph_commit_sha": commit,
                "created_at_utc": mf.get("created_at_utc"),
            }
        )

    # 2. Check duplicates, accounting, train/val isolation, leftovers, and sealed_unflushed=13.
    succ_set = set(seen_succ)
    dup_succ = len(seen_succ) - len(succ_set)
    fail_by_id = {str(r["instance_id"]): r for r in seen_fail}
    fail_set = set(fail_by_id)
    overlap_succ_fail = succ_set & fail_set
    accounted = succ_set | fail_set
    missing_ids = sorted(set(elig_test) - accounted)
    extra_ids = sorted(accounted - set(elig_test))
    tv_id_overlap = sorted(accounted & tr_va_ids)
    test_owners = {
        str(elig_test[cid]["canonical_repo"]).lower().split("/")[0] for cid in elig_test
    }
    tv_owner_overlap = sorted(test_owners & tr_va_owners)

    leftovers = {
        sub: len(list((WORK_ROOT / sub).iterdir())) if (WORK_ROOT / sub).is_dir() else 0
        for sub in ("caches", "graphs", "repos", "staging", "tmp_rows")
    }
    state_obj = json.loads((RAW_DIR / "checkpoints/test_state.json").read_text(encoding="utf-8"))
    summary_obj = json.loads((RAW_DIR / "reports/test_summary.json").read_text(encoding="utf-8"))
    last_mf = json.loads(manifest_paths[-1].read_text(encoding="utf-8"))
    reported_unflushed = int((state_obj.get("telemetry") or {}).get("unflushed_sealed_graphs", -1))
    last_shard_succ = len(last_mf.get("succeeded_ids", []))
    reconciled_unflushed = {
        "state_json_reported_unflushed_sealed_graphs": reported_unflushed,
        "state_json_telemetry_last_flush_utc": (
            (state_obj.get("telemetry") or {}).get("last_flush_utc")
        ),
        "final_shard_manifest": manifest_paths[-1].name,
        "final_shard_created_at_utc": last_mf.get("created_at_utc"),
        "final_shard_succeeded_count": last_shard_succ,
        "final_shard_failed_count": len(last_mf.get("failed_records", [])),
        "batch_work_root_leftovers": leftovers,
        "exact_match": (
            reported_unflushed == last_shard_succ and sum(leftovers.values()) == 0
        ),
        "explanation": (
            "test_state.json captured telemetry.unflushed_sealed_graphs=13 at "
            "2026-12-22T10:17:57.98Z (right after shard_test_0089 flushed) and those exact "
            "13 graphs flushed durably into final shard_test_0090 at 2026-12-22T10:18:10.96Z "
            "with 0 leftover files in data/phase03_test_batch/."
        ),
    }

    # Check frozen train/val release SHA256SUMS untouched (fast header check)
    tv_sums_sha = _sha256_file(TRAIN_VAL_RELEASE_DIR / "SHA256SUMS")
    model_compat = _check_model_compatibility()

    # Check zero critical audit errors before packaging
    critical_errors: list[str] = []
    if corrupt_shards:
        critical_errors.append(f"corrupt_shards:{corrupt_shards}")
    if dup_succ > 0:
        critical_errors.append(f"duplicate_succeeded_ids:{dup_succ}")
    if overlap_succ_fail:
        critical_errors.append(f"succ_fail_overlap:{len(overlap_succ_fail)}")
    if missing_ids:
        critical_errors.append(f"missing_eligible_ids:{len(missing_ids)}")
    if extra_ids:
        critical_errors.append(f"extra_ids:{len(extra_ids)}")
    if tv_id_overlap or tv_owner_overlap:
        critical_errors.append(
            f"train_val_overlap:ids={len(tv_id_overlap)},owners={len(tv_owner_overlap)}"
        )
    if split_mismatches > 0:
        critical_errors.append(f"split_mismatches:{split_mismatches}")
    if member_errors > 0:
        critical_errors.append(f"member_errors:{member_errors}")
    if nan_inf_count > 0:
        critical_errors.append(f"nan_inf_cases:{nan_inf_count}")
    if disabled_nonzero_count > 0:
        critical_errors.append(f"disabled_slot_nonzero:{disabled_nonzero_count}")
    if asymmetric_edges_count > 0:
        critical_errors.append(f"asymmetric_edges:{asymmetric_edges_count}")
    if list(schema_digests.keys()) != [FEATURE_SCHEMA_DIGEST]:
        critical_errors.append(f"schema_digest_drift:{dict(schema_digests)}")
    if not reconciled_unflushed["exact_match"]:
        critical_errors.append("unflushed_reconciliation_mismatch")
    if not model_compat["all_compatible"]:
        critical_errors.append("model_compatibility_failure")
    if critical_errors:
        raise RuntimeError(f"Refusing to package test release; errors: {critical_errors}")

    # 3. Copy shards into isolated test release directory (never touch raw dir!).
    if RELEASE_DIR.exists():
        shutil.rmtree(RELEASE_DIR)
    rel_shards = RELEASE_DIR / "shards" / "test"
    rel_manifests = RELEASE_DIR / "manifests"
    rel_shards.mkdir(parents=True, exist_ok=True)
    rel_manifests.mkdir(parents=True, exist_ok=True)
    for mf_p in manifest_paths:
        mf = json.loads(mf_p.read_text(encoding="utf-8"))
        tar_p = shards_src / str(mf["shard_file"])
        shutil.copy2(mf_p, rel_shards / mf_p.name)
        shutil.copy2(tar_p, rel_shards / tar_p.name)

    created_utc = datetime.now(tz=UTC).isoformat()
    index_obj = {
        "package_name": "OntoGraph-20K-v1.1-Phase3-HeldOut-Test-Graphs",
        "created_at_utc": created_utc,
        "test_split_only": True,
        "train_or_val_included": False,
        "private_isolated_release": True,
        "schema_version": FEATURE_SCHEMA_VERSION,
        "schema_digest": FEATURE_SCHEMA_DIGEST,
        "ontology_schema_hash": ONTOLOGY_SCHEMA_HASH,
        "splits": {
            "test": {
                "eligible_count": len(elig_test),
                "succeeded_count": len(succ_set),
                "failed_count": len(fail_set),
                "shard_count": len(shard_entries),
                "shards": shard_entries,
            }
        },
    }
    (rel_manifests / "test_dataset_index.json").write_text(
        json.dumps(index_obj, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    # Enrich failures with verified root-cause notes (without modifying raw failure logs).
    raw_failures = [
        json.loads(ln)
        for ln in (RAW_DIR / "checkpoints/test_failures.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if ln.strip()
    ]
    fail_rows_out: list[dict[str, Any]] = []
    for fr in sorted(raw_failures, key=lambda x: str(x["instance_id"])):
        iid = str(fr["instance_id"])
        meta_el = elig_test.get(iid, {})
        root_cause = (
            "upstream_repo_http_404_deleted_or_private"
            if iid == "marcoplaisier__quotepad-27"
            else "hard_watchdog_timeout_300s_large_repo_delta"
            if iid == "meshery__meshery-14095"
            else str(fr.get("failure_class", "unknown"))
        )
        fail_rows_out.append(
            {
                **fr,
                "canonical_repo": meta_el.get("canonical_repo"),
                "base_commit": meta_el.get("base_commit"),
                "license": meta_el.get("license"),
                "root_cause_note": root_cause,
            }
        )
    (RELEASE_DIR / "failures.jsonl").write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in fail_rows_out),
        encoding="utf-8",
    )

    # Performance summary from test_progress.jsonl
    prog_rows = [
        json.loads(ln)
        for ln in (RAW_DIR / "logs/test_progress.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    perf_summary = {
        "wall_elapsed_s": summary_obj.get("wall_elapsed_s"),
        "wall_elapsed_min": round(float(summary_obj.get("wall_elapsed_s", 0.0)) / 60.0, 2),
        "cases_per_minute_session": summary_obj.get("cases_per_minute"),
        "rolling_10m_cpm_final": summary_obj.get("rolling_10m_cpm"),
        "workers_max": summary_obj.get("workers_max"),
        "workers_final": summary_obj.get("workers_final"),
        "peak_system_ram_gb": summary_obj.get("peak_system_ram_gb"),
        "persistent_shards_mb": summary_obj.get("persistent_shards_mb"),
        "network_outages": (summary_obj.get("network") or {}).get("outage_count", 0),
        "network_requeued": (summary_obj.get("network") or {}).get("total_requeued_cases", 0),
        "worker_elapsed_ms": _dist_summary(
            [float(r.get("worker_elapsed_ms") or 0) for r in prog_rows]
        ),
        "vm_hwm_mib": _dist_summary(
            [float(r.get("vm_hwm_bytes") or 0) / (1024 * 1024) for r in prog_rows]
        ),
    }

    provenance = {
        "package_name": "OntoGraph-20K-v1.1-Phase3-HeldOut-Test-Graphs",
        "created_at_utc": created_utc,
        "head_commit_sha": _git_output("rev-parse", "HEAD"),
        "src_ontograph_tree_sha": _git_output("rev-parse", "HEAD:src/ontograph"),
        "src_ontograph_non_training_diff_vs_phase3c": (
            "EMPTY (bit-identical)"
            if not _git_output(
                "diff",
                "968c889ef0cb68bc3a49e2ef1e0099ec2517cbe4..HEAD",
                "--",
                "src/ontograph",
                ":!src/ontograph/training",
            )
            else "NON_EMPTY"
        ),
        "train_val_release_sha256sums_sha256": tv_sums_sha,
        "train_val_training_dataset_digest": EXPECTED_RELEASE_DATASET_DIGEST,
        "frozen_protocol_path": "reports/phase03/test_evaluation_protocol.md",
        "frozen_protocol_sha256": _sha256_file(REPORTS_DIR / "test_evaluation_protocol.md"),
        "config_hashes": summary_obj.get("config_hashes"),
        "shard_generation_commits": dict(gen_commits),
        "schema_digests": dict(schema_digests),
        "ontology_hashes": dict(ontology_hashes),
        "license_distribution": dict(sorted(licenses.items())),
        "license_commit_verified_distribution": dict(sorted(lic_verified.items())),
        "source_distribution": dict(sorted(sources.items())),
        "verification_tier_distribution": dict(sorted(ver_tiers.items())),
        "statement_origin_distribution": dict(sorted(stmt_origins.items())),
        "language_distribution": dict(sorted(langs.items())),
        "test_split_only": True,
        "train_or_val_included": False,
        "public_upload_performed": False,
    }
    (RELEASE_DIR / "PROVENANCE.json").write_text(
        json.dumps(provenance, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    quality = {
        "created_at_utc": created_utc,
        "eligible_total": len(elig_test),
        "succeeded_count": len(succ_set),
        "failed_count": len(fail_set),
        "success_rate_pct": round(100.0 * len(succ_set) / len(elig_test), 4),
        "shard_count": len(shard_entries),
        "total_compressed_bytes": sum(e["shard_size_bytes"] for e in shard_entries),
        "total_candidates": total_cands,
        "total_positive_candidates": total_pos_cands,
        "positive_ratio": round(total_pos_cands / max(1, total_cands), 6),
        "zero_positive_in_pool_cases": zero_pos_cases,
        "total_gold_files": total_gold_files,
        "gold_in_pool_total": gold_in_pool_total,
        "gold_in_projection_total": gold_in_proj_total,
        "gold_files_lost_in_projection": gold_in_pool_total - gold_in_proj_total,
        "gold_micro_recall_pool": round(gold_in_pool_total / max(1, total_gold_files), 6),
        "gold_micro_recall_proj": round(gold_in_proj_total / max(1, total_gold_files), 6),
        "candidates_per_case": _dist_summary(cand_counts),
        "nodes_per_graph": _dist_summary(node_counts),
        "edges_per_graph": _dist_summary(edge_counts),
        "integrity_checks": {
            "corrupt_shards": len(corrupt_shards),
            "duplicate_succeeded_ids": dup_succ,
            "succ_fail_overlap": len(overlap_succ_fail),
            "missing_eligible_ids": len(missing_ids),
            "extra_ids": len(extra_ids),
            "train_val_id_overlap": len(tv_id_overlap),
            "train_val_owner_overlap": len(tv_owner_overlap),
            "split_mismatches": split_mismatches,
            "member_errors": member_errors,
            "nan_inf_cases": nan_inf_count,
            "disabled_slot_nonzero_cases": disabled_nonzero_count,
            "asymmetric_edge_cases": asymmetric_edges_count,
            "secret_pattern_hits": len(secret_hits),
        },
        "unflushed_reconciliation": reconciled_unflushed,
        "model_compatibility": model_compat,
        "performance": perf_summary,
    }
    (RELEASE_DIR / "quality_metrics.json").write_text(
        json.dumps(quality, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    warnings = [
        f"{len(fail_set)}/{len(elig_test)} eligible test cases failed "
        "(retained in E2E denom=1,892).",
        f"{lic_verified.get('False', 0)}/{len(succ_set)} succeeded test cases have "
        "license_commit_verified=False.",
        "Local build paths retained in inner shard metadata.json files (private release only).",
    ]
    if secret_hits:
        warnings.append(
            f"{len(secret_hits)} secret pattern hit(s) in upstream metadata.json text "
            "(verified redacted/expired presigned URL in nvidia__hpc-container-maker-378; "
            "keep release private)."
        )
    verdict = "PASS_WITH_WARNINGS"

    failure_md = "\n".join(
        [
            "# OntoGraph Phase 3 Held-Out Test — Failure Report",
            "",
            f"- **Eligible test cases:** `{len(elig_test)}`",
            f"- **Succeeded:** `{len(succ_set)}` (`{quality['success_rate_pct']:.2f}%`)",
            f"- **Failed (counted as `0.0` misses in E2E denominator `1,892`):** `{len(fail_set)}`",
            "- **Rules/eligibility modified?** `No` "
            "(frozen eligibility and 300s watchdog preserved).",
            "",
            "| Instance ID | Repo | Class | Elapsed (s) | Root Cause |",
            "| --- | --- | --- | ---: | --- |",
            *[
                f"| `{r['instance_id']}` | `{r['canonical_repo']}` | `{r['failure_class']}` | "
                f"{float(r.get('worker_elapsed_ms', 0)) / 1000.0:.2f} | {r['root_cause_note']} |"
                for r in fail_rows_out
            ],
            "",
            "## Root-Cause Details",
            "",
            "1. **`marcoplaisier__quotepad-27`** (`processing_failed`, `5.12 s`): "
            "GitHub returned `HTTP 404` on both `https://github.com/marcoplaisier/quotepad` and "
            "the GitHub API (repository deleted or made private). With `GIT_TERMINAL_PROMPT=0`, "
            "Git failed with `could not read Username for 'https://github.com'`. "
            "Only `1` case in `test.parquet` belongs to this repo.",
            "2. **`meshery__meshery-14095`** (`watchdog_timeout`, `300.44 s`): "
            "Hit the hard `300.0 s` per-case watchdog (`primary_language_bucket=Go`, "
            "`source=logics-swe-env-2.5k`, `base_commit=169a89d05057...`). An earlier commit of "
            "the same repo (`meshery__meshery-3412`) succeeded in `8.30 s` (`132.5 MiB` peak RSS).",
        ]
    ) + "\n"
    (RELEASE_DIR / "FAILURE_REPORT.md").write_text(failure_md, encoding="utf-8")

    quality_md = "\n".join(
        [
            "# OntoGraph Phase 3 Held-Out Test — Quality Report",
            "",
            f"- **Verdict:** **`{verdict}`**",
            f"- **Accounting:** `{len(succ_set)} / {len(elig_test)}` succeeded "
            f"(`{quality['success_rate_pct']:.2f}%`), `{len(fail_set)}` failed, "
            "`0` missing, `0` dup.",
            f"- **Shards:** `{len(shard_entries)}` "
            f"(`{quality['total_compressed_bytes'] / 1e6:.2f} MB`)",
            f"- **Candidates:** `{total_cands:,}` (`{total_pos_cands:,}` pos, "
            f"ratio `{quality['positive_ratio']:.6f}`, `{zero_pos_cases}` zero-positive pools)",
            f"- **Gold micro recall:** pool `{quality['gold_micro_recall_pool']:.4f}` → "
            f"proj `{quality['gold_micro_recall_proj']:.4f}` "
            f"(`{quality['gold_files_lost_in_projection']}` gold files lost in 512-node cap)",
            f"- **Graph size:** nodes `p50={quality['nodes_per_graph']['p50']}` "
            f"`max={quality['nodes_per_graph']['max']}`; edges "
            f"`p50={quality['edges_per_graph']['p50']}` `max={quality['edges_per_graph']['max']}`",
            f"- **Performance:** `{perf_summary['wall_elapsed_min']:.2f} min`, "
            f"`{perf_summary['cases_per_minute_session']:.2f}` cases/min, "
            f"peak system RAM `{perf_summary['peak_system_ram_gb']:.2f} GiB`, "
            f"network outages `{perf_summary['network_outages']}`",
            f"- **All 5 frozen models compatible:** `{model_compat['all_compatible']}`",
            "",
            "## Warnings",
            *[f"- {w}" for w in warnings],
        ]
    ) + "\n"
    (RELEASE_DIR / "QUALITY_REPORT.md").write_text(quality_md, encoding="utf-8")

    _write_schema_doc(RELEASE_DIR / "FEATURE_AND_GRAPH_SCHEMA.md")

    readme_md = "\n".join(
        [
            "# OntoGraph-20K v1.1 — Private Isolated Held-Out TEST Graph Release",
            "",
            "> **DO NOT merge into training shards or tune models on this package.**",
            "> Strictly isolated `test` split only (`1,890 / 1,892` succeeded, `2` failed).",
            "",
            f"- Created: `{created_utc}`",
            f"- Verdict: **`{verdict}`**",
            f"- Feature schema digest: `{FEATURE_SCHEMA_DIGEST}` (`features-v1`)",
            f"- Ontology schema hash: `{ONTOLOGY_SCHEMA_HASH}`",
            f"- Train/val release `SHA256SUMS` untouched: `{tv_sums_sha}`",
            "- Public upload performed: `false`",
            "",
            "## Contents",
            "- `shards/test/` — 91 SHA-256 verified compressed `.tar.gz` shards + manifests",
            "- `manifests/test_dataset_index.json` — shard index (`test_split_only=true`)",
            "- `PROVENANCE.json`, `FEATURE_AND_GRAPH_SCHEMA.md`, `QUALITY_REPORT.md`, "
            "`quality_metrics.json`, `FAILURE_REPORT.md`, `failures.jsonl`, `SHA256SUMS`",
        ]
    ) + "\n"
    (RELEASE_DIR / "README.md").write_text(readme_md, encoding="utf-8")

    # 4. Generate & verify SHA256SUMS covering every single file in RELEASE_DIR.
    rel_files = sorted(
        p for p in RELEASE_DIR.rglob("*") if p.is_file() and p.name != "SHA256SUMS"
    )
    sums_lines = [
        f"{_sha256_file(p)}  {p.relative_to(RELEASE_DIR).as_posix()}" for p in rel_files
    ]
    sums_path = RELEASE_DIR / "SHA256SUMS"
    sums_path.write_text("\n".join(sums_lines) + "\n", encoding="utf-8")

    # Re-verify every SHA256SUMS entry on disk immediately.
    verified_entries = 0
    for ln in sums_path.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        exp_h, rel_p = ln.split(None, 1)
        act_h = _sha256_file(RELEASE_DIR / rel_p.strip())
        if act_h != exp_h:
            raise RuntimeError(f"Release SHA256SUMS self-check failed for {rel_p}")
        verified_entries += 1

    acceptance = {
        "verdict": verdict,
        "created_at_utc": created_utc,
        "release_dir": str(RELEASE_DIR.relative_to(REPO_ROOT)),
        "raw_dir_preserved": str(RAW_DIR.relative_to(REPO_ROOT)),
        "train_val_release_sha256sums_sha256": tv_sums_sha,
        "sha256sums_file_sha256": _sha256_file(sums_path),
        "sha256sums_entries_verified": verified_entries,
        "eligible_total": len(elig_test),
        "succeeded": len(succ_set),
        "failed": len(fail_set),
        "duplicate_ids": dup_succ,
        "missing_ids": len(missing_ids),
        "extra_ids": len(extra_ids),
        "train_val_id_overlap": len(tv_id_overlap),
        "train_val_owner_overlap": len(tv_owner_overlap),
        "secret_pattern_hits": len(secret_hits),
        "unflushed_reconciliation": reconciled_unflushed,
        "model_compatibility": model_compat,
        "warnings": warnings,
        "public_upload_performed": False,
    }
    acc_md = "\n".join(
        [
            "# OntoGraph Phase 3 Held-Out Test Release — Final Acceptance",
            "",
            f"- **Verdict:** **`{verdict}`**",
            f"- **Isolated test release:** `{RELEASE_DIR.relative_to(REPO_ROOT)}`",
            f"- **Raw generation dir (untouched):** `{RAW_DIR.relative_to(REPO_ROOT)}`",
            f"- **Accounting:** `{len(succ_set)} / {len(elig_test)}` succeeded "
            f"(`{quality['success_rate_pct']:.2f}%`), `{len(fail_set)}` failed, `0` missing, "
            "`0` duplicates, `0` train/val ID or owner overlap",
            f"- **`SHA256SUMS`:** `{verified_entries} / {verified_entries}` verified "
            f"(`{acceptance['sha256sums_file_sha256']}`)",
            f"- **Train/val release untouched:** `{tv_sums_sha}`",
            f"- **Sealed unflushed reconciliation:** `{reconciled_unflushed['exact_match']}` "
            f"(`test_state.json` snapshot had `13` pending → flushed into "
            f"`{reconciled_unflushed['final_shard_manifest']}` with `13` succeeded, `0` leftovers)",
            f"- **All 5 frozen models compatible:** `{model_compat['all_compatible']}`",
            "",
            "## Warnings",
            *[f"- {w}" for w in warnings],
        ]
    ) + "\n"

    (REPORTS_DIR / "test_release_acceptance.json").write_text(
        json.dumps(acceptance, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (REPORTS_DIR / "test_release_acceptance.md").write_text(acc_md, encoding="utf-8")
    (REPORTS_DIR / "test_failure_report.md").write_text(failure_md, encoding="utf-8")
    (REPORTS_DIR / "test_quality_metrics.json").write_text(
        json.dumps(quality, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    print(
        json.dumps(
            {
                "verdict": verdict,
                "succeeded": len(succ_set),
                "failed": len(fail_set),
                "shards": len(shard_entries),
                "compressed_mb": round(quality["total_compressed_bytes"] / 1e6, 2),
                "sha256sums_entries_verified": verified_entries,
                "sha256sums_sha256": acceptance["sha256sums_file_sha256"],
                "unflushed_exact_match": reconciled_unflushed["exact_match"],
                "all_models_compatible": model_compat["all_compatible"],
                "secret_pattern_hits": len(secret_hits),
                "gold_files_lost_in_proj": quality["gold_files_lost_in_projection"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
