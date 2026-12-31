# OntoGraph Phase P.2 Acceptance Report

- **Branch:** `perf/bug-localization-efficiency` (isolated; no merge, push, tag, or publish)
- **Final dev wheel SHA-256:** `811fe4d462cdd85876c8d3a40567dedfbb7b65ab2a8ebcd46fa398e55905a150`
- **Production binary untouched:** `/home/loki/.local/bin/ontograph` (`ontograph-mcp==2.1.0`)
- **Model / Agent:** `opencode/deepseek-v4.1-flash-free` on OpenCode `v2.6.6` (100% unguided identical task prompts)
- **Honest Verdict:** **`PARTIAL`** (dramatic turnaround from `+66.2%` regression to `-10.4%` Drizzle mean and `-11.2%` unseen `fastapi/typer` savings; `>= 40%` aggregate target NOT yet met)

## 1. Historical Progression on Drizzle ORM (`T1+T2`)
| Version / Phase | Native `T1+T2` | OntoGraph `T1+T2` | Delta vs Native |
| --- | ---: | ---: | ---: |
| Stage 1 `v2.1.0` (`B1+B2` vs `A1+A2`) | `352,608` | `585,969` | `+66.18%` (worse) |
| Phase P (`P1C+P2C` vs `P1A+P2A`) | `508,330` | `681,704` | `+34.11%` (worse) |
| Phase P.1 (`R1C+R2C` vs `R1A+R2A`) | `438,644` | `437,937` | `-0.16%` |
| Phase P.2 `E_dir` (`E1_DIR+E2_DIR` vs `R1A+R2A`) | `438,644` | `311,262` | **`-29.04%`** (`T2`: `-47.95%`) |
| Phase P.2 `D_dir` (`D1_DIR+D2_DIR` vs `D1_NAT+D2_NAT`) | `388,839` | `411,067` | `+5.72%` (`D2_DIR` extra `sed`/`read` variance) |

## 2. Exposure Matrix (Drizzle `codemode: false` vs `codemode: true`)
Full details in [client_exposure_comparison.json](client_exposure_comparison.json):
- **`T2`:** `p2_dir` (`127,512`, `38.54s`, `mcp=1, gnn=1`) beat `p2_cm` (`193,073`, `64.45s`, `mcp=2`) by **`-33.96%` tokens / `-40.20%` wall-clock**.
- **`T5_vague`:** `p2_dir` (`92,025`, `29.89s`) beat `p2_cm` (`141,661`, `35.67s`) by **`-35.04%` tokens / `-16.20%` wall-clock**.
- **`T1`:** `p2_dir` (`183,750`, `PASS`) vs `p2_cm` (`TIMEOUT`).
- **Drizzle 3-task pooled `n=2` (`E+D` vs `R+D` Native):** `453,582` vs `506,321` = **`-10.42%` tokens**, `6/6 PASS`.
- **`D_dir` same-day matched 3-task (`D1/D2/D5`):** `503,877` vs `482,468` (`+4.44%`), requests **`27` vs `33` (`-18.18%`)**, `D5_DIR` triggered `compact_gnn` (`639 ms`) and returned `#1 drizzle-orm/src/casing.ts:1-76 [COMPLETE FILE, EDIT-READY]`.

## 3. Unseen Zero-Overlap Real-World Validation (`fastapi/typer`, Dec 2026)
Single-commit `git archive` snapshots, zero OntoGraph-20K/report overlap, zero future git history (`git_history_leaked=False` on all 6 clean trials; 3 earlier leaked trials excluded). Full details in [live_benchmark_results.json](live_benchmark_results.json).

| Task | Native `sv2_tot` | `p2_dir` `sv2_tot` | Token Delta | Fresh Delta | Wall Delta | Accept (Nat / `p2_dir`) |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `TY1` (8-file) | `3,216,089` | `2,885,552` | **`-10.28%`** | `+29.69%` | `+34.49%` | `17/32` / **`18/32`** (`FAIL`) |
| `TY2` (2-file) | `351,662` | `416,083` | `+18.32%` | `+3.75%` | **`-13.31%`** | `4/4` / **`4/4`** (`PASS`) |
| `TY3` (1-file) | `1,780,048` | `1,447,071` | **`-18.71%`** | **`-48.07%`** | **`-44.06%`** | `3/3` / **`3/3`** (`PASS`) |
| **All 3 tasks** | **`5,347,799`** | **`4,748,706`** | **`-11.20%`** | **`-10.92%`** | **`-6.86%`** | `2/3` / `2/3` |
| **Solved `TY2+TY3`** | **`2,131,710`** | **`1,863,154`** | **`-12.60%`** | **`-36.43%`** | **`-37.29%`** | `2/2` / `2/2` |

## 4. Verification & Production Gates
| Gate | Result |
| --- | --- |
| `uv lock --check` | **PASS** (`65 packages`) |
| `.venv/bin/ruff check` | **PASS** (`All checks passed!`) |
| `.venv/bin/mypy` (strict) | **PASS** (`Success: no issues found in 133 source files`) |
| Full `.venv/bin/pytest -q -rs` | **PASS** (`531 passed, 11 skipped, 0 failed in 206.59s`) |
| Frozen Phase 1–3 / `ontology.py` / `website/` diff | **PASS** (empty) |
| `install_manifest.json` byte parity | **PASS** |
| `scripts/install.ps1` CRLF | **PASS** (`LF_ONLY: False`) |
| Dev wheel hygiene | **PASS** (`142 entries, 0 bad`) |
| `SERVER_INSTRUCTIONS` | **PASS** (`146 B <= 160 B`) |
| Compact `tools/list` | **PASS** (`1,314 B` min / `1,626 B` full `<= 1,900 B`) |
| `doctor --gnn` | **PASS** (`APPLIED`, `numpy`, `1.3284 ms`, `torch_loaded=False`, `scipy_loaded=False`) |
| False compression on source reads | **PASS** (`0/18`) |
| `>= 40%` aggregate token reduction | **NOT MET** (`-10.42%` Drizzle `n=2`, `-11.20%` unseen `typer`, `-12.60%` solved `typer`) |
| `>= 40%` fresh-input reduction | **NOT MET** (`-10.92%` unseen `typer`, `-36.43%` solved `typer`) |
| `>= 20%` median wall-clock reduction | **NOT MET** across all pairs (`-37.29%` on solved unseen `typer`, `-6.86%` all 3 unseen, `-31.09%` `E_dir` Drizzle) |

## 5. Verdict, Operating Envelope & Next Decision
- **Achievable operating envelope today:** `-10.42%` Drizzle `n=2` mean, `-11.20%` unseen `fastapi/typer` (`-12.60%` total / `-36.43%` fresh / `-37.29%` wall-clock on solved `TY2+TY3`), peak single-task `-47.95%` (`E2_DIR` vs `R2A`), `119,401 B` compacted live on unseen `typer` (`TY1_DIR_C`: `51,312 B`, `TY2_DIR`: `27,451 B`, `TY3_DIR_C`: `40,638 B`), `0/18` false compressions, `compact_gnn` firing reliably in ~390–890 ms.
- **Remaining bottlenecks & next step:** Compound `ls && <failing runner>` crash sanitization, query-term FTS5 test fallback (`TY2_DIR`), `<anon@` outline filtering, and safe read-only `sed -n` range dedup/recovery are defensible generalized Phase P.3 wins (see [failure_analysis.md](failure_analysis.md)). Further live OpenCode runs are currently blocked by `HTTP 429 FreeUsageLimitError` (`retryAfterMs=4226000`, ~70 min), and no merge, push, tag, or PyPI publication has been performed. Also mirrored to [../phase_p/phase_p2_acceptance.md](../phase_p/phase_p2_acceptance.md) and [../phase_p/phase_p2_live_benchmarks.json](../phase_p/phase_p2_live_benchmarks.json).
