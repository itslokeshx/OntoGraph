# Stage 1 Production Benchmark — Final Acceptance Report (`stage01-drizzle-orm`)

**Status:** **`COMPLETED_8_OF_8_TRIALS` (Diagnostic Pilot — Regressed on 3/4 Tasks)**
**Repository:** `drizzle-team/drizzle-orm` (`3bcb6a27ec1f4f1602aeeb0af2f5aec61010d72d`, Apache-2.0) *(approved replacement for `go-gitea/gitea`, which failed the Section 4 leakage gate and lacked a local Go toolchain)*
**OntoGraph Tested:** Public production `ontograph-mcp==2.1.0` (`/home/loki/.local/share/uv/tools/ontograph-mcp/bin/ontograph`, Pure-NumPy `compact_typed_s42_full_v1`, `torch_loaded=False`, `compact` + `markdown` defaults, OpenCode v2 `execute.after` plugin, standard `AGENTS.md` rules)
**Coding Agent & Model:** `opencode v2.6.6` (`--standalone` + fresh per-trial `XDG_*` isolation) + `opencode/deepseek-v4.1-flash-free` (`\$0.00` reported cost across all 8 trials)
**Production OntoGraph Modified:** `No` (`/home/loki/Code/OntoGraph` clean; `~/.config/opencode/` untouched)

---

## 1. Executive Summary

All **8 independent, counterbalanced parent conversations** (`1.A1 → 2.B1 → 3.B2 → 4.A2 → 5.A3 → 6.B3 → 7.B4 → 8.A4`) completed cleanly with **100% verified per-request token accounting** (exact match across `raw_events.jsonl` `step_finish`, `opencode.db` `session_message`, and `session_v2` totals; `0` child sessions; `0` rate limits; `0` timeouts).

**Measured outcome (OntoGraph v2.1.0 Hybrid + GNN vs Native OpenCode):**
- **Aggregate normalized total tokens (incl. reasoning):** `1,076,467` vs `1,014,430` → **`-6.12%` (`+6.12%` MORE tokens)**
- **Median per-task total token reduction:** **`-66.27%`** *(regressed on T1, T2, and T4; won on T3)*
- **Aggregate fresh input tokens:** `116,016` vs `88,797` → **`-30.65%` (`+30.65%` MORE fresh input)**
- **Aggregate wall-clock time:** `391.20 s` vs `263.79 s` → **`-48.30%` (`+48.30%` slower)**
- **Correctness parity:** Frozen `3/4 PASS + 1/4 PARTIAL` on **both** arms; adjudicated functional `4/4 PASS` on **both** arms.
- **Terminal hook bytes:** `163,878 B → 25,098 B` (`-84.68%` raw bytes compressed across `16/16` intercepted shell calls). **However, over-compressing `sed`/`awk`/`grep` commands blinded `B4`, triggering a `webfetch` fallback, 5.6× more reasoning tokens, and a `+94.32%` total token regression.**
- **GNN execution:** Genuinely fired live (`actual="compact_gnn"`, `degraded=false`) on **`B1`** (`1090.59 ms`) and **`B2`** (`692.77 ms`); skipped (`0` calls) on `B3` and `B4`.

*Sample-size disclaimer:* Eight single-rep trials constitute an **initial diagnostic pilot**, not a statistically conclusive benchmark.

---

## 2. Side-by-Side Benchmark Table (Section 25)

Formula (verified in [token_accounting_schema.json](file:///home/loki/Desktop/Testing/benchmark-artifacts/stage01-drizzle-orm/token_accounting_schema.json)):
`normalized_total = fresh_input + cache_read + cache_write + output + reasoning` *(every trial had `cache_write = 0`; OpenCode v2.6.6 reports `reasoning` separately from `output`, proven by `B1`/`A1`/`B4` where `reasoning > output`)*.

| Task | Native Session ID | OntoGraph Session ID | Native Fresh | OG Fresh | Fresh Red % | Native Cached | OG Cached | Native Out | OG Out | Native Reas | OG Reas | Native Total | OG Total | Total Red % | Native Time | OG Time | Time Red % | Native Tools | OG Tools | Native Corr (Froz/Adj) | OG Corr (Froz/Adj) | GNN Applied | Hook Applied |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- | --- | --- |
| **T1** (`simple_bug`) | `ses_d48d3af96ffeJVdK163XFS9JgQ` | `ses_d48d1c64effecQID8X0By2mox7` | 16,184 | 36,068 | -122.86% | 119,680 | 192,512 | 2,240 | 2,655 | 3,415 | 4,723 | 141,519 | 235,958 | **-66.73%** | 63.35s | 88.45s | -39.63% | 12 | 19 | PASS / PASS | PASS / PASS | YES (`1`, `1091ms`) | YES (`1/1`, `-56.4%` B) |
| **T2** (`complex_bug`) | `ses_d48cefc31ffeddmuoCW86Aie5P` | `ses_d48d045d3ffeU1vOpaJA0fsfpH` | 19,612 | 27,547 | -40.46% | 187,904 | 317,440 | 2,659 | 3,672 | 914 | 1,352 | 211,089 | 350,011 | **-65.81%** | 49.69s | 72.05s | -45.00% | 22 | 29 | PASS / PASS | PASS / PASS | YES (`1`, `693ms`) | YES (`1/1`, `-73.9%` B) |
| **T3** (`feature`) | `ses_d48ce1826ffe1b98S3uXEpAlHI` | `ses_d48cc5cb4ffeB9bOyGGrtW6p64` | 29,404 | 21,279 | +27.63% | 456,704 | 140,544 | 5,810 | 2,749 | 2,871 | 1,342 | 494,789 | 165,914 | **+66.47%** | 102.74s | 135.24s | -31.63% | 33 | 23 | PARTIAL / PASS | PARTIAL / PASS | NO (`0`) | YES (`4/4`, `-49.5%` B) |
| **T4** (`debugging`) | `ses_d48c87cf7ffetgOZWyyfc248k3` | `ses_d48ca1c98ffekCyJ1anQjuE5OY` | 23,597 | 31,122 | -31.89% | 139,264 | 283,136 | 2,975 | 3,565 | 1,197 | 6,761 | 167,033 | 324,584 | **-94.32%** | 48.01s | 95.47s | -98.83% | 14 | 25 | PASS / PASS | PASS / PASS | NO (`0`) | YES (`10/10`, `-88.7%` B) |

---

## 3. Aggregate & Cohort Metrics (Section 26)

| Metric | Native (A1–A4) | OntoGraph (B1–B4) | Reduction % |
| --- | ---: | ---: | ---: |
| Total normalized tokens (incl. reasoning) | 1,014,430 | 1,076,467 | **-6.12%** |
| Total tokens (excl. reasoning ref.) | 1,006,033 | 1,062,289 | -5.59% |
| Median per-task total token reduction | — | — | **-66.27%** |
| Fresh input tokens | 88,797 | 116,016 | -30.65% |
| Cached read tokens | 903,552 | 933,632 | -3.33% |
| Output tokens (excl. reasoning) | 13,684 | 12,641 | +7.62% |
| Reasoning tokens | 8,397 | 14,178 | -68.85% |
| Total model requests | 54 | 54 | 0.00% |
| Total tool calls | 81 | 96 | -18.52% |
| Total wall-clock time | 263.79 s | 391.20 s | -48.30% |
| Solve rate (frozen / adjudicated) | 3/4 / 4/4 | 3/4 / 4/4 | Tie |
| Tokens per solved task (frozen, incl. T3) | 338,143.3 | 358,822.3 | -6.12% |
| Tokens per solved task (adjudicated 4/4) | 253,607.5 | 269,116.8 | -6.12% |
| Both-solved frozen cohort (`T1`, `T2`, `T4`) | 519,641 | 910,553 | **-75.23%** |
| Terminal hook raw → delivered bytes | N/A | 163,878 B → 25,098 B | +84.68% bytes |

*Cold-start & setup costs (reported separately, excluded from warm wall time):*
- Cold index (`worktree`, 1,372 indexed / 1 partial / 16 excluded, 15,152 symbols, 27,570 trusted edges): **`7,229.9 ms`**, **`50M`** disk usage (`8,266.2 ms`, `224.9 MiB` peak RSS on main checkout).
- `ontograph setup` + STDIO MCP handshake (`compact`, `1,827 B` schema): **`2,324.57 ms`** (`handshake: 1,304.4 ms`).
- Reported API cost: **`\$0.00`** across all 8 sessions (free tier; token volume is NOT equated to dollar savings).

---

## 4. Direct Answers to All 15 Protocol Questions (Section 29)

1. **Tokens per conversation:** `A1=141,519`, `B1=235,958`, `B2=350,011`, `A2=211,089`, `A3=494,789`, `B3=165,914`, `B4=324,584`, `A4=167,033`.
2. **Model requests per conversation:** `A1=10`, `B1=13`, `B2=18`, `A2=14`, `A3=22`, `B3=10`, `B4=13`, `A4=8` (`54` native vs `54` OntoGraph).
3. **Fresh and cached tokens:** Native `88,797` fresh / `903,552` cached (`0` write); OntoGraph `116,016` fresh / `933,632` cached (`0` write).
4. **Total token reduction:** **`-6.12%`** aggregate (OntoGraph used **62,037 more tokens**), **`-66.27%`** median per-task, **`-75.23%`** on the 3-task frozen-both-solved cohort (`T1`, `T2`, `T4`).
5. **Same correctness?** **YES** — identical `3/4 PASS + 1/4 PARTIAL` frozen (both hit the exact same `typings: ['none']` quirk in `t3_accept.mts`), and identical **`4/4 PASS`** on adjudicated `{ sql, params }` parity.
6. **Tasks consuming more tokens with OntoGraph:** **`T1` (`+66.73%`), `T2` (`+65.81%`), and `T4` (`+94.32%`)**. Only `T3` used fewer tokens (`-66.47%`, with `0` MCP/GNN calls).
7. **Tasks completing faster with OntoGraph:** **None (`0/4`)** — Native was faster on all four (`T1` +39.6%, `T2` +45.0%, `T3` +31.6%, `T4` +98.8% slower for OntoGraph).
8. **Was the GNN actually invoked?** **YES** on `B1` (`1`, `compact_gnn`, `1,090.59 ms`, `degraded=false`) and `B2` (`1`, `compact_gnn`, `692.77 ms`, `degraded=false`); **NO** (`0`) on `B3` and `B4`.
9. **Did terminal compression activate automatically?** **YES** on all 4 Arm B trials (`16` total events: `1` on `B1`, `1` on `B2`, `4` on `B3`, `10` on `B4`; `16/16` modified; **`-84.68%` raw bytes**).
10. **Did the agent reread files after OntoGraph retrieval?** **YES** on both trials that called `locate_bug`: `B1` re-read `drizzle-orm/src/pg-core/utils/array.ts` (because `locate_bug` delivered `makePgArray:83-93` instead of `parsePgArrayValue:1-25`) and `B2` re-read `drizzle-orm/src/sql/sql.ts` and `drizzle-orm/src/singlestore-core/dialect.ts`. `hook.native_read` logged `modified=false` on both.
11. **Exact production version tested:** `ontograph-mcp==2.1.0` (`uv tool` PyPI wheel, `INSTALLER=uv`, no `direct_url.json`), `compact_typed_s42_full_v1` Pure-NumPy (`torch_loaded=False`).
12. **Repository training overlaps verified?** **YES** — `drizzle-team/drizzle-orm` had **`0` hits** in `OntoGraph-20K-v1.0`, `OntoGraph-20K-v1.1`, `rejected_cases.jsonl`, `fullstack_rejections.jsonl`, `benchmark_exclusions_v1..v3`, eligibility logs, and phase03 shards (two unrelated incidental string mentions documented in `training_overlap_audit.json`). DeepSeek V4.1 Flash exposure is `NOT_ESTABLISHED`.
13. **Was token accounting complete?** **YES** — `8/8` trials matched `1:1` across `raw_events.jsonl` (`step_finish`), `token_ledger.jsonl`, `opencode.db` `session_message`, and `opencode.db` `session_v2`, with `session_export.json` saved for every session.
14. **Most significant remaining product problems:**
    1. `ontograph.js` `SKIP_CMD_RE` compresses `sed`/`awk`/`grep`/loop source reads, blinding the agent (`B4` fell back to `webfetch` + `5.6×` reasoning tokens + `+94.3%` tokens).
    2. `locate_bug` returned the wrong function slice (`makePgArray:83-93` vs `parsePgArrayValue:1-25`) on a multi-symbol same-file query (`B1`).
    3. Overlapping native `read` calls after `locate_bug` were not deduplicated/suppressed (`B1`, `B2`).
    4. Turn-1 `AGENTS.md` + MCP schema overhead (`+560` to `+680` tokens) diverged from the provider's shared prefix cache (`1,792` cached vs `2,560`–`6,144` native).
15. **Recommendation — repeat or proceed to HTTPX/Grafana?** **Do NOT proceed directly to Stage 2/3 expecting token wins yet.** First fix those concrete product defects (especially `SKIP_CMD_RE` for source-inspection commands, multi-symbol `locate_bug` spans, and read dedup), then re-run a multi-rep (`>=3` reps/cell) evaluation on `drizzle-orm` (and select an **unseen** small repository to replace `encode/httpx`, which overlapped training!).

---

## 5. Benchmark Validity Gate (Section 28)

- `[PASS]` Exactly 8 scheduled parent trials executed (`A1, B1, B2, A2, A3, B3, B4, A4`)
- `[PASS]` All 8 parent session IDs unique (`0` child sessions)
- `[PASS]` 4 Native + 4 OntoGraph isolated configs (`XDG_*` + `--standalone` + fresh `og_cache` per Arm B trial)
- `[PASS]` Identical frozen prompts and SHA-256 within each pair
- `[PASS]` Identical commit SHA (`3bcb6a27ec1f4f1602aeeb0af2f5aec61010d72d`) and clean worktree per trial
- `[PASS]` Same model (`opencode/deepseek-v4.1-flash-free`) across all 8 trials
- `[PASS]` Zero OntoGraph activity in Native trials (`A1–A4`: `0` MCP, `0` hooks, `0` CLI)
- `[PASS]` Actual OntoGraph MCP/GNN/hook activity verified from authoritative `ONTOGRAPH_LOCAL_OBS_LOG` + `--log-file`
- `[PASS]` Every conversation exported (`export_ok=True` on `8/8`)
- `[PASS]` Complete per-request usage accounted with `0` duplicates and exact `session_v2` reconciliation (`8/8`)
- `[PASS]` All patches, diffs, test logs, and checksums preserved
- `[PASS]` Zero discarded trials, zero unauthorized retries, zero model substitution, zero OntoGraph tuning
- `[PASS]` Original user `~/.config/opencode/` and `/home/loki/Code/OntoGraph` preserved untouched
- `[WARNING]` Frozen `t3_accept.mts` omitted `typings: ['none']` in `assert.deepEqual` (affected `A3` and `B3` symmetrically; left frozen and supplemented with `t3_adjudicated_sql_params_only.mts`)
- `[WARNING]` `B4` invoked OpenCode's native `webfetch` after `hook.terminal` compressed its local `sed`/`awk` commands

**Per Section 30: Stopping after the first 8 trials. No live model requests were executed against HTTPX, Gitea, or Grafana, and no OntoGraph production code was changed.**
