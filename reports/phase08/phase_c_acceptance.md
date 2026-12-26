# OntoGraph V2 — Phase C Acceptance Report: Adaptive Optimization Controller

## 1. Starting Branch and Commit

- **Repository:** `itslokeshx/OntoGraph`
- **Branch:** `v2`
- **Starting commit (Phase B acceptance):** `e6e63c7` (`PASS`)
- **Phase C verdict:** **`PASS_WITH_WARNINGS`** *(see Section 12 — all automated gates, benchmarks, and invariants pass; 100K+ local repo scale, native Windows/macOS runners, and multi-turn live-agent token comparisons remain outside local Phase C scope)*

---

## 2. Architecture Before and After

### Before (Phase B, `e6e63c7`)
- `locate_bug_compact` defaulted `budget="deep"` unconditionally.
- `MCPAppState` eagerly probed/loaded GNN runtime metadata in `auto` mode before knowing whether a request needed learned ranking.
- Exact file/symbol queries sent through `locate_bug` / `InferenceEngine.locate` executed full BM25 lexical retrieval, graph discovery, optional semantic retrieval, and `compact_gnn` ranking even for unambiguous single-identifier or exact-path lookups.
- Feature and architecture questions routed through `locate_bug` could invoke bug-localization GNN ranking unnecessarily.
- No unified internal routing contract, per-request stage tracker, or ablation toggle existed across CLI, `CodebaseIntelligenceService`, `InferenceEngine`, and MCP handlers.

### After (Phase C)
```text
MCP / CLI request
  -> workspace authorization & index readiness
  -> request validation (budget, mode, deadline_monotonic, cancel_event)
  -> AdaptiveOptimizationController.decide(RouteRequest)
       [deterministic, pure-Python, p95 0.1506 ms]
       ├─ native_passthrough       (small cmd output, known short file, non-code/trivial edit)
       ├─ exact_structural         (exact path/line/symbol -> indexed SQLite lookup only)
       ├─ diagnostic_localization  (tracebacks, compiler errors, HTTP/SQL errors, test failures)
       ├─ hybrid_retrieval         (silent bugs, vague cross-module/cross-stack symptoms)
       ├─ structural_context       (features, architecture, dependencies, refactoring, patterns)
       └─ output_compression       (explicit noisy command/terminal output boundary)
  -> AdaptiveExecutionState (tracks executed stages, avoids duplicate work, bounds escalations <= 2)
  -> bounded evidence-driven escalation when ambiguous / missing / stale / insufficient
  -> existing ranker fallback chain (compact_gnn -> lgb_tuned -> light_c1) ONLY when permitted
  -> context packing (compact Markdown <= 9,800 B or full JSON)
  -> RouteExecutionTrace recorded locally (bounded deque maxlen=64, zero prompts/source/secrets)
```

---

## 3. Existing Mechanisms Reused

- Existing `src/ontograph/intelligence/router.py` extended in place (no competing second router created).
- Existing `InferenceEngine` ranker chain (`compact_gnn` -> `lgb_tuned` -> `light_c1`) and frozen `artifacts/models/compact_typed_s42_full_v1/` (zero retraining).
- Existing `src/ontograph/intelligence/v2_tools.py` output compression boundary (no Phase G command runner or persistent recovery DB introduced prematurely).
- Existing `WorkspaceJail`, authorization, freshness checks, secret redaction, snapshot-bound expansion handles, and compact 3-tool MCP profile (`locate_bug`, `inspect_symbol`, `expand_context`).

---

## 4. Confirmed Defects and Improvements

1. **Eliminated unconditional `budget="deep"` default** in `locate_bug_compact` (`src/ontograph/mcp/server.py`: changed default from `"deep"` to `None` so server/adaptive budget rules apply while honoring explicit user overrides).
2. **Deferred GNN initialization in `auto` mode** (`src/ontograph/mcp/lifecycle.py`): under adaptive routing, GNN backend stays unloaded until a route actually permits `gnn_ranking`.
3. **Eliminated unnecessary BM25/semantic/graph/GNN work on exact and structural queries**: `exact_structural` resolves indexed paths, line refs, and unambiguous symbols directly via SQLite without invoking BM25, semantic retrieval, graph discovery, or GNN.
4. **Propagated per-request deadline and cancellation** (`_REQUEST_DEADLINE_MONO`, `_REQUEST_CANCEL_EVENT` in `src/ontograph/mcp/server.py` and `handlers.py`).
5. **Added ablation toggle & bounded local route diagnostics**: `--no-adaptive-routing` on CLI (`locate`, `task-context`, `serve`), `adaptive_routing: bool = True` on `InferenceConfig` and `MCPServerConfig`, and `ServerMetrics.record_route(...)` + `MCPAppState.recent_route_diagnostics()` (zero prompts, source text, or secrets).

---

## 5. Changes by File

| File | Summary of Changes |
|---|---|
| `src/ontograph/intelligence/contracts.py` | Added `ExecutionRoute`, `RetrievalStage`, `EscalationReason`, `InputKind`, `RouteAnchorEvidence`, `ResourceConstraints`, `RouteRequest`, `AdaptiveRouteDecision`, `ExactStructuralMatch`, `ExactStructuralResolution`, `RouteExecutionTrace`, `AdaptiveExecutionState`. |
| `src/ontograph/intelligence/router.py` | Extended with `is_adaptive_routing_enabled()`, anchor/diagnostic extraction, `_stages_for_route()`, `AdaptiveOptimizationController`, `resolve_exact_structural_candidates()`, and backward-compatible `route_task()` integration. |
| `src/ontograph/intelligence/service.py` | Integrated shared `AdaptiveOptimizationController` and `adaptive_routing` flag across task-context operations. |
| `src/ontograph/intelligence/__init__.py` | Exported Phase C contracts and controller helpers. |
| `src/ontograph/inference/config.py` | Added validated `adaptive_routing: bool = True`. |
| `src/ontograph/inference/engine.py` | Honored `route_plan` / `exec_state` stage permissions and bounded escalation; preserved `compact_gnn -> lgb_tuned -> light_c1` fallback and offline replay. |
| `src/ontograph/mcp/config.py` | Added validated `adaptive_routing: bool = True`. |
| `src/ontograph/mcp/workspace_resolver.py` | Propagated `adaptive_routing` into per-workspace configs. |
| `src/ontograph/mcp/lifecycle.py` | Added lazy `adaptive_controller`, bounded `deque(maxlen=64)` local route traces, active ranker tracking, and deferred GNN warm-up in `auto` mode. |
| `src/ontograph/mcp/observability.py` | Added `escalations_total`, `gnn_invocations_total`, `semantic_invocations_total`, `route_counts`, and `record_route()`. |
| `src/ontograph/mcp/server.py` | Changed `locate_bug_compact` `budget` default to `None`; propagated request deadline & cancel event; passed `task_type` to handlers. |
| `src/ontograph/mcp/handlers.py` | Wired `AdaptiveOptimizationController`, exact structural short-circuit, evidence-driven escalation, `adaptive.route` stderr logging, and deadline/cancel propagation. |
| `src/ontograph/cli.py` | Added `--no-adaptive-routing` ablation flag to `locate`, `task-context`, and `serve`; wired shared controller into `_cmd_locate` and `_cmd_task_context`. |
| `tests/phase08/test_phase_c_adaptive_controller.py` | New 12-test suite covering routing matrix, disambiguation, diagnostic extraction, output compression boundary, exact spy proofs, escalation, overrides, security, cancellation/deadline/concurrency, ablation, shared controller, and real STDIO subprocess. |
| `scripts/benchmark_phase_c.py` | Reproducible 4-scale benchmark comparing `phase_b`, `phase_c_off`, and `phase_c_on` plus pure router microbenchmark. |
| `reports/phase08/phase_c_benchmarks.json` | Measured benchmark dataset generated on Linux x86_64 (`e6e63c7` baseline). |

---

## 6. Complete Routing Decision Table

| Route (`ExecutionRoute`) | Permitted Stages (`_stages_for_route`) | Required Capabilities | Escalation Conditions | Default Ref. Budget |
|---|---|---|---|---|
| `native_passthrough` | *(none)* | *(none)* | *(none — boundary for Phase H adapters)* | `minimal` |
| `exact_structural` | `direct_source_read`, `evidence_packing`, `exact_resolution` | `snapshot_read`, `symbol_index` | `ambiguous_symbol`, `missing_file_or_symbol`, `stale_index_or_file`, `insufficient_structural_evidence` | `balanced` |
| `diagnostic_localization` | `input_processing`, `exact_resolution`, `diagnostic_distillation`, `lexical_bm25`, `dependency_graph`, `semantic_retrieval`, `lifted_propagation`, `gnn_ranking`, `lightgbm_ranking`, `deterministic_ranking`, `evidence_packing` | `snapshot_read`, `fts_lexical`, `diagnostic_distiller`, `graph_csr`, `learned_ranker_optional` | `diagnostic_anchor_insufficient`, `cross_module_symptom` | `balanced` |
| `hybrid_retrieval` | `input_processing`, `exact_resolution`, `lexical_bm25`, `dependency_graph`, `semantic_retrieval`, `lifted_propagation`, `gnn_ranking`, `lightgbm_ranking`, `deterministic_ranking`, `evidence_packing` | `snapshot_read`, `fts_lexical`, `graph_csr`, `learned_ranker_optional` | *(terminal)* | `balanced` |
| `structural_context` | `input_processing`, `exact_resolution`, `lexical_bm25`, `structural_map`, `dependency_graph`, `evidence_packing` | `snapshot_read`, `fts_lexical`, `graph_csr` | `missing_file_or_symbol`, `dependency_unavailable` | `balanced` |
| `output_compression` | `output_compression` | `output_distiller` | *(none — boundary for Phase G runner)* | `minimal` |

- **When OntoGraph uses no learned ranker:** `native_passthrough`, `output_compression`, `exact_structural` (unambiguous path/line/symbol), `structural_context` (feature, architecture, dependency, refactoring queries), and single-anchor `diagnostic_localization` resolved deterministically (`light_c1`), or when the user explicitly selects `--mode light`.
- **When OntoGraph uses the GNN (`compact_gnn`):** `hybrid_retrieval` and multi-candidate `diagnostic_localization` (when `compact_gnn` is available and not overridden by `--mode light`), falling back through `compact_gnn -> lgb_tuned -> light_c1`.
- **Why an escalation occurs:** Only on observable evidence gaps (`ambiguous_symbol`, `missing_file_or_symbol`, `stale_index_or_file`, `insufficient_structural_evidence`, `diagnostic_anchor_insufficient`, `cross_module_symptom`, `dependency_unavailable`), capped at `max_escalations = 2`, never because GNN weights exist or a query is long.

---

## 7. Regression Tests (`tests/phase08/test_phase_c_adaptive_controller.py`)

12 comprehensive tests (all passing):
1. `test_c1_c2_c4_c6_routing_decision_matrix_and_disambiguation`
2. `test_c4_diagnostic_evidence_detectors_preserve_distinct_identifiers`
3. `test_c7_output_compression_routing_boundary`
4. `test_c3_exact_structural_avoids_bm25_semantic_graph_and_gnn`
5. `test_c3_c8_ambiguous_missing_and_stale_escalation`
6. `test_c4_c5_c6_diagnostic_hybrid_and_structural_routes`
7. `test_c5_c9_explicit_overrides_missing_vs_verified_gnn_and_budgets`
8. `test_c7_compress_output_honest_roi_and_distinct_failure_preservation`
9. `test_c10_c12_security_unauthorized_symlink_secret_and_prompt_injection`
10. `test_c8_c11_cancellation_deadline_concurrency_and_ablation`
11. `test_c10_shared_controller_across_service_and_engine`
12. `test_c12_real_mcp_stdio_subprocess_compact_profile_and_no_torch`

---

## 8. Exact Commands and Real Outputs

- `uv lock --check` -> `Resolved 65 packages in 1ms` (exit 0)
- `.venv/bin/ruff check` -> `All checks passed!` (exit 0)
- `.venv/bin/mypy` -> `Success: no issues found in 126 source files` (exit 0)
- `.venv/bin/pytest -q -rs tests/phase08/test_phase_c_adaptive_controller.py` -> `12 passed in 5.38s` (exit 0)
- `.venv/bin/pytest -q -rs` -> **`403 passed, 11 skipped, 2 warnings in 138.09s`** (exit 0; all 11 skips are optional `torch`/`lightgbm`/`safetensors` tests; 0 failures, 0 new skips; `391` Phase B tests + `12` Phase C tests = `403`)
- `cmp -s src/ontograph/data/install_manifest.json website/src/data/install_manifest.json` -> `MANIFEST_EQUAL`
- `scripts/install.ps1` strict CRLF check -> `PS1_CRLF_OK`
- `git diff f029286 --stat -- reports/phase03/ 'docs/contracts/phase03*' artifacts/models/compact_typed_s42_full_v1/ src/ontograph/retrieval/features.py src/ontograph/graph/ontology.py` -> **empty** (`FROZEN_DIFF=[]`)
- Isolated wheel build & `env -i PATH="/usr/bin:/bin"` STDIO subprocess verification:
  - `uv build --wheel` -> `ontograph_mcp-2.0.0-py3-none-any.whl`, **`695,779 B` (`679.5 KiB`)**, `134` files (`<= 700 KiB`)
  - STDIO probe: `{"tools": ["expand_context", "inspect_symbol", "locate_bug"], "wire_bytes": 1827, "locate_bytes": 590, "inspect_bytes": 150, "status_bytes": 190, "torch_loaded": false}` (`exact_structural`, `ranker="light_c1"`, `46.71 ms`, dedup `inspect_symbol` `150 B`!)

---

## 9. Before-and-After Latency and Payload Measurements

Source: `reports/phase08/phase_c_benchmarks.json` (Linux 7.0.0-56-generic x86_64, 8 cores, Python 3.12.3, 5 warm repeats per query, identical snapshots and artifacts).

### Pure Router Microbenchmark (No I/O)
- `3,600` decisions (`18` unique requests × `200` iterations): mean `0.0774 ms`, p50 `0.073 ms`, **p95 `0.1506 ms`**, p99 `0.2751 ms`, max `0.4735 ms` (target `< 2.0 ms`: **meets target**, 13.3× headroom).

### End-to-End Scale Comparison (Warm Runs)

| Scale | Variant | Cold p50 (ms) | Warm p50 (ms) | Warm p95 (ms) | GNN Calls | Semantic Calls | BM25 Calls | Graph Disc | Escalations | Mean Bytes | Max Bytes | Top-1 | Top-3 | Evidence | Peak RSS (KiB) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **real_ontograph** (747 files, 6q × 5) | `phase_b` | 463.9 | 377.4 | 545.6 | 30 | 20 | 30 | 30 | 0 | 3,732.4 | 4,246 | 0.667 | 1.000 | 1.000 | 142,508 |
| **real_ontograph** | `phase_c_off` | 438.5 | 354.6 | 526.6 | 30 | 20 | 30 | 30 | 0 | 3,699.0 | 4,246 | 0.667 | 1.000 | 1.000 | 143,136 |
| **real_ontograph** | **`phase_c_on`** | **312.0** | **253.2** | 534.1 | **10** | **5** | **10** | **10** | 0 | **3,081.4** | 4,100 | 0.667 | 1.000 | 1.000 | 141,768 |
| **small_300** (300 files, 12q × 5) | `phase_b` | 100.0 | 54.9 | 77.1 | 60 | 45 | 75 | 60 | 0 | 1,913.7 | 1,928 | 1.000 | 1.000 | 0.917 | 142,460 |
| **small_300** | `phase_c_off` | 71.6 | 59.4 | 74.5 | 60 | 45 | 75 | 60 | 0 | 1,913.7 | 1,928 | 1.000 | 1.000 | 0.917 | 142,460 |
| **small_300** | **`phase_c_on`** | **34.3** | **21.6** | **56.0** | **15** | **10** | **20** | **20** | 5 | **1,590.6** | 1,928 | 1.000 | 1.000 | **1.000** | 142,460 |
| **medium_2000** (2,000 files, 12q × 5) | `phase_b` | 185.1 | 106.2 | 190.7 | 60 | 45 | 75 | 60 | 0 | 1,917.4 | 1,928 | 1.000 | 1.000 | 0.917 | 142,460 |
| **medium_2000** | `phase_c_off` | 180.8 | 95.9 | 187.9 | 60 | 45 | 75 | 60 | 0 | 1,917.4 | 1,928 | 1.000 | 1.000 | 0.917 | 142,460 |
| **medium_2000** | **`phase_c_on`** | **47.3** | **33.6** | **129.5** | **15** | **10** | **20** | **20** | 5 | **1,591.5** | 1,928 | 1.000 | 1.000 | **1.000** | 142,460 |
| **large_10000** (10,000 files, 12q × 5) | `phase_b` | 346.8 | 221.2 | 317.1 | 60 | 45 | 75 | 60 | 0 | 1,919.2 | 1,928 | 1.000 | 1.000 | 0.917 | 165,012 |
| **large_10000** | `phase_c_off` | 334.7 | 210.0 | 310.4 | 60 | 45 | 75 | 60 | 0 | 1,919.2 | 1,928 | 1.000 | 1.000 | 0.917 | 165,012 |
| **large_10000** | **`phase_c_on`** | **62.8** | **49.8** | **257.1** | **15** | **10** | **20** | **20** | 5 | **1,625.0** | 1,928 | 1.000 | 1.000 | **1.000** | 165,012 |

*All rows had `torch_imported = False`.*

### Exact Lookup Highlight (`A_exact`, warm p50)
- `real_ontograph`: `213.4 ms` -> **`16.5 ms`** (12.9× faster; GNN/semantic/BM25/graph_disc: `0`)
- `small_300`: `40.7 ms` -> **`10.0 ms`** (4.1× faster; GNN/semantic/BM25/graph_disc: `0`)
- `medium_2000`: `82.8 ms` -> **`8.8 ms`** (9.4× faster; GNN/semantic/BM25/graph_disc: `0`)
- `large_10000`: `192.9 ms` -> **`8.6 ms`** (22.4× faster; GNN/semantic/BM25/graph_disc: `0`)

---

## 10. GNN and Semantic Invocation Reductions

- **`real_ontograph`:** GNN `30 -> 10` (`-66.7%`), semantic `20 -> 5` (`-75.0%`), BM25 `30 -> 10` (`-66.7%`), graph discovery `30 -> 10` (`-66.7%`).
- **`small_300` / `medium_2000` / `large_10000`:** GNN `60 -> 15` (`-75.0%`), semantic `45 -> 10` (`-77.8%`), BM25 `75 -> 20` (`-73.3%`), graph discovery `60 -> 20` (`-66.7%`).
- **Exact unambiguous queries (`A_exact`):** `0` GNN, `0` semantic, `0` BM25, `0` graph discovery across all 4 scales.
- **Accuracy impact:** Zero regression on any scale (`top1`, `top3` identical to `phase_b` and `phase_c_off`); `evidence_accuracy` improved `0.917 -> 1.000` on synthetic scales (`E_architecture` switched from bug-ranker `WEAK_EVIDENCE` to `structural_context`).
- **Important caveat:** These are single-request benchmark numbers, **not** multi-turn live-agent token savings claims (live-agent A/B belongs to Phase J).

---

## 11. Security and Compatibility Findings

- **No regressions:** `WorkspaceJail`, symlink rejection, secret exclusion, redaction, snapshot isolation, and prompt-injection resistance verified in `test_c10_c12_security_unauthorized_symlink_secret_and_prompt_injection`.
- **No shell execution** exposed through MCP; `output_compression` only classifies explicit command output without running commands.
- **Backward compatibility preserved:** Compact 3-tool profile (`1,827 B <= 1,900 B`), explicit `full + json` profile, explicit `--mode` / `--budget` overrides, and ablation toggle (`--no-adaptive-routing` / `adaptive_routing=False`).
- **No `torch` imported** on read/MCP paths; no new mandatory dependencies.
- **Clean host-adapter boundary ready for Phase H:** `native_passthrough` and `output_compression` decisions exist in the shared controller without premature IDE hooks or false claims of host interception.

---

## 12. Remaining Limitations and Verdict

- **Limitations / unverified scope:**
  1. No 100K+ file real repository was present locally to benchmark.
  2. Native Windows and macOS runners remain unverified locally (Linux Ubuntu 24.04 x86_64 only).
  3. Full multi-turn live-agent session token savings belong to Phase J; Phase C only measures controller/retrieval latency, invocations, and single-call payloads.
  4. Native passthrough cannot intercept agent-side file reads before MCP is called (requires Phase H native host adapters).
  5. Comprehensive per-stage deadline propagation belongs to Phase E; Phase C establishes request-level deadline/cancel handoff.
  6. Wheel size is `679.5 KiB` (`20.5 KiB` headroom under the `700 KiB` gate — monitor size in Phases D–G).
- **Verdict:** **`PASS_WITH_WARNINGS`** (all Phase C automated tests, invariants, wheel audit, and benchmark targets passed with zero failures; minor headroom watch on the `700 KiB` wheel target and unverified 100K+ / non-Linux / live-agent scopes noted honestly above).

---

## 13. Next Recommended Phase

**Phase D — Structural Retrieval and Graph Optimization** *(stopping here awaiting owner approval; commit is local-only on `v2`, not pushed or merged).*
