# OntoGraph v1.1 Implementation Status (M14–M21)

- **Current Milestone:** M16 Complete → Starting M17 (Storage Accounting, Quotas, Hard SIGKILL Recovery, Isolated Reader RSS)
- **Completed Milestones:** M14, M15, M16
- **Branch:** `phase01/repository-intelligence-v1`
- **Verified M13 HEAD:** `0bd9271517a14c3962d0ee4bc848ff09def14f68`
- **M15 Commit:** `7ceb48d`
- **Changed Files (M16):** `src/ontograph/graph/models.py`, `src/ontograph/snapshots.py`, `src/ontograph/api.py`, `src/ontograph/index/pipeline.py`, `src/ontograph/index/watcher.py`, `src/ontograph/cli.py`, `tests/integration/test_m16_readiness_and_watcher.py`, `reports/phase01/v1.1/{STATUS.md,requirements_matrix.md,freshness.json}`.
- **Latest Verified Checks (M16):**
  - `.venv/bin/pytest -q`: `68 passed in 12.80s`
  - `.venv/bin/ruff check src tests eval benchmarks scripts`: `All checks passed!`
  - `.venv/bin/mypy --config-file pyproject.toml`: `Success: no issues found in 44 source files`
- **M16 Exit Findings:**
  - Full M16.1 readiness contract (`workspace_id`, `generation`, `parent_generation`, `manifest_hash`, `inventory_complete`, `admitted_count`, `searchable_count`, `partial_count`, `lexical_ready`, `structural_ready`, `provider_state`, `freshness`, `source_scope`, `dirty_count`, `last_reconcile`, `skipped_stages`, `degraded_reasons`) exposed in `get_index_status()` and `SnapshotHandle`, plus `stale_reason` live-byte guard on `read_source(..., verify_live=True)` and `ontograph stats --check-live`.
  - Staged lexical-first cold publication (`--staged` / `staged_publication=True`): 500-file repo searchable in `231.43 ms` (`1,113.65 ms` full structural); 5,000-file repo searchable in `1,842.68 ms` (`8,568.49 ms` full structural).
  - Race rejection (`stale_rejected=True`), enrichment failure fallback keeping lexical generation live with `degraded_reasons`, equal-size restored-mtime `verify_hashes=True` detection, and two-process editor replay (`event_to_commit_ms = 92.043 ms`, `write_to_fresh_read_ms = 385.22 ms` on 500 files) all verified deterministically.
  - Note: `watchfiles` is not installed in `.venv`, so `WorkspaceWatcher` runs on the documented `polling` fallback backend (`native_watcher_tested = false`).
- **Pending Work:** M17 → M18 → M19 → M20 → M21.
- **Next Command:** Implement M17 storage quotas, CAS packing comparison trial, hard subprocess `SIGKILL` recovery matrix, and isolated per-process RSS audit (`reports/phase01/v1.1/{storage_breakdown.json,reader_memory.json,recovery.json}`).
