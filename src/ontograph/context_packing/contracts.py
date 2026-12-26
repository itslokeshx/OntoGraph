"""Versioned compact universal response contract helpers (Phase 4D / Phase 4E-ready)."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

CONTEXT_PACK_SCHEMA_VERSION = "ontograph-pack-v1"


class EvidenceState(StrEnum):
    """Explicit evidence sufficiency states (never inferred from length alone)."""

    COMPLETE_FILE = "COMPLETE_FILE"
    COMPLETE_SYMBOL = "COMPLETE_SYMBOL"
    EDIT_READY = "EDIT_READY"
    PARTIAL = "PARTIAL"
    FOLDED = "FOLDED"
    REDACTED = "REDACTED"
    STALE = "STALE"
    PROVISIONAL_UNINDEXED = "PROVISIONAL_UNINDEXED"


_OMISSION_MARKERS: tuple[str, ...] = (
    "... [docstring ",
    "... [comment ",
    "... [comments ",
    "... [imports ",
    "... [omitted ",
    "... doc L",
    "... folded L",
    "[REDACTED]",
    "[REDACTED_",
)


def verify_edit_ready_span(
    text: str,
    line_start: int,
    line_end: int,
    *,
    snapshot_id: str | None = None,
    complete: bool = False,
    folded: bool = False,
    partial: bool = False,
    redacted: bool = False,
    compacted: bool = False,
    freshness: str | None = "verified",
    expected_text: str | None = None,
) -> bool:
    """Return True iff a span is verbatim, fresh, unredacted, complete, and line-exact."""
    if not text or not snapshot_id:
        return False
    if freshness and freshness != "verified":
        return False
    if line_start < 1 or line_end < line_start:
        return False
    if not complete or folded or partial or redacted or compacted:
        return False
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    if expected_text is not None:
        exp_norm = expected_text.replace("\r\n", "\n").replace("\r", "\n")
        if norm != exp_norm:
            return False
    if norm.count("\n") + 1 != (line_end - line_start + 1):
        return False
    if any(ord(ch) < 32 and ch not in ("\n", "\t") for ch in norm):
        return False
    return not any(m in norm for m in _OMISSION_MARKERS)

# Compact single-letter epistemic codes (zero calibrated-probability claims).
EPISTEMIC_LEGEND: dict[str, str] = {
    "v": "verified_fact",
    "h": "inferred_heuristic",
    "u": "user_assertion",
    "c": "confirmed_edge",
    "i": "inferred_edge",
    "?": "unresolved_or_unknown",
}

_KIND_MAP: dict[str, str] = {
    "verified_fact": "v",
    "inferred_heuristic": "h",
    "user_assertion": "u",
    "confirmed": "c",
    "inferred": "i",
    "unresolved": "?",
    "unknown": "?",
}


def compact_ev(kind: str | None) -> str:
    """Map verbose epistemic label to compact code."""
    if not kind:
        return "?"
    return _KIND_MAP.get(kind, "?")


def drop_empty(mapping: dict[str, Any]) -> dict[str, Any]:
    """Drop keys with None, empty string, empty list/tuple/dict (preserves False and 0)."""
    out: dict[str, Any] = {}
    for k, v in mapping.items():
        if v is None or v == "" or v == [] or v == () or v == {}:
            continue
        out[k] = v
    return out


class PathTable:
    """Deduplicates repeated repo-relative file paths into compact integer indices."""

    def __init__(self) -> None:
        self._paths: list[str] = []
        self._index: dict[str, int] = {}

    def ref(self, path: str | None) -> int | None:
        if not path:
            return None
        idx = self._index.get(path)
        if idx is None:
            idx = len(self._paths)
            self._index[path] = idx
            self._paths.append(path)
        return idx

    @property
    def values(self) -> list[str]:
        return list(self._paths)


def base_envelope(
    *,
    resp_type: str,
    status: str,
    profile: str,
    workspace_id: str,
    snapshot_id: str,
    generation: int,
    freshness: str | None = None,
    dirty_count: int = 0,
    untrusted_data: bool = True,
) -> dict[str, Any]:
    """Build minimal universal envelope header shared across all 8 compact response types."""
    env: dict[str, Any] = {
        "v": CONTEXT_PACK_SCHEMA_VERSION,
        "type": resp_type,
        "prof": profile,
        "st": status,
    }
    if workspace_id:
        env["ws"] = workspace_id
    if snapshot_id:
        env["snap"] = snapshot_id
    if generation > 0:
        env["gen"] = generation
    if freshness and freshness != "verified":
        env["fresh"] = freshness
        if dirty_count > 0:
            env["dirty"] = dirty_count
    if untrusted_data:
        env["untrusted"] = True
    return env


__all__ = [
    "CONTEXT_PACK_SCHEMA_VERSION",
    "EPISTEMIC_LEGEND",
    "EvidenceState",
    "PathTable",
    "base_envelope",
    "compact_ev",
    "drop_empty",
    "verify_edit_ready_span",
]
