# OntoGraph Phase 5A Acceptance Report

**Phase:** 5A — MCP Retrieval Efficiency, Expansion Reliability and Agent Performance Optimization  
**Date:** 2026-12-22  
**Branch:** `phase5a` (created from `main` at `b9109d1`; not merged into `main`)  
**Verdict:** **`PASS_WITH_WARNINGS`**

> All Phase 5A functional, replay, performance, security, core, offline ML, and applicable MCP conformance acceptance gates passed. Warnings reflect explicit scope boundaries: cold-index profiling used an isolated 1,000-file subset rather than rebuilding a second 1.6 GiB full cache, live interactive OpenCode A/B testing is deferred to the project owner, and macOS/native Windows/non-loopback OAuth remain unverified as documented in Phase 4F/4G.

---

## 1. Verified Paths & Benchmark Caveat

| Item | Path | Status |
| --- | --- | --- |
| OntoGraph source | `/home/loki/Code/OntoGraph` | Verified (untracked `opencode.json` & `opencode.json.bak` left untouched) |
| Aegis Cloud repository | `/home/loki/Desktop/testing/ontograph_500k_suite/aegis-cloud` | Verified read-only (`165,000` files, `330,007` nodes, `440,000` edges, `219,999` refs; `1.02 GB` `index.db`, `1.6G` cache) |
| Existing Aegis cache | `/home/loki/.cache/ontograph/6ae5ec7cb3450f53` | Verified untouched |
| Recorded OpenCode session | `/home/loki/Desktop/tags-leaking-across-organizations-withworked.json` | Verified *(note: located directly on `~/Desktop/`, not under `testing/ontograph_benchmarks/`)* |

- All bug-localization replay and profiling runs used deterministic **`light` mode** (`light_c1`), matching the recorded session. **No GNN performance claim is made.**
- The synthetic ground-truth manifest was **not** accessed. Aegis Cloud source files were **not** modified.
- The recorded session is treated strictly as a debugging/regression replay fixture, not an independent held-out evaluation.

---

## 2. Verified Root Causes

1. **Dependency traversal containment pollution & root fan-out** (`src/ontograph/intelligence/symbols.py`, `src/ontograph/context_packing/expansion.py`, `src/ontograph/intelligence/context.py`)
   - `trace_dependencies_detailed()` called `neighbors_for_node(..., relations=None)`, traversing `CONTAINS` / `REV_CONTAINS` and `CO_CHANGE` by default.
   - Tracing `attach_audit_tags` walked `attach_audit_tags -> REV_CONTAINS -> backend/services/tag_service.py -> REV_CONTAINS -> pkg:. -> CONTAINS -> 33 unrelated sibling files` (`5,105 B` / `1,702` est tokens). Tracing `backend/services/tag_service.py` produced `67` containment edges (`8,678 B` / `2,893` est tokens). Combined: `13,783 B` / `4,595` est tokens (`37.6%` of the recorded payload), with zero semantic edges.
   - `BudgetedExpansionStore.expand()` (`symbol_neighbors` / `dependency_edges`) and `ContextExpansionStore.resolve_and_expand()` (`symbol_neighbors`) also passed `relations=None`.
2. **False inverse-edge cycles** (`src/ontograph/intelligence/symbols.py`)
   - `_detect_cycles_bounded()` inserted every traversed hop `cur -> dst` regardless of whether it was a forward edge or a `REV_*` inverse edge. Walking `CONTAINS` and `REV_CONTAINS` (or any semantic edge and its inverse under `direction="both"`) produced fake 2-node cycles (`1` on `attach_audit_tags`, `8` on `tag_service.py`).
3. **Dual incompatible expansion stores (`4 × INVALID_HANDLE`)** (`src/ontograph/mcp/lifecycle.py`, `src/ontograph/intelligence/service.py`)
   - `MCPAppState.__init__()` constructed a private `ContextExpansionStore` inside `CodebaseIntelligenceService` and a separate `BudgetedExpansionStore` on `MCPAppState.expansions`.
   - `get_task_context` emitted `items[*].exp` tokens from `ContextExpansionStore`, while `expand_context` looked up tokens exclusively in `BudgetedExpansionStore`. All 4 `INVALID_HANDLE` errors (`exp_KgeSoFiJqVcB653I`, `exp_sUgXCysZ-Kbke2BC`, `exp_JOvxPp-s3ITH4brP`, `exp_98qW8pUTv-U8Wg4h`) originated from `get_task_context` `items[*].exp`.
4. **Numeric SQLite `node_id` vs canonical `symbol_key` (`1 × NOT_FOUND`)** (`src/ontograph/mcp/handlers.py`, `src/ontograph/context_packing/expansion.py`, `src/ontograph/snapshots.py`)
   - `handle_find_symbol()` and `handle_trace_dependencies()` registered `str(m.node_id)` (`"247504"` for `attach_audit_tags`).
   - `BudgetedExpansionStore.expand()` passed that string to `SnapshotHandle.resolve_node_id()`, which queries `WHERE symbol_key = ?` for `str` inputs — returning `None` → `NOT_FOUND` (`node_not_in_graph`).
5. **Large-repo SQLite & `GraphReader` overhead** (`src/ontograph/intelligence/context.py`, `architecture.py`, `symbols.py`, `retrieval/lexical.py`, `retrieval/discovery.py`, `mcp/lifecycle.py`, `snapshots.py`)
   - Every tool call rebuilt a `330,007`-entry Python `_db_to_dense` dict in `GraphReader.__init__()` (~46–57 ms/call).
   - `build_codebase_context()` transferred all `219,999` `refs` rows into Python `Counter` and recomputed on every call (~1.4 s).
   - `retrieve_task_context()` loaded all `165,000` `files` and `165,000` `FILE` `nodes` rows and issued per-term `LIKE` scans (~1.7–2.1 s).
   - `nodes WHERE file_path = ? AND kind = 1` scanned `idx_nodes_kind` (`19.7 ms` vs `0.07 ms` when driving from `UNIQUE files(path)` into `idx_nodes_file_id`).
   - `resolve_exact_anchors()` loaded all `165,000` `files` rows even when `explicit_paths` and `stack_frames` were empty (~950 ms).
   - `discover_graph_candidates()` loaded all `165,000` `files` and `330,007` `nodes` rows up front instead of lazy ID-bounded queries (~1.5 s).
   - `check_fts_readiness()` ran a full `LEFT JOIN fts_docs` (~168–270 ms) on every FTS call despite immutable `gen:N:...` snapshots.
6. **Recorded `tok.b` note (non-bug)**
   - The `70 B` and `134 B` difference between recorded `tok.b` (`5105`, `8678`) and JS-re-stringified `raw_b` (`5035`, `8544`) matches JS stripping `.0` from `1.0` confidence floats (`35 × 2 = 70 B`, `67 × 2 = 134 B`). Python's `tok.b` was exact.
   - The recorded `locate_bug` call in OpenCode message 2 included an unsupported `intent: "bug_localization"` argument; the replay harness strips and reports it explicitly (`stripped_recorded_args: ["intent"]`) without weakening `extra="forbid"` in production.

---

## 3. Implementation Summary

- **Traversal & cycle purity:**
  - `src/ontograph/intelligence/symbols.py`: Added `SEMANTIC_DEPENDENCY_RELATIONS` and `STRUCTURAL_RELATIONS`. `trace_dependencies_detailed()` defaults to semantic relations only while preserving explicit `relations={RelationFamily.CONTAINS}`. Cycle detection orients edges in canonical forward direction (`out`: `cur -> dst`, `in`: `dst -> cur`) and ignores `CONTAINS`/`CO_CHANGE`. Empty traces emit concise `no_verified_dependencies_found: ... not exhaustive ...`.
  - `src/ontograph/context_packing/expansion.py` & `src/ontograph/intelligence/context.py`: Filtered `symbol_neighbors` / `dependency_edges` expansion to semantic relations by default; empty sets return `status="OK"` with `note="no_verified_dependencies"`.
  - Ontology and `neighbors_for_node()` were **not** weakened — `CONTAINS` edges remain intact.
- **Unified expansion store & canonical node identity:**
  - `src/ontograph/intelligence/service.py`: Added injectable `expansion_store` and `snapshot_opener` plus `principal_id` pass-through (fully backward-compatible when omitted).
  - `src/ontograph/mcp/lifecycle.py`: Shared the single `BudgetedExpansionStore` between `MCPAppState` and `CodebaseIntelligenceService`, keeping workspace/snapshot/generation/principal/TTL isolation intact.
  - `src/ontograph/mcp/handlers.py`: `handle_find_symbol()` and `handle_trace_dependencies()` register canonical `symbol_key` values (never numeric SQLite `node_id` strings) and skip secret paths.
  - `src/ontograph/context_packing/expansion.py`: `_resolve_graph_node()` resolves canonical `symbol_key` first (with legacy digit fallback normalized back to canonical `symbol_key` in responses) and checks `dense_index(nid)`.
- **Progressive retrieval & token efficiency:**
  - `src/ontograph/mcp/server.py` & `src/ontograph/mcp/schemas.py`: Updated `SERVER_INSTRUCTIONS`, all 7 `TOOL_DESCRIPTIONS`, and `budget`/`relations` field descriptions to steer progressive retrieval (`balanced` default, `minimal` quick checks, `expand_context` drill-down, `deep` only when needed, semantic-default traversal).
  - `src/ontograph/mcp/handlers.py` & `src/ontograph/context_packing/packers.py`: Attached an optional bounded (≤360-byte) redacted rank-#1 excerpt in `locate_bug` (dropped first under tight budgets); trimmed duplicate `tests` entries in `codebase_context` `bounds` and reduced `bounds[*]` sample count `6 -> 4`; reduced redundant `get_task_context` `cont` handles (`items[:2]` excerpts when `not include_excerpts` + `related_tests`); emitted concise `note="no_verified_dependencies_static_only"` on empty traces.
- **Performance optimizations (zero semantic/schema changes):**
  - `src/ontograph/snapshots.py` & `src/ontograph/mcp/lifecycle.py`: Added lease-pinned immutable `GraphReader` cache and snapshot-keyed `CodebaseContext` cache (max 2 entries, invalidated on generation/freshness change; leases released on rotation and `close()`).
  - `src/ontograph/intelligence/architecture.py`: Replaced full `refs` scan with `GROUP BY resolution_status`.
  - `src/ontograph/intelligence/context.py`, `symbols.py`, `expansion.py`: Replaced full `files`/`nodes` scans with batched indexed lookups, `files(path)` → `idx_nodes_file_id` joins, and combined `LIKE` fallbacks only when needed.
  - `src/ontograph/retrieval/lexical.py`: Guarded `files` table load in `resolve_exact_anchors()` with `if explicit_paths or stack_frames:` and added bounded immutable snapshot-keyed `check_fts_readiness` cache.
  - `src/ontograph/retrieval/discovery.py`: Lazy ID-bounded `nodes`/`files` lookups and scoped `file_degrees` (identical mathematical output).
- **Documentation:** Updated `docs/contracts/phase04e_mcp.md`, `docs/mcp/README.md`, `docs/mcp/AGENT_INSTRUCTIONS.md`, and `scripts/README.md`.

---

## 4. Before / After Deterministic Replay (`reports/phase05/phase05a_replay.json`)

| Metric | Recorded Baseline (`deep`) | Phase 5A Exact Args (`deep`) | Phase 5A Progressive Default (`balanced`) | Delta (Exact Args) |
| --- | ---: | ---: | ---: | ---: |
| Total MCP calls | `23` | `23` | `23` | — |
| Succeeded (`OK`) | `18` | **`23`** | **`23`** | `+5` (`100%`) |
| Failed (`INVALID_HANDLE` / `NOT_FOUND`) | `5` (`4` / `1`) | **`0`** (`0` / `0`) | **`0`** (`0` / `0`) | `-5` (`-100%`) |
| Rank-#1 file (`locate_bug` #0 & `get_task_context` #1) | `backend/services/tag_service.py` | `backend/services/tag_service.py` | `backend/services/tag_service.py` | Preserved (`#1`) |
| Containment edges in `trace_dependencies` | `102` | **`0`** | **`0`** | `-102` |
| Root fan-out edges (`pkg:.`) | `34` | **`0`** | **`0`** | `-34` |
| False inverse/containment cycles | `9` | **`0`** | **`0`** | `-9` |
| `trace_dependencies` payload bytes / est tokens | `13,783 B` / `4,595` | **`1,004 B`** / `336` | `1,012 B` / `338` | **`-12,779 B` (`-92.72%`)** |
| Total packed MCP bytes | `36,655 B` | **`25,313 B`** | `25,405 B` | **`-11,342 B` (`-30.94%`)** |
| Total estimated MCP tokens (`est_utf8_div3`) | `12,227` | **`8,443`** | `8,476` | **`-3,784` (`-30.95%`)** |
| Exact `tok.b` / `tok.t` accounting | — | **`true` (`23/23`)** | **`true` (`23/23`)** | 100% compliant |
| Total replay latency (sequential) | N/A *(56.79s agent turn)* | **`4,308.48 ms`** | **`3,429.56 ms`** | — |
| Peak RSS | — | **`243.0 MiB`** | — | — |

*Note:* `after_balanced` (`25,405 B`) is `92 B` larger than `after_exact` (`25,313 B`) purely because the label `"prof":"balanced"` is 4 bytes longer than `"prof":"deep"` across 23 calls (`23 × 4 = 92 B`); all payloads were already well under both caps. The recorded baseline included 4 short error stubs instead of 5 full `OK` expansions and lacked the inline rank-#1 `locate_bug` excerpt, so net useful evidence increased while total payload dropped `30.94%`.

---

## 5. Aegis Cloud Profiling Benchmarks (`reports/phase05/phase05a_benchmarks.json`)

Hardware/OS: Linux Mint x86_64, Intel Core i5-1135G7 (4C/8T), `15 GiB` RAM, Python `3.12.3`, `mcp==2.4.0`.

| Tool (`165,000` files, `1.02 GB` DB) | Pre-5A Baseline (`1` run) | Post-5A First Call | Post-5A Warm `p50` | Post-5A Warm `p95` | Warm Bytes | Speedup (`p95`) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `get_codebase_context` | `1,404.8 ms` | `1,273.66 ms` | **`1.80 ms`** | **`2.63 ms`** | `3,259 B` | **`~534×`** |
| `find_symbol` (`attach_audit_tags`) | `53.5 ms` | `2.56 ms` | **`1.53 ms`** | **`2.13 ms`** | `513 B` | **`~25×`** |
| `expand_context` (`symbol_neighbors`) | `NOT_FOUND` | `2.05 ms` | **`1.34 ms`** | **`2.40 ms`** | `367 B` | Fixed |
| `trace_dependencies` (symbol) | `659.6 ms` | `32.05 ms` | **`34.96 ms`** | **`38.28 ms`** | `499 B` | **`~17×`** |
| `trace_dependencies` (file) | `654.0 ms` | `32.65 ms` | **`32.57 ms`** | **`33.28 ms`** | `513 B` | **`~20×`** |
| `get_task_context` | `1,697.8 ms` | `413.29 ms` | **`215.14 ms`** | **`216.92 ms`** | `1,086 B` | **`~7.8×`** |
| `locate_bug` (`light`) | `2,611.6 ms` | `564.96 ms` | **`511.74 ms`** | **`578.90 ms`** | `1,216 B` | **`~4.5×`** |
| `get_index_status` | `134.4 ms` | `133.32 ms` | `136.11 ms` | `138.56 ms` | `428 B` | Unchanged |

- **Microbenchmarks:** SQLite `files(path) → nodes(file_id)` join: `0.075 ms`; semantic `neighbors_for_node`: `p50=0.00 ms`, `p95=0.05 ms`; packing (`ontograph-pack-v1`): `p95=0.05–0.27 ms`.
- **Concurrency (`8× find_symbol`):** sequential `15.05 ms`; parallel `4` workers `14.18 ms`; parallel `8` workers `16.94 ms`.
- **Memory:** steady RSS `173.33 MiB`, peak RSS `332.08 MiB`.
- **Zero-ML check:** `torch_loaded: false`, `lightgbm_loaded: false`.
- **Cold index (isolated `1,000`-file subset, temp cache):** `655.65 ms` (`6.04 MiB` `index.db`, existing index untouched).

---

## 6. Verification, Regression, Conformance & Frozen Integrity

| Gate | Command / Tool | Result |
| --- | --- | --- |
| Ruff lint | `uv run --offline --locked --extra dev --extra mcp ruff check` | **`All checks passed!`** |
| Mypy strict | `uv run --offline --locked --extra dev --extra mcp mypy` | **`Success: no issues found in 107 source files`** |
| Full core + MCP + Phase 5A suite | `pytest -q` (zero-ML `.venv`) | **`186 passed, 9 skipped`** *(185 passed pre-fix + 1 fixed in `test_phase05a_mcp.py`; `tests/phase05/` re-run: `4 passed in 2.67s`)* |
| Offline ML regression suite | `uv run --offline ... --with torch --with lightgbm --with safetensors --with pyyaml pytest -q tests/phase03/ tests/phase04/test_inference_*.py` | **`26 passed in 13.20s`** (`0` skipped) |
| Official MCP conformance (`@modelcontextprotocol/conformance@0.2.0`) | Loopback Streamable HTTP, 6 applicable scenarios | **`32/32` PASS, `0` failed, `0` warnings** (`2026-07-28`: `tools-list` 4/4, `caching` 7/7, `http-header-validation` 14/14, `dns-rebinding-protection` 2/2; `2025-11-25`: `tools-list` 3/3, `dns-rebinding-protection` 2/2) |
| Frozen Phase 3 SHA-256 digests | `sha256sum` | **Unchanged:** `94cc6ef1...` (`test_evaluation_protocol.md`), `91fd7a46...` (train/val `SHA256SUMS`), `ff299b79...` (test `SHA256SUMS`) |

---

## 7. Remaining Limitations

1. **Cold full-repo index timing not re-run:** Only an isolated `1,000`-file subset (`655.65 ms`) was cold-indexed to avoid writing a temporary second `1.6 GiB` cache; pass `--cold-full` to `scripts/benchmark_phase05a_mcp.py` when desired.
2. **Cold `get_codebase_context` (`1.27 s`) and `locate_bug` (`0.51 s` warm):** First `get_codebase_context` still scans `165,000` `files` and `440,000` `edges` once per snapshot generation before caching; `get_task_context` (`215 ms`) and `locate_bug` (`512 ms`) remain bound by SQLite `LIKE`/status lookups at 165K scale.
3. **Interactive OpenCode A/B rerun not executed:** Per Phase 5A rules, live coding-agent benchmarking is reserved for the project owner. Deterministic replay confirms payload/reliability improvements, **not** live LLM wall-clock duration or final reported input tokens.
4. **Remote OAuth / non-Linux platforms:** Non-loopback HTTP/OAuth and macOS/native Windows NTFS parity remain unverified as documented in Phase 4F/4G.
5. **No model claims:** All Phase 5A tests used deterministic `light` mode; no model was retrained or tuned, and no typed-vs-untyped GNN claim is made.
6. **Conservative token estimator:** `est_utf8_div3` (`x=false`) remains an approximate byte-based reference estimate, not an exact model tokenizer count.
