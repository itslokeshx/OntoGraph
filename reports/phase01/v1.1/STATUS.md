# OntoGraph v1.1 Implementation Status (M14–M21)

- **Current Milestone:** M19 Complete → Starting M20 (Cohort A + Cohort B Generator, Full 50K Matrix, Isolated Reader RSS, 8 Real Repos, `timings.jsonl`)
- **Completed Milestones:** M14, M15, M16, M17, M18, M19
- **Branch:** `phase01/repository-intelligence-v1`
- **Verified M13 HEAD:** `0bd9271517a14c3962d0ee4bc848ff09def14f68`
- **M15 / M16 / M17 / M18 Commits:** `7ceb48d` / `c69bd57` / `b6170ce` / `39ca742`
- **Changed Files (M19):** `eval/review_edges.py`, `src/ontograph/cli.py`, `tests/integration/test_m19_counting_and_handcheck.py`, `reports/phase01/v1.1/{STATUS.md,requirements_matrix.md,reference_counts.json,review_queue.jsonl,challenge_queue.jsonl,review_manifest.json}`.
- **Latest Verified Checks (M19):**
  - `.venv/bin/pytest -q`: `77 passed in 19.63s`
  - `.venv/bin/ruff check src tests eval benchmarks scripts`: `All checks passed!`
  - `.venv/bin/mypy --config-file pyproject.toml`: `Success: no issues found in 46 source files`
- **M19 Exit Findings:**
  - Mutually exclusive site-counting reconciliation exposed the exact legacy JS `express+mocha` inflation: `23,421` raw sites = `2,109` trusted internal + `599` speculative + `3,827` ambiguous + `4,768` external + `12,118` unresolved (legacy conflated `11,303` inflated by `+9,194`). Overall 8-repo total `105,590` raw sites reconciled identically (`53,999` distinct canonical trusted edges, `107,998` directional edges).
  - Preserved all `240` original blank items verbatim in `review_queue.jsonl`, created `86`-item `challenge_queue.jsonl`, and published `review_manifest.json` with `N_h`/`n_h`/`n_h/N_h` strata weights (`gate_status = PENDING_INDEPENDENT_REVIEW`).
  - Added offline interactive `--interactive --resume --reviewer --strict` CLI in `ontograph handcheck`.
- **Pending Work:** M20 → M21.
- **Next Command:** Add Cohort B realistic generator to `benchmarks/generate_repository.py`, fix `/proc/self/status` isolated reader RSS in `benchmarks/level_a.py`, emit `reports/phase01/v1.1/timings.jsonl`, and run Cohort A + B synthetic scales (`100..5K`, `10K`, `50K` full edit matrix) + 8 pinned real repos.
