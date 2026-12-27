#!/usr/bin/env python3
import csv
import datetime
import hashlib
import json
import os
import pathlib
import re
import resource
import shutil
import sqlite3
import subprocess
import sys
import time

HOME = pathlib.Path.home()
REPO = HOME / "Desktop/Testing/drizzle-orm"
BASE = HOME / "Desktop/Testing/benchmark-artifacts/stage01-drizzle-orm"
WT = BASE / "worktree"
WARM_CACHE = BASE / "warm-cache-wt"
TEMPLATE_B = BASE / "arm_b_template"
MANIFEST = json.loads((BASE / "benchmark_manifest.json").read_text())

SECRET_PAT = re.compile(
    r'("(?:token|secret|key|password|authorization|api[_-]?key|x-opencode-org-id)"\s*:\s*")[^"]*(")',
    re.I,
)
BEARER_PAT = re.compile(r'(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}', re.I)


def redact(text: str) -> tuple[str, int]:
    s, n1 = SECRET_PAT.subn(r"\1***REDACTED***\2", text)
    s, n2 = BEARER_PAT.subn(r"\1***REDACTED***", s)
    return s, n1 + n2


def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run_cmd(cmd, cwd=None, env=None, timeout=None):
    return subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True, timeout=timeout)


def reset_worktree(commit_sha: str) -> float:
    t0 = time.monotonic()
    if WT.exists():
        # Remove any symlinks safely before git worktree remove
        run_cmd(["git", "-C", str(REPO), "worktree", "remove", "--force", str(WT)])
        if WT.exists():
            shutil.rmtree(WT, ignore_errors=False)
    run_cmd(["git", "-C", str(REPO), "worktree", "prune"])
    p = run_cmd(["git", "-C", str(REPO), "worktree", "add", "--detach", str(WT), commit_sha])
    if p.returncode != 0:
        raise RuntimeError(f"worktree add failed: {p.stderr}")
    (WT / "node_modules").symlink_to(REPO / "node_modules")
    for sub in ["drizzle-orm", "drizzle-zod", "drizzle-valibot", "drizzle-typebox", "drizzle-arktype"]:
        src = REPO / sub / "node_modules"
        if src.is_dir():
            (WT / sub / "node_modules").symlink_to(src)
    st = run_cmd(["git", "-C", str(WT), "status", "--short"])
    if st.stdout.strip():
        raise RuntimeError(f"worktree not clean: {st.stdout}")
    return round((time.monotonic() - t0) * 1000.0, 2)


def make_isolated_xdg(rt_dir: pathlib.Path) -> dict[str, str]:
    for sub in ["config/opencode", "data", "state", "cache"]:
        (rt_dir / sub).mkdir(parents=True, exist_ok=True)
    # Pipe real auth directly without printing or saving secrets
    exp = subprocess.Popen(["opencode", "auth", "export", "--standalone"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    imp_env = os.environ.copy()
    imp_env.update({
        "XDG_CONFIG_HOME": str(rt_dir / "config"),
        "XDG_DATA_HOME": str(rt_dir / "data"),
        "XDG_STATE_HOME": str(rt_dir / "state"),
        "XDG_CACHE_HOME": str(rt_dir / "cache"),
    })
    imp = subprocess.Popen(["opencode", "auth", "import", "--standalone"], stdin=exp.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=imp_env)
    assert exp.stdout is not None
    exp.stdout.close()
    rc_imp = imp.wait(timeout=30)
    rc_exp = exp.wait(timeout=30)
    if rc_exp != 0 or rc_imp != 0:
        raise RuntimeError(f"auth import failed: exp={rc_exp} imp={rc_imp}")
    # Strip any inherited ONTOGRAPH_* vars
    for k in list(imp_env.keys()):
        if k.startswith("ONTOGRAPH_"):
            del imp_env[k]
    return imp_env


def setup_arm_b(trial_dir: pathlib.Path, rt_dir: pathlib.Path, env: dict[str, str]) -> dict:
    t0 = time.monotonic()
    og_cache = rt_dir / "og_cache"
    og_cache.mkdir(parents=True, exist_ok=True)
    shutil.copytree(WARM_CACHE, og_cache, dirs_exist_ok=True)
    (WT / ".opencode/plugins").mkdir(parents=True, exist_ok=True)
    shutil.copy2(TEMPLATE_B / ".opencode/plugins/ontograph.js", WT / ".opencode/plugins/ontograph.js")
    shutil.copy2(TEMPLATE_B / "AGENTS.md", WT / "AGENTS.md")
    cfg = json.loads((TEMPLATE_B / "opencode.json").read_text())
    srv = cfg["mcp"]["servers"]["ontograph"]
    server_log = trial_dir / "ontograph_server.log"
    obs_log = trial_dir / "ontograph_obs.jsonl"
    srv["command"] += [
        "--cache-dir", str(og_cache),
        "--log-file", str(server_log),
    ]
    (WT / "opencode.json").write_text(json.dumps(cfg, indent=2) + "\n")
    env["ONTOGRAPH_CACHE_DIR"] = str(og_cache)
    env["ONTOGRAPH_LOCAL_OBS_LOG"] = str(obs_log)
    setup_ms = round((time.monotonic() - t0) * 1000.0, 2)
    return {
        "arm": "ontograph",
        "setup_ms": setup_ms,
        "opencode_json": cfg,
        "plugin_path": str(WT / ".opencode/plugins/ontograph.js"),
        "rules_path": str(WT / "AGENTS.md"),
        "cache_dir": str(og_cache),
        "server_log": str(server_log),
        "obs_log": str(obs_log),
        "rules_text": (WT / "AGENTS.md").read_text(),
    }


def extract_session_id(events_path: pathlib.Path) -> str | None:
    for ln in events_path.read_text(errors="replace").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            obj = json.loads(ln)
        except Exception:
            continue
        for k in ["sessionID", "sessionId", "session_id"]:
            if obj.get(k):
                return str(obj[k])
        part = obj.get("part") or {}
        if isinstance(part, dict) and part.get("sessionID"):
            return str(part["sessionID"])
    return None


def parse_usage_from_db(db_path: pathlib.Path, parent_sid: str, trial_id: str, task_id: str):
    if not db_path.exists():
        return {"available": False, "error": "opencode.db missing"}, [], [], {}
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    sessions = [dict(r) for r in conn.execute("SELECT * FROM session_v2")]
    # Identify parent and any descendant child sessions
    children_map: dict[str, list[str]] = {}
    for s in sessions:
        pid = s.get("parent_id")
        if pid:
            children_map.setdefault(pid, []).append(s["id"])
    scope = []
    stack = [parent_sid]
    seen = set()
    while stack:
        cur = stack.pop(0)
        if cur in seen:
            continue
        seen.add(cur)
        scope.append(cur)
        stack.extend(children_map.get(cur, []))
    sess_by_id = {s["id"]: s for s in sessions}

    placeholders = ",".join("?" * len(scope))
    msgs = [dict(r) for r in conn.execute(
        f"SELECT * FROM session_message WHERE session_id IN ({placeholders}) ORDER BY session_id, seq, time_created",
        scope,
    )]
    parts = [dict(r) for r in conn.execute(
        f"SELECT * FROM session_part WHERE session_id IN ({placeholders}) ORDER BY session_id, message_id, ordinal",
        scope,
    )]
    conn.close()

    ledger = []
    cum_total = 0
    turn_idx = 0
    raw_msg_samples = []
    for m in msgs:
        if m.get("type") not in ("assistant", "model", "response"):
            try:
                d0 = json.loads(m["data"] or "{}")
            except Exception:
                d0 = {}
            if d0.get("role") != "assistant":
                continue
        try:
            d = json.loads(m["data"] or "{}")
        except Exception:
            d = {}
        if len(raw_msg_samples) < 3:
            raw_msg_samples.append({"msg_type": m.get("type"), "keys": sorted(d.keys()), "tokens": d.get("tokens"), "cost": d.get("cost"), "modelID": d.get("modelID"), "providerID": d.get("providerID"), "time": d.get("time"), "finish": d.get("finish"), "error": d.get("error")})
        tok = d.get("tokens") or {}
        cache = tok.get("cache") or {}
        # Preserve raw tokens unchanged; detect whether cache/reasoning exist
        fresh_in = tok.get("input")
        c_read = cache.get("read") if isinstance(cache, dict) else tok.get("cache_read")
        c_write = cache.get("write") if isinstance(cache, dict) else tok.get("cache_write")
        out_tok = tok.get("output")
        reas_tok = tok.get("reasoning")
        reported_total = tok.get("total")
        cost = d.get("cost")
        has_any_tok = any(v is not None for v in [fresh_in, c_read, c_write, out_tok, reas_tok])
        if not has_any_tok:
            continue
        turn_idx += 1
        # Check schema: if fresh_in + c_read + c_write + out_tok equals reported_total (or without reas_tok), record exact formula!
        fi = fresh_in if fresh_in is not None else 0
        cr = c_read if c_read is not None else 0
        cw = c_write if c_write is not None else 0
        ot = out_tok if out_tok is not None else 0
        rt = reas_tok if reas_tok is not None else 0
        # Verified schema for OpenCode v2.6.6 + opencode/deepseek-v4.1-flash-free:
        #   input EXCLUDES cache.read & cache.write; output EXCLUDES reasoning.
        #   (A1 proof: reasoning=3415 > output=2240; turn 3 reasoning=1907 > output=487.)
        norm_in = fi + cr + cw
        norm_tot = norm_in + ot + rt
        schema_hint = "verified_opencode_v2_excl_cache_excl_reasoning"
        if reported_total is not None and reported_total != norm_tot:
            schema_hint = f"unexpected_reported_total={reported_total}_vs_computed={norm_tot}"
        cum_total += norm_tot
        tm = d.get("time") or {}
        t_start = tm.get("created") or m.get("time_created")
        t_end = tm.get("completed") or m.get("time_updated")
        dur_ms = (t_end - t_start) if (isinstance(t_start, (int, float)) and isinstance(t_end, (int, float)) and t_end >= t_start) else None
        sid = m["session_id"]
        srow = sess_by_id.get(sid, {})
        ledger.append({
            "trial_id": trial_id,
            "task_id": task_id,
            "session_id": sid,
            "parent_session_id": srow.get("parent_id") or "",
            "request_id": d.get("requestID") or d.get("id") or m["id"],
            "message_id": m["id"],
            "turn_index": turn_idx,
            "model": f"{d.get('providerID', '')}/{d.get('modelID', '')}".strip("/") or srow.get("model") or "opencode/deepseek-v4.1-flash-free",
            "fresh_input": fresh_in,
            "cache_read": c_read,
            "cache_write": c_write,
            "output": out_tok,
            "reasoning": reas_tok,
            "reported_total": reported_total,
            "normalized_input": norm_in,
            "normalized_total": norm_tot,
            "cumulative_total": cum_total,
            "reported_cost": cost,
            "start_timestamp": t_start,
            "end_timestamp": t_end,
            "duration_ms": dur_ms,
            "status": "error" if d.get("error") else (d.get("finish") or "completed"),
            "usage_source": "opencode_db.session_message",
            "schema_hint": schema_hint,
            "accounting_complete": not bool(d.get("error") and not has_any_tok),
            "raw_tokens": tok,
        })

    # Also record session_v2 aggregates for reconciliation
    s_aggs = []
    for sid in scope:
        s = sess_by_id.get(sid)
        if s:
            s_aggs.append({
                "id": s["id"],
                "parent_id": s.get("parent_id"),
                "model": s.get("model"),
                "cost": s.get("cost"),
                "tokens_input": s.get("tokens_input"),
                "tokens_output": s.get("tokens_output"),
                "tokens_reasoning": s.get("tokens_reasoning"),
                "tokens_cache_read": s.get("tokens_cache_read"),
                "tokens_cache_write": s.get("tokens_cache_write"),
                "time_created": s.get("time_created"),
                "time_updated": s.get("time_updated"),
                "time_busy": s.get("time_busy"),
                "time_idle": s.get("time_idle"),
                "idle_outcome": s.get("idle_outcome"),
                "time_compacting": s.get("time_compacting"),
            })
    return {"scope_session_ids": scope, "session_v2_rows": s_aggs, "raw_message_samples": raw_msg_samples}, ledger, parts, msgs


def classify_tools(parts: list[dict], raw_events_path: pathlib.Path, obs_events: list[dict]):
    tool_rows = []
    counts = {
        "native_read": 0, "native_search_glob": 0, "native_grep": 0, "native_shell": 0,
        "native_edit": 0, "native_write": 0, "mcp_discovery": 0, "mcp_tools_list": 0,
        "direct_ontograph_mcp": 0, "indirect_ontograph_mcp": 0, "ontograph_cli": 0,
        "terminal_hook_activations": 0, "other": 0, "repeated_file_reads": 0, "failed_tool_calls": 0,
    }
    read_paths = set()
    read_after_mcp_paths = set()
    mcp_seen_paths = set()
    raw_bytes_total = 0
    delivered_bytes_total = 0

    for p in parts:
        if p.get("type") != "tool":
            continue
        try:
            d = json.loads(p["data"] or "{}")
        except Exception:
            d = {}
        tname = str(d.get("name") or d.get("tool") or "").lower()
        state = d.get("state") or {}
        inp = state.get("input") or {}
        out = state.get("output")
        if out is None and isinstance(state.get("content"), list):
            out = "\n".join(str(x.get("text") or "") for x in state["content"] if isinstance(x, dict))
        out_str = out if isinstance(out, str) else json.dumps(out) if out is not None else ""
        status = state.get("status") or ""
        tm = state.get("time") or {}
        dur = (tm.get("end") - tm.get("start")) if (isinstance(tm.get("end"), (int, float)) and isinstance(tm.get("start"), (int, float))) else None
        meta = state.get("metadata") or {}
        out_bytes = len(out_str.encode("utf-8"))
        raw_b = meta.get("raw_bytes") if isinstance(meta, dict) and meta.get("raw_bytes") is not None else out_bytes
        raw_bytes_total += int(raw_b)
        delivered_bytes_total += out_bytes

        # Classify tool
        cat = "other"
        inp_str = json.dumps(inp)
        if tname in ("read", "view_file", "read_file"):
            cat = "native_read"
            fp = str(inp.get("filePath") or inp.get("path") or inp.get("file_path") or "")
            if fp:
                if fp in read_paths:
                    counts["repeated_file_reads"] += 1
                read_paths.add(fp)
                if any(fp.endswith(mp) or mp in fp for mp in mcp_seen_paths if mp):
                    read_after_mcp_paths.add(fp)
        elif tname in ("grep", "search"):
            cat = "native_grep"
        elif tname in ("glob", "list", "ls", "find"):
            cat = "native_search_glob"
        elif tname in ("bash", "shell"):
            cat = "native_shell"
            cmd = str(inp.get("command") or "")
            if re.search(r'\bontograph(?:-mcp)?\b', cmd):
                counts["ontograph_cli"] += 1
        elif tname in ("edit", "patch", "apply_patch", "str_replace"):
            cat = "native_edit"
        elif tname in ("write", "create"):
            cat = "native_write"
        elif "ontograph" in tname:
            cat = "direct_ontograph_mcp"
            for m in re.findall(r'drizzle-orm/[A-Za-z0-9_./-]+\.ts', out_str):
                mcp_seen_paths.add(m)
        elif tname in ("execute", "codemode", "eval") and "ontograph" in inp_str:
            cat = "indirect_ontograph_mcp"
            for m in re.findall(r'drizzle-orm/[A-Za-z0-9_./-]+\.ts', out_str):
                mcp_seen_paths.add(m)
        elif tname in ("search_tools", "list_tools", "mcp_discover", "discover"):
            cat = "mcp_discovery"
        counts[cat] += 1
        if status in ("error", "failed"):
            counts["failed_tool_calls"] += 1

        tool_rows.append({
            "session_id": p.get("session_id"),
            "message_id": p.get("message_id"),
            "call_id": p.get("call_id"),
            "tool": tname,
            "category": cat,
            "status": status,
            "duration_ms": dur,
            "input": json.loads(redact(inp_str)[0]),
            "delivered_bytes": out_bytes,
            "raw_bytes": int(raw_b),
            "ontograph_compressed": bool(meta.get("ontograph_compressed")) if isinstance(meta, dict) else False,
            "output_preview": redact(out_str[:400])[0],
        })

    # Reconcile hook & MCP counts from authoritative obs_events
    hook_events = [e for e in obs_events if e.get("event") == "hook.terminal"]
    hook_modified = [e for e in hook_events if e.get("modified")]
    counts["terminal_hook_activations"] = len(hook_events)
    counts["mcp_tools_list"] = sum(1 for e in obs_events if e.get("event") == "mcp.tools_list")
    return tool_rows, {
        "counts": counts,
        "total_tool_calls": len(tool_rows),
        "raw_bytes_total": raw_bytes_total,
        "delivered_bytes_total": delivered_bytes_total,
        "hook_terminal_events": len(hook_events),
        "hook_terminal_modified": len(hook_modified),
        "hook_raw_bytes": sum(int(e.get("raw_bytes", 0) or 0) for e in hook_events),
        "hook_out_bytes": sum(int(e.get("out_bytes", 0) or 0) for e in hook_events),
        "unique_files_read": len(read_paths),
        "files_read_after_mcp": sorted(read_after_mcp_paths),
    }


def main():
    trial_id = sys.argv[1]
    entry = next(e for e in MANIFEST["execution_order"] if e["trial_id"] == trial_id)
    task_id = entry["task_id"]
    arm = entry["arm"]
    tdir = BASE / "sessions" / entry["dir"]
    if tdir.exists() and (tdir / "session_metadata.json").exists():
        raise RuntimeError(f"Refusing to overwrite existing trial directory: {tdir}")
    tdir.mkdir(parents=True, exist_ok=True)
    rt_dir = BASE / "runtime" / trial_id
    if rt_dir.exists():
        shutil.rmtree(rt_dir)
    rt_dir.mkdir(parents=True, exist_ok=True)

    task = MANIFEST["tasks"][task_id]
    commit_sha = task["commit_sha"]
    prompt = task["prompt"]
    timeout_s = int(task["max_time_s"])

    (tdir / "exact_prompt.txt").write_text(prompt)

    print(f"[{trial_id}] Resetting clean worktree at {commit_sha[:12]}...")
    repo_prep_ms = reset_worktree(commit_sha)
    env = make_isolated_xdg(rt_dir)

    if arm == "ontograph":
        arm_cfg = setup_arm_b(tdir, rt_dir, env)
        setup_ms = arm_cfg["setup_ms"]
        effective_cfg = {
            "arm": "ontograph",
            "isolation": "fresh_XDG_plus_standalone_plus_fresh_og_cache",
            "opencode_json": arm_cfg["opencode_json"],
            "plugin_installed": pathlib.Path(arm_cfg["plugin_path"]).exists(),
            "rules_installed": pathlib.Path(arm_cfg["rules_path"]).exists(),
            "rules_sha256": hashlib.sha256(arm_cfg["rules_text"].encode("utf-8")).hexdigest(),
            "ontograph_env": {"ONTOGRAPH_CACHE_DIR": env["ONTOGRAPH_CACHE_DIR"], "ONTOGRAPH_LOCAL_OBS_LOG": env["ONTOGRAPH_LOCAL_OBS_LOG"]},
            "model": "opencode/deepseek-v4.1-flash-free",
            "cli_flags": ["--standalone", "--model", "opencode/deepseek-v4.1-flash-free", "--format", "json", "--auto", "--title", trial_id],
        }
    else:
        setup_ms = 0.0
        effective_cfg = {
            "arm": "native",
            "isolation": "fresh_XDG_plus_standalone_zero_ontograph",
            "opencode_json_exists": (WT / "opencode.json").exists(),
            "plugin_exists": (WT / ".opencode/plugins/ontograph.js").exists(),
            "rules_exists": (WT / "AGENTS.md").exists(),
            "ontograph_env": {},
            "model": "opencode/deepseek-v4.1-flash-free",
            "cli_flags": ["--standalone", "--model", "opencode/deepseek-v4.1-flash-free", "--format", "json", "--auto", "--title", trial_id],
        }
    (tdir / "effective_config_redacted.json").write_text(json.dumps(effective_cfg, indent=2) + "\n")

    cmd = [
        "opencode", "run",
        "--standalone",
        "--model", "opencode/deepseek-v4.1-flash-free",
        "--format", "json",
        "--auto",
        "--title", trial_id,
        prompt,
    ]
    print(f"[{trial_id}] Starting OpenCode ({arm}, {task_id})...")
    started_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    t_start = time.monotonic()
    timed_out = False
    first_event_ms = None
    first_tool_ms = None
    raw_stdout_lines = []
    stderr_file = tdir / "raw_stderr.log"
    events_file = tdir / "raw_events.jsonl"
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(WT), env=env,
            stdout=subprocess.PIPE, stderr=open(stderr_file, "w", encoding="utf-8"),
            text=True, bufsize=1,
        )
        assert proc.stdout is not None
        with open(events_file, "w", encoding="utf-8") as ef:
            while True:
                if time.monotonic() - t_start > timeout_s:
                    timed_out = True
                    proc.kill()
                    break
                ln = proc.stdout.readline()
                if not ln:
                    if proc.poll() is not None:
                        break
                    time.sleep(0.05)
                    continue
                now_ms = round((time.monotonic() - t_start) * 1000.0, 2)
                if first_event_ms is None:
                    first_event_ms = now_ms
                if first_tool_ms is None and ('"type":"tool"' in ln or '"tool_use"' in ln):
                    first_tool_ms = now_ms
                safe_ln, _ = redact(ln)
                ef.write(safe_ln)
                ef.flush()
                raw_stdout_lines.append(safe_ln)
        proc_rc = proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
        proc_rc = -9
    wall_ms = round((time.monotonic() - t_start) * 1000.0, 2)
    finished_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    rusage_child = resource.getrusage(resource.RUSAGE_CHILDREN)

    sid = extract_session_id(events_file)
    print(f"[{trial_id}] Finished rc={proc_rc} timed_out={timed_out} wall_ms={wall_ms} session_id={sid}")

    # Export session via documented CLI
    export_ok = False
    if sid:
        ex = run_cmd(["opencode", "session", "export", sid, "--standalone"], cwd=str(WT), env=env, timeout=60)
        if ex.returncode == 0 and ex.stdout.strip():
            safe_exp, _ = redact(ex.stdout)
            (tdir / "session_export.json").write_text(safe_exp)
            export_ok = True
        else:
            (tdir / "session_export.json").write_text(json.dumps({"export_error": ex.stderr[:500], "rc": ex.returncode}) + "\n")
    else:
        (tdir / "session_export.json").write_text(json.dumps({"export_error": "no_session_id_found"}) + "\n")

    # Parse DB for exact per-request usage & tool calls
    db_path = rt_dir / "data/opencode/opencode.db"
    db_info, ledger, parts, msgs = parse_usage_from_db(db_path, sid or "", trial_id, task_id) if sid else ({"available": False}, [], [], [])

    # Check child session exports if any
    for c_sid in db_info.get("scope_session_ids", []):
        if c_sid != sid:
            cex = run_cmd(["opencode", "session", "export", c_sid, "--standalone"], cwd=str(WT), env=env, timeout=60)
            if cex.returncode == 0 and cex.stdout.strip():
                safe_cexp, _ = redact(cex.stdout)
                (tdir / f"child_session_export_{c_sid}.json").write_text(safe_cexp)

    # Read OntoGraph telemetry logs
    obs_events = []
    obs_path = tdir / "ontograph_obs.jsonl"
    if obs_path.exists():
        for ln in obs_path.read_text(errors="replace").splitlines():
            try:
                obs_events.append(json.loads(ln))
            except Exception:
                pass
    server_log_events = []
    slog_path = tdir / "ontograph_server.log"
    if slog_path.exists():
        for ln in slog_path.read_text(errors="replace").splitlines():
            try:
                server_log_events.append(json.loads(ln))
            except Exception:
                pass

    # Capture git patch (exclude injected Arm B config files!)
    if arm == "ontograph":
        for rel in ["opencode.json", ".opencode", "AGENTS.md"]:
            p = WT / rel
            if p.is_dir():
                shutil.rmtree(p)
            elif p.exists():
                p.unlink()
    patch_p = run_cmd(["git", "-C", str(WT), "diff"], timeout=30)
    diffstat_p = run_cmd(["git", "-C", str(WT), "diff", "--stat"], timeout=30)
    status_p = run_cmd(["git", "-C", str(WT), "status", "--porcelain"], timeout=30)
    changed_files = [l[3:].strip() for l in status_p.stdout.splitlines() if l.strip()]
    # Include untracked file diffs? record explicitly
    (tdir / "generated.patch").write_text(patch_p.stdout)
    (tdir / "diff_stat.txt").write_text(diffstat_p.stdout)
    (tdir / "changed_files.json").write_text(json.dumps({"changed_and_untracked": changed_files, "porcelain": status_p.stdout}, indent=2) + "\n")

    # Independent deterministic acceptance + regression tests
    acc_path = BASE / task["acceptance_test"]
    t_test0 = time.monotonic()
    acc_p = run_cmd(
        [str(WT / "drizzle-orm/node_modules/.bin/tsx"), str(acc_path), str(WT)],
        cwd=str(WT / "drizzle-orm"), timeout=120,
    )
    reg_p = run_cmd(
        ["bash", "-lc", task["regression_cmd"]],
        cwd=str(WT), timeout=180,
    )
    test_ms = round((time.monotonic() - t_test0) * 1000.0, 2)
    test_log = (
        f"=== ACCEPTANCE CMD ===\n{WT / 'drizzle-orm/node_modules/.bin/tsx'} {acc_path} {WT}\n"
        f"EXIT={acc_p.returncode}\n{acc_p.stdout}\n{acc_p.stderr}\n\n"
        f"=== REGRESSION CMD ===\n{task['regression_cmd']}\n"
        f"EXIT={reg_p.returncode}\n{reg_p.stdout}\n{reg_p.stderr}\n"
    )
    (tdir / "test_output.log").write_text(test_log)

    if timed_out:
        correctness = "TIMEOUT"
    elif "rate limit" in stderr_file.read_text(errors="replace").lower() or (proc_rc != 0 and len(ledger) == 0 and "429" in stderr_file.read_text(errors="replace")):
        correctness = "RATE_LIMITED"
    elif acc_p.returncode == 0 and reg_p.returncode == 0:
        correctness = "PASS"
    elif "SUMMARY: passed=" in acc_p.stdout and not acc_p.stdout.startswith("FAIL") and re.search(r'passed=([1-9]\d*)', acc_p.stdout):
        correctness = "PARTIAL"
    else:
        correctness = "FAIL"

    # Write correctness.json
    corr = {
        "trial_id": trial_id,
        "task_id": task_id,
        "correctness": correctness,
        "acceptance_rc": acc_p.returncode,
        "acceptance_summary": next((l for l in acc_p.stdout.splitlines() if l.startswith("SUMMARY:")), None),
        "regression_rc": reg_p.returncode,
        "regression_summary": [l for l in reg_p.stdout.splitlines() if "Test Files" in l or "Tests " in l][-2:],
        "changed_files": changed_files,
        "test_duration_ms": test_ms,
        "timed_out": timed_out,
        "agent_proc_rc": proc_rc,
    }
    (tdir / "correctness.json").write_text(json.dumps(corr, indent=2) + "\n")

    # Write token_ledger.jsonl & .csv
    with open(tdir / "token_ledger.jsonl", "w", encoding="utf-8") as f:
        for row in ledger:
            f.write(json.dumps(row) + "\n")
    csv_cols = [
        "trial_id", "task_id", "session_id", "parent_session_id", "request_id", "message_id",
        "turn_index", "model", "fresh_input", "cache_read", "cache_write", "output", "reasoning",
        "normalized_input", "normalized_total", "cumulative_total", "reported_cost",
        "start_timestamp", "end_timestamp", "duration_ms", "status", "usage_source", "accounting_complete",
    ]
    with open(tdir / "token_ledger.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=csv_cols, extrasaction="ignore")
        w.writeheader()
        for row in ledger:
            w.writerow(row)

    # Compute token_summary.json
    sum_fresh = sum(r["fresh_input"] or 0 for r in ledger)
    sum_cread = sum(r["cache_read"] or 0 for r in ledger)
    sum_cwrite = sum(r["cache_write"] or 0 for r in ledger)
    sum_out = sum(r["output"] or 0 for r in ledger)
    sum_reas = sum(r["reasoning"] or 0 for r in ledger)
    sum_norm_in = sum(r["normalized_input"] or 0 for r in ledger)
    sum_norm_tot = sum(r["normalized_total"] or 0 for r in ledger)
    sum_cost = sum(float(r["reported_cost"] or 0.0) for r in ledger)
    child_sids = [x for x in db_info.get("scope_session_ids", []) if x != sid]
    child_tok = sum(r["normalized_total"] or 0 for r in ledger if r["session_id"] in child_sids)
    # Reconcile against session_v2 aggregates
    s_agg_fresh = sum(int(s.get("tokens_input") or 0) for s in db_info.get("session_v2_rows", []))
    s_agg_cread = sum(int(s.get("tokens_cache_read") or 0) for s in db_info.get("session_v2_rows", []))
    s_agg_cwrite = sum(int(s.get("tokens_cache_write") or 0) for s in db_info.get("session_v2_rows", []))
    s_agg_out = sum(int(s.get("tokens_output") or 0) for s in db_info.get("session_v2_rows", []))
    s_agg_reas = sum(int(s.get("tokens_reasoning") or 0) for s in db_info.get("session_v2_rows", []))
    reconciled = (
        sum_fresh == s_agg_fresh and sum_cread == s_agg_cread
        and sum_cwrite == s_agg_cwrite and sum_out == s_agg_out and sum_reas == s_agg_reas
    )
    tok_summary = {
        "trial_id": trial_id,
        "task_id": task_id,
        "session_id": sid,
        "child_session_ids": child_sids,
        "total_model_requests": len(ledger),
        "total_fresh_input": sum_fresh if ledger else None,
        "total_cache_read": sum_cread if ledger else None,
        "total_cache_write": sum_cwrite if ledger else None,
        "total_normalized_input": sum_norm_in if ledger else None,
        "total_output": sum_out if ledger else None,
        "total_reasoning": sum_reas if ledger else None,
        "total_normalized_tokens": sum_norm_tot if ledger else None,
        "total_reported_cost": sum_cost,
        "prompt_cache_read_ratio": round(sum_cread / sum_norm_in, 4) if sum_norm_in > 0 else None,
        "child_session_tokens": child_tok,
        "schema_hints_seen": sorted(set(r["schema_hint"] for r in ledger)),
        "session_v2_reconciliation": {
            "tokens_input": s_agg_fresh,
            "tokens_cache_read": s_agg_cread,
            "tokens_cache_write": s_agg_cwrite,
            "tokens_output": s_agg_out,
            "tokens_reasoning": s_agg_reas,
            "exact_match_with_ledger": reconciled,
        },
        "raw_message_samples": db_info.get("raw_message_samples", []),
        "accounting_complete": bool(ledger) and export_ok and reconciled and all(r["accounting_complete"] for r in ledger),
        "export_ok": export_ok,
    }
    (tdir / "token_summary.json").write_text(json.dumps(tok_summary, indent=2) + "\n")

    # Tool calls & summary
    tool_rows, tool_summary = classify_tools(parts, events_file, obs_events)
    with open(tdir / "tool_calls.jsonl", "w", encoding="utf-8") as f:
        for tr in tool_rows:
            f.write(json.dumps(tr) + "\n")
    (tdir / "tool_summary.json").write_text(json.dumps(tool_summary, indent=2) + "\n")

    # OntoGraph telemetry (authoritative from server_log + obs_log)
    gnn_events = [e for e in server_log_events if "ranker" in e or "gnn" in json.dumps(e).lower() or e.get("msg", "").startswith(("locate_bug", "mcp.route", "route"))]
    mcp_calls_obs = [e for e in obs_events if str(e.get("event", "")).startswith("mcp.tool")]
    og_tel = {
        "arm": arm,
        "obs_events_count": len(obs_events),
        "server_log_events_count": len(server_log_events),
        "mcp_initialize_count": sum(1 for e in obs_events if e.get("event") == "mcp.initialize"),
        "mcp_tools_list_count": sum(1 for e in obs_events if e.get("event") == "mcp.tools_list"),
        "mcp_tool_call_events": mcp_calls_obs,
        "hook_terminal_events": [e for e in obs_events if e.get("event") == "hook.terminal"],
        "gnn_related_server_log_events": gnn_events,
        "all_obs_events": obs_events[:200],
        "all_server_log_events": server_log_events[:200],
    }
    (tdir / "ontograph_telemetry.json").write_text(json.dumps(og_tel, indent=2) + "\n")

    # Timing & memory
    timing = {
        "repo_prep_ms": repo_prep_ms,
        "arm_setup_ms": setup_ms,
        "time_to_first_event_ms": first_event_ms,
        "time_to_first_tool_ms": first_tool_ms,
        "wall_clock_ms": wall_ms,
        "acceptance_and_regression_test_ms": test_ms,
        "started_at_utc": started_utc,
        "finished_at_utc": finished_utc,
    }
    (tdir / "timing.json").write_text(json.dumps(timing, indent=2) + "\n")
    (tdir / "memory_usage.json").write_text(json.dumps({
        "rusage_children_maxrss_kib": rusage_child.ru_maxrss,
        "og_cache_bytes": sum(f.stat().st_size for f in (rt_dir / "og_cache").rglob("*") if f.is_file()) if (rt_dir / "og_cache").exists() else 0,
    }, indent=2) + "\n")

    # Build human-readable conversation transcript (redacted, preserving byte counts)
    tr_lines = [f"# Conversation Transcript — {trial_id} ({arm}, {task_id})", "", f"- Session ID: `{sid}`", f"- Model: `opencode/deepseek-v4.1-flash-free`", f"- Commit: `{commit_sha}`", ""]
    orig_tr_bytes = 0
    for m in msgs:
        try:
            md = json.loads(m["data"] or "{}")
        except Exception:
            md = {}
        role = md.get("role") or m.get("type") or "unknown"
        tr_lines.append(f"## [{m.get('seq', '')}] {role.upper()} (`{m['id']}`)")
        if md.get("tokens"):
            tr_lines.append(f"- Tokens: `{json.dumps(md['tokens'])}`")
        if md.get("error"):
            tr_lines.append(f"- Error: `{json.dumps(md['error'])}`")
        for p in [x for x in parts if x.get("message_id") == m["id"]]:
            try:
                pd = json.loads(p["data"] or "{}")
            except Exception:
                pd = {}
            ptype = p.get("type")
            if ptype == "text":
                txt = str(pd.get("text") or "")
                orig_tr_bytes += len(txt.encode("utf-8"))
                tr_lines.append(redact(txt)[0])
            elif ptype == "reasoning":
                rtxt = str(pd.get("text") or "")
                orig_tr_bytes += len(rtxt.encode("utf-8"))
                tr_lines.append(f"*[reasoning part: {len(rtxt)} chars]*")
            elif ptype == "tool":
                st = pd.get("state") or {}
                out_raw = st.get("output")
                if out_raw is None and isinstance(st.get("content"), list):
                    out_raw = "\n".join(str(x.get("text") or "") for x in st["content"] if isinstance(x, dict))
                out_s = out_raw if isinstance(out_raw, str) else json.dumps(out_raw) if out_raw is not None else ""
                orig_tr_bytes += len(out_s.encode("utf-8"))
                tname_tr = pd.get("name") or pd.get("tool")
                tr_lines.append(f"### Tool `{tname_tr}` (`{st.get('status')}`)")
                tr_lines.append(f"- Input: `{redact(json.dumps(st.get('input')))[0][:1200]}`")
                tr_lines.append(f"- Output ({len(out_s.encode('utf-8'))} bytes):")
                tr_lines.append("```text")
                tr_lines.append(redact(out_s)[0][:4000])
                tr_lines.append("```")
        tr_lines.append("")
    (tdir / "conversation_transcript.md").write_text("\n".join(tr_lines))

    # Session metadata
    meta = {
        "trial_id": trial_id,
        "task_id": task_id,
        "arm": arm,
        "session_id": sid,
        "child_session_ids": child_sids,
        "commit_sha": commit_sha,
        "model": "opencode/deepseek-v4.1-flash-free",
        "prompt_sha256": task["prompt_sha256"],
        "started_at_utc": started_utc,
        "finished_at_utc": finished_utc,
        "proc_rc": proc_rc,
        "timed_out": timed_out,
        "export_ok": export_ok,
        "original_transcript_payload_bytes": orig_tr_bytes,
    }
    (tdir / "session_metadata.json").write_text(json.dumps(meta, indent=2) + "\n")

    # Trial report
    gnn_applied_info = "N/A (native arm)"
    if arm == "ontograph":
        gnn_applied_info = f"server_log_gnn_events={len(gnn_events)} (verify ontograph_telemetry.json)"
    report = f"""# Trial Report — {trial_id} (`{entry['dir']}`)

1. **Trial ID:** `{trial_id}`
2. **OpenCode Session ID:** `{sid}` (children: `{child_sids}`)
3. **Task Prompt (`sha256={task['prompt_sha256'][:16]}...`):** {prompt[:200]}...
4. **Repository Commit SHA:** `{commit_sha}`
5. **Model & Provider:** `opencode/deepseek-v4.1-flash-free`
6. **OntoGraph Enabled:** `{arm == 'ontograph'}`
7. **Fresh Input Tokens:** `{tok_summary['total_fresh_input']}`
8. **Cached Read Tokens:** `{tok_summary['total_cache_read']}`
9. **Cache Write Tokens:** `{tok_summary['total_cache_write']}`
10. **Output Tokens:** `{tok_summary['total_output']}`
11. **Reasoning Tokens:** `{tok_summary['total_reasoning']}`
12. **Normalized Total Tokens:** `{tok_summary['total_normalized_tokens']}`
13. **Model Request Count:** `{tok_summary['total_model_requests']}`
14. **Native Tool Calls:** read=`{tool_summary['counts']['native_read']}` grep=`{tool_summary['counts']['native_grep']}` glob=`{tool_summary['counts']['native_search_glob']}` shell=`{tool_summary['counts']['native_shell']}` edit=`{tool_summary['counts']['native_edit']}` write=`{tool_summary['counts']['native_write']}`
15. **MCP Tool Calls:** direct=`{tool_summary['counts']['direct_ontograph_mcp']}` indirect=`{tool_summary['counts']['indirect_ontograph_mcp']}` discovery=`{tool_summary['counts']['mcp_discovery']}` tools_list=`{tool_summary['counts']['mcp_tools_list']}`
16. **Terminal Hook Activations:** `{tool_summary['hook_terminal_events']}` (modified: `{tool_summary['hook_terminal_modified']}`)
17. **GNN Activation:** `{gnn_applied_info}`
18. **Wall-Clock Time:** `{wall_ms} ms` (test verification separate: `{test_ms} ms`)
19. **Generated Changes:** `{changed_files}`
20. **Test Results:** acceptance_rc=`{acc_p.returncode}` ({corr['acceptance_summary']}), regression_rc=`{reg_p.returncode}`
21. **Final Correctness:** `{correctness}`
22. **Accounting Completeness:** `{tok_summary['accounting_complete']}` (exact_match_with_session_v2=`{reconciled}`, schema_hints=`{tok_summary['schema_hints_seen']}`)
"""
    (tdir / "trial_report.md").write_text(report)

    # Checksums
    ck_lines = []
    for f in sorted(tdir.iterdir()):
        if f.is_file() and f.name != "artifact_checksums.txt":
            ck_lines.append(f"{sha256_file(f)}  {f.name}")
    (tdir / "artifact_checksums.txt").write_text("\n".join(ck_lines) + "\n")

    print(f"[{trial_id}] DONE correctness={correctness} tokens={tok_summary['total_normalized_tokens']} fresh={tok_summary['total_fresh_input']} cache={tok_summary['total_cache_read']} out={tok_summary['total_output']} reas={tok_summary['total_reasoning']} reqs={tok_summary['total_model_requests']} reconciled={reconciled} tools={tool_summary['total_tool_calls']} hooks={tool_summary['hook_terminal_events']} mcp_obs={len(mcp_calls_obs)}")


if __name__ == "__main__":
    main()
