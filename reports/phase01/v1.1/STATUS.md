# OntoGraph v1.1 Implementation Status (M14–M21)

- **Current Milestone:** M21 Complete — **`PHASE 1 — READY FOR INDEPENDENT REVIEW`** (`G1-G = PENDING_INDEPENDENT_REVIEW`)
- **Completed Milestones:** M14, M15, M16, M17, M18, M19, M20, M21
- **Branch:** `phase01/repository-intelligence-v1`
- **Verified M13 HEAD:** `0bd9271517a14c3962d0ee4bc848ff09def14f68`
- **M15 / M16 / M17 / M18 / M19 / M20 Commits:** `7ceb48d` / `c69bd57` / `b6170ce` / `39ca742` / `56c6094` / `f2e9248`
- **Changed Files (M21):** `src/ontograph/index/pipeline.py` (honor `--pack-cas` during staged lexical publication), `src/ontograph/cli.py` (editable-root fallback for `eval.review_edges` in console `ontograph handcheck`), `eval/validate_reports.py`, `reports/phase01/v1.1/{STATUS.md,requirements_matrix.md,green_gate.md,known_limitations.md,reproduce.md}`.
- **Latest Verified Checks (M21):**
  - `.venv/bin/pytest -q`: `77 passed in 18.85s`
  - `.venv/bin/ruff check src tests eval benchmarks scripts`: `All checks passed!`
  - `.venv/bin/mypy --config-file pyproject.toml`: `Success: no issues found in 46 source files`
  - `.venv/bin/ontograph doctor --json`: `ok=true`, `schema_version=2`, `fts5=true`
  - `.venv/bin/python eval/validate_reports.py reports/phase01/v1.1`: `valid=true`, `errors=[]` (`real_repos_manifest_all_8_exact=false` honestly documents legacy M12 `fastapi` typo; `8/8` match M12 `real_repo_results.json`).
  - Space-path owner handoff CLI smoke (`/tmp/ontograph space test/my repo`): `SMOKE_OK` (`index --staged --pack-cas` -> `cas_packs` only, `verify-source` `100.0%`, `audit` `valid=true`, edit -> `stale 1` -> resync `verified 0` with `payload_reused=1`, console `handcheck` -> `PENDING_INDEPENDENT_REVIEW`, `reviewed=0`, `pending=240`).
- **Pending Work:** Independent human adjudication of `reports/phase01/v1.1/review_queue.jsonl` (`240` blank items) to resolve Gate `G1-G`.
- **Next Command:** `.venv/bin/ontograph handcheck . --file reports/phase01/v1.1/review_queue.jsonl --interactive --resume --reviewer "<name>" --strict`
