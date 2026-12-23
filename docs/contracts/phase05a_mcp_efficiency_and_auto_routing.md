# Phase 5A Implementation Contract — MCP Efficiency, Hardening & Auto Model Routing

Status: Implemented and under closure verification on branch `phase5a` (pre-merge into `main`).

## Scope & Commits on `phase5a`

1. `3508d91` — Semantic-default dependency traversal, canonical forward-direction cycle detection, unified `BudgetedExpansionStore`, canonical `symbol_key` handles, progressive tool guidance, rank-#1 `locate_bug` excerpt, and 165K-scale SQLite/graph caching.
2. `dc69ba8` — `find_symbol` `query` alias, honest bundle verification status, `complete` flag and deduplicated handles on `locate_bug`, `already_sent` / `force` repeat guard on `expand_context`, `no_static_callers_found_not_proof_of_none` wording, concise recovery `hint` fields on errors, `pkg_root` fallback in model discovery, and shortened tool descriptions.
3. `1fdf40d` — Dynamic `auto` bug-ranking default (`compact_gnn -> lgb_tuned -> light_c1`) with CPU-only ML runtime specification (`requirements-ml-cpu.txt`, `.venv-ml/` gitignored), `allow_gnn`/`max_gnn_nodes`/`max_gnn_edges` policy controls, `selection_reason` (`sel`), and expanded ranker readiness fields in `get_index_status` / `ontograph doctor --mcp`.
4. `6e2abfc` — Local `opencode.json` and `opencode.json.bak` configuration files *(flagged in acceptance report: contain machine-local paths and `--bug-mode light`; retained untouched pending owner approval before removal/gitignoring)*.
5. Closure fixes on `phase5a`:
   - `BudgetedExpansionStore._sent` isolated by `(workspace_id, snapshot_id, principal_id or "", path)`.
   - `BudgetedExpansionStore.mark_sent()` merges overlapping/adjacent `[line_start, line_end]` intervals instead of computing a bounding box across disjoint ranges, and skips marking when `read_source` fails.
   - `handle_locate_bug()` reads a bounded `17`-line probe instead of the full file, emits exact `eff_end` line numbers, and calls `mark_sent()` / suppresses rank-#1 continuation handle only after confirming `pack_bug_localization()` actually retained `complete: True` and `ex`.
   - `handle_expand_context()` calls `mark_sent()` only when `pack_expansion_result()` fits without truncation (`not doc.get("trunc")`).
   - `_available_inference_modes()` uses `ModelHealth.READY` (honoring `allow_gnn=False`) and returns sanitized `bundle_invalid:<ErrorType>` reasons without leaking local filesystem paths.
   - `resolve_ontograph_executable()` checks `Path(sys.executable).absolute()` before `.resolve()` so virtualenv console scripts are found even when `.venv/bin` is not on `PATH`.
   - `generate_deeplink()` defaults to `bug_mode="auto"` (matching `generate_client_config`, `MCPServerConfig`, `InferenceConfig`, and `cli.py`).
   - `ontograph setup --mode` accepts `auto` alongside `light`, `fast`, and `graph` (keeping `light` as the onboarding default for zero-ML setups).

## Non-Negotiable Invariants

- Frozen 40-slot feature schema (`features-v1`), ontology hash, model weights, and held-out datasets remain untouched.
- Core/zero-ML workflows (`get_codebase_context`, `get_task_context`, `find_symbol`, `trace_dependencies`, `get_index_status`, and `locate_bug` in `light` or zero-ML `auto` mode) never import `torch` or `lightgbm`.
- No repository code is executed during indexing, traversal, or MCP serving.
- All MCP tool inputs retain `extra="forbid"` / `additionalProperties: false` (explicit `query` alias on `find_symbol` is declared in schema; conflicting `symbol` + `query` returns `INVALID_INPUT`).
- `tok.b` and `tok.t` remain exact under `est_utf8_div3` and hard UTF-8 byte caps.
- Dedicated CPU ML runtime (`requirements-ml-cpu.txt`) is installed separately into `.venv-ml/` via `uv pip install --python .venv-ml/bin/python --extra-index-url https://download.pytorch.org/whl/cpu -r requirements-ml-cpu.txt` without polluting the lean core environment.

## Explicit Mode & Degradation Contract

| Requested Mode | Selection Order | Normal `deg` | Fallback `deg` |
| --- | --- | --- | --- |
| `auto` *(default)* | `compact_gnn -> lgb_tuned -> light_c1` | `false` (including missing optional runtime/bundle) | `true` on invalid bundle or runtime error |
| `graph` | `compact_gnn -> lgb_tuned -> light_c1` | `false` | `true` if `compact_gnn` unavailable |
| `fast` | `lgb_tuned -> light_c1` | `false` | `true` if `lgb_tuned` unavailable |
| `light` | `light_c1` | `false` (omitted) | never degrades |
