from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import subprocess

import pytest

from indexer.extractor import MAX_FUNCTIONS_PER_FILE, extract_file
from indexer.graph_store import GraphStore
from indexer.indexer import index_repo
from indexer.languages import LANGUAGE_CONFIGS
from indexer.models import StageError
from tests.conftest import git_env


def test_never_crash_edge_case_files(tmp_path: Path) -> None:
    repo = tmp_path / "hostile"
    repo.mkdir()
    outside = tmp_path / "secret.py"
    outside.write_text("def secret():\n    return 1\n", encoding="utf-8")

    (repo / "empty.py").write_bytes(b"")
    (repo / "spaces.py").write_text("   \n\t\n  \n", encoding="utf-8")
    (repo / "comment_only.py").write_text(f"{chr(35)} only a comment\n", encoding="utf-8")
    (repo / "syntax_err.py").write_text("def ok():\n    return 1\ndef broken(:\n    ((((\n", encoding="utf-8")
    (repo / "latin1.py").write_bytes(b"def caf\xe9():\n    return '\xff\xfe'\n")
    (repo / "bom.py").write_bytes(b"\xef\xbb\xbfdef with_bom():\n    return 7\n")
    (repo / "binary.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    (repo / "minified_2mb.js").write_bytes(b"var x=1;" * 270_000)
    (repo / "long_900kb.py").write_bytes(b"def long_fn():\n    s = '" + (b"a" * 890_000) + b"'\n    return s\n")
    (repo / "deep_nest.py").write_text("x = " + ("(" * 5000) + "1" + (")" * 5000) + "\n", encoding="utf-8")
    (repo / "crlf.py").write_bytes(b"def win_a():\r\n    return 1\r\ndef mix_b():\n    return win_a()\r\n")
    (repo / "dup1.py").write_text("def same_name():\n    return 1\n", encoding="utf-8")
    (repo / "dup2.py").write_text("def same_name():\n    return 2\n", encoding="utf-8")
    (repo / "Overload.java").write_text(
        "class Overload {\n    int m(int x) { return x; }\n    int m(String s) { return 0; }\n}\n",
        encoding="utf-8",
    )
    (repo / "oneline_dup.py").write_text("def f(): pass\n", encoding="utf-8")

    os.symlink(repo / "missing_target.py", repo / "broken_link.py")
    os.symlink(outside, repo / "escape_link.py")
    os.symlink(repo / "loop_b.py", repo / "loop_a.py")
    os.symlink(repo / "loop_a.py", repo / "loop_b.py")
    os.symlink(repo, repo / "dir_loop")

    db = tmp_path / "hostile.db"
    stats = index_repo(repo, db_path=db, base_commit="nonexistent_sha_1234")
    assert stats.files_skipped >= 5
    assert stats.files_total >= 12
    assert any("invalid base commit" in w for w in stats.warnings)

    with GraphStore.open(db) as store:
        indexed = set(store.files_by_path())
        for expected in (
            "empty.py",
            "spaces.py",
            "comment_only.py",
            "syntax_err.py",
            "latin1.py",
            "bom.py",
            "long_900kb.py",
            "deep_nest.py",
            "crlf.py",
            "dup1.py",
            "dup2.py",
            "Overload.java",
        ):
            assert expected in indexed
        assert "binary.png" not in indexed
        assert "minified_2mb.js" not in indexed
        assert "escape_link.py" not in indexed
        assert "broken_link.py" not in indexed
        assert "loop_a.py" not in indexed
        assert len(store.find_functions("ok")) == 1
        assert len(store.find_functions("with_bom")) == 1
        assert len(store.find_functions("m")) == 2


def test_many_functions_extraction_cap() -> None:
    total = MAX_FUNCTIONS_PER_FILE + 250
    src = "".join(f"def f{i}(): return {i}\n" for i in range(total)).encode("utf-8")
    ex = extract_file("many.py", src, LANGUAGE_CONFIGS["python"])
    assert ex.parse_ok is True
    assert ex.parse_error == "extraction capped"
    assert len(ex.functions) == MAX_FUNCTIONS_PER_FILE


def test_ten_thousand_functions_file_indexes_without_crash(tmp_path: Path) -> None:
    repo = tmp_path / "tenk"
    repo.mkdir()
    src = "".join(f"def f{i}(): pass\n" for i in range(10_500))
    (repo / "big.py").write_text(src, encoding="utf-8")
    db = tmp_path / "tenk.db"
    stats = index_repo(repo, db_path=db, mine_cochange=False)
    assert stats.files_total == 1
    assert stats.functions == 10_500


def test_unreadable_file_skipped_without_crash(tmp_path: Path, monkeypatch) -> None:
    repo = tmp_path / "perm"
    repo.mkdir()
    good = repo / "good.py"
    bad = repo / "secret.py"
    good.write_text("def ok():\n    return 1\n", encoding="utf-8")
    bad.write_text("def nope():\n    return 2\n", encoding="utf-8")

    from indexer import inventory
    read = inventory.read_bytes

    def guarded_read(root, rel):
        if rel == "secret.py":
            raise PermissionError("permission denied")
        return read(root, rel)

    monkeypatch.setattr(inventory, "read_bytes", guarded_read)
    stats = index_repo(repo, db_path=tmp_path / "p.db", mine_cochange=False)
    assert stats.files_total == 1
    assert stats.files_skipped >= 1


def test_repo_with_no_supported_languages(tmp_path: Path) -> None:
    repo = tmp_path / "textonly"
    repo.mkdir()
    (repo / "notes.txt").write_text("hello\nworld\n", encoding="utf-8")
    (repo / "data.xyz").write_text("1,2,3\n", encoding="utf-8")
    stats = index_repo(repo, db_path=tmp_path / "t.db", mine_cochange=False)
    assert stats.files_total == 2
    assert stats.files_by_language == {"text": 2}
    assert stats.files_by_tier == {"file": 2}
    assert stats.functions == 0


def test_shallow_clone_and_leftover_wal_and_bad_db_path(tmp_path: Path) -> None:
    origin = tmp_path / "origin"
    origin.mkdir()
    env = git_env()
    subprocess.run(["git", "init", "-q"], cwd=origin, env=env, check=True)
    for i in range(3):
        (origin / "a.py").write_text(f"def a():\n    return {i}\n", encoding="utf-8")
        (origin / "b.py").write_text(f"def b():\n    return {i}\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=origin, env=env, check=True)
        subprocess.run(["git", "commit", "-q", "-m", f"c{i}"], cwd=origin, env=env, check=True)

    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth=1", f"file://{origin}", str(shallow)],
        env=env,
        check=True,
    )
    db = tmp_path / "wal.db"
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("CREATE TABLE IF NOT EXISTS stub (id INTEGER)")
    conn.commit()
    conn.close()
    Path(f"{db}-wal").write_bytes(b"")

    stats = index_repo(shallow, db_path=db, mine_cochange=True)
    assert stats.files_total == 2
    assert stats.cochange_edges == 0

    bad_db = tmp_path / "db_is_a_dir"
    bad_db.mkdir()
    assert not issubclass(StageError, IndexError)
    with pytest.raises(StageError):
        index_repo(shallow, db_path=bad_db, mine_cochange=False)
