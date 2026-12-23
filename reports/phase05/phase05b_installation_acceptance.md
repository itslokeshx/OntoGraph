# Phase 5B Acceptance Report — Universal Installation, Runtime Management & One-Time MCP Client Integration

- **Branch:** `phase5a` (built on Phase 5A commit `a303c3b`, verdict `PASS_WITH_WARNINGS`; `main` untouched at `b9109d1`, no push, no merge)
- **Contract:** [phase05b_installation_and_clients.md](file:///home/loki/Code/OntoGraph/docs/contracts/phase05b_installation_and_clients.md)
- **Verdict:** **`PASS_WITH_WARNINGS`**

## 1. Existing Implementation Inspected

- Packaging & dependencies: [pyproject.toml](file:///home/loki/Code/OntoGraph/pyproject.toml), `uv.lock` (left untouched — zero new dependencies added), [requirements-ml-cpu.txt](file:///home/loki/Code/OntoGraph/requirements-ml-cpu.txt).
- Setup & MCP surface: [setup_ux.py](file:///home/loki/Code/OntoGraph/src/ontograph/setup_ux.py), [client_configs.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/client_configs.py), [cli.py](file:///home/loki/Code/OntoGraph/src/ontograph/cli.py), [config.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/config.py), [auth.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/auth.py), [lifecycle.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/lifecycle.py), [server.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/server.py), [inference/config.py](file:///home/loki/Code/OntoGraph/src/ontograph/inference/config.py).
- Manifests, docs & licensing: [install_manifest.json](file:///home/loki/Code/OntoGraph/src/ontograph/data/install_manifest.json), [website install_manifest.json](file:///home/loki/Code/OntoGraph/website/src/data/install_manifest.json), [README.md](file:///home/loki/Code/OntoGraph/README.md), [clients.md](file:///home/loki/Code/OntoGraph/docs/mcp/clients.md), [licensing_review.md](file:///home/loki/Code/OntoGraph/docs/release/licensing_review.md).
- Local developer tools inspected: `uv 0.14.0`, `Python 3.12.3`, `opencode v2.6.6`, `agy 1.6.1`, `code 1.151.1` (`codex`, `claude`, `gemini`, `cursor` absent).
- Official online docs checked for all 13 MCP clients plus MCP `2026-07-28` specification (`roots/list` formally deprecated via SEP-2577; supported only for legacy `2025-11-25`/compatible STDIO clients).

## 2. Problems Reproduced & Evidence

1. **No single-entry universal installer:** Users previously ran manual `uv build` + `uv tool install` + manual `.venv-ml` commands.
2. **Staging-directory shebang bug caught during live Phase 5B fresh-install test:** First run of `scripts/install.sh` staged into `venv.staging`, moved to `venv`, and failed with exit code `127` (`/tmp/.../venv/bin/ontograph: required file not found`) because the console script shebang hardcoded `venv.staging/bin/python`. Fixed by having the stable wrapper invoke `"$VENV_DIR/bin/python" -m ontograph "$@"` (and same pattern for `ml-venv` and `install.ps1`).
3. **JSONC files refused instead of preserved:** `setup_ux.py` returned `"manual"` whenever `//`, `/* ... */`, or trailing commas appeared. Replaced with surgical lexical JSONC editing in `jsonc.py`.
4. **Client schema mismatches vs official docs:** Gemini CLI remote HTTP config emitted `"url"` instead of `"httpUrl"`; Devin local STDIO path pointed at `.devin/mcp_config.json` instead of gitignored `.devin/mcp_config.local.json`.
5. **No dynamic workspace switching:** `ontograph serve` required an explicit static `--workspace` path per config, forcing edits when switching repositories.
6. **`setup_ux.py` default mode mismatch & missing diff preview:** `ontograph setup` defaulted to `--mode light` while `serve`/`mcp-config`/`generate_deeplink` defaulted to `auto`; interactive preview printed only the snippet instead of a unified diff.
7. **Model root discovery lacked XDG user path & dev paths appeared in docs:** `docs/mcp/clients.md` and `README.md` referenced `.venv`/`.venv-ml`; `_find_default_models_root()` did not check `~/.local/share/ontograph/models`.

## 3. Files Changed & Why

- **New:**
  - [phase05b_installation_and_clients.md](file:///home/loki/Code/OntoGraph/docs/contracts/phase05b_installation_and_clients.md) — implementation contract.
  - [install.sh](file:///home/loki/Code/OntoGraph/scripts/install.sh) — idempotent, recoverable, zero-sudo POSIX installer (`--light` default, `--with-lightgbm`, `--with-ml-cpu`, `--prefix`, `--bin-dir`, `--from`, `--dry-run`, `--verify-only`, `--skip-doctor`, `--no-setup-hint`, `--allow-root`).
  - [install.ps1](file:///home/loki/Code/OntoGraph/scripts/install.ps1) — unverified native Windows skeleton recommending WSL2.
  - [runtime_manager.py](file:///home/loki/Code/OntoGraph/src/ontograph/runtime_manager.py) — platform detection, `requirements-ml-cpu.txt` strict `==` pin checker, honest 5-state ranker status, staged isolated `ml-venv` installer, local-only SHA-256/symlink/pickle-free model bundle provisioner.
  - [jsonc.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/jsonc.py) — stdlib lexical JSONC parser & surgical nested insert/replace/remove preserving comments and trailing commas.
  - [workspace_resolver.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/workspace_resolver.py) — `--workspace auto` resolution (`ONTOGRAPH_WORKSPACE`/`CLAUDE_PROJECT_DIR` → legacy MCP `roots/list` → authorized launch CWD with nearest `.git` monorepo/nested-repo walk), strict boundaries (`$HOME`, `/`, `--allowed-root`, `file://`, symlink escape, multi-root ambiguity), and bounded LRU `WorkspaceStateRegistry`.
  - [test_phase5b_install_and_dynamic.py](file:///home/loki/Code/OntoGraph/tests/phase05/test_phase5b_install_and_dynamic.py) — Phase 5B unit/integration/fresh-install tests.
- **Modified:**
  - [config.py](file:///home/loki/Code/OntoGraph/src/ontograph/inference/config.py) — XDG user model root lookup (`$ONTOGRAPH_HOME/models`, `$XDG_DATA_HOME/ontograph/models`).
  - [mcp/config.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/config.py) — `dynamic_workspace` (STDIO only; refused on HTTP) and validated `allowed_roots`.
  - [client_configs.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/client_configs.py) — Gemini CLI `httpUrl`, Devin `.devin/mcp_config.local.json`, `dynamic_workspace` / `allowed_roots` / `scope` support (`${workspaceFolder}`, `${CLAUDE_PROJECT_DIR:-.}`, `.`, `auto`).
  - [server.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/server.py) — `_resolve_tool_state` routing across `WorkspaceStateRegistry` with `roots/list` only when advertised (2s timeout) and clean error payloads (`WORKSPACE_UNRESOLVED`, `WORKSPACE_UNAUTHORIZED`, `AMBIGUOUS_WORKSPACE`, `REMOTE_ROOT_REJECTED`).
  - [setup_ux.py](file:///home/loki/Code/OntoGraph/src/ontograph/setup_ux.py) — default `--mode auto`, `--dynamic`, repeatable `--allowed-root`, comment-preserving JSONC merge/disconnect, unified diff preview.
  - [cli.py](file:///home/loki/Code/OntoGraph/src/ontograph/cli.py) — `ontograph runtime {status,verify,install-ml,provision-model}`, `runtime_installed` in `doctor --mcp`, `--workspace auto` + `--allowed-root` in `serve`, `--dynamic` + `--allowed-root` in `mcp-config`.
  - [install_manifest.json](file:///home/loki/Code/OntoGraph/src/ontograph/data/install_manifest.json), [website install_manifest.json](file:///home/loki/Code/OntoGraph/website/src/data/install_manifest.json) (byte-identical), [README.md](file:///home/loki/Code/OntoGraph/README.md), [clients.md](file:///home/loki/Code/OntoGraph/docs/mcp/clients.md) — updated to `./scripts/install.sh`, `ontograph runtime`, no dev-path defaults.
  - [test_setup_ux.py](file:///home/loki/Code/OntoGraph/tests/phase04/test_setup_ux.py) — updated JSONC test from old `"manual"` refusal to comment-preserving merge, idempotency, disconnect, and invalid-JSON refusal.

## 4. Commands Actually Executed

- `bash -n scripts/install.sh && .venv/bin/ruff check && .venv/bin/mypy && .venv/bin/pytest -q -rs` (final green run `task-471`)
- `.venv/bin/python` dynamic switching probe across `aegis-cloud`, `nexus-commerce`, and `OntoGraph`
- `(cd website && npm run build)`
- `.venv/bin/python` `doctor --mcp --json` and `runtime status --json` probes
- `.venv-ml/bin/python` `inspect_runtime_status()` probe
- `grep` check verifying zero `/home/loki` or `.venv-ml` leaks in new scripts/modules/docs/manifests
- `git diff --name-only main -- pyproject.toml uv.lock reports/phase03/ docs/contracts/phase03* artifacts/` and `sha256sum` checks on frozen Phase 3 artifacts

## 5. Actual Test & Benchmark Results

- **`bash -n scripts/install.sh`:** OK.
- **`ruff check`:** `All checks passed!`
- **`mypy`:** `Success: no issues found in 110 source files`
- **`pytest -q -rs`:** **`207 passed, 10 skipped in 45.39s`** (all 10 skips require `torch`/`lightgbm`/`safetensors`). Includes:
  - Fresh isolated `scripts/install.sh` install into temp `--prefix`/`--bin-dir` (`uv` resolved 36 packages, built wheel, created wrapper, verified executable).
  - Repeat idempotent install.
  - Simulated interrupted install recovery (moved `venv`→`venv.prev`, seeded stale `venv.staging` + `.install_state.json` `"staging"`, recovered cleanly and removed staging/prev).
  - `--verify-only` running `ontograph doctor --mcp` (`OntoGraph Doctor: OK`).
  - JSONC create/replace/remove preserving `//`, `/* */`, trailing commas, and refusing `{ /* unterminated` / `{broken json`.
  - Official client schema assertions (Gemini CLI `httpUrl`, Devin `.devin/mcp_config.local.json`, dynamic variables, deeplink).
  - Runtime pin verification (`requirements-ml-cpu.txt` OK; unpinned/URL rejected), `install_ml_runtime(..., dry_run=True)`, remote/symlink/corrupt bundle rejection, valid local `compact_typed_s42_full_v1` provisioning into isolated `models_out`.
  - Dynamic workspace resolution boundaries (monorepo `.git`, nested `.git`, env vars, explicit pin, remote URI rejection, `$HOME`, outside `--allowed-root`, symlink escape, multi-root ambiguous vs sole-indexed, HTTP rejection, cross-repo handle isolation).
- **Real 3-Repo Dynamic Switching (`aegis-cloud` / `nexus-commerce` / `OntoGraph`):**
  - `switch[aegis]: source=mcp_roots status=OK ws=6ae5ec7cb3450f53` → `top1=backend/services/tag_service.py` (`432.5 ms`)
  - `switch[nexus]: source=mcp_roots status=OK ws=b5a16f9f8605d821` → `top1=src/server/services/inventoryService.ts` (`514.63 ms`)
  - `switch[ontograph]: source=mcp_roots status=OK ws=f870ded7104b44eb` → `top1=src/ontograph/setup_ux.py` (`717.96 ms`)
  - Cross-repo `expand_context` (`aegis` handle in `nexus`): **`is_error: True, st: 'INVALID_HANDLE'`**
  - Registry: `3` active isolated workspaces, `3` distinct `workspace_id` values.
- **5-State Runtime Reporting:**
  - In `.venv` (zero-ML): `light` (`runtime_installed=true, loaded=true`), `fast` (`runtime_installed=false, bundle_present=true, bundle_verified=true, loaded=false, active=false`), `graph` (`runtime_installed=false, bundle_present=true, bundle_verified=true, loaded=false, active=false`).
  - In `.venv-ml`: `lightgbm/torch/safetensors/pyyaml: true`; both `lgb_tuned` and `compact_gnn` report `runtime_installed=true, bundle_present=true, bundle_verified=true, loaded=false, active=false` before query execution.
- **Website build:** `astro build` built **16 pages in 3.72s** cleanly with synced `install_manifest.json`.
- **Dev-path leak scan:** `NO_DEV_PATHS_LEAKED` across all new scripts, modules, manifests, `README.md`, and `docs/mcp/clients.md`.

### Supported Platforms

| Platform | Status | Notes |
|---|---|---|
| Linux (`x86_64`) | **VERIFIED** | Tested with Python `3.12.3`, `uv 0.14.0`, fresh isolated `scripts/install.sh` |
| Windows / WSL2 | **PARTIALLY VERIFIED** | Recommended via WSL2 Linux filesystem; native Windows `install.ps1` and NTFS parity are **UNVERIFIED** |
| macOS | **UNVERIFIED** | POSIX script expected to work; macOS CI runner execution pending |

### Supported Clients Matrix (Honest Status)

| Client | Config Target | Dynamic Workspace | Status |
|---|---|---|---|
| OpenCode | `opencode.json` / `~/.config/opencode/opencode.json` | `.` (project) / `auto` (global) | **VERIFIED** (`v2.6.6` live stdio & HTTP prior; LLM turn pending) |
| Generic MCP | `mcp.json` | `auto` + `--allowed-root` | **VERIFIED** (`mcp==2.4.0` + 32/32 prior conformance) |
| Google Antigravity | `~/.gemini/config/mcp_config.json` | `auto` + `--allowed-root` | **PARTIALLY VERIFIED** (`agy 1.6.1` config CLI; GUI/LLM untested) |
| VS Code | `.vscode/mcp.json` (note `.mcp.json` Copilot harness) | `${workspaceFolder}` | **PARTIALLY VERIFIED** (`code 1.151.1` `--add-mcp`/deeplink; GUI/LLM untested) |
| OpenAI Codex | `~/.codex/config.toml` / `.codex/config.toml` | `auto` + `--allowed-root` | **PARTIALLY VERIFIED** (`codex-cli 0.179.0` TOML prior; GUI/LLM untested) |
| Cursor | `.cursor/mcp.json` / `~/.cursor/mcp.json` | `${workspaceFolder}` | **UNVERIFIED** (config generated; not installed here) |
| Claude Code | `.mcp.json` / `~/.claude.json` | `${CLAUDE_PROJECT_DIR:-.}` | **UNVERIFIED** (config generated; not installed here) |
| Gemini CLI | `~/.gemini/settings.json` / `.gemini/settings.json` | `auto` + `--allowed-root` | **UNVERIFIED** (schema fixed to `httpUrl`; not installed here) |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` | `auto` + `--allowed-root` | **UNVERIFIED** (config generated; not installed here) |
| Cline | `~/.cline/data/settings/cline_mcp_settings.json` | `auto` + `--allowed-root` | **UNVERIFIED** (config generated; not installed here) |
| Roo Code | `.roo/mcp.json` | `auto` + `--allowed-root` | **UNVERIFIED** (config generated; not installed here) |
| JetBrains AI | GUI Settings (`As JSON` paste) | `auto` / explicit | **UNVERIFIED** (manual paste only) |
| Devin / Cloud | `.devin/mcp_config.local.json` / Marketplace HTTPS | `auto` (local container) / remote | **UNVERIFIED** (Cloud Devin cannot reach `127.0.0.1`) |

## 6. Before / After Comparison

- **Install entry point:** 3+ manual commands (and `.venv-ml` dev paths in docs) → single `./scripts/install.sh` (`--light` default, `--with-lightgbm`, `--with-ml-cpu`), idempotent, staged, recoverable, zero sudo.
- **Model provisioning:** Unstructured manual copy → `ontograph runtime {status,verify,install-ml,provision-model}` with 5-state status and XDG `~/.local/share/ontograph/models` discovery (no auto-downloads).
- **JSONC client configs:** Refused (`"manual"`) → surgically merged/updated/disconnected preserving comments, trailing commas, and unrelated entries.
- **IDE previews:** Raw snippet only → unified diff preview against existing config + backup outside repo (`0700`/`0600`).
- **Workspace switching:** Static hardcoded `--workspace` path per repo → `--dynamic` client vars (`${workspaceFolder}`, `${CLAUDE_PROJECT_DIR:-.}`, `.`) and STDIO `--workspace auto --allowed-root ...` with per-repo isolated `MCPAppState`.
- **Default setup mode:** `--mode light` → `--mode auto` (consistent across `serve`, `mcp-config`, `generate_deeplink`, `setup`).

## 7. Security & Compatibility Findings

- `pyproject.toml`, `uv.lock`, `reports/phase03/`, `docs/contracts/phase03*`, and `artifacts/` are untouched vs `main`. Frozen SHA-256 digests verified: `94cc6ef1...`, `b7287896...`, `7a4c266e...`.
- Dynamic workspace resolution is **forbidden** on `streamable-http`; on STDIO it rejects `$HOME`, `/`, non-`file://` URIs, query/fragment URIs, symlink escapes, and paths outside `--allowed-root`. Ambiguous multi-root declarations fail closed (`AMBIGUOUS_WORKSPACE`).
- Model provisioning refuses remote URLs, symlinks, extra pickle files, oversized files, and SHA-256 mismatches; zero model weights are auto-downloaded (`auto_download_allowed=False`).
- `scripts/install.sh` refuses UID 0 without `--allow-root`, never calls `sudo`, and never mutates global Python.
- All backwards-compatible flags and existing `doctor --mcp` keys (`runtime_available`, etc.) are preserved.

## 8. Remaining Limitations & Warnings

1. **Platform verification:** macOS and native Windows (`scripts/install.ps1`, NTFS reparse-point parity) remain unverified; WSL2 is recommended on Windows.
2. **Client runtime testing:** 8 of 13 clients (Cursor, Claude Code, Gemini CLI, Windsurf, Cline, Roo Code, JetBrains AI, Devin) are config-generated/schema-checked only; live GUI/LLM turns remain untested on installed editors too.
3. **PyPI distribution & model licensing:** `ontograph` name collision on PyPI remains unresolved; trained model weights stay outside wheels and are not auto-downloaded (`license_commit_verified=False` upstream).
4. **Dependency integrity:** `requirements-ml-cpu.txt` enforces strict `==` version pins, not `--require-hashes` wheel SHA-256 digests.
5. **Online ML download & fallback pip path:** `install_ml_runtime(..., tier="ml-cpu")` was verified with `--dry-run` (to avoid re-downloading multi-hundred-MB CPU PyTorch wheels); `scripts/install.sh` was verified end-to-end with `uv` present rather than uninstalling `uv` to exercise `venv+pip` fallback.
6. **Pre-existing files & prior Phase 5A note:** `opencode.json` / `opencode.json.bak` (`6e2abfc`) remain untouched pending owner approval; manual live OpenCode A/B tests from Phase 5A remain pending.

## 9. Git Status (pre-commit snapshot)

- Branch `phase5a` (base `a303c3b`, `main` untouched at `b9109d1`).
- Scoped Phase 5B commit immediately follows (no push, no merge into `main`).

## 10. Acceptance Verdict

**`PASS_WITH_WARNINGS`**

All Phase 5B core gates passed: zero new runtime dependencies, zero dev-path leaks, zero frozen-artifact edits, `207 passed / 10 skipped` pytest (including isolated fresh install, repeat install, interrupted recovery, and `--verify-only`), `ruff` and strict `mypy` clean (`110` files), Astro website build passing (`16` pages), verified JSONC comment-preserving merge/disconnect, aligned official client schemas, honest 5-state runtime/model reporting with local-only verified provisioning, and live 3-repo dynamic switching with strict cross-repo isolation. Warnings are listed transparently in Section 8.

**STOP — Phase 5B complete. Awaiting explicit owner approval before pushing, merging into `main`, or starting another phase.**
