"""Typed, bounded contracts for Phase 4C general codebase intelligence."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class TaskIntent(StrEnum):
    """Deterministic task-aware routing categories (never claims calibrated probabilities)."""

    ARCHITECTURE_UNDERSTANDING = "architecture_understanding"
    FEATURE_IMPLEMENTATION = "feature_implementation"
    CODE_NAVIGATION = "code_navigation"
    REFACTORING = "refactoring"
    DEPENDENCY_ANALYSIS = "dependency_analysis"
    CHANGE_IMPACT = "change_impact"
    TESTING = "testing"
    BUG_LOCALIZATION = "bug_localization"
    UNKNOWN = "unknown"


class EvidenceConfidence(StrEnum):
    """Explicit epistemic label distinguishing facts, heuristics, assertions, and unknowns."""

    VERIFIED_FACT = "verified_fact"
    INFERRED_HEURISTIC = "inferred_heuristic"
    USER_ASSERTION = "user_assertion"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class RoutingDecision:
    """Result of deterministic task routing (heuristic signals, zero fabricated confidence)."""

    intent: TaskIntent
    explicit_override: bool
    is_ambiguous: bool
    mixed_intents: tuple[str, ...]
    route_target: str  # "bug_ranker" | "task_context" | "architecture" | "symbol_or_trace"
    rationale: str
    heuristic_signals: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExpansionHandle:
    """Opaque snapshot-bound handle for progressive context expansion (pre-MCP Phase 4D)."""

    token: str
    workspace_id: str
    generation: int
    snapshot_id: str
    target_kind: str  # "file_detail" | "symbol_neighbors" | "related_tests" | "source_excerpt"
    target_key: str
    label: str


@dataclass(frozen=True)
class ExpandedContextResult:
    """Bounded additional context fetched via a validated `ExpansionHandle`."""

    status: str  # "OK" | "INVALID_HANDLE" | "STALE_HANDLE" | "NOT_FOUND"
    handle_token: str
    workspace_id: str
    generation: int
    snapshot_id: str
    target_kind: str
    target_key: str
    payload: dict[str, Any]
    redacted: bool
    reason: str | None = None
    elapsed_ms: float = 0.0


@dataclass(frozen=True)
class CodebaseContext:
    """Bounded, evidence-backed repository architecture overview (no full tree or raw graph)."""

    workspace_id: str
    workspace_root: str
    snapshot_id: str
    generation: int
    freshness: str
    dirty_count: int
    lexical_ready: bool
    structural_ready: bool
    languages: dict[str, int]
    detected_frameworks: tuple[dict[str, Any], ...]
    modules: tuple[dict[str, Any], ...]
    entry_points: tuple[dict[str, Any], ...]
    boundaries: dict[str, tuple[str, ...]]
    routes: tuple[dict[str, Any], ...]
    controllers: tuple[dict[str, Any], ...]
    services: tuple[dict[str, Any], ...]
    data_models: tuple[dict[str, Any], ...]
    manifests: tuple[dict[str, Any], ...]
    tests: tuple[dict[str, Any], ...]
    key_relationships: tuple[dict[str, Any], ...]
    integration_points: tuple[dict[str, Any], ...]
    coverage_limitations: tuple[str, ...]
    unknowns: tuple[str, ...]
    redacted: bool
    truncated: bool
    elapsed_ms: float


@dataclass(frozen=True)
class SymbolDetail:
    """Exact or partial symbol definition record with ambiguity & location metadata."""

    node_id: int
    symbol_key: str
    kind: str
    subtype: str
    qualname: str
    short_name: str
    file_path: str | None
    language: str
    signature: str
    line_start: int
    line_end: int
    byte_start: int
    byte_end: int
    match_kind: str  # "exact_key" | "exact_qualname" | "exact_short" | "partial"
    ambiguous: bool
    evidence_kind: EvidenceConfidence = EvidenceConfidence.VERIFIED_FACT


@dataclass(frozen=True)
class SymbolLookupResult:
    """Reusable result for `find_symbol()` supporting exact, partial, and ambiguous matches."""

    workspace_id: str
    snapshot_id: str
    generation: int
    freshness: str
    query_symbol: str
    match_mode: str  # "exact" | "partial" | "none"
    ambiguous: bool
    matches: tuple[SymbolDetail, ...]
    truncated: bool
    coverage_notes: tuple[str, ...]
    elapsed_ms: float


@dataclass(frozen=True)
class DependencyEdgeView:
    """Single dependency edge distinguishing confirmed (trusted) vs inferred/unresolved refs."""

    src_node_id: int | None
    src_symbol: str
    src_path: str | None
    dst_node_id: int | None
    dst_symbol: str
    dst_path: str | None
    relation: str
    direction: str  # "out" | "in"
    hop: int
    confidence: float
    resolution_tier: str
    evidence_kind: str  # "confirmed" | "inferred" | "unresolved"


@dataclass(frozen=True)
class DependencyTraceResult:
    """Bounded, cycle-safe dependency trace separating confirmed vs inferred relationships."""

    workspace_id: str
    snapshot_id: str
    generation: int
    freshness: str
    seed_query: str
    ambiguous_seeds: bool
    seed_matches: tuple[dict[str, Any], ...]
    direction: str
    max_depth: int
    nodes: tuple[dict[str, Any], ...]
    edges: tuple[DependencyEdgeView, ...]
    cycles_detected: tuple[tuple[str, ...], ...]
    unresolved_refs: tuple[dict[str, Any], ...]
    truncated: bool
    exhaustiveness_note: str
    elapsed_ms: float


@dataclass(frozen=True)
class ChangeImpactResult:
    """Bounded incoming change-impact summary for one or more target files/symbols."""

    workspace_id: str
    snapshot_id: str
    generation: int
    freshness: str
    targets: tuple[dict[str, Any], ...]
    direct_dependents: tuple[dict[str, Any], ...]
    transitive_dependents: tuple[dict[str, Any], ...]
    affected_routes: tuple[dict[str, Any], ...]
    affected_data_entities: tuple[dict[str, Any], ...]
    affected_tests: tuple[dict[str, Any], ...]
    cycles_detected: tuple[tuple[str, ...], ...]
    unresolved_refs: tuple[dict[str, Any], ...]
    risk_notes: tuple[str, ...]
    truncated: bool
    exhaustiveness_note: str
    elapsed_ms: float


@dataclass(frozen=True)
class TaskContextItem:
    """Prioritized repository file context item (scores are heuristic, not probabilities)."""

    rank: int
    path: str
    language: str
    role: str
    score: float
    reasons: tuple[str, ...]
    symbols: tuple[dict[str, Any], ...]
    graph_evidence: tuple[dict[str, Any], ...]
    source_excerpt: str | None = None
    excerpt_redacted: bool = False
    hub_dampened: bool = False
    expansion_token: str | None = None
    excerpt_line_start: int = 1
    excerpt_line_end: int = 0
    excerpt_sha256: str = ""
    excerpt_eof: bool = False


@dataclass(frozen=True)
class TaskContextResult:
    """Bounded task-aware context bundle (pre-Phase 4D token packing & pre-Phase 4E MCP)."""

    workspace_id: str
    snapshot_id: str
    generation: int
    freshness: str
    dirty_count: int
    routing: RoutingDecision
    items: tuple[TaskContextItem, ...]
    related_tests: tuple[dict[str, Any], ...]
    related_configs: tuple[str, ...]
    dependencies_summary: dict[str, Any]
    uncertainties: tuple[str, ...]
    coverage_limitations: tuple[str, ...]
    expansion_handles: tuple[ExpansionHandle, ...] = ()
    bug_ranking_meta: dict[str, Any] | None = None
    degraded_reasons: tuple[str, ...] = ()
    input_summary: dict[str, Any] | None = None
    retrieval_mode: str = "ontology_assisted"  # "ontology_assisted" | "lexical_only" | "bug_ranker"
    status: str = "OK"
    truncated: bool = False
    elapsed_ms: float = 0.0
    extra_notes: tuple[str, ...] = field(default=())


__all__ = [
    "ChangeImpactResult",
    "CodebaseContext",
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
]
