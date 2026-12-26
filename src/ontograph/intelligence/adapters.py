"""Phase H universal coding-agent adapter contract, capability matrix, and hook engine."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ontograph.config import default_cache_root, default_workspace_cache_dir, workspace_id_for
from ontograph.inputs.security import ProductionRedactor
from ontograph.intelligence.terminal import (
    DEFAULT_MAX_BYTES,
    READ_CHUNK_BYTES,
    SMALL_OUTPUT_BYPASS_BYTES,
    StreamingTerminalCompressor,
    TerminalRecoveryStore,
    _clamp_utf8_md,
    _is_binary,
)
from ontograph.workspace import WorkspaceJail, ensure_private_dir


def _is_forbidden_root(path: Path) -> bool:
    anchor = Path(path.anchor) if path.anchor else Path("/")
    if path == anchor:
        return True
    try:
        return path == Path(os.path.realpath(Path.home()))
    except Exception:
        return False

CapabilityState = Literal[
    "unsupported",
    "configuration_supported",
    "configured",
    "subprocess_verified",
    "native_adapter_verified",
    "model_delivery_verified",
]

ADAPTER_MANAGED_MARKER = "// ontograph-managed-adapter:v2"
HOOK_COMMAND_MARKER = " hook --client "
MAX_HOOK_STDIN_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True)
class HostCapability:
    client_id: str
    label: str
    tier: Literal[1, 2, 3]
    mcp_supported: bool
    mcp_format: Literal["json", "toml"]
    project_mcp_root_key: str
    global_mcp_root_key: str
    native_hook_supported: bool
    native_hook_mechanism: str
    native_hook_project_path: str | None
    native_hook_global_path: str | None
    dynamic_workspace: bool
    session_identity: bool
    default_capability_state: CapabilityState
    notes: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "client_id": self.client_id,
            "label": self.label,
            "tier": self.tier,
            "mcp_supported": self.mcp_supported,
            "mcp_format": self.mcp_format,
            "native_hook_supported": self.native_hook_supported,
            "native_hook_mechanism": self.native_hook_mechanism,
            "native_hook_project_path": self.native_hook_project_path,
            "native_hook_global_path": self.native_hook_global_path,
            "dynamic_workspace": self.dynamic_workspace,
            "session_identity": self.session_identity,
            "capability_state": self.default_capability_state,
            "notes": self.notes,
        }


HOST_CAPABILITIES: dict[str, HostCapability] = {
    "opencode": HostCapability(
        client_id="opencode",
        label="OpenCode",
        tier=1,
        mcp_supported=True,
        mcp_format="json",
        project_mcp_root_key="mcp.servers",
        global_mcp_root_key="mcp.servers",
        native_hook_supported=True,
        native_hook_mechanism="plugin:ctx.tool.hook('execute.after')",
        native_hook_project_path=".opencode/plugins/ontograph.js",
        native_hook_global_path="~/.config/opencode/plugins/ontograph.js",
        dynamic_workspace=True,
        session_identity=True,
        default_capability_state="model_delivery_verified",
        notes=(
            "OpenCode v2.6.6 zero-dependency ES module plugin replaces shell tool content/output "
            "before LLM delivery while preserving exitCode, wallTimeSeconds, and metadata."
        ),
    ),
    "claude-code": HostCapability(
        client_id="claude-code",
        label="Claude Code",
        tier=1,
        mcp_supported=True,
        mcp_format="json",
        project_mcp_root_key="mcpServers",
        global_mcp_root_key="mcpServers",
        native_hook_supported=True,
        native_hook_mechanism="PostToolUse:hookSpecificOutput.updatedToolOutput",
        native_hook_project_path=".claude/settings.json",
        native_hook_global_path="~/.claude/settings.json",
        dynamic_workspace=True,
        session_identity=True,
        default_capability_state="configuration_supported",
        notes=(
            "Official PostToolUse hook supports updatedToolOutput for Bash; uninstalled locally "
            "(live runtime unverified)."
        ),
    ),
    "devin": HostCapability(
        client_id="devin",
        label="Devin / Cloud",
        tier=1,
        mcp_supported=True,
        mcp_format="json",
        project_mcp_root_key="mcpServers",
        global_mcp_root_key="mcpServers",
        native_hook_supported=True,
        native_hook_mechanism="PostToolUse:hookSpecificOutput.updatedToolOutput",
        native_hook_project_path=".devin/hooks.v1.json",
        native_hook_global_path=None,
        dynamic_workspace=False,
        session_identity=True,
        default_capability_state="configuration_supported",
        notes=(
            "Official .devin/hooks.v1.json PostToolUse supports updatedToolOutput; uninstalled "
            "locally (live runtime unverified)."
        ),
    ),
    "antigravity": HostCapability(
        client_id="antigravity",
        label="Google Antigravity",
        tier=2,
        mcp_supported=True,
        mcp_format="json",
        project_mcp_root_key="mcpServers",
        global_mcp_root_key="mcpServers",
        native_hook_supported=False,
        native_hook_mechanism="unsupported:PostToolUse_omits_tool_output",
        native_hook_project_path=None,
        native_hook_global_path=None,
        dynamic_workspace=True,
        session_identity=True,
        default_capability_state="subprocess_verified",
        notes=(
            "agy 1.6.4 MCP + GEMINI.md verified. Official hooks.json PostToolUse does not pass "
            "original command output on stdin; use MCP + `ontograph run` CLI."
        ),
    ),
    "vscode": HostCapability(
        client_id="vscode",
        label="VS Code / GitHub Copilot",
        tier=2,
        mcp_supported=True,
        mcp_format="json",
        project_mcp_root_key="servers",
        global_mcp_root_key="mcpServers",
        native_hook_supported=False,
        native_hook_mechanism="unsupported:postToolUse_cannot_replace_output",
        native_hook_project_path=None,
        native_hook_global_path=None,
        dynamic_workspace=True,
        session_identity=False,
        default_capability_state="subprocess_verified",
        notes=(
            "VS Code 1.151.1 local MCP (.vscode/mcp.json or ~/.copilot/mcp-config.json) + "
            "copilot-instructions.md. Copilot postToolUse cannot replace native tool output."
        ),
    ),
    "codex": HostCapability(
        client_id="codex",
        label="OpenAI Codex",
        tier=2,
        mcp_supported=True,
        mcp_format="toml",
        project_mcp_root_key="mcp_servers",
        global_mcp_root_key="mcp_servers",
        native_hook_supported=False,
        native_hook_mechanism="unsupported:PostToolUse_omits_updatedToolOutput",
        native_hook_project_path=None,
        native_hook_global_path=None,
        dynamic_workspace=True,
        session_identity=False,
        default_capability_state="subprocess_verified",
        notes=(
            "Bundled codex-cli 0.180.0 TOML MCP verified; PostToolUse schema lacks "
            "updatedToolOutput for built-in shell tools."
        ),
    ),
    "cursor": HostCapability(
        client_id="cursor",
        label="Cursor",
        tier=2,
        mcp_supported=True,
        mcp_format="json",
        project_mcp_root_key="mcpServers",
        global_mcp_root_key="mcpServers",
        native_hook_supported=False,
        native_hook_mechanism="unsupported:afterShellExecution_observational_only",
        native_hook_project_path=None,
        native_hook_global_path=None,
        dynamic_workspace=True,
        session_identity=False,
        default_capability_state="configuration_supported",
        notes=(
            "Cursor hooks.json afterShellExecution/postToolUse are observational only; "
            "uninstalled locally (live runtime unverified)."
        ),
    ),
    "gemini-cli": HostCapability(
        client_id="gemini-cli",
        label="Gemini CLI",
        tier=2,
        mcp_supported=True,
        mcp_format="json",
        project_mcp_root_key="mcpServers",
        global_mcp_root_key="mcpServers",
        native_hook_supported=False,
        native_hook_mechanism="unsupported:AfterTool_additionalContext_only",
        native_hook_project_path=None,
        native_hook_global_path=None,
        dynamic_workspace=True,
        session_identity=True,
        default_capability_state="configuration_supported",
        notes=(
            "Gemini CLI AfterTool supports additionalContext/audit/deny only, not output "
            "replacement; uninstalled locally."
        ),
    ),
    "windsurf": HostCapability(
        client_id="windsurf",
        label="Windsurf",
        tier=2,
        mcp_supported=True,
        mcp_format="json",
        project_mcp_root_key="mcpServers",
        global_mcp_root_key="mcpServers",
        native_hook_supported=False,
        native_hook_mechanism="unsupported:post_run_command_observational_only",
        native_hook_project_path=None,
        native_hook_global_path=None,
        dynamic_workspace=False,
        session_identity=False,
        default_capability_state="configuration_supported",
        notes="Windsurf Cascade post_run_command is observational only; uninstalled locally.",
    ),
    "cline": HostCapability(
        client_id="cline",
        label="Cline",
        tier=2,
        mcp_supported=True,
        mcp_format="json",
        project_mcp_root_key="mcpServers",
        global_mcp_root_key="mcpServers",
        native_hook_supported=False,
        native_hook_mechanism="unsupported:PostToolUse_contextModification_only",
        native_hook_project_path=None,
        native_hook_global_path=None,
        dynamic_workspace=False,
        session_identity=False,
        default_capability_state="configuration_supported",
        notes="Cline PostToolUse appends contextModification only; uninstalled locally.",
    ),
    "roo-code": HostCapability(
        client_id="roo-code",
        label="Roo Code",
        tier=2,
        mcp_supported=True,
        mcp_format="json",
        project_mcp_root_key="mcpServers",
        global_mcp_root_key="mcpServers",
        native_hook_supported=False,
        native_hook_mechanism="unsupported:no_native_hook_api",
        native_hook_project_path=None,
        native_hook_global_path=None,
        dynamic_workspace=False,
        session_identity=False,
        default_capability_state="configuration_supported",
        notes="Roo Code has no native post-tool hook API; MCP + .roorules supported.",
    ),
    "jetbrains": HostCapability(
        client_id="jetbrains",
        label="JetBrains AI",
        tier=3,
        mcp_supported=True,
        mcp_format="json",
        project_mcp_root_key="mcpServers",
        global_mcp_root_key="mcpServers",
        native_hook_supported=False,
        native_hook_mechanism="unsupported:no_native_hook_api",
        native_hook_project_path=None,
        native_hook_global_path=None,
        dynamic_workspace=False,
        session_identity=False,
        default_capability_state="configuration_supported",
        notes="JetBrains AI Assistant requires manual MCP JSON import in IDE settings.",
    ),
    "generic": HostCapability(
        client_id="generic",
        label="Generic MCP",
        tier=3,
        mcp_supported=True,
        mcp_format="json",
        project_mcp_root_key="mcpServers",
        global_mcp_root_key="mcpServers",
        native_hook_supported=False,
        native_hook_mechanism="unsupported:generic_mcp_only",
        native_hook_project_path=None,
        native_hook_global_path=None,
        dynamic_workspace=True,
        session_identity=False,
        default_capability_state="subprocess_verified",
        notes="Standard STDIO/Streamable HTTP MCP verified against mcp==2.4.1 client.",
    ),
}

_TERMINAL_TOOLS = frozenset(
    {
        "shell",
        "bash",
        "run_command",
        "run_shell_command",
        "terminal",
        "execute_command",
        "shell_command",
    }
)
_INTERACTIVE_CMDS = frozenset(
    {"vim", "nvim", "nano", "vi", "less", "more", "top", "htop", "ssh", "tmux", "screen"}
)
_EXACT_RAW_CMDS = frozenset({"cat", "head", "tail", "base64", "xxd", "hexdump", "od", "jq", "yq"})
_WRAPPED_CMDS = frozenset({"rtk", "context-mode"})
_MACHINE_FLAGS = frozenset({"--porcelain", "--raw", "--no-compress", "--binary"})
_SECRET_HINT_RE = re.compile(
    r"(?i)(?:-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|eyJ[A-Za-z0-9_-]{8,}\.eyJ|"
    r"\b(?:sk-|rk_(?:live|test)_|xox[bpars]-|glpat-|AIza|gh[pousr]_|AKIA[0-9A-Z]{12})|"
    r"(?:authorization|proxy-authorization|set-cookie|cookie|x-(?:api-key|auth|session|access|refresh)-?token)\s*:|"
    r"://[^/\s:@]+:[^/\s@]+@|"
    r"\b[A-Z0-9_]*(?:API_?KEY|TOKEN|SECRET|PASS(?:WORD|WD)?|CREDENTIAL|PWD)\b[^=\n]{0,36}[=:])"
)


def get_host_capability(client: str) -> HostCapability:
    cid = client.strip().lower()
    if cid not in HOST_CAPABILITIES:
        raise ValueError(f"Unsupported client {client!r}")
    return HOST_CAPABILITIES[cid]


def _parse_cmd_tokens(command: str) -> list[str]:
    s = command.strip()
    if not s:
        return []
    try:
        toks = shlex.split(s)
    except ValueError:
        toks = s.split()
    # Skip leading env assignments (KEY=VAL cmd ...) and `env` wrapper.
    idx = 0
    while idx < len(toks):
        t = toks[idx]
        if t == "env" or ("=" in t and not t.startswith("-") and t.split("=", 1)[0].isidentifier()):
            idx += 1
            continue
        break
    return toks[idx:]


@dataclass(frozen=True)
class EligibilityDecision:
    eligible: bool
    reason: str
    argv: tuple[str, ...] = ()


def classify_tool_eligibility(
    *,
    tool_name: str,
    command: str = "",
    output_bytes: bytes = b"",
    metadata: dict[str, Any] | None = None,
) -> EligibilityDecision:
    """Classify whether a host tool result is eligible for post-execution compression."""
    t_norm = tool_name.strip().lower()
    if t_norm.startswith(("mcp__", "ontograph")) or t_norm not in _TERMINAL_TOOLS:
        return EligibilityDecision(False, "non_terminal_tool")

    meta = metadata or {}
    if (
        meta.get("ontograph_compressed") is True
        or meta.get("rtk_compressed") is True
        or meta.get("context_mode_compressed") is True
    ):
        return EligibilityDecision(False, "already_compressed_metadata")

    if not output_bytes:
        return EligibilityDecision(False, "empty_output")
    if _is_binary(output_bytes):
        return EligibilityDecision(False, "binary_output")

    toks = _parse_cmd_tokens(command)
    if toks:
        exe = Path(toks[0]).name.lower()
        sub = toks[1].lower() if len(toks) > 1 else ""
        if exe in ("ontograph", "ontograph-mcp") and sub in ("run", "recover", "compress"):
            return EligibilityDecision(False, "already_wrapped_ontograph", tuple(toks[:6]))
        if exe in _WRAPPED_CMDS:
            return EligibilityDecision(False, "already_wrapped_external", tuple(toks[:6]))
        if exe in _INTERACTIVE_CMDS:
            return EligibilityDecision(False, "interactive_command", tuple(toks[:6]))
        if exe in _EXACT_RAW_CMDS:
            return EligibilityDecision(False, "exact_stream_command", tuple(toks[:6]))
        if "ONTOGRAPH_RAW=1" in command:
            return EligibilityDecision(False, "explicit_raw_env", tuple(toks[:6]))
        tok_set = {t.lower() for t in toks}
        if tok_set & _MACHINE_FLAGS:
            return EligibilityDecision(False, "machine_readable_flag", tuple(toks[:6]))
        if exe == "git" and sub == "format-patch":
            return EligibilityDecision(False, "apply_ready_patch", tuple(toks[:6]))
        if exe == "git" and sub == "diff" and ({"-p", "--patch", "--binary"} & tok_set):
            return EligibilityDecision(False, "apply_ready_patch", tuple(toks[:6]))
        if exe == "diff" and ({"-u", "--unified"} & tok_set):
            return EligibilityDecision(False, "apply_ready_patch", tuple(toks[:6]))

    return EligibilityDecision(True, "eligible_terminal_output", tuple(toks[:6]))


def _resolve_safe_cache_dir(workspace_dir: str | None) -> tuple[Path | None, str | None, str]:
    if not workspace_dir or not str(workspace_dir).strip():
        return None, None, ""
    try:
        p = Path(str(workspace_dir)).expanduser()
        if not p.is_dir():
            return None, None, ""
        canon = Path(os.path.realpath(p))
        if _is_forbidden_root(canon):
            return None, None, ""
        jail = WorkspaceJail(canon)
        ws_id = workspace_id_for(jail.root)
        return default_workspace_cache_dir(jail.root), ws_id, str(jail.root)
    except Exception:
        return None, None, ""


def process_adapter_tool_result(
    *,
    client: str,
    tool_name: str,
    command: str = "",
    output_text: str = "",
    exit_code: int | None = None,
    workspace_dir: str | None = None,
    session_id: str = "",
    metadata: dict[str, Any] | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> dict[str, Any]:
    """Process one host tool result through Phase G compression + H.3 short-output security."""
    t0 = time.perf_counter()
    raw_bytes = output_text.encode("utf-8", errors="replace")
    raw_len = len(raw_bytes)
    dec = classify_tool_eligibility(
        tool_name=tool_name,
        command=command,
        output_bytes=raw_bytes,
        metadata=metadata,
    )
    if not dec.eligible:
        return {
            "ok": True,
            "client": client,
            "modified": False,
            "bypassed": True,
            "reason": dec.reason,
            "redacted": False,
            "redacted_count": 0,
            "byte_identical": True,
            "raw_bytes": raw_len,
            "output_bytes": raw_len,
            "reduction_pct": 0.0,
            "recovery_handle": None,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    eff_cap = max(256, min(9_800, int(max_bytes)))
    # H.3: Small eligible output bypasses compression BUT still enforces ProductionRedactor.
    if raw_len <= SMALL_OUTPUT_BYPASS_BYTES and eff_cap >= SMALL_OUTPUT_BYPASS_BYTES:
        red = ProductionRedactor()
        lines = output_text.splitlines(keepends=True)
        red_out = "".join(red.redact_line(ln) for ln in lines)
        red_cnt = red.redaction_count
        if red_cnt > 0 and red_out != output_text:
            out_b = len(red_out.encode("utf-8", "replace"))
            return {
                "ok": True,
                "client": client,
                "modified": True,
                "bypassed": True,
                "reason": "small_output_redacted",
                "redacted": True,
                "redacted_count": red_cnt,
                "byte_identical": False,
                "raw_bytes": raw_len,
                "output_bytes": out_b,
                "reduction_pct": round((1.0 - out_b / max(1, raw_len)) * 100.0, 2),
                "output": red_out,
                "recovery_handle": None,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        return {
            "ok": True,
            "client": client,
            "modified": False,
            "bypassed": True,
            "reason": "small_output_bypass",
            "redacted": False,
            "redacted_count": 0,
            "byte_identical": True,
            "raw_bytes": raw_len,
            "output_bytes": raw_len,
            "reduction_pct": 0.0,
            "recovery_handle": None,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    # Stream in bounded chunks through Phase G StreamingTerminalCompressor.
    comp = StreamingTerminalCompressor(
        argv=dec.argv,
        max_bytes=eff_cap,
        force_compress=True,
        capture_recovery=True,
    )
    for pos in range(0, raw_len, READ_CHUNK_BYTES):
        comp.feed(raw_bytes[pos : pos + READ_CHUNK_BYTES], stream="stdout")
    pre = comp.finish(exit_code=exit_code)

    rec_h: str | None = None
    rec_unavail_note = ""
    cdir, ws_id, safe_cwd = _resolve_safe_cache_dir(workspace_dir)
    if not pre.binary_detected and pre.omitted_bytes > 0:
        if cdir is not None and ws_id is not None:
            import secrets as _sec

            body_b, grps, trunc_st = comp.build_recovery_payload()
            cand_h = f"trun_{_sec.token_urlsafe(16)}"
            safe_sid = (
                session_id if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", session_id or "") else ""
            )
            rec_hint = f"{cand_h} --session {safe_sid}" if safe_sid else cand_h
            final = comp.finish(exit_code=exit_code, recovery_handle=rec_hint)
            try:
                rec_h = TerminalRecoveryStore(cdir).save(
                    workspace_id=ws_id,
                    argv=dec.argv or (tool_name,),
                    cwd=safe_cwd,
                    exit_code=int(exit_code or 0),
                    fmt=final.fmt,
                    raw_bytes=final.raw_bytes,
                    compressed_bytes=final.compressed_bytes,
                    redacted_count=final.redacted_count,
                    omitted_bytes=final.omitted_bytes,
                    redacted_body=body_b,
                    groups=grps,
                    truncated_storage=trunc_st,
                    session_id=safe_sid,
                    handle=cand_h,
                )
            except Exception:
                rec_h = None
                final = pre
                rec_unavail_note = "\nNote: Recovery storage unavailable; omitted output not saved."
        else:
            final = pre
            rec_unavail_note = "\nNote: Recovery unavailable (no authorized workspace cache)."
    else:
        final = pre

    out_md = final.markdown
    if rec_unavail_note:
        out_md = _clamp_utf8_md(out_md + rec_unavail_note, eff_cap)

    out_len = len(out_md.encode("utf-8", "replace"))
    if cdir is not None:
        with contextlib.suppress(Exception):
            from ontograph.mcp.roi import WorkspaceROILedger

            WorkspaceROILedger(cdir).record(
                bytes_delivered=out_len,
                raw_source_bytes_avoided=0,
                log_bytes_distilled=raw_len,
            )

    return {
        "ok": True,
        "client": client,
        "modified": True,
        "bypassed": False,
        "reason": "compressed",
        "fmt": final.fmt,
        "exit_code": exit_code,
        "redacted": final.redacted_count > 0,
        "redacted_count": final.redacted_count,
        "byte_identical": False,
        "raw_bytes": raw_len,
        "output_bytes": out_len,
        "omitted_bytes": max(0, raw_len - out_len),
        "omitted_groups": final.omitted_groups,
        "reduction_pct": round((1.0 - out_len / max(1, raw_len)) * 100.0, 2),
        "recovery_handle": rec_h,
        "output": out_md,
        "metadata": final.metadata,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _extract_response_text(resp: Any) -> tuple[str, int | None]:
    if isinstance(resp, str):
        return resp, None
    if isinstance(resp, dict):
        ec = resp.get("exitCode", resp.get("exit_code"))
        exit_code = int(ec) if isinstance(ec, int) else None
        for k in ("output", "stdout", "text", "content", "result"):
            v = resp.get(k)
            if isinstance(v, str):
                stderr_v = resp.get("stderr")
                if k == "stdout" and isinstance(stderr_v, str) and stderr_v:
                    return v + ("\n" if v and not v.endswith("\n") else "") + stderr_v, exit_code
                return v, exit_code
    return "", None


def handle_hook_stdin(
    client: str, raw_stdin: str, *, max_bytes: int = DEFAULT_MAX_BYTES
) -> dict[str, Any]:
    """Handle one host PostToolUse / execute.after JSON payload and return host-valid JSON."""
    cid = client.strip().lower()
    if not raw_stdin.strip():
        return {} if cid in ("claude-code", "devin") else {"ok": True, "modified": False}
    try:
        payload = json.loads(raw_stdin)
    except json.JSONDecodeError:
        return {} if cid in ("claude-code", "devin") else {"ok": False, "modified": False}
    if not isinstance(payload, dict):
        return {} if cid in ("claude-code", "devin") else {"ok": False, "modified": False}

    if cid == "opencode":
        return process_adapter_tool_result(
            client="opencode",
            tool_name=str(payload.get("tool") or ""),
            command=str(payload.get("command") or ""),
            output_text=str(payload.get("output") or ""),
            exit_code=(
                int(payload["exit_code"])
                if isinstance(payload.get("exit_code"), int)
                else None
            ),
            workspace_dir=str(payload.get("workspace") or "") or None,
            session_id=str(payload.get("session_id") or ""),
            metadata=payload.get("metadata") if isinstance(payload.get("metadata"), dict) else None,
            max_bytes=int(payload.get("max_bytes") or max_bytes),
        )

    # Claude Code / Devin PostToolUse stdin contract.
    tool_name = str(payload.get("tool_name") or "")
    tool_input = payload.get("tool_input")
    command = str(tool_input.get("command") or "") if isinstance(tool_input, dict) else ""
    out_txt, ec = _extract_response_text(payload.get("tool_response"))
    res = process_adapter_tool_result(
        client=cid,
        tool_name=tool_name,
        command=command,
        output_text=out_txt,
        exit_code=ec,
        workspace_dir=str(payload.get("cwd") or "") or None,
        session_id=str(payload.get("session_id") or ""),
        metadata=payload.get("metadata") if isinstance(payload.get("metadata"), dict) else None,
        max_bytes=max_bytes,
    )
    if res.get("modified") and isinstance(res.get("output"), str):
        return {
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "updatedToolOutput": res["output"],
            }
        }
    return {}


def render_opencode_plugin_js(
    *,
    command: str,
    command_prefix_args: tuple[str, ...] = (),
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> str:
    """Render zero-dependency OpenCode v2.6+ ES module plugin calling the durable OntoGraph CLI."""
    cmd_json = json.dumps(command)
    prefix_json = json.dumps(list(command_prefix_args))
    secret_re_json = json.dumps(_SECRET_HINT_RE.pattern.removeprefix("(?i)"))
    skip_re_json = json.dumps(
        r"^\s*(?:(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)*(?:env\s+)*)"
        r"(?:(?:\S*/)?(?:ontograph(?:-mcp)?\s+(?:run|recover|compress)|"
        r"rtk|context-mode|vim|nvim|nano|vi|less|more|top|htop|ssh|"
        r"cat|head|tail|base64|xxd|hexdump|od|jq|yq))\b"
    )
    return "\n".join(
        [
            ADAPTER_MANAGED_MARKER,
            "// Thin OpenCode v2 post-execution adapter delegating to OntoGraph Phase G.",
            "// Preserves native execution, permissions, exit codes, and metadata (zero reruns).",
            'import { spawn } from "child_process";',
            "",
            f"const OG_CMD = {cmd_json};",
            f"const OG_PREFIX = {prefix_json};",
            f"const MAX_BYTES = {int(max_bytes)};",
            f"const BYPASS_BYTES = {SMALL_OUTPUT_BYPASS_BYTES};",
            "const TIMEOUT_MS = 5000;",
            'const TERM_TOOLS = new Set(["shell", "bash"]);',
            f"const SECRET_HINT_RE = new RegExp({secret_re_json}, 'i');",
            f"const SKIP_CMD_RE = new RegExp({skip_re_json}, 'i');",
            "",
            "function runHook(payload) {",
            "  return new Promise((resolve) => {",
            "    let settled = false;",
            "    const finish = (v) => { if (!settled) { settled = true; resolve(v); } };",
            "    let child;",
            "    try {",
            "      const args = [",
            '        ...OG_PREFIX, "hook", "--client", "opencode",',
            '        "--max-bytes", String(MAX_BYTES),',
            "      ];",
            '      const opts = { shell: false, stdio: ["pipe", "pipe", "ignore"] };',
            "      child = spawn(OG_CMD, args, opts);",
            "    } catch (_e) {",
            "      return finish(null);",
            "    }",
            "    const timer = setTimeout(() => {",
            '      try { child.kill("SIGKILL"); } catch (_e) {}',
            "      finish(null);",
            "    }, TIMEOUT_MS);",
            "    const chunks = [];",
            '    child.stdout.on("data", (d) => chunks.push(d));',
            '    child.on("error", () => { clearTimeout(timer); finish(null); });',
            '    child.on("close", (code) => {',
            "      clearTimeout(timer);",
            "      if (code !== 0) return finish(null);",
            '      try { finish(JSON.parse(Buffer.concat(chunks).toString("utf8"))); }',
            "      catch (_e) { finish(null); }",
            "    });",
            "    try { child.stdin.end(JSON.stringify(payload)); }",
            "    catch (_e) { clearTimeout(timer); finish(null); }",
            "  });",
            "}",
            "",
            "function applyText(event, text, partIdx) {",
            "  const c = event.result.content;",
            "  if (Array.isArray(c) && partIdx >= 0) {",
            "    event.result.content = c.map((p, i) => (i === partIdx ? { ...p, text } : p));",
            '  } else if (typeof c === "string") {',
            "    event.result.content = text;",
            "  }",
            "  const o = event.result.output;",
            '  if (o && typeof o === "object" && "output" in o) {',
            "    event.result.output = { ...o, output: text };",
            '  } else if (typeof o === "string") {',
            "    event.result.output = text;",
            "  }",
            "}",
            "",
            "export default {",
            '  id: "ontograph-terminal-adapter",',
            "  async setup(ctx) {",
            "    const loc = (ctx && ctx.location) || {};",
            '    const wsDir = loc.directory || (loc.project && loc.project.canonical) || "";',
            '    await ctx.tool.hook("execute.after", async (event) => {',
            '      if (!event || event.status !== "completed" || !event.result) return;',
            '      const tool = String(event.tool || "").toLowerCase();',
            "      if (!TERM_TOOLS.has(tool)) return;",
            '      const m = (event.result.metadata && typeof event.result.metadata === "object")',
            "        ? event.result.metadata : {};",
            "      if (m.ontograph_compressed || m.rtk_compressed || m.context_mode_compressed) {",
            "        return;",
            "      }",
            '      const inp = (event.input && typeof event.input === "object")',
            "        ? event.input : {};",
            '      const cmd = typeof inp.command === "string" ? inp.command : "";',
            '      if (SKIP_CMD_RE.test(cmd) || cmd.includes("ONTOGRAPH_RAW=1")) return;',
            "      const c = event.result.content;",
            "      const o = event.result.output;",
            '      let raw = "";',
            "      let partIdx = -1;",
            "      if (Array.isArray(c)) {",
            "        partIdx = c.findIndex(",
            '          (p) => p && p.type === "text" && typeof p.text === "string",',
            "        );",
            "        if (partIdx >= 0) raw = c[partIdx].text;",
            '      } else if (typeof c === "string") {',
            "        raw = c;",
            "      }",
            '      if (!raw && o && typeof o === "object" && typeof o.output === "string") {',
            "        raw = o.output;",
            "      }",
            "      if (!raw) return;",
            '      const rawBytes = Buffer.byteLength(raw, "utf8");',
            "      const hasSecret = SECRET_HINT_RE.test(raw);",
            "      if (rawBytes <= BYPASS_BYTES && !hasSecret) return;",
            '      const exitCode = (o && typeof o === "object" && typeof o.exitCode === "number")',
            '        ? o.exitCode : (typeof m.exit === "number" ? m.exit : null);',
            '      const wd = (typeof inp.workdir === "string" && inp.workdir)',
            "        ? inp.workdir : wsDir;",
            "      const res = await runHook({",
            "        tool, command: cmd, output: raw, exit_code: exitCode,",
            '        workspace: wd, session_id: String(event.sessionID || ""),',
            "        metadata: m, max_bytes: MAX_BYTES,",
            "      });",
            "      if (!res || res.ok !== true) {",
            "        if (hasSecret) {",
            '          const msg = "[OntoGraph adapter error: suspected secret suppressed]";',
            "          applyText(event, msg, partIdx);",
            "        }",
            "        return;",
            "      }",
            '      if (!res.modified || typeof res.output !== "string") return;',
            "      applyText(event, res.output, partIdx);",
            "      event.result.metadata = { ...m, ontograph_compressed: true };",
            "    });",
            "  },",
            "};",
            "",
        ]
    )


def _build_hook_shell_command(
    client: str, command: str, command_prefix_args: tuple[str, ...]
) -> str:
    parts = [command, *command_prefix_args, "hook", "--client", client]
    return " ".join(shlex.quote(p) for p in parts)


def _is_ontograph_hook_group(group: Any, client: str) -> bool:
    if not isinstance(group, dict):
        return False
    hooks = group.get("hooks")
    if not isinstance(hooks, list):
        return False
    marker = f"hook --client {client}"
    return any(isinstance(h, dict) and marker in str(h.get("command", "")) for h in hooks)


def merge_post_tool_hook_json(
    existing_text: str | None,
    *,
    client: str,
    command: str,
    command_prefix_args: tuple[str, ...] = (),
    disconnect: bool = False,
) -> tuple[str, Literal["created", "merged", "unchanged", "removed", "not_found"], str]:
    """Merge or remove only the OntoGraph PostToolUse hook entry for Claude Code / Devin."""
    hook_cmd = _build_hook_shell_command(client, command, command_prefix_args)
    entry = {
        "matcher": "Bash",
        "hooks": [{"type": "command", "command": hook_cmd, "timeout": 10}],
    }
    if disconnect:
        if not existing_text or not existing_text.strip():
            return "", "not_found", "Hook config absent."
        obj = json.loads(existing_text)
        hooks_map = obj.get("hooks") if isinstance(obj, dict) else None
        if not isinstance(hooks_map, dict):
            return existing_text, "not_found", "No OntoGraph PostToolUse hook present."
        post = hooks_map.get("PostToolUse")
        if not isinstance(post, list):
            return existing_text, "not_found", "No OntoGraph PostToolUse hook present."
        kept = [g for g in post if not _is_ontograph_hook_group(g, client)]
        if len(kept) == len(post):
            return existing_text, "not_found", "No OntoGraph PostToolUse hook present."
        hooks_map["PostToolUse"] = kept
        return json.dumps(obj, indent=2, ensure_ascii=False) + "\n", "removed", "removed hook"

    if existing_text is None or not existing_text.strip():
        obj = {"hooks": {"PostToolUse": [entry]}}
        txt = json.dumps(obj, indent=2, ensure_ascii=False) + "\n"
        return txt, "created", "created hook config"
    obj = json.loads(existing_text)
    if not isinstance(obj, dict):
        raise ValueError("Existing hook settings root must be a JSON object.")
    hooks_map = obj.setdefault("hooks", {})
    if not isinstance(hooks_map, dict):
        raise ValueError("Existing `hooks` field must be a JSON object.")
    post = hooks_map.setdefault("PostToolUse", [])
    if not isinstance(post, list):
        raise ValueError("Existing `hooks.PostToolUse` field must be a JSON array.")
    for idx, g in enumerate(post):
        if _is_ontograph_hook_group(g, client):
            if g == entry:
                return existing_text, "unchanged", "hook already current"
            post[idx] = entry
            return json.dumps(obj, indent=2, ensure_ascii=False) + "\n", "merged", "updated hook"
    post.append(entry)
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n", "merged", "added hook"


def detect_coexisting_adapters(client: str, workspace_root: Path) -> list[str]:
    """Detect third-party terminal compressors/hooks non-destructively (H.6)."""
    notes: list[str] = []
    if shutil.which("rtk"):
        notes.append("rtk detected on PATH (OntoGraph bypasses `rtk` commands automatically)")
    cid = client.strip().lower()
    if cid == "opencode":
        for pdir in (
            Path.home() / ".config" / "opencode" / "plugins",
            workspace_root / ".opencode" / "plugins",
        ):
            if pdir.is_dir():
                for item in sorted(pdir.iterdir()):
                    if item.name == "ontograph.js":
                        continue
                    low = item.name.lower()
                    if any(k in low for k in ("rtk", "context-mode", "dcp", "prune", "compress")):
                        notes.append(f"Coexisting OpenCode plugin detected: {item}")
    elif cid == "claude-code":
        cc_cfgs = (
            Path.home() / ".claude" / "settings.json",
            workspace_root / ".claude" / "settings.json",
        )
        for cfg in cc_cfgs:
            if cfg.is_file():
                with contextlib.suppress(Exception):
                    txt = cfg.read_text(encoding="utf-8")
                    if any(k in txt.lower() for k in ("rtk", "context-mode")):
                        notes.append(f"Coexisting hook command referenced in {cfg}")
    return notes


class InstallOwnershipRegistry:
    """Tracks OntoGraph-managed installation artifacts outside indexed repos (H.10)."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path if path is not None else (default_cache_root() / "install_ownership.json")

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> dict[str, Any]:
        if not self._path.is_file():
            return {"schema_version": "ontograph-ownership-v1", "entries": {}}
        try:
            obj = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(obj, dict) and isinstance(obj.get("entries"), dict):
                return obj
        except (OSError, json.JSONDecodeError):
            pass
        return {"schema_version": "ontograph-ownership-v1", "entries": {}}

    def _save(self, data: dict[str, Any]) -> None:
        ensure_private_dir(self._path.parent)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        with contextlib.suppress(OSError):
            os.chmod(tmp, 0o600)
        os.replace(tmp, self._path)

    def record(
        self,
        *,
        key: str,
        client: str,
        mcp_target: str | None,
        server_name: str,
        adapter_target: str | None,
        rules_target: str | None,
        allowed_roots: tuple[str, ...] = (),
    ) -> None:
        data = self.load()
        data["entries"][key] = {
            "client": client,
            "mcp_target": mcp_target,
            "server_name": server_name,
            "adapter_target": adapter_target,
            "rules_target": rules_target,
            "allowed_roots": list(allowed_roots),
            "updated_at": round(time.time(), 2),
        }
        self._save(data)

    def remove(self, key: str) -> None:
        data = self.load()
        if key in data["entries"]:
            del data["entries"][key]
            self._save(data)


__all__ = [
    "ADAPTER_MANAGED_MARKER",
    "HOST_CAPABILITIES",
    "MAX_HOOK_STDIN_BYTES",
    "CapabilityState",
    "EligibilityDecision",
    "HostCapability",
    "InstallOwnershipRegistry",
    "classify_tool_eligibility",
    "detect_coexisting_adapters",
    "get_host_capability",
    "handle_hook_stdin",
    "merge_post_tool_hook_json",
    "process_adapter_tool_result",
    "render_opencode_plugin_js",
]
