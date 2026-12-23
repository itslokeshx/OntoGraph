# Phase 5C Acceptance Report — Automatic Indexing, Repository Lifecycle & Live Synchronization

- **Branch:** `phase5a` (built on Phase 5B commit `8d1786e`, verdict `PASS_WITH_WARNINGS`; `main` untouched at `b9109d1`, no push, no merge)
- **Contract:** [phase05c_index_lifecycle.md](file:///home/loki/Code/OntoGraph/docs/contracts/phase05c_index_lifecycle.md)
- **Benchmark Receipt:** [phase05c_lifecycle_benchmarks.json](file:///home/loki/Code/OntoGraph/reports/phase05/phase05c_lifecycle_benchmarks.json)
- **Verdict:** **`PASS_WITH_WARNINGS`**

## 1. Existing Implementation Inspected

- Indexing & incremental engine: [pipeline.py](file:///home/loki/Code/OntoGraph/src/ontograph/index/pipeline.py), [incremental.py](file:///home/loki/Code/OntoGraph/src/ontograph/index/incremental.py), `delta.py`, `inventory.py`, [watcher.py](file:///home/loki/Code/OntoGraph/src/ontograph/index/watcher.py).
- Snapshot, lock, lease & storage layers: [snapshots.py](file:///home/loki/Code/OntoGraph/src/ontograph/snapshots.py) (`WriterLock`, `_acquire_generation_lease`, `has_active_leases`, `recover_and_cleanup_orphans`, `SnapshotHandle`), [api.py](file:///home/loki/Code/OntoGraph/src/ontograph/api.py) (`get_index_status`, `mark_workspace_dirty`), [quotas.py](file:///home/loki/Code/OntoGraph/src/ontograph/storage/quotas.py).
- MCP wiring: [mcp/config.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/config.py), [mcp/lifecycle.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/lifecycle.py), [mcp/handlers.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/handlers.py), [mcp/workspace_resolver.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/workspace_resolver.py), [cli.py](file:///home/loki/Code/OntoGraph/src/ontograph/cli.py).
- Reused 100% of existing SQLite/FTS5, OGCSR v1, CAS, locking, lease, and watcher infrastructure — zero second graph DB, zero new dependencies.

## 2. Problems Reproduced & Architectural Tradeoffs

1. **No unified lifecycle state machine or progress telemetry:** `sync_workspace()` ran synchronously with no progress callback, ETA qualification, pause, resume, or clean cancellation hooks.
2. **No non-blocking auto-first-index / live sync in MCP:** Opening an unindexed repo required manual `ontograph index` first; there was no background auto-start, cross-process `lifecycle_state.json`, dead-owner-PID detection, or `"lc"` status block for Phase 5D.
3. **Watcher could not forward lifecycle hooks:** `WorkspaceWatcher.flush_pending()` called `sync_workspace()` without `progress_callback`, `cancel_event`, or `pause_event`.
4. **Shared daemon evaluation (Section G):** Rejected introducing a persistent daemon in Phase 5C because kernel `flock`/`msvcrt` `WriterLock`, `WatcherLock`, reader generation leases, and atomic `ready_gen` flips already share caches safely across windows with zero IPC/auth surface, zero cross-repo single-process privilege escalation, zero upgrade skew, and zero idle RAM when editors close.
5. **50K single-file update floor measured:** At 50,000 files, 1-file update (`6,546.86 ms`) nearly equals 100-file update (`6,575.10 ms`), proving incremental update time on very large repos is dominated by full filesystem discovery/stat + OGCSR/SQLite reconciliation rather than parsing.

## 3. Files Changed & Why

- **New:**
  - [phase05c_index_lifecycle.md](file:///home/loki/Code/OntoGraph/docs/contracts/phase05c_index_lifecycle.md) — implementation contract and daemon tradeoff table.
  - [lifecycle.py](file:///home/loki/Code/OntoGraph/src/ontograph/index/lifecycle.py) — `LifecycleState` (all 9 canonical states), `LifecycleConfig` (laptop-friendly defaults: `max_concurrent_jobs=1`, `debounce_ms=200`, `max_wait_ms=1000`, `max_queue_size=2048`, `max_active_repos=4`), `WorkspaceLifecycleManager`, qualified ETA (`>=16` files & `>=250 ms`), atomic `lifecycle_state.json` (`0600`) + PID liveness check, cross-process `lifecycle_control.json` (`pause`/`resume`/`cancel`), `compact_lifecycle_summary()`.
  - [test_phase5c_lifecycle.py](file:///home/loki/Code/OntoGraph/tests/phase05/test_phase5c_lifecycle.py) — Phase 5C lifecycle, live sync, pause/resume/cancel, dead-PID, equivalence, lock, and mid-build snapshot tests.
  - [benchmark_phase05c_lifecycle.py](file:///home/loki/Code/OntoGraph/scripts/benchmark_phase05c_lifecycle.py) — reproducible benchmark runner.
  - [phase05c_lifecycle_benchmarks.json](file:///home/loki/Code/OntoGraph/reports/phase05/phase05c_lifecycle_benchmarks.json) — machine-readable benchmark receipt.
- **Modified:**
  - [errors.py](file:///home/loki/Code/OntoGraph/src/ontograph/errors.py) — added `IndexCancelledError`.
  - [pipeline.py](file:///home/loki/Code/OntoGraph/src/ontograph/index/pipeline.py) — optional `progress_callback`, `cancel_event`, `pause_event` checked safely before `ready_gen` flips.
  - [watcher.py](file:///home/loki/Code/OntoGraph/src/ontograph/index/watcher.py) — forwarded lifecycle callbacks/events through `flush_pending()`.
  - [mcp/config.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/config.py), [mcp/lifecycle.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/lifecycle.py), [mcp/handlers.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/handlers.py), [mcp/workspace_resolver.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/workspace_resolver.py) — wired `WorkspaceLifecycleManager`, honest unfinished-index errors, compact `"lc"` telemetry in `get_index_status()` (gracefully shed before dropping core fields), and propagated lifecycle config fields in `WorkspaceStateRegistry`. (Programmatic `MCPServerConfig` defaults keep `auto_index=False, live_sync=False` for backwards-compatible tests.)
  - [cli.py](file:///home/loki/Code/OntoGraph/src/ontograph/cli.py) — `ontograph serve` enables `--auto-index` and `--live-sync` by default (with `--no-auto-index` / `--no-live-sync`, `--max-index-jobs`, `--index-debounce-ms`, `--index-max-queue-size`); added `ontograph lifecycle {status,start,pause,resume,cancel}`.

## 4. Commands Actually Executed

- `.venv/bin/ruff check && .venv/bin/mypy && .venv/bin/pytest -q -rs` (final green run `task-543`)
- `.venv/bin/python scripts/benchmark_phase05c_lifecycle.py --tiers 100,1000,10000,50000 --out reports/phase05/phase05c_lifecycle_benchmarks.json` (solo uncontended run `task-548`)
- `git diff --name-only main -- pyproject.toml uv.lock reports/phase03/ docs/contracts/phase03* artifacts/` and `sha256sum` checks

## 5. Actual Test & Benchmark Results

- **`ruff check`:** `All checks passed!`
- **`mypy`:** `Success: no issues found in 111 source files`
- **`pytest -q -rs`:** **`212 passed, 10 skipped in 50.56s`** (all 10 skips require `torch`/`lightgbm`/`safetensors`). Verified:
  - Non-blocking auto-first-index → live watcher → edit/add → generation bump → old handle returns `STALE_HANDLE`.
  - Pause/resume (`PAUSED` → `READY`) and cancel before publication preserving prior committed snapshot generation.
  - Dead owner PID detection reporting `STALE` (`interrupted_owner_exited`) when prior generation exists.
  - Cross-process CLI `lifecycle pause`/`resume` control file handling.
  - Single-watcher `WatcherLock` rejecting duplicate watcher.
  - Deleted/renamed file drift check (`verify_live=True` → `stale=True, live_file_missing`).
  - `canonical_dump` incremental == fresh full build across add, modify, delete, rename, `pyproject.toml` change, and `git checkout -b feat` branch switch.
  - Mid-build snapshot isolation (pinned gen 1 keeps serving original CAS bytes after gen 2 commits).
  - ETA qualification (`None` / `False` below 16 files or 250 ms).

### Measured Scale & Real-Repo Benchmarks ([phase05c_lifecycle_benchmarks.json](file:///home/loki/Code/OntoGraph/reports/phase05/phase05c_lifecycle_benchmarks.json))

| Repo / Tier | Cold (ms) | Warm (ms) | 1-file (ms) | 100-file (ms) | 1,000-file (ms) | Ren+Del (ms) | Branch (ms) | Mid-Q (ms) | Equiv | Disk (MiB) | RSS (MiB) | HWM (MiB)* |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| Synthetic `100` | `101.17` | `4.53` | `35.30` | `84.49` | — | `46.37` | `52.95` | — | `true` | `0.72` | `43.07` | `43.07` |
| Synthetic `1,000` | `574.25` | `4.81` | `145.23` | `202.61` | `592.07` | `154.56` | — | `8.89` | `true` | `5.46` | `64.41` | `64.75` |
| Synthetic `10,000` | `5,502.51` | `6.20` | `1,283.24` | `1,315.40` | `1,817.63` | `1,242.88` | — | — | — | `42.76` | `93.79` | `167.34` |
| Synthetic `50,000` | `28,540.27` | `16.14` | `6,546.86` | `6,575.10` | `7,087.15` | `6,428.00` | — | — | — | `210.56` | `214.70` | `668.96` |
| `OntoGraph` (`561` + `14` partial, temp cache) | `4,401.49` | `4.30` | — | — | — | — | — | — | — | `55.65` | `203.54` | `668.96`* |
| `aegis-cloud` (`165,000`, read-only) | — | `44.45` | — | — | — | — | — | — | — | `1,005.67` | `203.54` | `668.96`* |
| `nexus-commerce` (`170,000`, read-only) | — | `73.94` | — | — | — | — | — | — | — | `1,579.69` | `245.29` | `668.96`* |

*\*`VmHWM` is process-lifetime high-water mark in a single benchmark process; values on the final 3 rows carry over from the preceding 50,000-file cold build.*

## 6. Before / After Comparison

- **First-open indexing:** Manual `ontograph index` required → `ontograph serve` auto-starts non-blocking background indexing (`--no-auto-index` opt-out) with 9 canonical lifecycle states and honest unfinished-index responses.
- **Progress & ETA:** Opaque blocking call → machine-readable `LifecycleSnapshot` (`lifecycle_state.json`, `ontograph lifecycle status --json`, compact `"lc"` in MCP `get_index_status`) with qualified ETA.
- **Control:** No pause/resume/cancel → `pause`, `resume`, `cancel` in-process and cross-process via `lifecycle_control.json`, cancelling cleanly before `ready_gen` flips.
- **Live sync:** Opt-in CLI `watch` only → integrated `WorkspaceWatcher` auto-started when `live_sync=True` with `WatcherLock`, debounced batching, `.git/HEAD` reconcile, and `STALE_HANDLE` rotation.

## 7. Security & Compatibility Findings

- `pyproject.toml`, `uv.lock`, `reports/phase03/`, `docs/contracts/phase03*`, and `artifacts/` unchanged vs `main`. Frozen SHA-256 digests verified: `94cc6ef1...`, `b7287896...`, `7a4c266e...`.
- `lifecycle_state.json` and `lifecycle_control.json` are written atomically with `0600` permissions inside the private workspace cache directory; never executes repository code; never deletes existing indexes or user files.
- No persistent daemon / IPC socket introduced; existing `NOT_INDEXED` tests and programmatic `MCPServerConfig` defaults remain backwards-compatible.

## 8. Remaining Limitations & Warnings

1. **50K+ incremental update floor:** `update_1_file_ms` (`6,546.86 ms`) tracks full discovery/stat + reconciliation rather than parsing time on 50K+ files; native OS event watchers (`inotify` / `FSEvents` / `ReadDirectoryChangesW`) are not bundled in zero-dependency mode (polling fallback is used).
2. **Equivalence & mid-build query coverage:** `incremental_equals_full` ran on `100` and `1,000` tiers (not `10K`/`50K`), and `mid_build_query_mean_ms` ran on `1,000` files. `aegis-cloud` and `nexus-commerce` were measured read-only against existing caches (no cold rebuilds or mutations on user data).
3. **`VmHWM` carryover:** Single-process benchmark carried `668.96 MiB` HWM from the 50K build into the final 3 real-repo rows.
4. **Pause/resume granularity & cross-process cancellation:** Cross-process `lifecycle_control.json` is polled at stage/batch boundaries (not asynchronously interrupting an in-flight SQLite statement or OS walk).
5. **Prior warnings remain:** `opencode.json`/`.bak` (`6e2abfc`) untouched; `.venv-ml` lacks `pytest`; manual Phase 5A OpenCode A/B tests and Phase 5B cross-OS/client runtime checks remain pending.

## 9. Git Status (pre-commit snapshot)

- Branch `phase5a` (base `8d1786e`, `main` untouched at `b9109d1`).
- Scoped Phase 5C commit immediately follows (no push, no merge into `main`).

## 10. Acceptance Verdict

**`PASS_WITH_WARNINGS`**

All Phase 5C gates passed: zero new dependencies, zero frozen artifact modifications, `ruff` and strict `mypy` clean (`111` files), `212 passed / 10 skipped` pytest, non-blocking auto-first-index, live sync with handle invalidation, pause/resume/cancel, dead-PID recovery, daemon-free multi-window coordination, incremental == fresh equivalence verified, and full `100`–`50,000` + genuine/large-repo benchmarks captured. Warnings are listed honestly in Section 8.

**STOP — Phase 5C complete. Awaiting explicit owner approval before pushing, merging into `main`, or starting Phase 5D.**
