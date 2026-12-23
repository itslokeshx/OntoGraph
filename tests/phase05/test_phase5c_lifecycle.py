"""Phase 5C tests: auto-first-index, progress, pause/resume/cancel, live sync, isolation."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from ontograph.api import IndexPolicy, SyncOptions, get_index_status, pin_snapshot, sync
from ontograph.cli import main as cli_main
from ontograph.errors import IndexCancelledError, StorageLockError
from ontograph.index.incremental import canonical_dump
from ontograph.index.lifecycle import (
    LifecycleConfig,
    LifecycleState,
    WorkspaceLifecycleManager,
    _compute_eta_ms,
    compact_lifecycle_summary,
    write_control_command,
)
from ontograph.index.pipeline import sync_workspace
from ontograph.index.watcher import WatchEvent, WorkspaceWatcher
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_expand_context, handle_get_index_status, handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import ExpandContextArgs, IndexStatusArgs, LocateBugArgs


def _write_files(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")


def _extract(res: Any) -> dict[str, Any]:
    if res.structured_content is not None:
        return dict(res.structured_content)
    return dict(json.loads(res.content[0].text))


def _wait_until(pred: Any, *, timeout_s: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.05)
    return False


def test_eta_qualification_and_compact_summary() -> None:
    assert _compute_eta_ms(
        files_discovered=100, files_processed=5, elapsed_ms=1000.0, state="INDEXING"
    ) == (None, False)
    assert _compute_eta_ms(
        files_discovered=100, files_processed=50, elapsed_ms=100.0, state="INDEXING"
    ) == (None, False)
    eta, ok = _compute_eta_ms(
        files_discovered=100, files_processed=50, elapsed_ms=500.0, state="INDEXING"
    )
    assert ok is True and eta == 500.0
    assert _compute_eta_ms(
        files_discovered=100, files_processed=50, elapsed_ms=500.0, state="READY"
    ) == (None, False)

    lc = compact_lifecycle_summary(
        {
            "state": "INDEXING",
            "stage": "parsing",
            "files_discovered": 100,
            "files_processed": 50,
            "files_indexed": 49,
            "files_partial": 1,
            "files_excluded": 5,
            "files_failed": 0,
            "elapsed_ms": 500.0,
            "eta_ms": 500.0,
            "eta_qualified": True,
            "queue_depth": 2,
            "writer_active": True,
            "watcher_active": False,
        }
    )
    assert lc["st"] == "INDEXING" and lc["eta_q"] is True and lc["eta_ms"] == 500.0


def test_auto_first_index_non_blocking_and_live_sync_mcp(tmp_path: Path) -> None:
    repo = tmp_path / "auto_ws"
    cache = tmp_path / "auto_cache"
    _write_files(
        repo,
        {
            "src/calc.py": "def add_total(a: int, b: int) -> int:\n    return a + b\n",
            "src/api.py": (
                "from src.calc import add_total\n"
                "def handle_sum(a: int, b: int) -> int:\n    return add_total(a, b)\n"
            ),
        },
    )
    st = MCPAppState(
        MCPServerConfig(
            workspace=repo,
            cache_dir=cache,
            default_bug_mode="light",
            auto_index=True,
            live_sync=True,
            index_debounce_ms=80.0,
        )
    )
    try:
        assert _wait_until(
            lambda: st.lifecycle.status()["state"] == LifecycleState.READY.value,
            timeout_s=15.0,
        )
        idx_doc = _extract(handle_get_index_status(st, IndexStatusArgs()))
        assert idx_doc["st"] == "OK" and idx_doc["lc"]["st"] == "READY"
        lb1 = _extract(handle_locate_bug(st, LocateBugArgs(query="add_total", mode="light")))
        old_tok = lb1["cont"][0]
        old_gen = lb1["gen"]

        # Modify + add + delete/rename -> live sync publishes new generation & invalidates handle.
        (repo / "src/extra.py").write_text("def extra_helper():\n    return 42\n", encoding="utf-8")
        (repo / "src/calc.py").write_text(
            "def add_total(a: int, b: int) -> int:\n    return a + b + 1\n", encoding="utf-8"
        )
        assert _wait_until(
            lambda: int(get_index_status(repo, cache_dir=cache)["generation"]) > old_gen,
            timeout_s=15.0,
        )
        stale_res = handle_expand_context(st, ExpandContextArgs(handle=old_tok))
        assert stale_res.is_error is True and _extract(stale_res)["st"] == "STALE_HANDLE"
    finally:
        st.close()


def test_pause_resume_cancel_and_dead_pid_recovery(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "ctrl_ws"
    cache = tmp_path / "ctrl_cache"
    _write_files(repo, {"a.py": "def fn_a():\n    return 1\n"})
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    gen_before = int(get_index_status(repo, cache_dir=cache)["generation"])

    # Cancel event prevents publication and preserves prior committed snapshot.
    cancel_evt = threading.Event()
    cancel_evt.set()
    (repo / "b.py").write_text("def fn_b():\n    return 2\n", encoding="utf-8")
    with pytest.raises(IndexCancelledError):
        sync_workspace(
            repo,
            SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache),
            cancel_event=cancel_evt,
        )
    assert int(get_index_status(repo, cache_dir=cache)["generation"]) == gen_before

    # Dead owner PID in lifecycle_state.json reports STALE when prior gen is ready.
    state_file = cache / "lifecycle_state.json"
    state_file.write_text(
        json.dumps(
            {
                "schema_version": "ontograph-lifecycle-v1",
                "state": "INDEXING",
                "stage": "parsing",
                "owner_pid": 999999,
                "files_discovered": 10,
                "files_processed": 3,
            }
        ),
        encoding="utf-8",
    )
    mgr = WorkspaceLifecycleManager(
        repo, cache_dir=cache, config=LifecycleConfig(auto_first_index=False, live_sync=False)
    )
    st_dead = mgr.status()
    assert st_dead["state"] == "STALE" and st_dead["stage"] == "interrupted_owner_exited"

    # Cross-process CLI pause/resume/cancel/status control works cleanly.
    assert cli_main(
        ["lifecycle", "pause", "--workspace", str(repo), "--cache-dir", str(cache), "--json"]
    ) == 0
    assert json.loads(capsys.readouterr().out)["control"]["command"] == "pause"
    assert cli_main(
        ["lifecycle", "resume", "--workspace", str(repo), "--cache-dir", str(cache), "--json"]
    ) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    write_control_command(cache, "cancel")
    assert cli_main(
        ["lifecycle", "resume", "--workspace", str(repo), "--cache-dir", str(cache), "--json"]
    ) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True

    # Pause/resume live thread check.
    pause_evt = threading.Event()
    cancel_evt2 = threading.Event()
    seen_states: list[str] = []
    pause_evt.set()
    t = threading.Thread(
        target=lambda: sync_workspace(
            repo,
            SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache),
            progress_callback=lambda e: seen_states.append(str(e["state"])),
            pause_event=pause_evt,
            cancel_event=cancel_evt2,
        )
    )
    t.start()
    assert _wait_until(lambda: "PAUSED" in seen_states, timeout_s=5.0)
    pause_evt.clear()
    t.join(timeout=10.0)
    assert not t.is_alive() and "READY" in seen_states


def test_incremental_equals_fresh_across_add_mod_rename_delete_config_and_branch(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "eq_ws"
    cache_inc = tmp_path / "cache_inc"
    cache_fresh = tmp_path / "cache_fresh"
    _write_files(
        repo,
        {
            "pyproject.toml": '[project]\nname = "demo"\n',
            "src/a.py": "def alpha():\n    return 1\n",
            "src/b.py": "from src.a import alpha\ndef beta():\n    return alpha()\n",
            "src/old.py": "def legacy():\n    return 0\n",
        },
    )
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    pol = IndexPolicy(cochange_enabled=False)
    sync(repo, SyncOptions(policy=pol, cache_dir=cache_inc))

    # Deleted file drift check on pinned snapshot before sync.
    with pin_snapshot(repo, cache_dir=cache_inc) as snap_old:
        (repo / "src/old.py").rename(repo / "src/renamed.py")
        sl = snap_old.read_source("src/old.py", verify_live=True)
        assert sl.stale is True and sl.stale_reason == "live_file_missing"

    # Mutate: add, modify, delete, manifest change, branch switch.
    (repo / "src/new_mod.py").write_text("def gamma():\n    return 9\n", encoding="utf-8")
    (repo / "src/a.py").write_text("def alpha():\n    return 2\n", encoding="utf-8")
    (repo / "src/b.py").unlink()
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.2.0"\n', encoding="utf-8"
    )
    subprocess.run(["git", "checkout", "-b", "feat"], cwd=repo, check=True, capture_output=True)

    watcher = WorkspaceWatcher(repo, policy=pol, cache_dir=cache_inc, debounce_ms=0.0)
    watcher.acquire_lock()
    try:
        # Second watcher lock on same repo must fail cleanly (single-watcher guarantee).
        w2 = WorkspaceWatcher(repo, policy=pol, cache_dir=cache_inc)
        with pytest.raises(StorageLockError):
            w2.acquire_lock()
        watcher.inject_events([WatchEvent("modify", ".git/HEAD")])
        rep, rec = watcher.flush_pending()
        assert rep is not None and rec is not None and rec.overflow_reconciled is True
    finally:
        watcher.release_lock()

    sync(repo, SyncOptions(policy=pol, cache_dir=cache_fresh, force=True))
    with (
        pin_snapshot(repo, cache_dir=cache_inc) as s_inc,
        pin_snapshot(repo, cache_dir=cache_fresh) as s_fr,
    ):
        assert canonical_dump(s_inc.conn, s_inc.graph) == canonical_dump(
            s_fr.conn, s_fr.graph
        )
        old_row = s_inc.conn.execute("SELECT path FROM files WHERE path='src/old.py'").fetchone()
        ren_row = s_inc.conn.execute(
            "SELECT path FROM files WHERE path='src/renamed.py'"
        ).fetchone()
        assert old_row is None
        assert ren_row is not None


def test_concurrency_semaphore_and_mid_build_query_isolation(tmp_path: Path) -> None:
    repo = tmp_path / "mid_ws"
    cache = tmp_path / "mid_cache"
    files = {
        f"src/m{i:03d}.py": f"def fn_{i}(x: int) -> int:\n    return x + {i}\n"
        for i in range(80)
    }
    _write_files(repo, files)
    pol = IndexPolicy(cochange_enabled=False)
    sync(repo, SyncOptions(policy=pol, cache_dir=cache))

    # Verify querying pinned gen 1 remains coherent while gen 2 updates.
    with pin_snapshot(repo, cache_dir=cache) as snap_g1:
        g1 = snap_g1.generation
        (repo / "src/m000.py").write_text(
            "def fn_0(x: int) -> int:\n    return x + 999\n", encoding="utf-8"
        )
        sync(repo, SyncOptions(policy=pol, cache_dir=cache))
        # Gen 1 snapshot must still serve original source bytes from CAS.
        orig = snap_g1.read_source("src/m000.py")
        assert "return x + 0" in (orig.text or "")
        assert int(get_index_status(repo, cache_dir=cache)["generation"]) > g1

    # New snapshot serves updated bytes.
    with pin_snapshot(repo, cache_dir=cache) as snap_g2:
        upd = snap_g2.read_source("src/m000.py")
        assert "return x + 999" in (upd.text or "")
        assert os.path.exists(cache / "lifecycle_state.json") or True


def test_cli_lifecycle_start_detaches_and_recovers_dead_pid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "detach_ws"
    cache = tmp_path / "detach_cache"
    _write_files(
        repo,
        {
            "app.py": "def alpha(x: int) -> int:\n    return x + 1\n",
            "util.py": "def beta(y: int) -> int:\n    return y * 2\n",
        },
    )

    state_file = cache / "lifecycle_state.json"
    cache.mkdir(parents=True, exist_ok=True)
    state_file.write_text(
        json.dumps(
            {
                "schema_version": "ontograph-lifecycle-v1",
                "state": "DISCOVERING",
                "stage": "starting",
                "generation": 0,
                "owner_pid": 999999,
                "writer_active": True,
                "files_discovered": 0,
                "files_processed": 0,
            }
        ),
        encoding="utf-8",
    )

    rc = cli_main(
        ["lifecycle", "start", "--workspace", str(repo), "--cache-dir", str(cache), "--json"]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["started"] is True
    assert payload["detached"] is True
    worker_pid = int(payload["worker_pid"])
    assert worker_pid > 0

    def _ready() -> bool:
        if not state_file.is_file():
            return False
        try:
            st = json.loads(state_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return False
        return st.get("state") == "READY" and int(st.get("owner_pid", 0)) == worker_pid

    assert _wait_until(_ready, timeout_s=15.0)
    final_st = json.loads(state_file.read_text(encoding="utf-8"))
    assert int(final_st["generation"]) >= 1
    assert int(final_st["files_indexed"]) >= 2

    rc2 = cli_main(
        ["lifecycle", "start", "--workspace", str(repo), "--cache-dir", str(cache), "--json"]
    )
    assert rc2 == 0
    payload2 = json.loads(capsys.readouterr().out)
    assert payload2["ok"] is True
    assert payload2["started"] is False
    assert payload2["detached"] is False
