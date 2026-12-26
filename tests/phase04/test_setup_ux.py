"""DX2/DX3 tests for `ontograph setup`, safe config merging, manifest & deep links."""

from __future__ import annotations

import json
import os
import shutil
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest

from ontograph.cli import main as cli_main
from ontograph.errors import WorkspaceSecurityError
from ontograph.mcp.client_configs import ALL_CLIENTS, generate_client_config, generate_deeplink
from ontograph.setup_ux import (
    _check_environment,
    _validate_workspace_path,
    apply_config_update,
    load_install_manifest,
    verify_stdio_handshake,
)

FIXTURE_WEB = Path(__file__).resolve().parents[1] / "fixtures" / "full_stack_web"


def _copy_fixture(tmp_path: Path, name: str) -> Path:
    dst = tmp_path / name
    shutil.copytree(FIXTURE_WEB, dst)
    return dst


def test_install_manifest_covers_all_clients_and_is_honest() -> None:
    manifest = load_install_manifest()
    assert manifest["schema_version"] == "ontograph-install-v1"
    assert manifest["pypi_published"] is True
    assert manifest["channel"] == "pypi"
    assert manifest["pypi_name_collision"]["name"] == "ontograph"
    client_ids = {row["id"] for row in manifest["clients"]}
    assert client_ids == set(ALL_CLIENTS)
    for row in manifest["clients"]:
        assert row["verification_status"] in (
            "VERIFIED",
            "PARTIALLY VERIFIED",
            "UNVERIFIED",
            "UNSUPPORTED",
        )
    # Never advertise unpublished PyPI install command inside platform install blocks.
    for plat in manifest["platforms"].values():
        assert 'uv tool install "ontograph[mcp]"' not in plat["install"]["recommended"]
        assert 'uv tool install "ontograph[mcp]"' not in plat["install"]["advanced"]


def test_antigravity_config_matches_agy_cli_and_deeplinks() -> None:
    out = generate_client_config("antigravity", "/tmp/demo_ws", bug_mode="light")
    assert out.target_path == "~/.gemini/config/mcp_config.json"
    parsed = json.loads(out.content)
    assert parsed["mcpServers"]["ontograph"]["disabled"] is False
    http_out = generate_client_config(
        "antigravity", "/tmp/demo_ws", transport="streamable-http", url="http://127.0.0.1:8765/mcp"
    )
    assert json.loads(http_out.content)["mcpServers"]["ontograph"]["serverUrl"].startswith(
        "http://127.0.0.1:8765"
    )
    vs_link = generate_deeplink("vscode", "/tmp/demo_ws")
    assert vs_link is not None and vs_link.startswith("vscode:mcp/install?")
    cur_link = generate_deeplink("cursor", "/tmp/demo_ws")
    assert cur_link is not None and cur_link.startswith(
        "cursor://anysphere.cursor-deeplink/mcp/install?"
    )
    assert generate_deeplink("opencode", "/tmp/demo_ws") is None
    assert generate_deeplink("antigravity", "/tmp/demo_ws") is None


def test_workspace_refuses_home_and_root() -> None:
    with pytest.raises(WorkspaceSecurityError):
        _validate_workspace_path(str(Path.home()))
    with pytest.raises(WorkspaceSecurityError):
        _validate_workspace_path("/")


def test_json_merge_idempotent_backup_and_disconnect(tmp_path: Path) -> None:
    ws = _copy_fixture(tmp_path, "proj merge")
    target = ws / ".vscode" / "mcp.json"
    target.parent.mkdir(parents=True)
    target.write_text(
        json.dumps({"servers": {"other": {"command": "echo", "args": ["ok"]}}, "inputs": []}),
        encoding="utf-8",
    )
    snippet = generate_client_config("vscode", ws, bug_mode="light").content
    res1 = apply_config_update(
        target=target,
        anchor_dir=ws,
        workspace_root=ws,
        fmt="json",
        root_key="servers",
        server_name="ontograph",
        snippet_text=snippet,
    )
    assert res1.action == "merged"
    assert res1.backup_path is not None and res1.backup_path.is_file()
    # Backup must live outside the target repository.
    assert not res1.backup_path.resolve().is_relative_to(ws.resolve())
    merged = json.loads(target.read_text(encoding="utf-8"))
    assert merged["servers"]["other"]["command"] == "echo"
    assert merged["inputs"] == []
    assert "ontograph" in merged["servers"]

    # Repeated run is idempotent.
    res2 = apply_config_update(
        target=target,
        anchor_dir=ws,
        workspace_root=ws,
        fmt="json",
        root_key="servers",
        server_name="ontograph",
        snippet_text=snippet,
    )
    assert res2.action == "unchanged"

    # Disconnect removes only `ontograph`.
    res3 = apply_config_update(
        target=target,
        anchor_dir=ws,
        workspace_root=ws,
        fmt="json",
        root_key="servers",
        server_name="ontograph",
        snippet_text="",
        disconnect=True,
    )
    assert res3.action == "removed"
    after = json.loads(target.read_text(encoding="utf-8"))
    assert "ontograph" not in after["servers"]
    assert after["servers"]["other"]["command"] == "echo"


def test_jsonc_comment_preserving_merge_disconnect_and_invalid_json_refused(
    tmp_path: Path,
) -> None:
    from ontograph.mcp.jsonc import parse_jsonc

    ws = _copy_fixture(tmp_path, "jsonc_proj")
    target = ws / ".cursor" / "mcp.json"
    target.parent.mkdir(parents=True)
    jsonc = (
        "// user top comment\n"
        "{\n"
        "  /* keep block comment */\n"
        '  "mcpServers": {\n'
        '    "keep": {"command": "x"}, // trailing comma kept\n'
        "  }\n"
        "}\n"
    )
    target.write_text(jsonc, encoding="utf-8")
    snippet = generate_client_config("cursor", ws, bug_mode="auto").content
    res = apply_config_update(
        target=target,
        anchor_dir=ws,
        workspace_root=ws,
        fmt="json",
        root_key="mcpServers",
        server_name="ontograph",
        snippet_text=snippet,
    )
    assert res.action == "merged"
    assert res.backup_path is not None and res.backup_path.is_file()
    updated = target.read_text(encoding="utf-8")
    assert "// user top comment" in updated
    assert "/* keep block comment */" in updated
    parsed = parse_jsonc(updated)
    assert parsed["mcpServers"]["keep"]["command"] == "x"
    assert "ontograph" in parsed["mcpServers"]

    res_repeat = apply_config_update(
        target=target,
        anchor_dir=ws,
        workspace_root=ws,
        fmt="json",
        root_key="mcpServers",
        server_name="ontograph",
        snippet_text=snippet,
    )
    assert res_repeat.action == "unchanged"

    res_disc = apply_config_update(
        target=target,
        anchor_dir=ws,
        workspace_root=ws,
        fmt="json",
        root_key="mcpServers",
        server_name="ontograph",
        snippet_text="",
        disconnect=True,
    )
    assert res_disc.action == "removed"
    after_txt = target.read_text(encoding="utf-8")
    assert "// user top comment" in after_txt
    after_parsed = parse_jsonc(after_txt)
    assert "ontograph" not in after_parsed["mcpServers"]
    assert after_parsed["mcpServers"]["keep"]["command"] == "x"

    target.write_text("{broken json", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        apply_config_update(
            target=target,
            anchor_dir=ws,
            workspace_root=ws,
            fmt="json",
            root_key="mcpServers",
            server_name="ontograph",
            snippet_text=snippet,
        )
    assert target.read_text(encoding="utf-8") == "{broken json"


def test_toml_merge_idempotent_and_disconnect(tmp_path: Path) -> None:
    ws = _copy_fixture(tmp_path, "codex_proj")
    target = ws / ".codex" / "config.toml"
    target.parent.mkdir(parents=True)
    target.write_text(
        'model = "o4-mini"\n\n[mcp_servers.other]\ncommand = "echo"\nargs = ["hi"]\n',
        encoding="utf-8",
    )
    snippet = generate_client_config("codex", ws, bug_mode="light").content
    r1 = apply_config_update(
        target=target,
        anchor_dir=ws,
        workspace_root=ws,
        fmt="toml",
        root_key="mcp_servers",
        server_name="ontograph",
        snippet_text=snippet,
    )
    assert r1.action == "merged"
    parsed = tomllib.loads(target.read_text(encoding="utf-8"))
    assert parsed["model"] == "o4-mini"
    assert parsed["mcp_servers"]["other"]["command"] == "echo"
    assert "ontograph" in parsed["mcp_servers"]

    r2 = apply_config_update(
        target=target,
        anchor_dir=ws,
        workspace_root=ws,
        fmt="toml",
        root_key="mcp_servers",
        server_name="ontograph",
        snippet_text=snippet,
    )
    assert r2.action == "unchanged"

    r3 = apply_config_update(
        target=target,
        anchor_dir=ws,
        workspace_root=ws,
        fmt="toml",
        root_key="mcp_servers",
        server_name="ontograph",
        snippet_text="",
        disconnect=True,
    )
    assert r3.action == "removed"
    after = tomllib.loads(target.read_text(encoding="utf-8"))
    assert "ontograph" not in after["mcp_servers"]
    assert after["mcp_servers"]["other"]["command"] == "echo"


def test_symlink_target_rejected_and_missing_uv_note(tmp_path: Path) -> None:
    ws = _copy_fixture(tmp_path, "sym_proj")
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    link = ws / ".vscode" / "mcp.json"
    link.parent.mkdir(parents=True)
    os.symlink(outside, link)
    snippet = generate_client_config("vscode", ws, bug_mode="light").content
    with pytest.raises(WorkspaceSecurityError):
        apply_config_update(
            target=link,
            anchor_dir=ws,
            workspace_root=ws,
            fmt="json",
            root_key="servers",
            server_name="ontograph",
            snippet_text=snippet,
        )
    with patch("ontograph.setup_ux.shutil.which", return_value=None):
        ok, notes = _check_environment()
        assert ok is True
        assert any("uv not found" in n for n in notes)


def test_setup_cli_end_to_end_unicode_spaces_dry_run_repair_disconnect(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache_root"))
    ws = _copy_fixture(tmp_path, "café project app")
    ws2 = _copy_fixture(tmp_path, "second repo")

    # Dry run creates no config and shows V2 defaults + planned IDE rules target.
    rc = cli_main(["setup", "--client", "vscode", "--workspace", str(ws), "--dry-run", "--json"])
    assert rc == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["ok"] is True and dry["dry_run"] is True
    assert dry["tool_profile"] == "compact" and dry["wire_format"] == "markdown"
    assert dry["rules_target"] is not None and dry["rules_install_requested"] is False
    assert not (ws / ".vscode" / "mcp.json").exists()

    # Non-interactive setup indexes, writes V2 compact+markdown config, verifies STDIO handshake.
    assert cli_main(["setup", "--client", "vscode", "--workspace", str(ws), "--yes", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["config_action"] == "created"
    assert out["handshake"]["tools_count"] == 3
    assert out["handshake"]["index_status"] == "OK"
    assert out["rules_action"] is None  # Never silently writes rules without explicit consent
    assert out["editor_connected"] is False
    assert out["elapsed_ms"] < 120_000.0

    # Explicit legacy full+json mode remains supported.
    hs_ok, hs_info = verify_stdio_handshake(ws, mode="light")
    assert hs_ok is True and hs_info["tools_count"] == 7

    # Repeated setup is idempotent.
    assert cli_main(["setup", "--client", "vscode", "--workspace", str(ws), "--yes", "--json"]) == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["config_action"] == "unchanged"

    # Second workspace stays isolated.
    rc2 = cli_main(["setup", "--client", "vscode", "--workspace", str(ws2), "--yes", "--json"])
    assert rc2 == 0
    out_ws2 = json.loads(capsys.readouterr().out)
    assert out_ws2["ok"] is True and out_ws2["config_target"] != out["config_target"]

    # Repair succeeds cleanly.
    rc_rep = cli_main(
        ["setup", "--client", "vscode", "--workspace", str(ws), "--repair", "--yes", "--json"]
    )
    assert rc_rep == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True

    # Disconnect removes only `ontograph`.
    rc_disc = cli_main(
        ["setup", "--client", "vscode", "--workspace", str(ws), "--disconnect", "--yes", "--json"]
    )
    assert rc_disc == 0
    disc = json.loads(capsys.readouterr().out)
    assert disc["ok"] is True and disc["action"] == "removed"

    # Interrupted input handled cleanly.
    with patch("builtins.input", side_effect=EOFError):
        assert cli_main(["setup", "--workspace", str(ws)]) == 1


def test_website_manifest_and_readme_stay_synced() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    src_manifest = (repo_root / "src/ontograph/data/install_manifest.json").read_text("utf-8")
    web_manifest = (repo_root / "website/src/data/install_manifest.json").read_text("utf-8")
    assert web_manifest == src_manifest
    readme = (repo_root / "README.md").read_text("utf-8")
    manifest = json.loads(src_manifest)
    assert manifest["wheel_filename"] in readme
    assert "ontograph setup" in readme
    assert manifest["version"] in readme

