# OntoGraph Phase 3 Held-Out Test — Failure Report

- **Eligible test cases:** `1892`
- **Succeeded:** `1890` (`99.89%`)
- **Failed (counted as `0.0` misses in E2E denominator `1,892`):** `2`
- **Rules/eligibility modified?** `No` (frozen eligibility and 300s watchdog preserved).

| Instance ID | Repo | Class | Elapsed (s) | Root Cause |
| --- | --- | --- | ---: | --- |
| `marcoplaisier__quotepad-27` | `marcoplaisier/quotepad` | `processing_failed` | 5.12 | upstream_repo_http_404_deleted_or_private |
| `meshery__meshery-14095` | `meshery/meshery` | `watchdog_timeout` | 300.44 | hard_watchdog_timeout_300s_large_repo_delta |

## Root-Cause Details

1. **`marcoplaisier__quotepad-27`** (`processing_failed`, `5.12 s`): GitHub returned `HTTP 404` on both `https://github.com/marcoplaisier/quotepad` and the GitHub API (repository deleted or made private). With `GIT_TERMINAL_PROMPT=0`, Git failed with `could not read Username for 'https://github.com'`. Only `1` case in `test.parquet` belongs to this repo.
2. **`meshery__meshery-14095`** (`watchdog_timeout`, `300.44 s`): Hit the hard `300.0 s` per-case watchdog (`primary_language_bucket=Go`, `source=logics-swe-env-2.5k`, `base_commit=169a89d05057...`). An earlier commit of the same repo (`meshery__meshery-3412`) succeeded in `8.30 s` (`132.5 MiB` peak RSS).
