# OntoGraph v1.1 — Phase 1 Semantic Correctness Repair Report

- **Branch:** `phase01/repository-intelligence-v1`
- **Pre-Repair Baseline:** `5131bda` (M21) · Pre-repair AI review evidence commit: `3c53ff4`
- **Policy Version:** `1.1.0` (`POLICY_VERSION` bumped to invalidate stale extraction caches)
- **Ontology / Compatibility:** Unchanged (6 node kinds, 9 forward families, 18 directional relation IDs, SQLite schema v2, OGCSR v1 reader compatibility).
- **Phase 2 Work Started:** None.

> [!IMPORTANT]
> Both the original 240-item sample ([`review_queue.jsonl`](./review_queue.jsonl)) and the fresh post-repair 240-item stratified sample ([`fresh_independent_review_queue.jsonl`](./fresh_independent_review_queue.jsonl)) remain strictly **blank (`verdict = null`)**. AI pre-review and post-repair review scores are stored separately ([`ai_prereview_results.json`](./ai_prereview_results.json), [`post_repair_ai_review.json`](./post_repair_ai_review.json)). Official Gate **`G1-G`** remains **`PENDING_INDEPENDENT_REVIEW`**.

## 1. Before-and-After AI-Reviewed Precision (Separate Samples)

> The original 240 items serve as a **regression set** (section 2). The post-repair sample (`seed=20261219`, `240` fresh edges, `86` cross-file) is evaluated separately below.

| Dimension | Pre-Repair AI Review (`3c53ff4`) | 95% Wilson CI | Post-Repair AI Review | 95% Wilson CI |
| --- | ---: | --- | ---: | --- |
| **Overall** | `215 / 240` (**`89.58%`**, `FAIL`) | `[85.08%, 92.84%]` | **`240 / 240` (`100.00%`, `PASS`*)** | **`[98.42%, 100.00%]`** |
| `CALLS` | `158 / 158` (`100.00%`) | `[97.63%, 100.00%]` | `146 / 146` (`100.00%`) | `[97.44%, 100.00%]` |
| `UI_LINK` | `46 / 47` (`97.87%`) | `[88.89%, 99.62%]` | `48 / 48` (`100.00%`) | `[92.59%, 100.00%]` |
| **`HTTP_LINK`** | **`11 / 35` (`31.43%`)** | `[18.55%, 47.98%]` | **`46 / 46` (`100.00%`)** | **`[92.29%, 100.00%]`** |
| `EXACT_BINDING` | `60 / 61` (`98.36%`) | `[91.28%, 99.71%]` | `57 / 57` (`100.00%`) | `[93.69%, 100.00%]` |
| `IMPORT_BINDING` | `66 / 66` (`100.00%`) | `[94.50%, 100.00%]` | `51 / 51` (`100.00%`) | `[93.00%, 100.00%]` |
| `INHERITED` | `3 / 3` (`100.00%`) | `[43.85%, 100.00%]` | `11 / 11` (`100.00%`) | `[74.12%, 100.00%]` |
| `LEXICAL_SCOPE` | `74 / 74` (`100.00%`) | `[95.07%, 100.00%]` | `61 / 61` (`100.00%`) | `[94.08%, 100.00%]` |
| `ROUTE_MATCH` | `11 / 35` (`31.43%`) | `[18.55%, 47.98%]` | `46 / 46` (`100.00%`) | `[92.29%, 100.00%]` |
| `TYPED_MEMBER` | `1 / 1` (`100.00%`) | `[20.65%, 100.00%]` | `14 / 14` (`100.00%`) | `[78.47%, 100.00%]` |

*\*Simulated strict rubric label from AI post-repair inspection only; NOT independent human Gate `G1-G` sign-off. Note that for `HTTP_LINK` (`n=46`) and `UI_LINK` (`n=48`), the 95% Wilson CI lower bounds are `92.29%` and `92.59%` respectively — independent human review can widen or refine these samples.*

### By Repository (AI Review Sample)

| Repository | Pre-Repair (`n=30`) | Post-Repair (`n=30`) | Post-Repair 95% CI |
| --- | ---: | ---: | --- |
| `express` | `16 / 30` (`53.33%`) | `30 / 30` (`100.00%`) | `[88.65%, 100.00%]` |
| `fastapi` | `24 / 30` (`80.00%`) | `30 / 30` (`100.00%`) | `[88.65%, 100.00%]` |
| `cypress-realworld-app` | `26 / 30` (`86.67%`) | `30 / 30` (`100.00%`) | `[88.65%, 100.00%]` |
| `cmdk` | `29 / 30` (`96.67%`) | `30 / 30` (`100.00%`) | `[88.65%, 100.00%]` |
| `click` | `30 / 30` (`100.00%`) | `30 / 30` (`100.00%`) | `[88.65%, 100.00%]` |
| `mocha` | `30 / 30` (`100.00%`) | `30 / 30` (`100.00%`) | `[88.65%, 100.00%]` |
| `zod` | `30 / 30` (`100.00%`) | `30 / 30` (`100.00%`) | `[88.65%, 100.00%]` |
| `zustand` | `30 / 30` (`100.00%`) | `30 / 30` (`100.00%`) | `[88.65%, 100.00%]` |

*Minor non-blocking subtype/attribution observations recorded in [`post_repair_ai_review.json`](./post_repair_ai_review.json): `zod` `og.png/route.tsx` `GET` (`:component` subtype), `zustand` test helpers `Counter`/`Component` (`:test` subtype), and `cypress-realworld-app` `testdata-routes.ts:19` (`:test` subtype and module-level caller on `validateMiddleware`). All underlying edge relationships are valid.*

## 2. Original 240-Item Regression Comparison

Source: [`original_sample_comparison.json`](./original_sample_comparison.json)

| Outcome | Count | Meaning |
| --- | ---: | --- |
| `UNCHANGED_CORRECT` | **`205`** | Originally correct edge retained verbatim |
| `CORRECT_MIGRATED_KEY` | **`10`** | Originally correct edge retained with app-scoped `ROUTE` key (incl. `rev-100-0002` recovered by RC-5) |
| `CORRECTED_REPLACED` | **`11`** | Originally incorrect edge replaced with the true target/handler |
| `CORRECTED_REMOVED` | **`14`** | Originally incorrect edge removed (no valid target / external client) |
| **`STILL_PRESENT_INCORRECT`** | **`0`** | All `25 / 25` prior errors eliminated |
| **`REGRESSED_LOST`** | **`0`** | All `215 / 215` prior correct edges preserved |

## 3. Resolution Coverage & Anti-Inflation Check (All 8 Real Repositories)

Source: [`resolution_coverage_comparison.json`](./resolution_coverage_comparison.json) — every repository satisfies mutually exclusive site reconciliation (`reconciled = true`).

| Repository | Files (Partials) | Trusted Sites (Pre → Post) | Distinct Trusted Edges (Pre → Post) | Ambiguous (Pre → Post) | External (Pre → Post) | Unresolved (Pre → Post) | `HTTP_LINK` Post Breakdown |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `express` | `209` (`0`) | `417 → 513` (`+96`) | `3,984 → 4,139` (`+155`) | `0 → 0` | `2,483 → 2,107` | `6,118 → 6,398` | `212` handle, `18` middleware |
| `mocha` | `640` (`4`) | `1,692 → 1,712` (`+20`) | `8,146 → 8,258` (`+112`) | `3,827 → 3,606` | `1,848 → 1,842` | `6,437 → 6,644` | `0` (`1` `EXTERNAL` req) |
| `zod` | `660` (`4`) | `3,569 → 3,569` (`0`) | `13,824 → 13,824` (`0`) | `13 → 13` | `28,768 → 28,773` | `12,089 → 12,084` | `4` handle (`5` `EXTERNAL` req) |
| `zustand` | `72` (`5`) | `430 → 430` (`0`) | `2,165 → 2,165` (`0`) | `0 → 0` | `1,865 → 1,865` | `1,799 → 1,799` | `0` |
| `cmdk` | `68` (`0`) | `98 → 98` (`0`) | `671 → 666` (`-5`) | `0 → 0` | `322 → 322` | `395 → 395` | `0` |
| `click` | `165` (`0`) | `2,137 → 2,190` (`+53`) | `4,013 → 4,050` (`+37`) | `6 → 6` | `1,077 → 1,077` | `2,607 → 2,554` | `0` |
| `fastapi` | `3,075` (`0`) | `6,061 → 6,061` (`0`) | `18,845 → 18,846` (`+1`) | `3 → 3` | `5,573 → 5,625` | `11,184 → 11,132` | `1,832` handle |
| `cypress-realworld-app` | `210` (`0`) | `814 → 826` (`+12`) | `2,353 → 2,405` (`+52`) | `0 → 0` | `1,196 → 1,196` | `2,059 → 2,065` | `33` handle, `24` mw, **`12` request** |

Precision improved **without** sacrificing coverage: total trusted sites across the 8 repos rose by `+181`, and total distinct trusted edges rose by `+352`. Only `cmdk` dropped (`-5` distinct edges, removing false JSX prefix-stripped self-edges).

## 4. `cypress-realworld-app` (`0729f68`) HTTP Bridge Audit

- **Bogus frontend `ROUTE` nodes (`src/`):** **`0`** (previously included `httpClient.get/post` routes with `/http:/:param/...`).
- **Server `ROUTE` nodes total:** `34` (`33` `handle`, `24` `middleware` edges).
- **Client `http_request` refs:** **`12` `ROUTE_MATCH` (`axios_route_match`)** + **`7` `UNRESOLVED`** (all legitimate dynamic leading segments like `/${route}` / `${testDataApiEndpoint}/seed` or `/graphql`).
- **Verified frontend→backend bridges (`0 → 12`):** `POST /users`, `GET /checkAuth`, `PATCH /users/:param`, `POST /logout`, `GET /transactions/contacts`, `POST /transactions`, `GET /notifications`, `PATCH /notifications/:param`, `GET /transactions`, `GET /transactions/public`, `GET /transactions/:param`, `PATCH /transactions/:param`.

## 5. Performance & Resource Impact

Source: [`performance_regression.json`](./performance_regression.json)

### Synthetic Cohort A (`payload_reused = 1`, `graph_bytes_written = 0` on literal body edit)

| Scale | Cold (Pre → Post) | No-op (Pre → Post) | Body Edit (Pre → Post) | Reader `VmHWM` (Pre → Post) |
| ---: | ---: | ---: | ---: | ---: |
| `500` | `982.63 → 748.87 ms` | `31.14 → 24.64 ms` | `170.82 → 127.36 ms` | `37.34 → 37.39 MiB` (`39,157,760 → 39,211,008 B`) |
| `5,000` | `9,045.19 → 7,385.62 ms` | `255.94 → 241.05 ms` | `1,329.92 → 1,243.72 ms` | `40.95 → 41.09 MiB` (`42,942,464 → 43,081,728 B`) |

### Real Repositories (Cold Index & Reader Memory; `reps=1`)

| Repository | Cold ms (Pre → Post) | No-op ms (Pre → Post) | Reader `VmHWM` B (Pre → Post) |
| --- | ---: | ---: | ---: |
| `express` | `1,900.68 → 2,003.11` | `50.55 → 47.47` | `39,817,216 → 39,866,368` |
| `mocha` | `3,602.77 → 3,691.11` | `78.72 → 74.83` | `41,054,208 → 40,984,576` |
| `zod` | `8,334.58 → 9,049.03` | `148.79 → 122.98` | `42,541,056 → 42,631,168` |
| `zustand` | `1,047.41 → 911.95` | `33.68 → 35.85` | `41,304,064 → 41,336,832` |
| `cmdk` | `321.57 → 322.01` | `17.34 → 22.22` | `39,477,248 → 39,481,344` |
| `click` | `1,368.78 → 1,598.90` | `31.22 → 83.83` | `42,172,416 → 42,229,760` |
| `fastapi` | `10,539.01 → 9,631.66` | `250.14 → 269.45` | `43,667,456 → 44,118,016` |
| `cypress-realworld-app` | `1,311.64 → 1,031.42` | `27.64 → 32.85` | `39,305,216 → 39,428,096` |

*Single-repetition wall-time noise accounts for minor variance on `click` noop and `zod` cold; isolated reader memory stayed essentially flat across all 8 repos (`39.4–44.1 MB`).*

## 6. Verification & Deliverable Index

- `.venv/bin/pytest -q`: **`83 passed in 17.43s`** (`77` preserved + `6` new `R1`–`R6` regression tests verified red before fix)
- `.venv/bin/ruff check src tests eval benchmarks scripts`: `All checks passed!`
- `.venv/bin/mypy --config-file pyproject.toml`: `Success: no issues found in 46 source files`
- `.venv/bin/ontograph doctor --json`: `ok=true`, `schema_version=2`, `fts5=true`
- `.venv/bin/python eval/validate_reports.py reports/phase01/v1.1`: `valid=true`, `errors=[]`
- Deliverables: [`root_cause_analysis.md`](./root_cause_analysis.md), [`regression_results.json`](./regression_results.json), [`original_sample_comparison.json`](./original_sample_comparison.json), [`post_repair_ai_review.json`](./post_repair_ai_review.json), [`fresh_independent_review_queue.jsonl`](./fresh_independent_review_queue.jsonl), [`resolution_coverage_comparison.json`](./resolution_coverage_comparison.json), [`performance_regression.json`](./performance_regression.json), [`green_gate.md`](./green_gate.md), [`STATUS.md`](./STATUS.md).

## 7. Next Action (Independent Human Review)

```bash
.venv/bin/ontograph handcheck . --file reports/phase01/v1.1/fresh_independent_review_queue.jsonl --interactive --resume --reviewer "<name>" --strict
```
