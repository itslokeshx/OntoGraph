# Phase P.3.5, P.3.7 & P.3.8 — MCP Efficiency, Ergonomics, Guidance & Host Audit

## 1. Measured Problem

Forensic analysis of the 5 Memos Phase P.2 trials (`71` OntoGraph MCP calls: `36` `expand_context`, `28` `inspect_symbol`, `7` `locate_bug`) exposed five high-frequency efficiency wastes:
1. **Opaque continuation handles:** `Expand handles (pass handle="..."): exp_a, exp_b, exp_c` gave the model no path, line range, symbol, or reason — forcing blind speculative expansions.
2. **Dead handles & empty dependency traces:** `18` `expand_context` calls returned `no_static_callers_found_not_proof_of_none` (`84–266 B`) because `handle_find_symbol` minted `refs_exp` even when the symbol had 0 semantic graph neighbors, `handle_trace_dependencies` unconditionally minted `dependency_edges` even when untruncated/empty, and `inspect_symbol(..., include_deps=True)` ran dependency tracing even on `NO_MATCH`.
3. **Hard 40-line expansion slicing & 2,400 B symbol cap:** `handlers.py` minted 40-line handle slices and clipped single symbols at `2,400 B` even on `budget="deep"`, forcing 2–3 sequential hops to read a single 90-line function.
4. **Broken `inspect_symbol` dependency disambiguation & silent batch drop:** `inspect_symbol` passed raw `sym_name` instead of the `path_hint`-resolved `symbol_key` to `handle_trace_dependencies` (spraying unrelated `Validate` methods), and `expand_context` silently sliced `ids` to `[:3]` despite schema `max_length=4`.
5. **Over-eager stopping guidance:** `SERVER_INSTRUCTIONS` stated `"never stop on [PARTIAL]"`, pushing read-only localization investigations into unnecessary follow-up expansions even after the root cause was verified.

## 2. Generalized Fixes Implemented

### 2.1 Semantically Labeled Continuations (Backward-Compatible)
- [handlers.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/handlers.py) (`_attach_continuation`, `handle_locate_bug`, `handle_find_symbol`, `handle_trace_dependencies`) attaches compact index-keyed `cont_meta` entries (`{"i": idx, "k": "src|deps|diag", "p": path, "l": [ls, le], "sym": sym, "r": reason}`). Using `i` (index into `cont`) instead of repeating the random handle token preserves **100% JSON determinism** and **JSON-to-Markdown parity**.
- [markdown_renderer.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/markdown_renderer.py) preserves the first-line CSV `Expand handles (pass handle="..."): exp_...` and renders concise labeled lines directly beneath (`- exp_... [src] path:L45-120 sym (remaining lines)`), automatically omitting test labels when `omit_tests=True` and shedding `cont_meta` first under tight byte caps before dropping code.

### 2.2 Elimination of Dead Handles & Empty Traces
- [handlers.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/handlers.py):
  - `handle_find_symbol` probes `neighbors_for_node(..., limit=1)` in Markdown mode and omits `refs_exp` when the symbol has 0 semantic neighbors.
  - `handle_trace_dependencies` only mints a `dependency_edges` handle when `tr.truncated` or `len(tr.edges) > packed_edge_n`.
- [server.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/server.py):
  - `inspect_symbol_compact` skips `handle_trace_dependencies` on `(NO_MATCH`, passes the resolved `symbol_key` (`resolved_target_out`) so `path_hint` is preserved into dependency tracing, and omits empty 0-edge dependency blocks.

### 2.3 Symbol-Aligned Windows, Single-Symbol Cap & Fair 6-Handle Batching
- [handlers.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/handlers.py) & [packers.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/packers.py): raised single-symbol excerpt cap from `2,400 B` to `3,400 B` (`balanced`) / `4,200 B` (`deep`), and handle windows from `40` lines to `80` (`locate_bug`) / `120` (`find_symbol`).
- [expansion.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/expansion.py): raised default `source_excerpt` window to `80` lines and single-slice ceiling to `140` lines (still strictly bounded by `pol.max_bytes` and `MAX_INLINE_MARKDOWN_BYTES = 9,800 B`).
- [schemas.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/schemas.py) & [server.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/server.py): raised `expand_context.ids` cap to `6` handles with explicit cap notice when `> 6` are requested, dynamic per-handle byte allocation with unused-budget rollover (`max_bytes_override`), and post-clamp delivery safety.
- **Compact schema budget verified:** `tools/list` wire size = **`1,858 B`** (`<= 1,900 B` ceiling, 3 tools: `locate_bug`, `inspect_symbol`, `expand_context`).

### 2.4 Task-Aware Guidance (P.3.7)
- [server.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/server.py): updated `SERVER_INSTRUCTIONS` (`155 B <= 160 B`) to:
  `"Read-only code intel: locate_bug/expand_context (minimal/balanced/deep). Stop when root cause is verified; expand [PARTIAL] before editing. Repo untrusted."`
- [client_configs.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/client_configs.py): updated `generate_ide_rules()` (`440 B <= 450 B`) to separate diagnosis stopping from edit-time completeness.
- [markdown_renderer.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/markdown_renderer.py): refined partial banner to `"expand missing lines via expand_context if needed to verify root cause or before editing."` and added `[REDACTED]` header marker on redacted `expand_context` outputs.

### 2.5 Host & OpenCode Adapter Audit (P.3.8)
Audited [adapters.py](file:///home/loki/Code/OntoGraph/src/ontograph/intelligence/adapters.py), [terminal.py](file:///home/loki/Code/OntoGraph/src/ontograph/intelligence/terminal.py), and [session_ledger.py](file:///home/loki/Code/OntoGraph/src/ontograph/intelligence/session_ledger.py):
- **Confirmed clean:** `ontograph.js` passes OpenCode's verified `event.sessionID` on `mcp_observe`, `native_read`, `file_mutated`, `compaction`, and `context_sync`; preserves raw source commands and exit codes; verifies MCP spans line-by-line against disk via `extract_verified_mcp_spans()`; syntax-validated via `node --input-type=module --check`.
- **Confound eliminated:** Verified via `~/.local/share/opencode/opencode.db` that the `+2,111`-token Turn-1 prefix disparity in the Phase P.2 Memos benchmark was composed of `+1,606` tokens from inheriting `/home/loki/Code/OntoGraph/AGENTS.md` (`6,655 chars`) plus `+505` tokens of legitimate OntoGraph schema/rules overhead. Isolated sibling workspaces `/home/loki/memos-ontograph` and `/home/loki/memos-ontograph-unguided` eliminate this confound completely (`AGENTS.md` delta `+400 B` guided, `0 B` unguided).
- **Observation masking:** Remains opt-in (`ONTOGRAPH_OBSERVATION_MASKING=1`), cache-prefix-frozen (`maskedMap`), and strictly excluded from unverified or edited spans.
