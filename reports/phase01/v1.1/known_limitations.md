# OntoGraph v1.1 Phase 1 Known Limitations & Measured Trade-Offs

This document records every known gap, heuristic boundary, platform limit, and legacy discrepancy found during M14–M21 so independent reviewers evaluate the actual build without hidden caveats.

## 1. Independent Semantic Review (`G1-G`)
- All `240` items in [`review_queue.jsonl`](./review_queue.jsonl) remain intentionally blank (`verdict = null`, `reviewed = 0`). Automated unit/regression tests and synthetic rubric tests do not substitute for independent human adjudication.
- Legacy M12 reporting conflated `speculative`, `ambiguous`, and `external` sites with trusted internal resolutions (`express+mocha`: `11,303` conflated vs `2,109` trusted internal, delta `+9,194`). Fixed in M19 [`reference_counts.json`](./reference_counts.json).

## 2. Optional Watcher & SCIP Provider Coverage
- **File watcher (`watchfiles` absent):** `watchfiles` is not installed in `.venv`, so `WorkspaceWatcher` falls back to polling (`backend = "polling"`, `native_watcher_tested = false` in [`freshness.json`](./freshness.json)). Injected overflow, dropped-event, atomic-save rename, single-workspace lock, and `max_wait_ms` debounce ceiling paths are tested end-to-end.
- **SCIP semantic provider (fixture-only):** `src/ontograph/resolve/scip.py` supports local prebuilt SCIP JSON artifacts behind explicit `--scip-index` opt-in. Real compiler-generated SCIP protobuf/JSON artifacts were unavailable in this offline environment (`real_compiler_scip_artifacts_available = false` in [`provider_validation.json`](./provider_validation.json)).

## 3. Parsing & Real-Repo Coverage
- **13 partial files preserved honestly ([`partial_files.json`](./partial_files.json)):**
  - `mocha` (`4`): `docs/_data/blocklist.json` (JSON) + `3` intentional syntax-error test fixtures (`esm-syntax-error.fixture.js`, `syntax-err.fixture.js`, `broken-syntax.ts`).
  - `zod` (`4`): `tree-sitter-typescript@0.23.2` grammar parse gaps on TypeScript `out` variance modifiers and complex generic signatures.
  - `zustand` (`5`): `tree-sitter-typescript`/`tree-sitter-tsx@0.23.2` grammar gaps on multi-line call signatures/generics and `tests/ssr.test.tsx`.
  - All 13 remain lexically indexed (FTS5) with 100% byte-exact CAS recovery.
- **`cypress-realworld-app` (`0729f68`) HTTP bridges:** OntoGraph discovers `14` server route definitions and `2` client requests (both `UNRESOLVED`), yielding **`0` trusted client→route bridges**. The `17` `cypress-realworld-app:HTTP_LINK` edges preserved in legacy M12 strata counts correspond to route-to-handler bindings rather than frontend-to-backend client bridges.
- **Level C languages (Go, Java, C++, Rust, etc.):** Remain lexically indexed only in Phase 1; semantic call-graph enrichment is deferred past Gate G1.
- **Shallow git clones (`--depth 1`):** Produce empty `CO_CHANGE` history edges; co-change mining requires deeper git history.

## 4. Storage, Performance & Benchmark Caveats
- **Packed CAS is opt-in (`pack_cas_blobs = False` default):** Default loose CAS writes one `.zlib` file per source blob, causing `26.4x` block allocation overhead on tiny synthetic files (`5,000` files: `774,528 B` apparent vs `20,480,000 B` allocated). Passing `--pack-cas` drops Cohort A 5K allocated cache by `18,628,608 B` (`4,999` fewer files) and keeps Cohort B 5K (`8.78 MB` input) at `16` cache files (`92.05 MiB` allocated).
- **Remaining 50K edit floor (`11.43 s` loose body edit; `72.42 s` alias edit):** Even though M15 eliminates canonical row churn (`sql_nodes_deleted=0`, `sql_edges_deleted=0`, `payload_reused=1`, `graph_bytes_written=0`), M17's post-commit `cas.gc_unreferenced` and `enforce_cache_quotas` scans traverse all `50,015` loose cache files after every mutating sync (`pipeline.py:1848-1849`). Cohort B 5K with packed CAS (`16` files) cuts `body_edit` to `869.75 ms` vs Cohort A 5K loose `1,329.92 ms`. Broad `tsconfig.json` alias edits invalidate every TS/JS importer at 50K.
- **Benchmark repetition limits:** On a single laptop host (`5.4 GiB` free disk), Cohort A `50,000` ran `reps=1` and `10,000` ran `reps=2`. The raw `m20_benchmarks.json` `_pct` helper emitted `p95 == min` for `n=2` at `10,000` (fixed to nearest-rank in `scripts/run_m20_benchmarks.py` without mutating raw JSON).
- **Legacy M12 `fastapi` manifest SHA typo:** `benchmarks/manifests/real_repos.json` (`875cea3`) stores `be154114d8e422c8be48fd489cbd4f2d6152acca0`, which does not exist on GitHub (spliced substring from `express` `43fca52d28a422c8be48fd489cbd4f2d6152bab6`). Actual M12 `reports/phase01/real_repo_results.json` and M20 cloned HEAD both equal **`be154114d8e42cb8700f6da5e674581ee45acca0`**. Left untouched in M12 files; `m20_real_repos.json` transparently sets `matches_pinned = false` for `fastapi`.
- **Linux `ru_maxrss` fork carryover:** Earlier M13 `steady_rss_mb` (`1,399.66 MB` at 50K) inherited the indexer parent's peak RSS via `RUSAGE_SELF.ru_maxrss`. Per-process `/proc/self/status` `VmHWM` fixes this (`67.64 MiB` at 50K; virtual `VmSize = 429.24 MiB`).

## 5. Platform, Recovery & Security Boundaries
- **OS / filesystem scope:** Recovery and locking tests (incl. `SIGKILL` and `flock` leases) ran on Linux `6.8.0` `ext4`/local SSD only. Power-loss storage barrier durability, NFS/SMB locking, and Windows/macOS semantics are unverified.
- **Hardcoded secrets:** Pattern-based filename exclusion (`.env`, `*.pem`, `id_rsa*`) does not detect arbitrary credentials embedded inside ordinary source files.
- **Legacy M13 artifacts untouched:** Original files under `reports/phase01/` (including `independent_review_queue.jsonl` and `real_repo_results.json`) were left byte-identical; all v1.1 evidence lives under `reports/phase01/v1.1/`.
