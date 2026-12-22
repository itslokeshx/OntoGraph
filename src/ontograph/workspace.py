"""Workspace security boundary and safe file-descriptor reader."""

from __future__ import annotations

import contextlib
import errno
import os
import posixpath
import stat
from dataclasses import dataclass
from pathlib import Path

from ontograph.errors import WorkspaceSecurityError


@dataclass(frozen=True)
class SafeFileRead:
    """Result of a boundary-checked, bounded file read."""

    rel_path: str
    data: bytes
    size: int
    mtime_ns: int


def normalize_relative_path(raw_path: str) -> str:
    """Validate and normalize a workspace-relative POSIX path."""
    if not raw_path or "\x00" in raw_path:
        raise WorkspaceSecurityError("Empty path or NUL byte is not permitted")
    if "\\" in raw_path:
        raise WorkspaceSecurityError(f"Backslashes are not allowed in relative path: {raw_path!r}")
    if raw_path.startswith("/") or (len(raw_path) >= 2 and raw_path[1] == ":"):
        raise WorkspaceSecurityError(f"Absolute path is not permitted: {raw_path!r}")

    parts = raw_path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise WorkspaceSecurityError(f"Path traversal or unnormalized segment: {raw_path!r}")

    normalized = posixpath.normpath(raw_path)
    if normalized in ("", ".") or normalized.startswith("../") or normalized == "..":
        raise WorkspaceSecurityError(f"Path traversal rejected: {raw_path!r}")
    return normalized


class WorkspaceJail:
    """Enforces canonical workspace confinement and safe non-blocking reads."""

    def __init__(self, workspace_root: str | Path) -> None:
        raw = Path(workspace_root)
        if not raw.exists():
            raise WorkspaceSecurityError(f"Workspace does not exist: {workspace_root}")
        resolved = Path(os.path.realpath(raw))
        if not resolved.is_dir():
            raise WorkspaceSecurityError(f"Workspace root is not a directory: {resolved}")
        self.root: Path = resolved
        self._root_str = str(resolved)
        self._root_prefix = (
            self._root_str if self._root_str.endswith(os.sep) else self._root_str + os.sep
        )

    def contains_real_path(self, candidate: str | Path) -> bool:
        """Return True iff the canonicalized path is the workspace root or inside it."""
        real = os.path.realpath(candidate)
        return real == self._root_str or real.startswith(self._root_prefix)

    def resolve_inside(self, path: str | Path) -> Path:
        """Resolve a relative path (or workspace-contained path) and verify jail confinement."""
        candidate = Path(path)
        if candidate.is_absolute():
            real = Path(os.path.realpath(candidate))
            if not self.contains_real_path(real):
                raise WorkspaceSecurityError(f"Absolute path escapes workspace: {path}")
            return real

        rel = normalize_relative_path(path.as_posix() if isinstance(path, Path) else str(path))
        joined = self.root.joinpath(*rel.split("/"))
        if not self.contains_real_path(joined):
            raise WorkspaceSecurityError(f"Path escapes workspace via symlink or traversal: {path}")
        return Path(os.path.realpath(joined))

    def is_symlink_inside(self, path: Path) -> bool:
        """Return True if symlink target exists inside the workspace (non-escaping)."""
        try:
            real = os.path.realpath(path)
        except OSError:
            return False
        return (real == self._root_str or real.startswith(self._root_prefix)) and os.path.exists(
            real
        )

    def safe_open_read(
        self,
        rel_path: str,
        *,
        max_bytes: int,
        retries: int = 3,
    ) -> SafeFileRead:
        """Open and read a regular workspace file using O_NOFOLLOW + O_NONBLOCK checks."""
        norm = normalize_relative_path(rel_path)
        parts = norm.split("/")

        # Walk directory components without following symlinks outside the jail
        current = self.root
        for segment in parts[:-1]:
            current = current / segment
            try:
                lst = os.lstat(current)
            except OSError as exc:
                msg = f"Cannot stat directory component {current}: {exc}"
                raise OSError(exc.errno, msg) from exc
            if stat.S_ISLNK(lst.st_mode):
                raise WorkspaceSecurityError(f"Symlink directory segment disallowed: {norm}")
            if not stat.S_ISDIR(lst.st_mode):
                raise WorkspaceSecurityError(f"Non-directory path component: {norm}")

        target = current / parts[-1]
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_BINARY", 0)
        )

        last_err: OSError | None = None
        for _ in range(max(1, retries)):
            try:
                lst = os.lstat(target)
            except OSError as exc:
                raise OSError(exc.errno, f"Cannot lstat {norm}: {exc}") from exc

            if stat.S_ISLNK(lst.st_mode):
                raise WorkspaceSecurityError(f"Symlink file skipped/rejected: {norm}")
            if not stat.S_ISREG(lst.st_mode):
                raise WorkspaceSecurityError(f"Non-regular file rejected: {norm}")

            fd = os.open(target, flags)
            try:
                st_before = os.fstat(fd)
                if not stat.S_ISREG(st_before.st_mode):
                    raise WorkspaceSecurityError(f"Non-regular fd rejected: {norm}")
                if st_before.st_size > max_bytes:
                    raise ValueError(f"oversized_file:{st_before.st_size}>{max_bytes}")

                chunks: list[bytes] = []
                total = 0
                while True:
                    chunk = os.read(fd, 65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(f"oversized_file:{total}>{max_bytes}")
                    chunks.append(chunk)

                st_after = os.fstat(fd)
                if (
                    st_before.st_dev != st_after.st_dev
                    or st_before.st_ino != st_after.st_ino
                    or st_before.st_mtime_ns != st_after.st_mtime_ns
                    or st_before.st_size != st_after.st_size
                ):
                    last_err = OSError(errno.EAGAIN, f"File modified during read: {norm}")
                    continue

                data = b"".join(chunks)
                return SafeFileRead(
                    rel_path=norm,
                    data=data,
                    size=len(data),
                    mtime_ns=st_after.st_mtime_ns,
                )
            finally:
                os.close(fd)

        assert last_err is not None
        raise last_err


def ensure_private_dir(path: Path) -> Path:
    """Create a directory with owner-only permissions (0o700) where supported."""
    path.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)
    return path
