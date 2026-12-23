# Installing & Configuring OntoGraph MCP Clients

> **Note:** OntoGraph is not published to PyPI yet. Do not run `pipx install ontograph` or `uvx ontograph` expecting a public registry package until a release is explicitly published. Use a local checkout or local editable/wheel install instead.

## 1. Install (Local Editable / Optional Extras)

Basic local codebase intelligence + MCP server (zero ML, isolated `~/.local/share/ontograph/venv`, stable `~/.local/bin/ontograph`):

```bash
./scripts/install.sh
```

Optional learned bug-localization rankers (`fast` = LightGBM, `graph` = CPU PyTorch Compact GNN):

```bash
./scripts/install.sh --with-lightgbm   # or --with-ml-cpu
ontograph runtime status
ontograph doctor --mcp
```

Provision a verified **local** model bundle (weights are never auto-downloaded until upstream dataset rights are cleared):

```bash
ontograph runtime provision-model --kind lightgbm --source /path/to/lightgbm_lambdamart_s42_tuned
ontograph runtime provision-model --kind compact_gnn --source /path/to/compact_typed_s42_full_v1
```

Index a repository once before starting the MCP server (read-only afterward):

```bash
ontograph index /path/to/repo
ontograph stats /path/to/repo --budget minimal
```

## 2. Generate Client Config Safely (Never Overwrites)

```bash
ontograph mcp-config --client vscode --workspace /path/to/repo
ontograph mcp-config --client cursor --workspace /path/to/repo
ontograph mcp-config --client antigravity --workspace /path/to/repo
ontograph mcp-config --client opencode --workspace /path/to/repo
ontograph mcp-config --client claude-code --workspace /path/to/repo
ontograph mcp-config --client codex --workspace /path/to/repo
ontograph mcp-config --client gemini-cli --workspace /path/to/repo
ontograph mcp-config --client windsurf --workspace /path/to/repo
ontograph mcp-config --client cline --workspace /path/to/repo
ontograph mcp-config --client roo-code --workspace /path/to/repo
ontograph mcp-config --client jetbrains --workspace /path/to/repo
ontograph mcp-config --client devin --workspace /path/to/repo --transport streamable-http --url https://your-host/mcp --auth-header-env ONTOGRAPH_TOKEN
ontograph mcp-config --client generic --workspace /path/to/repo
```

Use `--command ~/.local/bin/ontograph` (or the absolute executable path printed by `./scripts/install.sh`) if your IDE does not inherit your shell `PATH`.
Pass `--dynamic` (plus repeatable `--allowed-root /path/to/projects` for global `auto` configs) to avoid editing workspace paths when switching projects:
- `vscode` / `cursor`: `${workspaceFolder}`
- `claude-code`: `${CLAUDE_PROJECT_DIR:-.}`
- `opencode` (project-local): `.`
- `antigravity`, `codex`, `gemini-cli`, `windsurf`, `cline`, `roo-code`, `generic`: `auto` (resolves client env -> legacy MCP `roots/list` where supported -> authorized launch CWD with nearest `.git` root; deprecated in MCP `2026-07-28`, SEP-2577).
Paths with spaces or Unicode are emitted safely as discrete JSON/TOML array elements.

## 3. Running Transports Manually

### Local STDIO (Default — zero open ports)

```bash
ontograph serve --workspace "/path/with spaces/my repo" --transport stdio
```

### Local Loopback Streamable HTTP

```bash
ontograph serve --workspace /path/to/repo \
  --transport streamable-http \
  --host 127.0.0.1 --port 8765
```

With loopback bearer authentication (token read from environment, never CLI args):

```bash
export ONTOGRAPH_MCP_TOKEN="replace-with-strong-random-token"
ontograph serve --workspace /path/to/repo \
  --transport streamable-http \
  --host 127.0.0.1 --port 8765 \
  --token-env ONTOGRAPH_MCP_TOKEN \
  --require-auth
```

### Remote / Cloud Agents (Devin, hosted CI agents)

Cloud agents running outside your machine **cannot** reach `http://127.0.0.1:8765/mcp` on your laptop. Either:
1. Run `ontograph serve --transport stdio` **inside** the agent's execution container with the repo checked out there, **or**
2. Deploy behind an external HTTPS terminator with OAuth 2.1/OIDC JWT verification (`--allow-non-loopback --tls-terminated --issuer-url ... --resource-server-url ... --jwks-url ...`). Non-loopback binding without all of those controls is refused at startup.

- **`antigravity` (`agy 1.6.1`):** Writes **`~/.gemini/config/mcp_config.json`** (`mode 0600`, `"disabled": false`). Use `ontograph setup --client antigravity` or `agy mcp add`.
- **`vscode` / `cursor` official one-click URIs:** `generate_deeplink("vscode", ...)` emits `vscode:mcp/install?...`; `generate_deeplink("cursor", ...)` emits `cursor://anysphere.cursor-deeplink/mcp/install?...`. No unverified URI schemes are used.

### OpenCode `v2.6.6` Note
OpenCode initializes MCP servers asynchronously (`~1–3s` after server boot). Running `opencode mcp list --standalone` immediately exits before async initialization finishes and prints `No MCP servers configured`; similarly, `opencode mcp list --server <url>` may omit `location[directory]`. Check `GET /api/mcp?location[directory]=<abs_workspace>` or wait a few seconds in a running OpenCode session to confirm `✓ ontograph  connected`.

### Installing Learned Ranking Models (Optional)
Default `--bug-mode auto` selects `compact_gnn -> lgb_tuned -> light_c1` lazily (no eager loading on status checks). In `auto` mode, choosing `light_c1` on a zero-ML install returns `deg: false`. Explicit `--mode graph` or `--mode fast` overrides return `deg: true` with fallback metadata if unavailable. Note that exported Compact GNN `.npz` weights are pickle-free storage only — `CompactGNNRanker` still requires PyTorch.

To install the isolated CPU-only ML runtime separately without adding PyTorch to the lean core environment:

```bash
./scripts/install.sh --with-ml-cpu
# or equivalently:
ontograph runtime install-ml --tier ml-cpu --requirements requirements-ml-cpu.txt
```

Held-out single-seed (`seed=42`, `n = 1,892`) reference (`reports/phase03/test_final_evaluation.md`):
- `light_c1`: E2E `nDCG@10 = 0.5490`, `Hit@10 = 0.8462`
- `lgb_tuned`: E2E `nDCG@10 = 0.6051`, `Hit@10 = 0.8774`, single-query CPU model inference `p95 = 1.31 ms`
- `compact_gnn` (`126,151` params): E2E `nDCG@10 = 0.6116`, `Hit@10 = 0.8916`, single-query CPU model inference `p95 = 8.20 ms`

These model inference latencies are separate from end-to-end agent latency, and no claim is made that `auto` routing improves agent performance until controlled live benchmarks establish it.

## 4. Platform Notes

- **Linux:** Tested locally (`tests/phase04/test_mcp_server.py`).
- **macOS:** Expected compatible (`O_NOFOLLOW`, `realpath`, POSIX paths); CI matrix defined in `.github/workflows/mcp-compat.yml`.
- **Windows / WSL:** Inside WSL, run `ontograph` inside the Linux filesystem. Native Windows security parity (NTFS junctions/reparse points/ACLs) is **not** claimed until Windows CI passes.
