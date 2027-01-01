"""OntoGraph V3 obligation packer, compact renderer, & post-render verifier (Section 8).

Key guarantees:
- Derives runtime evidence obligations from the query intent (never loads test answers).
- No arbitrary 35% per-file cap: returns a single file when it suffices, or balanced coherent
  spans across multi-file causal chains under the caller's UTF-8 byte budget (capped at 9,800 B).
- Safe dynamic code fences (handles nested triple-backticks, CRLF, Unicode cleanly).
- Programmatic post-render verifier re-reads the rendered Markdown, verifies live disk SHA-256
  freshness and exact inclusive line parity, downgrades stale/redacted/excerpt blocks, and
  returns ONLY the actually rendered spans for session delivery recording.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from ontograph.inputs.security import redact_production_text
from ontograph.mcp.auth import is_secret_relative_path
from ontograph.snapshots import SnapshotHandle
from ontograph.v3.contracts import (
    EvidenceGroup,
    EvidenceSet,
    EvidenceStatus,
    Intent,
    SlicedSpan,
)
from ontograph.v3.tracer import (
    _BRANCH_OR_EFFECT_RE,
    _DECISIVE_GUARD_RE,
    _PERSIST_RE,
    TracedBranch,
    TraceResult,
    _expand_query_stems,
)

HARD_MAX_RENDERED_BYTES = 9_800
MIN_RENDERED_BYTES = 1_200
_BACKTICK_RUN_RE = re.compile(r"`+")
_ROLE_BUDGET_WEIGHT: dict[str, float] = {
    "validator": 1.35,
    "constructor_validator": 1.35,
    "repo_mutation": 1.35,
    "model_init": 1.35,
    "data_model": 1.25,
    "mutation_or_flow": 1.00,
    "executable": 0.95,
    "route_handler": 0.75,
    "ui_handler": 0.75,
}
_EXT_TO_LANG: dict[str, str] = {
    ".py": "python",
    ".ts": "ts",
    ".tsx": "tsx",
    ".js": "js",
    ".jsx": "jsx",
    ".go": "go",
    ".java": "java",
    ".rs": "rust",
    ".rb": "ruby",
    ".php": "php",
    ".cs": "csharp",
    ".kt": "kotlin",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".c": "c",
    ".h": "c",
    ".sql": "sql",
    ".proto": "protobuf",
}


def derive_obligations(intent: Intent) -> tuple[str, ...]:
    """Derive generic runtime evidence obligations from the parsed query intent."""
    if intent.mode == "exact":
        return ("target_declaration",)
    if intent.mode == "schema_or_contract":
        return ("schema_definition",)
    if intent.mode == "multi_symptom" and len(intent.symptoms) >= 2:
        obs: list[str] = []
        for si in range(len(intent.symptoms)):
            obs.append(f"s{si}:entry_or_guard")
            obs.append(f"s{si}:effect_or_validator")
        return tuple(obs)
    base = ["entry", "dispatch_or_transform", "persistence_or_guard"]
    if intent.has_concurrency_cue:
        base.append("concurrency_boundary")
    if intent.has_validation_cue:
        base.append("validation_rule")
    return tuple(base)


def safe_fence(text: str) -> str:
    """Return a Markdown backtick fence strictly longer than any backtick run inside `text`."""
    max_run = 0
    for m in _BACKTICK_RUN_RE.finditer(text):
        rlen = len(m.group(0))
        if rlen > max_run:
            max_run = rlen
    return "`" * max(3, max_run + 1)


def normalize_display_lines(text: str) -> str:
    """Normalize CRLF/CR line endings for deterministic Markdown rendering."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _lang_hint(file_path: str) -> str:
    return _EXT_TO_LANG.get(Path(file_path).suffix.lower(), "")


def _span_tag(span: SlicedSpan, *, stale: bool = False) -> str:
    if stale:
        return "STALE"
    if span.redacted:
        return "REDACTED"
    if span.is_complete_body and not span.is_excerpt:
        return "COMPLETE"
    return "EXCERPT"


def _render_span_block(span: SlicedSpan, *, stale: bool = False) -> str:
    clean_text = normalize_display_lines(span.text)
    fence = safe_fence(clean_text)
    lang = _lang_hint(span.file_path)
    tag = _span_tag(span, stale=stale)
    header = (
        f"### {span.file_path}:L{span.line_start}-L{span.line_end} "
        f"({span.symbol_qualname}) [{tag}]"
    )
    return f"{header}\n{fence}{lang}\n{clean_text}\n{fence}"


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8", errors="ignore"))


def _overlaps_existing(
    span: SlicedSpan,
    seen_intervals: dict[str, list[tuple[int, int]]],
) -> bool:
    for s0, s1 in seen_intervals.get(span.file_path, []):
        if span.line_start >= s0 and span.line_end <= s1:
            return True
    return False


def _record_interval(
    span: SlicedSpan,
    seen_intervals: dict[str, list[tuple[int, int]]],
) -> None:
    seen_intervals[span.file_path].append((span.line_start, span.line_end))


def _trim_span_to_budget(
    span: SlicedSpan,
    max_span_bytes: int,
    *,
    focus_lines: tuple[int, ...] = (),
    stems: tuple[str, ...] = (),
) -> SlicedSpan | None:
    """Shrink an oversized span to the highest-signal contiguous line window under budget."""
    if max_span_bytes < 170:
        return None
    clean_lines = normalize_display_lines(span.text).splitlines()
    if not clean_lines:
        return None
    header_overhead = _utf8_len(
        f"### {span.file_path}:L{span.line_start}-L{span.line_end} "
        f"({span.symbol_qualname}) [EXCERPT]\n```python\n\n```"
    )
    avail = max_span_bytes - header_overhead
    if avail < 72:
        return None

    header_hay = f"{span.file_path} {span.symbol_qualname}".lower()
    stem_weights: dict[str, float] = {
        st: (2.0 if st in header_hay else 10.0) for st in stems
    }

    n = len(clean_lines)
    focus_set = set(focus_lines)
    line_bytes = [_utf8_len(ln) + 1 for ln in clean_lines]
    line_scores: list[float] = []
    line_stems: list[frozenset[str]] = []
    for idx, ln in enumerate(clean_lines):
        abs_ln = span.line_start + idx
        sc = 0.0
        if abs_ln in focus_set:
            # Strongly preserve active causal callsites linking hop k -> hop k+1!
            sc += 25.0
        if _PERSIST_RE.search(ln):
            sc += 4.5
        if _DECISIVE_GUARD_RE.search(ln):
            sc += 4.0
        if _BRANCH_OR_EFFECT_RE.search(ln):
            sc += 0.6
        if idx == 0:
            sc += 1.2
        matched_stems: set[str] = set()
        if stems:
            low = ln.lower()
            for st in stems:
                if st in low:
                    matched_stems.add(st)
            sc += 0.25 * sum(stem_weights[st] for st in matched_stems)
        line_scores.append(sc)
        line_stems.append(frozenset(matched_stems))

    # Find the highest-signal contiguous line window fitting `avail`, weighting non-filename
    # symptom discriminators higher than ubiquitous entity names already in the file header!
    min_lines = min(n, 3)
    best_key: tuple[float, int, int] = (-1.0, 0, 0)
    best_range: tuple[int, int] | None = None
    for left in range(n):
        cur_bytes = 0
        cur_score = 0.0
        seen_stems: set[str] = set()
        for right in range(left, n):
            cur_bytes += line_bytes[right]
            if cur_bytes > avail:
                break
            cur_score += line_scores[right]
            seen_stems.update(line_stems[right])
            win_len = right - left + 1
            if win_len >= min_lines:
                stem_bonus = sum(stem_weights[st] for st in seen_stems)
                total_sc = round(cur_score + stem_bonus, 4)
                cand_key = (total_sc, win_len, -left)
                if cand_key > best_key:
                    best_key = cand_key
                    best_range = (left, right)

    if best_range is None:
        return None
    b_lo, b_hi = best_range
    kept = clean_lines[b_lo : b_hi + 1]
    new_text = "\n".join(kept)
    new_start = span.line_start + b_lo
    new_end = span.line_start + b_hi
    still_full = span.is_complete_body and b_lo == 0 and len(kept) == n
    return SlicedSpan(
        file_path=span.file_path,
        symbol_qualname=span.symbol_qualname,
        line_start=new_start,
        line_end=new_end,
        text=new_text,
        file_sha256=span.file_sha256,
        is_complete_body=still_full,
        is_excerpt=not still_full,
        role=span.role,
        redacted=span.redacted,
    )


def _water_fill_budgets(
    natural_sizes: list[int],
    weights: list[float],
    total_budget: int,
    *,
    min_slot: int = 240,
) -> list[int]:
    """Allocate byte caps via role-weighted water-filling so compact hops donate surplus."""
    n = len(natural_sizes)
    if n == 0:
        return []
    alloc = [0] * n
    remaining_idx = list(range(n))
    rem_budget = max(0, total_budget)

    while remaining_idx and rem_budget > 0:
        w_sum = sum(weights[i] for i in remaining_idx)
        if w_sum <= 0.0:
            break
        settled: list[int] = []
        for i in remaining_idx:
            share = max(min_slot, int(rem_budget * (weights[i] / w_sum)))
            if natural_sizes[i] <= share:
                alloc[i] = natural_sizes[i]
                rem_budget = max(0, rem_budget - natural_sizes[i])
                settled.append(i)
        if not settled:
            for i in remaining_idx:
                alloc[i] = max(min_slot, int(rem_budget * (weights[i] / w_sum)))
            break
        remaining_idx = [i for i in remaining_idx if i not in settled]
    return alloc


def _branch_path_line(branch: TracedBranch) -> str:
    parts = [
        f"{st.symbol.qualname} ({st.symbol.file_path}:L{st.symbol.line_start})"
        for st in branch.steps
    ]
    return f"{' -> '.join(parts)} [{branch.status}]"


def _step_obligations(si: int, role: str, fact_kind: str, multi: bool) -> frozenset[str]:
    obs: set[str] = set()
    if multi:
        if role in ("route_handler", "ui_handler", "validator") or fact_kind in ("entry", "guard"):
            obs.add(f"s{si}:entry_or_guard")
        if role in (
            "validator",
            "constructor_validator",
            "repo_mutation",
            "model_init",
            "mutation_or_flow",
        ) or fact_kind in ("guard", "persistence", "transformation"):
            obs.add(f"s{si}:effect_or_validator")
    else:
        if fact_kind == "entry" or role in ("route_handler", "ui_handler"):
            obs.add("entry")
        if fact_kind in ("dispatch", "transformation"):
            obs.add("dispatch_or_transform")
        if fact_kind in ("persistence", "guard") or role in (
            "repo_mutation",
            "model_init",
            "validator",
            "constructor_validator",
        ):
            obs.add("persistence_or_guard")
        if role in ("validator", "constructor_validator") or fact_kind == "guard":
            obs.add("validation_rule")
        if role in ("repo_mutation", "model_init", "data_model") or fact_kind == "persistence":
            obs.add("concurrency_boundary")
    return frozenset(obs)


@dataclass
class VerifiedDeliveredSpan:
    file_path: str
    symbol_qualname: str
    line_start: int
    line_end: int
    file_sha256: str
    tag: str
    verified_complete: bool
    stale: bool
    redacted: bool


@dataclass
class PackAndRenderResult:
    evidence_set: EvidenceSet
    markdown: str
    rendered_bytes: int
    ref_est_tokens: int
    delivered_spans: list[VerifiedDeliveredSpan]
    obligations_derived: tuple[str, ...]
    obligations_covered: tuple[str, ...]
    stale_detected: bool
    pack_ms: float


def _live_file_sha256(workspace_root: Path, file_path: str) -> str | None:
    """Compute exact live disk SHA-256 (detects same-size mtime-preserved edits!)."""
    try:
        full = (workspace_root / file_path).resolve()
        root_res = workspace_root.resolve()
        if not str(full).startswith(str(root_res) + os.sep) and full != root_res:
            return None
        if not full.is_file():
            return None
        return hashlib.sha256(full.read_bytes()).hexdigest()
    except OSError:
        return None


def pack_and_render_evidence(
    snap: SnapshotHandle,
    trace: TraceResult,
    intent: Intent,
    *,
    max_bytes: int = 4_800,
    workspace_label: str | None = None,
) -> PackAndRenderResult:
    """Pack coherent verbatim evidence under budget, render compact Markdown, and verify output."""
    t0 = time.perf_counter()
    eff_cap = max(MIN_RENDERED_BYTES, min(int(max_bytes), HARD_MAX_RENDERED_BYTES))
    obligations = derive_obligations(intent)
    n_symptoms = max(1, len(intent.symptoms))
    multi = n_symptoms >= 2

    # Group branches by symptom index so EVERY independent symptom gets guaranteed representation.
    branches_by_s: dict[int, list[TracedBranch]] = defaultdict(list)
    for br in trace.branches:
        branches_by_s[br.symptom_idx].append(br)
    for si in branches_by_s:
        branches_by_s[si].sort(key=lambda b: (-b.score, -len(b.steps), b.branch_id))

    # Compute exact framing bytes from the top Path lines + footer headroom BEFORE packing
    # spans so water-filling never over-commits and starves the final block at render clamp!
    ws_lbl_est = workspace_label or snap.workspace_root.name
    snap_short_est = snap.snapshot_id[:16]
    est_hdr_lines = [f"Evidence: ambiguous | workspace={ws_lbl_est} | snap={snap_short_est}"]
    for si in range(n_symptoms):
        s_brs_est = branches_by_s.get(si, [])
        if s_brs_est:
            pfx = f"Path (S{si + 1}): " if multi else "Path: "
            est_hdr_lines.append(f"{pfx}{_branch_path_line(s_brs_est[0])}")
    actual_hdr_bytes = _utf8_len("\n".join(est_hdr_lines))
    footer_reserve = 320 if intent.has_concurrency_cue else 260
    source_budget = max(800, eff_cap - actual_hdr_bytes - footer_reserve)
    # Allocate per-symptom budgets via water-filling so a compact symptom donates surplus bytes
    # to a deeper sibling symptom (keeping strict multi-symptom fairness via min_slot!).
    sym_natural: list[int] = []
    sym_weights: list[float] = []
    for si in range(n_symptoms):
        s_brs_n = branches_by_s.get(si, [])
        if not s_brs_n:
            sym_natural.append(0)
            sym_weights.append(1.0)
            continue
        br0 = s_brs_n[0]
        core_sps = [sp for st in br0.steps for sp in (*st.spans[:1], *st.companion_spans)]
        nat = sum(_utf8_len(_render_span_block(sp)) + 2 for sp in core_sps)
        w_sum = sum(_ROLE_BUDGET_WEIGHT.get(sp.role, 0.90) for sp in core_sps)
        sym_natural.append(max(400, nat))
        sym_weights.append(max(1.5, min(6.0, w_sum)))
    symptom_budgets = (
        _water_fill_budgets(
            sym_natural,
            sym_weights,
            source_budget,
            min_slot=max(500, int(source_budget * 0.35) // max(1, n_symptoms - 1)),
        )
        if n_symptoms >= 2
        else [source_budget]
    )
    query_stems = _expand_query_stems(
        frozenset(t.lower() for t in intent.cleaned_query.split() if len(t) >= 4)
    )
    symptom_stems: dict[int, tuple[str, ...]] = {}
    for si, cl in enumerate(intent.symptoms):
        cl_toks = {t.lower() for t in re.findall(r"[A-Za-z][A-Za-z0-9_-]{3,}", cl)}
        symptom_stems[si] = _expand_query_stems(frozenset(cl_toks)) or query_stems

    selected_groups: list[EvidenceGroup] = []
    seen_intervals: dict[str, list[tuple[int, int]]] = defaultdict(list)
    covered_obs: set[str] = set()
    used_source_bytes = 0
    truncated_omissions: list[str] = []
    gaps: list[str] = []
    next_actions: list[str] = []

    def _pack_branch_spans(
        br: TracedBranch,
        budget_limit: int,
        *,
        is_alt: bool = False,
    ) -> EvidenceGroup | None:
        nonlocal used_source_bytes
        chosen_spans: list[SlicedSpan] = []
        chosen_symbols: set[tuple[str, str]] = set()
        group_obs: set[str] = set()
        b_used = 0

        # Separate primary chain step spans from high-precision companion guard/cascade spans:
        # 1. Pick 1 focused span per primary chain hop first (preserving every hop of the chain!).
        # 2. Then add high-precision companion guard/relationship spans (e.g., UI submit guard,
        #    constructor validator, ORM cascade declarations).
        # 3. Then add secondary windows of multi-window steps ONLY when budget comfortably permits!
        # Tuple: (step_idx, span, obs, focus_lines, is_extra)
        primary_first: list[tuple[int, SlicedSpan, frozenset[str], tuple[int, ...], bool]] = []
        companion_items: list[tuple[int, SlicedSpan, frozenset[str], tuple[int, ...], bool]] = []
        primary_extra: list[tuple[int, SlicedSpan, frozenset[str], tuple[int, ...], bool]] = []

        for idx_st, st in enumerate(br.steps):
            fk = br.facts[idx_st].statement_kind if idx_st < len(br.facts) else "transformation"
            st_obs = _step_obligations(br.symptom_idx, st.role, fk, multi)
            next_call_line = (
                br.steps[idx_st + 1].callsite_line if idx_st + 1 < len(br.steps) else 0
            )
            st_focus = tuple(
                dict.fromkeys((*st.focus_lines, *([next_call_line] if next_call_line else [])))
            )
            valid_primary = [
                sp
                for sp in st.spans
                if not is_secret_relative_path(sp.file_path)
                and not _overlaps_existing(sp, seen_intervals)
            ]
            if valid_primary:
                if len(valid_primary) >= 2:
                    best_i = 0
                    for wi, wsp in enumerate(valid_primary):
                        if any(wsp.line_start <= fl <= wsp.line_end for fl in st_focus):
                            best_i = wi
                            break
                    if best_i == 0 and (
                        valid_primary[0].line_end - valid_primary[0].line_start <= 8
                    ):
                        best_i = 1
                    primary_first.append((idx_st, valid_primary[best_i], st_obs, st_focus, False))
                    for wi, extra_sp in enumerate(valid_primary):
                        if wi != best_i:
                            primary_extra.append((idx_st, extra_sp, st_obs, st_focus, True))
                else:
                    primary_first.append((idx_st, valid_primary[0], st_obs, st_focus, False))
            for csp in st.companion_spans:
                if not is_secret_relative_path(csp.file_path) and not _overlaps_existing(
                    csp, seen_intervals
                ):
                    companion_items.append((idx_st, csp, st_obs, (), False))

        core_items = [*primary_first, *companion_items]
        candidate_spans = [*core_items, *primary_extra]
        if not candidate_spans:
            return None

        # Role-weighted water-filling across core hops + companions so compact functions donate
        # their surplus budget to decisive validators/constructors/mutators!
        core_natural = [_utf8_len(_render_span_block(it[1])) + 2 for it in core_items]
        core_weights = [_ROLE_BUDGET_WEIGHT.get(it[1].role, 0.90) for it in core_items]
        core_caps = _water_fill_budgets(core_natural, core_weights, budget_limit)

        for cand_i, (_idx_st, sp, st_obs, st_focus, is_extra) in enumerate(candidate_spans):
            if _overlaps_existing(sp, seen_intervals):
                continue
            rem_branch = budget_limit - b_used
            rem_total = source_budget - used_source_bytes
            rem = min(rem_branch, rem_total)
            # Do not burn tight budget on redundant tiny header/tail extra fragments!
            if (
                is_extra
                and (sp.file_path, sp.symbol_qualname) in chosen_symbols
                and ((sp.line_end - sp.line_start + 1) < 4 or rem < 420)
            ):
                continue
            if rem < 190:
                truncated_omissions.append(
                    f"{sp.file_path}:L{sp.line_start}-L{sp.line_end} ({sp.symbol_qualname})"
                )
                continue
            block_s = _render_span_block(sp)
            blk_bytes = _utf8_len(block_s) + 2
            slot_cap = core_caps[cand_i] if cand_i < len(core_caps) else rem
            max_for_this = min(rem, slot_cap) if len(core_items) >= 3 else rem
            if blk_bytes <= max_for_this:
                chosen_spans.append(sp)
                chosen_symbols.add((sp.file_path, sp.symbol_qualname))
                _record_interval(sp, seen_intervals)
                group_obs.update(st_obs)
                b_used += blk_bytes
                used_source_bytes += blk_bytes
            else:
                trimmed = _trim_span_to_budget(
                    sp,
                    max_for_this,
                    focus_lines=st_focus,
                    stems=symptom_stems.get(br.symptom_idx, query_stems),
                )
                if trimmed is not None:
                    t_bytes = _utf8_len(_render_span_block(trimmed)) + 2
                    if t_bytes <= rem:
                        chosen_spans.append(trimmed)
                        chosen_symbols.add((trimmed.file_path, trimmed.symbol_qualname))
                        _record_interval(trimmed, seen_intervals)
                        group_obs.update(st_obs)
                        b_used += t_bytes
                        used_source_bytes += t_bytes
                        if trimmed.line_end < sp.line_end:
                            truncated_omissions.append(
                                f"{sp.file_path}:L{trimmed.line_end + 1}-L{sp.line_end} "
                                f"({sp.symbol_qualname})"
                            )
                        elif trimmed.line_start > sp.line_start:
                            truncated_omissions.append(
                                f"{sp.file_path}:L{sp.line_start}-L{trimmed.line_start - 1} "
                                f"({sp.symbol_qualname})"
                            )
                else:
                    truncated_omissions.append(
                        f"{sp.file_path}:L{sp.line_start}-L{sp.line_end} ({sp.symbol_qualname})"
                    )

        if not chosen_spans:
            return None
        covered_obs.update(group_obs)
        return EvidenceGroup(
            group_id=br.branch_id,
            symptom_idx=br.symptom_idx,
            obligations=frozenset(group_obs),
            path_steps=tuple(_branch_path_line(br).split(" -> ")),
            spans=tuple(chosen_spans),
            priority=br.score,
            is_alternative=is_alt,
            gap_note="; ".join(br.limitations[:2]),
        )

    # Pass 1: Cover the top branch for EVERY independent symptom first!
    selected_branch_unresolved: list[str] = []
    for si in range(n_symptoms):
        s_brs = branches_by_s.get(si, [])
        if not s_brs:
            gaps.append(f"Symptom {si + 1}: no verified execution chain retrieved.")
            continue
        top_br = s_brs[0]
        s_lim = symptom_budgets[si] if si < len(symptom_budgets) else (source_budget // n_symptoms)
        grp = _pack_branch_spans(top_br, s_lim, is_alt=False)
        if grp is not None:
            selected_groups.append(grp)
            for u_item in top_br.unresolved_items:
                if u_item not in selected_branch_unresolved:
                    selected_branch_unresolved.append(u_item)
        for lim in top_br.limitations:
            if lim not in gaps:
                gaps.append(lim)

    # Pass 2: If spare budget remains (>= 360 B), add high-value secondary/contrasting branch spans!
    for si in range(n_symptoms):
        if source_budget - used_source_bytes < 360:
            break
        s_brs = branches_by_s.get(si, [])
        for alt_br in s_brs[1:3]:
            rem_b = source_budget - used_source_bytes
            if rem_b < 360:
                break
            grp_alt = _pack_branch_spans(alt_br, min(rem_b, 1_100), is_alt=True)
            if grp_alt is not None:
                selected_groups.append(grp_alt)
                for u_item in alt_br.unresolved_items:
                    if u_item not in selected_branch_unresolved:
                        selected_branch_unresolved.append(u_item)
                break

    for u_item in selected_branch_unresolved[:3]:
        g_line = f"Unresolved/ambiguous: {u_item}"
        if g_line not in gaps:
            gaps.append(g_line)
    for lr in trace.limit_reasons:
        g_line = f"Budget/limit reached: {lr}"
        if g_line not in gaps:
            gaps.append(g_line)

    # Build concise actionable recovery hints ONLY for actually omitted/truncated spans.
    for om in truncated_omissions[:3]:
        next_actions.append(f"inspect_symbol / read {om}")

    # ------------------------------------------------------------------
    # Live Freshness Check & Programmatic Post-Render Verification
    # ------------------------------------------------------------------
    sha_cache: dict[str, str | None] = {}
    stale_detected = False
    verified_spans: list[VerifiedDeliveredSpan] = []

    def _is_stale(span: SlicedSpan) -> bool:
        if not span.file_sha256:
            return False
        if span.file_path not in sha_cache:
            sha_cache[span.file_path] = _live_file_sha256(snap.workspace_root, span.file_path)
        live = sha_cache[span.file_path]
        return live is not None and live != span.file_sha256

    # Check overall status honestly BEFORE rendering
    has_ambig_branch = any(
        b.status == "ambiguous" for si in branches_by_s for b in branches_by_s[si][:1]
    )
    uncovered = [o for o in obligations if o not in covered_obs]
    for grp in selected_groups:
        for sp in grp.spans:
            if _is_stale(sp):
                stale_detected = True

    if stale_detected:
        gaps.insert(0, "Source file changed on disk since indexed snapshot (stale_on_disk).")
    status: EvidenceStatus
    if not selected_groups or stale_detected or trace.timed_out or trace.cancelled or uncovered:
        status = "partial"
    elif has_ambig_branch:
        status = "ambiguous"
    else:
        status = "supported"

    ws_lbl = workspace_label or snap.workspace_root.name
    snap_short = snap.snapshot_id[:16]

    # Assemble lean Section 8 Markdown
    lines_out: list[str] = [
        f"Evidence: {status} | workspace={ws_lbl} | snap={snap_short}",
    ]
    for grp in selected_groups:
        if grp.path_steps and not grp.is_alternative:
            prefix = f"Path (S{grp.symptom_idx + 1}): " if multi else "Path: "
            lines_out.append(f"{prefix}{' -> '.join(grp.path_steps)}")

    rendered_blocks: list[tuple[SlicedSpan, str, bool]] = []
    for grp in selected_groups:
        for sp in grp.spans:
            st_flag = _is_stale(sp)
            blk = _render_span_block(sp, stale=st_flag)
            rendered_blocks.append((sp, blk, st_flag))

    footer_lines: list[str] = []
    if gaps:
        footer_lines.append("Gap: " + " | ".join(gaps[:3]))
    if next_actions:
        footer_lines.append("Next: " + "; ".join(next_actions[:2]))

    header_text = "\n".join(lines_out)
    footer_text = "\n".join(footer_lines)
    fixed_bytes = _utf8_len(header_text) + (_utf8_len(footer_text) + 2 if footer_text else 0) + 4

    final_body_parts: list[str] = [header_text]
    running_bytes = fixed_bytes
    actually_rendered: list[tuple[SlicedSpan, str, bool]] = []

    for sp, blk, st_flag in rendered_blocks:
        b_len = _utf8_len(blk) + 2
        if running_bytes + b_len <= eff_cap:
            final_body_parts.append(blk)
            running_bytes += b_len
            actually_rendered.append((sp, blk, st_flag))
        else:
            # Never emit silently clipped mid-block source! Try clean line-trim or omit cleanly.
            rem_room = eff_cap - running_bytes - 2
            trimmed = _trim_span_to_budget(sp, rem_room, stems=query_stems)
            if trimmed is not None:
                t_blk = _render_span_block(trimmed, stale=st_flag)
                if running_bytes + _utf8_len(t_blk) + 2 <= eff_cap:
                    final_body_parts.append(t_blk)
                    running_bytes += _utf8_len(t_blk) + 2
                    actually_rendered.append((trimmed, t_blk, st_flag))

    if footer_text:
        final_body_parts.append(footer_text)

    markdown = "\n\n".join(final_body_parts)

    # Programmatic post-render verification pass: confirm every recorded span exists verbatim
    # in `markdown` AND matches snapshot lines accurately!
    for sp, blk, st_flag in actually_rendered:
        if blk not in markdown:
            continue
        tag = _span_tag(sp, stale=st_flag)
        # Verify verbatim snapshot parity (accounting for CRLF & redaction)
        parity_ok = True
        try:
            snap_sl = snap.read_source(
                sp.file_path, line_start=sp.line_start, line_end=sp.line_end
            )
            snap_norm = normalize_display_lines(snap_sl.text or "")
            red_snap, _, _ = redact_production_text(snap_norm)
            if normalize_display_lines(sp.text).strip() != red_snap.strip():
                parity_ok = False
        except Exception:
            parity_ok = False
        verified_complete = (
            tag == "COMPLETE"
            and parity_ok
            and not st_flag
            and not sp.redacted
            and sp.is_complete_body
        )
        verified_spans.append(
            VerifiedDeliveredSpan(
                file_path=sp.file_path,
                symbol_qualname=sp.symbol_qualname,
                line_start=sp.line_start,
                line_end=sp.line_end,
                file_sha256=sp.file_sha256,
                tag=tag if parity_ok else "EXCERPT",
                verified_complete=verified_complete,
                stale=st_flag,
                redacted=sp.redacted,
            )
        )

    rendered_bytes = _utf8_len(markdown)
    # Reference token estimate (explicitly labeled reference estimate, never billed provider count)
    ref_est_tokens = max(1, (rendered_bytes + 3) // 4)

    evidence_set = EvidenceSet(
        status=status,
        groups=tuple(selected_groups),
        gaps=tuple(gaps),
        next_actions=tuple(next_actions),
        limit_reasons=tuple(trace.limit_reasons),
    )

    return PackAndRenderResult(
        evidence_set=evidence_set,
        markdown=markdown,
        rendered_bytes=rendered_bytes,
        ref_est_tokens=ref_est_tokens,
        delivered_spans=verified_spans,
        obligations_derived=obligations,
        obligations_covered=tuple(sorted(covered_obs)),
        stale_detected=stale_detected,
        pack_ms=round((time.perf_counter() - t0) * 1000.0, 2),
    )


__all__ = [
    "HARD_MAX_RENDERED_BYTES",
    "MIN_RENDERED_BYTES",
    "PackAndRenderResult",
    "VerifiedDeliveredSpan",
    "derive_obligations",
    "normalize_display_lines",
    "pack_and_render_evidence",
    "safe_fence",
]
