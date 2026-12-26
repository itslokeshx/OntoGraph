"""Phase K production readiness, observability, cold-index, security & lifecycle tests."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import anyio
import pytest
from mcp.client import Client

from ontograph.cli import main as cli_main
from ontograph.config import (
    IndexPolicy,
    default_cache_root,
    default_state_root,
    default_workspace_cache_dir,
    workspace_id_for,
)
from ontograph.errors import IndexCancelledError, WorkspaceSecurityError
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.intelligence.adapters import (
    ADAPTER_MANAGED_MARKER,
    InstallOwnershipRegistry,
    handle_hook_stdin,
    render_opencode_plugin_js,
)
from ontograph.intelligence.session_ledger import (
    SharedSessionLedger,
    resolve_session_identity,
)
from ontograph.intelligence.terminal import TerminalRecoveryStore
from ontograph.mcp.client_configs import generate_client_config, generate_ide_rules
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.observability import (
    ServerMetrics,
    append_local_obs_event,
    configure_mcp_logger,
    log_event,
)
from ontograph.mcp.server import build_mcp_server
from ontograph.storage.database import check_database_integrity, open_database
from ontograph.storage.schema import BULK_SECONDARY_INDEXES
from ontograph.workspace import WorkspaceJail, _norm_cmp, normalize_relative_path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_sample_repo(base: Path, name: str = "sample_repo") -> Path:
    ws = base / name
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "pricing.py").write_text(
        "MAX_COUPON_PCT = 90\n\n"
        "def apply_coupon_discount(subtotal_cents: int, coupon_pct: int) -> int:\n"
        "    if subtotal_cents <= 0 or coupon_pct <= 0:\n"
        "        return 0\n"
        "    eff = min(coupon_pct, MAX_COUPON_PCT)\n"
        "    return (subtotal_cents * eff) // 100\n",
        encoding="utf-8",
    )
    (ws / "tax.py").write_text(
        "def compute_tax_cents(taxable_cents: int, rate_bps: int = 750) -> int:\n"
        "    return (taxable_cents * rate_bps) // 1000\n",
        encoding="utf-8",
    )
    (ws / "checkout.py").write_text(
        "from pricing import apply_coupon_discount\n"
        "from tax import compute_tax_cents\n\n"
        "def total_order(subtotal: int, coupon_pct: int) -> int:\n"
        "    disc = apply_coupon_discount(subtotal, coupon_pct)\n"
        "    tax = compute_tax_cents(subtotal - disc)\n"
        "    return subtotal - disc + tax\n",
        encoding="utf-8",
    )
    return ws


# ---------------------------------------------------------------------------
# K.3: Authoritative Server-Side Observability & OpenCode Code Mode Discovery
# ---------------------------------------------------------------------------


def test_k3_authoritative_server_metrics_and_opt_in_obs_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _make_sample_repo(tmp_path)
    cdir = tmp_path / "cache" / workspace_id_for(ws)
    sync_workspace(ws, SyncOptions(cache_dir=cdir))

    # Default: no obs log env var -> nothing written anywhere.
    monkeypatch.delenv("ONTOGRAPH_LOCAL_OBS_LOG", raising=False)
    append_local_obs_event("should_not_write", secret="sk-live-1234567890abcdef")

    obs_file = tmp_path / "local_obs.jsonl"
    monkeypatch.setenv("ONTOGRAPH_LOCAL_OBS_LOG", str(obs_file))

    srv, state = build_mcp_server(
        MCPServerConfig(
            workspace=ws,
            cache_dir=cdir,
            auto_index=False,
            live_sync=False,
            output_mode="text",
            wire_format="markdown",
            tool_profile="compact",
            default_bug_mode="light",
        )
    )

    async def _run() -> dict[str, object]:
        async with Client(srv) as client:
            tools_res = await client.list_tools()
            res_json = tools_res.model_dump_json(by_alias=True, exclude_none=True)
            assert len(res_json.encode("utf-8")) <= 1_900
            r1 = await client.call_tool("locate_bug", {"query": "apply_coupon_discount"})
            assert not r1.is_error
            r2 = await client.call_tool("inspect_symbol", {"symbol": "apply_coupon_discount"})
            assert not r2.is_error
            r3 = await client.call_tool("expand_context", {"handle": "status"})
            assert not r3.is_error
            rm = await client.read_resource("ontograph://repo-map")
            assert rm.contents
            return state.metrics.snapshot_dict()

    try:
        snap = anyio.run(_run)
    finally:
        state.close()

    assert int(snap["initialize_calls"]) >= 1
    assert int(snap["tools_list_calls"]) >= 1
    assert int(snap["direct_mcp_calls"]) == 3
    assert int(snap["resources_read_calls"]) >= 1
    assert int(snap["bytes_delivered_total"]) > 200
    assert snap["tool_call_counts"] == {
        "locate_bug": 1,
        "inspect_symbol": 1,
        "expand_context": 1,
    }

    lines = [
        json.loads(ln)
        for ln in obs_file.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    ev_names = [e["event"] for e in lines]
    assert "mcp.tools_list" in ev_names
    assert "mcp.tools_call" in ev_names
    assert "mcp.resources_read" in ev_names
    tc_events = [e for e in lines if e["event"] == "mcp.tools_call"]
    assert len(tc_events) == 3
    assert all(int(e["bytes"]) > 0 for e in tc_events)
    assert "torch" not in sys.modules


def test_k3_surface_counters_distinguish_all_six_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_root = tmp_path / "cache"
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cache_root))
    ws = _make_sample_repo(tmp_path)
    ws_id = workspace_id_for(ws)
    cdir = default_workspace_cache_dir(ws)
    sid = "sess_k3_counters_01"

    # 1. Direct MCP observation
    r_dir = handle_hook_stdin(
        "opencode",
        json.dumps(
            {
                "event": "mcp_observe",
                "workspace": str(ws),
                "session_id": sid,
                "call_id": "c_dir",
                "indirect": False,
                "tool_name": "ontograph_locate_bug",
                "output": "pricing.py:1-7",
            }
        ),
    )
    assert r_dir["ok"] is True and r_dir["indirect"] is False

    # 2. Indirect Code Mode MCP observation
    r_ind = handle_hook_stdin(
        "opencode",
        json.dumps(
            {
                "event": "mcp_observe",
                "workspace": str(ws),
                "session_id": sid,
                "call_id": "c_ind",
                "indirect": True,
                "tool_name": "ontograph_locate_bug",
                "output": "tax.py:1-2",
            }
        ),
    )
    assert r_ind["ok"] is True and r_ind["indirect"] is True

    # 3. Native file read hook
    pricing_txt = (ws / "pricing.py").read_text(encoding="utf-8")
    r_nr = handle_hook_stdin(
        "opencode",
        json.dumps(
            {
                "event": "native_read",
                "workspace": str(ws),
                "session_id": sid,
                "call_id": "c_rd",
                "path": "pricing.py",
                "line_start": 1,
                "line_end": 7,
                "content": pricing_txt,
            }
        ),
    )
    assert r_nr["ok"] is True

    # 4. Native terminal hook (large output compressed)
    noisy_out = "\n".join(f"test_case_{i} PASSED" for i in range(120)) + "\nFAILED test_bug.py\n"
    r_term = handle_hook_stdin(
        "opencode",
        json.dumps(
            {
                "tool": "shell",
                "command": "pytest -v",
                "output": noisy_out,
                "exit_code": 1,
                "workspace": str(ws),
                "session_id": sid,
            }
        ),
    )
    assert r_term["ok"] is True and r_term["modified"] is True

    # 5. CLI fallback call counter
    ident = resolve_session_identity(
        workspace_id=ws_id, host_app="opencode", host_session_id=sid, trusted_source=True
    )
    ledger = SharedSessionLedger(cdir)
    ledger.record_metrics(ident, cli_fallback_calls=1)

    m = ledger.get_metrics(ident)
    assert m["direct_mcp_calls"] == 1
    assert m["indirect_mcp_calls"] == 1
    assert m["native_read_calls"] == 1
    assert m["native_terminal_calls"] == 1
    assert m["hook_calls"] == 4
    assert m["cli_fallback_calls"] == 1


def test_k3_opencode_rules_and_live_host_code_mode_trace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    oc_rules = generate_ide_rules("opencode").content
    assert "tools.ontograph.locate_bug" in oc_rules
    assert "skip for trivial" in oc_rules.lower()

    oc_bin = shutil.which("opencode")
    og_bin = str(REPO_ROOT / ".venv" / "bin" / "ontograph")
    if not oc_bin or not Path(og_bin).is_file():
        pytest.skip("opencode binary not installed in environment")

    ws = _make_sample_repo(tmp_path, "oc_live_repo")
    cache_root = tmp_path / "oc_cache"
    obs_log = tmp_path / "oc_obs.jsonl"
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cache_root))
    sync_workspace(ws, SyncOptions(cache_dir=default_workspace_cache_dir(ws)))

    requests_seen: list[dict[str, object]] = []

    def _send_sse(handler: BaseHTTPRequestHandler, chunks: list[dict[str, object]]) -> None:
        payload = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        out = payload.encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Content-Length", str(len(out)))
        handler.end_headers()
        handler.wfile.write(out)

    class _MockLLM(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            requests_seen.append(body)
            msgs = body.get("messages", [])
            has_tool_res = any(m.get("role") == "tool" for m in msgs)
            if not body.get("tools"):
                _send_sse(
                    self,
                    [
                        {
                            "id": "c0",
                            "object": "chat.completion.chunk",
                            "model": "m1",
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {"role": "assistant", "content": "Triage"},
                                    "finish_reason": None,
                                }
                            ],
                        },
                        {
                            "id": "c0",
                            "object": "chat.completion.chunk",
                            "model": "m1",
                            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                            "usage": {
                                "prompt_tokens": 10,
                                "completion_tokens": 2,
                                "total_tokens": 12,
                            },
                        },
                    ],
                )
            elif not has_tool_res:
                code_arg = json.dumps(
                    {
                        "code": (
                            'return await tools.ontograph.locate_bug('
                            '{ query: "apply_coupon_discount MAX_COUPON_PCT" });'
                        )
                    }
                )
                _send_sse(
                    self,
                    [
                        {
                            "id": "c1",
                            "object": "chat.completion.chunk",
                            "model": "m1",
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {
                                        "role": "assistant",
                                        "tool_calls": [
                                            {
                                                "index": 0,
                                                "id": "call_og_1",
                                                "type": "function",
                                                "function": {
                                                    "name": "execute",
                                                    "arguments": code_arg,
                                                },
                                            }
                                        ],
                                    },
                                    "finish_reason": None,
                                }
                            ],
                        },
                        {
                            "id": "c1",
                            "object": "chat.completion.chunk",
                            "model": "m1",
                            "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                            "usage": {
                                "prompt_tokens": 400,
                                "completion_tokens": 20,
                                "total_tokens": 420,
                            },
                        },
                    ],
                )
            else:
                _send_sse(
                    self,
                    [
                        {
                            "id": "c2",
                            "object": "chat.completion.chunk",
                            "model": "m1",
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {"role": "assistant", "content": "MAX_COUPON_PCT=90"},
                                    "finish_reason": None,
                                }
                            ],
                        },
                        {
                            "id": "c2",
                            "object": "chat.completion.chunk",
                            "model": "m1",
                            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                            "usage": {
                                "prompt_tokens": 550,
                                "completion_tokens": 8,
                                "total_tokens": 558,
                            },
                        },
                    ],
                )

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _MockLLM)
    port = httpd.server_address[1]
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    try:
        cfg_raw = generate_client_config("opencode", ws, command=og_bin, scope="project").content
        cfg_obj = json.loads(cfg_raw)
        cfg_obj["provider"] = {
            "mock": {
                "npm": "@ai-sdk/openai-compatible",
                "options": {"baseURL": f"http://127.0.0.1:{port}/v1", "apiKey": "test"},
                "models": {"m1": {"name": "m1", "tool_call": True}},
            }
        }
        cfg_obj["model"] = "mock/m1"
        cfg_obj["mcp"]["servers"]["ontograph"]["environment"] = {
            "ONTOGRAPH_CACHE_DIR": str(cache_root),
            "ONTOGRAPH_LOCAL_OBS_LOG": str(obs_log),
        }
        (ws / "opencode.json").write_text(json.dumps(cfg_obj, indent=2), encoding="utf-8")
        pdir = ws / ".opencode" / "plugins"
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "ontograph.js").write_text(
            render_opencode_plugin_js(command=og_bin), encoding="utf-8"
        )
        (ws / "AGENTS.md").write_text(oc_rules, encoding="utf-8")

        env = dict(os.environ)
        env["ONTOGRAPH_CACHE_DIR"] = str(cache_root)
        env["ONTOGRAPH_LOCAL_OBS_LOG"] = str(obs_log)
        env["XDG_CONFIG_HOME"] = str(tmp_path / "xdg_cfg")
        env["XDG_DATA_HOME"] = str(tmp_path / "xdg_data")
        env["XDG_STATE_HOME"] = str(tmp_path / "xdg_state")
        env["XDG_CACHE_HOME"] = str(tmp_path / "xdg_cache")

        proc = subprocess.run(
            [oc_bin, "run", "--format", "json", "Find the coupon cap bug"],
            cwd=str(ws),
            env=env,
            capture_output=True,
            text=True,
            timeout=35,
            check=False,
        )
        assert proc.returncode == 0
    finally:
        httpd.shutdown()

    events = [
        json.loads(ln)
        for ln in obs_log.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    mcp_calls = [
        e for e in events if e["event"] == "mcp.tools_call" and e.get("tool") == "locate_bug"
    ]
    hook_obs = [e for e in events if e["event"] == "hook.mcp_observe" and e.get("indirect") is True]
    assert len(mcp_calls) >= 1 and int(mcp_calls[0]["bytes"]) > 100
    assert len(hook_obs) >= 1
    tool_msgs = [
        str(m.get("content", ""))
        for r in requests_seen
        for m in (r.get("messages") or [])  # type: ignore[union-attr]
        if isinstance(m, dict) and m.get("role") == "tool"
    ]
    assert any("MAX_COUPON_PCT = 90" in tm for tm in tool_msgs)


# ---------------------------------------------------------------------------
# K.4: Cold Bulk Index Optimization, Secondary-Index Crash Recovery & Parity
# ---------------------------------------------------------------------------


def test_k4_cold_bulk_mode_integrity_and_interrupted_recovery(tmp_path: Path) -> None:
    # Build a 1,020-file repo to trigger cold_bulk_mode (>= 1,000 eligible files).
    ws = tmp_path / "bulk_repo"
    ws.mkdir()
    for d in range(10):
        sub = ws / f"pkg_{d}"
        sub.mkdir()
        for i in range(102):
            idx = d * 102 + i
            imp = f"from pkg_{d}.mod_{i - 1} import fn_{idx - 1}\n" if i > 0 else ""
            (sub / f"mod_{i}.py").write_text(
                f"{imp}def fn_{idx}(x: int) -> int:\n    return x + {idx}\n",
                encoding="utf-8",
            )
    cdir = tmp_path / "bulk_cache"
    rep = sync_workspace(ws, SyncOptions(cache_dir=cdir))
    assert rep.indexed_files == 1020
    assert rep.generation == 1
    assert "sqlite_recreate_indexes" in rep.stage_timings_ms

    db_path = cdir / "index.db"
    conn = open_database(db_path)
    try:
        integ = check_database_integrity(conn)
        assert integ["valid"] is True
        assert integ["foreign_key_violations"] == []
        fk_on = int(conn.execute("PRAGMA foreign_keys").fetchone()[0])
        assert fk_on == 1
        idx_names = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        }
        for name, _ in BULK_SECONDARY_INDEXES:
            assert name in idx_names
    finally:
        conn.close()

    # Simulate crash mid-cold-build (indexes dropped, generation STAGING, ready_gen=0).
    cdir_crash = tmp_path / "crash_cache"
    ws_small = _make_sample_repo(tmp_path, "crash_repo")
    with pytest.raises(RuntimeError, match="before_db_transaction"):
        sync_workspace(
            ws_small,
            SyncOptions(cache_dir=cdir_crash),
            _fault_hook=lambda stage: (_ for _ in ()).throw(RuntimeError("before_db_transaction"))
            if stage == "before_db_transaction"
            else None,
        )
    crash_db = cdir_crash / "index.db"
    if crash_db.exists():
        con2 = sqlite3.connect(str(crash_db))
        try:
            row = con2.execute("SELECT ready_gen FROM workspaces").fetchone()
            assert row is None or int(row[0]) == 0
            for name, _ in BULK_SECONDARY_INDEXES[:3]:
                con2.execute(f"DROP INDEX IF EXISTS {name}")
            con2.commit()
        finally:
            con2.close()
    # Reopen via open_database -> initialize_or_verify_schema restores dropped secondary indexes!
    con3 = open_database(crash_db)
    try:
        idx_after = {
            str(r[0])
            for r in con3.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        }
        for name, _ in BULK_SECONDARY_INDEXES:
            assert name in idx_after
    finally:
        con3.close()
    rep_ok = sync_workspace(ws_small, SyncOptions(cache_dir=cdir_crash))
    assert rep_ok.generation >= 1 and rep_ok.indexed_files == 3


# ---------------------------------------------------------------------------
# K.5: Cross-Platform Paths, Unicode, Spaces, XDG & Manifest / CRLF Parity
# ---------------------------------------------------------------------------


def test_k5_cross_platform_paths_unicode_xdg_and_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Spaces + Unicode workspace path
    ws = _make_sample_repo(tmp_path, "proj café テスト")
    cdir = tmp_path / "cache space" / workspace_id_for(ws)
    rep = sync_workspace(ws, SyncOptions(cache_dir=cdir))
    assert rep.indexed_files == 3

    # 2. Windows drive-letter, backslash, NUL, and traversal rejections
    for bad in ("C:\\Windows\\win.ini", "D:/secret.py", "a\\b.py", "../escape.py", "a/\x00b.py"):
        with pytest.raises(WorkspaceSecurityError):
            normalize_relative_path(bad)

    # 3. macOS NFC normalization preserving actual case-sensitive vs case-insensitive APFS semantics
    monkeypatch.setattr(sys, "platform", "darwin")
    assert _norm_cmp("/Users/Dev/Cafe\u0301", case_insensitive=False) == "/Users/Dev/Caf\u00e9"
    assert _norm_cmp("/Users/Dev/Cafe\u0301", case_insensitive=False) != _norm_cmp(
        "/users/dev/caf\u00e9", case_insensitive=False
    )
    assert _norm_cmp("/Users/Dev/Cafe\u0301", case_insensitive=True) == _norm_cmp(
        "/users/dev/caf\u00e9", case_insensitive=True
    )
    monkeypatch.setattr(sys, "platform", "linux")

    # 4. Nonstandard XDG_CONFIG_HOME / XDG_STATE_HOME / XDG_CACHE_HOME honored on Linux
    xdg_cfg = tmp_path / "custom_xdg_cfg"
    xdg_state = tmp_path / "custom_xdg_state"
    xdg_cache = tmp_path / "custom_xdg_cache"
    monkeypatch.delenv("ONTOGRAPH_CACHE_DIR", raising=False)
    monkeypatch.delenv("ONTOGRAPH_STATE_DIR", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_cfg))
    monkeypatch.setenv("XDG_STATE_HOME", str(xdg_state))
    monkeypatch.setenv("XDG_CACHE_HOME", str(xdg_cache))
    assert default_cache_root() == xdg_cache / "ontograph"
    assert default_state_root() == xdg_state / "ontograph"

    rc = cli_main(
        [
            "setup",
            "--client",
            "opencode",
            "--workspace",
            str(ws),
            "--scope",
            "global",
            "--no-rules",
            "--skip-handshake",
            "--yes",
            "--json",
        ]
    )
    assert rc == 0
    assert (xdg_cfg / "opencode" / "opencode.json").is_file()
    assert (xdg_cfg / "opencode" / "plugins" / "ontograph.js").is_file()
    assert (xdg_state / "ontograph" / "install_ownership.json").is_file()

    # 5. Manifest byte parity & install.ps1 strict CRLF
    m1 = (REPO_ROOT / "src" / "ontograph" / "data" / "install_manifest.json").read_bytes()
    m2 = (REPO_ROOT / "website" / "src" / "data" / "install_manifest.json").read_bytes()
    assert m1 == m2
    ps1 = (REPO_ROOT / "scripts" / "install.ps1").read_bytes()
    assert b"\r\n" in ps1
    assert b"\n" not in ps1.replace(b"\r\n", b"")


# ---------------------------------------------------------------------------
# K.6: Release Security Matrix
# ---------------------------------------------------------------------------


def test_k6_security_matrix_boundaries_adversarial_files_and_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _make_sample_repo(tmp_path, "sec_repo")
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("TOP_SECRET_VALUE=12345\n", encoding="utf-8")

    # Symlink escape rejected
    (ws / "link_out.py").symlink_to(outside)
    # Malicious filename, invalid UTF-8, binary file, malformed source, oversized file
    (ws / "bad;name'quote.py").write_text("def ok_fn():\n    return 1\n", encoding="utf-8")
    (ws / "bad_utf8.py").write_bytes(b"def broken():\n    x = '\xff\xfe\xfd'\n")
    (ws / "binary.dat").write_bytes(b"\x00\x01\x02BINARY\x00" * 32)
    (ws / "syntax_err.py").write_text("def unclosed(:\n    ((((\n", encoding="utf-8")
    (ws / "huge.py").write_bytes(b"x = 1\n" * 60_000)

    jail = WorkspaceJail(ws)
    with pytest.raises(WorkspaceSecurityError):
        jail.safe_open_read("link_out.py", max_bytes=1024)
    with pytest.raises(WorkspaceSecurityError):
        jail.resolve_inside("../outside_secret.txt")

    cdir = tmp_path / "sec_cache"
    pol = IndexPolicy(max_file_bytes=65_536)
    rep = sync_workspace(ws, SyncOptions(cache_dir=cdir, policy=pol))
    assert rep.indexed_files >= 3

    # Indexing cancellation raises IndexCancelledError cleanly without publishing READY
    cancel_ev = threading.Event()
    cancel_ev.set()
    with pytest.raises(IndexCancelledError):
        sync_workspace(ws, SyncOptions(cache_dir=tmp_path / "cancel_cache"), cancel_event=cancel_ev)

    # Recovery handle isolation: cross-workspace, cross-session, expired, invalid, secret-redacted
    store = TerminalRecoveryStore(cdir, ttl_s=60.0)
    ws_id = workspace_id_for(ws)
    handle = store.save(
        workspace_id=ws_id,
        argv=("pytest",),
        cwd=str(ws),
        exit_code=1,
        fmt="pytest",
        raw_bytes=500,
        compressed_bytes=120,
        redacted_count=1,
        omitted_bytes=380,
        redacted_body=b"line1\nAPI_KEY=[REDACTED]\n",
        groups=[{"fp": "err1", "sample": "AssertionError"}],
        truncated_storage=False,
        session_id="sess_owner_A",
    )
    assert handle is not None
    assert store.recover(handle, workspace_id=ws_id, session_id="sess_owner_A")["ok"] is True
    assert (
        store.recover(handle, workspace_id="other_ws_id", session_id="sess_owner_A")["ok"] is False
    )
    assert store.recover(handle, workspace_id=ws_id, session_id="sess_other_B")["ok"] is False
    assert store.recover("trun_does_not_exist", workspace_id=ws_id)["ok"] is False
    # Expired recovery handle rejected
    store_exp = TerminalRecoveryStore(tmp_path / "exp_cache", ttl_s=0.05)
    h_exp = store_exp.save(
        workspace_id=ws_id,
        argv=("pytest",),
        cwd=str(ws),
        exit_code=0,
        fmt="generic",
        raw_bytes=100,
        compressed_bytes=50,
        redacted_count=0,
        omitted_bytes=50,
        redacted_body=b"hello\n",
        groups=[],
        truncated_storage=False,
    )
    assert h_exp is not None
    time.sleep(0.08)
    assert store_exp.recover(h_exp, workspace_id=ws_id)["ok"] is False

    # Log redaction: secrets never persisted in structured MCP logs or local obs log
    log_file = tmp_path / "mcp_sec.log"
    logger = configure_mcp_logger(log_file=log_file)
    log_event(logger, logging.INFO, "auth check Authorization: Bearer sk-live-secret99999999")
    for h in list(logger.handlers):
        h.flush()
    log_txt = log_file.read_text(encoding="utf-8")
    assert "sk-live-secret99999999" not in log_txt

    obs_sec = tmp_path / "obs_sec.jsonl"
    monkeypatch.setenv("ONTOGRAPH_LOCAL_OBS_LOG", str(obs_sec))
    append_local_obs_event("test.sec", detail="token=ghp_1234567890abcdef1234567890abcdef1234")
    assert "ghp_1234567890abcdef1234567890abcdef1234" not in obs_sec.read_text(encoding="utf-8")

    # Corrupted SQLite ledger self-recovers cleanly
    corrupt_cdir = tmp_path / "corrupt_ledger"
    corrupt_cdir.mkdir()
    (corrupt_cdir / "terminal_recovery.sqlite").write_bytes(b"NOT A SQLITE DATABASE" * 16)
    led = SharedSessionLedger(corrupt_cdir)
    ident = resolve_session_identity(
        workspace_id=ws_id, host_app="opencode", host_session_id="sess_rec_01", trusted_source=True
    )
    assert led.get_epoch(ident) == 1

    # Read-only cache directory fails gracefully with clear OSError (if non-root)
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        ro_dir = tmp_path / "ro_cache"
        ro_dir.mkdir()
        os.chmod(ro_dir, 0o500)
        try:
            with pytest.raises((OSError, sqlite3.OperationalError, PermissionError)):
                sync_workspace(ws, SyncOptions(cache_dir=ro_dir / "sub"))
        finally:
            os.chmod(ro_dir, 0o700)

    # Corrupted & pickle-tainted model bundles rejected safely (zero pickle execution)
    from ontograph.inference.artifacts import ArtifactVerificationError, verify_compact_gnn_bundle
    from ontograph.inference.config import InferenceConfig

    bad_model = tmp_path / "bad_gnn"
    bad_model.mkdir()
    (bad_model / "gnn_model_manifest.json").write_text("{corrupt", encoding="utf-8")
    with pytest.raises(ArtifactVerificationError):
        verify_compact_gnn_bundle(bad_model, InferenceConfig())
    pkl_model = tmp_path / "pkl_gnn"
    pkl_model.mkdir()
    (pkl_model / "evil.pkl").write_bytes(b"cos\nsystem\n")
    with pytest.raises(ArtifactVerificationError):
        verify_compact_gnn_bundle(pkl_model, InferenceConfig())


# ---------------------------------------------------------------------------
# K.7 & K.8: Packaging Exclusions & Torch-Free Default Read Path
# ---------------------------------------------------------------------------


def test_k7_k8_packaging_exclusions_and_torch_free_defaults() -> None:
    pyproj = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    sdist_cfg = pyproj["tool"]["hatch"]["build"]["targets"]["sdist"]
    only_inc = set(sdist_cfg["only-include"])
    assert "src/ontograph" in only_inc
    assert "LICENSE" in only_inc
    banned = ("artifacts", "Corpus", "reports", "benchmarks", "website")
    assert not any(bad in x for x in only_inc for bad in banned)
    whl_excl = set(pyproj["tool"]["hatch"]["build"]["targets"]["wheel"]["exclude"])
    assert "src/ontograph/training/dataset.py" in whl_excl
    assert "src/ontograph/training/trainer.py" in whl_excl
    assert "torch" not in sys.modules
    # Verify ServerMetrics snapshot_dict works standalone
    sm = ServerMetrics()
    sm.record_initialize()
    sm.record_tools_list()
    sm.record_tool_call("locate_bug", bytes_delivered=512)
    d = sm.snapshot_dict()
    assert d["initialize_calls"] == 1
    assert d["tools_list_calls"] == 1
    assert d["bytes_delivered_total"] == 512


# ---------------------------------------------------------------------------
# K.9: Lifecycle — Upgrade, Repair, Ownership Survival Across Cache Wipe & Disconnect
# ---------------------------------------------------------------------------


def test_k9_lifecycle_ownership_survives_cache_wipe_repair_and_disconnect(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_root = tmp_path / "cache"
    state_root = tmp_path / "state"
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cache_root))
    monkeypatch.setenv("ONTOGRAPH_STATE_DIR", str(state_root))
    ws = _make_sample_repo(tmp_path, "lifecycle_repo")

    # Seed unrelated settings that MUST survive setup, repair, and disconnect.
    (ws / ".claude").mkdir()
    cc_settings = ws / ".claude" / "settings.json"
    cc_settings.write_text(
        json.dumps(
            {
                "permissions": {"allow": ["Read"]},
                "hooks": {
                    "PostToolUse": [
                        {"matcher": "Edit", "hooks": [{"type": "command", "command": "./lint.sh"}]}
                    ]
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    # 1. Fresh install
    rc1 = cli_main(
        [
            "setup",
            "--client",
            "opencode,claude-code",
            "--workspace",
            str(ws),
            "--scope",
            "project",
            "--install-rules",
            "--skip-handshake",
            "--yes",
            "--json",
        ]
    )
    assert rc1 == 0
    capsys.readouterr()

    reg = InstallOwnershipRegistry()
    assert reg.path.is_file()
    assert not str(reg.path).startswith(str(cache_root))
    entries_before = reg.load()["entries"]
    assert len(entries_before) >= 2

    # 2. Ordinary cache cleanup MUST NOT destroy ownership records
    shutil.rmtree(cache_root)
    assert not cache_root.exists()
    assert reg.path.is_file()
    assert reg.load()["entries"] == entries_before

    # 3. Repair scenarios: stale executable + deleted adapter + corrupted OntoGraph-owned config
    oc_cfg = ws / "opencode.json"
    oc_cfg.write_text('{"mcp": {"servers": {"ontograph": {CORRUPTED_JSON', encoding="utf-8")
    oc_plugin = ws / ".opencode" / "plugins" / "ontograph.js"
    oc_plugin.unlink()
    assert not oc_plugin.exists()

    rc_rep = cli_main(
        [
            "setup",
            "--client",
            "opencode,claude-code",
            "--workspace",
            str(ws),
            "--scope",
            "project",
            "--install-rules",
            "--repair",
            "--skip-handshake",
            "--yes",
            "--json",
        ]
    )
    assert rc_rep == 0
    out_rep = json.loads(capsys.readouterr().out)
    assert out_rep["ok"] is True
    # Corrupted opencode.json repaired cleanly & plugin restored
    repaired_obj = json.loads(oc_cfg.read_text(encoding="utf-8"))
    assert "ontograph" in repaired_obj["mcp"]["servers"]
    assert oc_plugin.is_file() and ADAPTER_MANAGED_MARKER in oc_plugin.read_text(encoding="utf-8")

    # 4. Idempotent rerun creates zero duplicates
    rc_idem = cli_main(
        [
            "setup",
            "--client",
            "opencode,claude-code",
            "--workspace",
            str(ws),
            "--scope",
            "project",
            "--install-rules",
            "--skip-handshake",
            "--yes",
            "--json",
        ]
    )
    assert rc_idem == 0
    out_idem = json.loads(capsys.readouterr().out)
    assert all(c["config_action"] == "unchanged" for c in out_idem["clients"])
    cc_hooks = json.loads(cc_settings.read_text(encoding="utf-8"))["hooks"]["PostToolUse"]
    assert len(cc_hooks) == 2

    # 5. Disconnect removes ONLY OntoGraph entries and preserves unrelated user config & source
    pricing_sha_before = hashlib.sha256((ws / "pricing.py").read_bytes()).hexdigest()
    rc_disc = cli_main(
        [
            "setup",
            "--client",
            "opencode,claude-code",
            "--workspace",
            str(ws),
            "--scope",
            "project",
            "--disconnect",
            "--yes",
            "--json",
        ]
    )
    assert rc_disc == 0
    capsys.readouterr()
    assert not oc_plugin.exists()
    cc_after = json.loads(cc_settings.read_text(encoding="utf-8"))
    assert cc_after["permissions"] == {"allow": ["Read"]}
    assert len(cc_after["hooks"]["PostToolUse"]) == 1
    assert "lint.sh" in str(cc_after["hooks"]["PostToolUse"][0])
    assert hashlib.sha256((ws / "pricing.py").read_bytes()).hexdigest() == pricing_sha_before
    with contextlib.suppress(KeyError):
        assert "ontograph" not in json.loads(oc_cfg.read_text(encoding="utf-8"))["mcp"]["servers"]
