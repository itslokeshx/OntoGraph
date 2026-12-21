"""Production repository-grouped, parallel, shard-checkpointed Phase 3C graph generator.

Supports both CPU and Colab T4 runtimes (CPU-bound indexing/retrieval/features; GPU untouched):
  - Verifies uploaded HF subset checksums against frozen SHA256SUMS separately from subset hash.
  - Supports partial HF datasets without test.parquet using uploaded eligibility manifests.
  - Parallelizes independent canonical_repo groups via ProcessPoolExecutor while keeping
    intra-repo tasks sequential (never shares a live checkout or SQLite cache concurrently).
  - Caps nested BLAS/Rayon threads and strips credential env vars before spawning workers.
  - Enforces POSIX exclusive output-directory lock against concurrent notebook sessions.
  - Stages compressed shards locally, verifies SHA-256 + pickle-free members, then copies
    atomically to persistent storage (e.g., Google Drive).
  - Rejects incompatible checkpoints and quarantines corrupt shards cleanly.
  - Applies --max-cases / --smoke-5 strictly to PENDING cases after removing completed IDs.
  - Classifies failures with retryable vs permanent distinctions and tracks live ETA.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import fcntl
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from phase03_resilience import (  # noqa: E402
    AdaptiveConcurrency,
    CpuSampler,
    NetworkController,
    RollingThroughput,
    SwapSampler,
    atomic_write_json,
    extract_retry_after_from_text,
    is_connectivity_error,
    is_stale_git_lock_error,
    read_power_status,
    read_ram_and_swap,
    read_thermal_status,
)

from ontograph.config import POLICY_VERSION  # noqa: E402
from ontograph.graph.ontology import ONTOLOGY_SCHEMA_HASH  # noqa: E402
from ontograph.retrieval.contracts import FEATURE_SCHEMA_VERSION  # noqa: E402
from ontograph.retrieval.discovery import MAX_PROJECTION_EDGES, MAX_PROJECTION_NODES  # noqa: E402
from ontograph.retrieval.features import FEATURE_SCHEMA_DIGEST  # noqa: E402
from ontograph.retrieval.query_compaction import MAX_QUERY_TEXT_CHARS  # noqa: E402

DEFAULT_DATASET_DIR = Path("Corpus/OntoGraph-20K-v1.1")
DEFAULT_ELIGIBILITY_DIR = Path("data/phase03/eligibility")
DEFAULT_WORK_ROOT = Path("data/phase03_batch")
DEFAULT_OUT_DIR = Path("data/phase03_out")
DEFAULT_HF_REVISION = "1438dd50d8ce4ecb1a27a4a86d1b5351861c2975"

_SENSITIVE_ENV_VARS: tuple[str, ...] = (
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "HF_TOKEN",
    "HUGGING_FACE_HUB_TOKEN",
    "HUGGINGFACE_TOKEN",
)
_THREAD_CAP_ENV: dict[str, str] = {
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "NUMEXPR_NUM_THREADS": "1",
    "VECLIB_MAXIMUM_THREADS": "1",
    "RAYON_NUM_THREADS": "1",
}
_RETRYABLE_CLASSES: frozenset[str] = frozenset(
    {"network_timeout", "github_rate_limit", "resource_exhaustion", "stale_git_lock"}
)
_ALLOWED_MISSING_SUBSET_FILES: frozenset[str] = frozenset(
    {
        "test.parquet",
        "DATASET_CARD.md",
        "rejected_cases.jsonl",
        "build_ontograph_20k_v11.py",
    }
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_json(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _dir_size_bytes(root: Path) -> int:
    if not root.exists():
        return 0
    total = 0
    for dp, _dns, fns in os.walk(root, followlinks=False):
        for fn in fns:
            fp = Path(dp) / fn
            try:
                if not fp.is_symlink():
                    total += fp.stat().st_size
            except OSError:
                continue
    return total


def _read_ram_bytes() -> dict[str, int]:
    info: dict[str, int] = {}
    p = Path("/proc/meminfo")
    if p.is_file():
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].endswith(":"):
                info[parts[0].rstrip(":")] = int(parts[1]) * 1024
    tot = info.get("MemTotal", 0)
    avail = info.get("MemAvailable", 0)
    return {"total": tot, "avail": avail, "used": max(0, tot - avail)}


def _sanitized_worker_env() -> dict[str, str]:
    """Strip credentials and cap nested native thread pools for worker subprocesses."""
    env = {k: v for k, v in os.environ.items() if k not in _SENSITIVE_ENV_VARS}
    env.update(_THREAD_CAP_ENV)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    return env


def _git_head_sha(repo_root: Path = REPO_ROOT) -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _git_src_tree_sha(commit_ref: str = "HEAD", repo_root: Path = REPO_ROOT) -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(repo_root), "rev-parse", f"{commit_ref}:src/ontograph"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def _make_src_tree_compat_checker(current_src_tree: str) -> Callable[[str], bool]:
    cache: dict[str, bool] = {}

    def _is_same_src(saved_commit: str) -> bool:
        if not current_src_tree or not saved_commit or saved_commit == "unknown":
            return False
        if saved_commit not in cache:
            cache[saved_commit] = _git_src_tree_sha(saved_commit) == current_src_tree
        return cache[saved_commit]

    return _is_same_src


def compute_run_config_hashes(
    *,
    dataset_revision: str,
    ontograph_commit_sha: str,
    eligibility_dir: Path,
) -> dict[str, str]:
    """Compute strict provenance & retrieval config fingerprints for checkpoint compatibility."""
    retrieval_cfg = {
        "profile": "default",
        "include_tests": False,
        "include_docs": False,
        "enable_semantic": False,
        "cochange_enabled": False,
        "include_reverse_edges": True,
        "deterministic_offline": True,
        "max_projection_nodes": MAX_PROJECTION_NODES,
        "max_projection_edges": MAX_PROJECTION_EDGES,
        "max_query_text_chars": MAX_QUERY_TEXT_CHARS,
        "policy_version": POLICY_VERSION,
        "ontology_schema_hash": ONTOLOGY_SCHEMA_HASH,
    }
    elig_mf = eligibility_dir / "eligibility_manifest.json"
    elig_sha = _sha256_file(elig_mf) if elig_mf.is_file() else ""
    return {
        "dataset_revision": dataset_revision,
        "ontograph_commit_sha": ontograph_commit_sha,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "feature_schema_digest": FEATURE_SCHEMA_DIGEST,
        "retrieval_config_hash": _sha256_json(retrieval_cfg),
        "eligibility_manifest_sha256": elig_sha,
    }


def is_config_compatible(
    saved: dict[str, Any],
    current: dict[str, str],
    *,
    compatible_commits: set[str] | None = None,
    compatible_commit_fn: Callable[[str], bool] | None = None,
) -> tuple[bool, list[str]]:
    """Verify a checkpoint/shard manifest matches the active dataset/code/feature config.

    Allows execution-only runner commit updates ONLY when explicitly permitted via
    `compatible_commits` or `compatible_commit_fn` (verified identical src/ontograph tree SHA)
    AND every numerical contract hash matches identically.
    """
    mismatches: list[str] = []
    for key, cur_val in current.items():
        old_val = str(saved.get(key, ""))
        if old_val != cur_val:
            if key == "ontograph_commit_sha" and old_val:
                if compatible_commits and old_val in compatible_commits:
                    continue
                if compatible_commit_fn is not None and compatible_commit_fn(old_val):
                    continue
            mismatches.append(f"{key}:saved={old_val[:16]}!=current={cur_val[:16]}")
    return (len(mismatches) == 0, mismatches)


def parse_sha256sums(path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            raise ValueError(f"Malformed SHA256SUMS line: {raw!r}")
        digest, fname = parts[0].strip(), parts[1].strip().lstrip("*")
        entries[fname] = digest
    return entries


def verify_dataset_and_eligibility(
    dataset_dir: Path,
    eligibility_dir: Path,
    *,
    allow_partial_hf: bool = True,
    require_splits: tuple[str, ...] = ("train", "validation"),
) -> dict[str, Any]:
    """Verify partial HF or full frozen dataset checksums and eligibility manifest integrity.

    Keeps `original_sha256sums_file_sha256` strictly separate from
    `uploaded_subset_manifest_sha256` so subset uploads reconcile honestly without faking hashes.
    """
    sha_path = dataset_dir / "SHA256SUMS"
    if not sha_path.is_file():
        raise FileNotFoundError(f"Missing SHA256SUMS in {dataset_dir}")
    orig_sha_file_digest = _sha256_file(sha_path)
    expected = parse_sha256sums(sha_path)

    verified_files: dict[str, str] = {}
    missing_files: list[str] = []
    mismatched_files: list[str] = []

    for fname, exp_digest in sorted(expected.items()):
        fpath = dataset_dir / fname
        if not fpath.is_file():
            missing_files.append(fname)
            continue
        act_digest = _sha256_file(fpath)
        if act_digest != exp_digest:
            mismatched_files.append(f"{fname}:expected={exp_digest[:12]}:actual={act_digest[:12]}")
        else:
            verified_files[fname] = act_digest

    if mismatched_files:
        raise ValueError(f"Dataset checksum mismatch detected: {mismatched_files}")

    unexpected_missing = [
        f for f in missing_files if not (allow_partial_hf and f in _ALLOWED_MISSING_SUBSET_FILES)
    ]
    if unexpected_missing:
        raise FileNotFoundError(f"Unexpected missing dataset files: {unexpected_missing}")

    # Distinct provenance hash strictly covering the actually present uploaded subset files.
    subset_manifest_sha = _sha256_json(verified_files)

    # Verify eligibility artifacts (never regenerate when test.parquet is absent!).
    elig_mf_path = eligibility_dir / "eligibility_manifest.json"
    elig_cases_path = eligibility_dir / "eligible_cases.jsonl"
    elig_excl_path = eligibility_dir / "eligibility_exclusions.jsonl"
    for req_p in (elig_mf_path, elig_cases_path, elig_excl_path):
        if not req_p.is_file():
            raise FileNotFoundError(
                f"Missing eligibility artifact {req_p}. Stage the uploaded HF eligibility "
                "files directly; do not attempt regeneration without test.parquet."
            )
    elig_mf = json.loads(elig_mf_path.read_text(encoding="utf-8"))
    if str(elig_mf.get("source_sha256sums_file_sha256")) != orig_sha_file_digest:
        raise ValueError(
            "Eligibility manifest source_sha256sums_file_sha256 does not match SHA256SUMS: "
            f"{elig_mf.get('source_sha256sums_file_sha256')} != {orig_sha_file_digest}"
        )
    overlaps = elig_mf.get("post_quarantine_owner_overlaps") or {}
    if any(int(overlaps.get(k, -1)) != 0 for k in (
        "eligible_val_vs_eligible_train",
        "eligible_test_vs_eligible_train",
        "eligible_val_vs_eligible_test",
    )):
        raise ValueError(f"Eligibility owner isolation violated: {overlaps}")

    # Load instance_ids only (tiny memory) from required Parquet splits and reconcile membership.
    elig_rows = [
        json.loads(ln)
        for ln in elig_cases_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    excl_rows = [
        json.loads(ln)
        for ln in elig_excl_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    elig_ids_all = [str(r["instance_id"]) for r in elig_rows]
    excl_ids_all = [str(r["instance_id"]) for r in excl_rows]
    if len(elig_ids_all) != len(set(elig_ids_all)):
        raise ValueError("Duplicate instance_id in eligible_cases.jsonl")
    if len(excl_ids_all) != len(set(excl_ids_all)):
        raise ValueError("Duplicate instance_id in eligibility_exclusions.jsonl")
    if set(elig_ids_all) & set(excl_ids_all):
        raise ValueError("Overlap between eligible_cases.jsonl and eligibility_exclusions.jsonl")

    split_reconciliation: dict[str, Any] = {}
    if require_splits:
        import pyarrow.parquet as pq  # type: ignore[import-untyped]

    for split in require_splits:
        pq_path = dataset_dir / f"{split}.parquet"
        if not pq_path.is_file():
            raise FileNotFoundError(f"Required split Parquet missing: {pq_path}")
        id_col = pq.read_table(pq_path, columns=["instance_id"])["instance_id"].to_pylist()
        pq_ids = {str(x) for x in id_col}
        elig_split_ids = {str(r["instance_id"]) for r in elig_rows if r["split"] == split}
        excl_split_ids = {str(r["instance_id"]) for r in excl_rows if r["split"] == split}
        if not elig_split_ids.issubset(pq_ids):
            missing_mem = sorted(elig_split_ids - pq_ids)[:5]
            raise ValueError(f"{split} eligible IDs absent from {pq_path.name}: {missing_mem}")
        if not excl_split_ids.issubset(pq_ids):
            missing_ex = sorted(excl_split_ids - pq_ids)[:5]
            raise ValueError(f"{split} excluded IDs absent from {pq_path.name}: {missing_ex}")
        exp_split = elig_mf.get("by_split", {}).get(split, {})
        if len(pq_ids) != int(exp_split.get("source", len(pq_ids))):
            raise ValueError(
                f"{split} row count mismatch: parquet={len(pq_ids)} "
                f"vs manifest={exp_split.get('source')}"
            )
        if len(elig_split_ids) != int(exp_split.get("eligible", len(elig_split_ids))):
            raise ValueError(
                f"{split} eligible count mismatch: jsonl={len(elig_split_ids)} "
                f"vs manifest={exp_split.get('eligible')}"
            )
        split_reconciliation[split] = {
            "parquet_rows": len(pq_ids),
            "eligible_rows": len(elig_split_ids),
            "excluded_or_quarantined_rows": len(excl_split_ids),
        }

    return {
        "verified_at_utc": datetime.now(tz=UTC).isoformat(),
        "dataset_dir": str(dataset_dir),
        "eligibility_dir": str(eligibility_dir),
        "original_sha256sums_file_sha256": orig_sha_file_digest,
        "uploaded_subset_manifest_sha256": subset_manifest_sha,
        "eligibility_manifest_sha256": _sha256_file(elig_mf_path),
        "verified_file_count": len(verified_files),
        "verified_files": verified_files,
        "absent_optional_subset_files": sorted(missing_files),
        "split_reconciliation": split_reconciliation,
        "post_quarantine_owner_overlaps": overlaps,
        "is_partial_hf_subset": len(missing_files) > 0,
    }


def classify_failure(status: str, error_text: str) -> tuple[str, bool]:
    """Return `(failure_class, retryable)` for structured error reporting."""
    low = error_text.lower()
    if status == "watchdog_timeout":
        return "watchdog_timeout", False
    if status == "determinism_failed":
        return "determinism_failure", False
    if status == "validation_failed":
        return "graph_integrity_failure", False
    if is_stale_git_lock_error(error_text):
        return "stale_git_lock", True
    if "rate limit" in low or "http 429" in low or "too many requests" in low or "secondary" in low:
        return "github_rate_limit", True
    if "could not find remote ref" in low or "not our ref" in low or "head mismatch" in low:
        return "commit_unavailable", False
    if "repository not found" in low or "does not appear to be a git repository" in low:
        return "repository_unavailable", False
    if is_connectivity_error(error_text):
        return "network_timeout", True
    if "disk safeguard" in low or "no space left" in low or "memory" in low or "oom" in low:
        return "resource_exhaustion", True
    if (
        "parse" in low
        or "syntaxerror" in low
        or "unicodedecodeerror" in low
        or "unicodeencodeerror" in low
        or "surrogates not allowed" in low
    ):
        return "parsing_failure", False
    if "keyerror" in low or "invalid_input" in low or "not eligible" in low:
        return "invalid_dataset_field", False
    return "processing_failed", False


@contextmanager
def acquire_split_lock(checkpoints_dir: Path, split: str) -> Iterator[None]:
    """Prevent two concurrent notebook sessions from writing to the same split output dir."""
    checkpoints_dir.mkdir(parents=True, exist_ok=True)
    lock_path = checkpoints_dir / f"{split}.lock"
    fh = lock_path.open("a+b")
    try:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError(
                f"Another active session holds the lock on {lock_path}. "
                "Stop the other session before resuming."
            ) from exc
        fh.seek(0)
        fh.truncate()
        fh.write(f"pid={os.getpid()} started={datetime.now(tz=UTC).isoformat()}\n".encode())
        fh.flush()
        yield
    finally:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            fh.close()


def verify_shard(manifest_path: Path) -> dict[str, Any]:
    """Verify a completed shard tarball SHA-256 and safe pickle-free member names."""
    mf = json.loads(manifest_path.read_text(encoding="utf-8"))
    tar_path = manifest_path.parent / str(mf["shard_file"])
    if not tar_path.is_file():
        return {"valid": False, "error": f"missing_tar:{tar_path.name}"}
    actual_sha = _sha256_file(tar_path)
    if actual_sha != str(mf["shard_sha256"]):
        return {"valid": False, "error": f"sha256_mismatch:{actual_sha[:12]}"}
    try:
        with tarfile.open(tar_path, "r:gz") as tf:
            members = tf.getnames()
    except (tarfile.TarError, OSError) as exc:
        return {"valid": False, "error": f"tar_corrupt:{exc}"}
    for mname in members:
        if mname.startswith("/") or ".." in Path(mname).parts:
            return {"valid": False, "error": f"unsafe_member:{mname}"}
        if mname.endswith((".pkl", ".pickle")):
            return {"valid": False, "error": f"pickle_member_forbidden:{mname}"}
    return {
        "valid": True,
        "shard_file": tar_path.name,
        "sha256": actual_sha,
        "member_count": len(members),
        "succeeded_count": len(mf.get("succeeded_ids", [])),
    }


def _quarantine_corrupt_shard(
    manifest_path: Path, quarantine_dir: Path, reason: str
) -> dict[str, str]:
    quarantine_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(tz=UTC).strftime("%Y%m%dT%H%M%SZ")
    moved_mf = quarantine_dir / f"{ts}_{manifest_path.name}"
    shutil.move(str(manifest_path), str(moved_mf))
    stem = manifest_path.name.removesuffix(".manifest.json")
    tar_path = manifest_path.parent / f"{stem}.tar.gz"
    if tar_path.is_file():
        shutil.move(str(tar_path), str(quarantine_dir / f"{ts}_{tar_path.name}"))
    return {"manifest": manifest_path.name, "quarantined_to": str(moved_mf), "reason": reason}


def load_verified_checkpoints(
    *,
    shards_dir: Path,
    quarantine_dir: Path,
    current_config: dict[str, str],
    compatible_commits: set[str] | None = None,
    compatible_commit_fn: Callable[[str], bool] | None = None,
) -> tuple[set[str], dict[str, dict[str, Any]], int, list[dict[str, str]]]:
    """Verify shards, quarantine corrupt ones, reject incompatible configs, and restore IDs."""
    completed: set[str] = set()
    failures: dict[str, dict[str, Any]] = {}
    quarantined: list[dict[str, str]] = []
    next_idx = 0

    if not shards_dir.is_dir():
        return completed, failures, 0, quarantined

    for mf_path in sorted(shards_dir.glob("shard_*.manifest.json")):
        try:
            mf = json.loads(mf_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            quarantined.append(
                _quarantine_corrupt_shard(mf_path, quarantine_dir, f"bad_json:{exc}")
            )
            continue

        cfg_saved = mf.get("config_hashes")
        if isinstance(cfg_saved, dict):
            ok_cfg, mismatches = is_config_compatible(
                cfg_saved,
                current_config,
                compatible_commits=compatible_commits,
                compatible_commit_fn=compatible_commit_fn,
            )
            if not ok_cfg:
                raise RuntimeError(
                    f"Incompatible checkpoint detected in {mf_path.name}: {mismatches}. "
                    "Use a fresh --out-dir or match the pinned dataset/code revision."
                )
        else:
            raise RuntimeError(
                f"Checkpoint {mf_path.name} lacks config_hashes provenance metadata; "
                "refusing unsafe resume."
            )

        ver = verify_shard(mf_path)
        if not ver["valid"]:
            quarantined.append(
                _quarantine_corrupt_shard(mf_path, quarantine_dir, str(ver.get("error")))
            )
            continue

        for iid in mf.get("succeeded_ids", []):
            completed.add(str(iid))
        for frec in mf.get("failed_records", []):
            fid = str(frec.get("instance_id", ""))
            if fid and fid not in completed:
                failures[fid] = dict(frec)
        idx_val = int(mf.get("shard_index", -1))
        if idx_val >= next_idx:
            next_idx = idx_val + 1

    # Remove any failure later recovered by a newer verified shard.
    for iid in list(failures):
        if iid in completed:
            del failures[iid]
    return completed, failures, next_idx, quarantined


def _run_case_subprocess(
    *,
    instance_id: str,
    dataset_dir: Path,
    eligibility_dir: Path,
    work_root: Path,
    repo_dir: Path,
    cache_dir: Path,
    watchdog_timeout_s: float,
    force: bool,
    row_json: Path | None = None,
    elig_json: Path | None = None,
) -> dict[str, Any]:
    """Run one case inside a sanitized, thread-capped subprocess with a hard watchdog."""
    cmd = [
        sys.executable,
        str(Path(__file__).resolve().parent / "prepare_phase03_graphs.py"),
        "--instance-id",
        instance_id,
        "--dataset-dir",
        str(dataset_dir),
        "--eligibility-dir",
        str(eligibility_dir),
        "--work-root",
        str(work_root),
        "--repo-dir-override",
        str(repo_dir),
        "--cache-dir-override",
        str(cache_dir),
        "--reuse-repo-dir",
    ]
    if row_json is not None:
        cmd.extend(["--row-json", str(row_json)])
    if elig_json is not None:
        cmd.extend(["--elig-json", str(elig_json)])
    if force:
        cmd.append("--force")

    t0 = time.perf_counter()
    proc = subprocess.Popen(
        cmd,
        env=_sanitized_worker_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=watchdog_timeout_s)
    except subprocess.TimeoutExpired:
        with suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        fcls, retryable = classify_failure("watchdog_timeout", "timeout")
        return {
            "instance_id": instance_id,
            "status": "watchdog_timeout",
            "failure_class": fcls,
            "retryable": retryable,
            "error": f"hard_watchdog_timeout_{watchdog_timeout_s}s",
            "worker_elapsed_ms": dt_ms,
        }

    dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    if proc.returncode != 0:
        err_tail = (stderr or stdout or "")[-2000:].strip()
        fcls, retryable = classify_failure("processing_failed", err_tail)
        return {
            "instance_id": instance_id,
            "status": "processing_failed",
            "failure_class": fcls,
            "retryable": retryable,
            "retry_after_s": extract_retry_after_from_text(err_tail),
            "error": f"exit={proc.returncode}:{err_tail}",
            "worker_elapsed_ms": dt_ms,
        }

    try:
        meta = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return {
            "instance_id": instance_id,
            "status": "processing_failed",
            "failure_class": "processing_failed",
            "retryable": False,
            "error": f"invalid_json_stdout:{exc}",
            "worker_elapsed_ms": dt_ms,
        }

    val = meta.get("validation") or {}
    det = meta.get("determinism") or {}
    if not val.get("valid"):
        errs = str(val.get("errors", []))
        return {
            "instance_id": instance_id,
            "status": "validation_failed",
            "failure_class": "graph_integrity_failure",
            "retryable": False,
            "error": errs,
            "canonical_repo": meta.get("canonical_repo", ""),
            "base_commit": meta.get("base_commit", ""),
            "worker_elapsed_ms": dt_ms,
        }
    if not det.get("identical"):
        return {
            "instance_id": instance_id,
            "status": "determinism_failed",
            "failure_class": "determinism_failure",
            "retryable": False,
            "error": "determinism_sha256_mismatch",
            "canonical_repo": meta.get("canonical_repo", ""),
            "base_commit": meta.get("base_commit", ""),
            "worker_elapsed_ms": dt_ms,
        }

    gt = meta["ground_truth_post_hoc"]
    return {
        "instance_id": instance_id,
        "status": "ok",
        "canonical_repo": meta.get("canonical_repo", ""),
        "base_commit": meta.get("base_commit", ""),
        "worker_elapsed_ms": dt_ms,
        "query_compacted": bool((meta.get("query_compaction") or {}).get("was_compacted")),
        "gold_in_pool": int(gt["gold_in_candidate_pool"]),
        "gold_in_projection": int(gt["gold_in_graph_projection"]),
        "gold_file_count": int(gt["gold_file_count"]),
        "num_nodes": int(val["num_nodes"]),
        "num_edges": int(val["num_edges"]),
        "numerical_sha256": str(det["run1_numerical_sha256"]),
        "vm_hwm_bytes": int((meta.get("resources") or {}).get("vm_hwm_bytes", 0)),
        "serialized_bytes": int((meta.get("resources") or {}).get("serialized_case_bytes", 0)),
    }


def _process_repo_group(payload: dict[str, Any]) -> dict[str, Any]:
    """Process pending cases of ONE canonical_repo sequentially (isolated cache/checkout)."""
    repo_slug = str(payload["repo_slug"])
    safe_slug = repo_slug.replace("/", "__")
    work_root = Path(payload["work_root"])
    repo_dir = work_root / "repos" / safe_slug
    cache_dir = work_root / "caches" / safe_slug
    tmp_rows_dir = work_root / "tmp_rows"
    tmp_rows_dir.mkdir(parents=True, exist_ok=True)
    stop_file_str = payload.get("stop_file")
    stop_file = Path(stop_file_str) if stop_file_str else None
    results: list[dict[str, Any]] = []
    peak_rc = 0
    t_repo = time.perf_counter()
    rows_map: dict[str, dict[str, Any]] = payload.get("rows_map") or {}
    cases_list: list[dict[str, Any]] = list(payload["cases"])
    stopped_early = False
    processed = 0

    try:
        for rec in cases_list:
            if stop_file is not None and stop_file.exists():
                stopped_early = True
                break
            iid = str(rec["instance_id"])
            rj: Path | None = None
            ej: Path | None = None
            try:
                if iid in rows_map:
                    rj = tmp_rows_dir / f"{iid}.row.json"
                    rj.write_text(json.dumps(rows_map[iid]), encoding="utf-8")
                ej = tmp_rows_dir / f"{iid}.elig.json"
                ej.write_text(json.dumps(rec), encoding="utf-8")
                res = _run_case_subprocess(
                    instance_id=iid,
                    dataset_dir=Path(payload["dataset_dir"]),
                    eligibility_dir=Path(payload["eligibility_dir"]),
                    work_root=work_root,
                    repo_dir=repo_dir,
                    cache_dir=cache_dir,
                    watchdog_timeout_s=float(payload["watchdog_timeout_s"]),
                    force=bool(payload["force"]),
                    row_json=rj,
                    elig_json=ej,
                )
            finally:
                if rj is not None:
                    rj.unlink(missing_ok=True)
                if ej is not None:
                    ej.unlink(missing_ok=True)
            processed += 1
            res["split"] = str(payload["split"])
            results.append(res)
            cur_rc = _dir_size_bytes(repo_dir) + _dir_size_bytes(cache_dir)
            peak_rc = max(peak_rc, cur_rc)
            # Stop immediately inside this repo group on connectivity failure so we don't rack up
            # dozens of outage errors against one repo before the controller probes GitHub.
            if res["status"] != "ok" and is_connectivity_error(str(res.get("error", ""))):
                if processed < len(cases_list):
                    stopped_early = True
                break
    finally:
        if not bool(payload.get("keep_repos", False)) and not stopped_early:
            if repo_dir.exists():
                shutil.rmtree(repo_dir, ignore_errors=True)
            if cache_dir.exists():
                shutil.rmtree(cache_dir, ignore_errors=True)

    return {
        "repo_slug": repo_slug,
        "results": results,
        "peak_repo_cache_bytes": peak_rc,
        "repo_elapsed_s": round(time.perf_counter() - t_repo, 3),
        "stopped_early": stopped_early,
        "remaining_cases": max(0, len(cases_list) - processed),
    }


def _write_durable_shard(
    *,
    work_root: Path,
    shards_dir: Path,
    split: str,
    shard_index: int,
    config_hashes: dict[str, str],
    batch_results: list[dict[str, Any]],
    peak_repo_cache_bytes: int,
    peak_sys_ram_bytes: int,
    batch_elapsed_s: float,
) -> Path:
    """Build tar.gz locally, verify checksum/members, then copy atomically to persistent storage."""
    staging = work_root / "staging"
    staging.mkdir(parents=True, exist_ok=True)
    shards_dir.mkdir(parents=True, exist_ok=True)

    stem = f"shard_{split}_{shard_index:04d}"
    local_tar = staging / f"{stem}.tar.gz"
    local_mf = staging / f"{stem}.manifest.json"
    final_tar = shards_dir / f"{stem}.tar.gz"
    final_mf = shards_dir / f"{stem}.manifest.json"
    tmp_dest_tar = shards_dir / f".{stem}.tar.gz.tmp"
    tmp_dest_mf = shards_dir / f".{stem}.manifest.json.tmp"

    succeeded = [r for r in batch_results if r["status"] == "ok"]
    failed = [r for r in batch_results if r["status"] != "ok"]

    with tarfile.open(local_tar, "w:gz") as tf:
        for rec in succeeded:
            iid = rec["instance_id"]
            cdir = work_root / "graphs" / iid
            if cdir.is_dir():
                for fp in sorted(cdir.iterdir()):
                    if fp.is_file():
                        tf.add(fp, arcname=f"{iid}/{fp.name}")

    shard_sha = _sha256_file(local_tar)
    manifest = {
        "shard_version": "phase03c-shard-v2",
        "split": split,
        "shard_index": shard_index,
        "shard_file": final_tar.name,
        "shard_sha256": shard_sha,
        "shard_size_bytes": local_tar.stat().st_size,
        "created_at_utc": datetime.now(tz=UTC).isoformat(),
        "config_hashes": config_hashes,
        "total_cases": len(batch_results),
        "succeeded_count": len(succeeded),
        "failed_count": len(failed),
        "succeeded_ids": [r["instance_id"] for r in succeeded],
        "failed_records": failed,
        "batch_elapsed_s": round(batch_elapsed_s, 3),
        "peak_repo_plus_cache_bytes": peak_repo_cache_bytes,
        "peak_system_ram_used_bytes": peak_sys_ram_bytes,
    }
    local_mf.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # Verify locally BEFORE touching persistent storage.
    loc_ver = verify_shard(local_mf)
    if not loc_ver["valid"]:
        raise RuntimeError(f"Local staged shard failed verification: {loc_ver}")

    # Atomic copy + fsync + destination checksum re-check (safe on power loss & FUSE).
    with local_tar.open("rb") as src_fh, tmp_dest_tar.open("wb") as dst_fh:
        shutil.copyfileobj(src_fh, dst_fh, length=1024 * 1024)
        dst_fh.flush()
        os.fsync(dst_fh.fileno())
    os.replace(tmp_dest_tar, final_tar)
    if _sha256_file(final_tar) != shard_sha:
        raise RuntimeError(f"Persistent shard copy checksum mismatch: {final_tar}")
    with local_mf.open("rb") as src_fh, tmp_dest_mf.open("wb") as dst_fh:
        shutil.copyfileobj(src_fh, dst_fh)
        dst_fh.flush()
        os.fsync(dst_fh.fileno())
    os.replace(tmp_dest_mf, final_mf)

    # Clean local staging & per-case graph dirs only after durable destination verification.
    local_tar.unlink(missing_ok=True)
    local_mf.unlink(missing_ok=True)
    for rec in succeeded:
        cdir = work_root / "graphs" / rec["instance_id"]
        if cdir.exists():
            shutil.rmtree(cdir, ignore_errors=True)
    return final_mf


def recover_unflushed_graphs(
    *,
    work_root: Path,
    shards_dir: Path,
    split: str,
    config_hashes: dict[str, str],
    completed_ids: set[str],
    next_shard_idx: int,
    eligible_ids: set[str],
    require_seal_marker: bool = True,
) -> tuple[list[str], int]:
    """Recover verified unflushed graph dirs after crash/power-loss and drop incomplete tmps."""
    graphs_dir = work_root / "graphs"
    if not graphs_dir.is_dir():
        return [], next_shard_idx
    from prepare_phase03_graphs import validate_serialized_case

    recovered_recs: list[dict[str, Any]] = []
    for entry in sorted(graphs_dir.iterdir()):
        if not entry.is_dir():
            continue
        name = entry.name
        if name.startswith(".") or ".tmp." in name:
            shutil.rmtree(entry, ignore_errors=True)
            continue
        if name in completed_ids:
            # Already durably stored in a verified shard; prevent duplicate and reclaim space.
            shutil.rmtree(entry, ignore_errors=True)
            continue
        if name not in eligible_ids:
            continue
        md_p = entry / "metadata.json"
        seal_p = entry / ".complete.json"
        if not md_p.is_file() or (require_seal_marker and not seal_p.is_file()):
            # Incomplete write from crash before completion marker; reject cleanly.
            shutil.rmtree(entry, ignore_errors=True)
            continue
        try:
            md = json.loads(md_p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            shutil.rmtree(entry, ignore_errors=True)
            continue
        if str(md.get("split")) != split:
            continue
        val = validate_serialized_case(entry)
        det = md.get("determinism") or {}
        if not val.get("valid") or not det.get("identical"):
            shutil.rmtree(entry, ignore_errors=True)
            continue
        gt = md["ground_truth_post_hoc"]
        recovered_recs.append(
            {
                "instance_id": name,
                "split": split,
                "status": "ok",
                "recovered_after_crash": True,
                "canonical_repo": str(md.get("canonical_repo", "")),
                "base_commit": str(md.get("base_commit", "")),
                "worker_elapsed_ms": 0.0,
                "query_compacted": bool((md.get("query_compaction") or {}).get("was_compacted")),
                "gold_in_pool": int(gt["gold_in_candidate_pool"]),
                "gold_in_projection": int(gt["gold_in_graph_projection"]),
                "gold_file_count": int(gt["gold_file_count"]),
                "num_nodes": int(val["num_nodes"]),
                "num_edges": int(val["num_edges"]),
                "numerical_sha256": str(det["run1_numerical_sha256"]),
                "vm_hwm_bytes": int((md.get("resources") or {}).get("vm_hwm_bytes", 0)),
                "serialized_bytes": int(
                    (md.get("resources") or {}).get("serialized_case_bytes", 0)
                ),
            }
        )
    if not recovered_recs:
        return [], next_shard_idx
    _write_durable_shard(
        work_root=work_root,
        shards_dir=shards_dir,
        split=split,
        shard_index=next_shard_idx,
        config_hashes=config_hashes,
        batch_results=recovered_recs,
        peak_repo_cache_bytes=0,
        peak_sys_ram_bytes=_read_ram_bytes()["used"],
        batch_elapsed_s=0.0,
    )
    return [r["instance_id"] for r in recovered_recs], next_shard_idx + 1


def select_adaptive_workers(requested: int) -> int:
    """Choose safe worker count using up to all logical CPU threads within RAM budget."""
    if requested > 0:
        return requested
    cpus = os.cpu_count() or 1
    avail_gb = _read_ram_bytes()["avail"] / (1024**3)
    by_ram = max(1, int(avail_gb // 1.5))
    return max(1, min(cpus, by_ram))


def _update_checkpoint_files(
    *,
    out_dir: Path,
    split: str,
    config_hashes: dict[str, str],
    eligible_total: int,
    completed_ids: set[str],
    failures: dict[str, dict[str, Any]],
    latest_checkpoint: str,
    quarantined: list[dict[str, str]],
    telemetry: dict[str, Any] | None = None,
) -> None:
    ckpt_dir = out_dir / "checkpoints"
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    state: dict[str, Any] = {
        "updated_at_utc": datetime.now(tz=UTC).isoformat(),
        "split": split,
        "config_hashes": config_hashes,
        "eligible_total": eligible_total,
        "completed_count": len(completed_ids),
        "failed_count": len(failures),
        "remaining_count": max(0, eligible_total - len(completed_ids) - len(failures)),
        "latest_checkpoint": latest_checkpoint,
        "quarantined_shards": quarantined,
    }
    if telemetry:
        state["telemetry"] = telemetry
    atomic_write_json(ckpt_dir / f"{split}_state.json", state)

    tmp_fl = ckpt_dir / f".{split}_failures.jsonl.tmp.{os.getpid()}"
    with tmp_fl.open("w", encoding="utf-8") as fh:
        for fid in sorted(failures):
            fh.write(json.dumps(failures[fid], sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_fl, ckpt_dir / f"{split}_failures.jsonl")


def main() -> None:
    parser = argparse.ArgumentParser(description="Production Phase 3C repo-grouped batch runner.")
    parser.add_argument("--split", required=True, choices=("train", "validation", "test"))
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    parser.add_argument("--eligibility-dir", type=Path, default=DEFAULT_ELIGIBILITY_DIR)
    parser.add_argument("--work-root", type=Path, default=DEFAULT_WORK_ROOT)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--dataset-revision", default=DEFAULT_HF_REVISION)
    parser.add_argument("--ontograph-commit", default="")
    parser.add_argument("--batch-size", type=int, default=250)
    parser.add_argument(
        "--flush-every", type=int, default=20, help="Durable shard flush count (default 20)."
    )
    parser.add_argument(
        "--flush-interval-s",
        type=float,
        default=60.0,
        help="Durable shard flush timer in seconds (default 60s).",
    )
    parser.add_argument("--initial-workers", type=int, default=3)
    parser.add_argument("--min-workers", type=int, default=2)
    parser.add_argument("--max-workers", type=int, default=3, help="0 = adaptive safe count.")
    parser.add_argument(
        "--max-heavy-repos",
        type=int,
        default=1,
        help="Max concurrent heavy monorepos (default 1 to prevent swap/thermal spikes).",
    )
    parser.add_argument(
        "--fixed-workers",
        action="store_true",
        help="Disable adaptive scaling (useful for reproducible benchmarks).",
    )
    parser.add_argument(
        "--allow-compatible-src-tree",
        action="store_true",
        default=True,
        help="Accept older shards iff all hashes match and src/ontograph tree SHA is identical.",
    )
    parser.add_argument(
        "--strict-commit-sha",
        action="store_true",
        help="Require exact ontograph_commit_sha match on checkpoints.",
    )
    parser.add_argument(
        "--recover-unsealed",
        action="store_true",
        help="Also recover validated unflushed graph dirs lacking .complete.json (one-time).",
    )
    parser.add_argument(
        "--max-cases", type=int, default=0, help="Max PENDING cases to process this session."
    )
    parser.add_argument("--pilot-only", action="store_true")
    parser.add_argument("--smoke-5", action="store_true")
    parser.add_argument("--retry-failed", action="store_true", help="Retry retryable failures.")
    parser.add_argument("--retry-all-failed", action="store_true")
    parser.add_argument("--watchdog-timeout-s", type=float, default=300.0)
    parser.add_argument("--min-free-disk-gb", type=float, default=10.0)
    parser.add_argument("--min-avail-ram-gb", type=float, default=2.0)
    parser.add_argument("--keep-repos", action="store_true")
    parser.add_argument("--allow-partial-hf", action="store_true", default=True)
    parser.add_argument("--strict-full-dataset", action="store_true")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()

    if not (1 <= args.batch_size <= 1000):
        raise ValueError("--batch-size must be between 1 and 1000")
    flush_size = args.flush_every if args.flush_every > 0 else args.batch_size
    allow_partial = not args.strict_full_dataset

    # 1. Verify dataset checksums & uploaded eligibility manifest integrity.
    verification = verify_dataset_and_eligibility(
        args.dataset_dir,
        args.eligibility_dir,
        allow_partial_hf=allow_partial,
        require_splits=(args.split,),
    )
    manifests_dir = args.out_dir / "manifests"
    manifests_dir.mkdir(parents=True, exist_ok=True)
    (manifests_dir / f"dataset_verification_{args.split}.json").write_text(
        json.dumps(verification, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    if args.verify_only:
        print(json.dumps(verification, indent=2, sort_keys=True))
        return

    commit_sha = args.ontograph_commit.strip() or _git_head_sha()
    config_hashes = compute_run_config_hashes(
        dataset_revision=args.dataset_revision,
        ontograph_commit_sha=commit_sha,
        eligibility_dir=args.eligibility_dir,
    )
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

    # 2. Load eligible split cases deterministically.
    elig_path = args.eligibility_dir / "eligible_cases.jsonl"
    elig_rows = [
        json.loads(line)
        for line in elig_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    cases = [r for r in elig_rows if r["split"] == args.split]
    if args.pilot_only:
        cases = [r for r in cases if r["in_pilot_100"]]
    cases.sort(key=lambda r: (r["canonical_repo"], r["base_commit"], r["instance_id"]))

    shards_dir = args.out_dir / "shards" / args.split
    ckpt_dir = args.out_dir / "checkpoints"
    quarantine_dir = ckpt_dir / "quarantine"
    logs_path = args.out_dir / "logs" / f"{args.split}_progress.jsonl"
    logs_path.parent.mkdir(parents=True, exist_ok=True)
    reports_dir = args.out_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    args.work_root.mkdir(parents=True, exist_ok=True)

    with acquire_split_lock(ckpt_dir, args.split):
        src_tree_sha = _git_src_tree_sha(commit_sha)
        compat_fn = (
            None
            if args.strict_commit_sha
            else _make_src_tree_compat_checker(src_tree_sha)
        )
        completed_ids, prev_failures, next_shard_idx, quarantined = load_verified_checkpoints(
            shards_dir=shards_dir,
            quarantine_dir=quarantine_dir,
            current_config=config_hashes,
            compatible_commit_fn=compat_fn,
        )
        if quarantined:
            print(f"Quarantined {len(quarantined)} corrupt shard(s): {quarantined}", flush=True)

        # Recover any verified unflushed graphs left behind by crash/power loss (drops .tmp.*).
        elig_id_set = {str(r["instance_id"]) for r in cases}
        crash_recovered, next_shard_idx = recover_unflushed_graphs(
            work_root=args.work_root,
            shards_dir=shards_dir,
            split=args.split,
            config_hashes=config_hashes,
            completed_ids=completed_ids,
            next_shard_idx=next_shard_idx,
            eligible_ids=elig_id_set,
            require_seal_marker=not args.recover_unsealed,
        )
        if crash_recovered:
            completed_ids.update(crash_recovered)
            for rid in crash_recovered:
                prev_failures.pop(rid, None)
            print(
                f"Recovered {len(crash_recovered)} unflushed verified graph(s) into shard "
                f"index {next_shard_idx - 1}",
                flush=True,
            )

        # Build pending pool AFTER excluding completed IDs (and permanent failures unless retried).
        pending_pool: list[dict[str, Any]] = []
        skipped_perm_failed = 0
        for rec in cases:
            iid = str(rec["instance_id"])
            if iid in completed_ids:
                continue
            frec = prev_failures.get(iid)
            if frec is not None and not args.retry_all_failed:
                is_ret = bool(
                    frec.get("retryable")
                    or frec.get("failure_class") in _RETRYABLE_CLASSES
                    or is_stale_git_lock_error(str(frec.get("error", "")))
                    or is_connectivity_error(str(frec.get("error", "")))
                )
                if not (args.retry_failed and is_ret):
                    skipped_perm_failed += 1
                    continue
            pending_pool.append(rec)

        # Session limits (--smoke-5 / --max-cases) apply strictly to PENDING cases!
        if args.smoke_5:
            pending = pending_pool[:5]
        elif args.max_cases > 0:
            pending = pending_pool[: args.max_cases]
        else:
            pending = pending_pool

        repo_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for rec in pending:
            repo_groups[str(rec["canonical_repo"])].append(rec)

        pool_cap = select_adaptive_workers(args.max_workers)
        init_w = pool_cap if args.fixed_workers else min(pool_cap, max(1, args.initial_workers))
        min_w = pool_cap if args.fixed_workers else min(init_w, max(1, args.min_workers))
        ac = AdaptiveConcurrency(
            initial=init_w,
            min_workers=min_w,
            max_workers=pool_cap,
            fixed=args.fixed_workers,
        )
        cpu_sampler = CpuSampler()
        swap_sampler = SwapSampler()
        rolling = RollingThroughput(window_s=600.0)
        net_ctrl = NetworkController(state_path=ckpt_dir / "network_state.json")
        stop_file = ckpt_dir / f".{args.split}.stop"
        stop_file.unlink(missing_ok=True)
        flush_interval_s = max(10.0, float(args.flush_interval_s))
        print(
            f"split={args.split} eligible={len(cases)} completed={len(completed_ids)} "
            f"skipped_failed={skipped_perm_failed} pending_total={len(pending_pool)} "
            f"session_target={len(pending)} repos={len(repo_groups)} "
            f"workers={ac.current}..{pool_cap} fixed={args.fixed_workers} "
            f"flush_every={flush_size} flush_interval_s={flush_interval_s:.0f}",
            flush=True,
        )

        if not pending:
            _update_checkpoint_files(
                out_dir=args.out_dir,
                split=args.split,
                config_hashes=config_hashes,
                eligible_total=len(cases),
                completed_ids=completed_ids,
                failures=prev_failures,
                latest_checkpoint="no_pending_cases",
                quarantined=quarantined,
                telemetry={"network": net_ctrl.snapshot(), "recovery_count": len(crash_recovered)},
            )
            return

        min_free_bytes = int(args.min_free_disk_gb * (1024**3))
        min_ram_bytes = int(args.min_avail_ram_gb * (1024**3))
        t_wall = time.perf_counter()
        t_wall_mono = time.monotonic()
        batch_t0 = t_wall
        last_flush_mono = t_wall_mono
        last_flush_utc = ""
        cur_batch: list[dict[str, Any]] = []
        session_ok = 0
        session_fail = 0
        session_requeued = 0
        peak_rc = 0
        peak_sys_ram = _read_ram_bytes()["used"]
        latest_ckpt = "none"
        shards_written: list[str] = []
        failure_classes: Counter[str] = Counter()
        lock = threading.Lock()
        requeue_map: dict[str, int] = {}

        def _build_telemetry(
            *,
            ram_snap: dict[str, int],
            swap_pps: float,
            thermal: dict[str, Any],
            power: dict[str, Any],
            cpu_pct: float | None,
            cpm_sess: float,
            cpm_10m: float,
        ) -> dict[str, Any]:
            return {
                "workers_current": ac.current,
                "workers_min": ac.min_workers,
                "workers_max": ac.max_workers,
                "workers_ceiling": ac.ceiling,
                "workers_recovery_remaining_s": ac.recovery_remaining_s(),
                "workers_reason": ac.last_reason,
                "in_flight_repos": active_repos_snapshot(),
                "unflushed_sealed_graphs": count_unflushed_sealed(),
                "cpu_pct": cpu_pct,
                "cpu_temp_c": thermal["cpu_temp_c"],
                "throttle_events": thermal["throttle_events"],
                "ram_used_gb": round(ram_snap["used"] / (1024**3), 2),
                "ram_avail_gb": round(ram_snap["avail"] / (1024**3), 2),
                "swap_used_mb": round(ram_snap["swap_used"] / (1024**2), 1),
                "swap_pps": swap_pps,
                "power": power,
                "network": net_ctrl.snapshot(),
                "session_cpm": round(cpm_sess, 2),
                "rolling_10m_cpm": round(cpm_10m, 2),
                "last_flush_utc": last_flush_utc,
                "crash_recovered_on_start": len(crash_recovered),
                "session_requeued": session_requeued,
            }

        def _flush_if_ready(
            force_flush: bool = False, telemetry: dict[str, Any] | None = None
        ) -> None:
            nonlocal cur_batch, next_shard_idx, batch_t0, peak_rc, latest_ckpt
            nonlocal last_flush_mono, last_flush_utc
            if not cur_batch:
                return
            due_count = len(cur_batch) >= flush_size
            due_time = (time.monotonic() - last_flush_mono) >= flush_interval_s
            if not force_flush and not due_count and not due_time:
                return
            mf = _write_durable_shard(
                work_root=args.work_root,
                shards_dir=shards_dir,
                split=args.split,
                shard_index=next_shard_idx,
                config_hashes=config_hashes,
                batch_results=cur_batch,
                peak_repo_cache_bytes=peak_rc,
                peak_sys_ram_bytes=peak_sys_ram,
                batch_elapsed_s=time.perf_counter() - batch_t0,
            )
            shards_written.append(str(mf))
            latest_ckpt = mf.name
            next_shard_idx += 1
            cur_batch = []
            batch_t0 = time.perf_counter()
            last_flush_mono = time.monotonic()
            last_flush_utc = datetime.now(tz=UTC).isoformat()
            peak_rc = 0
            _update_checkpoint_files(
                out_dir=args.out_dir,
                split=args.split,
                config_hashes=config_hashes,
                eligible_total=len(cases),
                completed_ids=completed_ids,
                failures=prev_failures,
                latest_checkpoint=latest_ckpt,
                quarantined=quarantined,
                telemetry=telemetry,
            )

        # Pre-load ONLY the 21 required columns for pending IDs ONCE (skips pyarrow in workers!).
        from prepare_phase03_graphs import load_case_rows_batch

        pending_ids_set = {str(r["instance_id"]) for r in pending}
        t_preload = time.perf_counter()
        rows_by_id = load_case_rows_batch(
            args.dataset_dir, pending_ids_set, splits=(args.split,)
        )
        print(
            f"Preloaded {len(rows_by_id)} pending rows in "
            f"{(time.perf_counter() - t_preload)*1000:.1f} ms",
            flush=True,
        )

        # Install graceful pause handlers (cooperative stop_file halts intra-repo loops quickly).
        stop_event = threading.Event()

        def _handle_stop(_signum: int, _frame: Any) -> None:
            stop_event.set()
            with suppress(OSError):
                stop_file.write_text("signal\n", encoding="utf-8")

        signal.signal(signal.SIGTERM, _handle_stop)
        signal.signal(signal.SIGINT, _handle_stop)

        # Memory-aware repository scheduling: classify historically high-RSS (>=600 MB) and
        # known mega-monorepos as "heavy" so at most --max-heavy-repos run concurrently.
        heavy_known: set[str] = {
            "appsmithorg/appsmith",
            "appwrite/appwrite",
            "aws-amplify/amplify-cli",
            "builderio/builder",
            "calcom/cal.diy",
            "clerk/javascript",
            "copilotkit/copilotkit",
            "vercel/next.js",
            "supabase/supabase",
            "strapi/strapi",
            "grafana/grafana",
            "metabase/metabase",
            "n8n-io/n8n",
            "posthog/posthog",
            "getsentry/sentry",
            "directus/directus",
            "medusajs/medusa",
            "backstage/backstage",
            "twentyhq/twenty",
            "formbricks/formbricks",
            "langfuse/langfuse",
            "langgenius/dify",
            "toeverything/affine",
            "payloadcms/payload",
            "nocodb/nocodb",
            "hoppscotch/hoppscotch",
            "immich-app/immich",
            "excalidraw/excalidraw",
            "outline/outline",
            "penpot/penpot",
            "makeplane/plane",
            "zulip/zulip",
            "mastodon/mastodon",
            "mattermost/mattermost",
            "rocketchat/rocket.chat",
            "kubernetes/kubernetes",
            "cockroachdb/cockroach",
            "clickhouse/clickhouse",
            "microsoft/vscode",
            "angular/angular",
            "mui/material-ui",
            "ant-design/ant-design",
            "storybookjs/storybook",
            "nrwl/nx",
            "elastic/elasticsearch",
            "elastic/kibana",
        }
        if logs_path.is_file():
            for raw_ln in logs_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if '"vm_hwm_bytes"' not in raw_ln:
                    continue
                with suppress(json.JSONDecodeError, ValueError):
                    obj = json.loads(raw_ln)
                    if int(obj.get("vm_hwm_bytes", 0)) >= 600 * 1024 * 1024:
                        rs = str(obj.get("canonical_repo", "")).lower()
                        if rs:
                            heavy_known.add(rs)

        def _is_heavy_repo(slug: str, n_cases: int) -> bool:
            return slug.lower() in heavy_known or n_cases >= 24

        heavy_slugs = sorted(
            [s for s in repo_groups if _is_heavy_repo(s, len(repo_groups[s]))],
            key=lambda s: (-len(repo_groups[s]), s),
        )
        std_slugs = sorted(
            [s for s in repo_groups if not _is_heavy_repo(s, len(repo_groups[s]))],
            key=lambda s: (-len(repo_groups[s]), s),
        )
        # Interleave 1 heavy repo per 2 standard repos so workers pair heavy + light cleanly.
        ordered_slugs: list[str] = []
        hi = si = 0
        while hi < len(heavy_slugs) or si < len(std_slugs):
            if hi < len(heavy_slugs):
                ordered_slugs.append(heavy_slugs[hi])
                hi += 1
            for _ in range(2):
                if si < len(std_slugs):
                    ordered_slugs.append(std_slugs[si])
                    si += 1
        max_heavy_in_flight = max(1, int(args.max_heavy_repos))
        print(
            f"Memory-aware schedule: heavy_repos={len(heavy_slugs)} "
            f"standard_repos={len(std_slugs)} max_heavy_in_flight={max_heavy_in_flight}",
            flush=True,
        )

        queue: list[dict[str, Any]] = [
            {
                "repo_slug": slug,
                "is_heavy": _is_heavy_repo(slug, len(repo_groups[slug])),
                "cases": repo_groups[slug],
                "rows_map": {
                    str(c["instance_id"]): rows_by_id[str(c["instance_id"])]
                    for c in repo_groups[slug]
                    if str(c["instance_id"]) in rows_by_id
                },
                "split": args.split,
                "dataset_dir": str(args.dataset_dir),
                "eligibility_dir": str(args.eligibility_dir),
                "work_root": str(args.work_root),
                "watchdog_timeout_s": args.watchdog_timeout_s,
                "force": False,
                "keep_repos": args.keep_repos,
                "stop_file": str(stop_file),
            }
            for slug in ordered_slugs
        ]

        in_flight_meta: dict[str, dict[str, Any]] = {}

        def active_repos_snapshot() -> list[dict[str, Any]]:
            return sorted(in_flight_meta.values(), key=lambda x: str(x["repo_slug"]))

        def count_unflushed_sealed() -> int:
            gdir = args.work_root / "graphs"
            if not gdir.is_dir():
                return 0
            n = 0
            for d in gdir.iterdir():
                if d.is_dir() and not d.name.startswith(".") and (d / ".complete.json").is_file():
                    n += 1
            return n

        def _ingest_group(
            group_out: dict[str, Any], orig_payload: dict[str, Any]
        ) -> bool:
            """Ingest repo group results. Returns True if WAITING_FOR_NETWORK was entered."""
            nonlocal session_ok, session_fail, session_requeued, peak_rc, peak_sys_ram
            enter_outage = False
            requeue_cases: list[dict[str, Any]] = []
            handled_ids: set[str] = set()
            with lock:
                peak_rc = max(peak_rc, int(group_out["peak_repo_cache_bytes"]))
                ram_snap = read_ram_and_swap()
                swap_pps = swap_sampler.pages_per_sec()
                thermal = read_thermal_status()
                power = read_power_status()
                cpu_pct = cpu_sampler.sample_pct()
                peak_sys_ram = max(peak_sys_ram, ram_snap["used"])
                ok_delta = 0
                with logs_path.open("a", encoding="utf-8") as lf:
                    for res in group_out["results"]:
                        iid = str(res["instance_id"])
                        handled_ids.add(iid)
                        lf.write(json.dumps(res, sort_keys=True) + "\n")
                        if res["status"] == "ok":
                            cur_batch.append(res)
                            completed_ids.add(iid)
                            prev_failures.pop(iid, None)
                            session_ok += 1
                            ok_delta += 1
                            net_ctrl.record_success()
                        elif is_connectivity_error(str(res.get("error", ""))):
                            retries_used = requeue_map.get(iid, 0)
                            if retries_used < 6:
                                # Keep as pending instead of recording a permanent failure!
                                requeue_map[iid] = retries_used + 1
                                session_requeued += 1
                                net_ctrl.total_requeued_cases += 1
                                orig_rec = next(
                                    (
                                        c
                                        for c in orig_payload["cases"]
                                        if str(c["instance_id"]) == iid
                                    ),
                                    None,
                                )
                                if orig_rec is not None:
                                    requeue_cases.append(orig_rec)
                                if net_ctrl.record_connectivity_failure(
                                    str(res.get("error", "")),
                                    retry_after_s=res.get("retry_after_s"),
                                ):
                                    enter_outage = True
                            else:
                                cur_batch.append(res)
                                prev_failures[iid] = res
                                session_fail += 1
                                failure_classes[str(res.get("failure_class", "unknown"))] += 1
                        else:
                            cur_batch.append(res)
                            prev_failures[iid] = res
                            session_fail += 1
                            failure_classes[str(res.get("failure_class", "unknown"))] += 1
                    lf.flush()
                    os.fsync(lf.fileno())

                if group_out.get("stopped_early"):
                    for c in orig_payload["cases"]:
                        cid = str(c["instance_id"])
                        if cid not in handled_ids and cid not in completed_ids:
                            requeue_cases.append(c)

                if requeue_cases:
                    queue.append(
                        {
                            **orig_payload,
                            "cases": requeue_cases,
                        }
                    )

                rolling.record(ok_delta)
                elapsed_s = max(0.001, time.perf_counter() - t_wall)
                done_sess = session_ok + session_fail
                cpm_sess = (done_sess / elapsed_s) * 60.0
                cpm_10m = rolling.cpm(session_start_mono=t_wall_mono)
                prev_w = ac.current
                new_w = ac.observe(
                    ok_delta,
                    avail_ram_gb=ram_snap["avail"] / (1024**3),
                    swap_pps=swap_pps,
                    cpu_temp_c=thermal["cpu_temp_c"],
                    throttle_events=thermal["throttle_events"],
                    network_state=net_ctrl.state,
                )
                if new_w != prev_w:
                    t_lbl = (
                        f"{thermal['cpu_temp_c']:.1f}C"
                        if thermal["cpu_temp_c"] is not None
                        else "n/a"
                    )
                    print(
                        f"[ADAPT] w={prev_w}->{new_w} ceiling={ac.ceiling} "
                        f"reason={ac.last_reason} temp={t_lbl} "
                        f"avail_gb={ram_snap['avail']/(1024**3):.2f}",
                        flush=True,
                    )
                rem = max(0, len(pending) - done_sess)
                rate_for_eta = cpm_10m if cpm_10m > 0 else cpm_sess
                eta_min = (rem / rate_for_eta) if rate_for_eta > 0 else 0.0
                free_gb = shutil.disk_usage(args.work_root).free / (1024**3)
                pers_mb = _dir_size_bytes(shards_dir) / 1e6
                temp_str = f"{thermal['cpu_temp_c']:.1f}C" if thermal["cpu_temp_c"] else "n/a"
                cpu_str = f"{cpu_pct:.0f}%" if cpu_pct is not None else "n/a"
                print(
                    f"[{done_sess}/{len(pending)}] repo={group_out['repo_slug']} "
                    f"split={args.split} total_done={len(completed_ids)}/{len(cases)} "
                    f"valid={session_ok} fail={session_fail} req={session_requeued} rem={rem} "
                    f"cpm={cpm_sess:.2f} cpm10={cpm_10m:.2f} elapsed_s={elapsed_s:.1f} "
                    f"eta_min={eta_min:.1f} w={ac.current} cpu={cpu_str} temp={temp_str} "
                    f"net={net_ctrl.state} ram_gb={ram_snap['used']/(1024**3):.2f} "
                    f"free_gb={free_gb:.1f} pers_mb={pers_mb:.2f} ckpt={latest_ckpt}",
                    flush=True,
                )
                tel = _build_telemetry(
                    ram_snap=ram_snap,
                    swap_pps=swap_pps,
                    thermal=thermal,
                    power=power,
                    cpu_pct=cpu_pct,
                    cpm_sess=cpm_sess,
                    cpm_10m=cpm_10m,
                )
                _flush_if_ready(force_flush=enter_outage, telemetry=tel)
            return enter_outage

        def _wait_for_network_recovery() -> bool:
            """Wait in WAITING_FOR_NETWORK with bounded probes until GitHub is stable or paused."""
            print(
                f"Entered WAITING_FOR_NETWORK (outage #{net_ctrl.outage_count}); "
                f"next probe in {net_ctrl.last_delay_s:.1f}s",
                flush=True,
            )
            while net_ctrl.state == "WAITING_FOR_NETWORK":
                if stop_event.is_set():
                    return False
                if read_power_status()["critical_battery"]:
                    return False
                wait_s = max(0.5, net_ctrl.next_probe_mono - time.monotonic())
                stop_event.wait(timeout=min(wait_s, 5.0))
                if stop_event.is_set():
                    return False
                if time.monotonic() >= net_ctrl.next_probe_mono:
                    if net_ctrl.check_recovery_once():
                        print(
                            "Network recovered (stable probes passed); resuming generation!",
                            flush=True,
                        )
                        return True
                    print(
                        f"Still WAITING_FOR_NETWORK (error={net_ctrl.last_error[:80]}); "
                        f"next probe in {net_ctrl.last_delay_s:.1f}s",
                        flush=True,
                    )
            return True

        paused_reason: str | None = None
        if pool_cap <= 1:
            while queue:
                if stop_event.is_set():
                    print("Graceful pause requested; flushing completed cases...", flush=True)
                    paused_reason = "graceful_pause_signal"
                    break
                pwr = read_power_status()
                if pwr["critical_battery"]:
                    paused_reason = f"critical_battery:{pwr['battery_pct']}%"
                    break
                free_b = shutil.disk_usage(args.work_root).free
                avail_b = read_ram_and_swap()["avail"]
                if free_b < min_free_bytes:
                    paused_reason = f"disk_floor_hit:{free_b / (1024**3):.2f}GiB"
                    break
                if avail_b < min_ram_bytes:
                    paused_reason = f"ram_floor_hit:{avail_b / (1024**3):.2f}GiB"
                    break
                payload = queue.pop(0)
                if _ingest_group(
                    _process_repo_group(payload), payload
                ) and not _wait_for_network_recovery():
                    paused_reason = "graceful_pause_signal"
                    break
        else:
            with concurrent.futures.ProcessPoolExecutor(max_workers=pool_cap) as pool:
                in_flight: dict[
                    concurrent.futures.Future[dict[str, Any]], dict[str, Any]
                ] = {}
                while queue or in_flight:
                    if stop_event.is_set() and not in_flight:
                        paused_reason = "graceful_pause_signal"
                        break
                    pwr = read_power_status()
                    if pwr["critical_battery"]:
                        stop_file.write_text("battery\n", encoding="utf-8")
                        paused_reason = f"critical_battery:{pwr['battery_pct']}%"
                        queue.clear()
                    while (
                        queue
                        and len(in_flight) < ac.current
                        and net_ctrl.state != "WAITING_FOR_NETWORK"
                        and paused_reason is None
                    ):
                        if stop_event.is_set():
                            print(
                                "Graceful pause requested; draining in-flight repos...",
                                flush=True,
                            )
                            paused_reason = "graceful_pause_signal"
                            break
                        free_b = shutil.disk_usage(args.work_root).free
                        avail_b = read_ram_and_swap()["avail"]
                        avail_gb_now = avail_b / (1024**3)
                        if free_b < min_free_bytes:
                            stop_file.write_text("disk\n", encoding="utf-8")
                            paused_reason = f"disk_floor_hit:{free_b / (1024**3):.2f}GiB"
                            break
                        if avail_b < min_ram_bytes:
                            stop_file.write_text("ram\n", encoding="utf-8")
                            paused_reason = f"ram_floor_hit:{avail_gb_now:.2f}GiB"
                            break
                        heavy_active = sum(
                            1 for pl_a in in_flight.values() if pl_a.get("is_heavy")
                        )
                        pick_idx: int | None = None
                        for qi, cand in enumerate(queue):
                            if cand.get("is_heavy") and (
                                heavy_active >= max_heavy_in_flight or avail_gb_now < 4.5
                            ):
                                continue
                            pick_idx = qi
                            break
                        if pick_idx is None:
                            if in_flight:
                                break
                            # Only heavy repos remain and none running; wait for RAM or launch 1.
                            if avail_gb_now >= 3.0:
                                pick_idx = 0
                            else:
                                stop_file.write_text("ram\n", encoding="utf-8")
                                paused_reason = f"ram_floor_hit:{avail_gb_now:.2f}GiB"
                                break
                        pl = queue.pop(pick_idx)
                        in_flight_meta[pl["repo_slug"]] = {
                            "repo_slug": pl["repo_slug"],
                            "is_heavy": bool(pl.get("is_heavy")),
                            "cases_total": len(pl["cases"]),
                            "started_at_utc": datetime.now(tz=UTC).isoformat(),
                        }
                        in_flight[pool.submit(_process_repo_group, pl)] = pl
                    if not in_flight:
                        if net_ctrl.state == "WAITING_FOR_NETWORK" and paused_reason is None:
                            stop_file.write_text("net\n", encoding="utf-8")
                            _flush_if_ready(force_flush=True)
                            if not _wait_for_network_recovery():
                                paused_reason = "graceful_pause_signal"
                                break
                            stop_file.unlink(missing_ok=True)
                            continue
                        break
                    done, _pending_futs = concurrent.futures.wait(
                        set(in_flight),
                        return_when=concurrent.futures.FIRST_COMPLETED,
                        timeout=15.0,
                    )
                    if not done:
                        # Periodic 15s telemetry refresh + thermal/RAM recovery tick on long repos.
                        ram_snap = read_ram_and_swap()
                        swap_pps = swap_sampler.pages_per_sec()
                        thermal = read_thermal_status()
                        cpu_pct_now = cpu_sampler.sample_pct()
                        prev_w = ac.current
                        new_w = ac.observe(
                            0,
                            avail_ram_gb=ram_snap["avail"] / (1024**3),
                            swap_pps=swap_pps,
                            cpu_temp_c=thermal["cpu_temp_c"],
                            throttle_events=thermal["throttle_events"],
                            network_state=net_ctrl.state,
                        )
                        if new_w != prev_w:
                            temp_str = (
                                f"{thermal['cpu_temp_c']:.1f}C"
                                if thermal["cpu_temp_c"] is not None
                                else "n/a"
                            )
                            print(
                                f"[ADAPT] w={prev_w}->{new_w} ceiling={ac.ceiling} "
                                f"reason={ac.last_reason} temp={temp_str} "
                                f"avail_gb={ram_snap['avail']/(1024**3):.2f} "
                                f"swap_pps={swap_pps:.0f}",
                                flush=True,
                            )
                        tick_elapsed = max(0.001, time.perf_counter() - t_wall)
                        tick_tel = _build_telemetry(
                            ram_snap=ram_snap,
                            swap_pps=swap_pps,
                            thermal=thermal,
                            power=read_power_status(),
                            cpu_pct=cpu_pct_now,
                            cpm_sess=((session_ok + session_fail) / tick_elapsed) * 60.0,
                            cpm_10m=rolling.cpm(session_start_mono=t_wall_mono),
                        )
                        _update_checkpoint_files(
                            out_dir=args.out_dir,
                            split=args.split,
                            config_hashes=config_hashes,
                            eligible_total=len(cases),
                            completed_ids=completed_ids,
                            failures=prev_failures,
                            latest_checkpoint=latest_ckpt,
                            quarantined=quarantined,
                            telemetry=tick_tel,
                        )
                        _flush_if_ready(force_flush=False, telemetry=tick_tel)
                        if stop_event.is_set() and paused_reason is None:
                            paused_reason = "graceful_pause_signal"
                        continue
                    for fut in done:
                        orig_pl = in_flight.pop(fut)
                        in_flight_meta.pop(orig_pl["repo_slug"], None)
                        try:
                            out_grp = fut.result()
                        except Exception as exc:
                            print(f"Worker exception on {orig_pl['repo_slug']}: {exc}", flush=True)
                            _flush_if_ready(force_flush=True)
                            stop_file.write_text("worker_crash\n", encoding="utf-8")
                            paused_reason = f"worker_exception:{type(exc).__name__}"
                            continue
                        if _ingest_group(out_grp, orig_pl):
                            stop_file.write_text("net\n", encoding="utf-8")
                stop_file.unlink(missing_ok=True)

        # Flush final partial shard cleanly so zero completed work is ever lost.
        final_ram = read_ram_and_swap()
        final_tel = _build_telemetry(
            ram_snap=final_ram,
            swap_pps=swap_sampler.pages_per_sec(),
            thermal=read_thermal_status(),
            power=read_power_status(),
            cpu_pct=cpu_sampler.sample_pct(),
            cpm_sess=((session_ok + session_fail) / max(0.001, time.perf_counter() - t_wall))
            * 60.0,
            cpm_10m=rolling.cpm(session_start_mono=t_wall_mono),
        )
        _flush_if_ready(force_flush=True, telemetry=final_tel)
        _update_checkpoint_files(
            out_dir=args.out_dir,
            split=args.split,
            config_hashes=config_hashes,
            eligible_total=len(cases),
            completed_ids=completed_ids,
            failures=prev_failures,
            latest_checkpoint=latest_ckpt,
            quarantined=quarantined,
            telemetry=final_tel,
        )

        total_wall_s = round(time.perf_counter() - t_wall, 3)
        summary = {
            "updated_at_utc": datetime.now(tz=UTC).isoformat(),
            "split": args.split,
            "workers_final": ac.current,
            "workers_max": pool_cap,
            "config_hashes": config_hashes,
            "eligible_total": len(cases),
            "completed_total": len(completed_ids),
            "failed_total": len(prev_failures),
            "session_succeeded": session_ok,
            "session_failed": session_fail,
            "session_requeued": session_requeued,
            "crash_recovered_on_start": len(crash_recovered),
            "session_failure_classes": dict(sorted(failure_classes.items())),
            "paused_reason": paused_reason,
            "wall_elapsed_s": total_wall_s,
            "cases_per_minute": (
                round(((session_ok + session_fail) / total_wall_s) * 60.0, 2)
                if total_wall_s > 0
                else 0.0
            ),
            "rolling_10m_cpm": round(rolling.cpm(session_start_mono=t_wall_mono), 2),
            "peak_system_ram_gb": round(peak_sys_ram / (1024**3), 3),
            "persistent_shards_mb": round(_dir_size_bytes(shards_dir) / 1e6, 3),
            "shards_written_this_session": shards_written,
            "quarantined_shards": quarantined,
            "network": net_ctrl.snapshot(),
        }
        (reports_dir / f"{args.split}_summary.json").write_text(
            json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(json.dumps(summary, indent=2, sort_keys=True))
        if paused_reason and paused_reason != "graceful_pause_signal":
            raise RuntimeError(f"Safely paused after checkpoint flush: {paused_reason}")


if __name__ == "__main__":
    main()
