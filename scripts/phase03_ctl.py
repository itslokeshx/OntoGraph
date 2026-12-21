"""Persistent local launcher & live monitor for Phase 3C unattended graph generation.

Supports: start | status | pause | resume | recover-failures
Runs detached via setsid --fork at normal CPU priority, wrapped in temporary systemd-inhibit
(prevents idle/sleep suspend while keeping display blanking enabled; auto-released on exit).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from phase03_resilience import (  # noqa: E402
    CpuSampler,
    read_power_status,
    read_ram_and_swap,
    read_thermal_status,
)

OUT_DIR = REPO_ROOT / "data/phase03/full_generation"
WORK_ROOT = REPO_ROOT / "data/phase03_batch"
CKPT_DIR = OUT_DIR / "checkpoints"
LOGS_DIR = OUT_DIR / "logs"
PID_FILE = CKPT_DIR / "daemon.pid"
LOG_FILE = LOGS_DIR / "daemon.log"
RUNNER_SH = CKPT_DIR / "run_full.sh"
TARGETS = {"validation": 1955, "train": 13277}


def _is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        stat_p = Path(f"/proc/{pid}/stat")
        return not (
            stat_p.is_file() and " Z " in stat_p.read_text(encoding="utf-8", errors="ignore")
        )
    except OSError:
        return False


def _read_pid() -> int | None:
    if not PID_FILE.is_file():
        return None
    try:
        return int(PID_FILE.read_text(encoding="utf-8").strip())
    except ValueError:
        return None


def _dir_mb(path: Path) -> float:
    if not path.exists():
        return 0.0
    total = 0
    for dp, _dns, fns in os.walk(path, followlinks=False):
        for fn in fns:
            fp = Path(dp) / fn
            try:
                if not fp.is_symlink():
                    total += fp.stat().st_size
            except OSError:
                continue
    return total / 1e6


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _latest_log_metrics() -> dict[str, Any]:
    if not LOG_FILE.is_file():
        return {"cpm": 0.0, "cpm10": 0.0, "workers": 0, "last_line": ""}
    tail = LOG_FILE.read_text(encoding="utf-8", errors="ignore").splitlines()[-100:]
    for ln in reversed(tail):
        if "cpm=" in ln:
            m_cpm = re.search(r"cpm=([0-9.]+)", ln)
            m_c10 = re.search(r"cpm10=([0-9.]+)", ln)
            m_w = re.search(r"(?:workers|w)=([0-9]+)", ln)
            return {
                "cpm": float(m_cpm.group(1)) if m_cpm else 0.0,
                "cpm10": float(m_c10.group(1)) if m_c10 else 0.0,
                "workers": int(m_w.group(1)) if m_w else 0,
                "last_line": ln,
            }
    return {"cpm": 0.0, "cpm10": 0.0, "workers": 0, "last_line": ""}


def _inhibit_active() -> bool:
    try:
        out = subprocess.check_output(
            ["systemd-inhibit", "--list", "--no-pager"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5.0,
        )
        return "OntoGraph Phase 3C" in out
    except (OSError, subprocess.SubprocessError):
        return False


def _count_split(split: str) -> dict[str, Any]:
    sdir = OUT_DIR / "shards" / split
    done_ids: set[str] = set()
    fail_ids: set[str] = set()
    retryable = 0
    latest_ckpt = "none"
    if sdir.is_dir():
        manifests = sorted(sdir.glob("shard_*.manifest.json"))
        if manifests:
            latest_ckpt = manifests[-1].name
        for mf_p in manifests:
            try:
                mf = json.loads(mf_p.read_text(encoding="utf-8"))
                for iid in mf.get("succeeded_ids", []):
                    done_ids.add(str(iid))
                for fr in mf.get("failed_records", []):
                    fid = str(fr.get("instance_id", ""))
                    if fid:
                        fail_ids.add(fid)
            except (OSError, json.JSONDecodeError):
                continue
    unresolved_fails = fail_ids - done_ids
    fl_p = CKPT_DIR / f"{split}_failures.jsonl"
    if fl_p.is_file():
        for ln in fl_p.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ln.strip():
                try:
                    fr = json.loads(ln)
                    if fr.get("instance_id") in unresolved_fails and fr.get("retryable"):
                        retryable += 1
                except json.JSONDecodeError:
                    continue
    state = _read_json(CKPT_DIR / f"{split}_state.json")
    target = TARGETS[split]
    return {
        "target": target,
        "completed": len(done_ids),
        "failed": len(unresolved_fails),
        "retryable_failed": retryable,
        "remaining": max(0, target - len(done_ids) - len(unresolved_fails)),
        "latest_checkpoint": latest_ckpt,
        "shards_mb": round(_dir_mb(sdir), 2),
        "telemetry": state.get("telemetry") or {},
    }


def _write_runner_script(
    *,
    initial_workers: int,
    min_workers: int,
    max_workers: int,
    fixed_workers: bool,
    batch_size: int,
    flush_every: int,
    flush_interval_s: float,
    retry: bool,
    retry_all: bool,
    recover_unsealed: bool,
    inhibit: bool,
) -> None:
    CKPT_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    flags = ""
    if retry_all:
        flags += " --retry-all-failed"
    elif retry:
        flags += " --retry-failed"
    if fixed_workers:
        flags += " --fixed-workers"
    if recover_unsealed:
        flags += " --recover-unsealed"

    inhibit_prefix = ""
    if inhibit and shutil.which("systemd-inhibit"):
        inhibit_prefix = (
            'systemd-inhibit --what=idle:sleep:handle-lid-switch '
            '--who="OntoGraph Phase 3C" '
            '--why="Unattended graph generation in progress" '
            '--mode=block '
        )

    body = f"""#!/usr/bin/env bash
set -euo pipefail
cd "{REPO_ROOT}"
echo "$$" > "{PID_FILE}"
echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] START $$ w={initial_workers}-{max_workers} f={flush_every}"
child_pid=""
on_term() {{
  echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] DAEMON_FORWARD_TERM child=$child_pid"
  touch "{CKPT_DIR}/.validation.stop" "{CKPT_DIR}/.train.stop" 2>/dev/null || true
  if [ -n "$child_pid" ]; then
    pkill -TERM -P "$child_pid" 2>/dev/null || true
    kill -TERM "$child_pid" 2>/dev/null || true
    wait "$child_pid" || true
  fi
  rm -f "{CKPT_DIR}/.validation.stop" "{CKPT_DIR}/.train.stop" 2>/dev/null || true
  exit 0
}}
trap on_term TERM INT

for SPLIT in validation train; do
  rm -f "{CKPT_DIR}/.${{SPLIT}}.stop"
  echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] SPLIT_START $SPLIT"
  {inhibit_prefix}uv run --offline --locked --extra dev --with pyarrow==26.0.1 \\
    python scripts/run_phase03_batch.py \\
    --split "$SPLIT" \\
    --dataset-dir Corpus/OntoGraph-20K-v1.1 \\
    --eligibility-dir data/phase03/eligibility \\
    --work-root "{WORK_ROOT}" \\
    --out-dir "{OUT_DIR}" \\
    --batch-size {batch_size} \\
    --flush-every {flush_every} \\
    --flush-interval-s {flush_interval_s} \\
    --initial-workers {initial_workers} \\
    --min-workers {min_workers} \\
    --max-workers {max_workers} \\
    --min-free-disk-gb 10.0 \\
    --min-avail-ram-gb 2.0 \\
    --watchdog-timeout-s 300.0{flags} &
  child_pid=$!
  wait "$child_pid"
  child_pid=""
  echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] SPLIT_DONE $SPLIT"
done

echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] FINALIZE_START"
uv run --offline --locked --extra dev --with pyarrow==26.0.1 python scripts/finalize_phase03_full.py
echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] DAEMON_COMPLETE"
"""
    RUNNER_SH.write_text(body, encoding="utf-8")
    os.chmod(RUNNER_SH, 0o755)


def cmd_start(
    args: argparse.Namespace, *, retry: bool = False, retry_all: bool = False
) -> None:
    existing = _read_pid()
    if existing is not None and _is_alive(existing):
        print(f"Already running (PID {existing}). Run `status` or `pause` first.")
        return
    _write_runner_script(
        initial_workers=args.initial_workers,
        min_workers=args.min_workers,
        max_workers=args.workers,
        fixed_workers=args.fixed_workers,
        batch_size=args.batch_size,
        flush_every=args.flush_every,
        flush_interval_s=args.flush_interval_s,
        retry=retry,
        retry_all=retry_all,
        recover_unsealed=args.recover_unsealed,
        inhibit=not args.no_inhibit,
    )
    with LOG_FILE.open("a", encoding="utf-8") as log_fh:
        subprocess.Popen(
            ["setsid", "--fork", str(RUNNER_SH)],
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            close_fds=True,
            cwd=str(REPO_ROOT),
        )
    pid = None
    for _ in range(20):
        time.sleep(0.15)
        pid = _read_pid()
        if pid is not None and _is_alive(pid):
            break
    print(f"STARTED detached PID={pid} log={LOG_FILE} out_dir={OUT_DIR}")


def _batch_procs_alive() -> bool:
    try:
        out = subprocess.check_output(
            ["pgrep", "-f", "[p]ython scripts/run_phase03_batch.py"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        return bool(out.strip())
    except subprocess.CalledProcessError:
        return False


def cmd_pause() -> None:
    pid = _read_pid()
    running = pid is not None and _is_alive(pid)
    if not running and not _batch_procs_alive():
        print("Not running.")
        return
    for sp in ("validation", "train"):
        (CKPT_DIR / f".{sp}.stop").write_text("pause\n", encoding="utf-8")
    if running and pid is not None:
        os.kill(pid, signal.SIGTERM)
    print(f"Sent cooperative pause + SIGTERM to PID={pid}; flushing active work...")
    for _ in range(240):
        if (pid is None or not _is_alive(pid)) and not _batch_procs_alive():
            print("Paused cleanly (all locks released).")
            return
        time.sleep(1.0)
    print(f"Still flushing after 240s (PID={pid}); check `{LOG_FILE}`.")


def cmd_status() -> None:
    cpu_s = CpuSampler()
    time.sleep(0.2)
    cpu_pct = cpu_s.sample_pct()
    pid = _read_pid()
    running = pid is not None and _is_alive(pid)
    val = _count_split("validation")
    trn = _count_split("train")
    total_target = val["target"] + trn["target"]
    total_done = val["completed"] + trn["completed"]
    total_fail = val["failed"] + trn["failed"]
    total_rem = max(0, total_target - total_done - total_fail)
    pct = (total_done / total_target) * 100.0 if total_target else 0.0
    lm = _latest_log_metrics()
    active_tel = trn["telemetry"] or val["telemetry"] or {}
    net = _read_json(CKPT_DIR / "network_state.json") or active_tel.get("network") or {}
    cpm_sess = lm["cpm"]
    cpm_10m = lm["cpm10"] or float(active_tel.get("rolling_10m_cpm", 0.0) or 0.0)
    rate_eta = cpm_10m if cpm_10m > 0 else cpm_sess
    eta_h = (total_rem / rate_eta) / 60.0 if rate_eta > 0 else 0.0
    ram = read_ram_and_swap()
    th = read_thermal_status()
    pwr = read_power_status()
    free_disk_gb = shutil.disk_usage(REPO_ROOT).free / (1024**3)
    load1, load5, load15 = os.getloadavg()
    pers_mb = val["shards_mb"] + trn["shards_mb"]
    inhibit = _inhibit_active()
    workers_cur = active_tel.get("workers_current") or lm["workers"] or "?"
    workers_max = active_tel.get("workers_max") or "?"
    workers_ceil = active_tel.get("workers_ceiling") or workers_max
    workers_rsn = active_tel.get("workers_reason") or "n/a"
    temp_str = f"{th['cpu_temp_c']:.1f}°C" if th["cpu_temp_c"] is not None else "n/a"
    cpu_str = f"{cpu_pct:.1f}%" if cpu_pct is not None else "n/a"
    ac_str = "AC" if pwr["ac_online"] else ("BAT" if pwr["ac_online"] is False else "?")
    bat_str = f"{pwr['battery_pct']}%" if pwr["battery_pct"] is not None else "n/a"
    net_state = net.get("state", "ONLINE")
    outages = net.get("outage_count", 0)
    requeued = net.get("total_requeued_cases", 0)
    recovered = int(active_tel.get("crash_recovered_on_start", 0) or 0)
    last_flush = active_tel.get("last_flush_utc") or "n/a"

    print(f"STATE:       {'RUNNING' if running else 'STOPPED'} (PID={pid}) | inhibit={inhibit}")
    print(
        f"OVERALL:     {total_done:,}/{total_target:,} ({pct:.2f}%) | "
        f"rem={total_rem:,} | fail={total_fail:,}"
    )
    print(
        f"VALIDATION:  {val['completed']:,}/{val['target']:,} | fail={val['failed']} "
        f"(retryable={val['retryable_failed']}) | ckpt={val['latest_checkpoint']}"
    )
    print(
        f"TRAIN:       {trn['completed']:,}/{trn['target']:,} | fail={trn['failed']} "
        f"(retryable={trn['retryable_failed']}) | ckpt={trn['latest_checkpoint']}"
    )
    unflushed = int(active_tel.get("unflushed_sealed_graphs", 0) or 0)
    in_flight_repos = active_tel.get("in_flight_repos") or []
    rec_rem = float(active_tel.get("workers_recovery_remaining_s", 0.0) or 0.0)
    rec_str = f" | recover_in={rec_rem:.0f}s" if rec_rem > 0 else ""
    print(
        f"WORKERS:     {workers_cur} (ceiling={workers_ceil}, max={workers_max}, "
        f"reason={workers_rsn}{rec_str})"
    )
    if in_flight_repos:
        names = ", ".join(
            f"{r['repo_slug']}{' [H]' if r.get('is_heavy') else ''}({r.get('cases_total')})"
            for r in in_flight_repos
        )
        print(f"IN_FLIGHT:   {names} | sealed_unflushed={unflushed}")
    print(
        f"THROUGHPUT:  session={cpm_sess:.2f} | rolling_10m={cpm_10m:.2f} cases/min | "
        f"ETA={eta_h:.2f} h"
    )
    print(
        f"NETWORK:     {net_state} | outages={outages} | requeued={requeued} | "
        f"next_probe={net.get('next_probe_utc') or 'n/a'}"
    )
    print(
        f"RECOVERY:    crash_recovered={recovered} | last_flush={last_flush}"
    )
    print(
        f"CPU/TEMP:    cpu={cpu_str} | load={load1:.2f},{load5:.2f},{load15:.2f} | "
        f"temp={temp_str} | throttles={th['throttle_events']}"
    )
    print(
        f"MEM/DISK:    RAM={ram['used']/1024**3:.2f}/{ram['total']/1024**3:.2f} GiB "
        f"(avail {ram['avail']/1024**3:.2f}) | swap={ram['swap_used']/1024**2:.0f} MB | "
        f"disk_free={free_disk_gb:.1f} GiB | shards={pers_mb:.2f} MB"
    )
    print(f"POWER:       {ac_str} | battery={bat_str} ({pwr['battery_status']})")
    if lm["last_line"]:
        print(f"LAST_LOG:    {lm['last_line']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Control local Phase 3C full generation daemon.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("start", "resume", "recover-failures"):
        p = sub.add_parser(name)
        p.add_argument("--initial-workers", type=int, default=3)
        p.add_argument("--min-workers", type=int, default=2)
        p.add_argument("--workers", type=int, default=3, help="Max worker ceiling (default 3).")
        p.add_argument("--fixed-workers", action="store_true")
        p.add_argument("--batch-size", type=int, default=250)
        p.add_argument("--flush-every", type=int, default=20)
        p.add_argument("--flush-interval-s", type=float, default=60.0)
        p.add_argument("--retry-all-failed", action="store_true")
        p.add_argument("--recover-unsealed", action="store_true")
        p.add_argument("--no-inhibit", action="store_true")
    sub.add_parser("status")
    sub.add_parser("pause")
    args = parser.parse_args()

    if args.cmd in ("start", "resume"):
        cmd_start(args, retry=False, retry_all=args.retry_all_failed)
    elif args.cmd == "recover-failures":
        cmd_start(args, retry=True, retry_all=args.retry_all_failed)
    elif args.cmd == "pause":
        cmd_pause()
    elif args.cmd == "status":
        cmd_status()


if __name__ == "__main__":
    main()
