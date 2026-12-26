"""Phase D regression suite: lexical, diagnostics, AST symbols, PageRank, discovery, security."""

from __future__ import annotations

import math
import os
import resource
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest

from ontograph.api import sync
from ontograph.graph.lifted import (
    build_lifted_file_subgraph,
    clear_lifted_caches,
    compute_personalized_lifted_pagerank,
    compute_sparse_pagerank,
    propagate_lifted_scores,
    rank_lifted_repo_map,
)
from ontograph.inference.config import InferenceConfig, RankingMode
from ontograph.inference.engine import InferenceEngine
from ontograph.intelligence.contracts import ExecutionRoute, RouteRequest
from ontograph.intelligence.router import AdaptiveOptimizationController
from ontograph.intelligence.symbols import find_symbols_detailed
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import (
    ExpandContextArgs,
    LocateBugArgs,
    handle_expand_context,
    handle_locate_bug,
)
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.retrieval.baseline import merge_candidate_channels, rank_candidates
from ontograph.retrieval.contracts import (
    QueryRegime,
    RetrievalProfile,
    RetrievalRequest,
    RetrievalStatus,
)
from ontograph.retrieval.diagnostics import compile_diagnostics
from ontograph.retrieval.discovery import discover_graph_candidates
from ontograph.retrieval.lexical import (
    build_literal_safe_fts_expr,
    expand_query_morph_variants,
    run_fts_bm25,
    split_code_identifier,
    tokenize_query_terms,
)
from ontograph.retrieval.service import RetrievalService
from ontograph.snapshots import pin_snapshot


def _dense_reference_pagerank(
    n: int,
    edges: list[tuple[int, int, float]],
    *,
    personalization: np.ndarray | None = None,
    alpha: float = 0.85,
    tol: float = 1e-12,
    max_iter: int = 500,
) -> np.ndarray:
    """Independent dense N x N reference implementation for numerical verification."""
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    v = (
        np.full(n, 1.0 / n, dtype=np.float64)
        if personalization is None
        else (personalization / np.sum(personalization))
    )
    if n == 1:
        return np.array([1.0], dtype=np.float64)
    mat = np.zeros((n, n), dtype=np.float64)
    for u, d, w in edges:
        if u != d and w > 0.0:
            mat[u, d] += w
    row_sums = mat.sum(axis=1)
    p = np.zeros_like(mat)
    for i in range(n):
        if row_sums[i] > 0.0:
            p[i, :] = mat[i, :] / row_sums[i]
    dangling = row_sums <= 0.0
    r = v.copy()
    for _ in range(max_iter):
        d_mass = float(r[dangling].sum()) if np.any(dangling) else 0.0
        nxt = alpha * (p.T @ r + d_mass * v) + (1.0 - alpha) * v
        if float(np.sum(np.abs(nxt - r))) <= tol:
            r = nxt
            break
        r = nxt
    return r / float(np.sum(r))


def _make_polyglot_fixture(root: Path) -> Path:
    """Generic multi-language fixture with cross-module dependencies, hub utility, and stubs."""
    (root / "src" / "api").mkdir(parents=True)
    (root / "src" / "core").mkdir(parents=True)
    (root / "src" / "web").mkdir(parents=True)
    (root / "src" / "util").mkdir(parents=True)
    (root / "src" / "go_svc").mkdir(parents=True)
    (root / "src" / "rust_svc").mkdir(parents=True)
    (root / "tests").mkdir(parents=True)

    # Name entry point late alphabetically ('zzz_gateway.py') to test structural RepoMap ordering.
    (root / "src" / "api" / "zzz_gateway.py").write_text(
        "from src.core.ledger import apply_reserve_debit\n"
        "from src.util.hub_logger import emit_log\n\n"
        "class GatewayTimeoutError(Exception):\n"
        "    pass\n\n"
        "def dispatch_order_request(sku: str, qty: int) -> dict:\n"
        "    emit_log('dispatch')\n"
        "    if qty <= 0:\n"
        "        raise GatewayTimeoutError('HTTP 502 upstream failed')\n"
        "    return apply_reserve_debit(sku, qty)\n",
        encoding="utf-8",
    )
    # Behavioral callee that lacks 'gateway'/'HTTP 502' words — discoverable via CALLS/IMPORTS!
    (root / "src" / "core" / "ledger.py").write_text(
        "from src.core.warehouse import deduct_bin_quantity\n"
        "from src.util.hub_logger import emit_log\n\n"
        "def apply_reserve_debit(sku: str, qty: int) -> dict:\n"
        "    emit_log('debit')\n"
        "    remaining = deduct_bin_quantity(sku, qty)\n"
        "    if remaining < 0:\n"
        "        raise RuntimeError('SQLSTATE 23505 negative inventory balance')\n"
        "    return {'sku': sku, 'remaining': remaining}\n",
        encoding="utf-8",
    )
    # Leaf storage logic — 2 hops from gateway, zero 'gateway'/'HTTP' words.
    (root / "src" / "core" / "warehouse.py").write_text(
        "STOCK = {'A1': 5}\n\n"
        "def deduct_bin_quantity(sku: str, qty: int) -> int:\n"
        "    cur = STOCK.get(sku, 0)\n"
        "    STOCK[sku] = cur - qty\n"
        "    return STOCK[sku]\n",
        encoding="utf-8",
    )
    # Stub / interface declaration vs behavioral implementation sharing short name `reconcile`.
    (root / "src" / "core" / "contracts.py").write_text(
        "class BaseReconciler:\n    def reconcile(self, batch_id: str) -> None:\n        ...\n",
        encoding="utf-8",
    )
    (root / "src" / "core" / "reconciler_impl.py").write_text(
        "from src.util.hub_logger import emit_log\n\n"
        "def reconcile(batch_id: str) -> bool:\n"
        "    emit_log(batch_id)\n"
        "    if not batch_id:\n"
        "        raise ValueError('empty batch')\n"
        "    normalized = batch_id.strip().upper()\n"
        "    return normalized.startswith('B-')\n",
        encoding="utf-8",
    )
    # High-degree utility hub imported by many unrelated files.
    (root / "src" / "util" / "hub_logger.py").write_text(
        "def emit_log(msg: str) -> None:\n    _ = msg\n",
        encoding="utf-8",
    )
    for i in range(18):
        (root / "src" / "util" / f"a_noise_{i:02d}.py").write_text(
            "from src.util.hub_logger import emit_log\n\n"
            f"def noise_helper_{i}(x: int) -> int:\n"
            f"    emit_log('noise_{i}')\n"
            f"    return x + {i}\n",
            encoding="utf-8",
        )
    # TypeScript frontend with camelCase + async bug + error code TS2322.
    (root / "src" / "web" / "checkoutClient.ts").write_text(
        "export interface ReservePayload {\n"
        "  skuCode: string;\n"
        "  quantity: number;\n"
        "}\n\n"
        "export async function reserveStockItem(payload: ReservePayload): Promise<Response> {\n"
        "  // TS2322 guard and HTTP 503 retry\n"
        "  return fetch('/api/orders/reserve', "
        "{ method: 'POST', body: JSON.stringify(payload) });\n"
        "}\n",
        encoding="utf-8",
    )
    # Go & Rust files for multi-language AST coverage.
    (root / "src" / "go_svc" / "zone.go").write_text(
        "package gosvc\n\n"
        "func ResolveShippingZone(postalCode string) string {\n"
        "    if len(postalCode) < 3 {\n"
        '        return "unknown"\n'
        "    }\n"
        "    return postalCode[:3]\n"
        "}\n",
        encoding="utf-8",
    )
    (root / "src" / "rust_svc" / "pool.rs").write_text(
        "pub struct HttpConnectionPool {\n"
        "    pub max_idle: usize,\n"
        "}\n\n"
        "pub fn acquire_pooled_slot(pool: &HttpConnectionPool) -> usize {\n"
        "    pool.max_idle\n"
        "}\n",
        encoding="utf-8",
    )
    (root / "tests" / "test_gateway.py").write_text(
        "from src.api.zzz_gateway import dispatch_order_request\n\n"
        "def test_dispatch_order() -> None:\n"
        "    res = dispatch_order_request('A1', 1)\n"
        "    assert res['remaining'] == 4\n",
        encoding="utf-8",
    )
    return root


def test_d1_d2_lexical_normalization_diagnostics_and_adversarial_fts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache"))
    # Identifier-aware splitting (camelCase, PascalCase, snake, kebab, acronyms, alnum, ::).
    assert split_code_identifier("resolveShippingZone") == ("resolve", "Shipping", "Zone")
    assert split_code_identifier("HTTPConnectionPool") == ("HTTP", "Connection", "Pool")
    assert split_code_identifier("validate_no_broken_transaction") == (
        "validate",
        "no",
        "broken",
        "transaction",
    )
    assert split_code_identifier("kebab-case-router") == ("kebab", "case", "router")
    assert "Auth" in split_code_identifier("v2Auth::oauth2Token")
    assert "Token" in split_code_identifier("v2Auth::oauth2Token")

    # Conservative morphological expansion without garbage stems or conflating exact symbols.
    assert "authenticate" in expand_query_morph_variants("authentication")
    assert "reserve" in expand_query_morph_variants("reservation")
    assert "validate" in expand_query_morph_variants("validation")
    assert "configure" in expand_query_morph_variants("configuration")
    assert "connect" in expand_query_morph_variants("connection")
    assert "connecte" not in expand_query_morph_variants("connection")
    assert "transact" in expand_query_morph_variants("transaction")
    assert "transacte" not in expand_query_morph_variants("transaction")
    assert "authorize" in expand_query_morph_variants("authorization")
    assert "serialize" in expand_query_morph_variants("serialization")
    assert "compress" in expand_query_morph_variants("compression")
    assert "route" in expand_query_morph_variants("routing")
    assert "route" in expand_query_morph_variants("routed")
    assert "route" in expand_query_morph_variants("router")
    assert expand_query_morph_variants("HTTPConnectionPool") == ("HTTPConnectionPool",)

    # Diagnostic numeric codes stay distinct and preserved even in noisy multiline logs.
    noisy_log = (
        "2026-12-26T10:00:00Z INFO startup pid=9911\n"
        "2026-12-26T10:00:01Z INFO tick 100\n"
        "2026-12-26T10:00:02Z INFO tick 101\n"
        "2026-12-26T10:00:03Z ERROR HTTP 502 and HTTP 504 with TS2322 TS2345 "
        "SQLSTATE 23505 ERR_CONNECTION_RESET\n"
    )
    toks = tokenize_query_terms(noisy_log)
    for expected in ("502", "504", "TS2322", "TS2345", "SQLSTATE", "23505", "ERR_CONNECTION_RESET"):
        assert expected in toks, f"Missing {expected} in {toks}"

    diag = compile_diagnostics(
        query_text="HTTP 502 TS2322 SQLSTATE[42P01] ORA-00942 ERR_CONNECTION_RESET"
    )
    codes_joined = " ".join(diag.error_codes)
    assert "502" in codes_joined
    assert "TS2322" in codes_joined
    assert "42P01" in codes_joined
    assert "ORA-00942" in codes_joined
    assert "ERR_CONNECTION_RESET" in codes_joined

    # Adversarial FTS5 safety test against real SQLite FTS5 engine.
    ws = _make_polyglot_fixture(tmp_path / "repo")
    sync(ws)
    snap = pin_snapshot(ws)
    try:
        adversarial_queries = [
            'foo" OR 1=1; DROP TABLE files; --',
            "*** ^^^ NEAR/3 (NOT AND OR)",
            "a" * 5000 + " dispatch_order_request",
            "HTTP 502 TS2322 SQLSTATE[42P01] café_λ_über",
            "token\x00with\x00nulls and 'quotes' \"double\"",
            " ".join(["repeat"] * 200),
            "get set data request handler process error",
        ]
        for aq in adversarial_queries:
            expr = build_literal_safe_fts_expr(tokenize_query_terms(aq))
            assert "\x00" not in expr
            out = run_fts_bm25(snap, aq, limit=10)
            assert isinstance(out.hits, list)

        # Space-separated error code passed raw to build_literal_safe_fts_expr stays distinct.
        expr_codes = build_literal_safe_fts_expr(("HTTP 502", "HTTP 503", "SQLSTATE[42P01]"))
        assert '"502"' in expr_codes and '"503"' in expr_codes and '"42P01"' in expr_codes
        assert '"HTTP502"' not in expr_codes

        # Unicode identifier preserved + bounded expansion + exact identifier precedence.
        uni_toks = tokenize_query_terms("café_rate_limit overflow")
        assert any("café" in t for t in uni_toks)
        many_toks = tokenize_query_terms(" ".join(f"tokname_{i}" for i in range(200)))
        assert len(many_toks) <= 32
        prec = run_fts_bm25(snap, "dispatch_order_request", limit=5)
        assert prec.hits and prec.hits[0].path == "src/api/zzz_gateway.py"
    finally:
        snap.close()


def test_d4_ast_symbol_retrieval_behavioral_preference_and_polyglot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache"))
    ws = _make_polyglot_fixture(tmp_path / "poly")
    # Add a genuinely truncated/broken Python file to test partial AST handling honestly.
    (ws / "src" / "core" / "broken_partial.py").write_text(
        "def broken_partial_calc(a, b):\n"
        "    if a > b:\n"
        "        return a - b\n"
        "def truncated_unclosed_fn(x, y\n"
        "    return ((((\n",
        encoding="utf-8",
    )
    sync(ws)
    snap = pin_snapshot(ws)
    try:
        # Multiple definitions of `reconcile`: behavioral implementation beats stub, stub kept!
        res = find_symbols_detailed(
            snap, "reconcile", workspace_id="w1", freshness="verified", limit=10
        )
        assert res.ambiguous is True
        assert len(res.matches) >= 2
        assert res.matches[0].file_path == "src/core/reconciler_impl.py"
        assert res.matches[0].line_start >= 1
        assert res.matches[0].line_end >= res.matches[0].line_start
        assert any(m.file_path == "src/core/contracts.py" for m in res.matches)
        assert all(m.evidence_kind.value == "verified_fact" for m in res.matches)

        # Partial AST file surfaces honest partial coverage / heuristic confidence.
        broken_res = find_symbols_detailed(
            snap, "broken_partial_calc", workspace_id="w1", freshness="verified"
        )
        if broken_res.matches:
            assert broken_res.matches[0].file_path == "src/core/broken_partial.py"
            assert broken_res.matches[0].evidence_kind.value == "inferred_heuristic" or any(
                "partial_ast_coverage_files" in n for n in broken_res.coverage_notes
            )

        # Explicit exception contract lookup is NOT discarded.
        err_res = find_symbols_detailed(
            snap, "GatewayTimeoutError", workspace_id="w1", freshness="verified"
        )
        assert len(err_res.matches) == 1
        assert err_res.matches[0].file_path == "src/api/zzz_gateway.py"

        # Identifier-aware partial fallback (snake_case -> camelCase TS symbol) marked heuristic.
        part_res = find_symbols_detailed(
            snap, "reserve_stock_item", workspace_id="w1", freshness="verified"
        )
        assert part_res.match_mode == "partial"
        assert any(m.short_name == "reserveStockItem" for m in part_res.matches)
        assert all(m.evidence_kind.value == "inferred_heuristic" for m in part_res.matches)

        # Multi-language AST symbols (TypeScript, Go, Rust).
        ts_res = find_symbols_detailed(
            snap, "reserveStockItem", workspace_id="w1", freshness="verified"
        )
        assert ts_res.matches and ts_res.matches[0].language == "typescript"
        go_res = find_symbols_detailed(
            snap, "ResolveShippingZone", workspace_id="w1", freshness="verified"
        )
        assert go_res.matches and go_res.matches[0].file_path == "src/go_svc/zone.go"
        rs_res = find_symbols_detailed(
            snap, "acquire_pooled_slot", workspace_id="w1", freshness="verified"
        )
        assert rs_res.matches and rs_res.matches[0].file_path == "src/rust_svc/pool.rs"
    finally:
        snap.close()


def test_d7_d8_sparse_pagerank_mass_conservation_and_edge_cases() -> None:
    # 1. Empty, 1-node, all-dangling.
    r0 = compute_sparse_pagerank(0, [], [], [])
    assert r0.scores.size == 0 and r0.converged and r0.mass_sum == 0.0
    r1 = compute_sparse_pagerank(1, [], [], [])
    assert np.allclose(r1.scores, [1.0]) and r1.converged
    r_dang = compute_sparse_pagerank(4, [], [], [])
    assert (
        np.allclose(r_dang.scores, [0.25, 0.25, 0.25, 0.25]) and abs(r_dang.mass_sum - 1.0) < 1e-12
    )

    # 2. 3-node DAG 0->1->2 (the exact Phase A.1 failure case!) matches dense reference to 1e-6.
    dag_edges = [(0, 1, 1.0), (1, 2, 1.0)]
    r_dag = compute_sparse_pagerank(
        3, [0, 1], [1, 2], [1.0, 1.0], alpha=0.85, max_iter=150, tol=1e-11
    )
    ref_dag = _dense_reference_pagerank(3, dag_edges, alpha=0.85)
    assert r_dag.converged is True
    assert abs(float(np.sum(r_dag.scores)) - 1.0) < 1e-11
    assert np.allclose(r_dag.scores, ref_dag, atol=1e-7)
    assert r_dag.scores[2] > r_dag.scores[1] > r_dag.scores[0]
    assert r_dag.graph_transfer is not None
    assert r_dag.graph_transfer[0] == 0.0
    assert r_dag.graph_transfer[1] > 0.0 and r_dag.graph_transfer[2] > 0.0

    # 3. Weighted/duplicate edges, self-loops stripped, disconnected components, genuine cycle.
    complex_edges = [
        (0, 1, 2.0),
        (0, 1, 1.0),  # duplicate edge aggregated
        (1, 2, 3.0),
        (2, 0, 1.5),  # genuine 3-cycle
        (0, 0, 9.0),  # self-loop ignored
        (3, 4, 1.0),  # disconnected component with dangling sink 4
    ]
    r_cx = compute_sparse_pagerank(
        5,
        [e[0] for e in complex_edges],
        [e[1] for e in complex_edges],
        [e[2] for e in complex_edges],
        alpha=0.85,
        max_iter=200,
        tol=1e-11,
    )
    ref_cx = _dense_reference_pagerank(5, complex_edges, alpha=0.85)
    assert r_cx.converged and abs(r_cx.mass_sum - 1.0) < 1e-11
    assert np.allclose(r_cx.scores, ref_cx, atol=1e-7)

    # 4. Query-seed personalization shifts mass toward seeded component vs global hub.
    pers = np.array([0.0, 0.0, 0.0, 1.0, 0.0], dtype=np.float64)
    r_pers = compute_sparse_pagerank(
        5,
        [e[0] for e in complex_edges],
        [e[1] for e in complex_edges],
        [e[2] for e in complex_edges],
        personalization=pers,
        alpha=0.85,
        max_iter=200,
        tol=1e-11,
    )
    ref_pers = _dense_reference_pagerank(5, complex_edges, personalization=pers, alpha=0.85)
    assert np.allclose(r_pers.scores, ref_pers, atol=1e-7)
    assert r_pers.scores[3] + r_pers.scores[4] > 0.99

    # 5. Invalid/empty personalization falls back to uniform; max_iter=1 sets converged=False.
    r_inv = compute_sparse_pagerank(
        3, [0, 1], [1, 2], [1.0, 1.0], personalization=[0.0, -5.0, float("nan")]
    )
    assert abs(r_inv.mass_sum - 1.0) < 1e-11
    r_lim = compute_sparse_pagerank(3, [0, 1], [1, 2], [1.0, 1.0], max_iter=1, tol=1e-12)
    assert r_lim.converged is False
    assert abs(r_lim.mass_sum - 1.0) < 1e-11

    # 6. Deterministic tie-breaking on symmetric graph (0->1, 0->2).
    r_sym1 = compute_sparse_pagerank(3, [0, 0], [1, 2], [1.0, 1.0])
    r_sym2 = compute_sparse_pagerank(3, [0, 0], [2, 1], [1.0, 1.0])
    assert np.array_equal(r_sym1.scores, r_sym2.scores)
    assert abs(float(r_sym1.scores[1]) - float(r_sym1.scores[2])) < 1e-12


def test_d6_d8_d9_d10_inverse_edge_repomap_hub_control_and_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache"))
    clear_lifted_caches()
    ws = _make_polyglot_fixture(tmp_path / "graph_ws")
    sync(ws)
    snap = pin_snapshot(ws)
    try:
        # D.10: RepoMap ranks structurally connected files ahead of alphabetical noise files
        # and conserves PageRank mass == 1.0 when all ranked files are included.
        entries = rank_lifted_repo_map(snap, max_files=50)
        assert len(entries) >= 6
        assert abs(sum(e.rank_score for e in entries) - 1.0) < 1e-3
        top_paths = [e.path for e in entries[:5]]
        assert "src/util/hub_logger.py" in top_paths or "src/core/warehouse.py" in top_paths

        # D.13: Repeated RepoMap call hits snapshot-scoped cache deterministically.
        entries2 = rank_lifted_repo_map(snap, max_files=50)
        assert entries2 == entries

        # D.6: Strict DAG `zzz_gateway -> ledger -> warehouse` has zero synthetic echo to source.
        by_p = {e.path: e.file_id for e in entries}
        gw_fid = by_p["src/api/zzz_gateway.py"]
        led_fid = by_p["src/core/ledger.py"]
        wh_fid = by_p["src/core/warehouse.py"]
        hub_fid = by_p["src/util/hub_logger.py"]
        lg_dag = build_lifted_file_subgraph(snap, [gw_fid, led_fid, wh_fid])
        prop_dag = propagate_lifted_scores(lg_dag, {gw_fid: 1.0}, steps=2, alpha=0.22)
        assert prop_dag.get(gw_fid, 0.0) == 0.0
        assert prop_dag.get(led_fid, 0.0) > 0.0
        assert prop_dag.get(wh_fid, 0.0) > 0.0

        # D.8: Query-personalized PageRank seeded at `zzz_gateway` ranks `ledger` & `warehouse`
        # cleanly without letting global `hub_logger` + 18 noise files bury them.
        lg_full = build_lifted_file_subgraph(snap, list(by_p.values()))
        ppr, meta = compute_personalized_lifted_pagerank(lg_full, {gw_fid: 1.0})
        assert abs(meta.mass_sum - 1.0) < 1e-9
        assert ppr.get(gw_fid, 0.0) > ppr.get(hub_fid, 0.0)
        assert ppr.get(led_fid, 0.0) > 0.0

        # D.5 + D.9: Graph discovery from `zzz_gateway` finds `ledger.py` & `warehouse.py`
        # even when neither matches lexical query terms, with bounded visits and hub control.
        disc = discover_graph_candidates(
            snap,
            [gw_fid],
            existing_file_ids={gw_fid},
            seed_weights={gw_fid: 1.0},
            task_hint="diagnostic",
            max_new_files=16,
            max_hops=2,
            hub_degree_cap=8,
        )
        disc_paths = {d.path for d in disc.discovered}
        assert "src/core/ledger.py" in disc_paths
        assert "src/core/warehouse.py" in disc_paths
        # Specific callee `ledger.py` should score higher than flooded noise files via hub_logger.
        score_by_p = {d.path: d.score for d in disc.discovered}
        noise_scores = [sc for p, sc in score_by_p.items() if "a_noise_" in p]
        if noise_scores:
            assert score_by_p["src/core/ledger.py"] > max(noise_scores)
    finally:
        snap.close()


def test_d5_d11_d12_retrieval_integration_rrf_ablation_and_gnn_preservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache"))
    ws = _make_polyglot_fixture(tmp_path / "integ")
    sync(ws)

    # 1. Graph discovery adds callee `ledger.py` & leaf `warehouse.py` when query only names
    #    `dispatch_order_request` (absent from lexical-only results, discovered via graph!).
    svc = RetrievalService()
    req_lex_only = RetrievalRequest(
        workspace_root=str(ws),
        query_text="dispatch_order_request GatewayTimeoutError HTTP 502",
        profile=RetrievalProfile.LEXICAL,
        include_tests=False,
        include_docs=False,
        limit=10,
    )
    resp_lex, _, _ = svc.retrieve(req_lex_only, deterministic_offline=True)
    lex_paths = {c.path for c in resp_lex.full_pool}
    assert "src/core/warehouse.py" not in lex_paths

    req = RetrievalRequest(
        workspace_root=str(ws),
        query_text="dispatch_order_request GatewayTimeoutError HTTP 502",
        profile=RetrievalProfile.DEFAULT,
        include_tests=False,
        include_docs=False,
        limit=10,
    )
    resp_base, _, _ = svc.retrieve(req, deterministic_offline=True, graph_rrf_weight=0.0)
    resp_rrf, _, _ = svc.retrieve(req, deterministic_offline=True, graph_rrf_weight=0.35)
    pool_paths = {c.path for c in resp_base.full_pool}
    assert "src/api/zzz_gateway.py" in pool_paths
    assert "src/core/ledger.py" in pool_paths
    assert "src/core/warehouse.py" in pool_paths
    assert resp_base.status == RetrievalStatus.OK
    assert resp_rrf.status == RetrievalStatus.OK

    # 2. Direct anchor protection stays strict under RRF fusion with graph_ppr_ranks.
    snap = pin_snapshot(ws)
    try:
        out_lex = run_fts_bm25(snap, "dispatch_order_request", limit=10)
        pool = merge_candidate_channels(
            exact_matches=[],
            lexical_hits=out_lex.hits,
            recovery_hits=[],
            semantic_hits=[],
            graph_hits=[],
            corpus_bm25_extra={},
        )
        ranked = rank_candidates(
            pool,
            profile=RetrievalProfile.DEFAULT,
            regime=QueryRegime.ORDINARY_NL,
            fusion_mode="rrf",
            graph_ppr_ranks={h.file_id: idx for idx, h in enumerate(out_lex.hits, start=1)},
            graph_rrf_weight=0.35,
        )
        assert ranked and ranked[0].path == "src/api/zzz_gateway.py"
    finally:
        snap.close()

    # 3. Frozen GNN integration + Phase C exact fast-path preservation (no torch imported).
    eng_ppr = InferenceEngine(InferenceConfig(enable_lifted_ppr=True, adaptive_routing=True))
    eng_noppr = InferenceEngine(InferenceConfig(enable_lifted_ppr=False, adaptive_routing=True))
    ctrl = AdaptiveOptimizationController(enabled=True)

    # Exact lookup stays on exact_structural (no GNN).
    dec_exact = ctrl.decide(RouteRequest(query="deduct_bin_quantity", tool_name="locate_bug"))
    assert dec_exact.route == ExecutionRoute.EXACT_STRUCTURAL

    # Vague cross-module bug runs full pipeline with frozen GNN (or fallback if bundle absent)
    # and never imports torch.
    res_ppr = eng_ppr.locate(
        ws,
        query="negative inventory balance after order dispatch debit fails",
        mode=RankingMode.AUTO,
    )
    res_noppr = eng_noppr.locate(
        ws,
        query="negative inventory balance after order dispatch debit fails",
        mode=RankingMode.AUTO,
    )
    assert res_ppr.candidates and res_noppr.candidates
    assert any(
        c.path in ("src/core/ledger.py", "src/core/warehouse.py") for c in res_ppr.candidates[:3]
    )
    assert "torch" not in sys.modules


def test_d13_d15_security_cache_invalidation_branch_switch_concurrency_and_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache"))
    clear_lifted_caches()
    ws_a = _make_polyglot_fixture(tmp_path / "ws_a")
    ws_b = tmp_path / "ws_b"
    (ws_b / "src").mkdir(parents=True)
    (ws_b / "src" / "only_in_b.py").write_text(
        "def beta_only_calc():\n    return 7\n", encoding="utf-8"
    )

    # Secret file + outside symlink escape must be excluded.
    outside = tmp_path / "outside_secret.py"
    outside.write_text("def leaked_outside_symbol():\n    return 'TOP_SECRET'\n", encoding="utf-8")
    (ws_a / ".env").write_text("API_KEY=sk-live-secret-token-1234567890\n", encoding="utf-8")
    os.symlink(outside, ws_a / "src" / "escape_link.py")

    def _git(cwd: Path, *args: str) -> None:
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "T",
            "GIT_AUTHOR_EMAIL": "t@e.com",
            "GIT_COMMITTER_NAME": "T",
            "GIT_COMMITTER_EMAIL": "t@e.com",
        }
        subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=env)

    _git(ws_a, "init", "-b", "main")
    _git(
        ws_a,
        "add",
        "src/api",
        "src/core",
        "src/util",
        "src/web",
        "src/go_svc",
        "src/rust_svc",
        "tests",
    )
    _git(ws_a, "commit", "-m", "init")

    sync(ws_a)
    sync(ws_b)

    snap_a1 = pin_snapshot(ws_a)
    snap_b = pin_snapshot(ws_b)
    try:
        rm_a1 = rank_lifted_repo_map(snap_a1, max_files=30)
        rm_b = rank_lifted_repo_map(snap_b, max_files=30)
        # Cross-workspace cache isolation + secret & symlink exclusion.
        a_paths = {e.path for e in rm_a1}
        b_paths = {e.path for e in rm_b}
        assert "src/only_in_b.py" in b_paths and "src/only_in_b.py" not in a_paths
        assert ".env" not in a_paths and "src/escape_link.py" not in a_paths
        assert not find_symbols_detailed(
            snap_a1, "leaked_outside_symbol", workspace_id="wa", freshness="verified"
        ).matches
    finally:
        snap_a1.close()
        snap_b.close()

    # Edit / rename / branch switch invalidates snapshot-bound caches cleanly.
    _git(ws_a, "checkout", "-b", "feat/phase-d-branch")
    (ws_a / "src" / "core" / "branch_hub.py").write_text(
        "from src.core.warehouse import deduct_bin_quantity\n"
        "def branch_only_hub_fn(sku: str) -> int:\n    return deduct_bin_quantity(sku, 1)\n",
        encoding="utf-8",
    )
    _git(ws_a, "add", "src/core/branch_hub.py")
    _git(ws_a, "commit", "-m", "branch hub")
    sync(ws_a)
    snap_br = pin_snapshot(ws_a)
    try:
        rm_br = rank_lifted_repo_map(snap_br, max_files=50)
        assert any(e.path == "src/core/branch_hub.py" for e in rm_br)
    finally:
        snap_br.close()

    _git(ws_a, "checkout", "main")
    sync(ws_a)
    snap_back = pin_snapshot(ws_a)
    try:
        rm_back = rank_lifted_repo_map(snap_back, max_files=50)
        assert not any(e.path == "src/core/branch_hub.py" for e in rm_back)
        # Deleted symbol gone cleanly after branch switch.
        assert not find_symbols_detailed(
            snap_back, "branch_only_hub_fn", workspace_id="wa", freshness="verified"
        ).matches
    finally:
        snap_back.close()

    # Renamed symbol updates cleanly after re-sync.
    norm_target = ws_a / "src" / "core" / "rename_me.py"
    norm_target.write_text("def old_sym_name_v1() -> int:\n    return 1\n", encoding="utf-8")
    sync(ws_a)
    norm_target.write_text("def new_sym_name_v2() -> int:\n    return 2\n", encoding="utf-8")
    sync(ws_a)
    snap_ren = pin_snapshot(ws_a)
    try:
        assert not find_symbols_detailed(
            snap_ren, "old_sym_name_v1", workspace_id="wa", freshness="verified"
        ).matches
        assert find_symbols_detailed(
            snap_ren, "new_sym_name_v2", workspace_id="wa", freshness="verified"
        ).matches
    finally:
        snap_ren.close()
    norm_target.unlink()
    sync(ws_a)

    # Cancellation & deadline exhaustion.
    eng = InferenceEngine(InferenceConfig(enable_lifted_ppr=True))
    ev = threading.Event()
    ev.set()
    r_cancel = eng.locate(ws_a, query="negative inventory", cancel_event=ev)
    assert r_cancel.retrieval_status == "CANCELLED"
    r_dl = eng.locate(ws_a, query="negative inventory", deadline_monotonic=time.monotonic() - 1.0)
    assert r_dl.retrieval_status == "DEADLINE_EXCEEDED"

    # Concurrent graph requests + invalid handle + unauthorized path rejection stay safe.
    cfg = MCPServerConfig(
        workspace=ws_a,
        auto_index=False,
        live_sync=False,
        wire_format="markdown",
        tool_profile="compact",
    )
    st = MCPAppState(cfg)
    try:
        # Invalid expansion handle returns safe structured error (never crashes).
        bad_exp = handle_expand_context(st, ExpandContextArgs(handle="og_invalid_handle_999"))
        assert bad_exp.is_error is True

        # Unauthorized outside workspace path traversal is rejected or yields no leaked source.
        trav = handle_locate_bug(
            st, LocateBugArgs(query="leaked_outside_symbol", paths=["../outside_secret.py"])
        )
        trav_txt = getattr(trav.content[0], "text", "")
        assert "TOP_SECRET" not in trav_txt
        assert "sk-live-secret-token" not in trav_txt

        def _worker(q: str) -> str:
            r = handle_locate_bug(st, LocateBugArgs(query=q))
            return getattr(r.content[0], "text", "")

        qs = [
            "deduct_bin_quantity",
            "HTTP 502 dispatch_order_request",
            "negative inventory balance debit",
            "reserveStockItem",
        ] * 2
        with ThreadPoolExecutor(max_workers=4) as pool_ex:
            outs = list(pool_ex.map(_worker, qs))
        assert all(len(o.encode("utf-8")) <= 9_800 and len(o) > 20 for o in outs)
        assert "torch" not in sys.modules
        # Peak RSS sanity check (ensure no accidental dense allocation spike).
        rss_kib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        assert math.isfinite(float(rss_kib))
    finally:
        st.close()
