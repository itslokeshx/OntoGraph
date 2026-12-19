"""Full-stack UI_LINK and HTTP_LINK (React, Next.js, Express, FastAPI) route resolution."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from ontograph.extractors.base import ExtractedHttpFact
from ontograph.extractors.web import join_route_paths, normalize_route
from ontograph.graph.models import GraphEdge, GraphNode, ReferenceSite
from ontograph.graph.ontology import (
    TIER_HEURISTIC_CONFIDENCE,
    NodeKind,
    RelationFamily,
    ResolutionTier,
)
from ontograph.resolve.imports import ImportResolutionResult, resolve_exported_symbol
from ontograph.resolve.symbols import (
    SymbolTable,
    file_node_key,
    route_node_key,
)

_REACT_BUILTINS: frozenset[str] = frozenset(
    {
        "useState",
        "useEffect",
        "useContext",
        "useReducer",
        "useCallback",
        "useMemo",
        "useRef",
        "useImperativeHandle",
        "useLayoutEffect",
        "useDebugValue",
        "useId",
        "useTransition",
        "useDeferredValue",
        "useSyncExternalStore",
    }
)


@dataclass
class WebResolutionResult:
    """Resolved UI_LINK and HTTP_LINK edges, ROUTE nodes, and ReferenceSites."""

    route_nodes: dict[str, GraphNode] = field(default_factory=dict)
    edges: list[GraphEdge] = field(default_factory=list)
    refs: list[ReferenceSite] = field(default_factory=list)


def _resolve_handler_symbol(
    table: SymbolTable,
    imp_res: ImportResolutionResult,
    file_path: str,
    expr: str,
    owner_qualname: str | None = None,
) -> GraphNode | None:
    """Resolve a component, event handler, or backend controller reference safely."""
    clean = expr.strip()
    if not clean:
        return None
    file_imps = imp_res.local_import_bindings.get(file_path, {})

    # Qualified member: ctrl.save / orders.revise
    if "." in clean:
        base, member = clean.rsplit(".", 1)
        if base in file_imps:
            tfile, _orig, is_ext = file_imps[base]
            if not is_ext and tfile is not None:
                hit = resolve_exported_symbol(table, imp_res.specifier_map, tfile, member)
                if hit is not None:
                    return hit
        cands = table.by_file_short.get((file_path, member), ())
        if len(cands) == 1:
            return cands[0]
        return None

    # Nested symbol inside the enclosing function/component (e.g., OrdersPanel.sendOrder)
    if owner_qualname and owner_qualname != "<module>":
        nested = table.by_file_qualname.get((file_path, f"{owner_qualname}.{clean}"))
        if nested is not None:
            return nested

    # Local symbol in file (function / component / hook / const)
    local_q = table.by_file_qualname.get((file_path, clean))
    if local_q is not None:
        return local_q
    cands = [n for n in table.by_file_short.get((file_path, clean), ()) if "." not in n.qualname]
    if len(cands) == 1:
        return cands[0]

    # Explicit import binding (including multi-hop barrels)
    if clean in file_imps:
        tfile, orig, is_ext = file_imps[clean]
        if not is_ext and tfile is not None:
            return resolve_exported_symbol(table, imp_res.specifier_map, tfile, orig)
    return None


def _compute_file_route_prefixes(
    table: SymbolTable,
    imp_res: ImportResolutionResult,
) -> dict[str, list[str]]:
    """Propagate Express app.use('/api', router) and FastAPI include_router prefixes."""
    prefixes: dict[str, list[str]] = {}
    mount_edges: list[tuple[str, str, str]] = []  # (from_file, target_file, prefix)

    for rel_path, ext in table.extractions.items():
        file_imps = imp_res.local_import_bindings.get(rel_path, {})
        for hf in ext.http_facts:
            if hf.fact_kind != "router_mount" or not hf.mount_target:
                continue
            target_var = hf.mount_target.strip()
            if target_var in file_imps:
                tfile, _orig, is_ext = file_imps[target_var]
                if not is_ext and tfile is not None:
                    mount_edges.append((rel_path, tfile, hf.raw_path))

    # Fixed-point propagation across mounted routers (cycle-safe depth <= 6)
    for _src_file, dst_file, pref in mount_edges:
        prefixes.setdefault(dst_file, [])
        norm = normalize_route(pref) if pref else ""
        if norm not in prefixes[dst_file]:
            prefixes[dst_file].append(norm)

    for _ in range(5):
        changed = False
        for src_file, dst_file, pref in mount_edges:
            for base_pref in prefixes.get(src_file, []):
                combined = join_route_paths(base_pref, pref)
                if combined not in prefixes.setdefault(dst_file, []):
                    prefixes[dst_file].append(combined)
                    changed = True
        if not changed:
            break
    return prefixes


def resolve_web_relationships(
    table: SymbolTable,
    imp_res: ImportResolutionResult,
    file_hashes: dict[str, str],
    generation: int,
    *,
    target_files: set[str] | None = None,
    external_routes_lookup: Callable[[str, str], list[GraphNode]] | None = None,
) -> WebResolutionResult:
    """Resolve UI_LINK (renders/event/hook) and HTTP_LINK (client->ROUTE->handler)."""
    result = WebResolutionResult()
    seen_edges: set[str] = set()

    # 1. UI_LINK
    for rel_path in sorted(table.extractions):
        if target_files is not None and rel_path not in target_files:
            continue
        ext = table.extractions[rel_path]
        fhash = file_hashes.get(rel_path, "")
        fkey = file_node_key(rel_path)
        for uf in ext.ui_facts:
            owner_node = (
                table.nodes[fkey]
                if uf.owner_qualname == "<module>"
                else table.by_file_qualname.get((rel_path, uf.owner_qualname), table.nodes[fkey])
            )
            if uf.fact_kind == "hook_call" and uf.component_name in _REACT_BUILTINS:
                continue

            target_expr = uf.handler_expr if uf.fact_kind == "event_binding" else uf.component_name
            if not target_expr:
                continue
            target_node = _resolve_handler_symbol(
                table,
                imp_res,
                rel_path,
                target_expr,
                owner_qualname=uf.owner_qualname,
            )
            if target_node is None:
                continue

            subtype = (
                f"bind:{uf.event_name}"
                if uf.fact_kind == "event_binding" and uf.event_name
                else uf.fact_kind
            )
            ekey = f"ui:{owner_node.symbol_key}->{target_node.symbol_key}:{subtype}"
            if ekey not in seen_edges:
                seen_edges.add(ekey)
                result.edges.append(
                    GraphEdge(
                        edge_key=ekey,
                        src_key=owner_node.symbol_key,
                        dst_key=target_node.symbol_key,
                        family=RelationFamily.UI_LINK,
                        subtype=subtype,
                        confidence=TIER_HEURISTIC_CONFIDENCE[ResolutionTier.EXACT_BINDING],
                        provenance=f"jsx_{uf.fact_kind}",
                        resolution_tier=ResolutionTier.EXACT_BINDING,
                        trusted=True,
                        source_file=rel_path,
                        byte_start=uf.byte_start,
                        byte_end=uf.byte_end,
                        line_start=uf.line_start,
                        line_end=uf.line_end,
                        source_sha256=fhash,
                        generation=generation,
                    )
                )

    # 2. HTTP_LINK: collect mounted prefixes & server routes first
    file_prefixes = _compute_file_route_prefixes(table, imp_res)
    # (pkg_root, method, norm_path) -> list[(handler_node, ExtractedHttpFact, rel_path)]
    routes_index: dict[tuple[str, str, str], list[tuple[GraphNode, ExtractedHttpFact, str]]] = {}
    routes_by_method_path: dict[tuple[str, str], list[str]] = {}

    for rel_path in sorted(table.extractions):
        ext = table.extractions[rel_path]
        fhash = file_hashes.get(rel_path, "")
        pkg_root = table.file_to_package.get(rel_path, "")
        prefixes_for_file = file_prefixes.get(rel_path, [""])
        local_router_prefixes = {
            hf.router_var: hf.raw_path
            for hf in ext.http_facts
            if hf.fact_kind == "router_prefix" and hf.router_var
        }

        for hf in ext.http_facts:
            if hf.fact_kind not in ("server_route", "next_route"):
                continue
            handler_node: GraphNode | None = None
            if hf.fact_kind == "next_route":
                handler_node = table.by_file_qualname.get((rel_path, hf.owner_qualname))
            elif hf.handler_expr:
                handler_node = _resolve_handler_symbol(
                    table,
                    imp_res,
                    rel_path,
                    hf.handler_expr,
                    owner_qualname=hf.owner_qualname,
                )
                if handler_node is None:
                    handler_node = table.by_file_qualname.get((rel_path, hf.owner_qualname))

            if handler_node is None:
                continue

            # Determine effective route paths (mount prefix + APIRouter prefix + route)
            router_local_pref = local_router_prefixes.get(hf.router_var or "", "")
            effective_paths = (
                [normalize_route(hf.raw_path)]
                if hf.fact_kind == "next_route" or (hf.router_var or "") == "app"
                else [
                    join_route_paths(join_route_paths(pref, router_local_pref), hf.raw_path)
                    for pref in prefixes_for_file
                ]
            )
            for norm_path in effective_paths:
                method_up = hf.method.upper()
                rkey = route_node_key(pkg_root or "root", hf.method, norm_path)
                routes_by_method_path.setdefault((method_up, norm_path), [])
                if rkey not in routes_by_method_path[(method_up, norm_path)]:
                    routes_by_method_path[(method_up, norm_path)].append(rkey)
                if target_files is None or rel_path in target_files:
                    if rkey not in result.route_nodes:
                        result.route_nodes[rkey] = GraphNode(
                            symbol_key=rkey,
                            kind=NodeKind.ROUTE,
                            subtype=hf.framework,
                            qualname=f"{method_up} {norm_path}",
                            short_name=norm_path,
                            file_path=rel_path,
                            byte_start=hf.byte_start,
                            byte_end=hf.byte_end,
                            line_start=hf.line_start,
                            line_end=hf.line_end,
                            metadata={
                                "method": method_up,
                                "path_template": norm_path,
                                "service": pkg_root or "root",
                                "framework": hf.framework,
                            },
                        )
                    routes_index.setdefault((pkg_root, method_up, norm_path), []).append(
                        (handler_node, hf, rel_path)
                    )
                    ekey = f"http_handle:{rkey}->{handler_node.symbol_key}"
                    if ekey not in seen_edges:
                        seen_edges.add(ekey)
                        result.edges.append(
                            GraphEdge(
                                edge_key=ekey,
                                src_key=rkey,
                                dst_key=handler_node.symbol_key,
                                family=RelationFamily.HTTP_LINK,
                                subtype="handle",
                                confidence=TIER_HEURISTIC_CONFIDENCE[ResolutionTier.ROUTE_MATCH],
                                provenance=f"{hf.framework}_route",
                                resolution_tier=ResolutionTier.ROUTE_MATCH,
                                trusted=True,
                                source_file=rel_path,
                                byte_start=hf.byte_start,
                                byte_end=hf.byte_end,
                                line_start=hf.line_start,
                                line_end=hf.line_end,
                                source_sha256=fhash,
                                generation=generation,
                                metadata={"method": method_up, "path": norm_path},
                            )
                        )

    # 3. Connect client_request -> matching ROUTE nodes (same method + normalized template)
    for rel_path in sorted(table.extractions):
        if target_files is not None and rel_path not in target_files:
            continue
        ext = table.extractions[rel_path]
        fhash = file_hashes.get(rel_path, "")
        fkey = file_node_key(rel_path)
        for hf in ext.http_facts:
            if hf.fact_kind != "client_request":
                continue
            caller_node = (
                table.nodes[fkey]
                if hf.owner_qualname == "<module>"
                else table.by_file_qualname.get((rel_path, hf.owner_qualname), table.nodes[fkey])
            )
            norm_path = normalize_route(hf.raw_path)
            method = hf.method.upper()

            # Match exact method + normalized path via O(1) dictionary lookup + optional SQLite
            matching_rkeys = list(routes_by_method_path.get((method, norm_path), ()))
            if external_routes_lookup is not None:
                for ext_rnode in external_routes_lookup(method, norm_path):
                    if ext_rnode.symbol_key not in matching_rkeys:
                        matching_rkeys.append(ext_rnode.symbol_key)
                        result.route_nodes.setdefault(ext_rnode.symbol_key, ext_rnode)

            if len(matching_rkeys) == 1:
                rkey = matching_rkeys[0]
                ekey = f"http_req:{caller_node.symbol_key}->{rkey}"
                if ekey not in seen_edges:
                    seen_edges.add(ekey)
                    result.edges.append(
                        GraphEdge(
                            edge_key=ekey,
                            src_key=caller_node.symbol_key,
                            dst_key=rkey,
                            family=RelationFamily.HTTP_LINK,
                            subtype="request",
                            confidence=TIER_HEURISTIC_CONFIDENCE[ResolutionTier.ROUTE_MATCH],
                            provenance=f"{hf.framework}_route_match",
                            resolution_tier=ResolutionTier.ROUTE_MATCH,
                            trusted=True,
                            source_file=rel_path,
                            byte_start=hf.byte_start,
                            byte_end=hf.byte_end,
                            line_start=hf.line_start,
                            line_end=hf.line_end,
                            source_sha256=fhash,
                            generation=generation,
                            metadata={"method": method, "path": norm_path},
                        )
                    )
                result.refs.append(
                    ReferenceSite(
                        ref_key=f"ref_http:{rel_path}:{hf.byte_start}",
                        owner_key=caller_node.symbol_key,
                        source_file=rel_path,
                        raw_name=f"{method} {hf.raw_path}",
                        kind="http_request",
                        byte_start=hf.byte_start,
                        byte_end=hf.byte_end,
                        line_start=hf.line_start,
                        line_end=hf.line_end,
                        resolution_status=ResolutionTier.ROUTE_MATCH,
                        provenance=f"{hf.framework}_route_match",
                        target_key=rkey,
                        confidence=TIER_HEURISTIC_CONFIDENCE[ResolutionTier.ROUTE_MATCH],
                        evidence={"method": method, "normalized_path": norm_path},
                    )
                )
            elif len(matching_rkeys) > 1:
                # Multiple service handlers match the same route -> ambiguous, lower trust!
                for rkey in matching_rkeys:
                    ekey = f"http_req:{caller_node.symbol_key}->{rkey}"
                    if ekey not in seen_edges:
                        seen_edges.add(ekey)
                        result.edges.append(
                            GraphEdge(
                                edge_key=ekey,
                                src_key=caller_node.symbol_key,
                                dst_key=rkey,
                                family=RelationFamily.HTTP_LINK,
                                subtype="request_ambiguous",
                                confidence=TIER_HEURISTIC_CONFIDENCE[ResolutionTier.AMBIGUOUS],
                                provenance="multiple_service_routes",
                                resolution_tier=ResolutionTier.AMBIGUOUS,
                                trusted=False,
                                source_file=rel_path,
                                byte_start=hf.byte_start,
                                byte_end=hf.byte_end,
                                line_start=hf.line_start,
                                line_end=hf.line_end,
                                source_sha256=fhash,
                                generation=generation,
                                metadata={"method": method, "path": norm_path},
                            )
                        )
                result.refs.append(
                    ReferenceSite(
                        ref_key=f"ref_http:{rel_path}:{hf.byte_start}",
                        owner_key=caller_node.symbol_key,
                        source_file=rel_path,
                        raw_name=f"{method} {hf.raw_path}",
                        kind="http_request",
                        byte_start=hf.byte_start,
                        byte_end=hf.byte_end,
                        line_start=hf.line_start,
                        line_end=hf.line_end,
                        resolution_status=ResolutionTier.AMBIGUOUS,
                        provenance="multiple_service_routes",
                        confidence=TIER_HEURISTIC_CONFIDENCE[ResolutionTier.AMBIGUOUS],
                        evidence={"candidates": matching_rkeys},
                    )
                )
            else:
                result.refs.append(
                    ReferenceSite(
                        ref_key=f"ref_http:{rel_path}:{hf.byte_start}",
                        owner_key=caller_node.symbol_key,
                        source_file=rel_path,
                        raw_name=f"{method} {hf.raw_path}",
                        kind="http_request",
                        byte_start=hf.byte_start,
                        byte_end=hf.byte_end,
                        line_start=hf.line_start,
                        line_end=hf.line_end,
                        resolution_status=ResolutionTier.UNRESOLVED,
                        provenance="no_matching_backend_route",
                        confidence=0.0,
                        evidence={"method": method, "normalized_path": norm_path},
                    )
                )

    return result
