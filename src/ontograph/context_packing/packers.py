"""Deterministic evidence-aware packers for all 8 Phase 4D response types.

Rules enforced across every packer:
  - Coherent-unit shedding only (never blindly slice JSON strings or code points).
  - Exact self-consistent `tok` accounting covering the entire serialized UTF-8 payload.
  - Zero silent drops: every shed record updates `trunc=True` and explicit `drop` counts.
  - Path-table reference compression when repeated paths exist.
  - Source/log redaction via Phase 4B `redact_production_text` before serialization.
  - Guaranteed valid bounded JSON even on tiny/exhausted budgets (`BUDGET_EXCEEDED`).
"""

from __future__ import annotations

from typing import Any

from ontograph.context_packing.budget import (
    BudgetExceededError,
    BudgetPolicy,
    finalize_with_accounting,
    resolve_budget_policy,
)
from ontograph.context_packing.contracts import (
    PathTable,
    base_envelope,
    compact_ev,
    drop_empty,
)
from ontograph.context_packing.excerpts import (
    EvidenceSpan,
    clip_lines_preserving_boundaries,
    count_exact_lines,
    dedupe_evidence_spans,
)
from ontograph.inference.contracts import LocateResult
from ontograph.inputs.security import redact_production_text
from ontograph.intelligence.contracts import (
    ChangeImpactResult,
    CodebaseContext,
    DependencyTraceResult,
    ExpandedContextResult,
    SymbolLookupResult,
    TaskContextResult,
    TaskIntent,
)


def _policy(budget: BudgetPolicy | str | int | None) -> BudgetPolicy:
    return budget if isinstance(budget, BudgetPolicy) else resolve_budget_policy(budget)


def _safe_budget_error(
    resp_type: str,
    policy: BudgetPolicy,
    *,
    workspace_id: str = "",
    snapshot_id: str = "",
    generation: int = 0,
    reason: str = "minimum_response_exceeds_budget",
) -> tuple[dict[str, Any], bytes, int]:
    err_env = base_envelope(
        resp_type=resp_type,
        status="BUDGET_EXCEEDED",
        profile=policy.profile,
        workspace_id=workspace_id,
        snapshot_id=snapshot_id,
        generation=generation,
        untrusted_data=False,
    )
    err_env["trunc"] = True
    err_env["err"] = reason
    err_env["hint"] = "increase_budget"
    doc, raw, est_t, fits = finalize_with_accounting(err_env, policy)
    if not fits:
        raise BudgetExceededError(
            f"Minimum {resp_type} error envelope ({len(raw)}B / {est_t}t) exceeds "
            f"budget ({policy.max_bytes}B / {policy.max_tokens}t)"
        )
    return doc, raw, est_t


def _finish(
    env: dict[str, Any],
    *,
    trunc: bool,
    dropped: dict[str, int],
    cont: list[str] | None = None,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    d = drop_empty(env)
    nz_drop = {k: v for k, v in dropped.items() if v > 0}
    if trunc or nz_drop:
        d["trunc"] = True
    if nz_drop:
        d["drop"] = nz_drop
    if cont:
        d["cont"] = cont
    if warnings:
        d["warn"] = warnings
    return d


def pack_codebase_context(
    ctx: CodebaseContext,
    budget: BudgetPolicy | str | int | None = None,
) -> tuple[dict[str, Any], bytes, int]:
    """Pack `CodebaseContext` (frameworks, langs, entry points, modules, boundaries, rels)."""
    pol = _policy(budget)
    # Progressive shedding ladder (coarse optional detail -> trailing coherent items).
    fws_all = [
        drop_empty({"n": f["name"], "c": f["category"], "ev": compact_ev(f.get("evidence_kind"))})
        for f in ctx.detected_frameworks
    ]
    mods_all = [
        drop_empty(
            {
                "m": m["module"],
                "n": m["file_count"],
                "l": m["dominant_language"],
                "ev": compact_ev(m.get("evidence_kind")),
            }
        )
        for m in ctx.modules
    ]
    eps_all = [
        {"p": e["path"], "l": e["language"], "ev": compact_ev(e.get("evidence_kind"))}
        for e in ctx.entry_points
    ]
    routes_all = [
        drop_empty({"r": r["route"], "p": r.get("file_path"), "ln": r.get("line")})
        for r in ctx.routes
    ]
    models_all = [
        drop_empty(
            {
                "n": m["name"],
                "p": m.get("file_path"),
                "ev": compact_ev(m.get("evidence_kind")),
            }
        )
        for m in ctx.data_models
    ]
    rels_all = [
        [r["src_module"], r["relation"], r["dst_module"], r["edge_count"]]
        for r in ctx.key_relationships
    ]
    ints_all = [
        {"r": ip["relation"], "n": ip["edge_count"]} for ip in ctx.integration_points
    ]
    mans_all = [m["path"] for m in ctx.manifests]
    tests_all = [t["path"] for t in ctx.tests]
    bounds_all = {
        k: list(v[:4])
        for k, v in ctx.boundaries.items()
        if k != "tests" or not tests_all
    }

    caps = [
        (24, 16, 12, 16, 12, 16, 8, 12, 10, True, True),
        (16, 12, 8, 10, 8, 10, 6, 8, 6, True, True),
        (12, 8, 6, 6, 4, 6, 4, 4, 3, False, True),
        (8, 6, 4, 3, 2, 3, 2, 2, 0, False, False),
        (6, 4, 3, 0, 0, 0, 0, 0, 0, False, False),
        (4, 2, 1, 0, 0, 0, 0, 0, 0, False, False),
        (0, 1, 0, 0, 0, 0, 0, 0, 0, False, False),
    ]
    for nf, nm, ne, nr, nd, nl, ni, nma, nt, keep_bounds, keep_unk in caps:
        env = base_envelope(
            resp_type="codebase_context",
            status="OK",
            profile=pol.profile,
            workspace_id=ctx.workspace_id,
            snapshot_id=ctx.snapshot_id,
            generation=ctx.generation,
            freshness=ctx.freshness,
            dirty_count=ctx.dirty_count,
        )
        env["langs"] = ctx.languages
        env["fw"] = fws_all[:nf]
        env["mods"] = mods_all[:nm]
        env["entry"] = eps_all[:ne]
        if keep_bounds:
            env["bounds"] = bounds_all
        env["routes"] = routes_all[:nr]
        env["models"] = models_all[:nd]
        env["rels"] = rels_all[:nl]
        env["integ"] = ints_all[:ni]
        env["manifests"] = mans_all[:nma]
        env["tests"] = tests_all[:nt]
        if ctx.coverage_limitations:
            env["lim"] = list(ctx.coverage_limitations[:4])
        if keep_unk and ctx.unknowns:
            env["unk"] = list(ctx.unknowns[:4])
        if ctx.redacted:
            env["red"] = True

        drop = {
            "fw": max(0, len(fws_all) - nf),
            "mods": max(0, len(mods_all) - nm),
            "entry": max(0, len(eps_all) - ne),
            "routes": max(0, len(routes_all) - nr),
            "models": max(0, len(models_all) - nd),
            "rels": max(0, len(rels_all) - nl),
            "tests": max(0, len(tests_all) - nt),
        }
        cand = _finish(env, trunc=ctx.truncated, dropped=drop)
        doc, raw, est_t, fits = finalize_with_accounting(cand, pol)
        if fits:
            return doc, raw, est_t

    return _safe_budget_error(
        "codebase_context",
        pol,
        workspace_id=ctx.workspace_id,
        snapshot_id=ctx.snapshot_id,
        generation=ctx.generation,
    )


def pack_task_context(
    res: TaskContextResult,
    budget: BudgetPolicy | str | int | None = None,
) -> tuple[dict[str, Any], bytes, int]:
    """Pack `TaskContextResult` using intent-aware priority & path-table compression."""
    pol = _policy(budget)
    intent = res.routing.intent
    # Intent-aware deterministic ordering tweak (never alters upstream scores).
    def _item_sort_key(it: Any) -> tuple[int, int]:
        role = str(it.role)
        if intent == TaskIntent.FEATURE_IMPLEMENTATION:
            pref = {"route": 0, "controller": 0, "service": 0, "model": 1, "ui_component": 1}.get(
                role, 2
            )
        elif intent == TaskIntent.REFACTORING:
            pref = {"service": 0, "controller": 0, "model": 0, "module": 1}.get(role, 2)
        elif intent == TaskIntent.TESTING:
            pref = 0 if role == "test" else 1
        elif intent == TaskIntent.ARCHITECTURE_UNDERSTANDING:
            pref = {"config": 0, "route": 0, "service": 1}.get(role, 2)
        else:
            pref = 0
        return (pref, int(it.rank))

    ordered_items = sorted(res.items, key=_item_sort_key)
    all_cont = [h.token for h in res.expansion_handles]

    # Progressive Phase 7/v2 compiler shedding: rich primary/secondary code -> compact -> metadata.
    n_total = len(ordered_items)
    configs: list[tuple[int, int, int, int, int, bool, bool]] = []
    ex_tiers = (3200, 2000, 1200, 600) if pol.max_bytes >= 6000 else (1800, 1000, 600)
    for k in (n_total, min(n_total, 10), min(n_total, 6), min(n_total, 4), min(n_total, 2), 1, 0):
        for ex_b in ex_tiers:
            configs.append((k, ex_b, 3, 2, 5, True, True))
        configs.append((k, 0, 2, 2, 4, True, True))
        configs.append((k, 0, 1, 1, 2, False, False))

    seen_cfg: set[tuple[int, int, int, int, int, bool, bool]] = set()
    for k, ex_bytes, max_r, max_sym, max_tests, keep_ge, keep_cfg in configs:
        cfg = (k, ex_bytes, max_r, max_sym, max_tests, keep_ge, keep_cfg)
        if cfg in seen_cfg:
            continue
        seen_cfg.add(cfg)
        pt = PathTable()
        packed_items: list[dict[str, Any]] = []
        used_cont: list[str] = []
        for idx_i, it in enumerate(ordered_items[:k]):
            pid = pt.ref(it.path)
            entry: dict[str, Any] = {
                "rk": it.rank,
                "p": pid,
                "rl": it.role,
                "sc": round(it.score, 3),
                "rs": list(it.reasons[:max_r]),
            }
            if max_sym > 0 and it.symbols:
                entry["sym"] = [
                    s.get("short_name") or s.get("qualname") for s in it.symbols[:max_sym]
                ]
            if keep_ge and it.graph_evidence:
                entry["ge"] = [
                    [g.get("hop"), g.get("relation"), g.get("symbol")]
                    for g in it.graph_evidence[:2]
                ]
            if it.hub_dampened:
                entry["hub"] = True
            if ex_bytes > 0 and it.source_excerpt:
                item_ex_cap = ex_bytes if idx_i == 0 else max(480, int(ex_bytes * 0.65))
                src_lines = it.source_excerpt.replace("\r\n", "\n").replace("\r", "\n").split("\n")
                base_ls = max(1, int(getattr(it, "excerpt_line_start", 1) or 1))
                c_ls, c_le, clipped, rc_ex, was_c, inc_ln = clip_lines_preserving_boundaries(
                    src_lines, 1, len(src_lines), item_ex_cap
                )
                if clipped:
                    out_ls_tc = base_ls + c_ls - 1
                    out_le_tc = base_ls + c_le - 1
                    entry["ls"] = out_ls_tc
                    entry["le"] = out_le_tc
                    entry["ex"] = clipped
                    if idx_i == 0:
                        entry["primary"] = True
                    exact_lines_tc = count_exact_lines(clipped) == (out_le_tc - out_ls_tc + 1)
                    if was_c or inc_ln or not exact_lines_tc:
                        entry["partial"] = True
                    else:
                        if bool(getattr(it, "excerpt_eof", False)) and entry["ls"] == 1:
                            entry["whole"] = True
                        entry["complete"] = True
                    if rc_ex or it.excerpt_redacted:
                        entry["red"] = True
            if it.expansion_token:
                entry["exp"] = it.expansion_token
                used_cont.append(it.expansion_token)
            packed_items.append(drop_empty(entry))

        tests_out = [
            {"p": pt.ref(str(t["path"])), "ev": compact_ev(t.get("evidence_kind"))}
            for t in res.related_tests[:max_tests]
        ]
        cfgs_out = (
            [pt.ref(c) for c in res.related_configs[:4]]
            if (keep_cfg and not (not ordered_items and res.status == "NO_MATCH"))
            else []
        )
        extra_cont = [t for t in all_cont if t not in used_cont][: max(0, 6 - len(used_cont))]

        env = base_envelope(
            resp_type="task_context",
            status=res.status,
            profile=pol.profile,
            workspace_id=res.workspace_id,
            snapshot_id=res.snapshot_id,
            generation=res.generation,
            freshness=res.freshness,
            dirty_count=res.dirty_count,
        )
        env["intent"] = intent.value
        if res.routing.is_ambiguous:
            env["ambig"] = True
        env["rmode"] = res.retrieval_mode
        if pt.values:
            env["paths"] = pt.values
        env["items"] = packed_items
        if tests_out:
            env["tests"] = tests_out
        if cfgs_out:
            env["cfg"] = cfgs_out
        if res.uncertainties:
            env["unc"] = list(res.uncertainties[:3])
        if res.coverage_limitations:
            env["lim"] = list(res.coverage_limitations[:3])

        drop = {
            "items": max(0, n_total - k),
            "tests": max(0, len(res.related_tests) - len(tests_out)),
        }
        cand = _finish(
            env,
            trunc=res.truncated or (k < n_total),
            dropped=drop,
            cont=extra_cont or None,
            warnings=list(res.degraded_reasons[:3]) or None,
        )
        doc, raw, est_t, fits = finalize_with_accounting(cand, pol)
        if fits:
            return doc, raw, est_t

    return _safe_budget_error(
        "task_context",
        pol,
        workspace_id=res.workspace_id,
        snapshot_id=res.snapshot_id,
        generation=res.generation,
    )


def _compact_fallback_reason(reason: str, actual_ranker: str) -> str:
    low = reason.lower()
    if "runtime_error" in low:
        prefix = "model_runtime_error"
    elif "sha-256" in low or "corrupt" in low or "valid utf-8" in low or "tree header" in low:
        prefix = "model_corrupt"
    elif "schema" in low or "ontology" in low or "digest" in low:
        prefix = "model_schema_mismatch"
    elif "bundle_invalid" in low:
        prefix = "model_bundle_invalid"
    elif "not installed" in low:
        prefix = "fast_dep_missing" if "fast_unavailable" in low else "model_dep_missing"
    elif "not configured" in low or "not found" in low or "does not exist" in low:
        prefix = "model_not_found"
    elif "graph_unavailable" in low:
        prefix = "graph_model_unavailable"
    else:
        prefix = "model_unavailable"
    return f"{prefix}_using_{actual_ranker}"


def pack_bug_localization(
    res: LocateResult,
    budget: BudgetPolicy | str | int | None = None,
    *,
    top_excerpt: tuple[int, int, str, bool, bool] | None = None,
    extra_excerpts: dict[str, tuple[int, int, str, bool, bool]] | None = None,
    extra_spans: dict[str, list[EvidenceSpan]] | None = None,
    context_edges: list[tuple[str, str, str, str, str, str]] | None = None,
    related_tests: list[tuple[str, str]] | None = None,
    evidence_notes: list[str] | None = None,
    outline_entries: list[tuple[str, str, int, int]] | None = None,
    impact_callers: list[tuple[str, str, int]] | None = None,
    already_in_context: list[str] | None = None,
    freshness: str | None = None,
    dirty_count: int = 0,
    verification_hint: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], bytes, int]:
    pol = _policy(budget)
    isum = res.input_summary or {}
    ext = isum.get("extracted", {}) if isinstance(isum, dict) else {}
    errors_raw = list(ext.get("errors", []))
    causes_raw = list(ext.get("causes", []))
    frames_raw = list(ext.get("frames", []))
    tests_raw = list(ext.get("failing_tests", []))
    http_raw = list(ext.get("http", []))
    cands_all = list(res.candidates)
    rm = res.ranking
    span_map: dict[str, list[EvidenceSpan]] = {}
    if extra_spans:
        for sp_path, sp_list in extra_spans.items():
            deduped = dedupe_evidence_spans(list(sp_list)) if sp_list else []
            if deduped:
                span_map[sp_path] = deduped
    if extra_excerpts:
        for ex_path, ex_val in extra_excerpts.items():
            if ex_path not in span_map:
                ls_v, le_v, raw_v, red_v, comp_v = ex_val
                span_map[ex_path] = [
                    EvidenceSpan(
                        path=ex_path,
                        line_start=ls_v,
                        line_end=le_v,
                        text=raw_v,
                        complete=comp_v,
                        partial=not comp_v,
                        redacted=red_v,
                    )
                ]
    if top_excerpt is not None and cands_all and cands_all[0].path not in span_map:
        ls_v, le_v, raw_v, red_v, comp_v = top_excerpt
        span_map[cands_all[0].path] = [
            EvidenceSpan(
                path=cands_all[0].path,
                line_start=ls_v,
                line_end=le_v,
                text=raw_v,
                complete=comp_v,
                partial=not comp_v,
                redacted=red_v,
            )
        ]
    edges_raw = list(context_edges or [])
    rel_tests_raw = list(related_tests or [])
    notes_raw = list(evidence_notes or [])
    outline_raw = list(outline_entries or [])
    impact_callers_raw = list(impact_callers or [])
    already_ctx_raw = list(already_in_context or [])

    primary = next(iter(span_map), None)
    count = len(cands_all)
    two_file_cap = max(400, (pol.max_bytes - 1400) // 2)
    three_file_cap = max(350, (pol.max_bytes - 1500) // 3)
    top_ex = 4 if pol.max_bytes >= 10500 else 3
    ladder = [
        (min(count, 10), 3, 5, 2, 2, 2, True, top_ex, True, True, 6, 2, True, pol.max_bytes),
        (min(count, 10), 3, 5, 2, 2, 2, True, 3, True, True, 4, 2, True, pol.max_bytes),
        (min(count, 5), 3, 5, 2, 2, 2, True, 3, True, False, 4, 2, True, pol.max_bytes),
        (min(count, 5), 3, 5, 2, 2, 2, True, 3, False, True, 4, 2, True, pol.max_bytes),
        (min(count, 5), 3, 5, 2, 2, 2, True, 3, False, False, 4, 2, True, pol.max_bytes),
        (min(count, 5), 3, 5, 2, 2, 2, True, 2, True, True, 4, 2, True, pol.max_bytes),
        (min(count, 5), 3, 5, 2, 2, 2, True, 2, True, False, 4, 2, True, pol.max_bytes),
        (min(count, 5), 3, 5, 2, 2, 2, True, 2, False, True, 4, 2, True, pol.max_bytes),
        (min(count, 5), 2, 4, 1, 1, 1, True, 2, False, False, 2, 1, True, pol.max_bytes),
        (min(count, 5), 2, 4, 1, 1, 1, True, 1, True, True, 2, 1, True, pol.max_bytes),
        (min(count, 5), 2, 4, 1, 1, 1, True, 1, False, True, 2, 1, True, pol.max_bytes),
        (min(count, 3), 1, 2, 0, 0, 0, True, 1, False, False, 0, 0, True, pol.max_bytes),
        (min(count, 5), 2, 4, 1, 1, 1, True, 3, False, False, 2, 1, True, three_file_cap),
        (min(count, 5), 2, 4, 1, 1, 1, True, 2, False, False, 2, 1, True, two_file_cap),
        (min(count, 3), 2, 4, 1, 1, 1, True, 2, False, False, 0, 0, True, two_file_cap),
        (min(count, 1), 1, 1, 0, 0, 0, True, 1, False, False, 0, 0, False, pol.max_bytes),
        (
            min(count, 1),
            1,
            1,
            0,
            0,
            0,
            False,
            1,
            False,
            False,
            0,
            0,
            False,
            max(128, pol.max_bytes - 1000),
        ),
        (min(count, 1), 0, 1, 0, 0, 0, False, 1, False, False, 0, 0, False, 200),
        (min(count, 1), 1, 1, 0, 0, 0, False, 0, False, False, 0, 0, False, 0),
        (0, 0, 0, 0, 0, 0, False, 0, False, False, 0, 0, False, 0),
    ]
    for (
        nc,
        ne,
        nf,
        ncau,
        ntst,
        nhttp,
        keep_meta,
        max_ex,
        keep_spans,
        keep_outline,
        max_ed,
        max_rt,
        keep_lim,
        cap,
    ) in ladder:
        if max_ex and pol.max_bytes < 1500 and len(errors_raw) > ne:
            continue
        chosen = list(span_map)[: min(nc, max_ex)]
        picked = [c for c in cands_all if c.path in chosen]
        picked.extend([c for c in cands_all if c.path not in chosen][: nc - len(picked)])
        picked.sort(key=lambda c: c.rank)
        pt = PathTable()
        err_out = [
            drop_empty(
                {
                    "k": e.get("kind"),
                    "t": e.get("type"),
                    "m": redact_production_text(str(e.get("message", ""))[:140])[0],
                    "x": e.get("count", 1),
                    "ln": e.get("line"),
                }
            )
            for e in errors_raw[:ne]
        ]
        fr_out = [
            drop_empty(
                {
                    "p": pt.ref(str(f.get("path", ""))),
                    "ln": f.get("line"),
                    "s": f.get("symbol"),
                    "tp": True if f.get("third_party") else None,
                }
            )
            for f in frames_raw[:nf]
        ]
        cand_out = []
        top_ex_red = False
        ex_added = 0
        spans_dropped = False
        for c in picked:
            item_d = drop_empty(
                {
                    "rk": c.rank,
                    "p": pt.ref(c.path),
                    "sc": round(c.score, 4),
                    "c1": c.c1_rank,
                    "anc": True if c.is_direct_anchor else None,
                    "ch": list(c.channels[:3]),
                }
            )
            file_spans = span_map.get(c.path)
            if file_spans and c.path in chosen and cap > 0:
                sp0 = file_spans[0]
                if sp0.folded and len(sp0.text.encode("utf-8", "replace")) <= cap:
                    item_d["ls"] = sp0.line_start
                    item_d["le"] = sp0.line_end
                    if c.path == primary:
                        item_d["primary"] = True
                    item_d["ex"] = sp0.text
                    item_d["folded"] = True
                    item_d["partial"] = True
                    if sp0.redacted:
                        item_d["red"] = True
                    top_ex_red = top_ex_red or sp0.redacted
                    ex_added += 1
                    clipped_ex = sp0.text
                else:
                    sp0_lines = sp0.text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
                    rel_focus = (
                        (sp0.focus_line - sp0.line_start + 1)
                        if sp0.line_start <= sp0.focus_line <= sp0.line_end
                        else 0
                    )
                    c_ls, c_le, clipped_ex, rc_ex, was_clipped, inc_ln = (
                        clip_lines_preserving_boundaries(
                            sp0_lines, 1, len(sp0_lines), cap, focus=rel_focus
                        )
                    )
                    if clipped_ex:
                        # Folded spans contain non-contiguous lines with fold markers, so
                        # offsetting sp0.line_start by clipped line index would corrupt line
                        # ranges; preserve the honest enclosing range when sp0.folded is True.
                        out_ls = (
                            sp0.line_start
                            if (not was_clipped or sp0.folded)
                            else sp0.line_start + c_ls - 1
                        )
                        out_le = (
                            sp0.line_end
                            if (not was_clipped or sp0.folded)
                            else sp0.line_start + c_le - 1
                        )
                        item_d["ls"] = out_ls
                        item_d["le"] = out_le
                        if c.path == primary:
                            item_d["primary"] = True
                        item_d["ex"] = clipped_ex
                        exact_lines_0 = count_exact_lines(clipped_ex) == (out_le - out_ls + 1)
                        if (
                            sp0.complete
                            and not sp0.folded
                            and not was_clipped
                            and not inc_ln
                            and not sp0.incomplete_line
                            and exact_lines_0
                        ):
                            item_d["complete"] = True
                            if sp0.whole_file:
                                item_d["whole"] = True
                        else:
                            item_d["partial"] = True
                            if not exact_lines_0 and not sp0.folded:
                                item_d["compacted"] = True
                        if sp0.folded:
                            item_d["folded"] = True
                        if sp0.redacted or rc_ex:
                            item_d["red"] = True
                        top_ex_red = top_ex_red or sp0.redacted or rc_ex
                        ex_added += 1
                if clipped_ex and len(file_spans) > 1:
                    if keep_spans:
                        rem_cap = max(
                            0, cap - len(clipped_ex.encode("utf-8", "replace")) - 96
                        )
                        sibs_out: list[dict[str, Any]] = []
                        for sp in file_spans[1:]:
                            if rem_cap < 120:
                                spans_dropped = True
                                break
                            sp_lines = (
                                sp.text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
                            )
                            s_focus = (
                                (sp.focus_line - sp.line_start + 1)
                                if sp.line_start <= sp.focus_line <= sp.line_end
                                else 0
                            )
                            s_ls, s_le, s_txt, s_red, s_clip, s_inc = (
                                (1, len(sp_lines), sp.text, sp.redacted, False, False)
                                if sp.folded and len(sp.text.encode("utf-8", "replace")) <= rem_cap
                                else clip_lines_preserving_boundaries(
                                    sp_lines,
                                    1,
                                    len(sp_lines),
                                    min(
                                        rem_cap,
                                        2800
                                        if pol.max_bytes >= 10500
                                        else (2400 if pol.max_bytes >= 8000 else 1800),
                                    ),
                                    focus=s_focus,
                                )
                            )
                            if not s_txt:
                                spans_dropped = True
                                continue
                            sp_out_ls = sp.line_start if not s_clip else sp.line_start + s_ls - 1
                            sp_out_le = sp.line_end if not s_clip else sp.line_start + s_le - 1
                            sp_rec: dict[str, Any] = {
                                "ls": sp_out_ls,
                                "le": sp_out_le,
                                "ex": s_txt,
                            }
                            if sp.qualname:
                                sp_rec["sym"] = sp.qualname
                            sp_exact = count_exact_lines(s_txt) == (sp_out_le - sp_out_ls + 1)
                            if (
                                sp.complete
                                and not sp.folded
                                and not s_clip
                                and not s_inc
                                and not sp.incomplete_line
                                and sp_exact
                            ):
                                sp_rec["complete"] = True
                            else:
                                sp_rec["partial"] = True
                                if not sp_exact and not sp.folded:
                                    sp_rec["compacted"] = True
                            if sp.folded:
                                sp_rec["folded"] = True
                            if sp.redacted or s_red:
                                sp_rec["red"] = True
                                top_ex_red = True
                            sibs_out.append(sp_rec)
                            rem_cap -= len(s_txt.encode("utf-8", "replace")) + 64
                        if sibs_out:
                            item_d["spans"] = sibs_out
                    else:
                        spans_dropped = True
            cand_out.append(item_d)
        edges_out = (
            [
                [s_sym, pt.ref(s_p), rel, d_sym, pt.ref(d_p), ev]
                for s_sym, s_p, rel, d_sym, d_p, ev in edges_raw[:max_ed]
            ]
            if max_ed > 0 and edges_raw
            else []
        )
        rt_out = (
            [{"p": pt.ref(tp), "ev": ev} for tp, ev in rel_tests_raw[:max_rt]]
            if max_rt > 0 and rel_tests_raw
            else []
        )
        impact_out: dict[str, Any] = {}
        if keep_meta and pol.max_bytes >= 2400:
            imp_callers = [
                [pt.ref(cp), int(cln), str(cq)[:64]]
                for cq, cp, cln in impact_callers_raw[:3]
                if cp and cln > 0
            ]
            imp_tests = [pt.ref(tp) for tp, _ev in rel_tests_raw[:2] if tp]
            if imp_callers:
                impact_out["callers"] = imp_callers
            if imp_tests:
                impact_out["tests"] = imp_tests
        outline_out: list[list[Any]] = []
        if keep_outline and outline_raw and pol.max_bytes >= 2400:
            delivered_complete_ranges: set[tuple[int | None, int, int]] = set()
            for it_c in cand_out:
                if it_c.get("complete") and isinstance(it_c.get("ls"), int):
                    delivered_complete_ranges.add((it_c.get("p"), it_c["ls"], it_c["le"]))
                for sp_c in it_c.get("spans", ()):
                    if sp_c.get("complete") and isinstance(sp_c.get("ls"), int):
                        delivered_complete_ranges.add((it_c.get("p"), sp_c["ls"], sp_c["le"]))
            max_ol_b = min(720 if pol.max_bytes >= 8000 else 480, pol.max_bytes // 8)
            used_ol_b = 14
            for o_path, o_qual, o_ls, o_le in outline_raw[: (10 if pol.max_bytes >= 8000 else 6)]:
                p_ref = pt.ref(o_path)
                if any(
                    dp == p_ref and dls <= o_ls and dle >= o_le
                    for dp, dls, dle in delivered_complete_ranges
                ):
                    continue
                rec = [p_ref, o_qual[:64], o_ls, o_le]
                rec_b = len(f'[{p_ref},"{o_qual[:64]}",{o_ls},{o_le}],'.encode())
                if used_ol_b + rec_b > max_ol_b:
                    break
                outline_out.append(rec)
                used_ol_b += rec_b
            if len(outline_out) < 2 and not any(it_c.get("partial") for it_c in cand_out):
                outline_out = []
        causes_out = [redact_production_text(str(c)[:140])[0] for c in causes_raw[:ncau]]
        tests_out = [str(t)[:120] for t in tests_raw[:ntst]]
        http_out = [
            drop_empty({"m": h.get("method"), "r": h.get("route"), "s": h.get("status")})
            for h in http_raw[:nhttp]
        ]

        env = base_envelope(
            resp_type="bug_localization",
            status=res.retrieval_status,
            profile=pol.profile,
            workspace_id=res.workspace_id,
            snapshot_id=res.snapshot_id,
            generation=res.generation,
            freshness=freshness,
            dirty_count=dirty_count,
        )
        env["ranker"] = rm.actual_ranker
        env["mode"] = rm.requested_mode
        if rm.degraded:
            env["deg"] = True
            if rm.fallback_reason:
                env["fb"] = _compact_fallback_reason(rm.fallback_reason, rm.actual_ranker)
        elif rm.requested_mode == "auto":
            env["deg"] = False
        if rm.selection_reason and (rm.requested_mode == "auto" or rm.degraded):
            env["sel"] = rm.selection_reason
        if keep_meta:
            env["anc_ret"] = rm.anchor_retention_enforced
            env["anc_prot"] = rm.protect_direct_anchors
            env["ev_str"] = res.evidence_strength
            env["pool"] = res.total_pool_size
        if isum.get("redacted") or top_ex_red:
            env["red"] = True
        if pt.values:
            env["paths"] = pt.values
        if err_out:
            env["errs"] = err_out
        if tests_out:
            env["fail_tests"] = tests_out
        if fr_out:
            env["frames"] = fr_out
        if causes_out:
            env["causes"] = causes_out
        if http_out:
            env["http"] = http_out
        if edges_out:
            env["edges"] = edges_out
        if rt_out:
            env["tests"] = rt_out
        if keep_meta and verification_hint and pol.max_bytes >= 2400:
            env["ver"] = verification_hint
        if impact_out:
            env["impact"] = impact_out
        if already_ctx_raw:
            env["already_in_ctx"] = already_ctx_raw[:6]
        if outline_out:
            env["outline"] = outline_out
        lim_out = list(notes_raw[:3]) if (keep_lim and notes_raw) else []
        if span_map and ex_added == 0 and "insufficient_budget_excerpts_omitted" not in lim_out:
            lim_out.append("insufficient_budget_excerpts_omitted")
        if lim_out:
            env["lim"] = lim_out[:4]
        env["items"] = cand_out

        drop = {
            "items": max(0, len(cands_all) - nc),
            "errs": max(0, len(errors_raw) - ne),
            "frames": max(0, len(frames_raw) - nf),
            "causes": max(0, len(causes_raw) - ncau),
            "fail_tests": max(0, len(tests_raw) - ntst),
        }
        quality_warnings = [
            w
            for w in res.degraded_reasons[:3]
            if not w.startswith(
                (
                    "fast_unavailable:",
                    "graph_unavailable:",
                    "fast_runtime_error:",
                    "graph_runtime_error:",
                    "fast_bundle_invalid:",
                    "graph_bundle_invalid:",
                )
            )
            and w != rm.fallback_reason
        ]
        cand = _finish(
            env,
            trunc=bool(isum.get("truncated"))
            or nc < count
            or ex_added < len(span_map)
            or spans_dropped
            or any(
                it.get("partial") or any(sp.get("partial") for sp in it.get("spans", ()))
                for it in cand_out
            )
            or len(edges_out) < len(edges_raw)
            or len(rt_out) < len(rel_tests_raw)
            or any(drop.values()),
            dropped=drop,
            warnings=quality_warnings or None,
        )
        doc, raw, est_t, fits = finalize_with_accounting(cand, pol)
        reserve = 100 if ex_added and any(it.get("partial") for it in cand_out) else 0
        if fits and len(raw) + reserve <= pol.max_bytes:
            return doc, raw, est_t

    return _safe_budget_error(
        "bug_localization",
        pol,
        workspace_id=res.workspace_id,
        snapshot_id=res.snapshot_id,
        generation=res.generation,
    )


def pack_symbol_lookup(
    res: SymbolLookupResult,
    budget: BudgetPolicy | str | int | None = None,
    *,
    match_excerpts: dict[int, EvidenceSpan] | None = None,
    match_methods: dict[int, list[dict[str, Any]]] | None = None,
    match_handles: dict[int, dict[str, str]] | None = None,
    already_delivered_ids: set[int] | None = None,
) -> tuple[dict[str, Any], bytes, int]:
    pol = _policy(budget)
    all_m = list(res.matches)
    ex_by_id = match_excerpts or {}
    meth_by_id = match_methods or {}
    hdl_by_id = match_handles or {}
    already_ids = already_delivered_ids or set()
    from ontograph.context_packing.p3_policy import active_p3_policy

    ex_ceiling = (
        (4200 if pol.max_bytes >= 8000 else 3400)
        if active_p3_policy().mcp_ergonomics
        else 2400
    )
    max_ex_cap = max(256, min(ex_ceiling, pol.max_bytes - 650))
    ladder: tuple[tuple[int, bool, int, int], ...] = (
        (len(all_m), True, max_ex_cap, 16),
        (len(all_m), True, min(max_ex_cap, 1200), 10),
        (min(len(all_m), 15), True, min(max_ex_cap, 500), 6),
        (min(len(all_m), 15), True, 0, 6),
        (min(len(all_m), 10), False, 0, 4),
        (min(len(all_m), 5), False, 0, 0),
        (min(len(all_m), 2), False, 0, 0),
        (0, False, 0, 0),
    )
    for k, keep_sig, ex_cap, max_meth in ladder:
        pt = PathTable()
        matches_out: list[dict[str, Any]] = []
        red_any = False
        ex_clipped_any = False
        for m in all_m[:k]:
            item: dict[str, Any] = {
                "id": m.node_id,
                "q": m.qualname,
                "k": m.subtype,
                "p": pt.ref(m.file_path),
                "l": [m.line_start, m.line_end],
                "mk": m.match_kind,
                "ev": compact_ev(m.evidence_kind.value),
                "sig": redact_production_text(m.signature[:120])[0] if keep_sig else None,
            }
            hdls = hdl_by_id.get(m.node_id)
            if hdls:
                if hdls.get("src_exp"):
                    item["src_exp"] = hdls["src_exp"]
                if hdls.get("refs_exp"):
                    item["refs_exp"] = hdls["refs_exp"]
            if (
                (len(all_m) == 1 and not res.ambiguous)
                or m.node_id in ex_by_id
                or m.node_id in meth_by_id
                or m.node_id in already_ids
            ):
                if m.node_id in already_ids:
                    item["already_sent"] = True
                else:
                    meths = meth_by_id.get(m.node_id)
                    sp = ex_by_id.get(m.node_id)
                    if meths and max_meth > 0:
                        item["methods"] = meths[:max_meth]
                        if len(meths) > max_meth:
                            ex_clipped_any = True
                    elif sp is not None and sp.text and ex_cap > 0:
                        sp_lines = sp.text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
                        c_ls, c_le, c_txt, c_red, c_cut, c_inc = clip_lines_preserving_boundaries(
                            sp_lines, 1, len(sp_lines), ex_cap
                        )
                        if c_txt:
                            sym_out_ls = sp.line_start + c_ls - 1
                            sym_out_le = sp.line_start + c_le - 1
                            item["ls"] = sym_out_ls
                            item["le"] = sym_out_le
                            item["ex"] = c_txt
                            sym_exact = count_exact_lines(c_txt) == (sym_out_le - sym_out_ls + 1)
                            if (
                                sp.complete
                                and not c_cut
                                and not c_inc
                                and not sp.incomplete_line
                                and sym_exact
                            ):
                                item["complete"] = True
                            else:
                                item["partial"] = True
                                ex_clipped_any = True
                            if sp.redacted or c_red:
                                item["red"] = True
                                red_any = True
                    elif sp is not None and sp.text and ex_cap == 0:
                        ex_clipped_any = True
            matches_out.append(drop_empty(item))

        env = base_envelope(
            resp_type="symbol_lookup",
            status="OK" if all_m else "NO_MATCH",
            profile=pol.profile,
            workspace_id=res.workspace_id,
            snapshot_id=res.snapshot_id,
            generation=res.generation,
            freshness=res.freshness,
        )
        env["q"] = res.query_symbol[:120]
        env["mode"] = res.match_mode
        if res.ambiguous:
            env["ambig"] = True
        if red_any:
            env["red"] = True
        if pt.values:
            env["paths"] = pt.values
        env["matches"] = matches_out
        if res.coverage_notes:
            note_cap = 4 if (keep_sig or k >= 5 or not all_m) else 2
            env["notes"] = list(res.coverage_notes[:note_cap])
        cand = _finish(
            env,
            trunc=res.truncated or k < len(all_m) or ex_clipped_any,
            dropped={"matches": max(0, len(all_m) - k)},
        )
        doc, raw, est_t, fits = finalize_with_accounting(cand, pol)
        if fits:
            return doc, raw, est_t

    return _safe_budget_error(
        "symbol_lookup",
        pol,
        workspace_id=res.workspace_id,
        snapshot_id=res.snapshot_id,
        generation=res.generation,
    )


def pack_dependency_trace(
    res: DependencyTraceResult,
    budget: BudgetPolicy | str | int | None = None,
    *,
    all_edges_already_sent: bool = False,
) -> tuple[dict[str, Any], bytes, int]:
    pol = _policy(budget)
    confirmed = [e for e in res.edges if e.evidence_kind == "confirmed"]
    inferred = [e for e in res.edges if e.evidence_kind != "confirmed"]
    raw_ordered = confirmed + inferred
    fwd_keys: set[tuple[str, str, str, str, str]] = {
        (e.src_path or "", e.src_symbol, e.relation, e.dst_path or "", e.dst_symbol)
        for e in raw_ordered
        if not e.relation.startswith("REV_")
    }
    seen_edge_keys: set[tuple[str, str, str, str, str]] = set()
    ordered_edges = []
    for e in raw_ordered:
        if e.relation.startswith("REV_"):
            base_rel = e.relation[4:]
            rev_fwd = (e.dst_path or "", e.dst_symbol, base_rel, e.src_path or "", e.src_symbol)
            if rev_fwd in fwd_keys:
                continue
        ekey = (e.src_path or "", e.src_symbol, e.relation, e.dst_path or "", e.dst_symbol)
        if ekey in seen_edge_keys:
            continue
        seen_edge_keys.add(ekey)
        ordered_edges.append(e)

    all_unres = list(res.unresolved_refs)
    all_cycles = list(res.cycles_detected)
    unres_cap = 3 if pol.max_tokens <= 1600 else 8

    ladder = [
        (len(ordered_edges), min(len(all_unres), unres_cap), len(all_cycles)),
        (min(len(ordered_edges), 32), min(len(all_unres), unres_cap), min(len(all_cycles), 4)),
        (
            min(len(ordered_edges), 16),
            min(len(all_unres), min(3, unres_cap)),
            min(len(all_cycles), 2),
        ),
        (min(len(ordered_edges), 8), min(len(all_unres), 2), 1),
        (min(len(ordered_edges), 4), 0, 1),
        (0, 0, 0),
    ]
    for ne, nu, nc in ladder:
        pt = PathTable()
        edges_out = [
            [
                e.src_symbol,
                pt.ref(e.src_path),
                e.relation,
                e.dst_symbol,
                pt.ref(e.dst_path),
                e.hop,
                round(e.confidence, 2),
                compact_ev(e.evidence_kind),
            ]
            for e in ordered_edges[:ne]
        ]
        red_any = False
        unres_out = []
        for u in all_unres[:nu]:
            raw_nm, rc_u, _ = redact_production_text(str(u.get("raw_name") or ""))
            if rc_u > 0:
                red_any = True
            unres_out.append(
                [pt.ref(u.get("source_file")), raw_nm[:48], u.get("resolution_status")]
            )
        env = base_envelope(
            resp_type="dependency_trace",
            status="OK" if res.seed_matches else "NO_MATCH",
            profile=pol.profile,
            workspace_id=res.workspace_id,
            snapshot_id=res.snapshot_id,
            generation=res.generation,
            freshness=res.freshness,
        )
        env["seed"] = res.seed_query[:120]
        env["dir"] = res.direction
        env["depth"] = res.max_depth
        if res.ambiguous_seeds:
            env["ambig"] = True
        if red_any:
            env["red"] = True
        if pt.values:
            env["paths"] = pt.values
        env["edges"] = edges_out
        if all_cycles[:nc]:
            env["cycles"] = [list(c[:8]) for c in all_cycles[:nc]]
        if all_unres:
            env["unres_cnt"] = len(all_unres)
        if unres_out:
            env["unres"] = unres_out
        if all_edges_already_sent:
            env["already_sent"] = True
        env["note"] = (
            "all_edges_already_delivered"
            if all_edges_already_sent
            else (
                "no_static_callers_found_not_proof_of_none"
                if not ordered_edges
                else "static_only_not_exhaustive"
            )
        )
        cand = _finish(
            env,
            trunc=res.truncated or ne < len(ordered_edges) or nu < len(all_unres),
            dropped={
                "edges": max(0, len(ordered_edges) - ne),
                "unres": max(0, len(all_unres) - nu),
                "cycles": max(0, len(all_cycles) - nc),
            },
        )
        doc, raw, est_t, fits = finalize_with_accounting(cand, pol)
        if fits:
            return doc, raw, est_t

    return _safe_budget_error(
        "dependency_trace",
        pol,
        workspace_id=res.workspace_id,
        snapshot_id=res.snapshot_id,
        generation=res.generation,
    )


def pack_change_impact(
    res: ChangeImpactResult,
    budget: BudgetPolicy | str | int | None = None,
) -> tuple[dict[str, Any], bytes, int]:
    """Pack `ChangeImpactResult` prioritizing direct -> routes/data -> tests -> transitive."""
    pol = _policy(budget)
    d_all = list(res.direct_dependents)
    t_all = list(res.transitive_dependents)
    r_all = list(res.affected_routes)
    da_all = list(res.affected_data_entities)
    ts_all = list(res.affected_tests)
    cy_all = list(res.cycles_detected)

    ladder = [
        (len(d_all), len(r_all), len(da_all), len(ts_all), len(t_all), len(cy_all)),
        (min(len(d_all), 16), 8, 8, 8, 8, 3),
        (min(len(d_all), 8), 4, 4, 4, 4, 2),
        (min(len(d_all), 4), 2, 2, 2, 0, 1),
        (min(len(d_all), 2), 1, 1, 1, 0, 0),
        (0, 0, 0, 0, 0, 0),
    ]
    for nd, nr, nda, nts, nt, ncy in ladder:
        pt = PathTable()
        direct_out = [
            drop_empty(
                {
                    "q": x.get("qualname"),
                    "p": pt.ref(x.get("file_path")),
                    "r": x.get("via_relation"),
                    "ev": compact_ev(x.get("evidence_kind")),
                }
            )
            for x in d_all[:nd]
        ]
        trans_out = [
            drop_empty(
                {
                    "q": x.get("qualname"),
                    "p": pt.ref(x.get("file_path")),
                    "h": x.get("hop"),
                    "ev": compact_ev(x.get("evidence_kind")),
                }
            )
            for x in t_all[:nt]
        ]
        routes_out = [
            drop_empty({"q": x.get("qualname"), "p": pt.ref(x.get("file_path"))})
            for x in r_all[:nr]
        ]
        data_out = [
            drop_empty({"q": x.get("qualname"), "p": pt.ref(x.get("file_path"))})
            for x in da_all[:nda]
        ]
        tests_out = [
            {"p": pt.ref(x.get("file_path")), "ev": compact_ev(x.get("evidence_kind"))}
            for x in ts_all[:nts]
        ]
        env = base_envelope(
            resp_type="change_impact",
            status="OK" if res.targets else "NO_MATCH",
            profile=pol.profile,
            workspace_id=res.workspace_id,
            snapshot_id=res.snapshot_id,
            generation=res.generation,
            freshness=res.freshness,
        )
        env["targets"] = [
            t.get("query_target") or t.get("qualname") for t in res.targets[:4]
        ]
        if pt.values:
            env["paths"] = pt.values
        env["direct"] = direct_out
        if routes_out:
            env["routes"] = routes_out
        if data_out:
            env["data"] = data_out
        if tests_out:
            env["tests"] = tests_out
        if trans_out:
            env["trans"] = trans_out
        if cy_all[:ncy]:
            env["cycles"] = [list(c[:8]) for c in cy_all[:ncy]]
        if res.risk_notes:
            env["risk"] = list(res.risk_notes[:4])
        env["note"] = "static_only_not_exhaustive"
        cand = _finish(
            env,
            trunc=res.truncated
            or nd < len(d_all)
            or nt < len(t_all)
            or nts < len(ts_all),
            dropped={
                "direct": max(0, len(d_all) - nd),
                "trans": max(0, len(t_all) - nt),
                "tests": max(0, len(ts_all) - nts),
                "routes": max(0, len(r_all) - nr),
                "data": max(0, len(da_all) - nda),
            },
        )
        doc, raw, est_t, fits = finalize_with_accounting(cand, pol)
        if fits:
            return doc, raw, est_t

    return _safe_budget_error(
        "change_impact",
        pol,
        workspace_id=res.workspace_id,
        snapshot_id=res.snapshot_id,
        generation=res.generation,
    )


def pack_expansion_result(
    res: ExpandedContextResult,
    budget: BudgetPolicy | str | int | None = None,
) -> tuple[dict[str, Any], bytes, int]:
    """Pack `ExpandedContextResult` under the exact same budget & redaction policy."""
    pol = _policy(budget)
    raw_payload = dict(res.payload)
    redacted_flag = res.redacted
    if "excerpt" in raw_payload and isinstance(raw_payload["excerpt"], str):
        safe_ex, rc, _ = redact_production_text(raw_payload["excerpt"])
        raw_payload["excerpt"] = safe_ex
        redacted_flag = redacted_flag or rc > 0

    ex_caps = [max(0, pol.max_bytes - 256), 1600, 800, 300, 120, 0]
    for cap_b in ex_caps:
        pay = dict(raw_payload)
        was_clipped = False
        if "excerpt" in pay and isinstance(pay["excerpt"], str) and pay["excerpt"]:
            ex_lines = pay["excerpt"].replace("\r\n", "\n").replace("\r", "\n").split("\n")
            base_ls = (
                int(pay["lines"][0])
                if isinstance(pay.get("lines"), list) and len(pay["lines"]) >= 1
                else 1
            )
            c_ls, c_le, clipped, rc_c, was_clipped, inc_ln = clip_lines_preserving_boundaries(
                ex_lines, 1, len(ex_lines), cap_b
            )
            redacted_flag = redacted_flag or rc_c
            pay["excerpt"] = clipped
            if pay.get("lines"):
                pay["lines"] = [base_ls + c_ls - 1, base_ls + c_le - 1] if clipped else []
            if was_clipped or inc_ln:
                pay.pop("eof", None)
                pay["partial"] = True
        if cap_b <= 300 and isinstance(pay.get("symbols"), list):
            pay["symbols"] = pay["symbols"][:4]
        if cap_b == 0 and isinstance(pay.get("edges"), list):
            pay["edges"] = pay["edges"][:4]

        env = base_envelope(
            resp_type="expansion",
            status=res.status,
            profile=pol.profile,
            workspace_id=res.workspace_id,
            snapshot_id=res.snapshot_id,
            generation=res.generation,
        )
        env["kind"] = res.target_kind
        env["key"] = res.target_key
        if res.handle_token:
            env["h"] = res.handle_token[:48]
        if redacted_flag:
            env["red"] = True
        if res.reason:
            env["reason"] = res.reason
        if pay:
            env["data"] = drop_empty(pay)
        cand = _finish(env, trunc=was_clipped, dropped={})
        doc, raw, est_t, fits = finalize_with_accounting(cand, pol)
        if fits:
            return doc, raw, est_t

    return _safe_budget_error(
        "expansion",
        pol,
        workspace_id=res.workspace_id,
        snapshot_id=res.snapshot_id,
        generation=res.generation,
    )


def pack_status_or_error(
    payload: dict[str, Any],
    budget: BudgetPolicy | str | int | None = None,
    *,
    status: str | None = None,
    error_reason: str | None = None,
    hint: str | None = None,
) -> tuple[dict[str, Any], bytes, int]:
    """Pack index status or operational error dictionary into bounded universal envelope."""
    pol = _policy(budget)
    st = status or ("OK" if payload.get("ready", True) else "NOT_READY")
    env = base_envelope(
        resp_type="status_error",
        status=st,
        profile=pol.profile,
        workspace_id=str(payload.get("workspace_id", "")),
        snapshot_id=str(payload.get("snapshot_id", "")),
        generation=int(payload.get("generation", 0) or 0),
        freshness=str(payload.get("freshness", "")) or None,
        dirty_count=int(payload.get("dirty_count", 0) or 0),
        untrusted_data=False,
    )
    if error_reason:
        env["err"] = redact_production_text(str(error_reason)[:180])[0]
    if hint:
        env["hint"] = str(hint)[:120]
    for keep_details in (True, False):
        e = dict(env)
        if keep_details:
            for src_k, dst_k in (
                ("lifecycle", "lc"),
                ("indexed_files", "files"),
                ("distinct_canonical_edges", "edges"),
                ("lexical_ready", "lex"),
                ("structural_ready", "struct"),
                ("languages", "langs"),
                ("degraded_reasons", "warn"),
            ):
                if src_k in payload and payload[src_k] not in (None, [], {}):
                    e[dst_k] = payload[src_k]
        cand = _finish(e, trunc=not keep_details, dropped={})
        doc, raw, est_t, fits = finalize_with_accounting(cand, pol)
        if fits:
            return doc, raw, est_t

    return _safe_budget_error(
        "status_error",
        pol,
        workspace_id=str(payload.get("workspace_id", "")),
        snapshot_id=str(payload.get("snapshot_id", "")),
        generation=int(payload.get("generation", 0) or 0),
    )


__all__ = [
    "pack_bug_localization",
    "pack_change_impact",
    "pack_codebase_context",
    "pack_dependency_trace",
    "pack_expansion_result",
    "pack_status_or_error",
    "pack_symbol_lookup",
    "pack_task_context",
]
