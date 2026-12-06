from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sqlite3
import tempfile

from indexer.snapshots import Archive, DDL as ARCHIVE_DDL
from typing import Any, Iterator, Mapping, Sequence

from indexer.models import (
    TRUSTED_EDGE_CONFIDENCE,
    CoChangeEdge,
    EdgeRow,
    FileExtraction,
    FileRow,
    NodeRow,
    OntoGraphError,
    RawCallRow,
    RawImportRow,
    ResolvedEdge,
    ScanEntry,
    SchemaVersionError,
)

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "8"
DEFAULT_DB_NAME = ".cache.db"
WEB_EDGES = {
    "RENDERS": "RENDERED_BY",
    "UI_BINDS_HANDLER": "HANDLER_BOUND_BY",
    "FETCHES_API_ROUTE": "HANDLES_ROUTE",
}

REVERSE_EDGE_TYPE: dict[str, str] = {
    "DEFINES": "DEFINED_BY",
    "IMPORTS": "IMPORTED_BY",
    "CALLS": "CALLED_BY",
    "GIT_CO_CHANGE": "GIT_CO_CHANGE",
    **WEB_EDGES,
}

SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY,
  path TEXT NOT NULL UNIQUE,
  language TEXT NOT NULL,
  tier TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  mtime_ns INTEGER NOT NULL,
  line_count INTEGER NOT NULL,
  token_estimate INTEGER NOT NULL,
  parse_ok INTEGER NOT NULL,
  parse_error TEXT,
  indexed_at TEXT NOT NULL,
  package_name TEXT,
  resolved_calls INTEGER NOT NULL DEFAULT 0,
  trusted_calls INTEGER NOT NULL DEFAULT 0,
  speculative_calls INTEGER NOT NULL DEFAULT 0,
  external_calls INTEGER NOT NULL DEFAULT 0,
  ambiguous_calls INTEGER NOT NULL DEFAULT 0,
  unresolved_calls INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS merkle_nodes (
  path TEXT PRIMARY KEY,
  is_dir INTEGER NOT NULL,
  hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS nodes (
  id INTEGER PRIMARY KEY,
  type TEXT NOT NULL CHECK (type IN ('File','Function','UIElement')),
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  qualified_name TEXT NOT NULL,
  kind TEXT NOT NULL,
  start_line INTEGER NOT NULL,
  end_line INTEGER NOT NULL,
  start_byte INTEGER, end_byte INTEGER, fixed_arity INTEGER,
  signature TEXT NOT NULL,
  body_text TEXT NOT NULL,
  body_truncated INTEGER NOT NULL DEFAULT 0,
  UNIQUE (file_id, qualified_name, start_line, type)
);
CREATE INDEX IF NOT EXISTS idx_nodes_file ON nodes(file_id);
CREATE INDEX IF NOT EXISTS idx_nodes_name ON nodes(name);
CREATE INDEX IF NOT EXISTS idx_nodes_type ON nodes(type);

CREATE TABLE IF NOT EXISTS edges (
  id INTEGER PRIMARY KEY,
  src INTEGER NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
  dst INTEGER NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
  type TEXT NOT NULL,
  weight REAL NOT NULL DEFAULT 1.0,
  confidence REAL NOT NULL DEFAULT 1.0,
  tier TEXT,
  UNIQUE (src, dst, type)
);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src, type);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst, type);

CREATE TABLE IF NOT EXISTS raw_imports (
  id INTEGER PRIMARY KEY,
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  raw TEXT NOT NULL,
  kind TEXT NOT NULL,
  line INTEGER NOT NULL, start_byte INTEGER, end_byte INTEGER,
  outcome TEXT NOT NULL DEFAULT 'unresolved', targets TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_raw_imports_file ON raw_imports(file_id);

CREATE TABLE IF NOT EXISTS raw_calls (
  id INTEGER PRIMARY KEY,
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  caller_node_id INTEGER REFERENCES nodes(id) ON DELETE CASCADE,
  callee_name TEXT NOT NULL,
  qualifier TEXT,
  is_member INTEGER NOT NULL,
  line INTEGER NOT NULL,
  receiver_type TEXT,
  receiver_is_self INTEGER NOT NULL DEFAULT 0,
  call_kind TEXT NOT NULL DEFAULT 'call',
  lexical_kind TEXT,
  lexical_target TEXT,
  lexical_symbol TEXT,
  receiver_pkg TEXT,
  start_byte INTEGER, end_byte INTEGER, argument_count INTEGER,
  outcome TEXT NOT NULL DEFAULT 'unresolved', rule TEXT,
  target INTEGER REFERENCES nodes(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS call_candidates(
  site INTEGER REFERENCES raw_calls(id) ON DELETE CASCADE,
  target INTEGER REFERENCES nodes(id) ON DELETE CASCADE,
  PRIMARY KEY(site,target)
);
CREATE INDEX IF NOT EXISTS idx_call_evidence ON raw_calls(caller_node_id,target,rule);
CREATE INDEX IF NOT EXISTS idx_raw_calls_file ON raw_calls(file_id);
CREATE INDEX IF NOT EXISTS idx_raw_calls_callee ON raw_calls(callee_name);
CREATE TABLE IF NOT EXISTS web_facts (
  file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
  payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS web_edge_sites (
  edge_id INTEGER NOT NULL REFERENCES edges(id) ON DELETE CASCADE,
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  start_byte INTEGER NOT NULL,
  end_byte INTEGER NOT NULL,
  details TEXT NOT NULL,
  PRIMARY KEY (edge_id,file_id,start_byte,end_byte,details)
);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_file(row: sqlite3.Row) -> FileRow:
    return FileRow(
        id=int(row["id"]),
        path=str(row["path"]),
        language=str(row["language"]),
        tier=str(row["tier"]),
        sha256=str(row["sha256"]),
        size_bytes=int(row["size_bytes"]),
        mtime_ns=int(row["mtime_ns"]),
        line_count=int(row["line_count"]),
        token_estimate=int(row["token_estimate"]),
        parse_ok=bool(row["parse_ok"]),
        parse_error=row["parse_error"],
        indexed_at=str(row["indexed_at"]),
        package_name=row["package_name"],
    )


def _row_to_node(row: sqlite3.Row) -> NodeRow:
    return NodeRow(
        id=int(row["id"]),
        type=str(row["type"]),
        file_id=int(row["file_id"]),
        path=str(row["file_path"]),
        name=str(row["name"]),
        qualified_name=str(row["qualified_name"]),
        kind=str(row["kind"]),
        start_line=int(row["start_line"]),
        end_line=int(row["end_line"]),
        signature=str(row["signature"]),
        body_text=str(row["body_text"]),
        body_truncated=bool(row["body_truncated"]),
    )


def _row_to_edge(row: sqlite3.Row) -> EdgeRow:
    return EdgeRow(
        id=int(row["id"]),
        src=int(row["src"]),
        dst=int(row["dst"]),
        type=str(row["type"]),
        weight=float(row["weight"]),
        confidence=float(row["confidence"]),
        tier=row["tier"],
    )


def _chunks(items: Sequence[int], size: int = 500) -> Iterator[Sequence[int]]:
    for idx in range(0, len(items), size):
        yield items[idx : idx + size]


class GraphStore:
    def __init__(self, conn: sqlite3.Connection, db_path: Path) -> None:
        self._conn = conn
        self.db_path = db_path
        self._in_tx = False
        self.archive = Archive(conn)

    @classmethod
    def open(cls, db_path: str | Path, *, rebuild: bool = False, repository: Path | None = None) -> GraphStore:
        path = Path(db_path)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(path), isolation_level=None, timeout=30)
        except (OSError, sqlite3.Error) as exc:
            raise OntoGraphError(f"cannot open database {path}: {exc}") from exc
        conn.row_factory = sqlite3.Row
        store = cls(conn, path)
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            existing = store.get_meta("schema_version") if "meta" in tables else None
            if existing == SCHEMA_VERSION:
                return store
            if existing == "7":
                store._upgrade_web_schema(repository)
                return store
            if existing is not None and not (rebuild and existing in {"2", "3", "4", "5", "6"}):
                raise SchemaVersionError(f"database {path} has schema_version={existing}, expected {SCHEMA_VERSION}")
            # Keep the rebuild transaction open until index_repo publishes the replacement.
            conn.execute("BEGIN IMMEDIATE")
            # Another initializer may have completed while we were acquiring the write lock.
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone():
                existing = store.get_meta("schema_version")
                if existing == SCHEMA_VERSION:
                    conn.execute("COMMIT")
                    return store
            if existing is not None:
                if existing not in {"2","3","4","5","6"} or not rebuild:
                    raise SchemaVersionError(f"unsupported schema_version={existing}")
                previous = store.get_meta("repo_root")
                if repository and previous and str(repository) != previous:
                    raise OntoGraphError("database belongs to a different repository")
                with tempfile.NamedTemporaryFile(prefix=path.name + ".backup-", dir=path.parent,
                                                 suffix=".sqlite", delete=False) as backup:
                    with sqlite3.connect(path) as reader, sqlite3.connect(backup.name) as dest:
                        reader.backup(dest)
                for table in ("web_edge_sites", "web_facts", "compiler_sites", "call_candidates", "call_evidence", "syntax_trees", "inventory", "snapshots", "source_objects",
                              "edges", "raw_calls", "raw_imports", "nodes", "files", "merkle_nodes", "meta"):
                    conn.execute(f"DROP TABLE IF EXISTS {table}")
            for statement in (SCHEMA_DDL + ARCHIVE_DDL).split(";"):
                if statement.strip():
                    conn.execute(statement)
            store.set_meta("schema_version", SCHEMA_VERSION)
            if existing is None:
                conn.execute("COMMIT")
            else:
                store.set_meta("migration_backup", backup.name)
            return store
        except BaseException as exc:
            conn.close()
            if isinstance(exc, sqlite3.Error):
                raise OntoGraphError(f"cannot initialize database {path}: {exc}") from exc
            raise

    @staticmethod
    def default_path(repo_root: str | Path) -> Path:
        return Path(repo_root) / DEFAULT_DB_NAME

    def _upgrade_web_schema(self, repository: Path | None) -> None:
        conn = self._conn
        conn.execute("PRAGMA foreign_keys=OFF")
        try:
            with self.transaction():
                if self.get_meta("schema_version") == SCHEMA_VERSION:
                    return
                previous = self.get_meta("repo_root")
                if repository and previous and str(repository) != previous:
                    raise OntoGraphError("database belongs to a different repository")
                statements = SCHEMA_DDL.split(";")
                nodes = next(statement for statement in statements if "CREATE TABLE IF NOT EXISTS nodes (" in statement)
                conn.execute(nodes.replace("nodes (", "nodes_v8 (", 1))
                conn.execute("INSERT INTO nodes_v8 SELECT * FROM nodes")
                conn.execute("DROP TABLE nodes")
                conn.execute("ALTER TABLE nodes_v8 RENAME TO nodes")
                for statement in statements:
                    if statement.strip():
                        conn.execute(statement)
                if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise OntoGraphError("foreign key violation during web schema upgrade")
                self.set_meta("schema_version", SCHEMA_VERSION)
        finally:
            conn.execute("PRAGMA foreign_keys=ON")

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> GraphStore:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        if self._in_tx:
            yield
            return
        if not self._conn.in_transaction:
            self._conn.execute("BEGIN IMMEDIATE")
        self._in_tx = True
        try:
            yield
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        finally:
            self._in_tx = False

    def optimize(self) -> None:
        self._conn.execute("PRAGMA optimize")

    def wipe_data(self) -> None:
        with self.transaction():
            self._conn.execute("DELETE FROM edges")
            self._conn.execute("DELETE FROM raw_calls")
            self._conn.execute("DELETE FROM raw_imports")
            self._conn.execute("DELETE FROM nodes")
            self._conn.execute("DELETE FROM files")
            self._conn.execute("DELETE FROM merkle_nodes")
            self._conn.execute("DELETE FROM meta WHERE key != 'schema_version'")

    def set_meta(self, key: str, value: str) -> None:
        self._conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def get_meta(self, key: str) -> str | None:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = ?",
            (key,),
        ).fetchone()
        return str(row["value"]) if row is not None else None

    def save_merkle(self, nodes: Mapping[str, tuple[bool, str]]) -> None:
        rows = [
            (path, 1 if is_dir else 0, digest)
            for path, (is_dir, digest) in sorted(nodes.items())
        ]
        with self.transaction():
            self._conn.execute("DELETE FROM merkle_nodes")
            self._conn.executemany(
                "INSERT INTO merkle_nodes (path, is_dir, hash) VALUES (?, ?, ?)",
                rows,
            )

    def load_merkle(self) -> dict[str, tuple[bool, str]]:
        rows = self._conn.execute("SELECT path, is_dir, hash FROM merkle_nodes").fetchall()
        return {str(r["path"]): (bool(r["is_dir"]), str(r["hash"])) for r in rows}

    def delete_file(self, path: str) -> None:
        self._conn.execute("DELETE FROM files WHERE path = ?", (path,))

    def upsert_file(
        self,
        entry: ScanEntry,
        extraction: FileExtraction,
        indexed_at: str | None = None,
    ) -> int:
        ts = indexed_at or _now_iso()
        with self.transaction():
            self._conn.execute("DELETE FROM files WHERE path = ?", (entry.path,))
            cur = self._conn.execute(
                "INSERT INTO files "
                "(path, language, tier, sha256, size_bytes, mtime_ns, line_count, "
                "token_estimate, parse_ok, parse_error, indexed_at, package_name) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    entry.path,
                    extraction.language,
                    extraction.tier,
                    entry.sha256,
                    entry.size_bytes,
                    entry.mtime_ns,
                    extraction.line_count,
                    extraction.token_estimate,
                    1 if extraction.parse_ok else 0,
                    extraction.parse_error,
                    ts,
                    extraction.package_name,
                ),
            )
            file_id = int(cur.lastrowid)
            if extraction.web and any(extraction.web.values()):
                self._conn.execute("INSERT INTO web_facts VALUES (?,?)", (file_id, json.dumps(extraction.web)))
            file_name = entry.path.rsplit("/", 1)[-1]
            fcur = self._conn.execute(
                "INSERT INTO nodes "
                "(type, file_id, name, qualified_name, kind, start_line, end_line, "
                "signature, body_text, body_truncated) "
                "VALUES ('File', ?, ?, ?, 'file', 1, ?, ?, '', 0)",
                (file_id, file_name, entry.path, extraction.line_count, entry.path),
            )
            file_node_id = int(fcur.lastrowid)

            fn_node_ids: list[int] = []
            seen_keys: dict[tuple[str, int], int] = {}
            def_edges: list[tuple[int, int, str, float, float, str | None]] = []
            for fn in extraction.functions:
                base_key = (fn.qualified_name, fn.start_line)
                count = seen_keys.get(base_key, 0)
                seen_keys[base_key] = count + 1
                qname = fn.qualified_name if count == 0 else f"{fn.qualified_name}#{count}"
                ncur = self._conn.execute(
                    "INSERT INTO nodes "
                    "(type, file_id, name, qualified_name, kind, start_line, end_line, "
                    "signature, body_text, body_truncated, start_byte, end_byte, fixed_arity) "
                    "VALUES ('Function', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        file_id,
                        fn.name,
                        qname,
                        fn.kind,
                        fn.start_line,
                        fn.end_line,
                        fn.signature,
                        fn.body_text,
                        1 if fn.body_truncated else 0, fn.start_byte, fn.end_byte, fn.fixed_arity,
                    ),
                )
                nid = int(ncur.lastrowid)
                fn_node_ids.append(nid)
                def_edges.append((file_node_id, nid, "DEFINES", 1.0, 1.0, None))
                def_edges.append((nid, file_node_id, "DEFINED_BY", 1.0, 1.0, None))

            if def_edges:
                self._conn.executemany(
                    "INSERT OR IGNORE INTO edges (src, dst, type, weight, confidence, tier) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    def_edges,
                )

            if extraction.imports:
                self._conn.executemany(
                    "INSERT INTO raw_imports (file_id, raw, kind, line,start_byte,end_byte) VALUES (?, ?, ?, ?,?,?)",
                    [(file_id, imp.raw, imp.kind, imp.line, imp.start_byte, imp.end_byte) for imp in extraction.imports],
                )

            if extraction.calls:
                call_rows = [
                    (
                        file_id,
                        fn_node_ids[call.caller_index]
                        if (call.caller_index is not None and 0 <= call.caller_index < len(fn_node_ids))
                        else None,
                        call.callee_name,
                        call.qualifier,
                        1 if call.is_member else 0,
                        call.line,
                        call.receiver_type,
                        1 if call.receiver_is_self else 0,
                        call.call_kind,
                        call.lexical_kind,
                        call.lexical_target,
                        call.lexical_symbol,
                        call.receiver_pkg, call.start_byte, call.end_byte, call.argument_count,
                    )
                    for call in extraction.calls
                ]
                self._conn.executemany(
                    "INSERT INTO raw_calls "
                    "(file_id, caller_node_id, callee_name, qualifier, is_member, line, "
                    "receiver_type, receiver_is_self, call_kind, lexical_kind, "
                    "lexical_target, lexical_symbol, receiver_pkg, start_byte, end_byte, argument_count) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    call_rows,
                )

            return file_id

    def replace_resolved_edges(
        self,
        file_ids: Sequence[int],
        edges: Sequence[ResolvedEdge],
        edge_families: Sequence[str] = ("IMPORTS", "CALLS"),
    ) -> None:
        unique_ids = sorted(set(file_ids))
        with self.transaction():
            if unique_ids:
                if "IMPORTS" in edge_families:
                    self._delete_file_outgoing_imports(unique_ids)
                if "CALLS" in edge_families:
                    self._delete_file_outgoing_calls(unique_ids)
            if edges:
                rows: list[tuple[int, int, str, float, float, str | None]] = []
                for edge in edges:
                    rows.append(
                        (edge.src, edge.dst, edge.type, edge.weight, edge.confidence, edge.tier)
                    )
                    rev = REVERSE_EDGE_TYPE.get(edge.type)
                    if rev is not None:
                        rows.append(
                            (edge.dst, edge.src, rev, edge.weight, edge.confidence, edge.tier)
                        )
                self._conn.executemany(
                    "INSERT OR IGNORE INTO edges (src, dst, type, weight, confidence, tier) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    rows,
                )

    def _delete_file_outgoing_imports(self, file_ids: Sequence[int]) -> None:
        for batch in _chunks(file_ids):
            marks = ",".join("?" for _ in batch)
            fnodes = [
                int(r["id"])
                for r in self._conn.execute(
                    f"SELECT id FROM nodes WHERE type = 'File' AND file_id IN ({marks})",
                    batch,
                ).fetchall()
            ]
            if not fnodes:
                continue
            nmarks = ",".join("?" for _ in fnodes)
            self._conn.execute(
                f"DELETE FROM edges WHERE type = 'IMPORTS' AND src IN ({nmarks})",
                fnodes,
            )
            self._conn.execute(
                f"DELETE FROM edges WHERE type = 'IMPORTED_BY' AND dst IN ({nmarks})",
                fnodes,
            )

    def _delete_file_outgoing_calls(self, file_ids: Sequence[int]) -> None:
        for batch in _chunks(file_ids):
            marks = ",".join("?" for _ in batch)
            fn_ids = [
                int(r["id"])
                for r in self._conn.execute(
                    f"SELECT id FROM nodes WHERE type = 'Function' AND file_id IN ({marks})",
                    batch,
                ).fetchall()
            ]
            if not fn_ids:
                continue
            for nbatch in _chunks(fn_ids):
                nmarks = ",".join("?" for _ in nbatch)
                self._conn.execute(
                    f"DELETE FROM edges WHERE type = 'CALLS' AND src IN ({nmarks})",
                    nbatch,
                )
                self._conn.execute(
                    f"DELETE FROM edges WHERE type = 'CALLED_BY' AND dst IN ({nmarks})",
                    nbatch,
                )

    def replace_cochange_edges(self, edges: Sequence[CoChangeEdge]) -> int:
        node_map = self.file_node_ids_by_path()
        rows: list[tuple[int, int, str, float, float, None]] = []
        for edge in edges:
            src_id = node_map.get(edge.src_path)
            dst_id = node_map.get(edge.dst_path)
            if src_id is None or dst_id is None or src_id == dst_id:
                continue
            rows.append((src_id, dst_id, "GIT_CO_CHANGE", edge.weight, 1.0, None))
            rows.append((dst_id, src_id, "GIT_CO_CHANGE", edge.weight, 1.0, None))
        with self.transaction():
            self._conn.execute("DELETE FROM edges WHERE type = 'GIT_CO_CHANGE'")
            if rows:
                self._conn.executemany(
                    "INSERT INTO edges (src, dst, type, weight, confidence, tier) "
                    "VALUES (?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(src, dst, type) DO UPDATE SET weight = MAX(edges.weight, excluded.weight)",
                    rows,
                )
        row = self._conn.execute(
            "SELECT COUNT(*) AS cnt FROM edges WHERE type = 'GIT_CO_CHANGE'"
        ).fetchone()
        return int(row["cnt"]) if row is not None else 0

    def files_by_path(self) -> dict[str, FileRow]:
        rows = self._conn.execute("SELECT * FROM files ORDER BY path").fetchall()
        return {str(r["path"]): _row_to_file(r) for r in rows}

    def file_row(self, path: str) -> FileRow | None:
        row = self._conn.execute("SELECT * FROM files WHERE path = ?", (path,)).fetchone()
        return _row_to_file(row) if row is not None else None

    def file_node_ids_by_path(self) -> dict[str, int]:
        rows = self._conn.execute(
            "SELECT f.path, n.id FROM nodes n JOIN files f ON f.id = n.file_id "
            "WHERE n.type = 'File'"
        ).fetchall()
        return {str(r["path"]): int(r["id"]) for r in rows}

    def file_node_id(self, path: str) -> int:
        row = self._conn.execute(
            "SELECT n.id FROM nodes n JOIN files f ON f.id = n.file_id "
            "WHERE n.type = 'File' AND f.path = ?",
            (path,),
        ).fetchone()
        if row is None:
            raise KeyError(f"file node not found: {path}")
        return int(row["id"])

    def functions_in_file(self, path: str) -> list[NodeRow]:
        rows = self._conn.execute(
            "SELECT n.*, f.path AS file_path FROM nodes n "
            "JOIN files f ON f.id = n.file_id "
            "WHERE n.type = 'Function' AND f.path = ? "
            "ORDER BY n.start_line, n.qualified_name",
            (path,),
        ).fetchall()
        return [_row_to_node(r) for r in rows]

    def node(self, node_id: int) -> NodeRow:
        row = self._conn.execute(
            "SELECT n.*, f.path AS file_path FROM nodes n "
            "JOIN files f ON f.id = n.file_id "
            "WHERE n.id = ?",
            (node_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"node not found: {node_id}")
        return _row_to_node(row)

    def find_functions(self, name: str) -> list[NodeRow]:
        rows = self._conn.execute(
            "SELECT n.*, f.path AS file_path FROM nodes n "
            "JOIN files f ON f.id = n.file_id "
            "WHERE n.type = 'Function' AND n.name = ? "
            "ORDER BY f.path, n.start_line, n.qualified_name",
            (name,),
        ).fetchall()
        return [_row_to_node(r) for r in rows]

    def neighbors(
        self,
        node_id: int,
        edge_types: Sequence[str],
        direction: str = "out",
        min_confidence: float | None = None,
    ) -> list[tuple[NodeRow, EdgeRow]]:
        if not edge_types:
            return []
        marks = ",".join("?" for _ in edge_types)
        conf_clause = " AND e.confidence >= ?" if min_confidence is not None else ""
        conf_args: tuple[Any, ...] = (min_confidence,) if min_confidence is not None else ()
        results: list[tuple[NodeRow, EdgeRow]] = []
        if direction in ("out", "both"):
            rows = self._conn.execute(
                f"SELECT e.id AS e_id, e.src, e.dst, e.type AS e_type, e.weight, e.confidence, e.tier, "
                f"n.*, f.path AS file_path "
                f"FROM edges e "
                f"JOIN nodes n ON n.id = e.dst "
                f"JOIN files f ON f.id = n.file_id "
                f"WHERE e.src = ? AND e.type IN ({marks}){conf_clause} "
                f"ORDER BY f.path, n.start_line, n.qualified_name, e.type",
                (node_id, *edge_types, *conf_args),
            ).fetchall()
            results.extend(self._unpack_neighbor_rows(rows))
        if direction in ("in", "both"):
            rows = self._conn.execute(
                f"SELECT e.id AS e_id, e.src, e.dst, e.type AS e_type, e.weight, e.confidence, e.tier, "
                f"n.*, f.path AS file_path "
                f"FROM edges e "
                f"JOIN nodes n ON n.id = e.src "
                f"JOIN files f ON f.id = n.file_id "
                f"WHERE e.dst = ? AND e.type IN ({marks}){conf_clause} "
                f"ORDER BY f.path, n.start_line, n.qualified_name, e.type",
                (node_id, *edge_types, *conf_args),
            ).fetchall()
            results.extend(self._unpack_neighbor_rows(rows))
        if direction not in ("out", "in", "both"):
            raise ValueError(f"invalid direction: {direction}")
        return results

    def trusted_neighbors(
        self,
        node_id: int,
        edge_types: Sequence[str],
        direction: str = "out",
        min_confidence: float = TRUSTED_EDGE_CONFIDENCE,
    ) -> list[tuple[NodeRow, EdgeRow]]:
        return self.neighbors(node_id, edge_types, direction=direction, min_confidence=min_confidence)

    @staticmethod
    def _unpack_neighbor_rows(rows: Sequence[sqlite3.Row]) -> list[tuple[NodeRow, EdgeRow]]:
        out: list[tuple[NodeRow, EdgeRow]] = []
        for r in rows:
            node = _row_to_node(r)
            edge = EdgeRow(
                id=int(r["e_id"]),
                src=int(r["src"]),
                dst=int(r["dst"]),
                type=str(r["e_type"]),
                weight=float(r["weight"]),
                confidence=float(r["confidence"]),
                tier=r["tier"],
            )
            out.append((node, edge))
        return out

    def iter_nodes(self, type: str | None = None) -> Iterator[NodeRow]:
        if type is None:
            cur = self._conn.execute(
                "SELECT n.*, f.path AS file_path FROM nodes n "
                "JOIN files f ON f.id = n.file_id "
                "ORDER BY f.path, n.type, n.start_line, n.qualified_name"
            )
        else:
            cur = self._conn.execute(
                "SELECT n.*, f.path AS file_path FROM nodes n "
                "JOIN files f ON f.id = n.file_id "
                "WHERE n.type = ? "
                "ORDER BY f.path, n.start_line, n.qualified_name",
                (type,),
            )
        for row in cur:
            yield _row_to_node(row)

    def iter_edges(
        self,
        edge_types: Sequence[str] | None = None,
        min_confidence: float | None = None,
    ) -> Iterator[EdgeRow]:
        clauses: list[str] = []
        params: list[Any] = []
        if edge_types is not None:
            if not edge_types:
                return
            marks = ",".join("?" for _ in edge_types)
            clauses.append(f"type IN ({marks})")
            params.extend(edge_types)
        if min_confidence is not None:
            clauses.append("confidence >= ?")
            params.append(min_confidence)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        cur = self._conn.execute(f"SELECT * FROM edges{where} ORDER BY id", tuple(params))
        for row in cur:
            yield _row_to_edge(row)

    def trusted_edges(
        self,
        edge_types: Sequence[str] | None = None,
        min_confidence: float = TRUSTED_EDGE_CONFIDENCE,
    ) -> Iterator[EdgeRow]:
        return self.iter_edges(edge_types=edge_types, min_confidence=min_confidence)

    def graph_edges(
        self,
        trusted_only: bool = True,
        edge_types: Sequence[str] | None = None,
    ) -> list[EdgeRow]:
        min_conf = TRUSTED_EDGE_CONFIDENCE if trusted_only else None
        return list(self.iter_edges(edge_types=edge_types, min_confidence=min_conf))

    def raw_imports_for_files(self, file_ids: Sequence[int]) -> list[RawImportRow]:
        out: list[RawImportRow] = []
        for batch in _chunks(sorted(set(file_ids))):
            marks = ",".join("?" for _ in batch)
            rows = self._conn.execute(
                f"SELECT * FROM raw_imports WHERE file_id IN ({marks}) ORDER BY file_id, line, id",
                batch,
            ).fetchall()
            out.extend(
                RawImportRow(
                    id=int(r["id"]),
                    file_id=int(r["file_id"]),
                    raw=str(r["raw"]),
                    kind=str(r["kind"]),
                    line=int(r["line"]),
                    end_byte=r["end_byte"],
                )
                for r in rows
            )
        return out

    def raw_calls_for_files(self, file_ids: Sequence[int]) -> list[RawCallRow]:
        out: list[RawCallRow] = []
        for batch in _chunks(sorted(set(file_ids))):
            marks = ",".join("?" for _ in batch)
            rows = self._conn.execute(
                f"SELECT * FROM raw_calls WHERE file_id IN ({marks}) ORDER BY file_id, line, id",
                batch,
            ).fetchall()
            out.extend(
                RawCallRow(
                    id=int(r["id"]),
                    file_id=int(r["file_id"]),
                    caller_node_id=int(r["caller_node_id"]) if r["caller_node_id"] is not None else None,
                    callee_name=str(r["callee_name"]),
                    qualifier=r["qualifier"],
                    is_member=bool(r["is_member"]),
                    line=int(r["line"]),
                    receiver_type=r["receiver_type"],
                    receiver_is_self=bool(r["receiver_is_self"]),
                    call_kind=str(r["call_kind"] or "call"),
                    lexical_kind=r["lexical_kind"],
                    lexical_target=r["lexical_target"],
                    lexical_symbol=r["lexical_symbol"],
                    receiver_pkg=r["receiver_pkg"], start_byte=r["start_byte"], end_byte=r["end_byte"],
                    argument_count=r["argument_count"],
                )
                for r in rows
            )
        return out

    def record_call_outcomes(self, evidence: list[tuple], candidates: list[tuple]) -> None:
        self._conn.executemany("DELETE FROM call_candidates WHERE site=?", ((e[-1],) for e in evidence))
        self._conn.executemany("INSERT INTO call_candidates VALUES (?,?)",candidates)
        self._conn.executemany("UPDATE raw_calls SET outcome=?, rule=?, target=? WHERE id=?", evidence)

    def raw_counts(self) -> tuple[int, int]:
        imp = int(self._conn.execute("SELECT COUNT(*) FROM raw_imports").fetchone()[0])
        cal = int(
            self._conn.execute(
                "SELECT COUNT(*) FROM raw_calls WHERE caller_node_id IS NOT NULL"
            ).fetchone()[0]
        )
        return imp, cal

    def update_file_call_stats(self, per_file: Mapping[int, tuple[int, ...]]) -> None:
        if not per_file:
            return
        rows: list[tuple[int, int, int, int, int, int, int]] = []
        for fid, vals in sorted(per_file.items()):
            if len(vals) == 2:
                amb, unres = vals
                rows.append((0, 0, 0, 0, amb, unres, fid))
            else:
                res, tr, sp, ext, amb, unres = vals
                rows.append((res, tr, sp, ext, amb, unres, fid))
        with self.transaction():
            self._conn.executemany(
                "UPDATE files SET resolved_calls = ?, trusted_calls = ?, "
                "speculative_calls = ?, external_calls = ?, "
                "ambiguous_calls = ?, unresolved_calls = ? WHERE id = ?",
                rows,
            )

    def call_resolution_totals(self) -> tuple[int, int]:
        row = self._conn.execute(
            "SELECT COALESCE(SUM(ambiguous_calls), 0) AS amb, "
            "COALESCE(SUM(unresolved_calls), 0) AS unres FROM files"
        ).fetchone()
        if row is None:
            return 0, 0
        return int(row["amb"]), int(row["unres"])

    def call_site_totals(self) -> dict[str, int]:
        row = self._conn.execute(
            "SELECT COALESCE(SUM(resolved_calls), 0) AS res, "
            "COALESCE(SUM(trusted_calls), 0) AS tr, "
            "COALESCE(SUM(speculative_calls), 0) AS sp, "
            "COALESCE(SUM(external_calls), 0) AS ext, "
            "COALESCE(SUM(ambiguous_calls), 0) AS amb, "
            "COALESCE(SUM(unresolved_calls), 0) AS unres FROM files"
        ).fetchone()
        if row is None:
            return {
                "resolved": 0,
                "trusted": 0,
                "speculative": 0,
                "external": 0,
                "ambiguous": 0,
                "unresolved": 0,
            }
        return {
            "resolved": int(row["res"]),
            "trusted": int(row["tr"]),
            "speculative": int(row["sp"]),
            "external": int(row["ext"]),
            "ambiguous": int(row["amb"]),
            "unresolved": int(row["unres"]),
        }

    def files_calling_names(self, names: set[str]) -> set[str]:
        if not names:
            return set()
        sorted_names = sorted(names)
        found: set[str] = set()
        for idx in range(0, len(sorted_names), 500):
            batch = sorted_names[idx : idx + 500]
            marks = ",".join("?" for _ in batch)
            rows = self._conn.execute(
                f"SELECT DISTINCT f.path FROM raw_calls rc "
                f"JOIN files f ON f.id = rc.file_id "
                f"WHERE rc.callee_name IN ({marks}) OR rc.lexical_symbol IN ({marks})",
                [*batch, *batch],
            ).fetchall()
            found.update(str(r["path"]) for r in rows)
        return found

    def files_importing_paths(self, paths: set[str], *, depth: int = 1) -> set[str]:
        if not paths:
            return set()
        sorted_paths = sorted(paths)
        found: set[str] = set()
        for idx in range(0, len(sorted_paths), 500):
            batch = sorted_paths[idx : idx + 500]
            marks = ",".join("?" for _ in batch)
            rows = self._conn.execute(
                f"SELECT DISTINCT src_f.path "
                f"FROM edges e "
                f"JOIN nodes dst_n ON dst_n.id = e.src "
                f"JOIN files dst_f ON dst_f.id = dst_n.file_id "
                f"JOIN nodes src_n ON src_n.id = e.dst "
                f"JOIN files src_f ON src_f.id = src_n.file_id "
                f"WHERE e.type = 'IMPORTED_BY' AND dst_f.path IN ({marks})",
                batch,
            ).fetchall()
            found.update(str(r["path"]) for r in rows)
        if depth > 1 and found - paths:
            return found | self.files_importing_paths(found - paths, depth=depth - 1)
        return found

    def function_names_in_paths(self, paths: set[str]) -> set[str]:
        if not paths:
            return set()
        sorted_paths = sorted(paths)
        found: set[str] = set()
        for idx in range(0, len(sorted_paths), 500):
            batch = sorted_paths[idx : idx + 500]
            marks = ",".join("?" for _ in batch)
            rows = self._conn.execute(
                f"SELECT DISTINCT n.name FROM nodes n "
                f"JOIN files f ON f.id = n.file_id "
                f"WHERE n.type = 'Function' AND f.path IN ({marks})",
                batch,
            ).fetchall()
            found.update(str(r["name"]) for r in rows)
        return found

    def imported_file_ids_map(self, file_ids: Sequence[int]) -> dict[int, list[int]]:
        mapping: dict[int, list[int]] = {fid: [] for fid in file_ids}
        for batch in _chunks(sorted(set(file_ids))):
            marks = ",".join("?" for _ in batch)
            rows = self._conn.execute(
                f"SELECT sn.file_id AS src_fid, dn.file_id AS dst_fid "
                f"FROM edges e "
                f"JOIN nodes sn ON sn.id = e.src "
                f"JOIN nodes dn ON dn.id = e.dst "
                f"WHERE e.type = 'IMPORTS' AND sn.file_id IN ({marks})",
                batch,
            ).fetchall()
            for r in rows:
                mapping[int(r["src_fid"])].append(int(r["dst_fid"]))
        return mapping

    def fixed_arities(self) -> dict[int, int]:
        return dict(self._conn.execute("SELECT id,fixed_arity FROM nodes WHERE fixed_arity IS NOT NULL"))

    def web_modules(self) -> dict[str, dict]:
        return {row[0]: json.loads(row[1]) for row in self._conn.execute(
            "SELECT f.path,w.payload FROM web_facts w JOIN files f ON f.id=w.file_id ORDER BY f.path"
        )}

    def web_functions(self):
        return self._conn.execute(
            "SELECT n.id,f.path,n.name,n.qualified_name,n.kind,n.start_line,n.start_byte "
            "FROM nodes n JOIN web_facts w ON n.file_id=w.file_id JOIN files f ON n.file_id=f.id "
            "WHERE n.type='Function'"
        )

    def replace_web_graph(self, web) -> None:
        types = (*WEB_EDGES, *WEB_EDGES.values())
        marks = ",".join("?" for _ in types)
        with self.transaction():
            self._conn.execute(f"DELETE FROM edges WHERE type IN ({marks})", types)
            self._conn.execute("DELETE FROM nodes WHERE type='UIElement'")
            file_ids = {row[0]: row[1] for row in self._conn.execute("SELECT path,id FROM files")}

            def add_ui(path, tag, label, location, line):
                start, end = location
                cursor = self._conn.execute(
                    "INSERT INTO nodes(type,file_id,name,qualified_name,kind,start_line,end_line,"
                    "start_byte,end_byte,signature,body_text) VALUES('UIElement',?,?,?,?,?,?,?,?,'','')",
                    (file_ids[path], label, f"jsx:{start}", tag, line, line, start, end),
                )
                return int(cursor.lastrowid)

            receipts = web.graph(add_ui) if web else []
            self.replace_resolved_edges(
                [], [ResolvedEdge(src, dst, kind, confidence=0.9, tier="web")
                     for src, dst, kind in sorted({receipt[:3] for receipt in receipts})],
            )
            edge_ids = {(r[1], r[2], r[3]): r[0] for r in self._conn.execute(
                f"SELECT id,src,dst,type FROM edges WHERE type IN ({marks})", types
            )}
            evidence = []
            for src, dst, kind, path, (start, end), details in receipts:
                value = json.dumps(details, sort_keys=True)
                for key in ((src, dst, kind), (dst, src, WEB_EDGES[kind])):
                    evidence.append((edge_ids[key], file_ids[path], start, end, value))
            self._conn.executemany("INSERT OR IGNORE INTO web_edge_sites VALUES (?,?,?,?,?)", evidence)

    def web_edge_evidence(self, edge_id: int) -> list[dict]:
        return [dict(file=path, span=[start, end], **json.loads(details)) for path, start, end, details in
                self._conn.execute(
                    "SELECT f.path,w.start_byte,w.end_byte,w.details FROM web_edge_sites w "
                    "JOIN files f ON w.file_id=f.id WHERE w.edge_id=? ORDER BY f.path,w.start_byte,w.end_byte,w.details",
                    (edge_id,),
                )]

    def all_functions_index(self) -> list[tuple[int, int, str, str, str, int, int | None]]:
        rows = self._conn.execute(
            "SELECT id, file_id, name, qualified_name, kind, start_line, end_byte FROM nodes WHERE type = 'Function'"
        ).fetchall()
        return [
            (
                int(r["id"]),
                int(r["file_id"]),
                str(r["name"]),
                str(r["qualified_name"]),
                str(r["kind"]),
                int(r["start_line"]),
                r["end_byte"],
            )
            for r in rows
        ]

    def integrity_check(self) -> dict[str, Any]:
        fk_violations = len(self._conn.execute("PRAGMA foreign_key_check").fetchall())
        dangling_edges = int(
            self._conn.execute(
                "SELECT COUNT(*) FROM edges e "
                "LEFT JOIN nodes sn ON sn.id = e.src "
                "LEFT JOIN nodes dn ON dn.id = e.dst "
                "WHERE sn.id IS NULL OR dn.id IS NULL"
            ).fetchone()[0]
        )
        asym_calls = int(
            self._conn.execute(
                "SELECT ("
                "  SELECT COUNT(*) FROM edges c "
                "  WHERE c.type = 'CALLS' AND NOT EXISTS ("
                "    SELECT 1 FROM edges r WHERE r.type = 'CALLED_BY' AND r.src = c.dst AND r.dst = c.src"
                "  )"
                ") + ("
                "  SELECT COUNT(*) FROM edges r "
                "  WHERE r.type = 'CALLED_BY' AND NOT EXISTS ("
                "    SELECT 1 FROM edges c WHERE c.type = 'CALLS' AND c.src = r.dst AND c.dst = r.src"
                "  )"
                ")"
            ).fetchone()[0]
        )
        return {
            "foreign_key_violations": fk_violations,
            "dangling_edges": dangling_edges,
            "calls_called_by_asymmetry": asym_calls,
        }

    def call_edges_by_tier(self, min_confidence: float | None = None) -> dict[str, int]:
        if min_confidence is None:
            rows = self._conn.execute(
                "SELECT COALESCE(tier, 'unknown') AS t, COUNT(*) AS cnt "
                "FROM edges WHERE type = 'CALLS' GROUP BY t ORDER BY t"
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT COALESCE(tier, 'unknown') AS t, COUNT(*) AS cnt "
                "FROM edges WHERE type = 'CALLS' AND confidence >= ? GROUP BY t ORDER BY t",
                (min_confidence,),
            ).fetchall()
        return {str(r["t"]): int(r["cnt"]) for r in rows}

    def find_call_line(
        self,
        caller_node_id: int,
        callee_name: str,
        callee_qname: str | None = None,
        tier: str | None = None,
    ) -> int | None:
        row = self._conn.execute(
            "SELECT MIN(c.line) FROM raw_calls c JOIN nodes n ON c.target=n.id "
            "WHERE c.caller_node_id=? AND n.name=? AND (? IS NULL OR n.qualified_name=?) "
            "AND (? IS NULL OR c.rule=?)", (caller_node_id,callee_name,callee_qname,callee_qname,tier,tier)
        ).fetchone()
        return row[0] if row else None

    def edge_counts(self) -> dict[str, int]:
        rows = self._conn.execute(
            "SELECT type, COUNT(*) AS cnt FROM edges GROUP BY type ORDER BY type"
        ).fetchall()
        return {str(r["type"]): int(r["cnt"]) for r in rows}

    def node_counts(self) -> dict[str, int]:
        rows = self._conn.execute(
            "SELECT type, COUNT(*) AS cnt FROM nodes GROUP BY type ORDER BY type"
        ).fetchall()
        return {str(r["type"]): int(r["cnt"]) for r in rows}

    def sample_call_rows(
        self,
        language: str | None = None,
        tier: str | None = None,
        min_confidence: float | None = None,
        include_guesses: bool = False,
    ) -> list[dict[str, Any]]:
        clauses = ["e.type = 'CALLS'"]
        params: list[Any] = []
        if language is not None:
            clauses.append("sf.language = ?")
            params.append(language)
        if tier is not None:
            clauses.append("e.tier = ?")
            params.append(tier)
        elif min_confidence is None and not include_guesses:
            clauses.append("e.confidence >= ?")
            params.append(TRUSTED_EDGE_CONFIDENCE)
        if min_confidence is not None:
            clauses.append("e.confidence >= ?")
            params.append(min_confidence)
        where = " AND ".join(clauses)
        rows = self._conn.execute(
            f"SELECT "
            f"sn.id AS caller_id, sf.path AS caller_path, sf.language AS caller_language, "
            f"sn.name AS caller_name, sn.qualified_name AS caller_qname, "
            f"sn.start_line AS caller_start, sn.signature AS caller_sig, "
            f"dn.id AS callee_id, df.path AS callee_path, "
            f"dn.name AS callee_name, dn.qualified_name AS callee_qname, "
            f"dn.start_line AS callee_start, dn.signature AS callee_sig, "
            f"e.tier AS tier, e.confidence AS confidence "
            f"FROM edges e "
            f"JOIN nodes sn ON sn.id = e.src "
            f"JOIN files sf ON sf.id = sn.file_id "
            f"JOIN nodes dn ON dn.id = e.dst "
            f"JOIN files df ON df.id = dn.file_id "
            f"WHERE {where} "
            f"ORDER BY sf.path, sn.qualified_name, sn.start_line, df.path, dn.qualified_name, dn.start_line",
            tuple(params),
        ).fetchall()
        return [dict(r) for r in rows]

    def canonical_dump(self) -> dict[str, Any]:
        files = [
            (
                str(r["path"]),
                str(r["language"]),
                str(r["tier"]),
                str(r["sha256"]),
                int(r["line_count"]),
                int(r["token_estimate"]),
                bool(r["parse_ok"]),
                r["parse_error"],
            )
            for r in self._conn.execute(
                "SELECT path, language, tier, sha256, line_count, token_estimate, parse_ok, parse_error "
                "FROM files ORDER BY path"
            ).fetchall()
        ]
        node_keys: dict[int, tuple[Any, ...]] = {}
        functions: list[tuple[Any, ...]] = []
        elements = []
        for r in self._conn.execute(
            "SELECT n.id, n.type, n.name, n.kind, n.start_byte, n.end_byte, f.path, n.qualified_name, n.start_line, n.end_line "
            "FROM nodes n JOIN files f ON f.id = n.file_id"
        ).fetchall():
            nid = int(r["id"])
            if r["type"] == "File":
                node_keys[nid] = ("File", str(r["path"]))
            elif r["type"] == "UIElement":
                node_keys[nid] = ("UIElement", r["path"], r["start_byte"])
                elements.append((r["path"], r["kind"], r["name"], r["start_byte"], r["end_byte"]))
            else:
                qname = str(r["qualified_name"])
                sline = int(r["start_line"])
                eline = int(r["end_line"])
                path = str(r["path"])
                node_keys[nid] = ("Function", path, qname, sline)
                functions.append((path, qname, sline, eline))
        functions.sort()

        edges = sorted(
            (
                node_keys[int(r["src"])],
                node_keys[int(r["dst"])],
                str(r["type"]),
                round(float(r["weight"]), 6),
                round(float(r["confidence"]), 6),
                r["tier"],
            )
            for r in self._conn.execute(
                "SELECT src, dst, type, weight, confidence, tier FROM edges"
            ).fetchall()
        )
        result = {
            "files": files,
            "functions": functions,
            "edges": edges,
        }
        if elements:
            result["ui_elements"] = sorted(elements)
        receipts = [
            (node_keys[src], node_keys[dst], kind, path, start, end, details)
            for src, dst, kind, path, start, end, details in self._conn.execute(
                "SELECT e.src,e.dst,e.type,f.path,w.start_byte,w.end_byte,w.details FROM web_edge_sites w "
                "JOIN edges e ON e.id=w.edge_id JOIN files f ON f.id=w.file_id"
            )
        ]
        if receipts:
            result["web_edge_sites"] = sorted(receipts)
        return result
