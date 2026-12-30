# Phase P — Generalized Optimization Design & Architecture Tradeoffs (P.7–P.15)

## 1. Guiding Design Principles

Every Phase P optimization satisfies six strict engineering constraints:
1. **Zero overfitting:** No repository names, file paths, symbol names, or framework hacks anywhere in `src/ontograph/`.
2. **Frozen research invariants preserved:** Zero modifications to `reports/phase03/`, `docs/contracts/phase03*`, `artifacts/models/compact_typed_s42_full_v1/`, frozen 40-slot `features-v1`, or the `OGCSR` ontology hash.
3. **Local-first, CPU-only, zero external LLM calls, zero `torch` and zero `scipy` on the read path.**
4. **Trajectory-optimal evidence:** Optimize for the smallest *complete* multi-turn coding trajectory, not the smallest isolated MCP payload.
5. **Conservative safety:** Never suppress a native read after mutation; never compress uncertain or source-inspection shell output; always preserve secret redaction.
6. **Independently reversible modular changes** ordered per P.15 (`P15.1 → P15.8`).

---

## 2. Design of Each Optimization Layer

### Layer 1 (P15.2 / P.10): Conservative Shell-Aware Terminal Preservation
- **Module:** `src/ontograph/intelligence/adapters.py` (Python + generated `ontograph.js`)
- **Mechanism:**
  1. `_split_shell_segments()` splits compound commands on unquoted shell operators (`&&`, `||`, `;`, `|`, `&`, newline), and `_strip_leading_wrappers()` strips `ENV=val`, `env`, `sudo`, `time`, `nice`, `nohup`, `command`, `exec`, `timeout <dur>`.
  2. **Preserve by default** if any segment starts with a shell loop keyword (`for`, `while`, `until`), a source-inspection/search/diff command (`cat`, `sed`, `awk`, `head`, `tail`, `grep`, `rg`, `diff`, `find`, `nl`, etc.), `git` inspection subcommands (`diff`, `show`, `log`, `blame`, `grep`, `status`), or inline source-printing interpreters (`python -c`, `node -e`, `tsx -e`).
  3. **Positive noisy-runner identification:** Compress high-confidence test/build/compiler runners (`pytest`, `vitest`, `jest`, `tsc`, `cargo test/build`, `go test/build`, `npm/pnpm/yarn/bun test|build|install`, `python -m pytest|unittest|mypy|ruff`).
  4. **Positive noisy-output fallback (`_is_high_confidence_noisy_output`):** For unknown commands (e.g. `./custom.sh`), require explicit test/diagnostic/log markers (`FAILED`, `AssertionError`, `error TS\d+`, timestamps, `INFO/WARN`) AND reject unified diffs (`diff --git`, `@@ -... @@`), raw code dumps, and `file:line:` grep listings.
  5. **Secret redaction always active:** Even preserved commands run `ProductionRedactor` if `_SECRET_HINT_RE` matches.
  6. **Zero-latency JS fast-bypass:** Mirrored `splitShellSegments` + `shouldPreserveCmd` in `render_opencode_plugin_js()`, bypassing Python subprocess startup completely (`0 ms`) for preserved commands without secret hints.

### Layer 2 (P15.3 / P.7): Generalized Hierarchical Symbol Selection & Multi-Aspect Coverage
- **Modules:** `retrieval/lexical.py`, `inference/engine.py`, `context_packing/selection.py`, `context_packing/excerpts.py`
- **Mechanism:**
  1. **Whole Path-Token Preservation (`lexical.py`):** `extract_query_path_tokens()` preserves whole lowercased tokens (`mysql`, `singlestore`, `postgresql`, `graphql`, `fastapi`) alongside camelCase subwords so multi-capitalized acronyms are never lost to stopword filtering.
  2. **Post-GNN Structural Multi-Aspect Diversification (`engine.py`):** `_diversify_top_candidates()` operates on the top-30 ranked window after GNN + lifted PPR + path alignment:
     - Strictly preserves rank `#1` and all direct anchors (`explicit_symbol`, `stack_frame`, `path_mention`).
     - Promotes strong lexical hits (`bm25_rank <= 10`) that cover an **uncovered** query path token over weak-BM25 (`> 10`) neighbors belonging to an already-represented directory cluster (MMR / submodular aspect coverage).
  3. **Decoupled Symbol Relevance (`selection.py`):**
     - **Anonymous callback suppression:** Never award `enc_bonus` to `<anon>` symbols; penalize `<anon>` callbacks enclosed inside a named function (`-6.0` for `<= 80`-line enclosing functions, `-3.0` for larger).
     - **Action-verb role alignment:** Classify read/parse/decode verbs (`_READ_PARSE_VERBS`) vs write/format/encode verbs (`_WRITE_FORMAT_VERBS`), using prose gerunds (`parsing`/`decoding` vs `formatting`/`encoding`) to break ties when both families appear in a query. Award `+5.0` for aligned symbols and `-5.0` for opposing symbols.
     - **Calibrated compound-identifier boost (`+6.5`):** Awarded to exact compound identifier matches (`inlineParams`, `parsePgArray`) **only when not opposing** the query's unambiguous prose action verb.
     - **Avoid unnecessary folding:** Do not force-fold spans `> 60` lines when `raw_est <= cap`.
  4. **Query-Focused Folding (`excerpts.py`):** Center oversized function clipping on the highest-scoring query-matching line (`clip_focus`) instead of line 1 (`focus=1`).

### Layer 3 (P15.4–P15.5 / P.8, P.9, P.13, P.14): Minimum Sufficient Edit-Ready Evidence
- **Modules:** `mcp/handlers.py`, `context_packing/planner.py`, `context_packing/graph_evidence.py`
- **Mechanism:**
  1. **Complete Small Primary Files in Markdown Balanced Mode (`handlers.py`):** When `wire_format == "markdown"` and `pol.max_bytes >= 3600` (`balanced`), expand cohesive primary files (`<= 130` lines and `<= 2,600 B`) to `[PRIMARY, COMPLETE FILE, EDIT-READY]`, removing fragmented spans and redundant `File Skeleton` blocks.
  2. **Untruncated Fast Concept Matching (`handlers.py`, `graph_evidence.py`):** Replace `tokenize_query_terms(snippet)` (which truncated at 32 tokens and ran log-noise regexes) with `_fast_doc_tokens(f"{path} {name} {snippet}") & q_terms`.
  3. **Substantive Concise Sibling Methods & Clean Backfill (`planner.py`):** Allow concise 2–3 line query-matching methods (`escapeString`) in `_is_substantive_span`; penalize folded non-primary spans (`-4.5`) and exclude folded spans from backfill; permit rank `<= 3` non-folded novel-concept files under `hc_active`; enforce a `0.35 * primary.base_score` floor on unconnected cross-file candidates.

### Layer 4 (P15.6 / P.11): Stable Prompt & Rule Overhead Reduction
- **Modules:** `mcp/server.py`, `mcp/client_configs.py`, `context_packing/markdown_renderer.py`
- **Mechanism:**
  1. Compressed `SERVER_INSTRUCTIONS` (`523 B → 291 B`, -44.4%) and `generate_ide_rules("opencode")` (`1,491 B → 617 B`, -58.6%) while preserving deterministic tool ordering, compact `tools/list` (`1,763 B <= 1,900 B`), and every safety/evidence contract token.
  2. Removed duplicated instructions between `AGENTS.md` and MCP `SERVER_INSTRUCTIONS`.
  3. Tightened the verified-complete Markdown blockquote without altering line-range or completeness tags.

### Layer 5 (P15.7 / P.12): Cold-Start, Warm Retrieval & Hook Latency Recovery
- **Modules:** `inference/numpy_gnn.py`, `retrieval/lexical.py`, `context_packing/selection.py`, `intelligence/adapters.py`
- **Mechanism:**
  1. **Zero-SciPy Pure-NumPy `_gelu()`:** Replaced `scipy.special.erf` with Abramowitz & Stegun formula 7.1.26 computed in `float64` and cast to `float32` (`max_abs_diff = 1.8e-7` vs SciPy reference, 0 rank changes), removing `311 ms` cold import latency and `~12–40 MiB` RSS.
  2. **ASCII Fast-Path in `_field_mask()` (`lexical.py`):** `_variant_in_doc_fast` avoids full regex tokenization for candidates `<= 2,048` chars.
  3. **Fast Inline Comment Stripping & Tokenization (`selection.py`):** Precompiled regex + fast-path comment scan cuts warm `select_spans` CPU time by ~2×.
  4. **Stateful `context_sync` Gating (`ontograph.js`):** Track `trackedCalls` and `confirmedCalls` Sets in JS so `context_sync` spawns Python only when a tracked delivery transitions visibility state.

## 3. Tradeoffs Considered & Rejected
- **Forcing mandatory GNN bypass on easy queries (Rejected):** Per P.13, bypassing the GNN merely for latency would risk recall on ambiguous queries; GNN inference itself takes only `22–23 ms` once SciPy import is removed.
- **Replacing native `read` blindly with navigation-only stubs (Rejected):** Returning bare line numbers forces an immediate extra LLM turn (`+10K–20K` cached replay tokens) to read the file. Delivering `[COMPLETE FILE, EDIT-READY]` for compact files and complete functions for larger files avoids that turn completely.
- **Dense local embeddings / secondary LLM summarizer (Rejected):** Violates P.1 local-first CPU-only constraints and adds latency/download bloat.
