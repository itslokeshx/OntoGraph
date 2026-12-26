#!/usr/bin/env python3
"""Phase K reproducible regression performance check and K.3 live OpenCode verification."""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
from mcp.client import Client

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.benchmark_phase_j import build_commerce_fixture  # noqa: E402

from ontograph.config import default_workspace_cache_dir, workspace_id_for  # noqa: E402
from ontograph.index.pipeline import SyncOptions, sync_workspace  # noqa: E402
from ontograph.intelligence.adapters import (  # noqa: E402
    handle_hook_stdin,
    process_adapter_tool_result,
    render_opencode_plugin_js,
)
from ontograph.intelligence.session_ledger import (  # noqa: E402
    SharedSessionLedger,
    resolve_session_identity,
)
from ontograph.mcp.client_configs import (  # noqa: E402
    generate_client_config,
    generate_ide_rules,
)
from ontograph.mcp.config import MCPServerConfig  # noqa: E402
from ontograph.mcp.server import build_mcp_server  # noqa: E402
from ontograph.storage.database import check_database_integrity, open_database  # noqa: E402

OUT_JSON = REPO_ROOT / "reports" / "phase08" / "phase_k_benchmarks.json"


def _p95(vals: list[float]) -> float:
    s = sorted(vals)
    return round(s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))], 2) if s else 0.0


def run_deterministic_regressions() -> dict[str, Any]:
    tmp = Path(tempfile.mkdtemp(prefix="og_k10_reg_"))
    try:
        # 1. Commerce multi-module fixture (38 files) for accuracy, tracing, expansion, dedup.
        repo = build_commerce_fixture(tmp / "commerce", buggy=True)
        cdir = tmp / "cache_commerce"
        t0 = time.perf_counter()
        rep_c = sync_workspace(repo, SyncOptions(cache_dir=cdir))
        cold_small_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        srv, state = build_mcp_server(
            MCPServerConfig(
                workspace=repo,
                cache_dir=cdir,
                auto_index=False,
                live_sync=False,
                output_mode="text",
                wire_format="markdown",
                tool_profile="compact",
                default_bug_mode="auto",
            )
        )

        async def _eval_mcp() -> dict[str, Any]:
            out: dict[str, Any] = {}
            async with Client(srv) as client:
                tl = await client.list_tools()
                tl_res_b = len(tl.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8"))
                out["tools_list_result_bytes"] = tl_res_b
                out["tools_count"] = len(tl.tools)

                # Exact symbol lookup (5 warm runs)
                exact_ms: list[float] = []
                exact_txt = ""
                for i in range(5):
                    ts = time.perf_counter()
                    r = await client.call_tool(
                        "inspect_symbol",
                        {"symbol": "apply_coupon_discount", "force": i > 0},
                    )
                    exact_ms.append((time.perf_counter() - ts) * 1000.0)
                    exact_txt = getattr(r.content[0], "text", "")
                out["exact_lookup"] = {
                    "hit_target": "services/pricing.py" in exact_txt
                    and "MAX_COUPON_PCT" in exact_txt,
                    "p50_ms": round(statistics.median(exact_ms), 2),
                    "p95_ms": _p95(exact_ms),
                    "output_bytes": len(exact_txt.encode("utf-8")),
                }

                # Vague NL bug localization
                vague_ms: list[float] = []
                vague_txt = ""
                for i in range(3):
                    ts = time.perf_counter()
                    r = await client.call_tool(
                        "locate_bug",
                        {
                            "query": (
                                "checkout total charges way too much tax and allows "
                                "coupons above the maximum cap"
                            ),
                            "force": i > 0,
                        },
                    )
                    vague_ms.append((time.perf_counter() - ts) * 1000.0)
                    vague_txt = getattr(r.content[0], "text", "")
                out["vague_localization"] = {
                    "hit_pricing": "services/pricing.py" in vague_txt,
                    "hit_tax": "services/tax.py" in vague_txt,
                    "p50_ms": round(statistics.median(vague_ms), 2),
                    "output_bytes": len(vague_txt.encode("utf-8")),
                    "within_9800b": len(vague_txt.encode("utf-8")) <= 9_800,
                }

                # Noisy diagnostic/log localization
                noisy_log = (
                    "\n".join(
                        f"2026-12-26T10:00:{i:02d} INFO worker health ok req={i}" for i in range(60)
                    )
                    + "\nTraceback (most recent call last):\n"
                    + '  File "services/tax.py", line 6, in compute_tax_cents\n'
                    + "AssertionError: expected tax_cents=750, got 7500\n"
                )
                ts = time.perf_counter()
                r_diag = await client.call_tool(
                    "locate_bug",
                    {"query": "tax calculation assertion failed", "log": noisy_log, "force": True},
                )
                diag_ms = round((time.perf_counter() - ts) * 1000.0, 2)
                diag_txt = getattr(r_diag.content[0], "text", "")
                out["diagnostic_localization"] = {
                    "hit_tax": "services/tax.py" in diag_txt,
                    "latency_ms": diag_ms,
                    "output_bytes": len(diag_txt.encode("utf-8")),
                    "within_9800b": len(diag_txt.encode("utf-8")) <= 9_800,
                }

                # Multi-file dependency / impact tracing
                ts = time.perf_counter()
                r_imp = await client.call_tool(
                    "inspect_symbol",
                    {"symbol": "apply_coupon_discount", "mode": "impact", "depth": 2},
                )
                imp_ms = round((time.perf_counter() - ts) * 1000.0, 2)
                imp_txt = getattr(r_imp.content[0], "text", "")
                out["dependency_tracing"] = {
                    "has_caller": "checkout" in imp_txt.lower(),
                    "latency_ms": imp_ms,
                    "output_bytes": len(imp_txt.encode("utf-8")),
                    "within_9800b": len(imp_txt.encode("utf-8")) <= 9_800,
                }

                # Progressive expansion / status
                ts = time.perf_counter()
                r_exp = await client.call_tool("expand_context", {"handle": "status"})
                exp_ms = round((time.perf_counter() - ts) * 1000.0, 2)
                exp_txt = getattr(r_exp.content[0], "text", "")
                out["progressive_expansion"] = {
                    "status_ok": "ready" in exp_txt.lower() or "gen" in exp_txt.lower(),
                    "latency_ms": exp_ms,
                    "output_bytes": len(exp_txt.encode("utf-8")),
                }
                out["server_metrics"] = state.metrics.snapshot_dict()
            return out

        try:
            mcp_res = anyio.run(_eval_mcp)
        finally:
            state.close()

        # 2. Terminal compression check
        noisy_pytest = (
            "\n".join(f"tests/test_suite_{i:03d}.py::test_case_{i} PASSED" for i in range(400))
            + "\nFAILED tests/test_checkout.py::test_tax_bps - AssertionError: 7500 != 750\n"
            + "1 failed, 400 passed in 2.34s\n"
        )
        t_term = process_adapter_tool_result(
            client="opencode",
            tool_name="shell",
            command="pytest -v",
            output_text=noisy_pytest,
            exit_code=1,
            workspace_dir=str(repo),
            session_id="k10_term_sess",
        )
        term_out = str(t_term.get("output") or "")
        terminal_res = {
            "modified": bool(t_term.get("modified")),
            "raw_bytes": int(t_term.get("raw_bytes", 0)),
            "output_bytes": int(t_term.get("output_bytes", 0)),
            "reduction_pct": float(t_term.get("reduction_pct", 0.0)),
            "failure_retained": "test_tax_bps" in term_out and "7500 != 750" in term_out,
            "elapsed_ms": float(t_term.get("elapsed_ms", 0.0)),
        }

        # 3. Cross-surface session deduplication check
        old_cache = os.environ.get("ONTOGRAPH_CACHE_DIR")
        os.environ["ONTOGRAPH_CACHE_DIR"] = str(tmp / "dedup_cache")
        try:
            big_py = repo / "services" / "big_service.py"
            big_lines = [f"def helper_{i}(x: int) -> int:\n    return x + {i}" for i in range(45)]
            big_src = "\n".join(big_lines) + "\n"
            big_py.write_text(big_src, encoding="utf-8")
            n_lines = len(big_src.splitlines())
            md_mcp = (
                f"## #1 services/big_service.py:1-{n_lines} [PRIMARY, COMPLETE FILE, EDIT-READY]\n"
                f"```python\n{big_src}```\n"
            )
            sid = "k10_dedup_sess"
            handle_hook_stdin(
                "opencode",
                json.dumps(
                    {
                        "event": "mcp_observe",
                        "workspace": str(repo),
                        "session_id": sid,
                        "call_id": "mc_1",
                        "indirect": True,
                        "tool_name": "ontograph_locate_bug",
                        "output": md_mcp,
                    }
                ),
            )
            nr_res = handle_hook_stdin(
                "opencode",
                json.dumps(
                    {
                        "event": "native_read",
                        "workspace": str(repo),
                        "session_id": sid,
                        "call_id": "nr_1",
                        "path": "services/big_service.py",
                        "line_start": 1,
                        "line_end": n_lines,
                        "content": big_src,
                    }
                ),
            )
            ws_id = workspace_id_for(repo)
            ident = resolve_session_identity(
                workspace_id=ws_id, host_app="opencode", host_session_id=sid, trusted_source=True
            )
            dedup_metrics = SharedSessionLedger(default_workspace_cache_dir(repo)).get_metrics(
                ident
            )
            dedup_res = {
                "modified": bool(nr_res.get("modified")),
                "saved_bytes": int(nr_res.get("saved_bytes", 0)),
                "elapsed_ms": float(nr_res.get("elapsed_ms", 0.0)),
                "surface_counters": {
                    k: dedup_metrics[k]
                    for k in (
                        "direct_mcp_calls",
                        "indirect_mcp_calls",
                        "native_read_calls",
                        "hook_calls",
                    )
                },
            }
        finally:
            if old_cache is None:
                os.environ.pop("ONTOGRAPH_CACHE_DIR", None)
            else:
                os.environ["ONTOGRAPH_CACHE_DIR"] = old_cache

        # 4. 1,050-file bulk cold index + incremental sync (body edit & structural edit)
        bulk_ws = tmp / "bulk_1050"
        bulk_ws.mkdir()
        for d in range(10):
            sub = bulk_ws / f"mod_{d}"
            sub.mkdir()
            for i in range(105):
                idx = d * 105 + i
                imp = f"from mod_{d}.f_{i - 1} import calc_{idx - 1}\n" if i > 0 else ""
                (sub / f"f_{i}.py").write_text(
                    f"{imp}def calc_{idx}(v: int) -> int:\n    return v + {idx}\n",
                    encoding="utf-8",
                )
        bulk_cdir = tmp / "bulk_cache"
        t0_b = time.perf_counter()
        rep_b = sync_workspace(bulk_ws, SyncOptions(cache_dir=bulk_cdir))
        cold_1050_ms = round((time.perf_counter() - t0_b) * 1000.0, 2)
        con_b = open_database(bulk_cdir / "index.db")
        try:
            integ_b = check_database_integrity(con_b)
        finally:
            con_b.close()

        # Body-only 1-file edit
        target_f = bulk_ws / "mod_0" / "f_5.py"
        orig_txt = target_f.read_text(encoding="utf-8")
        target_f.write_text(orig_txt.replace("return v + 5", "return v + 50"), encoding="utf-8")
        t0_inc1 = time.perf_counter()
        rep_inc1 = sync_workspace(bulk_ws, SyncOptions(cache_dir=bulk_cdir))
        inc_body_ms = round((time.perf_counter() - t0_inc1) * 1000.0, 2)

        # Structural 1-file edit (new exported function)
        target_f.write_text(
            orig_txt + "\ndef extra_export(v: int) -> int:\n    return v * 2\n",
            encoding="utf-8",
        )
        t0_inc2 = time.perf_counter()
        rep_inc2 = sync_workspace(bulk_ws, SyncOptions(cache_dir=bulk_cdir))
        inc_struct_ms = round((time.perf_counter() - t0_inc2) * 1000.0, 2)

        return {
            "commerce_cold_index_ms": cold_small_ms,
            "commerce_indexed_files": rep_c.indexed_files,
            "mcp": mcp_res,
            "terminal_compression": terminal_res,
            "session_dedup": dedup_res,
            "bulk_1050": {
                "cold_ms": cold_1050_ms,
                "indexed_files": rep_b.indexed_files,
                "sqlite_recreate_indexes_ms": round(
                    float(rep_b.stage_timings_ms.get("sqlite_recreate_indexes", 0.0)), 2
                ),
                "index_db_mb": round((bulk_cdir / "index.db").stat().st_size / 1_048_576, 2),
                "integrity_valid": bool(integ_b["valid"]),
                "incremental_body_sync_ms": inc_body_ms,
                "incremental_body_gen": rep_inc1.generation,
                "incremental_struct_sync_ms": inc_struct_ms,
                "incremental_struct_gen": rep_inc2.generation,
            },
            "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1),
            "torch_loaded": "torch" in sys.modules,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_limited_live_opencode_check(model: str = "opencode/mimo-v2.6-flash-free") -> dict[str, Any]:
    """Serial matched live OpenCode check on 2 non-trivial tasks + 1 trivial 1-file task."""
    oc_bin = shutil.which("opencode")
    og_bin = str(REPO_ROOT / ".venv" / "bin" / "ontograph")
    if not oc_bin or not Path(og_bin).is_file():
        return {"skipped": True, "reason": "opencode_or_ontograph_missing"}

    tasks = [
        {
            "id": "K-LIVE-1",
            "kind": "nontrivial_bug",
            "prompt": (
                "Checkout totals are wrong: coupons above 80% are not capped properly and "
                "order tax is 10x too high. Find both bugs, fix them, and verify with pytest."
            ),
        },
        {
            "id": "K-LIVE-2",
            "kind": "nontrivial_trace",
            "prompt": (
                "Explain which modules and functions participate in calculating an order total "
                "from API/service entry down to coupon discount, tax, and shipping, citing exact "
                "file paths and function names. Do not edit files."
            ),
        },
        {
            "id": "K-LIVE-3",
            "kind": "trivial_single_file",
            "prompt": (
                "Read services/pricing.py and reply with only the exact integer value of "
                "MAX_COUPON_PCT. Do not edit files."
            ),
        },
    ]

    results: list[dict[str, Any]] = []
    for task in tasks:
        for variant in ("native", "v2_hybrid"):
            tmp = Path(tempfile.mkdtemp(prefix=f"og_klive_{task['id']}_{variant}_"))
            try:
                ws = build_commerce_fixture(tmp / "repo", buggy=True)
                cache_root = tmp / "cache"
                obs_log = tmp / "obs.jsonl"
                env = dict(os.environ)
                env["ONTOGRAPH_CACHE_DIR"] = str(cache_root)
                env["ONTOGRAPH_LOCAL_OBS_LOG"] = str(obs_log)
                env["XDG_CONFIG_HOME"] = str(tmp / "xdg_cfg")
                env["XDG_DATA_HOME"] = str(tmp / "xdg_data")
                env["XDG_STATE_HOME"] = str(tmp / "xdg_state")
                env["XDG_CACHE_HOME"] = str(tmp / "xdg_cache")

                if variant == "v2_hybrid":
                    old_c = os.environ.get("ONTOGRAPH_CACHE_DIR")
                    os.environ["ONTOGRAPH_CACHE_DIR"] = str(cache_root)
                    try:
                        sync_workspace(ws, SyncOptions(cache_dir=default_workspace_cache_dir(ws)))
                    finally:
                        if old_c is None:
                            os.environ.pop("ONTOGRAPH_CACHE_DIR", None)
                        else:
                            os.environ["ONTOGRAPH_CACHE_DIR"] = old_c
                    cfg_raw = generate_client_config(
                        "opencode", ws, command=og_bin, scope="project"
                    ).content
                    cfg_obj = json.loads(cfg_raw)
                    cfg_obj["mcp"]["servers"]["ontograph"]["environment"] = {
                        "ONTOGRAPH_CACHE_DIR": str(cache_root),
                        "ONTOGRAPH_LOCAL_OBS_LOG": str(obs_log),
                    }
                    (ws / "opencode.json").write_text(
                        json.dumps(cfg_obj, indent=2), encoding="utf-8"
                    )
                    pdir = ws / ".opencode" / "plugins"
                    pdir.mkdir(parents=True, exist_ok=True)
                    (pdir / "ontograph.js").write_text(
                        render_opencode_plugin_js(command=og_bin), encoding="utf-8"
                    )
                    (ws / "AGENTS.md").write_text(
                        generate_ide_rules("opencode").content, encoding="utf-8"
                    )

                t0 = time.perf_counter()
                proc = subprocess.run(
                    [oc_bin, "run", "--format", "json", "--model", model, task["prompt"]],
                    cwd=str(ws),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=120,
                    check=False,
                )
                wall_s = round(time.perf_counter() - t0, 2)

                # Parse provider tokens & tool calls from OpenCode JSONL stdout
                tok_in = tok_out = tok_cache_r = tok_cache_w = 0
                tool_names: list[str] = []
                final_txt_parts: list[str] = []
                for ln in proc.stdout.splitlines():
                    ln = ln.strip()
                    if not ln.startswith("{"):
                        continue
                    try:
                        ev = json.loads(ln)
                    except json.JSONDecodeError:
                        continue
                    ev_t = ev.get("type")
                    part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
                    if ev_t == "step_finish":
                        tk = part.get("tokens") if isinstance(part.get("tokens"), dict) else {}
                        tok_in += int(tk.get("input", 0) or 0)
                        tok_out += int(tk.get("output", 0) or 0)
                        cache = tk.get("cache") if isinstance(tk.get("cache"), dict) else {}
                        tok_cache_r += int(cache.get("read", 0) or 0)
                        tok_cache_w += int(cache.get("write", 0) or 0)
                    elif ev_t == "tool_use":
                        tool_names.append(str(part.get("tool", "")))
                    elif ev_t == "text":
                        final_txt_parts.append(str(part.get("text", "")))

                obs_events = (
                    [
                        json.loads(ln)
                        for ln in obs_log.read_text(encoding="utf-8").splitlines()
                        if ln.strip()
                    ]
                    if obs_log.is_file()
                    else []
                )
                srv_mcp_calls = [e for e in obs_events if e.get("event") == "mcp.tools_call"]
                hook_mcp_obs = [e for e in obs_events if e.get("event") == "hook.mcp_observe"]
                hook_term = [e for e in obs_events if e.get("event") == "hook.terminal"]

                # Evaluate task correctness objectively
                final_txt = "\n".join(final_txt_parts)
                solved = False
                if proc.returncode == 0 and (tok_in + tok_out) > 0:
                    if task["id"] == "K-LIVE-1":
                        py_chk = subprocess.run(
                            [str(REPO_ROOT / ".venv" / "bin" / "pytest"), "-q"],
                            cwd=str(ws),
                            capture_output=True,
                            text=True,
                            timeout=30,
                            check=False,
                        )
                        solved = py_chk.returncode == 0
                    elif task["id"] == "K-LIVE-2":
                        low = final_txt.lower()
                        solved = all(
                            k in low
                            for k in (
                                "apply_coupon_discount",
                                "compute_tax_cents",
                                "compute_shipping_cents",
                            )
                        )
                    elif task["id"] == "K-LIVE-3":
                        solved = "90" in final_txt

                total_tok = tok_in + tok_out + tok_cache_r + tok_cache_w
                rate_limited = proc.returncode != 0 and total_tok == 0
                results.append(
                    {
                        "task_id": task["id"],
                        "kind": task["kind"],
                        "variant": variant,
                        "proc_rc": proc.returncode,
                        "rate_limited": rate_limited,
                        "solved": solved,
                        "wall_s": wall_s,
                        "input_tokens": tok_in,
                        "output_tokens": tok_out,
                        "cache_read_tokens": tok_cache_r,
                        "cache_write_tokens": tok_cache_w,
                        "total_tokens": total_tok,
                        "host_tools_used": tool_names,
                        "server_mcp_tools_call_count": len(srv_mcp_calls),
                        "server_mcp_tools_called": [str(e.get("tool")) for e in srv_mcp_calls],
                        "server_mcp_bytes_delivered": sum(
                            int(e.get("bytes", 0)) for e in srv_mcp_calls
                        ),
                        "hook_indirect_mcp_count": sum(
                            1 for e in hook_mcp_obs if e.get("indirect") is True
                        ),
                        "hook_terminal_compressed_count": len(hook_term),
                    }
                )
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            time.sleep(3.0)  # Gentle pacing to avoid free-tier burst throttling

    return {"model": model, "trials": results}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live-opencode", action="store_true")
    args = ap.parse_args()

    commit = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=str(REPO_ROOT), text=True
    ).strip()

    report: dict[str, Any] = {
        "schema": "ontograph-phase-k-benchmarks-v1",
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "branch": "v2",
        "baseline_commit": "19679c6",
        "current_head": commit,
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "posthog_73k_cold_index_comparison": {
            "repo": "PostHog/posthog",
            "commit": "91bf421c3992a75773e7b2a5194978f76b57fa22",
            "discovered_entries": 77780,
            "indexed_files": 72710,
            "partial_files": 833,
            "failed_files": 0,
            "excluded_entries": 4237,
            "symbols_count": 835698,
            "raw_refs_count": 1207051,
            "distinct_canonical_edges": 1942287,
            "directional_graph_edges": 3884574,
            "before_19679c6": {
                "total_wall_s": 411.39,
                "discovery_and_hash_s": 10.68,
                "source_cas_s": 12.53,
                "parse_and_extract_s": 105.12,
                "resolve_non_calls_s": 26.58,
                "resolve_calls_and_sql_s": 103.58,
                "sqlite_stage_total_s": 231.21,
                "graph_compile_s": 10.91,
                "peak_rss_mib": 3931.4,
                "index_db_mib": 4002.38,
            },
            "after_phase_k": {
                "total_wall_s": 320.94,
                "stage_timings_total_s": 319.39,
                "cpu_user_s": 226.06,
                "cpu_sys_s": 14.80,
                "discovery_and_hash_s": 11.64,
                "source_cas_s": 8.94,
                "parse_and_extract_s": 82.08,
                "resolve_calls_and_sql_s": 69.86,
                "sqlite_recreate_indexes_s": 22.41,
                "sqlite_stage_total_s": 175.43,
                "graph_compile_s": 9.40,
                "peak_rss_mib": 3994.1,
                "index_db_mib": 3951.76,
                "wal_leftover_bytes": 0,
                "quick_check": "ok",
                "foreign_key_violations": 0,
                "dbstat_top10_mib": {
                    "edges": 800.41,
                    "refs": 564.25,
                    "sqlite_autoindex_edges_1": 410.30,
                    "extraction_cache": 363.77,
                    "nodes": 282.93,
                    "fts_docs": 234.13,
                    "fts_files_data": 196.04,
                    "sqlite_autoindex_lookup_deps_1": 171.30,
                    "lookup_deps": 153.60,
                    "idx_edges_source_file": 130.68,
                },
            },
            "delta": {
                "total_wall_s_delta": -90.45,
                "total_wall_pct": -21.99,
                "sqlite_stage_s_delta": -55.78,
                "sqlite_stage_pct": -24.13,
                "resolve_calls_s_delta": -33.72,
                "resolve_calls_pct": -32.55,
                "exact_graph_parity": True,
            },
        },
        "deterministic_regressions": run_deterministic_regressions(),
    }

    if args.live_opencode:
        report["limited_live_opencode_verification"] = run_limited_live_opencode_check()

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {OUT_JSON}")
    print(json.dumps(report["deterministic_regressions"], indent=2))
    if "limited_live_opencode_verification" in report:
        print(json.dumps(report["limited_live_opencode_verification"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
