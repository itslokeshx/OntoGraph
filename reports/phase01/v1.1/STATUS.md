# OntoGraph v1.1 Implementation Status (M14–M21)

- **Current Milestone:** M20 Complete → Starting M21 (Release Candidate Verification, Report Docs, Read-Only Consistency Validator, Owner Handoff Smoke)
- **Completed Milestones:** M14, M15, M16, M17, M18, M19, M20
- **Branch:** `phase01/repository-intelligence-v1`
- **Verified M13 HEAD:** `0bd9271517a14c3962d0ee4bc848ff09def14f68`
- **M15 / M16 / M17 / M18 / M19 Commits:** `7ceb48d` / `c69bd57` / `b6170ce` / `39ca742` / `56c6094`
- **Changed Files (M20):** `benchmarks/generate_repository.py`, `benchmarks/level_a.py`, `scripts/run_m20_benchmarks.py`, `reports/phase01/v1.1/{STATUS.md,baseline_vs_current.md,requirements_matrix.md,timings.jsonl,m20_benchmarks.json,m20_real_repos.json}`.
- **Latest Verified Checks (M20):**
  - M20 full Cohort A (`100..50K`), Cohort B (`500`, `5K` packed CAS), and 8 real-repo runs completed (`104`-line `timings.jsonl`).
  - `50K` body edit: `53,960.87 ms` (M13) → `11,426.46 ms` (`4.72x` speedup); isolated reader `VmHWM = 70,922,240 B` (`67.64 MiB`).
  - Cohort B `5K` (packed CAS, `16` files): `869.75 ms` body edit, `42.24 MiB` reader `VmHWM`, `92.02 / 92.05 MiB` cache app/alloc.
  - Real repos: `7/8` match M12 `benchmarks/manifests/real_repos.json`, `8/8` match M12 `real_repo_results.json` (`fastapi` manifest typo `be154114d8e422c8be48fd489cbd4f2d6152acca0` documented honestly; `matches_pinned=false`).
- **Pending Work:** M21 docs (`green_gate.md`, `known_limitations.md`, `reproduce.md`), `eval/validate_reports.py`, full `pytest`/`ruff`/`mypy`/`doctor`, and space-path owner handoff CLI smoke test.
- **Next Command:** Author M21 report documents, run `eval/validate_reports.py reports/phase01/v1.1`, run full test/lint/typecheck/smoke suite, and commit M21.
