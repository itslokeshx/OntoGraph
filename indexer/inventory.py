"""Physical working-tree inventory. Repository programs are never loaded."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import stat
import subprocess
from typing import Callable, Iterator

from indexer.languages import language_for_path
from indexer.merkle_sync import IGNORE_DIRS, IGNORE_FILES, IGNORE_SUFFIXES, MAX_FILE_BYTES
from indexer.models import StageError


@dataclass(frozen=True, slots=True)
class Entry:
    path: str
    classification: str
    language: str
    status: str
    reason: str = ""
    digest: str | None = None
    size: int = 0
    tracked: bool = False

    @property
    def source(self) -> bool:
        return self.classification in {"source", "test_source"}


# Encode components individually to preserve directory topology in SQLite TEXT keys.
_BYTE_PREFIX = "~bytes~"


def path_key(path: str) -> str:
    components = []
    for part in path.split("/"):
        raw = os.fsencode(part)
        if part.startswith(_BYTE_PREFIX) or not raw.isascii() and raw.decode("utf8", "replace").encode("utf8") != raw:
            components.append(_BYTE_PREFIX + raw.hex())
        else:
            components.append(part)
    return "/".join(components)


def physical_path(key: str) -> str:
    return "/".join(os.fsdecode(bytes.fromhex(part[len(_BYTE_PREFIX):]))
                    if part.startswith(_BYTE_PREFIX) else part for part in key.split("/"))


def git_files(root: Path) -> tuple[dict[str, str], set[str]]:
    if not (root / ".git").exists():
        return {}, set()
    def run(*args: str) -> list[bytes]:
        command = ["git", "-c", "core.fsmonitor=false", "ls-files", "-z", *args]
        result = subprocess.run(command, cwd=root, capture_output=True, timeout=60)
        if result.returncode:
            raise StageError("inventory", "git ls-files failed")
        return list(filter(None, result.stdout.split(b"\0")))
    tracked = {}
    for item in run("--stage"):
        attrs, name = item.split(b"\t", 1)
        tracked[os.fsdecode(name)] = attrs.split()[0].decode()
    return tracked, {os.fsdecode(p) for p in run("--others", "--ignored", "--exclude-standard")}


def classification(path: str) -> tuple[str, str]:
    p = Path(path)
    config = language_for_path(p)
    if config:
        test = (any(x.lower() in {"test", "tests", "__tests__", "testing"} for x in p.parts)
                or p.stem.startswith("test_") or p.stem.endswith(("_test", ".test", ".spec", "Test")))
        return ("test_source" if test else "source"), config.name
    if p.name in {"Cargo.toml", "go.mod", "package.json", "pyproject.toml", "pom.xml"} or p.name in IGNORE_FILES:
        return "manifest", "text"
    if p.name in {"Makefile", "CMakeLists.txt", "Dockerfile", "build.gradle"}:
        return "build", "text"
    if p.suffix.lower() in {".md", ".rst", ".txt"} or p.name.startswith(("README", "LICENSE")):
        return "documentation", "text"
    if p.suffix.lower() in {".toml", ".yaml", ".yml", ".ini", ".json", ".xml", ".cfg"} or p.name.startswith("."):
        return "configuration", "text"
    return "unsupported", "text"


@contextmanager
def regular_file(root: Path, rel: str) -> Iterator[int]:
    """Open each component relative to a pinned directory, refusing symlinks and devices."""
    parts = Path(rel).parts
    if not parts or Path(rel).is_absolute() or ".." in parts:
        raise ValueError("invalid repository-relative path")
    flags = os.O_RDONLY | os.O_NOFOLLOW
    parent = os.open(root, flags | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=parent)
            os.close(parent)
            parent = child
        fd = os.open(parts[-1], flags | os.O_NONBLOCK, dir_fd=parent)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError("entry is no longer a regular file")
            yield fd
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def read_bytes(root: Path, rel: str) -> bytes:
    with regular_file(root, rel) as fd, os.fdopen(os.dup(fd), "rb") as stream:
        return stream.read()


def discover(root: Path, db: Path, save: Callable[[str, bytes], None] | None = None) -> list[Entry]:
    tracked, ignored = git_files(root)
    entries: list[Entry] = []
    seen: set[str] = set()
    artifacts = {str(base) + suffix for base in (db, root / ".cache.db")
                 for suffix in ("", "-wal", "-shm", "-journal")}
    def record(rel: str, status: str, reason: str = "", digest: str | None = None,
               size: int = 0, kind: str | None = None) -> None:
        seen.add(rel)
        category, language = classification(rel)
        entries.append(Entry(path_key(rel), kind or category, language, status, reason,
                             digest, size, rel in tracked))

    def walk_error(exc: OSError) -> None:
        # The contents of an unreadable directory are unknowable.
        record(os.path.relpath(exc.filename, root), "read_error", type(exc).__name__, kind="directory")

    for folder, dirs, files, folder_fd in os.fwalk(root, onerror=walk_error, follow_symlinks=False):
        base = Path(folder)
        for name in sorted(dirs + files):
            path = base / name
            rel = path.relative_to(root).as_posix()
            if name == ".git" or str(path) in artifacts or (path.parent == db.parent and name.startswith(db.name + ".backup-") and name.endswith(".sqlite")):
                if name in dirs:
                    dirs.remove(name)
                continue
            try:
                st = os.stat(name, dir_fd=folder_fd, follow_symlinks=False)
                if tracked.get(rel) == "160000":
                    record(rel, "excluded", "submodule", kind="submodule")
                elif stat.S_ISLNK(st.st_mode):
                    record(rel, "excluded", "symlink", kind="symlink")
                elif stat.S_ISDIR(st.st_mode):
                    if (path / ".git").exists():
                        record(rel, "excluded", "nested_repository", kind="nested_repository")
                    else:
                        continue
                elif not stat.S_ISREG(st.st_mode):
                    record(rel, "excluded", "special_file")
                elif any(part in IGNORE_DIRS or part in {"third_party", "third-party"} for part in Path(rel).parts):
                    vendor = any(p in {"vendor", "node_modules", "third_party", "third-party"} for p in Path(rel).parts)
                    record(rel, "excluded", "dependency_or_build_directory", kind="vendor" if vendor else "generated")
                elif rel in ignored or name in IGNORE_FILES or name.lower().endswith(IGNORE_SUFFIXES):
                    record(rel, "excluded", "gitignore" if rel in ignored else "filename_policy")
                else:
                    kind, lang = classification(rel)
                    if lang == "text" and st.st_size > MAX_FILE_BYTES:
                        record(rel, "excluded", "large_non_source")
                        continue
                    data = read_bytes(root, rel)
                    if lang == "text" and b"\0" in data[:8192]:
                        record(rel, "excluded", "binary_probe", kind="binary")
                    else:
                        digest = sha256(data).hexdigest()
                        if save:
                            save(digest, data)
                        record(rel, "preserved", digest=digest, size=len(data), kind=kind)
            except OSError as exc:
                record(rel, "read_error", type(exc).__name__)
            if name in dirs:
                dirs.remove(name)
    for rel in tracked.keys() - seen:
        if str(root / rel) not in artifacts:
            record(rel, "absent", "tracked_missing")
    return sorted(entries, key=lambda e: e.path)
