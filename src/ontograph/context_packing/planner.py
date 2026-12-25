from __future__ import annotations

import json
from dataclasses import dataclass

from ontograph.context_packing.excerpts import EvidenceSpan

_PASSIVE_KIND_NAMES: frozenset[str] = frozenset(
    {"interface", "type", "type_alias", "enum", "struct", "typedef", "protocol", "record"}
)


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
    if cand.is_primary or cand.is_callee_of_primary:
        return True
    if cand.span.provenance == "anchor" or cand.span.whole_file:
        return True
    text = cand.span.text or ""
    non_empty = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(non_empty) <= 3 and any(
        "NotImplementedError" in ln or ln in ("pass", "...", "return;", "return None")
        for ln in non_empty
    ):
        return False
    if cand.span.provenance == "sibling":
        return len(non_empty) >= 4 or len(text.encode("utf-8", "replace")) >= 140
    if len(non_empty) >= 2:
        return True
    return len(text.encode("utf-8", "replace")) >= 80


def _marginal_utility(
    cand: PlanCandidate,
    covered_concepts: set[str],
    covered_paths: set[str],
) -> float:
    novel = len(cand.concepts - covered_concepts)
    overlap = len(cand.concepts & covered_concepts)
    same_file = cand.path in covered_paths
    u = 4.0 * novel
    if not same_file:
        u += 3.5
    if cand.connected:
        u += 2.5
    if cand.is_callee_of_primary:
        u += 5.0
    u += 3.0 / max(1, cand.file_rank)
    u += min(8.0, max(0.0, cand.base_score) * 0.15)
    if same_file and not cand.is_callee_of_primary:
        u -= 0.8 * overlap
        if novel == 0:
            u -= 1.0 if cand.base_score >= 25.0 else 2.5
    if (
        not cand.is_primary
        and cand.span.provenance != "anchor"
        and (cand.span.kind or "").lower() in _PASSIVE_KIND_NAMES
    ):
        u -= 5.0
    if not _is_substantive_span(cand):
        u -= 6.0
    if cand.is_hub:
        u -= 2.5
    return u


def same_path_check(cand: PlanCandidate, covered_paths: set[str]) -> bool:
    return cand.path in covered_paths


def plan_evidence_bundle(
    candidates: list[PlanCandidate],
    *,
    max_evidence_bytes: int,
    min_denom: int = 480,
    max_files: int = 3,
    max_spans_per_file: int = 2,
) -> PlannedBundle:
    if not candidates or max_evidence_bytes <= 0:
        return PlannedBundle((), (), 0, frozenset())

    remaining_pool = list(candidates)
    prim_idx = next((i for i, c in enumerate(remaining_pool) if c.is_primary), 0)
    primary = remaining_pool.pop(prim_idx)

    selected: list[PlanCandidate] = [primary]
    used_bytes = _candidate_serialized_bytes(primary)
    covered_concepts: set[str] = set(primary.concepts)
    covered_paths: set[str] = {primary.path}
    spans_per_file: dict[str, int] = {primary.path: 1}
    used_ranges: dict[str, list[tuple[int, int]]] = {
        primary.path: [(primary.span.line_start, primary.span.line_end)]
    }

    while remaining_pool and used_bytes < max_evidence_bytes:
        best_idx = -1
        best_eff = -1.0
        best_u = 0.0
        best_cost = 0
        for idx, cand in enumerate(remaining_pool):
            if cand.path not in covered_paths and len(covered_paths) >= max_files:
                continue
            if spans_per_file.get(cand.path, 0) >= max_spans_per_file:
                continue
            c_ls, c_le = cand.span.line_start, cand.span.line_end
            if any(not (c_le < rs or c_ls > re_) for rs, re_ in used_ranges.get(cand.path, ())):
                continue
            cost = _candidate_serialized_bytes(cand)
            if used_bytes + cost > max_evidence_bytes:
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
            u = _marginal_utility(cand, covered_concepts, covered_paths)
            if u <= 0.5:
                continue
            eff = u / (max(cost, min_denom) ** 0.35)
            if eff > best_eff or (eff == best_eff and u > best_u):
                best_eff = eff
                best_u = u
                best_idx = idx
                best_cost = cost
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

    if remaining_pool and used_bytes < int(max_evidence_bytes * 0.85) and max_spans_per_file >= 2:
        fill_cap = max(max_spans_per_file, 4)
        while remaining_pool and used_bytes < int(max_evidence_bytes * 0.85):
            best_idx = -1
            best_score = -1.0
            best_cost = 0
            for idx, cand in enumerate(remaining_pool):
                novel_c = cand.concepts - covered_concepts
                is_top1_backfill = (
                    (cand.path == primary.path or cand.file_rank == 1)
                    and spans_per_file.get(cand.path, 0) < 3
                    and cand.base_score > 0.0
                )
                if (
                    not novel_c
                    and not cand.is_callee_of_primary
                    and not cand.is_primary
                    and not is_top1_backfill
                ):
                    continue
                if cand.path not in covered_paths and not (
                    cand.connected and len(covered_paths) < max_files
                ):
                    continue
                if spans_per_file.get(cand.path, 0) >= fill_cap:
                    continue
                if (cand.span.kind or "").lower() in _PASSIVE_KIND_NAMES:
                    continue
                if not _is_substantive_span(cand):
                    continue
                c_ls, c_le = cand.span.line_start, cand.span.line_end
                if any(not (c_le < rs or c_ls > re_) for rs, re_ in used_ranges.get(cand.path, ())):
                    continue
                cost = _candidate_serialized_bytes(cand)
                if used_bytes + cost > max_evidence_bytes:
                    continue
                sc_fill = cand.base_score + 4.0 * len(novel_c)
                if cand.is_callee_of_primary:
                    sc_fill += 6.0
                if cand.path == primary.path:
                    sc_fill += 3.0
                if sc_fill > best_score:
                    best_score = sc_fill
                    best_idx = idx
                    best_cost = cost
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
]
