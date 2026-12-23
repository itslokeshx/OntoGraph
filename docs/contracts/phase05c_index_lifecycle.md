# Phase 5C Implementation Contract — Automatic Indexing, Repository Lifecycle & Live Synchronization

Status: Implemented on branch `phase5a` (after Phase 5B commit `8d1786e`, verdict `PASS_WITH_WARNINGS`; pre-merge into `main`).

## Scope & Preserved Guarantees

1. **Reuse existing indexing engine:** Reuses `sync_workspace()`, `delta.py`, `incremental.py`, SQLite/FTS5, OGCSR v1, CAS, `WriterLock`, reader generation leases, `recover_and_cleanup_orphans()`, `enforce_cache_quotas()`, and `WorkspaceWatcher`. Zero second graph database, zero new dependencies.
2. **Frozen invariants preserved:** 40-slot feature schema, ontology hash, model weights, held-out datasets, and frozen Phase 3 evaluation receipts remain untouched. No repo code execution, no silent index deletion, no push/merge into `main`.

## Shared Daemon vs In-Process Lifecycle Tradeoff (Section G)

**Decision: No persistent background daemon in Phase 5C.**

| Criterion | Shared Persistent Daemon | Per-Process Lifecycle + File Locks (Selected) |
|---|---|---|
| IPC / Auth surface | Unix socket/pipe + peer credential checks + stale socket cleanup | Zero IPC sockets; kernel-enforced `flock` / `msvcrt` |
| Cross-repo isolation | Single process holds handles to multiple repos | Separate IDE processes stay isolated; `WriterLock` coordinates shared cache |
| Lifecycle & upgrades | Orphan daemon risk, version-skew across clients | Dies cleanly when editor exits; stale `lifecycle_state.json` detected via PID liveness |
| Multi-window deduplication | Shared in-memory job table | `WriterLock(blocking=False)` + `WatcherLock` ensure at most 1 writer & 1 watcher per repo |
| Laptop RAM footprint | Always-on resident process even with IDEs closed | Zero idle RAM when IDEs are closed |

## Deliverables

1. **Pipeline Lifecycle Hooks (`src/ontograph/index/pipeline.py`, `src/ontograph/errors.py`):**
   - Adds `IndexCancelledError` and optional `progress_callback`, `cancel_event`, `pause_event` keyword-only arguments on `sync_workspace()`.
   - Emits `DISCOVERING`, `INDEXING` (with discovered/processed/excluded counts periodically during parsing), `FINALIZING`, and `READY` (after atomic `ready_gen` flip).
   - Cancellation/pause stops cleanly before `ready_gen` flips, leaving the previous committed generation intact.
2. **Repository Lifecycle Manager (`src/ontograph/index/lifecycle.py`):**
   - Canonical states: `NOT_INDEXED`, `DISCOVERING`, `INDEXING`, `FINALIZING`, `READY`, `UPDATING`, `STALE`, `PAUSED`, `FAILED`.
   - Machine-readable `LifecycleSnapshot` payload ready for Phase 5D (`state`, `repository`, `workspace_id`, `generation`, `snapshot_id`, `stage`, `files_discovered`, `files_processed`, `files_indexed`, `files_partial`, `files_excluded`, `files_failed`, `elapsed_ms`, `eta_ms`, `eta_qualified`, `freshness`, `dirty_count`, `queue_depth`, `last_error`, `writer_active`, `watcher_active`, `recovery_hint`).
   - ETA stays `None` until `files_processed >= 16` and `elapsed_ms >= 250` (`eta_qualified: true`).
   - Persists private atomic `lifecycle_state.json` (`0600`) and honors `control.json` (`pause`/`resume`/`cancel`) across processes without a daemon. Detects dead owner PIDs cleanly and reports `STALE` / `FAILED` honestly.
   - Resource bounds suited for a 4-core / 16 GB laptop: global concurrency semaphore (`max_concurrent_jobs=1` default), bounded watcher queue (`2048`), debounce/max-wait batching (`200 ms` / `1000 ms`), `max_active_repos=4`, optional `max_cache_bytes`.
3. **Live Synchronization (`src/ontograph/index/watcher.py`):**
   - Reuses `WorkspaceWatcher` polling + bounded queue + overflow reconciliation + `.git/HEAD` branch-switch detection + `WatcherLock`.
   - Propagates `progress_callback`, `cancel_event`, `pause_event` into `flush_pending()`.
4. **Non-Blocking MCP & CLI Integration (`mcp/config.py`, `mcp/lifecycle.py`, `mcp/handlers.py`, `cli.py`):**
   - `MCPServerConfig` adds `auto_index`, `live_sync`, `max_concurrent_index_jobs`, `index_debounce_ms`, `index_max_queue_size` (defaulting `auto_index=False`, `live_sync=False` for backwards-compatible programmatic/test behavior).
   - `ontograph serve` enables `--auto-index` and `--live-sync` by default (opt-outs: `--no-auto-index`, `--no-live-sync`) without blocking MCP initialization; unfinished indexes return honest lifecycle status + recovery hint (never reporting incomplete indexes as ready).
   - `handle_get_index_status()` includes compact `"lc"` telemetry when fitting inside the response budget, preserving all existing fields.
   - Adds `ontograph lifecycle {status,start,pause,resume,cancel}` CLI surface for Phase 5D integration.
5. **Benchmarks & Verification:**
   - Tests incremental/full-build equivalence, single/100/1000-file edits, renames, deletions, manifest/config changes, branch switches, concurrent writes & mid-build queries, crash/cancel recovery, pause/resume, multi-window lock deduplication, and scale measurements across `100`, `1,000`, `10,000`, `50,000` synthetic files plus `aegis-cloud`, `nexus-commerce`, and `OntoGraph`.
   - Report written to `reports/phase05/phase05c_index_lifecycle_acceptance.md`.
