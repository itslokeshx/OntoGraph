"""Deterministic MCP client configuration generators (read-only; never overwrites files)."""

from __future__ import annotations

import base64
import json
import os
import shlex
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

ClientId = Literal[
    "vscode",
    "cursor",
    "antigravity",
    "gemini-cli",
    "opencode",
    "claude-code",
    "codex",
    "windsurf",
    "cline",
    "roo-code",
    "jetbrains",
    "devin",
    "generic",
]

ALL_CLIENTS: tuple[ClientId, ...] = (
    "vscode",
    "cursor",
    "antigravity",
    "gemini-cli",
    "opencode",
    "claude-code",
    "codex",
    "windsurf",
    "cline",
    "roo-code",
    "jetbrains",
    "devin",
    "generic",
)


@dataclass(frozen=True)
class ClientConfigOutput:
    client: ClientId
    target_path: str
    fmt: Literal["json", "toml"]
    content: str
    notes: tuple[str, ...]
    verification_status: str


@dataclass(frozen=True)
class ClientRulesOutput:
    client: ClientId
    target_path: str
    content: str
    marker_start: str
    marker_end: str


_RULES_MARKER_START = "<!-- ontograph:rules:start -->"
_RULES_MARKER_END = "<!-- ontograph:rules:end -->"

_RULES_TARGET_MAP: dict[ClientId, str] = {
    "cursor": ".cursor/rules/ontograph.mdc",
    "claude-code": "CLAUDE.md",
    "opencode": "AGENTS.md",
    "codex": "AGENTS.md",
    "vscode": ".github/copilot-instructions.md",
    "antigravity": "GEMINI.md",
    "gemini-cli": "GEMINI.md",
    "windsurf": ".windsurfrules",
    "cline": ".clinerules",
    "roo-code": ".roorules",
    "jetbrains": "AGENTS.md",
    "devin": "AGENTS.md",
    "generic": "AGENTS.md",
}


def generate_ide_rules(client: str, *, server_name: str = "ontograph") -> ClientRulesOutput:
    """Generate a universal, zero-overfitting cross-IDE adoption & stopping rule block."""
    cid = client.strip().lower()
    if cid not in ALL_CLIENTS:
        raise ValueError(f"Unsupported client {client!r}. Choose from: {', '.join(ALL_CLIENTS)}")
    typed_cid: ClientId = cid
    body = "\n".join(
        [
            _RULES_MARKER_START,
            f"## Local Code Intelligence ({server_name} MCP)",
            "- For bug localization, symptom tracing, or multi-file analysis, call "
            f"`{server_name}` `locate_bug(query=...)` ONCE first before broad "
            "`grep`/`rg`/`find` commands (let the adaptive budget choose; pass `budget=\"deep\"` "
            "only when multi-file investigation needs wider coverage). If your client lazy-loads "
            "MCP schemas, read ONLY `locate_bug.json` first.",
            "- **Evidence contract:** Reuse verified `[COMPLETE FILE]`, `[COMPLETE]`, and "
            "`[EDIT-READY]` spans without re-reading delivered line ranges. Do NOT stop or edit "
            "blindly on `[PARTIAL]`, `[FOLDED]`, `[COMPACTED]`, `[REDACTED]`, `[STALE]`, or "
            "`[PROVISIONAL_UNINDEXED]` — fetch missing lines via `expand_context` or targeted "
            "reads in ONE parallel batch.",
            "- **v2 power modes:** Use `locate_bug(log_path=...)` for large logs (<=64 MiB), "
            "`inspect_symbol(mode=\"impact\", depth=2)` for blast radius, "
            "`inspect_symbol(mode=\"skeleton\", symbol=\"path/to/file\")` for AST outlines, "
            "`inspect_symbol(mode=\"diff\")` for git-diff blast radius + targeted tests, "
            "`expand_context(handle=\"compress\", text=...)` to distill noisy CLI/test output, "
            "and MCP resource `ontograph://repo-map` for high-level orientation.",
            "- **Noisy terminal commands:** When native post-tool output compression is "
            "unavailable, wrap verbose test/build/lint commands with `ontograph run -- <cmd>` "
            "(preserves exact exit codes and diagnostics; recover omitted lines via "
            "`ontograph recover <handle>` without rerunning).",
            "- Answer once the root cause, execution path, and fix are verified from evidence.",
            _RULES_MARKER_END,
        ]
    )
    if typed_cid == "cursor":
        content = (
            "---\n"
            "description: Use OntoGraph MCP for 1-call localization and stop on complete code\n"
            "alwaysApply: true\n"
            "---\n\n"
            + body
            + "\n"
        )
    else:
        content = body + "\n"
    return ClientRulesOutput(
        client=typed_cid,
        target_path=_RULES_TARGET_MAP[typed_cid],
        content=content,
        marker_start=_RULES_MARKER_START,
        marker_end=_RULES_MARKER_END,
    )


def _stdio_args(
    workspace: str | Path,
    *,
    mode: str = "auto",
    budget: str = "balanced",
    allowed_roots: tuple[str, ...] = (),
    output_mode: str | None = None,
    wire_format: str | None = None,
    tool_profile: str | None = None,
) -> list[str]:
    args = [
        "serve",
        "--workspace",
        str(workspace),
        "--transport",
        "stdio",
        "--bug-mode",
        mode,
        "--budget",
        budget,
    ]
    if output_mode:
        args.extend(["--output-mode", output_mode])
    if wire_format:
        args.extend(["--wire-format", wire_format])
    if tool_profile:
        args.extend(["--tool-profile", tool_profile])
    for root in allowed_roots:
        args.extend(["--allowed-root", str(root)])
    return args


def _resolve_dynamic_workspace_arg(client: str, *, scope: str) -> str:
    if client in ("vscode", "cursor"):
        return "${workspaceFolder}"
    if client == "claude-code":
        return "${CLAUDE_PROJECT_DIR:-.}"
    if client == "opencode" and scope != "global":
        return "."
    return "auto"


def _toml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def generate_client_config(
    client: str,
    workspace: str | Path,
    *,
    command: str = "ontograph",
    command_prefix_args: tuple[str, ...] = (),
    transport: Literal["stdio", "streamable-http"] = "stdio",
    url: str = "http://127.0.0.1:8765/mcp",
    server_name: str = "ontograph",
    bug_mode: str = "auto",
    budget: str = "balanced",
    auth_header_env: str | None = None,
    dynamic_workspace: bool = False,
    allowed_roots: tuple[str, ...] = (),
    scope: str = "auto",
    wire_format: Literal["json", "markdown"] | None = None,
    tool_profile: Literal["full", "compact"] | None = None,
) -> ClientConfigOutput:
    """Generate client-specific config text using one universal OntoGraph MCP server."""
    cid = client.strip().lower()
    if cid not in ALL_CLIENTS:
        raise ValueError(f"Unsupported client {client!r}. Choose from: {', '.join(ALL_CLIENTS)}")
    if cid == "opencode" and scope == "auto" and str(workspace).strip().lower() == "auto":
        scope = "global"
    ws_arg: str | Path = (
        _resolve_dynamic_workspace_arg(cid, scope=scope)
        if (dynamic_workspace or str(workspace).strip().lower() == "auto")
        else Path(os.path.realpath(Path(workspace)))
    )
    norm_roots = tuple(str(Path(os.path.realpath(Path(r).expanduser()))) for r in allowed_roots)
    use_roots = norm_roots if ws_arg == "auto" else ()
    eff_wire_format: Literal["json", "markdown"] = (
        wire_format if wire_format is not None else "markdown"
    )
    eff_tool_profile: Literal["full", "compact"] = (
        tool_profile if tool_profile is not None else "compact"
    )
    stdio_output_mode = (
        "text"
        if (cid in ("antigravity", "gemini-cli") or eff_wire_format == "markdown")
        else None
    )
    args = [
        *command_prefix_args,
        *_stdio_args(
            ws_arg,
            mode=bug_mode,
            budget=budget,
            allowed_roots=use_roots,
            output_mode=stdio_output_mode,
            wire_format=eff_wire_format,
            tool_profile=eff_tool_profile,
        ),
    ]
    notes: list[str] = [
        "Copy or merge this snippet safely — OntoGraph preserves unrelated IDE configs "
        "and JSONC comments.",
        "Paths containing spaces or Unicode are preserved as discrete JSON/TOML array elements.",
    ]
    if ws_arg == "auto":
        notes.append(
            "Dynamic mode resolves the active repo per IDE window from client env/roots/CWD; "
            "pass --allowed-root to restrict authorized project parent directories."
        )

    if transport == "streamable-http":
        headers: dict[str, str] = {}
        if auth_header_env:
            headers["Authorization"] = f"Bearer ${{{auth_header_env}}}"
        if cid == "opencode":
            entry: dict[str, object] = {"type": "remote", "url": url}
            if auth_header_env:
                entry["headers"] = {"Authorization": f"Bearer {{env:{auth_header_env}}}"}
            payload: dict[str, object] = {
                "$schema": "https://opencode.ai/config.json",
                "mcp": {"servers": {server_name: entry}},
            }
            return ClientConfigOutput(
                client="opencode",
                target_path="opencode.json",
                fmt="json",
                content=json.dumps(payload, indent=2, ensure_ascii=False),
                notes=tuple(notes),
                verification_status="documentation-verified",
            )
        if cid == "codex":
            lines = [f"[mcp_servers.{server_name}]", f"url = {_toml_str(url)}"]
            if auth_header_env:
                lines.append(f'bearer_token_env_var = {_toml_str(auth_header_env)}')
            return ClientConfigOutput(
                client="codex",
                target_path="~/.codex/config.toml",
                fmt="toml",
                content="\n".join(lines),
                notes=tuple(notes),
                verification_status="documentation-verified",
            )
        if cid == "vscode":
            srv: dict[str, object] = {"type": "http", "url": url}
            if headers:
                srv["headers"] = headers
            is_glob = scope == "global"
            vs_rk = "mcpServers" if is_glob else "servers"
            vs_tp = "~/.copilot/mcp-config.json" if is_glob else ".vscode/mcp.json"
            payload = {vs_rk: {server_name: srv}}
            return ClientConfigOutput(
                client="vscode",
                target_path=vs_tp,
                fmt="json",
                content=json.dumps(payload, indent=2, ensure_ascii=False),
                notes=(
                    *notes,
                    "Project `.vscode/mcp.json` uses root key 'servers'; portable global "
                    "Copilot `~/.copilot/mcp-config.json` uses root key 'mcpServers'.",
                ),
                verification_status="documentation-verified",
            )
        remote_srv: dict[str, object] = {"url": url}
        if cid in ("cline", "roo-code"):
            remote_srv["type"] = "streamableHttp"
        elif cid == "jetbrains":
            remote_srv["type"] = "streamable-http"
        elif cid == "claude-code":
            remote_srv["type"] = "http"
            cli_hint = f"claude mcp add -s project -t http {server_name} {shlex.quote(url)}"
            notes.append(f"CLI equivalent: {cli_hint}")
        if headers:
            remote_srv["headers"] = headers
        if cid == "devin":
            notes.append(
                "Cloud agents (Devin) cannot reach private localhost (127.0.0.1). "
                "Deploy behind HTTPS + OAuth/JWT or run OntoGraph locally inside the agent "
                "environment."
            )
        if cid == "gemini-cli":
            remote_srv = {"httpUrl": url}
            if headers:
                remote_srv["headers"] = headers
        if cid == "antigravity":
            remote_srv = {"serverUrl": url}
            if headers:
                remote_srv["headers"] = headers
        target_map = {
            "cursor": ".cursor/mcp.json",
            "antigravity": "~/.gemini/config/mcp_config.json",
            "gemini-cli": "~/.gemini/settings.json",
            "claude-code": ".mcp.json",
            "windsurf": "~/.codeium/windsurf/mcp_config.json",
            "cline": "~/.cline/data/settings/cline_mcp_settings.json",
            "roo-code": ".roo/mcp.json",
            "jetbrains": "Settings | Tools | AI Assistant | Model Context Protocol (MCP)",
            "devin": ".devin/mcp_config.json",
            "generic": "mcp.json",
        }
        return ClientConfigOutput(
            client=cid,
            target_path=target_map[cid],
            fmt="json",
            content=json.dumps(
                {"mcpServers": {server_name: remote_srv}}, indent=2, ensure_ascii=False
            ),
            notes=tuple(notes),
            verification_status="documentation-verified",
        )

    # STDIO local transport configs
    if cid == "opencode":
        notes.append(
            "Optional guidance: start bugs with locate_bug(query=...). Inspect primary code "
            "before requesting one missing range or caller. Stop when evidence suffices."
        )
        payload = {
            "$schema": "https://opencode.ai/config.json",
            "mcp": {
                "servers": {
                    server_name: {
                        "type": "local",
                        "command": [command, *args],
                    }
                }
            },
        }
        return ClientConfigOutput(
            client="opencode",
            target_path="opencode.json",
            fmt="json",
            content=json.dumps(payload, indent=2, ensure_ascii=False),
            notes=tuple(notes),
            verification_status="documentation-verified",
        )

    if cid == "codex":
        lines = [
            f"[mcp_servers.{server_name}]",
            f"command = {_toml_str(command)}",
            "args = [" + ", ".join(_toml_str(a) for a in args) + "]",
        ]
        return ClientConfigOutput(
            client="codex",
            target_path="~/.codex/config.toml",
            fmt="toml",
            content="\n".join(lines),
            notes=tuple(notes),
            verification_status="documentation-verified",
        )

    if cid == "vscode":
        is_glob = scope == "global"
        vs_rk = "mcpServers" if is_glob else "servers"
        vs_tp = "~/.copilot/mcp-config.json" if is_glob else ".vscode/mcp.json"
        payload = {
            vs_rk: {
                server_name: {
                    "type": "stdio",
                    "command": command,
                    "args": args,
                }
            }
        }
        return ClientConfigOutput(
            client="vscode",
            target_path=vs_tp,
            fmt="json",
            content=json.dumps(payload, indent=2, ensure_ascii=False),
            notes=(
                *notes,
                "Project `.vscode/mcp.json` uses root key 'servers'; portable global "
                "Copilot `~/.copilot/mcp-config.json` uses root key 'mcpServers'.",
            ),
            verification_status="documentation-verified",
        )

    stdio_entry: dict[str, object] = {"command": command, "args": args}
    if cid == "claude-code":
        joined_cmd = " ".join(shlex.quote(x) for x in [command, *args])
        notes.append(f"CLI equivalent: claude mcp add -s project {server_name} -- {joined_cmd}")
    if cid == "devin":
        notes.append(
            "STDIO only works inside Devin's execution environment where this repo and `ontograph` "
            "are installed (prefer gitignored `.devin/mcp_config.local.json`). Cloud Devin cannot "
            "reach your private laptop workspace."
        )
    if cid in ("cline", "roo-code"):
        stdio_entry["disabled"] = False
        stdio_entry["alwaysAllow"] = []
    if cid == "antigravity":
        stdio_entry["disabled"] = False
        joined_cmd = " ".join(shlex.quote(x) for x in [command, *args])
        notes.append(f"CLI equivalent: agy mcp add {server_name} {joined_cmd}")
        notes.append("agy 1.6.1 writes ~/.gemini/config/mcp_config.json (mode 0600).")

    target_map = {
        "cursor": ".cursor/mcp.json",
        "antigravity": "~/.gemini/config/mcp_config.json",
        "gemini-cli": "~/.gemini/settings.json",
        "claude-code": ".mcp.json",
        "windsurf": "~/.codeium/windsurf/mcp_config.json",
        "cline": "~/.cline/data/settings/cline_mcp_settings.json",
        "roo-code": ".roo/mcp.json",
        "jetbrains": "Settings | Tools | AI Assistant | Model Context Protocol (MCP)",
        "devin": ".devin/mcp_config.local.json",
        "generic": "mcp.json",
    }
    return ClientConfigOutput(
        client=cid,
        target_path=target_map[cid],
        fmt="json",
        content=json.dumps(
            {"mcpServers": {server_name: stdio_entry}}, indent=2, ensure_ascii=False
        ),
        notes=tuple(notes),
        verification_status="documentation-verified",
    )


def generate_deeplink(
    client: str,
    workspace: str | Path,
    *,
    command: str = "ontograph",
    server_name: str = "ontograph",
    bug_mode: str = "auto",
    budget: str = "balanced",
    dynamic_workspace: bool = False,
) -> str | None:
    """Return an officially documented one-click install URI where supported, else None."""
    cid = client.strip().lower()
    ws_arg: str | Path = (
        _resolve_dynamic_workspace_arg(cid, scope="project")
        if (dynamic_workspace or str(workspace).strip().lower() == "auto")
        else Path(os.path.realpath(Path(workspace)))
    )
    args = _stdio_args(ws_arg, mode=bug_mode, budget=budget)
    if cid == "vscode":
        cfg = {"name": server_name, "type": "stdio", "command": command, "args": args}
        return "vscode:mcp/install?" + urllib.parse.quote(
            json.dumps(cfg, separators=(",", ":"), ensure_ascii=False), safe=""
        )
    if cid == "cursor":
        cfg_b64 = base64.b64encode(
            json.dumps(
                {"command": command, "args": args}, separators=(",", ":"), ensure_ascii=False
            ).encode("utf-8")
        ).decode("ascii")
        q_name = urllib.parse.quote(server_name, safe="")
        q_cfg = urllib.parse.quote(cfg_b64, safe="")
        return f"cursor://anysphere.cursor-deeplink/mcp/install?name={q_name}&config={q_cfg}"
    return None


__all__ = [
    "ALL_CLIENTS",
    "ClientConfigOutput",
    "ClientId",
    "ClientRulesOutput",
    "generate_client_config",
    "generate_deeplink",
    "generate_ide_rules",
]
