from __future__ import annotations

import json
from dataclasses import dataclass

from ontograph.context_packing.excerpts import EvidenceSpan
from ontograph.context_packing.p3_policy import active_p3_policy

_PASSIVE_KIND_NAMES: frozenset[str] = frozenset(
    {"interface", "type", "type_alias", "enum", "struct", "typedef", "protocol", "record"}
)
_GENERIC_ROOT_SEGMENTS: frozenset[str] = frozenset(
    {"src", "pkg", "packages", "internal", "lib", "libs", "cmd", "app", "apps", "modules"}
)
_NON_PROD_PLANNER_CATS: frozenset[str] = frozenset(
    {"generated", "fixture_mock", "vendor", "example_tutorial", "docs"}
)


def structural_subtree_key(path: str) -> str:
    """Return a language-agnostic architectural subtree key for a relative repo path."""
    parts = [p for p in path.replace("\\", "/").split("/") if p]
    if len(parts) <= 1:
        return ""
    if parts[0].lower() in _GENERIC_ROOT_SEGMENTS and len(parts) >= 3:
        return f"{parts[0].lower()}/{parts[1].lower()}"
    return parts[0].lower()


@dataclass(frozen=True)
class PlanCandidate:
    key: str
    path: str
    span: EvidenceSpan
    concepts: frozenset[str]
    file_rank: int
    connected: bool = False
    is_primary: bool = False
    is_hub: bool = False
    base_score: float = 0.0
    detail_level: str = "full"
    is_callee_of_primary: bool = False
    is_substantive: bool = True
    is_exact_query_symbol: bool = False
    subtree: str = ""
    source_category: str = "production"
    is_caller_of_primary: bool = False
    is_cross_file_neighbor: bool = False


@dataclass(frozen=True)
class OutlineEntry:
    path: str
    qualname: str
    line_start: int
    line_end: int
    score: float = 0.0


@dataclass(frozen=True)
class PlannedBundle:
    selected_spans: tuple[PlanCandidate, ...]
    outline: tuple[OutlineEntry, ...]
    estimated_bytes: int
    covered_concepts: frozenset[str]


def _candidate_serialized_bytes(cand: PlanCandidate) -> int:
    text_b = len(cand.span.text.encode("utf-8", "replace"))
    meta_b = 56 + len(cand.span.qualname.encode("utf-8", "replace"))
    return text_b + meta_b


def _is_substantive_span(cand: PlanCandidate) -> bool:
    if not cand.is_substantive:
        return False
    text = cand.span.text or ""
    non_empty = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if (
        not cand.is_primary
        and cand.span.provenance != "anchor"
        and len(non_empty) <= 3
        and any(
            "NotImplementedError" in ln or ln in ("pass", "...", "return;", "return None")
            for ln in non_empty
        )
    ):
        return False
    if cand.is_primary or cand.is_callee_of_primary:
        return True
    if cand.span.provenance == "anchor" or cand.span.whole_file:
        return True
    if cand.span.provenance == "sibling":
        if cand.concepts and len(non_empty) >= 2:
            return True
        return len(non_empty) >= 4 or len(text.encode("utf-8", "replace")) >= 140
    if len(non_empty) >= 2:
        return True
    return len(text.encode("utf-8", "replace")) >= 80


def _marginal_utility(
    cand: PlanCandidate,
    covered_concepts: set[str],
    covered_paths: set[str],
    covered_subtrees: set[str] | None = None,
    *,
    request_cost_aware: bool = True,
) -> float:
    novel = len(cand.concepts - covered_concepts)
    same_file = cand.path in covered_paths
    cand_sub = cand.subtree or structural_subtree_key(cand.path)
    novel_subtree = bool(
        request_cost_aware
        and cand_sub
        and covered_subtrees is not None
        and cand_sub not in covered_subtrees
    )
    u = (4.5 if request_cost_aware else 4.0) * novel
    if not same_file:
        u += 6.5 if (cand.file_rank <= 3 and not cand.span.folded and novel >= 1) else 3.5
    if cand.connected:
        u += 3.5 if (request_cost_aware and not same_file) else 2.5
    if cand.is_callee_of_primary or cand.is_caller_of_primary:
        if request_cost_aware:
            # Avoids an extra inspect_symbol/expand_context follow-up turn for a directly
            # connected causal caller or callee.
            u += 6.0 if (cand.concepts or cand.is_cross_file_neighbor) else 2.5
        else:
            u += 5.0 if cand.concepts else 2.0
    if novel_subtree and novel >= 1 and cand.source_category == "production":
        # Covering a second matched architectural subtree (e.g., frontend + backend or
        # caller module + provider module) avoids multi-turn cross-layer search loops.
        u += 5.5 if not cand.span.folded else 2.0
    if cand.is_exact_query_symbol and not cand.span.folded:
        u += 7.0
    if request_cost_aware and (cand.span.complete or cand.span.whole_file) and not cand.span.folded:
        # Complete original spans reduce follow-up expand_context recovery turns.
        u += 2.5
    u += 3.0 / max(1, cand.file_rank)
    u += min(12.0, max(0.0, cand.base_score) * 0.22)
    u += min(4.0, 0.8 * len(cand.concepts))
    if same_file and not cand.is_callee_of_primary and not cand.is_caller_of_primary and novel == 0:
        u -= 0.8 if cand.base_score >= 25.0 else 2.0
    if (
        not cand.is_primary
        and not cand.concepts
        and not cand.is_cross_file_neighbor
        and cand.span.provenance != "anchor"
    ):
        u -= 3.0
    if (
        not cand.is_primary
        and cand.span.provenance != "anchor"
        and _is_passive_field_only_container(cand)
    ):
        u -= 9.0
    if (
        request_cost_aware
        and not cand.is_primary
        and cand.span.provenance != "anchor"
        and cand.source_category in _NON_PROD_PLANNER_CATS
    ):
        u -= 10.0
    if not _is_substantive_span(cand):
        u -= 6.0
    if not cand.is_primary and cand.span.folded:
        u -= 5.5 if request_cost_aware else 4.5
    if cand.is_hub:
        u -= 2.5
    return u


def same_path_check(cand: PlanCandidate, covered_paths: set[str]) -> bool:
    return cand.path in covered_paths


def _is_passive_field_only_container(cand: PlanCandidate) -> bool:
    """Detect tiny field-only type/struct declarations (e.g., Go structs mapped to 'class')."""
    kind_low = (cand.span.kind or "").lower()
    if kind_low in _PASSIVE_KIND_NAMES:
        return True
    if kind_low != "class":
        return False
    text = cand.span.text or ""
    non_empty = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(non_empty) > 6:
        return False
    if "(" in text or "=>" in text:
        return False
    return not any(
        kw in text
        for kw in ("if ", "for ", "while ", "switch ", "return", "throw ", "raise ", "try ")
    )


def _is_behavioral_rank1_floor(cand: PlanCandidate) -> bool:
    if _is_passive_field_only_container(cand):
        return False
    return _is_substantive_span(cand)


def _public_backfill_bonus(cand: PlanCandidate) -> float:
    short_nm = cand.span.qualname.rsplit(".", 1)[-1] if cand.span.qualname else ""
    is_priv = short_nm.startswith("_") and not (
        short_nm.startswith("__") and short_nm.endswith("__")
    )
    sp_lines = max(1, cand.span.line_end - cand.span.line_start + 1)
    if not is_priv and sp_lines >= 10:
        return 6.0
    if is_priv and sp_lines < 8:
        return -6.0
    return 0.0


def plan_evidence_bundle(
    candidates: list[PlanCandidate],
    *,
    max_evidence_bytes: int,
    min_denom: int = 480,
    max_files: int = 3,
    max_spans_per_file: int = 2,
    high_confidence: bool = False,
    high_conf_max_bytes: int = 4_000,
    dedup_repeat: bool = False,
    tiny_repo: bool = False,
) -> PlannedBundle:
    if not candidates or max_evidence_bytes <= 0:
        return PlannedBundle((), (), 0, frozenset())

    remaining_pool = list(candidates)
    prim_idx = next((i for i, c in enumerate(remaining_pool) if c.is_primary), 0)
    prim_cand = remaining_pool[prim_idx]
    if prim_cand.file_rank >= 3 and prim_cand.span.provenance != "anchor":
        r1_idxs = [
            i
            for i, c in enumerate(remaining_pool)
            if c.file_rank == 1 and _is_behavioral_rank1_floor(c)
        ]
        if r1_idxs:
            prim_idx = max(
                r1_idxs,
                key=lambda i: remaining_pool[i].base_score
                + _public_backfill_bonus(remaining_pool[i]),
            )
    primary = remaining_pool.pop(prim_idx)

    selected: list[PlanCandidate] = [primary]
    used_bytes = _candidate_serialized_bytes(primary)
    covered_concepts: set[str] = set(primary.concepts)
    covered_paths: set[str] = {primary.path}
    prim_sub = primary.subtree or structural_subtree_key(primary.path)
    covered_subtrees: set[str] = {prim_sub} if prim_sub else set()
    spans_per_file: dict[str, int] = {primary.path: 1}
    used_ranges: dict[str, list[tuple[int, int]]] = {
        primary.path: [(primary.span.line_start, primary.span.line_end)]
    }

    p3 = active_p3_policy()
    rc_aware = p3.request_cost_planner
    prim_lines = max(1, primary.span.line_end - primary.span.line_start + 1)
    prim_complete = bool(primary.span.complete or primary.span.whole_file)
    has_xfile_causal_novel = rc_aware and any(
        c.path != primary.path
        and c.source_category == "production"
        and _is_substantive_span(c)
        and not _is_passive_field_only_container(c)
        and (
            ((c.connected or c.is_cross_file_neighbor) and bool(c.concepts - covered_concepts))
            or (
                bool(c.subtree or structural_subtree_key(c.path))
                and (c.subtree or structural_subtree_key(c.path)) not in covered_subtrees
                and len(c.concepts - covered_concepts) >= 1
            )
        )
        for c in remaining_pool
    )
    hc_active = bool(
        (high_confidence or tiny_repo)
        and prim_complete
        and not dedup_repeat
        and not has_xfile_causal_novel
    )
    tiny_ambig_only = bool(tiny_repo and not high_confidence)
    prim_needs_self_backfill = (not primary.span.whole_file) and (prim_lines < 15)
    if hc_active:
        eff_budget = min(
            max_evidence_bytes,
            max(used_bytes + 400, high_conf_max_bytes)
            if primary.span.whole_file
            else max(used_bytes + 2_200, high_conf_max_bytes),
        )
    elif dedup_repeat:
        eff_budget = min(max_evidence_bytes, max(used_bytes + 400, 2_000))
    else:
        eff_budget = max_evidence_bytes

    # Dynamic file-cap expansion within the same byte budget when an extra file brings a
    # verified cross-file causal hop or an uncovered matched architectural subtree.
    dyn_max_files = max_files + (1 if (rc_aware and max_files >= 3 and not hc_active) else 0)

    if not hc_active and primary.file_rank != 1 and len(covered_paths) < max_files:
        r1_floor_idxs = [
            i
            for i, c in enumerate(remaining_pool)
            if c.file_rank == 1
            and c.path not in covered_paths
            and _is_behavioral_rank1_floor(c)
            and used_bytes + _candidate_serialized_bytes(c) <= eff_budget
        ]
        if r1_floor_idxs:
            r1_best_i = max(
                r1_floor_idxs,
                key=lambda i: remaining_pool[i].base_score
                + _public_backfill_bonus(remaining_pool[i]),
            )
            r1_chosen = remaining_pool.pop(r1_best_i)
            selected.append(r1_chosen)
            used_bytes += _candidate_serialized_bytes(r1_chosen)
            covered_concepts |= r1_chosen.concepts
            covered_paths.add(r1_chosen.path)
            r1_sub = r1_chosen.subtree or structural_subtree_key(r1_chosen.path)
            if r1_sub:
                covered_subtrees.add(r1_sub)
            spans_per_file[r1_chosen.path] = spans_per_file.get(r1_chosen.path, 0) + 1
            used_ranges.setdefault(r1_chosen.path, []).append(
                (r1_chosen.span.line_start, r1_chosen.span.line_end)
            )

    while remaining_pool and used_bytes < eff_budget:
        best_idx = -1
        best_eff = -1.0
        best_u = 0.0
        best_cost = 0
        best_tie: tuple[int, str, int, str] = (10**9, "", 10**9, "")
        for idx, cand in enumerate(remaining_pool):
            cand_sub = cand.subtree or structural_subtree_key(cand.path)
            cand_novel_sub = bool(cand_sub and cand_sub not in covered_subtrees)
            if cand.path not in covered_paths:
                if len(covered_paths) >= dyn_max_files:
                    continue
                if len(covered_paths) >= max_files and not (
                    rc_aware
                    and cand.source_category == "production"
                    and not cand.span.folded
                    and _is_substantive_span(cand)
                    and (
                        cand.is_cross_file_neighbor
                        or cand.is_callee_of_primary
                        or cand.is_caller_of_primary
                        or (cand_novel_sub and len(cand.concepts - covered_concepts) >= 1)
                    )
                ):
                    continue
            if spans_per_file.get(cand.path, 0) >= max_spans_per_file:
                continue
            if hc_active:
                if cand.path != primary.path:
                    novel_hc = len(cand.concepts - covered_concepts)
                    cand_b_hc = _candidate_serialized_bytes(cand)
                    is_direct_xfile_hop = bool(
                        rc_aware
                        and (cand.is_callee_of_primary or cand.is_caller_of_primary)
                        and cand.is_cross_file_neighbor
                        and not cand.span.folded
                        and cand_b_hc <= 1_800
                    )
                    if (
                        high_confidence
                        and primary.span.whole_file
                        and not is_direct_xfile_hop
                        and (novel_hc == 0 or (cand.span.folded and not cand.connected))
                    ):
                        continue
                    allow_hc_xfile = (
                        cand.span.provenance == "anchor"
                        or is_direct_xfile_hop
                        or (
                            not primary.span.whole_file
                            and cand.is_exact_query_symbol
                            and cand.file_rank <= 4
                            and not cand.span.folded
                            and cand_b_hc <= 800
                        )
                        or (
                            cand.connected
                            and novel_hc >= 1
                            and (
                                cand.base_score >= primary.base_score * 0.55
                                or (novel_hc >= 2 and cand.base_score >= primary.base_score * 0.35)
                                or (tiny_ambig_only and novel_hc >= 2)
                            )
                            and cand_b_hc <= 1_400
                        )
                        or (
                            not primary.span.whole_file
                            and cand.file_rank <= 3
                            and not cand.span.folded
                            and (
                                novel_hc >= 1
                                or (
                                    bool(cand.concepts)
                                    and cand.base_score >= primary.base_score * 0.35
                                )
                            )
                            and cand.base_score >= primary.base_score * 0.35
                            and cand_b_hc <= 1_200
                        )
                        or (
                            cand.connected
                            and cand.file_rank <= 2
                            and novel_hc >= 1
                            and cand.base_score >= primary.base_score * 0.42
                            and cand_b_hc <= 800
                            and used_bytes + cand_b_hc <= min(eff_budget, 2_500)
                        )
                        or (
                            tiny_ambig_only
                            and cand.file_rank <= 2
                            and cand.base_score >= primary.base_score * 0.85
                            and used_bytes + cand_b_hc <= min(eff_budget, 3_600)
                        )
                    )
                    if not allow_hc_xfile:
                        continue
                else:
                    if primary.span.whole_file:
                        continue
                    novel_self = len(cand.concepts - covered_concepts)
                    if (
                        not prim_needs_self_backfill
                        and not cand.is_callee_of_primary
                        and novel_self == 0
                        and cand.base_score < primary.base_score * 0.65
                    ):
                        continue
            c_ls, c_le = cand.span.line_start, cand.span.line_end
            if any(not (c_le < rs or c_ls > re_) for rs, re_ in used_ranges.get(cand.path, ())):
                continue
            cost = _candidate_serialized_bytes(cand)
            if used_bytes + cost > eff_budget:
                continue
            if (
                not same_path_check(cand, covered_paths)
                and not _is_substantive_span(cand)
                and any(
                    c2.path not in covered_paths and _is_substantive_span(c2)
                    for c2 in remaining_pool
                    if c2 is not cand
                )
            ):
                continue
            if (
                primary.span.whole_file
                and primary.file_rank == 1
                and cand.path != primary.path
                and not cand.connected
                and not cand.is_exact_query_symbol
                and not (rc_aware and cand_novel_sub and len(cand.concepts - covered_concepts) >= 1)
                and cand.span.provenance != "anchor"
                and primary.base_score > 0.0
                and cand.base_score < primary.base_score * 0.55
            ):
                continue
            if (
                not hc_active
                and cand.path != primary.path
                and not cand.connected
                and not (rc_aware and cand_novel_sub and len(cand.concepts - covered_concepts) >= 1)
                and cand.span.provenance != "anchor"
                and primary.base_score > 0.0
                and cand.base_score < primary.base_score * 0.35
            ):
                continue
            u = _marginal_utility(
                cand,
                covered_concepts,
                covered_paths,
                covered_subtrees,
                request_cost_aware=rc_aware,
            )
            if u <= 0.5:
                continue
            eff = u / (max(cost, min_denom) ** 0.35)
            tie = (cand.file_rank, cand.path, cand.span.line_start, cand.span.qualname)
            if (
                eff > best_eff
                or (eff == best_eff and u > best_u)
                or (eff == best_eff and u == best_u and tie < best_tie)
            ):
                best_eff = eff
                best_u = u
                best_idx = idx
                best_cost = cost
                best_tie = tie
        if best_idx < 0:
            break
        chosen = remaining_pool.pop(best_idx)
        selected.append(chosen)
        used_bytes += best_cost
        covered_concepts |= chosen.concepts
        covered_paths.add(chosen.path)
        ch_sub = chosen.subtree or structural_subtree_key(chosen.path)
        if ch_sub:
            covered_subtrees.add(ch_sub)
        spans_per_file[chosen.path] = spans_per_file.get(chosen.path, 0) + 1
        used_ranges.setdefault(chosen.path, []).append(
            (chosen.span.line_start, chosen.span.line_end)
        )

    inline_ref = min(eff_budget, 9_800)
    fill_trigger = int(inline_ref * 0.75)
    fill_target = int(inline_ref * 0.85)
    allow_backfill = (not dedup_repeat) and ((not hc_active) or prim_needs_self_backfill)
    if allow_backfill and remaining_pool and used_bytes < fill_trigger and max_spans_per_file >= 2:
        fill_cap = max(max_spans_per_file, 4)
        while remaining_pool and used_bytes < fill_target:
            best_idx = -1
            best_score = -1e9
            best_cost = 0
            best_tie = (10**9, "", 10**9, "")
            for idx, cand in enumerate(remaining_pool):
                if hc_active and cand.path != primary.path:
                    continue
                if primary.span.whole_file and cand.path != primary.path and not cand.connected:
                    continue
                novel_c = cand.concepts - covered_concepts
                is_top12_backfill = (
                    (cand.path == primary.path or cand.file_rank <= 2)
                    and spans_per_file.get(cand.path, 0) < (4 if cand.file_rank == 1 else 3)
                    and cand.base_score > 0.0
                )
                if (
                    not novel_c
                    and not cand.is_callee_of_primary
                    and not cand.is_primary
                    and not is_top12_backfill
                ):
                    continue
                if cand.path not in covered_paths and not (
                    (cand.connected or cand.file_rank <= 2) and len(covered_paths) < max_files
                ):
                    continue
                if spans_per_file.get(cand.path, 0) >= fill_cap:
                    continue
                if _is_passive_field_only_container(cand):
                    continue
                if cand.span.folded:
                    continue
                if not _is_substantive_span(cand):
                    continue
                c_ls, c_le = cand.span.line_start, cand.span.line_end
                if any(not (c_le < rs or c_ls > re_) for rs, re_ in used_ranges.get(cand.path, ())):
                    continue
                cost = _candidate_serialized_bytes(cand)
                if used_bytes + cost > eff_budget:
                    continue
                sc_fill = cand.base_score + 4.0 * len(novel_c) + _public_backfill_bonus(cand)
                if cand.is_callee_of_primary:
                    sc_fill += 6.0
                if cand.path == primary.path or cand.file_rank == 1:
                    sc_fill += 4.0
                elif cand.file_rank == 2:
                    sc_fill += 2.0
                tie = (cand.file_rank, cand.path, cand.span.line_start, cand.span.qualname)
                if sc_fill > best_score or (sc_fill == best_score and tie < best_tie):
                    best_score = sc_fill
                    best_idx = idx
                    best_cost = cost
                    best_tie = tie
            if best_idx < 0:
                break
            chosen = remaining_pool.pop(best_idx)
            selected.append(chosen)
            used_bytes += best_cost
            covered_concepts |= chosen.concepts
            covered_paths.add(chosen.path)
            spans_per_file[chosen.path] = spans_per_file.get(chosen.path, 0) + 1
            used_ranges.setdefault(chosen.path, []).append(
                (chosen.span.line_start, chosen.span.line_end)
            )

    return PlannedBundle(
        selected_spans=tuple(selected),
        outline=(),
        estimated_bytes=used_bytes,
        covered_concepts=frozenset(covered_concepts),
    )


def build_conditional_outline(
    unseen_entries: list[OutlineEntry],
    delivered_spans: list[EvidenceSpan],
    *,
    max_outline_bytes: int = 480,
    max_items: int = 6,
    has_partial: bool = False,
    has_ambiguity: bool = False,
) -> tuple[OutlineEntry, ...]:
    if not unseen_entries or max_outline_bytes < 48:
        return ()

    delivered_complete: dict[str, list[tuple[int, int]]] = {}
    for sp in delivered_spans:
        if sp.complete:
            delivered_complete.setdefault(sp.path, []).append((sp.line_start, sp.line_end))

    filtered: list[OutlineEntry] = []
    seen_keys: set[tuple[str, str, int, int]] = set()
    for ent in sorted(
        unseen_entries, key=lambda e: (-e.score, e.path, e.line_start, e.qualname)
    ):
        if not ent.qualname:
            continue
        k = (ent.path, ent.qualname, ent.line_start, ent.line_end)
        if k in seen_keys:
            continue
        if any(
            rs <= ent.line_start and re_ >= ent.line_end
            for rs, re_ in delivered_complete.get(ent.path, ())
        ):
            continue
        seen_keys.add(k)
        filtered.append(ent)

    if not has_partial and not has_ambiguity and len(filtered) < 2:
        return ()

    chosen: list[OutlineEntry] = []
    used_b = 14
    for ent in filtered:
        if len(chosen) >= max_items:
            break
        rec_b = len(
            json.dumps(
                [0, ent.qualname[:64], ent.line_start, ent.line_end],
                separators=(",", ":"),
            ).encode("utf-8")
        ) + 1
        if used_b + rec_b > max_outline_bytes:
            break
        chosen.append(ent)
        used_b += rec_b

    if not has_partial and not has_ambiguity and len(chosen) < 2:
        return ()
    return tuple(chosen)


def compare_planner_variants(
    candidates: list[PlanCandidate],
    *,
    max_evidence_bytes: int,
    min_denom: int = 160,
) -> dict[str, dict[str, int]]:
    marginal = plan_evidence_bundle(
        candidates, max_evidence_bytes=max_evidence_bytes, min_denom=min_denom
    )
    ordered_sel: list[PlanCandidate] = []
    used = 0
    cov: set[str] = set()
    for c in candidates:
        cost = _candidate_serialized_bytes(c)
        if not ordered_sel or used + cost <= max_evidence_bytes:
            ordered_sel.append(c)
            used += cost
            cov |= c.concepts
    return {
        "marginal": {
            "spans": len(marginal.selected_spans),
            "files": len({c.path for c in marginal.selected_spans}),
            "bytes": marginal.estimated_bytes,
            "covered_concepts": len(marginal.covered_concepts),
        },
        "ordered_greedy": {
            "spans": len(ordered_sel),
            "files": len({c.path for c in ordered_sel}),
            "bytes": used,
            "covered_concepts": len(cov),
        },
    }


__all__ = [
    "OutlineEntry",
    "PlanCandidate",
    "PlannedBundle",
    "build_conditional_outline",
    "compare_planner_variants",
    "plan_evidence_bundle",
    "structural_subtree_key",
]
