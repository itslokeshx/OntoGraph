"""Opt-in debounced workspace watcher with bounded queues and reconcile fallback."""

from __future__ import annotations

import contextlib
import ctypes
import errno
import os
import select
import struct
import sys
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
    root_str = str(root_resolved)
    cdir_str = str(cdir_resolved)
    cache_in_root = cdir_resolved.is_relative_to(root_resolved)
    root_prefix = root_str if root_str.endswith(os.sep) else root_str + os.sep
    for dirpath, dirnames, _filenames in os.walk(root_resolved, followlinks=False):
        pruned: list[str] = []
        for d in sorted(dirnames):
            cand_str = os.path.join(dirpath, d)
            if cache_in_root and os.path.realpath(cand_str) == cdir_str:
                continue
            if d == ".git":
                git_dir = Path(cand_str)
                head_file = git_dir / "HEAD"
                if head_file.is_file():
                    with contextlib.suppress(OSError):
                        st = os.lstat(head_file)
                        out[".git/HEAD"] = (st.st_size, st.st_mtime_ns)
                for extra_git in ("packed-refs",):
                    ef = git_dir / extra_git
                    if ef.is_file():
                        with contextlib.suppress(OSError):
                            st = os.lstat(ef)
                            out[f".git/{extra_git}"] = (st.st_size, st.st_mtime_ns)
                refs_heads = git_dir / "refs" / "heads"
                if refs_heads.is_dir():
                    for rdp, _rdn, rfns in os.walk(refs_heads, followlinks=False):
                        for rfn in rfns:
                            rfp = os.path.join(rdp, rfn)
                            with contextlib.suppress(OSError):
                                st = os.lstat(rfp)
                                rel_rf = Path(rfp).relative_to(root_resolved).as_posix()
                                out[rel_rf] = (st.st_size, st.st_mtime_ns)
                continue
            if d in policy.excluded_dirs:
                continue
            pruned.append(d)
        dirnames[:] = pruned
        with os.scandir(dirpath) as scan_it:
            for dirent in scan_it:
                if not dirent.is_file(follow_symlinks=False):
                    continue
                if cache_in_root and dirent.path.startswith(cdir_str):
                    continue
                try:
                    st = dirent.stat(follow_symlinks=False)
                except OSError:
                    continue
                if dirent.path.startswith(root_prefix):
                    rel = dirent.path[len(root_prefix) :].replace("\\", "/")
                else:
                    rel = Path(dirent.path).relative_to(root_resolved).as_posix()
                out[rel] = (st.st_size, st.st_mtime_ns)
    return out


class _LinuxInotifyBackend:
    IN_MODIFY = 0x00000002
    IN_CLOSE_WRITE = 0x00000008
    IN_MOVED_FROM = 0x00000040
    IN_MOVED_TO = 0x00000080
    IN_CREATE = 0x00000100
    IN_DELETE = 0x00000200
    IN_DELETE_SELF = 0x00000400
    IN_ISDIR = 0x40000000
    IN_Q_OVERFLOW = 0x00004000
    IN_NONBLOCK = 0x00000800
    IN_CLOEXEC = 0x00080000
    MASK = (
        IN_MODIFY
        | IN_CLOSE_WRITE
        | IN_MOVED_FROM
        | IN_MOVED_TO
        | IN_CREATE
        | IN_DELETE
        | IN_DELETE_SELF
    )
    _HDR = struct.Struct("iIII")

    def __init__(
        self,
        root: Path,
        cache_dir: Path,
        policy: IndexPolicy,
        *,
        max_watches: int = 8192,
    ) -> None:
        if not sys.platform.startswith("linux"):
            raise OSError(errno.ENOTSUP, "inotify supported on Linux only")
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        self._libc = libc
        fd = int(libc.inotify_init1(self.IN_NONBLOCK | self.IN_CLOEXEC))
        if fd < 0:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err))
        self._fd = fd
        self._root = root.resolve()
        self._cache_resolved = cache_dir.resolve()
        self._policy = policy
        self._max_watches = max_watches
        self._wd_to_dir: dict[int, Path] = {}
        try:
            self._add_recursive(self._root)
        except Exception:
            self.close()
            raise

    def _add_dir(self, abs_dir: Path) -> None:
        if len(self._wd_to_dir) >= self._max_watches:
            raise OSError(errno.ENOSPC, "inotify watch cap reached")
        raw = os.fsencode(str(abs_dir))
        wd = int(self._libc.inotify_add_watch(self._fd, raw, self.MASK))
        if wd < 0:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err))
        self._wd_to_dir[wd] = abs_dir

    def _add_recursive(self, base: Path) -> None:
        for dirpath, dirnames, _filenames in os.walk(base, followlinks=False):
            dp = Path(dirpath)
            self._add_dir(dp)
            kept: list[str] = []
            for d in sorted(dirnames):
                cand = dp / d
                if cand.resolve() == self._cache_resolved:
                    continue
                if d == ".git":
                    with contextlib.suppress(OSError):
                        self._add_dir(cand)
                    refs_heads = cand / "refs" / "heads"
                    if refs_heads.is_dir():
                        with contextlib.suppress(OSError):
                            self._add_recursive(refs_heads)
                    continue
                if d in self._policy.excluded_dirs:
                    continue
                kept.append(d)
            dirnames[:] = kept

    def read_events(self, timeout_s: float = 0.0) -> list[WatchEvent]:
        if self._fd < 0:
            return []
        try:
            ready, _, _ = select.select([self._fd], [], [], max(0.0, timeout_s))
        except (OSError, ValueError):
            return []
        if not ready:
            return []
        events: list[WatchEvent] = []
        now_ms = time.monotonic() * 1000.0
        while True:
            try:
                buf = os.read(self._fd, 65536)
            except BlockingIOError:
                break
            except OSError:
                break
            if not buf:
                break
            pos = 0
            blen = len(buf)
            while pos + self._HDR.size <= blen:
                wd, mask, _cookie, name_len = self._HDR.unpack_from(buf, pos)
                pos += self._HDR.size
                raw_name = buf[pos : pos + name_len].rstrip(b"\x00")
                pos += name_len
                if mask & self.IN_Q_OVERFLOW:
                    events.append(WatchEvent("overflow", "", event_ts_ms=now_ms))
                    continue
                base_dir = self._wd_to_dir.get(wd)
                if base_dir is None:
                    continue
                name = os.fsdecode(raw_name) if raw_name else ""
                target = (base_dir / name) if name else base_dir
                try:
                    rel = target.relative_to(self._root).as_posix()
                except ValueError:
                    continue
                if mask & self.IN_ISDIR and (mask & (self.IN_CREATE | self.IN_MOVED_TO)):
                    if target.is_dir() and name not in self._policy.excluded_dirs:
                        with contextlib.suppress(OSError):
                            self._add_recursive(target)
                    continue
                if mask & (self.IN_DELETE | self.IN_DELETE_SELF | self.IN_MOVED_FROM):
                    kind = "delete"
                elif mask & (self.IN_CREATE | self.IN_MOVED_TO):
                    kind = "create"
                else:
                    kind = "modify"
                events.append(WatchEvent(kind, rel, event_ts_ms=now_ms))
        return events

    def close(self) -> None:
        if self._fd >= 0:
            with contextlib.suppress(OSError):
                os.close(self._fd)
            self._fd = -1
        self._wd_to_dir.clear()


class _WatchfilesBackend:
    """Optional cross-OS native watcher via Rust `watchfiles` (FSEvents/RDCW/inotify)."""

    def __init__(self, root: Path, cache_dir: Path, policy: IndexPolicy) -> None:
        import watchfiles

        self._watchfiles = watchfiles
        self._root = root.resolve()
        self._cache_resolved = cache_dir.resolve()
        self._policy = policy
        self._stop_evt = threading.Event()
        self._queue: list[WatchEvent] = []
        self._mu = threading.Lock()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="ontograph-watchfiles"
        )
        self._thread.start()

    def _run(self) -> None:
        wf = self._watchfiles
        chg_create = getattr(wf.Change, "added", None)
        chg_del = getattr(wf.Change, "deleted", None)

        def _filter(_change: Any, raw_path: str) -> bool:
            p = Path(raw_path)
            try:
                rel_parts = p.resolve().relative_to(self._root).parts
            except (OSError, ValueError):
                return False
            if any(part in self._policy.excluded_dirs for part in rel_parts[:-1]):
                return False
            try:
                if p.resolve().is_relative_to(self._cache_resolved):
                    return False
            except OSError:
                return False
            return True

        with contextlib.suppress(Exception):
            for changes in wf.watch(
                self._root,
                watch_filter=_filter,
                stop_event=self._stop_evt,
                debounce=80,
                step=50,
            ):
                now_ms = time.monotonic() * 1000.0
                batch: list[WatchEvent] = []
                for chg, raw_path in changes:
                    try:
                        rel = Path(raw_path).resolve().relative_to(self._root).as_posix()
                    except (OSError, ValueError):
                        continue
                    if chg == chg_create:
                        kind = "create"
                    elif chg == chg_del:
                        kind = "delete"
                    else:
                        kind = "modify"
                    batch.append(WatchEvent(kind, rel, event_ts_ms=now_ms))
                if batch:
                    with self._mu:
                        self._queue.extend(batch)

    def read_events(self, timeout_s: float = 0.0) -> list[WatchEvent]:
        if timeout_s > 0.0:
            self._stop_evt.wait(min(timeout_s, 0.1))
        with self._mu:
            if not self._queue:
                return []
            out = list(self._queue)
            self._queue.clear()
            return out

    def close(self) -> None:
        self._stop_evt.set()
        self._thread.join(timeout=1.5)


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
        self._inotify: _LinuxInotifyBackend | _WatchfilesBackend | None = None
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
        if norm in (".git/HEAD", ".git/packed-refs") or norm.startswith(".git/refs/heads/"):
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
                if (
                    ev.path in (".git/HEAD", ".git/packed-refs")
                    or ev.path.startswith(".git/refs/heads/")
                ):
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
                dirty_paths=paths if (not full_rec and not do_verify and paths) else None,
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

    def start(self, *, prefer_inotify: bool = True, prefer_watchfiles: bool = True) -> None:
        """Start background watcher thread (watchfiles -> Linux inotify -> polling fallback)."""
        self.acquire_lock()
        if prefer_watchfiles:
            try:
                self._inotify = _WatchfilesBackend(self.jail.root, self.cache_dir, self.policy)
                self.backend = "watchfiles"
            except Exception:
                self._inotify = None
                self.backend = "polling"
        if self._inotify is None and prefer_inotify and sys.platform.startswith("linux"):
            try:
                self._inotify = _LinuxInotifyBackend(self.jail.root, self.cache_dir, self.policy)
                self.backend = "inotify"
            except OSError:
                self._inotify = None
                self.backend = "polling"
        if self._inotify is None:
            self._last_stat = _snapshot_disk_stat(self.jail.root, self.cache_dir, self.policy)
        self._stop_evt.clear()

        def _loop() -> None:
            try:
                while not self._stop_evt.is_set():
                    with self._mu:
                        ino = self._inotify
                    if ino is not None:
                        evs = ino.read_events(
                            timeout_s=min(0.2, self.poll_interval_ms / 1000.0)
                        )
                        if evs:
                            self.inject_events(evs)
                    else:
                        self.poll_once()
                    if self.should_flush():
                        with contextlib.suppress(Exception):
                            self.flush_pending()
                    if ino is None:
                        self._stop_evt.wait(self.poll_interval_ms / 1000.0)
            finally:
                with self._mu:
                    ino_f = self._inotify
                    self._inotify = None
                if ino_f is not None:
                    ino_f.close()
                self.release_lock()

        self._thread = threading.Thread(target=_loop, daemon=True, name="ontograph-watcher")
        self._thread.start()

    def stop(self, *, timeout_s: float = 2.0) -> None:
        """Stop watcher thread cleanly and release the workspace watcher lock."""
        self._stop_evt.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout_s)
            self._thread = None
        with self._mu:
            ino = self._inotify
            self._inotify = None
        if ino is not None:
            ino.close()
        self.release_lock()

    @property
    def records(self) -> list[WatchFlushRecord]:
        return list(self._records)

    def __enter__(self) -> WorkspaceWatcher:
        self.acquire_lock()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()
