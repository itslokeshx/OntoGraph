# OntoGraph V2 — Phase L Client Detection & Capability Matrix

**Branch:** `v2` (baseline `eeca09e`)  
**Evaluation host:** Linux `x86_64`, Python `3.12.3`, SQLite `3.45.1`, `opencode v2.6.6`, `uv` isolated tool environment  
**Policy:** Detection checks only `PATH` binaries and standard OS configuration directories (never scans the user filesystem). Unsupported native output-interception APIs are stated honestly in plain English without `Tier 1/2/3` jargon or false claims.

## 1. Locally Detected Agents on This Evaluation Machine

Detected directly by `detect_installed_clients()` during Phase L benchmarking ([`phase_l_onboarding_results.json`](phase_l_onboarding_results.json)):

| Agent | Detection Reason | Native Automatic Terminal Optimization | Plain-English Capability Summary Shown in Setup |
| --- | --- | --- | --- |
| **OpenCode** | `binary:opencode` | Supported (`execute.after` plugin) | `Code intelligence + automatic output optimization` |
| **Google Antigravity** | `binary:agy` | Unsupported | `Code intelligence (automatic terminal optimization unavailable)` |
| **VS Code / Copilot** | `binary:code` | Unsupported | `Code intelligence (automatic terminal optimization unavailable)` |
| **OpenAI Codex** | `binary:vscode-codex` | Unsupported | `Code intelligence (automatic terminal optimization unavailable)` |

## 2. Full Supported Client Matrix (13 Agents)

| Client ID | Display Name | Detection Hints (No Filesystem Scan) | Config Target(s) | Instruction Block | Native Output Hook Mechanism | Verification Level (Phase L) |
| --- | --- | --- | --- | --- | --- | --- |
| `opencode` | OpenCode | `opencode`, `~/.config/opencode`, `~/.opencode` (honors `XDG_CONFIG_HOME`) | `opencode.json` / `~/.config/opencode/opencode.json` (`mcp.servers`) | `AGENTS.md` | `ctx.tool.hook('execute.after')` ES plugin | **LIVE-VERIFIED** (`opencode v2.6.6` isolated `uv tool install`: `RESTART_REQUIRED` -> `READY`, `✓ ontograph  connected`; Phase K 6/6 live LLM checks; Phase H mock SSE delivery) |
| `claude-code` | Claude Code | `claude`, `~/.claude` | `.mcp.json` / `~/.claude.json` (`mcpServers`) | `CLAUDE.md` | `PostToolUse:hookSpecificOutput.updatedToolOutput` | **Config + hook unit-tested** (JSONC merge, permission/hook preservation, idempotency, rollback verified in Phase L tests; binary absent locally -> runtime **UNVERIFIED**) |
| `antigravity` | Google Antigravity | `agy`, `antigravity`, `~/.gemini/config` | `~/.gemini/config/mcp_config.json` (`mcpServers`) | `GEMINI.md` | Unsupported (`PostToolUse` omits tool output) | **Config + CLI fallback verified** (historical v1 live headless `agy` A/B verified; v2 interactive GUI **UNVERIFIED**) |
| `vscode` | VS Code / Copilot | `code`, `code-insiders`, `~/.vscode`, `~/.copilot`, `~/Library/Application Support/Code`, `%APPDATA%\Code` | `.vscode/mcp.json` (`servers`) / `~/.copilot/mcp-config.json` (`mcpServers`) | `.github/copilot-instructions.md` | Unsupported (`postToolUse` cannot replace output) | **Config + subprocess verified** (Phase L setup/plain-text/unsupported-hook fallback tested; Copilot GUI LLM turn **UNVERIFIED**) |
| `codex` | OpenAI Codex | `codex`, `~/.codex`, VS Code `openai.chatgpt-*` extension binary | `.codex/config.toml` / `~/.codex/config.toml` (`mcp_servers`) | `AGENTS.md` | Unsupported (`PostToolUse` omits `updatedToolOutput`) | **Config-CLI verified** (Phase K `codex mcp list` check + Phase L fallback check; live LLM turn **UNVERIFIED**) |
| `cursor` | Cursor | `cursor`, `~/.cursor`, `~/Library/Application Support/Cursor`, `%APPDATA%\Cursor` | `.cursor/mcp.json` / `~/.cursor/mcp.json` (`mcpServers`) | `.cursor/rules/ontograph.mdc` | Unsupported (`afterShellExecution` observational only) | **Config/schema verified only** (binary absent locally -> **UNVERIFIED**) |
| `gemini-cli` | Gemini CLI | `gemini`, `~/.gemini/settings.json` | `.gemini/settings.json` / `~/.gemini/settings.json` (`mcpServers`) | `GEMINI.md` | Unsupported (`AfterTool` `additionalContext` only) | **Config/schema verified only** (binary absent locally -> **UNVERIFIED**) |
| `windsurf` | Windsurf | `windsurf`, `~/.codeium/windsurf` | `~/.codeium/windsurf/mcp_config.json` (`mcpServers`) | `.windsurfrules` | Unsupported (`post_run_command` observational only) | **Config/schema verified only** (**UNVERIFIED**) |
| `cline` | Cline | `~/.cline`, `~/Documents/Cline` | `~/.cline/data/settings/cline_mcp_settings.json` (`mcpServers`) | `.clinerules` | Unsupported (`PostToolUse` `contextModification` only) | **Config/schema verified only** (**UNVERIFIED**) |
| `roo-code` | Roo Code | `~/.roo` | `.roo/mcp.json` (`mcpServers`) | `.roorules` | Unsupported (no native post-tool hook API) | **Config/schema verified only** (**UNVERIFIED**) |
| `jetbrains` | JetBrains AI | `~/.config/JetBrains`, `~/Library/Application Support/JetBrains` | Manual paste in JetBrains AI MCP settings | `AGENTS.md` | Unsupported (no native post-tool hook API) | **Manual snippet only** (**UNVERIFIED**) |
| `devin` | Devin / Cloud | Manual selection (no local binary check) | `.devin/mcp_config.local.json` (`mcpServers`) | `AGENTS.md` | `PostToolUse:hookSpecificOutput.updatedToolOutput` (`.devin/hooks.v1.json`) | **Config + hook unit-tested** (cloud runtime **UNVERIFIED**) |
| `generic` | Generic MCP | Manual selection (`8` in interactive menu) | `mcp.json` (`mcpServers`) | `AGENTS.md` | Unsupported (generic MCP only) | **Protocol-verified** (`mcp==2.4.1` Client STDIO + loopback HTTP; isolated `uv tool install` verified in Phase L) |
| CLI-only (`0`) | Local terminal only | Always offered as `0` | None (zero editor files modified) | None | Manual CLI (`ontograph run -- <cmd>`) | **Verified** (`15,273 B -> 619 B`, `-95.95%`, exit code `1` preserved in isolated wheel run) |

## 3. Connection State Semantics (L.11)

`ontograph setup` and `ontograph status` enforce strict truthfulness:

| State | Meaning |
| --- | --- |
| `CONFIGURED` | Client config written; runtime handshake skipped (`--skip-handshake`) or not yet confirmed. |
| `RUNTIME_VERIFIED` | Local STDIO subprocess handshake passed (`3` tools, `<= 1,900 B` wire schema), no client config file written (e.g., manual client). |
| `RESTART_REQUIRED` | Client config written AND local STDIO subprocess handshake passed, **no live host PID observed yet** (setup probe sets `ONTOGRAPH_SETUP_PROBE=1` and is strictly excluded from `connections.json`). |
| `READY` | A live non-probe host agent PID connected over MCP AND the workspace index is `READY`. |
| `LIMITED` | A live non-probe host agent PID connected over MCP while background project preparation is still in progress. |
| `FAILED` | Missing/invalid config, failed runtime verification, or failed workspace indexing. |

## 4. Platform Verification Summary

| OS | Status | Notes |
| --- | --- | --- |
| **Linux (`x86_64`)** | **VERIFIED** | Full Phase L isolated wheel install, spaces/Unicode paths, plain-text ASCII mode, multi-repo switching, rollback, repair, live OpenCode `v2.6.6` `RESTART_REQUIRED -> READY`. |
| **macOS (Apple Silicon / Intel)** | **UNVERIFIED** | Actual APFS case-sensitivity probing (`is_case_insensitive_path`) + NFC normalization implemented and unit-tested via `monkeypatch`; native runner execution pending. |
| **Windows 11 (Native)** | **UNVERIFIED** | Drive-root/system-dir rejection, `%APPDATA%` detection hints, reparse-point guard, and strict CRLF `scripts/install.ps1` present; native PowerShell/NTFS execution pending. WSL2 Ubuntu is recommended until native verification completes. |
