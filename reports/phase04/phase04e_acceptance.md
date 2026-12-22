# OntoGraph Phase 4E Acceptance Report — Universal Production-Grade MCP Server

- **Date:** 2026-12-22
- **Branch:** `phase4` (starting commit `e734c0856cd571b165494bb23900c695de8d1886`; not merged into `main`, not pushed)
- **Gate 4E Verdict:** **`PASS_WITH_WARNINGS`** *(engineering & local Linux protocol gate passed; warnings reflect external items not runnable offline/locally: official `@modelcontextprotocol/conformance` CLI not installed, proprietary GUI IDEs documentation-verified only, external live OAuth IdP & native Windows filesystem security parity not yet exercised)*
- **SDK & Spec Versions:** Official Python MCP SDK **`mcp==2.4.0`** (`mcp-types==2.4.0`), pinned in `pyproject.toml` `[project.optional-dependencies] mcp` and locked in `uv.lock`; latest protocol **`2026-07-28`** (`mode="auto"`, stateless core, `server/discover`, cache hints) + legacy handshake **`2025-11-25`** (`mode="legacy"`); `output_mode="text"` verified for `2025-03-26`-style text-only adapters.
- **Hardware / Runtime:** Linux Mint (`Linux-7.0.0-44-generic-x86_64-with-glibc2.39`), Intel Core i5-1135G7 (4C/8T), Python `3.12.3`.

---

## 1. Baseline vs Post-Implementation Checks

| Check | Phase 4D Baseline | Phase 4E Result | Status |
| --- | --- | --- | --- |
| Full core regression suite (`pytest -q`) | `165 passed, 9 skipped` | **`170 passed, 9 skipped`** (`25.39s`) | **PASS** |
| Offline ML regression suite (`tests/phase04 tests/phase03`) | `44 passed` | **`49 passed`** (`14.44s`) | **PASS** |
| Repository-wide Ruff (`src tests eval benchmarks scripts`) | `All checks passed!` | **`All checks passed!`** | **PASS** |
| Repository-wide `mypy src/ontograph` | `0` issues (`95` files) | **`0` issues (`105` files)** | **PASS** |
| Incremental MCP overhead target (`<= 50.0 ms` p95) | — | **`33.768 ms`** max observed (`3.5–6.8 ms` typical HTTP) | **PASS** |
| Non-bug ML isolation (`torch`/`lightgbm` unloaded) | — | `False / False` (fresh subprocess & benchmark verified) | **PASS** |
| Frozen Phase 1–4D & `artifacts/` diff | — | Empty | **PASS** |
| Frozen SHA-256 digests (`protocol`, train/val, test) | `94cc6ef1...`, `91fd7a46...`, `ff299b79...` | Exact match | **PASS** |

---

## 2. Tool Registry & Compatibility

Seven focused read-only tools registered on both `stdio` (default) and `streamable-http`, all with `ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)`:

1. `get_codebase_context`
2. `get_task_context` (`use_bug_ranker=False` — never loads `torch`/`lightgbm`)
3. `locate_bug` (Phase 4B distillation + lazy Phase 4A `fast`/`graph`/`light`, explicit `deg`/`ranker` reporting on fallback)
4. `find_symbol`
5. `trace_dependencies` (`mode="trace"` or `mode="impact"`)
6. `expand_context` (Phase 4D `BudgetedExpansionStore`, principal/workspace/snapshot/TTL bound)
7. `get_index_status` (includes non-sensitive `caps.modes` inference availability)

No pre-existing public MCP tools (`localize_and_prune`, `get_repo_context`) existed in this repository.
Client compatibility matrix (13 clients + generic modern/legacy): [`docs/mcp/README.md`](../../docs/mcp/README.md).
Setup guides: [`docs/mcp/clients.md`](../../docs/mcp/clients.md).
Contract: [`docs/contracts/phase04e_mcp.md`](../../docs/contracts/phase04e_mcp.md).

---

## 3. Benchmarks & Wire Size Measurements

Source receipt: [`phase04e_benchmarks.json`](phase04e_benchmarks.json) (`n=20` warm trials per operation; `auto` modern `2026-07-28` mode returns `structured_content` with `content=[]`, avoiding ~2× payload duplication).

| Suite / Tool | Direct `p95` | MCP In-Proc `p95` (`Δ`) | HTTP Loopback `p95` (`Δ`) | App Payload | MCP Wire Bytes | Hypothetical Dup `both` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `full_stack_web_13f` `get_codebase_context` | `4.285 ms` | `7.167 ms` (`+2.882`) | `8.554 ms` (`+4.269`) | `2,003 B` | `2,292 B` (`content=0`) | `4,295 B` |
| `full_stack_web_13f` `get_task_context` | `6.572 ms` | `8.740 ms` (`+2.168`) | `10.380 ms` (`+3.808`) | `2,621 B` | `2,910 B` (`content=0`) | `5,531 B` |
| `full_stack_web_13f` `find_symbol` | `4.232 ms` | `5.328 ms` (`+1.096`) | `7.744 ms` (`+3.512`) | `465 B` | `754 B` (`content=0`) | `1,219 B` |
| `ontograph_400f` `get_codebase_context` | `93.794 ms` | `99.306 ms` (`+5.512`) | `125.078 ms` (`+31.284`) | `3,060 B` | `3,349 B` (`content=0`) | `6,409 B` |
| `ontograph_400f` `get_task_context` | `95.270 ms` | `129.038 ms` (`+33.768`) | `102.107 ms` (`+6.837`) | `3,761 B` | `4,050 B` (`content=0`) | `7,811 B` |
| `ontograph_400f` `find_symbol` | `36.265 ms` | `64.768 ms` (`+28.503`) | `40.717 ms` (`+4.452`) | `443 B` | `732 B` (`content=0`) | `1,175 B` |

- **Cold STDIO startup:** `949.853 ms` (`13f`) / `976.656 ms` (`400f`).
- **Peak RSS (`VmHWM`):** `107.207 MiB` (`13f`) / `228.348 MiB` (`400f`).
- **8 concurrent HTTP `find_symbol` calls:** `75.751 ms` (`13f`) / `2,706.328 ms` (`400f`, Python GIL contention across 8 CPU-bound SQLite/AST-index worker threads).
- **Bugs caught & fixed during testing/benchmarking:**
  1. Removed duplicate Python `redirect_stdout_to_stderr()` wrapper in `run_stdio()` — `mcp==2.4.0` `stdio_server()` natively claims fd 0/1 and redirects stray fd 1 writes to stderr.
  2. Fixed `build_mcp_server()` so `token_verifier` is only passed to `MCPServer` alongside `AuthSettings` (loopback `--token-env` mode wraps `/mcp` directly with `AuthenticationMiddleware` + `AuthContextMiddleware` + `_LoopbackBearerGuard`).
  3. Removed invalid `authorized_log_roots=` kwarg in `handle_locate_bug()` (`InferenceEngine.locate_input` enforces workspace root confinement internally).
  4. Eliminated redundant `state.index_status()` SQLite scan in `handle_get_task_context()` and `handle_locate_bug()` using `workspace_id_for()` — cut `ontograph_400f:get_task_context` HTTP incremental `p95` from `65.720 ms` to **`6.837 ms`**!

### Estimator Discrepancy Characterization (`est_utf8_div3`, `exact=False`)

| Category | Chars | UTF-8 Bytes | `est_utf8_div3` | Est / Char |
| --- | ---: | ---: | ---: | ---: |
| `ascii_python` | `105` | `105` | `35` | `0.333` |
| `unicode_cjk_emoji` | `35` | `96` | `32` | `0.914` |
| `minified_js` | `64` | `64` | `22` | `0.344` |
| `json_escaped` | `159` | `159` | `53` | `0.333` |

---

## 4. Security & Protocol Verification Summary (`tests/phase04/test_mcp_server.py`)

- Real STDIO subprocess client (`mode="auto"` `2026-07-28`, `mode="legacy"` `2025-11-25`, `--output-mode text`) exercising all 7 tools, stdout purity, 500/5,000/50,000-line logs, secret redaction, zero raw-log echo, degraded fallback honesty (`deg=True, ranker="light_c1"`), path traversal, `.env`/`server.key` rejection, out-of-bounds args, and graceful shutdown.
- Real loopback Streamable HTTP server (`uvicorn`): `/healthz` non-sensitive check, `Host` DNS-rebinding rejection (`421`), cross-origin `Origin` rejection (`403`), `nosniff` + `no-store` headers, rate limit (`429`), 8× concurrent calls, static loopback bearer (`401` missing/wrong, `200` valid), and non-loopback refusal without `--allow-non-loopback` + `--tls-terminated` + OAuth/JWT.
- Real RS256 OAuth/JWT (`WorkspaceJWTVerifier` + `AuthSettings(validate_token_resource=True)`): rejects bad `aud` (`401`), expired (`401`), `alg=none` (`401`), missing scope (`403`), wrong `workspaces` claim (`UNAUTHORIZED_PATH`), and cross-principal expansion handle reuse (`INVALID_HANDLE` for `bob` using `alice`'s handle).
- Missing index (`NOT_INDEXED`), symlink escape (`UNAUTHORIZED_PATH`), post-sync stale handle (`STALE_HANDLE`), all 13 client config generators (spaces + Unicode, zero file writes), CLI `doctor --mcp` / `mcp-config` / legacy `doctor`.

---

## 5. Unresolved Limitations & Warnings

1. **External conformance CLI unavailable offline:** `@modelcontextprotocol/conformance` is not installed locally; conformance was verified via official `mcp==2.4.0` `Client` across both transports and protocol modes.
2. **Client GUI smoke testing pending:** All 12 vendor clients + Devin are **documentation-verified** only; only generic `mcp==2.4.0` clients (`2026-07-28` & `2025-11-25`) are protocol-tested in CI here.
3. **Remote non-loopback IdP untested live:** Non-loopback exposure remains refused by default unless operator supplies `--allow-non-loopback --tls-terminated` and full OAuth/JWT config; external IdP integration was not run against a live public IdP.
4. **Native Windows security parity unverified:** `.github/workflows/mcp-compat.yml` provides the reproducible macOS/Windows CI matrix, but NTFS reparse-point/junction security has not been tested natively on Windows.
5. **Concurrent CPU-bound scaling on `400f`:** 8 simultaneous HTTP `find_symbol` calls completed in `2.71s` due to Python GIL contention inside CPU-bound index lookups; acceptable for local single-developer agent traffic, worth addressing if multi-user HTTP concurrency scales up.
6. **Extra unknown kwargs in `MCPServer` tool wrapper:** SDK-generated schemas ignore unknown extra kwargs while rejecting invalid types/enums/ranges; documented transparently.
7. **Package publication:** OntoGraph is not published to PyPI yet; `pipx`/`uvx` public install commands should not be advertised until published.

---

## 6. Changed Files (Phase 4E)

- `pyproject.toml`, `uv.lock` *(pinned optional extra `mcp = ["mcp==2.4.0"]`)*
- `src/ontograph/mcp/` (`__init__.py`, `config.py`, `auth.py`, `errors.py`, `observability.py`, `schemas.py`, `lifecycle.py`, `handlers.py`, `server.py`, `client_configs.py`)
- `src/ontograph/cli.py` *(added `serve`, `mcp-config`, extended `doctor --mcp`)*
- `tests/phase04/test_mcp_server.py`
- `scripts/benchmark_phase04e_mcp.py`
- `docs/contracts/phase04e_mcp.md`
- `docs/mcp/README.md`, `docs/mcp/clients.md`
- `.github/workflows/mcp-compat.yml`
- `reports/phase04/phase04e_benchmarks.json`, `reports/phase04/phase04e_acceptance.md`

Stopping after Phase 4E on branch `phase4` (Phase 4F not started, not merged into `main`, not pushed).
