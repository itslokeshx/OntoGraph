"""Evidence-driven call resolution enforcing scope, bindings, receivers, and arity."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from ontograph.extractors.base import ExtractedCall, ExtractedSymbol
from ontograph.graph.models import GraphEdge, GraphNode, ReferenceSite
from ontograph.graph.ontology import (
    TIER_HEURISTIC_CONFIDENCE,
    TRUSTED_TIERS,
    NodeKind,
    RelationFamily,
    ResolutionTier,
)
from ontograph.resolve.imports import ImportResolutionResult, resolve_exported_symbol
from ontograph.resolve.receivers import (
    enclosing_class_for_symbol,
    lookup_class_method,
    resolve_type_symbol,
)
from ontograph.resolve.symbols import SymbolTable, file_node_key, unresolved_node_key

_COMMON_SHORT_NAMES: frozenset[str] = frozenset(
    {
        "get",
        "set",
        "add",
        "remove",
        "delete",
        "update",
        "save",
        "validate",
        "handle",
        "run",
        "init",
        "start",
        "stop",
        "open",
        "close",
        "read",
        "write",
        "send",
        "load",
        "dump",
        "parse",
        "format",
        "render",
        "create",
        "build",
        "map",
        "filter",
        "reduce",
        "find",
        "indexOf",
        "toString",
        "valueOf",
        "log",
        "warn",
        "error",
        "info",
        "debug",
        "print",
        "len",
        "str",
        "int",
        "float",
        "bool",
        "list",
        "dict",
        "tuple",
        "keys",
        "values",
        "items",
        "join",
        "split",
        "strip",
        "replace",
        "append",
        "extend",
        "pop",
        "push",
        "shift",
        "slice",
        "foo",
        "bar",
        "baz",
        "helper",
        "execute",
        "process",
    }
)


@dataclass
class CallResolutionResult:
    """Resolved CALLS / TESTS edges and full site-level ReferenceSites."""

    edges: list[GraphEdge] = field(default_factory=list)
    refs: list[ReferenceSite] = field(default_factory=list)
    unresolved_nodes: dict[str, GraphNode] = field(default_factory=dict)
    bare_fallback_calls: list[tuple[str, str]] = field(default_factory=list)


def _signature_arity_range(signature: str) -> tuple[int, int] | None:
    """Compute conservative (min_args, max_args) from a parameter list when unambiguous."""
    if not signature or not signature.startswith("("):
        return None
    inner = signature[1 : signature.rfind(")")] if ")" in signature else signature[1:]
    inner = inner.strip()
    if not inner:
        return (0, 0)
    if "..." in inner or "*" in inner:
        return None  # varargs / spread / *args / **kwargs
    parts = [p.strip() for p in inner.split(",") if p.strip()]
    # Ignore leading Python `self` / `cls` parameter when comparing call args
    if parts and parts[0].split(":")[0].strip() in ("self", "cls"):
        parts = parts[1:]
    required = 0
    for p in parts:
        if "=" in p or "?:" in p or p.endswith("?"):
            continue
        required += 1
    return (required, len(parts))


def _arity_compatible(call_arity: int, signature: str) -> bool:
    rng = _signature_arity_range(signature)
    if rng is None:
        return True
    lo, hi = rng
    return lo <= call_arity <= hi


def _scope_chain_for(
    table: SymbolTable,
    file_path: str,
    owner_qualname: str,
) -> list[ExtractedSymbol]:
    """Return nested enclosing ExtractedSymbols from innermost to outermost (skipping classes)."""
    chain: list[ExtractedSymbol] = []
    cur_q: str | None = owner_qualname
    while cur_q and cur_q != "<module>":
        gnode = table.by_file_qualname.get((file_path, cur_q))
        if gnode is None:
            break
        esym = table.extracted_sym_map.get(gnode.symbol_key)
        if esym is None:
            break
        if esym.subtype not in ("class", "interface"):
            chain.append(esym)
        cur_q = esym.parent_qualname
    return chain


def _resolve_single_call(
    call: ExtractedCall,
    file_path: str,
    owner_node: GraphNode,
    table: SymbolTable,
    imp_res: ImportResolutionResult,
    supers_map: dict[str, list[GraphNode]],
    global_short_lookup: Callable[[str], list[GraphNode]] | None = None,
    scope_cache: dict[str, list[ExtractedSymbol]] | None = None,
) -> tuple[GraphNode | None, ResolutionTier, str, bool]:
    owner_esym = table.extracted_sym_map.get(owner_node.symbol_key)
    if scope_cache is not None:
        scope_chain = scope_cache.get(call.owner_qualname)
        if scope_chain is None:
            scope_chain = _scope_chain_for(table, file_path, call.owner_qualname)
            scope_cache[call.owner_qualname] = scope_chain
    else:
        scope_chain = _scope_chain_for(table, file_path, call.owner_qualname)
    file_imps = imp_res.local_import_bindings.get(file_path, {})

    # 1. Qualified call: recv.method(...)
    if call.receiver_expr is not None:
        recv = call.receiver_expr.strip()

        # 1a. self.m() / this.m() / cls.m() -> enclosing class + inheritance
        if recv in ("self", "this", "cls"):
            cls_node = enclosing_class_for_symbol(table, file_path, owner_esym)
            if cls_node is not None:
                target, tier = lookup_class_method(table, supers_map, cls_node, call.raw_name)
                if target is not None and _arity_compatible(call.arity, target.signature):
                    final_tier = (
                        ResolutionTier.EXACT_BINDING
                        if tier == ResolutionTier.TYPED_MEMBER
                        else ResolutionTier.INHERITED
                    )
                    return target, final_tier, f"receiver_{recv}", False
            return None, ResolutionTier.UNRESOLVED, f"missing_{recv}_member", False

        # 1b. super.m() / super().m()
        if recv in ("super", "super()"):
            cls_node = enclosing_class_for_symbol(table, file_path, owner_esym)
            if cls_node is not None:
                for base in supers_map.get(cls_node.symbol_key, ()):
                    target, _ = lookup_class_method(table, supers_map, base, call.raw_name)
                    if target is not None and _arity_compatible(call.arity, target.signature):
                        return target, ResolutionTier.INHERITED, "receiver_super", False
            return None, ResolutionTier.UNRESOLVED, "missing_super_member", False

        # 1c. Declared variable / parameter / constructor type in scope chain
        recv_base = recv.split(".")[0]
        declared_type: str | None = None
        for frame in scope_chain:
            if recv_base in frame.param_types:
                declared_type = frame.param_types[recv_base]
                break
            if recv_base in frame.local_var_types:
                declared_type = frame.local_var_types[recv_base]
                break

        if declared_type is not None and recv == recv_base:
            cls_node, is_ext_type = resolve_type_symbol(table, imp_res, file_path, declared_type)
            if is_ext_type:
                return (
                    None,
                    ResolutionTier.EXTERNAL,
                    f"external_typed_receiver:{declared_type}",
                    False,
                )
            if cls_node is not None:
                target, tier = lookup_class_method(table, supers_map, cls_node, call.raw_name)
                if target is not None:
                    if not _arity_compatible(call.arity, target.signature):
                        return None, ResolutionTier.UNRESOLVED, "incompatible_arity", False
                    return target, tier, f"typed_receiver:{declared_type}", False
                return (
                    None,
                    ResolutionTier.UNRESOLVED,
                    f"member_missing_on_type:{declared_type}",
                    False,
                )

        # 1d. Imported namespace / module / require object: ns.fn(...) or ctrl.save(...)
        if recv_base in file_imps and recv == recv_base:
            tfile, orig, is_ext = file_imps[recv_base]
            if is_ext or tfile is None:
                return None, ResolutionTier.EXTERNAL, f"external_namespace:{recv_base}", False
            if orig in ("*", "default"):
                target = resolve_exported_symbol(table, imp_res.specifier_map, tfile, call.raw_name)
                if target is not None:
                    return (
                        target,
                        ResolutionTier.IMPORT_BINDING,
                        f"namespace_member:{recv_base}",
                        False,
                    )
            else:
                for cand in table.by_file_short.get((tfile, orig), ()):
                    if cand.subtype in ("class", "interface", "struct"):
                        target, _ = lookup_class_method(table, supers_map, cand, call.raw_name)
                        if target is not None and _arity_compatible(call.arity, target.signature):
                            return (
                                target,
                                ResolutionTier.IMPORT_BINDING,
                                f"imported_class_member:{recv_base}",
                                False,
                            )
            if call.reliability == "tags_ast":
                for cand in table.by_file_short.get((tfile, call.raw_name), ()):
                    if cand.subtype not in ("class", "interface", "struct"):
                        return (
                            cand,
                            ResolutionTier.IMPORT_BINDING,
                            f"namespace_fn:{recv_base}",
                            False,
                        )
                tdir = posixpath.dirname(tfile)
                src_ext = posixpath.splitext(tfile)[1].lower()
                if src_ext == ".go":
                    for cand in table.by_short_name.get(call.raw_name, ()):
                        if (
                            cand.file_path
                            and posixpath.dirname(cand.file_path) == tdir
                            and cand.file_path.endswith(".go")
                            and cand.subtype in ("function", "method")
                        ):
                            return (
                                cand,
                                ResolutionTier.IMPORT_BINDING,
                                f"go_pkg_fn:{recv_base}",
                                False,
                            )
            return None, ResolutionTier.UNRESOLVED, f"missing_namespace_member:{recv_base}", False

        # 1e. Same-file class static call: Box.create(...)
        for cand in table.by_file_short.get((file_path, recv), ()):
            if cand.subtype == "class":
                target, tier = lookup_class_method(table, supers_map, cand, call.raw_name)
                if target is not None and _arity_compatible(call.arity, target.signature):
                    return target, tier, f"same_file_class:{recv}", False

        if call.reliability == "tags_ast" and recv == recv_base:
            src_dir = posixpath.dirname(file_path)
            src_ext = posixpath.splitext(file_path)[1].lower()
            same_pkg_hits: list[GraphNode] = []
            unique_lang_hits: list[GraphNode] = []
            for cls_cand in table.by_short_name.get(recv, ()):
                if (
                    cls_cand.subtype not in ("class", "interface", "struct")
                    or not cls_cand.file_path
                ):
                    continue
                if posixpath.splitext(cls_cand.file_path)[1].lower() != src_ext:
                    continue
                target, _t = lookup_class_method(table, supers_map, cls_cand, call.raw_name)
                if target is None:
                    continue
                unique_lang_hits.append(target)
                if posixpath.dirname(cls_cand.file_path) == src_dir:
                    same_pkg_hits.append(target)
            if len(same_pkg_hits) == 1:
                return same_pkg_hits[0], ResolutionTier.LEXICAL_SCOPE, f"same_pkg:{recv}", False
            if len(unique_lang_hits) == 1 and call.raw_name not in _COMMON_SHORT_NAMES:
                return (
                    unique_lang_hits[0],
                    ResolutionTier.LEXICAL_SCOPE,
                    f"unique_lang_class:{recv}",
                    False,
                )

        # Builtins / globals never matched against local repo methods
        builtins = (
            "console",
            "Math",
            "JSON",
            "Object",
            "Array",
            "Promise",
            "window",
            "document",
            "os",
            "sys",
            "json",
            "re",
        )
        if recv_base in builtins:
            return None, ResolutionTier.EXTERNAL, f"builtin_receiver:{recv_base}", False

        # Never resolve an unknown receiver merely because one class/file defines `method`
        return None, ResolutionTier.UNRESOLVED, "unknown_receiver", False

    # 2. Unqualified call: fn(...)
    name = call.raw_name

    # 2a-2c. Walk lexical scope chain innermost -> outermost respecting JS/TS & Python shadowing.
    # Destructured bindings, local variables, and parameters shadow nested/outer/module symbols.
    # Object-literal property keys (`{ onSuccess: () => ... }`) are NOT lexical bindings.
    for frame in scope_chain:
        if name in frame.destructuring_bindings:
            src_expr, _orig_prop = frame.destructuring_bindings[name]
            src_fn = src_expr.split("(")[0].strip()
            if src_fn in file_imps:
                tfile, _orig, is_ext = file_imps[src_fn]
                if is_ext or tfile is None:
                    return None, ResolutionTier.EXTERNAL, f"destructured_external:{src_fn}", False
            return None, ResolutionTier.UNRESOLVED, f"destructured_binding:{src_expr}", False

        if name in frame.var_bindings:
            b = frame.var_bindings[name]
            if b.startswith(("require:", "import:")):
                parts = b.split(":", 2)
                spec = parts[1]
                tfile = imp_res.specifier_map.get(file_path, {}).get(spec)
                if tfile is None:
                    return None, ResolutionTier.EXTERNAL, f"bound_external:{spec}", False
                exp_n = parts[2] if len(parts) > 2 else "default"
                target = resolve_exported_symbol(table, imp_res.specifier_map, tfile, exp_n)
                if target is not None:
                    return target, ResolutionTier.IMPORT_BINDING, "bound_require", False
            if b.startswith("alias:"):
                alias_target = b.split(":", 1)[1]
                for cand in table.by_file_short.get((file_path, alias_target), ()):
                    if cand.subtype not in ("method", "constructor"):
                        return cand, ResolutionTier.LEXICAL_SCOPE, "local_alias", False
            if b == "local_var":
                return None, ResolutionTier.UNRESOLVED, "local_callable_binding", False

        if name in frame.param_names:
            return None, ResolutionTier.UNRESOLVED, "callable_parameter", False

        nested_q = f"{frame.qualname}.{name}"
        nested_node = table.by_file_qualname.get((file_path, nested_q))
        if nested_node is not None:
            nested_esym = table.extracted_sym_map.get(nested_node.symbol_key)
            if nested_esym is None or not nested_esym.is_object_property:
                return nested_node, ResolutionTier.LEXICAL_SCOPE, "nested_lexical", False

        if (
            frame.short_name == name
            and not frame.is_object_property
            and frame.subtype not in ("class", "interface")
        ):
            self_node = table.by_file_qualname.get((file_path, frame.qualname))
            if self_node is not None:
                return self_node, ResolutionTier.LEXICAL_SCOPE, "self_recursion", False

    # 2d. Explicit file-level import binding (supports barrel chains >= 3 hops, Case 8!)
    if name in file_imps:
        tfile, orig, is_ext = file_imps[name]
        if is_ext:
            return None, ResolutionTier.EXTERNAL, f"imported_external:{name}", False
        if tfile is None:
            return None, ResolutionTier.UNRESOLVED, f"missing_import_target:{name}", False
        target = resolve_exported_symbol(table, imp_res.specifier_map, tfile, orig)
        if target is not None:
            return target, ResolutionTier.IMPORT_BINDING, "import_binding", False
        # Fallback if imported symbol is named directly in target file
        for cand in table.by_file_short.get((tfile, orig), ()):
            if "." not in cand.qualname:
                return cand, ResolutionTier.IMPORT_BINDING, "import_direct_decl", False
        if call.reliability == "tags_ast":
            method_cands = [
                cand
                for cand in table.by_file_short.get((tfile, orig), ())
                if cand.subtype in ("method", "function")
                and _arity_compatible(call.arity, cand.signature)
            ]
            if len(method_cands) == 1:
                return method_cands[0], ResolutionTier.IMPORT_BINDING, "import_static_member", False
        return None, ResolutionTier.UNRESOLVED, "import_target_missing", False

    # 2e. Check top-level/module-level functions or classes in same file (exclude methods/props)
    same_file_free = [
        n
        for n in table.by_file_short.get((file_path, name), ())
        if n.subtype not in ("method", "constructor")
        and "." not in n.qualname
        and not (
            (es := table.extracted_sym_map.get(n.symbol_key)) is not None and es.is_object_property
        )
    ]
    if len(same_file_free) == 1:
        cand = same_file_free[0]
        if call.is_constructor and cand.subtype == "class":
            methods = table.class_methods.get(cand.symbol_key, {})
            ctor = methods.get("constructor") or methods.get("__init__")
            return (ctor or cand), ResolutionTier.EXACT_BINDING, "same_file_constructor", False
        return cand, ResolutionTier.LEXICAL_SCOPE, "same_file_lexical", False
    if len(same_file_free) > 1:
        return None, ResolutionTier.AMBIGUOUS, "multiple_same_file_decls", False

    if call.reliability == "tags_ast":
        spec_targets = {
            tf for tf in imp_res.specifier_map.get(file_path, {}).values() if tf is not None
        }
        imp_hits = [
            cand
            for tf in sorted(spec_targets)
            for cand in table.by_file_short.get((tf, name), ())
            if cand.subtype not in ("class", "interface", "struct") and "." not in cand.qualname
        ]
        if len(imp_hits) == 1:
            return imp_hits[0], ResolutionTier.IMPORT_BINDING, "imported_file_fn", False
        hdr_targets = [
            tf
            for tf in sorted(spec_targets)
            if posixpath.splitext(tf)[1].lower() in (".h", ".hpp", ".hh", ".hxx")
        ]
        if hdr_targets:
            hdr_stems = {posixpath.splitext(posixpath.basename(tf))[0] for tf in hdr_targets}
            hdr_set = set(hdr_targets)
            pool_c = (
                global_short_lookup(name)
                if global_short_lookup is not None
                else table.by_short_name.get(name, ())
            )
            companion_hits = [
                cand
                for cand in pool_c
                if cand.file_path
                and cand.subtype not in ("class", "interface", "struct")
                and "." not in cand.qualname
                and posixpath.splitext(cand.file_path)[1].lower()
                in (".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".hh", ".hxx")
                and (
                    posixpath.splitext(posixpath.basename(cand.file_path))[0] in hdr_stems
                    or bool(
                        hdr_set.intersection(
                            tf
                            for tf in imp_res.specifier_map.get(cand.file_path, {}).values()
                            if tf is not None
                        )
                    )
                )
            ]
            if len(companion_hits) == 1:
                return (
                    companion_hits[0],
                    ResolutionTier.IMPORT_BINDING,
                    "c_cpp_header_impl",
                    False,
                )

    # 2e. Conservative unique-global plain call (NEVER trusted by default; preserved as SPECULATIVE)
    if name not in _COMMON_SHORT_NAMES and not re.match(r"^[a-z]$", name):
        pool = (
            global_short_lookup(name)
            if global_short_lookup is not None
            else table.by_short_name.get(name, ())
        )
        if call.reliability == "tags_ast":
            global_free = [
                n
                for n in pool
                if n.subtype not in ("method", "constructor")
                and "." not in n.qualname
                and _arity_compatible(call.arity, n.signature)
            ]
        else:
            global_free = []
            for n in pool:
                if (
                    n.subtype not in ("method", "constructor")
                    and "." not in n.qualname
                    and _arity_compatible(call.arity, n.signature)
                ):
                    global_free.append(n)
                    if len(global_free) >= 2:
                        break
        if call.reliability == "tags_ast" and len(global_free) > 1:
            src_ext = posixpath.splitext(file_path)[1].lower()
            same_lang_free = [
                n
                for n in global_free
                if n.file_path and posixpath.splitext(n.file_path)[1].lower() == src_ext
            ]
            if len(same_lang_free) == 1:
                return same_lang_free[0], ResolutionTier.LEXICAL_SCOPE, "same_lang_unique", False
        if len(global_free) == 1:
            if call.reliability == "tags_ast":
                return global_free[0], ResolutionTier.LEXICAL_SCOPE, "unique_tags_free", False
            return global_free[0], ResolutionTier.SPECULATIVE, "unique_global_plain", True
        if len(global_free) > 1:
            return None, ResolutionTier.AMBIGUOUS, "ambiguous_global_plain", True

    return None, ResolutionTier.UNRESOLVED, "unresolved_plain_call", True


def iter_resolved_call_batches(
    table: SymbolTable,
    imp_res: ImportResolutionResult,
    supers_map: dict[str, list[GraphNode]],
    file_hashes: dict[str, str],
    generation: int,
    *,
    target_files: set[str] | None = None,
    global_short_lookup: Callable[[str], list[GraphNode]] | None = None,
    batch_size: int = 500,
    include_unresolved: bool = True,
    release_calls: bool = False,
    calls_loader: Callable[[list[str]], dict[str, list[ExtractedCall]]] | None = None,
) -> Iterator[CallResolutionResult]:
    """Stream resolved call batches over bounded file slices to bound peak memory."""
    active_paths = sorted(
        p for p in table.extractions if target_files is None or p in target_files
    )
    step = max(1, batch_size)
    for start in range(0, len(active_paths), step):
        batch = CallResolutionResult()
        slice_paths = active_paths[start : start + step]
        loaded_calls_map = calls_loader(slice_paths) if calls_loader is not None else None
        for rel_path in slice_paths:
            ext = table.extractions[rel_path]
            calls_seq = (
                loaded_calls_map.get(rel_path, ())
                if loaded_calls_map is not None
                else ext.calls
            )
            if not calls_seq:
                continue
            fhash = file_hashes.get(rel_path, "")
            fkey = file_node_key(rel_path)
            owner_fallback = table.nodes[fkey]
            seen_edges: dict[str, GraphEdge] = {}
            scope_cache: dict[str, list[ExtractedSymbol]] = {}

            for call in calls_seq:
                owner_node = (
                    owner_fallback
                    if call.owner_qualname == "<module>"
                    else table.by_file_qualname.get((rel_path, call.owner_qualname), owner_fallback)
                )
                target_node, tier, prov, used_bare_fallback = _resolve_single_call(
                    call,
                    rel_path,
                    owner_node,
                    table,
                    imp_res,
                    supers_map,
                    global_short_lookup=global_short_lookup,
                    scope_cache=scope_cache,
                )
                if used_bare_fallback:
                    batch.bare_fallback_calls.append((rel_path, call.raw_name))
                conf = TIER_HEURISTIC_CONFIDENCE[tier]
                if call.reliability == "exact":
                    trusted = tier in TRUSTED_TIERS
                elif call.reliability == "tags_ast":
                    trusted = tier in TRUSTED_TIERS
                    conf = min(conf, 0.65)
                    prov = f"tags:{prov}"
                else:
                    conf = min(conf, 0.35)
                    trusted = False

                if target_node is not None:
                    fam = (
                        RelationFamily.TESTS
                        if owner_node.metadata.get("is_test")
                        and not target_node.metadata.get("is_test")
                        and trusted
                        else RelationFamily.CALLS
                    )
                    ekey = f"{fam.name.lower()}:{owner_node.symbol_key}->{target_node.symbol_key}"
                    if trusted:
                        prev_edge = seen_edges.get(ekey)
                        if prev_edge is None:
                            edge = GraphEdge(
                                edge_key=ekey,
                                src_key=owner_node.symbol_key,
                                dst_key=target_node.symbol_key,
                                family=fam,
                                subtype="constructor" if call.is_constructor else "call",
                                confidence=conf,
                                provenance=prov,
                                resolution_tier=tier,
                                trusted=True,
                                source_file=rel_path,
                                byte_start=call.byte_start,
                                byte_end=call.byte_end,
                                line_start=call.line_start,
                                line_end=call.line_end,
                                source_sha256=fhash,
                                generation=generation,
                                metadata={"support_count": 1},
                            )
                            seen_edges[ekey] = edge
                            batch.edges.append(edge)
                        else:
                            prev_edge.metadata["support_count"] = (
                                int(prev_edge.metadata.get("support_count", 1)) + 1
                            )
                    batch.refs.append(
                        ReferenceSite(
                            ref_key=f"ref_call:{rel_path}:{call.byte_start}",
                            owner_key=owner_node.symbol_key,
                            source_file=rel_path,
                            raw_name=call.raw_expr,
                            kind="call",
                            byte_start=call.byte_start,
                            byte_end=call.byte_end,
                            line_start=call.line_start,
                            line_end=call.line_end,
                            receiver_expr=call.receiver_expr,
                            arity=call.arity,
                            resolution_status=tier,
                            provenance=prov,
                            target_key=target_node.symbol_key,
                            confidence=conf,
                            evidence={
                                "target_file": target_node.file_path,
                                "target_line": target_node.line_start,
                            },
                        )
                    )
                else:
                    if not include_unresolved and tier in (
                        ResolutionTier.UNRESOLVED,
                        ResolutionTier.EXTERNAL,
                    ):
                        continue
                    ukey = unresolved_node_key(rel_path, "call", call.raw_expr, call.byte_start)
                    if include_unresolved and tier in (
                        ResolutionTier.UNRESOLVED,
                        ResolutionTier.AMBIGUOUS,
                    ):
                        batch.unresolved_nodes[ukey] = GraphNode(
                            symbol_key=ukey,
                            kind=NodeKind.UNRESOLVED,
                            subtype="call",
                            qualname=call.raw_expr,
                            short_name=call.raw_name,
                            file_path=rel_path,
                            byte_start=call.byte_start,
                            byte_end=call.byte_end,
                            line_start=call.line_start,
                            line_end=call.line_end,
                            metadata={"reason": prov, "receiver": call.receiver_expr},
                        )
                    batch.refs.append(
                        ReferenceSite(
                            ref_key=f"ref_call:{rel_path}:{call.byte_start}",
                            owner_key=owner_node.symbol_key,
                            source_file=rel_path,
                            raw_name=call.raw_expr,
                            kind="call",
                            byte_start=call.byte_start,
                            byte_end=call.byte_end,
                            line_start=call.line_start,
                            line_end=call.line_end,
                            receiver_expr=call.receiver_expr,
                            arity=call.arity,
                            resolution_status=tier,
                            provenance=prov,
                            target_key=(
                                None
                                if not include_unresolved or tier == ResolutionTier.EXTERNAL
                                else ukey
                            ),
                            confidence=conf,
                            evidence={"receiver": call.receiver_expr},
                        )
                    )
            if release_calls:
                ext.calls.clear()
        yield batch


def resolve_all_calls(
    table: SymbolTable,
    imp_res: ImportResolutionResult,
    supers_map: dict[str, list[GraphNode]],
    file_hashes: dict[str, str],
    generation: int,
    *,
    target_files: set[str] | None = None,
    global_short_lookup: Callable[[str], list[GraphNode]] | None = None,
) -> CallResolutionResult:
    """Resolve all extracted call sites into CALLS/TESTS edges and ReferenceSites."""
    result = CallResolutionResult()
    for batch in iter_resolved_call_batches(
        table,
        imp_res,
        supers_map,
        file_hashes,
        generation,
        target_files=target_files,
        global_short_lookup=global_short_lookup,
        batch_size=500,
    ):
        result.edges.extend(batch.edges)
        result.refs.extend(batch.refs)
        result.unresolved_nodes.update(batch.unresolved_nodes)
        result.bare_fallback_calls.extend(batch.bare_fallback_calls)
    return result
