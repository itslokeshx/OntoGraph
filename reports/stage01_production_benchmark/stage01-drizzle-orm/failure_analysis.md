# Stage 1 Failure & Regression Analysis (`stage01-drizzle-orm`)

**Scope:** Diagnostic pilot of `ontograph-mcp==2.1.0` (Pure-NumPy `compact_typed_s42_full_v1` `Rel-GATv2` + compact Markdown MCP + `AGENTS.md` rules + OpenCode v2 `execute.after` terminal adapter) vs native OpenCode v2.6.6 on `drizzle-team/drizzle-orm` (`3bcb6a27ec1f4f1602aeeb0af2f5aec61010d72d`) using `opencode/deepseek-v4.1-flash-free`.

**Headline result:** OntoGraph **regressed on 3 of 4 matched tasks** (`T1`, `T2`, `T4`) and won only on `T3` (where it made `0` MCP calls and `0` GNN invocations). Overall:
- Aggregate normalized total tokens: **`1,076,467` (OntoGraph) vs `1,014,430` (Native) → `-6.12%` (`+6.12%` MORE tokens)**
- Median per-task total token reduction: **`-66.27%`**
- Aggregate fresh input tokens: **`116,016` vs `88,797` → `-30.65%` (`+30.65%` MORE fresh input)**
- Aggregate wall-clock time: **`391.20 s` vs `263.79 s` → `-48.30%` (`+48.30%` slower)**
- Aggregate terminal hook byte reduction: **`163,878 B → 25,098 B` (`-84.68%` raw shell bytes)** — proving **byte reductions do NOT automatically translate into provider token reductions.**

---

## 1. Confirmed Causes (Backed by Exact Sessions, Tool Calls & Telemetry)

### C1. Terminal hook over-compresses exploratory `sed`/`awk`/`grep`/`for` shell commands — blinding `B4` (T4: `+94.32%` tokens, `+98.83%` wall time)
- **Sessions:** `B4` (`ses_d48ca1c98ffekCyJ1anQjuE5OY`) vs `A4` (`ses_d48c87cf7ffetgOZWyyfc248k3`).
- **Evidence (`ontograph_telemetry.json`, `tool_calls.jsonl`):**
  - `hook.terminal` fired **10 / 10 times (`modified: true`)**, reducing `142,596 B → 16,063 B` (`-88.74%`).
  - It compressed the two `33.6 KB` `vitest --reporter=verbose` test runs cleanly (`33,577 B → 705 B` and `33,576 B → 789 B`).
  - **Root defect:** `SKIP_CMD_RE` inside `ontograph.js` (generated verbatim by `ontograph setup`) skips `cat|head|tail|jq|yq|...`, **NOT** `sed`, `awk`, `grep`, or shell `for` loops. Consequently, it squashed `B4`'s source-inspection commands:
    - Tool `#09` (`for f in $(grep -rl "isConfig" src)`): `20,214 B → 554 B`
    - Tool `#12` (`grep -rn -A25 -E "type .*DrizzleConfig|..."`): `23,468 B → 2,526 B`
    - Tool `#13` (`grep -rn -E "\b(cache|mode|connection|..."`): `9,908 B → 3,850 B`
    - Tool `#17` (`sed -n '1,160p' src/cache/core/cache.ts ...`): `2,980 B → 515 B`
    - Tool `#20` (`awk 'NR>=1 && NR<=80 {print NR ":" $0}' src/cache/core/cache.ts`): `2,078 B → 689 B`
  - **Downstream damage:** Deprived of the local file contents it asked for, `B4` escalated to **`webfetch` (tool `#21`)** downloading `https://raw.githubusercontent.com/drizzle-team/drizzle-orm/main/drizzle-orm/src/utils.ts` (`10,407 B`) from the internet, took **`13` turns / `25` tools** vs `A4`'s **`8` turns / `14` tools**, and burned **`6,761` reasoning tokens** (**5.6×** `A4`'s `1,197` reasoning tokens).
  - *(Note: `webfetch` was OpenCode's native tool, not OntoGraph making an outbound request.)*

### C2. `B1` invoked `compact_gnn` on a simple 1-file task, delivered the wrong function span, and triggered immediate native re-reading (T1: `+66.73%` tokens, `+122.86%` fresh input, `+39.63%` time)
- **Sessions:** `B1` (`ses_d48d1c64effecQID8X0By2mox7`) vs `A1` (`ses_d48d3af96ffeJVdK163XFS9JgQ`).
- **Evidence (`ontograph_telemetry.json`, `tool_calls.jsonl`):**
  - `locate_bug` fired (`actual="compact_gnn"`, `selection="auto_selected_compact_gnn"`, `degraded=false`, `ms=1090.59`, `bytes=3376`, `route="hybrid_retrieval"`).
  - **Right file, wrong span:** It returned `#1 drizzle-orm/src/pg-core/utils/array.ts:83-93 [PRIMARY, COMPLETE, EDIT-READY]` (`makePgArray`, **not** `parsePgArrayValue` / `parsePgNestedArray` at lines 1–75 where the bug lives!).
  - **Immediate re-read:** Tool `#02` called native `read` on `drizzle-orm/src/pg-core/utils/array.ts` (`2,408 B`); `hook.native_read` observed it (`raw_bytes=1977`) with **`modified: false`** (no deduplication/suppression).
  - **Extra churn:** `B1` spent `13` requests / `19` tool calls (`2` repeated reads, `6` edits, `4,723` reasoning tokens) vs `A1`'s `10` requests / `12` tool calls (`1` repeated read, `3` edits, `3,415` reasoning tokens).

### C3. `B2` got the exact #1 bug function from `compact_gnn`, yet still re-read the whole file region and all 5 dialects (T2: `+65.81%` tokens, `+40.46%` fresh input, `+45.00%` time)
- **Sessions:** `B2` (`ses_d48d045d3ffeU1vOpaJA0fsfpH`) vs `A2` (`ses_d48cefc31ffeddmuoCW86Aie5P`).
- **Evidence (`ontograph_telemetry.json`, `tool_calls.jsonl`):**
  - `locate_bug` fired (`actual="compact_gnn"`, `degraded=false`, `ms=692.77`, `bytes=4332`, `route="hybrid_retrieval"`).
  - Delivered `#1 drizzle-orm/src/sql/sql.ts:302-323 [PRIMARY, COMPLETE, EDIT-READY]` — the **exact** `mapInlineParam` defect!
  - Still, because the task also involved checking `escapeString` across 5 dialects (`mysql`, `singlestore`, `pg`, `sqlite`, `gel`) and surrounding `sql.ts` lines, `B2` immediately ran `grep` (`#03`) and native `read` on `sql.ts:220-360` (`#04`, `4,132 B`) plus all 5 dialect files (`#05`–`#09`).
  - `hook.native_read` did not suppress the overlapping `sql.ts` or `singlestore-core/dialect.ts` reads (`files_read_after_mcp: ["drizzle-orm/src/singlestore-core/dialect.ts", "drizzle-orm/src/sql/sql.ts"]`).
  - Overall `B2` used `18` requests / `29` tool calls (`3` repeated reads) vs `A2`'s `14` requests / `22` tool calls.

### C4. Turn-1 prompt overhead and shared prefix-cache busting on Arm B
- **Evidence (`token_ledger.jsonl` turn 1 for every pair):**
  - `T1`: `B1` Turn-1 prompt = `6,979` (`fresh=5,187, cache=1,792`) vs `A1` = `6,310` (`fresh=3,622, cache=2,688`) → **`+669` tokens, `+1,565` fresh**
  - `T2`: `B2` Turn-1 prompt = `7,012` (`fresh=5,220, cache=1,792`) vs `A2` = `6,450` (`fresh=3,890, cache=2,560`) → **`+562` tokens, `+1,330` fresh**
  - `T4`: `B4` Turn-1 prompt = `7,331` (`fresh=5,539, cache=1,792`) vs `A4` = `6,649` (`fresh=505, cache=6,144`) → **`+682` tokens, `+5,034` fresh (11×!)**
- **Explanation:** Injecting `AGENTS.md` + the `ontograph` MCP tool definitions adds ~560–680 tokens to every Turn-1 prompt and diverges from the provider's shared system-prompt prefix cache (capped at `1,792` cached tokens on `B1`/`B2`/`B4`, whereas native OpenCode hit `2,560`–`6,144` cached tokens on Turn 1).

### C5. `T3` token win (`-66.47%`) cannot be attributed to GNN/MCP localization
- **Sessions:** `B3` (`ses_d48cc5cb4ffeB9bOyGGrtW6p64`) vs `A3` (`ses_d48ce1826ffe1b98S3uXEpAlHI`).
- **Evidence:** `B3` made **`0` MCP tool calls and `0` GNN invocations** (`mcp.tools_list = 1` only). `hook.terminal` fired 4 times (`12,684 B → 6,404 B`, `-49.51%`). `B3` finished in `10` requests / `23` tools (`0` repeated reads) vs `A3`'s `22` requests / `33` tools, yet `B3` was **31.6% slower** (`135.24 s` vs `102.74 s`).

### C6. Acceptance-test harness flaw on `T3` (symmetric across both arms)
- Frozen `acceptance_tests/t3_accept.mts` used `assert.deepEqual` on `sqlToQuery(...)` expecting `{ sql, params }`, omitting the standard `typings: ['none']` property emitted by both `PgDialect.sqlToQuery` and `SQLiteSyncDialect.sqlToQuery`.
- **Both `A3` and `B3` failed the exact same 4 assertions** (`4/8` frozen → `PARTIAL`) and passed `475/475` regression tests.
- Under the separate, symmetric adjudicated check (`acceptance_tests/t3_adjudicated_sql_params_only.mts`, leaving frozen `t3_accept.mts` untouched), **both `A3` and `B3` passed `8/8` (`ADJUDICATED_PASS`)**.

---

## 2. Plausible Hypotheses (Not Yet Isolated by Controlled Ablations)

1. **Single-rep trajectory variance (`N=4` tasks, `1` rep/cell):** `A3` took `22` turns vs `B3`'s `10` turns (without `B3` calling MCP at all), and `B3` took `135.2 s` for `10` requests (`13.5 s/req`) vs `A3`'s `102.7 s` for `22` requests (`4.7 s/req`), pointing to meaningful LLM sampling variance and provider-side latency jitter on the free tier.
2. **Counterbalanced Turn-1 cache warmth on `T4`:** `B4` ran before `A4`; `A4` hit `6,144` cached tokens on Turn 1 (`fresh=505`), which partially amplified `fresh_input` contrast on `T4` (though Turn-1 total prompt size was still `+682` tokens larger for `B4`).
3. **Behavioral coupling between `AGENTS.md` and `B1`/`B2` vs `B3`/`B4`:** On `B1` and `B2` (bug-fix prompts), the model obeyed `AGENTS.md` and called `locate_bug` once; on `B3` (feature) and `B4` (explicit diagnostic shell commands), it skipped `locate_bug` entirely. Whether an even shorter/clearer rule prompt reduces Turn-1 overhead and unnecessary `locate_bug` calls requires a separate ablation.
4. **Why `locate_bug` delivered `makePgArray` instead of `parsePgArrayValue` in `B1`:** Likely lexical/structural scoring favored the exported `makePgArray` symbol mentioned first in the query (`"round-tripping values produced by makePgArray through parsePgArray"`), highlighting the need for multi-span / symbol-focused extraction when two functions in the same file are named.

---

## 3. Most Actionable Product Issues Discovered (No Fixes Applied)

1. **High priority — `ontograph.js` `SKIP_CMD_RE`:** Add read-only source-inspection commands (`sed`, `awk`, `rg`, `grep`? Or skip compression when `exit_code === 0` and stdout is raw source lines/numbered code excerpts!) so the terminal hook stops blinding agents and triggering `webfetch`/reasoning blow-ups.
2. **High priority — `locate_bug` span selection & multi-symbol queries:** When multiple symbols in the same file are referenced (`parsePgArray` + `makePgArray`), delivering only `makePgArray:83-93` forces an immediate full-file re-read.
3. **Medium priority — Native read dedup after `locate_bug`:** In `B1` and `B2`, `hook.native_read` logged overlapping file reads with `modified: false` — agents still re-read delivered files, turning MCP output into pure duplicate context.
4. **Medium priority — Turn-1 schema + `AGENTS.md` prefix overhead:** `+560` to `+680` tokens per Turn 1 plus shared-cache divergence hurts short tasks significantly.
5. **Pre-existing setup findings (from Stage 0/Gitea audit):** Global `~/.config/opencode/` pointed to `.venv-ml/bin/ontograph` instead of `/home/loki/.local/bin/ontograph`, and had no global OpenCode plugin installed.
