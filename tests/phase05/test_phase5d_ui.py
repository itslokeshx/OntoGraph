"""Phase 5D tests: loopback UI security, CSRF/Host/Origin, real lifecycle & client flows."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from ontograph.errors import WorkspaceSecurityError
from ontograph.ui_server import UIAppState, build_ui_app


def _make_state(tmp_path: Path, allowed_roots: tuple[Path, ...] = ()) -> UIAppState:
    return UIAppState(
        host="127.0.0.1",
        port=8766,
        allowed_roots=allowed_roots,
        registry_path=tmp_path / "ui_authorized_repos.json",
        model_root=tmp_path / "no_models",
    )


def test_ui_refuses_non_loopback_and_enforces_security_headers(tmp_path: Path) -> None:
    with pytest.raises(WorkspaceSecurityError):
        UIAppState(host="0.0.0.0", registry_path=tmp_path / "reg.json")

    st = _make_state(tmp_path)
    try:
        app = build_ui_app(st)
        client = TestClient(app, base_url="http://127.0.0.1:8766")

        r_idx = client.get("/")
        assert r_idx.status_code == 200
        assert "default-src 'self'" in r_idx.headers["content-security-policy"]
        assert r_idx.headers["x-content-type-options"] == "nosniff"
        assert r_idx.headers["x-frame-options"] == "DENY"
        assert r_idx.headers["referrer-policy"] == "no-referrer"
        assert r_idx.headers["cache-control"] == "no-store"

        # Zero external CDN/font/script URLs in served UI assets.
        for path in ("/", "/styles.css", "/app.js"):
            body = client.get(path).text
            assert "https://" not in body and "http://" not in body

        # DNS rebinding Host header & cross-origin Origin & Sec-Fetch-Site rejected.
        assert client.get("/api/overview", headers={"host": "evil.example:8766"}).status_code == 400
        assert (
            client.get("/api/overview", headers={"origin": "https://evil.example"}).status_code
            == 403
        )
        assert (
            client.get("/api/overview", headers={"sec-fetch-site": "cross-site"}).status_code
            == 403
        )

        # Auth and CSRF checks.
        assert client.get("/api/overview").status_code == 401
        assert (
            client.post("/api/auth/session", headers={"x-ontograph-token": "wrong"}).status_code
            == 401
        )
        auth_r = client.post(
            "/api/auth/session", headers={"x-ontograph-token": st.session_token}
        )
        assert auth_r.status_code == 200
        csrf = auth_r.json()["csrf_token"]
        assert "ontograph_ui_session" in auth_r.headers.get("set-cookie", "")
        assert client.post("/api/repositories", json={"path": str(tmp_path)}).status_code == 403
        assert (
            client.post(
                "/api/repositories",
                json={"path": str(tmp_path)},
                headers={"x-ontograph-csrf": "wrong"},
            ).status_code
            == 403
        )
        assert client.get("/api/overview").status_code == 200
        assert csrf
    finally:
        st.close()


def test_ui_end_to_end_repo_index_client_connect_handshake_and_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache_root"))
    allowed = tmp_path / "projects"
    repo = allowed / "demo_app"
    repo.mkdir(parents=True)
    (repo / "app.py").write_text("def calc_fee(amount: int) -> int:\n    return amount * 2\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.py").write_text("TOKEN = 'x'\n")

    st = _make_state(tmp_path, allowed_roots=(allowed,))
    try:
        client = TestClient(build_ui_app(st), base_url="http://127.0.0.1:8766")
        auth_r = client.post(
            "/api/auth/session", headers={"x-ontograph-token": st.session_token}
        )
        csrf_h = {"x-ontograph-csrf": auth_r.json()["csrf_token"]}

        # Permission denials: $HOME, /, outside allowed-root, unauthorized diagnostics.
        assert (
            client.post("/api/repositories", json={"path": str(Path.home())}, headers=csrf_h)
            .status_code
            == 403
        )
        assert (
            client.post("/api/repositories", json={"path": "/"}, headers=csrf_h).status_code == 403
        )
        r_out = client.post(
            "/api/repositories", json={"path": str(outside)}, headers=csrf_h
        )
        assert r_out.status_code == 403
        assert client.get(f"/api/diagnostics?workspace={outside}").status_code == 403

        # Add authorized repo + start background indexing -> poll until READY.
        add_r = client.post(
            "/api/repositories",
            json={"path": str(repo), "start_index": True},
            headers=csrf_h,
        )
        assert add_r.status_code == 200
        deadline = time.monotonic() + 15.0
        ready = False
        ov = {}
        while time.monotonic() < deadline:
            ov = client.get("/api/overview").json()
            if ov["repositories"][0]["lifecycle"]["state"] == "READY":
                ready = True
                break
            time.sleep(0.05)
        assert ready is True
        assert ov["troubleshooting"]  # honest missing-model/editor notices

        # Pre-seed unrelated IDE entry, preview diff, connect, verify, disconnect.
        vs_cfg = repo / ".vscode" / "mcp.json"
        vs_cfg.parent.mkdir(parents=True)
        vs_cfg.write_text(json.dumps({"servers": {"other": {"command": "echo"}}}), encoding="utf-8")

        prev = client.post(
            "/api/clients/preview",
            json={"client": "vscode", "workspace": str(repo), "mode": "auto", "dynamic": True},
            headers=csrf_h,
        )
        assert prev.status_code == 200 and "${workspaceFolder}" in prev.json()["snippet"]

        conn_r = client.post(
            "/api/clients/apply",
            json={"client": "vscode", "workspace": str(repo), "mode": "auto", "dynamic": True},
            headers=csrf_h,
        )
        assert conn_r.status_code == 200 and conn_r.json()["action"] == "merged"
        merged_obj = json.loads(vs_cfg.read_text(encoding="utf-8"))
        assert "other" in merged_obj["servers"] and "ontograph" in merged_obj["servers"]
        ov_conn = client.get("/api/overview").json()
        vs_row = next(c for c in ov_conn["clients"] if c["id"] == "vscode")
        assert vs_row["connection_state"] == "connected"

        disc_r = client.post(
            "/api/clients/apply",
            json={"client": "vscode", "workspace": str(repo), "disconnect": True},
            headers=csrf_h,
        )
        assert disc_r.status_code == 200 and disc_r.json()["action"] == "removed"
        assert "other" in json.loads(vs_cfg.read_text(encoding="utf-8"))["servers"]

        # Handshake check passes against indexed authorized repo.
        hs_r = client.post("/api/handshake", json={"workspace": str(repo)}, headers=csrf_h)
        assert hs_r.status_code == 200 and hs_r.json()["ok"] is True
        assert hs_r.json()["handshake"]["tools_count"] == 7

        # Remove from authorized list never deletes source files.
        rem_r = client.request(
            "DELETE", "/api/repositories", json={"path": str(repo)}, headers=csrf_h
        )
        assert rem_r.status_code == 200
        assert (repo / "app.py").is_file()
    finally:
        st.close()
