from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any, Callable

from indexer.languages import LanguageConfig, TEXT_LANGUAGE
from indexer.models import (
    CallRecord,
    FileExtraction,
    FunctionRecord,
    GrammarUnavailable,
    ImportRecord,
)
from indexer.parsing import parse_bytes

from indexer.syntax import encode_tree
from indexer.structure import EXTRA_CALLS
from indexer.web import WebFacts

logger = logging.getLogger(__name__)

MAX_BODY_CHARS = 30_000
MAX_SIGNATURE_CHARS = 200
MAX_QUALIFIER_CHARS = 80
MAX_FUNCTIONS_PER_FILE = 20_000
MAX_CALLS_PER_FILE = 200_000

JS_BOUND_VALUE_TYPES = frozenset(
    {"arrow_function", "function_expression", "generator_function"}
)
CONSTRUCTOR_NODE_TYPES = frozenset(
    {"constructor_declaration", "init_declaration", "secondary_constructor"}
)
JS_LANGUAGES = frozenset({"javascript", "typescript", "tsx"})


@dataclass(frozen=True, slots=True)
class LexEntry:
    kind: str
    fn_key: str | None = None
    import_raw: str | None = None
    import_symbol: str | None = None
    type_name: str | None = None
    type_pkg: str | None = None


def _node_text(node: Any, data: bytes) -> str:
    return data[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _collapse_ws(text: str, limit: int) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) > limit:
        return collapsed[:limit]
    return collapsed


def _extract_signature(
    node: Any,
    data: bytes,
    body_field: str,
    body_owner: Any | None = None,
) -> str:
    owner = body_owner if body_owner is not None else node
    body = owner.child_by_field_name(body_field)
    if body is not None and body.start_byte > node.start_byte:
        raw = data[node.start_byte : body.start_byte].decode("utf-8", errors="replace")
        return _collapse_ws(raw, MAX_SIGNATURE_CHARS)
    full = _node_text(node, data)
    first_line = full.splitlines()[0] if full else ""
    return _collapse_ws(first_line, MAX_SIGNATURE_CHARS)


def _extract_body(node: Any, data: bytes) -> tuple[str, bool]:
    text = _node_text(node, data)
    if len(text) > MAX_BODY_CHARS:
        return text[:MAX_BODY_CHARS], True
    return text, False


def _strip_quotes(text: str) -> str:
    stripped = text.strip()
    if len(stripped) >= 2 and stripped[0] == stripped[-1] and stripped[0] in ("'", '"', "`"):
        return stripped[1:-1]
    return stripped


def _is_valid_cpp_function_definition(node: Any) -> bool:
    decl = node.child_by_field_name("declarator")
    if decl is None:
        return False
    cur = decl
    steps = 0
    while cur is not None and steps < 24:
        steps += 1
        if cur.type in ("function_declarator", "operator_cast"):
            return True
        if cur.type in ("compound_statement", "parameter_list", "argument_list"):
            return False
        nxt = cur.child_by_field_name("declarator")
        if nxt is not None:
            cur = nxt
            continue
        found = None
        for ch in cur.named_children:
            if ch.type in ("function_declarator", "operator_cast") or "declarator" in ch.type:
                found = ch
                break
        cur = found
    return False


def _cpp_qualified_name(node: Any, data: bytes) -> tuple[str | None, str]:
    scopes = []
    while node is not None and node.type == "qualified_identifier":
        scope = node.child_by_field_name("scope")
        scopes.append(_node_text(scope, data).strip() if scope is not None else "")
        node = node.child_by_field_name("name")
    if node is not None and node.type == "template_function":
        node = node.child_by_field_name("name")
    return (_node_text(node, data).strip() if node is not None else None, "::".join(scopes) + (
        "::" if scopes == [""] else ""
    ))


def _cpp_declarator_name(node: Any, data: bytes) -> tuple[str | None, str | None]:
    current = node.child_by_field_name("declarator")
    leaf_types = {
        "identifier",
        "field_identifier",
        "destructor_name",
        "operator_name",
    }
    has_error_operator = any(
        ch.type == "ERROR" and "operator" in _node_text(ch, data)
        for ch in node.named_children
    )
    steps = 0
    while current is not None and steps < 32:
        steps += 1
        ctype = current.type
        if ctype == "operator_cast":
            tnode = current.child_by_field_name("type")
            ttext = _collapse_ws(_node_text(tnode, data), 60) if tnode is not None else "cast"
            op = f"operator {ttext}"
            return op, op
        if ctype in leaf_types:
            name = _node_text(current, data).strip()
            if has_error_operator and not name.startswith("operator"):
                name = f"operator {name}"
            return name, name
        if ctype == "qualified_identifier":
            short, scope = _cpp_qualified_name(current, data)
            separator = "" if scope == "::" else "::"
            return short, f"{scope}{separator}{short}" if short else None
        inner = current.child_by_field_name("declarator")
        if inner is not None:
            current = inner
            continue
        found = None
        for child in current.named_children:
            if child.type in leaf_types or child.type in ("qualified_identifier", "operator_cast") or "declarator" in child.type:
                found = child
                break
        current = found
    return None, None


def _go_receiver_type(node: Any, data: bytes) -> str | None:
    recv = node.child_by_field_name("receiver")
    if recv is None:
        return None
    stack: list[Any] = [recv]
    while stack:
        cur = stack.pop()
        if cur.type == "type_identifier":
            return _node_text(cur, data).strip()
        children = cur.named_children
        for idx in range(len(children) - 1, -1, -1):
            stack.append(children[idx])
    return None


def _first_identifier_name(node: Any, data: bytes) -> str | None:
    if node.type == "secondary_constructor":
        return "constructor"
    for child in node.named_children:
        if child.type in ("simple_identifier", "identifier", "type_identifier"):
            return _node_text(child, data).strip()
    return None


def _rust_function_kind(
    node: Any,
    rust_scope: str | None,
    caller_index: int | None,
) -> str:
    params = node.child_by_field_name("parameters")
    has_self = params is not None and any(ch.type == "self_parameter" for ch in params.named_children)
    if rust_scope in ("trait_impl", "trait_def"):
        return "trait_method" if has_self else "trait_associated"
    if rust_scope == "inherent_impl":
        return "method" if has_self else "associated"
    return "nested" if caller_index is not None else "function"


def _resolve_function_name(
    node: Any,
    data: bytes,
    strategy: str,
    containers: tuple[str, ...],
    caller_index: int | None,
    functions: list[FunctionRecord],
    language: str = "",
    rust_scope: str | None = None,
    in_anon_fn: bool = False,
) -> tuple[str, str, str]:
    line = node.start_point[0] + 1
    kind = "constructor" if node.type in CONSTRUCTOR_NODE_TYPES else "function"
    name: str | None = None
    explicit_qname: str | None = None

    if strategy.startswith("field:"):
        field_name = strategy.split(":", 1)[1]
        name_node = node.child_by_field_name(field_name)
        if name_node is not None:
            name = _node_text(name_node, data).strip()
        elif node.type == "init_declaration":
            name = "init"
    elif strategy == "cpp_declarator":
        name, explicit_qname = _cpp_declarator_name(node, data)
    elif strategy == "go_method":
        name_node = node.child_by_field_name("name")
        if name_node is not None:
            name = _node_text(name_node, data).strip()
        if node.type == "method_declaration" and name:
            recv = _go_receiver_type(node, data)
            if recv:
                explicit_qname = f"{recv}.{name}"
                kind = "method"
    elif strategy == "first_identifier":
        name = _first_identifier_name(node, data)

    if not name:
        anon = f"<anonymous>@{line}"
        qname = f"{functions[caller_index].qualified_name}.{anon}" if caller_index is not None else (
            ".".join((*containers, anon)) if containers else anon
        )
        return anon, "anonymous", qname

    if name == "constructor" and node.type == "method_definition":
        kind = "constructor"
    if strategy == "cpp_declarator":
        if name.startswith("operator"):
            kind = "operator"
        elif name.startswith("~") or (containers and name == containers[-1]):
            kind = "constructor"
        elif containers or (explicit_qname and "::" in explicit_qname):
            kind = "method"
        if caller_index is not None:
            return name, "nested", f"{functions[caller_index].qualified_name}.{name}"
        if explicit_qname and "::" in explicit_qname:
            prefix = "::".join(containers)
            if explicit_qname.startswith("::"):
                return name, kind, explicit_qname[2:]
            qname = f"{prefix}::{explicit_qname}" if (prefix and not explicit_qname.startswith(prefix + "::")) else explicit_qname
            return name, kind, qname
        if containers:
            return name, kind, "::".join((*containers, name))
        return name, kind, name

    if language == "rust":
        rkind = _rust_function_kind(node, rust_scope, caller_index)
        if caller_index is not None:
            return name, rkind, f"{functions[caller_index].qualified_name}.{name}"
        if containers and rust_scope in ("inherent_impl", "trait_impl", "trait_def"):
            return name, rkind, ".".join((*containers, name))
        return name, rkind, name

    if caller_index is not None:
        return name, "nested", f"{functions[caller_index].qualified_name}.{name}"
    if explicit_qname:
        return name, kind, explicit_qname
    if containers:
        if kind == "function":
            kind = "method"
        return name, kind, ".".join((*containers, name))
    if in_anon_fn:
        return name, "nested", name
    return name, kind, name


def _js_member_owner(left: Any, data: bytes) -> tuple[str | None, str | None, bool]:
    prop = left.child_by_field_name("property")
    obj = left.child_by_field_name("object")
    if prop is None:
        return None, None, False
    prop_name = _node_text(prop, data).strip()
    if not prop_name:
        return None, None, False
    if obj is None:
        return None, prop_name, False
    obj_text = _collapse_ws(_node_text(obj, data), MAX_QUALIFIER_CHARS).replace(" ", "")
    if obj_text in ("exports", "module.exports"):
        return None, prop_name, True
    if obj_text == "module" and prop_name == "exports":
        return None, "exports", True
    if obj_text.endswith(".prototype"):
        obj_text = obj_text[: -len(".prototype")]
    owner = obj_text.rsplit(".", 1)[-1].strip()
    if not owner:
        return None, prop_name, False
    return owner, prop_name, False


def _extract_binding_function(
    node: Any,
    data: bytes,
    containers: tuple[str, ...],
    caller_index: int | None,
    functions: list[FunctionRecord],
    config: LanguageConfig,
    in_anon_fn: bool = False,
) -> tuple[FunctionRecord, Any, str | None] | None:
    is_member_assign = False
    member_owner: str | None = None
    is_export_assign = False

    if node.type == "variable_declarator":
        value = node.child_by_field_name("value")
        name_node = node.child_by_field_name("name")
        if value is None or value.type not in JS_BOUND_VALUE_TYPES or name_node is None:
            return None
        if name_node.type not in config.identifier_types:
            return None
        name = _node_text(name_node, data).strip()
    elif node.type == "assignment_expression":
        value = node.child_by_field_name("right")
        left = node.child_by_field_name("left")
        if value is None or value.type not in JS_BOUND_VALUE_TYPES or left is None:
            return None
        if left.type in config.identifier_types:
            name = _node_text(left, data).strip()
        elif left.type == "member_expression":
            owner, prop_name, is_exp = _js_member_owner(left, data)
            if not prop_name:
                return None
            name = prop_name
            member_owner = owner
            is_export_assign = is_exp
            is_member_assign = not is_exp
        else:
            return None
    elif node.type == "export_statement":
        value = node.child_by_field_name("value")
        if value is None or value.type not in JS_BOUND_VALUE_TYPES:
            return None
        name = "default"
        is_export_assign = True
    elif node.type == "pair":
        value = node.child_by_field_name("value")
        key = node.child_by_field_name("key")
        if value is None or value.type not in JS_BOUND_VALUE_TYPES or key is None:
            return None
        if key.type not in {"property_identifier", "string"}:
            return None
        name = _strip_quotes(_node_text(key, data))
        is_export_assign = True
    else:
        return None

    if not name:
        return None
    internal_fn_name: str | None = None
    if value.type in ("function_expression", "generator_function"):
        fn_expr_name = value.child_by_field_name("name")
        if fn_expr_name is not None:
            internal_fn_name = _node_text(fn_expr_name, data).strip() or None

    if is_member_assign and member_owner:
        kind = "method"
        qname = ".".join((*containers, member_owner, name)) if containers else f"{member_owner}.{name}"
    elif caller_index is not None:
        kind = "nested"
        qname = f"{functions[caller_index].qualified_name}.{name}"
    elif in_anon_fn and not is_export_assign:
        kind = "nested"
        qname = name
    elif value.type == "arrow_function":
        kind = "arrow"
        qname = ".".join((*containers, name)) if containers else name
    else:
        kind = "method" if containers else "function"
        qname = ".".join((*containers, name)) if containers else name

    body_text, truncated = _extract_body(value, data)
    sig = _extract_signature(node, data, config.body_field, body_owner=value)
    record = FunctionRecord(
        name=name,
        qualified_name=qname,
        kind=kind,
        start_line=node.start_point[0] + 1,
        end_line=value.end_point[0] + 1,
        start_byte=value.start_byte, end_byte=value.end_byte,
        signature=sig,
        body_text=body_text,
        body_truncated=truncated,
        parent_index=caller_index,
    )
    return record, value, internal_fn_name


def _container_name(node: Any, data: bytes) -> str | None:
    if node.type == "impl_item":
        type_node = node.child_by_field_name("type")
        if type_node is None:
            return None
        raw = _node_text(type_node, data).strip()
        base = raw.split("<", 1)[0].strip()
        return base.split("::")[-1] if base else None
    name_node = node.child_by_field_name("name")
    if name_node is not None:
        text = _node_text(name_node, data).strip()
        return text or None
    for child in node.named_children:
        if child.type in ("type_identifier", "simple_identifier", "identifier", "constant", "name"):
            text = _node_text(child, data).strip()
            if text:
                return text
    return None


def _python_imports(node: Any, data: bytes) -> list[ImportRecord]:
    line = node.start_point[0] + 1
    results: list[ImportRecord] = []
    if node.type == "import_statement":
        for child in node.named_children:
            if child.type == "aliased_import":
                target = child.child_by_field_name("name")
                if target is not None:
                    results.append(ImportRecord(_node_text(target, data).strip(), "absolute", line))
            elif child.type == "dotted_name":
                results.append(ImportRecord(_node_text(child, data).strip(), "absolute", line))
        return results

    if node.type == "import_from_statement":
        has_star = any(ch.type == "wildcard_import" for ch in node.named_children)
        mod_node = node.child_by_field_name("module_name")
        if mod_node is None:
            return results
        if mod_node.type == "relative_import":
            prefix = ""
            dotted = ""
            for child in mod_node.named_children:
                if child.type == "import_prefix":
                    prefix = _node_text(child, data).strip()
                elif child.type == "dotted_name":
                    dotted = _node_text(child, data).strip()
            rel_kind = "wildcard" if has_star else "relative"
            if dotted:
                results.append(ImportRecord(f"{prefix}{dotted}", rel_kind, line))
            else:
                imported = _python_imported_names(node, data)
                if imported:
                    for item in imported:
                        results.append(ImportRecord(f"{prefix}{item}", rel_kind, line))
                elif prefix:
                    results.append(ImportRecord(prefix, rel_kind, line))
            return results
        mod_text = _node_text(mod_node, data).strip()
        if mod_text:
            results.append(ImportRecord(mod_text, "wildcard" if has_star else "absolute", line))
    return results


def _python_imported_names(node: Any, data: bytes) -> list[str]:
    names: list[str] = []
    for idx, child in enumerate(node.children):
        if node.field_name_for_child(idx) != "name":
            continue
        if child.type == "aliased_import":
            target = child.child_by_field_name("name")
            if target is not None:
                names.append(_node_text(target, data).strip())
        elif child.type == "dotted_name":
            names.append(_node_text(child, data).strip())
    return names


def _js_imports(node: Any, data: bytes) -> list[ImportRecord]:
    source = node.child_by_field_name("source")
    if source is None:
        return []
    raw = _strip_quotes(_node_text(source, data))
    if not raw:
        return []
    kind = "relative" if raw.startswith(".") else "absolute"
    return [ImportRecord(raw=raw, kind=kind, line=node.start_point[0] + 1)]


def _js_call_import(node: Any, data: bytes) -> ImportRecord | None:
    if node.type != "call_expression":
        return None
    fn = node.child_by_field_name("function")
    args = node.child_by_field_name("arguments")
    if fn is None or args is None:
        return None
    fn_text = _node_text(fn, data).strip()
    if fn_text not in ("require", "import"):
        return None
    for child in args.named_children:
        if child.type in ("string", "template_string"):
            raw = _strip_quotes(_node_text(child, data))
            if raw and "${" not in raw:
                kind = "relative" if raw.startswith(".") else "absolute"
                return ImportRecord(raw=raw, kind=kind, line=node.start_point[0] + 1)
        break
    return None


def _java_imports(node: Any, data: bytes) -> list[ImportRecord]:
    text = _node_text(node, data).strip().rstrip(";").strip()
    if text.startswith("import "):
        text = text[7:].strip()
    if text.startswith("static "):
        text = text[7:].strip()
    if not text:
        return []
    kind = "wildcard" if text.endswith(".*") else "absolute"
    return [ImportRecord(raw=text, kind=kind, line=node.start_point[0] + 1)]


def _go_imports(node: Any, data: bytes) -> list[ImportRecord]:
    path_node = node.child_by_field_name("path")
    if path_node is None:
        return []
    raw = _strip_quotes(_node_text(path_node, data))
    if not raw:
        return []
    kind = "relative" if raw.startswith(".") else "absolute"
    return [ImportRecord(raw=raw, kind=kind, line=node.start_point[0] + 1)]


def _c_includes(node: Any, data: bytes) -> list[ImportRecord]:
    path_node = node.child_by_field_name("path")
    if path_node is None:
        return []
    text = _node_text(path_node, data).strip()
    line = node.start_point[0] + 1
    if text.startswith('"') and text.endswith('"') and len(text) >= 2:
        return [ImportRecord(raw=text[1:-1], kind="include_quoted", line=line)]
    if text.startswith("<") and text.endswith(">") and len(text) >= 2:
        return [ImportRecord(raw=text[1:-1], kind="include_angle", line=line)]
    return []


def _expand_rust_use(node: Any, data: bytes, prefix: str) -> list[str]:
    paths: list[str] = []
    stack: list[tuple[Any, str]] = [(node, prefix)]
    while stack:
        cur, pref = stack.pop()
        ctype = cur.type
        if ctype == "scoped_use_list":
            path_part = cur.child_by_field_name("path")
            list_part = cur.child_by_field_name("list")
            next_pref = pref
            if path_part is not None:
                p_text = _node_text(path_part, data).strip()
                next_pref = f"{pref}::{p_text}" if pref else p_text
            if list_part is not None:
                children = list_part.named_children
                for idx in range(len(children) - 1, -1, -1):
                    stack.append((children[idx], next_pref))
        elif ctype == "use_as_clause":
            target = cur.child_by_field_name("path")
            if target is not None:
                stack.append((target, pref))
        elif ctype == "use_list":
            children = cur.named_children
            for idx in range(len(children) - 1, -1, -1):
                stack.append((children[idx], pref))
        else:
            leaf = _collapse_ws(_node_text(cur, data), MAX_SIGNATURE_CHARS).replace(" ", "")
            if leaf:
                if leaf == "self" and pref:
                    paths.append(pref)
                else:
                    paths.append(f"{pref}::{leaf}" if pref else leaf)
    return paths


def _rust_uses(node: Any, data: bytes) -> list[ImportRecord]:
    arg = node.child_by_field_name("argument")
    if arg is None:
        return []
    line = node.start_point[0] + 1
    records: list[ImportRecord] = []
    for raw in _expand_rust_use(arg, data, ""):
        if raw.endswith("::*"):
            kind = "wildcard"
        elif raw.startswith(("crate::", "super::", "self::")):
            kind = "relative"
        else:
            kind = "absolute"
        records.append(ImportRecord(raw=raw, kind=kind, line=line))
    return records


def _generic_imports(node: Any, data: bytes) -> list[ImportRecord]:
    text = _collapse_ws(_node_text(node, data), MAX_SIGNATURE_CHARS).rstrip(";").strip()
    for kw in ("using ", "use ", "import "):
        if text.startswith(kw):
            text = text[len(kw) :].strip()
    if not text:
        return []
    kind = "wildcard" if text.endswith("*") else "absolute"
    return [ImportRecord(raw=text, kind=kind, line=node.start_point[0] + 1)]


IMPORT_STRATEGIES: dict[str, Callable[[Any, bytes], list[ImportRecord]]] = {
    "python_import": _python_imports,
    "js_import": _js_imports,
    "java_import": _java_imports,
    "go_import": _go_imports,
    "c_include": _c_includes,
    "rust_use": _rust_uses,
    "generic_text": _generic_imports,
}


def _ruby_require_import(node: Any, data: bytes) -> ImportRecord | None:
    method = node.child_by_field_name("method")
    args = node.child_by_field_name("arguments")
    if method is None or args is None:
        return None
    mname = _node_text(method, data).strip()
    if mname not in ("require", "require_relative"):
        return None
    for child in args.named_children:
        if child.type == "string":
            raw = _strip_quotes(_node_text(child, data))
            if raw:
                kind = "relative" if mname == "require_relative" else "absolute"
                return ImportRecord(raw=raw, kind=kind, line=node.start_point[0] + 1)
    return None


def _leaf_from_callee(
    callee: Any,
    data: bytes,
    config: LanguageConfig,
) -> tuple[str, str | None, bool] | None:
    ctype = callee.type
    if ctype in config.identifier_types:
        name = _node_text(callee, data).strip()
        if ctype == "generic_name":
            name = name.split("<", 1)[0].strip()
        return (name, None, False) if name else None
    if ctype in config.member_types:
        member = callee.child_by_field_name(config.member_field)
        receiver = callee.child_by_field_name(config.receiver_field)
        if member is None:
            named = callee.named_children
            if not named:
                return None
            member = named[-1]
            receiver = named[0] if len(named) > 1 else None
        name = _node_text(member, data).strip().lstrip(".")
        if not name:
            return None
        qual = _collapse_ws(_node_text(receiver, data), MAX_QUALIFIER_CHARS) if receiver is not None else None
        return name, qual, True
    return None


def _callee_field_strategy(
    node: Any,
    data: bytes,
    config: LanguageConfig,
    field_name: str,
) -> tuple[str, str | None, bool] | None:
    if node.type == "new_expression":
        ctor = node.child_by_field_name("constructor")
        if ctor is None:
            return None
        return _leaf_from_callee(ctor, data, config)
    if node.type == "object_creation_expression":
        tnode = node.child_by_field_name("type")
        if tnode is None:
            named = node.named_children
            tnode = named[0] if named else None
        if tnode is None:
            return None
        raw = _node_text(tnode, data).strip().split("<", 1)[0].strip()
        short = raw.split("\\")[-1].split(".")[-1]
        return (short, None, False) if short else None
    if node.type in ("member_call_expression", "scoped_call_expression"):
        name_node = node.child_by_field_name("name")
        obj = node.child_by_field_name("object") or node.child_by_field_name("scope")
        if name_node is None:
            return None
        name = _node_text(name_node, data).strip()
        qual = _collapse_ws(_node_text(obj, data), MAX_QUALIFIER_CHARS) if obj is not None else None
        return (name, qual, True) if name else None
    callee = node.child_by_field_name(field_name)
    if callee is None:
        return None
    if config.name == "ruby":
        recv = node.child_by_field_name("receiver")
        name = _node_text(callee, data).strip()
        if not name:
            return None
        if recv is not None:
            return name, _collapse_ws(_node_text(recv, data), MAX_QUALIFIER_CHARS), True
        return name, None, False
    return _leaf_from_callee(callee, data, config)


def _java_call_strategy(
    node: Any,
    data: bytes,
    config: LanguageConfig,
) -> tuple[str, str | None, bool] | None:
    if node.type == "method_invocation":
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return None
        name = _node_text(name_node, data).strip()
        if not name:
            return None
        obj = node.child_by_field_name("object")
        if obj is not None:
            return name, _collapse_ws(_node_text(obj, data), MAX_QUALIFIER_CHARS), True
        return name, None, False
    if node.type == "object_creation_expression":
        tnode = node.child_by_field_name("type")
        if tnode is None:
            return None
        raw = _node_text(tnode, data).strip().split("<", 1)[0].strip()
        short = raw.split(".")[-1]
        return (short, None, False) if short else None
    return None


def _cpp_call_strategy(
    node: Any,
    data: bytes,
    config: LanguageConfig,
) -> tuple[str, str | None, bool] | None:
    callee = node.child_by_field_name("function")
    if callee is None:
        return None
    if callee.type == "template_function":
        name_node = callee.child_by_field_name("name")
        if name_node is None:
            return None
        callee = name_node
    if callee.type == "qualified_identifier":
        name, qualifier = _cpp_qualified_name(callee, data)
        return (name, qualifier, True) if name else None
    return _leaf_from_callee(callee, data, config)


def _rust_call_strategy(
    node: Any,
    data: bytes,
    config: LanguageConfig,
) -> tuple[str, str | None, bool] | None:
    callee = node.child_by_field_name("function")
    if callee is None:
        return None
    if callee.type == "generic_function":
        inner = callee.child_by_field_name("function")
        if inner is None:
            return None
        callee = inner
    if callee.type == "scoped_identifier":
        name_node = callee.child_by_field_name("name")
        path_node = callee.child_by_field_name("path")
        if name_node is None:
            return None
        name = _node_text(name_node, data).strip()
        qual = _collapse_ws(_node_text(path_node, data), MAX_QUALIFIER_CHARS) if path_node is not None else None
        return (name, qual, True) if name else None
    return _leaf_from_callee(callee, data, config)


def _first_child_call_strategy(
    node: Any,
    data: bytes,
    config: LanguageConfig,
) -> tuple[str, str | None, bool] | None:
    if not node.named_children:
        return None
    target = node.named_children[0]
    return _leaf_from_callee(target, data, config)


def _java_arity(node: Any, *, declaration: bool) -> int | None:
    items = node.child_by_field_name("parameters" if declaration else "arguments")
    if items is None or items.has_error:
        return None
    children = [child for child in items.named_children if not child.is_extra]
    if declaration:
        if any(child.type not in {"formal_parameter", "receiver_parameter"} for child in children):
            # Variadic or unfamiliar constructs need richer applicability analysis.
            return None
        return sum(child.type == "formal_parameter" for child in children)
    return len(children)


def _extract_call(
    node: Any,
    data: bytes,
    config: LanguageConfig,
    caller_index: int | None,
) -> CallRecord | None:
    strategy = config.callee_strategy
    if strategy.startswith("callee_field:"):
        result = _callee_field_strategy(node, data, config, strategy.split(":", 1)[1])
    elif strategy == "java_call":
        result = _java_call_strategy(node, data, config)
    elif strategy == "cpp_call":
        result = _cpp_call_strategy(node, data, config)
    elif strategy == "rust_call":
        result = _rust_call_strategy(node, data, config)
    elif strategy == "first_child_call":
        result = _first_child_call_strategy(node, data, config)
    else:
        result = None

    if result is None:
        return None
    callee_name, qualifier, is_member = result
    if not callee_name or callee_name in config.ignore_callee_names:
        return None
    if node.type in ("object_creation_expression", "new_expression"):
        call_kind = "new"
    elif strategy == "cpp_call" and node.child_by_field_name("function").type == "qualified_identifier":
        call_kind = "qualified"
    elif is_member:
        call_kind = "member"
    else:
        call_kind = "call"
    return CallRecord(
        callee_name=callee_name,
        qualifier=qualifier,
        is_member=is_member,
        line=node.start_point[0] + 1,
        caller_index=caller_index,
        call_kind=call_kind,
        argument_count=_java_arity(node, declaration=False) if config.name == "java" else None,
    )


PRIMITIVE_OR_PLACEHOLDER_TYPES = frozenset(
    {
        "var",
        "auto",
        "val",
        "let",
        "const",
        "any",
        "unknown",
        "never",
        "void",
        "null",
        "nil",
        "None",
        "undefined",
        "object",
        "int",
        "long",
        "short",
        "byte",
        "float",
        "double",
        "boolean",
        "bool",
        "char",
        "string",
        "str",
        "bytes",
        "number",
        "bigint",
        "symbol",
        "int8",
        "int16",
        "int32",
        "int64",
        "uint",
        "uint8",
        "uint16",
        "uint32",
        "uint64",
        "uintptr",
        "float32",
        "float64",
        "complex64",
        "complex128",
        "rune",
        "error",
        "i8",
        "i16",
        "i32",
        "i64",
        "i128",
        "isize",
        "u8",
        "u16",
        "u32",
        "u64",
        "u128",
        "usize",
        "f32",
        "f64",
        "Self",
        "self",
        "cls",
        "super",
        "this",
    }
)

TYPE_LEADING_MODIFIERS = (
    "const ",
    "volatile ",
    "mut ",
    "ref ",
    "final ",
    "readonly ",
    "static ",
    "public ",
    "private ",
    "protected ",
    "struct ",
    "class ",
    "enum ",
    "typename ",
    "unsigned ",
    "signed ",
    "in ",
    "out ",
    "chan ",
)

SELF_RECEIVER_NAMES = frozenset({"self", "this", "cls", "super"})


def _extract_type_and_pkg(raw: str) -> tuple[str | None, str | None]:
    text = raw.strip()
    if not text or any(ch in text for ch in ("\n", ";", "{", "}", "(")):
        return None, None
    if text.startswith(":"):
        text = text[1:].strip()
    if "|" in text:
        parts = [p.strip() for p in text.split("|")]
        non_null = [p for p in parts if p and p not in ("None", "null", "undefined", "nil")]
        if not non_null:
            return None, None
        text = non_null[0]
    changed = True
    while changed:
        changed = False
        text = text.strip()
        for mod in TYPE_LEADING_MODIFIERS:
            if text.startswith(mod):
                text = text[len(mod) :].strip()
                changed = True
        while text.startswith(("*", "&", "[]", "...")):
            if text.startswith("..."):
                text = text[3:].strip()
            elif text.startswith("[]"):
                text = text[2:].strip()
            else:
                text = text[1:].strip()
            changed = True
        while text.endswith(("*", "&", "?", "!", "[]")):
            if text.endswith("[]"):
                text = text[:-2].strip()
            else:
                text = text[:-1].strip()
            changed = True
    if text.startswith(("Optional[", "Annotated[")) and text.endswith("]"):
        inner = text.split("[", 1)[1][:-1].split(",", 1)[0].strip()
        return _extract_type_and_pkg(inner)
    if "<" in text:
        text = text.split("<", 1)[0].strip()
    if "[" in text:
        text = text.split("[", 1)[0].strip()
    text = text.rstrip("*&?!").strip()
    if not text:
        return None, None
    pkg: str | None = None
    if "::" in text:
        pkg_part, short = text.rsplit("::", 1)
        pkg = pkg_part.strip() or None
    elif "." in text:
        pkg_part, short = text.rsplit(".", 1)
        pkg = pkg_part.strip() or None
    elif "\\" in text:
        pkg_part, short = text.rsplit("\\", 1)
        pkg = pkg_part.strip() or None
    else:
        short = text
    short = short.strip()
    if not short or short in PRIMITIVE_OR_PLACEHOLDER_TYPES:
        return None, None
    if not short.isidentifier():
        return None, None
    return short, pkg


def _normalize_type_text(raw: str) -> str | None:
    tname, _pkg = _extract_type_and_pkg(raw)
    return tname


def _extract_new_type_and_pkg(node: Any, data: bytes, lang: str) -> tuple[str | None, str | None]:
    cur = node
    steps = 0
    while cur is not None and steps < 8:
        steps += 1
        ctype = cur.type
        if ctype in ("parenthesized_expression", "expression"):
            named = cur.named_children
            cur = named[0] if named else None
            continue
        if ctype == "unary_expression" and lang == "go":
            operand = cur.child_by_field_name("operand")
            cur = operand if operand is not None else (cur.named_children[0] if cur.named_children else None)
            continue
        if ctype == "object_creation_expression":
            tnode = cur.child_by_field_name("type")
            if tnode is None and cur.named_children:
                tnode = cur.named_children[0]
            return _extract_type_and_pkg(_node_text(tnode, data)) if tnode is not None else (None, None)
        if ctype == "new_expression":
            tnode = cur.child_by_field_name("constructor") or cur.child_by_field_name("type")
            return _extract_type_and_pkg(_node_text(tnode, data)) if tnode is not None else (None, None)
        if ctype == "composite_literal" and lang == "go":
            tnode = cur.child_by_field_name("type")
            return _extract_type_and_pkg(_node_text(tnode, data)) if tnode is not None else (None, None)
        if ctype == "call_expression" and lang == "go":
            fn = cur.child_by_field_name("function")
            args = cur.child_by_field_name("arguments")
            if fn is not None and _node_text(fn, data).strip() == "new" and args is not None:
                if args.named_children:
                    return _extract_type_and_pkg(_node_text(args.named_children[0], data))
            return None, None
        if ctype == "call" and lang == "python":
            fn = cur.child_by_field_name("function")
            if fn is not None:
                raw = _node_text(fn, data).strip()
                leaf = raw.rsplit(".", 1)[-1].strip()
                if leaf and leaf[0].isupper():
                    return _extract_type_and_pkg(raw)
            return None, None
        if ctype == "struct_expression" and lang == "rust":
            nnode = cur.child_by_field_name("name")
            return _extract_type_and_pkg(_node_text(nnode, data)) if nnode is not None else (None, None)
        if ctype == "identifier" and lang == "rust":
            raw = _node_text(cur, data).strip()
            if raw and raw[0].isupper():
                return _extract_type_and_pkg(raw)
            return None, None
        if ctype == "call_expression" and lang == "rust":
            fn = cur.child_by_field_name("function")
            if fn is not None and fn.type == "scoped_identifier":
                pnode = fn.child_by_field_name("path")
                if pnode is not None:
                    raw = _node_text(pnode, data).strip()
                    short = raw.rsplit("::", 1)[-1].strip()
                    if short and short[0].isupper():
                        return _extract_type_and_pkg(raw)
            return None, None
        if ctype == "call_expression" and lang == "kotlin":
            if cur.named_children:
                raw = _node_text(cur.named_children[0], data).strip()
                head = raw.rsplit(".", 1)[-1]
                if head and head[0].isupper():
                    return _extract_type_and_pkg(raw)
            return None, None
        if ctype in ("cast_expression", "as_expression"):
            tnode = cur.child_by_field_name("type")
            return _extract_type_and_pkg(_node_text(tnode, data)) if tnode is not None else (None, None)
        return None, None
    return None, None


def _extract_new_type(node: Any, data: bytes, lang: str) -> str | None:
    tname, _pkg = _extract_new_type_and_pkg(node, data, lang)
    return tname


def _go_receiver_info(node: Any, data: bytes) -> tuple[str | None, str | None]:
    recv = node.child_by_field_name("receiver")
    if recv is None:
        return None, None
    var_name: str | None = None
    type_name: str | None = None
    for child in recv.named_children:
        if child.type == "parameter_declaration":
            nnode = child.child_by_field_name("name")
            if nnode is not None:
                var_name = _node_text(nnode, data).strip() or None
            tnode = child.child_by_field_name("type")
            if tnode is not None:
                type_name = _normalize_type_text(_node_text(tnode, data))
            break
    if type_name is None:
        type_name = _go_receiver_type(node, data)
    return var_name, type_name


def _extract_package_name(root: Any, data: bytes, config: LanguageConfig) -> str | None:
    lang = config.name
    if lang not in ("go", "java", "kotlin", "csharp"):
        return None
    for child in root.named_children:
        ctype = child.type
        if lang == "go" and ctype == "package_clause":
            for sub in child.named_children:
                if sub.type == "package_identifier":
                    text = _node_text(sub, data).strip()
                    return text or None
        elif lang == "java" and ctype == "package_declaration":
            for sub in child.named_children:
                if sub.type in ("scoped_identifier", "identifier"):
                    text = _collapse_ws(_node_text(sub, data), MAX_SIGNATURE_CHARS).replace(" ", "")
                    return text or None
        elif lang == "kotlin" and ctype == "package_header":
            for sub in child.named_children:
                if sub.type in ("identifier", "simple_identifier"):
                    text = _collapse_ws(_node_text(sub, data), MAX_SIGNATURE_CHARS).replace(" ", "")
                    return text or None
        elif lang == "csharp" and ctype in ("namespace_declaration", "file_scoped_namespace_declaration"):
            nnode = child.child_by_field_name("name")
            if nnode is not None:
                text = _collapse_ws(_node_text(nnode, data), MAX_SIGNATURE_CHARS).replace(" ", "")
                return text or None
    return None


def _cpp_var_name(decl: Any, data: bytes) -> str | None:
    cur = decl
    steps = 0
    while cur is not None and steps < 16:
        steps += 1
        ctype = cur.type
        if ctype in ("identifier", "field_identifier"):
            return _node_text(cur, data).strip() or None
        inner = cur.child_by_field_name("declarator")
        if inner is not None:
            cur = inner
            continue
        found = None
        for ch in cur.named_children:
            if ch.type in ("identifier", "field_identifier") or "declarator" in ch.type:
                found = ch
                break
        cur = found
    return None


def _record_var_type(
    vname: str,
    tname: str | None,
    tpkg: str | None,
    target: dict[str, str],
    pkg_target: dict[str, str] | None = None,
) -> None:
    if vname and tname:
        target[vname] = tname
        if pkg_target is not None and tpkg:
            pkg_target[vname] = tpkg


def _extract_binding_from_node(
    node: Any,
    data: bytes,
    lang: str,
    target: dict[str, str],
    pkg_target: dict[str, str] | None = None,
) -> None:
    ntype = node.type

    if lang == "java":
        if ntype in ("formal_parameter", "spread_parameter", "catch_formal_parameter", "enhanced_for_statement"):
            tnode = node.child_by_field_name("type")
            nnode = node.child_by_field_name("name")
            if tnode is not None and nnode is not None:
                tname, tpkg = _extract_type_and_pkg(_node_text(tnode, data))
                vname = _node_text(nnode, data).strip()
                _record_var_type(vname, tname, tpkg, target, pkg_target)
            return
        if ntype in ("local_variable_declaration", "field_declaration"):
            tnode = node.child_by_field_name("type")
            decl_type, decl_pkg = _extract_type_and_pkg(_node_text(tnode, data)) if tnode is not None else (None, None)
            for child in node.named_children:
                if child.type == "variable_declarator":
                    nnode = child.child_by_field_name("name")
                    if nnode is None:
                        continue
                    vname = _node_text(nnode, data).strip()
                    if not vname:
                        continue
                    vtype, vpkg = decl_type, decl_pkg
                    if vtype is None:
                        vnode = child.child_by_field_name("value")
                        if vnode is not None:
                            vtype, vpkg = _extract_new_type_and_pkg(vnode, data, lang)
                    _record_var_type(vname, vtype, vpkg, target, pkg_target)
            return
        if ntype == "assignment_expression":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if left is not None and right is not None:
                vtype, vpkg = _extract_new_type_and_pkg(right, data, lang)
                if vtype:
                    if left.type == "identifier":
                        _record_var_type(_node_text(left, data).strip(), vtype, vpkg, target, pkg_target)
                    elif left.type == "field_access":
                        obj = left.child_by_field_name("object")
                        fld = left.child_by_field_name("field")
                        if obj is not None and fld is not None and _node_text(obj, data).strip() == "this":
                            _record_var_type(_node_text(fld, data).strip(), vtype, vpkg, target, pkg_target)
            return

    elif lang == "go":
        if ntype in ("parameter_declaration", "variadic_parameter_declaration", "field_declaration"):
            tnode = node.child_by_field_name("type")
            tname, tpkg = _extract_type_and_pkg(_node_text(tnode, data)) if tnode is not None else (None, None)
            if tname:
                for idx, child in enumerate(node.children):
                    if node.field_name_for_child(idx) == "name":
                        vname = _node_text(child, data).strip()
                        _record_var_type(vname, tname, tpkg, target, pkg_target)
            return
        if ntype == "var_spec":
            tnode = node.child_by_field_name("type")
            tname, tpkg = _extract_type_and_pkg(_node_text(tnode, data)) if tnode is not None else (None, None)
            names: list[str] = []
            val_node: Any = None
            for idx, child in enumerate(node.children):
                fname = node.field_name_for_child(idx)
                if fname == "name":
                    names.append(_node_text(child, data).strip())
                elif fname == "value":
                    val_node = child
            if tname:
                for vname in names:
                    _record_var_type(vname, tname, tpkg, target, pkg_target)
            elif val_node is not None:
                vals = val_node.named_children if val_node.type == "expression_list" else [val_node]
                for vname, rhs in zip(names, vals):
                    vtype, vpkg = _extract_new_type_and_pkg(rhs, data, lang)
                    _record_var_type(vname, vtype, vpkg, target, pkg_target)
            return
        if ntype in ("short_var_declaration", "assignment_statement"):
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if left is not None and right is not None:
                litems = left.named_children if left.type == "expression_list" else [left]
                ritems = right.named_children if right.type == "expression_list" else [right]
                for lhs, rhs in zip(litems, ritems):
                    if lhs.type == "identifier":
                        vtype, vpkg = _extract_new_type_and_pkg(rhs, data, lang)
                        _record_var_type(_node_text(lhs, data).strip(), vtype, vpkg, target, pkg_target)
            return

    elif lang == "python":
        if ntype in ("typed_parameter", "typed_default_parameter"):
            tnode = node.child_by_field_name("type")
            nnode = node.child_by_field_name("name")
            if nnode is None:
                for ch in node.named_children:
                    if ch.type == "identifier":
                        nnode = ch
                        break
            if tnode is not None and nnode is not None:
                tname, tpkg = _extract_type_and_pkg(_node_text(tnode, data))
                vname = _node_text(nnode, data).strip()
                _record_var_type(vname, tname, tpkg, target, pkg_target)
            return
        if ntype == "assignment":
            left = node.child_by_field_name("left")
            tnode = node.child_by_field_name("type")
            right = node.child_by_field_name("right")
            if left is None or left.type != "identifier":
                return
            vname = _node_text(left, data).strip()
            if not vname:
                return
            vtype, vpkg = _extract_type_and_pkg(_node_text(tnode, data)) if tnode is not None else (None, None)
            if vtype is None and right is not None:
                vtype, vpkg = _extract_new_type_and_pkg(right, data, lang)
            _record_var_type(vname, vtype, vpkg, target, pkg_target)
            return

    elif lang in ("javascript", "typescript", "tsx"):
        if ntype in ("required_parameter", "optional_parameter"):
            pnode = node.child_by_field_name("pattern")
            tnode = node.child_by_field_name("type")
            if pnode is not None and pnode.type == "identifier" and tnode is not None:
                tname, tpkg = _extract_type_and_pkg(_node_text(tnode, data))
                vname = _node_text(pnode, data).strip()
                _record_var_type(vname, tname, tpkg, target, pkg_target)
            return
        if ntype in ("variable_declarator", "public_field_definition", "field_definition"):
            nnode = node.child_by_field_name("name")
            tnode = node.child_by_field_name("type")
            vnode = node.child_by_field_name("value")
            if nnode is None or nnode.type not in ("identifier", "property_identifier", "private_property_identifier"):
                return
            vname = _node_text(nnode, data).strip()
            if not vname:
                return
            vtype, vpkg = _extract_type_and_pkg(_node_text(tnode, data)) if tnode is not None else (None, None)
            if vtype is None and vnode is not None:
                vtype, vpkg = _extract_new_type_and_pkg(vnode, data, lang)
            _record_var_type(vname, vtype, vpkg, target, pkg_target)
            return
        if ntype == "assignment_expression":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if left is not None and right is not None and left.type == "identifier":
                vtype, vpkg = _extract_new_type_and_pkg(right, data, lang)
                _record_var_type(_node_text(left, data).strip(), vtype, vpkg, target, pkg_target)
            return

    elif lang in ("cpp", "c"):
        if ntype in ("parameter_declaration", "declaration", "field_declaration"):
            tnode = node.child_by_field_name("type")
            decl_type, decl_pkg = _extract_type_and_pkg(_node_text(tnode, data)) if tnode is not None else (None, None)
            for idx, child in enumerate(node.children):
                if node.field_name_for_child(idx) != "declarator":
                    continue
                vname = _cpp_var_name(child, data)
                if not vname:
                    continue
                vtype, vpkg = decl_type, decl_pkg
                if vtype is None and child.type == "init_declarator":
                    val = child.child_by_field_name("value")
                    if val is not None:
                        vtype, vpkg = _extract_new_type_and_pkg(val, data, lang)
                _record_var_type(vname, vtype, vpkg, target, pkg_target)
            return

    elif lang == "rust":
        if ntype == "parameter":
            pnode = node.child_by_field_name("pattern")
            tnode = node.child_by_field_name("type")
            if pnode is not None and pnode.type == "identifier" and tnode is not None:
                tname, tpkg = _extract_type_and_pkg(_node_text(tnode, data))
                vname = _node_text(pnode, data).strip()
                _record_var_type(vname, tname, tpkg, target, pkg_target)
            return
        if ntype == "field_declaration":
            nnode = node.child_by_field_name("name")
            tnode = node.child_by_field_name("type")
            if nnode is not None and tnode is not None:
                tname, tpkg = _extract_type_and_pkg(_node_text(tnode, data))
                vname = _node_text(nnode, data).strip()
                _record_var_type(vname, tname, tpkg, target, pkg_target)
            return
        if ntype == "let_declaration":
            pnode = node.child_by_field_name("pattern")
            tnode = node.child_by_field_name("type")
            vnode = node.child_by_field_name("value")
            if pnode is None or pnode.type != "identifier":
                return
            vname = _node_text(pnode, data).strip()
            vtype, vpkg = _extract_type_and_pkg(_node_text(tnode, data)) if tnode is not None else (None, None)
            if vtype is None and vnode is not None:
                vtype, vpkg = _extract_new_type_and_pkg(vnode, data, lang)
            _record_var_type(vname, vtype, vpkg, target, pkg_target)
            return

    elif lang == "kotlin":
        if ntype in ("parameter", "class_parameter", "variable_declaration"):
            vname: str | None = None
            tname: str | None = None
            for ch in node.named_children:
                if ch.type in ("simple_identifier", "identifier") and vname is None:
                    vname = _node_text(ch, data).strip()
                elif ch.type in ("user_type", "nullable_type"):
                    tname = _normalize_type_text(_node_text(ch, data))
            if vname and tname:
                target[vname] = tname
            return
        if ntype == "property_declaration":
            vdecl = None
            rhs = None
            for ch in node.named_children:
                if ch.type == "variable_declaration":
                    vdecl = ch
                elif ch.type == "call_expression":
                    rhs = ch
            if vdecl is not None:
                before = len(target)
                _extract_binding_from_node(vdecl, data, lang, target)
                if len(target) == before and rhs is not None:
                    for ch in vdecl.named_children:
                        if ch.type in ("simple_identifier", "identifier"):
                            vtype = _extract_new_type(rhs, data, lang)
                            if vtype:
                                target[_node_text(ch, data).strip()] = vtype
                            break
            return

    elif lang == "csharp":
        if ntype == "parameter":
            tnode = node.child_by_field_name("type")
            nnode = node.child_by_field_name("name")
            if tnode is not None and nnode is not None:
                tname = _normalize_type_text(_node_text(tnode, data))
                vname = _node_text(nnode, data).strip()
                if tname and vname:
                    target[vname] = tname
            return
        if ntype == "variable_declaration":
            tnode = node.child_by_field_name("type")
            decl_type = _normalize_type_text(_node_text(tnode, data)) if tnode is not None else None
            for ch in node.named_children:
                if ch.type == "variable_declarator":
                    nnode = ch.child_by_field_name("name")
                    if nnode is None:
                        for sub in ch.named_children:
                            if sub.type == "identifier":
                                nnode = sub
                                break
                    if nnode is None:
                        continue
                    vname = _node_text(nnode, data).strip()
                    vtype = decl_type
                    if vtype is None:
                        for sub in ch.named_children:
                            if sub.type == "equals_value_clause" and sub.named_children:
                                vtype = _extract_new_type(sub.named_children[0], data, lang)
                            elif sub.type == "object_creation_expression":
                                vtype = _extract_new_type(sub, data, lang)
                    if vname and vtype:
                        target[vname] = vtype
            return
        if ntype == "property_declaration":
            tnode = node.child_by_field_name("type")
            nnode = node.child_by_field_name("name")
            if tnode is not None and nnode is not None:
                tname = _normalize_type_text(_node_text(tnode, data))
                vname = _node_text(nnode, data).strip()
                if tname and vname:
                    target[vname] = tname
            return
        if ntype == "assignment_expression":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if left is not None and right is not None and left.type == "identifier":
                vtype = _extract_new_type(right, data, lang)
                if vtype:
                    target[_node_text(left, data).strip()] = vtype
            return

    elif lang == "php":
        if ntype == "simple_parameter":
            tnode = node.child_by_field_name("type")
            nnode = node.child_by_field_name("name")
            if tnode is not None and nnode is not None:
                tname = _normalize_type_text(_node_text(tnode, data))
                vname = _node_text(nnode, data).strip()
                if tname and vname:
                    target[vname] = tname
            return
        if ntype == "assignment_expression":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if left is not None and right is not None and left.type == "variable_name":
                vtype = _extract_new_type(right, data, lang)
                if vtype:
                    target[_node_text(left, data).strip()] = vtype
            return


def _collect_file_class_fields(
    root: Any,
    data: bytes,
    config: LanguageConfig,
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    lang = config.name
    fields_by_class: dict[str, dict[str, str]] = {}
    field_pkgs_by_class: dict[str, dict[str, str]] = {}
    cls_types = set(config.class_types)
    fn_types = set(config.function_types)

    stack: list[tuple[Any, str | None, bool]] = [(root, None, False)]
    while stack:
        node, cur_cls, in_fn = stack.pop()
        ntype = node.type

        if lang == "go" and ntype == "type_spec":
            nnode = node.child_by_field_name("name")
            tnode = node.child_by_field_name("type")
            if nnode is not None and tnode is not None and tnode.type == "struct_type":
                sname = _node_text(nnode, data).strip()
                if sname:
                    fmap = fields_by_class.setdefault(sname, {})
                    pmap = field_pkgs_by_class.setdefault(sname, {})
                    flist = tnode.child_by_field_name("field_declaration_list")
                    if flist is None:
                        for ch in tnode.named_children:
                            if ch.type == "field_declaration_list":
                                flist = ch
                                break
                    if flist is not None:
                        for fnode in flist.named_children:
                            if fnode.type == "field_declaration":
                                _extract_binding_from_node(fnode, data, lang, fmap, pmap)
            continue

        if lang == "rust" and ntype == "struct_item":
            nnode = node.child_by_field_name("name")
            bnode = node.child_by_field_name("body")
            if nnode is not None and bnode is not None:
                sname = _node_text(nnode, data).strip()
                if sname:
                    fmap = fields_by_class.setdefault(sname, {})
                    pmap = field_pkgs_by_class.setdefault(sname, {})
                    for fnode in bnode.named_children:
                        if fnode.type == "field_declaration":
                            _extract_binding_from_node(fnode, data, lang, fmap, pmap)
            continue

        if ntype in cls_types:
            cname = _container_name(node, data)
            next_cls = cname if cname else cur_cls
            if next_cls:
                fmap = fields_by_class.setdefault(next_cls, {})
                pmap = field_pkgs_by_class.setdefault(next_cls, {})
                if lang == "java" and ntype == "record_declaration":
                    params = node.child_by_field_name("parameters")
                    if params is not None:
                        for ch in params.named_children:
                            _extract_binding_from_node(ch, data, lang, fmap, pmap)
                elif lang == "kotlin":
                    for ch in node.named_children:
                        if ch.type == "primary_constructor":
                            for cp in ch.named_children:
                                _extract_binding_from_node(cp, data, lang, fmap, pmap)
            children = node.named_children
            for idx in range(len(children) - 1, -1, -1):
                stack.append((children[idx], next_cls, False))
            continue

        if ntype in fn_types:
            if cur_cls and lang == "python":
                nnode = node.child_by_field_name("name")
                if nnode is not None and _node_text(nnode, data).strip() == "__init__":
                    init_params: dict[str, str] = {}
                    init_pkgs: dict[str, str] = {}
                    pnode = node.child_by_field_name("parameters")
                    if pnode is not None:
                        for ch in pnode.named_children:
                            _extract_binding_from_node(ch, data, lang, init_params, init_pkgs)
                    fmap = fields_by_class.setdefault(cur_cls, {})
                    pmap = field_pkgs_by_class.setdefault(cur_cls, {})
                    bnode = node.child_by_field_name("body")
                    if bnode is not None:
                        bstack = [bnode]
                        while bstack:
                            bn = bstack.pop()
                            if bn.type in fn_types or bn.type in cls_types:
                                continue
                            if bn.type == "assignment":
                                left = bn.child_by_field_name("left")
                                right = bn.child_by_field_name("right")
                                tnode = bn.child_by_field_name("type")
                                if left is not None and left.type == "attribute":
                                    obj = left.child_by_field_name("object")
                                    attr = left.child_by_field_name("attribute")
                                    if obj is not None and attr is not None and _node_text(obj, data).strip() == "self":
                                        aname = _node_text(attr, data).strip()
                                        atype, apkg = _extract_type_and_pkg(_node_text(tnode, data)) if tnode is not None else (None, None)
                                        if atype is None and right is not None:
                                            if right.type == "identifier":
                                                rname = _node_text(right, data).strip()
                                                atype = init_params.get(rname)
                                                apkg = init_pkgs.get(rname)
                                            else:
                                                atype, apkg = _extract_new_type_and_pkg(right, data, lang)
                                        _record_var_type(aname, atype, apkg, fmap, pmap)
                            bch = bn.named_children
                            for bi in range(len(bch) - 1, -1, -1):
                                bstack.append(bch[bi])
            elif cur_cls and lang in JS_LANGUAGES:
                nnode = node.child_by_field_name("name")
                if nnode is not None and _node_text(nnode, data).strip() == "constructor":
                    ctor_params: dict[str, str] = {}
                    ctor_pkgs: dict[str, str] = {}
                    pnode = node.child_by_field_name("parameters")
                    if pnode is not None:
                        for ch in pnode.named_children:
                            _extract_binding_from_node(ch, data, lang, ctor_params, ctor_pkgs)
                    fmap = fields_by_class.setdefault(cur_cls, {})
                    pmap = field_pkgs_by_class.setdefault(cur_cls, {})
                    bnode = node.child_by_field_name("body")
                    if bnode is not None:
                        bstack = [bnode]
                        while bstack:
                            bn = bstack.pop()
                            if bn.type in fn_types or bn.type in cls_types:
                                continue
                            if bn.type == "assignment_expression":
                                left = bn.child_by_field_name("left")
                                right = bn.child_by_field_name("right")
                                if left is not None and right is not None and left.type == "member_expression":
                                    obj = left.child_by_field_name("object")
                                    prop = left.child_by_field_name("property")
                                    if obj is not None and prop is not None and _node_text(obj, data).strip() == "this":
                                        aname = _node_text(prop, data).strip()
                                        if right.type == "identifier":
                                            rname = _node_text(right, data).strip()
                                            atype = ctor_params.get(rname)
                                            apkg = ctor_pkgs.get(rname)
                                        else:
                                            atype, apkg = _extract_new_type_and_pkg(right, data, lang)
                                        _record_var_type(aname, atype, apkg, fmap, pmap)
                            bch = bn.named_children
                            for bi in range(len(bch) - 1, -1, -1):
                                bstack.append(bch[bi])
            continue

        if cur_cls and not in_fn:
            fmap = fields_by_class.setdefault(cur_cls, {})
            pmap = field_pkgs_by_class.setdefault(cur_cls, {})
            if lang == "java" and ntype == "field_declaration":
                _extract_binding_from_node(node, data, lang, fmap, pmap)
                continue
            if lang == "python" and ntype == "assignment":
                _extract_binding_from_node(node, data, lang, fmap, pmap)
                continue
            if lang in JS_LANGUAGES and ntype in ("public_field_definition", "field_definition"):
                _extract_binding_from_node(node, data, lang, fmap, pmap)
                continue
            if lang in ("cpp", "c") and ntype == "field_declaration":
                _extract_binding_from_node(node, data, lang, fmap, pmap)
                continue
            if lang == "kotlin" and ntype == "property_declaration":
                _extract_binding_from_node(node, data, lang, fmap, pmap)
                continue
            if lang == "csharp" and ntype in ("field_declaration", "property_declaration"):
                if ntype == "field_declaration":
                    for ch in node.named_children:
                        if ch.type == "variable_declaration":
                            _extract_binding_from_node(ch, data, lang, fmap, pmap)
                else:
                    _extract_binding_from_node(node, data, lang, fmap, pmap)
                continue

        children = node.named_children
        for idx in range(len(children) - 1, -1, -1):
            stack.append((children[idx], cur_cls, in_fn))

    return fields_by_class, field_pkgs_by_class


def _collect_function_var_types(
    fn_node: Any,
    data: bytes,
    config: LanguageConfig,
) -> tuple[dict[str, str], dict[str, str]]:
    lang = config.name
    fn_types = set(config.function_types)
    cls_types = set(config.class_types)
    var_types: dict[str, str] = {}
    var_pkgs: dict[str, str] = {}

    if lang == "cpp" or lang == "c":
        decl = fn_node.child_by_field_name("declarator")
        if decl is not None:
            pstack = [decl]
            while pstack:
                cur = pstack.pop()
                if cur.type == "parameter_declaration":
                    _extract_binding_from_node(cur, data, lang, var_types, var_pkgs)
                    continue
                ch = cur.named_children
                for i in range(len(ch) - 1, -1, -1):
                    pstack.append(ch[i])
    else:
        params = fn_node.child_by_field_name("parameters")
        if params is None and lang == "kotlin":
            for ch in fn_node.named_children:
                if ch.type == "function_value_parameters":
                    params = ch
                    break
        if params is not None:
            pstack = [params]
            while pstack:
                cur = pstack.pop()
                _extract_binding_from_node(cur, data, lang, var_types, var_pkgs)
                ch = cur.named_children
                for i in range(len(ch) - 1, -1, -1):
                    pstack.append(ch[i])

    body = fn_node.child_by_field_name(config.body_field)
    if body is None and lang == "kotlin":
        for ch in fn_node.named_children:
            if ch.type == "function_body":
                body = ch
                break
    if body is None:
        return var_types, var_pkgs

    bstack: list[Any] = [body]
    while bstack:
        cur = bstack.pop()
        ctype = cur.type
        if cur is not body and (ctype in fn_types or ctype in cls_types):
            continue
        _extract_binding_from_node(cur, data, lang, var_types, var_pkgs)
        ch = cur.named_children
        for i in range(len(ch) - 1, -1, -1):
            bstack.append(ch[i])

    return var_types, var_pkgs


def _classify_member_receiver(
    qualifier: str | None,
    enclosing_class: str | None,
    go_recv_var: str | None,
    var_types: dict[str, str],
    var_pkgs: dict[str, str],
    class_fields: dict[str, dict[str, str]],
    class_field_pkgs: dict[str, dict[str, str]],
) -> tuple[str | None, str | None, bool]:
    if not qualifier:
        return None, None, False
    q = qualifier.strip()
    while q.startswith("(") and q.endswith(")") and len(q) > 2:
        q = q[1:-1].strip()
    if q.startswith(("*", "&")) and len(q) > 1:
        q = q[1:].strip()

    if q in SELF_RECEIVER_NAMES or (q.startswith("super(") and q.endswith(")")):
        return None, None, True
    if go_recv_var and q == go_recv_var:
        return None, None, True
    if enclosing_class and q == enclosing_class:
        return None, None, True

    own_fields = class_fields.get(enclosing_class, {}) if enclosing_class else {}
    own_pkgs = class_field_pkgs.get(enclosing_class, {}) if enclosing_class else {}
    for prefix in ("this.", "self.", "this->"):
        if q.startswith(prefix):
            rest = q[len(prefix) :]
            if rest.isidentifier():
                return own_fields.get(rest), own_pkgs.get(rest), False
            return None, None, False
    if go_recv_var and q.startswith(f"{go_recv_var}."):
        rest = q[len(go_recv_var) + 1 :]
        if rest.isidentifier():
            return own_fields.get(rest), own_pkgs.get(rest), False
        return None, None, False

    if q.isidentifier() or (q.startswith("$") and q[1:].isidentifier()):
        if q in var_types:
            return var_types[q], var_pkgs.get(q), False
        if q in own_fields:
            return own_fields[q], own_pkgs.get(q), False

    return None, None, False


ANON_FN_TYPES = frozenset(
    {
        "arrow_function",
        "function_expression",
        "generator_function",
        "lambda",
        "closure_expression",
        "func_literal",
        "lambda_expression",
    }
)
BLOCK_SCOPE_TYPES = frozenset(
    {
        "statement_block",
        "block",
        "compound_statement",
        "for_statement",
        "for_in_statement",
        "enhanced_for_statement",
        "for_range_loop",
        "for_expression",
        "if_let_expression",
        "while_let_expression",
        "match_arm",
        "catch_clause",
    }
)
PATTERN_CONTAINER_TYPES = frozenset(
    {
        "object_pattern",
        "array_pattern",
        "rest_pattern",
        "tuple_pattern",
        "list_pattern",
        "pattern_list",
        "list_splat_pattern",
        "dictionary_splat_pattern",
        "tuple_struct_pattern",
        "struct_pattern",
        "slice_pattern",
        "mut_pattern",
        "ref_pattern",
        "captured_pattern",
        "or_pattern",
        "expression_list",
        "variable_declarator",
        "parameter",
        "required_parameter",
        "optional_parameter",
        "default_parameter",
        "typed_parameter",
        "typed_default_parameter",
    }
)


def _pattern_identifiers(node: Any, data: bytes) -> list[str]:
    names: list[str] = []
    stack: list[Any] = [node]
    while stack:
        cur = stack.pop()
        ctype = cur.type
        if ctype in ("identifier", "shorthand_property_identifier_pattern"):
            txt = _node_text(cur, data).strip()
            if txt and txt != "_":
                names.append(txt)
            continue
        if ctype in ("attribute", "subscript", "member_expression", "field_expression", "selector_expression", "type_annotation", "type"):
            continue
        if ctype in ("assignment_pattern", "object_assignment_pattern"):
            left = cur.child_by_field_name("left")
            if left is not None:
                stack.append(left)
            continue
        if ctype == "pair_pattern":
            val = cur.child_by_field_name("value")
            if val is not None:
                stack.append(val)
            continue
        if ctype == "field_pattern":
            pat = cur.child_by_field_name("pattern")
            if pat is not None:
                stack.append(pat)
            else:
                nnode = cur.child_by_field_name("name")
                if nnode is not None:
                    stack.append(nnode)
            continue
        if ctype in ("typed_parameter", "typed_default_parameter", "default_parameter", "required_parameter", "optional_parameter"):
            pnode = cur.child_by_field_name("pattern") or cur.child_by_field_name("name")
            if pnode is not None:
                stack.append(pnode)
                continue
            for ch in cur.named_children:
                if ch.type in ("identifier", "tuple_pattern", "list_pattern", "object_pattern", "array_pattern"):
                    stack.append(ch)
                    break
            continue
        if ctype == "as_pattern":
            alias = cur.child_by_field_name("alias")
            if alias is not None:
                stack.append(alias)
            continue
        if ctype in PATTERN_CONTAINER_TYPES:
            ch = cur.named_children
            for idx in range(len(ch) - 1, -1, -1):
                stack.append(ch[idx])
    return names


def _js_require_source(node: Any, data: bytes) -> tuple[str | None, str | None]:
    if node is None:
        return None, None
    if node.type == "call_expression":
        fn = node.child_by_field_name("function")
        args = node.child_by_field_name("arguments")
        if fn is not None and args is not None and _node_text(fn, data).strip() == "require":
            for ch in args.named_children:
                if ch.type in ("string", "template_string"):
                    raw = _strip_quotes(_node_text(ch, data))
                    if raw and "${" not in raw:
                        return raw, None
                break
        return None, None
    if node.type == "member_expression":
        obj = node.child_by_field_name("object")
        prop = node.child_by_field_name("property")
        raw, sub = _js_require_source(obj, data)
        if raw is not None and sub is None and prop is not None:
            pname = _node_text(prop, data).strip()
            if pname:
                return raw, pname
    return None, None


def _extract_js_require_bindings(decl: Any, data: bytes) -> dict[str, LexEntry]:
    if decl.type != "variable_declarator":
        return {}
    val = decl.child_by_field_name("value")
    nnode = decl.child_by_field_name("name")
    if val is None or nnode is None:
        return {}
    raw, prop = _js_require_source(val, data)
    if raw is None:
        return {}
    out: dict[str, LexEntry] = {}
    if nnode.type == "identifier":
        vname = _node_text(nnode, data).strip()
        if vname:
            out[vname] = LexEntry(kind="import", import_raw=raw, import_symbol=prop or "*")
        return out
    if nnode.type == "object_pattern" and prop is None:
        for ch in nnode.named_children:
            if ch.type == "shorthand_property_identifier_pattern":
                name = _node_text(ch, data).strip()
                if name:
                    out[name] = LexEntry(kind="import", import_raw=raw, import_symbol=name)
            elif ch.type == "pair_pattern":
                key = ch.child_by_field_name("key")
                val_p = ch.child_by_field_name("value")
                if key is not None and val_p is not None and val_p.type == "identifier":
                    orig = _node_text(key, data).strip()
                    local = _node_text(val_p, data).strip()
                    if orig and local:
                        out[local] = LexEntry(kind="import", import_raw=raw, import_symbol=orig)
            elif ch.type == "object_assignment_pattern":
                left = ch.child_by_field_name("left")
                if left is not None and left.type == "shorthand_property_identifier_pattern":
                    name = _node_text(left, data).strip()
                    if name:
                        out[name] = LexEntry(kind="import", import_raw=raw, import_symbol=name)
    return out


def _expand_rust_use_bindings(node: Any, data: bytes, prefix: str) -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    stack: list[tuple[Any, str]] = [(node, prefix)]
    while stack:
        cur, pref = stack.pop()
        ctype = cur.type
        if ctype == "scoped_use_list":
            pp = cur.child_by_field_name("path")
            lp = cur.child_by_field_name("list")
            next_pref = pref
            if pp is not None:
                pt = _node_text(pp, data).strip()
                next_pref = f"{pref}::{pt}" if pref else pt
            if lp is not None:
                ch = lp.named_children
                for i in range(len(ch) - 1, -1, -1):
                    stack.append((ch[i], next_pref))
        elif ctype == "use_as_clause":
            target = cur.child_by_field_name("path")
            alias = cur.child_by_field_name("alias")
            if target is not None and alias is not None:
                ttext = _collapse_ws(_node_text(target, data), MAX_SIGNATURE_CHARS).replace(" ", "")
                local = _node_text(alias, data).strip()
                if ttext and local:
                    if ttext == "self" and pref:
                        out.append((local, pref, "*"))
                    else:
                        full = f"{pref}::{ttext}" if pref else ttext
                        sym = full.rsplit("::", 1)[-1]
                        out.append((local, full, sym))
        elif ctype == "use_list":
            ch = cur.named_children
            for i in range(len(ch) - 1, -1, -1):
                stack.append((ch[i], pref))
        elif ctype == "use_wildcard":
            continue
        else:
            leaf = _collapse_ws(_node_text(cur, data), MAX_SIGNATURE_CHARS).replace(" ", "")
            if not leaf:
                continue
            if leaf == "self" and pref:
                local = pref.rsplit("::", 1)[-1]
                if local:
                    out.append((local, pref, "*"))
            else:
                full = f"{pref}::{leaf}" if pref else leaf
                local = full.rsplit("::", 1)[-1]
                if local and local != "*":
                    out.append((local, full, local))
    return out


def _extract_import_bindings(node: Any, data: bytes, config: LanguageConfig) -> dict[str, LexEntry]:
    lang = config.name
    out: dict[str, LexEntry] = {}

    if lang == "python":
        if node.type == "import_statement":
            for ch in node.named_children:
                if ch.type == "aliased_import":
                    target = ch.child_by_field_name("name")
                    alias = ch.child_by_field_name("alias")
                    if target is not None and alias is not None:
                        raw = _node_text(target, data).strip()
                        local = _node_text(alias, data).strip()
                        if raw and local:
                            out[local] = LexEntry(kind="import", import_raw=raw, import_symbol="*")
                elif ch.type == "dotted_name":
                    raw = _node_text(ch, data).strip()
                    local = raw.split(".", 1)[0]
                    if raw and local:
                        out[local] = LexEntry(kind="import", import_raw=raw, import_symbol="*")
        elif node.type == "import_from_statement":
            mod_node = node.child_by_field_name("module_name")
            if mod_node is None:
                return out
            raw_mod = ""
            is_pkg_dot = False
            if mod_node.type == "relative_import":
                prefix = ""
                dotted = ""
                for ch in mod_node.named_children:
                    if ch.type == "import_prefix":
                        prefix = _node_text(ch, data).strip()
                    elif ch.type == "dotted_name":
                        dotted = _node_text(ch, data).strip()
                if dotted:
                    raw_mod = f"{prefix}{dotted}"
                else:
                    raw_mod = prefix
                    is_pkg_dot = True
            else:
                raw_mod = _node_text(mod_node, data).strip()
            for idx, ch in enumerate(node.children):
                if node.field_name_for_child(idx) != "name":
                    continue
                if ch.type == "aliased_import":
                    target = ch.child_by_field_name("name")
                    alias = ch.child_by_field_name("alias")
                    if target is not None and alias is not None:
                        orig = _node_text(target, data).strip()
                        local = _node_text(alias, data).strip()
                        if orig and local:
                            mod_ref = f"{raw_mod}{orig}" if is_pkg_dot else raw_mod
                            sym = "*" if is_pkg_dot else orig
                            out[local] = LexEntry(kind="import", import_raw=mod_ref, import_symbol=sym)
                elif ch.type == "dotted_name":
                    orig = _node_text(ch, data).strip()
                    if orig:
                        mod_ref = f"{raw_mod}{orig}" if is_pkg_dot else raw_mod
                        sym = "*" if is_pkg_dot else orig
                        out[orig] = LexEntry(kind="import", import_raw=mod_ref, import_symbol=sym)
        return out

    if lang in JS_LANGUAGES and node.type == "import_statement":
        src = node.child_by_field_name("source")
        if src is None:
            return out
        raw = _strip_quotes(_node_text(src, data))
        if not raw:
            return out
        for ch in node.named_children:
            if ch.type != "import_clause":
                continue
            for sub in ch.named_children:
                if sub.type == "identifier":
                    name = _node_text(sub, data).strip()
                    if name:
                        out[name] = LexEntry(kind="import", import_raw=raw, import_symbol="default")
                elif sub.type == "namespace_import":
                    for idn in sub.named_children:
                        if idn.type == "identifier":
                            name = _node_text(idn, data).strip()
                            if name:
                                out[name] = LexEntry(kind="import", import_raw=raw, import_symbol="*")
                elif sub.type == "named_imports":
                    for spec in sub.named_children:
                        if spec.type != "import_specifier":
                            continue
                        orig_n = spec.child_by_field_name("name")
                        alias_n = spec.child_by_field_name("alias")
                        if orig_n is None:
                            continue
                        orig = _node_text(orig_n, data).strip()
                        local = _node_text(alias_n, data).strip() if alias_n is not None else orig
                        if orig and local:
                            out[local] = LexEntry(kind="import", import_raw=raw, import_symbol=orig)
        return out

    if lang == "go" and node.type == "import_spec":
        pnode = node.child_by_field_name("path")
        if pnode is None:
            return out
        raw = _strip_quotes(_node_text(pnode, data))
        if not raw:
            return out
        nnode = node.child_by_field_name("name")
        alias = _node_text(nnode, data).strip() if nnode is not None else None
        if alias in ("_", "."):
            return out
        local = alias if alias else raw.rsplit("/", 1)[-1]
        if local:
            out[local] = LexEntry(kind="import", import_raw=raw, import_symbol="*")
        return out

    if lang == "java" and node.type == "import_declaration":
        text = _node_text(node, data).strip().rstrip(";").strip()
        if text.startswith("import "):
            text = text[7:].strip()
        is_static = False
        if text.startswith("static "):
            is_static = True
            text = text[7:].strip()
        if not text or text.endswith(".*"):
            return out
        if "." in text:
            cls_part, short = text.rsplit(".", 1)
            if is_static:
                out[short] = LexEntry(kind="import", import_raw=cls_part, import_symbol=short)
            else:
                out[short] = LexEntry(kind="import", import_raw=text, import_symbol=short)
        return out

    if lang == "rust" and node.type == "use_declaration":
        arg = node.child_by_field_name("argument")
        if arg is not None:
            for local, full, sym in _expand_rust_use_bindings(arg, data, ""):
                out[local] = LexEntry(kind="import", import_raw=full, import_symbol=sym)
        return out

    return out


def _extract_param_entries(
    fn_node: Any,
    data: bytes,
    config: LanguageConfig,
    var_types: dict[str, str],
    var_pkgs: dict[str, str],
    lex_env: dict[str, LexEntry],
) -> None:
    lang = config.name
    if lang in ("cpp", "c"):
        decl = fn_node.child_by_field_name("declarator")
        if decl is None:
            return
        pstack = [decl]
        while pstack:
            cur = pstack.pop()
            if cur.type == "parameter_declaration":
                for idx, ch in enumerate(cur.children):
                    if cur.field_name_for_child(idx) == "declarator":
                        vname = _cpp_var_name(ch, data)
                        if vname:
                            lex_env[vname] = LexEntry(
                                kind="local",
                                type_name=var_types.get(vname),
                                type_pkg=var_pkgs.get(vname),
                            )
                continue
            ch = cur.named_children
            for i in range(len(ch) - 1, -1, -1):
                pstack.append(ch[i])
        return

    params = fn_node.child_by_field_name("parameters")
    if params is None:
        param_single = fn_node.child_by_field_name("parameter")
        if param_single is not None and param_single.type == "identifier":
            vname = _node_text(param_single, data).strip()
            if vname:
                lex_env[vname] = LexEntry(kind="local")
        return

    if lang == "rust":
        for ch in params.named_children:
            if ch.type == "self_parameter":
                continue
            pat = ch.child_by_field_name("pattern") if ch.type == "parameter" else ch
            if pat is not None:
                for vname in _pattern_identifiers(pat, data):
                    lex_env[vname] = LexEntry(
                        kind="local",
                        type_name=var_types.get(vname),
                        type_pkg=var_pkgs.get(vname),
                    )
        return

    if lang == "go":
        for ch in params.named_children:
            if ch.type in ("parameter_declaration", "variadic_parameter_declaration"):
                for idx, sub in enumerate(ch.children):
                    if ch.field_name_for_child(idx) == "name":
                        vname = _node_text(sub, data).strip()
                        if vname and vname != "_":
                            lex_env[vname] = LexEntry(
                                kind="local",
                                type_name=var_types.get(vname),
                                type_pkg=var_pkgs.get(vname),
                            )
        return

    if lang == "java":
        for ch in params.named_children:
            if ch.type in ("formal_parameter", "spread_parameter"):
                nnode = ch.child_by_field_name("name")
                if nnode is not None:
                    vname = _node_text(nnode, data).strip()
                    if vname:
                        lex_env[vname] = LexEntry(
                            kind="local",
                            type_name=var_types.get(vname),
                            type_pkg=var_pkgs.get(vname),
                        )
        return

    if lang in JS_LANGUAGES:
        for ch in params.named_children:
            target = ch.child_by_field_name("pattern") if ch.type in ("required_parameter", "optional_parameter") else ch
            if target is not None:
                for vname in _pattern_identifiers(target, data):
                    lex_env[vname] = LexEntry(
                        kind="local",
                        type_name=var_types.get(vname),
                        type_pkg=var_pkgs.get(vname),
                    )
        return

    if lang == "python":
        for ch in params.named_children:
            for vname in _pattern_identifiers(ch, data):
                if vname in ("self", "cls"):
                    continue
                lex_env[vname] = LexEntry(
                    kind="local",
                    type_name=var_types.get(vname),
                    type_pkg=var_pkgs.get(vname),
                )


def _collect_scope_hoisted(
    scope_node: Any,
    data: bytes,
    config: LanguageConfig,
    lex_env: dict[str, LexEntry],
    containers: tuple[str, ...],
    caller_index: int | None,
    functions: list[FunctionRecord],
    rust_scope: str | None = None,
    in_anon_fn: bool = False,
) -> None:
    fn_types = set(config.function_types)
    bind_types = set(config.binding_function_types)
    cls_types = set(config.class_types)
    imp_types = set(config.import_types)
    lang = config.name

    stack: list[Any] = [scope_node]
    while stack:
        cur = stack.pop()
        ctype = cur.type
        if cur is not scope_node:
            if ctype in imp_types:
                lex_env.update(_extract_import_bindings(cur, data, config))
                if ctype == "export_statement":
                    ch = cur.named_children
                    for idx in range(len(ch) - 1, -1, -1):
                        stack.append(ch[idx])
                continue
            if ctype in fn_types:
                if lang in JS_LANGUAGES and ctype == "method_definition":
                    # An object property is never a lexical binding in its enclosing scope.
                    continue
                if lang in ("cpp", "c") and not _is_valid_cpp_function_definition(cur):
                    ch = cur.named_children
                    for idx in range(len(ch) - 1, -1, -1):
                        stack.append(ch[idx])
                    continue
                name, kind, qname = _resolve_function_name(
                    cur,
                    data,
                    config.function_name_strategy,
                    containers,
                    caller_index,
                    functions,
                    language=lang,
                    rust_scope=rust_scope,
                    in_anon_fn=in_anon_fn,
                )
                if kind in ("function", "arrow", "nested"):
                    line = cur.start_point[0] + 1
                    lex_env[name] = LexEntry(kind="fn", fn_key=f"{qname}@{line}")
                continue
            if ctype in bind_types:
                if cur.type == "variable_declarator":
                    req_binds = _extract_js_require_bindings(cur, data)
                    if req_binds:
                        lex_env.update(req_binds)
                        continue
                    bound = _extract_binding_function(
                        cur,
                        data,
                        containers,
                        caller_index,
                        functions,
                        config,
                        in_anon_fn=in_anon_fn,
                    )
                    if bound is not None:
                        record, _val, _inner_name = bound
                        lex_env[record.name] = LexEntry(
                            kind="fn",
                            fn_key=f"{record.qualified_name}@{record.start_line}",
                        )
                        continue
                elif cur.type == "assignment_expression":
                    bound = _extract_binding_function(
                        cur,
                        data,
                        containers,
                        caller_index,
                        functions,
                        config,
                        in_anon_fn=in_anon_fn,
                    )
                    if bound is not None:
                        continue
            if ctype in cls_types:
                if config.import_strategy == "rust_use" and ctype == "mod_item":
                    if cur.child_by_field_name("body") is None:
                        mname = _container_name(cur, data)
                        if mname:
                            lex_env[mname] = LexEntry(
                                kind="import",
                                import_raw=mname,
                                import_symbol="*",
                            )
                continue
            if ctype in ANON_FN_TYPES:
                continue
        ch = cur.named_children
        for idx in range(len(ch) - 1, -1, -1):
            stack.append(ch[idx])


def _extract_statement_local_bindings(
    node: Any,
    data: bytes,
    config: LanguageConfig,
    var_types: dict[str, str],
    var_pkgs: dict[str, str],
) -> dict[str, LexEntry]:
    lang = config.name
    ntype = node.type
    out: dict[str, LexEntry] = {}

    if lang in JS_LANGUAGES:
        if ntype == "variable_declarator":
            req = _extract_js_require_bindings(node, data)
            if req:
                return req
            val = node.child_by_field_name("value")
            if val is not None and val.type in JS_BOUND_VALUE_TYPES:
                return {}
            nnode = node.child_by_field_name("name")
            if nnode is not None:
                for vname in _pattern_identifiers(nnode, data):
                    out[vname] = LexEntry(
                        kind="local",
                        type_name=var_types.get(vname),
                        type_pkg=var_pkgs.get(vname),
                    )
            return out
        if ntype == "for_in_statement":
            left = node.child_by_field_name("left")
            if left is not None:
                for vname in _pattern_identifiers(left, data):
                    out[vname] = LexEntry(kind="local")
            return out
        if ntype == "catch_clause":
            pnode = node.child_by_field_name("parameter")
            if pnode is not None:
                for vname in _pattern_identifiers(pnode, data):
                    out[vname] = LexEntry(kind="local")
            return out

    elif lang == "python":
        if ntype == "assignment":
            left = node.child_by_field_name("left")
            if left is not None and left.type not in ("attribute", "subscript"):
                for vname in _pattern_identifiers(left, data):
                    out[vname] = LexEntry(
                        kind="local",
                        type_name=var_types.get(vname),
                        type_pkg=var_pkgs.get(vname),
                    )
            return out
        if ntype == "named_expression":
            nnode = node.child_by_field_name("name")
            if nnode is not None:
                for vname in _pattern_identifiers(nnode, data):
                    out[vname] = LexEntry(kind="local")
            return out
        if ntype == "for_statement":
            left = node.child_by_field_name("left")
            if left is not None:
                for vname in _pattern_identifiers(left, data):
                    out[vname] = LexEntry(kind="local")
            return out
        if ntype == "with_item":
            val = node.child_by_field_name("value")
            if val is not None and val.type == "as_pattern":
                alias = val.child_by_field_name("alias")
                if alias is not None:
                    for vname in _pattern_identifiers(alias, data):
                        out[vname] = LexEntry(kind="local")
            return out
        if ntype == "except_clause":
            for ch in node.named_children:
                if ch.type == "as_pattern":
                    alias = ch.child_by_field_name("alias")
                    if alias is not None:
                        for vname in _pattern_identifiers(alias, data):
                            out[vname] = LexEntry(kind="local")
            return out

    elif lang == "go":
        if ntype == "short_var_declaration":
            left = node.child_by_field_name("left")
            if left is not None:
                for vname in _pattern_identifiers(left, data):
                    out[vname] = LexEntry(
                        kind="local",
                        type_name=var_types.get(vname),
                        type_pkg=var_pkgs.get(vname),
                    )
            return out
        if ntype == "var_spec":
            for idx, ch in enumerate(node.children):
                if node.field_name_for_child(idx) == "name":
                    vname = _node_text(ch, data).strip()
                    if vname and vname != "_":
                        out[vname] = LexEntry(
                            kind="local",
                            type_name=var_types.get(vname),
                            type_pkg=var_pkgs.get(vname),
                        )
            return out
        if ntype == "range_clause":
            left = node.child_by_field_name("left")
            if left is not None:
                for vname in _pattern_identifiers(left, data):
                    out[vname] = LexEntry(kind="local")
            return out

    elif lang == "rust":
        if ntype in ("let_declaration", "for_expression"):
            pat = node.child_by_field_name("pattern")
            if pat is not None:
                for vname in _pattern_identifiers(pat, data):
                    out[vname] = LexEntry(
                        kind="local",
                        type_name=var_types.get(vname),
                        type_pkg=var_pkgs.get(vname),
                    )
            return out
        if ntype in ("if_let_expression", "while_let_expression", "match_arm"):
            pat = node.child_by_field_name("pattern")
            if pat is not None:
                for vname in _pattern_identifiers(pat, data):
                    out[vname] = LexEntry(kind="local")
            return out

    elif lang == "java":
        if ntype == "local_variable_declaration":
            for ch in node.named_children:
                if ch.type == "variable_declarator":
                    nnode = ch.child_by_field_name("name")
                    if nnode is not None:
                        vname = _node_text(nnode, data).strip()
                        if vname:
                            out[vname] = LexEntry(
                                kind="local",
                                type_name=var_types.get(vname),
                                type_pkg=var_pkgs.get(vname),
                            )
            return out
        if ntype in ("enhanced_for_statement", "catch_formal_parameter"):
            nnode = node.child_by_field_name("name")
            if nnode is not None:
                vname = _node_text(nnode, data).strip()
                if vname:
                    out[vname] = LexEntry(
                        kind="local",
                        type_name=var_types.get(vname),
                        type_pkg=var_pkgs.get(vname),
                    )
            return out

    elif lang in ("cpp", "c"):
        if ntype == "declaration":
            for idx, ch in enumerate(node.children):
                if node.field_name_for_child(idx) == "declarator":
                    vname = _cpp_var_name(ch, data)
                    if vname:
                        out[vname] = LexEntry(
                            kind="local",
                            type_name=var_types.get(vname),
                            type_pkg=var_pkgs.get(vname),
                        )
            return out
        if ntype == "for_range_loop":
            decl = node.child_by_field_name("declarator")
            if decl is not None:
                vname = _cpp_var_name(decl, data)
                if vname:
                    out[vname] = LexEntry(kind="local")
            return out

    return out


def _annotate_call_lexical(
    call_rec: CallRecord,
    lex_env: dict[str, LexEntry],
) -> None:
    if call_rec.call_kind == "call":
        entry = lex_env.get(call_rec.callee_name)
        if entry is None:
            return
        if entry.kind == "fn":
            call_rec.lexical_kind = "internal_fn"
            call_rec.lexical_target = entry.fn_key
        elif entry.kind == "import":
            call_rec.lexical_kind = "import"
            call_rec.lexical_target = entry.import_raw
            call_rec.lexical_symbol = entry.import_symbol
        elif entry.kind == "local":
            call_rec.lexical_kind = "local_shadow"
            call_rec.lexical_target = entry.type_name
        return

    if call_rec.call_kind == "new":
        entry = lex_env.get(call_rec.callee_name)
        if entry is None:
            return
        if entry.kind == "import":
            call_rec.lexical_kind = "import"
            call_rec.lexical_target = entry.import_raw
            call_rec.lexical_symbol = entry.import_symbol
        elif entry.kind == "local":
            call_rec.lexical_kind = "local_shadow"
        return

    if call_rec.receiver_is_self:
        return

    if call_rec.receiver_pkg:
        if call_rec.receiver_pkg in ("std", "core", "alloc"):
            call_rec.lexical_kind = "external"
            call_rec.lexical_target = f"std:{call_rec.receiver_pkg}"
            return
        imp = lex_env.get(call_rec.receiver_pkg)
        if imp is not None and imp.kind == "import":
            call_rec.lexical_kind = "import"
            call_rec.lexical_target = imp.import_raw
            call_rec.lexical_symbol = imp.import_symbol
        return

    if call_rec.receiver_type:
        imp = lex_env.get(call_rec.receiver_type)
        if imp is not None and imp.kind == "import":
            call_rec.receiver_pkg = imp.import_raw
            call_rec.lexical_kind = "import"
            call_rec.lexical_target = imp.import_raw
            call_rec.lexical_symbol = imp.import_symbol
        return

    qual = (call_rec.qualifier or "").strip()
    if not qual:
        return
    if call_rec.call_kind == "qualified":
        if qual.removeprefix("::").split("::", 1)[0] == "std":
            call_rec.lexical_kind = "external"
            call_rec.lexical_target = f"std:{qual}"
        return
    if qual.startswith(("std::", "core::", "alloc::", "::")) or qual in ("std", "core", "alloc"):
        call_rec.lexical_kind = "external"
        call_rec.lexical_target = f"std:{qual}"
        return
    root_q = qual.split("::", 1)[0].split(".", 1)[0].strip()
    if root_q:
        entry = lex_env.get(root_q)
        if entry is not None and entry.kind == "import":
            call_rec.lexical_kind = "import"
            call_rec.lexical_target = entry.import_raw
            call_rec.lexical_symbol = entry.import_symbol


@dataclass(slots=True)
class _WalkState:
    node: Any
    caller_index: int | None
    containers: tuple[str, ...]
    enclosing_class: str | None
    go_recv_var: str | None
    var_types: dict[str, str]
    var_pkgs: dict[str, str]
    lex_env: dict[str, LexEntry]
    rust_scope: str | None = None
    in_anon_fn: bool = False


@dataclass(slots=True)
class _PostBind:
    target_env: dict[str, LexEntry]
    bindings: dict[str, LexEntry]


def _push_child_nodes(
    stack: list[_WalkState | _PostBind],
    children: list[Any],
    state: _WalkState,
    caller_index: int | None | object = ...,
    containers: tuple[str, ...] | object = ...,
    enclosing_class: str | None | object = ...,
    go_recv_var: str | None | object = ...,
    var_types: dict[str, str] | object = ...,
    var_pkgs: dict[str, str] | object = ...,
    lex_env: dict[str, LexEntry] | object = ...,
    rust_scope: str | None | object = ...,
    in_anon_fn: bool | object = ...,
) -> None:
    c_idx = state.caller_index if caller_index is ... else caller_index
    cont = state.containers if containers is ... else containers
    enc = state.enclosing_class if enclosing_class is ... else enclosing_class
    grev = state.go_recv_var if go_recv_var is ... else go_recv_var
    vtypes = state.var_types if var_types is ... else var_types
    vpkgs = state.var_pkgs if var_pkgs is ... else var_pkgs
    lenv = state.lex_env if lex_env is ... else lex_env
    rscope = state.rust_scope if rust_scope is ... else rust_scope
    anon = state.in_anon_fn if in_anon_fn is ... else in_anon_fn
    for idx in range(len(children) - 1, -1, -1):
        stack.append(
            _WalkState(
                node=children[idx],
                caller_index=c_idx,
                containers=cont,
                enclosing_class=enc,
                go_recv_var=grev,
                var_types=vtypes,
                var_pkgs=vpkgs,
                lex_env=lenv,
                rust_scope=rscope,
                in_anon_fn=anon,
            )
        )


def _walk_tree(
    root: Any,
    data: bytes,
    config: LanguageConfig,
    web: WebFacts | None = None,
) -> tuple[list[FunctionRecord], list[ImportRecord], list[CallRecord], bool, str | None]:
    functions: list[FunctionRecord] = []
    imports: list[ImportRecord] = []
    calls: list[CallRecord] = []
    capped = False

    package_name = _extract_package_name(root, data, config)
    class_fields, class_field_pkgs = _collect_file_class_fields(root, data, config)

    fn_types = set(config.function_types)
    bind_types = set(config.binding_function_types)
    cls_types = set(config.class_types)
    imp_types = set(config.import_types)
    call_types = set(config.call_types)
    import_fn = IMPORT_STRATEGIES.get(config.import_strategy, _generic_imports)

    root_env: dict[str, LexEntry] = {}
    _collect_scope_hoisted(root, data, config, root_env, (), None, functions)

    stack: list[_WalkState | _PostBind] = [
        _WalkState(
            node=root,
            caller_index=None,
            containers=(),
            enclosing_class=None,
            go_recv_var=None,
            var_types={},
            var_pkgs={},
            lex_env=root_env,
        )
    ]
    while stack:
        item = stack.pop()
        if isinstance(item, _PostBind):
            item.target_env.update(item.bindings)
            continue

        state = item
        node = state.node
        ntype = node.type
        if web is not None:
            owner = functions[state.caller_index].start_byte if state.caller_index is not None else None
            web.collect(node, config.name, owner, state.lex_env)

        if ntype in fn_types:
            if config.name in ("cpp", "c") and not _is_valid_cpp_function_definition(node):
                _push_child_nodes(stack, list(node.named_children), state)
                continue

            next_caller = state.caller_index
            next_enclosing = state.enclosing_class
            next_go_recv = state.go_recv_var
            if config.name == "go" and ntype == "method_declaration":
                rvar, rtype = _go_receiver_info(node, data)
                next_go_recv = rvar
                if rtype:
                    next_enclosing = rtype
            elif config.function_name_strategy == "cpp_declarator":
                _short, full_q = _cpp_declarator_name(node, data)
                if full_q and "::" in full_q:
                    next_enclosing = full_q.rsplit("::", 1)[0].rsplit("::", 1)[-1]

            fn_vars, fn_pkgs = _collect_function_var_types(node, data, config)
            next_vars = {**state.var_types, **fn_vars} if state.var_types else fn_vars
            next_pkgs = {**state.var_pkgs, **fn_pkgs} if state.var_pkgs else fn_pkgs

            if len(functions) < MAX_FUNCTIONS_PER_FILE:
                name, kind, qname = _resolve_function_name(
                    node,
                    data,
                    config.function_name_strategy,
                    state.containers,
                    state.caller_index,
                    functions,
                    language=config.name,
                    rust_scope=state.rust_scope,
                    in_anon_fn=state.in_anon_fn,
                )
                body_text, truncated = _extract_body(node, data)
                sig = _extract_signature(node, data, config.body_field)
                next_caller = len(functions)
                functions.append(
                    FunctionRecord(
                        name=name,
                        qualified_name=qname,
                        kind=kind,
                        start_line=node.start_point[0] + 1,
                        end_line=node.end_point[0] + 1,
                        start_byte=node.start_byte, end_byte=node.end_byte,
                        fixed_arity=_java_arity(node, declaration=True) if config.name == "java" else None,
                        signature=sig,
                        body_text=body_text,
                        body_truncated=truncated,
                        parent_index=state.caller_index,
                    )
                )
            else:
                capped = True

            fn_env = dict(state.lex_env)
            _extract_param_entries(node, data, config, next_vars, next_pkgs, fn_env)
            body_node = node.child_by_field_name(config.body_field)
            if body_node is not None:
                _collect_scope_hoisted(
                    body_node,
                    data,
                    config,
                    fn_env,
                    state.containers,
                    next_caller,
                    functions,
                    rust_scope=None,
                    in_anon_fn=False,
                )

            if config.name in ("cpp", "c"):
                cpp_targets: list[Any] = []
                for idx, ch in enumerate(node.children):
                    if node.field_name_for_child(idx) == config.body_field or ch.type == "field_initializer_list":
                        cpp_targets.append(ch)
                _push_child_nodes(
                    stack,
                    cpp_targets,
                    state,
                    caller_index=next_caller,
                    enclosing_class=next_enclosing,
                    go_recv_var=next_go_recv,
                    var_types=next_vars,
                    var_pkgs=next_pkgs,
                    lex_env=fn_env,
                    rust_scope=None,
                    in_anon_fn=False,
                )
            else:
                _push_child_nodes(
                    stack,
                    list(node.named_children),
                    state,
                    caller_index=next_caller,
                    enclosing_class=next_enclosing,
                    go_recv_var=next_go_recv,
                    var_types=next_vars,
                    var_pkgs=next_pkgs,
                    lex_env=fn_env,
                    rust_scope=None,
                    in_anon_fn=False,
                )
            continue

        object_assignment = node.parent.parent if ntype == "pair" and node.parent.type == "object" else None
        export_target = (object_assignment.child_by_field_name("left")
                         if object_assignment is not None and object_assignment.type == "assignment_expression"
                         and object_assignment.child_by_field_name("right") == node.parent else None)
        exported_value = config.name in JS_LANGUAGES and (
            (ntype == "export_statement" and any(c.type == "default" for c in node.children))
            or (export_target is not None and "".join(_node_text(export_target, data).split()) == "module.exports")
        )
        if ntype in bind_types or exported_value:
            bound = _extract_binding_function(
                node,
                data,
                state.containers,
                state.caller_index,
                functions,
                config,
                in_anon_fn=state.in_anon_fn,
            )
            if bound is not None:
                record, value_node, internal_fn_name = bound
                fn_vars, fn_pkgs = _collect_function_var_types(value_node, data, config)
                next_vars = {**state.var_types, **fn_vars} if state.var_types else fn_vars
                next_pkgs = {**state.var_pkgs, **fn_pkgs} if state.var_pkgs else fn_pkgs
                next_caller = state.caller_index
                if len(functions) < MAX_FUNCTIONS_PER_FILE:
                    next_caller = len(functions)
                    functions.append(record)
                else:
                    capped = True
                fn_key = f"{record.qualified_name}@{record.start_line}"
                if node.type == "variable_declarator":
                    state.lex_env[record.name] = LexEntry(kind="fn", fn_key=fn_key)
                fn_env = dict(state.lex_env)
                if internal_fn_name:
                    fn_env[internal_fn_name] = LexEntry(kind="fn", fn_key=fn_key)
                _extract_param_entries(value_node, data, config, next_vars, next_pkgs, fn_env)
                vbody = value_node.child_by_field_name(config.body_field)
                if vbody is not None:
                    _collect_scope_hoisted(
                        vbody,
                        data,
                        config,
                        fn_env,
                        state.containers,
                        next_caller,
                        functions,
                        rust_scope=None,
                        in_anon_fn=False,
                    )
                _push_child_nodes(
                    stack,
                    list(value_node.named_children),
                    state,
                    caller_index=next_caller,
                    var_types=next_vars,
                    var_pkgs=next_pkgs,
                    lex_env=fn_env,
                    rust_scope=None,
                    in_anon_fn=False,
                )
                continue

        if ntype in ANON_FN_TYPES:
            next_caller = state.caller_index
            route_name = web.inline_handlers.get(node.start_byte) if web is not None else None
            if route_name is not None:
                if len(functions) < MAX_FUNCTIONS_PER_FILE:
                    next_caller = len(functions)
                    body, truncated = _extract_body(node, data)
                    functions.append(FunctionRecord(
                        name=route_name, qualified_name=route_name,
                        kind="arrow" if ntype == "arrow_function" else "function",
                        start_line=node.start_point[0] + 1, end_line=node.end_point[0] + 1,
                        start_byte=node.start_byte, end_byte=node.end_byte,
                        signature=_extract_signature(node, data, config.body_field),
                        body_text=body, body_truncated=truncated, parent_index=state.caller_index,
                    ))
                else:
                    capped = True
            fn_vars, fn_pkgs = _collect_function_var_types(node, data, config)
            next_vars = {**state.var_types, **fn_vars} if state.var_types else fn_vars
            next_pkgs = {**state.var_pkgs, **fn_pkgs} if state.var_pkgs else fn_pkgs
            anon_env = dict(state.lex_env)
            _extract_param_entries(node, data, config, next_vars, next_pkgs, anon_env)
            abody = node.child_by_field_name(config.body_field)
            if abody is not None:
                _collect_scope_hoisted(
                    abody,
                    data,
                    config,
                    anon_env,
                    state.containers,
                    next_caller,
                    functions,
                    rust_scope=None,
                    in_anon_fn=True,
                )
            _push_child_nodes(
                stack,
                list(node.named_children),
                state,
                caller_index=next_caller,
                var_types=next_vars,
                var_pkgs=next_pkgs,
                lex_env=anon_env,
                in_anon_fn=(True if config.name in JS_LANGUAGES else state.in_anon_fn),
            )
            continue

        if ntype in cls_types:
            if config.import_strategy == "rust_use" and ntype == "mod_item":
                if node.child_by_field_name("body") is None:
                    mod_name = _container_name(node, data)
                    if mod_name:
                        imports.append(
                            ImportRecord(mod_name, "relative", node.start_point[0] + 1, node.start_byte, node.end_byte)
                        )
                        state.lex_env[mod_name] = LexEntry(
                            kind="import",
                            import_raw=mod_name,
                            import_symbol="*",
                        )
                    continue
            next_rust_scope = state.rust_scope
            if config.name == "rust":
                if ntype == "impl_item":
                    next_rust_scope = "trait_impl" if node.child_by_field_name("trait") is not None else "inherent_impl"
                elif ntype == "trait_item":
                    next_rust_scope = "trait_def"
                elif ntype == "mod_item":
                    next_rust_scope = None
            cname = _container_name(node, data)
            next_containers = (*state.containers, cname) if cname else state.containers
            next_enclosing = cname if cname else state.enclosing_class
            cls_env = dict(state.lex_env)
            if config.name == "rust" and ntype == "mod_item":
                mbody = node.child_by_field_name("body")
                if mbody is not None:
                    _collect_scope_hoisted(
                        mbody,
                        data,
                        config,
                        cls_env,
                        next_containers,
                        None,
                        functions,
                        rust_scope=None,
                        in_anon_fn=False,
                    )
            _push_child_nodes(
                stack,
                list(node.named_children),
                state,
                caller_index=None,
                containers=next_containers,
                enclosing_class=next_enclosing,
                lex_env=cls_env,
                rust_scope=next_rust_scope,
            )
            continue

        if ntype in imp_types:
            for imp in import_fn(node, data):
                imp.start_byte, imp.end_byte = node.start_byte, node.end_byte
                imports.append(imp)
            state.lex_env.update(_extract_import_bindings(node, data, config))
            if ntype == "export_statement":
                _push_child_nodes(stack, list(node.named_children), state)
            continue

        if ntype in call_types:
            if config.import_strategy == "js_import":
                req_imp = _js_call_import(node, data)
                if req_imp is not None:
                    req_imp.start_byte, req_imp.end_byte = node.start_byte, node.end_byte
                    imports.append(req_imp)
            elif config.name == "ruby":
                rb_imp = _ruby_require_import(node, data)
                if rb_imp is not None:
                    rb_imp.start_byte, rb_imp.end_byte = node.start_byte, node.end_byte
                    imports.append(rb_imp)
            call_rec = _extract_call(node, data, config, state.caller_index)
            if call_rec is not None:
                call_rec.start_byte, call_rec.end_byte = node.start_byte, node.end_byte
                if call_rec.is_member:
                    rtype, rpkg, is_self = _classify_member_receiver(
                        call_rec.qualifier,
                        state.enclosing_class,
                        state.go_recv_var,
                        state.var_types,
                        state.var_pkgs,
                        class_fields,
                        class_field_pkgs,
                    )
                    call_rec.receiver_type = rtype
                    call_rec.receiver_pkg = rpkg
                    call_rec.receiver_is_self = is_self
                _annotate_call_lexical(call_rec, state.lex_env)
                if len(calls) < MAX_CALLS_PER_FILE:
                    calls.append(call_rec)
                else:
                    capped = True
            _push_child_nodes(stack, list(node.named_children), state)
            continue

        new_locals = _extract_statement_local_bindings(
            node, data, config, state.var_types, state.var_pkgs
        )
        if ntype in BLOCK_SCOPE_TYPES and config.name != "python":
            blk_env = dict(state.lex_env)
            if new_locals:
                blk_env.update(new_locals)
            if config.name in JS_LANGUAGES and ntype == "statement_block":
                _collect_scope_hoisted(
                    node,
                    data,
                    config,
                    blk_env,
                    state.containers,
                    state.caller_index,
                    functions,
                    rust_scope=state.rust_scope,
                    in_anon_fn=state.in_anon_fn,
                )
            _push_child_nodes(stack, list(node.named_children), state, lex_env=blk_env)
            continue

        if new_locals:
            stack.append(_PostBind(target_env=state.lex_env, bindings=new_locals))
        _push_child_nodes(stack, list(node.named_children), state)

    return functions, imports, calls, capped, package_name


def _count_text_metrics(data: bytes) -> tuple[int, int]:
    text = data.decode("utf-8", errors="replace")
    if text.startswith("\ufeff"):
        text = text[1:]
    line_count = len(text.splitlines()) if text else 0
    token_estimate = len(text) // 4
    return line_count, token_estimate


def extract_file(
    rel_path: str,
    data: bytes,
    config: LanguageConfig | None,
    *, canonical: bool = False,
) -> FileExtraction:
    cfg = config if config is not None else TEXT_LANGUAGE
    try:
        line_count, token_estimate = _count_text_metrics(data)
    except Exception as exc:
        logger.warning("text metrics failed for %s: %s", rel_path, exc)
        return FileExtraction(
            path=rel_path,
            language=cfg.name,
            tier="file",
            parse_ok=False,
            parse_error=f"{type(exc).__name__}: {exc}",
        )

    if (cfg.tier == "file" and not canonical) or not cfg.grammar:
        return FileExtraction(
            path=rel_path,
            language=cfg.name,
            tier="file",
            parse_ok=True,
            line_count=line_count,
            token_estimate=token_estimate,
        )

    try:
        tree = parse_bytes(cfg.grammar, data)
    except GrammarUnavailable as exc:
        logger.warning("grammar unavailable for %s (%s): %s", rel_path, cfg.grammar, exc)
        return FileExtraction(
            path=rel_path,
            language=cfg.name,
            tier="file",
            parse_ok=False,
            parse_error=f"GrammarUnavailable: {exc}",
            line_count=line_count,
            token_estimate=token_estimate,
        )
    except Exception as exc:
        logger.warning("unexpected parse error for %s: %s", rel_path, exc)
        return FileExtraction(
            path=rel_path,
            language=cfg.name,
            tier="file",
            parse_ok=False,
            parse_error=f"{type(exc).__name__}: {exc}",
            line_count=line_count,
            token_estimate=token_estimate,
        )

    syntax = encode_tree(tree.root_node, len(data), set(cfg.call_types) | EXTRA_CALLS) if canonical else None
    if cfg.tier == "file":
        return FileExtraction(path=rel_path, language=cfg.name, tier=cfg.tier, syntax=syntax,
                              line_count=line_count, token_estimate=token_estimate,
                              parse_ok=not tree.root_node.has_error,
                              parse_error="syntax error" if tree.root_node.has_error else None)
    try:
        web = WebFacts.from_tree(tree.root_node, cfg.name, rel_path) if canonical else None
        functions, imports, calls, capped, package_name = _walk_tree(tree.root_node, data, cfg, web)
        parse_error = "extraction capped" if capped else ("syntax error" if tree.root_node.has_error else None)
        return FileExtraction(
            path=rel_path,
            language=cfg.name,
            tier=cfg.tier,
            functions=functions,
            imports=imports,
            calls=calls,
            parse_ok=not canonical or not tree.root_node.has_error,
            parse_error=parse_error,
            syntax=syntax,
            line_count=line_count,
            token_estimate=token_estimate,
            package_name=package_name,
            web=web.payload() if web else None,
        )
    except Exception as exc:
        logger.warning("extraction error for %s: %s", rel_path, exc)
        return FileExtraction(
            path=rel_path,
            language=cfg.name,
            tier=cfg.tier,
            syntax=syntax,
            parse_ok=False,
            parse_error=f"{type(exc).__name__}: {exc}",
            line_count=line_count,
            token_estimate=token_estimate,
        )
