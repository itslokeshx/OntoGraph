"""Security boundary tests for WorkspaceJail and hostile filesystem entries."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from ontograph.errors import WorkspaceSecurityError
from ontograph.index.inventory import EntryKind, InventoryStatus, discover_inventory
from ontograph.workspace import WorkspaceJail, normalize_relative_path


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "../secret.txt",
        "a/../../secret.txt",
        "/etc/passwd",
        "a\\b.py",
        "a\x00b.py",
        "C:foo.py",
        "./a.py",
    ],
)
def test_normalize_relative_path_rejects_traversal_and_unsafe_paths(bad_path: str) -> None:
    with pytest.raises(WorkspaceSecurityError):
        normalize_relative_path(bad_path)


def test_workspace_jail_blocks_symlink_escapes(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("TOP_SECRET", encoding="utf-8")

    (ws / "good.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "escape.py").symlink_to(outside)
    (ws / "broken.py").symlink_to(ws / "missing.py")

    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "leak.py").write_text("SECRET = 1\n", encoding="utf-8")
    (ws / "dir_link").symlink_to(outside_dir)

    jail = WorkspaceJail(ws)
    with pytest.raises(WorkspaceSecurityError):
        jail.resolve_inside("escape.py")
    with pytest.raises(WorkspaceSecurityError):
        jail.resolve_inside(outside)
    with pytest.raises(WorkspaceSecurityError):
        jail.safe_open_read("escape.py", max_bytes=1024)

    res = discover_inventory(ws)
    by_path = {e.path: e for e in res.entries}
    assert by_path["good.py"].status == InventoryStatus.INDEXED
    assert by_path["escape.py"].status == InventoryStatus.EXCLUDED
    assert by_path["escape.py"].reason == "symlink_outside_workspace"
    assert by_path["broken.py"].reason == "broken_symlink"
    assert by_path["dir_link"].entry_kind == EntryKind.SYMLINK
    assert "dir_link/leak.py" not in by_path


def test_inventory_handles_fifo_and_self_cache_exclusion(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "app.py").write_text("print('ok')\n", encoding="utf-8")
    os.mkfifo(ws / "pipe_fifo")
    local_cache = ws / "custom_cache"
    local_cache.mkdir()
    (local_cache / "db.sqlite").write_text("cache", encoding="utf-8")

    res = discover_inventory(ws, cache_dir=local_cache)
    by_path = {e.path: e for e in res.entries}
    assert by_path["app.py"].status == InventoryStatus.INDEXED
    assert by_path["pipe_fifo"].entry_kind == EntryKind.SPECIAL
    assert by_path["pipe_fifo"].reason == "special_file"
    assert by_path["custom_cache"].entry_kind == EntryKind.PRUNED_DIR
    assert by_path["custom_cache"].reason == "ontograph_cache_dir"
