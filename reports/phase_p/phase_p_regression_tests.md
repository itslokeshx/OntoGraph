# Phase P — Regression Tests & Correctness/Performance Gates (P.20)

## 1. CI & Packaging Gate Verification Results

All P.20 verification gates were executed directly against branch `perf/bug-localization-efficiency` and the freshly built isolated wheel (`ontograph_mcp-2.1.0-py3-none-any.whl`):

| Gate | Command / Verification | Result | Notes |
| --- | --- | --- | --- |
| Lockfile integrity | `uv lock --check` | **PASS** | Resolved 65 packages in 1 ms; zero lockfile drift |
| Repo-wide lint | `.venv/bin/ruff check` | **PASS** | `All checks passed!` (`src/`, `tests/`, `scripts/`) |
| Strict type checking | `.venv/bin/mypy` | **PASS** | `Success: no issues found in 132 source files` |
| Full pytest suite | `.venv/bin/pytest -q` | **PASS** | **`520 passed, 11 skipped, 0 failed`** in 187.50 s |
| New Phase P suite | `.venv/bin/pytest -q tests/phase09/test_phase_p_bug_efficiency.py` | **PASS** | **`8 passed`** (all multi-language, terminal, JS-hook, dedup & SciPy-free checks) |
| Install manifest parity | `.venv/bin/pytest -q tests/phase04/test_setup_ux.py` | **PASS** | `src/ontograph/data/install_manifest.json` == `website/src/data/install_manifest.json` |
| PowerShell CRLF check | Python byte-level CRLF verification on `scripts/*.ps1` | **PASS** | `PS1_COUNT=1, BAD_CRLF=[]` |
| Frozen research artifacts | `git diff -- reports/phase03 docs/contracts/phase03* artifacts/models/compact_typed_s42_full_v1 src/ontograph/retrieval/features.py src/ontograph/data/install_manifest.json website/` | **PASS** | Empty diff (0 bytes modified) |
| Built wheel verification | `uv build --wheel` + isolated `opt-venv` install (`[mcp,grammars]`) | **PASS** | `1,242,588 B` (`+7,354 B` / `+0.60%` vs published v2.1.0 `1,235,234 B`) |
| GNN integrity (isolated wheel) | `opt-venv/bin/ontograph doctor --gnn --json` | **PASS** | `ok=true`, `state=APPLIED`, `model_id=compact_typed_s42_full_v1`, `max_abs_diff_vs_reference=1.8e-7`, `torch_loaded=false` |
| Zero PyTorch / Zero SciPy | Fresh subprocess probe on `opt-venv/bin/python` | **PASS** | `torch_loaded=False`, `scipy_loaded=False` |
| Real STDIO MCP handshake | `mcp==2.4.1` `stdio_client` (`initialize` + `list_tools` + `locate_bug`) | **PASS** | `tools_list_bytes=1,763 <= 1,900`, `instructions_bytes=291`, `locate_bug_bytes=374 <= 9,800`, cold `tool.locate_bug=94.21 ms` |

## 2. New Regression Coverage (`tests/phase09/test_phase_p_bug_efficiency.py`)

Added **[`tests/phase09/test_phase_p_bug_efficiency.py`](file:///home/loki/Code/OntoGraph/tests/phase09/test_phase_p_bug_efficiency.py)** (8 deterministic test functions, zero hardcoded user paths, `[grammars]` properly guarded with `is_universal_tags_available()`):

1. `test_p10_terminal_preserves_source_inspection_compounds_loops_and_diffs`: Verifies 19 source/search/diff/compound/loop/inline-script commands (`cat`, `head`, `tail`, `sed`, `awk`, `cd pkg && sed`, `LC_ALL=C grep | head`, `FOO=1 rg`, `for ...; do cat`, `while read`, `git diff`, `git show`, `git log -p`, `git blame`, `python3 -c`, `node -e`, `nl | sed`, `find | sort`) plus 3 uncertain custom-script outputs (source dump, unified diff, grep listing) are preserved byte-identically (`modified=False`).
2. `test_p10_terminal_compresses_noisy_runners_and_redacts_secrets`: Verifies noisy `pytest`, `pnpm exec vitest`, `npx tsc`, `python -m pytest`, and `cargo test` still compress while retaining failure names/assertions, and `echo 'OPENAI_API_KEY=...'` still redacts secrets despite `echo` being a preserved command.
3. `test_p10_opencode_plugin_js_preserves_source_commands_and_dedupes_context_sync`: Executes the rendered `ontograph.js` helper logic directly in Node.js (when available) to confirm JS-side fast-bypass parity with Python.
4. `test_p16_named_enclosing_function_beats_anonymous_callback_and_inverse_ops`: Verifies named functions (`decodeList`/`decodeNestedList`/`readEscapedToken` for decoding queries, `encodeList` for encoding queries) strictly beat inner `<anon>` `.map` callbacks and inverse operations, and compact files return `[COMPLETE FILE]` in Markdown balanced mode.
5. `test_p16_extract_query_path_tokens_and_multi_aspect_cluster_diversification`: Verifies camelCase/acronym path token preservation (`MySQL`, `SingleStore`, `PostgreSQL`, `GraphQL`, `FastAPI`) and structural MMR diversification when a 10-file linked driver cluster (`alpha-driver/`) competes against a 1-file sibling driver (`beta-driver/`).
6. `test_p16_fold_oversized_function_centers_on_query_match`: Verifies `fold_oversized_function` centers clipping on the query-matching branch deep inside a 95-line function rather than line 1.
7. `test_p16_multilanguage_symbol_selection_python_go_rust_java`: Verifies generalized inverse-operation & `<anon>`-free symbol selection across **Python, Go, Rust, Java, TSX, and C++**.
8. `test_p16_error_literal_nested_class_unicode_and_session_invalidation` & `test_p16_gnn_pure_numpy_zero_scipy_zero_torch_and_compact_prompt_budgets`: Verifies nested classes, Unicode identifiers (`validate_café_token`), error literals (`ERR_4092_BAD_ESCAPE`), verified interval deduplication + automatic post-edit invalidation, SciPy-free/Torch-free GNN subprocess execution, and prompt/rule byte ceilings (`SERVER_INSTRUCTIONS <= 360 B`, all client rules `<= 700 B`).

## 3. Existing Test Suite Preservation

Zero existing tests were removed, skipped, or weakened. All 512 pre-existing passing tests continue to pass alongside the 8 new Phase P tests (`520 passed, 11 skipped`).
