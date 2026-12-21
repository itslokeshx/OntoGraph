# OntoGraph Phase 3B Step 3 — Optimized 99-Case Pilot Report

- **Generated (UTC):** `2026-12-21T11:04:00Z`
- **Baseline:** `bb23265`
- **Eligible Pilot Pool:** `99` cases from `data/phase03/eligibility/eligible_cases.jsonl` (`train=80`, `validation=19`; `1` quarantined case excluded: `imperialcollegelondon__drunc_ui-207`)
- **Final Green Gate Status:** **`PASS`** *(all 99 accounted for, `97` succeeded, `2` completely diagnosed processing/determinism failures, `0` unexplained failures, `0` integrity/alignment/leakage violations, **`94.95%`** any-gold graph coverage vs `70%` threshold, `0` gold files lost during projection, `110` tests passing)*

> [!IMPORTANT]
> **Scope Disclaimer:** The 99-case pilot is **deliberately full-stack-heavy** (`100%` `application`, `93/99` multi-file, `72/99` cross-stack, `99/99` unique repos). Do **not** generalize these retrieval or latency numbers as representative of the full `17,124`-case corpus (`~4,724` unique repos, `29.92%` application share). Full dataset generation and model training have **not** been started.

---

## 1. Memory Optimization Verification

Replaced full-Parquet `pq.read_table().to_pylist()` materialization in [prepare_phase03_graphs.py](file:///home/loki/Code/OntoGraph/scripts/prepare_phase03_graphs.py) with column-projected (`21` required columns, omitting `gt_patch`/`gt_test_patch`) predicate-pushdown reads (`filters=[("instance_id", "=", ...)]` and `load_case_rows_batch()` via `"in"`).

| Measurement | Before (Full Table) | After (Filtered + Projected) | Improvement |
| --- | ---: | ---: | ---: |
| Single-row load latency (`busyorg__busy-989`) | `603.9 ms` | `70.3 ms` | **`8.6×` faster** |
| Single-row load peak RAM (`VmHWM`) | `2,153.5 MB` | `263.6 MB` | **`8.2×` lower** |
| Full 99-row batch load | — | `42.4 ms` / `317.5 MB` | `0.000 ms` per-case lookup |
| `busyorg__busy-989` end-to-end `VmHWM` | `2,150.2 MB` | `297.9 MB` | **`7.2×` lower** |
| `busyorg__busy-989` numerical SHA-256 | `4314b3d78fe67ce9085743aea45822e9031092abe145d8837066fa14f016ca6f` | `4314b3d78fe67ce9085743aea45822e9031092abe145d8837066fa14f016ca6f` | **Bit-identical** |

---

## 2. Pilot Execution & Failure Analysis

- **Sequential 5-fresh-case smoke (+ reused `busyorg__busy-989`):** `6/6` OK (`68.1 s`, peak system RAM `7.34 GB`, peak disk `628.7 MB`).
- **Remaining 93 cases (`--max-workers 3`, rolling-window RAM/disk guards):** Completed all `99` in **`472.5 s` (`7m 52.5s`)** wall clock (`97` OK, `2` failed, `0` retries needed, `1` reused/resumed).
- **Failures recorded separately in [pilot_failures.jsonl](file:///home/loki/Code/OntoGraph/reports/phase03/pilot_failures.jsonl) (`0` unexplained):**
  1. **`cuttle-cards__cuttle-981`** (`validation`, `cuttle-cards/cuttle` @ `81ff1921c898`, `processing_failed`): `problem_statement` length is **`20,745` chars**, exceeding Phase 2's `16,384`-char (`16 KiB`) runtime limit (`RetrievalRequest.validate()` returned `INVALID_INPUT: query_text exceeds 16 KiB limit`). *Full-corpus scan found **`45 / 17,124`** eligible cases >`16,384` chars (`train=35`, `validation=7`, `test=3`).*
  2. **`javis603__token-monitor-1873`** (`train`, `javis603/token-monitor`, `1,992` files, `determinism_failed`): Hit Phase 2's wall-clock `graph_deadline_truncated` (`StageDeadline.stage_deadline("graph_features")` caps at `200 ms * min(scale, 2.0) = 400 ms` even when `deadline_ms=10000.0`). Under 3-worker CPU load, `run1` (`203` cands) and `run2` (`160` cands) stopped at slightly different edge counts (`e026f7bc...` vs `882203e0...`). Standalone repro confirmed identical `features` and `projection` (`paths equal: True`, `features equal: True`, `proj equal: True`). *`2 / 97` passing pilot cases also emitted `graph_deadline_truncated` (happened to match across runs).*

---

## 3. Retrieval Quality (Weighted BM25 vs Graph-Assisted)

All `99` eligible cases are kept in the denominator below (the `2` failed cases score `0.0`). Full JSON with succeeded-only numbers and all 52 framework groups: [pilot_metrics.json](file:///home/loki/Code/OntoGraph/reports/phase03/pilot_metrics.json).

### Overall & Split Comparison (All Eligible in Denominator)

| Split / Arm | `n` | Any-Gold Pool | All-Gold Pool | Micro Gold Rec | Any-Gold Graph | Lost in Proj | Hit@1 | Hit@3 | Hit@5 | Hit@10 | R@5 | R@10 | MRR | nDCG@10 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Overall — Weighted BM25** | `99` | `93.94%` | `59.60%` | `75.96%` | — | — | `27.27%` | `43.43%` | `56.57%` | `69.70%` | `27.73%` | `39.23%` | `0.3929` | `0.3150` |
| **Overall — Graph-Assisted** | `99` | **`94.95%`** | **`61.62%`** | **`77.49%`** (`303/391`) | **`94.95%`** | **`0` (`0` cases)** | `27.27%` | `43.43%` | `56.57%` | `69.70%` | `27.73%` | `39.23%` | **`0.3932`** | `0.3150` |
| `train` — Weighted BM25 | `80` | `93.75%` | `60.00%` | — | — | — | `25.00%` | — | `53.75%` | `66.25%` | — | — | `0.3688` | `0.2997` |
| `train` — Graph-Assisted | `80` | `95.00%` | `61.25%` | `79.17%` | `95.00%` | `0` | `25.00%` | — | `53.75%` | `66.25%` | — | — | `0.3691` | `0.2997` |
| `validation` — Weighted BM25 | `19` | `94.74%` | `57.89%` | — | — | — | `36.84%` | — | `68.42%` | `84.21%` | — | — | `0.4944` | `0.3797` |
| `validation` — Graph-Assisted | `19` | `94.74%` | `63.16%` | `70.89%` | `94.74%` | `0` | `36.84%` | — | `68.42%` | `84.21%` | — | — | `0.4944` | `0.3797` |

*(Succeeded-only `n=97`: Graph-assisted any-gold `96.91%`, micro gold `79.32%` [`303/382`], Hit@5 `57.73%`, Hit@10 `71.13%`, MRR `0.4013`, nDCG@10 `0.3215`. Graph rank bonus is intentionally `0.0` in Phase 2 C1, so graph lifts **discovery recall** [`+1.01 pp` any-gold, `+2.02 pp` all-gold, `+1.53 pp` micro gold] ahead of Phase 3 GNN reranking.)*

- **3 honest any-gold misses among `97` succeeded cases** (all `train`, zero gold injection):
  - `appsmithorg__appsmith-42387` (`Java`, `13,187` files, `googleSheetsPlugin`)
  - `evcc-io__evcc-11542` (`Go`, `1,211` files, Vue + Go)
  - `rajnandan1__kener-797` (`Other`/Svelte, `841` files, visual overflow bug)

### Breakdowns Across `97` Succeeded Cases (Graph-Assisted vs BM25 Any-Gold)

| Dimension | Group | `n` | BM25 Any | Graph Any | Graph All | Lost | Hit@5 | Hit@10 | MRR | nDCG@10 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Language | `JavaScript/JSX` | `11` | `1.000` | `1.000` | `0.818` | `0` | `0.636` | `1.000` | `0.509` | `0.369` |
| Language | `TypeScript/TSX` | `13` | `1.000` | `1.000` | `0.538` | `0` | `0.538` | `0.692` | `0.339` | `0.233` |
| Language | `Python` | `12` | `1.000` | `1.000` | `0.750` | `0` | `0.917` | `0.917` | `0.572` | `0.484` |
| Language | `PHP` | `12` | `1.000` | `1.000` | `0.417` | `0` | `0.417` | `0.500` | `0.385` | `0.237` |
| Language | `Rust` | `12` | `1.000` | `1.000` | `0.667` | `0` | `0.750` | `0.833` | `0.440` | `0.365` |
| Language | `Java` | `13` | `0.923` | `0.923` | `0.538` | `0` | `0.615` | `0.615` | `0.482` | `0.434` |
| Language | `Go` | `12` | `0.917` | `0.917` | `0.750` | `0` | `0.500` | `0.667` | `0.299` | `0.280` |
| Language | `Other` | `12` | `0.833` | **`0.917`** | `0.583` | `0` | `0.250` | `0.500` | `0.191` | `0.170` |
| Repo size | `<200_files` | `21` | `0.952` | **`1.000`** | `0.905` | `0` | `0.857` | `0.952` | `0.498` | `0.462` |
| Repo size | `200-999_files` | `44` | `0.977` | `0.977` | `0.705` | `0` | `0.568` | `0.750` | `0.387` | `0.323` |
| Repo size | `1000-4999_files` | `27` | `0.963` | `0.963` | `0.370` | `0` | `0.444` | `0.518` | `0.379` | `0.241` |
| Repo size | `>=5000_files` | `5` | `0.800` | `0.800` | `0.200` | `0` | `0.200` | `0.400` | `0.243` | `0.157` |
| Multiplicity | `multi_file` | `91` | `0.956` | **`0.967`** | `0.604` | `0` | `0.593` | `0.703` | `0.402` | `0.310` |
| Multiplicity | `single_file` | `6` | `1.000` | `1.000` | `1.000` | `0` | `0.333` | `0.833` | `0.397` | `0.489` |
| Stack scope | `cross_stack` | `70` | `0.957` | **`0.971`** | `0.629` | `0` | `0.543` | `0.686` | `0.374` | `0.289` |
| Stack scope | `same_stack` | `27` | `0.963` | `0.963` | `0.630` | `0` | `0.667` | `0.778` | `0.472` | `0.405` |
| Tier | `swe_rebench_v21_exec_orig_issue` | `22` | `1.000` | `1.000` | `0.727` | `0` | `0.636` | `0.773` | `0.418` | `0.389` |
| Tier | `swe_rebench_v2_exec_orig_issue` | `31` | `0.968` | `0.968` | `0.613` | `0` | `0.710` | `0.774` | `0.447` | `0.329` |
| Tier | `github_mined_unexecuted` | `29` | `0.897` | **`0.931`** | `0.517` | `0` | `0.414` | `0.552` | `0.349` | `0.265` |
| Tier | `logics_env_verified` | `7` | `1.000` | `1.000` | `0.857` | `0` | `0.429` | `0.714` | `0.278` | `0.262` |
| Tier | `swe_rebench_v2_prs_bugfix_train_only` | `7` | `1.000` | `1.000` | `0.714` | `0` | `0.714` | `1.000` | `0.537` | `0.417` |
| Tier | `multiswerl_202504_exec` | `1` | `1.000` | `1.000` | `0.000` | `0` | `0.000` | `0.000` | `0.067` | `0.000` |

*(Selected frameworks: `Express` `n=11` `g_any=0.909`, `Django` `n=4` `1.000`, `Flask` `n=4` `1.000`, `FastAPI` `n=3` `1.000`, `Angular` `n=4` `1.000`, `Electron` `n=2` `1.000`, `Alpine.js` `n=3` `1.000`, `BullMQ` `n=1` `0.000`; full `52`-framework breakdown is in [pilot_metrics.json](file:///home/loki/Code/OntoGraph/reports/phase03/pilot_metrics.json).)*

---

## 4. Performance Benchmarks & Full 17,124-Case Estimate

Full details: [pilot_performance.json](file:///home/loki/Code/OntoGraph/reports/phase03/pilot_performance.json) and [full_generation_estimate.json](file:///home/loki/Code/OntoGraph/reports/phase03/full_generation_estimate.json).

### Fresh Per-Case Timings (`n=96`, excluding 1 reused case)

| Stage | `p50` | `mean` | `p95` | `max` |
| --- | ---: | ---: | ---: | ---: |
| Fetch (`depth1_blobless`) | `1,700.0 ms` | `2,191.6 ms` | `6,302.4 ms` | `9,972.0 ms` |
| Checkout & `HEAD` verify | `2,821.2 ms` | `5,472.5 ms` | `15,544.0 ms` | `80,840.2 ms` |
| Phase 1 indexing (`cochange=False`) | `1,480.1 ms` | `6,013.0 ms` | `22,596.0 ms` | `92,719.1 ms` |
| Phase 2 retrieval (`DEFAULT`) | `96.0 ms` | `188.7 ms` | `627.1 ms` | `1,295.8 ms` |
| Graph projection (`<=512` / `<=8,192`) | `2.8 ms` | `5.2 ms` | `17.3 ms` | `48.6 ms` |
| Serialization (`.npz` + JSON) | `1.8 ms` | `2.0 ms` | `3.1 ms` | `10.0 ms` |
| **Total per case** | **`7,192.0 ms`** | **`14,349.7 ms`** | **`46,309.9 ms`** | **`118,565.1 ms`** |

- **Graph sizes (`n=97`):** Nodes `p50=271`, `mean=246.1`, `p95=410`, `max=512`; Directed edges `p50=594`, `mean=648.2`, `p95=1,728.8`, `max=2,064`; Candidates `p50=144`, `mean=137.3`, `p95=224`, `max=387`; Serialized bundle `p50=72.3 KB`, `mean=68.1 KB`, `p95=114.7 KB`, `max=174.8 KB`.
- **Resources:** Wall elapsed `472.5 s` (`3` workers); peak system RAM `10.27 GB / 15 GB`; worker `VmHWM` `p50=841.7 MB`, `mean=965.5 MB`, `p95=1,585.6 MB` *(note: workers forked after loading 99-row batch `317.5 MB` + indexing 10–13K file monorepos)*; peak disk **`9.61 GiB`** (`10.32 GB`: `repos=4.43 GB`, `caches=5.87 GB`, `graphs=7.66 MB`); cache reuse `1/97` (`1.03%`), retries `0`, integrity violations `0`.
- **Degraded flags across `97` OK:** `graph_scan_capped=10`, `graph_deadline_truncated=2`, `auto_broadened=1`, `low_lexical_confidence=1`.

### Extrapolation to `17,124` Eligible Cases

| Metric | Estimate | Operational Takeaway |
| --- | ---: | --- |
| Serial wall time (`mean` / `p50`) | `68.26 h` / `34.21 h` | Grouping tasks by `canonical_repo` (`~4,724` unique vs `99/99` unique in pilot) will cut fetch/index overhead substantially. |
| Bounded `2` workers (`1.5×` eff.) / `4` workers (`3.0×` eff.) | `45.50 h` / `22.75 h` | Recommend `2–3` workers on this 15 GB RAM host. |
| Serialized graphs only | **`1.09 GB`** | Fits easily on `169.05 GB` free disk. |
| Ephemeral per-repo checkout/cache cleanup | **`~1.48 GB` peak** | **Required** for full run! |
| Keeping all `17,124` checkouts & caches | `1,665.67 GB` | Exceeds `169.05 GB` free disk — do **not** retain all checkouts. |

---

## 5. Green Gate & Pre-Full-Generation Fixes Recommended

- **Green Gate:** `PASS` — `99/99` accounted for, `0` unexplained failures, `0` graph integrity/alignment/leakage violations, `94.95%` any-gold graph coverage (`>> 70%`), `0` gold files lost in projection.
- **Verification:** `pytest -q` → `110 passed in 20.08s` (`0` failed, `0` skipped); `ruff check` (incl. all 3 Phase 3 scripts) → `All checks passed!`; `mypy src/ontograph` → `Success: no issues found in 57 source files`.
- **Two recommended fixes before launching the full `17,124`-case run:**
  1. Deterministically cap/head-truncate `query_text` to `16,384` chars in `prepare_phase03_graphs.py` (preserving full original `problem_statement` in metadata and recording `query_truncated_chars`), resolving the **`45 / 17,124`** `>16 KiB` cases including `cuttle-cards__cuttle-981`.
  2. Disable wall-clock `graph_features` timeout jitter during offline graph generation (or pass a deterministic offline flag / generous stage cap) so `graph_deadline_truncated` never breaks reproducibility under multi-worker load (`javis603__token-monitor-1873`).
  3. Group full-corpus execution by `canonical_repo` with ephemeral checkout/cache deletion after each repo's cases finish to stay under **`~2–5 GB`** disk.

**Stopped here waiting for owner approval** before starting full dataset generation or model training.
