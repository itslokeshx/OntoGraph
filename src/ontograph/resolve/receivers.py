"""Scope-aware receiver type and inheritance resolution (prevents name-only false edges)."""

from __future__ import annotations

from collections import deque

from ontograph.extractors.base import ExtractedSymbol
from ontograph.graph.models import GraphEdge, GraphNode
from ontograph.graph.ontology import (
    TIER_HEURISTIC_CONFIDENCE,
    RelationFamily,
    ResolutionTier,
)
from ontograph.resolve.imports import ImportResolutionResult, resolve_exported_symbol
from ontograph.resolve.symbols import SymbolTable


def resolve_type_symbol(
    table: SymbolTable,
    imp_res: ImportResolutionResult,
    file_path: str,
    type_name: str,
) -> tuple[GraphNode | None, bool]:
    """Resolve a class/interface name in file scope without leaking across unrelated modules."""
    short = type_name.split(".")[-1]
    # 1. Explicit import binding in this file
    file_imps = imp_res.local_import_bindings.get(file_path, {})
    if "." in type_name:
        ns, member = type_name.split(".", 1)
        if ns in file_imps:
            tfile, _orig, is_ext = file_imps[ns]
            if is_ext or tfile is None:
                return None, True
            node = resolve_exported_symbol(table, imp_res.specifier_map, tfile, member)
            return node, False
    if short in file_imps:
        tfile, orig, is_ext = file_imps[short]
        if is_ext or tfile is None:
            return None, True
        node = resolve_exported_symbol(table, imp_res.specifier_map, tfile, orig)
        return node, False

    # 2. Same-file class or interface declaration
    for cand in table.by_file_short.get((file_path, short), ()):
        if cand.subtype in ("class", "interface", "struct"):
            return cand, False

    return None, False


def build_inheritance_edges(
    table: SymbolTable,
    imp_res: ImportResolutionResult,
    file_hashes: dict[str, str],
    generation: int,
    *,
    target_files: set[str] | None = None,
) -> tuple[list[GraphEdge], dict[str, list[GraphNode]]]:
    """Resolve class/interface inheritance chains and emit INHERITS edges."""
    edges: list[GraphEdge] = []
    supers_map: dict[str, list[GraphNode]] = {}
    seen: set[str] = set()

    for rel_path in sorted(table.extractions):
        fhash = file_hashes.get(rel_path, "")
        emit_for_file = target_files is None or rel_path in target_files
        for sym in table.extractions[rel_path].symbols:
            if not sym.superclasses:
                continue
            cls_node = table.by_file_qualname.get((rel_path, sym.qualname))
            if cls_node is None:
                continue
            for base_name in sym.superclasses:
                base_node, _is_ext = resolve_type_symbol(table, imp_res, rel_path, base_name)
                if base_node is None or base_node.symbol_key == cls_node.symbol_key:
                    continue
                supers_map.setdefault(cls_node.symbol_key, []).append(base_node)
                if not emit_for_file:
                    continue
                ekey = f"inherits:{cls_node.symbol_key}->{base_node.symbol_key}"
                if ekey not in seen:
                    seen.add(ekey)
                    edges.append(
                        GraphEdge(
                            edge_key=ekey,
                            src_key=cls_node.symbol_key,
                            dst_key=base_node.symbol_key,
                            family=RelationFamily.INHERITS,
                            subtype="extends",
                            confidence=TIER_HEURISTIC_CONFIDENCE[ResolutionTier.INHERITED],
                            provenance="class_heritage",
                            resolution_tier=ResolutionTier.INHERITED,
                            trusted=True,
                            source_file=rel_path,
                            byte_start=sym.byte_start,
                            byte_end=sym.byte_end,
                            line_start=sym.line_start,
                            line_end=sym.line_end,
                            source_sha256=fhash,
                            generation=generation,
                        )
                    )
    return edges, supers_map


def enclosing_class_for_symbol(
    table: SymbolTable,
    file_path: str,
    owner_sym: ExtractedSymbol | None,
) -> GraphNode | None:
    """Return the enclosing class node for a method/constructor, if any."""
    if owner_sym is None or owner_sym.parent_qualname in (None, "<module>"):
        return None
    parent = table.by_file_qualname.get((file_path, owner_sym.parent_qualname or ""))
    if parent is not None and parent.subtype in ("class", "interface", "struct"):
        return parent
    return None


def lookup_class_method(
    table: SymbolTable,
    supers_map: dict[str, list[GraphNode]],
    cls_node: GraphNode,
    method_name: str,
    *,
    include_bases: bool = True,
) -> tuple[GraphNode | None, ResolutionTier]:
    """Find method on class (exact) or via declared base classes (inherited), cycle-safe."""
    direct = table.class_methods.get(cls_node.symbol_key, {}).get(method_name)
    if direct is not None:
        return direct, ResolutionTier.TYPED_MEMBER
    if not include_bases:
        return None, ResolutionTier.UNRESOLVED

    queue = deque(supers_map.get(cls_node.symbol_key, ()))
    visited = {cls_node.symbol_key}
    while queue:
        base = queue.popleft()
        if base.symbol_key in visited:
            continue
        visited.add(base.symbol_key)
        m = table.class_methods.get(base.symbol_key, {}).get(method_name)
        if m is not None:
            return m, ResolutionTier.INHERITED
        queue.extend(supers_map.get(base.symbol_key, ()))
    return None, ResolutionTier.UNRESOLVED
