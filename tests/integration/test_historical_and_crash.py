"""Failure-injection crash tests, concurrent readers, and 20-commit historical replay."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ontograph.api import audit_snapshot
from ontograph.config import IndexPolicy
from ontograph.index.incremental import canonical_dump
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.snapshots import pin_snapshot


@pytest.mark.parametrize(
    "fault_point",
    [
        "before_source_blobs",
        "before_parse",
        "before_resolve",
        "before_db_transaction",
        "before_graph_compile",
        "after_graph_publish_before_sql_commit",
        "after_sql_commit",
    ],
)
def test_failure_injection_preserves_last_good_snapshot_and_recovers(
    tmp_path: Path, fault_point: str
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("def step():\n    return 'good_v1'\n", encoding="utf-8")
    cdir = tmp_path / "cache"
    opts = SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False))

    rep1 = sync_workspace(repo, opts)
    assert rep1.generation == 1

    (repo / "a.py").write_text("def step():\n    return 'v2'\n", encoding="utf-8")

    def inject(pt: str) -> None:
        if pt == fault_point:
            raise OSError(f"injected fault at {pt}")

    with pytest.raises(OSError, match="injected fault"):
        sync_workspace(repo, opts, _fault_hook=inject)

    expected_gen = 2 if fault_point == "after_sql_commit" else 1
    expected_bytes = b"v2" if fault_point == "after_sql_commit" else b"good_v1"

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        assert snap.generation == expected_gen
        assert expected_bytes in snap.read_source("a.py").content_bytes
        assert audit_snapshot(snap, verify_sources=True)["valid"] is True

    # Subsequent clean sync always converges cleanly to v2
    sync_workspace(repo, opts)
    with pin_snapshot(repo, cache_dir=cdir) as snap_after:
        assert b"v2" in snap_after.read_source("a.py").content_bytes
        assert audit_snapshot(snap_after, verify_sources=True, reparse=True)["valid"] is True


def test_corrupt_ogcsr_triggers_rollback_to_prior_generation(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    cdir = tmp_path / "cache"
    opts = SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False))
    sync_workspace(repo, opts)

    # Keep a lease open on gen 1 so gen 1 remains preserved on disk while gen 2 publishes
    with pin_snapshot(repo, cache_dir=cdir):
        (repo / "a.py").write_text("def f():\n    return 2\n", encoding="utf-8")
        sync_workspace(repo, opts)

    # Corrupt active gen 2 binary file while gen 1 is still intact
    (cdir / "graph_gen_2" / "indptr.u64").write_bytes(b"corrupt")
    (repo / "a.py").write_text("def f():\n    return 3\n", encoding="utf-8")
    rep3 = sync_workspace(repo, opts)
    assert rep3.generation == 3
    assert any("rolled_back_corrupt_gen:2->gen:1" in a for a in rep3.orphan_recovery_actions)
    with pin_snapshot(repo, cache_dir=cdir) as snap3:
        assert b"3" in snap3.read_source("a.py").content_bytes
        assert audit_snapshot(snap3, verify_sources=True)["valid"] is True


def test_historical_20_commit_worktree_replay_equals_fresh(tmp_path: Path) -> None:
    repo = tmp_path / "git_hist"
    repo.mkdir()
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    subprocess.run(["git", "init", "-q"], cwd=repo, env=env, check=True)

    commits: list[str] = []
    for i in range(22):
        (repo / "src").mkdir(exist_ok=True)
        (repo / "src" / f"m{i % 5}.py").write_text(
            f"def fn_{i % 5}(x):\n    return x + {i}\n",
            encoding="utf-8",
        )
        if i % 3 == 0:
            (repo / "src" / "main.py").write_text(
                f"from .m{i % 5} import fn_{i % 5}\n"
                f"def entry():\n    return fn_{i % 5}({i})\n",
                encoding="utf-8",
            )
        if i == 10 and (repo / "src" / "m4.py").exists():
            (repo / "src" / "m4.py").unlink()
        subprocess.run(["git", "add", "-A"], cwd=repo, env=env, check=True)
        subprocess.run(["git", "commit", "-q", "-m", f"c{i}"], cwd=repo, env=env, check=True)
        sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=repo, env=env, text=True
        ).strip()
        commits.append(sha)

    worktree = tmp_path / "isolated_wt"
    subprocess.run(
        ["git", "worktree", "add", "--detach", str(worktree), commits[0]],
        cwd=repo,
        env=env,
        check=True,
    )
    inc_cache = tmp_path / "inc_cache"
    pol = IndexPolicy(cochange_enabled=False)

    try:
        for idx, sha in enumerate(commits):
            subprocess.run(
                ["git", "checkout", "-q", sha], cwd=worktree, env=env, check=True
            )
            sync_workspace(worktree, SyncOptions(cache_dir=inc_cache, policy=pol))
            if idx in (0, 5, 10, 15, len(commits) - 1):
                fresh_cache = tmp_path / f"fresh_{idx}"
                sync_workspace(
                    worktree,
                    SyncOptions(cache_dir=fresh_cache, policy=pol, force=True),
                )
                with (
                    pin_snapshot(worktree, cache_dir=inc_cache) as s_i,
                    pin_snapshot(worktree, cache_dir=fresh_cache) as s_f,
                ):
                    assert canonical_dump(s_i.conn, s_i.graph) == canonical_dump(
                        s_f.conn, s_f.graph
                    )
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(worktree)],
            cwd=repo,
            env=env,
            check=False,
        )
