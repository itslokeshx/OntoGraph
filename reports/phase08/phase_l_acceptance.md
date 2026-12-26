# OntoGraph V2 — Phase L Acceptance Report (Universal Zero-Friction Installation & Onboarding)

**Branch:** `v2` (baseline `eeca09e`, `main` untouched at `f029286`)  
**Target release:** `ontograph-mcp 2.0.0`  
**Phase verdict:** **`PASS_WITH_WARNINGS`** (Linux-verified clean isolated onboarding, zero forbidden archive leaks, live OpenCode `v2.6.6` `RESTART_REQUIRED -> READY`, `469/469` passing tests; warnings preserve **K-BLK-1** model weight licensing and **K-BLK-2** native Windows 11/macOS runner verification as explicitly open)

---

## 1. Executive Summary

Phase L turns OntoGraph V2 into a unified, approachable two-command developer experience requiring zero knowledge of MCP, STDIO, virtual environments, hooks, GNNs, or manual JSON editing:

- **Public target workflow (post-PyPI):**
  ```bash
  uv tool install ontograph-mcp
  ontograph setup
  ```
- **Pre-PyPI workflow (honestly documented until `K-BLK-7` PyPI upload):**
  ```bash
  uv tool install "git+https://github.com/itslokeshx/OntoGraph.git"
  ontograph setup
  ```
- **Required user decisions:** `2` — (1) select coding agent(s), (2) answer `Where are your coding projects?` (plus confirmation to apply).
- **Zero per-prompt user decisions:** Once configured, users reopen their coding agent and write ordinary prompts; the agent decides when to invoke OntoGraph.

## 2. Architecture & Changes Made

| Area | File(s) | Change Summary |
| --- | --- | --- |
| Filesystem semantics & forbidden root hardening (L.6) | [`src/ontograph/workspace.py`](../../src/ontograph/workspace.py), [`src/ontograph/config.py`](../../src/ontograph/config.py), [`src/ontograph/mcp/workspace_resolver.py`](../../src/ontograph/mcp/workspace_resolver.py) | Added `is_case_insensitive_path()` probing actual volume case-sensitivity instead of assuming all macOS APFS volumes fold case; updated `_norm_cmp()` and `workspace_id_for()`. Hardened `is_forbidden_workspace_root()` to reject filesystem/Windows drive roots (`C:\`, `C:\Windows`, etc. even on non-Windows string checks), home dir, OS system dirs, and credential/config dirs (`~/.ssh`, `~/.aws`, `~/.gnupg`, `~/.kube`, `~/.docker`, `~/.config`, `~/.cache`, `~/.local/{state,share}`, `~/Library`, `%APPDATA%`, `%LOCALAPPDATA%`). |
| Honest live host connection verification (L.11) | [`src/ontograph/mcp/observability.py`](../../src/ontograph/mcp/observability.py), [`src/ontograph/mcp/server.py`](../../src/ontograph/mcp/server.py), [`src/ontograph/setup_ux.py`](../../src/ontograph/setup_ux.py) | Added bounded `record_host_connection()` / `load_live_host_connections()` persisting non-sensitive local state in `default_state_root()/connections.json` (`0600`). Internal setup probes set `ONTOGRAPH_SETUP_PROBE=1` and are strictly excluded so `ontograph setup` never fakes `CONNECTED`. Fixed `configure_mcp_logger()` to drop closed `StreamHandler` streams cleanly. |
| Guided onboarding & plain-ASCII UX (L.4–L.15) | [`src/ontograph/setup_ux.py`](../../src/ontograph/setup_ux.py), [`src/ontograph/cli.py`](../../src/ontograph/cli.py) | Added `_TermUI` (`--plain-text`, `NO_COLOR`, `TERM=dumb`, non-UTF-8 ASCII fallback including dash glyph `-`), cross-platform client detection paths, plain-English `human_capability_summary()` (no `Tier 1/2/3` jargon), interactive TTY arrow/Space/Enter selector + numbered fallback, `Where are your coding projects?` prompt, truthful `format_indexing_stages()` (zero fabricated `%` or ETA), `_friendly_error_guidance()`, and full `build_status_report()` wired to `ontograph status [--plain-text] [--json]`. |
| Manifest, website & docs alignment (L.3, L.17) | [`src/ontograph/data/install_manifest.json`](../../src/ontograph/data/install_manifest.json), [`website/src/data/install_manifest.json`](../../website/src/data/install_manifest.json), [`website/src/components/Installer.tsx`](../../website/src/components/Installer.tsx), [`website/src/pages/index.astro`](../../website/src/pages/index.astro), [`website/src/pages/install.astro`](../../website/src/pages/install.astro), [`website/src/pages/setup.astro`](../../website/src/pages/setup.astro), [`website/src/pages/docs/quickstart.astro`](../../website/src/pages/docs/quickstart.astro), [`website/src/pages/benchmarks.astro`](../../website/src/pages/benchmarks.astro), [`README.md`](../../README.md), [`docs/mcp/clients.md`](../../docs/mcp/clients.md) | Updated primary flow to `uv tool install ontograph-mcp` + `ontograph setup` with explicit pre-PyPI GitHub/wheel callout; preserved `"pypi_published": false` and byte-for-byte manifest parity; added Phase K balanced live numbers (`+14.3%` on 38-file bug fix, `-57.4%` on multi-file trace, `320.94 s` PostHog 73K); removed old guided-prompt setup tip; zero `"100%"` hype claims and zero code comments in edited `website/` files. |
| Onboarding test suite & benchmark (L.18, L.19) | [`tests/phase08/test_phase_l_onboarding.py`](../../tests/phase08/test_phase_l_onboarding.py), [`scripts/benchmark_phase_l.py`](../../scripts/benchmark_phase_l.py), [`tests/phase08/test_phase_k_production_readiness.py`](../../tests/phase08/test_phase_k_production_readiness.py) | Added dedicated 10-function / 20-item Phase L onboarding suite (isolated `HOME`/`XDG_*`/cache) and clean isolated wheel benchmark harness; updated `test_k5` to test both `case_insensitive=False` and `case_insensitive=True` on macOS. |

## 3. Clean Isolated Installation Verification (L.8, L.19)

Measured by [`scripts/benchmark_phase_l.py`](../../scripts/benchmark_phase_l.py) into [`phase_l_onboarding_results.json`](phase_l_onboarding_results.json) using a real isolated `uv tool install --force` into an environment with spaces and Unicode in the executable path (`/tmp/.../uv bin café/ontograph`), invoked from an unrelated working directory, with zero repo checkout, zero `PYTHONPATH`, and zero model weights:

| Metric | Measured Value | Limit / Target | Status |
| --- | --- | --- | --- |
| Distribution build time (`uv build --wheel --sdist`) | `1,270.34 ms` | — | PASS |
| Wheel size (`ontograph_mcp-2.0.0-py3-none-any.whl`) | **`727.18 KiB`** (`744,631 B`, `129` entries) | `<= 750 KiB` | PASS |
| Sdist size (`ontograph_mcp-2.0.0.tar.gz`) | **`688.81 KiB`** (`705,339 B`, `139` entries) | — | PASS |
| Forbidden leaks (weights/datasets/reports/eval) | **`0` wheel / `0` sdist** | `0` | PASS |
| Isolated `uv tool install --force <wheel>` (warm uv cache) | `94.66 ms` | — | PASS |
| Interactive setup (38-file fixture, spaces + Unicode path, real handshake) | `46,450.96 ms` (`16,026.14 ms` on earlier run under lighter load) | exit `0` | PASS |
| Plain-text strict ASCII (`setup` & `status`) | **`True` / `True`** (0 ANSI escapes, 0 non-ASCII glyphs) | Strict ASCII | PASS |
| Compact MCP `tools/list` wire JSON | **`1,827 B`** (`3` tools) | `<= 1,900 B` | PASS |
| First useful MCP query (isolated subprocess cold start) | `1,260.15 ms` | — | PASS |
| Warm MCP query p50 | **`50.20 ms`** | — | PASS |
| Max inline Markdown response | **`2,794 B`** | `<= 9,800 B` | PASS |
| Session repeat dedup (`exact_symbol`) | `370 B` (`19.05 ms`, smaller than `780 B` initial) | smaller | PASS |
| Isolated `ontograph run` terminal compression | `15,273 B -> 619 B` (**`-95.95%`**, exit `1` preserved, failure retained, `220.45 ms`) | loss-safe | PASS |
| Medium repo (`1,050` files) `ontograph setup` | `3,480.63 ms` (`SCHEDULED`, `runtime_verified=True`) | background | PASS |
| Medium repo (`1,050` files) full cold index / 1-file sync | `756.96 ms` / `358.08 ms` | — | PASS |
| `torch` imported on read path | **`False`** | `False` | PASS |

*Note on setup latency variance:* The interactive small-repo setup took `16.03 s` on the first benchmark run and `46.45 s` on the final run (the internal `doctor` + full index + handshake steps completed in `43.99 s` total on that run, with the real subprocess handshake itself taking `1.71 s`). Optimizing cold `ontograph setup` wall time (avoiding redundant re-imports between `index` and `doctor` calls) is a non-blocking post-2.0 polish item.

## 4. Clean No-Model-Bundle Default vs Dev Env Comparison (L.8)

Because trained GNN/LightGBM weights are intentionally excluded from the MIT wheel (**K-BLK-1**), both conditions were measured on the same 4 commerce queries (`exact_symbol`, `nl_symptom`, `tax_symptom`, `vague_log`):

| Condition | Active Ranker | Hit@1 | Hit@3 | Median Latency | `degraded` | `torch_loaded` |
| --- | --- | --- | --- | --- | --- | --- |
| **Clean isolated wheel (no model weights)** | `light_c1` (deterministic lexical + graph) | **`3/4`** | **`4/4`** | **`11.23 ms`** | `False` | `False` |
| **Dev environment (local bundle present)** | `compact_gnn` (Pure-NumPy Rel-GATv2) | **`4/4`** | **`4/4`** | **`16.16 ms`** | `False` | `False` |

On the clean default install, `tax_symptom` ranked `models/order.py` #1 and `services/tax.py` #2 (still inside top 3; end-to-end isolated MCP Markdown hit expected files on `4/4` queries).

## 5. Verbatim Onboarding Transcripts

### `ontograph setup --workspace ".../projects café/commerce_app" --plain-text`

```text
  OntoGraph
  Local code intelligence for your coding agents.

  Detected coding agents:
    * OpenCode
      Code intelligence + automatic output optimization
    * Antigravity
      Code intelligence (automatic terminal optimization unavailable)
    * VS Code
      Code intelligence (automatic terminal optimization unavailable)

  Select coding agent(s) - comma-separated for multiple (or `all` for detected):

     1. Antigravity          - Code intelligence (automatic terminal optimization unavailable)
     2. VS Code / Copilot    - Code intelligence (automatic terminal optimization unavailable)
     3. Cursor               - Code intelligence (automatic terminal optimization unavailable)
     4. OpenCode             - Code intelligence + automatic output optimization
     5. Claude Code          - Code intelligence + terminal hook config (unverified locally)
     6. OpenAI Codex         - Code intelligence (automatic terminal optimization unavailable)
     7. Gemini CLI           - Code intelligence (automatic terminal optimization unavailable)
     8. Other MCP client     - Code intelligence (automatic terminal optimization unavailable)
     9. Windsurf             - Code intelligence (automatic terminal optimization unavailable)
    10. Cline                - Code intelligence (automatic terminal optimization unavailable)
    11. Roo Code             - Code intelligence (automatic terminal optimization unavailable)
    12. JetBrains AI         - Code intelligence (automatic terminal optimization unavailable)
    13. Devin                - Code intelligence + terminal hook config (unverified locally)
     0. CLI-only mode        - local terminal optimization only (no editor changes)

  Selection [Enter for all detected]: 
  Where are your coding projects?
  Only authorized project folders will be accessed.
  Authorizing a parent folder does not index every repository inside it.

    1. Current project only: /tmp/og_phase_l_bench__y8ajzz2/projects café/commerce_app
    2. Projects folder: /tmp/og_phase_l_bench__y8ajzz2/projects café (auto-handles projects you open inside)
    3. Enter custom project folder(s) (comma-separated for multiple)

  Choose access scope [1/2/3, default 1]: 
  Review setup
  Project:    /tmp/og_phase_l_bench__y8ajzz2/projects café/commerce_app
  Agent(s):   OpenCode
    * OpenCode: Code intelligence + automatic output optimization
  Safety:     Read-only access; your source files are never modified.

  Apply setup and verify local runtime? [Y/n] 
  [OK] Environment ready

  Preparing your project...
    [OK] Discovering source files       Done
    [OK] Building code understanding    Done
    [OK] Linking dependencies           Done
    [OK] Preparing search               Done
  [OK] Local runtime checked
  [OK] OpenCode config created: /tmp/og_phase_l_bench__y8ajzz2/projects café/commerce_app/opencode.json
  [OK] OpenCode output optimizer created: /tmp/og_phase_l_bench__y8ajzz2/projects café/commerce_app/.opencode/plugins/ontograph.js
  [OK] OpenCode instructions created: /tmp/og_phase_l_bench__y8ajzz2/projects café/commerce_app/AGENTS.md
  [OK] Local runtime verified (3 tools, 1827 B, 1712.63 ms)

  Setup status: RESTART_REQUIRED (43985 ms)
  * Project status: ready
  * Automatic output optimization: enabled for OpenCode
  * OpenCode: RESTART_REQUIRED

  OntoGraph is configured. Reopen OpenCode to activate it.
  Check live connection and project readiness anytime with `ontograph status`.
```

### `ontograph status --workspace ".../projects café/commerce_app" --plain-text`

```text
OntoGraph Status (RESTART_REQUIRED)
  Installed:    ontograph-mcp==2.0.0
  Agents:       OpenCode [RESTART_REQUIRED]
  Connected:    No active agent session detected
  Project:      /tmp/og_phase_l_bench__y8ajzz2/projects café/commerce_app (ready)
    * Discovering source files       Done
    * Building code understanding    Done (43 files)
    * Linking dependencies           Done
    * Preparing search               Done
  Terminal opt: Active (OpenCode)
  Next step:    Reopen OpenCode to activate OntoGraph.
```

## 6. Live Host Verification (`opencode v2.6.6`, L.11)

Executed against the clean isolated `uv tool install` binary (no repo checkout):

- Before host launch: `ontograph status` reported **`RESTART_REQUIRED`** (`connected_clients: []`, setup probe excluded).
- After starting `opencode serve --port 0` in the configured workspace: `opencode mcp list --server <url>` reported **`✓ ontograph  connected`**.
- During live session: `ontograph status` transitioned truthfully to **`READY`** (`live_host_sessions_detected: 1`, `client_name: "opencode"`, `transport: "stdio"`, `live: true`).

See [`phase_l_client_matrix.md`](phase_l_client_matrix.md) for all 13 clients and verification levels.

## 7. Security & Boundary Hardening (L.6, L.18)

All 20 Phase L onboarding acceptance items are tested in [`tests/phase08/test_phase_l_onboarding.py`](../../tests/phase08/test_phase_l_onboarding.py) (`10/10` passed, isolated `HOME`/`XDG_*`/cache):

- Durable launcher resolution rejects ephemeral `uvx`/temp cache paths; arbitrary `cwd` and spaces/Unicode paths work.
- Single/multi-client selection verified in both plain-text (`2,4`) and TTY arrow/Space/Enter paths.
- Forbidden directory rejection verified for `~`, `/`, `/etc`, `/usr`, `/bin`, `/proc`, `~/.ssh`, `~/.aws`, `~/.config`, `~/.gnupg`, `C:\`, `C:\Windows`, outside `--allowed-root`, and escaping symlinks.
- macOS volume case-sensitivity checked via `is_case_insensitive_path()` rather than unconditional lowercasing (`case_insensitive=False` preserves case + NFC; `case_insensitive=True` folds case + NFC).
- Non-Git multi-repo switching isolates caches and terminal recovery handles cleanly.
- JSONC comments, unrelated MCP servers, Claude Code hooks/permissions, and unrelated `CLAUDE.md` content preserved; repeated setup is idempotent (`unchanged`); `--rollback` restores exact pre-setup bytes; `--repair` fixes corrupted OntoGraph-owned configs and deleted plugins.
- Legacy cache-resident `install_ownership.json` migrates cleanly into `default_state_root()`.

## 8. Final Verification Gate Results (L.19)

| Command / Check | Result |
| --- | --- |
| `uv lock --check` | **PASS** (`Resolved 65 packages in 2ms`) |
| `.venv/bin/ruff check` | **PASS** (`All checks passed!`) |
| `.venv/bin/mypy` (strict) | **PASS** (`Success: no issues found in 129 source files`) |
| `.venv/bin/pytest -q -rs` | **PASS** (`469 passed, 11 skipped, 2 warnings in 173.99s`; 11 skips are optional `torch`/`lightgbm`/`safetensors`) |
| `tests/phase08/test_phase_l_onboarding.py` | **PASS** (`10 passed in 61.39s`) |
| `tests/phase04/test_setup_ux.py` + `test_phase_h` + `test_phase_k` | **PASS** (`24 passed in 20.53s`) |
| `cd website && npm run typecheck && npm run build` | **PASS** (`20 page(s) built in 4.28s`) |
| `uv build --wheel --sdist` | **PASS** (`727.18 KiB` wheel, `688.81 KiB` sdist, `0` leaks) |
| Manifest byte parity (`cmp -s`) | **PASS** (`MANIFEST_PARITY_OK`) |
| `scripts/install.ps1` strict CRLF | **PASS** (`PS1_CRLF_OK`) |
| Frozen Phase 1–3 diff vs `f029286` | **PASS** (`0` bytes changed — `FROZEN_DIFF_ZERO_OK`) |

*Warnings observed in pytest:* 2 non-blocking `MCPDeprecationWarning` notices from `mcp` SDK (`roots` capability deprecated as of `2026-07-28`, SEP-2577).

## 9. Preserved Open Risks & Blockers (K-BLK-1 through K-BLK-9)

All 9 Phase K items are tracked unchanged in [`final_release_checklist.md`](final_release_checklist.md):

- **High (conditional gates):** `K-BLK-1` (model weights unapproved for redistribution — excluded from wheel/sdist, `light_c1` default verified) and `K-BLK-2` (native Windows 11 & macOS runtime runners unverified).
- **Medium/Low (non-blocking, disclosed):** `K-BLK-3` (PostHog 73K `320.94 s` cold index), `K-BLK-4` (free-tier LLM throttling/sample size), `K-BLK-5` (OpenCode-only live native hook verification), `K-BLK-6` (single-seed GNN & NestJS overlap), `K-BLK-7` (PyPI upload owner-gated), `K-BLK-8` (no head-to-head competitor live runs), `K-BLK-9` (small-repo `+14.3%` overhead on `K-LIVE-1` vs `-57.4%` on `K-LIVE-2`).

## 10. Explicit Answers to the 10 Phase L Readiness Questions

1. **Can an ordinary developer install and configure OntoGraph in two commands once `ontograph-mcp` is on PyPI?** **Yes** (`uv tool install ontograph-mcp` + `ontograph setup`; pre-PyPI GitHub/wheel commands are documented honestly today).
2. **Does `ontograph setup` avoid asking users about MCP, STDIO, venvs, GNNs, hooks, or manual JSON editing?** **Yes** — only agent selection, project-folder authorization (`Where are your coding projects?`), and confirmation are asked in plain language.
3. **Does setup preserve existing editor comments, unrelated MCP servers, permissions, hooks, and instruction files?** **Yes** — verified via `test_l11_l12_l13` (JSONC comments, custom server, Claude permissions/hooks, `CLAUDE.md`, idempotency, and `--rollback`).
4. **Does setup avoid falsely reporting `CONNECTED` before a real host agent connects?** **Yes** — internal setup probes pass `ONTOGRAPH_SETUP_PROBE=1` and are excluded from `connections.json`; `setup` and `status` honestly report `RESTART_REQUIRED` until a live non-probe host PID connects (verified live on `opencode v2.6.6`).
5. **Does the clean wheel work without model weights, PyTorch, GPUs, cloud services, or automatic downloads?** **Yes** — verified in an isolated `uv tool install` environment (`light_c1`, `3/4` Hit@1, `4/4` Hit@3, `11.23 ms` median, `torch_loaded = False`, `0` model weights in wheel/sdist).
6. **Does `ontograph status` answer installation, agent config, live host connection, project stage, terminal optimization, and next step?** **Yes** — verified in both `--plain-text` (strict ASCII) and `--json`.
7. **Are unsafe workspace roots and symlink escapes blocked?** **Yes** — home, `/`, OS system dirs, credential dirs, Windows drive roots (`C:\`, `C:\Windows`), outside `--allowed-root`, and escaping symlinks are rejected.
8. **Are native Windows 11 and macOS verified end-to-end?** **No** — both remain explicitly **`UNVERIFIED`** pending native CI runners (`K-BLK-2`), although macOS APFS case-sensitivity probing and Windows drive-root guards are implemented and unit-tested.
9. **Are trained GNN/LightGBM weights approved for bundling or auto-download in `ontograph-mcp 2.0.0`?** **No** — `K-BLK-1` remains open; zero weights are bundled or downloaded.
10. **Is the codebase ready for implementation freeze and owner-gated release review?** **Yes (conditional on Linux-only verification & no bundled weights)** — all automated gates pass (`469/469`), frozen Phase 1–3 research is untouched (`0` bytes vs `f029286`), and owner-gated actions (push, macOS/Windows CI, PyPI upload, merge to `main`) have not been executed.

## 11. Next Steps (Owner-Gated Only)

1. Review this report and [`final_release_checklist.md`](final_release_checklist.md).
2. Approve pushing `v2` and running `.github/workflows/mcp-compat.yml` on `macos-latest` and `windows-latest` to close `K-BLK-2`.
3. Approve PyPI Trusted Publishing for `ontograph-mcp` (`K-BLK-7`) and merging `v2` into `main` when ready.

## 12. Phase L Verdict

**Verdict: `PASS_WITH_WARNINGS`** — implementation freeze complete on local branch `v2` pending owner review and approval.
