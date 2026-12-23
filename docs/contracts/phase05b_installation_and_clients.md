# Phase 5B Implementation Contract — Universal Installation, Runtime Management & One-Time MCP Client Integration

Status: Implemented on branch `phase5a` (after Phase 5A commit `a303c3b`, verdict `PASS_WITH_WARNINGS` with manual live OpenCode A/B tests still pending; pre-merge into `main`).

## Scope & Preserved Guarantees

1. **Zero new runtime dependencies:** Uses Python 3.11+ stdlib, existing core/`[mcp]` dependencies (`mcp==2.4.0`), and pinned `requirements-ml-cpu.txt`. `pyproject.toml` and `uv.lock` stay unchanged.
2. **No developer paths as public defaults:** Never expose `/home/loki/...`, `.venv`, or `.venv-ml` as default install paths. Use XDG-standard isolated roots (`~/.local/share/ontograph`, `~/.local/bin/ontograph`, `~/.local/share/ontograph/models`, or `$ONTOGRAPH_HOME`/`$ONTOGRAPH_BIN_DIR`/`$XDG_DATA_HOME`).
3. **No unverified model redistribution or downloads:** Trained model weights remain outside the wheel and are never auto-downloaded (`docs/release/licensing_review.md`: `license_commit_verified=False` on upstream datasets). Provisioning accepts verified **local** bundles only, rejecting symlinks, extra pickle files, oversized files, and SHA-256/schema mismatches.
4. **Frozen Phase 1–5A invariants preserved:** 40-slot feature schema, ontology hash, model weights, held-out datasets, and frozen Phase 3 evaluation receipts remain untouched. No repo code execution, no sudo, no global Python changes, no silent overwrites of IDE configs.

## Deliverables

1. **Single-Entry Universal Installer (`scripts/install.sh` + unverified `scripts/install.ps1`):**
   - Detects OS and CPU architecture; refuses root unless explicitly overridden; requires no `sudo` or global Python edits.
   - Detects or provisions Python `3.11+` (`uv` when present, otherwise stdlib `venv` + `pip`).
   - Supports `--light` (default zero-ML `[mcp]`), `--with-lightgbm`, `--with-ml-cpu`, `--prefix`, `--bin-dir`, `--from`, `--dry-run`, `--verify-only`, `--skip-doctor`.
   - Stages into temporary directories with an install state marker for idempotent re-runs and recovery after interrupted/partial installs.
   - Exposes a single stable executable (`~/.local/bin/ontograph` or `$ONTOGRAPH_BIN_DIR/ontograph`) and runs `ontograph doctor --mcp`.
2. **Runtime & Local Model Provisioning (`src/ontograph/runtime_manager.py`, `ontograph runtime`, `inference/config.py`, `doctor --mcp`):**
   - Distinguishes clearly for each ranker (`light_c1`, `lgb_tuned`, `compact_gnn`): `runtime_installed`, `bundle_present`, `bundle_verified`, `loaded`, `active`.
   - Keeps `auto` as default ranking policy (`compact_gnn -> lgb_tuned -> light_c1`).
   - Adds XDG user model root (`~/.local/share/ontograph/models`) to default model bundle discovery without developer paths.
   - Provides `ontograph runtime {status,verify,install-ml,provision-model}` with pinned version verification and local-only SHA-256-verified bundle provisioning.
3. **Comment-Preserving JSONC & Official Client Schemas (`src/ontograph/mcp/jsonc.py`, `client_configs.py`, `setup_ux.py`):**
   - Lexical JSONC parser and surgical editor preserving `//` / `/* ... */` comments, trailing commas, and unrelated entries for insert, update, and disconnect operations; validates parse-back and refuses broken syntax without writing.
   - Aligns client schemas with verified official docs (notably Gemini CLI `httpUrl` for remote HTTP and Devin `.devin/mcp_config.local.json` for local STDIO), keeping honest verification tiers (`VERIFIED`, `PARTIALLY VERIFIED`, `UNVERIFIED`).
   - Upgrades `ontograph setup` to default `--mode auto`, emit unified diffs before editing existing files, preserve backups outside the target repo (`0700`/`0600`), support `--dynamic` and repeatable `--allowed-root`, and support `--repair` and `--disconnect`.
4. **Dynamic Workspace Resolution & Session Isolation (`src/ontograph/mcp/workspace_resolver.py`, `config.py`, `server.py`, `cli.py`):**
   - Supports explicit pinned `--workspace <path>` (backwards-compatible default; required for HTTP unless authorized multi-tenant deployment) and STDIO `--workspace auto` with optional repeatable `--allowed-root <dir>`.
   - Priority for `--workspace auto`: (1) explicit client-injected env vars (`ONTOGRAPH_WORKSPACE`, `CLAUDE_PROJECT_DIR`), (2) legacy MCP `roots/list` when client advertises `roots` capability (noting deprecation in MCP `2026-07-28`, SEP-2577), (3) authorized launch CWD with nearest `.git` monorepo/nested-repo resolution bounded before `$HOME`, `/`, or `--allowed-root`.
   - Rejects `$HOME`, `/`, non-`file://` URIs, symlink escapes, path traversal, and paths outside `--allowed-root`. Refuses ambiguous multi-root selections rather than guessing.
   - Routes each canonical workspace to its own isolated `MCPAppState` in a bounded LRU `WorkspaceStateRegistry` (`max_workspaces=8`) with zero cross-repo handle, cache, or session leakage.
5. **Synced Manifest, Docs & Acceptance Report:**
   - Keeps `src/ontograph/data/install_manifest.json` and `website/src/data/install_manifest.json` byte-for-byte identical, updates `README.md` and `docs/mcp/clients.md`, verifies fresh isolated install + recovery + switching + regressions, and writes `reports/phase05/phase05b_installation_acceptance.md`.
