# Installing & Configuring OntoGraph MCP Clients

> **Note:** OntoGraph is not published to PyPI yet (bare `ontograph` is occupied by an unrelated package). Install from a local clone or wheel.

## 1. Install (Zero-PyTorch Default)

```bash
git clone https://github.com/itslokeshx/OntoGraph.git
cd OntoGraph
./scripts/install.sh
```

Core installation includes `numpy`, `scipy`, `pathspec`, and Tree-sitter (`Python`, `JS/JSX`, `TS/TSX`). **Pure-NumPy `compact_gnn` requires zero PyTorch** — only a verified local model bundle:

```bash
ontograph runtime provision-model --kind compact_gnn --source /path/to/compact_typed_s42_full_v1
# Optional LightGBM fast ranker or extra Tree-sitter grammars:
./scripts/install.sh --with-lightgbm
# Optional isolated CPU ML tier (for PyTorch parity / training checks):
./scripts/install.sh --with-ml-cpu
```

Verify environment and bundles without importing `torch`/`lightgbm`:

```bash
ontograph doctor --mcp --workspace /path/to/repo
```

## 2. Recommended Setup (Compact + Markdown + Rules)

```bash
ontograph setup \
  --client antigravity \
  --workspace /path/to/repo \
  --tool-profile compact \
  --wire-format markdown \
  --install-rules
```

- `--tool-profile compact`: Exposes 3 tools (`locate_bug`, batched `inspect_symbol`, `expand_context`) at **`2,101 B`** (`-58.1%` vs `full` 7-tool `5,017 B`).
- `--wire-format markdown` (default in `ontograph setup`): Token-Native Markdown capped at `<= 9,800 B` inline to prevent client disk-spill extra turns.
- `--install-rules`: Inserts/updates a marked universal OntoGraph rules block (`<!-- ontograph:rules:start/end -->`) in the client's native instruction file (`GEMINI.md`, `AGENTS.md`, `CLAUDE.md`, `.cursor/rules/ontograph.mdc`, `.github/copilot-instructions.md`, `.windsurfrules`, `.clinerules`, `.roorules`).
- `--dynamic` (with repeatable `--allowed-root /path/to/projects` for global `auto` configs): Avoids hardcoding workspace paths across repos (`${workspaceFolder}`, `${CLAUDE_PROJECT_DIR:-.}`, `.`, or `auto`).

## 3. Generate Client Configs Manually (Never Overwrites)

```bash
ontograph mcp-config --client <id> --workspace /path/to/repo --tool-profile compact --wire-format markdown
```

Supported `<id>` values: `antigravity`, `vscode`, `cursor`, `opencode`, `claude-code`, `codex`, `gemini-cli`, `windsurf`, `cline`, `roo-code`, `jetbrains`, `devin`, `generic`.

Use `--command ~/.local/bin/ontograph` if your IDE does not inherit your shell `PATH`. Paths with spaces or Unicode are emitted as discrete JSON/TOML array elements.

## 4. Transports

### Local STDIO (Default — zero open ports)
```bash
ontograph serve --workspace /path/to/repo --transport stdio --bug-mode auto --budget balanced --wire-format markdown --tool-profile compact --output-mode text
```

### Local Loopback Streamable HTTP
```bash
export ONTOGRAPH_MCP_TOKEN="replace-with-strong-random-token"
ontograph serve --workspace /path/to/repo \
  --transport streamable-http \
  --host 127.0.0.1 --port 8765 \
  --token-env ONTOGRAPH_MCP_TOKEN \
  --require-auth
```

### Remote / Cloud Agents
Cloud agents cannot reach `127.0.0.1` on your laptop. Run `ontograph serve --transport stdio` inside the agent container, or deploy behind an HTTPS terminator with OAuth 2.1/OIDC JWT verification (`--allow-non-loopback --tls-terminated --issuer-url ... --resource-server-url ... --jwks-url ...`). Non-loopback binding without all of those controls is refused at startup.

## 5. Client Notes & Ranking Reference

- **Google Antigravity (`agy`):** Writes `~/.gemini/config/mcp_config.json` (`mode 0600`, `"disabled": false`). Live headless A/B verified with `compact` + `markdown` + `GEMINI.md` rules (`100%` unguided Call-1 pickup).
- **OpenCode `v2.6.6`:** Initializes MCP servers asynchronously (`~1–3s`). Wait briefly in a live session or check `GET /api/mcp?location[directory]=<abs_workspace>` to confirm `✓ ontograph connected`.
- **VS Code / Cursor deep links:** `generate_deeplink("vscode", ...)` emits `vscode:mcp/install?...`; `generate_deeplink("cursor", ...)` emits `cursor://anysphere.cursor-deeplink/mcp/install?...`.
- **Default `--bug-mode auto`:** Selects `compact_gnn` (Pure-NumPy, zero PyTorch) → `lgb_tuned` → `light_c1` lazily. Held-out `n = 1,892` single-seed (`42`) reference: `light_c1` `0.5490`, `lgb_tuned` `0.6051`, `compact_gnn` `0.6116` `nDCG@10` ([`test_final_evaluation.md`](../../reports/phase03/test_final_evaluation.md)).

## 6. Platform Notes

- **Linux:** Primary verified platform (`stdio`, loopback HTTP, `ctypes` `inotify` watcher).
- **macOS:** Expected compatible via POSIX paths and directory-Merkle fallback; CI execution pending.
- **Windows / WSL:** Use WSL2 on the Linux filesystem. Native Windows NTFS reparse-point/TOCTOU parity is unverified.
