"""Repository lifecycle manager: auto-first-index, live sync, progress, pause/resume/cancel."""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import sys
import threading
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ontograph.config import IndexPolicy, default_workspace_cache_dir, workspace_id_for
from ontograph.errors import IndexCancelledError, StorageLockError
from ontograph.workspace import WorkspaceJail, ensure_private_dir

if TYPE_CHECKING:
    from ontograph.index.watcher import WorkspaceWatcher


class LifecycleState(StrEnum):
    NOT_INDEXED = "NOT_INDEXED"
    DISCOVERING = "DISCOVERING"
    INDEXING = "INDEXING"
    FINALIZING = "FINALIZING"
    READY = "READY"
    UPDATING = "UPDATING"
    STALE = "STALE"
    PAUSED = "PAUSED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class LifecycleConfig:
    auto_first_index: bool = True
    live_sync: bool = True
    max_concurrent_jobs: int = 1
    debounce_ms: float = 200.0
    max_wait_ms: float = 1000.0
    poll_interval_ms: float = 500.0
    max_queue_size: int = 2048
    max_active_repos: int = 4
    idle_sync_interval_s: float = 30.0
    max_cache_bytes: int | None = None


_GLOBAL_SEM_LOCK = threading.Lock()
_GLOBAL_SEMS: dict[int, threading.BoundedSemaphore] = {}


def _global_index_semaphore(limit: int) -> threading.BoundedSemaphore:
    n = max(1, int(limit))
    with _GLOBAL_SEM_LOCK:
        sem = _GLOBAL_SEMS.get(n)
        if sem is None:
            sem = threading.BoundedSemaphore(n)
            _GLOBAL_SEMS[n] = sem
        return sem


def _now_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        process_query_limited = 0x1000
        still_active = 259
        handle = kernel32.OpenProcess(process_query_limited, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return int(exit_code.value) == still_active
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    raw = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(raw)
        fh.flush()
        os.fsync(fh.fileno())
    with contextlib.suppress(OSError):
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _read_json_safe(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _compute_eta_ms(
    *,
    files_discovered: int,
    files_processed: int,
    elapsed_ms: float,
    state: str,
    files_eligible: int = 0,
    parse_total: int = 0,
    parse_processed: int = 0,
    stage_elapsed_ms: float = 0.0,
) -> tuple[float | None, bool]:
    if state not in ("INDEXING", "UPDATING"):
        return None, False
    if parse_total > 0 and parse_processed >= 16 and stage_elapsed_ms >= 200.0:
        if parse_total <= parse_processed:
            return None, False
        rate = parse_processed / stage_elapsed_ms
        if rate > 0.0:
            return round((parse_total - parse_processed) / rate, 1), True
    total = files_eligible if files_eligible > 0 else files_discovered
    if files_processed < 16 or elapsed_ms < 250.0 or total <= files_processed:
        return None, False
    rate = files_processed / elapsed_ms
    if rate <= 0.0:
        return None, False
    remaining = (total - files_processed) / rate
    return round(remaining, 1), True


def read_control_command(cache_dir: Path) -> str | None:
    data = _read_json_safe(cache_dir / "lifecycle_control.json")
    if data is None:
        return None
    cmd = str(data.get("command", "")).strip().lower()
    return cmd if cmd in ("pause", "resume", "cancel") else None


def write_control_command(cache_dir: Path, command: str) -> dict[str, Any]:
    norm = command.strip().lower()
    if norm not in ("pause", "resume", "cancel"):
        raise ValueError(f"Unsupported lifecycle command: {command!r}")
    ensure_private_dir(cache_dir)
    payload = {"command": norm, "requested_at": _now_iso(), "pid": os.getpid()}
    _atomic_write_json(cache_dir / "lifecycle_control.json", payload)
    return payload


def clear_control_command(cache_dir: Path) -> None:
    with contextlib.suppress(OSError):
        (cache_dir / "lifecycle_control.json").unlink()


class WorkspaceLifecycleManager:
    """In-process, daemon-free lifecycle controller sharing existing locks and snapshots."""

    def __init__(
        self,
        workspace: str | Path,
        *,
        cache_dir: Path | None = None,
        policy: IndexPolicy | None = None,
        config: LifecycleConfig | None = None,
    ) -> None:
        self.jail = WorkspaceJail(workspace)
        self.workspace_id = workspace_id_for(self.jail.root)
        self.cache_dir = cache_dir or default_workspace_cache_dir(self.jail.root)
        self.config = config or LifecycleConfig()
        base_pol = policy or IndexPolicy(cochange_enabled=False)
        if self.config.max_cache_bytes is not None:
            self.policy = replace(base_pol, max_cache_bytes=self.config.max_cache_bytes)
        else:
            self.policy = base_pol

        self._state_path = self.cache_dir / "lifecycle_state.json"
        self._lock = threading.Lock()
        self.initial_done = threading.Event()
        self.initial_done.set()
        self._cancel_evt = threading.Event()
        self._pause_evt = threading.Event()
        self._stop_watch_evt = threading.Event()
        self._index_thread: threading.Thread | None = None
        self._watch_thread: threading.Thread | None = None
        self._watcher: WorkspaceWatcher | None = None
        self._snapshot: dict[str, Any] = self._base_snapshot(LifecycleState.NOT_INDEXED, "idle")

    def _base_snapshot(self, state: LifecycleState, stage: str) -> dict[str, Any]:
        return {
            "schema_version": "ontograph-lifecycle-v1",
            "state": state.value,
            "repository": str(self.jail.root),
            "workspace_id": self.workspace_id,
            "generation": 0,
            "snapshot_id": "",
            "stage": stage,
            "files_discovered": 0,
            "files_eligible": 0,
            "files_processed": 0,
            "files_indexed": 0,
            "files_partial": 0,
            "files_excluded": 0,
            "files_failed": 0,
            "parse_total": 0,
            "parse_processed": 0,
            "progress_pct": 0.0,
            "elapsed_ms": 0.0,
            "stage_elapsed_ms": 0.0,
            "eta_ms": None,
            "eta_qualified": False,
            "freshness": "unknown",
            "dirty_count": 0,
            "queue_depth": 0,
            "last_error": None,
            "writer_active": False,
            "watcher_active": False,
            "owner_pid": os.getpid(),
            "updated_at": _now_iso(),
            "recovery_hint": None,
        }

    def _persist_snapshot(self, snap: dict[str, Any]) -> None:
        with contextlib.suppress(OSError):
            ensure_private_dir(self.cache_dir)
            _atomic_write_json(self._state_path, snap)

    def _update_snapshot(self, **updates: Any) -> dict[str, Any]:
        with self._lock:
            self._snapshot.update(updates)
            self._snapshot["updated_at"] = _now_iso()
            self._snapshot["owner_pid"] = os.getpid()
            eta_ms, eta_ok = _compute_eta_ms(
                files_discovered=int(self._snapshot.get("files_discovered", 0)),
                files_processed=int(self._snapshot.get("files_processed", 0)),
                elapsed_ms=float(self._snapshot.get("elapsed_ms", 0.0)),
                state=str(self._snapshot.get("state", "")),
                files_eligible=int(self._snapshot.get("files_eligible", 0)),
                parse_total=int(self._snapshot.get("parse_total", 0)),
                parse_processed=int(self._snapshot.get("parse_processed", 0)),
                stage_elapsed_ms=float(self._snapshot.get("stage_elapsed_ms", 0.0)),
            )
            self._snapshot["eta_ms"] = eta_ms
            self._snapshot["eta_qualified"] = eta_ok
            st_cur = str(self._snapshot.get("state", ""))
            if st_cur == "READY":
                self._snapshot["progress_pct"] = 100.0
            else:
                elig = int(self._snapshot.get("files_eligible", 0))
                disc = int(self._snapshot.get("files_discovered", 0))
                proc = int(self._snapshot.get("files_processed", 0))
                denom = elig if elig > 0 else disc
                if denom > 0:
                    self._snapshot["progress_pct"] = round(min(99.9, (proc / denom) * 100.0), 1)
                else:
                    self._snapshot["progress_pct"] = 0.0
            snap = dict(self._snapshot)
        self._persist_snapshot(snap)
        return snap

    def _poll_control_file(self) -> None:
        cmd = read_control_command(self.cache_dir)
        if cmd == "pause":
            self._pause_evt.set()
        elif cmd == "resume":
            self._pause_evt.clear()
            clear_control_command(self.cache_dir)
        elif cmd == "cancel":
            self._cancel_evt.set()
            self._pause_evt.clear()

    def _on_progress(self, evt: dict[str, Any]) -> None:
        self._poll_control_file()
        self._update_snapshot(
            state=str(evt.get("state", "INDEXING")),
            stage=str(evt.get("stage", "indexing")),
            files_discovered=int(evt.get("files_discovered", 0)),
            files_eligible=int(evt.get("files_eligible", 0)),
            files_processed=int(evt.get("files_processed", 0)),
            files_indexed=int(evt.get("files_indexed", 0)),
            files_partial=int(evt.get("files_partial", 0)),
            files_excluded=int(evt.get("files_excluded", 0)),
            files_failed=int(evt.get("files_failed", 0)),
            parse_total=int(evt.get("parse_total", 0)),
            parse_processed=int(evt.get("parse_processed", 0)),
            generation=int(evt.get("generation", 0)),
            snapshot_id=str(evt.get("snapshot_id", "")),
            elapsed_ms=float(evt.get("elapsed_ms", 0.0)),
            stage_elapsed_ms=float(evt.get("stage_elapsed_ms", 0.0)),
            writer_active=str(evt.get("state"))
            in ("DISCOVERING", "INDEXING", "FINALIZING", "UPDATING", "PAUSED"),
        )

    def _run_sync_once(self, *, blocking_lock: bool = False) -> bool:
        sem = _global_index_semaphore(self.config.max_concurrent_jobs)
        acquired = False
        try:
            while not acquired:
                if self._cancel_evt.is_set():
                    raise IndexCancelledError("Indexing cancelled while waiting for slot.")
                acquired = sem.acquire(timeout=0.1)
            self._poll_control_file()
            from ontograph.index.pipeline import SyncOptions, sync_workspace

            rep = sync_workspace(
                self.jail.root,
                SyncOptions(
                    policy=self.policy,
                    cache_dir=self.cache_dir,
                    blocking_lock=blocking_lock,
                ),
                progress_callback=self._on_progress,
                cancel_event=self._cancel_evt,
                pause_event=self._pause_evt,
            )
            self._update_snapshot(
                state=LifecycleState.READY.value,
                stage="ready",
                files_discovered=rep.discovered_entries,
                files_processed=rep.indexed_files + rep.partial_files + rep.failed_files,
                files_indexed=rep.indexed_files,
                files_partial=rep.partial_files,
                files_excluded=rep.excluded_entries,
                files_failed=rep.failed_files,
                generation=rep.generation,
                snapshot_id=rep.snapshot_id,
                freshness=rep.freshness,
                dirty_count=rep.dirty_count,
                last_error=None,
                writer_active=False,
                recovery_hint=None,
            )
            return True
        except StorageLockError:
            self._update_snapshot(
                stage="waiting_other_writer",
                writer_active=True,
                recovery_hint="Another OntoGraph process is updating this repository.",
            )
            return False
        except IndexCancelledError as exc:
            from ontograph.api import get_index_status

            st_disk = get_index_status(self.jail.root, cache_dir=self.cache_dir, check_live=False)
            ready = bool(st_disk.get("ready"))
            self._update_snapshot(
                state=LifecycleState.STALE.value if ready else LifecycleState.NOT_INDEXED.value,
                stage="cancelled",
                generation=int(st_disk.get("generation", 0) or 0),
                last_error=str(exc),
                writer_active=False,
                recovery_hint="Run `ontograph lifecycle start` or `ontograph index` to resume.",
            )
            return False
        except Exception as exc:
            self._update_snapshot(
                state=LifecycleState.FAILED.value,
                stage="failed",
                last_error=f"{type(exc).__name__}: {str(exc)[:200]}",
                writer_active=False,
                recovery_hint="Inspect error and rerun `ontograph index <workspace>`.",
            )
            return False
        finally:
            if acquired:
                sem.release()

    def start_background_index(self, *, force_reconcile: bool = False) -> bool:
        """Start non-blocking initial index or background refresh if none is running."""
        with self._lock:
            if not self.initial_done.is_set() or (
                self._index_thread is not None and self._index_thread.is_alive()
            ):
                return False
            self._cancel_evt.clear()
            self._pause_evt.clear()
            clear_control_command(self.cache_dir)
            from ontograph.api import get_index_status

            st_disk = get_index_status(self.jail.root, cache_dir=self.cache_dir, check_live=False)
            init_state = (
                LifecycleState.UPDATING
                if st_disk.get("ready")
                else LifecycleState.DISCOVERING
            )
            if not force_reconcile and st_disk.get("ready") and st_disk.get("dirty_count", 0) == 0:
                self._snapshot.update(
                    {
                        "state": LifecycleState.READY.value,
                        "stage": "ready",
                        "generation": int(st_disk.get("generation", 0) or 0),
                        "freshness": str(st_disk.get("freshness", "verified")),
                    }
                )
                return False
            self._snapshot.update(
                {
                    "state": init_state.value,
                    "stage": "starting",
                    "generation": int(st_disk.get("generation", 0) or 0),
                    "last_error": None,
                    "writer_active": True,
                }
            )
            self.initial_done.clear()
            snap_copy = dict(self._snapshot)

        self._persist_snapshot(snap_copy)

        def _worker() -> None:
            try:
                self._run_sync_once(blocking_lock=False)
            finally:
                self.initial_done.set()
            if self.config.live_sync and not self._cancel_evt.is_set():
                self.start_live_watcher()

        self._index_thread = threading.Thread(
            target=_worker,
            daemon=True,
            name=f"ontograph-idx-{self.workspace_id[:8]}",
        )
        self._index_thread.start()
        return True

    def start_live_watcher(self) -> bool:
        """Start non-blocking debounced live watcher thread holding `WatcherLock`."""
        with self._lock:
            if self._watch_thread is not None and self._watch_thread.is_alive():
                return False
            self._stop_watch_evt.clear()
            from ontograph.index.watcher import WorkspaceWatcher

            watcher = WorkspaceWatcher(
                self.jail.root,
                policy=self.policy,
                cache_dir=self.cache_dir,
                debounce_ms=self.config.debounce_ms,
                max_wait_ms=self.config.max_wait_ms,
                poll_interval_ms=self.config.poll_interval_ms,
                max_queue_size=self.config.max_queue_size,
            )
            try:
                watcher.acquire_lock()
            except StorageLockError:
                return False
            watcher._last_stat = {}
            watcher.poll_once()
            self._watcher = watcher
            self._snapshot["watcher_active"] = True

        def _watch_loop() -> None:
            last_idle_check = time.monotonic()
            try:
                while not self._stop_watch_evt.is_set():
                    self._poll_control_file()
                    if self._cancel_evt.is_set():
                        break
                    if self._pause_evt.is_set():
                        self._update_snapshot(state=LifecycleState.PAUSED.value, stage="paused")
                        self._stop_watch_evt.wait(0.1)
                        continue
                    evs = watcher.poll_once()
                    if evs:
                        with watcher._mu:
                            q_depth = len(watcher._pending_paths)
                        self._update_snapshot(
                            state=LifecycleState.UPDATING.value,
                            stage="debouncing_changes",
                            queue_depth=q_depth,
                            dirty_count=max(
                                int(self._snapshot.get("dirty_count", 0)),
                                q_depth,
                            ),
                        )
                    if watcher.should_flush():
                        with contextlib.suppress(Exception):
                            watcher.flush_pending(
                                progress_callback=self._on_progress,
                                cancel_event=self._cancel_evt,
                                pause_event=self._pause_evt,
                            )
                        with watcher._mu:
                            q_depth = len(watcher._pending_paths)
                        self._update_snapshot(queue_depth=q_depth)
                    elif (time.monotonic() - last_idle_check) >= self.config.idle_sync_interval_s:
                        last_idle_check = time.monotonic()
                        from ontograph.api import get_index_status

                        st_disk = get_index_status(
                            self.jail.root, cache_dir=self.cache_dir, check_live=False
                        )
                        if st_disk.get("ready") and int(st_disk.get("dirty_count", 0) or 0) > 0:
                            self._run_sync_once(blocking_lock=False)
                    self._stop_watch_evt.wait(self.config.poll_interval_ms / 1000.0)
            finally:
                watcher.release_lock()
                with self._lock:
                    self._snapshot["watcher_active"] = False
                    self._watcher = None

        self._watch_thread = threading.Thread(
            target=_watch_loop,
            daemon=True,
            name=f"ontograph-watch-{self.workspace_id[:8]}",
        )
        self._watch_thread.start()
        return True

    def ensure_started(self, *, force_reconcile: bool = False) -> None:
        from ontograph.api import get_index_status

        st_disk = get_index_status(self.jail.root, cache_dir=self.cache_dir, check_live=False)
        if not st_disk.get("ready"):
            if self.config.auto_first_index:
                self.start_background_index(force_reconcile=True)
            return
        if force_reconcile or int(st_disk.get("dirty_count", 0) or 0) > 0:
            self.start_background_index(force_reconcile=True)
            return
        if self.config.live_sync:
            self.start_live_watcher()

    def pause(self) -> dict[str, Any]:
        self._pause_evt.set()
        write_control_command(self.cache_dir, "pause")
        return self._update_snapshot(state=LifecycleState.PAUSED.value, stage="paused")

    def resume(self) -> dict[str, Any]:
        self._pause_evt.clear()
        clear_control_command(self.cache_dir)
        from ontograph.api import get_index_status

        st_disk = get_index_status(self.jail.root, cache_dir=self.cache_dir, check_live=False)
        nxt = LifecycleState.READY if st_disk.get("ready") else LifecycleState.INDEXING
        return self._update_snapshot(state=nxt.value, stage="resumed")

    def cancel(self, *, timeout_s: float = 5.0) -> dict[str, Any]:
        self._cancel_evt.set()
        self._pause_evt.clear()
        self._stop_watch_evt.set()
        write_control_command(self.cache_dir, "cancel")
        t_idx = self._index_thread
        if t_idx is not None and t_idx is not threading.current_thread():
            t_idx.join(timeout=timeout_s)
        t_w = self._watch_thread
        if t_w is not None and t_w is not threading.current_thread():
            t_w.join(timeout=timeout_s)
        clear_control_command(self.cache_dir)
        return self.status()

    def has_generation(self) -> bool:
        with self._lock:
            return bool(self._snapshot.get("generation"))

    def progress(self) -> dict[str, Any]:
        with self._lock:
            return compact_lifecycle_summary(self._snapshot)

    def status(self) -> dict[str, Any]:
        """Return honest combined lifecycle status without blocking or mutating disk."""
        from ontograph.api import get_index_status

        st_disk = get_index_status(self.jail.root, cache_dir=self.cache_dir, check_live=False)
        ready = bool(st_disk.get("ready"))
        disk_gen = int(st_disk.get("generation", 0) or 0)
        disk_fresh = str(st_disk.get("freshness", "unknown"))
        dirty_n = int(st_disk.get("dirty_count", 0) or 0)

        with self._lock:
            mem = dict(self._snapshot)
            idx_alive = self._index_thread is not None and self._index_thread.is_alive()
            watch_alive = self._watch_thread is not None and self._watch_thread.is_alive()

        if idx_alive or mem.get("state") == LifecycleState.PAUSED.value:
            out = mem
            out["watcher_active"] = watch_alive
            if ready and out["generation"] == 0:
                out["generation"] = disk_gen
            out["dirty_count"] = max(int(out.get("dirty_count", 0)), dirty_n)
            return out

        persisted = _read_json_safe(self._state_path)
        if persisted is not None:
            p_pid = int(persisted.get("owner_pid", 0) or 0)
            p_state = str(persisted.get("state", ""))
            if p_state in ("DISCOVERING", "INDEXING", "FINALIZING", "UPDATING", "PAUSED"):
                if _pid_alive(p_pid):
                    return persisted
                persisted["state"] = (
                    LifecycleState.STALE.value if ready else LifecycleState.FAILED.value
                )
                persisted["stage"] = "interrupted_owner_exited"
                persisted["writer_active"] = False
                persisted["watcher_active"] = False
                persisted["recovery_hint"] = (
                    "Previous indexer process exited before completion; "
                    "run `ontograph index <workspace>` or restart MCP server."
                )
                return persisted

        if not ready:
            mem["state"] = (
                LifecycleState.FAILED.value
                if mem.get("state") == LifecycleState.FAILED.value
                else LifecycleState.NOT_INDEXED.value
            )
            mem["stage"] = mem["stage"] if mem["state"] == "FAILED" else "not_indexed"
            mem["recovery_hint"] = mem.get("recovery_hint") or (
                f"Run `ontograph index {self.jail.root}` to build the initial index."
            )
            mem["writer_active"] = False
            mem["watcher_active"] = watch_alive
            return mem

        derived = (
            LifecycleState.STALE
            if (dirty_n > 0 or disk_fresh == "pending")
            else LifecycleState.READY
        )
        mem.update(
            {
                "state": derived.value,
                "stage": "dirty_pending_sync" if derived == LifecycleState.STALE else "ready",
                "generation": disk_gen,
                "snapshot_id": str(st_disk.get("manifest_hash", ""))[:12],
                "files_indexed": int(st_disk.get("searchable_count", 0) or 0),
                "files_partial": int(st_disk.get("partial_count", 0) or 0),
                "freshness": disk_fresh,
                "dirty_count": dirty_n,
                "writer_active": False,
                "watcher_active": watch_alive,
                "recovery_hint": (
                    "Run `ontograph index` or wait for live sync."
                    if derived == LifecycleState.STALE
                    else None
                ),
            }
        )
        return mem

    def close(self, *, timeout_s: float = 2.0) -> None:
        self._stop_watch_evt.set()
        self._cancel_evt.set()
        self._pause_evt.clear()
        if self._watch_thread is not None and self._watch_thread is not threading.current_thread():
            self._watch_thread.join(timeout=timeout_s)
            self._watch_thread = None
        if self._index_thread is not None and self._index_thread is not threading.current_thread():
            self._index_thread.join(timeout=timeout_s)
            self._index_thread = None
        if self._watcher is not None:
            with contextlib.suppress(Exception):
                self._watcher.release_lock()
            self._watcher = None


def compact_lifecycle_summary(status: dict[str, Any]) -> dict[str, Any]:
    """Return compact Phase 5D-compatible lifecycle block for MCP envelopes."""
    out: dict[str, Any] = {
        "st": str(status.get("state", "UNKNOWN")),
        "stg": str(status.get("stage", "")),
        "disc": int(status.get("files_discovered", 0)),
        "elig": int(status.get("files_eligible", 0)),
        "proc": int(status.get("files_processed", 0)),
        "idx": int(status.get("files_indexed", 0)),
        "part": int(status.get("files_partial", 0)),
        "excl": int(status.get("files_excluded", 0)),
        "fail": int(status.get("files_failed", 0)),
        "pct": float(status.get("progress_pct", 0.0)),
        "ms": round(float(status.get("elapsed_ms", 0.0)), 1),
        "q": int(status.get("queue_depth", 0)),
        "w": bool(status.get("writer_active", False)),
        "live": bool(status.get("watcher_active", False)),
    }
    if status.get("eta_qualified") and status.get("eta_ms") is not None:
        out["eta_ms"] = status["eta_ms"]
        out["eta_q"] = True
    if status.get("last_error"):
        out["err"] = "index job interrupted or failed; check local diagnostics"
    return out


def format_progress_update(summary: dict[str, Any]) -> tuple[float, float | None, str]:
    """Convert a lifecycle snapshot or compact summary into (progress, total, message)."""
    state = str(summary.get("st") or summary.get("state") or "UNKNOWN")
    stage = str(summary.get("stg") or summary.get("stage") or "")
    disc = max(0, int(summary.get("disc", summary.get("files_discovered", 0)) or 0))
    elig = max(0, int(summary.get("elig", summary.get("files_eligible", 0)) or 0))
    proc = max(0, int(summary.get("proc", summary.get("files_processed", 0)) or 0))
    idx = max(0, int(summary.get("idx", summary.get("files_indexed", 0)) or 0))
    eta_ms = summary.get("eta_ms")
    eta_ok = bool(summary.get("eta_q", summary.get("eta_qualified", False)))
    denom = elig if elig > 0 else disc
    if state == "READY":
        total_n = float(denom if denom > 0 else max(idx, 1))
        count_n = denom if denom > 0 else idx
        msg = f"READY 100% ({count_n} indexed)" if count_n > 0 else "READY 100%"
        return total_n, total_n, msg
    if denom > 0:
        cur = float(min(proc, denom))
        total: float | None = float(denom)
        pct = min(99.9, (cur / denom) * 100.0)
        msg = f"{state} {pct:.1f}% ({proc}/{denom})"
    else:
        cur = float(proc)
        total = None
        msg = f"{state} {stage}".strip() if stage else state
    if eta_ok and isinstance(eta_ms, (int, float)) and eta_ms > 0:
        msg = f"{msg} (eta {eta_ms / 1000.0:.1f}s)"
    elif stage and denom > 0 and stage.lower() not in state.lower():
        msg = f"{msg} ({stage})"
    return cur, total, msg


__all__ = [
    "LifecycleConfig",
    "LifecycleState",
    "WorkspaceLifecycleManager",
    "clear_control_command",
    "compact_lifecycle_summary",
    "format_progress_update",
    "read_control_command",
    "write_control_command",
]
