"""Safe dynamic workspace resolution and isolated per-workspace MCP state registry."""

from __future__ import annotations

import contextlib
import os
import sys
import threading
import urllib.parse
import urllib.request
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ontograph.config import workspace_id_for
from ontograph.errors import OntoGraphError, WorkspaceSecurityError
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.lifecycle import MCPAppState

ALLOWED_WORKSPACE_ENV_VARS: tuple[str, ...] = (
    "ONTOGRAPH_WORKSPACE",
    "CLAUDE_PROJECT_DIR",
)


class WorkspaceResolutionError(OntoGraphError):
    """Raised when `--workspace auto` cannot safely identify one authorized workspace."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        choices: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.code = code
        self.choices = choices


@dataclass(frozen=True)
class ResolvedWorkspace:
    root: Path
    source: str
    repo_root_adjusted: bool = False


def normalize_allowed_roots(raw_roots: Sequence[str | Path]) -> tuple[Path, ...]:
    out: list[Path] = []
    seen: set[Path] = set()
    for raw in raw_roots:
        s = str(raw).strip()
        if not s or "\x00" in s or "://" in s:
            raise WorkspaceSecurityError(f"Invalid --allowed-root value: {raw!r}")
        p = Path(s).expanduser()
        if not p.exists():
            raise WorkspaceSecurityError(f"Authorized root does not exist: {raw}")
        canon = Path(os.path.realpath(p))
        if not canon.is_dir():
            raise WorkspaceSecurityError(f"Authorized root is not a directory: {canon}")
        if is_forbidden_workspace_root(canon):
            raise WorkspaceSecurityError(
                f"Refusing system, home, or sensitive directory as --allowed-root: {canon}"
            )
        if canon not in seen:
            seen.add(canon)
            out.append(canon)
    return tuple(out)


def is_filesystem_root(path: Path) -> bool:
    anchor = Path(path.anchor) if path.anchor else Path("/")
    return path == anchor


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


def is_forbidden_workspace_root(path: Path) -> bool:
    """Reject filesystem/drive roots, home dir, system dirs, and credential/config dirs (L.6)."""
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
    # Windows drive root (`C:/`) or Windows system directories (`C:/windows`, `C:/program files*`).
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
    for env_k in ("APPDATA", "LOCALAPPDATA", "ProgramData", "SystemRoot"):
        ev = os.environ.get(env_k, "").strip()
        if not ev:
            continue
        with contextlib.suppress(OSError):
            ev_norm = os.path.realpath(ev).replace("\\", "/").rstrip("/").lower()
            if ev_norm and (low == ev_norm or low.startswith(ev_norm + "/")):
                return True
    return False


def is_within_allowed_roots(path: Path, allowed_roots: tuple[Path, ...]) -> bool:
    if not allowed_roots:
        return True
    from ontograph.workspace import _norm_cmp, is_case_insensitive_path

    for root in allowed_roots:
        ci = is_case_insensitive_path(root)
        p_cmp = _norm_cmp(str(path), case_insensitive=ci)
        r_cmp = _norm_cmp(str(root), case_insensitive=ci)
        r_pref = r_cmp if r_cmp.endswith(os.sep) else r_cmp + os.sep
        if p_cmp == r_cmp or p_cmp.startswith(r_pref):
            return True
    return False


def parse_file_uri(uri: str) -> Path:
    """Parse a local `file://` URI strictly, rejecting remote hosts, queries, and NUL bytes."""
    if not uri or "\x00" in uri:
        raise WorkspaceResolutionError("REMOTE_ROOT_REJECTED", "Empty or NUL-containing root URI.")
    parsed = urllib.parse.urlparse(uri)
    if parsed.scheme.lower() != "file":
        raise WorkspaceResolutionError(
            "REMOTE_ROOT_REJECTED",
            f"Only local file:// workspace roots are accepted (got {parsed.scheme!r}).",
        )
    if parsed.netloc not in ("", "localhost"):
        raise WorkspaceResolutionError(
            "REMOTE_ROOT_REJECTED",
            f"Remote file URI host rejected: {parsed.netloc!r}.",
        )
    if parsed.query or parsed.fragment:
        raise WorkspaceResolutionError(
            "REMOTE_ROOT_REJECTED",
            "Root URI must not contain query or fragment components.",
        )
    raw_path = urllib.request.url2pathname(parsed.path)
    if not raw_path or "\x00" in raw_path:
        raise WorkspaceResolutionError("REMOTE_ROOT_REJECTED", "Empty file URI path.")
    p = Path(raw_path)
    if not p.is_absolute():
        raise WorkspaceResolutionError("REMOTE_ROOT_REJECTED", "Root URI must be absolute.")
    if not p.exists():
        raise WorkspaceResolutionError(
            "WORKSPACE_UNRESOLVED", f"Declared root does not exist: {raw_path}"
        )
    canon = Path(os.path.realpath(p))
    if not canon.is_dir():
        raise WorkspaceResolutionError(
            "WORKSPACE_UNRESOLVED", f"Declared root is not a directory: {canon}"
        )
    return canon


def nearest_repo_root(
    start: Path,
    *,
    allowed_roots: tuple[Path, ...] = (),
) -> tuple[Path, bool]:
    """Walk upward only to the nearest `.git` directory/file, stopping before home/root/boundary.

    Handles both monorepo subdirectories (walks up to monorepo root) and nested repos (stops at
    the nested repo's own `.git`).
    """
    cur = start
    home: Path | None = None
    try:
        home = Path(os.path.realpath(Path.home()))
    except Exception:
        home = None
    while True:
        if (cur / ".git").exists():
            return cur, cur != start
        parent = cur.parent
        if parent == cur or (home is not None and parent == home) or is_filesystem_root(parent):
            return start, False
        if allowed_roots and not is_within_allowed_roots(parent, allowed_roots):
            return start, False
        cur = parent


def _validate_candidate_dir(
    raw_path: str | Path,
    *,
    allowed_roots: tuple[Path, ...],
    source: str,
) -> ResolvedWorkspace:
    raw_s = str(raw_path).strip()
    if not raw_s or "\x00" in raw_s or "://" in raw_s:
        raise WorkspaceResolutionError(
            "WORKSPACE_UNAUTHORIZED",
            f"Invalid workspace path from {source}.",
        )
    p = Path(raw_s).expanduser()
    if not p.exists():
        raise WorkspaceResolutionError(
            "WORKSPACE_UNRESOLVED",
            f"Workspace from {source} does not exist: {raw_s}",
        )
    canon = Path(os.path.realpath(p))
    if not canon.is_dir():
        raise WorkspaceResolutionError(
            "WORKSPACE_UNRESOLVED",
            f"Workspace from {source} is not a directory: {canon}",
        )
    if is_forbidden_workspace_root(canon):
        raise WorkspaceResolutionError(
            "WORKSPACE_UNAUTHORIZED",
            f"Refusing filesystem root or home directory from {source}. "
            "Pass --workspace /path/to/project.",
        )
    if not is_within_allowed_roots(canon, allowed_roots):
        raise WorkspaceResolutionError(
            "WORKSPACE_UNAUTHORIZED",
            f"Workspace from {source} is outside configured --allowed-root boundaries.",
        )
    repo_root, adjusted = nearest_repo_root(canon, allowed_roots=allowed_roots)
    if is_forbidden_workspace_root(repo_root) or not is_within_allowed_roots(
        repo_root, allowed_roots
    ):
        return ResolvedWorkspace(root=canon, source=source, repo_root_adjusted=False)
    return ResolvedWorkspace(root=repo_root, source=source, repo_root_adjusted=adjusted)


_PROJECT_MARKERS: tuple[str, ...] = (
    ".git",
    "package.json",
    "pyproject.toml",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "composer.json",
    "CMakeLists.txt",
    "Makefile",
    "setup.py",
)


def _looks_like_project_root(path: Path) -> bool:
    return any((path / marker).exists() for marker in _PROJECT_MARKERS)


def _has_existing_index(root: Path, cache_dir: Path | None = None) -> bool:
    from ontograph.config import default_workspace_cache_dir

    cdir = cache_dir if cache_dir is not None else default_workspace_cache_dir(root)
    return (cdir / "index.db").is_file()


def resolve_workspace_candidate(
    *,
    explicit_workspace: str | Path | None = None,
    allowed_roots: Sequence[str | Path] = (),
    env: Mapping[str, str] | None = None,
    roots_uris: Sequence[str] = (),
    cwd: str | Path | None = None,
    cache_dir_override: Path | None = None,
    require_unique: bool = False,
) -> ResolvedWorkspace:
    """Resolve one authorized workspace deterministically with explicit fallback errors."""
    norm_allowed = normalize_allowed_roots(allowed_roots)
    if explicit_workspace is not None and str(explicit_workspace).strip().lower() != "auto":
        raw_s = str(explicit_workspace).strip()
        if not raw_s or "\x00" in raw_s or "://" in raw_s:
            raise WorkspaceSecurityError("Invalid or remote workspace root is forbidden")
        p = Path(raw_s).expanduser()
        if not p.exists():
            raise WorkspaceSecurityError(f"Configured workspace does not exist: {raw_s}")
        canon = Path(os.path.realpath(p))
        if not canon.is_dir():
            raise WorkspaceSecurityError(f"Configured workspace is not a directory: {canon}")
        if norm_allowed and not is_within_allowed_roots(canon, norm_allowed):
            raise WorkspaceResolutionError(
                "WORKSPACE_UNAUTHORIZED",
                "Configured workspace is outside --allowed-root boundaries.",
            )
        return ResolvedWorkspace(root=canon, source="explicit")

    eff_env = os.environ if env is None else env
    for key in ALLOWED_WORKSPACE_ENV_VARS:
        val = eff_env.get(key, "").strip()
        if val and not (require_unique and roots_uris):
            return _validate_candidate_dir(
                val, allowed_roots=norm_allowed, source=f"env:{key}"
            )

    if roots_uris:
        valid_roots: list[Path] = []
        seen: set[Path] = set()
        for uri in roots_uris:
            rpath = parse_file_uri(uri)
            if is_forbidden_workspace_root(rpath):
                continue
            if not is_within_allowed_roots(rpath, norm_allowed):
                continue
            rr, _ = nearest_repo_root(rpath, allowed_roots=norm_allowed)
            chosen = (
                rr
                if (
                    not is_forbidden_workspace_root(rr)
                    and is_within_allowed_roots(rr, norm_allowed)
                )
                else rpath
            )
            if chosen not in seen:
                seen.add(chosen)
                valid_roots.append(chosen)
        if not valid_roots:
            raise WorkspaceResolutionError(
                "WORKSPACE_UNAUTHORIZED",
                "No declared MCP root is authorized and non-root. "
                "Run `ontograph setup --workspace /path/to/project`.",
            )
        if len(valid_roots) == 1:
            return ResolvedWorkspace(root=valid_roots[0], source="mcp_roots")
        indexed = (
            []
            if require_unique
            else [r for r in valid_roots if _has_existing_index(r, cache_dir_override)]
        )
        if not require_unique and len(indexed) == 1:
            return ResolvedWorkspace(root=indexed[0], source="mcp_roots:indexed")
        raise WorkspaceResolutionError(
            "AMBIGUOUS_WORKSPACE",
            "Multiple authorized workspace roots were provided; cannot pick one safely. "
            "Configure an explicit --workspace or narrow to one project folder.",
            choices=tuple(r.name for r in valid_roots),
        )

    eff_cwd = Path(os.getcwd()) if cwd is None else Path(cwd)
    try:
        return _validate_candidate_dir(eff_cwd, allowed_roots=norm_allowed, source="launch_cwd")
    except WorkspaceResolutionError as exc:
        raise WorkspaceResolutionError(
            exc.code,
            f"{exc} Fallback: run `ontograph setup --workspace /path/to/project` "
            "or pass `--workspace /path/to/project`.",
        ) from exc


class WorkspaceStateRegistry:
    """Thread-safe bounded LRU mapping of canonical workspace root -> isolated `MCPAppState`.

    Also maintains bounded session-scoped workspace bindings keyed by `(session_key, principal_id)`
    so resources and tools never fall back to a process-global MRU workspace across clients.
    """

    def __init__(
        self,
        template_config: MCPServerConfig,
        *,
        max_workspaces: int = 8,
        max_sessions: int = 128,
    ) -> None:
        self._template = template_config
        self._max = max(1, int(max_workspaces))
        self._max_sessions = max(8, int(max_sessions))
        self._lock = threading.Lock()
        self._states: OrderedDict[Path, MCPAppState] = OrderedDict()
        self._session_bindings: OrderedDict[tuple[str, str], Path] = OrderedDict()
        self._known_roots_by_id: OrderedDict[str, Path] = OrderedDict()

    def get_or_create(self, workspace_root: Path) -> MCPAppState:
        canon = Path(os.path.realpath(workspace_root))
        if self._template.allowed_roots and not is_within_allowed_roots(
            canon, self._template.allowed_roots
        ):
            raise WorkspaceResolutionError(
                "WORKSPACE_UNAUTHORIZED",
                "Workspace is outside authorized --allowed-root boundaries.",
            )
        if is_forbidden_workspace_root(canon):
            raise WorkspaceResolutionError(
                "WORKSPACE_UNAUTHORIZED",
                "Refusing filesystem root or home directory as workspace.",
            )
        if canon in self._template.allowed_roots and not _looks_like_project_root(canon):
            raise WorkspaceResolutionError("WORKSPACE_UNRESOLVED", "Open a project folder.")
        evicted: list[MCPAppState] = []
        ws_id = workspace_id_for(canon)
        with self._lock:
            self._known_roots_by_id[ws_id] = canon
            self._known_roots_by_id.move_to_end(ws_id)
            while len(self._known_roots_by_id) > max(self._max * 8, 64):
                self._known_roots_by_id.popitem(last=False)
            existing = self._states.get(canon)
            if existing is not None:
                self._states.move_to_end(canon)
                return existing
            cfg = MCPServerConfig(
                workspace=canon,
                cache_dir=(
                    self._template.cache_dir / ws_id
                    if self._template.cache_dir
                    else None
                ),
                transport=self._template.transport,
                host=self._template.host,
                port=self._template.port,
                streamable_http_path=self._template.streamable_http_path,
                allowed_hosts=self._template.allowed_hosts,
                allowed_origins=self._template.allowed_origins,
                output_mode=self._template.output_mode,
                wire_format=self._template.wire_format,
                tool_profile=self._template.tool_profile,
                default_budget=self._template.default_budget,
                default_bug_mode=self._template.default_bug_mode,
                model_root=self._template.model_root,
                lightgbm_dir=self._template.lightgbm_dir,
                gnn_dir=self._template.gnn_dir,
                cpu_threads=self._template.cpu_threads,
                max_request_body_bytes=self._template.max_request_body_bytes,
                inline_log_max_bytes=self._template.inline_log_max_bytes,
                max_concurrent_requests=self._template.max_concurrent_requests,
                rate_limit_per_minute=self._template.rate_limit_per_minute,
                request_timeout_s=self._template.request_timeout_s,
                initial_cold_wait_s=self._template.initial_cold_wait_s,
                expansion_ttl_s=self._template.expansion_ttl_s,
                max_expansion_handles=self._template.max_expansion_handles,
                log_file=self._template.log_file,
                bearer_token_env=self._template.bearer_token_env,
                issuer_url=self._template.issuer_url,
                resource_server_url=self._template.resource_server_url,
                required_scopes=self._template.required_scopes,
                jwks_url=self._template.jwks_url,
                jwt_algorithms=self._template.jwt_algorithms,
                jwt_public_key_pem_env=self._template.jwt_public_key_pem_env,
                workspace_claim=self._template.workspace_claim,
                allow_non_loopback=self._template.allow_non_loopback,
                tls_terminated=self._template.tls_terminated,
                require_auth=self._template.require_auth,
                auto_index=self._template.auto_index,
                live_sync=self._template.live_sync,
                max_concurrent_index_jobs=self._template.max_concurrent_index_jobs,
                index_debounce_ms=self._template.index_debounce_ms,
                index_max_queue_size=self._template.index_max_queue_size,
                max_cache_bytes=self._template.max_cache_bytes,
                adaptive_routing=self._template.adaptive_routing,
                dynamic_workspace=False,
                allowed_roots=self._template.allowed_roots,
            )
            state = MCPAppState(cfg)
            self._states[canon] = state
            while len(self._states) > self._max:
                _, old_state = self._states.popitem(last=False)
                evicted.append(old_state)
        for old in evicted:
            old.close()
        return state

    def active_workspaces(self) -> list[Path]:
        with self._lock:
            return list(self._states.keys())

    def bind_session(
        self,
        session_key: str,
        workspace_root: Path,
        *,
        principal_id: str | None = None,
    ) -> MCPAppState:
        """Bind a verified session/principal pair to an authorized workspace root."""
        state = self.get_or_create(workspace_root)
        bkey = (session_key, principal_id or "")
        with self._lock:
            self._session_bindings[bkey] = state.authorizer.root
            self._session_bindings.move_to_end(bkey)
            while len(self._session_bindings) > self._max_sessions:
                self._session_bindings.popitem(last=False)
        return state

    def get_bound_state(
        self,
        session_key: str,
        *,
        principal_id: str | None = None,
    ) -> MCPAppState | None:
        """Return the workspace bound to this exact `(session_key, principal_id)` pair."""
        bkey = (session_key, principal_id or "")
        with self._lock:
            bound = self._session_bindings.get(bkey)
            if bound is not None:
                self._session_bindings.move_to_end(bkey)
        if bound is None:
            return None
        return self.get_or_create(bound)

    def unbind_session(
        self,
        session_key: str,
        *,
        principal_id: str | None = None,
    ) -> None:
        with self._lock:
            self._session_bindings.pop((session_key, principal_id or ""), None)

    def has_any_session_bindings(self) -> bool:
        with self._lock:
            return bool(self._session_bindings)

    def get_by_workspace_id(self, workspace_id: str) -> MCPAppState | None:
        """Resolve an authorized workspace by its explicit workspace_id."""
        wid = workspace_id.strip()
        if not wid or "\x00" in wid:
            return None
        root: Path | None = None
        with self._lock:
            for st in self._states.values():
                if st.workspace_id == wid:
                    root = st.authorizer.root
                    break
            else:
                root = self._known_roots_by_id.get(wid)
        if root is None:
            return None
        return self.get_or_create(root)

    def close_all(self) -> None:
        with self._lock:
            items = list(self._states.values())
            self._states.clear()
            self._session_bindings.clear()
            self._known_roots_by_id.clear()
        for st in items:
            st.close()


__all__ = [
    "ALLOWED_WORKSPACE_ENV_VARS",
    "ResolvedWorkspace",
    "WorkspaceResolutionError",
    "WorkspaceStateRegistry",
    "is_forbidden_workspace_root",
    "is_within_allowed_roots",
    "nearest_repo_root",
    "normalize_allowed_roots",
    "parse_file_uri",
    "resolve_workspace_candidate",
]
