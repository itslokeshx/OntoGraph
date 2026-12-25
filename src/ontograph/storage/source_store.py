"""Content-addressed compressed source blob storage (SHA-256 CAS)."""

from __future__ import annotations

import contextlib
import os
import sqlite3
import struct
import tempfile
import threading
import zlib
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from ontograph.errors import SnapshotCorruptError
from ontograph.index.hashing import sha256_bytes
from ontograph.workspace import ensure_private_dir


@dataclass(frozen=True)
class StoredBlobInfo:
    """Metadata returned after storing or deduplicating a source blob."""

    sha256: str
    size: int
    compressed_size: int
    deduplicated: bool


def line_starts_from_bytes(data: bytes) -> list[int]:
    """Return 0-based byte offsets of the start of each 1-indexed line."""
    starts = [0]
    idx = 0
    while True:
        pos = data.find(b"\n", idx)
        if pos == -1:
            break
        starts.append(pos + 1)
        idx = pos + 1
    return starts


def slice_by_lines(data: bytes, line_start: int, line_end: int) -> bytes:
    """Return exact raw bytes covering 1-indexed inclusive [line_start, line_end]."""
    if line_start < 1 or line_end < line_start:
        raise ValueError(f"Invalid 1-indexed line range: {line_start}..{line_end}")
    starts = line_starts_from_bytes(data)
    if line_start > len(starts):
        raise ValueError(f"line_start {line_start} exceeds line count {len(starts)}")
    b_start = starts[line_start - 1]
    b_end = len(data) if line_end >= len(starts) else starts[line_end]
    return data[b_start:b_end]


class SourceStore:
    """Atomic, deduplicated, zlib-compressed SHA-256 content-addressed source store."""

    _PACK_MAGIC = b"OGPE"
    _PACK_HDR = struct.Struct("<4s32sII")
    _PACK_ROTATE_BYTES = 64 * 1024 * 1024
    _MAX_OPEN_PACK_FDS = 4

    def __init__(self, cas_dir: Path, *, pack_conn: sqlite3.Connection | None = None) -> None:
        self.cas_dir = ensure_private_dir(cas_dir)
        self._pack_conn = pack_conn
        self._pack_cache: dict[str, tuple[str, int, int, int]] = {}
        self._pack_fds: OrderedDict[str, BinaryIO] = OrderedDict()
        self._ensured_subdirs: set[str] = set()
        self._active_pack_id: str | None = None
        self._fd_lock = threading.Lock()

    def close(self) -> None:
        with self._fd_lock:
            for fh in self._pack_fds.values():
                with contextlib.suppress(OSError):
                    fh.close()
            self._pack_fds.clear()

    def _close_pack_fd(self, pack_id: str) -> None:
        with self._fd_lock:
            fh = self._pack_fds.pop(pack_id, None)
            if fh is not None:
                with contextlib.suppress(OSError):
                    fh.close()

    def _pack_path(self, pack_id: str) -> Path:
        return self.cas_dir / "packs" / f"{pack_id}.bin"

    def _ensure_packs_dir(self) -> Path:
        pdir = self.cas_dir / "packs"
        pkey = str(pdir)
        if pkey not in self._ensured_subdirs:
            ensure_private_dir(pdir)
            self._ensured_subdirs.add(pkey)
        return pdir

    def _select_pack_id(self, pdir: Path, requested: str | None) -> str:
        if requested is not None:
            return requested
        if self._active_pack_id is not None:
            cur = pdir / f"{self._active_pack_id}.bin"
            try:
                if cur.stat().st_size < self._PACK_ROTATE_BYTES:
                    return self._active_pack_id
            except OSError:
                return self._active_pack_id
        best_idx = 0
        if pdir.is_dir():
            for pf in pdir.glob("pack_*.bin"):
                stem = pf.stem.removeprefix("pack_")
                if stem.isascii() and stem.isdigit():
                    idx = int(stem)
                    if idx > best_idx:
                        best_idx = idx
        if best_idx > 0:
            cand_id = f"pack_{best_idx:04d}"
            cand = pdir / f"{cand_id}.bin"
            try:
                if cand.stat().st_size < self._PACK_ROTATE_BYTES:
                    self._active_pack_id = cand_id
                    return cand_id
            except OSError:
                self._active_pack_id = cand_id
                return cand_id
            best_idx += 1
        else:
            best_idx = 1
        chosen = f"pack_{best_idx:04d}"
        self._active_pack_id = chosen
        return chosen

    def _read_pack_slice(self, pack_id: str, offset: int, length: int) -> bytes:
        ppath = self._pack_path(pack_id)
        with self._fd_lock:
            fh = self._pack_fds.get(pack_id)
            if fh is not None:
                self._pack_fds.move_to_end(pack_id)
            else:
                if not ppath.is_file():
                    raise SnapshotCorruptError(f"Missing CAS pack file {ppath.name}")
                while len(self._pack_fds) >= self._MAX_OPEN_PACK_FDS:
                    _old_id, old_fh = self._pack_fds.popitem(last=False)
                    with contextlib.suppress(OSError):
                        old_fh.close()
                fh = ppath.open("rb")
                self._pack_fds[pack_id] = fh
            try:
                fh.seek(offset)
                return fh.read(length)
            except OSError:
                self._pack_fds.pop(pack_id, None)
                with contextlib.suppress(OSError):
                    fh.close()
                raise

    def _lookup_pack_entry(self, sha256: str) -> tuple[str, int, int, int] | None:
        if sha256 in self._pack_cache:
            return self._pack_cache[sha256]
        if self._pack_conn is None:
            return None
        with contextlib.suppress(sqlite3.Error):
            row = self._pack_conn.execute(
                "SELECT pack_name, offset, compressed_len, raw_size "
                "FROM cas_pack_entries WHERE sha256 = ?",
                (sha256,),
            ).fetchone()
            if row is not None:
                entry = (str(row[0]), int(row[1]), int(row[2]), int(row[3]))
                self._pack_cache[sha256] = entry
                return entry
        return None

    def stored_size(self, sha256: str) -> int | None:
        """Return compressed payload size on disk (loose or packed), or None if absent."""
        bp = self.blob_path(sha256)
        if bp.is_file():
            with contextlib.suppress(OSError):
                return int(bp.stat().st_size)
        pentry = self._lookup_pack_entry(sha256)
        if pentry is not None:
            return max(0, pentry[2] - self._PACK_HDR.size)
        return None

    def put_packed_bytes(
        self,
        raw_bytes: bytes,
        conn: sqlite3.Connection,
        *,
        expected_sha256: str | None = None,
        pack_id: str | None = None,
    ) -> StoredBlobInfo:
        """Append zlib-compressed entry to a pack file and register in cas_pack_entries."""
        digest = sha256_bytes(raw_bytes)
        if expected_sha256 is not None and digest != expected_sha256:
            raise SnapshotCorruptError(
                f"Source hash mismatch before pack store: expected {expected_sha256}, got {digest}"
            )
        cached = self._pack_cache.get(digest)
        if cached is not None:
            return StoredBlobInfo(
                sha256=digest,
                size=len(raw_bytes),
                compressed_size=max(0, cached[2] - self._PACK_HDR.size),
                deduplicated=True,
            )
        row = conn.execute(
            "SELECT pack_name, offset, compressed_len, raw_size "
            "FROM cas_pack_entries WHERE sha256 = ?",
            (digest,),
        ).fetchone()
        if row is not None:
            rec_len = int(row[2])
            self._pack_cache[digest] = (str(row[0]), int(row[1]), rec_len, int(row[3]))
            return StoredBlobInfo(
                sha256=digest,
                size=len(raw_bytes),
                compressed_size=max(0, rec_len - self._PACK_HDR.size),
                deduplicated=True,
            )
        pdir = self._ensure_packs_dir()
        eff_pack_id = self._select_pack_id(pdir, pack_id)
        ppath = pdir / f"{eff_pack_id}.bin"
        existed = ppath.exists()
        compressed = zlib.compress(raw_bytes, level=1)
        hdr = self._PACK_HDR.pack(
            self._PACK_MAGIC, bytes.fromhex(digest), len(raw_bytes), len(compressed)
        )
        record = hdr + compressed
        with ppath.open("ab") as fh:
            offset = fh.tell()
            fh.write(record)
        if not existed:
            with contextlib.suppress(OSError):
                os.chmod(ppath, 0o600)
        conn.execute(
            "INSERT OR IGNORE INTO cas_pack_entries("
            "sha256, pack_name, offset, compressed_len, raw_size) "
            "VALUES (?, ?, ?, ?, ?)",
            (digest, eff_pack_id, offset, len(record), len(raw_bytes)),
        )
        self._pack_cache[digest] = (eff_pack_id, offset, len(record), len(raw_bytes))
        return StoredBlobInfo(
            sha256=digest,
            size=len(raw_bytes),
            compressed_size=len(compressed),
            deduplicated=False,
        )

    def put_packed_batch(
        self,
        items: list[tuple[bytes, str | None]],
        conn: sqlite3.Connection,
        *,
        pack_id: str | None = None,
    ) -> int:
        """Append a batch of zlib-compressed entries to pack files with bounded size rotation."""
        if not items:
            return 0
        all_have_expected = all(e is not None for _rb, e in items)
        existing: set[str] = set()
        if all_have_expected:
            digs_to_query: list[str] = []
            for _rb, e in items:
                assert e is not None
                if e in self._pack_cache:
                    existing.add(e)
                else:
                    digs_to_query.append(e)
            digs_uniq = list(dict.fromkeys(digs_to_query))
            for i in range(0, len(digs_uniq), 400):
                ch = digs_uniq[i : i + 400]
                ph = ",".join("?" for _ in ch)
                for r in conn.execute(
                    f"SELECT sha256, pack_name, offset, compressed_len, raw_size "
                    f"FROM cas_pack_entries WHERE sha256 IN ({ph})",
                    ch,
                ).fetchall():
                    d_s = str(r[0])
                    existing.add(d_s)
                    self._pack_cache[d_s] = (str(r[1]), int(r[2]), int(r[3]), int(r[4]))
        else:
            existing = {
                str(r[0])
                for r in conn.execute("SELECT sha256 FROM cas_pack_entries").fetchall()
            }
        pdir = self._ensure_packs_dir()
        eff_pack_id = self._select_pack_id(pdir, pack_id)
        ppath = pdir / f"{eff_pack_id}.bin"
        existed = ppath.exists()
        rows: list[tuple[str, str, int, int, int]] = []
        seen_new: set[str] = set()
        fh = ppath.open("ab")
        try:
            offset = fh.tell()
            for raw_bytes, expected_sha256 in items:
                digest = sha256_bytes(raw_bytes)
                if expected_sha256 is not None and digest != expected_sha256:
                    raise SnapshotCorruptError(
                        f"Source hash mismatch before pack store: "
                        f"expected {expected_sha256}, got {digest}"
                    )
                if digest in existing or digest in seen_new:
                    continue
                if pack_id is None and offset >= self._PACK_ROTATE_BYTES:
                    fh.close()
                    if not existed:
                        with contextlib.suppress(OSError):
                            os.chmod(ppath, 0o600)
                    self._active_pack_id = None
                    next_idx = int(eff_pack_id.removeprefix("pack_")) + 1
                    eff_pack_id = f"pack_{next_idx:04d}"
                    self._active_pack_id = eff_pack_id
                    ppath = pdir / f"{eff_pack_id}.bin"
                    existed = ppath.exists()
                    fh = ppath.open("ab")
                    offset = fh.tell()
                compressed = zlib.compress(raw_bytes, level=1)
                hdr = self._PACK_HDR.pack(
                    self._PACK_MAGIC, bytes.fromhex(digest), len(raw_bytes), len(compressed)
                )
                record = hdr + compressed
                fh.write(record)
                rows.append((digest, eff_pack_id, offset, len(record), len(raw_bytes)))
                self._pack_cache[digest] = (eff_pack_id, offset, len(record), len(raw_bytes))
                offset += len(record)
                seen_new.add(digest)
        finally:
            fh.close()
        if rows:
            if not existed:
                with contextlib.suppress(OSError):
                    os.chmod(ppath, 0o600)
            conn.executemany(
                "INSERT OR IGNORE INTO cas_pack_entries("
                "sha256, pack_name, offset, compressed_len, raw_size) "
                "VALUES (?, ?, ?, ?, ?)",
                rows,
            )
        return len(rows)

    def blob_path(self, sha256: str) -> Path:
        if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
            raise ValueError(f"Invalid SHA-256 hex digest: {sha256!r}")
        return self.cas_dir / sha256[:2] / f"{sha256}.zlib"

    def exists(self, sha256: str) -> bool:
        return self.blob_path(sha256).is_file() or self._lookup_pack_entry(sha256) is not None

    def put_bytes(
        self,
        raw_bytes: bytes,
        expected_sha256: str | None = None,
        *,
        fsync_each: bool = True,
    ) -> StoredBlobInfo:
        """Atomically persist exact source bytes in zlib-compressed form."""
        digest = sha256_bytes(raw_bytes)
        if expected_sha256 is not None and digest != expected_sha256:
            raise SnapshotCorruptError(
                f"Source hash mismatch before store: expected {expected_sha256}, got {digest}"
            )

        dest = self.blob_path(digest)
        if dest.is_file():
            try:
                existing = self.recover_bytes(digest)
                if len(existing) == len(raw_bytes):
                    return StoredBlobInfo(
                        sha256=digest,
                        size=len(raw_bytes),
                        compressed_size=dest.stat().st_size,
                        deduplicated=True,
                    )
            except SnapshotCorruptError:
                pass

        parent = dest.parent
        parent_key = str(parent)
        if parent_key not in self._ensured_subdirs:
            ensure_private_dir(parent)
            self._ensured_subdirs.add(parent_key)
        compressed = zlib.compress(raw_bytes, level=1 if not fsync_each else 6)
        if fsync_each:
            fd, tmp_name = tempfile.mkstemp(prefix=f".{digest[:12]}.", suffix=".tmp", dir=parent)
            tmp_path = Path(tmp_name)
        else:
            tmp_path = parent / f".{digest[:12]}.{os.getpid()}.{threading.get_ident()}.tmp"
            try:
                fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                fd, tmp_name = tempfile.mkstemp(
                    prefix=f".{digest[:12]}.", suffix=".tmp", dir=parent
                )
                tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(compressed)
                if fsync_each:
                    fh.flush()
                    os.fsync(fh.fileno())
            if fsync_each:
                with contextlib.suppress(OSError):
                    os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, dest)
        except Exception:
            with contextlib.suppress(OSError):
                tmp_path.unlink()
            raise

        return StoredBlobInfo(
            sha256=digest,
            size=len(raw_bytes),
            compressed_size=len(compressed),
            deduplicated=False,
        )

    def flush_storage(self) -> None:
        """Flush CAS pack files (all platforms) and directory metadata (POSIX)."""
        pdir = self.cas_dir / "packs"
        if pdir.is_dir():
            for pf in pdir.glob("*.bin"):
                with contextlib.suppress(OSError), pf.open("r+b") as fh:
                    os.fsync(fh.fileno())
        sync_fn = getattr(os, "sync", None)
        if callable(sync_fn):
            with contextlib.suppress(OSError):
                dfd = os.open(self.cas_dir, os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            if pdir.is_dir():
                with contextlib.suppress(OSError):
                    dpfd = os.open(pdir, os.O_RDONLY)
                    try:
                        os.fsync(dpfd)
                    finally:
                        os.close(dpfd)

    def recover_bytes(self, sha256: str) -> bytes:
        """Read and decompress source bytes, verifying SHA-256 against the digest."""
        path = self.blob_path(sha256)
        if not path.is_file():
            pentry = self._lookup_pack_entry(sha256)
            if pentry is not None:
                pack_id, offset, length, raw_size = pentry
                try:
                    rec = self._read_pack_slice(pack_id, offset, length)
                    if len(rec) != length or len(rec) < self._PACK_HDR.size:
                        raise SnapshotCorruptError(f"Truncated CAS pack entry for {sha256}")
                    magic, sha_b, hdr_raw_sz, comp_sz = self._PACK_HDR.unpack(
                        rec[: self._PACK_HDR.size]
                    )
                    if magic != self._PACK_MAGIC or sha_b.hex() != sha256:
                        raise SnapshotCorruptError(f"Corrupt CAS pack header for {sha256}")
                    raw = zlib.decompress(
                        rec[self._PACK_HDR.size : self._PACK_HDR.size + comp_sz]
                    )
                    if len(raw) != hdr_raw_sz or len(raw) != raw_size:
                        raise SnapshotCorruptError(f"CAS pack size mismatch for {sha256}")
                except (OSError, zlib.error, struct.error) as exc:
                    raise SnapshotCorruptError(f"Corrupt CAS pack entry {sha256}: {exc}") from exc
                actual = sha256_bytes(raw)
                if actual != sha256:
                    raise SnapshotCorruptError(
                        f"CAS pack checksum mismatch: expected {sha256}, got {actual}"
                    )
                return raw
            raise SnapshotCorruptError(f"Missing CAS blob for SHA-256 {sha256}")
        try:
            compressed = path.read_bytes()
            raw = zlib.decompress(compressed)
        except (OSError, zlib.error) as exc:
            raise SnapshotCorruptError(f"Corrupt CAS blob {sha256}: {exc}") from exc

        actual = sha256_bytes(raw)
        if actual != sha256:
            raise SnapshotCorruptError(
                f"CAS blob checksum mismatch: expected {sha256}, got {actual}"
            )
        return raw

    def slice_bytes(self, sha256: str, byte_start: int, byte_end: int) -> bytes:
        """Recover exact byte span [byte_start, byte_end) from CAS."""
        raw = self.recover_bytes(sha256)
        if byte_start < 0 or byte_end < byte_start or byte_end > len(raw):
            raise ValueError(
                f"Invalid byte span [{byte_start}, {byte_end}) for blob length {len(raw)}"
            )
        return raw[byte_start:byte_end]

    def total_disk_bytes(self) -> int:
        """Measure total compressed bytes stored on disk in the CAS directory."""
        total = 0
        for p in self.cas_dir.rglob("*.zlib"):
            with contextlib.suppress(OSError):
                total += p.stat().st_size
        pdir = self.cas_dir / "packs"
        if pdir.is_dir():
            for p in pdir.glob("*.bin"):
                with contextlib.suppress(OSError):
                    total += p.stat().st_size
        return total

    def gc_unreferenced(self, referenced_hashes: set[str]) -> int:
        """Remove unreferenced loose CAS blobs and compact/remove dead pack entries."""
        removed = 0
        for p in self.cas_dir.rglob("*.zlib"):
            sha = p.stem
            if sha not in referenced_hashes:
                with contextlib.suppress(OSError):
                    p.unlink()
                    removed += 1
        conn = self._pack_conn
        if conn is not None:
            with contextlib.suppress(sqlite3.Error):
                q_only = int(conn.execute("PRAGMA query_only").fetchone()[0])
                if q_only == 0:
                    dead: list[str] = []
                    pack_live: dict[str, list[tuple[str, int, int, int]]] = {}
                    pack_live_bytes: dict[str, int] = {}
                    for r in conn.execute(
                        "SELECT sha256, pack_name, offset, compressed_len, raw_size "
                        "FROM cas_pack_entries"
                    ).fetchall():
                        sha_s, pname = str(r[0]), str(r[1])
                        off_i, clen_i, rsz_i = int(r[2]), int(r[3]), int(r[4])
                        if sha_s not in referenced_hashes:
                            dead.append(sha_s)
                        else:
                            pack_live.setdefault(pname, []).append((sha_s, off_i, clen_i, rsz_i))
                            pack_live_bytes[pname] = pack_live_bytes.get(pname, 0) + clen_i
                    if dead:
                        for i in range(0, len(dead), 400):
                            ch = dead[i : i + 400]
                            ph = ",".join("?" for _ in ch)
                            conn.execute(
                                f"DELETE FROM cas_pack_entries WHERE sha256 IN ({ph})", ch
                            )
                        for d_sha in dead:
                            self._pack_cache.pop(d_sha, None)
                        removed += len(dead)
                    pdir = self.cas_dir / "packs"
                    if pdir.is_dir():
                        for pf in sorted(pdir.glob("*.bin")):
                            pname = pf.stem
                            try:
                                fsize = pf.stat().st_size
                            except OSError:
                                continue
                            live_rows = pack_live.get(pname, [])
                            if not live_rows:
                                self._close_pack_fd(pname)
                                with contextlib.suppress(OSError):
                                    pf.unlink()
                                if self._active_pack_id == pname:
                                    self._active_pack_id = None
                                continue
                            live_b = pack_live_bytes.get(pname, 0)
                            if fsize >= 4096 and live_b < fsize * 0.5:
                                tmp_p = pdir / f".{pname}.{os.getpid()}.compact.tmp"
                                new_entries: list[tuple[int, str]] = []
                                new_cache_updates: dict[str, tuple[str, int, int, int]] = {}
                                live_rows.sort(key=lambda t: t[1])
                                ok_compact = True
                                self._close_pack_fd(pname)
                                try:
                                    with pf.open("rb") as src_fh, tmp_p.open("wb") as dst_fh:
                                        new_off = 0
                                        for sha_s, off_i, clen_i, rsz_i in live_rows:
                                            src_fh.seek(off_i)
                                            chunk = src_fh.read(clen_i)
                                            if len(chunk) != clen_i:
                                                ok_compact = False
                                                break
                                            dst_fh.write(chunk)
                                            new_entries.append((new_off, sha_s))
                                            new_cache_updates[sha_s] = (
                                                pname,
                                                new_off,
                                                clen_i,
                                                rsz_i,
                                            )
                                            new_off += clen_i
                                        dst_fh.flush()
                                        os.fsync(dst_fh.fileno())
                                    if ok_compact:
                                        with contextlib.suppress(OSError):
                                            os.chmod(tmp_p, 0o600)
                                        os.replace(tmp_p, pf)
                                        did_tx = False
                                        if not conn.in_transaction:
                                            conn.execute("BEGIN IMMEDIATE")
                                            did_tx = True
                                        try:
                                            conn.executemany(
                                                "UPDATE cas_pack_entries SET offset = ? "
                                                "WHERE sha256 = ?",
                                                new_entries,
                                            )
                                            if did_tx:
                                                conn.execute("COMMIT")
                                        except BaseException:
                                            if did_tx:
                                                with contextlib.suppress(sqlite3.Error):
                                                    conn.execute("ROLLBACK")
                                            raise
                                        self._pack_cache.update(new_cache_updates)
                                    else:
                                        with contextlib.suppress(OSError):
                                            tmp_p.unlink()
                                except OSError:
                                    with contextlib.suppress(OSError):
                                        tmp_p.unlink()
        return removed
