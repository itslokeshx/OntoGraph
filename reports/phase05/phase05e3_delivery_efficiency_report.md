# OntoGraph Phase 5E.3 — Delivery Efficiency, Source Fidelity & Investigation Turn Reduction Report

- **Branch:** `phase5e3`
- **Reference Base (`main`):** `db4c587ff0a51248399f6154ee5da6c60ad0ef23`
- **Parent on `origin/phase5e3`:** `1ba7ad6cefdd04e99f96227506fb852744c50b4f` (pre-existing Phase U1 `universal_tags` commit, preserved intact)
- **Machine-Readable Receipts:** `reports/phase05/phase05e3_delivery_efficiency_receipts.json`
- **Runtime / Hardware:** Python 3.12.3, OntoGraph `0.1.0rc1` (editable `src/`), Intel Core i5-1135G7 (8 logical cores), CPU-only offline default, OpenCode `v2.6.6` stdio MCP (`--workspace auto --transport stdio --bug-mode auto --budget balanced`)
- **Offline Acceptance Verdict:** **PASS_WITH_LIVE_AB_PENDING** (Gates 0–7 and Stage-1 offline confirmation pass cleanly; Stage-2 live agent A/B trials are pending manual or authorized non-recursive execution per the Run Sheet below.)

---

## 1. Executive Summary & Gate Verdicts

Phase 5E.3 audited and rebuilt OntoGraph's shared post-ranking evidence delivery pipeline (`file -> symbol -> behavioral span -> bounded typed graph -> marginal-utility budget planner -> post-pack accounting`) without touching trained model weights, ontology definitions, the frozen 40-slot `features-v1` schema, or frozen Phase 3 artifacts/reports.

| Gate | Scope | Status | Commit | Key Outcome |
|---|---|---|---|---|
| **Gate 0** | Reproducible baseline, First-Fact-Loss audit, historical reconciliation | **PASS** | `db4c587` | Isolated exact loss stages (`packing_clip`, `rendering_gate`, `symbol_scoring`, `handler_omits_body`, `raw_lines_1_24`); reconciled Django 5-run count (`141` ops, mean `28.2`) separately from `db4c587` single pilot (`326,187` input, `12` ops) |
| **Gate 1** | Source fidelity, post-pack accounting, atomic quotas, handle-family isolation | **PASS** | `2ad5a04` | Zero line-attribution / sibling-concatenation bugs; exact novel-vs-repeated byte tracking post-pack; atomic quota reservation outside IO locks; server-minted `family_id` isolation |
| **Gate 2** | Behavioral selection, local IDF, symptom/domain split, branch windowing, task selector | **PASS** | `f136601` | Fixed 1-line Python & JS arrow false-trivial bug; Express vague prompt `res.send` jumped #2 -> #1 (`35.26` vs `29.19`); `get_task_context(include_excerpts=True)` uses behavioral selector instead of lines 1–24 |
| **Gate 3** | Per-tool clear contracts & stdio modern/legacy integration tests | **PASS** | `de8ae0c` | `find_symbol` returns exact body in 1 call (compact `methods` list for large classes; disambiguation only when ambiguous; typed `src_exp`/`refs_exp`); `trace_dependencies` deduplicates inverse edges while keeping real cycles & bounds/redacts `unres`; `expand_context` drops repeated symbol inventory on ranged reads; MCP `tools/list` = `5,392` B (`1,167` chars instructions+descriptions) |
| **Gate 4** | Marginal-utility bundle planner, 3-file support, conditional compact outline | **PASS** | `58ebc7d` + Stage 8 | Nexus Coupon jumped from `1/3` -> **`3/3` complete on Call 1** (`2,833` B); Express exact & vague both **`2/2` complete on Call 1** (`4,181` B & `4,004` B); conditional outline omitted on complete simple cases and capped at `<=480` B (`<=10%` balanced budget) |
| **Gate 5** | Multi-hop graph evidence ablation (`one_hop` vs `typed_bfs` vs `local_ppr` vs `none`) | **PASS** | `afef23f` | **SHIP `typed_bfs`** (surfaces 2-hop rollback/route links within `<25ms` p95); **KEEP `local_ppr` DISABLED** behind internal switch (promoted utility hubs over rollback methods on Django) |
| **Gate 6** | Measured CPU/memory bottlenecks (anchor SQL, two-step FTS, hub traversal) | **PASS** | `769fe0a` | Nexus 170K anchor probe: **`10,893x` faster** (`653.59ms -> 0.06ms`); Nexus 170K hub traversal: **`87.1x` faster** (`614.91ms -> 7.06ms`); Django FTS: **`2.77x` faster** (`86.59ms -> 31.22ms`) |
| **Gate 7** | Polyglot extraction & skip-ratio reconciliation | **PASS** | Audited | Verified Titan `165,000` files = `83.33%` skipped unsupported (`0` excluded, `0` failed); audited `1ba7ad6` `universal_tags` (`0 -> 24` symbols on 7-file polyglot fixture, full incremental symbol & edge parity, `409.26ms` vs `42.53ms`) |
| **Gate 8** | Two-stage evaluation, receipts, report, rollback & live A/B run sheet | **PASS (Offline) / PENDING (Live)** | Final commit | Offline dev + reserved unseen suites + `light_c1` control + full lint/mypy/pytest/frozen integrity verified; live OpenCode A/B trials documented in Section 10 |

---

## 2. Phase 0 Baseline vs Phase 8 Offline Results (First-Fact-Loss Audit)

All Phase 0 and Phase 8 `locate_bug` parity comparisons ran under `balanced` (`4,800` B ceiling), `mode="auto"` (`compact_gnn` active via CPU `.venv-ml`), and `ONTOGRAPH_DISABLE_UNIVERSAL_TAGS=1` to isolate Phase 5E.3 post-ranking delivery changes against `db4c587`.

### 2.1 Development Suite — Before (`db4c587`) vs After (`phase5e3`)

| Case | Tool | Before (`db4c587`) Facts on Call 1 | Before First Loss Stage & Fidelity Issues | After (`phase5e3`, `compact_gnn`) Facts on Call 1 | After (`phase5e3`, `light_c1` control) | After Wire Bytes (`auto`) | After Fidelity Bugs |
|---|---|---|---|---|---|---|---|
| `django_no_exc` | `locate_bug` | `1/3` (`validate_no_broken_transaction` only) | `packing_clip` (`mark_for_rollback_on_error`), `rendering_gate` (`Atomic.__exit__`), **sibling concatenation bug** | **`2/3` in `ex` + `1/3` (`Atomic.__enter__`) in `outline`** | `2/3` in `ex` + `1/3` in `outline` (`4,503` B) | `4,778` B (`<=4,800`) | **0** |
| `django_with_exc` | `locate_bug` | `1/3` (`validate_no_broken_transaction` only) | `packing_clip`, `rendering_gate`, **sibling concatenation bug** | **`1/3` in `ex` + `2/3` (`mark_for_rollback_on_error`, `Atomic.__enter__`) in `outline`** | `1/3` in `ex` + `2/3` in `outline` (`3,435` B) | `3,081` B | **0** |
| `express_binary_exact` | `locate_bug` | `0/2` on stale warm index (`bff743a32f546dcf` lacked `+members2`); clipped to `1,091` B pre-ladder fix | `symbol_scoring` + stale index + **sibling concatenation bug** | **`2/2` complete `res.send` (`ArrayBuffer.isView` + `Buffer.from`)** (fresh `+members2` index) | `2/2` complete (`4,783` B) | `4,181` B | **0** |
| `express_binary_vague` | `locate_bug` | `0/2` (`res.sendFile` beat `res.send` on uniform weight tie `18.00 == 18.00`) | `symbol_scoring` + **sibling concatenation bug** | **`2/2` complete `res.send` (`ArrayBuffer.isView` + `Buffer.from`)** (0 fn names in query) | `2/2` complete (`4,783` B) | `4,004` B | **0** |
| `nexus_coupon` (170K) | `locate_bug` | `1/3` (`checkoutClient.ts` only) | `rendering_gate` (`coupon/route.ts` & `pricingService.ts` dropped) | **`3/3` all 3 files complete on Call 1** | `3/3` complete (`2,781` B) | `2,833` B | **0** |
| `nexus_stock` (170K) | `locate_bug` | `3/3` (`2,930` B) | `NONE` | **`3/3` complete (`outline=None`)** | `3/3` complete (`3,171` B) | `3,229` B | **0** |
| `titan_routing` (165K) | `locate_bug` | `1/1` (`WEAK_EVIDENCE`, `1,113` B) | `NONE` | **`1/1` complete (`WEAK_EVIDENCE`, `outline=None`)** | `1/1` complete (`1,010` B) | `1,060` B | **0** |
| `aegis_tags` (165K) | `locate_bug` | `1/1` (`1,225` B) | `NONE` | **`1/1` complete (`outline=None`)** | `1/1` complete (`1,427` B) | `1,477` B | **0** |
| `syn_exact_symbol` | `find_symbol` | `0/1` (body omitted; `cont` had `symbol_neighbors` only) | `handler_omits_body_and_source_handle` | **`1/1` exact body (`ex`, `complete=True`, typed `refs_exp`) in 1 call** | N/A (zero-ML) | verified in Gate 3 tests | **0** |
| `syn_feature_task` | `get_task_context` | `0/1` (returned lines `1–24` imports; missed `handle_webhook` L38–42) | `rendering_raw_lines_1_24_in_context_py` | **`1/1` behavioral span (`handle_webhook` L35+)** | N/A (zero-ML) | verified in Gate 2 tests | **0** |
| `isolated_helper_1line` | `_is_trivial_declaration` | `0/2` (both 1-line Python `return x+1` & JS arrow labeled trivial) | `header_excluded_in_body_check` | **`2/2` both recognized behavioral (verified with real `(1, 1)` extractor spans)** | N/A | unit + end-to-end tests | **0** |

Additional synthetic controls (`syn_ambiguous_symbol`, `syn_test_discovery`, `syn_refactor_impact`, `syn_vague_symptom`, `syn_traceback`, `syn_absent_impl`, `syn_oneline_def`) remained **7/7 passing** with zero regressions.

### 2.2 Reserved Unseen Confirmation Set (Never Tuned On During Phases 1–7)

| Unseen Case | Subsystem | `auto` (`compact_gnn`) | `light` (`light_c1` control) | Notes |
|---|---|---|---|---|
| `unseen_django_signals_weakref` | `django/dispatch/dispatcher.py` + `django/db/models/signals.py` | **`1/1`** (`Signal.connect_weakref` in `ex`, `4,709` B, `739.5ms`, 0 fidelity bugs) | **`1/1`** (`4,660` B, `285.4ms`, 0 fidelity bugs) | Complete match on Call 1 across both rankers |
| `unseen_express_etag_fresh` | `lib/request.js`, `lib/response.js`, `lib/utils.js` | **`1/1`** (`req.fresh_or_etag` in `ex`, `2,582` B, `124.3ms`, 0 fidelity bugs) | **`1/1`** (`2,486` B, `62.5ms`, 0 fidelity bugs) | All 3 cross-file participants returned on Call 1 |
| `unseen_django_insufficient_evidence` | Query referencing nonexistent `GraphQLSubscriptionBroker` + generic terms `flush`, `buffer`, `frame` | `status=OK`, `2,536` B (`django/core/management/base.py`, `django/db/migrations/graph.py`) | `status=OK`, `2,979` B | Honest limitation recorded: because the query shared real Django lexical tokens (`flush`, `buffer`, `frame`), BM25 retrieved matching files without fabricating `GraphQLSubscriptionBroker`; by contrast, purely absent vocabulary (`syn_absent_impl`) returned `NO_MATCH`. |

---

## 3. Historical Django Baseline Reconciliation (Separated by Revision)

Historical logs are strictly separated and never pooled across OntoGraph revisions:

1. **Historical 5-Run Baseline (`django@bb4be85` on OntoGraph `2e3a44a`):**
   - **Native (`n=5`):** mean total input `368,817.8` (median `405,486`), mean fresh input `69,119.4`, mean cache read `299,698.4`, mean elapsed `176.18s`, mean `11.8` assistant turns, `0` OntoGraph calls.
   - **Assisted (`n=5`):** mean total input `948,490.6` (median `979,988`), mean fresh input `131,752.2`, mean cache read `816,738.4`, mean elapsed `237.26s`, mean `23.2` assistant turns.
   - **Invocation Count Reconciliation (`28.2` vs `20.4`):** Runtime `metadata.toolCalls` records **140 completed `ontograph.*` operations** (`6 + 19 + 14 + 12 + 89`) plus **1 unlogged attempted `tools.ontograph.search`** in run 4 = **141 total invocations (mean `28.2`)** across `58` OpenCode `execute` wrappers and `7` `search` ops (`0` recorded tool failures). The earlier `20.4` (`102 / 5`) figure was produced by a static regex over wrapper JS source that undercounted `.map()`/`for` loops in runs 2 and 5.
2. **Post-Phase-5E.2 Single Pilot (`django@bb4be85` on OntoGraph `db4c587`, `n=1`):**
   - Total input `326,187` (`37,163` fresh + `289,024` cache read), output `4,314`, reasoning `10,349`, elapsed `134.101s`, `14` assistant turns, `24` native calls (`16` read, `7` grep, `1` shell), `5` execute wrappers, `12` completed OntoGraph ops (`1` `locate_bug`, `2` `find_symbol`, `6` `expand_context`, `3` `trace_dependencies`), `0` failures.

---

## 4. Phase 1–4 Architecture & Delivery Changes

- **Phase 1 — Source Fidelity, Post-Pack Accounting & Isolation (`2ad5a04`):**
  - Introduced typed `EvidenceSpan` records (`file_id`, `symbol_id`, `content_sha256`, `qualified_name`, `kind`, `line_start`, `line_end`, `byte_start`, `byte_end`, `focus_line`, `provenance`, `selection_reason`, `complete`, `redacted`) and boundary-preserving line clipping (`clip_lines_preserving_boundaries`).
  - Eliminated sibling text concatenation (`... [L...] ...`) under primary `ls`/`le`/`complete` metadata; extra spans serialize via an optional compatible `spans` array so no gap is falsely marked delivered.
  - Moved all delivery tracking to a single shared post-pack `record_packed_delivery(...)` across `locate_bug`, `get_task_context`, `find_symbol`, `trace_dependencies`, and `expand_context`, tracking exact redacted evidence bytes vs wire bytes and line-level novel-vs-repeated byte accounting (storing `(rs, re_, sha, eof)` so past-EOF requests are never falsely marked delivered).
  - Made quota reservation atomic (`_reserve_quota` / `_settle_quota`) while keeping disk/SQLite IO outside locks, and scoped duplicate suppression to server-minted `family_id` handle families so two independent investigations sharing a long-lived process never suppress each other's fresh Call 1.
- **Phase 2 — Behavioral Selection, Local IDF & Task Selector (`f136601`):**
  - Fixed `_is_trivial_declaration` by inspecting inline header bodies (fixing false-trivial classification of real 1-line Python `def` and JS arrow functions verified with `(1, 1)` extractor spans), decorators, overloads, strings containing `#`/`//`, and state mutations.
  - Added query-evidence splitting (generic symptom words weighted `0.55x` vs rare domain terms `1.0x`), two-pass candidate-set local IDF `min(3.0, log((N+1)/(df+1))+1)` with uniform fallback for `N < 4`, observable `SelectionBreakdown` + top rejected alternative diagnostics, enclosing-branch windowing for long methods without fake continuity, Markdown heading section selection, and behavioral span selection inside `get_task_context(include_excerpts=True)` (preserving zero-ML execution and cheaper outline-only mode when `include_excerpts=False`).
- **Phase 3 — Clear Tool Contracts & Compact MCP Surface (`de8ae0c`):**
  - `find_symbol`: returns exact unambiguous body in 1 call, compact `methods` list for large classes (`>40` lines), disambiguation list only (zero arbitrary source) when ambiguous, and distinct typed `src_exp` vs `refs_exp` handles while keeping legacy `cont[0]`=`symbol_neighbors` backwards compatibility.
  - `trace_dependencies`: deduplicates inverse `REV_*` edges without suppressing real mutual cycles (`ping <-> pong`) or collapsing distinct symbols sharing a short name; adds `unres_cnt` and bounds/redacts `unres` (`<=3` compact, `<=8` deep).
  - `expand_context`: omits repeated file-wide `symbols` inventory on ranged `file_detail` slices and snaps single-line `line_start` without `line_end` to the enclosing symbol within 80 lines.
  - `locate_bug`: stops emitting `last+1..last+12` `source_excerpt` handles past a complete finished function (retaining `diagnostic_evidence` handle compatibility when `entries` is empty).
  - Measured `tools/list` wire overhead: `instructions=466` B, `descriptions=701` B (`1,167` chars combined `< 1,800`), `schemas=4,225` B, total `5,392` B.
- **Phase 4 — Marginal-Utility Evidence Planner & Conditional Outline (`58ebc7d` + Stage 8 ladder fix):**
  - Added `plan_evidence_bundle` (`src/ontograph/context_packing/planner.py`) scoring `marginal_utility / max(incremental_bytes, 160)` so cross-file contract ends outrank redundant same-file spans, expanding `pack_bug_localization` to support up to 3 high-value files and ensuring full unclipped primary excerpts are tried before tighter multi-file caps.
  - Added `build_conditional_outline` (`2–6` unseen high-value symbols capped at `<=10%` of balanced budget = `480` B, omitted completely when Call 1 is already complete on simple/small repos).

---

## 5. Gate 5 — Multi-Hop Graph Evidence Ablation (`A/B/C/D`, 30 Samples)

Implemented `src/ontograph/context_packing/graph_evidence.py` behind an internal `GraphEvidenceMode` switch (`one_hop`, `typed_bfs`, `local_ppr`, `none`) bounded to `<=2` hops, `<=16` neighbors/seed, `<=128` nodes, and `<=512` edges. Verified `run_local_ppr` (`d=0.75`, max `12` iterations, L1 `<1e-5`, mass conservation) against the exact 5-node analytical fixture (`shared=0.2075` vs `a=b=0.10375`; removing `B->shared` flips to `b=0.2075` vs `shared=0.10375`; hub-damping verified on logger fan-in).

| Benchmark | `one_hop` p50 / p95 (edges) | `typed_bfs` p50 / p95 (edges) | `local_ppr` p50 / p95 (edges) | `none` p50 / p95 | Qualitative Finding |
|---|---|---|---|---|---|
| `django_tx` (5.7K) | `0.98 / 2.02` ms (`2`) | **`12.16 / 22.64` ms (`8`)** | `12.52 / 15.82` ms (`8`) | `0.00 / 0.00` ms | `typed_bfs` surfaced 2-hop `BaseDatabaseWrapper.get_rollback`/`set_rollback`; `local_ppr` promoted utility hubs (`get_connection`, `django/utils/deprecation.py`) |
| `nexus_coupon` (170K) | `0.32 / 0.58` ms (`2`) | **`0.49 / 0.75` ms (`4`)** | `0.67 / 0.97` ms (`4`) | `0.00 / 0.00` ms | `typed_bfs` surfaced 2-hop `route.ts:POST` contract link cleanly |
| `nexus_stock` (170K) | `0.30 / 0.51` ms (`2`) | **`0.30 / 0.38` ms (`2`)** | `0.46 / 0.70` ms (`2`) | `0.00 / 0.00` ms | Identical edges; `typed_bfs` faster |
| `aegis_tags` (165K) | `0.15 / 0.33` ms (`0`) | **`0.18 / 0.27` ms (`0`)** | `0.30 / 0.48` ms (`0`) | `0.00 / 0.00` ms | Zero overhead on isolated file |

**Gate 5 Decision:** **SHIP `typed_bfs` as default** (within `<25ms` warm p95 ceiling and improves 2-hop evidence quality); **KEEP `local_ppr` DISABLED behind internal switch** because it did not beat `typed_bfs` on relevance.

---

## 6. Gate 6 — CPU & IO Bottleneck Microbenchmarks (30 Samples Each)

Targeted three verified hot paths (`src/ontograph/retrieval/lexical.py`, `src/ontograph/graph/traversal.py`):
1. Indexed exact + progressive suffix SQL probes (`SEARCH files USING INDEX`) in `resolve_exact_anchors` before falling back to lazy full scans.
2. Two-step FTS shortlist (rank lightweight `fts_docs` IDs first, batch-fetch bodies only for top candidates) in `run_fts_bm25`.
3. Vectorized mmap NumPy edge-type filtering + `lexsort` top-k slice in `neighbors_for_node` on high-degree hubs (`total_scan > max(64, limit * 2)`), preserving bit-identical tie-breaking parity.

| Operation | Repository | Before p50 / p95 (ms) | After p50 / p95 (ms) | p50 Speedup |
|---|---|---:|---:|---:|
| `resolve_exact_anchors` | Nexus (`170,000` files) | `653.59 / 743.72` | **`0.06 / 0.19`** | **`10,893.2x`** |
| `neighbors_for_node` (hub `deg=170,000`) | Nexus (`170,000` files) | `614.91 / 707.04` | **`7.06 / 8.49`** | **`87.1x`** |
| `resolve_exact_anchors` | Django (`5,688` files) | `12.81 / 17.80` | **`0.25 / 0.48`** | **`51.2x`** |
| `neighbors_for_node` (hub `deg=5,688`) | Django (`5,688` files) | `19.41 / 26.98` | **`0.31 / 0.54`** | **`62.6x`** |
| `run_fts_bm25` (no test/doc) | Django (`5,688` files) | `86.59 / 88.84` | **`31.22 / 54.95`** | **`2.77x`** |
| `run_fts_bm25` (no test/doc) | Nexus (`170,000` files) | `0.55 / 0.66` | `0.61 / 1.02` | `0.90x` (sub-ms noise) |

---

## 7. Phase 7 — Polyglot Coverage & `universal_tags` Audit

- **Titan (`165,000` files) Verified Inventory:** `27,500` `PARSED` (`16.67%`), `137,499` `SKIPPED` unsupported (`83.33%`: C++, Java, PHP, Rust, Go, plus 6 text/md files), `0` `EXCLUDED`, `0` `FAILED`.
- **Parity & Overhead Audit of `1ba7ad6` (`universal_tags.py`) on 7-file Polyglot Fixture (Java w/ nested class + overload + Unicode syntax error, Go, Rust, PHP, C++):**
  - **Lexical fallback only (`ONTOGRAPH_DISABLE_UNIVERSAL_TAGS=1`):** `42.53ms` cold, `0` symbols, `7` structural edges, `inc_sym_parity=True`, `inc_edge_count_parity=True`.
  - **With `universal_tags` enabled (`1ba7ad6`):** `409.26ms` cold, **`24` symbols** (`java=9`, `go=5`, `rust=4`, `cpp=3`, `php=3`; broken Java file honestly marked `PARTIAL`), `32` edges, `inc_sym_parity=True`, `inc_edge_count_parity=True`, unresolved refs accurately partitioned (`EXTERNAL=4`, `LEXICAL_SCOPE=1`) without fabricating resolved edges.
  - All `9` `tests/phase06/test_u1_universal_tags.py` tests pass cleanly alongside Phase 5E.3.

---

## 8. Per-Component Rollout Decisions

| Component | Decision | Rationale |
|---|---|---|
| Phase 1: `EvidenceSpan`, non-concatenated spans, post-pack accounting, atomic quotas, `family_id` isolation | **SHIP** | Fixes proven wire-level line attribution, false duplicate suppression, and pre-pack accounting defects with zero regressions |
| Phase 2: Behavioral declaration checks, local IDF, symptom/domain split, branch windowing, task selector | **SHIP** | Fixes 1-line false-trivial defect, fixes vague Express `res.send` ranking (#2 -> #1), and replaces raw lines 1–24 in `get_task_context` |
| Phase 3: 1-call `find_symbol`, `trace_dependencies` cycle/unres hygiene, ranged `expand_context`, clean `locate_bug` `cont` | **SHIP** | Cuts multi-hop tool churn on exact symbol and ranged expansion calls while preserving backwards compatibility (`cont[0]`) and low `tools/list` overhead (`5,392` B) |
| Phase 4: Marginal-utility bundle planner, 3-file contract packing, conditional compact outline | **SHIP** | Raises Nexus Coupon Call-1 fact delivery from `1/3` -> `3/3` and surfaces Django secondary facts in `outline` within `<=4,800` B |
| Phase 5: 2-hop `typed_bfs` supporting graph evidence | **SHIP** | Adds verified 2-hop rollback/contract links within `<25ms` p95 budget |
| Phase 5: `local_ppr` supporting graph ranker | **KEEP_DISABLED** | Retained behind internal `GraphEvidenceMode="local_ppr"` switch; did not outperform `typed_bfs` on Django |
| Phase 6: Indexed anchor probes, two-step FTS shortlist, vectorized top-k hub traversal | **SHIP** | `2.77x`–`10,893x` verified speedups on real 5.7K–170K indexes with exact parity |
| Phase 7: Pre-existing `1ba7ad6` `universal_tags` polyglot extractor | **AUDITED_SEPARATELY** | Already committed on `origin/phase5e3` (`1ba7ad6`); verified incremental parity and zero conflict with Phase 5E.3 |
| Stage-2 Live Agent A/B Validation | **PENDING_LIVE_RUNS** | Offline replay cannot prove reduced live LLM turns; execute Run Sheet (Section 10) before final merge decision |

---

## 9. Verification Commands, Integrity Checks, Skipped Tests & Limitations

### Verification Commands Executed (Final State)
- **Lint:** `.venv/bin/ruff check` -> `All checks passed!` (exit 0)
- **Strict Type Check:** `.venv/bin/mypy` -> `Success: no issues found` (exit 0)
- **Core + Phase 5A–5E.3 + Phase U1 Suite:** `.venv/bin/pytest -q -rs` -> **`299 passed, 10 skipped, 0 failed`** (includes `22` new Phase 5E.3 regression/fidelity/stdio/graph/perf tests across `tests/phase05/test_phase5e3_phase{1..6}_*.py` plus `9` `tests/phase06/test_u1_universal_tags.py` tests)
- **CPU ML Artifact Integrity & Live Ranker Verification (`.venv-ml`):**
  - `verify_lightgbm_bundle` + `verify_compact_gnn_bundle`: **PASS** (SHA-256 + frozen schema intact)
  - Offline `compact_gnn` vs `light_c1` dev + reserved unseen evaluation executed in `.venv-ml`: **PASS** (`compact_gnn` active on all `auto` calls, zero validation or fidelity errors)
- **Frozen Phase 3 Immutability:** `git diff main -- reports/phase03 docs/contracts/phase03* artifacts/ | wc -c` -> **`0`** bytes
- **Code Comment Compliance (Phase 5E.3 `src/` diffs):** verified **0 added code comments**
- **Sanitization Check (`reports/phase05/phase05e3_delivery_efficiency_*`):** verified **0 absolute local paths, 0 secrets, 0 raw session dumps**

### Skipped Tests (Honest Record)
- **`10` ML unit tests skipped** in `.venv/bin/pytest`: the base `.venv` is intentionally zero-ML (no `torch`/`lightgbm`), and `.venv-ml` does not have `pytest` installed as a runtime dependency. ML artifact SHA-256 verification and end-to-end `compact_gnn` inference were executed directly in `.venv-ml`, while `pytest`-based ML unit tests require either installing `pytest` into an isolated dev ML venv or running them in CI's ML matrix job.

### Remaining Limitations
1. **Offline vs Live Boundary:** Offline replay verifies deterministic Call-1 evidence completeness, wire budgets, source fidelity, and server latency, **not** whether an LLM agent actually issues fewer turns or lower cumulative tokens. Live A/B trials are mandatory before claiming end-to-end token savings.
2. **Lexical Overlap on Nonexistent-Feature Queries:** Queries that mix nonexistent symbols with common repository vocabulary (`unseen_django_insufficient_evidence`: `flush`, `buffer`, `frame`) return matched files (`status=OK`) rather than `NO_MATCH`. Only absent-vocabulary queries (`syn_absent_impl`) trigger `NO_MATCH`.
3. **Stale Warm Index Compatibility:** Repositories indexed before `+members2` JS extraction (such as Express warm cache `bff743a32f546dcf`) require one incremental/full resync to materialize `res.send` member symbols.

### Rollback Procedure
- **Full rollback to `main` (`db4c587`):** `git checkout main` (non-destructive; `main` is untouched and unmerged).
- **Per-phase revert on `phase5e3`:** `git revert <commit_sha>` against any isolated Phase 5E.3 commit (`2ad5a04`, `f136601`, `de8ae0c`, `58ebc7d`, `afef23f`, `769fe0a`, or the Phase 8 commit).
- **Graph evidence fallback without reverting code:** set `GraphEvidenceMode` to `"one_hop"` or `"none"` in `src/ontograph/mcp/handlers.py` (default is `"typed_bfs"`; `"local_ppr"` is already off by default).

---

## 10. Verified Manual Live A/B Run Sheet (Stage-2 Confirmation)

Because recursive interactive OpenCode spawning is prohibited and paid/provider trials require explicit user execution, run the following counterbalanced manual protocol to validate Stage-2 live token & latency targets.

### Predeclared Rollout Targets (Confirmation Suite)
- **Median cumulative input tokens vs native:** `>= 20%` reduction
- **Fresh input tokens vs native:** `>= 15%` reduction
- **Wall time to first-idle correct answer vs native:** `>= 15%` reduction
- **Diagnostic quality:** equal or improved blind rubric score with **zero** new critical false diagnoses

### Four Arms (Match Model, Reasoning Settings, Repo Revision, Warm Index & Prompt Exactly)
1. **Arm N (`native`):** OntoGraph MCP disabled in client config; verify `0` MCP calls in exported trace.
2. **Arm B (`db4c587` assisted):** Checkout `db4c587` (or isolated worktree), run warm `.venv-ml` stdio server (`--bug-mode auto --budget balanced`).
3. **Arm E (`phase5e3` `auto` / `compact_gnn`):** Checkout `phase5e3`, run warm `.venv-ml` stdio server (`--bug-mode auto --budget balanced`).
4. **Arm C (`phase5e3` `light_c1` control):** Checkout `phase5e3`, run warm `.venv-ml` stdio server (`--bug-mode light --budget balanced`) to isolate GNN vs evidence-planner contribution.

### Execution Protocol (Per Task, Counterbalanced Order, Fresh Sessions, Serially)
1. **Confirm active revision & warm index** before each arm (never edit `~/.config/opencode/opencode.jsonc` blindly):
   ```bash
   git rev-parse --short HEAD
   <VENV_ML>/bin/ontograph status --workspace <TARGET_REPO> --json
   ```
   Verify `freshness == "verified"` and `state == "READY"` (for Express, run `ontograph sync --workspace <TARGET_REPO>` once if pre-`+members2` cache).
2. **Run 5 paired trials per pilot task** (`django_no_exc`, `express_binary_vague`, `nexus_coupon`, `titan_routing`) plus **confirmation unseen tasks** (`unseen_django_signals_weakref`, `unseen_express_etag_fresh`, `unseen_django_insufficient_evidence`, and one fresh non-Python/non-JS repo task) in randomized/counterbalanced arm order (`N -> E -> B -> C`, rotating each repeat).
3. **Use the exact identical symptom prompt** across all four arms (do not forbid native `read`/`grep` verification; record non-use of MCP honestly under assigned-arm reporting). Stop each run at the exact **first-idle** cutoff when the assistant finishes its final answer; retain failed, empty, and slow runs and note any provider throttling.
4. **Export each session** via OpenCode's session export to an external sanitized results directory (outside `<TARGET_REPO>` and outside the OntoGraph repo) and extract per-run fields without double-counting cached input:
   - `assistant_turns`, `native_calls` by tool (`read`, `grep`, `glob`, `shell`), `execute_wrappers`, actual completed + attempted `ontograph.*` ops by tool, validation failures, retries, duplicate ranges, wire bytes, time to first useful span, time to sufficient evidence, post-evidence turns, wall time, `fresh_input`, `cache_read`, `cache_write`, `total_input` (verify whether provider's `total_input` already includes `cache_read`), `output_tokens`, `reasoning_tokens`.
5. **Grade blindly** against the pre-registered required facts, allowed alternatives, and unsupported conclusions in `phase0_protocol.json`, reporting per-run values, medians, means, paired differences, and per-task tables without pooling unrelated tasks.
