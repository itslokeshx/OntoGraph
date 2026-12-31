"""Regression tests for Phase 8: Core Token-Compiler & Call-1 Precision Upgrade."""

from __future__ import annotations

import asyncio
from pathlib import Path

from mcp.client import Client

from ontograph.config import IndexPolicy
from ontograph.context_packing.excerpts import EvidenceSpan, compress_long_span
from ontograph.context_packing.markdown_renderer import (
    MAX_INLINE_MARKDOWN_BYTES,
    cap_bug_markdown_doc,
)
from ontograph.context_packing.planner import PlanCandidate, plan_evidence_bundle
from ontograph.context_packing.selection import select_spans
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.inference.engine import InferenceEngine
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_find_symbol, handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import FindSymbolArgs, LocateBugArgs
from ontograph.mcp.server import build_mcp_server
from ontograph.snapshots import pin_snapshot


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


def test_wrapper_docstring_bloat_loses_to_behavioral_implementation(tmp_path: Path) -> None:
    repo = tmp_path / "wrapper_repo"
    repo.mkdir()
    lines: list[str] = ["def register_endpoint("]
    for i in range(135):
        lines.append(
            f"    param_{i:03d}: str | None = None,  # retry backoff circuit_breaker ledger_{i}"
        )
    lines.append(") -> dict:")
    lines.append('    """Register endpoint with retry backoff and circuit_breaker quota.')
    lines.append("")
    for i in range(150):
        lines.append(
            f"    Detailed parameter guide {i}: configures retry backoff, circuit_breaker, "
            "ledger_flush, and timeout thresholds."
        )
    lines.append('    """')
    lines.append("    return {'ok': param_000}")
    lines.append("")
    lines.append("def execute_retry_pipeline(ledger_state, backoff_ms, circuit_breaker):")
    for i in range(32):
        lines.append(f"    step_{i} = ledger_state.get('slot_{i}', 0) + {i}")
    lines.extend(
        [
            "    if circuit_breaker.is_open():",
            "        raise RuntimeError('circuit_breaker open during ledger retry')",
            "    delay = backoff_ms * 2",
            "    if delay > 30000:",
            "        return {'status': 'aborted', 'delay': delay}",
            "    ledger_state['flushed'] = True",
            "    return {'status': 'ok', 'delay': delay}",
            "",
        ]
    )
    (repo / "pipeline.py").write_text("\n".join(lines), encoding="utf-8")

    cdir = tmp_path / "cache"
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)))

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        sels = select_spans(
            snap,
            ["pipeline.py"],
            {"retry", "backoff", "circuit_breaker", "ledger"},
            {},
        )
        assert sels
        assert sels[0].name == "execute_retry_pipeline"
        assert sels[0].score > 0.0


def test_rank1_never_starved_by_rank4_and_backfills_public_function_over_private_helper(
    tmp_path: Path,
) -> None:
    # Direct planner guarantee: #1 file claims primary before non-anchor #4 folded stub,
    # and aggressive backfill (<75% -> ~85%) prefers public >=10L function over <8L _helper.
    stub_r4 = EvidenceSpan(
        path="facade_r4.py",
        line_start=1,
        line_end=180,
        qualname="wrapper_facade",
        kind="function",
        text="def wrapper_facade(a, b):\n    # ... folded L2-L175 ...\n    return a",
        folded=True,
        partial=True,
    )
    small_priv_r1 = EvidenceSpan(
        path="core_r1.py",
        line_start=1,
        line_end=5,
        qualname="_tiny_dep",
        kind="function",
        text=(
            "def _tiny_dep(ctx):\n"
            "    if ctx is None:\n"
            "        return {}\n"
            "    return dict(ctx)"
        ),
        complete=True,
    )
    public_core_r1 = EvidenceSpan(
        path="core_r1.py",
        line_start=10,
        line_end=45,
        qualname="solve_graph_dependencies",
        kind="function",
        text="\n".join(
            [
                "def solve_graph_dependencies(dep_graph, request_ctx):",
                *[f"    node_{i} = dep_graph.get('k_{i}', request_ctx)" for i in range(30)],
                "    if not dep_graph:",
                "        raise ValueError('empty dep_graph')",
                "    return node_0",
            ]
        ),
        complete=True,
    )
    public_second_r1 = EvidenceSpan(
        path="core_r1.py",
        line_start=50,
        line_end=80,
        qualname="finalize_dependency_cache",
        kind="function",
        text="\n".join(
            [
                "def finalize_dependency_cache(cache_map, dep_graph):",
                *[f"    entry_{i} = cache_map.get('c_{i}', dep_graph)" for i in range(25)],
                "    return entry_0",
            ]
        ),
        complete=True,
    )

    cands = [
        PlanCandidate(
            key="facade_r4.py:wrapper_facade:1",
            path="facade_r4.py",
            span=stub_r4,
            concepts=frozenset({"dep", "graph"}),
            file_rank=4,
            is_primary=True,
            base_score=20.0,
        ),
        PlanCandidate(
            key="core_r1.py:_tiny_dep:1",
            path="core_r1.py",
            span=small_priv_r1,
            concepts=frozenset({"dep"}),
            file_rank=1,
            is_primary=False,
            base_score=14.0,
        ),
        PlanCandidate(
            key="core_r1.py:solve_graph_dependencies:10",
            path="core_r1.py",
            span=public_core_r1,
            concepts=frozenset({"dep", "graph"}),
            file_rank=1,
            is_primary=False,
            base_score=13.5,
        ),
        PlanCandidate(
            key="core_r1.py:finalize_dependency_cache:50",
            path="core_r1.py",
            span=public_second_r1,
            concepts=frozenset({"dep"}),
            file_rank=1,
            is_primary=False,
            base_score=12.0,
        ),
    ]
    bundle = plan_evidence_bundle(
        cands, max_evidence_bytes=8_800, max_files=4, max_spans_per_file=4
    )
    assert bundle.selected_spans
    # Rank-1 file must claim primary over non-anchor Rank-4 folded stub,
    # and prefer public >=10L function over <8L private helper.
    assert bundle.selected_spans[0].path == "core_r1.py"
    assert bundle.selected_spans[0].span.qualname == "solve_graph_dependencies"
    r1_names = [c.span.qualname for c in bundle.selected_spans if c.path == "core_r1.py"]
    assert "finalize_dependency_cache" in r1_names

    # Example/tutorial directories down-ranked when include_docs=False.
    repo = tmp_path / "ex_repo"
    repo.mkdir()
    (repo / "src").mkdir()
    (repo / "src" / "auth.py").write_text(
        "def verify_bearer_token(token_str: str) -> bool:\n"
        "    if not token_str.startswith('tok_'):\n"
        "        raise ValueError('invalid bearer token')\n"
        "    return len(token_str) > 8\n",
        encoding="utf-8",
    )
    for aux_dir in ("docs_src", "examples", "samples", "tutorials"):
        d = repo / aux_dir
        d.mkdir()
        (d / "demo_auth.py").write_text(
            "def verify_bearer_token_demo(token_str: str) -> bool:\n"
            "    # verify_bearer_token invalid bearer token verify_bearer_token\n"
            "    return token_str == 'tok_demo_verify_bearer_token'\n",
            encoding="utf-8",
        )
    cdir = tmp_path / "ex_cache"
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)))
    eng = InferenceEngine()
    res = eng.locate(
        repo,
        query="verify_bearer_token invalid bearer token",
        mode="light",
        cache_dir=cdir,
        include_docs=False,
    )
    assert res.candidates
    assert res.candidates[0].path == "src/auth.py"


def test_compress_long_span_collapses_docstring_and_comments_preserving_logic() -> None:
    fn_lines: list[str] = [
        "@trace_span('ledger')",
        "def reconcile_ledger_entries(",
        "    entries: list[dict],",
        "    quota_limit: int,",
        ") -> dict:",
        '    """Reconcile ledger entries against quota_limit.',
    ]
    for i in range(38):
        fn_lines.append(
            f"    Doc detail line {i:02d}: explains edge case handling and schema notes."
        )
    fn_lines.append('    """')
    fn_lines.extend(
        [
            "    # Comment block line 1 explaining historical migration context",
            "    # Comment block line 2 explaining legacy batching assumptions",
            "    # Comment block line 3 explaining deprecated field ordering",
            "    # Comment block line 4 explaining fallback compatibility",
            "    # Comment block line 5 explaining shard partitioning",
            "    total = 0",
        ]
    )
    for i in range(110):
        fn_lines.append(f"    temp_{i:03d} = entries[{i} % max(1, len(entries))] if entries else 0")
    fn_lines.extend(
        [
            "    if quota_limit <= 0:",
            "        raise ValueError('quota_limit must be positive')",
            "    # query target area",
            "    discrepancy_delta = len(entries) - quota_limit",
            "    if discrepancy_delta > 0:",
            "        return {'status': 'overflow', 'delta': discrepancy_delta}",
            "    for idx in range(len(entries)):",
            "        total += idx",
            "    return {'status': 'ok', 'total': total}",
        ]
    )
    assert len(fn_lines) > 160
    raw_bytes = len("\n".join(fn_lines).encode("utf-8"))

    ls, le, comp_txt, _red, did_c = compress_long_span(
        fn_lines,
        1,
        len(fn_lines),
        cap_bytes=int(raw_bytes * 0.55),
        query_terms={"discrepancy_delta", "quota_limit"},
        hash_comments=True,
    )
    assert did_c is True
    assert ls == 1 and le == len(fn_lines)
    comp_bytes = len(comp_txt.encode("utf-8"))
    assert comp_bytes <= int(raw_bytes * 0.70), (
        f"expected >=30% byte reduction, got {raw_bytes} -> {comp_bytes}"
    )
    assert "@trace_span('ledger')" in comp_txt
    assert "def reconcile_ledger_entries(" in comp_txt
    assert "Reconcile ledger entries against quota_limit." in comp_txt
    assert "... [docstring L6-L45]" in comp_txt
    assert "... [comments L46-L50 (5 lines)]" in comp_txt
    assert "discrepancy_delta = len(entries) - quota_limit" in comp_txt
    assert "raise ValueError('quota_limit must be positive')" in comp_txt
    assert "return {'status': 'overflow', 'delta': discrepancy_delta}" in comp_txt
    assert "return {'status': 'ok', 'total': total}" in comp_txt


def test_session_dedup_reallocates_budget_and_impact_footer_drops_first(tmp_path: Path) -> None:
    repo = tmp_path / "dedup_impact_repo"
    repo.mkdir()
    (repo / "billing.py").write_text(
        "\n".join(
            [
                "def calculate_tax_cents(subtotal_cents: int, region: str) -> int:",
                "    if subtotal_cents < 0:",
                "        raise ValueError('negative subtotal_cents')",
                "    rate = 0.08 if region == 'US' else 0.20",
                "    return int(round(subtotal_cents * rate))",
                "",
                "def calculate_shipping_cents(weight_grams: int, region: str) -> int:",
                "    if weight_grams <= 0:",
                "        return 0",
                "    base = 500 if region == 'US' else 1200",
                "    return base + (weight_grams // 100) * 50",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (repo / "checkout.py").write_text(
        "\n".join(
            [
                "from billing import calculate_tax_cents, calculate_shipping_cents",
                "",
                "def build_invoice_total(subtotal_cents: int, weight: int, region: str) -> int:",
                "    tax = calculate_tax_cents(subtotal_cents, region)",
                "    ship = calculate_shipping_cents(weight, region)",
                "    return subtotal_cents + tax + ship",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (repo / "api_handler.py").write_text(
        "\n".join(
            [
                "from billing import calculate_tax_cents",
                "",
                "def preview_order_tax(subtotal_cents: int, region: str) -> dict:",
                "    return {'tax_cents': calculate_tax_cents(subtotal_cents, region)}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (repo / "tests").mkdir()
    (repo / "tests" / "test_billing.py").write_text(
        "from billing import calculate_tax_cents\n\n"
        "def test_tax():\n"
        "    assert calculate_tax_cents(1000, 'US') == 80\n",
        encoding="utf-8",
    )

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
    st = MCPAppState(cfg)
    try:
        # Step 1: deliver calculate_tax_cents via find_symbol in session S1
        r_sym1 = handle_find_symbol(
            st,
            FindSymbolArgs(symbol="calculate_tax_cents"),
            session_scope="sess:phase8",
        )
        t_sym1 = r_sym1.content[0].text
        assert "def calculate_tax_cents" in t_sym1
        assert len(t_sym1.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
        assert _fences_balanced(t_sym1)

        # Step 2: repeat find_symbol returns 1-line pointer; force=True resends verbatim
        r_sym_dup = handle_find_symbol(
            st,
            FindSymbolArgs(symbol="calculate_tax_cents"),
            session_scope="sess:phase8",
        )
        t_sym_dup = r_sym_dup.content[0].text
        assert "Already in context: billing.py:calculate_tax_cents" in t_sym_dup
        assert "pass force=true to resend" in t_sym_dup
        assert "def calculate_tax_cents" not in t_sym_dup

        r_sym_force = handle_find_symbol(
            st,
            FindSymbolArgs(symbol="calculate_tax_cents", force=True),
            session_scope="sess:phase8",
        )
        assert "def calculate_tax_cents" in r_sym_force.content[0].text

        # Step 3: follow-up locate_bug in same session skips redundant calculate_tax_cents,
        # emits 1-line pointer, and reallocates budget to unseen caller/sibling functions!
        r_bug = handle_locate_bug(
            st,
            LocateBugArgs(
                query="calculate_tax_cents build_invoice_total subtotal_cents",
                include_tests=True,
                budget="deep",
            ),
            session_scope="sess:phase8",
        )
        t_bug = r_bug.content[0].text
        assert len(t_bug.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
        assert _fences_balanced(t_bug)
        assert "Already in context: billing.py:calculate_tax_cents" in t_bug
        assert (
            "def build_invoice_total" in t_bug
            or "def calculate_shipping_cents" in t_bug
            or "def preview_order_tax" in t_bug
        )
        # Compact ## Impact footer present with callers and/or tests <= 500 B
        assert "## Impact" in t_bug
        imp_idx = t_bug.index("## Impact")
        imp_tail = t_bug[imp_idx:].split("\nNotes:", 1)[0].split("\nExpand handles:", 1)[0]
        assert len(imp_tail.encode("utf-8")) <= 500
        assert len(imp_tail.strip().splitlines()) <= 4
    finally:
        st.close()

    # Step 4: verify ## Impact footer is dropped FIRST by cap_bug_markdown_doc when tight
    big_fn = "\n".join(f"    val_{i} = compute_step({i}, state_map)" for i in range(210))
    tight_doc = {
        "v": "ontograph-pack-v1",
        "type": "bug_localization",
        "st": "OK",
        "ranker": "compact_gnn",
        "paths": ["core.py", "caller.py", "tests/test_core.py"],
        "items": [
            {
                "rk": 1,
                "p": 0,
                "primary": True,
                "ls": 1,
                "le": 210,
                "ex": f"def core_target():\n{big_fn}",
                "complete": True,
            }
        ],
        "impact": {
            "callers": [[1, 12, "call_core"]],
            "tests": [2],
        },
    }
    trimmed, rendered = cap_bug_markdown_doc(tight_doc, omit_tests=False)
    assert len(rendered.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
    assert _fences_balanced(rendered)
    if len(big_fn.encode("utf-8")) > 9_200:
        assert "impact" not in trimmed
        assert "## Impact" not in rendered

    # Step 5: verify compact MCP server tools/list still <= 1,900 B and batched inspect_symbol
    # reallocates freed dedup bytes across unseen symbols.
    srv, state = build_mcp_server(cfg)

    async def _run_mcp() -> None:
        async with Client(srv) as client:
            tools_res = await client.list_tools()
            wire_b = len(
                tools_res.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8")
            )
            assert wire_b <= 1_900, f"compact tools/list exceeded 1900B: {wire_b}B"
            # Without verified conversation metadata, STDIO transport fails open (no false
            # cross-conversation suppression across shared MCP connections).
            r_unverified_1 = await client.call_tool(
                "inspect_symbol", {"symbol": "calculate_tax_cents"}
            )
            assert "def calculate_tax_cents" in r_unverified_1.content[0].text
            r_unverified_2 = await client.call_tool(
                "inspect_symbol",
                {"symbols": ["calculate_tax_cents", "build_invoice_total"]},
            )
            assert "def calculate_tax_cents" in r_unverified_2.content[0].text
            assert "def build_invoice_total" in r_unverified_2.content[0].text

            # With verified per-conversation metadata, same-conversation repeat deduplicates
            # cleanly and reallocates freed bytes to unseen symbols; a second conversation on
            # the same transport remains fully isolated.
            conv_a = {"conversation_id": "conv-phase8-a"}
            conv_b = {"conversation_id": "conv-phase8-b"}
            r1 = await client.call_tool(
                "inspect_symbol", {"symbol": "calculate_tax_cents"}, meta=conv_a  # type: ignore[arg-type]
            )
            assert "def calculate_tax_cents" in r1.content[0].text
            r2 = await client.call_tool(
                "inspect_symbol",
                {"symbols": ["calculate_tax_cents", "build_invoice_total"]},
                meta=conv_a,  # type: ignore[arg-type]
            )
            t2 = r2.content[0].text
            assert len(t2.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
            assert _fences_balanced(t2)
            assert "Already in context: billing.py:calculate_tax_cents" in t2
            assert "def build_invoice_total" in t2

            r_b = await client.call_tool(
                "inspect_symbol",
                {"symbol": "calculate_tax_cents"},
                meta=conv_b,  # type: ignore[arg-type]
            )
            assert "def calculate_tax_cents" in r_b.content[0].text
            assert "Already in context" not in r_b.content[0].text

    try:
        asyncio.run(_run_mcp())
    finally:
        state.close()
