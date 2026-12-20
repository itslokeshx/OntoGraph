"""Level A systems benchmark runner (`python -m benchmarks.level_a`)."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from benchmarks.generate_repository import generate_realistic_repository
from ontograph.api import (
    audit_snapshot,
    find_symbol,
    neighbors,
    pin_snapshot,
    read_source,
    search_lexical,
    sync,
    traverse,
)
from ontograph.config import IndexPolicy
from ontograph.index.pipeline import SyncOptions


def _dir_bytes(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for p in path.rglob("*"):
        if p.is_file():
            total += p.stat().st_size
    return total


def _percentiles(values_ms: list[float]) -> dict[str, Any]:
    if not values_ms:
        return {"n": 0}
    s = sorted(values_ms)
    n = len(s)
    p95_idx = min(n - 1, int(round(0.95 * (n - 1))))
    return {
        "n": n,
        "median_ms": round(statistics.median(s), 3),
        "p95_ms": round(s[p95_idx], 3),
        "max_ms": round(s[-1], 3),
    }


def _run_cold_subprocess(repo: Path, cache: Path, *, force: bool = False) -> dict[str, Any]:
    """Run cold index in an isolated subprocess so RUSAGE_CHILDREN measures true peak RSS."""
    code = (
        "import json, resource, sys, time; "
        "from dataclasses import asdict; "
        "from pathlib import Path; "
        "from ontograph.config import IndexPolicy; "
        "from ontograph.index.pipeline import SyncOptions, sync_workspace; "
        "t0 = time.perf_counter(); "
        "rep = sync_workspace(Path(sys.argv[1]), SyncOptions("
        "cache_dir=Path(sys.argv[2]), force=(sys.argv[3]=='1'), "
        "policy=IndexPolicy(cochange_enabled=False))); "
        "wall = (time.perf_counter() - t0) * 1000.0; "
        "ru = resource.getrusage(resource.RUSAGE_SELF); "
        "print(json.dumps({"
        "'wall_ms': round(wall, 2), "
        "'cpu_ms': round((ru.ru_utime + ru.ru_stime) * 1000.0, 2), "
        "'peak_rss_mb': round(ru.ru_maxrss / 1024.0, 2), "
        "'report': asdict(rep)"
        "}, default=str))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code, str(repo), str(cache), "1" if force else "0"],
        capture_output=True,
        text=True,
        check=True,
    )
    return dict(json.loads(proc.stdout.strip().splitlines()[-1]))


def benchmark_workload(
    repo: Path,
    *,
    label: str,
    repetitions: int = 3,
    warm_queries: int = 100,
    cleanup_cache: bool = True,
    extended_mutations: bool = True,
) -> dict[str, Any]:
    """Measure cold, repeat, no-op, edit, rename, delete, search, symbol, and traversal."""
    with tempfile.TemporaryDirectory(prefix="og_bench_cache_") as td:
        base_tmp = Path(td)
        cold_runs: list[dict[str, Any]] = []
        last_cache = base_tmp / "cache_0"

        for r in range(repetitions):
            cdir = base_tmp / f"cache_{r}"
            res = _run_cold_subprocess(repo, cdir, force=False)
            cold_runs.append(res)
            last_cache = cdir
            if r < repetitions - 1 and cleanup_cache:
                shutil.rmtree(cdir, ignore_errors=True)

        cold_walls = [float(r["wall_ms"]) for r in cold_runs]
        cold_rss = [float(r["peak_rss_mb"]) for r in cold_runs]
        rep0 = cold_runs[-1]["report"]

        pol_no_co = IndexPolicy(cochange_enabled=False)
        # Repeated full index (--force)
        repeat_force_ms = None
        if extended_mutations:
            t0 = time.perf_counter()
            sync(repo, SyncOptions(cache_dir=last_cache, force=True, policy=pol_no_co))
            repeat_force_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        # No-op reindex
        t0 = time.perf_counter()
        rep_noop = sync(repo, SyncOptions(cache_dir=last_cache, policy=pol_no_co))
        noop_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        # Single-file body edit (revert after measuring if needed)
        target_ts = next((repo / "packages" / "shared" / "src").rglob("*.ts"), None)
        body_edit_ms = None
        decl_edit_ms = None
        if target_ts is not None:
            orig_txt = target_ts.read_text(encoding="utf-8")
            target_ts.write_text(orig_txt + "\n// bench body comment\n", encoding="utf-8")
            t0 = time.perf_counter()
            sync(repo, SyncOptions(cache_dir=last_cache, policy=pol_no_co))
            body_edit_ms = round((time.perf_counter() - t0) * 1000.0, 2)

            if extended_mutations:
                target_ts.write_text(
                    orig_txt + "\nexport function benchAddedDecl() { return 1; }\n",
                    encoding="utf-8",
                )
                t0 = time.perf_counter()
                sync(repo, SyncOptions(cache_dir=last_cache, policy=pol_no_co))
                decl_edit_ms = round((time.perf_counter() - t0) * 1000.0, 2)

                target_ts.write_text(orig_txt, encoding="utf-8")
                sync(repo, SyncOptions(cache_dir=last_cache, policy=pol_no_co))

        # File add + delete
        add_file_ms = None
        del_file_ms = None
        if extended_mutations:
            extra_file = repo / "_bench_temp_added.py"
            extra_file.write_text("def bench_temp():\n    return 42\n", encoding="utf-8")
            t0 = time.perf_counter()
            sync(repo, SyncOptions(cache_dir=last_cache, policy=pol_no_co))
            add_file_ms = round((time.perf_counter() - t0) * 1000.0, 2)

            extra_file.unlink()
            t0 = time.perf_counter()
            sync(repo, SyncOptions(cache_dir=last_cache, policy=pol_no_co))
            del_file_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        # File move + revert
        move_src = next((repo / "packages" / "shared" / "src").rglob("*.ts"), None)
        file_move_ms = None
        if extended_mutations and move_src is not None:
            move_dst = move_src.with_name(move_src.stem + "_moved.ts")
            move_src.rename(move_dst)
            t0 = time.perf_counter()
            sync(repo, SyncOptions(cache_dir=last_cache, policy=pol_no_co))
            file_move_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            move_dst.rename(move_src)
            sync(repo, SyncOptions(cache_dir=last_cache, policy=pol_no_co))

        # Alias configuration edit (tsconfig.json)
        tsconfig_p = repo / "packages" / "web" / "tsconfig.json"
        alias_edit_ms = None
        if extended_mutations and tsconfig_p.is_file():
            orig_tscfg = tsconfig_p.read_text(encoding="utf-8")
            tsconfig_p.write_text(
                json.dumps(
                    {
                        "compilerOptions": {
                            "baseUrl": ".",
                            "paths": {"@web/*": ["src/*"], "@alt/*": ["src/*"]},
                        }
                    }
                ),
                encoding="utf-8",
            )
            t0 = time.perf_counter()
            sync(repo, SyncOptions(cache_dir=last_cache, policy=pol_no_co))
            alias_edit_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            tsconfig_p.write_text(orig_tscfg, encoding="utf-8")
            sync(repo, SyncOptions(cache_dir=last_cache, policy=pol_no_co))

        # Bulk 100-file edit
        bulk_targets = sorted((repo / "packages" / "shared" / "src").rglob("*.ts"))[:100]
        bulk_edit_ms = None
        if extended_mutations and bulk_targets:
            originals = {p: p.read_text(encoding="utf-8") for p in bulk_targets}
            for p, txt in originals.items():
                p.write_text(txt + "\n// bulk edit\n", encoding="utf-8")
            t0 = time.perf_counter()
            sync(repo, SyncOptions(cache_dir=last_cache, policy=pol_no_co))
            bulk_edit_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            for p, txt in originals.items():
                p.write_text(txt, encoding="utf-8")
            sync(repo, SyncOptions(cache_dir=last_cache, policy=pol_no_co))

        # Concurrent read during indexing
        concurrent_ok = False
        if move_src is not None:
            with pin_snapshot(repo, cache_dir=last_cache, validate_checksums=False) as snap_c:
                orig_c = move_src.read_text(encoding="utf-8")
                move_src.write_text(orig_c + "\n// concurrent read check\n", encoding="utf-8")
                sync(repo, SyncOptions(cache_dir=last_cache, policy=pol_no_co))
                concurrent_ok = (
                    len(search_lexical(snap_c, "validate", limit=5)) >= 0
                    and snap_c.read_source(str(move_src.relative_to(repo))).content_bytes
                    == orig_c.encode("utf-8")
                )
                if extended_mutations:
                    move_src.write_text(orig_c, encoding="utf-8")
                    sync(repo, SyncOptions(cache_dir=last_cache, policy=pol_no_co))

        # Warm startup + 100 queries + symbol lookup + 1-hop / 2-hop + source recovery
        t0 = time.perf_counter()
        snap = pin_snapshot(repo, cache_dir=last_cache, validate_checksums=False)
        warm_pin_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        try:
            search_ms: list[float] = []
            symbol_ms: list[float] = []
            hop1_ms: list[float] = []
            hop2_ms: list[float] = []
            recover_ms: list[float] = []

            sample_terms = ["validate", "sendAction", "computeItem", "router", "Service"]
            sample_paths = [
                str(r[0])
                for r in snap.conn.execute("SELECT path FROM files LIMIT 20").fetchall()
            ]
            sample_nodes = [
                int(r[0])
                for r in snap.conn.execute(
                    "SELECT node_id FROM nodes WHERE kind = 2 LIMIT 20"
                ).fetchall()
            ]

            for i in range(warm_queries):
                q = sample_terms[i % len(sample_terms)]
                t0 = time.perf_counter()
                search_lexical(snap, q, limit=20)
                search_ms.append((time.perf_counter() - t0) * 1000.0)

                t0 = time.perf_counter()
                find_symbol(snap, q, limit=20)
                symbol_ms.append((time.perf_counter() - t0) * 1000.0)

            for i in range(min(50, warm_queries)):
                if sample_nodes:
                    nid = sample_nodes[i % len(sample_nodes)]
                    t0 = time.perf_counter()
                    neighbors(snap, nid, direction="both", limit=32)
                    hop1_ms.append((time.perf_counter() - t0) * 1000.0)

                    t0 = time.perf_counter()
                    traverse(snap, [nid], depth=2, direction="both", max_nodes=128)
                    hop2_ms.append((time.perf_counter() - t0) * 1000.0)
                if sample_paths:
                    sp = sample_paths[i % len(sample_paths)]
                    t0 = time.perf_counter()
                    read_source(snap, sp)
                    recover_ms.append((time.perf_counter() - t0) * 1000.0)

            audit_res = audit_snapshot(snap, verify_sources=True, reparse=False)
        finally:
            snap.close()

        db_p = last_cache / "index.db"
        sqlite_bytes = db_p.stat().st_size if db_p.exists() else 0
        cas_bytes = _dir_bytes(last_cache / "cas")
        active_graph_dirs = sorted(last_cache.glob("graph_gen_*"))
        ogcsr_bytes = sum(_dir_bytes(gd) for gd in active_graph_dirs)
        total_disk = _dir_bytes(last_cache)
        from ontograph.storage.quotas import read_proc_memory_bytes

        proc_mem = read_proc_memory_bytes()
        steady_rss_mb = round(proc_mem["vm_hwm_bytes"] / (1024.0 * 1024.0), 2)

        return {
            "label": label,
            "repetitions": repetitions,
            "cold_runs": [
                {
                    "wall_ms": r["wall_ms"],
                    "cpu_ms": r["cpu_ms"],
                    "peak_rss_mb": r["peak_rss_mb"],
                    "stage_timings_ms": r["report"]["stage_timings_ms"],
                }
                for r in cold_runs
            ],
            "cold_wall_summary": _percentiles(cold_walls),
            "peak_rss_mb_max": max(cold_rss),
            "steady_rss_mb": steady_rss_mb,
            "reader_vm_size_mb": round(proc_mem["vm_size_bytes"] / (1024.0 * 1024.0), 2),
            "repeat_force_ms": repeat_force_ms,
            "noop_ms": noop_ms,
            "noop_confirmed": rep_noop.noop,
            "single_file_body_edit_ms": body_edit_ms,
            "single_file_decl_edit_ms": decl_edit_ms,
            "file_add_ms": add_file_ms,
            "file_delete_ms": del_file_ms,
            "file_move_ms": file_move_ms,
            "alias_edit_ms": alias_edit_ms,
            "bulk_100_edit_ms": bulk_edit_ms,
            "concurrent_read_ok": concurrent_ok,
            "warm_pin_ms": warm_pin_ms,
            "search_latency": _percentiles(search_ms),
            "symbol_latency": _percentiles(symbol_ms),
            "hop1_latency": _percentiles(hop1_ms),
            "hop2_latency": _percentiles(hop2_ms),
            "source_recovery_latency": _percentiles(recover_ms),
            "counts": {
                "discovered_entries": rep0["discovered_entries"],
                "indexed_files": rep0["indexed_files"],
                "partial_files": rep0["partial_files"],
                "failed_files": rep0["failed_files"],
                "excluded_entries": rep0["excluded_entries"],
                "symbols": rep0["symbols_count"],
                "routes": rep0["routes_count"],
                "data_entities": rep0["data_entities_count"],
                "trusted_edges": rep0["distinct_canonical_edges"],
                "directional_edges": rep0["directional_graph_edges"],
                "raw_refs": rep0["raw_refs_count"],
            },
            "disk_bytes": {
                "sqlite_db": sqlite_bytes,
                "cas": cas_bytes,
                "ogcsr": ogcsr_bytes,
                "total_cache": total_disk,
            },
            "audit_valid": audit_res["valid"],
            "byte_recovery_pct": audit_res["byte_recovery_pct"],
        }


def run_synthetic_matrix(
    scales: list[int],
    *,
    repetitions: int = 3,
    seed: int = 2026,
    out_path: Path | None = None,
) -> dict[str, Any]:
    """Run synthetic benchmarks incrementally from smallest to largest, pruning tmp repos."""
    results: dict[str, Any] = {
        "hardware": {
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "python": sys.version.split()[0],
        },
        "workloads": [],
    }
    for n in scales:
        reps = 1 if n >= 50000 else (2 if n >= 10000 else repetitions)
        with tempfile.TemporaryDirectory(prefix=f"og_syn_{n}_") as td:
            repo = Path(td) / f"syn_{n}"
            gen_meta = generate_realistic_repository(repo, n, seed=seed)
            bench = benchmark_workload(
                repo,
                label=f"synthetic_{n}",
                repetitions=reps,
                warm_queries=100,
                extended_mutations=(n < 50000),
            )
            bench["generator"] = gen_meta
            results["workloads"].append(bench)
            if out_path is not None:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
            print(
                f"[bench] synthetic_{n}: cold={bench['cold_wall_summary']['median_ms']}ms "
                f"noop={bench['noop_ms']}ms edit={bench['single_file_body_edit_ms']}ms "
                f"search_p95={bench['search_latency']['p95_ms']}ms "
                f"rss={bench['peak_rss_mb_max']}MB",
                flush=True,
            )
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Level A OntoGraph system benchmarks")
    parser.add_argument(
        "--scales",
        default="100,500,1000",
        help="Comma-separated synthetic file counts",
    )
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--out", default="reports/phase01/benchmark_results.json")
    args = parser.parse_args(argv)

    scales = [int(x.strip()) for x in args.scales.split(",") if x.strip()]
    run_synthetic_matrix(
        scales,
        repetitions=args.repetitions,
        seed=args.seed,
        out_path=Path(args.out),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
