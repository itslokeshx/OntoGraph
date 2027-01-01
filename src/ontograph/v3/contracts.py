"""Minimal internal data contracts for OntoGraph V3 (never serialized raw to model context)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

BindingStatus = Literal["verified", "inferred", "ambiguous", "unresolved"]
EvidenceStatus = Literal["supported", "partial", "ambiguous", "insufficient"]
TaskMode = Literal["exact", "behavioral", "multi_symptom", "schema_or_contract", "architecture"]


@dataclass(frozen=True)
class Intent:
    """Runtime-parsed query intent, semantic constraints, and independent symptom clauses."""

    raw_query: str
    cleaned_query: str
    anchors: tuple[str, ...] = ()
    explicit_paths: tuple[str, ...] = ()
    explicit_symbols: tuple[str, ...] = ()
    explicit_routes: tuple[str, ...] = ()
    literals: tuple[str, ...] = ()
    operations: tuple[str, ...] = ()
    symptoms: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()
    temporal_constraints: tuple[str, ...] = ()
    observed_behaviors: tuple[str, ...] = ()
    triggers: tuple[str, ...] = ()
    instruction_clauses: tuple[str, ...] = ()
    instruction_terms: tuple[str, ...] = ()
    exclusions: tuple[str, ...] = ()
    mode: TaskMode = "behavioral"
    has_concurrency_cue: bool = False
    has_validation_cue: bool = False
    wants_schema_or_type: bool = False
    wants_tests: bool = False


@dataclass(frozen=True)
class ExpansionCandidate:
    """Compact descriptor for an omitted or truncated source span eligible for expansion."""

    file_path: str
    symbol_qualname: str
    line_start: int
    line_end: int
    reason: str
    kind: str = "source_excerpt"
    handle: str = ""


@dataclass(frozen=True)
class SymbolRef:
    """Canonical reference to an indexed symbol declaration in a pinned snapshot."""

    workspace_id: str
    snapshot_id: str
    language: str
    node_id: int
    symbol_key: str
    qualname: str
    short_name: str
    subtype: str
    file_path: str
    line_start: int
    line_end: int
    signature: str = ""
    symbol_role: str = "executable"


@dataclass(frozen=True)
class Binding:
    """Resolved (or explicitly uncertain) receiver/member/protocol binding at a callsite."""

    callsite_file: str
    callsite_line: int
    caller_qualname: str
    receiver_expr: str
    member_name: str
    target_options: tuple[SymbolRef, ...]
    relation: str  # "calls" | "override_dispatch" | "inherited_dispatch" | "protocol_bridge"
    evidence_spans: tuple[tuple[str, int, int], ...]
    status: BindingStatus
    resolved_receiver_type: str = ""
    note: str = ""


@dataclass(frozen=True)
class TraversalState:
    """Receiver-aware traversal state preserving concrete receiver separate from declaring scope."""

    symbol: SymbolRef
    declaring_scope: str
    concrete_receiver: str
    type_args: tuple[str, ...]
    callsite_line: int
    direction: Literal["forward", "backward"]
    role: str
    symptom_idx: int
    depth: int
    score: float


@dataclass(frozen=True)
class SlicedSpan:
    """Verbatim source slice verified against snapshot content."""

    file_path: str
    symbol_qualname: str
    line_start: int
    line_end: int
    text: str
    file_sha256: str
    is_complete_body: bool
    is_excerpt: bool
    role: str
    redacted: bool = False


@dataclass(frozen=True)
class CausalFact:
    """Single source-supported causal/behavioral fact in a candidate explanation branch."""

    statement_kind: str  # "entry" | "guard" | "transformation" | "dispatch" | "persistence" | "gap"
    related_symbols: tuple[str, ...]
    supporting_spans: tuple[SlicedSpan, ...]
    constraints: tuple[str, ...]
    status: BindingStatus
    symptom_idx: int = 0
    path_label: str = ""


@dataclass(frozen=True)
class EvidenceGroup:
    """Atomic packable unit of verbatim code plus its obligation tags and path provenance."""

    group_id: str
    symptom_idx: int
    obligations: frozenset[str]
    path_steps: tuple[str, ...]
    spans: tuple[SlicedSpan, ...]
    priority: float
    is_alternative: bool = False
    gap_note: str = ""


@dataclass(frozen=True)
class EvidenceSet:
    """Selected coherent evidence ready for compact rendering and post-render verification."""

    status: EvidenceStatus
    groups: tuple[EvidenceGroup, ...]
    gaps: tuple[str, ...]
    next_actions: tuple[str, ...]
    alternative_notes: tuple[str, ...] = ()
    limit_reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class V3StageMetrics:
    """Internal trace metrics kept strictly outside model-visible output."""

    aux_build_ms: float = 0.0
    aux_reused: bool = True
    retrieval_ms: float = 0.0
    gnn_ms: float = 0.0
    trace_ms: float = 0.0
    pack_ms: float = 0.0
    states_explored: int = 0
    edges_scanned: int = 0
    bodies_parsed: int = 0
    candidate_pool_size: int = 0
    rendered_bytes: int = 0
    ref_est_tokens: int = 0
    obligations_derived: tuple[str, ...] = ()
    obligations_covered: tuple[str, ...] = ()
    limit_reasons: tuple[str, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)


__all__ = [
    "Binding",
    "BindingStatus",
    "CausalFact",
    "EvidenceGroup",
    "EvidenceSet",
    "EvidenceStatus",
    "ExpansionCandidate",
    "Intent",
    "SlicedSpan",
    "SymbolRef",
    "TaskMode",
    "TraversalState",
    "V3StageMetrics",
]
