# Phase 5E.1 Acceptance Report: Retrieval Intelligence and Investigation Efficiency Hardening

Verdict: **`PASS_WITH_WARNINGS`** (general-purpose retrieval, Level C subtoken indexing, zero-pool recovery, empty-pool ML short-circuit, and honest `NO_MATCH`/mismatch guidance implemented and verified on independent polyglot dev fixtures + Titan diagnostic replay + `100`–`50k` synthetic + `165k`/`170k` real indexes; `.venv-ml` lacks `pytest`, Level A Java/Go/Rust/C++/PHP extractors deferred to Phase 5F, and semantic embeddings deferred pending approval).

Branch: `phase5e1` (branched from `main` at `a9e5c1d`, which contains merged Phase 5E commit `16d8c2b`)
Date: `2026-12-23`

## 1. Deliverables Produced

- Contract: [phase05e1_retrieval_hardening.md](file:///home/loki/Code/OntoGraph/docs/contracts/phase05e1_retrieval_hardening.md)
- Root-cause audit & 5-ranker ablation: [phase05e1_root_cause_audit.md](file:///home/loki/Code/OntoGraph/reports/phase05/phase05e1_root_cause_audit.md)
- Independent dev fixture labels (outside indexed workspaces): [phase05e1_dev_tasks.json](file:///home/loki/Code/OntoGraph/eval/phase05e1_dev_tasks.json)
- Reproducible eval script: [evaluate_phase05e1_retrieval.py](file:///home/loki/Code/OntoGraph/scripts/evaluate_phase05e1_retrieval.py)
- Machine-readable receipts:
  - [phase05e1_dev_eval_before.json](file:///home/loki/Code/OntoGraph/reports/phase05/phase05e1_dev_eval_before.json)
  - [phase05e1_dev_eval_after.json](file:///home/loki/Code/OntoGraph/reports/phase05/phase05e1_dev_eval_after.json)
  - [phase05e1_scale_receipt.json](file:///home/loki/Code/OntoGraph/reports/phase05/phase05e1_scale_receipt.json)

## 2. Files Changed

- [lexical.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/lexical.py) — Conservative English inflection/derivation variants (`-ing`, `-ed`, `-ly`, `-al`, `-er`, `-tion`), stopwords (`though`, `seem`, `seems`, `seemed`, `almost`, `something`, `anything`, `everything`, `nothing`), Unicode-preserving `build_literal_safe_fts_expr`, `derive_recovery_prefixes`, and bounded literal-safe `run_fts_bm25_prefix_recovery`.
- [fts.py](file:///home/loki/Code/OntoGraph/src/ontograph/storage/fts.py) — `_extract_body_subtokens` in `prepare_fts_fields` (up to `512` unique CamelCase/PascalCase/snake_case/acronym subtokens appended to `body_tokens` only when AST `identifiers` is empty).
- [policy.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/policy.py) — `should_auto_broaden` allows one bounded recovery pass when `pool_size == 0` even if `fts_exhausted=True`.
- [service.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/service.py) — Zero-pool Channel D invokes `run_fts_bm25_prefix_recovery` (`limit=100`, `auto_broadened:zero_pool_prefix_recovery`); emits `diagnostic_anchor_query_mismatch` when a verified `stack_frame` anchor accompanies a multi-term query with `matched_term_fraction == 0.0`.
- [engine.py](file:///home/loki/Code/OntoGraph/src/ontograph/inference/engine.py) — Short-circuits `inputs.num_candidates == 0` before importing/loading LightGBM or PyTorch/GNN (`selection_reason="empty_candidate_pool_skipped_ml"`, `degraded=False`).
- [baseline.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/baseline.py) — Clear `NO_MATCH` message stating absence of matches is not proof of no defect and permitting native search fallback.
- [handlers.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/handlers.py) — Appends `no_reliable_candidate_not_proof_of_none` and `retry_concrete_terms_or_native_search` on `locate_bug` `NO_MATCH`.
- [packers.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/packers.py) — Omits misleading `cfg` paths from `pack_task_context` when `items == ()` and `status == "NO_MATCH"`.
- [symbols.py](file:///home/loki/Code/OntoGraph/src/ontograph/intelligence/symbols.py) — O(1) indexed check adds `level_c_lexical_only_check_native_search` on single-token `find_symbol` `NO_MATCH` when non-doc Level C files exist.
- [test_phase5e1_retrieval_hardening.py](file:///home/loki/Code/OntoGraph/tests/phase05/test_phase5e1_retrieval_hardening.py) — 7 unit, recovery, security, and MCP contract tests.

## 3. Before/After Independent Dev Suite (`10` tasks × `4` paraphrases = `40` queries, separate from Titan)

| Mode | Recall (any) | Zero-Cand | Hit@1 | Hit@5 | Hit@10 | MRR | nDCG@10 | MF Top-10 | p50 (ms) | p95 (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `weighted_bm25` BEFORE | `0.700` | `0.175` | `0.625` | `0.700` | `0.700` | `0.656` | `0.623` | `0.575` | `15.40` | `20.19` |
| `weighted_bm25` AFTER | **`0.825`** | **`0.100`** | **`0.700`** | **`0.825`** | **`0.825`** | **`0.752`** | **`0.734`** | **`0.725`** | `16.54` | `46.15` |
| `c1` BEFORE | `0.750` | `0.175` | `0.625` | `0.750` | `0.750` | `0.669` | `0.672` | `0.700` | `21.71` | `28.41` |
| `c1` AFTER | **`0.850`** | **`0.075`** | **`0.700`** | **`0.850`** | **`0.850`** | **`0.758`** | **`0.773`** | **`0.825`** | `23.55` | `62.35` |
| `light` BEFORE | `0.750` | `0.175` | `0.625` | `0.750` | `0.750` | `0.669` | `0.672` | `0.700` | `30.81` | `37.33` |
| `light` AFTER | **`0.850`** | **`0.075`** | **`0.700`** | **`0.850`** | **`0.850`** | **`0.758`** | **`0.773`** | **`0.825`** | `32.72` | `80.76` |
| `fast` (`lgb_tuned`) BEFORE | `0.750` | `0.175` | `0.550` | `0.700` | `0.750` | `0.625` | `0.644` | `0.700` | `36.29` | `49.26` |
| `fast` (`lgb_tuned`) AFTER | **`0.850`** | **`0.075`** | **`0.650`** | **`0.800`** | **`0.850`** | **`0.729`** | **`0.753`** | **`0.825`** | `39.11` | `168.85` |
| `graph` (`compact_gnn`) BEFORE | `0.750` | `0.175` | `0.575` | `0.750` | `0.750` | `0.644` | `0.660` | `0.700` | `40.72` | `50.12` |
| `graph` (`compact_gnn`) AFTER | **`0.850`** | **`0.075`** | **`0.650`** | **`0.850`** | **`0.850`** | **`0.738`** | **`0.763`** | **`0.825`** | `43.87` | `203.93` |

*(The `p95` increase reflects larger recovered candidate pools scored/packed — e.g., `pool=162` at `214.69ms` and `pool=97` at `203.93ms` — plus cold PyTorch load `4627.72ms` on the first non-empty query; empty-pool `graph` dropped from `1,304.72ms` to `0.016ms`.)*

Remaining `6/40` misses on `c1` are strictly zero-lexical-overlap paraphrases (`py_mutable_state` inflected, `go_concurrency_race` vague/terminology, `rs_boundary_panic` inflected/terminology, `php_logic_defect` terminology).

## 4. Titan Diagnostic Replay (Separate from Independent Dev Eval, `165,000` files, no re-indexing)

| Query | Mode | BEFORE | AFTER |
| --- | --- | --- | --- |
| `titan_orig_vague` | `light` / `fast` / `graph` | `NO_MATCH`, `pool=0`, `tr_rank=None` | **`WEAK_EVIDENCE`, `pool=2`, `tr_rank=1`** (`497.14`/`217.64`/`219.47 ms`) |
| `titan_run2_vague` | `light` / `fast` / `graph` | `NO_MATCH`, `pool=0`, `tr_rank=None` | **`WEAK_EVIDENCE`, `pool=2`, `tr_rank=1`** (`217.30`/`204.81`/`204.12 ms`) |
| `titan_precise` | `light` / `fast` / `graph` | `OK`, `pool=2`, `tr_rank=1` | **`OK`, `pool=2`, `tr_rank=1`** (`208.75`/`202.57`/`215.71 ms`) |

## 5. Scale, Latency, and Memory (`phase05e1_scale_receipt.json`)

| Fixture / Repo | Index (ms) | Cold Vague (ms) | Warm p50 (ms) | Warm p95 (ms) | Status | DB Size (MiB) |
| --- | --- | --- | --- | --- | --- | --- |
| `synth_100` | `96.7` | `3.47` | `3.20` | `4.35` | `NO_MATCH` | `0.55` |
| `synth_1,000` | `583.4` | `8.81` | `7.42` | `8.57` | `NO_MATCH` | `3.63` |
| `synth_10,000` | `5,943.8` | `13.90` | `7.20` | `9.57` | `NO_MATCH` | `34.39` |
| `synth_50,000` | `32,107.1` | `100.15` | `24.02` | `25.09` | `NO_MATCH` | `173.15` |
| `OntoGraph` (`584` files) | existing | `1,385.96` | `1,155.16` | `1,294.26` | `OK` (`pool=144`, `recovery=0`) | existing |
| `aegis-cloud` (`165k`) | existing | `625.73` | `55.03` | `89.09` | `OK` (`pool=2`, `top1=invoice_repo.py`) | existing |
| `nexus-commerce` (`170k`) | existing | `788.80` | `73.42` | `83.87` | `OK` (`pool=3`, `top1=inventoryService.ts`) | existing |
| `titan-polyglot` (`165k`) | existing | `38.24` | `40.07` | `52.67` | `WEAK_EVIDENCE` (`pool=2`, `recovery=2`, `top1=TenantRouter.java`) | existing |

Peak RSS: `363.27 MiB` across `100`–`10k` + real repos; `804.15 MiB` during `50k` index + query benchmark.

## 6. Verification Results

- `ruff check` (11 Phase 5E.1 Python files): `All checks passed!`
- `mypy` (11 Phase 5E.1 Python files): `Success: no issues found in 11 source files`
- `.venv/bin/pytest -q -rs`: **`229 passed, 10 skipped in 56.76s`** (10 pre-existing optional ML skips due to `torch`/`lightgbm`/`safetensors` absent in `.venv`).
- Standalone `.venv-ml/bin/python` verification (NOT pytest, since `.venv-ml` lacks `pytest`):
  - `verify_lightgbm_bundle` (`lightgbm_lambdamart_s42_tuned`): verified.
  - `verify_compact_gnn_bundle` (`126,151` params): verified.
  - `InferenceEngine` `auto` on Titan `Q_ORIG`: `actual_ranker="compact_gnn"`, `sel="auto_selected_compact_gnn"`, `status="WEAK_EVIDENCE"`, `tr_rank=1`.
  - Empty-pool `GRAPH` short-circuit: `actual_ranker="light_c1"`, `sel="empty_candidate_pool_skipped_ml"`, `rk_ms=0.016`, `gnn_loaded=False`, `lgb_loaded=False`.

## 7. Security and Frozen-Artifact Checks

- FTS5 prefix recovery strictly quotes ASCII alpha stems (`len >= 4`, max `8`, `LIMIT <= 250`); Unicode identifiers preserved safely inside double quotes.
- No new runtime dependencies, no remote calls, no model retraining, no schema/weight edits.
- Pre-existing `titan-polyglot`, `aegis-cloud`, and `nexus-commerce` indexes were never modified.
- `pyproject.toml`, `uv.lock`, `reports/phase03`, `docs/contracts/phase03*`, and `artifacts/` remain unchanged vs `main`.

## 8. Remaining Limitations & Recommendations

1. **Level A polyglot AST gap (Java/Go/Rust/C++/PHP):** Currently `SKIPPED` (lexical-only). Propose **Phase 5F** to add optional tree-sitter grammars and extractors with explicit user approval for new dependencies.
2. **Optional local semantic retrieval:** `6/40` independent dev paraphrases have zero lexical overlap. Recommend a separate approved experiment evaluating `bge-small-en-v1.5` INT8/ONNX strictly as an independent candidate-generation channel (leaving frozen slots `16..21` zero until retraining).
3. **`.venv-ml` lacks `pytest`:** 10 ML pytest tests remain skipped in `.venv`; standalone `.venv-ml` smoke checks passed, not full ML pytest coverage.
4. **`OntoGraph` `584`-file warm latency (`1,155 ms`):** Driven by `pool=144` graph projection/extraction on richly connected Python code (`recovery_added=0`), separate from Phase 5E.1 prefix recovery.
5. **90-session full-scale live evaluation not started:** Held back pending approval (along with OpenCode v2.6.6 Code Mode adoption decision from Phase 5E).
6. **Titan is now a development diagnostic case:** It must not be treated as held-out evaluation evidence going forward.
