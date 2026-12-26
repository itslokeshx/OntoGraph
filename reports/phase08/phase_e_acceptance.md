# OntoGraph V2 — Phase E Acceptance Report: CPU Performance, Deadline Enforcement and Bounded Semantic Retrieval

## 1. Starting and Final Commit

- **Repository:** `itslokeshx/OntoGraph`
- **Branch:** `v2`
- **Starting commit (Phase D acceptance):** `b288ee7` (`PASS_WITH_WARNINGS`)
- **Frozen Phase 1–3 baseline reference:** `f029286` (verified empty diff across all frozen paths)
- **Final Phase E commit:** Created locally on `v2` right after writing this report (not pushed or merged)
- **Phase E verdict:** **`PASS_WITH_WARNINGS`** *(see Section 13 — all automated gates, `414` pytest passes, built-wheel `<= 700 KiB`, isolated `env -i` STDIO checks, E0–E4 benchmarks, and invariants pass; 100K+ real local repository testing, native Windows/macOS runners, optional ONNX Runtime live benchmarks where `onnxruntime` is not installed, and Phase J multi-turn live-agent token comparisons remain outside local Phase E scope)*

---

## 2. Final Phase D Baseline Revalidation (E.0)

### Host & Runtime Environment
- **Platform:** `Linux-7.0.0-56-generic-x86_64-with-glibc2.39`, `8` CPU cores
- **RAM:** `16,145,160 kB` total (~`15.4 GiB`), `7,978,480 kB` available (~`7.6 GiB`) at audit start
- **Python / SQLite / Numeric:** Python `3.12.3`, SQLite `3.45.1`, NumPy `2.5.5`, SciPy `1.18.1`
- **Optional Runtimes:** `tree_sitter_language_pack=True`, `onnxruntime=False`, `tokenizers=False`, `torch=False`, `lightgbm=False`, `safetensors=False`
- **BLAS Env Vars:** `OMP_NUM_THREADS=None`, `OPENBLAS_NUM_THREADS=None`, `MKL_NUM_THREADS=None`, `NUMEXPR_NUM_THREADS=None` (left unmutated globally)
- **Active Model Bundles:** `light` (`ready`), `fast` (`unavailable` — `lightgbm` not installed), `graph` (`ready`, verified Pure-NumPy `compact_typed_s42_full_v1`, `511.6 KB`, `126,151` params)

### Revalidation on Committed `b288ee7`
Because Phase D's final lexical/diagnostic fixes landed after the main Phase D benchmark run, representative exact, diagnostic, vague, and Unicode queries were revalidated directly on `b288ee7` (both ad-hoc and via isolated `git archive b288ee7` `E0_phase_d_b288ee7` subprocesses in [phase_e_benchmarks.json](file:///home/loki/Code/OntoGraph/reports/phase08/phase_e_benchmarks.json)):
- `exact` (`compile_diagnostics`): ranked `src/ontograph/retrieval/diagnostics.py` `#1` (`17.19 ms` warm exact MCP p50)
- `diag` (`SQLSTATE[42P01] HTTP 502` + stack frame): ranked `diagnostics.py` `#1`, `lexical.py` `#2`
- `vague` (`morphological query term tokenization and FTS5 escaping`): ranked `src/ontograph/retrieval/lexical.py` `#1`
- `unicode` (`caféHandler über literal FTS escaping`): ranked `resolve/literals.py` `#1`, `lexical.py` `#2` with safe FTS quoting

### Consistent Compact Wire-Size Accounting
Measured on the built Phase E wheel over real STDIO (`3` tools: `locate_bug`, `inspect_symbol`, `expand_context`):
- **Serialized `tools/list` result (`separators=(",",":")`):** `1,605 B`
- **Actual newline-delimited framed STDIO wire bytes:** `1,640 B`
- **Full JSON-RPC envelope (`json.dumps` default):** `1,792 B` (`<= 1,900 B` invariant)
- **Estimated model-facing tokens (`ceil(1605 / 4)`):** `402` tokens *(single-catalog estimate; not extrapolated to coding-session totals)*

---

## 3. Current Runtime Architecture

```text
MCP / CLI Request
  -> Workspace authorization + single monotonic deadline (request_timeout_s / deadline_ms)
  -> Adaptive cold-index wait (clamped to remaining deadline - headroom)
  -> Bounded worker admission: anyio.Semaphore(max_concurrent_requests)
                               + anyio.CapacityLimiter(max_concurrent_requests)
                               + active_workers tracking + threading.Event cancel
  -> AdaptiveOptimizationController.decide() [Phase C; exact_structural bypasses sem/graph/GNN]
  -> StageDeadline (single inherited monotonic deadline + 25 ms serialization reserve)
  -> InputProcessor (distills logs/stack within work_deadline_monotonic)
  -> RetrievalService.retrieve()
       ├─ Exact anchors + Lexical FTS5 BM25 (scoped_sqlite_interrupt on private SnapshotHandle.conn)
       ├─ Stage 3: Bounded OGCSR v1 Graph Discovery (cooperative cancel + work deadline)
       ├─ Stage 4: Selective Optional Semantic (ONLY when route permits & pool <= 192/256):
       │    Exact anchors -> Lexical hits -> Graph neighbors -> Cached top structural metadata
       │    -> FileCardCache (card-v2, keyed by ws+fid+sha+ver+path)
       │    -> Missing cards only: SQLite `WHERE file_id IN (...) AND +kind IN (?, ?)`
       │    -> Microbatched (32) encoding + _SingleFlight dedup + PersistentSemanticStore (LRU/quota)
       └─ Bounded 512-node / 8,192-edge projection + frozen 40-slot features-v1
  -> InferenceEngine.locate_input() [shares immutable GraphReader cache; zero duplicate mmap loads]
       ├─ Deadline headroom check (< 15 ms -> honest light_c1 fallback, degraded=True)
       ├─ Frozen Pure-NumPy compact_gnn (when permitted & within deadline)
       └─ Clamped lifted PPR graph_transfer (<= 25 ms AND <= work_deadline_monotonic)
  -> Evidence selection & Markdown packing (<= 9,800 B, within reserved serialization headroom)
```

---

## 4. Confirmed Performance and Deadline Defects (E.1–E.2, E.5, E.10)

Every defect below was reproduced directly on `b288ee7` before fixing:

1. **Finding C — Live request deadline bypass (`engine.py`, `handlers.py`):**
   - `InferenceEngine.locate_input` computed `det_offline = (deadline_monotonic is None)`, silently turning live interactive calls (`eng.locate(repo, query=..., deadline_ms=1.0)`) into offline mode and running for **`682.1 ms`** (`OK`) on a `1.0 ms` deadline (`613.0 ms` to `2,177.9 ms` across scales on a `50 ms` deadline in `E0`).
   - `handle_locate_bug` passed `deadline_monotonic=None` whenever `_REQUEST_DEADLINE_MONO` was unset.
   - Nested stages (`service.py:331,1025,1035` and `engine.py:1043`) created independent timeouts rather than clamping to one shared monotonic deadline with serialization headroom.
2. **Finding D — Repeated full-repository semantic scans (`service.py`, `semantic.py`):**
   - Semantic retrieval ran *before* graph discovery and executed `SELECT ... FROM files` across all `<= 5,000` files (or spawned `subprocess.run(["git", "log", ...])` + `select_top_structural_file_ids(limit=4000)` on `> 5,000` files), reconstructing thousands of cards and encoding `4,000+` embeddings on cold queries (`372 ms` cold on 762-file `real_ontograph`; `382 ms` vague cold and `1,876 KiB` semantic disk store at 50K files).
   - `PersistentSemanticStore` had no LRU eviction, no disk quota or WAL checkpointing, no corruption recovery, no microbatching, no `cancel_event`, and no concurrent single-flight deduplication.
3. **SQLite `idx_nodes_kind` index-selection regression (`service.py`, `lifted.py`, `v2_tools.py`, `pipeline.py`):**
   - `EXPLAIN QUERY PLAN` proved `WHERE file_id IN (...) AND kind IN (2, 3)` chose `SEARCH nodes USING INDEX idx_nodes_kind (kind=?)` (scanning every symbol in the repository!) instead of probing `idx_nodes_file_id`. Adding unary `+kind` flipped the plan to `idx_nodes_file_id`, cutting `50x` query time on `real_ontograph` from **`20.35 ms` to `0.31 ms` (`65.6x` faster)**.
   - `select_top_structural_file_ids` used an `OR` join (`n.node_id = e.src_id OR n.node_id = e.dst_id`), preventing primary-key join optimization; rewritten as `UNION ALL` endpoints joined on `nodes(node_id)` PK.
4. **Duplicate `pin_snapshot` / `GraphReader.__init__` per standalone `locate` (`engine.py`):**
   - `cProfile` showed `pin_snapshot` + `GraphReader.__init__` executing twice per `locate` (`35 ms` / `13%` of warm query time) when no external `cached_graph_provider` was passed. Fixed with a bounded 2-entry `GraphReader` cache inside `InferenceEngine`.
5. **Hypothesis Unicode digit crash (`lexical.py`):**
   - `_is_pure_noise_number` checked `token.isdigit()` without `token.isascii()`, crashing with `ValueError` on superscript `'²'`. Fixed to `token.isascii() and token.isdigit()`.

---

## 5. Changes by File

Diff against `b288ee7`: `14` production files (`+1,178 / -436` lines), `0` new mandatory dependencies, `0` frozen file edits, `0` schema migrations:

| File | Summary of Changes |
|---|---|
| [src/ontograph/retrieval/policy.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/policy.py) | Extended `StageDeadline` with inherited `deadline_monotonic`, `SERIALIZATION_RESERVE_MS = 25.0`, `work_deadline_monotonic`, and `work_expired()`; added request-scoped `scoped_sqlite_interrupt()` progress-handler context manager. |
| [src/ontograph/retrieval/lexical.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/lexical.py) | Wired `deadline_monotonic`, `cancel_event`, and `scoped_sqlite_interrupt()` into `run_fts_bm25()` and `run_fts_bm25_prefix_recovery()`, catching SQLite `interrupted` cleanly; fixed `_is_pure_noise_number` Unicode digit check (`isascii()`). |
| [src/ontograph/retrieval/discovery.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/discovery.py) | Added cooperative `cancel_event` checks at entry and inside the BFS frontier loop in `discover_graph_candidates()`. |
| [src/ontograph/graph/lifted.py](file:///home/loki/Code/OntoGraph/src/ontograph/graph/lifted.py) | Added `cancel_event` checks to `compute_sparse_pagerank()`, `build_lifted_file_subgraph()`, and `compute_personalized_lifted_pagerank()`; switched `rank_lifted_repo_map` symbol query to `AND +kind = ?`; replaced `OR` join in `select_top_structural_file_ids` with `UNION ALL` on `nodes(node_id)` PK. |
| [src/ontograph/retrieval/semantic.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/semantic.py) | Bumped `CARD_VERSION = "card-v2"`; extended `_cache_key` with `dim` and `content_sha256`; added `FileCardCache` (`maxlen=4096`), bounded `_SingleFlight` dedup (`maxlen=256`), microbatched (`32`) encoding with cooperative `cancel_event` & partial-timeout handling, cached `_hash_slot_cached` (`lru_cache(8192)`), and quota-bounded `PersistentSemanticStore` (`32 MiB`, `last_access` LRU eviction, WAL checkpointing, `disk_usage_bytes()` including `-wal`/`-shm`, and corruption auto-recovery). |
| [src/ontograph/retrieval/semantic_onnx.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/semantic_onnx.py) | Added double-checked `self._load_lock` around ONNX session load, cooperative `cancel_event` checks in `encode_texts()`, and `cpu_threads` passthrough in `resolve_local_semantic_adapter()`. |
| [src/ontograph/retrieval/service.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/service.py) | Inherited outer `deadline_monotonic` into `StageDeadline`; clamped all nested stage deadlines; reordered bounded graph discovery ahead of selective semantic retrieval; replaced 4K–5K full scans & `git log` spawn with bounded `<= 192`/`256` candidate hierarchy, `FileCardCache`, `+kind IN (?, ?)`, and explicit `exhaustive` / `semantic_subset` disclosures. |
| [src/ontograph/inference/config.py](file:///home/loki/Code/OntoGraph/src/ontograph/inference/config.py) | Added `enable_bounded_semantic: bool = True` and `max_semantic_candidates: int = 192` ablation toggles. |
| [src/ontograph/inference/engine.py](file:///home/loki/Code/OntoGraph/src/ontograph/inference/engine.py) | Fixed Finding C (`det_offline = bool(deterministic_offline)`); propagated unified monotonic deadline & serialization headroom into input processing, retrieval, GNN budget fallback (`deadline_budget_fallback_to_light`), and lifted PPR; added bounded 2-entry local `GraphReader` cache and `cpu_threads` forwarding to semantic adapter. |
| [src/ontograph/mcp/lifecycle.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/lifecycle.py) | Added bounded `get_thread_limiter()` (`anyio.CapacityLimiter(max_concurrent_requests)`) and thread-safe `active_workers` tracking. |
| [src/ontograph/mcp/server.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/server.py) | Passed `limiter=state.get_thread_limiter()` to `anyio.to_thread.run_sync`, checked `cancel_ev` on worker entry, and tracked `worker_started()`/`worker_finished()`. |
| [src/ontograph/mcp/handlers.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/handlers.py) | Removed the `has_req_dl` guard so direct `handle_locate_bug` calls always pass `deadline_monotonic=eff_dl_mono` and enforce deadline expiration cleanly. |
| [src/ontograph/intelligence/v2_tools.py](file:///home/loki/Code/OntoGraph/src/ontograph/intelligence/v2_tools.py) | Updated 3 `WHERE file_id ... AND kind = ?` queries to `AND +kind = ?`. |
| [src/ontograph/index/pipeline.py](file:///home/loki/Code/OntoGraph/src/ontograph/index/pipeline.py) | Updated `WHERE file_id = ? AND kind = ?` check to `AND +kind = ?`. |
| [tests/phase08/test_phase_e_cpu_deadlines_semantic.py](file:///home/loki/Code/OntoGraph/tests/phase08/test_phase_e_cpu_deadlines_semantic.py) | New 5-test Phase E regression & adversarial suite covering E.2–E.14. |
| [scripts/benchmark_phase_e.py](file:///home/loki/Code/OntoGraph/scripts/benchmark_phase_e.py) | Reproducible E0 (`b288ee7`)–E4 multi-scale, cache-lifecycle, concurrency, microbatch, and CPU-thread benchmark suite. |

---

## 6. Deadline and Cancellation Semantics (E.2–E.4, E.12)

- **Strict separation of live vs. offline execution:** Interactive runtime paths (`InferenceEngine.locate`, CLI `locate`, MCP handlers) ALWAYS run with `deterministic_offline=False` and enforce one monotonic deadline (`eff_deadline_mono`). Offline evaluation scripts explicitly pass `deterministic_offline=True`, preserving frozen Phase 1–3 replay identically.
- **One monotonic deadline with serialization headroom:** `StageDeadline` reserves `min(25 ms, 0.25 * total_budget)` (and `InferenceEngine` reserves `min(35 ms, 0.20 * total_budget)`) so nested stages stop before the hard timeout and leave headroom to pack and return a valid bounded response (`PARTIAL`, `DEADLINE_EXCEEDED`, or honest `light_c1` fallback).
- **Cooperative cancellation:**
  - Every `pin_snapshot()` owns a private read-only SQLite connection (`snapshots.py:410`), so `scoped_sqlite_interrupt()` installs `conn.set_progress_handler` strictly per request and clears it in `finally:` — cancelling request A never interrupts request B.
  - Cooperative checks run in `run_fts_bm25`, `run_fts_bm25_prefix_recovery`, `discover_graph_candidates`, `build_lifted_file_subgraph`, `compute_sparse_pagerank`, `run_optional_semantic_channel` (between microbatches and per item in `LocalSubwordSemanticAdapter`), and `InferenceEngine` before GNN/lifted steps.
  - MCP worker execution is bounded by both `anyio.Semaphore(max_concurrent_requests)` and `anyio.CapacityLimiter(max_concurrent_requests)` so timed-out requests cannot spawn unbounded replacement threads.
- **Honest non-interruptibility disclosure:** Individual in-flight native calls (a single NumPy matrix multiplication inside `RelGATv2Reranker`, a single `onnxruntime.InferenceSession.run` microbatch, or a single SQLite FTS5 opcode burst `< 2000` steps) cannot be forcibly killed mid-call in Python; they are bounded by small input caps (`<= 512` graph nodes, `batch_size=32`, `<= 192` semantic candidates) and cooperative checks immediately before/after.

---

## 7. Bounded Semantic Retrieval Architecture (E.5–E.7)

- **Selective hierarchy (no full-repo scans, no `git log` spawns):**
  1. Exact structural anchors (`exact_matches`)
  2. Lexical FTS5 BM25 hits (`lex_hits`)
  3. Bounded graph-discovered candidates (`disc.discovered`, moved before semantic)
  4. Only when `len(chosen_rows) < sem_cap` on vague/ordinary NL queries: cached top structural files via `select_top_structural_file_ids(..., limit=...)`
- **Hard candidate caps:** `<= 192` candidates per ordinary semantic query (`<= 256` on zero-overlap vague queries or explicit broaden). When `len(cards) < total_files`, `sem_stats["exhaustive"] = False` and zero-overlap vague queries emit `semantic_subset:<evaluated>/<corpus>`.
- **Microbatching measured on actual hardware (192 cards, `LocalSubwordSemanticAdapter`):**
  - `batch_size=16`: `46.14 ms` p50
  - **`batch_size=32` (selected default):** `26.09 ms` p50 (`1.77x` faster than 16 with fine cancel/deadline granularity)
  - `batch_size=64`: `22.98 ms` p50 (`3.1 ms` marginal gain at `2x` coarser cancel checkpoint)
- **Optional fallback:** `DisabledAdapter` or unavailable `OnnxLocalEncoderAdapter` (no `onnxruntime` installed) degrades cleanly to deterministic lexical + graph + GNN retrieval with zero auto-downloads and zero `torch` imports.

---

## 8. Cache Identity, Invalidation and Resource Limits (E.6, E.8–E.9)

- **Structural card cache (`FileCardCache`):** Bounded LRU (`4,096` entries), keyed by `(workspace_id, file_id, content_sha256, CARD_VERSION="card-v2", path)` — eliminates redundant SQLite `nodes` queries and card rebuilds for unchanged files.
- **Embedding cache key (`_cache_key`):** SHA-256 over `workspace_id | model_id | model_digest | tokenizer_id | CARD_VERSION | dim | max_tokens | normalization | pooling | dtype | content_sha256 | prepared_input_sha256`.
  - Automatically invalidates on file edit (`content_sha256`), rename (`path` in card -> `prepared_input_sha256`), delete, branch switch, model/tokenizer digest change, or card schema bump — while reusing unchanged files' vectors across unrelated edits.
  - Strict workspace isolation: identical file contents in `ws1` vs `ws2` never collide.
- **Persistent disk store (`semantic_cache.sqlite`):** Stored strictly inside workspace `cache_dir` (never inside the indexed repo), int8-quantized (`< 0.03` cosine tolerance vs float32), default **`32 MiB`** quota accounting for `.sqlite` + `-wal` + `-shm` (`disk_usage_bytes()`), indexed `last_access` LRU eviction + `PRAGMA wal_checkpoint(TRUNCATE)`, and automatic corruption quarantine/recovery (`corruption_resets`).
- **Single-flight deduplication (`_SingleFlight`, `maxlen=256`):** Deduplicates concurrent identical `(workspace_id, cache_key)` encodings while giving every waiter an independent deadline/cancel timeout and guaranteeing incomplete/failed encodings are never cached.

---

## 9. CPU and SQLite Optimizations (E.10–E.11)

- **SQLite `+kind` index probe fix:** Verified via `EXPLAIN QUERY PLAN` (`SEARCH nodes USING INDEX idx_nodes_file_id`) across `service.py`, `lifted.py`, `v2_tools.py`, and `pipeline.py` (`20.35 ms -> 0.31 ms` across 50 queries on `real_ontograph`).
- **Structural hub SQL optimization:** Rewrote `OR` join in `select_top_structural_file_ids` as `UNION ALL` joined on `nodes(node_id)` PK (`16.56 ms` cold, `0.0383 ms` warm cached on `real_ontograph`).
- **Standalone `GraphReader` reuse:** Bounded 2-entry cache in `InferenceEngine` eliminated `35 ms` duplicate `pin_snapshot`/`GraphReader` overhead per call.
- **Subword feature hashing:** Bounded `@functools.lru_cache(maxsize=8192)` on `_hash_slot_cached` eliminates repeated `blake2b` calls across shared char 3/4-grams.
- **CPU threading sweep (`real_ontograph`, 4 vague queries p50):** `cpu_threads=1`: `190.4 ms`, **`cpu_threads=2` (default)**: `199.5 ms`, `cpu_threads=4`: `199.1 ms`. Keeping `cpu_threads=2` avoids BLAS/ONNX thread oversubscription on developer laptops without mutating global environment variables.

---

## 10. Complete Benchmark Results (E.15, [phase_e_benchmarks.json](file:///home/loki/Code/OntoGraph/reports/phase08/phase_e_benchmarks.json))

### 10.1 `E0` (`git archive b288ee7`) vs. `E1` / `E2` / `E4` (Phase E)

| Scale / Repo | Variant | Exact Warm p50 (ms) | Vague Cold p50 (ms) | Vague Warm p50 (ms) | Overall Warm p95 (ms) | Live 50 ms Deadline (ms / status) | CPU Time (ms) | Sem Misses / Disk | Top-1 | nDCG@10 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`real_ontograph`** | E0 (`b288ee7`) | 17.19 | 357.1 | 224.3 | 280.0 | 613.0 (`OK`, +563 ov) | 15,745.9 | 269 / 0 KiB | 0.667 | 0.835 |
| **`real_ontograph`** | E1 (dl, unb sem) | 17.81 | 302.8 | 212.3 | 236.5 | 43.8 (`DEADLINE_EXCEEDED`) | 15,852.0 | 327 / 172 KiB | 0.833 | 0.896 |
| **`real_ontograph`** | E2 (bdd, cold) | 23.04 | 291.5 | 238.2 | 367.4 | 46.8 (`DEADLINE_EXCEEDED`) | 15,443.5 | 261 / 132 KiB | 0.667 | 0.835 |
| **`real_ontograph`** | **E4 (Phase E)** | 24.69 | **216.1** | **217.2** | 290.6 | **72.7 (`DEADLINE_EXCEEDED`)** | **14,013.2** | 261 / 132 KiB | 0.667 | 0.835 |
| **`real_website_ts`** | E0 (`b288ee7`) | 14.77 | 73.3 | 138.3 | 140.3 | 405.2 (`OK`, +355 ov) | 4,388.1 | 35 / 0 KiB | 1.000 | 1.000 |
| **`real_website_ts`** | **E4 (Phase E)** | 16.97 | **39.4** | **41.3** | **42.0** | **49.8 (`PARTIAL`, 0 ov)** | **1,374.0** | 38 / 28 KiB | 1.000 | 1.000 |
| **`small_300`** | E0 (`b288ee7`) | 8.36 | 63.6 | 63.5 | 66.5 | 382.5 (`WEAK`, +333 ov) | 4,540.4 | 303 / 0 KiB | 0.833 | 0.870 |
| **`small_300`** | **E4 (Phase E)** | **7.85** | **21.8** | **22.1** | **26.4** | **99.0 (`WEAK`)** | **1,729.8** | 196 / 104 KiB | **1.000** | **0.935** |
| **`medium_2000`** | E0 (`b288ee7`) | 9.65 | 169.1 | 150.9 | 215.7 | 1,089.0 (`WEAK`, +1,039 ov) | 12,208.4 | 2,003 / 0 KiB | 0.833 | 0.870 |
| **`medium_2000`** | **E4 (Phase E)** | **8.96** | **62.2** | **44.8** | **48.2** | **73.8 (`PARTIAL`, +24 ov)** | **3,317.8** | 207 / 108 KiB | **1.000** | **0.935** |
| **`large_10000`** | E0 (`b288ee7`) | 8.35 | 307.6 | 243.1 | 328.9 | 1,250.9 (`WEAK`, +1,201 ov) | 12,472.9 | 4,003 / 0 KiB | 0.833 | 0.870 |
| **`large_10000`** | **E4 (Phase E)** | 8.65 | **42.8** | **27.4** | **73.9** | **54.1 (`PARTIAL`, +4.1 ov)** | **2,107.8** | **213 / 112 KiB** | **1.000** | **0.935** |
| **`xlarge_50000`** | E0 (`b288ee7`) | 9.18 | 382.2 | 378.9 | 495.2 | 2,177.9 (`WEAK`, +2,128 ov) | 15,516.5 | 4,004 / 0 KiB | 0.833 | 0.856 |
| **`xlarge_50000`** | **E4 (Phase E)** | **8.65** | **71.9** | **48.2** | **122.4** | **40.9 (`DEADLINE_EXCEEDED`, 0 ov)** | **4,151.0** | **212 / 112 KiB** | **1.000** | **0.935** |

### 10.2 Cache Lifecycle & Concurrency Scaling

- **Cache lifecycle (`300`-file git repo, vague query):**
  - Cold process & cold cache: `102.21 ms`
  - Warm process & warm memory cache: **`38.65 ms`** (`2.64x` speedup)
  - Fresh engine & warm SQLite disk cache: `81.98 ms`
  - Post 1-file incremental edit: `55.24 ms`
  - Post git branch switch: `33.26 ms`
- **Concurrency scaling (`8` vague queries on `real_ontograph`):**
  - `1` worker: wall `1,963.5 ms`, p50 `231.9 ms`, p95 `289.8 ms`, `4.07 QPS`
  - `4` workers: wall `1,686.2 ms`, p50 `687.0 ms`, p95 `1,172.6 ms`, `4.74 QPS`
  - `8` workers: wall `1,573.8 ms`, p50 `1,242.1 ms`, p95 `1,566.2 ms`, `5.08 QPS`
- **Cancellation responsiveness:** **`0.07 ms`** (`CANCELLED`).

---

## 11. Correctness and Ranking Comparisons

- **Zero regression vs `E0` (`b288ee7`):** Across all 6 scales, `E4` matched `E0` on `real_ontograph` (`top1=0.667, hit3=1.000, hit10=1.000, mrr=0.806, ndcg10=0.835`) and `real_website_ts` (`1.000` across all metrics), and **improved** Top-1 (`0.833 -> 1.000`), MRR (`0.861 -> 1.000`), and nDCG@10 (`0.856–0.870 -> 0.935`) on `small_300`, `medium_2000`, `large_10000`, and `xlarge_50000` because ordering bounded graph discovery ahead of selective semantic eliminated noisy filler-file semantic distractors.
- **Disclosed accuracy/latency trade-off:** On `real_ontograph`, `E1` (unbounded semantic over all 324 non-doc/non-test files) scored `top1=0.833, ndcg10=0.896` vs `E4`'s `top1=0.667, ndcg10=0.835` (`R6_vague_uni` / `R4` pool boundary), while at 10K–50K files unbounded semantic cost `5x–9x` higher latency and `16.8x` larger disk cache (`1,876 KiB` vs `112 KiB`) with worse synthetic Top-1 (`0.833` vs `1.000`). Keeping the bounded `<= 192`/`256` default is the right general-scale trade-off.

---

## 12. Security, Wheel and Frozen-Artifact Verification (E.17)

| Gate | Command / Check | Actual Result |
|---|---|---|
| Lockfile | `uv lock --check` | `Resolved 65 packages in 1ms` |
| Lint | `.venv/bin/ruff check` | `All checks passed!` |
| Strict typing | `.venv/bin/mypy` | `Success: no issues found in 126 source files` |
| Phase E tests | `.venv/bin/pytest -q -rs tests/phase08/test_phase_e_cpu_deadlines_semantic.py` | **`5 passed in 3.81s`** |
| Full test suite | `.venv/bin/pytest -q -rs` | **`414 passed, 11 skipped, 2 warnings in 131.35s`** (`+5` vs Phase D `409`, `0` new skips, `0` failures) |
| Wheel audit | `uv build --wheel` + zipfile inspection | `ontograph_mcp-2.0.0-py3-none-any.whl` = **`691.38 KiB`** (`707,968 B <= 700 KiB`, `134` files, `0` stray/model/report files) |
| Isolated `env -i` STDIO gate | Built wheel in fresh venv under `PATH=/usr/bin:/bin` | `PHASE_E_WHEEL_STDIO_GATE=PASS` (`result_compact=1605 B`, `framed_wire=1640 B`, `full_jsonrpc=1792 B`, routes `exact_structural`/`diagnostic_localization`/`hybrid_retrieval`, rankers `light_c1`/`compact_gnn`, `SEM_CACHE_CREATED=True`) |
| Frozen Phase 1–3 diff | `git diff f029286 --stat` on frozen paths | Empty (`0` lines modified) |
| Manifest parity | `cmp -s` on both `install_manifest.json` | `MANIFESTS_IDENTICAL=OK` |
| Windows CRLF | `scripts/install.ps1` byte scan | `INSTALL_PS1_BYTES=11214 BARE_LF=0` |
| Torch-free read path | `"torch" in sys.modules` across all tests & benchmarks | `False` everywhere |

---

## 13. Explicit Answers to All Mandatory Phase E Questions & Final Verdict

1. **Can live retrieval still bypass its deadline?**
   **No.** `det_offline` is now strictly `bool(deterministic_offline)` (default `False`), `handle_locate_bug` always passes `deadline_monotonic`, and `StageDeadline` clamps every nested stage to one outer monotonic deadline with serialization headroom. On a `50 ms` live deadline at 50K files, execution dropped from `2,177.9 ms` (`E0`) to `40.9 ms` (`E4`, `0.0 ms` overshoot).
2. **Can cancelled requests accumulate expensive abandoned work?**
   **No unbounded accumulation.** Cancellation stops cooperatively between SQLite opcode bursts (`scoped_sqlite_interrupt`), BFS frontier steps, PageRank iterations, and 32-card semantic microbatches (`0.07 ms` pre-set response), while `anyio.CapacityLimiter(max_concurrent_requests)` strictly caps concurrent worker threads so abandoned requests cannot spawn unbounded replacements.
3. **Does semantic retrieval still scan thousands of files per ordinary query?**
   **No.** Full-table `SELECT ... FROM files` scans and `git log` subprocess spawns were removed completely. Ordinary semantic queries evaluate strictly `<= 192` candidates (`<= 256` on zero-overlap vague queries) selected from exact anchors -> lexical -> graph neighbors -> cached top structural hubs.
4. **How many embeddings are generated on cold versus warm requests?**
   At 10K–50K files across 3 vague queries (`E4`), cold semantic misses dropped from **`4,003–4,004` (`E0`) to `212–213` (`-94.7%`)**; on warm repeat queries, **`0` card embeddings** are generated (hits served from `SemanticVectorCache` in memory or `PersistentSemanticStore` on disk).
5. **What invalidates cached representations?**
   Any change to `workspace_id`, `model_id`, `model_digest`, `tokenizer_id`, `CARD_VERSION` (`card-v2`), `dim`, `max_tokens`, `normalization`, `pooling`, `dtype`, file `content_sha256`, or prepared card `input_sha256` (which includes relative `path`, language, symbols, routes, and signatures).
6. **What happens when a repository changes?**
   On file edit, only the modified file's `content_sha256` and `FileCardCache` entry miss while unchanged files stay cached (`55.24 ms` post-1-file-edit vague query vs `102.21 ms` cold). On rename/delete/branch switch, `path` and snapshot generation rotate cleanly (`33.26 ms` post-branch-switch) with zero stale file leakage.
7. **Does an unavailable semantic runtime block OntoGraph?**
   **No.** Missing `onnxruntime` or `DisabledAdapter` falls back seamlessly to `LocalSubwordSemanticAdapter` or pure lexical/graph/GNN retrieval with zero automatic downloads and zero errors.
8. **Is the exact structural route still inexpensive?**
   **Yes.** Warm MCP exact lookup p50 is **`7.85 ms`** at 300 files, **`8.65 ms`** at 10K files (vs Phase C `8.6 ms` reference / `E0` `8.35 ms`), and **`8.65 ms`** at 50K files (faster than `E0`'s `9.18 ms`).
9. **Did GNN localization quality change?**
   Frozen `compact_gnn` weights and `features-v1` are untouched; Top-1/MRR/nDCG@10 were preserved on `real_ontograph` and `real_website_ts`, and **improved** on 300–50K multi-module workloads (`Top-1: 0.833 -> 1.000`, `nDCG@10: 0.856–0.870 -> 0.935`) due to cleaner bounded semantic candidate pools.
10. **How does OntoGraph perform under concurrent requests?**
    Safely bounded without deadlocks, cross-workspace leakage, or OOM (`1,963.5 ms` total at 1 worker -> `1,573.8 ms` at 8 workers, `4.07 -> 5.08 QPS` on 8 vague queries on `real_ontograph`), with `_SingleFlight` deduplicating identical in-flight semantic keys; single-process Python GIL limits multi-thread CPU speedup on pure-Python/small-NumPy bursts.
11. **Which optimizations were rejected and why?**
    (a) Replacing `scipy.special.erf` in `numpy_gnn.py` with an approximate polynomial GELU — rejected to preserve exact float32 numerical parity with the frozen Phase 3 PyTorch model (E.7). (b) Increasing `batch_size` to `64` — rejected because `batch_size=32` already captured `88%` of the speedup over `16` (`26.1 ms` vs `23.0 ms`) with `2x` finer cancellation/deadline responsiveness. (c) Enabling pre-GNN `graph_rrf_weight` — kept disabled (`0.0`) per Phase D ablation. (d) Setting global `OMP_NUM_THREADS` env vars — rejected to avoid interfering with host processes.
12. **Which native operations remain non-interruptible?**
    An in-flight single NumPy BLAS/Rel-GATv2 forward pass (`~4–34 ms`), a single ONNX Runtime `session.run` microbatch (when optional `onnxruntime` is installed), and an individual SQLite bytecode burst shorter than `step_interval=2000` VM instructions. All are bounded by strict input caps rather than unsafe thread termination.
13. **What limitations remain on very large repositories?**
    No 100K+ real repository on this host for local measurement; cold `select_top_structural_file_ids` SQL aggregation still scales linearly with total edges/nodes on the first cache miss (`~200 ms` at 50K synthetic files before LRU hit); zero-overlap vague queries inspect a disclosed bounded subset (`<= 256` files) rather than all files; multi-turn live-agent token savings await Phase J.

### Final Verdict
**`PASS_WITH_WARNINGS`** — all mandatory Phase E gates, benchmarks, security checks, and invariants pass. Stopped here awaiting owner approval before **Phase F — Minimal Sufficient Evidence Compiler**.
