"""Phase 4E real-client protocol, security, auth, fallback & compatibility tests."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx2
import jwt
import pytest
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import Client, StdioServerParameters
from mcp.server.auth.settings import AuthSettings
from pydantic import AnyHttpUrl

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.cli import main as cli_main
from ontograph.context_packing.budget import (
    estimate_tokens_conservative,
    serialize_compact_json,
)
from ontograph.errors import WorkspaceSecurityError
from ontograph.mcp.auth import WorkspaceJWTVerifier
from ontograph.mcp.client_configs import ALL_CLIENTS, generate_client_config
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.server import TOOL_DESCRIPTIONS, build_http_app

FIXTURE_WEB = Path(__file__).resolve().parents[1] / "fixtures" / "full_stack_web"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _make_indexed_copy(tmp_path: Path, name: str = "repo") -> tuple[Path, Path]:
    repo = tmp_path / name
    shutil.copytree(FIXTURE_WEB, repo)
    # Place excluded secret files on disk to verify MCP refuses access even if present.
    (repo / ".env").write_text("DATABASE_URL=postgres://u:SECRET_DB_PASS@h/db\n", encoding="utf-8")
    (repo / "server.key").write_text("FAKE_PRIVATE_KEY_MATERIAL\n", encoding="utf-8")
    (repo / "app_log.log").write_text(
        "ERROR ValueError: boom\n"
        "Authorization: Bearer sk-LOGFILE_SECRET_12345678\n"
        "  at submitOrder (web/src/features/orders/submit.ts:3:1)\n",
        encoding="utf-8",
    )
    cache = tmp_path / f"{name}_cache"
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    return repo, cache


def _extract_payload(res: Any, *, expect_structured: bool | None = None) -> dict[str, Any]:
    if expect_structured is True:
        assert res.structured_content is not None
        assert len(res.content) == 0, "Expected zero duplication between content/structured"
        doc: dict[str, Any] = dict(res.structured_content)
        return doc
    if expect_structured is False:
        assert res.structured_content is None
        assert len(res.content) == 1
        doc = json.loads(res.content[0].text)
        return doc
    if res.structured_content is not None:
        return dict(res.structured_content)
    return dict(json.loads(res.content[0].text))


def _assert_pack_valid(doc: dict[str, Any]) -> None:
    assert doc["v"] == "ontograph-pack-v1"
    raw = serialize_compact_json(doc)
    tok = doc["tok"]
    assert tok["m"] == "est_utf8_div3"
    assert tok["x"] is False
    assert tok["b"] == len(raw)
    assert tok["t"] == estimate_tokens_conservative(raw)
    assert tok["b"] <= tok["bcap"]
    assert tok["t"] <= tok["tcap"]


def _noisy_log(n_lines: int) -> str:
    lines = [
        "ERROR RuntimeError: checkout failed",
        "Authorization: Bearer sk-MCP_SECRET_TOKEN_999888777",
        "POST /api/orders status=500",
    ]
    noise_n = max(0, n_lines - len(lines) - 2)
    lines.extend(f"INFO heartbeat tick {i % 11}" for i in range(noise_n))
    lines.append('  File "python_api/orders.py", line 12, in create_order')
    lines.append("    at submitOrder (web/src/features/orders/submit.ts:3:1)")
    return "\n".join(lines)


@contextmanager
def _run_http_server(
    app: Any, host: str, port: int
) -> Iterator[str]:
    cfg = uvicorn.Config(
        app=app,
        host=host,
        port=port,
        log_level="critical",
        access_log=False,
        proxy_headers=False,
        server_header=False,
    )
    srv = uvicorn.Server(cfg)
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    url = f"http://{host}:{port}"
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            r = httpx2.get(f"{url}/healthz", timeout=0.5)
            if r.status_code == 200:
                break
        except Exception:
            time.sleep(0.05)
    else:
        srv.should_exit = True
        th.join(timeout=3.0)
        raise RuntimeError("HTTP MCP server failed to start")
    try:
        yield f"{url}/mcp"
    finally:
        srv.should_exit = True
        th.join(timeout=5.0)


def _generate_rsa_pair() -> tuple[str, str]:
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = priv.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("utf-8")
    pub_pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return priv_pem, pub_pem


def _sign_jwt(
    priv_pem: str,
    *,
    issuer: str,
    audience: str,
    sub: str,
    scope: str = "ontograph:read",
    workspaces: list[str] | None = None,
    exp_offset_s: int = 300,
) -> str:
    now = dt.datetime.now(dt.UTC)
    payload: dict[str, Any] = {
        "iss": issuer,
        "aud": audience,
        "sub": sub,
        "azp": "test-client",
        "scope": scope,
        "iat": int(now.timestamp()),
        "exp": int((now + dt.timedelta(seconds=exp_offset_s)).timestamp()),
    }
    if workspaces is not None:
        payload["workspaces"] = workspaces
    return jwt.encode(payload, priv_pem, algorithm="RS256")


def test_stdio_modern_and_legacy_all_seven_tools_and_stdout_purity(tmp_path: Path) -> None:
    repo, cache = _make_indexed_copy(tmp_path, "repo with spaces")
    # Ensure malformed/missing model dir triggers honest degraded fallback in locate_bug
    bad_models = tmp_path / "missing_models"

    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "ontograph.cli",
            "serve",
            "--workspace",
            str(repo),
            "--cache-dir",
            str(cache),
            "--transport",
            "stdio",
            "--tool-profile",
            "full",
            "--wire-format",
            "json",
            "--model-dir",
            str(bad_models),
        ],
    )

    async def _run() -> None:
        # 1. Modern auto negotiation (2026-07-28) -> structured_content only (zero duplication!)
        async with Client(params, mode="auto") as client:
            tools_res = await client.list_tools()
            names = {t.name for t in tools_res.tools}
            assert names == set(TOOL_DESCRIPTIONS.keys())
            assert len(names) == 7
            for t in tools_res.tools:
                assert t.annotations is not None
                assert t.annotations.read_only_hint is True
                assert t.annotations.destructive_hint is False
                assert t.annotations.idempotent_hint is True
                assert t.annotations.open_world_hint is False

            st_res = await client.call_tool("get_index_status", {"check_live": True})
            st = _extract_payload(st_res, expect_structured=True)
            _assert_pack_valid(st)
            assert st["st"] == "OK"
            assert "light" in st["caps"]["modes"]

            ctx_res = await client.call_tool("get_codebase_context", {"budget": "minimal"})
            ctx = _extract_payload(ctx_res, expect_structured=True)
            _assert_pack_valid(ctx)
            assert ctx["type"] == "codebase_context" and ctx["untrusted"] is True

            tc_res = await client.call_tool(
                "get_task_context",
                {"query": "Add order discount field", "budget": "balanced"},
            )
            tc = _extract_payload(tc_res, expect_structured=True)
            _assert_pack_valid(tc)
            assert tc["type"] == "task_context"
            assert tc.get("cont"), "Expected progressive expansion handles in cont"

            # Expand across separate call using handle from get_task_context!
            exp_res = await client.call_tool(
                "expand_context",
                {"handle": tc["cont"][0], "line_start": 1, "line_end": 12, "budget": "minimal"},
            )
            exp = _extract_payload(exp_res, expect_structured=True)
            _assert_pack_valid(exp)
            assert exp["type"] == "expansion" and exp["st"] == "OK"

            sym_res = await client.call_tool("find_symbol", {"symbol": "submitOrder"})
            sym = _extract_payload(sym_res, expect_structured=True)
            _assert_pack_valid(sym)
            assert sym["st"] == "OK" and sym["matches"]

            tr_res = await client.call_tool(
                "trace_dependencies", {"target": "submitOrder", "mode": "trace", "max_depth": 2}
            )
            tr = _extract_payload(tr_res, expect_structured=True)
            _assert_pack_valid(tr)
            assert tr["type"] == "dependency_trace"

            imp_res = await client.call_tool(
                "trace_dependencies",
                {"target": "web/src/features/orders/submit.ts", "mode": "impact"},
            )
            imp = _extract_payload(imp_res, expect_structured=True)
            _assert_pack_valid(imp)
            assert imp["type"] == "change_impact"

            # 500, 5,000, and 50,000-line logs -> secret redacted, zero raw echo, honest fallback
            for n_lines in (500, 5000, 50000):
                lb_res = await client.call_tool(
                    "locate_bug",
                    {
                        "query": "checkout failed",
                        "log": _noisy_log(n_lines),
                        "mode": "fast",
                        "budget": "balanced",
                    },
                )
                lb = _extract_payload(lb_res, expect_structured=True)
                _assert_pack_valid(lb)
                wire_str = json.dumps(lb)
                assert "sk-MCP_SECRET_TOKEN_" not in wire_str
                assert "heartbeat tick 5" not in wire_str
                assert lb.get("deg") is True, lb
                assert lb.get("ranker") == "light_c1", lb

            # Authorized relative log_path works and redacts secret; secret file rejected
            lp_ok = await client.call_tool(
                "locate_bug",
                {"query": "boom", "log_path": "app_log.log", "mode": "light"},
            )
            lp_doc = _extract_payload(lp_ok, expect_structured=True)
            assert lp_doc["st"] == "OK"
            assert "sk-LOGFILE_SECRET_" not in json.dumps(lp_doc)

            # Security rejections
            for bad_args in (
                {"query": "x", "log_path": "../etc/passwd"},
                {"query": "x", "log_path": ".env"},
                {"query": "x", "log_path": "server.key"},
                {"query": "x", "paths": ["../../etc/shadow"]},
            ):
                sec_res = await client.call_tool("locate_bug", bad_args)
                assert sec_res.is_error is True
                sec_doc = _extract_payload(sec_res, expect_structured=True)
                assert sec_doc["st"] == "UNAUTHORIZED_PATH"

            # Malformed / out-of-bounds arguments rejected strictly
            bad_budget = await client.call_tool("get_codebase_context", {"budget": 5})
            assert bad_budget.is_error is True
            bad_mode = await client.call_tool(
                "trace_dependencies", {"target": "submitOrder", "mode": "bogus"}
            )
            assert bad_mode.is_error is True
            bad_query = await client.call_tool("get_task_context", {"query": ""})
            assert bad_query.is_error is True

        # 2. Legacy handshake negotiation (2025-11-25 via mcp==2.4.0) -> structured_content only
        async with Client(params, mode="legacy") as legacy_client:
            l_res = await legacy_client.call_tool("get_index_status", {})
            l_doc = _extract_payload(l_res, expect_structured=True)
            _assert_pack_valid(l_doc)
            assert l_doc["st"] == "OK"

        # 3. Text-only output_mode (for 2025-03-26 or text-only host adapters) -> TextContent only
        text_params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "ontograph.cli",
                "serve",
                "--workspace",
                str(repo),
                "--cache-dir",
                str(cache),
                "--transport",
                "stdio",
                "--tool-profile",
                "full",
                "--wire-format",
                "json",
                "--output-mode",
                "text",
            ],
        )
        async with Client(text_params, mode="auto") as text_client:
            t_res = await text_client.call_tool("get_index_status", {})
            t_doc = _extract_payload(t_res, expect_structured=False)
            _assert_pack_valid(t_doc)
            assert t_doc["st"] == "OK"

    asyncio.run(_run())


def test_http_transport_security_rate_limit_concurrency_and_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, cache = _make_indexed_copy(tmp_path)
    # 1. Non-loopback exposure refused by default
    with pytest.raises(WorkspaceSecurityError, match="non-loopback"):
        MCPServerConfig(
            workspace=repo, cache_dir=cache, transport="streamable-http", host="0.0.0.0"
        )
    with pytest.raises(WorkspaceSecurityError, match="tls-terminated"):
        MCPServerConfig(
            workspace=repo,
            cache_dir=cache,
            transport="streamable-http",
            host="0.0.0.0",
            allow_non_loopback=True,
        )
    with pytest.raises(WorkspaceSecurityError, match="OAuth/JWT"):
        MCPServerConfig(
            workspace=repo,
            cache_dir=cache,
            transport="streamable-http",
            host="0.0.0.0",
            allow_non_loopback=True,
            tls_terminated=True,
        )

    # 2. Loopback HTTP with DNS rebinding, Origin checks, headers, concurrency, legacy + modern
    port = _free_port()
    cfg = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        transport="streamable-http",
        host="127.0.0.1",
        port=port,
        rate_limit_per_minute=200,
    )
    app, _state = build_http_app(cfg)
    with _run_http_server(app, "127.0.0.1", port) as url:
        hz = httpx2.get(f"http://127.0.0.1:{port}/healthz")
        assert hz.status_code == 200
        assert hz.headers.get("x-content-type-options") == "nosniff"
        assert hz.headers.get("cache-control") == "no-store"
        hz_doc = hz.json()
        assert hz_doc["ready"] is True and isinstance(hz_doc["torch_loaded"], bool)
        assert str(repo) not in json.dumps(hz_doc)

        # DNS rebinding Host rejection (421) & cross-origin Origin rejection (403)
        r_host = httpx2.post(
            url,
            headers={"Host": "evil.example.com", "Content-Type": "application/json"},
            content="{}",
        )
        assert r_host.status_code == 421

        r_orig = httpx2.post(
            url,
            headers={"Origin": "https://evil.example.com", "Content-Type": "application/json"},
            content="{}",
        )
        assert r_orig.status_code == 403

        async def _http_checks() -> None:
            async with Client(url, mode="auto") as client:
                # Concurrent tool calls
                results = await asyncio.gather(
                    *[client.call_tool("find_symbol", {"symbol": "submitOrder"}) for _ in range(8)]
                )
                for r in results:
                    doc = _extract_payload(r, expect_structured=True)
                    _assert_pack_valid(doc)
                    assert doc["st"] == "OK"
            async with Client(url, mode="legacy") as lclient:
                lr = await lclient.call_tool("get_index_status", {})
                ld = _extract_payload(lr, expect_structured=True)
                _assert_pack_valid(ld)

        asyncio.run(_http_checks())

    # 3. Static loopback bearer token mode enforces 401 on missing/wrong token
    monkeypatch.setenv("ONTOGRAPH_TEST_TOKEN", "strong-random-test-token-123")
    port_tok = _free_port()
    cfg_tok = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        transport="streamable-http",
        host="127.0.0.1",
        port=port_tok,
        bearer_token_env="ONTOGRAPH_TEST_TOKEN",
        require_auth=True,
    )
    app_tok, _ = build_http_app(cfg_tok)
    with _run_http_server(app_tok, "127.0.0.1", port_tok) as url_tok:
        r_no_auth = httpx2.post(url_tok, headers={"Content-Type": "application/json"}, content="{}")
        assert r_no_auth.status_code == 401
        r_bad_auth = httpx2.post(
            url_tok,
            headers={"Authorization": "Bearer wrong", "Content-Type": "application/json"},
            content="{}",
        )
        assert r_bad_auth.status_code == 401

        class _Bearer(httpx2.Auth):
            def auth_flow(self, request: httpx2.Request) -> Any:
                request.headers["Authorization"] = "Bearer strong-random-test-token-123"
                yield request

        async def _authed() -> None:
            async with Client(url_tok, auth=_Bearer()) as c:
                res = await c.call_tool("get_index_status", {})
                doc = _extract_payload(res, expect_structured=True)
                assert doc["st"] == "OK"

        asyncio.run(_authed())

    # 4. Rate limit returns 429 cleanly
    port_rl = _free_port()
    cfg_rl = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        transport="streamable-http",
        host="127.0.0.1",
        port=port_rl,
        rate_limit_per_minute=2,
    )
    app_rl, _ = build_http_app(cfg_rl)
    with _run_http_server(app_rl, "127.0.0.1", port_rl) as url_rl:
        codes = [
            httpx2.post(
                url_rl, headers={"Content-Type": "application/json"}, content="{}"
            ).status_code
            for _ in range(4)
        ]
        assert 429 in codes


def test_oauth_jwt_workspace_and_principal_isolation(tmp_path: Path) -> None:
    repo, cache = _make_indexed_copy(tmp_path)
    priv_pem, pub_pem = _generate_rsa_pair()
    port = _free_port()
    issuer = "https://idp.example.test"
    audience = f"http://127.0.0.1:{port}/mcp"

    verifier = WorkspaceJWTVerifier(
        issuer_url=issuer,
        audience=audience,
        algorithms=("RS256",),
        public_key_pem=pub_pem,
    )
    auth_cfg = AuthSettings(
        issuer_url=AnyHttpUrl(issuer),
        resource_server_url=AnyHttpUrl(audience),
        required_scopes=["ontograph:read"],
        validate_token_resource=True,
    )
    cfg = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        transport="streamable-http",
        host="127.0.0.1",
        port=port,
    )
    app, st = build_http_app(cfg, token_verifier=verifier, auth_settings=auth_cfg)
    ws_id = str(st.index_status()["workspace_id"])

    class _TokAuth(httpx2.Auth):
        def __init__(self, tok: str) -> None:
            self._tok = tok

        def auth_flow(self, request: httpx2.Request) -> Any:
            request.headers["Authorization"] = f"Bearer {self._tok}"
            yield request

    alice = _sign_jwt(priv_pem, issuer=issuer, audience=audience, sub="alice", workspaces=[ws_id])
    bob = _sign_jwt(priv_pem, issuer=issuer, audience=audience, sub="bob", workspaces=[ws_id])
    eve_ws = _sign_jwt(
        priv_pem, issuer=issuer, audience=audience, sub="eve", workspaces=["other_ws"]
    )
    bad_aud = _sign_jwt(priv_pem, issuer=issuer, audience="https://other.test", sub="alice")
    expired = _sign_jwt(
        priv_pem, issuer=issuer, audience=audience, sub="alice", exp_offset_s=-60
    )
    no_scope = _sign_jwt(priv_pem, issuer=issuer, audience=audience, sub="alice", scope="")

    with _run_http_server(app, "127.0.0.1", port) as url:
        for bad_tok, expected in ((bad_aud, 401), (expired, 401), (no_scope, 403)):
            r = httpx2.post(
                url,
                headers={"Authorization": f"Bearer {bad_tok}", "Content-Type": "application/json"},
                content="{}",
            )
            assert r.status_code == expected, (expected, r.status_code)

        # Reject unsigned alg=none
        none_tok = jwt.encode(
            {"iss": issuer, "aud": audience, "sub": "mallory", "exp": int(time.time()) + 300},
            key="",
            algorithm="none",
        )
        r_none = httpx2.post(
            url,
            headers={"Authorization": f"Bearer {none_tok}", "Content-Type": "application/json"},
            content="{}",
        )
        assert r_none.status_code == 401

        async def _principal_flow() -> None:
            # Wrong workspace claim denied inside tool
            async with Client(url, auth=_TokAuth(eve_ws)) as c_eve:
                er = await c_eve.call_tool("get_index_status", {})
                assert er.is_error is True
                ed = _extract_payload(er, expect_structured=True)
                assert ed["st"] == "UNAUTHORIZED_PATH"

            # Alice issues a handle and expands it; Bob cannot expand Alice's handle
            async with Client(url, auth=_TokAuth(alice)) as c_alice:
                tr = await c_alice.call_tool("get_task_context", {"query": "submit order"})
                td = _extract_payload(tr, expect_structured=True)
                handle = td["cont"][0]
                ok_exp = await c_alice.call_tool("expand_context", {"handle": handle})
                assert _extract_payload(ok_exp, expect_structured=True)["st"] == "OK"

            async with Client(url, auth=_TokAuth(bob)) as c_bob:
                bad_exp = await c_bob.call_tool("expand_context", {"handle": handle})
                assert bad_exp.is_error is True
                assert _extract_payload(bad_exp, expect_structured=True)["st"] == "INVALID_HANDLE"

        asyncio.run(_principal_flow())


def test_missing_index_stale_handle_symlink_escape_and_non_ml_isolation(tmp_path: Path) -> None:
    # 1. Missing index reports NOT_INDEXED cleanly
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    (empty_repo / "a.py").write_text("def hi(): return 1\n", encoding="utf-8")
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("TOP_SECRET", encoding="utf-8")
    symlink_created = True
    try:
        os.symlink(outside, empty_repo / "escape_link.log")
    except OSError:
        if sys.platform != "win32":
            raise
        symlink_created = False

    cfg = MCPServerConfig(workspace=empty_repo, cache_dir=tmp_path / "empty_cache")
    from ontograph.mcp.server import build_mcp_server

    srv, _st = build_mcp_server(cfg)

    async def _edge_checks() -> None:
        async with Client(srv) as c:
            res = await c.call_tool("get_codebase_context", {})
            assert res.is_error is True
            assert _extract_payload(res, expect_structured=True)["st"] == "NOT_INDEXED"

            if symlink_created:
                esc = await c.call_tool(
                    "locate_bug", {"log_path": "escape_link.log", "mode": "light"}
                )
                assert esc.is_error is True
                assert _extract_payload(esc, expect_structured=True)["st"] == "UNAUTHORIZED_PATH"

    asyncio.run(_edge_checks())

    # 2. Stale handle after incremental sync
    repo, cache = _make_indexed_copy(tmp_path, "stale_repo")
    cfg2 = MCPServerConfig(workspace=repo, cache_dir=cache)
    srv2, _st2 = build_mcp_server(cfg2)

    async def _stale_check() -> None:
        async with Client(srv2) as c:
            tc = await c.call_tool("get_task_context", {"query": "submit order"})
            handle = _extract_payload(tc, expect_structured=True)["cont"][0]
            (repo / "web/src/features/orders/submit.ts").write_text(
                (repo / "web/src/features/orders/submit.ts").read_text(encoding="utf-8")
                + "\n// changed\n",
                encoding="utf-8",
            )
            sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
            st_live = await c.call_tool("get_index_status", {"check_live": True})
            assert _extract_payload(st_live, expect_structured=True)["st"] == "OK"
            stale_exp = await c.call_tool("expand_context", {"handle": handle})
            assert stale_exp.is_error is True
            assert _extract_payload(stale_exp, expect_structured=True)["st"] == "STALE_HANDLE"

    asyncio.run(_stale_check())

    # 3. Fresh subprocess confirms non-bug MCP calls never import torch or lightgbm
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import asyncio, sys\n"
                "from pathlib import Path\n"
                "from mcp import Client\n"
                "from ontograph.mcp.config import MCPServerConfig\n"
                "from ontograph.mcp.server import build_mcp_server\n"
                f"cfg = MCPServerConfig(workspace=Path({str(repo)!r}), "
                f"cache_dir=Path({str(cache)!r}))\n"
                "srv, _ = build_mcp_server(cfg)\n"
                "async def f():\n"
                "  async with Client(srv) as c:\n"
                "    await c.call_tool('get_codebase_context', {})\n"
                "    await c.call_tool('get_task_context', {'query': 'add coupon route'})\n"
                "    await c.call_tool('find_symbol', {'symbol': 'submitOrder'})\n"
                "asyncio.run(f())\n"
                "assert 'torch' not in sys.modules and 'lightgbm' not in sys.modules, "
                "('ML imported!', 'torch' in sys.modules, 'lightgbm' in sys.modules)"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr


def test_client_configs_cli_doctor_and_estimator_discrepancy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = tmp_path / "my project café"
    ws.mkdir()
    before_files = set(ws.iterdir())
    for cid in ALL_CLIENTS:
        out_stdio = generate_client_config(cid, ws, transport="stdio")
        if out_stdio.fmt == "json":
            parsed = json.loads(out_stdio.content)
        else:
            assert "[mcp_servers.ontograph]" in out_stdio.content
            parsed = tomllib.loads(out_stdio.content)
        assert isinstance(parsed, dict)
        ws_found = False
        stack: list[object] = [parsed]
        while stack and not ws_found:
            cur = stack.pop()
            if isinstance(cur, str) and str(ws) in cur:
                ws_found = True
            elif isinstance(cur, dict):
                stack.extend(cur.values())
            elif isinstance(cur, list):
                stack.extend(cur)
        assert ws_found
        out_http = generate_client_config(
            cid, ws, transport="streamable-http", url="http://127.0.0.1:8765/mcp"
        )
        assert "127.0.0.1:8765/mcp" in out_http.content
    assert set(ws.iterdir()) == before_files, "mcp-config must never write/overwrite files"

    # CLI doctor --mcp & legacy doctor compatibility
    assert cli_main(["doctor", "--json"]) == 0
    legacy_doc = json.loads(capsys.readouterr().out)
    assert "mcp" not in legacy_doc

    assert cli_main(["doctor", "--mcp", "--json"]) == 0
    mcp_doc = json.loads(capsys.readouterr().out)
    assert mcp_doc["mcp"]["installed"] is True
    assert mcp_doc["mcp"]["latest_protocol_version"] == "2026-07-28"
    assert len(mcp_doc["mcp"]["tools"]) == 7

    assert (
        cli_main(
            [
                "mcp-config",
                "--client",
                "opencode",
                "--workspace",
                str(ws),
                "--json",
            ]
        )
        == 0
    )
    cfg_doc = json.loads(capsys.readouterr().out)
    assert cfg_doc["client"] == "opencode"
    assert json.loads(cfg_doc["content"])["mcp"]["servers"]["ontograph"]["type"] == "local"

    # Verify conservative estimator behaves deterministically across Unicode/escaped/minified text
    for sample in (
        "def submit_order(order_id): return order_id",
        "日本語エラー: 注文処理に失敗しました 🚨",
        '{"a":"\\\\\\"\\n\\t\\"\\\\"}',
        "function a(b,c,d){return b?c(d):d.map(e=>e+1)}",
    ):
        raw = sample.encode("utf-8")
        est = estimate_tokens_conservative(raw)
        assert est >= 1 and est == (len(raw) + 2) // 3
