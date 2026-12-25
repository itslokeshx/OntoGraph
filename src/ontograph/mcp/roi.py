"""Local-only persistent Token & Dollar ROI telemetry stored strictly inside cache_dir.

Zero outbound network requests, zero mutation of indexed repositories, and transparent
conservative accounting based on delivered bytes vs avoided full-file / raw-log bytes.
"""

from __future__ import annotations

import contextlib
import math
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Transparent reference input rate ($3.00 / 1M input tokens) for conservative USD estimate.
REFERENCE_USD_PER_MTOK = 3.00
CHARS_PER_TOKEN_EST = 4.0


@dataclass(frozen=True)
class ROISnapshot:
    calls_total: int
    bytes_delivered: int
    tokens_delivered: int
    est_native_tokens_avoided: int
    dedup_hits: int
    log_bytes_distilled: int
    est_usd_saved: float
    updated_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "calls_total": self.calls_total,
            "bytes_delivered": self.bytes_delivered,
            "tokens_delivered": self.tokens_delivered,
            "est_native_tokens_avoided": self.est_native_tokens_avoided,
            "dedup_hits": self.dedup_hits,
            "log_bytes_distilled": self.log_bytes_distilled,
            "est_usd_saved": round(self.est_usd_saved, 4),
            "reference_usd_per_mtok": REFERENCE_USD_PER_MTOK,
        }


class WorkspaceROILedger:
    """Thread-safe SQLite-backed cumulative ROI counter inside ~/.cache/ontograph/<ws-id>."""

    def __init__(self, cache_dir: Path) -> None:
        self._db_path = cache_dir / "roi_stats.sqlite"
        self._lock = threading.Lock()
        self._initialized = False

    def _connect(self) -> sqlite3.Connection:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._db_path), timeout=2.0)
        if not self._initialized:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS roi_totals (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    calls_total INTEGER NOT NULL DEFAULT 0,
                    bytes_delivered INTEGER NOT NULL DEFAULT 0,
                    tokens_delivered INTEGER NOT NULL DEFAULT 0,
                    est_native_tokens_avoided INTEGER NOT NULL DEFAULT 0,
                    dedup_hits INTEGER NOT NULL DEFAULT 0,
                    log_bytes_distilled INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL DEFAULT 0.0
                )
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO roi_totals (id, updated_at) VALUES (1, ?)",
                (time.time(),),
            )
            conn.commit()
            self._initialized = True
        return conn

    def record(
        self,
        *,
        bytes_delivered: int,
        raw_source_bytes_avoided: int = 0,
        dedup_hit: bool = False,
        log_bytes_distilled: int = 0,
    ) -> None:
        """Persist one tool invocation's delivered & avoided token accounting."""
        b_del = max(0, int(bytes_delivered))
        tok_del = int(math.ceil(b_del / CHARS_PER_TOKEN_EST))
        raw_avoid = max(0, int(raw_source_bytes_avoided))
        tok_avoid = int(math.ceil(raw_avoid / CHARS_PER_TOKEN_EST))
        log_b = max(0, int(log_bytes_distilled))
        with self._lock, contextlib.suppress(Exception):
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE roi_totals
                    SET calls_total = calls_total + 1,
                        bytes_delivered = bytes_delivered + ?,
                        tokens_delivered = tokens_delivered + ?,
                        est_native_tokens_avoided = est_native_tokens_avoided + ?,
                        dedup_hits = dedup_hits + ?,
                        log_bytes_distilled = log_bytes_distilled + ?,
                        updated_at = ?
                    WHERE id = 1
                    """,
                    (b_del, tok_del, tok_avoid, 1 if dedup_hit else 0, log_b, time.time()),
                )
                conn.commit()
            finally:
                conn.close()

    def snapshot(self) -> ROISnapshot:
        with self._lock:
            try:
                conn = self._connect()
                try:
                    row = conn.execute(
                        "SELECT calls_total, bytes_delivered, tokens_delivered, "
                        "est_native_tokens_avoided, dedup_hits, log_bytes_distilled, updated_at "
                        "FROM roi_totals WHERE id = 1"
                    ).fetchone()
                finally:
                    conn.close()
                if row is None:
                    return ROISnapshot(0, 0, 0, 0, 0, 0, 0.0, 0.0)
                avoided = int(row[3])
                usd = (avoided / 1_000_000.0) * REFERENCE_USD_PER_MTOK
                return ROISnapshot(
                    calls_total=int(row[0]),
                    bytes_delivered=int(row[1]),
                    tokens_delivered=int(row[2]),
                    est_native_tokens_avoided=avoided,
                    dedup_hits=int(row[4]),
                    log_bytes_distilled=int(row[5]),
                    est_usd_saved=usd,
                    updated_at=float(row[6]),
                )
            except Exception:
                return ROISnapshot(0, 0, 0, 0, 0, 0, 0.0, 0.0)


def format_roi_markdown(snap: ROISnapshot) -> str:
    """Format compact ROI summary suitable for MCP status, resources, and CLI."""
    lines = [
        "# OntoGraph ROI Telemetry",
        f"- Calls: {snap.calls_total} (dedup hits: {snap.dedup_hits})",
        f"- Delivered: {snap.tokens_delivered:,} est tokens ({snap.bytes_delivered:,} B)",
        f"- Est. native tokens avoided: {snap.est_native_tokens_avoided:,}",
        f"- Log/CLI bytes distilled: {snap.log_bytes_distilled:,} B",
        f"- Est. input cost saved (@${REFERENCE_USD_PER_MTOK:.2f}/MTok): ${snap.est_usd_saved:.4f}",
    ]
    return "\n".join(lines)


__all__ = [
    "REFERENCE_USD_PER_MTOK",
    "ROISnapshot",
    "WorkspaceROILedger",
    "format_roi_markdown",
]
