"""Typed graph domain models for nodes, reference sites, edges, and source slices."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ontograph.graph.ontology import NodeKind, RelationFamily, ResolutionTier


@dataclass(frozen=True, slots=True)
class GraphNode:
    """Canonical persistent node record."""

    symbol_key: str
    kind: NodeKind
    subtype: str
    qualname: str
    short_name: str
    file_path: str | None = None
    signature: str = ""
    byte_start: int = 0
    byte_end: int = 0
    line_start: int = 0
    line_end: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)
    node_id: int | None = None


@dataclass(frozen=True, slots=True)
class ReferenceSite:
    """Concrete syntactic reference site preserving provenance and uncertainty."""

    ref_key: str
    owner_key: str
    source_file: str
    raw_name: str
    kind: str
    byte_start: int
    byte_end: int
    line_start: int
    line_end: int
    resolution_status: ResolutionTier
    provenance: str
    receiver_expr: str | None = None
    arity: int | None = None
    target_key: str | None = None
    confidence: float = 0.0
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class GraphEdge:
    """Canonical forward directed relationship (reverse derived deterministically)."""

    edge_key: str
    src_key: str
    dst_key: str
    family: RelationFamily
    subtype: str
    confidence: float
    provenance: str
    resolution_tier: ResolutionTier
    trusted: bool
    source_file: str | None = None
    byte_start: int = 0
    byte_end: int = 0
    line_start: int = 0
    line_end: int = 0
    source_sha256: str | None = None
    generation: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SourceSlice:
    """Byte-exact source span anchored to a pinned snapshot."""

    file_path: str
    sha256: str
    byte_start: int
    byte_end: int
    line_start: int
    line_end: int
    content_bytes: bytes
    text: str | None
    snapshot_id: str
    encoding: str = "utf-8"
    encoding_reliable: bool = True
    stale: bool = False
    stale_reason: str | None = None
