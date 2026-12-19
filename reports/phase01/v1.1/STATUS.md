# OntoGraph v1.1 Implementation Status (M14–M21)

- **Current Milestone:** M18 Complete → Starting M19 (Corrected Reference Counting Model & Offline Human Review CLI)
- **Completed Milestones:** M14, M15, M16, M17, M18
- **Branch:** `phase01/repository-intelligence-v1`
- **Verified M13 HEAD:** `0bd9271517a14c3962d0ee4bc848ff09def14f68`
- **M15 / M16 / M17 Commits:** `7ceb48d` / `c69bd57` / `b6170ce`
- **Changed Files (M18):** `src/ontograph/resolve/scip.py`, `src/ontograph/index/pipeline.py`, `src/ontograph/cli.py`, `tests/integration/test_m18_scip_and_fullstack.py`, `reports/phase01/v1.1/{STATUS.md,requirements_matrix.md,full_stack_paths.json,provider_validation.json,partial_files.json}`.
- **Latest Verified Checks (M18):**
  - `.venv/bin/pytest -q`: `74 passed in 20.56s`
  - `.venv/bin/ruff check src tests eval benchmarks scripts`: `All checks passed!`
  - `.venv/bin/mypy --config-file pyproject.toml`: `Success: no issues found in 46 source files`
- **M18 Exit Findings:**
  - Implemented opt-in local SCIP JSON adapter (`resolve/scip.py`, `--scip-index`) with UTF-8/16/32+CRLF+non-BMP+combining-mark byte mapping, companion manifest hash verification, conflict quarantine preserving static refs, external collision abstention, and zero-reparse lifecycle (fixture-only; no real compiler SCIP artifacts present).
  - Verified ONE continuous 7-hop UI→DB path (`App` → `OrdersPanel` → `sendOrder` → `submitOrder` → `POST /api/orders/:param` → `save` → `persist` → `data:sql:table:orders`) inside ONE 115+ file repository, ONE generation, ONE graph, with mount-prefix break/restore & negative controls.
  - Audited all 13 partial files at exact pinned SHAs (`mocha`: 3 intentional syntax-error fixtures + 1 JSON; `zod`: 4 `tree-sitter-typescript@0.23.2` `out` variance gaps; `zustand`: 5 `tree-sitter-typescript/tsx@0.23.2` call-signature/generic gaps) — all remain lexically indexed & byte-exact without masking statuses.
  - Audited `cypress-realworld-app` (`0729f68`): `210` indexed, `0` partial, `14` route defs, `2` unresolved client requests, `0` trusted client→route bridges (honestly reported).
- **Pending Work:** M19 → M20 → M21.
- **Next Command:** Implement M19 exact mutually exclusive site-counting reconciliation (`reference_counts.json`), preserve original 240 blank review items with `N_h`/`n_h` weights (`review_manifest.json`), generate `challenge_queue.jsonl`, and add interactive/resume multi-repo `ontograph handcheck` CLI.
