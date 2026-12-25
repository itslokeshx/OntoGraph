"""M17 integration tests: CAS packing, quotas, disk-full guard, and 12-row crash/SIGKILL matrix."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from ontograph.api import get_index_status, search_lexical
from ontograph.config import IndexPolicy
from ontograph.errors import (
    SnapshotCorruptError,
    SnapshotNotFoundError,
    StorageLockError,
    StorageSpaceError,
)
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.snapshots import has_active_leases, pin_snapshot, recover_and_cleanup_orphans
from ontograph.storage.database import open_database
from ontograph.storage.fts import search_fts
from ontograph.storage.quotas import enforce_cache_quotas, purge_workspace_cache


def test_m17_packed_cas_roundtrip_and_corruption_containment(tmp_path: Path) -> None:
    """Packed CAS recovers identically and isolates corruption to the damaged entry."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for i in range(3):
        (repo / f"f{i}.py").write_text(
            f"def fn_{i}():\n    return 'payload_{i}'\n", encoding="utf-8"
        )
    cdir = tmp_path / "cache"
    pol = IndexPolicy(cochange_enabled=False, pack_cas_blobs=True)
    rep = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    assert rep.generation == 1
    assert (cdir / "cas" / "packs" / "pack_0001.bin").is_file()
    assert list((cdir / "cas").rglob("*.zlib")) == []

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        shas = {
            str(r[0]): str(r[1])
            for r in snap.conn.execute("SELECT path, sha256 FROM files").fetchall()
        }
        for i in range(3):
            sl = snap.read_source(f"f{i}.py")
            assert f"payload_{i}".encode() in sl.content_bytes

        # Corrupt strictly the last byte of f1.py's packed record
        row1 = snap.conn.execute(
            "SELECT offset, compressed_len FROM cas_pack_entries WHERE sha256 = ?",
            (shas["f1.py"],),
        ).fetchone()
        off1, len1 = int(row1[0]), int(row1[1])
        ppath = cdir / "cas" / "packs" / "pack_0001.bin"
        buf = bytearray(ppath.read_bytes())
        buf[off1 + len1 - 1] ^= 0xFF
        ppath.write_bytes(bytes(buf))

        # f1.py must fail checksum/decompress, while f0.py and f2.py stay byte-exact!
        with pytest.raises(SnapshotCorruptError):
            snap.read_source("f1.py")
        assert b"payload_0" in snap.read_source("f0.py").content_bytes
        assert b"payload_2" in snap.read_source("f2.py").content_bytes


def test_m17_quotas_disk_full_and_purge_lease_safety(tmp_path: Path) -> None:
    """Enforce disk-full guard, cache quota warnings, and lease-protected eviction/purge."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    cdir = tmp_path / "cache"
    pol = IndexPolicy(cochange_enabled=False, max_retained_generations=1)
    r1 = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    assert r1.generation == 1

    # Simulated disk-full preserves gen 1 and records degraded reason
    (repo / "a.py").write_text("def a():\n    return 2\n", encoding="utf-8")
    with pytest.raises(StorageSpaceError):
        sync_workspace(
            repo,
            SyncOptions(cache_dir=cdir, policy=pol),
            _disk_free_fn=lambda _p: 1024,
        )
    st = get_index_status(repo, cache_dir=cdir)
    assert st["ready"] is True and st["generation"] == 1
    assert "insufficient_disk_space" in st["degraded_reasons"]

    # Hold active lease on gen 1 while updating to gen 2; purge/quota must protect gen 1
    with pin_snapshot(repo, cache_dir=cdir) as snap1:
        r2 = sync_workspace(
            repo,
            SyncOptions(
                cache_dir=cdir,
                policy=IndexPolicy(
                    cochange_enabled=False, max_cache_bytes=100, max_retained_generations=1
                ),
            ),
        )
        assert r2.generation == 2
        assert (cdir / "graph_gen_1").is_dir()
        assert (cdir / "graph_gen_2").is_dir()
        assert b"1" in snap1.read_source("a.py").content_bytes
        st2 = get_index_status(repo, cache_dir=cdir)
        assert "cache_over_quota_active_data_protected" in st2["degraded_reasons"]

        # Purge refused while lease held
        purge_blk = purge_workspace_cache(cdir, dry_run=False)
        assert purge_blk["purged"] is False
        assert purge_blk["blocked_by_active_leases"]

    # Dry-run after lease release flags gen 1 for eviction, actual run cleans it
    conn = open_database(cdir / "index.db")
    try:
        dry = enforce_cache_quotas(cdir, conn, pol, dry_run=True)
        assert any(c.get("gen") == 1 for c in dry["evict_candidates"])
        assert (cdir / "graph_gen_1").is_dir()
        real = enforce_cache_quotas(cdir, conn, pol, dry_run=False)
        assert "evict_gen:1" in real["evicted_actions"]
        assert not (cdir / "graph_gen_1").is_dir()
    finally:
        conn.close()

    # Final purge removes cache cleanly
    p_ok = purge_workspace_cache(cdir, dry_run=False)
    assert p_ok["purged"] is True
    assert not cdir.exists()


def _run_sigkill_writer(repo: Path, cdir: Path, kill_point: str) -> int:
    script = (
        "import os, pathlib, signal, sys\n"
        "from ontograph.config import IndexPolicy\n"
        "from ontograph.index.pipeline import SyncOptions, sync_workspace\n"
        "repo, cdir, pt = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]\n"
        "def _hook(stage):\n"
        "    if stage == pt:\n"
        "        os.kill(os.getpid(), signal.SIGKILL)\n"
        "sync_workspace(repo, SyncOptions(cache_dir=cdir, "
        "policy=IndexPolicy(cochange_enabled=False)), _fault_hook=_hook)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", script, str(repo), str(cdir), kill_point])
    return proc.wait(timeout=10)


def test_m17_failure_injection_matrix_sigkill_and_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cover M17.2 failure matrix including real SIGKILL, stale leases, and workspace isolation."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "m.py").write_text("def func():\n    return 'ver_one'\n", encoding="utf-8")
    cdir = tmp_path / "cache"
    pol = IndexPolicy(cochange_enabled=False)

    # Initial clean gen 1
    assert sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol)).generation == 1

    # Row 1: CAS staging interrupted -> uncommitted blob not referenced by gen 1
    (repo / "m.py").write_text("def func():\n    return 'ver_two'\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="cas_boom"):
        sync_workspace(
            repo,
            SyncOptions(cache_dir=cdir, policy=pol),
            _fault_hook=lambda s: (_ for _ in ()).throw(RuntimeError("cas_boom"))
            if s == "before_source_blobs"
            else None,
        )
    with pin_snapshot(repo, cache_dir=cdir) as s1:
        assert s1.generation == 1 and b"ver_one" in s1.read_source("m.py").content_bytes

    # Row 2: Failure between SQL updates and FTS / graph compile -> full rollback
    with pytest.raises(RuntimeError, match="sql_boom"):
        sync_workspace(
            repo,
            SyncOptions(cache_dir=cdir, policy=pol),
            _fault_hook=lambda s: (_ for _ in ()).throw(RuntimeError("sql_boom"))
            if s == "before_graph_compile"
            else None,
        )
    with pin_snapshot(repo, cache_dir=cdir) as s2:
        assert s2.generation == 1
        assert search_lexical(s2, "ver_two") == []
        assert [h.path for h in search_lexical(s2, "ver_one")] == ["m.py"]

    # Row 3 & 4: Hard SIGKILL writer AFTER graph publish BEFORE SQL commit -> parent stays current
    rc_before = _run_sigkill_writer(repo, cdir, "after_graph_publish_before_sql_commit")
    assert rc_before == -signal.SIGKILL
    with pin_snapshot(repo, cache_dir=cdir) as s_after_kill1:
        assert s_after_kill1.generation == 1
        assert b"ver_one" in s_after_kill1.read_source("m.py").content_bytes
    # Reopen & cleanup reclaims unreachable staged graph_gen_2
    conn_rec = open_database(cdir / "index.db")
    try:
        actions = recover_and_cleanup_orphans(cdir, conn_rec)
        assert any("gc_old_graph:graph_gen_2" in a for a in actions)
    finally:
        conn_rec.close()

    # Row 5: Hard SIGKILL writer RIGHT AFTER SQL commit -> restart sees valid child gen 2!
    rc_after = _run_sigkill_writer(repo, cdir, "after_sql_commit")
    assert rc_after == -signal.SIGKILL
    with pin_snapshot(repo, cache_dir=cdir) as s_after_kill2:
        assert s_after_kill2.generation == 2
        assert b"ver_two" in s_after_kill2.read_source("m.py").content_bytes

    # Row 6 & 7: Reader killed with SIGKILL while holding lease -> flock detects dead lease safely
    rdr_script = (
        "import pathlib, sys, time\n"
        "from ontograph.snapshots import pin_snapshot\n"
        "with pin_snapshot(pathlib.Path(sys.argv[1]), cache_dir=pathlib.Path(sys.argv[2])) as s:\n"
        "    print(s.generation, flush=True)\n"
        "    time.sleep(30)\n"
    )
    rproc = subprocess.Popen(
        [sys.executable, "-c", rdr_script, str(repo), str(cdir)],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert rproc.stdout is not None
    assert int(rproc.stdout.readline().strip()) == 2
    assert has_active_leases(cdir, 2) is True
    os.kill(rproc.pid, signal.SIGKILL)
    rproc.wait(timeout=5)
    assert has_active_leases(cdir, 2) is False

    # Row 8: Corrupt OGCSR payload -> pin_snapshot fails, SQLite FTS remains independently healthy
    import json as _json

    gdir2 = cdir / "graph_gen_2"
    mf2 = _json.loads((gdir2 / "manifest.json").read_text(encoding="utf-8"))
    indptr = (
        (gdir2 / mf2["payload_dir"] / "indptr.u64").resolve()
        if mf2.get("payload_dir")
        else gdir2 / "indptr.u64"
    )
    orig_indptr = indptr.read_bytes()
    indptr.chmod(0o600)
    indptr.write_bytes(b"\x00" * 4)
    try:
        with pytest.raises((SnapshotCorruptError, Exception)):
            pin_snapshot(repo, cache_dir=cdir)
        ro_conn = open_database(cdir / "index.db", readonly=True)
        try:
            assert [h.path for h in search_fts(ro_conn, "ver_two")] == ["m.py"]
        finally:
            ro_conn.close()
    finally:
        indptr.write_bytes(orig_indptr)

    # Row 9: Missing SQLite index.db with orphan graph_gen_2 -> no fake rollback
    orphan_cdir = tmp_path / "orphan_cache"
    (orphan_cdir / "graph_gen_2").mkdir(parents=True)
    with pytest.raises(SnapshotNotFoundError):
        pin_snapshot(repo, cache_dir=orphan_cdir)

    # Row 10: Two writers race -> non-blocking writer raises StorageLockError
    from ontograph.snapshots import WriterLock

    with WriterLock(cdir), pytest.raises(StorageLockError):
        sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol, blocking_lock=False))

    # Row 11: Cross-workspace isolation -> cache of repo A refuses repo B
    repo_b = tmp_path / "repo_b"
    repo_b.mkdir()
    (repo_b / "m.py").write_text("def other():\n    return 0\n", encoding="utf-8")
    with pytest.raises(SnapshotNotFoundError):
        pin_snapshot(repo_b, cache_dir=cdir)
    assert get_index_status(repo_b, cache_dir=cdir)["reason"] == "workspace_not_registered"

    # Row 12: Permission error during CAS write preserves last good gen
    ro_repo = tmp_path / "perm_repo"
    ro_repo.mkdir()
    (ro_repo / "x.py").write_text("def x():\n    return 1\n", encoding="utf-8")
    ro_cache = tmp_path / "perm_cache"
    sync_workspace(ro_repo, SyncOptions(cache_dir=ro_cache, policy=pol))
    (ro_repo / "x.py").write_text("def x():\n    return 2\n", encoding="utf-8")
    from ontograph.storage.source_store import SourceStore

    def _deny(*_args: object, **_kwargs: object) -> object:
        raise PermissionError(13, "simulated read-only cache permission denied")

    monkeypatch.setattr(SourceStore, "put_bytes", _deny)
    monkeypatch.setattr(SourceStore, "put_packed_bytes", _deny)
    monkeypatch.setattr(SourceStore, "put_packed_batch", _deny)
    with pytest.raises(PermissionError):
        sync_workspace(ro_repo, SyncOptions(cache_dir=ro_cache, policy=pol))
    with pin_snapshot(ro_repo, cache_dir=ro_cache) as sp:
        assert sp.generation == 1 and b"1" in sp.read_source("x.py").content_bytes
