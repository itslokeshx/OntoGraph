# OntoGraph MCP Compatibility Matrix

All clients connect to **one universal OntoGraph MCP server** (`ontograph serve`); only the client connection config differs (`ontograph mcp-config --client <id> --workspace <path>`).

| Client | `mcp-config` ID | Default Config Path | Root Key / Format | Primary Transport | Verification Status |
| --- | --- | --- | --- | --- | --- |
| **Generic MCP SDK v2 (`2026-07-28`)** | `generic` | `mcp.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Protocol + Conformance-tested** (`mcp==2.4.0` + `@modelcontextprotocol/conformance@0.2.0`: `tools-list` 4/4, `caching` 7/7, `http-header-validation` 14/14, `dns-rebinding-protection` 2/2) |
| **Generic MCP Legacy Handshake (`2025-11-25`)** | `generic` | `mcp.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Protocol + Conformance-tested** (`mode="legacy"` + `@modelcontextprotocol/conformance@0.2.0`: `tools-list` 3/3, `dns-rebinding-protection` 2/2; `output_mode="text"` tested for `2025-03-26`-style adapters) |
| **VS Code / GitHub Copilot** | `vscode` | `.vscode/mcp.json` *(portable: `~/.copilot/mcp-config.json` / `.mcp.json`)* | `servers` (VS Code) / `mcpServers` (portable) | `stdio`, `streamable-http` | **Partially verified** (`1.151.1` installed; `--add-mcp` & `vscode:mcp/install` supported; GUI LLM turn untested) |
| **Cursor** | `cursor` | `.cursor/mcp.json` or `~/.cursor/mcp.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not GUI-tested here)* |
| **Google Antigravity** | `antigravity` | `~/.gemini/config/mcp_config.json` | `mcpServers` (JSON, `"disabled": false`) | `stdio`, `streamable-http` | **Config CLI verified** (`agy 1.6.1`: verified in isolated temp `HOME` via `agy mcp add` → `~/.gemini/config/mcp_config.json` mode `0600`; live GUI/LLM turn untested) |
| **Google Gemini CLI** | `gemini-cli` | `~/.gemini/settings.json` | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not CLI-tested here)* |
| **OpenCode** | `opencode` | `opencode.json` | `mcp.servers.<name>` (`type: "local"`, `command: [...]` array / `type: "remote"`) | `stdio`, `streamable-http` | **Live-connected (API + CLI)** (`opencode v2.6.6`: connected over **both** `stdio` and `streamable-http`, disconnect/reconnect `204`, `✓ ontograph  connected`; async cold-start noted; LLM turn untested without approval) |
| **Claude Code** | `claude-code` | `.mcp.json` / `~/.claude.json` (`claude mcp add`) | `mcpServers` (JSON) | `stdio`, `streamable-http` | **Documentation-verified** *(not CLI-tested here)* |
| **OpenAI Codex** | `codex` | `~/.codex/config.toml` | `[mcp_servers.ontograph]` (TOML) | `stdio`, `streamable-http` | **Config-CLI verified** (`codex-cli 0.179.0` bundled in VS Code `openai.chatgpt@26.1215.61830`: exact TOML match, `enabled`; LLM turn untested without approval) |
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
- **Phase 5A updates (on `phase5a`):** All 7 tools share one unified `BudgetedExpansionStore`, `symbol_neighbors` / `dependency_edges` resolve canonical `symbol_key` handles, `trace_dependencies` excludes `CONTAINS` by default (pass `relations: ["CONTAINS"]` explicitly when needed), and tool descriptions steer agents toward progressive `balanced` → `expand_context` retrieval.

See [`clients.md`](clients.md) for copy-paste setup instructions.
