"""Phase 4C general codebase intelligence and task-aware context retrieval.

Reuses Phase 1 ontology/OGCSR/SQLite/FTS5, Phase 2 lexical/graph discovery,
Phase 4A lazy inference (only for genuine bug_localization tasks), and
Phase 4B input processing & redaction. Zero torch/lightgbm imports at module load.
"""

from __future__ import annotations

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
