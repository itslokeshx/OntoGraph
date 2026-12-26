"""Phase L acceptance tests: universal zero-friction installation and onboarding (L.18)."""

from __future__ import annotations

import errno
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from ontograph.cli import main as cli_main
from ontograph.config import (
    default_state_root,
    default_workspace_cache_dir,
    workspace_id_for,
)
from ontograph.errors import WorkspaceSecurityError
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.intelligence.adapters import InstallOwnershipRegistry
from ontograph.intelligence.terminal import TerminalRecoveryStore
from ontograph.mcp.observability import (
    load_live_host_connections,
    record_host_connection,
)
from ontograph.mcp.workspace_resolver import (
    is_forbidden_workspace_root,
    is_within_allowed_roots,
)
from ontograph.setup_ux import (
    _friendly_error_guidance,
    _prompt_clients,
    _prompt_workspace_scope,
    _validate_workspace_path,
    build_status_report,
    format_indexing_stages,
    human_capability_summary,
    is_ephemeral_executable_path,
    resolve_durable_launcher,
    verify_stdio_handshake,
)
from ontograph.workspace import WorkspaceJail, _norm_cmp, is_case_insensitive_path


def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    home = tmp_path / "home"
    xdg_cfg = tmp_path / "xdg_config"
    xdg_state = tmp_path / "xdg_state"
    xdg_cache = tmp_path / "xdg_cache"
    for d in (home, xdg_cfg, xdg_state, xdg_cache):
        d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_cfg))
    monkeypatch.setenv("XDG_STATE_HOME", str(xdg_state))
    monkeypatch.setenv("XDG_CACHE_HOME", str(xdg_cache))
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(xdg_cache / "ontograph"))
    monkeypatch.setenv("ONTOGRAPH_STATE_DIR", str(xdg_state / "ontograph"))
    monkeypatch.delenv("ONTOGRAPH_WORKSPACE", raising=False)
    monkeypatch.delenv("ONTOGRAPH_SETUP_PROBE", raising=False)
    return {
        "home": home,
        "xdg_cfg": xdg_cfg,
        "xdg_state": xdg_state,
        "xdg_cache": xdg_cache,
    }


def _make_repo(parent: Path, name: str, *, bug_token: str = "discount_total") -> Path:
    ws = parent / name
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "pricing.py").write_text(
        f"def compute_{bug_token}(amount: float, pct: float) -> float:\n"
        f"    return round(amount * (1.0 - pct / 100.0), 2)\n",
        encoding="utf-8",
    )
    (ws / "checkout.py").write_text(
        f"from pricing import compute_{bug_token}\n\n"
        "def run_checkout(amount: float, pct: float) -> float:\n"
        f"    return compute_{bug_token}(amount, pct)\n",
        encoding="utf-8",
    )
    return ws


# ---------------------------------------------------------------------------
# L.18.1 — Clean durable launcher, spaces & Unicode paths, arbitrary cwd
# ---------------------------------------------------------------------------


def test_l1_durable_launcher_ephemeral_rejection_and_unicode_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    assert is_ephemeral_executable_path(Path("/tmp/uv-1234/bin/ontograph"))
    assert is_ephemeral_executable_path(Path("/home/u/.cache/uv/archive-v0/abc/ontograph"))
    cmd, _prefix, durable, kind = resolve_durable_launcher()
    assert durable is True
    assert cmd and not is_ephemeral_executable_path(Path(cmd))
    assert kind in ("durable_binary", "python_module", "pinned_uvx")

    ws = _make_repo(tmp_path, "proj café テスト")
    other_cwd = tmp_path / "arbitrary working dir"
    other_cwd.mkdir()
    monkeypatch.chdir(other_cwd)
    rc = cli_main(
        [
            "setup",
            "--client",
            "opencode",
            "--workspace",
            str(ws),
            "--scope",
            "project",
            "--skip-handshake",
            "--yes",
            "--json",
        ]
    )
    assert rc == 0
    assert (ws / "opencode.json").is_file()
    assert (ws / ".opencode" / "plugins" / "ontograph.js").is_file()


# ---------------------------------------------------------------------------
# L.18.2 & L.18.3 — Interactive single-client & multi-client (plain + TTY)
# ---------------------------------------------------------------------------


def test_l2_l3_interactive_single_and_multi_client_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    ws = _make_repo(tmp_path, "projects/app_one")

    # Single detected client interactive setup
    fake_single = [
        {
            "id": "opencode",
            "label": "OpenCode",
            "reason": "binary:opencode",
            "tier": 1,
            "native_hook_supported": True,
            "capability_state": "model_delivery_verified",
            "capability_summary": human_capability_summary("opencode"),
        }
    ]
    monkeypatch.setattr("ontograph.setup_ux.detect_installed_clients", lambda: fake_single)
    monkeypatch.setattr("ontograph.setup_ux._can_use_tty_picker", lambda *, plain_text: False)
    answers = iter(["y", "1", "y"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    rc = cli_main(
        [
            "setup",
            "--workspace",
            str(ws),
            "--plain-text",
            "--skip-handshake",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "Where are your coding projects?" in out
    assert "OpenCode" in out
    assert (ws / "opencode.json").is_file()

    # Plain-text multi-client comma selection (VS Code = 2, OpenCode = 4)
    fake_multi = [
        *fake_single,
        {
            "id": "vscode",
            "label": "VS Code",
            "reason": "binary:code",
            "tier": 2,
            "native_hook_supported": False,
            "capability_state": "config_verified",
            "capability_summary": human_capability_summary("vscode"),
        },
    ]
    monkeypatch.setattr("builtins.input", lambda _prompt="": "2,4")
    picked = _prompt_clients(fake_multi, plain_text=True)
    assert picked == ["vscode", "opencode"]

    # Interactive TTY arrow-key + Space-toggle + Enter selection
    monkeypatch.setattr("ontograph.setup_ux._can_use_tty_picker", lambda *, plain_text: True)
    # Initial selection = {vscode, opencode}. Press Space on idx 0 (antigravity -> add),
    # DOWN to idx 1 (vscode -> remove), Enter to confirm -> [antigravity, opencode].
    keys = iter([" ", "DOWN", " ", "\r"])
    monkeypatch.setattr("ontograph.setup_ux._read_key", lambda: next(keys))
    picked_tty = _prompt_clients(fake_multi, plain_text=False)
    assert picked_tty == ["antigravity", "opencode"]


# ---------------------------------------------------------------------------
# L.18.4 & L.18.5 — Plain ASCII terminal mode & non-interactive JSON mode
# ---------------------------------------------------------------------------


def test_l4_l5_plain_ascii_mode_and_noninteractive_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    monkeypatch.setenv("NO_COLOR", "1")
    ws = _make_repo(tmp_path, "ascii_repo")

    rc_ascii = cli_main(
        [
            "setup",
            "--client",
            "vscode",
            "--workspace",
            str(ws),
            "--plain-text",
            "--skip-handshake",
            "--yes",
        ]
    )
    assert rc_ascii == 0
    out_setup = capsys.readouterr().out
    assert "\x1b[" not in out_setup
    assert all(ord(ch) < 128 for ch in out_setup)
    assert "[OK]" in out_setup

    rc_st = cli_main(["status", "--workspace", str(ws), "--plain-text"])
    assert rc_st == 0
    out_st = capsys.readouterr().out
    assert "\x1b[" not in out_st
    assert all(ord(ch) < 128 for ch in out_st)

    # Non-interactive JSON mode
    rc_json = cli_main(
        [
            "setup",
            "--client",
            "opencode",
            "--workspace",
            str(ws),
            "--skip-handshake",
            "--yes",
            "--json",
        ]
    )
    assert rc_json == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["connection_state"] == "CONFIGURED"
    assert payload["editor_connected"] is False


# ---------------------------------------------------------------------------
# L.18.6 & L.18.7 — Project authorization, forbidden roots, APFS semantics
# ---------------------------------------------------------------------------


def test_l6_l7_project_authorization_and_forbidden_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _isolate_env(tmp_path, monkeypatch)
    parent_dir = tmp_path / "my_projects"
    ws_a = _make_repo(parent_dir, "repo_a")
    ws_b = _make_repo(parent_dir, "repo_b")

    # Option 1: current project only
    monkeypatch.setattr("builtins.input", lambda _p="": "1")
    dyn1, roots1, scope1 = _prompt_workspace_scope(ws_a)
    assert (dyn1, roots1, scope1) == (False, (), "auto")

    # Option 2: parent folder
    monkeypatch.setattr("builtins.input", lambda _p="": "2")
    dyn2, roots2, scope2 = _prompt_workspace_scope(ws_a)
    assert dyn2 is True
    assert roots2 == (str(parent_dir),)
    assert scope2 == "global"

    # Option 3: custom multi-folder authorization
    ans3 = iter(["3", f"{ws_a}, {ws_b}"])
    monkeypatch.setattr("builtins.input", lambda _p="": next(ans3))
    dyn3, roots3, scope3 = _prompt_workspace_scope(ws_a)
    assert dyn3 is True
    assert set(roots3) == {str(ws_a.resolve()), str(ws_b.resolve())}
    assert scope3 == "global"

    # Forbidden directories MUST be refused
    home = env["home"]
    for cred_sub in (".ssh", ".aws", ".config", ".gnupg"):
        d = home / cred_sub
        d.mkdir(parents=True, exist_ok=True)
        assert is_forbidden_workspace_root(d) is True
        with pytest.raises(WorkspaceSecurityError):
            _validate_workspace_path(str(d))

    assert is_forbidden_workspace_root(home) is True
    assert is_forbidden_workspace_root(Path("/")) is True
    for sys_dir in ("/etc", "/usr", "/bin", "/proc"):
        if Path(sys_dir).exists():
            assert is_forbidden_workspace_root(Path(sys_dir)) is True
            with pytest.raises(WorkspaceSecurityError):
                _validate_workspace_path(sys_dir)

    # Windows drive root / Windows system dir strings rejected under win32
    monkeypatch.setattr(sys, "platform", "win32")
    assert is_forbidden_workspace_root(Path("C:/")) is True
    assert is_forbidden_workspace_root(Path("C:/Windows")) is True
    monkeypatch.setattr(sys, "platform", "linux")

    # Authorized root boundary check + symlink escape check
    outside = _make_repo(tmp_path, "outside_unauth")
    assert is_within_allowed_roots(ws_a, (str(parent_dir),)) is True
    assert is_within_allowed_roots(outside, (str(parent_dir),)) is False
    sym = ws_a / "escape.py"
    sym.symlink_to(outside / "pricing.py")
    jail = WorkspaceJail(ws_a)
    with pytest.raises(WorkspaceSecurityError):
        jail.safe_open_read("escape.py", max_bytes=1024)

    # Actual filesystem case-sensitivity semantics (never assume all macOS volumes fold case)
    assert is_case_insensitive_path(ws_a) is False  # Linux ext4/tmpfs is case-sensitive
    monkeypatch.setattr(sys, "platform", "darwin")
    assert _norm_cmp("/Users/Dev/Cafe\u0301", case_insensitive=False) == "/Users/Dev/Caf\u00e9"
    assert _norm_cmp("/Users/Dev/Cafe\u0301", case_insensitive=False) != _norm_cmp(
        "/users/dev/caf\u00e9", case_insensitive=False
    )
    assert _norm_cmp("/Users/Dev/Cafe\u0301", case_insensitive=True) == _norm_cmp(
        "/users/dev/caf\u00e9", case_insensitive=True
    )
    monkeypatch.setattr(sys, "platform", "linux")


# ---------------------------------------------------------------------------
# L.18.8 — Multiple repo switching (non-Git), isolated caches & recovery
# ---------------------------------------------------------------------------


def test_l8_multi_repo_switching_isolation_and_non_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    # Neither repo has a .git directory (non-Git projects fully supported)
    ws_a = _make_repo(tmp_path, "non_git_alpha", bug_token="alpha_tax")
    ws_b = _make_repo(tmp_path, "non_git_beta", bug_token="beta_shipping")
    assert not (ws_a / ".git").exists()
    assert not (ws_b / ".git").exists()

    id_a = workspace_id_for(ws_a)
    id_b = workspace_id_for(ws_b)
    assert id_a != id_b

    rep_a1 = sync_workspace(ws_a, SyncOptions(cache_dir=default_workspace_cache_dir(ws_a)))
    rep_b1 = sync_workspace(ws_b, SyncOptions(cache_dir=default_workspace_cache_dir(ws_b)))
    # Switch back to A -> reuses warm index without full rebuild
    rep_a2 = sync_workspace(ws_a, SyncOptions(cache_dir=default_workspace_cache_dir(ws_a)))
    assert rep_a1.indexed_files == 2
    assert rep_b1.indexed_files == 2
    assert rep_a2.generation == rep_a1.generation

    # Recovery handles stay strictly isolated per workspace
    store = TerminalRecoveryStore(default_workspace_cache_dir(ws_a))
    handle = store.save(
        workspace_id=id_a,
        argv=("pytest",),
        cwd=str(ws_a),
        exit_code=1,
        fmt="pytest",
        raw_bytes=250,
        compressed_bytes=90,
        redacted_count=0,
        omitted_bytes=160,
        redacted_body=b"FAILED test_alpha_tax\n",
        groups=[{"fp": "f1", "sample": "FAILED test_alpha_tax"}],
        truncated_storage=False,
    )
    assert handle is not None
    assert store.recover(handle, workspace_id=id_a)["ok"] is True
    assert store.recover(handle, workspace_id=id_b)["ok"] is False


# ---------------------------------------------------------------------------
# L.18.9 & L.18.10 — Truthful cold progress stages & incremental readiness
# ---------------------------------------------------------------------------


def test_l9_l10_truthful_indexing_stages_and_incremental_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_env(tmp_path, monkeypatch)

    # Truthful stages without fake percentages during DISCOVERING or unknown denominator
    disc_stages = format_indexing_stages(raw_state="DISCOVERING", files_discovered=120)
    assert disc_stages[0]["status"] == "120 files found"
    assert all("%" not in s["status"] for s in disc_stages)

    unk_stages = format_indexing_stages(
        raw_state="INDEXING", files_discovered=0, files_eligible=0, files_processed=42
    )
    assert "%" not in unk_stages[1]["status"]
    assert "42 files processed" in unk_stages[1]["status"]

    known_stages = format_indexing_stages(
        raw_state="INDEXING", files_eligible=200, files_processed=50
    )
    assert known_stages[1]["status"] == "50 / 200 files (25.0%)"

    ready_stages = format_indexing_stages(raw_state="READY", files_indexed=200)
    assert all("Done" in s["status"] for s in ready_stages)

    # Incremental edit updates generation & status cleanly
    ws = _make_repo(tmp_path, "inc_repo")
    cdir = default_workspace_cache_dir(ws)
    r1 = sync_workspace(ws, SyncOptions(cache_dir=cdir))
    (ws / "pricing.py").write_text(
        "def compute_discount_total(amount: float, pct: float) -> float:\n"
        "    return max(0.0, round(amount * (1.0 - pct / 100.0), 2))\n",
        encoding="utf-8",
    )
    r2 = sync_workspace(ws, SyncOptions(cache_dir=cdir))
    assert r2.generation > r1.generation

    rc = cli_main(["status", "--workspace", str(ws), "--json"])
    assert rc == 0
    st = json.loads(capsys.readouterr().out)
    assert st["state"] == "ready"
    assert st["generation"] == r2.generation
    assert st["files_indexed"] == 2
    assert len(st["stages"]) == 4


# ---------------------------------------------------------------------------
# L.18.11, L.18.12 & L.18.13 — Config preservation, dedup & rollback
# ---------------------------------------------------------------------------


def test_l11_l12_l13_config_preservation_idempotency_and_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    ws = _make_repo(tmp_path, "cfg_preserve_repo")

    # Pre-existing JSONC comments + unrelated MCP server + unrelated CLAUDE.md + Claude hooks
    mcp_json = ws / ".mcp.json"
    orig_mcp = (
        "{\n"
        "  // User comment preserved\n"
        '  "mcpServers": {\n'
        '    "custom-server": {"command": "echo", "args": ["keep-me"]}\n'
        "  }\n"
        "}\n"
    )
    mcp_json.write_text(orig_mcp, encoding="utf-8")

    claude_dir = ws / ".claude"
    claude_dir.mkdir()
    settings_json = claude_dir / "settings.json"
    settings_json.write_text(
        json.dumps(
            {
                "permissions": {"allow": ["Bash(pytest:*)"]},
                "hooks": {
                    "PostToolUse": [
                        {
                            "matcher": "Bash",
                            "hooks": [{"type": "command", "command": "echo user-hook"}],
                        }
                    ]
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    claude_md = ws / "CLAUDE.md"
    claude_md.write_text("# Team Guidelines\nKeep tests deterministic.\n", encoding="utf-8")

    # First run merges safely
    rc1 = cli_main(
        [
            "setup",
            "--client",
            "claude-code",
            "--workspace",
            str(ws),
            "--install-rules",
            "--skip-handshake",
            "--yes",
            "--json",
        ]
    )
    assert rc1 == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["config_action"] == "merged"
    assert "// User comment preserved" in mcp_json.read_text(encoding="utf-8")
    assert "custom-server" in mcp_json.read_text(encoding="utf-8")
    assert "ontograph" in mcp_json.read_text(encoding="utf-8")
    settings_after = json.loads(settings_json.read_text(encoding="utf-8"))
    assert settings_after["permissions"] == {"allow": ["Bash(pytest:*)"]}
    assert "echo user-hook" in json.dumps(settings_after["hooks"])
    assert "Keep tests deterministic." in claude_md.read_text(encoding="utf-8")
    assert "ontograph:rules:start" in claude_md.read_text(encoding="utf-8")

    # Second run is 100% idempotent (zero duplicates)
    rc2 = cli_main(
        [
            "setup",
            "--client",
            "claude-code",
            "--workspace",
            str(ws),
            "--install-rules",
            "--skip-handshake",
            "--yes",
            "--json",
        ]
    )
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["config_action"] == "unchanged"
    assert out2["clients"][0]["native_adapter_action"] == "unchanged"
    assert out2["rules_action"] == "unchanged"
    assert claude_md.read_text(encoding="utf-8").count("ontograph:rules:start") == 1

    # Rollback restores exact pre-OntoGraph MCP file
    rc_rb = cli_main(
        [
            "setup",
            "--client",
            "claude-code",
            "--workspace",
            str(ws),
            "--rollback",
            "--yes",
            "--json",
        ]
    )
    assert rc_rb == 0
    assert mcp_json.read_text(encoding="utf-8") == orig_mcp


# ---------------------------------------------------------------------------
# L.18.14, L.18.15 & L.18.16 — Honest RESTART_REQUIRED, probe isolation & live host
# ---------------------------------------------------------------------------


def test_l14_l15_l16_honest_connection_states_and_real_stdio_handshake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    ws = _make_repo(tmp_path, "conn_repo")

    # Full setup WITH real subprocess STDIO handshake
    rc = cli_main(
        [
            "setup",
            "--client",
            "opencode",
            "--workspace",
            str(ws),
            "--yes",
            "--json",
        ]
    )
    assert rc == 0
    setup_out = json.loads(capsys.readouterr().out)
    assert setup_out["runtime_verified"] is True
    assert setup_out["handshake"]["subprocess_verified"] is True
    assert setup_out["handshake"]["tools_count"] == 3
    assert int(setup_out["handshake"]["wire_bytes"]) <= 1_900
    # Must NEVER falsely report CONNECTED or READY from internal setup probe!
    assert setup_out["connection_state"] == "RESTART_REQUIRED"
    assert setup_out["editor_connected"] is False

    ws_id = workspace_id_for(ws)
    # Setup probe must NOT have polluted connections.json
    assert load_live_host_connections(workspace_id=ws_id) == []

    # Direct verify_stdio_handshake also stays probe-isolated
    ok_hs, det_hs = verify_stdio_handshake(
        ws, tool_profile="compact", wire_format="markdown"
    )
    assert ok_hs is True
    assert det_hs["subprocess_verified"] is True
    assert load_live_host_connections(workspace_id=ws_id) == []

    # Status before real host connects -> RESTART_REQUIRED
    st_before, txt_before = build_status_report(ws, plain_text=True)
    assert st_before["connection_state"] == "RESTART_REQUIRED"
    assert "Reopen OpenCode" in st_before["next_action"]
    assert "No active agent session detected" in txt_before

    # Internal probe client name is ignored by record_host_connection
    record_host_connection(client_name="ontograph-setup-probe", workspace_id=ws_id)
    assert load_live_host_connections(workspace_id=ws_id) == []

    # Real live host connection -> transitions to READY (since repo is indexed)
    record_host_connection(
        client_name="opencode",
        workspace_id=ws_id,
        transport="stdio",
        tool_call=True,
    )
    live = load_live_host_connections(workspace_id=ws_id)
    assert len(live) == 1
    assert live[0]["live"] is True
    assert live[0]["tool_calls"] >= 1

    st_after, txt_after = build_status_report(ws, plain_text=True)
    assert st_after["connection_state"] == "READY"
    assert "opencode" in txt_after


# ---------------------------------------------------------------------------
# L.18.17 & L.18.18 — Missing optional model fallback & unsupported-hook fallback
# ---------------------------------------------------------------------------


def test_l17_l18_no_model_fallback_and_unsupported_hook_clients(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    empty_models = tmp_path / "empty_models"
    empty_models.mkdir()
    monkeypatch.setenv("ONTOGRAPH_MODELS_DIR", str(empty_models))

    ws = _make_repo(tmp_path, "nomodel_repo")
    cdir = default_workspace_cache_dir(ws)
    sync_workspace(ws, SyncOptions(cache_dir=cdir))

    from ontograph.inference.config import InferenceConfig, RankingMode
    from ontograph.inference.engine import InferenceEngine

    cfg = InferenceConfig(
        default_mode=RankingMode.AUTO,
        model_root=empty_models,
        compact_gnn_bundle_dir=empty_models / "missing_gnn",
        lightgbm_bundle_dir=empty_models / "missing_lgb",
    )
    eng = InferenceEngine(cfg)
    resp = eng.locate(ws, query="compute_discount_total checkout error", cache_dir=cdir)
    assert resp.candidates
    assert resp.candidates[0].path in ("pricing.py", "checkout.py")
    assert resp.ranking.actual_ranker == "light_c1"
    assert resp.ranking.degraded is False
    assert "torch" not in sys.modules

    # Unsupported-hook clients report CLI fallback cleanly without fake hooks
    for cid in ("vscode", "antigravity", "codex"):
        rc = cli_main(
            [
                "setup",
                "--client",
                cid,
                "--workspace",
                str(ws),
                "--skip-handshake",
                "--yes",
                "--json",
            ]
        )
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["clients"][0]["native_adapter_supported"] is False
        assert out["clients"][0]["native_adapter_installed"] is False
        assert "unavailable" in human_capability_summary(cid).lower()


# ---------------------------------------------------------------------------
# L.18.19 & L.18.20 — Idempotent repair, friendly errors & legacy migration
# ---------------------------------------------------------------------------


def test_l19_l20_repair_friendly_errors_and_legacy_ownership_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env = _isolate_env(tmp_path, monkeypatch)
    ws = _make_repo(tmp_path, "repair_repo")

    # 1. Corrupt OntoGraph-owned opencode.json fails cleanly without --repair
    oc_cfg = ws / "opencode.json"
    oc_cfg.write_text('{ "mcp": { "ontograph": BROKEN', encoding="utf-8")
    rc_fail = cli_main(
        [
            "setup",
            "--client",
            "opencode",
            "--workspace",
            str(ws),
            "--skip-handshake",
            "--yes",
            "--json",
        ]
    )
    assert rc_fail == 1
    out_fail = json.loads(capsys.readouterr().out)
    assert out_fail["ok"] is False

    # 2. --repair fixes corrupted config & recreates deleted plugin cleanly
    rc_rep = cli_main(
        [
            "setup",
            "--client",
            "opencode",
            "--workspace",
            str(ws),
            "--repair",
            "--skip-handshake",
            "--yes",
            "--json",
        ]
    )
    assert rc_rep == 0
    out_rep = json.loads(capsys.readouterr().out)
    assert out_rep["ok"] is True
    assert "ontograph" in json.loads(oc_cfg.read_text(encoding="utf-8"))["mcp"]["servers"]
    plugin_p = ws / ".opencode" / "plugins" / "ontograph.js"
    assert plugin_p.is_file()
    plugin_p.unlink()
    rc_rep2 = cli_main(
        [
            "setup",
            "--client",
            "opencode",
            "--workspace",
            str(ws),
            "--repair",
            "--skip-handshake",
            "--yes",
            "--json",
        ]
    )
    assert rc_rep2 == 0
    assert plugin_p.is_file()

    # 3. Friendly error guidance covers permission, disk-full, OOM, cancel, security, JSON
    for exc_obj, expected_kw in (
        (PermissionError("denied"), "permission"),
        (OSError(errno.ENOSPC, "no space"), "disk"),
        (MemoryError(), "memory"),
        (KeyboardInterrupt(), "cancelled"),
        (WorkspaceSecurityError("bad root"), "project folder"),
        (json.JSONDecodeError("bad", "{", 1), "--repair"),
    ):
        head, nxt = _friendly_error_guidance(exc_obj)
        assert head and nxt
        assert expected_kw in (head + " " + nxt).lower()

    # 4. Upgrade compatibility: legacy cache-resident ownership file migrated to state_root
    legacy_path = env["xdg_cache"] / "ontograph" / "install_ownership.json"
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    state_path = default_state_root() / "install_ownership.json"
    if state_path.exists():
        state_path.unlink()
    legacy_data: dict[str, Any] = {
        "schema_version": 1,
        "entries": {
            "legacy_key": {
                "client": "vscode",
                "mcp_target": str(ws / ".vscode" / "mcp.json"),
                "server_name": "ontograph",
            }
        },
    }
    legacy_path.write_text(json.dumps(legacy_data), encoding="utf-8")
    reg = InstallOwnershipRegistry()
    loaded = reg.load()
    assert "legacy_key" in loaded.get("entries", {})
    # Recording a new entry persists to durable state_root preserving legacy entry
    reg.record(
        key="new_key",
        client="opencode",
        mcp_target=str(oc_cfg),
        server_name="ontograph",
        adapter_target=None,
        rules_target=None,
    )
    assert state_path.is_file()
    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    assert "legacy_key" in persisted["entries"]
    assert "new_key" in persisted["entries"]
