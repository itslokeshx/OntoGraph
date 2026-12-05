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


def _push_children(
    stack: list[tuple[Any, int | None, tuple[str, ...]]],
    node: Any,
    caller_index: int | None,
    containers: tuple[str, ...],
) -> None:
    children = node.named_children
    for idx in range(len(children) - 1, -1, -1):
        stack.append((children[idx], caller_index, containers))


def _walk_tree(
    root: Any,
    data: bytes,
    config: LanguageConfig,
) -> tuple[list[FunctionRecord], list[ImportRecord], list[CallRecord], bool]:
    functions: list[FunctionRecord] = []
    imports: list[ImportRecord] = []
    calls: list[CallRecord] = []
    capped = False

    fn_types = set(config.function_types)
    bind_types = set(config.binding_function_types)
    cls_types = set(config.class_types)
    imp_types = set(config.import_types)
    call_types = set(config.call_types)
    import_fn = IMPORT_STRATEGIES.get(config.import_strategy, _generic_imports)

    stack: list[tuple[Any, int | None, tuple[str, ...]]] = [(root, None, ())]
    while stack:
        node, caller_index, containers = stack.pop()
        ntype = node.type

        if ntype in fn_types:
            next_caller = caller_index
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
            _push_children(stack, node, next_caller, containers)
            continue

        if ntype in bind_types:
            bound = _extract_binding_function(
                node, data, containers, caller_index, functions, config
            )
            if bound is not None:
                record, value_node = bound
                next_caller = caller_index
                if len(functions) < MAX_FUNCTIONS_PER_FILE:
                    next_caller = len(functions)
                    functions.append(record)
                else:
                    capped = True
                _push_children(stack, value_node, next_caller, containers)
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
            _push_children(stack, node, caller_index, next_containers)
            continue

        if ntype in imp_types:
            imports.extend(import_fn(node, data))
            if ntype == "export_statement":
                _push_children(stack, node, caller_index, containers)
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
                if len(calls) < MAX_CALLS_PER_FILE:
                    calls.append(call_rec)
                else:
                    capped = True
            _push_children(stack, node, caller_index, containers)
            continue

        _push_children(stack, node, caller_index, containers)

    return functions, imports, calls, capped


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
        functions, imports, calls, capped = _walk_tree(tree.root_node, data, cfg)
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
