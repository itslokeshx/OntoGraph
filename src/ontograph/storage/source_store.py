"""Content-addressed compressed source blob storage (SHA-256 CAS)."""

from __future__ import annotations

import contextlib
import os
import sqlite3
import struct
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path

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

    def __init__(self, cas_dir: Path, *, pack_conn: sqlite3.Connection | None = None) -> None:
        self.cas_dir = ensure_private_dir(cas_dir)
        self._pack_conn = pack_conn
        self._pack_cache: dict[str, tuple[str, int, int, int]] = {}
        self._ensured_subdirs: set[str] = set()

    def _pack_path(self, pack_id: str) -> Path:
        return self.cas_dir / "packs" / f"{pack_id}.bin"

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

    def put_packed_bytes(
        self,
        raw_bytes: bytes,
        conn: sqlite3.Connection,
        *,
        expected_sha256: str | None = None,
        pack_id: str = "pack_0001",
    ) -> StoredBlobInfo:
        """Append zlib-compressed entry to a single pack file and register in cas_pack_entries."""
        digest = sha256_bytes(raw_bytes)
        if expected_sha256 is not None and digest != expected_sha256:
            raise SnapshotCorruptError(
                f"Source hash mismatch before pack store: expected {expected_sha256}, got {digest}"
            )
        row = conn.execute(
            "SELECT compressed_len FROM cas_pack_entries WHERE sha256 = ?", (digest,)
        ).fetchone()
        if row is not None:
            return StoredBlobInfo(
                sha256=digest,
                size=len(raw_bytes),
                compressed_size=int(row[0]),
                deduplicated=True,
            )
        pdir = ensure_private_dir(self.cas_dir / "packs")
        ppath = pdir / f"{pack_id}.bin"
        compressed = zlib.compress(raw_bytes, level=6)
        hdr = self._PACK_HDR.pack(
            self._PACK_MAGIC, bytes.fromhex(digest), len(raw_bytes), len(compressed)
        )
        record = hdr + compressed
        with ppath.open("ab") as fh:
            offset = fh.tell()
            fh.write(record)
        with contextlib.suppress(OSError):
            os.chmod(ppath, 0o600)
        conn.execute(
            "INSERT OR IGNORE INTO cas_pack_entries("
            "sha256, pack_name, offset, compressed_len, raw_size) "
            "VALUES (?, ?, ?, ?, ?)",
            (digest, pack_id, offset, len(record), len(raw_bytes)),
        )
        self._pack_cache[digest] = (pack_id, offset, len(record), len(raw_bytes))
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
        pack_id: str = "pack_0001",
    ) -> int:
        """Append a batch of zlib-compressed entries to one pack file."""
        if not items:
            return 0
        if len(items) > 512:
            existing: set[str] = {
                str(r[0])
                for r in conn.execute("SELECT sha256 FROM cas_pack_entries").fetchall()
            }
        else:
            existing = set()
            digs = [e for _rb, e in items if e is not None]
            for i in range(0, len(digs), 400):
                ch = digs[i : i + 400]
                ph = ",".join("?" for _ in ch)
                for r in conn.execute(
                    f"SELECT sha256 FROM cas_pack_entries WHERE sha256 IN ({ph})", ch
                ).fetchall():
                    existing.add(str(r[0]))
        pdir = ensure_private_dir(self.cas_dir / "packs")
        ppath = pdir / f"{pack_id}.bin"
        rows: list[tuple[str, str, int, int, int]] = []
        seen_new: set[str] = set()
        with ppath.open("ab") as fh:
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
                compressed = zlib.compress(raw_bytes, level=1)
                hdr = self._PACK_HDR.pack(
                    self._PACK_MAGIC, bytes.fromhex(digest), len(raw_bytes), len(compressed)
                )
                record = hdr + compressed
                fh.write(record)
                rows.append((digest, pack_id, offset, len(record), len(raw_bytes)))
                self._pack_cache[digest] = (pack_id, offset, len(record), len(raw_bytes))
                offset += len(record)
                seen_new.add(digest)
        if rows:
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
            tmp_path = parent / f".{digest[:12]}.{os.getpid()}.tmp"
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
        """Flush CAS directory/filesystem buffers once after a batch of writes."""
        sync_fn = getattr(os, "sync", None)
        if callable(sync_fn):
            with contextlib.suppress(OSError):
                dfd = os.open(self.cas_dir, os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            pdir = self.cas_dir / "packs"
            if pdir.is_dir():
                for pf in pdir.glob("*.bin"):
                    with contextlib.suppress(OSError):
                        pfd = os.open(pf, os.O_RDONLY)
                        try:
                            os.fsync(pfd)
                        finally:
                            os.close(pfd)

    def recover_bytes(self, sha256: str) -> bytes:
        """Read and decompress source bytes, verifying SHA-256 against the digest."""
        path = self.blob_path(sha256)
        if not path.is_file():
            pentry = self._lookup_pack_entry(sha256)
            if pentry is not None:
                pack_id, offset, length, raw_size = pentry
                ppath = self._pack_path(pack_id)
                if not ppath.is_file():
                    raise SnapshotCorruptError(f"Missing CAS pack file {ppath.name} for {sha256}")
                try:
                    with ppath.open("rb") as fh:
                        fh.seek(offset)
                        rec = fh.read(length)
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
        """Remove CAS blobs not referenced by any retained generation or reader lease."""
        removed = 0
        for p in self.cas_dir.rglob("*.zlib"):
            sha = p.stem
            if sha not in referenced_hashes:
                with contextlib.suppress(OSError):
                    p.unlink()
                    removed += 1
        return removed
