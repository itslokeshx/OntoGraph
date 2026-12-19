"""SQLite schema initialization, version checking, and safe backup-on-mismatch."""

from __future__ import annotations

import shutil
import sqlite3
import time
from pathlib import Path

from ontograph.config import SCHEMA_VERSION
from ontograph.errors import SchemaMismatchError
from ontograph.graph.ontology import ONTOLOGY_SCHEMA_HASH
from ontograph.storage.schema import DDL_STATEMENTS


def get_schema_version(conn: sqlite3.Connection) -> int:
    """Inspect PRAGMA user_version (0 indicates an uninitialized database)."""
    row = conn.execute("PRAGMA user_version").fetchone()
    return int(row[0]) if row else 0


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?",
        (table,),
    ).fetchone()
    return row is not None


def initialize_or_verify_schema(conn: sqlite3.Connection) -> None:
    """Create schema v1 on an empty database or verify compatibility of an existing one."""
    user_ver = get_schema_version(conn)
    has_tables = _table_exists(conn, "workspaces") or _table_exists(conn, "metadata")

    if user_ver == 0 and not has_tables:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for stmt in DDL_STATEMENTS:
                conn.execute(stmt)
            conn.execute(
                "INSERT OR REPLACE INTO metadata(key, value) VALUES (?, ?)",
                ("schema_version", str(SCHEMA_VERSION)),
            )
            conn.execute(
                "INSERT OR REPLACE INTO metadata(key, value) VALUES (?, ?)",
                ("ontology_hash", ONTOLOGY_SCHEMA_HASH),
            )
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        return

    if user_ver != SCHEMA_VERSION:
        raise SchemaMismatchError(
            f"Incompatible SQLite schema version: found v{user_ver}, expected v{SCHEMA_VERSION}. "
            "Run with --force (or backup_and_reinitialize) to preserve a backup and rebuild."
        )

    if _table_exists(conn, "metadata"):
        row = conn.execute(
            "SELECT value FROM metadata WHERE key = 'ontology_hash'"
        ).fetchone()
        if row is not None and row[0] != ONTOLOGY_SCHEMA_HASH:
            raise SchemaMismatchError(
                "Incompatible ontology schema hash in existing database. "
                "Preserve a backup and rebuild with --force."
            )


def backup_and_reinitialize(db_path: Path) -> Path | None:
    """Move an incompatible database (+ WAL/SHM) to a timestamped backup path."""
    if not db_path.exists():
        return None
    ts = int(time.time())
    backup = db_path.with_name(f"{db_path.name}.bak.{ts}")
    shutil.move(str(db_path), str(backup))
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{db_path}{suffix}")
        if sidecar.exists():
            shutil.move(str(sidecar), f"{backup}{suffix}")
    return backup
