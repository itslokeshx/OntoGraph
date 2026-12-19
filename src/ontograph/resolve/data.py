"""Static database, ORM model, DOM, and configuration DATA_ENTITY resolution."""

from __future__ import annotations

from dataclasses import dataclass, field

from ontograph.graph.models import GraphEdge, GraphNode
from ontograph.graph.ontology import (
    TIER_HEURISTIC_CONFIDENCE,
    NodeKind,
    RelationFamily,
    ResolutionTier,
)
from ontograph.resolve.symbols import SymbolTable, data_node_key, file_node_key


@dataclass
class DataResolutionResult:
    """Resolved DATA_ENTITY nodes and ACCESSES_DATA edges."""

    data_nodes: dict[str, GraphNode] = field(default_factory=dict)
    edges: list[GraphEdge] = field(default_factory=list)


def resolve_data_access(
    table: SymbolTable,
    file_hashes: dict[str, str],
    generation: int,
    *,
    target_files: set[str] | None = None,
) -> DataResolutionResult:
    """Materialize DATA_ENTITY nodes and emit ACCESSES_DATA edges (without storing secrets)."""
    result = DataResolutionResult()
    seen_edges: set[str] = set()

    for rel_path in sorted(table.extractions):
        if target_files is not None and rel_path not in target_files:
            continue
        ext = table.extractions[rel_path]
        fhash = file_hashes.get(rel_path, "")
        fkey = file_node_key(rel_path)

        for df in ext.data_facts:
            owner_node = (
                table.nodes[fkey]
                if df.owner_qualname == "<module>"
                else table.by_file_qualname.get((rel_path, df.owner_qualname), table.nodes[fkey])
            )
            dkey = data_node_key(df.domain, df.entity_key)
            if dkey not in result.data_nodes:
                result.data_nodes[dkey] = GraphNode(
                    symbol_key=dkey,
                    kind=NodeKind.DATA_ENTITY,
                    subtype=df.domain,
                    qualname=df.entity_key,
                    short_name=df.entity_key.split(":")[-1],
                    file_path=rel_path,
                    byte_start=df.byte_start,
                    byte_end=df.byte_end,
                    line_start=df.line_start,
                    line_end=df.line_end,
                    metadata={"domain": df.domain},
                )
            ekey = f"data:{owner_node.symbol_key}->{dkey}:{df.access_mode}"
            if ekey not in seen_edges:
                seen_edges.add(ekey)
                result.edges.append(
                    GraphEdge(
                        edge_key=ekey,
                        src_key=owner_node.symbol_key,
                        dst_key=dkey,
                        family=RelationFamily.ACCESSES_DATA,
                        subtype=df.access_mode,
                        confidence=TIER_HEURISTIC_CONFIDENCE[ResolutionTier.EXACT_BINDING],
                        provenance=f"static_{df.domain}",
                        resolution_tier=ResolutionTier.EXACT_BINDING,
                        trusted=True,
                        source_file=rel_path,
                        byte_start=df.byte_start,
                        byte_end=df.byte_end,
                        line_start=df.line_start,
                        line_end=df.line_end,
                        source_sha256=fhash,
                        generation=generation,
                    )
                )

    return result
