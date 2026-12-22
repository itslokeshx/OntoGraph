"""OntoGraph — local-first, read-only, model-agnostic MCP code intelligence engine."""

from __future__ import annotations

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

__version__ = "0.1.0rc1"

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
