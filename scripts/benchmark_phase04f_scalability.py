"""Phase 4F scalability & concurrency benchmarks (100 -> 50,000 files + real OntoGraph repo).

Runs each tier in an isolated subprocess for accurate `VmHWM` peak RSS and immediate temp cleanup.
Explicitly distinguishes controlled synthetic scale fixtures from real-world quality evaluations.
Includes RAM safety check (`/proc/meminfo MemAvailable >= 2.0 GiB`) before large tiers.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
TIERS = (100, 1000, 5000, 10000, 25000, 50000)


def _mem_available_mib() -> float:
    p = Path("/proc/meminfo")
    if not p.is_file():
        return 16384.0
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 1024.0
    return 16384.0


def _vm_mib() -> dict[str, float]:
    out: dict[str, float] = {}
    p = Path("/proc/self/status")
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            for k in ("VmRSS", "VmHWM"):
                if line.startswith(f"{k}:"):
                    out[k] = round(int(line.split()[1]) / 1024.0, 2)
    return out


def _dir_size_bytes(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for fn in files:
            try:
                total += (Path(root) / fn).stat().st_size
            except OSError:
                continue
    return total


def _generate_synthetic_repo(root: Path, n_files: int) -> None:
    """Create a deterministic multi-package Python/TS synthetic repo of `n_files` files."""
    pkg_size = 50
    for i in range(n_files):
        pkg_idx = i // pkg_size
        pkg_dir = root / f"pkg_{pkg_idx:04d}"
        pkg_dir.mkdir(parents=True, exist_ok=True)
        if i % 4 == 0:
            prev_mod = f"mod_{i - 1:06d}" if i > 0 and (i - 1) // pkg_size == pkg_idx else ""
            imp = f"from . import {prev_mod}\n" if prev_mod else ""
            call = (
                f"    return {prev_mod}.helper_{i - 1:06d}(x) + {i}\n"
                if prev_mod
                else f"    return x + {i}\n"
            )
            (pkg_dir / f"mod_{i:06d}.py").write_text(
                f"{imp}def fn_{i:06d}(x: int) -> int:\n{call}",
                encoding="utf-8",
            )
        elif i % 4 == 3:
            (pkg_dir / f"svc_{i:06d}.ts").write_text(
                f"export function svc_{i:06d}(id: string): string {{ return id + '_{i}'; }}\n",
                encoding="utf-8",
            )
        else:
            (pkg_dir / f"mod_{i:06d}.py").write_text(
                f"def helper_{i:06d}(v: int) -> int:\n    return v * 2 + {i % 7}\n",
                encoding="utf-8",
            )


def _stats(vals: list[float]) -> dict[str, float]:
    arr = np.asarray(vals, dtype=np.float64)
    return {
        "n": int(arr.size),
        "p50_ms": round(float(np.percentile(arr, 50)), 2),
        "p95_ms": round(float(np.percentile(arr, 95)), 2),
        "max_ms": round(float(arr.max()), 2),
    }


def _worker_tier(label: str, n_files: int, use_real_self: bool, trials: int) -> dict[str, Any]:
    from mcp import Client, StdioServerParameters

    from ontograph.api import IndexPolicy, SyncOptions, get_index_status, sync
    from ontograph.context_packing.budget import serialize_compact_json
    from ontograph.mcp.config import MCPServerConfig
    from ontograph.mcp.server import build_mcp_server

    avail = _mem_available_mib()
    if avail < 2048.0:
        return {"label": label, "status": "STOPPED_LOW_MEM", "mem_available_mib": round(avail, 1)}

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        if use_real_self:
            repo = REPO_ROOT
            target_sym = "WorkspaceJail"
            query = "context budget validation"
            kind = "real_repo"
        else:
            repo = td_path / "repo"
            repo.mkdir()
            t_gen = time.perf_counter()
            _generate_synthetic_repo(repo, n_files)
            gen_ms = round((time.perf_counter() - t_gen) * 1000.0, 2)
            target_sym = f"fn_{max(0, (n_files // 2) - ((n_files // 2) % 4)):06d}"
            query = f"helper_{max(1, n_files // 3):06d}"
            kind = "synthetic_scale_stress"

        cache = td_path / "cache"
        t0 = time.perf_counter()
        rep = sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
        cold_index_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        storage_bytes = _dir_size_bytes(cache)
        st = get_index_status(repo, cache_dir=cache, check_live=False)

        # Incremental test (synthetic only so we never mutate real OntoGraph repo!)
        inc_ms: dict[str, float] = {}
        freshness_ok: bool | None = None
        if not use_real_self:
            added = repo / "pkg_0000" / "added_probe.py"
            added.write_text("def added_probe_fn():\n    return 42\n", encoding="utf-8")
            t1 = time.perf_counter()
            sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
            inc_ms["add_ms"] = round((time.perf_counter() - t1) * 1000.0, 2)

            added.write_text("def added_probe_fn():\n    return 99\n", encoding="utf-8")
            t1 = time.perf_counter()
            sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
            inc_ms["modify_ms"] = round((time.perf_counter() - t1) * 1000.0, 2)

            renamed = repo / "pkg_0000" / "renamed_probe.py"
            added.rename(renamed)
            t1 = time.perf_counter()
            sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
            inc_ms["rename_ms"] = round((time.perf_counter() - t1) * 1000.0, 2)

            renamed.unlink()
            t1 = time.perf_counter()
            sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
            inc_ms["delete_ms"] = round((time.perf_counter() - t1) * 1000.0, 2)

            # Verify live freshness detects drift after an unsynced edit
            if n_files <= 10000:
                probe_f = repo / "pkg_0000" / "mod_000000.py"
                orig_txt = probe_f.read_text(encoding="utf-8")
                probe_f.write_text(orig_txt + "\n# drift\n", encoding="utf-8")
                st_dirty = get_index_status(repo, cache_dir=cache, check_live=True)
                freshness_ok = st_dirty["freshness"] == "stale" and st_dirty["dirty_count"] >= 1
                probe_f.write_text(orig_txt, encoding="utf-8")
                sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))

        # Cold STDIO startup on tiers <= 5,000 files
        cold_stdio_ms: float | None = None
        if n_files <= 5000:
            params = StdioServerParameters(
                command=sys.executable,
                args=[
                    "-m",
                    "ontograph.cli",
                    "serve",
                    "--workspace",
                    str(repo),
                    "--cache-dir",
                    str(cache),
                    "--transport",
                    "stdio",
                ],
            )

            async def _stdio_start() -> float:
                ts = time.perf_counter()
                async with Client(params, mode="auto") as c:
                    await c.list_tools()
                return round((time.perf_counter() - ts) * 1000.0, 2)

            cold_stdio_ms = asyncio.run(_stdio_start())

        # Warm MCP tool latencies across all 7 tools + 100% budget compliance check
        cfg = MCPServerConfig(workspace=repo, cache_dir=cache)
        srv, app_state = build_mcp_server(cfg)
        n_tr = max(3, trials if n_files <= 5000 else 5)
        budget_ok = 0
        budget_total = 0

        async def _bench_tools() -> dict[str, dict[str, float]]:
            nonlocal budget_ok, budget_total
            out_lats: dict[str, list[float]] = {
                k: []
                for k in (
                    "get_index_status",
                    "get_codebase_context",
                    "get_task_context",
                    "find_symbol",
                    "trace_dependencies",
                    "locate_bug_light",
                    "expand_context",
                )
            }
            async with Client(srv, mode="auto") as c:
                # Warm once & grab expansion handle
                r_tc = await c.call_tool("get_task_context", {"query": query})
                handle = (r_tc.structured_content or {}).get("cont", [None])[0]
                for _ in range(n_tr):
                    calls: list[tuple[str, str, dict[str, Any]]] = [
                        ("get_index_status", "get_index_status", {}),
                        ("get_codebase_context", "get_codebase_context", {}),
                        ("get_task_context", "get_task_context", {"query": query}),
                        ("find_symbol", "find_symbol", {"symbol": target_sym}),
                        (
                            "trace_dependencies",
                            "trace_dependencies",
                            {"target": target_sym, "max_depth": 2},
                        ),
                        (
                            "locate_bug_light",
                            "locate_bug",
                            {"query": query, "mode": "light"},
                        ),
                    ]
                    if handle:
                        calls.append(("expand_context", "expand_context", {"handle": handle}))
                    for key, tname, targs in calls:
                        ts = time.perf_counter()
                        res = await c.call_tool(tname, targs)
                        out_lats[key].append((time.perf_counter() - ts) * 1000.0)
                        doc = res.structured_content or {}
                        tok = doc.get("tok", {})
                        raw_b = len(serialize_compact_json(doc))
                        budget_total += 1
                        if (
                            tok.get("b") == raw_b
                            and tok.get("b", 999999) <= tok.get("bcap", 0)
                            and tok.get("t", 999999) <= tok.get("tcap", 0)
                        ):
                            budget_ok += 1
            return {k: _stats(v) for k, v in out_lats.items() if v}

        tool_stats = asyncio.run(_bench_tools())

        # Concurrency matrix (1, 2, 4, 8, 16 on <= 10K; 1, 4, 8 on 25K/50K)
        conc_levels = (1, 2, 4, 8, 16) if n_files <= 10000 else (1, 4, 8)
        conc_out: dict[str, Any] = {}
        for cn in conc_levels:
            def _one(_idx: int) -> float:
                ts = time.perf_counter()
                r = app_state.intelligence.find_symbol(repo, target_sym, cache_dir=cache)
                assert r.workspace_id
                return (time.perf_counter() - ts) * 1000.0

            tc0 = time.perf_counter()
            with ThreadPoolExecutor(max_workers=cn) as ex:
                qlats = list(ex.map(_one, range(cn)))
            wall_ms = (time.perf_counter() - tc0) * 1000.0
            conc_out[str(cn)] = {
                "wall_ms": round(wall_ms, 2),
                "throughput_rps": round(cn / max(0.0001, wall_ms / 1000.0), 1),
                "max_req_ms": round(max(qlats), 2),
                "avg_req_ms": round(sum(qlats) / len(qlats), 2),
            }

        res_dict: dict[str, Any] = {
            "label": label,
            "kind": kind,
            "status": "OK",
            "target_files": n_files if not use_real_self else int(st["indexed_files"]),
            "indexed_files": int(st["indexed_files"]),
            "partial_files": int(st["partial_files"]),
            "failed_files": int(st["failed_files"]),
            "excluded_entries": int(st["excluded_entries"]),
            "extraction_coverage_pct": round(
                100.0 * int(st["parsed_files"]) / max(1, int(st["indexed_files"])), 2
            ),
            "nodes_total": sum(st["nodes"].values()),
            "distinct_trusted_edges": int(st["distinct_canonical_edges"]),
            "storage_mib": round(storage_bytes / (1024.0 * 1024.0), 3),
            "cold_index_ms": cold_index_ms,
            "incremental_sync": inc_ms,
            "live_freshness_detected_stale": freshness_ok,
            "cold_stdio_startup_ms": cold_stdio_ms,
            "warm_tools_ms": tool_stats,
            "concurrency_find_symbol": conc_out,
            "budget_compliance_pct": round(100.0 * budget_ok / max(1, budget_total), 2),
            "memory_mib": _vm_mib(),
            "noop_check": rep.noop,
        }
        if not use_real_self:
            res_dict["synthetic_gen_ms"] = gen_ms
        return res_dict


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", action="store_true")
    ap.add_argument("--label", default="")
    ap.add_argument("--n-files", type=int, default=100)
    ap.add_argument("--real-self", action="store_true")
    ap.add_argument("--trials", type=int, default=10)
    args = ap.parse_args()

    if args.worker:
        res = _worker_tier(args.label, args.n_files, args.real_self, args.trials)
        print("__JSON_RESULT__" + json.dumps(res))
        return 0

    results: list[dict[str, Any]] = []
    # 1. Real OntoGraph repository
    jobs: list[tuple[str, int, bool, int]] = [("ontograph_real_400f", 400, True, 12)]
    for n in TIERS:
        jobs.append((f"synthetic_{n}f", n, False, 10 if n <= 1000 else 5))

    for label, n_files, real_self, trials in jobs:
        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--worker",
            "--label",
            label,
            "--n-files",
            str(n_files),
            "--trials",
            str(trials),
        ]
        if real_self:
            cmd.append("--real-self")
        print(f"Running {label}...", flush=True)
        timeout_s = 120 if n_files <= 5000 else (300 if n_files <= 25000 else 600)
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout_s, check=False
            )
            marker = "__JSON_RESULT__"
            found = [ln for ln in proc.stdout.splitlines() if ln.startswith(marker)]
            if proc.returncode == 0 and found:
                row = json.loads(found[-1][len(marker) :])
                results.append(row)
                print(
                    f"  OK {label}: idx={row.get('cold_index_ms')}ms "
                    f"rss={row.get('memory_mib', {}).get('VmHWM')}MiB "
                    f"disk={row.get('storage_mib')}MiB "
                    f"conc8={row.get('concurrency_find_symbol', {}).get('8', {}).get('wall_ms')}ms",
                    flush=True,
                )
            else:
                results.append(
                    {
                        "label": label,
                        "status": "FAILED",
                        "rc": proc.returncode,
                        "stderr_tail": proc.stderr[-500:],
                    }
                )
                print(f"  FAILED {label}: rc={proc.returncode}", flush=True)
        except subprocess.TimeoutExpired:
            results.append({"label": label, "status": "TIMEOUT", "timeout_s": timeout_s})
            print(f"  TIMEOUT {label} ({timeout_s}s)", flush=True)
        shutil.rmtree(Path("/tmp/ontograph_scale_unused"), ignore_errors=True)

    out_path = REPO_ROOT / "reports" / "phase04" / "phase04f_scalability.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "hardware": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "cpu_threads": os.cpu_count(),
            "mem_available_start_mib": round(_mem_available_mib(), 1),
        },
        "note": (
            "Synthetic tiers (`synthetic_*f`) stress-test indexing, graph storage, RSS, "
            "freshness, and MCP latency only — they are NOT real-world retrieval-quality "
            "benchmarks."
        ),
        "tiers": results,
    }
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"WROTE {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
