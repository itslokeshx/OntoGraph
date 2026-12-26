"""Storage accounting, workspace quotas, cleanup dry-runs, and /proc memory sampling."""

from __future__ import annotations

import contextlib
import os
import shutil
import sqlite3
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ontograph.config import IndexPolicy
from ontograph.snapshots import has_active_leases


def read_proc_memory_bytes() -> dict[str, int]:
    """Read Linux /proc/self/status resident/peak/virtual memory (avoids fork ru_maxrss carry)."""
    out = {"pid": os.getpid(), "vm_rss_bytes": 0, "vm_hwm_bytes": 0, "vm_size_bytes": 0}
    status_path = Path("/proc/self/status")
    if status_path.is_file():
        with contextlib.suppress(OSError):
            for line in status_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("VmRSS:"):
                    out["vm_rss_bytes"] = int(line.split()[1]) * 1024
                elif line.startswith("VmHWM:"):
                    out["vm_hwm_bytes"] = int(line.split()[1]) * 1024
                elif line.startswith("VmSize:"):
                    out["vm_size_bytes"] = int(line.split()[1]) * 1024
    return out


def _bucket_for_rel(rel: str) -> str:
    if rel in ("index.db",):
        return "sqlite_db"
    if rel in ("index.db-wal", "index.db-shm", "index.db-journal"):
        return "sqlite_wal_shm"
    if rel.startswith("cas/packs/"):
        return "cas_packs"
    if rel.startswith("cas/"):
        return "cas_loose"
    if rel.startswith("graph_payloads/.tmp_") or rel.startswith(".tmp_"):
        return "temp_files"
    if rel.startswith("graph_payloads/"):
        return "ogcsr_payloads"
    if rel.startswith("graph_gen_"):
        return "ogcsr_gens"
    if rel.startswith("leases/"):
        return "leases"
    if rel.endswith(".tmp"):
        return "temp_files"
    return "other"


def measure_cache_breakdown(
    cache_dir: Path,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Measure apparent vs allocated bytes per storage bucket with hardlink inode deduplication."""
    buckets: dict[str, dict[str, int]] = {}
    seen_inodes: set[tuple[int, int]] = set()
    total_app = 0
    total_alloc = 0
    total_files = 0

    if cache_dir.is_dir():
        root_str = str(cache_dir)
        stack: list[tuple[str, str]] = [(root_str, "")]
        while stack:
            cur_abs, cur_rel = stack.pop()
            try:
                with os.scandir(cur_abs) as it:
                    for entry in it:
                        try:
                            if entry.is_symlink():
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                rel_sub = f"{cur_rel}{entry.name}/"
                                stack.append((entry.path, rel_sub))
                                continue
                            if not entry.is_file(follow_symlinks=False):
                                continue
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if not stat.S_ISREG(st.st_mode):
                            continue
                        rel = f"{cur_rel}{entry.name}"
                        bname = _bucket_for_rel(rel)
                        b = buckets.setdefault(
                            bname, {"apparent_bytes": 0, "allocated_bytes": 0, "files": 0}
                        )
                        ino_key = (st.st_dev, st.st_ino)
                        if st.st_ino == 0 or ino_key not in seen_inodes:
                            if st.st_ino != 0:
                                seen_inodes.add(ino_key)
                            app = int(st.st_size)
                            alloc = int(getattr(st, "st_blocks", 0)) * 512
                            b["apparent_bytes"] += app
                            b["allocated_bytes"] += alloc
                            total_app += app
                            total_alloc += alloc
                        b["files"] += 1
                        total_files += 1
            except OSError:
                continue

    dbstat_bytes: dict[str, int] = {}
    freelist_bytes = 0
    if conn is not None:
        with contextlib.suppress(sqlite3.Error):
            ps = int(conn.execute("PRAGMA page_size").fetchone()[0])
            fc = int(conn.execute("PRAGMA freelist_count").fetchone()[0])
            freelist_bytes = ps * fc
        with contextlib.suppress(sqlite3.Error):
            for name, pgsize in conn.execute(
                "SELECT name, SUM(pgsize) FROM dbstat GROUP BY name ORDER BY SUM(pgsize) DESC"
            ).fetchall():
                dbstat_bytes[str(name)] = int(pgsize or 0)

    free_disk = 0
    with contextlib.suppress(OSError):
        free_disk = int(shutil.disk_usage(cache_dir if cache_dir.exists() else Path.cwd()).free)

    return {
        "cache_dir": str(cache_dir),
        "total_apparent_bytes": total_app,
        "total_allocated_bytes": total_alloc,
        "total_files": total_files,
        "buckets": dict(sorted(buckets.items())),
        "sqlite_freelist_bytes": freelist_bytes,
        "sqlite_dbstat_bytes": dbstat_bytes,
        "free_disk_bytes": free_disk,
    }


def check_free_disk_space(
    cache_dir: Path,
    min_free_bytes: int,
    *,
    disk_free_fn: Callable[[Path], int] | None = None,
) -> tuple[bool, int]:
    """Return (ok, available_bytes) against configured min_free_disk_bytes safeguard."""
    probe = disk_free_fn or (lambda p: int(shutil.disk_usage(p).free))
    target = cache_dir if cache_dir.exists() else cache_dir.parent
    try:
        avail = int(probe(target))
    except OSError:
        avail = min_free_bytes
    return (avail >= min_free_bytes, avail)


def enforce_cache_quotas(
    cache_dir: Path,
    conn: sqlite3.Connection,
    policy: IndexPolicy,
    *,
    dry_run: bool = False,
    measure_breakdown: bool = True,
) -> dict[str, Any]:
    """Evict unreferenced temp/old generations safely without touching active or leased data."""
    row = conn.execute("SELECT ready_gen FROM workspaces LIMIT 1").fetchone()
    ready_gen = int(row[0]) if row else 0
    evict_candidates: list[dict[str, Any]] = []
    evicted_actions: list[str] = []

    kept_gens: set[int] = {ready_gen} if ready_gen > 0 else set()
    kept_payloads: set[Path] = set()
    old_unleased_gens: list[tuple[int, Path]] = []

    if cache_dir.is_dir():
        for item in sorted(cache_dir.iterdir()):
            if item.name.startswith(".tmp_graph_gen_") and item.is_dir():
                sz = sum(f.stat().st_size for f in item.rglob("*") if f.is_file())
                evict_candidates.append({"kind": "temp_dir", "path": item.name, "bytes": sz})
                if not dry_run:
                    shutil.rmtree(item, ignore_errors=True)
                    evicted_actions.append(f"evict_temp:{item.name}")
                continue
            if item.name.startswith("graph_gen_") and item.is_dir():
                try:
                    gen = int(item.name.removeprefix("graph_gen_"))
                except ValueError:
                    continue
                if gen == ready_gen or has_active_leases(cache_dir, gen):
                    kept_gens.add(gen)
                    mpath = item / "manifest.json"
                    if mpath.is_file():
                        with contextlib.suppress(OSError):
                            import json

                            mf = json.loads(mpath.read_text(encoding="utf-8"))
                            prel = mf.get("payload_dir")
                            if isinstance(prel, str) and prel:
                                kept_payloads.add((item / prel).resolve())
                else:
                    old_unleased_gens.append((gen, item))

    # Keep up to max_retained_generations newest non-active unleased gens only if under byte quota
    keep_extra = max(0, policy.max_retained_generations - 1)
    old_unleased_gens.sort(key=lambda pair: pair[0], reverse=True)
    for idx, (gen, item) in enumerate(old_unleased_gens):
        if idx < keep_extra and policy.max_cache_bytes is None:
            kept_gens.add(gen)
            mpath = item / "manifest.json"
            if mpath.is_file():
                with contextlib.suppress(OSError, ValueError):
                    import json

                    mf = json.loads(mpath.read_text(encoding="utf-8"))
                    prel = mf.get("payload_dir")
                    if isinstance(prel, str) and prel:
                        kept_payloads.add((item / prel).resolve())
            continue
        sz = sum(f.stat().st_size for f in item.rglob("*") if f.is_file())
        evict_candidates.append({"kind": "old_gen", "gen": gen, "path": item.name, "bytes": sz})
        if not dry_run:
            shutil.rmtree(item, ignore_errors=True)
            evicted_actions.append(f"evict_gen:{gen}")

    payloads_root = cache_dir / "graph_payloads"
    if payloads_root.is_dir():
        for pdir in sorted(payloads_root.iterdir()):
            if pdir.is_dir() and (
                pdir.name.startswith(".tmp_") or pdir.resolve() not in kept_payloads
            ):
                sz = sum(f.stat().st_size for f in pdir.rglob("*") if f.is_file())
                evict_candidates.append({"kind": "payload", "path": pdir.name, "bytes": sz})
                if not dry_run:
                    for ch in pdir.iterdir():
                        with contextlib.suppress(OSError):
                            os.chmod(ch, 0o600)
                    shutil.rmtree(pdir, ignore_errors=True)
                    evicted_actions.append(f"evict_payload:{pdir.name}")

    if not measure_breakdown and policy.max_cache_bytes is None and not dry_run:
        breakdown: dict[str, Any] = {
            "cache_dir": str(cache_dir),
            "skipped": True,
            "total_apparent_bytes": 0,
            "total_allocated_bytes": 0,
            "total_files": 0,
            "buckets": {},
        }
    else:
        breakdown = measure_cache_breakdown(cache_dir, conn)
    over_quota = bool(
        policy.max_cache_bytes is not None
        and breakdown["total_allocated_bytes"] > policy.max_cache_bytes
    )
    return {
        "dry_run": dry_run,
        "ready_gen": ready_gen,
        "max_cache_bytes": policy.max_cache_bytes,
        "max_retained_generations": policy.max_retained_generations,
        "over_quota": over_quota,
        "warning": "cache_over_quota_active_data_protected" if over_quota else None,
        "evict_candidates": evict_candidates,
        "evicted_actions": evicted_actions,
        "breakdown": breakdown,
    }


def purge_workspace_cache(cache_dir: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """Report or completely remove a workspace cache directory (refusing active leases)."""
    active_leases: list[str] = []
    ldir = cache_dir / "leases"
    if ldir.is_dir():
        for lp in sorted(ldir.glob("gen_*.lease")):
            parts = lp.name.split(".")
            if len(parts) >= 2 and parts[0].startswith("gen_"):
                with contextlib.suppress(ValueError):
                    g = int(parts[0].removeprefix("gen_"))
                    if has_active_leases(cache_dir, g):
                        active_leases.append(lp.name)
    bd = measure_cache_breakdown(cache_dir, None)
    if active_leases:
        return {
            "purged": False,
            "dry_run": dry_run,
            "blocked_by_active_leases": active_leases,
            "breakdown": bd,
        }
    if not dry_run and cache_dir.is_dir():
        for ch in cache_dir.rglob("*"):
            if ch.is_symlink():
                continue
            with contextlib.suppress(OSError):
                os.chmod(ch, 0o700 if ch.is_dir() else 0o600)
        shutil.rmtree(cache_dir)
    return {
        "purged": not dry_run,
        "dry_run": dry_run,
        "blocked_by_active_leases": [],
        "breakdown": bd,
    }
