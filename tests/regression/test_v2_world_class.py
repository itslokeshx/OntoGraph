"""Comprehensive regression tests for OntoGraph v2 (Phases A, B, C, and D)."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from mcp.client.client import Client

from ontograph.config import IndexPolicy
from ontograph.context_packing.markdown_renderer import (
    MAX_INLINE_MARKDOWN_BYTES,
    format_edit_ready_lines,
    render_pack_markdown,
)
from ontograph.graph.lifted import (
    LiftedRelation,
    build_lifted_file_subgraph,
    compute_lifted_node_features,
    propagate_lifted_scores,
    rank_lifted_repo_map,
)
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.inference import InferenceConfig, InferenceEngine, RankingMode
from ontograph.inference.gnn_v2 import (
    LiftedBatchV2,
    LiftedGNNV2Config,
    LiftedRelGATv2NumPyModel,
)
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
from ontograph.retrieval.features_v2 import FEATURE_V2_DIM, extract_feature_matrix_v2
from ontograph.retrieval.lexical import distill_log_query_terms, tokenize_query_terms
from ontograph.retrieval.semantic import LocalSubwordSemanticAdapter
from ontograph.retrieval.semantic_onnx import OnnxLocalEncoderAdapter
from ontograph.snapshots import pin_snapshot
from ontograph.training.features import enforce_direct_anchor_protection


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
        "    # Validates lease expiration for checkout settlement.\n"
        "    if not token:\n"
        "        raise ValueError('cart lock expired')\n"
        "    return token.startswith('lk_')\n",
        encoding="utf-8",
    )
    (repo / "src" / "payments" / "settlement.py").write_text(
        "from src.utils.retry_guard import guard_stripe_lock\n\n"
        "def finalize_checkout_charge(order_id: str, lock_token: str) -> dict[str, str]:\n"
        "    \"\"\"Settle captured funds after confirming lock ownership.\"\"\"\n"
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
    # Build a realistic 100-line noisy log where the true failure sits at line 94.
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

    # Direct tokenizer must not exhaust 32-token cap on early timestamps/INFO headers.
    toks = [t.lower() for t in tokenize_query_terms(noisy_log)]
    assert "cart" in toks
    assert "lock" in toks
    assert "expired" in toks
    assert "webhook" in toks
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
    assert "expired" in distilled
    assert "signature" in distilled
    assert "checkout" in distilled

    # Pasting >16 KiB multiline log into query must auto-compact instead of rejecting.
    big_log = "\n".join(lines * 3)
    assert len(big_log.encode("utf-8")) > 16_384
    res_big = proc.process(DiagnosticInput(query=big_log), workspace_root=tmp_path)
    assert res_big.status == InputStatus.OK
    assert res_big.query_compacted is True

    # End-to-end vague-log retrieval finds settlement.py / retry_guard.py in top 3.
    repo, cache = _make_multihop_repo(tmp_path)
    eng = InferenceEngine(InferenceConfig(default_mode=RankingMode.LIGHT))
    loc = eng.locate_input(
        repo,
        DiagnosticInput(query="these errors are happening", log=noisy_log, limit=5),
        mode=RankingMode.LIGHT,
        cache_dir=cache,
    )
    top3_paths = [c.path for c in loc.candidates[:3]]
    assert "src/payments/settlement.py" in top3_paths
    assert "src/utils/retry_guard.py" in top3_paths


def test_phase_b_lifted_graph_semantic_bridge_features_v2_and_gnn_v2(tmp_path: Path) -> None:
    repo, cache = _make_multihop_repo(tmp_path)
    snap = pin_snapshot(repo, cache_dir=cache)
    try:
        rows = snap.conn.execute("SELECT file_id, path FROM files ORDER BY path ASC").fetchall()
        fids = [int(r[0]) for r in rows]
        fid_by_path = {str(r[1]): int(r[0]) for r in rows}

        # 3-hop FILE_A -> Sym_A -> CALLS -> Sym_B -> REV_CONTAINS -> FILE_B lifted into 1 edge.
        lifted = build_lifted_file_subgraph(snap, fids)
        rel_pairs = {(e.src_file_id, e.dst_file_id, e.relation) for e in lifted.edges}
        assert (
            fid_by_path["src/api/checkout.py"],
            fid_by_path["src/payments/settlement.py"],
            LiftedRelation.FILE_CALLS,
        ) in rel_pairs
        assert (
            fid_by_path["src/payments/settlement.py"],
            fid_by_path["src/utils/retry_guard.py"],
            LiftedRelation.FILE_CALLS,
        ) in rel_pairs

        # 2-hop lifted propagation reaches retry_guard.py from checkout.py.
        prop = propagate_lifted_scores(
            lifted, {fid_by_path["src/api/checkout.py"]: 1.0}, steps=2, alpha=0.3
        )
        assert prop.get(fid_by_path["src/payments/settlement.py"], 0.0) > 0.0
        assert prop.get(fid_by_path["src/utils/retry_guard.py"], 0.0) > 0.0

        # features-v2 extends frozen 40-slot v1 additively to 48 slots.
        v1 = np.zeros((len(fids), 40), dtype=np.float32)
        bundle = extract_feature_matrix_v2(
            v1, lifted, fids, {fid_by_path["src/api/checkout.py"]: 1.0}
        )
        assert bundle.features_v2.shape == (len(fids), FEATURE_V2_DIM)
        assert FEATURE_V2_DIM == 48
        extra = compute_lifted_node_features(
            lifted, fids, {fid_by_path["src/api/checkout.py"]: 1.0}
        )
        assert extra.shape == (len(fids), 8)
        assert float(extra.sum()) > 0.0

        # Pure-NumPy Lifted Rel-GATv2 v2 joint file + symbol scoring & bundle round-trip.
        cfg = LiftedGNNV2Config(hidden_dim=32, num_layers=2, num_heads=4)
        model = LiftedRelGATv2NumPyModel.init_random(cfg, seed=7)
        anchors = np.zeros(len(fids), dtype=np.float32)
        anchors[0] = 1.0
        base = np.linspace(1.0, 0.2, len(fids), dtype=np.float32)
        batch = LiftedBatchV2(
            file_features=bundle.features_v2,
            base_scores=base,
            is_direct_anchor=anchors,
            edge_src=lifted.edge_src,
            edge_dst=lifted.edge_dst,
            edge_rel=lifted.edge_rel,
            edge_weight=lifted.edge_weight,
            symbol_features=np.ones((3, 8), dtype=np.float32),
            symbol_to_file=np.array([0, 1, 2], dtype=np.int32),
        )
        f_sc, s_sc = model.forward(batch)
        assert f_sc.shape == (len(fids),)
        assert s_sc is not None and s_sc.shape == (3,)
        assert np.all(np.isfinite(f_sc)) and np.all(np.isfinite(s_sc))
        # Direct anchor must remain strictly top-ranked.
        prot = enforce_direct_anchor_protection(f_sc, anchors)
        assert int(np.argmax(prot)) == 0

        bdir = tmp_path / "gnn_v2_bundle"
        model.save_bundle(bdir, provenance={"test": True})
        loaded = LiftedRelGATv2NumPyModel.load_bundle(bdir)
        f_sc2, s_sc2 = loaded.forward(batch)
        assert np.allclose(f_sc, f_sc2, atol=1e-6)
        assert s_sc2 is not None and np.allclose(s_sc, s_sc2, atol=1e-6)

        # RepoMap ranks core modules deterministically.
        rmap = rank_lifted_repo_map(snap, max_files=10)
        assert len(rmap) >= 3
        rm_md = render_repo_map_markdown(snap)
        assert rm_md.startswith("# Repository Map")
        assert len(rm_md.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
    finally:
        snap.close()

    # Subword semantic bridge produces higher cosine similarity for morphological matches.
    sub = LocalSubwordSemanticAdapter()
    vecs = sub.encode_texts(
        [
            "checkout settlement expired webhook",
            "path:src/payments/settlement.py sym:finalize_checkout_charge",
            "path:ui/theme/colors.css sym:palette_dark_mode",
        ]
    )
    sim_rel = float(np.dot(vecs[0], vecs[1]))
    sim_irr = float(np.dot(vecs[0], vecs[2]))
    assert sim_rel > sim_irr

    # ONNX adapter reports unavailable cleanly when no local model dir is installed.
    onnx_missing = OnnxLocalEncoderAdapter(model_dir=tmp_path / "missing_onnx")
    assert onnx_missing.available() is False


def test_phase_c_tools_edit_ready_roi_and_compact_mcp_resources(tmp_path: Path) -> None:
    repo, cache = _make_multihop_repo(tmp_path)

    # Edit-ready line numbering with optional short hashes.
    er_txt = format_edit_ready_lines("def foo():\n    return 1", start_line=40, include_hash=True)
    assert "40:" in er_txt and "| def foo():" in er_txt
    assert "41:" in er_txt and "|     return 1" in er_txt

    # Lossless edit-ready Markdown preserves comments on [PRIMARY].
    bug_doc = {
        "type": "bug_localization",
        "st": "OK",
        "ranker": "compact_gnn",
        "paths": ["src/a.py"],
        "items": [
            {
                "rk": 1,
                "p": 0,
                "ls": 1,
                "le": 7,
                "primary": True,
                "complete": True,
                "ex": (
                    "def run():\n"
                    "    # line 1 comment\n"
                    "    # line 2 comment\n"
                    "    # line 3 comment\n"
                    "    # line 4 comment\n"
                    "    # line 5 comment\n"
                    "    return 42"
                ),
            }
        ],
    }
    md_er = render_pack_markdown(bug_doc, edit_ready=True, line_numbers=True)
    assert "[PRIMARY, COMPLETE, EDIT-READY]" in md_er
    assert "# line 4 comment" in md_er
    assert "7:" in md_er and "return 42" in md_er

    # CLI output compressor achieves high reduction while preserving failure + summary.
    noisy_pytest = "\n".join(
        [
            *[f"tests/test_ok_{i}.py::test_pass PASSED" for i in range(180)],
            "FAILED tests/test_settlement.py::test_finalize_checkout_charge - AssertionError: bad",
            "1 failed, 180 passed in 4.21s",
        ]
    )
    comp_md, comp_stats = compress_cli_output(noisy_pytest, max_bytes=2048)
    assert "FAILED tests/test_settlement.py" in comp_md
    assert "1 failed, 180 passed" in comp_md
    assert comp_stats["reduction_pct"] >= 60

    # Git diff impact maps edited lines -> changed symbols -> callers + targeted tests.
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
        skel_md, avoided = build_file_skeleton(snap, ["src/payments/settlement.py"])
        assert "finalize_checkout_charge" in skel_md
        assert avoided >= 0

        diff_md, _ = analyze_git_diff_impact(repo, snap, base="HEAD")
        assert "finalize_checkout_charge" in diff_md
        assert "src/api/checkout.py" in diff_md
        assert "tests/test_settlement.py" in diff_md
    finally:
        snap.close()

    # ROI ledger persists counts strictly inside cache_dir.
    ledger = WorkspaceROILedger(cache)
    ledger.record(bytes_delivered=1200, raw_source_bytes_avoided=12000, log_bytes_distilled=4000)
    rs = ledger.snapshot()
    assert rs.calls_total == 1 and rs.est_native_tokens_avoided == 3000
    assert "$0.0090" in format_roi_markdown(rs)

    # Compact MCP server exposes v2 modes + 3 static resources while staying <= 1,900 B wire.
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

    async def _run() -> None:
        async with Client(srv) as client:
            tools_res = await client.list_tools()
            wire_b = len(
                tools_res.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8")
            )
            assert wire_b <= 1_900, f"compact tools/list exceeded 1900B: {wire_b}B"

            r_skel = await client.call_tool(
                "inspect_symbol", {"mode": "skeleton", "symbol": "src/payments/settlement.py"}
            )
            assert "finalize_checkout_charge" in r_skel.content[0].text

            r_diff = await client.call_tool("inspect_symbol", {"mode": "diff"})
            assert "src/api/checkout.py" in r_diff.content[0].text

            r_comp = await client.call_tool(
                "expand_context", {"handle": "compress", "text": noisy_pytest}
            )
            assert "FAILED tests/test_settlement.py" in r_comp.content[0].text

            res_list = await client.list_resources()
            uris = {str(r.uri) for r in res_list.resources}
            assert {"ontograph://repo-map", "ontograph://architecture", "ontograph://roi"} <= uris

            rm = await client.read_resource("ontograph://repo-map")
            rm_txt = rm.contents[0].text
            assert "# Repository Map" in rm_txt

            roi_r = await client.read_resource("ontograph://roi")
            assert "# OntoGraph ROI Telemetry" in roi_r.contents[0].text

    try:
        asyncio.run(_run())
    finally:
        state.close()


def test_phase_d_unindexed_fast_scan_and_train_script_dry_run(tmp_path: Path) -> None:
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
            assert "PROVISIONAL_UNINDEXED" in txt
            assert "billing.py" in txt

    try:
        asyncio.run(_run())
    finally:
        state.close()

    # Validate scripts/train_gnn_v2.py --dry-run executes cleanly without PyTorch.
    repo_root = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [sys.executable, str(repo_root / "scripts" / "train_gnn_v2.py"), "--dry-run"],
        capture_output=True,
        text=True,
        check=True,
        env={"PYTHONPATH": str(repo_root / "src")},
    )
    plan = json.loads(proc.stdout)
    assert plan["schema_version"] == "features-v2"
    assert plan["feature_dim"] == 48
    assert plan["parameter_count"] > 0
