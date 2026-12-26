"""Stderr-only structured logging & zero-telemetry operational metrics for OntoGraph MCP."""

from __future__ import annotations

import contextlib
import json
import logging
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ontograph.inputs.security import redact_production_text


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
            )


__all__ = [
    "ServerMetrics",
    "ServerMetricsSnapshot",
    "configure_mcp_logger",
    "log_event",
    "redirect_stdout_to_stderr",
]
