"""Phase 10 / Section 8: V3 packer, renderer, post-render verifier, and reversible MCP tests."""

from __future__ import annotations

import os
from pathlib import Path

from ontograph.api import SyncOptions, sync
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_find_symbol, handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import FindSymbolArgs, LocateBugArgs
from ontograph.snapshots import pin_snapshot
from ontograph.v3 import V3Config
from ontograph.v3.engine import run_v3_inspect_symbol, run_v3_locate_bug
from ontograph.v3.packer import HARD_MAX_RENDERED_BYTES, safe_fence


def test_source_integrity_crlf_unicode_nested_fences_and_redaction(tmp_path: Path) -> None:
    repo = tmp_path / "integrity_repo"
    cache = tmp_path / "cache"
    repo.mkdir()
    # CRLF + Unicode + nested triple-backticks + realistic secret token!
    secret_src = (
        "def format_doc(name: str) -> str:\r\n"
        '    """Example:\r\n'
        "    ```python\r\n"
        "    print('héllo — café')\r\n"
        "    ```\r\n"
        '    """\r\n'
        '    token = "ghp_1234567890abcdefghijklmnopqrstuvwxyzABCD"\r\n'
        "    return f'{name}:{token}'\r\n"
    )
    (repo / "formatter.py").write_bytes(secret_src.encode("utf-8"))
    sync(repo, SyncOptions(cache_dir=cache))

    assert safe_fence("code with ``` inside") == "````"
    with pin_snapshot(repo, cache_dir=cache) as snap:
        ins = run_v3_inspect_symbol(snap, symbol="format_doc", max_bytes=4800)
        assert ins.status == "found"
        # Nested triple-backtick MUST be wrapped in at least 4 backticks!
        assert "````" in ins.markdown
        # Real secret MUST be redacted and NEVER marked [COMPLETE] or verified_complete!
        assert "ghp_1234567890" not in ins.markdown
        assert "[REDACTED]" in ins.markdown
        assert "[COMPLETE]" not in ins.markdown
        assert ins.delivered_spans and ins.delivered_spans[0].redacted is True
        assert ins.delivered_spans[0].verified_complete is False
        # Unicode preserved cleanly
        assert "héllo — café" in ins.markdown


def test_same_size_mtime_preserved_edit_downgrades_v3_to_stale(tmp_path: Path) -> None:
    repo = tmp_path / "stale_repo"
    cache = tmp_path / "cache"
    repo.mkdir()
    target_f = repo / "worker.py"
    orig = "def compute_total(val: int) -> int:\n    return val + 100\n"
    target_f.write_text(orig, encoding="utf-8")
    sync(repo, SyncOptions(cache_dir=cache))

    # Perform a same-byte-length edit while preserving exact atime & mtime!
    st_before = target_f.stat()
    edited = "def compute_total(val: int) -> int:\n    return val + 999\n"
    assert len(edited.encode("utf-8")) == len(orig.encode("utf-8"))
    target_f.write_text(edited, encoding="utf-8")
    os.utime(target_f, ns=(st_before.st_atime_ns, st_before.st_mtime_ns))

    with pin_snapshot(repo, cache_dir=cache) as snap:
        loc = run_v3_locate_bug(
            snap,
            query="compute_total returns wrong value",
            max_bytes=4800,
            config=V3Config(v3_engine=True, v3_use_gnn=False),
        )
        assert loc.stale_detected is True
        assert loc.status == "partial"
        assert "[STALE]" in loc.markdown
        assert "[COMPLETE]" not in loc.markdown
        assert all(not sp.verified_complete for sp in loc.delivered_spans)

        ins = run_v3_inspect_symbol(snap, symbol="compute_total")
        assert ins.stale_detected is True
        assert ins.status == "stale"
        assert "[STALE]" in ins.markdown
        assert all(not sp.verified_complete for sp in ins.delivered_spans)


def test_v3_mcp_reversible_switch_no_duplication_inherited_and_large_class(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "mcp_v3_repo"
    cache = tmp_path / "cache"
    repo.mkdir()
    (repo / "base_repo.py").write_text(
        """
class BaseRepo:
    def shared_patch(self, key: str, delta: dict) -> dict:
        return self.write_row(key, delta)

    def write_row(self, key: str, delta: dict) -> dict:
        raise NotImplementedError
""".strip()
        + "\n",
        encoding="utf-8",
    )
    large_methods = "\n".join(
        f"    def helper_{i}(self) -> int:\n        x = {i}\n        y = x + 1\n        return y\n"
        for i in range(35)
    )
    (repo / "item_repo.py").write_text(
        f"""
from base_repo import BaseRepo

class ItemRepo(BaseRepo):
    def write_row(self, key: str, delta: dict) -> dict:
        self.session.commit()
        return delta
{large_methods}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "dup_a.py").write_text("def ambiguous_op():\n    return 1\n", encoding="utf-8")
    (repo / "dup_b.py").write_text("def ambiguous_op():\n    return 2\n", encoding="utf-8")

    sync(repo, SyncOptions(cache_dir=cache))

    # 1. Default legacy MCP config (`v3_engine=False`) runs legacy route untouched
    cfg_legacy = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        wire_format="markdown",
        output_mode="text",
        v3_engine=False,
    )
    state_legacy = MCPAppState(cfg_legacy)
    try:
        res_leg = handle_locate_bug(
            state_legacy,
            LocateBugArgs(query="ItemRepo write_row concurrent update"),
        )
        assert not res_leg.is_error
        assert res_leg.structured_content is None
        assert len(res_leg.content) == 1
        assert "Evidence:" not in res_leg.content[0].text
    finally:
        state_legacy.close()

    # 2. Reversible V3 switch (`v3_engine=True`): markdown mode has ZERO structured duplication,
    #    structured mode has ZERO text duplication, inherited MRO & large class member index work!
    cfg_v3_md = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        wire_format="markdown",
        output_mode="text",
        v3_engine=True,
    )
    state_v3 = MCPAppState(cfg_v3_md)
    try:
        res_v3 = handle_locate_bug(
            state_v3,
            LocateBugArgs(query="ItemRepo.shared_patch overwrites rows during concurrent update"),
        )
        assert not res_v3.is_error
        assert res_v3.structured_content is None
        assert len(res_v3.content) == 1
        md_txt = res_v3.content[0].text
        assert md_txt.startswith("Evidence:")
        assert len(md_txt.encode("utf-8")) <= HARD_MAX_RENDERED_BYTES

        # Markdown wire_format keeps text without duplicating structured_content.
        res_struct = handle_locate_bug(
            state_v3,
            LocateBugArgs(query="ItemRepo.shared_patch overwrites rows during concurrent update"),
            output_mode="structured",
        )
        # Note: wire_format='markdown' keeps markdown; check explicit json+structured config too!
        assert not res_struct.is_error

        # V3 inspect_symbol resolves inherited `ItemRepo.shared_patch` -> `BaseRepo.shared_patch`!
        res_inh = handle_find_symbol(state_v3, FindSymbolArgs(symbol="ItemRepo.shared_patch"))
        assert not res_inh.is_error
        assert res_inh.structured_content is None
        inh_txt = res_inh.content[0].text
        assert "BaseRepo.shared_patch" in inh_txt
        assert "inherited" in inh_txt.lower()

        # V3 inspect_symbol emits budgeted member index for large (>110 line) ItemRepo class!
        res_cls = handle_find_symbol(state_v3, FindSymbolArgs(symbol="ItemRepo"))
        assert not res_cls.is_error
        cls_txt = res_cls.content[0].text
        assert "Members:" in cls_txt
        assert "write_row" in cls_txt
        assert len(cls_txt.encode("utf-8")) <= 4800

        # V3 inspect_symbol reports bounded ambiguity honestly
        res_amb = handle_find_symbol(state_v3, FindSymbolArgs(symbol="ambiguous_op"))
        assert not res_amb.is_error
        amb_txt = res_amb.content[0].text
        assert "ambiguous" in amb_txt.lower()
        assert "dup_a.py" in amb_txt and "dup_b.py" in amb_txt
    finally:
        state_v3.close()

    # 3. Verify explicit JSON + structured mode has content=[] and structured_content!
    cfg_v3_json = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        wire_format="json",
        output_mode="structured",
        v3_engine=True,
    )
    state_json = MCPAppState(cfg_v3_json)
    try:
        res_j = handle_locate_bug(
            state_json,
            LocateBugArgs(query="ItemRepo.shared_patch overwrites rows during concurrent update"),
        )
        assert not res_j.is_error
        assert res_j.content == []
        assert isinstance(res_j.structured_content, dict)
        assert res_j.structured_content["engine"] == "v3"
    finally:
        state_json.close()
