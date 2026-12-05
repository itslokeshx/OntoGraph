from __future__ import annotations

from pathlib import Path

from indexer.merkle_sync import compute_merkle, diff, list_repo_files, scan, scan_with_stats
from indexer.models import StoredFile


def test_ignore_rules_binary_and_oversize(tmp_path: Path) -> None:
    (tmp_path / "good.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "lib.js").write_text("var a = 1;\n", encoding="utf-8")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "good.cpython-311.pyc").write_bytes(b"abc")
    (tmp_path / "package-lock.json").write_text("{}", encoding="utf-8")
    (tmp_path / "bundle.min.js").write_text("var x=1;", encoding="utf-8")
    (tmp_path / "app.js.map").write_text("{}", encoding="utf-8")
    (tmp_path / "img.bin").write_bytes(b"\x89PNG\x00\x01\x02")
    (tmp_path / "huge.py").write_bytes(b"a" * (1_048_576 + 10))
    db = tmp_path / "custom.db"
    db.write_text("db", encoding="utf-8")
    Path(f"{db}-wal").write_text("wal", encoding="utf-8")

    files = list_repo_files(tmp_path, db_path=db)
    assert files == ["good.py"]

    outcome = scan_with_stats(tmp_path, {}, db_path=db)
    assert [e.path for e in outcome.entries] == ["good.py"]
    assert outcome.skipped == 2


def test_mtime_size_shortcut_reuses_hash(tmp_path: Path) -> None:
    target = tmp_path / "a.py"
    target.write_text("def f():\n    return 1\n", encoding="utf-8")
    st = target.stat()
    fake_prev = {
        "a.py": StoredFile(
            id=1,
            path="a.py",
            language="python",
            tier="full",
            sha256="sentinel_hash",
            size_bytes=st.st_size,
            mtime_ns=st.st_mtime_ns,
            line_count=2,
            token_estimate=5,
            parse_ok=True,
            parse_error=None,
            indexed_at="2026-01-01T00:00:00Z",
        )
    }
    fast = scan(tmp_path, fake_prev)
    assert fast[0].sha256 == "sentinel_hash"

    forced = scan(tmp_path, fake_prev, force_hash=True)
    assert forced[0].sha256 != "sentinel_hash"


def test_merkle_changes_only_ancestor_path(tmp_path: Path) -> None:
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "c" / "d").mkdir(parents=True)
    (tmp_path / "a" / "b" / "one.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "a" / "b" / "two.py").write_text("x = 2\n", encoding="utf-8")
    (tmp_path / "c" / "d" / "three.py").write_text("x = 3\n", encoding="utf-8")

    m1 = compute_merkle(scan(tmp_path, {}))
    (tmp_path / "a" / "b" / "one.py").write_text("x = 999\n", encoding="utf-8")
    m2 = compute_merkle(scan(tmp_path, {}))

    changed = {k for k in m1 if m1[k] != m2[k]}
    assert changed == {"a/b/one.py", "a/b", "a", ""}


def test_diff_added_modified_deleted_and_order(tmp_path: Path) -> None:
    (tmp_path / "keep.py").write_text("k = 1\n", encoding="utf-8")
    (tmp_path / "mod.py").write_text("m = 1\n", encoding="utf-8")
    (tmp_path / "drop.py").write_text("d = 1\n", encoding="utf-8")

    first = scan(tmp_path, {})
    stored = {
        e.path: StoredFile(
            id=idx + 1,
            path=e.path,
            language=e.language,
            tier=e.tier,
            sha256=e.sha256,
            size_bytes=e.size_bytes,
            mtime_ns=e.mtime_ns,
            line_count=1,
            token_estimate=1,
            parse_ok=True,
            parse_error=None,
            indexed_at="2026-01-01T00:00:00Z",
        )
        for idx, e in enumerate(first)
    }

    (tmp_path / "mod.py").write_text("m = 2222\n", encoding="utf-8")
    (tmp_path / "drop.py").unlink()
    (tmp_path / "add_b.py").write_text("b = 1\n", encoding="utf-8")
    (tmp_path / "add_a.py").write_text("a = 1\n", encoding="utf-8")

    second = scan(tmp_path, stored)
    d = diff(second, stored)
    assert d.added == ["add_a.py", "add_b.py"]
    assert d.modified == ["mod.py"]
    assert d.deleted == ["drop.py"]
    assert d.unchanged_count == 1
