# Phase P — Root-Cause Analysis of Stage 1 Regressions (Root Causes A–F)

## Executive Summary

On Stage 1 bug-fixing tasks **T1** (`parsePgArray`) and **T2** (`inlineParams` + `escapeString`), released `ontograph-mcp==2.1.0` consumed **585,969** total tokens vs **352,608** native (**+66.18%**), **63,615** fresh input tokens vs **35,796** native (**+77.72%**), **160.50 s** wall time vs **113.04 s** native (**+41.99%**), **31** model requests vs **24** native (**+7**), and **48** tool calls vs **34** native (**+14**), with both arms achieving 2/2 PASS.

Six independent, causally verified root causes (A–F) explain 100% of this regression — plus one provider-side cache-eviction confounder explicitly separated from OntoGraph defects.

---

## Root Cause A — Wrong Function Selection & Anonymous Callback Hijack (P.7)

- **Observed Symptom (`B1`, `ses_d48d1c64effecQID8X0By2mox7`, Turn 1 `msg_2b72e4666001Z6jw495ZE1jRDM`):**
  - Rel-GATv2 GNN ranked `drizzle-orm/src/pg-core/utils/array.ts` **#1** correctly (`actual="compact_gnn"`).
  - Yet `locate_bug` delivered `array.ts:83-93` (`makePgArray.<anon@1746>`, the anonymous `.map` callback inside the **inverse** serializer `makePgArray`) as the `#1 [PRIMARY]` span instead of `parsePgArray` / `parsePgArrayValue`!
- **Exact Code Root Causes:**
  1. `src/ontograph/context_packing/selection.py` (`select_spans`): Awarded `enc_bonus = +1.5` to inner spans whose `body_concepts >= other["body_concepts"]` **without excluding `<anon>` callbacks**, letting `makePgArray.<anon@1746>` outscore its named enclosing function `makePgArray`.
  2. `selection.py` lacked calibrated compound-identifier boosts (`parsePgArray`) and action-verb disambiguation (`_READ_PARSE_VERBS` vs `_WRITE_FORMAT_VERBS`), so inverse operations mentioning shared domain terms (`string`, `array`, `escape`, `backslash`) competed equally with the buggy parsing function.
  3. `src/ontograph/context_packing/excerpts.py` (`fold_oversized_function`): Clipped oversized functions (like `SQL.buildQueryFromSourceParams` in `B2`) around `focus=1` instead of the query-matching line (`clip_focus`), hiding `mapInlineParam` / `inlineParams` at `sql.ts:302-323`.
- **Verified Causal Impact:** In `B1` Turn 2 (`msg_2b72e68bd001b9tpQ7gk2tjbDa`), the agent immediately issued a full native `read` of `array.ts` (`2,408 B`) plus `grep` (`1,221 B`) to find `parsePgArray`, turning a 1-call win into an extra turn + larger context prefix replayed across Turns 2–13.

---

## Root Cause B — Insufficient Edit-Ready Evidence on Compact Primary Files (P.8)

- **Observed Symptom (`B1` Turn 1–2; `B2` Turn 1–3):**
  - Even though `drizzle-orm/src/pg-core/utils/array.ts` is only **95 lines / 1,977 bytes**, `locate_bug` in default `balanced` mode (`4,800 B` cap) delivered fragmented spans + a `File Skeleton` + folded secondary noise (`3,376 B` total) rather than `[COMPLETE FILE, EDIT-READY]`.
  - In `B2` (`ses_d48d045d3ffeU1vOpaJA0fsfpH`), `locate_bug` delivered a folded fragment of `sql.ts:170-211` (`[PRIMARY, FOLDED]`) and omitted `mysql-core/dialect.ts` completely, forcing **8 native reads** across Turns 2–8 (`sql.ts`, `mysql-core/dialect.ts`, `singlestore-core/dialect.ts`, `pg-core/dialect.ts`, `sqlite-core/dialect.ts`).
- **Exact Code Root Causes:**
  1. `src/ontograph/mcp/handlers.py`: Gated generous whole-file expansion (`short_lines_prim=130, short_bytes_prim=2600`) behind `pol.max_bytes >= 8000` (`deep` only), forcing `balanced` (`4,800 B`) down to `short_lines_prim=25, short_bytes_prim=900`.
  2. `src/ontograph/context_packing/planner.py`: `_is_substantive_span` rejected concise 2–3 line dialect methods (`escapeString` is 3 lines in `mysql-core/dialect.ts:108-110` and `singlestore-core/dialect.ts:107-109`), and folded non-primary spans occupied secondary budget slots.
  3. **Client Edit-Safety Check (OpenCode v2.6.6):** Empirically verified from `B2` Turn 9 (`msg_2b730382a001nP5LzKSeOJrJLV`) that OpenCode does **not** require a raw native read before `edit` — the agent edited `sql.ts:309` immediately after `hook.native_read` replaced `sql.ts:302-323` with `[Already in context: ...]`. Thus rereads in `B1` and `B2` were caused by **incomplete/wrong MCP evidence**, not a client edit-permission barrier.

---

## Root Cause C — Redundant Cross-Dialect Exploration & Dense Cluster Crowding (P.9)

- **Observed Symptom (`B2`, `ses_d48d045d3ffeU1vOpaJA0fsfpH`, Turns 1–8):**
  - BM25 ranked all 3 target files in Top-3 (`#1 sql.ts`, `#2 singlestore-core/dialect.ts`, `#3 mysql-core/dialect.ts`).
  - After GNN + lifted PPR + path alignment, `mysql-core/dialect.ts` dropped from **#3 → #15**, disappearing from the Top-10 candidates delivered to `select_spans` and `planner`!
- **Exact Code Root Causes (Verified via 40-Slot Feature Dump):**
  1. **Dense Import Cluster Amplification:** In frozen 40-slot `features-v1`, slot 31 (`rel_import_data_touch`) was `1.0` for `singlestore-core/dialect.ts` and **12 `singlestore-core/*` files** imported by it (amplified by Rel-GATv2 message passing and lifted PPR), while `0.0` for `mysql-core/dialect.ts`. Five `singlestore-core/*` neighbors crowded out `mysql-core/dialect.ts`.
  2. **CamelCase Path-Token Drop (`src/ontograph/retrieval/lexical.py`):** `extract_query_path_tokens("MySQL")` ran camelCase splitting into `["my", "sql"]`, dropped `"my"` as a 2-letter stopword, and never retained the whole lowercased token `"mysql"`. Consequently `mysql-core/dialect.ts` received **`0.000`** query-path alignment bonus!
  3. **32-Token Truncation Bug (`src/ontograph/mcp/handlers.py`):** Novel-concept checks called `tokenize_query_terms(snippet)` which truncated snippets at `_MAX_QUERY_TERMS = 32`, blinding the planner to query terms appearing later in candidate bodies.
- **Distinction Between Necessary vs Redundant Reads in `B2`:** Reading `pg-core/dialect.ts` and `sqlite-core/dialect.ts` (`B2` Turn 3) was necessary to satisfy the prompt's regression requirement (*"PostgreSQL and SQLite standard string escaping must remain unchanged"*). Reading `sql.ts` twice and searching for `mysql-core/dialect.ts` across Turns 2–8 was redundant exploration triggered directly by missing `mapInlineParam` and missing `mysql-core/dialect.ts` in Turn 1.

---

## Root Cause D — Terminal Overcompression of Source-Inspection Commands (P.10)

- **Observed Symptom (`B4`, `ses_d48ca1c98ffekCyJ1anQjuE5OY`):**
  - Terminal hook modified **10/10** shell calls (`142,596 B → 16,063 B`), including compound/inspection commands (`cd drizzle-orm && sed ...`, `tsx -e ...` diagnostic checks, `git diff`/`grep` pipelines).
  - Stripping diagnostic/source lines caused `B4` to spend **13 requests / 324,584 tokens / 95.47 s** vs native `A4`'s **8 requests / 167,033 tokens / 48.01 s** (**+94.32%** tokens, **+98.83%** wall time) — including an unprompted `webfetch` (`10,407 B`) in Turn 9!
- **Exact Code Root Cause:** `src/ontograph/intelligence/adapters.py` relied on a shallow first-word regex (`SKIP_CMD_RE`) that only inspected the leading command token. Any `cd dir && sed ...`, `ENV=1 rg ...`, `for f in ...; do cat ...`, `git diff`, `git show`, `python -c`, or `node -e` bypassed the blacklist and was compressed (`15/18` false compressions in our P.16 ablation `V0`).

---

## Root Cause E — Fixed Per-Turn Prompt, Rule & Schema Overhead (P.11)

- **Observed Symptom (All Stage 1 `B1–B4` Turn 1 vs `A1–A4` Turn 1):**
  - Turn 1 input tokens were **+562 to +682 tokens higher** in every OntoGraph trial:
    - `A1` Turn 1 prompt: `6,310` vs `B1` Turn 1 prompt: `6,979` (**+669 tokens**)
    - `A2` Turn 1 prompt: `6,450` vs `B2` Turn 1 prompt: `7,012` (**+562 tokens**)
    - `A4` Turn 1 prompt: `6,649` vs `B4` Turn 1 prompt: `7,331` (**+682 tokens**)
  - Replayed across 13–18 turns, `+620 tokens × 15 turns = +9,300` unavoidable fixed tokens per session!
- **Measured Breakdown (v2.1.0):**
  - `AGENTS.md` (`generate_ide_rules("opencode")`): **`1,491 B`** (~373 tokens) — duplicated tool instructions, `budget="deep"` hints, CLI flags, and evidence markers.
  - `SERVER_INSTRUCTIONS`: **`523 B`** (~131 tokens) — duplicated rules already in `AGENTS.md`.
  - Compact `tools/list` JSON: **`1,763 B`** (within `<= 1,900 B` wire ceiling; compact 3-tool surface).
  - Total OntoGraph system overhead: `3,777 B` raw wire (`3,414 B` compact tool defs + instructions + rules).
- **Provider Cache Eviction Confounder (Separated Honestly):**
  - In `B1` Turn 5 (`msg_2b72ee2fd001AU6VKNR3erV7Dy`), provider-side KV-cache eviction dropped `cache.read` from `9,472 → 1,792` and spiked `fresh_input` to `16,969` (~15,000 extra fresh tokens in one turn). This was **not** caused by dynamic prefix mutation in OntoGraph (the prefix remained identical across Turns 1–4 and Turns 6–13 with 95%+ cache hit rate), but rather by the `24.19 s` pause during Turn 4 reasoning on the free-tier provider.

---

## Root Cause F — End-to-End Retrieval & Hook Latency (P.12)

- **Observed Symptom:** `B1` `locate_bug` took **`1,090.59 ms`**, `B2` `locate_bug` took **`692.77 ms`**, and `B1+B2` wall time was **+47.46 s** slower than native (`160.50 s` vs `113.04 s`).
- **Stage-Level `cProfile` Attribution (Proving GNN Was NOT the Bottleneck):**
  1. **Dominant wall-time driver (+45 s of +47.5 s):** The **+7 additional LLM turns** (`31` vs `24` requests × ~6.5 s/turn) caused by Root Causes A–C dominated end-to-end latency.
  2. **Cold-start MCP latency (`311 ms` wasted):** `numpy_gnn._gelu()` imported `scipy.special.erf` (transitively importing `scipy.linalg`), adding **`311 ms`** and `+12–40 MiB` RSS solely to compute `erf`! Actual Pure-NumPy Rel-GATv2 matrix math took only **`22–23 ms`**.
  3. **Warm MCP CPU bottlenecks (`~384 ms` wasted):** `select_spans` (`95–253 ms`), `tokenize_query_terms` called `425–1,051` times (`55 ms`), and `_field_mask` full-regex matching (`76 ms`).
  4. **Hook subprocess spawns (`~1.5–2.5 s/session`):** `ontograph.js` spawned a fresh Python subprocess (`~135 ms` each) on every `context_sync` and every preserved shell command (`cat`/`sed`/`grep`).
