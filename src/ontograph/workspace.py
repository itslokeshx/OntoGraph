"""Workspace security boundary and safe file-descriptor reader."""

from __future__ import annotations

import contextlib
import errno
import os
import posixpath
import stat
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from ontograph.errors import WorkspaceSecurityError

_WIN_REPARSE_POINT_ATTR = 0x0400


_FORBIDDEN_SYSTEM_PREFIXES: tuple[str, ...] = (
    "/etc",
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
    "/proc",
    "/sys",
    "/dev",
    "/boot",
    "/root",
    "/system",
    "/library",
    "/applications",
    "/private/etc",
    "/var/log",
    "/var/lib",
    "/var/run",
    "/var/spool",
)
_FORBIDDEN_EXACT_SYSTEM_DIRS: frozenset[str] = frozenset({"/var", "/private/var"})
_FORBIDDEN_HOME_SUBDIRS: tuple[str, ...] = (
    ".ssh",
    ".aws",
    ".gnupg",
    ".kube",
    ".docker",
    ".config",
    ".cache",
    ".local/state",
    ".local/share",
    "Library",
)


def is_filesystem_root(path: Path) -> bool:
    anchor = Path(path.anchor) if path.anchor else Path("/")
    return path == anchor


def is_forbidden_workspace_root(path: Path) -> bool:
    """Reject filesystem/drive roots, home dir, system dirs, and credential/config dirs."""
    if is_filesystem_root(path):
        return True
    raw_low = str(path).replace("\\", "/").rstrip("/").lower()
    if len(raw_low) >= 2 and raw_low[1] == ":":
        raw_rest = raw_low[2:].lstrip("/")
        if not raw_rest or raw_rest in (
            "windows",
            "program files",
            "program files (x86)",
            "programdata",
        ) or any(
            raw_rest.startswith(p + "/")
            for p in ("windows", "program files", "program files (x86)", "programdata")
        ):
            return True
    canon_str = os.path.realpath(path)
    norm_posix = canon_str.replace("\\", "/").rstrip("/")
    low = norm_posix.lower()
    if low in _FORBIDDEN_EXACT_SYSTEM_DIRS:
        return True
    if any(low == pref or low.startswith(pref + "/") for pref in _FORBIDDEN_SYSTEM_PREFIXES):
        return True
    if len(low) >= 2 and low[1] == ":":
        rest = low[2:].lstrip("/")
        if not rest:
            return True
        if rest in ("windows", "program files", "program files (x86)", "programdata") or any(
            rest.startswith(p + "/")
            for p in ("windows", "program files", "program files (x86)", "programdata")
        ):
            return True
    try:
        home = Path(os.path.realpath(Path.home()))
    except Exception:
        return False
    if Path(canon_str) == home:
        return True
    home_norm = str(home).replace("\\", "/").rstrip("/")
    for sub in _FORBIDDEN_HOME_SUBDIRS:
        bad_dir = f"{home_norm}/{sub}"
        if sys.platform == "win32":
            if low == bad_dir.lower() or low.startswith(bad_dir.lower() + "/"):
                return True
        elif norm_posix == bad_dir or norm_posix.startswith(bad_dir + "/"):
            return True
    temp_prefixes: list[str] = []
    for tmp_k in ("TEMP", "TMP"):
        tv = os.environ.get(tmp_k, "").strip()
        if tv:
            with contextlib.suppress(OSError):
                tn = os.path.realpath(tv).replace("\\", "/").rstrip("/").lower()
                if tn and tn not in temp_prefixes:
                    temp_prefixes.append(tn)
    for env_k in ("APPDATA", "LOCALAPPDATA", "ProgramData", "SystemRoot"):
        ev = os.environ.get(env_k, "").strip()
        if not ev:
            continue
        with contextlib.suppress(OSError):
            ev_norm = os.path.realpath(ev).replace("\\", "/").rstrip("/").lower()
            if not ev_norm:
                continue
            if low == ev_norm:
                return True
            if low.startswith(ev_norm + "/"):
                if env_k == "LOCALAPPDATA" and (
                    any(low.startswith(tp + "/") for tp in temp_prefixes)
                    or low.startswith(ev_norm + "/temp/")
                ):
                    continue
                return True
    return False


def _is_reparse_or_symlink(lst: os.stat_result) -> bool:
    if stat.S_ISLNK(lst.st_mode):
        return True
    if sys.platform == "win32":
        attrs = int(getattr(lst, "st_file_attributes", 0))
        if attrs & _WIN_REPARSE_POINT_ATTR:
            return True
    return False


def is_case_insensitive_path(path: Path) -> bool:
    """Detect actual filesystem case-insensitivity without assuming all macOS volumes fold case."""
    if sys.platform == "win32":
        return True
    if sys.platform != "darwin":
        return False
    cur = path
    with contextlib.suppress(OSError):
        cur = Path(os.path.realpath(path))
    for cand in (cur, *cur.parents):
        name = cand.name
        if not name or not any("A" <= ch <= "Z" or "a" <= ch <= "z" for ch in name):
            continue
        swapped = cand.with_name(name.swapcase())
        if swapped == cand:
            continue
        try:
            return bool(swapped.exists() and os.path.samefile(cand, swapped))
        except OSError:
            return False
    return False


def _norm_cmp(path_str: str, *, case_insensitive: bool | None = None) -> str:
    if sys.platform == "win32":
        return os.path.normcase(path_str)
    if sys.platform == "darwin":
        nfc = unicodedata.normalize("NFC", path_str)
        fold = (
            case_insensitive
            if case_insensitive is not None
            else is_case_insensitive_path(Path(path_str))
        )
        return nfc.lower() if fold else nfc
    return path_str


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
        self._case_insensitive = is_case_insensitive_path(resolved)
        self._root_str = str(resolved)
        self._root_prefix = (
            self._root_str if self._root_str.endswith(os.sep) else self._root_str + os.sep
        )
        self._root_cmp = _norm_cmp(self._root_str, case_insensitive=self._case_insensitive)
        self._root_prefix_cmp = _norm_cmp(
            self._root_prefix, case_insensitive=self._case_insensitive
        )

    def contains_real_path(self, candidate: str | Path) -> bool:
        """Return True iff the canonicalized path is the workspace root or inside it."""
        real = _norm_cmp(os.path.realpath(candidate), case_insensitive=self._case_insensitive)
        return real == self._root_cmp or real.startswith(self._root_prefix_cmp)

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
        real_cmp = _norm_cmp(real, case_insensitive=self._case_insensitive)
        return (
            real_cmp == self._root_cmp or real_cmp.startswith(self._root_prefix_cmp)
        ) and os.path.exists(real)

    def safe_open_read(
        self,
        rel_path: str,
        *,
        max_bytes: int,
        retries: int = 3,
        verified_dirs: set[str] | None = None,
    ) -> SafeFileRead:
        """Open and read a regular workspace file using O_NOFOLLOW + O_NONBLOCK checks."""
        norm = normalize_relative_path(rel_path)
        parts = norm.split("/")

        # Walk directory components without following symlinks/junctions outside the jail
        current = self.root
        rel_dir_acc = ""
        for segment in parts[:-1]:
            current = current / segment
            rel_dir_acc = f"{rel_dir_acc}/{segment}" if rel_dir_acc else segment
            if verified_dirs is not None and rel_dir_acc in verified_dirs:
                continue
            try:
                lst = os.lstat(current)
            except OSError as exc:
                msg = f"Cannot stat directory component {current}: {exc}"
                raise OSError(exc.errno, msg) from exc
            if _is_reparse_or_symlink(lst):
                raise WorkspaceSecurityError(f"Symlink directory segment disallowed: {norm}")
            if not stat.S_ISDIR(lst.st_mode):
                raise WorkspaceSecurityError(f"Non-directory path component: {norm}")
            if verified_dirs is not None:
                verified_dirs.add(rel_dir_acc)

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

            if _is_reparse_or_symlink(lst):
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
