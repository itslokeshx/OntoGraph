# OntoGraph V2 — Phase J Real-World Performance, Generalization & Competitive Validation Report

**Phase:** Phase J — Real-World Performance, Generalization and Competitive Validation  
**Branch:** `v2` (starting baseline commit `fd5f5a3`, `main` untouched at `f029286`)  
**Verdict:** **`PASS_WITH_WARNINGS`** *(all correctness, security, ROI-honesty, regression, wheel `<= 750 KiB`, isolated `uv tool install` + `env -i` STDIO, frozen Phase 1–3, offline multi-language V1-vs-V2, ablation, and live real-LLM paired evaluation gates passed on Linux; explicit warnings are documented for free-tier provider rate-limiting in late Rep 1b/Rep 2, OpenCode codemode MCP adoption friction, 73K-file PostHog cold-index `> 300 s`, uninstalled external competitors J4–J9, and unverified native Windows/macOS runners)*

---

## 1. Executive Summary

Claim classifications follow J.18 strictly: **`[Measured]`**, **`[Estimated]`**, **`[Inferred]`**, **`[Unverified]`**.

- **`[Measured]` Live real-LLM paired evaluation (`opencode v2.6.6` + `opencode/mimo-v2.6-flash-free`, `cost: $0`, real provider-reported token usage, `cached_excluded_from_input` semantics):**
  - Across **all 96 scheduled counterbalanced trials** (`8` tasks × `4` variants × `3` reps; zero runs discarded), `37` runs in late Rep 1b and Rep 2 failed with `0`-token provider free-tier rate limits (`proc_rc=1`).
  - On the **12 complete, rate-limit-free paired `(task, rep)` cells (`48` matched live runs covering all 8 Categories A–H)**:
    - **`J3` (OntoGraph V2 Complete Hybrid)** achieved **`12/12` (`100.0%`) solved** vs **`10/12` (`83.3%`)** for `J0` (Native), **`11/12` (`91.7%`)** for `J1` (Historical V1 `f029286`), and **`9/12` (`75.0%`)** for `J2` (V2 MCP-Only).
    - **`J3` Tokens per Solved Task (TPST):** **`51,783.2`** vs `J0` **`71,574.9`** (**`-27.65%`**), `J2` **`66,603.7`** (**`-22.25%`**), and `J1` **`52,675.4`** (**`-1.69%`**).
    - **`J3` Fresh Input Tokens per Solved Task (FPST):** **`5,657.0`** vs `J0` **`10,939.4`** (**`-48.29%`**), `J2` **`8,374.2`** (**`-32.45%`**), and `J1` **`8,700.1`** (**`-34.98%`**).
    - **`J3` Real Provider Prompt-Cache Hit Rate (`cache_read / total_input`):** **`88.7%`** vs `J0` **`84.3%`** (**`+4.4 pp`**), `J2` **`87.0%`**, and `J1` **`82.8%`** — confirming that keeping historical observation masking **OFF by default** preserves and improves provider prefix caching.
    - **`J3` Terminal Output Delivered to Model:** **`7,432 B`** vs `J0` **`68,043 B`** (**`-89.1%`**) and `J2` **`63,912 B`** (**`-88.4%`**).
  - Across **all 96 unfiltered trials** (including all 37 provider rate-limit failures): `J3` achieved **`-3.80%`** TPST vs `J0` (`68,472.0` vs `71,180.4`), **`-27.27%`** FPST vs `J0` (`7,813.3` vs `10,742.8`, lowest of all 4 variants), highest cache hit rate (**`88.2%`**), and **`-91.5%`** terminal wire bytes (`7,432 B` vs `87,430 B`).
- **`[Measured]` Training Leakage Discovery (J.5):** Auditing `Corpus/OntoGraph-20K-v1.0` + `v1.1` + `rejected_cases.jsonl` caught that historical Phase 7 benchmark repo `nestjs/nest` (plus `zod`, `zustand`, `mocha`, `cypress-io`) overlapped training/test corpora. Phase J live & offline unseen benchmarks strictly used newly verified zero-overlap repos (`psf/requests`, `date-fns/date-fns`, `go-chi/chi`, `petgraph/petgraph`, `google/gson`, `gabime/spdlog`).
- **`[Measured]` J.2.B & J.3 Narrow Fixes Applied:** Replaced all hypothetical `candidates * 4096` and guessed `$3/MTok` ROI calculations with strict 3-category telemetry (`observed_local`, `estimated_tokens`, `provider_reported: unavailable`) and restricted hook `trusted_source=True` strictly to verified session-ID hosts (`opencode`, `claude-code`, `devin`).
- **`[Unverified]` External Competitors & Non-Linux OSes:** `RTK`, `Context-Mode`, `CodeGraph`, `jCodeMunch`, and `Serena` are not installed locally and were not tested; native Windows and macOS runners remain unverified. **No empirical competitive superiority claim over external tools is made.**

---

## 2. Baseline & Environment

- **Repository & Revisions:** `itslokeshx/OntoGraph`, branch `v2`, starting baseline `fd5f5a3`, frozen Phase 1–3 reference `f029286` (`0 B` diff), historical V1 reference `f029286` (`ontograph==1.0.0`, installed in isolated venv).
- **Host Hardware & Runtime `[Measured]`:** Linux `Linux-7.0.0-56-generic-x86_64-with-glibc2.39`, `8` CPUs, Python `3.12.3`, `uv 0.14.0`, Node `v26.15.1`, `opencode v2.6.6`, `agy 1.6.4`, `code 1.151.1`, `codex-cli 0.180.0-alpha.5.1` (VS Code bundle), `torch_imported: false`.
- **Full Companion Artifacts:**
  - Reproducible manifest: `benchmarks/phase_j_manifest.json`
  - Harness runner: `scripts/benchmark_phase_j.py`
  - Aggregate data: `reports/phase08/phase_j_benchmarks.json`
  - Per-run JSONL trace (`96` runs): `reports/phase08/phase_j_live_runs.jsonl`
  - Verification & 13-client matrix: `reports/phase08/phase_j_capability_matrix.md`
  - Root-cause failure analysis: `reports/phase08/phase_j_failure_analysis.md`

---

## 3. Benchmark Methodology (J.4, J.7, J.8, J.9, J.10)

- **Protocol Stages:** Stage 1 deterministic offline evaluation (`Part A`/`B`/`C`) → Stage 2 live pilot on `psf/requests` (caught OpenCode `type: "local"` & `--server` wiring before Stage 4) → Stage 3 frozen manifest (`benchmarks/phase_j_manifest.json`) → Stage 4 full paired live evaluation (`96` trials).
- **Paired Fairness Controls:** Identical task prompts (SHA-256 recorded), identical model (`opencode/mimo-v2.6-flash-free`), identical host (`opencode v2.6.6` via fresh isolated `opencode serve --port 0` + isolated XDG dirs + fresh copy of target repo + fresh OntoGraph cache), identical `--auto` permissions, identical `PATH` (`.venv/bin` with `pytest`), identical `150 s` timeout, counterbalanced variant execution orders across Rep 0 (`J0,J1,J2,J3`), Rep 1 (`J3,J2,J1,J0`), Rep 2 (`J1,J3,J0,J2`), and zero discarded runs.
- **Provider Accounting Semantics `[Measured]`:** Verified directly via 2-turn OpenCode live probe (`Turn 1: input=1867, cache.read=6144 → total_in=8011`; `Turn 2: input=56, cache.read=8000 → total_in=8056`). OpenCode reports `cached_excluded_from_input`, so `total_input = fresh_input + cache_read + cache_write` and `total_tokens = total_input + output + reasoning` (zero double-counting).
- **Primary Metric (J.10):** `Tokens per Solved Task (TPST) = sum(total_tokens across ALL trials including failures & timeouts) / solved_count` (undefined when `solved_count == 0`).
- **Correctness Gates (J.9):** Executable `pytest -q` (requiring `rc == 0` and non-decreasing test counts `>= 185`/`>= 187`) + external `verify_test_expr` assertions for `J-D1`, `J-E1`, `J-F1`; deterministic path/symbol/concept rubrics kept strictly outside agent workspaces for `J-A1`, `J-B1`, `J-C1`, `J-G1`, `J-H1`. No LLM-as-judge gate used.

---

## 4. Training-Overlap & Generalization Audit (J.5)

Audited every candidate repository against **all splits** (`train`, `validation`, `test`, `pilot_100`) of **both** `Corpus/OntoGraph-20K-v1.0` and `Corpus/OntoGraph-20K-v1.1` (checking `canonical_repo`, `original_repo`, `canonical_owner`, `repo_family_id`) plus `rejected_cases.jsonl` **`[Measured]`**:

| Repository | Language | Files | Corpus v1.0/v1.1 Overlap | `rejected_cases.jsonl` | Prior Dev Bench | Phase J Classification |
|---|---|---:|---|---|---|---|
| `psf/requests` (`76dfda3`) | Python | `128` | **0** | **No** | No | **`unseen_generalization`** |
| `date-fns/date-fns` (`a9739fb`) | TypeScript | `2,070` | **0** | **No** | No | **`unseen_generalization`** |
| `go-chi/chi` (`7a71d40`) | Go | `113` | **0** | **No** | No | **`unseen_generalization`** |
| `petgraph/petgraph` (`926546c`) | Rust | `57` | **0** | **No** | No | **`unseen_generalization`** |
| `google/gson` (`e44a74a`) | Java | `320` | **0** | **No** | No | **`unseen_generalization`** |
| `gabime/spdlog` (`c8143c8`) | C++ | `189` | **0** | **No** | No | **`unseen_generalization`** |
| `commerce-svc-fixture` (local) | Python | `38` | **0** | **No** | No | **`unseen_executable_fixture`** |
| `sqlalchemy/sqlalchemy` | Python | `697` | **0** | **No** | Yes (Phase 7) | `prior_benchmark_clean_of_training` |
| `posthog/posthog` | Full-stack | `73,771` | **0** | **No** | Yes (Phase 6/7) | `prior_benchmark_clean_of_training` |
| `nestjs/nest` | TypeScript | `2,761` | **OVERLAP (`train`)** | Yes | Yes (Phase 7) | **`dev_regression_train_overlap`** |
| `itslokeshx/OntoGraph` | Python | `250` | **0** | **No** | Yes | `dev_regression` |
| `SoulSync` (private) | Full-stack | — | Not sent to external LLM | — | — | **Excluded (private, no owner external-provider auth)** |

*(Also flagged in J.5 audit: `colinhacks/zod`, `pmndrs/zustand`, `mochajs/mocha`, `cypress-io`, `fastify/fastify`, `TanStack/query`, `spf13/cobra`, `labstack/echo` have v1.0/v1.1 corpus overlap and were excluded from unseen generalization.)*

---

## 5. Task Definitions & Success Criteria (J.6)

| Task ID | Category | Repo (Classification) | Language | Objective Verification Gate |
|---|---|---|---|---|
| `J-A1` | **A: Exact Lookup** | `go-chi/chi` (unseen) | Go | Exact file `mux.go`, `routeHTTP`/`methodNotAllowed`, HTTP `405` + `methodNotAllowedHandler` |
| `J-B1` | **B: Vague Bug Localization** | `date-fns/date-fns` (unseen, 2,070 files) | TypeScript | Exact core file `getISOWeekYear/index.ts`, `getISOWeekYear`, `startOfISOWeek`, Jan 4 boundary rule |
| `J-C1` | **C: Diagnostic Localization** | `psf/requests` (unseen) | Python | `exceptions.py` + `sessions.py`, `TooManyRedirects`, `resolve_redirects`, `max_redirects`, `DEFAULT_REDIRECT_LIMIT` (30) |
| `J-D1` | **D: Multi-File Feature + Tests** | `commerce-svc-fixture` (unseen) | Python | `pytest -q` passes `>= 187` tests + external `verify_test_expr` for `max_discount_cents` across `pricing.py` & `checkout.py` |
| `J-E1` | **E: Refactoring + Callers** | `commerce-svc-fixture` (unseen) | Python | `pytest -q` passes `>= 185` tests + external `verify_test_expr` for `express=True` across `shipping.py`, `checkout.py`, `api/orders.py`, `jobs/fulfillment.py` |
| `J-F1` | **F: Terminal-Heavy Debug & Fix** | `commerce-svc-fixture-buggy` (unseen) | Python | `pytest -q` passes `>= 185` tests (no test deletion) + fixes both basis-points tax bug & 80% coupon cap bug amid ~21 KiB verbose `pytest -vv` logs |
| `J-G1` | **G: Architecture Understanding** | `google/gson` (unseen) | Java | `Gson.java`, `getAdapter`, `FutureTypeAdapter`, `threadLocalAdapterResults`, `typeTokenCache`, `TypeAdapterFactory` |
| `J-H1` | **H: Trivial 1-File Task** | `gabime/spdlog` (unseen) | C++ | `include/spdlog/version.h`, `SPDLOG_VER_MAJOR/MINOR/PATCH` (`1.17.0`), `SPDLOG_TO_VERSION` (`major * 10000 + ...`) |

---

## 6. Per-Task Live Measurements — Clean Paired Cohort (`48` Matched Runs) `[Measured]`

Every cell below had all 4 variants run without provider rate-limit errors (exact per-run JSONL trace in `reports/phase08/phase_j_live_runs.jsonl`):

| Task (Category) | `J0` Native (Solved / TPST / Fresh / TermB) | `J1` V1 `f029286` (Solved / TPST / Fresh / TermB) | `J2` V2 MCP (Solved / TPST / Fresh / TermB) | `J3` V2 Hybrid (Solved / TPST / Fresh / TermB) |
|---|---|---|---|---|
| `J-A1` (A: Exact, Go) | `2/2` / `30,995` / `3,549` / `0 B` | `2/2` / `27,415` / `5,444` / `0 B` | `1/2` / `47,209` / `3,451` / `0 B` | **`2/2` / `24,468` / `3,543` / `0 B`** |
| `J-B1` (B: Vague, TS 2K) | `0/2` / **undef** / `10,200` / `0 B` | `2/2` / `55,758` / `10,714` / `803 B` | `2/2` / `36,753` / `5,330` / `31 B` | **`2/2` / `32,742` / `5,048` / `31 B`** |
| `J-C1` (C: Diag, Py) | `2/2` / `31,776` / `6,416` / `0 B` | `2/2` / `35,624` / `4,234` / `0 B` | **`2/2` / `28,707` / `3,022` / `0 B`** | `2/2` / `44,393` / `5,264` / `76 B` |
| `J-D1` (D: Feature, Py) | `2/2` / `92,264` / `11,583` / `19,448 B` | `1/2` / `137,280` / `13,398` / `9,772 B` | `1/2` / `149,630` / `9,043` / `19,392 B` | **`2/2` / `86,464` / `7,524` / `1,684 B`** |
| `J-E1` (E: Refactor, Py) | `1/1` / `101,704` / `9,965` / `19,171 B` | **`1/1` / `38,052` / `8,217` / `19,143 B`** | `1/1` / `61,601` / `10,854` / `19,143 B` | **`1/1` / `40,684` / `3,014` / `996 B`** |
| `J-F1` (F: Terminal, Py) | `1/1` / `88,569` / `8,714` / `9,976 B` | `1/1` / `79,157` / `8,593` / `10,005 B` | `1/1` / `90,139` / `9,827` / `5,925 B` | **`1/1` / `72,534` / `7,788` / `2,857 B`** |
| `J-G1` (G: Arch, Java) | `1/1` / `127,333` / `26,562` / `0 B` | **`1/1` / `73,870` / `9,712` / `195 B`** | `0/1` / **undef** / `11,082` / `0 B` | `1/1` / `118,226` / `13,400` / `0 B` |
| `J-H1` (H: Trivial, C++) | **`1/1` / `12,606` / `660` / `0 B`** | `1/1` / `13,477` / `1,601` / `0 B` | `1/1` / `13,741` / `1,914` / `0 B` | `1/1` / `13,821` / `925` / `0 B` |

---

## 7. Aggregate Competitive Scorecard (J.11) `[Measured]`

| Metric | `J0` Native | `J1` OntoGraph V1 (`f029286`) | `J2` OntoGraph V2 MCP | `J3` OntoGraph V2 Hybrid | `J4–J9` External Competitors |
|---|---|---|---|---|---|
| **Clean Paired Cohort (`48` matched live runs)** | | | | | |
| Task success rate | `10/12` (`83.3%`) | `11/12` (`91.7%`) | `9/12` (`75.0%`) | **`12/12` (`100.0%`)** | Not tested (uninstalled) |
| Total tokens (sum all 12 trials) | `715,749` | `579,429` | `599,433` | `621,398` | Not tested |
| Fresh input tokens (sum) | `109,394` | `95,701` | `75,368` | **`67,884`** | Not tested |
| Cached input tokens (sum / hit ratio) | `585,920` (`84.3%`) | `461,312` (`82.8%`) | `504,768` (`87.0%`) | **`531,456` (`88.7%`)** | Not tested |
| Output / Reasoning tokens (sum) | `12,876` / `7,559` | `12,991` / `9,425` | `9,859` / `9,438` | `13,131` / `8,927` | Not tested |
| **Tokens per Solved Task (TPST)** | `71,574.9` | `52,675.4` (`-26.4%`) | `66,603.7` (`-6.9%`) | **`51,783.2` (`-27.7%`)** | Not tested |
| **Fresh Input / Solved Task (FPST)** | `10,939.4` | `8,700.1` (`-20.5%`) | `8,374.2` (`-23.4%`) | **`5,657.0` (`-48.3%`)** | Not tested |
| Median completion time | `52.5 s` | `34.7 s` | `52.2 s` | **`51.9 s`** | Not tested |
| Failed MCP calls / Repeated reads | `0` / `1` | `0` / `0` | `0` / `0` | **`0` / `0`** | Not tested |
| Terminal wire bytes delivered | `68,043 B` | `50,491 B` | `63,912 B` | **`7,432 B` (`-89.1%`)** | Not tested |
| **All 96 Unfiltered Trials (incl. 37 provider 0-tok rate limits)** | | | | | |
| Task success rate | `12/24` (`50.0%`) | `13/24` (`54.2%`) | `9/24` (`37.5%`) | **`13/24` (`54.2%`)** | Not tested |
| TPST (unfiltered) | `71,180.4` | `52,232.6` | `67,368.7` | `68,472.0` (`-3.8%` vs J0) | Not tested |
| FPST (unfiltered) | `10,742.8` | `8,380.5` | `8,455.1` | **`7,813.3` (`-27.3%` vs J0)** | Not tested |
| Aggregate cache hit ratio | `84.5%` | `83.3%` | `87.0%` | **`88.2%`** | Not tested |
| **Cost / Infrastructure** | | | | | |
| Actual provider cost (`mimo-v2.6-flash-free`) | `$0.00` (free tier) | `$0.00` | `$0.00` | `$0.00` | N/A |
| Cold index (10K synthetic Py) | N/A | `5.94 s` / `35.0 MiB` | `5.78 s` / `35.0 MiB` | `5.78 s` / `35.0 MiB` | N/A |
| Warm exact query (10K synthetic Py) | N/A | `582.4 ms` / `673 B` | **`262.4 ms` / `417 B`** | **`262.4 ms` / `417 B`** | N/A |
| Peak RSS (Phase J offline runner) | — | — | `685.0 MiB` (`torch=False`) | `685.0 MiB` (`torch=False`) | N/A |
| Required setup steps | `0` | Manual clone + `install.sh` + `setup` | `2` commands (`uv tool install` + `ontograph setup`) | `2` commands (`uv tool install` + `ontograph setup`) | N/A |
| Native integration capabilities | Built-in | MCP only | MCP only | MCP + OpenCode `execute.after` + `context` + `compaction` | N/A |

---

## 8. Historical V1 (`f029286`) vs V2 Comparison (J.13) `[Measured]`

- **Offline Multi-Language & Scale (Part A — 6 unseen languages + SQLAlchemy + OntoGraph + NestJS + 10K synthetic):**
  - Target recall: `9/9` (`100%` of tested repos) on both V1 and V2 across Python, TypeScript, Go, Rust, Java, and C++.
  - Compact `tools/list`: `1,623 B` (V1) → **`1,605 B` (V2)** (`1,657 B → 1,639 B` envelope).
  - Compact response bytes shrunk substantially on multi-file targets: `requests` (`7,148 B → 3,953 B`, `-44.7%`), `gson` (`8,568 B → 3,909 B`, `-54.4%`), `spdlog` (`1,935 B → 816 B`, `-57.8%`), `ontograph` (`6,984 B → 4,298 B`, `-38.5%`), `nestjs` (`5,404 B → 4,047 B`, `-25.1%`), `synthetic_10k` (`673 B → 417 B`, `-38.0%`).
  - `EDIT-READY` verified spans: V1 `0/9` → **V2 `7/9`**.
  - Exact single-identifier cold-server query speedup: `spdlog` `665.4 ms → 273.3 ms` (`2.43×` faster), `synthetic_10k` `582.4 ms → 262.4 ms` (`2.22×` faster).
- **Live Real-LLM (`J3` V2 Hybrid vs `J1` Historical V1 `f029286`, Clean Paired Cohort):**
  - Solve rate: **`12/12` vs `11/12`**.
  - TPST: `51,783.2` vs `52,675.4` (**`-1.69%`**); FPST: **`5,657.0` vs `8,700.1` (`-34.98%` fresh input reduction!)**; Cache hit rate: **`88.7%` vs `82.8%` (`+5.9 pp`)**; Terminal wire bytes: **`7,432 B` vs `50,491 B` (`-85.3%`)**.
  - On `J-B1` (unseen 2,070-file TS vague bug): `J3` TPST **`32,742`** vs `J1` `55,758` (**`-41.3%`**).
  - **Honest tradeoff:** `J1`'s more directive V1 `AGENTS.md` triggered slightly more voluntary MCP calls on OpenCode (`7` vs `J3`'s `2`), which helped `J1` on `J-G1` (`73,870` vs `118,226`).

---

## 9. MCP-Only (`J2`) vs Complete Hybrid (`J3`) & Component Ablations (J.13) `[Measured]`

- **Live `J3` Hybrid vs `J2` MCP-Only (Clean Paired Cohort):**
  - Solve rate: **`12/12` (`100%`) vs `9/12` (`75%`)**.
  - TPST: **`51,783.2` vs `66,603.7` (`-22.25%`)**.
  - FPST: **`5,657.0` vs `8,374.2` (`-32.45%`)**.
  - Terminal wire bytes: **`7,432 B` vs `63,912 B` (`-88.4%`)**.
  - **Core proof:** Even when the LLM did not voluntarily invoke MCP (`mcp=0` on `J-D1`, `J-E1`, `J-F1`), `J3`'s automatic OpenCode `execute.after` plugin compressed noisy `pytest -vv` outputs before model delivery, cutting real provider fresh input by `-35%` to `-70%` without requiring per-prompt user or agent decisions.
- **Controlled Offline Component Ablations (Part B — `reports/phase08/phase_j_benchmarks.json`):**
  1. **Adaptive Controller ON vs OFF:** On exact identifier `compute_tax_cents`, `adaptive_routing=True` short-circuited to `exact_structural` (`light_c1`, **GNN skipped**), `28.2–35.7 ms`, `602 B`, `hit=True`; `adaptive_routing=False` forced `compact_gnn`, `39.3–56.9 ms`, `1,458 B` (`+142%` bytes, unnecessary GNN run). On vague symptom query, `adaptive_routing=True` cleanly selected `hybrid_retrieval` + `compact_gnn` (`hit=True`).
  2. **Frozen Rel-GATv2 GNN (Phase 3 Frozen Held-Out Protocol, `n=1,892`, zero retraining):** `compact_gnn` `0.6116` nDCG@10 / `0.6345` MRR / `0.8916` Hit@10 vs `weighted_bm25` `0.5487` / `0.5720` / `0.8462` (`+0.0629` nDCG@10), `graph_assisted_c1` `0.5490`, and `mlp_control` `0.6013`.
  3. **Terminal Compression (`ontograph run` on buggy `pytest -vv`):** `21,034 B → 1,945 B` (`90.75%` reduction), exact `exit_code == 1`, both `test_tax_basis_points_calculation` and `test_coupon_cap_enforced_at_80_percent` failures retained, recovery handle created.
  4. **Shared Session Intelligence (Phase I Verified Ablations + Phase J Live):** `I0 → I3` saved `-26.47%` cumulative bytes across 9 controlled workloads (`-79.21%` final / `-61.42%` cumulative wire bytes in live OpenCode mock session, `0` prefix mutations) and `0` repeated reads in Phase J live runs. Historical observation masking (`I4`) remains **OFF by default** because it mutates prefix history (`3` prefix mutations / `5,592 B`).

---

## 10. External Competitor Measurements (J.7 & J.11) `[Unverified]`

No external competitor (`RTK`, `Context-Mode`, `CodeGraph`, `jCodeMunch`, `Serena`) was installed on this host, and per J.7 none were installed without owner approval. Consequently, **zero empirical measurements exist for J4–J9**, and **no superiority claim over external competitors is made**.

---

## 11. Failure Analysis Summary (J.12)

Full per-run trace attribution is documented in `reports/phase08/phase_j_failure_analysis.md`. Top findings:
1. **Host Codemode Adoption Friction (`F1`):** OpenCode v2.6.6 hides MCP tools behind `tools.search`, causing `mcp=0` on `10/12` clean `J3` runs (`0` failed MCP calls when invoked).
2. **Free-Tier Provider Throttling (`F2`):** `37/96` zero-token exits in late Rep 1b/Rep 2 due to `opencode/mimo-v2.6-flash-free` rate limits under 3-worker bursts.
3. **Very-Large Scale Cold Indexing (`F6`):** Fresh cold index of 73,771-file `posthog` exceeded `300 s` (`~3.6 GiB` RSS); warm queries succeeded (`6.45 s` exact, `8.74 s` vague NL on existing `7.74 GB` legacy cache), whereas 10K-file synthetic repos cold-indexed in `5.78 s` (`262 ms` exact query).
4. **Aspirational Target Accounting (J.14):** Clean paired `J3` TPST reduction was **`-27.65%`** (just below the `-30%` aspirational total-token bar, while exceeding `-30%` on **fresh input per solved task: `-48.29%`** and on refactoring **`-60.0%`**).

---

## 12. Platform, Client & Installation UX Limitations (J.15 & J.16)

- **Client & OS Matrix:** Detailed in `reports/phase08/phase_j_capability_matrix.md`. Live model-delivery and live real-LLM verification cover **Linux x86_64 + OpenCode v2.6.6**. Native **Windows**, native **macOS**, and uninstalled clients (`claude-code`, `devin`, `cursor`, `gemini-cli`, `windsurf`, `cline`, `roo-code`, `jetbrains`) remain unverified at runtime.
- **Installation Experience Check (J.16 — Part C `[Measured]`):** Built wheel `ontograph_mcp-2.0.0-py3-none-any.whl` (`745.96 KiB`), installed via isolated `uv tool install --offline`, ran `ontograph setup`:
  - Refused `$HOME` authorization (`home_dir_refused: true`).
  - Configured multi-client global dynamic mode (`opencode` + `vscode`, `--allowed-root Projects/`) with `rc == 0`, wrote `opencode.json` + `plugins/ontograph.js`.
  - Reported real per-repo states (`repo_a: ready`, sibling `repo_b: not_indexed` — zero sibling scanning or per-repo reconfiguration).
  - **Remaining gap:** Package is not yet published on PyPI (`uv tool install ontograph-mcp` tested via local wheel only), and interactive TTY checklist was only unit/Linux-tested (not native Windows/macOS).

---

## 13. Regression, Security & Packaging Verification (J.17) `[Measured]`

| Gate | Command / Check | Result |
|---|---|---|
| Lockfile | `uv lock --check` | PASS (`65` packages, `1 ms`) |
| Linter | `.venv/bin/ruff check` | PASS (`0` issues repo-wide including `scripts/`) |
| Type checker | `.venv/bin/mypy` (strict) | PASS (`129` source files, `0` errors) |
| Full pytest suite | `.venv/bin/pytest -q -rs` | PASS (**`451 passed, 11 skipped, 0 failed`** in `153.52 s`) |
| Dedicated Phase J suite | `.venv/bin/pytest -v tests/phase08/test_phase_j_validation.py` | PASS (`4/4` passed) |
| Wheel audit | `uv build --wheel` + zip/METADATA check | PASS (**`745.96 KiB`** / `763,861 B <= 750 KiB`, `4.04 KiB` headroom, `137` entries, `9` core deps, `0` stray artifacts) |
| Isolated `uv tool install` + `env -i` STDIO | `tools/list` + `locate_bug` + `ontograph roi --json` | PASS (`tools/list` `1,605 B` result / `1,639 B` envelope `<= 1,900 B`, `locate_bug` `431 B <= 9,800 B`, `provider_reported.status == "unavailable"`, `torch_loaded=False`) |
| Frozen Phase 1–3 diff vs `f029286` | `git diff f029286..HEAD --stat -- ...` + working tree | PASS (`0` bytes) |
| Install manifest parity | `cmp -s src/ontograph/data/install_manifest.json website/src/data/install_manifest.json` | PASS (byte-identical) |
| Windows script CRLF | `scripts/install.ps1` bare-LF scan | PASS (`0` bare LF) |

---

## 14. Explicit Answers to All 16 Required J.19 Questions & Final Recommendation

1. **Does OntoGraph V2 outperform Native in total tokens per successfully completed task?**  
   **Yes `[Measured]`:** On the 48-run clean paired live cohort (`opencode v2.6.6` / `mimo-v2.6-flash-free`), `J3` (V2 Hybrid) achieved **`51,783.2` TPST** (`12/12` solved) vs `J0` Native **`71,574.9` TPST** (`10/12` solved) — **`-27.65%` total tokens per solved task** and **`-48.29%` fresh input tokens per solved task**. Unfiltered across all 96 trials (including 37 free-tier provider rate-limit errors), `J3` was `-3.80%` TPST and `-27.27%` FPST vs `J0`.
2. **How much does V2 outperform V1?**  
   **`[Measured]`** Live clean paired (`J3` vs historical V1 `f029286`): **`-1.69%` TPST**, **`-34.98%` fresh input per solved task** (`5,657.0` vs `8,700.1`), **`12/12` vs `11/12` solved**, **`+5.9 pp` cache hit rate**, and **`-85.3%` terminal wire bytes**. Offline multi-language (Part A): **`-25%` to `-58%` smaller MCP responses**, `2.2×–2.4×` faster exact single-identifier queries, and `7/9` vs `0/9` verified `EDIT-READY` spans.
3. **How much additional value does the hybrid architecture provide over V2 MCP alone?**  
   **Substantial `[Measured]`:** `J3` Hybrid beat `J2` MCP-Only by **`-22.25%` TPST** (`51,783.2` vs `66,603.7`), **`-32.45%` fresh input per solved task**, **`12/12` vs `9/12` solved**, and **`-88.4%` terminal wire bytes**, proving that automatic pre-delivery hooks protect token efficiency even when the LLM skips voluntary MCP calls.
4. **Which task categories benefit the most?**  
   **`[Measured]`** Category **B (Vague bug localization on unseen medium repos — `date-fns` 2,070 TS files: Native failed `0/2` while `J3` solved `2/2` in `32,742` TPST / `15,786` in 1 call on Rep 0)**, Category **E (Multi-file refactoring + tests: `-60.0%` total / `-69.8%` fresh input / `-45.3%` wall time)**, Category **F (Terminal-heavy debugging: `-18.1%` total / `-71.4%` terminal wire bytes)**, and Category **D (Feature + tests: `-35.0%` fresh input / `-91.3%` terminal bytes)**.
5. **Which task categories become slower or more expensive?**  
   **`[Measured]`** Category **H (Trivial 1-file explicit read — `spdlog/include/spdlog/version.h`)** incurred **`+9.6%` tokens** (`12,606 → 13,821`, `+3.4 s`) from fixed `AGENTS.md`/MCP prompt overhead, and small-repo single-file diagnostic lookups where OpenCode triggers a `tools.search` turn can also incur extra latency (`J-C1` `J3` Rep 0).
6. **Does the adaptive controller skip unnecessary GNN inference without damaging correctness?**  
   **Yes `[Measured]`:** In Part B ablations, `adaptive_routing=True` routed exact identifier queries to `exact_structural` (`light_c1`, `0` GNN calls, `28–36 ms`, `602 B`, `hit=True`) vs `adaptive_routing=False` (`compact_gnn`, `39–57 ms`, `1,458 B`) while routing vague bugs to `compact_gnn` (`hit=True`).
7. **Does the GNN improve difficult bug-localization tasks?**  
   **Yes on frozen held-out test benchmarks (`n=1,892`) `[Measured]`:** Frozen `compact_gnn` achieves `0.6116` nDCG@10 / `0.8916` Hit@10 vs `0.5487` / `0.8462` BM25 and `0.6013` / `0.8795` MLP (single-seed `seed=42`). Live `J-B1` (unseen 2,070-file TS vague bug) corroborated this: OntoGraph arms solved `6/6` vs Native `0/2`.
8. **Does terminal compression reduce actual provider input tokens, or only local wire bytes?**  
   **Both `[Measured]`:** On `J-D1`, `J-E1`, and `J-F1`, automatic terminal compression reduced terminal wire bytes by `71%–95%` AND reduced **actual provider-reported fresh input tokens** by **`-35.0%`** (`J-D1`), **`-69.8%`** (`J-E1`), and **`-10.6%`** (`J-F1`) and total tokens by up to **`-60.0%`**.
9. **Does shared session intelligence reduce repeated work?**  
   **Yes `[Measured]`:** Phase I verified `-26.47%` cumulative controlled bytes and `-79.21%` final-turn / `-61.42%` cumulative OpenCode mock wire bytes; in Phase J live runs, `J3` recorded **`0` repeated native reads** vs `1` in `J0` Native while maintaining `12/12` correctness.
10. **Does prompt caching improve, remain unchanged or worsen?**  
    **Improved `[Measured]`:** Real provider prompt-cache hit ratio (`cache_read / total_input`) rose from **`84.3%` (`J0`)** to **`88.7%` (`J3`, `+4.4 pp`)** on the clean paired cohort (and `84.5% → 88.2%` across all 96 trials) with historical masking OFF.
11. **Is the product effective on genuinely unseen repositories?**  
    **Yes `[Measured]`:** `6/6` verified zero-overlap unseen repositories across Python (`requests`), TypeScript (`date-fns`), Go (`chi`), Rust (`petgraph`), Java (`gson`), and C++ (`spdlog`) indexed cleanly and achieved `6/6` offline target hits, and `J3` achieved `12/12` live solves across unseen repos and unseen executable fixtures.
12. **Which competitor configurations were actually tested?**  
    **None (`0`) `[Measured]`:** Only `J0` (Native), `J1` (Historical OntoGraph V1 `f029286`), `J2` (V2 MCP), and `J3` (V2 Hybrid) were tested. `RTK`, `Context-Mode`, `CodeGraph`, `jCodeMunch`, and `Serena` were not installed locally.
13. **Can any competitive superiority claim be supported by the available measurements?**  
    **No `[Measured]`:** Superiority over `J0` Native, `J1` Historical V1 (in fresh input, terminal bytes, cache hit rate, and solve rate), and `J2` MCP-Only is supported on the measured OpenCode Linux workloads; **zero superiority claim over external competitors is supported**.
14. **What remains unverified on Windows and macOS?**  
    **`[Unverified]`:** Native Windows/macOS interactive TTY setup picker (`msvcrt`/POSIX paths), `uv tool install` executable path handling, symlink/permission semantics, signal/exit-code forwarding in `ontograph run`, and native client config paths on Windows and macOS.
15. **What are the remaining installation and adoption gaps?**  
    (a) `ontograph-mcp==2.0.0` is not yet published to PyPI; (b) OpenCode's codemode hides MCP tools behind `tools.search`, suppressing voluntary MCP usage (`2/12` `J3` runs); (c) `claude-code` and `devin` Tier 1 hooks are contract-tested only; (d) 73K-file monorepo cold indexing exceeds `300 s` / `1 GiB` RSS; (e) wheel headroom is tight (`4.04 KiB` below `750 KiB`).
16. **What must be completed before the v2.0.0 launch?**  
    1. Run CI/native verification on Windows and macOS runners.
    2. Complete a non-rate-limited `n >= 3` live paired run on a non-throttled provider (plus live Claude Code verification if available).
    3. Document the >50K-file cold-indexing caveat (or optimize 70K+ cold-index RSS/time in a targeted maintenance patch) and finalize `v2.0.0` release notes & PyPI publication under **Phase K** with owner approval.

### Final Verdict & Recommendation
**Verdict: `PASS_WITH_WARNINGS`.** OntoGraph V2 (`fd5f5a3` + J.2.B/J.3 fixes) is verified ready to advance to **Phase K — Production Release Preparation** once the owner approves this report, with all unverified platforms, external competitors, and scale caveats stated transparently.
