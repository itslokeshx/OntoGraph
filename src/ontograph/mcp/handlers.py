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

import contextlib
import json
import logging
import os
import re
import threading
import time
from contextvars import ContextVar
from dataclasses import replace as dc_replace
from pathlib import Path
from typing import Any

from mcp.types import CallToolResult, TextContent

from ontograph.context_packing.budget import BudgetPolicy, finalize_with_accounting
from ontograph.context_packing.delivery import record_packed_delivery
from ontograph.context_packing.excerpts import EvidenceSpan
from ontograph.context_packing.graph_evidence import GraphEvidenceMode, collect_graph_evidence
from ontograph.context_packing.markdown_renderer import render_pack_markdown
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
from ontograph.errors import SnapshotNotFoundError, WorkspaceSecurityError
from ontograph.graph.ontology import RelationFamily
from ontograph.index.inventory import require_visible_source
from ontograph.inputs.contracts import DiagnosticInput
from ontograph.mcp.auth import is_secret_relative_path, resolve_principal_and_authorize_workspace
from ontograph.mcp.config import OutputMode, WireFormat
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
_WEAK_CONFIG_SUFFIXES: tuple[str, ...] = (
    ".mod",
    ".sum",
    ".lock",
    ".toml",
    ".yaml",
    ".yml",
    ".json",
    ".ini",
    ".cfg",
)
_WEAK_CONFIG_NAMES: frozenset[str] = frozenset(
    {
        "go.mod",
        "go.sum",
        "package.json",
        "package-lock.json",
        "cargo.toml",
        "pyproject.toml",
        "requirements.txt",
        "makefile",
    }
)


_EXPLICIT_COMPOUND_ID_RE = re.compile(
    r"\b(?:[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*|[a-z][a-z0-9]*[A-Z][A-Za-z0-9]*|[a-z][a-z0-9]*(?:_[a-z0-9]+)+)\b"
)

_REQUEST_DEADLINE_MONO: ContextVar[float | None] = ContextVar(
    "ontograph_req_deadline_mono", default=None
)
_REQUEST_CANCEL_EVENT: ContextVar[threading.Event | None] = ContextVar(
    "ontograph_req_cancel_event", default=None
)

_EXACT_LOOKUP_FILLER_WORDS: frozenset[str] = frozenset(
    {
        "where", "is", "are", "the", "a", "an", "in", "of", "to", "for", "on", "at",
        "find", "locate", "show", "me", "read", "open", "view", "print", "display",
        "inspect", "check", "look", "go", "definition", "defined", "symbol", "function",
        "class", "method", "file", "line", "lines", "exact", "source", "code", "body",
        "signature", "parameters", "return", "type", "this", "our", "repo", "repository",
        "codebase", "please", "could", "you", "help", "can", "so", "i", "its", "and",
        "or", "from", "with", "which", "contains", "defines", "implements",
    }
)


def _effective_request_deadline(
    state: MCPAppState, explicit_deadline_mono: float | None = None
) -> tuple[float, float]:
    dl = (
        explicit_deadline_mono
        if explicit_deadline_mono is not None
        else _REQUEST_DEADLINE_MONO.get()
    )
    if dl is None:
        dl = time.monotonic() + float(state.config.request_timeout_s)
    rem_ms = max(0.0, (dl - time.monotonic()) * 1000.0)
    return dl, rem_ms


def _effective_cancel_event(
    explicit: threading.Event | None = None,
) -> threading.Event | None:
    return explicit if explicit is not None else _REQUEST_CANCEL_EVENT.get()


def _make_deterministic_ranking_meta(
    *,
    requested_mode: str,
    model_id: str,
    selection_reason: str,
    degraded: bool = False,
    fallback_reason: str | None = None,
) -> Any:
    from ontograph.graph.ontology import ONTOLOGY_SCHEMA_HASH
    from ontograph.inference.contracts import ModelHealth, RankingMetadata
    from ontograph.retrieval.contracts import RANKING_POLICY_VERSION
    from ontograph.retrieval.features import FEATURE_SCHEMA_DIGEST

    return RankingMetadata(
        requested_mode=requested_mode,
        actual_ranker="light_c1",
        model_id=model_id,
        model_version=RANKING_POLICY_VERSION,
        health_status=ModelHealth.DEGRADED if degraded else ModelHealth.READY,
        degraded=degraded,
        fallback_reason=fallback_reason,
        protect_direct_anchors=True,
        anchor_retention_enforced=True,
        schema_digest=FEATURE_SCHEMA_DIGEST,
        ontology_schema_hash=ONTOLOGY_SCHEMA_HASH,
        dataset_digest=None,
        ranking_ms=0.0,
        weights_load_ms=0.0,
        artifact_size_bytes=0,
        selection_reason=selection_reason,
    )


def _has_extra_disambiguating_terms(query: str, anchor_texts: tuple[str, ...]) -> bool:
    """Return True if query has meaningful non-anchor context beyond lookup phrasing."""
    if not query.strip():
        return False
    anchor_lows = {a.strip().lower() for a in anchor_texts if a}
    extra: list[str] = []
    for raw_tok in re.findall(r"[^\s`'\"?!.,;:()\[\]{}]+", query):
        tl = raw_tok.strip().lower()
        if not tl or tl in _EXACT_LOOKUP_FILLER_WORDS or tl in anchor_lows:
            continue
        if any(tl in al or al in tl for al in anchor_lows if len(al) >= 3):
            continue
        if len(tl) >= 3 and not tl.isdigit():
            extra.append(tl)
    return len(extra) >= 2


def _build_exact_structural_locate_result(
    state: MCPAppState,
    decision: Any,
    exec_state: Any,
    *,
    req_mode: str,
    args: LocateBugArgs,
    session_scope: str,
    t0: float,
) -> tuple[Any | None, Any | None, list[str]]:
    """Resolve unambiguous exact path/line/symbol anchors without BM25, semantic, or GNN.

    Returns `(LocateResult | None, EscalationReason | None, extra_notes)`.
    """
    from ontograph.inference.contracts import LocateResult, RankedCandidate
    from ontograph.intelligence.contracts import EscalationReason, RetrievalStage
    from ontograph.intelligence.router import resolve_exact_structural_candidates

    t_ex = time.perf_counter()
    snap, status = state.open_snapshot(check_live=False, session_scope=session_scope)
    try:
        ex_res = resolve_exact_structural_candidates(
            snap, decision, authorizer=state.authorizer, check_live=False
        )
        ws_id = str(status["workspace_id"])
        snap_id = snap.snapshot_id
        gen = snap.generation
    finally:
        snap.close()

    exec_state.cached_exact = ex_res
    exec_state.mark_stage(
        RetrievalStage.EXACT_RESOLUTION, (time.perf_counter() - t_ex) * 1000.0
    )

    extra_notes = list(ex_res.notes)
    if ex_res.missing_on_disk_paths or ex_res.stale_paths:
        return None, EscalationReason.STALE_INDEX_OR_FILE, extra_notes
    if not ex_res.matches:
        return None, EscalationReason.MISSING_FILE_OR_SYMBOL, extra_notes

    # When an anchor is ambiguous and the caller supplied extra context/symptom words,
    # escalate rather than arbitrarily picking one definition (C.3 & C.8).
    if ex_res.ambiguous and _has_extra_disambiguating_terms(
        args.query, ex_res.ambiguous_anchors
    ):
        return None, EscalationReason.AMBIGUOUS_SYMBOL, extra_notes

    # Build LocateResult preserving ALL matched definitions (never picking arbitrarily).
    cands: list[RankedCandidate] = []
    seen_fids: set[int] = set()
    for m in ex_res.matches:
        if m.file_id in seen_fids:
            continue
        seen_fids.add(m.file_id)
        rk = len(cands) + 1
        cands.append(
            RankedCandidate(
                rank=rk,
                file_id=m.file_id,
                path=m.path,
                score=1.0,
                base_score=1.0,
                c1_rank=rk,
                is_direct_anchor=True,
                anchor_retained_in_pool=True,
                in_projected_graph=False,
                channels=("exact",),
                protection="direct_anchor",
                parse_status=m.parse_status,
                sha256=m.sha256,
            )
        )
        if len(cands) >= max(1, min(25, int(args.limit))):
            break

    frames_summary = [
        {"path": fp, "line": ln}
        for fp, ln in ex_res.line_focus.items()
        if ln and ln >= 1
    ]
    sel_reason = f"auto_selected_light_c1:{decision.reason_code}"
    rmeta = _make_deterministic_ranking_meta(
        requested_mode=req_mode,
        model_id="deterministic_exact",
        selection_reason=sel_reason,
    )
    state.record_active_ranker("light_c1")
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 4)
    loc = LocateResult(
        snapshot_id=snap_id,
        generation=gen,
        workspace_id=ws_id,
        retrieval_status="OK",
        evidence_strength="strong" if not ex_res.ambiguous else "moderate",
        regime="verified_path_or_trace",
        degraded_reasons=tuple(extra_notes),
        candidates=tuple(cands),
        ranking=rmeta,
        retrieval_ms=round((time.perf_counter() - t_ex) * 1000.0, 4),
        total_ms=elapsed_ms,
        projected_nodes=0,
        projected_edges=0,
        total_pool_size=len(cands),
        query_compacted=False,
        input_summary={
            "input_mode": "explicit_evidence",
            "status": "OK",
            "is_bug_diagnostic": False,
            "inline_log_utf8_bytes": 0,
            "log_file_bytes": 0,
            "extracted": {"frames": frames_summary},
        },
    )
    return loc, None, extra_notes


def _build_structural_context_locate_result(
    state: MCPAppState,
    decision: Any,
    exec_state: Any,
    *,
    req_mode: str,
    args: LocateBugArgs,
    safe_paths: list[str],
    principal: str | None,
    session_scope: str,
    deadline_mono: float,
    cancel_event: threading.Event | None,
    t0: float,
) -> Any:
    """Serve feature/architecture/refactor/dependency requests without invoking bug GNN (C.6)."""
    from ontograph.inference.contracts import LocateResult, RankedCandidate
    from ontograph.intelligence.contracts import RetrievalStage

    rem_ms = max(10.0, (deadline_mono - time.monotonic()) * 1000.0)
    d_inp = DiagnosticInput(
        query=args.query or "repository architecture overview",
        paths=tuple(safe_paths),
        symbols=tuple(args.symbols),
        routes=tuple(args.routes),
        include_tests=args.include_tests,
        include_docs=args.include_docs,
        limit=args.limit,
        deadline_ms=rem_ms,
    )
    t_sc = time.perf_counter()
    tc_res = state.intelligence.get_task_context(
        state.authorizer.root,
        d_inp.query,
        diagnostic_input=d_inp,
        intent_override=(
            decision.task_intent if decision.task_intent.value != "unknown" else None
        ),
        use_graph=decision.constraints.allow_graph,
        use_bug_ranker=False,
        include_excerpts=False,
        force=args.force,
        principal_id=principal,
        limit=args.limit,
        deadline_ms=rem_ms,
        cache_dir=state.cache_dir,
        check_live=False,
        cancel_event=cancel_event,
        allow_exact_shortcut=False,
    )
    sc_ms = (time.perf_counter() - t_sc) * 1000.0
    if tc_res.retrieval_mode == "structural_map":
        exec_state.mark_stage(RetrievalStage.STRUCTURAL_MAP, sc_ms)
    else:
        exec_state.mark_stage(RetrievalStage.LEXICAL_BM25, sc_ms)
        if decision.constraints.allow_graph:
            exec_state.mark_stage(RetrievalStage.DEPENDENCY_GRAPH, 0.0)

    meta_by_path: dict[str, tuple[int, str, str]] = {}
    if tc_res.items:
        snap_m, _st_m = state.open_snapshot(check_live=False, session_scope=session_scope)
        try:
            want_p = [it.path for it in tc_res.items if it.path]
            ph = ",".join("?" for _ in want_p)
            for r in snap_m.conn.execute(
                f"SELECT file_id, path, sha256, parse_status FROM files WHERE path IN ({ph})",
                want_p,
            ).fetchall():
                meta_by_path[str(r[1])] = (int(r[0]), str(r[2] or ""), str(r[3] or "OK"))
        finally:
            snap_m.close()

    cands: list[RankedCandidate] = []
    for it in tc_res.items:
        fid, fsha, fps = meta_by_path.get(it.path, (0, "", "OK"))
        is_anc = any(r.startswith(("user_explicit_", "exact_")) for r in it.reasons)
        cands.append(
            RankedCandidate(
                rank=it.rank,
                file_id=fid,
                path=it.path,
                score=float(it.score),
                base_score=float(it.score),
                c1_rank=it.rank,
                is_direct_anchor=is_anc,
                anchor_retained_in_pool=is_anc,
                in_projected_graph=bool(it.graph_evidence),
                channels=("structural",),
                protection="direct_anchor" if is_anc else "none",
                parse_status=fps,
                sha256=fsha,
            )
        )

    rmeta = _make_deterministic_ranking_meta(
        requested_mode=req_mode,
        model_id="deterministic_structural",
        selection_reason=f"auto_selected_light_c1:{decision.reason_code}",
    )
    state.record_active_ranker("light_c1")
    return LocateResult(
        snapshot_id=tc_res.snapshot_id,
        generation=tc_res.generation,
        workspace_id=tc_res.workspace_id,
        retrieval_status=tc_res.status,
        evidence_strength="strong" if cands else "none",
        regime="structural_context",
        degraded_reasons=tc_res.degraded_reasons,
        candidates=tuple(cands),
        ranking=rmeta,
        retrieval_ms=round(sc_ms, 4),
        total_ms=round((time.perf_counter() - t0) * 1000.0, 4),
        projected_nodes=0,
        projected_edges=0,
        total_pool_size=len(cands),
        query_compacted=False,
        input_summary={
            "input_mode": "natural_language",
            "status": "OK",
            "is_bug_diagnostic": False,
            "inline_log_utf8_bytes": 0,
            "log_file_bytes": 0,
            "extracted": {"frames": []},
        },
    )


def _build_passthrough_locate_result(
    state: MCPAppState,
    decision: Any,
    *,
    req_mode: str,
    ready_meta: dict[str, Any],
    t0: float,
) -> tuple[Any, list[str]]:
    """Fast zero-retrieval passthrough response for non-code or trivial requests (C.2)."""
    from ontograph.inference.contracts import LocateResult

    rmeta = _make_deterministic_ranking_meta(
        requested_mode=req_mode,
        model_id="native_passthrough",
        selection_reason=f"auto_selected_light_c1:{decision.reason_code}",
    )
    state.record_active_ranker("light_c1")
    note = decision.passthrough_message or "native_passthrough_no_retrieval_required"
    loc = LocateResult(
        snapshot_id=str(ready_meta.get("snapshot_id", "")),
        generation=int(ready_meta.get("generation", 0) or 0),
        workspace_id=str(ready_meta.get("workspace_id", state.workspace_id)),
        retrieval_status="NO_MATCH",
        evidence_strength="none",
        regime="native_passthrough",
        degraded_reasons=(note,),
        candidates=(),
        ranking=rmeta,
        retrieval_ms=0.0,
        total_ms=round((time.perf_counter() - t0) * 1000.0, 4),
        projected_nodes=0,
        projected_edges=0,
        total_pool_size=0,
        query_compacted=False,
        input_summary={
            "input_mode": "natural_language",
            "status": "OK",
            "is_bug_diagnostic": False,
            "inline_log_utf8_bytes": 0,
            "log_file_bytes": 0,
            "extracted": {"frames": []},
        },
    )
    return loc, [note]


def _is_config_manifest_path(path: str) -> bool:
    low = path.lower()
    base = Path(low).name
    return base in _WEAK_CONFIG_NAMES or low.endswith(_WEAK_CONFIG_SUFFIXES)


def format_call_tool_result(
    doc: dict[str, Any],
    raw: bytes,
    *,
    output_mode: OutputMode,
    protocol_version: str | None,
    is_error: bool = False,
    wire_format: WireFormat = "json",
    omit_tests: bool = False,
    edit_ready: bool | None = None,
    line_numbers: bool | None = None,
    max_bytes: int | None = None,
) -> CallToolResult:
    """Wrap packed `ontograph-pack-v1` output cleanly without duplicating payload bytes."""
    use_structured: bool
    if output_mode == "structured" and wire_format != "markdown":
        use_structured = True
    elif output_mode == "text" or wire_format == "markdown":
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
    rtype = str(doc.get("type") or "")
    default_er = rtype in ("bug_localization", "task_context", "symbol_lookup")
    eff_er = default_er if edit_ready is None else bool(edit_ready)
    eff_ln = default_er if line_numbers is None else bool(line_numbers)
    text_out = (
        render_pack_markdown(
            doc,
            omit_tests=omit_tests,
            edit_ready=eff_er,
            line_numbers=eff_ln,
            max_bytes=max_bytes,
        )
        if wire_format == "markdown"
        else raw.decode("utf-8")
    )
    return CallToolResult(
        content=[TextContent(type="text", text=text_out)],
        structured_content=None,
        is_error=is_error,
    )


def _attach_continuation(
    doc: dict[str, Any],
    raw: bytes,
    cont: list[str],
    pol: BudgetPolicy,
    *,
    cont_meta: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], bytes]:
    """Attach bounded opaque continuation handles (plus index-keyed labels) with exact `tok`."""
    if not cont:
        return doc, raw
    existing = list(doc.get("cont", [])) if isinstance(doc.get("cont"), list) else []
    merged: list[str] = []
    for tok in [*existing, *cont]:
        if tok not in merged:
            merged.append(tok)
    meta_by_h: dict[str, dict[str, Any]] = {}
    if isinstance(doc.get("cont_meta"), list):
        for cm in doc["cont_meta"]:
            if not isinstance(cm, dict):
                continue
            if cm.get("h"):
                meta_by_h[str(cm["h"])] = {k: v for k, v in cm.items() if k != "h"}
            elif isinstance(cm.get("i"), int) and 0 <= cm["i"] < len(existing):
                meta_by_h[existing[cm["i"]]] = {k: v for k, v in cm.items() if k != "i"}
    if cont_meta:
        for cm in cont_meta:
            if isinstance(cm, dict) and cm.get("h"):
                meta_by_h[str(cm["h"])] = {k: v for k, v in cm.items() if k != "h"}
    for n in range(min(8, len(merged)), 0, -1):
        cand = dict(doc)
        chosen_h = merged[:n]
        cand["cont"] = chosen_h
        if meta_by_h:
            ordered_meta = [
                {"i": idx, **meta_by_h[h]}
                for idx, h in enumerate(chosen_h)
                if h in meta_by_h
            ]
            if ordered_meta:
                cand["cont_meta"] = ordered_meta
                new_doc, new_raw, _est, fits = finalize_with_accounting(cand, pol)
                if fits:
                    return new_doc, new_raw
                cand = dict(doc)
                cand["cont"] = chosen_h
        new_doc, new_raw, _est, fits = finalize_with_accounting(cand, pol)
        if fits:
            return new_doc, new_raw
    return doc, raw


def _append_v3_gnn_audit_record(
    cache_dir: Path,
    record: dict[str, Any],
    *,
    max_file_bytes: int = 2 * 1024 * 1024,
) -> None:
    """Persist one compact redacted GNN/retrieval audit line under the local workspace cache."""
    try:
        audit_path = cache_dir / "v3_diagnostics.jsonl"
        cache_dir.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=True, separators=(",", ":")) + "\n"
        if audit_path.is_file() and audit_path.stat().st_size >= max_file_bytes:
            # Keep bounded recent tail cleanly without unbounded disk growth.
            tail_lines = audit_path.read_text(encoding="utf-8", errors="ignore").splitlines()[-400:]
            audit_path.write_text("\n".join(tail_lines) + "\n", encoding="utf-8")
        with audit_path.open("a", encoding="utf-8") as fh:
            fh.write(line)
        with contextlib.suppress(OSError):
            os.chmod(audit_path, 0o600)
    except Exception:
        pass


def _mint_v3_expansion_handles(
    state: MCPAppState,
    *,
    workspace_id: str,
    generation: int,
    snapshot_id: str,
    principal_id: str | None,
    candidates: tuple[Any, ...],
    markdown: str,
) -> tuple[str, list[str]]:
    """Mint opaque scoped `exp_...` handles for V3 candidates and inject into rendered Markdown."""
    if not candidates:
        return markdown, []
    entries: list[tuple[str, str, str, dict[str, Any] | None]] = []
    valid_cands: list[Any] = []
    for ec in candidates:
        if not ec.file_path or is_secret_relative_path(ec.file_path):
            continue
        entries.append(
            (
                "source_excerpt",
                ec.file_path,
                f"{ec.file_path}:L{ec.line_start}-L{ec.line_end} ({ec.symbol_qualname})",
                {
                    "line_start": int(ec.line_start),
                    "line_end": int(ec.line_end),
                    "symbol": str(ec.symbol_qualname),
                },
            )
        )
        valid_cands.append(ec)
    if not entries:
        return markdown, []
    fam_id = state.expansions.new_family_id()
    minted = state.register_handles(
        workspace_id=workspace_id,
        generation=generation,
        snapshot_id=snapshot_id,
        principal_id=principal_id,
        entries=entries,
        family_id=fam_id,
    )
    updated_md = markdown
    for idx_c, (ec, h_tok) in enumerate(zip(valid_cands, minted, strict=False), start=1):
        placeholder = f"[{ec.handle or f'c{idx_c}'}]"
        if placeholder in updated_md:
            updated_md = updated_md.replace(placeholder, f"[{h_tok}]", 1)
    return updated_md, minted


_DIRECT_RANGE_REF_RE = re.compile(
    r"^([^:\n]+?)(?::L?(\d+)(?:-L?(\d+))?)?$"
)


def _expand_direct_workspace_range(
    state: MCPAppState,
    snap: Any,
    *,
    raw_ref: str,
    workspace_id: str,
    explicit_start: int | None,
    explicit_end: int | None,
    max_bytes: int,
    t0: float,
) -> Any | None:
    """Safely expand an authorized workspace-relative `path[:Lstart-Lend]` range reference."""
    from ontograph.inputs.security import redact_production_text
    from ontograph.intelligence.contracts import ExpandedContextResult
    from ontograph.intelligence.session_ledger import verify_file_freshness

    s_ref = raw_ref.strip()
    if not s_ref or s_ref.startswith("exp_"):
        return None
    m = _DIRECT_RANGE_REF_RE.match(s_ref)
    if m is None:
        return None
    raw_path = m.group(1).strip()
    if not raw_path:
        return None
    # Reject anything that clearly looks like a malformed handle rather than a path
    if "/" not in raw_path and "." not in raw_path:
        return None
    # Strictly enforce workspace jail, symlink confinement, traversal & secret-path blocking!
    norm_path = state.authorizer.validate_relative_path(raw_path, allow_missing=False)
    row = snap.conn.execute(
        "SELECT path, language, parse_status, sha256 FROM files WHERE path = ?",
        (norm_path,),
    ).fetchone()
    if row is None:
        return ExpandedContextResult(
            status="INVALID_HANDLE",
            handle_token=raw_ref,
            workspace_id=workspace_id,
            generation=snap.generation,
            snapshot_id=snap.snapshot_id,
            target_kind="source_excerpt",
            target_key=norm_path,
            payload={},
            redacted=False,
            reason="file_not_in_snapshot",
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )
    file_sha = str(row["sha256"] or "")
    if file_sha:
        ok_live, live_sha, _ = verify_file_freshness(snap.workspace_root, norm_path)
        if not ok_live or live_sha != file_sha:
            return ExpandedContextResult(
                status="STALE_HANDLE",
                handle_token=raw_ref,
                workspace_id=workspace_id,
                generation=snap.generation,
                snapshot_id=snap.snapshot_id,
                target_kind="source_excerpt",
                target_key=norm_path,
                payload={},
                redacted=False,
                reason="source_changed_on_disk_since_indexed_snapshot",
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
    parsed_ls = int(m.group(2)) if m.group(2) else None
    parsed_le = int(m.group(3)) if m.group(3) else None
    ls = max(1, int(explicit_start or parsed_ls or 1))
    req_le = int(explicit_end or parsed_le or (ls + 79))
    le = max(ls, min(ls + 139, req_le))
    sl = snap.read_source(norm_path, line_start=ls, line_end=le)
    raw_txt = (sl.text or "").replace("\r\n", "\n").replace("\r", "\n")
    red_txt, red_cnt, _ = redact_production_text(raw_txt)
    eff_cap = max(400, int(max_bytes) - 240)
    lines = red_txt.splitlines()
    kept_lns: list[str] = []
    used_b = 0
    for ln in lines:
        lb = len(ln.encode("utf-8", errors="ignore")) + 1
        if used_b + lb > eff_cap and kept_lns:
            break
        kept_lns.append(ln)
        used_b += lb
    final_txt = "\n".join(kept_lns)
    eff_end = ls + max(0, len(kept_lns) - 1) if kept_lns else ls
    return ExpandedContextResult(
        status="OK",
        handle_token=raw_ref,
        workspace_id=workspace_id,
        generation=snap.generation,
        snapshot_id=snap.snapshot_id,
        target_kind="source_excerpt",
        target_key=norm_path,
        payload={
            "path": norm_path,
            "line_start": ls,
            "line_end": eff_end,
            "sha256": file_sha,
            "text": final_txt,
            "language": str(row["language"] or ""),
            "eof": bool(eff_end >= sl.line_end and len(kept_lns) == len(lines)),
        },
        redacted=red_cnt > 0,
        reason="direct_authorized_range",
        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
    )


def _authorize_caller(state: MCPAppState, workspace_id: str) -> str | None:
    return resolve_principal_and_authorize_workspace(
        workspace_id=workspace_id,
        workspace_root=state.authorizer.root,
        workspace_claim=state.config.workspace_claim,
    )


def _is_workspace_root_alias(raw_path: str) -> bool:
    s = raw_path.strip()
    return s in ("", ".", "./", ".\\")


def _filter_paths(state: MCPAppState, paths: list[str]) -> list[str]:
    """Validate caller-supplied scope paths, normalizing harmless workspace-root aliases."""
    out: list[str] = []
    for raw in paths:
        s = raw.strip()
        if _is_workspace_root_alias(s):
            # "." / "./" means whole workspace (no subdirectory restriction).
            continue
        # Strip harmless leading "./" or trailing "/" while rejecting traversal/absolute/secrets.
        norm_in = s
        while norm_in.startswith("./"):
            norm_in = norm_in[2:]
        if norm_in != "/" and norm_in.endswith("/"):
            norm_in = norm_in.rstrip("/")
        if _is_workspace_root_alias(norm_in):
            continue
        out.append(state.authorizer.validate_relative_path(norm_in, allow_missing=True))
    return out


def _effective_session_scope(
    state: MCPAppState, session_scope: str, workspace_id: str, principal_id: str | None
) -> str:
    """Bind verified MCP conversation scope to the current ledger visibility epoch (P.3.1)."""
    from ontograph.context_packing.p3_policy import active_p3_policy
    from ontograph.mcp.server import is_verified_conversation_scope

    if not workspace_id or not session_scope:
        return ""
    if active_p3_policy().session_isolation and not is_verified_conversation_scope(session_scope):
        return ""
    try:
        from ontograph.intelligence.session_ledger import resolve_session_identity

        ident = resolve_session_identity(
            workspace_id=workspace_id,
            host_app="mcp",
            host_session_id=session_scope,
            principal_id=principal_id,
            trusted_source=True,
        )
        ep = state.session_ledger.get_epoch(ident)
        return f"{session_scope}:e{ep}"
    except Exception:
        return session_scope


def handle_get_codebase_context(
    state: MCPAppState,
    args: CodebaseContextArgs,
    *,
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
    session_scope: str = "",
    force: bool = False,
) -> CallToolResult:
    t0 = time.perf_counter()
    pol = state.budget_policy(args.budget)
    mode = output_mode or state.config.output_mode
    try:
        ctx = state.get_codebase_context_cached(check_live=args.check_live)
        principal = _authorize_caller(state, ctx.workspace_id)
        eff_cc_scope = _effective_session_scope(
            state, session_scope, ctx.workspace_id, principal
        )
        if eff_cc_scope and not force and not args.check_live:
            try:
                from ontograph.intelligence.session_ledger import (
                    current_git_head,
                    resolve_session_identity,
                )

                s_ident = resolve_session_identity(
                    workspace_id=ctx.workspace_id,
                    host_app="mcp",
                    host_session_id=session_scope,
                    principal_id=principal,
                    trusted_source=True,
                )
                g_head = current_git_head(state.authorizer.root)
                if state.session_ledger.is_summary_fresh_in_session(
                    s_ident,
                    kind="architecture",
                    snapshot_gen=ctx.generation,
                    git_head=g_head,
                    min_bytes=120,
                ):
                    short_doc: dict[str, Any] = {
                        "v": "ontograph-pack-v1",
                        "type": "codebase_context",
                        "st": "OK",
                        "ws": ctx.workspace_id,
                        "snap": ctx.snapshot_id,
                        "gen": ctx.generation,
                        "already_sent": True,
                        "hint": (
                            "Architecture summary unchanged in this session "
                            "(pass force=true to resend)."
                        ),
                    }
                    short_doc, short_raw, _, _ = finalize_with_accounting(short_doc, pol)
                    state.session_ledger.record_metrics(
                        s_ident,
                        serialized_bytes=len(short_raw),
                        repeated_requests=1,
                        dedup_events=1,
                    )
                    return format_call_tool_result(
                        short_doc,
                        short_raw,
                        output_mode=mode,
                        protocol_version=protocol_version,
                        wire_format=state.config.wire_format,
                    )
            except Exception:
                pass
        entries: list[tuple[str, str, str, dict[str, Any] | None]] = [
            ("file_detail", str(ep["path"]), f"entry:{ep['path']}", None)
            for ep in ctx.entry_points[:4]
            if ep.get("path") and not is_secret_relative_path(str(ep["path"]))
        ]
        fam_id = state.expansions.new_family_id()
        cont = state.register_handles(
            workspace_id=ctx.workspace_id,
            generation=ctx.generation,
            snapshot_id=ctx.snapshot_id,
            principal_id=principal,
            entries=entries,
            family_id=fam_id,
        )
        doc, raw, _ = pack_codebase_context(ctx, pol)
        doc, raw = _attach_continuation(doc, raw, cont, pol)
        res_cc = format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            wire_format=state.config.wire_format,
        )
        cc_final_txt = (
            str(getattr(res_cc.content[0], "text", ""))
            if (res_cc.content and state.config.wire_format == "markdown")
            else None
        )
        record_packed_delivery(
            state.expansions,
            doc,
            raw,
            workspace_id=ctx.workspace_id,
            snapshot_id=ctx.snapshot_id,
            principal_id=principal,
            family_id=fam_id,
            session_scope=eff_cc_scope,
            ledger_session_scope=session_scope if eff_cc_scope else "",
            session_ledger=state.session_ledger,
            workspace_root=state.authorizer.root,
            snapshot_gen=ctx.generation,
            final_rendered_text=cc_final_txt,
        )
        cc_wire_bytes = (
            len(str(getattr(res_cc.content[0], "text", "")).encode("utf-8", "replace"))
            if res_cc.content
            else len(raw)
        )
        if eff_cc_scope:
            try:
                from ontograph.intelligence.session_ledger import (
                    current_git_head,
                    resolve_session_identity,
                )

                s_ident = resolve_session_identity(
                    workspace_id=ctx.workspace_id,
                    host_app="mcp",
                    host_session_id=session_scope,
                    principal_id=principal,
                    trusted_source=True,
                )
                state.session_ledger.record_summary_delivery(
                    s_ident,
                    kind="architecture",
                    snapshot_gen=ctx.generation,
                    git_head=current_git_head(state.authorizer.root),
                    bytes_count=cc_wire_bytes,
                )
            except Exception:
                pass
        log_event(
            state.logger,
            logging.INFO,
            "tool.get_codebase_context",
            status=doc.get("st"),
            bytes=len(raw),
            ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
        return res_cc
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            is_error=True,
            wire_format=state.config.wire_format,
        )


def handle_get_task_context(
    state: MCPAppState,
    args: TaskContextArgs,
    *,
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
    session_scope: str = "",
) -> CallToolResult:
    from ontograph.intelligence.contracts import RouteRequest

    t0 = time.perf_counter()
    eff_cancel = _effective_cancel_event()
    eff_dl_mono, rem_ms = _effective_request_deadline(state)
    ctrl = state.adaptive_controller
    decision = ctrl.decide(
        RouteRequest(
            query=args.query,
            tool_name="get_task_context",
            explicit_paths=tuple(args.paths),
            explicit_symbols=tuple(args.symbols),
            explicit_routes=tuple(args.routes),
            intent_override=args.intent,
            budget_override=args.budget,
            default_budget=state.config.default_budget,
            deadline_ms=max(1.0, rem_ms),
            deadline_monotonic=eff_dl_mono,
            use_graph=args.use_graph,
        )
    )
    pol = ctrl.select_budget(
        decision,
        explicit_budget=args.budget,
        configured_default=state.config.default_budget,
    )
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
            deadline_ms=max(1.0, rem_ms),
        )
        eff_tc_scope_pre = _effective_session_scope(
            state, session_scope, state.workspace_id, principal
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
            session_scope=eff_tc_scope_pre,
            limit=args.limit,
            deadline_ms=max(1.0, rem_ms),
            cache_dir=state.cache_dir,
            check_live=args.check_live,
            cancel_event=eff_cancel,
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
        fam_id = state.expansions.new_family_id()
        cont = (
            state.register_handles(
                workspace_id=res.workspace_id,
                generation=res.generation,
                snapshot_id=res.snapshot_id,
                principal_id=principal,
                entries=entries,
                family_id=fam_id,
            )
            if res.snapshot_id
            else []
        )
        for item in res.items:
            if item.source_excerpt:
                require_visible_source(state.authorizer.root, item.path)
        doc, raw, _ = pack_task_context(res, pol)
        doc, raw = _attach_continuation(doc, raw, cont, pol)
        eff_tc_scope = _effective_session_scope(
            state, session_scope, res.workspace_id, principal
        )
        res_tc = format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            wire_format=state.config.wire_format,
            max_bytes=pol.max_bytes,
        )
        tc_final_txt = (
            str(getattr(res_tc.content[0], "text", ""))
            if (res_tc.content and state.config.wire_format == "markdown")
            else None
        )
        record_packed_delivery(
            state.expansions,
            doc,
            raw,
            workspace_id=res.workspace_id,
            snapshot_id=res.snapshot_id,
            principal_id=principal,
            family_id=fam_id,
            mirror_default_scope=False,
            path_sha={it.path: it.excerpt_sha256 for it in res.items if it.excerpt_sha256},
            eof_paths={it.path for it in res.items if it.excerpt_eof},
            session_scope=eff_tc_scope,
            ledger_session_scope=session_scope if eff_tc_scope else "",
            session_ledger=state.session_ledger,
            workspace_root=state.authorizer.root,
            snapshot_gen=res.generation,
            final_rendered_text=tc_final_txt,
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
        deliv_tc = (
            len(str(getattr(res_tc.content[0], "text", "")).encode("utf-8", "replace"))
            if res_tc.content
            else len(raw)
        )
        state.roi.record(bytes_delivered=deliv_tc, original_output_bytes=deliv_tc)
        return res_tc
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            is_error=True,
            wire_format=state.config.wire_format,
        )


def _read_best_excerpt_for_file(
    snap: Any,
    rel_path: str,
    *,
    frame_line: int | None,
    query_terms: set[str],
    excerpt_cap: int,
) -> tuple[int, int, str, bool, bool, bool] | None:
    from ontograph.context_packing.selection import select_spans

    if not rel_path or is_secret_relative_path(rel_path):
        return None
    choices = select_spans(snap, [rel_path], query_terms, {rel_path: frame_line or 0})
    return choices[0].render(excerpt_cap) if choices else None


def _build_bug_evidence_bundle(
    state: MCPAppState,
    loc: Any,
    pol: BudgetPolicy,
    query_text: str,
    deadline: float | None = None,
    scopes: dict[str, tuple[int, int]] | None = None,
    symbols: tuple[str, ...] = (),
    outline_out: list[tuple[str, str, int, int]] | None = None,
    graph_mode: GraphEvidenceMode = "typed_bfs",
    include_tests: bool = False,
    include_docs: bool = False,
    explicit_paths: tuple[str, ...] = (),
    session_scope: str = "",
    principal_id: str | None = None,
    force: bool = False,
    impact_callers_out: list[tuple[str, str, int]] | None = None,
    already_in_ctx_out: list[str] | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[
    dict[str, list[EvidenceSpan]],
    list[tuple[str, str, str, str, str, str]],
    list[tuple[str, str]],
    list[str],
    set[str],
]:
    from ontograph.graph.ontology import NodeKind
    from ontograph.retrieval.lexical import tokenize_query_terms

    extra_spans: dict[str, list[EvidenceSpan]] = {}
    ctx_edges: list[tuple[str, str, str, str, str, str]] = []
    rel_tests: list[tuple[str, str]] = []
    notes: list[str] = []
    eof_paths: set[str] = set()
    if not loc.candidates or not loc.snapshot_id:
        return extra_spans, ctx_edges, rel_tests, notes, eof_paths
    if cancel_event is not None and cancel_event.is_set():
        return extra_spans, ctx_edges, rel_tests, notes, eof_paths

    q_terms = {t.lower() for t in tokenize_query_terms(query_text)}
    ext = loc.input_summary.get("extracted", {}) if isinstance(loc.input_summary, dict) else {}
    frame_by_path: dict[str, int] = {}
    for fr in ext.get("frames", ()):
        fp = str(fr.get("path", ""))
        if fp and fr.get("line") and fp not in frame_by_path:
            frame_by_path[fp] = int(fr["line"])

    pool_paths = {c.path for c in loc.candidates if c.path and not is_secret_relative_path(c.path)}
    want_bundle = pol.max_tokens >= 1200
    md_deep = pol.max_bytes >= 10500
    excerpt_cap = min(6800 if md_deep else 6000, max(256, pol.max_bytes - 1250))

    snap_ex, _st_ex = state.open_snapshot(check_live=False)
    try:
        from ontograph.context_packing.p3_policy import active_p3_policy
        from ontograph.context_packing.planner import (
            OutlineEntry,
            PlanCandidate,
            build_conditional_outline,
            plan_evidence_bundle,
            structural_subtree_key,
        )
        from ontograph.context_packing.selection import (
            _fast_doc_tokens,
            build_file_skeleton,
            query_identifiers,
            select_spans,
        )
        from ontograph.retrieval.lexical import (
            derive_recovery_prefixes,
            is_example_or_tutorial_path,
            is_test_path,
        )
        from ontograph.retrieval.source_classifier import (
            SourceCategory,
            classify_source_path,
            query_wants_category,
        )

        p3 = active_p3_policy()
        if snap_ex.snapshot_id != loc.snapshot_id:
            raise SnapshotNotFoundError("Index changed during selection. Retry once.")
        wants_ex = bool(
            q_terms
            & {"docs_src", "example", "examples", "sample", "samples", "tutorial", "tutorials"}
        ) or any(is_example_or_tutorial_path(ep) for ep in explicit_paths)
        wants_tests = query_wants_category(q_terms, explicit_paths, SourceCategory.TEST)
        wants_gen = query_wants_category(q_terms, explicit_paths, SourceCategory.GENERATED)
        wants_fix = query_wants_category(q_terms, explicit_paths, SourceCategory.FIXTURE_MOCK)
        rank_pool_cap = 10 if p3.causal_evidence else 5
        raw_paths = [
            state.authorizer.validate_relative_path(c.path)
            for c in loc.candidates
            if c.path in pool_paths
            and (c.rank <= rank_pool_cap or c.is_direct_anchor or c.path in frame_by_path)
            and (
                include_tests
                or c.is_direct_anchor
                or c.path in frame_by_path
                or not is_test_path(c.path)
            )
        ]
        anc_set = {c.path for c in loc.candidates if c.is_direct_anchor}
        if not include_docs and not wants_ex:
            non_ex = [
                p
                for p in raw_paths
                if p in anc_set or p in frame_by_path or not is_example_or_tutorial_path(p)
            ]
            paths = non_ex if non_ex else raw_paths
        else:
            paths = raw_paths
        if p3.source_classification and paths:
            prod_paths: list[str] = []
            sec_paths: list[str] = []
            for p in paths:
                if p in anc_set or p in frame_by_path:
                    prod_paths.append(p)
                    continue
                cat_p = classify_source_path(p)
                if cat_p in (
                    SourceCategory.PRODUCTION,
                    SourceCategory.CONFIG_MIGRATION,
                    SourceCategory.TYPE_DECLARATION,
                ):
                    prod_paths.append(p)
                elif cat_p == SourceCategory.TEST and (wants_tests or include_tests):
                    if wants_tests:
                        prod_paths.append(p)
                    else:
                        sec_paths.append(p)
                elif (cat_p == SourceCategory.GENERATED and wants_gen) or (
                    cat_p == SourceCategory.FIXTURE_MOCK and wants_fix
                ):
                    prod_paths.append(p)
                else:
                    sec_paths.append(p)
            # Keep production implementations ahead of unanchored tests/generated/fixtures
            # while never discarding all candidates if only secondary files matched.
            if prod_paths:
                paths = [*prod_paths, *sec_paths[:2]] if include_tests else prod_paths
            else:
                paths = sec_paths
        for path in paths:
            require_visible_source(state.authorizer.root, path)
        has_recovery = any("recovery" in c.channels for c in loc.candidates[:5])
        rec_prefixes = (
            derive_recovery_prefixes(tuple(sorted(q_terms))) if has_recovery else ()
        )
        fb_paths = {
            c.path
            for c in loc.candidates[:2]
            if c.path in pool_paths and (c.rank == 1 or "recovery" in c.channels)
        }
        compound_ids = {
            tok.lower()
            for tok in tokenize_query_terms(query_text)
            if len(tok) >= 6 and ("_" in tok or any(ch.isupper() for ch in tok[1:]))
        }
        by_file: dict[str, list[Any]] = {}
        choices = select_spans(
            snap_ex,
            paths,
            q_terms,
            frame_by_path,
            identifiers=query_identifiers(query_text) | set(symbols),
            compound_identifiers=compound_ids,
            ranks={c.path: c.rank for c in loc.candidates},
            deadline=deadline,
            fallback_paths=fb_paths,
            recovery_prefixes=rec_prefixes,
            by_file_out=by_file,
        )
        cand_rank_map = {c.path: c.rank for c in loc.candidates}
        rank1_path = paths[0] if paths else ""
        if rank1_path and len(choices) >= 2:
            r1_idx = next((i for i, ch in enumerate(choices) if ch.path == rank1_path), None)
            if (
                r1_idx is not None
                and r1_idx > 0
                and not choices[0].anchored
                and cand_rank_map.get(choices[0].path, 99) >= 3
                and not choices[r1_idx].trivial_stub
                and not choices[r1_idx].wide_container
                and not choices[r1_idx].passive_type
                and choices[r1_idx].kind != "fallback"
            ):
                choices.insert(0, choices.pop(r1_idx))
        seed_path_lim = 4 if p3.causal_evidence else 2
        top_paths = [choice.path for choice in choices[:seed_path_lim]]
        if want_bundle and snap_ex.graph is not None and top_paths and graph_mode != "none":
            seed_paths = top_paths
            selected_names: list[str] = []
            for sp in seed_paths:
                for sel_obj in by_file.get(sp, ())[:3]:
                    if sel_obj.name and sel_obj.name not in selected_names:
                        selected_names.append(sel_obj.name)
            for c in choices[:seed_path_lim]:
                if c.name and c.name not in selected_names:
                    selected_names.append(c.name)
            path_order = {sp: idx for idx, sp in enumerate(seed_paths)}
            if selected_names:
                sph = ",".join("?" for _ in seed_paths)
                nph_s = ",".join("?" for _ in selected_names)
                node_rows = snap_ex.conn.execute(
                    f"SELECT n.node_id, f.path, n.line_start FROM files f "
                    f"JOIN nodes n ON n.file_id = f.file_id "
                    f"WHERE f.path IN ({sph}) "
                    f"AND (+n.kind=? OR (+n.kind=? AND n.qualname IN ({nph_s}))) "
                    f"ORDER BY f.path ASC, n.line_start ASC LIMIT 36",
                    [*seed_paths, int(NodeKind.FILE), int(NodeKind.SYMBOL), *selected_names],
                ).fetchall()
            else:
                sph = ",".join("?" for _ in seed_paths)
                node_rows = snap_ex.conn.execute(
                    f"SELECT n.node_id, f.path, n.line_start FROM files f "
                    f"JOIN nodes n ON n.file_id = f.file_id "
                    f"WHERE f.path IN ({sph}) AND +n.kind=? "
                    f"ORDER BY f.path ASC, n.line_start ASC LIMIT 36",
                    [*seed_paths, int(NodeKind.FILE)],
                ).fetchall()
            node_rows_sorted = sorted(
                node_rows,
                key=lambda nr: (path_order.get(str(nr[1]), 99), int(nr[2] or 0), int(nr[0])),
            )
            seed_nids = [int(nr[0]) for nr in node_rows_sorted]
            gev = collect_graph_evidence(
                snap_ex,
                seed_node_ids=seed_nids,
                query_terms=q_terms,
                pool_paths=set(paths[: (10 if p3.causal_evidence else 5)]),
                mode=graph_mode,
                include_tests=include_tests,
                deadline=deadline,
            )
            ctx_edges.extend(gev.edges)
            rel_tests.extend(gev.related_tests)
            if impact_callers_out is not None and gev.direct_callers:
                impact_callers_out.extend(gev.direct_callers)

        cand_sha_map = {c.path: c.sha256 for c in loc.candidates}
        connected_paths: set[str] = set()
        conn_seed_set = set(top_paths[: (3 if p3.causal_evidence else 1)])
        for _sq, sp, rname, _dq, dp, _ev in ctx_edges:
            if rname in (
                "CALLS",
                "REV_CALLS",
                "HTTP_LINK",
                "REV_HTTP_LINK",
                "UI_LINK",
                "REV_UI_LINK",
                "INHERITS",
                "ACCESSES_DATA",
                "SHARED_LITERAL",
            ):
                if sp in conn_seed_set:
                    connected_paths.add(dp)
                if dp in conn_seed_set:
                    connected_paths.add(sp)

        plan_candidates: list[PlanCandidate] = []
        unseen_outline_pool: list[OutlineEntry] = []
        primary_choice = choices[0] if choices else None

        deep_budget = pol.max_bytes >= 8000
        md_bal = state.config.wire_format == "markdown" and pol.max_bytes >= 3600
        short_lines_prim = 240 if md_deep else (220 if deep_budget else (130 if md_bal else 25))
        short_bytes_prim = (
            6800 if md_deep else (6000 if deep_budget else (2600 if md_bal else 900))
        )
        short_lines_sec = 210 if md_deep else (190 if deep_budget else (50 if md_bal else 25))
        short_bytes_sec = (
            6000 if md_deep else (5000 if deep_budget else (1200 if md_bal else 900))
        )

        from ontograph.context_packing.excerpts import compact_verbose_docstrings

        eff_scope_pre = (
            _effective_session_scope(state, session_scope, loc.workspace_id, principal_id)
            if (session_scope and not force and loc.snapshot_id)
            else ""
        )
        prim_subtree = (
            structural_subtree_key(primary_choice.path) if primary_choice is not None else ""
        )
        choice_scan_lim = (8 if md_deep else 6) if p3.causal_evidence else (5 if md_deep else 4)
        for idx_c, choice in enumerate(choices[:choice_scan_lim]):
            if cancel_event is not None and cancel_event.is_set():
                break
            if deadline is not None and time.perf_counter() >= deadline and idx_c > 0:
                break
            is_prim = idx_c == 0
            if not is_prim and not want_bundle:
                continue
            ch_subtree = structural_subtree_key(choice.path)
            ch_cat = classify_source_path(choice.path).value
            ch_novel_sub = bool(
                p3.causal_evidence
                and ch_subtree
                and ch_subtree != prim_subtree
                and ch_cat == SourceCategory.PRODUCTION.value
            )
            ch_short_pre = (choice.name.rsplit(".", 1)[-1] if choice.name else "").lower()
            ch_is_exact_id = bool(ch_short_pre and ch_short_pre in compound_ids)
            if (
                not is_prim
                and not choice.anchored
                and choice.path not in connected_paths
                and loc.evidence_strength == "weak"
                and _is_config_manifest_path(choice.path)
            ):
                continue
            if (
                not is_prim
                and not choice.anchored
                and choice.path not in connected_paths
                and not ch_novel_sub
                and not ch_is_exact_id
                and cand_rank_map.get(choice.path, 99) > (4 if p3.causal_evidence else 2)
                and idx_c >= (3 if p3.causal_evidence else 2)
                and choice.score
                < (
                    primary_choice.score * (0.30 if p3.causal_evidence else 0.45)
                    if primary_choice
                    else 0.0
                )
            ):
                continue
            if scopes is not None and choice.path not in scopes:
                scopes[choice.path] = (choice.start, choice.end)
            item_cap = (
                excerpt_cap
                if is_prim
                else min(excerpt_cap, 6000 if md_deep else (4200 if deep_budget else 2200))
            )
            # If the exact symbol range of this choice is already delivered in this verified
            # conversation, avoid auto-expanding the whole file around it so dedup applies cleanly
            # while undelivered sibling functions remain eligible.
            sym_already_deliv_pre = bool(
                eff_scope_pre
                and choice.name
                and state.expansions.is_symbol_delivered(
                    workspace_id=loc.workspace_id,
                    snapshot_id=loc.snapshot_id,
                    path=choice.path,
                    qualname=choice.name,
                    content_sha256=cand_sha_map.get(choice.path, ""),
                    line_start=choice.start,
                    line_end=choice.end,
                    principal_id=principal_id,
                    session_scope=eff_scope_pre,
                )
                is not None
            )
            exp_lines = (
                0
                if sym_already_deliv_pre
                else (short_lines_prim if is_prim else short_lines_sec)
            )
            exp_bytes = (
                0
                if sym_already_deliv_pre
                else (short_bytes_prim if is_prim else short_bytes_sec)
            )
            folded_o = False
            if want_bundle:
                ls_o, le_o, text_o, red_o, comp_o, whole_o, folded_o = (
                    choice.render_with_folding(
                        item_cap,
                        query_terms=q_terms,
                        expand_short_lines=exp_lines,
                        expand_short_bytes=exp_bytes,
                    )
                )
                ex_item = (ls_o, le_o, text_o, red_o, comp_o, whole_o)
            else:
                ex_item = choice.render(
                    item_cap,
                    expand_short_lines=25,
                    expand_short_bytes=900,
                )
            prim_multifile_cap = 3200 if deep_budget else (1850 if p3.causal_evidence else 2100)
            if (
                is_prim
                and want_bundle
                and (p3.causal_evidence or not folded_o)
                and not ex_item[5]
                and len(choices) >= 2
                and ex_item[2]
                and not ex_item[4]
                and len(ex_item[2].encode("utf-8", "replace")) > prim_multifile_cap
            ):
                ls_o, le_o, text_o, red_o, comp_o, whole_o, folded_o = (
                    choice.render_with_folding(
                        min(item_cap, prim_multifile_cap),
                        query_terms=q_terms,
                        expand_short_lines=exp_lines,
                        expand_short_bytes=exp_bytes,
                    )
                )
                ex_item = (ls_o, le_o, text_o, red_o, comp_o, whole_o)
            if ex_item[2]:
                ls_o, le_o, text_o, red_o, comp_o, whole_o = ex_item
                did_comp_o = False
                if md_deep and not folded_o and (
                    not is_prim or len(text_o.encode("utf-8", "replace")) > 4_200
                ):
                    compacted_o = compact_verbose_docstrings(
                        text_o,
                        ls_o,
                        hash_comments=choice.path.endswith((".py", ".rb", ".sh")),
                    )
                    if compacted_o != text_o:
                        text_o = compacted_o
                        did_comp_o = True
                        comp_o = False
                        whole_o = False
                inc_o = (
                    (not comp_o)
                    and (not folded_o)
                    and (not did_comp_o)
                    and (ls_o == le_o)
                    and (
                        choice.end > choice.start
                        or len(choice.lines[ls_o - 1].encode()) > item_cap
                    )
                )
                c_terms = _fast_doc_tokens(f"{choice.path} {choice.name} {text_o}") & q_terms
                sp_obj = EvidenceSpan(
                    path=choice.path,
                    snapshot_id=loc.snapshot_id,
                    content_sha256=cand_sha_map.get(choice.path, ""),
                    qualname=choice.name,
                    kind=choice.kind,
                    line_start=ls_o,
                    line_end=le_o,
                    focus_line=choice.focus,
                    provenance="anchor" if choice.anchored else "lexical",
                    text=text_o,
                    complete=comp_o and not inc_o and not folded_o,
                    partial=(not comp_o) or inc_o or folded_o,
                    redacted=red_o,
                    whole_file=whole_o,
                    incomplete_line=inc_o,
                    folded=folded_o,
                )
                ch_short_low = (choice.name.rsplit(".", 1)[-1] if choice.name else "").lower()
                plan_candidates.append(
                    PlanCandidate(
                        key=f"{choice.path}:{choice.name or ls_o}:{ls_o}",
                        path=choice.path,
                        span=sp_obj,
                        concepts=frozenset(c_terms),
                        file_rank=cand_rank_map.get(choice.path, idx_c + 1),
                        connected=is_prim or choice.path in connected_paths or choice.anchored,
                        is_primary=is_prim,
                        base_score=choice.score,
                        is_exact_query_symbol=bool(
                            ch_short_low and ch_short_low in compound_ids
                        ),
                        subtree=ch_subtree,
                        source_category=ch_cat,
                    )
                )
                if whole_o:
                    eof_paths.add(choice.path)

            sib_lim = 12 if md_deep else 6
            sib_ratio = (
                (0.15 if idx_c == 0 else 0.18)
                if md_deep
                else (0.35 if deep_budget else 0.45)
            )
            sib_cap = 3200 if md_deep else (2400 if deep_budget else 1800)
            is_top12_file = cand_rank_map.get(choice.path, 99) <= 3 or idx_c < 3
            top12_sib_added = 0
            for alt in ([] if ex_item[5] else by_file.get(choice.path, ())[1:sib_lim]):
                if alt.start == choice.start and alt.end == choice.end:
                    continue
                if alt.name and not alt.passive_type:
                    unseen_outline_pool.append(
                        OutlineEntry(
                            path=choice.path,
                            qualname=alt.name,
                            line_start=alt.start,
                            line_end=alt.end,
                            score=alt.score,
                        )
                    )
                allow_top12_sib = is_top12_file and top12_sib_added < 3 and alt.score > 0.0
                if (
                    want_bundle
                    and not alt.passive_type
                    and not alt.trivial_stub
                    and (idx_c < 3 or cand_rank_map.get(choice.path, 99) <= 3)
                    and (alt.score >= choice.score * sib_ratio or allow_top12_sib)
                ):
                    if allow_top12_sib:
                        top12_sib_added += 1
                    alt_max_lines = 80 if (alt.end - alt.start + 1) > 80 else None
                    alt_ls, alt_le, alt_txt, alt_red, alt_c, alt_w, alt_f = alt.render_with_folding(
                        min(item_cap, sib_cap),
                        query_terms=q_terms,
                        expand_short_lines=12,
                        expand_short_bytes=480,
                        max_lines=alt_max_lines,
                    )
                    # Avoid polluting balanced multi-file budgets with oversized folded siblings
                    # when the primary span in this file is already complete.
                    if alt_f and ex_item[4] and not md_deep:
                        continue
                    if alt_txt:
                        alt_did_comp = False
                        if md_deep and not alt_f:
                            alt_compacted = compact_verbose_docstrings(
                                alt_txt,
                                alt_ls,
                                hash_comments=choice.path.endswith((".py", ".rb", ".sh")),
                            )
                            if alt_compacted != alt_txt:
                                alt_txt = alt_compacted
                                alt_did_comp = True
                                alt_c = False
                                alt_w = False
                        alt_inc = (
                            (not alt_c)
                            and (not alt_f)
                            and (not alt_did_comp)
                            and (alt_ls == alt_le)
                            and (alt.end > alt.start)
                        )
                        a_terms = _fast_doc_tokens(f"{choice.path} {alt.name} {alt_txt}") & q_terms
                        alt_short_low = (alt.name.rsplit(".", 1)[-1] if alt.name else "").lower()
                        plan_candidates.append(
                            PlanCandidate(
                                key=f"{choice.path}:{alt.name or alt_ls}:{alt_ls}",
                                path=choice.path,
                                span=EvidenceSpan(
                                    path=choice.path,
                                    snapshot_id=loc.snapshot_id,
                                    content_sha256=cand_sha_map.get(choice.path, ""),
                                    qualname=alt.name,
                                    kind=alt.kind,
                                    line_start=alt_ls,
                                    line_end=alt_le,
                                    focus_line=alt.focus,
                                    provenance="sibling",
                                    text=alt_txt,
                                    complete=alt_c and not alt_inc and not alt_f,
                                    partial=(not alt_c) or alt_inc or alt_f,
                                    redacted=alt_red,
                                    whole_file=alt_w,
                                    incomplete_line=alt_inc,
                                    folded=alt_f,
                                ),
                                concepts=frozenset(a_terms),
                                file_rank=cand_rank_map.get(choice.path, idx_c + 1),
                                connected=choice.path in connected_paths,
                                is_primary=False,
                                base_score=alt.score,
                                is_exact_query_symbol=bool(
                                    alt_short_low and alt_short_low in compound_ids
                                ),
                                subtree=ch_subtree,
                                source_category=ch_cat,
                            )
                        )

        if choices and want_bundle:
            callee_hosts = choices[:2] if deep_budget else choices[:1]
            max_callees_per_host = 4 if deep_budget else 2
            max_callee_lines = 65 if deep_budget else 18
            max_callee_bytes = 2600 if deep_budget else 900
            for host_ch in callee_hosts:
                if host_ch.path in eof_paths:
                    continue
                host_path = host_ch.path
                host_ls, host_le = host_ch.start, host_ch.end
                host_text = "\n".join(host_ch.lines[max(0, host_ls - 1) : host_le])
                called_names = set(re.findall(r"\b([A-Za-z_$][\w$]{2,})\s*\(", host_text))
                bundled_keys: set[tuple[int, int]] = set()
                callee_rows: list[tuple[str, str, int, int, str]] = []
                try:
                    edge_rows = snap_ex.conn.execute(
                        "SELECT n2.short_name, n2.qualname, n2.line_start, n2.line_end, "
                        "n2.subtype "
                        "FROM files f "
                        "CROSS JOIN nodes n1 ON n1.file_id = f.file_id "
                        "CROSS JOIN edges e ON e.src_id = n1.node_id AND +e.family = ? "
                        "CROSS JOIN nodes n2 ON n2.node_id = e.dst_id "
                        "WHERE f.path = ? AND n2.file_id = f.file_id "
                        "AND n1.line_start >= ? AND n1.line_end <= ? "
                        "ORDER BY n2.line_start ASC LIMIT 12",
                        (int(RelationFamily.CALLS), host_path, host_ls, host_le),
                    ).fetchall()
                    for sn, qn, cls_ln, cle_ln, sub in edge_rows:
                        callee_rows.append(
                            (str(sn), str(qn), int(cls_ln), int(cle_ln), str(sub or ""))
                        )
                except Exception:
                    pass
                if called_names:
                    sym_rows = snap_ex.conn.execute(
                        "SELECT n.short_name, n.qualname, n.line_start, n.line_end, n.subtype "
                        "FROM files f JOIN nodes n ON n.file_id = f.file_id "
                        "WHERE f.path = ? AND +n.kind = ? "
                        "ORDER BY n.line_start ASC LIMIT 256",
                        (host_path, int(NodeKind.SYMBOL)),
                    ).fetchall()
                    for sn, qn, cls_ln, cle_ln, sub in sym_rows:
                        sns = str(sn)
                        if sns in called_names and "<anon" not in sns:
                            callee_rows.append(
                                (sns, str(qn), int(cls_ln), int(cle_ln), str(sub or ""))
                            )
                host_short = host_ch.name.rsplit(".", 1)[-1] if host_ch.name else ""
                scored_callees: list[tuple[int, int, int, int, str, str, int, int, str]] = []
                seen_callee_spans: set[tuple[int, int]] = set()
                for sn_c, qn_c, c_ls, c_le, sub in callee_rows:
                    if (c_ls, c_le) in seen_callee_spans:
                        continue
                    span_h = c_le - c_ls + 1
                    if not (4 <= span_h <= max_callee_lines):
                        continue
                    if sn_c == host_short and host_short:
                        continue
                    if sn_c == "__init__" and span_h < 6:
                        continue
                    if sub.lower() in (
                        "class",
                        "interface",
                        "struct",
                        "enum",
                        "module",
                        "namespace",
                        "type",
                        "type_alias",
                    ):
                        continue
                    if not (c_le < host_ls or c_ls > host_le):
                        continue
                    if not (1 <= c_ls <= c_le <= len(host_ch.lines)):
                        continue
                    seen_callee_spans.add((c_ls, c_le))
                    raw_snip = "\n".join(host_ch.lines[c_ls - 1 : c_le])
                    q_hits_n = len(_fast_doc_tokens(f"{qn_c} {raw_snip}") & q_terms)
                    is_priv_c = sn_c.startswith("_") and not (
                        sn_c.startswith("__") and sn_c.endswith("__")
                    )
                    scored_callees.append(
                        (
                            -q_hits_n,
                            0 if span_h >= 10 else 1,
                            1 if (is_priv_c and q_hits_n == 0) else 0,
                            c_ls,
                            sn_c,
                            qn_c,
                            c_ls,
                            c_le,
                            sub,
                        )
                    )
                scored_callees.sort()
                by_file_score_map = {
                    (s.start, s.end): s.score for s in by_file.get(host_path, ())
                }
                bundled_count = 0
                for _nh, _sz, _pr, _ord, _sn, qn, c_ls, c_le, sub in scored_callees:
                    if bundled_count >= max_callees_per_host:
                        break
                    if (c_ls, c_le) in bundled_keys:
                        continue
                    c_txt = "\n".join(host_ch.lines[c_ls - 1 : c_le])
                    c_comp = True
                    if md_deep:
                        c_compacted = compact_verbose_docstrings(
                            c_txt,
                            c_ls,
                            hash_comments=host_path.endswith((".py", ".rb", ".sh")),
                        )
                        if c_compacted != c_txt:
                            c_txt = c_compacted
                            c_comp = False
                    if (
                        not c_txt.strip()
                        or len(c_txt.encode("utf-8", "replace")) > max_callee_bytes
                    ):
                        continue
                    bundled_keys.add((c_ls, c_le))
                    c_terms_b = _fast_doc_tokens(f"{host_path} {qn} {c_txt}") & q_terms
                    sel_sc = by_file_score_map.get((c_ls, c_le))
                    if sel_sc is not None:
                        callee_base_sc = max(1.0, sel_sc)
                    elif c_terms_b:
                        callee_base_sc = min(18.0, max(1.0, host_ch.score * 0.35))
                    else:
                        callee_base_sc = min(10.0, max(1.0, host_ch.score * 0.15))
                    plan_candidates.append(
                        PlanCandidate(
                            key=f"{host_path}:{qn}:{c_ls}",
                            path=host_path,
                            span=EvidenceSpan(
                                path=host_path,
                                snapshot_id=loc.snapshot_id,
                                content_sha256=cand_sha_map.get(host_path, ""),
                                qualname=qn,
                                kind=sub,
                                line_start=c_ls,
                                line_end=c_le,
                                focus_line=c_ls,
                                provenance="callee",
                                text=c_txt,
                                complete=c_comp,
                                partial=not c_comp,
                                redacted=False,
                            ),
                            concepts=frozenset(c_terms_b),
                            file_rank=cand_rank_map.get(host_path, 1),
                            connected=True,
                            is_primary=False,
                            is_callee_of_primary=(
                                bool(c_terms_b)
                                and (sel_sc is not None or len(c_terms_b) >= 2)
                            ),
                            base_score=callee_base_sc,
                            subtree=structural_subtree_key(host_path),
                            source_category=classify_source_path(host_path).value,
                        )
                    )
                    bundled_count += 1

        if want_bundle and ctx_edges and not (cancel_event is not None and cancel_event.is_set()):
            from ontograph.context_packing.excerpts import fold_oversized_function
            from ontograph.retrieval.lexical import is_vendor_or_example_path

            seed_set_p = set(top_paths[: (3 if p3.causal_evidence else 2)])
            existing_keys = {pc.key for pc in plan_candidates}
            max_xfile = (
                (4 if deep_budget else 3)
                if p3.causal_evidence
                else (2 if deep_budget else 1)
            )
            xfile_added = 0
            xfile_seen: set[tuple[str, str]] = set()
            for sq, sp, rname, dq, dp, ev_kind in ctx_edges:
                if xfile_added >= max_xfile:
                    break
                if cancel_event is not None and cancel_event.is_set():
                    break
                if deadline is not None and time.perf_counter() >= deadline:
                    break
                if rname not in (
                    "CALLS",
                    "REV_CALLS",
                    "HTTP_LINK",
                    "REV_HTTP_LINK",
                    "UI_LINK",
                    "REV_UI_LINK",
                    "INHERITS",
                    "SHARED_LITERAL",
                ):
                    continue
                is_caller_edge = False
                if sp in seed_set_p and dp not in seed_set_p:
                    nbr_path, nbr_q = dp, dq
                    is_caller_edge = rname.startswith("REV_")
                elif dp in seed_set_p and sp not in seed_set_p:
                    nbr_path, nbr_q = sp, sq
                    is_caller_edge = not rname.startswith("REV_")
                else:
                    continue
                nbr_cat = classify_source_path(nbr_path)
                allow_outside_pool = bool(
                    p3.causal_evidence
                    and ev_kind == "c"
                    and nbr_cat == SourceCategory.PRODUCTION
                )
                if (
                    not nbr_path
                    or (nbr_path not in pool_paths and not allow_outside_pool)
                    or is_secret_relative_path(nbr_path)
                    or is_vendor_or_example_path(nbr_path)
                    or (
                        p3.source_classification
                        and nbr_cat
                        in (
                            SourceCategory.GENERATED,
                            SourceCategory.FIXTURE_MOCK,
                            SourceCategory.VENDOR,
                            SourceCategory.EXAMPLE_TUTORIAL,
                            SourceCategory.DOCS,
                        )
                    )
                    or (not include_tests and is_test_path(nbr_path))
                    or "<" in nbr_q
                    or (nbr_path, nbr_q) in xfile_seen
                ):
                    continue
                xfile_seen.add((nbr_path, nbr_q))
                try:
                    v_rel = state.authorizer.validate_relative_path(nbr_path)
                    require_visible_source(state.authorizer.root, v_rel)
                    nr = snap_ex.conn.execute(
                        "SELECT n.qualname, n.line_start, n.line_end, n.subtype, f.sha256 "
                        "FROM files f JOIN nodes n ON n.file_id = f.file_id "
                        "WHERE f.path = ? AND n.qualname = ? AND +n.kind = ? LIMIT 1",
                        (nbr_path, nbr_q, int(NodeKind.SYMBOL)),
                    ).fetchone()
                    if nr is None:
                        continue
                    n_qn, n_ls, n_le, n_sub, n_sha = (
                        str(nr[0]),
                        int(nr[1] or 0),
                        int(nr[2] or 0),
                        str(nr[3] or ""),
                        str(nr[4] or ""),
                    )
                    if n_ls <= 0 or n_le < n_ls:
                        continue
                    if n_sub.lower() in (
                        "interface",
                        "type",
                        "type_alias",
                        "enum",
                        "struct",
                        "typedef",
                        "protocol",
                    ):
                        continue
                    try:
                        nbr_slice = snap_ex.read_source(nbr_path)
                        raw_lines = nbr_slice.content_bytes.decode(
                            "utf-8", "replace"
                        ).splitlines()
                    except Exception:
                        continue
                    if n_le > len(raw_lines):
                        continue
                    k_x = f"{nbr_path}:{n_qn}:{n_ls}"
                    if k_x in existing_keys:
                        continue
                    x_cap = 2800 if md_deep else (2200 if deep_budget else 1800)
                    seg_txt = "\n".join(raw_lines[n_ls - 1 : n_le])
                    x_folded = False
                    x_complete = True
                    x_red = False
                    if len(seg_txt.encode("utf-8", "replace")) > x_cap:
                        f_ls, f_le, f_txt, f_red, did_f = fold_oversized_function(
                            raw_lines,
                            n_ls,
                            n_le,
                            x_cap,
                            focus=n_ls,
                            query_terms=q_terms,
                            hash_comments=nbr_path.endswith((".py", ".rb", ".sh")),
                        )
                        if did_f and f_txt:
                            n_ls, n_le, seg_txt = f_ls, f_le, f_txt
                            x_folded = True
                            x_complete = False
                            x_red = bool(f_red)
                        else:
                            continue
                    if not seg_txt.strip():
                        continue
                    existing_keys.add(k_x)
                    if n_sha and nbr_path not in cand_sha_map:
                        cand_sha_map[nbr_path] = n_sha
                    x_terms = _fast_doc_tokens(f"{nbr_path} {n_qn} {seg_txt}") & q_terms
                    plan_candidates.append(
                        PlanCandidate(
                            key=k_x,
                            path=nbr_path,
                            span=EvidenceSpan(
                                path=nbr_path,
                                snapshot_id=loc.snapshot_id,
                                content_sha256=cand_sha_map.get(nbr_path, n_sha),
                                qualname=n_qn,
                                kind=n_sub,
                                line_start=n_ls,
                                line_end=n_le,
                                focus_line=n_ls,
                                provenance="graph_neighbor",
                                text=seg_txt,
                                complete=x_complete,
                                partial=not x_complete,
                                redacted=x_red,
                                folded=x_folded,
                            ),
                            concepts=frozenset(x_terms),
                            file_rank=cand_rank_map.get(nbr_path, 4),
                            connected=True,
                            is_primary=False,
                            is_callee_of_primary=not is_caller_edge,
                            is_caller_of_primary=is_caller_edge,
                            is_cross_file_neighbor=True,
                            base_score=max(
                                2.0, (primary_choice.score if primary_choice else 10.0) * 0.7
                            ),
                            subtree=structural_subtree_key(nbr_path),
                            source_category=nbr_cat.value,
                        )
                    )
                    xfile_added += 1
                except Exception:
                    continue

        dedup_repeat = False
        eff_scope = (
            _effective_session_scope(state, session_scope, loc.workspace_id, principal_id)
            if (plan_candidates and session_scope and not force and loc.snapshot_id)
            else ""
        )
        if plan_candidates and eff_scope and not force and loc.snapshot_id:
            from ontograph.intelligence.session_ledger import verify_file_freshness

            orig_prim = next((c for c in plan_candidates if c.is_primary), plan_candidates[0])
            orig_prim_score = orig_prim.base_score
            prim_was_deduped = False
            fresh_cands: list[PlanCandidate] = []
            seen_dup_ptrs: set[str] = set()
            live_sha_cache: dict[str, str | None] = {}
            for pc in plan_candidates:
                if pc.path not in live_sha_cache:
                    ok_l, l_sha, _ = verify_file_freshness(state.authorizer.root, pc.path)
                    live_sha_cache[pc.path] = l_sha if ok_l else None
                live_sha = live_sha_cache[pc.path]
                if (
                    live_sha is None
                    or (pc.span.content_sha256 and live_sha != pc.span.content_sha256)
                ):
                    state.session_ledger.invalidate_path(
                        loc.workspace_id, pc.path, mark_recently_edited=False
                    )
                    state.expansions.invalidate_path(loc.workspace_id, pc.path)
                    fresh_cands.append(pc)
                    continue
                prev_rng = state.expansions.is_symbol_delivered(
                    workspace_id=loc.workspace_id,
                    snapshot_id=loc.snapshot_id,
                    path=pc.path,
                    qualname=pc.span.qualname,
                    content_sha256=pc.span.content_sha256,
                    line_start=pc.span.line_start,
                    line_end=pc.span.line_end,
                    principal_id=principal_id,
                    session_scope=eff_scope,
                )
                if prev_rng is not None:
                    if pc.is_primary:
                        prim_was_deduped = True
                    sym_lbl = pc.span.qualname or "file"
                    ptr = (
                        f"Already in context: {pc.path}:{sym_lbl} "
                        f"L{prev_rng[0]}-{prev_rng[1]} (pass force=true to resend)"
                    )
                    if ptr not in seen_dup_ptrs:
                        seen_dup_ptrs.add(ptr)
                        if already_in_ctx_out is not None:
                            already_in_ctx_out.append(ptr)
                    continue
                fresh_cands.append(pc)
            if seen_dup_ptrs:
                if prim_was_deduped:
                    dedup_repeat = True
                    fresh_cands = [
                        c
                        for c in fresh_cands
                        if c.base_score >= orig_prim_score * 0.50
                        or c.is_callee_of_primary
                        or c.span.provenance == "anchor"
                    ]
                plan_candidates = fresh_cands
                if plan_candidates and not any(c.is_primary for c in plan_candidates):
                    best_i = min(
                        range(len(plan_candidates)),
                        key=lambda i: (
                            plan_candidates[i].file_rank,
                            -plan_candidates[i].base_score,
                        ),
                    )
                    plan_candidates[best_i] = dc_replace(plan_candidates[best_i], is_primary=True)

        if plan_candidates:
            ev_budget = max(512, pol.max_bytes - (950 if deep_budget else 1100))
            if state.config.wire_format == "markdown":
                ev_budget = min(ev_budget, 9_000)
            cand_dom = (
                len(loc.candidates) >= 2
                and loc.candidates[0].score > 0.0
                and loc.candidates[1].score > 0.0
                and loc.candidates[0].score >= 1.35 * loc.candidates[1].score
            )
            sel_dom = (
                len(choices) >= 2
                and choices[0].score > 0.0
                and choices[1].score > 0.0
                and choices[0].score >= 1.35 * choices[1].score
            )
            explicit_hit = bool(
                (primary_choice and primary_choice.anchored)
                or (loc.candidates and loc.candidates[0].is_direct_anchor)
            )
            top1_is_rank1 = bool(
                primary_choice and cand_rank_map.get(primary_choice.path, 99) == 1
            )
            is_tiny_repo = (
                snap_ex.conn.execute(
                    "SELECT 1 FROM files WHERE language NOT IN ('markdown', 'text') "
                    "LIMIT 1 OFFSET 150"
                ).fetchone()
                is None
            )
            prim_cand_obj = next((c for c in plan_candidates if c.is_primary), plan_candidates[0])
            non_gen_q = {
                t
                for t in q_terms
                if len(t) >= 3
                and t
                not in {
                    "error",
                    "err",
                    "bug",
                    "issue",
                    "value",
                    "data",
                    "result",
                    "string",
                    "param",
                }
            }
            other_rank_lim = 6 if p3.request_cost_planner else 3
            other_adds_novel = any(
                bool((c.concepts & non_gen_q) - prim_cand_obj.concepts)
                and (
                    not p3.request_cost_planner
                    or c.source_category == SourceCategory.PRODUCTION.value
                )
                for c in plan_candidates
                if c.path != prim_cand_obj.path and c.file_rank <= other_rank_lim
            )
            whole_covers_q = (
                bool(prim_cand_obj.span.whole_file)
                and bool(non_gen_q)
                and not other_adds_novel
                and (len(prim_cand_obj.concepts & non_gen_q) / len(non_gen_q)) >= 0.70
            )
            if p3.request_cost_planner and other_adds_novel and not explicit_hit:
                is_high_conf = False
            else:
                is_high_conf = top1_is_rank1 and (
                    explicit_hit or cand_dom or sel_dom or whole_covers_q
                )
            planned = plan_evidence_bundle(
                plan_candidates,
                max_evidence_bytes=ev_budget,
                max_files=4 if md_deep else (3 if want_bundle else 1),
                max_spans_per_file=(
                    6 if md_deep else (4 if deep_budget else (3 if want_bundle else 1))
                ),
                high_confidence=is_high_conf,
                dedup_repeat=dedup_repeat,
                tiny_repo=is_tiny_repo,
            )
            sel_spans_list: list[EvidenceSpan] = []
            for pc in planned.selected_spans:
                extra_spans.setdefault(pc.path, []).append(pc.span)
                sel_spans_list.append(pc.span)
            for pc in plan_candidates:
                if pc not in planned.selected_spans and pc.span.qualname:
                    unseen_outline_pool.append(
                        OutlineEntry(
                            path=pc.path,
                            qualname=pc.span.qualname,
                            line_start=pc.span.line_start,
                            line_end=pc.span.line_end,
                            score=pc.base_score,
                        )
                    )
            prim_is_whole = bool(sel_spans_list and sel_spans_list[0].whole_file)
            has_partial_expanded_file = any(p not in eof_paths for p in extra_spans)
            skip_redundant_outline = prim_is_whole and not has_partial_expanded_file
            if outline_out is not None and want_bundle and not skip_redundant_outline:
                for ch_sk in choices[:3]:
                    if (
                        ch_sk.path in extra_spans
                        and ch_sk.path not in eof_paths
                        and len(ch_sk.lines) > 60
                    ):
                        del_ranges = tuple(
                            (sp.line_start, sp.line_end)
                            for sp in extra_spans[ch_sk.path]
                            if sp.complete
                        )
                        for sk_name, _sk_sub, sk_ls, sk_le in build_file_skeleton(
                            snap_ex, ch_sk.path, max_items=10, exclude_ranges=del_ranges
                        ):
                            unseen_outline_pool.append(
                                OutlineEntry(
                                    path=ch_sk.path,
                                    qualname=sk_name,
                                    line_start=sk_ls,
                                    line_end=sk_le,
                                    score=max(0.5, ch_sk.score * 0.25),
                                )
                            )
                has_part = any(sp.partial for sp in sel_spans_list)
                has_ambig = (
                    (len(choices) >= 3 and len(extra_spans) < len(choices[:3]))
                    or any(
                        ch_sk.path in extra_spans
                        and ch_sk.path not in eof_paths
                        and len(ch_sk.lines) > 120
                        for ch_sk in choices[:3]
                    )
                )
                ol = build_conditional_outline(
                    [e for e in unseen_outline_pool if e.path not in eof_paths],
                    sel_spans_list,
                    max_outline_bytes=min(720 if deep_budget else 480, pol.max_bytes // 8),
                    max_items=10 if deep_budget else 6,
                    has_partial=has_part,
                    has_ambiguity=has_ambig,
                )
                outline_out.extend((e.path, e.qualname, e.line_start, e.line_end) for e in ol)

        if len(choices) > 2 and choices[2].anchored:
            notes.append("additional_anchors_omitted")
    finally:
        snap_ex.close()

    if any(
        not sp.complete for sp_list in extra_spans.values() for sp in sp_list
    ):
        notes.append("partial_excerpts_present")
    if ctx_edges:
        notes.append("static_edges_only_not_exhaustive")
    elif want_bundle:
        notes.append("no_verified_static_edges")
    return extra_spans, ctx_edges, rel_tests, notes, eof_paths


def _safe_read_provisional_file(
    jail: Any,
    abs_path: Path,
    *,
    max_file_bytes: int,
    remaining_total_bytes: int,
) -> tuple[bytes | None, bool]:
    """Safely open & read a bounded regular workspace file using O_NOFOLLOW + jail containment.

    Returns `(raw_bytes, skipped_due_to_budget)`.
    """
    import os
    import stat

    cap = min(max_file_bytes, remaining_total_bytes)
    if cap <= 0:
        return None, True
    try:
        lst = os.lstat(abs_path)
    except OSError:
        return None, False
    if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
        return None, False
    if lst.st_size <= 0:
        return None, False
    if lst.st_size > cap:
        return None, True
    if not jail.contains_real_path(abs_path):
        return None, False
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(abs_path, flags)
    except OSError:
        return None, False
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or fst.st_size <= 0:
            return None, False
        if fst.st_size > cap:
            return None, True
        chunks: list[bytes] = []
        total = 0
        while total < cap:
            chunk = os.read(fd, min(65536, cap - total))
            if not chunk:
                break
            total += len(chunk)
            chunks.append(chunk)
        raw = b"".join(chunks)
        # Skip binary content cleanly.
        if b"\x00" in raw[:4096]:
            return None, False
        return raw, False
    finally:
        os.close(fd)


def _quick_unindexed_lexical_fallback(
    root: Path,
    query: str,
    symbols: tuple[str, ...],
    *,
    authorizer: Any | None = None,
    max_files: int = 800,
    max_total_bytes: int = 8 * 1024 * 1024,
    max_file_bytes: int = 128 * 1024,
    deadline_s: float = 0.40,
    cancel_event: Any | None = None,
    lifecycle_summary: dict[str, Any] | None = None,
) -> str | None:
    """Bounded, jail-enforced provisional lexical scan while the full index builds.

    Enforces `WorkspaceJail`, `O_NOFOLLOW` symlink rejection on both files and directories,
    `.gitignore`/`.ontographignore` exclusions, binary/secret filtering, file + total-byte caps,
    cancellation, and wall-time deadline. Never pretends partial scans are exhaustive.
    """
    import os
    import stat

    from ontograph.config import IndexPolicy
    from ontograph.context_packing.markdown_renderer import (
        MAX_INLINE_MARKDOWN_BYTES,
        clamp_inline_markdown,
    )
    from ontograph.index.inventory import _is_ignored, _load_dir_gitignore
    from ontograph.inputs.security import redact_production_text
    from ontograph.retrieval.lexical import tokenize_query_terms
    from ontograph.workspace import WorkspaceJail

    raw_q = " ".join(p for p in (query, *symbols) if p).strip()
    terms = [t.lower() for t in tokenize_query_terms(raw_q)[:12] if len(t) >= 3]
    if not terms:
        return None
    policy = IndexPolicy()
    code_exts = {
        ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
        ".go", ".rs", ".java", ".kt", ".c", ".h", ".cpp", ".cc", ".hpp", ".cs", ".rb", ".php",
    }
    jail = authorizer.jail if authorizer is not None else WorkspaceJail(root)
    root_resolved = jail.root
    deadline = time.perf_counter() + max(0.05, float(deadline_s))
    scored: list[tuple[int, str, list[str]]] = []
    scanned = 0
    bytes_read = 0
    truncated_scan = False
    ignore_cache: dict[str, Any] = {}

    def _ignore_stack_for(rel_dir: str) -> list[tuple[str, Any]]:
        stack: list[tuple[str, Any]] = []
        cur = root_resolved
        parts = [p for p in rel_dir.split("/") if p] if rel_dir else []
        for idx in range(len(parts) + 1):
            pref = "/".join(parts[:idx])
            if pref not in ignore_cache:
                ignore_cache[pref] = _load_dir_gitignore(cur) if policy.respect_gitignore else None
            spec = ignore_cache[pref]
            if spec is not None:
                stack.append((pref, spec))
            if idx < len(parts):
                cur = cur / parts[idx]
        return stack

    for dirpath, dirnames, filenames in os.walk(root_resolved, followlinks=False):
        if (
            (cancel_event is not None and cancel_event.is_set())
            or time.perf_counter() >= deadline
            or scanned >= max_files
            or bytes_read >= max_total_bytes
        ):
            truncated_scan = True
            break
        dp = Path(dirpath)
        try:
            rel_dir = "" if dp == root_resolved else dp.relative_to(root_resolved).as_posix()
        except ValueError:
            dirnames[:] = []
            continue
        ig_stack = _ignore_stack_for(rel_dir)

        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            if d == ".git" or d in policy.excluded_dirs:
                continue
            if policy.exclude_build_dirs and d in policy.build_dirs:
                continue
            if not policy.include_hidden and d.startswith("."):
                continue
            cand_dir = dp / d
            try:
                if stat.S_ISLNK(os.lstat(cand_dir).st_mode):
                    continue
            except OSError:
                continue
            if not jail.contains_real_path(cand_dir):
                continue
            sub_rel = f"{rel_dir}/{d}" if rel_dir else d
            if ig_stack and _is_ignored(sub_rel, True, ig_stack):
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fn in sorted(filenames):
            if (
                (cancel_event is not None and cancel_event.is_set())
                or time.perf_counter() >= deadline
                or scanned >= max_files
                or bytes_read >= max_total_bytes
            ):
                truncated_scan = True
                break
            if not policy.include_hidden and fn.startswith("."):
                continue
            suf = Path(fn).suffix.lower()
            if suf not in code_exts:
                continue
            abs_p = dp / fn
            rel = f"{rel_dir}/{fn}" if rel_dir else fn
            if is_secret_relative_path(rel):
                continue
            if ig_stack and _is_ignored(rel, False, ig_stack):
                continue
            raw_bytes, skipped_budget = _safe_read_provisional_file(
                jail,
                abs_p,
                max_file_bytes=max_file_bytes,
                remaining_total_bytes=max_total_bytes - bytes_read,
            )
            if skipped_budget:
                truncated_scan = True
            if raw_bytes is None:
                continue
            scanned += 1
            bytes_read += len(raw_bytes)
            txt = raw_bytes.decode("utf-8", errors="replace")
            low = txt.lower()
            rel_low = rel.lower()
            score = 0
            for term in terms:
                if term in rel_low:
                    score += 5
                cnt = low.count(term)
                if cnt:
                    score += min(4, cnt)
            if score > 0:
                lines = txt.splitlines()
                hits: list[str] = []
                for li, ln in enumerate(lines, start=1):
                    ll = ln.lower()
                    if any(t in ll for t in terms):
                        hits.append(f"L{li}: {ln[:160]}")
                        if len(hits) >= 4:
                            break
                scored.append((score, rel, hits))
    if not scored:
        return None
    scored.sort(key=lambda item: (-item[0], item[1]))
    lc_st = str((lifecycle_summary or {}).get("st", "INDEXING"))
    lc_proc = int((lifecycle_summary or {}).get("proc", 0) or 0)
    lc_disc = int((lifecycle_summary or {}).get("disc", 0) or 0)
    prog_note = f", indexed={lc_proc}/{lc_disc}" if lc_disc > 0 else ""
    exhaust_note = "partial bounded scan (not exhaustive)" if truncated_scan else "bounded scan"
    out = [
        f"# Bug Localization (PROVISIONAL_UNINDEXED, state={lc_st}{prog_note})",
        f"> [PROVISIONAL_UNINDEXED] Full graph index is not ready yet; showing unverified "
        f"lexical hits from a {exhaust_note} ({scanned} files, {bytes_read // 1024} KiB). "
        "Next action: retry once indexing reaches READY (check expand_context(handle='status')).",
    ]
    for rk, (_sc, rel, hits) in enumerate(scored[:5], start=1):
        out.append(f"\n## #{rk} {rel} [PROVISIONAL_UNINDEXED]")
        if hits:
            red_h, _, _ = redact_production_text("\n".join(hits))
            out.append(f"```\n{red_h}\n```")
    if len(scored) > 5:
        out.append("\n## Other Provisional Files")
        others = [f"#{i} {rel}" for i, (_s, rel, _h) in enumerate(scored[5:12], start=6)]
        out.append(", ".join(others))
    return clamp_inline_markdown("\n".join(out), MAX_INLINE_MARKDOWN_BYTES)


def handle_locate_bug(
    state: MCPAppState,
    args: LocateBugArgs,
    *,
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
    session_scope: str = "",
    task_type: str | None = None,
    cancel_event: threading.Event | None = None,
    deadline_monotonic: float | None = None,
) -> CallToolResult:
    from ontograph.intelligence.contracts import (
        ExecutionRoute,
        RetrievalStage,
        RouteRequest,
        TaskIntent,
    )

    t0 = time.perf_counter()
    eff_cancel = _effective_cancel_event(cancel_event)
    eff_dl_mono, rem_ms = _effective_request_deadline(state, deadline_monotonic)
    req_mode = args.mode or state.config.default_bug_mode
    ctrl = state.adaptive_controller
    route_explicit_paths = tuple(
        p for p in args.paths if not _is_workspace_root_alias(p)
    )
    decision = ctrl.decide(
        RouteRequest(
            query=args.query,
            tool_name="locate_bug",
            task_type=task_type,
            explicit_paths=route_explicit_paths,
            explicit_symbols=tuple(args.symbols),
            explicit_routes=tuple(args.routes),
            log=args.log,
            stack=args.stack,
            log_path=args.log_path,
            mode_override=args.mode if args.mode is not None else (
                req_mode if req_mode in ("fast", "graph", "light") else None
            ),
            budget_override=args.budget,
            default_budget=state.config.default_budget,
            deadline_ms=max(1.0, rem_ms),
            deadline_monotonic=eff_dl_mono,
        )
    )
    exec_state = ctrl.begin_execution(decision, cancel_event=eff_cancel)
    pol = ctrl.select_budget(
        decision,
        explicit_budget=args.budget,
        configured_default=state.config.default_budget,
    )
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

        if exec_state.is_cancelled():
            doc_c, raw_c, _ = pack_status_or_error(
                {"workspace_id": state.workspace_id},
                pol,
                status="CANCELLED",
                hint="Request cancelled before execution.",
            )
            state.record_route_trace(
                ctrl.build_trace(
                    exec_state,
                    candidate_count=0,
                    final_ranker="none",
                    serialized_bytes=len(raw_c),
                    budget_selected=pol.profile,
                )
            )
            return format_call_tool_result(
                doc_c,
                raw_c,
                output_mode=mode,
                protocol_version=protocol_version,
                wire_format=state.config.wire_format,
            )

        if time.monotonic() >= eff_dl_mono:
            exec_state.deadline_exhausted = True
            doc_d, raw_d, _ = pack_status_or_error(
                {"workspace_id": state.workspace_id},
                pol,
                status="DEADLINE_EXCEEDED",
                hint="Request deadline exhausted before retrieval.",
            )
            state.record_route_trace(
                ctrl.build_trace(
                    exec_state,
                    candidate_count=0,
                    final_ranker="none",
                    serialized_bytes=len(raw_d),
                    budget_selected=pol.profile,
                    truncated=True,
                )
            )
            return format_call_tool_result(
                doc_d,
                raw_d,
                output_mode=mode,
                protocol_version=protocol_version,
                wire_format=state.config.wire_format,
            )

        # Reversible OntoGraph V3 causal localization route (off by default unless opted in).
        from ontograph.v3 import V3Config, active_v3_config

        v3_cfg = active_v3_config()
        if state.config.v3_engine or v3_cfg.v3_engine:
            from ontograph.snapshots import pin_snapshot
            from ontograph.v3.engine import run_v3_locate_bug

            eff_gnn_mode = (
                v3_cfg.effective_gnn_mode()
                if v3_cfg.v3_engine
                else (
                    "off"
                    if not v3_cfg.v3_use_gnn or state.config.v3_gnn_mode == "off"
                    else state.config.v3_gnn_mode
                )
            )
            eff_v3_cfg = (
                v3_cfg
                if v3_cfg.v3_engine
                else V3Config(
                    v3_engine=True,
                    v3_use_gnn=eff_gnn_mode != "off",
                    v3_gnn_mode=eff_gnn_mode,
                    v3_semantic=v3_cfg.v3_semantic,
                    v3_trace=v3_cfg.v3_trace,
                    v3_host_fast_path=v3_cfg.v3_host_fast_path,
                )
            )
            with pin_snapshot(state.authorizer.root, cache_dir=state.cache_dir) as snap_v3:
                v3_out = run_v3_locate_bug(
                    snap_v3,
                    query=args.query,
                    log=args.log or "",
                    explicit_paths=tuple(safe_paths),
                    explicit_symbols=tuple(args.symbols),
                    explicit_routes=tuple(args.routes),
                    max_bytes=min(pol.max_bytes, 4_800),
                    config=eff_v3_cfg,
                    engine=(
                        state.get_bug_engine()
                        if eff_v3_cfg.effective_gnn_mode() != "off"
                        else None
                    ),
                    deadline_monotonic=eff_dl_mono,
                    cancel_event=eff_cancel,
                    workspace_label=state.authorizer.root.name,
                )
                v3_md, minted_v3 = _mint_v3_expansion_handles(
                    state,
                    workspace_id=state.workspace_id,
                    generation=snap_v3.generation,
                    snapshot_id=snap_v3.snapshot_id,
                    principal_id=principal,
                    candidates=v3_out.expansion_candidates,
                    markdown=v3_out.markdown,
                )
                v3_out.markdown = v3_md
                eff_v3_scope = _effective_session_scope(
                    state, session_scope, state.workspace_id, principal
                )
                if eff_v3_scope:
                    for dsp in v3_out.delivered_spans:
                        if dsp.verified_complete and not dsp.stale and not dsp.redacted:
                            state.expansions.record_delivered_symbol_span(
                                workspace_id=state.workspace_id,
                                snapshot_id=snap_v3.snapshot_id,
                                path=dsp.file_path,
                                qualname=dsp.symbol_qualname,
                                line_start=dsp.line_start,
                                line_end=dsp.line_end,
                                content_sha256=dsp.file_sha256,
                                principal_id=principal,
                                session_scope=eff_v3_scope,
                            )
                v3_cache_dir_for_audit = snap_v3.cache_dir
                v3_snap_id_for_audit = snap_v3.snapshot_id
            gdiag = v3_out.retrieval.gnn_diagnostics
            v3_elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            _append_v3_gnn_audit_record(
                v3_cache_dir_for_audit,
                {
                    "ts": round(time.time(), 3),
                    "workspace_id": state.workspace_id,
                    "snapshot_id": v3_snap_id_for_audit,
                    "gnn_mode": gdiag.requested_mode,
                    "gnn_executed": gdiag.gnn_executed,
                    "gnn_active": gdiag.gnn_active,
                    "model_id": gdiag.model_id,
                    "actual_ranker": gdiag.actual_ranker,
                    "effective_weight": gdiag.effective_weight,
                    "override_applied": gdiag.override_applied,
                    "override_reason": gdiag.override_reason,
                    "gnn_candidates_count": gdiag.gnn_candidates_count,
                    "gnn_ms": gdiag.gnn_ms,
                    "files_promoted_by_gnn": list(gdiag.files_promoted_by_gnn),
                    "files_demoted_by_gnn": list(gdiag.files_demoted_by_gnn),
                    "gnn_promoted_files_with_selected_symbols": list(
                        gdiag.gnn_promoted_files_with_selected_symbols
                    ),
                    "gnn_promoted_files_in_delivered_evidence": list(
                        gdiag.gnn_promoted_files_in_delivered_evidence
                    ),
                    "torch_imported": gdiag.torch_imported,
                    "status": v3_out.status,
                    "rendered_bytes": len(v3_out.markdown.encode("utf-8", errors="ignore")),
                    "minted_handles": len(minted_v3),
                    "elapsed_ms": v3_elapsed_ms,
                },
            )
            log_event(
                state.logger,
                logging.INFO,
                "tool.locate_bug.v3",
                workspace_id=state.workspace_id,
                status=v3_out.status,
                rendered_bytes=len(v3_out.markdown.encode("utf-8", errors="ignore")),
                elapsed_ms=v3_elapsed_ms,
                gnn_mode=gdiag.requested_mode,
                gnn_executed=gdiag.gnn_executed,
                gnn_active=gdiag.gnn_active,
                gnn_model_id=gdiag.model_id,
                gnn_weight=gdiag.effective_weight,
                gnn_override=gdiag.override_applied,
                gnn_override_reason=gdiag.override_reason,
                gnn_promoted_count=len(gdiag.files_promoted_by_gnn),
                gnn_ms=gdiag.gnn_ms,
                torch_imported=gdiag.torch_imported,
            )
            use_struct_v3 = mode == "structured" and state.config.wire_format != "markdown"
            if use_struct_v3:
                return CallToolResult(
                    content=[],
                    structured_content={
                        "type": "bug_localization",
                        "engine": "v3",
                        "status": v3_out.status,
                        "stale_detected": v3_out.stale_detected,
                        "markdown": v3_out.markdown,
                        "delivered_spans": [
                            {
                                "path": s.file_path,
                                "symbol": s.symbol_qualname,
                                "line_start": s.line_start,
                                "line_end": s.line_end,
                                "tag": s.tag,
                            }
                            for s in v3_out.delivered_spans
                        ],
                    },
                    is_error=False,
                )
            return CallToolResult(
                content=[TextContent(type="text", text=v3_out.markdown)],
                structured_content=None,
                is_error=False,
            )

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
            deadline_ms=max(1.0, (eff_dl_mono - time.monotonic()) * 1000.0),
        )
        from ontograph.api import get_index_ready_meta

        ready_meta = get_index_ready_meta(state.authorizer.root, cache_dir=state.cache_dir)
        if not ready_meta.get("ready") and decision.route != ExecutionRoute.NATIVE_PASSTHROUGH:
            lc = state.lifecycle.progress()
            if (
                state.config.wire_format == "markdown"
                and (args.query.strip() or args.symbols)
            ):
                prov_md = _quick_unindexed_lexical_fallback(
                    state.authorizer.root,
                    args.query,
                    tuple(args.symbols),
                    authorizer=state.authorizer,
                    cancel_event=eff_cancel,
                    lifecycle_summary=lc,
                )
                if prov_md:
                    return CallToolResult(
                        content=[TextContent(type="text", text=prov_md)],
                        structured_content=None,
                        is_error=False,
                    )
            building = (
                not state.lifecycle.initial_done.is_set() and not state.lifecycle.has_generation()
            )
            hint = "Run ontograph index on this workspace."
            if lc["st"] == "PAUSED":
                hint = "Resume indexing before retrying."
            elif lc["st"] == "FAILED":
                hint = "Inspect local index diagnostics before retrying."
            elif building or lc["stg"] == "waiting_other_writer":
                hint = "Retry once after indexing completes."
            elif not state.config.auto_index:
                hint = "Auto-index disabled. Run ontograph index on this workspace."
            doc, raw, _ = pack_status_or_error(
                {"workspace_id": state.workspace_id, "lifecycle": lc},
                pol,
                status="INDEX_NOT_READY",
                hint=hint,
            )
            return format_call_tool_result(
                doc,
                raw,
                output_mode=mode,
                protocol_version=protocol_version,
                wire_format=state.config.wire_format,
            )

        pack_pol = pol
        loc: Any = None
        route_extra_notes: list[str] = []
        graph_ev_mode: GraphEvidenceMode = "typed_bfs"

        def _execute_route_once() -> tuple[Any, list[str], GraphEvidenceMode]:
            cur_dec = exec_state.current_decision
            local_notes: list[str] = []
            local_gmode: GraphEvidenceMode = "typed_bfs"
            if cur_dec.adaptive_enabled and cur_dec.route == ExecutionRoute.NATIVE_PASSTHROUGH:
                loc_pt, pt_notes = _build_passthrough_locate_result(
                    state, cur_dec, req_mode=req_mode, ready_meta=ready_meta, t0=t0
                )
                return loc_pt, pt_notes, "none"

            if cur_dec.adaptive_enabled and cur_dec.route == ExecutionRoute.EXACT_STRUCTURAL:
                loc_ex, esc_reason, ex_notes = _build_exact_structural_locate_result(
                    state,
                    cur_dec,
                    exec_state,
                    req_mode=req_mode,
                    args=args,
                    session_scope=session_scope,
                    t0=t0,
                )
                local_notes.extend(ex_notes)
                if loc_ex is not None:
                    return loc_ex, local_notes, "none"
                if esc_reason is not None:
                    esc_dec = ctrl.escalate(
                        exec_state,
                        esc_reason,
                        prefer_bug_hybrid=(
                            cur_dec.task_intent != TaskIntent.ARCHITECTURE_UNDERSTANDING
                        ),
                    )
                    if esc_dec is None:
                        loc_fb, fb_notes = _build_passthrough_locate_result(
                            state, cur_dec, req_mode=req_mode, ready_meta=ready_meta, t0=t0
                        )
                        return loc_fb, [*local_notes, *fb_notes], "none"
                    cur_dec = esc_dec

            if cur_dec.adaptive_enabled and cur_dec.route == ExecutionRoute.STRUCTURAL_CONTEXT:
                loc_sc = _build_structural_context_locate_result(
                    state,
                    cur_dec,
                    exec_state,
                    req_mode=req_mode,
                    args=args,
                    safe_paths=safe_paths,
                    principal=principal,
                    session_scope=session_scope,
                    deadline_mono=eff_dl_mono,
                    cancel_event=eff_cancel,
                    t0=t0,
                )
                return loc_sc, local_notes, "typed_bfs"

            eng = state.get_bug_engine()
            loc_eng = eng.locate_input(
                state.authorizer.root,
                d_inp,
                mode=req_mode,
                cache_dir=state.cache_dir,
                route_plan=cur_dec,
                exec_state=exec_state,
                cancel_event=eff_cancel,
                deadline_monotonic=eff_dl_mono,
            )
            state.record_active_ranker(loc_eng.ranking.actual_ranker)
            return loc_eng, local_notes, local_gmode

        for attempt in range(2):
            loc, route_extra_notes, graph_ev_mode = _execute_route_once()
            if loc.ranking.degraded:
                state.metrics.record_degraded_fallback()

            scopes: dict[str, tuple[int, int]] = {}
            outline_entries: list[tuple[str, str, int, int]] = []
            impact_callers: list[tuple[str, str, int]] = []
            already_in_ctx: list[str] = []
            try:
                span_q_parts: list[str] = [args.query, *args.symbols]
                ext_sum = (loc.input_summary or {}).get("extracted")
                if isinstance(ext_sum, dict):
                    for err_d in ext_sum.get("errors", ())[:6]:
                        if isinstance(err_d, dict) and err_d.get("message"):
                            span_q_parts.append(str(err_d["message"]))
                    for c_s in ext_sum.get("causes", ())[:4]:
                        if c_s:
                            span_q_parts.append(str(c_s))
                    for lit_s in ext_sum.get("literals", ())[:8]:
                        if lit_s:
                            span_q_parts.append(str(lit_s))
                    for h_d in ext_sum.get("http", ())[:4]:
                        if isinstance(h_d, dict) and h_d.get("route"):
                            span_q_parts.append(str(h_d["route"]))
                    for rt_s in ext_sum.get("rare_templates", ())[:4]:
                        if rt_s:
                            span_q_parts.append(str(rt_s))
                span_query_text = "\n".join(p for p in span_q_parts if p)
                rem_for_bundle = max(0.05, eff_dl_mono - time.monotonic())
                t_pack = time.perf_counter()
                bundle_syms = tuple(
                    dict.fromkeys([*args.symbols, *decision.evidence.inline_symbols])
                )
                extra_spans, ctx_edges, rel_tests, ev_notes, eof_paths = _build_bug_evidence_bundle(
                    state,
                    loc,
                    pack_pol,
                    span_query_text,
                    time.perf_counter() + rem_for_bundle,
                    scopes,
                    bundle_syms,
                    outline_out=outline_entries,
                    graph_mode=graph_ev_mode,
                    include_tests=args.include_tests,
                    include_docs=args.include_docs,
                    explicit_paths=tuple(safe_paths),
                    session_scope=session_scope,
                    principal_id=principal,
                    force=args.force,
                    impact_callers_out=impact_callers,
                    already_in_ctx_out=already_in_ctx,
                    cancel_event=eff_cancel,
                )
                for rn in route_extra_notes:
                    if rn not in ev_notes:
                        ev_notes.append(rn)
                exec_state.mark_stage(
                    RetrievalStage.EVIDENCE_PACKING,
                    (time.perf_counter() - t_pack) * 1000.0,
                )
                break
            except SnapshotNotFoundError:
                if attempt or time.monotonic() >= eff_dl_mono:
                    raise
        if loc.retrieval_status in ("CANCELLED", "DEADLINE_EXCEEDED"):
            doc_s, raw_s, _ = pack_status_or_error(
                {"workspace_id": state.workspace_id},
                pol,
                status=loc.retrieval_status,
                hint="Retry with sufficient deadline or without cancellation.",
            )
            state.record_route_trace(
                ctrl.build_trace(
                    exec_state,
                    candidate_count=0,
                    final_ranker=loc.ranking.actual_ranker,
                    serialized_bytes=len(raw_s),
                    fallback_reason=loc.ranking.fallback_reason,
                    budget_selected=pack_pol.profile,
                    truncated=True,
                )
            )
            return format_call_tool_result(
                doc_s,
                raw_s,
                output_mode=mode,
                protocol_version=protocol_version,
                wire_format=state.config.wire_format,
            )
        if loc.retrieval_status == "INDEX_NOT_READY":
            doc, raw, _ = pack_status_or_error(
                {}, pol, status="INDEX_NOT_READY", hint="Check index readiness and retry once."
            )
            return format_call_tool_result(
                doc,
                raw,
                output_mode=mode,
                protocol_version=protocol_version,
                wire_format=state.config.wire_format,
            )
        if loc.retrieval_status == "NO_MATCH":
            if "no_reliable_candidate_not_proof_of_none" not in ev_notes:
                ev_notes.append("no_reliable_candidate_not_proof_of_none")
            ev_notes.append("retry_concrete_terms_or_native_search")
        elif (
            loc.retrieval_status == "OK"
            and not (loc.input_summary or {}).get("has_stack_frames")
            and not safe_paths
            and not args.symbols
        ):
            explicit_ids = [
                tok
                for tok in _EXPLICIT_COMPOUND_ID_RE.findall(args.query)
                if ("_" in tok and len(tok) >= 6)
                or len(tok) >= 12
                or sum(1 for ch in tok[1:] if ch.isupper()) >= 2
            ]
            if explicit_ids:
                haystack_parts = [c.path.lower() for c in loc.candidates[:10]]
                for sp_list in extra_spans.values():
                    for sp in sp_list:
                        haystack_parts.append(sp.qualname.lower())
                        haystack_parts.append(sp.text.lower())
                for _op, oq, _os, _oe in outline_entries:
                    haystack_parts.append(oq.lower())
                haystack = "\n".join(haystack_parts)
                if not any(eid.lower() in haystack for eid in explicit_ids):
                    loc = dc_replace(
                        loc,
                        retrieval_status="WEAK_EVIDENCE",
                        evidence_strength="weak",
                    )
                    if "explicit_query_identifiers_unmatched" not in ev_notes:
                        ev_notes.append("explicit_query_identifiers_unmatched")
        import hashlib as _hl_ctx

        ctx_payload = json.dumps(
            {
                "paths": sorted(args.paths),
                "symbols": sorted(args.symbols),
                "routes": sorted(args.routes),
                "stack": _hl_ctx.sha256(args.stack.encode("utf-8", "replace")).hexdigest()[:12]
                if args.stack
                else "",
                "log": _hl_ctx.sha256(args.log.encode("utf-8", "replace")).hexdigest()[:12]
                if args.log
                else "",
                "log_path": args.log_path or "",
                "include_tests": bool(args.include_tests),
                "include_docs": bool(args.include_docs),
                "mode": str(req_mode),
            },
            sort_keys=True,
        )
        ctx_sig = _hl_ctx.sha256(ctx_payload.encode("utf-8")).hexdigest()[:16]
        eff_loc_scope = _effective_session_scope(
            state, session_scope, loc.workspace_id, principal
        )
        if eff_loc_scope and loc.snapshot_id and not args.force:
            from ontograph.retrieval.lexical import tokenize_query_terms

            q_terms_dedup = {
                t.lower() for t in tokenize_query_terms(" ".join((args.query, *args.symbols)))
            }
            is_dup_q, prev_paths = state.expansions.check_repeat_query(
                workspace_id=loc.workspace_id,
                snapshot_id=loc.snapshot_id,
                tool_name="locate_bug",
                query_terms=q_terms_dedup,
                budget_bytes=pack_pol.max_bytes,
                principal_id=principal,
                session_scope=eff_loc_scope,
                context_sig=ctx_sig,
            )
            if is_dup_q and (prev_paths or already_in_ctx):
                novel_extra = {k: v for k, v in extra_spans.items() if k not in prev_paths}
                if len(novel_extra) < len(extra_spans) or already_in_ctx:
                    extra_spans = novel_extra
                    if "repeat_query_already_delivered_spans_omitted" not in ev_notes:
                        ev_notes.append("repeat_query_already_delivered_spans_omitted")
        else:
            q_terms_dedup = set()
        rm_fresh = str(ready_meta.get("freshness") or "verified")
        rm_dirty = int(ready_meta.get("dirty_count", 0) or 0)
        if rm_fresh == "verified" and any("stale" in n.lower() for n in ev_notes):
            rm_fresh = "stale"
        explicit_opt_out_tests = (
            "include_tests" in args.model_fields_set and not args.include_tests
        )
        ver_hint_dict: dict[str, Any] | None = None
        if (
            not explicit_opt_out_tests
            and state.config.wire_format == "markdown"
            and loc.retrieval_status in ("OK", "WEAK_EVIDENCE")
            and loc.snapshot_id
            and (extra_spans or loc.candidates)
            and time.monotonic() < eff_dl_mono
        ):
            try:
                from ontograph.intelligence.verification import build_verification_hints

                snap_vh, _st_vh = state.open_snapshot(
                    check_live=False,
                    session_scope=session_scope,
                )
                try:
                    t_paths_vh = list(extra_spans.keys())[:3] or [
                        c.path for c in loc.candidates[:3]
                    ]
                    t_syms_vh: list[str] = []
                    for sp_l in extra_spans.values():
                        for sp_i in sp_l:
                            if sp_i.qualname and sp_i.qualname not in t_syms_vh:
                                t_syms_vh.append(sp_i.qualname)
                    for es in args.symbols:
                        if es and es not in t_syms_vh:
                            t_syms_vh.append(es)
                    vh_dl = time.perf_counter() + min(
                        0.12, max(0.02, eff_dl_mono - time.monotonic())
                    )
                    vh_obj = build_verification_hints(
                        snap_vh,
                        state.authorizer.root,
                        target_paths=t_paths_vh,
                        target_symbols=t_syms_vh,
                        graph_tests=rel_tests,
                        deadline=vh_dl,
                    )
                    if vh_obj is not None:
                        ver_hint_dict = vh_obj.to_compact_dict()
                finally:
                    snap_vh.close()
            except Exception:
                ver_hint_dict = None

        from ontograph.context_packing.p3_policy import active_p3_policy

        p3_loc = active_p3_policy()
        # JSON escaping (\n, \t, \") and envelope keys inflate intermediate JSON ~25% over
        # rendered Markdown; grant intermediate packing headroom in Markdown mode while
        # cap_bug_markdown_doc and format_call_tool_result still strictly cap final Markdown
        # to pack_pol.max_bytes.
        md_pack_pol = (
            dc_replace(
                pack_pol,
                max_bytes=int(pack_pol.max_bytes * 1.25),
                max_tokens=int(pack_pol.max_tokens * 1.25),
            )
            if (
                state.config.wire_format == "markdown"
                and (p3_loc.causal_evidence or p3_loc.mcp_ergonomics)
                and pack_pol.max_bytes >= 3000
            )
            else pack_pol
        )
        doc, raw, _ = pack_bug_localization(
            loc,
            md_pack_pol,
            extra_spans=extra_spans,
            context_edges=ctx_edges,
            related_tests=rel_tests,
            evidence_notes=ev_notes,
            outline_entries=outline_entries,
            impact_callers=impact_callers,
            already_in_context=already_in_ctx,
            freshness=rm_fresh,
            dirty_count=rm_dirty,
            verification_hint=ver_hint_dict,
        )
        if state.config.wire_format == "markdown":
            from ontograph.context_packing.markdown_renderer import (
                MAX_INLINE_MARKDOWN_BYTES,
                cap_bug_markdown_doc,
            )

            pre_cont_reserve = (
                320 if (p3_loc.mcp_ergonomics and pack_pol.max_bytes >= 3000) else 0
            )
            doc, _pre_md = cap_bug_markdown_doc(
                doc,
                omit_tests=explicit_opt_out_tests,
                edit_ready=True,
                line_numbers=True,
                max_bytes=max(
                    1200, min(MAX_INLINE_MARKDOWN_BYTES, pack_pol.max_bytes) - pre_cont_reserve
                ),
            )
        cand_sha = {c.path: c.sha256 for c in loc.candidates}
        delivered: dict[str, tuple[int, int]] = {}
        delivered_complete: dict[str, bool] = {}
        delivered_folded: set[str] = set()
        packed_paths = list(doc.get("paths", []))
        delivered_syms: list[tuple[str, str, int, int, str]] = []
        for it in doc.get("items", []):
            if (
                isinstance(it, dict)
                and it.get("ex")
                and isinstance(it.get("p"), int)
                and 0 <= it["p"] < len(packed_paths)
                and isinstance(it.get("ls"), int)
                and isinstance(it.get("le"), int)
            ):
                p_str = str(packed_paths[it["p"]])
                delivered[p_str] = (int(it["ls"]), int(it["le"]))
                delivered_complete[p_str] = bool(it.get("complete"))
                if it.get("folded") or it.get("compacted"):
                    delivered_folded.add(p_str)
                elif it.get("complete") or it.get("whole"):
                    prim_sp_list = extra_spans.get(p_str)
                    prim_q = prim_sp_list[0].qualname if prim_sp_list else ""
                    if prim_q:
                        delivered_syms.append(
                            (p_str, prim_q, int(it["ls"]), int(it["le"]), cand_sha.get(p_str, ""))
                        )
                for sp_it in it.get("spans", ()):
                    if (
                        isinstance(sp_it, dict)
                        and not sp_it.get("folded")
                        and not sp_it.get("compacted")
                        and sp_it.get("complete")
                        and sp_it.get("sym")
                        and isinstance(sp_it.get("ls"), int)
                        and isinstance(sp_it.get("le"), int)
                    ):
                        delivered_syms.append(
                            (
                                p_str,
                                str(sp_it["sym"]),
                                int(sp_it["ls"]),
                                int(sp_it["le"]),
                                cand_sha.get(p_str, ""),
                            )
                        )

        from ontograph.retrieval.source_classifier import is_test_path as _is_test_cont

        fam_id = state.expansions.new_family_id()
        entries: list[tuple[str, str, str, dict[str, Any] | None]] = []
        entry_meta_rows: list[dict[str, Any]] = []
        win_span = 79 if p3_loc.mcp_ergonomics else 39
        cand_lim_cont = 6 if p3_loc.mcp_ergonomics else 4
        anc_paths_cont = {c.path for c in loc.candidates if c.is_direct_anchor}
        for path in dict.fromkeys([*scopes, *[c.path for c in loc.candidates[:cand_lim_cont]]]):
            if not path or is_secret_relative_path(path):
                continue
            if (
                (explicit_opt_out_tests or not args.include_tests)
                and _is_test_cont(path)
                and path not in anc_paths_cont
            ):
                continue
            start, end = scopes.get(path, (1, 1 + win_span))
            prim_span = extra_spans.get(path, [None])[0]
            sym_nm = prim_span.qualname if prim_span is not None and prim_span.qualname else ""
            reason_lbl = "unexpanded ranked file"
            if path in delivered:
                first, last = delivered[path]
                if path in delivered_folded:
                    fold_span = 119 if p3_loc.mcp_ergonomics else 79
                    meta_f = {"line_start": first, "line_end": min(first + fold_span, last)}
                    entries.append(("source_excerpt", path, f"folded:{path}", meta_f))
                    entry_meta_rows.append(
                        {
                            "k": "src",
                            "p": path,
                            "l": [meta_f["line_start"], meta_f["line_end"]],
                            **({"sym": sym_nm[:48]} if sym_nm else {}),
                            "r": "unfold omitted lines",
                        }
                    )
                    continue
                if (
                    path in eof_paths
                    and first == 1
                    and prim_span is not None
                    and last == prim_span.line_end
                ):
                    continue
                if first > start:
                    start, end = max(start, first - (win_span + 1)), first - 1
                    reason_lbl = "earlier lines"
                elif last < end:
                    start = last + 1
                    reason_lbl = "remaining lines"
                elif delivered_complete.get(path):
                    continue
                else:
                    start, end = last + 1, last + (40 if p3_loc.mcp_ergonomics else 12)
                    reason_lbl = "following lines"
            req_le = min(start + win_span, end) if end >= start else start + win_span
            meta = {"line_start": start, "line_end": req_le}
            entries.append(("source_excerpt", path, f"suspect:{path}", meta))
            entry_meta_rows.append(
                {
                    "k": "src",
                    "p": path,
                    "l": [start, req_le],
                    **({"sym": sym_nm[:48]} if sym_nm else {}),
                    "r": reason_lbl,
                }
            )
        if isinstance(loc.input_summary, dict) and (
            loc.input_summary.get("is_bug_diagnostic") or not entries
        ):
            entries.append(
                (
                    "diagnostic_evidence",
                    "diag:0",
                    "diagnostic summary",
                    {"evidence": loc.input_summary},
                )
            )
            entry_meta_rows.append(
                {"k": "diag", "p": "diagnostic", "r": "parsed diagnostic summary"}
            )
        entries = entries[:8]
        entry_meta_rows = entry_meta_rows[:8]
        cont = (
            state.register_handles(
                workspace_id=loc.workspace_id,
                generation=loc.generation,
                snapshot_id=loc.snapshot_id,
                principal_id=principal,
                entries=entries,
                family_id=fam_id,
            )
            if loc.snapshot_id
            else []
        )
        cont_meta_loc: list[dict[str, Any]] | None = None
        if p3_loc.mcp_ergonomics and cont and len(cont) == len(entry_meta_rows):
            cont_meta_loc = [
                {"h": tok, **row} for tok, row in zip(cont, entry_meta_rows, strict=False)
            ]

        if eff_loc_scope and loc.snapshot_id and loc.generation > 0:
            state.pin_session_generation(
                session_scope, generation=loc.generation, snapshot_id=loc.snapshot_id
            )
        cont_pack_pol = (
            dc_replace(
                md_pack_pol,
                max_bytes=md_pack_pol.max_bytes + 1200,
                max_tokens=md_pack_pol.max_tokens + 320,
            )
            if (state.config.wire_format == "markdown" and p3_loc.mcp_ergonomics)
            else md_pack_pol
        )
        doc, raw = _attach_continuation(doc, raw, cont, cont_pack_pol, cont_meta=cont_meta_loc)
        res_tool = format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            wire_format=state.config.wire_format,
            omit_tests=explicit_opt_out_tests,
            max_bytes=pack_pol.max_bytes,
        )
        loc_final_txt = (
            str(getattr(res_tool.content[0], "text", ""))
            if (res_tool.content and state.config.wire_format == "markdown")
            else None
        )
        record_packed_delivery(
            state.expansions,
            doc,
            raw,
            workspace_id=loc.workspace_id,
            snapshot_id=loc.snapshot_id,
            principal_id=principal,
            family_id=fam_id,
            mirror_default_scope=False,
            path_sha=cand_sha,
            eof_paths=eof_paths,
            session_scope=eff_loc_scope,
            ledger_session_scope=session_scope if eff_loc_scope else "",
            delivered_symbols=delivered_syms,
            session_ledger=state.session_ledger,
            workspace_root=state.authorizer.root,
            snapshot_gen=loc.generation,
            final_rendered_text=loc_final_txt,
        )
        if eff_loc_scope and loc.snapshot_id and q_terms_dedup:
            complete_delivered_paths = {
                p for p, is_c in delivered_complete.items() if is_c and p not in delivered_folded
            }
            if complete_delivered_paths:
                state.expansions.record_query_delivery(
                    workspace_id=loc.workspace_id,
                    snapshot_id=loc.snapshot_id,
                    tool_name="locate_bug",
                    query_terms=q_terms_dedup,
                    budget_bytes=pack_pol.max_bytes,
                    delivered_paths=complete_delivered_paths,
                    principal_id=principal,
                    session_scope=eff_loc_scope,
                    context_sig=ctx_sig,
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
        deliv_b = (
            len(str(getattr(res_tool.content[0], "text", "")).encode("utf-8", "replace"))
            if res_tool.content
            else len(raw)
        )
        route_trace = ctrl.build_trace(
            exec_state,
            candidate_count=len(loc.candidates),
            final_ranker=loc.ranking.actual_ranker,
            serialized_bytes=deliv_b,
            fallback_reason=loc.ranking.fallback_reason,
            budget_selected=pack_pol.profile,
            truncated=bool(doc.get("trunc")),
        )
        state.record_route_trace(route_trace)
        log_event(
            state.logger,
            logging.INFO,
            "adaptive.route",
            route=route_trace.final_route.value,
            initial=route_trace.initial_route.value,
            reason=route_trace.reason_code,
            adaptive=route_trace.adaptive_enabled,
            escalations=len(route_trace.escalations),
            cands=route_trace.candidate_count,
            ranker=route_trace.final_ranker,
            bytes=deliv_b,
            budget=route_trace.budget_selected,
        )
        in_sum = loc.input_summary if isinstance(loc.input_summary, dict) else {}
        inline_log_b = int(in_sum.get("inline_log_utf8_bytes", 0) or 0)
        log_file_b = int(in_sum.get("log_file_bytes", 0) or 0)
        # Observed local bytes only (never fabricate candidate_count * 4096 or inline log savings).
        dup_n = len(already_in_ctx)
        log_rem_b = max(0, log_file_b - deliv_b) if log_file_b > 0 else 0
        state.roi.record(
            bytes_delivered=deliv_b,
            original_output_bytes=deliv_b + log_rem_b,
            bytes_removed=log_rem_b,
            source_spans_omitted=dup_n,
            duplicate_evidence_avoided=dup_n,
            dedup_hit=bool(already_in_ctx),
            log_bytes_distilled=inline_log_b + log_file_b,
        )
        return res_tool
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            is_error=True,
            wire_format=state.config.wire_format,
        )


def handle_find_symbol(
    state: MCPAppState,
    args: FindSymbolArgs,
    *,
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
    session_scope: str = "",
    max_bytes_override: int | None = None,
    resolved_target_out: list[str] | None = None,
) -> CallToolResult:
    t0 = time.perf_counter()
    pol = state.budget_policy(args.budget)
    if max_bytes_override is not None:
        from ontograph.context_packing.budget import resolve_budget_policy

        pol = resolve_budget_policy(
            args.budget if args.budget is not None else state.config.default_budget,
            max_bytes=min(pol.max_bytes, max(600, int(max_bytes_override))),
        )
    mode = output_mode or state.config.output_mode
    try:
        safe_hint: str | None = None
        if args.path_hint:
            hint_norm, _hint_is_dir = state.authorizer.validate_relative_path_hint(args.path_hint)
            safe_hint = hint_norm or None

        # Reversible OntoGraph V3 inspect_symbol route (inherited MRO + budgeted class index).
        from ontograph.v3 import V3Config, active_v3_config

        v3_cfg_s = active_v3_config()
        if state.config.v3_engine or v3_cfg_s.v3_engine:
            from ontograph.snapshots import pin_snapshot
            from ontograph.v3.engine import run_v3_inspect_symbol

            principal_v3 = _authorize_caller(state, state.workspace_id)
            with pin_snapshot(state.authorizer.root, cache_dir=state.cache_dir) as snap_v3s:
                ins_out = run_v3_inspect_symbol(
                    snap_v3s,
                    symbol=args.resolved_symbol,
                    path_hint=safe_hint,
                    max_bytes=pol.max_bytes,
                    config=v3_cfg_s if v3_cfg_s.v3_engine else V3Config(v3_engine=True),
                )
                ins_md, _minted_ins = _mint_v3_expansion_handles(
                    state,
                    workspace_id=state.workspace_id,
                    generation=snap_v3s.generation,
                    snapshot_id=snap_v3s.snapshot_id,
                    principal_id=principal_v3,
                    candidates=ins_out.expansion_candidates,
                    markdown=ins_out.markdown,
                )
                ins_out.markdown = ins_md
                eff_v3_s_scope = _effective_session_scope(
                    state, session_scope, state.workspace_id, principal_v3
                )
                if eff_v3_s_scope:
                    for dsp in ins_out.delivered_spans:
                        if dsp.verified_complete and not dsp.stale and not dsp.redacted:
                            state.expansions.record_delivered_symbol_span(
                                workspace_id=state.workspace_id,
                                snapshot_id=snap_v3s.snapshot_id,
                                path=dsp.file_path,
                                qualname=dsp.symbol_qualname,
                                line_start=dsp.line_start,
                                line_end=dsp.line_end,
                                content_sha256=dsp.file_sha256,
                                principal_id=principal_v3,
                                session_scope=eff_v3_s_scope,
                            )
            if resolved_target_out is not None and ins_out.matches:
                resolved_target_out.append(ins_out.matches[0].qualname)
            use_struct_s = mode == "structured" and state.config.wire_format != "markdown"
            if use_struct_s:
                return CallToolResult(
                    content=[],
                    structured_content={
                        "type": "symbol_lookup",
                        "engine": "v3",
                        "status": ins_out.status,
                        "stale_detected": ins_out.stale_detected,
                        "markdown": ins_out.markdown,
                        "matches": [
                            {
                                "path": m.file_path,
                                "qualname": m.qualname,
                                "line_start": m.line_start,
                                "line_end": m.line_end,
                            }
                            for m in ins_out.matches
                        ],
                    },
                    is_error=False,
                )
            return CallToolResult(
                content=[TextContent(type="text", text=ins_out.markdown)],
                structured_content=None,
                is_error=False,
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
        eff_sym_scope = _effective_session_scope(
            state, session_scope, res.workspace_id, principal
        )
        fam_id = state.expansions.new_family_id()
        match_excerpts: dict[int, EvidenceSpan] = {}
        match_methods: dict[int, list[dict[str, Any]]] = {}
        match_handles: dict[int, dict[str, str]] = {}
        already_delivered_ids: set[int] = set()
        sym_shas: dict[str, str] = {}
        cont: list[str] = []

        if res.snapshot_id and res.matches:
            from ontograph.context_packing.excerpts import clip_lines_preserving_boundaries
            from ontograph.context_packing.p3_policy import active_p3_policy
            from ontograph.context_packing.selection import _CONTAINER_SUBTYPES
            from ontograph.graph.ontology import NodeKind
            from ontograph.graph.traversal import neighbors_for_node
            from ontograph.intelligence.symbols import SEMANTIC_DEPENDENCY_RELATIONS
            from ontograph.retrieval.source_classifier import SourceCategory, classify_source_path

            p3_fs = active_p3_policy()
            inline_target: Any | None = None
            if len(res.matches) == 1 and not res.ambiguous:
                inline_target = res.matches[0]
            elif p3_fs.symbol_correctness and len(res.matches) > 1:
                # If exactly one executable production implementation exists alongside
                # tests/generated/fixtures/mocks, inline that unique production body while
                # still listing all matches honestly for transparency.
                prod_exec = [
                    m
                    for m in res.matches
                    if m.file_path
                    and classify_source_path(m.file_path) == SourceCategory.PRODUCTION
                    and m.subtype.lower()
                    in ("function", "method", "async_function", "constructor")
                ]
                prod_any = [
                    m
                    for m in res.matches
                    if m.file_path
                    and classify_source_path(m.file_path) == SourceCategory.PRODUCTION
                ]
                if len(prod_exec) == 1 and len(prod_any) == 1:
                    inline_target = prod_exec[0]
            if resolved_target_out is not None:
                tgt_m = inline_target or (res.matches[0] if len(res.matches) == 1 else None)
                if tgt_m is None and safe_hint and res.matches:
                    tgt_m = res.matches[0]
                if tgt_m is not None and tgt_m.symbol_key:
                    resolved_target_out.append(str(tgt_m.symbol_key))

            if inline_target is not None:
                m0 = inline_target
                if (
                    m0.file_path
                    and not is_secret_relative_path(m0.file_path)
                    and m0.line_start >= 1
                    and m0.line_end >= m0.line_start
                ):
                    require_visible_source(state.authorizer.root, m0.file_path)
                    snap_s_chk, _ = state.open_snapshot(check_live=False)
                    m0_sha = ""
                    try:
                        if snap_s_chk.snapshot_id == res.snapshot_id:
                            sha_r = snap_s_chk.conn.execute(
                                "SELECT sha256 FROM files WHERE path = ?", (m0.file_path,)
                            ).fetchone()
                            if sha_r and sha_r[0]:
                                m0_sha = str(sha_r[0])
                    finally:
                        snap_s_chk.close()
                    from ontograph.intelligence.session_ledger import verify_file_freshness

                    ok_m0_l, live_m0_sha, _ = verify_file_freshness(
                        state.authorizer.root, m0.file_path
                    )
                    m0_live_fresh = bool(ok_m0_l and m0_sha and live_m0_sha == m0_sha)
                    m0_disk_stale = bool(m0_sha and not m0_live_fresh)
                    if not m0_live_fresh:
                        state.session_ledger.invalidate_path(
                            res.workspace_id, m0.file_path, mark_recently_edited=False
                        )
                        state.expansions.invalidate_path(res.workspace_id, m0.file_path)
                    if m0_disk_stale:
                        stale_note = "source_changed_on_disk_refresh_needed"
                        new_notes = (
                            res.coverage_notes
                            if stale_note in res.coverage_notes
                            else (*res.coverage_notes, stale_note)
                        )
                        res = dc_replace(res, freshness="stale", coverage_notes=new_notes)
                    if (
                        not args.force
                        and eff_sym_scope
                        and m0_live_fresh
                        and state.expansions.is_symbol_delivered(
                            workspace_id=res.workspace_id,
                            snapshot_id=res.snapshot_id,
                            path=m0.file_path,
                            qualname=m0.qualname,
                            content_sha256=m0_sha,
                            line_start=m0.line_start,
                            line_end=m0.line_end,
                            principal_id=principal,
                            session_scope=eff_sym_scope,
                        )
                        is not None
                    ):
                        already_delivered_ids.add(m0.node_id)
                    else:
                        snap_s, _ = state.open_snapshot(check_live=False)
                        try:
                            if snap_s.snapshot_id == res.snapshot_id:
                                span_len = m0.line_end - m0.line_start + 1
                                if m0.subtype.lower() in _CONTAINER_SUBTYPES and span_len > 40:
                                    mrows = snap_s.conn.execute(
                                        "SELECT n.qualname, n.short_name, n.subtype, "
                                        "n.line_start, n.line_end FROM files f "
                                        "JOIN nodes n ON n.file_id = f.file_id "
                                        "WHERE f.path = ? AND n.kind = ? AND n.line_start > ? "
                                        "AND n.line_end <= ? ORDER BY n.line_start ASC LIMIT 16",
                                        (
                                            m0.file_path,
                                            int(NodeKind.SYMBOL),
                                            m0.line_start,
                                            m0.line_end,
                                        ),
                                    ).fetchall()
                                    if mrows:
                                        match_methods[m0.node_id] = [
                                            {
                                                "q": str(mr[1] or mr[0]),
                                                "k": str(mr[2]),
                                                "l": [int(mr[3]), int(mr[4])],
                                            }
                                            for mr in mrows
                                        ]
                                else:
                                    sl = snap_s.read_source(
                                        m0.file_path,
                                        line_start=m0.line_start,
                                        line_end=m0.line_end,
                                    )
                                    raw_lines = (sl.text or "").splitlines()
                                    if raw_lines:
                                        sym_shas[m0.file_path] = sl.sha256
                                        sym_ceiling = (
                                            (4200 if pol.max_bytes >= 8000 else 3400)
                                            if p3_fs.mcp_ergonomics
                                            else 2400
                                        )
                                        ex_cap = min(sym_ceiling, max(256, pol.max_bytes - 450))
                                        c_ls, c_le, c_txt, c_red, c_cut, c_inc = (
                                            clip_lines_preserving_boundaries(
                                                raw_lines, 1, len(raw_lines), ex_cap
                                            )
                                        )
                                        if c_txt:
                                            match_excerpts[m0.node_id] = EvidenceSpan(
                                                path=m0.file_path,
                                                symbol_id=m0.node_id,
                                                snapshot_id=res.snapshot_id,
                                                content_sha256=sl.sha256,
                                                qualname=m0.qualname,
                                                kind=m0.subtype,
                                                line_start=m0.line_start + c_ls - 1,
                                                line_end=m0.line_start + c_le - 1,
                                                text=c_txt,
                                                complete=(
                                                    not c_cut
                                                    and not c_inc
                                                    and not m0_disk_stale
                                                ),
                                                partial=c_cut or c_inc or m0_disk_stale,
                                                redacted=c_red,
                                                incomplete_line=c_inc,
                                            )
                        finally:
                            snap_s.close()

            snap_nb: Any | None = None
            if p3_fs.mcp_ergonomics:
                try:
                    snap_nb, _ = state.open_snapshot(check_live=False)
                except Exception:
                    snap_nb = None
            try:
                cont_meta_fs: list[dict[str, Any]] = []
                sym_win_step = 119 if p3_fs.mcp_ergonomics else 39
                for m in res.matches[:4]:
                    if m.file_path and is_secret_relative_path(m.file_path):
                        continue
                    mh: dict[str, str] = {}
                    has_neighbors = True
                    if (
                        state.config.wire_format == "markdown"
                        and p3_fs.mcp_ergonomics
                        and snap_nb is not None
                        and snap_nb.snapshot_id == res.snapshot_id
                        and snap_nb.graph is not None
                    ):
                        try:
                            nbr_probe = neighbors_for_node(
                                snap_nb.graph,
                                int(m.node_id),
                                direction="both",
                                relations=set(SEMANTIC_DEPENDENCY_RELATIONS),
                                limit=1,
                            )
                            has_neighbors = bool(nbr_probe)
                        except Exception:
                            has_neighbors = True
                    if m.symbol_key and has_neighbors:
                        ref_toks = state.register_handles(
                            workspace_id=res.workspace_id,
                            generation=res.generation,
                            snapshot_id=res.snapshot_id,
                            principal_id=principal,
                            entries=[
                                ("symbol_neighbors", m.symbol_key, f"neighbors:{m.qualname}", None)
                            ],
                            family_id=fam_id,
                        )
                        if ref_toks:
                            mh["refs_exp"] = ref_toks[0]
                            cont.append(ref_toks[0])
                            cont_meta_fs.append(
                                {
                                    "h": ref_toks[0],
                                    "k": "deps",
                                    "p": m.file_path or "",
                                    "sym": m.qualname[:48],
                                    "r": "callers/callees",
                                }
                            )
                    sp_del = match_excerpts.get(m.node_id)
                    need_src = (
                        m.file_path is not None
                        and m.node_id not in already_delivered_ids
                        and (sp_del is None or not sp_del.complete)
                    )
                    if need_src and m.file_path is not None:
                        if sp_del is not None and sp_del.line_end < m.line_end:
                            s_ls = sp_del.line_end + 1
                            s_le = min(m.line_end, s_ls + sym_win_step)
                        else:
                            s_ls = max(1, m.line_start)
                            s_le = max(
                                s_ls,
                                min(m.line_end or (s_ls + sym_win_step), s_ls + sym_win_step),
                            )
                        src_toks = state.register_handles(
                            workspace_id=res.workspace_id,
                            generation=res.generation,
                            snapshot_id=res.snapshot_id,
                            principal_id=principal,
                            entries=[
                                (
                                    "source_excerpt",
                                    m.file_path,
                                    f"source:{m.qualname}",
                                    {"line_start": s_ls, "line_end": s_le},
                                )
                            ],
                            family_id=fam_id,
                        )
                        if src_toks:
                            mh["src_exp"] = src_toks[0]
                            cont_meta_fs.append(
                                {
                                    "h": src_toks[0],
                                    "k": "src",
                                    "p": m.file_path,
                                    "l": [s_ls, s_le],
                                    "sym": m.qualname[:48],
                                    "r": (
                                        "remaining body"
                                        if sp_del is not None
                                        else "definition body"
                                    ),
                                }
                            )
                    if mh:
                        match_handles[m.node_id] = mh
            finally:
                if snap_nb is not None:
                    snap_nb.close()

        doc, raw, _ = pack_symbol_lookup(
            res,
            pol,
            match_excerpts=match_excerpts,
            match_methods=match_methods,
            match_handles=match_handles,
            already_delivered_ids=already_delivered_ids,
        )
        doc, raw = _attach_continuation(
            doc,
            raw,
            cont,
            pol,
            cont_meta=cont_meta_fs if (res.snapshot_id and res.matches and cont) else None,
        )
        res_fs = format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            wire_format=state.config.wire_format,
            max_bytes=pol.max_bytes,
        )
        fs_final_txt = (
            str(getattr(res_fs.content[0], "text", ""))
            if (res_fs.content and state.config.wire_format == "markdown")
            else None
        )
        if res.snapshot_id:
            record_packed_delivery(
                state.expansions,
                doc,
                raw,
                workspace_id=res.workspace_id,
                snapshot_id=res.snapshot_id,
                principal_id=principal,
                family_id=fam_id,
                mirror_default_scope=False,
                path_sha=sym_shas,
                symbols=[
                    m.symbol_key for m in res.matches[: len(doc.get("matches", ()))] if m.symbol_key
                ],
                session_scope=eff_sym_scope,
                ledger_session_scope=session_scope if eff_sym_scope else "",
                session_ledger=state.session_ledger,
                workspace_root=state.authorizer.root,
                snapshot_gen=res.generation,
                final_rendered_text=fs_final_txt,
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
        deliv_fs = (
            len(str(getattr(res_fs.content[0], "text", "")).encode("utf-8", "replace"))
            if res_fs.content
            else len(raw)
        )
        dup_fs = len(already_delivered_ids)
        state.roi.record(
            bytes_delivered=deliv_fs,
            original_output_bytes=deliv_fs,
            source_spans_omitted=dup_fs,
            duplicate_evidence_avoided=dup_fs,
            dedup_hit=bool(already_delivered_ids),
        )
        return res_fs
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            is_error=True,
            wire_format=state.config.wire_format,
        )


def handle_trace_dependencies(
    state: MCPAppState,
    args: TraceDependenciesArgs,
    *,
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
    session_scope: str = "",
    max_bytes_override: int | None = None,
) -> CallToolResult:
    t0 = time.perf_counter()
    pol = state.budget_policy(args.budget)
    if max_bytes_override is not None:
        from ontograph.context_packing.budget import resolve_budget_policy

        pol = resolve_budget_policy(
            args.budget if args.budget is not None else state.config.default_budget,
            max_bytes=min(pol.max_bytes, max(512, int(max_bytes_override))),
        )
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
            fam_id = state.expansions.new_family_id()
            cont = (
                state.register_handles(
                    workspace_id=imp.workspace_id,
                    generation=imp.generation,
                    snapshot_id=imp.snapshot_id,
                    principal_id=principal,
                    entries=entries,
                    family_id=fam_id,
                )
                if imp.snapshot_id
                else []
            )
            doc, raw, _ = pack_change_impact(imp, pol)
            doc, raw = _attach_continuation(doc, raw, cont, pol)
            if imp.snapshot_id:
                record_packed_delivery(
                    state.expansions,
                    doc,
                    raw,
                    workspace_id=imp.workspace_id,
                    snapshot_id=imp.snapshot_id,
                    principal_id=principal,
                    family_id=fam_id,
                )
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
            fam_id = state.expansions.new_family_id()
            all_edges_sent = False
            eff_td_scope = _effective_session_scope(
                state, session_scope, tr.workspace_id, principal
            )
            if eff_td_scope and tr.snapshot_id and tr.edges:
                seen_e = state.expansions.get_scope_edges(
                    workspace_id=tr.workspace_id,
                    snapshot_id=tr.snapshot_id,
                    principal_id=principal,
                    session_scope=eff_td_scope,
                )
                if seen_e:
                    novel_edges = tuple(
                        e
                        for e in tr.edges
                        if (
                            f"{e.src_symbol}@{e.src_path or ''}:{e.relation}:"
                            f"{e.dst_symbol}@{e.dst_path or ''}"
                        )
                        not in seen_e
                        and f"{e.src_symbol}:{e.relation}:{e.dst_symbol}" not in seen_e
                    )
                    if not novel_edges:
                        all_edges_sent = True
                        tr = dc_replace(tr, edges=())
                    elif len(novel_edges) < len(tr.edges):
                        tr = dc_replace(tr, edges=novel_edges)
            doc, raw, _ = pack_dependency_trace(
                tr, pol, all_edges_already_sent=all_edges_sent
            )
            from ontograph.context_packing.p3_policy import active_p3_policy

            p3_td = active_p3_policy()
            packed_edge_n = len(doc.get("edges", ())) if isinstance(doc.get("edges"), list) else 0
            need_dep_cont = (
                bool(tr.truncated or len(tr.edges) > packed_edge_n)
                if p3_td.mcp_ergonomics
                else True
            )
            edge_meta: dict[str, Any] | None = (
                {"relations": [r.name for r in rels]} if rels else None
            )
            edge_entries: list[tuple[str, str, str, dict[str, Any] | None]] = (
                [
                    ("dependency_edges", str(sm["symbol_key"]), "extra edges", edge_meta)
                    for sm in tr.seed_matches[:1]
                    if sm.get("symbol_key")
                    and not (sm.get("file_path") and is_secret_relative_path(str(sm["file_path"])))
                ]
                if need_dep_cont
                else []
            )
            cont = (
                state.register_handles(
                    workspace_id=tr.workspace_id,
                    generation=tr.generation,
                    snapshot_id=tr.snapshot_id,
                    principal_id=principal,
                    entries=edge_entries,
                    family_id=fam_id,
                )
                if (tr.snapshot_id and edge_entries)
                else []
            )
            cont_meta_td = (
                [
                    {
                        "h": cont[0],
                        "k": "deps",
                        "p": str(tr.seed_matches[0].get("file_path") or ""),
                        "sym": str(tr.seed_matches[0].get("qualname") or target)[:48],
                        "r": "more dependency edges",
                    }
                ]
                if (p3_td.mcp_ergonomics and cont and tr.seed_matches)
                else None
            )
            doc, raw = _attach_continuation(doc, raw, cont, pol, cont_meta=cont_meta_td)

        log_event(
            state.logger,
            logging.INFO,
            "tool.trace_dependencies",
            mode=args.mode,
            status=doc.get("st"),
            bytes=len(raw),
            ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
        res_td = format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            wire_format=state.config.wire_format,
            max_bytes=pol.max_bytes,
        )
        if args.mode != "impact" and tr.snapshot_id:
            td_final_txt = (
                str(getattr(res_td.content[0], "text", ""))
                if (res_td.content and state.config.wire_format == "markdown")
                else None
            )
            record_packed_delivery(
                state.expansions,
                doc,
                raw,
                workspace_id=tr.workspace_id,
                snapshot_id=tr.snapshot_id,
                principal_id=principal,
                family_id=fam_id,
                mirror_default_scope=False,
                session_scope=eff_td_scope,
                ledger_session_scope=session_scope if eff_td_scope else "",
                session_ledger=state.session_ledger,
                workspace_root=state.authorizer.root,
                snapshot_gen=tr.generation,
                final_rendered_text=td_final_txt,
            )
        deliv_td = (
            len(str(getattr(res_td.content[0], "text", "")).encode("utf-8", "replace"))
            if res_td.content
            else len(raw)
        )
        dup_td = 1 if doc.get("already_sent") else 0
        state.roi.record(
            bytes_delivered=deliv_td,
            original_output_bytes=deliv_td,
            duplicate_evidence_avoided=dup_td,
            dedup_hit=bool(dup_td),
        )
        return res_td
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            is_error=True,
            wire_format=state.config.wire_format,
        )


def handle_expand_context(
    state: MCPAppState,
    args: ExpandContextArgs,
    *,
    isolate_handle: bool = False,
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
    session_scope: str = "",
    max_bytes_override: int | None = None,
) -> CallToolResult:
    t0 = time.perf_counter()
    pol = state.budget_policy(args.budget)
    if max_bytes_override is not None:
        from ontograph.context_packing.budget import resolve_budget_policy

        pol = resolve_budget_policy(
            args.budget if args.budget is not None else state.config.default_budget,
            max_bytes=min(pol.max_bytes, max(600, int(max_bytes_override))),
        )
    mode = output_mode or state.config.output_mode
    try:
        principal: str | None = None
        snap, status = state.open_snapshot(check_live=False)
        try:
            ws_id = str(status["workspace_id"])
            principal = _authorize_caller(state, ws_id)
            direct_res = _expand_direct_workspace_range(
                state,
                snap,
                raw_ref=args.resolved_handle,
                workspace_id=ws_id,
                explicit_start=args.line_start,
                explicit_end=args.line_end,
                max_bytes=pol.max_bytes,
                t0=t0,
            )
            if direct_res is not None:
                res = direct_res
            else:
                res = state.expansions.expand(
                    snap,
                    token=args.resolved_handle,
                    workspace_id=ws_id,
                    principal_id=principal,
                    line_start=args.line_start,
                    line_end=args.line_end,
                    max_items=args.max_items,
                    force=args.force,
                    record_sent=False,
                    isolate_handle=isolate_handle,
                )
        finally:
            snap.close()
        fam_id = state.expansions.handle_family_id(args.resolved_handle)
        doc, raw, _ = pack_expansion_result(res, pol)
        eff_exp_scope = _effective_session_scope(
            state, session_scope, res.workspace_id, principal
        )
        is_err = res.status in ("INVALID_HANDLE", "STALE_HANDLE", "BUDGET_EXCEEDED")
        res_ex = format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            is_error=is_err,
            wire_format=state.config.wire_format,
            max_bytes=pol.max_bytes,
        )
        exp_final_txt = (
            str(getattr(res_ex.content[0], "text", ""))
            if (res_ex.content and state.config.wire_format == "markdown")
            else None
        )
        record_packed_delivery(
            state.expansions,
            doc,
            raw,
            workspace_id=res.workspace_id,
            snapshot_id=res.snapshot_id,
            principal_id=principal,
            family_id=fam_id or None,
            mirror_default_scope=False,
            is_expansion=True,
            sent_path_override=args.handle if isolate_handle else None,
            session_scope=eff_exp_scope,
            ledger_session_scope=session_scope if eff_exp_scope else "",
            session_ledger=state.session_ledger,
            workspace_root=state.authorizer.root,
            snapshot_gen=res.generation,
            final_rendered_text=exp_final_txt,
        )
        log_event(
            state.logger,
            logging.INFO,
            "tool.expand_context",
            status=res.status,
            kind=res.target_kind,
            bytes=len(raw),
            ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
        if not is_err:
            deliv_ex = (
                len(str(getattr(res_ex.content[0], "text", "")).encode("utf-8", "replace"))
                if res_ex.content
                else len(raw)
            )
            was_dedup = bool(
                isinstance(doc.get("data"), dict) and doc["data"].get("already_sent")
            )
            state.roi.record(
                bytes_delivered=deliv_ex,
                original_output_bytes=deliv_ex,
                duplicate_evidence_avoided=1 if was_dedup else 0,
                dedup_hit=was_dedup,
            )
        return res_ex
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            is_error=True,
            wire_format=state.config.wire_format,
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
        from ontograph.inference.gnn_ranker import resolve_gnn_backend

        gnn_backend = resolve_gnn_backend()
        lgb_pkg = _present("lightgbm")
        gnn_rt = (
            (_present("numpy") and _present("scipy"))
            if gnn_backend == "numpy"
            else _present("torch")
        )
        torch_pkg = gnn_rt if gnn_backend == "torch" else _present("torch")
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

        active_ranker = state.last_active_ranker
        gnn_missing_lbl = "torch" if gnn_backend == "torch" else "numpy_or_scipy"
        rankers_out = {
            "light": {
                "runtime_available": True,
                "bundle_available": False,
                "bundle_verified": True,
                "loaded": True,
                "available": True,
                "active": active_ranker == "light_c1",
                "reason": None,
            },
            "fast": _check_ranker("fast", lgb_pkg, "lightgbm"),
            "graph": _check_ranker("graph", gnn_rt, gnn_missing_lbl),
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
        with_caps["roi"] = state.roi.snapshot().to_dict()
        cap_doc, cap_raw, _cap_t, fits = finalize_with_accounting(with_caps, pol)
        if fits:
            doc, raw = cap_doc, cap_raw
        else:
            no_roi = {k: v for k, v in with_caps.items() if k != "roi"}
            cap_doc_r, cap_raw_r, _cap_tr, fits_r = finalize_with_accounting(no_roi, pol)
            if fits_r:
                doc, raw = cap_doc_r, cap_raw_r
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
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            wire_format=state.config.wire_format,
        )
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            is_error=True,
            wire_format=state.config.wire_format,
        )


def handle_file_skeleton(
    state: MCPAppState,
    targets: list[str],
    *,
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
    budget: str | int | None = None,
) -> CallToolResult:
    pol = state.budget_policy(budget)
    mode = output_mode or state.config.output_mode
    try:
        _authorize_caller(state, state.workspace_id)
        safe_targets = _filter_paths(state, targets)
        snap, _st = state.open_snapshot(check_live=False)
        try:
            from ontograph.intelligence.v2_tools import build_file_skeleton

            md, avoided = build_file_skeleton(snap, safe_targets)
        finally:
            snap.close()
        md_sk_b = len(md.encode("utf-8", "replace"))
        state.roi.record(
            bytes_delivered=md_sk_b,
            original_output_bytes=md_sk_b + max(0, avoided),
            bytes_removed=max(0, avoided),
        )
        if state.config.wire_format == "markdown":
            return CallToolResult(
                content=[TextContent(type="text", text=md)],
                structured_content=None,
                is_error=False,
            )
        doc = {"type": "file_skeleton", "st": "OK", "md": md, "avoided_b": avoided}
        raw = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            wire_format=state.config.wire_format,
        )
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            is_error=True,
            wire_format=state.config.wire_format,
        )


def handle_diff_impact(
    state: MCPAppState,
    *,
    base: str = "HEAD",
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
    budget: str | int | None = None,
) -> CallToolResult:
    pol = state.budget_policy(budget)
    mode = output_mode or state.config.output_mode
    try:
        _authorize_caller(state, state.workspace_id)
        snap, _st = state.open_snapshot(check_live=False)
        try:
            from ontograph.intelligence.v2_tools import analyze_git_diff_impact

            md, avoided = analyze_git_diff_impact(state.authorizer.root, snap, base=base)
        finally:
            snap.close()
        md_sk_b = len(md.encode("utf-8", "replace"))
        state.roi.record(
            bytes_delivered=md_sk_b,
            original_output_bytes=md_sk_b + max(0, avoided),
            bytes_removed=max(0, avoided),
        )
        if state.config.wire_format == "markdown":
            return CallToolResult(
                content=[TextContent(type="text", text=md)],
                structured_content=None,
                is_error=False,
            )
        doc = {"type": "diff_impact", "st": "OK", "base": base, "md": md, "avoided_b": avoided}
        raw = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            wire_format=state.config.wire_format,
        )
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            is_error=True,
            wire_format=state.config.wire_format,
        )


def handle_compress_output(
    state: MCPAppState,
    text: str,
    *,
    output_mode: OutputMode | None = None,
    protocol_version: str | None = None,
    budget: str | int | None = None,
) -> CallToolResult:
    from ontograph.inputs.security import redact_production_text
    from ontograph.intelligence.contracts import (
        ExecutionRoute,
        InputKind,
        RetrievalStage,
        RouteRequest,
    )

    ctrl = state.adaptive_controller
    decision = ctrl.decide(
        RouteRequest(
            tool_name="compress_output",
            command_output=text,
            input_kind=InputKind.TERMINAL_OUTPUT,
            budget_override=budget,
            default_budget=state.config.default_budget,
        )
    )
    exec_state = ctrl.begin_execution(decision)
    pol = ctrl.select_budget(
        decision,
        explicit_budget=budget,
        configured_default=state.config.default_budget,
    )
    mode = output_mode or state.config.output_mode
    try:
        _authorize_caller(state, state.workspace_id)
        t_c = time.perf_counter()
        raw_b = len(text.encode("utf-8", "replace"))
        if decision.adaptive_enabled and decision.route == ExecutionRoute.NATIVE_PASSTHROUGH:
            red_txt, _rc, _cats = redact_production_text(text)
            md = red_txt.strip() if red_txt.strip() else "# Compressed Output (EMPTY)"
            comp_b = len(md.encode("utf-8", "replace"))
            stats = {
                "raw_bytes": raw_b,
                "compressed_bytes": comp_b,
                "reduction_pct": 0,
                "lines_in": len(text.splitlines()) if text else 0,
                "lines_out": len(md.splitlines()),
                "passthrough": 1,
            }
        else:
            from ontograph.intelligence.v2_tools import compress_cli_output

            md, stats = compress_cli_output(text, max_bytes=min(4096, pol.max_bytes))
            exec_state.mark_stage(
                RetrievalStage.OUTPUT_COMPRESSION, (time.perf_counter() - t_c) * 1000.0
            )
            comp_b = int(stats.get("compressed_bytes", 0))
        # Inline text already present in the prompt is never counted as removed provider input.
        state.roi.record(
            bytes_delivered=comp_b,
            original_output_bytes=raw_b,
            bytes_removed=0,
            log_bytes_distilled=raw_b,
        )
        trace = ctrl.build_trace(
            exec_state,
            candidate_count=0,
            final_ranker="none",
            serialized_bytes=comp_b,
            budget_selected=pol.profile,
        )
        state.record_route_trace(trace)
        log_event(
            state.logger,
            logging.INFO,
            "adaptive.route",
            route=trace.final_route.value,
            initial=trace.initial_route.value,
            reason=trace.reason_code,
            adaptive=trace.adaptive_enabled,
            bytes=comp_b,
        )
        if state.config.wire_format == "markdown":
            return CallToolResult(
                content=[TextContent(type="text", text=md)],
                structured_content=None,
                is_error=False,
            )
        doc = {"type": "compress_output", "st": "OK", "md": md, "stats": stats}
        raw = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            wire_format=state.config.wire_format,
        )
    except Exception as exc:
        state.metrics.record_error()
        doc, raw, _ = pack_error_response(exc, pol)
        return format_call_tool_result(
            doc,
            raw,
            output_mode=mode,
            protocol_version=protocol_version,
            is_error=True,
            wire_format=state.config.wire_format,
        )


__all__ = [
    "MODERN_STRUCTURED_PROTOCOL_MIN",
    "format_call_tool_result",
    "handle_compress_output",
    "handle_diff_impact",
    "handle_expand_context",
    "handle_file_skeleton",
    "handle_find_symbol",
    "handle_get_codebase_context",
    "handle_get_index_status",
    "handle_get_task_context",
    "handle_locate_bug",
    "handle_trace_dependencies",
]
