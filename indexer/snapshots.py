"""Content-addressed source storage, immutable manifests and current analysis receipts."""
from __future__ import annotations

from dataclasses import astuple
from hashlib import sha256
import codecs
import json
import sqlite3
from pathlib import Path

from indexer.inventory import Entry, discover
from indexer.models import StageError

DDL = """
CREATE TABLE IF NOT EXISTS source_objects(
 digest TEXT PRIMARY KEY, content BLOB NOT NULL, encoding TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots(
 id TEXT PRIMARY KEY, repository TEXT NOT NULL, configuration TEXT NOT NULL, git_base TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS compiler_sites(
 snapshot TEXT REFERENCES snapshots(id), path TEXT, start INTEGER, end INTEGER, declaration TEXT NOT NULL,
 PRIMARY KEY(snapshot,path,start,end)
);
CREATE TABLE IF NOT EXISTS inventory(
 snapshot TEXT REFERENCES snapshots(id), path TEXT, classification TEXT NOT NULL,
 language TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL,
 digest TEXT REFERENCES source_objects(digest), size INTEGER NOT NULL, tracked INTEGER NOT NULL,
 PRIMARY KEY(snapshot,path)
);
CREATE TABLE IF NOT EXISTS syntax_trees(
 digest TEXT REFERENCES source_objects(digest), language TEXT, configuration TEXT, packed BLOB,
 nodes INTEGER NOT NULL, gaps INTEGER NOT NULL, errors INTEGER NOT NULL, calls INTEGER NOT NULL, diagnostic TEXT,
 PRIMARY KEY(digest,language,configuration)
);
"""


def encoding(data: bytes) -> str:
    for bom, label in ((codecs.BOM_UTF32_BE, "utf-32be-bom"), (codecs.BOM_UTF32_LE, "utf-32le-bom"),
                       (codecs.BOM_UTF16_BE, "utf-16be-bom"), (codecs.BOM_UTF16_LE, "utf-16le-bom"),
                       (codecs.BOM_UTF8, "utf-8-bom")):
        if data.startswith(bom):
            return label
    try:
        data.decode("utf8")
        return "utf-8"
    except UnicodeDecodeError:
        return "non-utf8"


def manifest_id(root: Path, config: str, git_base: str, entries: list[Entry]) -> str:
    h = sha256()
    for item in ([str(root), config, git_base], *(astuple(e) for e in entries)):
        h.update(json.dumps(item, ensure_ascii=True, separators=(",", ":")).encode() + b"\n")
    return h.hexdigest()


class Archive:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def capture(self, root: Path, db: Path, config: str, git_base: str) -> tuple[str, list[Entry]]:
        known = {r[0] for r in self.conn.execute("SELECT digest FROM source_objects")}
        def save(digest: str, data: bytes) -> None:
            if digest not in known:
                self.conn.execute("INSERT INTO source_objects VALUES (?,?,?)", (digest, data, encoding(data)))
                known.add(digest)
        entries = discover(root, db, save)
        snapshot = manifest_id(root, config, git_base, entries)
        if self.conn.execute("SELECT 1 FROM snapshots WHERE id=?", (snapshot,)).fetchone() is None:
            self.conn.execute("INSERT INTO snapshots VALUES (?,?,?,?)", (snapshot, str(root), config, git_base))
            self.conn.executemany("INSERT INTO inventory VALUES (?,?,?,?,?,?,?,?,?)",
                                  ((snapshot, *astuple(e)) for e in entries))
        return snapshot, entries

    def content(self, digest: str) -> bytes:
        row = self.conn.execute("SELECT content FROM source_objects WHERE digest=?", (digest,)).fetchone()
        if row is None:
            raise StageError("archive", f"missing source object {digest}")
        return row[0]

    def source(self, snapshot: str, path: str) -> bytes:
        row = self.conn.execute("SELECT content FROM inventory JOIN source_objects USING(digest) "
                                "WHERE snapshot=? AND path=?", (snapshot, path)).fetchone()
        if row is None:
            raise StageError("archive", f"no preserved source for {path} in {snapshot}")
        return row[0]

    def manifest(self, snapshot: str) -> list[Entry]:
        return [Entry(*r[:-1], bool(r[-1])) for r in self.conn.execute(
            "SELECT path,classification,language,status,reason,digest,size,tracked "
            "FROM inventory WHERE snapshot=? ORDER BY path", (snapshot,))]
