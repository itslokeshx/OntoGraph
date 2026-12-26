"""Loopback-only authenticated Starlette UI server for OntoGraph setup & runtime management."""

from __future__ import annotations

import contextlib
import difflib
import hmac
import json
import os
import secrets
import shutil
import threading
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio.to_thread
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from ontograph import __version__
from ontograph.api import get_index_status
from ontograph.config import IndexPolicy, default_cache_root
from ontograph.errors import WorkspaceSecurityError
from ontograph.index.lifecycle import LifecycleConfig, WorkspaceLifecycleManager
from ontograph.mcp.client_configs import ALL_CLIENTS, generate_client_config
from ontograph.mcp.config import is_loopback_host
from ontograph.mcp.jsonc import parse_jsonc
from ontograph.mcp.workspace_resolver import (
    is_forbidden_workspace_root,
    is_within_allowed_roots,
    normalize_allowed_roots,
)
from ontograph.runtime_manager import inspect_runtime_status
from ontograph.setup_ux import (
    _check_environment,
    _client_meta,
    _merge_json_text,
    _merge_toml_text,
    _resolve_target_path,
    apply_config_update,
    apply_rules_update,
    load_install_manifest,
    resolve_ontograph_executable,
    verify_stdio_handshake,
)
from ontograph.storage.quotas import measure_cache_breakdown, read_proc_memory_bytes

_ASSETS_DIR = Path(__file__).resolve().parent / "ui_assets"
_SESSION_COOKIE = "ontograph_ui_session"
_CSP_HEADER = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)


def _registry_file() -> Path:
    return default_cache_root() / "ui_authorized_repos.json"


def _load_authorized_repos(registry_path: Path) -> list[Path]:
    if not registry_path.is_file():
        return []
    try:
        raw = json.loads(registry_path.read_text(encoding="utf-8"))
        items = raw.get("repositories", []) if isinstance(raw, dict) else []
        out: list[Path] = []
        for x in items:
            p = Path(str(x))
            if p.is_dir():
                canon = Path(os.path.realpath(p))
                if not is_forbidden_workspace_root(canon) and canon not in out:
                    out.append(canon)
        return out
    except (OSError, json.JSONDecodeError):
        return []


def _save_authorized_repos(registry_path: Path, repos: list[Path]) -> None:
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(registry_path.parent, 0o700)
    tmp = registry_path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"repositories": [str(p) for p in repos]}, indent=2) + "\n",
        encoding="utf-8",
    )
    with contextlib.suppress(OSError):
        os.chmod(tmp, 0o600)
    os.replace(tmp, registry_path)


def _get_nested(obj: dict[str, Any], root_key: str) -> dict[str, Any] | None:
    cur: Any = obj
    for seg in root_key.split("."):
        if not isinstance(cur, dict) or seg not in cur:
            return None
        cur = cur[seg]
    return cur if isinstance(cur, dict) else None


def _inspect_client_connection(
    client: str,
    workspace: Path | None,
    *,
    server_name: str = "ontograph",
) -> dict[str, Any]:
    meta = _client_meta(client)
    fmt = str(meta.get("format", "json"))
    root_key = str(meta.get("root_key", "mcpServers"))
    default_scope = str(meta.get("default_scope", "project"))
    status = "not_configured"
    target_label = str(meta.get("global_path") or meta.get("project_path") or "")
    target_path: Path | None = None
    if client == "jetbrains":
        status = "manual"
    else:
        for sc in (default_scope, "global" if default_scope == "project" else "project"):
            base = workspace if workspace is not None else Path.cwd()
            tp, lbl, _rk = _resolve_target_path(client, base, sc)
            if tp is None or (sc == "project" and workspace is None):
                continue
            target_path = tp
            target_label = lbl
            if not tp.exists():
                continue
            try:
                txt = tp.read_text(encoding="utf-8")
                if fmt == "toml":
                    parsed = tomllib.loads(txt)
                    parent = parsed.get("mcp_servers")
                else:
                    parsed = parse_jsonc(txt)
                    parent = _get_nested(parsed, root_key) if isinstance(parsed, dict) else None
                if isinstance(parent, dict) and server_name in parent:
                    status = "connected"
                    break
                status = "not_configured"
            except Exception:
                status = "invalid_config"
                break
    return {
        "id": client,
        "name": str(meta.get("name", client)),
        "category": str(meta.get("category", "secondary")),
        "verification_status": str(meta.get("verification_status", "UNVERIFIED")),
        "status_label": str(meta.get("status_label", "")),
        "status_note": str(meta.get("status_note", "")),
        "reload_hint": str(meta.get("reload_hint", "")),
        "default_scope": default_scope,
        "format": fmt,
        "connection_state": status,
        "configuration_state": "configured" if status == "connected" else status,
        "live_connection": "unknown",
        "target_path": str(target_path) if target_path is not None else target_label,
        "supports_auto_edit": client != "jetbrains",
    }


@dataclass
class UIAppState:
    host: str = "127.0.0.1"
    port: int = 8766
    allowed_roots: tuple[Path, ...] = ()
    registry_path: Path = field(default_factory=_registry_file)
    model_root: Path | None = None
    session_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    csrf_token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _repos: list[Path] = field(default_factory=list)
    _managers: dict[Path, WorkspaceLifecycleManager] = field(default_factory=dict)
    _errors: list[dict[str, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not is_loopback_host(self.host):
            raise WorkspaceSecurityError(
                "Local UI server refuses non-loopback bind; use 127.0.0.1 or ::1."
            )
        self.allowed_roots = normalize_allowed_roots(self.allowed_roots)
        self._repos = _load_authorized_repos(self.registry_path)

    def record_error(self, area: str, message: str) -> None:
        with self._lock:
            self._errors.append({"area": area, "message": message[:240]})
            if len(self._errors) > 20:
                self._errors = self._errors[-20:]

    def recent_errors(self) -> list[dict[str, str]]:
        with self._lock:
            return list(reversed(self._errors))

    def validate_and_authorize(self, raw_path: str) -> Path:
        if not raw_path or "\x00" in raw_path or "://" in raw_path:
            raise WorkspaceSecurityError("Supply a valid local directory path.")
        p = Path(raw_path).expanduser()
        if not p.exists():
            raise WorkspaceSecurityError(f"Directory does not exist: {raw_path}")
        canon = Path(os.path.realpath(p))
        if not canon.is_dir():
            raise WorkspaceSecurityError(f"Not a directory: {canon}")
        if is_forbidden_workspace_root(canon):
            raise WorkspaceSecurityError(
                "Refusing home directory or filesystem root. Choose a specific project folder."
            )
        if self.allowed_roots and not is_within_allowed_roots(canon, self.allowed_roots):
            raise WorkspaceSecurityError(
                "Directory is outside configured --allowed-root boundaries."
            )
        return canon

    def list_repos(self) -> list[Path]:
        with self._lock:
            return list(self._repos)

    def add_repo(self, raw_path: str) -> Path:
        canon = self.validate_and_authorize(raw_path)
        with self._lock:
            if canon not in self._repos:
                self._repos.append(canon)
                _save_authorized_repos(self.registry_path, self._repos)
        return canon

    def remove_repo(self, raw_path: str) -> bool:
        canon = Path(os.path.realpath(Path(raw_path).expanduser()))
        mgr: WorkspaceLifecycleManager | None = None
        with self._lock:
            if canon not in self._repos:
                return False
            self._repos = [r for r in self._repos if r != canon]
            mgr = self._managers.pop(canon, None)
            _save_authorized_repos(self.registry_path, self._repos)
        if mgr is not None:
            mgr.close()
        return True

    def get_authorized_repo(self, raw_path: str) -> Path:
        canon = Path(os.path.realpath(Path(raw_path).expanduser()))
        with self._lock:
            if canon not in self._repos:
                raise WorkspaceSecurityError(
                    "Repository is not authorized in this UI session. Add it first."
                )
        return canon

    def manager_for(self, repo: Path) -> WorkspaceLifecycleManager:
        with self._lock:
            mgr = self._managers.get(repo)
            if mgr is None:
                mgr = WorkspaceLifecycleManager(
                    repo,
                    config=LifecycleConfig(auto_first_index=False, live_sync=True),
                )
                self._managers[repo] = mgr
            return mgr

    def repo_summary(self, repo: Path) -> dict[str, Any]:
        mgr = self.manager_for(repo)
        lc = mgr.status()
        idx = get_index_status(repo, check_live=False)
        cdir = Path(str(idx["cache_dir"]))
        disk_bytes: int | None = None
        if cdir.is_dir():
            bd = measure_cache_breakdown(cdir)
            disk_bytes = int(bd["total_apparent_bytes"])
        pol = IndexPolicy()
        return {
            "path": str(repo),
            "name": repo.name,
            "workspace_id": str(idx.get("workspace_id", "")),
            "ready": bool(idx.get("ready", False)),
            "lifecycle": lc,
            "generation": int(idx.get("generation", 0) or 0),
            "freshness": str(idx.get("freshness", "unknown")),
            "dirty_count": int(idx.get("dirty_count", 0) or 0),
            "searchable_count": int(idx.get("searchable_count", 0) or 0),
            "partial_count": int(idx.get("partial_count", 0) or 0),
            "last_reconcile": idx.get("last_reconcile"),
            "degraded_reasons": list(idx.get("degraded_reasons", ())),
            "disk_bytes": disk_bytes,
            "exclusions": {
                "respect_gitignore": pol.respect_gitignore,
                "include_hidden": pol.include_hidden,
                "exclude_build_dirs": pol.exclude_build_dirs,
                "excluded_dirs": sorted(pol.excluded_dirs),
                "build_dirs": sorted(pol.build_dirs),
                "max_file_bytes": pol.max_file_bytes,
            },
        }

    def close(self) -> None:
        with self._lock:
            mgrs = list(self._managers.values())
            self._managers.clear()
        for m in mgrs:
            m.close()


class _SecurityHeadersAndHostGuard:
    def __init__(self, app: ASGIApp, state: UIAppState) -> None:
        self._app = app
        self._state = state

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        hdrs = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}
        host_raw = hdrs.get("host", "").strip()
        host_only = (
            host_raw.rsplit(":", 1)[0]
            if not host_raw.startswith("[")
            else host_raw.split("]")[0] + "]"
        )
        if host_raw and not is_loopback_host(host_only):
            resp = JSONResponse({"ok": False, "error": "Invalid Host header"}, status_code=400)
            await resp(scope, receive, send)
            return

        origin = hdrs.get("origin", "").strip()
        if origin:
            from urllib.parse import urlparse

            parsed_o = urlparse(origin)
            o_host = parsed_o.hostname or ""
            o_port = parsed_o.port
            expected_port = self._state.port
            host_port_s = (
                host_raw.rsplit(":", 1)[1]
                if ":" in host_raw and not host_raw.endswith("]")
                else ""
            )
            if host_port_s.isascii() and host_port_s.isdigit():
                expected_port = int(host_port_s)
            if (
                parsed_o.scheme not in ("http", "https")
                or not is_loopback_host(o_host)
                or (o_port is not None and o_port != expected_port)
                or (o_port is None and expected_port not in (80, 443))
            ):
                resp = JSONResponse(
                    {"ok": False, "error": "Cross-origin rejected"}, status_code=403
                )
                await resp(scope, receive, send)
                return

        if scope.get("path", "").startswith("/api/") and hdrs.get("sec-fetch-site") == "cross-site":
            resp = JSONResponse(
                {"ok": False, "error": "Cross-site fetch rejected"}, status_code=403
            )
            await resp(scope, receive, send)
            return

        async def _send_sec(message: Any) -> None:
            if message["type"] == "http.response.start":
                out_h = list(message.get("headers", []))
                out_h.extend(
                    [
                        (b"content-security-policy", _CSP_HEADER.encode("ascii")),
                        (b"x-content-type-options", b"nosniff"),
                        (b"x-frame-options", b"DENY"),
                        (b"referrer-policy", b"no-referrer"),
                        (b"cache-control", b"no-store"),
                    ]
                )
                message = {**message, "headers": out_h}
            await send(message)

        await self._app(scope, receive, _send_sec)


def _is_authenticated(request: Request, state: UIAppState) -> bool:
    auth = request.headers.get("authorization", "")
    if auth.startswith("Bearer ") and hmac.compare_digest(
        auth[7:].strip(), state.session_token
    ):
        return True
    tok_hdr = request.headers.get("x-ontograph-token", "")
    if tok_hdr and hmac.compare_digest(tok_hdr, state.session_token):
        return True
    cookie = request.cookies.get(_SESSION_COOKIE, "")
    return bool(cookie and hmac.compare_digest(cookie, state.session_token))


def _check_csrf(request: Request, state: UIAppState) -> bool:
    supplied = request.headers.get("x-ontograph-csrf", "")
    return bool(supplied and hmac.compare_digest(supplied, state.csrf_token))


def _require_auth(
    request: Request, state: UIAppState, *, mutating: bool = False
) -> JSONResponse | None:
    if not _is_authenticated(request, state):
        return JSONResponse({"ok": False, "error": "Authentication required"}, status_code=401)
    if mutating and not _check_csrf(request, state):
        return JSONResponse({"ok": False, "error": "Invalid CSRF token"}, status_code=403)
    return None


def _build_troubleshooting(
    runtime: dict[str, Any],
    repos: list[dict[str, Any]],
    clients: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not runtime.get("mcp_installed"):
        items.append(
            {
                "id": "mcp_missing",
                "severity": "error",
                "title": "MCP SDK is not installed",
                "summary": "OntoGraph needs its optional [mcp] extra before editors can connect.",
                "action_label": "Run ./scripts/install.sh",
                "detail": "Install inside the isolated OntoGraph environment with `[mcp]`.",
            }
        )
    gnn = runtime["rankers"]["compact_gnn"]
    lgb = runtime["rankers"]["lgb_tuned"]
    if not gnn["runtime_installed"] or not gnn["bundle_verified"]:
        active_desc = (
            "LightGBM (fast)"
            if (lgb["runtime_installed"] and lgb["bundle_verified"])
            else "deterministic C1 (light)"
        )
        action_lbl = (
            "Provision local model bundle"
            if gnn["runtime_installed"] and not gnn["bundle_verified"]
            else "Install optional runtime"
        )
        items.append(
            {
                "id": "model_unavailable",
                "severity": "info",
                "title": "Learned bug ranker unavailable",
                "summary": (
                    f"Auto mode is currently using {active_desc}. "
                    "Pure-NumPy Compact GNN runs without PyTorch when a verified local bundle "
                    "is present."
                ),
                "action_label": action_lbl,
                "detail": json.dumps({"compact_gnn": gnn, "lgb_tuned": lgb}),
            }
        )
    for r in repos:
        st = r["lifecycle"]["state"]
        if st in ("DISCOVERING", "INDEXING", "FINALIZING", "UPDATING"):
            items.append(
                {
                    "id": f"indexing_{r['workspace_id']}",
                    "severity": "info",
                    "title": f"Indexing {r['name']}",
                    "summary": (
                        "OntoGraph is updating the index in the background. "
                        "Existing snapshots remain readable while updates finish."
                    ),
                    "action_label": "Pause or inspect progress",
                    "detail": json.dumps(r["lifecycle"]),
                }
            )
        elif st in ("NOT_INDEXED", "FAILED"):
            items.append(
                {
                    "id": f"unresolved_{r['workspace_id']}",
                    "severity": "warn",
                    "title": f"{r['name']} needs indexing",
                    "summary": r["lifecycle"].get("recovery_hint")
                    or "Build the initial local index so agents can query this project.",
                    "action_label": "Start indexing",
                    "detail": json.dumps(r["lifecycle"]),
                }
            )
    if not repos:
        items.append(
            {
                "id": "workspace_unresolved",
                "severity": "warn",
                "title": "No authorized repository yet",
                "summary": "Authorize a project folder so OntoGraph can index it locally.",
                "action_label": "Add repository",
                "detail": "OntoGraph never scans your home directory automatically.",
            }
        )
    if not any(c["connection_state"] == "connected" for c in clients):
        items.append(
            {
                "id": "ide_disconnected",
                "severity": "info",
                "title": "No editor configuration detected",
                "summary": (
                    "Connect one of the supported editors to let your AI agent query OntoGraph."
                ),
                "action_label": "Open guided setup",
                "detail": "Existing IDE settings and JSONC comments are preserved with backups.",
            }
        )
    return items


def build_ui_app(state: UIAppState) -> Starlette:
    async def index_page(_request: Request) -> Response:
        return FileResponse(_ASSETS_DIR / "index.html", media_type="text/html; charset=utf-8")

    async def styles_css(_request: Request) -> Response:
        return FileResponse(_ASSETS_DIR / "styles.css", media_type="text/css; charset=utf-8")

    async def app_js(_request: Request) -> Response:
        return FileResponse(
            _ASSETS_DIR / "app.js", media_type="application/javascript; charset=utf-8"
        )

    async def auth_session(request: Request) -> JSONResponse:
        if not _is_authenticated(request, state):
            return JSONResponse({"ok": False, "error": "Invalid session token"}, status_code=401)
        resp = JSONResponse({"ok": True, "csrf_token": state.csrf_token, "version": __version__})
        resp.set_cookie(
            key=_SESSION_COOKIE,
            value=state.session_token,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return resp

    async def api_overview(request: Request) -> JSONResponse:
        err = _require_auth(request, state)
        if err is not None:
            return err
        env_ok, env_notes = _check_environment()
        rt = inspect_runtime_status(model_root=state.model_root)
        repo_paths = state.list_repos()
        repos = [state.repo_summary(r) for r in repo_paths]
        active_ws = repo_paths[0] if repo_paths else None
        clients = [_inspect_client_connection(cid, active_ws) for cid in ALL_CLIENTS]
        mem = read_proc_memory_bytes()
        rss_mib = round(mem["vm_rss_bytes"] / (1024 * 1024), 2) if mem["vm_rss_bytes"] > 0 else None
        hwm_mib = round(mem["vm_hwm_bytes"] / (1024 * 1024), 2) if mem["vm_hwm_bytes"] > 0 else None
        croot = default_cache_root()
        free_mib: float | None = None
        with contextlib.suppress(OSError):
            du = shutil.disk_usage(croot if croot.exists() else Path.cwd())
            free_mib = round(du.free / (1024 * 1024), 1)
        exe = resolve_ontograph_executable()
        gnn_r = rt["rankers"]["compact_gnn"]
        lgb_r = rt["rankers"]["lgb_tuned"]
        if gnn_r["runtime_installed"] and gnn_r["bundle_verified"]:
            active_ranker = "compact_gnn (preferred in auto)"
        elif lgb_r["runtime_installed"] and lgb_r["bundle_verified"]:
            active_ranker = "lgb_tuned (fallback in auto)"
        else:
            active_ranker = "light_c1 (zero-ML auto)"
        return JSONResponse(
            {
                "ok": True,
                "version": __version__,
                "environment": {
                    "ok": env_ok,
                    "notes": env_notes,
                    "executable": str(exe) if exe else None,
                },
                "runtime": rt,
                "active_ranker_policy": active_ranker,
                "resources": {
                    "rss_mib": rss_mib,
                    "peak_hwm_mib": hwm_mib,
                    "free_disk_mib": free_mib,
                    "max_concurrent_jobs": 1,
                },
                "repositories": repos,
                "clients": clients,
                "troubleshooting": _build_troubleshooting(rt, repos, clients),
                "recent_errors": state.recent_errors(),
                "manifest_channel": load_install_manifest().get("channel", "private_preview"),
            }
        )

    async def api_add_repo(request: Request) -> JSONResponse:
        err = _require_auth(request, state, mutating=True)
        if err is not None:
            return err
        try:
            body = await request.json()
            raw_p = str(body.get("path", "")).strip()
            canon = state.add_repo(raw_p)
            if body.get("start_index", False):
                state.manager_for(canon).start_background_index(force_reconcile=True)
            return JSONResponse({"ok": True, "repository": state.repo_summary(canon)})
        except (WorkspaceSecurityError, ValueError) as exc:
            state.record_error("repository", str(exc))
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=403)
        except Exception as exc:
            state.record_error("repository", str(exc))
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_remove_repo(request: Request) -> JSONResponse:
        err = _require_auth(request, state, mutating=True)
        if err is not None:
            return err
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "Invalid JSON body"}, status_code=400)
        raw_p = str(body.get("path", "")).strip() if isinstance(body, dict) else ""
        if not raw_p or "\x00" in raw_p:
            return JSONResponse({"ok": False, "error": "Repository path required"}, status_code=400)
        ok = state.remove_repo(raw_p)
        return JSONResponse({"ok": ok, "removed": ok}, status_code=200 if ok else 404)

    async def api_repo_action(request: Request) -> JSONResponse:
        err = _require_auth(request, state, mutating=True)
        if err is not None:
            return err
        try:
            body = await request.json()
            repo = state.get_authorized_repo(str(body.get("path", "")))
            action = str(body.get("action", "")).strip().lower()
            mgr = state.manager_for(repo)
            if action == "start":
                mgr.start_background_index(force_reconcile=bool(body.get("force", False)))
            elif action == "reindex":
                mgr.start_background_index(force_reconcile=True)
            elif action == "pause":
                mgr.pause()
            elif action == "resume":
                mgr.resume()
            elif action == "cancel":
                mgr.cancel(timeout_s=2.0)
            else:
                return JSONResponse(
                    {"ok": False, "error": f"Unknown action: {action}"}, status_code=400
                )
            return JSONResponse({"ok": True, "repository": state.repo_summary(repo)})
        except WorkspaceSecurityError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=403)

    async def api_client_preview(request: Request) -> JSONResponse:
        err = _require_auth(request, state, mutating=True)
        if err is not None:
            return err
        try:
            body = await request.json()
            cid = str(body.get("client", "")).strip()
            if cid not in ALL_CLIENTS:
                return JSONResponse(
                    {"ok": False, "error": f"Unsupported client: {cid}"}, status_code=400
                )
            repo = state.get_authorized_repo(str(body.get("workspace", "")))
            scope = str(body.get("scope", "auto"))
            dynamic = bool(body.get("dynamic", False))
            mode = str(body.get("mode", "auto"))
            wire_fmt = str(body.get("wire_format", "markdown")).strip().lower()
            if wire_fmt not in ("markdown", "json"):
                wire_fmt = "markdown"
            tool_prof = str(body.get("tool_profile", "compact")).strip().lower()
            if tool_prof not in ("compact", "full"):
                tool_prof = "compact"
            exe = resolve_ontograph_executable()
            cmd_bin = str(exe) if exe else "ontograph"
            cfg = generate_client_config(
                cid,
                repo,
                command=cmd_bin,
                bug_mode=mode,
                dynamic_workspace=dynamic,
                allowed_roots=tuple(str(r) for r in state.allowed_roots),
                scope=scope,
                wire_format=wire_fmt,  # type: ignore[arg-type]
                tool_profile=tool_prof,  # type: ignore[arg-type]
            )
            target, disp, root_key = _resolve_target_path(cid, repo, scope)
            meta = _client_meta(cid)
            fmt = str(meta.get("format", "json"))
            diff_text = ""
            if target is not None and target.exists():
                cur_txt = target.read_text(encoding="utf-8")
                try:
                    if fmt == "toml":
                        cand, _at, _rt = _merge_toml_text(
                            cur_txt, cfg.content, server_name="ontograph"
                        )
                    else:
                        cand, _aj, _rj = _merge_json_text(
                            cur_txt, cfg.content, root_key=root_key, server_name="ontograph"
                        )
                    diff_text = "\n".join(
                        difflib.unified_diff(
                            cur_txt.splitlines(),
                            cand.splitlines(),
                            fromfile=str(target),
                            tofile=f"{target} (proposed)",
                            lineterm="",
                        )
                    )
                except Exception as exc:
                    diff_text = f"Preview error: {exc}"
            return JSONResponse(
                {
                    "ok": True,
                    "client": cid,
                    "target": str(target) if target else disp,
                    "supports_auto_edit": target is not None,
                    "snippet": cfg.content,
                    "diff": diff_text,
                    "notes": list(cfg.notes),
                }
            )
        except WorkspaceSecurityError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=403)

    async def api_client_apply(request: Request) -> JSONResponse:
        err = _require_auth(request, state, mutating=True)
        if err is not None:
            return err
        try:
            body = await request.json()
            cid = str(body.get("client", "")).strip()
            if cid not in ALL_CLIENTS:
                return JSONResponse(
                    {"ok": False, "error": f"Unsupported client: {cid}"}, status_code=400
                )
            repo = state.get_authorized_repo(str(body.get("workspace", "")))
            disconnect = bool(body.get("disconnect", False))
            scope = str(body.get("scope", "auto"))
            dynamic = bool(body.get("dynamic", False))
            mode = str(body.get("mode", "auto"))
            wire_fmt = str(body.get("wire_format", "markdown")).strip().lower()
            if wire_fmt not in ("markdown", "json"):
                wire_fmt = "markdown"
            tool_prof = str(body.get("tool_profile", "compact")).strip().lower()
            if tool_prof not in ("compact", "full"):
                tool_prof = "compact"
            install_rules = bool(body.get("install_rules", True))
            target, disp, root_key = _resolve_target_path(cid, repo, scope)
            anchor = Path.home() if (target is not None and disp.startswith("~/")) else repo
            meta = _client_meta(cid)
            fmt = str(meta.get("format", "json"))
            exe = resolve_ontograph_executable()
            snippet = ""
            if not disconnect:
                snippet = generate_client_config(
                    cid,
                    repo,
                    command=str(exe) if exe else "ontograph",
                    bug_mode=mode,
                    dynamic_workspace=dynamic,
                    allowed_roots=tuple(str(r) for r in state.allowed_roots),
                    scope=scope,
                    wire_format=wire_fmt,  # type: ignore[arg-type]
                    tool_profile=tool_prof,  # type: ignore[arg-type]
                ).content
            res = apply_config_update(
                target=target,
                anchor_dir=anchor,
                workspace_root=repo,
                fmt=fmt,
                root_key=root_key,
                server_name="ontograph",
                snippet_text=snippet,
                disconnect=disconnect,
            )
            rules_action: str | None = None
            if not disconnect and install_rules:
                with contextlib.suppress(Exception):
                    r_res = apply_rules_update(
                        client=cid, workspace_root=repo, server_name="ontograph"
                    )
                    rules_action = r_res.action
            return JSONResponse(
                {
                    "ok": res.action != "manual" or disconnect is False,
                    "action": res.action,
                    "target": str(res.target_path) if res.target_path else disp,
                    "backup_path": str(res.backup_path) if res.backup_path else None,
                    "reason": res.reason,
                    "rules_action": rules_action,
                }
            )
        except Exception as exc:
            state.record_error("client_config", str(exc))
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_handshake(request: Request) -> JSONResponse:
        err = _require_auth(request, state, mutating=True)
        if err is not None:
            return err
        try:
            body = await request.json()
            repo = state.get_authorized_repo(str(body.get("workspace", "")))
            ok, detail = await anyio.to_thread.run_sync(
                lambda: verify_stdio_handshake(repo, mode="auto")
            )
            return JSONResponse({"ok": ok, "handshake": detail})
        except WorkspaceSecurityError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=403)
        except Exception as exc:
            state.record_error("handshake", str(exc))
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_diagnostics(request: Request) -> JSONResponse:
        err = _require_auth(request, state)
        if err is not None:
            return err
        ws_param = request.query_params.get("workspace", "")
        if not ws_param:
            return JSONResponse(
                {"ok": False, "error": "workspace parameter required"}, status_code=400
            )
        try:
            repo = state.get_authorized_repo(ws_param)
            idx = get_index_status(repo, check_live=False)
            cdir = Path(str(idx["cache_dir"]))
            return JSONResponse(
                {
                    "ok": True,
                    "workspace": str(repo),
                    "cache_exists": cdir.is_dir(),
                    "status": idx,
                    "lifecycle": state.manager_for(repo).status(),
                }
            )
        except WorkspaceSecurityError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=403)

    routes = [
        Route("/", index_page, methods=["GET"]),
        Route("/styles.css", styles_css, methods=["GET"]),
        Route("/app.js", app_js, methods=["GET"]),
        Route("/api/auth/session", auth_session, methods=["POST"]),
        Route("/api/overview", api_overview, methods=["GET"]),
        Route("/api/repositories", api_add_repo, methods=["POST"]),
        Route("/api/repositories", api_remove_repo, methods=["DELETE"]),
        Route("/api/repositories/action", api_repo_action, methods=["POST"]),
        Route("/api/clients/preview", api_client_preview, methods=["POST"]),
        Route("/api/clients/apply", api_client_apply, methods=["POST"]),
        Route("/api/handshake", api_handshake, methods=["POST"]),
        Route("/api/diagnostics", api_diagnostics, methods=["GET"]),
    ]
    app = Starlette(routes=routes)
    app.add_middleware(_SecurityHeadersAndHostGuard, state=state)
    return app


def run_ui_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8766,
    initial_workspace: Path | None = None,
    allowed_roots: tuple[Path, ...] = (),
    model_root: Path | None = None,
    open_browser: bool = False,
) -> None:
    import webbrowser

    import uvicorn

    state = UIAppState(
        host=host,
        port=port,
        allowed_roots=allowed_roots,
        model_root=model_root,
    )
    if initial_workspace is not None:
        with contextlib.suppress(WorkspaceSecurityError):
            state.add_repo(str(initial_workspace))
    app = build_ui_app(state)
    url = f"http://{host}:{port}/#token={state.session_token}"
    print(f"OntoGraph Local Setup UI: {url}", flush=True)
    if open_browser:
        with contextlib.suppress(Exception):
            webbrowser.open(url)
    try:
        uvicorn.run(
            app,
            host=host,
            port=port,
            log_level="warning",
            access_log=False,
            proxy_headers=False,
            server_header=False,
        )
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        state.close()


__all__ = [
    "UIAppState",
    "build_ui_app",
    "run_ui_server",
]
