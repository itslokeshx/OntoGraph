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

from ontograph.config import (
    default_cache_root,
    default_state_root,
    default_workspace_cache_dir,
    workspace_id_for,
)
from ontograph.inputs.security import ProductionRedactor
from ontograph.intelligence.terminal import (
    DEFAULT_MAX_BYTES,
    READ_CHUNK_BYTES,
    SEARCH_COMPACT_MIN_BYTES,
    SEARCH_COMPACT_MIN_LINES,
    SEARCH_DEFAULT_MAX_BYTES,
    SMALL_OUTPUT_BYPASS_BYTES,
    StreamingTerminalCompressor,
    TerminalRecoveryStore,
    _clamp_utf8_md,
    _is_binary,
    compact_search_output,
    has_runtime_crash_noise,
    sanitize_runtime_diagnostic,
)
from ontograph.workspace import (
    WorkspaceJail,
    ensure_private_dir,
    is_forbidden_workspace_root,
)


def _is_forbidden_root(path: Path) -> bool:
    return is_forbidden_workspace_root(path)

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
        native_hook_mechanism="plugin:ctx.tool.hook('execute.after')+ctx.session.hook('context','compaction')",
        native_hook_project_path=".opencode/plugins/ontograph.js",
        native_hook_global_path="~/.config/opencode/plugins/ontograph.js",
        dynamic_workspace=True,
        session_identity=True,
        default_capability_state="model_delivery_verified",
        notes=(
            "OpenCode v2.6.6 zero-dependency ES module plugin handles shell compression, "
            "session-aware terminal deltas, conservative cross-surface read dedup, edit "
            "invalidation, and compaction/context visibility hooks (experimental masking opt-in)."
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
_SEARCH_TOOLS = frozenset({"grep", "glob", "search", "ripgrep", "find_files"})
_SHELL_SEARCH_CMDS = frozenset({"rg", "ripgrep", "grep", "egrep", "fgrep", "ag", "ack"})
_SEARCH_PIPE_LIMITERS = frozenset({"head", "tail"})
_UNSAFE_SEARCH_FLAGS = frozenset(
    {
        "-c",
        "--count",
        "--count-matches",
        "-l",
        "--files-with-matches",
        "-L",
        "--files-without-match",
        "-v",
        "--invert-match",
        "--json",
        "-0",
        "--null",
        "-r",
        "--replace",
        "-A",
        "-B",
        "-C",
        "--after-context",
        "--before-context",
        "--context",
    }
)
_UNSAFE_SEARCH_FLAG_PREFIXES = (
    "-A",
    "-B",
    "-C",
    "--after-context=",
    "--before-context=",
    "--context=",
    "--replace=",
)
_INTERACTIVE_CMDS = frozenset(
    {"vim", "nvim", "nano", "vi", "less", "more", "top", "htop", "ssh", "tmux", "screen"}
)
_EXACT_RAW_CMDS = frozenset({"cat", "head", "tail", "base64", "xxd", "hexdump", "od", "jq", "yq"})
_SOURCE_INSPECTION_CMDS = frozenset(
    {
        "cat",
        "head",
        "tail",
        "sed",
        "awk",
        "gawk",
        "mawk",
        "nl",
        "bat",
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "ripgrep",
        "ag",
        "ack",
        "fd",
        "find",
        "ls",
        "dir",
        "tree",
        "wc",
        "diff",
        "colordiff",
        "cmp",
        "comm",
        "sort",
        "uniq",
        "cut",
        "tr",
        "base64",
        "xxd",
        "hexdump",
        "od",
        "strings",
        "jq",
        "yq",
        "xq",
        "stat",
        "file",
        "readlink",
        "realpath",
        "pwd",
        "which",
        "type",
        "echo",
        "printf",
    }
)
_GIT_INSPECTION_SUBCMDS = frozenset(
    {
        "diff",
        "show",
        "log",
        "blame",
        "grep",
        "ls-files",
        "cat-file",
        "status",
        "rev-parse",
        "branch",
        "tag",
        "format-patch",
    }
)
_SHELL_LOOP_KW = frozenset({"for", "while", "until", "select"})
_SHELL_NAV_CMDS = frozenset({"cd", "pushd", "popd", "export", "unset", "set", "true", "false"})
_SHELL_WRAPPER_CMDS = frozenset({"env", "sudo", "time", "nice", "nohup", "command", "exec"})
_POSITIVE_NOISY_CMDS = frozenset(
    {
        "pytest",
        "py.test",
        "vitest",
        "jest",
        "mocha",
        "ava",
        "tap",
        "rspec",
        "phpunit",
        "ctest",
        "tox",
        "nox",
        "tsc",
        "rustc",
        "gcc",
        "g++",
        "clang",
        "clang++",
        "javac",
        "make",
        "cmake",
        "ninja",
        "msbuild",
        "webpack",
        "vite",
        "esbuild",
        "rollup",
        "parcel",
        "mypy",
        "pyright",
        "ruff",
        "eslint",
        "flake8",
        "pylint",
        "golangci-lint",
        "clippy",
    }
)
_POSITIVE_SUBCMD_RUNNERS: dict[str, frozenset[str]] = {
    "npm": frozenset({"test", "t", "run", "build", "ci", "install", "i", "update", "audit"}),
    "pnpm": frozenset({"test", "run", "build", "install", "i", "add", "update", "exec", "dlx"}),
    "yarn": frozenset({"test", "run", "build", "install", "add", "upgrade", "dlx"}),
    "bun": frozenset({"test", "run", "build", "install", "add", "x"}),
    "npx": frozenset({"vitest", "jest", "tsc", "eslint", "mocha", "playwright", "next", "vite"}),
    "pnpx": frozenset({"vitest", "jest", "tsc", "eslint", "mocha", "playwright", "next", "vite"}),
    "cargo": frozenset({"test", "nextest", "build", "check", "clippy", "bench", "fetch", "doc"}),
    "go": frozenset({"test", "build", "vet", "generate", "mod"}),
    "mvn": frozenset({"test", "compile", "package", "verify", "install", "clean"}),
    "gradle": frozenset({"test", "build", "check", "compileJava", "assemble"}),
    "dotnet": frozenset({"test", "build", "restore", "publish"}),
    "pip": frozenset({"install", "wheel", "compile", "sync"}),
    "pip3": frozenset({"install", "wheel", "compile", "sync"}),
    "uv": frozenset({"sync", "pip", "run", "build", "lock"}),
    "poetry": frozenset({"install", "run", "build", "update"}),
    "apt": frozenset({"install", "update", "upgrade"}),
    "apt-get": frozenset({"install", "update", "upgrade"}),
    "brew": frozenset({"install", "upgrade"}),
    "docker": frozenset({"build", "compose", "logs"}),
}
_INLINE_SCRIPT_RUNNERS = frozenset({"python", "python3", "node", "nodejs", "ruby", "perl", "tsx"})
_POSITIVE_PY_MODULES = frozenset({"pytest", "unittest", "mypy", "ruff", "pip", "build", "flake8"})
_WRAPPED_CMDS = frozenset({"rtk", "context-mode"})
_MACHINE_FLAGS = frozenset({"--porcelain", "--raw", "--no-compress", "--binary"})
_NOISY_TEST_OR_DIAG_RE = re.compile(
    r"(?m)(?:^(?:FAILED|FAIL|ERROR|PASS|PASSED|ok\s+\S+|---\s+FAIL:|●\s+.+|"
    r"\s*[✓✔×✗❯]\s+.+\(\d+\s*m?s\))|"
    r"error\s+TS\d{3,5}:|error\[E\d{4}\]:|\bAssertionError\b|"
    r"\bTraceback \(most recent call last\):|"
    r"\b\d+\s+(?:failed|passed|errors?|warnings?)\b.*\bin\s+\d+(?:\.\d+)?m?s|"
    r"^\s*\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}|"
    r"^(?:INFO|DEBUG|WARN|WARNING|ERROR|TRACE)\b)"
)
_UNIFIED_DIFF_HDR_RE = re.compile(
    r"(?m)(?:^diff --git |^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@)"
)
_CODE_OR_DIFF_LINE_RE = re.compile(
    r"(?m)^(?:diff --git |@@ -\d+|(?:\+\+\+|---) [ab]/|"
    r"[+-]?\s*(?:import\s+[\w{*]|export\s+(?:default\s+)?(?:function|class|const|type|interface)\b|"
    r"def\s+\w+\s*\(|class\s+\w+[\s:(]|function\s+\w+\s*\(|"
    r"(?:pub\s+)?fn\s+\w+\s*\(|func\s+(?:\([^)]*\)\s*)?\w+\s*\(|"
    r"(?:const|let|var)\s+\w+\s*=)|"
    r"\s*\d{1,6}[:|]\s*\S|"
    r"[\w./-]+\.[A-Za-z0-9]{1,6}:\d+:)"
)
_SECRET_HINT_RE = re.compile(
    r"(?i)(?:-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|eyJ[A-Za-z0-9_-]{8,}\.eyJ|"
    r"\b(?:sk-|sk_(?:live|test)_|rk_(?:live|test)_|xox[bpars]-|glpat-|AIza|"
    r"(?:gh[pousr]|github_pat)_|(?:AKIA|ASIA)[0-9A-Z]{12,})|"
    r"(?:authorization|proxy-authorization|set-cookie|cookie|"
    r"x-(?:api-key|(?:auth|session|access|refresh)-?token)|"
    r"(?:api|client|access|auth|refresh|session|jwt|secret|db|redis)[-_]"
    r"(?:key|token|secret|pass(?:word|wd)?|pwd))\s*[:=]|"
    r"\bbearer\s+[A-Za-z0-9._~+/=-]{6,}|"
    r"[?&](?:token|api[-_]?key|access[-_]?token|secret|password|sig(?:nature)?|key)=|"
    r"://[^/\s:@]+:[^/\s@]+@|"
    r"\b[A-Z0-9_]*(?:API_?KEY|TOKEN|SECRET|PASS(?:WORD|WD)?|CREDENTIAL|PWD)\b[^=\n]{0,36}[=:])"
)


def get_host_capability(client: str) -> HostCapability:
    cid = client.strip().lower()
    if cid not in HOST_CAPABILITIES:
        raise ValueError(f"Unsupported client {client!r}")
    return HOST_CAPABILITIES[cid]


def _split_shell_segments(command: str) -> list[str]:
    """Split a shell command on unquoted control operators (`&&`, `||`, `;`, `|`, `&`, newline)."""
    segs: list[str] = []
    buf: list[str] = []
    in_s = False
    in_d = False
    esc = False
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if esc:
            buf.append(ch)
            esc = False
            i += 1
            continue
        if ch == "\\" and not in_s:
            buf.append(ch)
            esc = True
            i += 1
            continue
        if ch == "'" and not in_d:
            in_s = not in_s
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_s:
            in_d = not in_d
            buf.append(ch)
            i += 1
            continue
        if not in_s and not in_d:
            if ch in (";", "\n"):
                seg = "".join(buf).strip()
                if seg:
                    segs.append(seg)
                buf.clear()
                i += 1
                continue
            if ch in ("&", "|"):
                seg = "".join(buf).strip()
                if seg:
                    segs.append(seg)
                buf.clear()
                if i + 1 < n and command[i + 1] == ch:
                    i += 2
                else:
                    i += 1
                continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        segs.append(tail)
    return segs


def _strip_leading_wrappers(toks: list[str]) -> list[str]:
    idx = 0
    while idx < len(toks):
        t = toks[idx]
        low = Path(t).name.lower()
        if "=" in t and not t.startswith("-") and t.split("=", 1)[0].isidentifier():
            idx += 1
            continue
        if low in _SHELL_WRAPPER_CMDS:
            idx += 1
            while idx < len(toks) and toks[idx].startswith("-"):
                idx += 1
            continue
        if low == "timeout":
            idx += 1
            while idx < len(toks) and toks[idx].startswith("-"):
                idx += 1
            if idx < len(toks):
                idx += 1  # duration argument
            continue
        break
    return toks[idx:]


def _parse_cmd_tokens(command: str) -> list[str]:
    s = command.strip()
    if not s:
        return []
    segs = _split_shell_segments(s)
    for seg in segs:
        try:
            toks = shlex.split(seg)
        except ValueError:
            toks = seg.split()
        core = _strip_leading_wrappers(toks)
        if not core:
            continue
        if Path(core[0]).name.lower() in _SHELL_NAV_CMDS:
            continue
        return core
    try:
        toks = shlex.split(s)
    except ValueError:
        toks = s.split()
    return _strip_leading_wrappers(toks)


def _is_high_confidence_noisy_output(output_text: str) -> bool:
    """Return True only when unknown-command output positively looks like noisy logs/tests."""
    if not output_text:
        return False
    lines = [ln for ln in output_text.splitlines() if ln.strip()]
    if len(lines) < 6:
        return False
    sample = "\n".join(lines[:160])
    if _UNIFIED_DIFF_HDR_RE.search(sample):
        return False
    noisy_hits = len(_NOISY_TEST_OR_DIAG_RE.findall(sample))
    code_hits = len(_CODE_OR_DIFF_LINE_RE.findall(sample))
    # Preserve unified diffs, source dumps, and grep hits unless test/compiler signals dominate.
    if code_hits >= max(4, int(len(lines[:160]) * 0.25)) and noisy_hits < 3:
        return False
    if noisy_hits >= 3:
        return True
    if len(lines) >= 20:
        norm_templates = {
            re.sub(r"\d+", "<N>", ln.strip())[:80] for ln in lines[:200]
        }
        if len(norm_templates) / min(len(lines), 200) < 0.50:
            return True
    return False


@dataclass(frozen=True)
class EligibilityDecision:
    eligible: bool
    reason: str
    argv: tuple[str, ...] = ()
    command_confidence: Literal["positive", "uncertain", "preserve"] = "uncertain"
    obs_kind: Literal["terminal", "search_tool", "shell_search", "runtime_crash", "preserve"] = (
        "terminal"
    )


def _split_shell_pipelines(command: str) -> list[list[str]]:
    """Split shell command into control groups (`;`/`&&`/`||`/nl), each split on `|`."""
    groups: list[list[str]] = []
    cur_pipe: list[str] = []
    buf: list[str] = []
    in_s = False
    in_d = False
    esc = False
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if esc:
            buf.append(ch)
            esc = False
            i += 1
            continue
        if ch == "\\" and not in_s:
            buf.append(ch)
            esc = True
            i += 1
            continue
        if ch == "'" and not in_d:
            in_s = not in_s
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_s:
            in_d = not in_d
            buf.append(ch)
            i += 1
            continue
        if not in_s and not in_d:
            if ch in (";", "\n") or (ch in ("&", "|") and i + 1 < n and command[i + 1] == ch):
                seg = "".join(buf).strip()
                if seg:
                    cur_pipe.append(seg)
                if cur_pipe:
                    groups.append(cur_pipe)
                    cur_pipe = []
                buf.clear()
                i += 2 if ch in ("&", "|") else 1
                continue
            if ch == "|":
                seg = "".join(buf).strip()
                if seg:
                    cur_pipe.append(seg)
                buf.clear()
                i += 1
                continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        cur_pipe.append(tail)
    if cur_pipe:
        groups.append(cur_pipe)
    return groups


def _has_unsafe_search_flags(core: list[str]) -> bool:
    for tok in core[1:]:
        if tok in _UNSAFE_SEARCH_FLAGS:
            return True
        if tok.startswith(_UNSAFE_SEARCH_FLAG_PREFIXES):
            return True
        # Short-flag clusters like `-rn` are fine, but `-rl`, `-rc`, `-rv`, `-r0` are unsafe.
        if (
            tok.startswith("-")
            and not tok.startswith("--")
            and len(tok) > 2
            and any(ch in tok[1:] for ch in ("c", "l", "L", "v", "0"))
        ):
            return True
    return False


_STRUCTURED_SEARCH_LINE_RE = re.compile(
    r"(?m)^(?:[^\s:][^:\n]{0,240}:\d+(?::\d+)?:|\s+Line\s+\d+:)"
)


def _looks_like_structured_search_output(output_bytes: bytes) -> bool:
    """Confirm output actually has structured `path:line:` search hits (P.2.5)."""
    sample = output_bytes[:16_384].decode("utf-8", errors="ignore")
    return len(_STRUCTURED_SEARCH_LINE_RE.findall(sample)) >= 8


def _is_git_grep_cmd(core: list[str]) -> bool:
    if not core or Path(core[0]).name.lower() != "git":
        return False
    g_idx = 1
    while g_idx < len(core) and core[g_idx].startswith("-"):
        flag = core[g_idx]
        g_idx += 2 if flag in ("-C", "-c", "--git-dir", "--work-tree") else 1
    return g_idx < len(core) and core[g_idx].lower() == "grep"


def _classify_safe_shell_search(command: str) -> tuple[bool, tuple[str, ...]]:
    """Return `(True, argv)` only when every non-nav pipe is a safe search (+ opt head/tail)."""
    groups = _split_shell_pipelines(command)
    saw_search = False
    first_argv: tuple[str, ...] = ()
    for pipe in groups:
        stage_idx = 0
        pipe_started_with_search = False
        for seg in pipe:
            try:
                raw_toks = shlex.split(seg)
            except ValueError:
                raw_toks = seg.split()
            if not raw_toks:
                continue
            first_low = raw_toks[0].lower()
            if first_low in _SHELL_LOOP_KW or first_low in ("do", "done", "then"):
                return False, ()
            core = _strip_leading_wrappers(raw_toks)
            if not core:
                continue
            exe = Path(core[0]).name.lower()
            if exe in _SHELL_NAV_CMDS:
                continue
            is_search_exe = exe in _SHELL_SEARCH_CMDS or _is_git_grep_cmd(core)
            if stage_idx == 0:
                if not is_search_exe or _has_unsafe_search_flags(core):
                    return False, ()
                pipe_started_with_search = True
                saw_search = True
                if not first_argv:
                    first_argv = tuple(core[:8])
            else:
                # Downstream stages after search may only be another search or head/tail.
                if is_search_exe:
                    if _has_unsafe_search_flags(core):
                        return False, ()
                elif exe in _SEARCH_PIPE_LIMITERS and pipe_started_with_search:
                    pass
                else:
                    return False, ()
            stage_idx += 1
    return saw_search, first_argv


def classify_tool_eligibility(
    *,
    tool_name: str,
    command: str = "",
    output_bytes: bytes = b"",
    exit_code: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> EligibilityDecision:
    """Classify whether a host tool result is eligible for post-execution compaction.

    Conservatively preserves source-inspection commands (`cat`, `sed`, `awk`, `head`, `tail`,
    `git diff`, `git show`, `ls`, `jq`, loops, non-crashing inline scripts) and uncertain
    non-noisy output. Positively compacts oversized native grep/glob results, safe shell
    `rg`/`grep`/`git grep` floods (>3 KiB with confirmed `path:line:` structure), runtime
    crash/inline-sourcemap dumps, and noisy test/build/compiler/linter streams.
    """
    t_norm = tool_name.strip().lower()
    meta = metadata or {}
    if (
        meta.get("ontograph_compressed") is True
        or meta.get("rtk_compressed") is True
        or meta.get("context_mode_compressed") is True
    ):
        return EligibilityDecision(
            False, "already_compressed_metadata", command_confidence="preserve", obs_kind="preserve"
        )

    if t_norm in _SEARCH_TOOLS:
        if not output_bytes:
            return EligibilityDecision(
                False, "empty_output", command_confidence="preserve", obs_kind="preserve"
            )
        if _is_binary(output_bytes):
            return EligibilityDecision(
                False, "binary_output", command_confidence="preserve", obs_kind="preserve"
            )
        too_big = (
            len(output_bytes) > SEARCH_COMPACT_MIN_BYTES
            or output_bytes.count(b"\n") > SEARCH_COMPACT_MIN_LINES
        )
        if too_big:
            return EligibilityDecision(
                True,
                "native_search_flood",
                (t_norm,),
                command_confidence="positive",
                obs_kind="search_tool",
            )
        return EligibilityDecision(
            False,
            "small_search_preserved",
            (t_norm,),
            command_confidence="preserve",
            obs_kind="preserve",
        )

    if t_norm.startswith(("mcp__", "ontograph")) or t_norm not in _TERMINAL_TOOLS:
        return EligibilityDecision(
            False, "non_terminal_tool", command_confidence="preserve", obs_kind="preserve"
        )

    if not output_bytes:
        return EligibilityDecision(
            False, "empty_output", command_confidence="preserve", obs_kind="preserve"
        )
    if _is_binary(output_bytes):
        return EligibilityDecision(
            False, "binary_output", command_confidence="preserve", obs_kind="preserve"
        )

    if "ONTOGRAPH_RAW=1" in command:
        return EligibilityDecision(
            False, "explicit_raw_env", tuple(_parse_cmd_tokens(command)[:6]), "preserve", "preserve"
        )

    # Check safe shell search flood (command semantics AND confirmed `path:line:` structure).
    is_safe_search, search_argv = _classify_safe_shell_search(command)
    if is_safe_search:
        if len(output_bytes) > SEARCH_COMPACT_MIN_BYTES and _looks_like_structured_search_output(
            output_bytes
        ):
            return EligibilityDecision(
                True, "shell_search_flood", search_argv, "positive", obs_kind="shell_search"
            )
        return EligibilityDecision(
            False, "small_search_preserved", search_argv, "preserve", obs_kind="preserve"
        )

    segs = _split_shell_segments(command)
    first_non_nav_argv: tuple[str, ...] = ()
    saw_positive_runner = False
    saw_inline_script = False
    for seg in segs:
        try:
            raw_toks = shlex.split(seg)
        except ValueError:
            raw_toks = seg.split()
        if not raw_toks:
            continue
        if raw_toks[0].lower() in _SHELL_LOOP_KW or raw_toks[0].lower() in ("do", "done", "then"):
            return EligibilityDecision(
                False, "shell_loop_preserved", tuple(raw_toks[:6]), "preserve", "preserve"
            )
        core = _strip_leading_wrappers(raw_toks)
        if not core:
            continue
        exe = Path(core[0]).name.lower()
        sub = core[1].lower() if len(core) > 1 else ""
        if exe in _SHELL_NAV_CMDS:
            continue
        if not first_non_nav_argv:
            first_non_nav_argv = tuple(core[:8])
        if exe in ("ontograph", "ontograph-mcp") and sub in ("run", "recover", "compress"):
            return EligibilityDecision(
                False, "already_wrapped_ontograph", tuple(core[:6]), "preserve", "preserve"
            )
        if exe in _WRAPPED_CMDS:
            return EligibilityDecision(
                False, "already_wrapped_external", tuple(core[:6]), "preserve", "preserve"
            )
        if exe in _INTERACTIVE_CMDS:
            return EligibilityDecision(
                False, "interactive_command", tuple(core[:6]), "preserve", "preserve"
            )
        if exe in _SOURCE_INSPECTION_CMDS:
            reason = (
                "exact_stream_command" if exe in _EXACT_RAW_CMDS else "source_inspection_command"
            )
            return EligibilityDecision(False, reason, tuple(core[:6]), "preserve", "preserve")
        tok_set = {t.lower() for t in core}
        if tok_set & _MACHINE_FLAGS:
            return EligibilityDecision(
                False, "machine_readable_flag", tuple(core[:6]), "preserve", "preserve"
            )
        if exe == "git":
            # Skip flags like `-C dir` before git subcommand.
            g_idx = 1
            while g_idx < len(core) and core[g_idx].startswith("-"):
                flag = core[g_idx]
                g_idx += 2 if flag in ("-C", "-c", "--git-dir", "--work-tree") else 1
            g_sub = core[g_idx].lower() if g_idx < len(core) else ""
            if g_sub == "format-patch" or (
                g_sub == "diff" and ({"-p", "--patch", "--binary"} & tok_set)
            ):
                return EligibilityDecision(
                    False, "apply_ready_patch", tuple(core[:6]), "preserve", "preserve"
                )
            if g_sub in _GIT_INSPECTION_SUBCMDS:
                return EligibilityDecision(
                    False, "source_inspection_command", tuple(core[:6]), "preserve", "preserve"
                )
        if exe in _INLINE_SCRIPT_RUNNERS:
            if "-m" in core:
                m_idx = core.index("-m")
                mod_name = core[m_idx + 1].lower() if m_idx + 1 < len(core) else ""
                if mod_name in _POSITIVE_PY_MODULES:
                    saw_positive_runner = True
                    continue
            if any(flag in core for flag in ("-c", "-e", "--eval", "-p", "--print")):
                saw_inline_script = True
        if exe in _POSITIVE_NOISY_CMDS or (
            exe in _POSITIVE_SUBCMD_RUNNERS and sub in _POSITIVE_SUBCMD_RUNNERS[exe]
        ):
            saw_positive_runner = True

    out_txt_probe = output_bytes.decode("utf-8", errors="replace")
    if has_runtime_crash_noise(out_txt_probe, exit_code=exit_code):
        return EligibilityDecision(
            True, "runtime_crash_noise", first_non_nav_argv, "positive", obs_kind="runtime_crash"
        )

    if saw_inline_script:
        return EligibilityDecision(
            False, "inline_script_preserved", first_non_nav_argv, "preserve", "preserve"
        )

    if saw_positive_runner:
        return EligibilityDecision(
            True, "positive_noisy_command", first_non_nav_argv, "positive", obs_kind="terminal"
        )

    return EligibilityDecision(
        True, "eligible_terminal_output", first_non_nav_argv, "uncertain", obs_kind="terminal"
    )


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
    cwd: str | None = None,
    pattern: str = "",
    session_id: str = "",
    metadata: dict[str, Any] | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> dict[str, Any]:
    """Process one host tool result through unified Phase G/P.2 compaction + H.3 security."""
    t0 = time.perf_counter()
    raw_bytes = output_text.encode("utf-8", errors="replace")
    raw_len = len(raw_bytes)
    dec = classify_tool_eligibility(
        tool_name=tool_name,
        command=command,
        output_bytes=raw_bytes,
        exit_code=exit_code,
        metadata=metadata,
    )
    if not dec.eligible:
        # Preserve source-inspection / skipped command outputs verbatim, while redacting secrets.
        if (
            dec.reason
            in (
                "source_inspection_command",
                "exact_stream_command",
                "shell_loop_preserved",
                "inline_script_preserved",
                "small_search_preserved",
            )
            and _SECRET_HINT_RE.search(output_text)
        ):
            red = ProductionRedactor()
            lines = output_text.splitlines(keepends=True)
            red_out = "".join(red.redact_line(ln) for ln in lines)
            if red.redaction_count > 0 and red_out != output_text:
                out_b = len(red_out.encode("utf-8", "replace"))
                return {
                    "ok": True,
                    "client": client,
                    "modified": True,
                    "bypassed": True,
                    "reason": f"{dec.reason}_redacted",
                    "redacted": True,
                    "redacted_count": red.redaction_count,
                    "byte_identical": False,
                    "raw_bytes": raw_len,
                    "output_bytes": out_b,
                    "reduction_pct": round((1.0 - out_b / max(1, raw_len)) * 100.0, 2),
                    "output": red_out,
                    "recovery_handle": None,
                    "recovery_status": "not_needed",
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }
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
            "recovery_status": "not_needed",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    eff_cap = max(256, min(9_800, int(max_bytes)))
    cdir, ws_id, safe_ws = _resolve_safe_cache_dir(workspace_dir)
    eff_cwd = str(cwd or safe_ws)
    safe_sid = session_id if re.fullmatch(r"[A-Za-z0-9_.:-]{4,128}", session_id or "") else ""

    # Unified Phase P.2 search-flood compaction (native grep/glob & safe shell rg/grep >3 KiB).
    if dec.obs_kind in ("search_tool", "shell_search"):
        search_cap = min(eff_cap, SEARCH_DEFAULT_MAX_BYTES)
        pre_s, rec_body = compact_search_output(
            output_text,
            tool_name=tool_name,
            command=command,
            pattern=pattern,
            workspace_root=safe_ws,
            exit_code=exit_code,
            max_bytes=search_cap,
            recovery_handle=None,
            recovery_status="unavailable",
        )
        if pre_s.bypassed:
            return {
                "ok": True,
                "client": client,
                "modified": False,
                "bypassed": True,
                "reason": "unstructured_search_preserved",
                "redacted": pre_s.redacted_count > 0,
                "redacted_count": pre_s.redacted_count,
                "byte_identical": True,
                "raw_bytes": raw_len,
                "output_bytes": raw_len,
                "reduction_pct": 0.0,
                "recovery_handle": None,
                "recovery_status": "not_needed",
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        rec_h_s: str | None = None
        rec_status = "unavailable"
        if cdir is not None and ws_id is not None and pre_s.omitted_bytes > 0:
            import secrets as _sec

            cand_h = f"trun_{_sec.token_urlsafe(16)}"
            rec_hint = f"{cand_h} --session {safe_sid}" if safe_sid else cand_h
            rec_status = "partial" if pre_s.truncated_storage else "full"
            final_s, _ = compact_search_output(
                output_text,
                tool_name=tool_name,
                command=command,
                pattern=pattern,
                workspace_root=safe_ws,
                exit_code=exit_code,
                max_bytes=search_cap,
                recovery_handle=rec_hint,
                recovery_status=rec_status,
            )
            try:
                rec_h_s = TerminalRecoveryStore(cdir).save(
                    workspace_id=ws_id,
                    argv=dec.argv or (tool_name,),
                    cwd=eff_cwd,
                    exit_code=int(exit_code or 0),
                    fmt=final_s.fmt,
                    raw_bytes=final_s.raw_bytes,
                    compressed_bytes=final_s.compressed_bytes,
                    redacted_count=final_s.redacted_count,
                    omitted_bytes=final_s.omitted_bytes,
                    redacted_body=rec_body,
                    groups=[],
                    truncated_storage=final_s.truncated_storage,
                    session_id=safe_sid,
                    handle=cand_h,
                )
            except Exception:
                # P.2.8: If authorized recovery store fails, preserve original output safely.
                return {
                    "ok": True,
                    "client": client,
                    "modified": False,
                    "bypassed": True,
                    "reason": "recovery_storage_failed_preserved",
                    "redacted": False,
                    "redacted_count": 0,
                    "byte_identical": True,
                    "raw_bytes": raw_len,
                    "output_bytes": raw_len,
                    "reduction_pct": 0.0,
                    "recovery_handle": None,
                    "recovery_status": "unavailable",
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }
        else:
            final_s = pre_s

        out_md_s = final_s.markdown
        out_len_s = len(out_md_s.encode("utf-8", "replace"))
        if cdir is not None and ws_id is not None:
            with contextlib.suppress(Exception):
                from ontograph.intelligence.session_ledger import (
                    SharedSessionLedger,
                    resolve_session_identity,
                )

                s_id = resolve_session_identity(
                    workspace_id=ws_id,
                    host_app=client,
                    host_session_id=safe_sid,
                    trusted_source=_is_trusted_host_session(client, safe_sid),
                )
                SharedSessionLedger(cdir).record_metrics(
                    s_id,
                    retrieved_bytes=raw_len,
                    serialized_bytes=out_len_s,
                    model_visible_bytes=out_len_s,
                    compression_in_bytes=raw_len,
                    compression_out_bytes=out_len_s,
                    hook_calls=1,
                )
            with contextlib.suppress(Exception):
                from ontograph.mcp.observability import append_local_obs_event

                append_local_obs_event(
                    "hook.search",
                    client=client,
                    tool=tool_name,
                    obs_kind=dec.obs_kind,
                    raw_bytes=raw_len,
                    out_bytes=out_len_s,
                    modified=True,
                )
            with contextlib.suppress(Exception):
                from ontograph.mcp.roi import WorkspaceROILedger

                WorkspaceROILedger(cdir).record(
                    bytes_delivered=out_len_s,
                    original_output_bytes=raw_len,
                    bytes_removed=max(0, raw_len - out_len_s),
                    terminal_bytes_compressed=raw_len,
                    log_bytes_distilled=raw_len,
                )

        return {
            "ok": True,
            "client": client,
            "modified": True,
            "bypassed": False,
            "reason": dec.reason,
            "fmt": final_s.fmt,
            "exit_code": exit_code,
            "redacted": final_s.redacted_count > 0,
            "redacted_count": final_s.redacted_count,
            "byte_identical": False,
            "raw_bytes": raw_len,
            "output_bytes": out_len_s,
            "omitted_bytes": max(0, raw_len - out_len_s),
            "omitted_groups": final_s.omitted_groups,
            "reduction_pct": round((1.0 - out_len_s / max(1, raw_len)) * 100.0, 2),
            "recovery_handle": rec_h_s,
            "recovery_status": rec_status,
            "output": out_md_s,
            "metadata": final_s.metadata,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    # Unified Phase P.2 runtime crash / inline-sourcemap sanitizer.
    if dec.obs_kind == "runtime_crash":
        crash_cap = min(eff_cap, 2_048)
        pre_c, rec_body_c = sanitize_runtime_diagnostic(
            output_text,
            command=command,
            workspace_root=safe_ws,
            exit_code=exit_code,
            max_bytes=crash_cap,
            recovery_handle=None,
            recovery_status="unavailable",
        )
        rec_h_c: str | None = None
        rec_status_c = "unavailable"
        if cdir is not None and ws_id is not None and pre_c.omitted_bytes > 0:
            import secrets as _sec

            cand_h = f"trun_{_sec.token_urlsafe(16)}"
            rec_hint = f"{cand_h} --session {safe_sid}" if safe_sid else cand_h
            rec_status_c = "partial" if pre_c.truncated_storage else "full"
            final_c, _ = sanitize_runtime_diagnostic(
                output_text,
                command=command,
                workspace_root=safe_ws,
                exit_code=exit_code,
                max_bytes=crash_cap,
                recovery_handle=rec_hint,
                recovery_status=rec_status_c,
            )
            try:
                rec_h_c = TerminalRecoveryStore(cdir).save(
                    workspace_id=ws_id,
                    argv=dec.argv or (tool_name,),
                    cwd=eff_cwd,
                    exit_code=int(exit_code or 0),
                    fmt=final_c.fmt,
                    raw_bytes=final_c.raw_bytes,
                    compressed_bytes=final_c.compressed_bytes,
                    redacted_count=final_c.redacted_count,
                    omitted_bytes=final_c.omitted_bytes,
                    redacted_body=rec_body_c,
                    groups=[],
                    truncated_storage=final_c.truncated_storage,
                    session_id=safe_sid,
                    handle=cand_h,
                )
            except Exception:
                return {
                    "ok": True,
                    "client": client,
                    "modified": False,
                    "bypassed": True,
                    "reason": "recovery_storage_failed_preserved",
                    "redacted": False,
                    "redacted_count": 0,
                    "byte_identical": True,
                    "raw_bytes": raw_len,
                    "output_bytes": raw_len,
                    "reduction_pct": 0.0,
                    "recovery_handle": None,
                    "recovery_status": "unavailable",
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }
        else:
            final_c = pre_c

        out_md_c = final_c.markdown
        out_len_c = len(out_md_c.encode("utf-8", "replace"))
        if cdir is not None and ws_id is not None:
            with contextlib.suppress(Exception):
                from ontograph.mcp.observability import append_local_obs_event

                append_local_obs_event(
                    "hook.runtime_diagnostic",
                    client=client,
                    tool=tool_name,
                    raw_bytes=raw_len,
                    out_bytes=out_len_c,
                    modified=True,
                )
            with contextlib.suppress(Exception):
                from ontograph.mcp.roi import WorkspaceROILedger

                WorkspaceROILedger(cdir).record(
                    bytes_delivered=out_len_c,
                    original_output_bytes=raw_len,
                    bytes_removed=max(0, raw_len - out_len_c),
                    terminal_bytes_compressed=raw_len,
                    log_bytes_distilled=raw_len,
                )
        return {
            "ok": True,
            "client": client,
            "modified": True,
            "bypassed": False,
            "reason": "runtime_crash_sanitized",
            "fmt": final_c.fmt,
            "exit_code": exit_code,
            "redacted": final_c.redacted_count > 0,
            "redacted_count": final_c.redacted_count,
            "byte_identical": False,
            "raw_bytes": raw_len,
            "output_bytes": out_len_c,
            "omitted_bytes": max(0, raw_len - out_len_c),
            "omitted_groups": final_c.omitted_groups,
            "reduction_pct": round((1.0 - out_len_c / max(1, raw_len)) * 100.0, 2),
            "recovery_handle": rec_h_c,
            "recovery_status": rec_status_c,
            "output": out_md_c,
            "metadata": final_c.metadata,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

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

    # P15.2: For uncertain commands, compress ONLY high-confidence noisy output.
    if dec.command_confidence == "uncertain" and not _is_high_confidence_noisy_output(output_text):
        red = ProductionRedactor()
        lines = output_text.splitlines(keepends=True)
        red_out = "".join(red.redact_line(ln) for ln in lines)
        if red.redaction_count > 0 and red_out != output_text:
            out_b = len(red_out.encode("utf-8", "replace"))
            return {
                "ok": True,
                "client": client,
                "modified": True,
                "bypassed": True,
                "reason": "uncertain_output_redacted",
                "redacted": True,
                "redacted_count": red.redaction_count,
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
            "reason": "uncertain_or_source_output_preserved",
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
    body_b, grps, trunc_st = comp.build_recovery_payload()

    rec_h: str | None = None
    rec_status_t = "not_needed"
    rec_unavail_note = ""
    if not pre.binary_detected and pre.omitted_bytes > 0:
        if cdir is not None and ws_id is not None:
            import secrets as _sec

            cand_h = f"trun_{_sec.token_urlsafe(16)}"
            rec_hint = f"{cand_h} --session {safe_sid}" if safe_sid else cand_h
            final = comp.finish(exit_code=exit_code, recovery_handle=rec_hint)
            try:
                rec_h = TerminalRecoveryStore(cdir).save(
                    workspace_id=ws_id,
                    argv=dec.argv or (tool_name,),
                    cwd=eff_cwd,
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
                rec_status_t = "partial" if trunc_st else "full"
            except Exception:
                rec_h = None
                rec_status_t = "unavailable"
                final = pre
                rec_unavail_note = "\nNote: Recovery storage unavailable; omitted output not saved."
        else:
            final = pre
            rec_status_t = "unavailable"
            rec_unavail_note = "\nNote: Recovery unavailable (no authorized workspace cache)."
    else:
        final = pre

    out_md = final.markdown
    delta_info: dict[str, Any] = {}
    if cdir is not None and ws_id is not None and not final.binary_detected:
        with contextlib.suppress(Exception):
            from ontograph.intelligence.session_ledger import (
                SharedSessionLedger,
                resolve_session_identity,
            )

            s_ident = resolve_session_identity(
                workspace_id=ws_id,
                host_app=client,
                host_session_id=safe_sid,
                trusted_source=_is_trusted_host_session(client, safe_sid),
            )
            ledger = SharedSessionLedger(cdir)
            if s_ident.can_share_cross_surface:
                delta_info = ledger.record_and_diff_terminal_run(
                    s_ident,
                    argv=dec.argv or (tool_name,),
                    cwd=eff_cwd,
                    exit_code=int(exit_code or 0),
                    fmt=final.fmt,
                    groups=grps,
                    summary_line=comp.first_summary_line(),
                    recovery_handle=rec_h,
                )
                d_md = str(delta_info.get("delta_markdown") or "")
                if d_md:
                    rec_idx = out_md.rfind("\nRecovery: `ontograph recover ")
                    if rec_idx >= 0:
                        head_p, foot_p = out_md[:rec_idx], out_md[rec_idx:]
                        cap_body = max(128, eff_cap - len(foot_p.encode("utf-8", "replace")) - 4)
                        out_md = _clamp_utf8_md(
                            _clamp_utf8_md(head_p + "\n" + d_md, cap_body) + foot_p, eff_cap
                        )
                    else:
                        out_md = _clamp_utf8_md(out_md + "\n" + d_md, eff_cap)

    if rec_unavail_note:
        out_md = _clamp_utf8_md(out_md + rec_unavail_note, eff_cap)

    out_len = len(out_md.encode("utf-8", "replace"))
    if cdir is not None and ws_id is not None:
        with contextlib.suppress(Exception):
            from ontograph.intelligence.session_ledger import (
                SharedSessionLedger,
                resolve_session_identity,
            )

            m_ident = resolve_session_identity(
                workspace_id=ws_id,
                host_app=client,
                host_session_id=safe_sid,
                trusted_source=_is_trusted_host_session(client, safe_sid),
            )
            SharedSessionLedger(cdir).record_metrics(
                m_ident,
                retrieved_bytes=raw_len,
                serialized_bytes=out_len,
                model_visible_bytes=out_len,
                compression_in_bytes=raw_len,
                compression_out_bytes=out_len,
                command_executions=1,
                native_terminal_calls=1,
                hook_calls=1,
            )
        with contextlib.suppress(Exception):
            from ontograph.mcp.observability import append_local_obs_event

            append_local_obs_event(
                "hook.terminal",
                client=client,
                tool=tool_name,
                raw_bytes=raw_len,
                out_bytes=out_len,
                modified=True,
            )
        with contextlib.suppress(Exception):
            from ontograph.mcp.roi import WorkspaceROILedger

            WorkspaceROILedger(cdir).record(
                bytes_delivered=out_len,
                original_output_bytes=raw_len,
                bytes_removed=max(0, raw_len - out_len),
                terminal_bytes_compressed=raw_len,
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
        "recovery_status": rec_status_t,
        "session_delta": delta_info if delta_info.get("has_previous") else None,
        "output": out_md,
        "metadata": final.metadata,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


_TRUSTED_SESSION_CLIENTS: frozenset[str] = frozenset({"opencode", "claude-code", "devin"})


def _is_trusted_host_session(client: str, sid: str, payload: dict[str, Any] | None = None) -> bool:
    if not sid or client not in _TRUSTED_SESSION_CLIENTS:
        return False
    return not (isinstance(payload, dict) and bool(payload.get("untrusted_session")))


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


def _handle_session_event(client: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Process Phase I cross-surface session events (`mcp_observe`, `native_read`, etc.)."""
    from ontograph.intelligence.session_ledger import (
        SharedSessionLedger,
        current_git_head,
        extract_verified_mcp_spans,
        plan_observation_masking,
        resolve_session_identity,
    )

    ev = str(payload.get("event") or "").strip().lower()
    ws_raw = str(payload.get("workspace") or "") or None
    cdir, ws_id, safe_ws = _resolve_safe_cache_dir(ws_raw)
    if cdir is None or ws_id is None or not safe_ws:
        return {"ok": True, "modified": False, "reason": "workspace_unavailable"}
    ws_root = Path(safe_ws)
    raw_sid = str(payload.get("session_id") or "")
    ident = resolve_session_identity(
        workspace_id=ws_id,
        host_app=client,
        host_session_id=raw_sid,
        trusted_source=_is_trusted_host_session(client, raw_sid, payload),
    )
    ledger = SharedSessionLedger(cdir)

    if ev == "compaction":
        if not ident.can_share_cross_surface:
            return {"ok": True, "modified": False, "reason": "untrusted_session"}
        new_ep = ledger.advance_epoch(ident, reason="compaction")
        return {"ok": True, "modified": False, "epoch": new_ep}

    if ev == "file_mutated":
        raw_p = str(payload.get("path") or "")
        try:
            p_obj = Path(raw_p)
            rel_p = (
                Path(os.path.realpath(p_obj)).relative_to(ws_root).as_posix()
                if p_obj.is_absolute()
                else raw_p.replace("\\", "/").lstrip("/")
            )
        except Exception:
            rel_p = ""
        n_inv = (
            ledger.invalidate_path(
                ws_id,
                rel_p,
                identity=ident if ident.can_share_cross_surface else None,
                mark_recently_edited=True,
            )
            if rel_p
            else 0
        )
        return {"ok": True, "modified": False, "invalidated": n_inv, "path": rel_p}

    if ev == "mcp_observe":
        if not ident.can_share_cross_surface:
            return {"ok": True, "modified": False, "recorded": 0, "paths": []}
        txt = str(payload.get("output") or "")
        call_id = str(payload.get("call_id") or "")
        is_indirect = bool(payload.get("indirect", False))
        obs_tool = str(payload.get("tool_name") or "")[:64]
        spans = extract_verified_mcp_spans(txt, ws_root)
        g_head = current_git_head(ws_root)
        rec_paths: list[str] = []
        for sp in spans:
            ledger.record_source_delivery(
                ident,
                rel_path=str(sp["rel_path"]),
                content_sha256=str(sp["sha256"]),
                snapshot_gen=0,
                line_start=int(sp["line_start"]),
                line_end=int(sp["line_end"]),
                lines=sp["lines"],
                repr_kind=sp["repr_kind"],
                complete=bool(sp["complete"]),
                redacted=bool(sp["redacted"]),
                delivery_state="serialized" if is_indirect else "delivered_to_host",
                surface="mcp",
                host_call_id=call_id,
                git_head=g_head,
            )
            if sp["complete"] and sp["rel_path"] not in rec_paths:
                rec_paths.append(str(sp["rel_path"]))
        raw_b = len(txt.encode("utf-8", "replace"))
        ledger.record_metrics(
            ident,
            retrieved_bytes=raw_b,
            serialized_bytes=raw_b,
            model_visible_bytes=raw_b,
            source_deliveries=len(rec_paths),
            direct_mcp_calls=0 if is_indirect else 1,
            indirect_mcp_calls=1 if is_indirect else 0,
            hook_calls=1,
        )
        with contextlib.suppress(Exception):
            from ontograph.mcp.observability import append_local_obs_event

            append_local_obs_event(
                "hook.mcp_observe",
                client=client,
                tool=obs_tool,
                indirect=is_indirect,
                bytes=raw_b,
                spans=len(spans),
            )
        return {
            "ok": True,
            "modified": False,
            "recorded": len(spans),
            "indirect": is_indirect,
            "paths": rec_paths,
        }

    if ev == "native_read":
        res = ledger.evaluate_native_read(
            ident,
            workspace_root=ws_root,
            rel_path=str(payload.get("path") or ""),
            line_start=int(payload.get("line_start") or 1),
            line_end=int(payload.get("line_end") or 1),
            returned_text=str(payload.get("content") or ""),
            explicit_full_read=bool(payload.get("explicit_full", False)),
            host_call_id=str(payload.get("call_id") or ""),
        )
        ledger.record_metrics(ident, native_read_calls=1, hook_calls=1)
        with contextlib.suppress(Exception):
            from ontograph.mcp.observability import append_local_obs_event

            append_local_obs_event(
                "hook.native_read",
                client=client,
                modified=bool(res.get("modified")),
                raw_bytes=int(res.get("raw_bytes", 0)),
            )
        if res.get("modified"):
            with contextlib.suppress(Exception):
                from ontograph.mcp.roi import WorkspaceROILedger

                saved_b = max(0, int(res.get("saved_bytes", 0)))
                out_b = len(str(res.get("output", "")).encode("utf-8", "replace"))
                WorkspaceROILedger(cdir).record(
                    bytes_delivered=out_b,
                    original_output_bytes=out_b + saved_b,
                    bytes_removed=saved_b,
                    source_spans_omitted=1,
                    duplicate_evidence_avoided=1,
                    dedup_hit=True,
                )
        return {"ok": True, **res}

    if ev == "context_sync":
        if not ident.can_share_cross_surface:
            return {"ok": True, "modified": False}
        retained_raw = payload.get("retained_call_ids")
        retained_list = [str(x) for x in retained_raw] if isinstance(retained_raw, list) else []
        exp_mask = bool(payload.get("experimental_masking", False))
        cache_aware = bool(payload.get("cache_aware_masking", False))
        obs_raw = payload.get("observations")
        ed_raw = payload.get("edited_paths")
        ed_paths = [str(x) for x in ed_raw] if isinstance(ed_raw, list) else []
        if cache_aware:
            mask_plan = plan_observation_masking(
                obs_raw if isinstance(obs_raw, list) else (),
                enabled=exp_mask,
                min_observations=int(payload.get("min_observations") or 6),
                keep_recent=int(payload.get("keep_recent") or 4),
                checkpoint_stride=int(payload.get("checkpoint_stride") or 4),
                min_obs_bytes=int(payload.get("min_obs_bytes") or 1_000),
                min_batch_bytes=int(payload.get("min_batch_bytes") or 6_000),
                require_recovery_for_shell=True,
                edited_paths=ed_paths,
                include_stale_reads=bool(payload.get("include_stale_reads", True)),
                include_stale_searches=bool(payload.get("include_stale_searches", True)),
            )
        else:
            mask_plan = plan_observation_masking(
                obs_raw if isinstance(obs_raw, list) else (),
                enabled=exp_mask,
                edited_paths=ed_paths,
            )
        # Finding E: Immediately drop visibility of any masked call IDs from the shared ledger.
        masked_set = set(mask_plan.get("masked_ids") or ())
        eff_retained = [cid for cid in retained_list if cid not in masked_set]
        vis_res = ledger.sync_visible_call_ids(ident, eff_retained)
        if mask_plan.get("saved_bytes", 0) > 0:
            ledger.record_metrics(
                ident, masking_saved_bytes=int(mask_plan["saved_bytes"])
            )
            with contextlib.suppress(Exception):
                from ontograph.mcp.observability import append_local_obs_event

                append_local_obs_event(
                    "hook.context_mask",
                    client=client,
                    masked_count=int(mask_plan.get("masked_count", 0)),
                    saved_bytes=int(mask_plan.get("saved_bytes", 0)),
                    checkpoint=int(mask_plan.get("checkpoint", 0)),
                )
        return {
            "ok": True,
            "modified": bool(mask_plan.get("replacements")),
            "visibility": vis_res,
            "masking": mask_plan,
        }

    return {"ok": True, "modified": False, "reason": "unknown_event"}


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
        ev = str(payload.get("event") or "").strip().lower()
        if ev in ("mcp_observe", "native_read", "file_mutated", "compaction", "context_sync"):
            return _handle_session_event("opencode", payload)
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
            cwd=str(payload.get("cwd") or "") or None,
            pattern=str(payload.get("pattern") or ""),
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
    fast_path: bool = False,
) -> str:
    """Render zero-dependency OpenCode v2.6+ ES module plugin calling the durable OntoGraph CLI.

    When `fast_path=True` or `ONTOGRAPH_V3_HOST_FAST_PATH=1`, enables the Section 9 in-process
    Node.js visibility fast path (zero Python subprocess overhead on reads/observations while
    preserving strict verified visibility, live SHA-256 freshness, fence-safe parsing, and
    fail-open semantics).
    """
    cmd_json = json.dumps(command)
    prefix_json = json.dumps(list(command_prefix_args))
    fast_default = "true" if fast_path else "false"
    secret_re_json = json.dumps(_SECRET_HINT_RE.pattern.removeprefix("(?i)"))
    src_cmds_json = json.dumps(sorted(_SOURCE_INSPECTION_CMDS | _INTERACTIVE_CMDS | _WRAPPED_CMDS))
    search_cmds_json = json.dumps(sorted(_SHELL_SEARCH_CMDS))
    unsafe_s_flags_json = json.dumps(sorted(_UNSAFE_SEARCH_FLAGS))
    git_skip_json = json.dumps(sorted(_GIT_INSPECTION_SUBCMDS))
    nav_cmds_json = json.dumps(sorted(_SHELL_NAV_CMDS))
    wrap_cmds_json = json.dumps(sorted(_SHELL_WRAPPER_CMDS))
    loop_kw_json = json.dumps(sorted(_SHELL_LOOP_KW))
    inline_run_json = json.dumps(sorted(_INLINE_SCRIPT_RUNNERS))
    return "\n".join(
        [
            ADAPTER_MANAGED_MARKER,
            "// Thin OpenCode v2 post-execution adapter delegating to OntoGraph Phase G/P.2/V3.",
            "// Preserves native execution, permissions, exit codes, and metadata (zero reruns).",
            'import { spawn } from "child_process";',
            'import crypto from "crypto";',
            'import fs from "fs";',
            'import path from "path";',
            "",
            f"const OG_CMD = {cmd_json};",
            f"const OG_PREFIX = {prefix_json};",
            f"const DEFAULT_FAST_PATH = {fast_default};",
            f"const MAX_BYTES = {int(max_bytes)};",
            f"const BYPASS_BYTES = {SMALL_OUTPUT_BYPASS_BYTES};",
            f"const SEARCH_MIN_BYTES = {SEARCH_COMPACT_MIN_BYTES};",
            f"const SEARCH_MIN_LINES = {SEARCH_COMPACT_MIN_LINES};",
            "const TIMEOUT_MS = 5000;",
            'const TERM_TOOLS = new Set(["shell", "bash"]);',
            'const SEARCH_TOOLS = new Set(["grep", "glob"]);',
            f"const SECRET_HINT_RE = new RegExp({secret_re_json}, 'i');",
            'const INLINE_SM_RE = /\\/\\/#\\s*sourceMappingURL=data:[^;\\s]+;base64,/i;',
            f"const PRESERVE_CMDS = new Set({src_cmds_json});",
            f"const SHELL_SEARCH_CMDS = new Set({search_cmds_json});",
            f"const UNSAFE_SEARCH_FLAGS = new Set({unsafe_s_flags_json});",
            f"const GIT_SKIP = new Set({git_skip_json});",
            f"const NAV_CMDS = new Set({nav_cmds_json});",
            f"const WRAP_CMDS = new Set({wrap_cmds_json});",
            f"const LOOP_KW = new Set({loop_kw_json});",
            f"const INLINE_RUN = new Set({inline_run_json});",
            "",
            "function splitShellPipelines(cmd) {",
            "  const groups = []; let pipe = [], buf = '', inS = false, inD = false, esc = false;",
            "  for (let i = 0; i < cmd.length; i++) {",
            "    const ch = cmd[i];",
            "    if (esc) { buf += ch; esc = false; continue; }",
            "    if (ch === '\\\\' && !inS) { buf += ch; esc = true; continue; }",
            "    if (ch === \"'\" && !inD) { inS = !inS; buf += ch; continue; }",
            "    if (ch === '\"' && !inS) { inD = !inD; buf += ch; continue; }",
            "    if (!inS && !inD) {",
            "      if (ch === ';' || ch === '\\n' || ((ch === '&' || ch === '|')",
            "          && cmd[i + 1] === ch)) {",
            "        const s = buf.trim(); if (s) pipe.push(s);",
            "        if (pipe.length) { groups.push(pipe); pipe = []; }",
            "        buf = ''; if (ch === '&' || ch === '|') i++; continue;",
            "      }",
            "      if (ch === '|') {",
            "        const s = buf.trim(); if (s) pipe.push(s); buf = ''; continue;",
            "      }",
            "    }",
            "    buf += ch;",
            "  }",
            "  const t = buf.trim(); if (t) pipe.push(t);",
            "  if (pipe.length) groups.push(pipe);",
            "  return groups;",
            "}",
            "",
            "function stripWrappers(toks) {",
            "  let idx = 0;",
            "  while (idx < toks.length) {",
            "    const t = toks[idx];",
            "    const bn = t.split('/').pop().toLowerCase();",
            "    if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(t)) { idx++; continue; }",
            "    if (WRAP_CMDS.has(bn)) {",
            "      idx++; while (idx < toks.length && toks[idx].startsWith('-')) idx++; continue;",
            "    }",
            '    if (bn === "timeout") {',
            "      idx++; while (idx < toks.length && toks[idx].startsWith('-')) idx++;",
            "      idx++; continue;",
            "    }",
            "    break;",
            "  }",
            "  return toks.slice(idx);",
            "}",
            "",
            "function isGitSub(core, target) {",
            '  if (!core.length || core[0].split("/").pop().toLowerCase() !== "git") return false;',
            "  let gi = 1;",
            "  while (gi < core.length && core[gi].startsWith('-')) {",
            '    gi += (core[gi] === "-C" || core[gi] === "-c") ? 2 : 1;',
            "  }",
            '  return (core[gi] || "").toLowerCase() === target;',
            "}",
            "",
            "function hasUnsafeSearchFlags(core) {",
            "  for (let i = 1; i < core.length; i++) {",
            "    const tok = core[i];",
            "    if (UNSAFE_SEARCH_FLAGS.has(tok)) return true;",
            '    if (tok.startsWith("-A") || tok.startsWith("-B") || tok.startsWith("-C")',
            '        || tok.startsWith("--context=") || tok.startsWith("--replace=")) return true;',
            '    if (tok.startsWith("-") && !tok.startsWith("--") && tok.length > 2',
            "        && /[clLv0]/.test(tok.slice(1))) return true;",
            "  }",
            "  return false;",
            "}",
            "",
            "function isSafeShellSearch(cmd) {",
            '  if (!cmd || cmd.includes("ONTOGRAPH_RAW=1")) return false;',
            "  let sawSearch = false;",
            "  for (const pipe of splitShellPipelines(cmd)) {",
            "    let stageIdx = 0, startedSearch = false;",
            "    for (const seg of pipe) {",
            "      const toks = seg.split(/\\s+/).filter(Boolean);",
            "      if (!toks.length) continue;",
            "      const fLow = toks[0].toLowerCase();",
            '      if (LOOP_KW.has(fLow) || fLow === "do" || fLow === "done") return false;',
            "      const core = stripWrappers(toks);",
            "      if (!core.length) continue;",
            "      const exe = core[0].split('/').pop().toLowerCase();",
            "      if (NAV_CMDS.has(exe)) continue;",
            '      const isS = SHELL_SEARCH_CMDS.has(exe) || isGitSub(core, "grep");',
            "      if (stageIdx === 0) {",
            "        if (!isS || hasUnsafeSearchFlags(core)) return false;",
            "        startedSearch = true; sawSearch = true;",
            "      } else {",
            "        if (isS) { if (hasUnsafeSearchFlags(core)) return false; }",
            '        else if ((exe === "head" || exe === "tail") && startedSearch) {}',
            "        else return false;",
            "      }",
            "      stageIdx++;",
            "    }",
            "  }",
            "  return sawSearch;",
            "}",
            "",
            "function classifyShellFast(cmd) {",
            '  if (!cmd) return "other";',
            '  if (cmd.includes("ONTOGRAPH_RAW=1")) return "preserve";',
            "  if (isSafeShellSearch(cmd)) return \"search\";",
            "  let hasInline = false;",
            "  for (const pipe of splitShellPipelines(cmd)) {",
            "    for (const seg of pipe) {",
            "      const toks = seg.split(/\\s+/).filter(Boolean);",
            "      if (!toks.length) continue;",
            "      const fLow = toks[0].toLowerCase();",
            '      if (LOOP_KW.has(fLow) || fLow === "do" || fLow === "done") return "preserve";',
            "      const core = stripWrappers(toks);",
            "      if (!core.length) continue;",
            "      const exe = core[0].split('/').pop().toLowerCase();",
            '      const sub = (core[1] || "").toLowerCase();',
            "      if (NAV_CMDS.has(exe)) continue;",
            '      if ((exe === "ontograph" || exe === "ontograph-mcp")',
            '          && (sub === "run" || sub === "recover" || sub === "compress")) {',
            '        return "preserve";',
            "      }",
            '      if (PRESERVE_CMDS.has(exe)) return "preserve";',
            '      if (exe === "git") {',
            "        let gi = 1;",
            "        while (gi < core.length && core[gi].startsWith('-')) {",
            '          gi += (core[gi] === "-C" || core[gi] === "-c") ? 2 : 1;',
            "        }",
            '        if (GIT_SKIP.has((core[gi] || "").toLowerCase())) return "preserve";',
            "      }",
            "      if (INLINE_RUN.has(exe)) {",
            '        if (!core.includes("-m")',
            '            && core.some((a) => a === "-c" || a === "-e" || a === "--eval")) {',
            "          hasInline = true;",
            "        }",
            "      }",
            "    }",
            "  }",
            '  return hasInline ? "inline" : "other";',
            "}",
            "",
            "function shouldPreserveCmd(cmd) {",
            "  const k = classifyShellFast(cmd);",
            '  return k === "preserve" || k === "inline" || k === "search";',
            "}",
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
            "function applyText(event, text, partIndices) {",
            "  const c = event.result.content;",
            "  if (Array.isArray(c) && partIndices.length > 0) {",
            "    const firstIdx = partIndices[0];",
            "    const dropSet = new Set(partIndices.slice(1));",
            "    event.result.content = c",
            "      .map((p, i) => (i === firstIdx ? { ...p, text } : p))",
            "      .filter((_p, i) => !dropSet.has(i));",
            '  } else if (typeof c === "string") {',
            "    event.result.content = text;",
            "  }",
            "  const o = event.result.output;",
            '  if (o && !Array.isArray(o) && typeof o === "object" && "output" in o) {',
            "    event.result.output = { ...o, output: text };",
            '  } else if (typeof o === "string") {',
            "    event.result.output = text;",
            "  }",
            "}",
            "",
            "export function createFastVisibilityLedger(wsDir) {",
            '  const UNTRUSTED_SID = new Set(["none", "null", "default", "anonymous", "anon",',
            '    "unknown", "global", "shared", "all", "root"]);',
            "  const SAFE_SID_RE = /^[A-Za-z0-9_.:-]{4,128}$/;",
            '  const NON_COMPLETE = new Set(["PARTIAL", "EXCERPT", "FOLDED", "COMPACTED",',
            '    "REDACTED", "STALE", "PROVISIONAL_UNINDEXED"]);',
            '  const COMPLETE_FLAGS = new Set(["COMPLETE", "COMPLETE FILE", "EDIT-READY"]);',
            '  const OMIT_MARKERS = ["... [docstring ", "... [comment ", "... [comments ",',
            '    "... [imports ", "... [omitted ", "... [truncated", "... doc L",',
            '    "... folded L", "[REDACTED"];',
            r"  const HDR_RE = /^#{1,3}\s+(?:(?:#\d+\s+)|(?:[^\s`]+\s+\([^)]*\)\s+))?"
            r"([^\s:\[\]`]+):L?(\d{1,7})-L?(\d{1,7})[^\n\[]*(?:\[([^\]]+)\])?[^\n]*$/;",
            "  let rootReal = '';",
            "  try { rootReal = wsDir ? fs.realpathSync(wsDir) : ''; }",
            "  catch (_e) { rootReal = ''; }",
            "  const sessions = new Map();",
            "  const validSid = (sid) => {",
            '    const s = String(sid || "").trim();',
            "    return Boolean(s && SAFE_SID_RE.test(s) && !UNTRUSTED_SID.has(s.toLowerCase()));",
            "  };",
            "  const canonRel = (rawPath) => {",
            "    if (!rootReal || !rawPath) return null;",
            "    try {",
            "      const full = path.isAbsolute(rawPath)",
            "        ? fs.realpathSync(rawPath)",
            "        : fs.realpathSync(path.resolve(rootReal, rawPath));",
            "      const rel = path.relative(rootReal, full);",
            '      if (!rel || rel.startsWith("..") || path.isAbsolute(rel)) return null;',
            '      return { rel: rel.split(path.sep).join("/"), full };',
            "    } catch (_e) { return null; }",
            "  };",
            "  const shaFile = (full) => {",
            "    try {",
            "      return crypto.createHash('sha256').update(fs.readFileSync(full)).digest('hex');",
            "    } catch (_e) { return ''; }",
            "  };",
            "  const getSess = (sid) => {",
            "    let st = sessions.get(sid);",
            "    if (!st) {",
            "      if (sessions.size >= 32) sessions.delete(sessions.keys().next().value);",
            "      st = { spans: new Map(), confirmedCalls: new Set() };",
            "      sessions.set(sid, st);",
            "    }",
            "    return st;",
            "  };",
            "  const parseCompleteSpans = (rawText) => {",
            '    if (typeof rawText !== "string" || !rawText) return [];',
            '    if (rawText.includes("... [truncated")) return [];',
            r"    const lines = rawText.split(/\r?\n/);",
            "    const out = [];",
            "    let inFence = false;",
            "    let fenceLen = 0;",
            "    let cur = null;",
            "    let curBody = [];",
            "    const flush = () => {",
            "      if (!cur) return;",
            r'      const body = curBody.join("\n");',
            "      if (body.trim() && !OMIT_MARKERS.some((m) => body.includes(m))) {",
            "        out.push(cur);",
            "      }",
            "      cur = null; curBody = [];",
            "    };",
            "    for (const ln of lines) {",
            r"      const fm = ln.match(/^(`{3,})/);",
            "      if (fm) {",
            "        const fl = fm[1].length;",
            "        if (!inFence) { inFence = true; fenceLen = fl; continue; }",
            r"        if (fl >= fenceLen && /^`+\s*$/.test(ln)) {",
            "          inFence = false; fenceLen = 0; flush(); continue;",
            "        }",
            "      }",
            "      if (inFence) { if (cur) curBody.push(ln); continue; }",
            "      const hm = ln.match(HDR_RE);",
            "      if (hm) {",
            "        cur = null; curBody = [];",
            "        const rel = hm[1];",
            "        const ls = parseInt(hm[2], 10);",
            "        const le = parseInt(hm[3], 10);",
            '        const flags = String(hm[4] || "").split(/[|,]/)'
            ".map((s) => s.trim().toUpperCase()).filter(Boolean);",
            "        const hasBad = flags.some((f) => NON_COMPLETE.has(f));",
            "        const hasOk = flags.some((f) => COMPLETE_FLAGS.has(f));",
            "        if (hasOk && !hasBad && ls >= 1 && le >= ls) {",
            "          cur = { path: rel, ls, le };",
            "        }",
            "      }",
            "    }",
            "    return out;",
            "  };",
            "  const coversRange = (intervals, ls, le) => {",
            "    if (!intervals.length) return false;",
            "    const sorted = [...intervals].sort((a, b) => a[0] - b[0] || a[1] - b[1]);",
            "    let reach = null;",
            "    for (const [a, b] of sorted) {",
            "      if (b < ls) continue;",
            "      if (reach === null) {",
            "        if (a > ls) return false;",
            "        reach = b;",
            "      } else {",
            "        if (a > reach + 1) return false;",
            "        if (b > reach) reach = b;",
            "      }",
            "      if (reach >= le) return true;",
            "    }",
            "    return reach !== null && reach >= le;",
            "  };",
            "  return {",
            "    observeMcp(sid, callId, rawText, indirect) {",
            "      if (indirect || !validSid(sid) || !callId) return [];",
            "      const st = getSess(sid);",
            "      const parsed = parseCompleteSpans(rawText);",
            "      const paths = [];",
            "      for (const sp of parsed) {",
            "        const cr = canonRel(sp.path);",
            "        if (!cr) continue;",
            "        const sha = shaFile(cr.full);",
            "        if (!sha) continue;",
            "        let list = st.spans.get(cr.rel);",
            "        if (!list) { list = []; st.spans.set(cr.rel, list); }",
            "        list.push({ ls: sp.ls, le: sp.le, sha, callId: String(callId) });",
            "        if (!paths.includes(cr.rel)) paths.push(cr.rel);",
            "      }",
            "      return paths;",
            "    },",
            "    confirmContext(sid, retainedCallIds) {",
            "      if (!validSid(sid)) return;",
            "      const st = getSess(sid);",
            "      st.confirmedCalls = new Set((retainedCallIds || []).map(String));",
            "    },",
            "    invalidateFile(sid, rawPath) {",
            "      if (!validSid(sid)) return;",
            "      const st = getSess(sid);",
            "      const cr = canonRel(rawPath);",
            "      if (cr) st.spans.delete(cr.rel);",
            "      else st.spans.delete(String(rawPath || ''));",
            "    },",
            "    compact(sid) {",
            "      if (!validSid(sid)) return;",
            "      sessions.delete(sid);",
            "    },",
            "    checkNativeRead(sid, rawPath, ls, le, content, explicitFull) {",
            "      if (!validSid(sid) || explicitFull) return { modified: false };",
            "      const st = sessions.get(sid);",
            "      if (!st || st.confirmedCalls.size === 0) return { modified: false };",
            "      const cr = canonRel(rawPath);",
            "      if (!cr) return { modified: false };",
            "      const recs = st.spans.get(cr.rel);",
            "      if (!recs || !recs.length) return { modified: false };",
            "      const liveSha = shaFile(cr.full);",
            "      if (!liveSha) return { modified: false };",
            "      const validIntervals = [];",
            "      for (const r of recs) {",
            "        if (r.sha === liveSha && st.confirmedCalls.has(r.callId)) {",
            "          validIntervals.push([r.ls, r.le]);",
            "        }",
            "      }",
            "      if (!coversRange(validIntervals, ls, le)) return { modified: false };",
            '      const rawBytes = Buffer.byteLength(String(content || ""), "utf8");',
            "      const lineCnt = Math.max(0, le - ls + 1);",
            "      const note = `[OntoGraph: ${cr.rel}:L${ls}-L${le} already verified in context `",
            "        + `(sha=${liveSha.slice(0, 8)}); reread suppressed]`;",
            '      const saved = rawBytes - Buffer.byteLength(note, "utf8");',
            "      if (lineCnt < 10 || saved < 256) return { modified: false };",
            "      return { modified: true, output: note, path: cr.rel };",
            "    },",
            "  };",
            "}",
            "",
            "export default {",
            '  id: "ontograph-terminal-adapter",',
            "  async setup(ctx) {",
            "    const loc = (ctx && ctx.location) || {};",
            '    const wsDir = loc.directory || (loc.project && loc.project.canonical) || "";',
            '    const FAST_PATH = DEFAULT_FAST_PATH',
            '      || process.env.ONTOGRAPH_V3_HOST_FAST_PATH === "1";',
            "    const fastLedger = FAST_PATH ? createFastVisibilityLedger(wsDir) : null;",
            '    const EXP_MASK = process.env.ONTOGRAPH_EXPERIMENTAL_MASKING === "1"',
            '      || process.env.ONTOGRAPH_OBSERVATION_MASKING === "1";',
            "    const sessions = new Map();",
            "    const getSt = (sid) => {",
            "      let st = sessions.get(sid);",
            "      if (!st) {",
            "        if (sessions.size >= 32) sessions.delete(sessions.keys().next().value);",
            "        st = { files: new Set(), edited: new Set(), failedCmds: new Set(),",
            "          trackedCalls: new Set(), confirmedCalls: new Set(),",
            "          pendingMcps: [], maskedMap: new Map(), lastMaskLen: 0 };",
            "        sessions.set(sid, st);",
            "      }",
            "      return st;",
            "    };",
            '    const EDIT_TOOLS = new Set(["edit", "write", "patch"]);',
            "    const extractText = (res) => {",
            "      const c = res && res.content;",
            "      const partIndices = [];",
            '      let raw = "";',
            "      if (Array.isArray(c)) {",
            "        const parts = [];",
            "        c.forEach((p, i) => {",
            '          if (p && p.type === "text" && typeof p.text === "string") {',
            "            partIndices.push(i); parts.push(p.text);",
            "          }",
            "        });",
            '        if (parts.length) raw = parts.join("\\n");',
            '      } else if (typeof c === "string") { raw = c; }',
            "      const o = res && res.output;",
            '      if (!raw && o && !Array.isArray(o) && typeof o === "object"',
            '          && typeof o.output === "string") {',
            "        raw = o.output;",
            "      }",
            "      return { raw, partIndices };",
            "    };",
            '    await ctx.tool.hook("execute.after", async (event) => {',
            '      if (!event || event.status !== "completed" || !event.result) return;',
            '      const tool = String(event.tool || "").toLowerCase();',
            '      const sid = String(event.sessionID || "");',
            '      const inp = (event.input && typeof event.input === "object")',
            "        ? event.input : {};",
            '      const m = (event.result.metadata && typeof event.result.metadata === "object")',
            "        ? event.result.metadata : {};",
            "      const st = sid ? getSt(sid) : null;",
            "      if (EDIT_TOOLS.has(tool)) {",
            '        const ep = String(inp.path || inp.filePath || "");',
            "        if (ep && st) {",
            "          st.edited.add(ep);",
            "          if (fastLedger) {",
            "            fastLedger.invalidateFile(sid, ep);",
            "          } else {",
            "            await runHook({",
            '              event: "file_mutated", path: ep, workspace: wsDir, session_id: sid,',
            "            });",
            "          }",
            "        }",
            "        return;",
            "      }",
            '      if (tool.startsWith("ontograph_") || tool.startsWith("mcp__ontograph__")) {',
            "        const { raw } = extractText(event.result);",
            "        if (!raw || !st) return;",
            "        if (event.codemode) {",
            "          st.pendingMcps.push({ raw, tool });",
            "          if (st.pendingMcps.length > 8) st.pendingMcps.shift();",
            "          return;",
            "        }",
            "        if (fastLedger) {",
            "          const obsPaths = fastLedger.observeMcp(",
            '            sid, String(event.id || ""), raw, false,',
            "          );",
            "          obsPaths.forEach((p) => st.files.add(p));",
            "          if (obsPaths.length > 0 && event.id) st.trackedCalls.add(String(event.id));",
            "          return;",
            "        }",
            "        const r = await runHook({",
            '          event: "mcp_observe", output: raw, call_id: String(event.id || ""),',
            "          indirect: false, tool_name: tool, workspace: wsDir, session_id: sid,",
            "        });",
            "        if (r && Array.isArray(r.paths)) {",
            "          r.paths.forEach((p) => st.files.add(p));",
            "          if (r.paths.length > 0 && event.id) st.trackedCalls.add(String(event.id));",
            "        }",
            "        return;",
            "      }",
            '      if (tool === "execute" && st && st.pendingMcps.length > 0) {',
            "        const queued = st.pendingMcps.splice(0, st.pendingMcps.length);",
            "        for (const item of queued) {",
            "          const r = await runHook({",
            '            event: "mcp_observe", output: item.raw, call_id: String(event.id || ""),',
            "            indirect: true, tool_name: item.tool, workspace: wsDir, session_id: sid,",
            "          });",
            "          if (r && Array.isArray(r.paths)) {",
            "            r.paths.forEach((p) => st.files.add(p));",
            "            if (r.paths.length > 0 && event.id) {",
            "              st.trackedCalls.add(String(event.id));",
            "            }",
            "          }",
            "        }",
            "        return;",
            "      }",
            '      if (tool === "read" && st && !m.ontograph_deduped) {',
            "        const o = event.result.output;",
            '        const fp = String(inp.path || inp.filePath || "");',
            '        if (!fp || !o || typeof o !== "object" || o.type !== "text") return;',
            '        if (typeof o.content !== "string") return;',
            "        const explicitFull = inp.offset === undefined && inp.limit === undefined;",
            '        const ls = typeof o.offset === "number" ? o.offset : 1;',
            "        const linesArr = o.content.split(/\\r?\\n/);",
            '        const le = (typeof o.next === "number" && o.next > ls)',
            "          ? o.next - 1 : (ls + Math.max(0, linesArr.length - 1));",
            '        const rBytes = Buffer.byteLength(o.content, "utf8");',
            "        const isTracked = Array.from(st.files).some(",
            '          (f) => fp === f || fp.endsWith("/" + f),',
            "        );",
            "        if (!isTracked && rBytes <= BYPASS_BYTES) return;",
            "        if (fastLedger) {",
            "          const fres = fastLedger.checkNativeRead(",
            "            sid, fp, ls, le, o.content, explicitFull,",
            "          );",
            '          if (fres && fres.modified && typeof fres.output === "string") {',
            "            const { partIndices } = extractText(event.result);",
            "            applyText(event, fres.output, partIndices);",
            "            event.result.output = { ...o, content: fres.output };",
            "            event.result.metadata = { ...m, ontograph_deduped: true };",
            "          }",
            "          return;",
            "        }",
            "        const res = await runHook({",
            '          event: "native_read", path: fp, line_start: ls, line_end: le,',
            "          content: o.content, explicit_full: explicitFull,",
            '          call_id: String(event.id || ""), workspace: wsDir, session_id: sid,',
            "        });",
            "        if (res && res.ok && res.path) {",
            "          st.files.add(res.path);",
            "          if (event.id) st.trackedCalls.add(String(event.id));",
            "        }",
            '        if (res && res.ok && res.modified && typeof res.output === "string") {',
            "          const { partIndices } = extractText(event.result);",
            "          applyText(event, res.output, partIndices);",
            "          event.result.output = { ...o, content: res.output };",
            "          event.result.metadata = { ...m, ontograph_deduped: true };",
            "        }",
            "        return;",
            "      }",
            "      if (SEARCH_TOOLS.has(tool)) {",
            "        if (m.ontograph_compressed || m.rtk_compressed",
            "            || m.context_mode_compressed) return;",
            "        const { raw, partIndices } = extractText(event.result);",
            "        if (!raw) return;",
            '        const rawBytes = Buffer.byteLength(raw, "utf8");',
            "        const hasSecret = SECRET_HINT_RE.test(raw);",
            '        const lineCnt = raw.split("\\n").length;',
            "        if (rawBytes <= SEARCH_MIN_BYTES && lineCnt <= SEARCH_MIN_LINES",
            "            && !hasSecret) return;",
            '        const pat = String(inp.pattern || inp.query || "");',
            "        const res = await runHook({",
            "          tool, command: pat, pattern: pat, output: raw,",
            "          workspace: wsDir, cwd: wsDir, session_id: sid,",
            "          metadata: m, max_bytes: MAX_BYTES,",
            "        });",
            "        if (res && res.ok === true && res.modified",
            '            && typeof res.output === "string") {',
            "          applyText(event, res.output, partIndices);",
            "          event.result.metadata = { ...m, ontograph_compressed: true };",
            "        }",
            "        return;",
            "      }",
            "      if (!TERM_TOOLS.has(tool)) return;",
            "      if (m.ontograph_compressed || m.rtk_compressed || m.context_mode_compressed) {",
            "        return;",
            "      }",
            '      const cmd = typeof inp.command === "string" ? inp.command : "";',
            "      const { raw, partIndices } = extractText(event.result);",
            "      if (!raw) return;",
            '      const rawBytes = Buffer.byteLength(raw, "utf8");',
            "      const hasSecret = SECRET_HINT_RE.test(raw);",
            "      const o = event.result.output;",
            '      const exitCode = (o && typeof o === "object" && typeof o.exitCode === "number")',
            '        ? o.exitCode : (typeof m.exit === "number" ? m.exit : null);',
            "      const kind = classifyShellFast(cmd);",
            '      if (kind === "preserve" && !hasSecret) return;',
            '      if (kind === "search" && rawBytes <= SEARCH_MIN_BYTES && !hasSecret) return;',
            "      const hasCrash = INLINE_SM_RE.test(raw)",
            "        || (exitCode !== null && exitCode !== 0 && rawBytes > BYPASS_BYTES);",
            '      if (kind === "inline" && !hasCrash && !hasSecret) return;',
            "      if (rawBytes <= BYPASS_BYTES && !hasSecret && !INLINE_SM_RE.test(raw)) return;",
            '      const wd = (typeof inp.workdir === "string" && inp.workdir)',
            "        ? inp.workdir : wsDir;",
            "      const res = await runHook({",
            "        tool, command: cmd, output: raw, exit_code: exitCode,",
            "        workspace: wsDir, cwd: wd, session_id: sid,",
            "        metadata: m, max_bytes: MAX_BYTES,",
            "      });",
            "      if (!res || res.ok !== true) {",
            "        if (hasSecret) {",
            '          const msg = "[OntoGraph adapter error: suspected secret suppressed]";',
            "          applyText(event, msg, partIndices);",
            "        }",
            "        return;",
            "      }",
            '      if (!res.modified || typeof res.output !== "string") return;',
            "      applyText(event, res.output, partIndices);",
            "      event.result.metadata = { ...m, ontograph_compressed: true };",
            "    });",
            '    if (ctx.session && typeof ctx.session.hook === "function") {',
            '      await ctx.session.hook("compaction", async (c) => {',
            '        const sid = String((c && c.sessionID) || "");',
            "        if (!sid) return;",
            "        const st = getSt(sid);",
            "        st.files.clear();",
            "        st.trackedCalls.clear();",
            "        st.confirmedCalls.clear();",
            "        st.maskedMap.clear();",
            "        st.lastMaskLen = 0;",
            "        if (fastLedger) { fastLedger.compact(sid); return; }",
            '        await runHook({ event: "compaction", workspace: wsDir, session_id: sid });',
            "      });",
            '      await ctx.session.hook("context", async (c) => {',
            '        const sid = String((c && c.sessionID) || "");',
            "        if (!sid || !Array.isArray(c.messages)) return;",
            "        const st = getSt(sid);",
            "        const trParts = [];",
            "        for (const msg of c.messages) {",
            '          if (msg && msg.role === "tool" && Array.isArray(msg.content)) {',
            "            for (const p of msg.content) {",
            '              if (p && p.type === "tool-result" && p.id) trParts.push(p);',
            "            }",
            "          }",
            "        }",
            "        // Re-apply previously frozen masks in 0 ms for stable KV prefix.",
            "        if (EXP_MASK && st.maskedMap.size > 0) {",
            "          for (const p of trParts) {",
            "            const frozen = st.maskedMap.get(String(p.id));",
            '            if (typeof frozen === "string" && p.result',
            '                && typeof p.result === "object") {',
            "              p.result = { ...p.result, value: frozen };",
            "            }",
            "          }",
            "        }",
            "        const ids = trParts.map((p) => String(p.id))",
            "          .filter((id) => !st.maskedMap.has(id));",
            "        const idSet = new Set(ids);",
            "        let trackedChanged = false;",
            "        for (const tid of st.trackedCalls) {",
            "          if (idSet.has(tid) && !st.confirmedCalls.has(tid)) trackedChanged = true;",
            "          if (!idSet.has(tid) && st.confirmedCalls.has(tid)) trackedChanged = true;",
            "        }",
            "        const needVis = st.files.size > 0 && trackedChanged;",
            "        const needMask = EXP_MASK && trParts.length >= 6",
            "          && (trParts.length - st.lastMaskLen) >= 4;",
            "        if (!needVis && !needMask) return;",
            "        for (const tid of st.trackedCalls) {",
            "          if (idSet.has(tid)) st.confirmedCalls.add(tid);",
            "          else st.confirmedCalls.delete(tid);",
            "        }",
            "        const obs = needMask ? trParts.map((p) => ({",
            '          id: String(p.id), name: String(p.name || ""),',
            '          text: (p.result && typeof p.result.value === "string")',
            '            ? p.result.value : "",',
            "        })) : [];",
            "        if (needMask) st.lastMaskLen = trParts.length;",
            "        if (fastLedger && !needMask) {",
            "          fastLedger.confirmContext(sid, ids);",
            "          return;",
            "        }",
            "        const res = await runHook({",
            '          event: "context_sync", workspace: wsDir, session_id: sid,',
            "          retained_call_ids: ids, experimental_masking: EXP_MASK,",
            "          cache_aware_masking: true, edited_paths: Array.from(st.edited),",
            "          observations: obs,",
            "        });",
            "        const reps = res && res.masking && res.masking.replacements;",
            '        if (EXP_MASK && reps && typeof reps === "object") {',
            "          for (const p of trParts) {",
            "            const cid = String(p.id);",
            "            const rep = reps[cid];",
            '            if (typeof rep === "string" && p.result',
            '                && typeof p.result === "object") {',
            "              st.maskedMap.set(cid, rep);",
            "              st.confirmedCalls.delete(cid);",
            "              p.result = { ...p.result, value: rep };",
            "            }",
            "          }",
            "        }",
            "      });",
            "    }",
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
    """Tracks OntoGraph-managed installation artifacts outside indexed repos (H.10, K.9).

    Stored under `default_state_root()` so ordinary cache cleanup never removes ownership data,
    with transparent read fallback to legacy cache-root files created by earlier versions.
    """

    def __init__(self, path: Path | None = None) -> None:
        self._custom_path = path is not None
        self._path = path if path is not None else (default_state_root() / "install_ownership.json")

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> dict[str, Any]:
        candidates = [self._path]
        if not self._custom_path:
            legacy = default_cache_root() / "install_ownership.json"
            if legacy != self._path:
                candidates.append(legacy)
        for cand in candidates:
            if not cand.is_file():
                continue
            try:
                obj = json.loads(cand.read_text(encoding="utf-8"))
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
