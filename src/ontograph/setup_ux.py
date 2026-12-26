"""Safe, idempotent local setup wizard (`ontograph setup`) for OntoGraph MCP.

Never overwrites unrelated settings, refuses unsafe paths/symlinks, keeps backups outside
the target repository, and verifies a real temporary STDIO handshake before reporting OK.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import datetime as dt
import importlib.metadata
import io
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import time
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ontograph import __version__
from ontograph.config import IndexPolicy, default_workspace_cache_dir, workspace_id_for
from ontograph.errors import WorkspaceSecurityError
from ontograph.intelligence.adapters import (
    ADAPTER_MANAGED_MARKER,
    HOST_CAPABILITIES,
    InstallOwnershipRegistry,
    detect_coexisting_adapters,
    get_host_capability,
    merge_post_tool_hook_json,
    render_opencode_plugin_js,
)
from ontograph.mcp.client_configs import (
    ALL_CLIENTS,
    generate_client_config,
    generate_ide_rules,
)
from ontograph.mcp.jsonc import (
    parse_jsonc,
    remove_jsonc_nested_entry,
    set_jsonc_nested_entry,
)

_MANIFEST_PATH = Path(__file__).resolve().parent / "data" / "install_manifest.json"
_REPARSE_POINT_ATTR = 0x0400  # Windows FILE_ATTRIBUTE_REPARSE_POINT
_MENU_CLIENTS: tuple[tuple[str, str, str], ...] = (
    ("1", "antigravity", "Antigravity"),
    ("2", "vscode", "VS Code / Copilot"),
    ("3", "cursor", "Cursor"),
    ("4", "opencode", "OpenCode"),
    ("5", "claude-code", "Claude Code"),
    ("6", "codex", "OpenAI Codex"),
    ("7", "gemini-cli", "Gemini CLI"),
    ("8", "generic", "Other MCP client"),
    ("9", "windsurf", "Windsurf"),
    ("10", "cline", "Cline"),
    ("11", "roo-code", "Roo Code"),
    ("12", "jetbrains", "JetBrains AI"),
    ("13", "devin", "Devin"),
)


@dataclass(frozen=True)
class ConfigUpdateResult:
    """Outcome of a safe configuration write/merge/disconnect operation."""

    action: Literal["created", "merged", "unchanged", "removed", "not_found", "manual"]
    target_path: Path | None
    backup_path: Path | None
    reason: str
    content: str


def load_install_manifest() -> dict[str, Any]:
    """Load the single-source-of-truth installation manifest."""
    data: dict[str, Any] = json.loads(_MANIFEST_PATH.read_text(encoding="utf-8"))
    return data


def _client_meta(client: str) -> dict[str, Any]:
    manifest = load_install_manifest()
    for row in manifest.get("clients", []):
        if isinstance(row, dict) and row.get("id") == client:
            return row
    return {}


def register_setup(parser: argparse.ArgumentParser) -> None:
    """Attach CLI arguments for `ontograph setup`."""
    parser.add_argument(
        "--client",
        action="append",
        default=None,
        help="Target MCP client ID (repeatable or comma-separated, e.g. vscode,opencode)",
    )
    parser.add_argument("--workspace", default=".", help="Project directory to index & connect")
    parser.add_argument(
        "--mode",
        choices=("auto", "light", "fast", "graph"),
        default="auto",
        help=(
            "Default bug-localization mode "
            "(default: auto selects compact_gnn->lgb_tuned->light_c1)"
        ),
    )
    parser.add_argument(
        "--dynamic",
        action="store_true",
        help=(
            "Emit dynamic workspace resolution "
            "(${workspaceFolder}, ${CLAUDE_PROJECT_DIR:-.}, or auto)"
        ),
    )
    parser.add_argument(
        "--allowed-root",
        action="append",
        default=None,
        help=(
            "Repeatable authorized parent directory for global "
            "--dynamic / auto workspace resolution"
        ),
    )
    parser.add_argument(
        "--scope",
        choices=("auto", "project", "global"),
        default="auto",
        help="Where to place editor config (auto picks each client's standard location)",
    )
    parser.add_argument("--server-name", default="ontograph", help="MCP server entry name")
    parser.add_argument(
        "--wire-format",
        choices=("markdown", "json"),
        default="markdown",
        help="LLM text wire format (default: markdown saves ~30%% tokens)",
    )
    parser.add_argument(
        "--tool-profile",
        choices=("full", "compact"),
        default="compact",
        help="MCP tool surface: compact (default, 3 tools, <=1.9KB schema) or full (7 tools)",
    )
    parser.add_argument(
        "--install-rules",
        action="store_true",
        help="Safely add/update the marked OntoGraph agent rules block for this IDE",
    )
    parser.add_argument(
        "--no-rules",
        action="store_true",
        help="Skip IDE rules preview/installation completely",
    )
    parser.add_argument(
        "--no-hooks",
        action="store_true",
        help="Skip native client hook preview/installation completely",
    )
    parser.add_argument(
        "--wait-index",
        action="store_true",
        help="Wait for synchronous full indexing even on large fresh repositories",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview without modifying anything")
    parser.add_argument(
        "--yes", "-y", action="store_true", help="Approve actions non-interactively"
    )
    parser.add_argument(
        "--all-detected",
        action="store_true",
        help="Select all locally detected coding applications (requires --yes in non-interactive)",
    )
    parser.add_argument(
        "--plain-text",
        action="store_true",
        help="Use numbered plain-text prompts instead of interactive arrow-key selector",
    )
    parser.add_argument("--skip-handshake", action="store_true", help="Skip live STDIO MCP test")
    parser.add_argument("--repair", action="store_true", help="Re-index and re-verify handshake")
    parser.add_argument(
        "--disconnect",
        "--uninstall",
        dest="disconnect",
        action="store_true",
        help="Remove only the OntoGraph MCP entry safely",
    )
    parser.add_argument(
        "--rollback",
        action="store_true",
        help="Restore the most recent outside-repo backup for the target client config",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable setup summary")
    parser.set_defaults(func=run_setup)


def _check_environment() -> tuple[bool, list[str]]:
    notes: list[str] = []
    ok = sys.version_info >= (3, 11)
    if not ok:
        found = f"{sys.version_info.major}.{sys.version_info.minor}"
        notes.append(f"Python 3.11+ required; found {found}")
    if shutil.which("uv") is None:
        notes.append("uv not found on PATH (optional once OntoGraph is already installed)")
    if sys.platform == "win32":
        notes.append("Native Windows detected; WSL2 is recommended for full POSIX security parity.")
    return ok, notes


_EPHEMERAL_PATH_MARKERS: tuple[str, ...] = (
    "/uv/cache/archive-v",
    "/.cache/uv/archive-v",
    "/caches/uv/archive-v",
    "/uv/archive-v",
    "/.cache/uv/environments-v",
    "/caches/uv/environments-v",
    "/uv/cache/environments-v",
    "/uv-cache/",
    "/uv-run-",
    "/uv-ephemeral",
    "/pip-build-env-",
    "/pipx/temp/",
    "/appdata/local/temp/",
    "/tmp/uv-",
    "/tmp/uvx-",
    "/tmp/pip-",
    "/var/tmp/uv-",
    "/var/tmp/uvx-",
)


def is_ephemeral_executable_path(path: Path) -> bool:
    """Return True if `path` points inside a temporary/ephemeral cache such as `uvx`."""
    candidates = [str(path)]
    with contextlib.suppress(OSError):
        candidates.append(str(path.resolve()))
    for raw in candidates:
        norm = raw.replace("\\", "/").lower()
        if any(marker in norm for marker in _EPHEMERAL_PATH_MARKERS):
            return True
    return False


def verify_package_identity() -> tuple[bool, str]:
    """Verify the active install is `ontograph-mcp` (not unrelated PyPI `ontograph`)."""
    try:
        meta = importlib.metadata.metadata("ontograph-mcp")
        name = str(meta["Name"] or "")
        ver = str(meta["Version"] or __version__)
        if name.lower() == "ontograph-mcp":
            return True, f"ontograph-mcp=={ver}"
    except (importlib.metadata.PackageNotFoundError, KeyError):
        pass
    # Editable/source checkout fallback: confirm local package exposes ontograph.mcp.server.
    pkg_dir = Path(__file__).resolve().parent
    if (pkg_dir / "mcp" / "server.py").is_file():
        return True, f"ontograph-mcp=={__version__} (source)"
    return False, "unverified_package_identity"


def resolve_ontograph_executable() -> Path | None:
    """Resolve a durable installed `ontograph` / `ontograph-mcp` console script path."""
    names = (
        ("ontograph.exe", "ontograph.cmd", "ontograph-mcp.exe", "ontograph-mcp.cmd")
        if sys.platform == "win32"
        else ("ontograph", "ontograph-mcp")
    )
    candidates: list[Path] = []
    for name in names:
        candidates.append(Path(sys.executable).absolute().with_name(name))
        candidates.append(Path(sys.executable).resolve().with_name(name))
        if sys.platform == "win32":
            local_app = os.environ.get("LOCALAPPDATA")
            if local_app:
                candidates.append(Path(local_app) / "ontograph" / "bin" / name)
        else:
            candidates.append(Path.home() / ".local" / "bin" / name)
    for name in (*names, "ontograph", "ontograph-mcp"):
        which_hit = shutil.which(name)
        if which_hit:
            candidates.append(Path(which_hit).resolve())
    for cand in candidates:
        if cand.is_file() and not is_ephemeral_executable_path(cand):
            return cand
    return None


def resolve_durable_launcher() -> tuple[str, tuple[str, ...], bool, str]:
    """Resolve durable `(cmd, prefix_args, is_durable, kind)`, rejecting ephemeral cache paths."""
    exe = resolve_ontograph_executable()
    if exe is not None:
        return str(exe), (), True, "durable_binary"
    py_exe = Path(sys.executable).absolute()
    if py_exe.is_file() and not is_ephemeral_executable_path(py_exe):
        return str(py_exe), ("-m", "ontograph.cli"), True, "python_module"
    uvx_bin = shutil.which("uvx")
    if uvx_bin and not is_ephemeral_executable_path(Path(uvx_bin)):
        return (
            uvx_bin,
            ("--from", f"ontograph-mcp=={__version__}", "ontograph-mcp"),
            True,
            "pinned_uvx",
        )
    return "", (), False, "ephemeral_only"


_CLIENT_DETECTION_SPECS: tuple[tuple[str, str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("opencode", "OpenCode", ("opencode",), ("~/.config/opencode", "~/.opencode")),
    ("antigravity", "Antigravity", ("agy", "antigravity"), ("~/.gemini/config",)),
    (
        "vscode",
        "VS Code",
        ("code", "code-insiders"),
        ("~/.vscode", "~/.copilot", "~/Library/Application Support/Code"),
    ),
    ("cursor", "Cursor", ("cursor",), ("~/.cursor", "~/Library/Application Support/Cursor")),
    ("claude-code", "Claude Code", ("claude",), ("~/.claude",)),
    ("codex", "OpenAI Codex", ("codex",), ("~/.codex",)),
    ("gemini-cli", "Gemini CLI", ("gemini",), ("~/.gemini/settings.json",)),
    ("windsurf", "Windsurf", ("windsurf",), ("~/.codeium/windsurf",)),
    ("cline", "Cline", (), ("~/.cline", "~/Documents/Cline")),
    ("roo-code", "Roo Code", (), ("~/.roo",)),
    (
        "jetbrains",
        "JetBrains AI",
        (),
        ("~/.config/JetBrains", "~/Library/Application Support/JetBrains"),
    ),
)


def _expand_detect_path(raw: str) -> Path:
    if sys.platform != "win32" and raw.startswith("~/.config/"):
        xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
        if xdg:
            return Path(xdg).expanduser() / raw[len("~/.config/") :]
    return Path(raw).expanduser()


def detect_installed_clients() -> list[dict[str, Any]]:
    """Detect supported coding clients locally via PATH binaries or standard config dirs."""
    detected: list[dict[str, Any]] = []
    for cid, label, bins, paths in _CLIENT_DETECTION_SPECS:
        reason: str | None = None
        for b in bins:
            found = shutil.which(b)
            if found:
                reason = f"binary:{b}"
                break
        if reason is None and cid == "codex":
            ext_root = Path("~/.vscode/extensions").expanduser()
            if ext_root.is_dir():
                for hit in ext_root.glob("openai.chatgpt-*/bin/*/codex*"):
                    if hit.is_file():
                        reason = "binary:vscode-codex"
                        break
        if reason is None:
            for p_raw in paths:
                p = _expand_detect_path(p_raw)
                if p.exists():
                    reason = f"config:{p_raw}"
                    break
        if reason is None and sys.platform == "win32" and cid in ("vscode", "cursor"):
            appdata = os.environ.get("APPDATA", "").strip()
            if appdata:
                win_dir = Path(appdata) / ("Code" if cid == "vscode" else "Cursor")
                if win_dir.exists():
                    reason = f"config:{win_dir}"
        if reason is not None:
            cap = HOST_CAPABILITIES[cid]
            detected.append(
                {
                    "id": cid,
                    "label": label,
                    "reason": reason,
                    "tier": cap.tier,
                    "native_hook_supported": cap.native_hook_supported,
                    "capability_state": cap.default_capability_state,
                    "capability_summary": human_capability_summary(cid),
                }
            )
    return detected


def _parse_client_list(raw_clients: Sequence[str] | str | None) -> list[str]:
    if not raw_clients:
        return []
    items = [raw_clients] if isinstance(raw_clients, str) else list(raw_clients)
    out: list[str] = []
    seen: set[str] = set()
    for chunk in items:
        for part in str(chunk).split(","):
            cid = part.strip().lower()
            if not cid:
                continue
            if cid not in ALL_CLIENTS:
                allowed = ", ".join(ALL_CLIENTS)
                raise ValueError(f"Unsupported client {cid!r}. Choose from: {allowed}")
            if cid not in seen:
                seen.add(cid)
                out.append(cid)
    return out


def _read_existing_server_entry(
    target: Path, *, fmt: str, root_key: str, server_name: str
) -> dict[str, Any] | None:
    if not target.is_file():
        return None
    try:
        raw = target.read_text(encoding="utf-8")
        if fmt == "toml":
            parsed = tomllib.loads(raw)
            entry = parsed.get("mcp_servers", {}).get(server_name)
            return dict(entry) if isinstance(entry, dict) else None
        parsed_j = parse_jsonc(raw)
        if not isinstance(parsed_j, dict):
            return None
        cur: Any = parsed_j
        for seg in root_key.split("."):
            if not isinstance(cur, dict):
                return None
            cur = cur.get(seg)
        if isinstance(cur, dict) and isinstance(cur.get(server_name), dict):
            return dict(cur[server_name])
    except Exception:
        return None
    return None


def detect_config_conflicts(client: str, root: Path, server_name: str) -> list[str]:
    """Return conflicting paths when both project and global configs register `server_name`."""
    meta = _client_meta(client)
    fmt = str(meta.get("format", "json"))
    root_key = str(meta.get("root_key", "mcpServers"))
    proj_rel = meta.get("project_path")
    glob_rel = meta.get("global_path")
    if not isinstance(proj_rel, str) or not isinstance(glob_rel, str):
        return []
    p_path = root / proj_rel
    g_path = Path.home() / glob_rel[2:] if glob_rel.startswith("~/") else Path(glob_rel)
    if p_path.resolve() == g_path.resolve():
        return []
    has_p = _read_existing_server_entry(p_path, fmt=fmt, root_key=root_key, server_name=server_name)
    has_g = _read_existing_server_entry(g_path, fmt=fmt, root_key=root_key, server_name=server_name)
    if has_p is not None and has_g is not None:
        return [str(p_path), str(g_path)]
    return []


def detect_obsolete_config(
    target: Path | None, *, fmt: str, root_key: str, server_name: str
) -> list[str]:
    """Inspect an existing OntoGraph MCP entry for obsolete flags or broken/ephemeral paths."""
    if target is None or not target.is_file():
        return []
    entry = _read_existing_server_entry(target, fmt=fmt, root_key=root_key, server_name=server_name)
    if entry is None:
        return []
    reasons: list[str] = []
    cmd_val = entry.get("command")
    args_val = entry.get("args")
    cmd_str = ""
    arg_list: list[str] = []
    if isinstance(cmd_val, list) and cmd_val:
        cmd_str = str(cmd_val[0])
        arg_list = [str(x) for x in cmd_val[1:]]
    elif isinstance(cmd_val, str):
        cmd_str = cmd_val
        if isinstance(args_val, list):
            arg_list = [str(x) for x in args_val]
    if cmd_str:
        cp = Path(cmd_str)
        if is_ephemeral_executable_path(cp):
            reasons.append("ephemeral_executable_path")
        elif cp.is_absolute() and not cp.exists():
            reasons.append("missing_executable_path")
    if "--wire-format" in arg_list:
        idx = arg_list.index("--wire-format")
        if idx + 1 < len(arg_list) and arg_list[idx + 1] == "json":
            reasons.append("legacy_json_wire_format")
    if "--tool-profile" in arg_list:
        idx = arg_list.index("--tool-profile")
        if idx + 1 < len(arg_list) and arg_list[idx + 1] == "full":
            reasons.append("legacy_full_tool_profile")
    return reasons


def rollback_config_update(
    *,
    target: Path | None,
    anchor_dir: Path,
    workspace_root: Path,
) -> ConfigUpdateResult:
    """Restore the most recent outside-repo backup for `target` atomically."""
    if target is None:
        return ConfigUpdateResult("manual", None, None, "GUI-only client config.", "")
    _check_no_symlink_components(anchor_dir, target)
    backup_dir = default_workspace_cache_dir(workspace_root) / "backups"
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", target.name)
    if not backup_dir.is_dir():
        return ConfigUpdateResult("not_found", target, None, "No backups directory found.", "")
    baks = sorted(
        backup_dir.glob(f"{safe_name}.*.bak"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not baks:
        return ConfigUpdateResult(
            "not_found", target, None, f"No backup found for {target.name}.", ""
        )
    latest = baks[0]
    restored_text = latest.read_text(encoding="utf-8")
    _atomic_write_private(target, restored_text, anchor_dir=anchor_dir)
    return ConfigUpdateResult(
        "merged", target, latest, f"Restored backup {latest.name}", restored_text
    )


def _count_workspace_files_bounded(root: Path, *, limit: int = 301) -> int:
    """Fast bounded count of visible source files to decide inline vs background indexing."""
    policy = IndexPolicy()
    count = 0
    for _dp, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [
            d
            for d in dirnames
            if d != ".git"
            and d not in policy.excluded_dirs
            and (not policy.exclude_build_dirs or d not in policy.build_dirs)
            and (policy.include_hidden or not d.startswith("."))
        ]
        count += len(filenames)
        if count >= limit:
            return count
    return count


_PROJECT_ROOT_MARKERS: tuple[str, ...] = (
    ".git",
    "pyproject.toml",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "CMakeLists.txt",
    "Makefile",
    "setup.py",
    "composer.json",
    "Gemfile",
    "mix.exs",
    "pubspec.yaml",
)


def _looks_like_project_dir(path: Path) -> bool:
    return any((path / marker).exists() for marker in _PROJECT_ROOT_MARKERS)


def _is_parent_projects_dir(path: Path, *, max_scan: int = 50) -> bool:
    """Return True when `path` is a parent container holding child project repositories."""
    if _looks_like_project_dir(path):
        return False
    scanned = 0
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                if entry.name.startswith("."):
                    continue
                if not entry.is_dir(follow_symlinks=False):
                    continue
                scanned += 1
                if _looks_like_project_dir(Path(entry.path)):
                    return True
                if scanned >= max_scan:
                    break
    except OSError:
        return False
    return False


def _clean_user_path(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        return s[1:-1].strip()
    return s


def _validate_workspace_path(raw_workspace: str) -> Path:
    from ontograph.mcp.workspace_resolver import is_forbidden_workspace_root

    cleaned = _clean_user_path(raw_workspace)
    if not cleaned or "\x00" in cleaned:
        raise WorkspaceSecurityError("Project path cannot be empty or contain NUL bytes.")
    raw = Path(cleaned).expanduser()
    if not raw.exists():
        raise WorkspaceSecurityError(f"Project folder does not exist: {cleaned}")
    resolved = Path(os.path.realpath(raw))
    if not resolved.is_dir():
        raise WorkspaceSecurityError(f"Project path is not a directory: {resolved}")
    if is_forbidden_workspace_root(resolved):
        raise WorkspaceSecurityError(
            "Refusing home, filesystem root, system, or sensitive credential directory. "
            "Choose a specific coding project or projects folder."
        )
    return resolved


def _resolve_home_rel(rel_path: str) -> tuple[Path, Path]:
    """Expand `~/...` honoring `XDG_CONFIG_HOME` for `~/.config/...` on POSIX hosts."""
    if sys.platform != "win32" and rel_path.startswith("~/.config/"):
        xdg_cfg = os.environ.get("XDG_CONFIG_HOME", "").strip()
        if xdg_cfg:
            base = Path(xdg_cfg).expanduser()
            return base / rel_path[len("~/.config/") :], base
    return Path.home() / rel_path[2:], Path.home()


def _resolve_target_path(
    client: str, root: Path, scope: str, *, parent_only: bool = False
) -> tuple[Path | None, str, str]:
    """Return `(target_path_or_none, display_label, root_key)`."""
    meta = _client_meta(client)
    fmt = str(meta.get("format", "json"))
    root_key = str(meta.get("root_key", "mcpServers"))
    if client == "jetbrains":
        return None, str(meta.get("global_path", "JetBrains MCP settings")), root_key

    chosen = scope
    if chosen == "auto":
        chosen = str(meta.get("default_scope", "project"))

    rel_or_global: str | None = (
        meta.get("global_path") if chosen == "global" else meta.get("project_path")
    )
    if parent_only and not meta.get("global_path"):
        disp = str(meta.get("project_path") or f"{client} config ({fmt})")
        return None, f"{disp} (project-scoped; run inside a specific repository)", root_key
    if not rel_or_global:
        # Fall back cleanly to whichever scope the editor actually supports.
        rel_or_global = meta.get("project_path") or meta.get("global_path")
        chosen = "project" if rel_or_global == meta.get("project_path") else "global"
    if client in HOST_CAPABILITIES:
        cap = HOST_CAPABILITIES[client]
        root_key = cap.global_mcp_root_key if chosen == "global" else cap.project_mcp_root_key
    if not isinstance(rel_or_global, str):
        return None, f"{client} config ({fmt})", root_key
    if rel_or_global.startswith("~/"):
        target, _ = _resolve_home_rel(rel_or_global)
    else:
        target = root / rel_or_global
    if target.suffix == ".json" and not target.exists():
        alt_jsonc = target.with_suffix(".jsonc")
        if alt_jsonc.is_file():
            return alt_jsonc, str(Path(rel_or_global).with_suffix(".jsonc")), root_key
    return target, rel_or_global, root_key


def _resolve_adapter_target_path(
    client: str, root: Path, scope: str, *, parent_only: bool = False
) -> tuple[Path | None, str, Path]:
    """Return `(adapter_target_or_none, display_label, anchor_dir)` for native host adapters."""
    cap = get_host_capability(client)
    if not cap.native_hook_supported:
        return None, cap.native_hook_mechanism, root
    meta = _client_meta(client)
    chosen = scope if scope != "auto" else str(meta.get("default_scope", "project"))
    raw_p = (
        cap.native_hook_global_path
        if chosen == "global"
        else cap.native_hook_project_path
    )
    if parent_only and not cap.native_hook_global_path:
        return None, cap.native_hook_mechanism, root
    if not raw_p:
        raw_p = cap.native_hook_project_path or cap.native_hook_global_path
    if not raw_p:
        return None, cap.native_hook_mechanism, root
    if raw_p.startswith("~/"):
        t_path, a_dir = _resolve_home_rel(raw_p)
        return t_path, raw_p, a_dir
    return root / raw_p, raw_p, root


def apply_native_adapter_update(
    *,
    client: str,
    target: Path | None,
    anchor_dir: Path,
    workspace_root: Path,
    command: str = "",
    command_prefix_args: tuple[str, ...] = (),
    disconnect: bool = False,
    repair: bool = False,
) -> ConfigUpdateResult:
    """Install, update, or remove only OntoGraph-managed native adapters safely."""
    cap = get_host_capability(client)
    if not cap.native_hook_supported or target is None:
        return ConfigUpdateResult(
            "manual",
            None,
            None,
            f"Native output interception unavailable ({cap.native_hook_mechanism})",
            "",
        )
    _check_no_symlink_components(anchor_dir, target)
    exists = target.exists()
    existing_text = target.read_text(encoding="utf-8") if exists else None

    if client == "opencode":
        if disconnect:
            if existing_text is None:
                return ConfigUpdateResult("not_found", target, None, "Plugin file absent.", "")
            if ADAPTER_MANAGED_MARKER not in existing_text:
                return ConfigUpdateResult(
                    "manual",
                    target,
                    None,
                    "Refusing to remove unmanaged OpenCode plugin (missing OntoGraph marker).",
                    existing_text,
                )
            backup = _backup_outside_repo(target, workspace_root)
            target.unlink()
            return ConfigUpdateResult("removed", target, backup, "removed OntoGraph plugin", "")
        rendered = render_opencode_plugin_js(
            command=command, command_prefix_args=command_prefix_args
        )
        if existing_text == rendered:
            return ConfigUpdateResult("unchanged", target, None, "plugin already current", rendered)
        ad_bak: Path | None = _backup_outside_repo(target, workspace_root) if exists else None
        _atomic_write_private(target, rendered, anchor_dir=anchor_dir)
        act: Literal["created", "merged"] = "merged" if exists else "created"
        return ConfigUpdateResult(act, target, ad_bak, f"{act} OpenCode v2 adapter", rendered)

    # Claude Code / Devin PostToolUse hook JSON merge/remove.
    try:
        updated, act_h, reason = merge_post_tool_hook_json(
            existing_text,
            client=client,
            command=command,
            command_prefix_args=command_prefix_args,
            disconnect=disconnect,
        )
    except (json.JSONDecodeError, ValueError):
        if (
            repair
            and not disconnect
            and existing_text is not None
            and f"hook --client {client}" in existing_text
        ):
            updated, act_h, _ = merge_post_tool_hook_json(
                None,
                client=client,
                command=command,
                command_prefix_args=command_prefix_args,
                disconnect=False,
            )
            act_h = "merged"
            reason = "repaired corrupted OntoGraph-owned hook config (backup saved)"
        else:
            raise
    if act_h in ("unchanged", "not_found"):
        return ConfigUpdateResult(act_h, target, None, reason, updated)
    hook_bak: Path | None = _backup_outside_repo(target, workspace_root) if exists else None
    _atomic_write_private(target, updated, anchor_dir=anchor_dir)
    return ConfigUpdateResult(act_h, target, hook_bak, reason, updated)


def _strip_jsonc_check(text: str) -> bool:
    """Return True if `text` contains JSONC comments or trailing commas (unsafe to rewrite)."""
    in_str = False
    escape = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "/" and i + 1 < n and text[i + 1] in ("/", "*"):
                return True
        i += 1
    return bool(re.search(r",\s*[}\]]", text))


def _check_no_symlink_components(base: Path, target: Path) -> None:
    """Reject symlink/reparse components from `base` down to `target`."""
    try:
        rel = target.relative_to(base)
    except ValueError:
        rel = Path(target.name)
        base = target.parent
    cur = base
    for part in rel.parts:
        cur = cur / part
        if not cur.exists() and not os.path.lexists(cur):
            break
        lst = os.lstat(cur)
        attrs = int(getattr(lst, "st_file_attributes", 0))
        if stat.S_ISLNK(lst.st_mode) or (attrs & _REPARSE_POINT_ATTR):
            raise WorkspaceSecurityError(f"Refusing symlink or reparse-point path: {cur}")


def _backup_outside_repo(target: Path, workspace_root: Path) -> Path:
    cache_dir = default_workspace_cache_dir(workspace_root)
    backup_dir = cache_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(backup_dir, 0o700)
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", target.name)
    bpath = backup_dir / f"{safe_name}.{stamp}.bak"
    shutil.copy2(target, bpath)
    with contextlib.suppress(OSError):
        os.chmod(bpath, 0o600)
    return bpath


def _atomic_write_private(target: Path, text: str, *, anchor_dir: Path) -> None:
    """Write `text` atomically (mode 0600) after verifying no symlink/reparse escape."""
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    _check_no_symlink_components(anchor_dir, target)

    if sys.platform != "win32":
        dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        dfd = os.open(parent, dir_flags)
        try:
            fd, tmp_name = tempfile.mkstemp(prefix=".ontograph-", suffix=".tmp", dir=parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(text)
                    fh.flush()
                    os.fsync(fh.fileno())
                with contextlib.suppress(OSError):
                    os.chmod(tmp_name, 0o600)
                os.replace(tmp_name, target)
            except Exception:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_name)
                raise
        finally:
            os.close(dfd)
        return

    fd, tmp_name = tempfile.mkstemp(prefix=".ontograph-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _get_nested_dict(data: dict[str, Any], root_key: str, *, create: bool) -> dict[str, Any] | None:
    cur: dict[str, Any] = data
    for seg in root_key.split("."):
        val = cur.get(seg)
        if val is None:
            if not create:
                return None
            val = {}
            cur[seg] = val
        if not isinstance(val, dict):
            raise ValueError(f"Expected JSON object at {root_key!r}, found {type(val).__name__}")
        cur = val
    return cur


def _merge_json_text(
    existing_text: str | None,
    snippet_text: str,
    *,
    root_key: str,
    server_name: str,
) -> tuple[str, Literal["created", "merged", "unchanged", "manual"], str]:
    snippet_obj = json.loads(snippet_text)
    new_parent = _get_nested_dict(snippet_obj, root_key, create=False)
    if new_parent is None or server_name not in new_parent:
        raise ValueError(f"Generated snippet missing {root_key}.{server_name}")
    new_entry = new_parent[server_name]

    if existing_text is None:
        return json.dumps(snippet_obj, indent=2, ensure_ascii=False) + "\n", "created", "new file"
    if not existing_text.strip():
        return json.dumps(snippet_obj, indent=2, ensure_ascii=False) + "\n", "merged", "empty file"
    if _strip_jsonc_check(existing_text):
        schema_url = str(snippet_obj["$schema"]) if "$schema" in snippet_obj else None
        rendered, act_jc, reason = set_jsonc_nested_entry(
            existing_text,
            root_key=root_key,
            server_name=server_name,
            entry_value=new_entry,
            schema_url=schema_url,
        )
        parse_jsonc(rendered)
        return rendered, act_jc, reason
    existing_obj = json.loads(existing_text)
    if not isinstance(existing_obj, dict):
        raise ValueError("Existing JSON config root must be an object.")
    if "$schema" in snippet_obj and "$schema" not in existing_obj:
        existing_obj["$schema"] = snippet_obj["$schema"]
    target_parent = _get_nested_dict(existing_obj, root_key, create=True)
    assert target_parent is not None
    if target_parent.get(server_name) == new_entry:
        return existing_text, "unchanged", "already configured identically"
    target_parent[server_name] = new_entry
    rendered = json.dumps(existing_obj, indent=2, ensure_ascii=False) + "\n"
    json.loads(rendered)
    return rendered, "merged", "merged preserving unrelated settings"


def _remove_json_entry(
    existing_text: str,
    *,
    root_key: str,
    server_name: str,
) -> tuple[str, Literal["removed", "not_found", "manual"], str]:
    if _strip_jsonc_check(existing_text):
        updated, act_jc, reason = remove_jsonc_nested_entry(
            existing_text, root_key=root_key, server_name=server_name
        )
        parse_jsonc(updated)
        return updated, act_jc, reason
    obj = json.loads(existing_text)
    if not isinstance(obj, dict):
        raise ValueError("Existing JSON config root must be an object.")
    parent = _get_nested_dict(obj, root_key, create=False)
    if parent is None or server_name not in parent:
        return existing_text, "not_found", f"No '{server_name}' entry present."
    del parent[server_name]
    rendered = json.dumps(obj, indent=2, ensure_ascii=False) + "\n"
    json.loads(rendered)
    return rendered, "removed", f"removed '{server_name}' entry"


def _toml_section_bounds(lines: list[str], server_name: str) -> tuple[int, int] | None:
    """Locate `[mcp_servers.<server_name>]` (or quoted equivalent) line span `[start, end)`."""
    header_re = re.compile(
        rf"^\s*\[mcp_servers\.(?:{re.escape(server_name)}|\"{re.escape(server_name)}\")\s*\]\s*$"
    )
    any_header_re = re.compile(r"^\s*\[")
    start: int | None = None
    for idx, line in enumerate(lines):
        if start is None:
            if header_re.match(line):
                start = idx
        elif any_header_re.match(line):
            return start, idx
    if start is not None:
        return start, len(lines)
    return None


def _merge_toml_text(
    existing_text: str | None,
    snippet_text: str,
    *,
    server_name: str,
) -> tuple[str, Literal["created", "merged", "unchanged"], str]:
    snippet_obj = tomllib.loads(snippet_text)
    new_entry = snippet_obj["mcp_servers"][server_name]
    if existing_text is None:
        return snippet_text.rstrip() + "\n", "created", "new file"
    existing_obj = tomllib.loads(existing_text)
    if existing_obj.get("mcp_servers", {}).get(server_name) == new_entry:
        return existing_text, "unchanged", "already configured identically"
    lines = existing_text.splitlines()
    bounds = _toml_section_bounds(lines, server_name)
    block = snippet_text.rstrip().splitlines()
    if bounds is not None:
        s, e = bounds
        # Preserve trailing blank line separating sections if present.
        tail = lines[e:]
        if tail and tail[0].strip() != "":
            merged_lines = [*lines[:s], *block, "", *tail]
        else:
            merged_lines = [*lines[:s], *block, *tail]
    else:
        sep = [""] if lines and lines[-1].strip() != "" else []
        merged_lines = [*lines, *sep, *block]
    rendered = "\n".join(merged_lines).rstrip() + "\n"
    parsed = tomllib.loads(rendered)
    assert parsed["mcp_servers"][server_name] == new_entry
    return rendered, "merged", "merged preserving unrelated TOML sections"


def _remove_toml_entry(
    existing_text: str,
    *,
    server_name: str,
) -> tuple[str, Literal["removed", "not_found"], str]:
    parsed = tomllib.loads(existing_text)
    if server_name not in parsed.get("mcp_servers", {}):
        return existing_text, "not_found", f"No '{server_name}' entry present."
    lines = existing_text.splitlines()
    bounds = _toml_section_bounds(lines, server_name)
    if bounds is None:
        return existing_text, "not_found", f"No '[mcp_servers.{server_name}]' table found."
    s, e = bounds
    kept = lines[:s] + lines[e:]
    rendered = ("\n".join(kept).strip() + "\n") if kept and "\n".join(kept).strip() else ""
    if rendered:
        re_parsed = tomllib.loads(rendered)
        assert server_name not in re_parsed.get("mcp_servers", {})
    return rendered, "removed", f"removed '{server_name}' section"


def apply_config_update(
    *,
    target: Path | None,
    anchor_dir: Path,
    workspace_root: Path,
    fmt: str,
    root_key: str,
    server_name: str,
    snippet_text: str,
    disconnect: bool = False,
    repair: bool = False,
) -> ConfigUpdateResult:
    """Safely create, merge, or remove only `server_name` without losing unrelated config."""
    if target is None:
        return ConfigUpdateResult("manual", None, None, "GUI-only client config.", snippet_text)
    _check_no_symlink_components(anchor_dir, target)
    exists = target.exists()
    existing_text = target.read_text(encoding="utf-8") if exists else None

    if disconnect:
        if existing_text is None:
            return ConfigUpdateResult("not_found", target, None, "Config file absent.", "")
        if fmt == "toml":
            updated, act_t, reason = _remove_toml_entry(existing_text, server_name=server_name)
            if act_t == "not_found":
                return ConfigUpdateResult("not_found", target, None, reason, existing_text)
        else:
            updated, act_j, reason = _remove_json_entry(
                existing_text, root_key=root_key, server_name=server_name
            )
            if act_j != "removed":
                return ConfigUpdateResult(act_j, target, None, reason, existing_text)
        backup = _backup_outside_repo(target, workspace_root)
        _atomic_write_private(target, updated, anchor_dir=anchor_dir)
        return ConfigUpdateResult("removed", target, backup, reason, updated)

    try:
        if fmt == "toml":
            rendered, act_mt, reason = _merge_toml_text(
                existing_text, snippet_text, server_name=server_name
            )
            act_final: Literal[
                "created", "merged", "unchanged", "removed", "not_found", "manual"
            ] = act_mt
        else:
            rendered, act_mj, reason = _merge_json_text(
                existing_text, snippet_text, root_key=root_key, server_name=server_name
            )
            act_final = act_mj
    except (json.JSONDecodeError, tomllib.TOMLDecodeError, ValueError):
        if repair and existing_text is not None and server_name in existing_text:
            rendered = snippet_text.rstrip() + "\n"
            act_final = "merged"
            reason = "repaired corrupted OntoGraph-owned config (backup saved)"
        else:
            raise

    if act_final in ("unchanged", "manual"):
        return ConfigUpdateResult(act_final, target, None, reason, rendered)
    written_backup = _backup_outside_repo(target, workspace_root) if exists else None
    _atomic_write_private(target, rendered, anchor_dir=anchor_dir)
    return ConfigUpdateResult(act_final, target, written_backup, reason, rendered)


def apply_rules_update(
    *,
    client: str,
    workspace_root: Path,
    server_name: str = "ontograph",
    disconnect: bool = False,
) -> ConfigUpdateResult:
    rules = generate_ide_rules(client, server_name=server_name)
    target = workspace_root / rules.target_path
    _check_no_symlink_components(workspace_root, target)
    exists = target.exists()
    existing_text = target.read_text(encoding="utf-8") if exists else ""
    start_m = rules.marker_start
    end_m = rules.marker_end
    if disconnect:
        if not exists or start_m not in existing_text or end_m not in existing_text:
            return ConfigUpdateResult("not_found", target, None, "No OntoGraph rules block.", "")
        i0 = existing_text.index(start_m)
        end_idx = existing_text.find(end_m, i0 + len(start_m))
        if end_idx < 0:
            return ConfigUpdateResult("not_found", target, None, "Incomplete rules markers.", "")
        i1 = end_idx + len(end_m)
        before = existing_text[:i0].rstrip()
        after = existing_text[i1:].lstrip()
        # Strip Cursor frontmatter if it was purely OntoGraph's managed file.
        if client == "cursor" and before.startswith("---") and not after and before.endswith("---"):
            before = ""
        backup = _backup_outside_repo(target, workspace_root)
        if not before and not after:
            target.unlink()
            return ConfigUpdateResult("removed", target, backup, "Removed OntoGraph rules file", "")
        cleaned = (before + ("\n\n" if before and after else "") + after).rstrip() + "\n"
        _atomic_write_private(target, cleaned, anchor_dir=workspace_root)
        return ConfigUpdateResult(
            "removed", target, backup, "Removed marked OntoGraph rules block", cleaned
        )
    block = rules.content.strip()
    if exists and start_m in existing_text and end_m in existing_text:
        i0 = existing_text.index(start_m)
        end_idx = existing_text.find(end_m, i0 + len(start_m))
        if end_idx >= 0:
            i1 = end_idx + len(end_m)
            updated = existing_text[:i0] + block + existing_text[i1:]
            if not updated.endswith("\n"):
                updated += "\n"
            if updated == existing_text:
                return ConfigUpdateResult(
                    "unchanged", target, None, "Rules block already current", updated
                )
            backup = _backup_outside_repo(target, workspace_root)
            _atomic_write_private(target, updated, anchor_dir=workspace_root)
            return ConfigUpdateResult(
                "merged", target, backup, "Updated marked OntoGraph rules", updated
            )
    if exists:
        updated = (
            existing_text.rstrip() + "\n\n" + block + "\n"
            if existing_text.strip()
            else rules.content
        )
        backup = _backup_outside_repo(target, workspace_root)
        _atomic_write_private(target, updated, anchor_dir=workspace_root)
        return ConfigUpdateResult(
            "merged", target, backup, "Appended marked OntoGraph rules", updated
        )
    _atomic_write_private(target, rules.content, anchor_dir=workspace_root)
    return ConfigUpdateResult(
        "created", target, None, "Created OntoGraph rules file", rules.content
    )


def _extract_stdio_launch_from_snippet(
    snippet_text: str,
    *,
    fmt: str,
    root_key: str,
    server_name: str,
    workspace_root: Path,
) -> tuple[str | None, list[str]]:
    """Extract `(command, args)` from generated config text, expanding IDE placeholders."""
    try:
        if fmt == "toml":
            parsed = tomllib.loads(snippet_text)
            entry = parsed.get("mcp_servers", {}).get(server_name)
        else:
            parsed_j = parse_jsonc(snippet_text)
            cur: Any = parsed_j
            for seg in root_key.split("."):
                cur = cur.get(seg) if isinstance(cur, dict) else None
            entry = cur.get(server_name) if isinstance(cur, dict) else None
    except Exception:
        return None, []
    if not isinstance(entry, dict):
        return None, []
    raw_cmd = entry.get("command")
    raw_args = entry.get("args")
    cmd: str | None = None
    args: list[str] = []
    if isinstance(raw_cmd, list) and raw_cmd:
        cmd = str(raw_cmd[0])
        args = [str(a) for a in raw_cmd[1:]]
    elif isinstance(raw_cmd, str) and raw_cmd:
        cmd = raw_cmd
        if isinstance(raw_args, list):
            args = [str(a) for a in raw_args]
    if cmd is None:
        return None, []
    ws_str = str(workspace_root)
    expanded: list[str] = []
    for a in args:
        if a in ("${workspaceFolder}", "${CLAUDE_PROJECT_DIR:-.}", "."):
            expanded.append(ws_str)
        else:
            expanded.append(a)
    return cmd, expanded


def verify_stdio_handshake(
    workspace_root: Path,
    *,
    mode: str = "light",
    timeout_s: float = 20.0,
    tool_profile: Literal["full", "compact"] = "full",
    wire_format: Literal["json", "markdown"] = "json",
    command: str | None = None,
    command_args: Sequence[str] | None = None,
    cwd: Path | None = None,
    allow_unindexed: bool = False,
    parent_only: bool = False,
    in_process: bool = False,
) -> tuple[bool, dict[str, Any]]:
    """Verify a real STDIO MCP handshake (`initialize` + `tools/list` + status probe).

    By default launches the actual configured executable and arguments in a real STDIO
    subprocess (`subprocess_verified=True`). Pass `in_process=True` only for unit isolation.
    """
    t0 = time.perf_counter()
    try:
        from mcp import Client, StdioServerParameters
    except ImportError:
        return False, {"error": "mcp_extra_missing", "message": "Install the [mcp] extra first."}

    expected_ws_id: str | None = None if parent_only else workspace_id_for(workspace_root.resolve())
    eff_cmd = command
    eff_args = list(command_args) if command_args is not None else []
    if not in_process and not eff_cmd:
        eff_cmd = sys.executable
        eff_args = [
            "-m",
            "ontograph.cli",
            "serve",
            "--workspace",
            "auto" if parent_only else str(workspace_root),
            "--transport",
            "stdio",
            "--bug-mode",
            mode,
            "--tool-profile",
            tool_profile,
            "--wire-format",
            wire_format,
            "--output-mode",
            "text" if wire_format == "markdown" else "auto",
        ]
    if not in_process and eff_cmd:
        if "--no-auto-index" not in eff_args:
            eff_args.append("--no-auto-index")
        if "--no-live-sync" not in eff_args:
            eff_args.append("--no-live-sync")

    async def _probe_with_client(client: Any) -> dict[str, Any]:
        tools_res = await client.list_tools()
        tool_names = sorted(t.name for t in tools_res.tools)
        wire_bytes = len(
            tools_res.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8")
        )
        if parent_only:
            return {
                "tools_count": len(tool_names),
                "tools": tool_names,
                "wire_bytes": wire_bytes,
                "wire_format": wire_format,
                "tool_profile": tool_profile,
                "index_status": "ON_DEMAND",
                "ranker_status": None,
                "resolved_workspace_id": None,
                "subprocess_verified": not in_process,
                "command_launched": eff_cmd if not in_process else "in_process",
                "is_error": False,
            }
        if tool_profile == "compact":
            status_res = await client.call_tool("expand_context", {"handle": "status"})
        else:
            status_res = await client.call_tool("get_index_status", {})
        sc = getattr(status_res, "structured_content", None) or {}
        index_status: str | None = None
        ranker_info: str | None = None
        if isinstance(sc, dict) and sc.get("st"):
            index_status = str(sc.get("st"))
            caps = sc.get("caps")
            if isinstance(caps, dict):
                ranker_info = str(caps.get("active_ranker") or caps.get("default") or "") or None
        elif status_res.content:
            first_txt = getattr(status_res.content[0], "text", "")
            if first_txt:
                try:
                    parsed_sc = json.loads(first_txt)
                    if isinstance(parsed_sc, dict) and parsed_sc.get("st"):
                        index_status = str(parsed_sc.get("st"))
                except json.JSONDecodeError:
                    first_line = first_txt.splitlines()[0] if first_txt.splitlines() else ""
                    if first_line.startswith("# Status: "):
                        index_status = first_line.removeprefix("# Status: ").strip()
                    for ln in first_txt.splitlines():
                        if ln.startswith("Ranker: "):
                            ranker_info = ln.removeprefix("Ranker: ").strip()
                            break
        return {
            "tools_count": len(tool_names),
            "tools": tool_names,
            "wire_bytes": wire_bytes,
            "wire_format": wire_format,
            "tool_profile": tool_profile,
            "index_status": index_status,
            "ranker_status": ranker_info,
            "resolved_workspace_id": expected_ws_id,
            "subprocess_verified": not in_process,
            "command_launched": eff_cmd if not in_process else "in_process",
            "is_error": bool(getattr(status_res, "is_error", False)),
        }

    async def _run() -> dict[str, Any]:
        if in_process:
            from ontograph.mcp.config import MCPServerConfig
            from ontograph.mcp.server import build_mcp_server

            cfg = MCPServerConfig(
                workspace=workspace_root,
                default_bug_mode=mode,
                tool_profile=tool_profile,
                wire_format=wire_format,
                output_mode="text" if wire_format == "markdown" else "auto",
            )
            srv, st = build_mcp_server(cfg)
            try:
                async with Client(srv) as client:
                    return await _probe_with_client(client)
            finally:
                st.close()

        assert eff_cmd is not None
        probe_env = dict(os.environ)
        probe_env["ONTOGRAPH_SETUP_PROBE"] = "1"
        probe_env.pop("ONTOGRAPH_WORKSPACE", None)
        probe_env.pop("CLAUDE_PROJECT_DIR", None)
        if "PYTHONPATH" not in probe_env:
            src_dir = Path(__file__).resolve().parent.parent
            if (src_dir / "ontograph" / "__init__.py").is_file():
                probe_env["PYTHONPATH"] = str(src_dir)
        params = StdioServerParameters(
            command=eff_cmd,
            args=eff_args,
            cwd=str(cwd or workspace_root),
            env=probe_env,
        )
        async with Client(params) as client:
            return await _probe_with_client(client)

    try:
        detail = asyncio.run(asyncio.wait_for(_run(), timeout=timeout_s))
    except Exception as exc:
        return False, {
            "error": type(exc).__name__,
            "message": str(exc),
            "subprocess_verified": not in_process,
            "command_launched": eff_cmd if not in_process else "in_process",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    detail["elapsed_ms"] = elapsed_ms
    expected_tools = 3 if tool_profile == "compact" else 7
    valid_statuses = (
        ("ON_DEMAND",)
        if parent_only
        else (("OK", "NOT_READY", "NOT_INDEXED", "INDEXING") if allow_unindexed else ("OK",))
    )
    wire_ok = True if tool_profile != "compact" else (int(detail.get("wire_bytes", 0)) <= 1_900)
    ok = (
        detail["tools_count"] == expected_tools
        and wire_ok
        and not detail["is_error"]
        and detail["index_status"] in valid_statuses
    )
    return ok, detail


class _TermUI:
    """Restrained terminal typography respecting NO_COLOR, --plain-text, and non-UTF8 terminals."""

    def __init__(self, *, plain_text: bool = False) -> None:
        is_tty = bool(getattr(sys.stdout, "isatty", lambda: False)())
        dumb = os.environ.get("TERM", "").lower() == "dumb"
        no_color = bool(os.environ.get("NO_COLOR", ""))
        enc = (getattr(sys.stdout, "encoding", "") or "").lower()
        self.ascii_only = plain_text or dumb or ("utf" not in enc)
        self.color = is_tty and not plain_text and not dumb and not no_color
        self.ok = "[OK]" if self.ascii_only else "✓"
        self.warn = "[!]" if self.ascii_only else "!"
        self.err = "[X]" if self.ascii_only else "✗"
        self.dot = "*" if self.ascii_only else "•"
        self.arrow = ">" if self.ascii_only else "▸"
        self.dash = "-" if self.ascii_only else "—"

    def _wrap(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.color else text

    def bold(self, text: str) -> str:
        return self._wrap("1", text)

    def dim(self, text: str) -> str:
        return self._wrap("2", text)

    def good(self, text: str) -> str:
        return self._wrap("32", text)

    def caution(self, text: str) -> str:
        return self._wrap("33", text)

    def fail(self, text: str) -> str:
        return self._wrap("31", text)


def _client_label(cid: str) -> str:
    for _n, cid_i, lbl in _MENU_CLIENTS:
        if cid_i == cid:
            return lbl
    cap = HOST_CAPABILITIES.get(cid)
    return cap.label if cap is not None else cid


def human_capability_summary(cid: str) -> str:
    """Plain-English capability description (L.5) without internal jargon or false claims."""
    cap = HOST_CAPABILITIES.get(cid)
    if cap is None:
        return "Code intelligence"
    if cap.native_hook_supported and cap.default_capability_state == "model_delivery_verified":
        return "Code intelligence + automatic output optimization"
    if cap.native_hook_supported:
        return "Code intelligence + terminal hook config (unverified locally)"
    return "Code intelligence (automatic terminal optimization unavailable)"


def _tier_badge(cid: str) -> str:
    return human_capability_summary(cid)


def _can_use_tty_picker(*, plain_text: bool) -> bool:
    if plain_text or os.environ.get("TERM", "").lower() == "dumb":
        return False
    in_tty = getattr(sys.stdin, "isatty", lambda: False)()
    out_tty = getattr(sys.stdout, "isatty", lambda: False)()
    return bool(in_tty and out_tty)


def _read_key() -> str:
    if sys.platform == "win32":
        import msvcrt

        ch = msvcrt.getwch()  # type: ignore[attr-defined]
        if ch in ("\x00", "\xe0"):
            k2 = msvcrt.getwch()  # type: ignore[attr-defined]
            return {"H": "UP", "P": "DOWN"}.get(k2, "")
        return ch
    import termios
    import tty

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x1b":
            seq = sys.stdin.read(2)
            if seq == "[A":
                return "UP"
            if seq == "[B":
                return "DOWN"
            return "ESC"
        return ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def _prompt_clients_tty(detected: list[dict[str, Any]], *, plain_text: bool = False) -> list[str]:
    ui = _TermUI(plain_text=plain_text)
    det_ids = {d["id"] for d in detected}
    items = [(cid, label) for _n, cid, label in _MENU_CLIENTS]
    selected = {cid for cid, _lbl in items if cid in det_ids}
    idx = 0
    while True:
        hdr = ui.bold(f"OntoGraph Setup {ui.dash} Select your coding agent(s)")
        print(f"\033[2J\033[H  {hdr}")
        nav = "Up/Down move, Space toggle, Enter confirm, q cancel"
        print("  " + ui.dim(nav) + "\n")
        for i, (cid, label) in enumerate(items):
            cur = ui.arrow if i == idx else " "
            chk = "x" if cid in selected else " "
            det = " [installed]" if cid in det_ids else ""
            cap_txt = ui.dim(human_capability_summary(cid))
            print(f"  {cur} [{chk}] {label:<20s}{det}")
            print(f"        {cap_txt}")
        key = _read_key()
        if key == "UP":
            idx = (idx - 1) % len(items)
        elif key == "DOWN":
            idx = (idx + 1) % len(items)
        elif key == " ":
            cid = items[idx][0]
            if cid in selected:
                selected.remove(cid)
            else:
                selected.add(cid)
        elif key in ("\r", "\n"):
            return [cid for cid, _lbl in items if cid in selected]
        elif key in ("\x03", "q", "Q", "ESC"):
            raise KeyboardInterrupt()
        elif key == "\x04":
            raise EOFError()


def _prompt_clients(
    detected: list[dict[str, Any]], *, plain_text: bool = False
) -> list[str]:
    if detected and _can_use_tty_picker(plain_text=plain_text):
        return _prompt_clients_tty(detected, plain_text=plain_text)

    ui = _TermUI(plain_text=plain_text)
    print("\n  " + ui.bold("OntoGraph"))
    print("  Local code intelligence for your coding agents.\n")
    if len(detected) == 1:
        one = detected[0]
        cap_s = human_capability_summary(str(one["id"]))
        print(f"  Detected coding agent: {ui.bold(str(one['label']))}")
        print(f"    {ui.dim(cap_s)}")
        ans = input(f"  Connect {one['label']}? [Y/n/other] ").strip().lower()
        if ans in ("", "y", "yes"):
            return [str(one["id"])]
        if ans in ("n", "no"):
            return []
    elif detected:
        print("  Detected coding agents:")
        for item in detected:
            print(f"    {ui.dot} {item['label']}")
            print(f"      {ui.dim(human_capability_summary(str(item['id'])))}")
        print()
    else:
        print("  No supported coding agents were detected automatically.")
        print("  OntoGraph will not install editors or edit absent agent configs.")
        print("  Choose an agent manually below, pick 8 (Generic), or enter `0` for CLI-only.\n")

    print(
        f"  Select coding agent(s) {ui.dash} "
        "comma-separated for multiple (or `all` for detected):\n"
    )
    for num, cid, label in _MENU_CLIENTS:
        print(f"    {num:>2s}. {label:<20s} {ui.dash} {human_capability_summary(cid)}")
    print(
        f"     0. CLI-only mode        {ui.dash} "
        "local terminal optimization only (no editor changes)"
    )
    default_hint = (
        " [Enter for all detected]"
        if len(detected) > 1
        else (f" [Enter for {detected[0]['id']}]" if len(detected) == 1 else " [Enter for cli]")
    )
    raw = input(f"\n  Selection{default_hint}: ").strip().lower()
    if not raw:
        if detected:
            return [str(d["id"]) for d in detected]
        return []
    if raw in ("0", "cli", "cli-only"):
        return []
    if raw == "all" and detected:
        return [str(d["id"]) for d in detected]
    mapping = {num: cid for num, cid, _label in _MENU_CLIENTS}
    picked = [mapping.get(part.strip(), part.strip()) for part in raw.split(",") if part.strip()]
    return _parse_client_list(picked)


def _prompt_project_directory(
    ui: _TermUI, *, max_attempts: int = 3
) -> tuple[Path, bool, tuple[str, ...], str, bool]:
    """Prompt for a valid project or projects folder when launched from a protected dir (M.2)."""
    print("\n  Where are your coding projects?")
    print("  OntoGraph never indexes your home, root, or system directory.")
    print("  Enter a project folder or a parent projects folder (e.g. ~/Code).")
    print("  Authorizing a parent folder does not index every repository inside it.\n")
    last_exc: WorkspaceSecurityError | None = None
    for attempt in range(max_attempts):
        raw_p = input("  Project or projects folder path(s): ").strip()
        parts = [p.strip() for p in raw_p.split(",") if p.strip()]
        try:
            if not parts:
                raise WorkspaceSecurityError("No project directory path provided.")
            validated = [_validate_workspace_path(p) for p in parts]
        except WorkspaceSecurityError as exc:
            last_exc = exc
            if attempt + 1 < max_attempts:
                print(f"  {ui.fail(ui.err)} {exc}")
                continue
            raise
        if len(validated) == 1:
            chosen = validated[0]
            if _is_parent_projects_dir(chosen):
                return chosen, True, (str(chosen),), "global", True
            return chosen, False, (), "auto", False
        return validated[0], True, tuple(str(p) for p in validated), "global", True
    assert last_exc is not None
    raise last_exc


def _prompt_workspace_scope(
    root: Path,
) -> tuple[bool, tuple[str, ...], str]:
    """Interactive project authorization step (L.6): 'Where are your coding projects?'"""
    from ontograph.mcp.workspace_resolver import is_forbidden_workspace_root

    parent = root.parent
    parent_safe = parent != root and not is_forbidden_workspace_root(parent)
    print("\n  Where are your coding projects?")
    print("  Only authorized project folders will be accessed.")
    print("  Authorizing a parent folder does not index every repository inside it.\n")
    print(f"    1. Current project only: {root}")
    if parent_safe:
        print(f"    2. Projects folder: {parent} (auto-handles projects you open inside)")
        print("    3. Enter custom project folder(s) (comma-separated for multiple)")
        choice = input("\n  Choose access scope [1/2/3, default 1]: ").strip()
    else:
        print("    2. Enter custom project folder(s) (home, system & credential dirs refused)")
        choice = input("\n  Choose access scope [1/2, default 1]: ").strip()
        if choice == "2":
            choice = "3"

    if choice == "2" and parent_safe:
        return True, (str(parent),), "global"
    if choice == "3":
        raw_p = input("  Project directory path(s): ").strip()
        parts = [p.strip() for p in raw_p.split(",") if p.strip()]
        if not parts:
            raise WorkspaceSecurityError("No project directory path provided.")
        validated = tuple(str(_validate_workspace_path(p)) for p in parts)
        return True, validated, "global"
    return False, (), "auto"


def format_indexing_stages(
    *,
    raw_state: str,
    files_discovered: int = 0,
    files_eligible: int = 0,
    files_processed: int = 0,
    files_indexed: int = 0,
    elapsed_ms: float = 0.0,
) -> list[dict[str, str]]:
    """Produce truthful user-facing indexing stage rows without fabricating % or ETA (L.10)."""
    st = raw_state.upper()
    total = files_eligible if files_eligible > 0 else files_discovered
    if st == "READY":
        idx_lbl = f"Done ({files_indexed:,} files)" if files_indexed > 0 else "Done"
        return [
            {"label": "Discovering source files", "status": "Done"},
            {"label": "Building code understanding", "status": idx_lbl},
            {"label": "Linking dependencies", "status": "Done"},
            {"label": "Preparing search", "status": "Done"},
        ]
    if st == "FAILED":
        return [
            {"label": "Discovering source files", "status": "Done" if total > 0 else "Failed"},
            {"label": "Building code understanding", "status": "Failed"},
            {"label": "Linking dependencies", "status": "Pending"},
            {"label": "Preparing search", "status": "Pending"},
        ]
    if st in ("NOT_INDEXED", ""):
        return [
            {"label": "Discovering source files", "status": "Pending"},
            {"label": "Building code understanding", "status": "Pending"},
            {"label": "Linking dependencies", "status": "Pending"},
            {"label": "Preparing search", "status": "Pending"},
        ]
    if st == "DISCOVERING":
        disc_s = (
            f"{files_discovered:,} files found"
            if files_discovered > 0
            else "In progress"
        )
        return [
            {"label": "Discovering source files", "status": disc_s},
            {"label": "Building code understanding", "status": "Pending"},
            {"label": "Linking dependencies", "status": "Pending"},
            {"label": "Preparing search", "status": "Pending"},
        ]
    if st == "FINALIZING":
        built_s = f"{files_processed:,} / {total:,} files" if total > 0 else "Done"
        return [
            {"label": "Discovering source files", "status": "Done"},
            {"label": "Building code understanding", "status": built_s},
            {"label": "Linking dependencies", "status": "In progress"},
            {"label": "Preparing search", "status": "In progress"},
        ]
    # INDEXING / UPDATING / STALE / PAUSED
    if total > 0 and files_processed > 0:
        pct = round(min(99.9, (files_processed / total) * 100.0), 1)
        build_s = f"{files_processed:,} / {total:,} files ({pct:.1f}%)"
    elif files_processed > 0:
        el_s = f" ({elapsed_ms / 1000.0:.1f}s)" if elapsed_ms >= 1000.0 else ""
        build_s = f"{files_processed:,} files processed{el_s}"
    else:
        build_s = "In progress"
    if st == "PAUSED":
        build_s = f"Paused ({build_s})"
    return [
        {"label": "Discovering source files", "status": "Done"},
        {"label": "Building code understanding", "status": build_s},
        {"label": "Linking dependencies", "status": "Pending"},
        {"label": "Preparing search", "status": "Pending"},
    ]


def _friendly_error_guidance(exc: BaseException) -> tuple[str, str]:
    """Translate technical exceptions into one clear problem + next action (L.15)."""
    import errno as _errno

    if isinstance(exc, KeyboardInterrupt):
        return "Setup cancelled.", "Re-run `ontograph setup` whenever you are ready."
    if isinstance(exc, WorkspaceSecurityError):
        return (
            str(exc),
            "Choose a specific coding project folder (or run with "
            "`--workspace /path/to/your/project` or "
            "`--dynamic --allowed-root /path/to/projects --scope global`).",
        )
    if isinstance(exc, PermissionError):
        return (
            f"Permission denied: {exc}",
            "Check folder write permissions or pass a writable config/cache location.",
        )
    if isinstance(exc, MemoryError):
        return (
            "Insufficient memory to complete preparation.",
            "Close heavy apps or wait for background indexing on smaller project folders.",
        )
    if isinstance(exc, (json.JSONDecodeError, tomllib.TOMLDecodeError)):
        return (
            f"Existing client configuration file could not be parsed ({exc}).",
            "Run `ontograph setup --repair` to back up and fix OntoGraph-owned config, "
            "or fix syntax errors in the client config file.",
        )
    if isinstance(exc, OSError) and exc.errno == _errno.ENOSPC:
        return (
            "Not enough free disk space for index storage.",
            "Free disk space (or clean old caches under `~/.cache/ontograph`) and retry.",
        )
    if isinstance(exc, FileNotFoundError):
        return (
            f"Required file or folder not found: {exc}",
            "Check the path and run `ontograph setup` again.",
        )
    return (
        str(exc),
        "Run `ontograph doctor` for detailed diagnostics, or `ontograph setup --repair`.",
    )


def _compute_connection_state(
    *,
    client: str,
    config_ok: bool,
    runtime_verified: bool,
    indexing_ready: bool,
    live_connections: list[dict[str, Any]],
) -> str:
    """Honest L.11 state classifier: never reports CONNECTED unless a live host is verified."""
    if not config_ok:
        return "FAILED"
    has_live = any(
        bool(c.get("live"))
        and (
            client in str(c.get("client_name", "")).lower()
            or str(c.get("client_name", "")).lower() in ("mcp-client", "")
        )
        for c in live_connections
    )
    if has_live:
        return "READY" if indexing_ready else "LIMITED"
    if runtime_verified:
        return "RESTART_REQUIRED"
    return "CONFIGURED"


def build_status_report(
    workspace: Path,
    *,
    cache_dir: Path | None = None,
    plain_text: bool = False,
) -> tuple[dict[str, Any], str]:
    """Answer all 7 L.14 user questions truthfully in both JSON and clean human text."""
    from ontograph.index.lifecycle import LifecycleConfig, WorkspaceLifecycleManager
    from ontograph.mcp.observability import load_live_host_connections
    from ontograph.mcp.workspace_resolver import is_forbidden_workspace_root

    ui = _TermUI(plain_text=plain_text)
    pkg_ok, pkg_id = verify_package_identity()
    exe_path = resolve_ontograph_executable()
    on_path = bool(shutil.which("ontograph") or shutil.which("ontograph-mcp"))

    forbidden_cwd = is_forbidden_workspace_root(workspace)
    raw: dict[str, Any] = {}
    if forbidden_cwd:
        st_upper = "NO_PROJECT"
        norm_state = "no_project"
        f_disc = f_elig = f_proc = f_idx = denom = 0
        pct: float | None = None
        ws_id = ""
        stages: list[dict[str, str]] = []
    else:
        mgr = WorkspaceLifecycleManager(
            workspace,
            cache_dir=cache_dir,
            config=LifecycleConfig(auto_first_index=False, live_sync=False),
        )
        raw = mgr.status()
        st_upper = str(raw.get("state", "NOT_INDEXED")).upper()
        norm_map = {
            "NOT_INDEXED": "not_indexed",
            "DISCOVERING": "indexing",
            "INDEXING": "indexing",
            "FINALIZING": "indexing",
            "PAUSED": "indexing",
            "READY": "ready",
            "UPDATING": "updating",
            "STALE": "updating",
            "FAILED": "failed",
        }
        norm_state = norm_map.get(st_upper, "not_indexed")
        f_disc = int(raw.get("files_discovered", 0) or 0)
        f_elig = int(raw.get("files_eligible", 0) or 0)
        f_proc = int(raw.get("files_processed", 0) or 0)
        f_idx = int(raw.get("files_indexed", 0) or 0)
        denom = f_elig if f_elig > 0 else f_disc
        # Never fabricate percentage unless a valid known denominator exists (L.10).
        pct = (
            100.0
            if norm_state == "ready"
            else (
                round(min(99.9, (f_proc / denom) * 100.0), 1)
                if (denom > 0 and st_upper not in ("DISCOVERING", "NOT_INDEXED"))
                else None
            )
        )
        ws_id = str(raw.get("workspace_id", "") or "")
        stages = format_indexing_stages(
            raw_state=st_upper,
            files_discovered=f_disc,
            files_eligible=f_elig,
            files_processed=f_proc,
            files_indexed=f_idx,
            elapsed_ms=float(raw.get("elapsed_ms", 0.0) or 0.0),
        )

    ownership = InstallOwnershipRegistry().load().get("entries", {})
    live_conns = load_live_host_connections(workspace_id=ws_id or None)
    live_active = [c for c in live_conns if c.get("live")]

    configured_clients: list[dict[str, Any]] = []
    seen_cids: set[str] = set()
    for ent in ownership.values():
        if not isinstance(ent, dict):
            continue
        cid = str(ent.get("client") or "").strip().lower()
        if not cid or cid in seen_cids:
            continue
        seen_cids.add(cid)
        mcp_t = ent.get("mcp_target")
        cfg_exists = bool(isinstance(mcp_t, str) and Path(mcp_t).is_file())
        ad_t = ent.get("adapter_target")
        ad_exists = bool(isinstance(ad_t, str) and Path(ad_t).is_file())
        c_state = _compute_connection_state(
            client=cid,
            config_ok=cfg_exists,
            runtime_verified=bool(exe_path is not None),
            indexing_ready=(norm_state == "ready"),
            live_connections=live_active,
        )
        configured_clients.append(
            {
                "client": cid,
                "label": _client_label(cid),
                "config_target": mcp_t,
                "config_exists": cfg_exists,
                "native_optimization": ad_exists,
                "capability_summary": human_capability_summary(cid),
                "connection_state": c_state,
            }
        )

    if norm_state == "failed":
        overall_state = "FAILED"
    elif not configured_clients:
        overall_state = "READY" if norm_state == "ready" else "CONFIGURED"
    elif any(c["connection_state"] == "READY" for c in configured_clients):
        overall_state = "READY"
    elif any(c["connection_state"] == "LIMITED" for c in configured_clients):
        overall_state = "LIMITED"
    elif any(c["connection_state"] == "RESTART_REQUIRED" for c in configured_clients):
        overall_state = "RESTART_REQUIRED"
    elif all(c["connection_state"] == "FAILED" for c in configured_clients):
        overall_state = "FAILED"
    else:
        overall_state = "CONFIGURED"

    native_opt_clients = [c["label"] for c in configured_clients if c["native_optimization"]]
    term_summary = (
        f"Active ({', '.join(native_opt_clients)})"
        if native_opt_clients
        else "CLI fallback (`ontograph run -- <cmd>`); native hooks unavailable"
    )

    if not pkg_ok or exe_path is None:
        next_action = "Reinstall with `uv tool install ontograph-mcp` and ensure it is on PATH."
    elif norm_state == "failed":
        next_action = "Run `ontograph setup --repair` to rebuild the workspace index."
    elif not configured_clients:
        next_action = "Run `ontograph setup` to connect your coding agent(s)."
    elif overall_state == "RESTART_REQUIRED":
        lbls = ", ".join(c["label"] for c in configured_clients)
        next_action = f"Reopen {lbls} to activate OntoGraph."
    elif overall_state == "LIMITED" or norm_state == "indexing":
        next_action = (
            "Project preparation is running in the background; you can start coding "
            "(limited search while full graph builds)."
        )
    elif norm_state == "no_project":
        next_action = "Run `ontograph status` inside a coding project folder to inspect its index."
    elif norm_state == "not_indexed":
        next_action = "Open the project in your connected agent or run `ontograph setup`."
    else:
        next_action = f"None {ui.dash} you are ready to code normally."

    payload: dict[str, Any] = {
        "ok": norm_state != "failed",
        "state": norm_state,
        "raw_state": st_upper,
        "connection_state": overall_state,
        "repository": None if forbidden_cwd else raw.get("repository", str(workspace)),
        "workspace_id": ws_id,
        "generation": int(raw.get("generation", 0) or 0),
        "files_indexed": f_idx,
        "files_processed": f_proc,
        "files_total": denom if denom > 0 else None,
        "progress_pct": pct,
        "dirty_count": int(raw.get("dirty_count", 0) or 0),
        "last_error": raw.get("last_error"),
        "installed": {
            "ok": bool(pkg_ok and exe_path is not None),
            "package": pkg_id,
            "executable": str(exe_path) if exe_path else None,
            "on_path": on_path,
        },
        "configured_clients": configured_clients,
        "connected_clients": live_active,
        "terminal_optimization": term_summary,
        "stages": stages,
        "next_action": next_action,
    }

    lines = [
        f"OntoGraph Status ({overall_state})",
        f"  Installed:    {pkg_id}"
        + ("" if on_path else " (not on PATH; add `~/.local/bin` to PATH)"),
    ]
    if configured_clients:
        ag_s = ", ".join(f"{c['label']} [{c['connection_state']}]" for c in configured_clients)
        lines.append(f"  Agents:       {ag_s}")
    else:
        lines.append("  Agents:       None configured yet")
    if live_active:
        conn_s = ", ".join(
            f"{c['client_name']} (pid {c['pid']}, {c['tool_calls']} calls)"
            for c in live_active
        )
        lines.append(f"  Connected:    {conn_s}")
    else:
        lines.append("  Connected:    No active agent session detected")
    if forbidden_cwd:
        lines.append("  Project:      none (run inside a coding project folder to inspect index)")
    else:
        lines.append(f"  Project:      {payload['repository']} ({norm_state})")
    for st_row in stages:
        lines.append(f"    {ui.dot} {st_row['label']:<30s} {st_row['status']}")
    if denom > 10_000 and norm_state == "indexing":
        lines.append(
            "    Note: Very large repositories (10K+ files) may take several minutes "
            "and several GiB of RAM."
        )
    lines.append(f"  Terminal opt: {term_summary}")
    lines.append(f"  Next step:    {next_action}")
    return payload, "\n".join(lines)


def _detect_active_ranker_summary() -> dict[str, Any]:
    """Inspect local model provisioning honestly without importing PyTorch (H.11)."""
    try:
        from ontograph.runtime_manager import inspect_runtime_status

        st = inspect_runtime_status()
        rk = st.get("rankers", {})
        gnn = rk.get("compact_gnn", {})
        lgb = rk.get("lgb_tuned", {})
        if gnn.get("bundle_verified") and gnn.get("runtime_installed"):
            from ontograph.inference.config import InferenceConfig as _SetupInfCfg
            from ontograph.inference.config import resolve_compact_gnn_bundle_source

            _bdir, bsrc = resolve_compact_gnn_bundle_source(_SetupInfCfg())
            selected = f"compact_gnn (Pure-NumPy Rel-GATv2, source={bsrc})"
        elif lgb.get("bundle_verified") and lgb.get("runtime_installed"):
            selected = "lgb_tuned"
        else:
            selected = "light_c1 (deterministic lexical+graph fallback; model weights absent)"
        return {
            "active_ranker": selected,
            "gnn_verified": bool(gnn.get("bundle_verified")),
            "gnn_backend": st.get("gnn_backend", "numpy"),
            "auto_download_allowed": False,
        }
    except Exception:
        return {
            "active_ranker": "light_c1 (deterministic fallback)",
            "gnn_verified": False,
            "gnn_backend": "numpy",
            "auto_download_allowed": False,
        }


def _emit(payload: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))


def run_setup(args: argparse.Namespace) -> int:
    """Execute interactive or non-interactive OntoGraph setup."""
    from ontograph.api import get_index_ready_meta
    from ontograph.cli import main as cli_main

    as_json = bool(getattr(args, "json", False))
    ui = _TermUI(plain_text=bool(getattr(args, "plain_text", False)))
    try:
        env_ok, env_notes = _check_environment()
        pkg_ok, pkg_identity = verify_package_identity()
        if not pkg_ok:
            env_notes.append(
                "Active package identity could not be verified as `ontograph-mcp` "
                "(ensure unrelated PyPI `ontograph` is not installed)."
            )
        if not env_ok:
            if as_json:
                _emit({"ok": False, "stage": "environment", "notes": env_notes}, as_json=True)
            else:
                for note in env_notes:
                    print(f"  {ui.err} {note}", file=sys.stderr)
            return 2

        raw_ws = str(getattr(args, "workspace", ".") or ".")
        explicit_ws = raw_ws.strip() not in ("", ".")
        scope = str(getattr(args, "scope", "auto"))
        dynamic_ws = bool(getattr(args, "dynamic", False))
        allowed_roots = tuple(
            str(_validate_workspace_path(str(x)))
            for x in (getattr(args, "allowed_root", None) or ())
        )
        is_interactive = not as_json and not getattr(args, "yes", False)
        parent_only = False
        launch_forbidden = False
        if explicit_ws:
            root = _validate_workspace_path(raw_ws)
        else:
            try:
                root = _validate_workspace_path(raw_ws)
            except WorkspaceSecurityError:
                if dynamic_ws and allowed_roots:
                    root = Path(allowed_roots[0])
                    parent_only = True
                    if scope == "auto":
                        scope = "global"
                elif (
                    is_interactive
                    and not getattr(args, "rollback", False)
                    and not getattr(args, "disconnect", False)
                ):
                    launch_forbidden = True
                    root = Path.home()
                else:
                    raise

        detected = detect_installed_clients()
        clients = _parse_client_list(getattr(args, "client", None))
        cli_only_mode = False
        if not clients:
            if getattr(args, "all_detected", False):
                if not getattr(args, "yes", False) and as_json:
                    raise ValueError("--all-detected requires --yes in non-interactive JSON mode.")
                clients = [str(d["id"]) for d in detected]
                if not clients:
                    raise ValueError("No supported coding clients were detected locally.")
            elif not is_interactive:
                if len(detected) == 1 and getattr(args, "yes", False) and not as_json:
                    clients = [str(detected[0]["id"])]
                else:
                    raise ValueError(
                        "--client (or --all-detected --yes) is required in non-interactive mode."
                    )
            else:
                clients = _prompt_clients(
                    detected, plain_text=bool(getattr(args, "plain_text", False))
                )
                if not clients:
                    cli_only_mode = True

        if cli_only_mode:
            rank_info = _detect_active_ranker_summary()
            if launch_forbidden or parent_only:
                print(f"\n  {ui.good(ui.ok)} CLI-only mode ready (protected directory not indexed)")
                print(f"  Ranker:   {rank_info['active_ranker']}")
                print("  Index:    Run `ontograph index /path/to/your/project` inside a repo")
                print("  Terminal: Wrap noisy commands with `ontograph run -- <cmd>`")
                return 0
            idx_rc = cli_main(["index", str(root)])
            if idx_rc != 0:
                return idx_rc
            print(f"\n  {ui.good(ui.ok)} CLI-only setup ready for {root}")
            print(f"  Ranker:   {rank_info['active_ranker']}")
            print("  Terminal: Wrap noisy commands with `ontograph run -- <cmd>`")
            return 0

        server_name = str(getattr(args, "server_name", "ontograph")).strip() or "ontograph"
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", server_name):
            raise ValueError(f"Invalid server name: {server_name!r}")

        if launch_forbidden:
            root, dynamic_ws, allowed_roots, scope, parent_only = _prompt_project_directory(ui)
        elif (
            is_interactive
            and not dynamic_ws
            and not allowed_roots
            and scope == "auto"
            and not parent_only
            and not getattr(args, "disconnect", False)
            and not getattr(args, "rollback", False)
            and not getattr(args, "dry_run", False)
        ):
            dynamic_ws, allowed_roots, scope = _prompt_workspace_scope(root)
            if allowed_roots:
                from ontograph.mcp.workspace_resolver import is_within_allowed_roots

                allowed_paths = tuple(Path(ar) for ar in allowed_roots)
                if not is_within_allowed_roots(root, allowed_paths):
                    root = allowed_paths[0]
                    parent_only = len(allowed_paths) > 1 or _is_parent_projects_dir(root)
        for ar in allowed_roots:
            _validate_workspace_path(ar)

        # Rollback flow (restores latest outside-repo backup for MCP + native adapter configs).
        if getattr(args, "rollback", False):
            rb_results: list[dict[str, Any]] = []
            for cid in clients:
                target, display_target, _rk = _resolve_target_path(cid, root, scope)
                anchor_dir = (
                    _resolve_home_rel(display_target)[1]
                    if (target is not None and display_target.startswith("~/"))
                    else root
                )
                ad_target, _ad_disp, ad_anchor = _resolve_adapter_target_path(cid, root, scope)
                if getattr(args, "dry_run", False):
                    rb_results.append(
                        {
                            "ok": True,
                            "action": "dry_run_rollback",
                            "client": cid,
                            "target": str(target) if target else display_target,
                            "adapter_target": str(ad_target) if ad_target else None,
                        }
                    )
                    continue
                r_rb = rollback_config_update(
                    target=target, anchor_dir=anchor_dir, workspace_root=root
                )
                ad_rb = (
                    rollback_config_update(
                        target=ad_target, anchor_dir=ad_anchor, workspace_root=root
                    )
                    if ad_target is not None
                    else None
                )
                rb_results.append(
                    {
                        "ok": r_rb.action == "merged"
                        or (ad_rb is not None and ad_rb.action == "merged"),
                        "action": r_rb.action,
                        "client": cid,
                        "target": str(r_rb.target_path) if r_rb.target_path else display_target,
                        "backup": str(r_rb.backup_path) if r_rb.backup_path else None,
                        "adapter_rollback": ad_rb.action if ad_rb else None,
                        "reason": r_rb.reason,
                    }
                )
            out_rb = (
                rb_results[0]
                if len(rb_results) == 1
                else {"ok": all(r["ok"] for r in rb_results), "clients": rb_results}
            )
            _emit(out_rb, as_json=as_json)
            if not as_json:
                for item in rb_results:
                    mark = ui.ok if item["ok"] else ui.warn
                    print(f"  {mark} [{item['client']}] {item.get('reason', item['action'])}")
            return 0 if out_rb["ok"] else 1

        # Disconnect / uninstall flow (removes ONLY OntoGraph-owned MCP, adapter, and rules).
        ownership = InstallOwnershipRegistry()
        if getattr(args, "disconnect", False):
            disc_results: list[dict[str, Any]] = []
            for cid in clients:
                target, display_target, root_key = _resolve_target_path(cid, root, scope)
                anchor_dir = (
                    _resolve_home_rel(display_target)[1]
                    if (target is not None and display_target.startswith("~/"))
                    else root
                )
                ad_target, _ad_disp, ad_anchor = _resolve_adapter_target_path(cid, root, scope)
                meta = _client_meta(cid)
                fmt = str(meta.get("format", "json"))
                if getattr(args, "dry_run", False):
                    disc_results.append(
                        {
                            "ok": True,
                            "action": "dry_run_disconnect",
                            "client": cid,
                            "target": str(target) if target else display_target,
                            "adapter_target": str(ad_target) if ad_target else None,
                        }
                    )
                    continue
                if is_interactive:
                    ans = (
                        input(
                            f"  Remove OntoGraph ('{server_name}') from {cid} "
                            f"({target or display_target})? [y/N] "
                        )
                        .strip()
                        .lower()
                    )
                    if ans != "y":
                        return 1
                res = apply_config_update(
                    target=target,
                    anchor_dir=anchor_dir,
                    workspace_root=root,
                    fmt=fmt,
                    root_key=root_key,
                    server_name=server_name,
                    snippet_text="",
                    disconnect=True,
                )
                disc_ad_res = (
                    apply_native_adapter_update(
                        client=cid,
                        target=ad_target,
                        anchor_dir=ad_anchor,
                        workspace_root=root,
                        disconnect=True,
                    )
                    if ad_target is not None
                    else None
                )
                rules_rm = apply_rules_update(
                    client=cid, workspace_root=root, server_name=server_name, disconnect=True
                )
                ownership.remove(f"{cid}:{target or display_target}:{server_name}")
                disc_results.append(
                    {
                        "ok": res.action in ("removed", "not_found", "manual"),
                        "action": res.action,
                        "client": cid,
                        "target": str(res.target_path) if res.target_path else display_target,
                        "backup": str(res.backup_path) if res.backup_path else None,
                        "adapter_action": disc_ad_res.action if disc_ad_res else None,
                        "rules_action": rules_rm.action if rules_rm.action == "removed" else None,
                        "reason": res.reason,
                    }
                )
            out_disc = (
                disc_results[0]
                if len(disc_results) == 1
                else {"ok": all(r["ok"] for r in disc_results), "clients": disc_results}
            )
            _emit(out_disc, as_json=as_json)
            if not as_json:
                for item in disc_results:
                    mark = ui.ok if item["ok"] else ui.warn
                    print(f"  {mark} [{item['client']}] {item.get('reason', item['action'])}")
                    if item.get("adapter_action") == "removed":
                        print(f"    Removed OntoGraph native adapter for {item['client']}")
                    if item.get("rules_action") == "removed":
                        print(f"    Removed marked OntoGraph rules block for {item['client']}")
                    if item.get("backup"):
                        print(f"    Backup saved outside repo: {item['backup']}")
            return 0 if out_disc["ok"] else 1

        cmd_bin, cmd_prefix, launcher_durable, launcher_kind = resolve_durable_launcher()
        if not cmd_bin or not launcher_durable:
            raise WorkspaceSecurityError(
                "Could not resolve a durable `ontograph` / `ontograph-mcp` launcher "
                "(refusing to persist ephemeral temp/uvx cache paths). "
                "Install with `uv tool install ontograph-mcp` or from a wheel."
            )

        mode = str(getattr(args, "mode", "auto"))
        wire_fmt = str(getattr(args, "wire_format", "markdown"))
        tool_prof = str(getattr(args, "tool_profile", "compact"))
        no_rules = bool(getattr(args, "no_rules", False))
        no_hooks = bool(getattr(args, "no_hooks", False))
        install_rules = bool(getattr(args, "install_rules", False)) and not no_rules
        wait_index = bool(getattr(args, "wait_index", False))
        rank_info = _detect_active_ranker_summary()

        planned_entries: list[dict[str, Any]] = []
        for cid in clients:
            target, display_target, root_key = _resolve_target_path(
                cid, root, scope, parent_only=parent_only
            )
            anchor_dir = (
                _resolve_home_rel(display_target)[1]
                if (target is not None and display_target.startswith("~/"))
                else root
            )
            ad_target, ad_disp, ad_anchor = _resolve_adapter_target_path(
                cid, root, scope, parent_only=parent_only
            )
            cap = get_host_capability(cid)
            meta = _client_meta(cid)
            fmt = str(meta.get("format", "json"))
            eff_scope = (
                "global"
                if (parent_only or (target is not None and display_target.startswith("~/")))
                else ("project" if scope == "auto" else scope)
            )
            cfg_out = generate_client_config(
                cid,
                root,
                command=cmd_bin,
                command_prefix_args=cmd_prefix,
                server_name=server_name,
                bug_mode=mode,
                dynamic_workspace=dynamic_ws,
                allowed_roots=allowed_roots,
                scope=eff_scope,
                wire_format=wire_fmt,  # type: ignore[arg-type]
                tool_profile=tool_prof,  # type: ignore[arg-type]
            )
            planned_rules = (
                None
                if (no_rules or parent_only)
                else generate_ide_rules(cid, server_name=server_name)
            )
            conflicts = detect_config_conflicts(cid, root, server_name)
            obsolete = detect_obsolete_config(
                target, fmt=fmt, root_key=root_key, server_name=server_name
            )
            coexist = detect_coexisting_adapters(cid, root)
            planned_entries.append(
                {
                    "client": cid,
                    "cap": cap,
                    "target": target,
                    "display_target": display_target,
                    "root_key": root_key,
                    "anchor_dir": anchor_dir,
                    "adapter_target": ad_target,
                    "adapter_display": ad_disp,
                    "adapter_anchor": ad_anchor,
                    "meta": meta,
                    "fmt": fmt,
                    "config": cfg_out,
                    "planned_rules": planned_rules,
                    "conflicts": conflicts,
                    "obsolete": obsolete,
                    "coexist": coexist,
                }
            )

        if getattr(args, "dry_run", False):
            first = planned_entries[0]
            payload = {
                "ok": True,
                "dry_run": True,
                "client": first["client"],
                "clients": [p["client"] for p in planned_entries],
                "detected_clients": detected,
                "package_identity": pkg_identity,
                "workspace": str(root),
                "allowed_roots": list(allowed_roots),
                "dynamic_workspace": dynamic_ws,
                "executable": cmd_bin,
                "launcher_kind": launcher_kind,
                "executable_verified": launcher_durable,
                "ranker": rank_info,
                "mode": mode,
                "wire_format": wire_fmt,
                "tool_profile": tool_prof,
                "target": str(first["target"]) if first["target"] else first["display_target"],
                "adapter_target": (
                    str(first["adapter_target"]) if first["adapter_target"] else None
                ),
                "config": first["config"].content,
                "rules_target": (
                    str(root / first["planned_rules"].target_path)
                    if first["planned_rules"] is not None
                    else None
                ),
                "rules_install_requested": install_rules,
                "hooks_enabled": not no_hooks,
                "config_conflicts": first["conflicts"],
                "obsolete_config_reasons": first["obsolete"],
                "coexistence_notes": first["coexist"],
                "notes": env_notes,
            }
            _emit(payload, as_json=as_json)
            if not as_json:
                print(f"  Workspace: {root}")
                if allowed_roots:
                    print(f"  Authorized parent(s): {', '.join(allowed_roots)}")
                print(f"  Package:   {pkg_identity} ({launcher_kind})")
                print(f"  Ranker:    {rank_info['active_ranker']}")
                for entry in planned_entries:
                    cap = entry["cap"]
                    print(
                        f"  Editor:    {entry['client']} (Tier {cap.tier}, "
                        f"mode={mode}, profile={tool_prof}, wire={wire_fmt})"
                    )
                    print(f"  MCP file:  {entry['target'] or entry['display_target']}")
                    if entry["adapter_target"] and not no_hooks:
                        mech = cap.native_hook_mechanism
                        print(f"  Adapter:   {entry['adapter_target']} ({mech})")
                    else:
                        print(f"  Adapter:   unavailable ({cap.native_hook_mechanism})")
                    print("\n" + entry["config"].content)
                    for note in entry["coexist"]:
                        print(f"  Coexist:   {note}")
                    if entry["obsolete"]:
                        print(f"  Warning:   Obsolete config: {', '.join(entry['obsolete'])}")
                    if entry["conflicts"]:
                        print(f"  Warning:   Conflicting configs: {', '.join(entry['conflicts'])}")
                    if entry["planned_rules"] is not None:
                        r_path = root / entry["planned_rules"].target_path
                        print(f"  Rules:     {r_path}")
            return 0

        if not as_json:
            print(f"\n  {ui.bold('Review setup')}")
            if parent_only:
                print(
                    f"  Authorized: {', '.join(allowed_roots)} "
                    "(projects inside are prepared on demand; child repos are not indexed now)"
                )
            else:
                print(f"  Project:    {root}")
                if allowed_roots:
                    print(
                        f"  Authorized: {', '.join(allowed_roots)} "
                        "(projects inside are handled automatically)"
                    )
            agent_labels = ", ".join(_client_label(c) for c in clients)
            print(f"  Agent(s):   {agent_labels}")
            for entry in planned_entries:
                c_lbl = _client_label(entry["client"])
                c_cap = human_capability_summary(entry["client"])
                print(f"    {ui.dot} {c_lbl}: {c_cap}")
            print("  Safety:     Read-only access; your source files are never modified.")
            for note in env_notes:
                print(f"  Note:       {note}")
            if (
                is_interactive
                and input("\n  Apply setup and verify local runtime? [Y/n] ").strip().lower()
                in ("n", "no")
            ):
                return 1

        t_start = time.perf_counter()
        if not as_json:
            print(f"\n  {ui.good(ui.ok)} Environment ready")

        # 1. Adaptive indexing: skip parent containers (on-demand per opened repo);
        # inline for small/existing/repair/--wait-index; background for fresh large repos.
        if parent_only:
            indexing_status = "ON_DEMAND"
            if not as_json:
                print(
                    f"  {ui.good(ui.ok)} Authorized folders ready "
                    "(repositories inside will be prepared on demand)"
                )
        else:
            already_ready = bool(get_index_ready_meta(root).get("ready"))
            est_files = (
                0
                if (already_ready or wait_index)
                else _count_workspace_files_bounded(root, limit=301)
            )
            should_index_inline = (
                already_ready
                or wait_index
                or bool(getattr(args, "repair", False))
                or est_files <= 300
            )
            indexing_status = "READY"
            if should_index_inline:
                if not as_json and not already_ready:
                    print("\n  Preparing your project...")
                with contextlib.redirect_stdout(io.StringIO()):
                    idx_rc = cli_main(["index", str(root)])
                if idx_rc != 0:
                    _emit({"ok": False, "stage": "index", "exit_code": idx_rc}, as_json=as_json)
                    if not as_json:
                        print(
                            f"  {ui.fail(ui.err)} Project preparation failed. "
                            "Run `ontograph doctor` for details.",
                            file=sys.stderr,
                        )
                    return idx_rc
                if not as_json:
                    meta_after = get_index_ready_meta(root)
                    n_idx = int(meta_after.get("files_indexed", 0) or 0)
                    for row in format_indexing_stages(raw_state="READY", files_indexed=n_idx):
                        print(f"    {ui.good(ui.ok)} {row['label']:<30s} {row['status']}")
            else:
                with contextlib.redirect_stdout(io.StringIO()):
                    lc_rc = cli_main(["lifecycle", "start", "--workspace", str(root)])
                indexing_status = "SCHEDULED" if lc_rc == 0 else "UNINDEXED"
                if not as_json:
                    print("\n  Preparing your project in the background...")
                    for row in format_indexing_stages(raw_state="DISCOVERING"):
                        print(f"    {ui.dot} {row['label']:<30s} {row['status']}")
                    print(
                        "  You can start coding while preparation continues "
                        "(check progress anytime with `ontograph status`)."
                    )

        # 2. Check runtime & optional dependencies via doctor (quiet for non-technical users)
        doc_argv = (
            ["doctor", "--mcp"]
            if parent_only
            else ["doctor", "--mcp", "--workspace", str(root)]
        )
        with contextlib.redirect_stdout(io.StringIO()):
            doc_rc = cli_main(doc_argv)
        if doc_rc != 0:
            _emit({"ok": False, "stage": "doctor", "exit_code": doc_rc}, as_json=as_json)
            if not as_json:
                print(
                    f"  {ui.fail(ui.err)} Runtime check failed. "
                    "Run `ontograph doctor` for details.",
                    file=sys.stderr,
                )
            return doc_rc
        if not as_json:
            print(f"  {ui.good(ui.ok)} Local runtime checked")

        # 3. Transactional per-client configuration (MCP + verified native adapter + rules)
        client_outcomes: list[dict[str, Any]] = []
        for entry in planned_entries:
            cid = entry["client"]
            cap = entry["cap"]
            target = entry["target"]
            display_target = entry["display_target"]
            anchor_dir = entry["anchor_dir"]
            ad_target = entry["adapter_target"]
            ad_anchor = entry["adapter_anchor"]
            fmt = entry["fmt"]
            root_key = entry["root_key"]
            cfg_out = entry["config"]
            planned_rules = entry["planned_rules"]

            cfg_res = ConfigUpdateResult(
                "manual", target, None, "Skipped config write.", cfg_out.content
            )
            ad_res: ConfigUpdateResult | None = None
            rules_res: ConfigUpdateResult | None = None
            client_err: str | None = None

            do_write = target is not None and (
                bool(getattr(args, "yes", False))
                or bool(getattr(args, "repair", False))
                or is_interactive
            )
            do_repair = bool(getattr(args, "repair", False))
            try:
                if do_write:
                    cfg_res = apply_config_update(
                        target=target,
                        anchor_dir=anchor_dir,
                        workspace_root=root,
                        fmt=fmt,
                        root_key=root_key,
                        server_name=server_name,
                        snippet_text=cfg_out.content,
                        repair=do_repair,
                    )
                    if not as_json:
                        lbl = ui.good(ui.ok) if cfg_res.action != "manual" else ui.caution(ui.warn)
                        c_lbl = _client_label(cid)
                        print(f"  {lbl} {c_lbl} config {cfg_res.action}: {cfg_res.target_path}")
                        if cfg_res.backup_path:
                            print(f"    Backup saved outside project: {cfg_res.backup_path}")
                elif not as_json:
                    c_lbl = _client_label(cid)
                    print(
                        f"  {ui.caution(ui.warn)} {c_lbl} requires manual config: "
                        f"{target or display_target}."
                    )

                if not no_hooks and cap.native_hook_supported and ad_target is not None:
                    if do_write:
                        ad_res = apply_native_adapter_update(
                            client=cid,
                            target=ad_target,
                            anchor_dir=ad_anchor,
                            workspace_root=root,
                            command=cmd_bin,
                            command_prefix_args=cmd_prefix,
                            repair=do_repair,
                        )
                        if not as_json:
                            c_lbl = _client_label(cid)
                            print(
                                f"  {ui.good(ui.ok)} {c_lbl} output optimizer {ad_res.action}: "
                                f"{ad_res.target_path}"
                            )
                elif not as_json:
                    c_lbl = _client_label(cid)
                    print(
                        f"  {ui.dot} {c_lbl}: automatic terminal optimization unavailable "
                        "(code intelligence active; CLI fallback available via `ontograph run`)."
                    )

                do_install_rules = (
                    (install_rules or is_interactive)
                    and not no_rules
                    and planned_rules is not None
                    and do_write
                )
                if do_install_rules:
                    rules_res = apply_rules_update(
                        client=cid, workspace_root=root, server_name=server_name
                    )
                    if not as_json:
                        c_lbl = _client_label(cid)
                        print(
                            f"  {ui.good(ui.ok)} {c_lbl} instructions {rules_res.action}: "
                            f"{rules_res.target_path}"
                        )

                if do_write:
                    ownership.record(
                        key=f"{cid}:{target or display_target}:{server_name}",
                        client=cid,
                        mcp_target=str(target) if target else None,
                        server_name=server_name,
                        adapter_target=(
                            str(ad_res.target_path)
                            if (ad_res and ad_res.target_path)
                            else None
                        ),
                        rules_target=(
                            str(rules_res.target_path)
                            if (rules_res and rules_res.target_path)
                            else None
                        ),
                        allowed_roots=allowed_roots,
                    )
            except Exception as exc:
                client_err = str(exc)
                if not as_json:
                    print(
                        f"  {ui.fail(ui.err)} {_client_label(cid)} configuration failed: "
                        f"{client_err}",
                        file=sys.stderr,
                    )

            client_outcomes.append(
                {
                    "client": cid,
                    "cap": cap,
                    "ok": client_err is None,
                    "error": client_err,
                    "meta": entry["meta"],
                    "fmt": fmt,
                    "root_key": root_key,
                    "config_content": cfg_out.content,
                    "cfg_res": cfg_res,
                    "adapter_res": ad_res,
                    "rules_res": rules_res,
                    "display_target": display_target,
                    "conflicts": entry["conflicts"],
                    "obsolete": entry["obsolete"],
                    "coexist": entry["coexist"],
                }
            )

        # 4. Real subprocess STDIO MCP handshake check using the exact generated command & args
        hs_ok = True
        hs_detail: dict[str, Any] = {"skipped": True, "subprocess_verified": False}
        primary = client_outcomes[0]
        if not getattr(args, "skip_handshake", False):
            launch_cmd, launch_args = _extract_stdio_launch_from_snippet(
                primary["config_content"],
                fmt=primary["fmt"],
                root_key=primary["root_key"],
                server_name=server_name,
                workspace_root=root,
            )
            hs_ok, hs_detail = verify_stdio_handshake(
                root,
                mode=mode,
                tool_profile=tool_prof,  # type: ignore[arg-type]
                wire_format=wire_fmt,  # type: ignore[arg-type]
                command=launch_cmd,
                command_args=launch_args,
                cwd=root,
                allow_unindexed=(indexing_status != "READY"),
                parent_only=parent_only,
            )
            if not as_json:
                if hs_ok:
                    print(
                        f"  {ui.good(ui.ok)} Local runtime verified "
                        f"({hs_detail['tools_count']} tools, {hs_detail.get('wire_bytes', 0)} B, "
                        f"{hs_detail['elapsed_ms']} ms)"
                    )
                else:
                    print(
                        f"  {ui.fail(ui.err)} Local runtime check failed: "
                        f"{hs_detail.get('message', hs_detail)}",
                        file=sys.stderr,
                    )

        total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        reload_hint = str(
            primary["meta"].get("reload_hint", "Reopen your coding agent to activate OntoGraph.")
        )
        cfg_written = any(
            o["cfg_res"].action in ("created", "merged", "unchanged") for o in client_outcomes
        )
        adapters_installed = [
            o["client"]
            for o in client_outcomes
            if o["adapter_res"] is not None
            and o["adapter_res"].action in ("created", "merged", "unchanged")
        ]
        primary_hook_installed = bool(
            primary["adapter_res"] is not None
            and primary["adapter_res"].action in ("created", "merged", "unchanged")
        )
        all_clients_ok = all(bool(o["ok"]) for o in client_outcomes)
        overall_ok = bool(hs_ok and all_clients_ok)
        runtime_verified = bool(hs_ok and not getattr(args, "skip_handshake", False))

        from ontograph.mcp.observability import load_live_host_connections

        ws_id_now: str | None = None if parent_only else workspace_id_for(root)
        live_conns = [
            c for c in load_live_host_connections(workspace_id=ws_id_now) if c.get("live")
        ]
        for o in client_outcomes:
            o["connection_state"] = _compute_connection_state(
                client=str(o["client"]),
                config_ok=bool(o["ok"] and o["cfg_res"].action != "manual"),
                runtime_verified=runtime_verified,
                indexing_ready=(indexing_status == "READY"),
                live_connections=live_conns,
            )
        if not overall_ok:
            overall_conn_state = "FAILED"
        elif any(o["connection_state"] == "READY" for o in client_outcomes):
            overall_conn_state = "READY"
        elif any(o["connection_state"] == "LIMITED" for o in client_outcomes):
            overall_conn_state = "LIMITED"
        elif runtime_verified and cfg_written:
            overall_conn_state = "RESTART_REQUIRED"
        elif cfg_written:
            overall_conn_state = "CONFIGURED"
        else:
            overall_conn_state = "RUNTIME_VERIFIED" if runtime_verified else "CONFIGURED"

        payload = {
            "ok": overall_ok,
            "connection_state": overall_conn_state,
            "runtime_verified": runtime_verified,
            "client": primary["client"],
            "clients": [
                {
                    "client": o["client"],
                    "label": _client_label(str(o["client"])),
                    "ok": o["ok"],
                    "error": o["error"],
                    "tier": o["cap"].tier,
                    "connection_state": o["connection_state"],
                    "capability_state": (
                        "configured"
                        if (o["cfg_res"].action in ("created", "merged", "unchanged"))
                        else o["cap"].default_capability_state
                    ),
                    "config_action": o["cfg_res"].action,
                    "config_target": (
                        str(o["cfg_res"].target_path)
                        if o["cfg_res"].target_path
                        else o["display_target"]
                    ),
                    "native_adapter_supported": o["cap"].native_hook_supported,
                    "native_adapter_installed": bool(
                        o["adapter_res"] is not None
                        and o["adapter_res"].action in ("created", "merged", "unchanged")
                    ),
                    "native_adapter_action": (
                        o["adapter_res"].action if o["adapter_res"] else None
                    ),
                    "native_adapter_target": (
                        str(o["adapter_res"].target_path)
                        if (o["adapter_res"] and o["adapter_res"].target_path)
                        else None
                    ),
                    "rules_action": o["rules_res"].action if o["rules_res"] else None,
                    "backup_path": (
                        str(o["cfg_res"].backup_path) if o["cfg_res"].backup_path else None
                    ),
                    "config_conflicts": o["conflicts"],
                    "obsolete_config_reasons": o["obsolete"],
                    "coexistence_notes": o["coexist"],
                }
                for o in client_outcomes
            ],
            "detected_clients": detected,
            "package_identity": pkg_identity,
            "workspace": str(root),
            "allowed_roots": list(allowed_roots),
            "dynamic_workspace": dynamic_ws,
            "executable": cmd_bin,
            "launcher_kind": launcher_kind,
            "ranker": rank_info,
            "mode": mode,
            "wire_format": wire_fmt,
            "tool_profile": tool_prof,
            "config_action": primary["cfg_res"].action,
            "config_target": (
                str(primary["cfg_res"].target_path)
                if primary["cfg_res"].target_path
                else primary["display_target"]
            ),
            "rules_action": primary["rules_res"].action if primary["rules_res"] else None,
            "rules_target": (
                str(primary["rules_res"].target_path)
                if (primary["rules_res"] and primary["rules_res"].target_path)
                else None
            ),
            "backup_path": (
                str(primary["cfg_res"].backup_path) if primary["cfg_res"].backup_path else None
            ),
            "config_conflicts": primary["conflicts"],
            "obsolete_config_reasons": primary["obsolete"],
            "executable_verified": bool(
                launcher_durable
                and (hs_ok or getattr(args, "skip_handshake", False))
            ),
            "config_written": cfg_written,
            "handshake_passed": runtime_verified,
            "editor_integration_verified": bool(live_conns),
            "hook_installed": primary_hook_installed,
            "native_adapters_installed": adapters_installed,
            "hook_exercised": False,
            "indexing_status": indexing_status,
            "handshake": hs_detail,
            "elapsed_ms": total_ms,
            "editor_connected": bool(live_conns),
            "next_step": reload_hint,
        }
        _emit(payload, as_json=as_json)
        if not as_json:
            print(f"\n  {ui.bold(f'Setup status: {overall_conn_state}')} ({total_ms:.0f} ms)")
            print(f"  {ui.dot} Project status: {indexing_status.lower()}")
            if adapters_installed:
                ad_names = ", ".join(_client_label(c) for c in adapters_installed)
                print(f"  {ui.dot} Automatic output optimization: enabled for {ad_names}")
            for o in client_outcomes:
                lbl = _client_label(str(o["client"]))
                print(f"  {ui.dot} {lbl}: {o['connection_state']}")
                for note in o["coexist"]:
                    print(f"    {ui.warn} {note}")
            if overall_conn_state == "RESTART_REQUIRED":
                agent_names = ", ".join(_client_label(str(o["client"])) for o in client_outcomes)
                print(f"\n  OntoGraph is configured. Reopen {agent_names} to activate it.")
            elif overall_conn_state in ("READY", "LIMITED"):
                print("\n  OntoGraph is active. Continue coding normally.")
            else:
                print(f"\n  {reload_hint}")
            print("  Check live connection and project readiness anytime with `ontograph status`.")
        return 0 if overall_ok else 1
    except (
        OSError,
        ValueError,
        WorkspaceSecurityError,
        json.JSONDecodeError,
        tomllib.TOMLDecodeError,
        MemoryError,
        EOFError,
        KeyboardInterrupt,
    ) as exc:
        headline, next_act = _friendly_error_guidance(exc)
        if as_json:
            _emit({"ok": False, "error": headline, "next_action": next_act}, as_json=True)
        else:
            print(f"Setup stopped: {headline}", file=sys.stderr)
            print(f"Next step: {next_act}", file=sys.stderr)
        return 1
