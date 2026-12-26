"""Phase B regression tests: zero-friction setup, durable launcher, cold start, and sync."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from ontograph.cli import main as cli_main
from ontograph.index.pipeline import sync_workspace
from ontograph.mcp.client_configs import generate_client_config
from ontograph.mcp.config import DEFAULT_INITIAL_COLD_WAIT_S, MCPServerConfig
from ontograph.mcp.handlers import (
    ExpandContextArgs,
    LocateBugArgs,
    _quick_unindexed_lexical_fallback,
    handle_expand_context,
    handle_locate_bug,
)
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.server import (
    _run_bounded,
    _supports_progress_notifications,
)
from ontograph.mcp.workspace_resolver import (
    WorkspaceResolutionError,
    WorkspaceStateRegistry,
    resolve_workspace_candidate,
)
from ontograph.setup_ux import (
    detect_config_conflicts,
    detect_installed_clients,
    detect_obsolete_config,
    is_ephemeral_executable_path,
    resolve_durable_launcher,
    verify_package_identity,
    verify_stdio_handshake,
)

FIXTURE_WEB = Path(__file__).resolve().parents[1] / "fixtures" / "full_stack_web"


def _copy_fixture(tmp_path: Path, name: str) -> Path:
    dst = tmp_path / name
    shutil.copytree(FIXTURE_WEB, dst)
    return dst


def test_b1_client_detection_multi_client_flags_and_home_refusal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache"))
    ws = _copy_fixture(tmp_path, "proj multi")

    def _fake_which(name: str) -> str | None:
        return f"/usr/local/bin/{name}" if name in ("opencode", "code") else None

    with (
        patch("ontograph.setup_ux.shutil.which", side_effect=_fake_which),
        patch.object(Path, "exists", return_value=False),
    ):
        detected = detect_installed_clients()
    det_ids = [d["id"] for d in detected]
    assert "opencode" in det_ids
    assert "vscode" in det_ids

    # Dry-run with multi-client selection + --no-hooks + --no-rules.
    rc_dry = cli_main(
        [
            "setup",
            "--client",
            "vscode,opencode",
            "--workspace",
            str(ws),
            "--dry-run",
            "--no-hooks",
            "--no-rules",
            "--json",
        ]
    )
    assert rc_dry == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["clients"] == ["vscode", "opencode"]
    assert dry["hooks_enabled"] is False
    assert dry["rules_target"] is None

    # Live multi-client write + real subprocess handshake + honest 7-field reporting.
    rc = cli_main(
        [
            "setup",
            "--client",
            "vscode,opencode",
            "--workspace",
            str(ws),
            "--yes",
            "--json",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert {c["client"] for c in out["clients"]} == {"vscode", "opencode"}
    assert (ws / ".vscode" / "mcp.json").is_file()
    assert (ws / "opencode.json").is_file()
    assert out["executable_verified"] is True
    assert out["config_written"] is True
    assert out["handshake_passed"] is True
    assert out["editor_integration_verified"] is False
    assert out["hook_installed"] is False
    assert out["hook_exercised"] is False
    assert out["indexing_status"] == "READY"
    assert out["handshake"]["subprocess_verified"] is True
    assert out["handshake"]["wire_bytes"] <= 1_900

    # --uninstall alias removes entries cleanly across multiple clients.
    rc_un = cli_main(
        [
            "setup",
            "--client",
            "vscode,opencode",
            "--workspace",
            str(ws),
            "--uninstall",
            "--yes",
            "--json",
        ]
    )
    assert rc_un == 0
    un = json.loads(capsys.readouterr().out)
    assert un["ok"] is True
    assert all(c["action"] == "removed" for c in un["clients"])

    # Refuses home directory and filesystem root in --workspace and --allowed-root.
    for bad in (str(Path.home()), "/"):
        assert (
            cli_main(["setup", "--client", "vscode", "--workspace", bad, "--dry-run", "--json"])
            == 1
        )
        capsys.readouterr()
        assert (
            cli_main(
                [
                    "setup",
                    "--client",
                    "vscode",
                    "--workspace",
                    str(ws),
                    "--dynamic",
                    "--allowed-root",
                    bad,
                    "--dry-run",
                    "--json",
                ]
            )
            == 1
        )
        capsys.readouterr()


def test_b2_ephemeral_launcher_rejection_and_package_identity(tmp_path: Path) -> None:
    assert is_ephemeral_executable_path(
        Path("/home/user/.cache/uv/archive-v0/deadbeef/bin/ontograph")
    )
    assert is_ephemeral_executable_path(Path("/tmp/uv-run-123/bin/ontograph"))
    assert is_ephemeral_executable_path(
        Path("C:/Users/dev/AppData/Local/uv/cache/archive-v0/xyz/ontograph.exe")
    )
    assert not is_ephemeral_executable_path(Path("/home/user/.local/bin/ontograph"))
    assert not is_ephemeral_executable_path(Path("/opt/venvs/ontograph/bin/ontograph"))

    ok_id, ident = verify_package_identity()
    assert ok_id is True
    assert ident.startswith("ontograph-mcp==")

    ephemeral_py = "/tmp/uv-ephemeral/cache/archive-v0/abc/bin/python"
    with (
        patch("ontograph.setup_ux.resolve_ontograph_executable", return_value=None),
        patch("ontograph.setup_ux.sys.executable", ephemeral_py),
        patch("ontograph.setup_ux.shutil.which", return_value="/usr/local/bin/uvx"),
    ):
        cmd, prefix, durable, kind = resolve_durable_launcher()
        assert durable is True
        assert kind == "pinned_uvx"
        assert cmd == "/usr/local/bin/uvx"
        assert prefix[0] == "--from"
        assert prefix[1].startswith("ontograph-mcp==")
        assert prefix[2] == "ontograph-mcp"

    with (
        patch("ontograph.setup_ux.resolve_ontograph_executable", return_value=None),
        patch("ontograph.setup_ux.sys.executable", ephemeral_py),
        patch("ontograph.setup_ux.shutil.which", return_value=None),
    ):
        _c, _p, durable2, kind2 = resolve_durable_launcher()
        assert durable2 is False
        assert kind2 == "ephemeral_only"

    ws = tmp_path / "demo"
    ws.mkdir()
    oc = generate_client_config(
        "opencode",
        ws,
        command="/usr/local/bin/uvx",
        command_prefix_args=("--from", "ontograph-mcp==2.0.0", "ontograph-mcp"),
    )
    oc_obj = json.loads(oc.content)
    assert oc_obj["mcp"]["servers"]["ontograph"]["command"][:4] == [
        "/usr/local/bin/uvx",
        "--from",
        "ontograph-mcp==2.0.0",
        "ontograph-mcp",
    ]
    assert "serve" in oc_obj["mcp"]["servers"]["ontograph"]["command"]


def test_b3_obsolete_config_conflict_detection_and_rollback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache"))
    ws = _copy_fixture(tmp_path, "proj repair")
    target = ws / ".vscode" / "mcp.json"
    target.parent.mkdir(parents=True)
    obsolete_doc = {
        "servers": {
            "other": {"command": "echo", "args": ["keep-me"]},
            "ontograph": {
                "command": "/tmp/uv-ephemeral/ontograph",
                "args": [
                    "serve",
                    "--workspace",
                    str(ws),
                    "--wire-format",
                    "json",
                    "--tool-profile",
                    "full",
                ],
            },
        }
    }
    original_txt = json.dumps(obsolete_doc, indent=2) + "\n"
    target.write_text(original_txt, encoding="utf-8")

    reasons = detect_obsolete_config(
        target, fmt="json", root_key="servers", server_name="ontograph"
    )
    assert "ephemeral_executable_path" in reasons
    assert "legacy_json_wire_format" in reasons
    assert "legacy_full_tool_profile" in reasons

    # Repair upgrades ontograph entry while preserving unrelated servers and backing up outside.
    rc_rep = cli_main(
        ["setup", "--client", "vscode", "--workspace", str(ws), "--repair", "--yes", "--json"]
    )
    assert rc_rep == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["ok"] is True
    assert rep["config_action"] == "merged"
    assert "legacy_json_wire_format" in rep["obsolete_config_reasons"]
    repaired = json.loads(target.read_text(encoding="utf-8"))
    assert repaired["servers"]["other"] == {"command": "echo", "args": ["keep-me"]}
    assert "--wire-format" in repaired["servers"]["ontograph"]["args"]
    wf_idx = repaired["servers"]["ontograph"]["args"].index("--wire-format")
    assert repaired["servers"]["ontograph"]["args"][wf_idx + 1] == "markdown"

    # Rollback restores the exact pre-repair config from outside-repo backup.
    rc_rb = cli_main(
        ["setup", "--client", "vscode", "--workspace", str(ws), "--rollback", "--yes", "--json"]
    )
    assert rc_rb == 0
    rb = json.loads(capsys.readouterr().out)
    assert rb["ok"] is True
    assert target.read_text(encoding="utf-8") == original_txt

    # Conflict detection between project and global configs.
    fake_home = tmp_path / "fake_home"
    proj_cfg = ws / "opencode.json"
    glob_cfg = fake_home / ".config" / "opencode" / "opencode.json"
    glob_cfg.parent.mkdir(parents=True)
    snip = generate_client_config("opencode", ws).content
    proj_cfg.write_text(snip, encoding="utf-8")
    glob_cfg.write_text(snip, encoding="utf-8")
    with patch("ontograph.setup_ux.Path.home", return_value=fake_home):
        conflicts = detect_config_conflicts("opencode", ws, "ontograph")
    assert len(conflicts) == 2


def test_b4_real_subprocess_stdio_handshake_and_compact_tool_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "cache"
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("ONTOGRAPH_WORKSPACE", str(tmp_path / "unrelated_env_dir"))
    ws = _copy_fixture(tmp_path, "proj handshake")
    sync_workspace(ws)

    # Real subprocess handshake must succeed even with unrelated ONTOGRAPH_WORKSPACE in parent env.
    ok, detail = verify_stdio_handshake(
        ws, mode="light", tool_profile="compact", wire_format="markdown"
    )
    assert ok is True, detail
    assert detail["subprocess_verified"] is True
    assert detail["command_launched"] != "in_process"
    assert detail["tools_count"] == 3
    assert detail["wire_bytes"] <= 1_900
    assert detail["index_status"] == "OK"

    # Finding M regression: `run_stdio` logs tools=3 (not 7) in compact mode.
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "ontograph.cli",
            "serve",
            "--workspace",
            str(ws),
            "--transport",
            "stdio",
            "--tool-profile",
            "compact",
            "--wire-format",
            "markdown",
            "--no-auto-index",
            "--no-live-sync",
        ],
        input=b"",
        capture_output=True,
        timeout=15,
        env=env,
    )
    stderr_txt = proc.stderr.decode("utf-8", errors="replace")
    start_logs = [
        json.loads(line)
        for line in stderr_txt.splitlines()
        if line.strip().startswith("{") and '"mcp.start"' in line
    ]
    assert start_logs, stderr_txt
    assert start_logs[0]["tools"] == 3
    assert start_logs[0]["tool_profile"] == "compact"
    assert start_logs[0]["wire_format"] == "markdown"


def test_b5_provisional_fallback_security_and_adaptive_cold_wait(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "cache"
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cache_dir))
    ws = tmp_path / "unindexed_repo"
    (ws / "app").mkdir(parents=True)
    (ws / "ignored_dir").mkdir(parents=True)
    (ws / ".gitignore").write_text("ignored_dir/\n", encoding="utf-8")
    (ws / "app" / "billing.py").write_text(
        "def process_refund_token(order_id: str) -> bool:\n    return bool(order_id)\n",
        encoding="utf-8",
    )
    (ws / "ignored_dir" / "skip.py").write_text(
        "def process_refund_token():\n    return 'IGNORED_SHOULD_NOT_APPEAR'\n",
        encoding="utf-8",
    )
    (ws / "app" / "bin_file.py").write_bytes(b"\x00\x01process_refund_token\x00binary")

    # Outside-workspace symlink escapes (both file and directory).
    outside = tmp_path / "outside_secrets"
    outside.mkdir()
    outside_file = outside / "secret_target.py"
    outside_file.write_text(
        "process_refund_token = 'OUTSIDE_ESCAPE_SECRET'\n",
        encoding="utf-8",
    )
    os.symlink(outside_file, ws / "app" / "escape_file.py")
    os.symlink(outside, ws / "app" / "escape_dir")

    # Finding E: hardened provisional fallback respects jail, O_NOFOLLOW, .gitignore, binary skip.
    md = _quick_unindexed_lexical_fallback(
        ws,
        "process_refund_token",
        (),
        lifecycle_summary={"st": "INDEXING", "proc": 1, "disc": 10},
    )
    assert md is not None
    assert "[PROVISIONAL_UNINDEXED]" in md
    assert "app/billing.py" in md
    assert "indexed=1/10" in md
    assert "escape_file.py" not in md
    assert "escape_dir" not in md
    assert "OUTSIDE_ESCAPE_SECRET" not in md
    assert "IGNORED_SHOULD_NOT_APPEAR" not in md
    assert "bin_file.py" not in md

    # Hard byte cap marks scan as partial / non-exhaustive.
    (ws / "app" / "padding.py").write_text("x = 1\n" * 200, encoding="utf-8")
    md_cap = _quick_unindexed_lexical_fallback(
        ws,
        "process_refund_token",
        (),
        max_total_bytes=120,
    )
    assert md_cap is None or "partial bounded scan (not exhaustive)" in md_cap

    # When no provisional match exists on unindexed repo, returns honest INDEX_NOT_READY.
    cfg_no_auto = MCPServerConfig(
        workspace=ws,
        cache_dir=cache_dir / "ws_noauto",
        auto_index=False,
        live_sync=False,
        wire_format="markdown",
        tool_profile="compact",
    )
    st_no_auto = MCPAppState(cfg_no_auto)
    try:
        res_empty = handle_locate_bug(st_no_auto, LocateBugArgs(query="nonexistent_xyzzy_foobar"))
        txt_empty = getattr(res_empty.content[0], "text", "")
        assert "INDEX_NOT_READY" in txt_empty
        assert "Status: OK" not in txt_empty
    finally:
        st_no_auto.close()

    # Adaptive cold wait: default is 18s, wakes immediately when initial_done fires,
    # and gates progress strictly on progressToken presence.
    cfg_wait = MCPServerConfig(
        workspace=ws,
        cache_dir=cache_dir / "ws_wait",
        auto_index=True,
        live_sync=False,
        request_timeout_s=25.0,
    )
    assert cfg_wait.initial_cold_wait_s == DEFAULT_INITIAL_COLD_WAIT_S == 18.0
    st_wait = MCPAppState(cfg_wait)
    try:
        st_wait.lifecycle.initial_done.clear()
        progress_calls: list[tuple[float, float, str]] = []

        class _FakeCtx:
            def __init__(self, with_token: bool) -> None:
                self.request_context = SimpleNamespace(
                    meta=SimpleNamespace(progressToken="tok-1" if with_token else None)
                )

            async def report_progress(
                self, progress: float, total: float | None = None, message: str | None = None
            ) -> None:
                progress_calls.append((progress, float(total or 0), str(message or "")))

        ctx_no_tok = _FakeCtx(False)
        ctx_with_tok = _FakeCtx(True)
        assert _supports_progress_notifications(ctx_no_tok) is False  # type: ignore[arg-type]
        assert _supports_progress_notifications(ctx_with_tok) is True  # type: ignore[arg-type]

        def _finish_soon() -> None:
            time.sleep(0.15)
            st_wait.lifecycle.initial_done.set()

        with patch.object(st_wait.lifecycle, "ensure_started", return_value=None):
            t = threading.Thread(target=_finish_soon, daemon=True)
            t.start()
            t0 = time.perf_counter()
            out_val = asyncio.run(
                _run_bounded(
                    st_wait,
                    ctx_with_tok,  # type: ignore[arg-type]
                    lambda: "DONE",  # type: ignore[arg-type,return-value]
                    wait_initial=True,
                )
            )
            dt = time.perf_counter() - t0
            t.join(timeout=2.0)
            assert out_val == "DONE"
            assert dt < 2.0
            assert len(progress_calls) >= 1

            # Without progress token, zero progress notifications are emitted.
            progress_calls.clear()
            st_wait.lifecycle.initial_done.clear()
            t2 = threading.Thread(target=_finish_soon, daemon=True)
            t2.start()
            asyncio.run(
                _run_bounded(
                    st_wait,
                    ctx_no_tok,  # type: ignore[arg-type]
                    lambda: "DONE2",  # type: ignore[arg-type,return-value]
                    wait_initial=True,
                )
            )
            t2.join(timeout=2.0)
            assert progress_calls == []
    finally:
        st_wait.close()

    # Finding K: large fresh repo (>300 files) schedules background indexing by default.
    large_ws = tmp_path / "large_fresh_repo"
    (large_ws / "pkg").mkdir(parents=True)
    for idx in range(310):
        (large_ws / "pkg" / f"m_{idx:03d}.py").write_text(
            f"def fn_{idx}() -> int:\n    return {idx}\n",
            encoding="utf-8",
        )
    orig_cli_main = cli_main
    lifecycle_calls: list[list[str]] = []

    def _intercept_cli(argv: list[str] | None = None) -> int:
        if argv and argv[0] == "lifecycle":
            lifecycle_calls.append(list(argv))
            return 0
        return orig_cli_main(argv)

    with patch("ontograph.cli.main", side_effect=_intercept_cli):
        rc_lg = orig_cli_main(
            [
                "setup",
                "--client",
                "vscode",
                "--workspace",
                str(large_ws),
                "--yes",
                "--json",
            ]
        )
    assert rc_lg == 0
    lg_out = json.loads(capsys.readouterr().out)
    assert lg_out["ok"] is True
    assert lg_out["indexing_status"] == "SCHEDULED"
    assert lg_out["handshake_passed"] is True
    assert len(lifecycle_calls) == 1
    assert lifecycle_calls[0][:2] == ["lifecycle", "start"]


def test_b6_incremental_edit_add_delete_rename_branch_stale_and_multi_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_root = tmp_path / "cache"
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cache_root))

    allowed_parent = tmp_path / "authorized_projects"
    allowed_parent.mkdir()
    ws_a = allowed_parent / "repo_alpha"
    ws_b = allowed_parent / "repo_beta"
    ws_forbidden = tmp_path / "forbidden_repo"
    for d in (ws_a / "src", ws_b / "src", ws_forbidden / "src"):
        d.mkdir(parents=True)

    # Create a multi-line file in ws_a so locate_bug emits an expandable handle.
    body_lines = "\n".join(f"    acc += {i}" for i in range(1, 95))
    (ws_a / "src" / "calc.py").write_text(
        "def compute_discount_alpha(base: int) -> int:\n"
        f"    acc = base\n{body_lines}\n    return acc\n",
        encoding="utf-8",
    )
    (ws_a / "src" / "obsolete.py").write_text(
        "def obsolete_legacy_marker() -> str:\n    return 'old'\n",
        encoding="utf-8",
    )
    (ws_a / "src" / "helper.py").write_text(
        "def format_receipt_helper(val: int) -> str:\n    return str(val)\n",
        encoding="utf-8",
    )
    (ws_b / "src" / "beta_only.py").write_text(
        "def compute_beta_exclusive() -> str:\n    return 'beta'\n",
        encoding="utf-8",
    )
    (ws_forbidden / "src" / "secret.py").write_text(
        "def forbidden_secret_fn() -> str:\n    return 'nope'\n",
        encoding="utf-8",
    )

    def _git(cwd: Path, *git_args: str) -> None:
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        subprocess.run(["git", *git_args], cwd=cwd, check=True, capture_output=True, env=env)

    _git(ws_a, "init", "-b", "main")
    _git(ws_a, "add", ".")
    _git(ws_a, "commit", "-m", "initial")

    sync_workspace(ws_a)
    sync_workspace(ws_b)

    cfg_a = MCPServerConfig(
        workspace=ws_a,
        auto_index=False,
        live_sync=False,
        wire_format="json",
        tool_profile="full",
        output_mode="structured",
    )
    st_a = MCPAppState(cfg_a)
    try:
        # Register an expansion handle against snapshot v1.
        r1 = handle_locate_bug(st_a, LocateBugArgs(query="compute_discount_alpha"))
        sc1 = r1.structured_content or {}
        assert sc1.get("st") == "OK"
        assert any("calc.py" in str(p) for p in sc1.get("paths", []))
        st_meta = st_a.index_status()
        snap1 = str(st_meta.get("snapshot_id", ""))
        gen1 = int(st_meta.get("generation", 0) or 0)
        assert snap1
        handle = st_a.expansions.register(
            workspace_id=st_a.workspace_id,
            generation=gen1,
            snapshot_id=snap1,
            target_kind="source_excerpt",
            target_key="src/calc.py",
            meta={"rel_path": "src/calc.py", "start_line": 1, "end_line": 20},
        ).token

        # Edit, add, delete, and rename in ws_a, then incrementally sync.
        (ws_a / "src" / "calc.py").write_text(
            "def compute_discount_v2_edited(base: int) -> int:\n    return base * 2\n",
            encoding="utf-8",
        )
        (ws_a / "src" / "extra_tax.py").write_text(
            "def compute_extra_tax_added(amount: int) -> int:\n    return amount + 7\n",
            encoding="utf-8",
        )
        (ws_a / "src" / "obsolete.py").unlink()
        (ws_a / "src" / "helper.py").rename(ws_a / "src" / "helper_renamed.py")
        sync_workspace(ws_a)

        # Previously issued handle must be rejected as STALE_HANDLE after content/snapshot change.
        exp_res = handle_expand_context(st_a, ExpandContextArgs(handle=handle))
        exp_sc = exp_res.structured_content or {}
        assert exp_sc.get("st") == "STALE_HANDLE" or "STALE_HANDLE" in str(exp_res.content)

        # New/edited/renamed symbols are immediately indexed; deleted file is absent.
        r_edit = handle_locate_bug(st_a, LocateBugArgs(query="compute_discount_v2_edited"))
        assert any(
            "calc.py" in str(p) for p in (r_edit.structured_content or {}).get("paths", [])
        )
        r_add = handle_locate_bug(st_a, LocateBugArgs(query="compute_extra_tax_added"))
        assert any(
            "extra_tax.py" in str(p) for p in (r_add.structured_content or {}).get("paths", [])
        )
        r_ren = handle_locate_bug(st_a, LocateBugArgs(query="format_receipt_helper"))
        assert any(
            "helper_renamed.py" in str(p)
            for p in (r_ren.structured_content or {}).get("paths", [])
        )
        r_del = handle_locate_bug(st_a, LocateBugArgs(query="obsolete_legacy_marker"))
        assert not any(
            "obsolete.py" in str(p) for p in (r_del.structured_content or {}).get("paths", [])
        )

        # Branch switch consistency: branch-only symbol disappears after switching back to main.
        _git(ws_a, "checkout", "-b", "feature/branch-test")
        (ws_a / "src" / "branch_only.py").write_text(
            "def branch_exclusive_symbol_xyz() -> int:\n    return 99\n",
            encoding="utf-8",
        )
        _git(ws_a, "add", ".")
        _git(ws_a, "commit", "-m", "branch edit")
        sync_workspace(ws_a)
        r_br = handle_locate_bug(st_a, LocateBugArgs(query="branch_exclusive_symbol_xyz"))
        assert any(
            "branch_only.py" in str(p) for p in (r_br.structured_content or {}).get("paths", [])
        )

        _git(ws_a, "checkout", "main")
        sync_workspace(ws_a)
        r_back = handle_locate_bug(st_a, LocateBugArgs(query="branch_exclusive_symbol_xyz"))
        assert not any(
            "branch_only.py" in str(p) for p in (r_back.structured_content or {}).get("paths", [])
        )
    finally:
        st_a.close()

    # Simultaneous access to 2 unrelated authorized repos + rejection of 1 forbidden outside repo.
    res_a = resolve_workspace_candidate(
        explicit_workspace="auto",
        allowed_roots=(allowed_parent,),
        env={},
        roots_uris=(ws_a.as_uri(),),
    )
    res_b = resolve_workspace_candidate(
        explicit_workspace="auto",
        allowed_roots=(allowed_parent,),
        env={},
        roots_uris=(ws_b.as_uri(),),
    )
    assert res_a.root == ws_a.resolve()
    assert res_b.root == ws_b.resolve()

    with pytest.raises(WorkspaceResolutionError) as exc_info:
        resolve_workspace_candidate(
            explicit_workspace="auto",
            allowed_roots=(allowed_parent,),
            env={},
            roots_uris=(ws_forbidden.as_uri(),),
        )
    assert exc_info.value.code == "WORKSPACE_UNAUTHORIZED"

    # Dynamic workspace registry cleanly serves both authorized repos and isolates state.
    dyn_cfg = MCPServerConfig(
        workspace=allowed_parent,
        dynamic_workspace=True,
        allowed_roots=(allowed_parent,),
        auto_index=False,
        live_sync=False,
        tool_profile="compact",
        wire_format="markdown",
    )
    reg = WorkspaceStateRegistry(dyn_cfg)
    try:
        st1 = reg.get_or_create(ws_a)
        st2 = reg.get_or_create(ws_b)
        assert st1.workspace_id != st2.workspace_id
        out_b = handle_locate_bug(st2, LocateBugArgs(query="compute_beta_exclusive"))
        assert "beta_only.py" in getattr(out_b.content[0], "text", "")
        with pytest.raises(WorkspaceResolutionError):
            resolve_workspace_candidate(
                explicit_workspace=str(ws_forbidden),
                allowed_roots=(allowed_parent,),
            )
    finally:
        reg.close_all()
