"""Resilience, telemetry, network outage, power, and adaptive concurrency helpers for Phase 3C.

Pure stdlib module shared by run_phase03_batch.py and phase03_ctl.py so all outage,
thermal, swap, battery, rolling-throughput, and adaptive-scaling rules can be unit-tested
without disconnecting the host network or touching Phase 1/2 code.
"""

from __future__ import annotations

import email.utils
import json
import os
import random
import re
import time
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

BACKOFF_SCHEDULE_S: tuple[float, ...] = (5.0, 10.0, 20.0, 30.0, 60.0, 120.0)
CRITICAL_BATTERY_PCT = 15
HIGH_THERMAL_C = 90.0
EMERGENCY_THERMAL_C = 95.0
RECOVERY_COOL_TEMP_C = 82.0
SCALE_UP_THERMAL_C = 85.0
THROTTLE_BURST_THRESHOLD = 500

_CONNECTIVITY_TOKENS: tuple[str, ...] = (
    "could not resolve host",
    "temporary failure in name resolution",
    "name or service not known",
    "network is unreachable",
    "connection reset",
    "connection refused",
    "connection timed out",
    "failed to connect",
    "empty reply from server",
    "early eof",
    "unexpected disconnect",
    "broken pipe",
    "tls",
    "ssl_error",
    "gnutls",
    "recv failure",
    "http 429",
    "returned error: 429",
    "too many requests",
    "secondary rate limit",
    "rate limit",
    "returned error: 500",
    "returned error: 502",
    "returned error: 503",
    "returned error: 504",
    "http 500",
    "http 502",
    "http 503",
    "http 504",
    "502 bad gateway",
    "503 service unavailable",
    "504 gateway timeout",
    "unable to access 'https://github.com/",
    "transfer closed with outstanding read data",
    "the remote end hung up unexpectedly",
    "rpc failed",
)
_REPO_SPECIFIC_TOKENS: tuple[str, ...] = (
    "repository not found",
    "returned error: 404",
    "http 404",
    "does not appear to be a git repository",
    "could not find remote ref",
    "not our ref",
    "head mismatch",
    "returned error: 451",
    "repository unavailable",
)
_STALE_LOCK_TOKENS: tuple[str, ...] = (
    "shallow.lock",
    "index.lock",
    "config.lock",
    "packed-refs.lock",
    "head.lock",
    "unable to create",
    "shallow file has changed",
)
_RETRY_AFTER_RE = re.compile(r"retry-after\s*[:=]\s*([^\r\n;]+)", re.IGNORECASE)


def parse_retry_after(value: str | None, *, now_ts: float | None = None) -> float | None:
    """Parse HTTP Retry-After header (integer seconds or HTTP-date) into bounded seconds."""
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    try:
        secs = float(raw)
        return max(0.0, secs)
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        base = time.time() if now_ts is None else now_ts
        return max(0.0, dt.timestamp() - base)
    except (TypeError, ValueError, OverflowError):
        return None


def extract_retry_after_from_text(error_text: str) -> float | None:
    m = _RETRY_AFTER_RE.search(error_text)
    return parse_retry_after(m.group(1)) if m else None


def is_stale_git_lock_error(error_text: str) -> bool:
    low = error_text.lower()
    if "file exists" in low and ".lock" in low:
        return True
    return any(tok in low for tok in _STALE_LOCK_TOKENS if "lock" in tok or "shallow file" in tok)


def is_connectivity_error(error_text: str) -> bool:
    """Return True for transient network/DNS/TLS/429/5xx failures (not repo 404/commit/watchdog)."""
    low = error_text.lower()
    if "hard_watchdog_timeout" in low or "watchdog_timeout" in low:
        return False
    if any(tok in low for tok in _REPO_SPECIFIC_TOKENS):
        return False
    if "authentication failed" in low or "could not read username" in low:
        return False
    if "timeout" in low or "timed out" in low:
        return True
    return any(tok in low for tok in _CONNECTIVITY_TOKENS)


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.tmp.{os.getpid()}"
    payload = json.dumps(data, indent=2, sort_keys=True) + "\n"
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def compute_backoff_delay(
    attempt_idx: int,
    *,
    retry_after_s: float | None = None,
    jitter_fn: Callable[[float, float], float] | None = None,
) -> float:
    """Return jittered exponential backoff from 5,10,20,30,60,120s (honoring Retry-After)."""
    idx = max(0, min(attempt_idx, len(BACKOFF_SCHEDULE_S) - 1))
    base = BACKOFF_SCHEDULE_S[idx]
    jfn = random.uniform if jitter_fn is None else jitter_fn
    jittered = min(120.0, max(1.0, base * jfn(0.85, 1.15)))
    if retry_after_s is not None and retry_after_s > 0:
        return max(jittered, retry_after_s)
    return jittered


def probe_github_connectivity(
    *,
    url: str = "https://github.com/",
    timeout_s: float = 8.0,
) -> dict[str, Any]:
    """Bounded HEAD probe against GitHub HTTPS without consuming REST API quota or tokens."""
    req = urllib.request.Request(
        url,
        method="HEAD",
        headers={"User-Agent": "ontograph-phase03c-healthprobe"},
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            code = int(getattr(resp, "status", 200))
            ra = parse_retry_after(resp.headers.get("Retry-After"))
            ok = 200 <= code < 400
            return {
                "ok": ok,
                "status_code": code,
                "retry_after_s": ra,
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "error": "" if ok else f"http_{code}",
            }
    except urllib.error.HTTPError as exc:
        ra = parse_retry_after(exc.headers.get("Retry-After") if exc.headers else None)
        return {
            "ok": False,
            "status_code": int(exc.code),
            "retry_after_s": ra,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "error": f"http_{exc.code}",
        }
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {
            "ok": False,
            "status_code": None,
            "retry_after_s": None,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "error": str(exc)[:200],
        }


class NetworkController:
    """Tracks shared GitHub connectivity state and coordinates outage pause/resume."""

    def __init__(
        self,
        *,
        outage_threshold: int = 3,
        stable_probes_required: int = 2,
        probe_fn: Callable[[], dict[str, Any]] | None = None,
        state_path: Path | None = None,
        jitter_fn: Callable[[float, float], float] | None = None,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.outage_threshold = max(1, outage_threshold)
        self.stable_probes_required = max(1, stable_probes_required)
        self._probe_fn = probe_github_connectivity if probe_fn is None else probe_fn
        self._state_path = state_path
        self._jitter_fn = jitter_fn
        self._mono = monotonic_fn

        self.state = "ONLINE"
        self.consecutive_failures = 0
        self.consecutive_ok_probes = 0
        self.outage_count = 0
        self.total_requeued_cases = 0
        self.last_error = ""
        self.last_delay_s = 0.0
        self.next_probe_mono = 0.0
        self.next_probe_utc = ""
        self.last_probe_utc = ""
        self.persist()

    def record_success(self) -> None:
        self.consecutive_failures = 0
        if self.state != "ONLINE":
            self.state = "ONLINE"
            self.last_error = ""
            self.last_delay_s = 0.0
            self.next_probe_utc = ""
            self.persist()

    def record_connectivity_failure(
        self, error_text: str, *, retry_after_s: float | None = None
    ) -> bool:
        """Record a connectivity failure. Returns True if entering/staying WAITING_FOR_NETWORK."""
        self.consecutive_failures += 1
        self.consecutive_ok_probes = 0
        self.last_error = error_text[:240]
        ra = retry_after_s
        if ra is None:
            ra = extract_retry_after_from_text(error_text)

        if self.state == "WAITING_FOR_NETWORK":
            self.schedule_next_probe(retry_after_s=ra)
            return True

        if self.consecutive_failures >= self.outage_threshold:
            # Confirm outage with a bounded GitHub HTTPS probe before pausing fetches.
            probe = self._probe_fn()
            self.last_probe_utc = datetime.now(tz=UTC).isoformat()
            if not probe.get("ok"):
                self.state = "WAITING_FOR_NETWORK"
                self.outage_count += 1
                self.schedule_next_probe(retry_after_s=probe.get("retry_after_s") or ra)
                return True
            # GitHub responded OK (likely repo-specific hiccup or transient burst).
            self.state = "DEGRADED"
            self.consecutive_failures = 1
            self.persist()
            return False

        self.state = "DEGRADED"
        self.persist()
        return False

    def schedule_next_probe(self, *, retry_after_s: float | None = None) -> float:
        attempt_idx = max(0, self.consecutive_failures - self.outage_threshold)
        delay = compute_backoff_delay(
            attempt_idx, retry_after_s=retry_after_s, jitter_fn=self._jitter_fn
        )
        self.last_delay_s = round(delay, 2)
        self.next_probe_mono = self._mono() + delay
        self.next_probe_utc = datetime.fromtimestamp(time.time() + delay, tz=UTC).isoformat()
        self.persist()
        return delay

    def check_recovery_once(self) -> bool:
        """Probe once; return True once `stable_probes_required` consecutive probes succeed."""
        probe = self._probe_fn()
        self.last_probe_utc = datetime.now(tz=UTC).isoformat()
        if probe.get("ok"):
            self.consecutive_ok_probes += 1
            if self.consecutive_ok_probes >= self.stable_probes_required:
                self.state = "ONLINE"
                self.consecutive_failures = 0
                self.consecutive_ok_probes = 0
                self.last_error = ""
                self.last_delay_s = 0.0
                self.next_probe_utc = ""
                self.persist()
                return True
            self.next_probe_mono = self._mono() + 2.0
            self.persist()
            return False
        self.consecutive_ok_probes = 0
        self.consecutive_failures += 1
        self.last_error = str(probe.get("error", "probe_failed"))[:240]
        self.schedule_next_probe(retry_after_s=probe.get("retry_after_s"))
        return False

    def snapshot(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "consecutive_failures": self.consecutive_failures,
            "consecutive_ok_probes": self.consecutive_ok_probes,
            "outage_count": self.outage_count,
            "total_requeued_cases": self.total_requeued_cases,
            "last_error": self.last_error,
            "last_delay_s": self.last_delay_s,
            "last_probe_utc": self.last_probe_utc,
            "next_probe_utc": self.next_probe_utc,
            "updated_at_utc": datetime.now(tz=UTC).isoformat(),
        }

    def persist(self) -> None:
        if self._state_path is not None:
            atomic_write_json(self._state_path, self.snapshot())


class RollingThroughput:
    """Computes rolling window throughput (default 10 minutes = 600s)."""

    def __init__(self, window_s: float = 600.0) -> None:
        self.window_s = window_s
        self._events: deque[tuple[float, int]] = deque()

    def record(self, count: int, *, now_mono: float | None = None) -> None:
        if count <= 0:
            return
        ts = time.monotonic() if now_mono is None else now_mono
        self._events.append((ts, count))
        self._prune(ts)

    def _prune(self, now_mono: float) -> None:
        cutoff = now_mono - self.window_s
        while self._events and self._events[0][0] < cutoff:
            self._events.popleft()

    def cpm(self, *, session_start_mono: float, now_mono: float | None = None) -> float:
        ts = time.monotonic() if now_mono is None else now_mono
        self._prune(ts)
        if not self._events:
            return 0.0
        total = sum(c for _, c in self._events)
        span = max(1.0, min(self.window_s, ts - session_start_mono))
        return (total / span) * 60.0


class CpuSampler:
    """Differential /proc/stat CPU utilization sampler (0..100%)."""

    def __init__(self) -> None:
        self._prev = self._read()

    @staticmethod
    def _read() -> tuple[int, int] | None:
        p = Path("/proc/stat")
        if not p.is_file():
            return None
        try:
            parts = p.read_text(encoding="utf-8", errors="ignore").splitlines()[0].split()
            vals = [int(x) for x in parts[1:]]
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            total = sum(vals)
            return total, idle
        except (OSError, IndexError, ValueError):
            return None

    def sample_pct(self) -> float | None:
        cur = self._read()
        if cur is None or self._prev is None:
            self._prev = cur
            return None
        dt = cur[0] - self._prev[0]
        di = cur[1] - self._prev[1]
        self._prev = cur
        if dt <= 0:
            return None
        return round(max(0.0, min(100.0, ((dt - di) / dt) * 100.0)), 1)


class SwapSampler:
    """Tracks swap usage and page-in/out swap rate per second from /proc/vmstat."""

    def __init__(self) -> None:
        self._prev = self._read_vmstat()
        self._prev_t = time.monotonic()

    @staticmethod
    def _read_vmstat() -> tuple[int, int] | None:
        p = Path("/proc/vmstat")
        if not p.is_file():
            return None
        pin = pout = 0
        try:
            for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                if ln.startswith("pswpin "):
                    pin = int(ln.split()[1])
                elif ln.startswith("pswpout "):
                    pout = int(ln.split()[1])
            return pin, pout
        except (OSError, IndexError, ValueError):
            return None

    def pages_per_sec(self) -> float:
        now = time.monotonic()
        cur = self._read_vmstat()
        if cur is None or self._prev is None:
            self._prev, self._prev_t = cur, now
            return 0.0
        dt = max(0.001, now - self._prev_t)
        delta = max(0, (cur[0] - self._prev[0]) + (cur[1] - self._prev[1]))
        self._prev, self._prev_t = cur, now
        return round(delta / dt, 1)


def read_ram_and_swap() -> dict[str, int]:
    info: dict[str, int] = {}
    p = Path("/proc/meminfo")
    if p.is_file():
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].endswith(":"):
                info[parts[0].rstrip(":")] = int(parts[1]) * 1024
    tot = info.get("MemTotal", 0)
    avail = info.get("MemAvailable", 0)
    swap_tot = info.get("SwapTotal", 0)
    swap_free = info.get("SwapFree", 0)
    return {
        "total": tot,
        "avail": avail,
        "used": max(0, tot - avail),
        "swap_total": swap_tot,
        "swap_used": max(0, swap_tot - swap_free),
    }


def read_thermal_status() -> dict[str, Any]:
    pkg_temp: float | None = None
    max_temp: float | None = None
    troot = Path("/sys/class/thermal")
    if troot.is_dir():
        for z in sorted(troot.glob("thermal_zone*")):
            try:
                ztype = (z / "type").read_text(encoding="utf-8").strip().lower()
                temp_c = int((z / "temp").read_text(encoding="utf-8").strip()) / 1000.0
            except (OSError, ValueError):
                continue
            if not (0.0 < temp_c < 130.0):
                continue
            max_temp = temp_c if max_temp is None else max(max_temp, temp_c)
            if ztype in ("x86_pkg_temp", "tcpu"):
                pkg_temp = temp_c if pkg_temp is None else max(pkg_temp, temp_c)
    throttles = 0
    for tp in Path("/sys/devices/system/cpu").glob(
        "cpu*/thermal_throttle/package_throttle_count"
    ):
        try:
            throttles = max(throttles, int(tp.read_text(encoding="utf-8").strip()))
        except (OSError, ValueError):
            continue
    return {
        "cpu_temp_c": round(pkg_temp if pkg_temp is not None else max_temp, 1)
        if (pkg_temp is not None or max_temp is not None)
        else None,
        "throttle_events": throttles,
    }


def read_power_status() -> dict[str, Any]:
    ac_online: bool | None = None
    bat_pct: int | None = None
    bat_status = "unknown"
    proot = Path("/sys/class/power_supply")
    if proot.is_dir():
        for dev in sorted(proot.iterdir()):
            try:
                ptype = (dev / "type").read_text(encoding="utf-8").strip().lower()
            except OSError:
                continue
            if ptype == "mains":
                try:
                    ac_online = (dev / "online").read_text(encoding="utf-8").strip() == "1"
                except OSError:
                    continue
            elif ptype == "battery":
                with suppress(OSError, ValueError):
                    bat_pct = int((dev / "capacity").read_text(encoding="utf-8").strip())
                with suppress(OSError):
                    bat_status = (dev / "status").read_text(encoding="utf-8").strip()
    critical = (
        ac_online is False and bat_pct is not None and bat_pct <= CRITICAL_BATTERY_PCT
    )
    return {
        "ac_online": ac_online,
        "battery_pct": bat_pct,
        "battery_status": bat_status,
        "critical_battery": critical,
    }


class AdaptiveConcurrency:
    """Adjusts active worker target within [min_workers, max_workers] with thermal recovery.

    Thermal/RAM/swap safety downshifts step down cleanly with cooldown (bypassed at emergency
    >=95C) and lower a *temporary* ceiling that recovers +1 worker after sustained cool operation.
    Historical boot/spike throttle counts never permanently trap the pool at min_workers.
    """

    def __init__(
        self,
        *,
        initial: int = 3,
        min_workers: int = 2,
        max_workers: int = 3,
        window_s: float = 120.0,
        min_samples: int = 12,
        cooldown_s: float = 45.0,
        recovery_s: float = 90.0,
        recovery_cool_temp_c: float = RECOVERY_COOL_TEMP_C,
        fixed: bool = False,
    ) -> None:
        self.min_workers = max(1, min_workers)
        self.max_workers = max(self.min_workers, max_workers)
        self.current = max(self.min_workers, min(self.max_workers, initial))
        self.window_s = window_s
        self.min_samples = min_samples
        self.cooldown_s = cooldown_s
        self.recovery_s = recovery_s
        self.recovery_cool_temp_c = recovery_cool_temp_c
        self.fixed = fixed

        now = time.monotonic()
        self._window_start = now
        self._window_done = 0
        self._prev_cpm: float | None = None
        self._prev_workers: int | None = None
        self._ceiling = self.max_workers
        self._throttle_base: int | None = None
        self._last_downshift_mono: float | None = None
        self._cool_since_mono: float | None = None
        self._high_swap_streak = 0
        self.last_reason = "initial"

    @property
    def ceiling(self) -> int:
        return self._ceiling

    def recovery_remaining_s(self, *, now_mono: float | None = None) -> float:
        if self._cool_since_mono is None or (
            self._ceiling >= self.max_workers and self.current >= self._ceiling
        ):
            return 0.0
        now = time.monotonic() if now_mono is None else now_mono
        return round(max(0.0, self.recovery_s - (now - self._cool_since_mono)), 1)

    def observe(
        self,
        done_delta: int,
        *,
        avail_ram_gb: float,
        swap_pps: float,
        cpu_temp_c: float | None,
        throttle_events: int,
        network_state: str,
        now_mono: float | None = None,
    ) -> int:
        if self.fixed:
            return self.current
        now = time.monotonic() if now_mono is None else now_mono
        self._window_done += done_delta

        if self._throttle_base is None:
            self._throttle_base = throttle_events
        new_throttles = throttle_events - self._throttle_base
        in_cooldown = (
            self._last_downshift_mono is not None
            and (now - self._last_downshift_mono) < self.cooldown_s
        )

        # Require sustained swap pressure (or extreme swap under low RAM) so a one-off page-out
        # spike with abundant free RAM does not trap the pool at min_workers.
        if swap_pps >= 250.0 and avail_ram_gb < 6.0:
            self._high_swap_streak += 1
        elif swap_pps >= 1000.0 and avail_ram_gb < 4.5:
            self._high_swap_streak = 2
        else:
            self._high_swap_streak = 0

        # Immediate safety downshifts.
        if avail_ram_gb < 2.75:
            self._cool_since_mono = None
            return self._shift(-1, f"low_ram:{avail_ram_gb:.2f}GiB", now, cap=True)
        if self._high_swap_streak >= 2:
            self._cool_since_mono = None
            self._high_swap_streak = 0
            return self._shift(-1, f"heavy_swap:{swap_pps:.0f}pg/s", now, cap=True)
        if cpu_temp_c is not None and cpu_temp_c >= HIGH_THERMAL_C:
            self._cool_since_mono = None
            if cpu_temp_c >= EMERGENCY_THERMAL_C or not in_cooldown:
                self._throttle_base = throttle_events
                return self._shift(-1, f"high_temp:{cpu_temp_c:.1f}C", now, cap=True)
            return self.current
        # Ignore modest Intel turbo-ceiling throttle ticks; only react to major bursts (>500)
        # while the CPU is actually warm (>=80C).
        if new_throttles > THROTTLE_BURST_THRESHOLD and (
            cpu_temp_c is None or cpu_temp_c >= 80.0
        ):
            self._cool_since_mono = None
            self._throttle_base = throttle_events
            if not in_cooldown:
                return self._shift(-1, f"thermal_throttle:+{new_throttles}", now, cap=True)
            return self.current
        if network_state != "ONLINE":
            self._cool_since_mono = None
            if self.current > max(self.min_workers, 4):
                return self._shift(-1, f"net_{network_state.lower()}", now, cap=False)
            return self.current

        # Track sustained cool/healthy window so temporary safety ceilings recover automatically.
        healthy_cool = (
            avail_ram_gb >= 3.5
            and swap_pps < 100.0
            and (cpu_temp_c is None or cpu_temp_c < self.recovery_cool_temp_c)
        )
        if self._ceiling < self.max_workers or self.current < self._ceiling:
            if healthy_cool:
                if self._cool_since_mono is None:
                    self._cool_since_mono = now
                    # Reset baseline upon entering cool recovery so historical ticks never block.
                    self._throttle_base = throttle_events
                elif (now - self._cool_since_mono) >= self.recovery_s:
                    self._throttle_base = throttle_events
                    self._ceiling = min(self.max_workers, self._ceiling + 1)
                    if self.current < self._ceiling:
                        self.current = min(self._ceiling, self.current + 1)
                        temp_lbl = f"{cpu_temp_c:.1f}C" if cpu_temp_c is not None else "n/a"
                        self.last_reason = f"thermal_recovery:{temp_lbl}"
                        self._cool_since_mono = now
                        self._window_start = now
                        self._window_done = 0
                        return self.current
                    self._cool_since_mono = now
            else:
                self._cool_since_mono = None
        else:
            self._cool_since_mono = None

        dt = now - self._window_start
        if dt < self.window_s or self._window_done < self.min_samples:
            return self.current

        cur_cpm = (self._window_done / dt) * 60.0
        prev_cpm = self._prev_cpm
        prev_w = self._prev_workers
        self._prev_cpm = cur_cpm
        self._prev_workers = self.current
        self._window_start = now
        self._window_done = 0

        if (
            prev_cpm is not None
            and prev_w is not None
            and self.current > prev_w
            and cur_cpm < prev_cpm * 0.88
        ):
            # Throughput deteriorated after scaling up; step back and cap temporarily.
            self._ceiling = max(self.min_workers, prev_w)
            self.current = prev_w
            self._cool_since_mono = now
            self.last_reason = f"throughput_drop:{prev_cpm:.1f}->{cur_cpm:.1f}"
            return self.current

        can_grow = (
            self.current < self._ceiling
            and avail_ram_gb >= 3.5
            and swap_pps < 50.0
            and (cpu_temp_c is None or cpu_temp_c < SCALE_UP_THERMAL_C)
        )
        if can_grow:
            step = 2 if self.current <= self._ceiling - 2 else 1
            self.current = min(self._ceiling, self.current + step)
            self.last_reason = f"scale_up:{cur_cpm:.1f}cpm"
        return self.current

    def _shift(self, delta: int, reason: str, now: float, *, cap: bool) -> int:
        nxt = max(self.min_workers, min(self.max_workers, self.current + delta))
        if nxt != self.current:
            if cap and delta < 0:
                self._ceiling = min(self._ceiling, nxt)
                self._last_downshift_mono = now
            self.current = nxt
            self.last_reason = reason
            self._window_start = now
            self._window_done = 0
        return self.current
