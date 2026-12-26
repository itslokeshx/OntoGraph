"""Configuration, cache paths, and indexing policy for OntoGraph."""

from __future__ import annotations

import hashlib
import os
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA_VERSION = 2
OGCSR_FORMAT_VERSION = 1
POLICY_VERSION = "1.1.1"

DEFAULT_EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".hypothesis",
        ".tox",
        ".nox",
        ".next",
        ".nuxt",
        ".svelte-kit",
        ".turbo",
        ".parcel-cache",
        ".cache",
        "coverage",
        "htmlcov",
        ".ontograph",
    }
)

DEFAULT_BUILD_DIRS: frozenset[str] = frozenset(
    {
        "dist",
        "build",
        "out",
        "target",
    }
)

DEFAULT_SENSITIVE_ALLOWLIST: frozenset[str] = frozenset(
    {
        ".env.example",
        ".env.sample",
        ".env.template",
    }
)

DEFAULT_SENSITIVE_GLOBS: tuple[str, ...] = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.kdbx",
    "id_rsa",
    "id_rsa.*",
    "id_ed25519",
    "id_ed25519.*",
    "*credentials*.json",
    "*.secret",
    "*.secrets",
    ".npmrc",
    ".pypirc",
    ".netrc",
)

DEFAULT_BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".bmp",
        ".tiff",
        ".svg",
        ".pdf",
        ".zip",
        ".gz",
        ".tar",
        ".tgz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".eot",
        ".mp3",
        ".mp4",
        ".wav",
        ".ogg",
        ".webm",
        ".avi",
        ".mov",
        ".so",
        ".dll",
        ".dylib",
        ".a",
        ".o",
        ".obj",
        ".exe",
        ".bin",
        ".pyc",
        ".pyo",
        ".class",
        ".jar",
        ".war",
        ".wasm",
        ".db",
        ".sqlite",
        ".sqlite3",
        ".npz",
        ".npy",
        ".parquet",
        ".arrow",
    }
)

DEFAULT_GENERATED_SUFFIXES: tuple[str, ...] = (
    ".min.js",
    ".min.css",
    ".bundle.js",
    ".chunk.js",
    ".lock",
    ".map",
)


def default_cache_root() -> Path:
    """Return the private user cache root for OntoGraph outside target repositories."""
    override = os.environ.get("ONTOGRAPH_CACHE_DIR")
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg).expanduser() / "ontograph"
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            return Path(local_app) / "ontograph" / "cache"
    return Path.home() / ".cache" / "ontograph"


def default_state_root() -> Path:
    """Return persistent user state root outside ephemeral cache and target repositories.

    Configuration ownership records live here so ordinary cache cleanup never erases them.
    """
    override = os.environ.get("ONTOGRAPH_STATE_DIR")
    if override:
        return Path(override).expanduser()
    xdg_state = os.environ.get("XDG_STATE_HOME")
    if xdg_state:
        return Path(xdg_state).expanduser() / "ontograph"
    xdg_cfg = os.environ.get("XDG_CONFIG_HOME")
    if xdg_cfg:
        return Path(xdg_cfg).expanduser() / "ontograph"
    cache_override = os.environ.get("ONTOGRAPH_CACHE_DIR")
    if cache_override:
        cp = Path(cache_override).expanduser()
        return cp.parent / f"{cp.name}_state"
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "ontograph"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "ontograph"
    return Path.home() / ".local" / "state" / "ontograph"


def workspace_id_for(canonical_root: Path) -> str:
    """Compute a deterministic workspace identifier from a canonical root path."""
    real = os.path.realpath(canonical_root)
    if sys.platform == "win32":
        real = os.path.normcase(real)
    elif sys.platform == "darwin":
        from ontograph.workspace import is_case_insensitive_path

        nfc = unicodedata.normalize("NFC", real)
        real = nfc.lower() if is_case_insensitive_path(Path(real)) else nfc
    digest = hashlib.sha256(real.encode("utf-8", "surrogateescape"))
    return digest.hexdigest()[:16]


def default_workspace_cache_dir(canonical_root: Path) -> Path:
    """Return the private per-workspace cache directory outside the repository."""
    return default_cache_root() / workspace_id_for(canonical_root)


@dataclass(frozen=True)
class IndexPolicy:
    """Configurable indexing, exclusion, FTS, and co-change policy."""

    policy_version: str = POLICY_VERSION
    max_file_bytes: int = 2 * 1024 * 1024
    respect_gitignore: bool = True
    include_hidden: bool = False
    exclude_build_dirs: bool = True
    exclude_minified: bool = True
    excluded_dirs: frozenset[str] = DEFAULT_EXCLUDED_DIRS
    build_dirs: frozenset[str] = DEFAULT_BUILD_DIRS
    allow_paths: frozenset[str] = frozenset()
    extra_exclude_globs: tuple[str, ...] = ()
    fts_weights: tuple[float, float, float, float] = (3.0, 2.5, 2.0, 1.0)
    cochange_enabled: bool = True
    cochange_max_files_per_commit: int = 25
    cochange_min_cooccurrence: int = 2
    cochange_top_partners: int = 15
    rebuild_threshold_ratio: float = 0.30
    read_retries: int = 3
    parse_workers: int = 1
    max_cache_bytes: int | None = None
    max_retained_generations: int = 2
    min_free_disk_bytes: int = 32 * 1024 * 1024
    pack_cas_blobs: bool = True
    scip_index_path: str | None = None
    enable_scip_provider: bool = False
    auto_discover_scip: bool = True
    extra: dict[str, str] = field(default_factory=dict)

    def policy_fingerprint(self) -> str:
        """Return a deterministic digest summarizing inventory/parse-affecting policy fields."""
        parts = [
            self.policy_version,
            str(self.max_file_bytes),
            str(int(self.respect_gitignore)),
            str(int(self.include_hidden)),
            str(int(self.exclude_build_dirs)),
            str(int(self.exclude_minified)),
            ",".join(sorted(self.excluded_dirs)),
            ",".join(sorted(self.build_dirs)),
            ",".join(sorted(self.allow_paths)),
            ",".join(self.extra_exclude_globs),
            str(int(self.cochange_enabled)),
            str(self.cochange_max_files_per_commit),
            str(self.cochange_min_cooccurrence),
            str(self.cochange_top_partners),
        ]
        return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]
