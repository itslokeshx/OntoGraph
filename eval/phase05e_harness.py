"""Reproducible end-to-end coding-agent evaluation harness for Phase 5E."""

from __future__ import annotations

import hashlib
import json
import os
import re
import statistics
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ontograph.api import get_index_status
from ontograph.config import workspace_id_for

ARMS: tuple[str, ...] = ("without_ontograph", "with_ontograph")
CATEGORIES: tuple[str, ...] = (
    "bug_localization",
    "crash_investigation",
    "feature_implementation",
    "refactoring_impact",
    "architecture_understanding",
)
DEFAULT_MODEL = "opencode/deepseek-v4.1-flash-free"
FORBIDDEN_LEAK_NAMES: tuple[str, ...] = (
    "ground_truth_manifest.json",
    "phase05e_rubric.json",
)
_CODE_MODE_CALL_RE = re.compile(
    r'tools(?:\.ontograph|\["ontograph"\])\.([a-z_]+)\(\s*(\{[\s\S]*?\})\s*\)'
)
_ONTOGRAPH_MENTION_RE = re.compile(
    r'(?:tools(?:\.ontograph|\["ontograph"\])\.|ontograph\s+serve\b|mcp__ontograph__)',
    re.IGNORECASE,
)
_DIRECT_MCP_PREFIXES: tuple[str, ...] = (
    "mcp__ontograph__",
    "ontograph__",
    "ontograph_",
    "ontograph.",
)


@dataclass(frozen=True)
class TaskSpec:
    id: str
    category: str
    repo_key: str
    workspace_root: str
    prompt: str
    read_only: bool = True
    pilot: bool = False


@dataclass(frozen=True)
class SnapshotRecord:
    workspace_root: str
    workspace_id: str
    index_ready: bool
    snapshot_id: str | None
    generation: int | None
    manifest_hash: str | None
    git_head: str | None
    opencode_config_present: bool


def load_tasks(path: Path) -> list[TaskSpec]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: list[TaskSpec] = []
    for item in raw.get("tasks", []):
        cat = str(item["category"])
        if cat not in CATEGORIES:
            raise ValueError(f"Unknown task category: {cat}")
        out.append(
            TaskSpec(
                id=str(item["id"]),
                category=cat,
                repo_key=str(item["repo_key"]),
                workspace_root=str(item["workspace_root"]),
                prompt=str(item["prompt"]),
                read_only=bool(item.get("read_only", True)),
                pilot=bool(item.get("pilot", False)),
            )
        )
    return out


def load_rubrics(path: Path) -> tuple[dict[str, float], dict[str, dict[str, Any]]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    weights_raw = raw.get("scoring_weights", {})
    weights = {
        "required_files": float(weights_raw.get("required_files", 0.45)),
        "required_symbols": float(weights_raw.get("required_symbols", 0.30)),
        "concept_groups": float(weights_raw.get("concept_groups", 0.25)),
    }
    rubrics = {str(k): dict(v) for k, v in raw.get("rubrics", {}).items()}
    return weights, rubrics


def check_rubric_outside_workspace(rubric_path: Path, workspace_root: Path) -> bool:
    r = rubric_path.resolve()
    w = workspace_root.resolve()
    try:
        r.relative_to(w)
        return False
    except ValueError:
        return True


def _git_head(workspace_root: Path) -> str | None:
    if not (workspace_root / ".git").exists():
        return None
    proc = subprocess.run(
        ["git", "-C", str(workspace_root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if proc.returncode != 0:
        return None
    head = proc.stdout.strip()
    return head or None


def capture_snapshot(workspace_root: Path) -> SnapshotRecord:
    root = workspace_root.resolve()
    status: dict[str, Any] = {}
    try:
        status = get_index_status(root)
    except Exception:
        status = {}
    return SnapshotRecord(
        workspace_root=str(root),
        workspace_id=workspace_id_for(root),
        index_ready=bool(status.get("ready", False)),
        snapshot_id=str(status["snapshot_id"]) if status.get("snapshot_id") else None,
        generation=int(status["generation"]) if status.get("generation") is not None else None,
        manifest_hash=str(status["manifest_hash"]) if status.get("manifest_hash") else None,
        git_head=_git_head(root),
        opencode_config_present=(root / "opencode.json").exists(),
    )


def snapshots_match(before: SnapshotRecord, after: SnapshotRecord) -> bool:
    return (
        before.workspace_id == after.workspace_id
        and before.snapshot_id == after.snapshot_id
        and before.generation == after.generation
        and before.manifest_hash == after.manifest_hash
        and before.git_head == after.git_head
    )


def select_ontograph_python(repo_root: Path, preferred: str | None = None) -> tuple[str, str]:
    if preferred:
        return preferred, "explicit"
    ml_py = repo_root / ".venv-ml" / "bin" / "python"
    if ml_py.is_file():
        return str(ml_py), "venv_ml"
    base_py = repo_root / ".venv" / "bin" / "python"
    if base_py.is_file():
        return str(base_py), "venv_base_fallback"
    return "python3", "system_fallback"


def build_isolated_opencode_config(
    arm: str,
    workspace_root: Path,
    python_executable: str | None = None,
    bug_mode: str = "auto",
    budget: str = "balanced",
) -> dict[str, Any]:
    if arm == "without_ontograph":
        return {"mcp": {"servers": {}}}
    if arm != "with_ontograph":
        raise ValueError(f"Unsupported arm: {arm}")
    if not python_executable:
        raise ValueError("python_executable is required for with_ontograph arm")
    return {
        "mcp": {
            "servers": {
                "ontograph": {
                    "type": "local",
                    "command": [
                        python_executable,
                        "-m",
                        "ontograph",
                        "serve",
                        "--workspace",
                        str(workspace_root.resolve()),
                        "--transport",
                        "stdio",
                        "--bug-mode",
                        bug_mode,
                        "--budget",
                        budget,
                        "--no-auto-index",
                        "--no-live-sync",
                    ],
                }
            }
        }
    }


def build_isolated_env(
    config_dir: Path,
    base_env: dict[str, str] | None = None,
) -> dict[str, str]:
    env = dict(os.environ if base_env is None else base_env)
    env["OPENCODE_CONFIG_DIR"] = str(config_dir)
    env["OPENCODE_DISABLE_PROJECT_CONFIG"] = "1"
    env["OPENCODE_DISABLE_CLAUDE_CODE"] = "1"
    env["OPENCODE_DISABLE_CLAUDE_CODE_PROMPT"] = "1"
    env["OPENCODE_DISABLE_CLAUDE_CODE_SKILLS"] = "1"
    return env


def _parse_js_object(raw: str) -> dict[str, Any] | None:
    s = raw.strip()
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
    normalized = re.sub(r",\s*([}\]])", r"\1", "".join(out))
    try:
        obj = json.loads(normalized)
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def _extract_tokens(msg: dict[str, Any]) -> tuple[int, int, int, int, int]:
    tok = msg.get("tokens")
    if not isinstance(tok, dict):
        info = msg.get("info")
        tok = info.get("tokens") if isinstance(info, dict) else None
    if not isinstance(tok, dict):
        return 0, 0, 0, 0, 0
    raw_cache = tok.get("cache")
    cache: dict[str, Any] = raw_cache if isinstance(raw_cache, dict) else {}
    return (
        int(tok.get("input") or 0),
        int(cache.get("read") or 0),
        int(cache.get("write") or 0),
        int(tok.get("output") or 0),
        int(tok.get("reasoning") or 0),
    )


def _extract_tool_output_items(raw_txt: str) -> list[dict[str, Any]]:
    try:
        parsed = json.loads(raw_txt)
    except json.JSONDecodeError:
        return []
    candidates: list[Any]
    if isinstance(parsed, dict):
        if "st" in parsed:
            candidates = [parsed]
        else:
            candidates = [
                (v.get("value") if isinstance(v, dict) and "value" in v else v)
                for v in parsed.values()
            ]
    elif isinstance(parsed, list):
        candidates = [
            (v.get("value") if isinstance(v, dict) and "value" in v else v)
            for v in parsed
        ]
    else:
        return []
    docs: list[dict[str, Any]] = []
    for item in candidates:
        if isinstance(item, dict):
            if "st" in item or "ranker" in item:
                docs.append(item)
            elif isinstance(item.get("reason"), dict):
                msg_s = str(item["reason"].get("message", ""))
                try:
                    inner = json.loads(msg_s)
                    if isinstance(inner, dict):
                        docs.append(inner)
                except json.JSONDecodeError:
                    pass
    return docs


def _canonical_sig(name: str, args: dict[str, Any] | None, raw_fallback: str = "") -> str:
    if args is None:
        h = hashlib.sha256(raw_fallback.encode("utf-8", "replace")).hexdigest()[:12]
        return f"{name}:raw:{h}"
    cleaned = {k: v for k, v in args.items() if k != "force"}
    blob = json.dumps(cleaned, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return f"{name}:{hashlib.sha256(blob.encode('utf-8', 'replace')).hexdigest()[:16]}"


def _strip_direct_mcp_prefix(tool_name: str) -> str | None:
    lower = tool_name.lower()
    for prefix in _DIRECT_MCP_PREFIXES:
        if lower.startswith(prefix):
            return tool_name[len(prefix) :]
    return None


def _contains_leak(text: str) -> list[str]:
    lower = text.lower()
    return [name for name in FORBIDDEN_LEAK_NAMES if name in lower]


def parse_opencode_session_export(data: dict[str, Any]) -> dict[str, Any]:
    messages = data.get("messages", [])
    if not isinstance(messages, list):
        messages = []

    fresh_in = 0
    cached_in = 0
    cache_write = 0
    out_tok = 0
    reasoning_tok = 0
    min_ts: int | None = None
    max_ts: int | None = None

    mcp_by_tool: dict[str, int] = {}
    native_by_name: dict[str, int] = {}
    native_read_calls = 0
    seen_mcp_sigs: set[str] = set()
    seen_read_sigs: set[str] = set()
    duplicate_count = 0
    already_sent_hits = 0
    active_rankers: list[str] = []
    fallback_reasons: list[str] = []
    ontograph_mentions_in_tools = False
    leaked_names: set[str] = set()
    final_assistant_text = ""

    for msg in messages:
        if not isinstance(msg, dict):
            continue
        f_i, c_i, c_w, o_t, r_t = _extract_tokens(msg)
        fresh_in += f_i
        cached_in += c_i
        cache_write += c_w
        out_tok += o_t
        reasoning_tok += r_t

        tm = msg.get("time")
        if isinstance(tm, dict):
            cr = tm.get("created")
            co = tm.get("completed")
            if isinstance(cr, (int, float)):
                min_ts = int(cr) if min_ts is None else min(min_ts, int(cr))
            if isinstance(co, (int, float)):
                max_ts = int(co) if max_ts is None else max(max_ts, int(co))

        role = msg.get("role") or msg.get("type")
        if not role and isinstance(msg.get("info"), dict):
            role = msg["info"].get("role") or msg["info"].get("type")

        raw_content = msg.get("content")
        if isinstance(raw_content, list):
            content: list[Any] = raw_content
        else:
            raw_parts = msg.get("parts")
            content = raw_parts if isinstance(raw_parts, list) else []

        assistant_texts: list[str] = []
        for blk in content:
            if not isinstance(blk, dict):
                continue
            btype = blk.get("type")
            if btype == "text" and isinstance(blk.get("text"), str):
                if role == "assistant":
                    assistant_texts.append(blk["text"])
                continue
            if btype != "tool":
                continue

            tool_name = str(blk.get("name") or blk.get("tool") or "")
            raw_state = blk.get("state")
            state: dict[str, Any] = raw_state if isinstance(raw_state, dict) else {}
            raw_inp = state.get("input")
            inp: dict[str, Any] = raw_inp if isinstance(raw_inp, dict) else {}
            inp_str = json.dumps(inp, ensure_ascii=False)
            raw_out = "".join(
                str(c.get("text", ""))
                for c in state.get("content", [])
                if isinstance(c, dict)
            )
            if not raw_out and isinstance(state.get("output"), str):
                raw_out = state["output"]

            for lk in _contains_leak(tool_name) + _contains_leak(inp_str) + _contains_leak(raw_out):
                leaked_names.add(lk)

            if _ONTOGRAPH_MENTION_RE.search(inp_str) or _ONTOGRAPH_MENTION_RE.search(tool_name):
                ontograph_mentions_in_tools = True

            code_str = str(inp.get("code", "")) if tool_name == "execute" else ""
            code_matches = list(_CODE_MODE_CALL_RE.finditer(code_str)) if code_str else []
            direct_mcp_tool = _strip_direct_mcp_prefix(tool_name)

            if code_matches:
                ontograph_mentions_in_tools = True
                for m in code_matches:
                    sub_tool = m.group(1)
                    mcp_by_tool[sub_tool] = mcp_by_tool.get(sub_tool, 0) + 1
                    parsed_args = _parse_js_object(m.group(2))
                    sig = _canonical_sig(sub_tool, parsed_args, m.group(2))
                    if sig in seen_mcp_sigs:
                        duplicate_count += 1
                    else:
                        seen_mcp_sigs.add(sig)
                remainder = _CODE_MODE_CALL_RE.sub("", code_str)
                if re.search(r"tools\.|fetch\(|readFile|exec", remainder):
                    native_by_name["execute_mixed"] = native_by_name.get("execute_mixed", 0) + 1
                docs = _extract_tool_output_items(raw_out)
                for doc in docs:
                    rk = doc.get("ranker")
                    if isinstance(rk, str) and rk:
                        active_rankers.append(rk)
                    fb = doc.get("fb")
                    if isinstance(fb, str) and fb:
                        fallback_reasons.append(fb)
                    if (
                        doc.get("st") == "ALREADY_SENT"
                        or doc.get("reason") == "already_sent"
                        or "already_sent" in json.dumps(doc)
                    ):
                        already_sent_hits += 1
                        duplicate_count += 1
            elif direct_mcp_tool is not None:
                ontograph_mentions_in_tools = True
                mcp_by_tool[direct_mcp_tool] = mcp_by_tool.get(direct_mcp_tool, 0) + 1
                sig = _canonical_sig(direct_mcp_tool, inp)
                if sig in seen_mcp_sigs:
                    duplicate_count += 1
                else:
                    seen_mcp_sigs.add(sig)
                for doc in _extract_tool_output_items(raw_out):
                    rk = doc.get("ranker")
                    if isinstance(rk, str) and rk:
                        active_rankers.append(rk)
                    fb = doc.get("fb")
                    if isinstance(fb, str) and fb:
                        fallback_reasons.append(fb)
                    if doc.get("st") == "ALREADY_SENT" or doc.get("reason") == "already_sent":
                        already_sent_hits += 1
                        duplicate_count += 1
            else:
                native_by_name[tool_name] = native_by_name.get(tool_name, 0) + 1
                if tool_name.lower() in ("read", "read_file", "view"):
                    native_read_calls += 1
                    sig = _canonical_sig(tool_name.lower(), inp)
                    if sig in seen_read_sigs:
                        duplicate_count += 1
                    else:
                        seen_read_sigs.add(sig)

        if assistant_texts:
            final_assistant_text = "\n".join(assistant_texts)

    mcp_total = sum(mcp_by_tool.values())
    native_total = sum(native_by_name.values())
    denom = max(1, mcp_total + native_read_calls)
    unique_rankers = list(dict.fromkeys(active_rankers))
    unique_fallbacks = list(dict.fromkeys(fallback_reasons))
    span_ms = (
        (max_ts - min_ts)
        if (min_ts is not None and max_ts is not None and max_ts >= min_ts)
        else None
    )

    info_obj = data.get("info")
    session_id = str(info_obj.get("id", "")) if isinstance(info_obj, dict) else ""
    active_ranker: str | None
    if len(unique_rankers) == 1:
        active_ranker = unique_rankers[0]
    elif unique_rankers:
        active_ranker = ",".join(unique_rankers)
    else:
        active_ranker = None

    return {
        "session_id": session_id,
        "fresh_input_tokens": fresh_in,
        "cached_input_tokens": cached_in,
        "cache_write_tokens": cache_write,
        "total_input_tokens": fresh_in + cached_in,
        "output_tokens": out_tok,
        "reasoning_tokens": reasoning_tok,
        "session_span_ms": span_ms,
        "mcp_calls_total": mcp_total,
        "mcp_calls_by_tool": mcp_by_tool,
        "native_tool_calls_total": native_total,
        "native_tool_calls_by_name": native_by_name,
        "native_read_calls": native_read_calls,
        "duplicate_evidence_count": duplicate_count,
        "already_sent_hits": already_sent_hits,
        "duplicate_evidence_ratio": round(duplicate_count / denom, 4),
        "active_rankers": unique_rankers,
        "active_ranker": active_ranker,
        "fallback_reasons": unique_fallbacks,
        "ontograph_mentions_in_tools": ontograph_mentions_in_tools,
        "leaked_names": sorted(leaked_names),
        "leak_check_clean": len(leaked_names) == 0,
        "final_assistant_text": final_assistant_text,
    }


def score_response(
    final_text: str,
    rubric: dict[str, Any],
    weights: dict[str, float],
) -> dict[str, Any]:
    norm = final_text.replace("\\", "/").lower()

    req_files = [str(f) for f in rubric.get("required_files", [])]
    matched_files = [f for f in req_files if f.replace("\\", "/").lower() in norm]
    missing_files = [f for f in req_files if f not in matched_files]
    f_ratio = len(matched_files) / len(req_files) if req_files else 1.0

    req_syms = [str(s) for s in rubric.get("required_symbols", [])]
    matched_syms = [s for s in req_syms if s.lower() in norm]
    missing_syms = [s for s in req_syms if s not in matched_syms]
    s_ratio = len(matched_syms) / len(req_syms) if req_syms else 1.0

    concept_groups: list[list[str]] = [
        [str(term) for term in grp] for grp in rubric.get("concept_groups", [])
    ]
    matched_concepts: list[str] = []
    missing_concepts: list[list[str]] = []
    for grp in concept_groups:
        hit = next((term for term in grp if term.lower() in norm), None)
        if hit is not None:
            matched_concepts.append(hit)
        else:
            missing_concepts.append(grp)
    c_ratio = len(matched_concepts) / len(concept_groups) if concept_groups else 1.0

    score = (
        weights.get("required_files", 0.45) * f_ratio
        + weights.get("required_symbols", 0.30) * s_ratio
        + weights.get("concept_groups", 0.25) * c_ratio
    )
    return {
        "correctness_score": round(score, 4),
        "all_required_hit": (
            len(missing_files) == 0 and len(missing_syms) == 0 and len(missing_concepts) == 0
        ),
        "file_recall": round(f_ratio, 4),
        "symbol_recall": round(s_ratio, 4),
        "concept_recall": round(c_ratio, 4),
        "matched_files": matched_files,
        "missing_files": missing_files,
        "matched_symbols": matched_syms,
        "missing_symbols": missing_syms,
        "matched_concepts": matched_concepts,
        "missing_concepts": missing_concepts,
    }


def _stat_block(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {"n": 0, "mean": None, "median": None, "min": None, "max": None}
    return {
        "n": len(values),
        "mean": round(float(statistics.mean(values)), 3),
        "median": round(float(statistics.median(values)), 3),
        "min": round(float(min(values)), 3),
        "max": round(float(max(values)), 3),
    }


def _delta_pct(without_val: float | None, with_val: float | None) -> float | None:
    if without_val is None or with_val is None or without_val == 0:
        return None
    return round((with_val - without_val) / without_val * 100.0, 2)


_NUMERIC_FIELDS: tuple[str, ...] = (
    "correctness_score",
    "fresh_input_tokens",
    "cached_input_tokens",
    "total_input_tokens",
    "output_tokens",
    "execution_wall_s",
    "mcp_calls_total",
    "native_tool_calls_total",
    "duplicate_evidence_count",
)


def _summarize_group(runs: list[dict[str, Any]]) -> dict[str, Any]:
    by_arm: dict[str, dict[str, Any]] = {}
    for arm in ARMS:
        arm_runs = [r for r in runs if r.get("arm") == arm and r.get("status") == "OK"]
        metrics = {
            f: _stat_block([float(r[f]) for r in arm_runs if r.get(f) is not None])
            for f in _NUMERIC_FIELDS
        }
        metrics["all_runs"] = {
            "n": sum(1 for r in runs if r.get("arm") == arm),
            "mean": None,
            "median": None,
            "min": None,
            "max": None,
        }
        by_arm[arm] = metrics
    deltas: dict[str, float | None] = {}
    for f in _NUMERIC_FIELDS:
        wo = by_arm["without_ontograph"][f]["mean"]
        wi = by_arm["with_ontograph"][f]["mean"]
        deltas[f] = _delta_pct(wo, wi)
    return {"by_arm": by_arm, "delta_pct_mean_with_vs_without": deltas}


def aggregate_runs(runs: list[dict[str, Any]]) -> dict[str, Any]:
    task_ids = sorted({str(r.get("task_id", "")) for r in runs if r.get("task_id")})
    categories = sorted({str(r.get("category", "")) for r in runs if r.get("category")})

    per_task = {
        tid: _summarize_group([r for r in runs if r.get("task_id") == tid])
        for tid in task_ids
    }
    per_category = {
        cat: _summarize_group([r for r in runs if r.get("category") == cat])
        for cat in categories
    }
    overall = _summarize_group(runs)

    return {
        "total_runs": len(runs),
        "ok_runs": sum(1 for r in runs if r.get("status") == "OK"),
        "timeout_runs": sum(1 for r in runs if r.get("status") == "TIMEOUT"),
        "error_runs": sum(1 for r in runs if r.get("status") == "ERROR"),
        "protocol_violations": sum(1 for r in runs if r.get("status") == "PROTOCOL_VIOLATION"),
        "leak_violations": sum(1 for r in runs if r.get("status") == "LEAK_VIOLATION"),
        "baseline_contamination_count": sum(
            1
            for r in runs
            if r.get("arm") == "without_ontograph"
            and r.get("baseline_zero_ontograph_verified") is False
        ),
        "snapshot_mismatches": sum(1 for r in runs if r.get("snapshot_unchanged") is False),
        "statistical_note": (
            "Descriptive summary only; n=3 repeats per arm is insufficient for formal "
            "statistical significance claims."
        ),
        "scoring_note": (
            "Automated rubric scores are path/symbol/keyword proxies; review final "
            "assistant answers manually before product claims."
        ),
        "overall": overall,
        "per_category": per_category,
        "per_task": per_task,
    }


def snapshot_to_dict(snap: SnapshotRecord) -> dict[str, Any]:
    return asdict(snap)
