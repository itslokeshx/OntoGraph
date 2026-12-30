# Phase P — Final Acceptance Report & Side-by-Side Scorecard (P.21–P.23)

## Verdict: **`PARTIAL`**

Phase P achieved major, independently verified engineering, correctness, cold-start latency, symbol-accuracy, terminal-safety, and prompt-overhead recoveries over released `ontograph-mcp==2.1.0` — passing all **520/520** CI tests, **18/18** multi-language offline held-out localization fixtures (`SymHit@1 = 1.000`, `WrongSym = 0.000`), **`0/18`** terminal false compressions (down from `15/18`), **`-34.8%`** isolated cold-call latency (`scipy_loaded=False`, `torch_loaded=False`), **`-36.5%` to `-41.5%`** live Turn-1 prompt overhead, **`-12.60%`** live fresh input vs `v2.1.0` (`-32.74%` vs Stage 1 `v2.1.0`), and **6/6 PASS** on the live pilot.

**However, the primary P.1 end-to-end targets relative to Native OpenCode (`>= 40%` lower aggregate total tokens, `>= 40%` lower aggregate fresh input, `>= 20%` lower median active latency) were NOT achieved in the 6-session live pilot.** We therefore issue an honest **`PARTIAL`** verdict, document the exact measured scorecard below, and identify the three newly uncovered production bottlenecks that explain the remaining gap.

---

## 1. P.21 Side-by-Side Live Pilot Scorecard (Drizzle ORM T1 + T2 Combined, `n = 1` rep/cell)

All six sessions used unique fresh OpenCode session IDs, clean disposable git worktrees at commit `3bcb6a27ec1f4f1602aeeb0af2f5aec61010d72d`, `--standalone` isolated XDG state, `opencode v2.6.6`, `opencode/deepseek-v4.1-flash-free` (`$0.00` reported cost), and 3-way verified token accounting (`fresh_input + cache_read + cache_write + output + reasoning`).

| Metric | Native (`P1A + P2A`) | Published v2.1.0 (`P1B + P2B`) | Optimized (`P1C + P2C`) | Opt vs Native | Opt vs v2.1.0 |
| --- | ---: | ---: | ---: | ---: | ---: |
| **Total tokens** | `508,330` | `606,442` | `681,704` | **-34.11%** *(worse)* | -12.41% *(worse)* |
| **Fresh input tokens** | `39,935` | `48,958` | **`42,787`** | -7.14% *(worse)* | **+12.60%** *(better)* |
| **Cached input tokens** | `458,752` | `543,104` | `624,384` | -36.10% *(worse)* | -14.97% *(worse)* |
| **Output tokens** | `5,791` | `6,492` | **`6,193`** | -6.94% *(worse)* | **+4.61%** *(better)* |
| **Reasoning tokens** | `3,852` | `7,888` | `8,340` | -116.51% *(worse)* | -5.73% *(worse)* |
| **Model requests** | `31` | `29` | `34` | -9.68% (`+3`) | -17.24% (`+5`) |
| **Native reads** | `12` | `10` | `14` | `-2` more (`T1: -2, T2: +4`) | `+4` more |
| **Repeated read intervals** | `1` | `0` | `3` *(1 deduped)* | `+2` | `+3` |
| **MCP calls** | `0` | `1` *(errored)* | `3` *(2 ok, 1 arg err)* | N/A | `+2` |
| **GNN calls (verified)** | `0` | `0` | **`2`** | N/A | `+2` |
| **Hook calls (term mod)** | `0` (`0`) | `11` (`7` term mod) | `12` (**`1`** term mod) | N/A | **-85.7% term mods** |
| **Terminal bytes (delivered)** | `16,590`\* | `24,084` | `20,008` | N/A | **+16.9%** *(smaller)* |
| **Wall-clock latency (raw)** | `431.98 s`\*\* | `164.99 s` | `161.51 s` | `+62.61%`\*\* *(stall!)* | **+2.11%** *(faster)* |
| **Active wall latency (excl. 311s P2A stall)** | **`121.02 s`** | `164.99 s` | `161.51 s` | **-33.46%** *(slower)* | **+2.11%** *(faster)* |
| **Retrieval p50 / p95 (warm live)** | N/A | N/A *(0 locate ok)* | **`746.16 ms` / `875.57 ms`** | N/A | Faster than Stage 1 (`891.7 / 1,090.6 ms`) |
| **Correctness (all arms)** | **2/2 PASS** | **2/2 PASS** | **2/2 PASS** | Equal | Equal |
| **Tokens per solved task** | `254,165.0` | `303,221.0` | `340,852.0` | -34.11% | -12.41% |

*\*Sign convention per P.26: positive % = reduction/saving; negative % = regression/increase. Infrastructure & rate-limit failures: `0/6`.*
*\*\*`P2A` (Native, T2) suffered a verified `310.95 s` free-tier provider API hang between Turn 7 and Turn 8 (`58.62 s` active execution time). We explicitly reject claiming raw `+62.61%` wall-time reduction as an OntoGraph speedup.*

### Per-Task Breakdown (No Regression Hidden Behind Averages)

| Task | Arm | Session ID | T1 Prompt | Fresh | Cache | Out | Reas | Total | Reqs | Reads | MCP/GNN | Term Mod | Active Wall | Verdict |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |
| **T1** | Native (`P1A`) | `ses_d488fc329ffeRg8myUZEQDBOJM` | `6,357` | `17,276` | `201,472` | `2,615` | `2,717` | `224,080` | `15` | `5` | `0/0` | `0` | `62.40 s` | PASS |
| **T1** | v2.1.0 (`P1B`) | `ses_d488e0765ffeHKANc0fm05Vhrz` | `6,932` | `18,306` | `135,040` | `2,475` | `5,883` | `161,704` | `10` | `3` | `0/0` | `0` | `85.84 s` | PASS |
| **T1** | Opt (`P1C`) | `ses_d488c2aa3ffeEGML3r9ogFIgAK` | `6,722` | **`15,696`** | `219,904` | `2,864` | `5,783` | `244,247` | `14` | **`3`** | **`1/1`** | **`0`** | `76.51 s` | PASS |
| **T2** | Native (`P2A`) | `ses_d4887d16cffeFR06huMHPueYyo` | `6,390` | `22,659` | `257,280` | `3,176` | `1,135` | `284,250` | `16` | `7` | `0/0` | `0` | `58.62 s`\* | PASS |
| **T2** | v2.1.0 (`P2B`) | `ses_d488ac709ffez2ccl23sI2xPZN` | `7,072` | `30,652` | `408,064` | `4,017` | `2,005` | `444,738` | `19` | `7` | `1*/0` | `7` | `79.15 s` | PASS |
| **T2** | Opt (`P2C`) | `ses_d48895709ffeecyoy0qT56fQ7T` | `6,789` | **`27,091`** | `404,480` | `3,329` | `2,557` | `437,457` | `20` | `11` | **`2/1`** | **`1`** | `85.00 s` | PASS |

- **Median paired differences (Optimized vs Native):** Total tokens `-31.45%` (`-9.00%` T1, `-53.90%` T2); Fresh input `-5.20%` (`+9.15%` T1, `-19.56%` T2); Active wall `-33.80%` (`-22.62%` T1, `-44.99%` T2).
- **Median paired differences (Optimized vs v2.1.0):** Fresh input **`+12.94%`** (`+14.26%` T1, `+11.62%` T2); Total tokens `-24.70%` (`-51.05%` T1 because `P1B` skipped MCP, `+1.64%` T2); Active wall **`+1.74%`** (`+10.87%` T1, `-7.39%` T2).
- **Optimized vs Historical Stage 1 v2.1.0 (`585,969` tot / `63,615` fresh / `160.50 s`):** Fresh input **`+32.74%`** reduction (`42,787` vs `63,615`); Total tokens `-16.34%` (`681,704` vs `585,969`); Wall time `-0.63%` (`161.51 s` vs `160.50 s`).
- **Cold-start overhead (reported separately, excluded from warm daily-coding wall time):** Cold `ontograph index` on `drizzle-orm` (2,163 files, 51.3 MB cache) took **`7.45 s`** (`v2.1.0`) vs **`7.26 s`** (`optimized`).

---

## 2. Explicit Answers to All 20 Required Questions (P.22)

1. **Why did OntoGraph use 66.18% more tokens on Stage 1 bug tasks (`585,969` vs `352,608`)?**
   - Compounding of four verified defects: (a) wrong primary function (`makePgArray.<anon@1746>`) & fragmented spans in `B1`, forcing a full reread of `array.ts` + 3 extra turns; (b) folded `sql.ts:170-211` missing `mapInlineParam` AND `mysql-core/dialect.ts` dropped from `#3 → #15` in `B2`, forcing 4 extra exploratory turns before Turn 9; (c) `+562–682` fixed Turn-1 prompt/rules tokens replayed across 31 turns (`~+19,000` tokens); and (d) cached prefix replay multiplying every extra turn by `15k–25k` tokens.
2. **Why did fresh input increase by approximately 77.72% (`63,615` vs `35,796`)?**
   - Two distinct causes: (a) **~15,000 tokens** came from a single **provider-side KV-cache eviction** on `B1` Turn 5 (`msg_2b72ee2fd001AU6VKNR3erV7Dy`, `cache.read` dropped `9,472 → 1,792` after Turn 4's `24.19s` reasoning pause, spiking `fresh_input` to `16,969`); and (b) **~12,800 tokens** came from OntoGraph's own fixed prompt overhead (`+1,231` across Turn 1s), duplicate source reads (`B1` + `B2`), and extra exploratory turns (`+7`).
3. **Why were seven additional model requests executed (`31` vs `24`)?**
   - `+3` requests in `B1` (`13` vs `10`) caused by rereading `array.ts` after receiving `makePgArray.<anon@1746>` plus additional edit/test verification turns; `+4` requests in `B2` (`18` vs `14`) occurring **100% prior to first edit** (`T01–T08` vs `T01–T04`) while locating `mapInlineParam` and `mysql-core/dialect.ts` (post-edit turns were identical: `9` vs `9`).
4. **Why were fourteen additional tool calls executed (`48` vs `34`)?**
   - `+7` calls in `B1` (`19` vs `12`: 1 MCP + redundant `read`/`grep` + extra edits/shells) and `+7` calls in `B2` (`29` vs `22`: 1 MCP + 7 extra native reads/greps chasing the missing `sql.ts` function and `mysql-core/dialect.ts`).
5. **Why was the wrong function selected in T1?**
   - `selection.py` awarded `enc_bonus = +1.5` to inner `<anon>` callbacks (`makePgArray.<anon@1746>`) without preferring the named enclosing function, lacked action-verb disambiguation (`parse*` vs `make*`) and compound-identifier boost (`parsePgArray`), and `handlers.py` blocked compact 95-line `array.ts` from expanding to `[COMPLETE FILE]` in `balanced` mode (`short_lines_prim=25`).
6. **Why did the agent reread source after correct localization?**
   - **Not** because of an OpenCode edit-safety requirement (proven in Stage 1 `B2` Turn 9 and Phase P `P1C` Turn 4, where OpenCode edited `array.ts` directly from `[COMPLETE FILE]` with **zero** pre-edit native reads!). Rereads occurred strictly when MCP delivered fragmented/folded spans (`B1`, `B2`) or omitted surrounding helper/call context (`P2C` `sql.ts` `buildQueryFromSourceParams [FOLDED]`).
7. **Did the GNN improve candidate ranking?**
   - **Mixed (task-dependent):** On `T1`, Rel-GATv2 accurately ranked `array.ts` `#1` (matching BM25). On `T2`, frozen slot 31 (`rel_import_data_touch`) + Rel-GATv2 message passing over 12 linked `singlestore-core/*` files **degraded** `mysql-core/dialect.ts` from BM25 `#3` down to `#15` (compounded by `extract_query_path_tokens("MySQL")` dropping `"mysql"`). Adding post-GNN structural aspect diversification (`_diversify_top_candidates`) recovered `mysql-core/dialect.ts` to Top-3 without altering frozen GNN weights.
8. **Did GNN activation improve end-to-end task performance?**
   - **Not demonstrated on this 6-session pilot (UNRESOLVED / NEGATIVE on T2).** On `T1`, `P1C` (GNN invoked, `[COMPLETE FILE]`) beat Native on fresh input (`-9.15%`) and native reads (`-40%`), though total tokens were `+9.0%` due to cached replay and reasoning variance (`P1B` skipped MCP completely and finished in 10 turns). On `T2`, `P2C` (GNN invoked) delivered exact bug targets on Turn 1 yet used `+53.9%` more total tokens than Native due to 11 post-localization test-discovery turns and a Turn-2 `expand_context` arg error. Larger multi-rep unseen-repo trials (`n >= 3`) are required to isolate causal GNN lift on vague symptom-only bugs.
9. **How much time was spent inside actual GNN inference?**
   - **`22–23 ms`** warm Pure-NumPy Rel-GATv2 matrix computation (`1.59 ms` on the 3-node self-test, `22–23 ms` on Drizzle ORM's 2,163-file graph). The `311 ms` cold delay previously attributed to GNN was actually `scipy.special.erf` import overhead (now eliminated).
10. **How much time was spent waiting on additional model turns?**
    - **Dominant latency driver (>90% of wall-clock delta):** In Stage 1 `B1+B2`, `+7` extra LLM turns accounted for ~45 s of the `+47.5 s` regression (`~6.4 s/turn`), while MCP retrieval was only `1.78 s` combined. In Phase P `P1C+P2C`, `+3` extra LLM turns vs stall-adjusted Native (`34` vs `31`) plus `+4,488` extra reasoning tokens accounted for ~39 s of the `+40.5 s` active wall-time delta, while both MCP calls combined took only **`1.49 s`** (`616.75 ms + 875.57 ms`).
11. **Did terminal compression remove required evidence?**
    - **Yes in `v2.1.0`** (`15/18` source-inspection commands compressed offline; `10/10` in Stage 1 `B4`; `7/7` in Phase P `P2B`). **No in Phase P Optimized** (`0/18` false compressions offline; `0` false compressions in live `P1C+P2C`, with only `1` legitimate `vitest` run compressed).
12. **How much overhead came from MCP and generated rules?**
    - In `v2.1.0`: **`+575` tokens/turn (T1)** and **`+682` tokens/turn (T2)** measured on the live provider tokenizer (`3,414 B` combined `AGENTS.md` + `SERVER_INSTRUCTIONS` + compact tool defs).
    - In Phase P Optimized: reduced to **`+365` tokens/turn (T1)** and **`+399` tokens/turn (T2)** (`2,308 B`, **`-32.4%` bytes** / **`-36.5%` to `-41.5%` live provider overhead**). Across 14–20 turns, remaining fixed overhead is still `5,110–7,980` tokens/session.
13. **Which optimization delivered the largest measured benefit?**
    - **Offline & Safety:** P15.2 conservative terminal preservation (`15/18 → 0/18` false compressions, `-85.7%` live terminal hook over-firing) and P15.3/P15.4 symbol selection + `[COMPLETE FILE]` (`array.ts` pre-edit rereads `1 → 0`; Drizzle offline `SymHit@1` `0.50 → 1.00`, `ImplInc` `0.50 → 1.00`).
    - **Latency:** P15.7 SciPy-free `_gelu()` (`-325 ms` / `-34.8%` isolated cold call, `-72.6%` STDIO cold call, `-12.1 MiB` RSS).
    - **Live Token Reduction vs `v2.1.0`:** P15.6 prompt/rules compression (`-210` to `-283` tokens/turn on Turn 1) combined with `[COMPLETE FILE]` drove `-12.60%` live fresh-input reduction vs `v2.1.0` (`-32.74%` vs Stage 1 `v2.1.0`).
14. **Did optimized OntoGraph outperform native OpenCode?**
    - **Partially on T1 fresh input (`-9.15%`), T1 native reads (`-40%`), and T1 request count (`-1`), but NO on aggregate total tokens (`+34.11%`), aggregate fresh input (`+7.14%`), or active wall-clock latency (`+33.46%`).**
15. **Was the 40% token-saving target achieved?**
    - **NO.** Aggregate total token reduction vs Native was **`-34.11%`** (worse, not better; improved from Stage 1's `-66.18%`), and aggregate fresh-input reduction vs Native was **`-7.14%`** (improved from Stage 1's `-77.72%`).
16. **Was the 20% latency-saving target achieved?**
    - **NO (on stall-adjusted active latency).** Active wall-clock reduction vs Native was **`-33.46%`** (`161.51 s` vs `121.02 s`; raw `+62.61%` is purely an artifact of Native `P2A`'s `310.95 s` free-tier provider hang).
17. **Was correctness preserved?**
    - **YES — 100%.** All 6/6 live pilot trials achieved `PASS` (`12/12` deterministic acceptance + full vitest regressions), and all 520/520 pytest suite checks + strict mypy + Ruff + frozen artifact checks passed cleanly.
18. **What remains unverified?**
    - (a) Multi-repetition statistical variance (`n = 1` rep/cell in this pilot; high turn-count stochasticity seen in `P1B` skipping MCP and `P2A`'s 311s provider hang — requires the 18-session confirmation matrix); (b) live performance on **unseen held-out repositories** (`vitest`, `mermaid`, `streamlit`, `pocketbase` — Stage 2 pending quota approval); (c) live `T4` terminal-heavy replay confirming `0` false compressions recovers Stage 1's `+94.3%` `B4` regression; and (d) cross-model / cross-client generalization (Claude Code, Codex, Cursor).
19. **What evidence supports generalization?**
    - All 12 modified source files contain **zero** repository names, paths, symbol hardcodes, or framework heuristics.
    - Deterministic offline evaluation across **18 independent held-out tasks spanning 8 languages** (Python, TypeScript, JavaScript, TSX, Go, Java, Rust, C++) achieved **`File Hit@1 = 1.000`**, **`Symbol Hit@1 = 1.000`** (up from `0.944`), **`Wrong-Symbol Rate = 0.000`** (down from `0.056`), **`Span Completeness = 1.000`**, and **`0/18`** terminal false compressions. Live multi-repo generalization remains to be established in Stage 2.
20. **What additional work is needed before release?**
    1. **Fix `paths: ["."]` normalization** (uncovered in `P2B`): normalize `"."` / `""` in `locate_bug(paths=...)` to mean workspace root (unfiltered) instead of failing with `UNAUTHORIZED_PATH`.
    2. **Fix `expand_context` ergonomics & avoid unnecessary `[FOLDED]` clutter** (uncovered in `P2C`): accept `handle` / `ids` alias or include explicit exact call syntax next to handles, and stop emitting large `[FOLDED]` sibling spans (`buildQueryFromSourceParams`, ~1.5 KB) when that displaces a complete `#3` target file (`mysql-core/dialect.ts`) out of the balanced budget!
    3. **Surface compact test-file & test-runner hints** (biggest untapped live-trajectory lever): `P1C` spent 6 turns and `P2C` spent **11 turns** searching for related test files and probing `./node_modules/.bin/vitest`. Including a 1–2 line `## Related Tests` coordinate list (from existing graph/path index, ~150 B, zero extra LLM calls) could eliminate 5–8 turns (~100k–200k cached replay tokens) per bug session!
    4. **Run the P.17 18-session confirmation matrix & P.18 Stage 2 held-out live suite** (after user quota approval) before tagging or publishing any new release.
