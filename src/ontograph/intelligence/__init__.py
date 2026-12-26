"""Phase 4C general codebase intelligence and task-aware context retrieval.

Reuses Phase 1 ontology/OGCSR/SQLite/FTS5, Phase 2 lexical/graph discovery,
Phase 4A lazy inference (only for genuine bug_localization tasks), and
Phase 4B input processing & redaction. Zero torch/lightgbm imports at module load.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ontograph.intelligence.contracts import (
        AdaptiveExecutionState,
        AdaptiveRouteDecision,
        ChangeImpactResult,
        CodebaseContext,
        DependencyEdgeView,
        DependencyTraceResult,
        EscalationReason,
        EvidenceConfidence,
        ExactStructuralMatch,
        ExactStructuralResolution,
        ExecutionRoute,
        ExpandedContextResult,
        ExpansionHandle,
        InputKind,
        ResourceConstraints,
        RetrievalStage,
        RouteAnchorEvidence,
        RouteExecutionTrace,
        RouteRequest,
        RoutingDecision,
        SymbolDetail,
        SymbolLookupResult,
        TaskContextItem,
        TaskContextResult,
        TaskIntent,
    )
    from ontograph.intelligence.router import (
        AdaptiveOptimizationController,
        is_adaptive_routing_enabled,
        resolve_exact_structural_candidates,
        route_task,
    )
    from ontograph.intelligence.service import CodebaseIntelligenceService

_LAZY_MAP: dict[str, tuple[str, str]] = {
    "AdaptiveExecutionState": ("ontograph.intelligence.contracts", "AdaptiveExecutionState"),
    "AdaptiveRouteDecision": ("ontograph.intelligence.contracts", "AdaptiveRouteDecision"),
    "ChangeImpactResult": ("ontograph.intelligence.contracts", "ChangeImpactResult"),
    "CodebaseContext": ("ontograph.intelligence.contracts", "CodebaseContext"),
    "DependencyEdgeView": ("ontograph.intelligence.contracts", "DependencyEdgeView"),
    "DependencyTraceResult": ("ontograph.intelligence.contracts", "DependencyTraceResult"),
    "EscalationReason": ("ontograph.intelligence.contracts", "EscalationReason"),
    "EvidenceConfidence": ("ontograph.intelligence.contracts", "EvidenceConfidence"),
    "ExactStructuralMatch": ("ontograph.intelligence.contracts", "ExactStructuralMatch"),
    "ExactStructuralResolution": ("ontograph.intelligence.contracts", "ExactStructuralResolution"),
    "ExecutionRoute": ("ontograph.intelligence.contracts", "ExecutionRoute"),
    "ExpandedContextResult": ("ontograph.intelligence.contracts", "ExpandedContextResult"),
    "ExpansionHandle": ("ontograph.intelligence.contracts", "ExpansionHandle"),
    "InputKind": ("ontograph.intelligence.contracts", "InputKind"),
    "ResourceConstraints": ("ontograph.intelligence.contracts", "ResourceConstraints"),
    "RetrievalStage": ("ontograph.intelligence.contracts", "RetrievalStage"),
    "RouteAnchorEvidence": ("ontograph.intelligence.contracts", "RouteAnchorEvidence"),
    "RouteExecutionTrace": ("ontograph.intelligence.contracts", "RouteExecutionTrace"),
    "RouteRequest": ("ontograph.intelligence.contracts", "RouteRequest"),
    "RoutingDecision": ("ontograph.intelligence.contracts", "RoutingDecision"),
    "SymbolDetail": ("ontograph.intelligence.contracts", "SymbolDetail"),
    "SymbolLookupResult": ("ontograph.intelligence.contracts", "SymbolLookupResult"),
    "TaskContextItem": ("ontograph.intelligence.contracts", "TaskContextItem"),
    "TaskContextResult": ("ontograph.intelligence.contracts", "TaskContextResult"),
    "TaskIntent": ("ontograph.intelligence.contracts", "TaskIntent"),
    "AdaptiveOptimizationController": (
        "ontograph.intelligence.router",
        "AdaptiveOptimizationController",
    ),
    "is_adaptive_routing_enabled": (
        "ontograph.intelligence.router",
        "is_adaptive_routing_enabled",
    ),
    "resolve_exact_structural_candidates": (
        "ontograph.intelligence.router",
        "resolve_exact_structural_candidates",
    ),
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
    "AdaptiveExecutionState",
    "AdaptiveOptimizationController",
    "AdaptiveRouteDecision",
    "ChangeImpactResult",
    "CodebaseContext",
    "CodebaseIntelligenceService",
    "DependencyEdgeView",
    "DependencyTraceResult",
    "EscalationReason",
    "EvidenceConfidence",
    "ExactStructuralMatch",
    "ExactStructuralResolution",
    "ExecutionRoute",
    "ExpandedContextResult",
    "ExpansionHandle",
    "InputKind",
    "ResourceConstraints",
    "RetrievalStage",
    "RouteAnchorEvidence",
    "RouteExecutionTrace",
    "RouteRequest",
    "RoutingDecision",
    "SymbolDetail",
    "SymbolLookupResult",
    "TaskContextItem",
    "TaskContextResult",
    "TaskIntent",
    "is_adaptive_routing_enabled",
    "resolve_exact_structural_candidates",
    "route_task",
]
