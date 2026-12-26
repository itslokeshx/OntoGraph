"""Deterministic workspace discovery, exclusion policy, and file inventory."""

from __future__ import annotations

import errno
import fnmatch
import os
import posixpath
import re
import stat
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import pathspec

from ontograph.config import (
    DEFAULT_BINARY_EXTENSIONS,
    DEFAULT_GENERATED_SUFFIXES,
    DEFAULT_SENSITIVE_ALLOWLIST,
    DEFAULT_SENSITIVE_GLOBS,
    IndexPolicy,
)
from ontograph.errors import WorkspaceSecurityError
from ontograph.index.hashing import SourceObservation, observe_source_bytes
from ontograph.index.languages import DEFAULT_REGISTRY, LanguageRegistry
from ontograph.workspace import WorkspaceJail, normalize_relative_path


class InventoryStatus(StrEnum):
    INDEXED = "INDEXED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    EXCLUDED = "EXCLUDED"


class EntryKind(StrEnum):
    FILE = "FILE"
    PRUNED_DIR = "PRUNED_DIR"
    SYMLINK = "SYMLINK"
    SPECIAL = "SPECIAL"
    GIT_MISSING = "GIT_MISSING"


class ParseStatus(StrEnum):
    PARSED = "PARSED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


@dataclass(frozen=True, slots=True)
class InventoryEntry:
    """Accounted entry discovered in a workspace."""

    path: str
    entry_kind: EntryKind
    status: InventoryStatus
    reason: str | None = None
    language: str | None = None
    support_level: str | None = None
    size: int = 0
    mtime_ns: int = 0
    sha256: str | None = None
    parse_status: ParseStatus = ParseStatus.NOT_APPLICABLE
    git_tracked: bool = False
    is_binary: bool = False
    encoding: str | None = None
    encoding_reliable: bool = False
    line_ending: str | None = None


@dataclass
class InventoryResult:
    """Complete deterministic workspace inventory with readable source bytes."""

    workspace_root: Path
    policy_version: str
    policy_fingerprint: str
    entries: list[InventoryEntry] = field(default_factory=list)
    contents: dict[str, tuple[bytes, SourceObservation]] = field(default_factory=dict)
    git_repo: bool = False
    git_tracked_count: int = 0
    directories_scanned: int = 0
    files_opened: int = 0
    bytes_read: int = 0
    bytes_hashed: int = 0


_SENSITIVE_RE = re.compile(
    "(?:" + "|".join(fnmatch.translate(p) for p in DEFAULT_SENSITIVE_GLOBS) + ")"
)


def _matches_sensitive(rel_path: str, name: str) -> bool:
    lower_name = name.lower()
    if lower_name in DEFAULT_SENSITIVE_ALLOWLIST:
        return False
    if _SENSITIVE_RE.match(lower_name) is not None:
        return True
    return _SENSITIVE_RE.match(rel_path.lower()) is not None


_LOCALE_DIR_SEGMENTS: tuple[str, ...] = ("/i18n/", "/locales/", "/translations/")
_MANIFEST_JSON_NAMES: frozenset[str] = frozenset(
    {"package.json", "tsconfig.json", "jsconfig.json"}
)
_MAX_DATA_JSON_BYTES = 32_768


def _matches_generated(name: str, policy: IndexPolicy) -> bool:
    if not policy.exclude_minified:
        return False
    lower = name.lower()
    return any(lower.endswith(suffix) for suffix in DEFAULT_GENERATED_SUFFIXES)


def _excluded_asset_or_locale_reason(
    rel_path: str, name: str, size: int | None = None
) -> str | None:
    low_name = name.lower()
    ext = posixpath.splitext(low_name)[1]
    if ext in (".svg", ".lock", ".map"):
        return "non_code_asset"
    if ext == ".json" and low_name not in _MANIFEST_JSON_NAMES:
        low_path = f"/{rel_path.lower()}"
        if any(seg in low_path for seg in _LOCALE_DIR_SEGMENTS):
            return "locale_json"
        if size is not None and size > _MAX_DATA_JSON_BYTES:
            return "large_json_blob"
    return None


def _git_tracked_paths(root: Path) -> tuple[bool, set[str]]:
    """Return (is_git_repo, tracked_paths) using read-only git ls-files when available."""
    git_marker = root / ".git"
    if not git_marker.exists():
        return False, set()
    try:
        out = subprocess.check_output(
            ["git", "ls-files", "-z"],
            cwd=root,
            stderr=subprocess.DEVNULL,
            timeout=60,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return False, set()

    tracked: set[str] = set()
    for raw in out.split(b"\x00"):
        if not raw:
            continue
        decoded = raw.decode("utf-8", "surrogateescape")
        try:
            tracked.add(normalize_relative_path(decoded))
        except WorkspaceSecurityError:
            continue
    return True, tracked


def _is_explicitly_allowed(rel_path: str, policy: IndexPolicy) -> bool:
    if not policy.allow_paths:
        return False
    for allowed in policy.allow_paths:
        norm = allowed.strip("/")
        if rel_path == norm or rel_path.startswith(norm + "/"):
            return True
    return False


_GITIGNORE_LOCK = threading.Lock()
_GITIGNORE_CACHE: OrderedDict[str, tuple[int, int, pathspec.GitIgnoreSpec]] = OrderedDict()
_GITIGNORE_CACHE_MAX = 2048


def _load_dir_gitignore(dir_path: Path) -> pathspec.GitIgnoreSpec | None:
    gi = dir_path / ".gitignore"
    try:
        st = gi.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    key = str(gi)
    with _GITIGNORE_LOCK:
        cached = _GITIGNORE_CACHE.get(key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            _GITIGNORE_CACHE.move_to_end(key)
            return cached[2]
    try:
        lines = gi.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    spec = pathspec.GitIgnoreSpec.from_lines(lines)
    with _GITIGNORE_LOCK:
        while len(_GITIGNORE_CACHE) >= _GITIGNORE_CACHE_MAX and key not in _GITIGNORE_CACHE:
            _GITIGNORE_CACHE.popitem(last=False)
        _GITIGNORE_CACHE[key] = (st.st_mtime_ns, st.st_size, spec)
        _GITIGNORE_CACHE.move_to_end(key)
    return spec


def _is_ignored(
    rel_path: str,
    is_dir: bool,
    ignore_stack: list[tuple[str, pathspec.GitIgnoreSpec]],
) -> bool:
    target = rel_path + "/" if is_dir else rel_path
    for prefix, spec in ignore_stack:
        if prefix:
            if not (rel_path == prefix or rel_path.startswith(prefix + "/")):
                continue
            sub = target[len(prefix) + 1 :]
        else:
            sub = target
        if spec.match_file(sub):
            return True
    return False


def is_path_excluded_for_delta(
    root: Path,
    rel_path: str,
    policy: IndexPolicy,
    *,
    is_tracked: bool = False,
    file_size: int | None = None,
) -> tuple[bool, str | None]:
    """Apply directory/sensitive/hidden/gitignore/binary/minified checks to a delta path."""
    parts = rel_path.split("/")
    name = parts[-1]
    if _matches_sensitive(rel_path, name):
        return True, "sensitive_file"
    allowed = _is_explicitly_allowed(rel_path, policy)
    if not allowed:
        acc = ""
        for seg in parts[:-1]:
            acc = f"{acc}/{seg}" if acc else seg
            if seg == ".git":
                return True, "git_internals"
            if seg in policy.excluded_dirs:
                return True, f"excluded_dir:{seg}"
            if policy.exclude_build_dirs and seg in policy.build_dirs:
                return True, f"build_dir:{seg}"
            if not policy.include_hidden and seg.startswith("."):
                return True, "hidden_dir"
    if not allowed and not is_tracked:
        if (
            not policy.include_hidden
            and name.startswith(".")
            and name.lower() not in DEFAULT_SENSITIVE_ALLOWLIST
            and name.lower() != ".gitignore"
        ):
            return True, "hidden_file"
        if policy.respect_gitignore:
            stack: list[tuple[str, pathspec.GitIgnoreSpec]] = []
            parent = root
            for i, seg in enumerate(parts):
                spec = _load_dir_gitignore(parent)
                if spec is not None:
                    stack.append(("/".join(parts[:i]), spec))
                if i + 1 < len(parts):
                    dir_rel = "/".join(parts[: i + 1])
                    if not allowed and _is_ignored(dir_rel, True, stack):
                        return True, "gitignore"
                    parent = parent / seg
            if _is_ignored(rel_path, False, stack):
                return True, "gitignore"
    if not allowed and _matches_generated(name, policy):
        return True, "generated_minified"
    if not allowed:
        asset_reason = _excluded_asset_or_locale_reason(rel_path, name, size=file_size)
        if asset_reason is not None:
            return True, asset_reason
    if not allowed and any(
        fnmatch.fnmatch(rel_path, g) or fnmatch.fnmatch(name, g)
        for g in policy.extra_exclude_globs
    ):
        return True, "policy_glob"
    ext = posixpath.splitext(name.lower())[1]
    if ext in DEFAULT_BINARY_EXTENSIONS:
        return True, "binary_extension"
    return False, None


def require_visible_source(root: Path, rel_path: str) -> None:
    norm = rel_path.replace("\\", "/")
    parts = norm.split("/")
    reason = "Source unavailable or excluded. Refresh the index."
    if root.is_symlink() or any(p in ("", ".", "..") for p in parts):
        raise WorkspaceSecurityError(reason)
    if len(norm) >= 2 and norm[1] == ":":
        raise WorkspaceSecurityError(reason)
    stack = []
    parent = root
    for i, part in enumerate(parts):
        spec = _load_dir_gitignore(parent)
        if spec is not None:
            stack.append(("/".join(parts[:i]), spec))
        parent = parent / part
        path = "/".join(parts[: i + 1])
        if (
            parent.is_symlink()
            or _matches_sensitive(path, part)
            or _is_ignored(path, i + 1 < len(parts), stack)
        ):
            raise WorkspaceSecurityError(reason)
    if not parent.is_file():
        raise WorkspaceSecurityError(reason)


_RETAIN_ALWAYS_FILENAMES: frozenset[str] = frozenset(
    {"package.json", "tsconfig.json", "jsconfig.json", "pyproject.toml", "go.mod", "Cargo.toml"}
)


def is_minified_content(data: bytes) -> bool:
    """Detect structurally minified/bundled files via avg line length > 200 over first 4 KiB."""
    sample = data[:4096]
    if len(sample) < 512:
        return False
    lines = sample.splitlines()
    return (len(sample) / max(1, len(lines))) > 200.0


def discover_inventory(
    workspace: str | Path | WorkspaceJail,
    policy: IndexPolicy | None = None,
    registry: LanguageRegistry = DEFAULT_REGISTRY,
    *,
    cache_dir: Path | None = None,
    known_hints: dict[str, tuple[int, int, str, str, bool, str]] | None = None,
    retain_contents_max_bytes: int | None = None,
    retain_text: bool = True,
    progress_callback: Callable[[int, int], None] | None = None,
    racy_cutoff_ns: int | None = None,
) -> InventoryResult:
    """Walk the workspace deterministically and account for every discovered entry."""
    pol = policy or IndexPolicy()
    jail = workspace if isinstance(workspace, WorkspaceJail) else WorkspaceJail(workspace)
    is_git_repo, git_tracked = _git_tracked_paths(jail.root)
    tracked_dirs: set[str] = set()
    for tp in git_tracked:
        idx = tp.rfind("/")
        while idx > 0:
            d_pref = tp[:idx]
            if d_pref in tracked_dirs:
                break
            tracked_dirs.add(d_pref)
            idx = d_pref.rfind("/")

    real_cache = os.path.realpath(cache_dir) if cache_dir is not None else None
    real_root = os.path.realpath(jail.root)
    cache_cmp = (
        os.path.normcase(real_cache) if (real_cache and sys.platform == "win32") else real_cache
    )
    root_cmp = os.path.normcase(real_root) if sys.platform == "win32" else real_root
    root_pref_cmp = root_cmp if root_cmp.endswith(os.sep) else root_cmp + os.sep
    cache_inside_root = bool(cache_cmp and cache_cmp.startswith(root_pref_cmp))

    seen_real_dirs: set[tuple[int, int] | str] = set()
    try:
        root_st = os.stat(jail.root)
        if root_st.st_ino != 0:
            seen_real_dirs.add((root_st.st_dev, root_st.st_ino))
        else:
            seen_real_dirs.add(os.path.normcase(real_root))
    except OSError:
        pass

    entries: list[InventoryEntry] = []
    contents: dict[str, tuple[bytes, SourceObservation]] = {}
    retained_bytes = 0
    seen_paths: set[str] = set()
    pruned_dirs: set[str] = set()
    verified_dirs: set[str] = set()
    dirs_scanned = 0
    files_opened = 0
    bytes_read = 0
    bytes_hashed = 0
    last_prog_ts = time.perf_counter()
    discovered_count = 0

    def walk_dir(
        abs_dir: Path,
        rel_dir: str,
        ignore_stack: list[tuple[str, pathspec.GitIgnoreSpec]],
    ) -> None:
        nonlocal dirs_scanned, files_opened, bytes_read, bytes_hashed, retained_bytes
        nonlocal last_prog_ts, discovered_count
        dirs_scanned += 1
        local_stack = ignore_stack
        if pol.respect_gitignore:
            spec = _load_dir_gitignore(abs_dir)
            if spec is not None:
                local_stack = [*ignore_stack, (rel_dir, spec)]

        try:
            with os.scandir(abs_dir) as scan_it:
                dir_items = sorted(scan_it, key=lambda d: d.name)
        except PermissionError:
            if rel_dir:
                pruned_dirs.add(rel_dir)
                entries.append(
                    InventoryEntry(
                        path=rel_dir,
                        entry_kind=EntryKind.PRUNED_DIR,
                        status=InventoryStatus.FAILED,
                        reason="permission_denied",
                    )
                )
            return
        except OSError as exc:
            if rel_dir:
                pruned_dirs.add(rel_dir)
                entries.append(
                    InventoryEntry(
                        path=rel_dir,
                        entry_kind=EntryKind.PRUNED_DIR,
                        status=InventoryStatus.FAILED,
                        reason=f"scan_error:{exc.errno}",
                    )
                )
            return

        if rel_dir:
            verified_dirs.add(rel_dir)

        for dirent in dir_items:
            name = dirent.name
            rel_path = f"{rel_dir}/{name}" if rel_dir else name
            seen_paths.add(rel_path)

            try:
                lst = dirent.stat(follow_symlinks=False)
            except FileNotFoundError:
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.FAILED,
                        reason="missing_during_scan",
                    )
                )
                continue
            except PermissionError:
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.FAILED,
                        reason="permission_denied",
                    )
                )
                continue
            except OSError as exc:
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.FAILED,
                        reason=f"stat_error:{exc.errno}",
                    )
                )
                continue

            mode = lst.st_mode

            # Symlinks and Windows reparse points are never blindly followed during indexing.
            is_reparse = stat.S_ISLNK(mode) or (
                sys.platform == "win32"
                and bool(int(getattr(lst, "st_file_attributes", 0)) & 0x0400)
            )
            if is_reparse:
                if not jail.is_symlink_inside(Path(dirent.path)):
                    reason = "symlink_outside_workspace"
                    try:
                        os.stat(dirent.path)
                    except FileNotFoundError:
                        reason = "broken_symlink"
                    except OSError as exc:
                        if exc.errno == errno.ELOOP:
                            reason = "cyclic_symlink"
                    entries.append(
                        InventoryEntry(
                            path=rel_path,
                            entry_kind=EntryKind.SYMLINK,
                            status=InventoryStatus.EXCLUDED,
                            reason=reason,
                        )
                    )
                else:
                    entries.append(
                        InventoryEntry(
                            path=rel_path,
                            entry_kind=EntryKind.SYMLINK,
                            status=InventoryStatus.EXCLUDED,
                            reason="symlink_not_followed",
                        )
                    )
                continue

            if stat.S_ISDIR(mode):
                if cache_inside_root:
                    d_real = os.path.realpath(dirent.path)
                    d_cmp = os.path.normcase(d_real) if sys.platform == "win32" else d_real
                    if d_cmp == cache_cmp:
                        pruned_dirs.add(rel_path)
                        entries.append(
                            InventoryEntry(
                                path=rel_path,
                                entry_kind=EntryKind.PRUNED_DIR,
                                status=InventoryStatus.EXCLUDED,
                                reason="ontograph_cache_dir",
                            )
                        )
                        continue

                if name == ".git":
                    pruned_dirs.add(rel_path)
                    reason = "git_internals" if rel_dir == "" else "nested_repo_or_submodule"
                    entries.append(
                        InventoryEntry(
                            path=rel_path,
                            entry_kind=EntryKind.PRUNED_DIR,
                            status=InventoryStatus.EXCLUDED,
                            reason=reason,
                        )
                    )
                    continue

                if os.path.lexists(os.path.join(dirent.path, ".git")):
                    pruned_dirs.add(rel_path)
                    entries.append(
                        InventoryEntry(
                            path=rel_path,
                            entry_kind=EntryKind.PRUNED_DIR,
                            status=InventoryStatus.EXCLUDED,
                            reason="nested_repo_or_submodule",
                        )
                    )
                    continue

                allowed = _is_explicitly_allowed(rel_path, pol)
                if not allowed:
                    if name in pol.excluded_dirs:
                        pruned_dirs.add(rel_path)
                        entries.append(
                            InventoryEntry(
                                path=rel_path,
                                entry_kind=EntryKind.PRUNED_DIR,
                                status=InventoryStatus.EXCLUDED,
                                reason=f"excluded_dir:{name}",
                            )
                        )
                        continue
                    if pol.exclude_build_dirs and name in pol.build_dirs:
                        pruned_dirs.add(rel_path)
                        entries.append(
                            InventoryEntry(
                                path=rel_path,
                                entry_kind=EntryKind.PRUNED_DIR,
                                status=InventoryStatus.EXCLUDED,
                                reason=f"build_dir:{name}",
                            )
                        )
                        continue
                    if not pol.include_hidden and name.startswith("."):
                        pruned_dirs.add(rel_path)
                        entries.append(
                            InventoryEntry(
                                path=rel_path,
                                entry_kind=EntryKind.PRUNED_DIR,
                                status=InventoryStatus.EXCLUDED,
                                reason="hidden_dir",
                            )
                        )
                        continue
                    if (
                        pol.respect_gitignore
                        and _is_ignored(rel_path, True, local_stack)
                        and rel_path not in tracked_dirs
                    ):
                        pruned_dirs.add(rel_path)
                        entries.append(
                            InventoryEntry(
                                path=rel_path,
                                entry_kind=EntryKind.PRUNED_DIR,
                                status=InventoryStatus.EXCLUDED,
                                reason="gitignore",
                            )
                        )
                        continue

                dir_key: tuple[int, int] | str
                if lst.st_ino != 0:
                    dir_key = (lst.st_dev, lst.st_ino)
                else:
                    try:
                        full_st = os.stat(dirent.path)
                        dir_key = (
                            (full_st.st_dev, full_st.st_ino)
                            if full_st.st_ino != 0
                            else os.path.normcase(os.path.realpath(dirent.path))
                        )
                    except OSError:
                        dir_key = os.path.normcase(os.path.realpath(dirent.path))
                if dir_key in seen_real_dirs:
                    pruned_dirs.add(rel_path)
                    entries.append(
                        InventoryEntry(
                            path=rel_path,
                            entry_kind=EntryKind.PRUNED_DIR,
                            status=InventoryStatus.EXCLUDED,
                            reason="cyclic_dir",
                        )
                    )
                    continue
                seen_real_dirs.add(dir_key)
                walk_dir(Path(dirent.path), rel_path, local_stack)
                continue

            if not stat.S_ISREG(mode):
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        entry_kind=EntryKind.SPECIAL,
                        status=InventoryStatus.EXCLUDED,
                        reason="special_file",
                    )
                )
                continue

            # Regular file checks
            tracked = rel_path in git_tracked
            spec_lang = registry.detect(rel_path)
            lang_id = spec_lang.language_id if spec_lang else None
            support_lvl = spec_lang.support_level if spec_lang else None

            if _matches_sensitive(rel_path, name):
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.EXCLUDED,
                        reason="sensitive_file",
                        language=lang_id,
                        support_level=support_lvl,
                        size=lst.st_size,
                        mtime_ns=lst.st_mtime_ns,
                        git_tracked=tracked,
                    )
                )
                continue

            allowed = _is_explicitly_allowed(rel_path, pol)
            if not allowed and not tracked:
                if (
                    not pol.include_hidden
                    and name.startswith(".")
                    and name.lower() not in DEFAULT_SENSITIVE_ALLOWLIST
                    and name.lower() != ".gitignore"
                ):
                    entries.append(
                        InventoryEntry(
                            path=rel_path,
                            entry_kind=EntryKind.FILE,
                            status=InventoryStatus.EXCLUDED,
                            reason="hidden_file",
                            language=lang_id,
                            support_level=support_lvl,
                            size=lst.st_size,
                            mtime_ns=lst.st_mtime_ns,
                            git_tracked=tracked,
                        )
                    )
                    continue
                if pol.respect_gitignore and _is_ignored(rel_path, False, local_stack):
                    entries.append(
                        InventoryEntry(
                            path=rel_path,
                            entry_kind=EntryKind.FILE,
                            status=InventoryStatus.EXCLUDED,
                            reason="gitignore",
                            language=lang_id,
                            support_level=support_lvl,
                            size=lst.st_size,
                            mtime_ns=lst.st_mtime_ns,
                            git_tracked=tracked,
                        )
                    )
                    continue

            if not allowed and _matches_generated(name, pol):
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.EXCLUDED,
                        reason="generated_minified",
                        language=lang_id,
                        support_level=support_lvl,
                        size=lst.st_size,
                        mtime_ns=lst.st_mtime_ns,
                        git_tracked=tracked,
                    )
                )
                continue

            if not allowed:
                asset_reason = _excluded_asset_or_locale_reason(rel_path, name, size=lst.st_size)
                if asset_reason is not None:
                    entries.append(
                        InventoryEntry(
                            path=rel_path,
                            entry_kind=EntryKind.FILE,
                            status=InventoryStatus.EXCLUDED,
                            reason=asset_reason,
                            language=lang_id,
                            support_level=support_lvl,
                            size=lst.st_size,
                            mtime_ns=lst.st_mtime_ns,
                            git_tracked=tracked,
                            is_binary=(asset_reason == "non_code_asset"),
                        )
                    )
                    continue

            if not allowed and any(
                fnmatch.fnmatch(rel_path, g) or fnmatch.fnmatch(name, g)
                for g in pol.extra_exclude_globs
            ):
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.EXCLUDED,
                        reason="policy_glob",
                        language=lang_id,
                        support_level=support_lvl,
                        size=lst.st_size,
                        mtime_ns=lst.st_mtime_ns,
                        git_tracked=tracked,
                    )
                )
                continue

            ext = posixpath.splitext(name.lower())[1]
            if ext in DEFAULT_BINARY_EXTENSIONS:
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.EXCLUDED,
                        reason="binary_extension",
                        language=lang_id,
                        support_level=support_lvl,
                        size=lst.st_size,
                        mtime_ns=lst.st_mtime_ns,
                        git_tracked=tracked,
                        is_binary=True,
                    )
                )
                continue

            if lst.st_size > pol.max_file_bytes:
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.EXCLUDED,
                        reason="oversized_file",
                        language=lang_id,
                        support_level=support_lvl,
                        size=lst.st_size,
                        mtime_ns=lst.st_mtime_ns,
                        git_tracked=tracked,
                    )
                )
                continue

            # Fast path when caller supplies verified (size, mtime_ns, sha256) hints
            # Guard against racily-clean same-tick mutations/reverts using racy_cutoff_ns.
            if known_hints is not None and rel_path in known_hints:
                h_size, h_mtime, h_sha, h_enc, h_rel, h_le = known_hints[rel_path]
                is_racily_clean = racy_cutoff_ns is not None and lst.st_mtime_ns >= racy_cutoff_ns
                if lst.st_size == h_size and lst.st_mtime_ns == h_mtime and not is_racily_clean:
                    entries.append(
                        InventoryEntry(
                            path=rel_path,
                            entry_kind=EntryKind.FILE,
                            status=InventoryStatus.INDEXED,
                            reason=None,
                            language=lang_id or "text",
                            support_level=support_lvl or "C",
                            size=h_size,
                            mtime_ns=h_mtime,
                            sha256=h_sha,
                            parse_status=ParseStatus.NOT_APPLICABLE,
                            git_tracked=tracked,
                            is_binary=False,
                            encoding=h_enc,
                            encoding_reliable=h_rel,
                            line_ending=h_le,
                        )
                    )
                    discovered_count += 1
                    if progress_callback is not None and (
                        discovered_count % 256 == 0
                        or (time.perf_counter() - last_prog_ts) >= 0.25
                    ):
                        last_prog_ts = time.perf_counter()
                        progress_callback(discovered_count, files_opened)
                    continue

            try:
                safe = jail.safe_open_read(
                    rel_path,
                    max_bytes=pol.max_file_bytes,
                    retries=pol.read_retries,
                    verified_dirs=verified_dirs,
                )
                files_opened += 1
                bytes_read += len(safe.data)
            except ValueError as exc:
                if str(exc).startswith("oversized_file"):
                    entries.append(
                        InventoryEntry(
                            path=rel_path,
                            entry_kind=EntryKind.FILE,
                            status=InventoryStatus.EXCLUDED,
                            reason="oversized_file",
                            language=lang_id,
                            support_level=support_lvl,
                            size=lst.st_size,
                            mtime_ns=lst.st_mtime_ns,
                            git_tracked=tracked,
                        )
                    )
                    continue
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.FAILED,
                        reason=f"read_error:{exc}",
                        language=lang_id,
                        support_level=support_lvl,
                        size=lst.st_size,
                        mtime_ns=lst.st_mtime_ns,
                        git_tracked=tracked,
                    )
                )
                continue
            except PermissionError:
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.FAILED,
                        reason="permission_denied",
                        language=lang_id,
                        support_level=support_lvl,
                        size=lst.st_size,
                        mtime_ns=lst.st_mtime_ns,
                        git_tracked=tracked,
                    )
                )
                continue
            except FileNotFoundError:
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.FAILED,
                        reason="missing_during_read",
                        language=lang_id,
                        support_level=support_lvl,
                        git_tracked=tracked,
                    )
                )
                continue
            except OSError as exc:
                reason = (
                    "unstable_during_read"
                    if exc.errno == errno.EAGAIN
                    else f"read_error:{exc.errno}"
                )
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.FAILED,
                        reason=reason,
                        language=lang_id,
                        support_level=support_lvl,
                        size=lst.st_size,
                        mtime_ns=lst.st_mtime_ns,
                        git_tracked=tracked,
                    )
                )
                continue

            obs = observe_source_bytes(safe.data, retain_text=retain_text)
            bytes_hashed += len(safe.data)
            if obs.is_binary:
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.EXCLUDED,
                        reason="binary_content",
                        language=lang_id,
                        support_level=support_lvl,
                        size=safe.size,
                        mtime_ns=safe.mtime_ns,
                        sha256=obs.sha256,
                        git_tracked=tracked,
                        is_binary=True,
                        encoding=obs.encoding,
                        encoding_reliable=False,
                        line_ending=obs.line_ending,
                    )
                )
                continue

            if (
                not allowed
                and name not in _RETAIN_ALWAYS_FILENAMES
                and is_minified_content(safe.data)
            ):
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.EXCLUDED,
                        reason="generated_minified",
                        language=lang_id,
                        support_level=support_lvl,
                        size=safe.size,
                        mtime_ns=safe.mtime_ns,
                        sha256=obs.sha256,
                        git_tracked=tracked,
                        is_binary=False,
                        encoding=obs.encoding,
                        encoding_reliable=obs.encoding_reliable,
                        line_ending=obs.line_ending,
                    )
                )
                continue

            if (
                retain_contents_max_bytes is None
                or name in _RETAIN_ALWAYS_FILENAMES
                or retained_bytes + len(safe.data) <= retain_contents_max_bytes
            ):
                contents[rel_path] = (safe.data, obs)
                retained_bytes += len(safe.data)
            entries.append(
                InventoryEntry(
                    path=rel_path,
                    entry_kind=EntryKind.FILE,
                    status=InventoryStatus.INDEXED,
                    reason=None,
                    language=lang_id or "text",
                    support_level=support_lvl or "C",
                    size=safe.size,
                    mtime_ns=safe.mtime_ns,
                    sha256=obs.sha256,
                    parse_status=ParseStatus.NOT_APPLICABLE,
                    git_tracked=tracked,
                    is_binary=False,
                    encoding=obs.encoding,
                    encoding_reliable=obs.encoding_reliable,
                    line_ending=obs.line_ending,
                )
            )
            discovered_count += 1
            if progress_callback is not None and (
                discovered_count % 256 == 0 or (time.perf_counter() - last_prog_ts) >= 0.25
            ):
                last_prog_ts = time.perf_counter()
                progress_callback(discovered_count, files_opened)

    walk_dir(jail.root, "", [])

    def _under_pruned(tp: str) -> bool:
        idx = tp.rfind("/")
        while idx > 0:
            pref = tp[:idx]
            if pref in pruned_dirs:
                return True
            idx = pref.rfind("/")
        return False

    # Account for git-tracked paths that were missing on disk unless pruned under a known dir
    for tracked_path in sorted(git_tracked):
        if tracked_path not in seen_paths and not _under_pruned(tracked_path):
            entries.append(
                InventoryEntry(
                    path=tracked_path,
                    entry_kind=EntryKind.GIT_MISSING,
                    status=InventoryStatus.FAILED,
                    reason="tracked_missing_from_working_tree",
                    git_tracked=True,
                )
            )

    entries.sort(key=lambda e: e.path)
    return InventoryResult(
        workspace_root=jail.root,
        policy_version=pol.policy_version,
        policy_fingerprint=pol.policy_fingerprint(),
        entries=entries,
        contents=contents,
        git_repo=is_git_repo,
        git_tracked_count=len(git_tracked),
        directories_scanned=dirs_scanned,
        files_opened=files_opened,
        bytes_read=bytes_read,
        bytes_hashed=bytes_hashed,
    )


def inventory(
    workspace: str | Path | WorkspaceJail,
    policy: IndexPolicy | None = None,
    *,
    cache_dir: Path | None = None,
) -> InventoryResult:
    """Public helper matching the Phase 1 contract interface."""
    return discover_inventory(workspace, policy=policy, cache_dir=cache_dir)
