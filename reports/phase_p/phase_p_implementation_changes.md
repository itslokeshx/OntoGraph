# Phase P — Implementation Changes & Before/After Measurements (P.15)

- **Branch:** `perf/bug-localization-efficiency` (branched cleanly from `main` `9ae5661`)
- **Scope:** `12` source files under `src/ontograph/` (`+996 / -125` lines) + `1` new test file `tests/phase09/test_phase_p_bug_efficiency.py`.
- **Frozen Artifacts Untouched:** `reports/phase03/`, `docs/contracts/phase03*`, `artifacts/models/compact_typed_s42_full_v1/`, `src/ontograph/retrieval/features.py`, `OGCSR` ontology hash, `website/`, `src/ontograph/data/install_manifest.json`.
- **Production Control Untouched:** `/home/loki/.local/bin/ontograph` (`ontograph-mcp==2.1.0`) and `~/.config/opencode/`.
- **Wheel Size Comparison:** Published `v2.1.0` wheel `1,235,234 B` (`1.235 MB`) → Phase P dev wheel `1,242,588 B` (`1.243 MB`, `+7,354 B` / `+0.60%`, model-inclusive).

---

## File-by-File Changes (Ordered by P.15 Layers)

### 1. P15.2 — Conservative Terminal Source-Preservation & Hook Fast-Path
- **[`src/ontograph/intelligence/adapters.py`](file:///home/loki/Code/OntoGraph/src/ontograph/intelligence/adapters.py)** (`+528 / -74` approx; `602` diff lines total)
  - Added shell-aware `_split_shell_segments()` and `_strip_leading_wrappers()` handling `&&`, `||`, `;`, `|`, `&`, newlines, `ENV=val`, `sudo`/`env`/`time`/`timeout`, and shell loops (`for`/`while`/`until`).
  - Replaced shallow `SKIP_CMD_RE` blacklist with conservative source-inspection preservation (`_SOURCE_INSPECTION_CMDS`, `_GIT_INSPECTION_SUBCMDS`, `_INLINE_SCRIPT_RUNNERS`) + positive noisy-runner classification (`_POSITIVE_NOISY_CMDS`, `_POSITIVE_SUBCMD_RUNNERS`, `_POSITIVE_PY_MODULES`) + positive noisy-output classifier (`_is_high_confidence_noisy_output`, rejecting `_UNIFIED_DIFF_HDR_RE`, source dumps, and grep listings).
  - Preserved unconditional secret redaction whenever `_SECRET_HINT_RE` matches.
  - Updated `render_opencode_plugin_js()` with JS-side `splitShellSegments` + `shouldPreserveCmd` fast-bypass (0 ms for preserved commands) and `trackedCalls` / `confirmedCalls` Sets in `context_sync` to avoid redundant Python subprocess spawns.
  - **Before → After (P.16 `V0 → V1`):** Incorrect source-command compressions `15 / 18 → 0 / 18`; noisy test/compiler outputs compressed with errors preserved `6 / 6`; secret redaction `PASS`.
  - **Reversibility:** Self-contained within `adapters.py`.

### 2. P15.3 — Generalized Symbol Selection & Multi-Aspect Candidate Diversification
- **[`src/ontograph/retrieval/lexical.py`](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/lexical.py)** (`+10 / -3`)
  - `extract_query_path_tokens()` retains whole lowercased tokens (`mysql`, `singlestore`, `postgresql`, `graphql`, `fastapi`) alongside camelCase subwords.
  - Added ASCII fast-path `_variant_in_doc_fast` in `_field_mask()` for candidates `<= 2,048` chars.
- **[`src/ontograph/inference/engine.py`](file:///home/loki/Code/OntoGraph/src/ontograph/inference/engine.py)** (`+157 / -0`)
  - Added post-GNN structural `_diversify_top_candidates()` over the top-30 window: locks rank `#1` and direct anchors, and promotes strong lexical hits (`bm25_rank <= 10`) covering uncovered query path tokens over redundant weak-BM25 (`> 10`) neighbors in an already-represented directory cluster.
- **[`src/ontograph/context_packing/selection.py`](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/selection.py)** (`+120 / -30`)
  - Blocked `enc_bonus` on `<anon>` callbacks and penalized `<anon>` callbacks enclosed inside named functions (`-6.0` / `-3.0`).
  - Added generalized `_READ_PARSE_VERBS` vs `_WRITE_FORMAT_VERBS` role alignment (`±5.0`) with prose-gerund tie breaking, plus calibrated `+6.5` compound-identifier boost gated against opposing verbs.
  - Stopped force-folding spans `> 60` lines when `raw_est <= cap`.
  - Added precompiled regex `_fast_doc_tokens()` and `_strip_inline_comment()` fast-path.
- **[`src/ontograph/context_packing/excerpts.py`](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/excerpts.py)** (`+6 / -2`)
  - Centered `fold_oversized_function()` clipping around the highest-scoring query-matching line (`clip_focus`) rather than `focus=1`.
- **Before → After (P.16 `V1 → V2`):** Held-out 18-task `SymHit@1` `0.944 → 1.000`, `WrongSym` `0.056 → 0.000`; Drizzle T1/T2 `SymHit@1` `0.50 → 1.00`, `ImplInc` `0.50 → 1.00`; Drizzle T2 warm latency `449.5 ms → 361.0 ms` (-19.7%).

### 3. P15.4–P15.5 — Minimum Sufficient `[COMPLETE FILE]` Evidence & Fast Concept Matching
- **[`src/ontograph/mcp/handlers.py`](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/handlers.py)** (`+52 / -33`)
  - Enabled small-file `[COMPLETE FILE, EDIT-READY]` expansion (`short_lines_prim=130, short_bytes_prim=2600`) in Markdown `balanced` mode (`pol.max_bytes >= 3600`).
  - Passed `compound_identifiers` into `select_spans`.
  - Replaced `tokenize_query_terms(snippet)` (32-token truncation + heavy regexes) with `_fast_doc_tokens(...) & q_terms` across all 5 concept-extraction sites.
  - Improved `is_high_conf` (`whole_covers_q`).
- **[`src/ontograph/context_packing/planner.py`](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/planner.py)** (`+28 / -12`)
  - Permitted concise 2–3 line query-matching methods (`escapeString`) in `_is_substantive_span`.
  - Penalized folded non-primary spans (`-4.5`) and skipped folded spans in backfill.
  - Allowed rank `<= 3` non-folded novel-concept files under `hc_active`; added `0.35 * primary.base_score` floor for unconnected cross-file candidates.
- **[`src/ontograph/context_packing/graph_evidence.py`](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/graph_evidence.py)** (`+4 / -2`)
  - Switched concept extraction from `tokenize_query_terms` to `_fast_doc_tokens`.
- **Before → After (P.16 `V2 → V3`):** Drizzle T1 delivers `array.ts:1-95 [PRIMARY, COMPLETE FILE, EDIT-READY]` in 1 call (zero `File Skeleton`, zero folded noise); Drizzle T1 warm latency `414.5 ms → 278.4 ms` (-32.8%).

### 4. P15.6 — Compact Stable Prompt & Rules Overhead Reduction
- **[`src/ontograph/mcp/server.py`](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/server.py)** (`+6 / -6`)
  - Trimmed `SERVER_INSTRUCTIONS` from `523 B → 291 B` (-44.4%).
- **[`src/ontograph/mcp/client_configs.py`](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/client_configs.py)** (`+10 / -16`)
  - Trimmed OpenCode `AGENTS.md` rules from `1,491 B → 617 B` (-58.6%) and shortened cross-client templates cleanly (`<= 700 B` across all clients).
- **[`src/ontograph/context_packing/markdown_renderer.py`](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/markdown_renderer.py)** (`+3 / -2`)
  - Tightened verified-complete blockquote wording.
- **Before → After (P.16 `V3 → V4`):** Combined prompt overhead (`SERVER_INSTRUCTIONS + AGENTS.md + compact tools/list`) reduced from `3,414 B → 2,308 B` (**-32.4%**, saving ~276 tokens on every turn); real STDIO `tools/list` unchanged at `1,763 B` (`<= 1,900 B`).

### 5. P15.7 — SciPy-Free Pure-NumPy Rel-GATv2 Cold-Start Recovery
- **[`src/ontograph/inference/numpy_gnn.py`](file:///home/loki/Code/OntoGraph/src/ontograph/inference/numpy_gnn.py)** (`+15 / -2`)
  - Replaced `from scipy.special import erf` inside `_gelu()` with pure-NumPy float64→float32 Abramowitz & Stegun 7.1.26 approximation (`_erf_numpy_f32`).
  - Verified numerical parity: `max_abs_diff_vs_reference = 1.8e-7`, zero candidate rank changes across all fixtures.
- **Before → After (P.16 `V4 → V5` & isolated cold probe):**
  - `scipy_loaded`: `True → False`; `torch_loaded`: `False`.
  - Isolated Drizzle T1 cold call: **`932.31 ms → 607.44 ms`** (**-34.8%**, `-324.9 ms`).
  - Subprocess peak RSS: **`152.6 MiB → 140.5 MiB`** (**-12.1 MiB**).
  - Real STDIO MCP cold `locate_bug`: **`343.25 ms → 94.21 ms`** (**-72.6%**).
