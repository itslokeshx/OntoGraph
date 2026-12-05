from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import hashlib
import logging
import os
from pathlib import Path, PurePosixPath
import stat
import subprocess
from typing import Mapping, Sequence

from indexer.languages import TEXT_LANGUAGE, language_for_path
from indexer.models import ScanEntry, StoredFile, SyncDiff

logger = logging.getLogger(__name__)

MAX_FILE_BYTES = 1_048_576
BINARY_PROBE_BYTES = 8192
HASH_CHUNK_BYTES = 65536

IGNORE_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        "dist",
        "build",
        "target",
        "vendor",
        ".idea",
        ".vscode",
        ".tox",
        ".mypy_cache",
        ".pytest_cache",
        ".next",
        ".nuxt",
        "coverage",
    }
)

IGNORE_FILES: frozenset[str] = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "Cargo.lock",
        "composer.lock",
    }
)

IGNORE_SUFFIXES: tuple[str, ...] = (".min.js", ".min.css", ".map")


@dataclass(slots=True)
class ScanOutcome:
    entries: list[ScanEntry]
    skipped: int
    warnings: list[str]


def _excluded_db_paths(repo_resolved: Path, db_path: Path | None) -> set[str]:
    excluded: set[str] = set()
    targets: list[Path] = [repo_resolved / ".cache.db"]
    if db_path is not None:
        targets.append(db_path.resolve())
    for base in targets:
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(f"{base}{suffix}")
            try:
                rel = candidate.relative_to(repo_resolved).as_posix()
                excluded.add(rel)
            except ValueError:
                continue
    return excluded


def _is_ignored_rel(rel_posix: str, excluded_db: set[str]) -> bool:
    if not rel_posix or rel_posix in excluded_db:
        return True
    parts = PurePosixPath(rel_posix).parts
    for part in parts[:-1]:
        if part in IGNORE_DIRS:
            return True
    name = parts[-1]
    if name in IGNORE_DIRS or name in IGNORE_FILES:
        return True
    lower = name.lower()
    return any(lower.endswith(sfx) for sfx in IGNORE_SUFFIXES)


def _git_ls_files(repo_root: Path) -> list[str] | None:
    try:
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if top.returncode != 0:
            return None
        if Path(top.stdout.strip()).resolve() != repo_root.resolve():
            return None
        proc = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=repo_root,
            capture_output=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            return None
        raw_items = proc.stdout.split(b"\x00")
        return [
            item.decode("utf-8", errors="surrogateescape")
            for item in raw_items
            if item
        ]
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("git ls-files unavailable for %s: %s", repo_root, exc)
        return None


def _walk_files(repo_root: Path) -> list[str]:
    found: list[str] = []
    for root, dirs, files in os.walk(repo_root, topdown=True, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in IGNORE_DIRS)
        root_path = Path(root)
        rel_dir = root_path.relative_to(repo_root)
        for fname in sorted(files):
            rel = (rel_dir / fname).as_posix() if rel_dir != Path(".") else fname
            found.append(rel)
    return found


def _is_binary_file(path: Path) -> bool:
    with path.open("rb") as handle:
        head = handle.read(BINARY_PROBE_BYTES)
    return b"\x00" in head


def _validate_candidate(
    repo_root: Path,
    repo_resolved: Path,
    rel_posix: str,
    max_bytes: int,
) -> tuple[os.stat_result | None, bool, str | None]:
    full = repo_root / rel_posix
    try:
        lst = os.lstat(full)
    except FileNotFoundError:
        return None, False, None
    except OSError as exc:
        return None, True, f"unreadable {rel_posix}: {exc}"

    if stat.S_ISLNK(lst.st_mode):
        try:
            target = full.resolve(strict=True)
        except (OSError, RuntimeError):
            return None, True, f"broken or cyclic symlink skipped: {rel_posix}"
        if not target.is_relative_to(repo_resolved):
            return None, True, f"external symlink skipped: {rel_posix}"
        try:
            st = os.stat(target)
        except OSError as exc:
            return None, True, f"unreadable symlink {rel_posix}: {exc}"
        if not stat.S_ISREG(st.st_mode):
            return None, True, None
    elif stat.S_ISREG(lst.st_mode):
        st = lst
    else:
        return None, False, None

    if st.st_size > max_bytes:
        return None, True, f"oversize file skipped ({st.st_size} bytes): {rel_posix}"

    try:
        if _is_binary_file(full):
            return None, True, None
    except OSError as exc:
        return None, True, f"unreadable {rel_posix}: {exc}"

    return st, False, None


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(HASH_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _collect_candidates(
    repo_root: Path,
    db_path: Path | None,
) -> list[str]:
    repo_resolved = repo_root.resolve()
    excluded_db = _excluded_db_paths(repo_resolved, db_path)
    raw = _git_ls_files(repo_root)
    if raw is None:
        raw = _walk_files(repo_root)
    seen: set[str] = set()
    kept: list[str] = []
    for item in raw:
        norm = item.replace("\\", "/")
        if norm in seen or _is_ignored_rel(norm, excluded_db):
            continue
        seen.add(norm)
        kept.append(norm)
    kept.sort()
    return kept


def list_repo_files(
    repo_root: Path,
    db_path: Path | None = None,
    max_bytes: int = MAX_FILE_BYTES,
) -> list[str]:
    repo_resolved = repo_root.resolve()
    candidates = _collect_candidates(repo_root, db_path)
    result: list[str] = []
    for rel in candidates:
        st, _skipped, _warn = _validate_candidate(repo_root, repo_resolved, rel, max_bytes)
        if st is not None:
            result.append(rel)
    return result


def scan_with_stats(
    repo_root: Path,
    previous: Mapping[str, StoredFile],
    db_path: Path | None = None,
    force_hash: bool = False,
    max_bytes: int = MAX_FILE_BYTES,
) -> ScanOutcome:
    repo_resolved = repo_root.resolve()
    candidates = _collect_candidates(repo_root, db_path)
    entries: list[ScanEntry] = []
    skipped = 0
    warnings: list[str] = []

    for rel in candidates:
        st, was_skipped, warn = _validate_candidate(repo_root, repo_resolved, rel, max_bytes)
        if warn:
            warnings.append(warn)
            logger.debug("%s", warn)
        if st is None:
            if was_skipped:
                skipped += 1
            continue

        prev = previous.get(rel)
        if (
            not force_hash
            and prev is not None
            and prev.size_bytes == st.st_size
            and prev.mtime_ns == st.st_mtime_ns
        ):
            sha = prev.sha256
        else:
            try:
                sha = _hash_file(repo_root / rel)
            except OSError as exc:
                skipped += 1
                msg = f"hash failed for {rel}: {exc}"
                warnings.append(msg)
                logger.warning("%s", msg)
                continue

        cfg = language_for_path(rel) or TEXT_LANGUAGE
        entries.append(
            ScanEntry(
                path=rel,
                size_bytes=st.st_size,
                mtime_ns=st.st_mtime_ns,
                sha256=sha,
                language=cfg.name,
                tier=cfg.tier,
            )
        )

    return ScanOutcome(entries=entries, skipped=skipped, warnings=warnings)


def scan(
    repo_root: Path,
    previous: Mapping[str, StoredFile],
    db_path: Path | None = None,
    force_hash: bool = False,
    max_bytes: int = MAX_FILE_BYTES,
) -> list[ScanEntry]:
    return scan_with_stats(
        repo_root=repo_root,
        previous=previous,
        db_path=db_path,
        force_hash=force_hash,
        max_bytes=max_bytes,
    ).entries


def compute_merkle(entries: Sequence[ScanEntry]) -> dict[str, tuple[bool, str]]:
    nodes: dict[str, tuple[bool, str]] = {}
    dir_children: dict[str, set[str]] = defaultdict(set)
    dir_children[""] = set()

    for entry in sorted(entries, key=lambda e: e.path):
        nodes[entry.path] = (False, entry.sha256)
        parts = PurePosixPath(entry.path).parts
        for depth in range(len(parts) - 1, 0, -1):
            parent = "/".join(parts[:depth])
            child = "/".join(parts[: depth + 1])
            dir_children[parent].add(child)
        dir_children[""].add(parts[0])

    dirs_ordered = sorted(
        dir_children.keys(),
        key=lambda p: (0 if p == "" else p.count("/") + 1, p),
        reverse=True,
    )
    for dpath in dirs_ordered:
        digest = hashlib.sha256()
        for child_path in sorted(dir_children[dpath]):
            name = child_path.rsplit("/", 1)[-1]
            child_hash = nodes[child_path][1]
            digest.update(f"{name}\0{child_hash}\n".encode("utf-8"))
        nodes[dpath] = (True, digest.hexdigest())

    return nodes


def diff(
    new_entries: Sequence[ScanEntry],
    stored_files: Mapping[str, StoredFile],
) -> SyncDiff:
    new_map = {e.path: e for e in new_entries}
    added: list[str] = []
    modified: list[str] = []
    deleted: list[str] = []
    unchanged = 0

    for path in sorted(new_map):
        prev = stored_files.get(path)
        if prev is None:
            added.append(path)
        elif prev.sha256 != new_map[path].sha256:
            modified.append(path)
        else:
            unchanged += 1

    for path in sorted(stored_files):
        if path not in new_map:
            deleted.append(path)

    return SyncDiff(
        added=added,
        modified=modified,
        deleted=deleted,
        unchanged_count=unchanged,
    )
