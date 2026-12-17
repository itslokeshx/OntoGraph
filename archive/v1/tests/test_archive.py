import os
from pathlib import Path
import sqlite3

import pytest

from indexer.graph_store import GraphStore
from indexer.indexer import index_repo
from indexer.syntax import unpack, validate


def test_snapshot_roundtrip_errors_gaps_and_same_mtime(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    source = b"\xef\xbb\xbf# \xff\r\n  \r\ndef f(:\r\n"
    path = root / "a.py"
    path.write_bytes(source)
    (root / "b.py").write_bytes(source)
    (root / "outside.py").symlink_to(tmp_path / "secret")
    db = tmp_path / "db"
    first = index_repo(root, db, mine_cochange=False)
    assert first.syntax_errors > 0
    with GraphStore.open(db) as store:
        assert store.archive.source(first.snapshot, "a.py") == source
        assert store._conn.execute("SELECT count(*) FROM source_objects").fetchone()[0] == 1
        tree, count = store._conn.execute("SELECT packed,nodes FROM syntax_trees").fetchone()
        rows, gaps = unpack(tree)
        assert len(rows) == count
        validate(rows, gaps, len(source))
        assert any(e.reason == "symlink" for e in store.archive.manifest(first.snapshot))
    stamp = path.stat().st_mtime_ns
    path.write_bytes(source.replace(b"f(", b"g("))
    os.utime(path, ns=(stamp, stamp))
    second = index_repo(root, db, mine_cochange=False)
    assert second.snapshot != first.snapshot
    with GraphStore.open(db) as store:
        assert store.archive.source(first.snapshot, "a.py") == source
        assert store.archive.source(second.snapshot, "a.py") == path.read_bytes()


def test_failed_publication_preserves_old_graph(tmp_path, monkeypatch):
    from indexer import indexer
    root = tmp_path / "repo"
    root.mkdir()
    path = root / "a.py"
    path.write_text("def old(): pass")
    db = tmp_path / "db"
    first = index_repo(root, db, mine_cochange=False)
    path.write_text("def new(): pass")
    def fail(*args, **kwargs):
        with sqlite3.connect(db) as reader:
            assert reader.execute("SELECT name FROM nodes WHERE type='Function'").fetchone()[0] == "old"
        raise KeyboardInterrupt()
    monkeypatch.setattr(indexer, "resolve_scope", fail)
    with pytest.raises(KeyboardInterrupt):
        index_repo(root, db, force=True, mine_cochange=False)
    with GraphStore.open(db) as store:
        assert store.get_meta("snapshot") == first.snapshot
        assert store.find_functions("old")
        assert not store.find_functions("new")
