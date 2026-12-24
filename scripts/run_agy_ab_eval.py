#!/usr/bin/env python3
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eval.phase05e_harness import (  # noqa: E402
    aggregate_runs,
    check_rubric_outside_workspace,
    load_rubrics,
    score_response,
)

ARMS_ORDER: tuple[str, ...] = ("baseline", "guided", "unguided")
DEFAULT_MODEL = "gemini-helium-medium"
DEFAULT_TIMEOUT_S = 300
DEFAULT_MCP_SERVER_NAME = "ontograph"
MCP_SCHEMA_OVERHEAD_BYTES_FULL = 5017
MCP_SCHEMA_OVERHEAD_BYTES_COMPACT = 2101
MCP_SCHEMA_OVERHEAD_BYTES = MCP_SCHEMA_OVERHEAD_BYTES_FULL

_ONTOGRAPH_TOOLS = frozenset(
    {
        "get_codebase_context",
        "get_task_context",
        "locate_bug",
        "find_symbol",
        "inspect_symbol",
        "trace_dependencies",
        "expand_context",
        "get_index_status",
    }
)
_QUOTA_RE = re.compile(
    r"quota|resource_exhausted|rate.?limit|limit reached|usage limit|429",
    re.IGNORECASE,
)


def _snapshot_mcp_config(server_name: str) -> dict[str, Any]:
    proc = subprocess.run(
        ["agy", "mcp", "list"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    info: dict[str, Any] = {
        "exists": False,
        "disabled": True,
        "command": None,
        "args": [],
        "raw_list": proc.stdout,
    }
    for cfg_path in (
        Path.home() / ".gemini/config/mcp_config.json",
        Path.home() / ".gemini/antigravity-cli/mcp_config.json",
    ):
        if not cfg_path.is_file():
            continue
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if isinstance(servers, dict) and server_name in servers:
            entry = servers[server_name]
            if isinstance(entry, dict):
                info["exists"] = True
                info["disabled"] = bool(entry.get("disabled", False))
                info["command"] = entry.get("command")
                info["args"] = list(entry.get("args", []))
                info["config_path"] = str(cfg_path)
                return info
    for line in proc.stdout.splitlines():
        parts = line.split()
        if parts and parts[0] == server_name and len(parts) >= 3:
            info["exists"] = True
            info["disabled"] = parts[2].lower() == "disabled"
            return info
    return info


def _run_agy_mcp_cmd(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["agy", "mcp", *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def _configure_ontograph_for_bench(
    server_name: str,
    ontograph_bin: str,
    allowed_root: Path,
    bug_mode: str,
    budget: str,
    wire_format: str = "markdown",
    tool_profile: str = "compact",
) -> None:
    add_args = [
        "add",
        server_name,
        "--",
        ontograph_bin,
        "serve",
        "--workspace",
        "auto",
        "--transport",
        "stdio",
        "--bug-mode",
        bug_mode,
        "--budget",
        budget,
        "--output-mode",
        "text",
        "--wire-format",
        wire_format,
        "--tool-profile",
        tool_profile,
        "--no-auto-index",
        "--no-live-sync",
        "--allowed-root",
        str(allowed_root.resolve()),
    ]
    proc = _run_agy_mcp_cmd(add_args)
    if proc.returncode != 0:
        raise RuntimeError(f"agy mcp add failed ({proc.returncode}): {proc.stderr or proc.stdout}")


def _set_mcp_enabled(server_name: str, enabled: bool) -> None:
    sub = "enable" if enabled else "disable"
    proc = _run_agy_mcp_cmd([sub, server_name])
    if proc.returncode != 0:
        raise RuntimeError(
            f"agy mcp {sub} {server_name} failed ({proc.returncode}): {proc.stderr or proc.stdout}"
        )


def _restore_mcp_config(server_name: str, orig: dict[str, Any]) -> None:
    if not orig.get("exists"):
        _run_agy_mcp_cmd(["remove", server_name])
        return
    if orig.get("command"):
        restore_args = ["add", server_name, "--", str(orig["command"]), *orig.get("args", [])]
        _run_agy_mcp_cmd(restore_args)
    _set_mcp_enabled(server_name, not bool(orig.get("disabled", True)))


def _is_ontograph_call(tool_name: str, args_obj: Any) -> tuple[bool, str]:
    low = tool_name.lower()
    if low.startswith("ontograph/") or low.startswith("ontograph__"):
        sub = tool_name.split("/", 1)[-1].split("__", 1)[-1]
        return True, sub
    if low.startswith("mcp__ontograph__"):
        return True, tool_name[len("mcp__ontograph__") :]
    if low in _ONTOGRAPH_TOOLS:
        return True, tool_name
    if low in ("call_mcp_tool", "mcp_tool", "use_mcp_tool") and isinstance(args_obj, dict):
        srv = str(
            args_obj.get("server_name")
            or args_obj.get("ServerName")
            or args_obj.get("server")
            or args_obj.get("mcp_server")
            or ""
        ).lower()
        tname = str(
            args_obj.get("tool_name")
            or args_obj.get("ToolName")
            or args_obj.get("tool")
            or args_obj.get("name")
            or ""
        )
        if "ontograph" in srv or tname.lower() in _ONTOGRAPH_TOOLS:
            return True, tname or tool_name
    return False, tool_name


def _is_mcp_schema_read(tool_name: str, args_obj: Any) -> bool:
    if tool_name.lower() not in ("read_file", "view_file"):
        return False
    if not isinstance(args_obj, dict):
        return False
    path_v = str(args_obj.get("Path") or args_obj.get("path") or args_obj.get("AbsolutePath") or "")
    return "/mcp/ontograph/" in path_v.replace("\\", "/")


def _extract_tool_info(step: dict[str, Any]) -> tuple[str | None, Any, str, str | None]:
    tool_obj = step.get("tool_info") or step.get("tool_call") or step.get("tool")
    tname: str | None = None
    targs: Any = {}
    tout_raw: Any = ""
    err_msg: str | None = None

    if isinstance(tool_obj, dict):
        tname = (
            tool_obj.get("name")
            or tool_obj.get("tool_name")
            or tool_obj.get("tool")
            or step.get("tool_name")
        )
        targs = (
            tool_obj.get("parameters")
            or tool_obj.get("arguments")
            or tool_obj.get("args")
            or tool_obj.get("input")
            or {}
        )
        tout_raw = (
            tool_obj.get("output")
            or tool_obj.get("result")
            or tool_obj.get("response")
            or step.get("tool_output")
            or step.get("tool_result")
            or step.get("output")
            or ""
        )
        err_obj = tool_obj.get("error") or step.get("error")
        if isinstance(err_obj, dict):
            err_msg = str(err_obj.get("message") or err_obj)
        elif err_obj:
            err_msg = str(err_obj)
    else:
        raw_name = step.get("tool_name") or step.get("name")
        if isinstance(raw_name, str) and raw_name:
            tname = raw_name
        targs = (
            step.get("tool_args")
            or step.get("parameters")
            or step.get("arguments")
            or step.get("args")
            or step.get("input")
            or {}
        )
        tout_raw = (
            step.get("tool_output")
            or step.get("tool_result")
            or step.get("result")
            or step.get("output")
            or ""
        )

    if isinstance(targs, str):
        with contextlib.suppress(json.JSONDecodeError):
            targs = json.loads(targs)

    if isinstance(tout_raw, (dict, list)):
        tout_str = json.dumps(tout_raw, ensure_ascii=False)
    else:
        tout_str = str(tout_raw or "")

    return (str(tname) if tname else None), targs, tout_str, err_msg


def parse_stream_json(ndjson_text: str) -> dict[str, Any]:
    events: list[dict[str, Any]] = []
    for line in ndjson_text.splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            events.append(obj)

    conversation_id = ""
    init_tools: list[str] = []
    result_obj: dict[str, Any] = {}
    steps_by_idx: dict[int, dict[str, Any]] = {}
    response_chunks: list[str] = []

    for ev in events:
        etype = ev.get("event")
        if etype == "init":
            conversation_id = str(ev.get("conversation_id") or "")
            init_data = ev.get("init")
            if isinstance(init_data, dict) and isinstance(init_data.get("tools"), list):
                init_tools = [str(t) for t in init_data["tools"]]
        elif etype == "step_update":
            su = ev.get("step_update")
            if not isinstance(su, dict):
                continue
            if not conversation_id and su.get("conversation_id"):
                conversation_id = str(su["conversation_id"])
            if su.get("step_type") == "agent_response" and isinstance(su.get("text_delta"), str):
                response_chunks.append(su["text_delta"])
            idx_val = su.get("step_index")
            if isinstance(idx_val, int):
                prev = steps_by_idx.setdefault(idx_val, {})
                for k, v in su.items():
                    if k == "text_delta":
                        prev["text_delta"] = str(prev.get("text_delta", "")) + str(v)
                    elif v is not None and v != "":
                        prev[k] = v
        elif etype == "result":
            res = ev.get("result")
            if isinstance(res, dict):
                result_obj = res
                if not conversation_id and res.get("conversation_id"):
                    conversation_id = str(res["conversation_id"])

    tool_calls_seq: list[dict[str, Any]] = []
    mcp_by_tool: dict[str, int] = {}
    native_by_tool: dict[str, int] = {}
    mcp_schema_reads = 0
    mcp_payload_bytes = 0
    first_mcp_error: str | None = None
    mcp_error_count = 0
    active_rankers: list[str] = []
    llm_steps = 0

    for idx in sorted(steps_by_idx):
        st = steps_by_idx[idx]
        stype = str(st.get("step_type") or "")
        if stype == "agent_response":
            llm_steps += 1
        tname, targs, tout, terr = _extract_tool_info(st)
        is_tool_step = bool(tname) or ("tool" in stype.lower() and stype != "user_input")
        if not is_tool_step:
            continue
        eff_name = tname or stype
        is_schema_read = _is_mcp_schema_read(eff_name, targs)
        is_mcp, sub_name = _is_ontograph_call(eff_name, targs)
        if is_mcp:
            mcp_by_tool[sub_name] = mcp_by_tool.get(sub_name, 0) + 1
            mcp_payload_bytes += len(tout.encode("utf-8", "replace"))
            rk_found: str | None = None
            with contextlib.suppress(json.JSONDecodeError, TypeError):
                out_doc = json.loads(tout)
                if isinstance(out_doc, dict) and isinstance(out_doc.get("ranker"), str):
                    rk_found = out_doc["ranker"]
            if not rk_found:
                m_rk = re.search(r"# Bug Localization \([^,]+,\s*([A-Za-z0-9_]+)\)", tout)
                if m_rk:
                    rk_found = m_rk.group(1)
            if rk_found and rk_found not in active_rankers:
                active_rankers.append(rk_found)
            low_out = (tout + "\n" + (terr or "")).lower()
            if (
                terr
                or str(st.get("state") or "").upper() == "ERROR"
                or '"iserror":true' in low_out
                or '"is_error":true' in low_out
                or "index_not_ready" in low_out
                or "workspace_unresolved" in low_out
                or "not authorized" in low_out
                or "traceback (most recent call last)" in low_out
            ):
                mcp_error_count += 1
                if first_mcp_error is None:
                    first_mcp_error = (terr or tout)[:240]
        elif is_schema_read:
            mcp_schema_reads += 1
        else:
            native_by_tool[eff_name] = native_by_tool.get(eff_name, 0) + 1
        tool_calls_seq.append(
            {
                "step_index": idx,
                "step_type": stype,
                "state": st.get("state"),
                "tool_name": sub_name if is_mcp else eff_name,
                "is_ontograph": is_mcp,
                "is_mcp_schema_read": is_schema_read,
                "output_bytes": len(tout.encode("utf-8", "replace")),
                "duration_seconds": st.get("duration_seconds"),
            }
        )

    usage = result_obj.get("usage") if isinstance(result_obj.get("usage"), dict) else {}
    input_tokens = int(usage.get("input_tokens") or 0)
    cache_read_tokens = int(usage.get("cache_read_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or 0)
    thinking_tokens = int(usage.get("thinking_tokens") or 0)
    total_tokens = int(
        usage.get("total_tokens") or (input_tokens + cache_read_tokens + output_tokens)
    )
    cumulative_input = input_tokens + cache_read_tokens
    cache_hit_ratio = (
        round(cache_read_tokens / cumulative_input, 4) if cumulative_input > 0 else 0.0
    )

    resp_text = str(result_obj.get("response") or "".join(response_chunks))
    denied_actions = result_obj.get("denied_actions")
    denied_count = len(denied_actions) if isinstance(denied_actions, list) else 0
    raw_call_1 = tool_calls_seq[0] if tool_calls_seq else None
    inv_calls = [c for c in tool_calls_seq if not c.get("is_mcp_schema_read")]
    call_1 = inv_calls[0] if inv_calls else raw_call_1
    mcp_calls_total = sum(mcp_by_tool.values())
    native_calls_total = sum(native_by_tool.values())

    return {
        "conversation_id": conversation_id,
        "terminal_status": str(result_obj.get("status") or ""),
        "denied_actions_count": denied_count,
        "response_text": resp_text,
        "duration_seconds": float(result_obj.get("duration_seconds") or 0.0),
        "num_turns": int(result_obj.get("num_turns") or 0),
        "llm_steps": llm_steps,
        "input_tokens": input_tokens,
        "cache_read_tokens": cache_read_tokens,
        "cumulative_input": cumulative_input,
        "cache_hit_ratio": cache_hit_ratio,
        "output_tokens": output_tokens,
        "thinking_tokens": thinking_tokens,
        "total_tokens": total_tokens,
        "init_has_mcp_tool": "call_mcp_tool" in init_tools,
        "raw_call_1_tool": raw_call_1["tool_name"] if raw_call_1 else None,
        "call_1_tool": call_1["tool_name"] if call_1 else None,
        "call_1_is_ontograph": bool(call_1["is_ontograph"]) if call_1 else False,
        "mcp_schema_reads": mcp_schema_reads,
        "mcp_calls_total": mcp_calls_total,
        "mcp_calls_by_tool": mcp_by_tool,
        "mcp_payload_bytes": mcp_payload_bytes,
        "mcp_error_count": mcp_error_count,
        "first_mcp_error": first_mcp_error,
        "active_rankers": active_rankers,
        "native_calls_total": native_calls_total,
        "native_calls_by_tool": native_by_tool,
        "tool_calls_seq": tool_calls_seq,
        "event_count": len(events),
    }


def _build_prompt(base_prompt: str, arm: str) -> str:
    base = base_prompt.strip()
    if arm == "guided":
        return f"{base}\n\nuse ontograph mcp"
    return base


def _stat_block(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0, "mean": None, "median": None, "min": None, "max": None}
    return {
        "n": len(values),
        "mean": round(float(statistics.mean(values)), 3),
        "median": round(float(statistics.median(values)), 3),
        "min": round(float(min(values)), 3),
        "max": round(float(max(values)), 3),
    }


def _delta_pct(base_val: float | None, arm_val: float | None) -> float | None:
    if base_val is None or arm_val is None or base_val == 0:
        return None
    return round((arm_val - base_val) / base_val * 100.0, 2)


_SUMMARY_METRICS: tuple[str, ...] = (
    "input_tokens",
    "cache_read_tokens",
    "cumulative_input",
    "cache_hit_ratio",
    "output_tokens",
    "thinking_tokens",
    "total_tokens",
    "num_turns",
    "llm_steps",
    "duration_seconds",
    "native_calls_total",
    "mcp_schema_reads",
    "mcp_calls_total",
    "mcp_payload_bytes",
    "correctness_score",
)


def _summarize_runs_3arm(runs: list[dict[str, Any]], arms: tuple[str, ...]) -> dict[str, Any]:
    task_ids = sorted({str(r["task_id"]) for r in runs if r.get("task_id")})

    def _agg_slice(slice_runs: list[dict[str, Any]]) -> dict[str, Any]:
        by_arm: dict[str, Any] = {}
        for arm in arms:
            ok = [r for r in slice_runs if r.get("arm") == arm and r.get("status") == "OK"]
            m_map = {
                m: _stat_block([float(r[m]) for r in ok if r.get(m) is not None])
                for m in _SUMMARY_METRICS
            }
            call1_hits = sum(1 for r in ok if r.get("call_1_is_ontograph"))
            m_map["call_1_adoption_rate"] = round(call1_hits / len(ok), 4) if ok else None
            m_map["runs_ok"] = len(ok)
            m_map["runs_total"] = sum(1 for r in slice_runs if r.get("arm") == arm)
            by_arm[arm] = m_map

        deltas: dict[str, dict[str, float | None]] = {}
        base_map = by_arm.get("baseline", {})
        for arm in arms:
            if arm == "baseline":
                continue
            deltas[arm] = {
                m: _delta_pct(
                    base_map.get(m, {}).get("mean") if isinstance(base_map.get(m), dict) else None,
                    by_arm[arm][m]["mean"],
                )
                for m in _SUMMARY_METRICS
            }
        return {"by_arm": by_arm, "delta_pct_vs_baseline": deltas}

    per_task = {tid: _agg_slice([r for r in runs if r.get("task_id") == tid]) for tid in task_ids}
    # Equal-weighted across tasks: average each task's arm mean so unbalanced tasks never dominate.
    overall_by_arm: dict[str, Any] = {}
    for arm in arms:
        arm_tasks = [per_task[tid]["by_arm"][arm] for tid in task_ids]
        ok_runs = [r for r in runs if r.get("arm") == arm and r.get("status") == "OK"]
        eq_map: dict[str, Any] = {}
        for m in _SUMMARY_METRICS:
            t_means = [float(t[m]["mean"]) for t in arm_tasks if t[m]["mean"] is not None]
            raw_vals = [float(r[m]) for r in ok_runs if r.get(m) is not None]
            eq_map[m] = {
                "n": len(raw_vals),
                "mean": round(float(statistics.mean(t_means)), 3) if t_means else None,
                "median": round(float(statistics.median(raw_vals)), 3) if raw_vals else None,
                "min": round(float(min(raw_vals)), 3) if raw_vals else None,
                "max": round(float(max(raw_vals)), 3) if raw_vals else None,
            }
        eq_map["call_1_adoption_rate"] = (
            round(sum(1 for r in ok_runs if r.get("call_1_is_ontograph")) / len(ok_runs), 4)
            if ok_runs
            else None
        )
        eq_map["runs_ok"] = len(ok_runs)
        eq_map["runs_total"] = sum(1 for r in runs if r.get("arm") == arm)
        overall_by_arm[arm] = eq_map

    overall_deltas: dict[str, dict[str, float | None]] = {}
    for arm in arms:
        if arm == "baseline":
            continue
        overall_deltas[arm] = {
            m: _delta_pct(overall_by_arm["baseline"][m]["mean"], overall_by_arm[arm][m]["mean"])
            for m in _SUMMARY_METRICS
        }

    # Also compute harness pairwise aggregations reusing eval/phase05e_harness.py.
    def _to_5e(target_arm: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for r in runs:
            if r.get("arm") not in ("baseline", target_arm):
                continue
            out.append(
                {
                    "task_id": r["task_id"],
                    "category": r.get("category", "bug_localization"),
                    "arm": "without_ontograph" if r["arm"] == "baseline" else "with_ontograph",
                    "status": r["status"],
                    "correctness_score": r.get("correctness_score"),
                    "fresh_input_tokens": r.get("input_tokens"),
                    "cached_input_tokens": r.get("cache_read_tokens"),
                    "total_input_tokens": r.get("cumulative_input"),
                    "output_tokens": r.get("output_tokens"),
                    "execution_wall_s": r.get("duration_seconds"),
                    "mcp_calls_total": r.get("mcp_calls_total"),
                    "native_tool_calls_total": r.get("native_calls_total"),
                    "duplicate_evidence_count": 0,
                    "baseline_zero_ontograph_verified": (
                        r.get("mcp_calls_total", 0) == 0 if r["arm"] == "baseline" else None
                    ),
                    "snapshot_unchanged": True,
                }
            )
        return out

    pairwise_5e = {}
    for other in arms:
        if other != "baseline":
            pairwise_5e[f"{other}_vs_baseline"] = aggregate_runs(_to_5e(other))

    return {
        "overall_equal_weighted": {
            "by_arm": overall_by_arm,
            "delta_pct_vs_baseline": overall_deltas,
        },
        "per_task": per_task,
        "harness_5e_pairwise": pairwise_5e,
    }


def _fmt_cell(block: dict[str, Any], delta: float | None = None, is_pct: bool = False) -> str:
    if block.get("mean") is None:
        return "—"
    mean = block["mean"]
    med = block["median"]
    mn = block["min"]
    mx = block["max"]
    if is_pct:
        s = f"{mean:.3f} (med {med:.3f}, {mn:.3f}–{mx:.3f})"
    elif abs(mean) >= 100:
        s = f"{mean:,.0f} (med {med:,.0f}, {mn:,.0f}–{mx:,.0f})"
    else:
        s = f"{mean:.2f} (med {med:.2f}, {mn:.2f}–{mx:.2f})"
    if delta is not None:
        s += f" [`{delta:+.1f}%`]"
    return s


def _render_markdown(
    summary: dict[str, Any],
    runs: list[dict[str, Any]],
    arms: tuple[str, ...],
    meta: dict[str, Any],
) -> str:
    repo_label = str(meta.get("repo_label") or Path(str(meta["workspace"])).name)
    schema_bytes = int(meta.get("mcp_schema_overhead_bytes", MCP_SCHEMA_OVERHEAD_BYTES))
    lines = [
        f"# Blind `{repo_label}` Headless `agy` A/B Benchmark Report",
        "",
        f"- **Generated:** `{meta['generated_at']}`",
        f"- **Model:** `{meta['model']}` "
        "(`--mode plan --output-format stream-json --no-server --disable-slash-commands`)",
        f"- **Target workspace:** `{meta['workspace']}` "
        f"(`.git` stripped: `{meta['git_stripped']}`)",
        f"- **OntoGraph commit / binary:** `{meta['ontograph_commit']}` / "
        f"`{meta['ontograph_bin']}`",
        f"- **OntoGraph profile / wire / budget / rules:** "
        f"`{meta.get('tool_profile', 'full')}` / `{meta.get('wire_format', 'json')}` / "
        f"`{meta.get('budget', 'balanced')}` / "
        f"rules=`{meta.get('install_rules_for_assisted', False)}`",
        f"- **OntoGraph MCP schema overhead (deterministic):** `{schema_bytes:,} B`",
        f"- **Runs completed:** `{meta['ok_runs']}/{meta['planned_runs']}` "
        f"(stopped on quota: `{meta['stopped_on_quota']}`)",
    ]
    if meta.get("indexing_metrics"):
        im = meta["indexing_metrics"]
        lines.extend(
            [
                f"- **{repo_label} cold index:** `{im.get('cold_index_ms', '—')} ms`, "
                f"files=`{im.get('indexed_files', '—')}`, nodes=`{im.get('nodes', '—')}`, "
                f"edges=`{im.get('edges', '—')}`, call_edges=`{im.get('call_edges', '—')}`, "
                f"RSS=`{im.get('vm_rss_mib', '—')} MiB`, "
                f"`torch_imported={im.get('torch_imported', '—')}`",
            ]
        )

    def _emit_table(title: str, group: dict[str, Any]) -> None:
        header = "| Metric | " + " | ".join(f"`{a}`" for a in arms) + " |"
        sep = "|---|" + "|".join("---:" for _ in arms) + "|"
        lines.extend(["", f"## {title}", "", header, sep])
        by_arm = group["by_arm"]
        deltas = group["delta_pct_vs_baseline"]
        for m in _SUMMARY_METRICS:
            is_pct = m in ("cache_hit_ratio", "correctness_score")
            cells = []
            for a in arms:
                d = None if a == "baseline" else deltas.get(a, {}).get(m)
                cells.append(_fmt_cell(by_arm[a][m], d, is_pct=is_pct))
            lines.append(f"| `{m}` | " + " | ".join(cells) + " |")
        c1_cells = [
            f"{by_arm[a]['call_1_adoption_rate'] * 100:.1f}%"
            if by_arm[a]["call_1_adoption_rate"] is not None
            else "—"
            for a in arms
        ]
        lines.append("| `call_1_adoption_rate` | " + " | ".join(c1_cells) + " |")
        n_cells = [f"{by_arm[a]['runs_ok']}/{by_arm[a]['runs_total']}" for a in arms]
        lines.append("| `runs_ok` | " + " | ".join(n_cells) + " |")

    _emit_table("Overall (Equal-Weighted Across Tasks)", summary["overall_equal_weighted"])
    for tid, tgroup in summary["per_task"].items():
        _emit_table(f"Task: `{tid}`", tgroup)

    lines.extend(["", "## Honest Notes & Per-Run Breakdown", ""])
    ov_by = summary["overall_equal_weighted"]["by_arm"]
    if "unguided" in ov_by and ov_by["unguided"]["runs_ok"]:
        rate = ov_by["unguided"]["call_1_adoption_rate"] or 0.0
        lines.append(
            f"- **Unguided Call-1 OntoGraph adoption:** `{rate * 100:.1f}%` "
            f"({int(round(rate * ov_by['unguided']['runs_ok']))}/"
            f"{ov_by['unguided']['runs_ok']} runs)."
        )
    for tid, tgroup in summary["per_task"].items():
        d_map = tgroup["delta_pct_vs_baseline"]
        for arm in arms:
            if arm == "baseline":
                continue
            dc = d_map.get(arm, {}).get("cumulative_input")
            dt = d_map.get(arm, {}).get("duration_seconds")
            if dc is not None and dc > 0:
                lines.append(
                    f"- **`{tid}` / `{arm}` regression on `cumulative_input`:** "
                    f"`{dc:+.1f}%` vs baseline."
                )
            if dt is not None and dt > 0:
                lines.append(
                    f"- **`{tid}` / `{arm}` slower on `duration_seconds`:** "
                    f"`{dt:+.1f}%` vs baseline."
                )
    base_leaks = [r for r in runs if r.get("arm") == "baseline" and r.get("mcp_calls_total", 0) > 0]
    if base_leaks:
        lines.append(f"- **WARNING:** `{len(base_leaks)}` baseline run(s) invoked OntoGraph!")
    lines.extend(
        [
            "",
            "| Task | Arm | Rep | Status | Fresh In | Cached In | Cumul In | Output | Think | "
            "Turns | Sec | Call-1 | Native | MCP | Score |",
            "|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|",
        ]
    )
    for r in runs:
        lines.append(
            f"| `{r['task_id']}` | `{r['arm']}` | {r['repeat']} | `{r['status']}` | "
            f"{r.get('input_tokens', 0):,} | {r.get('cache_read_tokens', 0):,} | "
            f"{r.get('cumulative_input', 0):,} | {r.get('output_tokens', 0):,} | "
            f"{r.get('thinking_tokens', 0):,} | {r.get('num_turns', 0)} | "
            f"{r.get('duration_seconds', 0.0):.1f} | `{r.get('call_1_tool')}` | "
            f"{r.get('native_calls_total', 0)} | {r.get('mcp_calls_total', 0)} | "
            f"{r.get('correctness_score', 0.0):.3f} |"
        )
    return "\n".join(lines) + "\n"


def _save_outputs(
    out_dir: Path,
    runs: list[dict[str, Any]],
    arms: tuple[str, ...],
    meta: dict[str, Any],
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = _summarize_runs_3arm(runs, arms)
    payload = {"meta": meta, "summary": summary, "runs": runs}
    (out_dir / "summary.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    report_name = str(meta.get("report_name") or "ab_report.md")
    (out_dir / report_name).write_text(
        _render_markdown(summary, runs, arms, meta), encoding="utf-8"
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Run blind headless agy A/B benchmark")
    parser.add_argument("--tasks", required=True, type=Path)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--arms", default="baseline,guided,unguided")
    parser.add_argument("--task-ids", default="")
    parser.add_argument("--timeout-s", type=int, default=DEFAULT_TIMEOUT_S)
    parser.add_argument("--ontograph-bin", default=str(REPO_ROOT / ".venv/bin/ontograph"))
    parser.add_argument("--allowed-root", type=Path, default=None)
    parser.add_argument("--bug-mode", default="auto")
    parser.add_argument("--budget", default="balanced")
    parser.add_argument("--server-name", default=DEFAULT_MCP_SERVER_NAME)
    parser.add_argument("--indexing-metrics-json", type=Path, default=None)
    parser.add_argument("--skip-permissions", action="store_true")
    parser.add_argument("--wire-format", choices=("json", "markdown"), default="markdown")
    parser.add_argument("--tool-profile", choices=("full", "compact"), default="compact")
    parser.add_argument("--install-rules-for-assisted", action="store_true")
    parser.add_argument("--report-name", default="ab_report.md")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()

    workspace = args.workspace.resolve()
    if not workspace.is_dir():
        raise SystemExit(f"Workspace does not exist: {workspace}")
    tasks_path = args.tasks.resolve()
    if not check_rubric_outside_workspace(tasks_path, workspace):
        raise SystemExit("Task/rubric manifest must be outside target workspace!")

    raw_tasks = json.loads(tasks_path.read_text(encoding="utf-8"))
    all_tasks = list(raw_tasks.get("tasks", []))
    filter_ids = {s.strip() for s in args.task_ids.split(",") if s.strip()}
    tasks = [t for t in all_tasks if not filter_ids or t["id"] in filter_ids]
    if not tasks:
        raise SystemExit("No matching tasks selected.")

    weights, rubrics = load_rubrics(tasks_path)
    arms = tuple(a.strip() for a in args.arms.split(",") if a.strip())
    for a in arms:
        if a not in ARMS_ORDER:
            raise SystemExit(f"Unknown arm: {a}")

    out_dir = args.out_dir.resolve()
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    git_head = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    idx_metrics = (
        json.loads(args.indexing_metrics_json.read_text(encoding="utf-8"))
        if args.indexing_metrics_json and args.indexing_metrics_json.is_file()
        else None
    )
    allowed_root = (args.allowed_root or workspace.parent).resolve()

    orig_mcp = _snapshot_mcp_config(args.server_name)
    runs: list[dict[str, Any]] = []
    completed_keys: set[tuple[str, str, int]] = set()
    summary_path = out_dir / "summary.json"
    if args.resume and summary_path.is_file():
        try:
            prev = json.loads(summary_path.read_text(encoding="utf-8"))
            for prev_run in prev.get("runs", []):
                if isinstance(prev_run, dict) and prev_run.get("status") == "OK":
                    runs.append(prev_run)
                    completed_keys.add(
                        (
                            str(prev_run.get("task_id", "")),
                            str(prev_run.get("arm", "")),
                            int(prev_run.get("repeat", 0)),
                        )
                    )
        except (OSError, json.JSONDecodeError, ValueError):
            runs = []
            completed_keys = set()
    planned = len(tasks) * len(arms) * args.repeats
    stopped_on_quota = False
    schema_overhead_bytes = (
        MCP_SCHEMA_OVERHEAD_BYTES_COMPACT
        if args.tool_profile == "compact"
        else MCP_SCHEMA_OVERHEAD_BYTES_FULL
    )
    repo_label = str(raw_tasks.get("repo_label") or raw_tasks.get("repo") or workspace.name)
    meta: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "repo_label": repo_label,
        "report_name": args.report_name,
        "model": args.model,
        "workspace": str(workspace),
        "git_stripped": not (workspace / ".git").exists(),
        "ontograph_commit": git_head,
        "ontograph_bin": args.ontograph_bin,
        "allowed_root": str(allowed_root),
        "bug_mode": args.bug_mode,
        "budget": args.budget,
        "wire_format": args.wire_format,
        "tool_profile": args.tool_profile,
        "install_rules_for_assisted": bool(args.install_rules_for_assisted),
        "timeout_s": args.timeout_s,
        "skip_permissions": bool(args.skip_permissions),
        "repeats": args.repeats,
        "arms": list(arms),
        "planned_runs": planned,
        "ok_runs": 0,
        "stopped_on_quota": False,
        "mcp_schema_overhead_bytes": schema_overhead_bytes,
        "indexing_metrics": idx_metrics,
    }

    rules_path = workspace / "GEMINI.md"
    had_rules_before = rules_path.exists()
    orig_rules_text = rules_path.read_text(encoding="utf-8") if had_rules_before else None

    try:
        _configure_ontograph_for_bench(
            args.server_name,
            args.ontograph_bin,
            allowed_root,
            args.bug_mode,
            args.budget,
            wire_format=args.wire_format,
            tool_profile=args.tool_profile,
        )
        run_no = 0
        for rep in range(1, args.repeats + 1):
            for task in tasks:
                tid = str(task["id"])
                rubric = rubrics.get(tid, {})
                for arm in arms:
                    run_no += 1
                    if (tid, arm, rep) in completed_keys:
                        print(
                            f"[{run_no}/{planned}] task={tid} arm={arm} rep={rep} "
                            "(resumed: already OK, skipping)",
                            flush=True,
                        )
                        continue
                    _set_mcp_enabled(args.server_name, arm != "baseline")
                    if args.install_rules_for_assisted:
                        if arm != "baseline":
                            from ontograph.mcp.client_configs import generate_ide_rules

                            rules_obj = generate_ide_rules(
                                "antigravity", server_name=args.server_name
                            )
                            rules_path.write_text(rules_obj.content, encoding="utf-8")
                        else:
                            if had_rules_before and orig_rules_text is not None:
                                rules_path.write_text(orig_rules_text, encoding="utf-8")
                            elif rules_path.exists():
                                rules_path.unlink()
                    prompt = _build_prompt(str(task["prompt"]), arm)
                    cmd = [
                        "agy",
                        "-p",
                        prompt,
                        "--model",
                        args.model,
                        "--mode",
                        "plan",
                        "--output-format",
                        "stream-json",
                        "--no-server",
                        "--disable-slash-commands",
                        "--print-timeout",
                        f"{args.timeout_s}s",
                    ]
                    if args.skip_permissions:
                        cmd.append("--dangerously-skip-permissions")

                    print(
                        f"[{run_no}/{planned}] task={tid} arm={arm} rep={rep} ...",
                        flush=True,
                    )
                    t0 = time.perf_counter()
                    proc_rc = -1
                    stdout_s = ""
                    stderr_s = ""
                    timed_out = False
                    try:
                        proc = subprocess.run(
                            cmd,
                            cwd=str(workspace),
                            capture_output=True,
                            text=True,
                            check=False,
                            timeout=args.timeout_s + 45,
                            env={**os.environ},
                        )
                        proc_rc = proc.returncode
                        stdout_s = proc.stdout
                        stderr_s = proc.stderr
                    except subprocess.TimeoutExpired as exc:
                        timed_out = True
                        stdout_s = (
                            exc.stdout.decode("utf-8", "replace")
                            if isinstance(exc.stdout, bytes)
                            else (exc.stdout or "")
                        )
                        stderr_s = (
                            exc.stderr.decode("utf-8", "replace")
                            if isinstance(exc.stderr, bytes)
                            else (exc.stderr or "")
                        )
                    wall_s = round(time.perf_counter() - t0, 3)

                    raw_file = raw_dir / f"{tid}__{arm}__r{rep}.ndjson"
                    raw_file.write_text(stdout_s, encoding="utf-8")
                    if stderr_s.strip():
                        (raw_dir / f"{tid}__{arm}__r{rep}.stderr.txt").write_text(
                            stderr_s, encoding="utf-8"
                        )

                    parsed = parse_stream_json(stdout_s)
                    scored = score_response(parsed["response_text"], rubric, weights)
                    is_quota = proc_rc == 3 or (
                        proc_rc != 0 and bool(_QUOTA_RE.search(stderr_s + "\n" + stdout_s[-2000:]))
                    )
                    if timed_out:
                        status = "TIMEOUT"
                    elif is_quota:
                        status = "QUOTA_EXHAUSTED"
                    elif (
                        proc_rc == 0
                        and parsed["terminal_status"] == "SUCCESS"
                        and parsed["denied_actions_count"] == 0
                        and bool(parsed["response_text"].strip())
                    ):
                        status = "OK"
                    elif parsed["denied_actions_count"] > 0:
                        status = f"PERMISSION_DENIED_{parsed['denied_actions_count']}"
                    else:
                        status = f"ERROR_RC{proc_rc}_{parsed['terminal_status'] or 'NONE'}"

                    rec = {
                        "task_id": tid,
                        "category": str(task.get("category", "bug_localization")),
                        "arm": arm,
                        "repeat": rep,
                        "status": status,
                        "exit_code": proc_rc,
                        "wall_seconds": wall_s,
                        "raw_ndjson": str(raw_file),
                        "stderr_tail": stderr_s.strip()[-300:] if stderr_s.strip() else "",
                        **{k: v for k, v in parsed.items() if k != "response_text"},
                        "response_preview": parsed["response_text"][:500],
                        **scored,
                    }
                    runs.append(rec)
                    meta["ok_runs"] = sum(1 for r in runs if r["status"] == "OK")
                    meta["generated_at"] = datetime.now(UTC).isoformat()
                    print(
                        f"  -> {status} in={rec['input_tokens']:,} "
                        f"cache={rec['cache_read_tokens']:,} "
                        f"out={rec['output_tokens']:,} think={rec['thinking_tokens']:,} "
                        f"steps={rec['llm_steps']} dur={rec['duration_seconds']:.1f}s "
                        f"c1={rec['call_1_tool']} nat={rec['native_calls_total']} "
                        f"sch={rec['mcp_schema_reads']} mcp={rec['mcp_calls_total']} "
                        f"err={rec['mcp_error_count']} rk={rec['active_rankers']} "
                        f"score={rec['correctness_score']:.3f}",
                        flush=True,
                    )
                    _save_outputs(out_dir, runs, arms, meta)
                    if is_quota:
                        stopped_on_quota = True
                        meta["stopped_on_quota"] = True
                        _save_outputs(out_dir, runs, arms, meta)
                        print(
                            "Quota exhausted (exit_code=3 / quota error); stopping cleanly.",
                            flush=True,
                        )
                        return 3
    finally:
        if args.install_rules_for_assisted:
            if had_rules_before and orig_rules_text is not None:
                rules_path.write_text(orig_rules_text, encoding="utf-8")
            elif rules_path.exists():
                rules_path.unlink()
        _restore_mcp_config(args.server_name, orig_mcp)

    _save_outputs(out_dir, runs, arms, meta)
    print(f"Saved report to {out_dir / args.report_name}", flush=True)
    return 0 if not stopped_on_quota else 3


if __name__ == "__main__":
    raise SystemExit(main())
