"""Repository-grouped, ephemeral, shard-checkpointed Phase 3 graph batch runner.

Designed for both local machines and Google Colab CPU runtimes:
  - Separates splits strictly (e.g., --split train, --split validation, or --split test).
  - Groups eligible cases by canonical_repo to reuse Git objects and incremental indexes.
  - Verifies HEAD == base_commit for every single case.
  - Deletes repo checkout and OntoGraph cache immediately after each repo group completes.
  - Writes atomic compressed shards (tar.gz + manifest JSON with SHA-256) every batch_size cases.
  - Enforces disk-space guards and per-case subprocess hard watchdog timeouts.
  - Resumes automatically from verified completed shards.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_DATASET_DIR = Path("Corpus/OntoGraph-20K-v1.1")
DEFAULT_ELIGIBILITY_DIR = Path("data/phase03/eligibility")
DEFAULT_WORK_ROOT = Path("data/phase03_batch")
DEFAULT_OUT_DIR = Path("data/phase03_shards")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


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


def _load_completed_ids_from_shards(shards_dir: Path) -> tuple[set[str], int]:
    completed: set[str] = set()
    next_idx = 0
    if not shards_dir.is_dir():
        return completed, 0
    for mf in sorted(shards_dir.glob("shard_*.manifest.json")):
        try:
            data = json.loads(mf.read_text(encoding="utf-8"))
            tar_name = str(data["shard_file"])
            tar_path = shards_dir / tar_name
            if not tar_path.is_file():
                continue
            if _sha256_file(tar_path) != str(data["shard_sha256"]):
                print(f"WARNING: skipping corrupt shard {tar_path}", flush=True)
                continue
            for iid in data.get("succeeded_ids", []):
                completed.add(str(iid))
            idx_val = int(data.get("shard_index", -1))
            if idx_val >= next_idx:
                next_idx = idx_val + 1
        except (OSError, json.JSONDecodeError, KeyError, ValueError):
            continue
    return completed, next_idx


def verify_shard(manifest_path: Path) -> dict[str, Any]:
    """Verify a completed shard tarball checksum and pickle-free member listing."""
    mf = json.loads(manifest_path.read_text(encoding="utf-8"))
    tar_path = manifest_path.parent / str(mf["shard_file"])
    if not tar_path.is_file():
        return {"valid": False, "error": f"missing_tar:{tar_path.name}"}
    actual_sha = _sha256_file(tar_path)
    if actual_sha != str(mf["shard_sha256"]):
        return {"valid": False, "error": "sha256_mismatch"}
    with tarfile.open(tar_path, "r:gz") as tf:
        members = tf.getnames()
        for mname in members:
            if mname.startswith("/") or ".." in Path(mname).parts:
                return {"valid": False, "error": f"unsafe_member:{mname}"}
    return {
        "valid": True,
        "shard_file": tar_path.name,
        "sha256": actual_sha,
        "member_count": len(members),
        "succeeded_count": len(mf.get("succeeded_ids", [])),
    }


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
) -> dict[str, Any]:
    """Run one case inside an isolated subprocess with a hard watchdog timeout."""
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
    if force:
        cmd.append("--force")
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=watchdog_timeout_s,
        )
    except subprocess.TimeoutExpired:
        return {
            "instance_id": instance_id,
            "status": "watchdog_timeout",
            "error": f"hard_watchdog_timeout_{watchdog_timeout_s}s",
            "worker_elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
        }
    dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    if proc.returncode != 0:
        err_tail = (proc.stderr or proc.stdout or "")[-600:].strip()
        return {
            "instance_id": instance_id,
            "status": "processing_failed",
            "error": f"exit={proc.returncode}:{err_tail}",
            "worker_elapsed_ms": dt_ms,
        }
    try:
        meta = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {
            "instance_id": instance_id,
            "status": "processing_failed",
            "error": f"invalid_json_stdout:{exc}",
            "worker_elapsed_ms": dt_ms,
        }
    val = meta.get("validation") or {}
    det = meta.get("determinism") or {}
    if not val.get("valid"):
        return {
            "instance_id": instance_id,
            "status": "validation_failed",
            "error": str(val.get("errors", [])),
            "canonical_repo": meta.get("canonical_repo", ""),
            "base_commit": meta.get("base_commit", ""),
            "worker_elapsed_ms": dt_ms,
        }
    if not det.get("identical"):
        return {
            "instance_id": instance_id,
            "status": "determinism_failed",
            "error": "determinism_sha256_mismatch",
            "canonical_repo": meta.get("canonical_repo", ""),
            "base_commit": meta.get("base_commit", ""),
            "worker_elapsed_ms": dt_ms,
        }
    return {
        "instance_id": instance_id,
        "status": "ok",
        "canonical_repo": meta.get("canonical_repo", ""),
        "base_commit": meta.get("base_commit", ""),
        "worker_elapsed_ms": dt_ms,
        "query_compacted": bool((meta.get("query_compaction") or {}).get("was_compacted")),
        "gold_in_pool": int(meta["ground_truth_post_hoc"]["gold_in_candidate_pool"]),
        "gold_in_projection": int(meta["ground_truth_post_hoc"]["gold_in_graph_projection"]),
        "gold_file_count": int(meta["ground_truth_post_hoc"]["gold_file_count"]),
        "num_nodes": int(val["num_nodes"]),
        "num_edges": int(val["num_edges"]),
    }


def _write_atomic_shard(
    *,
    shards_dir: Path,
    split: str,
    shard_index: int,
    work_root: Path,
    batch_results: list[dict[str, Any]],
    peak_repo_cache_bytes: int,
    peak_sys_ram_bytes: int,
    batch_elapsed_s: float,
) -> Path:
    """Atomically write compressed tar.gz shard + SHA-256 manifest, then clean staged graphs."""
    shards_dir.mkdir(parents=True, exist_ok=True)
    stem = f"shard_{split}_{shard_index:04d}"
    tmp_tar = shards_dir / f".{stem}.tar.gz.tmp"
    final_tar = shards_dir / f"{stem}.tar.gz"
    tmp_mf = shards_dir / f".{stem}.manifest.json.tmp"
    final_mf = shards_dir / f"{stem}.manifest.json"

    succeeded = [r for r in batch_results if r["status"] == "ok"]
    failed = [r for r in batch_results if r["status"] != "ok"]

    with tarfile.open(tmp_tar, "w:gz") as tf:
        for rec in succeeded:
            iid = rec["instance_id"]
            cdir = work_root / "graphs" / iid
            if cdir.is_dir():
                for fp in sorted(cdir.iterdir()):
                    if fp.is_file():
                        tf.add(fp, arcname=f"{iid}/{fp.name}")
    os.replace(tmp_tar, final_tar)
    shard_sha = _sha256_file(final_tar)

    manifest = {
        "shard_version": "phase03-shard-v1",
        "split": split,
        "shard_index": shard_index,
        "shard_file": final_tar.name,
        "shard_sha256": shard_sha,
        "shard_size_bytes": final_tar.stat().st_size,
        "created_at_utc": datetime.now(tz=UTC).isoformat(),
        "total_cases": len(batch_results),
        "succeeded_ids": [r["instance_id"] for r in succeeded],
        "failed_records": failed,
        "batch_elapsed_s": round(batch_elapsed_s, 3),
        "peak_repo_plus_cache_bytes": peak_repo_cache_bytes,
        "peak_system_ram_used_bytes": peak_sys_ram_bytes,
    }
    tmp_mf.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp_mf, final_mf)

    # Verify before cleaning staged per-case directories.
    ver = verify_shard(final_mf)
    if not ver["valid"]:
        raise RuntimeError(f"Shard verification failed for {final_mf}: {ver}")
    for rec in succeeded:
        cdir = work_root / "graphs" / rec["instance_id"]
        if cdir.exists():
            shutil.rmtree(cdir, ignore_errors=True)
    return final_mf


def main() -> None:
    parser = argparse.ArgumentParser(description="Repo-grouped ephemeral Phase 3 shard generator.")
    parser.add_argument(
        "--split",
        required=True,
        choices=("train", "validation", "test"),
        help="Single dataset split to process (keeps test strictly isolated from train/val).",
    )
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    parser.add_argument("--eligibility-dir", type=Path, default=DEFAULT_ELIGIBILITY_DIR)
    parser.add_argument("--work-root", type=Path, default=DEFAULT_WORK_ROOT)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--batch-size", type=int, default=250)
    parser.add_argument("--max-cases", type=int, default=0, help="Optional cap (0 = all).")
    parser.add_argument("--pilot-only", action="store_true")
    parser.add_argument("--smoke-5", action="store_true")
    parser.add_argument("--watchdog-timeout-s", type=float, default=300.0)
    parser.add_argument("--min-free-disk-gb", type=float, default=10.0)
    parser.add_argument("--keep-repos", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    if args.batch_size < 1 or args.batch_size > 1000:
        raise ValueError("--batch-size must be between 1 and 1000")

    elig_path = args.eligibility_dir / "eligible_cases.jsonl"
    elig_rows = [
        json.loads(line)
        for line in elig_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    cases = [r for r in elig_rows if r["split"] == args.split]
    if args.pilot_only:
        cases = [r for r in cases if r["in_pilot_100"]]
    # Deterministic sort by (canonical_repo, base_commit, instance_id) for maximum reuse.
    cases.sort(key=lambda r: (r["canonical_repo"], r["base_commit"], r["instance_id"]))
    if args.smoke_5:
        cases = cases[:5]
    elif args.max_cases > 0:
        cases = cases[: args.max_cases]

    # Separate test shards strictly from train/validation shards.
    shards_dir = args.out_dir / "shards" / args.split
    shards_dir.mkdir(parents=True, exist_ok=True)
    args.work_root.mkdir(parents=True, exist_ok=True)
    logs_path = args.out_dir / "logs" / f"{args.split}_progress.jsonl"
    logs_path.parent.mkdir(parents=True, exist_ok=True)

    completed_ids, next_shard_idx = (
        (set(), 0) if args.force else _load_completed_ids_from_shards(shards_dir)
    )
    pending = [r for r in cases if r["instance_id"] not in completed_ids]

    # Group pending cases by canonical_repo (never split a repo across shards unnecessarily).
    repo_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in pending:
        repo_groups[str(rec["canonical_repo"])].append(rec)

    print(
        f"split={args.split} eligible={len(cases)} resumed={len(completed_ids)} "
        f"pending={len(pending)} pending_repos={len(repo_groups)} batch_size={args.batch_size}",
        flush=True,
    )

    min_free_bytes = int(args.min_free_disk_gb * (1024**3))
    cur_batch: list[dict[str, Any]] = []
    batch_t0 = time.perf_counter()
    peak_repo_cache = 0
    peak_sys_ram = _read_ram_bytes()["used"]
    shards_written: list[str] = []

    for repo_slug in sorted(repo_groups):
        free_b = shutil.disk_usage(args.work_root).free
        if free_b < min_free_bytes:
            raise RuntimeError(
                f"Disk safeguard triggered: {free_b / (1024**3):.2f} GiB free "
                f"< {args.min_free_disk_gb:.2f} GiB floor"
            )
        safe_slug = repo_slug.replace("/", "__")
        repo_dir = args.work_root / "repos" / safe_slug
        cache_dir = args.work_root / "caches" / safe_slug
        try:
            for rec in repo_groups[repo_slug]:
                iid = str(rec["instance_id"])
                res = _run_case_subprocess(
                    instance_id=iid,
                    dataset_dir=args.dataset_dir,
                    eligibility_dir=args.eligibility_dir,
                    work_root=args.work_root,
                    repo_dir=repo_dir,
                    cache_dir=cache_dir,
                    watchdog_timeout_s=args.watchdog_timeout_s,
                    force=args.force,
                )
                res["split"] = args.split
                cur_batch.append(res)
                with logs_path.open("a", encoding="utf-8") as lf:
                    lf.write(json.dumps(res, sort_keys=True) + "\n")
                peak_sys_ram = max(peak_sys_ram, _read_ram_bytes()["used"])
                cur_rc = _dir_size_bytes(repo_dir) + _dir_size_bytes(cache_dir)
                peak_repo_cache = max(peak_repo_cache, cur_rc)
                print(
                    f"[{iid}] status={res['status']} ms={res['worker_elapsed_ms']} "
                    f"repo_cache_mb={cur_rc / 1e6:.1f}",
                    flush=True,
                )
        finally:
            # Always release ephemeral repo checkout + OntoGraph cache after repo group finishes.
            if not args.keep_repos:
                if repo_dir.exists():
                    shutil.rmtree(repo_dir, ignore_errors=True)
                if cache_dir.exists():
                    shutil.rmtree(cache_dir, ignore_errors=True)

        if len(cur_batch) >= args.batch_size:
            mf = _write_atomic_shard(
                shards_dir=shards_dir,
                split=args.split,
                shard_index=next_shard_idx,
                work_root=args.work_root,
                batch_results=cur_batch,
                peak_repo_cache_bytes=peak_repo_cache,
                peak_sys_ram_bytes=peak_sys_ram,
                batch_elapsed_s=time.perf_counter() - batch_t0,
            )
            shards_written.append(str(mf))
            next_shard_idx += 1
            cur_batch = []
            batch_t0 = time.perf_counter()
            peak_repo_cache = 0

    if cur_batch:
        mf = _write_atomic_shard(
            shards_dir=shards_dir,
            split=args.split,
            shard_index=next_shard_idx,
            work_root=args.work_root,
            batch_results=cur_batch,
            peak_repo_cache_bytes=peak_repo_cache,
            peak_sys_ram_bytes=peak_sys_ram,
            batch_elapsed_s=time.perf_counter() - batch_t0,
        )
        shards_written.append(str(mf))

    print(
        json.dumps(
            {
                "split": args.split,
                "shards_written": shards_written,
                "peak_system_ram_gb": round(peak_sys_ram / (1024**3), 3),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
