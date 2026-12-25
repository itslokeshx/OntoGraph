"""OntoGraph — local-first, read-only, model-agnostic MCP code intelligence engine."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ontograph.api import (
        EnrichedNeighbor,
        EnrichedTraversalNode,
        IndexPolicy,
        SourceSlice,
        SymbolMatch,
        SyncOptions,
        SyncReport,
        audit_snapshot,
        export_graph_json,
        find_symbol,
        get_index_status,
        inventory,
        neighbors,
        parse,
        pin_snapshot,
        read_source,
        sample_edges_for_review,
        search_lexical,
        sync,
        traverse,
    )

__version__ = "1.0.0"

_API_EXPORTS: frozenset[str] = frozenset(
    {
        "EnrichedNeighbor",
        "EnrichedTraversalNode",
        "IndexPolicy",
        "SourceSlice",
        "SymbolMatch",
        "SyncOptions",
        "SyncReport",
        "audit_snapshot",
        "export_graph_json",
        "find_symbol",
        "get_index_status",
        "inventory",
        "neighbors",
        "parse",
        "pin_snapshot",
        "read_source",
        "sample_edges_for_review",
        "search_lexical",
        "sync",
        "traverse",
    }
)


def __getattr__(name: str) -> Any:
    if name in _API_EXPORTS:
        from ontograph import api

        val = getattr(api, name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "EnrichedNeighbor",
    "EnrichedTraversalNode",
    "IndexPolicy",
    "SourceSlice",
    "SymbolMatch",
    "SyncOptions",
    "SyncReport",
    "__version__",
    "audit_snapshot",
    "export_graph_json",
    "find_symbol",
    "get_index_status",
    "inventory",
    "neighbors",
    "parse",
    "pin_snapshot",
    "read_source",
    "sample_edges_for_review",
    "search_lexical",
    "sync",
    "traverse",
]
