"""Phase 4E MCP server overhead, response-size & estimator-discrepancy benchmarks.

Measures incremental MCP protocol overhead separately from retrieval, inference, and indexing
on both `full_stack_web` (13 files) and OntoGraph itself (400 files), plus:
  - Cold STDIO subprocess startup time.
  - Warm tool-call p50 / p95 / max vs direct service calls.
  - Streamable HTTP loopback overhead vs direct service calls.
  - Application payload vs wire MCP JSON bytes (`auto` structured vs `text` vs duplicated `both`).
  - Conservative `est_utf8_div3` discrepancy characterization across text categories.
"""

from __future__ import annotations

import asyncio
import json
import platform
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import httpx2
import numpy as np
import uvicorn
from mcp import Client, StdioServerParameters

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.context_packing.budget import estimate_tokens_conservative, serialize_compact_json
from ontograph.intelligence import CodebaseIntelligenceService
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.server import build_http_app, build_mcp_server

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_SMALL = REPO_ROOT / "tests" / "fixtures" / "full_stack_web"


def _read_vm_mib() -> dict[str, float]:
    out: dict[str, float] = {}
    p = Path("/proc/self/status")
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            for k in ("VmRSS", "VmHWM"):
                if line.startswith(f"{k}:"):
                    out[k] = round(int(line.split()[1]) / 1024.0, 3)
    return out


def _stats(vals: list[float]) -> dict[str, Any]:
    arr = np.asarray(vals, dtype=np.float64)
    return {
        "n": int(arr.size),
        "mean_ms": round(float(arr.mean()), 3),
        "p50_ms": round(float(np.percentile(arr, 50)), 3),
        "p95_ms": round(float(np.percentile(arr, 95)), 3),
        "max_ms": round(float(arr.max()), 3),
    }


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _bench_repo(
    label: str, repo_path: Path, query: str, sym: str, trials: int = 20
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as td:
        cache = Path(td) / "cache"
        sync(repo_path, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
        direct = CodebaseIntelligenceService()

        # Direct warm baseline
        direct_lats: dict[str, list[float]] = {
            "get_codebase_context": [],
            "get_task_context": [],
            "find_symbol": [],
        }
        for _ in range(3):
            direct.get_codebase_context(repo_path, cache_dir=cache)
            direct.get_task_context(repo_path, query, use_bug_ranker=False, cache_dir=cache)
            direct.find_symbol(repo_path, sym, cache_dir=cache)
        for _ in range(trials):
            t0 = time.perf_counter()
            direct.get_codebase_context(repo_path, cache_dir=cache)
            direct_lats["get_codebase_context"].append((time.perf_counter() - t0) * 1000.0)
            t0 = time.perf_counter()
            direct.get_task_context(repo_path, query, use_bug_ranker=False, cache_dir=cache)
            direct_lats["get_task_context"].append((time.perf_counter() - t0) * 1000.0)
            t0 = time.perf_counter()
            direct.find_symbol(repo_path, sym, cache_dir=cache)
            direct_lats["find_symbol"].append((time.perf_counter() - t0) * 1000.0)

        # In-process MCP (measures tool validation + packing + SDK dispatch overhead)
        cfg_mem = MCPServerConfig(workspace=repo_path, cache_dir=cache)
        srv_mem, _st_mem = build_mcp_server(cfg_mem)

        # Live Streamable HTTP loopback
        port = _free_port()
        cfg_http = MCPServerConfig(
            workspace=repo_path,
            cache_dir=cache,
            transport="streamable-http",
            host="127.0.0.1",
            port=port,
            rate_limit_per_minute=1200,
        )
        app, _st_http = build_http_app(cfg_http)
        uv = uvicorn.Server(
            uvicorn.Config(
                app=app, host="127.0.0.1", port=port, log_level="critical", access_log=False
            )
        )
        th = threading.Thread(target=uv.run, daemon=True)
        th.start()
        url = f"http://127.0.0.1:{port}/mcp"
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                if httpx2.get(f"http://127.0.0.1:{port}/healthz", timeout=0.5).status_code == 200:
                    break
            except Exception:
                time.sleep(0.05)

        try:
            async def _run_mcp() -> tuple[dict[str, Any], dict[str, Any], float, dict[str, Any]]:
                mem_lats: dict[str, list[float]] = {
                    "get_codebase_context": [],
                    "get_task_context": [],
                    "find_symbol": [],
                }
                async with Client(srv_mem, mode="auto") as c_mem:
                    for _ in range(3):
                        await c_mem.call_tool("get_codebase_context", {})
                        await c_mem.call_tool("get_task_context", {"query": query})
                        await c_mem.call_tool("find_symbol", {"symbol": sym})
                    for _ in range(trials):
                        t0 = time.perf_counter()
                        await c_mem.call_tool("get_codebase_context", {})
                        mem_lats["get_codebase_context"].append((time.perf_counter() - t0) * 1000.0)
                        t0 = time.perf_counter()
                        await c_mem.call_tool("get_task_context", {"query": query})
                        mem_lats["get_task_context"].append((time.perf_counter() - t0) * 1000.0)
                        t0 = time.perf_counter()
                        await c_mem.call_tool("find_symbol", {"symbol": sym})
                        mem_lats["find_symbol"].append((time.perf_counter() - t0) * 1000.0)

                http_lats: dict[str, list[float]] = {
                    "get_codebase_context": [],
                    "get_task_context": [],
                    "find_symbol": [],
                }
                wire_sizes: dict[str, Any] = {}
                async with Client(url, mode="auto") as c_http:
                    for _ in range(3):
                        await c_http.call_tool("get_codebase_context", {})
                        await c_http.call_tool("get_task_context", {"query": query})
                        await c_http.call_tool("find_symbol", {"symbol": sym})
                    for _ in range(trials):
                        t0 = time.perf_counter()
                        r_ctx = await c_http.call_tool("get_codebase_context", {})
                        http_lats["get_codebase_context"].append(
                            (time.perf_counter() - t0) * 1000.0
                        )
                        t0 = time.perf_counter()
                        r_tc = await c_http.call_tool("get_task_context", {"query": query})
                        http_lats["get_task_context"].append((time.perf_counter() - t0) * 1000.0)
                        t0 = time.perf_counter()
                        r_fs = await c_http.call_tool("find_symbol", {"symbol": sym})
                        http_lats["find_symbol"].append((time.perf_counter() - t0) * 1000.0)

                    for k, r in (
                        ("get_codebase_context", r_ctx),
                        ("get_task_context", r_tc),
                        ("find_symbol", r_fs),
                    ):
                        app_bytes = len(serialize_compact_json(r.structured_content))
                        wire_bytes = len(r.model_dump_json(exclude_none=True).encode("utf-8"))
                        dup_bytes = wire_bytes + app_bytes
                        wire_sizes[k] = {
                            "app_payload_bytes": app_bytes,
                            "mcp_auto_wire_bytes": wire_bytes,
                            "hypothetical_duplicated_both_bytes": dup_bytes,
                            "content_blocks": len(r.content),
                        }

                    t0 = time.perf_counter()
                    await asyncio.gather(
                        *[c_http.call_tool("find_symbol", {"symbol": sym}) for _ in range(8)]
                    )
                    conc_ms = round((time.perf_counter() - t0) * 1000.0, 3)

                return mem_lats, http_lats, conc_ms, wire_sizes

            mem_lats, http_lats, conc_ms, wire_sizes = asyncio.run(_run_mcp())
        finally:
            uv.should_exit = True
            th.join(timeout=5.0)

        # Cold STDIO startup timing (spawn -> list_tools -> shutdown)
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "ontograph.cli",
                "serve",
                "--workspace",
                str(repo_path),
                "--cache-dir",
                str(cache),
                "--transport",
                "stdio",
            ],
        )

        async def _cold_stdio() -> float:
            t0 = time.perf_counter()
            async with Client(params, mode="auto") as c:
                await c.list_tools()
            return round((time.perf_counter() - t0) * 1000.0, 3)

        cold_stdio_ms = asyncio.run(_cold_stdio())

        tools_out: dict[str, Any] = {}
        for tool_name in ("get_codebase_context", "get_task_context", "find_symbol"):
            ds = _stats(direct_lats[tool_name])
            ms = _stats(mem_lats[tool_name])
            hs = _stats(http_lats[tool_name])
            tools_out[tool_name] = {
                "direct": ds,
                "mcp_inprocess": ms,
                "mcp_http_loopback": hs,
                "incremental_inprocess_p95_ms": round(ms["p95_ms"] - ds["p95_ms"], 3),
                "incremental_http_p95_ms": round(hs["p95_ms"] - ds["p95_ms"], 3),
                "sizes": wire_sizes[tool_name],
            }

        return {
            "label": label,
            "cold_stdio_startup_ms": cold_stdio_ms,
            "concurrent_8_find_symbol_http_ms": conc_ms,
            "tools": tools_out,
            "ml_loaded": {
                "torch": "torch" in sys.modules,
                "lightgbm": "lightgbm" in sys.modules,
            },
            "memory_mib": _read_vm_mib(),
        }


def _estimator_discrepancies() -> list[dict[str, Any]]:
    samples = {
        "ascii_python": "def submit_order(order_id: str, total_cents: int) -> dict: "
        "return {'id': order_id, 'total': total_cents}\n",
        "unicode_cjk_emoji": "エラー: 注文処理に失敗しました 🚨 ユーザー認証を確認してください\n",
        "minified_js": "function a(b,c,d){return b?c(d):d.map(e=>({k:e.id,v:e.val*2}))};",
        "json_escaped": json.dumps({"msg": 'line1\n"quoted"\t\\path\\to\\file\nline2'}) * 3,
    }
    rows: list[dict[str, Any]] = []
    for k, text in samples.items():
        b = len(text.encode("utf-8"))
        est = estimate_tokens_conservative(text.encode("utf-8"))
        chars = len(text)
        rows.append(
            {
                "category": k,
                "chars": chars,
                "utf8_bytes": b,
                "est_utf8_div3": est,
                "est_per_char": round(est / max(1, chars), 3),
                "note": (
                    "Conservative byte/3 over-counts multi-byte UTF-8 and heavy JSON escapes "
                    "relative to typical ASCII word ratios; not an exact BPE token count."
                ),
            }
        )
    return rows


def main() -> int:
    import importlib.metadata as md

    import mcp.types as mt

    small = _bench_repo(
        "full_stack_web_13f",
        FIXTURE_SMALL,
        "Add order discount validation",
        "submitOrder",
    )
    self_repo = _bench_repo(
        "ontograph_400f",
        REPO_ROOT,
        "Add context budget validation",
        "WorkspaceJail",
    )

    all_inc_inproc = [
        v["incremental_inprocess_p95_ms"]
        for s in (small, self_repo)
        for v in s["tools"].values()
    ]
    all_inc_http = [
        v["incremental_http_p95_ms"]
        for s in (small, self_repo)
        for v in s["tools"].values()
    ]
    max_inc_p95 = max(*all_inc_inproc, *all_inc_http)
    report = {
        "hardware": {
            "platform": platform.platform(),
            "python": platform.python_version(),
        },
        "sdk": {
            "mcp": md.version("mcp"),
            "mcp_types": md.version("mcp-types"),
            "latest_protocol_version": mt.LATEST_PROTOCOL_VERSION,
            "default_legacy_version": mt.DEFAULT_NEGOTIATED_VERSION,
        },
        "target_incremental_mcp_p95_ms": 50.0,
        "observed_max_incremental_p95_ms": round(max_inc_p95, 3),
        "meets_overhead_target": max_inc_p95 <= 50.0,
        "suites": {"small": small, "medium_ontograph_self": self_repo},
        "estimator_discrepancies": _estimator_discrepancies(),
        "note": (
            "Incremental p95 compares MCP call p95 against direct service call p95. "
            "Conservative est_utf8_div3 (exact=False) is NOT an exact LLM token count."
        ),
    }
    out = REPO_ROOT / "reports" / "phase04" / "phase04e_benchmarks.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"WROTE {out}: max_incremental_p95_ms={report['observed_max_incremental_p95_ms']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
