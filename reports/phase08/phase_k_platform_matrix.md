# OntoGraph V2 — Phase K Cross-Platform Compatibility Matrix

**Branch:** `v2` (baseline `19679c6`)  
**Evaluation host:** Linux `7.0.0-56-generic` `x86_64`, Python `3.12.3`, SQLite `3.45.1`, `opencode v2.6.6`, `uv` isolated tool environment  
**Policy:** A mocked path check or generated config is **never** treated as proof of native OS or IDE compatibility. Untested native OS runners are explicitly labeled **UNVERIFIED**.

## 1. Operating System Matrix

| Capability | Linux (`x86_64`, Python 3.12.3) | Windows 11 (Native) | macOS (Apple Silicon / Intel) |
| --- | --- | --- | --- |
| Clean isolated `uv tool install` from local wheel | **VERIFIED** (`env -i`, arbitrary cwd `/tmp`, `719.92 KiB` wheel) | **UNVERIFIED** (no native runner) | **UNVERIFIED** (no native runner) |
| Existing installation upgrade / idempotency / repair | **VERIFIED** (`test_k9_*`: corrupted JSON, deleted plugin, cache wipe) | **UNVERIFIED** | **UNVERIFIED** |
| Nonstandard `XDG_CONFIG_HOME` / `XDG_STATE_HOME` / `XDG_CACHE_HOME` | **VERIFIED** (`setup_ux._resolve_home_rel`, `default_state_root`) | N/A (`%APPDATA%` / `%LOCALAPPDATA%` code present; **UNVERIFIED**) | N/A (`~/Library/Application Support` code present; **UNVERIFIED**) |
| Paths containing spaces & Unicode (`proj café テスト`) | **VERIFIED** (`test_k5_*`) | **UNVERIFIED** (Unicode usernames / NTFS dirs untested natively) | **UNVERIFIED** (NFC/case logic unit-tested via monkeypatch only) |
| Drive-letter / backslash / traversal rejection | **VERIFIED** (`normalize_relative_path` rejects `C:\`, `D:/`, `a\b`, `../`, NUL) | **UNIT-TESTED ONLY** | **UNIT-TESTED ONLY** |
| Case-insensitive filesystem & Unicode normalization | POSIX case-sensitive verified | `os.path.normcase` branch present; **UNVERIFIED** natively | NFC + `.lower()` added in `config.py` / `workspace.py`; **UNIT-TESTED** (`monkeypatch`) |
| Symlinks / NTFS junctions / reparse points | **VERIFIED** (`O_NOFOLLOW`, `WorkspaceJail` blocks escaping symlinks) | `FILE_ATTRIBUTE_REPARSE_POINT` guard present; **UNVERIFIED** natively | **UNVERIFIED** natively |
| Restricted filesystem permissions (read-only cache dir) | **VERIFIED** (graceful `OSError`/`PermissionError`) | **UNVERIFIED** | **UNVERIFIED** |
| PowerShell installer (`scripts/install.ps1`) quoting & CRLF | Strict CRLF verified (`11,214 B`, `0` bare LF) | **UNVERIFIED** (not executed on PowerShell/Windows) | N/A |
| `uv tool` durable executable resolution | **VERIFIED** | **UNVERIFIED** | **UNVERIFIED** |
| Process cancellation (query + indexing) | **VERIFIED** (`IndexCancelledError`, no `READY` publish) | **UNVERIFIED** | **UNVERIFIED** |
| File locking & SQLite WAL concurrency | **VERIFIED** (`writer.lock`, WAL, busy timeout, crash recovery) | **UNVERIFIED** (Windows mandatory file locks untested) | **UNVERIFIED** |
| Multiple simultaneous agent sessions & workspace isolation | **VERIFIED** (`test_k6_*`, Phase I ledger tests) | **UNVERIFIED** | **UNVERIFIED** |
| STDIO MCP initialization & wire framing | **VERIFIED** (`env -i` subprocess: `3` tools, `1,605 B` result / `1,639 B` envelope) | **UNVERIFIED** natively | **UNVERIFIED** natively |
| Incremental indexing (body & structural edits) | **VERIFIED** (`84.4 ms` body / `176.5 ms` structural on 1,050 files) | **UNVERIFIED** natively | **UNVERIFIED** natively |

## 2. Existing CI Workflow Coverage

- [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml): `ubuntu-latest` × Python `3.11`, `3.12` (`uv sync --locked --extra dev --extra mcp`, `ruff check`, `mypy`, `pytest -q`) + Website `Node 22` (`npm ci`, `npm run typecheck`, `npm run build`).
- [`.github/workflows/mcp-compat.yml`](../../.github/workflows/mcp-compat.yml): `[ubuntu-latest, macos-latest, windows-latest]` × Python `3.11`, `3.12` running `tests/phase04/test_mcp_server.py` on `workflow_dispatch` and PRs touching MCP/packaging paths.
  - Note: Local Phase K execution cannot run GitHub Actions `macos-latest` or `windows-latest` runners, and `.github/workflows/mcp-compat.yml` does not yet exercise `tests/phase08/test_phase_k_production_readiness.py` or `scripts/install.ps1` end-to-end. No external CI services were added without owner approval.

## 3. Host Agent / Editor Matrix

| Client | MCP Config | Native Terminal Output Hook | Verification Level (Phase K) |
| --- | --- | --- | --- |
| **OpenCode `v2.6.6`** | `opencode.json` (`mcp.servers`) | `plugin:ctx.tool.hook('execute.after')` | **LIVE-VERIFIED** (mock SSE + 6 real LLM trials on `opencode/mimo-v2.6-flash-free`: 2/2 non-trivial invoked `locate_bug` via Code Mode, 1/1 trivial skipped, 6/6 solved) |
| **Google Antigravity (`agy`)** | `~/.gemini/config/mcp_config.json` | Unsupported (`PostToolUse` omits tool output) | **Historical v1 live A/B verified** (`GEMINI.md` + MCP); v2 interactive GUI untested |
| **VS Code / Copilot** | `.vscode/mcp.json` / `~/.copilot/mcp-config.json` | Unsupported (`postToolUse` cannot replace output) | **Config + subprocess verified**; GUI LLM turn **UNVERIFIED** |
| **OpenAI Codex** | `~/.codex/config.toml` | Unsupported (`PostToolUse` lacks `updatedToolOutput`) | **Config-CLI verified**; live LLM turn **UNVERIFIED** |
| **Claude Code** | `.mcp.json` / `~/.claude.json` | Config generated (`PostToolUse:updatedToolOutput`) | **Config/hook unit-tested**; binary absent locally (**UNVERIFIED**) |
| **Devin / Cloud** | `.devin/mcp_config.local.json` | Config generated (`PostToolUse:updatedToolOutput`) | **Config/hook unit-tested**; cloud runtime **UNVERIFIED** |
| **Cursor, Gemini CLI, Windsurf, Cline, Roo Code, JetBrains AI** | Generated JSON/rules | Unsupported | **Schema/docs-verified only** (**UNVERIFIED** in vendor binary) |
| **Generic MCP (`2025-11-25` & `2026-07-28`)** | `mcp.json` | N/A | **Protocol-verified** (`mcp==2.4.1` Client over STDIO + loopback HTTP) |

## 4. Platform Changes Made in Phase K

1. [`src/ontograph/config.py`](../../src/ontograph/config.py): Added `default_state_root()` (`ONTOGRAPH_STATE_DIR` > `XDG_STATE_HOME` > `XDG_CONFIG_HOME` > cache sibling > `%APPDATA%` / `~/Library/Application Support` / `~/.local/state`) and macOS NFC + case folding in `workspace_id_for()`.
2. [`src/ontograph/workspace.py`](../../src/ontograph/workspace.py): Added macOS NFC + case folding in `_norm_cmp()`.
3. [`src/ontograph/setup_ux.py`](../../src/ontograph/setup_ux.py): Added `_resolve_home_rel()` so `~/.config/...` targets honor `XDG_CONFIG_HOME` on POSIX hosts (used across setup, rollback, and disconnect).
4. [`src/ontograph/index/pipeline.py`](../../src/ontograph/index/pipeline.py): Guarded `forkserver` `ProcessPoolExecutor` on an existing `__main__.__file__` so invocations from stdin/REPL fall back cleanly to `ThreadPoolExecutor`.
