"""Phase 5B tests: JSONC, client schemas, runtime/models, dynamic workspaces, install."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.cli import main as cli_main
from ontograph.errors import WorkspaceSecurityError
from ontograph.inference.contracts import ArtifactVerificationError
from ontograph.mcp.client_configs import generate_client_config, generate_deeplink
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_expand_context, handle_get_index_status, handle_locate_bug
from ontograph.mcp.jsonc import parse_jsonc, remove_jsonc_nested_entry, set_jsonc_nested_entry
from ontograph.mcp.schemas import ExpandContextArgs, IndexStatusArgs, LocateBugArgs
from ontograph.mcp.workspace_resolver import (
    WorkspaceResolutionError,
    WorkspaceStateRegistry,
    parse_file_uri,
    resolve_workspace_candidate,
)
from ontograph.runtime_manager import (
    inspect_runtime_status,
    install_ml_runtime,
    provision_local_model_bundle,
    verify_pinned_requirements,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_indexed_repo(root: Path, name: str, files: dict[str, str], cache_root: Path) -> Path:
    ws = root / name
    ws.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    os.environ["ONTOGRAPH_CACHE_DIR"] = str(cache_root)
    sync(ws, SyncOptions(policy=IndexPolicy(cochange_enabled=False)))
    return ws


def test_jsonc_nested_create_replace_and_remove_preserves_comments() -> None:
    raw = (
        "// global OpenCode config\n"
        "{\n"
        "  /* keep theme */\n"
        '  "theme": "dark",\n'
        "}\n"
    )
    merged, act1, _ = set_jsonc_nested_entry(
        raw,
        root_key="mcp.servers",
        server_name="ontograph",
        entry_value={"type": "local", "command": ["ontograph", "serve"]},
        schema_url="https://opencode.ai/config.json",
    )
    assert act1 == "merged"
    assert "// global OpenCode config" in merged
    assert "/* keep theme */" in merged
    obj = parse_jsonc(merged)
    assert obj["theme"] == "dark"
    assert obj["$schema"] == "https://opencode.ai/config.json"
    assert obj["mcp"]["servers"]["ontograph"]["command"] == ["ontograph", "serve"]

    replaced, act2, _ = set_jsonc_nested_entry(
        merged,
        root_key="mcp.servers",
        server_name="ontograph",
        entry_value={"type": "local", "command": ["ontograph", "serve", "--workspace", "auto"]},
    )
    assert act2 == "merged"
    assert parse_jsonc(replaced)["mcp"]["servers"]["ontograph"]["command"][-1] == "auto"

    removed, act3, _ = remove_jsonc_nested_entry(
        replaced, root_key="mcp.servers", server_name="ontograph"
    )
    assert act3 == "removed"
    assert "// global OpenCode config" in removed
    assert "ontograph" not in parse_jsonc(removed)["mcp"]["servers"]

    with pytest.raises(json.JSONDecodeError):
        set_jsonc_nested_entry(
            "{ /* unterminated",
            root_key="mcpServers",
            server_name="ontograph",
            entry_value={},
        )


def test_client_schemas_official_fixes_and_dynamic_variables(tmp_path: Path) -> None:
    gem_http = generate_client_config(
        "gemini-cli",
        tmp_path,
        transport="streamable-http",
        url="http://127.0.0.1:8765/mcp",
    )
    gem_obj = json.loads(gem_http.content)
    assert gem_obj["mcpServers"]["ontograph"]["httpUrl"] == "http://127.0.0.1:8765/mcp"
    assert "url" not in gem_obj["mcpServers"]["ontograph"]

    devin_stdio = generate_client_config("devin", tmp_path)
    assert devin_stdio.target_path == ".devin/mcp_config.local.json"

    vs_dyn = generate_client_config("vscode", tmp_path, dynamic_workspace=True)
    assert "${workspaceFolder}" in json.loads(vs_dyn.content)["servers"]["ontograph"]["args"]

    cur_dyn = generate_client_config("cursor", tmp_path, dynamic_workspace=True)
    assert "${workspaceFolder}" in json.loads(cur_dyn.content)["mcpServers"]["ontograph"]["args"]

    cc_dyn = generate_client_config("claude-code", tmp_path, dynamic_workspace=True)
    cc_args = json.loads(cc_dyn.content)["mcpServers"]["ontograph"]["args"]
    assert "${CLAUDE_PROJECT_DIR:-.}" in cc_args

    oc_proj = generate_client_config("opencode", tmp_path, dynamic_workspace=True, scope="project")
    assert "." in json.loads(oc_proj.content)["mcp"]["servers"]["ontograph"]["command"]

    oc_glob = generate_client_config(
        "opencode",
        tmp_path,
        dynamic_workspace=True,
        scope="global",
        allowed_roots=(str(tmp_path),),
    )
    oc_cmd = json.loads(oc_glob.content)["mcp"]["servers"]["ontograph"]["command"]
    assert "auto" in oc_cmd and "--allowed-root" in oc_cmd

    vs_dl = generate_deeplink("vscode", tmp_path, dynamic_workspace=True)
    assert vs_dl is not None and "workspaceFolder" in vs_dl


def test_runtime_manager_status_pins_and_local_provisioning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ok_req, specs, errs = verify_pinned_requirements(REPO_ROOT / "requirements-ml-cpu.txt")
    assert ok_req is True and len(specs) >= 3 and not errs

    bad_req = tmp_path / "bad_req.txt"
    bad_req.write_text("torch>=2.0\nhttps://evil.invalid/pkg.whl\n", encoding="utf-8")
    ok_bad, _specs_b, errs_b = verify_pinned_requirements(bad_req)
    assert ok_bad is False and len(errs_b) >= 2
    assert any("Line 1" in e for e in errs_b) and any("Line 2" in e for e in errs_b)

    status = inspect_runtime_status(model_root=tmp_path / "no_models")
    assert status["default_bug_mode"] == "auto"
    assert status["auto_download_allowed"] is False
    for rk in ("light_c1", "lgb_tuned", "compact_gnn"):
        row = status["rankers"][rk]
        for key in ("runtime_installed", "bundle_present", "bundle_verified", "loaded", "active"):
            assert key in row

    dry_ml = install_ml_runtime(
        "ml-cpu",
        install_root=tmp_path / "inst",
        requirements_path=REPO_ROOT / "requirements-ml-cpu.txt",
        dry_run=True,
    )
    assert dry_ml["ok"] is True and dry_ml["sudo_required"] is False
    assert dry_ml["model_weights_downloaded"] is False

    # Reject remote URLs and corrupt/symlink model bundles.
    with pytest.raises(WorkspaceSecurityError):
        provision_local_model_bundle(
            Path("https://example.com/model"), kind="compact_gnn", models_root=tmp_path / "m"
        )
    bad_bundle = tmp_path / "bad_gnn"
    bad_bundle.mkdir()
    (bad_bundle / "gnn_config.json").write_text("{corrupt", encoding="utf-8")
    with pytest.raises(ArtifactVerificationError):
        provision_local_model_bundle(bad_bundle, kind="compact_gnn", models_root=tmp_path / "m")

    sym_dir = tmp_path / "sym_gnn"
    os.symlink(bad_bundle, sym_dir)
    with pytest.raises(WorkspaceSecurityError):
        provision_local_model_bundle(sym_dir, kind="compact_gnn", models_root=tmp_path / "m")

    # Provision a real local verified bundle if present in repo artifacts/.
    real_gnn = REPO_ROOT / "artifacts" / "models" / "compact_typed_s42_full_v1"
    if real_gnn.is_dir():
        dest_models = tmp_path / "models_out"
        prov = provision_local_model_bundle(
            real_gnn, kind="compact_gnn", models_root=dest_models
        )
        assert prov["ok"] is True and prov["action"] == "provisioned"
        assert (dest_models / "compact_typed_s42_full_v1").is_dir()
        st_after = inspect_runtime_status(model_root=dest_models)
        assert st_after["rankers"]["compact_gnn"]["bundle_present"] is True
        assert st_after["rankers"]["compact_gnn"]["bundle_verified"] is True

    assert cli_main(["runtime", "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["schema_version"] == "ontograph-runtime-v1"
    assert cli_main(["runtime", "verify", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_dynamic_workspace_resolution_boundaries_and_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_root = tmp_path / "cache"
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cache_root))
    allowed = tmp_path / "projects"
    ws_a = _make_indexed_repo(
        allowed, "proj_a", {"alpha.py": "def fn_a():\n    return 1\n"}, cache_root
    )
    ws_b = _make_indexed_repo(
        allowed, "proj_b", {"beta.py": "def fn_b():\n    return 2\n"}, cache_root
    )
    outside = _make_indexed_repo(tmp_path, "outside", {"ext.py": "x = 1\n"}, cache_root)

    # Monorepo subdir resolves up to nearest .git; nested repo stops at nested .git.
    (ws_a / ".git").mkdir()
    sub_pkg = ws_a / "packages" / "api"
    sub_pkg.mkdir(parents=True)
    nested = ws_a / "vendor" / "nested_repo"
    (nested / ".git").mkdir(parents=True)

    r_mono = resolve_workspace_candidate(
        explicit_workspace="auto", allowed_roots=(allowed,), env={}, cwd=sub_pkg
    )
    assert r_mono.root == ws_a.resolve() and r_mono.repo_root_adjusted is True

    r_nested = resolve_workspace_candidate(
        explicit_workspace="auto", allowed_roots=(allowed,), env={}, cwd=nested
    )
    assert r_nested.root == nested.resolve() and r_nested.repo_root_adjusted is False

    # Env var & explicit pinned behavior.
    r_env = resolve_workspace_candidate(
        explicit_workspace="auto",
        allowed_roots=(allowed,),
        env={"CLAUDE_PROJECT_DIR": str(ws_b)},
        cwd=ws_a,
    )
    assert r_env.root == ws_b.resolve() and r_env.source == "env:CLAUDE_PROJECT_DIR"

    r_pin = resolve_workspace_candidate(
        explicit_workspace=ws_a,
        allowed_roots=(allowed,),
        env={"ONTOGRAPH_WORKSPACE": str(ws_b)},
        cwd=ws_b,
    )
    assert r_pin.root == ws_a.resolve() and r_pin.source == "explicit"

    # Rejects remote URIs, query params, $HOME, /, outside allowed-root, symlink escape.
    for bad_uri in ("https://example.com/repo", "file://evil-host/tmp", "file:///tmp?x=1"):
        with pytest.raises(WorkspaceResolutionError):
            parse_file_uri(bad_uri)

    with pytest.raises(WorkspaceResolutionError) as exc_home:
        resolve_workspace_candidate(explicit_workspace="auto", env={}, cwd=Path.home())
    assert exc_home.value.code == "WORKSPACE_UNAUTHORIZED"

    with pytest.raises(WorkspaceResolutionError) as exc_out:
        resolve_workspace_candidate(
            explicit_workspace="auto", allowed_roots=(allowed,), env={}, cwd=outside
        )
    assert exc_out.value.code == "WORKSPACE_UNAUTHORIZED"

    sym_escape = allowed / "escape_link"
    os.symlink(outside, sym_escape)
    with pytest.raises(WorkspaceResolutionError):
        resolve_workspace_candidate(
            explicit_workspace="auto", allowed_roots=(allowed,), env={}, cwd=sym_escape
        )

    # Multi-root ambiguous vs sole-indexed disambiguation.
    unindexed = allowed / "unindexed_c"
    unindexed.mkdir()
    with pytest.raises(WorkspaceResolutionError) as exc_amb:
        resolve_workspace_candidate(
            explicit_workspace="auto",
            allowed_roots=(allowed,),
            env={},
            roots_uris=(ws_a.as_uri(), ws_b.as_uri()),
            cache_dir_override=None,
        )
    assert exc_amb.value.code == "AMBIGUOUS_WORKSPACE"

    r_sole = resolve_workspace_candidate(
        explicit_workspace="auto",
        allowed_roots=(allowed,),
        env={},
        roots_uris=(ws_a.as_uri(), unindexed.as_uri()),
    )
    assert r_sole.root == ws_a.resolve()

    # Dynamic workspace forbidden on Streamable HTTP.
    with pytest.raises(WorkspaceSecurityError):
        MCPServerConfig(workspace=ws_a, dynamic_workspace=True, transport="streamable-http")

    # Isolated simultaneous registry states (no cross-repo handle leakage).
    tmpl = MCPServerConfig(
        workspace=ws_a, dynamic_workspace=True, allowed_roots=(allowed,), default_bug_mode="light"
    )
    reg = WorkspaceStateRegistry(tmpl, max_workspaces=4)
    try:
        st_a = reg.get_or_create(ws_a)
        st_b = reg.get_or_create(ws_b)
        assert st_a.workspace_id != st_b.workspace_id
        lb_a = json.loads(
            handle_locate_bug(st_a, LocateBugArgs(query="fn_a", mode="light")).content[0].text
        )
        tok_a = lb_a["cont"][0]
        cross = handle_expand_context(st_b, ExpandContextArgs(handle=tok_a))
        assert cross.is_error is True
        st_a_idx = json.loads(handle_get_index_status(st_a, IndexStatusArgs()).content[0].text)
        st_b_idx = json.loads(handle_get_index_status(st_b, IndexStatusArgs()).content[0].text)
        assert st_a_idx["ws"] != st_b_idx["ws"]
    finally:
        reg.close_all()


def test_install_script_dry_run_fresh_repeat_and_recovery(tmp_path: Path) -> None:
    script = REPO_ROOT / "scripts" / "install.sh"
    prefix = tmp_path / "ontograph_home"
    bin_dir = tmp_path / "bin"

    dry = subprocess.run(
        [str(script), "--dry-run", "--prefix", str(prefix), "--bin-dir", str(bin_dir)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "dry-run" in dry.stdout and not prefix.exists()

    # Build/install from local checkout into isolated prefix/bin (zero sudo, zero global edits).
    r1 = subprocess.run(
        [str(script), "--prefix", str(prefix), "--bin-dir", str(bin_dir), "--no-setup-hint"],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    exe = bin_dir / "ontograph"
    assert exe.is_file() and os.access(exe, os.X_OK)
    assert "Installed OntoGraph" in r1.stdout

    # Repeat install is idempotent.
    subprocess.run(
        [str(script), "--prefix", str(prefix), "--bin-dir", str(bin_dir), "--no-setup-hint"],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )

    # Simulate interrupted install recovery with stale staging dir + venv.prev fallback.
    shutil.move(str(prefix / "venv"), str(prefix / "venv.prev"))
    (prefix / "venv.staging").mkdir()
    (prefix / "venv.staging" / "partial").write_text("junk", encoding="utf-8")
    (prefix / ".install_state.json").write_text(
        json.dumps({"status": "staging", "tier": "light"}), encoding="utf-8"
    )
    r_rec = subprocess.run(
        [str(script), "--prefix", str(prefix), "--bin-dir", str(bin_dir), "--no-setup-hint"],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    assert "Recovering from prior interrupted install" in r_rec.stdout
    assert not (prefix / "venv.staging").exists()
    assert not (prefix / "venv.prev").exists()

    ver = subprocess.run(
        [str(script), "--verify-only", "--prefix", str(prefix), "--bin-dir", str(bin_dir)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "OntoGraph Doctor: OK" in ver.stdout
