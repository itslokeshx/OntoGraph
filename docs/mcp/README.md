# OntoGraph MCP Compatibility Matrix

All clients connect to **one universal OntoGraph MCP server** (`ontograph serve`) supporting both **`compact`** (3 tools, `1,636 B` `tools/list` result / `1,670 B` JSON-RPC envelope `<= 1,900 B`) and **`full`** (7 tools, `4,135 B` result / `4,169 B` envelope) profiles plus Token-Native Markdown (`--wire-format markdown`, `4,800 B` balanced target / `<= 9,800 B` inline ceiling). Only the client config differs (`ontograph mcp-config --client <id> --workspace <path>`).

| Client | `mcp-config` ID | Default Config Path | Root Key / Format | Primary Transport | Verification Status |
| --- | --- | --- | --- | --- | --- |
| **Generic MCP SDK v2 (`2026-07-28`)** | `generic` | `mcp.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Protocol + Conformance-tested** (`mcp==2.4.0` + `@modelcontextprotocol/conformance@0.2.0`: `32/32` applicable checks) |
| **Generic MCP Legacy (`2025-11-25`)** | `generic` | `mcp.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Protocol + Conformance-tested** (`tools-list` `3/3`, `dns-rebinding-protection` `2/2`; `output_mode="text"` tested) |
| **Google Antigravity (`agy`)** | `antigravity` | `~/.gemini/config/mcp_config.json` | `mcpServers` (JSON, `"disabled": false`) | `stdio`, `streamable-http` | **Live headless A/B verified** (`agy` CLI + `gemini-helium-medium`, `compact` + `markdown` + `GEMINI.md` rules: Call-1 pickup across all tested unguided runs, matched baseline task correctness across `sqlalchemy`, `nestjs`, `PostHog`; interactive GUI untested) |
| **OpenCode** | `opencode` | `opencode.json` | `mcp.servers.<name>` (`type: "local"` / `"remote"`) | `stdio`, `streamable-http` | **Live-verified (MCP + plugin + real LLM)** (`opencode v2.6.6`: MCP + native `execute.after` plugin verified end-to-end across Phase J/K/P/P.2/P.3; paired `gpt-6-luna` receipts archived in `results/`) |
| **VS Code / GitHub Copilot** | `vscode` | `.vscode/mcp.json` *(portable: `~/.copilot/mcp-config.json`)* | `servers` / `mcpServers` | `stdio`, `streamable-http` | **Partially verified** (`1.151.1` installed; `--add-mcp` & `vscode:mcp/install` supported; GUI LLM turn untested) |
| **OpenAI Codex** | `codex` | `~/.codex/config.toml` | `[mcp_servers.ontograph]` (TOML) | `stdio`, `streamable-http` | **Config-CLI verified** (`codex-cli 0.179.0`: exact TOML match, `enabled`; LLM turn untested) |
| **Cursor** | `cursor` | `.cursor/mcp.json` or `~/.cursor/mcp.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not GUI-tested here)* |
| **Claude Code** | `claude-code` | `.mcp.json` / `~/.claude.json` (`claude mcp add`) | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not CLI-tested here)* |
| **Gemini CLI** | `gemini-cli` | `~/.gemini/settings.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not CLI-tested here)* |
| **Windsurf** | `windsurf` | `~/.codeium/windsurf/mcp_config.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not GUI-tested here)* |
| **Cline** | `cline` | `~/.cline/data/settings/cline_mcp_settings.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not GUI-tested here)* |
| **Roo Code** | `roo-code` | `.roo/mcp.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not GUI-tested here)* |
| **JetBrains AI Assistant** | `jetbrains` | Settings \| Tools \| AI Assistant \| MCP | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not IDE-tested here)* |
| **Devin / Cloud Agents** | `devin` | `.devin/mcp_config.local.json` | `mcpServers` (JSON) | `streamable-http` *(or `stdio` in container)* | **Documentation-verified** *(cannot reach private `127.0.0.1`)* |
| **Legacy SSE-only clients** | — | — | — | `sse` | **Unsupported by default** (`streamable-http` / `stdio` only) |

## Honesty Note on Status Labels
- **Live headless A/B verified:** Executed end-to-end automated blind A/B runs with token/latency/correctness receipts ([`phase07_final_report.md`](../../reports/phase07_universal/phase07_final_report.md)).
- **Protocol-tested:** Exercised end-to-end with `mcp==2.4.0` clients over STDIO and loopback Streamable HTTP in `tests/phase04/test_mcp_server.py`.
- **Documentation-verified:** Config schema checked against official docs; not yet smoke-tested inside the vendor's binary/GUI.
- **Native Windows / macOS:** Native `ubuntu-latest`, `windows-latest`, and `macos-latest` CI smoke plus isolated wheel/sdist E2E with live bundled `compact_gnn` passed in `publish.yml` (`52012766191`); WSL2 is still recommended on Windows for full POSIX symlink/TOCTOU parity, and interactive Windows/macOS desktop IDE sessions are untested.

See [`clients.md`](clients.md) for setup instructions and `--install-rules` targets.
