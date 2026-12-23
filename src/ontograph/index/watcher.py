"""Opt-in debounced workspace watcher with bounded queues and reconcile fallback."""

from __future__ import annotations

import contextlib
import os
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ontograph.api import mark_workspace_dirty
from ontograph.config import IndexPolicy, default_workspace_cache_dir
from ontograph.errors import StorageLockError
from ontograph.index.pipeline import SyncOptions, SyncReport, sync_workspace
from ontograph.snapshots import _lock_fd, _unlock_fd
from ontograph.workspace import WorkspaceJail, ensure_private_dir


@dataclass(frozen=True)
class WatchEvent:
    """Normalized filesystem event emitted by polling, native watcher, or test harness."""

    kind: str  # "create" | "modify" | "delete" | "move" | "overflow" | "dropped"
    path: str
    event_ts_ms: float = field(default_factory=lambda: time.monotonic() * 1000.0)
    write_ts_ms: float | None = None
    dest_path: str | None = None


@dataclass(frozen=True)
class WatchFlushRecord:
    """Timing and convergence receipt for a single debounced watcher flush."""

    backend: str
    events_received: int
    events_dropped: int
    overflow_reconciled: bool
    verify_hashes: bool
    paths_touched: tuple[str, ...]
    earliest_write_ts_ms: float | None
    earliest_event_ts_ms: float
    schedule_ts_ms: float
    commit_ts_ms: float
    sync_wall_ms: float
    generation: int
    snapshot_id: str
    noop: bool
    freshness: str


class WatcherLock:
    """Single-watcher-per-workspace lock preventing duplicate watcher processes/threads."""

    def __init__(self, cache_dir: Path) -> None:
        ensure_private_dir(cache_dir)
        self.lock_path = cache_dir / "watcher.lock"
        self._fh: Any = None

    def acquire(self) -> None:
        self._fh = self.lock_path.open("a+b")
        with contextlib.suppress(OSError):
            os.chmod(self.lock_path, 0o600)
        try:
            _lock_fd(self._fh.fileno(), exclusive=True, blocking=False)
        except OSError as exc:
            self._fh.close()
            self._fh = None
            raise StorageLockError(
                f"Another watcher already owns workspace lock {self.lock_path}: {exc}"
            ) from exc

    def release(self) -> None:
        if self._fh is not None:
            with contextlib.suppress(OSError):
                _unlock_fd(self._fh.fileno())
            self._fh.close()
            self._fh = None


def _snapshot_disk_stat(
    root: Path, cache_dir: Path, policy: IndexPolicy
) -> dict[str, tuple[int, int]]:
    """Lightweight stat snapshot for polling fallback (excludes cache_dir and .git internals)."""
    out: dict[str, tuple[int, int]] = {}
    cdir_resolved = cache_dir.resolve()
    root_resolved = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root_resolved, followlinks=False):
        dp = Path(dirpath)
        pruned: list[str] = []
        for d in sorted(dirnames):
            cand = dp / d
            if cand.resolve() == cdir_resolved:
                continue
            if d == ".git":
                head_file = cand / "HEAD"
                if head_file.is_file():
                    with contextlib.suppress(OSError):
                        st = os.lstat(head_file)
                        out[".git/HEAD"] = (st.st_size, st.st_mtime_ns)
                continue
            if d in policy.excluded_dirs:
                continue
            pruned.append(d)
        dirnames[:] = pruned
        for fn in sorted(filenames):
            fp = dp / fn
            try:
                if fp.resolve().is_relative_to(cdir_resolved):
                    continue
            except OSError:
                continue
            try:
                st = os.lstat(fp)
            except OSError:
                continue
            rel = fp.relative_to(root_resolved).as_posix()
            out[rel] = (st.st_size, st.st_mtime_ns)
    return out


class WorkspaceWatcher:
    """Debounced, bounded-queue watcher with scan fallback and explicit reconciliation."""

    def __init__(
        self,
        workspace: str | Path,
        *,
        policy: IndexPolicy | None = None,
        cache_dir: Path | None = None,
        base_commit: str | None = None,
        debounce_ms: float = 120.0,
        max_wait_ms: float = 800.0,
        poll_interval_ms: float = 200.0,
        max_queue_size: int = 2048,
        verify_interval_flushes: int = 0,
    ) -> None:
        self.jail = WorkspaceJail(workspace)
        self.policy = policy or IndexPolicy()
        self.cache_dir = ensure_private_dir(
            cache_dir or default_workspace_cache_dir(self.jail.root)
        )
        self.base_commit = base_commit
        self.debounce_ms = max(0.0, debounce_ms)
        self.max_wait_ms = max(0.0, max_wait_ms)
        self.poll_interval_ms = max(10.0, poll_interval_ms)
        self.max_queue_size = max(1, max_queue_size)
        self.verify_interval_flushes = max(0, verify_interval_flushes)
        self.backend = "polling"
        self._lock = WatcherLock(self.cache_dir)
        self._mu = threading.Lock()
        self._pending_paths: set[str] = set()
        self._pending_events = 0
        self._dropped_events = 0
        self._needs_full_reconcile = False
        self._first_event_ts_ms: float | None = None
        self._last_event_ts_ms: float | None = None
        self._earliest_write_ts_ms: float | None = None
        self._flush_count = 0
        self._records: list[WatchFlushRecord] = []
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._acquired = False
        self._last_stat: dict[str, tuple[int, int]] = {}
        self._cache_resolved = self.cache_dir.resolve()

    def _is_excluded_rel(self, rel_path: str) -> bool:
        norm = rel_path.replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        norm = norm.lstrip("/")
        if not norm:
            return True
        if norm == ".git/HEAD":
            return False
        if norm.startswith(".git/"):
            return True
        try:
            abs_p = (self.jail.root / norm).resolve()
            if abs_p.is_relative_to(self._cache_resolved):
                return True
        except OSError:
            pass
        parts = norm.split("/")
        return any(part in self.policy.excluded_dirs for part in parts[:-1])

    def acquire_lock(self) -> None:
        if not self._acquired:
            self._lock.acquire()
            self._acquired = True

    def release_lock(self) -> None:
        if self._acquired:
            self._lock.release()
            self._acquired = False

    def inject_overflow(self, *, event_ts_ms: float | None = None) -> None:
        """Record a queue overflow requiring full inventory reconciliation."""
        ts = event_ts_ms if event_ts_ms is not None else time.monotonic() * 1000.0
        with self._mu:
            self._needs_full_reconcile = True
            self._dropped_events += 1
            if self._first_event_ts_ms is None or ts < self._first_event_ts_ms:
                self._first_event_ts_ms = ts
            self._last_event_ts_ms = ts
        mark_workspace_dirty(
            self.jail.root,
            cache_dir=self.cache_dir,
            dirty_delta=1,
            freshness="unknown",
            reason="watcher_overflow",
        )

    def inject_dropped_event(self, *, event_ts_ms: float | None = None) -> None:
        """Record a dropped watcher event requiring reconciliation from disk."""
        ts = event_ts_ms if event_ts_ms is not None else time.monotonic() * 1000.0
        with self._mu:
            self._needs_full_reconcile = True
            self._dropped_events += 1
            if self._first_event_ts_ms is None or ts < self._first_event_ts_ms:
                self._first_event_ts_ms = ts
            self._last_event_ts_ms = ts
        mark_workspace_dirty(
            self.jail.root,
            cache_dir=self.cache_dir,
            dirty_delta=1,
            freshness="pending",
            reason="watcher_event_dropped",
        )

    def inject_events(self, events: Sequence[WatchEvent]) -> int:
        """Enqueue filesystem events idempotently within bounded queue capacity."""
        accepted = 0
        overflow_hit = False
        dirty_bump = 0
        with self._mu:
            for ev in events:
                if ev.kind in ("overflow", "dropped"):
                    self._needs_full_reconcile = True
                    self._dropped_events += 1
                    overflow_hit = True
                    dirty_bump += 1
                    continue
                if self._is_excluded_rel(ev.path) and (
                    ev.dest_path is None or self._is_excluded_rel(ev.dest_path)
                ):
                    continue
                if ev.path == ".git/HEAD":
                    self._needs_full_reconcile = True
                if len(self._pending_paths) >= self.max_queue_size:
                    self._needs_full_reconcile = True
                    self._dropped_events += 1
                    overflow_hit = True
                    dirty_bump += 1
                    continue
                if not self._is_excluded_rel(ev.path):
                    self._pending_paths.add(ev.path)
                if ev.dest_path and not self._is_excluded_rel(ev.dest_path):
                    self._pending_paths.add(ev.dest_path)
                self._pending_events += 1
                accepted += 1
                dirty_bump += 1
                if self._first_event_ts_ms is None or ev.event_ts_ms < self._first_event_ts_ms:
                    self._first_event_ts_ms = ev.event_ts_ms
                if self._last_event_ts_ms is None or ev.event_ts_ms > self._last_event_ts_ms:
                    self._last_event_ts_ms = ev.event_ts_ms
                if ev.write_ts_ms is not None and (
                    self._earliest_write_ts_ms is None
                    or ev.write_ts_ms < self._earliest_write_ts_ms
                ):
                    self._earliest_write_ts_ms = ev.write_ts_ms

        if dirty_bump > 0:
            mark_workspace_dirty(
                self.jail.root,
                cache_dir=self.cache_dir,
                dirty_delta=dirty_bump,
                freshness="unknown" if overflow_hit else "pending",
                reason="watcher_overflow" if overflow_hit else None,
            )
        return accepted

    def should_flush(self, *, now_ms: float | None = None) -> bool:
        """True once debounce quiet window elapsed OR max_wait_ms ceiling reached."""
        now = now_ms if now_ms is not None else time.monotonic() * 1000.0
        with self._mu:
            if not self._pending_paths and not self._needs_full_reconcile:
                return False
            first_ts = self._first_event_ts_ms or now
            last_ts = self._last_event_ts_ms or now
            if (now - first_ts) >= self.max_wait_ms:
                return True
            return (now - last_ts) >= self.debounce_ms

    def flush_pending(
        self,
        *,
        force_verify_hashes: bool = False,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
    ) -> tuple[SyncReport | None, WatchFlushRecord | None]:
        """Synchronize accumulated dirty paths (or full reconcile on overflow/dropped/verify)."""
        with self._mu:
            if not self._pending_paths and not self._needs_full_reconcile:
                return None, None
            paths = tuple(sorted(self._pending_paths))
            ev_count = self._pending_events
            drop_count = self._dropped_events
            full_rec = self._needs_full_reconcile
            earliest_ev = self._first_event_ts_ms or (time.monotonic() * 1000.0)
            earliest_wr = self._earliest_write_ts_ms
            self._pending_paths.clear()
            self._pending_events = 0
            self._dropped_events = 0
            self._needs_full_reconcile = False
            self._first_event_ts_ms = None
            self._last_event_ts_ms = None
            self._earliest_write_ts_ms = None

        self._flush_count += 1
        do_verify = bool(
            force_verify_hashes
            or full_rec
            or (
                self.verify_interval_flushes > 0
                and self._flush_count % self.verify_interval_flushes == 0
            )
        )
        sched_ms = time.monotonic() * 1000.0
        report = sync_workspace(
            self.jail.root,
            SyncOptions(
                policy=self.policy,
                cache_dir=self.cache_dir,
                base_commit=self.base_commit,
                verify_hashes=do_verify,
            ),
            progress_callback=progress_callback,
            cancel_event=cancel_event,
            pause_event=pause_event,
        )
        commit_ms = time.monotonic() * 1000.0
        rec = WatchFlushRecord(
            backend=self.backend,
            events_received=ev_count,
            events_dropped=drop_count,
            overflow_reconciled=full_rec,
            verify_hashes=do_verify,
            paths_touched=paths,
            earliest_write_ts_ms=earliest_wr,
            earliest_event_ts_ms=earliest_ev,
            schedule_ts_ms=sched_ms,
            commit_ts_ms=commit_ms,
            sync_wall_ms=round(commit_ms - sched_ms, 3),
            generation=report.generation,
            snapshot_id=report.snapshot_id,
            noop=report.noop,
            freshness=report.freshness,
        )
        self._records.append(rec)
        return report, rec

    def poll_once(self) -> list[WatchEvent]:
        """Diff live filesystem stat snapshot against last seen map (scan fallback)."""
        cur = _snapshot_disk_stat(self.jail.root, self.cache_dir, self.policy)
        events: list[WatchEvent] = []
        now_ms = time.monotonic() * 1000.0
        if not self._last_stat:
            self._last_stat = cur
            return events
        for p, meta in cur.items():
            prev = self._last_stat.get(p)
            if prev is None:
                events.append(WatchEvent("create", p, event_ts_ms=now_ms))
            elif prev != meta:
                events.append(WatchEvent("modify", p, event_ts_ms=now_ms))
        for p in self._last_stat:
            if p not in cur:
                events.append(WatchEvent("delete", p, event_ts_ms=now_ms))
        self._last_stat = cur
        if events:
            self.inject_events(events)
        return events

    def run_cycles(
        self,
        *,
        max_cycles: int = 1,
        verify_on_startup: bool = True,
    ) -> list[WatchFlushRecord]:
        """Run bounded watch cycles (startup reconcile + polling loop)."""
        self.acquire_lock()
        try:
            if verify_on_startup:
                self._needs_full_reconcile = True
                self.flush_pending(force_verify_hashes=True)
            self._last_stat = _snapshot_disk_stat(self.jail.root, self.cache_dir, self.policy)
            for _ in range(max_cycles):
                if self._stop_evt.is_set():
                    break
                self.poll_once()
                if self.should_flush():
                    self.flush_pending()
                if max_cycles > 1:
                    self._stop_evt.wait(self.poll_interval_ms / 1000.0)
            if self._pending_paths or self._needs_full_reconcile:
                self.flush_pending()
            return list(self._records)
        finally:
            self.release_lock()

    def start(self) -> None:
        """Start background polling watcher thread holding the single-workspace lock."""
        self.acquire_lock()
        self._last_stat = _snapshot_disk_stat(self.jail.root, self.cache_dir, self.policy)
        self._stop_evt.clear()

        def _loop() -> None:
            try:
                while not self._stop_evt.is_set():
                    self.poll_once()
                    if self.should_flush():
                        with contextlib.suppress(Exception):
                            self.flush_pending()
                    self._stop_evt.wait(self.poll_interval_ms / 1000.0)
            finally:
                self.release_lock()

        self._thread = threading.Thread(target=_loop, daemon=True, name="ontograph-watcher")
        self._thread.start()

    def stop(self, *, timeout_s: float = 2.0) -> None:
        """Stop watcher thread cleanly and release the workspace watcher lock."""
        self._stop_evt.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout_s)
            self._thread = None
        self.release_lock()

    @property
    def records(self) -> list[WatchFlushRecord]:
        return list(self._records)

    def __enter__(self) -> WorkspaceWatcher:
        self.acquire_lock()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()
