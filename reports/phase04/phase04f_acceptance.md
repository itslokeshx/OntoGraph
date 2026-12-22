# OntoGraph Phase 4F Acceptance Report — Security, Performance & Scalability

- **Date:** 2026-12-22
- **Branch:** `phase4` (starting commit `1922807154d31608cb9c1503020f228de327046e`; not merged into `main`, not pushed)
- **Overall Gate 4F Verdict:** **`PASS_WITH_WARNINGS`** *(explicit readiness split below — unexecuted platform/remote tests are NOT marked passed)*
  - **Local Linux Release (STDIO & loopback Streamable HTTP):** **`PASS`**
  - **Remote Non-Loopback / Live External OAuth IdP:** **`RESTRICTED / UNVERIFIED`** *(disabled by default unless `--allow-non-loopback --tls-terminated` + full OAuth/JWT configured)*
  - **macOS & Native Windows NTFS Parity:** **`UNVERIFIED`** *(Linux tested locally; `.github/workflows/mcp-compat.yml` CI matrix not yet executed on macOS/Windows runners; use WSL on Windows)*
- **Hardware / Runtime:** Linux Mint (`Linux-7.0.0-44-generic-x86_64-with-glibc2.39`), Intel Core i5-1135G7 (4C/8T, 8 logical threads), `15 GiB` RAM (`7.68 GiB` available at scalability start), Python `3.12.3`, `mcp==2.4.0`, `@modelcontextprotocol/conformance@0.2.0`.

---

## 1. Baseline vs Post-Phase 4F Checks

| Check | Phase 4E Baseline | Phase 4F Result | Status |
| --- | --- | --- | --- |
| Full core regression suite (`pytest -q`) | `170 passed, 9 skipped` | **`173 passed, 9 skipped`** (`28.82s`) | **PASS** |
| Offline ML regression suite (`tests/phase04 tests/phase03`) | `49 passed` | **`52 passed`** (`17.41s`) | **PASS** |
| Repository-wide Ruff (`src tests eval benchmarks scripts`) | `All checks passed!` | **`All checks passed!`** | **PASS** |
| Repository-wide `mypy src/ontograph` | `0` issues (`105` files) | **`0` issues (`105` files)** | **PASS** |
| Open Critical / High vulnerabilities (supported local config) | 1 High (`uvicorn proxy_headers=True`) + 4 Medium found in audit | **`0` open** (all 5 fixed & regression-tested) | **PASS** |
| `ontograph_real_400f` `find_symbol` `n=1` latency | `40.23 ms` | **`4.63 ms`** (`8.7×` faster) | **PASS** |
| `ontograph_real_400f` `find_symbol` `n=8` concurrent wall | `2,658.24–2,706.33 ms` | **`51.21 ms`** (`51.9–52.8×` faster!) | **PASS** |
| `ontograph_real_400f` `find_symbol` `n=16` concurrent wall | — | **`104.46 ms`** (`153.2 req/s`) | **PASS** |
| Official `@modelcontextprotocol/conformance@0.2.0` (applicable) | Not run | **`32/32` passed, `0` failed, `0` warnings** | **PASS** |
| `50,000`-file scalability tier (`synthetic_50000f`) | Not run | **`27.74s` index, `707.5 MiB` `VmHWM`, `198.9 MiB` disk, `100%` budget compliance** | **PASS** |
| Frozen source/model/dataset integrity | Intact | Empty diff; 3 SHA-256 digests unchanged | **PASS** |

---

## 2. Independent Security Audit & Remediations

Full report: [`phase04f_security_audit.md`](phase04f_security_audit.md).
Contract: [`../contracts/phase04f_production_hardening.md`](../../docs/contracts/phase04f_production_hardening.md).

1. **F-01 (High — Fixed):** `uvicorn.Config` defaulted to `proxy_headers=True`, allowing `X-Forwarded-For` spoofing to bypass rate limits. Fixed via `proxy_headers=False, server_header=False` and verified with rotating `X-Forwarded-For` hitting `429`.
2. **F-02 (Medium — Fixed):** SDK wrapper silently ignored unknown extra tool arguments. Fixed via `"additionalProperties": false` on all 7 schemas + `_RejectUnknownArgsMiddleware` returning `INVALID_INPUT`.
3. **F-03 (Medium — Fixed):** Inline log limit checked Python characters instead of UTF-8 bytes and HTTP `2 MiB` default mismatched Phase 4B. Fixed with UTF-8 byte validation and coherent limits (`STDIO`: `16 MiB`, `HTTP`: `8 MiB` body default / `4 MiB` inline default / `20 MiB` hard cap w/ `1 MiB` framing reserve; `log_path` up to `64 MiB`).
4. **F-04 (Medium — Fixed):** Loopback `effective_allowed_origins()` returned `[]`, rejecting valid same-origin `Origin: http://127.0.0.1:<port>`. Fixed to permit exact loopback origins while still rejecting cross-origins (`403`).
5. **F-05 (Medium — Fixed):** `get_index_status()` loaded all `nodes`/`refs`/`files` rows into Python `Counter` loops on every tool call. Fixed with SQL `GROUP BY` + O(1) `get_index_ready_meta()`.

---

## 3. Official MCP Conformance (`@modelcontextprotocol/conformance@0.2.0`)

Executed live against `ontograph` loopback Streamable HTTP:

| Spec Version | Scenario | Result |
| --- | --- | --- |
| `2026-07-28` | `tools-list` | **`4/4` PASS**, `0` failed, `0` warnings |
| `2026-07-28` | `caching` | **`7/7` PASS**, `0` failed, `0` warnings |
| `2026-07-28` | `http-header-validation` | **`14/14` PASS**, `0` failed, `0` warnings |
| `2026-07-28` | `dns-rebinding-protection` | **`2/2` PASS**, `0` failed, `0` warnings |
| `2025-11-25` | `tools-list` | **`3/3` PASS**, `0` failed, `0` warnings |
| `2025-11-25` | `dns-rebinding-protection` | **`2/2` PASS**, `0` failed, `0` warnings |
| `2026-07-28` | `server-stateless` | **N/A** *(expects dynamic `listChanged` notification mutations not exposed by static read-only server)* |
| `2026-07-28` | `http-custom-header-server-validation` | **N/A** *(expects `x-mcp-header` tool not used by OntoGraph)* |
| `2026-07-28` | Resources / Prompts / Completion / Elicitation / Sampling / Media scenarios | **N/A** *(OntoGraph exposes 7 read-only tools only)* |

---

## 4. Scalability Results (`reports/phase04/phase04f_scalability.json`)

Each tier ran in an isolated subprocess with immediate temp cleanup. Synthetic tiers stress-test indexing, storage, RSS, freshness, and MCP latency — they are **not** real-world retrieval-quality benchmarks.

| Tier | Kind | Indexed (`Cov%`) | Nodes / Edges | Disk (`MiB`) | Cold Idx (`ms`) | Peak `VmHWM` / Final `VmRSS` (`MiB`) | `find_symbol` `p95` | `trace` `p95` | `task_context` `p95` | `conc=8` (`ms`) | Budget % |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `ontograph_real_400f` | Real repo | `441` (`78.0%`) | `17,744 / 6,980` | `47.92` | `3,843.1` | `204.3 / 204.3` | `6.69 ms` | `21.64 ms` | `87.03 ms` | `51.21` | `100%` |
| `synthetic_100f` | Synthetic | `100` (`100%`) | `225 / 200` | `0.61` | `102.6` | `106.1 / 106.1` | `5.21 ms` | `5.87 ms` | `13.42 ms` | `51.03` | `100%` |
| `synthetic_1000f` | Synthetic | `1,000` (`100%`) | `2,241 / 2,000` | `4.18` | `628.1` | `118.8 / 118.8` | `6.57 ms` | `8.11 ms` | `85.40 ms` | `53.24` | `100%` |
| `synthetic_5000f` | Synthetic | `5,000` (`100%`) | `11,201 / 10,000` | `19.93` | `2,794.9` | `161.1 / 160.9` | `8.63 ms` | `8.98 ms` | `390.33 ms` | `62.38` | `100%` |
| `synthetic_10000f` | Synthetic | `10,000` (`100%`) | `22,401 / 20,000` | `39.58` | `5,857.5` | `215.0 / 199.1` | `14.27 ms` | `12.57 ms` | `716.75 ms` | `64.64` | `100%` |
| `synthetic_25000f` | Synthetic | `25,000` (`100%`) | `56,001 / 50,000` | `99.07` | `13,104.9` | `402.1 / 241.5` | `14.03 ms` | `19.29 ms` | `1,751.79 ms` | `98.82` | `100%` |
| `synthetic_50000f` | Synthetic | `50,000` (`100%`) | `112,001 / 100,000` | `198.87` | `27,737.8` | `707.5 / 297.9` | `25.86 ms` | `38.80 ms` | `3,401.25 ms` | `191.51` | `100%` |

- **Incremental sync (add / modify / rename / delete):** `35–44 ms` (`100f`), `142–173 ms` (`1Kf`), `684–741 ms` (`5Kf`), `1,248–1,320 ms` (`10Kf`), `3,105–4,272 ms` (`25Kf`), `5,658–5,898 ms` (`50Kf`).
- **Live freshness drift check (`check_live=True`):** `true` across all checked tiers (`100f`, `1Kf`, `5Kf`, `10Kf`).
- **Cold STDIO startup:** `999–1,117 ms` (`441f`–`5Kf`).
- **Note on real-repo details (`ontograph_real_400f`):** `441` indexed files (`14` partial, `0` failed, `66` excluded, `78.0%` parsed AST coverage).

---

## 5. Frozen Integrity & Changed Files

- **Frozen SHA-256 digests unchanged:**
  - `reports/phase03/test_evaluation_protocol.md`: `94cc6ef1fab0d55b314f640a16d6a9913ca557cd5674befffcc6d9ba3e930375`
  - `data/phase03/release_OntoGraph_20K_graphs_v1/SHA256SUMS`: `91fd7a46e000291ae84a4d160a25bad9997fc9d47e90524f1bf88e7c985753c2`
  - `data/phase03_test_release_OntoGraph_20K_graphs_v1/SHA256SUMS`: `ff299b799678a0dc6debeb0a7302b5739242a66419d47568bff2ebae3f48ea4f`
- **Narrowly scoped earlier-phase changes (documented & regression-tested):**
  - `src/ontograph/api.py`: SQL `GROUP BY` in `get_index_status()` + new O(1) `get_index_ready_meta()`.
  - `src/ontograph/intelligence/service.py`: `_open_with_status(..., check_live=False)` uses `get_index_ready_meta()`.
- **Phase 4F files:**
  - `src/ontograph/mcp/config.py`, `schemas.py`, `lifecycle.py`, `handlers.py`, `server.py`
  - `src/ontograph/cli.py` *(`--max-request-body-bytes` default `8_388_608`, added `--inline-log-max-bytes`)*
  - `tests/phase04/test_mcp_server.py`, `tests/phase04/test_phase04f_hardening.py`
  - `scripts/benchmark_phase04f_scalability.py`
  - `docs/contracts/phase04f_production_hardening.md`, `docs/mcp/README.md`
  - `reports/phase04/phase04f_security_audit.md`, `phase04f_scalability.json`, `phase04f_acceptance.md`

---

## 6. Known Limitations

- **`get_task_context` / `get_codebase_context` / `locate_bug_light` linear file-scan scaling at 25K–50K files:** `get_task_context` p95 hits `3.40s` at `50Kf` (while `find_symbol`, `trace_dependencies`, `expand_context`, and `get_index_status` stay `< 40 ms`!). Candidate optimization for future work: cached/indexed role metadata table or FTS-first prefiltering.
- **Offline reference tokenizers unavailable:** `tiktoken`, `tokenizers`, and `transformers` are not installed offline; `est_utf8_div3` (`x=false`) remains the explicitly labeled conservative estimator.
- **Synthetic vs real scale fixtures:** `100f`–`50Kf` tiers use compact multi-package Python/TS files; massive real-world monorepos with multi-thousand-line files and heavy AST fanout may consume higher RSS/indexing time.
- **Pattern-based redaction limits:** Defense-in-depth only; not a complete guarantee against arbitrary unlabeled secrets.
- **Remote IdP & macOS/Windows CI unexecuted here:** Kept explicitly unverified; non-loopback HTTP stays refused without full TLS + OAuth/JWT configuration.

Stopping after Phase 4F on branch `phase4` (Phase 4G not started, not published, not merged into `main`).
