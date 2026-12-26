# OntoGraph V2 — Phase G Acceptance Report

**Phase:** Phase G — Terminal Output Intelligence and Automatic Compression Engine  
**Branch:** `v2` (starting commit `4be695d`, `main` untouched at `f029286`)  
**Verdict:** `PASS_WITH_WARNINGS` *(all functional, security, correctness, and isolated wheel runtime gates PASS; one packaging-budget warning: wheel size is `707.04 KiB` vs `700.00 KiB` target — requesting revised packaging budget approval rather than stripping security or recovery functionality)*

---

## 1. Executive Summary

Phase G extends OntoGraph's local token optimization from repository code intelligence to terminal-driven workflows via a unified streaming terminal compression engine (`src/ontograph/intelligence/terminal.py`), bounded redacted local recovery storage (`TerminalRecoveryStore`), and safe non-shell CLI wrappers (`ontograph run` and `ontograph recover`).

Key verified outcomes:
- **G.0 Phase F follow-ups closed:** Hardened `EDIT-READY` verification so snapshot-less packs never falsely claim `[EDIT-READY]`, rejected control characters, added exact-content verification support, and fixed typed-variable credential assignment redaction (`DB_PASSWORD: str = "prod_secret_99"` redacted while `token: str` / `secret: str` / `password: string` remain intact).
- **Finding H fixed:** Replaced aggressive all-number normalization on diagnostic lines with structured `diagnostic_fingerprint()`, preserving distinct HTTP status codes (`500`/`502`/`503`/`504`), compiler error codes (`TS2322`/`TS2345`, `F401`/`E501`, `E0308`), SQLSTATE codes (`23505`/`23503`), and assertion expected/actual values (`8000` vs `9980`, `0` vs `4`) while collapsing volatile timestamps, UUIDs, pointers, durations, and request/worker IDs.
- **Measured Phase F (`4be695d`) vs Phase G improvement:** Diagnostic retention increased from `23/30` to `30/30` across the 10-workload benchmark suite (`reports/phase08/phase_g_benchmarks.json`), small outputs (`<= 2,048 B`) bypass untouched (`0%` overhead instead of Phase F's `-214%` / `-76%` wrapper bloat), aggregate payload shrank from `175,874 B` to `7,711 B` (`95.62%` reduction; `95.32%` cumulative including recovery), median compression overhead was `3.71 ms`, and `16 MiB` streaming stayed at `42.04 MiB` Peak RSS (`+0.57 MiB` over `512 B` baseline).
- **All invariants preserved:** Zero GNN retraining, zero frozen Phase 1–3 diffs (`0 B`), zero `torch` imports on read paths, zero command execution tools in MCP, compact `tools/list` at `1,605 B` result / `1,639 B` JSON-RPC envelope (`<= 1,900 B`), manifest parity (`cmp -s`), strict CRLF `scripts/install.ps1`, zero IDE hooks installed, and `433 passed, 11 skipped, 0 failed`.

---

## 2. G.0 Preflight & Phase F Verification Findings

Verified starting state on `v2` at `4be695d`:
- Frozen Phase 1–3 diff vs `f029286`: `0` bytes.
- Two narrow defects confirmed and fixed before Phase G work:
  1. **Snapshot-less `EDIT-READY` fallback:** `src/ontograph/context_packing/markdown_renderer.py` previously passed `snapshot_id=snap_id or "verified"` into `verify_edit_ready_span()`. Removed the `"verified"` fallback across all three renderers (`_render_bug_localization_raw`, `_render_task_context`, `_render_symbol_lookup`) and hardened `src/ontograph/context_packing/contracts.py:verify_edit_ready_span()` to reject control characters and support `expected_text` exact-content checks.
  2. **Typed-variable credential assignment redaction:** `src/ontograph/inputs/security.py:_ENV_SECRET_RE` and `src/ontograph/retrieval/diagnostics.py:is_benign_secret_or_type()` missed assignments with inline type annotations such as `DB_PASSWORD: str = "prod_secret_99"` and `const token: string = "live_token_abc123"`. Updated both so real typed assignments are redacted while type declarations (`token: str`, `secret: str`, `password: string`, `api_key: Optional[str]`) remain untouched.

---

## 3. Architecture & Changes Implemented

| File | Summary of Changes |
|---|---|
| `src/ontograph/intelligence/terminal.py` | New unified Phase G engine: `diagnostic_fingerprint()` (Finding H fix), `StreamingTerminalCompressor` (bounded-memory thread-safe incremental UTF-8 streaming, binary detection, ANSI/OSC/control stripping, triple-backtick escaping, 5 format detectors including `<= 64 KiB` single-line minified JSON, `<= 2,048 B` bypass, negative `reduction_pct`, omitted-group disclosure, internal adapter metadata), `TerminalRecoveryStore` (redacted zlib SQLite WAL store outside repo, `0o600`, TTL, record/byte/disk quotas with WAL checkpoint & `VACUUM`, corruption self-reset, workspace + session isolation, cumulative recovery accounting), and `run_wrapped_command()` (`shell=False`, exact argv & CWD preservation, POSIX `start_new_session` + `SIGINT`/`SIGTERM` process-group forwarding, concurrent stdout/stderr drain threads, exact exit codes, `--raw`/TTY passthrough, error fallback). |
| `src/ontograph/intelligence/v2_tools.py` | Delegated `compress_cli_output()` directly to `StreamingTerminalCompressor`, removing 93 lines of legacy duplicated compression logic. |
| `src/ontograph/cli.py` | Added `ontograph run` and `ontograph recover` subcommands; upgraded `ontograph compress` to stream `16 KiB` chunks directly through `StreamingTerminalCompressor`. |
| `src/ontograph/context_packing/contracts.py` | Hardened `verify_edit_ready_span()` against control characters and added `expected_text` exact source fidelity check. |
| `src/ontograph/context_packing/markdown_renderer.py` | Removed `snap_id or "verified"` fallback on `EDIT-READY` verification. |
| `src/ontograph/inputs/security.py`, `src/ontograph/retrieval/diagnostics.py` | Fixed typed-variable credential assignment redaction while preserving benign typed parameter annotations. |
| `tests/phase08/test_phase_g_terminal_intelligence.py` | 12 comprehensive regression & adversarial tests covering G.0–G.13. |
| `scripts/benchmark_phase_g.py`, `reports/phase08/phase_g_benchmarks.json` | Reproducible comparative Phase F (`4be695d`) vs Phase G benchmark + `512 B`–`16 MiB` streaming sweep. |

---

## 4. Command Wrapper & Stream Semantics (`ontograph run`)

- **Process execution:** Strictly `subprocess.Popen(cmd, shell=False, ...)` with exact argv preservation (spaces, Unicode, and shell metacharacters `;`, `&&`, `|`, `$(...)` are never interpreted by a shell) and exact caller CWD preservation (`--workspace` scopes cache/authorization only and never calls `chdir`).
- **Exit codes & launch failures:** Preserves exact child exit codes (`0`, `1`, `2`, arbitrary non-zero `N`, POSIX signal `128 + sig`). Launch failures return standard POSIX codes (`127` `command_not_found`, `126` `permission_denied`/OS error, `2` missing command). Compression failures fall back cleanly and still return the child's actual exit code.
- **Signal handling (Linux/POSIX verified):** Launches child in a new process group (`start_new_session=True`), forwards `SIGINT` (`KeyboardInterrupt` -> exit `130`) and `SIGTERM` (exit `143`) via `os.killpg`, escalates to `SIGKILL` after `2.0 s` if stuck, leaving zero orphan grandchildren.
- **Deadlock & binary safety:** Concurrent daemon threads drain `stdout` and `stderr` in `16 KiB` chunks (verified with `> 512 KiB` simultaneous stdout + stderr without deadlock). Binary streams (`\x00` or `> 30%` non-text control bytes in first `4 KiB`) are detected and never corrupted into Markdown; `--raw` and interactive TTY commands (`vim`, `less`, `ssh`, etc.) pass through directly.

---

## 5. Small-Output Bypass & Honest Accounting

- Exact byte-boundary behavior (`SMALL_OUTPUT_BYPASS_BYTES = 2,048`):
  - `0`, `1`, `2,047`, `2,048` B textual outputs bypass unchanged (`bypassed=True`, `redacted=False`, exact original stdout/stderr separation, `0` recovery record written) when `max_bytes >= 2,048` and `--force-compress` is unset.
  - `2,049` B triggers streaming compression (`bypassed=False`, `redacted=True`).
  - Explicit `--max-bytes < 2,048` (e.g., `--max-bytes 512`) overrides the small-output bypass and enforces the requested ceiling.
  - Explicit `--raw` bypasses compression and budget ceilings entirely.
- **Measured-only accounting:** Reports exact UTF-8 raw bytes, compressed bytes, recovered bytes, cumulative bytes, and honest `reduction_pct` (including negative percentages when small forced inputs expand). `WorkspaceROILedger.record()` receives `raw_source_bytes_avoided=0` so terminal compression never fabricates source-read avoidance, full-session savings, or USD savings.

---

## 6. Recovery Store & Security Boundaries (`ontograph recover`)

- Stored strictly outside indexed repositories at `<cache_dir>/terminal_recovery.sqlite` (`0o600` permissions, SQLite WAL mode).
- **Zero raw secrets on disk:** Every line passes through `ProductionRedactor` before entering the recovery buffer, and `argv` is redacted before persistence. Verified against raw SQLite bytes AND decompressed `zlib` blobs.
- **Scoped access control:** Handles (`trun_<token>`) are bound to `workspace_id` and hashed `session_id`; wrong workspace or wrong session returns `FORBIDDEN`. Handles survive restarts, expire via TTL (`EXPIRED`), reject malformed/unknown IDs (`INVALID_HANDLE` / `NOT_FOUND`), and self-reset on SQLite corruption.
- **Bounded quotas:** Per-run body cap `2 MiB` (`MAX_STORED_RECORD_BYTES`), store cap `32` records and `16 MiB` total disk usage enforced via oldest-first eviction + `PRAGMA wal_checkpoint(TRUNCATE)` / `VACUUM`.
- **MCP boundary preserved:** MCP exposes zero command execution tools, and `expand_context` rejects CLI `trun_*` handles with `INVALID_HANDLE` (`is_error=True`).

---

## 7. Benchmark Summary (Phase F `4be695d` vs Phase G)

Full reproducible data in `reports/phase08/phase_g_benchmarks.json` (`scripts/benchmark_phase_g.py`, Linux x86_64, Python 3.12.3, SQLite 3.45.1, 8 CPUs; `rtk` not installed locally — no fabricated competitor figures). Token estimates below use `ceil(utf8_bytes / 4)` approximation; primary measurements are exact UTF-8 bytes.

| Workload | Raw B | Phase F B (Retained) | Phase G B (Retained) | Phase G Red. % | Bypass | Overhead p50 |
|---|---:|---:|---:|---:|---|---:|
| `A_short_success` | 42 | 132 (`2/2`) | 42 (`2/2`) | 0.00% | Yes | 0.09 ms |
| `B_small_fail` | 140 | 247 (`2/2`) | 140 (`2/2`) | 0.00% | Yes | 0.11 ms |
| `C_verbose_passing_tests` | 20,728 | 512 (`1/1`) | 609 (`1/1`) | 97.06% | No | 14.72 ms |
| `D_failing_tests_distinct_assertions` | 12,780 | 839 (`5/6`) | 962 (`6/6`) | 92.47% | No | 3.72 ms |
| `E_compiler_linter_errors` | 8,660 | 576 (`6/6`) | 678 (`6/6`) | 92.17% | No | 3.70 ms |
| `F_git_diff_large` | 25,361 | 534 (`0/2`) | 803 (`2/2`) | 96.83% | No | 8.70 ms |
| `G_search_output_large` | 28,760 | 2,234 (`1/1`) | 2,394 (`1/1`) | 91.68% | No | 7.90 ms |
| `H_repetitive_logs_http_sql_secret` | 40,624 | 490 (`3/6`) | 817 (`6/6`) | 97.99% | No | 20.66 ms |
| `I_structured_json` | 17,058 | 303 (`2/3`) | 606 (`3/3`) | 96.45% | No | 2.66 ms |
| `J_ordinary_noncompressible_log` (+recover) | 21,721 | 558 (`1/1`) | 660 (+517 rec) (`1/1`) | 96.96% (94.58% cum) | No | 3.63 ms |
| **Aggregate (10 workloads)** | **175,874** | **6,425 (`23/30`)** | **7,711 (`30/30`)** | **95.62% (95.32% cum)** | **2/10** | **3.71 ms med** |

Streaming scale sweep (isolated subprocesses, `capture_recovery=True`):

| Input Size | Output B | Reduction % | Wall p50 | Peak RSS | Storage Truncated |
|---:|---:|---:|---:|---:|---|
| `512 B` | 512 B | 0.00% | 1.13 ms | 41.47 MiB | False |
| `2,048 B` | 2,048 B | 0.00% | 1.71 ms | 41.47 MiB | False |
| `16,384 B` | 358 B | 97.81% | 12.11 ms | 41.47 MiB | False |
| `65,536 B` | 381 B | 99.42% | 29.75 ms | 41.47 MiB | False |
| `1,048,576 B` | 341 B | 99.97% | 404.53 ms | 42.61 MiB | True |
| `16,777,216 B` | 406 B | 100.00% | 6,401.27 ms | 42.04 MiB | True |

- Exit codes preserved: `10/10` (`all_exit_codes_preserved: true`)
- Secret leaks: `0` (`all_zero_secret_leaks: true`)
- Command executions per run (including post-recovery): `1/1` (`all_single_command_execution: true`)
- Recovery SQLite DB disk usage across benchmark runs: `229,376 B` (`224.0 KiB`)

---

## 8. Verification Gate Results

| Check | Result |
|---|---|
| `uv lock --check` | PASS (`65` packages) |
| `.venv/bin/ruff check` | PASS (`0` issues) |
| `.venv/bin/mypy` (strict) | PASS (`127` source files, `0` errors) |
| `.venv/bin/pytest -q -rs` | PASS (`433 passed, 11 skipped, 0 failed`) |
| Dedicated Phase G suite (`test_phase_g_terminal_intelligence.py`) | PASS (`12 passed in 2.93s`) |
| Frozen Phase 1–3 diff vs `f029286` | PASS (`0` bytes) |
| Install manifest parity (`cmp -s`) | PASS (byte-identical) |
| `scripts/install.ps1` CRLF | PASS (`0` bare LF) |
| Compact MCP `tools/list` (isolated `env -i` wheel) | PASS (`3` tools, `1,605 B` result / `1,639 B` JSON-RPC envelope `<= 1,900 B`, zero shell exec tool) |
| Isolated `env -i` wheel CLI (`ontograph run`/`recover`) + STDIO `locate_bug` | PASS (`373 B <= 9,800 B`, `torch_loaded=False`) |
| Wheel audit (`ontograph_mcp-2.0.0-py3-none-any.whl`) | **WARNING (`707.04 KiB` / `724,004 B`, `+7.04 KiB` over `700 KiB` target; `0` stray artifacts, `9` core deps, `0` new deps)** |

---

## 9. Explicit Answers to Required Phase G Acceptance Questions

1. **Were Phase F follow-up defects (`EDIT-READY` fidelity & typed-param redaction) verified and resolved?**  
   **Yes.** Removed `snap_id or "verified"` bypass in `markdown_renderer.py`, hardened `verify_edit_ready_span()` in `contracts.py`, and fixed typed-variable credential assignment redaction (`DB_PASSWORD: str = "prod_secret_99"` redacted while `token: str`/`secret: str`/`password: string` remain intact).
2. **Is `ontograph run` strictly `shell=False` with exact argv, CWD, and exit-code preservation?**  
   **Yes.** Verified across spaces, Unicode, shell metacharacters, `--workspace` non-chdir, exit codes `0`/`1`/`2`/`42`/`126`/`127`/`130`/`143`, and compression-error fallback.
3. **Does signal forwarding prevent orphan child processes?**  
   **Yes on Linux/POSIX.** Verified via live subprocess `SIGINT` (`130`) and `SIGTERM` (`143`) tests confirming child and grandchild termination via `os.killpg`. (Windows fallback uses `proc.terminate()`/`proc.kill()`, not live-tested on Windows.)
4. **Is Finding H resolved without losing diagnostic codes or distinct assertion values?**  
   **Yes.** Verified `HTTP 500`/`502`/`503`/`504`, `SQLSTATE 23505`/`23503`, `TS2322`/`TS2345`, `F401`/`E501`, `E0308`, and distinct assertions (`8000` vs `9980`, `0` vs `4`) stay distinct while volatile tokens collapse.
5. **Does small-output bypass trigger accurately at the exact `2,048 B` boundary and yield to `--max-bytes < 2048` and `--raw`?**  
   **Yes.** Verified at `0`, `1`, `2,047`, `2,048` (exact passthrough, `redacted=False`, no recovery row) and `2,049` (compressed, `redacted=True`), plus `--max-bytes 512` and `--raw`.
6. **Is streaming memory bounded under large output (`16 MiB`) and simultaneous stdout/stderr?**  
   **Yes.** Simultaneous `> 512 KiB` stdout+stderr completed with zero deadlock; `16 MiB` streaming ran at `42.04 MiB` Peak RSS (`+0.57 MiB` above `512 B` baseline).
7. **Is recovery strictly local, bounded, redacted, workspace- & session-scoped, and never rerunning commands?**  
   **Yes.** Verified `0` raw secrets in raw SQLite bytes and decompressed zlib blobs, `FORBIDDEN` on wrong workspace/session, quota eviction with `VACUUM`, corruption self-reset, restart persistence, and exact `1` command execution across run + recovery.
8. **Does MCP remain strictly read-only with compact `tools/list <= 1,900 B` and zero CLI handle leakage?**  
   **Yes.** `3` tools (`locate_bug`, `inspect_symbol`, `expand_context`), `1,605 B` result / `1,639 B` envelope, and `expand_context` rejects CLI `trun_*` handles (`INVALID_HANDLE`, `is_error=True`).
9. **Are all byte/token metrics measured honestly without fabricated USD or full-session claims?**  
   **Yes.** Negative `reduction_pct` is reported honestly, token counts are clearly labeled as `ceil(bytes/4)` approximations alongside exact UTF-8 bytes, and `WorkspaceROILedger` receives `raw_source_bytes_avoided=0` (`est_usd_saved == 0.0`).
10. **Were any competing terminal compressors (`rtk`) benchmarked locally?**  
    **No.** `rtk` is not installed locally (`rtk_installed: false`), so no external competitor figures were fabricated.
11. **Which operating systems were live-verified?**  
    **Linux (`Linux-7.0.0-56-generic-x86_64`) only.** Windows behavior was not live-tested in this environment.
12. **Is automatic IDE interception implemented yet?**  
    **NO.** Phase G intentionally does not install IDE hooks or automatic shell/editor interception; only the core CLI engine and internal adapter metadata (`metadata["ontograph_compressed"]`, etc.) were implemented. Automatic IDE adapters are deferred to Phase H.
13. **What is the exact wheel size and packaging recommendation?**  
    **`707.04 KiB` (`724,004 B`)**, which is `+7.04 KiB` above the `700.00 KiB` target because Phase F ended at `694.73 KiB` (`5.27 KiB` remaining headroom). After eliminating `93` lines of duplicate compression logic in `v2_tools.py` and reusing existing security/markdown/workspace modules, further reduction below `700 KiB` would require removing capabilities or obfuscating code. **Requesting owner approval to revise the v2 wheel budget to `725 KiB` (or `750 KiB` through Phase H) before proceeding to Phase H.**
