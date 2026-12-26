from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from ontograph.config import IndexPolicy
from ontograph.context_packing.markdown_renderer import render_pack_markdown
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import (
    handle_find_symbol,
    handle_locate_bug,
    handle_trace_dependencies,
)
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import FindSymbolArgs, LocateBugArgs, TraceDependenciesArgs


def _est_bpe_tokens(text: str) -> int:
    toks = re.findall(r'\\n|\\r|\\t|\\"|\\\\|[A-Za-z_][A-Za-z0-9_]*|\d+|[^\sA-Za-z0-9_]', text)
    return sum(
        ((len(t) + 5) // 6) if len(t) > 7 and t.replace("_", "").isalnum() else 1 for t in toks
    )


def _make_sample_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "billing.py").write_text(
        "\n".join(
            [
                "def validate_coupon_code(code: str) -> bool:",
                "    if not code or len(code) < 4:",
                "        return False",
                "    return code.startswith('SAVE')",
                "",
                "def apply_coupon_discount(total_cents: int, code: str) -> int:",
                "    if not validate_coupon_code(code):",
                "        raise ValueError('invalid coupon code')",
                "    discount = int(total_cents * 0.25)",
                "    return max(0, total_cents - discount)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (repo / "checkout.py").write_text(
        "\n".join(
            [
                "from billing import apply_coupon_discount",
                "",
                "def finalize_order(subtotal: int, coupon: str) -> dict:",
                "    final_amount = apply_coupon_discount(subtotal, coupon)",
                "    return {'charged': final_amount, 'coupon': coupon}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    cache = tmp_path / "cache"
    sync_workspace(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))
    return repo, cache


def test_markdown_wire_format_saves_tokens_and_strips_json_escapes(tmp_path: Path) -> None:
    repo, cache = _make_sample_repo(tmp_path)
    cfg_json = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        auto_index=False,
        live_sync=False,
        output_mode="text",
        wire_format="json",
        default_bug_mode="light",
    )
    cfg_md = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        auto_index=False,
        live_sync=False,
        output_mode="text",
        wire_format="markdown",
        default_bug_mode="light",
    )
    st_j = MCPAppState(cfg_json)
    st_m = MCPAppState(cfg_md)
    try:
        r_j = handle_locate_bug(
            st_j, LocateBugArgs(query="apply_coupon_discount invalid coupon code", budget="deep")
        )
        r_m = handle_locate_bug(
            st_m, LocateBugArgs(query="apply_coupon_discount invalid coupon code", budget="deep")
        )
        txt_j = r_j.content[0].text
        txt_m = r_m.content[0].text
        assert txt_j.startswith("{")
        assert txt_m.startswith("# Bug Localization")
        assert "COMPLETE FILE" in txt_m
        assert "```python" in txt_m
        assert "\\n" not in txt_m
        assert '"anc_ret"' not in txt_m
        assert '"tcap"' not in txt_m
        tok_j = _est_bpe_tokens(txt_j)
        tok_m = _est_bpe_tokens(txt_m)
        assert tok_m <= int(tok_j * 0.78), f"expected >=22% token cut, got {tok_j} -> {tok_m}"
        rendered = render_pack_markdown(json.loads(txt_j))
        norm_a = re.sub(r"exp_[A-Za-z0-9_-]+", "exp_HANDLE", rendered)
        norm_b = re.sub(r"exp_[A-Za-z0-9_-]+", "exp_HANDLE", txt_m)
        assert norm_a == norm_b
    finally:
        st_j.close()
        st_m.close()


def test_cross_tool_antichurn_and_session_isolation(tmp_path: Path) -> None:
    repo, cache = _make_sample_repo(tmp_path)
    cfg = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        auto_index=False,
        live_sync=False,
        output_mode="text",
        wire_format="markdown",
        default_bug_mode="light",
    )
    st = MCPAppState(cfg)
    try:
        lb1 = handle_locate_bug(
            st,
            LocateBugArgs(query="apply_coupon_discount invalid coupon code", budget="deep"),
            session_scope="sess:A",
        )
        assert "def apply_coupon_discount" in lb1.content[0].text

        fs_dup = handle_find_symbol(
            st,
            FindSymbolArgs(symbol="apply_coupon_discount"),
            session_scope="sess:A",
        )
        assert "ALREADY DELIVERED" in fs_dup.content[0].text
        assert "def apply_coupon_discount" not in fs_dup.content[0].text

        fs_other_session = handle_find_symbol(
            st,
            FindSymbolArgs(symbol="apply_coupon_discount"),
            session_scope="sess:B",
        )
        assert "def apply_coupon_discount" in fs_other_session.content[0].text
        assert "ALREADY DELIVERED" not in fs_other_session.content[0].text

        tr1 = handle_trace_dependencies(
            st,
            TraceDependenciesArgs(target="apply_coupon_discount", direction="both"),
            session_scope="sess:A",
        )
        tr2 = handle_trace_dependencies(
            st,
            TraceDependenciesArgs(target="apply_coupon_discount", direction="both"),
            session_scope="sess:A",
        )
        if "finalize_order" in tr1.content[0].text:
            assert "already delivered" in tr2.content[0].text.lower()

        lb_repeat = handle_locate_bug(
            st,
            LocateBugArgs(query="apply_coupon_discount invalid coupon code", budget="deep"),
            session_scope="sess:A",
        )
        assert "repeat_query_already_delivered_spans_omitted" in lb_repeat.content[0].text
        assert "def apply_coupon_discount" not in lb_repeat.content[0].text
    finally:
        st.close()


def test_warm_index_serves_immediately_while_lifecycle_reconciling(tmp_path: Path) -> None:
    repo, cache = _make_sample_repo(tmp_path)
    cfg = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        auto_index=False,
        live_sync=False,
        output_mode="text",
        wire_format="json",
        default_bug_mode="light",
    )
    st = MCPAppState(cfg)
    try:
        st.lifecycle.initial_done.clear()
        res = handle_locate_bug(st, LocateBugArgs(query="apply_coupon_discount"))
        doc = json.loads(res.content[0].text)
        assert doc["st"] == "OK"
    finally:
        st.close()


def test_shared_stdio_repeats_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    from ontograph.mcp.client_configs import generate_client_config

    repo, cache = _make_sample_repo(tmp_path)
    cfg = generate_client_config("antigravity", repo)
    env = json.loads(cfg.content)["mcpServers"]["ontograph"]["env"]
    monkeypatch.setenv("ONTOGRAPH_SHARED_STDIO", env["ONTOGRAPH_SHARED_STDIO"])
    st = MCPAppState(
        MCPServerConfig(
            workspace=repo,
            cache_dir=cache,
            auto_index=False,
            live_sync=False,
            output_mode="text",
            wire_format="markdown",
            default_bug_mode="light",
        )
    )
    try:
        args = LocateBugArgs(query="apply_coupon_discount invalid coupon code", budget="deep")
        for _ in range(2):
            result = handle_locate_bug(st, args, session_scope="stdio:shared")
            assert "def apply_coupon_discount" in result.content[0].text
        symbol = handle_find_symbol(
            st, FindSymbolArgs(symbol="apply_coupon_discount"), session_scope="stdio:shared"
        )
        assert "def apply_coupon_discount" in symbol.content[0].text
    finally:
        st.close()
