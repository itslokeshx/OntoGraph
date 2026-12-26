"""Typed, bounded contracts for Phase 4C general codebase intelligence."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class ExecutionRoute(StrEnum):
    """Internal Phase C adaptive execution strategies (not public MCP tools)."""

    NATIVE_PASSTHROUGH = "native_passthrough"
    EXACT_STRUCTURAL = "exact_structural"
    DIAGNOSTIC_LOCALIZATION = "diagnostic_localization"
    HYBRID_RETRIEVAL = "hybrid_retrieval"
    STRUCTURAL_CONTEXT = "structural_context"
    OUTPUT_COMPRESSION = "output_compression"


class RetrievalStage(StrEnum):
    """Discrete execution stages tracked for routing, escalation, and diagnostics."""

    INPUT_PROCESSING = "input_processing"
    EXACT_RESOLUTION = "exact_resolution"
    DIRECT_SOURCE_READ = "direct_source_read"
    DIAGNOSTIC_DISTILLATION = "diagnostic_distillation"
    LEXICAL_BM25 = "lexical_bm25"
    STRUCTURAL_MAP = "structural_map"
    DEPENDENCY_GRAPH = "dependency_graph"
    SEMANTIC_RETRIEVAL = "semantic_retrieval"
    GNN_RANKING = "gnn_ranking"
    LIGHTGBM_RANKING = "lightgbm_ranking"
    DETERMINISTIC_RANKING = "deterministic_ranking"
    LIFTED_PROPAGATION = "lifted_propagation"
    OUTPUT_COMPRESSION = "output_compression"
    EVIDENCE_PACKING = "evidence_packing"


class EscalationReason(StrEnum):
    """Evidence-driven escalation triggers (never based on model availability or prompt length)."""

    AMBIGUOUS_SYMBOL = "ambiguous_symbol"
    MISSING_FILE_OR_SYMBOL = "missing_file_or_symbol"
    STALE_INDEX_OR_FILE = "stale_index_or_file"
    INSUFFICIENT_STRUCTURAL_EVIDENCE = "insufficient_structural_evidence"
    DIAGNOSTIC_ANCHOR_INSUFFICIENT = "diagnostic_anchor_insufficient"
    CROSS_MODULE_SYMPTOM = "cross_module_symptom"
    DEPENDENCY_UNAVAILABLE = "dependency_unavailable"


class InputKind(StrEnum):
    """Explicit classification of untrusted input categories (Phase C.7)."""

    QUERY = "query"
    RAW_SOURCE = "raw_source"
    USER_LOG = "user_log"
    DIAGNOSTIC_EVIDENCE = "diagnostic_evidence"
    TERMINAL_OUTPUT = "terminal_output"
    STRUCTURED_COMMAND_RESULT = "structured_command_result"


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
    execution_route: ExecutionRoute | None = None
    reason_code: str | None = None


@dataclass(frozen=True)
class RouteAnchorEvidence:
    """Observable structural and diagnostic evidence available at routing time."""

    input_kind: InputKind = InputKind.QUERY
    explicit_paths: tuple[str, ...] = ()
    explicit_symbols: tuple[str, ...] = ()
    explicit_routes: tuple[str, ...] = ()
    inline_paths: tuple[str, ...] = ()
    line_references: tuple[tuple[str, int, int | None], ...] = ()
    inline_symbols: tuple[str, ...] = ()
    diagnostic_frame_count: int = 0
    diagnostic_error_count: int = 0
    failing_test_count: int = 0
    http_error_count: int = 0
    error_codes: tuple[str, ...] = ()
    has_compiler_diagnostic: bool = False
    has_sql_error: bool = False
    has_stack_trace: bool = False
    has_inline_log: bool = False
    has_log_file: bool = False
    command_output_bytes: int = 0
    command_output_lines: int = 0

    @property
    def has_exact_anchor(self) -> bool:
        return bool(
            self.explicit_paths
            or self.explicit_symbols
            or self.explicit_routes
            or self.inline_paths
            or self.line_references
            or self.inline_symbols
        )

    @property
    def has_diagnostic_evidence(self) -> bool:
        return bool(
            self.has_inline_log
            or self.has_log_file
            or self.has_stack_trace
            or self.has_compiler_diagnostic
            or self.has_sql_error
            or self.diagnostic_frame_count > 0
            or self.diagnostic_error_count > 0
            or self.failing_test_count > 0
            or self.http_error_count > 0
        )


@dataclass(frozen=True)
class ResourceConstraints:
    """Resource and budget constraints referencing existing OntoGraph config policies."""

    explicit_budget: str | int | None = None
    configured_default_budget: str | int = "balanced"
    recommended_budget: str = "balanced"
    deadline_ms: float = 1500.0
    max_escalations: int = 2
    allow_gnn: bool = True
    allow_semantic: bool = True
    allow_graph: bool = True


@dataclass(frozen=True)
class RouteRequest:
    """Surface-agnostic input to the shared Phase C AdaptiveOptimizationController."""

    query: str = ""
    tool_name: str = ""
    task_type: str | None = None
    explicit_paths: tuple[str, ...] = ()
    explicit_symbols: tuple[str, ...] = ()
    explicit_routes: tuple[str, ...] = ()
    log: str = ""
    stack: str = ""
    log_path: str | None = None
    command_output: str = ""
    input_kind: InputKind = InputKind.QUERY
    mode_override: str | None = None
    intent_override: TaskIntent | str | None = None
    budget_override: str | int | None = None
    default_budget: str | int = "balanced"
    deadline_ms: float = 1500.0
    deadline_monotonic: float | None = None
    use_graph: bool = True
    processed: Any | None = None


@dataclass(frozen=True)
class AdaptiveRouteDecision:
    """Deterministic internal execution plan emitted by `AdaptiveOptimizationController`."""

    route: ExecutionRoute
    reason_code: str
    task_intent: TaskIntent
    explicit_override: str | None
    evidence: RouteAnchorEvidence
    required_capabilities: tuple[str, ...]
    permitted_stages: frozenset[RetrievalStage]
    avoided_stages: frozenset[RetrievalStage]
    escalation_conditions: tuple[str, ...]
    deadline_monotonic: float | None
    constraints: ResourceConstraints
    adaptive_enabled: bool = True
    escalation_depth: int = 0
    passthrough_message: str | None = None

    def allows(self, stage: RetrievalStage) -> bool:
        return stage in self.permitted_stages


@dataclass(frozen=True)
class ExactStructuralMatch:
    """Single verified exact file or symbol match resolved via indexed SQLite lookups."""

    file_id: int
    path: str
    language: str
    sha256: str
    parse_status: str
    match_kind: str  # "exact_path" | "line_ref" | "exact_symbol" | "exact_route"
    anchor_text: str
    node_id: int | None = None
    symbol_key: str | None = None
    qualname: str | None = None
    subtype: str | None = None
    line_start: int | None = None
    line_end: int | None = None


@dataclass(frozen=True)
class ExactStructuralResolution:
    """Outcome of indexed exact path/line/symbol resolution without broad retrieval."""

    matches: tuple[ExactStructuralMatch, ...] = ()
    ambiguous: bool = False
    ambiguous_anchors: tuple[str, ...] = ()
    missing_anchors: tuple[str, ...] = ()
    stale_paths: tuple[str, ...] = ()
    missing_on_disk_paths: tuple[str, ...] = ()
    line_focus: dict[str, int] = field(default_factory=dict)
    notes: tuple[str, ...] = ()

    @property
    def matched_paths(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(m.path for m in self.matches))


@dataclass(frozen=True)
class RouteExecutionTrace:
    """Safe, bounded local diagnostic trace (zero prompts, zero source text, zero secrets)."""

    initial_route: ExecutionRoute
    final_route: ExecutionRoute
    reason_code: str
    adaptive_enabled: bool
    explicit_override: str | None
    escalations: tuple[str, ...]
    stages_executed: tuple[str, ...]
    stages_avoided: tuple[str, ...]
    candidate_count: int
    stage_timings_ms: dict[str, float]
    final_ranker: str | None
    serialized_bytes: int
    fallback_reason: str | None
    budget_selected: str
    truncated: bool = False
    deadline_exhausted: bool = False
    cancelled: bool = False

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "initial_route": self.initial_route.value,
            "final_route": self.final_route.value,
            "reason_code": self.reason_code,
            "adaptive_enabled": self.adaptive_enabled,
            "explicit_override": self.explicit_override,
            "escalations": list(self.escalations),
            "stages_executed": list(self.stages_executed),
            "stages_avoided": list(self.stages_avoided),
            "candidate_count": int(self.candidate_count),
            "stage_timings_ms": {
                str(k): round(float(v), 3) for k, v in self.stage_timings_ms.items()
            },
            "final_ranker": self.final_ranker,
            "serialized_bytes": int(self.serialized_bytes),
            "fallback_reason": self.fallback_reason,
            "budget_selected": self.budget_selected,
            "truncated": bool(self.truncated),
            "deadline_exhausted": bool(self.deadline_exhausted),
            "cancelled": bool(self.cancelled),
        }


@dataclass
class AdaptiveExecutionState:
    """Per-request mutable execution tracker preventing duplicate stage work on escalation."""

    initial_decision: AdaptiveRouteDecision
    current_decision: AdaptiveRouteDecision
    cancel_event: Any | None = None
    escalations: list[str] = field(default_factory=list)
    stages_executed: list[RetrievalStage] = field(default_factory=list)
    stage_timings_ms: dict[str, float] = field(default_factory=dict)
    cached_processed: Any | None = None
    cached_exact: ExactStructuralResolution | None = None
    deadline_exhausted: bool = False
    cancelled: bool = False

    def mark_stage(self, stage: RetrievalStage, elapsed_ms: float = 0.0) -> None:
        if stage not in self.stages_executed:
            self.stages_executed.append(stage)
        key = stage.value
        self.stage_timings_ms[key] = round(
            self.stage_timings_ms.get(key, 0.0) + max(0.0, float(elapsed_ms)), 3
        )

    def has_executed(self, stage: RetrievalStage) -> bool:
        return stage in self.stages_executed

    def is_cancelled(self) -> bool:
        if self.cancelled:
            return True
        if self.cancel_event is not None and bool(self.cancel_event.is_set()):
            self.cancelled = True
            return True
        return False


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
    "AdaptiveExecutionState",
    "AdaptiveRouteDecision",
    "ChangeImpactResult",
    "CodebaseContext",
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
]
