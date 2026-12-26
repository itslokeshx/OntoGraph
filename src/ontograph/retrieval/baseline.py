"""Deterministic C1 ranking baseline (BM25-first and controlled equal-weight RRF)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ontograph.retrieval.contracts import (
    CandidateRecord,
    EvidenceStrength,
    ProtectionKind,
    QueryRegime,
    ReasonRecord,
    RetrievalProfile,
)
from ontograph.retrieval.discovery import DiscoveredFile
from ontograph.retrieval.lexical import (
    ExactMatch,
    LexicalHit,
    is_doc_path,
    is_test_path,
    is_vendor_or_example_path,
    score_path_segment_alignment,
)

RRF_K = 60.0
# Explicitly zero graph-only rank bonus in C1 so unvalidated graph edges cannot inflate rank.
GRAPH_RANK_WEIGHT = 0.0


@dataclass
class RawCandidateState:
    """Mutable union accumulator keeping every supporting channel and first discovery channel."""

    file_id: int
    path: str
    language: str
    sha256: str
    parse_status: str
    channels: list[str] = field(default_factory=list)
    first_channel: str = ""
    protection: ProtectionKind = ProtectionKind.NONE
    reasons: list[ReasonRecord] = field(default_factory=list)
    bm25_rank: int | None = None
    bm25_raw_score: float | None = None
    bm25_norm: float = 0.0
    exact_rank: int | None = None
    semantic_rank: int | None = None
    semantic_score: float | None = None
    lazy_rank: int | None = None
    lazy_score: float | None = None
    graph_hop: int | None = None
    graph_score: float | None = None
    matched_fields: tuple[str, ...] = ()
    matched_terms: tuple[str, ...] = ()
    ambiguous: bool = False
    is_direct_anchor: bool = False
    is_stack_frame: bool = False
    is_explicit_path: bool = False
    is_exact_symbol: bool = False
    is_exact_route: bool = False
    is_literal_anchor: bool = False

    def add_channel(self, name: str) -> None:
        if not self.first_channel:
            self.first_channel = name
        if name not in self.channels:
            self.channels.append(name)

    def add_reason(self, reason: ReasonRecord) -> None:
        if len(self.reasons) < 6:
            self.reasons.append(reason)


def merge_candidate_channels(
    *,
    exact_matches: list[ExactMatch],
    lexical_hits: list[LexicalHit],
    recovery_hits: list[LexicalHit],
    semantic_hits: list[tuple[int, str, str, str, str, float, int]],
    graph_hits: list[DiscoveredFile],
    corpus_bm25_extra: dict[int, float],
    lexical_leader_count: int = 8,
) -> dict[int, RawCandidateState]:
    """Deduplicate all candidate channels by stable `file_id`, enforcing protection flags."""
    pool: dict[int, RawCandidateState] = {}

    def _get(fid: int, path: str, lang: str, sha: str, pstatus: str) -> RawCandidateState:
        st = pool.get(fid)
        if st is None:
            st = RawCandidateState(
                file_id=fid, path=path, language=lang, sha256=sha, parse_status=pstatus
            )
            pool[fid] = st
        return st

    # Channel A: exact references
    exact_rank_seq = 0
    for em in exact_matches:
        st = _get(em.file_id, em.path, em.language, em.sha256, em.parse_status)
        if st.exact_rank is None:
            exact_rank_seq += 1
            st.exact_rank = exact_rank_seq
        st.add_channel("exact")
        if em.ambiguous:
            st.ambiguous = True
        if em.match_kind in ("explicit_path", "stack_frame", "exact_symbol", "exact_route"):
            st.protection = ProtectionKind.DIRECT_ANCHOR
            st.is_direct_anchor = True
        if em.match_kind == "explicit_path":
            st.is_explicit_path = True
        elif em.match_kind == "stack_frame":
            st.is_stack_frame = True
        elif em.match_kind == "exact_symbol":
            st.is_exact_symbol = True
        elif em.match_kind == "exact_route":
            st.is_exact_route = True
        elif em.match_kind == "literal":
            st.is_literal_anchor = True

        st.add_reason(
            ReasonRecord(
                code=f"exact_{em.match_kind}",
                detail=f"{em.anchor_text}{' (ambig)' if em.ambiguous else ''}"[:96],
                channel="exact",
                source_byte_span=em.source_byte_span,
                source_line_span=em.source_line_span,
                log_byte_span=em.log_byte_span,
                log_line=em.log_line,
            )
        )

    # Channel B: global lexical BM25 prefix
    for hit in lexical_hits:
        st = _get(hit.file_id, hit.path, hit.language, hit.sha256, hit.parse_status)
        st.add_channel("lexical")
        st.bm25_rank = hit.rank
        st.bm25_raw_score = hit.raw_bm25
        st.bm25_norm = hit.norm_score
        st.matched_fields = hit.matched_fields
        st.matched_terms = hit.matched_terms
        if hit.rank <= lexical_leader_count and st.protection == ProtectionKind.NONE:
            st.protection = ProtectionKind.LEXICAL_LEADER
        field_lbl = ",".join(hit.matched_fields[:3]) or "body"
        terms_lbl = ",".join(hit.matched_terms[:4])
        st.add_reason(
            ReasonRecord(
                code="bm25_match",
                detail=f"bm25#{hit.rank} [{field_lbl}] {terms_lbl}".strip()[:96],
                channel="lexical",
                source_byte_span=hit.sample_byte_span,
                source_line_span=hit.sample_line_span,
            )
        )

    # Optional Semantic Channel S: (file_id, path, lang, sha, parse_status, score, rank)
    for fid, path, lang, sha, pstatus, sscore, srank in semantic_hits:
        st = _get(fid, path, lang, sha, pstatus)
        st.add_channel("semantic")
        st.semantic_rank = srank
        st.semantic_score = sscore
        st.add_reason(
            ReasonRecord(
                code="semantic_match",
                detail=f"sem#{srank} score={sscore:.3f}",
                channel="semantic",
            )
        )

    # Channel C: bounded directed graph discoveries (never alters exact/lexical protection)
    for gd in graph_hits:
        st = _get(gd.file_id, gd.path, gd.language, gd.sha256, gd.parse_status)
        st.add_channel("graph")
        if st.graph_hop is None or gd.hop < st.graph_hop:
            st.graph_hop = gd.hop
        if st.graph_score is None or gd.score > st.graph_score:
            st.graph_score = gd.score
        st.add_reason(
            ReasonRecord(
                code="graph_discovery",
                detail=f"hop={gd.hop} via {gd.relation_name}",
                channel="graph",
            )
        )
        # Attach corpus BM25 raw score for graph-discovered files outside top-K lexical
        if st.bm25_raw_score is None and gd.file_id in corpus_bm25_extra:
            st.bm25_raw_score = corpus_bm25_extra[gd.file_id]

    # Channel D: bounded recovery broadening hits
    for hit in recovery_hits:
        is_new = hit.file_id not in pool
        st = _get(hit.file_id, hit.path, hit.language, hit.sha256, hit.parse_status)
        st.add_channel("recovery")
        if st.bm25_rank is None:
            st.bm25_rank = hit.rank
        if st.bm25_raw_score is None:
            st.bm25_raw_score = hit.raw_bm25
        if not st.matched_fields:
            st.matched_fields = hit.matched_fields
        if not st.matched_terms:
            st.matched_terms = hit.matched_terms
        if is_new:
            st.add_reason(
                ReasonRecord(
                    code="recovery_match",
                    detail=f"broaden#{hit.rank} [{','.join(hit.matched_fields[:2])}]"[:96],
                    channel="recovery",
                )
            )

    return pool


def _normalize_pool_bm25(pool: dict[int, RawCandidateState]) -> None:
    """Normalize raw BM25 scores once over the full pool (safe for empty, singletons, ties)."""
    raws = [
        -st.bm25_raw_score
        for st in pool.values()
        if st.bm25_raw_score is not None and math.isfinite(st.bm25_raw_score)
    ]
    if not raws:
        for st in pool.values():
            st.bm25_norm = 0.0
        return
    lo = min(raws)
    hi = max(raws)
    span = hi - lo
    for st in pool.values():
        if st.bm25_raw_score is None or not math.isfinite(st.bm25_raw_score):
            st.bm25_norm = 0.0
        elif span <= 1e-12:
            st.bm25_norm = 1.0 if hi > 0 else 0.5
        else:
            st.bm25_norm = max(0.0, min(1.0, (-st.bm25_raw_score - lo) / span))


def rank_candidates(
    pool: dict[int, RawCandidateState],
    *,
    profile: RetrievalProfile,
    regime: QueryRegime,
    fusion_mode: str = "auto",
    projected_file_ids: set[int] | frozenset[int] = frozenset(),
    include_tests: bool = True,
    include_docs: bool = True,
    query_path_tokens: set[str] | None = None,
    path_segment_idf: dict[str, float] | None = None,
    graph_ppr_ranks: dict[int, int] | None = None,
    graph_rrf_weight: float = 0.0,
) -> list[CandidateRecord]:
    """Deterministically rank the entire candidate pool (never restricts to projected graph).

    C1 enforces zero graph-only rank bonus: graph edges aid discovery, never guilt.
    When `include_tests` / `include_docs` is False, indirectly discovered test/doc files remain
    in the pool for multi-file recall but are placed strictly after primary source candidates
    (unless explicitly anchored).
    """
    if not pool:
        return []
    _normalize_pool_bm25(pool)

    effective_fusion = fusion_mode
    if effective_fusion == "auto":
        if profile == RetrievalProfile.PLAIN_BM25 or regime in (
            QueryRegime.VERIFIED_PATH_OR_TRACE,
            QueryRegime.STRONG_ERROR_OR_LEXICAL,
        ):
            effective_fusion = "bm25_first"
        else:
            effective_fusion = "rrf"

    scored: list[tuple[int, float, float, RawCandidateState]] = []
    for st in pool.values():
        secondary_band = 0
        wants_aux_path = any(
            t in st.matched_terms
            for t in (
                "docs_src",
                "example",
                "examples",
                "sample",
                "samples",
                "tutorial",
                "tutorials",
                "vendor",
                "fixture",
                "fixtures",
            )
        )
        if (
            profile != RetrievalProfile.PLAIN_BM25
            and not st.is_direct_anchor
            and (
                (not include_tests and is_test_path(st.path))
                or (not include_docs and is_doc_path(st.path))
                or (is_vendor_or_example_path(st.path) and not wants_aux_path)
            )
        ):
            secondary_band = 1

        if profile == RetrievalProfile.PLAIN_BM25:
            # Pure BM25 control: equal-weighted lexical rank only, zero exact/graph bonuses.
            order_score = st.bm25_norm if st.bm25_raw_score is not None else 0.0
            raw_score = float(st.bm25_raw_score) if st.bm25_raw_score is not None else 0.0
        elif effective_fusion == "rrf":
            # Controlled weighted RRF (deduplicated channels; optional bounded structural PPR list).
            rrf = 0.0
            if st.exact_rank is not None:
                rrf += 1.0 / (RRF_K + st.exact_rank)
            if st.bm25_rank is not None:
                rrf += 1.0 / (RRF_K + st.bm25_rank)
            if st.semantic_rank is not None:
                rrf += 1.0 / (RRF_K + st.semantic_rank)
            if st.lazy_rank is not None:
                rrf += 1.0 / (RRF_K + st.lazy_rank)
            if graph_rrf_weight > 0.0 and graph_ppr_ranks is not None:
                gp_rk = graph_ppr_ranks.get(st.file_id)
                if gp_rk is not None and gp_rk >= 1:
                    rrf += float(graph_rrf_weight) / (RRF_K + gp_rk)
            # Small deterministic fallback tie-value strictly below any lexical/exact/semantic hit
            # so graph-discovered files still sort stably among themselves.
            if rrf == 0.0 and st.bm25_raw_score is not None:
                rrf = 0.0001 * st.bm25_norm
            raw_score = rrf
            order_score = rrf
        else:
            # BM25-first: exact direct anchor band (2.0) strictly exceeds bm25_norm in [0, 1].
            exact_boost = 2.0 if st.is_direct_anchor else (0.25 if st.is_literal_anchor else 0.0)
            bm25_part = st.bm25_norm if st.bm25_raw_score is not None else 0.0
            sem_part = 0.1 * max(0.0, min(1.0, st.semantic_score or 0.0))
            order_score = exact_boost + bm25_part + sem_part
            raw_score = float(st.bm25_raw_score) if st.bm25_raw_score is not None else -order_score

        if (
            query_path_tokens
            and path_segment_idf
            and profile != RetrievalProfile.PLAIN_BM25
            and not st.is_direct_anchor
            and order_score > 0.0
        ):
            path_bonus = score_path_segment_alignment(
                st.path, query_path_tokens, path_segment_idf
            )
            if path_bonus > 0.0:
                order_score *= 1.0 + path_bonus

        if not math.isfinite(order_score):
            order_score = 0.0
        scored.append((secondary_band, order_score, raw_score, st))

    # Deterministic tie-break: primary band first, score desc, UTF-8 path asc, stable key asc
    scored.sort(
        key=lambda t: (
            t[0],
            -round(t[1], 9),
            t[3].path.encode("utf-8"),
            f"file:{t[3].path}".encode(),
        )
    )

    out: list[CandidateRecord] = []
    for idx, (_band, osc, rsc, st) in enumerate(scored, start=1):
        out.append(
            CandidateRecord(
                file_id=st.file_id,
                stable_file_key=f"file:{st.path}",
                path=st.path,
                language=st.language,
                sha256=st.sha256,
                rank=idx,
                score=float(osc),
                raw_score=float(rsc),
                channels=tuple(st.channels),
                first_channel=st.first_channel,
                protection=st.protection,
                parse_status=st.parse_status,
                is_test=is_test_path(st.path),
                is_doc=is_doc_path(st.path),
                reasons=tuple(st.reasons),
                bm25_rank=st.bm25_rank,
                bm25_raw_score=st.bm25_raw_score,
                exact_rank=st.exact_rank,
                semantic_rank=st.semantic_rank,
                semantic_score=st.semantic_score,
                lazy_rank=st.lazy_rank,
                lazy_score=st.lazy_score,
                graph_hop=st.graph_hop,
                graph_score=st.graph_score,
                in_projected_graph=(st.file_id in projected_file_ids),
                ambiguous=st.ambiguous,
            )
        )
    return out


def assess_evidence_strength(
    ranked: list[CandidateRecord],
    *,
    matched_term_fraction: float,
    has_verified_anchor: bool,
    include_tests: bool,
    include_docs: bool,
) -> tuple[EvidenceStrength, list[str], str]:
    """Return honest evidence strength, degraded notes, and next-action prompt."""
    if not ranked:
        return (
            EvidenceStrength.NONE,
            ["no_matching_files", "no_reliable_candidate_not_proof_of_none"],
            (
                "No reliable candidate matched this snapshot (does not mean no defect exists). "
                "Retry once with concrete symbols/paths/error text or fall back to native search."
            ),
        )

    notes: list[str] = []
    top = ranked[:5]
    only_docs = all(c.is_doc for c in top)
    only_tests = all(c.is_test for c in top)
    only_vendor = all(is_vendor_or_example_path(c.path) for c in top)
    if only_docs and not include_docs:
        notes.append("top_hits_docs_only")
    if only_tests and not include_tests:
        notes.append("top_hits_tests_only")
    if only_vendor:
        notes.append("top_hits_vendor_or_example_only")

    if has_verified_anchor and not (only_docs and not include_docs):
        return (
            EvidenceStrength.STRONG,
            notes,
            "Inspect cited lines in the top protected files; verify root cause before editing.",
        )

    if matched_term_fraction >= 0.6 and not notes:
        return (
            EvidenceStrength.MODERATE,
            notes,
            "Review top ranked candidates; use page/broaden if the relevant module is absent.",
        )

    if matched_term_fraction < 0.25 or notes:
        return (
            EvidenceStrength.WEAK,
            [*notes, "low_lexical_confidence"] if matched_term_fraction < 0.25 else notes,
            "Provide a stack trace, HTTP route, exact identifier, or local error log path.",
        )

    return (
        EvidenceStrength.MODERATE,
        notes,
        "Inspect top candidates or run broaden to inspect up to 500-1,000 files.",
    )
