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
