"""M20 benchmark runner: Cohort A + B scales, full 50K edit matrix, 8 real repos, timings.jsonl."""

from __future__ import annotations

import json
import math
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

from benchmarks.generate_repository import (
    generate_cohort_b_repository,
    generate_realistic_repository,
)
from eval.review_edges import compute_site_counts_reconciliation

from ontograph.api import find_symbol, neighbors, read_source, search_lexical, traverse
from ontograph.config import IndexPolicy
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.snapshots import pin_snapshot
from ontograph.storage.database import open_database
from ontograph.storage.quotas import measure_cache_breakdown


def _pct(vals: list[float]) -> dict[str, float]:
    if not vals:
        return {"min": 0.0, "p50": 0.0, "p95": 0.0, "max": 0.0}
    sv = sorted(vals)
    n = len(sv)
    return {
        "min": round(sv[0], 3),
        "p50": round(statistics.median(sv), 3),
        "p95": round(sv[min(n - 1, max(0, math.ceil(0.95 * n) - 1))], 3),
        "max": round(sv[-1], 3),
    }


def _isolated_reader_probe(repo: Path, cdir: Path, query: str) -> dict[str, Any]:
    code = (
        "import json, pathlib, sys, time\n"
        "from ontograph.snapshots import pin_snapshot\n"
        "from ontograph.api import search_lexical\n"
        "from ontograph.storage.quotas import read_proc_memory_bytes\n"
        "repo, cdir, q = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]\n"
        "t0 = time.perf_counter()\n"
        "s = pin_snapshot(repo, cache_dir=cdir, validate_checksums=False)\n"
        "pin_ms = (time.perf_counter() - t0) * 1000.0\n"
        "t1 = time.perf_counter()\n"
        "hits = search_lexical(s, q, limit=20)\n"
        "q_ms = (time.perf_counter() - t1) * 1000.0\n"
        "mem = read_proc_memory_bytes()\n"
        "s.close()\n"
        "print(json.dumps({'pin_ms': round(pin_ms, 3), 'q_ms': round(q_ms, 3), "
        "'hits': len(hits), 'mem': mem}))\n"
    )
    out = subprocess.check_output(
        [sys.executable, "-c", code, str(repo), str(cdir), query], text=True
    )
    data: dict[str, Any] = json.loads(out)
    return data


def _isolated_cold_index(repo: Path, cdir: Path, *, pack_cas: bool = False) -> dict[str, Any]:
    code = (
        "import json, pathlib, sys, time\n"
        "from ontograph.config import IndexPolicy\n"
        "from ontograph.index.pipeline import SyncOptions, sync_workspace\n"
        "from ontograph.storage.quotas import read_proc_memory_bytes\n"
        "repo, cdir = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])\n"
        "pack = sys.argv[3] == '1'\n"
        "pol = IndexPolicy(cochange_enabled=False, pack_cas_blobs=pack)\n"
        "t0 = time.perf_counter()\n"
        "rep = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))\n"
        "wall_ms = (time.perf_counter() - t0) * 1000.0\n"
        "mem = read_proc_memory_bytes()\n"
        "print(json.dumps({'wall_ms': round(wall_ms, 2), 'gen': rep.generation, "
        "'indexed': rep.indexed_files, 'partial': rep.partial_files, "
        "'timings': rep.stage_timings_ms, 'edges': rep.distinct_canonical_edges, "
        "'mem': mem}))\n"
    )
    out = subprocess.check_output(
        [sys.executable, "-c", code, str(repo), str(cdir), "1" if pack_cas else "0"], text=True
    )
    data: dict[str, Any] = json.loads(out)
    return data


def _run_scenario_matrix(
    repo: Path,
    cdir: Path,
    cohort: str,
    scale: int,
    *,
    reps: int,
    pack_cas: bool,
    jsonl_fh: Any,
    commit_sha: str,
) -> dict[str, Any]:
    pol = IndexPolicy(cochange_enabled=False, pack_cas_blobs=pack_cas)

    def _log(
        scenario: str, wall_ms: float, mem: dict[str, Any] | None = None, **extra: Any
    ) -> None:
        rec = {
            "commit": commit_sha,
            "cohort": cohort,
            "scale": scale,
            "scenario": scenario,
            "pack_cas": pack_cas,
            "wall_ms": round(wall_ms, 3),
            "vm_hwm_bytes": mem.get("vm_hwm_bytes") if mem else None,
            "vm_rss_bytes": mem.get("vm_rss_bytes") if mem else None,
            "vm_size_bytes": mem.get("vm_size_bytes") if mem else None,
            **extra,
        }
        jsonl_fh.write(json.dumps(rec) + "\n")
        jsonl_fh.flush()

    cold = _isolated_cold_index(repo, cdir, pack_cas=pack_cas)
    _log(
        "cold",
        cold["wall_ms"],
        cold["mem"],
        edges=cold["edges"],
        timings_ms=cold["timings"],
    )

    q_term = "sendAction" if cohort == "A" else "submitView"
    rdr = _isolated_reader_probe(repo, cdir, q_term)
    _log("reader_open_search", rdr["q_ms"], rdr["mem"], pin_ms=rdr["pin_ms"], hits=rdr["hits"])

    # No-op reps
    noop_vals: list[float] = []
    for _ in range(reps):
        t0 = time.perf_counter()
        rn = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
        w = (time.perf_counter() - t0) * 1000.0
        assert rn.noop is True
        noop_vals.append(w)
    _log("noop", statistics.median(noop_vals), reps=reps, summary=_pct(noop_vals))

    # Locate edit targets depending on cohort
    if cohort == "A":
        body_file = repo / "packages/py_svc/svc/m0/svc_1.py"
        decl_file = repo / "packages/shared/src/m0/util_1.ts"
        alias_file = repo / "packages/web/tsconfig.json"
        add_file = repo / "packages/web/src/m0/BenchTmp.tsx"
        move_src = repo / "packages/py_svc/svc/m0/svc_2.py"
        move_dst = repo / "packages/py_svc/svc/m0/svc_2_moved.py"
        bulk_dir = repo / "packages/web/src/bulk_tmp"
    else:
        body_file = repo / "services/billing/b0/billing_3.py"
        decl_file = repo / "packages/core/src/b0/domain_0.ts"
        alias_file = repo / "apps/web/tsconfig.json"
        add_file = repo / "apps/web/src/features/b0/BenchTmp.tsx"
        move_src = repo / "services/billing/b0/billing_8.py"
        move_dst = repo / "services/billing/b0/billing_8_moved.py"
        bulk_dir = repo / "apps/web/src/features/bulk_tmp"

    # Body edit reps
    orig_body = body_file.read_text(encoding="utf-8")
    body_vals: list[float] = []
    body_wc: dict[str, int] = {}
    for i in range(reps):
        body_file.write_text(orig_body + f"\n# bench_edit_{i}\n", encoding="utf-8")
        t0 = time.perf_counter()
        rb = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
        body_vals.append((time.perf_counter() - t0) * 1000.0)
        body_wc = rb.work_counts
    body_file.write_text(orig_body, encoding="utf-8")
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    _log(
        "body_edit",
        statistics.median(body_vals),
        reps=reps,
        summary=_pct(body_vals),
        payload_reused=body_wc.get("payload_reused"),
        sql_nodes_deleted=body_wc.get("sql_nodes_deleted"),
        sql_edges_deleted=body_wc.get("sql_edges_deleted"),
    )

    # Decl / symbol rename
    orig_decl = decl_file.read_text(encoding="utf-8")
    decl_file.write_text(orig_decl + "\nexport function benchAddedDecl() { return 42; }\n")
    t0 = time.perf_counter()
    rdecl = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    decl_ms = (time.perf_counter() - t0) * 1000.0
    _log("decl_edit", decl_ms, sql_nodes_touched=rdecl.work_counts.get("sql_nodes_touched"))
    decl_file.write_text(orig_decl, encoding="utf-8")
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))

    # Rename symbol
    orig_tok = "computeItem_1" if cohort == "A" else "entry_0"
    new_tok = orig_tok + "_rn"
    decl_file.write_text(orig_decl.replace(orig_tok, new_tok), encoding="utf-8")
    t0 = time.perf_counter()
    rrn = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    rename_ms = (time.perf_counter() - t0) * 1000.0
    _log("rename", rename_ms, sql_nodes_touched=rrn.work_counts.get("sql_nodes_touched"))
    decl_file.write_text(orig_decl, encoding="utf-8")
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))

    # Add / Delete / Move / Alias
    add_file.write_text("export function BenchTmp() { return <span/>; }\n", encoding="utf-8")
    t0 = time.perf_counter()
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    add_ms = (time.perf_counter() - t0) * 1000.0
    _log("add", add_ms)

    add_file.unlink()
    t0 = time.perf_counter()
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    del_ms = (time.perf_counter() - t0) * 1000.0
    _log("delete", del_ms)

    if move_src.exists():
        move_src.rename(move_dst)
        t0 = time.perf_counter()
        sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
        move_ms = (time.perf_counter() - t0) * 1000.0
        move_dst.rename(move_src)
        sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
        _log("move", move_ms)
    else:
        move_ms = 0.0

    orig_alias = alias_file.read_text(encoding="utf-8")
    alias_file.write_text(
        '{"compilerOptions":{"baseUrl":".","paths":{"@bench/*":["src/*"]}}}', encoding="utf-8"
    )
    t0 = time.perf_counter()
    ral = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    alias_ms = (time.perf_counter() - t0) * 1000.0
    alias_file.write_text(orig_alias, encoding="utf-8")
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    _log("alias", alias_ms, payload_reused=ral.work_counts.get("payload_reused"))

    # Bulk 100-file edit/add
    bulk_dir.mkdir(parents=True, exist_ok=True)
    for b in range(100):
        (bulk_dir / f"b_{b}.ts").write_text(f"export const bv_{b} = {b};\n", encoding="utf-8")
    t0 = time.perf_counter()
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    bulk_ms = (time.perf_counter() - t0) * 1000.0
    _log("bulk_100", bulk_ms)
    for b in range(100):
        (bulk_dir / f"b_{b}.ts").unlink()
    bulk_dir.rmdir()
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))

    # Concurrent reader held during 1 edit
    with pin_snapshot(repo, cache_dir=cdir, validate_checksums=False) as old_s:
        body_file.write_text(orig_body + "\n# conc_reader_check\n", encoding="utf-8")
        t0 = time.perf_counter()
        rc = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
        conc_ms = (time.perf_counter() - t0) * 1000.0
        old_ok = old_s.generation < rc.generation
    body_file.write_text(orig_body, encoding="utf-8")
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    _log("concurrent_reader", conc_ms, old_snapshot_preserved=old_ok)

    # 100-query latency distribution inside warm handle
    with pin_snapshot(repo, cache_dir=cdir, validate_checksums=False) as s:
        terms = ["validate", "sendAction", "computeItem", "router", "handle", "Billing"]
        s_ms: list[float] = []
        sym_ms: list[float] = []
        h1_ms: list[float] = []
        h2_ms: list[float] = []
        src_ms: list[float] = []
        nids = [
            int(r[0])
            for r in s.conn.execute("SELECT node_id FROM nodes WHERE kind = 2 LIMIT 20").fetchall()
        ]
        paths = [str(r[0]) for r in s.conn.execute("SELECT path FROM files LIMIT 20").fetchall()]
        for i in range(100):
            qt = terms[i % len(terms)]
            t0 = time.perf_counter()
            search_lexical(s, qt, limit=20)
            s_ms.append((time.perf_counter() - t0) * 1000.0)
            t0 = time.perf_counter()
            find_symbol(s, qt, limit=20)
            sym_ms.append((time.perf_counter() - t0) * 1000.0)
        for i in range(50):
            if nids:
                nid = nids[i % len(nids)]
                t0 = time.perf_counter()
                neighbors(s, nid, limit=32)
                h1_ms.append((time.perf_counter() - t0) * 1000.0)
                t0 = time.perf_counter()
                traverse(s, [nid], depth=2, max_nodes=128)
                h2_ms.append((time.perf_counter() - t0) * 1000.0)
            if paths:
                t0 = time.perf_counter()
                read_source(s, paths[i % len(paths)])
                src_ms.append((time.perf_counter() - t0) * 1000.0)

    conn_ro = open_database(cdir / "index.db", readonly=True)
    try:
        bd = measure_cache_breakdown(cdir, conn_ro)
    finally:
        conn_ro.close()

    return {
        "cohort": cohort,
        "scale": scale,
        "pack_cas": pack_cas,
        "cold": cold,
        "isolated_reader": rdr,
        "noop_ms": _pct(noop_vals),
        "body_edit_ms": _pct(body_vals),
        "body_edit_work_counts": body_wc,
        "decl_edit_ms": round(decl_ms, 2),
        "rename_ms": round(rename_ms, 2),
        "add_ms": round(add_ms, 2),
        "delete_ms": round(del_ms, 2),
        "move_ms": round(move_ms, 2),
        "alias_ms": round(alias_ms, 2),
        "bulk_100_ms": round(bulk_ms, 2),
        "concurrent_reader_ms": round(conc_ms, 2),
        "queries": {
            "fts_search_100": _pct(s_ms),
            "symbol_lookup_100": _pct(sym_ms),
            "hop1_50": _pct(h1_ms),
            "hop2_50": _pct(h2_ms),
            "source_recover_50": _pct(src_ms),
        },
        "cache_apparent_bytes": bd["total_apparent_bytes"],
        "cache_allocated_bytes": bd["total_allocated_bytes"],
        "cache_files": bd["total_files"],
    }


def main() -> None:
    out_dir = Path("reports/phase01/v1.1")
    out_dir.mkdir(parents=True, exist_ok=True)
    commit_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    jsonl_path = out_dir / "timings.jsonl"
    bench_results: list[dict[str, Any]] = []
    real_results: list[dict[str, Any]] = []

    with jsonl_path.open("w", encoding="utf-8") as jfh:
        # Cohort A: 100, 500, 1000, 5000 (5 reps), 10000 (2 reps), 50000 (1 rep full matrix!)
        for scale, reps in ((100, 5), (500, 5), (1000, 5), (5000, 5), (10000, 2), (50000, 1)):
            with tempfile.TemporaryDirectory() as td:
                p = Path(td)
                repo = p / "repo"
                cdir = p / "cache"
                gen = generate_realistic_repository(repo, scale, seed=2026)
                print(
                    f"[Cohort A {scale}] generated {gen['actual_files']} "
                    f"files ({gen['total_bytes']} B)",
                    flush=True,
                )
                res = _run_scenario_matrix(
                    repo,
                    cdir,
                    "A",
                    scale,
                    reps=reps,
                    pack_cas=False,
                    jsonl_fh=jfh,
                    commit_sha=commit_sha,
                )
                res["generator"] = gen
                bench_results.append(res)
                print(
                    f"[Cohort A {scale}] cold={res['cold']['wall_ms']}ms "
                    f"noop_p50={res['noop_ms']['p50']}ms body_p50={res['body_edit_ms']['p50']}ms "
                    f"rdr_hwm={res['isolated_reader']['mem']['vm_hwm_bytes']/(1024*1024):.1f}MiB",
                    flush=True,
                )

        # Cohort B: 500, 5000 (realistic 2-5 KiB files, hubs, barrels, routes)
        for scale, reps in ((500, 5), (5000, 3)):
            with tempfile.TemporaryDirectory() as td:
                p = Path(td)
                repo = p / "repo"
                cdir = p / "cache"
                gen = generate_cohort_b_repository(repo, scale, seed=2027)
                print(
                    f"[Cohort B {scale}] generated {gen['actual_files']} "
                    f"files ({gen['total_bytes']} B)",
                    flush=True,
                )
                res = _run_scenario_matrix(
                    repo,
                    cdir,
                    "B",
                    scale,
                    reps=reps,
                    pack_cas=True,
                    jsonl_fh=jfh,
                    commit_sha=commit_sha,
                )
                res["generator"] = gen
                bench_results.append(res)
                print(
                    f"[Cohort B {scale}] cold={res['cold']['wall_ms']}ms "
                    f"noop_p50={res['noop_ms']['p50']}ms body_p50={res['body_edit_ms']['p50']}ms "
                    f"rdr_hwm={res['isolated_reader']['mem']['vm_hwm_bytes']/(1024*1024):.1f}MiB",
                    flush=True,
                )

        # Cohort C: 8 pinned real repositories
        manifest = json.loads(Path("benchmarks/manifests/real_repos.json").read_text())
        for spec in manifest["repositories"]:
            name = spec["name"]
            with tempfile.TemporaryDirectory() as td:
                p = Path(td)
                repo = p / name
                cdir = p / "cache"
                subprocess.run(
                    ["git", "clone", "--depth", "1", "--quiet", spec["url"], str(repo)],
                    check=True,
                    timeout=120,
                )
                head_sha = subprocess.check_output(
                    ["git", "rev-parse", "HEAD"], cwd=repo, text=True
                ).strip()
                cold = _isolated_cold_index(repo, cdir, pack_cas=False)
                t0 = time.perf_counter()
                rn = sync_workspace(
                    repo,
                    SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)),
                )
                noop_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                rdr = _isolated_reader_probe(repo, cdir, "error")
                with pin_snapshot(repo, cache_dir=cdir, validate_checksums=False) as snap:
                    refs_tier = dict(
                        Counter(
                            str(r[0])
                            for r in snap.conn.execute(
                                "SELECT resolution_status FROM refs"
                            ).fetchall()
                        )
                    )
                    te = int(
                        snap.conn.execute(
                            "SELECT COUNT(*) FROM edges WHERE trusted = 1"
                        ).fetchone()[0]
                    )
                    reconciled = compute_site_counts_reconciliation(
                        refs_tier, distinct_canonical_trusted_edges=te
                    )
                    sample_fp = snap.conn.execute(
                        "SELECT path FROM files "
                        "WHERE language IN ('python','javascript','typescript') LIMIT 1"
                    ).fetchone()
                body_edit_ms = 0.0
                if sample_fp is not None:
                    fp = repo / str(sample_fp[0])
                    orig = fp.read_bytes()
                    fp.write_bytes(orig + b"\n// m20_edit\n")
                    t0 = time.perf_counter()
                    sync_workspace(
                        repo,
                        SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)),
                    )
                    body_edit_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    fp.write_bytes(orig)

                rrec = {
                    "name": name,
                    "pinned_commit": spec["commit"],
                    "cloned_head": head_sha,
                    "matches_pinned": head_sha == spec["commit"],
                    "cold_ms": cold["wall_ms"],
                    "noop_ms": noop_ms,
                    "noop_ok": rn.noop,
                    "body_edit_ms": body_edit_ms,
                    "indexed_files": cold["indexed"],
                    "partial_files": cold["partial"],
                    "reader": rdr,
                    "site_reconciliation": reconciled,
                }
                real_results.append(rrec)
                jfh.write(
                    json.dumps(
                        {
                            "commit": commit_sha,
                            "cohort": "C",
                            "repo": name,
                            "scenario": "cold",
                            "wall_ms": cold["wall_ms"],
                            "noop_ms": noop_ms,
                            "body_edit_ms": body_edit_ms,
                            "vm_hwm_bytes": rdr["mem"]["vm_hwm_bytes"],
                        }
                    )
                    + "\n"
                )
                print(
                    f"[Real {name}] sha_ok={rrec['matches_pinned']} cold={cold['wall_ms']}ms "
                    f"noop={noop_ms}ms body={body_edit_ms}ms "
                    f"rdr_hwm={rdr['mem']['vm_hwm_bytes']/(1024*1024):.1f}MiB",
                    flush=True,
                )

    (out_dir / "m20_benchmarks.json").write_text(
        json.dumps({"commit": commit_sha, "runs": bench_results}, indent=2) + "\n"
    )
    (out_dir / "m20_real_repos.json").write_text(
        json.dumps({"commit": commit_sha, "repositories": real_results}, indent=2) + "\n"
    )
    print("DONE M20 BENCHMARKS")


if __name__ == "__main__":
    main()
