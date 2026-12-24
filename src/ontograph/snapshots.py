"""Single-writer locking, reader generation leases, crash recovery, and SnapshotHandle."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sqlite3
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ontograph.config import default_workspace_cache_dir
from ontograph.errors import (
    SnapshotCorruptError,
    SnapshotNotFoundError,
    SourceDriftError,
    StorageLockError,
)
from ontograph.graph.models import SourceSlice
from ontograph.graph.reader import GraphReader
from ontograph.graph.validation import validate_graph_directory
from ontograph.index.hashing import sha256_bytes
from ontograph.storage.database import open_database
from ontograph.storage.source_store import SourceStore, slice_by_lines
from ontograph.workspace import WorkspaceJail, ensure_private_dir

if sys.platform == "win32":
    import errno
    import msvcrt
    import time

    def _lock_fd(fd: int, *, exclusive: bool, blocking: bool) -> None:
        del exclusive  # msvcrt provides exclusive byte-range locks; leases use per-reader files.
        os.lseek(fd, 0, os.SEEK_SET)
        if blocking:
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    return
                except OSError as exc:
                    if exc.errno in (errno.EACCES, errno.EDEADLK):
                        time.sleep(0.01)
                        continue
                    raise
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def _unlock_fd(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock_fd(fd: int, *, exclusive: bool, blocking: bool) -> None:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        if not blocking:
            mode |= fcntl.LOCK_NB
        fcntl.flock(fd, mode)

    def _unlock_fd(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


class WriterLock:
    """Exclusive workspace-specific writer lock (POSIX flock / Windows msvcrt)."""

    def __init__(self, cache_dir: Path, *, blocking: bool = True) -> None:
        ensure_private_dir(cache_dir)
        self.lock_path = cache_dir / "writer.lock"
        self.blocking = blocking
        self._fh: Any = None

    def __enter__(self) -> WriterLock:
        self._fh = self.lock_path.open("a+b")
        with contextlib.suppress(OSError):
            os.chmod(self.lock_path, 0o600)
        try:
            _lock_fd(self._fh.fileno(), exclusive=True, blocking=self.blocking)
        except OSError as exc:
            self._fh.close()
            self._fh = None
            raise StorageLockError(
                f"Could not acquire writer lock {self.lock_path}: {exc}"
            ) from exc
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._fh is not None:
            with contextlib.suppress(OSError):
                _unlock_fd(self._fh.fileno())
            self._fh.close()
            self._fh = None


def _lease_dir(cache_dir: Path) -> Path:
    return ensure_private_dir(cache_dir / "leases")


def _acquire_generation_lease(cache_dir: Path, generation: int) -> tuple[Path, Any]:
    """Acquire a reader lease on generation N so cleanup never deletes mapped files."""
    ldir = _lease_dir(cache_dir)
    lpath = ldir / f"gen_{generation}.{os.getpid()}.{uuid.uuid4().hex[:8]}.lease"
    fh = lpath.open("w+b")
    with contextlib.suppress(OSError):
        os.chmod(lpath, 0o600)
    _lock_fd(fh.fileno(), exclusive=False, blocking=True)
    return lpath, fh


def _release_generation_lease(lpath: Path, fh: Any) -> None:
    if fh is not None:
        with contextlib.suppress(OSError):
            _unlock_fd(fh.fileno())
        fh.close()
    with contextlib.suppress(OSError):
        lpath.unlink()


def has_active_leases(cache_dir: Path, generation: int) -> bool:
    """Return True if any live process holds a reader lease for `generation`."""
    ldir = cache_dir / "leases"
    if not ldir.is_dir():
        return False
    prefix = f"gen_{generation}."
    for lpath in ldir.iterdir():
        if not lpath.name.startswith(prefix) or not lpath.name.endswith(".lease"):
            continue
        try:
            with lpath.open("r+b") as fh:
                try:
                    _lock_fd(fh.fileno(), exclusive=True, blocking=False)
                except OSError:
                    return True
                else:
                    _unlock_fd(fh.fileno())
            # No live reader owns this stale lease file; safe to clean it up
            with contextlib.suppress(OSError):
                lpath.unlink()
        except OSError:
            continue
    return False


def recover_and_cleanup_orphans(cache_dir: Path, conn: sqlite3.Connection) -> list[str]:
    """Validate active ready_gen (rolling back if corrupt) before pruning unleased generations."""
    actions: list[str] = []
    if not cache_dir.is_dir():
        return actions

    row = conn.execute("SELECT ready_gen FROM workspaces LIMIT 1").fetchone()
    ready_gen = int(row[0]) if row else 0

    # 1. Verify active ready_gen FIRST so a healthy fallback isn't pruned prematurely
    if ready_gen > 0:
        active_dir = cache_dir / f"graph_gen_{ready_gen}"
        try:
            validate_graph_directory(active_dir)
        except Exception:
            rows = conn.execute(
                "SELECT gen, graph_dir FROM generations WHERE state = 'READY' AND gen < ? "
                "ORDER BY gen DESC",
                (ready_gen,),
            ).fetchall()
            restored = False
            for prev_gen, gdir_str in rows:
                if not gdir_str:
                    continue
                gdir = Path(gdir_str)
                try:
                    validate_graph_directory(gdir)
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("UPDATE workspaces SET ready_gen = ?", (int(prev_gen),))
                    conn.execute(
                        "UPDATE generations SET state = 'CORRUPT' WHERE gen = ?", (ready_gen,)
                    )
                    conn.execute("COMMIT")
                    actions.append(f"rolled_back_corrupt_gen:{ready_gen}->gen:{prev_gen}")
                    ready_gen = int(prev_gen)
                    restored = True
                    break
                except Exception:
                    with contextlib.suppress(sqlite3.Error):
                        conn.execute("ROLLBACK")
                    continue
            if not restored:
                actions.append(f"corrupt_active_gen:{ready_gen}")

    # 2. Clean up incomplete temp dirs and unleased non-active graph generations
    kept_gens: set[int] = {ready_gen} if ready_gen > 0 else set()
    kept_payload_dirs: set[Path] = set()

    for item in sorted(cache_dir.iterdir()):
        if item.name.startswith(".tmp_graph_gen_") and item.is_dir():
            shutil.rmtree(item, ignore_errors=True)
            actions.append(f"removed_temp:{item.name}")
            continue

        if item.name.startswith("graph_gen_") and item.is_dir():
            try:
                gen = int(item.name.removeprefix("graph_gen_"))
            except ValueError:
                continue
            if gen == ready_gen or has_active_leases(cache_dir, gen):
                kept_gens.add(gen)
                mpath = item / "manifest.json"
                if mpath.is_file():
                    with contextlib.suppress(OSError, json.JSONDecodeError):
                        mf = json.loads(mpath.read_text(encoding="utf-8"))
                        prel = mf.get("payload_dir")
                        if isinstance(prel, str) and prel:
                            kept_payload_dirs.add((item / prel).resolve())
                continue
            shutil.rmtree(item, ignore_errors=True)
            actions.append(f"gc_old_graph:{item.name}")

    # 3. Clean up unreferenced shared immutable payload directories
    payloads_root = cache_dir / "graph_payloads"
    if payloads_root.is_dir():
        for pdir in sorted(payloads_root.iterdir()):
            if pdir.name.startswith(".tmp_") and pdir.is_dir():
                for ch in pdir.iterdir():
                    with contextlib.suppress(OSError):
                        os.chmod(ch, 0o600)
                shutil.rmtree(pdir, ignore_errors=True)
                actions.append(f"removed_temp_payload:{pdir.name}")
                continue
            if pdir.is_dir() and pdir.resolve() not in kept_payload_dirs:
                for ch in pdir.iterdir():
                    with contextlib.suppress(OSError):
                        os.chmod(ch, 0o600)
                shutil.rmtree(pdir, ignore_errors=True)
                actions.append(f"gc_old_payload:{pdir.name}")

    # 4. Prune generation_sources rows belonging to dropped generations (bounded table growth)
    if kept_gens:
        min_kept = min(kept_gens)
        cur = conn.execute(
            "DELETE FROM generation_sources WHERE gen < ?",
            (min_kept,),
        )
        if cur.rowcount and cur.rowcount > 0:
            actions.append(f"pruned_generation_sources:{cur.rowcount}")

    return actions


@dataclass
class SnapshotHandle:
    """Read-only, lease-pinned snapshot handle unifying SQLite, CAS, and mmap graph."""

    workspace_root: Path
    cache_dir: Path
    generation: int
    snapshot_id: str
    conn: sqlite3.Connection
    graph: GraphReader
    source_store: SourceStore
    _lease_path: Path
    _lease_fh: Any
    lexical_ready: bool = True
    structural_ready: bool = True
    freshness: str = "verified"
    source_scope: str = "saved_files"
    parent_generation: int = 0
    _closed: bool = False
    _owns_graph: bool = True

    def resolve_node_id(self, node_or_key: int | str) -> int | None:
        if isinstance(node_or_key, int):
            row = self.conn.execute(
                "SELECT node_id FROM nodes WHERE node_id = ?", (node_or_key,)
            ).fetchone()
            return int(row[0]) if row else None
        row = self.conn.execute(
            "SELECT node_id FROM nodes WHERE symbol_key = ?", (node_or_key,)
        ).fetchone()
        return int(row[0]) if row else None

    def get_node(self, node_id: int) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
        return dict(row) if row is not None else None

    def read_source(
        self,
        file_id_or_path: int | str,
        *,
        byte_start: int | None = None,
        byte_end: int | None = None,
        line_start: int | None = None,
        line_end: int | None = None,
        verify_live: bool = False,
        fail_on_drift: bool = False,
    ) -> SourceSlice:
        """Recover exact bytes from CAS for a pinned file, checking optional live drift."""
        if isinstance(file_id_or_path, int):
            row = self.conn.execute(
                "SELECT path, sha256, encoding, encoding_reliable FROM files WHERE file_id = ?",
                (file_id_or_path,),
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT path, sha256, encoding, encoding_reliable FROM files WHERE path = ?",
                (file_id_or_path,),
            ).fetchone()
        if row is None:
            raise SnapshotNotFoundError(
                f"File not in snapshot {self.snapshot_id}: {file_id_or_path}"
            )

        rel_path = str(row["path"])
        sha = str(row["sha256"])
        encoding = str(row["encoding"])
        reliable = bool(row["encoding_reliable"])

        raw = self.source_store.recover_bytes(sha)
        stale = False
        stale_reason: str | None = None
        if verify_live:
            jail = WorkspaceJail(self.workspace_root)
            try:
                cap = max(len(raw) + 1024 * 1024, 2 * 1024 * 1024)
                live = jail.safe_open_read(rel_path, max_bytes=cap)
                if sha256_bytes(live.data) != sha:
                    stale = True
                    stale_reason = "live_file_changed_since_snapshot"
            except OSError:
                stale = True
                stale_reason = "live_file_missing"
            if stale and fail_on_drift:
                raise SourceDriftError(
                    f"Workspace file {rel_path!r} changed since snapshot {self.snapshot_id}"
                )

        if byte_start is not None and byte_end is not None:
            if byte_start < 0 or byte_end < byte_start or byte_end > len(raw):
                raise ValueError(f"Invalid byte span [{byte_start}, {byte_end}) for {rel_path}")
            sliced = raw[byte_start:byte_end]
            b_s, b_e = byte_start, byte_end
            l_s = raw[:b_s].count(b"\n") + 1
            l_e = raw[:b_e].count(b"\n") + 1
        elif line_start is not None:
            l_s = line_start
            l_e = line_end if line_end is not None else line_start
            sliced = slice_by_lines(raw, l_s, l_e)
            b_s = 0
            b_e = len(sliced)
        else:
            sliced = raw
            b_s = 0
            b_e = len(raw)
            l_s = 1
            l_e = max(1, raw.count(b"\n") + 1)

        text = sliced.decode("utf-8", "replace") if encoding.startswith("utf-8") else None
        return SourceSlice(
            file_path=rel_path,
            sha256=sha,
            byte_start=b_s,
            byte_end=b_e,
            line_start=l_s,
            line_end=l_e,
            content_bytes=sliced,
            text=text,
            snapshot_id=self.snapshot_id,
            encoding=encoding,
            encoding_reliable=reliable,
            stale=stale,
            stale_reason=stale_reason,
        )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._owns_graph:
            with contextlib.suppress(Exception):
                self.graph.close()
        with contextlib.suppress(Exception):
            self.conn.close()
        _release_generation_lease(self._lease_path, self._lease_fh)

    def __enter__(self) -> SnapshotHandle:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def pin_snapshot(
    workspace: str | Path,
    *,
    cache_dir: Path | None = None,
    generation: int | None = None,
    validate_checksums: bool = True,
    cached_graph_provider: Callable[[Path, int, str, Path, bool], GraphReader] | None = None,
) -> SnapshotHandle:
    """Open a coherent, lease-pinned read-only snapshot matching SQLite ready_gen and OGCSR."""
    jail = WorkspaceJail(workspace)
    cdir = cache_dir if cache_dir is not None else default_workspace_cache_dir(jail.root)
    db_path = cdir / "index.db"
    if not db_path.is_file():
        raise SnapshotNotFoundError(f"No index database at {db_path}")

    # Retry once if writer just rotated generation between reading ready_gen and acquiring lease
    for attempt in range(3):
        conn = open_database(db_path, readonly=True)
        try:
            conn.execute("BEGIN DEFERRED")
            ws_row = conn.execute(
                "SELECT ready_gen, lexical_ready, structural_ready, freshness, source_scope "
                "FROM workspaces WHERE canonical_root = ?",
                (str(jail.root),),
            ).fetchone()
            if ws_row is None or int(ws_row["ready_gen"]) <= 0:
                raise SnapshotNotFoundError(f"No published generation for {jail.root}")
            gen = (
                int(generation)
                if (generation is not None and generation > 0)
                else int(ws_row["ready_gen"])
            )
            gen_row = conn.execute(
                "SELECT parent_gen, state, graph_dir, manifest_sha256, capabilities_json "
                "FROM generations WHERE gen = ?",
                (gen,),
            ).fetchone()
            if gen_row is None or gen_row["state"] != "READY" or not gen_row["graph_dir"]:
                raise SnapshotCorruptError(f"Generation {gen} is not in READY state")
            caps_obj: dict[str, Any] = {}
            if gen_row["capabilities_json"]:
                with contextlib.suppress(json.JSONDecodeError):
                    loaded = json.loads(str(gen_row["capabilities_json"]))
                    if isinstance(loaded, dict):
                        caps_obj = loaded

            lpath, lfh = _acquire_generation_lease(cdir, gen)
            # Re-verify ready_gen is still active after lease acquisition so GC couldn't race
            ws_check = conn.execute(
                "SELECT ready_gen FROM workspaces WHERE canonical_root = ?",
                (str(jail.root),),
            ).fetchone()
            gdir = Path(str(gen_row["graph_dir"]))
            rotated = (
                generation is None
                and ws_check is not None
                and int(ws_check["ready_gen"]) != gen
            )
            if not gdir.is_dir() or (rotated and not gdir.exists()):
                _release_generation_lease(lpath, lfh)
                conn.close()
                if attempt < 2:
                    continue
                raise SnapshotNotFoundError(f"Generation {gen} rotated during pin")

            owns_graph = True
            msha = str(gen_row["manifest_sha256"] or "")
            try:
                if cached_graph_provider is not None:
                    reader = cached_graph_provider(cdir, gen, msha, gdir, validate_checksums)
                    owns_graph = False
                else:
                    reader = GraphReader(gdir, validate_checksums=validate_checksums)
            except Exception:
                _release_generation_lease(lpath, lfh)
                raise

            msha = str(gen_row["manifest_sha256"] or reader.manifest.get("manifest_sha256", ""))
            snap_id = f"gen:{gen}:{msha[:12]}"
            lex_r = bool(caps_obj.get("lexical_ready", bool(ws_row["lexical_ready"])))
            struct_r = bool(caps_obj.get("structural_ready", bool(ws_row["structural_ready"])))
            return SnapshotHandle(
                workspace_root=jail.root,
                cache_dir=cdir,
                generation=gen,
                snapshot_id=snap_id,
                conn=conn,
                graph=reader,
                source_store=SourceStore(cdir / "cas", pack_conn=conn),
                _lease_path=lpath,
                _lease_fh=lfh,
                lexical_ready=lex_r,
                structural_ready=struct_r,
                freshness=str(ws_row["freshness"] or "verified"),
                source_scope=str(ws_row["source_scope"] or "saved_files"),
                parent_generation=int(gen_row["parent_gen"] or 0),
                _owns_graph=owns_graph,
            )
        except Exception:
            with contextlib.suppress(Exception):
                conn.close()
            raise

    raise SnapshotNotFoundError(f"Could not pin coherent snapshot for {jail.root}")
