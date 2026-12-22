# OntoGraph MCP Compatibility Matrix

All clients connect to **one universal OntoGraph MCP server** (`ontograph serve`); only the client connection config differs (`ontograph mcp-config --client <id> --workspace <path>`).

| Client | `mcp-config` ID | Default Config Path | Root Key / Format | Primary Transport | Verification Status |
| --- | --- | --- | --- | --- | --- |
| **Generic MCP SDK v2 (`2026-07-28`)** | `generic` | `mcp.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Protocol-tested** (`mcp==2.4.0` automated tests) |
| **Generic MCP Legacy Handshake (`2025-11-25`)** | `generic` | `mcp.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Protocol-tested** (`mode="legacy"` automated tests; `output_mode="text"` also tested for `2025-03-26`-style text-only adapters) |
| **VS Code / GitHub Copilot** | `vscode` | `.vscode/mcp.json` *(portable: `~/.copilot/mcp-config.json` / `.mcp.json`)* | `servers` (VS Code) / `mcpServers` (portable) | `stdio`, `streamable-http` | **Documentation-verified** *(not GUI-tested here)* |
| **Cursor** | `cursor` | `.cursor/mcp.json` or `~/.cursor/mcp.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not GUI-tested here)* |
| **Google Antigravity** | `antigravity` | `mcp_config.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not UI-tested here)* |
| **Google Gemini CLI** | `gemini-cli` | `~/.gemini/settings.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not CLI-tested here)* |
| **OpenCode** | `opencode` | `opencode.json` | `mcp` (`type: "local"`, `command: [...]` array / `type: "remote"`) | `stdio`, `streamable-http` | **Documentation-verified** *(not CLI-tested here)* |
| **Claude Code** | `claude-code` | `.mcp.json` / `~/.claude.json` (`claude mcp add`) | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not CLI-tested here)* |
| **OpenAI Codex** | `codex` | `~/.codex/config.toml` | `[mcp_servers.ontograph]` (TOML) | `stdio`, `streamable-http` | **Documentation-verified** *(not CLI-tested here)* |
| **Windsurf** | `windsurf` | `~/.codeium/windsurf/mcp_config.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not GUI-tested here)* |
| **Cline** | `cline` | `~/.cline/data/settings/cline_mcp_settings.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not GUI-tested here)* |
| **Roo Code** | `roo-code` | `.roo/mcp.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not GUI-tested here)* |
| **JetBrains AI Assistant** | `jetbrains` | Settings \| Tools \| AI Assistant \| MCP | `mcpServers` (JSON, `type: "streamable-http"` for HTTP) | `stdio`, `streamable-http` | **Documentation-verified** *(not IDE-tested here)* |
| **Devin / Cloud Agents** | `devin` | `.devin/mcp_config.json` | `mcpServers` (JSON) | `streamable-http` *(or `stdio` inside agent container)* | **Documentation-verified** *(cannot reach private `127.0.0.1`)* |
| **Legacy SSE-only clients** | — | — | — | `sse` | **Unsupported by default** (not enabled; modern `streamable-http` / `stdio` only) |

## Honesty Note on Status Labels
- **Protocol-tested:** Exercised end-to-end with real `mcp==2.4.0` clients over both STDIO subprocess and live loopback Streamable HTTP in `tests/phase04/test_mcp_server.py`.
- **Documentation-verified:** Config schema checked against official documentation as of 2026-12-22; **not** yet smoke-tested inside the vendor's proprietary GUI/binary.
- **Native Windows:** Config generation handles paths cleanly; native Windows symlink/reparse-point security parity is **unverified** until tested on Windows CI.

See [`clients.md`](clients.md) for copy-paste setup instructions.
