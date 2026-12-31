# Phase P.2 Failure, Variance & Regression Analysis

## 1. Benchmark-Integrity Finding (Caught & Disqualified)
During the first unseen `fastapi/typer` run, `git worktree add --detach` shared the parent clone's `.git` history containing `master`. Auditing `session_export.json` revealed that `TY1_NAT`, `TY1_DIR`, and `TY3_NAT` executed `git show` / `git apply` on future commits (`ea36e5a`, `82d8d05`). Those 3 runs were immediately disqualified, the runner was patched to extract single-commit `git archive` snapshots with zero future history, and `TY1` and `TY3` were re-run cleanly (`TY1_NAT_C`, `TY1_DIR_C`, `TY3_DIR_C`, `TY3_NAT_C`; `git_history_leaked=False` verified on all 6 final unseen runs and all 13 Drizzle runs).

## 2. Why Aggregate Savings Are ~10–13% Instead of >= 40%
1. **Model-driven broad `sed`/`read` after exact Turn-1 localization (`D2_DIR` vs `E2_DIR`):**
   - Both `E2_DIR` (`127,512`, `-47.95%` vs `R2A`) and `D2_DIR` (`238,790`, `+19.76%` vs `D2_NAT`) received all 3 exact target files and complete functions on Turn 1 from `ontograph_locate_bug` (`compact_gnn`, 739–887 ms).
   - In `D2_DIR`, DeepSeek nonetheless read `sql.ts` L1–520 (~20 KB) and `mysql-core`/`singlestore-core` `dialect.ts` L1–150 (~8.8 KB), driving ~111K extra replay tokens compared with `E2_DIR`.
2. **High single-run LLM variance (~±20–35% on multi-file tasks):**
   - Native Drizzle `T2` alone ranged from `199,391` (`D2_NAT`) to `284,250` (`P2A`). Meaningful comparison therefore requires pooled multi-run cohorts rather than single `n=1` cherry-picked trials.
3. **Unseen `TY2_DIR` `## Verification` test-file miss (`+18.32%` tokens despite `-13.31%` faster wall-clock):**
   - `TY2_DIR` (`416,083` vs `TY2_NAT` `351,662`) delivered both exact source files (`_param_types.py`, `core.py`) on Turn 1 in `388.76 ms`. However, `build_verification_hints` matched `tests/test_coercion.py` and `tests/test_core.py` instead of `tests/test_type_conversion.py` (where `Literal` tests live), so DeepSeek spent Turns 3–11 searching and reading test files (~150K replay tokens).
4. **Compound `ls && vitest` bypassed crash sanitization (`D5_DIR`):**
   - In `D5_DIR` Turn 6, `ls tests/casing && ./node_modules/.bin/vitest run tests/casing/` emitted `6,266 B` untouched because `PRESERVE_CMDS` (`ls`) returned `"preserve"` immediately for the entire compound command before checking `hasCrash` on the later `vitest` segment.
5. **Unrecoverable shell `sed`/`cat` reads bypassed observation masking (`E2_CM_MASK`):**
   - `E2_CM_MASK` recorded `hook_context_mask_events=0` because DeepSeek read source via `shell` `sed`/`cat` (no `trun_*` recovery handle) rather than native `read`, and compacted search savings (~3.3 KB) stayed below `min_batch_bytes=6,000`.
6. **Residual minor noise in `## File Skeleton` (`D5_DIR`):**
   - `D5_DIR` `## File Skeleton` included `- drizzle-orm/tests/casing/mysql-to-camel.test.ts:89-98 <anon@1778>.<anon@2846>`.
7. **Unseen 8-file `TY1` remains hard for both arms:**
   - Neither `TY1_NAT_C` (`3,216,089` `session_v2`, 37 reqs, 3/8 files, `17/32` tests) nor `TY1_DIR_C` (`2,885,552` `session_v2`, `-10.28%`, 37 reqs, 4/8 files, `18/32` tests) solved all 32 acceptance assertions before compaction kicked in. Both incurred ~111K compaction-dropped `session_message` vs `session_v2` delta, so `session_v2_total_tokens` is reported as authoritative.

## 3. Recommended Phase P.3 Follow-Ups (Generalized, Zero Hardcoding)
1. **Fix compound command crash sanitization** in `adapters.py` / `ontograph.js` so `ls && <failing test runner>` still strips base64 sourcemaps and collapses internal frames while preserving `ls` output.
2. **Filter `<anon@` entries out of `outline_entries`** in `packers.py`.
3. **Add query-term FTS5 fallback in `verification.py`** when symbol-stem lookup finds no unit test containing distinctive query tokens (e.g., `Literal`).
4. **Explore safe, read-only shell file-read deduplication / `sed -n 'a,bp'` recovery** so models preferring `sed`/`cat` over native `read` benefit from the same session deduplication and cache-aware checkpoint masking as `read`.
5. **Consider flipping `codemode: false` as default in `setup_ux.py` for OpenCode** after confirming across additional unseen JS/TS repos (`kysely`, `jotai`, `typeorm`).
