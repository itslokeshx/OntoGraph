# OntoGraph V2 — Phase H Acceptance Report

**Phase:** Phase H — Universal Agent Integration and Zero-Friction CLI Setup  
**Branch:** `v2` (starting commit `7d7a9f4`, `main` untouched at `f029286`)  
**Verdict:** `PASS` *(all universal client integration, live OpenCode v2.6.6 model-delivery verification, interactive setup, security, wheel `<= 750 KiB`, isolated `uv tool install` + `env -i`, and full regression gates passed cleanly on Linux; Windows/macOS and uninstalled host runtimes are explicitly documented as unverified where not locally tested)*

---

## 1. Starting Branch, Commit & Scope

- **Repository:** `itslokeshx/OntoGraph`
- **Branch:** `v2`, starting from Phase G commit `7d7a9f4`
- **Scope:** Universal coding-agent integration across all 13 supported clients (`opencode`, `antigravity`, `vscode`, `claude-code`, `codex`, `cursor`, `gemini-cli`, `windsurf`, `cline`, `roo-code`, `jetbrains`, `devin`, `generic`), one shared host-adapter contract (`src/ontograph/intelligence/adapters.py`), zero-friction two-command CLI setup (`uv tool install ontograph-mcp` + `ontograph setup`), live OpenCode v2.6.6 model-delivery verification, local verification of Antigravity (`agy 1.6.4`), VS Code (`1.151.1`), and bundled Codex (`0.180.0-alpha.5.1`), and full adapter overhead benchmarking (`reports/phase08/phase_h_benchmarks.json`).
- **Approved wheel ceiling:** `750.00 KiB` (measured: **`723.12 KiB`** / `740,475 B`, **`26.88 KiB` headroom**).

---

## 2. Existing Infrastructure Reused

Phase H extended existing Phase B–G modules without rebuilding working systems or adding mandatory dependencies:
- **Phase G terminal compression & recovery:** Reused `StreamingTerminalCompressor`, `TerminalRecoveryStore`, `diagnostic_fingerprint`, and `ProductionRedactor` directly via `ontograph hook --client <id>` (zero JavaScript/TypeScript re-implementation of compression logic).
- **Phase B durable launcher & setup:** Reused `resolve_durable_launcher()`, `verify_package_identity()`, `verify_stdio_handshake()`, `_atomic_write_private()`, outside-repo backups, JSONC comment-preserving merge/remove, and TOML section merge/remove.
- **Dynamic workspace isolation & lifecycle:** Reused `WorkspaceStateRegistry`, `resolve_workspace_candidate()`, `WorkspaceLifecycleManager`, `inspect_runtime_status()`, and `WorkspaceROILedger`.
- **Startup-path optimization:** Removed accidental transitive imports of `ontograph.mcp.workspace_resolver` (`mcp`/`pydantic`) and `ontograph.context_packing.markdown_renderer` (`numpy`/`tree-sitter`) from `adapters.py` and `terminal.py`, cutting `ontograph hook` subprocess startup+compression latency by **6.13×** (`948.97 ms` → `154.86 ms` p50).

---

## 3. Complete 13-Client Host Capability Matrix

Capability states used strictly as defined in H.1: `unsupported`, `configuration_supported`, `configured`, `subprocess_verified`, `native_adapter_verified`, `model_delivery_verified`.

| Client | Tier | Local Install | MCP Support | Native Interception (Output Replacement) | Auto Compression | Dynamic Workspace | Config Verified | Live Runtime Verified | Model-Delivery Verified | Platform / Host Notes |
|---|---|---|---|---|---|---|---|---|---|---|
| **OpenCode** | Tier 1 | `opencode v2.6.6` | Yes (`opencode.json` / `~/.config/opencode/opencode.json`, `mcp.servers`) | **Yes** (`plugin:ctx.tool.hook('execute.after')`) | **Yes** (zero-dep ES module `ontograph.js`) | Yes (`auto` + `--allowed-root` + `ctx.location`) | Yes | **Yes** (`✓ ontograph connected`) | **`model_delivery_verified`** (local mock HTTP LLM) | Linux verified; Windows/macOS unverified |
| **Claude Code** | Tier 1 | Not installed | Yes (`.mcp.json` / `~/.claude.json`, `mcpServers`) | **Yes** (`PostToolUse:updatedToolOutput`) | Config + hook generated (`ontograph hook --client claude-code`) | Yes (`${CLAUDE_PROJECT_DIR:-.}` / `auto`) | Yes | Unverified (uninstalled) | Unverified (uninstalled) | Official schema + stdin/stdout hook contract tested |
| **Devin / Cloud** | Tier 1 | Not installed | Yes (`.devin/mcp_config.local.json`, `mcpServers`) | **Yes** (`.devin/hooks.v1.json` `PostToolUse:updatedToolOutput`) | Config + hook generated (`ontograph hook --client devin`) | Local container only | Yes | Unverified (uninstalled) | Unverified (uninstalled) | Cloud Devin cannot reach localhost; stdin/stdout hook tested |
| **Google Antigravity** | Tier 2 | `agy 1.6.4` | Yes (`~/.gemini/config/mcp_config.json`, `mcpServers`) | **`unsupported`** (`PostToolUse` omits original tool output on stdin) | MCP + CLI (`ontograph run`) + `GEMINI.md` | Yes (`auto` + `--allowed-root`) | Yes | **`subprocess_verified`** (CLI/MCP schema verified) | N/A (native output hook unsupported) | Verified directly from installed `agy-customizations/docs/hooks.md` |
| **VS Code / GitHub Copilot** | Tier 2 | `code 1.151.1` | Yes (`.vscode/mcp.json` `servers` / `~/.copilot/mcp-config.json` `mcpServers`) | **`unsupported`** (`postToolUse` cannot replace native tool output) | MCP + CLI (`ontograph run`) + `.github/copilot-instructions.md` | Yes (`${workspaceFolder}` / `auto`) | Yes | **`subprocess_verified`** (CLI/MCP verified; GUI Copilot turn untested) | N/A (native output hook unsupported) | Project `servers` & global `mcpServers` root keys both verified |
| **OpenAI Codex** | Tier 2 | `codex-cli 0.180.0-alpha.5.1` (VS Code bundle) | Yes (`.codex/config.toml` / `~/.codex/config.toml`, `mcp_servers`) | **`unsupported`** (`PostToolUse` schema lacks `updatedToolOutput`) | MCP + CLI (`ontograph run`) + `AGENTS.md` | Yes (`auto` + `--allowed-root`) | Yes | **`subprocess_verified`** (`codex mcp list` recognized `ontograph` in isolated `CODEX_HOME`) | N/A (native output hook unsupported) | Binary schema directly verified (`PostToolUseHookSpecificOutputWire`) |
| **Cursor** | Tier 2 | Not installed | Yes (`.cursor/mcp.json` / `~/.cursor/mcp.json`, `mcpServers`) | **`unsupported`** (`afterShellExecution` / `postToolUse` observational only) | MCP + CLI + `.cursor/rules/ontograph.mdc` | Yes (`${workspaceFolder}` / `auto`) | Yes | Unverified (uninstalled) | N/A | Official schema & `cursor://` deeplink verified |
| **Gemini CLI** | Tier 2 | Not installed | Yes (`.gemini/settings.json` / `~/.gemini/settings.json`, `mcpServers`) | **`unsupported`** (`AfterTool` `additionalContext`/audit/deny only) | MCP + CLI + `GEMINI.md` | Yes (`auto` + `--allowed-root`) | Yes | Unverified (uninstalled) | N/A | Official schema verified |
| **Windsurf** | Tier 2 | Not installed | Yes (`~/.codeium/windsurf/mcp_config.json`, `mcpServers`) | **`unsupported`** (`post_run_command` observational only) | MCP + CLI + `.windsurfrules` | No | Yes | Unverified (uninstalled) | N/A | Official schema verified |
| **Cline** | Tier 2 | Not installed | Yes (`~/.cline/data/settings/cline_mcp_settings.json`, `mcpServers`) | **`unsupported`** (`PostToolUse` `contextModification` append only) | MCP + CLI + `.clinerules` | No | Yes | Unverified (uninstalled) | N/A | Official schema verified |
| **Roo Code** | Tier 2 | Not installed | Yes (`.roo/mcp.json`, `mcpServers`) | **`unsupported`** (no native hook API) | MCP + CLI + `.roorules` | No | Yes | Unverified (uninstalled) | N/A | Official schema verified |
| **JetBrains AI** | Tier 3 | Not installed | Manual JSON paste in IDE MCP Settings (`mcpServers`) | **`unsupported`** (no native hook API) | MCP + optional `AGENTS.md` | No | Yes (snippet) | Unverified (uninstalled) | N/A | Manual GUI paste required |
| **Generic MCP** | Tier 3 | `mcp==2.4.1` | Yes (`mcp.json`, `mcpServers`) | **`unsupported`** (generic MCP only) | MCP + optional `AGENTS.md` | Yes (`auto`) | Yes | **`subprocess_verified`** | N/A | Verified against official `mcp` client |

---

## 4. OpenCode v2.6.6 Native Adapter Design

- **Discovery & Packaging:** Installed as a single zero-dependency ES module (`~/.config/opencode/plugins/ontograph.js` for global scope or `<repo>/.opencode/plugins/ontograph.js` for project scope) marked with `// ontograph-managed-adapter:v2`. Requires zero `npm`/`bun` install and invokes the durable installed `ontograph` binary from `resolve_durable_launcher()` (never ephemeral `uvx` cache paths).
- **Verified Hook API:** Exports `{ id: "ontograph-terminal-adapter", async setup(ctx) { ... } }` registering `ctx.tool.hook("execute.after", async (event) => { ... })`.
- **Semantic & Permission Preservation:**
  - Native `shell`/`bash` executes **once** under OpenCode's native permission policy without command rewriting.
  - Native `read`, `edit`, `write`, `patch`, `glob`, `grep`, and MCP tools are completely bypassed.
  - Updates ONLY the primary text part `event.result.content[textPartIdx].text` and `event.result.output.output`, preserving trailing exit-status parts (e.g. `{"type": "text", "text": "Exit code: 2"}`), `output.exitCode`, `output.wallTimeSeconds`, and host `metadata`.
  - Sets trusted `event.result.metadata.ontograph_compressed = true` and bypasses `ontograph run`/`recover`/`compress`, `rtk`, `context-mode`, interactive tools, binary streams, `--porcelain`, and apply-ready patches (`git format-patch`, `git diff -p`, `diff -u`) to prevent double compression.
- **Short-Output Speed & Security (H.3 + H.14):**
  - Benign short outputs (`<= 2,048 B` with no secret-indicator match) return immediately in JS with **zero Python subprocess spawn** (`< 0.2 ms`).
  - Short outputs matching a secret indicator delegate to `ontograph hook --client opencode`, running `ProductionRedactor` so real credentials and typed credential assignments (`DB_PASSWORD: str = "prod_secret_99"`) are redacted even below `2,048 B` (`redacted=true, byte_identical=false`), while ordinary typed annotations (`token: str`, `secret: str`, `password: string`) remain byte-identical!
  - On compressor crash/timeout: fails open for non-secret output without crashing the session, and replaces suspected secret-bearing output with a concise suppression notice so raw credentials never leak on failure.

---

## 5. Automatic CLI Setup Behavior (`ontograph setup`)

- **Two-command installation contract:** `uv tool install ontograph-mcp` (tested against the locally built wheel; PyPI remains unpublished pending final release approval) followed by `ontograph setup`.
- **Interactive 5-step flow (no GUI, tray, web dashboard, or manual JSON):**
  1. Detects installed coding applications (PATH binaries, bundled VS Code Codex binary, and standard config directories) with Tier 1/2/3 capability badges.
  2. Presents an interactive arrow-key (`↑`/`↓`) + `Space` + `Enter` TTY checklist (stdlib `termios`/`tty` on POSIX, `msvcrt` on Windows) with automatic fallback to a numbered plain-text picker (`--plain-text`, redirected stdout, `TERM=dumb`, or CI). Recommends & confirms when 1 client is detected; explains cleanly and offers manual client selection or CLI-only mode (`cli`) when 0 clients are detected (never writing configs for absent apps).
  3. Prompts for workspace authorization scope (current project vs parent projects directory vs custom parent), strictly refusing home directory (`~`) and filesystem root (`/`).
  4. Applies transactional MCP configs, Tier 1 native adapters, and concise optimization rules with outside-repo backups and ownership tracking.
  5. Runs a real subprocess STDIO MCP handshake against the exact generated command/args and prints an honest readiness summary (index state, active ranker via `inspect_runtime_status()` with zero `torch` import, installed adapters, and coexistence notes).
- **Non-interactive consent:** Requires explicit `--client` or `--all-detected --yes` (and `--install-rules` to write repo rule files).

---

## 6. Workspace Authorization & Automatic Switching (H.8)

- Authorizing a parent folder (e.g., `Projects/`) configures global dynamic mode (`--workspace auto --allowed-root /path/to/Projects`) once.
- Switching between `Projects/ecommerce`, `Projects/portfolio`, and nested Git subrepos resolves each repository independently to its nearest `.git` root and assigns isolated per-workspace cache directories and indexes.
- `WorkspaceStateRegistry` refuses indexing the parent `Projects/` folder itself, refuses home directory and filesystem root, rejects `ONTOGRAPH_WORKSPACE` / `CLAUDE_PROJECT_DIR` env vars pointing outside `--allowed-root` (`WORKSPACE_UNAUTHORIZED`), and rejects symlinks inside `Projects/` escaping to unauthorized paths (`os.path.realpath` enforcement).

---

## 7. Index Lifecycle Integration (H.9)

- Small or already-indexed repos index inline during `ontograph setup`; fresh large repos (`> 300` files) schedule non-blocking background indexing via `ontograph lifecycle start` without scanning sibling repositories.
- Added `ontograph status [--workspace .] [--json]` exposing normalized lifecycle states (`not_indexed`, `indexing`, `ready`, `updating`, `failed`) with real measurable file counts (`progress_pct: null` when no denominator exists — zero fabricated percentages).

---

## 8. Transactional Configuration, Backups, Rollback & Ownership (H.10)

- Preserves unrelated MCP servers, JSONC comments, TOML sections, API keys, permissions, third-party plugins, third-party hooks, and user markdown instructions.
- Every modification saves a timestamped `0o600` backup strictly outside the indexed repository (`~/.cache/ontograph/<ws-id>/backups/`) and writes atomically (`O_NOFOLLOW` + symlink component rejection on POSIX).
- `InstallOwnershipRegistry` (`~/.cache/ontograph/install_ownership.json`, mode `0o600`) tracks OntoGraph-managed MCP targets, native adapters, and rules blocks.
- `--disconnect` / `--uninstall` removes ONLY OntoGraph-owned entries (refuses deleting unmanaged OpenCode plugins missing `ADAPTER_MANAGED_MARKER`), `--rollback` restores outside-repo backups for both MCP and native adapters, repeated setup runs are idempotent, and per-client write errors are isolated and reported truthfully.

---

## 9. Real Model-Delivery Verification (H.12)

Executed live against real **`opencode v2.6.6`** (`opencode serve` + `opencode mcp list` + `opencode run`) wired to a local deterministic OpenAI-compatible mock HTTP server (`scripts/benchmark_phase_h.py` and `test_h12_opencode_live_model_delivery_replacement`):
- `opencode mcp list`: **`✓ ontograph connected`**
- Command execution count across run + recovery: **`1`** (zero reruns)
- Native exit code on actual LLM wire: **`Exit code: 2`** preserved
- Noisy test output delivered to LLM: **`22,886 B` → `1,061 B` (`95.36%` exact wire byte reduction)**
- All 6 distinct failure diagnostics (`HTTP 500`/`502`/`503`/`504`, `expected 8000, got 9980`, `expected 0, got 4`): **6/6 preserved** on actual LLM wire
- Omitted noise marker (`ONTOGRAPH_OMITTED_NOISE_9941`): **absent** from model-facing HTTP request, and **recovered** via `ontograph recover <handle> --session <sid>` (`3,551 B` recovered, cumulative reduction **`79.85%`**, wrong session `FORBIDDEN`, zero command rerun)
- Short benign output (`echo SMALL_OK_1`): **exact passthrough** (`SMALL_OK_1`, no compression header)
- Short secret-bearing output (`OPENAI_API_KEY=sk-proj-...`): **redacted on actual LLM wire** (`OPENAI_API_KEY=[REDACTED]`)
- Native `read` tool (`large_src.py`, `8.5 KiB`): **100% uncompressed**
- Broken adapter executable test: OpenCode session succeeded (`rc=0`), non-secret output passed through, and suspected secret-bearing output was safely suppressed

---

## 10. Compression & Full Adapter Overhead Measurements (H.14)

Full reproducible measurements in `reports/phase08/phase_h_benchmarks.json` (Linux `x86_64`, Python 3.12.3, 8 CPUs). Notice how profiling exposed and eliminated `~790 ms` of accidental transitive imports (`mcp`/`pydantic`/`numpy`), reducing `ontograph hook` subprocess latency by **6.13×**:

| Measurement | Value |
|---|---|
| In-process eligibility classification p50 | `0.050 ms` |
| In-process compression + SQLite recovery storage p50 / p95 | `17.124 ms` / `23.866 ms` |
| Full subprocess `ontograph hook --client opencode` (20.3 KiB noisy) p50 / p95 | `154.864 ms` / `157.870 ms` *(down from `948.97 ms` before import optimization)* |
| Estimated Python subprocess startup p50 | `137.740 ms` |
| Full subprocess `ontograph hook` (13.1 KiB ordinary log) p50 | `145.474 ms` (`95.36%` reduction) |
| Full subprocess `ontograph hook` (short secret-bearing output) p50 | `129.669 ms` |
| Benign short output (`<= 2,048 B`, no secret indicator) in OpenCode plugin | `0` subprocess spawns (`< 0.2 ms` JS fast path) |
| 4 concurrent `ontograph hook` subprocesses (SQLite WAL contention) | `4/4 OK`, `221.345 ms` max |
| Live OpenCode v2.6.6 4-tool session wall time (baseline vs plugin) | `573.21 ms` → `895.38 ms` (`+322.17 ms` total across 2 intercepted calls) |

*(No provider-billed token savings are claimed from local mock-provider measurements.)*

---

## 11. Security & Compatibility Tests (H.15)

Dedicated Phase H suite (`tests/phase08/test_phase_h_universal_integration.py`, **7/7 passing**) plus full repo suite (**`440 passed, 11 skipped, 0 failed`**):
- Installed-client detection, multi-client selection, 0-client CLI fallback, plain-text interaction, non-interactive consent, and `--all-detected`.
- All 13 clients config generation, Tier 1 adapters (`opencode`, `claude-code`, `devin`), idempotency, JSON/JSONC/TOML/plugin/hook/rules preservation, outside-repo backups, rollback, ownership tracking, unmanaged-plugin refusal, and partial per-client failure isolation.
- Parent-directory authorization, auto-switching across isolated repos, nested Git repos, unauthorized env-var rejection, symlink escape rejection, and `ontograph status`.
- Eligibility, short secret redaction, benign typed-annotation preservation, credentials split across streaming chunk boundaries (both single-line token and PEM block), double-compression prevention (never trusting stdout spoofing), recovery authorization, and live OpenCode v2.6.6 model-delivery verification.

---

## 12. Wheel, Isolated `uv tool install` & Frozen-Invariant Verification (H.16)

| Gate | Result |
|---|---|
| `uv lock --check` | PASS (`65` packages) |
| `.venv/bin/ruff check` | PASS (`0` issues) |
| `.venv/bin/mypy` (strict) | PASS (`128` source files, `0` errors) |
| Full `.venv/bin/pytest -q -rs` | PASS (`440 passed, 11 skipped, 0 failed`) |
| Dedicated Phase H suite | PASS (`7 passed in 10.54s`) |
| Wheel size (`ontograph_mcp-2.0.0-py3-none-any.whl`) | PASS (**`723.12 KiB`** / `740,475 B <= 750 KiB`, **`26.88 KiB` headroom**, `136` entries, `0` stray artifacts, `9` core deps, `0` new deps) |
| Isolated `uv tool install <local-wheel>` + `env -i` gate | PASS (`durable_binary`, `setup` + `status` + `hook` + `recover` + STDIO MCP `tools/list` `1,605 B` result / `1,639 B` envelope `<= 1,900 B`, `locate_bug` `373 B <= 9,800 B`, `torch_loaded=False`) |
| Frozen Phase 1–3 diff vs `f029286` | PASS (`0` bytes) |
| Install manifest parity (`cmp -s`) | PASS (byte-identical) |
| `scripts/install.ps1` CRLF | PASS (`0` bare LF) |
| OS verification status | **Linux (`Linux-7.0.0-56-generic-x86_64`)**: live verified; **Windows & macOS**: unverified in this environment |

---

## 13. Explicit Answers to Required Phase H Acceptance Questions & Remaining Limitations

1. **Can the user install and configure through two commands?**  
   **Yes** (architecture verified end-to-end via `uv tool install <local-wheel>` + `ontograph setup`; PyPI publication of `ontograph-mcp` remains pending final owner release approval).
2. **Does setup detect installed agents automatically?**  
   **Yes.** Detects PATH binaries, bundled VS Code Codex, and standard client config dirs across supported agents, reporting capability tiers cleanly.
3. **Does switching repositories require reconfiguration?**  
   **No** when a parent projects folder is authorized once (global `--workspace auto --allowed-root <parent>` resolves and isolates each repository automatically).
4. **Is indexing automatic for authorized workspaces?**  
   **Yes.** Small/existing workspaces index inline; fresh large repositories start background indexing without scanning sibling repos; `ontograph status` reports real states (`not_indexed`, `indexing`, `ready`, `updating`, `failed`).
5. **Does the native adapter execute the original command once?**  
   **Yes.** Verified live on OpenCode v2.6.6 (`exec_count_run == 1` and `exec_count_after_recover == 1`).
6. **Does compression happen before model delivery?**  
   **Yes** for OpenCode v2.6.6 (`model_delivery_verified` on actual HTTP wire to mock LLM). Configured and unit-tested for Claude Code & Devin `PostToolUse` `updatedToolOutput` (live runtime unverified because uninstalled locally).
7. **Is duplicate raw output excluded?**  
   **Yes.** Verified on actual OpenCode v2.6.6 HTTP request payload (`ONTOGRAPH_OMITTED_NOISE_9941` absent; only the compressed `1,061 B` result was sent to the model).
8. **Are unsupported clients honestly labeled?**  
   **Yes.** Antigravity, VS Code, Codex, Cursor, Gemini CLI, Windsurf, Cline, Roo Code, JetBrains, and Generic MCP are explicitly labeled `unsupported` for native post-tool output replacement with exact host API reasons.
9. **Does the adapter preserve permissions and exit statuses?**  
   **Yes.** Native host executes the command with untouched args/CWD/permissions; OpenCode plugin preserves `Exit code: 2`, `output.exitCode`, `wallTimeSeconds`, and host metadata.
10. **What is actual adapter overhead?**  
    Benign short outputs (`<= 2,048 B`): `< 0.2 ms` (`0` subprocesses). Eligible large or short secret-bearing outputs: `154.86 ms` p50 (`137.74 ms` Python startup + `17.12 ms` compression & recovery storage); `+322.17 ms` total across a 4-tool live OpenCode session.
11. **Which hosts are genuinely verified?**  
    - **Model-delivery verified (`model_delivery_verified`):** OpenCode v2.6.6 (Linux).
    - **Subprocess / local CLI verified (`subprocess_verified`):** Google Antigravity (`agy 1.6.4`), VS Code (`1.151.1`), OpenAI Codex (`codex-cli 0.180.0-alpha.5.1`), Generic MCP (`mcp==2.4.1`).
    - **Configuration & contract verified only (uninstalled locally):** Claude Code, Devin, Cursor, Gemini CLI, Windsurf, Cline, Roo Code, JetBrains AI.

**Remaining Limitations:**
- Live OS verification covered Linux x86_64 only; Windows and macOS terminal picker, path edge cases, and native client paths remain to be verified on native Windows/macOS runners.
- Claude Code and Devin Tier 1 hooks are validated against official documentation and stdin/stdout contract tests, but live host execution could not be tested locally because neither client is installed on this machine.
- Cross-tool shared session authority (unifying CLI recovery handles with MCP session context and source-read deduplication) is intentionally deferred to Phase I.
