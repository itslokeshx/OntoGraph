"""Local-only persistent telemetry stored strictly inside cache_dir (Phase J.3).

Strictly separates three measurement categories with zero hypothetical savings,
zero assumed file sizes, zero guessed USD pricing, and zero outbound network calls:
  1. Observed local data (actual bytes delivered, removed, compressed, recovered).
  2. Estimated tokens (explicitly labeled approximate with estimator identity).
  3. Provider-reported usage (reported as unavailable unless genuine provider data exists).
"""

from __future__ import annotations

import contextlib
import math
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

CHARS_PER_TOKEN_EST = 4.0
TOKEN_ESTIMATOR_ID = "utf8_bytes_div_4_approx"
ProviderAccountingSemantics = Literal[
    "cached_excluded_from_input",
    "cached_included_in_input",
]


def normalize_provider_usage(
    raw: dict[str, Any] | None,
    *,
    semantics: ProviderAccountingSemantics = "cached_excluded_from_input",
    is_mock_provider: bool = False,
) -> dict[str, Any]:
    """Normalize genuine provider-reported token usage without double-counting cache tokens.

    Returns explicit ``unavailable`` (``None`` fields, never fabricated zeros) when usage is
    absent or originates from a mock/synthetic provider.
    """
    unavail: dict[str, Any] = {
        "available": False,
        "status": "unavailable",
        "fresh_input_tokens": None,
        "cache_read_tokens": None,
        "cache_write_tokens": None,
        "output_tokens": None,
        "reasoning_tokens": None,
        "total_input_tokens": None,
        "total_tokens": None,
        "cost_usd": None,
        "accounting_semantics": None,
    }
    if not raw or is_mock_provider or not isinstance(raw, dict):
        return unavail

    def _opt_int(val: Any) -> int | None:
        if val is None or isinstance(val, bool):
            return None
        try:
            n = int(val)
            return n if n >= 0 else None
        except (TypeError, ValueError):
            return None

    def _opt_float(val: Any) -> float | None:
        if val is None or isinstance(val, bool):
            return None
        try:
            f = float(val)
            return f if math.isfinite(f) and f >= 0.0 else None
        except (TypeError, ValueError):
            return None

    cache_raw = raw.get("cache")
    cache_obj: dict[str, Any] = cache_raw if isinstance(cache_raw, dict) else {}
    inp = _opt_int(raw.get("input", raw.get("input_tokens", raw.get("prompt_tokens"))))
    out = _opt_int(raw.get("output", raw.get("output_tokens", raw.get("completion_tokens"))))
    reas = _opt_int(raw.get("reasoning", raw.get("reasoning_tokens")))
    c_read = _opt_int(
        cache_obj.get("read")
        if "read" in cache_obj
        else raw.get("cache_read_tokens", raw.get("cached_tokens"))
    )
    c_write = _opt_int(
        cache_obj.get("write")
        if "write" in cache_obj
        else raw.get("cache_write_tokens", raw.get("cache_creation_input_tokens"))
    )
    cost = _opt_float(raw.get("cost", raw.get("cost_usd")))
    if inp is None and out is None:
        return unavail

    cr = c_read or 0
    cw = c_write or 0
    if semantics == "cached_included_in_input":
        total_in = inp if inp is not None else None
        fresh_in = max(0, inp - cr - cw) if inp is not None else None
    else:
        fresh_in = inp
        total_in = (inp + cr + cw) if inp is not None else None

    total_tok: int | None = None
    if total_in is not None and out is not None:
        total_tok = total_in + out + (reas or 0)

    return {
        "available": True,
        "status": "available",
        "fresh_input_tokens": fresh_in,
        "cache_read_tokens": c_read,
        "cache_write_tokens": c_write,
        "output_tokens": out,
        "reasoning_tokens": reas,
        "total_input_tokens": total_in,
        "total_tokens": total_tok,
        "cost_usd": cost,
        "accounting_semantics": semantics,
    }


@dataclass(frozen=True)
class ROISnapshot:
    calls_total: int
    bytes_delivered: int
    tokens_delivered: int
    dedup_hits: int
    log_bytes_distilled: int
    updated_at: float
    original_output_bytes: int = 0
    bytes_removed: int = 0
    source_spans_omitted: int = 0
    duplicate_evidence_avoided: int = 0
    terminal_bytes_compressed: int = 0
    recovery_bytes_delivered: int = 0
    # Deprecated compatibility fields: always 0 / 0.0 (never fabricated).
    est_native_tokens_avoided: int = 0
    est_usd_saved: float = 0.0

    @property
    def estimated_local_bytes_removed_tokens(self) -> int:
        return int(math.ceil(max(0, self.bytes_removed) / CHARS_PER_TOKEN_EST))

    def to_dict(self) -> dict[str, Any]:
        return {
            "calls_total": self.calls_total,
            "bytes_delivered": self.bytes_delivered,
            "dedup_hits": self.dedup_hits,
            "log_bytes_distilled": self.log_bytes_distilled,
            "observed_local": {
                "calls_total": self.calls_total,
                "original_output_bytes": self.original_output_bytes,
                "bytes_delivered": self.bytes_delivered,
                "bytes_removed": self.bytes_removed,
                "source_spans_omitted": self.source_spans_omitted,
                "duplicate_evidence_avoided": self.duplicate_evidence_avoided,
                "dedup_hits": self.dedup_hits,
                "terminal_bytes_compressed": self.terminal_bytes_compressed,
                "log_bytes_distilled": self.log_bytes_distilled,
                "recovery_bytes_delivered": self.recovery_bytes_delivered,
            },
            "estimated_tokens": {
                "approximate": True,
                "estimator": TOKEN_ESTIMATOR_ID,
                "delivered_tokens_approx": self.tokens_delivered,
                "local_bytes_removed_tokens_approx": self.estimated_local_bytes_removed_tokens,
                "note": "Approximate local UTF-8 byte/4 estimate; not provider-reported usage.",
            },
            "provider_reported": normalize_provider_usage(None),
            "updated_at": self.updated_at,
        }


_EXTRA_COLS: tuple[tuple[str, str], ...] = (
    ("original_output_bytes", "INTEGER NOT NULL DEFAULT 0"),
    ("bytes_removed", "INTEGER NOT NULL DEFAULT 0"),
    ("source_spans_omitted", "INTEGER NOT NULL DEFAULT 0"),
    ("duplicate_evidence_avoided", "INTEGER NOT NULL DEFAULT 0"),
    ("terminal_bytes_compressed", "INTEGER NOT NULL DEFAULT 0"),
    ("recovery_bytes_delivered", "INTEGER NOT NULL DEFAULT 0"),
)


class WorkspaceROILedger:
    """Thread-safe SQLite-backed observed local telemetry inside ~/.cache/ontograph/<ws-id>."""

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
                    original_output_bytes INTEGER NOT NULL DEFAULT 0,
                    bytes_removed INTEGER NOT NULL DEFAULT 0,
                    source_spans_omitted INTEGER NOT NULL DEFAULT 0,
                    duplicate_evidence_avoided INTEGER NOT NULL DEFAULT 0,
                    terminal_bytes_compressed INTEGER NOT NULL DEFAULT 0,
                    recovery_bytes_delivered INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL DEFAULT 0.0
                )
                """
            )
            for col, spec in _EXTRA_COLS:
                with contextlib.suppress(sqlite3.OperationalError):
                    conn.execute(f"ALTER TABLE roi_totals ADD COLUMN {col} {spec}")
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
        original_output_bytes: int | None = None,
        bytes_removed: int = 0,
        source_spans_omitted: int = 0,
        duplicate_evidence_avoided: int = 0,
        dedup_hit: bool = False,
        terminal_bytes_compressed: int = 0,
        log_bytes_distilled: int = 0,
        recovery_bytes_delivered: int = 0,
        raw_source_bytes_avoided: int = 0,
    ) -> None:
        """Persist one tool invocation's observed local byte accounting.

        ``raw_source_bytes_avoided`` is ignored to prevent hypothetical native-read inflation.
        """
        _ = raw_source_bytes_avoided
        b_del = max(0, int(bytes_delivered))
        b_orig = (
            max(b_del, int(original_output_bytes))
            if original_output_bytes is not None
            else b_del
        )
        b_rem = max(0, int(bytes_removed))
        tok_del = int(math.ceil(b_del / CHARS_PER_TOKEN_EST))
        spans_om = max(0, int(source_spans_omitted))
        dup_av = max(0, int(duplicate_evidence_avoided))
        term_b = max(0, int(terminal_bytes_compressed))
        log_b = max(0, int(log_bytes_distilled))
        rec_b = max(0, int(recovery_bytes_delivered))
        with self._lock, contextlib.suppress(Exception):
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE roi_totals
                    SET calls_total = calls_total + 1,
                        bytes_delivered = bytes_delivered + ?,
                        tokens_delivered = tokens_delivered + ?,
                        dedup_hits = dedup_hits + ?,
                        log_bytes_distilled = log_bytes_distilled + ?,
                        original_output_bytes = original_output_bytes + ?,
                        bytes_removed = bytes_removed + ?,
                        source_spans_omitted = source_spans_omitted + ?,
                        duplicate_evidence_avoided = duplicate_evidence_avoided + ?,
                        terminal_bytes_compressed = terminal_bytes_compressed + ?,
                        recovery_bytes_delivered = recovery_bytes_delivered + ?,
                        updated_at = ?
                    WHERE id = 1
                    """,
                    (
                        b_del,
                        tok_del,
                        1 if dedup_hit else 0,
                        log_b,
                        b_orig,
                        b_rem,
                        spans_om,
                        dup_av,
                        term_b,
                        rec_b,
                        time.time(),
                    ),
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
                        "dedup_hits, log_bytes_distilled, original_output_bytes, "
                        "bytes_removed, source_spans_omitted, duplicate_evidence_avoided, "
                        "terminal_bytes_compressed, recovery_bytes_delivered, updated_at "
                        "FROM roi_totals WHERE id = 1"
                    ).fetchone()
                finally:
                    conn.close()
                if row is None:
                    return ROISnapshot(0, 0, 0, 0, 0, 0.0)
                return ROISnapshot(
                    calls_total=int(row[0]),
                    bytes_delivered=int(row[1]),
                    tokens_delivered=int(row[2]),
                    dedup_hits=int(row[3]),
                    log_bytes_distilled=int(row[4]),
                    original_output_bytes=int(row[5]),
                    bytes_removed=int(row[6]),
                    source_spans_omitted=int(row[7]),
                    duplicate_evidence_avoided=int(row[8]),
                    terminal_bytes_compressed=int(row[9]),
                    recovery_bytes_delivered=int(row[10]),
                    updated_at=float(row[11]),
                )
            except Exception:
                return ROISnapshot(0, 0, 0, 0, 0, 0.0)


def format_roi_markdown(snap: ROISnapshot) -> str:
    """Format honest 3-category local telemetry suitable for MCP status, resources, and CLI."""
    lines = [
        "# OntoGraph ROI Telemetry",
        "## Observed Local Data",
        f"- Calls: {snap.calls_total} (dedup hits: {snap.dedup_hits})",
        f"- Original output bytes: {snap.original_output_bytes:,} B",
        f"- Delivered output bytes: {snap.bytes_delivered:,} B",
        f"- Observed local bytes removed: {snap.bytes_removed:,} B",
        (
            f"- Spans omitted / duplicate evidence avoided: "
            f"{snap.source_spans_omitted} / {snap.duplicate_evidence_avoided}"
        ),
        (
            f"- Terminal output compressed / log bytes distilled: "
            f"{snap.terminal_bytes_compressed:,} B / {snap.log_bytes_distilled:,} B"
        ),
        f"- Recovery bytes delivered later: {snap.recovery_bytes_delivered:,} B",
        "## Estimated Tokens (Approximate)",
        f"- Estimator: `{TOKEN_ESTIMATOR_ID}` (not provider-reported billed tokens)",
        f"- Delivered (approx): ~{snap.tokens_delivered:,} tok",
        f"- Local bytes removed (approx): ~{snap.estimated_local_bytes_removed_tokens:,} tok",
        "## Provider-Reported Usage",
        "- Fresh / cached / output / reasoning tokens & cost: unavailable (local server only)",
    ]
    return "\n".join(lines)


__all__ = [
    "CHARS_PER_TOKEN_EST",
    "TOKEN_ESTIMATOR_ID",
    "ProviderAccountingSemantics",
    "ROISnapshot",
    "WorkspaceROILedger",
    "format_roi_markdown",
    "normalize_provider_usage",
]
