# Phase P.3 — Regression, Safety & Release Verification Report

All verification commands were executed locally inside `/home/loki/Code/OntoGraph` on branch `perf/bug-localization-efficiency` using the project virtualenv (`.venv/`). Zero results were extrapolated or skipped.

## 1. Exact Gate Results

| Gate | Command | Result | Key Verified Measurements |
| --- | --- | --- | --- |
| **Lockfile check** | `uv lock --check` | **PASS** | `Resolved 65 packages in 1ms` |
| **Lint (repo-wide)** | `.venv/bin/ruff check` | **PASS** | `All checks passed!` (`line-length=100`, rules `E,F,I,UP,B,SIM`) |
| **Strict typing** | `.venv/bin/mypy` | **PASS** | `Success: no issues found in 135 source files` (`strict=true`) |
| **Full pytest suite** | `.venv/bin/pytest -q` | **PASS** | **`542 passed, 0 failed, 11 skipped`** (`202.26s`) |
| **Phase P.3 suite** | `.venv/bin/pytest -q tests/phase09/test_phase_p3_efficiency_and_isolation.py` | **PASS** | **`11 passed, 0 failed`** (`2.45s`) |
| **GNN integrity & CPU-only** | `.venv/bin/ontograph doctor --gnn` | **PASS** | `GNN self-test: APPLIED (ok=True)`, `compact_typed_s42_full_v1`, `params=126151`, `backend=numpy`, **`torch_loaded=False`**, `load_ms=24.07`, `inference_ms=2.32`, `delta_vs_c1=1.455305` |
| **MCP doctor** | `.venv/bin/ontograph doctor --mcp --workspace /home/loki/memos-ontograph` | **PASS** | `MCP SDK 2.4.0`, `3 compact tools`, `selected=compact_gnn`, `weights=verified`, `torch-free=yes` |
| **Wheel & sdist build** | `uv build --out-dir /tmp/ontograph-p3-dist` | **PASS** | `ontograph_mcp-2.1.0-py3-none-any.whl` (`144` files), `ontograph_mcp-2.1.0.tar.gz` (`154` files) |
| **Archive hygiene** | Zip/Tar member inspection | **PASS** | `BAD_ARCHIVE_ENTRIES=[]` (no `.mcp.json`, `Testing/`, `reports/phase03`, `__pycache__`, `.env`) |
| **Manifest parity** | `cmp -s src/ontograph/data/install_manifest.json website/src/data/install_manifest.json` | **PASS** | Byte-for-byte identical (`MANIFEST_PARITY_OK`) |
| **Frozen artifacts** | `git diff --name-only -- reports/phase03/ docs/contracts/phase03* artifacts/models/compact_typed_s42_full_v1/ website/` | **PASS** | `0` modified files (`FROZEN_DIFF=0`) |
| **OpenCode plugin JS** | `node --input-type=module --check < /home/loki/memos-ontograph/.opencode/plugins/ontograph.js` | **PASS** | Exit `0` (`PLUGIN_JS_VALID`) |
| **Live STDIO handshake** | `mcp.client.Client(StdioServerParameters(...))` on `/home/loki/memos-ontograph` | **PASS** | `tools=['locate_bug', 'inspect_symbol', 'expand_context']`, `tools/list=1,858 B (<= 1,900 B)`, `SERVER_INSTRUCTIONS=155 B (<= 160 B)`, `ALREADY_IN_CTX_1=False`, `ALREADY_IN_CTX_2=False`, `CreateIdentityProvider` auto-inlined |
| **Global v2.1.0 untouched** | `/home/loki/.local/bin/ontograph --version` | **PASS** | `ontograph 2.1.0 (ontograph-mcp==2.1.0)` |

## 2. Phase P.3 Regression Matrix ([test_phase_p3_efficiency_and_isolation.py](file:///home/loki/Code/OntoGraph/tests/phase09/test_phase_p3_efficiency_and_isolation.py))

1. **`test_p3_1_conversation_scope_verification_rejects_transport_ids`**: Verifies `""`, `"mcp"`, `stdio:*`, `conn:*`, `http:*`, `transport:*` are rejected; bare HTTP `mcp-session-id` fails open; explicit `x-ontograph-conversation-id` yields verified `conv:*`.
2. **`test_p3_1_shared_connection_cross_conversation_and_concurrency`**: Verifies bare STDIO fails open, two conversations (`conv-alpha-1`, `conv-beta-2`) and a fresh post-completion conversation (`conv-gamma-3`) sharing one persistent `Client(srv)` connection never poison each other, and 6 concurrent `ThreadPoolExecutor` conversations stay isolated.
3. **`test_p3_1_range_containment_disk_edit_compaction_and_clamping`**: Verifies strict range containment, multi-symbol interval coalescing (`1..3` + `4..7` -> `1..7`), post-clamp non-recording, context compaction (`advance_epoch`) visibility reset, and live disk edit invalidation.
4. **`test_p3_2_universal_source_classification_12_languages`**: Verifies 27 path cases across all 9 categories and 12 languages (including Go `*_test.go`, `*.pb.go`, `*_pb.ts`, `mock_*.go`, Java `*Test.java`, `*IT.java`, and JVM `src/main/java/org/example/` guard), plus end-to-end Go production-over-test ranking.
5. **`test_p3_3_p3_4_multilayer_causal_evidence_and_single_file_precision`**: Verifies multi-subtree full-stack bug returns connected layers on Call #1 while single-file focused bug remains compact (`<= 4,200 B`).
6. **`test_p3_5_p3_6_continuations_batch6_path_hint_and_unique_prod_inline`**: Verifies `path_hint` preservation in camel/snake fallback with honest `path_hint_preserved`/`path_hint_symbols` notes, unique production auto-inlining over test duplicates, 0-edge `refs_exp` omission, untruncated `dependency_edges` handle omission, `path_hint` propagation into `inspect_symbol` dependency trace, `NO_MATCH` dependency skip, labeled continuations, and 6-handle batching with explicit cap notice on 7th handle.
7. **`test_p3_7_guidance_and_strict_secret_redaction`**: Verifies `SERVER_INSTRUCTIONS <= 160 B`, `generate_ide_rules("opencode") <= 450 B`, preservation of symmetric unquoted code expressions (`clientSecret: sso.config.oauth2Config.clientSecret`, `ClientSecret: oauth2Config.ClientSecret`), and strict redaction of 10 negative secret cases (ALL_CAPS env vars, quoted literals, lowercase ambiguous pairs like `password: my.password`, mismatched fields, JWT prefixes, hex hashes, provider tokens).
8. **`test_p3_6_go_struct_type_dedup_if_grammars_installed`**: Verifies Go `type OAuth2Config struct` produces 1 deduplicated symbol (guarded with `is_universal_tags_available()`).
9. **`test_p3_1_expand_context_direct_budget_override`**: Verifies `handle_expand_context(..., max_bytes_override=800)` honors per-item budget caps cleanly.
10. **`test_p3_4_passive_struct_excluded_and_folded_line_range_preserved`**: Verifies `_is_passive_field_only_container()` rejects tiny field-only structs mapped to `"class"` while preserving real behavioral classes with methods, and verifies `pack_bug_localization()` preserves honest enclosing `(line_start, line_end)` ranges when folded spans are clipped under tight budgets.
11. **`test_p3_5_folded_primary_multifile_budget_and_cont_meta_alignment`**: Verifies a large folded primary function (`> 130` lines) shares balanced budget with secondary production files without starvation, keeps final Markdown strictly `<= 4,800 B`, and preserves `[src]` semantic continuation labels even when `> 8` raw candidate handles exist.

## 3. Skipped Tests Accounting

All `11` skipped tests in the full 553-test collection are standard environment-guarded optional-dependency skips (e.g., optional `lightgbm`, `torch`, or platform-specific Windows/macOS checks). Zero tests were skipped due to Phase P.3 failures.
