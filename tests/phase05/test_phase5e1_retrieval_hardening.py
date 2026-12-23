"""Phase 5E.1 regression, retrieval hardening, recovery, and security tests."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.config import IndexPolicy
from ontograph.context_packing.packers import pack_task_context
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.inference.config import InferenceConfig, RankingMode
from ontograph.inference.contracts import CandidateGraphInputs
from ontograph.inference.engine import InferenceEngine
from ontograph.intelligence.contracts import (
    RoutingDecision,
    TaskContextResult,
    TaskIntent,
)
from ontograph.intelligence.symbols import find_symbols_detailed
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import LocateBugArgs
from ontograph.retrieval.contracts import (
    QueryRegime,
    RetrievalProfile,
    RetrievalRequest,
    RetrievalStatus,
)
from ontograph.retrieval.lexical import (
    build_literal_safe_fts_expr,
    derive_recovery_prefixes,
    expand_query_morph_variants,
    tokenize_query_terms,
)
from ontograph.retrieval.policy import REGIME_CAPS, RegimeBudget, should_auto_broaden
from ontograph.retrieval.service import RetrievalService
from ontograph.snapshots import pin_snapshot
from ontograph.storage.fts import prepare_fts_fields


def test_morph_and_compound_identifier_normalization() -> None:
    assert "route" in expand_query_morph_variants("routed")
    assert "route" in expand_query_morph_variants("routing")
    assert "route" in expand_query_morph_variants("router")
    assert "select" in expand_query_morph_variants("selecting")
    assert "option" in expand_query_morph_variants("optional")
    assert "silent" in expand_query_morph_variants("silently")
    assert "incorrect" in expand_query_morph_variants("incorrectly")
    assert expand_query_morph_variants("HTTPConnectionPool") == ("HTTPConnectionPool",)
    assert expand_query_morph_variants("UserID") == ("UserID",)
    assert expand_query_morph_variants("status") == ("status",)

    for ident, expected in [
        ("TenantRouter", ("TenantRouter", "Tenant", "Router")),
        ("resolveCluster", ("resolveCluster", "resolve", "Cluster")),
        ("HTTPConnectionPool", ("HTTPConnectionPool", "HTTP", "Connection", "Pool")),
        ("UserID", ("UserID", "User", "ID")),
        ("get_current_user", ("get_current_user", "get", "current", "user")),
    ]:
        toks = tokenize_query_terms(ident)
        for part in expected:
            assert part in toks, f"{part!r} missing from {toks} for {ident!r}"


def test_unicode_preserved_and_fts_injection_safe() -> None:
    expr = build_literal_safe_fts_expr(("caféHandler", 'foo" OR 1=1; DROP', "über"))
    assert '"caféHandler"' in expr
    assert '"über"' in expr
    assert "DROP" not in expr or '"fooOR11DROP"' in expr

    prefixes = derive_recovery_prefixes(
        ("routed", "routing", "selecting", "though", "HTTPConnectionPool", "foo*bar")
    )
    assert "rout" in prefixes
    assert "select" in prefixes
    assert "though" not in prefixes
    assert all(p.isascii() and p.isalpha() and len(p) >= 4 for p in prefixes)


def test_level_c_prepare_fts_fields_extracts_subtokens_only_when_no_ast_idents() -> None:
    _p, ident_c, _l, body_c = prepare_fts_fields(
        "java/Sample.java",
        "",
        "",
        "public String selectPlan(String planHeader) { return HTTPConnectionPool.get_user(); }",
    )
    assert ident_c == ""
    assert "select" in body_c and "Plan" in body_c
    assert "plan" in body_c and "Header" in body_c
    assert "HTTP" in body_c and "Connection" in body_c and "Pool" in body_c
    assert "user" in body_c

    _p2, _ident_a, _l2, body_a = prepare_fts_fields(
        "py/app.py",
        "selectPlan planHeader",
        "",
        "def selectPlan(planHeader): pass",
    )
    assert body_a == "def selectPlan(planHeader): pass"


def test_zero_pool_auto_broaden_allowed_even_when_fts_exhausted() -> None:
    fk, gk, sem = REGIME_CAPS[QueryRegime.VAGUE_OR_ZERO_OVERLAP]
    budget = RegimeBudget(
        regime=QueryRegime.VAGUE_OR_ZERO_OVERLAP,
        flat_k=fk,
        graph_k=gk,
        semantic_allowed=sem,
        route_reason="test",
        auto_broaden_eligible=True,
    )
    do_it, reason = should_auto_broaden(
        budget=budget,
        already_broadened=False,
        remaining_ms=500.0,
        pool_size=0,
        matched_term_fraction=0.0,
        top_scores_tied=False,
        channel_disagreement=False,
        exact_anchor_count=0,
        fts_exhausted=True,
    )
    assert do_it is True
    assert reason == "zero_candidate_pool"

    do_it_nz, _ = should_auto_broaden(
        budget=budget,
        already_broadened=False,
        remaining_ms=500.0,
        pool_size=3,
        matched_term_fraction=0.5,
        top_scores_tied=False,
        channel_disagreement=False,
        exact_anchor_count=0,
        fts_exhausted=True,
    )
    assert do_it_nz is False


def test_empty_pool_skips_ml_loading() -> None:
    eng = InferenceEngine(InferenceConfig(default_mode=RankingMode.GRAPH))
    empty = CandidateGraphInputs(
        query_id="empty",
        file_ids=(),
        paths=(),
        features=np.zeros((0, 40), dtype=np.float32),
        cand_to_node=np.zeros(0, dtype=np.int32),
        node_kinds=np.zeros(0, dtype=np.int32),
        node_file_mask=np.zeros(0, dtype=np.int8),
        node_to_cand=np.zeros(0, dtype=np.int32),
        edge_src=np.zeros(0, dtype=np.int32),
        edge_dst=np.zeros(0, dtype=np.int32),
        edge_rel=np.zeros(0, dtype=np.int32),
        edge_conf=np.zeros(0, dtype=np.float32),
    )
    scores, meta = eng.rank(empty, mode=RankingMode.GRAPH)
    assert scores.shape == (0,)
    assert meta.actual_ranker == "light_c1"
    assert meta.degraded is False
    assert meta.selection_reason == "empty_candidate_pool_skipped_ml"
    assert not eng._gnn.loaded
    assert not eng._lgb.loaded


def test_polyglot_recovery_mismatch_warning_and_no_match_guidance(
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("ONTOGRAPH_DISABLE_UNIVERSAL_TAGS", "1")
    with tempfile.TemporaryDirectory() as ws_tmp, tempfile.TemporaryDirectory() as c_tmp:
        ws = Path(ws_tmp)
        cdir = Path(c_tmp)
        (ws / "java").mkdir()
        (ws / "java" / "Selector.java").write_text(
            "public class Selector {\n"
            "  public String selectPlan(String planHeader) {\n"
            '    return planHeader == "pro" ? "pro" : "free";\n'
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        (ws / "rust").mkdir()
        (ws / "rust" / "decoder.rs").write_text(
            "pub fn decode_size(n: usize, meta: Option<&str>) -> u16 {\n"
            "  let _ = meta.unwrap();\n"
            "  n as u16\n"
            "}\n",
            encoding="utf-8",
        )
        sync_workspace(ws, options=SyncOptions(policy=IndexPolicy(), cache_dir=cdir))
        svc = RetrievalService()

        # Inflected + CamelCase subtoken query recovers Level C Java file.
        resp, _, _ = svc.retrieve(
            RetrievalRequest(
                workspace_root=str(ws),
                cache_dir=str(cdir),
                query_text="selecting plans with wrong header",
                profile=RetrievalProfile.DEFAULT,
                limit=10,
            )
        )
        assert any(c.path == "java/Selector.java" for c in resp.results)

        # Unrelated stack trace log + vague query warns diagnostic_anchor_query_mismatch.
        resp_mm, _, _ = svc.retrieve(
            RetrievalRequest(
                workspace_root=str(ws),
                cache_dir=str(cdir),
                query_text="billing currency rounding mismatch",
                stack_text=(
                    "panicked at rust/decoder.rs:2:15: called Option::unwrap() on a None value"
                ),
                profile=RetrievalProfile.DEFAULT,
                limit=10,
            )
        )
        assert resp_mm.results[0].path == "rust/decoder.rs"
        assert "diagnostic_anchor_query_mismatch" in resp_mm.degraded_reasons

        # find_symbol on Level C Rust function honestly notes Level C lexical-only.
        snap = pin_snapshot(ws, cache_dir=cdir)
        try:
            sym_res = find_symbols_detailed(
                snap,
                "decode_size",
                workspace_id="ws",
                freshness="verified",
            )
            assert sym_res.match_mode == "none"
            assert "level_c_lexical_only_check_native_search" in sym_res.coverage_notes
        finally:
            snap.close()

        # locate_bug NO_MATCH gives clear non-proof note and permits native fallback.
        state = MCPAppState(
            MCPServerConfig(
                workspace=ws,
                cache_dir=cdir,
                default_bug_mode=RankingMode.LIGHT,
                auto_index=False,
                live_sync=False,
            )
        )
        try:
            res_nm = handle_locate_bug(
                state,
                LocateBugArgs(query="zzzznonexistenttokenqqqq", budget="balanced"),
            )
            doc = json.loads(res_nm.content[0].text)  # type: ignore[union-attr]
            assert doc["st"] == "NO_MATCH"
            assert "no_reliable_candidate_not_proof_of_none" in doc.get("lim", [])
        finally:
            state.close()

        # Totally unmatched query returns NO_MATCH status cleanly.
        resp_nm, _, _ = svc.retrieve(
            RetrievalRequest(
                workspace_root=str(ws),
                cache_dir=str(cdir),
                query_text="zzzznonexistenttokenqqqq",
                limit=10,
            )
        )
        assert resp_nm.status == RetrievalStatus.NO_MATCH


def test_pack_task_context_omits_configs_on_no_match() -> None:
    tc = TaskContextResult(
        workspace_id="ws1",
        snapshot_id="gen:1:abc",
        generation=1,
        freshness="verified",
        dirty_count=0,
        status="NO_MATCH",
        routing=RoutingDecision(
            intent=TaskIntent.BUG_LOCALIZATION,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=(),
            route_target="bug_ranker",
            rationale="test",
            heuristic_signals=(),
        ),
        retrieval_mode="ontology_assisted",
        items=(),
        related_tests=(),
        related_configs=("go.mod",),
        dependencies_summary={},
        uncertainties=("no_relevant_files_matched_query",),
        coverage_limitations=(),
        degraded_reasons=(),
        truncated=False,
        elapsed_ms=1.0,
    )
    doc, _raw, _t = pack_task_context(tc, "balanced")
    assert doc["st"] == "NO_MATCH"
    assert "cfg" not in doc
    assert "paths" not in doc
