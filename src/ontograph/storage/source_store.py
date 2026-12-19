"""Content-addressed compressed source blob storage (SHA-256 CAS)."""

from __future__ import annotations

import contextlib
import os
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

    def __init__(self, cas_dir: Path) -> None:
        self.cas_dir = ensure_private_dir(cas_dir)

    def blob_path(self, sha256: str) -> Path:
        if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
            raise ValueError(f"Invalid SHA-256 hex digest: {sha256!r}")
        return self.cas_dir / sha256[:2] / f"{sha256}.zlib"

    def exists(self, sha256: str) -> bool:
        return self.blob_path(sha256).is_file()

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

        ensure_private_dir(dest.parent)
        compressed = zlib.compress(raw_bytes, level=6)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{digest[:12]}.", suffix=".tmp", dir=dest.parent)
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(compressed)
                if fsync_each:
                    fh.flush()
                    os.fsync(fh.fileno())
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
        """Flush CAS directory/filesystem buffers once after a batch of put_bytes calls."""
        sync_fn = getattr(os, "sync", None)
        if callable(sync_fn):
            with contextlib.suppress(OSError):
                dfd = os.open(self.cas_dir, os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)

    def recover_bytes(self, sha256: str) -> bytes:
        """Read and decompress source bytes, verifying SHA-256 against the digest."""
        path = self.blob_path(sha256)
        if not path.is_file():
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
