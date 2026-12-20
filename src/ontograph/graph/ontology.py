"""Frozen v1.0 canonical graph ontology: 6 node kinds, 9 families, 18 directional IDs."""

from __future__ import annotations

import hashlib
from enum import IntEnum, StrEnum


class NodeKind(IntEnum):
    """Exactly six canonical persistent node kinds in OntoGraph v1.0."""

    PACKAGE = 0
    FILE = 1
    SYMBOL = 2
    ROUTE = 3
    DATA_ENTITY = 4
    UNRESOLVED = 5


class RelationFamily(IntEnum):
    """Nine forward canonical relation families (reverse ID = forward ID + 9)."""

    CONTAINS = 0
    IMPORTS = 1
    CALLS = 2
    INHERITS = 3
    UI_LINK = 4
    HTTP_LINK = 5
    ACCESSES_DATA = 6
    TESTS = 7
    CO_CHANGE = 8


REVERSE_OFFSET = 9
NUM_FORWARD_RELATIONS = 9
NUM_DIRECTIONAL_RELATIONS = 18

FORWARD_RELATION_NAMES: tuple[str, ...] = tuple(f.name for f in RelationFamily)
REVERSE_RELATION_NAMES: tuple[str, ...] = tuple(f"REV_{f.name}" for f in RelationFamily)
DIRECTIONAL_RELATION_NAMES: tuple[str, ...] = FORWARD_RELATION_NAMES + REVERSE_RELATION_NAMES


def reverse_relation_id(family: RelationFamily | int) -> int:
    """Return the reverse directional message ID for a forward relation family (0..8 -> 9..17)."""
    fid = int(family)
    if not (0 <= fid < NUM_FORWARD_RELATIONS):
        raise ValueError(f"Invalid forward relation family ID: {family}")
    return fid + REVERSE_OFFSET


def is_reverse_relation(directional_id: int) -> bool:
    """Return True if a directional ID (0..17) represents a reverse edge."""
    if not (0 <= directional_id < NUM_DIRECTIONAL_RELATIONS):
        raise ValueError(f"Invalid directional relation ID: {directional_id}")
    return directional_id >= REVERSE_OFFSET


def relation_family_from_directional(directional_id: int) -> RelationFamily:
    """Map a directional ID (0..17) back to its canonical forward RelationFamily (0..8)."""
    if not (0 <= directional_id < NUM_DIRECTIONAL_RELATIONS):
        raise ValueError(f"Invalid directional relation ID: {directional_id}")
    return RelationFamily(directional_id % REVERSE_OFFSET)


class ResolutionTier(StrEnum):
    """Explicit resolution outcome and evidence strength classifications."""

    EXACT_BINDING = "EXACT_BINDING"
    IMPORT_BINDING = "IMPORT_BINDING"
    TYPED_MEMBER = "TYPED_MEMBER"
    LEXICAL_SCOPE = "LEXICAL_SCOPE"
    INHERITED = "INHERITED"
    ROUTE_MATCH = "ROUTE_MATCH"
    SPECULATIVE = "SPECULATIVE"
    AMBIGUOUS = "AMBIGUOUS"
    EXTERNAL = "EXTERNAL"
    UNRESOLVED = "UNRESOLVED"


TRUSTED_TIERS: frozenset[ResolutionTier] = frozenset(
    {
        ResolutionTier.EXACT_BINDING,
        ResolutionTier.IMPORT_BINDING,
        ResolutionTier.TYPED_MEMBER,
        ResolutionTier.LEXICAL_SCOPE,
        ResolutionTier.INHERITED,
        ResolutionTier.ROUTE_MATCH,
    }
)

# Heuristic evidence strengths (explicitly NOT calibrated probabilities).
TIER_HEURISTIC_CONFIDENCE: dict[ResolutionTier, float] = {
    ResolutionTier.EXACT_BINDING: 0.95,
    ResolutionTier.IMPORT_BINDING: 0.90,
    ResolutionTier.TYPED_MEMBER: 0.85,
    ResolutionTier.ROUTE_MATCH: 0.85,
    ResolutionTier.LEXICAL_SCOPE: 0.80,
    ResolutionTier.INHERITED: 0.75,
    ResolutionTier.SPECULATIVE: 0.35,
    ResolutionTier.AMBIGUOUS: 0.20,
    ResolutionTier.EXTERNAL: 0.15,
    ResolutionTier.UNRESOLVED: 0.0,
}


def compute_ontology_schema_hash() -> str:
    """Return a deterministic SHA-256 hash locking the ontology kinds and relation IDs."""
    parts = [
        "nodes:" + ",".join(f"{k.value}={k.name}" for k in NodeKind),
        "rels:" + ",".join(f"{r.value}={r.name}" for r in RelationFamily),
        f"reverse_offset:{REVERSE_OFFSET}",
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


ONTOLOGY_SCHEMA_HASH = compute_ontology_schema_hash()
