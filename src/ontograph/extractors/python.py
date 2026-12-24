"""Tree-sitter CST structural extractor for Python (functions, classes, FastAPI, ORM)."""

from __future__ import annotations

import re

import tree_sitter

from ontograph.extractors.base import (
    ExtractedCall,
    ExtractedDataFact,
    ExtractedHttpFact,
    ExtractedImport,
    ExtractedSymbol,
    ExtractionResult,
    bounded_node_text,
    node_lines,
    node_text,
    unquote_string,
)
from ontograph.index.inventory import ParseStatus

_FASTAPI_METHODS = frozenset(
    {"get", "post", "put", "patch", "delete", "options", "head", "api_route"}
)
_FLASK_METHODS = frozenset({"get", "post", "put", "patch", "delete", "options", "head"})
_WEB_CONSTRUCTOR_KINDS: dict[tuple[str, str], str] = {
    ("fastapi", "FastAPI"): "fastapi_app",
    ("fastapi", "APIRouter"): "fastapi_router",
    ("flask", "Flask"): "flask_app",
    ("flask", "Blueprint"): "flask_blueprint",
}
_SQLALCHEMY_METHODS = frozenset({"query", "select", "insert", "update", "delete"})
_SQL_KW_RE = re.compile(
    r"\b(?:FROM|JOIN|INTO|UPDATE|CREATE\s+TABLE)\s+([`\"]?[A-Za-z_][A-Za-z0-9_]*[`\"]?)",
    re.IGNORECASE,
)


def _walk_errors(node: tree_sitter.Node, out: list[tuple[int, int]]) -> None:
    if node.type == "ERROR" or node.is_missing:
        out.append((node.start_byte, node.end_byte))
        return
    if node.has_error:
        for c in node.children:
            _walk_errors(c, out)


def _extract_type_name(src: bytes, tnode: tree_sitter.Node | None) -> str | None:
    if tnode is None:
        return None
    raw = node_text(src, tnode).strip()
    m = re.match(r"^([A-Za-z_][A-Za-z0-9_.]*)", raw)
    return m.group(1) if m else None


def _is_test_symbol(name: str, rel_path: str) -> bool:
    low = rel_path.lower()
    if name.startswith("test_") or name.startswith("Test"):
        return True
    return any(seg in low for seg in ("/tests/", "/test_", "_test.py")) and name.startswith("test")


def extract_python_tree(
    source_bytes: bytes,
    rel_path: str,
    py_lang: tree_sitter.Language,
) -> ExtractionResult:
    """Extract symbols, imports, calls, FastAPI routes, and ORM/env facts from Python."""
    parser = tree_sitter.Parser(py_lang)
    tree = parser.parse(source_bytes)
    root = tree.root_node

    error_spans: list[tuple[int, int]] = []
    if root.has_error:
        _walk_errors(root, error_spans)

    res = ExtractionResult(
        path=rel_path,
        language="python",
        parse_status=ParseStatus.PARTIAL if root.has_error else ParseStatus.PARSED,
        has_syntax_errors=root.has_error,
        error_spans=error_spans,
    )

    identifiers: list[str] = []
    literals: list[str] = []
    string_constants: dict[str, str] = {}
    scope_stack: list[dict[str, object]] = [
        {
            "qualname": "<module>",
            "var_types": {},
            "bindings": {},
            "web_vars": {},
            "is_class": False,
        }
    ]
    used_qualnames: dict[str, int] = {}

    def current_scope() -> dict[str, object]:
        return scope_stack[-1]

    def lookup_binding(vname: str) -> str | None:
        for frame in reversed(scope_stack):
            bmap = frame["bindings"]
            assert isinstance(bmap, dict)
            if vname in bmap:
                return str(bmap[vname])
        return None

    def classify_web_symbol(expr: str) -> str | None:
        clean = expr.strip()
        if "." in clean:
            mod_alias, attr = clean.rsplit(".", 1)
            b = lookup_binding(mod_alias)
            if b and b.startswith("import:"):
                mod = b.split(":", 1)[1].split(".", 1)[0]
                return _WEB_CONSTRUCTOR_KINDS.get((mod, attr))
            if b and b.startswith("from:"):
                parts = b.split(":", 2)
                if len(parts) == 3:
                    mod = parts[1].split(".", 1)[0]
                    return _WEB_CONSTRUCTOR_KINDS.get((mod, attr))
            top = mod_alias.split(".", 1)[0]
            return _WEB_CONSTRUCTOR_KINDS.get((top, attr))
        b = lookup_binding(clean)
        if b and b.startswith("from:"):
            parts = b.split(":", 2)
            if len(parts) == 3:
                mod = parts[1].split(".", 1)[0]
                return _WEB_CONSTRUCTOR_KINDS.get((mod, parts[2]))
        return None

    def lookup_web_var(vname: str) -> tuple[str, str]:
        base = vname.split(".", 1)[0]
        for frame in reversed(scope_stack):
            fvars = frame["web_vars"]
            assert isinstance(fvars, dict)
            if base in fvars:
                return (str(frame["qualname"]), str(fvars[base]))
        return ("<module>", "unknown")

    def extract_flask_methods(args_node: tree_sitter.Node) -> list[str]:
        for kw in args_node.named_children:
            if kw.type == "keyword_argument":
                k_n = kw.child_by_field_name("name")
                v_n = kw.child_by_field_name("value")
                if (
                    k_n
                    and v_n
                    and node_text(source_bytes, k_n) == "methods"
                    and v_n.type in ("list", "tuple", "set")
                ):
                    found = [
                        unquote_string(node_text(source_bytes, elem)).upper()
                        for elem in v_n.named_children
                        if elem.type == "string"
                    ]
                    if found:
                        return found
        return ["GET"]

    def unique_qualname(raw_q: str) -> str:
        cnt = used_qualnames.get(raw_q, 0) + 1
        used_qualnames[raw_q] = cnt
        return raw_q if cnt == 1 else f"{raw_q}#{cnt}"

    def qualify(short_name: str) -> str:
        parent = str(current_scope()["qualname"])
        raw_q = short_name if parent == "<module>" else f"{parent}.{short_name}"
        return unique_qualname(raw_q)

    def handle_import(node: tree_sitter.Node) -> None:
        ls, le = node_lines(node)
        scope_q = str(current_scope()["qualname"])
        bindings = current_scope()["bindings"]
        assert isinstance(bindings, dict)
        for child in node.named_children:
            if child.type == "dotted_name":
                mod = node_text(source_bytes, child)
                top = mod.split(".")[0]
                res.imports.append(
                    ExtractedImport(
                        scope_qualname=scope_q,
                        module_specifier=mod,
                        imported_names=(("*", top),),
                        byte_start=child.start_byte,
                        byte_end=child.end_byte,
                        line_start=ls,
                        line_end=le,
                    )
                )
                bindings[top] = f"import:{mod}"
            elif child.type == "aliased_import":
                name_n = child.child_by_field_name("name")
                alias_n = child.child_by_field_name("alias")
                if name_n and alias_n:
                    mod = node_text(source_bytes, name_n)
                    alias = node_text(source_bytes, alias_n)
                    res.imports.append(
                        ExtractedImport(
                            scope_qualname=scope_q,
                            module_specifier=mod,
                            imported_names=(("*", alias),),
                            byte_start=child.start_byte,
                            byte_end=child.end_byte,
                            line_start=ls,
                            line_end=le,
                        )
                    )
                    bindings[alias] = f"import:{mod}"

    def handle_import_from(node: tree_sitter.Node) -> None:
        ls, le = node_lines(node)
        scope_q = str(current_scope()["qualname"])
        bindings = current_scope()["bindings"]
        assert isinstance(bindings, dict)

        mod_node = node.child_by_field_name("module_name")
        if mod_node is None:
            return
        raw_mod = node_text(source_bytes, mod_node)
        rel_level = len(raw_mod) - len(raw_mod.lstrip("."))
        mod_name = raw_mod.lstrip(".")

        imported: list[tuple[str, str]] = []
        is_star = any(c.type == "wildcard_import" for c in node.named_children)
        if is_star:
            imported.append(("*", "*"))
        else:
            for idx, c in enumerate(node.children):
                if node.field_name_for_child(idx) == "name":
                    if c.type == "dotted_name":
                        orig = node_text(source_bytes, c)
                        imported.append((orig, orig))
                        bindings[orig] = f"from:{raw_mod}:{orig}"
                    elif c.type == "aliased_import":
                        n_n = c.child_by_field_name("name")
                        a_n = c.child_by_field_name("alias")
                        if n_n and a_n:
                            orig = node_text(source_bytes, n_n)
                            alias = node_text(source_bytes, a_n)
                            imported.append((orig, alias))
                            bindings[alias] = f"from:{raw_mod}:{orig}"

        res.imports.append(
            ExtractedImport(
                scope_qualname=scope_q,
                module_specifier=raw_mod if rel_level > 0 else mod_name,
                imported_names=tuple(imported),
                byte_start=node.start_byte,
                byte_end=node.end_byte,
                line_start=ls,
                line_end=le,
                relative_level=rel_level,
            )
        )

    def handle_function(
        node: tree_sitter.Node,
        *,
        decorators: tuple[str, ...] = (),
        deco_nodes: tuple[tree_sitter.Node, ...] = (),
    ) -> None:
        name_node = node.child_by_field_name("name")
        short_name = node_text(source_bytes, name_node) if name_node else f"<fn@{node.start_byte}>"
        identifiers.append(short_name)
        qualname = qualify(short_name)
        ls, le = node_lines(node)

        params_node = node.child_by_field_name("parameters")
        sig = node_text(source_bytes, params_node) if params_node else "()"
        ptypes: dict[str, str] = {}
        if params_node is not None:
            for p in params_node.named_children:
                if p.type in ("typed_parameter", "typed_default_parameter"):
                    ident = next((c for c in p.named_children if c.type == "identifier"), None)
                    tnode = p.child_by_field_name("type")
                    if ident and tnode:
                        tname = _extract_type_name(source_bytes, tnode)
                        if tname:
                            ptypes[node_text(source_bytes, ident)] = tname

        parent_scope = current_scope()
        parent_q = str(parent_scope["qualname"])
        in_class = bool(parent_scope["is_class"])
        is_static = any(d.strip().startswith("@staticmethod") for d in decorators)
        is_async = any(c.type == "async" for c in node.children)

        if in_class:
            subtype = "constructor" if short_name == "__init__" else "method"
        elif _is_test_symbol(short_name, rel_path):
            subtype = "test"
        else:
            subtype = "function"

        # Web framework route decorators: verify receiver provenance before labeling framework!
        for dn in deco_nodes:
            call_n = next((c for c in dn.named_children if c.type == "call"), None)
            if call_n is None:
                continue
            fn_n = call_n.child_by_field_name("function")
            args_n = call_n.child_by_field_name("arguments")
            if fn_n and fn_n.type == "attribute" and args_n and args_n.named_child_count >= 1:
                obj_n = fn_n.child_by_field_name("object")
                attr_n = fn_n.child_by_field_name("attribute")
                if obj_n and attr_n:
                    meth = node_text(source_bytes, attr_n).lower()
                    first_arg = args_n.named_children[0]
                    if first_arg.type != "string":
                        continue
                    raw_route = unquote_string(node_text(source_bytes, first_arg))
                    dls, dle = node_lines(dn)
                    r_var_txt = node_text(source_bytes, obj_n)
                    r_scope, r_kind = lookup_web_var(r_var_txt)
                    if r_kind in ("fastapi_app", "fastapi_router"):
                        if meth not in _FASTAPI_METHODS:
                            continue
                        fw = "fastapi"
                        http_methods = ["GET" if meth == "api_route" else meth.upper()]
                    elif r_kind in ("flask_app", "flask_blueprint"):
                        if meth == "route":
                            fw = "flask"
                            http_methods = extract_flask_methods(args_n)
                        elif meth in _FLASK_METHODS:
                            fw = "flask"
                            http_methods = [meth.upper()]
                        else:
                            continue
                    else:
                        if meth not in _FASTAPI_METHODS:
                            continue
                        fw = "unknown"
                        http_methods = ["GET" if meth == "api_route" else meth.upper()]
                    for http_m in http_methods:
                        res.http_facts.append(
                            ExtractedHttpFact(
                                owner_qualname=qualname,
                                fact_kind="server_route",
                                method=http_m,
                                raw_path=raw_route,
                                handler_expr=qualname,
                                framework=fw,
                                byte_start=dn.start_byte,
                                byte_end=dn.end_byte,
                                line_start=dls,
                                line_end=dle,
                                router_var=r_var_txt,
                                receiver_expr=r_var_txt,
                                receiver_kind=r_kind,
                                router_scope=r_scope,
                            )
                        )

        frame_var_types: dict[str, str] = {}
        frame_bindings: dict[str, str] = {}
        frame_web_vars: dict[str, str] = {}
        for pname, tname in ptypes.items():
            wk = classify_web_symbol(tname)
            if wk is not None:
                frame_web_vars[pname] = wk
        scope_stack.append(
            {
                "qualname": qualname,
                "var_types": frame_var_types,
                "bindings": frame_bindings,
                "web_vars": frame_web_vars,
                "is_class": False,
            }
        )
        body = node.child_by_field_name("body")
        if body is not None:
            visit(body)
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
                signature=sig,
                is_exported=not short_name.startswith("_"),
                is_static=is_static,
                is_async=is_async,
                is_test=(subtype == "test"),
                decorators=decorators,
                param_types=ptypes,
                local_var_types=frame_var_types,
                var_bindings=frame_bindings,
                reliability="error_node" if node.has_error else "exact",
            )
        )

    def handle_class(node: tree_sitter.Node, *, decorators: tuple[str, ...] = ()) -> None:
        name_node = node.child_by_field_name("name")
        short_name = (
            node_text(source_bytes, name_node) if name_node else f"<class@{node.start_byte}>"
        )
        identifiers.append(short_name)
        qualname = qualify(short_name)
        ls, le = node_lines(node)

        supers: list[str] = []
        sup_node = node.child_by_field_name("superclasses")
        if sup_node is not None:
            for c in sup_node.named_children:
                if c.type in ("identifier", "attribute"):
                    supers.append(node_text(source_bytes, c))

        parent_q = str(current_scope()["qualname"])
        frame_var_types: dict[str, str] = {}
        frame_bindings: dict[str, str] = {}
        frame_web_vars: dict[str, str] = {}
        scope_stack.append(
            {
                "qualname": qualname,
                "var_types": frame_var_types,
                "bindings": frame_bindings,
                "web_vars": frame_web_vars,
                "is_class": True,
            }
        )
        body = node.child_by_field_name("body")
        if body is not None:
            visit(body)
        scope_stack.pop()

        res.symbols.append(
            ExtractedSymbol(
                qualname=qualname,
                short_name=short_name,
                subtype="test" if _is_test_symbol(short_name, rel_path) else "class",
                byte_start=node.start_byte,
                byte_end=node.end_byte,
                line_start=ls,
                line_end=le,
                parent_qualname=parent_q,
                is_exported=not short_name.startswith("_"),
                is_test=_is_test_symbol(short_name, rel_path),
                decorators=decorators,
                superclasses=tuple(supers),
                reliability="error_node" if node.has_error else "exact",
            )
        )

    def handle_assignment(node: tree_sitter.Node) -> None:
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        tnode = node.child_by_field_name("type")
        sc = current_scope()
        var_types = sc["var_types"]
        bindings = sc["bindings"]
        assert isinstance(var_types, dict)
        assert isinstance(bindings, dict)

        if left is not None and left.type == "identifier":
            vname = node_text(source_bytes, left)
            identifiers.append(vname)
            if tnode is not None:
                tname = _extract_type_name(source_bytes, tnode)
                if tname:
                    var_types[vname] = tname
            if right is not None:
                if right.type == "call":
                    fn_n = right.child_by_field_name("function")
                    if fn_n is not None and fn_n.type in ("identifier", "attribute"):
                        callee = node_text(source_bytes, fn_n)
                        short_callee = callee.rsplit(".", 1)[-1]
                        if short_callee and short_callee[0].isupper():
                            var_types[vname] = short_callee
                        wvars = sc["web_vars"]
                        assert isinstance(wvars, dict)
                        wk = classify_web_symbol(callee)
                        if wk is not None:
                            wvars[vname] = wk
                            if sc["qualname"] == "<module>":
                                res.web_bindings[vname] = wk
                        if wk in ("fastapi_router", "flask_blueprint"):
                            pref_key = "prefix" if wk == "fastapi_router" else "url_prefix"
                            fw_name = "fastapi" if wk == "fastapi_router" else "flask"
                            args_n = right.child_by_field_name("arguments")
                            if args_n is not None:
                                for kw in args_n.named_children:
                                    if kw.type == "keyword_argument":
                                        k_n = kw.child_by_field_name("name")
                                        v_n = kw.child_by_field_name("value")
                                        if k_n and v_n and node_text(source_bytes, k_n) == pref_key:
                                            pref = unquote_string(node_text(source_bytes, v_n))
                                            ls, le = node_lines(right)
                                            res.http_facts.append(
                                                ExtractedHttpFact(
                                                    owner_qualname=str(sc["qualname"]),
                                                    fact_kind="router_prefix",
                                                    method="USE",
                                                    raw_path=pref,
                                                    handler_expr=None,
                                                    framework=fw_name,
                                                    byte_start=right.start_byte,
                                                    byte_end=right.end_byte,
                                                    line_start=ls,
                                                    line_end=le,
                                                    router_var=vname,
                                                    receiver_kind=wk,
                                                    router_scope=str(sc["qualname"]),
                                                )
                                            )
                elif right.type == "string":
                    string_constants[vname] = unquote_string(node_text(source_bytes, right))
                elif right.type == "identifier":
                    bindings[vname] = f"alias:{node_text(source_bytes, right)}"
        if right is not None:
            visit(right)

    def handle_call(node: tree_sitter.Node) -> None:
        owner_q = str(current_scope()["qualname"])
        fn_node = node.child_by_field_name("function")
        args_node = node.child_by_field_name("arguments")
        if fn_node is None:
            return

        callee_expr = bounded_node_text(source_bytes, fn_node, 240)
        ls, le = node_lines(node)
        positional_args = (
            [
                c
                for c in args_node.named_children
                if c.type not in ("keyword_argument", "comment")
            ]
            if args_node
            else []
        )
        all_args = [c for c in args_node.named_children if c.type != "comment"] if args_node else []
        arity = len(all_args)

        receiver_expr: str | None = None
        raw_name = callee_expr
        if fn_node.type == "attribute":
            obj_n = fn_node.child_by_field_name("object")
            attr_n = fn_node.child_by_field_name("attribute")
            if obj_n is not None and attr_n is not None:
                receiver_expr = bounded_node_text(source_bytes, obj_n, 160)
                raw_name = bounded_node_text(source_bytes, attr_n, 160)
        elif "." in callee_expr:
            receiver_expr, raw_name = callee_expr.rsplit(".", 1)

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
                is_constructor=bool(raw_name and raw_name[0].isupper() and receiver_expr is None),
                reliability="error_node" if node.has_error else "exact",
            )
        )

        # FastAPI include_router / Flask register_blueprint mounting
        if (
            raw_name in ("include_router", "register_blueprint")
            and receiver_expr
            and positional_args
        ):
            mount_target = node_text(source_bytes, positional_args[0])
            pref_key = "prefix" if raw_name == "include_router" else "url_prefix"
            prefix = ""
            if args_node is not None:
                for kw in args_node.named_children:
                    if kw.type == "keyword_argument":
                        k_n = kw.child_by_field_name("name")
                        v_n = kw.child_by_field_name("value")
                        if k_n and v_n and node_text(source_bytes, k_n) == pref_key:
                            prefix = unquote_string(node_text(source_bytes, v_n))
            r_scope, r_kind = lookup_web_var(receiver_expr)
            fw = (
                "fastapi"
                if r_kind in ("fastapi_app", "fastapi_router")
                else ("flask" if r_kind in ("flask_app", "flask_blueprint") else "unknown")
            )
            res.http_facts.append(
                ExtractedHttpFact(
                    owner_qualname=owner_q,
                    fact_kind="router_mount",
                    method="USE",
                    raw_path=prefix,
                    handler_expr=mount_target,
                    framework=fw,
                    byte_start=node.start_byte,
                    byte_end=node.end_byte,
                    line_start=ls,
                    line_end=le,
                    router_var=receiver_expr,
                    mount_target=mount_target,
                    receiver_expr=receiver_expr,
                    receiver_kind=r_kind,
                    router_scope=r_scope,
                )
            )

        # SQLAlchemy / SQL / env config evidence
        if raw_name in _SQLALCHEMY_METHODS and positional_args:
            arg0 = node_text(source_bytes, positional_args[0])
            if raw_name == "query" and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", arg0):
                res.data_facts.append(
                    ExtractedDataFact(
                        owner_qualname=owner_q,
                        domain="sqlalchemy",
                        entity_key=f"model:{arg0.lower()}",
                        access_mode="read",
                        byte_start=node.start_byte,
                        byte_end=node.end_byte,
                        line_start=ls,
                        line_end=le,
                    )
                )
        if callee_expr in ("os.getenv", "os.environ.get") and positional_args:
            first = positional_args[0]
            if first.type == "string":
                env_key = unquote_string(node_text(source_bytes, first))
                if env_key:
                    res.data_facts.append(
                        ExtractedDataFact(
                            owner_qualname=owner_q,
                            domain="config",
                            entity_key=f"env:{env_key}",
                            access_mode="config",
                            byte_start=node.start_byte,
                            byte_end=node.end_byte,
                            line_start=ls,
                            line_end=le,
                        )
                    )
        for arg in all_args:
            if arg.type == "string":
                unq = unquote_string(node_text(source_bytes, arg))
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

        if fn_node.type == "attribute":
            obj_n = fn_node.child_by_field_name("object")
            if obj_n is not None:
                visit(obj_n)
        if args_node is not None:
            for c in args_node.named_children:
                visit(c)

    def visit(node: tree_sitter.Node) -> None:
        t = node.type
        if t == "import_statement":
            handle_import(node)
        elif t == "import_from_statement":
            handle_import_from(node)
        elif t == "decorated_definition":
            decos = tuple(c for c in node.named_children if c.type == "decorator")
            deco_texts = tuple(node_text(source_bytes, d) for d in decos)
            defn = node.child_by_field_name("definition")
            if defn is not None:
                if defn.type == "function_definition":
                    handle_function(defn, decorators=deco_texts, deco_nodes=decos)
                elif defn.type == "class_definition":
                    handle_class(defn, decorators=deco_texts)
                else:
                    visit(defn)
        elif t == "function_definition":
            handle_function(node)
        elif t == "class_definition":
            handle_class(node)
        elif t == "assignment":
            handle_assignment(node)
        elif t == "call":
            handle_call(node)
        elif t == "string_content":
            literals.append(node_text(source_bytes, node))
        elif t == "identifier":
            identifiers.append(node_text(source_bytes, node))
        else:
            for c in node.named_children:
                visit(c)

    visit(root)
    res.identifiers_text = " ".join(dict.fromkeys(identifiers))
    res.literals_text = " ".join(dict.fromkeys(literals))
    return res
