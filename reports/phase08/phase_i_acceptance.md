# OntoGraph V2 — Phase I Acceptance Report

**Phase:** Phase I — Universal Shared Session Intelligence and Cache-Aware Context Optimization  
**Branch:** `v2` (starting commit `5118307`, `main` untouched at `f029286`)  
**Verdict:** `PASS_WITH_WARNINGS` *(all Phase I architecture, secret-redaction parity, cross-surface session coordination, live OpenCode v2.6.6 multi-turn model-delivery verification, wheel `<= 750 KiB`, isolated `uv tool install` + `env -i` STDIO, frozen Phase 1–3, and full regression gates passed cleanly on Linux; Windows/macOS, uninstalled host runtimes, and real LLM provider prompt-cache billing remain explicitly unverified and deferred to Phase J)*  
**Lifecycle Transition:** **Feature Freeze Entered.** Phase I completes feature development for OntoGraph V2; next phase is **Phase J — Honest Full-Session Measurement and Competitive Evaluation**.

---

## 1. Starting Branch, Commit & Scope

- **Repository:** `itslokeshx/OntoGraph`
- **Branch:** `v2`, starting from Phase H acceptance commit `5118307` (`main` untouched at `f029286`).
- **Scope:** One bounded, local-first shared session-intelligence ledger (`src/ontograph/intelligence/session_ledger.py`) coordinating MCP code intelligence, native source reads, terminal compression, recovery, context expansion, compaction/fork visibility, and cache-aware optimization without retraining the frozen Rel-GATv2 GNN, adding mandatory dependencies, or running any LLM proxy.
- **Wheel budget:** `750.00 KiB` ceiling — measured **`743.83 KiB`** (`761,687 B`, **`6.17 KiB` headroom**, `9` core dependencies, `0` stray artifacts).

---

## 2. Phase H Preflight Findings (I.0)

Before implementing Phase I, Phase H (`5118307`) was independently verified:
- **Baseline checks:** Clean branch `v2` at `5118307`, `0 B` diff on frozen Phase 1–3 paths vs `f029286`, `tests/phase08/test_phase_h_universal_integration.py` `7/7 PASS`, manifest parity `cmp -s` PASS, `scripts/install.ps1` `0` bare LF.
- **Defect caught and fixed — JS-vs-Python short-output secret-redaction parity (`src/ontograph/intelligence/adapters.py`):** Auditing `_SECRET_HINT_RE` (used by the OpenCode JS adapter's `<= 2,048 B` fast path to decide whether to delegate short output to `ProductionRedactor`) against `src/ontograph/inputs/security.py` uncovered **8 real short-output bypasses**:
  1. `bare_bearer` (`Bearer <token>` without `Authorization:` prefix)
  2. `x_api_key` (previous regex `x-(?:api-key|...)-?token` erroneously required a trailing `token`)
  3. `api_key_hyphen` (`api-key: ...`, `client-secret: ...`, `access-token: ...`)
  4. `qs_sig` (`?sig=...`)
  5. `qs_signature` (`?signature=...`)
  6. `qs_key` (`?key=...`)
  7. `aws_asia` (AWS STS temporary keys `ASIA...`)
  8. `stripe_live` (`sk_live_...` / `sk_test_...`)
  - All 8 patterns were fixed in `_SECRET_HINT_RE` and verified with **33/33** credential cases matching cleanly in both Python `re` and Node.js `new RegExp(..., "i")` (`test_i0_secret_redaction_js_python_parity`), plus `node --input-type=module --check` exit `0`.
- **Live OpenCode v2.6.6 runtime probe:** Verified real OpenCode v2.6.6 plugin APIs:
  - `ctx.tool.hook("execute.after")` fires for native `shell`, `read`, `edit`, `write`, `patch`, and MCP calls (OpenCode codemode fires an inner `ontograph_*` event with `codemode: true` followed by an outer `execute` event with `codemode: false` carrying the real outgoing tool-result `event.id`).
  - `ctx.session.hook("compaction")` fires on session compaction.
  - `ctx.session.hook("context")` receives outgoing `c.messages` containing `{ type: "tool-result", id, name, namespace, result: { type: "text", value } }`, allowing outgoing wire inspection/transformation without mutating persisted host history.

---

## 3. Existing Mechanisms Reused

Phase I extended existing infrastructure without creating duplicate stores, parallel routers, or new mandatory dependencies:
- **SQLite WAL storage (`<cache_dir>/terminal_recovery.sqlite`, mode `0o600`):** Reused the existing Phase G `TerminalRecoveryStore` SQLite database (`session_state`, `session_source_evidence`, `session_terminal_runs`, `session_summaries`, `session_metrics` tables alongside `terminal_runs`) rather than adding a second overlapping database.
- **MCP delivery & expansion (`src/ontograph/context_packing/delivery.py`, `expansion.py`):** Reused `BudgetedExpansionStore` handle tracking and mirrored verified deliveries (`delivery_state="serialized"`) into `SharedSessionLedger` via `ledger_session_scope` without holding SQLite locks across retrieval or inference.
- **Terminal compression & recovery (`src/ontograph/intelligence/terminal.py`):** Reused `StreamingTerminalCompressor`, `diagnostic_fingerprint`, `TerminalRecoveryStore`, and `ProductionRedactor`.
- **Adapter & launcher contract (`src/ontograph/intelligence/adapters.py`, `setup_ux.py`):** Extended `ontograph hook --client <id>` and `render_opencode_plugin_js()` using the existing durable executable resolver (`resolve_durable_launcher()`).
- **Zero heavy imports on the hook path:** `session_ledger.py` uses pure Python stdlib plus lightweight workspace helpers (`0` `mcp`, `numpy`, `scipy`, `tree-sitter`, or `torch` imports).

---

## 4. Shared Session Identity Design (I.2)

- `SessionIdentity` (`src/ontograph/intelligence/session_ledger.py`) binds every ledger record to `(workspace_id, host_app, principal_id, session_key, install_id)`:
  - `session_key = sha256(f"{workspace_id}:{host_app}:{principal_id}:{host_session_id}:{install_id}")[:32]`
- `resolve_session_identity(...)` strictly validates host-supplied session IDs:
  - Rejects untrusted (`trusted_source=False`), empty, overlong (`> 160` chars), path-traversal (`../`, `/`, `\`), control-character, or placeholder (`default`, `none`, `null`, `unknown`, `global`, `anonymous`, `shared`) session IDs, returning `shared_allowed=False` so cross-surface sharing degrades safely to disabled rather than risking cross-session leakage.
- Distinct workspaces, host apps, principals, sessions, and forked sessions (`on_session_fork`) never share evidence.

---

## 5. Source-Evidence Identity & Overlap Handling (I.4–I.5)

- **Explicit state machines:**
  - `DeliveryState`: `retrieved`, `serialized`, `delivered_to_host`, `confirmed_model_visible`, `visibility_dropped`, `invalidated`.
  - `RepresentationKind`: `complete_original`, `partial`, `folded`, `compacted`, `redacted`, `stale`, `provisional`, `omitted`, `summary`.
- **No duplicated source corpus:** Stores only `(rel_path, content_sha256, snapshot_gen, line_start, line_end, repr_kind, complete, redacted)` plus per-line 8-hex blake2b fingerprints (`hash_lines`) for exact line-level verification.
- **Anti-spoofing MCP span extraction:** `extract_verified_mcp_spans` parses `[COMPLETE, EDIT-READY]` / `[COMPLETE FILE]` headers from MCP Markdown and cross-checks exact line hashes against the real on-disk file (with `O_NOFOLLOW`) before marking any range as `complete_original`. `[PARTIAL]`, `[FOLDED]`, `[REDACTED]`, `[COMPACTED]`, and `[PROVISIONAL]` spans are never treated as complete original source for cross-surface deduplication.
- **Conservative interval algebra (`merge_intervals`, `subtract_intervals`, `evaluate_native_read`):**
  - Only deduplicates native read ranges covered by `confirmed_model_visible` (or `delivered_to_host` within the current epoch when visibility sync is unavailable), `complete_original`, non-redacted, disk-fresh, hash-verified records.
  - Emits only the uncovered line intervals plus a compact pointer to already-visible line ranges, enforcing `MIN_DEDUP_SAVED_BYTES = 256` against the exact numbered wire size so small reads are never inflated.
  - Preserves explicit full-file rereads (`explicit_full_read=True`), post-edit verification reads, unsaved editor buffer states, and non-complete representations untouched.

---

## 6. Authorization & Cross-Workspace Isolation (I.3, I.13)

- **Workspace boundaries:** Per-workspace cache isolation (`workspace_id_for`), `O_NOFOLLOW` single-file reads refusing symlinks and path escapes outside `workspace_root`, and `TerminalRecoveryStore` enforcing `(workspace_id, session_id)` authorization (`FORBIDDEN` on mismatch).
- **Concurrency, bounds & resilience:** SQLite WAL with `busy_timeout`, verified across 8 concurrent session threads; `0o600` file permissions; `3600 s` TTL expiration; per-session record quotas; `16 MiB` total DB cap; automatic corruption detection and clean self-reset; and zero raw secret persistence.

---

## 7. Change Detection & Invalidation (I.6)

- **Disk-live single-file check:** `verify_file_freshness` (`0.147 ms` p50) checks `O_NOFOLLOW` file existence, SHA-256, and per-line hashes on every native-read evaluation and before MCP `locate_bug` / `find_symbol` dedup. Any on-disk edit immediately invalidates stale records and delivers fresh source.
- **Selective invalidation & post-edit guard:** Native `edit` / `write` / `patch` hooks call `invalidate_path`, invalidating only that file's spans and setting a one-shot post-edit verification flag so the agent's immediate verification read is guaranteed fresh.
- **Branch switch, rename/delete & unsaved buffers:** `.git/HEAD` changes (`current_git_head`) invalidate summary/branch-sensitive state; missing/renamed files pass through safely; unsaved buffer hints (`unsaved_buffer=True`) bypass deduplication immediately.

---

## 8. Terminal Session Intelligence (I.8)

- **Absolute execution guarantee:** OntoGraph never skips, suppresses, or short-circuits any user-requested or agent-requested command (`exec_count == 2` across two consecutive test runs verified in both unit tests and live OpenCode v2.6.6).
- **Session-aware diagnostic delta:** `record_and_diff_terminal_run` compares Phase G `diagnostic_fingerprint` sets against the prior run of the same normalized command family in the same session, emitting a compact `## Session Delta` block (`NEW`, `CHANGED`, `RESOLVED`, `PERSISTING`) while preserving exit status, distinct failure evidence, and the `Recovery:` handle footer.
- **Non-rerunning recovery:** `ontograph recover <handle> --session <sid>` retrieves omitted lines from `TerminalRecoveryStore` without re-executing the command and records `recovery_bytes` in session metrics.

---

## 9. Compaction & Context-Visibility Behavior (I.7, I.9)

- **Prior delivery vs. actual model visibility:** Records start as `serialized` (MCP) or `delivered_to_host` (adapter), and promote to `confirmed_model_visible` only when confirmed present on the outgoing model context (`sync_visible_call_ids`). If a previously delivered `host_call_id` disappears from outgoing messages, it transitions to `visibility_dropped` and ceases to trigger deduplication.
- **Compaction epoch propagation:** `ctx.session.hook("compaction")` invokes `advance_epoch(ident, reason="compaction")`, invalidating prior native-read and summary assumptions AND advancing `_effective_session_scope` (`<session_scope>:e<epoch>`) across all 5 session-scoped MCP handlers (`handle_locate_bug`, `handle_find_symbol`, `handle_get_task_context`, `handle_expand_context`, `handle_trace_dependencies`) so post-compaction queries redeliver full evidence.
- **Fork isolation:** `on_session_fork` ensures forked sessions (`opencode run --fork`) start cleanly without inheriting parent visibility assumptions.
- **Architecture summary dedup:** `handle_get_codebase_context` records actual rendered wire bytes and skips repeating unchanged architecture summaries only when `wire_bytes >= 120` (avoiding pointer inflation on tiny repos) and `force=False`.

---

## 10. Cache-Aware Masking Ablations (I.10, I.15, I.18)

Reproducible controlled ablations across 9 multi-step workloads (`scripts/benchmark_phase_i.py` → `reports/phase08/phase_i_benchmarks.json`, Linux `x86_64`, Python `3.12.3`, `torch_imported=False`, peak RSS `96.79 MiB`):

| Variant | Description | Model-Facing Bytes | Recovery Bytes | Cumulative Bytes (Post-Recovery) | Delta vs I0 | Est. Input Tokens (`~4 B/tok`) | Prefix Bytes Mutated | Evidence Correct | Elapsed (`ms`) | Storage (`B`) |
|---|---|---:|---:|---:|---:|---:|---:|---|---:|---:|
| **I0** | Phase H baseline (no Phase I ledger) | `17,878` | `426` | `18,304` | `0.00%` | `4,576` | `0` | `9/9` | `121.36` | `0` |
| **I1** | Ledger tracking only (no dedup/masking) | `17,878` | `426` | `18,304` | `0.00%` | `4,576` | `0` | `9/9` | `125.33` | `65,536` |
| **I2** | Cross-surface source & summary dedup | `12,633` | `426` | `13,059` | **`-28.65%`** (`-5,245 B`) | `3,265` | `0` | `9/9` | `185.76` | `65,536` |
| **I3 (Default)** | I2 + session-aware terminal delta (`NEW`/`RESOLVED`/`PERSISTING`) | `13,033` | `426` | `13,459` | **`-26.47%`** (`-4,845 B`) | `3,365` | **`0`** | **`9/9`** | `188.00` | `65,536` |
| **I4 (Experimental, OFF)** | I3 + historical observation masking (`ONTOGRAPH_EXPERIMENTAL_MASKING=1`) | `7,807` | `426` | `8,233` | `-55.02%` (`-10,071 B`) | `2,059` | **`5,592`** | `9/9` | `205.19` | `65,536` |

- **Per-workload breakdown (I0 → I3):**
  - `exact_symbol_lookup`: `317 B → 317 B` (zero overhead)
  - `single_file_debugging`: `3,565 B → 2,985 B` (`-16.3%`)
  - `cross_module_debugging`: `1,023 B → 1,023 B`
  - `feature_implementation`: `154 B → 154 B` (tiny-summary guard prevents pointer inflation)
  - `refactoring`: `1,051 B → 1,051 B`
  - `repeated_file_inspection`: `7,816 B → 3,151 B` (`-59.7%`, `4` repeated reads deduplicated)
  - `iterative_test_execution`: `1,557 B → 1,957 B` (`+400 B` for explicit `## Session Delta` showing resolved/new/persisting failures; `command_executions == 2`)
  - `context_compaction`: `1,051 B → 1,051 B` (full redelivery after epoch bump)
  - `repository_switching`: `1,344 B → 1,344 B` (full workspace isolation)
- **Why I4 stays disabled by default:** Although I4 shrinks raw context bytes further (`-55.02%`), it mutates **`5,592 B`** of historical conversation prefix (`3` prefix mutations in the live OpenCode session below), which can invalidate LLM provider KV/prompt caches. Because local mock verification cannot measure real provider cache billing (`provider_usage_available: false`), **I3 is the default** and **I4 remains strictly opt-in** (`ONTOGRAPH_EXPERIMENTAL_MASKING=1`) pending Phase J live-provider evaluation.

---

## 11. Actual Model-Facing Verification (I.16)

Executed live against real **`opencode v2.6.6`** wired to a local deterministic OpenAI-compatible HTTP mock server (`test_i16_opencode_live_multiturn_scenarios_a_through_f` and `scripts/benchmark_phase_i.py`):

| Live OpenCode v2.6.6 Mode (7-Turn Multi-Surface Session) | `exec_count` | Final-Turn Tool Wire Bytes | Cumulative All-Turn Tool Wire Bytes | Est. Final-Turn Tool Tokens (`~4 B/tok`) | MCP→Read Dedup | Read Overlap Dedup | Post-Edit Fresh Read | Session Delta | Prefix Mutations Across Turns | Run Wall (`ms`) |
|---|---:|---:|---:|---:|---|---|---|---|---:|---:|
| **Baseline (no plugin)** | `2` | `34,972` | `81,684` | `8,743` | No | No | Yes | No | `0` | `743.3` |
| **Phase I3 (Default)** | **`2`** | **`7,271`** (`-79.21%`) | **`31,511`** (`-61.42%`) | `1,818` | **Yes** | **Yes** | **Yes** | **Yes** | **`0`** | `2,820.5` |
| **Phase I4 (Experimental, OFF)** | `2` | `4,559` | `25,623` | `1,140` | Yes | Yes | Yes | Yes | **`3`** | `2,831.4` |

Verified live Scenarios A–F on OpenCode v2.6.6:
- **Scenario A:** MCP `locate_bug` followed by overlapping native `read` deduplicated previously delivered lines on the actual outgoing LLM HTTP request (`mcp_to_read_deduped=True`, `read_overlap_deduped=True`).
- **Scenario B:** Native `edit` followed by verification `read` bypassed deduplication and delivered fresh post-edit source (`post_edit_fresh=True`).
- **Scenario C:** Two iterative `shell` test runs executed twice (`exec_count == 2`), compressed noisy output, and surfaced `## Session Delta` (`NEW`, `RESOLVED`, `PERSISTING`) on run 2.
- **Scenario D:** `ontograph recover <handle> --session <sid>` recovered omitted lines without re-running the test command (`exec_count` remained `2`).
- **Scenario E:** Session compaction + `opencode run --fork` cleanly isolated visibility and redelivered fresh evidence without assuming parent session visibility.
- **Scenario F:** Cross-workspace sessions remained isolated with zero cross-repo leakage.

**Verified Clients & Operating Systems (Honest Status):**
- **Linux (`Linux-7.0.0-56-generic-x86_64`, Python `3.12.3`):**
  - `opencode v2.6.6`: **`model_delivery_verified`** (MCP + native `execute.after` + `session.context` + `session.compaction` + `--fork`).
  - `antigravity 1.6.4`, `vscode 1.151.1`, `codex-cli 0.180.0-alpha.5.1`, Generic MCP (`mcp==2.4.1`): **`subprocess_verified`** (MCP session-scoped ledger + epoch invalidation + CLI `ontograph run`/`recover`; native post-tool output replacement remains `unsupported` by host APIs).
  - `claude-code`, `devin`, `cursor`, `gemini-cli`, `windsurf`, `cline`, `roo-code`, `jetbrains`: **configuration/contract verified only** (not installed on this test host).
- **Windows & macOS:** **Unverified** in this environment.

---

## 12. Regression, Performance & Wheel Verification (I.19)

**Micro-benchmarks (`reports/phase08/phase_i_benchmarks.json`):**

| Operation | Measured Latency / Size |
|---|---|
| Single-file `O_NOFOLLOW` freshness verification p50 | `0.147 ms` |
| Interval overlap subtraction p50 | `0.008 ms` |
| Session ledger SQLite update p50 | `2.516 ms` |
| Session ledger lookup + native-read dedup p50 / p95 | `3.155 ms` / `4.148 ms` |
| Terminal recovery hydration p50 | `2.632 ms` |
| Subprocess `ontograph hook --client opencode` (native_read) p50 | `144.577 ms` |
| Subprocess `ontograph hook --client opencode` (terminal) p50 | `160.360 ms` |
| SQLite ledger disk footprint | `98,304 B` (`96.0 KiB`) |
| Benchmark peak RSS / `torch_imported` | `96.79 MiB` / `False` |

**Mandatory I.19 Verification Gates:**

| Gate | Result |
|---|---|
| `uv lock --check` | PASS (`65` packages) |
| `.venv/bin/ruff check` | PASS (`0` issues) |
| `.venv/bin/mypy` (strict) | PASS (`129` source files, `0` errors) |
| Full `.venv/bin/pytest -q -rs` | PASS (**`447 passed, 11 skipped, 0 failed`** in `147.16s`) |
| Independent Phase I suite (`tests/phase08/test_phase_i_session_intelligence.py`) | PASS (**`7 passed in 11.95s`**) |
| Wheel (`ontograph_mcp-2.0.0-py3-none-any.whl`) | PASS (**`743.83 KiB`** / `761,687 B <= 750 KiB`, `6.17 KiB` headroom, `137` entries, `9` core deps, `0` stray artifacts) |
| Isolated `uv tool install <local-wheel>` + `env -i` STDIO gate | PASS (`tools=['locate_bug', 'inspect_symbol', 'expand_context']`, `tools/list` `1,605 B` result / `1,639 B` envelope `<= 1,900 B`, `locate_bug` `468 B <= 9,800 B`, `hook` secret redaction PASS, `torch_loaded=False`) |
| Frozen Phase 1–3 diff vs `f029286` (committed + working tree) | PASS (`0` bytes) |
| Install manifest parity (`cmp -s`) | PASS (byte-identical) |
| `scripts/install.ps1` CRLF check | PASS (`0` bare LF) |

---

## 13. Explicit Answers to Required Questions, Remaining Limitations & Verdict

1. **Can MCP and native tools safely share session evidence?**  
   **Yes**, when bound to a verified `(workspace_id, host_app, principal_id, hashed_session_id, install_id)` identity and guarded by disk-live `O_NOFOLLOW` SHA-256 + per-line hash checks, strict `complete_original` representation filtering, and host visibility tracking. When a host lacks a trusted session ID or native hooks, cross-surface sharing degrades cleanly to off.
2. **What happens when source changes?**  
   On-disk mutations are detected immediately via `verify_file_freshness` (`0.147 ms` p50) before both native-read and MCP dedup, and `edit`/`write`/`patch` hooks selectively call `invalidate_path` plus arm a one-shot post-edit verification guard so the next read always returns fresh source.
3. **What happens after context compaction?**  
   `ctx.session.hook("compaction")` advances the session epoch in `SharedSessionLedger`, invalidating prior native-read and summary assumptions and rotating `_effective_session_scope` (`<scope>:e<epoch>`) across all 5 session-scoped MCP handlers so subsequent calls redeliver complete evidence.
4. **Are prior deliveries distinguished from actual model visibility?**  
   **Yes.** `DeliveryState` explicitly separates `serialized` and `delivered_to_host` from `confirmed_model_visible` and `visibility_dropped`. When OpenCode's `ctx.session.hook("context")` reports that a `host_call_id` is no longer present in outgoing messages, it transitions to `visibility_dropped` and stops suppressing future deliveries.
5. **Can any user-requested command be accidentally suppressed?**  
   **No.** Neither the CLI wrapper nor any host adapter suppresses, skips, or caches command execution. Every command executes natively once per request (`exec_count == 2` verified across repeated runs in both unit tests and live OpenCode).
6. **Is omitted evidence recoverable?**  
   **Yes.** Deduplicated source lines remain readable via explicit full reads (`explicit_full_read=True`), `force=True` on MCP tools, or `expand_context`; omitted terminal output is recoverable via `ontograph recover <handle> --session <sid>` without rerunning the command (subject to workspace + session authorization).
7. **Does deduplication introduce extra agent turns?**  
   **No** across all 9 controlled workloads (`9/9` evidence correct, `0` extra turns or recovery calls vs I0) and in the 7-turn live OpenCode session. Conservative guards (`complete_original` only, `MIN_DEDUP_SAVED_BYTES=256`, `min_bytes=120` for summaries, post-edit fresh read, explicit full-read passthrough) prevent under-delivery that would force follow-up rereads.
8. **Which client capabilities are genuinely verified?**  
   Live multi-turn model delivery (`model_delivery_verified`) is verified on **OpenCode v2.6.6 (Linux)**. Local CLI/MCP subprocess verification (`subprocess_verified`) covers **Antigravity 1.6.4**, **VS Code 1.151.1**, **Codex 0.180.0-alpha.5.1**, and **Generic MCP (`mcp==2.4.1`)**. Uninstalled clients (`claude-code`, `devin`, `cursor`, `gemini-cli`, `windsurf`, `cline`, `roo-code`, `jetbrains`) are configuration/contract tested only.
9. **Does historical masking improve or harm prompt caching?**  
   **Potentially harms prompt caching** when mutating prior turns: in live OpenCode v2.6.6, I4 mutated `3` prior tool-result turns (`5,592 B` mutated in controlled ablations), which can bust provider prefix caches. Because real provider cache hit/miss rates were not measured locally, historical masking stays **disabled by default** pending Phase J real-provider evaluation.
10. **Which optimizations are disabled by default?**  
    Historical observation masking (**I4**, gated behind `ONTOGRAPH_EXPERIMENTAL_MASKING=1`) and cross-surface sharing on untrusted/unverified session IDs are disabled by default.
11. **Are the measured savings byte reductions, estimated tokens or actual provider-reported tokens?**  
    **Exact measured UTF-8 wire byte reductions** (with `~4 B/tok` estimated token equivalents explicitly labeled as estimates). **Zero actual provider-reported input, cached-input, or output tokens are claimed** (`provider_usage_available: false`, `provider_cache_claim: "unmeasured_local_mock_provider_only"`).
12. **Is the two-command setup preserved?**  
    **Yes.** `uv tool install ontograph-mcp` (verified against the built local wheel; PyPI remains unpublished pending final release approval) followed by `ontograph setup` remains the complete user setup flow, with zero new mandatory commands.
13. **Is the architecture ready for competitive testing?**  
    **Yes.** All core V2 capabilities (Phases A–I) are implemented, verified, bounded (`743.83 KiB` wheel, `torch_loaded=False`, `447` tests passing), and now frozen for honest head-to-head real-provider evaluation in **Phase J**.

### Remaining Limitations (Basis for `PASS_WITH_WARNINGS`)
- Real LLM provider token billing and prompt-cache hit/miss behavior have not yet been measured (local mock HTTP server only) — scheduled for **Phase J**.
- Live OS verification covered **Linux x86_64** only; native **Windows** and **macOS** verification remains outstanding.
- **Claude Code** and **Devin** Tier 1 adapters are contract-tested via stdin/stdout, not live-verified against installed host binaries.
- Wheel headroom is `6.17 KiB` below `750 KiB`; feature freeze now applies so only justified defect, security, compatibility, regression, or release packaging fixes are permitted before launch.
