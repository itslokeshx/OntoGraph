# Phase 4C General Codebase Intelligence & Task-Aware Context Retrieval Contract

Status: Implemented on branch `phase4` (pre-Phase 4D response token packing / pre-Phase 4E MCP transport).

## Architecture

Package: `src/ontograph/intelligence/` (`__init__.py`, `contracts.py`, `router.py`, `architecture.py`, `symbols.py`, `context.py`, `service.py`).

Reuses existing infrastructure without mutating frozen Phase 1–3 graph schemas, extractors, indexing, training pipelines, or model artifacts:
- Phase 1 snapshots, `OGCSR v1` binary CSR/CSC graph, SQLite/FTS5, `api.find_symbol()`, `graph.traversal.neighbors_for_node()`, `graph.traversal.bounded_traverse()`, `get_index_status()`, CAS `read_source()`.
- Phase 4B `InputProcessor`, `DiagnosticInput`, `ProcessedInput`, and `redact_production_text()`.
- Phase 4A lazy `InferenceEngine` — imported and invoked **only** when routing selects `bug_localization`. Non-bug tasks never import `torch` or `lightgbm`.

## Task-Aware Intent Routing (`route_task`)

Consumes Phase 4B's `ProcessedInput` and supports explicit `intent_override` alongside deterministic rule-based detection across all 9 categories:
- `architecture_understanding` → `architecture`
- `feature_implementation` → `task_context`
- `code_navigation` → `symbol_or_trace`
- `refactoring` → `task_context`
- `dependency_analysis` → `symbol_or_trace`
- `change_impact` → `symbol_or_trace`
- `testing` → `task_context`
- `bug_localization` → `bug_ranker` *(only when diagnostic evidence or explicit bug keywords are present)*
- `unknown` → `task_context` *(conservative fallback for empty, unrelated, or competing mixed intents)*

Heuristic routing signals are returned as `heuristic_signals` — never fabricated calibrated probabilities.

## Core Services (`CodebaseIntelligenceService`)

| Method | Purpose | Epistemic / Safety Guarantees |
| --- | --- | --- |
| `get_codebase_context(repo, ...)` | Bounded repository architecture overview (`languages`, `detected_frameworks`, `modules`, `entry_points`, `boundaries`, `routes`, `controllers`, `services`, `data_models`, `manifests`, `tests`, `key_relationships`, `integration_points`, `coverage_limitations`, `unknowns`). | Frameworks from manifest files (`package.json`, `pyproject.toml`, `requirements.txt`, `go.mod`, `pom.xml`) are labeled `verified_fact`; naming-convention entries are labeled `inferred_heuristic`. Never dumps full file tree or raw graph. |
| `get_task_context(repo, query, ...)` | Task-aware context combining weighted BM25, exact/partial symbols, path/role relevance, and hub-dampened 2-hop ontology expansion (`use_graph=True` / `False`). | Dampens high-degree hubs (`deg > 10`) and generic stems (`utils`, `helpers`, `common`, `index`, `constants`). Keeps tests in `related_tests` unless `testing` intent. Redacts optional excerpts via Phase 4B `redact_production_text()`. |
| `find_symbol(repo, symbol, ...)` | Exact (`symbol_key`/`qualname`/`short_name`) lookup with optional bounded escaped `LIKE` partial fallback. | Explicitly flags `ambiguous=True` when multiple definitions match; tags `match_kind` and `evidence_kind`. |
| `trace_dependencies(repo, symbol_or_path, ...)` | Bounded, cycle-safe dependency traversal (`max_depth <= 5`, `max_nodes <= 256`, `max_edges <= 512`, `per_node_fanout <= 64`, `deadline_ms`). | Separates `confirmed` (trusted OGCSR edges) from `inferred` (`SPECULATIVE`/`AMBIGUOUS` refs) and `unresolved_refs` (`UNRESOLVED`/`EXTERNAL`). Reports `cycles_detected`, `truncated`, and explicit non-exhaustiveness note. |
| `analyze_change_impact(repo, targets, ...)` | Incoming blast radius excluding `CONTAINS` upward noise (`IMPORTS`, `CALLS`, `INHERITS`, `UI_LINK`, `HTTP_LINK`, `ACCESSES_DATA`, `TESTS`). | Separates `direct_dependents` (hop 1), `transitive_dependents`, `affected_routes`, `affected_data_entities`, `affected_tests` (graph edge vs `heuristic_name_match`), cycles, and unresolved refs. |
| `expand_context(repo, token, ...)` | Progressive expansion using opaque snapshot-bound `ExpansionHandle` tokens (`ContextExpansionStore`, bounded LRU + TTL). | Rejects unknown/expired/cross-workspace tokens (`INVALID_HANDLE`) and stale revision tokens after incremental re-index (`STALE_HANDLE`). Redacts excerpts. |

## CLI Commands (Backward Compatible)

```bash
ontograph context /path/to/repo [--check-live] [--json]
ontograph task-context /path/to/repo --query "Add Google authentication" [--intent ...] [--no-graph] [--include-excerpts] [--json]
ontograph find-symbol /path/to/repo --symbol "authenticateUser" [--kind ...] [--path ...] [--no-partial] [--json]
ontograph trace /path/to/repo --symbol "authenticateUser" [--direction both|out|in] [--depth 2] [--no-inferred] [--json]
ontograph impact /path/to/repo --target path/or/symbol [--depth 2] [--json]
```

Existing positional `ontograph trace <repo> <node>` remains 100% backward compatible.

## Limitations

- Static analysis cannot guarantee exhaustiveness for dynamic imports, reflection, monkey-patching, or runtime dependency injection.
- Token-budgeted output packing belongs to Phase 4D; MCP `stdio` transport belongs to Phase 4E.
- Returned JSON byte sizes do not establish LLM token savings or coding-agent completion gains (Phase 5).
