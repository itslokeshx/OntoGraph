"""Regression tests for WP1-WP5 Token-Compiler & Latency Hardening."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

from mcp.client import Client

from ontograph.cli import main as cli_main
from ontograph.config import IndexPolicy
from ontograph.context_packing.markdown_renderer import (
    MAX_INLINE_MARKDOWN_BYTES,
    cap_bug_markdown_doc,
    clamp_inline_markdown,
)
from ontograph.context_packing.selection import select_spans
from ontograph.index import pipeline as pipe_mod
from ontograph.index.incremental import canonical_dump
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.server import build_mcp_server
from ontograph.retrieval.lexical import run_fts_bm25
from ontograph.snapshots import pin_snapshot
from ontograph.storage.database import open_database
from ontograph.storage.fts import verify_fts_integrity


def _fences_balanced(md: str) -> bool:
    open_len = 0
    for ln in md.splitlines():
        st = ln.lstrip()
        if not st.startswith("```"):
            continue
        n = 0
        while n < len(st) and st[n] == "`":
            n += 1
        info = st[n:].strip()
        if open_len == 0:
            open_len = n
        elif n >= open_len and not info:
            open_len = 0
    return open_len == 0


def test_long_public_function_with_nested_helper_not_demoted_behind_private_helper(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "sel_repo"
    repo.mkdir()
    body_lines = [
        "def _small_helper(dep_cache):",
        "    if dep_cache is None:",
        "        return {}",
        "    return dict(dep_cache)",
        "",
        "def resolve_graph_plan(dep_cache, route_node, override_map):",
        "    def _nested_guard(k):",
        "        return k in override_map",
        "    resolved = _small_helper(dep_cache)",
        "    if _nested_guard(route_node):",
        "        resolved[route_node] = override_map[route_node]",
    ]
    for i in range(130):
        body_lines.append(f"    step_{i} = resolved.get('slot_{i}', {i})")
    body_lines.extend(
        [
            "    if route_node not in resolved:",
            "        raise ValueError('unresolved route_node in dep_cache')",
            "    return resolved",
            "",
        ]
    )
    (repo / "planner_core.py").write_text("\n".join(body_lines), encoding="utf-8")
    cdir = tmp_path / "cache"
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)))

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        sels = select_spans(
            snap,
            ["planner_core.py"],
            {"dep_cache", "route_node", "override_map", "unresolved", "resolve_graph_plan"},
            {},
        )
        assert sels
        assert sels[0].name == "resolve_graph_plan"
        assert sels[0].wide_container is False
        assert sels[0].superseded_by_child is False

    # Public entrypoint beats tied private _helper when _helper is not named in query.
    repo2 = tmp_path / "tie_repo"
    repo2.mkdir()
    (repo2 / "tie.py").write_text(
        "def _private_invoice(inv):\n"
        "    if inv < 0:\n"
        "        raise ValueError('bad invoice')\n"
        "    return inv * 2\n\n"
        "def public_invoice(inv):\n"
        "    if inv < 0:\n"
        "        raise ValueError('bad invoice')\n"
        "    return inv * 2\n",
        encoding="utf-8",
    )
    cdir2 = tmp_path / "cache2"
    sync_workspace(repo2, SyncOptions(cache_dir=cdir2, policy=IndexPolicy(cochange_enabled=False)))
    with pin_snapshot(repo2, cache_dir=cdir2) as snap2:
        sels2 = select_spans(snap2, ["tie.py"], {"invoice", "bad"}, {})
        assert sels2 and sels2[0].name == "public_invoice"


def test_pass_order_drops_decoy_files_before_primary_spans_and_clamps_primary() -> None:
    medium_fn = "\n".join(f"    val_{i} = compute_step({i})" for i in range(95))
    doc = {
        "v": "ontograph-pack-v1",
        "type": "bug_localization",
        "st": "OK",
        "ranker": "compact_gnn",
        "paths": ["target.py", "second.py", "decoy3.py"],
        "items": [
            {
                "rk": 1,
                "p": 0,
                "primary": True,
                "ls": 1,
                "le": 95,
                "ex": f"def main_target():\n{medium_fn}",
                "complete": True,
                "spans": [
                    {
                        "ls": 100,
                        "le": 195,
                        "sym": "secondary_in_target",
                        "ex": f"def secondary_in_target():\n{medium_fn}",
                        "complete": True,
                    }
                ],
            },
            {
                "rk": 2,
                "p": 1,
                "ls": 1,
                "le": 95,
                "ex": f"def helper_second():\n{medium_fn}",
                "complete": True,
            },
            {
                "rk": 3,
                "p": 2,
                "ls": 1,
                "le": 95,
                "ex": f"def decoy_third():\n{medium_fn}",
                "complete": True,
            },
        ],
    }
    trimmed, rendered = cap_bug_markdown_doc(doc)
    assert len(rendered.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
    assert _fences_balanced(rendered)
    # Decoy #3 must be dropped before sacrificing #1's secondary span.
    assert "ex" not in trimmed["items"][2]
    assert "secondary_in_target" in rendered

    # Primary excerpt alone > 15 KiB must still clamp cleanly <= 9,800 B with balanced fences.
    huge_primary = "\n".join(
        f"    line_{i:04d} = process_record_payload(record_{i}, context_state)"
        for i in range(320)
    )
    assert len(huge_primary.encode("utf-8")) > 15_000
    huge_doc = {
        "v": "ontograph-pack-v1",
        "type": "bug_localization",
        "st": "OK",
        "ranker": "compact_gnn",
        "paths": ["huge.py"],
        "cont": ["exp_demo123"],
        "items": [
            {
                "rk": 1,
                "p": 0,
                "primary": True,
                "ls": 1,
                "le": 320,
                "ex": f"def giant_primary():\n{huge_primary}",
                "complete": True,
                "whole": True,
            }
        ],
    }
    t_huge, md_huge = cap_bug_markdown_doc(huge_doc)
    assert len(md_huge.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
    assert _fences_balanced(md_huge)
    assert "truncated; use expand_context" in md_huge
    assert "complete" not in t_huge["items"][0]
    assert t_huge["items"][0].get("partial") is True

    # Direct clamp_inline_markdown fence balance check
    raw_fenced = (
        "# Header\n```python\n"
        + "\n".join(f"x_{i} = {i} * 12345" for i in range(900))
        + "\n```"
    )
    clamped = clamp_inline_markdown(raw_fenced, MAX_INLINE_MARKDOWN_BYTES, handle="exp_h1")
    assert len(clamped.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
    assert _fences_balanced(clamped)
    assert "exp_h1" in clamped


def test_batched_inspect_symbol_and_huge_locate_bug_always_under_9800_bytes(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "clamp_repo"
    repo.mkdir()
    syms: list[str] = []
    for k in range(5):
        fn = f"large_batch_handler_{k}"
        syms.append(fn)
        lines = [f"def {fn}(payload, state):"]
        for i in range(110):
            lines.append(f"    item_{i} = state.get('key_{k}_{i}', payload) + {i}")
        lines.append("    return item_0")
        (repo / f"mod_{k}.py").write_text("\n".join(lines) + "\n", encoding="utf-8")

    huge_lines = ["def giant_bug_entrypoint(order_ctx):"]
    for i in range(360):
        huge_lines.append(
            f"    accum_{i} = validate_order_invariant_{i}(order_ctx, 'token_check_{i}')"
        )
    huge_lines.append("    return accum_0")
    (repo / "giant_entry.py").write_text("\n".join(huge_lines) + "\n", encoding="utf-8")

    cdir = tmp_path / "cache"
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)))

    cfg = MCPServerConfig(
        workspace=repo,
        cache_dir=cdir,
        auto_index=False,
        live_sync=False,
        output_mode="text",
        wire_format="markdown",
        tool_profile="compact",
        default_bug_mode="light",
        default_budget="deep",
    )
    srv, state = build_mcp_server(cfg)

    async def _run() -> None:
        async with Client(srv) as client:
            # WP4.1: tools/list compact schema <= 1,900 B
            tools_res = await client.list_tools()
            wire_bytes = len(
                tools_res.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8")
            )
            tools_arr_bytes = len(
                json.dumps(
                    [t.model_dump(by_alias=True, exclude_none=True) for t in tools_res.tools],
                    separators=(",", ":"),
                ).encode("utf-8")
            )
            assert tools_arr_bytes <= 1_800, f"compact tools array too large: {tools_arr_bytes}B"
            assert wire_bytes <= 1_900, f"tools/list response too large: {wire_bytes}B"
            for t in tools_res.tools:
                schema_str = json.dumps(t.input_schema)
                assert '"title"' not in schema_str
                assert '"default": null' not in schema_str

            # WP2: Batched inspect_symbol with 5 large symbols <= 9,800 B + balanced fences
            r_batch = await client.call_tool(
                "inspect_symbol", {"symbols": syms, "include_deps": True}
            )
            btxt = r_batch.content[0].text
            assert len(btxt.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
            assert _fences_balanced(btxt)
            # Dynamic per-symbol budgeting keeps all 5 symbols represented (not starving the last)
            for fn in syms:
                assert fn in btxt

            # WP2: Single locate_bug on >15 KiB function <= 9,800 B + balanced fences
            r_bug = await client.call_tool(
                "locate_bug",
                {"query": "giant_bug_entrypoint validate_order_invariant", "budget": "deep"},
            )
            ltxt = r_bug.content[0].text
            assert len(ltxt.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
            assert _fences_balanced(ltxt)

    try:
        asyncio.run(_run())
    finally:
        state.close()


def test_comment_only_edit_on_high_fan_in_hub_skips_resolution_under_100ms(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "hub_repo"
    repo.mkdir()
    hub = repo / "hub.py"
    hub.write_text("def core_hub(val):\n    return val + 1\n", encoding="utf-8")
    for i in range(180):
        (repo / f"caller_{i:03d}.py").write_text(
            f"from hub import core_hub\ndef call_{i}(x):\n    return core_hub(x) + {i}\n",
            encoding="utf-8",
        )
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    cdir = tmp_path / "cache_inc"
    cdir_fresh = tmp_path / "cache_fresh"
    pol = IndexPolicy(cochange_enabled=False)
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))

    hub.write_text(
        "# comment shifting lines\ndef core_hub(val):\n    return val + 1\n",
        encoding="utf-8",
    )
    with patch.object(
        pipe_mod,
        "build_symbol_table",
        side_effect=AssertionError("build_symbol_table must not run on comment-only edit"),
    ):
        t0 = time.perf_counter()
        rep = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert not rep.noop
    assert rep.work_counts.get("body_only_fast_path") == 1
    assert rep.work_counts.get("payload_reused") == 1
    assert elapsed_ms < 100.0, f"body-only hub sync took {elapsed_ms:.1f} ms (>= 100 ms)"

    # Confirm exact canonical parity against a fresh rebuild.
    sync_workspace(repo, SyncOptions(cache_dir=cdir_fresh, policy=pol, force=True))
    with (
        pin_snapshot(repo, cache_dir=cdir) as s_inc,
        pin_snapshot(repo, cache_dir=cdir_fresh) as s_fr,
    ):
        assert canonical_dump(s_inc.conn, s_inc.graph) == canonical_dump(s_fr.conn, s_fr.graph)


def test_separate_docs_fts_index_keeps_code_bm25_unpolluted(tmp_path: Path) -> None:
    repo = tmp_path / "docs_repo"
    repo.mkdir()
    (repo / "src").mkdir()
    (repo / "docs").mkdir()
    (repo / "src" / "router.py").write_text(
        "def dispatch_webhook(event_payload):\n    return event_payload\n",
        encoding="utf-8",
    )
    for i in range(25):
        (repo / "docs" / f"guide_{i:02d}.md").write_text(
            f"# Guide {i}\nHow to configure dispatch_webhook and event_payload #{i}.\n",
            encoding="utf-8",
        )
    cdir = tmp_path / "cache"
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)))

    conn = open_database(cdir / "index.db", readonly=True)
    try:
        assert verify_fts_integrity(conn)["integrity_ok"] is True
        code_n = int(conn.execute("SELECT COUNT(*) FROM fts_files_docsize").fetchone()[0])
        doc_n = int(conn.execute("SELECT COUNT(*) FROM fts_doc_files_docsize").fetchone()[0])
        assert code_n == 1
        assert doc_n == 25
    finally:
        conn.close()

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        res_code = run_fts_bm25(snap, "dispatch_webhook event_payload", include_docs=False)
        assert [h.path for h in res_code.hits] == ["src/router.py"]
        res_all = run_fts_bm25(snap, "dispatch_webhook event_payload", include_docs=True)
        assert len(res_all.hits) > 1
        assert any(h.path.startswith("docs/") for h in res_all.hits)


def test_cli_stats_workspace_flag_and_doctor_reports_compact_gnn(
    tmp_path: Path, capsys: object
) -> None:
    repo = tmp_path / "cli_ws"
    repo.mkdir()
    (repo / "main.py").write_text("def entry():\n    return 1\n", encoding="utf-8")
    cdir = tmp_path / "cache"
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)))

    rc_stats = cli_main(["stats", "--workspace", str(repo), "--cache-dir", str(cdir), "--json"])
    assert rc_stats == 0
    proc_stats = subprocess.run(
        [
            sys.executable,
            "-m",
            "ontograph.cli",
            "stats",
            "--workspace",
            str(repo),
            "--cache-dir",
            str(cdir),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc_stats.returncode == 0
    stats_doc = json.loads(proc_stats.stdout)
    assert stats_doc["ready"] is True

    proc_doc = subprocess.run(
        [sys.executable, "-m", "ontograph.cli", "doctor", "--mcp", "--json"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc_doc.returncode == 0
    doc_payload = json.loads(proc_doc.stdout)
    mcp_doc = doc_payload["mcp"]
    assert mcp_doc["auto_selected_ranker"] == "compact_gnn"
    assert "compact_gnn" in json.dumps(mcp_doc)
    assert "auto selects deterministic light_c1" not in json.dumps(mcp_doc)
