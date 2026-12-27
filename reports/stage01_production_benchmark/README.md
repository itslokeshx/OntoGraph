# Stage 1 Production Benchmark Artifacts (`ontograph-mcp==2.1.0`)

Independent evaluation of the public `ontograph-mcp==2.1.0` production package (Pure-NumPy `compact_typed_s42_full_v1` Rel-GATv2) using `opencode v2.6.6` and `opencode/deepseek-v4.1-flash-free` (`$0.00` cost).

## Contents

- `stage01-gitea/` — Pre-run audit artifacts where the Section 4 training-data leakage gate triggered (`go-gitea/gitea` and `encode/httpx` overlap `OntoGraph-20K-v1.0`/`v1.1` train splits; `go` toolchain not installed on host). `0 / 8` live trials executed.
- `stage01-drizzle-orm/` — Approved replacement benchmark on unseen `drizzle-team/drizzle-orm` (`3bcb6a27ec1f4f1602aeeb0af2f5aec61010d72d`), `8 / 8` independent counterbalanced live trials completed with full per-request token accounting, session exports, patches, logs, and acceptance/regression results.
  - Key reports: `stage01-drizzle-orm/acceptance_report.md`, `stage01-drizzle-orm/failure_analysis.md`, `stage01-drizzle-orm/benchmark_results.json`, `stage01-drizzle-orm/benchmark_comparison.csv`.
  - Per-trial evidence: `stage01-drizzle-orm/sessions/A1-*` through `sessions/B4-*`.
  - Reproducibility files: `stage01-drizzle-orm/benchmark_manifest.json`, `tasks/`, `acceptance_tests/`, `scripts/run_trial.py`, `arm_b_template/`.

## Intentionally Excluded from Git

- `runtime/` (isolated OpenCode databases/auth stores/caches)
- `warm-cache/`, `warm-cache-wt/`, `warm-cache-wt_state/` (OntoGraph index caches)
- `worktree/` (detached `drizzle-orm` checkout)

All `*.log` files under `sessions/` are included so per-session `artifact_checksums.txt` files verify cleanly.
