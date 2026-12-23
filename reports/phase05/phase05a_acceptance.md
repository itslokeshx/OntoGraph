# OntoGraph Phase 5A Acceptance Report

**Phase:** 5A — MCP Retrieval Efficiency, Hardening, Expansion Isolation & Dynamic Auto Model Routing  
**Date:** 2026-12-23  
**Branch:** `phase5a` (branched from `main` at `b9109d1`; **not** merged into `main`, **not** pushed)  
**Contract:** [`docs/contracts/phase05a_mcp_efficiency_and_auto_routing.md`](../../docs/contracts/phase05a_mcp_efficiency_and_auto_routing.md)  
**Verdict:** **`PASS_WITH_WARNINGS`**

> All Phase 5A code, security/isolation, contract, regression, zero-ML core, `.venv-ml` real-model routing, frozen Phase 3 digest, and read-only 165K-scale Aegis Cloud benchmark gates passed. Warnings reflect honest scope boundaries: the earlier Desktop OpenCode replay JSON was not present during closure (so deterministic replay was not re-run), live multi-run coding-agent A/B evaluation remains pending, `opencode.json` / `opencode.json.bak` committed in `6e2abfc` contain local machine paths and await owner approval before removal/gitignoring, cold full 165K re-indexing was not re-run, and `.venv-ml` lacks `pytest` (verified via direct Python probes instead of running the ML pytest modules under `pytest`).

---

## 1. Branch Commit History Inspected & Preserved

| Commit | Summary | Status |
| --- | --- | --- |
| `3508d91` | Semantic-default traversal, canonical forward-direction cycle detection, unified `BudgetedExpansionStore`, canonical `symbol_key` handles, progressive guidance, 165K-scale caching | Preserved |
| `dc69ba8` | `find_symbol` `query` alias, honest bundle status, `complete` flag & dedup handles on `locate_bug`, `already_sent`/`force` guard, recovery `hint`s, shortened prompts, `pkg_root` discovery | Preserved (3 defects fixed below) |
| `1fdf40d` | Dynamic `auto` default (`compact_gnn -> lgb_tuned -> light_c1`), `requirements-ml-cpu.txt`, `.venv-ml/`, `allow_gnn`/`max_gnn_nodes`/`max_gnn_edges`, `selection_reason` (`sel`) | Preserved (2 consistency/status fixes below) |
| `6e2abfc` | Committed `opencode.json` and `opencode.json.bak` with hardcoded `/home/loki/...` paths and `--bug-mode light` | Left untouched pending owner approval |
| Closure commit *(this update)* | Fixed reproduced isolation, interval-merge, `mark_sent`, `allow_gnn` status, path-leak, and venv symlink resolution defects; added contract & tests | Applied & verified |

---

## 2. Defects Reproduced & Fixed During Closure

1. **Cross-principal `_sent` leakage (`src/ontograph/context_packing/expansion.py`):** `_sent` was keyed by `(workspace_id, snapshot_id, path)`, allowing Principal A's expansions to cause `already_sent: true` for Principal B on authenticated Streamable HTTP. Fixed by keying on `(workspace_id, snapshot_id, principal_id or "", path)` and passing `principal_id` from `handle_locate_bug` and `handle_expand_context`.
2. **Disjoint interval bounding-box merge (`src/ontograph/context_packing/expansion.py`):** `mark_sent()` merged `[1, 10]` and `[50, 60]` into `[1, 60]`, falsely claiming unsent lines `[11, 49]` were already sent. Fixed by storing sorted merged overlapping/adjacent `(ls, le)` intervals (capped at 16 ranges per key).
3. **Failed `read_source` marked sent (`src/ontograph/context_packing/expansion.py`):** `expand()` called `mark_sent()` even when `read_source()` raised. Fixed with `read_ok` guard and EOF-aware `state_end` handling.
4. **Premature `mark_sent` & dropped rank-#1 handle in `locate_bug`, plus truncated `expand_context` (`src/ontograph/mcp/handlers.py`):** `handle_locate_bug()` marked `c0.path` sent and suppressed its continuation handle before `pack_bug_localization()` ran; under tight budgets where `top_excerpt` was shed, lines were falsely marked sent and no handle was emitted. Fixed by marking sent and excluding the handle only after confirming the packed rank-#1 item retains `complete: true` and `ex`. Also moved `handle_expand_context()` marking after `pack_expansion_result()` (only when `not doc.get("trunc")`), and replaced the full-file read in `handle_locate_bug()` with a bounded `17`-line probe returning exact `eff_end`.
5. **`get_index_status` ignoring `allow_gnn=False` & unsanitized fallback reason (`src/ontograph/mcp/handlers.py`):** `_available_inference_modes()` reported `graph.available=True` even when `ModelHealth` was `UNAVAILABLE` due to `allow_gnn=False`, and returned raw `str(exc)[:80]` on uninitialized bundle checks. Fixed to use `r.health_status == ModelHealth.READY`, sanitize `r.reason`, and emit `bundle_invalid:<ErrorType>` without leaking local paths.
6. **Reproduced `test_setup_ux.py` failure when `.venv/bin` is not on `PATH` (`src/ontograph/setup_ux.py`):** `resolve_ontograph_executable()` called `Path(sys.executable).resolve()`, dereferencing `.venv/bin/python -> /usr/bin/python3.12` and failing to locate `.venv/bin/ontograph`. Fixed by checking `Path(sys.executable).absolute()` before `.resolve()`.
7. **Default drift & doc mismatch (`src/ontograph/mcp/client_configs.py`, `src/ontograph/setup_ux.py`, `README.md`, contracts):** `generate_deeplink()` now defaults `bug_mode="auto"` (matching `generate_client_config`, `MCPServerConfig`, `InferenceConfig`, and `cli.py`); `ontograph setup --mode` accepts `auto` (retaining `light` as onboarding default); `README.md`, `docs/mcp/clients.md`, `docs/contracts/phase04a_inference.md`, and `docs/contracts/phase04e_mcp.md` synced with `auto` mode and `.venv-ml`.

---

## 3. Verification Results

| Gate | Environment / Command | Result |
| --- | --- | --- |
| Ruff lint | `.venv/bin/ruff check` | **`All checks passed!`** |
| Mypy strict | `.venv/bin/mypy` | **`Success: no issues found in 107 source files`** |
| Full zero-ML suite (no `.venv/bin` on `PATH`) | `.venv/bin/pytest -q -rs` | **`199 passed, 10 skipped in 33.45s`** *(all 10 skips strictly require `torch`, `lightgbm`, or `safetensors`)* |
| Phase 5 test suite | `.venv/bin/pytest -q tests/phase05/` | **`17 passed, 1 skipped in 5.91s`** *(skip requires `torch`)* |
| Dedicated CPU ML runtime | `.venv-ml/bin/python` direct probes | **`NON_BUG_ML_FREE=OK`**, **`AUTO_MCP_MODES=OK`**, **`ALLOW_GNN_FALSE=OK`**, **`DOCTOR_ML=OK`**, **`ML_ALL_REAL_CHECKS=OK`**, `.npz` vs `.safetensors` `max_abs_diff = 0.0` |
| Frozen Phase 3 SHA-256 digests | `sha256sum` | **Intact:** `94cc6ef1...` (`test_evaluation_protocol.md`), `91fd7a46...` (`data/phase03/release_OntoGraph_20K_graphs_v1/SHA256SUMS`), `ff299b79...` (`data/phase03_test_release_OntoGraph_20K_graphs_v1/SHA256SUMS`) |

*Earlier `3508d91` receipts (preserved untouched):*
- `reports/phase05/phase05a_replay.json`: `23/23` OK (baseline `18/23`, `4 INVALID_HANDLE`, `1 NOT_FOUND`), `0` containment edges (was `102`), `0` false cycles (was `9`), `36,655 B -> 25,313 B` (`-30.94%`). Not re-run during closure because `/home/loki/Desktop/tags-leaking-across-organizations-withworked.json` is absent.
- Official MCP conformance (`@modelcontextprotocol/conformance@0.2.0`): `32/32` applicable checks passed in `3508d91` (not re-run during closure because no transport/framing/auth code changed).

---

## 4. 165K-Scale Read-Only Benchmark (`phase05a_benchmarks_closure.json` vs `phase05a_benchmarks.json`)

Target: `/home/loki/Desktop/testing/ontograph_500k_suite/aegis-cloud` (`165,000` files, `330,007` nodes, `440,000` edges, `219,999` refs; existing index untouched; `light` mode).

| Tool / Metric | `3508d91` Warm `p50 / p95` | Closure Warm `p50 / p95` | Bytes (`3508d91 -> Closure`) |
| --- | ---: | ---: | ---: |
| `get_index_status` | `136.11 / 138.56 ms` | `134.75 / 139.60 ms` | `428 -> 937 B` *(added ranker status fields)* |
| `get_codebase_context` | `1.80 / 2.63 ms` | `2.02 / 2.38 ms` | `3,259 -> 3,259 B` |
| `get_task_context` | `215.14 / 216.92 ms` | `226.80 / 254.18 ms` | `1,086 -> 1,086 B` |
| `locate_bug_light` | `511.74 / 578.90 ms` | `550.96 / 577.63 ms` | `1,216 -> 1,214 B` |
| `find_symbol` | `1.53 / 2.13 ms` | `2.47 / 3.14 ms` | `513 -> 513 B` |
| `trace_dependencies_symbol` | `34.96 / 38.28 ms` | `41.78 / 50.04 ms` | `499 -> 504 B` |
| `trace_dependencies_file` | `32.57 / 33.28 ms` | `42.96 / 44.73 ms` | `513 -> 518 B` |
| `expand_context_symbol_neighbors` | `1.34 / 2.40 ms` | `1.89 / 2.72 ms` | `367 -> 384 B` |
| Cold subset (`1,000` files, temp cache) | `655.65 ms` | `626.01 ms` | `6.04 MiB` `index.db` |
| Steady / Peak RSS | `173.33 / 332.08 MiB` | `173.58 / 332.44 MiB` | — |
| `torch_loaded` / `lightgbm_loaded` | `false / false` | `false / false` | Zero-ML preserved |

Note: First `get_index_status` call in the closure run took `900.88 ms` (cold page cache + SHA-256 verification of optional model bundles on disk via `verify_*_bundle`). Warm `p50` remains `134.75 ms`.

---

## 5. Security, Hygiene & Remaining Warnings

1. **Tracked local config files in `6e2abfc`:** `opencode.json` and `opencode.json.bak` contain hardcoded local paths (`/home/loki/Code/OntoGraph/...`) and pin `--bug-mode light` instead of `auto`; backups are supposed to live outside the repository. Left untouched per policy ("do not delete user files without approval"); recommend removing both from Git and adding `opencode.json` / `opencode.json.bak` to `.gitignore` once approved.
2. **Replay session file absent:** `/home/loki/Desktop/tags-leaking-across-organizations-withworked.json` was not present, so `scripts/replay_phase05a_mcp.py` was not re-run post-closure.
3. **Live agent A/B evaluation pending:** Controlled multi-run paired OpenCode/IDE task evaluation (fix rate, provider-reported input tokens, wall-clock duration) has not been executed yet; no live token-savings claim is made for `auto` routing or post-hardening prompts.
4. **`.venv-ml` test runner:** `.venv-ml` does not install `pytest`; all real-model checks were executed directly via `.venv-ml/bin/python`, while the 10 optional-ML pytest functions remain skipped in the lean `.venv`.
5. **Cold full-repo index & platform scope:** Only an isolated `1,000`-file subset was cold-indexed. Remote non-loopback HTTP/OAuth, macOS, and native Windows NTFS parity remain unverified.
6. **Note on `git` model artifacts:** `artifacts/` remains tracked in Git history (`~155 MB`) even though `.gitignore` excludes `/artifacts/`.
