from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import time
from pathlib import Path

import pytest

from ontograph.config import IndexPolicy
from ontograph.context_packing.delivery import record_packed_delivery
from ontograph.context_packing.excerpts import EvidenceSpan, fold_oversized_function
from ontograph.context_packing.expansion import BudgetedExpansionStore
from ontograph.context_packing.packers import pack_bug_localization
from ontograph.extractors.universal_tags import is_universal_tags_available
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.index.watcher import _LinuxInotifyBackend
from ontograph.inference.contracts import (
    LocateResult,
    ModelHealth,
    RankedCandidate,
    RankingMetadata,
)
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_locate_bug
from ontograph.mcp.schemas import LocateBugArgs
from ontograph.mcp.server import SERVER_INSTRUCTIONS, build_mcp_server
from ontograph.resolve.scip import discover_local_scip_artifact


def _logical_snapshot(
    db_path: Path,
) -> tuple[
    list[tuple[str, str]],
    int,
    list[tuple[int, str]],
    list[tuple[str, str, int, float, int]],
]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        files_rows = [
            (str(r[0]), str(r[1]))
            for r in conn.execute("SELECT path, sha256 FROM files ORDER BY path ASC").fetchall()
        ]
        inv_n = int(conn.execute("SELECT COUNT(*) FROM inventory").fetchone()[0])
        nodes_rows = [
            (int(r[0]), str(r[1]))
            for r in conn.execute(
                "SELECT kind, symbol_key FROM nodes ORDER BY kind ASC, symbol_key ASC"
            ).fetchall()
        ]
        edges_rows = [
            (str(r[0]), str(r[1]), int(r[2]), float(r[3]), int(r[4]))
            for r in conn.execute(
                "SELECT s.symbol_key, d.symbol_key, e.family, e.confidence, e.trusted "
                "FROM edges e JOIN nodes s ON s.node_id = e.src_id "
                "JOIN nodes d ON d.node_id = e.dst_id "
                "ORDER BY s.symbol_key ASC, d.symbol_key ASC, e.family ASC"
            ).fetchall()
        ]
        return files_rows, inv_n, nodes_rows, edges_rows
    finally:
        conn.close()


def test_p1_fast_dirty_sync_equiv_and_payload_reuse(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    for i in range(40):
        (repo / f"m{i:02d}.py").write_text(f"def f{i}(x):\n    return x + {i}\n", encoding="utf-8")

    c_inc = tmp_path / "cache_inc"
    c_full = tmp_path / "cache_full"
    pol = IndexPolicy(cochange_enabled=False)

    r1 = sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert r1.generation == 1

    (repo / "m01.py").write_text("def f1(x):\n    return x + 999\n", encoding="utf-8")
    r_body = sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol, dirty_paths=("m01.py",)))
    assert r_body.generation == 2
    assert r_body.work_counts.get("payload_reused") == 1
    assert _logical_snapshot(c_inc / "index.db")[1] == 40

    (repo / "m02.py").write_text(
        "def f2(x):\n    return x + 2\ndef f2_extra(y):\n    return y * 3\n",
        encoding="utf-8",
    )
    (repo / "m40.py").write_text("def f40(z):\n    return z - 1\n", encoding="utf-8")
    (repo / "m03.py").unlink()
    (repo / "m04.py").rename(repo / "m04_renamed.py")
    sync_workspace(
        repo,
        SyncOptions(
            cache_dir=c_inc,
            policy=pol,
            dirty_paths=("m02.py", "m40.py", "m03.py", "m04.py", "m04_renamed.py"),
        ),
    )

    sync_workspace(repo, SyncOptions(cache_dir=c_full, policy=pol, force=True))
    assert _logical_snapshot(c_inc / "index.db") == _logical_snapshot(c_full / "index.db")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux inotify only")
def test_p1_linux_inotify_backend_and_watch_cap_fallback(tmp_path: Path) -> None:
    repo = tmp_path / "ws"
    repo.mkdir()
    cdir = tmp_path / "cache"
    cdir.mkdir()
    backend = _LinuxInotifyBackend(repo, cdir, IndexPolicy(cochange_enabled=False))
    try:
        (repo / "hello.py").write_text("x = 1\n", encoding="utf-8")
        deadline = time.monotonic() + 2.0
        seen: list[str] = []
        while time.monotonic() < deadline and "hello.py" not in seen:
            for ev in backend.read_events(timeout_s=0.1):
                seen.append(ev.path)
        assert "hello.py" in seen
    finally:
        backend.close()

    with pytest.raises(OSError):
        _LinuxInotifyBackend(repo, cdir, IndexPolicy(cochange_enabled=False), max_watches=0)


def test_p1_ast_folding_and_delivery_semantics() -> None:
    lines = ["def handle_order(req, ctx):\n", "    if not req:\n", "        return None\n"]
    lines.extend([f"    unrelated_{i} = {i}\n" for i in range(1, 21)])
    lines.append("    if ctx.broken_flag:\n")
    lines.append("        return {'error': 'bad'}\n")
    lines.extend([f"    other_{i} = {i}\n" for i in range(1, 21)])
    lines.append("    return {'ok': True}\n")

    ls, le, folded_txt, _red, folded = fold_oversized_function(
        lines,
        1,
        len(lines),
        cap_bytes=1200,
        query_terms={"broken_flag"},
        hash_comments=True,
        min_fold_lines=8,
    )
    assert folded is True
    assert ls == 1 and le == len(lines)
    assert "folded L" in folded_txt
    assert "broken_flag" in folded_txt
    assert "return {'ok': True}" in folded_txt

    sp = EvidenceSpan(
        path="svc.py",
        line_start=ls,
        line_end=le,
        text=folded_txt,
        qualname="handle_order",
        complete=False,
        partial=True,
        folded=True,
    )
    store = BudgetedExpansionStore()
    rm = RankingMetadata(
        requested_mode="light",
        actual_ranker="light_c1",
        model_id="deterministic_c1",
        model_version="v1",
        health_status=ModelHealth.READY,
        degraded=False,
        fallback_reason=None,
        protect_direct_anchors=True,
        anchor_retention_enforced=True,
        schema_digest="s",
        ontology_schema_hash="o",
        dataset_digest=None,
        ranking_ms=0.1,
        weights_load_ms=0.0,
        artifact_size_bytes=0,
    )
    cand = RankedCandidate(
        rank=1,
        file_id=1,
        path="svc.py",
        score=1.0,
        base_score=1.0,
        c1_rank=1,
        is_direct_anchor=False,
        anchor_retained_in_pool=True,
        in_projected_graph=True,
        channels=("bm25",),
        protection="none",
        parse_status="ok",
        sha256="0" * 64,
    )
    loc = LocateResult(
        snapshot_id="gen:1:abc",
        generation=1,
        workspace_id="ws1",
        retrieval_status="OK",
        evidence_strength="strong",
        regime="lexical",
        degraded_reasons=(),
        candidates=(cand,),
        ranking=rm,
        retrieval_ms=0.1,
        total_ms=0.2,
        projected_nodes=1,
        projected_edges=0,
        total_pool_size=1,
        query_compacted=False,
    )
    packed, raw, _toks = pack_bug_localization(loc, extra_spans={"svc.py": [sp]})
    it0 = packed["items"][0]
    assert it0.get("folded") is True
    assert it0.get("partial") is True
    assert it0.get("complete") is not True
    assert it0["ls"] == 1 and it0["le"] == len(lines)

    record_packed_delivery(
        store,
        packed,
        raw,
        workspace_id="ws1",
        snapshot_id="gen:1:abc",
    )
    assert store._was_sent("ws1", "gen:1:abc", "svc.py", 6, 15) is False


def test_p1_polyglot_universal_call_edges(tmp_path: Path) -> None:
    if not is_universal_tags_available():
        pytest.skip("optional [grammars] extra not installed")
    repo = tmp_path / "poly"
    repo.mkdir()
    (repo / "go_pkg").mkdir()
    (repo / "go_pkg" / "helper.go").write_text(
        "package gopkg\nfunc AlphaHelper(x int) int { return x + 1 }\n", encoding="utf-8"
    )
    (repo / "go_pkg" / "caller.go").write_text(
        "package gopkg\nfunc AlphaCaller(x int) int { return AlphaHelper(x) }\n", encoding="utf-8"
    )
    (repo / "helper.php").write_text(
        "<?php\nfunction beta_helper($x) { return $x + 1; }\n", encoding="utf-8"
    )
    (repo / "caller.php").write_text(
        "<?php\nfunction beta_caller($x) { return beta_helper($x); }\n", encoding="utf-8"
    )
    (repo / "helper.cpp").write_text(
        "int gamma_helper(int x) { return x + 1; }\n", encoding="utf-8"
    )
    (repo / "caller.cpp").write_text(
        "int gamma_caller(int x) { return gamma_helper(x); }\n", encoding="utf-8"
    )
    (repo / "Helper.java").write_text(
        "package demo;\n"
        "public class Helper { public static int deltaHelp(int x) { return x + 1; } }\n",
        encoding="utf-8",
    )
    (repo / "Caller.java").write_text(
        "package demo;\n"
        "public class Caller { public int deltaCall(int x) { return Helper.deltaHelp(x); } }\n",
        encoding="utf-8",
    )
    (repo / "helper.rs").write_text(
        "pub fn epsilon_helper(x: i32) -> i32 { x + 1 }\n", encoding="utf-8"
    )
    (repo / "caller.rs").write_text(
        "pub fn epsilon_caller(x: i32) -> i32 { epsilon_helper(x) }\n", encoding="utf-8"
    )

    cdir = tmp_path / "cache"
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)))
    conn = sqlite3.connect(f"file:{cdir / 'index.db'}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT f.language, e.confidence, e.provenance FROM edges e "
            "JOIN files f ON f.path = e.source_file "
            "WHERE e.family = 2 AND e.trusted = 1"
        ).fetchall()
    finally:
        conn.close()
    langs_found = {str(r[0]) for r in rows}
    assert {"go", "php", "cpp", "java", "rust"}.issubset(langs_found)
    assert all(float(r[1]) <= 0.65 for r in rows)
    assert all(str(r[2]).startswith("tags:") for r in rows)


def test_p1_passive_scip_auto_discovery_and_symlink_reject(tmp_path: Path) -> None:
    repo = tmp_path / "scip_repo"
    repo.mkdir()
    assert discover_local_scip_artifact(repo) is None

    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    sym = repo / "index.scip.json"
    sym.symlink_to(outside)
    assert discover_local_scip_artifact(repo) is None
    sym.unlink()

    scip_dir = repo / ".ontograph"
    scip_dir.mkdir()
    scip_file = scip_dir / "scip.json"
    scip_file.write_text(
        '{"metadata":{"toolInfo":{"name":"test"}},"documents":[]}', encoding="utf-8"
    )
    assert discover_local_scip_artifact(repo) == scip_file.resolve()


def test_p1_mcp_schema_ceiling_determinism_and_session_pin(tmp_path: Path) -> None:
    repo = tmp_path / "mcp_repo"
    repo.mkdir()
    (repo / "billing.py").write_text(
        "def charge_invoice(amount, rate):\n    return amount * rate\n", encoding="utf-8"
    )
    cdir = tmp_path / "cache"
    r1 = sync_workspace(
        repo,
        SyncOptions(
            cache_dir=cdir,
            policy=IndexPolicy(cochange_enabled=False, max_retained_generations=2),
        ),
    )

    cfg = MCPServerConfig(workspace=repo, cache_dir=cdir, default_bug_mode="light")
    srv, state = build_mcp_server(cfg)
    tools = asyncio.run(srv.list_tools())
    schemas_b = sum(len(json.dumps(t.input_schema, separators=(",", ":")).encode()) for t in tools)
    desc_b = sum(len((t.description or "").encode()) for t in tools)
    total_b = schemas_b + desc_b + len(SERVER_INSTRUCTIONS.encode())
    assert len(tools) == 7
    assert total_b < 6500

    p1 = handle_locate_bug(
        state,
        LocateBugArgs(query="charge_invoice rate bug"),
        session_scope="sess_a",
    )
    p2 = handle_locate_bug(
        state,
        LocateBugArgs(query="charge_invoice rate bug"),
        session_scope="sess_b",
    )
    d1 = json.loads(p1.content[0].text)
    d2 = json.loads(p2.content[0].text)
    d1.pop("cont", None)
    d2.pop("cont", None)
    assert p1.structured_content == p2.structured_content
    assert d1 == d2

    (repo / "billing.py").write_text(
        "def charge_invoice(amount, rate):\n    return amount + rate\n", encoding="utf-8"
    )
    r2 = sync_workspace(
        repo,
        SyncOptions(
            cache_dir=cdir,
            policy=IndexPolicy(cochange_enabled=False, max_retained_generations=2),
        ),
    )
    assert r2.generation > r1.generation
    snap_pinned, _fresh_info = state.open_snapshot(check_live=False, session_scope="sess_a")
    try:
        assert snap_pinned.generation == r1.generation
    finally:
        snap_pinned.close()
