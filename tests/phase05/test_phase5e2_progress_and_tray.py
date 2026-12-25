from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import anyio
import pytest

from ontograph.index.lifecycle import format_progress_update
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import format_call_tool_result
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.server import _emit_lifecycle_progress, _run_bounded
from ontograph.tray import (
    format_entry_label,
    install_autostart,
    launch_tray,
    remove_autostart,
    render_status_svg,
    scan_lifecycle_states,
    summarize_tray_state,
    write_icon_files,
    write_tray_control,
)


class _FakeCtx:
    def __init__(self, *, fail: bool = False) -> None:
        self.events: list[tuple[float, float | None, str | None]] = []
        self._fail = fail

    @property
    def protocol_version(self) -> str:
        return "2025-06-18"

    async def report_progress(
        self, progress: float, total: float | None = None, message: str | None = None
    ) -> None:
        if self._fail:
            raise RuntimeError("broken pipe")
        self.events.append((progress, total, message))


def test_format_progress_update_states() -> None:
    assert format_progress_update({"st": "READY", "disc": 42, "idx": 42}) == (
        42.0,
        42.0,
        "READY 100% (42 indexed)",
    )
    assert format_progress_update(
        {
            "st": "INDEXING",
            "stg": "extracting",
            "proc": 120,
            "disc": 500,
            "eta_ms": 3200,
            "eta_q": True,
        }
    ) == (120.0, 500.0, "INDEXING 24.0% (120/500) (eta 3.2s)")
    assert format_progress_update(
        {"st": "DISCOVERING", "stg": "walking", "proc": 0, "disc": 0}
    ) == (
        0.0,
        None,
        "DISCOVERING walking",
    )


def test_mcp_progress_emits_throttled_and_handles_errors(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / "app.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    cfg = MCPServerConfig(
        workspace=ws,
        cache_dir=tmp_path / "cache",
        auto_index=False,
        live_sync=False,
    )
    state = MCPAppState(cfg)
    try:
        ctx = _FakeCtx()

        async def _scenario() -> None:
            state.lifecycle.initial_done.clear()
            with state.lifecycle._lock:
                state.lifecycle._snapshot.update(
                    {
                        "state": "INDEXING",
                        "stage": "extracting",
                        "files_discovered": 100,
                        "files_processed": 25,
                    }
                )

            def _advance() -> None:
                time.sleep(0.15)
                with state.lifecycle._lock:
                    state.lifecycle._snapshot["files_processed"] = 75
                time.sleep(0.15)
                state.lifecycle.initial_done.set()

            t = threading.Thread(target=_advance, daemon=True)
            t.start()
            res = await _run_bounded(
                state,
                ctx,  # type: ignore[arg-type]
                lambda: format_call_tool_result(
                    {"ok": True},
                    b'{"ok":true}',
                    output_mode="structured",
                    protocol_version="2025-06-18",
                ),
                wait_initial=True,
            )
            t.join(timeout=2.0)
            assert not res.is_error

            failing_ctx = _FakeCtx(fail=True)
            key = await _emit_lifecycle_progress(
                state,
                failing_ctx,  # type: ignore[arg-type]
                summary_override={"st": "READY", "stg": "ready", "proc": 1, "disc": 1, "idx": 1},
            )
            assert key is None

            dup_ctx = _FakeCtx()
            k1 = await _emit_lifecycle_progress(
                state,
                dup_ctx,  # type: ignore[arg-type]
                summary_override={"st": "READY", "stg": "ready", "proc": 1, "disc": 1, "idx": 1},
            )
            k2 = await _emit_lifecycle_progress(
                state,
                dup_ctx,  # type: ignore[arg-type]
                last_key=k1,
                summary_override={"st": "READY", "stg": "ready", "proc": 1, "disc": 1, "idx": 1},
            )
            assert k1 == k2
            assert len(dup_ctx.events) == 1

            no_ctx_res = await _run_bounded(
                state,
                None,
                lambda: format_call_tool_result(
                    {"ok": True},
                    b'{"ok":true}',
                    output_mode="structured",
                    protocol_version="2025-06-18",
                ),
                wait_initial=False,
                report_status_progress=True,
            )
            assert not no_ctx_res.is_error

        anyio.run(_scenario)
        assert len(ctx.events) >= 1
        assert ctx.events[0] == (25.0, 100.0, "INDEXING 25.0% (25/100) (extracting)")
        assert any(ev[0] == 75.0 for ev in ctx.events)
    finally:
        state.close()


def _write_state(cache_root: Path, ws_id: str, payload: dict[str, Any]) -> None:
    d = cache_root / ws_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "lifecycle_state.json").write_text(json.dumps(payload), encoding="utf-8")


def test_tray_scan_summarize_and_dead_pid(tmp_path: Path) -> None:
    cache_root = tmp_path / "cache"
    cache_root.mkdir()
    (cache_root / "no_state").mkdir()
    ext = tmp_path / "outside"
    ext.mkdir()
    (ext / "lifecycle_state.json").write_text(
        json.dumps({"state": "READY", "repository": "/ext"}), encoding="utf-8"
    )
    os.symlink(ext, cache_root / "evil_link")

    _write_state(
        cache_root,
        "ready_repo",
        {
            "state": "READY",
            "repository": "/proj/alpha",
            "generation": 2,
            "files_indexed": 1200,
            "files_discovered": 1200,
            "owner_pid": 999,
            "updated_at": "2026-01-02T00:00:00+00:00",
        },
    )
    _write_state(
        cache_root,
        "dead_idx_gen0",
        {
            "state": "INDEXING",
            "repository": "/proj/beta",
            "generation": 0,
            "files_discovered": 500,
            "files_processed": 100,
            "owner_pid": 4242,
            "updated_at": "2026-01-03T00:00:00+00:00",
        },
    )
    _write_state(
        cache_root,
        "live_idx",
        {
            "state": "INDEXING",
            "repository": "/proj/gamma",
            "generation": 1,
            "files_discovered": 200,
            "files_processed": 100,
            "eta_ms": 2500.0,
            "eta_qualified": True,
            "owner_pid": 111,
            "updated_at": "2026-01-01T00:00:00+00:00",
        },
    )

    entries = scan_lifecycle_states(cache_root, pid_alive_fn=lambda pid: pid == 111)
    assert [e["workspace_id"] for e in entries] == ["live_idx", "dead_idx_gen0", "ready_repo"]
    assert entries[1]["state"] == "FAILED"
    assert entries[1]["stage"] == "interrupted_owner_exited"

    summary = summarize_tray_state(entries)
    assert summary["overall"] == "indexing"
    assert summary["label"] == "Indexing gamma 50%"
    assert summary["active_count"] == 1
    assert summary["failed_count"] == 1
    assert summary["ready_count"] == 1
    assert "eta 2.5s" in format_entry_label(entries[0])
    assert "1,200 indexed" in format_entry_label(entries[2])


def test_tray_control_icons_autostart_and_headless(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cache_root = tmp_path / "cache"
    ws_dir = cache_root / "abc123"
    ws_dir.mkdir(parents=True)
    ext = tmp_path / "ext"
    ext.mkdir()
    os.symlink(ext, cache_root / "sym")

    ctrl = write_tray_control(cache_root, "abc123", "pause")
    assert ctrl.is_file()
    assert json.loads(ctrl.read_text(encoding="utf-8"))["command"] == "pause"
    write_tray_control(cache_root, "abc123", "resume")
    assert not ctrl.exists()

    with pytest.raises(ValueError):
        write_tray_control(cache_root, "../escape", "pause")
    with pytest.raises(ValueError):
        write_tray_control(cache_root, "sym", "pause")
    with pytest.raises(ValueError):
        write_tray_control(cache_root, "abc123", "rm_rf")

    assert "#666661" in render_status_svg('red" onclick="evil')
    icons = write_icon_files(cache_root / "tray_icons")
    assert set(icons.keys()) == {"ready", "indexing", "failed", "paused", "idle"}
    assert all(p.is_file() and "<svg" in p.read_text(encoding="utf-8") for p in icons.values())

    desk_dir = tmp_path / "autostart"
    desk_path = install_autostart(["/opt/my bin/ontograph", "tray"], autostart_dir=desk_dir)
    txt = desk_path.read_text(encoding="utf-8")
    assert "Exec='/opt/my bin/ontograph' tray" in txt
    assert remove_autostart(autostart_dir=desk_dir) is True
    assert remove_autostart(autostart_dir=desk_dir) is False

    rc_json = launch_tray(cache_root=cache_root, status_json=True)
    assert rc_json == 0
    out_json = json.loads(capsys.readouterr().out)
    assert out_json["overall"] == "idle"

    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    rc_headless = launch_tray(cache_root=cache_root)
    assert rc_headless == 2
    assert "No graphical session" in capsys.readouterr().err
