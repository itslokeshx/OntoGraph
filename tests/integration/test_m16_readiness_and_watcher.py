"""M16 integration tests: staged readiness contract, race rejection, and two-process watcher."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ontograph.api import get_index_status, search_lexical
from ontograph.config import IndexPolicy
from ontograph.errors import StorageLockError
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.index.watcher import WatchEvent, WorkspaceWatcher
from ontograph.snapshots import pin_snapshot


def _subprocess_search(repo: Path, cache_dir: Path, query: str) -> dict[str, object]:
    script = (
        "import json, pathlib, sys\n"
        "from ontograph.api import get_index_status, search_lexical\n"
        "from ontograph.snapshots import pin_snapshot\n"
        "repo, cdir, q = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]\n"
        "st = get_index_status(repo, cache_dir=cdir)\n"
        "with pin_snapshot(repo, cache_dir=cdir) as snap:\n"
        "    hits = [h.path for h in search_lexical(snap, q, limit=10)]\n"
        "    print(json.dumps({\n"
        "        'generation': snap.generation,\n"
        "        'lexical_ready': snap.lexical_ready,\n"
        "        'structural_ready': snap.structural_ready,\n"
        "        'freshness': snap.freshness,\n"
        "        'status_skipped': st['skipped_stages'],\n"
        "        'status_degraded': st['degraded_reasons'],\n"
        "        'hits': hits,\n"
        "        'graph_nodes': snap.graph.node_count,\n"
        "    }))\n"
    )
    out = subprocess.check_output(
        [sys.executable, "-c", script, str(repo), str(cache_dir), query],
        text=True,
    )
    result: dict[str, object] = json.loads(out)
    return result


def test_m16_staged_lexical_first_and_barrier_contract(tmp_path: Path) -> None:
    """Prove discovery pending, cross-process lexical-first search, and structural upgrade."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "checkout.py").write_text(
        "def process_checkout(cart_id):\n    return f'checkout_failure_{cart_id}'\n",
        encoding="utf-8",
    )
    (repo / "caller.py").write_text(
        "from checkout import process_checkout\n\ndef run():\n    return process_checkout(7)\n",
        encoding="utf-8",
    )
    cdir = tmp_path / "cache"
    pol = IndexPolicy(cochange_enabled=False)

    observed_during_discovery: dict[str, object] = {}
    observed_after_lexical: dict[str, object] = {}

    def _barrier(stage: str) -> None:
        if stage == "during_discovery":
            observed_during_discovery.update(get_index_status(repo, cache_dir=cdir))
        elif stage == "after_lexical_before_enrichment":
            observed_after_lexical.update(_subprocess_search(repo, cdir, "checkout_failure"))

    report = sync_workspace(
        repo,
        SyncOptions(cache_dir=cdir, policy=pol, staged_publication=True),
        _stage_barrier=_barrier,
    )

    assert observed_during_discovery["ready"] is False
    assert observed_during_discovery["inventory_complete"] is False
    assert observed_during_discovery["freshness"] == "pending"
    assert "initial_discovery_in_progress" in str(observed_during_discovery["degraded_reasons"])

    assert observed_after_lexical["generation"] == 1
    assert observed_after_lexical["lexical_ready"] is True
    assert observed_after_lexical["structural_ready"] is False
    assert observed_after_lexical["status_skipped"] == ["extract", "resolve"]
    assert "structural_enrichment_pending" in str(observed_after_lexical["status_degraded"])
    hits_lex = observed_after_lexical["hits"]
    assert isinstance(hits_lex, list) and hits_lex[0] == "checkout.py"

    assert report.generation == 2
    assert report.lexical_ready is True
    assert report.structural_ready is True
    assert report.stale_rejected is False
    assert "time_to_first_search_ms" in report.stage_timings_ms

    st_final = get_index_status(repo, cache_dir=cdir)
    assert st_final["ready"] is True
    assert st_final["parent_generation"] == 1
    assert st_final["lexical_ready"] is True
    assert st_final["structural_ready"] is True
    assert st_final["freshness"] == "verified"
    assert st_final["source_scope"] == "saved_files"
    assert st_final["degraded_reasons"] == []
    assert st_final["skipped_stages"] == []

    # Verify live-byte drift guard on saved edit conflicting with pinned coordinates
    target = repo / "checkout.py"
    target.write_text(
        "def process_checkout(cart_id):\n    return f'updated_live_{cart_id}'\n",
        encoding="utf-8",
    )
    st_live = get_index_status(repo, cache_dir=cdir, check_live=True)
    assert st_live["freshness"] == "stale"
    assert st_live["dirty_count"] >= 1
    with pin_snapshot(repo, cache_dir=cdir) as snap:
        sl = snap.read_source("checkout.py", verify_live=True)
        assert sl.stale is True
        assert sl.stale_reason == "live_file_changed_since_snapshot"
        assert sl.text is not None and "checkout_failure" in sl.text


def test_m16_enrichment_race_rejection_and_failure_fallback(tmp_path: Path) -> None:
    """Ensure stale enrichment cannot overwrite newer gen, and failure keeps lexical gen live."""
    repo_race = tmp_path / "race_repo"
    repo_race.mkdir()
    (repo_race / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    c_race = tmp_path / "c_race"
    pol = IndexPolicy(cochange_enabled=False)

    def _race_barrier(stage: str) -> None:
        if stage == "after_lexical_before_enrichment":
            (repo_race / "a.py").write_text("def alpha():\n    return 999\n", encoding="utf-8")
            sync_workspace(repo_race, SyncOptions(cache_dir=c_race, policy=pol))

    rep_race = sync_workspace(
        repo_race,
        SyncOptions(cache_dir=c_race, policy=pol, staged_publication=True),
        _stage_barrier=_race_barrier,
    )
    assert rep_race.stale_rejected is True
    assert "stale_enrichment_superseded" in rep_race.degraded_reasons
    with pin_snapshot(repo_race, cache_dir=c_race) as snap:
        assert snap.generation == 2
        assert b"999" in snap.read_source("a.py").content_bytes

    # Failure fallback: enrichment raises -> gen 1 lexical snapshot stays live and usable
    repo_fail = tmp_path / "fail_repo"
    repo_fail.mkdir()
    (repo_fail / "b.py").write_text("def beta_tok():\n    return 'keep_me'\n", encoding="utf-8")
    c_fail = tmp_path / "c_fail"

    def _fail_hook(point: str) -> None:
        if point == "before_parse":
            raise RuntimeError("injected_enrichment_boom")

    with pytest.raises(RuntimeError, match="injected_enrichment_boom"):
        sync_workspace(
            repo_fail,
            SyncOptions(cache_dir=c_fail, policy=pol, staged_publication=True),
            _fault_hook=_fail_hook,
        )

    st_deg = get_index_status(repo_fail, cache_dir=c_fail)
    assert st_deg["ready"] is True
    assert st_deg["generation"] == 1
    assert st_deg["lexical_ready"] is True
    assert st_deg["structural_ready"] is False
    assert any("enrichment_failed:RuntimeError" in r for r in st_deg["degraded_reasons"])
    with pin_snapshot(repo_fail, cache_dir=c_fail) as snap_deg:
        assert [h.path for h in search_lexical(snap_deg, "keep_me")] == ["b.py"]

    # Retry succeeds and clears degraded state into gen 2
    rep_ok = sync_workspace(repo_fail, SyncOptions(cache_dir=c_fail, policy=pol))
    assert rep_ok.generation == 2
    st_ok = get_index_status(repo_fail, cache_dir=c_fail)
    assert st_ok["structural_ready"] is True
    assert st_ok["degraded_reasons"] == []


def test_m16_equal_size_restored_mtime_and_watcher_lock(tmp_path: Path) -> None:
    """Verify verify_hashes catches same-size/mtime edits and duplicate watcher lock fails."""
    repo = tmp_path / "repo"
    repo.mkdir()
    f = repo / "mod.py"
    f.write_text("def f():\n    return 111111\n", encoding="utf-8")
    cdir = tmp_path / "cache"
    pol = IndexPolicy(cochange_enabled=False)
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    st_orig = os.lstat(f)

    # Same byte length, restored mtime_ns
    f.write_text("def f():\n    return 222222\n", encoding="utf-8")
    os.utime(f, ns=(st_orig.st_atime_ns, st_orig.st_mtime_ns))

    r_fast = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol, verify_hashes=False))
    assert r_fast.noop is True

    r_ver = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol, verify_hashes=True))
    assert r_ver.noop is False
    with pin_snapshot(repo, cache_dir=cdir) as snap:
        assert search_lexical(snap, "111111") == []
        assert [h.path for h in search_lexical(snap, "222222")] == ["mod.py"]

    # Single-watcher-per-workspace lock prevents duplicate watchers
    w1 = WorkspaceWatcher(repo, policy=pol, cache_dir=cdir)
    w2 = WorkspaceWatcher(repo, policy=pol, cache_dir=cdir)
    w1.acquire_lock()
    try:
        with pytest.raises(StorageLockError):
            w2.acquire_lock()
    finally:
        w1.release_lock()
    w2.acquire_lock()
    w2.release_lock()

    # Debounce max_wait_ms ceiling prevents starvation under continuous bursts
    w3 = WorkspaceWatcher(repo, policy=pol, cache_dir=cdir, debounce_ms=5000.0, max_wait_ms=100.0)
    w3.inject_events([WatchEvent("modify", "mod.py", event_ts_ms=1000.0)])
    assert w3.should_flush(now_ms=1050.0) is False
    assert w3.should_flush(now_ms=1150.0) is True
    # Excluded cache path ignored
    assert w3.inject_events([WatchEvent("modify", ".git/index", event_ts_ms=1050.0)]) == 0


def test_m16_two_process_editor_replay_and_overflow(tmp_path: Path) -> None:
    """Replay atomic save, double edit, dir rename, delete, drop, overflow & partial file."""
    repo = tmp_path / "editor_repo"
    repo.mkdir()
    (repo / "src").mkdir()
    (repo / "src" / "export_mod.py").write_text(
        "def old_sym():\n    return 'genA_marker'\n",
        encoding="utf-8",
    )
    (repo / "src" / "consumer.py").write_text(
        "from src.export_mod import old_sym\n\ndef main():\n    return old_sym()\n",
        encoding="utf-8",
    )
    cdir = tmp_path / "cache"
    pol = IndexPolicy(cochange_enabled=False)
    r_a = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    assert r_a.generation == 1

    # Hold a pinned reader subprocess open at generation A while editor mutates workspace
    reader_script = (
        "import json, pathlib, sys\n"
        "from ontograph.api import search_lexical\n"
        "from ontograph.snapshots import pin_snapshot\n"
        "repo, cdir = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])\n"
        "with pin_snapshot(repo, cache_dir=cdir) as snap:\n"
        "    print(json.dumps({'pinned_gen': snap.generation}), flush=True)\n"
        "    sys.stdin.readline()\n"
        "    hits_old = [h.path for h in search_lexical(snap, 'genA_marker')]\n"
        "    hits_new = [h.path for h in search_lexical(snap, 'final_burst_tok')]\n"
        "    src_txt = snap.read_source('src/export_mod.py').text\n"
        "    print(json.dumps({'hits_old': hits_old, 'hits_new': hits_new, 'src': src_txt}), "
        "flush=True)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", reader_script, str(repo), str(cdir)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None and proc.stdin is not None
    hello = json.loads(proc.stdout.readline())
    assert hello["pinned_gen"] == 1

    watcher = WorkspaceWatcher(
        repo, policy=pol, cache_dir=cdir, debounce_ms=20.0, max_wait_ms=100.0
    )
    t_write = time.monotonic() * 1000.0

    # Atomic save via temp replace + double modify + rename dir + delete export + partial file
    tmp_file = repo / "src" / ".export_mod.py.tmp"
    tmp_file.write_text("def old_sym():\n    return 'atomic_v1'\n", encoding="utf-8")
    os.replace(tmp_file, repo / "src" / "export_mod.py")
    (repo / "src" / "export_mod.py").write_text(
        "def old_sym():\n    return 'burst_v2'\n", encoding="utf-8"
    )
    (repo / "src" / "export_mod.py").write_text(
        "def old_sym():\n    return 'final_burst_tok'\n", encoding="utf-8"
    )
    # Out-of-order events + cache event ignored + dropped event + overflow
    watcher.inject_events(
        [
            WatchEvent("modify", "src/export_mod.py", event_ts_ms=t_write + 5, write_ts_ms=t_write),
            WatchEvent("modify", "src/export_mod.py", event_ts_ms=t_write + 1),
            WatchEvent("modify", ".git/objects/aa/bb", event_ts_ms=t_write + 2),
        ]
    )
    watcher.inject_dropped_event()
    st_dirty = get_index_status(repo, cache_dir=cdir)
    assert st_dirty["dirty_count"] >= 1
    assert st_dirty["freshness"] in ("pending", "unknown")

    # Rename directory & delete referenced export & add partial syntax file
    (repo / "src" / "export_mod.py").unlink()
    (repo / "src").rename(repo / "renamed_src")
    (repo / "renamed_src" / "new_live.py").write_text(
        "def live_fn():\n    return 'final_burst_tok'\n", encoding="utf-8"
    )
    (repo / "renamed_src" / "broken.ts").write_text(
        "export function oops( { return ; }\n", encoding="utf-8"
    )
    watcher.inject_overflow()
    rep_final, rec = watcher.flush_pending()
    assert rep_final is not None and rec is not None
    assert rec.overflow_reconciled is True
    assert rec.verify_hashes is True
    assert rec.generation == 2

    # Confirm pinned gen-A reader ONLY ever sees gen 1
    proc.stdin.write("check\n")
    proc.stdin.flush()
    old_obs = json.loads(proc.stdout.readline())
    proc.wait(timeout=5)
    assert old_obs["hits_old"] == ["src/export_mod.py"]
    assert old_obs["hits_new"] == []
    assert "genA_marker" in old_obs["src"]

    # Confirm fresh reader sees exact final disk state & no old paths
    fresh_obs = _subprocess_search(repo, cdir, "final_burst_tok")
    assert fresh_obs["generation"] == 2
    assert fresh_obs["hits"] == ["renamed_src/new_live.py"]
    assert fresh_obs["freshness"] == "verified"

    # Partial file no-op convergence
    rep_noop = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    assert rep_noop.noop is True
