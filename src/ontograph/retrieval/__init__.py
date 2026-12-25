"""OntoGraph Phase 2 diagnostic retrieval, discovery, ranking, and Feature Schema v1."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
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
    from ontograph.retrieval.diagnostics import (
        CompiledDiagnostics,
        compile_diagnostics,
        redact_text,
    )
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

_LAZY_MAP: dict[str, tuple[str, str]] = {
    "DEFAULT_DEADLINE_MS": ("ontograph.retrieval.contracts", "DEFAULT_DEADLINE_MS"),
    "DEFAULT_PAGE_SIZE": ("ontograph.retrieval.contracts", "DEFAULT_PAGE_SIZE"),
    "DEFAULT_RESPONSE_BUDGET_BYTES": (
        "ontograph.retrieval.contracts",
        "DEFAULT_RESPONSE_BUDGET_BYTES",
    ),
    "FEATURE_SCHEMA_VERSION": ("ontograph.retrieval.contracts", "FEATURE_SCHEMA_VERSION"),
    "RANKING_POLICY_VERSION": ("ontograph.retrieval.contracts", "RANKING_POLICY_VERSION"),
    "RETRIEVAL_SCHEMA_VERSION": ("ontograph.retrieval.contracts", "RETRIEVAL_SCHEMA_VERSION"),
    "CandidateRecord": ("ontograph.retrieval.contracts", "CandidateRecord"),
    "EvidenceStrength": ("ontograph.retrieval.contracts", "EvidenceStrength"),
    "GraphProjection": ("ontograph.retrieval.contracts", "GraphProjection"),
    "PaginationInfo": ("ontograph.retrieval.contracts", "PaginationInfo"),
    "PoolCounts": ("ontograph.retrieval.contracts", "PoolCounts"),
    "ProtectionKind": ("ontograph.retrieval.contracts", "ProtectionKind"),
    "QueryRegime": ("ontograph.retrieval.contracts", "QueryRegime"),
    "ReasonRecord": ("ontograph.retrieval.contracts", "ReasonRecord"),
    "RetrievalProfile": ("ontograph.retrieval.contracts", "RetrievalProfile"),
    "RetrievalReceipt": ("ontograph.retrieval.contracts", "RetrievalReceipt"),
    "RetrievalRequest": ("ontograph.retrieval.contracts", "RetrievalRequest"),
    "RetrievalResponse": ("ontograph.retrieval.contracts", "RetrievalResponse"),
    "RetrievalStatus": ("ontograph.retrieval.contracts", "RetrievalStatus"),
    "pack_response_to_budget": ("ontograph.retrieval.contracts", "pack_response_to_budget"),
    "CompiledDiagnostics": ("ontograph.retrieval.diagnostics", "CompiledDiagnostics"),
    "compile_diagnostics": ("ontograph.retrieval.diagnostics", "compile_diagnostics"),
    "redact_text": ("ontograph.retrieval.diagnostics", "redact_text"),
    "FEATURE_DIM": ("ontograph.retrieval.features", "FEATURE_DIM"),
    "FEATURE_SCHEMA_DIGEST": ("ontograph.retrieval.features", "FEATURE_SCHEMA_DIGEST"),
    "FEATURE_SCHEMA_V1": ("ontograph.retrieval.features", "FEATURE_SCHEMA_V1"),
    "load_feature_bundle": ("ontograph.retrieval.features", "load_feature_bundle"),
    "save_feature_bundle": ("ontograph.retrieval.features", "save_feature_bundle"),
    "schema_as_dict": ("ontograph.retrieval.features", "schema_as_dict"),
    "MAX_QUERY_TEXT_CHARS": ("ontograph.retrieval.query_compaction", "MAX_QUERY_TEXT_CHARS"),
    "QueryCompactionResult": ("ontograph.retrieval.query_compaction", "QueryCompactionResult"),
    "compact_query_text": ("ontograph.retrieval.query_compaction", "compact_query_text"),
    "RetrievalService": ("ontograph.retrieval.service", "RetrievalService"),
}


def __getattr__(name: str) -> Any:
    spec = _LAZY_MAP.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    mod = importlib.import_module(spec[0])
    val = getattr(mod, spec[1])
    globals()[name] = val
    return val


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
