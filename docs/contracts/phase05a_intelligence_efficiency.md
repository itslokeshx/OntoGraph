# Phase 5A Implementation Contract — Intelligence, Retrieval & MCP Investigation Efficiency

Status: Implemented on branch `phase5a` (builds on `3508d91`, `dc69ba8`, `1fdf40d`, and `3aa4e63`; pre-merge into `main`; pending owner review and live OpenCode A/B verification).

## Scope & Preserved Guarantees

1. **Preserve prior verified work:** semantic-default traversal, canonical `symbol_key` handles, unified `BudgetedExpansionStore`, `find_symbol` `query` alias, dynamic `auto` default (`compact_gnn -> lgb_tuned -> light_c1`), dedicated CPU-only `.venv-ml`, principal-isolated interval `_sent` tracking, symlink-safe `resolve_ontograph_executable()`.
2. **Frozen invariants:** 40-slot `features-v1` schema, ontology hash, trained model weights, held-out test datasets, and Phase 3 frozen evaluation receipts remain untouched. No retraining, no new dependencies, no external LLM/embedding/network service, no repository-specific hardcoded terms, no code execution from indexed repos.
3. **Prior `opencode.json` / `opencode.json.bak` (`6e2abfc`):** untouched pending explicit owner approval.

## Deliverables

1. **General Retrieval Precision (zero re-indexing, zero schema bump):**
   - Expand `_STOPWORDS` with standard English grammar/function words and adverbs (excluding code identifiers and verbs like `request`, `error`, `get`, `set`, `put`, `post`, `delete`, `place`).
   - Add conservative query-time English plural-to-singular morphological expansion in `build_literal_safe_fts_expr()` and `run_fts_bm25()` (preserving original term and guarding `ss`/`us`/`is`/`os`/`as`/`ics` and singular technical nouns).
   - Replace substring `qt in low_val` matching in `run_fts_bm25()` with exact token/subtoken matching (camelCase + snake_case split) on returned `limit` rows only.
   - Classify `.log` alongside non-code text/doc artifacts in `is_doc_path()` (`secondary_band=1` when `include_docs=False`; still reachable with `include_docs=True` or after code files).
   - Add `exhausted: bool` to `LexicalSearchOutput` so `should_auto_broaden()` skips duplicate FTS5 scans when the first query already exhausted the corpus.
   - Apply SQLite `+kind` index hints in `resolve_exact_anchors()`, `_collect_symbol_hits()`, `_fetch_file_node_ids_for_paths()`, `_load_nodes_for_files()`, and `build_graph_projection()`, skip redundant path-fragment FTS5 scans when `query` equals an explicit path, and replace the full-table `LOWER(path) LIKE` `related_tests` scan with indexed `fts_files` `path:` lookup.
2. **Dynamic Auto Ranking (unchanged model weights & schema):**
   - Keep `auto` default (`compact_gnn -> lgb_tuned -> light_c1`), explicit `graph`/`fast`/`light` overrides, and `allow_gnn`/`max_gnn_nodes`/`max_gnn_edges` controls.
   - Do not run multiple models per query in production; run multi-model comparisons strictly in offline evaluation scripts.
   - Never fabricate calibrated confidence scores or arbitrary thresholds from raw logits.
3. **Sufficient Initial `locate_bug` Investigative Evidence Bundle:**
   - Under `balanced`/`deep` (or numeric budget `>= 1,200` est tokens), attach bounded complete function/method bodies (preferring frame-line or query-relevant `SYMBOL` nodes, else short full file) for top ranked suspects plus up to 1 directly connected semantic caller/callee candidate from the pool.
   - Include compact semantic `edges` (`[src_sym, src_p, rel, dst_sym, dst_p, ev]`, excluding `CONTAINS`/`CO_CHANGE`, marking confirmed `"c"` vs inferred `"i"`), confirmed graph `tests` (`ev: "c"`), and concise `lim` notes distinguishing `complete` vs `partial` excerpts and static-only limits.
   - Never fabricate root causes or claim a bug is solved because a function body is complete.
   - Shed secondary excerpts, edges/tests, and primary excerpt gracefully before dropping suspect items or diagnostics; suppress continuation handles only for files whose `complete: true` excerpt survived packing.
4. **MCP Tool Efficiency & `find_symbol` Recovery:**
   - Add `multi_term_query_use_single_symbol_or_get_task_context` note when `find_symbol` returns `NO_MATCH` on whitespace-separated multi-term input.
   - Tighten `SERVER_INSTRUCTIONS` and tool descriptions concisely (`< 1,800` chars total) to steer single-shot `locate_bug` for bugs, `get_task_context` for implementation, `get_codebase_context` for architecture, single-identifier `find_symbol`, targeted `trace_dependencies`/`expand_context`, and stopping once evidence suffices.
5. **Session-Aware Deduplication & Cumulative Evidence Accounting:**
   - Key state strictly by server-derived `(workspace_id, snapshot_id, principal_id or "")` — never trusting client-supplied session strings for isolation.
   - Track delivered file line intervals with `sha256[:12]` content hashes (invalidating `already_sent` automatically if content changes), delivered symbol/edge keys, handle tokens, `unique_evidence_bytes`, `repeated_evidence_bytes`, `expansion_calls`, `tool_calls`, and `delivered_bytes_total` in bounded LRU+TTL storage.
   - Deduplicate `get_task_context(include_excerpts=True)` against already-delivered intervals and add optional `force: bool = False` for compaction recovery (keeping `expand_context(force=true)` intact).
   - Expose honest non-sensitive `ses` telemetry in `get_index_status` with a soft advisory ceiling (`65,536` B default) — never silently refusing required evidence and never claiming control over external LLM/IDE billing or context.
6. **Reproducible Verification & Acceptance Report:**
   - Independent 16-task, 8-category synthetic development evaluation suite (`scripts/evaluate_phase05a_intelligence.py`) with before/after JSON receipts.
   - Read-only `nexus-commerce` (~170K files) and `aegis-cloud` (~165K files) diagnostic ablation and latency receipts (keeping repo files, caches, and `ground_truth_manifest.json` untouched).
   - Scale measurements across 100 / 1,000 / 10,000 / 50,000-file fixtures where practical (bounded temp caches).
   - Final report written to `reports/phase05/phase05a_intelligence_acceptance.md`.
