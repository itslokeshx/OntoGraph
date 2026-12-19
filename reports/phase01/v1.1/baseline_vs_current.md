# M14 Baseline Diagnosis: Execution Path, Bottlenecks & Legacy Coverage

- **Verified Checkout Branch:** `phase01/repository-intelligence-v1`
- **Verified M13 HEAD:** `0bd9271517a14c3962d0ee4bc848ff09def14f68`
- **Earlier Measurement SHA:** `875cea3d38ff73ee46e049e738b599fd27895bcd`
- **Hardware / Runtime:** Linux `6.8.0-136-generic-x86_64`, 8 logical CPUs (`i5-1135G7 @ 2.40GHz`, 15 GiB RAM), Python `3.12.3`, SQLite `3.45.1` (`FTS5` ON), NumPy `2.5.5`, SciPy `1.18.1`
- **Raw Receipts:** [`m14_baseline_profile.json`](./m14_baseline_profile.json) · [`m14_churn_probe.json`](./m14_churn_probe.json)

---

## 1. End-to-End Execution Path Reconstruction

1. **CLI & API entry:** [`cli._cmd_index`](../../../src/ontograph/cli.py#L89) → [`api.sync`](../../../src/ontograph/api.py#L85) → [`pipeline.sync_workspace`](../../../src/ontograph/index/pipeline.py#L126)
2. **Lock & orphan recovery:** [`WriterLock`](../../../src/ontograph/snapshots.py#L31) (`writer.lock` POSIX flock) → [`recover_and_cleanup_orphans`](../../../src/ontograph/snapshots.py#L112) (validates `ready_gen` OGCSR directory before pruning unleased generations).
3. **Inventory & hashing:** [`discover_inventory`](../../../src/ontograph/index/inventory.py#L169) scans workspace through `WorkspaceJail` using `(size, mtime_ns)` hints from `files` when `verify_hashes=False`.
4. **Change classification & no-op short-circuit:** [`classify_changes`](../../../src/ontograph/index/incremental.py#L96) compares `files` + `inventory` + `policy_fingerprint`; if unchanged, exits immediately before CAS/parse/resolve.
5. **CAS source staging:** [`SourceStore.put_bytes(..., fsync_each=False)`](../../../src/ontograph/storage/source_store.py#L66) + single [`flush_storage()`](../../../src/ontograph/storage/source_store.py#L119).
6. **Parse / extraction cache:** [`sync_workspace`](../../../src/ontograph/index/pipeline.py#L284-L311) loads *all* rows from `extraction_cache` and calls `deserialize_extraction` (`zlib.decompress` + `json.loads`) for every untouched file as well as reparsing changed files via [`registry.parse`](../../../src/ontograph/extractors/registry.py).
7. **Resolution:** Calls all 6 whole-repository passes unconditionally: `build_symbol_table` → `resolve_all_imports` → `build_inheritance_edges` → `resolve_all_calls` → `resolve_web_relationships` → `resolve_data_access` (+ optional `mine_git_cochange`).
8. **SQLite staging & OGCSR publish:** Inside `write_transaction`, deletes & rewrites 100% of `inventory`, `nodes`, `refs`, `edges`, and loops over all `eligible_entries` for `source_blobs`, `generation_sources`, `files`, updating `fts_docs`/`fts_files` for changed files; then calls [`compile_ogcsr_generation`](../../../src/ontograph/graph/compiler.py#L50), flips `ready_gen`, commits, cleans orphans, and runs `PRAGMA wal_checkpoint(PASSIVE)`.
9. **Reader startup (`pin_snapshot`):** Opens `?mode=ro` SQLite (`BEGIN DEFERRED`), acquires shared generation lease in `leases/`, constructs [`GraphReader`](../../../src/ontograph/graph/reader.py#L14) (`mmap`), verifies checksums unless disabled.

### Harness Metric Definitions (`level_a.py` / `run_real_repos.py` / `generate_phase01_reports.py`)
- `discovered_entries` = files + pruned directories + symlinks + special files seen during walk + missing `git ls-files` entries.
- `eligible_files` = `indexed_files + partial_files + failed_files`.
- `parsed_this_run` / `reused_this_run` track AST extractions computed vs loaded from `extraction_cache` during `sync_workspace`.
- `stage_timings_ms` includes `discovery_and_hash`, `source_cas`, `parse_and_extract`, `resolve`, `cochange`, `sqlite_stage`, `graph_compile` (inclusive of `validate_graph_directory` checksum verification & fsyncs); orphan GC & `wal_checkpoint(PASSIVE)` happen after `graph_compile` and inside `total`.
- **Important baseline harness defect found:** [`benchmarks/level_a.py`](../../../benchmarks/level_a.py#L290) ran cold indexing in an isolated subprocess (`peak_rss_mb_max = 1,275.96 MB` at 50K), then ran all incremental edits and queries *inside the caller orchestrator process* and saved its cumulative `RUSAGE_SELF.ru_maxrss` as `steady_rss_mb` (`1,399.66 MB`). Fresh isolated subprocess reader probes measured on this exact M14 checkout are **`38.57 MB` at 500 files** and **`60.31 MB` at 5,000 files** (`pin_ms = 3.18 ms` and `12.10 ms`).

---

## 2. Measured 500-File & 5,000-File Baseline Replay (Unchanged `0bd9271`)

### Stage Timings & End-to-End Reader Visibility (Cohort A, `seed=2026`, `cochange=False`)

| Scale | Scenario | Sync Wall (ms) | Fresh Reader Pin (ms) | Discovery (ms) | CAS (ms) | Parse/Cache (ms) | Resolve (ms) | SQLite Stage (ms) | Graph Compile (ms) | Peak RSS |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 500 | Cold (isolated subproc) | `690.54` | `3.18` | `67.31` | `81.39` | `212.24` | `55.52` | `156.52` | `55.22` | `56.45 MB` *(reader `36.79 MB`)* |
| 500 | No-op | `37.13` | `3.55` | `20.47` | `0.00` | `0.00` | `0.00` | `0.00` | `0.00` | — |
| 500 | Literal body edit (`util_0.ts`) | `420.38` | `—` | `24.61` | `11.61` | `50.94` | `63.59` | `166.23` | `55.42` | — |
| 500 | Symbol rename (`computeItem_0`) | `400.60` | `—` | `23.91` | `9.89` | `47.41` | `52.06` | `179.13` | `44.23` | — |
| 500 | Alias edit (`tsconfig.json`) | `432.15` | `3.96` | `22.08` | `71.92` | `42.10` | `57.19` | `156.79` | `38.77` | — |
| 500 | File delete | `427.64` | `3.87` | `21.48` | `9.54` | `76.39` | `90.17` | `140.68` | `41.61` | — |
| 5,000 | Cold (isolated subproc) | `6,357.07` | `12.10` | `601.87` | `549.32` | `2,095.92` | `861.65` | `1,549.88` | `312.22` | `166.41 MB` *(reader `57.52 MB`)* |
| 5,000 | No-op | `282.55` | `11.85` | `206.29` | `0.00` | `0.00` | `0.00` | `0.00` | `0.00` | — |
| 5,000 | Literal body edit (`util_0.ts`) | `4,023.52` | `6.08` | `225.74` | `92.87` | `492.54` | `881.21` | `1,628.26` | `350.72` | — |
| 5,000 | Symbol rename (`computeItem_0`) | `4,687.96` | `12.37` | `220.85` | `95.57` | `473.82` | `1,099.17` | `2,068.74` | `352.56` | — |
| 5,000 | Alias edit (`tsconfig.json`) | `3,892.72` | `11.98` | `191.01` | `622.13` | `419.33` | `647.98` | `1,401.71` | `293.07` | — |
| 5,000 | File delete | `3,526.75` | `11.67` | `179.24` | `71.93` | `351.89` | `707.08` | `1,519.35` | `371.08` | — |

### Proof of Unrelated Physical SQL Churn (`m14_churn_probe.json` — RED Regression)
- On the 5,000-file literal body edit in a single file (`util_0.ts`), logical graph counts remained identical (`nodes: 26,480 -> 26,480`, `edges: 32,585 -> 32,585`), **yet `node_id`s shifted from `[1, 26480]` to `[26481, 52960]` (`26,480` new node IDs allocated) and `edge_id`s shifted from `[1, 32585]` to `[32586, 65170]` (`32,585` new edge IDs allocated)**.
- **Result of baseline locality probe:** **`RED`**.

### Storage & Disk Allocation Breakdown (5,000 Files)
- **Apparent cache size:** `56,063,281 B` (`53.47 MiB`), **Allocated disk blocks (`st_blocks * 512`):** `75,784,192 B` (`72.27 MiB`).
- **CAS amplification:** `5,000` separate `.zlib` files = `774,528 B` apparent vs **`20,480,000 B` allocated (`26.4x` block overhead; `4,096 B` minimum block per tiny file)** — extrapolates to `204.8 MB` allocated for `7.8 MB` apparent CAS at 50K!
- **SQLite `dbstat` top consumers (`5K`):** `edges` (`10.01 MB`), `nodes` (`7.18 MB`), `extraction_cache` (`5.12 MB`), `refs` (`4.98 MB`), `sqlite_autoindex_edges_1` (`4.42 MB`), `fts_docs` (`2.79 MB`), `sqlite_autoindex_nodes_1` (`1.76 MB`), `fts_files_data` (`1.11 MB`). Deletion + re-insertion creates dead WAL/freelist pressure on repeated edits.

### `cProfile` Dominant Hotspots on 5K Body Edit
1. **`sqlite_stage` (~45%, `1.63 s`):** Full `DELETE`/`INSERT` of all `26,480` nodes, `14,531` refs, `32,585` edges (`73,599` `json.dumps(..., sort_keys=True)` calls), plus `15,045` per-file SQLite statements inside loops.
2. **`resolve` (~22–34%, `0.88–1.10 s` at 5K; `25.99 s` at 50K):** Quadratic $O(R_{client} \times R_{routes})$ loop in `resolve_web_relationships` scanning `result.route_nodes.items()` per client request (`3.4M` dict `.get()` calls at 5K!), plus rebuilding the entire `SymbolTable` across 5,000 files.
3. **`parse_and_extract` (~12%, `0.49 s` at 5K):** Unconditional fetch & `zlib`/`json` deserialization of all `4,999` unchanged `extraction_cache` rows.
4. **`discovery_and_hash` (~0.19 s no-op at 5K):** `190,000` `fnmatch()` calls for `DEFAULT_SENSITIVE_GLOBS` (`38` globs checked twice per file).
5. **`alias_change` `source_cas` regression (`0.62 s` vs `0.09 s`):** Changing `tsconfig.json` tags all unchanged files as `ChangeKind.CONFIG_CHANGED != UNCHANGED`, causing `pipeline.py` lines 253–270 to re-read every untouched source file from disk even though SHA-256 already matched!

---

## 3. Legacy `archive/v1/tests` Coverage Audit

| Legacy Suite (`c604527^:archive/v1/tests`) | Current Coverage / Replacement | Intentionally Deferred / Gap in v1.1 |
| --- | --- | --- |
| `test_archive.py`, `test_graph_store.py`, `test_cli.py`, `test_git_cochange.py` | Replaced in `test_storage_cas_and_fts.py`, `test_cli_and_eval.py`, `test_snapshots_incremental_and_cochange.py` | Interactive handcheck resume CLI (`test_handcheck_noninteractive_and_resume`) & CLI exit code on missing repo (`M19`) |
| `test_full_stack_web.py` | Replaced in `tests/integration/test_full_stack_resolution.py` | Single-repo continuous UI→DB demo (`M18.3`) |
| `test_incremental_equals_full.py` | Replaced in `test_property_incremental_equals_fresh` + `test_snapshots_incremental_and_cochange.py` | Missing work-count row-locality assertions (`M15.4`) |
| `test_publication.py` | Fault injection in `test_historical_and_crash.py` | Missing real `SIGKILL` subprocess kill tests (`M17.2`) |
| `test_never_crash.py` | Security/binary/chmod checks in `test_security_boundaries.py` | 10,000-function single-file extraction cap & corrupt leftover WAL recovery (`M17.2`/`M18`) |
| `test_extractor.py`, `test_resolver.py`, `test_site_evidence.py` (Go/Java/C++/Rust) | Fixtures kept under `tests/fixtures/{go,java,cpp,rust,precision_go,precision_java}`; JS/TS/TSX/Py covered in `test_cases_1_to_12.py` | Level C Go/Java/C++/Rust semantic graph enrichment explicitly deferred past v1.1 Gate G1 (PDF p. 10), verified as Level C lexical-safe only; JS/TS/Py cases audit-expanded in `M18.2` |
| `test_semantic_followup.py` | Not yet ported for SCIP | Optional local SCIP provider adapter + coordinate conversion + conflict quarantine (`M18.1`) |

---

## 4. M14.3 Change Proposal (Architectural Remediation Plan)

To eliminate the `3.7–54 s` local-edit bottleneck while preserving 100% canonical parity (`incremental == fresh`) and reader isolation, we will replace whole-repository SQL/resolution rebuilds in `sync_workspace` with a deterministic **`ChangePlan` & dependency-closure incremental engine (M15)**: maintain indexed reverse lookup dependencies in SQLite/memory (resolved targets, bare/unresolved import & call keys, route templates, config aliases), deserialize and resolve only the bounded dependency closure of modified/added/removed files, apply surgical batched SQL updates strictly to changed `files`, `inventory`, `nodes`, `refs`, `edges`, and `fts_docs`/`fts_files` rows (preserving untouched primary IDs), replace quadratic route matching in `routes.py` with an indexed `(method, path_template)` lookup plus compiled regex sensitive-file matching in `inventory.py`, and reuse immutable `OGCSR v1` binary payloads via manifest pinning whenever graph adjacency and node mappings remain unchanged before Layering M16 staged lexical-first readiness/watcher, M17 disk quotas + CAS pack/hard-kill recovery + isolated reader RSS tracking, M18 SCIP/full-stack/partial-file fixes, M19 exact counting/review CLI, and M20–M21 full Cohort A/B/C qualification.

---

## 5. M15 Delta Engine & Locality Comparison (500 & 5,000 Files)

- **Raw M15 Measurement Receipt:** [`m15_profile.json`](./m15_profile.json)
- **Changes Landed:** Schema v2 (`lookup_deps`, `file_surfaces`, `scip_evidence`, `cas_pack_entries` + `_migrate_v1_to_v2`), `index/delta.py` (`ChangePlan`, reverse dependency closure, mounted router & alias invalidation, `StagedView` lookups, surgical `_reconcile_table_rows`), key-only `extraction_cache` check, O(1) `routes_by_method_path`, compiled `_SENSITIVE_RE` in `inventory.py`, vectorized NumPy CSR/CSC compilation, and immutable `graph_payloads/` OGCSR payload reuse (`graph_bytes_written = 0` on literal edits). Also fixed nested local lexical definitions shadowing imports in `resolve/calls.py`.

| Scale | Scenario | M14 Baseline (ms) | M15 Delta (ms) | Speedup | `sqlite_stage` M14 → M15 (ms) | `resolve` M14 → M15 (ms) | `max(node_id)` Before → After | `graph_bytes_written` |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 500 | No-op | `37.13` | `40.83` | `0.91x` | `0.00 → 0.00` | `0.00 → 0.00` | invariant | `0` |
| 500 | Literal body edit | `420.38` | `83.45` | **`5.04x`** | `166.23 → 5.22` | `63.59 → 0.64` | `2631 → 2631` (**`0`** churn) | `0` (`payload_reused=1`) |
| 500 | Symbol rename | `400.60` | `94.40` | **`4.24x`** | `179.13 → 9.38` | `52.06 → 1.12` | `4` nodes touched | `112,480` |
| 500 | Alias change (`tsconfig.json`) | `432.15` | `237.57` | **`1.82x`** | `156.79 → 57.76` | `57.19 → 29.51` | `2` nodes touched | `0` (`payload_reused=1`) |
| 500 | File delete | `427.64` | `83.18` | **`5.14x`** | `140.68 → 6.18` | `90.17 → 0.40` | `0` untouched churn | `112,480` |
| 5,000 | No-op | `282.55` | `214.15` | **`1.32x`** | `0.00 → 0.00` | `0.00 → 0.00` | invariant | `0` |
| 5,000 | Literal body edit | `4,023.52` | `638.99` | **`6.30x`** | `1,628.26 → 51.79` | `881.21 → 3.26` | `26480 → 26480` (**`0`** churn) | `0` (`payload_reused=1`) |
| 5,000 | Symbol rename | `4,687.96` | `684.37` | **`6.85x`** | `2,068.74 → 59.37` | `1,099.17 → 10.38` | `4` nodes / `8` edges touched | `1,132,210` |
| 5,000 | Alias change (`tsconfig.json`) | `3,892.72` | `2,065.54` | **`1.88x`** | `1,401.71 → 453.15` | `647.98 → 573.55` | `2` nodes touched | `0` (`payload_reused=1`) |
| 5,000 | File delete | `3,526.75` | `636.07` | **`5.54x`** | `1,519.35 → 71.83` | `707.08 → 3.78` | `0` untouched churn | `1,132,210` |

> [!NOTE]
> `eq_fresh_ok = true` was verified against an independent empty-cache clean oracle after all sequential mutations (`noop`, `literal_body_edit`, `symbol_rename`, `alias_change`, `add_file`, `delete_file`) on the 500-file Cohort A repository. Notice that remaining `~540–680 ms` on 5K edits is dominated by filesystem metadata walk (`discovery_and_hash` `100 ms`), CAS existence checks (`source_cas` `87 ms`), and deterministic topology hashing/array build (`graph_compile` `155 ms`, which will be examined alongside reader RSS/quotas in M17).

---

## 6. M20 Full Benchmark Matrix (Cohort A `100–50K`, Cohort B `500–5K` Packed CAS, & 8 Real Repos)

- **Measurement Commit:** `56c6094281f07a548fef670bd166e68594791b7c` (pre-M20 HEAD; M20 scripts run verbatim)
- **Raw Receipts:** [`m20_benchmarks.json`](./m20_benchmarks.json) · [`m20_real_repos.json`](./m20_real_repos.json) · [`timings.jsonl`](./timings.jsonl) (`104` JSONL rows)
- **Harness Fix:** Replaced inherited `RUSAGE_SELF.ru_maxrss` with per-process `/proc/self/status` `VmHWM` (`read_proc_memory_bytes()`) in `benchmarks/level_a.py` and isolated subprocess reader probes in `scripts/run_m20_benchmarks.py`.

### Cohort A (`seed=2026`, loose CAS, `pack_cas=False`)

| Scale | Cold (ms) | No-op p50 (ms) | Body Edit p50 (ms) | Decl / Rename / Add / Del / Move (ms) | Alias (ms) | Bulk 100 (ms) | FTS p50/p95 (ms) | Reader `VmHWM` | Indexer `VmHWM` | Cache App / Alloc (files) |
| ---: | ---: | ---: | ---: | --- | ---: | ---: | --- | ---: | ---: | --- |
| `100` (`23,604 B`) | `286.98` | `19.796` | `82.86` | `83.56 / 77.84 / 81.44 / 79.36 / 74.31` | `90.89` | `213.15` | `0.294 / 0.612` | `37.07 MiB` | `46.38 MiB` | `1.56 / 1.96 MiB` (`115`) |
| `500` (`125,215 B`) | `982.63` | `31.137` | `170.815` | `192.56 / 212.96 / 172.27 / 167.11 / 177.38` | `341.62` | `272.54` | `0.366 / 0.941` | `37.34 MiB` | `58.70 MiB` | `5.78 / 7.69 MiB` (`515`) |
| `1,000` (`254,452 B`) | `1,901.15` | `53.533` | `316.665` | `346.43 / 330.13 / 328.89 / 401.74 / 335.77` | `614.85` | `524.19` | `0.490 / 1.234` | `37.77 MiB` | `72.81 MiB` | `11.07 / 14.86 MiB` (`1,015`) |
| `5,000` (`1,294,376 B`) | `9,045.19` | `255.936` | `1,329.919` | `1,429.14 / 1,376.11 / 1,471.68 / 1,311.21 / 1,547.25` | `3,387.54` | `1,471.30` | `2.354 / 4.490` | `40.95 MiB` | `189.47 MiB` | `53.58 / 72.39 MiB` (`5,015`) |
| `10,000` (`2,616,703 B`, `reps=2`*) | `16,756.06` | `463.830` | `2,573.996` | `2,588.24 / 2,534.37 / 2,516.46 / 2,425.97 / 2,630.81` | `6,859.21` | `2,561.22` | `4.292 / 7.137` | `44.57 MiB` | `335.82 MiB` | `108.16 / 145.76 MiB` (`10,015`) |
| **`50,000` (`13,259,873 B`, `reps=1`)** | **`86,369.05`** | **`2,329.085`** | **`11,426.458`** | `12,003.08 / 11,611.27 / 11,627.51 / 11,464.56 / 11,607.48` | `72,415.92` | `11,387.43` | `19.547 / 29.608` | **`67.64 MiB`** (`70,922,240 B`) | `1,493.28 MiB` | `551.54 / 739.43 MiB` (`50,015`) |

- **50K vs M13 Baseline (`875cea3`):** `body_edit` dropped from **`53,960.87 ms` → `11,426.46 ms` (`4.72x` speedup)**, `noop` from `2,868.82 ms` → `2,329.09 ms` (`1.23x`), and **isolated reader `VmHWM` dropped from the misattributed `1,399.66 MB` inherited `ru_maxrss` → `70,922,240 B` (`67.64 MiB`, `VmSize=450,088,960 B`)**. At 50K, `body_edit` reused the OGCSR payload (`payload_reused=1`, `graph_bytes_written=0`, `sql_nodes_deleted=0`, `sql_refs_deleted=0`, `sql_edges_deleted=0`, `sql_nodes_touched=1`, `sql_edges_touched=2`). `hop1` p50 `0.054 ms`, `hop2` p50 `0.126 ms`, `source_recover` p50 `0.053 ms`, `symbol_lookup` p50/p95 `0.048 / 22.443 ms`, `concurrent_reader_ms` `12,588.23 ms`.
- **Why M20 5K `body_edit` (`1,329.92 ms`) > M15 (`638.99 ms`) & why 50K floor is `11.43 s`:** M17 added post-commit loose-file `cas.gc_unreferenced` + `enforce_cache_quotas` directory scans on every mutating sync (`pipeline.py:1848-1849`), which traverse all `5,015` / `50,015` loose CAS files. Proof in Cohort B below: despite `~7x` larger input bytes and `41,985` edges, packed CAS (`16` files) cuts 5K `body_edit` to **`869.75 ms`**.
- **\*Percentile rounding note:** In `m20_benchmarks.json` (`reps=2` at `10,000`), `_pct` originally used `int(0.95 * (n - 1))`, emitting `p95 == min` for `n=2` (`noop`: `min=416.024, p50=463.83, max=511.636`; `body_edit`: `min=2570.062, p50=2573.996, max=2577.93`). Fixed to nearest-rank `math.ceil(0.95 * n) - 1` in `scripts/run_m20_benchmarks.py` without altering the raw measured JSON.

### Cohort B (`seed=2027`, realistic 1.7 KiB avg files, 4 fan-in hubs, 3-hop barrels, `pack_cas=True`)

| Scale | Cold (ms) | No-op p50 (ms) | Body Edit p50 (ms) | Decl / Rename / Add / Del / Move (ms) | Alias (ms) | Bulk 100 (ms) | FTS p50/p95 (ms) | hop1/hop2 p50 (ms) | Reader `VmHWM` | Cache App / Alloc (files) |
| ---: | ---: | ---: | ---: | --- | ---: | ---: | --- | --- | ---: | --- |
| `500` (`864,234 B`) | `1,073.38` | `33.364` | `124.067` | `133.56 / 143.17 / 131.15 / 107.04 / 105.84` | `185.88` | `197.58` | `0.439 / 1.113` | `0.161 / 0.676` | `38.03 MiB` | `9.48 / 9.52 MiB` (`16`) |
| `5,000` (`8,783,273 B`) | `9,892.87` | `264.495` | **`869.747`** | `956.52 / 905.35 / 927.74 / 954.48 / 844.56` | `2,075.12` | `1,029.80` | `3.972 / 8.846` | `0.312 / 2.560` | `42.24 MiB` | `92.02 / 92.05 MiB` (`16`) |

### Cohort C — 8 Real Open-Source Repositories (`m20_real_repos.json`)

| Repository | Cloned HEAD | Manifest Match | Indexed / Partial | Cold (ms) | No-op (ms) | Body Edit (ms) | Reader `VmHWM` | Raw Sites | Trusted Sites | Distinct Trusted Edges | Reconciled |
| --- | --- | :---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `express` | `43fca52d` | `true` | `209 / 0` | `1,900.68` | `50.55` | `161.91` | `37.97 MiB` | `9,028` | `417` | `3,984` | `true` |
| `mocha` | `7ba3304e` | `true` | `640 / 4` | `3,602.77` | `78.72` | `303.39` | `39.15 MiB` | `14,393` | `1,692` | `8,146` | `true` |
| `zod` | `e3309646` | `true` | `660 / 4` | `8,334.58` | `148.79` | `400.81` | `40.57 MiB` | `44,503` | `3,569` | `13,824` | `true` |
| `zustand` | `e76346b3` | `true` | `72 / 5` | `1,047.41` | `33.68` | `83.94` | `39.39 MiB` | `4,097` | `430` | `2,165` | `true` |
| `cmdk` | `dd2250ed` | `true` | `68 / 0` | `321.57` | `17.34` | `60.37` | `37.65 MiB` | `815` | `98` | `671` | `true` |
| `click` | `656c391b` | `true` | `165 / 0` | `1,368.78` | `31.22` | `121.32` | `40.22 MiB` | `5,829` | `2,137` | `4,013` | `true` |
| `fastapi` | `be154114...e45acca0` | **`false`*** | `3,075 / 0` | `10,539.01` | `250.14` | `844.01` | `41.64 MiB` | `22,825` | `6,061` | `18,845` | `true` |
| `cypress-realworld-app` | `0729f68a` | `true` | `210 / 0` | `1,311.64` | `27.64` | `115.28` | `37.48 MiB` | `4,100` | `814` | `2,353` | `true` |

> [!WARNING]
> **\*`fastapi` legacy manifest SHA typo:** `benchmarks/manifests/real_repos.json` (committed at M12 `875cea3`) records `be154114d8e422c8be48fd489cbd4f2d6152acca0`, which does not exist on GitHub (`git fetch` fails with `couldn't find remote ref`; the middle substring `22c8be48fd489cbd4f2d6152` matches `express`'s commit `43fca52d28a422c8be48fd489cbd4f2d6152bab6`). Actual M12 `reports/phase01/real_repo_results.json` and M20 cloned HEAD both match **`be154114d8e42cb8700f6da5e674581ee45acca0`** identically, producing identical `fastapi` counts (`3,075` indexed, `22,825` raw sites, `18,845` trusted edges). The legacy M12 manifest is left untouched and `m20_real_repos.json` records `matches_pinned: false` transparently.
