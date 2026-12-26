"""Stderr-only structured logging & zero-telemetry operational metrics for OntoGraph MCP."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ontograph.inputs.security import redact_production_text

_OBS_LOCK = threading.Lock()


def append_local_obs_event(event: str, **fields: Any) -> None:
    """Append one compact redacted local JSONL event ONLY when opt-in env var is set."""
    raw_path = os.environ.get("ONTOGRAPH_LOCAL_OBS_LOG", "").strip()
    if not raw_path:
        return
    try:
        payload: dict[str, Any] = {
            "ts": round(time.time(), 3),
            "pid": os.getpid(),
            "event": str(event)[:64],
        }
        for k, v in fields.items():
            if isinstance(v, (int, float, bool)) or v is None:
                payload[k] = v
            else:
                s_red, _, _ = redact_production_text(str(v))
                payload[k] = s_red[:200]
        line = json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n"
        p = Path(raw_path).expanduser()
        with _OBS_LOCK:
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as fh:
                fh.write(line)
            with contextlib.suppress(OSError):
                os.chmod(p, 0o600)
    except OSError:
        pass


class _RedactingJsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        msg = record.getMessage()
        safe_msg_full, _, _ = redact_production_text(msg)
        safe_msg = safe_msg_full[:512]
        payload: dict[str, Any] = {
            "ts": round(record.created, 3),
            "level": record.levelname,
            "logger": record.name,
            "msg": safe_msg,
        }
        extra = getattr(record, "ontograph_fields", None)
        if isinstance(extra, dict):
            for k, v in extra.items():
                if isinstance(v, (int, float, bool)) or v is None:
                    payload[k] = v
                else:
                    s_full, _, _ = redact_production_text(str(v))
                    payload[k] = s_full[:200]
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def configure_mcp_logger(*, log_file: Path | None = None, debug: bool = False) -> logging.Logger:
    """Configure logger strictly on stderr (or explicit local log file), never stdout."""
    logger = logging.getLogger("ontograph.mcp")
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    logger.propagate = False
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        target_str = str(log_file.resolve())
        for h in logger.handlers:
            if isinstance(h, logging.FileHandler) and h.baseFilename == target_str:
                return logger
        handler: logging.Handler = logging.FileHandler(log_file, encoding="utf-8")
        try:
            import os

            os.chmod(log_file, 0o600)
        except OSError:
            pass
    else:
        for h in logger.handlers:
            if isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler):
                return logger
        handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_RedactingJsonFormatter())
    logger.addHandler(handler)
    return logger


def log_event(logger: logging.Logger, level: int, msg: str, **fields: Any) -> None:
    logger.log(level, msg, extra={"ontograph_fields": fields})


@contextlib.contextmanager
def redirect_stdout_to_stderr() -> Iterator[None]:
    """Guarantee accidental writes to Python stdout never corrupt STDIO MCP wire frames."""
    saved = sys.stdout
    sys.stdout = sys.stderr
    try:
        yield
    finally:
        sys.stdout = saved


@dataclass
class ServerMetricsSnapshot:
    uptime_s: float
    requests_total: int
    requests_active: int
    errors_total: int
    timeouts_total: int
    rate_limited_total: int
    degraded_fallbacks: int
    escalations_total: int = 0
    gnn_invocations_total: int = 0
    semantic_invocations_total: int = 0
    route_counts: dict[str, int] | None = None
    initialize_calls: int = 0
    tools_list_calls: int = 0
    direct_mcp_calls: int = 0
    resources_read_calls: int = 0
    bytes_delivered_total: int = 0
    tool_call_counts: dict[str, int] | None = None


class ServerMetrics:
    """Thread-safe in-process counters (zero outbound telemetry)."""

    def __init__(self) -> None:
        self._start = time.monotonic()
        self._lock = threading.Lock()
        self._requests_total = 0
        self._requests_active = 0
        self._errors_total = 0
        self._timeouts_total = 0
        self._rate_limited_total = 0
        self._degraded_fallbacks = 0
        self._escalations_total = 0
        self._gnn_invocations_total = 0
        self._semantic_invocations_total = 0
        self._route_counts: dict[str, int] = {}
        self._initialize_calls = 0
        self._tools_list_calls = 0
        self._direct_mcp_calls = 0
        self._resources_read_calls = 0
        self._bytes_delivered_total = 0
        self._tool_call_counts: dict[str, int] = {}

    def request_started(self) -> None:
        with self._lock:
            self._requests_total += 1
            self._requests_active += 1

    def request_finished(self) -> None:
        with self._lock:
            if self._requests_active > 0:
                self._requests_active -= 1

    def record_error(self) -> None:
        with self._lock:
            self._errors_total += 1

    def record_timeout(self) -> None:
        with self._lock:
            self._timeouts_total += 1

    def record_rate_limited(self) -> None:
        with self._lock:
            self._rate_limited_total += 1

    def record_degraded_fallback(self) -> None:
        with self._lock:
            self._degraded_fallbacks += 1

    def record_initialize(self) -> None:
        with self._lock:
            self._initialize_calls += 1

    def record_tools_list(self) -> None:
        with self._lock:
            self._tools_list_calls += 1

    def record_resource_read(self) -> None:
        with self._lock:
            self._resources_read_calls += 1

    def record_tool_call(self, tool_name: str, *, bytes_delivered: int = 0) -> None:
        tname = str(tool_name or "unknown").strip()[:64] or "unknown"
        with self._lock:
            self._direct_mcp_calls += 1
            self._tool_call_counts[tname] = self._tool_call_counts.get(tname, 0) + 1
            self._bytes_delivered_total += max(0, int(bytes_delivered))

    def record_route(
        self,
        route_name: str,
        *,
        escalations: int = 0,
        used_gnn: bool = False,
        used_semantic: bool = False,
    ) -> None:
        with self._lock:
            self._route_counts[route_name] = self._route_counts.get(route_name, 0) + 1
            self._escalations_total += max(0, int(escalations))
            if used_gnn:
                self._gnn_invocations_total += 1
            if used_semantic:
                self._semantic_invocations_total += 1

    def snapshot(self) -> ServerMetricsSnapshot:
        with self._lock:
            return ServerMetricsSnapshot(
                uptime_s=round(max(0.0, time.monotonic() - self._start), 3),
                requests_total=self._requests_total,
                requests_active=self._requests_active,
                errors_total=self._errors_total,
                timeouts_total=self._timeouts_total,
                rate_limited_total=self._rate_limited_total,
                degraded_fallbacks=self._degraded_fallbacks,
                escalations_total=self._escalations_total,
                gnn_invocations_total=self._gnn_invocations_total,
                semantic_invocations_total=self._semantic_invocations_total,
                route_counts=dict(self._route_counts),
                initialize_calls=self._initialize_calls,
                tools_list_calls=self._tools_list_calls,
                direct_mcp_calls=self._direct_mcp_calls,
                resources_read_calls=self._resources_read_calls,
                bytes_delivered_total=self._bytes_delivered_total,
                tool_call_counts=dict(self._tool_call_counts),
            )

    def snapshot_dict(self) -> dict[str, Any]:
        s = self.snapshot()
        return {
            "uptime_s": s.uptime_s,
            "requests_total": s.requests_total,
            "requests_active": s.requests_active,
            "errors_total": s.errors_total,
            "timeouts_total": s.timeouts_total,
            "rate_limited_total": s.rate_limited_total,
            "degraded_fallbacks": s.degraded_fallbacks,
            "escalations_total": s.escalations_total,
            "gnn_invocations_total": s.gnn_invocations_total,
            "semantic_invocations_total": s.semantic_invocations_total,
            "route_counts": dict(s.route_counts or {}),
            "initialize_calls": s.initialize_calls,
            "tools_list_calls": s.tools_list_calls,
            "direct_mcp_calls": s.direct_mcp_calls,
            "resources_read_calls": s.resources_read_calls,
            "bytes_delivered_total": s.bytes_delivered_total,
            "tool_call_counts": dict(s.tool_call_counts or {}),
        }


__all__ = [
    "ServerMetrics",
    "ServerMetricsSnapshot",
    "append_local_obs_event",
    "configure_mcp_logger",
    "log_event",
    "redirect_stdout_to_stderr",
]
