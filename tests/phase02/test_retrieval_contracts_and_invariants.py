"""Phase 2 tests for protection invariants, graph discovery, fallback, paging, and packing."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.retrieval.contracts import (
    DEFAULT_RESPONSE_BUDGET_BYTES,
    EvidenceStrength,
    ProtectionKind,
    RetrievalProfile,
    RetrievalRequest,
    RetrievalStatus,
    pack_response_to_budget,
    serialize_json_utf8,
)
from ontograph.retrieval.lexical import build_literal_safe_fts_expr, tokenize_query_terms
from ontograph.retrieval.service import RetrievalService


def _build_repo(tmp_path: Path, name: str, files: dict[str, str]) -> tuple[Path, Path]:
    repo = tmp_path / name
    cache = tmp_path / f"{name}_cache"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    return repo, cache


def test_1200_file_protection_outside_bm25_top_400_and_broaden_recovery(tmp_path: Path) -> None:
    files: dict[str, str] = {}
    # 500 strong distractors for "checkout order pending"
    for i in range(500):
        files[f"src/distractor_{i:03d}.py"] = (
            f"def checkout_order_pending_{i}():\n"
            + ("    # checkout order pending payment retry\n" * 6)
            + "    return 'pending'\n"
        )
    # 699 neutral files
    for i in range(699):
        files[f"lib/util_{i:03d}.py"] = f"def helper_{i}(v):\n    return v * 2\n"
    # Target barely matches once -> ranks well outside top 400 BM25!
    target_rel = "src/billing/late_settlement.py"
    files[target_rel] = (
        "def finalize_charge(invoice_id):\n"
        "    # rare token: pending\n"
        "    return {'id': invoice_id, 'status': 'settled'}\n"
    )
    repo, cache = _build_repo(tmp_path, "scale1200", files)
    svc = RetrievalService()

    # Confirm plain BM25 puts target outside top 400
    plain_resp, _pp, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            query_text="checkout order pending payment",
            profile=RetrievalProfile.PLAIN_BM25,
            limit=5,
        )
    )
    plain_paths = [c.path for c in plain_resp.full_pool]
    assert target_rel not in plain_paths[:400]

    # Structured explicit path protects target on page 1 even with graph & semantic off!
    prot_resp, packed, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            query_text="checkout order pending payment",
            explicit_paths=(target_rel,),
            profile=RetrievalProfile.LEXICAL,
            limit=5,
        )
    )
    assert prot_resp.serialized_bytes <= DEFAULT_RESPONSE_BUDGET_BYTES
    assert packed["bytes"] == len(serialize_json_utf8(packed))
    assert any(c.path == target_rel for c in prot_resp.results)
    assert any(c.path == target_rel for c in prot_resp.protected_refs)
    assert any(
        c.path == target_rel and c.protection == ProtectionKind.DIRECT_ANCHOR
        for c in prot_resp.full_pool
    )
    # Alternative slot preserved on page 1
    assert len(prot_resp.results) == 5
    assert any(c.protection != ProtectionKind.DIRECT_ANCHOR for c in prot_resp.results)

    # Without explicit path, broadening up to 1,000 can inspect wider lexical pool
    b_resp, _bp, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            query_text="checkout order pending payment",
            profile=RetrievalProfile.DEFAULT,
            limit=5,
            max_broaden_files=1000,
        ),
        explicit_broaden=True,
        broaden_cap=1000,
    )
    assert target_rel in [c.path for c in b_resp.full_pool]


def test_700_direct_anchors_overflow_paging_and_duplicate_ambiguity(tmp_path: Path) -> None:
    files: dict[str, str] = {}
    for i in range(700):
        files[f"pkg_{i % 2}/mod_{i:03d}.py"] = f"def handle():\n    return {i}\n"
    files["pkg_0/worker.py"] = "def process_job():\n    return 1\n"
    files["pkg_1/worker.py"] = "def process_job():\n    return 2\n"
    repo, cache = _build_repo(tmp_path, "anchors700", files)
    svc = RetrievalService()

    # Duplicate basename + duplicate symbol across packages -> ambiguous=True, all preserved
    dup_resp, _dp, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            explicit_paths=("worker.py",),
            explicit_symbols=("process_job",),
            profile=RetrievalProfile.EXACT_ONLY,
            limit=5,
        )
    )
    dup_paths = {c.path for c in dup_resp.full_pool}
    assert dup_paths == {"pkg_0/worker.py", "pkg_1/worker.py"}
    assert all(c.ambiguous for c in dup_resp.full_pool)

    # 700 explicit anchors -> keeps page 1 compact, tracks remaining_protected, cursor pages cleanly
    many = tuple(f"pkg_{i % 2}/mod_{i:03d}.py" for i in range(700))
    resp, packed, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            explicit_paths=many,
            query_text="handle",
            profile=RetrievalProfile.LEXICAL,
            limit=5,
        )
    )
    assert resp.counts.unique_total >= 700
    assert resp.pagination.remaining_protected > 0
    assert resp.pagination.cursor is not None
    assert len(serialize_json_utf8(packed)) <= DEFAULT_RESPONSE_BUDGET_BYTES

    # Page 2 returns deterministic next slice without redoing discovery
    p2, p2_pack = svc.page(resp.pagination.cursor, workspace_id=resp.workspace_id, limit=5)
    assert p2.status == RetrievalStatus.OK
    assert p2.generation == resp.generation
    assert len(p2.results) == 5
    assert len(serialize_json_utf8(p2_pack)) <= DEFAULT_RESPONSE_BUDGET_BYTES


def test_fullstack_bridge_self_loop_skip_unknown_lang_and_partial_ast(tmp_path: Path) -> None:
    files = {
        "frontend/Checkout.jsx": (
            "export function CheckoutButton() {\n"
            "  return fetch('/api/pay', { method: 'POST' });\n"
            "}\n"
        ),
        "backend/server.js": (
            "import express from 'express';\n"
            "const app = express();\n"
            "function chargeCard(req, res) { return res.json({ ok: true }); }\n"
            "app.post('/api/pay', chargeCard);\n"
        ),
        "backend/recursive.py": (
            "def self_loop_fn(n):\n    if n <= 0: return 0\n    return self_loop_fn(n - 1)\n"
        ),
        "scripts/deploy.rb": "def run_deploy_token_xyz\n  puts 'deploying'\nend\n",
        "src/broken_ast.py": "def broken_syntax_token_abc(:\n    return 1\n",
    }
    repo, cache = _build_repo(tmp_path, "fullstack", files)
    svc = RetrievalService()

    # Unknown language & partial AST remain searchable via FTS5
    r_unk, _, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo), cache_dir=str(cache), query_text="run_deploy_token_xyz"
        )
    )
    assert r_unk.results and r_unk.results[0].path == "scripts/deploy.rb"

    r_ast, _, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo), cache_dir=str(cache), query_text="broken_syntax_token_abc"
        )
    )
    assert r_ast.results and r_ast.results[0].path == "src/broken_ast.py"
    assert r_ast.results[0].parse_status in ("PARTIAL", "FAILED")

    # Graph projection must never contain self-loops!
    r_rec, _, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            query_text="CheckoutButton self_loop_fn",
            emit_receipt=True,
        ),
        emit_projection=True,
    )
    if r_rec.graph_projection is not None:
        for s, d in zip(
            r_rec.graph_projection.edge_src, r_rec.graph_projection.edge_dst, strict=True
        ):
            assert s != d
            assert 0 <= s < len(r_rec.graph_projection.node_db_ids)
            assert 0 <= d < len(r_rec.graph_projection.node_db_ids)


def test_corrupt_csr_lexical_fallback_stale_cursor_and_cancel_lease_release(tmp_path: Path) -> None:
    repo, cache = _build_repo(
        tmp_path,
        "resilience",
        {
            "src/alpha.py": "def billing_alpha():\n    return 'ok'\n",
            "src/beta.py": "def billing_beta():\n    return 'ok'\n",
        },
    )
    svc = RetrievalService(cursor_ttl_s=5.0)

    # Normal retrieve gets cursor
    resp, _, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            query_text="billing",
            limit=1,
            session_id="sess1",
        )
    )
    cur = resp.pagination.cursor
    assert cur is not None

    # Cross-workspace & wrong session rejected
    bad_ws, _ = svc.page(cur, workspace_id="wrong_ws")
    assert bad_ws.status == RetrievalStatus.INVALID_INPUT
    bad_sess, _ = svc.page(cur, session_id="wrong_sess")
    assert bad_sess.status == RetrievalStatus.INVALID_INPUT

    # Edit + re-index rotates generation -> old cursor rejected as STALE_SNAPSHOT
    (repo / "src/gamma.py").write_text("def billing_gamma():\n    return 3\n", encoding="utf-8")
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    stale, _ = svc.page(cur, workspace_id=resp.workspace_id, session_id="sess1")
    assert stale.status == RetrievalStatus.STALE_SNAPSHOT

    # Expired cursor rejected (isolated short TTL so slow CI sync cannot race stale check)
    svc_exp = RetrievalService(cursor_ttl_s=0.05)
    resp_exp, _, _ = svc_exp.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            query_text="billing",
            limit=1,
            session_id="sess_exp",
        )
    )
    cur_exp = resp_exp.pagination.cursor
    assert cur_exp is not None
    time.sleep(0.1)
    exp, _ = svc_exp.page(cur_exp)
    assert exp.status == RetrievalStatus.INVALID_INPUT

    # Cancel event triggers DEADLINE_EXCEEDED and releases all lease files!
    ev = threading.Event()
    ev.set()
    canc, _, _ = svc.retrieve(
        RetrievalRequest(workspace_root=str(repo), cache_dir=str(cache), query_text="billing"),
        cancel_event=ev,
    )
    assert canc.status == RetrievalStatus.DEADLINE_EXCEEDED
    lease_dir = cache / "leases"
    remaining_leases = list(lease_dir.glob("*.lease")) if lease_dir.is_dir() else []
    assert remaining_leases == []

    # Corrupt OGCSR v1 binary/manifest files -> falls back cleanly to same-gen lexical search!
    corrupted = 0
    for target_dir in (*cache.glob("graph_gen_*"), cache / "graph_payloads"):
        if not target_dir.is_dir():
            continue
        for f in target_dir.rglob("*"):
            if f.is_file() and f.suffix in (".npy", ".bin", ".json"):
                f.chmod(0o600)
                f.write_bytes(b"CORRUPTED_BYTES")
                corrupted += 1
    assert corrupted > 0
    fb_resp, _, _ = svc.retrieve(
        RetrievalRequest(workspace_root=str(repo), cache_dir=str(cache), query_text="billing_alpha")
    )
    assert fb_resp.status == RetrievalStatus.PARTIAL
    assert any("graph_unavailable_lexical_fallback" in r for r in fb_resp.degraded_reasons)
    assert fb_resp.results and fb_resp.results[0].path == "src/alpha.py"


def test_minimum_envelope_error_and_empty_no_match(tmp_path: Path) -> None:
    repo, cache = _build_repo(
        tmp_path,
        "emptyish",
        {"src/a.py": "def alpha():\n    return 1\n"},
    )
    svc = RetrievalService()

    # Budget below minimum returns INVALID_INPUT
    bad, _, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            query_text="alpha",
            response_budget_bytes=100,
        )
    )
    assert bad.status == RetrievalStatus.INVALID_INPUT

    # Zero-match returns NO_MATCH / NONE evidence honestly
    miss, packed, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            query_text="zzzyyyxxx_nonexistent_token",
        )
    )
    assert miss.status == RetrievalStatus.NO_MATCH
    assert miss.evidence_strength == EvidenceStrength.NONE
    assert not packed["results"]

    # Budget too small for packed empty envelope raises ValueError cleanly
    with pytest.raises(ValueError):
        pack_response_to_budget(miss, budget_bytes=200)


@given(st.text(min_size=0, max_size=200))
@settings(max_examples=80, deadline=None)
def test_property_fts_expr_never_contains_unquoted_syntax(raw: str) -> None:
    terms = tokenize_query_terms(raw)
    expr = build_literal_safe_fts_expr(terms)
    if not expr:
        return
    # Every token separated by " OR " must be strictly wrapped in double quotes
    for tok in expr.split(" OR "):
        assert tok.startswith('"') and tok.endswith('"')
        assert '"' not in tok[1:-1]
        assert json.loads(tok)  # valid quoted string


def test_graph_discovered_tests_do_not_leapfrog_source_when_excluded(tmp_path: Path) -> None:
    """Regression: graph-discovered tests stay in pool without outranking source files."""
    files = {
        "src/core_payment.py": ("def settle_invoice(inv):\n    return inv\n"),
        "src/billing_helper.py": (
            "from src.core_payment import settle_invoice\n"
            "def run_billing(inv):\n"
            "    # payment token\n"
            "    return settle_invoice(inv)\n"
        ),
        "tests/test_payment.py": (
            "from src.core_payment import settle_invoice\n"
            "def test_payment_settle_invoice():\n"
            "    # payment payment payment payment payment settle invoice\n"
            "    return settle_invoice(1)\n"
        ),
    }
    repo, cache = _build_repo(tmp_path, "test_band", files)
    svc = RetrievalService()

    resp, _, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            query_text="payment settle invoice",
            include_tests=False,
            include_docs=False,
            limit=5,
        )
    )
    paths = [c.path for c in resp.full_pool]
    # Test file remains discoverable in pool for recall, but ranked strictly after source files!
    assert "src/core_payment.py" in paths
    assert "src/billing_helper.py" in paths
    if "tests/test_payment.py" in paths:
        assert paths.index("tests/test_payment.py") > paths.index("src/billing_helper.py")
        assert paths.index("tests/test_payment.py") > paths.index("src/core_payment.py")

    # When include_tests=True, test file is allowed to rank #1 naturally.
    resp_inc, _, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            query_text="payment settle invoice",
            include_tests=True,
            include_docs=False,
            limit=5,
        )
    )
    assert resp_inc.full_pool[0].path == "tests/test_payment.py"


def test_direct_anchor_strictly_beats_top_bm25_even_alphabetically_later(tmp_path: Path) -> None:
    """Regression: direct anchor with low BM25 beats alphabetically earlier BM25 #1."""
    files = {
        "a_distractor.py": (
            "def payment_order():\n" + ("    # payment order pending\n" * 8) + "    return 1\n"
        ),
        "z_target.py": "def settle_late():\n    return 'done'\n",
    }
    repo, cache = _build_repo(tmp_path, "anchor_tie", files)
    svc = RetrievalService()
    resp, _, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            query_text="payment order pending",
            explicit_paths=("z_target.py",),
            profile=RetrievalProfile.DEFAULT,
            limit=5,
        )
    )
    assert resp.full_pool[0].path == "z_target.py"
    assert resp.full_pool[0].score > resp.full_pool[1].score
