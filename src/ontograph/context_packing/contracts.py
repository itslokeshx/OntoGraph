"""Versioned compact universal response contract helpers (Phase 4D / Phase 4E-ready)."""

from __future__ import annotations

from typing import Any

CONTEXT_PACK_SCHEMA_VERSION = "ontograph-pack-v1"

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
    "PathTable",
    "base_envelope",
    "compact_ev",
    "drop_empty",
]
