"""Phase 4C general codebase intelligence and task-aware context retrieval.

Reuses Phase 1 ontology/OGCSR/SQLite/FTS5, Phase 2 lexical/graph discovery,
Phase 4A lazy inference (only for genuine bug_localization tasks), and
Phase 4B input processing & redaction. Zero torch/lightgbm imports at module load.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ontograph.intelligence.contracts import (
        ChangeImpactResult,
        CodebaseContext,
        DependencyEdgeView,
        DependencyTraceResult,
        EvidenceConfidence,
        ExpandedContextResult,
        ExpansionHandle,
        RoutingDecision,
        SymbolDetail,
        SymbolLookupResult,
        TaskContextItem,
        TaskContextResult,
        TaskIntent,
    )
    from ontograph.intelligence.router import route_task
    from ontograph.intelligence.service import CodebaseIntelligenceService

_LAZY_MAP: dict[str, tuple[str, str]] = {
    "ChangeImpactResult": ("ontograph.intelligence.contracts", "ChangeImpactResult"),
    "CodebaseContext": ("ontograph.intelligence.contracts", "CodebaseContext"),
    "DependencyEdgeView": ("ontograph.intelligence.contracts", "DependencyEdgeView"),
    "DependencyTraceResult": ("ontograph.intelligence.contracts", "DependencyTraceResult"),
    "EvidenceConfidence": ("ontograph.intelligence.contracts", "EvidenceConfidence"),
    "ExpandedContextResult": ("ontograph.intelligence.contracts", "ExpandedContextResult"),
    "ExpansionHandle": ("ontograph.intelligence.contracts", "ExpansionHandle"),
    "RoutingDecision": ("ontograph.intelligence.contracts", "RoutingDecision"),
    "SymbolDetail": ("ontograph.intelligence.contracts", "SymbolDetail"),
    "SymbolLookupResult": ("ontograph.intelligence.contracts", "SymbolLookupResult"),
    "TaskContextItem": ("ontograph.intelligence.contracts", "TaskContextItem"),
    "TaskContextResult": ("ontograph.intelligence.contracts", "TaskContextResult"),
    "TaskIntent": ("ontograph.intelligence.contracts", "TaskIntent"),
    "route_task": ("ontograph.intelligence.router", "route_task"),
    "CodebaseIntelligenceService": (
        "ontograph.intelligence.service",
        "CodebaseIntelligenceService",
    ),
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
    "ChangeImpactResult",
    "CodebaseContext",
    "CodebaseIntelligenceService",
    "DependencyEdgeView",
    "DependencyTraceResult",
    "EvidenceConfidence",
    "ExpandedContextResult",
    "ExpansionHandle",
    "RoutingDecision",
    "SymbolDetail",
    "SymbolLookupResult",
    "TaskContextItem",
    "TaskContextResult",
    "TaskIntent",
    "route_task",
]
