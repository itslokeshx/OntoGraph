"""Versioned contracts and deterministic 4 KiB envelope packer for Phase 2 retrieval."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any

RETRIEVAL_SCHEMA_VERSION = "retrieval-v1.1"
RANKING_POLICY_VERSION = "c1-v1.1.0"
FEATURE_SCHEMA_VERSION = "features-v1"
DEFAULT_RESPONSE_BUDGET_BYTES = 4096
DEFAULT_PAGE_SIZE = 5
DEFAULT_MAX_REASONS = 2
DEFAULT_DEADLINE_MS = 1500.0
MIN_ENVELOPE_BUDGET_BYTES = 512

# Proposed v1.1 stage budget allocations (ms); unused time shares under total deadline.
STAGE_BUDGET_MS: dict[str, float] = {
    "diagnostics": 200.0,
    "lexical": 100.0,
    "semantic": 500.0,
    "graph_features": 200.0,
    "ranking_packing": 150.0,
    "reserve": 350.0,
}


class RetrievalStatus(StrEnum):
    OK = "OK"
    WEAK_EVIDENCE = "WEAK_EVIDENCE"
    NO_MATCH = "NO_MATCH"
    PARTIAL = "PARTIAL"
    STALE_SNAPSHOT = "STALE_SNAPSHOT"
    INVALID_INPUT = "INVALID_INPUT"
    INDEX_NOT_READY = "INDEX_NOT_READY"
    DEADLINE_EXCEEDED = "DEADLINE_EXCEEDED"


class RetrievalProfile(StrEnum):
    DEFAULT = "default"  # C1: exact + weighted BM25 + graph discovery + bounded recovery
    EXACT_ONLY = "exact_only"  # Channel A only
    LEXICAL = "lexical"  # Exact + weighted BM25, graph off, recovery off
    PLAIN_BM25 = "plain_bm25"  # Arm A control: equal BM25 weights, no exact/graph/recovery
    DIAGNOSTIC_OFF = "diagnostic_off"  # Issue text only (skip log/stack diagnostic compiler)
    LEXICAL_RECOVERY = "lexical_recovery"  # Arm D: B + bounded recovery, graph off
    EXPERIMENTAL = "experimental"  # Default + optional Tier 1/2 semantic adapter if available


class QueryRegime(StrEnum):
    VERIFIED_PATH_OR_TRACE = "verified_path_or_trace"
    STRONG_ERROR_OR_LEXICAL = "strong_error_or_lexical"
    ORDINARY_NL = "ordinary_nl"
    VAGUE_OR_ZERO_OVERLAP = "vague_or_zero_overlap"
    BROADEN = "broaden"


class ProtectionKind(StrEnum):
    NONE = "none"
    DIRECT_ANCHOR = "direct_anchor"
    LEXICAL_LEADER = "lexical_leader"


class EvidenceStrength(StrEnum):
    STRONG = "strong"
    MODERATE = "moderate"
    WEAK = "weak"
    NONE = "none"


@dataclass(frozen=True)
class RetrievalRequest:
    """Validated runtime request strictly free of labels, patches, or oracle hints."""

    workspace_root: str
    query_text: str = ""
    workspace_id: str | None = None
    generation: int | None = None
    cache_dir: str | None = None
    explicit_paths: tuple[str, ...] = ()
    explicit_symbols: tuple[str, ...] = ()
    explicit_routes: tuple[str, ...] = ()
    stack_text: str = ""
    log_path: str | None = None
    authorized_log_roots: tuple[str, ...] = ()
    session_id: str | None = None
    profile: RetrievalProfile = RetrievalProfile.DEFAULT
    limit: int = DEFAULT_PAGE_SIZE
    deadline_ms: float = DEFAULT_DEADLINE_MS
    response_budget_bytes: int = DEFAULT_RESPONSE_BUDGET_BYTES
    include_tests: bool = False
    include_docs: bool = False
    emit_receipt: bool = False
    enable_semantic: bool = False
    fusion_mode: str = "auto"  # "auto" | "bm25_first" | "rrf"
    max_broaden_files: int = 500
    runtime_observations: tuple[dict[str, Any], ...] = ()
    source_map_path: str | None = None

    def validate(self) -> tuple[bool, str | None]:
        """Validate request types, lengths, bounds, and forbid unauthorized fields."""
        if not self.workspace_root or not isinstance(self.workspace_root, str):
            return False, "workspace_root must be a non-empty string"
        if len(self.query_text) > 16384:
            return False, "query_text exceeds 16 KiB limit"
        if len(self.stack_text) > 256 * 1024:
            return False, "stack_text exceeds 256 KiB limit"
        if len(self.explicit_paths) > 1000:
            return False, "explicit_paths exceeds 1,000 entries"
        if len(self.explicit_symbols) > 500:
            return False, "explicit_symbols exceeds 500 entries"
        if len(self.explicit_routes) > 200:
            return False, "explicit_routes exceeds 200 entries"
        if self.limit < 1 or self.limit > 200:
            return False, "limit must be between 1 and 200"
        if not math.isfinite(self.deadline_ms) or self.deadline_ms <= 0:
            return False, "deadline_ms must be positive and finite"
        if self.response_budget_bytes < MIN_ENVELOPE_BUDGET_BYTES:
            return (
                False,
                f"response_budget_bytes {self.response_budget_bytes} below minimum "
                f"{MIN_ENVELOPE_BUDGET_BYTES}",
            )
        if self.fusion_mode not in ("auto", "bm25_first", "rrf"):
            return False, f"unsupported fusion_mode: {self.fusion_mode!r}"
        if self.log_path is not None and "://" in self.log_path:
            return False, "remote URIs are forbidden for log_path"
        if self.source_map_path is not None and "://" in self.source_map_path:
            return False, "remote URIs are forbidden for source_map_path"
        if self.generation is not None and self.generation < 1:
            return False, "generation must be >= 1"
        return True, None


@dataclass(frozen=True)
class ReasonRecord:
    """Short cited evidence snippet or reason (byte/line spans distinguish log vs source)."""

    code: str
    detail: str
    channel: str
    source_byte_span: tuple[int, int] | None = None
    source_line_span: tuple[int, int] | None = None
    log_byte_span: tuple[int, int] | None = None
    log_line: int | None = None

    def to_compact(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "code": self.code,
            "detail": self.detail,
            "channel": self.channel,
        }
        if self.source_byte_span is not None:
            out["src_bytes"] = list(self.source_byte_span)
        if self.source_line_span is not None:
            out["src_lines"] = list(self.source_line_span)
        if self.log_byte_span is not None:
            out["log_bytes"] = list(self.log_byte_span)
        if self.log_line is not None:
            out["log_line"] = self.log_line
        return out


@dataclass(frozen=True)
class CandidateRecord:
    """Single ranked file candidate bound to an immutable snapshot."""

    file_id: int
    stable_file_key: str
    path: str
    language: str
    sha256: str
    rank: int
    score: float
    raw_score: float
    channels: tuple[str, ...]
    first_channel: str
    protection: ProtectionKind
    parse_status: str
    is_test: bool
    is_doc: bool
    reasons: tuple[ReasonRecord, ...] = ()
    bm25_rank: int | None = None
    bm25_raw_score: float | None = None
    exact_rank: int | None = None
    semantic_rank: int | None = None
    semantic_score: float | None = None
    lazy_rank: int | None = None
    lazy_score: float | None = None
    graph_hop: int | None = None
    graph_score: float | None = None
    in_projected_graph: bool = False
    ambiguous: bool = False

    def to_compact(self, *, max_reasons: int = DEFAULT_MAX_REASONS) -> dict[str, Any]:
        d: dict[str, Any] = {
            "rank": self.rank,
            "file_id": self.file_id,
            "path": self.path,
            "lang": self.language,
            "score": round(self.score, 6),
            "sha": self.sha256[:12],
            "ch": list(self.channels),
            "prot": self.protection.value,
            "reasons": [r.to_compact() for r in self.reasons[:max_reasons]],
        }
        if self.parse_status != "PARSED":
            d["parse"] = self.parse_status
        if self.ambiguous:
            d["ambig"] = True
        return d

    def to_full(self) -> dict[str, Any]:
        d = asdict(self)
        d["protection"] = self.protection.value
        d["channels"] = list(self.channels)
        d["reasons"] = [r.to_compact() for r in self.reasons]
        return d


@dataclass(frozen=True)
class GraphProjection:
    """Bounded 512-node / 8,192-directed-edge subgraph export for Phase 3 consumers."""

    node_db_ids: tuple[int, ...]
    node_keys: tuple[str, ...]
    node_kinds: tuple[int, ...]
    file_mask: tuple[int, ...]
    selected_file_ids: tuple[int, ...]
    edge_src: tuple[int, ...]
    edge_dst: tuple[int, ...]
    edge_rel: tuple[int, ...]
    edge_conf: tuple[float, ...]
    truncated_nodes: int
    truncated_edges: int
    isolated_count: int
    context_reserved: int
    node_file_ids: tuple[int, ...] = ()
    truncated_protected_nodes: int = 0
    include_reverse_edges: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_count": len(self.node_db_ids),
            "edge_count": len(self.edge_src),
            "file_node_count": sum(self.file_mask),
            "node_db_ids": list(self.node_db_ids),
            "node_keys": list(self.node_keys),
            "node_kinds": list(self.node_kinds),
            "node_file_ids": list(self.node_file_ids),
            "file_mask": list(self.file_mask),
            "selected_file_ids": list(self.selected_file_ids),
            "edge_src": list(self.edge_src),
            "edge_dst": list(self.edge_dst),
            "edge_rel": list(self.edge_rel),
            "edge_conf": [round(c, 6) for c in self.edge_conf],
            "truncated_nodes": self.truncated_nodes,
            "truncated_protected_nodes": self.truncated_protected_nodes,
            "truncated_edges": self.truncated_edges,
            "isolated_count": self.isolated_count,
            "context_reserved": self.context_reserved,
            "include_reverse_edges": self.include_reverse_edges,
        }


@dataclass(frozen=True)
class PaginationInfo:
    """Opaque snapshot-bound cursor metadata."""

    offset: int
    page_size: int
    total_unique: int
    visible_count: int
    remaining_protected: int
    has_more: bool
    cursor: str | None = None
    can_broaden: bool = False
    broaden_token: str | None = None


@dataclass(frozen=True)
class PoolCounts:
    """Explicit separation of enumerated, protected, discovered, scored, and visible counts."""

    unique_total: int
    enumerated_exact: int
    enumerated_lexical: int
    protected_total: int
    protected_direct: int
    protected_lexical: int
    graph_added: int
    semantic_added: int
    recovery_added: int
    scored_total: int
    projected_files: int
    omitted_context: int
    origin_counts: dict[str, int] = field(default_factory=dict)
    pending_count: int = 0


@dataclass(frozen=True)
class RetrievalReceipt:
    """Opt-in local diagnostic receipt keeping verbose arrays out of the compact envelope."""

    request_id: str
    workspace_id: str
    generation: int
    snapshot_id: str
    profile: str
    regime: str
    route_reason: str
    stage_timings_ms: dict[str, float]
    query_terms: tuple[str, ...]
    fts_expr: str
    diagnostics_summary: dict[str, Any]
    graph_stats: dict[str, Any]
    semantic_stats: dict[str, Any]
    pool_counts: dict[str, Any]
    total_elapsed_ms: float
    deadline_exceeded: bool
    truncated_for_budget: bool
    serialized_bytes: int
    all_candidate_ids: tuple[int, ...] = ()
    all_candidate_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class RetrievalResponse:
    """Compact developer/agent-facing response envelope (never mixes generations)."""

    schema_version: str
    workspace_id: str
    generation: int
    snapshot_id: str
    request_id: str
    profile: str
    regime: str
    policy_version: str
    status: RetrievalStatus
    degraded_reasons: tuple[str, ...]
    evidence_strength: EvidenceStrength
    next_action: str
    results: tuple[CandidateRecord, ...]
    protected_refs: tuple[CandidateRecord, ...]
    pagination: PaginationInfo
    counts: PoolCounts
    serialized_bytes: int = 0
    retryable: bool = False
    retry_after_action: str | None = None
    diagnostics_digest: dict[str, Any] = field(default_factory=dict)
    receipt: RetrievalReceipt | None = None
    # Full ranked pool retained internally for library/evaluation consumers (not packed in compact)
    full_pool: tuple[CandidateRecord, ...] = field(default=(), repr=False)
    graph_projection: GraphProjection | None = field(default=None, repr=False)

    def to_compact_dict(
        self,
        *,
        max_reasons: int = DEFAULT_MAX_REASONS,
        include_details: bool = True,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema": self.schema_version,
            "ws": self.workspace_id,
            "gen": self.generation,
            "snap": self.snapshot_id,
            "req": self.request_id,
            "profile": self.profile,
            "regime": self.regime,
            "policy": self.policy_version,
            "status": self.status.value,
            "evidence": self.evidence_strength.value,
            "next": self.next_action,
            "degraded": list(self.degraded_reasons),
            "results": [
                c.to_compact(max_reasons=max_reasons if include_details else 0)
                for c in self.results
            ],
            "protected": [
                c.to_compact(max_reasons=1 if include_details else 0) for c in self.protected_refs
            ],
            "page": {
                "off": self.pagination.offset,
                "size": self.pagination.page_size,
                "total": self.pagination.total_unique,
                "vis": self.pagination.visible_count,
                "rem_prot": self.pagination.remaining_protected,
                "more": self.pagination.has_more,
                "cursor": self.pagination.cursor,
                "broaden": self.pagination.can_broaden,
                "btok": self.pagination.broaden_token,
            },
            "counts": {
                "pool": self.counts.unique_total,
                "exact": self.counts.enumerated_exact,
                "lex": self.counts.enumerated_lexical,
                "prot": self.counts.protected_total,
                "graph_add": self.counts.graph_added,
                "sem_add": self.counts.semantic_added,
                "rec_add": self.counts.recovery_added,
                "proj_files": self.counts.projected_files,
                "omit_ctx": self.counts.omitted_context,
                "origins": self.counts.origin_counts,
            },
        }
        if include_details and self.diagnostics_digest:
            payload["diag"] = self.diagnostics_digest
        if self.retryable:
            payload["retry"] = True
        return payload


def serialize_json_utf8(obj: dict[str, Any]) -> bytes:
    """Serialize dict deterministically with preserved Unicode characters."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def pack_response_to_budget(
    resp: RetrievalResponse,
    *,
    budget_bytes: int = DEFAULT_RESPONSE_BUDGET_BYTES,
) -> tuple[dict[str, Any], int, bool]:
    """Pack compact response within `budget_bytes` without ever slicing strings/JSON.

    Order of shedding:
      1. Full compact view (max_reasons=2, diagnostics digest included)
      2. Trim reasons to 1 and drop optional diagnostics digest
      3. Trim reasons to 0
      4. Pop trailing non-protected results (then protected_refs) as complete records,
         updating pagination `more=True` & `vis`
      5. Raise ValueError if even the empty minimum envelope cannot fit.
    """
    if budget_bytes < MIN_ENVELOPE_BUDGET_BYTES:
        raise ValueError(
            f"response_budget_bytes={budget_bytes} is smaller than minimum "
            f"{MIN_ENVELOPE_BUDGET_BYTES}"
        )

    def _finalize(d: dict[str, Any]) -> tuple[dict[str, Any], int]:
        d["bytes"] = 0
        raw = serialize_json_utf8(d)
        # Re-serialize once with exact byte-length field accounted for
        for _ in range(3):
            cur = len(raw)
            if d["bytes"] == cur:
                return d, cur
            d["bytes"] = cur
            raw = serialize_json_utf8(d)
        return d, len(raw)

    # Attempt 1: full compact
    cand = resp.to_compact_dict(max_reasons=DEFAULT_MAX_REASONS, include_details=True)
    cand, size = _finalize(cand)
    if size <= budget_bytes:
        return cand, size, False

    # Attempt 2: fewer reasons, drop diag
    cand = resp.to_compact_dict(max_reasons=1, include_details=False)
    cand, size = _finalize(cand)
    if size <= budget_bytes:
        return cand, size, True

    # Attempt 3: zero reasons
    cand = resp.to_compact_dict(max_reasons=0, include_details=False)
    cand, size = _finalize(cand)
    if size <= budget_bytes:
        return cand, size, True

    # Attempt 4: paginate complete candidate records cleanly (never truncate strings/Unicode!)
    while cand["results"]:
        cand["results"].pop()
        cand["page"]["vis"] = len(cand["results"])
        cand["page"]["more"] = True
        cand, size = _finalize(cand)
        if size <= budget_bytes:
            return cand, size, True

    while cand["protected"]:
        cand["protected"].pop()
        cand["page"]["rem_prot"] = int(cand["page"]["rem_prot"]) + 1
        cand["page"]["more"] = True
        cand, size = _finalize(cand)
        if size <= budget_bytes:
            return cand, size, True

    raise ValueError(
        f"Minimum retrieval envelope ({size} B) exceeds response_budget_bytes={budget_bytes}"
    )


def error_response(
    *,
    request: RetrievalRequest,
    request_id: str,
    status: RetrievalStatus,
    reason: str,
    next_action: str,
    generation: int = 0,
    snapshot_id: str = "",
    workspace_id: str = "",
    retryable: bool = False,
) -> RetrievalResponse:
    """Build a structured non-raising error response matching the envelope contract."""
    return RetrievalResponse(
        schema_version=RETRIEVAL_SCHEMA_VERSION,
        workspace_id=workspace_id or request.workspace_id or "",
        generation=generation,
        snapshot_id=snapshot_id,
        request_id=request_id,
        profile=request.profile.value,
        regime=QueryRegime.VAGUE_OR_ZERO_OVERLAP.value,
        policy_version=RANKING_POLICY_VERSION,
        status=status,
        degraded_reasons=(reason,),
        evidence_strength=EvidenceStrength.NONE,
        next_action=next_action,
        results=(),
        protected_refs=(),
        pagination=PaginationInfo(
            offset=0,
            page_size=request.limit,
            total_unique=0,
            visible_count=0,
            remaining_protected=0,
            has_more=False,
        ),
        counts=PoolCounts(
            unique_total=0,
            enumerated_exact=0,
            enumerated_lexical=0,
            protected_total=0,
            protected_direct=0,
            protected_lexical=0,
            graph_added=0,
            semantic_added=0,
            recovery_added=0,
            scored_total=0,
            projected_files=0,
            omitted_context=0,
        ),
        retryable=retryable,
        retry_after_action=next_action if retryable else None,
    )
