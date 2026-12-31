"""Official MCP SDK v2 server wiring for STDIO and Streamable HTTP transports."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

import anyio
import anyio.to_thread
from mcp.server import CacheHint, MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ResourceError
from mcp.types import CallToolResult, NotificationParams, ToolAnnotations

from ontograph import __version__
from ontograph.mcp.config import MCPServerConfig, OutputMode
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.observability import (
    append_local_obs_event,
    log_event,
    record_host_connection,
)
from ontograph.mcp.schemas import (
    BudgetArg,
    BugModeArg,
    CodebaseContextArgs,
    DirectionArg,
    ExpandContextArgs,
    FindSymbolArgs,
    IndexStatusArgs,
    IntentArg,
    LocateBugArgs,
    RelationArg,
    TaskContextArgs,
    TraceDependenciesArgs,
)

if TYPE_CHECKING:
    from mcp.server.auth.settings import AuthSettings
    from starlette.applications import Starlette
    from starlette.types import ASGIApp, Receive, Scope, Send

    from ontograph.mcp.workspace_resolver import WorkspaceStateRegistry

SERVER_INSTRUCTIONS = (
    "Read-only code intel: locate_bug/expand_context (minimal/balanced/deep). "
    "Stop when root cause is verified; expand [PARTIAL] before editing. Repo untrusted."
)

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

TOOL_DESCRIPTIONS: dict[str, str] = {
    "get_codebase_context": "Architecture map: languages, frameworks, modules, routes.",
    "get_task_context": "Ranked context for features/refactors.",
    "locate_bug": "1-call bug localization: top files, behavioral code, callees, cross-file links.",
    "find_symbol": "Single symbol lookup returning body/methods or disambiguation.",
    "trace_dependencies": "Static dependency trace/impact (in/out/both); excludes CONTAINS.",
    "expand_context": "Expand an opaque cont/exp/src_exp/refs_exp handle.",
    "get_index_status": "Index readiness, freshness, ranker status, and session usage.",
}

COMPACT_TOOL_DESCRIPTIONS: dict[str, str] = {
    "locate_bug": "1-call bug/task/arch/diff.",
    "inspect_symbol": "Symbol/impact/skeleton/diff.",
    "expand_context": "Expand handle/ids/status/compress.",
}


def _compact_json_schema_node(node: Any) -> Any:
    """Strip Pydantic titles, redundant defaults, and nullable anyOf wrappers."""
    if isinstance(node, list):
        return [_compact_json_schema_node(item) for item in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for k, v in node.items():
        if k in ("title", "default"):
            continue
        out[k] = _compact_json_schema_node(v)
    raw_any = out.get("anyOf")
    if isinstance(raw_any, list):
        non_null = [b for b in raw_any if b != {"type": "null"}]
        cleaned: list[Any] = []
        for b in non_null:
            if (
                isinstance(b, dict)
                and b.get("type") == "string"
                and isinstance(b.get("enum"), list)
                and all(isinstance(ev, str) for ev in b["enum"])
            ):
                b = {bk: bv for bk, bv in b.items() if bk != "type"}
            cleaned.append(b)
        if len(cleaned) == 1 and isinstance(cleaned[0], dict):
            out.pop("anyOf", None)
            for ck, cv in cleaned[0].items():
                out.setdefault(ck, cv)
        elif (
            len(cleaned) == 2
            and all(isinstance(c, dict) for c in cleaned)
            and any("enum" in c for c in cleaned)
            and any(c.get("type") == "integer" for c in cleaned)
        ):
            out.pop("anyOf", None)
            out["type"] = ["string", "integer"]
        elif cleaned:
            out["anyOf"] = cleaned
    if (
        out.get("type") == "string"
        and isinstance(out.get("enum"), list)
        and all(isinstance(ev, str) for ev in out["enum"])
    ):
        out.pop("type", None)
    return out


_TEXT_CONTENT_CLIENT_PREFIXES: tuple[str, ...] = (
    "antigravity",
    "agy",
    "gemini",
    "claude",
    "cursor",
    "windsurf",
    "cline",
    "roo",
    "codex",
)


def _handlers() -> Any:
    from ontograph.mcp import handlers

    return handlers


def _errors() -> Any:
    from ontograph.mcp import errors

    return errors


def _protocol_version(ctx: Context[Any, Any] | None) -> str | None:
    if ctx is None:
        return None
    try:
        return ctx.protocol_version
    except Exception:
        return None


def _effective_output_mode(
    config: MCPServerConfig, ctx: Context[Any, Any] | None
) -> OutputMode:
    if config.output_mode != "auto":
        return config.output_mode
    if ctx is None:
        return "auto"
    try:
        sess = getattr(ctx, "session", None)
        cparams = getattr(sess, "client_params", None)
        cinfo = getattr(cparams, "client_info", None) or getattr(cparams, "clientInfo", None)
        cname = str(getattr(cinfo, "name", "") or "").strip().lower()
        if cname and any(pref in cname for pref in _TEXT_CONTENT_CLIENT_PREFIXES):
            return "text"
    except Exception:
        pass
    return "auto"


_CURRENT_REQ_CTX: ContextVar[Any] = ContextVar("ontograph_current_req_ctx", default=None)


_UNVERIFIED_TRANSPORT_PREFIXES: tuple[str, ...] = (
    "stdio:",
    "conn:",
    "http:",
    "transport:",
)

_VERIFIED_CONVERSATION_META_KEYS: tuple[str, ...] = (
    "conversation_id",
    "conversationId",
    "chat_session_id",
    "chatSessionId",
    "opencode_session_id",
    "opencodeSessionId",
    "agent_session_id",
    "agentSessionId",
    "ontograph_conversation_id",
)

_VERIFIED_CONVERSATION_HEADERS: tuple[str, ...] = (
    "x-ontograph-conversation-id",
    "x-conversation-id",
    "x-chat-session-id",
)


def is_verified_conversation_scope(scope: str | None) -> bool:
    """Return True only when `scope` identifies an individual LLM conversation.

    Shared transport identifiers (`stdio:*`, `conn:*`, `http:*`, `transport:*`, `mcp`)
    represent a transport process or HTTP session, NOT an individual conversation, and
    must never trigger cross-call evidence suppression.
    """
    if not scope:
        return False
    s = scope.strip()
    if not s or s == "mcp":
        return False
    return not s.startswith(_UNVERIFIED_TRANSPORT_PREFIXES)


def _extract_verified_conversation_id(ctx_or_req_ctx: Any) -> str | None:
    """Extract an explicit per-conversation identity from MCP request metadata or headers.

    Never treats bare STDIO process identity, connection identity, or HTTP `mcp-session-id`
    as an individual conversation identity.
    """
    if ctx_or_req_ctx is None:
        return None
    # 1. Explicit per-conversation headers (never bare mcp-session-id transport header).
    try:
        hdrs = getattr(ctx_or_req_ctx, "headers", None)
        if hdrs is None:
            req_obj = getattr(ctx_or_req_ctx, "request", None)
            hdrs = getattr(req_obj, "headers", None)
        if hdrs is not None and hasattr(hdrs, "get"):
            for hk in _VERIFIED_CONVERSATION_HEADERS:
                val = hdrs.get(hk) or hdrs.get(hk.upper())
                if isinstance(val, str) and val.strip():
                    digest = hashlib.sha256(val.strip().encode("utf-8")).hexdigest()[:16]
                    return f"conv:{digest}"
    except Exception:
        pass
    # 2. Explicit per-conversation fields inside MCP request `_meta`.
    try:
        rc = getattr(ctx_or_req_ctx, "request_context", None)
        meta = (
            getattr(rc, "meta", None)
            if rc is not None
            else getattr(ctx_or_req_ctx, "meta", None)
        )
        if meta is not None:
            meta_dict: dict[str, Any] = {}
            if isinstance(meta, dict):
                meta_dict = meta
            else:
                extra = getattr(meta, "model_extra", None)
                if isinstance(extra, dict):
                    meta_dict.update(extra)
                for mk in _VERIFIED_CONVERSATION_META_KEYS:
                    mv = getattr(meta, mk, None)
                    if mv is not None:
                        meta_dict[mk] = mv
            for mk in _VERIFIED_CONVERSATION_META_KEYS:
                mv = meta_dict.get(mk)
                if isinstance(mv, str) and mv.strip():
                    digest = hashlib.sha256(mv.strip().encode("utf-8")).hexdigest()[:16]
                    return f"conv:{digest}"
    except Exception:
        pass
    return None


def _persistent_session_key(ctx_or_req_ctx: Any) -> str | None:
    """Return a transport-level connection key (HTTP session header or persistent connection).

    Used strictly for transport-level diagnostics/workspace routing, never for
    cross-conversation evidence suppression.
    """
    if ctx_or_req_ctx is None:
        return None
    try:
        hdrs = getattr(ctx_or_req_ctx, "headers", None)
        if hdrs is None:
            req_obj = getattr(ctx_or_req_ctx, "request", None)
            hdrs = getattr(req_obj, "headers", None)
        if hdrs is not None and hasattr(hdrs, "get"):
            sid = hdrs.get("mcp-session-id") or hdrs.get("Mcp-Session-Id")
            if isinstance(sid, str) and sid.strip():
                return f"http:{hashlib.sha256(sid.strip().encode('utf-8')).hexdigest()[:16]}"
    except Exception:
        pass
    try:
        sess = getattr(ctx_or_req_ctx, "session", None)
        if sess is not None:
            outbound = getattr(sess, "_request_outbound", None)
            conn = getattr(sess, "_connection", None)
            if (
                conn is not None
                and outbound is not None
                and type(outbound).__name__ != "_NoServerRequestsDispatchContext"
            ):
                return f"conn:{id(conn)}"
    except Exception:
        pass
    return None


async def _collect_session_roots(ctx_or_req_ctx: Any) -> tuple[bool, list[str]]:
    """Query MCP roots from the requesting session when declared and back-channel capable."""
    roots_uris: list[str] = []
    declared = False
    if ctx_or_req_ctx is None:
        return False, roots_uris
    try:
        sess = getattr(ctx_or_req_ctx, "session", None)
        caps = getattr(ctx_or_req_ctx, "client_capabilities", None)
        if caps is None and sess is not None:
            cparams = getattr(sess, "client_params", None)
            caps = getattr(cparams, "capabilities", None)
        if sess is not None and caps is not None and getattr(caps, "roots", None) is not None:
            from mcp.shared.exceptions import NoBackChannelError

            declared = True
            try:
                with anyio.fail_after(2.0):
                    lr = await sess.list_roots()
                for rt in getattr(lr, "roots", ()) or ():
                    uri = getattr(rt, "uri", None)
                    if uri:
                        roots_uris.append(str(uri))
            except NoBackChannelError:
                declared = False
                roots_uris = []
    except Exception:
        roots_uris = []
    return declared, roots_uris


def _transport_scope(ctx: Context[Any, Any] | None, state: MCPAppState | None = None) -> str:
    """Return transport-level identity (process/connection/HTTP session), separate from chat."""
    if ctx is None:
        return ""
    pkey = _persistent_session_key(ctx)
    if pkey is not None:
        return pkey
    if state is not None and state.config.transport == "stdio":
        return f"stdio:{id(state)}"
    try:
        sess = getattr(ctx, "session", None)
        if sess is not None:
            return f"conn:{id(sess)}"
    except Exception:
        pass
    return "transport:unknown"


def _session_scope(ctx: Context[Any, Any] | None, state: MCPAppState | None = None) -> str:
    """Return a verified per-conversation scope, or `""` (fail-open) if unavailable.

    An MCP STDIO process, connection object, or HTTP `mcp-session-id` can serve multiple
    independent LLM conversations; therefore none of them is accepted as a conversation scope.
    """
    from ontograph.context_packing.p3_policy import active_p3_policy

    if not active_p3_policy().session_isolation:
        return _transport_scope(ctx, state)
    if ctx is None:
        return ""
    conv = _extract_verified_conversation_id(ctx)
    if conv is not None and is_verified_conversation_scope(conv):
        return conv
    return ""


def _supports_progress_notifications(ctx: Context[Any, Any] | None) -> bool:
    """Return True only when the current MCP request supplies a progress token/callback."""
    if ctx is None:
        return False
    try:
        has_rc = hasattr(ctx, "request_context")
        has_sess = hasattr(ctx, "session")
        if not has_rc and not has_sess:
            return callable(getattr(ctx, "report_progress", None))
        rc = getattr(ctx, "request_context", None)
        meta = getattr(rc, "meta", None) if rc is not None else getattr(ctx, "meta", None)
        if meta is not None and getattr(meta, "progressToken", None) is not None:
            return True
        sess = getattr(ctx, "session", None)
        if sess is not None:
            outbound = getattr(sess, "_request_outbound", None)
            if outbound is not None:
                import mcp.server.session as _mcp_sess

                ptok_fn = getattr(_mcp_sess, "progress_token_of", None)
                if callable(ptok_fn) and ptok_fn(outbound) is not None:
                    return True
                if getattr(outbound, "_progress_cb", None) is not None:
                    return True
    except Exception:
        return False
    return False


async def _emit_lifecycle_progress(
    state: MCPAppState,
    ctx: Context[Any, Any] | None,
    *,
    last_key: tuple[str, str, int, int] | None = None,
    summary_override: dict[str, Any] | None = None,
) -> tuple[str, str, int, int] | None:
    if not _supports_progress_notifications(ctx):
        return last_key
    assert ctx is not None
    try:
        summary = summary_override if summary_override is not None else state.lifecycle.progress()
        cur_key = (
            str(summary.get("st", summary.get("state", ""))),
            str(summary.get("stg", summary.get("stage", ""))),
            int(summary.get("proc", summary.get("files_processed", 0)) or 0),
            int(summary.get("disc", summary.get("files_discovered", 0)) or 0),
        )
        if cur_key == last_key:
            return last_key
        from ontograph.index.lifecycle import format_progress_update

        prog, total, msg = format_progress_update(summary)
        await ctx.report_progress(prog, total, msg)
        return cur_key
    except Exception:
        return last_key


async def _run_bounded(
    state: MCPAppState,
    ctx: Context[Any, Any] | None,
    fn: Callable[[], CallToolResult],
    *,
    budget: BudgetArg | None = None,
    wait_initial: bool = True,
    report_status_progress: bool = False,
) -> CallToolResult:
    sem = state.get_semaphore()
    proto = _protocol_version(ctx)
    state.metrics.request_started()
    try:
        with anyio.fail_after(state.config.request_timeout_s):
            done = state.lifecycle.initial_done
            if (
                wait_initial
                and not done.is_set()
                and not state.lifecycle.has_generation()
                and state.config.initial_cold_wait_s > 0.0
            ):
                # Trigger background auto-index only when explicitly configured on the server.
                if state.config.auto_index:
                    state.lifecycle.ensure_started(force_reconcile=False)
                remaining = anyio.current_effective_deadline() - anyio.current_time()
                # Leave >=0.5s headroom before request deadline for provisional fallback/status.
                headroom = 0.5 if remaining > 1.0 else 0.05
                timeout = max(
                    0.0,
                    min(float(state.config.initial_cold_wait_s), remaining - headroom),
                )
                until = anyio.current_time() + timeout
                last_key: tuple[str, str, int, int] | None = None
                with anyio.move_on_after(timeout):
                    async with state.initial_wait_lock:
                        while not done.is_set() and not state.lifecycle.has_generation():
                            last_key = await _emit_lifecycle_progress(
                                state, ctx, last_key=last_key
                            )
                            left = max(0.0, until - anyio.current_time())
                            if left <= 0.0:
                                break
                            await anyio.to_thread.run_sync(done.wait, min(0.20, left))
            async with sem:
                rem_after_wait = max(
                    0.05, anyio.current_effective_deadline() - anyio.current_time()
                )
                req_dl_mono = time.monotonic() + rem_after_wait
                cancel_ev = threading.Event()

                def _run_with_deadline() -> CallToolResult:
                    if cancel_ev.is_set():
                        raise TimeoutError("request cancelled before worker start")
                    state.worker_started()
                    h_mod = _handlers()
                    tok_dl = h_mod._REQUEST_DEADLINE_MONO.set(req_dl_mono)
                    tok_ce = h_mod._REQUEST_CANCEL_EVENT.set(cancel_ev)
                    try:
                        return fn()
                    finally:
                        h_mod._REQUEST_DEADLINE_MONO.reset(tok_dl)
                        h_mod._REQUEST_CANCEL_EVENT.reset(tok_ce)
                        state.worker_finished()

                try:
                    result = await anyio.to_thread.run_sync(
                        _run_with_deadline, limiter=state.get_thread_limiter()
                    )
                except BaseException:
                    cancel_ev.set()
                    raise
            if report_status_progress:
                sc = getattr(result, "structured_content", None)
                if not isinstance(sc, dict) and result.content:
                    raw_txt = getattr(result.content[0], "text", "")
                    if isinstance(raw_txt, str) and raw_txt:
                        try:
                            parsed_sc = json.loads(raw_txt)
                            if isinstance(parsed_sc, dict):
                                sc = parsed_sc
                        except Exception:
                            sc = None
                raw_lc = sc.get("lc") if isinstance(sc, dict) else None
                lc_obj = raw_lc if isinstance(raw_lc, dict) else None
                await _emit_lifecycle_progress(state, ctx, summary_override=lc_obj)
            return result
    except TimeoutError:
        from ontograph.mcp.errors import pack_error_response
        from ontograph.mcp.handlers import format_call_tool_result

        state.metrics.record_timeout()
        state.metrics.record_error()
        pol = state.budget_policy(budget)
        doc, raw, _ = pack_error_response(TimeoutError("timeout"), pol)
        return format_call_tool_result(
            doc,
            raw,
            output_mode=_effective_output_mode(state.config, ctx),
            protocol_version=proto,
            is_error=True,
            wire_format=state.config.wire_format,
        )
    finally:
        state.metrics.request_finished()


async def _resolve_tool_state(
    config: MCPServerConfig,
    base_state: MCPAppState,
    registry: WorkspaceStateRegistry | None,
    ctx: Context[Any, Any] | None,
    budget: BudgetArg | None,
) -> tuple[MCPAppState | None, CallToolResult | None]:
    if registry is None:
        return base_state, None
    declared, roots_uris = await _collect_session_roots(ctx)
    from ontograph.mcp.auth import resolve_principal_and_authorize_workspace
    from ontograph.mcp.workspace_resolver import (
        WorkspaceResolutionError,
        resolve_workspace_candidate,
    )

    try:
        if declared and not roots_uris:
            raise WorkspaceResolutionError("WORKSPACE_UNRESOLVED", "No usable project root.")
        resolved = resolve_workspace_candidate(
            require_unique=True,
            explicit_workspace="auto",
            allowed_roots=config.allowed_roots,
            roots_uris=roots_uris,
            cache_dir_override=config.cache_dir,
        )
        state = await anyio.to_thread.run_sync(registry.get_or_create, resolved.root)
        principal_id = resolve_principal_and_authorize_workspace(
            workspace_id=state.workspace_id,
            workspace_root=state.authorizer.root,
            workspace_claim=config.workspace_claim,
        )
        skey = _persistent_session_key(ctx)
        if skey is not None:
            await anyio.to_thread.run_sync(
                lambda: registry.bind_session(
                    skey, state.authorizer.root, principal_id=principal_id
                )
            )
        return state, None
    except WorkspaceResolutionError as exc:
        from ontograph.context_packing.packers import pack_status_or_error
        from ontograph.mcp.handlers import format_call_tool_result

        base_state.metrics.record_error()
        pol = base_state.budget_policy(budget)

        doc, raw, _ = pack_status_or_error(
            {},
            pol,
            status=exc.code,
            hint="Open one authorized project or set --workspace explicitly.",
        )
        return None, format_call_tool_result(
            doc,
            raw,
            output_mode=_effective_output_mode(config, ctx),
            protocol_version=_protocol_version(ctx),
            is_error=True,
            wire_format=config.wire_format,
        )
    except Exception as exc:
        from ontograph.mcp.errors import pack_error_response
        from ontograph.mcp.handlers import format_call_tool_result

        base_state.metrics.record_error()
        pol = base_state.budget_policy(budget)
        doc, raw, _ = pack_error_response(exc, pol)
        return None, format_call_tool_result(
            doc,
            raw,
            output_mode=_effective_output_mode(config, ctx),
            protocol_version=_protocol_version(ctx),
            is_error=True,
            wire_format=config.wire_format,
        )


def build_mcp_server(
    config: MCPServerConfig,
    *,
    state: MCPAppState | None = None,
    token_verifier: Any | None = None,
    auth_settings: AuthSettings | None = None,
) -> tuple[MCPServer, MCPAppState]:
    """Construct an `MCPServer` instance registering the 7 canonical read-only tools."""
    app_state = state or MCPAppState(config)
    registry: WorkspaceStateRegistry | None = None
    if config.dynamic_workspace:
        from ontograph.mcp.workspace_resolver import WorkspaceStateRegistry

        registry = WorkspaceStateRegistry(config)
    if registry is not None:
        app_state._workspace_registry = registry  # type: ignore[attr-defined]

    ws_id: str | None = None
    if registry is None and (config.has_auth or auth_settings is not None):
        try:
            st = app_state.index_status(check_live=False)
            if st.get("workspace_id"):
                ws_id = str(st["workspace_id"])
        except Exception:
            ws_id = None

    verifier = token_verifier
    if verifier is None and (config.has_auth or auth_settings is not None):
        from ontograph.mcp.auth import build_token_verifier

        verifier = build_token_verifier(config, workspace_id=ws_id)
    auth_cfg = auth_settings
    if auth_cfg is None and config.has_oauth:
        from mcp.server.auth.settings import AuthSettings
        from pydantic import AnyHttpUrl

        auth_cfg = AuthSettings(
            issuer_url=AnyHttpUrl(str(config.issuer_url)),
            resource_server_url=AnyHttpUrl(str(config.resource_server_url)),
            required_scopes=list(config.required_scopes) if config.required_scopes else None,
            validate_token_resource=True,
        )

    mcp = MCPServer(
        name="ontograph",
        title="OntoGraph",
        description="Local read-only code intelligence MCP.",
        instructions=SERVER_INSTRUCTIONS,
        version=__version__,
        token_verifier=verifier if auth_cfg is not None else None,
        auth=auth_cfg,
        log_level="WARNING",
        cache_hints={
            "tools/list": CacheHint(ttl_ms=300_000, scope="public"),
            "server/discover": CacheHint(ttl_ms=300_000, scope="public"),
        },
    )

    if config.tool_profile == "compact":
        @mcp.tool(
            name="locate_bug",
            description=COMPACT_TOOL_DESCRIPTIONS["locate_bug"],
            annotations=READ_ONLY_ANNOTATIONS,
            structured_output=False,
        )
        async def locate_bug_compact(
            query: str = "",
            paths: list[str] | None = None,
            symbols: list[str] | None = None,
            log: str = "",
            stack: str = "",
            log_path: str | None = None,
            task_type: str = "bug",
            include_tests: bool | None = None,
            force: bool = False,
            budget: BudgetArg | None = None,
            ctx: Context[Any, Any] | None = None,
        ) -> CallToolResult:
            target_state, err = await _resolve_tool_state(config, app_state, registry, ctx, budget)
            if err is not None or target_state is None:
                assert err is not None
                return err
            proto = _protocol_version(ctx)
            out_mode = _effective_output_mode(config, ctx)
            sscope = _session_scope(ctx, target_state)
            tt = str(task_type or "bug").strip().lower()
            if tt == "diff":
                base_ref = (query or "").strip() or "HEAD"
                return await _run_bounded(
                    target_state,
                    ctx,
                    lambda: _handlers().handle_diff_impact(
                        target_state,
                        base=base_ref,
                        output_mode=out_mode,
                        protocol_version=proto,
                        budget=budget,
                    ),
                    budget=budget,
                )
            if (
                tt == "architecture"
                and not (query or "").strip()
                and not paths
                and not symbols
                and not log
                and not stack
                and not log_path
            ):
                c_args = CodebaseContextArgs(budget=budget)
                return await _run_bounded(
                    target_state,
                    ctx,
                    lambda: _handlers().handle_get_codebase_context(
                        target_state,
                        c_args,
                        output_mode=out_mode,
                        protocol_version=proto,
                        session_scope=sscope,
                        force=force,
                    ),
                    budget=budget,
                )
            if tt == "task":
                t_args = TaskContextArgs(
                    query=query or "repository overview",
                    paths=list(paths or []),
                    symbols=list(symbols or []),
                    include_excerpts=True,
                    budget=budget,
                )
                return await _run_bounded(
                    target_state,
                    ctx,
                    lambda: _handlers().handle_get_task_context(
                        target_state,
                        t_args,
                        output_mode=out_mode,
                        protocol_version=proto,
                        session_scope=sscope,
                    ),
                    budget=budget,
                )
            lb_kwargs: dict[str, Any] = {
                "query": query,
                "log": log,
                "stack": stack,
                "log_path": log_path,
                "paths": list(paths or []),
                "symbols": list(symbols or []),
                "force": force,
                "budget": budget,
            }
            if include_tests is not None:
                lb_kwargs["include_tests"] = include_tests
            b_args = LocateBugArgs(**lb_kwargs)
            return await _run_bounded(
                target_state,
                ctx,
                lambda: _handlers().handle_locate_bug(
                    target_state,
                    b_args,
                    output_mode=out_mode,
                    protocol_version=proto,
                    session_scope=sscope,
                    task_type=tt,
                ),
                budget=budget,
            )

        @mcp.tool(
            name="inspect_symbol",
            description=COMPACT_TOOL_DESCRIPTIONS["inspect_symbol"],
            annotations=READ_ONLY_ANNOTATIONS,
            structured_output=False,
        )
        async def inspect_symbol_compact(
            symbol: str | None = None,
            symbols: list[str] | None = None,
            path_hint: str | None = None,
            mode: str = "inspect",
            depth: int = 1,
            include_deps: bool = True,
            direction: DirectionArg = "both",
            force: bool = False,
            budget: BudgetArg | None = None,
            ctx: Context[Any, Any] | None = None,
        ) -> CallToolResult:
            proto = _protocol_version(ctx)
            out_mode = _effective_output_mode(config, ctx)
            target_state, err = await _resolve_tool_state(config, app_state, registry, ctx, budget)
            if err is not None or target_state is None:
                assert err is not None
                return err
            sscope = _session_scope(ctx, target_state)

            raw_syms: list[str] = []
            if symbol and symbol.strip():
                raw_syms.append(symbol.strip())
            for item in symbols or ():
                s_item = str(item or "").strip()
                if s_item and s_item not in raw_syms:
                    raw_syms.append(s_item)
            raw_syms = raw_syms[:8]
            eff_mode = str(mode or "inspect").strip().lower()
            eff_depth = max(1, min(3, int(depth or 1)))
            if eff_mode == "diff":
                base_ref = raw_syms[0] if raw_syms else "HEAD"
                return await _run_bounded(
                    target_state,
                    ctx,
                    lambda: _handlers().handle_diff_impact(
                        target_state,
                        base=base_ref,
                        output_mode=out_mode,
                        protocol_version=proto,
                        budget=budget,
                    ),
                    budget=budget,
                )
            if eff_mode == "skeleton":
                skel_targets = raw_syms or ([path_hint] if path_hint else [])
                return await _run_bounded(
                    target_state,
                    ctx,
                    lambda: _handlers().handle_file_skeleton(
                        target_state,
                        skel_targets,
                        output_mode=out_mode,
                        protocol_version=proto,
                        budget=budget,
                    ),
                    budget=budget,
                )
            if not raw_syms:
                pol_e = target_state.budget_policy(budget)
                doc_e, raw_e, _ = _errors().pack_error_response(
                    ValueError("Provide 'symbol' or non-empty 'symbols' list."), pol_e
                )
                err_res: CallToolResult = _handlers().format_call_tool_result(
                    doc_e,
                    raw_e,
                    output_mode=out_mode,
                    protocol_version=proto,
                    is_error=True,
                    wire_format=target_state.config.wire_format,
                )
                return err_res
            if eff_mode == "impact":
                imp_args = TraceDependenciesArgs(
                    target=raw_syms[0],
                    mode="impact",
                    direction=direction,
                    max_depth=eff_depth,
                    max_nodes=64,
                    max_edges=64,
                    budget=budget,
                )
                return await _run_bounded(
                    target_state,
                    ctx,
                    lambda: _handlers().handle_trace_dependencies(
                        target_state,
                        imp_args,
                        output_mode=out_mode,
                        protocol_version=proto,
                        session_scope=sscope,
                    ),
                    budget=budget,
                )

            def _run_one(
                sym_name: str,
                per_budget: BudgetArg | None,
                *,
                per_sym_bytes: int | None = None,
            ) -> CallToolResult:
                from ontograph.context_packing.markdown_renderer import (
                    MAX_INLINE_MARKDOWN_BYTES,
                    clamp_inline_markdown,
                )

                sym_cap = (
                    max(600, per_sym_bytes - 320)
                    if (per_sym_bytes is not None and include_deps)
                    else per_sym_bytes
                )
                f_args = FindSymbolArgs(
                    symbol=sym_name, path_hint=path_hint, force=force, budget=per_budget
                )
                resolved_targets: list[str] = []
                sym_res: CallToolResult = _handlers().handle_find_symbol(
                    target_state,
                    f_args,
                    output_mode=out_mode,
                    protocol_version=proto,
                    session_scope=sscope,
                    max_bytes_override=sym_cap,
                    resolved_target_out=resolved_targets,
                )
                if (
                    not include_deps
                    or sym_res.is_error
                    or not sym_res.content
                    or target_state.config.wire_format != "markdown"
                ):
                    return sym_res
                sym_txt = getattr(sym_res.content[0], "text", "")
                if not isinstance(sym_txt, str):
                    return sym_res
                sym_first_line = sym_txt.lstrip().splitlines()[0] if sym_txt.strip() else ""
                if "(NO_MATCH" in sym_first_line:
                    return sym_res
                if (
                    sym_txt.lstrip().startswith(f"# Symbol: {sym_name}")
                    and "\n- ALREADY DELIVERED" in sym_txt
                ):
                    return sym_res
                dep_cap = (
                    max(512, min(900, per_sym_bytes // 3))
                    if per_sym_bytes is not None
                    else None
                )
                dep_target = resolved_targets[0] if resolved_targets else sym_name
                d_args = TraceDependenciesArgs(
                    target=dep_target,
                    direction=direction,
                    max_depth=eff_depth,
                    max_nodes=24,
                    max_edges=16,
                    budget="minimal",
                )
                dep_res: CallToolResult = _handlers().handle_trace_dependencies(
                    target_state,
                    d_args,
                    output_mode=out_mode,
                    protocol_version=proto,
                    session_scope=sscope,
                    max_bytes_override=dep_cap,
                )
                if not dep_res.is_error and dep_res.content:
                    dep_txt = getattr(dep_res.content[0], "text", "")
                    has_dep_edges = isinstance(dep_txt, str) and (
                        "\n- " in dep_txt or "## Cycles" in dep_txt
                    )
                    if (
                        isinstance(dep_txt, str)
                        and dep_txt
                        and has_dep_edges
                        and "no_verified_dependencies_found" not in dep_txt
                        and "All static edges for this target were already delivered"
                        not in dep_txt
                    ):
                        from mcp.types import TextContent

                        combined = clamp_inline_markdown(
                            f"{sym_txt}\n\n{dep_txt}",
                            per_sym_bytes or MAX_INLINE_MARKDOWN_BYTES,
                        )
                        return CallToolResult(
                            content=[TextContent(type="text", text=combined)],
                            structured_content=None,
                            is_error=False,
                        )
                return sym_res

            def _run_inspect() -> CallToolResult:
                from ontograph.context_packing.markdown_renderer import (
                    MAX_INLINE_MARKDOWN_BYTES,
                    clamp_inline_markdown,
                )

                if len(raw_syms) == 1:
                    single_res = _run_one(raw_syms[0], budget)
                    raw_single_txt = (
                        getattr(single_res.content[0], "text", None)
                        if single_res.content
                        else None
                    )
                    if (
                        target_state.config.wire_format == "markdown"
                        and isinstance(raw_single_txt, str)
                    ):
                        from mcp.types import TextContent

                        clamped_s = clamp_inline_markdown(
                            raw_single_txt, MAX_INLINE_MARKDOWN_BYTES
                        )
                        if clamped_s != raw_single_txt:
                            return CallToolResult(
                                content=[TextContent(type="text", text=clamped_s)],
                                structured_content=None,
                                is_error=single_res.is_error,
                            )
                    return single_res
                from mcp.types import TextContent

                chunks: list[str] = []
                per_b: BudgetArg | None = budget or (
                    "minimal" if len(raw_syms) >= 3 else "balanced"
                )
                used_batch_b = 0
                total_batch_b = MAX_INLINE_MARKDOWN_BYTES - 400
                any_ok = False
                for idx_s, sym_name in enumerate(raw_syms):
                    rem_syms = max(1, len(raw_syms) - idx_s)
                    rem_b = max(1_200, total_batch_b - used_batch_b)
                    per_sym_bytes = max(1_200, rem_b // rem_syms)
                    res = _run_one(sym_name, per_b, per_sym_bytes=per_sym_bytes)
                    if not res.is_error:
                        any_ok = True
                    if res.content:
                        txt = getattr(res.content[0], "text", "")
                        if isinstance(txt, str) and txt.strip():
                            chunk = txt.strip()
                            if target_state.config.wire_format == "markdown":
                                chunk = clamp_inline_markdown(chunk, per_sym_bytes)
                            chunks.append(chunk)
                            used_batch_b += len(chunk.encode("utf-8", "replace")) + 8
                    elif res.structured_content is not None:
                        import json as _json_sym

                        raw_c = _json_sym.dumps(res.structured_content, separators=(",", ":"))
                        chunks.append(raw_c)
                        used_batch_b += len(raw_c.encode("utf-8", "replace")) + 8
                joined = "\n\n---\n\n".join(chunks)
                if target_state.config.wire_format == "markdown":
                    joined = clamp_inline_markdown(joined, MAX_INLINE_MARKDOWN_BYTES)
                return CallToolResult(
                    content=[TextContent(type="text", text=joined)],
                    structured_content=None,
                    is_error=not any_ok,
                )

            return await _run_bounded(target_state, ctx, _run_inspect, budget=budget)

        @mcp.tool(
            name="expand_context",
            description=COMPACT_TOOL_DESCRIPTIONS["expand_context"],
            annotations=READ_ONLY_ANNOTATIONS,
            structured_output=False,
        )
        async def expand_context_compact(
            handle: str | None = None,
            ids: list[str] | None = None,
            line_start: int | None = None,
            line_end: int | None = None,
            text: str | None = None,
            force: bool = False,
            budget: BudgetArg | None = None,
            ctx: Context[Any, Any] | None = None,
        ) -> CallToolResult:
            proto = _protocol_version(ctx)
            out_mode = _effective_output_mode(config, ctx)
            target_state, err = await _resolve_tool_state(config, app_state, registry, ctx, budget)
            if err is not None or target_state is None:
                assert err is not None
                return err
            raw_handles: list[str] = []
            if handle and handle.strip():
                raw_handles.append(handle.strip())
            for h_it in ids or ():
                hs = str(h_it or "").strip()
                if hs and hs not in raw_handles:
                    raw_handles.append(hs)
            max_batch_handles = 6
            dropped_handles_n = max(0, len(raw_handles) - max_batch_handles)
            raw_handles = raw_handles[:max_batch_handles]
            if not raw_handles:
                pol_e = target_state.budget_policy(budget)
                if text and text.strip():
                    err_msg = (
                        'expand_context requires an opaque "handle" (e.g. "exp_...") '
                        'or handle="compress" with text. For queries or file paths, call '
                        'locate_bug(query=...) or inspect_symbol(symbol=...).'
                    )
                else:
                    err_msg = 'Provide "handle" (or "ids"). Example: {"handle": "exp_..."}'
                doc_e, raw_e, _ = _errors().pack_error_response(ValueError(err_msg), pol_e)
                err_exp: CallToolResult = _handlers().format_call_tool_result(
                    doc_e,
                    raw_e,
                    output_mode=out_mode,
                    protocol_version=proto,
                    is_error=True,
                    wire_format=target_state.config.wire_format,
                )
                return err_exp
            first_h = raw_handles[0]
            h_low = first_h.lower()
            if h_low == "status":
                st_args = IndexStatusArgs(check_live=False, budget=budget)
                return await _run_bounded(
                    target_state,
                    ctx,
                    lambda: _handlers().handle_get_index_status(
                        target_state, st_args, output_mode=out_mode, protocol_version=proto
                    ),
                    budget=budget,
                    wait_initial=False,
                    report_status_progress=True,
                )
            if h_low == "compress":
                return await _run_bounded(
                    target_state,
                    ctx,
                    lambda: _handlers().handle_compress_output(
                        target_state,
                        text or "",
                        output_mode=out_mode,
                        protocol_version=proto,
                        budget=budget,
                    ),
                    budget=budget,
                    wait_initial=False,
                )
            sscope = _session_scope(ctx, target_state)
            if len(raw_handles) == 1:
                try:
                    e_args = ExpandContextArgs(
                        handle=first_h,
                        line_start=line_start,
                        line_end=line_end,
                        force=force,
                        budget=budget,
                    )
                except Exception as exc:
                    pol_iv = target_state.budget_policy(None)
                    doc_iv, raw_iv, _ = _errors().pack_error_response(exc, pol_iv)
                    err_iv: CallToolResult = _handlers().format_call_tool_result(
                        doc_iv,
                        raw_iv,
                        output_mode=out_mode,
                        protocol_version=proto,
                        is_error=True,
                        wire_format=target_state.config.wire_format,
                    )
                    return err_iv
                return await _run_bounded(
                    target_state,
                    ctx,
                    lambda: _handlers().handle_expand_context(
                        target_state,
                        e_args,
                        output_mode=out_mode,
                        protocol_version=proto,
                        session_scope=sscope,
                    ),
                    budget=budget,
                )

            def _run_batch_expand() -> CallToolResult:
                from mcp.types import TextContent

                from ontograph.context_packing.markdown_renderer import (
                    MAX_INLINE_MARKDOWN_BYTES,
                    clamp_inline_markdown,
                )

                chunks: list[str] = []
                any_ok = False
                used_batch_b = 0
                total_batch_b = MAX_INLINE_MARKDOWN_BYTES - 300
                for idx_h, h_cur in enumerate(raw_handles):
                    rem_h = max(1, len(raw_handles) - idx_h)
                    rem_b = max(1_200, total_batch_b - used_batch_b)
                    per_h_bytes = max(1_200, rem_b // rem_h)
                    try:
                        ea = ExpandContextArgs(
                            handle=h_cur,
                            line_start=line_start,
                            line_end=line_end,
                            force=force,
                            budget=budget,
                        )
                    except Exception as exc:
                        pol_item = target_state.budget_policy(None)
                        doc_it, raw_it, _ = _errors().pack_error_response(exc, pol_item)
                        res_h = _handlers().format_call_tool_result(
                            doc_it,
                            raw_it,
                            output_mode=out_mode,
                            protocol_version=proto,
                            is_error=True,
                            wire_format=target_state.config.wire_format,
                        )
                        if res_h.content:
                            txt_err = str(getattr(res_h.content[0], "text", "")).strip()
                            ch_err = (
                                f"Handle: {h_cur[:48]}\n{txt_err}"
                                if txt_err
                                else f"# Status: INVALID_INPUT\nHandle: {h_cur[:48]}"
                            )
                            chunks.append(ch_err)
                            used_batch_b += len(ch_err.encode("utf-8", "replace")) + 8
                        continue
                    res_h = _handlers().handle_expand_context(
                        target_state,
                        ea,
                        output_mode=out_mode,
                        protocol_version=proto,
                        session_scope=sscope,
                        max_bytes_override=per_h_bytes,
                    )
                    if not res_h.is_error:
                        any_ok = True
                    if res_h.content:
                        txt_h = getattr(res_h.content[0], "text", "")
                        if isinstance(txt_h, str) and txt_h.strip():
                            ch = txt_h.strip()
                            if target_state.config.wire_format == "markdown":
                                ch = clamp_inline_markdown(ch, per_h_bytes)
                            chunks.append(ch)
                            used_batch_b += len(ch.encode("utf-8", "replace")) + 8
                if dropped_handles_n > 0:
                    chunks.append(
                        f"Note: batch capped at {max_batch_handles} handles "
                        f"({dropped_handles_n} extra handle(s) omitted; request in next batch)."
                    )
                joined = "\n\n---\n\n".join(chunks)
                if target_state.config.wire_format == "markdown":
                    joined = clamp_inline_markdown(joined, MAX_INLINE_MARKDOWN_BYTES)
                return CallToolResult(
                    content=[TextContent(type="text", text=joined)],
                    structured_content=None,
                    is_error=not any_ok,
                )

            return await _run_bounded(target_state, ctx, _run_batch_expand, budget=budget)

        active_tool_descs = COMPACT_TOOL_DESCRIPTIONS
    else:
        active_tool_descs = TOOL_DESCRIPTIONS

        @mcp.tool(
            name="get_codebase_context",
            description=TOOL_DESCRIPTIONS["get_codebase_context"],
            annotations=READ_ONLY_ANNOTATIONS,
            structured_output=False,
        )
        async def get_codebase_context(
            budget: BudgetArg | None = None,
            check_live: bool = False,
            ctx: Context[Any, Any] | None = None,
        ) -> CallToolResult:
            target_state, err = await _resolve_tool_state(config, app_state, registry, ctx, budget)
            if err is not None or target_state is None:
                assert err is not None
                return err
            proto = _protocol_version(ctx)
            out_mode = _effective_output_mode(config, ctx)
            args = CodebaseContextArgs(budget=budget, check_live=check_live)
            return await _run_bounded(
                target_state,
                ctx,
                lambda: _handlers().handle_get_codebase_context(
                    target_state, args, output_mode=out_mode, protocol_version=proto
                ),
                budget=budget,
            )

        @mcp.tool(
            name="get_task_context",
            description=TOOL_DESCRIPTIONS["get_task_context"],
            annotations=READ_ONLY_ANNOTATIONS,
            structured_output=False,
        )
        async def get_task_context(
            query: str,
            intent: IntentArg | None = None,
            paths: list[str] | None = None,
            symbols: list[str] | None = None,
            routes: list[str] | None = None,
            use_graph: bool = True,
            include_excerpts: bool = False,
            force: bool = False,
            limit: int = 10,
            budget: BudgetArg | None = None,
            check_live: bool = False,
            ctx: Context[Any, Any] | None = None,
        ) -> CallToolResult:
            target_state, err = await _resolve_tool_state(config, app_state, registry, ctx, budget)
            if err is not None or target_state is None:
                assert err is not None
                return err
            proto = _protocol_version(ctx)
            out_mode = _effective_output_mode(config, ctx)
            sscope = _session_scope(ctx, target_state)
            args = TaskContextArgs(
                query=query,
                intent=intent,
                paths=list(paths or []),
                symbols=list(symbols or []),
                routes=list(routes or []),
                use_graph=use_graph,
                include_excerpts=include_excerpts,
                force=force or include_excerpts,
                limit=limit,
                budget=budget,
                check_live=check_live,
            )
            return await _run_bounded(
                target_state,
                ctx,
                lambda: _handlers().handle_get_task_context(
                    target_state,
                    args,
                    output_mode=out_mode,
                    protocol_version=proto,
                    session_scope=sscope,
                ),
                budget=budget,
            )

        @mcp.tool(
            name="locate_bug",
            description=TOOL_DESCRIPTIONS["locate_bug"],
            annotations=READ_ONLY_ANNOTATIONS,
            structured_output=False,
        )
        async def locate_bug(
            query: str = "",
            log: str = "",
            stack: str = "",
            log_path: str | None = None,
            paths: list[str] | None = None,
            symbols: list[str] | None = None,
            routes: list[str] | None = None,
            mode: BugModeArg | None = None,
            limit: int = 10,
            include_tests: bool = False,
            include_docs: bool = False,
            force: bool = False,
            budget: BudgetArg | None = None,
            ctx: Context[Any, Any] | None = None,
        ) -> CallToolResult:
            target_state, err = await _resolve_tool_state(config, app_state, registry, ctx, budget)
            if err is not None or target_state is None:
                assert err is not None
                return err
            proto = _protocol_version(ctx)
            out_mode = _effective_output_mode(config, ctx)
            sscope = _session_scope(ctx, target_state)
            args = LocateBugArgs(
                query=query,
                log=log,
                stack=stack,
                log_path=log_path,
                paths=list(paths or []),
                symbols=list(symbols or []),
                routes=list(routes or []),
                mode=mode,
                limit=limit,
                include_tests=include_tests,
                include_docs=include_docs,
                force=force,
                budget=budget,
            )
            return await _run_bounded(
                target_state,
                ctx,
                lambda: _handlers().handle_locate_bug(
                    target_state,
                    args,
                    output_mode=out_mode,
                    protocol_version=proto,
                    session_scope=sscope,
                ),
                budget=budget,
            )

        @mcp.tool(
            name="find_symbol",
            description=TOOL_DESCRIPTIONS["find_symbol"],
            annotations=READ_ONLY_ANNOTATIONS,
            structured_output=False,
        )
        async def find_symbol(
            symbol: str | None = None,
            query: str | None = None,
            kind: str | None = None,
            path_hint: str | None = None,
            allow_partial: bool = True,
            limit: int = 25,
            force: bool = False,
            budget: BudgetArg | None = None,
            check_live: bool = False,
            ctx: Context[Any, Any] | None = None,
        ) -> CallToolResult:
            proto = _protocol_version(ctx)
            out_mode = _effective_output_mode(config, ctx)
            try:
                args = FindSymbolArgs(
                    symbol=symbol,
                    query=query,
                    kind=kind,
                    path_hint=path_hint,
                    allow_partial=allow_partial,
                    limit=limit,
                    force=force,
                    budget=budget,
                    check_live=check_live,
                )
            except ValueError as exc:
                pol = app_state.budget_policy(budget)
                doc, raw, _ = _errors().pack_error_response(exc, pol)
                err_fs: CallToolResult = _handlers().format_call_tool_result(
                    doc,
                    raw,
                    output_mode=out_mode,
                    protocol_version=proto,
                    is_error=True,
                    wire_format=config.wire_format,
                )
                return err_fs
            target_state, err = await _resolve_tool_state(config, app_state, registry, ctx, budget)
            if err is not None or target_state is None:
                assert err is not None
                return err
            sscope = _session_scope(ctx, target_state)
            return await _run_bounded(
                target_state,
                ctx,
                lambda: _handlers().handle_find_symbol(
                    target_state,
                    args,
                    output_mode=out_mode,
                    protocol_version=proto,
                    session_scope=sscope,
                ),
                budget=budget,
            )

        @mcp.tool(
            name="trace_dependencies",
            description=TOOL_DESCRIPTIONS["trace_dependencies"],
            annotations=READ_ONLY_ANNOTATIONS,
            structured_output=False,
        )
        async def trace_dependencies(
            target: str,
            mode: str = "trace",
            direction: DirectionArg = "both",
            relations: list[RelationArg] | None = None,
            max_depth: int = 2,
            max_nodes: int = 128,
            max_edges: int = 256,
            include_inferred: bool = True,
            budget: BudgetArg | None = None,
            check_live: bool = False,
            ctx: Context[Any, Any] | None = None,
        ) -> CallToolResult:
            proto = _protocol_version(ctx)
            out_mode = _effective_output_mode(config, ctx)
            if mode == "diff":
                target_state, err = await _resolve_tool_state(
                    config, app_state, registry, ctx, budget
                )
                if err is not None or target_state is None:
                    assert err is not None
                    return err
                return await _run_bounded(
                    target_state,
                    ctx,
                    lambda: _handlers().handle_diff_impact(
                        target_state,
                        base=target or "HEAD",
                        output_mode=out_mode,
                        protocol_version=proto,
                        budget=budget,
                    ),
                    budget=budget,
                )
            if mode not in ("trace", "impact"):
                pol = app_state.budget_policy(budget)
                doc, raw, _ = _errors().pack_error_response(
                    ValueError("mode must be 'trace' or 'impact'"), pol
                )
                err_td: CallToolResult = _handlers().format_call_tool_result(
                    doc,
                    raw,
                    output_mode=out_mode,
                    protocol_version=proto,
                    is_error=True,
                    wire_format=config.wire_format,
                )
                return err_td
            args = TraceDependenciesArgs(
                target=target,
                mode=mode,  # type: ignore[arg-type]
                direction=direction,
                relations=list(relations or []),
                max_depth=max_depth,
                max_nodes=max_nodes,
                max_edges=max_edges,
                include_inferred=include_inferred,
                budget=budget,
                check_live=check_live,
            )
            target_state, err = await _resolve_tool_state(config, app_state, registry, ctx, budget)
            if err is not None or target_state is None:
                assert err is not None
                return err
            sscope = _session_scope(ctx, target_state)
            return await _run_bounded(
                target_state,
                ctx,
                lambda: _handlers().handle_trace_dependencies(
                    target_state,
                    args,
                    output_mode=out_mode,
                    protocol_version=proto,
                    session_scope=sscope,
                ),
                budget=budget,
            )

        @mcp.tool(
            name="expand_context",
            description=TOOL_DESCRIPTIONS["expand_context"],
            annotations=READ_ONLY_ANNOTATIONS,
            structured_output=False,
        )
        async def expand_context(
            handle: str,
            line_start: int | None = None,
            line_end: int | None = None,
            text: str | None = None,
            max_items: int = 20,
            force: bool = False,
            budget: BudgetArg | None = None,
            ctx: Context[Any, Any] | None = None,
        ) -> CallToolResult:
            proto = _protocol_version(ctx)
            out_mode = _effective_output_mode(config, ctx)
            target_state, err = await _resolve_tool_state(config, app_state, registry, ctx, budget)
            if err is not None or target_state is None:
                assert err is not None
                return err
            if handle.strip().lower() == "compress":
                return await _run_bounded(
                    target_state,
                    ctx,
                    lambda: _handlers().handle_compress_output(
                        target_state,
                        text or "",
                        output_mode=out_mode,
                        protocol_version=proto,
                        budget=budget,
                    ),
                    budget=budget,
                    wait_initial=False,
                )
            args = ExpandContextArgs(
                handle=handle,
                line_start=line_start,
                line_end=line_end,
                max_items=max_items,
                force=force,
                budget=budget,
            )
            sscope = _session_scope(ctx, target_state)
            return await _run_bounded(
                target_state,
                ctx,
                lambda: _handlers().handle_expand_context(
                    target_state,
                    args,
                    output_mode=out_mode,
                    protocol_version=proto,
                    session_scope=sscope,
                ),
                budget=budget,
            )

        @mcp.tool(
            name="get_index_status",
            description=TOOL_DESCRIPTIONS["get_index_status"],
            annotations=READ_ONLY_ANNOTATIONS,
            structured_output=False,
        )
        async def get_index_status_tool(
            check_live: bool = False,
            budget: BudgetArg | None = None,
            ctx: Context[Any, Any] | None = None,
        ) -> CallToolResult:
            target_state, err = await _resolve_tool_state(config, app_state, registry, ctx, budget)
            if err is not None or target_state is None:
                assert err is not None
                return err
            proto = _protocol_version(ctx)
            out_mode = _effective_output_mode(config, ctx)
            args = IndexStatusArgs(check_live=check_live, budget=budget)
            return await _run_bounded(
                target_state,
                ctx,
                lambda: _handlers().handle_get_index_status(
                    target_state, args, output_mode=out_mode, protocol_version=proto
                ),
                budget=budget,
                wait_initial=False,
                report_status_progress=True,
            )

    # Session-safe, principal-authorized MCP Resources (zero global MRU fallback)
    async def _resolve_resource_state(
        explicit_workspace_id: str | None = None,
    ) -> MCPAppState:
        from ontograph.errors import WorkspaceSecurityError
        from ontograph.mcp.auth import resolve_principal_and_authorize_workspace
        from ontograph.mcp.workspace_resolver import (
            WorkspaceResolutionError,
            resolve_workspace_candidate,
        )

        req_ctx = _CURRENT_REQ_CTX.get()
        if registry is None:
            if (
                explicit_workspace_id is not None
                and explicit_workspace_id != app_state.workspace_id
            ):
                raise ResourceError(
                    "WORKSPACE_UNAUTHORIZED: Requested workspace_id does not match "
                    "this server's configured workspace."
                )
            try:
                resolve_principal_and_authorize_workspace(
                    workspace_id=app_state.workspace_id,
                    workspace_root=app_state.authorizer.root,
                    workspace_claim=config.workspace_claim,
                )
            except WorkspaceSecurityError as exc:
                raise ResourceError(f"WORKSPACE_UNAUTHORIZED: {exc}") from exc
            return app_state

        declared, roots_uris = await _collect_session_roots(req_ctx)
        skey = _persistent_session_key(req_ctx)

        if explicit_workspace_id is not None:
            target = await anyio.to_thread.run_sync(
                registry.get_by_workspace_id, explicit_workspace_id
            )
            if target is None:
                raise ResourceError(
                    f"WORKSPACE_UNRESOLVED: Unknown or unauthorized workspace_id "
                    f"{explicit_workspace_id!r}."
                )
            if declared:
                allowed_ids: set[str] = set()
                for uri in roots_uris:
                    try:
                        cand = resolve_workspace_candidate(
                            require_unique=True,
                            explicit_workspace="auto",
                            allowed_roots=config.allowed_roots,
                            roots_uris=[uri],
                            cache_dir_override=config.cache_dir,
                        )
                        from ontograph.config import workspace_id_for

                        allowed_ids.add(workspace_id_for(cand.root))
                    except Exception:
                        continue
                if target.workspace_id not in allowed_ids:
                    raise ResourceError(
                        "WORKSPACE_UNAUTHORIZED: Requested workspace_id is not in this "
                        "session's authorized roots."
                    )
            try:
                resolve_principal_and_authorize_workspace(
                    workspace_id=target.workspace_id,
                    workspace_root=target.authorizer.root,
                    workspace_claim=config.workspace_claim,
                )
            except WorkspaceSecurityError as exc:
                raise ResourceError(f"WORKSPACE_UNAUTHORIZED: {exc}") from exc
            return target

        if declared:
            if not roots_uris:
                raise ResourceError(
                    "WORKSPACE_UNRESOLVED: Client declared no usable workspace roots."
                )
            try:
                resolved = resolve_workspace_candidate(
                    require_unique=True,
                    explicit_workspace="auto",
                    allowed_roots=config.allowed_roots,
                    roots_uris=roots_uris,
                    cache_dir_override=config.cache_dir,
                )
                resolved_state = await anyio.to_thread.run_sync(
                    registry.get_or_create, resolved.root
                )
                principal_id = resolve_principal_and_authorize_workspace(
                    workspace_id=resolved_state.workspace_id,
                    workspace_root=resolved_state.authorizer.root,
                    workspace_claim=config.workspace_claim,
                )
                if skey is not None:
                    bound_root = resolved_state.authorizer.root
                    await anyio.to_thread.run_sync(
                        lambda: registry.bind_session(
                            skey, bound_root, principal_id=principal_id
                        )
                    )
                return resolved_state
            except (WorkspaceResolutionError, WorkspaceSecurityError) as exc:
                code = getattr(exc, "code", "WORKSPACE_UNAUTHORIZED")
                raise ResourceError(f"{code}: {exc}") from exc

        # Extract principal identity for session-bound lookup without trusting workspace yet.
        from mcp.server.auth.middleware.auth_context import get_access_token

        tok = get_access_token()
        req_principal = (
            f"{tok.client_id}:{tok.subject or 'anon'}" if tok is not None else None
        )
        if skey is not None:
            bound = await anyio.to_thread.run_sync(
                lambda: registry.get_bound_state(skey, principal_id=req_principal)
            )
            if bound is not None:
                try:
                    resolve_principal_and_authorize_workspace(
                        workspace_id=bound.workspace_id,
                        workspace_root=bound.authorizer.root,
                        workspace_claim=config.workspace_claim,
                    )
                except WorkspaceSecurityError as exc:
                    raise ResourceError(f"WORKSPACE_UNAUTHORIZED: {exc}") from exc
                return bound

        # Never guess from another client's workspace when sessions or multiple repos are active.
        if registry.has_any_session_bindings() or len(registry.active_workspaces()) > 1:
            raise ResourceError(
                "AMBIGUOUS_WORKSPACE: Cannot guess workspace for an unbound resource read "
                "while other workspaces/sessions are active. Declare MCP roots, call a tool "
                "on this session first, or read ontograph://workspaces/{workspace_id}/..."
            )

        try:
            resolved = resolve_workspace_candidate(
                require_unique=True,
                explicit_workspace="auto",
                allowed_roots=config.allowed_roots,
                roots_uris=[],
                cache_dir_override=config.cache_dir,
            )
            target = await anyio.to_thread.run_sync(registry.get_or_create, resolved.root)
            resolve_principal_and_authorize_workspace(
                workspace_id=target.workspace_id,
                workspace_root=target.authorizer.root,
                workspace_claim=config.workspace_claim,
            )
            return target
        except (WorkspaceResolutionError, WorkspaceSecurityError) as exc:
            code = getattr(exc, "code", "WORKSPACE_UNRESOLVED")
            raise ResourceError(
                f"{code}: {exc} Use ontograph://workspaces/{{workspace_id}}/repo-map "
                "or declare an authorized MCP root."
            ) from exc

    async def _render_repo_map_for(target_state: MCPAppState) -> str:
        def _build() -> str:
            snap, _st = target_state.open_snapshot(check_live=False)
            try:
                from ontograph.intelligence.v2_tools import render_repo_map_markdown

                return render_repo_map_markdown(snap)
            finally:
                snap.close()

        return await anyio.to_thread.run_sync(_build)

    async def _render_arch_for(target_state: MCPAppState) -> str:
        def _build() -> str:
            from ontograph.context_packing.markdown_renderer import render_pack_markdown
            from ontograph.context_packing.packers import pack_codebase_context

            cctx = target_state.get_codebase_context_cached(check_live=False)
            doc, _raw, _tok = pack_codebase_context(cctx, target_state.budget_policy("balanced"))
            return render_pack_markdown(doc)

        return await anyio.to_thread.run_sync(_build)

    async def _render_roi_for(target_state: MCPAppState) -> str:
        from ontograph.mcp.roi import format_roi_markdown

        return format_roi_markdown(target_state.roi.snapshot())

    @mcp.resource(
        "ontograph://repo-map",
        name="repo-map",
        description="Deterministic PageRank RepoMap over lifted code dependencies.",
        mime_type="text/markdown",
    )
    async def resource_repo_map() -> str:
        return await _render_repo_map_for(await _resolve_resource_state())

    @mcp.resource(
        "ontograph://architecture",
        name="architecture",
        description="Deterministic codebase architecture summary.",
        mime_type="text/markdown",
    )
    async def resource_architecture() -> str:
        return await _render_arch_for(await _resolve_resource_state())

    @mcp.resource(
        "ontograph://roi",
        name="roi",
        description="Observed local byte telemetry and approximate token counts.",
        mime_type="text/markdown",
    )
    async def resource_roi() -> str:
        return await _render_roi_for(await _resolve_resource_state())

    @mcp.resource(
        "ontograph://workspaces/{workspace_id}/repo-map",
        name="workspace-repo-map",
        description="Workspace-scoped PageRank RepoMap by authorized workspace_id.",
        mime_type="text/markdown",
    )
    async def resource_ws_repo_map(workspace_id: str) -> str:
        return await _render_repo_map_for(
            await _resolve_resource_state(explicit_workspace_id=workspace_id)
        )

    @mcp.resource(
        "ontograph://workspaces/{workspace_id}/architecture",
        name="workspace-architecture",
        description="Workspace-scoped codebase architecture summary by authorized workspace_id.",
        mime_type="text/markdown",
    )
    async def resource_ws_architecture(workspace_id: str) -> str:
        return await _render_arch_for(
            await _resolve_resource_state(explicit_workspace_id=workspace_id)
        )

    @mcp.resource(
        "ontograph://workspaces/{workspace_id}/roi",
        name="workspace-roi",
        description="Workspace-scoped ROI telemetry by authorized workspace_id.",
        mime_type="text/markdown",
    )
    async def resource_ws_roi(workspace_id: str) -> str:
        return await _render_roi_for(
            await _resolve_resource_state(explicit_workspace_id=workspace_id)
        )

    allowed_args_by_tool: dict[str, frozenset[str]] = {}
    for tool_name in active_tool_descs:
        tool_obj = mcp._tool_manager.get_tool(tool_name)
        if tool_obj is not None:
            compacted = _compact_json_schema_node(tool_obj.parameters)
            if isinstance(compacted, dict):
                compacted["additionalProperties"] = False
                tool_obj.parameters = compacted
            else:
                tool_obj.parameters["additionalProperties"] = False
            props = tool_obj.parameters.get("properties", {})
            allowed_args_by_tool[tool_name] = frozenset(props.keys())

    _orig_create_init_opts = mcp._lowlevel_server.create_initialization_options

    def _tracked_create_init_opts(*args_io: Any, **kwargs_io: Any) -> Any:
        app_state.metrics.record_initialize()
        append_local_obs_event("mcp.initialize", transport=config.transport)
        return _orig_create_init_opts(*args_io, **kwargs_io)

    mcp._lowlevel_server.create_initialization_options = _tracked_create_init_opts  # type: ignore[method-assign]

    async def _on_initialized(_ctx: Any, _params: NotificationParams) -> None:
        append_local_obs_event("mcp.initialized", transport=config.transport)
        app_state.start_prewarm()

    mcp._lowlevel_server.add_notification_handler(
        "notifications/initialized", NotificationParams, _on_initialized
    )

    def _extract_client_name(req_ctx: Any) -> str:
        try:
            params = getattr(req_ctx, "params", None)
            if isinstance(params, dict):
                ci = params.get("clientInfo") or params.get("client_info")
                if isinstance(ci, dict) and ci.get("name"):
                    return str(ci["name"])
            sess = getattr(req_ctx, "session", None)
            cparams = getattr(sess, "client_params", None)
            cinfo = getattr(cparams, "client_info", None) or getattr(cparams, "clientInfo", None)
            cname = getattr(cinfo, "name", None)
            if cname:
                return str(cname)
        except Exception:
            pass
        return ""

    class _RejectUnknownArgsMiddleware:
        async def __call__(self, req_ctx: Any, call_next: Any) -> Any:
            ctx_tok = _CURRENT_REQ_CTX.set(req_ctx)
            try:
                method = str(getattr(req_ctx, "method", "") or "")
                cname = _extract_client_name(req_ctx)
                ws_id_conn = "" if config.dynamic_workspace else app_state.workspace_id
                if method in ("initialize", "server/discover"):
                    app_state.metrics.record_initialize()
                    append_local_obs_event(f"mcp.{method}", transport=config.transport)
                    if cname:
                        record_host_connection(
                            client_name=cname,
                            workspace_id=ws_id_conn,
                            transport=config.transport,
                            tool_call=False,
                        )
                elif method == "tools/list":
                    app_state.metrics.record_tools_list()
                    append_local_obs_event("mcp.tools_list", profile=config.tool_profile)
                    record_host_connection(
                        client_name=cname or "mcp-client",
                        workspace_id=ws_id_conn,
                        transport=config.transport,
                        tool_call=False,
                    )
                elif method == "resources/read":
                    app_state.metrics.record_resource_read()
                    uri_val = (
                        str(req_ctx.params.get("uri", ""))
                        if isinstance(req_ctx.params, dict)
                        else ""
                    )
                    append_local_obs_event("mcp.resources_read", uri=uri_val[:120])
                elif method == "tools/call" and isinstance(req_ctx.params, dict):
                    tname = str(req_ctx.params.get("name", ""))
                    raw_args = req_ctx.params.get("arguments")
                    allowed = allowed_args_by_tool.get(tname)
                    if allowed is not None and isinstance(raw_args, dict):
                        extra = sorted(set(raw_args.keys()) - allowed)
                        if extra:
                            app_state.metrics.record_error()
                            pol = app_state.budget_policy(None)
                            doc, raw, _ = _errors().pack_error_response(
                                ValueError(
                                    f"Unknown argument "
                                    f"{extra[0] if extra[0].isidentifier() else '?'}"
                                    f". {active_tool_descs[tname]}"
                                ),
                                pol,
                            )
                            err_res = _handlers().format_call_tool_result(
                                doc,
                                raw,
                                output_mode=app_state.config.output_mode,
                                protocol_version=str(req_ctx.protocol_version)
                                if req_ctx.protocol_version
                                else None,
                                is_error=True,
                                wire_format=app_state.config.wire_format,
                            )
                            app_state.metrics.record_tool_call(tname, bytes_delivered=0)
                            append_local_obs_event(
                                "mcp.tools_call", tool=tname, bytes=0, is_error=True
                            )
                            return err_res
                    res = await call_next(req_ctx)
                    inner = getattr(res, "root", res)
                    out_b = 0
                    content_items = (
                        inner.get("content")
                        if isinstance(inner, dict)
                        else getattr(inner, "content", None)
                    )
                    if isinstance(content_items, list):
                        for it in content_items:
                            txt_i = (
                                it.get("text")
                                if isinstance(it, dict)
                                else getattr(it, "text", None)
                            )
                            if isinstance(txt_i, str):
                                out_b += len(txt_i.encode("utf-8", "replace"))
                    is_err = bool(
                        inner.get("isError", inner.get("is_error", False))
                        if isinstance(inner, dict)
                        else getattr(inner, "is_error", getattr(inner, "isError", False))
                    )
                    app_state.metrics.record_tool_call(tname, bytes_delivered=out_b)
                    record_host_connection(
                        client_name=cname or "mcp-client",
                        workspace_id=ws_id_conn,
                        transport=config.transport,
                        tool_call=True,
                    )
                    append_local_obs_event(
                        "mcp.tools_call",
                        tool=tname,
                        bytes=out_b,
                        is_error=is_err,
                    )
                    return res
                return await call_next(req_ctx)
            finally:
                _CURRENT_REQ_CTX.reset(ctx_tok)

    mcp._lowlevel_server.middleware.append(_RejectUnknownArgsMiddleware())  # type: ignore[arg-type]

    return mcp, app_state


class _RateLimitAndHeaderGuard:
    """Lightweight ASGI middleware enforcing sliding-window rate limits & safe headers.

    Security invariant: forwarded proxy headers (`X-Forwarded-For`, `X-Forwarded-Host`,
    `X-Forwarded-Proto`, `Forwarded`) are NEVER trusted for rate limiting, host validation,
    or origin checks; only direct socket `scope["client"]` and raw `Host`/`Origin` are used.
    """

    def __init__(self, app: ASGIApp, state: MCPAppState) -> None:
        self._app = app
        self._state = state

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path != "/healthz":
            client = scope.get("client")
            key = str(client[0]) if client else "unknown"
            if not self._state.rate_limiter.allow(key):
                from starlette.responses import JSONResponse

                self._state.metrics.record_rate_limited()
                resp = JSONResponse({"error": "rate_limit_exceeded"}, status_code=429)
                await resp(scope, receive, send)
                return

        async def _send_with_headers(message: Any) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"x-content-type-options", b"nosniff"))
                headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self._app(scope, receive, _send_with_headers)


def build_http_app(
    config: MCPServerConfig,
    *,
    state: MCPAppState | None = None,
    token_verifier: Any | None = None,
    auth_settings: AuthSettings | None = None,
) -> tuple[Starlette, MCPAppState]:
    """Build Streamable HTTP ASGI app with DNS-rebinding protection, limits, and /healthz."""
    from mcp.server.auth.middleware.auth_context import AuthContextMiddleware
    from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.middleware.authentication import AuthenticationMiddleware
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    from ontograph.mcp.auth import build_token_verifier

    mcp, app_state = build_mcp_server(
        config,
        state=state,
        token_verifier=token_verifier,
        auth_settings=auth_settings,
    )
    sec = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=config.effective_allowed_hosts(),
        allowed_origins=config.effective_allowed_origins(),
        validate_host=True,
        validate_origin=True,
    )
    base_app = mcp.streamable_http_app(
        streamable_http_path=config.streamable_http_path,
        json_response=True,
        stateless_http=True,
        max_request_body_size=config.max_request_body_bytes,
        transport_security=sec,
        host=config.host,
    )

    if not config.has_oauth and auth_settings is None and config.bearer_token_env:
        # Loopback static-token mode: enforce bearer auth on every non-/healthz request
        # without publishing fake OAuth metadata.
        verifier = token_verifier if token_verifier is not None else build_token_verifier(config)
        if verifier is not None:
            mcp_path = config.streamable_http_path.rstrip("/") or "/"

            class _LoopbackBearerGuard:
                def __init__(self, inner: ASGIApp) -> None:
                    self._inner = inner

                async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
                    req_path = scope.get("path", "").rstrip("/") or "/"
                    if (
                        scope["type"] == "http"
                        and req_path == mcp_path
                        and (
                            scope.get("user") is None
                            or not getattr(scope.get("user"), "is_authenticated", False)
                        )
                    ):
                        resp = JSONResponse({"error": "unauthorized"}, status_code=401)
                        await resp(scope, receive, send)
                        return
                    await self._inner(scope, receive, send)

            base_app.add_middleware(_LoopbackBearerGuard)
            base_app.add_middleware(AuthContextMiddleware)
            base_app.add_middleware(AuthenticationMiddleware, backend=BearerAuthBackend(verifier))

    async def _healthz(_request: Any) -> JSONResponse:
        return JSONResponse(app_state.health_snapshot())

    base_app.router.routes.append(Route("/healthz", _healthz, methods=["GET"]))
    base_app.add_middleware(_RateLimitAndHeaderGuard, state=app_state)
    return base_app, app_state


def run_stdio(config: MCPServerConfig) -> None:
    """Run STDIO MCP server cleanly with all operational logs isolated to stderr."""
    mcp, app_state = build_mcp_server(config)
    registered_tools = (
        len(COMPACT_TOOL_DESCRIPTIONS)
        if config.tool_profile == "compact"
        else len(TOOL_DESCRIPTIONS)
    )
    log_event(
        app_state.logger,
        logging.INFO,
        "mcp.start",
        transport="stdio",
        tools=registered_tools,
        tool_profile=config.tool_profile,
        wire_format=config.wire_format,
    )
    try:
        # mcp==2.4.0 stdio_server() natively claims fd 0/1 and diverts stray stdout/fd 1 to stderr.
        mcp.run(transport="stdio")
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        reg = getattr(app_state, "_workspace_registry", None)
        if reg is not None:
            reg.close_all()
        app_state.close()


def run_streamable_http(config: MCPServerConfig) -> None:
    """Run Streamable HTTP MCP server (loopback-only unless full OAuth + TLS configured)."""
    import uvicorn

    app, app_state = build_http_app(config)
    if not config.has_auth:
        log_event(
            app_state.logger,
            logging.WARNING,
            "mcp.http.loopback_unauthenticated",
            host=config.host,
            port=config.port,
            note="loopback-only; use --token-env or OAuth for authenticated access",
        )
    log_event(
        app_state.logger,
        logging.INFO,
        "mcp.start",
        transport="streamable-http",
        host=config.host,
        port=config.port,
        path=config.streamable_http_path,
        auth_enabled=config.has_auth,
    )
    uv_cfg = uvicorn.Config(
        app=app,
        host=config.host,
        port=config.port,
        log_level="warning",
        access_log=False,
        proxy_headers=False,
        server_header=False,
        timeout_graceful_shutdown=5,
    )
    server = uvicorn.Server(uv_cfg)
    try:
        server.run()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        reg = getattr(app_state, "_workspace_registry", None)
        if reg is not None:
            reg.close_all()
        app_state.close()


__all__ = [
    "READ_ONLY_ANNOTATIONS",
    "SERVER_INSTRUCTIONS",
    "TOOL_DESCRIPTIONS",
    "build_http_app",
    "build_mcp_server",
    "run_stdio",
    "run_streamable_http",
]
