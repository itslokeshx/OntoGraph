# Phase P — Independent Session Forensics & Per-Request Timelines (P.3 & P.19)

This forensic audit reconstructs per-request token growth, tool activity, evidence sufficiency, and latency attribution across:
1. **Stage 1 Baseline Traces** (`~/Desktop/Testing/benchmark-artifacts/stage01-drizzle-orm/sessions/`): `A1`, `B1`, `A2`, `B2` (plus diagnostic notes on `A3/B3` and `A4/B4`).
2. **Phase P Six-Session Pilot Traces** (`~/Desktop/Testing/benchmark-artifacts/phase-p-bug-efficiency/sessions/`): `P1A`, `P1B`, `P1C`, `P2A`, `P2B`, `P2C`.

All token numbers are 3-way reconciled (`session_message` ledger == `session_v2` == `session_export.json`) under the verified OpenCode v2.6.6 formula (`fresh_input + cache_read + cache_write + output + reasoning`).

---

## Part I — Stage 1 Forensic Reconstruction (v2.1.0 vs Native)

### 1. Task T1 (`parsePgArray`): `A1` (`ses_d48d3af96ffeJVdK163XFS9JgQ`) vs `B1` (`ses_d48d1c64effecQID8X0By2mox7`)

**Earliest Divergence Point:** **Turn 1.** `B1` started with `6,979` prompt tokens vs `A1`'s `6,310` (**+669 fixed prompt tokens**). Worse, `B1` Turn 1's `locate_bug` (`1,090.59 ms`, `compact_gnn`, `3,376 B`) ranked `array.ts` `#1` but delivered `array.ts:83-93` (`makePgArray.<anon@1746>`) instead of `parsePgArray`/`parsePgArrayValue`. That forced `B1` Turn 2 to execute a full native `read` of `array.ts` (`2,408 B`) + `grep` (`1,221 B`) — meaning `B1` paid BOTH the `3,376 B` MCP payload AND the `2,408 B` native read, compounding across all 12 subsequent turns!

| Turn | A1 Fresh | A1 Cache | A1 Out+Reas | A1 Cumul | A1 Tools | B1 Fresh | B1 Cache | B1 Out+Reas | B1 Cumul | B1 Tools |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | --- |
| T01 | 3,622 | 2,688 | 73 | 6,383 | `shell(1,096B)` | 5,187 | 1,792 | 91 | 7,070 | `execute(locate_bug, 3,376B, 1,091ms)` |
| T02 | 454 | 6,272 | 194 | 13,303 | `read×3 (12,008B)` | 1,291 | 6,912 | 103 | 15,376 | `read(array.ts 2,408B)`, `grep(1,221B)` |
| T03 | 4,444 | 6,656 | 2,394 | 26,797 | `edit(61B)` | 1,347 | 8,192 | 123 | 25,038 | `read×3 tests (15,005B)` |
| T04 | 2,512 | 11,008 | 636 | 40,953 | `edit(61B)` | 5,979 | 9,472 | 3,238 | 43,727 | `edit×3 (183B)` (`24.19s` reasoning) |
| T05 | 742 | 13,440 | 207 | 55,342 | `shell×2 (2,291B)` | **16,969** | **1,792** | 240 | 62,728 | `shell(58B)` (**KV cache eviction!**) |
| T06 | 1,255 | 14,080 | 1,252 | 71,929 | `edit(61B)` | 343 | 18,688 | 133 | 81,892 | `shell(66B)` |
| T07 | 1,381 | 15,232 | 166 | 88,708 | `shell(58B)` | 261 | 18,944 | 123 | 101,220 | `shell(381B)` |
| T08 | 297 | 16,512 | 145 | 105,662 | `shell(408B)` | 273 | 19,200 | 1,429 | 122,122 | `edit(61B)` |
| T09 | 337 | 16,768 | 106 | 122,873 | `read(2,700B)` | 1,472 | 19,456 | 175 | 143,225 | `shell(972B)` |
| T10 | 1,140 | 17,024 | 482 | **141,519** | *(stop)* | 530 | 20,992 | 178 | 164,925 | `read(2,417B)` |
| T11–T13 | — | — | — | — | — | 2,416 | 67,072 | 1,545 | **235,958** | `edit×2`, `read`, `shell`, *(stop)* |

**Key Observations in T1:**
- **Confounder isolated:** `B1` Turn 5 (`msg_2b72ee2fd001AU6VKNR3erV7Dy`) suffered a provider-side KV-cache eviction after Turn 4's `24.19s` reasoning step (`cache.read` dropped `9,472 → 1,792`; `fresh_input` spiked to `16,969`). That accounts for ~15,000 of `B1`'s `+19,884` fresh-input delta, independent of OntoGraph.
- **OntoGraph-caused excess:** Wrong function (`makePgArray.<anon@1746>`) + fragmented file + `+669` fixed prompt tokens drove `+3` extra turns (`13` vs `10`) and larger per-turn context (`~23k` vs `~18k`), creating `+94,439` total tokens (`+66.73%`) and `+25.10 s` wall time.

### 2. Task T2 (`inlineParams` / `escapeString`): `A2` (`ses_d48cefc31ffeddmuoCW86Aie5P`) vs `B2` (`ses_d48d045d3ffeU1vOpaJA0fsfpH`)

**Earliest Divergence Point:** **Turn 1.** `B2` started `+562` prompt tokens above `A2` (`7,012` vs `6,450`). `B2` Turn 1 `locate_bug` (`692.77 ms`, `compact_gnn`, `4,332 B`) returned a `[PRIMARY, FOLDED]` fragment of `sql.ts:170-211` (missing `mapInlineParam` at `L302-323`) and omitted `mysql-core/dialect.ts` (dropped from BM25 `#3` to `#15`). Consequently, `B2` spent **8 turns** (`T01–T08`) exploring before its first edit on Turn 9, whereas `A2` reached its first edit on **Turn 5**!

| Phase | A2 (`14` turns, `49.69s`) | B2 (`18` turns, `72.05s`) | Delta |
| --- | --- | --- | --- |
| Turn 1 Prompt | `6,450` tokens (`3,890` fresh + `2,560` cache) | `7,012` tokens (`5,220` fresh + `1,792` cache) | `+562` tokens |
| Exploration before first edit | Turns 1–4 (`37,530` cum. tokens, `1` read + `8` shells) | Turns 1–8 (`108,819` cum. tokens, `1` MCP + `8` reads + `3` greps + `4` shells) | **`+4` turns, `+71,289` tokens** |
| First Edit Turn | Turn 5 (`edit×3`, `sql.ts` + both dialects) | Turn 9 (`edit×3`, `sql.ts` + both dialects; `hook.native_read` deduped `sql.ts:302-323`) | `+4` turns later |
| Post-Edit Verification | Turns 6–14 (`9` turns: `shell×7`, `write×1`, stop) | Turns 10–18 (`9` turns: `shell×9`, stop) | `0` extra turns |
| **Session Totals** | **`211,089` total / `19,612` fresh / `49.69 s`** | **`350,011` total / `27,547` fresh / `72.05 s`** | **`+138,922` (+65.8%), `+22.36 s`** |

- **Critical Proof:** Both `A2` and `B2` spent **identical post-edit turns (9 each)**! Literally 100% of `B2`'s `+4` turn regression occurred in Turns 1–8 because `v2.1.0` `locate_bug` missed `mapInlineParam` and `mysql-core/dialect.ts`.

### 3. Diagnostic Notes on Stage 1 `T3` & `T4`
- **`T3` (`A3` vs `B3`):** `B3` saved **66.47%** total tokens (`165,914` vs `494,789`, `10` vs `22` reqs) even with `gnn_invocation_count = 0`, illustrating that when OntoGraph eliminates exploratory turns, cached-replay savings are massive.
- **`T4` (`A4` vs `B4`):** `B4` regressed by **+94.32%** tokens (`324,584` vs `167,033`) and **+98.83%** wall time (`95.47 s` vs `48.01 s`) because `v2.1.0`'s terminal hook over-compressed `10/10` shell calls (`142,596 B → 16,063 B`), stripping diagnostic lines from `cd drizzle-orm && sed ...` and `tsx -e ...` and forcing `+5` extra turns (`13` vs `8`).

---

## Part II — Phase P Six-Session Live Pilot Forensics (Native vs v2.1.0 vs Optimized)

### 1. Task T1 (`parsePgArray`, Counterbalanced `A → B → C`)

| Metric | `P1A` Native | `P1B` v2.1.0 | `P1C` Optimized | Forensic Diagnosis |
| --- | ---: | ---: | ---: | --- |
| Session ID | `ses_d488fc329ffeRg8myUZEQDBOJM` | `ses_d488e0765ffeHKANc0fm05Vhrz` | `ses_d488c2aa3ffeEGML3r9ogFIgAK` | 3 unique fresh sessions |
| Turn 1 Prompt Tokens | `6,357` | `6,932` (`+575`) | **`6,722`** (`+365`) | **-210 tok/turn (-36.5%)** overhead vs v2.1.0 |
| MCP / GNN / Retrieval ms | `0` / `0` / N/A | `0` / `0` / N/A *(skipped MCP)* | **`1` / `1` / `616.75 ms`** | **-43.4%** retrieval time vs Stage 1 `B1` (`1,090.59 ms`) |
| Pre-edit Native Read of `array.ts`? | Yes | Yes | **NO (`0` pre-edit rereads!)** | `[COMPLETE FILE, EDIT-READY]` enabled direct editing! |
| Total Native Reads / Rep. Intervals | `5` / `0` | `3` / `0` | **`3` / `0`** | **-40% native reads** vs Native `P1A` |
| Terminal Hook Mods | `0` | `0` | **`0`** | `rg`, `git log`, `git diff`, `node -e` bypassed at 0 ms |
| Fresh Input Tokens | `17,276` | `18,306` | **`15,696`** | **Beat Native (-9.15%) & v2.1.0 (-14.26%)!** |
| Cached Input / Out / Reas | `201,472` / `2,615` / `2,717` | `135,040` / `2,475` / `5,883` | `219,904` / `2,864` / `5,783` | `P1C` had `+3,066` extra reasoning tokens on T4 |
| Total Tokens / Reqs / Wall | `224,080` / `15` / `62.40 s` | `161,704` / `10` / `85.84 s` | `244,247` / `14` / `76.51 s` | `P1C` used 1 fewer req than `P1A`, but larger early context + reasoning raised cached replay (`+9.0%` total) |
| Correctness | `PASS` (12/12) | `PASS` (12/12) | `PASS` (12/12) | All 3 preserved |

**Why `P1C` still took 14 turns despite 1-call localization:** After editing `array.ts` directly without reading it, `P1C` spent **6 post-edit turns** on test-runner discovery (`pnpm` absent on PATH → locating `./node_modules/.bin/vitest`), running an ad-hoc `node --experimental-strip-types` verification, and adding new unit tests to `tests/parsePgArray.test.ts`.

### 2. Task T2 (`inlineParams` / `escapeString`, Counterbalanced `B → C → A`)

| Metric | `P2A` Native | `P2B` v2.1.0 | `P2C` Optimized | Forensic Diagnosis |
| --- | ---: | ---: | ---: | --- |
| Session ID | `ses_d4887d16cffeFR06huMHPueYyo` | `ses_d488ac709ffez2ccl23sI2xPZN` | `ses_d48895709ffeecyoy0qT56fQ7T` | 3 unique fresh sessions |
| Turn 1 Prompt Tokens | `6,390` | `7,072` (`+682`) | **`6,789`** (`+399`) | **-283 tok/turn (-41.5%)** overhead vs v2.1.0 |
| MCP / GNN / Retrieval ms | `0` / `0` / N/A | `1` *(errored!)* / `0` / N/A | **`2` / `1` / `875.57 ms`** | `P2B` passed `paths:["."]` → `UNAUTHORIZED_PATH`; `P2C` localized all 3 files on Turn 1 |
| Native Reads / Rep. Intervals | `7` / `1` | `7` / `0` | `11` / `3` *(1 deduped!)* | `hook.native_read` deduplicated `sql.ts:302-323` on Turn 3 |
| Terminal Hook Events / Mods | `0` / `0` | `7` / **`7`** *(over-compressed!)* | `1` / **`1`** *(vitest only!)* | **0 false terminal compressions** in `P2C` vs `7` in `P2B` |
| Fresh Input Tokens | `22,659` | `30,652` | **`27,091`** | **-11.62% vs v2.1.0**, `+19.56%` vs Native |
| Cached Input / Out / Reas | `257,280` / `3,176` / `1,135` | `408,064` / `4,017` / `2,005` | `404,480` / `3,329` / `2,557` | `P2C` spent 11 turns searching tests & vitest path |
| Total Tokens / Reqs | `284,250` / `16` | `444,738` / `19` | `437,457` / `20` | `P2C` beat `P2B` (-1.64%), trailed `P2A` (+53.90%) |
| Raw Wall / Active Wall | `369.58 s` / **`58.62 s`**\* | `79.15 s` / `79.15 s` | `85.00 s` / `85.00 s` | \*`P2A` hit a **`310.95 s`** provider API stall between T07 and T08 |
| Correctness | `PASS` (12/12) | `PASS` (12/12) | `PASS` (12/12) | All 3 preserved |

**Three Newly Exposed Production Bottlenecks in `P2B` & `P2C`:**
1. **`P2B` `paths: ["."]` error:** DeepSeek guessed `paths: ["."]` in OpenCode Code Mode; `WorkspaceJail` rejected `"."` with `UNAUTHORIZED_PATH` instead of normalizing `"."` as workspace root (no scope filter).
2. **`P2C` folded sibling + `expand_context({ ids: [...] })` schema guess:** In `P2C` Turn 1, `SQL.buildQueryFromSourceParams [FOLDED]` consumed ~1.5 KB of the `4,800 B` balanced budget, pushing `#3 mysql-core/dialect.ts` into `Other Ranked Files` and prompting DeepSeek to guess `expand_context({ ids: ["exp_..."] })` (failing with `handle: Missing key` on Turn 2).
3. **Post-localization test-discovery floor (`11` of `20` turns in `P2C`):** Even after receiving exact bug locations on Turn 1, `P2C` spent 7 turns searching `drizzle-orm/tests`, `type-tests`, and `integration-tests` for `inlineParams`/`toQuery` tests (which live outside `drizzle-orm/tests`), plus 4 turns discovering `./node_modules/.bin/vitest` after `pnpm` failed. Native `P2A` happened to check `integration-tests` faster via `sed` in Turn 7, finishing in 16 turns vs 20.
