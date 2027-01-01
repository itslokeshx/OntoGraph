"""OntoGraph V3 end-to-end query engine (Sections 7A -> 7B -> 7C -> 8) behind reversible switch.

Exposes clean entrypoints for `locate_bug`, `inspect_symbol`, and `expand_context` range recovery
when `v3_engine=True` (via `ONTOGRAPH_V3_ENGINE=1`, `MCPServerConfig(v3_engine=True)`, CLI
`--v3-engine`, or `override_v3_config(...)`). Legacy routes remain untouched when `v3_engine=False`.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from ontograph.inputs.security import redact_production_text
from ontograph.mcp.auth import is_secret_relative_path
from ontograph.retrieval.lexical import split_code_identifier
from ontograph.snapshots import SnapshotHandle
from ontograph.v3 import V3Config, active_v3_config
from ontograph.v3.aux_store import V3AuxIndex
from ontograph.v3.contracts import ExpansionCandidate, SlicedSpan, SymbolRef, V3StageMetrics
from ontograph.v3.packer import (
    HARD_MAX_RENDERED_BYTES,
    PackAndRenderResult,
    VerifiedDeliveredSpan,
    _live_file_sha256,
    normalize_display_lines,
    pack_and_render_evidence,
    safe_fence,
)
from ontograph.v3.retrieval import RetrievalResult, parse_intent, retrieve_candidates
from ontograph.v3.tracer import TraceBudgets, TraceResult, trace_causal_evidence

if TYPE_CHECKING:
    from ontograph.inference.engine import InferenceEngine


@dataclass
class V3LocateOutput:
    """Complete V3 locate_bug output separating model-visible Markdown from internal trace stats."""

    markdown: str
    status: str
    delivered_spans: list[VerifiedDeliveredSpan]
    stale_detected: bool
    metrics: V3StageMetrics
    retrieval: RetrievalResult
    trace: TraceResult
    packed: PackAndRenderResult
    expansion_candidates: tuple[ExpansionCandidate, ...] = ()


@dataclass
class V3InspectOutput:
    """Complete V3 inspect_symbol output with inherited MRO dispatch and budgeted class index."""

    markdown: str
    status: str  # "found" | "inherited" | "ambiguous" | "not_found" | "stale"
    matches: list[SymbolRef]
    delivered_spans: list[VerifiedDeliveredSpan]
    stale_detected: bool
    note: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
    expansion_candidates: tuple[ExpansionCandidate, ...] = ()


def run_v3_locate_bug(
    snap: SnapshotHandle,
    *,
    query: str,
    log: str = "",
    explicit_paths: tuple[str, ...] = (),
    explicit_symbols: tuple[str, ...] = (),
    explicit_routes: tuple[str, ...] = (),
    max_bytes: int = 4_800,
    config: V3Config | None = None,
    engine: InferenceEngine | None = None,
    budgets: TraceBudgets | None = None,
    enable_slicer: bool = True,
    deadline_monotonic: float | None = None,
    cancel_event: threading.Event | None = None,
    workspace_label: str | None = None,
) -> V3LocateOutput:
    """Execute full V3 pipeline: aux_store -> multi-channel retrieval -> causal tracer -> packer."""
    cfg = config if config is not None else active_v3_config()
    intent = parse_intent(
        query,
        log=log,
        explicit_paths=explicit_paths,
        explicit_symbols=explicit_symbols,
        explicit_routes=explicit_routes,
    )

    with V3AuxIndex.open_for_snapshot(snap) as aux:
        aux_ms = aux.build_ms
        aux_reused = aux.reused

        retrieval = retrieve_candidates(
            snap,
            aux,
            intent,
            config=cfg,
            engine=engine,
            deadline_monotonic=deadline_monotonic,
            cancel_event=cancel_event,
        )

        trace = trace_causal_evidence(
            snap,
            aux,
            retrieval,
            budgets=budgets,
            enable_trace=cfg.v3_trace,
            enable_slicer=enable_slicer,
            deadline_monotonic=deadline_monotonic,
            cancel_event=cancel_event,
        )

        packed = pack_and_render_evidence(
            snap,
            trace,
            intent,
            max_bytes=max_bytes,
            workspace_label=workspace_label,
            retrieval_candidates=tuple(c.symbol for c in retrieval.all_symbol_candidates[:24]),
        )

    delivered_files = {dsp.file_path for dsp in packed.delivered_spans}
    promoted_delivered = tuple(
        fp for fp in retrieval.gnn_diagnostics.files_promoted_by_gnn if fp in delivered_files
    )
    retrieval.gnn_diagnostics = replace(
        retrieval.gnn_diagnostics,
        gnn_promoted_files_in_delivered_evidence=promoted_delivered,
    )

    metrics = V3StageMetrics(
        aux_build_ms=aux_ms,
        aux_reused=aux_reused,
        retrieval_ms=retrieval.retrieval_ms,
        gnn_ms=retrieval.gnn_ms,
        trace_ms=trace.trace_ms,
        pack_ms=packed.pack_ms,
        states_explored=trace.states_explored,
        edges_scanned=trace.edges_scanned,
        bodies_parsed=trace.bodies_parsed,
        candidate_pool_size=len(retrieval.file_candidates),
        rendered_bytes=packed.rendered_bytes,
        ref_est_tokens=packed.ref_est_tokens,
        obligations_derived=packed.obligations_derived,
        obligations_covered=packed.obligations_covered,
        limit_reasons=tuple(trace.limit_reasons),
        extra={
            "gnn_mode": cfg.effective_gnn_mode(),
            "gnn_active": retrieval.gnn_active,
            "gnn_diagnostics": retrieval.gnn_diagnostics.to_dict(),
            "semantic_active": retrieval.semantic_active,
            "trace_enabled": cfg.v3_trace,
            "slicer_enabled": enable_slicer,
            "intent_mode": intent.mode,
            "symptom_count": len(intent.symptoms),
        },
    )

    return V3LocateOutput(
        markdown=packed.markdown,
        status=packed.evidence_set.status,
        delivered_spans=packed.delivered_spans,
        stale_detected=packed.stale_detected,
        metrics=metrics,
        retrieval=retrieval,
        trace=trace,
        packed=packed,
        expansion_candidates=packed.expansion_candidates,
    )


_GO_RECV_SYNTAX_RE = re.compile(
    r"^\(\s*\*?\s*([A-Za-z_]\w*)\s*\)\s*\.\s*([A-Za-z_]\w*)$"
)


def _normalize_symbol_query(raw: str) -> tuple[str, str]:
    """Normalize Go pointer/value receivers (`(*T).M`), C++/Rust (`T::M`), and trailing `()`."""
    s = raw.strip()
    if s.endswith("()"):
        s = s[:-2].strip()
    m_go = _GO_RECV_SYNTAX_RE.match(s)
    if m_go:
        return f"{m_go.group(1)}.{m_go.group(2)}", m_go.group(2)
    if "::" in s:
        s = s.replace("::", ".")
    short = s.rsplit(".", 1)[-1] if "." in s else s
    return s, short


def _matches_path_hint(file_path: str, path_hint: str | None) -> bool:
    if not path_hint:
        return True
    clean = path_hint.strip().replace("\\", "/").rstrip("/")
    if not clean or clean == ".":
        return True
    return file_path == clean or file_path.startswith(f"{clean}/")


def run_v3_inspect_symbol(
    snap: SnapshotHandle,
    *,
    symbol: str,
    path_hint: str | None = None,
    max_bytes: int = 4_800,
    config: V3Config | None = None,
) -> V3InspectOutput:
    """V3 inspect_symbol with receiver/dir-prefix normalization, MRO dispatch, & nearest hints."""
    del config  # Reserved for future sub-flags
    t0 = time.perf_counter()
    raw_sym = symbol.strip()
    norm_sym, short_sym = _normalize_symbol_query(raw_sym)
    clean_hint = (
        path_hint.strip().replace("\\", "/").rstrip("/") if path_hint else None
    ) or None
    if clean_hint == ".":
        clean_hint = None
    eff_cap = max(800, min(int(max_bytes), HARD_MAX_RENDERED_BYTES))
    if not norm_sym:
        return V3InspectOutput(
            markdown="Symbol: not_found | Empty symbol query.",
            status="not_found",
            matches=[],
            delivered_spans=[],
            stale_detected=False,
        )

    with V3AuxIndex.open_for_snapshot(snap) as aux:
        # 1. Exact lookup honoring exact file OR directory-prefix `path_hint` strictly!
        exact_hits = aux.find_symbol_refs(norm_sym, file_path=clean_hint, limit=8)
        note = ""
        inherited_provenance = ""

        # Filter secret paths strictly
        exact_hits = [h for h in exact_hits if not is_secret_relative_path(h.file_path)]

        # 2. If `Class.member` (or normalized Go `(*Type).Method`) not declared directly on
        #    `Class`, resolve inherited member OR Go receiver method via MRO / `go_method`!
        if not exact_hits and "." in norm_sym:
            cls_part, mem_part = norm_sym.rsplit(".", 1)
            mro_targets, disp_st, disp_nt = aux.resolve_member_dispatch(
                cls_part, mem_part, context_file=clean_hint
            )
            mro_targets = [
                h
                for h in mro_targets
                if not is_secret_relative_path(h.file_path)
                and _matches_path_hint(h.file_path, clean_hint)
            ]
            if not mro_targets and clean_hint:
                mro_all, disp_st_all, disp_nt_all = aux.resolve_member_dispatch(
                    cls_part, mem_part, context_file=None
                )
                mro_targets = [
                    h
                    for h in mro_all
                    if not is_secret_relative_path(h.file_path)
                    and _matches_path_hint(h.file_path, clean_hint)
                ]
                if mro_targets:
                    disp_st, disp_nt = disp_st_all, disp_nt_all
            if mro_targets and disp_st in ("verified", "ambiguous"):
                exact_hits = mro_targets
                if "go_direct_receiver_method" not in disp_nt:
                    inherited_provenance = (
                        f"Inherited/dispatched for `{raw_sym}` ({disp_st}: {disp_nt})"
                    )
                note = disp_nt

        if not exact_hits:
            outside: list[SymbolRef] = []
            if clean_hint:
                outside = [
                    h
                    for h in aux.find_symbol_refs(norm_sym, limit=4)
                    if not is_secret_relative_path(h.file_path)
                ]
                if not outside and "." in norm_sym:
                    cls_p, mem_p = norm_sym.rsplit(".", 1)
                    mro_out, dst_out, _ = aux.resolve_member_dispatch(
                        cls_p, mem_p, context_file=None
                    )
                    if dst_out in ("verified", "ambiguous"):
                        outside = [
                            h for h in mro_out if not is_secret_relative_path(h.file_path)
                        ]
            if outside:
                locs = ", ".join(f"{h.file_path}:L{h.line_start}" for h in outside[:3])
                return V3InspectOutput(
                    markdown=(
                        f"Symbol: not_found in `{clean_hint}` | "
                        f"Found `{raw_sym}` outside path_hint at: {locs}"
                    ),
                    status="not_found",
                    matches=[],
                    delivered_spans=[],
                    stale_detected=False,
                    note="exists_outside_path_hint",
                )
            q_toks = [t for t in split_code_identifier(short_sym or norm_sym) if len(t) >= 2]
            near_raw = aux.search_symbol_fts(q_toks, limit=8) if q_toks else []
            near_syms = [
                s
                for s, _sc in near_raw
                if not is_secret_relative_path(s.file_path)
                and (not clean_hint or _matches_path_hint(s.file_path, clean_hint))
            ]
            if not near_syms and near_raw:
                near_syms = [
                    s for s, _sc in near_raw if not is_secret_relative_path(s.file_path)
                ]
            near_line = ""
            if near_syms:
                near_fmt = ", ".join(
                    f"`{s.qualname}` ({s.file_path}:L{s.line_start})" for s in near_syms[:3]
                )
                near_line = f"\nNearest: {near_fmt}"
            hint_msg = f" in `{clean_hint}`" if clean_hint else ""
            return V3InspectOutput(
                markdown=(
                    f"Symbol: not_found{hint_msg} | `{raw_sym}` not found in indexed snapshot."
                    f"{near_line}"
                ),
                status="not_found",
                matches=[],
                delivered_spans=[],
                stale_detected=False,
                note="not_found_with_suggestions" if near_syms else "not_found",
            )

        # 3. Multiple distinct matches -> honest bounded ambiguity summary!
        if len(exact_hits) > 1 and not all(
            h.file_path == exact_hits[0].file_path for h in exact_hits
        ):
            lines_amb = [
                f"Symbol: ambiguous ({len(exact_hits)} matches for `{raw_sym}`)",
                *(
                    f"- {h.qualname} ({h.subtype}) at {h.file_path}:L{h.line_start}-L{h.line_end}"
                    for h in exact_hits[:6]
                ),
                "Next: pass `path_hint` or qualified name to inspect one target.",
            ]
            return V3InspectOutput(
                markdown="\n".join(lines_amb),
                status="ambiguous",
                matches=exact_hits[:6],
                delivered_spans=[],
                stale_detected=False,
                note="multiple_matches",
            )

        target = exact_hits[0]
        sl = snap.read_source(
            target.file_path, line_start=target.line_start, line_end=target.line_end
        )
        raw_text = normalize_display_lines(sl.text or "")
        red_text, red_cnt, _ = redact_production_text(raw_text)
        fsha = str(sl.sha256 or "")
        live_sha = _live_file_sha256(snap.workspace_root, target.file_path)
        stale = bool(fsha and live_sha is not None and live_sha != fsha)

        # Large class/interface (> 110 lines): emit concise class header + budgeted member index!
        span_lines = red_text.splitlines()
        if target.subtype in ("class", "struct", "interface") and len(span_lines) > 110:
            members = aux.conn.execute(
                "SELECT qualname, short_name, subtype, line_start, line_end, signature "
                "FROM v3_symbols_meta WHERE file_path = ? AND qualname LIKE ? "
                "ORDER BY line_start ASC LIMIT 40",
                (target.file_path, f"{target.qualname}.%"),
            ).fetchall()
            head_txt = "\n".join(span_lines[:18])
            fence = safe_fence(head_txt)
            tag = "STALE" if stale else ("REDACTED" if red_cnt > 0 else "EXCERPT")
            out_lines = [
                f"Symbol: {'stale' if stale else 'found'} | {target.qualname} "
                f"({target.file_path}:L{target.line_start}-L{target.line_end}) [{tag}]",
            ]
            if inherited_provenance:
                out_lines.append(inherited_provenance)
            out_lines.append(f"{fence}\n{head_txt}\n{fence}")
            if members:
                out_lines.append("Members:")
                for m in members:
                    sig_s = str(m["signature"] or "")[:64]
                    out_lines.append(
                        f"- {m['short_name']}{sig_s} (L{m['line_start']}-L{m['line_end']})"
                    )
            out_lines.append(
                f"Next: inspect_symbol('{target.qualname}.<member>', "
                f"path_hint='{target.file_path}')"
            )
            md = "\n".join(out_lines)[:eff_cap]
            return V3InspectOutput(
                markdown=md,
                status="stale" if stale else "found",
                matches=[target],
                delivered_spans=[
                    VerifiedDeliveredSpan(
                        file_path=target.file_path,
                        symbol_qualname=target.qualname,
                        line_start=target.line_start,
                        line_end=target.line_start + min(len(span_lines), 18) - 1,
                        file_sha256=fsha,
                        tag=tag,
                        verified_complete=False,
                        stale=stale,
                        redacted=red_cnt > 0,
                    )
                ],
                stale_detected=stale,
                note="large_class_member_index",
                extra={"elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)},
            )

        # Normal symbol: render complete verbatim body (or cleanly trimmed excerpt under eff_cap)
        is_full = True
        eff_end = target.line_end
        fence = safe_fence(red_text)
        header_line = (
            f"Symbol: {'stale' if stale else ('inherited' if inherited_provenance else 'found')} | "
            f"{target.qualname} ({target.file_path}:L{target.line_start}-L{eff_end})"
        )
        prefix = (
            f"{header_line}\n{inherited_provenance}\n"
            if inherited_provenance
            else f"{header_line}\n"
        )
        body_budget = eff_cap - len(prefix.encode("utf-8")) - 48
        if len(red_text.encode("utf-8")) > body_budget:
            kept_lns: list[str] = []
            used_b = 0
            for ln in span_lines:
                lb = len(ln.encode("utf-8")) + 1
                if used_b + lb > body_budget:
                    break
                kept_lns.append(ln)
                used_b += lb
            red_text = "\n".join(kept_lns)
            eff_end = target.line_start + max(0, len(kept_lns) - 1)
            is_full = False

        tag = (
            "STALE"
            if stale
            else ("REDACTED" if red_cnt > 0 else ("COMPLETE" if is_full else "EXCERPT"))
        )
        sp_obj = SlicedSpan(
            file_path=target.file_path,
            symbol_qualname=target.qualname,
            line_start=target.line_start,
            line_end=eff_end,
            text=red_text,
            file_sha256=fsha,
            is_complete_body=is_full,
            is_excerpt=not is_full,
            role=target.symbol_role,
            redacted=red_cnt > 0,
        )
        md_parts = [
            f"Symbol: {'stale' if stale else ('inherited' if inherited_provenance else 'found')} | "
            f"{target.qualname} ({target.file_path}:L{target.line_start}-L{eff_end}) [{tag}]"
        ]
        if inherited_provenance:
            md_parts.append(inherited_provenance)
        md_parts.append(f"{fence}\n{sp_obj.text}\n{fence}")
        ins_exp_cands: list[ExpansionCandidate] = []
        if not is_full and eff_end < target.line_end:
            ins_exp_cands.append(
                ExpansionCandidate(
                    file_path=target.file_path,
                    symbol_qualname=target.qualname,
                    line_start=eff_end + 1,
                    line_end=target.line_end,
                    reason="remaining lines of symbol",
                    kind="truncated_span",
                    handle="c1",
                )
            )
            md_parts.append(
                f"Next: [c1] expand_context / read "
                f"{target.file_path}:L{eff_end + 1}-L{target.line_end}"
            )
        md = "\n".join(md_parts)
        return V3InspectOutput(
            markdown=md,
            status="stale" if stale else ("inherited" if inherited_provenance else "found"),
            matches=[target],
            delivered_spans=[
                VerifiedDeliveredSpan(
                    file_path=target.file_path,
                    symbol_qualname=target.qualname,
                    line_start=target.line_start,
                    line_end=eff_end,
                    file_sha256=fsha,
                    tag=tag,
                    verified_complete=(
                        tag == "COMPLETE" and is_full and not stale and red_cnt == 0
                    ),
                    stale=stale,
                    redacted=red_cnt > 0,
                )
            ],
            stale_detected=stale,
            note=note,
            extra={"elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)},
            expansion_candidates=tuple(ins_exp_cands),
        )


__all__ = [
    "V3InspectOutput",
    "V3LocateOutput",
    "run_v3_inspect_symbol",
    "run_v3_locate_bug",
]
