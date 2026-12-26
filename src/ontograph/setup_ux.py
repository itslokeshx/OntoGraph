"""Safe, idempotent local setup wizard (`ontograph setup`) for OntoGraph MCP.

Never overwrites unrelated settings, refuses unsafe paths/symlinks, keeps backups outside
the target repository, and verifies a real temporary STDIO handshake before reporting OK.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import datetime as dt
import difflib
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
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ontograph.config import default_workspace_cache_dir
from ontograph.errors import WorkspaceSecurityError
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
    ("2", "vscode", "VS Code"),
    ("3", "cursor", "Cursor"),
    ("4", "opencode", "OpenCode"),
    ("5", "claude-code", "Claude Code"),
    ("6", "codex", "OpenAI Codex"),
    ("7", "gemini-cli", "Gemini CLI"),
    ("8", "generic", "Other MCP client"),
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
    parser.add_argument("--client", choices=ALL_CLIENTS, help="Target MCP client ID")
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
    parser.add_argument("--dry-run", action="store_true", help="Preview without modifying anything")
    parser.add_argument(
        "--yes", "-y", action="store_true", help="Approve actions non-interactively"
    )
    parser.add_argument("--skip-handshake", action="store_true", help="Skip live STDIO MCP test")
    parser.add_argument("--repair", action="store_true", help="Re-index and re-verify handshake")
    parser.add_argument(
        "--disconnect", action="store_true", help="Remove only the OntoGraph MCP entry safely"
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


def resolve_ontograph_executable() -> Path | None:
    """Resolve the installed `ontograph` console script to an absolute path."""
    names = ("ontograph.exe", "ontograph.cmd") if sys.platform == "win32" else ("ontograph",)
    for name in names:
        for cand in (
            Path(sys.executable).absolute().with_name(name),
            Path(sys.executable).resolve().with_name(name),
        ):
            if cand.is_file():
                return cand
    for name in (*names, "ontograph"):
        which_hit = shutil.which(name)
        if which_hit:
            return Path(which_hit).resolve()
    return None


def _validate_workspace_path(raw_workspace: str) -> Path:
    if not raw_workspace or "\x00" in raw_workspace:
        raise WorkspaceSecurityError("Workspace path cannot be empty or contain NUL bytes.")
    raw = Path(raw_workspace).expanduser()
    if not raw.exists():
        raise WorkspaceSecurityError(f"Workspace does not exist: {raw_workspace}")
    resolved = raw.resolve(strict=True)
    if not resolved.is_dir():
        raise WorkspaceSecurityError(f"Workspace is not a directory: {resolved}")
    home = Path.home().resolve()
    anchor = Path(resolved.anchor) if resolved.anchor else Path("/")
    if resolved in (home, anchor):
        raise WorkspaceSecurityError(
            "Refusing to index home directory or filesystem root. Choose a specific project folder."
        )
    return resolved


def _resolve_target_path(
    client: str, root: Path, scope: str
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
    if not rel_or_global:
        # Fall back cleanly to whichever scope the editor actually supports.
        rel_or_global = meta.get("project_path") or meta.get("global_path")
        chosen = "project" if rel_or_global == meta.get("project_path") else "global"
    if not isinstance(rel_or_global, str):
        return None, f"{client} config ({fmt})", root_key
    if rel_or_global.startswith("~/"):
        target = Path.home() / rel_or_global[2:]
    else:
        target = root / rel_or_global
    if target.suffix == ".json" and not target.exists():
        alt_jsonc = target.with_suffix(".jsonc")
        if alt_jsonc.is_file():
            return alt_jsonc, str(Path(rel_or_global).with_suffix(".jsonc")), root_key
    return target, rel_or_global, root_key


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

    if fmt == "toml":
        rendered, act_mt, reason = _merge_toml_text(
            existing_text, snippet_text, server_name=server_name
        )
        act_final: Literal["created", "merged", "unchanged", "removed", "not_found", "manual"] = (
            act_mt
        )
    else:
        rendered, act_mj, reason = _merge_json_text(
            existing_text, snippet_text, root_key=root_key, server_name=server_name
        )
        act_final = act_mj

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
) -> ConfigUpdateResult:
    rules = generate_ide_rules(client, server_name=server_name)
    target = workspace_root / rules.target_path
    _check_no_symlink_components(workspace_root, target)
    exists = target.exists()
    existing_text = target.read_text(encoding="utf-8") if exists else ""
    start_m = rules.marker_start
    end_m = rules.marker_end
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


def verify_stdio_handshake(
    workspace_root: Path,
    *,
    mode: str = "light",
    timeout_s: float = 20.0,
    tool_profile: Literal["full", "compact"] = "full",
    wire_format: Literal["json", "markdown"] = "json",
) -> tuple[bool, dict[str, Any]]:
    """Run a temporary in-process STDIO MCP handshake (`tools/list` + status probe)."""
    t0 = time.perf_counter()
    try:
        from mcp import Client
    except ImportError:
        return False, {"error": "mcp_extra_missing", "message": "Install the [mcp] extra first."}

    from ontograph.mcp.config import MCPServerConfig
    from ontograph.mcp.server import build_mcp_server

    cfg = MCPServerConfig(
        workspace=workspace_root,
        default_bug_mode=mode,
        tool_profile=tool_profile,
        wire_format=wire_format,
        output_mode="text" if wire_format == "markdown" else "auto",
    )
    srv, _state = build_mcp_server(cfg)

    async def _probe() -> dict[str, Any]:
        async with Client(srv) as client:
            tools_res = await client.list_tools()
            tool_names = sorted(t.name for t in tools_res.tools)
            if tool_profile == "compact":
                status_res = await client.call_tool("expand_context", {"handle": "status"})
            else:
                status_res = await client.call_tool("get_index_status", {})
            sc = getattr(status_res, "structured_content", None) or {}
            index_status: str | None = None
            if isinstance(sc, dict) and sc.get("st"):
                index_status = str(sc.get("st"))
            elif status_res.content:
                first_txt = getattr(status_res.content[0], "text", "")
                if first_txt:
                    try:
                        parsed_sc = json.loads(first_txt)
                        if isinstance(parsed_sc, dict) and parsed_sc.get("st"):
                            index_status = str(parsed_sc.get("st"))
                    except json.JSONDecodeError:
                        if first_txt.startswith("# Status: OK"):
                            index_status = "OK"
            return {
                "tools_count": len(tool_names),
                "tools": tool_names,
                "index_status": index_status,
                "is_error": bool(getattr(status_res, "is_error", False)),
            }

    try:
        detail = asyncio.run(asyncio.wait_for(_probe(), timeout=timeout_s))
    except Exception as exc:
        return False, {
            "error": type(exc).__name__,
            "message": str(exc),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    detail["elapsed_ms"] = elapsed_ms
    expected_tools = 3 if tool_profile == "compact" else 7
    ok = (
        detail["tools_count"] == expected_tools
        and not detail["is_error"]
        and detail["index_status"] == "OK"
    )
    return ok, detail


def _prompt_client() -> str:
    print("\n  OntoGraph")
    print("  Local code intelligence for your AI agent.\n")
    print("  Choose your editor\n")
    for num, _cid, label in _MENU_CLIENTS:
        print(f"    {num}. {label}")
    raw = input("\n  Number or client ID: ").strip().lower()
    mapping = {num: cid for num, cid, _label in _MENU_CLIENTS}
    return mapping.get(raw, raw)


def _emit(payload: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))


def run_setup(args: argparse.Namespace) -> int:
    """Execute interactive or non-interactive OntoGraph setup."""
    from ontograph.cli import main as cli_main

    as_json = bool(getattr(args, "json", False))
    try:
        env_ok, env_notes = _check_environment()
        if not env_ok:
            if as_json:
                _emit({"ok": False, "stage": "environment", "notes": env_notes}, as_json=True)
            else:
                for note in env_notes:
                    print(f"  ✗ {note}", file=sys.stderr)
            return 2

        root = _validate_workspace_path(str(args.workspace))
        client = args.client
        if not client:
            if as_json or getattr(args, "yes", False):
                raise ValueError("--client is required in non-interactive mode.")
            client = _prompt_client()
        if client not in ALL_CLIENTS:
            allowed = ", ".join(ALL_CLIENTS)
            raise ValueError(f"Unsupported client {client!r}. Choose from: {allowed}")

        server_name = str(getattr(args, "server_name", "ontograph")).strip() or "ontograph"
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", server_name):
            raise ValueError(f"Invalid server name: {server_name!r}")

        scope = str(getattr(args, "scope", "auto"))
        target, display_target, root_key = _resolve_target_path(client, root, scope)
        anchor_dir = (
            Path.home()
            if (target is not None and display_target.startswith("~/"))
            else root
        )
        meta = _client_meta(client)
        fmt = str(meta.get("format", "json"))

        if getattr(args, "disconnect", False):
            if getattr(args, "dry_run", False):
                payload = {
                    "ok": True,
                    "action": "dry_run_disconnect",
                    "client": client,
                    "target": str(target) if target else display_target,
                }
                _emit(payload, as_json=as_json)
                if not as_json:
                    print(f"  Would remove '{server_name}' from {target or display_target}")
                return 0
            if not getattr(args, "yes", False) and not as_json:
                ans = (
                    input(f"  Remove '{server_name}' from {target or display_target}? [y/N] ")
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
            payload = {
                "ok": res.action in ("removed", "not_found"),
                "action": res.action,
                "target": str(res.target_path) if res.target_path else display_target,
                "backup": str(res.backup_path) if res.backup_path else None,
                "reason": res.reason,
            }
            _emit(payload, as_json=as_json)
            if not as_json:
                mark = "✓" if payload["ok"] else "!"
                print(f"  {mark} {res.reason}")
                if res.backup_path:
                    print(f"    Backup saved outside repo: {res.backup_path}")
            return 0 if payload["ok"] else 1

        exe = resolve_ontograph_executable()
        if exe is None:
            raise WorkspaceSecurityError(
                "Could not locate installed `ontograph` executable on PATH. "
                "Install via `uv tool install` or run inside the OntoGraph venv."
            )

        mode = str(getattr(args, "mode", "auto"))
        wire_fmt = str(getattr(args, "wire_format", "markdown"))
        tool_prof = str(getattr(args, "tool_profile", "compact"))
        no_rules = bool(getattr(args, "no_rules", False))
        install_rules = bool(getattr(args, "install_rules", False)) and not no_rules
        planned_rules = (
            None
            if no_rules
            else generate_ide_rules(client, server_name=server_name)
        )
        dynamic_ws = bool(getattr(args, "dynamic", False))
        allowed_roots = tuple(str(x) for x in (getattr(args, "allowed_root", None) or ()))
        config = generate_client_config(
            client,
            root,
            command=str(exe),
            server_name=server_name,
            bug_mode=mode,
            dynamic_workspace=dynamic_ws,
            allowed_roots=allowed_roots,
            scope=scope,
            wire_format=wire_fmt,  # type: ignore[arg-type]
            tool_profile=tool_prof,  # type: ignore[arg-type]
        )

        if getattr(args, "dry_run", False):
            payload = {
                "ok": True,
                "dry_run": True,
                "client": client,
                "workspace": str(root),
                "executable": str(exe),
                "mode": mode,
                "wire_format": wire_fmt,
                "tool_profile": tool_prof,
                "target": str(target) if target else display_target,
                "config": config.content,
                "rules_target": (
                    str(root / planned_rules.target_path) if planned_rules is not None else None
                ),
                "rules_install_requested": install_rules,
                "notes": env_notes,
            }
            _emit(payload, as_json=as_json)
            if not as_json:
                print(f"  Workspace: {root}")
                print(
                    f"  Editor:    {client} (STDIO, mode={mode}, "
                    f"profile={tool_prof}, wire={wire_fmt})"
                )
                print(f"  Target:    {target or display_target}\n")
                print(config.content)
                if planned_rules is not None:
                    print(
                        f"\n  Planned IDE rules target: {root / planned_rules.target_path} "
                        "(requires explicit consent or --install-rules; pass --no-rules to skip)"
                    )
            return 0

        if not as_json:
            print(f"\n  Workspace:  {root}")
            print(f"  Editor:     {client} · STDIO · {mode}")
            print(f"  Index path: {default_workspace_cache_dir(root)}")
            print("  Read-only:  OntoGraph never edits your source files or executes repo code.")
            for note in env_notes:
                print(f"  Note:       {note}")
            if (
                not getattr(args, "yes", False)
                and input("\n  Continue and index this workspace locally? [Y/n] ").strip().lower()
                in ("n", "no")
            ):
                return 1

        t_start = time.perf_counter()
        if not as_json:
            print("\n  ✓ Runtime checked")

        # 1. Index / incremental refresh
        if as_json:
            with contextlib.redirect_stdout(io.StringIO()):
                idx_rc = cli_main(["index", str(root)])
        else:
            idx_rc = cli_main(["index", str(root)])
        if idx_rc != 0:
            _emit({"ok": False, "stage": "index", "exit_code": idx_rc}, as_json=as_json)
            return idx_rc
        if not as_json:
            print("  ✓ Workspace indexed")

        # 2. Check runtime & optional dependencies via doctor
        if as_json:
            with contextlib.redirect_stdout(io.StringIO()):
                doc_rc = cli_main(["doctor", "--mcp", "--workspace", str(root)])
        else:
            doc_rc = cli_main(["doctor", "--mcp", "--workspace", str(root)])
        if doc_rc != 0:
            _emit({"ok": False, "stage": "doctor", "exit_code": doc_rc}, as_json=as_json)
            return doc_rc
        if not as_json:
            print("  ✓ Dependencies verified")

        # 3. Prepare & safely write/merge MCP configuration (with explicit consent)
        cfg_res = ConfigUpdateResult(
            "manual", target, None, "Skipped config write.", config.content
        )
        do_write = target is not None and (
            bool(getattr(args, "yes", False)) or bool(getattr(args, "repair", False))
        )
        if target is not None and not do_write and not as_json:
            print(f"\n  Configuration preview for {target}:\n")
            if target.exists():
                cur_txt = target.read_text(encoding="utf-8")
                try:
                    if fmt == "toml":
                        cand_txt, _act_t, _rsn_t = _merge_toml_text(
                            cur_txt, config.content, server_name=server_name
                        )
                    else:
                        cand_txt, _act_j, _rsn_j = _merge_json_text(
                            cur_txt,
                            config.content,
                            root_key=root_key,
                            server_name=server_name,
                        )
                    diff_lines = list(
                        difflib.unified_diff(
                            cur_txt.splitlines(),
                            cand_txt.splitlines(),
                            fromfile=str(target),
                            tofile=f"{target} (proposed)",
                            lineterm="",
                        )
                    )
                    if diff_lines:
                        for ln in diff_lines:
                            print(f"    {ln}")
                    else:
                        print("    (no changes; already configured identically)")
                except Exception:
                    for ln in config.content.splitlines():
                        print(f"    {ln}")
            else:
                for ln in config.content.splitlines():
                    print(f"    {ln}")
            print("\n  Contains local machine paths. Keep project-level files out of Git.")
            do_write = input(f"\n  Write/merge into {target}? [y/N] ").strip().lower() == "y"

        if do_write:
            cfg_res = apply_config_update(
                target=target,
                anchor_dir=anchor_dir,
                workspace_root=root,
                fmt=fmt,
                root_key=root_key,
                server_name=server_name,
                snippet_text=config.content,
            )
            if not as_json:
                label = "✓" if cfg_res.action != "manual" else "!"
                print(f"  {label} MCP configuration {cfg_res.action}: {cfg_res.reason}")
                if cfg_res.backup_path:
                    print(f"    Backup saved outside repo: {cfg_res.backup_path}")
        elif not as_json:
            print(f"  ! No editor config written. Merge manually into {target or display_target}.")

        rules_res: ConfigUpdateResult | None = None
        do_install_rules = install_rules
        if (
            not do_install_rules
            and not no_rules
            and planned_rules is not None
            and do_write
            and not as_json
            and not getattr(args, "yes", False)
        ):
            r_target = root / planned_rules.target_path
            print(f"\n  Planned IDE rules block -> {r_target}")
            do_install_rules = (
                input(f"  Install/update OntoGraph IDE rules in {r_target}? [y/N] ")
                .strip()
                .lower()
                == "y"
            )
        if do_install_rules and do_write:
            rules_res = apply_rules_update(
                client=client, workspace_root=root, server_name=server_name
            )
            if not as_json:
                print(
                    f"  ✓ IDE rules {rules_res.action}: {rules_res.target_path} "
                    f"({rules_res.reason})"
                )

        # 4. Real temporary STDIO MCP handshake check
        hs_ok = True
        hs_detail: dict[str, Any] = {"skipped": True}
        if not getattr(args, "skip_handshake", False):
            hs_ok, hs_detail = verify_stdio_handshake(
                root,
                mode=mode,
                tool_profile=tool_prof,  # type: ignore[arg-type]
                wire_format=wire_fmt,  # type: ignore[arg-type]
            )
            if not as_json:
                if hs_ok:
                    print(
                        "  ✓ Local server handshake verified "
                        f"({hs_detail['tools_count']} tools, {hs_detail['elapsed_ms']} ms)"
                    )
                else:
                    print(
                        f"  ✗ Local server handshake failed: {hs_detail.get('message', hs_detail)}",
                        file=sys.stderr,
                    )

        total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        reload_hint = str(meta.get("reload_hint", "Reload your editor and enable OntoGraph."))
        payload = {
            "ok": hs_ok,
            "client": client,
            "workspace": str(root),
            "executable": str(exe),
            "mode": mode,
            "config_action": cfg_res.action,
            "config_target": str(cfg_res.target_path) if cfg_res.target_path else display_target,
            "rules_action": rules_res.action if rules_res else None,
            "rules_target": (
                str(rules_res.target_path) if (rules_res and rules_res.target_path) else None
            ),
            "backup_path": str(cfg_res.backup_path) if cfg_res.backup_path else None,
            "handshake": hs_detail,
            "elapsed_ms": total_ms,
            "editor_connected": False,  # Server handshake only; editor reload required.
            "next_step": reload_hint,
        }
        _emit(payload, as_json=as_json)
        if not as_json:
            print(f"\n  {reload_hint}")
            print("  Note: Local handshake passed; OntoGraph cannot confirm editor trust remotely.")
            print(f"  Total setup time: {total_ms:.0f} ms")
        return 0 if hs_ok else 1
    except (OSError, ValueError, WorkspaceSecurityError, EOFError, KeyboardInterrupt) as exc:
        if as_json:
            _emit({"ok": False, "error": str(exc)}, as_json=True)
        else:
            print(f"Setup stopped: {exc}", file=sys.stderr)
        return 1
