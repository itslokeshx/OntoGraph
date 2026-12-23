#!/usr/bin/env python3
"""Phase 5C acceptance benchmark suite (synthetic 100..50K + Aegis/Nexus/OntoGraph)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from ontograph.api import IndexPolicy, SyncOptions, get_index_status, pin_snapshot, sync
from ontograph.index.incremental import canonical_dump
from ontograph.index.pipeline import sync_workspace
from ontograph.storage.quotas import measure_cache_breakdown, read_proc_memory_bytes


def _rss_mib() -> float:
    return round(read_proc_memory_bytes()["vm_rss_bytes"] / (1024 * 1024), 2)


def _hwm_mib() -> float:
    return round(read_proc_memory_bytes()["vm_hwm_bytes"] / (1024 * 1024), 2)


def _disk_mib(cdir: Path) -> float:
    bd = measure_cache_breakdown(cdir)
    return round(bd["total_apparent_bytes"] / (1024 * 1024), 2)


def _build_synth_repo(repo: Path, n_files: int) -> None:
    (repo / "src").mkdir(parents=True, exist_ok=True)
    for i in range(n_files):
        sub = repo / "src" / f"pkg_{i // 250:03d}"
        sub.mkdir(exist_ok=True)
        imp = (
            f"from src.pkg_{(i - 1) // 250:03d}.mod_{i - 1:05d} import fn_{i - 1}\n"
            if i > 0 and i % 5 == 0
            else ""
        )
        call = f"fn_{i - 1}(x)" if imp else f"x + {i % 11}"
        (sub / f"mod_{i:05d}.py").write_text(
            f"{imp}def fn_{i}(x: int) -> int:\n    return {call}\n",
            encoding="utf-8",
        )


def _bench_tier(n_files: int) -> dict[str, Any]:
    pol = IndexPolicy(cochange_enabled=False)
    with tempfile.TemporaryDirectory(prefix=f"ontograph_p5c_{n_files}_") as td:
        root = Path(td)
        repo = root / "ws"
        cache = root / "cache"
        _build_synth_repo(repo, n_files)

        t0 = time.perf_counter()
        rep_cold = sync(repo, SyncOptions(policy=pol, cache_dir=cache))
        cold_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        t1 = time.perf_counter()
        with pin_snapshot(repo, cache_dir=cache) as snap_w:
            _ = snap_w.generation
        warm_start_ms = round((time.perf_counter() - t1) * 1000.0, 2)

        # Single-file edit
        p0 = repo / "src" / "pkg_000" / "mod_00000.py"
        p0.write_text("def fn_0(x: int) -> int:\n    return x + 123\n", encoding="utf-8")
        t2 = time.perf_counter()
        sync(repo, SyncOptions(policy=pol, cache_dir=cache))
        upd_1_ms = round((time.perf_counter() - t2) * 1000.0, 2)

        # 100-file edit (when tier >= 100)
        upd_100_ms: float | None = None
        if n_files >= 100:
            for i in range(100):
                fp = repo / "src" / f"pkg_{i // 250:03d}" / f"mod_{i:05d}.py"
                if fp.is_file():
                    fp.write_text(
                        f"def fn_{i}(x: int) -> int:\n    return x + {i + 50}\n", encoding="utf-8"
                    )
            t3 = time.perf_counter()
            sync(repo, SyncOptions(policy=pol, cache_dir=cache))
            upd_100_ms = round((time.perf_counter() - t3) * 1000.0, 2)

        # 1000-file edit (when tier >= 1000)
        upd_1000_ms: float | None = None
        if n_files >= 1000:
            for i in range(1000):
                fp = repo / "src" / f"pkg_{i // 250:03d}" / f"mod_{i:05d}.py"
                if fp.is_file():
                    fp.write_text(
                        f"def fn_{i}(x: int) -> int:\n    return x + {i + 99}\n", encoding="utf-8"
                    )
            t4 = time.perf_counter()
            sync(repo, SyncOptions(policy=pol, cache_dir=cache))
            upd_1000_ms = round((time.perf_counter() - t4) * 1000.0, 2)

        # Rename + delete propagation
        src_r = repo / "src" / "pkg_000" / "mod_00001.py"
        dst_r = repo / "src" / "pkg_000" / "mod_00001_ren.py"
        src_r.rename(dst_r)
        del_p = repo / "src" / "pkg_000" / "mod_00002.py"
        if del_p.exists():
            del_p.unlink()
        t5 = time.perf_counter()
        sync(repo, SyncOptions(policy=pol, cache_dir=cache))
        ren_del_ms = round((time.perf_counter() - t5) * 1000.0, 2)

        # Query latency while updating (1000-file tier only to keep runtime crisp)
        mid_query_ms: float | None = None
        if n_files == 1000:
            q_lats: list[float] = []
            stop_evt = threading.Event()
            (repo / "src" / "pkg_000" / "mod_00003.py").write_text(
                "def fn_3(x: int) -> int:\n    return x + 777\n", encoding="utf-8"
            )

            def _writer() -> None:
                sync_workspace(repo, SyncOptions(policy=pol, cache_dir=cache))
                stop_evt.set()

            tw = threading.Thread(target=_writer)
            tw.start()
            while not stop_evt.is_set() and len(q_lats) < 20:
                tq = time.perf_counter()
                try:
                    with pin_snapshot(repo, cache_dir=cache) as sn:
                        sn.conn.execute("SELECT COUNT(*) FROM files").fetchone()
                    q_lats.append((time.perf_counter() - tq) * 1000.0)
                except Exception:
                    pass
                time.sleep(0.002)
            tw.join()
            mid_query_ms = round(sum(q_lats) / len(q_lats), 2) if q_lats else None

        # Incremental vs full-build equivalence check on 100 and 1000 tiers
        equiv_ok: bool | None = None
        if n_files in (100, 1000):
            cache_full = root / "cache_full"
            sync(repo, SyncOptions(policy=pol, cache_dir=cache_full, force=True))
            with (
                pin_snapshot(repo, cache_dir=cache) as s_i,
                pin_snapshot(repo, cache_dir=cache_full) as s_f,
            ):
                equiv_ok = canonical_dump(s_i.conn, s_i.graph) == canonical_dump(
                    s_f.conn, s_f.graph
                )

        # Branch switch reconciliation check on 100-file tier
        branch_ms: float | None = None
        if n_files == 100:
            subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Bench"], cwd=repo, check=True)
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(
                ["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True
            )
            subprocess.run(
                ["git", "checkout", "-b", "alt"], cwd=repo, check=True, capture_output=True
            )
            (repo / "src" / "pkg_000" / "branch_new.py").write_text(
                "def br():\n    return 1\n", encoding="utf-8"
            )
            tb = time.perf_counter()
            sync(repo, SyncOptions(policy=pol, cache_dir=cache, verify_hashes=True))
            branch_ms = round((time.perf_counter() - tb) * 1000.0, 2)

        return {
            "files": n_files,
            "indexed_files": rep_cold.indexed_files,
            "cold_index_ms": cold_ms,
            "warm_startup_ms": warm_start_ms,
            "update_1_file_ms": upd_1_ms,
            "update_100_files_ms": upd_100_ms,
            "update_1000_files_ms": upd_1000_ms,
            "rename_delete_ms": ren_del_ms,
            "branch_switch_reconcile_ms": branch_ms,
            "mid_build_query_mean_ms": mid_query_ms,
            "incremental_equals_full": equiv_ok,
            "disk_cache_mib": _disk_mib(cache),
            "steady_rss_mib": _rss_mib(),
            "peak_hwm_mib": _hwm_mib(),
        }


def _inspect_real_repo(
    name: str, repo: Path, cache_dir: Path | None, *, cold_temp: bool = False
) -> dict[str, Any]:
    if not repo.is_dir():
        return {"name": name, "present": False}
    if cold_temp:
        with tempfile.TemporaryDirectory(prefix=f"ontograph_p5c_{name}_") as td:
            cdir = Path(td) / "cache"
            t0 = time.perf_counter()
            rep = sync(
                repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cdir)
            )
            cold_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            t1 = time.perf_counter()
            with pin_snapshot(repo, cache_dir=cdir) as sn:
                _ = sn.generation
            warm_ms = round((time.perf_counter() - t1) * 1000.0, 2)
            return {
                "name": name,
                "present": True,
                "mode": "isolated_temp_cache",
                "indexed_files": rep.indexed_files,
                "partial_files": rep.partial_files,
                "cold_index_ms": cold_ms,
                "warm_startup_ms": warm_ms,
                "disk_cache_mib": _disk_mib(cdir),
                "steady_rss_mib": _rss_mib(),
                "peak_hwm_mib": _hwm_mib(),
            }
    st = get_index_status(repo, cache_dir=cache_dir, check_live=False)
    t1 = time.perf_counter()
    with pin_snapshot(repo, cache_dir=cache_dir) as sn:
        _ = sn.generation
    warm_ms = round((time.perf_counter() - t1) * 1000.0, 2)
    cdir = Path(str(st["cache_dir"]))
    return {
        "name": name,
        "present": True,
        "mode": "read_only_existing_cache",
        "ready": st["ready"],
        "generation": st["generation"],
        "searchable_count": st["searchable_count"],
        "warm_startup_ms": warm_ms,
        "disk_cache_mib": _disk_mib(cdir),
        "steady_rss_mib": _rss_mib(),
        "peak_hwm_mib": _hwm_mib(),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tiers", default="100,1000,10000,50000")
    ap.add_argument("--out", default="reports/phase05/phase05c_lifecycle_benchmarks.json")
    args = ap.parse_args()
    tiers = [int(x.strip()) for x in args.tiers.split(",") if x.strip()]
    synth = []
    for n in tiers:
        row = _bench_tier(n)
        synth.append(row)
        print(json.dumps(row), flush=True)

    real_rows = [
        _inspect_real_repo("ontograph_self", Path.cwd(), None, cold_temp=True),
        _inspect_real_repo(
            "aegis_cloud",
            Path("/home/loki/Desktop/testing/ontograph_500k_suite/aegis-cloud"),
            Path("/home/loki/.cache/ontograph/6ae5ec7cb3450f53"),
        ),
        _inspect_real_repo(
            "nexus_commerce",
            Path("/home/loki/Desktop/testing/ontograph_500k_suite/nexus-commerce"),
            Path("/home/loki/.cache/ontograph/b5a16f9f8605d821"),
        ),
    ]
    for r in real_rows:
        print(json.dumps(r), flush=True)

    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(
        json.dumps(
            {
                "schema_version": "ontograph-phase05c-bench-v1",
                "host": os.uname().nodename,
                "synthetic_tiers": synth,
                "existing_and_real_repos": real_rows,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"WROTE {out_p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
