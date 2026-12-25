"""Tree-sitter CST structural extractor shared by JS, JSX, TS, and TSX."""

from __future__ import annotations

import re

import tree_sitter

from ontograph.extractors.base import (
    ExtractedCall,
    ExtractedDataFact,
    ExtractedExport,
    ExtractedHttpFact,
    ExtractedImport,
    ExtractedSymbol,
    ExtractedUiFact,
    ExtractionResult,
    bounded_node_text,
    node_lines,
    node_text,
    unquote_string,
)
from ontograph.extractors.web import extract_http_fact_from_call, nextjs_route_from_path
from ontograph.index.inventory import ParseStatus

_JS_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
_SQL_KW_RE = re.compile(
    r"\b(?:FROM|JOIN|INTO|UPDATE|CREATE\s+TABLE)\s+([`\"]?[A-Za-z_][A-Za-z0-9_]*[`\"]?)",
    re.IGNORECASE,
)


def _strip_optional_chain(raw: str) -> str:
    return raw.replace("?.", ".")


def _count_args(args_node: tree_sitter.Node | None) -> int:
    if args_node is None:
        return 0
    return sum(1 for c in args_node.named_children if c.type != "comment")


def _arg_texts(src: bytes, args_node: tree_sitter.Node | None) -> list[str]:
    if args_node is None:
        return []
    return [
        bounded_node_text(src, c, 4096) for c in args_node.named_children if c.type != "comment"
    ]


def _extract_type_name(src: bytes, type_node: tree_sitter.Node | None) -> str | None:
    if type_node is None:
        return None
    raw = node_text(src, type_node).lstrip(":").strip()
    # Simplify e.g. Box | null or Promise<Box> -> Box when clear
    m = re.match(r"^([A-Za-z_$][A-Za-z0-9_$.]*)", raw)
    return m.group(1) if m else None


def _is_hook_name(name: str) -> bool:
    return len(name) >= 4 and name.startswith("use") and name[3].isupper()


def _is_test_symbol(name: str, rel_path: str) -> bool:
    low = rel_path.lower()
    if any(part in low for part in ("/test", "/tests", "__tests__", ".test.", ".spec.")):
        return True
    return name.startswith("test_")


def _parse_destructuring_pattern(
    src: bytes,
    pat: tree_sitter.Node,
    source_desc: str,
    out_destr: dict[str, tuple[str, str | None]],
) -> None:
    if pat.type == "object_pattern":
        for child in pat.named_children:
            if child.type == "shorthand_property_identifier_pattern":
                local = node_text(src, child)
                out_destr[local] = (source_desc, local)
            elif child.type == "pair_pattern":
                key_n = child.child_by_field_name("key")
                val_n = child.child_by_field_name("value")
                if key_n and val_n and val_n.type == "identifier":
                    out_destr[node_text(src, val_n)] = (source_desc, node_text(src, key_n))
    elif pat.type == "array_pattern":
        for child in pat.named_children:
            if child.type == "identifier":
                out_destr[node_text(src, child)] = (source_desc, None)


def _collect_js_param_names(
    src: bytes,
    pat: tree_sitter.Node | None,
    out: list[str],
) -> None:
    if pat is None:
        return
    t = pat.type
    if t == "identifier":
        out.append(node_text(src, pat))
    elif t in ("required_parameter", "optional_parameter"):
        _collect_js_param_names(src, pat.child_by_field_name("pattern"), out)
    elif t in ("assignment_pattern", "object_assignment_pattern"):
        _collect_js_param_names(src, pat.child_by_field_name("left"), out)
    elif t == "shorthand_property_identifier_pattern":
        out.append(node_text(src, pat))
    elif t == "pair_pattern":
        _collect_js_param_names(src, pat.child_by_field_name("value"), out)
    elif t in ("rest_pattern", "object_pattern", "array_pattern"):
        for ch in pat.named_children:
            _collect_js_param_names(src, ch, out)


def _walk_errors(node: tree_sitter.Node, out: list[tuple[int, int]]) -> None:
    if node.type == "ERROR" or node.is_missing:
        out.append((node.start_byte, node.end_byte))
        return
    if node.has_error:
        for c in node.children:
            _walk_errors(c, out)


def extract_js_ts_tree(
    source_bytes: bytes,
    language_id: str,
    rel_path: str,
    ts_lang: tree_sitter.Language,
) -> ExtractionResult:
    """Extract symbols, imports, exports, calls, UI, HTTP, and data facts from JS/TS/JSX/TSX."""
    parser = tree_sitter.Parser(ts_lang)
    tree = parser.parse(source_bytes)
    root = tree.root_node

    error_spans: list[tuple[int, int]] = []
    if root.has_error:
        _walk_errors(root, error_spans)

    res = ExtractionResult(
        path=rel_path,
        language=language_id,
        parse_status=ParseStatus.PARSED,
        has_syntax_errors=False,
        error_spans=error_spans,
    )

    identifiers: list[str] = []
    literals: list[str] = []
    string_constants: dict[str, str] = {}
    module_param_types: dict[str, str] = {}
    module_var_types: dict[str, str] = {}
    module_destr: dict[str, tuple[str, str | None]] = {}
    module_bindings: dict[str, str] = {}
    module_http_clients: dict[str, str] = {}
    module_express_vars: dict[str, str] = {}

    # Track per-scope state so shadowing & local bindings stay isolated
    scope_stack: list[dict[str, object]] = [
        {
            "qualname": "<module>",
            "param_types": module_param_types,
            "var_types": module_var_types,
            "destr": module_destr,
            "bindings": module_bindings,
            "http_clients": module_http_clients,
            "express_vars": module_express_vars,
            "has_jsx": False,
        }
    ]
    used_qualnames: dict[str, int] = {}

    def current_scope() -> dict[str, object]:
        return scope_stack[-1]

    def lookup_scoped(var_name: str, field_name: str) -> tuple[str, str] | None:
        base_var = var_name.split(".", 1)[0]
        for frame in reversed(scope_stack):
            mapping = frame[field_name]
            assert isinstance(mapping, dict)
            if base_var in mapping:
                return (str(frame["qualname"]), str(mapping[base_var]))
        return None

    def unique_qualname(raw_q: str) -> str:
        cnt = used_qualnames.get(raw_q, 0) + 1
        used_qualnames[raw_q] = cnt
        return raw_q if cnt == 1 else f"{raw_q}#{cnt}"

    def qualify(short_name: str) -> str:
        parent = str(current_scope()["qualname"])
        raw_q = short_name if parent == "<module>" else f"{parent}.{short_name}"
        return unique_qualname(raw_q)

    def extract_params(
        params_node: tree_sitter.Node | None,
        single_param: tree_sitter.Node | None = None,
    ) -> tuple[str, dict[str, str], tuple[str, ...]]:
        if params_node is None:
            if single_param is not None and single_param.type == "identifier":
                pname = node_text(source_bytes, single_param)
                return f"({pname})", {}, (pname,)
            return "()", {}, ()
        sig = node_text(source_bytes, params_node)
        ptypes: dict[str, str] = {}
        pnames: list[str] = []
        for child in params_node.named_children:
            if child.type in ("required_parameter", "optional_parameter"):
                pat = child.child_by_field_name("pattern")
                tnode = child.child_by_field_name("type")
                if pat and pat.type == "identifier" and tnode:
                    tname = _extract_type_name(source_bytes, tnode)
                    if tname:
                        ptypes[node_text(source_bytes, pat)] = tname
            _collect_js_param_names(source_bytes, child, pnames)
        return sig, ptypes, tuple(dict.fromkeys(pnames))

    def add_data_fact_from_call(
        owner_q: str,
        callee: str,
        args_node: tree_sitter.Node | None,
        node: tree_sitter.Node,
    ) -> None:
        ls, le = node_lines(node)
        # Prisma: prisma.order.create(...) / prisma.user.findUnique(...)
        parts = _strip_optional_chain(callee).split(".")
        if len(parts) >= 3 and parts[0].lower() == "prisma":
            model = parts[1].lower()
            op = parts[2].lower()
            is_write = any(k in op for k in ("create", "update", "delete", "upsert"))
            mode = "write" if is_write else "read"
            res.data_facts.append(
                ExtractedDataFact(
                    owner_qualname=owner_q,
                    domain="prisma",
                    entity_key=f"model:{model}",
                    access_mode=mode,
                    byte_start=node.start_byte,
                    byte_end=node.end_byte,
                    line_start=ls,
                    line_end=le,
                )
            )
            return
        # Mongoose / ORM Model.find/create/save/updateOne
        if len(parts) == 2 and parts[1] in (
            "find",
            "findOne",
            "findById",
            "create",
            "updateOne",
            "deleteOne",
            "insertMany",
        ):
            model = parts[0].lower()
            if model not in ("object", "array", "promise", "json", "math", "console"):
                is_write = parts[1] in ("create", "updateOne", "deleteOne", "insertMany")
                mode = "write" if is_write else "read"
                res.data_facts.append(
                    ExtractedDataFact(
                        owner_qualname=owner_q,
                        domain="mongoose",
                        entity_key=f"model:{model}",
                        access_mode=mode,
                        byte_start=node.start_byte,
                        byte_end=node.end_byte,
                        line_start=ls,
                        line_end=le,
                    )
                )
        # Raw SQL strings inside db.query("SELECT * FROM orders")
        if args_node is not None:
            for arg_n in args_node.named_children:
                if arg_n.type not in ("string", "template_string"):
                    continue
                unq = unquote_string(bounded_node_text(source_bytes, arg_n, 4096))
                for m in _SQL_KW_RE.finditer(unq):
                    tbl = m.group(1).strip('`"').lower()
                    res.data_facts.append(
                        ExtractedDataFact(
                            owner_qualname=owner_q,
                            domain="sql",
                            entity_key=f"table:{tbl}",
                            access_mode="read",
                            byte_start=node.start_byte,
                            byte_end=node.end_byte,
                            line_start=ls,
                            line_end=le,
                        )
                    )

    def handle_import_statement(node: tree_sitter.Node) -> None:
        src_node = node.child_by_field_name("source")
        if src_node is None:
            return
        spec = unquote_string(node_text(source_bytes, src_node))
        ls, le = node_lines(node)
        names: list[tuple[str, str]] = []
        clause = next((c for c in node.named_children if c.type == "import_clause"), None)
        if clause is None:
            names.append(("__side_effect__", "__side_effect__"))
        else:
            for ch in clause.named_children:
                if ch.type == "identifier":
                    local = node_text(source_bytes, ch)
                    names.append(("default", local))
                    module_bindings[local] = f"import:{spec}:default"
                elif ch.type == "namespace_import":
                    ident = next((x for x in ch.named_children if x.type == "identifier"), None)
                    if ident:
                        local = node_text(source_bytes, ident)
                        names.append(("*", local))
                        module_bindings[local] = f"import:{spec}:*"
                elif ch.type == "named_imports":
                    for spec_node in ch.named_children:
                        if spec_node.type == "import_specifier":
                            n_node = spec_node.child_by_field_name("name")
                            a_node = spec_node.child_by_field_name("alias")
                            orig = (
                                node_text(source_bytes, n_node)
                                if n_node
                                else node_text(source_bytes, spec_node)
                            )
                            local = node_text(source_bytes, a_node) if a_node else orig
                            names.append((orig, local))
                            module_bindings[local] = f"import:{spec}:{orig}"
        literals.append(spec)
        res.imports.append(
            ExtractedImport(
                scope_qualname=str(current_scope()["qualname"]),
                module_specifier=spec,
                imported_names=tuple(names),
                byte_start=node.start_byte,
                byte_end=node.end_byte,
                line_start=ls,
                line_end=le,
            )
        )

    def handle_export_statement(node: tree_sitter.Node, exported: bool = True) -> None:
        ls, le = node_lines(node)
        src_node = node.child_by_field_name("source")
        src_spec = unquote_string(node_text(source_bytes, src_node)) if src_node else None
        is_default = any(c.type == "default" for c in node.children)

        if src_spec is not None:
            # Re-export: export * from './x' OR export { a as b } from './x'
            has_star = any(c.type == "*" for c in node.children)
            if has_star:
                res.imports.append(
                    ExtractedImport(
                        scope_qualname="<module>",
                        module_specifier=src_spec,
                        imported_names=(("*", "*"),),
                        byte_start=node.start_byte,
                        byte_end=node.end_byte,
                        line_start=ls,
                        line_end=le,
                        is_reexport=True,
                    )
                )
                res.exports.append(
                    ExtractedExport(
                        exported_name="*",
                        local_name="*",
                        byte_start=node.start_byte,
                        byte_end=node.end_byte,
                        line_start=ls,
                        line_end=le,
                        source_specifier=src_spec,
                        is_star=True,
                    )
                )
                return

        decl = node.child_by_field_name("declaration")
        if decl is not None:
            visit(decl, is_exported=exported, export_default=is_default)
            return

        clause = next((c for c in node.named_children if c.type == "export_clause"), None)
        if clause is not None:
            reexport_names: list[tuple[str, str]] = []
            for spec_node in clause.named_children:
                if spec_node.type == "export_specifier":
                    n_node = spec_node.child_by_field_name("name")
                    a_node = spec_node.child_by_field_name("alias")
                    orig = (
                        node_text(source_bytes, n_node)
                        if n_node
                        else node_text(source_bytes, spec_node)
                    )
                    exp_name = node_text(source_bytes, a_node) if a_node else orig
                    reexport_names.append((orig, exp_name))
                    res.exports.append(
                        ExtractedExport(
                            exported_name=exp_name,
                            local_name=orig,
                            byte_start=spec_node.start_byte,
                            byte_end=spec_node.end_byte,
                            line_start=ls,
                            line_end=le,
                            source_specifier=src_spec,
                        )
                    )
            if src_spec is not None and reexport_names:
                res.imports.append(
                    ExtractedImport(
                        scope_qualname="<module>",
                        module_specifier=src_spec,
                        imported_names=tuple(reexport_names),
                        byte_start=node.start_byte,
                        byte_end=node.end_byte,
                        line_start=ls,
                        line_end=le,
                        is_reexport=True,
                    )
                )
            return

        val = node.child_by_field_name("value")
        if val is not None:
            if val.type == "identifier":
                local = node_text(source_bytes, val)
                res.exports.append(
                    ExtractedExport(
                        exported_name="default" if is_default else local,
                        local_name=local,
                        byte_start=node.start_byte,
                        byte_end=node.end_byte,
                        line_start=ls,
                        line_end=le,
                        is_default=is_default,
                    )
                )
            else:
                visit(val, is_exported=exported, export_default=is_default)

    def handle_function_like(
        node: tree_sitter.Node,
        *,
        override_name: str | None = None,
        member: str | None = None,
        assignment: tree_sitter.Node | None = None,
        is_exported: bool = False,
        export_default: bool = False,
        is_static: bool = False,
        is_object_property: bool = False,
    ) -> str:
        name_node = node.child_by_field_name("name")
        short_name = override_name or (node_text(source_bytes, name_node) if name_node else None)
        if not short_name:
            short_name = f"<anon@{node.start_byte}>"

        identifiers.append(short_name)
        qualname = qualify(member or short_name)
        params_node = node.child_by_field_name("parameters")
        single_param = node.child_by_field_name("parameter") if params_node is None else None
        sig, ptypes, pnames = extract_params(params_node, single_param=single_param)
        ls, le = node_lines(assignment or node)
        is_async = any(c.type == "async" for c in node.children)

        subtype = "function"
        if node.type == "method_definition":
            subtype = "constructor" if short_name == "constructor" else "method"
        elif _is_hook_name(short_name):
            subtype = "hook"
        elif _is_test_symbol(short_name, rel_path):
            subtype = "test"
        elif language_id in ("jsx", "tsx") and short_name[0].isupper():
            subtype = "component"

        if is_exported:
            res.exports.append(
                ExtractedExport(
                    exported_name="default" if export_default else short_name,
                    local_name=qualname,
                    byte_start=node.start_byte,
                    byte_end=node.end_byte,
                    line_start=ls,
                    line_end=le,
                    is_default=export_default,
                )
            )
        # Next.js App Router HTTP verb export (GET, POST, ...)
        if is_exported and short_name in _JS_HTTP_METHODS:
            next_route = nextjs_route_from_path(rel_path)
            if next_route is not None:
                res.http_facts.append(
                    ExtractedHttpFact(
                        owner_qualname=qualname,
                        fact_kind="next_route",
                        method=short_name,
                        raw_path=next_route,
                        handler_expr=qualname,
                        framework="nextjs",
                        byte_start=node.start_byte,
                        byte_end=node.end_byte,
                        line_start=ls,
                        line_end=le,
                    )
                )

        parent_q = str(current_scope()["qualname"])
        frame_var_types: dict[str, str] = {}
        frame_destr: dict[str, tuple[str, str | None]] = {}
        frame_bindings: dict[str, str] = {}
        frame_http_clients: dict[str, str] = {}
        frame_express_vars: dict[str, str] = {}
        scope_stack.append(
            {
                "qualname": qualname,
                "param_types": ptypes,
                "var_types": frame_var_types,
                "destr": frame_destr,
                "bindings": frame_bindings,
                "http_clients": frame_http_clients,
                "express_vars": frame_express_vars,
                "has_jsx": False,
            }
        )
        body = node.child_by_field_name("body")
        if body is not None:
            visit(body)
        else:
            for c in node.named_children:
                if c is not name_node and c is not params_node:
                    visit(c)
        finished = scope_stack.pop()
        if bool(finished["has_jsx"]) and subtype == "function" and short_name[0].isupper():
            subtype = "component"

        res.symbols.append(
            ExtractedSymbol(
                qualname=qualname,
                short_name=short_name,
                subtype=subtype,
                byte_start=(assignment or node).start_byte,
                byte_end=node.end_byte,
                line_start=ls,
                line_end=le,
                parent_qualname=parent_q,
                signature=sig,
                is_exported=is_exported,
                is_static=is_static,
                is_async=is_async,
                is_test=(subtype == "test"),
                param_types=ptypes,
                local_var_types=frame_var_types,
                destructuring_bindings=frame_destr,
                var_bindings=frame_bindings,
                param_names=pnames,
                is_object_property=is_object_property,
                reliability="error_node" if node.has_error else "exact",
            )
        )
        return qualname

    def handle_class_like(
        node: tree_sitter.Node,
        *,
        is_exported: bool = False,
        export_default: bool = False,
    ) -> None:
        name_node = node.child_by_field_name("name")
        short_name = (
            node_text(source_bytes, name_node) if name_node else f"<class@{node.start_byte}>"
        )
        identifiers.append(short_name)
        qualname = qualify(short_name)
        ls, le = node_lines(node)
        subtype = "interface" if node.type == "interface_declaration" else "class"

        supers: list[str] = []
        heritage_types = (
            "class_heritage",
            "extends_type_clause",
            "extends_clause",
            "implements_clause",
        )
        for child in node.named_children:
            if child.type in heritage_types:
                for sub in child.named_children:
                    if sub.type in ("extends_clause", "implements_clause"):
                        for t in sub.named_children:
                            if t.type in ("identifier", "type_identifier", "member_expression"):
                                supers.append(node_text(source_bytes, t))
                    elif sub.type in ("identifier", "type_identifier", "member_expression"):
                        supers.append(node_text(source_bytes, sub))

        if is_exported:
            res.exports.append(
                ExtractedExport(
                    exported_name="default" if export_default else short_name,
                    local_name=qualname,
                    byte_start=node.start_byte,
                    byte_end=node.end_byte,
                    line_start=ls,
                    line_end=le,
                    is_default=export_default,
                )
            )

        parent_q = str(current_scope()["qualname"])
        frame_var_types: dict[str, str] = {}
        frame_destr: dict[str, tuple[str, str | None]] = {}
        frame_bindings: dict[str, str] = {}
        frame_http_clients: dict[str, str] = {}
        frame_express_vars: dict[str, str] = {}
        scope_stack.append(
            {
                "qualname": qualname,
                "param_types": {},
                "var_types": frame_var_types,
                "destr": frame_destr,
                "bindings": frame_bindings,
                "http_clients": frame_http_clients,
                "express_vars": frame_express_vars,
                "has_jsx": False,
            }
        )
        body = node.child_by_field_name("body")
        if body is not None:
            for member in body.named_children:
                if member.type == "method_definition":
                    is_static = any(c.type == "static" for c in member.children)
                    handle_function_like(member, is_static=is_static)
                else:
                    visit(member)
        scope_stack.pop()

        res.symbols.append(
            ExtractedSymbol(
                qualname=qualname,
                short_name=short_name,
                subtype=subtype,
                byte_start=node.start_byte,
                byte_end=node.end_byte,
                line_start=ls,
                line_end=le,
                parent_qualname=parent_q,
                is_exported=is_exported,
                superclasses=tuple(supers),
                reliability="error_node" if node.has_error else "exact",
            )
        )

    def handle_variable_declarator(
        node: tree_sitter.Node,
        *,
        is_exported: bool = False,
    ) -> None:
        name_node = node.child_by_field_name("name")
        type_node = node.child_by_field_name("type")
        val_node = node.child_by_field_name("value")
        if name_node is None:
            return

        sc = current_scope()
        var_types = sc["var_types"]
        destr = sc["destr"]
        bindings = sc["bindings"]
        http_clients = sc["http_clients"]
        express_vars = sc["express_vars"]
        assert isinstance(var_types, dict)
        assert isinstance(destr, dict)
        assert isinstance(bindings, dict)
        assert isinstance(http_clients, dict)
        assert isinstance(express_vars, dict)

        def _record_initializer(vname: str, rhs: tree_sitter.Node) -> None:
            if rhs.type == "call_expression":
                rfn = rhs.child_by_field_name("function")
                rargs = rhs.child_by_field_name("arguments")
                if rfn is None:
                    return
                rfn_txt = _strip_optional_chain(node_text(source_bytes, rfn))
                rfn_l = rfn_txt.lower()
                if rfn_l.endswith(".create") and rfn_l.split(".", 1)[0] == "axios":
                    base_url = ""
                    if rargs is not None and rargs.named_child_count >= 1:
                        m_bu = re.search(
                            r"\bbaseURL\s*:\s*(['\"`])([^'\"`]*)\1",
                            node_text(source_bytes, rargs.named_children[0]),
                        )
                        if m_bu:
                            base_url = m_bu.group(2)
                    http_clients[vname] = base_url
                    if sc["qualname"] == "<module>":
                        res.http_client_bindings[vname] = base_url
                elif rfn_txt in ("express",):
                    express_vars[vname] = "express_app"
                    if sc["qualname"] == "<module>":
                        res.express_bindings[vname] = "express_app"
                elif rfn_txt in ("Router", "express.Router") or rfn_txt.endswith(".Router"):
                    express_vars[vname] = "express_router"
                    if sc["qualname"] == "<module>":
                        res.express_bindings[vname] = "express_router"
            elif rhs.type == "new_expression":
                ctor = rhs.child_by_field_name("constructor")
                if ctor is not None:
                    ct = node_text(source_bytes, ctor)
                    if ct in ("Router", "express.Router") or ct.endswith(".Router"):
                        express_vars[vname] = "express_router"
                        if sc["qualname"] == "<module>":
                            res.express_bindings[vname] = "express_router"

        ls, le = node_lines(node)

        # CommonJS require(...)
        if val_node is not None and val_node.type == "call_expression":
            fn = val_node.child_by_field_name("function")
            args = val_node.child_by_field_name("arguments")
            if (
                fn
                and node_text(source_bytes, fn) == "require"
                and args
                and args.named_child_count >= 1
            ):
                first_arg = args.named_children[0]
                if first_arg.type in ("string", "template_string"):
                    mod_spec = unquote_string(node_text(source_bytes, first_arg))
                    imported: list[tuple[str, str]] = []
                    if name_node.type == "identifier":
                        local = node_text(source_bytes, name_node)
                        imported.append(("default", local))
                        bindings[local] = f"require:{mod_spec}:default"
                    elif name_node.type in ("object_pattern", "array_pattern"):
                        local_destr: dict[str, tuple[str, str | None]] = {}
                        _parse_destructuring_pattern(source_bytes, name_node, mod_spec, local_destr)
                        for local, (src_m, orig) in local_destr.items():
                            imported.append((orig or "default", local))
                            bindings[local] = f"require:{src_m}:{orig or 'default'}"
                    res.imports.append(
                        ExtractedImport(
                            scope_qualname=str(sc["qualname"]),
                            module_specifier=mod_spec,
                            imported_names=tuple(imported) or (("*", "*"),),
                            byte_start=node.start_byte,
                            byte_end=node.end_byte,
                            line_start=ls,
                            line_end=le,
                            is_require=True,
                        )
                    )
                    return

        if name_node.type == "identifier":
            var_name = node_text(source_bytes, name_node)
            identifiers.append(var_name)
            if type_node is not None:
                tname = _extract_type_name(source_bytes, type_node)
                if tname:
                    var_types[var_name] = tname
            if val_node is not None:
                if val_node.type in ("arrow_function", "function_expression", "generator_function"):
                    handle_function_like(
                        val_node,
                        override_name=var_name,
                        is_exported=is_exported,
                    )
                    return
                _record_initializer(var_name, val_node)
                if val_node.type == "new_expression":
                    ctor = val_node.child_by_field_name("constructor")
                    if ctor is not None:
                        var_types[var_name] = node_text(source_bytes, ctor)
                elif val_node.type in ("string", "template_string") and "${" not in node_text(
                    source_bytes, val_node
                ):
                    string_constants[var_name] = unquote_string(node_text(source_bytes, val_node))
                elif val_node.type == "identifier":
                    bindings[var_name] = f"alias:{node_text(source_bytes, val_node)}"
                elif sc["qualname"] != "<module>" and var_name not in bindings:
                    bindings[var_name] = "local_var"
                visit(val_node)
        elif name_node.type in ("object_pattern", "array_pattern") and val_node is not None:
            src_expr = bounded_node_text(source_bytes, val_node, 160)
            _parse_destructuring_pattern(source_bytes, name_node, src_expr, destr)
            visit(val_node)

    def handle_call_or_new(node: tree_sitter.Node, *, is_new: bool) -> None:
        sc = current_scope()
        owner_q = str(sc["qualname"])
        fn_node = node.child_by_field_name("constructor" if is_new else "function")
        args_node = node.child_by_field_name("arguments")
        if fn_node is None:
            return

        callee_expr = _strip_optional_chain(bounded_node_text(source_bytes, fn_node, 240))
        ls, le = node_lines(node)
        arity = _count_args(args_node)
        args_list = _arg_texts(source_bytes, args_node)

        receiver_expr: str | None = None
        raw_name = callee_expr
        if fn_node.type in ("member_expression", "subscript_expression"):
            obj = fn_node.child_by_field_name("object")
            prop = fn_node.child_by_field_name("property")
            if obj is not None and prop is not None:
                receiver_expr = _strip_optional_chain(bounded_node_text(source_bytes, obj, 160))
                raw_name = bounded_node_text(source_bytes, prop, 160)
        elif "." in callee_expr:
            receiver_expr, raw_name = callee_expr.rsplit(".", 1)

        # Skip pure require('...') call from call-graph clutter (handled as import)
        if not is_new and callee_expr == "require":
            return

        res.calls.append(
            ExtractedCall(
                owner_qualname=owner_q,
                raw_name=raw_name,
                raw_expr=bounded_node_text(source_bytes, node, 240),
                byte_start=node.start_byte,
                byte_end=node.end_byte,
                line_start=ls,
                line_end=le,
                receiver_expr=receiver_expr,
                arity=arity,
                is_constructor=is_new,
                reliability="error_node" if node.has_error else "exact",
            )
        )

        if _is_hook_name(raw_name):
            res.ui_facts.append(
                ExtractedUiFact(
                    owner_qualname=owner_q,
                    fact_kind="hook_call",
                    component_name=raw_name,
                    handler_expr=None,
                    event_name=None,
                    byte_start=node.start_byte,
                    byte_end=node.end_byte,
                    line_start=ls,
                    line_end=le,
                )
            )

        http_fact = None
        if not is_new:
            recv_kind = ""
            r_scope = ""
            if receiver_expr:
                ax_hit = lookup_scoped(receiver_expr, "http_clients")
                ex_hit = lookup_scoped(receiver_expr, "express_vars")
                if ax_hit is not None:
                    r_scope, _bu = ax_hit
                    recv_kind = "axios_client"
                elif ex_hit is not None:
                    r_scope, recv_kind = ex_hit
            http_fact = extract_http_fact_from_call(
                owner_qualname=owner_q,
                callee_expr=callee_expr,
                args_texts=args_list,
                byte_start=node.start_byte,
                byte_end=node.end_byte,
                line_start=ls,
                line_end=le,
                string_constants=string_constants,
                receiver_kind=recv_kind,
                router_scope=r_scope,
            )
            add_data_fact_from_call(owner_q, callee_expr, args_node, node)

        # Visit arguments/children for nested calls & inline callbacks
        if fn_node.type == "member_expression":
            obj = fn_node.child_by_field_name("object")
            if obj is not None:
                visit(obj)
        collected_handlers: list[str] = []
        collect_express_handlers = (
            http_fact is not None
            and http_fact.fact_kind == "server_route"
            and http_fact.framework == "express"
        )
        if args_node is not None:
            pos_idx = 0
            for arg in args_node.named_children:
                if arg.type == "comment":
                    continue
                is_handler_arg = collect_express_handlers and pos_idx >= 1
                pos_idx += 1
                if is_handler_arg and arg.type == "array":
                    for elem in arg.named_children:
                        if elem.type == "comment":
                            continue
                        if elem.type in ("arrow_function", "function_expression"):
                            collected_handlers.append(handle_function_like(elem))
                        elif elem.type in ("identifier", "member_expression"):
                            collected_handlers.append(
                                _strip_optional_chain(node_text(source_bytes, elem)).strip()
                            )
                            visit(elem)
                        else:
                            collected_handlers.append("<dynamic>")
                            visit(elem)
                elif arg.type in ("arrow_function", "function_expression"):
                    hq = handle_function_like(arg)
                    if is_handler_arg:
                        collected_handlers.append(hq)
                elif is_handler_arg:
                    if arg.type in ("identifier", "member_expression"):
                        collected_handlers.append(
                            _strip_optional_chain(node_text(source_bytes, arg)).strip()
                        )
                    else:
                        collected_handlers.append("<dynamic>")
                    visit(arg)
                else:
                    visit(arg)

        if http_fact is not None:
            if collect_express_handlers and collected_handlers:
                http_fact = ExtractedHttpFact(
                    owner_qualname=http_fact.owner_qualname,
                    fact_kind=http_fact.fact_kind,
                    method=http_fact.method,
                    raw_path=http_fact.raw_path,
                    handler_expr=collected_handlers[-1],
                    framework=http_fact.framework,
                    byte_start=http_fact.byte_start,
                    byte_end=http_fact.byte_end,
                    line_start=http_fact.line_start,
                    line_end=http_fact.line_end,
                    router_var=http_fact.router_var,
                    mount_target=http_fact.mount_target,
                    handler_exprs=tuple(collected_handlers[:-1]),
                    receiver_expr=http_fact.receiver_expr,
                    receiver_kind=http_fact.receiver_kind,
                    router_scope=http_fact.router_scope,
                    has_dynamic_leading_segment=http_fact.has_dynamic_leading_segment,
                )
            res.http_facts.append(http_fact)

    def handle_jsx_tag(tag_node: tree_sitter.Node) -> None:
        current_scope()["has_jsx"] = True
        owner_q = str(current_scope()["qualname"])
        name_node = tag_node.child_by_field_name("name")
        comp_name = node_text(source_bytes, name_node) if name_node else ""
        ls, le = node_lines(tag_node)
        if comp_name and comp_name[0].isupper():
            res.ui_facts.append(
                ExtractedUiFact(
                    owner_qualname=owner_q,
                    fact_kind="component_render",
                    component_name=comp_name,
                    handler_expr=None,
                    event_name=None,
                    byte_start=tag_node.start_byte,
                    byte_end=tag_node.end_byte,
                    line_start=ls,
                    line_end=le,
                )
            )
        for attr in tag_node.named_children:
            if attr.type != "jsx_attribute":
                continue
            attr_children = [c for c in attr.named_children]
            if len(attr_children) < 2:
                continue
            attr_name = node_text(source_bytes, attr_children[0])
            attr_val = attr_children[1]
            if attr_name.startswith("on") and len(attr_name) > 2 and attr_name[2].isupper():
                als, ale = node_lines(attr)
                if attr_val.type == "jsx_expression" and attr_val.named_child_count >= 1:
                    inner = attr_val.named_children[0]
                    if inner.type in ("arrow_function", "function_expression"):
                        inline_name = f"<{attr_name}@{inner.start_byte}>"
                        handle_function_like(inner, override_name=inline_name)
                        res.ui_facts.append(
                            ExtractedUiFact(
                                owner_qualname=owner_q,
                                fact_kind="event_binding",
                                component_name=comp_name or "element",
                                handler_expr=inline_name,
                                event_name=attr_name,
                                byte_start=attr.start_byte,
                                byte_end=attr.end_byte,
                                line_start=als,
                                line_end=ale,
                            )
                        )
                    else:
                        expr = node_text(source_bytes, inner).strip()
                        res.ui_facts.append(
                            ExtractedUiFact(
                                owner_qualname=owner_q,
                                fact_kind="event_binding",
                                component_name=comp_name or "element",
                                handler_expr=expr,
                                event_name=attr_name,
                                byte_start=attr.start_byte,
                                byte_end=attr.end_byte,
                                line_start=als,
                                line_end=ale,
                            )
                        )
                        visit(inner)

    def handle_assignment(node: tree_sitter.Node) -> None:
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        if left is None or right is None:
            return
        left_txt = node_text(source_bytes, left)
        ls, le = node_lines(node)
        if left_txt == "module.exports":
            if right.type == "object":
                for prop in right.named_children:
                    if prop.type == "shorthand_property_identifier":
                        nm = node_text(source_bytes, prop)
                        res.exports.append(
                            ExtractedExport(
                                exported_name=nm,
                                local_name=nm,
                                byte_start=prop.start_byte,
                                byte_end=prop.end_byte,
                                line_start=ls,
                                line_end=le,
                            )
                        )
                    elif prop.type == "pair":
                        k_n = prop.child_by_field_name("key")
                        v_n = prop.child_by_field_name("value")
                        if k_n and v_n:
                            k_txt = unquote_string(node_text(source_bytes, k_n))
                            if v_n.type in ("arrow_function", "function_expression"):
                                handle_function_like(v_n, override_name=k_txt, is_exported=True)
                            else:
                                res.exports.append(
                                    ExtractedExport(
                                        exported_name=k_txt,
                                        local_name=node_text(source_bytes, v_n),
                                        byte_start=prop.start_byte,
                                        byte_end=prop.end_byte,
                                        line_start=ls,
                                        line_end=le,
                                    )
                                )
                return
            if right.type == "identifier":
                local = node_text(source_bytes, right)
                res.exports.append(
                    ExtractedExport(
                        exported_name="default",
                        local_name=local,
                        byte_start=node.start_byte,
                        byte_end=node.end_byte,
                        line_start=ls,
                        line_end=le,
                        is_default=True,
                    )
                )
                return
        elif left_txt.startswith("exports.") or left_txt.startswith("module.exports."):
            exp_name = left_txt.split(".")[-1]
            if right.type in ("arrow_function", "function_expression"):
                handle_function_like(right, override_name=exp_name, is_exported=True)
                return
            res.exports.append(
                ExtractedExport(
                    exported_name=exp_name,
                    local_name=node_text(source_bytes, right),
                    byte_start=node.start_byte,
                    byte_end=node.end_byte,
                    line_start=ls,
                    line_end=le,
                )
            )
            return
        elif left.type == "identifier":
            sc = current_scope()
            http_clients = sc["http_clients"]
            express_vars = sc["express_vars"]
            assert isinstance(http_clients, dict)
            assert isinstance(express_vars, dict)
            lname = node_text(source_bytes, left)
            if right.type == "call_expression":
                rfn = right.child_by_field_name("function")
                rargs = right.child_by_field_name("arguments")
                if rfn is not None:
                    rfn_txt = _strip_optional_chain(node_text(source_bytes, rfn))
                    rfn_l = rfn_txt.lower()
                    if rfn_l.endswith(".create") and rfn_l.split(".", 1)[0] == "axios":
                        base_url = ""
                        if rargs is not None and rargs.named_child_count >= 1:
                            m_bu = re.search(
                                r"\bbaseURL\s*:\s*(['\"`])([^'\"`]*)\1",
                                node_text(source_bytes, rargs.named_children[0]),
                            )
                            if m_bu:
                                base_url = m_bu.group(2)
                        http_clients[lname] = base_url
                        if sc["qualname"] == "<module>":
                            res.http_client_bindings[lname] = base_url
                    elif rfn_txt == "express":
                        express_vars[lname] = "express_app"
                        if sc["qualname"] == "<module>":
                            res.express_bindings[lname] = "express_app"
                    elif rfn_txt in ("Router", "express.Router") or rfn_txt.endswith(".Router"):
                        express_vars[lname] = "express_router"
                        if sc["qualname"] == "<module>":
                            res.express_bindings[lname] = "express_router"
            elif right.type == "new_expression":
                ctor = right.child_by_field_name("constructor")
                if ctor is not None:
                    ct = node_text(source_bytes, ctor)
                    if ct in ("Router", "express.Router") or ct.endswith(".Router"):
                        express_vars[lname] = "express_router"
                        if sc["qualname"] == "<module>":
                            res.express_bindings[lname] = "express_router"
        elif (
            left.type in ("member_expression", "subscript_expression")
            and right.type in ("arrow_function", "function_expression")
            and not left.has_error
            and (
                current_scope()["qualname"] != "<module>"
                or not left_txt[0].isupper()
                or ".prototype." in left_txt
            )
        ):
            member = left_txt
            if left.type == "subscript_expression":
                key = left.child_by_field_name("index")
                receiver = left.child_by_field_name("object")
                if key is not None and receiver is not None and key.type == "string":
                    member = (
                        node_text(source_bytes, receiver) + "." + node_text(source_bytes, key)[1:-1]
                    )
            if re.fullmatch(r"[$a-zA-Z_][$\w]*(?:\.[$a-zA-Z_][$\w]*)+", member):
                handle_function_like(
                    right, override_name=member.rsplit(".", 1)[1], member=member, assignment=node
                )
                return
        elif (
            left.type == "member_expression"
            and left_txt
            and left_txt[0].isupper()
            and current_scope()["qualname"] == "<module>"
        ):
            # Compound React component assignment: Card.Header = Header | () => ...
            if right.type in ("arrow_function", "function_expression"):
                qname = handle_function_like(right, override_name=left_txt, is_exported=True)
                res.compound_exports[left_txt] = qname
                return
            elif right.type == "identifier":
                res.compound_exports[left_txt] = node_text(source_bytes, right)
        visit(right)

    def visit(
        node: tree_sitter.Node,
        *,
        is_exported: bool = False,
        export_default: bool = False,
    ) -> None:
        t = node.type
        if t == "import_statement":
            handle_import_statement(node)
        elif t == "export_statement":
            handle_export_statement(node)
        elif t in ("function_declaration", "generator_function_declaration"):
            handle_function_like(node, is_exported=is_exported, export_default=export_default)
        elif t in ("class_declaration", "interface_declaration"):
            handle_class_like(node, is_exported=is_exported, export_default=export_default)
        elif t == "variable_declarator":
            handle_variable_declarator(node, is_exported=is_exported)
        elif t in ("lexical_declaration", "variable_declaration"):
            for child in node.named_children:
                if child.type == "variable_declarator":
                    handle_variable_declarator(child, is_exported=is_exported)
                else:
                    visit(child)
        elif t == "assignment_expression":
            handle_assignment(node)
        elif t == "call_expression":
            handle_call_or_new(node, is_new=False)
        elif t == "new_expression":
            handle_call_or_new(node, is_new=True)
        elif t in ("jsx_opening_element", "jsx_self_closing_element"):
            handle_jsx_tag(node)
        elif t == "pair":
            k_n = node.child_by_field_name("key")
            v_n = node.child_by_field_name("value")
            if k_n and v_n and v_n.type in ("arrow_function", "function_expression"):
                has_inner_name = (
                    v_n.type == "function_expression"
                    and v_n.child_by_field_name("name") is not None
                )
                handle_function_like(
                    v_n,
                    override_name=unquote_string(node_text(source_bytes, k_n)),
                    is_object_property=not has_inner_name,
                )
            else:
                for c in node.named_children:
                    visit(c)
        elif t == "method_definition":
            is_static = any(c.type == "static" for c in node.children)
            handle_function_like(node, is_static=is_static, is_object_property=True)
        elif t == "string_fragment":
            literals.append(node_text(source_bytes, node))
        elif t in ("identifier", "property_identifier", "type_identifier"):
            identifiers.append(node_text(source_bytes, node))
        else:
            for c in node.named_children:
                visit(c, is_exported=is_exported, export_default=export_default)

    visit(root)

    if root.has_error:
        has_root_error = root.type == "ERROR" or any(
            c.type == "ERROR" or c.is_missing or (not c.is_named and c.type != ";")
            for c in root.children
        )
        extracted_any = bool(res.symbols or res.imports or res.exports)
        err_bytes = 0
        if error_spans:
            sorted_spans = sorted(error_spans)
            cur_s, cur_e = sorted_spans[0]
            for s, e in sorted_spans[1:]:
                if s <= cur_e:
                    cur_e = max(cur_e, e)
                else:
                    err_bytes += max(1, cur_e - cur_s)
                    cur_s, cur_e = s, e
            err_bytes += max(1, cur_e - cur_s)
        total_nonws = max(1, len(source_bytes.strip()))
        severe_error = (
            has_root_error
            or (not extracted_any and bool(source_bytes.strip()))
            or (err_bytes / total_nonws > 0.25 and err_bytes > 64)
        )
        if severe_error:
            res.parse_status = ParseStatus.PARTIAL
            res.has_syntax_errors = True

    # Also detect process.env.KEY / import.meta.env.KEY config accesses safely
    import bisect

    text_str = source_bytes.decode("utf-8", "replace")
    nl_offsets = [m_nl.start() for m_nl in re.finditer("\n", text_str)]
    for m in re.finditer(r"\b(?:process\.env|import\.meta\.env)\.([A-Z_][A-Z0-9_]*)\b", text_str):
        line = bisect.bisect_left(nl_offsets, m.start()) + 1
        bs = len(text_str[: m.start()].encode("utf-8"))
        be = bs + len(m.group(0).encode("utf-8"))
        res.data_facts.append(
            ExtractedDataFact(
                owner_qualname="<module>",
                domain="config",
                entity_key=f"env:{m.group(1)}",
                access_mode="config",
                byte_start=bs,
                byte_end=be,
                line_start=line,
                line_end=line,
            )
        )

    res.identifiers_text = " ".join(dict.fromkeys(identifiers))
    res.literals_text = " ".join(dict.fromkeys(literals))
    return res
