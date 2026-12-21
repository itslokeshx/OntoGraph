"""OntoGraph Phase 2 diagnostic retrieval, discovery, ranking, and Feature Schema v1."""

from __future__ import annotations

from ontograph.retrieval.contracts import (
    DEFAULT_DEADLINE_MS,
    DEFAULT_PAGE_SIZE,
    DEFAULT_RESPONSE_BUDGET_BYTES,
    FEATURE_SCHEMA_VERSION,
    RANKING_POLICY_VERSION,
    RETRIEVAL_SCHEMA_VERSION,
    CandidateRecord,
    EvidenceStrength,
    GraphProjection,
    PaginationInfo,
    PoolCounts,
    ProtectionKind,
    QueryRegime,
    ReasonRecord,
    RetrievalProfile,
    RetrievalReceipt,
    RetrievalRequest,
    RetrievalResponse,
    RetrievalStatus,
    pack_response_to_budget,
)
from ontograph.retrieval.diagnostics import CompiledDiagnostics, compile_diagnostics, redact_text
from ontograph.retrieval.features import (
    FEATURE_DIM,
    FEATURE_SCHEMA_DIGEST,
    FEATURE_SCHEMA_V1,
    load_feature_bundle,
    save_feature_bundle,
    schema_as_dict,
)
from ontograph.retrieval.query_compaction import (
    MAX_QUERY_TEXT_CHARS,
    QueryCompactionResult,
    compact_query_text,
)
from ontograph.retrieval.service import RetrievalService

__all__ = [
    "DEFAULT_DEADLINE_MS",
    "DEFAULT_PAGE_SIZE",
    "DEFAULT_RESPONSE_BUDGET_BYTES",
    "FEATURE_DIM",
    "FEATURE_SCHEMA_DIGEST",
    "FEATURE_SCHEMA_V1",
    "FEATURE_SCHEMA_VERSION",
    "MAX_QUERY_TEXT_CHARS",
    "RANKING_POLICY_VERSION",
    "RETRIEVAL_SCHEMA_VERSION",
    "CandidateRecord",
    "CompiledDiagnostics",
    "EvidenceStrength",
    "GraphProjection",
    "PaginationInfo",
    "PoolCounts",
    "ProtectionKind",
    "QueryCompactionResult",
    "QueryRegime",
    "ReasonRecord",
    "RetrievalProfile",
    "RetrievalReceipt",
    "RetrievalRequest",
    "RetrievalResponse",
    "RetrievalService",
    "RetrievalStatus",
    "compact_query_text",
    "compile_diagnostics",
    "load_feature_bundle",
    "pack_response_to_budget",
    "redact_text",
    "save_feature_bundle",
    "schema_as_dict",
]
