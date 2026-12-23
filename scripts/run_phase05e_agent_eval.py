#!/usr/bin/env python3
"""CLI runner for Phase 5E paired end-to-end coding-agent evaluation."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eval.phase05e_harness import (  # noqa: E402
    ARMS,
    DEFAULT_MODEL,
    TaskSpec,
    aggregate_runs,
    build_isolated_env,
    build_isolated_opencode_config,
    capture_snapshot,
    check_rubric_outside_workspace,
    load_rubrics,
    load_tasks,
    parse_opencode_session_export,
    score_response,
    select_ontograph_python,
    snapshot_to_dict,
    snapshots_match,
)

_SESSION_ID_RE = re.compile(r'"sessionID"\s*:\s*"([^"]+)"|"session_id"\s*:\s*"([^"]+)"')


def _extract_session_id(ndjson_text: str) -> str | None:
    for line in ndjson_text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            for key in ("sessionID", "session_id"):
                val = obj.get(key)
                if isinstance(val, str) and val:
                    return val
            part = obj.get("part")
            if isinstance(part, dict) and isinstance(part.get("sessionID"), str):
                return str(part["sessionID"])
            info = obj.get("info")
            if isinstance(info, dict) and isinstance(info.get("id"), str):
                return str(info["id"])
    m = _SESSION_ID_RE.search(ndjson_text)
    if m:
        return m.group(1) or m.group(2)
    return None


def _verify_config_isolation(
    arm: str,
    cwd: Path,
    env: dict[str, str],
) -> tuple[bool, str]:
    proc = subprocess.run(
        ["opencode", "debug", "config", "--standalone"],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if proc.returncode != 0:
        return False, f"debug config exited {proc.returncode}: {proc.stderr[:240]}"
    try:
        docs = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return False, "debug config returned non-JSON output"
    servers: list[str] = []
    for doc in docs if isinstance(docs, list) else []:
        if not isinstance(doc, dict):
            continue
        info = doc.get("info")
        if not isinstance(info, dict):
            continue
        mcp = info.get("mcp")
        if isinstance(mcp, dict) and isinstance(mcp.get("servers"), dict):
            servers.extend(str(k) for k in mcp["servers"])
    if arm == "without_ontograph" and servers:
        return False, f"baseline arm leaked MCP servers: {sorted(set(servers))}"
    if arm == "with_ontograph" and sorted(set(servers)) != ["ontograph"]:
        return False, f"with arm expected ['ontograph'], got {sorted(set(servers))}"
    return True, ",".join(sorted(set(servers)))


def _run_single(
    task: TaskSpec,
    arm: str,
    repeat_idx: int,
    model: str,
    timeout_s: int,
    python_exe: str,
    python_source: str,
    bug_mode: str,
    budget: str,
    rubric: dict[str, Any],
    weights: dict[str, float],
    raw_dir: Path,
    dry_run: bool,
) -> dict[str, Any]:
    workspace = Path(task.workspace_root).resolve()
    snap_before = capture_snapshot(workspace)
    cfg = build_isolated_opencode_config(
        arm=arm,
        workspace_root=workspace,
        python_executable=python_exe if arm == "with_ontograph" else None,
        bug_mode=bug_mode,
        budget=budget,
    )
    title = f"phase5e:{task.id}:{arm}:r{repeat_idx}"
    base_rec: dict[str, Any] = {
        "task_id": task.id,
        "category": task.category,
        "repo_key": task.repo_key,
        "arm": arm,
        "repeat": repeat_idx,
        "model": model,
        "python_executable": python_exe if arm == "with_ontograph" else None,
        "python_source": python_source if arm == "with_ontograph" else None,
        "bug_mode": bug_mode if arm == "with_ontograph" else None,
        "budget": budget if arm == "with_ontograph" else None,
        "snapshot_before": snapshot_to_dict(snap_before),
        "timestamp_utc": datetime.now(UTC).isoformat(),
    }

    if dry_run:
        with tempfile.TemporaryDirectory(prefix="og5e_dry_") as tmp:
            cfg_dir = Path(tmp)
            (cfg_dir / "opencode.json").write_text(
                json.dumps(cfg, indent=2), encoding="utf-8"
            )
            env = build_isolated_env(cfg_dir)
            ok_iso, iso_detail = _verify_config_isolation(arm, workspace, env)
        return {
            **base_rec,
            "status": "DRY_RUN_OK" if ok_iso else "PROTOCOL_VIOLATION",
            "config_isolation_ok": ok_iso,
            "config_isolation_detail": iso_detail,
            "opencode_config": cfg,
            "baseline_zero_ontograph_verified": (
                True if arm == "without_ontograph" and ok_iso else None
            ),
            "leak_check_clean": True,
            "snapshot_unchanged": True,
        }

    with tempfile.TemporaryDirectory(prefix="og5e_") as tmp:
        cfg_dir = Path(tmp)
        (cfg_dir / "opencode.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        env = build_isolated_env(cfg_dir)
        ok_iso, iso_detail = _verify_config_isolation(arm, workspace, env)
        if not ok_iso:
            return {
                **base_rec,
                "status": "PROTOCOL_VIOLATION",
                "error": iso_detail,
                "config_isolation_ok": False,
                "baseline_zero_ontograph_verified": False if arm == "without_ontograph" else None,
                "leak_check_clean": True,
                "snapshot_unchanged": True,
            }

        cmd = [
            "opencode",
            "run",
            "--standalone",
            "--archived",
            "--agent",
            "plan",
            "--auto",
            "--model",
            model,
            "--format",
            "json",
            "--title",
            title,
            task.prompt,
        ]
        t0 = time.monotonic()
        timed_out = False
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(workspace),
                env=env,
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout_s,
            )
            wall_s = round(time.monotonic() - t0, 3)
            returncode = proc.returncode
            stdout = proc.stdout
            stderr = proc.stderr
        except subprocess.TimeoutExpired as exc:
            wall_s = round(time.monotonic() - t0, 3)
            timed_out = True
            returncode = -1
            stdout = (
                exc.stdout.decode("utf-8", "replace")
                if isinstance(exc.stdout, bytes)
                else (exc.stdout or "")
            )
            stderr = (
                exc.stderr.decode("utf-8", "replace")
                if isinstance(exc.stderr, bytes)
                else (exc.stderr or "")
            )

        snap_after = capture_snapshot(workspace)
        snap_ok = snapshots_match(snap_before, snap_after)
        session_id = _extract_session_id(stdout)

        export_data: dict[str, Any] | None = None
        export_err: str | None = None
        if session_id:
            exp = subprocess.run(
                ["opencode", "session", "export", session_id, "--standalone"],
                cwd=str(workspace),
                env=env,
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            if exp.returncode == 0 and exp.stdout.strip():
                try:
                    loaded = json.loads(exp.stdout)
                    if isinstance(loaded, dict):
                        export_data = loaded
                except json.JSONDecodeError:
                    export_err = "session export returned invalid JSON"
            else:
                export_err = f"session export failed rc={exp.returncode}"

    raw_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{task.id}__{arm}__r{repeat_idx}"
    if export_data is not None:
        (raw_dir / f"{stem}.session.json").write_text(
            json.dumps(export_data, ensure_ascii=False), encoding="utf-8"
        )
    else:
        (raw_dir / f"{stem}.stdout.log").write_text(stdout[-20000:], encoding="utf-8")

    parsed = parse_opencode_session_export(export_data) if export_data is not None else {
        "session_id": session_id or "",
        "fresh_input_tokens": None,
        "cached_input_tokens": None,
        "cache_write_tokens": None,
        "total_input_tokens": None,
        "output_tokens": None,
        "reasoning_tokens": None,
        "session_span_ms": None,
        "mcp_calls_total": 0,
        "mcp_calls_by_tool": {},
        "native_tool_calls_total": 0,
        "native_tool_calls_by_name": {},
        "native_read_calls": 0,
        "duplicate_evidence_count": 0,
        "already_sent_hits": 0,
        "duplicate_evidence_ratio": 0.0,
        "active_rankers": [],
        "active_ranker": None,
        "fallback_reasons": [],
        "ontograph_mentions_in_tools": False,
        "leaked_names": [],
        "leak_check_clean": True,
        "final_assistant_text": "",
    }
    scored = score_response(str(parsed.pop("final_assistant_text", "")), rubric, weights)
    baseline_zero_ok: bool | None = None
    if arm == "without_ontograph":
        baseline_zero_ok = (
            int(parsed["mcp_calls_total"]) == 0
            and not bool(parsed["ontograph_mentions_in_tools"])
        )

    status = "OK"
    err_msg: str | None = export_err
    if not parsed["leak_check_clean"]:
        status = "LEAK_VIOLATION"
        err_msg = f"leaked: {parsed['leaked_names']}"
    elif arm == "without_ontograph" and baseline_zero_ok is False:
        status = "PROTOCOL_VIOLATION"
        err_msg = "baseline arm invoked or referenced OntoGraph"
    elif timed_out:
        status = "TIMEOUT"
        err_msg = f"exceeded timeout_s={timeout_s}"
    elif returncode != 0 or export_data is None:
        status = "ERROR"
        err_msg = err_msg or f"opencode run exited {returncode}: {stderr[:240]}"
    elif not snap_ok:
        status = "PROTOCOL_VIOLATION"
        err_msg = "workspace snapshot changed during run"

    return {
        **base_rec,
        **parsed,
        **scored,
        "status": status,
        "error": err_msg,
        "returncode": returncode,
        "execution_wall_s": wall_s,
        "config_isolation_ok": True,
        "config_isolation_detail": iso_detail,
        "baseline_zero_ontograph_verified": baseline_zero_ok,
        "snapshot_after": snapshot_to_dict(snap_after),
        "snapshot_unchanged": snap_ok,
    }


def _score_saved_dir(
    score_dir: Path,
    tasks_by_id: dict[str, TaskSpec],
    rubrics: dict[str, dict[str, Any]],
    weights: dict[str, float],
) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    for path in sorted(score_dir.glob("*.session.json")):
        parts = path.name[: -len(".session.json")].split("__")
        if len(parts) != 3:
            continue
        tid, arm, rep_s = parts
        task = tasks_by_id.get(tid)
        rubric = rubrics.get(tid)
        if not task or not rubric or not rep_s.startswith("r"):
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        parsed = parse_opencode_session_export(data)
        scored = score_response(str(parsed.pop("final_assistant_text", "")), rubric, weights)
        baseline_ok = (
            (
                int(parsed["mcp_calls_total"]) == 0
                and not bool(parsed["ontograph_mentions_in_tools"])
            )
            if arm == "without_ontograph"
            else None
        )
        status = "OK"
        if not parsed["leak_check_clean"]:
            status = "LEAK_VIOLATION"
        elif arm == "without_ontograph" and baseline_ok is False:
            status = "PROTOCOL_VIOLATION"
        runs.append(
            {
                "task_id": tid,
                "category": task.category,
                "repo_key": task.repo_key,
                "arm": arm,
                "repeat": int(rep_s[1:]),
                "execution_wall_s": None,
                "baseline_zero_ontograph_verified": baseline_ok,
                "snapshot_unchanged": None,
                "status": status,
                **parsed,
                **scored,
            }
        )
    return runs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Phase 5E paired coding-agent evaluation.")
    default_pilot_dir = REPO_ROOT / "reports" / "phase05" / "phase05e_pilot"
    parser.add_argument(
        "--tasks-file", type=Path, default=REPO_ROOT / "eval" / "phase05e_tasks.json"
    )
    parser.add_argument(
        "--rubric-file", type=Path, default=REPO_ROOT / "eval" / "phase05e_rubric.json"
    )
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--tasks", default="", help="Comma-separated task IDs.")
    parser.add_argument("--arms", choices=["both", "without", "with"], default="both")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--timeout-s", type=int, default=240)
    parser.add_argument("--bug-mode", default="auto")
    parser.add_argument("--budget", default="balanced")
    parser.add_argument("--python", dest="python_exe", default=None)
    parser.add_argument("--allow-rubric-in-workspace", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--score-only", type=Path, default=None)
    parser.add_argument("--raw-dir", type=Path, default=default_pilot_dir / "sessions")
    parser.add_argument("--out", type=Path, default=default_pilot_dir / "results.json")
    args = parser.parse_args(argv)

    tasks = load_tasks(args.tasks_file)
    weights, rubrics = load_rubrics(args.rubric_file)
    tasks_by_id = {t.id: t for t in tasks}

    if args.score_only is not None:
        runs = _score_saved_dir(args.score_only, tasks_by_id, rubrics, weights)
        receipt = {
            "mode": "score_only",
            "generated_at": datetime.now(UTC).isoformat(),
            "score_dir": str(args.score_only),
            "summary": aggregate_runs(runs),
            "runs": runs,
        }
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        print(json.dumps(receipt["summary"], indent=2))
        return 0

    selected = tasks
    if args.pilot:
        selected = [t for t in selected if t.pilot]
    if args.tasks.strip():
        wanted = {x.strip() for x in args.tasks.split(",") if x.strip()}
        selected = [t for t in selected if t.id in wanted]
    if not selected:
        print("No matching tasks selected.", file=sys.stderr)
        return 2

    arms = (
        list(ARMS)
        if args.arms == "both"
        else (["without_ontograph"] if args.arms == "without" else ["with_ontograph"])
    )
    python_exe, python_source = select_ontograph_python(REPO_ROOT, args.python_exe)

    for task in selected:
        ws = Path(task.workspace_root).resolve()
        if not ws.is_dir():
            print(f"Missing workspace for {task.id}: {ws}", file=sys.stderr)
            return 2
        if not args.allow_rubric_in_workspace and not check_rubric_outside_workspace(
            args.rubric_file, ws
        ):
            print(
                f"Refusing to evaluate {task.id}: rubric {args.rubric_file} is inside {ws}. "
                "Use a detached checkout without the rubric or pass --allow-rubric-in-workspace.",
                file=sys.stderr,
            )
            return 2

    runs = []
    for task in selected:
        rubric = rubrics.get(task.id)
        if rubric is None:
            print(f"Missing rubric for {task.id}", file=sys.stderr)
            return 2
        for rep in range(1, args.repeats + 1):
            for arm in arms:
                ts = datetime.now(UTC).strftime("%H:%M:%S")
                print(
                    f"[{ts}] task={task.id} arm={arm} r={rep}/{args.repeats}",
                    flush=True,
                )
                rec = _run_single(
                    task=task,
                    arm=arm,
                    repeat_idx=rep,
                    model=args.model,
                    timeout_s=args.timeout_s,
                    python_exe=python_exe,
                    python_source=python_source,
                    bug_mode=args.bug_mode,
                    budget=args.budget,
                    rubric=rubric,
                    weights=weights,
                    raw_dir=args.raw_dir,
                    dry_run=args.dry_run,
                )
                runs.append(rec)
                print(
                    f"  -> status={rec['status']} score={rec.get('correctness_score')} "
                    f"in={rec.get('total_input_tokens')} fresh={rec.get('fresh_input_tokens')} "
                    f"wall={rec.get('execution_wall_s')}s mcp={rec.get('mcp_calls_total')} "
                    f"native={rec.get('native_tool_calls_total')} "
                    f"ranker={rec.get('active_ranker')}",
                    flush=True,
                )

    receipt = {
        "mode": "dry_run" if args.dry_run else ("pilot" if args.pilot else "evaluation"),
        "generated_at": datetime.now(UTC).isoformat(),
        "protocol": "docs/contracts/phase05e_agent_eval_protocol.md",
        "model": args.model,
        "repeats_requested": args.repeats,
        "arms": arms,
        "task_ids": [t.id for t in selected],
        "python_executable": python_exe,
        "python_source": python_source,
        "bug_mode": args.bug_mode,
        "budget": args.budget,
        "summary": aggregate_runs(runs),
        "runs": runs,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
