# OntoGraph Phase 4D Acceptance Report — Token-Efficient Context Packaging & Progressive Delivery

- **Date:** 2026-12-22
- **Branch:** `phase4` (continuing from Phase 4C commit `2d9df2dba99493b4ffe2bbe4c23f6629783715d3`; not merged into `main`)
- **Gate 4D Verdict:** **`PASS`**
- **Schema Version:** `ontograph-pack-v1`
- **Hardware / Runtime:** Linux Mint (`Linux-7.0.0-44-generic-x86_64-with-glibc2.39`), Intel Core i5-1135G7 (4C/8T), Python `3.12.3`
- **Reference Tokenizer Policy:** `est_utf8_div3` (`ceil(len(serialized_utf8_bytes) / 3)`, `exact=False`) — conservative offline byte-based estimate because `tiktoken`, `tokenizers`, and `transformers` are not installed in the lean offline runtime. Paired with an independent hard UTF-8 byte ceiling (`bcap`).

---

## 1. Baseline vs Post-Implementation Verification

| Check | Phase 4C Baseline | Phase 4D Result | Status |
| --- | --- | --- | --- |
| Full core regression suite (`pytest -q`) | `160 passed, 9 skipped` | **`165 passed, 9 skipped`** (`20.03s`) | **PASS** |
| Offline ML regression suite (`tests/phase04 tests/phase03`) | `39 passed` | **`44 passed`** (`8.56s`) | **PASS** |
| Repository-wide Ruff (`src tests eval benchmarks scripts`) | `All checks passed!` | **`All checks passed!`** | **PASS** |
| Repository-wide `mypy src/ontograph` | `0` issues (`89` files) | **`0` issues (`95` files)** | **PASS** |
| Frozen Phase 1–3, 4A–4C & `artifacts/` diff | — | Empty (`git diff --stat` produced zero lines) | **PASS** |
| Frozen SHA-256 digests (`protocol`, train/val, test) | `94cc6ef1...`, `91fd7a46...`, `ff299b79...` | Exact match | **PASS** |
| Budget compliance (all benchmark cases × 3 profiles) | — | **`100.0%`** (`tok.b <= bcap`, `tok.t <= tcap`, exact self-consistent `tok`) | **PASS** |
| Warm packing latency target (`<= 20.0 ms` p95) | — | **`1.7461 ms`** max observed p95 | **PASS** |

---

## 2. Gate 4D Checklist

| Requirement | Status | Evidence |
| --- | --- | --- |
| Context budget engine (`minimal=800`, `balanced=1600`, `deep=3200` + custom) | **PASS** | `src/ontograph/context_packing/budget.py` enforces `MIN_BUDGET_TOKENS=128`, `HARD_MAX_TOKENS=16384`, `MIN_BUDGET_BYTES=384`, `HARD_MAX_BYTES=65536`, injectable `TokenEstimator`, independent byte cap, and self-convergent `finalize_with_accounting()`. |
| Offline tokenizer honesty | **PASS** | Every packed envelope emits `tok={"m":"est_utf8_div3","x":false,...}` — never mislabeled as an exact LLM token count. |
| Compact universal contracts (all 8 response types) | **PASS** | `codebase_context`, `task_context`, `bug_localization`, `symbol_lookup`, `dependency_trace`, `change_impact`, `expansion`, and `status_error` in `packers.py` & `contracts.py`; 8 validated canonical examples in [`docs/contracts/examples/phase04d/`](../../docs/contracts/examples/phase04d/). |
| Evidence-aware selection & zero silent drops | **PASS** | Coherent-unit shedding ordered by task intent; never blindly slices JSON strings or UTF-8 code points. Every shed category updates `trunc=true` and `drop` counts. Exhausted tiny budgets emit valid `BUDGET_EXCEEDED` JSON (raising `BudgetExceededError` only on impossible configs). |
| Progressive context delivery (`BudgetedExpansionStore`) | **PASS** | `expansion.py` supports all 6 targeted kinds (`file_detail`, `symbol_neighbors`, `related_tests`, `source_excerpt`, `dependency_edges`, `diagnostic_evidence`), thread-safe bounded LRU+TTL, `workspace_id`/`snapshot_id`/`generation` isolation (`INVALID_HANDLE` / `STALE_HANDLE`), optional `principal_id` scoping for Phase 4E, `..`/NUL rejection, and zero arbitrary FS traversal. |
| Source excerpt handling & redaction | **PASS** | `excerpts.py` merges overlapping/adjacent line spans, clips on line or valid UTF-8 code-point boundaries, preserves indentation, and applies Phase 4B `redact_production_text()` before serialization. Repository/log responses mark `"untrusted": true`. |
| Opt-in CLI budget flags & legacy compatibility | **PASS** | Added `--budget` and `--budget-bytes` to `stats`, `locate`, `context`, `task-context`, `find-symbol`, `trace` (`--symbol`), and `impact` in `src/ontograph/cli.py` (`+127` lines). Unbudgeted output remains unchanged. |
| Regression & edge-case coverage | **PASS** | `tests/phase04/test_context_packing.py` covers budget boundaries, tiny/invalid budgets, Unicode/JSON escaping, all 8 packers × 3 profiles, determinism, secret redaction, excerpt merging, all 6 expansion kinds, `principal_id` & cross-workspace mismatch, traversal rejection, concurrent thread-safe reads, TTL expiry, post-sync `STALE_HANDLE`, and CLI compatibility. |

---

## 3. Before / After Benchmarks, Compliance & Latency

Source receipt: [`phase04d_benchmarks.json`](phase04d_benchmarks.json) (`n=30` warm packing trials per profile; packing overhead measured strictly separately from indexing, retrieval, and inference).

*All byte reductions compare full serialized Phase 4A–4C dataclass JSON against compact `ontograph-pack-v1` JSON. Conservative reference tokens are `ceil(utf8_bytes / 3)` (`x=false`).*

### 3.1 `full_stack_web_13f` (`13` files; `VmHWM = 52.867 MiB`, `VmRSS = 50.645 MiB`)

| Case | Orig Bytes (`est_t`) | Profile | Packed Bytes (`est_t`) | Reduction | `p50 / p95 / max` (ms) | `trunc` / `drop` | Retention |
| --- | ---: | --- | ---: | ---: | ---: | --- | --- |
| `codebase_context` | `4,723` (`1,575`) | `min` / `bal` / `deep` | `1,900` (`634`) / `1,902` (`634`) / `1,898` (`633`) | `59.77%` / `59.73%` / `59.81%` | `0.073/0.090/0.145` · `0.073/0.095/0.180` · `0.071/0.080/0.090` | `false` / `{}` | — |
| `task_context` | `8,861` (`2,954`) | `min` / `bal` / `deep` | `2,229` (`743`) / `3,341` (`1,114`) / `3,337` (`1,113`) | `74.84%` / `62.30%` / `62.34%` | `0.314/0.403/0.585` · `0.180/0.254/0.280` · `0.191/0.356/0.514` | `true`\* / `{}` | `1.0` / `1.0` / `1.0` |
| `symbol_lookup` | `660` (`220`) | `min` / `bal` / `deep` | `431` (`144`) / `433` (`145`) / `429` (`143`) | `34.70%` / `34.39%` / `35.00%` | `0.037/0.047/0.072` · `0.032/0.040/0.051` · `0.031/0.038/0.044` | `false` / `{}` | — |
| `dependency_trace` | `11,182` (`3,728`) | `min` / `bal` / `deep` | `2,282` (`761`) / `2,710` (`904`) / `2,706` (`902`) | `79.59%` / `75.76%` / `75.80%` | `0.267/0.320/0.503` · `0.095/0.120/0.132` · `0.085/0.102/0.124` | `min`: `true` (`edges:1, cycles:2`); `bal`/`deep`: `false` | — |
| `change_impact` | `1,485` (`495`) | `min` / `bal` / `deep` | `551` (`184`) / `553` (`185`) / `549` (`183`) | `62.90%` / `62.76%` / `63.03%` | `0.030/0.040/0.051` · `0.031/0.034/0.038` · `0.029/0.044/0.046` | `false` / `{}` | — |
| `bug_locate_500_lines` *(log `21,671 B`)* | `6,472` (`2,158`) | `min` / `bal` / `deep` | `1,589` (`530`) / `1,591` (`531`) / `1,587` (`529`) | `75.45%` / `75.42%` / `75.48%` | `0.111/0.161/0.182` · `0.100/0.127/0.148` · `0.101/0.107/0.134` | `false` / `{}` | Error & frame retained: `true / true` |
| `bug_locate_5000_lines` *(log `216,209 B`)* | `6,479` (`2,160`) | `min` / `bal` / `deep` | `1,589` (`530`) / `1,591` (`531`) / `1,587` (`529`) | `75.47%` / `75.44%` / `75.51%` | `0.216/0.309/0.506` · `0.116/0.222/0.295` · `0.121/0.142/0.257` | `false` / `{}` | Error & frame retained: `true / true` |
| `bug_locate_50000_lines` *(log `2,161,592 B`)* | `6,484` (`2,162`) | `min` / `bal` / `deep` | `1,589` (`530`) / `1,591` (`531`) / `1,587` (`529`) | `75.49%` / `75.46%` / `75.52%` | `0.111/0.152/0.164` · `0.109/0.129/0.137` · `0.110/0.124/0.126` | `false` / `{}` | Error & frame retained: `true / true` |

*\*`full_stack_web_13f:task_context` sets `trunc=true` with `drop={}` because upstream Phase 4C `TaskContextResult.truncated` was already `true` (`>10` candidate files).*

### 3.2 `ontograph_400f` (`400` files; `VmHWM = 143.820 MiB`, `VmRSS = 121.336 MiB`)

| Case | Orig Bytes (`est_t`) | Profile | Packed Bytes (`est_t`) | Reduction | `p50 / p95 / max` (ms) | `drop` counts | Retention |
| --- | ---: | --- | ---: | ---: | ---: | --- | --- |
| `codebase_context` | `22,609` (`7,537`) | `minimal` | `2,074` (`692`) | `90.83%` | `0.498 / 0.718 / 0.875` | `mods:5, entry:9, models:22, rels:17, tests:20` | — |
| `codebase_context` | `22,609` (`7,537`) | `balanced` | `2,972` (`991`) | `86.85%` | `0.422 / 0.572 / 0.631` | `mods:3, entry:7, models:20, rels:14, tests:17` | — |
| `codebase_context` | `22,609` (`7,537`) | `deep` | `7,053` (`2,351`) | `68.80%` | `0.195 / 0.299 / 0.409` | `entry:1, models:12, rels:4, tests:10` | — |
| `task_context` | `16,428` (`5,476`) | `minimal` | `2,274` (`758`) | `86.16%` | `0.695 / 0.978 / 1.221` | `tests:7` | `0.5` |
| `task_context` | `16,428` (`5,476`) | `balanced` | `3,497` (`1,166`) | `78.71%` | `0.601 / 0.839 / 0.907` | `tests:5` | `0.5` |
| `task_context` | `16,428` (`5,476`) | `deep` | `6,785` (`2,262`) | `58.70%` | `0.406 / 0.502 / 0.652` | `tests:4` | `0.5` |
| `symbol_lookup` | `672` (`224`) | `min` / `bal` / `deep` | `425` (`142`) / `427` (`143`) / `423` (`141`) | `36.76%` / `36.46%` / `37.05%` | `0.026/0.041/0.247` · `0.029/0.112/0.225` · `0.035/0.042/0.055` | `{}` (`trunc=false`) | — |
| `dependency_trace` | `144,339` (`48,113`) | `minimal` | `1,313` (`438`) | `99.09%` | `1.275 / 1.746 / 2.086` | `edges:248, unres:46, cycles:7` | — |
| `dependency_trace` | `144,339` (`48,113`) | `balanced` | `2,463` (`821`) | `98.29%` | `1.143 / 1.489 / 1.555` | `edges:240, unres:44, cycles:6` | — |
| `dependency_trace` | `144,339` (`48,113`) | `deep` | `4,987` (`1,663`) | `96.54%` | `1.103 / 1.420 / 1.605` | `edges:224, unres:40, cycles:4` | — |
| `change_impact` | `19,577` (`6,526`) | `minimal` | `2,010` (`670`) | `89.73%` | `0.284 / 0.408 / 0.549` | `direct:5, trans:3, tests:6` | — |
| `change_impact` | `19,577` (`6,526`) | `balanced` | `2,965` (`989`) | `84.85%` | `0.105 / 0.132 / 0.251` | `{}` (`trunc=false`) | — |
| `change_impact` | `19,577` (`6,526`) | `deep` | `2,961` (`987`) | `84.88%` | `0.102 / 0.112 / 0.304` | `{}` (`trunc=false`) | — |

---

## 4. Validated Canonical Example Contracts (`docs/contracts/examples/phase04d/`)

All 8 examples parse cleanly, serialize compactly to their exact recorded `tok.b` / `tok.t` values, carry `m="est_utf8_div3"` and `x=false`, and satisfy their declared budget ceilings:

| File | `type` | `prof` | `st` | Compact Bytes / Cap | Est Tokens / Cap |
| --- | --- | --- | --- | ---: | ---: |
| `codebase_context.json` | `codebase_context` | `balanced` | `OK` | `1,902 / 4,800` | `634 / 1,600` |
| `task_context.json` | `task_context` | `balanced` | `OK` | `2,271 / 4,800` | `757 / 1,600` |
| `bug_localization.json` | `bug_localization` | `balanced` | `OK` | `1,205 / 4,800` | `402 / 1,600` |
| `symbol_lookup.json` | `symbol_lookup` | `minimal` | `OK` | `431 / 2,400` | `144 / 800` |
| `dependency_trace.json` | `dependency_trace` | `balanced` | `OK` | `2,710 / 4,800` | `904 / 1,600` |
| `change_impact.json` | `change_impact` | `balanced` | `OK` | `553 / 4,800` | `185 / 1,600` |
| `expansion.json` | `expansion` | `balanced` | `OK` | `753 / 4,800` | `251 / 1,600` |
| `status_error.json` | `status_error` | `minimal` | `OK` | `327 / 2,400` | `109 / 800` |

---

## 5. Frozen Integrity Digests

- `reports/phase03/test_evaluation_protocol.md`: `94cc6ef1fab0d55b314f640a16d6a9913ca557cd5674befffcc6d9ba3e930375`
- `data/phase03/release_OntoGraph_20K_graphs_v1/SHA256SUMS`: `91fd7a46e000291ae84a4d160a25bad9997fc9d47e90524f1bf88e7c985753c2`
- `data/phase03_test_release_OntoGraph_20K_graphs_v1/SHA256SUMS`: `ff299b799678a0dc6debeb0a7302b5739242a66419d47568bff2ebae3f48ea4f`
- `git diff --stat -- src/ontograph/ontology src/ontograph/indexing src/ontograph/retrieval src/ontograph/training src/ontograph/inference src/ontograph/inputs src/ontograph/intelligence artifacts/` → empty.

---

## 6. Known Limitations & Honest Disclosures

- **Conservative byte-based token estimator:** `est_utf8_div3` (`x=false`) is an offline conservative upper-bound heuristic for ASCII/UTF-8 text, **not** an exact BPE token count and not guaranteed universal across arbitrary LLM tokenizers. Callers may inject an exact `TokenEstimator` in Python.
- **No end-to-end LLM token-savings or task-completion claims:** Byte reductions above measure OntoGraph JSON payload shrinkage only; real coding-agent token savings and task-completion impact require separate Phase 5 experiments.
- **`ontograph_400f:task_context` retention (`0.5`):** One of two independently picked benchmark target files ranked in the upstream top-10 candidate list across all three budget profiles (`minimal`, `balanced`, `deep`), so the `0.5` score reflects upstream candidate ranking rather than additional packer loss.
- **Process-local expansion handles:** `BudgetedExpansionStore` handles do not persist across separate CLI invocations; cross-call progressive expansion requires a long-lived server (Phase 4E MCP).
- **`has_continuation` in standalone benchmark:** `phase04d_benchmarks.json` invoked packers directly without wiring live handle registration, so `has_continuation` reports `false` there; handle issuance/resolution/isolation is verified in `tests/phase04/test_context_packing.py`.
- **Phase 3 G3 scientific limitation preserved:** Phase 4D is an engineering packaging milestone and does not retroactively alter the original single-seed Phase 3 research gate outcome.
- **MCP transport intentionally deferred:** Phase 4E (`stdio` MCP server and the seven tools) has not been started.

---

## 7. Changed Files (Phase 4D)

- `src/ontograph/context_packing/__init__.py`
- `src/ontograph/context_packing/budget.py`
- `src/ontograph/context_packing/contracts.py`
- `src/ontograph/context_packing/excerpts.py`
- `src/ontograph/context_packing/expansion.py`
- `src/ontograph/context_packing/packers.py`
- `src/ontograph/cli.py` *(`+127` lines; opt-in `--budget` / `--budget-bytes` flags only)*
- `tests/phase04/test_context_packing.py`
- `scripts/benchmark_phase04d_packing.py`
- `docs/contracts/phase04d_context_packing.md`
- `docs/contracts/examples/phase04d/*.json` *(8 validated contract examples)*
- `reports/phase04/phase04d_benchmarks.json`
- `reports/phase04/phase04d_acceptance.md`

---

## 8. Readiness for Phase 4E

**Ready.** All 8 `ontograph-pack-v1` response packers, `BudgetedExpansionStore` (with `principal_id` scoping), `BudgetPolicy`, redaction, and canonical JSON examples are verified and client-independent on `phase4`. Stopping here pending approval before starting Phase 4E.
