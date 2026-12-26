# OntoGraph V2 — Phase K Acceptance Report

**Branch:** `v2`  
**Baseline commit:** `19679c6` (Phase J — `PASS_WITH_WARNINGS`)  
**Target release:** `ontograph-mcp 2.0.0` (local release readiness; **not** pushed, merged, or published)  
**Verdict:** **`PASS_WITH_WARNINGS`**

> Verdict rationale: All Linux production-readiness, MCP observability, cold-index optimization, security, packaging (`719.92 KiB` wheel / `681.67 KiB` sdist), lifecycle, and regression gates passed (`459 passed, 11 skipped, 0 failed`; `ruff` and strict `mypy` clean across `129` source files; `0` frozen Phase 1–3 diffs vs `f029286`). Verdict is **`PASS_WITH_WARNINGS`** rather than unconditional `PASS` because: (1) native Windows 11 and macOS runners remain **UNVERIFIED** on this Linux host, (2) trained model weights remain excluded from redistribution pending upstream dataset licensing review (`license_commit_verified=False`), and (3) live real-LLM evaluation remains limited to one free-tier model (`opencode/mimo-v2.6-flash-free`) with no external competitor head-to-head run.

---

## 1. Executive Summary

- **K.2 Phase J Audit:** Reconciled all `96/96` scheduled Phase J trials (`48` matched clean-cohort runs + `37` zero-token rate limits + `6` mid-turn rate-limit aborts + `5` unmatched non-rate-limited solved runs). Preserved both clean-cohort (`-27.65%` TPST, `-48.29%` fresh input, `-89.1%` terminal bytes, `12/12` vs `10/12`) and all-96 (`-3.80%` TPST, `-27.27%` FPST) metrics across README, docs, and website.
- **K.3 MCP Discovery & Observability:** Root-caused `mcp=0` on `10/12` Phase J Hybrid runs to OpenCode v2.6.6 Code Mode hiding MCP tools inside `execute` (`tools["ontograph"]`) without inline signatures. Added authoritative server-side counters (`initialize`, `tools/list`, per-tool `tools/call`, `resources/read`, delivered bytes) + opt-in local JSONL trace (`ONTOGRAPH_LOCAL_OBS_LOG`, zero outbound telemetry) + 6-path ledger counters (`direct_mcp`, `indirect_mcp`, `native_read`, `native_terminal`, `hook`, `cli_fallback`) + concise OpenCode Code Mode hint in `generate_ide_rules("opencode")`. Verified live on `opencode v2.6.6` (`2/2` non-trivial tasks invoked `locate_bug` via Code Mode; `1/1` trivial read skipped OntoGraph).
- **K.4 Cold-Indexing Reliability:** Profiled `PostHog/posthog` (`91bf421c...`, `77,780` discovered entries, `72,710` indexed, `833` partial, `0` failed) and eliminated bulk secondary-index + per-batch WAL thrash + FK-check overhead during empty cold builds (`>= 1,000` files) with crash-recovery index restoration in `initialize_or_verify_schema()`. Wall time fell **`411.39 s → 320.94 s` (`-21.99%`)**, `sqlite_stage` fell **`231.21 s → 175.43 s` (`-24.13%`)**, and `resolve_calls` fell **`103.58 s → 69.86 s` (`-32.55%`)** with exact graph parity (`835,698` symbols, `1,942,287` canonical edges, `quick_check=ok`, `0` FK violations).
- **K.5, K.7, K.9 Hardening:** Added persistent `default_state_root()` so ownership records survive cache wipes, XDG config resolution on POSIX, macOS NFC/case normalization, `<stdin>` guard on `forkserver` MP, corrupted-config `--repair` support, and clean sdist/wheel exclusions dropping the wheel from `745.96 KiB` to **`719.92 KiB`** (`30.08 KiB` headroom under `750 KiB`) and sdist to **`681.67 KiB`** (`0` weight/research/report files).

---

## 2. MCP Observability & Discovery Investigation (K.2 & K.3)

### Phase J 96-Trial Reconciliation (K.2)
- **Clean paired cohort (`12` complete cells = `48` matched runs):** Native `J0` TPST `71,574.9` (`10/12`), V1 `J1` (`f029286`) `52,675.4` (`11/12`), V2 MCP `J2` `66,603.7` (`9/12`), V2 Hybrid `J3` `51,783.2` (`12/12`, **`-27.65%` TPST**, **`-48.29%` FPST**, **`-89.1%` terminal bytes**).
- **Remaining `48` unmatched trials (fully accounted):** `37` zero-token provider rate-limit exits (`proc_rc=1`) + `6` mid-turn rate-limit aborts (`proc_rc=1`, `6,146–6,885` tok) + `5` unmatched non-rate-limited solved runs.
- **All `96` scheduled trials:** **`-3.80%`** TPST vs Native (`68,472.0` vs `71,180.4`), `-27.27%` FPST.

### OpenCode v2.6.6 Code Mode Discovery Root Cause (K.3)
- Live HTTP request inspection proved OpenCode v2.6.6 exposes only 12 native top-level tools to the LLM; MCP servers live behind `execute` under namespace `tools["ontograph"]` without inline signatures.
- Phase J JSONL trace audit confirmed `exec_total=21, exec_not_mcp=0, mcp_counted=21` (instrumentation did not miss calls; the model bypassed `execute` on `10/12` Hybrid runs because `AGENTS.md` did not show Code Mode call syntax).

### Changes & Live Proof (K.3)
- Added `initialize_calls`, `tools_list_calls`, `direct_mcp_calls`, `resources_read_calls`, `bytes_delivered_total`, `tool_call_counts`, and opt-in `append_local_obs_event()` in [`src/ontograph/mcp/observability.py`](../../src/ontograph/mcp/observability.py) and wired middleware/hooks in [`src/ontograph/mcp/server.py`](../../src/ontograph/mcp/server.py) (unwrapped `mcp==2.4.1` dict responses so delivered bytes are exact).
- Extended `session_metrics` in [`src/ontograph/intelligence/session_ledger.py`](../../src/ontograph/intelligence/session_ledger.py), [`src/ontograph/intelligence/adapters.py`](../../src/ontograph/intelligence/adapters.py), and [`src/ontograph/intelligence/terminal.py`](../../src/ontograph/intelligence/terminal.py) to track `direct_mcp_calls`, `indirect_mcp_calls`, `native_read_calls`, `native_terminal_calls`, `hook_calls`, and `cli_fallback_calls`.
- Added concise Code Mode guidance to `generate_ide_rules("opencode")` in [`src/ontograph/mcp/client_configs.py`](../../src/ontograph/mcp/client_configs.py) without forcing MCP on trivial single-file reads.
- **Verified live (both mock SSE and real `opencode/mimo-v2.6-flash-free`):**
  - Mock SSE test (`test_k3_opencode_rules_and_live_host_code_mode_trace`): `mcp.tools_call` (`locate_bug`, exact bytes > 0), `hook.mcp_observe` (`indirect: true`), and `MAX_COUPON_PCT = 90` delivered in turn-2 tool message.
  - Real LLM trials (`scripts/benchmark_phase_k.py --live-opencode`, `6/6` solved, `0` rate limits):
    - `K-LIVE-1` (bug fix + pytest, 38-file repo): `v2_hybrid` invoked `locate_bug` once (`2,836 B`, `indirect=1`), `78,825` vs `68,989` Native (`+14.3%`).
    - `K-LIVE-2` (multi-file trace): `v2_hybrid` invoked `locate_bug` once (`2,869 B`, `indirect=1`), **`32,622` vs `76,644` Native (`-57.4%` total tokens, `-55.9%` fresh input, `-44.5%` wall time, `6` vs `15` tool calls)**.
    - `K-LIVE-3` (trivial 1-file read): `v2_hybrid` correctly skipped OntoGraph (`mcp=0`, `host_tools_used=["read"]`, `solved=true`).

---

## 3. Cold-Indexing Root Cause & Measurements (K.4)

Target: `/home/loki/benchmarks/posthog` (`91bf421c3992a75773e7b2a5194978f76b57fa22`, `77,780` discovered, `72,710` indexed, `833` partial, `0` failed, `4,237` excluded).

| Metric / Stage | Baseline (`19679c6`) | After Phase K | Delta |
| --- | ---: | ---: | ---: |
| **Total wall time** | `411.39 s` | **`320.94 s`** | **`-90.45 s` (`-21.99%`)** |
| `discovery_and_hash` | `10.68 s` | `11.64 s` | `+0.96 s` |
| `source_cas` | `12.53 s` | `8.94 s` | `-3.59 s` |
| `parse_and_extract` | `105.12 s` | `82.08 s` | `-23.04 s` |
| `resolve_calls` + SQL | `103.58 s` | **`69.86 s`** | **`-33.72 s` (`-32.55%`)** |
| `sqlite_recreate_indexes` | — | `22.41 s` | single sorted pass |
| **`sqlite_stage` total** | `231.21 s` | **`175.43 s`** | **`-55.78 s` (`-24.13%`)** |
| `graph_compile` (OGCSR v1, `57.3 MB`) | `10.91 s` | `9.40 s` | `-1.51 s` |
| Peak RSS | `3,931.4 MiB` | `3,994.1 MiB` | `+62.7 MiB` |
| `index.db` size (WAL leftover `0 B`) | `4,002.38 MiB` | `3,951.76 MiB` | `-50.62 MiB` |
| Symbols / Refs / Canonical edges | `835,698` / `1,207,051` / `1,942,287` | `835,698` / `1,207,051` / `1,942,287` | **Exact parity** |
| `PRAGMA quick_check` / `foreign_key_check` | — | `ok` / `0` violations | Clean |

- CPU time (after): `226.06 s` user + `14.80 s` sys.
- `dbstat` top tables (MiB): `edges` (`800.41`), `refs` (`564.25`), `sqlite_autoindex_edges_1` (`410.30`), `extraction_cache` (`363.77`), `nodes` (`282.93`), `fts_docs` (`234.13`), `fts_files_data` (`196.04`), `sqlite_autoindex_lookup_deps_1` (`171.30`), `lookup_deps` (`153.60`), `idx_edges_source_file` (`130.68`).
- Crash safety verified (`test_k4_cold_bulk_mode_integrity_and_interrupted_recovery`): interrupted cold build leaves `ready_gen = 0`, never publishes `READY`, and `initialize_or_verify_schema()` automatically recreates any dropped secondary indexes on reopen.
- Note on `<stdin>` safety: guarded `forkserver` `ProcessPoolExecutor` on an existing `__main__.__file__` so stdin/REPL calls fall back cleanly to `ThreadPoolExecutor`.

---

## 4. Cross-Platform Results (K.5)

Full matrix in [`phase_k_platform_matrix.md`](phase_k_platform_matrix.md).
- **Linux (`x86_64`, Python 3.12.3):** **VERIFIED** (isolated install, spaces/Unicode paths, custom `XDG_CONFIG_HOME` / `XDG_STATE_HOME` / `XDG_CACHE_HOME`, read-only cache dir, symlinks, WAL concurrency, cancellation, STDIO MCP).
- **Windows 11 & macOS:** **UNVERIFIED** (no native runners available locally; code-level NFC/case folding and path rejections unit-tested; `scripts/install.ps1` strict CRLF verified at `11,214 B`, `0` bare LF).

---

## 5. Security Findings (K.6)

Verified in [`tests/phase08/test_phase_k_production_readiness.py`](../../tests/phase08/test_phase_k_production_readiness.py) (`test_k6_*`):
- Workspace jail rejects symlink escapes (`link_out.py`), path traversal (`../`), drive letters (`C:\`, `D:/`), backslashes, and NUL bytes.
- Adversarial files handled cleanly: malicious filenames (`bad;name'quote.py`), malformed UTF-8, binary files, syntax-error source, oversized files (`max_file_bytes` enforced).
- Indexing cancellation (`cancel_event`) raises `IndexCancelledError` without publishing `READY`.
- Recovery handles reject cross-workspace, cross-session, nonexistent, and expired lookups.
- Structured MCP logs and opt-in local observability logs redact credentials (`Bearer sk-live-...`, `ghp_...`).
- Corrupted SQLite ledger self-resets cleanly; read-only cache dir raises explicit `OSError`/`PermissionError`.
- Corrupted and `.pkl`-tainted model bundles raise `ArtifactVerificationError` (zero pickle execution).
- `torch` never imported on production read path (`torch_loaded=False`).

---

## 6. Distribution & Packaging Audit (K.7)

- Package: `ontograph-mcp==2.0.0`, Python `>=3.11`, MIT license (`LICENSE` included).
- Excluded 8 offline training-only scripts from wheel (`checkpoints.py`, `dataset.py`, `evaluation.py`, `export.py`, `lightgbm_ranker.py`, `losses.py`, `metrics.py`, `trainer.py`) and restricted `sdist` via `only-include`.
- **Wheel:** `737,194 B` (**`719.92 KiB`**, `30.08 KiB` below `750 KiB` ceiling; `129` files; `9` core deps; `0` weight/report/corpus/website files).
- **Sdist:** `698,027 B` (**`681.67 KiB`**, `139` files; `0` weight/report/corpus/website files).
- **Isolated install (`env -i`, no checkout, no `PYTHONPATH`, arbitrary cwd `/tmp`):**
  - `uv tool install <wheel>` succeeded.
  - `ontograph index` + real STDIO MCP handshake succeeded: `3` tools, **`1,605 B`** `tools/list` result, **`1,639 B`** JSON-RPC envelope (`<= 1,900 B`), **`384 B`** Markdown response (`<= 9,800 B`), `torch_loaded=False`.

---

## 7. Model Licensing Status (K.8)

- Source code is MIT-licensed ([`LICENSE`](../../LICENSE)); trained weights are **not** bundled or auto-downloaded (`0` `.npz`/`.safetensors`/`lightgbm_model.txt` files in wheel/sdist).
- `OntoGraph-20K v1.1` has `license_commit_verified=False` on `12,685` train/val + all `1,892` test rows ([`docs/release/licensing_review.md`](../../docs/release/licensing_review.md)).
- Deterministic `light_c1` ranking operates with zero external weight bundles; local verified bundles can be provisioned offline via `ontograph setup-gnn --from <local_dir>`.

---

## 8. Upgrade, Repair & Uninstall Verification (K.9)

Verified in `test_k9_lifecycle_ownership_survives_cache_wipe_repair_and_disconnect`:
- Ownership records moved to `default_state_root() / "install_ownership.json"` (with legacy fallback read from `default_cache_root()`), surviving full cache wipe (`shutil.rmtree(cache_root)`).
- `--repair` cleanly recovers corrupted OntoGraph-owned JSON/TOML config (with backup saved outside repo) and restores deleted OpenCode plugin.
- Repeated `setup` is idempotent (`config_action="unchanged"`, zero duplicate hooks/servers/rules).
- `--disconnect` removes only OntoGraph-owned MCP entries, adapters, and marked rules blocks while preserving unrelated user hooks, permissions, and repository source files byte-for-byte.
- Uninstall workflow documented in [`README.md`](../../README.md).

---

## 9. Regression Performance Results (K.10)

From [`reports/phase08/phase_k_benchmarks.json`](phase_k_benchmarks.json) (same Linux host vs `19679c6`):

| Workload | Result | Notes |
| --- | --- | --- |
| Exact symbol lookup (`inspect_symbol`) | `19.68 ms` p50 / `67.07 ms` p95 (`510 B`) | Hit `services/pricing.py` + `MAX_COUPON_PCT` |
| Vague NL localization (`locate_bug`) | `36.34 ms` p50 (`2,532 B`, `<= 9,800 B`) | Hit both `pricing.py` & `tax.py` via `compact_gnn` |
| Noisy diagnostic/log localization | `43.10 ms` (`2,476 B`, `<= 9,800 B`) | Hit `services/tax.py` via `light_c1` anchor |
| Multi-file impact tracing (`depth=2`) | `6.22 ms` (`270 B`, `<= 9,800 B`) | Caller `checkout` returned |
| Progressive status/expansion | `15.57 ms` (`229 B`) | `ready` reported |
| Terminal output compression (`pytest`) | `18,394 B → 678 B` (**`-96.31%`**, `65.48 ms`) | Failure retained |
| Cross-surface session deduplication | Saved **`2,314 B`** (`1.75 ms`) | `indirect_mcp=1, native_read=1, hook=2` |
| 1,050-file cold bulk index | `1,657.53 ms` (`4.67 MiB` DB, `11.16 ms` reindex) | `integrity_valid=true` |
| 1-file incremental sync (body / struct) | `84.4 ms` (body) / `176.47 ms` (struct) | Clean generation bump |
| Runtime flags | `peak_rss=790.5 MiB` (incl. `compact_gnn`), `torch_loaded=False` | 0 errors / 0 timeouts |

---

## 10. Test, Conformance, Invariant & Website Results (K.12)

| Command / Check | Result |
| --- | --- |
| `uv lock --check` | **PASS** (`Resolved 65 packages in 1ms`) |
| `.venv/bin/ruff check` | **PASS** (`All checks passed!`) |
| `.venv/bin/mypy` (strict) | **PASS** (`Success: no issues found in 129 source files`) |
| `.venv/bin/pytest -q -rs` | **PASS** (**`459 passed, 11 skipped, 2 warnings in 174.29s`**; same 11 optional ML skips: `torch`/`lightgbm`/`safetensors`) |
| `tests/phase08/test_phase_k_production_readiness.py` | **PASS** (`8 passed`) |
| Website (`npm run typecheck && npm run build`) | **PASS** (`tsc --noEmit` clean, `20 page(s) built in 4.54s`) |
| Frozen Phase 1–3 diff vs `f029286` | **PASS** (`0` bytes) |
| Install manifest parity (`cmp -s`) | **PASS** (byte-identical) |
| `scripts/install.ps1` CRLF | **PASS** (`11,214 B`, `0` bare LF) |
| Isolated `uv tool install` + `env -i` STDIO | **PASS** (`3` tools, `1,605 B` result / `1,639 B` env, `384 B` MD, `torch_loaded=False`) |
| Remaining `/tmp/og_k*` scratch dirs | Cleaned (`TEMP_CLEANUP_OK`) |

*(Note: 2 non-blocking `MCPDeprecationWarning`s come from `mcp` SDK 2026-07-28 `SEP-2577` deprecating `list_roots()`. Protocol conformance `32/32` was verified previously on unchanged transport framing.)*

---

## 11. Remaining Release Blockers (K.13)

See [`phase_k_release_blockers.md`](phase_k_release_blockers.md) for full details on `K-BLK-1` through `K-BLK-9`. Highest-priority open items:
1. **`K-BLK-1` (HIGH):** Model weight redistribution blocked on `OntoGraph-20K v1.1` upstream license verification (`license_commit_verified=False`). Does **not** block releasing the weight-free MIT core wheel.
2. **`K-BLK-2` (HIGH):** Native Windows 11 and macOS runners remain **UNVERIFIED**.
3. **`K-BLK-3` (MEDIUM):** PostHog 73K cold index is `320.94 s` / `3.99 GiB` RSS / `3.95 GiB` DB (progressive & crash-safe, post-2.0 RSS/schema compaction target).

---

## 12. Recommended Phase L Scope

1. Execute `workflow_dispatch` on `.github/workflows/mcp-compat.yml` (`windows-latest` & `macos-latest`) including `test_phase_k_production_readiness.py` and PowerShell `install.ps1` smoke test.
2. Finalize universal two-command onboarding UX (`uv tool install ontograph-mcp && ontograph setup`) with clear host-tier and optional-GNN disclosures.
3. With explicit owner approval only: configure PyPI trusted publishing for `ontograph-mcp==2.0.0`, publish release artifacts (MIT core wheel without unapproved model weights), and tag `v2.0.0`.
