"""Phase 4G real-world MCP workflow evaluation, IDE lifecycle, AST coverage & byte comparison.

Strictly honest disclosures:
  - Token numbers are local conservative UTF-8 estimates (`est_utf8_div3`, `exact=False`),
    NOT provider-reported LLM billing tokens.
  - Preliminary small-task comparisons do NOT establish statistical superiority (Phase 5).
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from mcp import Client

from ontograph.api import IndexPolicy, SyncOptions, get_index_status, sync
from ontograph.context_packing.budget import estimate_tokens_conservative, serialize_compact_json
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.server import build_mcp_server

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_WEB = REPO_ROOT / "tests" / "fixtures" / "full_stack_web"
SUPPORTED_AST_LANGS = {"python", "javascript", "jsx", "typescript", "tsx"}


def _total_source_bytes(root: Path) -> int:
    total = 0
    for p in root.rglob("*"):
        if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts:
            try:
                total += p.stat().st_size
            except OSError:
                continue
    return total


def _ast_coverage_breakdown(repo: Path, cache: Path) -> dict[str, Any]:
    st = get_index_status(repo, cache_dir=cache, check_live=False)
    langs: dict[str, int] = dict(st.get("languages", {}))
    supported_files = sum(v for k, v in langs.items() if k in SUPPORTED_AST_LANGS)
    unsupported_files = sum(v for k, v in langs.items() if k not in SUPPORTED_AST_LANGS)
    return {
        "discovered_entries": int(st["discovered_entries"]),
        "excluded_entries": int(st["excluded_entries"]),
        "indexed_files": int(st["indexed_files"]),
        "supported_source_files_py_js_ts": supported_files,
        "parsed_files_full_ast": int(st["parsed_files"]),
        "partial_extraction_files": int(st["partial_files"]),
        "failed_parse_files": int(st["failed_files"]),
        "unsupported_or_non_ast_indexed_files": unsupported_files,
        "languages": langs,
        "semantic_coverage_note": (
            "100% of discovered files are accounted for, NOT 100% semantic AST coverage. "
            "Only Python/JS/JSX/TS/TSX receive Tree-sitter AST extraction; other files "
            "receive lexical/FTS5 indexing only."
        ),
    }


def _extract_doc(res: Any) -> dict[str, Any]:
    if res.structured_content is not None:
        return dict(res.structured_content)
    return dict(json.loads(res.content[0].text))


def _paths_from_doc(doc: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    pt = doc.get("paths")
    if isinstance(pt, list):
        out.update(str(p) for p in pt)
    for key in ("targets", "items", "entry", "routes", "matches", "direct", "trans", "tests"):
        val = doc.get(key)
        if isinstance(val, list):
            for el in val:
                if isinstance(el, str):
                    out.add(el)
                elif isinstance(el, dict):
                    p = el.get("p")
                    if isinstance(p, str):
                        out.add(p)
                    elif isinstance(p, int) and isinstance(pt, list) and 0 <= p < len(pt):
                        out.add(str(pt[p]))
    return out


def _noisy_log(n_lines: int) -> str:
    return "\n".join(
        [
            "ERROR RuntimeError: order submission failed",
            *[f"INFO heartbeat {i % 17}" for i in range(max(0, n_lines - 3))],
            '  File "python_api/orders.py", line 5, in archive_order',
            "    at submitOrder (web/src/features/orders/submit.ts:3:1)",
        ]
    )


def _run_workflows() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as td:
        cache_web = Path(td) / "cache_web"
        sync(
            FIXTURE_WEB,
            SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache_web),
        )
        cfg_web = MCPServerConfig(workspace=FIXTURE_WEB, cache_dir=cache_web)
        srv_web, _ = build_mcp_server(cfg_web)

        cache_self = Path(td) / "cache_self"
        sync(
            REPO_ROOT,
            SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache_self),
        )
        cfg_self = MCPServerConfig(workspace=REPO_ROOT, cache_dir=cache_self)
        srv_self, _ = build_mcp_server(cfg_self)

        web_raw_bytes = _total_source_bytes(FIXTURE_WEB)
        self_raw_bytes = _total_source_bytes(REPO_ROOT / "src")
        ast_self = _ast_coverage_breakdown(REPO_ROOT, cache_self)

        async def _exec() -> tuple[list[dict[str, Any]], int]:
            rows: list[dict[str, Any]] = []
            async with Client(srv_web, mode="auto") as cw:
                tools = await cw.list_tools()
                schema_bytes = len(
                    serialize_compact_json([t.model_dump(exclude_none=True) for t in tools.tools])
                )

                cases: list[tuple[str, str, str, dict[str, Any], set[str]]] = [
                    (
                        "architecture",
                        "explain_fullstack_entry_points",
                        "get_codebase_context",
                        {"budget": "balanced"},
                        {"python_api/main.py", "server/main.js", "web/src/app.tsx"},
                    ),
                    (
                        "feature",
                        "connect_order_panel_to_backend",
                        "get_task_context",
                        {
                            "query": (
                                "Connect frontend order panel submission to backend orders API"
                            ),
                            "budget": "balanced",
                        },
                        {"web/src/features/orders/submit.ts", "server/orders/index.js"},
                    ),
                    (
                        "bug_python",
                        "python_archive_traceback",
                        "locate_bug",
                        {
                            "query": "archive order failed",
                            "stack": 'File "python_api/orders.py", line 5, in archive_order',
                            "mode": "light",
                        },
                        {"python_api/orders.py"},
                    ),
                    (
                        "bug_js",
                        "js_submit_runtime_error",
                        "locate_bug",
                        {
                            "query": "TypeError submitOrder undefined",
                            "stack": "at submitOrder (web/src/features/orders/submit.ts:3:1)",
                            "mode": "light",
                        },
                        {"web/src/features/orders/submit.ts"},
                    ),
                    (
                        "bug_fullstack_50000l",
                        "fullstack_50k_line_log",
                        "locate_bug",
                        {
                            "query": "order submission failed",
                            "log": _noisy_log(50000),
                            "mode": "light",
                        },
                        {"python_api/orders.py", "web/src/features/orders/submit.ts"},
                    ),
                    (
                        "refactor",
                        "trace_submitOrder_impact",
                        "trace_dependencies",
                        {"target": "web/src/features/orders/submit.ts", "mode": "impact"},
                        {"web/src/features/orders/submit.ts"},
                    ),
                    (
                        "symbol",
                        "find_submitOrder_definition",
                        "find_symbol",
                        {"symbol": "submitOrder"},
                        {"web/src/features/orders/submit.ts"},
                    ),
                ]
                for cat, name, tname, targs, gold in cases:
                    t0 = time.perf_counter()
                    res = await cw.call_tool(tname, targs)
                    ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    doc = _extract_doc(res)
                    raw = serialize_compact_json(doc)
                    found = _paths_from_doc(doc)
                    hit = len(gold & found)
                    rows.append(
                        {
                            "repo": "full_stack_web_13f",
                            "category": cat,
                            "task": name,
                            "tool": tname,
                            "status": doc.get("st"),
                            "gold_count": len(gold),
                            "gold_hits": hit,
                            "gold_recall": round(hit / max(1, len(gold)), 3),
                            "response_bytes": len(raw),
                            "response_est_tokens": estimate_tokens_conservative(raw),
                            "full_repo_source_bytes": web_raw_bytes,
                            "latency_ms": ms,
                        }
                    )

            # Real OntoGraph 441-file repo architecture + refactoring + symbol workflows
            async with Client(srv_self, mode="auto") as cs:
                self_cases: list[tuple[str, str, str, dict[str, Any], set[str]]] = [
                    (
                        "architecture",
                        "ontograph_cli_entry",
                        "get_codebase_context",
                        {"budget": "balanced"},
                        {"src/ontograph/cli.py"},
                    ),
                    (
                        "symbol",
                        "ontograph_WorkspaceJail",
                        "find_symbol",
                        {"symbol": "WorkspaceJail"},
                        {"src/ontograph/workspace.py"},
                    ),
                    (
                        "refactor",
                        "ontograph_workspace_impact",
                        "trace_dependencies",
                        {"target": "src/ontograph/workspace.py", "mode": "impact"},
                        {"src/ontograph/workspace.py"},
                    ),
                ]
                for cat, name, tname, targs, gold in self_cases:
                    t0 = time.perf_counter()
                    res = await cs.call_tool(tname, targs)
                    ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    doc = _extract_doc(res)
                    raw = serialize_compact_json(doc)
                    found = _paths_from_doc(doc)
                    hit = len(gold & found)
                    rows.append(
                        {
                            "repo": "ontograph_real_441f",
                            "category": cat,
                            "task": name,
                            "tool": tname,
                            "status": doc.get("st"),
                            "gold_count": len(gold),
                            "gold_hits": hit,
                            "gold_recall": round(hit / max(1, len(gold)), 3),
                            "response_bytes": len(raw),
                            "response_est_tokens": estimate_tokens_conservative(raw),
                            "full_src_dir_bytes": self_raw_bytes,
                            "latency_ms": ms,
                        }
                    )
            return rows, schema_bytes

        rows, schema_bytes = asyncio.run(_exec())

        # Preliminary overhead accounting (local UTF-8 estimates ONLY)
        web_resp_total = sum(r["response_bytes"] for r in rows if r["repo"] == "full_stack_web_13f")
        self_resp_total = sum(
            r["response_bytes"] for r in rows if r["repo"] == "ontograph_real_441f"
        )
        return {
            "ast_coverage_ontograph_real": ast_self,
            "workflows": rows,
            "preliminary_byte_accounting": {
                "mcp_7_tool_schemas_bytes": schema_bytes,
                "mcp_7_tool_schemas_est_tokens": estimate_tokens_conservative(b"x" * schema_bytes),
                "web_7_workflow_responses_bytes": web_resp_total,
                "web_full_repo_bytes_x7_reads": web_raw_bytes * 7,
                "ontograph_src_dir_bytes": self_raw_bytes,
                "ontograph_3_workflow_responses_bytes": self_resp_total,
                "ontograph_3_workflow_vs_src_bytes_x3": self_raw_bytes * 3,
                "note": (
                    "Local UTF-8 byte accounting only (est_utf8_div3, exact=False). "
                    "Tiny 13-file fixtures are smaller than MCP JSON envelopes/schemas; "
                    "overhead amortizes on real multi-hundred-file repos. Does NOT measure "
                    "provider-reported billing tokens or task completion (deferred to Phase 5)."
                ),
            },
        }


def _run_ide_lifecycle() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "lifecycle_repo"
        shutil.copytree(FIXTURE_WEB, repo)
        cache = Path(td) / "lifecycle_cache"
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "test@local"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
        subprocess.run(["git", "add", "."], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

        # 1. Unindexed check
        srv0, _ = build_mcp_server(MCPServerConfig(workspace=repo, cache_dir=cache))

        async def _check_unindexed() -> str:
            async with Client(srv0, mode="auto") as c:
                r = await c.call_tool("get_codebase_context", {})
                return str(_extract_doc(r)["st"])

        unindexed_st = asyncio.run(_check_unindexed())

        # 2. First index & handle issuance
        r1 = sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
        srv1, st1 = build_mcp_server(MCPServerConfig(workspace=repo, cache_dir=cache))

        async def _step2() -> tuple[str, str]:
            async with Client(srv1, mode="auto") as c:
                tc = await c.call_tool("get_task_context", {"query": "submit order"})
                doc = _extract_doc(tc)
                return str(doc["snap"]), str(doc["cont"][0])

        snap1, handle1 = asyncio.run(_step2())

        # 3. Create new file -> stale detected -> sync -> handle invalidated
        new_f = repo / "python_api" / "coupons.py"
        new_f.write_text(
            "def apply_coupon(code: str) -> float:\n    return 0.1\n", encoding="utf-8"
        )
        # 4. Modify existing function
        ord_f = repo / "python_api" / "orders.py"
        orig_ord = ord_f.read_text(encoding="utf-8")
        ord_f.write_text(orig_ord + "\n# modified for lifecycle test\n", encoding="utf-8")
        st_dirty = get_index_status(repo, cache_dir=cache, check_live=True)
        sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))

        async def _check_stale_handle() -> str:
            async with Client(srv1, mode="auto") as c:
                er = await c.call_tool("expand_context", {"handle": handle1})
                return str(_extract_doc(er)["st"])

        stale_handle_st = asyncio.run(_check_stale_handle())

        # 5. Rename & delete file
        ren_f = repo / "python_api" / "discounts.py"
        new_f.rename(ren_f)
        sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
        ren_f.unlink()
        sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))

        # 6. Git branch switch & simulated IDE restart (fresh server instance)
        subprocess.run(["git", "checkout", "-qb", "feature/coupons"], cwd=repo, check=True)
        (repo / "python_api" / "branch_mod.py").write_text(
            "def branch_fn():\n    return 7\n", encoding="utf-8"
        )
        sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
        st1.close()

        srv2, st2 = build_mcp_server(MCPServerConfig(workspace=repo, cache_dir=cache))

        async def _reopen_check() -> tuple[str, bool]:
            async with Client(srv2, mode="auto") as c:
                s = _extract_doc(await c.call_tool("find_symbol", {"symbol": "branch_fn"}))
                old_h = _extract_doc(await c.call_tool("expand_context", {"handle": handle1}))
                return str(s["st"]), old_h["st"] in ("INVALID_HANDLE", "STALE_HANDLE")

        reopen_sym_st, old_handle_rejected = asyncio.run(_reopen_check())
        st2.close()

        return {
            "unindexed_status": unindexed_st,
            "initial_snapshot": snap1,
            "initial_gen": r1.generation,
            "live_dirty_detected": st_dirty["freshness"] == "stale",
            "stale_handle_after_sync": stale_handle_st,
            "branch_switch_reopen_find_symbol": reopen_sym_st,
            "old_handle_rejected_after_restart": old_handle_rejected,
        }


def main() -> int:
    wf = _run_workflows()
    lc = _run_ide_lifecycle()
    report = {
        "generated_at": "2026-12-22",
        "ide_lifecycle": lc,
        **wf,
    }
    out = REPO_ROOT / "reports" / "phase04" / "phase04g_workflow_evaluation.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    recalls = [r["gold_recall"] for r in wf["workflows"]]
    print(
        f"WROTE {out}: workflows={len(recalls)} "
        f"avg_gold_recall={sum(recalls)/len(recalls):.3f} lifecycle={lc}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
