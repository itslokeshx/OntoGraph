"""Integration tests: atomic snapshots, leases, crash recovery, incremental sync & co-change."""

from __future__ import annotations

import math
import subprocess
from pathlib import Path

import pytest

from ontograph.config import IndexPolicy
from ontograph.errors import SourceDriftError, StorageLockError
from ontograph.graph.ontology import RelationFamily
from ontograph.graph.traversal import neighbors_for_node
from ontograph.index.git_cochange import mine_git_cochange
from ontograph.index.incremental import canonical_dump
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.snapshots import WriterLock, pin_snapshot


def _git_commit(repo: Path, files: dict[str, str], msg: str) -> str:
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", msg], cwd=repo, env=env, check=True)
    return subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repo, env=env, text=True
    ).strip()


def test_atomic_snapshot_concurrent_reader_lease_and_crash_recovery(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "lib.py").write_text("def greet():\n    return 'v1'\n", encoding="utf-8")
    (repo / "app.py").write_text(
        "from lib import greet\n\ndef run():\n    return greet()\n", encoding="utf-8"
    )
    cdir = tmp_path / "cache"

    rep1 = sync_workspace(
        repo, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False))
    )
    assert rep1.generation == 1
    assert rep1.noop is False

    # Pin snapshot gen 1 and keep it open while updating repo to gen 2
    with pin_snapshot(repo, cache_dir=cdir) as snap1:
        assert snap1.generation == 1
        assert b"v1" in snap1.read_source("lib.py").content_bytes

        # Concurrent non-blocking writer lock rejects overlapping writer
        with (
            WriterLock(cdir, blocking=False),
            pytest.raises(StorageLockError),
            WriterLock(cdir, blocking=False),
        ):
            pass

        # Modify file -> write gen 2 while snap1 is still open
        (repo / "lib.py").write_text("def greet():\n    return 'v2'\n", encoding="utf-8")
        with pytest.raises(SourceDriftError):
            snap1.read_source("lib.py", verify_live=True, fail_on_drift=True)

        rep2 = sync_workspace(
            repo,
            SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)),
        )
        assert rep2.generation == 2
        # Lease preserved graph_gen_1 on disk while snap1 was open
        assert (cdir / "graph_gen_1").is_dir()
        assert (cdir / "graph_gen_2").is_dir()
        # snap1 still reads gen 1 coherently
        assert b"v1" in snap1.read_source("lib.py").content_bytes

    # Crash between graph publication and SQL commit must NOT corrupt active gen 2
    (repo / "lib.py").write_text("def greet():\n    return 'v3'\n", encoding="utf-8")

    def boom(point: str) -> None:
        if point == "after_graph_publish_before_sql_commit":
            raise RuntimeError("simulated power loss")

    with pytest.raises(RuntimeError, match="simulated power loss"):
        sync_workspace(
            repo,
            SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)),
            _fault_hook=boom,
        )

    # Snapshot still pins valid gen 2 (not orphaned gen 3)
    with pin_snapshot(repo, cache_dir=cdir) as snap2:
        assert snap2.generation == 2
        assert b"v2" in snap2.read_source("lib.py").content_bytes

    # Next clean sync recovers orphan graph_gen_3 and publishes gen 3 cleanly
    rep3 = sync_workspace(
        repo, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False))
    )
    assert rep3.generation == 3
    assert any("removed_temp" in a or "gc_old_graph" in a for a in rep3.orphan_recovery_actions)

    # No-op reindex skips reparsing and keeps generation 3
    rep_noop = sync_workspace(
        repo, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False))
    )
    assert rep_noop.noop is True
    assert rep_noop.generation == 3
    assert rep_noop.parsed_this_run == 0
    assert rep_noop.symbols_count == rep3.symbols_count

    # Partial-parse syntax error file still converges to true no-op on subsequent sync
    (repo / "broken.ts").write_text("export function broken( { ;;", encoding="utf-8")
    rep4 = sync_workspace(
        repo, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False))
    )
    assert rep4.partial_files == 1
    rep4_noop = sync_workspace(
        repo, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False))
    )
    assert rep4_noop.noop is True
    assert rep4_noop.generation == rep4.generation


def test_incremental_equals_fresh_across_mutations(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "tsconfig.json").write_text(
        '{"compilerOptions":{"baseUrl":".","paths":{"@m":["src/v1.ts"]}}}',
        encoding="utf-8",
    )
    (repo / "src").mkdir()
    (repo / "src" / "v1.ts").write_text("export function calc(x: number) { return x + 1; }\n")
    (repo / "src" / "v2.ts").write_text("export function calc(x: number) { return x + 2; }\n")
    (repo / "src" / "app.ts").write_text(
        "import { calc } from '@m';\nexport function run() { return calc(5); }\n"
    )

    inc_cache = tmp_path / "inc_cache"
    opts = SyncOptions(cache_dir=inc_cache, policy=IndexPolicy(cochange_enabled=False))
    sync_workspace(repo, opts)

    # Mutation 1: change tsconfig alias without editing app.ts
    (repo / "tsconfig.json").write_text(
        '{"compilerOptions":{"baseUrl":".","paths":{"@m":["src/v2.ts"]}}}'
    )
    sync_workspace(repo, opts)

    # Mutation 2: rename/move + add + delete
    (repo / "src" / "v2.ts").rename(repo / "src" / "v2_moved.ts")
    (repo / "tsconfig.json").write_text(
        '{"compilerOptions":{"baseUrl":".","paths":{"@m":["src/v2_moved.ts"]}}}'
    )
    (repo / "src" / "v1.ts").unlink()
    (repo / "src" / "extra.py").write_text("def py_fn():\n    return 1\n")
    sync_workspace(repo, opts)

    fresh_cache = tmp_path / "fresh_cache"
    sync_workspace(
        repo,
        SyncOptions(cache_dir=fresh_cache, policy=IndexPolicy(cochange_enabled=False)),
    )

    with (
        pin_snapshot(repo, cache_dir=inc_cache) as s_inc,
        pin_snapshot(repo, cache_dir=fresh_cache) as s_fresh,
    ):
        assert canonical_dump(s_inc.conn, s_inc.graph) == canonical_dump(
            s_fresh.conn, s_fresh.graph
        )


def test_git_cochange_strict_base_commit_no_future_leakage(tmp_path: Path) -> None:
    repo = tmp_path / "git_repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)

    _git_commit(repo, {"a.py": "1\n", "b.py": "1\n"}, "c1")
    _git_commit(repo, {"a.py": "2\n", "b.py": "2\n"}, "c2")
    _git_commit(repo, {"a.py": "3\n", "c.py": "1\n"}, "c3")
    bulk = {f"bulk_{i}.py": "x\n" for i in range(8)}
    bulk["a.py"] = "4\n"
    bulk["c.py"] = "2\n"
    _git_commit(repo, bulk, "mechanical refactor")

    base_sha = _git_commit(repo, {"c.py": "3\n", "d.py": "1\n"}, "base commit itself")
    # Future commits after base_commit MUST NOT leak into pre-fix co-change
    _git_commit(repo, {"c.py": "4\n", "d.py": "2\n"}, "future leak 1")
    _git_commit(repo, {"c.py": "5\n", "d.py": "3\n"}, "future leak 2")

    known = {"a.py", "b.py", "c.py", "d.py"} | {f"bulk_{i}.py" for i in range(8)}
    analysis = mine_git_cochange(
        repo,
        known,
        base_commit=base_sha,
        max_files_per_commit=4,
        min_cooccurrence=2,
        top_partners=10,
    )
    pairs = {(e.src_key, e.dst_key): e.confidence for e in analysis.edges}
    assert ("file:c.py", "file:d.py") not in pairs
    assert ("file:a.py", "file:c.py") not in pairs
    assert pairs[("file:a.py", "file:b.py")] == pytest.approx(2 / math.sqrt(3 * 2))

    # Full pipeline integration with base_commit writes symmetric CO_CHANGE into OGCSR
    cdir = tmp_path / "cache"
    sync_workspace(
        repo,
        SyncOptions(
            cache_dir=cdir,
            base_commit=base_sha,
            policy=IndexPolicy(
                cochange_enabled=True,
                cochange_max_files_per_commit=4,
                cochange_min_cooccurrence=2,
            ),
        ),
    )
    with pin_snapshot(repo, cache_dir=cdir) as snap:
        fa = snap.resolve_node_id("file:a.py")
        fb = snap.resolve_node_id("file:b.py")
        assert fa is not None and fb is not None
        nbrs_a = neighbors_for_node(
            snap.graph, fa, direction="out", relations={RelationFamily.CO_CHANGE}
        )
        nbrs_b = neighbors_for_node(
            snap.graph, fb, direction="out", relations={RelationFamily.CO_CHANGE}
        )
        assert [n.dst_db_id for n in nbrs_a] == [fb]
        assert [n.dst_db_id for n in nbrs_b] == [fa]
