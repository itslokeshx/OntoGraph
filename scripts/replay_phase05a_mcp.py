#!/usr/bin/env python3
"""Deterministic replay harness for recorded OpenCode MCP sessions (Phase 5A).

Extracts native `tools.ontograph.*(...)` calls directly from a recorded OpenCode v2
session JSON, records baseline metrics from the session output, and replays those calls
against the current in-process `MCPAppState` handlers without reusing any stale opaque
expansion handles (every handle is mapped by `(source_call_idx, slot)` to the freshly
issued token returned during replay).

The session JSON is treated strictly as a debugging/regression replay fixture — no
filenames, symbols, queries, or expected answers are hardcoded in production code.
"""

from __future__ import annotations

import argparse
import json
import re
import resource
import sys
import time
from pathlib import Path
from typing import Any

from ontograph.config import default_workspace_cache_dir
from ontograph.context_packing.budget import estimate_tokens_conservative, serialize_compact_json
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import (
    handle_expand_context,
    handle_find_symbol,
    handle_get_codebase_context,
    handle_get_index_status,
    handle_get_task_context,
    handle_locate_bug,
    handle_trace_dependencies,
)
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import (
    CodebaseContextArgs,
    ExpandContextArgs,
    FindSymbolArgs,
    IndexStatusArgs,
    LocateBugArgs,
    TaskContextArgs,
    TraceDependenciesArgs,
)

DEFAULT_SESSION = Path(
    "/home/loki/Desktop/tags-leaking-across-organizations-withworked.json"
)
DEFAULT_WORKSPACE = Path(
    "/home/loki/Desktop/testing/ontograph_500k_suite/aegis-cloud"
)
DEFAULT_OUT = Path("reports/phase05/phase05a_replay.json")

_CALL_RE = re.compile(
    r'tools(?:\.ontograph|\["ontograph"\])\.([a-z_]+)\(\s*(\{[\s\S]*?\})\s*\)'
)
_JS_KEY_RE = re.compile(r'([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:')
_KNOWN_ARG_KEYS: dict[str, frozenset[str]] = {
    "get_codebase_context": frozenset(CodebaseContextArgs.model_fields.keys()),
    "get_task_context": frozenset(TaskContextArgs.model_fields.keys()),
    "locate_bug": frozenset(LocateBugArgs.model_fields.keys()),
    "find_symbol": frozenset(FindSymbolArgs.model_fields.keys()),
    "trace_dependencies": frozenset(TraceDependenciesArgs.model_fields.keys()),
    "expand_context": frozenset(ExpandContextArgs.model_fields.keys()),
    "get_index_status": frozenset(IndexStatusArgs.model_fields.keys()),
}


def _parse_js_object(raw: str) -> dict[str, Any]:
    """Parse a simple JS object literal from recorded OpenCode `execute` code."""
    s = raw.strip()
    # Quote bare JS identifiers at object-key positions without touching string contents.
    out: list[str] = []
    i = 0
    in_str = False
    quote = ""
    while i < len(s):
        ch = s[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < len(s):
                out.append(s[i + 1])
                i += 2
                continue
            if ch == quote:
                in_str = False
            i += 1
            continue
        if ch in ('"', "'"):
            in_str = True
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch in ("{", ","):
            out.append(ch)
            i += 1
            while i < len(s) and s[i].isspace():
                out.append(s[i])
                i += 1
            m = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\s*:", s[i:])
            if m:
                out.append(f'"{m.group(1)}":')
                i += m.end()
                continue
            continue
        out.append(ch)
        i += 1
    normalized = "".join(out)
    normalized = re.sub(r",\s*([}\]])", r"\1", normalized)
    obj = json.loads(normalized)
    if not isinstance(obj, dict):
        raise ValueError(f"Expected object literal, got {type(obj).__name__}")
    return obj


def _extract_session_calls(session_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    data = json.loads(session_path.read_text(encoding="utf-8"))
    info = data.get("info", {})
    calls: list[dict[str, Any]] = []
    emitted_slots: dict[str, tuple[int, str]] = {}

    for msg_idx, msg in enumerate(data.get("messages", [])):
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for blk in content:
            if not (isinstance(blk, dict) and blk.get("type") == "tool"):
                continue
            if blk.get("name") != "execute":
                continue
            code = str(blk.get("state", {}).get("input", {}).get("code", ""))
            matches = list(_CALL_RE.finditer(code))
            if not matches:
                continue
            raw_txt = "".join(
                c.get("text", "")
                for c in blk.get("state", {}).get("content", [])
                if isinstance(c, dict)
            )
            parsed_out = json.loads(raw_txt)
            if isinstance(parsed_out, dict):
                out_items = [
                    (v.get("value") if isinstance(v, dict) and "value" in v else v)
                    for v in parsed_out.values()
                ]
            elif isinstance(parsed_out, list):
                out_items = [
                    (v.get("value") if isinstance(v, dict) and "value" in v else v)
                    for v in parsed_out
                ]
            else:
                out_items = []
            tm = blk.get("time", {})
            batch_ms = (
                int(tm["completed"]) - int(tm["created"])
                if tm.get("completed") and tm.get("created")
                else None
            )
            for local_i, m in enumerate(matches):
                tool_name = m.group(1)
                args = _parse_js_object(m.group(2))
                rec_val = out_items[local_i] if local_i < len(out_items) else None
                rec_doc: dict[str, Any] = {}
                rec_status = "UNKNOWN"
                rec_reason: str | None = None
                rec_bytes = 0
                rec_est_tokens = 0
                if isinstance(rec_val, dict):
                    if rec_val.get("st"):
                        rec_doc = rec_val
                        rec_status = str(rec_val["st"])
                        rec_reason = str(rec_val["reason"]) if rec_val.get("reason") else None
                        tok = rec_val.get("tok", {}) if isinstance(rec_val.get("tok"), dict) else {}
                        raw_ser = serialize_compact_json(rec_val)
                        rec_bytes = int(tok.get("b") or len(raw_ser))
                        rec_est_tokens = int(tok.get("t") or estimate_tokens_conservative(raw_ser))
                    elif rec_val.get("status") == "rejected" or rec_val.get("reason"):
                        r_obj = rec_val.get("reason", {})
                        msg_s = (
                            str(r_obj.get("message", ""))
                            if isinstance(r_obj, dict)
                            else str(r_obj)
                        )
                        try:
                            inner = json.loads(msg_s)
                            if isinstance(inner, dict):
                                rec_doc = inner
                                rec_status = str(inner.get("st", "ERROR"))
                                rec_reason = (
                                    str(inner["reason"]) if inner.get("reason") else None
                                )
                                tok = (
                                    inner.get("tok", {})
                                    if isinstance(inner.get("tok"), dict)
                                    else {}
                                )
                                inner_ser = serialize_compact_json(inner)
                                rec_bytes = int(tok.get("b") or len(inner_ser))
                                rec_est_tokens = int(
                                    tok.get("t") or estimate_tokens_conservative(inner_ser)
                                )
                        except json.JSONDecodeError:
                            rec_status = "ERROR"
                            rec_reason = msg_s[:160]
                call_idx = len(calls)
                handle_source: tuple[int, str] | None = None
                if tool_name == "expand_context" and isinstance(args.get("handle"), str):
                    handle_source = emitted_slots.get(args["handle"])
                # Record emitted handle slots from the baseline response.
                if rec_doc:
                    for it in rec_doc.get("items", []):
                        if isinstance(it, dict) and isinstance(it.get("exp"), str):
                            emitted_slots[it["exp"]] = (call_idx, f"item:{it.get('rk')}")
                    for ci, htok in enumerate(rec_doc.get("cont", [])):
                        if isinstance(htok, str):
                            emitted_slots[htok] = (call_idx, f"cont:{ci}")
                calls.append(
                    {
                        "idx": call_idx,
                        "msg_idx": msg_idx,
                        "batch_ms": batch_ms,
                        "tool": tool_name,
                        "args": args,
                        "handle_source": list(handle_source) if handle_source else None,
                        "recorded_status": rec_status,
                        "recorded_reason": rec_reason,
                        "recorded_bytes": rec_bytes,
                        "recorded_est_tokens": rec_est_tokens,
                        "recorded_doc": rec_doc,
                    }
                )
    return info, calls


def _count_trace_metrics(doc: dict[str, Any]) -> dict[str, Any]:
    if doc.get("type") != "dependency_trace":
        return {}
    edges = doc.get("edges", []) if isinstance(doc.get("edges"), list) else []
    cont_edges = sum(
        1 for e in edges if isinstance(e, list) and len(e) >= 3 and "CONTAINS" in str(e[2])
    )
    root_fanout = sum(
        1
        for e in edges
        if isinstance(e, list)
        and len(e) >= 4
        and (str(e[0]) in ("pkg:.", ".") or str(e[3]) in ("pkg:.", "."))
    )
    cycles = doc.get("cycles", []) if isinstance(doc.get("cycles"), list) else []
    false_cycles = sum(
        1
        for cy in cycles
        if isinstance(cy, list)
        and len(cy) == 3
        and cy[0] == cy[2]
        and (
            str(cy[0]).startswith("pkg:")
            or str(cy[1]).startswith("pkg:")
            or str(cy[0]).startswith("file:")
        )
    )
    return {
        "edge_count": len(edges),
        "containment_edges": cont_edges,
        "root_fanout_edges": root_fanout,
        "cycles_count": len(cycles),
        "inverse_or_containment_cycles": false_cycles,
    }


def _top_ranked_path(doc: dict[str, Any]) -> str | None:
    items = doc.get("items")
    paths = doc.get("paths")
    if isinstance(items, list) and items and isinstance(items[0], dict):
        p_ref = items[0].get("p")
        if isinstance(p_ref, int) and isinstance(paths, list) and 0 <= p_ref < len(paths):
            return str(paths[p_ref])
        if isinstance(p_ref, str):
            return p_ref
    return None


def _dispatch(state: MCPAppState, tool: str, args_raw: dict[str, Any]) -> Any:
    if tool == "get_codebase_context":
        return handle_get_codebase_context(state, CodebaseContextArgs.model_validate(args_raw))
    if tool == "get_task_context":
        return handle_get_task_context(state, TaskContextArgs.model_validate(args_raw))
    if tool == "locate_bug":
        return handle_locate_bug(state, LocateBugArgs.model_validate(args_raw))
    if tool == "find_symbol":
        return handle_find_symbol(state, FindSymbolArgs.model_validate(args_raw))
    if tool == "trace_dependencies":
        return handle_trace_dependencies(state, TraceDependenciesArgs.model_validate(args_raw))
    if tool == "expand_context":
        return handle_expand_context(state, ExpandContextArgs.model_validate(args_raw))
    if tool == "get_index_status":
        return handle_get_index_status(state, IndexStatusArgs.model_validate(args_raw))
    raise ValueError(f"Unknown tool: {tool}")


def _current_rss_mib() -> float:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024.0, 2)
    except OSError:
        pass
    return 0.0


def _run_replay(
    calls: list[dict[str, Any]],
    workspace: Path,
    cache_dir: Path,
    *,
    budget_override: str | None,
    bug_mode: str,
) -> dict[str, Any]:
    state = MCPAppState(
        MCPServerConfig(
            workspace=workspace,
            cache_dir=cache_dir,
            default_bug_mode=bug_mode,
            default_budget="balanced",
        )
    )
    issued_slots: dict[tuple[int, str], str] = {}
    # Also track per-call target-path / kind maps in case replayed ranking slightly reorders cont.
    call_file_handles: dict[int, dict[str, str]] = {}
    call_kind_handles: dict[int, list[str]] = {}
    results: list[dict[str, Any]] = []
    t_all0 = time.perf_counter()

    try:
        for c in calls:
            idx = int(c["idx"])
            tool = str(c["tool"])
            args = dict(c["args"])
            stripped: list[str] = []
            allowed = _KNOWN_ARG_KEYS[tool]
            for k in sorted(set(args.keys()) - allowed):
                stripped.append(k)
                args.pop(k, None)
            if budget_override == "default":
                args.pop("budget", None)
            elif budget_override is not None:
                args["budget"] = budget_override

            handle_note = ""
            if tool == "expand_context":
                src = c.get("handle_source")
                rec_doc = c.get("recorded_doc", {})
                rec_key = rec_doc.get("key") if isinstance(rec_doc, dict) else None
                rec_kind = rec_doc.get("kind") if isinstance(rec_doc, dict) else None
                if isinstance(src, list) and len(src) == 2:
                    s_idx, s_slot = int(src[0]), str(src[1])
                    new_tok = issued_slots.get((s_idx, s_slot))
                    # Fallback strictly within the same parent call by matching target file/kind.
                    if new_tok is None and isinstance(rec_key, str):
                        new_tok = call_file_handles.get(s_idx, {}).get(rec_key)
                        if new_tok is not None:
                            handle_note = "matched_same_call_by_target_path"
                    if new_tok is None and isinstance(rec_kind, str):
                        cands = call_kind_handles.get(s_idx, [])
                        if cands:
                            new_tok = cands[0]
                            handle_note = "matched_same_call_by_slot_fallback"
                    if new_tok is not None:
                        args["handle"] = new_tok
                        if not handle_note:
                            handle_note = f"fresh_slot:{s_idx}:{s_slot}"
                    else:
                        handle_note = "unmapped_recorded_handle"
                else:
                    handle_note = "no_recorded_parent_slot"

            t0 = time.perf_counter()
            res = _dispatch(state, tool, args)
            dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            doc = (
                dict(res.structured_content)
                if res.structured_content is not None
                else json.loads(res.content[0].text)
            )
            raw = serialize_compact_json(doc)
            tok = doc.get("tok", {}) if isinstance(doc.get("tok"), dict) else {}
            st = str(doc.get("st", "UNKNOWN"))

            # Record freshly issued opaque handles by slot and target identity.
            file_map: dict[str, str] = {}
            paths = doc.get("paths") if isinstance(doc.get("paths"), list) else []
            for it in doc.get("items", []) if isinstance(doc.get("items"), list) else []:
                if isinstance(it, dict) and isinstance(it.get("exp"), str):
                    issued_slots[(idx, f"item:{it.get('rk')}")] = it["exp"]
                    p_ref = it.get("p")
                    if isinstance(p_ref, int) and 0 <= p_ref < len(paths):
                        file_map[str(paths[p_ref])] = it["exp"]
            cont_list = doc.get("cont", []) if isinstance(doc.get("cont"), list) else []
            for ci, htok in enumerate(cont_list):
                if isinstance(htok, str):
                    issued_slots[(idx, f"cont:{ci}")] = htok
            # Also map bug_localization paths[:len(cont)] -> cont handles for slot matching.
            if doc.get("type") == "bug_localization":
                for ci, htok in enumerate(cont_list):
                    if ci < len(paths) and isinstance(htok, str):
                        file_map.setdefault(str(paths[ci]), htok)
            call_file_handles[idx] = file_map
            call_kind_handles[idx] = [t for t in cont_list if isinstance(t, str)]

            results.append(
                {
                    "idx": idx,
                    "tool": tool,
                    "status": st,
                    "is_error": bool(res.is_error),
                    "reason": doc.get("reason"),
                    "kind": doc.get("kind"),
                    "key": doc.get("key"),
                    "bytes": len(raw),
                    "est_tokens": int(tok.get("t", estimate_tokens_conservative(raw))),
                    "tok_b_exact": tok.get("b") == len(raw),
                    "tok_t_exact": tok.get("t") == estimate_tokens_conservative(raw),
                    "latency_ms": dt_ms,
                    "top_path": _top_ranked_path(doc),
                    "handle_note": handle_note or None,
                    "stripped_recorded_args": stripped or None,
                    "note": doc.get("note"),
                    "has_inline_excerpt": any(
                        isinstance(it, dict) and "ex" in it for it in doc.get("items", [])
                    )
                    if isinstance(doc.get("items"), list)
                    else False,
                    "trace": _count_trace_metrics(doc),
                }
            )
    finally:
        state.close()

    total_ms = round((time.perf_counter() - t_all0) * 1000.0, 2)
    peak_rss_mib = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)
    by_tool: dict[str, list[float]] = {}
    for r in results:
        by_tool.setdefault(r["tool"], []).append(float(r["latency_ms"]))
    per_tool_ms = {
        k: {
            "count": len(vs),
            "mean_ms": round(sum(vs) / len(vs), 2),
            "max_ms": round(max(vs), 2),
        }
        for k, vs in sorted(by_tool.items())
    }
    return {
        "budget_override": budget_override or "recorded",
        "bug_mode": bug_mode,
        "calls_total": len(results),
        "succeeded": sum(1 for r in results if r["status"] == "OK"),
        "failed": sum(1 for r in results if r["status"] != "OK"),
        "invalid_handle": sum(1 for r in results if r["status"] == "INVALID_HANDLE"),
        "not_found": sum(1 for r in results if r["status"] == "NOT_FOUND"),
        "total_bytes": sum(int(r["bytes"]) for r in results),
        "total_est_tokens": sum(int(r["est_tokens"]) for r in results),
        "all_tok_exact": all(r["tok_b_exact"] and r["tok_t_exact"] for r in results),
        "total_containment_edges": sum(
            int(r["trace"].get("containment_edges", 0)) for r in results
        ),
        "total_root_fanout_edges": sum(
            int(r["trace"].get("root_fanout_edges", 0)) for r in results
        ),
        "total_false_cycles": sum(
            int(r["trace"].get("inverse_or_containment_cycles", 0)) for r in results
        ),
        "trace_bytes": sum(
            int(r["bytes"]) for r in results if r["tool"] == "trace_dependencies"
        ),
        "trace_est_tokens": sum(
            int(r["est_tokens"]) for r in results if r["tool"] == "trace_dependencies"
        ),
        "total_replay_ms": total_ms,
        "steady_rss_mib": _current_rss_mib(),
        "peak_rss_mib": peak_rss_mib,
        "per_tool_latency": per_tool_ms,
        "calls": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replay recorded OpenCode MCP session.")
    parser.add_argument("--session", type=Path, default=DEFAULT_SESSION)
    parser.add_argument("--workspace", type=Path, default=DEFAULT_WORKSPACE)
    parser.add_argument("--cache-dir", type=Path, default=None)
    parser.add_argument("--bug-mode", default="light", choices=["light", "fast", "graph"])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    session_p = args.session.expanduser().resolve()
    ws_p = args.workspace.expanduser().resolve()
    cdir = args.cache_dir or default_workspace_cache_dir(ws_p)

    if not session_p.is_file():
        print(f"ERROR: session JSON not found: {session_p}", file=sys.stderr)
        return 2
    if not ws_p.is_dir():
        print(f"ERROR: workspace not found: {ws_p}", file=sys.stderr)
        return 2

    info, calls = _extract_session_calls(session_p)
    baseline_traces = [_count_trace_metrics(c["recorded_doc"]) for c in calls]
    baseline = {
        "session_path": str(session_p),
        "session_title": info.get("title"),
        "model": info.get("model"),
        "tokens_reported": info.get("tokens"),
        "duration_s": round(
            (int(info.get("time", {}).get("idle", 0)) - int(info.get("time", {}).get("busy", 0)))
            / 1000.0,
            2,
        ),
        "calls_total": len(calls),
        "succeeded": sum(1 for c in calls if c["recorded_status"] == "OK"),
        "failed": sum(1 for c in calls if c["recorded_status"] != "OK"),
        "invalid_handle": sum(1 for c in calls if c["recorded_status"] == "INVALID_HANDLE"),
        "not_found": sum(1 for c in calls if c["recorded_status"] == "NOT_FOUND"),
        "total_bytes": sum(int(c["recorded_bytes"]) for c in calls),
        "total_est_tokens": sum(int(c["recorded_est_tokens"]) for c in calls),
        "total_containment_edges": sum(int(t.get("containment_edges", 0)) for t in baseline_traces),
        "total_root_fanout_edges": sum(int(t.get("root_fanout_edges", 0)) for t in baseline_traces),
        "total_false_cycles": sum(
            int(t.get("inverse_or_containment_cycles", 0)) for t in baseline_traces
        ),
        "trace_bytes": sum(
            int(c["recorded_bytes"]) for c in calls if c["tool"] == "trace_dependencies"
        ),
        "trace_est_tokens": sum(
            int(c["recorded_est_tokens"]) for c in calls if c["tool"] == "trace_dependencies"
        ),
    }

    replay_recorded_budget = _run_replay(
        calls, ws_p, cdir, budget_override=None, bug_mode=args.bug_mode
    )
    replay_balanced_default = _run_replay(
        calls, ws_p, cdir, budget_override="default", bug_mode=args.bug_mode
    )

    report = {
        "schema_version": "ontograph-phase05a-replay-v1",
        "workspace": str(ws_p),
        "cache_dir": str(cdir),
        "note": (
            "Debugging replay fixture only — NOT an independent held-out evaluation. "
            "Bug localization ran in deterministic light mode (zero GNN claim)."
        ),
        "baseline_recorded": baseline,
        "replay_exact_recorded_args": replay_recorded_budget,
        "replay_progressive_balanced_default": replay_balanced_default,
        "deltas_exact_args": {
            "bytes_saved": baseline["total_bytes"] - replay_recorded_budget["total_bytes"],
            "bytes_reduction_pct": round(
                (
                    (baseline["total_bytes"] - replay_recorded_budget["total_bytes"])
                    / max(1, baseline["total_bytes"])
                )
                * 100.0,
                2,
            ),
            "trace_bytes_saved": (
                baseline["trace_bytes"] - replay_recorded_budget["trace_bytes"]
            ),
            "trace_bytes_reduction_pct": round(
                (
                    (baseline["trace_bytes"] - replay_recorded_budget["trace_bytes"])
                    / max(1, baseline["trace_bytes"])
                )
                * 100.0,
                2,
            ),
            "est_tokens_saved": (
                baseline["total_est_tokens"] - replay_recorded_budget["total_est_tokens"]
            ),
            "failures_before": baseline["failed"],
            "failures_after": replay_recorded_budget["failed"],
        },
        "deltas_balanced_default": {
            "bytes_saved": baseline["total_bytes"] - replay_balanced_default["total_bytes"],
            "bytes_reduction_pct": round(
                (
                    (baseline["total_bytes"] - replay_balanced_default["total_bytes"])
                    / max(1, baseline["total_bytes"])
                )
                * 100.0,
                2,
            ),
            "est_tokens_saved": (
                baseline["total_est_tokens"] - replay_balanced_default["total_est_tokens"]
            ),
        },
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    b_keys = (
        "calls_total",
        "succeeded",
        "failed",
        "total_bytes",
        "total_est_tokens",
        "trace_bytes",
        "total_containment_edges",
        "total_false_cycles",
    )
    a_keys = (
        "calls_total",
        "succeeded",
        "failed",
        "invalid_handle",
        "not_found",
        "total_bytes",
        "total_est_tokens",
        "trace_bytes",
        "total_containment_edges",
        "total_false_cycles",
        "total_replay_ms",
        "peak_rss_mib",
        "all_tok_exact",
    )
    bal_keys = ("total_bytes", "total_est_tokens", "failed", "total_replay_ms")
    print(
        json.dumps(
            {
                "out": str(args.out),
                "baseline": {k: baseline[k] for k in b_keys},
                "after_exact": {k: replay_recorded_budget[k] for k in a_keys},
                "after_balanced": {k: replay_balanced_default[k] for k in bal_keys},
                "deltas_exact_args": report["deltas_exact_args"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
