"""Phase I & K regression tests: MCP tool reliability, handle minting, range security, & audit."""

from __future__ import annotations

import json
import re
from pathlib import Path

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_expand_context, handle_find_symbol, handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import ExpandContextArgs, FindSymbolArgs, LocateBugArgs


def _make_state(tmp_path: Path, files: dict[str, str]) -> tuple[Path, Path, MCPAppState]:
    ws = tmp_path / "repo"
    cache = tmp_path / "cache"
    ws.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        fp = ws / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    sync(ws, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))
    cfg = MCPServerConfig(
        workspace=ws,
        cache_dir=cache,
        v3_engine=True,
        v3_gnn_mode="adaptive",
        wire_format="markdown",
    )
    state = MCPAppState(cfg)
    return ws, cache, state


def _text_of(res) -> str:
    return str(getattr(res.content[0], "text", "")) if res.content else ""


def test_inspect_symbol_supports_dir_prefix_go_receiver_and_nearest_hints(tmp_path: Path) -> None:
    files = {
        "store/cache.go": (
            "package store\n\n"
            "type Cache struct{}\n\n"
            "func (c *Cache) MessagesAfterMarker(topic string) []string {\n"
            "    return []string{topic}\n"
            "}\n"
        ),
        "other/cache.go": (
            "package other\n\n"
            "type Cache struct{}\n\n"
            "func (c *Cache) MessagesAfterMarker(topic string) []string {\n"
            "    return nil\n"
            "}\n"
        ),
        ".env": "SECRET_KEY=topsecret123\n",
    }
    _ws, _cache, state = _make_state(tmp_path, files)
    try:
        # Trailing-slash directory prefix MUST succeed without UNAUTHORIZED_PATH!
        r_dir = handle_find_symbol(
            state, FindSymbolArgs(symbol="MessagesAfterMarker", path_hint="store/")
        )
        assert not r_dir.is_error
        t_dir = _text_of(r_dir)
        assert "Symbol: found |" in t_dir
        assert "store/cache.go" in t_dir

        # Go pointer receiver syntax `(*Cache).MessagesAfterMarker` resolves accurately
        r_go = handle_find_symbol(
            state, FindSymbolArgs(symbol="(*Cache).MessagesAfterMarker", path_hint="store/")
        )
        assert not r_go.is_error
        assert "MessagesAfterMarker" in _text_of(r_go)
        assert "store/cache.go" in _text_of(r_go)

        # Genuinely absent symbol returns honest `not_found` with `Nearest:` (never substituted!)
        r_miss = handle_find_symbol(
            state, FindSymbolArgs(symbol="MessagesAfterMark", path_hint="store/")
        )
        t_miss = _text_of(r_miss)
        assert "Symbol: not_found" in t_miss
        assert "Nearest:" in t_miss
        assert "MessagesAfterMarker" in t_miss

        # Path traversal & secret hints remain strictly blocked!
        r_trav = handle_find_symbol(
            state, FindSymbolArgs(symbol="MessagesAfterMarker", path_hint="../outside/")
        )
        assert r_trav.is_error
        r_sec = handle_find_symbol(
            state, FindSymbolArgs(symbol="SECRET_KEY", path_hint=".env")
        )
        assert r_sec.is_error
    finally:
        state.close()


def test_locate_bug_mints_live_handles_persists_gnn_audit_and_expands_safely(
    tmp_path: Path,
) -> None:
    # Build a multi-file fixture large enough to produce candidate map handles + GNN audit!
    long_filler = "\n".join(f"    x += {i}" for i in range(1, 55))
    files = {
        "srv/replay.go": (
            "package srv\n\n"
            "const selectAfterMarkerQuery = `\n"
            "SELECT id, ts, body FROM events WHERE topic = ?1 AND ts >= ?3 AND id <> ?2\n"
            "`\n\n"
            "func ReplayAfterMarker(topic string, markerID int64, ts int64) error {\n"
            "    _, err := db.Query(selectAfterMarkerQuery, topic, markerID, ts)\n"
            "    return err\n"
            "}\n"
        ),
        "srv/extra_helper.go": (
            "package srv\n\n"
            "func BuildReplayWindow(topic string) int {\n"
            "    x := 0\n"
            f"{long_filler}\n"
            "    return x\n"
            "}\n"
        ),
        "web/client.js": (
            "export class Client {\n"
            "  reconnect() {\n"
            "    this.ws = new WebSocket('/stream?cursor=' + this.cursor);\n"
            "  }\n"
            "}\n"
        ),
        ".env": "API_TOKEN=super_secret_token_999\n",
    }
    ws, cache, state = _make_state(tmp_path, files)
    try:
        r_loc = handle_locate_bug(
            state,
            LocateBugArgs(
                query=(
                    "After WebSocket reconnect with cursor, duplicate events are replayed "
                    "from the same second in SQL cache."
                ),
                budget="balanced",
            ),
        )
        assert not r_loc.is_error
        md = _text_of(r_loc)
        assert "Evidence:" in md

        # Phase K: verify persistent local redacted JSONL GNN audit record!
        audit_file = cache / "v3_diagnostics.jsonl"
        assert audit_file.is_file(), "Expected v3_diagnostics.jsonl audit file"
        rec = json.loads(audit_file.read_text(encoding="utf-8").strip().splitlines()[-1])
        assert rec["gnn_mode"] == "adaptive"
        assert rec["torch_imported"] is False
        assert "gnn_executed" in rec
        assert "effective_weight" in rec
        # Internal audit details must NOT leak into LLM-visible Markdown
        assert "gnn_candidates_count" not in md
        assert "effective_weight" not in md

        # Phase I: if any `exp_...` handles were minted in Candidates:, expanding them works!
        minted_handles = re.findall(r"\[(exp_[A-Za-z0-9_-]+)\]", md)
        if minted_handles:
            r_exp_h = handle_expand_context(state, ExpandContextArgs(handle=minted_handles[0]))
            assert not r_exp_h.is_error
            assert "INVALID_HANDLE" not in _text_of(r_exp_h)

        # Safe workspace-relative range expansion works cleanly
        r_range = handle_expand_context(
            state, ExpandContextArgs(handle="srv/replay.go:L1-L10")
        )
        assert not r_range.is_error
        assert "ReplayAfterMarker" in _text_of(r_range)

        # Traversal, absolute paths, secrets, and invalid handles are strictly rejected!
        for bad in ("../etc/passwd:L1-L5", "/etc/passwd:L1-L5", ".env:L1-L5", "exp_nonexistent999"):
            r_bad = handle_expand_context(state, ExpandContextArgs(handle=bad))
            assert r_bad.is_error, f"Expected error for {bad!r}"

        # Live disk edit triggers honest STALE_HANDLE on subsequent range expansion!
        (ws / "srv" / "replay.go").write_text(
            "// edited on disk\n" + (ws / "srv" / "replay.go").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        r_stale = handle_expand_context(
            state, ExpandContextArgs(handle="srv/replay.go:L1-L10")
        )
        assert r_stale.is_error
        assert "STALE" in _text_of(r_stale)
    finally:
        state.close()
