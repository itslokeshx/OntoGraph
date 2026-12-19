"""Unit tests for ontology, SQLite schema/migrations, CAS source store, and FTS5."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from ontograph.errors import SchemaMismatchError, SnapshotCorruptError
from ontograph.graph.ontology import (
    NUM_DIRECTIONAL_RELATIONS,
    NUM_FORWARD_RELATIONS,
    NodeKind,
    RelationFamily,
    relation_family_from_directional,
    reverse_relation_id,
)
from ontograph.index.hashing import sha256_bytes
from ontograph.storage.database import check_database_integrity, open_database, write_transaction
from ontograph.storage.fts import (
    delete_fts_document,
    search_fts,
    upsert_fts_document,
    verify_fts_integrity,
)
from ontograph.storage.migrations import backup_and_reinitialize
from ontograph.storage.source_store import SourceStore, slice_by_lines


def test_ontology_invariants() -> None:
    assert len(NodeKind) == 6
    assert len(RelationFamily) == NUM_FORWARD_RELATIONS == 9
    assert NUM_DIRECTIONAL_RELATIONS == 18
    for fam in RelationFamily:
        rev = reverse_relation_id(fam)
        assert rev == int(fam) + 9
        assert relation_family_from_directional(rev) == fam


def test_source_store_roundtrip_dedup_corruption_and_gc(tmp_path: Path) -> None:
    store = SourceStore(tmp_path / "cas")
    samples = [
        b"",
        b"\xef\xbb\xbfconst x = 1;\r\nconst y = 2;\r\n",
        "def gr\u00fc\u00dfe():\n    return 'caf\xe9'\n".encode(),
        b"no trailing newline",
    ]
    hashes: list[str] = []
    for raw in samples:
        info1 = store.put_bytes(raw)
        info2 = store.put_bytes(raw)
        assert info1.sha256 == sha256_bytes(raw)
        assert info2.deduplicated is True
        assert store.recover_bytes(info1.sha256) == raw
        hashes.append(info1.sha256)

    # Line slicing and byte slicing
    sliced = slice_by_lines(samples[1], 2, 2)
    assert sliced == b"const y = 2;\r\n"
    assert store.slice_bytes(hashes[1], 3, 15) == b"const x = 1;"

    # Tampered blob raises SnapshotCorruptError
    blob = store.blob_path(hashes[2])
    blob.write_bytes(b"corrupted-zlib")
    with pytest.raises(SnapshotCorruptError):
        store.recover_bytes(hashes[2])

    # GC removes unreferenced blobs only
    removed = store.gc_unreferenced({hashes[0], hashes[1]})
    assert removed == 2
    assert store.exists(hashes[0])
    assert not store.exists(hashes[3])


def test_schema_mismatch_requires_explicit_backup(tmp_path: Path) -> None:
    db = tmp_path / "index.db"
    raw_conn = sqlite3.connect(db)
    raw_conn.execute("CREATE TABLE legacy(x INT)")
    raw_conn.execute("PRAGMA user_version = 99")
    raw_conn.commit()
    raw_conn.close()

    with pytest.raises(SchemaMismatchError):
        open_database(db)

    bak = backup_and_reinitialize(db)
    assert bak is not None and bak.exists()
    conn = open_database(db)
    assert check_database_integrity(conn)["valid"] is True
    conn.close()


def test_fts5_weighted_search_update_delete_and_safety(tmp_path: Path) -> None:
    db = tmp_path / "index.db"
    conn = open_database(db)
    with write_transaction(conn):
        conn.execute(
            "INSERT INTO files(path, language, sha256, size, mtime_ns, parse_status, "
            "generation, encoding, encoding_reliable, line_ending) "
            "VALUES (?, 'python', ?, 10, 1, 'PARSED', 1, 'utf-8', 1, 'lf')",
            ("services/payment_service.py", "a" * 64),
        )
        fid1 = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
        upsert_fts_document(
            conn,
            fid1,
            "services/payment_service.py",
            "processOrder uniqueChargeToken",
            '"payment failed"',
            "def processOrder(): return 'payment failed'",
        )

        conn.execute(
            "INSERT INTO files(path, language, sha256, size, mtime_ns, parse_status, "
            "generation, encoding, encoding_reliable, line_ending) "
            "VALUES (?, 'python', ?, 10, 1, 'PARSED', 1, 'utf-8', 1, 'lf')",
            ("docs/notes.md", "b" * 64),
        )
        fid2 = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
        upsert_fts_document(
            conn,
            fid2,
            "docs/notes.md",
            "",
            "",
            "This unrelated note mentions payment once in passing.",
        )

    assert verify_fts_integrity(conn)["integrity_ok"] is True

    hits = search_fts(conn, "payment failed", snapshot_id="gen:1")
    assert [h.path for h in hits] == ["services/payment_service.py", "docs/notes.md"]

    # Punctuation / FTS operator / camelCase safety
    assert search_fts(conn, '^**() AND NOT OR "unclosed_zzzxxyyzz') == []
    camel_hits = search_fts(conn, 'TypeError: (createOrder) AND NOT OR "unclosed')
    assert camel_hits and camel_hits[0].path == "services/payment_service.py"
    exact_camel = search_fts(conn, "processOrder")
    assert exact_camel and exact_camel[0].path == "services/payment_service.py"
    assert search_fts(conn, "") == []

    assert search_fts(conn, "uniqueChargeToken")[0].path == "services/payment_service.py"

    # Update & delete maintain strict external-content FTS5 sync
    with write_transaction(conn):
        upsert_fts_document(
            conn,
            fid1,
            "services/payment_service.py",
            "refundOrder",
            '"refund complete"',
            "def refundOrder(): return 'refund complete'",
        )
    assert search_fts(conn, "uniqueChargeToken") == []
    assert search_fts(conn, "refundOrder")[0].path == "services/payment_service.py"

    with write_transaction(conn):
        delete_fts_document(conn, fid1)
        conn.execute("DELETE FROM files WHERE file_id = ?", (fid1,))

    integrity = check_database_integrity(conn)
    assert integrity["valid"] is True
    assert integrity["fts"]["files_count"] == 1
    conn.close()
