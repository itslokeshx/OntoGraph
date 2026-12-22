# OntoGraph Phase 4C Acceptance Report — General Codebase Intelligence & Task-Aware Context Retrieval

- **Date:** 2026-12-22
- **Branch:** `phase4` (continuing from Phase 4B commit `09396386de033cde36fadb2e0194ea90f68fad28`; not merged into `main`)
- **Gate 4C Verdict:** **`PASS`**
- **Hardware / Runtime:** Linux Mint (`Linux-7.0.0-44-generic-x86_64-with-glibc2.39`), Intel Core i5-1135G7 (4C/8T), Python `3.12.3`

---

## 1. Baseline vs Post-Implementation Checks

| Check | Phase 4B Baseline | Phase 4C Result | Status |
| --- | --- | --- | --- |
| Full core regression suite (`pytest -q`) | `154 passed, 9 skipped` | **`160 passed, 9 skipped`** (`20.21s`) | **PASS** |
| Offline ML suite (`tests/phase04 tests/phase03`) | `33 passed` | **`39 passed`** (`7.78s`) | **PASS** |
| Repository-wide Ruff (`src tests eval benchmarks scripts`) | `All checks passed!` | **`All checks passed!`** | **PASS** |
| Repository-wide `mypy src/ontograph` | `0` issues (`82` files) | **`0` issues (`89` files)** | **PASS** |
| Security & ML isolation checks | No PyTorch in `light`/`fast` | **Zero `torch` / `lightgbm` imports** in non-bug intelligence calls (verified in fresh subprocess) | **PASS** |
| Frozen Phase 1–3, 4A–4B & `artifacts/` diff | — | Empty (`FROZEN_DIFF_EMPTY`) | **PASS** |
| Frozen SHA-256 digests (`protocol`, train/val, test) | `94cc6ef1...`, `91fd7a46...`, `ff299b79...` | Exact match | **PASS** |

---

## 2. Gate 4C Checklist

| Requirement | Status | Evidence |
| --- | --- | --- |
| Task-aware intent router (all 9 categories + overrides + mixed fallback) | **PASS** | `route_task()` consumes Phase 4B `ProcessedInput`, supports explicit overrides, detects all 9 intents, flags mixed competing prompts as `unknown` + `is_ambiguous=True` (never forces bug ranker onto non-bug tasks, zero fabricated probabilities). |
| Repository architecture intelligence (`get_codebase_context()`) | **PASS** | Verified on Python/FastAPI, MERN/React, `full_stack_web` (13 files), and OntoGraph itself (400 files). Distinguishes `verified_fact` (manifest dependencies, `ROUTE`/`DATA_ENTITY` nodes, aggregated cross-module trusted edges) from `inferred_heuristic` (entry points, boundaries, model/service naming) and `unknown`. Never dumps full file tree or raw graph. |
| Task-aware context retrieval (`get_task_context()`) | **PASS** | Combines weighted BM25, exact/partial symbols, path/role relevance, and hub-dampened 2-hop ontology expansion (`deg > 10` & generic stems dampened). Redacts optional excerpts via Phase 4B `redact_production_text()`. Keeps tests separate unless `testing` intent. |
| Symbol, dependency & impact services | **PASS** | `find_symbol()` (exact + bounded partial, explicit ambiguity), `trace_dependencies()` (confirmed trusted edges separated from inferred/unresolved refs, deterministic cycle detection, bounds, non-exhaustiveness note), `analyze_change_impact()` (incoming excluding `CONTAINS`, routes, data entities, confirmed vs heuristic tests, cycles). |
| Progressive context expansion | **PASS** | `ContextExpansionStore` issues opaque snapshot-pinned handles; rejects cross-workspace/expired tokens (`INVALID_HANDLE`) and post-sync old-generation tokens (`STALE_HANDLE`); redacts excerpts. |
| CLI integration & backward compatibility | **PASS** | Added `context`, `task-context`, `find-symbol`, `impact`, and extended `trace` with `--symbol` while keeping legacy positional `ontograph trace <repo> <node>` intact. All support `--json`. |
| Representative fixtures & edge cases | **PASS** | FastAPI, JS/TS, React/MERN, multi-module, ambiguous symbols (`authenticateUser` in 2 files), circular dependencies (`a.py -> b.py -> a.py`), dynamic imports (`importlib.import_module`), new feature requests, empty/unrelated queries, stale index (`check_live=True`) + incremental sync invalidation, redaction, prompt-injection text, remote URI/NUL rejection, cancellation. |
| Phase 4C evaluation & benchmarks | **PASS** | See Sections 3 & 4 and [`phase04c_benchmarks.json`](phase04c_benchmarks.json). |

---

## 3. Task-Context Evaluation (`lexical_only` vs `ontology_assisted`)

Measured strictly on an independently authored **6-task fixture set** (`4` tasks on `saas_python`, `2` tasks on `full_stack_web`). The frozen Phase 3 held-out test split was **never** touched.

| Retrieval Mode | `Hit@3` | `Hit@5` | `Recall@5` | `Recall@10` | `nDCG@10` |
| --- | ---: | ---: | ---: | ---: | ---: |
| `lexical_only` (`use_graph=False`) | `1.0000` | `1.0000` | `0.7361` | `0.7778` | `0.7736` |
| **`ontology_assisted` (`use_graph=True`)** | `1.0000` | `1.0000` | **`0.8889`** (`+0.1528`) | **`1.0000`** (`+0.2222`) | **`0.9575`** (`+0.1839`) |

*Limitation: Small 6-task authored benchmark — illustrates multi-hop dependency recall on modular repos, **not** statistically powered evidence for arbitrary real-world repositories. No claim is made regarding LLM token savings or coding-agent task completion gains (deferred to Phase 5).*

---

## 4. Latency, Context Size & Memory Benchmarks

Source receipt: [`phase04c_benchmarks.json`](phase04c_benchmarks.json) (`n=25` warm trials per operation, isolated subprocess per repo, offline core `.venv`, zero `torch` / `lightgbm` imports).

| Metric | `full_stack_web` (`13` files, `45` edges) | `ontograph_repo` (`400` files, `5,980` edges) |
| --- | ---: | ---: |
| Cold index build (temp cache) | `47.82 ms` | `3,345.66 ms` |
| Cold `get_codebase_context` | `5.55 ms` | `83.70 ms` |
| Warm `get_codebase_context` `p50 / p95 / max` | `4.05 / 5.93 / 7.26 ms` | `85.34 / 103.43 / 105.38 ms` |
| Warm `get_task_context` lexical `p50 / p95` | `5.98 / 7.50 ms` | `92.51 / 118.18 ms` |
| Warm `get_task_context` ontology `p50 / p95` | `6.31 / 8.47 ms` | `94.56 / 111.77 ms` |
| Warm `find_symbol` `p50 / p95` | `3.70 / 4.85 ms` | `34.39 / 41.66 ms` |
| Warm `trace_dependencies` (d=2) `p50 / p95` | `4.21 / 6.54 ms` | `42.86 / 56.01 ms` |
| Warm `analyze_change_impact` (d=2) `p50 / p95` | `3.80 / 5.28 ms` | `42.33 / 53.44 ms` |
| Serialized `CodebaseContext` JSON bytes | `4,723 B` | `22,608 B` |
| Serialized `TaskContextResult` JSON bytes | `7,842 B` | `13,342 B` |
| Peak RSS (`VmHWM`) / Final `VmRSS` | `44.9 / 44.9 MiB` | `140.6 / 119.6 MiB` |
| Manifest-verified frameworks | `[]` | `["lightgbm", "pytorch", "numpy", "pytest"]` |
| `torch` / `lightgbm` imported? | `False / False` | `False / False` |

*(Note: Serialized JSON sizes above are pre-Phase 4D raw internal dataclasses; bounded token packing belongs to Phase 4D.)*

---

## 5. Known Limitations & Bugs Caught During Verification

- **Bugs caught & fixed before acceptance:**
  1. `architecture.py` passed `byte_end=131_072` to `snapshot.read_source()` on smaller manifests (rejected as out-of-range and silently caught); fixed by checking SQLite `files.size <= 131_072` and reading full manifest bytes from CAS.
  2. `architecture.py` skipped heuristic `models/`/`schemas/` classes whenever any `DATA_ENTITY` node existed; fixed to keep verified `DATA_ENTITY` nodes first and append distinct heuristic classes labeled `inferred_heuristic`.
  3. `symbols.py` test-path detection checked `"test"` instead of `{"test", "tests", "__tests__", "spec"}`, and `exhaustiveness_note` lacked `"not exhaustive"`; both fixed.
- **Remaining limitations:**
  - Dynamic imports, reflection, monkey-patching, and runtime dependency injection cannot be traced exhaustively.
  - Only `13`-file and `400`-file repos were benchmarked in Phase 4C; large `50K`-file steady-state RAM/latency belongs to later Phase 4 verification.
  - Small 6-task authored evaluation is directional only; no token-savings or agent-completion claim is made.
  - `get_task_context` currently scans the `files` metadata table in SQLite (`~85 ms` on `400` files); optimizing hot repeated snapshots or caching metadata can be explored in Phase 4D/4F if needed at 10K+ files.
  - Phase 4D token-budget packing and Phase 4E MCP `stdio` server are intentionally not implemented yet.

---

## 6. Changed Files (Phase 4C)

- `src/ontograph/intelligence/__init__.py`
- `src/ontograph/intelligence/contracts.py`
- `src/ontograph/intelligence/router.py`
- `src/ontograph/intelligence/architecture.py`
- `src/ontograph/intelligence/symbols.py`
- `src/ontograph/intelligence/context.py`
- `src/ontograph/intelligence/service.py`
- `src/ontograph/cli.py` *(added `context`, `task-context`, `find-symbol`, `impact`, extended `trace` with `--symbol` keeping positional `<node>` intact)*
- `tests/phase04/test_codebase_intelligence.py`
- `scripts/benchmark_phase04c_intelligence.py`
- `docs/contracts/phase04c_codebase_intelligence.md`
- `reports/phase04/phase04c_benchmarks.json`
- `reports/phase04/phase04c_acceptance.md`

---

## 7. Readiness for Phase 4D

**Ready.** All Phase 4C services (`get_codebase_context`, `get_task_context`, `find_symbol`, `trace_dependencies`, `analyze_change_impact`, `expand_context`) are implemented, bounded, read-only, redacted, ML-free on general tasks, and verified on `phase4`. Stopping here as requested; Phase 4D (progressive response packing & token budgets) has not been started.
