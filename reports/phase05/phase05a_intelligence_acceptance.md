# Phase 5A Acceptance Report — Intelligence, Retrieval & MCP Investigation Efficiency

- **Branch:** `phase5a` (base commit `3aa4e63`, `main` untouched at `b9109d1`, no push, no merge)
- **Contract:** [phase05a_intelligence_efficiency.md](file:///home/loki/Code/OntoGraph/docs/contracts/phase05a_intelligence_efficiency.md)
- **Verdict:** **`PASS_WITH_WARNINGS`**

## 1. Existing Implementation Inspected

- Prior `phase5a` commits: `3508d91` (semantic-default traversal, canonical `symbol_key`, unified handles), `dc69ba8` (`find_symbol` `query` alias, bundle status, recovery hints), `1fdf40d` (dynamic `auto` selection `compact_gnn -> lgb_tuned -> light_c1`, CPU-only `.venv-ml`), `6e2abfc` (`opencode.json` and `opencode.json.bak`), and `3aa4e63` (principal-isolated `_sent` tracking, EOF handling, deferred `expand_context` `mark_sent`, symlink-safe executable lookup, contract alignment).
- Retrieval, discovery, intelligence, packing, inference, and MCP modules:
  - `src/ontograph/retrieval/{lexical,policy,service,discovery}.py`
  - `src/ontograph/intelligence/{context,service,symbols}.py`
  - `src/ontograph/context_packing/{expansion,packers}.py`
  - `src/ontograph/mcp/{handlers,schemas,server}.py`
  - `src/ontograph/inference/{artifacts,config,engine}.py`
- Session exports inspected on `/home/loki/Desktop` and `/home/loki/Downloads`:
  - **Found & verified:**
    - `/home/loki/Desktop/with.json` (99,126 B): title `"Concurrent checkout overselling root cause"`, model `deepseek-v4.1-flash-free`, 12 messages (`msg[1..8]` `execute` tool wrappers, `msg[9]` 5× `read` + 1× `grep`), summed `messages[].tokens`: `fresh_in=21,820`, `cache_read=131,840`, `total_in=153,660`, `output=2,766`, `reasoning=1,781`, `wall_s=55.508` (vs user-reported summary: `22,087` fresh / `154,183` total / `55.524s`; ~0.3% delta reflects export/overhead accounting). `reserveStock` appears in `msg[3..10]` (8 messages) and `handleCreateOrder` in `msg[5..10]` (6 messages).
    - `/home/loki/Desktop/without.json` (54,390 B): title `"Overselling during concurrent checkout"`, model `deepseek-v4.1-flash-free`, 9 messages, summed `messages[].tokens`: `fresh_in=17,317`, `cache_read=70,912`, `total_in=88,229`, `output=1,975`, `reasoning=1,521`, `wall_s=36.962` (vs user-reported summary: `17,572` fresh / `88,740` total / `36.978s`). `reserveStock` appears in `msg[2..7]` (6 messages) and `handleCreateOrder` in `msg[3,4,7]` (3 messages).
  - **Missing (not fabricated):** `with(2).json`, `without(2).json`, `with(3).json`, and `without(3).json` do not exist under `/home/loki/Desktop` or `/home/loki/Downloads`, so the coupon defect session and individual native MCP breakdown could not be independently re-audited from raw traces.
- Repositories inspected read-only:
  - `/home/loki/Desktop/testing/ontograph_500k_suite/nexus-commerce` (cache `~/.cache/ontograph/b5a16f9f8605d821`: 170,000 files, 595,013 nodes, 708,326 edges, 481,668 refs). `ground_truth_manifest.json` was never read.
  - `/home/loki/Desktop/testing/ontograph_500k_suite/aegis-cloud` (cache `~/.cache/ontograph/6ae5ec7cb3450f53`: 165,000 files, 330,007 nodes, 440,000 edges, 219,999 refs).

## 2. Problems Reproduced & 9-Point Root Cause Audit

Evidence showed the inventory investigation degradation was **multi-layered, not solely caused by the Compact GNN**:

1. **Missing stopwords + `.log` treated as code:** Query words such as `of` and `out` remained in FTS5 expressions, and `.log` was excluded from `is_doc_path()`, letting `logs/nexus_shipping_crash.log` rank #1 in plain/weighted BM25 and C1 pre-fix.
2. **Substring `matched_terms` distortion:** Checking `qt in low_val` matched `"out"` inside `"checkout"`/`"route"`, inflating `query_term_coverage` for `checkoutClient.ts` (`0.133–0.200`) relative to `inventoryService.ts` (`0.0667`).
3. **No plural-to-singular FTS5 matching:** SQLite FTS5 `unicode61` missed `"order"` when queried with `"orders"`, so `orderController.ts` only entered the pre-fix candidate pool via graph expansion at #6.
4. **Ranker ablation (pre-fix vs post-fix):** Both `lgb_tuned` and `compact_gnn(disable_graph=True)` promoted `checkoutClient.ts` to #1 on distorted lexical features; full typed `compact_gnn` additionally swapped `coupon/route.ts` ahead of `inventoryService.ts` through the `checkoutClient <-> coupon/route <-> CouponForm` clique. Post-fix (receipt [phase05a_nexus_ablation.json](file:///home/loki/Code/OntoGraph/reports/phase05/phase05a_nexus_ablation.json)), `weighted_bm25`/`light_c1` rank `inventoryService.ts` #1 and `orderController.ts` #2; `compact_gnn`/`auto` rank `checkoutClient.ts` #1, `inventoryService.ts` #2, `orderController.ts` #3 (pushing `coupon/route.ts` down to #6); `lgb_tuned` ranks `checkoutClient.ts` #1, `inventoryService.ts` #2, `orderRepo.ts` #3, `CouponForm.tsx` #4, `orderController.ts` #5. On the coupon query, all 4 coupon-relevant files remain in top 4 across all rankers (`coupon/route.ts` #1 in BM25/C1, #4 in `compact_gnn`/`auto`).
5. **Candidate pool broadening:** On `coupon`, `run_fts_bm25()` hits `exhausted=False` with `hits_filtered=6` vs `hits_unfiltered=160` (non-code rows filled `fetch_cap`), so `auto_broadened:small_candidate_pool` legitimately fired once and expanded the pool to 8. Adding `exhausted: bool` prevents duplicate scans when the corpus is genuinely exhausted.
6. **Large-table SQLite scans:** `idx_nodes_kind` had poor selectivity on 170K-file indexes. Pre-fix `build_graph_projection()` scanned all `kind=1` nodes (198.72 ms → 0.904 ms with `WHERE file_id IN (...) AND +kind = 1`), `_collect_symbol_hits()` took 125.23 ms (→ 0.105 ms with `+kind`), path-fragment FTS5 ran unnecessarily when `query` equaled an explicit path (420.29 ms → skipped), and `related_tests` ran a 170K-row `LIKE` scan (114.28 ms → indexed `fts_files` `path:` lookup first).
7. **Insufficient initial `locate_bug` bundle:** Previously returned only one ~360 B excerpt with zero semantic edges or related tests, forcing repeated `get_task_context` / `read` calls.
8. **Missing `get_task_context` dedup & EOF range mismatch:** `get_task_context(include_excerpts=True)` bypassed `_sent` dedup; additionally, during Turn 2 verification, `handle_locate_bug` recorded short complete files as `[1, 4]` rather than EOF-covered, causing `get_task_context` checking `[1, 24]` to miss `already_sent`. Fixed cleanly with `eof: bool = False` in `mark_sent()`.
9. **Multi-term `find_symbol` recovery & verbose prompts:** Multi-term whitespace queries returned bare `NO_MATCH` without guiding the agent to single-symbol lookup or `get_task_context`. Also tightened `SERVER_INSTRUCTIONS` (466 chars, 156 est tok) and 7 `TOOL_DESCRIPTIONS` (770 chars, 257 est tok; **1,236 chars / 413 est tok combined**).

## 3. Files Changed & Why

- [lexical.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/lexical.py): Expanded general English `_STOPWORDS`, added conservative `expand_query_morph_variants()` + `_extract_doc_tokens()`, exact token/subtoken matching in `run_fts_bm25()`, `.log` in `is_doc_path()`, `exhausted: bool` field, `+n.kind` hint in `resolve_exact_anchors()`.
- [policy.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/policy.py), [service.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/service.py): Added `fts_exhausted` guard to `should_auto_broaden()` and threaded `lex_probe.exhausted`.
- [discovery.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/discovery.py): Batched `file_id IN (...) AND +kind = 1` in `build_graph_projection()` and `+kind` in `_load_nodes_for_files()`.
- [symbols.py](file:///home/loki/Code/OntoGraph/src/ontograph/intelligence/symbols.py): Added `multi_term_query_use_single_symbol_or_get_task_context` hint on multi-term `NO_MATCH`.
- [context.py](file:///home/loki/Code/OntoGraph/src/ontograph/intelligence/context.py), [intelligence/service.py](file:///home/loki/Code/OntoGraph/src/ontograph/intelligence/service.py): `+kind` hints, explicit-path FTS skip, indexed `fts_files` `path:` lookup for `related_tests`, `sha256` metadata, `force: bool = False` + `_was_sent()` dedup + `mark_sent(..., eof=eof_hit)`.
- [expansion.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/expansion.py): Bounded LRU+TTL `_sessions` (max 64) keyed strictly by server-derived `(workspace_id, snapshot_id, principal_id or "")`, `DEFAULT_SESSION_SOFT_CAP_BYTES = 65_536`, `sha12` hash invalidation & merge fix, `eof: bool = False` sentinel (`_EOF_LINE_END = 1_000_000_000`), `record_tool_call()`, `record_evidence_bytes()`, `record_delivered_symbols_edges()`, `session_summary()`.
- [packers.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/packers.py): Backwards-compatible `extra_excerpts`, `context_edges`, `related_tests`, `evidence_notes` in `pack_bug_localization()` with graceful shedding ladder and explicit `complete`/`partial` flags.
- [handlers.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/handlers.py), [schemas.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/schemas.py), [server.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/server.py): `_read_best_excerpt_for_file()` + `_build_bug_evidence_bundle()` returning `eof_paths`, post-pack `mark_sent(..., eof=p_str in eof_paths)` and handle suppression only for `complete: true`, session accounting wired across handlers, `force` on `get_task_context`, `ses` summary in `get_index_status`, concise `SERVER_INSTRUCTIONS` (keeping `minimal/balanced(default)/deep`) and `TOOL_DESCRIPTIONS`.
- New tests, contract, eval script, and receipts:
  - [test_phase5a_intelligence.py](file:///home/loki/Code/OntoGraph/tests/phase05/test_phase5a_intelligence.py)
  - [evaluate_phase05a_intelligence.py](file:///home/loki/Code/OntoGraph/scripts/evaluate_phase05a_intelligence.py)
  - [phase05a_intelligence_efficiency.md](file:///home/loki/Code/OntoGraph/docs/contracts/phase05a_intelligence_efficiency.md)
  - [phase05a_dev_eval_before.json](file:///home/loki/Code/OntoGraph/reports/phase05/phase05a_dev_eval_before.json)
  - [phase05a_dev_eval_after.json](file:///home/loki/Code/OntoGraph/reports/phase05/phase05a_dev_eval_after.json)
  - [phase05a_nexus_ablation.json](file:///home/loki/Code/OntoGraph/reports/phase05/phase05a_nexus_ablation.json)
  - [phase05a_benchmarks_intelligence.json](file:///home/loki/Code/OntoGraph/reports/phase05/phase05a_benchmarks_intelligence.json)
  - [phase05a_scale_receipt.json](file:///home/loki/Code/OntoGraph/reports/phase05/phase05a_scale_receipt.json)

## 4. Commands Actually Executed

- `.venv/bin/ruff check && .venv/bin/mypy && .venv/bin/pytest -q -rs` (final green run `task-344`)
- `.venv/bin/python scripts/benchmark_phase05a_mcp.py --cold-subset 1000 --iters 7 --out reports/phase05/phase05a_benchmarks_intelligence.json` (`task-289`)
- `.venv-ml/bin/python` inline probes: non-bug zero-ML subprocess import check, bundle verification + `.npz`/`.safetensors` parity check, `InferenceEngine.locate_input` mode & fallback matrix, Nexus `coupon` exhaustion check + live MCP bundle/dedup/`ses` probe updating `phase05a_nexus_ablation.json`
- `.venv/bin/python` inline synthetic scale benchmark (`100`, `1,000`, `10,000` files) writing `phase05a_scale_receipt.json`
- `python3` read-only audit of `/home/loki/Desktop/with.json`, `without.json`, `phase05a_dev_eval_{before,after}.json`, and `reports/phase04/phase04f_scalability.json`
- `git diff --name-only main -- reports/phase03/ docs/contracts/phase03* artifacts/` and `sha256sum` checks on frozen Phase 3 artifacts

## 5. Actual Test & Benchmark Results

- **Lint / Types / Base Tests (`.venv`):**
  - `ruff check`: `All checks passed!`
  - `mypy`: `Success: no issues found in 107 source files`
  - `pytest -q -rs`: **`202 passed, 10 skipped in 36.57s`** (all 10 skips require `torch`/`lightgbm`/`safetensors`; includes `tests/security/`, `tests/phase04/test_phase04f_hardening.py`, `tests/phase05/test_phase5a_closure.py`, `tests/phase05/test_phase5a_intelligence.py`, `tests/phase05/test_hardening_p1_p4.py`, `tests/phase05/test_phase05a_mcp.py`, `tests/phase05/test_phase2_auto_mode.py`).
- **ML Runtime Verification (`.venv-ml`):**
  - Non-bug zero-ML subprocess (`CodebaseIntelligenceService`, `BudgetedExpansionStore`, `RetrievalService`): `{'torch': False, 'lightgbm': False, 'safetensors': False}`.
  - Real bundle verification: `lightgbm_lambdamart_s42_tuned` and `compact_typed_s42_full_v1` OK; `.npz` vs `.safetensors` `max_diff=0.0` across 71 keys.
  - `InferenceEngine.locate_input` matrix:
    - `auto` → `compact_gnn` (`ready`, `degraded=false`, `auto_selected_compact_gnn`)
    - `fast` → `lgb_tuned` (`ready`, `degraded=false`, `explicit_fast`)
    - `light` → `light_c1` (`ready`, `degraded=false`, `explicit_light`)
    - `graph` → `compact_gnn` (`ready`, `degraded=false`, `explicit_graph`)
    - `allow_gnn=False` (`auto`) → `lgb_tuned` (`ready`, `auto_selected_lgb_tuned:gnn_disabled_by_policy`)
    - `max_gnn_nodes=1` (`auto`) → `lgb_tuned` (`ready`, `auto_selected_lgb_tuned:gnn_resource_budget_nodes`)
    - corrupt GNN bundle (`auto`) → `lgb_tuned` (`degraded=true`, `ArtifactVerificationError:SHA-256 mismatch`)
    - corrupt GNN + LightGBM (`auto`) → `light_c1` (`degraded=true`, both SHA-256 mismatches reported)
    - missing runtime (`_module_available=False`, `auto`) → `light_c1` (`ready`, `auto_selected_light_c1:gnn_runtime_missing,lgb_runtime_missing`)
    - GNN `RuntimeError("boom")` (`auto`) → `lgb_tuned` (`degraded=true`, `graph_runtime_error:RuntimeError:boom`)
- **Synthetic Scale Receipt ([phase05a_scale_receipt.json](file:///home/loki/Code/OntoGraph/reports/phase05/phase05a_scale_receipt.json)):**
  - `100` files: cold `90.82 ms`, `locate_bug_light` `8.92 ms` (`1,087 B`, 4 edges, top1 `src/ledger_svc.py`), `task_context(explicit)` `3.26 ms`, `find_symbol` `1.60 ms`.
  - `1,000` files: cold `581.02 ms`, `locate_bug_light` `11.34 ms` (`1,087 B`, 4 edges), `task_context(explicit)` `7.76 ms`, `find_symbol` `2.93 ms`.
  - `10,000` files: cold `5,947.11 ms`, `locate_bug_light` `20.57 ms` (`1,087 B`, 4 edges), `task_context(explicit)` `12.25 ms`, `find_symbol` `1.58 ms`.
  - Reference `50,000` files from [phase04f_scalability.json](file:///home/loki/Code/OntoGraph/reports/phase04/phase04f_scalability.json) (not re-run in this turn): cold `33,152.36 ms`.
- **Nexus-Commerce 170K Live MCP Probe ([phase05a_nexus_ablation.json](file:///home/loki/Code/OntoGraph/reports/phase05/phase05a_nexus_ablation.json)):**
  - `locate_bug("auto", "balanced")`: cold `1,809.84 ms` (first PyTorch/GNN load), warm repeat `419.87 ms`, `compact_gnn`, `degraded=false`, `3,904 B` (`1,302` est tok), 3 excerpts (`checkoutClient.ts` complete, `inventoryService.ts` complete, `CouponForm.tsx` partial), 8 confirmed static edges (including `handleCreateOrder -CALLS-> reserveStock` and `handleCreateOrder -CALLS-> resolveShippingZone`), `lim: ["partial_excerpts_present", "static_edges_only_not_exhaustive"]`, 3 continuation handles.
  - `get_task_context(explicit orderController.ts)`: **`7.89 ms`** (vs ~883.8 ms pre-fix).
  - `get_task_context(inventoryService.ts, include_excerpts=True)` after `locate_bug`: `has_ex: false`, `rs: ["user_explicit_path", "path_token_match:6", "already_sent"]`.
  - `find_symbol("order checkout inventory")`: `151.9 ms`, `NO_MATCH`, `multi_term_query_use_single_symbol_or_get_task_context`.
  - `get_index_status().ses`: `{"calls": 5, "exp": 0, "uniq_b": 1783, "dup_b": 1175, "tot_b": 14577, "cap_b": 65536, "rem_b": 50959}`.

## 6. Before / After Comparison

### Independent 16-Task, 8-Category Dev Eval (70-file repo, zero Nexus terms, zero held-out labels)

| Ranker | `pool_recall` | `hit@1` | `all_gold@10` | `multi_file_all_gold@10` | `ndcg@10` | Δ `ndcg@10` |
|---|---:|---:|---:|---:|---:|---:|
| `weighted_bm25` | `0.9688 → 1.0000` | `0.9375 → 0.9375` | `0.9375 → 1.0000` | `0.8571 → 1.0000` | `0.9296 → 0.9614` | `+0.0318` |
| `light_c1` | `0.9688 → 1.0000` | `0.9375 → 0.9375` | `0.9375 → 1.0000` | `0.8571 → 1.0000` | `0.9296 → 0.9614` | `+0.0318` |
| `lgb_tuned` | `0.9688 → 1.0000` | `0.9375 → 0.8750` | `0.9375 → 1.0000` | `0.8571 → 1.0000` | `0.9398 → 0.9359` | `-0.0039` |
| `compact_gnn` | `0.9688 → 1.0000` | `1.0000 → 1.0000` | `0.9375 → 1.0000` | `0.8571 → 1.0000` | `0.9584 → 0.9725` | `+0.0141` |
| `auto` | `0.9688 → 1.0000` | `1.0000 → 1.0000` | `0.9375 → 1.0000` | `0.8571 → 1.0000` | `0.9584 → 0.9725` | `+0.0141` |

Per-task movements: `feat_1` rose from `all_gold@10 = 0.0` (missing `invoiceHandler.ts`) to `1.0` for all 5 rankers; `conc_1` rose `0.8772 → 1.0` for BM25/C1; `contract_1` shifted `draft/route.ts` #2 → #3 for `compact_gnn`/`auto` (`1.0 → 0.9197`); **`logic_2` shifted `quotaLimiter.py` #1 → #2 for `lgb_tuned` (`1.0 → 0.6309`), explaining its `-0.0039` nDCG@10 / `-0.0625` Hit@1 dip**.

### Aegis Cloud 165K Read-Only Benchmark (`phase05a_benchmarks_closure.json` → `phase05a_benchmarks_intelligence.json`)

| Metric | Before (`3aa4e63`) | After (Phase 5A) |
|---|---:|---:|
| `locate_bug_light` p50 | `550.96 ms` (`1,214 B`) | **`193.87 ms`** (`1,552 B`) |
| `get_task_context` (broad NL) p50 | `226.80 ms` (`1,086 B`) | `330.31 ms` (`1,050 B`) |
| `find_symbol` p50 | `2.47 ms` (`513 B`) | `1.42 ms` (`513 B`) |
| `trace_dependencies_file` p50 | `42.96 ms` (`518 B`) | `31.61 ms` (`518 B`) |
| `get_codebase_context` p50 | `2.02 ms` (`3,259 B`) | `2.40 ms` (`3,259 B`) |
| `expand_context_symbol_neighbors` p50 | `1.89 ms` (`384 B`) | `1.33 ms` (`384 B`) |
| `get_index_status` p50 | `134.75 ms` (`937 B`) | `160.41 ms` (`1,023 B`) |
| `steady_rss_mib` / `peak_rss_mib` | `173.58` / `332.44` | `156.69` / `379.78` |
| `torch_loaded` / `lightgbm_loaded` | `false` / `false` | `false` / `false` |

### Nexus-Commerce 170K Explicit Path & Retrieval

- `orderController.ts` explicit `get_task_context`: `~883.8 ms → 7.89 ms`.
- Inventory ranking (`inventoryService.ts`, `orderController.ts`): pre-fix `auto`/`compact_gnn` #3/#6 → post-fix `auto`/`compact_gnn` #2/#3 (`weighted_bm25`/`light_c1` #1/#2).

## 7. Security & Compatibility Findings

- **Frozen artifacts intact:** `git diff --name-only main -- reports/phase03/ docs/contracts/phase03* artifacts/` returned empty. Verified SHA-256 digests:
  - `reports/phase03/test_evaluation_protocol.md`: `94cc6ef1fab0d55b314f640a16d6a9913ca557cd5674befffcc6d9ba3e930375`
  - `reports/phase03/test_final_evaluation.json`: `b72878960d07b0d74dac192618643f9f80df11f8801e3008bc331ab3ec6cb010`
  - `reports/phase03/phase03c_final_acceptance.json`: `7a4c266ef6aa08a8d25eca6ea7f3fe247950c8d44b2e7ad257ac69c5c35e7339`
- **Session isolation:** `_sessions` and `_sent` are keyed strictly by server-derived `(workspace_id, snapshot_id, principal_id or "")` — never by client-provided session strings — with bounded LRU+TTL eviction. Changing snapshots isolates handles (`STALE_HANDLE`) and resets session ledgers (`calls=1, exp=1, uniq_b=0, dup_b=0` after the stale call itself).
- **Redaction & untrusted data:** Secret values redacted in `locate_bug` evidence bundles (`untrusted: true`), prompt-injection comments treated as inert data, no code execution from indexed repositories, no new dependencies or network calls.
- **Backwards compatibility:** All 7 MCP tool names and existing response fields preserved; `force: bool = False` on `get_task_context` and `ses` in `get_index_status` are strictly additive. `SERVER_INSTRUCTIONS` still declares `minimal/balanced(default)/deep`.
- **No repo-specific hardcoding:** Stopwords and plural→singular rules are general English with zero repo/domain terms in `src/`.

## 8. Remaining Limitations & Warnings

1. **Missing session exports:** `with(2).json`, `without(2).json`, `with(3).json`, and `without(3).json` were absent locally; only `with.json` and `without.json` (inventory defect) could be verified.
2. **Pre-existing `opencode.json` / `opencode.json.bak` (`6e2abfc`):** Contain hardcoded local paths and `--bug-mode light`; left untouched pending owner approval.
3. **`.venv-ml` lacks `pytest`:** The 10 ML pytest tests skip in `.venv`; equivalent routing/fallback/parity behavior was verified via `.venv-ml/bin/python` probes.
4. **Known ranking trade-offs (honest):** On the 16-task dev eval, `lgb_tuned` dipped `-0.0039` nDCG@10 / `-0.0625` Hit@1 (`logic_2`). On Nexus `inventory`, `compact_gnn`/`auto` still places `checkoutClient.ts` #1 ahead of `inventoryService.ts` #2 and `orderController.ts` #3, and `locate_bug`'s 3rd excerpt followed a `top_paths[0]` caller (`CouponForm.tsx`) rather than `orderController.ts`.
5. **Aegis broad-NL `get_task_context` latency:** Increased from `226.80 ms` to `330.31 ms` p50 on 165K files (while `locate_bug_light` improved 64.8% from `550.96 ms` to `193.87 ms`).
6. **External live-agent & conformance checks pending:** Live OpenCode A/B tests must be run manually to confirm end-to-end token savings (MCP-level improvements do **not** prove cumulative LLM/IDE token savings). `@modelcontextprotocol/conformance@0.2.0` was not re-run because transport/auth layers did not change, and the 50K-file tier was cited from Phase 4F rather than freshly re-indexed.
7. **Token telemetry honesty:** Cumulative `ses.tot_b` / `cap_b` (`65,536` B soft advisory) measures OntoGraph MCP response bytes only, never LLM cache billing, reasoning tokens, or native IDE tool output, and never silently refuses needed evidence.

## 9. Git Status (pre-commit snapshot)

- Branch: `phase5a` (ahead of `main` at `b9109d1`, base `3aa4e63` synced with `origin/phase5a`).
- Scoped commit pending immediately after this report is saved (no push, no merge into `main`).

## 10. Acceptance Verdict

**`PASS_WITH_WARNINGS`**

All required engineering gates passed: zero regressions in lint/types/202 base tests, zero frozen artifact modifications, verified `auto` ranker selection and failure fallbacks in `.venv-ml`, measurably improved `pool_recall` (`0.9688 → 1.0`), `all_gold@10` (`0.9375 → 1.0`), and `multi_file_all_gold@10` (`0.8571 → 1.0`) on independent dev fixtures, 64.8% faster Aegis `locate_bug_light`, >100× faster explicit-path `get_task_context` on Nexus 170K, complete multi-file initial evidence bundle, EOF+SHA12 dedup with `force=true` recovery, bounded session accounting, and compact prompt overhead (1,236 chars / 413 est tok). Warnings are documented transparently in Section 8.

**STOP — Phase 5A complete. Awaiting explicit owner approval before pushing, merging into `main`, or starting another phase.**
