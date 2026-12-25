"""SQLite database connection management, durability settings, and integrity checks."""

from __future__ import annotations

import contextlib
import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ontograph.storage.fts import verify_fts_integrity
from ontograph.storage.migrations import initialize_or_verify_schema
from ontograph.workspace import ensure_private_dir


@contextlib.contextmanager
def write_transaction(
    conn: sqlite3.Connection,
    *,
    immediate: bool = True,
) -> Iterator[sqlite3.Connection]:
    """Explicit SQLite write transaction safe under isolation_level=None."""
    conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
    try:
        yield conn
    except BaseException:
        with contextlib.suppress(sqlite3.Error):
            conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def open_database(
    db_path: Path,
    *,
    readonly: bool = False,
    synchronous: str = "NORMAL",
    timeout_sec: float = 10.0,
) -> sqlite3.Connection:
    """Open an OntoGraph SQLite connection with foreign keys and WAL durability."""
    if synchronous not in ("NORMAL", "FULL", "EXTRA"):
        raise ValueError(f"Unsupported synchronous durability setting: {synchronous!r}")

    if readonly:
        if not db_path.exists():
            raise FileNotFoundError(f"Database does not exist: {db_path}")
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=timeout_sec)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA query_only = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            return conn
        except BaseException:
            conn.close()
            raise

    ensure_private_dir(db_path.parent)
    conn = sqlite3.connect(db_path, timeout=timeout_sec, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        with contextlib.suppress(OSError):
            os.chmod(db_path, 0o600)

        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute(f"PRAGMA synchronous = {synchronous}")
        conn.execute("PRAGMA temp_store = MEMORY")
        conn.execute("PRAGMA busy_timeout = 5000")
        initialize_or_verify_schema(conn)
        return conn
    except BaseException:
        conn.close()
        raise


def check_database_integrity(conn: sqlite3.Connection) -> dict[str, Any]:
    """Run SQLite quick_check, foreign_key_check, and FTS5 reconciliation checks."""
    qc_rows = conn.execute("PRAGMA quick_check").fetchall()
    quick_ok = len(qc_rows) == 1 and qc_rows[0][0] == "ok"
    fk_violations = [tuple(r) for r in conn.execute("PRAGMA foreign_key_check").fetchall()]
    fts = verify_fts_integrity(conn)
    return {
        "valid": quick_ok and not fk_violations and bool(fts["integrity_ok"]),
        "quick_check": quick_ok,
        "foreign_key_violations": fk_violations,
        "fts": fts,
    }
