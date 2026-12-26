# OntoGraph V2 — Phase M Acceptance Report (Final Pre-Release Engineering)

**Distribution:** `ontograph-mcp`  
**Version:** `2.0.0`  
**CLI:** `ontograph`, `ontograph-mcp`  
**License:** `MIT` (source code; model weights excluded from wheel/sdist)  
**Target Branch:** `v2` (compared against `origin/main` = `f029286`, archived on `v1` = `f029286`)  
**Verdict:** **`CONDITIONAL GO`**

---

## 1. Executive Summary & Verdict

OntoGraph V2 (`ontograph-mcp==2.0.0`) passes all local pre-release engineering, security, onboarding, packaging, upgrade, test, static-website, and non-destructive merge gates:

- **Confirmed onboarding blocker fixed (`M.2`):** Launching `ontograph setup` from `~` (home directory) no longer fails before interactive project selection; parent-folder authorization configures global dynamic workspace access cleanly (`indexing_status="ON_DEMAND"`) without indexing `~` or child repositories, and `ontograph status` from `~` succeeds cleanly.
- **Legacy collision & distribution metadata (`M.3`):** Reproduced the exact owner collision (`error: Executable already exists: ontograph`, `uv tool uninstall ontograph -> not installed`), updated `ontograph --version` to report `ontograph 2.0.0 (ontograph-mcp==2.0.0)`, and documented safe inspection + non-destructive migration everywhere.
- **Full automated quality gate (`M.8`):** `uv lock --check` PASS, `ruff check` PASS, strict `mypy` PASS (`129` source files), `pytest -q -rs`: **`477 passed, 11 skipped, 0 failed, 2 warnings`**.
- **Clean release distributions (`M.10`):** `uv build --no-sources` produced a **`729.68 KiB`** wheel (`<= 750 KiB`) and **`691.39 KiB`** sdist; both passed `twine check --strict`, archive hygiene (`0` model weights/checkpoints/datasets/website/caches), and full isolated `uv tool install --no-cache` end-to-end verification outside the checkout.
- **Zero frozen Phase 1–3 diffs:** Verified `0` diff lines against `f029286` across `reports/phase03/`, `docs/contracts/phase03*`, `artifacts/models/compact_typed_s42_full_v1/`, `src/ontograph/retrieval/features.py`, and `src/ontograph/graph/ontology.py`.

### Why `CONDITIONAL GO` (Not Unconditional `GO`)
Two explicit, owner-gated conditions remain before flipping public PyPI availability and removing platform caveats:
1. **Native Windows 11 & macOS CI execution (`K-BLK-2`):** Cross-platform CI matrices (`.github/workflows/ci.yml`, `.github/workflows/mcp-compat.yml`, `.github/workflows/publish.yml`) and `scripts/verify_release_install.py` are implemented and verified locally on Linux, but native `macos-latest` and `windows-latest` runs require pushing `v2` and observing remote GitHub Actions pass.
2. **Model weight licensing (`K-BLK-1`):** Trained GNN/LightGBM weights remain excluded from the MIT wheel and sdist pending upstream dataset licensing verification (`docs/release/licensing_review.md`). Clean installs operate deterministically with full AST/graph/BM25/PageRank/`light_c1` ranking and zero PyTorch.

No remote push, merge into `main`, tag creation, TestPyPI/PyPI upload, or production website deployment was executed in Phase M.

---

## 2. Git & Branch Audit (`M.1`)

- **Local & remote branch state at Phase M start:**
  - `main` = `origin/main` = `v1` = `origin/v1` = `f029286` (`docs(v1): update website, README, GNN dataset docs, and clean uv MCP setup`)
  - `v2` = `origin/v2` = `89b8dbe` (`refactor: remove OrbitSculpture component and clean up unused assets and styles`)
  - Merge base: `f02928618d5d10aafb86f33b091b979abd1f89b7`
  - Pre-Phase-M divergence (`origin/main...v2`): `0` behind, `22` ahead (`146` files changed, `+69,358 / -2,906`).
- **Preserved local user website edits:** `website/src/pages/index.astro` (`100svh` hero, single compact `Get started →` CTA) and `website/src/styles/tokens.css` (`--container-max: 1280px`) were preserved intact and verified in the Phase M build.
- **Frozen Phase 1–3 verification (`git diff f029286 -- ...`):** **`0` changed lines** across all 5 frozen paths.
- **Non-destructive merge preview:** Executed in a detached temporary worktree against `origin/main` (`git worktree add --detach ... origin/main && git merge --no-commit --no-ff v2`): **`CLEAN_NO_CONFLICTS`** (re-verified against final Phase M commit on `v2` before sign-off).

---

## 3. Onboarding Blockers Fixed & Verified (`M.2`)

- **Confirmed root cause:** `src/ontograph/setup_ux.py:1934` previously called `_validate_workspace_path(str(args.workspace))` before determining interactive mode, detecting clients, or prompting `"Where are your coding projects?"`. Running `cd ~ && ontograph setup` crashed with `WorkspaceSecurityError` before showing any prompts.
- **Fixes implemented (`src/ontograph/setup_ux.py`):**
  - Deferred forbidden-launch-directory handling in interactive mode until after client selection, then invoked `_prompt_project_directory()` with up to 3 validated retries (handling drag-and-drop outer quotes, spaces, Unicode, symlink `realpath` checks, and rejecting `~`, `/`, system dirs, credential dirs, and Windows drive/system roots).
  - Added `_looks_like_project_dir()` and `_is_parent_projects_dir()` (bounded, non-symlink-following scan) so selecting a parent container (e.g., `~/Code`) automatically switches to global dynamic authorization (`--workspace auto --allowed-root ...`, `indexing_status="ON_DEMAND"`) without indexing the parent or any child repositories and without writing rules/configs into the parent container.
  - Updated `verify_stdio_handshake(..., parent_only=True)` to launch the real configured STDIO subprocess and verify `initialize` + compact `tools/list` (`3` tools, `<= 1,900 B`) in `ON_DEMAND` parent-only mode without indexing the parent directory.
  - Enabled non-interactive `cd ~ && ontograph setup --client <id> --dynamic --allowed-root <dir> --scope global --yes`, while keeping explicit `--workspace ~` and bare non-interactive `cd ~ && ontograph setup --yes` refused with actionable `--workspace` / `--dynamic --allowed-root` recovery guidance.
  - Hardened `build_status_report()` (`ontograph status`) and CLI-only (`0`) setup when invoked from `~` so neither indexes nor creates a cache for `~`.
- **Regression tests (`tests/phase08/test_phase_m_release.py`):** All M.2 scenarios pass (interactive `~` -> spaces/Unicode single project, interactive `~` -> parent folder with `0` child `index.db`, forbidden/symlink rejection, non-interactive refusal + `--allowed-root` recovery, live subprocess STDIO handshake in `parent_only` mode, `roo-code` project-only guard, `ontograph status` from `~`, CLI-only from `~`, explicit `--workspace ~` refusal).

---

## 4. Legacy Installation Migration Verification (`M.3`)

- **Live reproduction (isolated `UV_TOOL_DIR`/`UV_TOOL_BIN_DIR` with simulated legacy V1 wrapper `~/.local/bin/ontograph`):**
  - `uv tool install <wheel>` failed with `rc=2`: `error: Executable already exists: ontograph (use --force to overwrite)`.
  - `uv tool uninstall ontograph` failed with `rc=2`: `error: \`ontograph\` is not installed`.
  - After inspecting the existing file (`ls -la` / `head -n 5`) to confirm it belonged to a legacy OntoGraph venv and removing only that wrapper, `uv tool install` succeeded (`rc=0`) and installed `ontograph 2.0.0 (ontograph-mcp==2.0.0)`.
- **Distribution identity in CLI (`src/ontograph/cli.py`):** Updated `ontograph --version` to report `ontograph 2.0.0 (ontograph-mcp==2.0.0)` via `importlib.metadata` (with lightweight fallback in source checkouts) without importing heavy runtime modules.
- **Honest scope note:** Python code inside `ontograph-mcp` cannot intercept a `uv` executable collision before `uv` finishes installation; safe inspection + non-destructive migration instructions (never advising blind `--force` over unrelated executables) are now documented in `README.md`, `docs/mcp/clients.md`, `install_manifest.json` (`troubleshooting`), and the rendered `/docs/troubleshooting` page.

---

## 5. Installation Sources, Metadata & Docs Audit (`M.4`)

- **`pyproject.toml`:** Added `[project.urls]` (`Homepage`, `Repository`, `Documentation`, `Issues`), `keywords`, and `classifiers` (`MIT`, `Python 3.11`, `3.12`, `POSIX :: Linux`). Verified `uv lock --check` passes cleanly.
- **Manifest parity (`cmp -s` verified byte-identical):** Updated both `src/ontograph/data/install_manifest.json` and `website/src/data/install_manifest.json`:
  - Pointed pre-PyPI `git_install_ref` and all platform `install` commands to `git+https://github.com/itslokeshx/OntoGraph.git@v2` (preventing pre-merge users from accidentally installing V1 `main`).
  - Added `"upgrade_command": "uv tool upgrade ontograph-mcp"` and the `"error: Executable already exists: ontograph"` troubleshooting entry.
- **Documentation & scripts:** Updated `README.md`, `docs/mcp/clients.md`, `AGENTS.md` (modernized from V1 manual prompts/`./scripts/install.sh`/`ontograph ui` to V2 ordinary-prompt `uv` workflow), `scripts/install.sh`, `scripts/install.ps1` (verified strict CRLF, zero bare LF), `website/src/components/Installer.tsx`, `website/src/components/HomeInstallCard.tsx`, `website/src/pages/docs/quickstart.astro`, and `website/src/pages/setup.astro`.

---

## 6. Core Code Review Findings & Fixes (`M.5`)

Audited indexing, storage, snapshots, workspace confinement, retrieval, context packing, session ledger, MCP server/errors/lifecycle, terminal compression, native adapters, CLI, and setup:

1. **Confirmed security/consistency gap fixed (`src/ontograph/intelligence/adapters.py` + `src/ontograph/workspace.py`):**
   - `adapters.py` previously maintained a minimal duplicate `_is_forbidden_root()` checking only `/` and `~`, whereas `workspace_resolver.py` rejected `/etc`, `/usr`, `~/.ssh`, `~/.aws`, `~/.config`, and Windows drive/system directories.
   - Consolidated `is_forbidden_workspace_root()` and `is_filesystem_root()` into pure-stdlib `src/ontograph/workspace.py` (preserving zero heavy imports on the fast CLI hook path) and routed `adapters.py` and `workspace_resolver.py` through the single source of truth. Added reproducing regression test `test_m6_adapter_cache_dir_rejects_sensitive_and_system_dirs`.
2. **Hardcoded developer test path fixed (`tests/phase05/test_phase5e_harness.py:254`):**
   - Replaced a hardcoded developer desktop path with `tmp_path / "external_workspace"`.
3. **Verified healthy without speculative refactors:**
   - `src/ontograph/storage/database.py`: WAL mode, explicit `BEGIN IMMEDIATE` transactions, `busy_timeout=5000`, `0o600` DB permissions, connection close on exception.
   - `src/ontograph/snapshots.py`: Writer locking (`flock`/`msvcrt`), generation reader leases, corrupt `ready_gen` automatic rollback before orphan GC.
   - `src/ontograph/intelligence/terminal.py`: `subprocess.Popen(..., shell=False)`, streaming bounded readers, POSIX process-group signal propagation, exact exit-code preservation (`0`, non-zero, `126`, `127`, `130`).
   - `src/ontograph/mcp/errors.py`: Traceback-free bounded error envelopes with `sanitize_error_message()`.

---

## 7. Security & Privacy Audit (`M.6`)

- **Tracked files & `origin/main..HEAD` secret/unsafe-call scan (`1,028` tracked files):**
  - **Real credentials/secrets:** **`0`** found in tracked files or V2 Git diffs (`21` pattern matches were all verified synthetic redactor test strings in `tests/` and `scripts/benchmark_*`, e.g., `sk-BENCHSECRETTOKEN...`).
  - **Local machine configs/caches:** **`0`** tracked `.env`, `.mcp.json`, `.cursor/mcp.json`, `.vscode/mcp.json`, or cache files.
  - **Unsafe execution calls in `src/ontograph/`:** **`0`** (`shell=True`, `pickle.load`, `marshal.load`, `yaml.load`, Python `eval`/`exec` absent; 7 grep hits were false positives on `_cmd_retrieve_eval`, `build_inputs_from_retrieval`, and PyTorch `model.eval()` in offline training code).
- **Runtime security controls verified:** `WorkspaceJail` (`O_NOFOLLOW` + `O_NONBLOCK` + symlink/reparse rejection), forbidden root rejection across setup/MCP/hooks, secret-path filtering & `ProductionRedactor`, untrusted source handling, bounded inline outputs (`<= 9,800 B`), and traceback-free JSON-RPC errors.
- **Note on historical research/benchmark manifests:** Historical Phase 1–5 files under `benchmarks/`, `eval/`, and `reports/` contain local machine paths from earlier evaluation runs; frozen Phase 1–3 artifacts and historical receipts were left untouched per invariants.

---

## 8. Model Release & Licensing Gate (`M.7`)

- Audited [`docs/release/licensing_review.md`](../../docs/release/licensing_review.md), [`docs/release/model_provenance.md`](../../docs/release/model_provenance.md), [`phase_k_release_blockers.md`](phase_k_release_blockers.md), and [`final_release_checklist.md`](final_release_checklist.md).
- **Distribution hygiene verified:** Both `ontograph_mcp-2.0.0-py3-none-any.whl` (`129` files) and `ontograph_mcp-2.0.0.tar.gz` (`139` files) contain **`0`** `.pt`, `.pth`, `.ckpt`, `.npz`, `.safetensors`, `.parquet`, or `.onnx` files, and **`0`** files from `artifacts/`, `website/`, `reports/`, `Corpus/`, or `.git/`.
- **Clean no-weights operation verified:** Isolated wheel and sdist installs ran with `ONTOGRAPH_MODELS_DIR` pointing to an empty directory, executing `locate_bug`, `inspect_symbol`, and `expand_context` cleanly via `light_c1` (`degraded: false`, `torch_imported: false`).
- **Repository tracking note:** Research checkpoints and `artifacts/models/compact_typed_s42_full_v1/` remain tracked in Git (`artifacts/` is frozen/excluded from PyPI distributions by `pyproject.toml`); `Corpus/` and raw datasets are not tracked in Git.

---

## 9. Automated Test Gate Results (`M.8`)

| Command | Result | Details |
| --- | --- | --- |
| `uv lock --check` | **PASS** | `Resolved 65 packages in 1ms` |
| `uv sync --locked --extra dev --extra mcp` | **PASS** | `Checked 49 packages` |
| `uv run --locked --extra dev --extra mcp ruff check` | **PASS** | `All checks passed!` (repo-wide including `scripts/`) |
| `uv run --locked --extra dev --extra mcp mypy` | **PASS** | `Success: no issues found in 129 source files` (`strict = true`) |
| `uv run --locked --extra dev --extra mcp pytest -q -rs` | **PASS** | **`477 passed, 11 skipped, 0 failed, 2 warnings`** (`173.55 s`) |

### Audit of All 11 Skipped Tests & 2 Warnings
- **All 11 skips are expected optional ML training/parity tests** (default environment intentionally omits `torch`, `lightgbm`, and `safetensors`):
  - `torch` absent (`6`): `tests/phase03/test_training_models.py` (`L80`, `L132`, `L182`), `tests/phase04/test_inference_parity_and_live.py` (`L251`), `tests/phase05/test_phase2_auto_mode.py` (`L265`), `tests/phase06/test_p0_frontier.py` (`L95`).
  - `lightgbm` absent (`4`): `tests/phase03/test_training_models.py` (`L230`), `tests/phase04/test_inference_artifacts.py` (`L219`), `tests/phase04/test_inference_engine.py` (`L164`), `tests/phase04/test_inference_parity_and_live.py` (`L186`).
  - `safetensors` absent (`1`): `tests/phase04/test_inference_artifacts.py` (`L84`).
- **2 warnings:** Upstream `mcp` SDK `MCPDeprecationWarning` on `sess.list_roots()` (`src/ontograph/mcp/server.py:238`), retained intentionally for MCP `2025-11-25` dynamic root compatibility.

---

## 10. Cross-Platform CI Matrix (`M.9`)

- Upgraded [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml), [`.github/workflows/mcp-compat.yml`](../../.github/workflows/mcp-compat.yml), and added cross-platform smoke runner [`scripts/verify_release_install.py`](../../scripts/verify_release_install.py):
  - **OS × Python matrix:** `ubuntu-latest`, `macos-latest`, `windows-latest` × Python `3.11`, `3.12` (`fail-fast: false`), with SHA-pinned third-party actions.
  - **Verified checks in cross-platform job:** `uv sync --locked`, `tests/phase04/test_mcp_server.py`, `tests/phase04/test_setup_ux.py`, `tests/phase08/test_phase_l_onboarding.py`, `tests/phase08/test_phase_m_release.py`, plus `uv build --no-sources --wheel` and isolated `scripts/verify_release_install.py` covering version identity, home-dir refusal & parent-folder `ON_DEMAND`, spaces/Unicode paths, STDIO MCP (`initialize`, compact `tools/list <= 1,900 B`, `locate_bug`, `inspect_symbol`, `expand_context`), read-only repo invariant, terminal exit-code preservation (`0` and `3`), config preservation + idempotency + disconnect, incremental sync, `status`, `doctor`, and uninstall.
- **Verification status:** Executed end-to-end on Linux (`x86_64`, Python 3.12); **native Windows 11 and macOS runners remain UNVERIFIED until pushed to GitHub Actions.**

---

## 11. Clean Build & Isolated Distribution Results (`M.10`)

Built cleanly via `uv build --no-sources --out-dir /tmp/ontograph_m10_dist`:

| Artifact | Size | Files | Twine `--strict` | SHA-256 | Isolated `uv tool install --no-cache` E2E |
| --- | ---: | ---: | --- | --- | --- |
| `ontograph_mcp-2.0.0-py3-none-any.whl` | `747,191 B` (`729.68 KiB` `<= 750 KiB`) | `129` | **PASSED** | `f0763c81fedbf555353733bf62e38fd0da14a768168fae1e5aeba58922547b24` | **PASS** (`ok: true`, `tools_wire_bytes=1827`, `locate_bytes=877`, `inspect_bytes=133`, `inc_gen=[2,3]`, `term_bytes=629`) |
| `ontograph_mcp-2.0.0.tar.gz` | `707,984 B` (`691.39 KiB`) | `139` | **PASSED** | `317ad9a8088cffad6531fa4b750d3aa3031ebb7f59f2260b63dd09de35e13853` | **PASS** (`ok: true`, `tools_wire_bytes=1827`, `locate_bytes=877`, `inspect_bytes=133`, `inc_gen=[2,3]`, `term_bytes=629`) |

---

## 12. Real End-to-End New-User UX Results (`M.11`)

Executed in a clean isolated `HOME`/`UV_TOOL_DIR`/`UV_TOOL_BIN_DIR` outside the repository checkout (zero `PYTHONPATH`, empty `ONTOGRAPH_MODELS_DIR`):

- **Clean wheel install (`uv tool install`):** `33.15 s`.
- **Interactive launch from `~` (`cd ~ && ontograph setup --client opencode --plain-text`):** Prompted for project path, accepted `~/Code/shop app` (path with space), created `opencode.json` and `.opencode/plugins/ontograph.js`, indexed project, verified live subprocess STDIO handshake, exited `0` (`46.49 s` cold total including first-run indexing & handshake).
- **Full isolated lifecycle (`scripts/verify_release_install.py`):** Verified home refusal, parent-folder `ON_DEMAND` authorization (`0` child `index.db`), pre-existing server preservation (`keep-me`), read-only repository SHA-256 invariance, idempotent re-run (`config_action="unchanged"`), live STDIO MCP calls (`locate_bug`, `inspect_symbol`, `expand_context`), incremental edit freshness (`gen 2 -> 3`), `ontograph status` (both inside repo and from `~`), `ontograph doctor --mcp`, `ontograph run` compression + exit code `3` preservation, `--disconnect` preserving `keep-me`, and `uv tool uninstall ontograph-mcp`.
- **Local `opencode v2.6.6` probe note:** `opencode --version` reported `opencode v2.6.6`, while running a secondary isolated `opencode mcp list` exited `1` because an active user OpenCode background daemon (`opencode.exe serve --service`) already bound `127.0.0.1:49374`. Live OpenCode MCP + native `execute.after` plugin delivery remains verified from Phases H–K on this host without disturbing the user's running daemon.

---

## 13. Performance & Benchmark Regression Check (`M.12`)

### Deterministic Local Microbenchmarks (Phase M — 332-file multi-module Python repo, Linux CPU)
*(Strictly separated from real LLM provider token counts.)*

| Metric | Measured Value | Budget / Gate |
| --- | ---: | --- |
| Cold index (`332` files) | `276.73 ms` | Pass |
| Warm no-op sync | `19.21 ms` | Pass |
| Incremental 1-file edit sync | `55.94 ms` (`gen 1 -> 2`) | Pass |
| Compact MCP `tools/list` wire size | `1,827 B` (`3` tools) | `<= 1,900 B` (Pass) |
| Exact symbol lookup (`inspect_symbol`) | `112.24 ms` / `676 B` | `<= 9,800 B` (Pass) |
| Vague bug localization (`compact_gnn`, Pure-NumPy) | `350.03 ms` cold (`56.77 ms` warm) / `1,003 B` (`target=True`, `torch_imported=False`) | `<= 9,800 B` (Pass) |
| Repeat query dedup | `67.49 ms` / `783 B` | Pass |
| Multi-file impact trace | `16.10 ms` / `148 B` | Pass |
| Terminal output compression (`400` pass + `1` fail) | `21,586 B -> 753 B` (`96.51%` byte reduction, `7.83 ms`, `rc=1` preserved) | Pass |
| Peak process RSS | `123.4 MiB` (start `87.71 MiB`) | Pass |

### Historical Real-LLM Token Measurements (Unchanged from Phase J & K)
- **Phase J paired clean cohort (`n = 48` matched runs, `OpenCode v2.6.6` + `opencode/mimo-v2.6-flash-free`):** `-27.65%` TPST (`51,783.2` vs `71,574.9` Native), `-48.29%` fresh input tokens/solved task, `12/12` vs `10/12` solved; across all `96` scheduled trials (including `37` rate-limit exits), `-3.80%` TPST (`68,472.0` vs `71,180.4`).
- **Phase K live Code Mode (`n = 6`, `0` rate limits):** Multi-file trace (`K-LIVE-2`) `-57.4%` tokens; small 38-file bug fix (`K-LIVE-1`) `+14.3%` overhead; trivial 1-file read (`K-LIVE-3`) `0` MCP calls.

---

## 14. Website Final Verification (`M.13`)

- **Build gate (`cd website && npm ci && npm run typecheck && npm run build`):**
  - `tsc --noEmit`: **PASS (`0` errors)**
  - `astro build`: **PASS (`20/20` static pages built in `4.48 s`)**
- **Static DOM, link, asset & honesty audit (`website/dist/`):**
  - `20/20` pages present, **`0` broken internal links**, **`0` external loaded script/stylesheet/image assets**, **`0` `"100%"` hype claims**.
  - Verified approved clean `100svh` single-CTA homepage preserved (`Get started →`, `OrbitSculpture` absent).
  - Verified `@v2` pre-PyPI commands, `uv tool upgrade ontograph-mcp`, and `error: Executable already exists: ontograph` troubleshooting entry rendered cleanly in static HTML.
- **Browser audit note:** The Phase M automated browser subagent run was explicitly canceled by the user during execution; visual layout of the unchanged homepage (`1440×900` & `1920×1080`, `0` overflow, `0` console errors) was verified in the immediately preceding check before Phase M, and all Phase M website text updates were verified via TypeScript + Astro build + static HTML audit.

---

## 15. PyPI Trusted Publishing Readiness (`M.14`)

Configured [`.github/workflows/publish.yml`](../../.github/workflows/publish.yml) to match the owner's PyPI Trusted Publisher settings verbatim:
- **Trusted Publisher identity:** Project `ontograph-mcp`, Owner `itslokeshx`, Repository `OntoGraph` (`github.repository == 'itslokeshx/OntoGraph'`), Workflow `publish.yml`, Environment `pypi` (`url: https://pypi.org/p/ontograph-mcp`).
- **OIDC authentication:** Zero static tokens or passwords (`PYPI_API_TOKEN` / `TWINE_PASSWORD` absent). Top-level `permissions: contents: read`; `id-token: write` granted **only** in `publish-testpypi` and `publish-pypi`, using `pypa/gh-action-pypi-publish@7245906fb61fa33a13554f9d5fb856fe61758086` (`release/v1`) with `verify-metadata: true`, `print-hash: true`, and `attestations: true`.
- **Triggers & safeguards:** `release: [published]` (gated on `!draft && !prerelease`) and explicit `workflow_dispatch` (`target: testpypi | pypi`, `expected_tag`, with `pypi` gated on `refs/heads/main` or `refs/tags/v*`), plus `concurrency: { group: pypi-publish, cancel-in-progress: false }`.
- **Job isolation:** `validate` → `build` (verifies `name == "ontograph-mcp"` and `v<version>` == tag, `uv build --no-sources`, strips `dist/.gitignore`, `twine check --strict`, archive hygiene confirming exactly 1 wheel + 1 sdist, `SHA256SUMS.txt`, uploads immutable `release-dist`) → `verify-install` (`ubuntu-latest`, `macos-latest`, `windows-latest` wheel + sdist isolated E2E) → `publish-testpypi` / `publish-pypi` (verifies `SHA256SUMS.txt` before publishing).
- **Verified by automated unit test** (`test_m14_publish_workflow_matches_pypi_trusted_publisher`) and local dry-run execution of the exact `build` job script. **No upload or release triggered.**

---

## 16. Upgrade & Migration Lifecycle (`M.15`)

Tested via a **synthetic local older wheel fixture** (`ontograph_mcp-1.9.9-py3-none-any.whl`) installed by name through a local `--find-links` repository and upgraded via real `uv tool upgrade ontograph-mcp --find-links <dir>`:
- **Before upgrade:** `ontograph 1.9.9 (ontograph-mcp==1.9.9)`, configured `opencode.json` (preserving unrelated `other` server), indexed repo (`generation=1`, `state="ready"`).
- **Real `uv tool upgrade ontograph-mcp`:** `Updated ontograph-mcp v1.9.9 -> v2.0.0`, installed `ontograph 2.0.0 (ontograph-mcp==2.0.0)`.
- **Preservation checks:** Executable path stable (`true`), `opencode.json` byte-for-byte preserved including `other` server (`true`), workspace index reused without rebuild (`generation [1 -> 1]`, `state="ready"`).
- **Failed upgrade recovery:** Attempting to install a corrupt `2.0.1` wheel failed cleanly (`rc=1`) while leaving the working `2.0.0` executable and config completely intact (`true`).

---

## 17. Merge Preparation, Draft PR & Rollback Plan (`M.16`)

- **Draft PR Title:** `Release OntoGraph V2.0.0`
- **Draft PR Description:**
  - Summarizes V2 unified distribution (`ontograph-mcp==2.0.0`), adaptive CPU-first retrieval + Minimal Sufficient Evidence Compiler + terminal compression + shared session ledger + zero-friction onboarding (`M.2`–`M.15`), calibrated Phase J/K benchmarks, zero frozen Phase 1–3 diffs, clean `729.68 KiB` wheel, `477 passed / 11 skipped` test suite, and cross-platform CI + Trusted Publishing workflows.
  - Notes that shipped V1 remains preserved on branch `v1` (`f029286`).
- **Release Notes:** Added [`CHANGELOG.md`](../../CHANGELOG.md).
- **Rollback Procedure:**
  1. **Before PyPI publish (Git rollback):** `git revert -m 1 <merge-commit-sha>` on `main` (or restore from preserved branch `v1` at `f029286`). Never force-push `main`.
  2. **After PyPI publish (package rollback):** PyPI releases are immutable (do not delete versions unless critical security incident); yank `2.0.0` on PyPI with a clear reason if a critical regression is discovered, and ship a forward patch release `2.0.1` through `.github/workflows/publish.yml`.
  3. **User rollback:** `ontograph setup --rollback --client <id> --workspace <repo>` restores the outside-repo config backup; `ontograph setup --disconnect` removes only OntoGraph-owned entries.

---

## 18. Remaining Known Risks & Limitations

| ID | Risk / Limitation | Status |
| --- | --- | --- |
| **K-BLK-1** | Trained GNN/LightGBM weights excluded from MIT wheel/sdist pending `OntoGraph-20K` upstream license verification | Mitigated (excluded; `light_c1` default works cleanly; optional local `setup-gnn` supported) |
| **K-BLK-2** | Native Windows 11 & macOS runtime not yet executed on native CI runners | Mitigated (CI workflows wired; docs mark Windows/macOS honestly until remote CI passes) |
| **K-BLK-3** | Very large 73K-file monorepo cold indexing (~5.3 min, ~4 GiB RAM/disk) | Documented (background indexing allows coding to continue) |
| **K-BLK-4 / K-BLK-8** | Limited live LLM sample size (`1` free-tier model) and no head-to-head external competitor benchmark | Documented honestly (no superiority claims) |
| **K-BLK-5** | Native post-tool terminal output replacement live-verified on `OpenCode v2.6.6` only | Documented per host tier (`ontograph run` CLI fallback works everywhere) |

---

## 19. Exact Owner Next Actions (Phase N — Launch Execution)

Execute only after reviewing this report and approving release:

1. **Push `v2` to origin:**
   ```bash
   git push origin v2
   ```
2. **Open PR `v2 -> main` titled `Release OntoGraph V2.0.0`** using the changelog and summary above, and wait for all GitHub Actions jobs in `.github/workflows/ci.yml` (including native `ubuntu-latest`, `macos-latest`, and `windows-latest` × Python 3.11/3.12 smoke jobs + website build) to pass green.
3. **Configure PyPI & TestPyPI Trusted Publishers** in PyPI/TestPyPI project settings for `itslokeshx/OntoGraph` -> `.github/workflows/publish.yml` -> GitHub Environments `testpypi` and `pypi` (with required reviewer protection enabled on `pypi`).
4. **Merge PR into `main`** (preserving `v1` branch at `f029286`).
5. **Run TestPyPI dry-run** via GitHub Actions `workflow_dispatch` on `.github/workflows/publish.yml` (`target: testpypi`, `expected_tag: v2.0.0`) and smoke-test installing from TestPyPI.
6. **Publish `ontograph-mcp==2.0.0` to PyPI** by creating and publishing GitHub Release `v2.0.0` on `main` (which triggers `.github/workflows/publish.yml` -> `publish-pypi` with environment approval).
7. **Post-publish follow-up commit on `main`:** Once `uv tool install ontograph-mcp` resolves cleanly from PyPI, flip `"pypi_published": true` in both `install_manifest.json` files (keeping byte-parity), simplify default install commands from `@v2` git ref to `uv tool install ontograph-mcp`, update platform support badges if macOS/Windows CI passed cleanly, and deploy the updated `website/`.
