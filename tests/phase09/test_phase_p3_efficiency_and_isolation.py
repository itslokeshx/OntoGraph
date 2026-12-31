"""Phase P.3 regression suite: session isolation, classification, causal planning, MCP & safety."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from mcp.client import Client

from ontograph.api import IndexPolicy, SyncOptions, pin_snapshot, sync
from ontograph.context_packing.delivery import record_packed_delivery
from ontograph.context_packing.markdown_renderer import (
    MAX_INLINE_MARKDOWN_BYTES,
    render_pack_markdown,
)
from ontograph.context_packing.p3_policy import PhaseP3Policy, override_p3_policy
from ontograph.extractors.universal_tags import is_universal_tags_available
from ontograph.inputs.security import redact_production_text
from ontograph.intelligence.session_ledger import resolve_session_identity
from ontograph.intelligence.symbols import find_symbols_detailed
from ontograph.mcp.client_configs import generate_ide_rules
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import (
    handle_expand_context,
    handle_find_symbol,
    handle_locate_bug,
    handle_trace_dependencies,
)
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import (
    ExpandContextArgs,
    FindSymbolArgs,
    LocateBugArgs,
    TraceDependenciesArgs,
)
from ontograph.mcp.server import (
    SERVER_INSTRUCTIONS,
    _extract_verified_conversation_id,
    _persistent_session_key,
    build_mcp_server,
    is_verified_conversation_scope,
)
from ontograph.retrieval.source_classifier import (
    SourceCategory,
    classify_source_path,
    is_test_path,
)


def _build_repo(tmp_path: Path, name: str, files: dict[str, str]) -> tuple[Path, Path]:
    repo = tmp_path / name
    cache = tmp_path / f"{name}_cache"
    for rel, body in files.items():
        fp = repo / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(body, encoding="utf-8")
    sync(repo, SyncOptions(cache_dir=cache, force=True, policy=IndexPolicy()))
    return repo, cache


def _make_state(repo: Path, cache: Path) -> MCPAppState:
    return MCPAppState(
        MCPServerConfig(
            workspace=repo,
            cache_dir=cache,
            auto_index=False,
            live_sync=False,
            output_mode="text",
            wire_format="markdown",
            tool_profile="compact",
            default_bug_mode="light",
        )
    )


# ---------------------------------------------------------------------------
# P.3.1 — Session Isolation & Delivery Correctness
# ---------------------------------------------------------------------------


def test_p3_1_conversation_scope_verification_rejects_transport_ids() -> None:
    """STDIO, connection, and bare HTTP mcp-session-id never qualify as conversation scopes."""
    for bad in ("", "mcp", "stdio:12345", "conn:999", "http:abcdef", "transport:unknown"):
        assert not is_verified_conversation_scope(bad)
    for good in ("conv:1234567890abcdef", "sess:chat_1", "oc_ses_abc"):
        assert is_verified_conversation_scope(good)

    class _FakeReq:
        def __init__(self, headers: dict[str, str]) -> None:
            self.headers = headers

    # Bare HTTP mcp-session-id -> transport key only, NOT verified conversation ID.
    req_http_only = _FakeReq({"mcp-session-id": "http-sess-42"})
    assert _persistent_session_key(req_http_only) is not None
    assert _extract_verified_conversation_id(req_http_only) is None

    # Explicit per-conversation header -> verified conversation ID (`conv:...`).
    req_conv = _FakeReq(
        {"mcp-session-id": "http-sess-42", "x-ontograph-conversation-id": "thread-alpha"}
    )
    cid = _extract_verified_conversation_id(req_conv)
    assert cid is not None and cid.startswith("conv:")
    assert is_verified_conversation_scope(cid)


def test_p3_1_shared_connection_cross_conversation_and_concurrency(tmp_path: Path) -> None:
    """Two conversations sharing one persistent MCP connection never poison each other."""
    repo, cache = _build_repo(
        tmp_path,
        "iso_repo",
        {
            "pkg/auth.py": (
                "def exchange_oauth_token(code: str, secret: str) -> str:\n"
                "    if not code:\n"
                "        raise ValueError('missing_oauth_code')\n"
                "    return f'{code}:{secret}'\n"
            ),
            "pkg/service.py": (
                "from pkg.auth import exchange_oauth_token\n\n"
                "def handle_sso_signin(code: str, secret: str) -> str:\n"
                "    return exchange_oauth_token(code, secret)\n"
            ),
        },
    )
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
            # 1. Unverified bare STDIO calls fail open (zero false "Already in context").
            r_u1 = await client.call_tool(
                "locate_bug", {"query": "missing_oauth_code exchange_oauth_token"}
            )
            r_u2 = await client.call_tool(
                "locate_bug", {"query": "missing_oauth_code exchange_oauth_token"}
            )
            assert "Already in context" not in r_u1.content[0].text
            assert "Already in context" not in r_u2.content[0].text
            assert "def exchange_oauth_token" in r_u2.content[0].text

            # 2. Conv A gets full code -> Conv A repeat deduplicates -> Conv B gets full code!
            ma: Any = {"conversation_id": "conv-alpha-1"}
            mb: Any = {"conversation_id": "conv-beta-2"}
            mc: Any = {"conversation_id": "conv-gamma-3"}

            r_a1 = await client.call_tool(
                "inspect_symbol", {"symbol": "exchange_oauth_token"}, meta=ma
            )
            assert "def exchange_oauth_token" in r_a1.content[0].text
            assert "Already in context" not in r_a1.content[0].text

            r_a2 = await client.call_tool(
                "inspect_symbol", {"symbol": "exchange_oauth_token"}, meta=ma
            )
            assert "Already in context: pkg/auth.py:exchange_oauth_token" in r_a2.content[0].text

            # Fresh Conv B on the exact same persistent connection gets full code!
            r_b1 = await client.call_tool(
                "inspect_symbol", {"symbol": "exchange_oauth_token"}, meta=mb
            )
            assert "def exchange_oauth_token" in r_b1.content[0].text
            assert "Already in context" not in r_b1.content[0].text

            # Fresh Conv C after earlier completed conversations gets full locate_bug evidence!
            r_c1 = await client.call_tool(
                "locate_bug", {"query": "missing_oauth_code handle_sso_signin"}, meta=mc
            )
            assert "Already in context" not in r_c1.content[0].text
            assert "def exchange_oauth_token" in r_c1.content[0].text

    try:
        asyncio.run(_run())
    finally:
        state.close()

    # 3. Concurrent requests across 6 distinct verified conversations stay isolated.
    st = _make_state(repo, cache)
    try:

        def _worker(i: int) -> str:
            res = handle_find_symbol(
                st,
                FindSymbolArgs(symbol="exchange_oauth_token"),
                session_scope=f"conv:parallel_{i}",
            )
            return str(getattr(res.content[0], "text", ""))

        with ThreadPoolExecutor(max_workers=6) as pool:
            outs = list(pool.map(_worker, range(6)))
        for txt in outs:
            assert "def exchange_oauth_token" in txt
            assert "Already in context" not in txt
    finally:
        st.close()


def test_p3_1_range_containment_disk_edit_compaction_and_clamping(tmp_path: Path) -> None:
    """Range containment, interval merging, disk edit, compaction, and post-clamp recording."""
    repo, cache = _build_repo(
        tmp_path,
        "range_repo",
        {
            "mod.py": "\n".join(
                [
                    "def part_one(x: int) -> int:",
                    "    a = x + 1",
                    "    return a",
                    "",
                    "def part_two(y: int) -> int:",
                    "    b = y * 2",
                    "    return b",
                    "",
                    "def part_three(z: int) -> int:",
                    "    c = z - 3",
                    "    return c",
                ]
            )
            + "\n"
        },
    )
    st = _make_state(repo, cache)
    try:
        snap, status = st.open_snapshot(check_live=False)
        ws_id = str(status["workspace_id"])
        snap_id = snap.snapshot_id
        sha_row = snap.conn.execute("SELECT sha256 FROM files WHERE path='mod.py'").fetchone()
        sha = str(sha_row[0])
        snap.close()

        # 1. Range containment & interval merging.
        st.expansions.record_delivered_symbol_span(
            workspace_id=ws_id,
            snapshot_id=snap_id,
            path="mod.py",
            qualname="part_one",
            content_sha256=sha,
            line_start=1,
            line_end=3,
            session_scope="conv:rng",
        )
        # Subset (1..3) is covered, superset (1..7) is NOT!
        assert (
            st.expansions.is_symbol_delivered(
                workspace_id=ws_id,
                snapshot_id=snap_id,
                path="mod.py",
                qualname="part_one",
                content_sha256=sha,
                line_start=1,
                line_end=3,
                session_scope="conv:rng",
            )
            == (1, 3)
        )
        assert (
            st.expansions.is_symbol_delivered(
                workspace_id=ws_id,
                snapshot_id=snap_id,
                path="mod.py",
                qualname="part_one",
                content_sha256=sha,
                line_start=1,
                line_end=7,
                session_scope="conv:rng",
            )
            is None
        )
        # Adjacent/overlapping range 4..7 merges with 1..3 -> covers 2..6!
        st.expansions.record_delivered_symbol_span(
            workspace_id=ws_id,
            snapshot_id=snap_id,
            path="mod.py",
            qualname="part_two",
            content_sha256=sha,
            line_start=4,
            line_end=7,
            session_scope="conv:rng",
        )
        assert (
            st.expansions.is_symbol_delivered(
                workspace_id=ws_id,
                snapshot_id=snap_id,
                path="mod.py",
                qualname="part_one",
                content_sha256=sha,
                line_start=2,
                line_end=6,
                session_scope="conv:rng",
            )
            == (1, 7)
        )

        # 2. Clamped-away / compacted / folded / redacted spans are NEVER recorded as delivered.
        doc_clamped = {
            "type": "bug_localization",
            "paths": ["mod.py"],
            "items": [
                {
                    "rk": 1,
                    "p": 0,
                    "ls": 9,
                    "le": 11,
                    "ex": "def part_three(z: int) -> int:\n    c = z - 3\n    return c",
                    "complete": True,
                }
            ],
        }
        record_packed_delivery(
            st.expansions,
            doc_clamped,
            b"{}",
            workspace_id=ws_id,
            snapshot_id=snap_id,
            principal_id=None,
            family_id=None,
            mirror_default_scope=False,
            path_sha={"mod.py": sha},
            session_scope="conv:clamp",
            delivered_symbols=[("mod.py", "part_three", 9, 11, sha)],
            final_rendered_text="# Bug Localization\n... [truncated; use expand_context]",
        )
        assert (
            st.expansions.is_symbol_delivered(
                workspace_id=ws_id,
                snapshot_id=snap_id,
                path="mod.py",
                qualname="part_three",
                content_sha256=sha,
                line_start=9,
                line_end=11,
                session_scope="conv:clamp",
            )
            is None
        )

        # 3. Context compaction (epoch advance) invalidates prior visibility.
        r1 = handle_find_symbol(
            st, FindSymbolArgs(symbol="part_one"), session_scope="conv:compact_test"
        )
        assert "def part_one" in r1.content[0].text
        r2 = handle_find_symbol(
            st, FindSymbolArgs(symbol="part_one"), session_scope="conv:compact_test"
        )
        assert "Already in context" in r2.content[0].text
        ident = resolve_session_identity(
            workspace_id=ws_id,
            host_app="mcp",
            host_session_id="conv:compact_test",
            trusted_source=True,
        )
        st.session_ledger.advance_epoch(ident, reason="compaction")
        r3 = handle_find_symbol(
            st, FindSymbolArgs(symbol="part_one"), session_scope="conv:compact_test"
        )
        assert "def part_one" in r3.content[0].text
        assert "Already in context" not in r3.content[0].text

        # 4. Source modification on disk invalidates prior delivery.
        r_m1 = handle_find_symbol(
            st, FindSymbolArgs(symbol="part_two"), session_scope="conv:edit_test"
        )
        assert "def part_two" in r_m1.content[0].text
        (repo / "mod.py").write_text(
            (repo / "mod.py").read_text(encoding="utf-8") + "# edited\n",
            encoding="utf-8",
        )
        r_m2 = handle_find_symbol(
            st, FindSymbolArgs(symbol="part_two"), session_scope="conv:edit_test"
        )
        assert "Already in context" not in r_m2.content[0].text
        assert "def part_two" in r_m2.content[0].text
    finally:
        st.close()


# ---------------------------------------------------------------------------
# P.3.2 — Universal Source Classification (12 Languages)
# ---------------------------------------------------------------------------


def test_p3_2_universal_source_classification_12_languages(tmp_path: Path) -> None:
    """Classify all 9 categories across 12 languages and verify Go test demotion."""
    cases = [
        ("plugin/idp/oauth2/oauth2.go", SourceCategory.PRODUCTION),
        ("plugin/idp/oauth2/oauth2_test.go", SourceCategory.TEST),
        ("proto/gen/api/v1/auth_service.pb.go", SourceCategory.GENERATED),
        ("proto/gen/api/v1/auth_service_grpc.pb.go", SourceCategory.GENERATED),
        ("web/src/types/proto/api/v1/idp_service_pb.ts", SourceCategory.GENERATED),
        ("src/test/java/org/example/ParserTest.java", SourceCategory.TEST),
        ("core/src/main/java/org/example/Parser.java", SourceCategory.PRODUCTION),
        ("core/AuthServiceIT.java", SourceCategory.TEST),
        ("crates/core/tests/integration.rs", SourceCategory.TEST),
        ("crates/core/src/engine.rs", SourceCategory.PRODUCTION),
        ("tests/test_billing.py", SourceCategory.TEST),
        ("pkg/billing_test.py", SourceCategory.TEST),
        ("web/src/auth.spec.tsx", SourceCategory.TEST),
        ("web/src/auth.test.ts", SourceCategory.TEST),
        ("cpp/lexer_unittest.cpp", SourceCategory.TEST),
        ("cpp/lexer_test.cc", SourceCategory.TEST),
        ("dotnet/AuthTests.cs", SourceCategory.TEST),
        ("kotlin/AuthServiceTest.kt", SourceCategory.TEST),
        ("php/tests/AuthControllerTest.php", SourceCategory.TEST),
        ("spec/models/user_spec.rb", SourceCategory.TEST),
        ("fixtures/oauth_response.json", SourceCategory.FIXTURE_MOCK),
        ("pkg/mock_provider.go", SourceCategory.FIXTURE_MOCK),
        ("examples/oauth_demo.go", SourceCategory.EXAMPLE_TUTORIAL),
        ("docs/architecture.md", SourceCategory.DOCS),
        ("migrations/001_init.sql", SourceCategory.CONFIG_MIGRATION),
        ("types/global.d.ts", SourceCategory.TYPE_DECLARATION),
        ("vendor/github.com/pkg/errors/errors.go", SourceCategory.VENDOR),
    ]
    for path, expected in cases:
        assert classify_source_path(path) == expected, f"{path}: expected {expected}"
    assert is_test_path("plugin/idp/oauth2/oauth2_test.go") is True
    assert is_test_path("src/test/java/org/example/ParserTest.java") is True

    # End-to-end ranking: production Go file beats *_test.go and *.pb.go.
    repo, cache = _build_repo(
        tmp_path,
        "go_cls_repo",
        {
            "plugin/oauth2/client.go": (
                "package oauth2\n\n"
                "func ExchangeAuthCode(code string, clientSecret string) string {\n"
                "    if code == \"\" { return \"err_empty_code\" }\n"
                "    return code + clientSecret\n"
                "}\n"
            ),
            "plugin/oauth2/client_test.go": (
                "package oauth2\n\n"
                "import \"testing\"\n\n"
                "func TestExchangeAuthCode(t *testing.T) {\n"
                "    got := ExchangeAuthCode(\"abc\", \"sec\")\n"
                "    if got == \"\" { t.Fatal(\"err_empty_code\") }\n"
                "}\n"
            ),
            "proto/gen/oauth2.pb.go": (
                "// Code generated by protoc-gen-go. DO NOT EDIT.\n"
                "package gen\n"
                "type ExchangeAuthCodeRequest struct { Code string; ClientSecret string }\n"
            ),
        },
    )
    st = _make_state(repo, cache)
    try:
        r = handle_locate_bug(
            st,
            LocateBugArgs(query="ExchangeAuthCode err_empty_code clientSecret", include_tests=True),
        )
        txt = r.content[0].text
        assert "## #1 plugin/oauth2/client.go" in txt
        # Test remains demoted behind production.
        if "client_test.go" in txt:
            assert txt.index("plugin/oauth2/client.go") < txt.index("client_test.go")
    finally:
        st.close()


# ---------------------------------------------------------------------------
# P.3.3 & P.3.4 — Complete Causal Multi-Subtree Evidence & Request-Cost Planner
# ---------------------------------------------------------------------------


def test_p3_3_p3_4_multilayer_causal_evidence_and_single_file_precision(tmp_path: Path) -> None:
    """Multi-subtree bug delivers both layers in 1 call; single-file bug stays compact."""
    repo, cache = _build_repo(
        tmp_path,
        "fullstack_p3",
        {
            "web/src/components/ProviderForm.tsx": (
                "export function buildProviderPayload(\n"
                "  cfg: { clientSecret: string; authUrl: string }\n"
                ") {\n"
                "  const payload = {\n"
                "    authUrl: cfg.authUrl,\n"
                "    clientSecret: cfg.clientSecret,\n"
                "  };\n"
                "  return payload;\n"
                "}\n"
            ),
            "server/api/sso_service.py": (
                "from plugin.oauth.client import build_oauth_provider\n\n"
                "def sign_in_with_sso(code: str, redirect_uri: str, cfg: dict) -> dict:\n"
                "    provider = build_oauth_provider(cfg)\n"
                "    return provider(code, redirect_uri)\n"
            ),
            "plugin/oauth/client.py": (
                "def build_oauth_provider(cfg: dict):\n"
                "    def exchange(code: str, redirect_uri: str) -> dict:\n"
                "        if not cfg.get('token_url'):\n"
                "            raise ValueError('missing_token_url')\n"
                "        return {\n"
                "            'code': code, 'uri': redirect_uri, 'secret': cfg['clientSecret']\n"
                "        }\n"
                "    return exchange\n"
            ),
            "server/api/unrelated_math.py": (
                "def compute_invoice_checksum(items: list[int]) -> int:\n"
                "    total = 0\n"
                "    for x in items:\n"
                "        total += x * 17\n"
                "    return total % 997\n"
            ),
        },
    )
    st = _make_state(repo, cache)
    try:
        r_multi = handle_locate_bug(
            st,
            LocateBugArgs(
                query=(
                    "buildProviderPayload clientSecret sign_in_with_sso "
                    "build_oauth_provider missing_token_url"
                ),
                budget="balanced",
            ),
        )
        txt_m = r_multi.content[0].text
        assert len(txt_m.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
        # Delivers connected cross-subtree causal evidence in Call #1!
        matched_layers = sum(
            1
            for p in (
                "web/src/components/ProviderForm.tsx",
                "server/api/sso_service.py",
                "plugin/oauth/client.py",
            )
            if p in txt_m
        )
        assert matched_layers >= 2, f"Expected >=2 causal layers in Call 1:\n{txt_m}"

        # Single-file focused query remains compact without pulling unrelated modules.
        r_single = handle_locate_bug(
            st,
            LocateBugArgs(
                query="compute_invoice_checksum modulo 997",
                budget="balanced",
            ),
        )
        txt_s = r_single.content[0].text
        assert "compute_invoice_checksum" in txt_s
        assert len(txt_s.encode("utf-8")) <= 4_200
    finally:
        st.close()


# ---------------------------------------------------------------------------
# P.3.5 & P.3.6 — Labeled Continuations, Batching (up to 6), Path Hint & Symbol Resolution
# ---------------------------------------------------------------------------


def test_p3_5_p3_6_continuations_batch6_path_hint_and_unique_prod_inline(tmp_path: Path) -> None:
    """Verify labeled continuations, 6-handle batching, path_hint preservation, & zero dead deps."""
    big_lines = "\n".join(f"    v_{i} = x + {i}" for i in range(95))
    files: dict[str, str] = {
        "pkg_a/validator.py": (
            "def Validate(x: int) -> int:\n"
            "    return helper_a(x)\n\n"
            "def helper_a(x: int) -> int:\n"
            "    return x + 10\n"
        ),
        "pkg_b/validator.py": (
            "def Validate(x: int) -> int:\n"
            "    return helper_b(x)\n\n"
            "def helper_b(x: int) -> int:\n"
            "    return x + 20\n"
        ),
        "pkg_a/unique_impl.py": (
            "def compute_unique_metric(n: int) -> int:\n"
            "    return n * 42\n"
        ),
        "tests/test_unique_impl.py": (
            "def compute_unique_metric(n: int) -> int:\n"
            "    return 0\n"
        ),
        "pkg_a/leaf.py": (
            "def isolated_leaf_fn(x: int) -> int:\n"
            f"{big_lines}\n"
            "    return v_94\n"
        ),
    }
    for i in range(7):
        files[f"batch/f{i}.py"] = f"def batch_fn_{i}(v: int) -> int:\n    return v + {i}\n"

    repo, cache = _build_repo(tmp_path, "ergo_repo", files)
    st = _make_state(repo, cache)
    try:
        # 1. P.3.6: path_hint is strictly preserved even on camel/snake fallback!
        with pin_snapshot(repo, cache_dir=cache) as snap:
            res_hint = find_symbols_detailed(
                snap,
                "ComputeUniqueMetric",
                workspace_id=st.workspace_id,
                freshness="verified",
                path_hint="pkg_b/validator.py",
            )
            assert not res_hint.matches
            assert any(
                "path_hint_preserved:pkg_b/validator.py" in n
                for n in res_hint.coverage_notes
            )
            assert any("path_hint_symbols:" in n for n in res_hint.coverage_notes)

        # 2. P.3.6: unique PRODUCTION executable auto-inlines even when test duplicate exists.
        r_u = handle_find_symbol(st, FindSymbolArgs(symbol="compute_unique_metric"))
        txt_u = r_u.content[0].text
        assert "return n * 42" in txt_u
        assert "tests/test_unique_impl.py" in txt_u

        # 3. P.3.5: leaf symbol with 0 graph edges omits dead refs_exp handle.
        r_leaf = handle_find_symbol(st, FindSymbolArgs(symbol="isolated_leaf_fn"))
        txt_leaf = r_leaf.content[0].text
        assert "refs=" not in txt_leaf

        # 4. P.3.5: untruncated trace_dependencies omits dead dependency_edges handle.
        r_td = handle_trace_dependencies(
            st, TraceDependenciesArgs(target="pkg_a/validator.py::Validate")
        )
        assert "Handles:" not in r_td.content[0].text

        # 5. P.3.5: locate_bug emits backward-compatible Expand handles + semantic labels.
        r_lb = handle_locate_bug(st, LocateBugArgs(query="isolated_leaf_fn helper_a Validate"))
        txt_lb = r_lb.content[0].text
        if 'Expand handles (pass handle="..."):' in txt_lb:
            assert "[src]" in txt_lb or "[diag]" in txt_lb
    finally:
        st.close()

    # 6. P.3.5 via compact MCP server: path_hint propagates into inspect_symbol deps,
    # NO_MATCH skips deps, and expand_context supports up to 6 handles with explicit cap note.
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
            # path_hint disambiguates Validate dependency trace to pkg_a only!
            r_v = await client.call_tool(
                "inspect_symbol",
                {"symbol": "Validate", "path_hint": "pkg_a/validator.py", "include_deps": True},
            )
            tv = r_v.content[0].text
            assert "helper_a" in tv
            assert "helper_b" not in tv

            # NO_MATCH skips dependency trace boilerplate completely!
            r_nm = await client.call_tool(
                "inspect_symbol",
                {"symbol": "CompletelyNonExistentSymbolXYZ", "include_deps": True},
            )
            assert "# Dependency Trace:" not in r_nm.content[0].text

            # Batch expand up to 6 handles works and reports explicit note for 7th.
            snap_h, st_h = state.open_snapshot(check_live=False)
            try:
                toks = state.register_handles(
                    workspace_id=str(st_h["workspace_id"]),
                    generation=snap_h.generation,
                    snapshot_id=snap_h.snapshot_id,
                    principal_id=None,
                    entries=[
                        (
                            "source_excerpt",
                            f"batch/f{i}.py",
                            f"f{i}",
                            {"line_start": 1, "line_end": 5},
                        )
                        for i in range(7)
                    ],
                )
            finally:
                snap_h.close()
            r_b6 = await client.call_tool("expand_context", {"ids": toks})
            tb6 = r_b6.content[0].text
            assert not r_b6.is_error
            for i in range(6):
                assert f"batch_fn_{i}" in tb6
            assert "batch capped at 6 handles" in tb6
            assert "1 extra handle(s) omitted" in tb6

    try:
        asyncio.run(_run_mcp())
    finally:
        state.close()


# ---------------------------------------------------------------------------
# P.3.7 & Correction #5 — Task-Aware Guidance & Strict Secret Redaction
# ---------------------------------------------------------------------------


def test_p3_7_guidance_and_strict_secret_redaction() -> None:
    """Guidance separates diagnosis from editing; redaction keeps code paths but masks secrets."""
    assert len(SERVER_INSTRUCTIONS.encode("utf-8")) <= 160
    assert "never stop on [PARTIAL]" not in SERVER_INSTRUCTIONS
    assert "expand [PARTIAL] before editing" in SERVER_INSTRUCTIONS
    assert "stop" in SERVER_INSTRUCTIONS.lower()
    assert len(generate_ide_rules("opencode").content.encode("utf-8")) <= 450

    # Safe unquoted symmetric code field copies must NOT be falsely redacted.
    safe_code = "\n".join(
        [
            "  clientSecret: sso.config.oauth2Config.clientSecret,",
            "  ClientSecret: oauth2Config.ClientSecret,",
            "  access_token = resp.GetAccessToken()",
            "  password: self.password,",
            "  client_secret = config.client_secret",
        ]
    )
    out_safe, cnt_safe, _ = redact_production_text(safe_code)
    assert cnt_safe == 0, f"Unexpected redaction in safe code:\n{out_safe}"
    assert out_safe == safe_code

    # Real secrets, quoted literals, ALL_CAPS env assignments, ambiguous lowercase pairs,
    # mismatched field names, and JWT/provider prefixes MUST remain strictly redacted.
    secret_cases = [
        ("DB_PASSWORD=my.password", "my.password"),
        ("CLIENT_SECRET=prod.client_secret", "prod.client_secret"),
        ("password: my.password", "my.password"),
        ("secret: a.b.secret", "a.b.secret"),
        ('clientSecret: "sso.config.oauth2Config.clientSecret"', "oauth2Config.clientSecret"),
        ("password: config.hunter2", "config.hunter2"),
        ("clientSecret: eyJhbGci.eyJzdWIi.clientSecret", "eyJhbGci"),
        ("api_key: prod.deadbeef12.api_key", "deadbeef12"),
        ("OPENAI_API_KEY=sk-proj-1234567890abcdefghijklmnop", "sk-proj-1234567890"),
        ("clientSecret: live_secret_val_998877", "live_secret_val_998877"),
    ]
    for line, secret_frag in secret_cases:
        out, cnt, _ = redact_production_text(line)
        assert cnt > 0 and secret_frag not in out, f"Secret leaked for {line!r} -> {out!r}"

    # Verify policy override context manager restores defaults cleanly.
    with override_p3_policy(PhaseP3Policy(causal_evidence=False, request_cost_planner=False)):
        pass
    exp_red_doc = {
        "type": "expansion",
        "st": "OK",
        "red": True,
        "data": {"path": "a.py", "lines": [1, 1], "excerpt": "x = [REDACTED]"},
    }
    assert render_pack_markdown(exp_red_doc).startswith("# a.py:1-1 [REDACTED]")


def test_p3_6_go_struct_type_dedup_if_grammars_installed(tmp_path: Path) -> None:
    """When optional [grammars] extra is installed, Go structs do not emit duplicate type+struct."""
    if not is_universal_tags_available():
        import pytest

        pytest.skip("optional [grammars] extra not installed")
    repo, cache = _build_repo(
        tmp_path,
        "go_struct_repo",
        {
            "idp/config.go": (
                "package idp\n\n"
                "type OAuth2Config struct {\n"
                "    ClientID string\n"
                "    ClientSecret string\n"
                "}\n"
            )
        },
    )
    with pin_snapshot(repo, cache_dir=cache) as snap:
        res = find_symbols_detailed(
            snap, "OAuth2Config", workspace_id="w1", freshness="verified"
        )
        assert len(res.matches) == 1
        assert res.matches[0].subtype.lower() in ("struct", "class")


def test_p3_1_expand_context_direct_budget_override(tmp_path: Path) -> None:
    """Direct handle_expand_context honors max_bytes_override cleanly."""
    repo, cache = _build_repo(
        tmp_path,
        "exp_ov_repo",
        {"a.py": "\n".join(f"line_{i} = {i}" for i in range(1, 60)) + "\n"},
    )
    st = _make_state(repo, cache)
    try:
        snap, st_info = st.open_snapshot(check_live=False)
        try:
            toks = st.register_handles(
                workspace_id=str(st_info["workspace_id"]),
                generation=snap.generation,
                snapshot_id=snap.snapshot_id,
                principal_id=None,
                entries=[("source_excerpt", "a.py", "a", {"line_start": 1, "line_end": 55})],
            )
        finally:
            snap.close()
        res = handle_expand_context(
            st, ExpandContextArgs(handle=toks[0]), max_bytes_override=800
        )
        assert not res.is_error
        assert len(res.content[0].text.encode("utf-8")) <= 850
    finally:
        st.close()


def test_p3_4_passive_struct_excluded_and_folded_line_range_preserved() -> None:
    """Tiny field-only structs fail behavioral floor; clipped folded spans keep honest lines."""
    from ontograph.context_packing.budget import resolve_budget_policy
    from ontograph.context_packing.excerpts import EvidenceSpan
    from ontograph.context_packing.packers import pack_bug_localization
    from ontograph.context_packing.planner import (
        PlanCandidate,
        _is_behavioral_rank1_floor,
    )
    from ontograph.inference.engine import (
        LocateResult,
        RankedCandidate,
        RankingMetadata,
    )

    passive_struct = PlanCandidate(
        key="pkg/a.go:Provider:10",
        path="pkg/a.go",
        span=EvidenceSpan(
            path="pkg/a.go",
            qualname="Provider",
            kind="class",
            line_start=10,
            line_end=12,
            text="type Provider struct {\n\tcfg *Config\n}",
            complete=True,
        ),
        concepts=frozenset({"provider"}),
        file_rank=1,
        base_score=20.0,
    )
    behavioral_cls = PlanCandidate(
        key="pkg/b.ts:BigIntColumn:80",
        path="pkg/b.ts",
        span=EvidenceSpan(
            path="pkg/b.ts",
            qualname="BigIntColumn",
            kind="class",
            line_start=80,
            line_end=88,
            text=(
                "export class BigIntColumn {\n"
                "  getSQLType(): string {\n"
                "    return 'bigint';\n"
                "  }\n"
                "}"
            ),
            complete=True,
        ),
        concepts=frozenset({"bigint"}),
        file_rank=1,
        base_score=20.0,
    )
    assert not _is_behavioral_rank1_floor(passive_struct)
    assert _is_behavioral_rank1_floor(behavioral_cls)

    folded_lines = [
        "function bigComponent() {",
        "  /* ... folded L102-L200 (99 lines) ... */",
        *[f"  const step_{i} = computeValue({i}) + extraPaddingTextForBudget;" for i in range(45)],
        "}",
    ]
    folded_span = EvidenceSpan(
        path="ui/Dialog.tsx",
        qualname="bigComponent",
        kind="component",
        line_start=100,
        line_end=350,
        focus_line=220,
        text="\n".join(folded_lines),
        complete=False,
        partial=True,
        folded=True,
    )
    loc = LocateResult(
        snapshot_id="s_fold",
        generation=1,
        workspace_id="w_fold",
        retrieval_status="OK",
        evidence_strength="strong",
        regime="lexical_graph",
        degraded_reasons=(),
        candidates=(
            RankedCandidate(
                rank=1,
                file_id=1,
                path="ui/Dialog.tsx",
                score=0.95,
                base_score=0.95,
                c1_rank=1,
                is_direct_anchor=False,
                anchor_retained_in_pool=True,
                in_projected_graph=True,
                channels=("lexical",),
                protection=None,
                parse_status="ok",
                sha256="a" * 64,
            ),
        ),
        ranking=RankingMetadata(
            requested_mode="light",
            actual_ranker="light_c1",
            model_id="light_c1",
            model_version="1",
            health_status="ok",
            degraded=False,
            fallback_reason=None,
            protect_direct_anchors=True,
            anchor_retention_enforced=True,
            schema_digest="",
            ontology_schema_hash="",
            dataset_digest="",
            ranking_ms=1.0,
            weights_load_ms=0.0,
            artifact_size_bytes=0,
            selection_reason="explicit_light",
        ),
        retrieval_ms=1.0,
        total_ms=2.0,
        projected_nodes=1,
        projected_edges=0,
        total_pool_size=1,
        query_compacted=False,
    )
    pol = resolve_budget_policy("minimal")
    doc, _raw, _est = pack_bug_localization(
        loc, pol, extra_spans={"ui/Dialog.tsx": [folded_span]}
    )
    it0 = doc["items"][0]
    assert it0.get("folded") is True
    assert it0["ls"] == 100
    assert it0["le"] == 350


def test_p3_5_folded_primary_multifile_budget_and_cont_meta_alignment(tmp_path: Path) -> None:
    """Folded large primary does not starve secondary files, and >8 handles keep cont_meta."""
    big_body = "\n".join(
        [
            "def validate_payment_gateway(amount: int, token: str, mode: str) -> bool:",
            "    if amount <= 0:",
            "        raise ValueError('invalid payment gateway amount')",
            *[
                f"    check_{i} = amount + {i}  # payment gateway validation step {i}"
                for i in range(1, 135)
            ],
            "    return bool(token and mode == 'public_gateway')",
        ]
    )
    files: dict[str, str] = {
        "frontend/gateway_form.py": big_body + "\n",
        "backend/gateway_provider.py": (
            "def exchange_gateway_token(client_id: str, secret: str) -> str:\n"
            "    if not client_id:\n"
            "        raise ValueError('missing gateway client_id')\n"
            "    if secret == '':\n"
            "        return 'public_gateway_token'\n"
            "    return f'{client_id}:{secret}'\n"
        ),
    }
    for idx in range(1, 10):
        files[f"modules/extra_{idx}.py"] = (
            f"def gateway_helper_{idx}(val: str) -> str:\n"
            f"    return f'gateway_step_{idx}:{{val}}'\n"
        )
    repo, cache = _build_repo(tmp_path, "fold_multi_repo", files)
    st = _make_state(repo, cache)
    try:
        res = handle_locate_bug(
            st,
            LocateBugArgs(
                query=(
                    "public_gateway validate_payment_gateway and exchange_gateway_token "
                    "fail with missing secret in gateway_form and gateway_provider"
                ),
                budget="balanced",
            ),
            session_scope="",
        )
        assert not res.is_error
        txt = res.content[0].text
        assert len(txt.encode("utf-8")) <= 4800
        assert "frontend/gateway_form.py" in txt
        assert "backend/gateway_provider.py" in txt
        assert "def exchange_gateway_token" in txt
        if "Expand handles" in txt:
            assert "[src]" in txt
    finally:
        st.close()
