"""Comprehensive regression tests for OntoGraph v2 (zero-retraining world-class stack)."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
from mcp.client.client import Client

from ontograph.cli import main as cli_main
from ontograph.config import IndexPolicy
from ontograph.context_packing.markdown_renderer import (
    MAX_INLINE_MARKDOWN_BYTES,
    format_edit_ready_lines,
)
from ontograph.graph.lifted import (
    LiftedRelation,
    build_lifted_file_subgraph,
    propagate_lifted_scores,
    rank_lifted_repo_map,
    select_top_structural_file_ids,
)
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.inference import InferenceConfig, InferenceEngine, RankingMode
from ontograph.inputs.contracts import DiagnosticInput, InputStatus
from ontograph.inputs.processor import InputProcessor
from ontograph.intelligence.v2_tools import (
    analyze_git_diff_impact,
    build_file_skeleton,
    compress_cli_output,
    render_repo_map_markdown,
)
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.roi import WorkspaceROILedger, format_roi_markdown
from ontograph.mcp.server import build_mcp_server
from ontograph.retrieval.lexical import distill_log_query_terms, tokenize_query_terms
from ontograph.retrieval.semantic import (
    LocalSubwordSemanticAdapter,
    PersistentSemanticStore,
)
from ontograph.retrieval.semantic_onnx import OnnxLocalEncoderAdapter
from ontograph.snapshots import pin_snapshot


def _make_multihop_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo_v2"
    (repo / "src" / "payments").mkdir(parents=True)
    (repo / "src" / "api").mkdir(parents=True)
    (repo / "src" / "utils").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)

    (repo / "src" / "payments" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "api" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "utils" / "__init__.py").write_text("", encoding="utf-8")

    (repo / "src" / "utils" / "retry_guard.py").write_text(
        "def guard_stripe_lock(token: str) -> bool:\n"
        "    # Comment line 1 explaining lease expiry\n"
        "    # Comment line 2 explaining stripe lock\n"
        "    # Comment line 3 explaining retry semantics\n"
        "    # Comment line 4 explaining token prefix\n"
        "    if not token:\n"
        "        raise ValueError('cart lock expired')\n"
        "    return token.startswith('lk_')\n",
        encoding="utf-8",
    )
    (repo / "src" / "payments" / "settlement.py").write_text(
        "from src.utils.retry_guard import guard_stripe_lock\n\n"
        "def finalize_checkout_charge(order_id: str, lock_token: str) -> dict[str, str]:\n"
        "    # Comment 1: preserve verbatim in edit-ready mode\n"
        "    # Comment 2: confirms lock ownership before settling\n"
        "    # Comment 3: raises signature error if invalid\n"
        "    # Comment 4: returns settled payload\n"
        "    if not guard_stripe_lock(lock_token):\n"
        "        raise RuntimeError('invalid stripe webhook signature')\n"
        "    return {'order': order_id, 'status': 'settled'}\n",
        encoding="utf-8",
    )
    (repo / "src" / "api" / "checkout.py").write_text(
        "from src.payments.settlement import finalize_checkout_charge\n\n"
        "def handle_checkout_post(order_id: str, lock_token: str) -> dict[str, str]:\n"
        "    return finalize_checkout_charge(order_id, lock_token)\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_settlement.py").write_text(
        "from src.payments.settlement import finalize_checkout_charge\n\n"
        "def test_finalize_checkout_charge() -> None:\n"
        "    res = finalize_checkout_charge('ord_1', 'lk_ok')\n"
        "    assert res['status'] == 'settled'\n",
        encoding="utf-8",
    )
    cache = tmp_path / "cache_v2"
    sync_workspace(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))
    return repo, cache


def test_phase_a_100_line_vague_log_distillation_and_late_error_priority(tmp_path: Path) -> None:
    lines = [
        f"2026-12-25T10:00:{i % 60:02d}Z INFO worker=1 heartbeat ok latency_ms={10 + (i % 7)}"
        for i in range(93)
    ]
    lines.append(
        '2026-12-25T10:02:11Z ERROR POST /api/checkout status=500 "cart lock expired" '
        '{"level":"error","reason":"invalid stripe webhook signature"}'
    )
    lines.extend(
        [
            f"2026-12-25T10:02:{12 + i:02d}Z INFO worker=1 cleanup tick {900 + i}"
            for i in range(6)
        ]
    )
    noisy_log = "\n".join(lines)
    assert len(lines) == 100

    toks = [t.lower() for t in tokenize_query_terms(noisy_log)]
    assert "cart" in toks and "lock" in toks and "expired" in toks and "webhook" in toks
    assert "heartbeat" not in toks[:6]

    proc = InputProcessor()
    res = proc.process(
        DiagnosticInput(query="these errors are happening during checkout", log=noisy_log),
        workspace_root=tmp_path,
    )
    assert res.status == InputStatus.OK
    assert any("cart lock expired" in lit.lower() for lit in res.literals)
    assert any("stripe webhook signature" in lit.lower() for lit in res.literals)
    assert len(res.extracted_errors) >= 1
    assert len(res.compiled_diagnostics.rare_templates) >= 1

    distilled = [t.lower() for t in distill_log_query_terms(res.compiled_diagnostics)]
    assert "expired" in distilled and "signature" in distilled and "checkout" in distilled

    big_log = "\n".join(lines * 3)
    assert len(big_log.encode("utf-8")) > 16_384
    res_big = proc.process(DiagnosticInput(query=big_log), workspace_root=tmp_path)
    assert res_big.status == InputStatus.OK and res_big.query_compacted is True

    repo, cache = _make_multihop_repo(tmp_path)
    eng = InferenceEngine(InferenceConfig(default_mode=RankingMode.AUTO))
    loc = eng.locate_input(
        repo,
        DiagnosticInput(query="these errors are happening", log=noisy_log, limit=5),
        mode=RankingMode.AUTO,
        cache_dir=cache,
    )
    top3_paths = [c.path for c in loc.candidates[:3]]
    assert "src/payments/settlement.py" in top3_paths
    assert "src/utils/retry_guard.py" in top3_paths
    assert "torch" not in sys.modules


def test_phase_1_non_alphabetical_semantic_fusion_int8_cache_and_repomap(tmp_path: Path) -> None:
    repo = tmp_path / "poly_z_repo"
    (repo / "src").mkdir(parents=True)
    # Create 280 alphabetically early isolated decoys (a_000.py..a_279.py) plus high-degree z_* hub.
    for i in range(280):
        (repo / "src" / f"a_decoy_{i:03d}.py").write_text(
            f"def noop_{i}() -> int:\n    return {i}\n",
            encoding="utf-8",
        )
    (repo / "src" / "z_webhook_dispatcher.py").write_text(
        "def verify_idempotency_digest(digest: str) -> bool:\n"
        "    return len(digest) == 64\n\n"
        "def dispatch_stripe_webhook_event(digest: str) -> str:\n"
        "    if not verify_idempotency_digest(digest):\n"
        "        raise ValueError('duplicate webhook delivery rejected')\n"
        "    return 'dispatched'\n",
        encoding="utf-8",
    )
    for k in range(5):
        (repo / "src" / f"web_caller_{k}.py").write_text(
            "from src.z_webhook_dispatcher import dispatch_stripe_webhook_event\n\n"
            f"def call_hook_{k}(d: str) -> str:\n"
            "    return dispatch_stripe_webhook_event(d)\n",
            encoding="utf-8",
        )

    cache = tmp_path / "cache_z"
    sync_workspace(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))

    snap = pin_snapshot(repo, cache_dir=cache)
    try:
        # Degree-ranked structural selector & RepoMap MUST surface z_webhook_dispatcher.py first.
        hubs = select_top_structural_file_ids(snap.conn, limit=15)
        hub_paths = [h[1] for h in hubs]
        assert "src/z_webhook_dispatcher.py" in hub_paths[:3]

        rmap = rank_lifted_repo_map(snap, max_files=10)
        assert any(e.path == "src/z_webhook_dispatcher.py" for e in rmap[:5])
        rm_md = render_repo_map_markdown(snap, max_files=10)
        assert "src/z_webhook_dispatcher.py" in rm_md
        assert len(rm_md.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES

        # Lifted 3-hop CALLS edge exists and honors tight deadline cleanly.
        fids = [
            int(r[0])
            for r in snap.conn.execute(
                "SELECT file_id FROM files WHERE path IN (?, ?)",
                ("src/web_caller_0.py", "src/z_webhook_dispatcher.py"),
            ).fetchall()
        ]
        lifted = build_lifted_file_subgraph(snap, fids, max_nodes_per_file=64)
        assert any(e.relation == LiftedRelation.FILE_CALLS for e in lifted.edges)
        prop = propagate_lifted_scores(lifted, {fids[0]: 1.0}, steps=2, alpha=0.3)
        assert len(prop) >= 1
    finally:
        snap.close()

    # Post-GNN semantic fusion + int8 cache reaches z_webhook_dispatcher past 280 a_* files.
    eng = InferenceEngine(InferenceConfig(default_mode=RankingMode.AUTO))
    loc = eng.locate_input(
        repo,
        DiagnosticInput(query="idempotent webhook dispatcher delivery rejection", limit=5),
        mode=RankingMode.AUTO,
        cache_dir=cache,
    )
    assert loc.candidates and loc.candidates[0].path == "src/z_webhook_dispatcher.py"
    assert (cache / "semantic_cache.sqlite").is_file()

    # Persistent int8 store round-trip fidelity check.
    pstore = PersistentSemanticStore(cache)
    vec = LocalSubwordSemanticAdapter().encode_texts(["webhook idempotency"])[0]
    pstore.put_many([("k_test", vec)])
    got = pstore.get_many(["k_test"], vec.shape[0])
    assert "k_test" in got
    assert float(np.dot(vec, got["k_test"])) > 0.99

    onnx_missing = OnnxLocalEncoderAdapter(model_dir=tmp_path / "missing_onnx")
    assert onnx_missing.available() is False


def test_phase_1_and_2_edit_ready_cli_compress_roi_dynamic_resources_and_cli(
    tmp_path: Path, capsys: object
) -> None:
    repo, cache = _make_multihop_repo(tmp_path)

    # 1. compress_cli_output places timestamped ERROR lines under Errors, not Summary/Tail,
    #    and excludes repeated INFO/DEBUG tail lines from Summary/Tail.
    noisy_srv = "\n".join(
        [
            *[
                f"2026-12-25T10:00:{i % 60:02d}Z DEBUG pool heartbeat ok worker={i % 4} "
                f"latency_ms={9 + (i % 7)}"
                for i in range(80)
            ],
            "2026-12-25T10:01:40Z ERROR stripe webhook timeout on /api/checkout",
            "2026-12-25T10:01:41Z FATAL worker aborting settlement transaction",
            *[
                f"2026-12-25T10:01:{42 + i:02d}Z DEBUG pool heartbeat ok worker={i % 4} "
                f"latency_ms={10 + (i % 7)}"
                for i in range(18)
            ],
        ]
    )
    comp_md, comp_stats = compress_cli_output(noisy_srv, max_bytes=4096)
    assert "## Errors, Failures & Diagnostics" in comp_md
    err_section = comp_md.split("## Errors, Failures & Diagnostics", 1)[1]
    err_only = err_section.split("\n## ", 1)[0]
    assert "ERROR stripe webhook timeout" in err_only
    assert "FATAL worker aborting" in err_only
    if "## Summary / Tail" in comp_md:
        tail_sec = comp_md.split("## Summary / Tail", 1)[1].split("\n## ", 1)[0]
        assert "pool heartbeat ok" not in tail_sec
    assert comp_stats["reduction_pct"] >= 60

    # 2. Initialize git + edit settlement.py to exercise diff impact & standalone CLI.
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    s_file = repo / "src" / "payments" / "settlement.py"
    s_file.write_text(
        s_file.read_text(encoding="utf-8").replace("'settled'", "'done'"), encoding="utf-8"
    )
    snap = pin_snapshot(repo, cache_dir=cache)
    try:
        skel_md, _ = build_file_skeleton(snap, ["src/payments/settlement.py"])
        assert "finalize_checkout_charge" in skel_md
        diff_md, _ = analyze_git_diff_impact(repo, snap, base="HEAD")
        assert "finalize_checkout_charge" in diff_md
        assert "src/api/checkout.py" in diff_md
        assert "tests/test_settlement.py" in diff_md
    finally:
        snap.close()

    # 3. Live compact MCP server: edit-ready [PRIMARY] preserves comments + 1-based line numbers,
    #    wire tools/list <= 1,900 B, all handlers record ROI, and resources work.
    cfg = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        auto_index=False,
        live_sync=False,
        output_mode="text",
        wire_format="markdown",
        tool_profile="compact",
        default_bug_mode="light",
    )
    srv, state = build_mcp_server(cfg)

    async def _run_mcp() -> None:
        async with Client(srv) as client:
            tools_res = await client.list_tools()
            wire_b = len(
                tools_res.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8")
            )
            assert wire_b <= 1_900, f"compact tools/list exceeded 1900B: {wire_b}B"

            r_bug = await client.call_tool(
                "locate_bug",
                {"query": "finalize_checkout_charge invalid stripe webhook signature"},
            )
            bug_txt = r_bug.content[0].text
            assert len(bug_txt.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
            assert "EDIT-READY" in bug_txt
            assert "Comment 2: confirms lock ownership" in bug_txt
            assert "| " in bug_txt

            r_sym = await client.call_tool(
                "inspect_symbol", {"symbol": "handle_checkout_post", "force": True}
            )
            sym_txt = r_sym.content[0].text
            assert "EDIT-READY" in sym_txt and "| " in sym_txt

            r_task = await client.call_tool(
                "locate_bug",
                {"query": "checkout post handler", "task_type": "task", "budget": "deep"},
            )
            assert "EDIT-READY" in r_task.content[0].text

            r_skel = await client.call_tool(
                "inspect_symbol", {"mode": "skeleton", "symbol": "src/payments/settlement.py"}
            )
            assert "finalize_checkout_charge" in r_skel.content[0].text

            r_diff = await client.call_tool("inspect_symbol", {"mode": "diff"})
            assert "src/api/checkout.py" in r_diff.content[0].text

            r_comp = await client.call_tool(
                "expand_context", {"handle": "compress", "text": noisy_srv}
            )
            assert "ERROR stripe webhook timeout" in r_comp.content[0].text

            # ROI ledger recorded calls across locate_bug, find_symbol, trace_deps, task, etc.
            roi_snap = WorkspaceROILedger(cache).snapshot()
            assert roi_snap.calls_total >= 5
            roi_md = format_roi_markdown(roi_snap)
            assert "Observed Local Data" in roi_md
            assert "Estimated Tokens (Approximate)" in roi_md
            assert "Provider-Reported Usage" in roi_md
            assert "unavailable" in roi_md.lower()
            assert "$" not in roi_md

            res_list = await client.list_resources()
            uris = {str(r.uri) for r in res_list.resources}
            assert {"ontograph://repo-map", "ontograph://architecture", "ontograph://roi"} <= uris
            rm = await client.read_resource("ontograph://repo-map")
            assert "# Repository Map" in rm.contents[0].text

    try:
        asyncio.run(_run_mcp())
    finally:
        state.close()

    # 4. Dynamic-workspace (--workspace auto) MCP resources resolve active workspace cleanly.
    dyn_cache = tmp_path / "dyn_cache"
    ws_id_cfg = MCPServerConfig(
        workspace=repo,
        cache_dir=dyn_cache,
        dynamic_workspace=True,
        allowed_roots=(tmp_path,),
        auto_index=False,
        live_sync=False,
        output_mode="text",
        wire_format="markdown",
        tool_profile="compact",
        default_bug_mode="light",
    )
    from ontograph.config import workspace_id_for

    sync_workspace(
        repo,
        SyncOptions(
            cache_dir=dyn_cache / workspace_id_for(repo.resolve()),
            policy=IndexPolicy(cochange_enabled=False),
        ),
    )
    dyn_srv, dyn_state = build_mcp_server(ws_id_cfg)

    async def _run_dyn() -> None:
        from mcp import types as mcp_types

        reg = getattr(dyn_state, "_workspace_registry", None)
        assert reg is not None
        ws_state = reg.get_or_create(repo)

        async def _roots_cb(_ctx: object) -> mcp_types.ListRootsResult:
            return mcp_types.ListRootsResult(roots=[mcp_types.Root(uri=repo.resolve().as_uri())])

        async with Client(dyn_srv, list_roots_callback=_roots_cb, mode="legacy") as client:
            rm_dyn = await client.read_resource("ontograph://repo-map")
            assert "# Repository Map" in rm_dyn.contents[0].text
            arch_dyn = await client.read_resource("ontograph://architecture")
            assert "# Codebase Context" in arch_dyn.contents[0].text
            roi_dyn = await client.read_resource("ontograph://roi")
            assert "# OntoGraph ROI Telemetry" in roi_dyn.contents[0].text
            rm_explicit = await client.read_resource(
                f"ontograph://workspaces/{ws_state.workspace_id}/repo-map"
            )
            assert "# Repository Map" in rm_explicit.contents[0].text

    try:
        asyncio.run(_run_dyn())
    finally:
        reg = getattr(dyn_state, "_workspace_registry", None)
        if reg is not None:
            reg.close_all()
        dyn_state.close()

    # 5. Standalone CLI commands: setup-semantic --dry-run, map, diff, skeleton, compress, roi.
    assert cli_main(["setup-semantic", "--dry-run", "--json"]) == 0
    sem_out = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
    assert sem_out["ok"] is True and sem_out["model"] == "bge-small-en-v1.5"
    assert sem_out["license"] == "MIT"

    assert cli_main(["map", "--workspace", str(repo), "--cache-dir", str(cache)]) == 0
    assert "# Repository Map" in capsys.readouterr().out  # type: ignore[attr-defined]

    assert cli_main(["diff", "--workspace", str(repo), "--cache-dir", str(cache)]) == 0
    assert "finalize_checkout_charge" in capsys.readouterr().out  # type: ignore[attr-defined]

    assert (
        cli_main(
            [
                "skeleton",
                "src/payments/settlement.py",
                "--workspace",
                str(repo),
                "--cache-dir",
                str(cache),
            ]
        )
        == 0
    )
    assert "finalize_checkout_charge" in capsys.readouterr().out  # type: ignore[attr-defined]

    log_file = tmp_path / "srv.log"
    log_file.write_text(noisy_srv, encoding="utf-8")
    assert cli_main(["compress", "--file", str(log_file)]) == 0
    assert "ERROR stripe webhook timeout" in capsys.readouterr().out  # type: ignore[attr-defined]

    assert cli_main(["roi", "--workspace", str(repo), "--cache-dir", str(cache), "--json"]) == 0
    roi_cli = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
    assert roi_cli["calls_total"] >= 5

    # 6. Subprocess CLI test preserving os.environ properly.
    repo_root = Path(__file__).resolve().parents[2]
    env_full = {**os.environ, "PYTHONPATH": str(repo_root / "src")}
    proc_cli = subprocess.run(
        [sys.executable, "-m", "ontograph", "setup-semantic", "--dry-run", "--json"],
        capture_output=True,
        text=True,
        check=True,
        env=env_full,
    )
    assert json.loads(proc_cli.stdout)["ok"] is True

    # 7. Edit-ready formatter smoke check.
    er_txt = format_edit_ready_lines("def foo():\n    return 1", start_line=40, include_hash=True)
    assert "40:" in er_txt and "| def foo():" in er_txt


def test_phase_d_unindexed_fast_scan(tmp_path: Path) -> None:
    unindexed = tmp_path / "fresh_repo"
    unindexed.mkdir()
    (unindexed / "billing.py").write_text(
        "def charge_invoice(amount: int) -> bool:\n    return amount > 0\n",
        encoding="utf-8",
    )
    cfg = MCPServerConfig(
        workspace=unindexed,
        cache_dir=tmp_path / "fresh_cache",
        auto_index=False,
        live_sync=False,
        output_mode="text",
        wire_format="markdown",
        tool_profile="compact",
        default_bug_mode="light",
    )
    srv, state = build_mcp_server(cfg)

    async def _run() -> None:
        async with Client(srv) as client:
            r = await client.call_tool("locate_bug", {"query": "charge_invoice billing failure"})
            txt = r.content[0].text
            assert "PROVISIONAL_UNINDEXED" in txt and "billing.py" in txt

    try:
        asyncio.run(_run())
    finally:
        state.close()
