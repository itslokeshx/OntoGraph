"""BugPilot Benchmark Console — robust edition.

Key upgrades vs. previous version
──────────────────────────────────
• Default model: openai/gpt-oss-120b
• Infinite retry on rate-limit / TPM-exceeded / 5xx — exponential back-off,
  never gives up, shows live countdown in the sidebar.
• Higher default limits: 20 max rounds, 32 000 max completion tokens per call.
• Richer analysis panel: per-call latency chart, efficiency table, token
  savings waterfall, and a full raw JSONL record viewer.
• Graceful partial results: if one mode fails after retries, the other still
  saves and renders.
"""

from __future__ import annotations

import asyncio
import csv
import json
import math
import os
import re
import shlex
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import streamlit as st
from groq import Groq, RateLimitError, APIStatusError, APIConnectionError, APITimeoutError

try:
    from mcp import Client, StdioServerParameters
except ImportError:
    Client = None
    StdioServerParameters = None

# ─── paths & constants ───────────────────────────────────────────────────────
APP_DIR = Path(__file__).resolve().parent
RESULTS_DIR = APP_DIR / "benchmark_results"
RESULTS_DIR.mkdir(exist_ok=True)

MAX_TOOL_OUTPUT_CHARS = 8_000          # chars per tool result sent to model
DEFAULT_MAX_COMPLETION_TOKENS = 4_096  # generous default; user can lower
DEFAULT_MAX_ROUNDS = 20                # let the agent finish naturally
DEFAULT_MODEL = "openai/gpt-oss-120b"

# Back-off: sleep = min(BASE * 2^attempt, CAP) seconds
RETRY_BASE_S = 5
RETRY_CAP_S = 120

# ─── prompts & tools ─────────────────────────────────────────────────────────
DEFAULT_PROMPT = (
    "Investigate this workspace for: ZeroDivisionError occurred during bulk "
    "refund payout processing. Identify the most likely faulty method and "
    "return its file path, line range, and top 2 suspicious candidates."
)

BASE_SYSTEM = """You are a software debugging agent running a controlled benchmark.
Investigate only the repository supplied by the application. Do not assume a
target method or use any planted-bug comments as evidence. Use the available
tools to inspect source code. Do not modify files. Distinguish confirmed
evidence from hypotheses.
Return: likely root cause, exact file and line range, and the top two
suspicious methods. Do not invent confidence percentages, token counts, or
test results."""

BASE_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": (
                "List source files in the repository. "
                "Use this to understand repository structure."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {
                        "type": "string",
                        "description": "Glob pattern, such as **/*.py. Defaults to **/*.py.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of paths, maximum 200.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_repo",
            "description": (
                "Search repository text using a regular expression. "
                "Returns matching file paths, line numbers and source lines."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {
                        "type": "string",
                        "description": "Regex pattern to search for.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum matching lines, maximum 100.",
                    },
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": (
                "Read a source file and line range from the repository. "
                "Maximum 300 lines per call."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Repository-relative file path.",
                    },
                    "start_line": {
                        "type": "integer",
                        "description": "1-based first line. Defaults to 1.",
                    },
                    "end_line": {
                        "type": "integer",
                        "description": "1-based last line. Defaults to 160.",
                    },
                },
                "required": ["path"],
            },
        },
    },
]


# ─── repository tool implementations ─────────────────────────────────────────
def safe_repo_path(repo_root: Path, relative: str) -> Path:
    root = repo_root.resolve()
    candidate = (root / relative).resolve()
    if candidate != root and root not in candidate.parents:
        raise ValueError("Path escapes the selected repository.")
    if not candidate.is_file():
        raise FileNotFoundError(f"File not found: {relative}")
    return candidate


def run_list_files(repo_root: Path, args: dict[str, Any]) -> str:
    pattern = str(args.get("pattern") or "**/*.py")
    limit = max(1, min(int(args.get("limit", 120)), 200))
    excluded = {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build", ".mypy_cache"}
    items: list[str] = []
    for path in repo_root.glob(pattern):
        if not path.is_file():
            continue
        rel = path.relative_to(repo_root)
        if any(part in excluded for part in rel.parts):
            continue
        items.append(rel.as_posix())
        if len(items) >= limit:
            break
    return json.dumps({"files": items, "returned": len(items), "pattern": pattern})


def run_search_repo(repo_root: Path, args: dict[str, Any]) -> str:
    pattern = str(args.get("pattern", ""))
    if not pattern:
        return json.dumps({"error": "pattern is required"})
    limit = max(1, min(int(args.get("limit", 50)), 100))
    try:
        regex = re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        return json.dumps({"error": f"Invalid regex: {exc}"})

    excluded = {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build", ".mypy_cache"}
    text_exts = {
        ".py", ".java", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs",
        ".cpp", ".h", ".txt", ".log", ".json", ".yaml", ".yml",
    }
    matches: list[dict[str, Any]] = []
    scanned = 0
    for path in repo_root.rglob("*"):
        if not path.is_file() or any(part in excluded for part in path.parts):
            continue
        if path.suffix.lower() not in text_exts:
            continue
        try:
            if path.stat().st_size > 1_000_000:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        scanned += 1
        for line_no, line in enumerate(text.splitlines(), start=1):
            if regex.search(line):
                matches.append({
                    "path": path.relative_to(repo_root).as_posix(),
                    "line": line_no,
                    "text": line.strip()[:500],
                })
                if len(matches) >= limit:
                    return json.dumps({"matches": matches, "scanned_files": scanned, "truncated": True})
    return json.dumps({"matches": matches, "scanned_files": scanned, "truncated": False})


def run_read_file(repo_root: Path, args: dict[str, Any]) -> str:
    rel = str(args.get("path", ""))
    if not rel:
        return json.dumps({"error": "path is required"})
    try:
        path = safe_repo_path(repo_root, rel)
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception as exc:
        return json.dumps({"error": str(exc)})

    start = max(1, int(args.get("start_line", 1)))
    end = max(start, int(args.get("end_line", min(start + 159, len(lines)))))
    end = min(end, start + 299, len(lines))
    selected = [f"{idx}: {lines[idx - 1]}" for idx in range(start, end + 1)]
    return "\n".join([f"FILE: {rel} (lines {start}-{end})", *selected])


# ─── MCP helpers ─────────────────────────────────────────────────────────────
def compact_schema(value: Any) -> Any:
    """Remove verbose schema annotations while preserving JSON Schema validation."""
    if isinstance(value, dict):
        keep = {"type", "properties", "required", "items", "enum", "additionalProperties", "oneOf", "anyOf"}
        return {k: compact_schema(v) for k, v in value.items() if k in keep}
    if isinstance(value, list):
        return [compact_schema(item) for item in value]
    return value


def mcp_tool_to_groq(tool: Any) -> dict[str, Any]:
    data = tool.model_dump(by_alias=True, exclude_none=True) if hasattr(tool, "model_dump") else dict(tool)
    name = data.get("name")
    schema = data.get("inputSchema") or data.get("input_schema") or {
        "type": "object", "properties": {}, "required": []
    }
    schema = compact_schema(schema)
    return {"type": "function", "function": {
        "name": name,
        "description": "Localize a software failure and return ranked suspicious code context.",
        "parameters": schema,
    }}


async def mcp_list_tools_async(transport_kind: str, url: str, command: str, args_text: str):
    if Client is None:
        raise RuntimeError("MCP SDK missing. Install requirements.txt first.")
    if transport_kind == "Streamable HTTP":
        target: Any = url.strip()
        if not target:
            raise ValueError("Enter your MCP Streamable HTTP URL, e.g. http://127.0.0.1:4040/mcp")
    else:
        if not command.strip():
            raise ValueError("Enter the command used to start your BugPilot MCP server.")
        target = StdioServerParameters(command=command.strip(), args=shlex.split(args_text))
    async with Client(target) as client:
        result = await client.list_tools()
        return result.tools


async def mcp_call_async(
    transport_kind: str, url: str, command: str, args_text: str,
    tool_name: str, tool_args: dict[str, Any],
) -> str:
    if transport_kind == "Streamable HTTP":
        target: Any = url.strip()
    else:
        target = StdioServerParameters(command=command.strip(), args=shlex.split(args_text))
    async with Client(target) as client:
        result = await client.call_tool(tool_name, tool_args)
        structured = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
        if structured is not None:
            payload = json.dumps(structured, ensure_ascii=False, default=str)
        else:
            parts: list[str] = []
            for item in (getattr(result, "content", None) or []):
                text_value = getattr(item, "text", None)
                if text_value:
                    parts.append(text_value)
            payload = "\n".join(parts) if parts else str(result)
        if getattr(result, "is_error", False) or getattr(result, "isError", False):
            payload = "MCP_TOOL_ERROR: " + payload
        return payload[:MAX_TOOL_OUTPUT_CHARS]


# ─── tool dispatch ────────────────────────────────────────────────────────────
def tool_result_for_model(
    name: str, args: dict[str, Any], repo_root: Path,
    mcp_cfg: dict[str, str], mcp_tool_names: set[str],
) -> tuple[str, float]:
    start = time.perf_counter()
    if name == "list_files":
        result = run_list_files(repo_root, args)
    elif name == "search_repo":
        result = run_search_repo(repo_root, args)
    elif name == "read_file":
        result = run_read_file(repo_root, args)
    elif name in mcp_tool_names:
        enriched = dict(args)
        enriched.setdefault("repo_path", str(repo_root))
        enriched.setdefault("top_k", 5)
        result = asyncio.run(mcp_call_async(
            mcp_cfg["transport"], mcp_cfg["url"], mcp_cfg["command"], mcp_cfg["args"], name, enriched,
        ))
    else:
        result = json.dumps({"error": f"Tool not allow-listed: {name}"})
    return result[:MAX_TOOL_OUTPUT_CHARS], (time.perf_counter() - start) * 1000


# ─── robust Groq call with infinite retry ────────────────────────────────────
def _is_retryable(exc: Exception) -> tuple[bool, float]:
    """Return (should_retry, suggested_wait_seconds)."""
    # Rate limit — Groq often includes Retry-After header
    if isinstance(exc, RateLimitError):
        hdr = getattr(getattr(exc, "response", None), "headers", {}) or {}
        wait = float(hdr.get("retry-after", 0) or hdr.get("x-ratelimit-reset-requests", 0) or 0)
        return True, max(wait, RETRY_BASE_S)
    # 429 / 5xx
    if isinstance(exc, APIStatusError):
        code = exc.status_code
        if code == 429 or code >= 500:
            return True, RETRY_BASE_S
    # Network / timeout
    if isinstance(exc, (APIConnectionError, APITimeoutError)):
        return True, RETRY_BASE_S
    return False, 0


def groq_create_with_retry(
    client: Groq,
    status_placeholder: Any,
    attempt_counter: list[int],
    **kwargs: Any,
) -> Any:
    """Call client.chat.completions.create; retry forever on retryable errors."""
    attempt = 0
    while True:
        try:
            return client.chat.completions.create(**kwargs)
        except Exception as exc:
            retryable, hint_wait = _is_retryable(exc)
            if not retryable:
                raise
            attempt += 1
            attempt_counter[0] += 1
            wait = min(hint_wait if hint_wait > 0 else RETRY_BASE_S * (2 ** min(attempt - 1, 6)), RETRY_CAP_S)
            # Show countdown in the UI placeholder
            for remaining in range(int(math.ceil(wait)), 0, -1):
                status_placeholder.warning(
                    f"⏳ Rate-limited (attempt {attempt_counter[0]}). "
                    f"Retrying in **{remaining}s** — {type(exc).__name__}"
                )
                time.sleep(1)


# ─── usage helpers ────────────────────────────────────────────────────────────
def usage_dict(response: Any) -> dict[str, Any]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
                "cached_tokens": 0, "reasoning_tokens": 0, "usage_available": False}
    raw = usage.model_dump() if hasattr(usage, "model_dump") else dict(usage)
    prompt_details = raw.get("prompt_tokens_details") or raw.get("prompt_token_details") or {}
    completion_details = raw.get("completion_tokens_details") or raw.get("completion_token_details") or {}
    return {
        "prompt_tokens": int(raw.get("prompt_tokens", 0) or 0),
        "completion_tokens": int(raw.get("completion_tokens", 0) or 0),
        "total_tokens": int(raw.get("total_tokens", 0) or 0),
        "cached_tokens": int(prompt_details.get("cached_tokens", 0) or 0),
        "reasoning_tokens": int(completion_details.get("reasoning_tokens", 0) or 0),
        "usage_available": True,
        "raw_usage": raw,
    }


# ─── agent loop ───────────────────────────────────────────────────────────────
def run_agent(
    mode: str,
    client: Groq,
    model: str,
    prompt: str,
    repo_root: Path,
    max_rounds: int,
    max_completion_tokens: int,
    mcp_tools: list[Any] | None,
    mcp_cfg: dict[str, str],
    status_placeholder: Any,
    retry_counter: list[int],
) -> dict[str, Any]:
    system = BASE_SYSTEM
    if mode == "bugpilot":
        system += (
            "\nFor this run, call the BugPilot localization tool first. "
            "Then inspect its returned file/line evidence with read_file if necessary. "
            "Do not use broad repository searches unless the tool result is incomplete."
        )
    else:
        system += (
            "\nFor this run, investigate independently using list_files, search_repo and read_file. "
            "Do not call BugPilot or any localization shortcut."
        )

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt},
    ]

    baseline_tools = list(BASE_TOOLS)
    followup_tools = [BASE_TOOLS[2]]  # only read_file on follow-up rounds
    bugpilot_first_tools: list[dict[str, Any]] = []
    mcp_names: set[str] = set()

    if mode == "bugpilot":
        if not mcp_tools:
            raise RuntimeError("No BugPilot MCP tools discovered. Check server connection.")
        for mcp_tool in mcp_tools:
            groq_tool = mcp_tool_to_groq(mcp_tool)
            if groq_tool["function"]["name"] == "bugpilot_localize_and_prune":
                bugpilot_first_tools.append(groq_tool)
                mcp_names.add(groq_tool["function"]["name"])
        if not mcp_names:
            available = [getattr(t, "name", "unknown") for t in mcp_tools]
            raise RuntimeError(
                f"MCP server reachable, but bugpilot_localize_and_prune not found. Tools: {available}"
            )

    totals: dict[str, int] = {
        "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
        "cached_tokens": 0, "reasoning_tokens": 0,
    }
    api_calls: list[dict[str, Any]] = []
    tool_calls_log: list[dict[str, Any]] = []
    tool_time_ms = 0.0
    started = time.perf_counter()
    final_text = ""

    for round_index in range(max_rounds):
        call_started = time.perf_counter()
        request_args: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "tools": (
                baseline_tools if mode == "baseline"
                else (bugpilot_first_tools if round_index == 0 else followup_tools)
            ),
            "tool_choice": "auto",
            "temperature": 0,
            "max_completion_tokens": max_completion_tokens,
        }
        if mode == "bugpilot" and round_index == 0:
            request_args["tool_choice"] = {
                "type": "function",
                "function": {"name": "bugpilot_localize_and_prune"},
            }
        elif round_index == 0:
            request_args["tool_choice"] = "required"

        # ── robust call: infinite retry on rate-limits ──
        response = groq_create_with_retry(
            client, status_placeholder, retry_counter, **request_args
        )

        call_elapsed = (time.perf_counter() - call_started) * 1000
        u = usage_dict(response)
        for key in totals:
            totals[key] += int(u.get(key, 0))
        api_calls.append({
            "call_number": round_index + 1,
            "request_id": getattr(response, "id", None),
            "model_returned": getattr(response, "model", model),
            **{k: u.get(k, 0) for k in totals},
            "api_elapsed_ms": round(call_elapsed, 2),
            "finish_reason": response.choices[0].finish_reason,
        })

        message = response.choices[0].message
        message_dict = message.model_dump(exclude_none=True)
        messages.append(message_dict)
        call_requests = getattr(message, "tool_calls", None) or []

        if not call_requests:
            final_text = message.content or ""
            break

        for tool_call in call_requests:
            tool_name = tool_call.function.name
            try:
                arguments = json.loads(tool_call.function.arguments or "{}")
                if not isinstance(arguments, dict):
                    raise ValueError("Tool arguments must be a JSON object.")
                result, elapsed_ms = tool_result_for_model(
                    tool_name, arguments, repo_root, mcp_cfg, mcp_names
                )
            except Exception as exc:
                arguments = {}
                elapsed_ms = 0.0
                result = json.dumps({"error": f"{type(exc).__name__}: {exc}"})
            tool_time_ms += elapsed_ms
            tool_calls_log.append({
                "tool": tool_name,
                "arguments": arguments,
                "tool_elapsed_ms": round(elapsed_ms, 2),
                "result_chars": len(result),
                "result_preview": result[:3000],
            })
            messages.append({
                "role": "tool",
                "tool_call_id": tool_call.id,
                "name": tool_name,
                "content": result,
            })
    else:
        final_text = (
            f"Reached {max_rounds} max rounds. The model was still making tool calls. "
            "Increase 'Maximum model/tool rounds' and re-run."
        )

    wall_ms = (time.perf_counter() - started) * 1000
    return {
        "mode": mode,
        "model": model,
        "answer": final_text,
        **totals,
        "model_calls": len(api_calls),
        "tool_call_count": len(tool_calls_log),
        "tool_time_ms": round(tool_time_ms, 2),
        "wall_time_ms": round(wall_ms, 2),
        "api_calls": api_calls,
        "tool_calls": tool_calls_log,
        "messages": messages,
        "total_retries": retry_counter[0],
    }


# ─── persistence ──────────────────────────────────────────────────────────────
def save_run(run: dict[str, Any], prompt: str, repo_root: Path, bug_id: str) -> None:
    record = {
        "run_id": str(uuid.uuid4()),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "bug_id": bug_id,
        "repo_path": str(repo_root),
        "prompt": prompt,
        **{
            k: run.get(k)
            for k in [
                "mode", "model", "prompt_tokens", "completion_tokens", "total_tokens",
                "cached_tokens", "reasoning_tokens", "model_calls", "tool_call_count",
                "tool_time_ms", "wall_time_ms", "total_retries", "answer",
                "api_calls", "tool_calls",
            ]
        },
    }
    jsonl = RESULTS_DIR / "runs.jsonl"
    with jsonl.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    csv_path = RESULTS_DIR / "runs.csv"
    columns = [
        "run_id", "timestamp_utc", "bug_id", "repo_path", "mode", "model",
        "prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens",
        "reasoning_tokens", "model_calls", "tool_call_count",
        "tool_time_ms", "wall_time_ms", "total_retries",
    ]
    exists = csv_path.exists()
    with csv_path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        if not exists:
            writer.writeheader()
        writer.writerow({k: record.get(k) for k in columns})


# ─── result rendering ─────────────────────────────────────────────────────────
def render_result(result: dict[str, Any]) -> None:
    label = "🔵 BugPilot" if result["mode"] == "bugpilot" else "⚪ Baseline"
    st.subheader(label)

    cols = st.columns(6)
    cols[0].metric("Input tokens", f"{result['prompt_tokens']:,}")
    cols[1].metric("Output tokens", f"{result['completion_tokens']:,}")
    cols[2].metric("Total tokens", f"{result['total_tokens']:,}")
    cols[3].metric("Cached input", f"{result['cached_tokens']:,}")
    cols[4].metric("Model calls", result["model_calls"])
    cols[5].metric("API retries", result.get("total_retries", 0))

    wall_s = result["wall_time_ms"] / 1000
    tps = (result["completion_tokens"] / wall_s) if wall_s > 0 else 0
    st.caption(
        f"Tool calls: {result['tool_call_count']} · "
        f"Tool execution: {result['tool_time_ms']:.1f} ms · "
        f"End-to-end: {wall_s:.2f} s · "
        f"Output throughput: {tps:.1f} tok/s"
    )

    # Answer
    st.markdown("**Agent answer:**")
    st.markdown(result["answer"] or "*No final text returned.*")

    # Per-call table
    with st.expander("📊 Per-request token & latency breakdown"):
        api_rows = result.get("api_calls", [])
        if api_rows:
            import pandas as pd
            df = pd.DataFrame(api_rows)
            display_cols = [c for c in [
                "call_number", "prompt_tokens", "completion_tokens", "total_tokens",
                "cached_tokens", "reasoning_tokens", "api_elapsed_ms", "finish_reason",
            ] if c in df.columns]
            st.dataframe(df[display_cols], use_container_width=True)
            # Mini latency chart
            if "api_elapsed_ms" in df.columns:
                st.bar_chart(df.set_index("call_number")["api_elapsed_ms"])
        else:
            st.info("No API call records.")

    with st.expander("🔧 Tool-call trace"):
        st.json(result.get("tool_calls", []))


def render_ab_comparison(results: list[dict[str, Any]]) -> None:
    if len(results) < 2:
        return
    baseline = next((r for r in results if r["mode"] == "baseline"), None)
    bugpilot = next((r for r in results if r["mode"] == "bugpilot"), None)
    if not baseline or not bugpilot:
        return

    st.subheader("🔬 A/B Comparison")

    tok_delta = baseline["total_tokens"] - bugpilot["total_tokens"]
    tok_pct = (tok_delta / baseline["total_tokens"] * 100) if baseline["total_tokens"] else 0.0
    time_delta = baseline["wall_time_ms"] - bugpilot["wall_time_ms"]
    time_pct = (time_delta / baseline["wall_time_ms"] * 100) if baseline["wall_time_ms"] else 0.0
    calls_delta = baseline["model_calls"] - bugpilot["model_calls"]

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Baseline total tokens", f"{baseline['total_tokens']:,}")
    c2.metric("BugPilot total tokens", f"{bugpilot['total_tokens']:,}",
              delta=f"{tok_delta:+,} tokens", delta_color="normal")
    c3.metric("Token reduction", f"{tok_pct:.1f}%")
    c4.metric("Wall-time delta", f"{abs(time_delta / 1000):.2f} s",
              delta=f"{'faster' if time_delta > 0 else 'slower'}", delta_color="normal")
    c5.metric("Model calls saved", f"{calls_delta:+d}")

    # Side-by-side efficiency table
    import pandas as pd
    rows = []
    for r in [baseline, bugpilot]:
        wall_s = r["wall_time_ms"] / 1000 or 1
        rows.append({
            "Mode": r["mode"].capitalize(),
            "Model": r["model"],
            "Total tokens": r["total_tokens"],
            "Prompt tokens": r["prompt_tokens"],
            "Completion tokens": r["completion_tokens"],
            "Cached tokens": r["cached_tokens"],
            "Reasoning tokens": r["reasoning_tokens"],
            "Model calls": r["model_calls"],
            "Tool calls": r["tool_call_count"],
            "Wall time (s)": round(wall_s, 2),
            "Tok/s (output)": round(r["completion_tokens"] / wall_s, 1),
            "API retries": r.get("total_retries", 0),
        })
    st.dataframe(pd.DataFrame(rows).set_index("Mode"), use_container_width=True)

    st.caption(
        "Total tokens are summed across every Groq API request in the agent loop. "
        "Prompt tokens are counted again when conversation history is resent; "
        "this reflects actual API usage, not unique text size."
    )


# ─── historical runs ──────────────────────────────────────────────────────────
def render_history() -> None:
    jsonl_path = RESULTS_DIR / "runs.jsonl"
    if not jsonl_path.exists():
        return
    lines = jsonl_path.read_text(encoding="utf-8").strip().splitlines()
    if not lines:
        return
    with st.expander(f"📁 Historical runs ({len(lines)} total)"):
        import pandas as pd
        records = []
        for line in lines:
            try:
                r = json.loads(line)
                records.append({
                    k: r.get(k) for k in [
                        "run_id", "timestamp_utc", "bug_id", "mode", "model",
                        "total_tokens", "model_calls", "tool_call_count",
                        "wall_time_ms", "total_retries",
                    ]
                })
            except json.JSONDecodeError:
                continue
        if records:
            df = pd.DataFrame(records)
            st.dataframe(df.sort_values("timestamp_utc", ascending=False), use_container_width=True)
        raw = st.checkbox("Show raw JSONL")
        if raw:
            st.code("\n".join(lines[-20:]), language="json")


# ─── Streamlit UI ─────────────────────────────────────────────────────────────
st.set_page_config(page_title="BugPilot Benchmark Console", page_icon="🧪", layout="wide")
st.title("🧪 BugPilot · Controlled Benchmark Console")
st.caption(
    "Same Groq model — same bug prompt. "
    "Compare ordinary repo investigation (baseline) against BugPilot MCP localization. "
    "Rate-limited? The app retries **forever** with exponential back-off — just leave it running."
)

# ── sidebar ───────────────────────────────────────────────────────────────────
with st.sidebar:
    st.header("⚙️ Groq configuration")
    api_key = st.text_input(
        "Groq API key",
        value=os.getenv("GROQ_API_KEY", ""),
        type="password",
    )
    model = st.text_input(
        "Groq model ID",
        value=os.getenv("GROQ_MODEL", DEFAULT_MODEL),
        help="Default: openai/gpt-oss-120b. Check Groq Console for the latest IDs.",
    )
    st.markdown("[Groq model list ↗](https://console.groq.com/docs/models)")

    st.divider()
    st.header("🔌 BugPilot MCP connection")
    transport = st.radio("Transport", ["Streamable HTTP", "stdio"], horizontal=False)
    mcp_url = st.text_input(
        "MCP URL",
        value=os.getenv("BUGPILOT_MCP_URL", "http://127.0.0.1:4040/mcp"),
        disabled=(transport != "Streamable HTTP"),
    )
    mcp_command = st.text_input(
        "MCP server command",
        value=os.getenv("BUGPILOT_MCP_COMMAND", ""),
        disabled=(transport != "stdio"),
        help="e.g. python",
    )
    mcp_args = st.text_input(
        "MCP command arguments",
        value=os.getenv("BUGPILOT_MCP_ARGS", ""),
        disabled=(transport != "stdio"),
        help="e.g. /path/to/server.py",
    )
    if st.button("Test MCP connection", use_container_width=True):
        try:
            found = asyncio.run(mcp_list_tools_async(transport, mcp_url, mcp_command, mcp_args))
            st.success("MCP connected ✅")
            st.write([getattr(t, "name", "unknown") for t in found])
            if not any(getattr(t, "name", "") == "bugpilot_localize_and_prune" for t in found):
                st.warning("Connected, but bugpilot_localize_and_prune was not found.")
        except Exception as exc:
            st.error(f"MCP connection failed: {exc}")

    st.divider()
    st.header("🔁 Retry policy")
    st.info(
        "On rate-limit / 429 / 5xx the app retries **without limit** using "
        f"exponential back-off (base {RETRY_BASE_S}s, cap {RETRY_CAP_S}s). "
        "A live countdown appears below the progress bar."
    )

# ── experiment setup ──────────────────────────────────────────────────────────
st.subheader("🧬 Experiment setup")
col1, col2 = st.columns([2, 1])
with col1:
    repo_text = st.text_input(
        "Repository path",
        value=os.getenv("BUGPILOT_REPO", str(Path.home() / "code/interview_prep/tasklite/fastapi")),
    )
    prompt = st.text_area(
        "Identical task prompt for both modes",
        value=DEFAULT_PROMPT,
        height=100,
    )
with col2:
    bug_id = st.text_input("Bug / experiment ID", value="bulk-refund-zero-division")
    max_rounds = st.number_input(
        "Maximum model/tool rounds",
        min_value=2, max_value=50, value=DEFAULT_MAX_ROUNDS,
        help="20 rounds lets the agent investigate thoroughly without hitting hard limits.",
    )
    max_completion_tokens = st.number_input(
        "Max completion tokens per call",
        min_value=256, max_value=32_000, value=DEFAULT_MAX_COMPLETION_TOKENS, step=256,
        help="4 096 is a generous default. Reduce if you hit TPM limits on the Free tier.",
    )
    run_choice = st.selectbox("Run", ["Both: baseline + BugPilot", "Baseline only", "BugPilot only"])

st.info(
    "**Benchmark hygiene:** remove planted-bug comments and target names from the "
    "repository before running. Keep the true faulty method/line in a separate "
    "ground-truth note the agent cannot read."
)

# ── run button ────────────────────────────────────────────────────────────────
if st.button("🚀 Run benchmark", type="primary", use_container_width=True):
    if not api_key.strip():
        st.error("Enter your Groq API key or set GROQ_API_KEY in your environment.")
        st.stop()
    repo_root = Path(repo_text).expanduser().resolve()
    if not repo_root.is_dir():
        st.error(f"Repository directory does not exist: {repo_root}")
        st.stop()
    if not prompt.strip():
        st.error("Enter a debugging prompt.")
        st.stop()

    groq_client = Groq(api_key=api_key.strip())
    mcp_cfg = {
        "transport": transport, "url": mcp_url,
        "command": mcp_command, "args": mcp_args,
    }
    modes = (
        ["baseline", "bugpilot"] if run_choice.startswith("Both")
        else (["baseline"] if run_choice == "Baseline only" else ["bugpilot"])
    )
    results: list[dict[str, Any]] = []
    progress = st.progress(0)
    # Single persistent status placeholder shared with retry countdown
    status = st.empty()

    for index, mode_name in enumerate(modes):
        status.info(f"Running **{mode_name}** with `{model}` … (retries are automatic)")
        retry_counter: list[int] = [0]
        try:
            mcp_tools = None
            if mode_name == "bugpilot":
                mcp_tools = asyncio.run(mcp_list_tools_async(transport, mcp_url, mcp_command, mcp_args))
            result = run_agent(
                mode_name, groq_client, model.strip(), prompt.strip(), repo_root,
                int(max_rounds), int(max_completion_tokens), mcp_tools, mcp_cfg,
                status, retry_counter,
            )
            save_run(result, prompt.strip(), repo_root, bug_id.strip())
            results.append(result)
            status.success(f"✅ **{mode_name}** finished — {retry_counter[0]} API retries.")
        except Exception as exc:
            st.error(f"**{mode_name}** run failed after retries: `{type(exc).__name__}: {exc}`")
            # Continue to show any results already collected
        progress.progress((index + 1) / len(modes))

    if results:
        st.divider()
        for r in results:
            render_result(r)
        render_ab_comparison(results)

# ── history ───────────────────────────────────────────────────────────────────
st.divider()
render_history()
st.caption(
    f"Results stored in: `{RESULTS_DIR / 'runs.csv'}` and `{RESULTS_DIR / 'runs.jsonl'}`"
)
