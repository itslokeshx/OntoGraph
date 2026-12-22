# OntoGraph Phase 4G Acceptance Report — Real-World MCP Integration, Acceptance & Release Candidate (`v0.1.0-rc1`)

- **Date:** 2026-12-22
- **Branch:** `phase4` (starting commit `43e2846834153f130c8363dbdd9dcd1b359fb840`; **not** merged into `main`, **not** published, **not** pushed)
- **Overall Gate 4 / Release Candidate Verdict:** **`PASS_WITH_WARNINGS`** *(all local Linux engineering, clean packaging, conformance, security, workflow, scalability, and regression checks passed; warnings cover unverified vendor GUI/paid clients, live external OAuth IdP, macOS/native Windows CI execution, missing `LICENSE`, and Phase 3 single-seed G3 caveats)*
  - **Local Linux Release (`stdio` & loopback `streamable-http`):** **`PASS`**
  - **Remote Non-Loopback / Live External OAuth IdP:** **`RESTRICTED / UNVERIFIED`**
  - **macOS & Native Windows NTFS Parity:** **`UNVERIFIED`** *(use WSL on Windows until Windows CI passes)*
  - **PyPI Publication:** **NOT PUBLISHED** *(local wheel & sdist verified)*
- **Hardware / Runtime:** Linux Mint (`Linux-7.0.0-44-generic-x86_64-with-glibc2.39`), Intel Core i5-1135G7 (4C/8T), Python `3.12.3`, `mcp==2.4.0`, `@modelcontextprotocol/conformance@0.2.0`.

---

## 1. Critical Real-World Release Bugs Caught & Fixed in Phase 4G

1. **Missing Core Runtime Dependency (`pathspec`) — Release Blocker Caught & Fixed:**
   - Building `ontograph-0.1.0-py3-none-any.whl` and installing into a brand-new venv failed immediately with `ModuleNotFoundError: No module named 'pathspec'` (`ontograph/index/inventory.py:16`), because `pathspec` had only been present transitively in `.venv`.
   - Audited **all** non-training top-level imports across `src/ontograph/`; added `"pathspec>=0.12"` to `[project].dependencies` in `pyproject.toml`, re-locked `uv.lock`, rebuilt wheel + sdist, and verified clean offline/local installs.
2. **OpenCode v2.6.6 Schema Mismatch — Caught & Fixed:**
   - Running `opencode mcp add` on the installed `opencode v2.6.6` binary showed the real v2 schema uses `"mcp": {"servers": {"ontograph": ...}}` (NOT `"mcp": {"ontograph": ...}`).
   - Updated `src/ontograph/mcp/client_configs.py` and `tests/phase04/test_mcp_server.py` to match verbatim.
3. **Large-Repo Linear Metadata Scans (`PurePosixPath` + `6 × N` Test Loop) — Fixed:**
   - Profiling `5,000`-file `get_task_context` revealed `89%` (`852 ms / 957 ms`) was `PurePosixPath` allocation inside `_infer_file_role()` (called `35,030` times = `7×` per file!).
   - Replaced `PurePosixPath` with pure-string splits and single-pass test/config collection in `intelligence/context.py` and `intelligence/architecture.py` (zero semantic change). See Section 5 for dramatic `2.2×–7.8×` speedups across `1K–50K` files.

---

## 2. Clean Installation & First-Run Verification

Built cleanly via `uv build --out-dir /tmp/og_dist` (`ontograph-0.1.0-py3-none-any.whl` `~393 KB`, `ontograph-0.1.0.tar.gz` `~5.0 MB`; all temp artifacts cleaned up afterward):

| Installation Path | Packages | Result |
| --- | ---: | --- |
| Clean venv core wheel (`ontograph-0.1.0-py3-none-any.whl`) | `8` (zero `mcp`/`torch`/`lightgbm`) | **PASS** (`doctor ok=True`, `serve` gives exact install hint, `doctor --mcp` verifies model bundles without ML deps) |
| Clean venv wheel + `[mcp]` extra | `36` (zero `torch`/`lightgbm`) | **PASS** (`doctor --mcp ok=True`, `sdk=2.4.0`, `proto=2026-07-28`, `lightgbm_tuned=ok`, `compact_gnn=ok`) |
| `uvx --from .../ontograph-0.1.0-py3-none-any.whl[mcp]` | `36` | **PASS** (`uvx ok=True`, `sdk=2.4.0`) |
| `pipx install .../ontograph-0.1.0-py3-none-any.whl[mcp]` (isolated `PIPX_HOME`) | `36` | **PASS** (`pipx ok=True`, `sdk=2.4.0`) |
| Corrupted / missing model bundle dir (`doctor --mcp --model-dir`) | — | **PASS** (`lightgbm_tuned=invalid`, `compact_gnn=missing`, clear fallback hints to `light` C1) |

*(Model bundles live outside the lean wheel; exact SHA-256 receipts in [`docs/release/model_provenance.md`](../../docs/release/model_provenance.md).)*

---

## 3. Client Compatibility (Honest Tested vs Untested Split)

Machine-readable receipt: [`phase04g_client_compatibility.json`](phase04g_client_compatibility.json).

- **Protocol + Conformance-tested (`mcp==2.4.0` + `@modelcontextprotocol/conformance@0.2.0`):**
  - Generic MCP SDK v2 (`2026-07-28`, `stdio` & loopback `streamable-http`) — `tools-list` `4/4`, `caching` `7/7`, `http-header-validation` `14/14`, `dns-rebinding-protection` `2/2` (**PASS**).
  - Generic MCP legacy (`2025-11-25`, `stdio` & loopback `streamable-http`) — `tools-list` `3/3`, `dns-rebinding-protection` `2/2`, plus `output_mode="text"` verified (**PASS**).
- **Installed locally — Config-CLI verified / NOT GUI-tested (no user settings modified, no paid APIs invoked):**
  - **OpenCode `v2.6.6`:** `opencode mcp add` schema exact match (`mcp.servers.<name>`). Headless `opencode mcp list` returned `No MCP servers configured` in isolated temp dir, so live tool discovery inside OpenCode UI is **unverified**.
  - **VS Code `1.151.1`:** Present with `--add-mcp`; not modified or Copilot-invoked.
  - **Google Antigravity `agy 1.6.1`:** Present (`~/.gemini/antigravity/mcp_config.json` absent); not modified.
- **Not installed (documentation-verified config generators only):** Cursor, Claude Code, OpenAI Codex, Gemini CLI, Windsurf, Cline, Roo Code, JetBrains AI Assistant, Devin / Cloud Agents.

---

## 4. Workflows, IDE Lifecycle, AST Coverage & Preliminary Byte Accounting

Source receipt: [`phase04g_workflow_evaluation.json`](phase04g_workflow_evaluation.json).

- **10 representative workflows** (`architecture`, `feature`, `bug_python`, `bug_js`, `bug_fullstack_50000l`, `refactor`, `symbol` across `full_stack_web_13f` and real `ontograph_real_441f`): **`avg_gold_recall = 1.000`** (`10/10` gold files/targets retrieved!).
- **IDE lifecycle** (disposable Git repo): `NOT_INDEXED` → initial index (`gen:1:60f94e634319`) → add/modify detected as `stale` (`live_dirty_detected=True`) → incremental sync invalidated old handle (`STALE_HANDLE`) → rename & delete synced → Git branch switch (`feature/coupons`) + simulated restart found `branch_fn` (`OK`) and rejected old handle (`INVALID_HANDLE`).
- **Real OntoGraph repo AST coverage (honest denominator, NOT 100% semantic coverage):**
  - `531` discovered entries (`66` excluded, `451` indexed)
  - `209` supported Python/JS/TS/TSX source files · `256` non-AST/config/docs/JSON indexed lexically
  - `347` full parse records (includes JSON/structured non-AST records), `14` partial extraction files, `0` failed parse files.
- **Preliminary local byte accounting (`est_utf8_div3`, `exact=False` — NOT provider billing tokens, NOT Phase 5 paired agent eval):**
  - `7` MCP tool schemas overhead (sent once/turn): `6,649 B` (`2,217` est tokens)
  - Tiny `full_stack_web_13f` (`1,938 B` total source): `7` responses = `10,226 B` (toy fixtures are smaller than JSON envelopes!)
  - Real `ontograph/src` (`1,489,712 B` source-only, excluding `__pycache__`): `3` responses (`get_codebase_context`, `find_symbol`, `trace_dependencies`) = **`6,906 B`** (`+6,649 B` schemas = `13,555 B` vs `4,469,136 B` for 3 full `src/` reads). *No statistical superiority or actual coding-agent token-savings claim is made prior to Phase 5.*

---

## 5. Before vs After Scalability (`reports/phase04/phase04f_scalability.json`)

| Tier | `get_codebase_context` `p95` (4F → **4G**) | `get_task_context` `p95` (4F → **4G**) | `find_symbol` `p95` | `trace` `p95` | `conc=8` | `VmHWM` / Steady `VmRSS` | Budget % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `ontograph_real_400f` | `86.06 →` **`39.42 ms`** (`2.2×`) | `87.03 →` **`68.92 ms`** | `6.14 ms` | `16.96 ms` | `53.33 ms` | `205.9 / 205.9 MiB` | `100%` |
| `synthetic_1000f` | `44.23 →` **`29.26 ms`** | `85.40 →` **`12.84 ms`** (`6.7×`) | `5.51 ms` | `6.07 ms` | `52.84 ms` | `118.7 / 118.7 MiB` | `100%` |
| `synthetic_5000f` | `85.96 →` **`32.12 ms`** (`2.7×`) | `390.33 →` **`60.82 ms`** (`6.4×`) | `7.49 ms` | `8.04 ms` | `59.03 ms` | `160.9 / 160.9 MiB` | `100%` |
| `synthetic_10000f` | `156.14 →` **`112.26 ms`** | `716.75 →` **`96.21 ms`** (`7.4×`) | `8.91 ms` | `12.25 ms` | `64.23 ms` | `214.9 / 197.9 MiB` | `100%` |
| `synthetic_25000f` | `387.53 →` **`157.81 ms`** (`2.5×`) | `1,751.79 →` **`225.30 ms`** (`7.8×`) | `15.48 ms` | `21.28 ms` | `116.13 ms` | `402.0 / 244.4 MiB` | `100%` |
| `synthetic_50000f` | `747.00 →` **`302.08 ms`** (`2.5×`) | `3,401.25 →` **`520.35 ms`** (`6.5×`) | `23.83 ms` | `38.40 ms` | `174.19 ms` | `706.5 / 300.8 MiB` | `100%` |

*(Synthetic tiers test scale/RSS/latency only — not real-world retrieval quality.)*

---

## 6. Final Verification & Frozen Integrity

- **Core `pytest -q`:** **`173 passed, 9 skipped`** (`32.35s`)
- **Offline ML `pytest -q tests/phase04 tests/phase03`:** **`52 passed`** (`18.10s`)
- **Ruff (`src tests eval benchmarks scripts`):** **`All checks passed!`**
- **`mypy src/ontograph`:** **`Success: no issues found in 105 source files`**
- **Official `@modelcontextprotocol/conformance@0.2.0` (Phase 4F, unchanged MCP wire layer):** **`32/32` applicable checks passed**
- **Frozen Phase 1–3 & `artifacts/` diff:** empty
- **Frozen SHA-256 digests unchanged:**
  - `reports/phase03/test_evaluation_protocol.md`: `94cc6ef1fab0d55b314f640a16d6a9913ca557cd5674befffcc6d9ba3e930375`
  - `data/phase03/release_OntoGraph_20K_graphs_v1/SHA256SUMS`: `91fd7a46e000291ae84a4d160a25bad9997fc9d47e90524f1bf88e7c985753c2`
  - `data/phase03_test_release_OntoGraph_20K_graphs_v1/SHA256SUMS`: `ff299b799678a0dc6debeb0a7302b5739242a66419d47568bff2ebae3f48ea4f`

---

## 7. Outstanding Limitations (Release Review Checklist)

1. **No `LICENSE` file yet** — repository owner must select and commit a license before public distribution/PyPI upload.
2. **Not published to PyPI** — `uvx`/`pipx` tested against local wheel only.
3. **IDE GUI live agent loops untested** — OpenCode `v2.6.6` config CLI verified, VS Code `1.151.1` & Antigravity `agy 1.6.1` binaries present (settings left untouched), 9 other clients not installed.
4. **Live remote OAuth IdP & macOS/native Windows CI unverified** — keep non-loopback disabled unless TLS + OAuth/JWT configured; recommend WSL on Windows.
5. **Conservative `est_utf8_div3` estimator (`exact=False`)** — no offline BPE tokenizer installed; Phase 5 will measure actual provider-reported billing tokens and paired task completion.
6. **Phase 3 single-seed scientific caveat** — all 5 full models remain `seed=42` with homogenized GNN ablation skipped.
7. **Pattern-based redaction** — defense-in-depth only, not a universal guarantee.

---

## 8. Changed Files (Phase 4G)

- `pyproject.toml`, `uv.lock` *(added missing core runtime dependency `pathspec>=0.12`)*
- `src/ontograph/intelligence/context.py`, `src/ontograph/intelligence/architecture.py` *(pure-string path parsing + single-pass test/config scan)*
- `src/ontograph/mcp/client_configs.py`, `tests/phase04/test_mcp_server.py` *(OpenCode v2.6.6 `mcp.servers` schema fix)*
- `src/ontograph/cli.py` *(`doctor --mcp --model-dir` bundle integrity + troubleshooting hints)*
- `scripts/evaluate_phase04g_workflows.py`
- `docs/mcp/AGENT_INSTRUCTIONS.md`, `docs/mcp/README.md`
- `docs/release/model_provenance.md`, `docs/release/release_notes_v0.1.0.md`
- `docs/contracts/phase04g_release.md`
- `reports/phase04/phase04f_scalability.json` *(updated post-4G optimization)*
- `reports/phase04/phase04g_client_compatibility.json`, `reports/phase04/phase04g_workflow_evaluation.json`, `reports/phase04/phase04g_acceptance.md`
- `README.md`

## 9. Closure Pass (`43a60ab` → `0.1.0rc1`)

1. **Version consistency resolved (PEP 440):** Updated `pyproject.toml`, `src/ontograph/__init__.py`, `uv.lock`, and `src/ontograph/mcp/server.py` (reads `ontograph.__version__`) to **`0.1.0rc1`**, producing `ontograph-0.1.0rc1-py3-none-any.whl` and `ontograph-0.1.0rc1.tar.gz`.
2. **Installed-wheel ML mode verification (`light`, `fast`, `graph`):** Built `ontograph-0.1.0rc1-py3-none-any.whl[mcp]` into fresh venv with `lightgbm==4.7.0`, `torch==2.16.0+cpu`, `safetensors==0.8.0`, and `artifacts/models/`:
   - `light`: `status=OK`, `actual=light_c1`, `degraded=False`, `version=c1-v1.1.0`, `top1=web/src/features/orders/submit.ts`
   - `fast`: `status=OK`, `actual=lgb_tuned`, `degraded=False`, `version=lightgbm_lambdamart:iter366:s42`, `top1=web/src/features/orders/submit.ts`
   - `graph`: `status=OK`, `actual=compact_gnn`, `degraded=False`, `version=RelGATv2Reranker:compact:L2:H64:s42`, `top1=web/src/features/orders/submit.ts`
   - `ontograph doctor --mcp --model-dir artifacts/models --json`: `ok=True`, `sdk=2.4.0`, `ml={'lightgbm': True, 'torch': True}`, `bundles={'lightgbm_tuned': 'ok', 'compact_gnn': 'ok'}`.
3. **OpenCode `v2.6.6` root cause & live connection verified:**
   - Why `opencode mcp list --standalone` printed `No MCP servers configured`: OpenCode `v2.6.6` initializes MCP servers **asynchronously** (~1–3s after boot), so `mcp list --standalone` queries `/api/mcp` before initialization completes (and `mcp list --server` omits `location[directory]`).
   - Live isolated `opencode serve` verification against `ontograph`:
     - **`stdio`:** `GET /api/mcp?location[directory]=...` transitioned `pending → connected` (`title="OntoGraph Code Intelligence"`).
     - **`streamable-http`:** Connected at `t=1s` (`status="connected"`, `title="OntoGraph Code Intelligence"`).
     - **Disconnect / reconnect:** `POST /api/experimental/mcp/ontograph/disconnect` → `204` (`disabled`), `POST .../connect` → `204` (`connected`).
     - **CLI list once connected:** `✓ ontograph  connected`.
4. **Codex `0.179.0` (bundled inside VS Code `openai.chatgpt@26.1215.61830`):** Verified in isolated `CODEX_HOME` (`codex mcp add` wrote `[mcp_servers.ontograph]` matching our TOML generator verbatim; `codex mcp list` printed `enabled`).
5. **5 live MCP STDIO demonstrations on OntoGraph (`reports/phase04/phase04g_live_mcp_demos.json`):** `architecture` (`3,060 B`, `40.9 ms`), `new_feature` (`3,771 B`, `79.9 ms`), `locate_bug` (`1,425 B`, `137.0 ms`), `trace_dependencies` impact (`1,628 B`, `13.5 ms`), and `expand_context` (`1,020 B`, `5.0 ms`) — all `st=OK` inside `ontograph-pack-v1` budgets.
6. **Licensing & redistribution audit:** Added [`docs/release/licensing_review.md`](../../docs/release/licensing_review.md) documenting permissive runtime dependencies, `OntoGraph-20K v1.1` `license_commit_verified=False` restrictions, model-weight redistribution considerations, and 4 standard project-license options without choosing one on the owner's behalf.
7. **Post-bump verification on `0.1.0rc1`:**
   - **Ruff:** `All checks passed!`
   - **mypy:** `Success: no issues found in 105 source files`
   - **Core pytest:** `173 passed, 9 skipped in 35.52s`
   - **Offline ML pytest (`tests/phase04 tests/phase03`):** `52 passed in 18.62s`
   - **`@modelcontextprotocol/conformance@0.2.0` (`32/32`, `0` failed, `0` warnings):**
     - `2026-07-28`: `tools-list` `4/4`, `caching` `7/7`, `http-header-validation` `14/14`, `dns-rebinding-protection` `2/2`
     - `2025-11-25`: `tools-list` `3/3`, `dns-rebinding-protection` `2/2`
   - **Frozen Phase 1–3 & artifact integrity:** `git diff --stat` empty across frozen source directories and `artifacts/`; SHA-256 digests unchanged (`94cc6ef1...` protocol, `91fd7a46...` train/val `SHA256SUMS`, `ff299b79...` test `SHA256SUMS`).
8. **Remaining items requiring explicit user approval / GUI interaction:**
   - Global IDE settings for **Google Antigravity `agy 1.6.1`**, **VS Code `1.151.1`**, and **OpenCode `v2.6.6`** were NOT modified without permission, and no paid LLM turns were executed. Run/approve those interactive sessions if full LLM-driven tool execution badges are desired.
   - Repository owner selected the **MIT License** (`LICENSE`, `pyproject.toml` metadata updated) for OntoGraph source code; `Corpus/`/`data/phase03*` remain private and trained weights stay outside the wheel pending upstream dataset-term verification.

**Stopping on `phase4` before merging into `main` or publishing. Waiting for final approval.**
