# Installing & Configuring OntoGraph MCP Clients

> **Note:** Bare PyPI `ontograph` is occupied by an unrelated package (`0.4.0`). The latest published PyPI release (with bundled Pure-NumPy `compact_gnn`) is **`ontograph-mcp==2.1.0`**: [`pypi.org/project/ontograph-mcp/2.1.0/`](https://pypi.org/project/ontograph-mcp/2.1.0/). Current `main` includes unreleased post-`2.1.0` PR #12 (incremental importer refresh), PR #13 (Phase P–P.3 session isolation, source classifier, causal evidence packing, 6-handle `expand_context` batching), and Stage 1 (`ac39e76`).

## 1. Install & Guided Setup (Zero-PyTorch Default via `uv`)

```bash
uv tool install ontograph-mcp
ontograph setup
```

Or install offline from a local wheel:

```bash
uv tool install dist/ontograph_mcp-2.1.0-py3-none-any.whl
ontograph setup
```

Upgrade anytime with `uv tool upgrade ontograph-mcp`, and verify package identity with `ontograph --version` (`ontograph 2.1.0 (ontograph-mcp==2.1.0)`).

> **Migrating from V1 (`error: Executable already exists: ontograph`):** If an earlier non-`uv` wrapper (e.g. V1 `scripts/install.sh` or `pip`/`pipx`) already exists at `~/.local/bin/ontograph`, `uv tool uninstall ontograph` reports not installed. Inspect the file first (`ls -la "$(command -v ontograph)"` and `head -n 5 "$(command -v ontograph)"`). Remove it only after confirming it belongs to an older OntoGraph installation, then re-run `uv tool install`. Never overwrite an unrelated executable blindly.

Check readiness and live editor connection status at any time:

```bash
ontograph status
```

Core installation includes `numpy`, `scipy`, `pathspec`, Tree-sitter (`Python`, `JS/JSX`, `TS/TSX`), Universal Tags grammars (`Go`, `Rust`, `Java/Kotlin`, `C/C++`, `C#`, `PHP`, `Ruby`, `Swift`, `Dart`), and the bundled minimal NPZ **Pure-NumPy `compact_gnn`** (`compact_typed_s42_full_v1`, zero PyTorch), falling back cleanly to deterministic `light_c1` if unavailable. Verify GNN inference anytime with `ontograph doctor --gnn`, or reprovision a local bundle explicitly with:

```bash
ontograph runtime provision-model --kind compact_gnn --source /path/to/compact_typed_s42_full_v1
```

Deep runtime diagnostics without importing `torch`/`lightgbm`:

```bash
ontograph doctor --mcp --workspace /path/to/repo
```

## 2. Scripted / Non-Interactive Setup (Optional)

For CI or scripted setup targeting one specific agent without interactive prompts:

```bash
ontograph setup \
  --client antigravity \
  --workspace /path/to/repo \
  --yes
```

- Compact 3-tool profile (`locate_bug`, batched `inspect_symbol`, batched `expand_context` up to `6` handles) at **`1,636 B`** `tools/list` result (`1,670 B` JSON-RPC envelope `<= 1,900 B`, vs `4,135 B` result / `4,169 B` envelope for `full`) and Markdown wire format (`4,800 B` balanced target / `<= 9,800 B` inline ceiling) are enabled by default.
- Cross-session deduplication on `main` requires a verified conversation ID (`x-ontograph-conversation-id`); bare STDIO and bare HTTP `mcp-session-id` fail open so fresh conversations never inherit stale `"Already in context"` state.
- Managed instruction blocks (`<!-- ontograph:rules:start/end -->`, `405 B <= 450 B` rendered) are merged safely into the agent's native instruction file (`GEMINI.md`, `AGENTS.md`, `CLAUDE.md`, `.cursor/rules/ontograph.mdc`, `.github/copilot-instructions.md`, `.windsurfrules`, `.clinerules`, `.roorules`) without touching unrelated content.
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

- **Google Antigravity (`agy`):** Writes `~/.gemini/config/mcp_config.json` (`mode 0600`, `"disabled": false`). Live headless A/B verified with `compact` + `markdown` + `GEMINI.md` rules (Call-1 pickup across all tested unguided runs).
- **OpenCode `v2.6.6`:** Initializes MCP servers asynchronously (`~1–3s`). Wait briefly in a live session or check `GET /api/mcp?location[directory]=<abs_workspace>` to confirm `✓ ontograph connected`.
- **VS Code / Cursor deep links:** `generate_deeplink("vscode", ...)` emits `vscode:mcp/install?...`; `generate_deeplink("cursor", ...)` emits `cursor://anysphere.cursor-deeplink/mcp/install?...`.
- **Default `--bug-mode auto`:** Selects `compact_gnn` (Pure-NumPy, zero PyTorch) → `lgb_tuned` → `light_c1` lazily. Held-out `n = 1,892` single-seed (`42`) reference: `light_c1` `0.5490`, `lgb_tuned` `0.6051`, `compact_gnn` `0.6116` `nDCG@10` ([`test_final_evaluation.md`](../../reports/phase03/test_final_evaluation.md)).

## 6. Platform Notes

- **Linux:** Primary verified platform (`stdio`, loopback HTTP, `ctypes` `inotify` watcher, live PyPI E2E).
- **macOS:** Native `macos-latest` arm64 CI smoke and isolated wheel/sdist E2E verified in `publish.yml`; interactive desktop IDE sessions untested.
- **Windows / WSL:** Native `windows-latest` Python 3.11/3.12 CI smoke and isolated wheel/sdist E2E verified in `publish.yml`. WSL2 on the Linux filesystem is still recommended for full POSIX symlink/TOCTOU parity.
