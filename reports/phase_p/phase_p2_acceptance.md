# OntoGraph Phase P.2 Acceptance Report (`reports/phase_p/` mirror)

- **Branch:** `perf/bug-localization-efficiency` (isolated; no merge, push, tag, or PyPI publish)
- **Final Dev Wheel SHA-256:** `811fe4d462cdd85876c8d3a40567dedfbb7b65ab2a8ebcd46fa398e55905a150`
- **Production Binary:** `/home/loki/.local/bin/ontograph` untouched (`ontograph-mcp==2.1.0`)
- **Model / Host:** `opencode/deepseek-v4.1-flash-free` on OpenCode `v2.6.6` (100% unguided identical task prompts)
- **Canonical Data:** [phase_p2_live_benchmarks.json](phase_p2_live_benchmarks.json) and [../phase_p2/acceptance_report.md](../phase_p2/acceptance_report.md)
- **Honest Verdict:** **`PARTIAL`** — major turnaround from `+66.18%` regression (`v2.1.0`) to **`-10.42%`** Drizzle `n=2` mean and **`-11.20%`** unseen `fastapi/typer` (`-12.60%` total / `-36.43%` fresh / `-37.29%` wall-clock on solved unseen pairs); `>= 40%` aggregate target NOT yet met.

## 1. End-to-End Progression: `v2.1.0` -> `Phase P` -> `Phase P.1` -> `Phase P.2` -> `Native`

| Cohort / Version | Native Tokens | OntoGraph Tokens | Reduction vs Native | Notes |
| --- | ---: | ---: | ---: | --- |
| Stage 1 `v2.1.0` (`T1+T2`: `B1+B2` vs `A1+A2`) | `352,608` | `585,969` | `+66.18%` (worse) | Wrong function + missing root path + noisy output |
| Phase P (`T1+T2`: `P1C+P2C` vs `P1A+P2A`) | `508,330` | `681,704` | `+34.11%` (worse) | Symbol fix landed; `[FOLDED]` eviction + shell floods remained |
| Phase P.1 (`T1+T2`: `R1C+R2C` vs `R1A+R2A`) | `438,644` | `437,937` | `-0.16%` | 3-task `T1+T2+T5_vague`: `552,873` vs `530,174` (`+4.28%` worse) |
| Phase P.2 `E_dir` (`T1+T2`: `codemode: false` vs `R1A+R2A`) | `438,644` | `311,262` | **`-29.04%`** | `T2` alone: `-47.95%` (`127,512` vs `244,964`); 3-task `-23.93%`, wall `-31.09%` |
| Phase P.2 `D_dir` (same-day `D1+D2` vs `D1_NAT+D2_NAT`) | `388,839` | `411,067` | `+5.72%` | `D2_DIR` extra `sed`/`read` variance despite 3/3 hits on Turn 1; 3-task reqs `27` vs `33` (`-18.18%`) |
| **Phase P.2 Drizzle Pooled `n=2` (`E+D` vs `R+D`, 3 tasks)** | **`506,321`** | **`453,582`** | **`-10.42%`** | `6/6 PASS` |
| **Unseen `fastapi/typer` All 3 (`TY1+TY2+TY3`, zero history)** | **`5,347,799`** | **`4,748,706`** | **`-11.20%`** | Fresh `-10.92%`, wall `-6.86%`; `session_v2` authoritative |
| **Unseen `fastapi/typer` Solved (`TY2+TY3`)** | **`2,131,710`** | **`1,863,154`** | **`-12.60%`** | Fresh **`-36.43%`**, wall **`-37.29%`**; `2/2` accept & runnable reg |

## 2. Live `execute.after` Compaction Bytes Eliminated (Measured)
- **Unseen `fastapi/typer` clean `p2_dir` trials:** **`119,401 B`** eliminated live:
  - `TY1_DIR_C`: `5,765 B` search + `45,547 B` terminal = `51,312 B`
  - `TY2_DIR`: `1,650 B` search + `25,801 B` terminal = `27,451 B`
  - `TY3_DIR_C`: `11,867 B` search + `28,771 B` terminal = `40,638 B`
- **Drizzle Phase P.2 trials:** `D2_DIR` saved `2,909 B` search + `4,380 B` crash (`7,289 B`); `E2_DIR` saved `4,380 B` crash; `E1_DIR` saved `1,336 B` terminal; `E5_DIR` saved `4,075 B` crash; `E2_CM_MASK` saved `13,264 B` search + `4,472 B` crash (`17,736 B`); `E5_CM` saved `5,445 B` search + `4,075 B` crash (`9,520 B`).
- **Offline `R2C`/`R5C` replay benchmarks:** `R2C` T03 `rg` `-82.52%`, T05 `rg` `-73.30%`, T10 `tsx` crash `5,862 B -> 653 B` (`-88.86%`), `R5C` T01 native `grep` `-74.87%` (target `casing.ts` kept at #4), **`0/18` false compressions** on source reads.

## 3. Workstream Status Summary
- **Workstream 1 (`execute.after` search + crash compaction + JS fast-path):** **PASS** (offline targets met, `0/18` false compressions, `119.4 KB` eliminated live on unseen `typer`).
- **Workstream 2 (Turn-1 prefix slimming):** **PASS** (`SERVER_INSTRUCTIONS` = `146 B <= 160 B`; `AGENTS.md` = `387 B` CM / `381 B` Direct `<= 450 B`; Code Mode Turn-1 delta `+242` tokens vs P.1 Native; `codemode: false` beat `codemode: true` on all 3 tasks despite `+388–425` schema overhead).
- **Workstream 3 (Cross-process `native_read` dedup):** **PASS** (unit-tested for both overlapping-span folding and non-overlapping preservation; live `hook.native_read modified=True` observed in `E2_CM`, `D2_DIR`, `TY2_DIR`).
- **Workstream 4 (Repo hygiene & packaging):** **PASS** (`dist-v210-rc/` removed from git index, `dist-*/` in `.gitignore`, 20 local `file://` links cleaned in `reports/phase09/`, `pyproject.toml` specifies `tree-sitter-language-pack>=1.0` resolving to `2.2.0` prebuilt `cp311-abi3` wheels in `uv.lock`).
- **Workstream 5 (CI gates, Drizzle pilot & unseen validation):** **PASS** on all static/test/hygiene gates (`uv lock --check`, `ruff check`, strict `mypy` 133 files, `pytest -q -rs` `531 passed, 11 skipped`, `tools/list` `1,314 B` min / `1,626 B` full, `torch_loaded=False`, `scipy_loaded=False`, `doctor --gnn` `APPLIED`). **PARTIAL** on the `>= 40%` token-reduction gate.

## 4. P.2.22 Assessment: Remaining Bottleneck & Operating Envelope
- **Achievable operating envelope today:** **`-10%` to `-13%` aggregate total tokens** (`-36%` fresh input and `-37%` wall-clock on solved unseen `fastapi/typer` tasks; up to **`-48%`** on single multi-file tasks like `E2_DIR`), with `compact_gnn` firing reliably in ~390–890 ms and `0/18` false source compressions.
- **Measured remaining bottlenecks blocking `>= 40%`:** (1) model-initiated broad `sed`/`read` calls even after exact Turn-1 localization (`D2_DIR`), (2) compound `ls && <failing runner>` bypassing crash sanitization (`D5_DIR`), (3) `verification.py` missing test files matched only by distinctive query terms (`TY2_DIR`), (4) `<anon@` entries in `## File Skeleton`, and (5) unrecoverable shell `sed`/`cat` reads bypassing `require_recovery_for_shell=True` masking.
- **Live quota status & stopping condition:** OpenCode free-tier quota is currently exhausted (`HTTP 429 FreeUsageLimitError`, `retryAfterMs=4226000`, ~70 min). No merge, push, tag, or PyPI publication was performed. Further work (compound-command crash sanitization, query-term FTS5 test discovery, `<anon@` outline filtering, and safe read-only `sed -n` range dedup/recovery) has defensible expected benefit once quota resets; a 72-session Stage 2 matrix remains subject to owner quota approval.
