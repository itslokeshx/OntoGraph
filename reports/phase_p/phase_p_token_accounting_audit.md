# Phase P — Independent Token Accounting Audit (P.4)

## 1. Objective & Verification Scope

Before comparing token consumption across Native OpenCode, released `ontograph-mcp==2.1.0`, and the Phase P optimized development wheel, we independently verified how **OpenCode v2.6.6** (`opencode.exe`) transforms provider usage fields from **`opencode/deepseek-v4.1-flash-free`** into SQLite persistence (`opencode.db`), streaming JSON events (`raw_events.jsonl`), and session exports (`session_export.json`).

## 2. Binary-Level & Schema-Level Verification

Direct inspection of the installed OpenCode v2.6.6 binary (`/home/loki/.nvm/versions/node/v26.15.1/lib/node_modules/@opencode/cli/bin/opencode.exe`) and the SQLite schema of `opencode.db` (`session_message`, `session_v2`, `session_part`) confirms the exact field mapping performed by OpenCode's usage normalizer:

| OpenCode Field | Provider Origin / Computation | Included Inside Another Field? |
| --- | --- | --- |
| `tokens.input` | `nonCachedInput` (fresh non-cached input tokens) | **No** — excludes `cache.read` and `cache.write` |
| `tokens.cache.read` | Prompt-cache hit tokens | **No** — disjoint from `tokens.input` |
| `tokens.cache.write` | Prompt-cache write tokens (`0` on DeepSeek V4.1 Flash Free) | **No** — disjoint from `tokens.input` |
| `tokens.output` | `visibleOutput = totalOutput - reasoningTokens` | **No** — excludes `tokens.reasoning` |
| `tokens.reasoning` | Chain-of-thought reasoning tokens | **No** — disjoint from `tokens.output` |
| `tokens.total` | Absent (`null` / omitted by provider adapter) | N/A |

### Empirical Proof from Stage 1 Sessions

1. **`tokens.input` excludes `tokens.cache.read`:**
   - In `A1` (`ses_d48d3af96ffeJVdK163XFS9JgQ`):
     - Turn 1 (`msg_2b72c59e1001hhoDnLEnKZAi51`): `input = 3,622`, `cache.read = 2,688` → total prompt `6,310`.
     - Turn 2 (`msg_2b72c65ba001Hjhru9SiKsCKPj`): `input = 454`, `cache.read = 6,272` → total prompt `6,726` (`+416` monotonic growth matching Turn 1 output + `1,096 B` shell tool output).
     - Turn 3 (`msg_2b72c6f00001CuP1vb63pzcnoW`): `input = 4,444`, `cache.read = 6,656` → total prompt `11,100` (`+4,374` monotonic growth matching Turn 2's three file reads totaling `12,008 B`).
   - If `input` already included `cache.read`, Turn 2's `input` (`454`) could never be smaller than `cache.read` (`6,272`).

2. **`tokens.output` excludes `tokens.reasoning`:**
   - In `A1` Turn 3 (`msg_2b72c6f00001CuP1vb63pzcnoW`): `output = 487`, `reasoning = 1,907` (`reasoning > output`).
   - Across `A1` total: `output = 2,240`, `reasoning = 3,415` (`reasoning > output`).
   - In `B1` Turn 4 (`msg_2b72e83ac001Sq4bfi25vM9oSo`): `output = 692`, `reasoning = 2,546` (`reasoning > output`).
   - In `B4` Turn 10 (`msg_2b736b605001JBmwQU2PNznhgT`): `output = 976`, `reasoning = 3,469` (`reasoning > output`).
   - Because `reasoning > output` on individual requests, `output` provably excludes `reasoning`.

3. **Verified Exact Accounting Formula:**
   ```text
   normalized_input           = fresh_input + cache_read + cache_write
   normalized_total           = normalized_input + output + reasoning
   total_excl_reasoning (ref) = normalized_input + output
   prompt_cache_read_ratio    = cache_read / normalized_input
   ```

## 3. Streaming Deduplication, Retries, Compaction & Child Sessions

- **1:1 Request Deduplication (`message_id`):** Every `step_finish` event in `raw_events.jsonl` maps 1:1 to a single assistant row in `opencode_db.session_message`. Summing `token_ledger.jsonl` (one row per distinct `message_id`) never double-counts streaming chunks.
- **3-Way Reconciliation:** Across all 8 Stage 1 trials (`A1–A4`, `B1–B4`), sums across `session_message` rows reconciled **byte-for-byte / integer-for-integer** (`0` discrepancy across all 5 token counters) against:
  1. `opencode_db.session_v2` aggregate columns (`tokens_input`, `tokens_cache_read`, `tokens_cache_write`, `tokens_output`, `tokens_reasoning`),
  2. `session_export.json` message objects, and
  3. `raw_events.jsonl` `step_finish` event totals.
- **Retries, Compaction & Child Sessions:** All 8 Stage 1 trials had `child_session_ids = []`, `time_compacting = null`, and zero dropped retry requests. Our Phase P harness preserves descendant traversal (`parent_id`) so any child sessions, retries, or compaction requests are attributed exactly once.

## 4. Provider Cache Eviction Caveat (Critical for Interpreting Fresh Input)

While the token accounting itself is 100% exact, **fresh input (`tokens.input`) is sensitive to server-side KV-cache eviction** on the free-tier inference endpoint:
- In Stage 1 `B1` Turn 5 (`msg_2b72ee2fd001AU6VKNR3erV7Dy`), immediately following Turn 4's `24.19s` reasoning generation, `cache.read` dropped from `9,472` down to `1,792` while `fresh_input` spiked to **`16,969`**.
- That single server-side cache miss contributed ~15,000 fresh tokens to `B1`'s `36,068` fresh total (without changing `normalized_input = 18,761`).
- Consequently, **both `normalized_total` (which is invariant to cache hit/miss shifts) and `fresh_input` (with cache-miss anomalies explicitly flagged)** must be reported together.

## 5. Verdict on Historical Stage 1 Measurements

**VERIFIED — ZERO DISCREPANCIES.** No correction or rewrite of Stage 1 historical token totals is required. All Phase P live benchmark trials use the exact same 3-way verified accounting schema.
