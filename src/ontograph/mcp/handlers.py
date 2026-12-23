"""Transport-independent handlers for the 7 core OntoGraph MCP tools.

All responses pass through Phase 4D `ontograph-pack-v1` packing.
Zero unnecessary duplication between `structured_content` and `content`:
  - `output_mode="auto"` (default):
      * protocol >= "2025-06-18" (including "2026-07-28"): `structured_content` only (`content=[]`).
      * legacy protocol (< "2025-06-18"): compact JSON `TextContent` only.
  - `output_mode="structured"`: `structured_content` only.
  - `output_mode="text"`: compact JSON `TextContent` only.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from mcp.types import CallToolResult, TextContent

from ontograph.context_packing.budget import BudgetPolicy, finalize_with_accounting
from ontograph.context_packing.packers import (
    pack_bug_localization,
    pack_change_impact,
    pack_codebase_context,
    pack_dependency_trace,
    pack_expansion_result,
    pack_status_or_error,
    pack_symbol_lookup,
    pack_task_context,
)
from ontograph.errors import WorkspaceSecurityError
from ontograph.graph.ontology import RelationFamily
from ontograph.inputs.contracts import DiagnosticInput
from ontograph.mcp.auth import is_secret_relative_path, resolve_principal_and_authorize_workspace
from ontograph.mcp.config import OutputMode
from ontograph.mcp.errors import pack_error_response
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.observability import log_event
from ontograph.mcp.schemas import (
    CodebaseContextArgs,
    ExpandContextArgs,
    FindSymbolArgs,
    IndexStatusArgs,
    LocateBugArgs,
    TaskContextArgs,
    TraceDependenciesArgs,
)

MODERN_STRUCTURED_PROTOCOL_MIN = "2025-06-18"


def format_call_tool_result(
    doc: dict[str, Any],
    raw: bytes,
    *,
    output_mode: OutputMode,
    protocol_version: str | None,
    is_error: bool = False,
) -> CallToolResult:
    """Wrap packed `ontograph-pack-v1` output cleanly without duplicating payload bytes."""
    use_structured: bool
    if output_mode == "structured":
        use_structured = True
    elif output_mode == "text":
        use_structured = False
    else:
        use_structured = bool(
            protocol_version and protocol_version >= MODERN_STRUCTURED_PROTOCOL_MIN
        )

    if use_structured:
        return CallToolResult(
            content=[],
            structured_content=doc,
            is_error=is_error,
        )
    return CallToolResult(
        content=[TextContent(type="text", text=raw.decode("utf-8"))],
        structured_content=None,
        is_error=is_error,
    )


def _attach_continuation(
    doc: dict[str, Any],
    raw: bytes,
    cont: list[str],
    pol: BudgetPolicy,
) -> tuple[dict[str, Any], bytes]:
    """Attach bounded opaque continuation handles while keeping `tok.b`/`tok.t` exact."""
    if not cont:
        return doc, raw
    existing = list(doc.get("cont", [])) if isinstance(doc.get("cont"), list) else []
    merged: list[str] = []
    for tok in [*existing, *cont]:
        if tok not in merged:
            merged.append(tok)
    for n in range(min(8, len(merged)), 0, -1):
        cand = dict(doc)
        cand["cont"] = merged[:n]
        new_doc, new_raw, _est, fits = finalize_with_accounting(cand, pol)
        if fits:
            return new_doc, new_raw
    return doc, raw


def _authorize_caller(state: MCPAppState, workspace_id: str) -> str | None:
    return resolve_principal_and_authorize_workspace(
        workspace_id=workspace_id,
        workspace_root=state.authorizer.root,
        workspace_claim=state.config.workspace_claim,
    )


def _filter_paths(state: MCPAppState, paths: list[str]) -> list[str]:
    return [state.authorizer.validate_relative_path(p, allow_missing=True) for p in paths]


def handle_get_codebase_context(
    state: MCPAppState,
    args: CodebaseContextArgs,
    *,
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
) -> CallToolResult:
    t0 = time.perf_counter()
    pol = state.budget_policy(args.budget)
    mode = output_mode or state.config.output_mode
    try:
        ctx = state.get_codebase_context_cached(check_live=args.check_live)
        principal = _authorize_caller(state, ctx.workspace_id)
        entries: list[tuple[str, str, str, dict[str, Any] | None]] = [
            ("file_detail", str(ep["path"]), f"entry:{ep['path']}", None)
            for ep in ctx.entry_points[:4]
            if ep.get("path") and not is_secret_relative_path(str(ep["path"]))
        ]
        cont = state.register_handles(
            workspace_id=ctx.workspace_id,
            generation=ctx.generation,
            snapshot_id=ctx.snapshot_id,
            principal_id=principal,
            entries=entries,
        )
        doc, raw, _ = pack_codebase_context(ctx, pol)
        doc, raw = _attach_continuation(doc, raw, cont, pol)
        log_event(
            state.logger,
            logging.INFO,
            "tool.get_codebase_context",
            status=doc.get("st"),
            bytes=len(raw),
            ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
        return format_call_tool_result(
            doc, raw, output_mode=mode, protocol_version=protocol_version
        )
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc, raw, output_mode=mode, protocol_version=protocol_version, is_error=True
        )


def handle_get_task_context(
    state: MCPAppState,
    args: TaskContextArgs,
    *,
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
) -> CallToolResult:
    t0 = time.perf_counter()
    pol = state.budget_policy(args.budget)
    mode = output_mode or state.config.output_mode
    try:
        principal = _authorize_caller(state, state.workspace_id)
        safe_paths = _filter_paths(state, args.paths)
        d_inp = DiagnosticInput(
            query=args.query,
            paths=tuple(safe_paths),
            symbols=tuple(args.symbols),
            routes=tuple(args.routes),
            limit=args.limit,
            deadline_ms=state.config.request_timeout_s * 1000.0,
        )
        # Never force bug-trained ML models onto general task_context calls.
        res = state.intelligence.get_task_context(
            state.authorizer.root,
            args.query,
            diagnostic_input=d_inp,
            intent_override=args.intent,
            use_graph=args.use_graph,
            use_bug_ranker=False,
            include_excerpts=args.include_excerpts,
            principal_id=principal,
            limit=args.limit,
            deadline_ms=state.config.request_timeout_s * 1000.0,
            cache_dir=state.cache_dir,
            check_live=args.check_live,
        )
        if res.workspace_id:
            _authorize_caller(state, res.workspace_id)
        entries: list[tuple[str, str, str, dict[str, Any] | None]] = []
        if not args.include_excerpts:
            entries.extend(
                ("source_excerpt", it.path, f"excerpt:{it.path}", None)
                for it in res.items[:2]
                if it.path and not is_secret_relative_path(it.path)
            )
        if res.items:
            p0 = res.items[0].path
            if p0 and not is_secret_relative_path(p0):
                entries.append(("related_tests", p0, f"tests:{p0}", None))
        cont = (
            state.register_handles(
                workspace_id=res.workspace_id,
                generation=res.generation,
                snapshot_id=res.snapshot_id,
                principal_id=principal,
                entries=entries,
            )
            if res.snapshot_id
            else []
        )
        doc, raw, _ = pack_task_context(res, pol)
        doc, raw = _attach_continuation(doc, raw, cont, pol)
        log_event(
            state.logger,
            logging.INFO,
            "tool.get_task_context",
            status=doc.get("st"),
            intent=doc.get("intent"),
            bytes=len(raw),
            ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
        return format_call_tool_result(
            doc, raw, output_mode=mode, protocol_version=protocol_version
        )
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc, raw, output_mode=mode, protocol_version=protocol_version, is_error=True
        )


def handle_locate_bug(
    state: MCPAppState,
    args: LocateBugArgs,
    *,
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
) -> CallToolResult:
    t0 = time.perf_counter()
    pol = state.budget_policy(args.budget)
    mode = output_mode or state.config.output_mode
    try:
        principal = _authorize_caller(state, state.workspace_id)
        safe_paths = _filter_paths(state, args.paths)
        if args.log:
            log_bytes = len(args.log.encode("utf-8", "surrogatepass"))
            max_b = state.config.effective_inline_log_max_bytes
            if log_bytes > max_b:
                raise ValueError(
                    f"Inline log ({log_bytes} UTF-8 bytes) exceeds {state.config.transport} "
                    f"inline limit ({max_b} bytes). Supply an authorized workspace-relative "
                    "log_path (up to 64 MiB) instead."
                )
        auth_log_path: str | None = None
        if args.log_path:
            auth_log_path = state.authorizer.authorize_log_path(args.log_path)

        d_inp = DiagnosticInput(
            query=args.query,
            log=args.log,
            stack=args.stack,
            log_path=auth_log_path,
            paths=tuple(safe_paths),
            symbols=tuple(args.symbols),
            routes=tuple(args.routes),
            include_tests=args.include_tests,
            include_docs=args.include_docs,
            limit=args.limit,
            deadline_ms=state.config.request_timeout_s * 1000.0,
        )
        eng = state.get_bug_engine()
        req_mode = args.mode or state.config.default_bug_mode
        loc = eng.locate_input(
            state.authorizer.root,
            d_inp,
            mode=req_mode,
            cache_dir=state.cache_dir,
        )
        if loc.ranking.degraded:
            state.metrics.record_degraded_fallback()

        top_excerpt: tuple[int, int, str, bool, bool] | None = None
        if loc.candidates and loc.snapshot_id:
            c0 = loc.candidates[0]
            if c0.path and not is_secret_relative_path(c0.path):
                try:
                    snap_ex, _st_ex = state.open_snapshot(check_live=False)
                    try:
                        l_start = 1
                        frame_line: int | None = None
                        ext = (
                            loc.input_summary.get("extracted", {})
                            if isinstance(loc.input_summary, dict)
                            else {}
                        )
                        for fr in ext.get("frames", ()):
                            if str(fr.get("path", "")) == c0.path and fr.get("line"):
                                frame_line = int(fr["line"])
                                l_start = max(1, frame_line - 4)
                                break
                        probe_end = l_start + 16
                        sl_probe = snap_ex.read_source(
                            c0.path, line_start=l_start, line_end=probe_end
                        )
                        probe_lines = (sl_probe.text or "").splitlines()
                        has_more_after = len(probe_lines) > 16
                        shown_lines = probe_lines[:16]
                        if shown_lines:
                            from ontograph.context_packing.excerpts import clip_text_unicode_safe
                            from ontograph.inputs.security import redact_production_text

                            eff_end = l_start + len(shown_lines) - 1
                            excerpt_src = "\n".join(shown_lines)
                            safe_t, rc_t, _ = redact_production_text(excerpt_src)
                            clipped_t, was_clipped = clip_text_unicode_safe(safe_t, 360)
                            if clipped_t:
                                covers_file = l_start == 1 and not has_more_after
                                covers_fn = False
                                if not covers_file and not was_clipped:
                                    from ontograph.graph.ontology import NodeKind

                                    srows = snap_ex.conn.execute(
                                        "SELECT n.line_start, n.line_end FROM files f "
                                        "JOIN nodes n ON n.file_id = f.file_id "
                                        "WHERE f.path = ? AND n.kind = ? "
                                        "ORDER BY n.line_start ASC LIMIT 24",
                                        (c0.path, int(NodeKind.SYMBOL)),
                                    ).fetchall()
                                    for sr in srows:
                                        s_ls, s_le = int(sr[0]), int(sr[1])
                                        if s_ls >= l_start and s_le <= eff_end and (
                                            frame_line is None or s_ls <= frame_line <= s_le
                                        ):
                                            covers_fn = True
                                            break
                                is_complete = (covers_file or covers_fn) and not was_clipped
                                top_excerpt = (l_start, eff_end, clipped_t, rc_t > 0, is_complete)
                    finally:
                        snap_ex.close()
                except Exception:
                    top_excerpt = None

        doc, raw, _ = pack_bug_localization(loc, pol, top_excerpt=top_excerpt)
        sent_complete_top_path: str | None = None
        if loc.candidates and loc.snapshot_id:
            packed_items = doc.get("items")
            if isinstance(packed_items, list) and packed_items:
                it0 = packed_items[0]
                if (
                    isinstance(it0, dict)
                    and it0.get("rk") == 1
                    and it0.get("complete") is True
                    and it0.get("ex")
                    and isinstance(it0.get("ls"), int)
                    and isinstance(it0.get("le"), int)
                ):
                    sent_complete_top_path = loc.candidates[0].path
                    state.expansions.mark_sent(
                        workspace_id=loc.workspace_id,
                        snapshot_id=loc.snapshot_id,
                        path=sent_complete_top_path,
                        line_start=int(it0["ls"]),
                        line_end=int(it0["le"]),
                        principal_id=principal,
                    )

        entries: list[tuple[str, str, str, dict[str, Any] | None]] = [
            ("source_excerpt", c.path, f"suspect:{c.path}", None)
            for c in loc.candidates[:4]
            if c.path
            and not is_secret_relative_path(c.path)
            and c.path != sent_complete_top_path
        ]
        if loc.input_summary:
            entries.append(
                (
                    "diagnostic_evidence",
                    "diag:0",
                    "diagnostic summary",
                    {"evidence": loc.input_summary},
                )
            )
        cont = (
            state.register_handles(
                workspace_id=loc.workspace_id,
                generation=loc.generation,
                snapshot_id=loc.snapshot_id,
                principal_id=principal,
                entries=entries,
            )
            if loc.snapshot_id
            else []
        )

        doc, raw = _attach_continuation(doc, raw, cont, pol)
        log_event(
            state.logger,
            logging.INFO,
            "tool.locate_bug",
            status=doc.get("st"),
            req_mode=req_mode,
            actual=loc.ranking.actual_ranker,
            selection=loc.ranking.selection_reason,
            degraded=loc.ranking.degraded,
            bytes=len(raw),
            ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
        return format_call_tool_result(
            doc, raw, output_mode=mode, protocol_version=protocol_version
        )
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc, raw, output_mode=mode, protocol_version=protocol_version, is_error=True
        )


def handle_find_symbol(
    state: MCPAppState,
    args: FindSymbolArgs,
    *,
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
) -> CallToolResult:
    t0 = time.perf_counter()
    pol = state.budget_policy(args.budget)
    mode = output_mode or state.config.output_mode
    try:
        safe_hint: str | None = None
        if args.path_hint:
            safe_hint = state.authorizer.validate_relative_path(
                args.path_hint, allow_missing=True
            )
        res = state.intelligence.find_symbol(
            state.authorizer.root,
            args.resolved_symbol,
            kind=args.kind,
            path_hint=safe_hint,
            allow_partial=args.allow_partial,
            limit=args.limit,
            cache_dir=state.cache_dir,
            check_live=args.check_live,
        )
        principal = _authorize_caller(state, res.workspace_id)
        entries: list[tuple[str, str, str, dict[str, Any] | None]] = [
            ("symbol_neighbors", m.symbol_key, f"neighbors:{m.qualname}", None)
            for m in res.matches[:4]
            if m.symbol_key and not (m.file_path and is_secret_relative_path(m.file_path))
        ]
        cont = (
            state.register_handles(
                workspace_id=res.workspace_id,
                generation=res.generation,
                snapshot_id=res.snapshot_id,
                principal_id=principal,
                entries=entries,
            )
            if res.snapshot_id
            else []
        )
        doc, raw, _ = pack_symbol_lookup(res, pol)
        doc, raw = _attach_continuation(doc, raw, cont, pol)
        log_event(
            state.logger,
            logging.INFO,
            "tool.find_symbol",
            status=doc.get("st"),
            matches=len(res.matches),
            bytes=len(raw),
            ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
        return format_call_tool_result(
            doc, raw, output_mode=mode, protocol_version=protocol_version
        )
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc, raw, output_mode=mode, protocol_version=protocol_version, is_error=True
        )


def handle_trace_dependencies(
    state: MCPAppState,
    args: TraceDependenciesArgs,
    *,
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
) -> CallToolResult:
    t0 = time.perf_counter()
    pol = state.budget_policy(args.budget)
    mode = output_mode or state.config.output_mode
    try:
        target = args.target
        if "/" in target or "\\" in target or target.startswith("."):
            target = state.authorizer.validate_relative_path(target, allow_missing=True)
        elif is_secret_relative_path(target):
            raise WorkspaceSecurityError(f"Access to excluded secret/config path denied: {target}")

        if args.mode == "impact":
            imp = state.intelligence.analyze_change_impact(
                state.authorizer.root,
                [target],
                max_depth=args.max_depth,
                max_nodes=args.max_nodes,
                max_edges=args.max_edges,
                deadline_ms=state.config.request_timeout_s * 1000.0,
                cache_dir=state.cache_dir,
                check_live=args.check_live,
            )
            principal = _authorize_caller(state, imp.workspace_id)
            entries: list[tuple[str, str, str, dict[str, Any] | None]] = [
                ("source_excerpt", str(d["file_path"]), f"impact:{d['file_path']}", None)
                for d in imp.direct_dependents[:4]
                if d.get("file_path") and not is_secret_relative_path(str(d["file_path"]))
            ]
            cont = (
                state.register_handles(
                    workspace_id=imp.workspace_id,
                    generation=imp.generation,
                    snapshot_id=imp.snapshot_id,
                    principal_id=principal,
                    entries=entries,
                )
                if imp.snapshot_id
                else []
            )
            doc, raw, _ = pack_change_impact(imp, pol)
            doc, raw = _attach_continuation(doc, raw, cont, pol)
        else:
            rels = {RelationFamily[r] for r in args.relations} if args.relations else None
            tr = state.intelligence.trace_dependencies(
                state.authorizer.root,
                target,
                direction=args.direction,
                relations=rels,
                max_depth=args.max_depth,
                max_nodes=args.max_nodes,
                max_edges=args.max_edges,
                include_inferred=args.include_inferred,
                deadline_ms=state.config.request_timeout_s * 1000.0,
                cache_dir=state.cache_dir,
                check_live=args.check_live,
            )
            principal = _authorize_caller(state, tr.workspace_id)
            edge_meta: dict[str, Any] | None = (
                {"relations": [r.name for r in rels]} if rels else None
            )
            edge_entries: list[tuple[str, str, str, dict[str, Any] | None]] = [
                ("dependency_edges", str(sm["symbol_key"]), "extra edges", edge_meta)
                for sm in tr.seed_matches[:1]
                if sm.get("symbol_key")
                and not (sm.get("file_path") and is_secret_relative_path(str(sm["file_path"])))
            ]
            cont = (
                state.register_handles(
                    workspace_id=tr.workspace_id,
                    generation=tr.generation,
                    snapshot_id=tr.snapshot_id,
                    principal_id=principal,
                    entries=edge_entries,
                )
                if tr.snapshot_id
                else []
            )
            doc, raw, _ = pack_dependency_trace(tr, pol)
            doc, raw = _attach_continuation(doc, raw, cont, pol)

        log_event(
            state.logger,
            logging.INFO,
            "tool.trace_dependencies",
            mode=args.mode,
            status=doc.get("st"),
            bytes=len(raw),
            ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
        return format_call_tool_result(
            doc, raw, output_mode=mode, protocol_version=protocol_version
        )
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc, raw, output_mode=mode, protocol_version=protocol_version, is_error=True
        )


def handle_expand_context(
    state: MCPAppState,
    args: ExpandContextArgs,
    *,
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
) -> CallToolResult:
    t0 = time.perf_counter()
    pol = state.budget_policy(args.budget)
    mode = output_mode or state.config.output_mode
    try:
        principal: str | None = None
        snap, status = state.open_snapshot(check_live=False)
        try:
            ws_id = str(status["workspace_id"])
            principal = _authorize_caller(state, ws_id)
            res = state.expansions.expand(
                snap,
                token=args.handle,
                workspace_id=ws_id,
                principal_id=principal,
                line_start=args.line_start,
                line_end=args.line_end,
                max_items=args.max_items,
                force=args.force,
                record_sent=False,
            )
        finally:
            snap.close()
        doc, raw, _ = pack_expansion_result(res, pol)
        if (
            res.status == "OK"
            and res.target_kind in ("file_detail", "source_excerpt")
            and not doc.get("trunc")
            and isinstance(res.payload.get("excerpt"), str)
            and res.payload["excerpt"]
            and not res.payload.get("already_sent")
            and isinstance(res.payload.get("lines"), list)
            and len(res.payload["lines"]) == 2
        ):
            ls_s, le_s = int(res.payload["lines"][0]), int(res.payload["lines"][1])
            state.expansions.mark_sent(
                workspace_id=res.workspace_id,
                snapshot_id=res.snapshot_id,
                path=res.target_key,
                line_start=ls_s,
                line_end=max(ls_s, le_s),
                principal_id=principal,
            )
        is_err = res.status in ("INVALID_HANDLE", "STALE_HANDLE")
        log_event(
            state.logger,
            logging.INFO,
            "tool.expand_context",
            status=res.status,
            kind=res.target_kind,
            bytes=len(raw),
            ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
        return format_call_tool_result(
            doc, raw, output_mode=mode, protocol_version=protocol_version, is_error=is_err
        )
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc, raw, output_mode=mode, protocol_version=protocol_version, is_error=True
        )


def _available_inference_modes(state: MCPAppState) -> dict[str, Any]:
    import importlib.util

    def _present(mod: str) -> bool:
        try:
            return importlib.util.find_spec(mod) is not None
        except (ImportError, ValueError):
            return False

    from ontograph.inference.artifacts import (
        verify_compact_gnn_bundle,
        verify_lightgbm_bundle,
    )
    from ontograph.inference.config import (
        InferenceConfig,
        RankingMode,
        resolve_compact_gnn_bundle_dir,
        resolve_lightgbm_bundle_dir,
    )
    from ontograph.inference.contracts import ModelHealth
    from ontograph.inputs.security import sanitize_error_message

    active_ranker: str | None = None
    if state._bug_engine is not None:
        active_ranker = state._bug_engine.active_ranker
        health_map = state._bug_engine.health()
        lgb_pkg = bool(health_map["fast"].runtime_available)
        torch_pkg = bool(health_map["graph"].runtime_available)
        rankers_out = {
            k: {
                "runtime_available": bool(r.runtime_available),
                "bundle_available": bool(r.bundle_available),
                "bundle_verified": bool(r.bundle_verified),
                "loaded": bool(r.loaded),
                "available": bool(r.health_status == ModelHealth.READY),
                "active": bool(r.active),
                "reason": sanitize_error_message(r.reason, max_len=80) if r.reason else None,
            }
            for k, r in health_map.items()
        }
    else:
        lgb_pkg = _present("lightgbm")
        torch_pkg = _present("torch")
        cfg = InferenceConfig(
            default_mode=RankingMode(state.config.default_bug_mode),
            model_root=state.config.model_root,
            lightgbm_bundle_dir=state.config.lightgbm_dir,
            compact_gnn_bundle_dir=state.config.gnn_dir,
            cpu_threads=state.config.cpu_threads,
        )

        def _check_ranker(mode_name: str, pkg_ok: bool, pkg_name: str) -> dict[str, Any]:
            bdir = (
                resolve_lightgbm_bundle_dir(cfg)
                if mode_name == "fast"
                else resolve_compact_gnn_bundle_dir(cfg)
            )
            bundle_avail = bdir is not None and bdir.is_dir()
            bundle_ver = False
            reason: str | None = None
            if bundle_avail and bdir is not None:
                try:
                    if mode_name == "fast":
                        verify_lightgbm_bundle(bdir, cfg)
                    else:
                        verify_compact_gnn_bundle(bdir, cfg)
                    bundle_ver = True
                except Exception as exc:
                    reason = f"bundle_invalid:{type(exc).__name__}"
            else:
                reason = "bundle_not_found"
            if bundle_ver and not pkg_ok:
                reason = f"{pkg_name}_not_installed"
            return {
                "runtime_available": pkg_ok,
                "bundle_available": bundle_avail,
                "bundle_verified": bundle_ver,
                "loaded": False,
                "available": pkg_ok and bundle_ver,
                "active": False,
                "reason": reason,
            }

        rankers_out = {
            "light": {
                "runtime_available": True,
                "bundle_available": False,
                "bundle_verified": True,
                "loaded": True,
                "available": True,
                "active": False,
                "reason": None,
            },
            "fast": _check_ranker("fast", lgb_pkg, "lightgbm"),
            "graph": _check_ranker("graph", torch_pkg, "torch"),
        }

    modes = ["auto", "light"]
    if rankers_out["fast"]["available"]:
        modes.append("fast")
    if rankers_out["graph"]["available"]:
        modes.append("graph")
    return {
        "modes": modes,
        "default": state.config.default_bug_mode,
        "active_ranker": active_ranker,
        "lgb": lgb_pkg,
        "torch": torch_pkg,
        "rankers": rankers_out,
    }


def handle_get_index_status(
    state: MCPAppState,
    args: IndexStatusArgs,
    *,
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
) -> CallToolResult:
    pol: BudgetPolicy = state.budget_policy(args.budget)
    mode = output_mode or state.config.output_mode
    try:
        status = state.index_status(check_live=args.check_live)
        ws_id = str(status.get("workspace_id", ""))
        if ws_id:
            _authorize_caller(state, ws_id)
        doc, raw, _ = pack_status_or_error(status, pol)
        # Attach non-sensitive inference capability summary while keeping tok.b / tok.t exact.
        with_caps = dict(doc)
        with_caps["caps"] = _available_inference_modes(state)
        cap_doc, cap_raw, _cap_t, fits = finalize_with_accounting(with_caps, pol)
        if fits:
            doc, raw = cap_doc, cap_raw
        return format_call_tool_result(
            doc, raw, output_mode=mode, protocol_version=protocol_version
        )
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc, raw, output_mode=mode, protocol_version=protocol_version, is_error=True
        )


__all__ = [
    "MODERN_STRUCTURED_PROTOCOL_MIN",
    "format_call_tool_result",
    "handle_expand_context",
    "handle_find_symbol",
    "handle_get_codebase_context",
    "handle_get_index_status",
    "handle_get_task_context",
    "handle_locate_bug",
    "handle_trace_dependencies",
]
