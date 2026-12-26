"""Phase H: Universal Agent Integration, Interactive Setup UX & Adapter Tests."""

from __future__ import annotations

import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from ontograph.cli import main as cli_main
from ontograph.errors import WorkspaceSecurityError
from ontograph.intelligence.adapters import (
    ADAPTER_MANAGED_MARKER,
    HOST_CAPABILITIES,
    InstallOwnershipRegistry,
    classify_tool_eligibility,
    detect_coexisting_adapters,
    handle_hook_stdin,
    process_adapter_tool_result,
    render_opencode_plugin_js,
)
from ontograph.intelligence.terminal import StreamingTerminalCompressor
from ontograph.mcp.client_configs import ALL_CLIENTS, generate_client_config
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.workspace_resolver import (
    WorkspaceResolutionError,
    WorkspaceStateRegistry,
    resolve_workspace_candidate,
)
from ontograph.setup_ux import (
    _prompt_clients,
    _prompt_workspace_scope,
    apply_native_adapter_update,
    detect_installed_clients,
)

FIXTURE_WEB = Path(__file__).resolve().parents[1] / "fixtures" / "full_stack_web"


def _copy_repo(tmp_path: Path, name: str) -> Path:
    dst = tmp_path / name
    shutil.copytree(FIXTURE_WEB, dst)
    return dst


# ---------------------------------------------------------------------------
# H.1 & H.7: Client Detection, Interactive Plain-Text Picker & Consent
# ---------------------------------------------------------------------------


def test_h1_capability_matrix_covers_all_13_clients_and_detection(tmp_path: Path) -> None:
    assert set(HOST_CAPABILITIES.keys()) == set(ALL_CLIENTS)
    for cid in ALL_CLIENTS:
        cap = HOST_CAPABILITIES[cid]
        assert cap.tier in (1, 2, 3)
        assert cap.mcp_supported is True
        if cap.native_hook_supported:
            assert cap.tier == 1
        else:
            assert cap.native_hook_mechanism.startswith("unsupported:")

    def _fake_which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in ("opencode", "agy", "code") else None

    with (
        patch("ontograph.setup_ux.shutil.which", side_effect=_fake_which),
        patch.object(Path, "exists", return_value=False),
        patch.object(Path, "is_dir", return_value=False),
    ):
        det = detect_installed_clients()
    det_by_id = {d["id"]: d for d in det}
    assert {"opencode", "antigravity", "vscode"} <= set(det_by_id)
    assert det_by_id["opencode"]["tier"] == 1
    assert det_by_id["opencode"]["native_hook_supported"] is True
    assert det_by_id["antigravity"]["tier"] == 2
    assert det_by_id["antigravity"]["native_hook_supported"] is False


def test_h7_interactive_plain_text_selection_no_client_fallback_and_consent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache"))
    ws = _copy_repo(tmp_path, "proj_ux")

    # 1 detected -> Enter confirms recommended client.
    single = [{"id": "opencode", "label": "OpenCode", "reason": "binary:opencode"}]
    with patch("builtins.input", return_value=""):
        assert _prompt_clients(single, plain_text=True) == ["opencode"]

    # Multiple detected -> comma-separated numbers select multiple clients.
    multi = [
        {"id": "opencode", "label": "OpenCode", "reason": "binary:opencode"},
        {"id": "vscode", "label": "VS Code", "reason": "binary:code"},
    ]
    with patch("builtins.input", return_value="2,4"):
        assert _prompt_clients(multi, plain_text=True) == ["vscode", "opencode"]
    with patch("builtins.input", return_value="all"):
        assert _prompt_clients(multi, plain_text=True) == ["opencode", "vscode"]

    # 0 detected -> Enter chooses CLI-only fallback without writing absent client configs.
    with patch("builtins.input", return_value="cli"):
        assert _prompt_clients([], plain_text=True) == []

    # Interactive CLI-only fallback indexes workspace cleanly without writing IDE files.
    with (
        patch("ontograph.setup_ux.detect_installed_clients", return_value=[]),
        patch("builtins.input", return_value="cli"),
    ):
        rc_cli = cli_main(["setup", "--workspace", str(ws), "--plain-text"])
    assert rc_cli == 0
    assert not (ws / ".vscode" / "mcp.json").exists()
    assert not (ws / "opencode.json").exists()
    capsys.readouterr()

    # Non-interactive JSON without --client fails cleanly.
    rc_err = cli_main(["setup", "--workspace", str(ws), "--json"])
    assert rc_err == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False

    # Workspace scope prompt: option 2 authorizes parent directory; refuses home/root in option 3.
    projects_dir = tmp_path / "Projects"
    repo_a = projects_dir / "ecommerce"
    repo_a.mkdir(parents=True)
    with patch("builtins.input", return_value="2"):
        dyn, roots, sc = _prompt_workspace_scope(repo_a)
    assert dyn is True and roots == (str(projects_dir),) and sc == "global"

    for bad in (str(Path.home()), "/"):
        with (
            patch("builtins.input", side_effect=["3", bad]),
            pytest.raises(WorkspaceSecurityError),
        ):
            _prompt_workspace_scope(repo_a)


# ---------------------------------------------------------------------------
# H.10: All 13 Clients, Transactional Config/Adapter/Rules, Rollback & Ownership
# ---------------------------------------------------------------------------


def test_h10_all_clients_transactional_adapters_idempotency_rollback_and_ownership(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_root = tmp_path / "cache"
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cache_root))
    ws = _copy_repo(tmp_path, "proj_tx")

    # Seed pre-existing unrelated configs, JSONC comments, unrelated hooks, and unrelated rules.
    (ws / ".claude").mkdir(parents=True)
    claude_settings = ws / ".claude" / "settings.json"
    claude_settings.write_text(
        json.dumps(
            {
                "apiKeyHelper": "keep-my-key-helper",
                "permissions": {"allow": ["Read"]},
                "hooks": {
                    "PostToolUse": [
                        {
                            "matcher": "Edit",
                            "hooks": [{"type": "command", "command": "./fmt.sh"}],
                        }
                    ]
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (ws / "opencode.json").write_text(
        '// user comment preserved\n{\n  "mcp": {\n    "servers": {\n'
        '      "other_mcp": { "type": "local", "command": ["echo", "ok"] }\n'
        "    }\n  }\n}\n",
        encoding="utf-8",
    )
    (ws / "CLAUDE.md").write_text("# Team Guidelines\nKeep tests fast.\n", encoding="utf-8")

    # Install Tier 1 clients (opencode, claude-code, devin) + Tier 2 (vscode, codex) in one setup.
    rc = cli_main(
        [
            "setup",
            "--client",
            "opencode,claude-code,devin,vscode",
            "--workspace",
            str(ws),
            "--scope",
            "project",
            "--install-rules",
            "--yes",
            "--json",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["hook_installed"] is True  # primary is opencode (Tier 1)
    assert set(out["native_adapters_installed"]) == {"opencode", "claude-code", "devin"}

    # Verify JSONC comment + unrelated server preserved in opencode.json.
    oc_raw = (ws / "opencode.json").read_text(encoding="utf-8")
    assert "// user comment preserved" in oc_raw
    assert "other_mcp" in oc_raw and "ontograph" in oc_raw

    # Verify OpenCode managed plugin created with marker.
    oc_plugin = ws / ".opencode" / "plugins" / "ontograph.js"
    assert oc_plugin.is_file()
    assert ADAPTER_MANAGED_MARKER in oc_plugin.read_text(encoding="utf-8")

    # Verify Claude Code hook merged preserving unrelated hook, apiKeyHelper & permissions.
    cc_obj = json.loads(claude_settings.read_text(encoding="utf-8"))
    assert cc_obj["apiKeyHelper"] == "keep-my-key-helper"
    assert cc_obj["permissions"] == {"allow": ["Read"]}
    assert len(cc_obj["hooks"]["PostToolUse"]) == 2
    assert any("fmt.sh" in str(g) for g in cc_obj["hooks"]["PostToolUse"])
    assert any("hook --client claude-code" in str(g) for g in cc_obj["hooks"]["PostToolUse"])

    # Verify Devin hook created.
    devin_hook = ws / ".devin" / "hooks.v1.json"
    assert devin_hook.is_file()
    assert "hook --client devin" in devin_hook.read_text(encoding="utf-8")

    # Verify ownership registry recorded managed entries outside repo.
    reg = InstallOwnershipRegistry()
    assert reg.path.is_file()
    assert len(reg.load()["entries"]) >= 4

    # Idempotency: second setup run makes zero duplicate hooks/servers/rules.
    rc2 = cli_main(
        [
            "setup",
            "--client",
            "opencode,claude-code,devin,vscode",
            "--workspace",
            str(ws),
            "--scope",
            "project",
            "--install-rules",
            "--yes",
            "--json",
        ]
    )
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert all(c["config_action"] == "unchanged" for c in out2["clients"])
    assert len(json.loads(claude_settings.read_text())["hooks"]["PostToolUse"]) == 2

    # Coexistence detection detects third-party plugin non-destructively.
    third_party = ws / ".opencode" / "plugins" / "rtk-helper.js"
    third_party.write_text("// user third-party plugin\n", encoding="utf-8")
    coexist = detect_coexisting_adapters("opencode", ws)
    assert any("rtk-helper.js" in n for n in coexist)

    # Disconnect removes ONLY OntoGraph-owned MCP entries, adapters, and rules blocks.
    rc_d = cli_main(
        [
            "setup",
            "--client",
            "opencode,claude-code,devin,vscode",
            "--workspace",
            str(ws),
            "--scope",
            "project",
            "--disconnect",
            "--yes",
            "--json",
        ]
    )
    assert rc_d == 0
    assert not oc_plugin.exists()
    assert third_party.is_file()  # Third-party plugin untouched!
    cc_after = json.loads(claude_settings.read_text(encoding="utf-8"))
    assert cc_after["apiKeyHelper"] == "keep-my-key-helper"
    assert len(cc_after["hooks"]["PostToolUse"]) == 1
    assert "fmt.sh" in str(cc_after["hooks"]["PostToolUse"][0])
    # User text in CLAUDE.md preserved while OntoGraph block removed!
    claude_md_after = (ws / "CLAUDE.md").read_text(encoding="utf-8")
    assert "# Team Guidelines" in claude_md_after
    assert "ontograph:rules:start" not in claude_md_after

    # Refuses removing an unmanaged plugin lacking ADAPTER_MANAGED_MARKER.
    oc_plugin.write_text("// custom user plugin without ontograph marker\n", encoding="utf-8")
    unmanaged_res = apply_native_adapter_update(
        client="opencode",
        target=oc_plugin,
        anchor_dir=ws,
        workspace_root=ws,
        disconnect=True,
    )
    assert unmanaged_res.action == "manual"
    assert oc_plugin.is_file()

    # Validate global VS Code config uses mcpServers while project uses servers, and all 13 clients.
    vs_proj = json.loads(generate_client_config("vscode", ws, scope="project").content)
    vs_glob = json.loads(generate_client_config("vscode", ws, scope="global").content)
    assert "servers" in vs_proj and "mcpServers" in vs_glob
    for cid in ALL_CLIENTS:
        assert generate_client_config(cid, ws).content.strip()


# ---------------------------------------------------------------------------
# H.8 & H.9: Parent-Directory Auth, Auto-Switching, Symlink Escape & Status
# ---------------------------------------------------------------------------


def test_h8_h9_parent_dir_auth_auto_switch_isolation_and_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_root = tmp_path / "cache"
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cache_root))

    projects = tmp_path / "Projects"
    ecom = projects / "ecommerce"
    portf = projects / "portfolio"
    outside = tmp_path / "OutsideSecretRepo"
    for d in (ecom, portf, outside):
        (d / ".git").mkdir(parents=True)
        (d / "main.py").write_text(f"REPO = {d.name!r}\n", encoding="utf-8")

    # Symlink inside authorized parent pointing outside MUST be rejected.
    escape_link = projects / "symlink_escape"
    escape_link.symlink_to(outside)

    # Nested git repo inside monorepo resolves to its own nearest .git.
    nested = ecom / "services" / "nested_subrepo"
    (nested / ".git").mkdir(parents=True)
    (nested / "svc.py").write_text("X = 1\n", encoding="utf-8")

    # Authorize `Projects/` once: both `ecommerce` and `portfolio` resolve & get SEPARATE indexes.
    r_ecom = resolve_workspace_candidate(
        explicit_workspace="auto", allowed_roots=(projects,), env={}, cwd=ecom
    )
    r_port = resolve_workspace_candidate(
        explicit_workspace="auto", allowed_roots=(projects,), env={}, cwd=portf
    )
    r_nest = resolve_workspace_candidate(
        explicit_workspace="auto", allowed_roots=(projects,), env={}, cwd=nested
    )
    assert r_ecom.root == ecom.resolve()
    assert r_port.root == portf.resolve()
    assert r_nest.root == nested.resolve()

    # Unauthorized repo and env var pointing outside --allowed-root MUST be rejected.
    with pytest.raises(WorkspaceResolutionError) as e_out:
        resolve_workspace_candidate(
            explicit_workspace="auto",
            allowed_roots=(projects,),
            env={"ONTOGRAPH_WORKSPACE": str(outside)},
            cwd=ecom,
        )
    assert e_out.value.code == "WORKSPACE_UNAUTHORIZED"

    with pytest.raises(WorkspaceResolutionError) as e_sym:
        resolve_workspace_candidate(
            explicit_workspace="auto", allowed_roots=(projects,), env={}, cwd=escape_link
        )
    assert e_sym.value.code == "WORKSPACE_UNAUTHORIZED"

    # WorkspaceStateRegistry refuses indexing the parent Projects/ folder itself & isolates caches!
    tmpl = MCPServerConfig(
        workspace="auto",
        dynamic_workspace=True,
        allowed_roots=(projects,),
        cache_dir=cache_root,
        auto_index=False,
        live_sync=False,
    )
    reg = WorkspaceStateRegistry(tmpl)
    try:
        with pytest.raises(WorkspaceResolutionError):
            reg.get_or_create(projects)
        st_e = reg.get_or_create(ecom)
        st_p = reg.get_or_create(portf)
        assert st_e.workspace_id != st_p.workspace_id
        assert st_e.config.cache_dir != st_p.config.cache_dir
    finally:
        reg.close_all()

    # `ontograph status` reports honest normalized lifecycle states (`not_indexed` -> `ready`).
    assert cli_main(["status", "--workspace", str(ecom), "--json"]) == 0
    st0 = json.loads(capsys.readouterr().out)
    assert st0["state"] == "not_indexed" and st0["progress_pct"] is None

    assert cli_main(["index", str(ecom)]) == 0
    capsys.readouterr()
    assert cli_main(["status", "--workspace", str(ecom), "--json"]) == 0
    st1 = json.loads(capsys.readouterr().out)
    assert st1["state"] == "ready" and st1["files_indexed"] >= 1


# ---------------------------------------------------------------------------
# H.3, H.4, H.5, H.6: Eligibility, Short-Output Redaction, Split Secrets & Hooks
# ---------------------------------------------------------------------------


def test_h3_h6_eligibility_short_secret_split_boundary_and_hook_contracts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_root = tmp_path / "cache"
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cache_root))
    ws = tmp_path / "ws"
    ws.mkdir()

    # 1. Non-terminal tools (read/edit/write/MCP) are never compressed.
    for tool in ("read", "read_file", "edit", "write", "patch", "mcp__ontograph__locate_bug"):
        d = classify_tool_eligibility(tool_name=tool, command="", output_bytes=b"x" * 5000)
        assert d.eligible is False and d.reason == "non_terminal_tool"

    # 2. Double-compression prevention: trusted metadata & wrapper commands skipped,
    #    but untrusted stdout spoofing `# Compressed Output` is NOT blindly trusted!
    d_meta = classify_tool_eligibility(
        tool_name="shell",
        command="pytest",
        output_bytes=b"x" * 5000,
        metadata={"ontograph_compressed": True},
    )
    assert d_meta.eligible is False and d_meta.reason == "already_compressed_metadata"

    skip_cmds = (
        "ontograph run -- pytest",
        "rtk pytest",
        "git format-patch -1",
        "git status --porcelain",
        "vim foo.py",
    )
    for wrapped in skip_cmds:
        dw = classify_tool_eligibility(tool_name="shell", command=wrapped, output_bytes=b"x" * 5000)
        assert dw.eligible is False

    # Spoofed header inside untrusted output still runs through compressor!
    spoof = "# Compressed Output (fake)\n" + ("INFO noise line\n" * 200)
    r_spoof = process_adapter_tool_result(
        client="opencode",
        tool_name="shell",
        command="python app.py",
        output_text=spoof,
        workspace_dir=str(ws),
    )
    assert r_spoof["modified"] is True and r_spoof["bypassed"] is False

    # 3. H.3 Short-output security: benign stays byte-identical, typed params untouched,
    #    real secrets & typed credential assignments REDACTED even below 2,048 B!
    r_benign = process_adapter_tool_result(
        client="opencode",
        tool_name="shell",
        command="python check.py",
        output_text=(
            "def auth(token: str, secret: str, password: string) -> bool:\n    return True\n"
        ),
        workspace_dir=str(ws),
    )
    assert r_benign["modified"] is False
    assert r_benign["byte_identical"] is True
    assert r_benign["redacted"] is False

    r_ssec = process_adapter_tool_result(
        client="opencode",
        tool_name="shell",
        command="env",
        output_text=(
            'DB_PASSWORD: str = "prod_secret_99"\n'
            "OPENAI_API_KEY=sk-proj-SHORT1234567890123456\n"
        ),
        workspace_dir=str(ws),
    )
    assert r_ssec["modified"] is True
    assert r_ssec["redacted"] is True
    assert r_ssec["byte_identical"] is False
    assert "prod_secret_99" not in r_ssec["output"]
    assert "sk-proj-SHORT1234567890123456" not in r_ssec["output"]

    # 4. H.3 Credentials split across streaming feed() chunk boundaries (single-line + PEM block).
    comp = StreamingTerminalCompressor(max_bytes=4096, force_compress=True)
    comp.feed(b"ERROR leak OPENAI_API_KEY=sk-proj-SPLIT")
    comp.feed(b"BOUNDARY9876543210XYZ\n")
    comp.feed(b"-----BEGIN RSA PRI")
    comp.feed(b"VATE KEY-----\nMIIEowIBAAKCAQEA_SUPER_SECRET_PEM_BODY\n")
    comp.feed(b"-----END RSA PRIVATE KEY-----\n")
    res_sp = comp.finish(exit_code=1)
    assert "SPLITBOUNDARY9876543210XYZ" not in res_sp.markdown
    assert "MIIEowIBAAKCAQEA_SUPER_SECRET_PEM_BODY" not in res_sp.markdown
    assert res_sp.redacted_count >= 2

    # 5. Unauthorized / missing workspace discloses recovery unavailable (no dead handle!).
    big_txt = "\n".join(f"INFO tick {i} " + "a" * 40 for i in range(100)) + "\nERROR HTTP 503\n"
    r_no_ws = process_adapter_tool_result(
        client="opencode",
        tool_name="shell",
        command="pytest",
        output_text=big_txt,
        workspace_dir=str(Path.home()),
    )
    assert r_no_ws["recovery_handle"] is None
    assert "Recovery unavailable" in r_no_ws["output"]

    # 6. Claude Code & Devin PostToolUse hook JSON contracts.
    for cid in ("claude-code", "devin"):
        cc_in = json.dumps(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "pytest"},
                "tool_response": {"stdout": big_txt, "exitCode": 1},
                "cwd": str(ws),
                "session_id": "ses_cc_1",
            }
        )
        cc_out = handle_hook_stdin(cid, cc_in)
        hso = cc_out.get("hookSpecificOutput", {})
        assert hso.get("hookEventName") == "PostToolUse"
        assert "HTTP 503" in hso.get("updatedToolOutput", "")
        # Benign short input returns {} (no replacement).
        cc_short = handle_hook_stdin(
            cid,
            json.dumps(
                {
                    "tool_name": "Bash",
                    "tool_input": {"command": "echo ok"},
                    "tool_response": {"stdout": "ok\n", "exitCode": 0},
                    "cwd": str(ws),
                }
            ),
        )
        assert cc_short == {}

    assert "torch" not in sys.modules


# ---------------------------------------------------------------------------
# H.12: Live OpenCode Model-Facing Output Replacement Verification
# ---------------------------------------------------------------------------


def test_h12_opencode_live_model_delivery_replacement(tmp_path: Path) -> None:
    if shutil.which("opencode") is None:
        pytest.skip("opencode binary not installed on this machine")

    og_bin = str(Path(sys.executable).with_name("ontograph"))
    if not Path(og_bin).is_file():
        og_bin = shutil.which("ontograph") or ""
    if not og_bin:
        pytest.skip("ontograph executable not found alongside active Python")

    ws = tmp_path / "oc_ws"
    ws.mkdir()
    cache_root = tmp_path / "og_cache"
    counter_f = tmp_path / "cnt.txt"
    counter_f.write_text("0", encoding="utf-8")
    test_py = tmp_path / "emit_noisy.py"
    test_py.write_text(
        f"""from pathlib import Path
import sys
p = Path({str(counter_f)!r})
p.write_text(str(int(p.read_text()) + 1))
for i in range(280):
    if i == 140:
        print("tests/test_140.py::test_mid PASSED UNIQUE_NOISE_MARKER_5521")
    else:
        print(f"tests/test_{{i}}.py::test_pass PASSED")
print("FAILED tests/test_a.py - AssertionError: expected 8000, got 9980")
print("2026-01-01T10:01:00Z ERROR req_id=1 HTTP 503 service unavailable")
sys.exit(2)
""",
        encoding="utf-8",
    )

    xdg_cfg = tmp_path / "xdg_cfg"
    (xdg_cfg / "opencode" / "plugins").mkdir(parents=True)
    (xdg_cfg / "opencode" / "plugins" / "ontograph.js").write_text(
        render_opencode_plugin_js(command=og_bin, max_bytes=4096), encoding="utf-8"
    )

    steps = [
        ("shell", {"command": f"{sys.executable} {test_py}"}),
        ("shell", {"command": "echo 'OPENAI_API_KEY=sk-proj-PYTESTSECRET9988776655'"}),
    ]
    step_i = [0]
    reqs: list[dict[str, Any]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            tools = [
                t.get("function", {}).get("name")
                for t in body.get("tools", [])
                if isinstance(t, dict)
            ]
            if tools:
                reqs.append(body)
                if step_i[0] < len(steps):
                    tname, targs = steps[step_i[0]]
                    cid = f"c_{step_i[0]}"
                    step_i[0] += 1
                    chunks = [
                        {
                            "id": cid,
                            "object": "chat.completion.chunk",
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {
                                        "role": "assistant",
                                        "tool_calls": [
                                            {
                                                "index": 0,
                                                "id": cid,
                                                "type": "function",
                                                "function": {
                                                    "name": tname,
                                                    "arguments": json.dumps(targs),
                                                },
                                            }
                                        ],
                                    },
                                    "finish_reason": None,
                                }
                            ],
                        },
                        {
                            "id": cid,
                            "object": "chat.completion.chunk",
                            "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                        },
                    ]
                else:
                    chunks = [
                        {
                            "id": "end",
                            "object": "chat.completion.chunk",
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {"role": "assistant", "content": "OK"},
                                    "finish_reason": None,
                                }
                            ],
                        },
                        {
                            "id": "end",
                            "object": "chat.completion.chunk",
                            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                        },
                    ]
            else:
                chunks = [
                    {
                        "id": "t",
                        "object": "chat.completion.chunk",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"role": "assistant", "content": "T"},
                                "finish_reason": None,
                            }
                        ],
                    },
                    {
                        "id": "t",
                        "object": "chat.completion.chunk",
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    },
                ]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for c in chunks:
                self.wfile.write(f"data: {json.dumps(c)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

    httpd = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    (xdg_cfg / "opencode" / "opencode.json").write_text(
        json.dumps(
            {
                "$schema": "https://opencode.ai/config.json",
                "model": "mocklocal/mock-model",
                "providers": {
                    "mocklocal": {
                        "package": "@opencode/ai/providers/openai-compatible",
                        "settings": {"baseURL": f"http://127.0.0.1:{port}/v1", "apiKey": "k"},
                        "models": {
                            "mock-model": {
                                "name": "Mock",
                                "limit": {"context": 128000, "output": 4096},
                            }
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    env = dict(os.environ)
    env["ONTOGRAPH_CACHE_DIR"] = str(cache_root)
    env["XDG_CONFIG_HOME"] = str(xdg_cfg)
    env["XDG_DATA_HOME"] = str(tmp_path / "xdg_data")
    env["XDG_STATE_HOME"] = str(tmp_path / "xdg_state")
    env["XDG_CACHE_HOME"] = str(tmp_path / "xdg_cache")

    try:
        proc = subprocess.run(
            [
                "opencode",
                "run",
                "--standalone",
                "--auto",
                "--model",
                "mocklocal/mock-model",
                "run tests",
            ],
            cwd=str(ws),
            env=env,
            capture_output=True,
            text=True,
            timeout=45,
        )
    finally:
        httpd.shutdown()

    assert proc.returncode == 0, proc.stderr
    assert counter_f.read_text().strip() == "1"
    tmsgs = {
        m["tool_call_id"]: str(m.get("content", ""))
        for m in reqs[-1]["messages"]
        if m.get("role") == "tool"
    }
    m0 = tmsgs["c_0"]
    assert "Exit code: 2" in m0
    assert "expected 8000, got 9980" in m0 and "HTTP 503" in m0
    assert "UNIQUE_NOISE_MARKER_5521" not in m0
    assert re.search(r"ontograph recover trun_[A-Za-z0-9_-]+", m0)
    m1 = tmsgs["c_1"]
    assert "sk-proj-PYTESTSECRET9988776655" not in m1 and "[REDACTED" in m1


def test_h10_adapter_rollback_partial_failure_and_all_detected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache"))
    ws = _copy_repo(tmp_path, "proj_rb")

    # Seed valid Claude settings + broken opencode.json to verify per-client failure isolation.
    (ws / ".claude").mkdir(parents=True)
    cc_set = ws / ".claude" / "settings.json"
    orig_cc = json.dumps({"permissions": {"allow": ["Read"]}}, indent=2) + "\n"
    cc_set.write_text(orig_cc, encoding="utf-8")
    (ws / "opencode.json").write_text("{ BROKEN JSON !!!", encoding="utf-8")

    rc_part = cli_main(
        [
            "setup",
            "--client",
            "claude-code,opencode",
            "--workspace",
            str(ws),
            "--scope",
            "project",
            "--yes",
            "--json",
        ]
    )
    assert rc_part == 1
    out_p = json.loads(capsys.readouterr().out)
    assert out_p["ok"] is False
    by_c = {c["client"]: c for c in out_p["clients"]}
    assert by_c["claude-code"]["ok"] is True
    assert by_c["claude-code"]["native_adapter_installed"] is True
    assert by_c["opencode"]["ok"] is False and by_c["opencode"]["error"]

    # Rollback restores exact pre-setup Claude Code settings.json from outside-repo backup.
    rc_rb = cli_main(
        [
            "setup",
            "--client",
            "claude-code",
            "--workspace",
            str(ws),
            "--scope",
            "project",
            "--rollback",
            "--yes",
            "--json",
        ]
    )
    assert rc_rb == 0
    rb_out = json.loads(capsys.readouterr().out)
    assert rb_out["ok"] is True
    assert cc_set.read_text(encoding="utf-8") == orig_cc

    # `--all-detected --yes` configures all detected clients cleanly in one call.
    ws2 = _copy_repo(tmp_path, "proj_all_det")
    fake_det = [
        {
            "id": "vscode",
            "label": "VS Code",
            "reason": "binary:code",
            "tier": 2,
            "native_hook_supported": False,
            "capability_state": "subprocess_verified",
        },
        {
            "id": "opencode",
            "label": "OpenCode",
            "reason": "binary:opencode",
            "tier": 1,
            "native_hook_supported": True,
            "capability_state": "model_delivery_verified",
        },
    ]
    with patch("ontograph.setup_ux.detect_installed_clients", return_value=fake_det):
        rc_all = cli_main(
            [
                "setup",
                "--all-detected",
                "--workspace",
                str(ws2),
                "--scope",
                "project",
                "--yes",
                "--json",
            ]
        )
    assert rc_all == 0
    out_all = json.loads(capsys.readouterr().out)
    assert out_all["ok"] is True
    assert {c["client"] for c in out_all["clients"]} == {"vscode", "opencode"}
    assert (ws2 / ".opencode" / "plugins" / "ontograph.js").is_file()

