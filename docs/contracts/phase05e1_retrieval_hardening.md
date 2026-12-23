# Phase 5E.1 Contract: Retrieval Intelligence and Investigation Efficiency Hardening

Status: `IMPLEMENTED` (branch `phase5e1`, branched from `main` at `a9e5c1d`)
Scope: general-purpose, repository-agnostic retrieval, lexical normalization, Level C subtoken indexing, bounded zero-candidate recovery, empty-pool ML short-circuit, and honest MCP `NO_MATCH`/mismatch guidance.

## 1. Hard Invariants (Unchanged)

- Frozen 40-slot feature schema (`FEATURE_SCHEMA_DIGEST` = `1347d8e6ea62edae0af02394c5b8e55cfff2b26488c85db3ce6ce3fb95552bb2`) untouched.
- Disabled feature slots `(16, 17, 18, 19, 20, 21, 39)` remain strictly zero; zero semantic slot activation.
- Trained model weights, `artifacts/`, `reports/phase03/`, `docs/contracts/phase03*`, `pyproject.toml`, and `uv.lock` untouched.
- Zero new runtime dependencies, zero external LLM calls, zero remote embeddings, zero indexed code execution.
- Zero repository-specific, Titan-specific, filename-specific, symbol-specific, or domain-specific hardcodes in `src/`.
- Existing Phase 5A fixes (stopwords, exact/subtoken doc matching, `.log` classification, SQLite `+kind` hints, `locate_bug` multi-file bundle, EOF/`sha12` dedup, session ledger) preserved.
- Workspace isolation, secret redaction, `"untrusted": true`, and read-only guarantees preserved.

## 2. Behavioral Contracts

1. **Conservative morphological normalization (`src/ontograph/retrieval/lexical.py`):**
   - `expand_query_morph_variants` preserves original tokens first and adds conservative ASCII lowercase/TitleCase variants for plural (`-s`/`-es`/`-ies`), verb/participle (`-ing`/`-ed`), adverbial/adjectival (`-ly`/`-al`), agentive (`-er`, excluding `server`/`caller`/`helper`), and nominal (`-tion`). CamelCase identifiers, ALL-CAPS acronyms, error codes, digits, and short tokens (`len < 4`) are left untouched.
   - `build_literal_safe_fts_expr` preserves full Unicode alphanumeric/underscore tokens (`ch.isalnum() or ch == "_"`) while quoting every literal to block FTS5 injection.
   - Low-information stopwords added: `though`, `seem`, `seems`, `seemed`, `almost`, `something`, `anything`, `everything`, `nothing`.

2. **Bounded zero-candidate prefix recovery (`src/ontograph/retrieval/lexical.py`, `policy.py`, `service.py`):**
   - `should_auto_broaden` permits one recovery pass when `pool_size == 0` even when `fts_exhausted=True` (previous code blocked all `pool_size == 0` recovery).
   - `run_fts_bm25_prefix_recovery` derives at most 8 ASCII alphabetic stem prefixes (`len >= 4`, stripped from real English suffixes), emits literal-safe `"stem"*` OR expressions, enforces a bounded SQLite `LIMIT <= 250` (no full-table scan), and tags `degraded` with `auto_broadened:zero_pool_prefix_recovery`.

3. **Level C compound-identifier subtoken expansion (`src/ontograph/storage/fts.py`):**
   - When `prepare_fts_fields` indexes a file with empty AST `identifiers` (all Level C languages: Java, Go, Rust, C, C++, PHP, etc.), `_extract_body_subtokens` extracts at most 512 unique CamelCase/PascalCase/snake_case/acronym subtokens and appends them to `body_tokens`. `ident_tokens` remains strictly empty so AST-derived field semantics stay unchanged.
   - Pre-existing cached indexes remain read-only and valid without mandatory re-indexing.

4. **Empty-pool ML short-circuit (`src/ontograph/inference/engine.py`):**
   - When `inputs.num_candidates == 0`, `InferenceEngine.rank` returns immediately with `actual_ranker="light_c1"`, `degraded=False`, `selection_reason="empty_candidate_pool_skipped_ml"`, without importing or loading `torch`/`lightgbm` bundles.

5. **Honest `NO_MATCH`, Level C, and mismatch guidance (`baseline.py`, `handlers.py`, `packers.py`, `symbols.py`):**
   - `NO_MATCH` in `assess_evidence_strength` and `handle_locate_bug` emits `no_reliable_candidate_not_proof_of_none` and instructs callers to retry once with concrete terms or fall back to native search (never implying no defect exists).
   - When a verified `stack_frame` anchor accompanies a multi-term symptom query (`>= 2` terms) with `matched_term_fraction == 0.0`, `RetrievalService` records `diagnostic_anchor_query_mismatch` without weakening the real stack-frame anchor.
   - `pack_task_context` omits `cfg` from `paths` when `items == ()` and `status == "NO_MATCH"`.
   - `find_symbols_detailed` performs an O(1) indexed check on `NO_MATCH` for single-token queries and emits `level_c_lexical_only_check_native_search` when non-doc Level C files exist.
