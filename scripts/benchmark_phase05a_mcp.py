#!/usr/bin/env python3
"""Phase 5A Aegis Cloud MCP profiling & concurrency benchmark.

Measures:
  - Cold indexing time in an isolated temp cache (never modifies/deletes the user's index).
    Default indexes a representative isolated copy (`--cold-subset`, default 1000 files)
    or pass `--cold-full` to index all 165K files into a temporary directory.
  - Warm query p50/p95 latency, serialized bytes, SQLite & graph traversal timings,
    and context packing overhead for all 7 MCP tools.
  - Sequential vs concurrent (ThreadPoolExecutor, workers=4/8) execution latency.
  - Steady RSS and peak RSS.
"""

from __future__ import annotations

import argparse
import json
import math
import resource
import shutil
import statistics
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.config import default_workspace_cache_dir
from ontograph.context_packing.budget import serialize_compact_json
from ontograph.context_packing.packers import (
    pack_codebase_context,
    pack_dependency_trace,
    pack_symbol_lookup,
    pack_task_context,
)
from ontograph.graph.traversal import neighbors_for_node
from ontograph.intelligence.symbols import SEMANTIC_DEPENDENCY_RELATIONS
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import (
    handle_expand_context,
    handle_find_symbol,
    handle_get_codebase_context,
    handle_get_index_status,
    handle_get_task_context,
    handle_locate_bug,
    handle_trace_dependencies,
)
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import (
    CodebaseContextArgs,
    ExpandContextArgs,
    FindSymbolArgs,
    IndexStatusArgs,
    LocateBugArgs,
    TaskContextArgs,
    TraceDependenciesArgs,
)

DEFAULT_WORKSPACE = Path(
    "/home/loki/Desktop/testing/ontograph_500k_suite/aegis-cloud"
)
DEFAULT_OUT = Path("reports/phase05/phase05a_benchmarks.json")


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, math.ceil((p / 100.0) * len(s)) - 1))
    return round(s[idx], 2)


def _stats(vals: list[float]) -> dict[str, float]:
    if not vals:
        return {"n": 0, "min_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0, "mean_ms": 0.0}
    return {
        "n": len(vals),
        "min_ms": round(min(vals), 2),
        "p50_ms": _pct(vals, 50),
        "p95_ms": _pct(vals, 95),
        "max_ms": round(max(vals), 2),
        "mean_ms": round(statistics.fmean(vals), 2),
    }


def _rss_mib() -> float:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024.0, 2)
    except OSError:
        pass
    return 0.0


def _doc_bytes(res: Any) -> tuple[dict[str, Any], int]:
    doc = (
        dict(res.structured_content)
        if res.structured_content is not None
        else json.loads(res.content[0].text)
    )
    return doc, len(serialize_compact_json(doc))


def _measure_cold_index(workspace: Path, *, full: bool, subset_files: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="ontograph_p5a_cold_") as td:
        tmp_root = Path(td)
        cache = tmp_root / "cache"
        target_ws = workspace
        mode = "full_repo"
        if not full:
            mode = f"isolated_subset_{subset_files}"
            target_ws = tmp_root / "repo_subset"
            target_ws.mkdir()
            copied = 0
            for p in sorted(workspace.rglob("*")):
                if not p.is_file():
                    continue
                rel = p.relative_to(workspace)
                if rel.name == "opencode.json":
                    continue
                dst = target_ws / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dst)
                copied += 1
                if copied >= subset_files:
                    break
        t0 = time.perf_counter()
        rep = sync(
            target_ws,
            SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache),
        )
        total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        db_bytes = (cache / "index.db").stat().st_size if (cache / "index.db").is_file() else 0
        return {
            "mode": mode,
            "isolated_cache": True,
            "existing_index_untouched": True,
            "indexed_files": rep.indexed_files,
            "partial_files": rep.partial_files,
            "symbols_count": rep.symbols_count,
            "trusted_edges": rep.distinct_canonical_edges,
            "index_db_mib": round(db_bytes / (1024 * 1024), 2),
            "wall_ms": total_ms,
            "stage_timings_ms": {k: round(v, 2) for k, v in rep.stage_timings_ms.items()},
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark OntoGraph MCP on Aegis Cloud.")
    parser.add_argument("--workspace", type=Path, default=DEFAULT_WORKSPACE)
    parser.add_argument("--cache-dir", type=Path, default=None)
    parser.add_argument("--iters", type=int, default=7)
    parser.add_argument("--cold-full", action="store_true")
    parser.add_argument("--cold-subset", type=int, default=500)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    ws = args.workspace.expanduser().resolve()
    cdir = args.cache_dir or default_workspace_cache_dir(ws)
    if not (cdir / "index.db").is_file():
        print(f"ERROR: index.db not found in {cdir}", file=sys.stderr)
        return 2

    cold_info = _measure_cold_index(ws, full=args.cold_full, subset_files=args.cold_subset)

    state = MCPAppState(
        MCPServerConfig(
            workspace=ws,
            cache_dir=cdir,
            default_bug_mode="light",
            default_budget="balanced",
        )
    )
    try:
        # Collect index table stats + stage microbenchmarks (read-only).
        snap, _st = state.open_snapshot(check_live=False)
        try:
            counts = {
                t: int(snap.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
                for t in ("files", "nodes", "edges", "refs")
            }
            t_sql0 = time.perf_counter()
            row = snap.conn.execute(
                "SELECT n.node_id, n.symbol_key FROM files f "
                "JOIN nodes n ON n.file_id = f.file_id "
                "WHERE f.path = ? AND n.kind = 2 LIMIT 1",
                ("backend/services/tag_service.py",),
            ).fetchone()
            sql_join_ms = round((time.perf_counter() - t_sql0) * 1000.0, 3)

            trav_ms: list[float] = []
            if row is not None and snap.graph is not None:
                nid = int(row[0])
                for _ in range(args.iters):
                    tt0 = time.perf_counter()
                    neighbors_for_node(
                        snap.graph,
                        nid,
                        direction="both",
                        relations=set(SEMANTIC_DEPENDENCY_RELATIONS),
                        limit=32,
                    )
                    trav_ms.append((time.perf_counter() - tt0) * 1000.0)
        finally:
            snap.close()

        # First-call (cold server cache) vs warm repeated calls.
        cold_tool_ms: dict[str, float] = {}
        warm_tools: dict[str, dict[str, Any]] = {}

        workloads: list[tuple[str, Any]] = [
            ("get_index_status", lambda: handle_get_index_status(state, IndexStatusArgs())),
            (
                "get_codebase_context",
                lambda: handle_get_codebase_context(state, CodebaseContextArgs()),
            ),
            (
                "get_task_context",
                lambda: handle_get_task_context(
                    state,
                    TaskContextArgs(
                        query=(
                            "cross-organization tag visibility leak: tags created by one "
                            "organization appear in another organization's data"
                        ),
                        intent="bug_localization",
                        limit=15,
                    ),
                ),
            ),
            (
                "locate_bug_light",
                lambda: handle_locate_bug(
                    state,
                    LocateBugArgs(
                        query=(
                            "tags created by one organization occasionally appear in another "
                            "organization's data cross-organization tenant isolation leak tag"
                        ),
                        mode="light",
                        limit=15,
                    ),
                ),
            ),
            (
                "find_symbol",
                lambda: handle_find_symbol(state, FindSymbolArgs(symbol="attach_audit_tags")),
            ),
            (
                "trace_dependencies_symbol",
                lambda: handle_trace_dependencies(
                    state,
                    TraceDependenciesArgs(
                        target="attach_audit_tags", direction="both", max_depth=3
                    ),
                ),
            ),
            (
                "trace_dependencies_file",
                lambda: handle_trace_dependencies(
                    state,
                    TraceDependenciesArgs(
                        target="backend/services/tag_service.py", direction="both", max_depth=3
                    ),
                ),
            ),
        ]

        sample_handle = ""
        for name, fn in workloads:
            t0 = time.perf_counter()
            r0 = fn()
            cold_tool_ms[name] = round((time.perf_counter() - t0) * 1000.0, 2)
            doc0, b0 = _doc_bytes(r0)
            if name == "find_symbol" and doc0.get("cont"):
                sample_handle = str(doc0["cont"][0])
            lats: list[float] = []
            for _ in range(args.iters):
                ts = time.perf_counter()
                fn()
                lats.append((time.perf_counter() - ts) * 1000.0)
            warm_tools[name] = {"bytes": b0, "status": doc0.get("st"), **_stats(lats)}

        if sample_handle:
            t0 = time.perf_counter()
            re0 = handle_expand_context(state, ExpandContextArgs(handle=sample_handle))
            cold_tool_ms["expand_context_symbol_neighbors"] = round(
                (time.perf_counter() - t0) * 1000.0, 2
            )
            ed0, eb0 = _doc_bytes(re0)
            elats: list[float] = []
            for _ in range(args.iters):
                ts = time.perf_counter()
                handle_expand_context(state, ExpandContextArgs(handle=sample_handle))
                elats.append((time.perf_counter() - ts) * 1000.0)
            warm_tools["expand_context_symbol_neighbors"] = {
                "bytes": eb0,
                "status": ed0.get("st"),
                **_stats(elats),
            }

        # Packing microbenchmarks (isolated from SQLite/traversal).
        ctx_obj = state.get_codebase_context_cached(check_live=False)
        tc_obj = state.intelligence.get_task_context(
            ws,
            "cross-organization tag leak",
            intent_override="bug_localization",
            use_bug_ranker=False,
            cache_dir=cdir,
        )
        sym_obj = state.intelligence.find_symbol(ws, "attach_audit_tags", cache_dir=cdir)
        tr_obj = state.intelligence.trace_dependencies(
            ws, "attach_audit_tags", direction="both", max_depth=3, cache_dir=cdir
        )
        packing_ms: dict[str, dict[str, float]] = {}
        for pname, pfn in (
            ("codebase_context", lambda: pack_codebase_context(ctx_obj, "balanced")),
            ("task_context", lambda: pack_task_context(tc_obj, "balanced")),
            ("symbol_lookup", lambda: pack_symbol_lookup(sym_obj, "balanced")),
            ("dependency_trace", lambda: pack_dependency_trace(tr_obj, "balanced")),
        ):
            plats: list[float] = []
            for _ in range(20):
                tp = time.perf_counter()
                pfn()
                plats.append((time.perf_counter() - tp) * 1000.0)
            packing_ms[pname] = _stats(plats)

        # Sequential vs concurrent mixed queries (8x find_symbol).
        concurrency: dict[str, Any] = {}
        t_seq0 = time.perf_counter()
        for _ in range(8):
            handle_find_symbol(state, FindSymbolArgs(symbol="attach_audit_tags"))
        concurrency["find_symbol_seq_8_ms"] = round((time.perf_counter() - t_seq0) * 1000.0, 2)
        for workers in (4, 8):
            t_c0 = time.perf_counter()
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [
                    ex.submit(
                        handle_find_symbol, state, FindSymbolArgs(symbol="attach_audit_tags")
                    )
                    for _ in range(8)
                ]
                for f in futs:
                    assert f.result().is_error is False
            concurrency[f"find_symbol_par_{workers}w_8req_ms"] = round(
                (time.perf_counter() - t_c0) * 1000.0, 2
            )

        steady_rss = _rss_mib()
    finally:
        state.close()

    peak_rss = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)
    report = {
        "schema_version": "ontograph-phase05a-bench-v1",
        "workspace": str(ws),
        "cache_dir": str(cdir),
        "index_counts": counts,
        "cold_index": cold_info,
        "microbenchmarks": {
            "sqlite_file_join_ms": sql_join_ms,
            "graph_semantic_neighbors_ms": _stats(trav_ms),
            "packing_ms": packing_ms,
        },
        "first_call_ms": cold_tool_ms,
        "warm_tools": warm_tools,
        "concurrency": concurrency,
        "memory": {
            "steady_rss_mib": steady_rss,
            "peak_rss_mib": peak_rss,
        },
        "zero_ml_loaded": {
            "torch_loaded": "torch" in sys.modules,
            "lightgbm_loaded": "lightgbm" in sys.modules,
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
