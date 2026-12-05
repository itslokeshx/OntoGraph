from __future__ import annotations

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


def _cpp_declarator_name(node: Any, data: bytes) -> tuple[str | None, str | None]:
    current = node.child_by_field_name("declarator")
    leaf_types = {
        "identifier",
        "field_identifier",
        "destructor_name",
        "operator_name",
    }
    steps = 0
    while current is not None and steps < 32:
        steps += 1
        ctype = current.type
        if ctype in leaf_types:
            name = _node_text(current, data).strip()
            return name, name
        if ctype == "qualified_identifier":
            full = _collapse_ws(_node_text(current, data), MAX_SIGNATURE_CHARS).replace(" ", "")
            name_node = current.child_by_field_name("name")
            short = _node_text(name_node, data).strip() if name_node is not None else full.split("::")[-1]
            return short, full
        inner = current.child_by_field_name("declarator")
        if inner is not None:
            current = inner
            continue
        found = None
        for child in current.named_children:
            if child.type in leaf_types or child.type == "qualified_identifier" or "declarator" in child.type:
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


def _resolve_function_name(
    node: Any,
    data: bytes,
    strategy: str,
    containers: tuple[str, ...],
    caller_index: int | None,
    functions: list[FunctionRecord],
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
        if name.startswith("~") or (containers and name == containers[-1]):
            kind = "constructor"
        elif containers or (explicit_qname and "::" in explicit_qname):
            kind = "method"
        if caller_index is not None:
            return name, "nested", f"{functions[caller_index].qualified_name}.{name}"
        if explicit_qname and "::" in explicit_qname:
            prefix = "::".join(containers)
            qname = f"{prefix}::{explicit_qname}" if (prefix and not explicit_qname.startswith(prefix + "::")) else explicit_qname
            return name, kind, qname
        if containers:
            return name, kind, "::".join((*containers, name))
        return name, kind, name

    if caller_index is not None:
        return name, "nested", f"{functions[caller_index].qualified_name}.{name}"
    if explicit_qname:
        return name, kind, explicit_qname
    if containers:
        if kind == "function":
            kind = "method"
        return name, kind, ".".join((*containers, name))
    return name, kind, name


def _extract_binding_function(
    node: Any,
    data: bytes,
    containers: tuple[str, ...],
    caller_index: int | None,
    functions: list[FunctionRecord],
    config: LanguageConfig,
) -> tuple[FunctionRecord, Any] | None:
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
            prop = left.child_by_field_name("property")
            if prop is None:
                return None
            name = _node_text(prop, data).strip()
        else:
            return None
    else:
        return None

    if not name:
        return None
    if caller_index is not None:
        kind = "nested"
        qname = f"{functions[caller_index].qualified_name}.{name}"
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
        signature=sig,
        body_text=body_text,
        body_truncated=truncated,
        parent_index=caller_index,
    )
    return record, value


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
            if dotted:
                results.append(ImportRecord(f"{prefix}{dotted}", "relative", line))
            else:
                imported = _python_imported_names(node, data)
                if imported:
                    for item in imported:
                        results.append(ImportRecord(f"{prefix}{item}", "relative", line))
                elif prefix:
                    results.append(ImportRecord(prefix, "relative", line))
            return results
        mod_text = _node_text(mod_node, data).strip()
        if mod_text:
            results.append(ImportRecord(mod_text, "absolute", line))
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
        name_node = callee.child_by_field_name("name")
        scope_node = callee.child_by_field_name("scope")
        if name_node is None:
            return None
        name = _node_text(name_node, data).strip()
        qual = _collapse_ws(_node_text(scope_node, data), MAX_QUALIFIER_CHARS) if scope_node is not None else None
        return (name, qual, True) if name else None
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
    return CallRecord(
        callee_name=callee_name,
        qualifier=qualifier,
        is_member=is_member,
        line=node.start_point[0] + 1,
        caller_index=caller_index,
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


def _normalize_type_text(raw: str) -> str | None:
    text = raw.strip()
    if not text or any(ch in text for ch in ("\n", ";", "{", "}", "(")):
        return None
    if text.startswith(":"):
        text = text[1:].strip()
    if "|" in text:
        parts = [p.strip() for p in text.split("|")]
        non_null = [p for p in parts if p and p not in ("None", "null", "undefined", "nil")]
        if not non_null:
            return None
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
        return _normalize_type_text(inner)
    if "<" in text:
        text = text.split("<", 1)[0].strip()
    if "[" in text:
        text = text.split("[", 1)[0].strip()
    text = text.rstrip("*&?!").strip()
    if not text:
        return None
    short = text.rsplit("::", 1)[-1].rsplit(".", 1)[-1].rsplit("\\", 1)[-1].strip()
    if not short or short in PRIMITIVE_OR_PLACEHOLDER_TYPES:
        return None
    if not short.isidentifier():
        return None
    return short


def _extract_new_type(node: Any, data: bytes, lang: str) -> str | None:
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
            return _normalize_type_text(_node_text(tnode, data)) if tnode is not None else None
        if ctype == "new_expression":
            tnode = cur.child_by_field_name("constructor") or cur.child_by_field_name("type")
            return _normalize_type_text(_node_text(tnode, data)) if tnode is not None else None
        if ctype == "composite_literal" and lang == "go":
            tnode = cur.child_by_field_name("type")
            return _normalize_type_text(_node_text(tnode, data)) if tnode is not None else None
        if ctype == "call_expression" and lang == "go":
            fn = cur.child_by_field_name("function")
            args = cur.child_by_field_name("arguments")
            if fn is not None and _node_text(fn, data).strip() == "new" and args is not None:
                if args.named_children:
                    return _normalize_type_text(_node_text(args.named_children[0], data))
            return None
        if ctype == "call" and lang == "python":
            fn = cur.child_by_field_name("function")
            if fn is not None:
                raw = _node_text(fn, data).strip()
                leaf = raw.rsplit(".", 1)[-1].strip()
                if leaf and leaf[0].isupper():
                    return _normalize_type_text(leaf)
            return None
        if ctype == "struct_expression" and lang == "rust":
            nnode = cur.child_by_field_name("name")
            return _normalize_type_text(_node_text(nnode, data)) if nnode is not None else None
        if ctype == "identifier" and lang == "rust":
            raw = _node_text(cur, data).strip()
            if raw and raw[0].isupper():
                return _normalize_type_text(raw)
            return None
        if ctype == "call_expression" and lang == "rust":
            fn = cur.child_by_field_name("function")
            if fn is not None and fn.type == "scoped_identifier":
                pnode = fn.child_by_field_name("path")
                if pnode is not None:
                    raw = _node_text(pnode, data).strip()
                    short = raw.rsplit("::", 1)[-1].strip()
                    if short and short[0].isupper():
                        return _normalize_type_text(short)
            return None
        if ctype == "call_expression" and lang == "kotlin":
            if cur.named_children:
                head = _node_text(cur.named_children[0], data).strip().rsplit(".", 1)[-1]
                if head and head[0].isupper():
                    return _normalize_type_text(head)
            return None
        if ctype in ("cast_expression", "as_expression"):
            tnode = cur.child_by_field_name("type")
            return _normalize_type_text(_node_text(tnode, data)) if tnode is not None else None
        return None
    return None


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


def _extract_binding_from_node(
    node: Any,
    data: bytes,
    lang: str,
    target: dict[str, str],
) -> None:
    ntype = node.type

    if lang == "java":
        if ntype in ("formal_parameter", "spread_parameter", "catch_formal_parameter", "enhanced_for_statement"):
            tnode = node.child_by_field_name("type")
            nnode = node.child_by_field_name("name")
            if tnode is not None and nnode is not None:
                tname = _normalize_type_text(_node_text(tnode, data))
                vname = _node_text(nnode, data).strip()
                if tname and vname:
                    target[vname] = tname
            return
        if ntype in ("local_variable_declaration", "field_declaration"):
            tnode = node.child_by_field_name("type")
            decl_type = _normalize_type_text(_node_text(tnode, data)) if tnode is not None else None
            for child in node.named_children:
                if child.type == "variable_declarator":
                    nnode = child.child_by_field_name("name")
                    if nnode is None:
                        continue
                    vname = _node_text(nnode, data).strip()
                    if not vname:
                        continue
                    vtype = decl_type
                    if vtype is None:
                        vnode = child.child_by_field_name("value")
                        if vnode is not None:
                            vtype = _extract_new_type(vnode, data, lang)
                    if vtype:
                        target[vname] = vtype
            return
        if ntype == "assignment_expression":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if left is not None and right is not None:
                vtype = _extract_new_type(right, data, lang)
                if vtype:
                    if left.type == "identifier":
                        target[_node_text(left, data).strip()] = vtype
                    elif left.type == "field_access":
                        obj = left.child_by_field_name("object")
                        fld = left.child_by_field_name("field")
                        if obj is not None and fld is not None and _node_text(obj, data).strip() == "this":
                            target[_node_text(fld, data).strip()] = vtype
            return

    elif lang == "go":
        if ntype in ("parameter_declaration", "variadic_parameter_declaration", "field_declaration"):
            tnode = node.child_by_field_name("type")
            tname = _normalize_type_text(_node_text(tnode, data)) if tnode is not None else None
            if tname:
                for idx, child in enumerate(node.children):
                    if node.field_name_for_child(idx) == "name":
                        vname = _node_text(child, data).strip()
                        if vname:
                            target[vname] = tname
            return
        if ntype == "var_spec":
            tnode = node.child_by_field_name("type")
            tname = _normalize_type_text(_node_text(tnode, data)) if tnode is not None else None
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
                    if vname:
                        target[vname] = tname
            elif val_node is not None:
                vals = val_node.named_children if val_node.type == "expression_list" else [val_node]
                for vname, rhs in zip(names, vals):
                    vtype = _extract_new_type(rhs, data, lang)
                    if vname and vtype:
                        target[vname] = vtype
            return
        if ntype in ("short_var_declaration", "assignment_statement"):
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if left is not None and right is not None:
                litems = left.named_children if left.type == "expression_list" else [left]
                ritems = right.named_children if right.type == "expression_list" else [right]
                for lhs, rhs in zip(litems, ritems):
                    if lhs.type == "identifier":
                        vtype = _extract_new_type(rhs, data, lang)
                        if vtype:
                            target[_node_text(lhs, data).strip()] = vtype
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
                tname = _normalize_type_text(_node_text(tnode, data))
                vname = _node_text(nnode, data).strip()
                if tname and vname:
                    target[vname] = tname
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
            vtype = _normalize_type_text(_node_text(tnode, data)) if tnode is not None else None
            if vtype is None and right is not None:
                vtype = _extract_new_type(right, data, lang)
            if vtype:
                target[vname] = vtype
            return

    elif lang in ("javascript", "typescript", "tsx"):
        if ntype in ("required_parameter", "optional_parameter"):
            pnode = node.child_by_field_name("pattern")
            tnode = node.child_by_field_name("type")
            if pnode is not None and pnode.type == "identifier" and tnode is not None:
                tname = _normalize_type_text(_node_text(tnode, data))
                vname = _node_text(pnode, data).strip()
                if tname and vname:
                    target[vname] = tname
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
            vtype = _normalize_type_text(_node_text(tnode, data)) if tnode is not None else None
            if vtype is None and vnode is not None:
                vtype = _extract_new_type(vnode, data, lang)
            if vtype:
                target[vname] = vtype
            return
        if ntype == "assignment_expression":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if left is not None and right is not None and left.type == "identifier":
                vtype = _extract_new_type(right, data, lang)
                if vtype:
                    target[_node_text(left, data).strip()] = vtype
            return

    elif lang in ("cpp", "c"):
        if ntype in ("parameter_declaration", "declaration", "field_declaration"):
            tnode = node.child_by_field_name("type")
            decl_type = _normalize_type_text(_node_text(tnode, data)) if tnode is not None else None
            for idx, child in enumerate(node.children):
                if node.field_name_for_child(idx) != "declarator":
                    continue
                vname = _cpp_var_name(child, data)
                if not vname:
                    continue
                vtype = decl_type
                if vtype is None and child.type == "init_declarator":
                    val = child.child_by_field_name("value")
                    if val is not None:
                        vtype = _extract_new_type(val, data, lang)
                if vtype:
                    target[vname] = vtype
            return

    elif lang == "rust":
        if ntype == "parameter":
            pnode = node.child_by_field_name("pattern")
            tnode = node.child_by_field_name("type")
            if pnode is not None and pnode.type == "identifier" and tnode is not None:
                tname = _normalize_type_text(_node_text(tnode, data))
                vname = _node_text(pnode, data).strip()
                if tname and vname:
                    target[vname] = tname
            return
        if ntype == "field_declaration":
            nnode = node.child_by_field_name("name")
            tnode = node.child_by_field_name("type")
            if nnode is not None and tnode is not None:
                tname = _normalize_type_text(_node_text(tnode, data))
                vname = _node_text(nnode, data).strip()
                if tname and vname:
                    target[vname] = tname
            return
        if ntype == "let_declaration":
            pnode = node.child_by_field_name("pattern")
            tnode = node.child_by_field_name("type")
            vnode = node.child_by_field_name("value")
            if pnode is None or pnode.type != "identifier":
                return
            vname = _node_text(pnode, data).strip()
            vtype = _normalize_type_text(_node_text(tnode, data)) if tnode is not None else None
            if vtype is None and vnode is not None:
                vtype = _extract_new_type(vnode, data, lang)
            if vname and vtype:
                target[vname] = vtype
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
) -> dict[str, dict[str, str]]:
    lang = config.name
    fields_by_class: dict[str, dict[str, str]] = {}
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
                    flist = tnode.child_by_field_name("field_declaration_list")
                    if flist is None:
                        for ch in tnode.named_children:
                            if ch.type == "field_declaration_list":
                                flist = ch
                                break
                    if flist is not None:
                        for fnode in flist.named_children:
                            if fnode.type == "field_declaration":
                                _extract_binding_from_node(fnode, data, lang, fmap)
            continue

        if lang == "rust" and ntype == "struct_item":
            nnode = node.child_by_field_name("name")
            bnode = node.child_by_field_name("body")
            if nnode is not None and bnode is not None:
                sname = _node_text(nnode, data).strip()
                if sname:
                    fmap = fields_by_class.setdefault(sname, {})
                    for fnode in bnode.named_children:
                        if fnode.type == "field_declaration":
                            _extract_binding_from_node(fnode, data, lang, fmap)
            continue

        if ntype in cls_types:
            cname = _container_name(node, data)
            next_cls = cname if cname else cur_cls
            if next_cls:
                fmap = fields_by_class.setdefault(next_cls, {})
                if lang == "java" and ntype == "record_declaration":
                    params = node.child_by_field_name("parameters")
                    if params is not None:
                        for ch in params.named_children:
                            _extract_binding_from_node(ch, data, lang, fmap)
                elif lang == "kotlin":
                    for ch in node.named_children:
                        if ch.type == "primary_constructor":
                            for cp in ch.named_children:
                                _extract_binding_from_node(cp, data, lang, fmap)
            children = node.named_children
            for idx in range(len(children) - 1, -1, -1):
                stack.append((children[idx], next_cls, False))
            continue

        if ntype in fn_types:
            if cur_cls and lang == "python":
                nnode = node.child_by_field_name("name")
                if nnode is not None and _node_text(nnode, data).strip() == "__init__":
                    init_params: dict[str, str] = {}
                    pnode = node.child_by_field_name("parameters")
                    if pnode is not None:
                        for ch in pnode.named_children:
                            _extract_binding_from_node(ch, data, lang, init_params)
                    fmap = fields_by_class.setdefault(cur_cls, {})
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
                                        atype = _normalize_type_text(_node_text(tnode, data)) if tnode is not None else None
                                        if atype is None and right is not None:
                                            if right.type == "identifier":
                                                atype = init_params.get(_node_text(right, data).strip())
                                            else:
                                                atype = _extract_new_type(right, data, lang)
                                        if aname and atype:
                                            fmap[aname] = atype
                            bch = bn.named_children
                            for bi in range(len(bch) - 1, -1, -1):
                                bstack.append(bch[bi])
            elif cur_cls and lang in ("javascript", "typescript", "tsx"):
                nnode = node.child_by_field_name("name")
                if nnode is not None and _node_text(nnode, data).strip() == "constructor":
                    ctor_params: dict[str, str] = {}
                    pnode = node.child_by_field_name("parameters")
                    if pnode is not None:
                        for ch in pnode.named_children:
                            _extract_binding_from_node(ch, data, lang, ctor_params)
                    fmap = fields_by_class.setdefault(cur_cls, {})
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
                                        atype = (
                                            ctor_params.get(_node_text(right, data).strip())
                                            if right.type == "identifier"
                                            else _extract_new_type(right, data, lang)
                                        )
                                        if aname and atype:
                                            fmap[aname] = atype
                            bch = bn.named_children
                            for bi in range(len(bch) - 1, -1, -1):
                                bstack.append(bch[bi])
            continue

        if cur_cls and not in_fn:
            fmap = fields_by_class.setdefault(cur_cls, {})
            if lang == "java" and ntype == "field_declaration":
                _extract_binding_from_node(node, data, lang, fmap)
                continue
            if lang == "python" and ntype == "assignment":
                _extract_binding_from_node(node, data, lang, fmap)
                continue
            if lang in ("javascript", "typescript", "tsx") and ntype in ("public_field_definition", "field_definition"):
                _extract_binding_from_node(node, data, lang, fmap)
                continue
            if lang in ("cpp", "c") and ntype == "field_declaration":
                _extract_binding_from_node(node, data, lang, fmap)
                continue
            if lang == "kotlin" and ntype == "property_declaration":
                _extract_binding_from_node(node, data, lang, fmap)
                continue
            if lang == "csharp" and ntype in ("field_declaration", "property_declaration"):
                if ntype == "field_declaration":
                    for ch in node.named_children:
                        if ch.type == "variable_declaration":
                            _extract_binding_from_node(ch, data, lang, fmap)
                else:
                    _extract_binding_from_node(node, data, lang, fmap)
                continue

        children = node.named_children
        for idx in range(len(children) - 1, -1, -1):
            stack.append((children[idx], cur_cls, in_fn))

    return fields_by_class


def _collect_function_var_types(
    fn_node: Any,
    data: bytes,
    config: LanguageConfig,
) -> dict[str, str]:
    lang = config.name
    fn_types = set(config.function_types)
    cls_types = set(config.class_types)
    var_types: dict[str, str] = {}

    if lang == "cpp" or lang == "c":
        decl = fn_node.child_by_field_name("declarator")
        if decl is not None:
            pstack = [decl]
            while pstack:
                cur = pstack.pop()
                if cur.type == "parameter_declaration":
                    _extract_binding_from_node(cur, data, lang, var_types)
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
                _extract_binding_from_node(cur, data, lang, var_types)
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
        return var_types

    bstack: list[Any] = [body]
    while bstack:
        cur = bstack.pop()
        ctype = cur.type
        if cur is not body and (ctype in fn_types or ctype in cls_types):
            continue
        _extract_binding_from_node(cur, data, lang, var_types)
        ch = cur.named_children
        for i in range(len(ch) - 1, -1, -1):
            bstack.append(ch[i])

    return var_types


def _classify_member_receiver(
    qualifier: str | None,
    enclosing_class: str | None,
    go_recv_var: str | None,
    var_types: dict[str, str],
    class_fields: dict[str, dict[str, str]],
) -> tuple[str | None, bool]:
    if not qualifier:
        return None, False
    q = qualifier.strip()
    while q.startswith("(") and q.endswith(")") and len(q) > 2:
        q = q[1:-1].strip()
    if q.startswith(("*", "&")) and len(q) > 1:
        q = q[1:].strip()

    if q in SELF_RECEIVER_NAMES or (q.startswith("super(") and q.endswith(")")):
        return None, True
    if go_recv_var and q == go_recv_var:
        return None, True
    if enclosing_class and q == enclosing_class:
        return None, True

    own_fields = class_fields.get(enclosing_class, {}) if enclosing_class else {}
    for prefix in ("this.", "self.", "this->"):
        if q.startswith(prefix):
            rest = q[len(prefix) :]
            if rest.isidentifier():
                return own_fields.get(rest), False
            return None, False
    if go_recv_var and q.startswith(f"{go_recv_var}."):
        rest = q[len(go_recv_var) + 1 :]
        if rest.isidentifier():
            return own_fields.get(rest), False
        return None, False

    if q.isidentifier() or (q.startswith("$") and q[1:].isidentifier()):
        if q in var_types:
            return var_types[q], False
        if q in own_fields:
            return own_fields[q], False

    return None, False


def _push_children(
    stack: list[tuple[Any, int | None, tuple[str, ...], str | None, str | None, dict[str, str]]],
    node: Any,
    caller_index: int | None,
    containers: tuple[str, ...],
    enclosing_class: str | None,
    go_recv_var: str | None,
    var_types: dict[str, str],
) -> None:
    children = node.named_children
    for idx in range(len(children) - 1, -1, -1):
        stack.append((children[idx], caller_index, containers, enclosing_class, go_recv_var, var_types))


def _walk_tree(
    root: Any,
    data: bytes,
    config: LanguageConfig,
) -> tuple[list[FunctionRecord], list[ImportRecord], list[CallRecord], bool, str | None]:
    functions: list[FunctionRecord] = []
    imports: list[ImportRecord] = []
    calls: list[CallRecord] = []
    capped = False

    package_name = _extract_package_name(root, data, config)
    class_fields = _collect_file_class_fields(root, data, config)

    fn_types = set(config.function_types)
    bind_types = set(config.binding_function_types)
    cls_types = set(config.class_types)
    imp_types = set(config.import_types)
    call_types = set(config.call_types)
    import_fn = IMPORT_STRATEGIES.get(config.import_strategy, _generic_imports)

    stack: list[tuple[Any, int | None, tuple[str, ...], str | None, str | None, dict[str, str]]] = [
        (root, None, (), None, None, {})
    ]
    while stack:
        node, caller_index, containers, enclosing_class, go_recv_var, var_types = stack.pop()
        ntype = node.type

        if ntype in fn_types:
            next_caller = caller_index
            next_enclosing = enclosing_class
            next_go_recv = go_recv_var
            if config.name == "go" and ntype == "method_declaration":
                rvar, rtype = _go_receiver_info(node, data)
                next_go_recv = rvar
                if rtype:
                    next_enclosing = rtype
            elif config.function_name_strategy == "cpp_declarator":
                _short, full_q = _cpp_declarator_name(node, data)
                if full_q and "::" in full_q:
                    next_enclosing = full_q.rsplit("::", 1)[0].rsplit("::", 1)[-1]
            fn_vars = _collect_function_var_types(node, data, config)
            next_vars = {**var_types, **fn_vars} if var_types else fn_vars

            if len(functions) < MAX_FUNCTIONS_PER_FILE:
                name, kind, qname = _resolve_function_name(
                    node, data, config.function_name_strategy, containers, caller_index, functions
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
                        signature=sig,
                        body_text=body_text,
                        body_truncated=truncated,
                        parent_index=caller_index,
                    )
                )
            else:
                capped = True
            _push_children(stack, node, next_caller, containers, next_enclosing, next_go_recv, next_vars)
            continue

        if ntype in bind_types:
            bound = _extract_binding_function(
                node, data, containers, caller_index, functions, config
            )
            if bound is not None:
                record, value_node = bound
                fn_vars = _collect_function_var_types(value_node, data, config)
                next_vars = {**var_types, **fn_vars} if var_types else fn_vars
                next_caller = caller_index
                if len(functions) < MAX_FUNCTIONS_PER_FILE:
                    next_caller = len(functions)
                    functions.append(record)
                else:
                    capped = True
                _push_children(stack, value_node, next_caller, containers, enclosing_class, go_recv_var, next_vars)
                continue

        if ntype in cls_types:
            if config.import_strategy == "rust_use" and ntype == "mod_item":
                if node.child_by_field_name("body") is None:
                    mod_name = _container_name(node, data)
                    if mod_name:
                        imports.append(
                            ImportRecord(raw=mod_name, kind="relative", line=node.start_point[0] + 1)
                        )
                    continue
            cname = _container_name(node, data)
            next_containers = (*containers, cname) if cname else containers
            next_enclosing = cname if cname else enclosing_class
            _push_children(stack, node, caller_index, next_containers, next_enclosing, go_recv_var, var_types)
            continue

        if ntype in imp_types:
            imports.extend(import_fn(node, data))
            if ntype == "export_statement":
                _push_children(stack, node, caller_index, containers, enclosing_class, go_recv_var, var_types)
            continue

        if ntype in call_types:
            if config.import_strategy == "js_import":
                req_imp = _js_call_import(node, data)
                if req_imp is not None:
                    imports.append(req_imp)
            elif config.name == "ruby":
                rb_imp = _ruby_require_import(node, data)
                if rb_imp is not None:
                    imports.append(rb_imp)
            call_rec = _extract_call(node, data, config, caller_index)
            if call_rec is not None:
                if call_rec.is_member:
                    rtype, is_self = _classify_member_receiver(
                        call_rec.qualifier,
                        enclosing_class,
                        go_recv_var,
                        var_types,
                        class_fields,
                    )
                    call_rec.receiver_type = rtype
                    call_rec.receiver_is_self = is_self
                if len(calls) < MAX_CALLS_PER_FILE:
                    calls.append(call_rec)
                else:
                    capped = True
            _push_children(stack, node, caller_index, containers, enclosing_class, go_recv_var, var_types)
            continue

        _push_children(stack, node, caller_index, containers, enclosing_class, go_recv_var, var_types)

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

    if cfg.tier == "file" or not cfg.grammar:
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

    try:
        functions, imports, calls, capped, package_name = _walk_tree(tree.root_node, data, cfg)
        parse_error = "extraction capped" if capped else None
        return FileExtraction(
            path=rel_path,
            language=cfg.name,
            tier=cfg.tier,
            functions=functions,
            imports=imports,
            calls=calls,
            parse_ok=True,
            parse_error=parse_error,
            line_count=line_count,
            token_estimate=token_estimate,
            package_name=package_name,
        )
    except Exception as exc:
        logger.warning("extraction error for %s: %s", rel_path, exc)
        return FileExtraction(
            path=rel_path,
            language=cfg.name,
            tier=cfg.tier,
            parse_ok=False,
            parse_error=f"{type(exc).__name__}: {exc}",
            line_count=line_count,
            token_estimate=token_estimate,
        )
