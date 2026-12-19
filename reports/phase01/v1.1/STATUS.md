# OntoGraph v1.1 Implementation Status (M14–M21)

- **Current Milestone:** M15 Complete → Starting M16 (Staged Lexical-First Readiness & Opt-In Debounced Watcher)
- **Completed Milestones:** M14, M15
- **Branch:** `phase01/repository-intelligence-v1`
- **Verified M13 HEAD:** `0bd9271517a14c3962d0ee4bc848ff09def14f68`
- **Previous M12 Measurement SHA:** `875cea3d38ff73ee46e049e738b599fd27895bcd`
- **Changed Files (M15):** `src/ontograph/config.py`, `src/ontograph/storage/{schema,migrations}.py`, `src/ontograph/index/{inventory,delta,pipeline}.py`, `src/ontograph/resolve/{imports,receivers,calls,routes,data}.py`, `src/ontograph/graph/{compiler,validation,reader}.py`, `src/ontograph/snapshots.py`, `tests/integration/test_m15_delta_and_mutations.py`, `reports/phase01/v1.1/{STATUS.md,requirements_matrix.md,baseline_vs_current.md,m15_profile.json}`.
- **Latest Verified Checks (M15):**
  - `.venv/bin/pytest -q`: `64 passed in 12.26s`
  - `.venv/bin/ruff check src tests eval benchmarks scripts`: `All checks passed!`
  - `.venv/bin/mypy --config-file pyproject.toml`: `Success: no issues found in 43 source files`
  - `.venv/bin/ontograph doctor --json`: `ok: true`, `schema_version: 2`
- **M15 Exit Findings:**
  - Replaced whole-repository SQLite/resolver rebuilds with bounded `ChangePlan`, SQLite `lookup_deps` + `file_surfaces` closure propagation, `StagedView` delta resolution, surgical row diffing, `O(1)` route matching, compiled `_SENSITIVE_RE` globs, vectorized NumPy CSR/CSC build, and immutable `graph_payloads/` reuse.
  - 5,000-file literal body edit improved from `4,023.52 ms` (`26,480` deleted/reinserted node IDs) to `638.99 ms` (`sqlite_stage` `51.79 ms` = 31x faster; `resolve` `3.26 ms` = 270x faster; `0` untouched node/edge deletes; `max(node_id)` invariant at `26,480`; `payload_reused=1`, `graph_bytes_written=0`).
  - All 17 M15.3 mutation table rows, work-count locality assertions, Hypothesis randomized tests, and 20-commit git replay match fresh empty-cache rebuilds bit-for-bit (`canonical_dump`).
  - Notable measurement note for M17: isolated 5K reader subprocess RSS printed `200.18 MB` in the `m15_profile.json` helper — M17 will audit per-stage reader RSS carefully against M14's `60.31 MB`.
- **Pending Work:** M16 → M17 → M18 → M19 → M20 → M21.
- **Next Command:** Implement M16 staged lexical-first initial publication, full `get_index_status()` readiness contract, stale-coordinate live guard, and opt-in debounced watcher (`src/ontograph/index/watcher.py`).
