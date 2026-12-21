"""Persistent local launcher & live monitor for Phase 3C full graph generation.

Supports: start | status | pause | resume | recover-failures
Runs detached via setsid --fork (nice -n 10) so generation continues independently of
any terminal or AI agent session while keeping the laptop responsive.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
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


def _read_ram_summary() -> tuple[float, float, float]:
    info: dict[str, int] = {}
    for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":"):
            info[parts[0].rstrip(":")] = int(parts[1]) * 1024
    tot = info.get("MemTotal", 0) / (1024**3)
    avail = info.get("MemAvailable", 0) / (1024**3)
    return (max(0.0, tot - avail), avail, tot)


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


def _latest_cpm() -> tuple[float, str]:
    if not LOG_FILE.is_file():
        return 0.0, ""
    tail = LOG_FILE.read_text(encoding="utf-8", errors="ignore").splitlines()[-80:]
    cpm = 0.0
    last_line = ""
    for ln in reversed(tail):
        if "cpm=" in ln and not last_line:
            last_line = ln
            m = re.search(r"cpm=([0-9.]+)", ln)
            if m:
                cpm = float(m.group(1))
            break
    return cpm, last_line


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
    target = TARGETS[split]
    return {
        "target": target,
        "completed": len(done_ids),
        "failed": len(unresolved_fails),
        "retryable_failed": retryable,
        "remaining": max(0, target - len(done_ids) - len(unresolved_fails)),
        "latest_checkpoint": latest_ckpt,
        "shards_mb": round(_dir_mb(sdir), 2),
    }


def _write_runner_script(*, workers: int, batch_size: int, flush_every: int, retry: bool) -> None:
    CKPT_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    retry_flag = " --retry-failed" if retry else ""
    body = f"""#!/usr/bin/env bash
set -euo pipefail
cd "{REPO_ROOT}"
echo "$$" > "{PID_FILE}"
echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] START pid=$$ w={workers} b={batch_size} f={flush_every}"
child_pid=""
on_term() {{
  echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] DAEMON_FORWARD_TERM child=$child_pid"
  if [ -n "$child_pid" ]; then
    pkill -TERM -P "$child_pid" 2>/dev/null || true
    kill -TERM "$child_pid" 2>/dev/null || true
    wait "$child_pid" || true
  fi
  exit 0
}}
trap on_term TERM INT

for SPLIT in validation train; do
  echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] SPLIT_START $SPLIT"
  nice -n 10 uv run --offline --locked --extra dev --with pyarrow==26.0.1 \\
    python scripts/run_phase03_batch.py \\
    --split "$SPLIT" \\
    --dataset-dir Corpus/OntoGraph-20K-v1.1 \\
    --eligibility-dir data/phase03/eligibility \\
    --work-root "{WORK_ROOT}" \\
    --out-dir "{OUT_DIR}" \\
    --batch-size {batch_size} \\
    --flush-every {flush_every} \\
    --max-workers {workers} \\
    --min-free-disk-gb 10.0 \\
    --min-avail-ram-gb 2.0 \\
    --watchdog-timeout-s 300.0{retry_flag} &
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


def cmd_start(args: argparse.Namespace, *, retry: bool = False) -> None:
    existing = _read_pid()
    if existing is not None and _is_alive(existing):
        print(f"Already running (PID {existing}). Run `status` or `pause` first.")
        return
    _write_runner_script(
        workers=args.workers,
        batch_size=args.batch_size,
        flush_every=args.flush_every,
        retry=retry,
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
    # Wait briefly for wrapper script to record its PID.
    pid = None
    for _ in range(20):
        time.sleep(0.15)
        pid = _read_pid()
        if pid is not None and _is_alive(pid):
            break
    print(f"STARTED detached PID={pid} log={LOG_FILE} out_dir={OUT_DIR}")


def cmd_pause() -> None:
    pid = _read_pid()
    if pid is None or not _is_alive(pid):
        print("Not running.")
        return
    os.kill(pid, signal.SIGTERM)
    print(f"Sent graceful SIGTERM to PID={pid}; waiting for active repo/shard flush...")
    for _ in range(120):
        if not _is_alive(pid):
            print("Paused cleanly.")
            return
        time.sleep(1.0)
    print(f"Still flushing after 120s (PID={pid}); check `{LOG_FILE}`.")


def cmd_status() -> None:
    pid = _read_pid()
    running = pid is not None and _is_alive(pid)
    val = _count_split("validation")
    trn = _count_split("train")
    total_target = val["target"] + trn["target"]
    total_done = val["completed"] + trn["completed"]
    total_fail = val["failed"] + trn["failed"]
    total_rem = max(0, total_target - total_done - total_fail)
    pct = (total_done / total_target) * 100.0 if total_target else 0.0
    cpm, last_line = _latest_cpm()
    eta_h = (total_rem / cpm) / 60.0 if cpm > 0 else 0.0
    used_gb, avail_gb, tot_gb = _read_ram_summary()
    free_disk_gb = shutil.disk_usage(REPO_ROOT).free / (1024**3)
    load1, load5, load15 = os.getloadavg()
    pers_mb = val["shards_mb"] + trn["shards_mb"]

    print(f"STATE:       {'RUNNING' if running else 'STOPPED'} (PID={pid})")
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
    print(f"THROUGHPUT:  {cpm:.2f} cases/min | ETA={eta_h:.2f} h (measured session rate)")
    print(
        f"RESOURCES:   load={load1:.2f},{load5:.2f},{load15:.2f} | "
        f"RAM={used_gb:.2f}/{tot_gb:.2f} GiB (avail {avail_gb:.2f}) | "
        f"disk_free={free_disk_gb:.1f} GiB | shards={pers_mb:.2f} MB"
    )
    if last_line:
        print(f"LAST_LOG:    {last_line}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Control local Phase 3C full generation daemon.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("start", "resume", "recover-failures"):
        p = sub.add_parser(name)
        p.add_argument("--workers", type=int, default=4)
        p.add_argument("--batch-size", type=int, default=250)
        p.add_argument("--flush-every", type=int, default=50)
    sub.add_parser("status")
    sub.add_parser("pause")
    args = parser.parse_args()

    if args.cmd in ("start", "resume"):
        cmd_start(args, retry=False)
    elif args.cmd == "recover-failures":
        cmd_start(args, retry=True)
    elif args.cmd == "pause":
        cmd_pause()
    elif args.cmd == "status":
        cmd_status()


if __name__ == "__main__":
    main()
