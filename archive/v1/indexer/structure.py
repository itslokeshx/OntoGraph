"""Typed views over the archived CST. Node ordinals are local to a source version."""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from typing import Iterator

from indexer.languages import LanguageConfig

ANONYMOUS = {"arrow_function", "lambda", "lambda_expression", "func_literal", "closure_expression",
             "function_expression", "generator_function"}
TYPES = {"interface_declaration", "trait_item", "enum_item", "enum_declaration", "struct_item",
         "struct_specifier", "class_specifier", "class_declaration", "class_definition", "record_declaration",
         "namespace_definition", "type_spec", "type_alias", "type_alias_declaration", "type_item"}
DECLARATIONS = {"method_signature", "abstract_method_signature", "function_signature_item",
                "function_signature", "function_declarator", "method_elem"}
PARAMETERS = {"parameter_declaration", "formal_parameter", "spread_parameter", "required_parameter",
              "optional_parameter", "typed_parameter", "default_parameter", "typed_default_parameter",
              "parameter", "variadic_parameter_declaration", "self_parameter"}
VARIABLES = {"variable_declarator", "let_declaration", "const_item", "static_item", "var_spec", "const_spec",
             "field_definition", "field_declaration", "short_var_declaration"}
EXTRA_CALLS = {"explicit_constructor_invocation", "macro_invocation", "new_expression"}

def facts(rows: list, data: bytes, cfg: LanguageConfig) -> Iterator[dict]:
    children = defaultdict(list)
    for i, row in enumerate(rows):
        children[row[0]].append(i)
    owners: dict[int, int] = {}
    newlines = [i for i, b in enumerate(data) if b == 10]
    def field(i, *names):
        return next((c for c in children.get(i, ()) if rows[c][1] in names), None)
    def name_of(i):
        start, end = rows[i][3:5]
        return data[start:end].decode("utf8", "replace")
    def base_name(i):
        while i is not None:
            if rows[i][2] in {"identifier", "field_identifier", "type_identifier", "property_identifier",
                              "operator_name", "destructor_name", "self"}:
                return name_of(i)
            i = field(i, "name", "declarator", "pattern")
        return None

    for i, (parent, field_name, grammar, start, end, flags) in enumerate(rows):
        owner = owners.get(parent)
        if owner is not None:
            owners[i] = owner
        if not flags & 1:
            continue
        parent_type = rows[parent][2] if parent >= 0 else ""
        name = None
        kind = None
        body = None
        if grammar in cfg.function_types or grammar in ANONYMOUS or grammar in DECLARATIONS:
            if grammar == "function_declarator" and owner is not None and rows[owner][2] == "function_definition":
                continue
            if grammar == "function_definition" and cfg.name in {"cpp", "c"}:
                d = field(i, "declarator")
                while d is not None and rows[d][2] not in {"function_declarator", "operator_cast"}:
                    d = field(d, "declarator")
                if d is None:
                    continue
            kind = "callable"
            name = base_name(field(i, "name", "declarator"))
            if not name and grammar in ANONYMOUS and parent_type == "variable_declarator":
                name = base_name(field(parent, "name"))
            body = field(i, "body")
            if not name:
                name = f"<{grammar}@{start}>"
        elif grammar in TYPES or grammar in cfg.class_types:
            kind = "type" if grammar not in {"mod_item", "namespace_definition"} else "namespace"
            name = base_name(field(i, "name", "type"))
        elif cfg.name == "go" and grammar == "parameter_declaration" and field(i,"name") is not None:
            continue
        elif cfg.name == "go" and grammar == "identifier" and field_name == "name" and parent_type == "parameter_declaration":
            kind = "parameter"
            name = name_of(i)
        elif grammar == "identifier" and parent_type == "arrow_function" and field_name == "parameter":
            kind = "parameter"
            name = name_of(i)
        elif grammar in PARAMETERS or grammar == "identifier" and parent_type in {"parameters", "formal_parameters", "lambda_parameters"}:
            kind = "parameter"
            name = base_name(i) if grammar == "identifier" else base_name(field(i, "name", "pattern", "declarator"))
            if name is None and children.get(i):
                name = base_name(children[i][0])
        elif grammar in VARIABLES or (cfg.name == "python" and grammar == "assignment"):
            kind = "binding"
            name = base_name(field(i, "name", "left", "pattern", "declarator"))
            if not name and grammar == "short_var_declaration":
                lhs = field(i, "left")
                if lhs is not None and len(children[lhs]) == 1:
                    name = base_name(children[lhs][0])
            if not name:
                continue
        elif grammar in cfg.call_types or grammar in EXTRA_CALLS:
            kind = "call"
        elif cfg.name in {"javascript", "tsx"} and grammar in {"jsx_opening_element", "jsx_self_closing_element"}:
            tag = field(i, "name")
            name = name_of(tag) if tag is not None else ""
            if not name or (not name[0].isupper() and "." not in name):
                continue
            kind = "component_site"
        elif grammar in cfg.import_types or grammar == "export_statement":
            kind = "export" if grammar == "export_statement" else "import"
        elif grammar in cfg.identifier_types:
            kind = "identifier"
            name = name_of(i)
        if not kind:
            continue
        if kind in {"callable", "type", "namespace"}:
            owners[i] = i
        fact = dict(node=i, kind=kind, grammar=grammar, start=start, end=end,
                    line=bisect_right(newlines, start - 1) + 1, name=name, owner=owner)
        if kind == "callable":
            fact["body"] = rows[body][3:5] if body is not None else None
        if kind == "call":
            target = field(i, "function", "constructor", "name", "macro", "type")
            args = field(i, "arguments")
            fact.update(callee=rows[target][3:5] if target is not None else None,
                        arguments=rows[args][3:5] if args is not None else None)
        if kind == "component_site":
            fact["evidence"] = {"outcome": "unresolved", "rule": "jsx_binding_unavailable"}
            fact["callee"] = rows[tag][3:5]
        yield fact
