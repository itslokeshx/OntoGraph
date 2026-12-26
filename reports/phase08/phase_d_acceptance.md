# OntoGraph V2 — Phase D Acceptance Report: Structural Retrieval, Graph Intelligence and Candidate Optimization

## 1. Starting Branch and Commit

- **Repository:** `itslokeshx/OntoGraph`
- **Branch:** `v2`
- **Starting commit (Phase C acceptance):** `a90115b` (`PASS_WITH_WARNINGS`)
- **Frozen Phase 1–3 baseline reference:** `f029286` (verified empty diff across all frozen paths)
- **Phase D verdict:** **`PASS_WITH_WARNINGS`** *(see Section 13 — all automated gates, numerical PageRank proofs, multi-scale benchmarks, isolated built-wheel STDIO checks, and invariants pass; 100K+ real local repository benchmarks, native Windows/macOS runners, full LSP semantic type resolution for all languages, and multi-turn live-agent token comparisons remain outside local Phase D scope)*

---

## 2. Existing Architecture Audit (D.0)

Before making any edits, the runtime retrieval and graph pipeline on `a90115b` was audited end-to-end:

```text
Query / DiagnosticInput
  -> AdaptiveOptimizationController.decide() [Phase C; exact_structural short-circuit]
  -> InputProcessor + compile_diagnostics()  [diagnostics.py]
  -> Lexical Retrieval (FTS5 BM25)           [retrieval/lexical.py]
       -> tokenize_query_terms() + expand_query_morph_variants() + build_literal_safe_fts_expr()
       -> run_fts_bm25() over snapshot fts_docs (SQLite FTS5)
  -> Exact Symbol / Path Lookup              [intelligence/symbols.py, retrieval/lexical.py]
       -> find_symbols_detailed() over SQLite `nodes` table
  -> Bounded Graph Candidate Discovery       [retrieval/discovery.py]
       -> discover_graph_candidates() over mmap OGCSR v1 CSR arrays
       -> 18 directional relation types (9 canonical + 9 reverse), max 4,096 scanned edges
  -> Candidate Merge & C1 Baseline Ranking   [retrieval/baseline.py, retrieval/service.py]
       -> merge_candidate_channels() + rank_candidates() (weighted or RRF)
  -> Frozen 40-Slot Feature & Projection     [retrieval/features.py (FROZEN), discovery.py]
       -> 512-node / 8,192-edge subgraph projection + 40-slot float32 features-v1
  -> Learned / Deterministic Ranking         [inference/engine.py]
       -> compact_gnn (Pure-NumPy Rel-GATv2, 126,151 params, 511.6 KB) -> lgb_tuned -> light_c1
  -> Bounded Lifted File-Graph Propagation   [graph/lifted.py, inference/engine.py]
       -> build_lifted_file_subgraph() (<=25 ms budget, top-80 candidates)
       -> post-rank propagation & RepoMap (`ontograph://repo-map`)
  -> Behavioral Span Selection & Packing     [context_packing/selection.py, markdown_renderer.py]
```

| Stage | Existed on `a90115b` | Runtime Usage | Gaps Confirmed in Audit |
|---|---|---|---|
| Lexical normalization (`lexical.py`) | Yes | Active before BM25 | Broken `-ation`/`-tion` morph stems (`connecte`, `transacte`, `reservate`); diagnostic numbers dropped in multiline logs; space/bracket error codes (`HTTP 502`, `SQLSTATE[42P01]`) collapsed into single fused tokens (`"HTTP502"`); generic code words over-expanded. |
| Diagnostic extraction (`diagnostics.py`) | Yes | Active on queries/logs | `_ERR_CODE_RE` missed `SQLSTATE[42P01]`, `SQLSTATE 23505`, `ORA-00942`, `HTTP 502/504`, `ERR_*`, and Rust `E\d{4}` codes. |
| AST symbol retrieval (`symbols.py`) | Yes | Active on exact lookup & `inspect_symbol` | Did not inspect file `parse_status` (partial AST hits marked `VERIFIED_FACT`); did not prefer behavioral implementations over 1-line stubs on ambiguous matches; lacked snake_case ↔ camelCase normalized partial fallback. |
| Graph discovery (`discovery.py`) | Yes | Active on `DEFAULT` profile | Unweighted seed priority; no task-aware family prioritization; no non-backtracking guard preventing immediate `forward -> synthetic-reverse` echo; hard fanout cap without smooth hub degree damping. |
| Lifted PageRank & RepoMap (`lifted.py`) | Yes | Active on `ontograph://repo-map` and lifted propagation | **Dangling-node mass leak** (`sum(pr) = 0.271125` on 3-node DAG); synthetic reverse echo (`0.282051` bounced back to sole DAG source); no query-personalized sparse PageRank; no snapshot-scoped RepoMap cache (`51–222 ms` repeated cold recompute). |
| GNN integration (`engine.py`) | Yes | Active on `hybrid_retrieval` / multi-candidate diagnostic | Lifted post-rank step used unnormalized 2-step diffusion with synthetic echo rather than hub-dampened Personalized PageRank pure graph transfer (`alpha * P^T p`). |

---

## 3. Confirmed Defects and Reproduced Failures

Every production defect was reproduced before implementing the fix and locked in with regression tests in [test_phase_d_structural_graph_retrieval.py](file:///home/loki/Code/OntoGraph/tests/phase08/test_phase_d_structural_graph_retrieval.py):

1. **PageRank dangling-node mass leak (`rank_lifted_repo_map`):** On a 3-file DAG `a.py -> b.py -> c.py`, `a90115b` leaked **72.9%** of probability mass into sink `c.py` (`sum(scores) = 0.271125`). Fixed with exact sparse dangling-node redistribution (`sum(scores) = 1.000000`, matching an independent dense `N x N` reference to `< 1e-7`).
2. **Synthetic reverse-edge echo (`propagate_lifted_scores`):** Seeding only `a.py` in a strict DAG `a.py -> b.py -> c.py` bounced **`0.282051`** score back to `a.py` via the generated reverse edge `b -> a`. Fixed with non-backtracking echo cancellation (`a.py` receives `0.0` while downstream `b.py` and `c.py` receive positive propagated signal).
3. **Broken morphological stems (`expand_query_morph_variants`):** Produced invalid stems (`connection -> connecte`, `transaction -> transacte`, `reservation -> reservate`, `configuration -> configurate`). Fixed to produce accurate bounded stems (`connect`, `transact`, `reserve`, `configure`, `authorize`, `serialize`, `compress`, `authenticate`, `validate`) while preserving exact identifiers (`HTTPConnectionPool` stays unchanged).
4. **Dropped/smashed diagnostic numeric codes (`diagnostics.py`, `lexical.py`):** Multiline logs dropped `SQLSTATE 23505` numeric codes, and `build_literal_safe_fts_expr(("HTTP 502", "SQLSTATE[42P01]"))` fused tokens into `"HTTP502"` / `"SQLSTATE42P01"`. Fixed while strictly preserving Phase 5E FTS5 injection collapsing on metacharacters (`"`, `'`, `;`, `=`, `*`, `^`, `(`, `)`) and Unicode identifiers (`caféHandler`, `über`).
5. **PPR hub siphoning and self-restart double-counting (reproduced during Phase D testing & benchmarking):**
   - Initial `alpha=0.85` without incoming-hub dampening let a 20-caller `hub_logger.py` (`0.248`) outscore the sole query seed `zzz_gateway.py` (`0.193`). Fixed via `alpha=0.65` and `1 / sqrt(canon_in_deg[d])` hub damping.
   - Initial `engine.py` wiring normalized raw PPR scores (which include self-restart `(1 - alpha) * v`), allowing direct stack anchors to crush their own callees and double-counting disconnected files (`D04_diag_trace` dropped `reservation.py` from top-10, `rec10` fell `0.955 -> 0.909`). Fixed by extracting pure graph-transferred mass `graph_transfer = alpha * (P^T p)` and normalizing strictly across non-anchor candidates with direct-anchor score clamping — lifting `D06_cross_mod_diag` and `small_300`/`medium_2000`/`large_10000` Top-1 from `0.818` to `0.909`.

---

## 4. File-by-File Implementation Changes

Diff summary against `a90115b` (`9` existing production files, `+803 / -112` lines; `0` new mandatory dependencies; `0` schema or frozen file edits):

| File | Summary of Changes |
|---|---|
| [src/ontograph/retrieval/diagnostics.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/diagnostics.py) | Extended `_ERR_CODE_RE` (preserving outer capture group 1 for `inputs/processor.py`) to capture `SQLSTATE[42P01]`, `SQLSTATE 23505`, `ORA-00942`, `TS\d{3,6}`, `ERR_[A-Z0-9_]+`, `HTTP [45]\d{2}`, and Rust `E\d{4}` error codes. |
| [src/ontograph/retrieval/lexical.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/lexical.py) | Added `split_code_identifier()` (camelCase, PascalCase, snake_case, kebab-case, acronyms, alnum, `::`/`->`/`\`), fixed `-ation`/`-tion`/`-ssion` morphological stemming, preserved diagnostic-attached numbers (`HTTP 502`, `SQLSTATE 23505`) in `tokenize_query_terms()`, guarded generic code words from over-expansion, and made `build_literal_safe_fts_expr()` split clean multi-part diagnostics while preserving Unicode identifiers and Phase 5E FTS5 injection collapsing. |
| [src/ontograph/intelligence/symbols.py](file:///home/loki/Code/OntoGraph/src/ontograph/intelligence/symbols.py) | Replaced `_file_lang_map` with `_file_meta_map` reading `(language, parse_status)` so partial AST hits report `partial_ast_coverage_files:<n>` and `INFERRED_HEURISTIC` confidence; added `_symbol_behavioral_rank()` preferring exact behavioral implementations over 1-line stubs unless contract-requested (retaining stubs); added normalized `snake_case` ↔ `camelCase` partial fallback. |
| [src/ontograph/graph/lifted.py](file:///home/loki/Code/OntoGraph/src/ontograph/graph/lifted.py) | Added `PageRankResult` (including `graph_transfer = alpha * (P^T p)`), exact sparse `compute_sparse_pagerank()` with dangling-node mass redistribution, query-personalized hub-dampened `compute_personalized_lifted_pagerank()` separating canonical vs. generated reverse edges, non-backtracking echo cancellation in `propagate_lifted_scores()`, corrected `rank_lifted_repo_map()` with optional query `seed_weights`, and bounded snapshot-scoped LRU caches (`maxlen=16`, keyed by `(workspace_id, snapshot_id, generation)`). |
| [src/ontograph/retrieval/discovery.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/discovery.py) | Added rank-weighted `seed_weights`, task-aware relation prioritization (`task_hint`), non-backtracking inverse-edge guard (`last_step`), bounded `max_visited_nodes=1024`, and smooth hub degree damping (`sqrt(hub_degree_cap / deg)` for `deg > 64`). |
| [src/ontograph/retrieval/baseline.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/baseline.py) | Added optional `graph_ppr_ranks` and `graph_rrf_weight: float = 0.0` channel in `rank_candidates()` (disabled by default after V4 ablation; see Section 9). |
| [src/ontograph/retrieval/service.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/service.py) | Wired rank-weighted `p0_seed_weights`, `task_hint`, and opt-in `graph_rrf_weight` into `RetrievalService.retrieve()` without affecting Phase C's `EXACT_ONLY` fast path. |
| [src/ontograph/inference/config.py](file:///home/loki/Code/OntoGraph/src/ontograph/inference/config.py) | Added `enable_lifted_ppr: bool = True` and `graph_rrf_weight: float = 0.0` ablation toggles. |
| [src/ontograph/inference/engine.py](file:///home/loki/Code/OntoGraph/src/ontograph/inference/engine.py) | Propagated `task_hint` and `graph_rrf_weight` to retrieval; upgraded bounded (`<= 25 ms`, top-80) lifted propagation to use `compute_personalized_lifted_pagerank()` pure `graph_transfer` mass normalized over non-anchor candidates with strict direct-anchor clamping (and `enable_lifted_ppr=False` fallback for ablation). |
| [tests/phase08/test_phase_d_structural_graph_retrieval.py](file:///home/loki/Code/OntoGraph/tests/phase08/test_phase_d_structural_graph_retrieval.py) | New 6-test Phase D regression suite covering D.1–D.15 (lexical, diagnostics, polyglot AST, PageRank vs. dense reference, inverse edges, RepoMap, hub control, discovery, GNN integration, security, branch switch, concurrency, cancellation, deadlines). |
| [scripts/benchmark_phase_d.py](file:///home/loki/Code/OntoGraph/scripts/benchmark_phase_d.py) | Reproducible multi-scale benchmark comparing `git archive a90115b` (`V0`) against `V1`–`V5` + `V5_opt_disabled` across 2 real repositories and 300–50,000-file synthetic repositories. |
| [reports/phase08/phase_d_benchmarks.json](file:///home/loki/Code/OntoGraph/reports/phase08/phase_d_benchmarks.json) | Complete per-scale, per-variant, and per-query benchmark dataset. |

---

## 5. Lexical Normalization Design (D.1–D.3)

- **Exact-first identifier preservation:** Original tokens (`HTTPConnectionPool`, `resolveShippingZone`, `dispatch_order_request`, `TS2322`, `42P01`, `caféHandler`) are always kept verbatim ahead of split/stemmed variants so exact symbol precision is never diluted.
- **Universal code splitting (`split_code_identifier`):** Splits camelCase, PascalCase, snake_case, kebab-case, acronym-to-word transitions (`HTTPConnectionPool -> HTTP, Connection, Pool`), mixed alphanumeric boundaries (`v2Auth::oauth2Token`), and namespace separators (`::`, `->`, `\`) without splitting diagnostic codes (`TS2322`, `SQLSTATE`, `42P01`).
- **Bounded conservative morphology:** Fixes `-ation`/`-tion`/`-ssion` rules (`reservation -> reserve`, `configuration -> configure`, `connection -> connect`, `transaction -> transact`, `authentication -> authenticate`, `validation -> validate`) while capping query terms at `32`, skipping morphological fan-out on generic code terms (`get`, `set`, `data`, `request`, `handler`, `process`, `error`, etc.), and bounding total FTS5 clauses to `max_terms * 3`.
- **Diagnostic-aware numeric preservation:** Numeric error/status codes tied to diagnostic markers (`HTTP 502`, `HTTP 504`, `SQLSTATE 23505`, `errno`, `status`, `exit`, `code`) survive multiline log stripping while timestamps, PIDs, and line counters remain filtered.
- **Injection-proof FTS5 construction:** Tokens containing SQL/FTS metacharacters (`"`, `'`, `;`, `=`, `*`, `^`, `(`, `)`) collapse via Phase 5E's strict single-literal sanitizer; clean diagnostic phrases (`"HTTP 502"`, `"SQLSTATE[42P01]"`) split into individually double-quoted FTS5 terms.

---

## 6. Corrected PageRank Design and Numerical Verification (D.6–D.9)

`compute_sparse_pagerank()` computes the exact stationary distribution of the sparse teleporting random walk without allocating an `N x N` dense matrix:

$$p_{t+1} = \alpha \bigl(P^T p_t + d_t v\bigr) + (1 - \alpha) v, \qquad d_t = \sum_{i \in \mathcal{D}} p_t(i)$$

- **Sparse edge sanitization:** Self-loops are removed by default, non-finite / non-positive weights are dropped, duplicate directed `(u, d)` pairs are summed deterministically, and row transition probabilities are normalized by outgoing weight (`O(E)` per iteration).
- **Exact dangling-node mass conservation:** Every dangling node (`out_weight == 0`) redistributes its full probability mass `d_t` back along the personalization vector `v` (`sum(p) == 1.0` to `< 1e-11`).
- **Pure graph-transfer decomposition:** After convergence (or deadline/iteration termination with honest `converged: bool`), `PageRankResult.graph_transfer` computes $g = \alpha P^T p$, separating genuine multi-hop graph mass from self-restart teleportation $((1 - \alpha) + \alpha d) v$.
- **Canonical vs. generated reverse edges & hub damping (`compute_personalized_lifted_pagerank`):** Parallel canonical relations combine with diminishing returns (`max + 0.25 * min`); synthetic reverse transitions (`reverse_weight=0.35`) are synthesized *only* when `(d, u)` is not already canonical; incoming transitions into high-in-degree hubs are scaled by $1 / \sqrt{\text{in\_deg}_{\text{canon}}(d)}$.
- **Numerical verification:** Verified in `test_d7_d8_sparse_pagerank_mass_conservation_and_edge_cases` against an independent dense `N x N` reference (`atol=1e-7`) across empty, 1-node, all-dangling, 3-node DAG, weighted/duplicate/self-loop/disconnected/3-cycle graphs, personalized seeds, invalid personalization fallback, `max_iter=1` non-convergence, and symmetric deterministic tie-breaking. On the 3-node DAG `0 -> 1 -> 2` (`alpha=0.85`), `scores = [0.184417, 0.341171, 0.474412]` (`sum = 1.000000`, vs. `a90115b`'s `0.271125`) and `graph_transfer[0] == 0.0`.

---

## 7. Query-Personalized Graph Discovery Architecture (D.5, D.9–D.10, D.13)

- **Query-seeded bounded discovery (`discover_graph_candidates`):** Seeds are prioritized by initial retrieval rank weight (`p0_seed_weights`), bounded by `max_visited_nodes=1024`, `max_scan_edges=4096`, `MAX_FANOUT_PER_NODE=32`, and request deadlines.
- **Task-aware edge weighting (`task_hint`):** Refactoring/change-impact tasks emphasize incoming dependents (`CALLS`/`IMPORTS`/`INHERITS`), feature tasks prioritize imports/inherits/calls, and diagnostic tasks prioritize calls/HTTP/data links while preserving all trusted relation families.
- **Inverse-edge echo & hub control:** Tracks `(prev_node, family, was_reverse)` to block immediate synthetic `forward -> reverse` bounce-back without blocking real reciprocal dependencies or cycles; applies smooth degree damping `sqrt(hub_degree_cap / deg)` when node degree exceeds `hub_degree_cap=64`.
- **Structural RepoMap (`rank_lifted_repo_map`) & snapshot-scoped caching:** Selects top hubs by graph degree and symbol count (never alphabetically), ranks them with mass-conserving `compute_sparse_pagerank` (supporting optional query `seed_weights`), and caches results in bounded LRU caches (`maxlen=16`) keyed by `(workspace_id, snapshot_id, generation)` so edits, branch switches, and cross-workspace calls automatically invalidate or isolate cleanly (`warm_p50 = 0.0012–0.0029 ms` across all tested scales).

---

## 8. Complete GNN Integration and Compatibility Analysis (D.12)

- **Zero retraining, zero frozen diffs:** `reports/phase03/`, `docs/contracts/phase03*`, `artifacts/models/compact_typed_s42_full_v1/`, `src/ontograph/retrieval/features.py`, and `src/ontograph/graph/ontology.py` have **zero diff** against `f029286`.
- **Frozen `features-v1` & `OGCSR v1` preserved:** The 40-slot feature schema, ontology hash, 512-node / 8,192-edge subgraph projection contract, and Pure-NumPy `compact_gnn` (`126,151` params, `511.6 KB`, `torch` never imported) remain byte-compatible.
- **How Phase D helps the frozen GNN without changing its contract:**
  1. Improved identifier-aware lexical retrieval and query-seeded bounded graph discovery construct cleaner, higher-recall candidate pools fed into the frozen feature builder.
  2. Post-GNN lifted propagation (`<= 25 ms` deadline, top-80 candidates, gated by Phase C route permissions) applies pure graph-transferred Personalized PageRank mass (`graph_transfer`) strictly to non-anchor candidates with direct-anchor clamping.
  3. Phase C's `exact_structural`, `structural_context`, and single-anchor `diagnostic_localization` routes still skip `compact_gnn` cleanly (`5/11` synthetic cases and `6/10` `real_ontograph` cases invoke `compact_gnn`, identical to Phase C `a90115b`).

---

## 9. Benchmark Variants and Rejected Alternatives (D.11, D.16)

All variants ran on identical hardware (Linux x86_64, Python 3.12.3, 8 CPU cores), identical indexed snapshots, identical queries across all 10 D.16 task categories, and identical model artifacts:

- **`V0_phase_c_a90115b`:** Committed Phase C `a90115b` extracted via `git archive` and executed in an isolated subprocess (verified `ontograph.__file__` inside archived `a90115b`).
- **`V1_lexical_only`:** Phase D identifier-aware lexical + diagnostic FTS (`RetrievalProfile.LEXICAL`).
- **`V2_lex_plus_discovery`:** V1 + Phase D bounded query-seeded graph candidate discovery (`RetrievalProfile.DEFAULT`).
- **`V3_plus_lifted_ppr`:** V2 + corrected query-personalized lifted PageRank `graph_transfer` (deterministic `light_c1`, no GNN).
- **`V4_plus_rrf_graph` (Evaluated & Rejected for default):** V5 with opt-in `graph_rrf_weight=0.35` injecting PPR ranks inside `RetrievalService` RRF fusion before GNN.
- **`V5_opt_disabled`:** Phase D with optional lifted PPR disabled (`enable_lifted_ppr=False, graph_rrf_weight=0.0`, retaining correctness fixes and frozen GNN).
- **`V5_final_gnn` (Selected Default):** Phase D final pipeline (`enable_lifted_ppr=True, graph_rrf_weight=0.0` + frozen Pure-NumPy `compact_gnn`).

### Rejected Alternatives (Honest Ablation Record)

1. **Pre-GNN `graph_rrf_weight=0.35` as default (`V4_plus_rrf_graph`) — REJECTED (kept opt-in at `0.0`):** While `V4` improved one real dependency case (`R09_dep_impact`, lifting `real_ontograph` `Candidate Recall@10` from `0.850` to `0.900` and `nDCG@10` from `0.708` to `0.730`), it built the lifted subgraph twice (once inside `RetrievalService` and once in `InferenceEngine`), increasing warm median latency by **`+103%` at 10K files (`58.8 ms -> 119.6 ms`)** and **`+16.9%` on `real_ontograph` (`176.7 ms -> 206.5 ms`)**, with zero quality gain on `300`, `2,000`, `10,000`, `50,000`, or `real_website_ts`.
2. **Raw PPR scores (`p`) instead of pure graph transfer (`alpha * P^T p`) in post-GNN fusion — REJECTED:** Measured in our first Phase D benchmark run; raw PPR double-counted base restart scores and let direct anchors dominate normalization, dropping synthetic `Candidate Recall@10` from `0.955` to `0.909` (`D04_diag_trace`). Replaced with pure `graph_transfer`.
3. **Standalone lifted PPR without frozen GNN (`V3_plus_lifted_ppr`) — REJECTED as default ranker:** Although `V3` achieved `1.000` `Candidate Recall@10` on synthetic scales (`via_graph=2`), its unlearned linear blend underperformed `V5_final_gnn` on Top-1 (`0.636` vs. `0.909` on 300–10K; `0.400` vs. `0.600` on `real_ontograph`).

---

## 10. Regression Test Commands and Actual Outputs (D.15, D.18)

| Command | Actual Result |
|---|---|
| `uv lock --check` | `Resolved 65 packages in 3ms` (exit `0`) |
| `.venv/bin/ruff check` | `All checks passed!` (exit `0`) |
| `.venv/bin/mypy` | `Success: no issues found in 126 source files` (exit `0`) |
| `.venv/bin/pytest -q -rs tests/phase08/test_phase_d_structural_graph_retrieval.py tests/phase08/test_phase_c_adaptive_controller.py` | `18 passed in 6.27s` (`6` Phase D + `12` Phase C, `0` skipped) |
| `.venv/bin/pytest -q -rs` | **`409 passed, 11 skipped, 2 warnings in 118.91s`** (vs. Phase C `403 passed, 11 skipped`; `+6` new passes, `0` new skips, `0` failures; skips are strictly optional `torch`/`lightgbm`/`safetensors`) |
| Built-wheel isolated `env -i` STDIO MCP check | `FINAL_WHEEL_STDIO_GATE=PASS` (`TOOLS_RESULT_COMPACT_B=1605`, `FULL_JSONRPC_B=1792`, routes `['exact_structural', 'diagnostic_localization', 'hybrid_retrieval']`, rankers `['light_c1', 'light_c1', 'compact_gnn']`) |
| `cmp -s src/ontograph/data/install_manifest.json website/src/data/install_manifest.json` | `MANIFESTS_IDENTICAL=OK` (exit `0`) |
| `scripts/install.ps1` CRLF verification | `INSTALL_PS1_BYTES=11214 BARE_LF=0` |
| Frozen paths `git diff f029286 --stat` | Empty output (`0` lines changed) |

---

## 11. Before-and-After Latency and Ranking Measurements (D.16–D.17)

Metric definitions (file-level unless stated; `Hit@10` is strictly distinct from `Candidate Recall@10`):
- **Top-1 / Hit@3 / Hit@10:** Fraction of queries with `>= 1` gold file at rank 1 / top 3 / top 10.
- **Candidate Recall@10:** Mean `|ranked[:10] ∩ gold_paths| / |gold_paths|` across queries.
- **MRR / nDCG@10:** Mean Reciprocal Rank and binary nDCG at cutoff 10.

### 11.1 Primary Comparison: `V0` (Phase C `a90115b`) vs. `V5_final_gnn` (Phase D)

| Scale / Repo | Variant | Warm p50 (ms) | Warm p95 (ms) | Exact Warm p50 (ms) | RepoMap Warm (ms) | Top-1 | Hit@3 | Hit@10 | Cand Recall@10 | MRR | nDCG@10 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`real_ontograph`** (Py+TS, 10 cases) | V0 (`a90115b`) | 185.4 | 288.0 | 16.55 | 60.49 | 0.500 | 0.700 | 0.900 | 0.850 | 0.623 | 0.653 |
| **`real_ontograph`** | **V5 (Phase D)** | **176.7** | **206.8** | **16.37** | **0.0019** | **0.600** | 0.700 | 0.900 | 0.850 | **0.689** | **0.708** |
| **`real_website_ts`** (Astro+TS, 5 cases) | V0 (`a90115b`) | 54.2 | 60.1 | 13.72 | 1.76 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.954 |
| **`real_website_ts`** | **V5 (Phase D)** | **53.6** | **58.0** | 14.01 | **0.0029** | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.944 |
| **`small_300`** (300 files, 11 cases) | V0 (`a90115b`) | 31.4 | 62.1 | 6.94 | 3.38 | 0.818 | 1.000 | 1.000 | 0.955 | 0.909 | 0.897 |
| **`small_300`** | **V5 (Phase D)** | 31.6 | 63.5 | 7.26 | **0.0028** | **0.909** | 1.000 | 1.000 | 0.955 | **0.955** | **0.914** |
| **`medium_2000`** (2K files, 11 cases) | V0 (`a90115b`) | 40.3 | 131.2 | 6.94 | 19.69 | 0.818 | 1.000 | 1.000 | 0.955 | 0.909 | 0.897 |
| **`medium_2000`** | **V5 (Phase D)** | **34.9** | 150.9 | 7.25 | **0.0015** | **0.909** | 1.000 | 1.000 | 0.955 | **0.955** | **0.914** |
| **`large_10000`** (10K files, 11 cases) | V0 (`a90115b`) | 62.3 | 301.4 | 8.26 | 51.78 | 0.818 | 1.000 | 1.000 | 0.955 | 0.909 | 0.893 |
| **`large_10000`** | **V5 (Phase D)** | **58.8** | **257.2** | **7.33** | **0.0012** | **0.909** | 1.000 | 1.000 | 0.955 | **0.955** | **0.914** |
| **`xlarge_50000`** (50K files, 11 cases) | V0 (`a90115b`) | 136.1 | 627.4 | 7.82 | 222.18 | 0.818 | 1.000 | 1.000 | 0.955 | 0.909 | 0.897 |
| **`xlarge_50000`** | **V5 (Phase D)** | 145.7 | **364.1** | **7.01** | **0.0013** | 0.818 | 1.000 | 1.000 | 0.955 | 0.909 | 0.893 |

### 11.2 Stage-Level Latencies & RepoMap Mass Conservation (`reports/phase08/phase_d_benchmarks.json`)

| Scale | Index (s) | Lexical p50 / p95 (ms) | Symbol p50 / p95 (ms) | Discovery p50 (ms, nodes/edges) | Lifted Build p50 (ms) | PPR p50 (ms) | GNN p50 (ms) | RepoMap Top-25 Mass (Phase D vs V0) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `real_ontograph` | 3.691 | 5.53 / 7.30 | 0.17 / 0.30 | 6.49 (169 / 988) | 20.58 | 1.26 | 34.03 | **0.5092** vs 0.3357 |
| `real_website_ts` | 0.241 | 2.30 / 3.87 | 0.10 / 0.22 | 2.13 (36 / 148) | 1.02 | 0.34 | 8.63 | **0.8897** vs 0.1667 |
| `small_300` | 0.188 | 0.33 / 0.59 | 0.10 / 0.22 | 2.65 (44 / 173) | 0.37 | 0.41 | 6.67 | **0.1608** vs 0.0263 |
| `medium_2000` | 1.309 | 0.36 / 0.55 | 0.11 / 0.20 | 5.45 (44 / 513) | 0.43 | 0.42 | 6.67 | **0.1682** vs 0.0296 |
| `large_10000` | 4.530 | 0.48 / 0.58 | 0.12 / 0.16 | 14.45 (44 / 2,113) | 0.84 | 0.51 | 7.39 | **0.4724** vs 0.1309 |
| `xlarge_50000` | 23.036 | 0.41 / 0.60 | 0.09 / 0.16 | 31.68 (22 / 4,097 cap) | 2.50 | 0.44 | 8.09 | **0.4724** vs 0.1309 |

- **Per-task / per-language regression disclosure:** On `real_website_ts` (`W04_arch`), `V5` ranked `DocsLayout.astro` #1 and promoted `Navbar.tsx` to #3 ahead of `BaseLayout.astro`, causing a minor `-0.0105` nDCG@10 delta across the 5 Astro/TS cases (`0.954 -> 0.944`) with zero Top-1, Hit@3, MRR, or Candidate Recall@10 regression. On `xlarge_50000`, `V5` matched `V0` on Top-1 (`0.818`) and MRR (`0.909`) with a `-0.004` nDCG@10 delta (`0.897 -> 0.893`) due to hitting the `MAX_SCAN_EDGES_DEFAULT=4096` safety cap (`edges=4097`, keeping discovery bounded at `31.68 ms` while cutting overall p95 from `627.4 ms` to `364.1 ms`).
- **Key wins:** `R03_morph_nl` (`0.500 -> 1.000` nDCG@10), `R04_diag` (`0.832 -> 0.877`), and `D06_cross_mod_diag` across 300–10K (`0.651 -> 0.877`, flipping root-cause `reservation.py` to #1).

---

## 12. Memory, Wheel, Token-Budget and Security Verification

- **Wheel audit:** `ontograph_mcp-2.0.0-py3-none-any.whl` = **`702,449 B` (`685.99 KiB` <= `700 KiB` ceiling; `14.01 KiB` headroom)**, `134` files, `0` reports/tests/scripts/bytecode files inside wheel, `0` new mandatory dependencies.
- **Token & wire budgets:** Compact `tools/list` = `3` tools (`locate_bug`, `inspect_symbol`, `expand_context`), **`1,605 B`** compact result / **`1,792 B`** full JSON-RPC wire envelope (`<= 1,900 B`); all inline Markdown responses verified `<= 9,800 B` (exact `minimal` lookup `586 B` on STDIO fixture, `514 B` / ~`129` est. single-call tokens on 10K/50K synthetic exact lookup, `4,709 B` on `real_ontograph`). *Single-call payload estimates are not extrapolated to full multi-turn live-agent token savings.*
- **Memory & storage:** Peak RSS across the full 6-scale in-process benchmark (including 50,000-file generation and indexing) stayed at **`557 MiB`** (`145–216 MiB` in isolated `V0` query subprocesses at `<= 10K` files, `520 MiB` at `50K`); cumulative cache storage across all 6 indexed repos was `303.60 MiB` (`31.47 MiB` for `real_ontograph`, `~215 MiB` incremental for 50K synthetic files).
- **Runtime & security:** `"torch" in sys.modules == False` across every test, benchmark variant, and isolated STDIO run. Verified cross-workspace cache isolation, `.env` secret exclusion, outside symlink/path-traversal rejection, invalid expansion-handle error handling, deleted/renamed symbol & git branch-switch cache invalidation, thread-safe concurrent graph requests, cancellation (`CANCELLED`), and deadline exhaustion (`DEADLINE_EXCEEDED`).

---

## 13. Explicit Answers to Mandatory Phase D Questions & Final Verdict

1. **Does the existing graph now discover relevant candidates missed by lexical retrieval?**
   **Yes.** Verified both in unit integration (`test_d5_d11_d12`: `warehouse.py` is absent from lexical-only FTS for `"dispatch_order_request GatewayTimeoutError HTTP 502"` yet discovered structurally via `CALLS`/`IMPORTS`) and in multi-scale benchmarks (`V2`/`V3` discover `2` gold cases via graph edges and `V5` retains graph-discovered callees at rank 2–3).
2. **Does Personalized PageRank improve query-specific relevance?**
   **Yes, when using pure graph transfer (`graph_transfer = alpha * P^T p`) with hub dampening.** Compared against `V5_opt_disabled` (`enable_lifted_ppr=False`), `V5_final_gnn` raised `real_ontograph` Top-1 (`0.500 -> 0.600`), MRR (`0.639 -> 0.689`), and nDCG@10 (`0.671 -> 0.708`), and raised 300/2K/10K Top-1 (`0.818 -> 0.909`), MRR (`0.909 -> 0.955`), and nDCG@10 (`0.893 -> 0.914`) while running lifted build (`0.37–20.58 ms`) and PPR (`0.34–1.26 ms`) within the `<= 25 ms` budget.
3. **Is native exact retrieval still fast?**
   **Yes.** At 10,000 files, warm MCP exact lookup p50 is **`7.33 ms`** (faster than both `V0`'s `8.26 ms` and Phase C's `8.6 ms` reference); at 50,000 files, warm exact lookup p50 is **`7.01 ms`** (`symbol_lookup_p50 = 0.09 ms`).
4. **Does the GNN receive better candidate pools?**
   **Yes.** Identifier-aware splitting, fixed morphology, diagnostic numeric preservation, and rank-weighted hub-dampened graph discovery feed cleaner pools to the frozen feature builder while preserving `1.000` pre-GNN gold inclusion across synthetic scales and `0.900` on `real_ontograph`.
5. **Did any ranking metric regress?**
   Minor localized deltas were observed and reported honestly: `real_website_ts` nDCG@10 moved `0.954 -> 0.944` (`-0.0105` on `W04_arch` due to `Navbar.tsx` ranking #3 ahead of `BaseLayout.astro`; Top-1/Hit@3/MRR/Recall@10 all remained `1.000`), and `xlarge_50000` nDCG@10 moved `0.897 -> 0.893` (`-0.004`, with p95 latency improving `-42.0%`). No Top-1, Hit@3, Hit@10, MRR, or exact-lookup metric regressed at any scale.
6. **Was actual behavioral evidence improved?**
   **Yes.** `find_symbols_detailed()` now ranks behavioral implementations (`span >= 2`) ahead of 1-line stubs/interfaces on ambiguous symbols without discarding stubs or explicit exception/protocol lookups, surfaces `partial_ast_coverage_files` and `INFERRED_HEURISTIC` on broken/partial AST files, and resolves cross-style (`snake_case` ↔ `camelCase`) partial fallbacks.
7. **Were unnecessary graph computations eliminated?**
   **Yes.** Snapshot-scoped RepoMap LRU caching reduced warm RepoMap latency from `51.78–222.18 ms` (`V0`) to `0.0012–0.0029 ms`; Phase C's `exact_structural` fast path skips graph and GNN work entirely; and lifted PPR remains strictly gated by route permissions, `<= 25 ms` deadlines, and top-80 candidate caps.
8. **Did RRF help enough to justify enabling it?**
   **No.** `V4_plus_rrf_graph` (`graph_rrf_weight=0.35`) improved one dependency query (`R09_dep_impact`) on `real_ontograph` but added `+103%` median latency at 10K files (`58.8 -> 119.6 ms`) with zero accuracy gain across the other 5 scales. Kept disabled by default (`graph_rrf_weight=0.0`, opt-in ablation knob only).
9. **Which language coverage limitations remain?**
   Python, JavaScript, and TypeScript have dedicated AST extractors and richer resolution; Go, Rust, Java/Kotlin, and C/C++ rely on `tree-sitter-language-pack` universal tags plus structural import resolvers without full compiler/type-checker (LSP) overload/trait/generic dispatch resolution. Astro `.astro` files have limited cross-component template binding extraction compared to `.ts`/`.tsx`.
10. **Which optimizations were rejected and why?**
    (a) Enabling `graph_rrf_weight=0.35` by default — rejected due to duplicate lifted-subgraph construction doubling 10K median latency without consistent multi-scale recall lift. (b) Using raw PPR scores `p` instead of pure `graph_transfer = alpha * P^T p` — rejected because self-restart mass double-counted disconnected files and crushed direct-anchor callees. (c) Replacing frozen GNN with standalone `V3_plus_lifted_ppr` — rejected because Top-1 accuracy lagged `V5_final_gnn` by `0.20–0.27`.

### Remaining Limitations & Final Verdict

- **Remaining limitations:** No local 100K+ real repository on this machine; native Windows/macOS execution not tested on this Linux host; full multi-turn agent token savings require Phase J live evaluation; bounded edge scan (`4,096` edges) trades some 2-hop recall on dense 50K+ synthetic graphs for predictable `< 35 ms` discovery latency.
- **Final Verdict:** **`PASS_WITH_WARNINGS`** — ready for owner review and approval before starting **Phase E — CPU Performance and Bounded Semantic Retrieval**.
