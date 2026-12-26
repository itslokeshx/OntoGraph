"""Phase E regression & adversarial suite: deadlines, cancel, bounded semantic, cache, security."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest

from ontograph.api import sync
from ontograph.graph.lifted import compute_sparse_pagerank
from ontograph.inference.config import InferenceConfig, RankingMode
from ontograph.inference.engine import InferenceEngine
from ontograph.intelligence.contracts import ExecutionRoute, RouteRequest
from ontograph.intelligence.router import AdaptiveOptimizationController
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import LocateBugArgs, handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.retrieval.contracts import RetrievalProfile, RetrievalRequest, RetrievalStatus
from ontograph.retrieval.discovery import discover_graph_candidates
from ontograph.retrieval.lexical import run_fts_bm25
from ontograph.retrieval.policy import StageDeadline, scoped_sqlite_interrupt
from ontograph.retrieval.semantic import (
    DeterministicDoubleAdapter,
    DisabledAdapter,
    EncoderSpec,
    LocalSubwordSemanticAdapter,
    PersistentSemanticStore,
    SemanticVectorCache,
    build_redacted_file_card,
    run_optional_semantic_channel,
)
from ontograph.retrieval.semantic_onnx import OnnxLocalEncoderAdapter
from ontograph.retrieval.service import RetrievalService
from ontograph.snapshots import pin_snapshot


def _make_repo(root: Path, n_extra: int = 24) -> Path:
    """Create a generic multi-module repository fixture with controllable scale."""
    (root / "src" / "gateway").mkdir(parents=True)
    (root / "src" / "orders").mkdir(parents=True)
    (root / "src" / "inventory").mkdir(parents=True)
    (root / "src" / "extra").mkdir(parents=True)

    (root / "src" / "gateway" / "checkout.py").write_text(
        "from src.orders.reservation import reserve_inventory_slot\n\n"
        "def submit_checkout_order(sku: str, qty: int) -> dict:\n"
        "    if qty <= 0:\n"
        "        raise ValueError('HTTP 502 bad quantity')\n"
        "    return reserve_inventory_slot(sku, qty)\n",
        encoding="utf-8",
    )
    (root / "src" / "orders" / "reservation.py").write_text(
        "from src.inventory.bin_ledger import decrement_shelf_units\n\n"
        "def reserve_inventory_slot(sku: str, qty: int) -> dict:\n"
        "    left = decrement_shelf_units(sku, qty)\n"
        "    if left < 0:\n"
        "        raise RuntimeError('SQLSTATE 23505 oversold unit')\n"
        "    return {'sku': sku, 'left': left}\n",
        encoding="utf-8",
    )
    (root / "src" / "inventory" / "bin_ledger.py").write_text(
        "BINS = {'A1': 10}\n\n"
        "def decrement_shelf_units(sku: str, qty: int) -> int:\n"
        "    BINS[sku] = BINS.get(sku, 0) - qty\n"
        "    return BINS[sku]\n",
        encoding="utf-8",
    )
    for i in range(n_extra):
        (root / "src" / "extra" / f"mod_{i:04d}.py").write_text(
            f"def compute_widget_{i}(val: int) -> int:\n"
            f"    return (val * 3 + {i}) % 97\n",
            encoding="utf-8",
        )
    return root


def test_e2_e3_deadlines_offline_vs_live_and_stage_propagation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache"))
    ws = _make_repo(tmp_path / "ws_dl", n_extra=40)
    sync(ws)

    # 1. StageDeadline preserves ONE monotonic deadline + serialization headroom without restart.
    t_now = time.monotonic()
    outer_dl = t_now + 0.400
    sd = StageDeadline(5000.0, start_monotonic=t_now, deadline_monotonic=outer_dl, reserve_ms=40.0)
    assert abs(sd.deadline_monotonic - outer_dl) < 1e-6
    assert sd.work_deadline_monotonic <= outer_dl - 0.039
    for st_name in ("diagnostics", "lexical", "semantic", "graph_features"):
        assert sd.stage_deadline(st_name) <= sd.work_deadline_monotonic + 1e-9

    # 2. Finding C regression: live locate() with tight deadline_ms MUST NOT bypass via offline!
    eng = InferenceEngine(InferenceConfig(default_mode=RankingMode.AUTO))
    t0 = time.perf_counter()
    res_live = eng.locate(
        ws,
        query="vague reservation inventory problem",
        deadline_ms=1.0,
        mode=RankingMode.AUTO,
    )
    dt_live_ms = (time.perf_counter() - t0) * 1000.0
    assert res_live.retrieval_status == "DEADLINE_EXCEEDED" or res_live.ranking.degraded
    assert res_live.ranking.actual_ranker == "light_c1"
    assert dt_live_ms < 250.0

    # 3. Explicit offline evaluation mode stays deterministic & ignores tight wall-clock deadline.
    res_off = eng.locate(
        ws,
        query="vague reservation inventory problem",
        deadline_ms=1.0,
        deterministic_offline=True,
        mode=RankingMode.AUTO,
    )
    assert res_off.retrieval_status in ("OK", "WEAK_EVIDENCE")
    assert len(res_off.candidates) > 0

    # 4. Direct handle_locate_bug enforces deadline even without _REQUEST_DEADLINE_MONO.
    st = MCPAppState(
        MCPServerConfig(
            workspace=ws,
            auto_index=False,
            live_sync=False,
            wire_format="markdown",
            tool_profile="compact",
        )
    )
    try:
        r_exp = handle_locate_bug(
            st,
            LocateBugArgs(query="vague reservation problem"),
            deadline_monotonic=time.monotonic() - 0.1,
        )
        txt = getattr(r_exp.content[0], "text", "")
        assert "DEADLINE_EXCEEDED" in txt
    finally:
        st.close()

    # 5. Scoped SQLite progress handler interrupts slow query cleanly & restores handler on exit.
    c1 = sqlite3.connect(":memory:")
    c2 = sqlite3.connect(":memory:")
    try:
        ev = threading.Event()
        ev.set()
        with (
            pytest.raises(sqlite3.OperationalError, match="interrupt"),
            scoped_sqlite_interrupt(c1, cancel_event=ev, step_interval=200),
        ):
            c1.execute(
                "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM cnt LIMIT 500000)"
                " SELECT SUM(x) FROM cnt"
            ).fetchall()
        # Handler cleaned up on c1 and unrelated connection c2 completely unaffected!
        assert c1.execute("SELECT 42").fetchone()[0] == 42
        assert c2.execute("SELECT 99").fetchone()[0] == 99
    finally:
        c1.close()
        c2.close()

    # 6. Lexical, graph discovery, PageRank, and semantic microbatch all respect deadlines.
    snap = pin_snapshot(ws)
    try:
        lex_exp = run_fts_bm25(
            snap, "submit_checkout_order", deadline_monotonic=time.monotonic() - 0.1
        )
        assert lex_exp.hits == []
        fids = [
            int(r[0]) for r in snap.conn.execute("SELECT file_id FROM files LIMIT 3").fetchall()
        ]
        disc_exp = discover_graph_candidates(
            snap, fids, existing_file_ids=set(fids), deadline_monotonic=time.monotonic() - 0.1
        )
        assert disc_exp.stats.deadline_hit is True
    finally:
        snap.close()

    pr_lim = compute_sparse_pagerank(
        3, [0, 1], [1, 2], [1.0, 1.0], max_iter=100, deadline_monotonic=time.monotonic() - 1.0
    )
    assert pr_lim.iterations <= 1 and pr_lim.converged is False

    # Semantic microbatch stops cleanly when deadline expires mid-batch.
    slow_ad = DeterministicDoubleAdapter(dim=16, sleep_s=0.015)
    cards = [
        (i, f"src/f{i}.py", "python", f"sha{i}", "PARSED", f"path:src/f{i}.py\nsym:fn_{i}")
        for i in range(12)
    ]
    _, s_stats = run_optional_semantic_channel(
        adapter=slow_ad,
        cache=SemanticVectorCache(),
        workspace_id="w_dl",
        generation=1,
        query_text="find widget",
        file_cards=cards,
        deadline_monotonic=time.monotonic() + 0.04,
        batch_size=2,
    )
    assert s_stats["status"] in ("TIMEOUT", "PARTIAL_TIMEOUT")
    assert s_stats["encoded_count"] < len(cards) + 1


def test_e4_cooperative_cancellation_and_worker_bounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache"))
    ws = _make_repo(tmp_path / "ws_cancel", n_extra=30)
    sync(ws)

    # 1. Cancellation stops lexical, discovery, and semantic microbatch processing promptly.
    snap = pin_snapshot(ws)
    try:
        ev = threading.Event()
        ev.set()
        assert run_fts_bm25(snap, "checkout", cancel_event=ev).hits == []
        fids = [
            int(r[0]) for r in snap.conn.execute("SELECT file_id FROM files LIMIT 3").fetchall()
        ]
        disc_c = discover_graph_candidates(
            snap, fids, existing_file_ids=set(fids), cancel_event=ev
        )
        assert disc_c.discovered == []
    finally:
        snap.close()

    # Cancel mid-batch inside semantic microbatch loop.
    cancel_mid = threading.Event()
    sub_ad = LocalSubwordSemanticAdapter(dim=64)
    cards = [
        (i, f"src/m{i}.py", "python", f"s{i}", "PARSED", f"path:src/m{i}.py\nsym:compute_{i}")
        for i in range(40)
    ]
    cancel_mid.set()
    hits_c, st_c = run_optional_semantic_channel(
        adapter=sub_ad,
        cache=SemanticVectorCache(),
        workspace_id="w_c",
        generation=1,
        query_text="compute item",
        file_cards=cards,
        cancel_event=cancel_mid,
        batch_size=4,
    )
    assert hits_c == [] and st_c["status"] == "CANCELLED" and st_c["encoded_count"] == 0

    # 2. Concurrent cancellation of one request does NOT affect an unrelated request,
    #    and worker accounting returns to 0 cleanly with subsequent requests responsive.
    cfg = MCPServerConfig(
        workspace=ws,
        auto_index=False,
        live_sync=False,
        wire_format="markdown",
        tool_profile="compact",
        max_concurrent_requests=4,
    )
    st = MCPAppState(cfg)
    try:
        ev_bad = threading.Event()
        ev_bad.set()
        ev_ok = threading.Event()

        def _run_one(cancel_ev: threading.Event, q: str) -> str:
            st.worker_started()
            try:
                r = handle_locate_bug(st, LocateBugArgs(query=q), cancel_event=cancel_ev)
                return getattr(r.content[0], "text", "")
            finally:
                st.worker_finished()

        with ThreadPoolExecutor(max_workers=4) as ex:
            f_bad = ex.submit(_run_one, ev_bad, "vague inventory failure")
            f_ok = ex.submit(_run_one, ev_ok, "submit_checkout_order")
            out_bad = f_bad.result(timeout=10)
            out_ok = f_ok.result(timeout=10)
        assert "CANCELLED" in out_bad
        assert "checkout.py" in out_ok
        assert st.active_workers == 0
        # Subsequent request succeeds cleanly.
        r_next = handle_locate_bug(st, LocateBugArgs(query="decrement_shelf_units"))
        assert "bin_ledger.py" in getattr(r_next.content[0], "text", "")
    finally:
        st.close()


def test_e6_e8_e9_semantic_cache_invalidation_quota_corruption_and_singleflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache"))
    cache_dir = tmp_path / "sem_disk"
    cache_dir.mkdir()
    mem_cache = SemanticVectorCache(max_bytes=512 * 1024)
    ad1 = DeterministicDoubleAdapter(dim=16, model_digest="m-v1")

    card_a = build_redacted_file_card(path="src/a.py", language="python", symbols=("alpha",))
    card_b = build_redacted_file_card(path="src/b.py", language="python", symbols=("beta",))
    cards = [
        (1, "src/a.py", "python", "sha_a_1", "PARSED", card_a),
        (2, "src/b.py", "python", "sha_b_1", "PARSED", card_b),
    ]

    # 1. Cold miss -> encodes query + 2 cards.
    h1, s1 = run_optional_semantic_channel(
        adapter=ad1,
        cache=mem_cache,
        workspace_id="ws1",
        generation=1,
        query_text="alpha handler",
        file_cards=cards,
        disk_cache_dir=cache_dir,
    )
    assert s1["status"] == "OK" and s1["encoded_count"] == 3 and len(h1) == 2

    # 2. Warm in-memory hit -> 0 encodings, exact same scores (<1e-6).
    h2, s2 = run_optional_semantic_channel(
        adapter=ad1,
        cache=mem_cache,
        workspace_id="ws1",
        generation=1,
        query_text="alpha handler",
        file_cards=cards,
        disk_cache_dir=cache_dir,
    )
    assert s2["encoded_count"] == 0 and s2["hits"] >= 2
    assert [x[1] for x in h1] == [x[1] for x in h2]
    assert abs(h1[0][5] - h2[0][5]) < 1e-6

    # 3. Fresh process (empty memory cache) hits SQLite disk cache -> 0 card encodings,
    #    matching uncached scores within int8 tolerance.
    h_disk, s_disk = run_optional_semantic_channel(
        adapter=ad1,
        cache=SemanticVectorCache(),
        workspace_id="ws1",
        generation=1,
        query_text="alpha handler",
        file_cards=cards,
        disk_cache_dir=cache_dir,
    )
    assert s_disk["disk_hits"] == 2 and s_disk["encoded_count"] == 1  # query only
    assert [x[1] for x in h1] == [x[1] for x in h_disk]
    assert abs(h1[0][5] - h_disk[0][5]) < 0.03

    # 4. Content hash change invalidates ONLY modified file (unchanged file still hits!).
    cards_edit = [
        (1, "src/a.py", "python", "sha_a_2", "PARSED", card_a),
        (2, "src/b.py", "python", "sha_b_1", "PARSED", card_b),
    ]
    _, s_ed = run_optional_semantic_channel(
        adapter=ad1,
        cache=mem_cache,
        workspace_id="ws1",
        generation=2,
        query_text="alpha handler",
        file_cards=cards_edit,
        disk_cache_dir=cache_dir,
    )
    assert s_ed["hits"] >= 1 and s_ed["encoded_count"] == 1

    # 5. Rename (path changed) invalidates; model_digest / tokenizer_id / workspace changes miss!
    card_ren = build_redacted_file_card(
        path="src/a_renamed.py", language="python", symbols=("alpha",)
    )
    _, s_ren = run_optional_semantic_channel(
        adapter=ad1,
        cache=mem_cache,
        workspace_id="ws1",
        generation=3,
        query_text="alpha handler",
        file_cards=[(1, "src/a_renamed.py", "python", "sha_a_1", "PARSED", card_ren)],
        disk_cache_dir=cache_dir,
    )
    assert s_ren["encoded_count"] == 1

    ad_m2 = DeterministicDoubleAdapter(dim=16, model_digest="m-v2")
    _, s_m2 = run_optional_semantic_channel(
        adapter=ad_m2,
        cache=mem_cache,
        workspace_id="ws1",
        generation=1,
        query_text="alpha handler",
        file_cards=cards,
        disk_cache_dir=cache_dir,
    )
    assert s_m2["encoded_count"] == 3

    ad_t2 = DeterministicDoubleAdapter(dim=16, model_digest="m-v1")
    ad_t2.spec = EncoderSpec(
        tier="test_double",
        model_id=ad1.spec.model_id,
        model_digest=ad1.spec.model_digest,
        tokenizer_id="tok-v2",
        dim=16,
    )
    _, s_t2 = run_optional_semantic_channel(
        adapter=ad_t2,
        cache=mem_cache,
        workspace_id="ws1",
        generation=1,
        query_text="alpha handler",
        file_cards=cards,
        disk_cache_dir=cache_dir,
    )
    assert s_t2["encoded_count"] == 3

    # Cross-workspace isolation: ws2 does NOT reuse ws1's cached entries.
    _, s_ws2 = run_optional_semantic_channel(
        adapter=ad1,
        cache=mem_cache,
        workspace_id="ws2",
        generation=1,
        query_text="alpha handler",
        file_cards=cards,
        disk_cache_dir=cache_dir,
    )
    assert s_ws2["hits"] == 0 and s_ws2["encoded_count"] == 3

    # 6. Corruption recovery + quota eviction (including WAL/SHM disk accounting).
    corrupt_dir = tmp_path / "corrupt_sem"
    corrupt_dir.mkdir()
    (corrupt_dir / "semantic_cache.sqlite").write_bytes(b"NOT_A_VALID_SQLITE_DB_HEADER" * 20)
    pstore = PersistentSemanticStore(corrupt_dir, max_disk_bytes=32 * 1024)
    assert pstore.get_many(["missing_k"], 16) == {}
    assert pstore.corruption_resets >= 1
    # Write enough 256-dim entries across multiple batches to trigger LRU quota eviction.
    rng = np.random.default_rng(7)
    for b in range(6):
        batch = [(f"k_{b}_{j}", rng.standard_normal(256).astype(np.float32)) for j in range(60)]
        pstore.put_many(batch)
    assert pstore.disk_usage_bytes() > 0
    assert pstore.evictions > 0

    # 7. Single-flight concurrent deduplication with independent waiter timeout.
    sf_ad = DeterministicDoubleAdapter(dim=16, model_digest="sf-v1", sleep_s=0.04)
    sf_cache = SemanticVectorCache()
    sf_cards = [(9, "src/sf.py", "python", "sha_sf", "PARSED", "path:src/sf.py\nsym:shared_fn")]

    def _sf_worker(dl_s: float) -> dict[str, object]:
        _, st_w = run_optional_semantic_channel(
            adapter=sf_ad,
            cache=sf_cache,
            workspace_id="ws_sf",
            generation=1,
            query_text="shared single flight",
            file_cards=sf_cards,
            deadline_monotonic=time.monotonic() + dl_s,
        )
        return st_w

    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(_sf_worker, 2.0) for _ in range(3)]
        f_short = ex.submit(_sf_worker, 0.005)
        res_list = [f.result(timeout=5) for f in futs]
        _ = f_short.result(timeout=5)
    assert all(r["status"] == "OK" for r in res_list)
    # 1 query + 1 card encoded once across 3 concurrent callers (deduplicated!).
    assert sf_ad.encode_calls <= 4
    assert sum(int(r["dedup_waits"]) for r in res_list) >= 1


def test_e5_e7_bounded_semantic_candidates_fallback_and_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache"))
    ws = _make_repo(tmp_path / "ws_400", n_extra=400)
    sync(ws)

    # 1. Exact structural route bypasses semantic completely.
    ctrl = AdaptiveOptimizationController(enabled=True)
    dec = ctrl.decide(RouteRequest(query="submit_checkout_order", tool_name="locate_bug"))
    assert dec.route == ExecutionRoute.EXACT_STRUCTURAL

    # 2. Bounded semantic evaluates strictly <= 192 candidates (never all 403 files!)
    #    and discloses non-exhaustive subset cleanly on vague zero-overlap queries.
    svc = RetrievalService(encoder=LocalSubwordSemanticAdapter(dim=128))
    req = RetrievalRequest(
        workspace_root=str(ws),
        query_text="obscure nonexistent conceptual anomaly",
        profile=RetrievalProfile.DEFAULT,
        enable_semantic=True,
        include_tests=False,
        include_docs=False,
        emit_receipt=True,
        limit=10,
    )
    resp, _, _ = svc.retrieve(req, max_semantic_candidates=128, enable_bounded_semantic=True)
    assert resp.receipt is not None
    sem_st = resp.receipt.semantic_stats
    assert int(sem_st["candidates_evaluated"]) <= 128
    assert sem_st["exhaustive"] is False
    assert any("semantic_subset:" in d for d in resp.degraded_reasons)

    # 3. Missing optional semantic runtime (DisabledAdapter / missing ONNX) falls back cleanly.
    svc_off = RetrievalService(encoder=DisabledAdapter())
    req_off = RetrievalRequest(
        workspace_root=str(ws),
        query_text="oversold inventory shelf units",
        profile=RetrievalProfile.DEFAULT,
        enable_semantic=True,
        limit=10,
    )
    resp_off, _, _ = svc_off.retrieve(req_off)
    assert resp_off.status in (RetrievalStatus.OK, RetrievalStatus.WEAK_EVIDENCE)
    assert any(c.path == "src/orders/reservation.py" for c in resp_off.results[:5])

    onnx_missing = OnnxLocalEncoderAdapter(model_dir=tmp_path / "nonexistent_onnx_dir")
    assert onnx_missing.available() is False
    assert "torch" not in sys.modules


def test_e14_security_branch_invalidation_and_real_stdio_mcp_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache"))
    ws = _make_repo(tmp_path / "ws_stdio", n_extra=20)
    outside = tmp_path / "outside_secret.py"
    outside.write_text("SECRET_TOKEN = 'sk-live-secret-999999999999'\n", encoding="utf-8")
    (ws / ".env").write_text("API_KEY=sk-live-env-secret-888888888888\n", encoding="utf-8")
    os.symlink(outside, ws / "src" / "escape_link.py")

    def _git(*args: str) -> None:
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "T",
            "GIT_AUTHOR_EMAIL": "t@e.com",
            "GIT_COMMITTER_NAME": "T",
            "GIT_COMMITTER_EMAIL": "t@e.com",
        }
        subprocess.run(["git", *args], cwd=ws, check=True, capture_output=True, env=env)

    _git("init", "-b", "main")
    _git("add", "src/gateway", "src/orders", "src/inventory", "src/extra")
    _git("commit", "-m", "init")
    sync(ws)

    # Branch switch + edit invalidates semantic card cache cleanly.
    _git("checkout", "-b", "feat/e-branch")
    (ws / "src" / "orders" / "branch_only.py").write_text(
        "def branch_exclusive_validator(x: int) -> bool:\n    return x > 0\n",
        encoding="utf-8",
    )
    _git("add", "src/orders/branch_only.py")
    _git("commit", "-m", "branch file")
    sync(ws)
    eng = InferenceEngine(InferenceConfig(default_mode=RankingMode.AUTO))
    r_br = eng.locate(ws, query="branch_exclusive_validator")
    assert any(c.path == "src/orders/branch_only.py" for c in r_br.candidates[:3])
    _git("checkout", "main")
    sync(ws)
    r_main = eng.locate(ws, query="branch_exclusive_validator")
    assert not any(c.path == "src/orders/branch_only.py" for c in r_main.candidates)

    # Real STDIO MCP subprocess check: compact catalog, exact, diag, vague, concurrent, recovery.
    repo_root = Path(__file__).resolve().parents[2]
    env = {
        **os.environ,
        "PYTHONPATH": str(repo_root / "src"),
        "ONTOGRAPH_CACHE_DIR": str(tmp_path / "cache"),
    }
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "ontograph.cli",
            "serve",
            "--workspace",
            str(ws),
            "--tool-profile",
            "compact",
            "--wire-format",
            "markdown",
            "--no-live-sync",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        text=True,
    )
    assert proc.stdin and proc.stdout

    def _send(msg: dict[str, object]) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    def _recv_many(expected_ids: set[int]) -> dict[int, dict[str, object]]:
        assert proc.stdout is not None
        got: dict[int, dict[str, object]] = {}
        while len(got) < len(expected_ids):
            ln = proc.stdout.readline()
            if not ln:
                err = proc.stderr.read() if proc.stderr else ""
                raise RuntimeError(f"EOF waiting for {expected_ids - set(got)}; stderr={err}")
            obj = json.loads(ln)
            oid = obj.get("id")
            if isinstance(oid, int) and oid in expected_ids:
                got[oid] = obj
        return got

    try:
        _send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "phase_e_test", "version": "1"},
                },
            }
        )
        _recv_many({1})
        _send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

        # Compact catalog <= 1,900 B
        _send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        r2 = _recv_many({2})[2]
        assert len(json.dumps(r2).encode("utf-8")) <= 1900

        # 4 concurrent calls (exact + diagnostic + vague + path traversal security check)
        _send(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {"name": "locate_bug", "arguments": {"query": "submit_checkout_order"}},
            }
        )
        _send(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "locate_bug",
                    "arguments": {
                        "query": "HTTP 502 SQLSTATE 23505 failure",
                        "log": 'File "src/gateway/checkout.py", line 6, in submit_checkout_order',
                    },
                },
            }
        )
        _send(
            {
                "jsonrpc": "2.0",
                "id": 12,
                "method": "tools/call",
                "params": {
                    "name": "locate_bug",
                    "arguments": {"query": "negative stock balance after reserving units"},
                },
            }
        )
        _send(
            {
                "jsonrpc": "2.0",
                "id": 13,
                "method": "tools/call",
                "params": {
                    "name": "locate_bug",
                    "arguments": {
                        "query": "SECRET_TOKEN",
                        "paths": ["../outside_secret.py", ".env"],
                    },
                },
            }
        )
        res_map = _recv_many({10, 11, 12, 13})
        for rid, robj in res_map.items():
            res_body = robj["result"]
            assert isinstance(res_body, dict)
            txt = res_body["content"][0]["text"]
            assert len(txt.encode("utf-8")) <= 9_800, f"id={rid} exceeded 9800 B"
            assert "sk-live-secret" not in txt and "sk-live-env-secret" not in txt
        assert "checkout.py" in res_map[10]["result"]["content"][0]["text"]  # type: ignore[index]
        assert "reservation.py" in res_map[12]["result"]["content"][0]["text"]  # type: ignore[index]
    finally:
        proc.stdin.close()
        proc.terminate()
        proc.wait(timeout=5)
    assert "torch" not in sys.modules
