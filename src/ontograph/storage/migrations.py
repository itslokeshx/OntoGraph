"""SQLite schema initialization, version checking, and safe backup-on-mismatch."""

from __future__ import annotations

import shutil
import sqlite3
import time
from pathlib import Path

from ontograph.config import SCHEMA_VERSION
from ontograph.errors import SchemaMismatchError
from ontograph.graph.ontology import ONTOLOGY_SCHEMA_HASH
from ontograph.storage.schema import BULK_SECONDARY_INDEXES, DDL_STATEMENTS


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


def _existing_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _migrate_v1_to_v2(conn: sqlite3.Connection) -> None:
    """Safely upgrade a Schema v1 SQLite database to Schema v2 without data loss."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        ws_cols = _existing_columns(conn, "workspaces")
        ws_alters = (
            ("lexical_ready", "INTEGER NOT NULL DEFAULT 1"),
            ("structural_ready", "INTEGER NOT NULL DEFAULT 1"),
            ("provider_state", "TEXT NOT NULL DEFAULT 'disabled'"),
            ("freshness", "TEXT NOT NULL DEFAULT 'verified'"),
            ("source_scope", "TEXT NOT NULL DEFAULT 'saved_files'"),
            ("dirty_count", "INTEGER NOT NULL DEFAULT 0"),
            ("last_reconcile", "TEXT"),
            ("degraded_reasons", "TEXT NOT NULL DEFAULT '[]'"),
        )
        for col, ddl in ws_alters:
            if col not in ws_cols:
                conn.execute(f"ALTER TABLE workspaces ADD COLUMN {col} {ddl}")
        conn.execute("UPDATE workspaces SET schema_version = ?", (SCHEMA_VERSION,))

        gen_cols = _existing_columns(conn, "generations")
        if "capabilities_json" not in gen_cols:
            conn.execute(
                "ALTER TABLE generations ADD COLUMN capabilities_json TEXT "
                "NOT NULL DEFAULT '{\"lexical\":true,\"structural\":true,\"scip\":false}'"
            )

        for stmt in DDL_STATEMENTS:
            if (
                "CREATE TABLE" in stmt
                or "CREATE INDEX" in stmt
                or "CREATE VIRTUAL TABLE IF NOT EXISTS fts_doc_files" in stmt
            ):
                conn.execute(stmt)
        conn.execute(
            "INSERT OR REPLACE INTO metadata(key, value) VALUES (?, ?)",
            ("schema_version", str(SCHEMA_VERSION)),
        )
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def initialize_or_verify_schema(conn: sqlite3.Connection) -> None:
    """Create schema v2 on an empty database, migrate v1 -> v2, or verify compatibility."""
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

    if user_ver == 1:
        _migrate_v1_to_v2(conn)
        user_ver = SCHEMA_VERSION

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

    if not _table_exists(conn, "fts_doc_files"):
        for stmt in DDL_STATEMENTS:
            if "CREATE VIRTUAL TABLE IF NOT EXISTS fts_doc_files" in stmt:
                conn.execute(stmt)
                break

    # Crash-recovery: recreate secondary indexes if an interrupted cold build left any dropped.
    existing_idx = {
        str(r[0])
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_%'"
        ).fetchall()
    }
    missing_idx = [sql for name, sql in BULK_SECONDARY_INDEXES if name not in existing_idx]
    if missing_idx:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for sql in missing_idx:
                conn.execute(sql)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise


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
