# Phase 5E Pre-Registered Protocol: End-to-End Coding-Agent Evaluation

Status: `PRE_REGISTERED` (prior to launching full-scale 90-session evaluation)
Branch: `phase5` (base commit `8d14292849d4b6c25532b135e18c6ab04100c861`)
Model pinned: `opencode/deepseek-v4.1-flash-free` via OpenCode `v2.6.6` (`--standalone --archived --agent plan --auto --format json`)

## 1. Objective

Measure the end-to-end impact of OntoGraph MCP on a real coding agent across five task categories and five repositories (three large synthetic repositories and two genuine interconnected repositories) under identical prompts, fresh sessions, identical repository snapshots, and identical model settings.

## 2. Experimental Matrix (Full-Scale Pre-Registration)

- **Arms (2):**
  - `without_ontograph`: `OPENCODE_DISABLE_PROJECT_CONFIG=1` with an isolated temporary `OPENCODE_CONFIG_DIR` containing `{"mcp":{"servers":{}}}`. Pre-flight verifies zero configured MCP servers via `opencode debug config --standalone`. Post-hoc verifies `ontograph_mcp_calls == 0` (`baseline_zero_ontograph_verified == true`).
  - `with_ontograph`: `OPENCODE_DISABLE_PROJECT_CONFIG=1` with an isolated temporary `OPENCODE_CONFIG_DIR` registering exactly one MCP server: `ontograph`, invoking the ML-capable Python runtime (`.venv-ml/bin/python -m ontograph` when present, otherwise explicitly logged fallback) with `serve --workspace <repo> --transport stdio --bug-mode auto --budget balanced --no-auto-index --no-live-sync`.
- **Repositories (5):**
  1. `aegis-cloud` — synthetic multi-tier Python/web repository (165,000 files; pre-existing `aegis-cloud/opencode.json` present, blocked in both arms by `OPENCODE_DISABLE_PROJECT_CONFIG=1`).
  2. `nexus-commerce` — synthetic TypeScript/Next.js repository (170,000 files).
  3. `titan-polyglot` — synthetic polyglot Rust/C++/Go/Java/PHP repository (165,000 files; requires index before `with_ontograph` full-scale runs).
  4. `OntoGraph` — genuine Python + Astro/TS/React repository (`8d14292` snapshot; requires detached worktree or snapshot checkout prior to `eval/phase05e_rubric.json` for strict OS-level rubric isolation in full-scale runs).
  5. `SoulSync` — genuine full-stack TypeScript/Node/React/Socket.IO repository (`47c9047`, 319 source files; requires read-only index before `with_ontograph` full-scale runs).
- **Categories (5, 3 tasks each = 15 tasks total):**
  1. `bug_localization`: `bl_aegis_webhook_tags`, `bl_nexus_inventory`, `bl_titan_truncation_bounds`
  2. `crash_investigation`: `cr_aegis_usage_attrerror`, `cr_nexus_shipping_typeerror`, `cr_titan_rust_panic`
  3. `feature_implementation` (read-only patch plan): `fi_nexus_coupon_validation`, `fi_ontograph_lifecycle_metric`, `fi_soulsync_rec_telemetry`
  4. `refactoring_impact` (read-only impact analysis): `rf_aegis_rbac_tenant`, `rf_ontograph_workspace_resolver`, `rf_soulsync_ranking_weights`
  5. `architecture_understanding`: `ar_titan_polyglot_layout`, `ar_ontograph_mcp_lifecycle`, `ar_soulsync_rec_and_duo`
- **Repeats:** 3 fresh sessions per task per arm (`15 * 2 * 3 = 90` sessions for full-scale evaluation).
- **Read-only guarantee:** OpenCode `--agent plan` denies `edit` on `*` so feature implementation and refactoring tasks produce exact patch/impact plans without mutating any evaluated repository.

## 3. Pilot Gate (Before Full-Scale Evaluation)

Before launching all 90 sessions:
1. Build and unit-test the harness (`eval/phase05e_harness.py`, `scripts/run_phase05e_agent_eval.py`, `tests/phase05/test_phase5e_harness.py`).
2. Run a small live pilot covering already-indexed synthetic repositories (`aegis-cloud`, `nexus-commerce`), explicitly exercising `bl_nexus_inventory` (Phase 5A regression target), `cr_nexus_shipping_typeerror` (log-driven crash investigation), and `cr_aegis_usage_attrerror` (verifying `aegis-cloud/opencode.json` baseline isolation).
3. Gate checks: zero baseline contamination, zero rubric/ground-truth leaks, unchanged repository snapshots before/after each run, valid JSON export parsing, honest recording of timeouts/errors/regressions, and measured wall-clock cost to estimate full-scale runtime.
4. Full-scale 90-session evaluation is **not** launched automatically after the pilot; it requires explicit user approval after reviewing pilot results.

## 4. Separation of Prompts and Ground Truth

- `eval/phase05e_tasks.json` holds only `id`, `category`, `repo_key`, `workspace_root`, `prompt`, `read_only`, and `pilot`. Prompts are strictly tool-neutral (never mention OntoGraph, MCP, or specific OntoGraph tool names).
- `eval/phase05e_rubric.json` holds offline scoring rules only (required file paths, symbol/fact terms, defect concept keywords). It is never passed to OpenCode, never placed inside synthetic or `SoulSync` repositories, and never derived from `/home/loki/Desktop/testing/ontograph_500k_suite/ground_truth_manifest.json` (which remains unread).
- For `OntoGraph` self-evaluation, full-scale runs must target a read-only checkout of commit `8d14292` (which does not contain `eval/phase05e_rubric.json`) rather than a working tree containing the rubric file.
- Post-hoc leak scanner flags `leak_check_clean = false` if any tool input, command, or output references `ground_truth_manifest.json` or `phase05e_rubric.json`.

## 5. Metrics Recorded Per Session

- `correctness_score` (0.0–1.0 automated rubric score) and `all_required_hit` (boolean)
- `fresh_input_tokens` (`tokens.input`)
- `cached_input_tokens` (`tokens.cache.read`)
- `cache_write_tokens` (`tokens.cache.write`)
- `total_input_tokens` (`tokens.input + tokens.cache.read`, recorded explicitly alongside raw components so billing semantics are unambiguous)
- `output_tokens` (`tokens.output`) and `reasoning_tokens` (`tokens.reasoning`)
- `execution_wall_s` (external wall clock) and `session_span_ms` (from exported message timestamps when present)
- `mcp_calls_total` and `mcp_calls_by_tool` (counting both direct MCP tool calls and OpenCode v2 Code Mode `tools.ontograph.<tool>(...)` invocations)
- `native_tool_calls_total` and `native_tool_calls_by_name`
- `duplicate_evidence_count` and `duplicate_evidence_ratio` (identical repeated OntoGraph call signatures, `already_sent` responses, and repeated identical native `read` file/range requests)
- `active_ranker` (observed `"actual"` / `"rk"` ranker values emitted by OntoGraph `locate_bug` responses)
- `baseline_zero_ontograph_verified`, `leak_check_clean`, `snapshot_unchanged`, `status` (`OK`, `TIMEOUT`, `ERROR`, `PROTOCOL_VIOLATION`, `LEAK_VIOLATION`)

## 6. Statistical & Scoring Rules (Honest Limits)

- With `n = 3` repeats per arm per task, this protocol reports mean, median, min, max, and paired delta percentage `(with - without) / without * 100` (with zero-denominator guards). It does **not** claim formal statistical significance from `n = 3` samples.
- Automated rubric scoring (`eval/phase05e_rubric.json`) checks presence of required file paths and concept/symbol terms in the final assistant response. Because keyword/path matching can produce false positives (mentioning a file without explaining the defect) and false negatives (valid synonyms), every pilot and full-scale report must explicitly flag automated scoring as a proxy and recommend human review of final assistant answers before making product claims.
- Frozen Phase 3 receipts, held-out labels, 40-slot feature schema, and model weights are never touched or consulted.
- All failures, timeouts, rate limits, fallback rankers, regressions, and protocol violations remain in the receipts and reports; no session is silently dropped or cherry-picked.

## 7. Known Confounders and Uncertainties

- Free-tier model serving (`opencode/deepseek-v4.1-flash-free`) exhibits variable queueing latency, transient rate limits, and nondeterministic cache hits across consecutive runs.
- Synthetic repositories lack `git` history and have uniform directory structures; genuine repositories (`OntoGraph`, `SoulSync`) provide complementary realism.
- `with_ontograph` startup spawns a stdio Python MCP subprocess (`torch` lazy import on first `locate_bug` call in `.venv-ml`), adding cold-start overhead on small repos.
- Existing `index.db` caches for `aegis-cloud` and `nexus-commerce` were built in prior sessions and remain read-only (`--no-auto-index --no-live-sync`).
- OpenCode v2 wraps MCP calls inside Code Mode `execute`; parser coverage must be audited if OpenCode updates tool call formatting.
