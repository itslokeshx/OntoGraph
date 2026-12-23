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
        state.expansions.record_tool_call(
            workspace_id=ctx.workspace_id,
            snapshot_id=ctx.snapshot_id,
            response_bytes=len(raw),
            principal_id=principal,
        )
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
            force=args.force,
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
        state.expansions.record_tool_call(
            workspace_id=res.workspace_id,
            snapshot_id=res.snapshot_id,
            response_bytes=len(raw),
            principal_id=principal,
        )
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


def _read_best_excerpt_for_file(
    snap: Any,
    rel_path: str,
    *,
    frame_line: int | None,
    query_terms: set[str],
    excerpt_cap: int,
) -> tuple[int, int, str, bool, bool, bool] | None:
    from ontograph.context_packing.excerpts import clip_text_unicode_safe
    from ontograph.graph.ontology import NodeKind
    from ontograph.inputs.security import redact_production_text

    if not rel_path or is_secret_relative_path(rel_path):
        return None
    srows = snap.conn.execute(
        "SELECT n.short_name, n.qualname, n.line_start, n.line_end "
        "FROM files f JOIN nodes n ON n.file_id = f.file_id "
        "WHERE f.path = ? AND +n.kind = ? "
        "ORDER BY n.line_start ASC LIMIT 32",
        (rel_path, int(NodeKind.SYMBOL)),
    ).fetchall()

    chosen_ls: int | None = None
    chosen_le: int | None = None
    chosen_covers_sym = False
    if srows:
        best_sym: tuple[int, int, int, int] | None = None
        for idx, sr in enumerate(srows):
            sn = str(sr[0] or "").lower()
            qn = str(sr[1] or "").lower()
            s_ls, s_le = int(sr[2]), int(sr[3])
            if s_le < s_ls or s_ls < 1:
                continue
            span = s_le - s_ls + 1
            if span > 40:
                continue
            score = 0
            if frame_line is not None and s_ls <= frame_line <= s_le:
                score += 100
            if query_terms and any(qt in sn or qt in qn for qt in query_terms if len(qt) >= 3):
                score += 20
            cand = (score, -span if score > 0 else 0, -idx, s_ls)
            if best_sym is None or cand > best_sym:
                best_sym = cand
                chosen_ls, chosen_le = s_ls, s_le
                chosen_covers_sym = True

    if frame_line is None and chosen_ls is None:
        l_start, req_lines = 1, 30
    elif frame_line is not None and not chosen_covers_sym:
        l_start, req_lines = max(1, frame_line - 4), 16
    elif chosen_ls is not None and chosen_le is not None and (chosen_le - chosen_ls + 1) <= 30:
        sl_whole = snap.read_source(rel_path, line_start=1, line_end=31)
        whole_lines = (sl_whole.text or "").splitlines()
        if whole_lines and len(whole_lines) <= 30:
            safe_w, rc_w, _ = redact_production_text("\n".join(whole_lines))
            clipped_w, was_cw = clip_text_unicode_safe(safe_w, excerpt_cap)
            if clipped_w and not was_cw:
                return (1, len(whole_lines), clipped_w, rc_w > 0, True, True)
        l_start = chosen_ls
        req_lines = chosen_le - chosen_ls + 1
    else:
        l_start = max(1, (frame_line - 4) if frame_line is not None else 1)
        req_lines = 16

    probe_end = l_start + req_lines
    sl_probe = snap.read_source(rel_path, line_start=l_start, line_end=probe_end)
    probe_lines = (sl_probe.text or "").splitlines()
    has_more_after = len(probe_lines) > req_lines
    shown_lines = probe_lines[:req_lines]
    if not shown_lines:
        return None
    eff_end = l_start + len(shown_lines) - 1
    safe_t, rc_t, _ = redact_production_text("\n".join(shown_lines))
    clipped_t, was_clipped = clip_text_unicode_safe(safe_t, excerpt_cap)
    if not clipped_t:
        return None
    covers_file = l_start == 1 and not has_more_after
    covers_fn = bool(
        chosen_covers_sym
        and chosen_ls is not None
        and chosen_le is not None
        and chosen_ls >= l_start
        and chosen_le <= eff_end
    )
    if not covers_file and not covers_fn and not was_clipped:
        for sr in srows:
            s_ls, s_le = int(sr[2]), int(sr[3])
            if s_ls >= l_start and s_le <= eff_end and (
                frame_line is None or s_ls <= frame_line <= s_le
            ):
                covers_fn = True
                break
    is_complete = (covers_file or covers_fn) and not was_clipped
    return (l_start, eff_end, clipped_t, rc_t > 0, is_complete, covers_file and not was_clipped)


def _build_bug_evidence_bundle(
    state: MCPAppState,
    loc: Any,
    pol: BudgetPolicy,
    query_text: str,
) -> tuple[
    dict[str, tuple[int, int, str, bool, bool]],
    list[tuple[str, str, str, str, str, str]],
    list[tuple[str, str]],
    list[str],
    set[str],
]:
    from ontograph.graph.ontology import NodeKind, RelationFamily
    from ontograph.graph.traversal import neighbors_for_node
    from ontograph.intelligence.symbols import SEMANTIC_DEPENDENCY_RELATIONS
    from ontograph.retrieval.lexical import tokenize_query_terms

    extra_ex: dict[str, tuple[int, int, str, bool, bool]] = {}
    ctx_edges: list[tuple[str, str, str, str, str, str]] = []
    rel_tests: list[tuple[str, str]] = []
    notes: list[str] = []
    eof_paths: set[str] = set()
    if not loc.candidates or not loc.snapshot_id:
        return extra_ex, ctx_edges, rel_tests, notes, eof_paths

    q_terms = {t.lower() for t in tokenize_query_terms(query_text)}
    ext = loc.input_summary.get("extracted", {}) if isinstance(loc.input_summary, dict) else {}
    frame_by_path: dict[str, int] = {}
    for fr in ext.get("frames", ()):
        fp = str(fr.get("path", ""))
        if fp and fr.get("line") and fp not in frame_by_path:
            frame_by_path[fp] = int(fr["line"])

    pool_paths = {c.path for c in loc.candidates if c.path and not is_secret_relative_path(c.path)}
    want_bundle = pol.max_tokens >= 1200
    excerpt_cap = 680 if want_bundle else 360

    snap_ex, _st_ex = state.open_snapshot(check_live=False)
    try:
        top_paths = [
            c.path for c in loc.candidates[: (2 if want_bundle else 1)]
            if c.path and not is_secret_relative_path(c.path)
        ]
        connected_extra_path: str | None = None
        if want_bundle and snap_ex.graph is not None and top_paths:
            seed_paths = [
                c.path for c in loc.candidates[:3]
                if c.path and not is_secret_relative_path(c.path)
            ]
            ph = ",".join("?" for _ in seed_paths)
            node_rows = snap_ex.conn.execute(
                f"SELECT n.node_id, n.qualname, f.path, n.kind FROM files f "
                f"JOIN nodes n ON n.file_id = f.file_id "
                f"WHERE f.path IN ({ph}) AND +n.kind IN (?, ?) "
                f"ORDER BY f.path ASC, n.line_start ASC LIMIT 48",
                [*seed_paths, int(NodeKind.FILE), int(NodeKind.SYMBOL)],
            ).fetchall()
            seen_edges: set[tuple[str, str, str, str, str]] = set()
            seen_tests: set[str] = set()
            neighbor_ids: list[int] = []
            raw_edge_hits: list[tuple[str, str, str, int, str]] = []
            for nr in node_rows:
                nid = int(nr[0])
                src_q = str(nr[1])
                src_p = str(nr[2])
                if snap_ex.graph.dense_index(nid) is None:
                    continue
                nbrs = neighbors_for_node(
                    snap_ex.graph,
                    nid,
                    direction="both",
                    relations=set(SEMANTIC_DEPENDENCY_RELATIONS),
                    limit=10,
                )
                for nb in nbrs:
                    ev = "c" if nb.confidence >= 0.7 else "i"
                    if nb.relation_name in ("TESTS", "REV_TESTS"):
                        neighbor_ids.append(nb.dst_db_id)
                        raw_edge_hits.append((src_q, src_p, nb.relation_name, nb.dst_db_id, ev))
                    else:
                        neighbor_ids.append(nb.dst_db_id)
                        raw_edge_hits.append((src_q, src_p, nb.relation_name, nb.dst_db_id, ev))
            id_meta: dict[int, tuple[str, str]] = {}
            uniq_nids = sorted(set(neighbor_ids))
            if uniq_nids:
                nph = ",".join("?" for _ in uniq_nids)
                for dr in snap_ex.conn.execute(
                    f"SELECT node_id, qualname, file_path FROM nodes "
                    f"WHERE node_id IN ({nph}) AND file_path IS NOT NULL",
                    uniq_nids,
                ).fetchall():
                    dp = str(dr[2])
                    if not is_secret_relative_path(dp):
                        id_meta[int(dr[0])] = (str(dr[1]), dp)
            for src_q, src_p, rname, dst_id, ev in raw_edge_hits:
                dmeta = id_meta.get(dst_id)
                if dmeta is None:
                    continue
                dst_q, dst_p = dmeta
                if dst_p == src_p:
                    continue
                if rname in ("TESTS", "REV_TESTS"):
                    if dst_p not in seen_tests and len(rel_tests) < 4:
                        seen_tests.add(dst_p)
                        rel_tests.append((dst_p, ev))
                    continue
                ekey = (src_q, src_p, rname, dst_q, dst_p)
                if ekey not in seen_edges and len(ctx_edges) < 8:
                    seen_edges.add(ekey)
                    ctx_edges.append((src_q, src_p, rname, dst_q, dst_p, ev))
                if (
                    connected_extra_path is None
                    and src_p == top_paths[0]
                    and dst_p in pool_paths
                    and dst_p not in top_paths
                    and rname in ("CALLS", "REV_CALLS", "HTTP_LINK", "REV_HTTP_LINK", "UI_LINK")
                ):
                    connected_extra_path = dst_p

            if not seen_tests and loc.candidates:
                fnode = snap_ex.conn.execute(
                    "SELECT n.node_id FROM files f JOIN nodes n ON n.file_id = f.file_id "
                    "WHERE f.path = ? AND +n.kind = ? LIMIT 1",
                    (top_paths[0], int(NodeKind.FILE)),
                ).fetchone()
                if fnode is not None:
                    for tb in neighbors_for_node(
                        snap_ex.graph,
                        int(fnode[0]),
                        direction="in",
                        relations={RelationFamily.TESTS},
                        limit=4,
                    ):
                        tmeta = id_meta.get(tb.dst_db_id)
                        if tmeta is not None and tmeta[1] not in seen_tests:
                            seen_tests.add(tmeta[1])
                            rel_tests.append((tmeta[1], "c" if tb.confidence >= 0.7 else "i"))

        target_ex_paths = list(top_paths)
        if connected_extra_path and connected_extra_path not in target_ex_paths:
            target_ex_paths.append(connected_extra_path)
        for ep in target_ex_paths:
            try:
                ex_item = _read_best_excerpt_for_file(
                    snap_ex,
                    ep,
                    frame_line=frame_by_path.get(ep),
                    query_terms=q_terms,
                    excerpt_cap=excerpt_cap,
                )
            except Exception:
                ex_item = None
            if ex_item is not None:
                extra_ex[ep] = ex_item[:5]
                if ex_item[5]:
                    eof_paths.add(ep)
    finally:
        snap_ex.close()

    if any(not val[4] for val in extra_ex.values()):
        notes.append("partial_excerpts_present")
    if ctx_edges:
        notes.append("static_edges_only_not_exhaustive")
    elif want_bundle:
        notes.append("no_verified_static_edges")
    return extra_ex, ctx_edges, rel_tests, notes, eof_paths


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

        extra_ex, ctx_edges, rel_tests, ev_notes, eof_paths = _build_bug_evidence_bundle(
            state, loc, pol, args.query
        )
        if loc.retrieval_status == "NO_MATCH" or loc.total_pool_size == 0:
            if "no_reliable_candidate_not_proof_of_none" not in ev_notes:
                ev_notes.append("no_reliable_candidate_not_proof_of_none")
            ev_notes.append("retry_concrete_terms_or_native_search")
        doc, raw, _ = pack_bug_localization(
            loc,
            pol,
            extra_excerpts=extra_ex,
            context_edges=ctx_edges,
            related_tests=rel_tests,
            evidence_notes=ev_notes,
        )
        cand_sha = {c.path: c.sha256 for c in loc.candidates}
        complete_sent_paths: set[str] = set()
        packed_paths = list(doc.get("paths", []))
        for it in doc.get("items", []):
            if (
                isinstance(it, dict)
                and it.get("complete") is True
                and it.get("ex")
                and isinstance(it.get("p"), int)
                and 0 <= it["p"] < len(packed_paths)
                and isinstance(it.get("ls"), int)
                and isinstance(it.get("le"), int)
            ):
                p_str = str(packed_paths[it["p"]])
                complete_sent_paths.add(p_str)
                state.expansions.mark_sent(
                    workspace_id=loc.workspace_id,
                    snapshot_id=loc.snapshot_id,
                    path=p_str,
                    line_start=int(it["ls"]),
                    line_end=int(it["le"]),
                    principal_id=principal,
                    content_sha256=cand_sha.get(p_str),
                    byte_count=len(str(it["ex"]).encode("utf-8", "replace")),
                    eof=p_str in eof_paths,
                )

        if ctx_edges and loc.snapshot_id:
            state.expansions.record_delivered_symbols_edges(
                workspace_id=loc.workspace_id,
                snapshot_id=loc.snapshot_id,
                edges=[f"{e[0]}:{e[2]}:{e[3]}" for e in ctx_edges[:8]],
                principal_id=principal,
            )

        entries: list[tuple[str, str, str, dict[str, Any] | None]] = [
            ("source_excerpt", c.path, f"suspect:{c.path}", None)
            for c in loc.candidates[:4]
            if c.path
            and not is_secret_relative_path(c.path)
            and c.path not in complete_sent_paths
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
        state.expansions.record_tool_call(
            workspace_id=loc.workspace_id,
            snapshot_id=loc.snapshot_id,
            response_bytes=len(raw),
            principal_id=principal,
        )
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
        if res.snapshot_id:
            state.expansions.record_delivered_symbols_edges(
                workspace_id=res.workspace_id,
                snapshot_id=res.snapshot_id,
                symbols=[m.symbol_key for m in res.matches[:16] if m.symbol_key],
                principal_id=principal,
            )
            state.expansions.record_tool_call(
                workspace_id=res.workspace_id,
                snapshot_id=res.snapshot_id,
                response_bytes=len(raw),
                principal_id=principal,
            )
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
            if tr.snapshot_id:
                state.expansions.record_delivered_symbols_edges(
                    workspace_id=tr.workspace_id,
                    snapshot_id=tr.snapshot_id,
                    edges=[f"{e.src_symbol}:{e.relation}:{e.dst_symbol}" for e in tr.edges[:16]],
                    principal_id=principal,
                )
                state.expansions.record_tool_call(
                    workspace_id=tr.workspace_id,
                    snapshot_id=tr.snapshot_id,
                    response_bytes=len(raw),
                    principal_id=principal,
                )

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
                content_sha256=str(res.payload.get("sha") or "") or None,
                byte_count=len(res.payload["excerpt"].encode("utf-8", "replace")),
            )
        elif res.status == "OK" and res.payload.get("already_sent"):
            state.expansions.record_evidence_bytes(
                workspace_id=res.workspace_id,
                snapshot_id=res.snapshot_id,
                repeated_bytes=256,
                principal_id=principal,
            )
        state.expansions.record_tool_call(
            workspace_id=res.workspace_id,
            snapshot_id=res.snapshot_id,
            response_bytes=len(raw),
            is_expansion=True,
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
        principal_st: str | None = None
        if ws_id:
            principal_st = _authorize_caller(state, ws_id)
        doc, raw, _ = pack_status_or_error(status, pol)
        with_caps = dict(doc)
        with_caps["caps"] = _available_inference_modes(state)
        from ontograph.index.lifecycle import compact_lifecycle_summary

        lc_st = state.lifecycle.status()
        with_caps["lc"] = compact_lifecycle_summary(lc_st)
        snap_id_st = str(status.get("snapshot_id", ""))
        if ws_id and snap_id_st:
            with_caps["ses"] = state.expansions.session_summary(
                workspace_id=ws_id,
                snapshot_id=snap_id_st,
                principal_id=principal_st,
            )
        cap_doc, cap_raw, _cap_t, fits = finalize_with_accounting(with_caps, pol)
        if fits:
            doc, raw = cap_doc, cap_raw
        else:
            no_ses = dict(doc)
            no_ses["caps"] = with_caps["caps"]
            no_ses["lc"] = with_caps["lc"]
            cap_doc2, cap_raw2, _cap_t2, fits2 = finalize_with_accounting(no_ses, pol)
            if fits2:
                doc, raw = cap_doc2, cap_raw2
            else:
                no_lc = dict(doc)
                no_lc["caps"] = with_caps["caps"]
                cap_doc3, cap_raw3, _cap_t3, fits3 = finalize_with_accounting(no_lc, pol)
                if fits3:
                    doc, raw = cap_doc3, cap_raw3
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
