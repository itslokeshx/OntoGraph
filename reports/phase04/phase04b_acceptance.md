# OntoGraph Phase 4B Acceptance Report — Intelligent Input Processing & Diagnostic Distillation

- **Date:** 2026-12-22
- **Branch:** `phase4` (continuing from Phase 4A commit `918544f02a63a5a8432870fd23a9ac83861116ce`; not merged into `main`)
- **Gate 4B Verdict:** **`PASS`**
- **Hardware / Runtime:** Linux Mint (`Linux-7.0.0-44-generic-x86_64-with-glibc2.39`), Intel Core i5-1135G7 (4C/8T), Python `3.12.3`

---

## 1. Gate 4B Checklist

| Criterion | Status | Evidence |
| --- | --- | --- |
| Natural-language requests work cleanly | **PASS** | `DiagnosticInput(query="Add Google OAuth authentication")` classified as `natural_language`, `is_bug_diagnostic=False`, preserves NL task without forcing bug extraction. |
| Large inline & local-file logs handled safely | **PASS** | `500`, `5,000`, and `50,000`-line logs tested both inline (zero temp files) and via descriptor-verified local file. Exact UTF-8 byte lengths validated (multi-byte CJK test rejected above `16 KiB` UTF-8 even under `16,384` chars). Oversized inline logs return `REJECTED` advising `log_path`; deadlines/caps return `PARTIAL`. CRLF/LF, partial final line, overlong `>64 KiB` lines, and malformed UTF-8 verified. |
| Critical evidence preserved on controlled fixtures | **PASS** | Python chained tracebacks, JS/TS/Node/React traces, TS compiler diagnostics, Java exceptions, Go panic traces, nested `Caused by:` / chained markers, DB errors (`OperationalError`, `SQLException`, `deadlock`), HTTP `(method, route, status_code)`, runtime IDs, failing tests, rare early errors (surviving `>1,200` noisy templates), and late frames (line `50,000` with no trailing LF) retained. Third-party frames suppressed inside interior stacks and preserved at app boundaries or when no app frames exist. |
| Supported secrets redacted across all tested paths | **PASS** | `ProductionRedactor` wraps Phase 2 `Redactor` and adds JWT (before Bearer), sensitive env-var assignments, extra headers, Slack, GitLab, Google, and Stripe tokens. Zero leakage verified in redacted text, `to_compact_summary()`, `normalized_query`, validation errors, and CLI outputs. Prompt-injection text remains inert diagnostic data. |
| Unauthorized file access rejected | **PASS** | Removed self-authorizing `log_path.parent` fallback from `InferenceEngine.locate()` and `cli.py` (`_cmd_retrieve` & `_cmd_locate`). `open_authorized_log_fd()` uses `dir_fd` + `O_NOFOLLOW` descriptor traversal from canonical `workspace_root` or explicit `authorized_log_roots` + `fstat(S_ISREG)`. Rejects outside absolute paths, `..` traversal, symlink files/dirs, remote/`file://` URIs, NUL, drive prefixes, backslashes, FIFOs, and directories. |
| No raw-log leakage in default outputs | **PASS** | CLI `locate` never echoes complete raw logs; `--show-diagnostics` emits only compact redacted summary metadata. |
| Resource limits enforced | **PASS** | `InputLimits` clamps configurables strictly within Phase 2 hard caps (`16 KiB` query, `256 KiB` stack, `64 MiB` log, `500,000` lines, `64 KiB` line). Default inline log cap is `16 MiB`. Peak Python heap at `50,000` lines = `529.9 KiB`; `VmHWM = 47.9 MiB`. |
| Phase 4A remains fully functional | **PASS** | All three modes (`light`, `fast`, `graph`) verified through the Phase 4B pipeline (`precompiled_diagnostics` avoids double compilation; verified by spy asserting `compile_diagnostics` is not called twice). Model weights and frozen schemas untouched. |
| Existing regression tests pass | **PASS** | Full core `.venv`: **`154 passed, 9 skipped`** (`19.29s`). Offline ML (`tests/phase04 tests/phase03`): **`33 passed`** (`7.29s`). |
| Ruff & `mypy` pass | **PASS** | `ruff check src tests eval benchmarks scripts` → `All checks passed!`. `mypy src/ontograph` → `Success: no issues found in 82 source files`. |
| Performance target (`50,000` lines `<= 1.5 s`) | **PASS** | Phase 4B `50,000`-line `p95`: **`414.48 ms`** (file), **`418.27 ms`** (inline) — **3.6× faster** than the `1,500 ms` target. |

---

## 2. Diagnostic Distillation Benchmarks (Isolated from Retrieval & Ranking)

Source receipt: [`phase04b_benchmarks.json`](phase04b_benchmarks.json).

| Log Size | Original Bytes | Phase 2 File `p50 / p95` (ms) | Phase 4B File `p50 / p95 / max` (ms) | Phase 4B Inline `p50 / p95 / max` (ms) | Distilled Summary (B) | Dup Collapsed | Peak Heap (KiB) | `VmHWM` (MiB) | Critical Retained |
| ---: | ---: | --- | --- | --- | ---: | ---: | ---: | ---: | --- |
| `500` lines (`n=20`) | `22,274` | `2.97 / 5.76` | `4.08 / 7.97 / 8.05` | `3.85 / 7.92 / 8.81` | `2,544` | `476` | `299.0` | `38.2` | `5/5` |
| `5,000` lines (`n=20`) | `222,124` | `28.62 / 29.98` | `37.47 / 40.59 / 41.31` | `37.17 / 38.58 / 38.75` | `2,553` | `4,976` | `494.7` | `38.9` | `5/5` |
| `50,000` lines (`n=10`) | `2,220,654` | `286.22 / 310.95` | **`370.22 / 414.48 / 423.00`** | **`372.18 / 418.27 / 443.63`** | **`2,564`** | `49,976` | **`529.9`** | **`47.9`** | **`5/5`** |

*Note: Phase 4B adds ~29% CPU overhead over raw Phase 2 `compile_diagnostics()` to perform additive JWT/env/provider redaction and deep Java/Go/DB/cause/HTTP-status/runtime-ID extraction in the same single streaming pass. It remains **3.6× under** the `1,500 ms` target. Distilled summary byte reduction does **not** establish end-to-end LLM token savings (which will be measured in Phase 5).*

---

## 3. Format Coverage Matrix

- **Deep frame parsing:** Python tracebacks (`python_trace`), JS/Node.js/React/V8 traces (`js_v8_trace`), TypeScript compiler diagnostics (`ts_diagnostic`), Java/Kotlin exceptions (`java_trace`), Go panic traces (`go_panic_trace`).
- **Lexical fallback:** Rust, PHP, Ruby, unstructured SQL, and generic log text (error tokens, quoted literals, qualified symbols).

---

## 4. Security & Isolation Summary

- **No self-authorization:** `authorized_log_roots` is strictly trusted application-owner configuration; `InferenceEngine.locate()`, `locate_input()`, `ontograph locate`, and `ontograph retrieve` reject outside absolute paths unless explicitly authorized.
- **Descriptor-based access:** `open_authorized_log_fd()` walks every directory component with `dir_fd` + `O_NOFOLLOW | O_DIRECTORY` and validates the final fd with `fstat(S_ISREG)` — eliminating path-check-then-reopen TOCTOU races and FIFO hangs.
- **Zero disk spill for inline logs:** `log` and `--log-stdin` stream entirely in memory (verified no new temp files created).
- **Session cache isolation:** Workspace-scoped LRU with TTL, keyed by `(workspace_id, session_id, input_digest)` including verified `(ino, size, mtime_ns)` for local log files so unchanged logs are not re-read; stores only redacted `ProcessedInput` / `CompiledDiagnostics`.
- **Distinct evidence provenance:** `user_assertions` (caller-provided `paths`/`symbols`/`routes`) stay distinct from extracted diagnostic evidence; both carry `verified_in_repo=False` until snapshot retrieval resolves repository facts.
- **Phase 1–3 preservation:** `src/ontograph/retrieval/service.py` received only one additive optional keyword parameter (`precompiled_diagnostics: CompiledDiagnostics | None = None`, `+7 / -0` lines; default `None` executes exact Phase 2 behavior). All extractors, graph store, index, resolver, storage, training, frozen `features-v1`, `diagnostics.py`, and model weights remain untouched.

---

## 5. Known Limitations

1. **Pattern-based redaction is not universal:** Unlabeled secrets, custom binary/base64 encodings, or secrets split across non-PEM lines may not be detected.
2. **Deep parser coverage:** Rust, PHP, Ruby, and unstructured SQL stack traces currently use lexical fallback rather than dedicated frame parsers.
3. **Inline log vs local file memory:** Processing a `16 MiB` inline `log` holds the caller's UTF-8 `str` (plus encoded view during streaming) in memory; very large logs should use `log_path` (`64 MiB` streaming cap, `~530 KiB` peak traced heap).
4. **Template normalization digits:** Reusing Phase 2's `_normalize_template()` normalizes 4+ digit numbers (`\b\d{4,}\b`), ISO timestamps, and UUIDs; lines varying only by 1–3 digit counters remain distinct templates (bounded at `1,024` LRU entries, while primary/rare errors are tracked independently in `_BoundedErrorTracker`).
5. **No MCP tool schemas / token packing / general feature context yet:** Intentionally deferred to Phase 4C–4D. No end-to-end LLM token-savings claim is made here.

---

## 6. Changed Files (Phase 4B)

- `src/ontograph/inputs/__init__.py`
- `src/ontograph/inputs/contracts.py`
- `src/ontograph/inputs/security.py`
- `src/ontograph/inputs/processor.py`
- `src/ontograph/retrieval/service.py` *(additive optional `precompiled_diagnostics=None`, `+7 / -0` lines)*
- `src/ontograph/inference/contracts.py` *(optional trailing `input_summary` field on `LocateResult`, `+1 / -0` lines)*
- `src/ontograph/inference/engine.py` *(removed self-authorization, added `locate_input()`, routed `locate()` through `InputProcessor`)*
- `src/ontograph/cli.py` *(removed self-authorization in `_cmd_retrieve`; added `--log`, `--log-stdin`, `--session-id`, `--max-inline-log-bytes`, `--show-diagnostics` to `locate`)*
- `tests/phase04/test_input_processing.py`
- `scripts/benchmark_phase04b_diagnostics.py`
- `docs/contracts/phase04b_input_processing.md`
- `reports/phase04/phase04b_benchmarks.json`
- `reports/phase04/phase04b_acceptance.md`

---

## 7. Readiness for Phase 4C

**Ready.** `InputProcessor`, `DiagnosticInput`, `ProcessedInput`, and `InferenceEngine.locate_input()` provide a verified, secure, deterministic, single-pass input boundary ready for Phase 4C (general feature-context retrieval) and later Phase 4D progressive context packing / MCP integration.
