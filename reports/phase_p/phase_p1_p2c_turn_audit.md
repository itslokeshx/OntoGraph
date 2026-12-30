# Phase P.1 — Forensic Audit of All 20 Turns in `P2C` (Necessary vs Avoidable Requests)

- **Audited Session:** `P2C-opt-T2` (`ses_d48895709ffeecyoy0qT56fQ7T`, Phase P Optimized Wheel, Drizzle ORM `T2`)
- **Session Totals:** `20` model requests, `437,457` normalized total tokens (`27,091` fresh input, `404,480` cached read, `3,329` output, `2,557` reasoning), `85.00 s` wall clock, `PASS` (`12/12` acceptance).

---

## 1. Complete Turn-by-Turn Classification

| Turn | Elapsed | Dur (ms) | Fresh | Cache | Out+Reas | Turn Total | Tools Executed | Category | Classification & Root Cause |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- | --- |
| **T01** | +0.0 s | 3,457 | 4,997 | 1,792 | 75 | 6,864 | `execute(locate_bug, 4,105 B)` | Localization | **NECESSARY** — Core localization (`sql.ts:302-323`, `singlestore-core/dialect.ts:107-109`, ranked `#3 mysql-core/dialect.ts`). |
| **T02** | +3.7 s | 3,276 | 1,437 | 6,656 | 227 | 8,320 | `execute(expand_context {ids:[...]})` (ERR), `grep(escapeString)`, `read(sql.ts:290-369, deduped)` | Post-loc error / reread | **AVOIDABLE** — Caused by (a) `[FOLDED]` `buildQueryFromSourceParams` triggering `expand_context`, (b) `ids` vs `handle` schema mismatch, and (c) `#3 mysql-core/dialect.ts` dropped by `cap_bug_markdown_doc` Pass 2. |
| **T03** | +7.1 s | 4,163 | 1,245 | 8,192 | 448 | 9,885 | `read(pg/sqlite/gel/mysql/singlestore dialects)`, `grep(inlineParams\|escapeString)` | Cross-dialect check | **PARTIALLY NECESSARY** — Checking `pg-core`/`sqlite-core` was required by prompt regression constraint; rereading `mysql`/`singlestore` and grepping for tests were avoidable. |
| **T04** | +11.3 s | 2,842 | 2,063 | 9,728 | 174 | 11,965 | `read(sql.ts:140-304, 5,597 B)` | Folded reread | **AVOIDABLE** — Agent manually read the full body of `buildQueryFromSourceParams` after seeing its `[FOLDED]` stub in T01. |
| **T05** | +14.2 s | 3,564 | 2,026 | 11,776 | 338 | 14,140 | `grep(drizzle-orm)`, `grep(type-tests)`, `ls integration-tests` | Test hunting | **AVOIDABLE** — Hunting for unit tests without knowing `drizzle-orm/tests` has no `inlineParams` test. |
| **T06** | +17.8 s | 2,805 | 1,148 | 14,080 | 189 | 15,417 | `find drizzle-orm/tests`, `read(package.json 5,633 B)`, `grep(tests)` | Test & runner hunting | **AVOIDABLE** — Reading 5.6 KB `package.json` and scanning `drizzle-orm/tests` for test runner and test files. |
| **T07** | +20.6 s | 2,813 | 2,820 | 15,360 | 124 | 18,304 | `ls -la && find . *sql*.test.* (5,505 B)` | Test hunting | **AVOIDABLE** — Whole-monorepo `find` dumping 5.5 KB of unrelated test paths into permanent context. |
| **T08** | +23.4 s | 2,656 | 2,199 | 18,176 | 94 | 20,469 | `find integration-tests && grep inlineParams\|escapeString` | Test hunting | **AVOIDABLE** — Continuing test search across `integration-tests/`. |
| **T09** | +26.1 s | 4,410 | 518 | 20,224 | 337 | 21,079 | `read(sql.ts:1-140)`, `grep(class Param)` | Safety inspection | **PARTIALLY NECESSARY** — Checking `Param` / `mapToDriverValue` interaction for `bigint` values. |
| **T10** | +30.6 s | 2,417 | 1,771 | 20,992 | 87 | 22,850 | `read(sql.ts:375-495)` | Safety inspection | **PARTIALLY NECESSARY** — Inspecting `Param` definition near bottom of `sql.ts`. |
| **T11** | +33.0 s | 9,913 | 1,324 | 22,784 | 1,155 | 25,263 | `grep(typeof .* === 'bigint')` | Safety inspection | **PARTIALLY NECESSARY** — Checking existing `bigint` handling patterns across `src/`. |
| **T12** | +42.9 s | 5,088 | 1,343 | 25,088 | 547 | 26,978 | `edit` × 3 (`sql.ts`, `mysql-core/dialect.ts`, `singlestore-core/dialect.ts`) | Patch application | **NECESSARY** — First valid edit (+42.9 s). |
| **T13** | +48.0 s | 3,031 | 170 | 26,880 | 205 | 27,255 | `find tests`, `read(vitest.config.ts)`, `git diff` | Runner hunting | **AVOIDABLE** — Re-listing `drizzle-orm/tests` and reading `vitest.config.ts` to figure out how to run tests. |
| **T14** | +51.1 s | 4,732 | 1,110 | 27,136 | 370 | 28,616 | `cd drizzle-orm && pnpm test --run` *(FAILED: pnpm not found)* | Runner failure | **AVOIDABLE** — Tried `pnpm` even though `./node_modules/.bin/vitest` existed locally on disk. |
| **T15** | +55.8 s | 2,393 | 230 | 28,416 | 91 | 28,737 | `ls node_modules/.bin/vitest && ../node_modules/.bin/vitest run` *(FAILED)* | Runner failure | **AVOIDABLE** — Wrong relative path to `.bin/vitest`. |
| **T16** | +58.2 s | 2,488 | 356 | 28,416 | 86 | 28,858 | `ls node_modules`, `which node npm yarn...` | Runner probing | **AVOIDABLE** — Probing binary locations across root vs `drizzle-orm/`. |
| **T17** | +60.8 s | 7,721 | 345 | 28,672 | 137 | 29,154 | `./node_modules/.bin/vitest run` *(in `drizzle-orm`)* | Verification | **NECESSARY** — Runs existing vitest regression suite. |
| **T18** | +68.5 s | 4,883 | 902 | 28,928 | 540 | 30,370 | `./node_modules/.bin/tsx -e "..."` | Verification | **NECESSARY** — Directly verifies `bigint` inlining and backslash escaping across all 4 dialects. |
| **T19** | +73.4 s | 3,509 | 620 | 30,208 | 315 | 31,143 | `./node_modules/.bin/tsx -e "..."` | Verification | **PARTIALLY NECESSARY** — Additional edge-case check. |
| **T20** | +76.9 s | 3,927 | 467 | 30,976 | 347 | 31,790 | *(final summary)* | Final response | **NECESSARY** |

---

## 2. Quantitative Breakdown of the 11 Non-Localization Requests (Plus Turn 2/4 Follow-Ups)

Grouping all `19` post-Turn-1 requests:

| Group | Turns | Request Count | Direct Turn Tokens | Direct Wall Time | Classification |
| --- | --- | ---: | ---: | ---: | --- |
| **A. Avoidable folded-span / missing-`#3` / `expand_context` fallout** | T02, T04 | `2` | `20,285` | `6.12 s` | **AVOIDABLE** → fixed by P.1 items 2, 3, 4 |
| **B. Avoidable test-file hunting (5.6 KB `package.json` + 5.5 KB `find`)** | T05, T06, T07, T08 | `4` | `68,330` | `11.84 s` | **AVOIDABLE** → fixed by P.1 items 5, 7 (`## Verification` honest missing-unit note) |
| **C. Avoidable test-runner / `pnpm` / `.bin/vitest` discovery** | T13, T14, T15, T16 | `4` | `113,466` | `12.64 s` | **AVOIDABLE** → fixed by P.1 items 6, 7 (verified on-disk `./node_modules/.bin/vitest` + `./node_modules/.bin/tsx`) |
| **D. Necessary / partially necessary cross-dialect & `Param` safety reads** | T03, T09, T10, T11 | `4` | `79,077` | `20.90 s` | **NECESSARY / SAFETY** |
| **E. Necessary editing, running tests & final summary** | T12, T17, T18, T19, T20 | `5` | `149,435` | `25.13 s` | **NECESSARY** |

### Compounding Impact
- **10 of 20 turns** (`T02, T04–T08, T13–T16`) were strictly avoidable, directly accounting for **`202,081` tokens (46.2%)** and **`30.60 s` (36.0%)** — AND because Turns `T04–T08` inflated the conversation prefix by **~12,000 fresh tokens** BEFORE Turns `T09–T20`, eliminating those 10 turns also removes ~`110,000` cascaded cached-replay tokens on the remaining necessary turns!
- **Estimated avoidable envelope in `P2C`:** `~240,000–310,000` tokens (over half the session!) — directly motivating Phase P.1's zero-folded-sibling budget policy, `expand_context` alias support, graph-based test discovery, and verified on-disk test runner hints.
