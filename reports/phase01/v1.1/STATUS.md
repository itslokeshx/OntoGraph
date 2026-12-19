# OntoGraph v1.1 Implementation Status (M14–M21)

- **Current Milestone:** M17 Complete → Starting M18 (Optional Prebuilt SCIP Importer, Full-Stack Continuous Path, Partial Files Audit)
- **Completed Milestones:** M14, M15, M16, M17
- **Branch:** `phase01/repository-intelligence-v1`
- **Verified M13 HEAD:** `0bd9271517a14c3962d0ee4bc848ff09def14f68`
- **M15 / M16 Commits:** `7ceb48d` / `c69bd57`
- **Changed Files (M17):** `src/ontograph/errors.py`, `src/ontograph/storage/{quotas,source_store}.py`, `src/ontograph/snapshots.py`, `src/ontograph/index/pipeline.py`, `src/ontograph/cli.py`, `tests/integration/test_m17_quotas_and_recovery.py`, `reports/phase01/v1.1/{STATUS.md,requirements_matrix.md,storage_breakdown.json,reader_memory.json,recovery.json}`.
- **Latest Verified Checks (M17):**
  - `.venv/bin/pytest -q`: `71 passed in 14.55s`
  - `.venv/bin/ruff check src tests eval benchmarks scripts`: `All checks passed!`
  - `.venv/bin/mypy --config-file pyproject.toml`: `Success: no issues found in 45 source files`
- **M17 Exit Findings:**
  - Diagnosed Linux `fork`+`exec` `RUSAGE_SELF.ru_maxrss` carryover defect (reported `~197.9 MB` when spawned from an indexer parent). Switched reader/indexer probing to `/proc/self/status` (`VmRSS`/`VmHWM`/`VmSize`): true isolated 5,000-file reader RSS is `40.33 MiB` after open and `41.73 MiB` peak after 50 queries (`VmSize = 397.77 MiB` virtual).
  - Controlled 5,000-file loose vs opt-in packed CAS (`pack_cas_blobs=True`) trial: packed CAS cuts CAS allocated disk from `20.48 MB` (`5,000` files) to `0.995 MB` (`1` file, `1.00x` overhead), saves `18.63 MB` total allocated cache and `4,999` inodes, and runs slightly faster cold (`6,549.65 ms` vs `6,812.00 ms`), with per-entry corruption containment verified. Default remains loose `.zlib` for compatibility; opt-in via `IndexPolicy.pack_cas_blobs=True`.
  - Quotas (`max_cache_bytes`, `max_retained_generations`, `min_free_disk_bytes`), dry-run/purge CLI (`ontograph storage`), and all 12 M17.2 failure-injection rows including real subprocess `SIGKILL` (writer pre/post commit & reader lease release) PASS.
- **Pending Work:** M18 → M19 → M20 → M21.
- **Next Command:** Implement M18 optional prebuilt local SCIP importer (`src/ontograph/resolve/scip.py`), expand M18.2 semantic regression pairs, build single continuous React→DB fixture path & audit `cypress-realworld-app`, and inspect all 13 partial files (4 mocha, 4 zod, 5 zustand).
