# Reproducing OntoGraph v1.1 Phase 1 Verification

All commands run offline inside `/home/loki/code/OntoGraph` using the locked `.venv` (Python `3.12.3`, SQLite `3.45.1` with `FTS5`).

## 1. Environment & Quality Checks
```bash
.venv/bin/ontograph doctor --json
.venv/bin/ruff check src tests eval benchmarks scripts
.venv/bin/mypy --config-file pyproject.toml
.venv/bin/pytest -v
```

## 2. Automated v1.1 Evidence Bundle Consistency Check (Read-Only)
```bash
.venv/bin/python eval/validate_reports.py reports/phase01/v1.1
```

Checks:
- All `23` required v1.1 evidence files present.
- `review_queue.jsonl` byte-identical to legacy M12 `reports/phase01/independent_review_queue.jsonl` with `240` blank verdicts (`verdict = null`).
- `review_manifest.json` stays `PENDING_INDEPENDENT_REVIEW` (`reviewed = 0`).
- `reference_counts.json` reconciles mutually exclusive buckets for overall and all 8 repos.
- `full_stack_paths.json` verifies continuous 7-hop single-repo UI→DB chain (`>= 100` files) with source SHA-256 and byte spans.
- `recovery.json` has `12/12` PASS rows.
- `reader_memory.json` enforces `VmHWM >= VmRSS` and `< 500 MiB`.
- `timings.jsonl` parses cleanly with non-negative `wall_ms`.
- `m20_real_repos.json` passes reconciliation for all 8 repos, matches `7/8` legacy manifest SHAs (with the single documented M12 `fastapi` typo), and matches `8/8` actual M12 `reports/phase01/real_repo_results.json` commits.
- `green_gate.md` contains zero `G1-G` self-approval.

## 3. Targeted Benchmarks & Reports
```bash
# Full M20 matrix (Cohort A 100..50K, Cohort B 500..5K packed CAS, 8 real repos; requires git network for clones)
.venv/bin/python -m scripts.run_m20_benchmarks
```
Note: `benchmarks/level_a.py` also provides the standalone Cohort A harness with isolated `/proc/self/status` `VmHWM` reporting.

## 4. Staged Indexing, Freshness, Storage Quotas & Packed CAS CLI
```bash
REPO="/tmp/ontograph space test/repo"
CACHE="/tmp/ontograph space test/cache"

# Staged lexical-first index with opt-in packed CAS
.venv/bin/ontograph index "$REPO" --cache-dir "$CACHE" --staged --pack-cas

# Readiness & live drift check
.venv/bin/ontograph stats "$REPO" --cache-dir "$CACHE" --check-live

# Search, symbol lookup, graph neighbors, trace, byte-exact source verify, audit
.venv/bin/ontograph search "$REPO" "checkout" --cache-dir "$CACHE" --json
.venv/bin/ontograph symbol "$REPO" "process_order" --cache-dir "$CACHE" --json
.venv/bin/ontograph neighbors "$REPO" "<node_key>" --cache-dir "$CACHE" --json
.venv/bin/ontograph trace "$REPO" "<node_key>" --depth 2 --cache-dir "$CACHE" --json
.venv/bin/ontograph verify-source "$REPO" --cache-dir "$CACHE" --json
.venv/bin/ontograph audit "$REPO" --cache-dir "$CACHE" --json

# Storage breakdown & dry-run quota cleanup
.venv/bin/ontograph storage "$REPO" --cache-dir "$CACHE" --dry-run --json
```

## 5. Independent Human Adjudication (`G1-G`)
To perform the pending human review against the preserved 240-item queue without modifying legacy M12 files:
```bash
.venv/bin/ontograph handcheck . \
  --file reports/phase01/v1.1/review_queue.jsonl \
  --interactive \
  --resume \
  --reviewer "<reviewer-name>" \
  --strict
```
Allowed verdicts: `CORRECT`, `INCORRECT`, `UNCERTAIN`, `SKIPPED`. Scoring reports `PENDING_INDEPENDENT_REVIEW` until `>= 100` adjudicated items exist and enforces `>= 95%` precision (`CORRECT / (CORRECT + INCORRECT)`).
