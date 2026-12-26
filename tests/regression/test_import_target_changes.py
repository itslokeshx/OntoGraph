"""Check resolution after changing a dependency without touching its importer."""

import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import pytest

from ontograph.config import IndexPolicy
from ontograph.index.pipeline import SyncOptions, sync_workspace


def _references(cache: Path) -> list[tuple[str, ...]]:
    with closing(sqlite3.connect(cache / "index.db")) as conn:
        return conn.execute(
            "SELECT raw_name,kind,resolution_status,target_key FROM refs "
            "WHERE source_file='svc.js' ORDER BY ref_key"
        ).fetchall()


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("destination", [None, "renamed.js", "nested/util.js"])
def test_import_target_change(tmp_path: Path, packed: bool, destination: str | None) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    dep = repo / "util.js"
    dep.write_text("export function helper(x) {return x + 1;}\n", encoding="utf-8")
    (repo / "svc.js").write_text(
        "import {helper} from './util';\nexport function run(x) {return helper(x);}\n",
        encoding="utf-8",
    )
    for args in [
        ["init"],
        ["add", "."],
        ["-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-m", "initial"],
    ]:
        subprocess.run(
            ["git", "-c", "commit.gpgsign=false", *args], cwd=repo, check=True, capture_output=True
        )
    cache = tmp_path / "incremental"
    fresh = tmp_path / "fresh"
    policy = IndexPolicy(pack_cas_blobs=packed)
    opts = SyncOptions(cache_dir=cache, policy=policy)
    sync_workspace(repo, opts)
    before = _references(cache)
    if destination:
        (repo / destination).parent.mkdir(exist_ok=True)
        dep.rename(repo / destination)
    else:
        dep.unlink()
    sync_workspace(repo, opts)
    sync_workspace(repo, SyncOptions(cache_dir=fresh, policy=policy))
    expected = _references(fresh)
    assert any(row[2] == "IMPORT_BINDING" for row in before)
    assert before != expected
    assert _references(cache) == expected
