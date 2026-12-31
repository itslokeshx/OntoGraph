"""Regression tests for independently reproduced V3 first-execution isolated defects.

Every test here is verified to FAIL against the frozen baseline (`e3cd000`) before the
corresponding fix and PASS on the patched build, using repository-independent fixtures.
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_expand_context, handle_find_symbol, handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import ExpandContextArgs, FindSymbolArgs, LocateBugArgs
from ontograph.mcp.server import build_mcp_server
from ontograph.retrieval.source_classifier import SourceCategory, classify_source_path


def _make_repo(tmp_path: Path, name: str, files: dict[str, str]) -> tuple[Path, Path]:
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


def test_v3_d1_update_never_resolves_to_updated_at_qualified_or_unqualified(
    tmp_path: Path,
) -> None:
    """`update` (qualified or unqualified) must never silently resolve to `updated_at`."""
    repo, cache = _make_repo(
        tmp_path,
        "member_collision_repo",
        {
            "pkg/base_entity.py": (
                "class EntityBase:\n"
                "    def updated_at(self) -> str:\n"
                "        return '2026-01-01'\n\n"
                "    def update_one(self, payload: dict) -> dict:\n"
                "        return payload\n"
            ),
            "pkg/catalog_repo.py": (
                "class RepositoryCatalog:\n"
                "    def update(self, item_id: str, data: dict) -> dict:\n"
                "        return data\n"
            ),
        },
    )
    st = _make_state(repo, cache)
    try:
        # 1. Qualified `EntityBase.update` must NOT match `EntityBase.updated_at` or `update_one`.
        r_qual = handle_find_symbol(st, FindSymbolArgs(symbol="EntityBase.update"))
        txt_q = str(r_qual.content[0].text)
        assert "(NO_MATCH)" in txt_q
        assert "## EntityBase.updated_at" not in txt_q
        assert "similar_symbols:" in txt_q

        # 2. Unqualified `update` scoped to a file with only `updated_at` must NOT match it.
        repo2, cache2 = _make_repo(
            tmp_path,
            "unqual_collision_repo",
            {
                "pkg/only_ts.py": (
                    "class Timestamps:\n"
                    "    def updated_at(self) -> int:\n"
                    "        return 1\n"
                )
            },
        )
        st2 = _make_state(repo2, cache2)
        try:
            r_unq = handle_find_symbol(
                st2, FindSymbolArgs(symbol="update", path_hint="pkg/only_ts.py")
            )
            txt_u = str(r_unq.content[0].text)
            assert "(NO_MATCH)" in txt_u
            assert "## Timestamps.updated_at" not in txt_u
        finally:
            st2.close()
    finally:
        st.close()


def test_v3_d2_pack_symbol_lookup_preserves_path_hint_symbols_and_suggestions(
    tmp_path: Path,
) -> None:
    """`NO_MATCH` with `path_hint` must deliver `path_hint_symbols` and `similar_symbols`."""
    repo, cache = _make_repo(
        tmp_path,
        "notes_repo",
        {
            "pkg/repos/catalog_repo.py": (
                "class RepositoryCatalog:\n"
                "    def update(self, item_id: str, data: dict) -> dict:\n"
                "        return data\n"
            ),
        },
    )
    st = _make_state(repo, cache)
    try:
        # Exact file path_hint: must surface `path_hint_symbols` (previously truncated by [:2]).
        r_file = handle_find_symbol(
            st,
            FindSymbolArgs(
                symbol="CatalogRepository.update", path_hint="pkg/repos/catalog_repo.py"
            ),
        )
        txt_f = str(r_file.content[0].text)
        assert "(NO_MATCH)" in txt_f
        assert "path_hint_symbols:" in txt_f
        assert "RepositoryCatalog" in txt_f

        # Directory path_hint: must suggest token-reordered `RepositoryCatalog.update` cleanly.
        r_dir = handle_find_symbol(
            st,
            FindSymbolArgs(symbol="CatalogRepository.update", path_hint="pkg"),
        )
        txt_d = str(r_dir.content[0].text)
        assert "(NO_MATCH)" in txt_d
        assert "path_hint_not_indexed_exact_match" not in txt_d
        assert "similar_symbols:" in txt_d
        assert "RepositoryCatalog.update" in txt_d
    finally:
        st.close()


def test_v3_d3_same_size_mtime_preserved_edit_invalidates_symbol_and_expand_handle(
    tmp_path: Path,
) -> None:
    """Same-size edit with preserved mtime must never return COMPLETE/EDIT-READY or stale data."""
    orig = (
        "class Worker:\n"
        "    def compute(self) -> int:\n"
        "        return 111\n"
    )
    modified = orig.replace("111", "999")
    assert len(modified) == len(orig)

    repo, cache = _make_repo(tmp_path, "stale_edit_repo", {"pkg/worker.py": orig})
    st = _make_state(repo, cache)
    try:
        snap, status = st.open_snapshot(check_live=False)
        ws_id = str(status["workspace_id"])
        tok = st.register_handles(
            workspace_id=ws_id,
            generation=snap.generation,
            snapshot_id=snap.snapshot_id,
            principal_id=None,
            entries=[
                (
                    "source_excerpt",
                    "pkg/worker.py",
                    "src:pkg/worker.py",
                    {"line_start": 1, "line_end": 3},
                )
            ],
        )[0]
        snap.close()

        # Perform same-size edit while preserving exact mtime/atime.
        fp = repo / "pkg/worker.py"
        before = os.stat(fp)
        fp.write_text(modified, encoding="utf-8")
        os.utime(fp, ns=(before.st_atime_ns, before.st_mtime_ns))

        # 1. inspect_symbol must NEVER label stale snapshot content COMPLETE or EDIT-READY!
        r_sym = handle_find_symbol(
            st,
            FindSymbolArgs(symbol="Worker.compute"),
            session_scope="conv:same_size_test_01",
        )
        txt_s = str(r_sym.content[0].text)
        assert "STALE" in txt_s
        assert "EDIT-READY" not in txt_s
        assert "[COMPLETE" not in txt_s

        # 2. expand_context on handle must return STALE_HANDLE and NEVER disclose stale `111`!
        r_exp = handle_expand_context(st, ExpandContextArgs(handle=tok))
        txt_e = str(r_exp.content[0].text)
        assert r_exp.is_error is True
        assert "STALE_HANDLE" in txt_e
        assert "source_changed_on_disk_since_handle_issued" in txt_e
        assert "return 111" not in txt_e
    finally:
        st.close()


def test_v3_d4_expand_context_malformed_args_mixed_batch_and_invalid_handle_reason(
    tmp_path: Path,
) -> None:
    """Malformed args never crash; mixed batch preserves valid + per-item errors with reason."""
    repo, cache = _make_repo(
        tmp_path,
        "expand_err_repo",
        {
            "pkg/service.py": (
                "def process_order(order_id: str) -> str:\n"
                "    return order_id.strip()\n"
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
    srv, st = build_mcp_server(cfg)
    try:
        r_loc = handle_locate_bug(st, LocateBugArgs(query="process_order", paths=["."]))
        assert r_loc.is_error is False
        loc_txt = str(r_loc.content[0].text)
        assert "process_order" in loc_txt

        # Register one guaranteed valid handle to combine in a mixed batch.
        snap, status = st.open_snapshot(check_live=False)
        valid_h = st.register_handles(
            workspace_id=str(status["workspace_id"]),
            generation=snap.generation,
            snapshot_id=snap.snapshot_id,
            principal_id=None,
            entries=[
                (
                    "source_excerpt",
                    "pkg/service.py",
                    "src:pkg/service.py",
                    {"line_start": 1, "line_end": 2},
                )
            ],
        )[0]
        snap.close()

        t_exp = srv._tool_manager._tools["expand_context"]

        async def _run() -> None:
            # 1. text-only misuse gives actionable redirect to locate_bug / inspect_symbol.
            r_txt = await t_exp.fn(text="pkg/service.py")
            assert r_txt.is_error is True
            assert "locate_bug" in str(r_txt.content[0].text)

            # 2. Single short handle returns clean INVALID_INPUT (no uncaught ValidationError).
            r_short = await t_exp.fn(handle="x")
            assert r_short.is_error is True
            assert "INVALID_INPUT" in str(r_short.content[0].text)

            # 3. Inverted line_end < line_start returns clean INVALID_INPUT.
            r_inv = await t_exp.fn(handle=valid_h, line_start=10, line_end=2)
            assert r_inv.is_error is True
            assert "INVALID_INPUT" in str(r_inv.content[0].text)

            # 4. Mixed batch (valid + short malformed + nonexistent handle) preserves valid source
            #    AND surfaces per-item error reasons without crashing!
            r_mix = await t_exp.fn(ids=[valid_h, "x", "exp_nonexistent_bad"])
            assert r_mix.is_error is False
            mix_txt = str(r_mix.content[0].text)
            assert "def process_order" in mix_txt
            assert "INVALID_INPUT" in mix_txt
            assert "INVALID_HANDLE" in mix_txt
            assert "handle_unknown_or_expired" in mix_txt
            assert re.search(r"Handle:\s*exp_nonexistent_bad", mix_txt) is not None

        asyncio.run(_run())
    finally:
        st.close()


def test_v3_d5_source_classifier_jvm_prefix_tests_and_python_conftest() -> None:
    """JVM prefix `Test*.java`/`Test*.kt` and Python `conftest.py`/`tests.py` classify as TEST."""
    assert classify_source_path("TestUser.java") == SourceCategory.TEST
    assert classify_source_path("TestParser.kt") == SourceCategory.TEST
    assert classify_source_path("pkg/conftest.py") == SourceCategory.TEST
    assert classify_source_path("app/tests.py") == SourceCategory.TEST
    # Non-test production files starting with `Test` + lowercase remain PRODUCTION.
    assert classify_source_path("src/main/java/org/demo/Testable.java") == SourceCategory.PRODUCTION
    assert classify_source_path("src/main/java/org/demo/Parser.java") == SourceCategory.PRODUCTION
