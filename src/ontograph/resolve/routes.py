"""Full-stack UI_LINK and HTTP_LINK (React, Next.js, Express, FastAPI) route resolution."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from ontograph.extractors.base import ExtractedHttpFact
from ontograph.extractors.web import (
    classify_url_origin,
    extract_static_route_suffix,
    has_dynamic_leading_path_segment,
    join_route_paths,
    normalize_route,
)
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


def _format_app_service_ns(pkg_root: str, app_file: str, app_scope: str, app_var: str) -> str:
    """Build a deterministic app-aware route namespace preserving package & instance identity."""
    pkg = pkg_root or "root"
    scope_part = f"{app_scope}:" if app_scope and app_scope != "<module>" else ""
    var_part = app_var or "router"
    return f"{pkg}::{app_file}#{scope_part}{var_part}"


def _resolve_compound_in_file(
    table: SymbolTable,
    imp_res: ImportResolutionResult,
    file_path: str,
    qualified_expr: str,
) -> GraphNode | None:
    """Resolve a compound symbol (e.g. Card.Header) declared inside `file_path`."""
    direct = table.by_file_qualname.get((file_path, qualified_expr))
    if direct is not None:
        return direct
    ext = table.extractions.get(file_path)
    if ext is None:
        return None
    target = ext.compound_exports.get(qualified_expr)
    if target is None:
        return None
    return _resolve_handler_symbol(table, imp_res, file_path, target)


def _resolve_handler_symbol(
    table: SymbolTable,
    imp_res: ImportResolutionResult,
    file_path: str,
    expr: str,
    owner_qualname: str | None = None,
    *,
    allow_this_member: bool = False,
) -> GraphNode | None:
    """Resolve a component, event handler, or backend controller reference safely.

    Never strips a qualified member prefix (e.g. `Command.Item`) down to a bare local name.
    """
    clean = expr.strip()
    if not clean or clean == "<dynamic>":
        return None
    file_imps = imp_res.local_import_bindings.get(file_path, {})

    # 1. Exact qualified symbol inside the same file (covers inline callbacks & compound defs)
    exact_q = table.by_file_qualname.get((file_path, clean))
    if exact_q is not None:
        return exact_q

    # 2. Qualified member expression (namespace import, compound component, or controller.method)
    if "." in clean:
        ext = table.extractions.get(file_path)
        if ext is not None and clean in ext.compound_exports:
            return _resolve_handler_symbol(
                table,
                imp_res,
                file_path,
                ext.compound_exports[clean],
                owner_qualname=owner_qualname,
            )

        root_base, rest = clean.split(".", 1)
        if allow_this_member and root_base == "this" and owner_qualname and "." in owner_qualname:
            cls_q = owner_qualname.rsplit(".", 1)[0]
            cls_node = table.by_file_qualname.get((file_path, cls_q))
            if cls_node is not None:
                return table.class_methods.get(cls_node.symbol_key, {}).get(rest)

        if root_base in file_imps:
            tfile, orig, is_ext = file_imps[root_base]
            if is_ext or tfile is None:
                return None
            # Namespace import (`import * as Icons` -> `Icons.Logo`) or CJS (`user.view`)
            hit = resolve_exported_symbol(table, imp_res.specifier_map, tfile, rest)
            if hit is not None:
                return hit
            # Compound export on imported component (`import { Card }` -> `<Card.Header />`)
            candidates = [f"{root_base}.{rest}"]
            if orig and orig not in ("*", "default"):
                candidates.insert(0, f"{orig}.{rest}")
            elif orig == "default":
                def_exp = table.exports_by_file.get(tfile, {}).get("default")
                if def_exp is not None and def_exp[0]:
                    candidates.insert(0, f"{def_exp[0]}.{rest}")
            for cand in candidates:
                comp_hit = _resolve_compound_in_file(table, imp_res, tfile, cand)
                if comp_hit is not None:
                    return comp_hit
        # Never strip `root_base.` and fall back to an unrelated local symbol named `rest`!
        return None

    # 3. Nested symbol inside the enclosing function/component (e.g., OrdersPanel.sendOrder)
    if owner_qualname and owner_qualname != "<module>":
        nested = table.by_file_qualname.get((file_path, f"{owner_qualname}.{clean}"))
        if nested is not None:
            return nested

    # 4. Local symbol in file (function / component / hook / const)
    cands = [n for n in table.by_file_short.get((file_path, clean), ()) if "." not in n.qualname]
    if len(cands) == 1:
        return cands[0]

    # 5. Explicit import binding (including multi-hop barrels)
    if clean in file_imps:
        tfile, orig, is_ext = file_imps[clean]
        if not is_ext and tfile is not None:
            return resolve_exported_symbol(table, imp_res.specifier_map, tfile, orig)
    return None


def _build_axios_client_map(
    table: SymbolTable,
    imp_res: ImportResolutionResult,
) -> dict[str, dict[str, str]]:
    """Propagate exported `axios.create({ baseURL })` bindings across imports and barrels."""
    clients: dict[str, dict[str, str]] = {
        rel_path: dict(ext.http_client_bindings)
        for rel_path, ext in table.extractions.items()
        if ext.http_client_bindings
    }

    def _resolve_export_client(tfile: str, exp_name: str, seen: set[tuple[str, str]]) -> str | None:
        key = (tfile, exp_name)
        if key in seen:
            return None
        seen.add(key)
        fclients = clients.get(tfile, {})
        if exp_name in fclients:
            return fclients[exp_name]
        exp_map = table.exports_by_file.get(tfile, {})
        entry = exp_map.get(exp_name)
        if entry is not None:
            local_name, src_spec, _is_star = entry
            if src_spec is None:
                if local_name in fclients:
                    return fclients[local_name]
            else:
                next_file = imp_res.specifier_map.get(tfile, {}).get(src_spec)
                if next_file is not None:
                    return _resolve_export_client(next_file, local_name, seen)
        for star_spec in table.star_reexports.get(tfile, ()):
            next_file = imp_res.specifier_map.get(tfile, {}).get(star_spec)
            if next_file is not None:
                hit = _resolve_export_client(next_file, exp_name, seen)
                if hit is not None:
                    return hit
        return None

    for _ in range(4):
        changed = False
        for rel_path in sorted(table.extractions):
            file_imps = imp_res.local_import_bindings.get(rel_path, {})
            for local_name, (tfile, orig, is_ext) in file_imps.items():
                if is_ext or tfile is None:
                    continue
                if local_name in clients.get(rel_path, {}):
                    continue
                base_url = _resolve_export_client(tfile, orig, set())
                if base_url is not None:
                    clients.setdefault(rel_path, {})[local_name] = base_url
                    changed = True
        if not changed:
            break
    return clients


def _is_verified_express_fact(
    table: SymbolTable,
    imp_res: ImportResolutionResult,
    rel_path: str,
    hf: ExtractedHttpFact,
) -> bool:
    """Confirm receiver provenance for Express route registrations and router mounts."""
    if hf.framework != "express":
        return True
    if hf.receiver_kind not in ("express_app", "express_router"):
        return False
    # If `express` is explicitly imported from an external package other than 'express', reject.
    file_imps = imp_res.local_import_bindings.get(rel_path, {})
    ext = table.extractions.get(rel_path)
    if ext is not None and hf.receiver_kind == "express_app":
        for imp in ext.imports:
            for _orig, local in imp.imported_names:
                if local == "express":
                    spec = imp.module_specifier
                    if spec == "express" or spec.startswith("express/"):
                        return True
                    tfile, _o, is_ext = file_imps.get("express", (None, "", True))
                    if is_ext or tfile is None:
                        return False
                    pkg_root = table.file_to_package.get(tfile, "")
                    pkg_node = table.nodes.get(f"pkg:{pkg_root or '.'}")
                    if pkg_node is not None and pkg_node.qualname == "express":
                        return True
                    return spec.startswith((".", "/"))
    return True


def _build_python_web_map(
    table: SymbolTable,
    imp_res: ImportResolutionResult,
) -> dict[str, dict[str, str]]:
    """Propagate exported FastAPI/APIRouter/Flask/Blueprint bindings across imports."""
    web_map: dict[str, dict[str, str]] = {
        rel_path: dict(ext.web_bindings)
        for rel_path, ext in table.extractions.items()
        if ext.web_bindings
    }
    for _ in range(4):
        changed = False
        for rel_path in sorted(table.extractions):
            file_imps = imp_res.local_import_bindings.get(rel_path, {})
            for local_name, (tfile, orig, is_ext) in file_imps.items():
                if is_ext or tfile is None:
                    continue
                if local_name in web_map.get(rel_path, {}):
                    continue
                hit = web_map.get(tfile, {}).get(orig)
                if hit is not None:
                    web_map.setdefault(rel_path, {})[local_name] = hit
                    changed = True
        if not changed:
            break
    return web_map


def _resolve_python_web_identity(
    py_web_map: dict[str, dict[str, str]],
    rel_path: str,
    hf: ExtractedHttpFact,
) -> tuple[str, str]:
    """Return verified (framework, receiver_kind) for Python web decorators & mounts."""
    if hf.receiver_kind in ("fastapi_app", "fastapi_router"):
        return "fastapi", hf.receiver_kind
    if hf.receiver_kind in ("flask_app", "flask_blueprint"):
        return "flask", hf.receiver_kind
    recv = (hf.receiver_expr or hf.router_var or "").split(".", 1)[0]
    if recv:
        hit = py_web_map.get(rel_path, {}).get(recv)
        if hit in ("fastapi_app", "fastapi_router"):
            return "fastapi", hit
        if hit in ("flask_app", "flask_blueprint"):
            return "flask", hit
    return "unknown", "unknown"


def _compute_router_app_owners(
    table: SymbolTable,
    imp_res: ImportResolutionResult,
    py_web_map: dict[str, dict[str, str]] | None = None,
) -> dict[str, list[tuple[str, str, str, str]]]:
    """Propagate root app ownership & prefixes across mounted routers (cycle-safe).

    Returns: child_file -> list[(app_file, app_scope, app_var, combined_prefix)]
    """
    mount_edges: list[tuple[str, str, str, str, str]] = []
    for rel_path, ext in table.extractions.items():
        file_imps = imp_res.local_import_bindings.get(rel_path, {})
        for hf in ext.http_facts:
            if hf.fact_kind != "router_mount" or not hf.mount_target:
                continue
            if hf.framework == "express":
                if not _is_verified_express_fact(table, imp_res, rel_path, hf):
                    continue
            else:
                fw, _rk = _resolve_python_web_identity(py_web_map or {}, rel_path, hf)
                if fw not in ("fastapi", "flask"):
                    continue
            cand_targets: list[str] = [hf.mount_target.strip()]
            for h_expr in reversed(hf.handler_exprs):
                cleaned_h = h_expr.strip()
                if cleaned_h and cleaned_h not in cand_targets:
                    cand_targets.append(cleaned_h)
            target_var = next((tv for tv in cand_targets if tv in file_imps), "")
            if target_var in file_imps:
                tfile, _orig, is_ext = file_imps[target_var]
                if not is_ext and tfile is not None:
                    norm_pref = normalize_route(hf.raw_path) if hf.raw_path else ""
                    mount_edges.append(
                        (
                            rel_path,
                            hf.router_scope or "<module>",
                            hf.router_var or "app",
                            tfile,
                            norm_pref,
                        )
                    )

    mounted_children = {dst for _sf, _ss, _sv, dst, _p in mount_edges}
    owners: dict[str, list[tuple[str, str, str, str]]] = {}

    # Seed mounts made directly by root apps (files not themselves mounted as child routers)
    for src_file, src_scope, src_var, dst_file, pref in mount_edges:
        if src_file not in mounted_children:
            entry = (src_file, src_scope, src_var, pref)
            lst = owners.setdefault(dst_file, [])
            if entry not in lst:
                lst.append(entry)

    # Fixed-point propagation for nested router -> sub-router mounts (cycle-safe depth <= 6)
    for _ in range(5):
        changed = False
        for src_file, _src_scope, _src_var, dst_file, pref in mount_edges:
            for app_file, app_scope, app_var, base_pref in list(owners.get(src_file, ())):
                combined = join_route_paths(base_pref, pref) if pref else base_pref
                entry = (app_file, app_scope, app_var, combined)
                lst = owners.setdefault(dst_file, [])
                if entry not in lst:
                    lst.append(entry)
                    changed = True
        if not changed:
            break
    return owners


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
                allow_this_member=(uf.fact_kind == "event_binding"),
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

    # 2. HTTP_LINK: propagate cross-file axios clients, Python web instances & router mounts
    axios_clients = _build_axios_client_map(table, imp_res)
    py_web_map = _build_python_web_map(table, imp_res)
    router_owners = _compute_router_app_owners(table, imp_res, py_web_map=py_web_map)
    routes_by_method_path: dict[tuple[str, str], list[str]] = {}

    for rel_path in sorted(table.extractions):
        ext = table.extractions[rel_path]
        fhash = file_hashes.get(rel_path, "")
        pkg_root = table.file_to_package.get(rel_path, "")
        local_router_prefixes = {
            hf.router_var: hf.raw_path
            for hf in ext.http_facts
            if hf.fact_kind == "router_prefix" and hf.router_var
        }

        for hf in ext.http_facts:
            if hf.fact_kind not in ("server_route", "next_route"):
                continue
            eff_fw = hf.framework
            eff_rk = hf.receiver_kind
            if hf.fact_kind == "server_route" and hf.framework == "express":
                if not _is_verified_express_fact(table, imp_res, rel_path, hf):
                    continue
            elif hf.fact_kind == "server_route":
                eff_fw, eff_rk = _resolve_python_web_identity(py_web_map, rel_path, hf)
                if eff_fw not in ("fastapi", "flask"):
                    if target_files is None or rel_path in target_files:
                        fkey = file_node_key(rel_path)
                        owner_k = (
                            table.nodes[fkey].symbol_key
                            if hf.owner_qualname == "<module>"
                            else table.by_file_qualname.get(
                                (rel_path, hf.owner_qualname), table.nodes[fkey]
                            ).symbol_key
                        )
                        result.refs.append(
                            ReferenceSite(
                                ref_key=f"ref_http_route:{rel_path}:{hf.byte_start}",
                                owner_key=owner_k,
                                source_file=rel_path,
                                raw_name=f"{hf.method.upper()} {hf.raw_path}",
                                kind="http_route",
                                byte_start=hf.byte_start,
                                byte_end=hf.byte_end,
                                line_start=hf.line_start,
                                line_end=hf.line_end,
                                receiver_expr=hf.receiver_expr,
                                resolution_status=ResolutionTier.UNRESOLVED,
                                provenance="unverified_route_framework",
                                confidence=0.0,
                                evidence={"decorator_receiver": hf.receiver_expr},
                            )
                        )
                    continue

            handler_node: GraphNode | None = None
            if hf.fact_kind == "next_route":
                handler_node = table.by_file_qualname.get((rel_path, hf.owner_qualname))
            elif eff_fw in ("fastapi", "flask"):
                handler_node = table.by_file_qualname.get(
                    (rel_path, hf.handler_expr or hf.owner_qualname)
                )
            elif hf.handler_expr:
                # Express: resolve exact handler/inline callback; NEVER fall back to owner_qualname!
                handler_node = _resolve_handler_symbol(
                    table,
                    imp_res,
                    rel_path,
                    hf.handler_expr,
                    owner_qualname=hf.owner_qualname,
                )

            if handler_node is None and eff_fw != "express":
                continue

            # Determine app-scoped owners + effective normalized paths
            router_local_pref = local_router_prefixes.get(hf.router_var or "", "")
            if hf.fact_kind == "next_route":
                owner_specs = [
                    (pkg_root or "root", normalize_route(hf.raw_path), rel_path, "nextjs")
                ]
            elif eff_rk in ("express_app", "fastapi_app", "flask_app"):
                ns = _format_app_service_ns(
                    pkg_root, rel_path, hf.router_scope or "<module>", hf.router_var or "app"
                )
                owner_specs = [(ns, normalize_route(hf.raw_path), rel_path, hf.router_var or "app")]
            elif rel_path in router_owners:
                owner_specs = []
                for app_file, app_scope, app_var, mount_pref in router_owners[rel_path]:
                    app_pkg = table.file_to_package.get(app_file, pkg_root)
                    ns = _format_app_service_ns(app_pkg, app_file, app_scope, app_var)
                    eff_p = join_route_paths(
                        join_route_paths(mount_pref, router_local_pref), hf.raw_path
                    )
                    owner_specs.append((ns, eff_p, app_file, app_var))
            else:
                ns = _format_app_service_ns(
                    pkg_root, rel_path, hf.router_scope or "<module>", hf.router_var or "router"
                )
                eff_p = join_route_paths(router_local_pref, hf.raw_path)
                owner_specs = [(ns, eff_p, rel_path, hf.router_var or "router")]

            for service_ns, norm_path, app_file, app_var in owner_specs:
                method_up = hf.method.upper()
                rkey = route_node_key(service_ns, hf.method, norm_path)
                routes_by_method_path.setdefault((method_up, norm_path), [])
                if rkey not in routes_by_method_path[(method_up, norm_path)]:
                    routes_by_method_path[(method_up, norm_path)].append(rkey)
                if target_files is not None and rel_path not in target_files:
                    continue

                if rkey not in result.route_nodes:
                    result.route_nodes[rkey] = GraphNode(
                        symbol_key=rkey,
                        kind=NodeKind.ROUTE,
                        subtype=eff_fw,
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
                            "service": service_ns,
                            "app_file": app_file,
                            "app_var": app_var,
                            "framework": eff_fw,
                        },
                    )

                # Attach resolved middleware handlers (`HTTP_LINK/middleware`)
                for mw_expr in hf.handler_exprs:
                    mw_node = _resolve_handler_symbol(
                        table,
                        imp_res,
                        rel_path,
                        mw_expr,
                        owner_qualname=hf.owner_qualname,
                    )
                    if mw_node is None:
                        continue
                    mkey = f"http_mw:{rkey}->{mw_node.symbol_key}"
                    if mkey not in seen_edges:
                        seen_edges.add(mkey)
                        result.edges.append(
                            GraphEdge(
                                edge_key=mkey,
                                src_key=rkey,
                                dst_key=mw_node.symbol_key,
                                family=RelationFamily.HTTP_LINK,
                                subtype="middleware",
                                confidence=TIER_HEURISTIC_CONFIDENCE[ResolutionTier.ROUTE_MATCH],
                                provenance=f"{eff_fw}_middleware",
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

                if handler_node is not None:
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
                                provenance=f"{eff_fw}_route",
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
                else:
                    # Express handler could not be resolved (e.g. factory call): record UNRESOLVED
                    fkey = file_node_key(rel_path)
                    owner_k = (
                        table.nodes[fkey].symbol_key
                        if hf.owner_qualname == "<module>"
                        else table.by_file_qualname.get(
                            (rel_path, hf.owner_qualname), table.nodes[fkey]
                        ).symbol_key
                    )
                    result.refs.append(
                        ReferenceSite(
                            ref_key=f"ref_http_handler:{rel_path}:{hf.byte_start}",
                            owner_key=owner_k,
                            source_file=rel_path,
                            raw_name=f"{method_up} {norm_path} -> {hf.handler_expr or '<none>'}",
                            kind="http_handler",
                            byte_start=hf.byte_start,
                            byte_end=hf.byte_end,
                            line_start=hf.line_start,
                            line_end=hf.line_end,
                            resolution_status=ResolutionTier.UNRESOLVED,
                            provenance="unresolved_route_handler",
                            confidence=0.0,
                            evidence={"route_key": rkey, "handler_expr": hf.handler_expr},
                        )
                    )

    # 3. Connect verified client_request -> matching ROUTE nodes (same method + normalized template)
    for rel_path in sorted(table.extractions):
        if target_files is not None and rel_path not in target_files:
            continue
        ext = table.extractions[rel_path]
        fhash = file_hashes.get(rel_path, "")
        fkey = file_node_key(rel_path)
        file_ax = axios_clients.get(rel_path, {})
        for hf in ext.http_facts:
            if hf.fact_kind != "client_request":
                continue

            raw_url = hf.raw_path
            framework = hf.framework
            if hf.receiver_kind == "maybe_http_client":
                recv_base = (hf.receiver_expr or "").split(".", 1)[0]
                if recv_base not in file_ax:
                    continue  # Not a proven HTTP client (e.g. Map.get / plain object)
                framework = "axios"
                client_base = file_ax[recv_base]
                if client_base and raw_url.startswith("/"):
                    raw_url = client_base.rstrip("/") + raw_url
            elif hf.receiver_kind == "axios_client" and hf.receiver_expr:
                client_base = file_ax.get(hf.receiver_expr.split(".", 1)[0], "")
                if client_base and raw_url.startswith("/"):
                    raw_url = client_base.rstrip("/") + raw_url

            caller_node = (
                table.nodes[fkey]
                if hf.owner_qualname == "<module>"
                else table.by_file_qualname.get((rel_path, hf.owner_qualname), table.nodes[fkey])
            )
            method = hf.method.upper()
            origin_kind = classify_url_origin(raw_url)
            if origin_kind == "external":
                result.refs.append(
                    ReferenceSite(
                        ref_key=f"ref_http:{rel_path}:{hf.byte_start}",
                        owner_key=caller_node.symbol_key,
                        source_file=rel_path,
                        raw_name=f"{method} {raw_url}",
                        kind="http_request",
                        byte_start=hf.byte_start,
                        byte_end=hf.byte_end,
                        line_start=hf.line_start,
                        line_end=hf.line_end,
                        resolution_status=ResolutionTier.EXTERNAL,
                        provenance="external_http_origin",
                        confidence=0.0,
                        evidence={"method": method, "origin": "external"},
                    )
                )
                continue

            is_dyn_lead = hf.has_dynamic_leading_segment or has_dynamic_leading_path_segment(
                raw_url
            )
            if is_dyn_lead:
                dyn_suffix = extract_static_route_suffix(raw_url)
                suffix_matches: list[str] = []
                if dyn_suffix is not None:
                    for (r_meth, r_path), rkeys in routes_by_method_path.items():
                        if r_meth == method and (
                            r_path == dyn_suffix or r_path.endswith(dyn_suffix)
                        ):
                            for rk in rkeys:
                                if rk not in suffix_matches:
                                    suffix_matches.append(rk)
                if dyn_suffix is None or len(suffix_matches) != 1:
                    result.refs.append(
                        ReferenceSite(
                            ref_key=f"ref_http:{rel_path}:{hf.byte_start}",
                            owner_key=caller_node.symbol_key,
                            source_file=rel_path,
                            raw_name=f"{method} {raw_url}",
                            kind="http_request",
                            byte_start=hf.byte_start,
                            byte_end=hf.byte_end,
                            line_start=hf.line_start,
                            line_end=hf.line_end,
                            resolution_status=ResolutionTier.UNRESOLVED,
                            provenance="dynamic_route_segment",
                            confidence=0.0,
                            evidence={"method": method, "raw_path": raw_url},
                        )
                    )
                    continue
                norm_path = dyn_suffix
                matching_rkeys = suffix_matches
            else:
                norm_path = normalize_route(raw_url)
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
                            provenance=f"{framework}_route_match",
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
                        raw_name=f"{method} {raw_url}",
                        kind="http_request",
                        byte_start=hf.byte_start,
                        byte_end=hf.byte_end,
                        line_start=hf.line_start,
                        line_end=hf.line_end,
                        resolution_status=ResolutionTier.ROUTE_MATCH,
                        provenance=f"{framework}_route_match",
                        target_key=rkey,
                        confidence=TIER_HEURISTIC_CONFIDENCE[ResolutionTier.ROUTE_MATCH],
                        evidence={"method": method, "normalized_path": norm_path},
                    )
                )
            elif len(matching_rkeys) > 1:
                # Multiple independent apps/services expose the same route -> AMBIGUOUS!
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
                        raw_name=f"{method} {raw_url}",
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
                        raw_name=f"{method} {raw_url}",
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
