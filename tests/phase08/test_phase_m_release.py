"""Phase M pre-release validation tests: M.2 home-dir onboarding, M.3 version/migration, M.4/M.6."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ontograph.cli import main as cli_main
from ontograph.errors import WorkspaceSecurityError
from ontograph.mcp.workspace_resolver import is_forbidden_workspace_root
from ontograph.setup_ux import (
    _validate_workspace_path,
    detect_obsolete_config,
    human_capability_summary,
    load_install_manifest,
    verify_package_identity,
)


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
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.delenv("ONTOGRAPH_SETUP_PROBE", raising=False)
    return {
        "home": home,
        "xdg_cfg": xdg_cfg,
        "xdg_state": xdg_state,
        "xdg_cache": xdg_cache,
    }


def _make_repo(parent: Path, name: str) -> Path:
    ws = parent / name
    ws.mkdir(parents=True, exist_ok=True)
    (ws / ".git").mkdir(exist_ok=True)
    (ws / "app.py").write_text(
        "def greet(name: str) -> str:\n    return f'hi {name}'\n", encoding="utf-8"
    )
    return ws


def _fake_opencode() -> list[dict[str, object]]:
    return [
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


def test_m2_interactive_setup_from_home_selects_project_with_spaces_and_unicode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env = _isolate_env(tmp_path, monkeypatch)
    home = env["home"]
    repo = _make_repo(home / "My Projects", "café app")

    monkeypatch.chdir(home)
    monkeypatch.setattr("ontograph.setup_ux.detect_installed_clients", _fake_opencode)
    monkeypatch.setattr("ontograph.setup_ux._can_use_tty_picker", lambda *, plain_text: False)
    answers = iter(["y", str(repo), "y"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    rc = cli_main(["setup", "--plain-text", "--skip-handshake"])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "Where are your coding projects?" in out
    assert (repo / "opencode.json").is_file()
    cfg = json.loads((repo / "opencode.json").read_text(encoding="utf-8"))
    assert "ontograph" in cfg["mcp"]["servers"]
    # Home directory itself must never be indexed.
    cache_root = env["xdg_cache"] / "ontograph"
    assert not (home / "opencode.json").exists()
    assert cache_root.exists()


def test_m2_interactive_setup_from_home_parent_folder_does_not_index_children(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env = _isolate_env(tmp_path, monkeypatch)
    home = env["home"]
    projects_dir = home / "Code"
    repo_a = _make_repo(projects_dir, "repo_a")
    repo_b = _make_repo(projects_dir, "repo_b")

    monkeypatch.chdir(home)
    monkeypatch.setattr("ontograph.setup_ux.detect_installed_clients", _fake_opencode)
    monkeypatch.setattr("ontograph.setup_ux._can_use_tty_picker", lambda *, plain_text: False)
    answers = iter(["y", str(projects_dir), "y"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    rc = cli_main(["setup", "--plain-text", "--skip-handshake"])
    out = capsys.readouterr().out
    assert rc == 0, out
    global_cfg = (
        (env["home"] / ".config" / "opencode" / "opencode.json")
        if sys.platform == "win32"
        else (env["xdg_cfg"] / "opencode" / "opencode.json")
    )
    assert global_cfg.is_file()
    cfg = json.loads(global_cfg.read_text(encoding="utf-8"))
    cmd_list = cfg["mcp"]["servers"]["ontograph"]["command"]
    assert "--workspace" in cmd_list and "auto" in cmd_list
    assert "--allowed-root" in cmd_list and str(projects_dir.resolve()) in cmd_list
    # Authorizing parent folder must NOT automatically index every repository inside it.
    cache_root = env["xdg_cache"] / "ontograph"
    indexed_dbs = list(cache_root.rglob("index.db")) if cache_root.exists() else []
    assert indexed_dbs == []
    assert not (repo_a / "opencode.json").exists()
    assert not (repo_b / "opencode.json").exists()
    assert not (projects_dir / "AGENTS.md").exists()


def test_m2_interactive_setup_from_home_rejects_forbidden_and_symlink_targets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env = _isolate_env(tmp_path, monkeypatch)
    home = env["home"]
    ssh_dir = home / ".ssh"
    ssh_dir.mkdir()
    escape_link = home / "sneaky_link"
    os.symlink(home, escape_link)

    monkeypatch.chdir(home)
    monkeypatch.setattr("ontograph.setup_ux.detect_installed_clients", _fake_opencode)
    monkeypatch.setattr("ontograph.setup_ux._can_use_tty_picker", lambda *, plain_text: False)
    # All 3 attempts enter forbidden paths: home, symlink to home, ~/.ssh.
    answers = iter(["y", str(home), str(escape_link), str(ssh_dir)])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    rc = cli_main(["setup", "--plain-text", "--skip-handshake"])
    captured = capsys.readouterr()
    assert rc == 1
    assert "Refusing" in (captured.out + captured.err) or "protected" in (
        captured.out + captured.err
    ).lower()

    assert is_forbidden_workspace_root(Path("C:\\"))
    assert is_forbidden_workspace_root(Path("C:\\Windows"))
    with pytest.raises(WorkspaceSecurityError):
        _validate_workspace_path(str(escape_link))


def test_m2_noninteractive_from_home_refused_with_guidance_and_allowed_root_supported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env = _isolate_env(tmp_path, monkeypatch)
    home = env["home"]
    projects_dir = home / "Projects"
    _make_repo(projects_dir, "svc_one")

    monkeypatch.chdir(home)
    rc_bad = cli_main(["setup", "--client", "opencode", "--yes", "--skip-handshake", "--json"])
    out_bad = capsys.readouterr().out
    assert rc_bad == 1
    payload_bad = json.loads(out_bad)
    assert payload_bad["ok"] is False
    assert "--workspace" in payload_bad["next_action"]

    rc_ok = cli_main(
        [
            "setup",
            "--client",
            "opencode",
            "--dynamic",
            "--allowed-root",
            str(projects_dir),
            "--scope",
            "global",
            "--yes",
            "--skip-handshake",
            "--json",
        ]
    )
    out_ok = capsys.readouterr().out
    assert rc_ok == 0, out_ok
    payload_ok = json.loads(out_ok)
    assert payload_ok["ok"] is True
    assert payload_ok["indexing_status"] == "ON_DEMAND"
    cache_root = env["xdg_cache"] / "ontograph"
    indexed_dbs = list(cache_root.rglob("index.db")) if cache_root.exists() else []
    assert indexed_dbs == []


def test_m3_version_identifies_distribution_and_legacy_config_detection(tmp_path: Path) -> None:
    ok, ident = verify_package_identity()
    assert ok is True
    assert ident.startswith("ontograph-mcp==")

    proc = subprocess.run(
        [sys.executable, "-m", "ontograph.cli", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    from ontograph import __version__ as pkg_ver

    assert pkg_ver == "2.1.1"
    assert proc.returncode == 0
    assert pkg_ver in proc.stdout
    assert "ontograph-mcp" in proc.stdout

    missing_exe = (
        r"C:\nonexistent_ontograph_legacy\venv\ontograph.exe"
        if sys.platform == "win32"
        else "/nonexistent/legacy/venv/bin/ontograph"
    )
    legacy_cfg = tmp_path / "opencode.json"
    legacy_cfg.write_text(
        json.dumps(
            {
                "mcp": {
                    "servers": {
                        "ontograph": {
                            "type": "local",
                            "command": [
                                missing_exe,
                                "serve",
                                "--workspace",
                                str(tmp_path),
                                "--wire-format",
                                "json",
                                "--tool-profile",
                                "full",
                            ],
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    reasons = detect_obsolete_config(
        legacy_cfg, fmt="json", root_key="mcp.servers", server_name="ontograph"
    )
    assert "missing_executable_path" in reasons
    assert "legacy_json_wire_format" in reasons
    assert "legacy_full_tool_profile" in reasons


def test_m4_install_manifest_points_pre_pypi_ref_to_v2_and_documents_collision() -> None:
    from ontograph import __version__ as pkg_ver

    manifest = load_install_manifest()
    assert manifest["version"] == pkg_ver
    assert manifest["pypi_published"] is True
    assert manifest["channel"] == "pypi"
    assert f"@v{pkg_ver}" in manifest["git_install_ref"]
    assert manifest["wheel_filename"] == f"ontograph_mcp-{pkg_ver}-py3-none-any.whl"
    assert manifest["upgrade_command"] == "uv tool upgrade ontograph-mcp"
    for plat in manifest["platforms"].values():
        assert "uv tool install ontograph-mcp" in plat["install"]["recommended"]
    symptoms = [str(row.get("symptom", "")) for row in manifest.get("troubleshooting", [])]
    assert any("Executable already exists" in s for s in symptoms)

    repo_root = Path(__file__).resolve().parents[2]
    src_m = (repo_root / "src" / "ontograph" / "data" / "install_manifest.json").read_bytes()
    web_m = (repo_root / "website" / "src" / "data" / "install_manifest.json").read_bytes()
    assert src_m == web_m

    ps1_bytes = (repo_root / "scripts" / "install.ps1").read_bytes()
    assert b"\r\n" in ps1_bytes
    assert b"\n" not in ps1_bytes.replace(b"\r\n", b"")


def test_m2_parent_only_real_stdio_handshake_status_from_home_and_cli_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env = _isolate_env(tmp_path, monkeypatch)
    home = env["home"]
    projects_dir = home / "Workspaces"
    _make_repo(projects_dir, "alpha_svc")
    _make_repo(projects_dir, "beta_svc")

    monkeypatch.chdir(home)

    # Real subprocess STDIO handshake in parent-only dynamic mode (no --skip-handshake!)
    rc = cli_main(
        [
            "setup",
            "--client",
            "opencode",
            "--dynamic",
            "--allowed-root",
            str(projects_dir),
            "--scope",
            "global",
            "--yes",
            "--json",
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0, out
    payload = json.loads(out)
    assert payload["ok"] is True
    assert payload["runtime_verified"] is True
    assert payload["indexing_status"] == "ON_DEMAND"
    assert payload["handshake"]["subprocess_verified"] is True
    assert payload["handshake"]["tools_count"] == 3
    assert int(payload["handshake"]["wire_bytes"]) <= 1_900
    assert payload["connection_state"] == "RESTART_REQUIRED"

    # Parent container and child repos were NOT eagerly indexed.
    cache_root = env["xdg_cache"] / "ontograph"
    indexed_dbs = list(cache_root.rglob("index.db")) if cache_root.exists() else []
    assert indexed_dbs == []

    # Project-only client in parent-only mode must NOT write config inside ~/Workspaces.
    rc_roo = cli_main(
        [
            "setup",
            "--client",
            "roo-code",
            "--dynamic",
            "--allowed-root",
            str(projects_dir),
            "--scope",
            "global",
            "--yes",
            "--skip-handshake",
            "--json",
        ]
    )
    out_roo = capsys.readouterr().out
    assert rc_roo == 0, out_roo
    assert not (projects_dir / ".roo").exists()

    # `ontograph status` run from ~ succeeds cleanly without indexing ~.
    rc_st = cli_main(["status", "--json"])
    st_out = capsys.readouterr().out
    assert rc_st == 0, st_out
    st = json.loads(st_out)
    assert st["ok"] is True
    assert st["state"] == "no_project"
    assert st["repository"] is None
    assert any(c["client"] == "opencode" for c in st["configured_clients"])

    # CLI-only (0) from ~ must NOT attempt to index ~.
    monkeypatch.setattr("ontograph.setup_ux.detect_installed_clients", lambda: [])
    monkeypatch.setattr("ontograph.setup_ux._can_use_tty_picker", lambda *, plain_text: False)
    monkeypatch.setattr("builtins.input", lambda _p="": "0")
    rc_cli = cli_main(["setup", "--plain-text", "--skip-handshake"])
    cli_out = capsys.readouterr().out
    assert rc_cli == 0, cli_out
    assert "CLI-only" in cli_out
    indexed_dbs2 = list(cache_root.rglob("index.db")) if cache_root.exists() else []
    assert indexed_dbs2 == []

    # Explicit `--workspace ~` is refused even when interactive.
    rc_explicit_home = cli_main(
        ["setup", "--workspace", str(home), "--plain-text", "--skip-handshake"]
    )
    err_out = capsys.readouterr()
    assert rc_explicit_home == 1
    assert "--workspace" in (err_out.out + err_out.err)


def test_m6_adapter_cache_dir_rejects_sensitive_and_system_dirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ontograph.intelligence.adapters import _resolve_safe_cache_dir

    env = _isolate_env(tmp_path, monkeypatch)
    ssh_dir = env["home"] / ".ssh"
    ssh_dir.mkdir(exist_ok=True)
    assert _resolve_safe_cache_dir(str(env["home"])) == (None, None, "")
    assert _resolve_safe_cache_dir(str(ssh_dir)) == (None, None, "")
    if Path("/etc").is_dir():
        assert _resolve_safe_cache_dir("/etc") == (None, None, "")
    good = _make_repo(env["home"] / "Code", "valid_app")
    cdir, ws_id, root_s = _resolve_safe_cache_dir(str(good))
    assert cdir is not None and ws_id and root_s == str(good.resolve())


def test_m14_publish_workflow_matches_pypi_trusted_publisher() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    wf_path = repo_root / ".github" / "workflows" / "publish.yml"
    assert wf_path.is_file()
    text = wf_path.read_text(encoding="utf-8")

    # Exact PyPI Trusted Publisher bindings:
    # Project=ontograph-mcp, Owner=itslokeshx, Repo=OntoGraph, Workflow=publish.yml, Env=pypi
    assert 'assert name == "ontograph-mcp"' in text
    assert "github.repository == 'itslokeshx/OntoGraph'" in text
    assert "name: pypi" in text
    assert "url: https://pypi.org/p/ontograph-mcp" in text
    assert "pypa/gh-action-pypi-publish@7245906fb61fa33a13554f9d5fb856fe61758086" in text
    assert "id-token: write" in text
    assert "attestations: true" in text
    assert "verify-metadata: true" in text
    assert "rm -f dist/.gitignore" in text

    # No static credentials/secrets anywhere; top-level permissions stay read-only.
    for forbidden in ("PYPI_API_TOKEN", "TWINE_PASSWORD", "password:", "__token__"):
        assert forbidden not in text
    top_section = text.split("jobs:", 1)[0]
    assert "id-token: write" not in top_section
    assert "contents: read" in top_section


def test_m9_windows_localappdata_temp_and_zero_inode_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ontograph.index.inventory import discover_inventory

    # Windows LOCALAPPDATA itself and non-Temp subdirs remain forbidden,
    # while subdirectories inside LOCALAPPDATA/Temp remain valid workspaces.
    local_app = tmp_path / "AppData" / "Local"
    temp_dir = local_app / "Temp"
    temp_repo = temp_dir / "pytest_repo"
    programs_dir = local_app / "Programs"
    for d in (temp_repo, programs_dir):
        d.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))
    monkeypatch.setenv("TEMP", str(temp_dir))
    monkeypatch.setenv("TMP", str(temp_dir))
    assert is_forbidden_workspace_root(local_app) is True
    assert is_forbidden_workspace_root(programs_dir) is True
    assert is_forbidden_workspace_root(temp_repo) is False

    # Multi-directory repository discovers all sibling subdirectories cleanly.
    ws = tmp_path / "multi_dir_repo"
    (ws / "backend").mkdir(parents=True)
    (ws / "frontend" / "src").mkdir(parents=True)
    (ws / "backend" / "orders.py").write_text(
        "def create_order():\n    return 1\n", encoding="utf-8"
    )
    (ws / "frontend" / "src" / "submit.ts").write_text(
        "export function submitOrder() { return 1; }\n", encoding="utf-8"
    )
    inv = discover_inventory(ws)
    indexed_paths = {e.path for e in inv.entries if e.status.value == "INDEXED"}
    assert "backend/orders.py" in indexed_paths
    assert "frontend/src/submit.ts" in indexed_paths
