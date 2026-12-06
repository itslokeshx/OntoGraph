from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass, field
from html import unescape
from pathlib import PurePosixPath
import re

WEB_JS = frozenset({"javascript", "typescript", "tsx"})
HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
INTERACTIVE = frozenset({"button", "a", "form", "input"})
EVENTS = frozenset({"onClick", "onSubmit", "onChange"})
CALLABLE = frozenset({"arrow_function", "function_expression", "function_declaration", "generator_function",
                      "generator_function_declaration", "method_definition", "function_definition"})
JSONC = re.compile(r'"(?:[^"\\]|\\[\s\S])*"|/\*[\s\S]*?\*/|//[^\r\n]*')
PARAMETER = re.compile(r"(?::[\w-]+|\{[\w-]+\}|\$\{[^{}\r\n]+\}|\[[\w-]+\])")


def clean_jsonc(source):
    source = JSONC.sub(lambda m: m[0] if m[0].startswith('"') else " ", source).lstrip("\ufeff")
    return re.sub(r'"(?:[^"\\]|\\[\s\S])*"|,(?=\s*[}\]])',
                  lambda m: "" if m[0] == "," else m[0], source)


def normalize_route(path):
    if not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
        return None
    path = path.split("?", 1)[0].split("#", 1)[0]
    segments = []
    for part in path.strip("/").split("/"):
        if not part:
            continue
        if PARAMETER.fullmatch(part):
            segments.append(":param")
        elif re.fullmatch(r"[\w.%~@+-]+", part) and part not in {".", ".."}:
            segments.append(part)
        else:
            return None
    return "/" + "/".join(segments)


def join_route(prefix, path):
    return normalize_route(prefix.rstrip("/") + "/" + path.lstrip("/"))


def span(node):
    return [node.start_byte, node.end_byte]


def field_node(node, name):
    return node.child_by_field_name(name) if node is not None else None


def named(node):
    return [child for child in node.named_children if not child.is_extra] if node is not None else []


def text(node):
    return node.text.decode("utf-8", "replace").strip() if node is not None else ""


def literal(node, *, python=False):
    if node is None or node.type not in {"string", "template_string"}:
        return None
    raw = node.text.decode("utf-8", "replace")
    if python:
        try:
            value = ast.literal_eval(raw)
        except (ValueError, SyntaxError, RecursionError):
            return None
        return value if isinstance(value, str) else None
    if len(raw) < 2 or "\\" in raw or raw[-1] != raw[0] or node.has_error:
        return None
    return raw[1:-1]


def member(node):
    if node is not None and node.type in {"member_expression", "attribute"}:
        return field_node(node, "object"), field_node(node, "property") or field_node(node, "attribute")
    return None, None


def properties(node):
    return {literal(field_node(item, "key")) or text(field_node(item, "key")): field_node(item, "value")
            for item in named(node) if item.type == "pair"}


def literal_attribute(node):
    if node.type == "jsx_expression":
        children = named(node)
        return literal(children[0]) if len(children) == 1 else None
    return literal(node)


def keywords(args):
    return {text(field_node(arg, "name")): field_node(arg, "value")
            for arg in args if arg.type == "keyword_argument"}


def reference(node):
    if node is None:
        return None
    if node.type in {"identifier", "shorthand_property_identifier"}:
        return ["local", text(node)]
    if node.type in CALLABLE:
        return ["span", node.start_byte]
    obj, attr = member(node)
    if obj is not None and obj.type == "identifier" and attr is not None:
        return ["member", text(obj), text(attr)]
    return None


def required(node):
    if node is None or node.type != "call_expression" or text(field_node(node, "function")) != "require":
        return None
    args = named(field_node(node, "arguments"))
    return literal(args[0]) if len(args) == 1 else None


def declarations(root):
    for child in named(root):
        node = field_node(child, "declaration") if child.type == "export_statement" else child
        if node is None:
            continue
        if node.type in {"lexical_declaration", "variable_declaration"}:
            yield from named(node)
        elif node.type == "expression_statement":
            yield from named(node)
        else:
            yield node


def js_bindings(root):
    bindings = {}
    for node in declarations(root):
        name = field_node(node, "name")
        if name is None or name.type != "identifier":
            continue
        if node.type == "variable_declarator":
            bindings[text(name)] = reference(field_node(node, "value"))
        elif node.type in {"function_declaration", "generator_function_declaration", "class_declaration"}:
            bindings[text(name)] = reference(node)
    return bindings


def js_imports(root):
    imports = {}
    for node in named(root):
        if node.type != "import_statement" or any(c.type == "type" for c in node.children):
            continue
        source = literal(field_node(node, "source"))
        if source is None:
            continue
        clause = next((c for c in named(node) if c.type == "import_clause"), None)
        for item in named(clause):
            if item.type == "identifier":
                imports[text(item)] = [source, "default"]
            elif item.type == "namespace_import":
                imports[text(named(item)[-1])] = [source, "*"]
            elif item.type == "named_imports":
                for specifier in named(item):
                    if any(c.type == "type" for c in specifier.children):
                        continue
                    name = field_node(specifier, "name")
                    imports[text(field_node(specifier, "alias") or name)] = [source, literal(name) or text(name)]
    for node in declarations(root):
        if node.type != "variable_declarator":
            continue
        name = field_node(node, "name")
        value = field_node(node, "value")
        obj, attr = member(value)
        source = required(value) or required(obj)
        if source is None or name is None:
            continue
        if name.type == "identifier":
            imports[text(name)] = [source, text(attr) or "*"]
        elif name.type == "object_pattern":
            for item in named(name):
                if item.type == "shorthand_property_identifier_pattern":
                    imports[text(item)] = [source, text(item)]
                elif item.type == "pair_pattern" and field_node(item, "value") is not None:
                    imports[text(field_node(item, "value"))] = [source, text(field_node(item, "key"))]
    return imports


def js_exports(root):
    exports = {}
    stars = []
    for node in named(root):
        if node.type != "export_statement" or any(c.type == "type" for c in node.children):
            continue
        source = literal(field_node(node, "source"))
        clause = next((c for c in named(node) if c.type == "export_clause"), None)
        if clause is not None:
            for spec in named(clause):
                if any(c.type == "type" for c in spec.children):
                    continue
                name_node = field_node(spec, "name")
                name = literal(name_node) or text(name_node)
                alias = field_node(spec, "alias")
                exports[literal(alias) or text(alias) or name] = ["import", source, name] if source else ["local", name]
            continue
        if source and any(c.type == "*" for c in node.children):
            stars.append(source)
            continue
        declaration = field_node(node, "declaration") or field_node(node, "value")
        if declaration is None:
            continue
        if any(c.type == "default" for c in node.children):
            exports["default"] = reference(declaration)
        elif declaration.type in {"lexical_declaration", "variable_declaration"}:
            for item in named(declaration):
                name = field_node(item, "name")
                if name is not None and name.type == "identifier":
                    exports[text(name)] = ["local", text(name)]
        else:
            name = text(field_node(declaration, "name"))
            if name:
                exports[name] = ["local", name]
    exports_alias = True
    for node in declarations(root):
        if node.type != "assignment_expression":
            continue
        left = re.sub(r"\s+", "", text(field_node(node, "left")))
        right = field_node(node, "right")
        if right is None:
            continue
        if left == "module.exports":
            exports_alias = text(right) == "exports"
            if exports_alias:
                continue
            exports.clear()
            exports["default"] = reference(right) or (["import", required(right), "*"] if required(right) else None)
            if right.type == "object":
                for item in named(right):
                    if item.type == "shorthand_property_identifier":
                        exports[text(item)] = reference(item)
                    elif item.type == "pair":
                        key = field_node(item, "key")
                        if key is not None and key.type in {"property_identifier", "string"}:
                            exports[literal(key) or text(key)] = reference(field_node(item, "value"))
                    elif item.type == "method_definition":
                        exports[text(field_node(item, "name"))] = reference(item)
        elif left.startswith("module.exports.") or (exports_alias and left.startswith("exports.")):
            name = left.rsplit(".", 1)[-1]
            if name.isidentifier() and left.count(".") == (2 if left.startswith("module.") else 1):
                exports[name] = reference(right)
    return exports, stars


def python_imports(root):
    imports = {}
    for node in named(root):
        if node.type not in {"import_statement", "import_from_statement"}:
            continue
        module = field_node(node, "module_name")
        for item in node.children_by_field_name("name"):
            original = field_node(item, "name") if item.type == "aliased_import" else item
            name = text(original)
            alias = text(field_node(item, "alias")) or (name if module is not None else name.split(".")[0])
            imports[alias] = [text(module), name] if module is not None else [name, "*"]
    return imports


def imported_value(node, imports):
    obj, attr = member(node)
    if attr is not None:
        binding = imports.get(text(obj))
        if binding and binding[1] in {"*", "default"}:
            return binding[0], text(attr)
        return required(obj), text(attr)
    value = imports.get(text(node))
    return tuple(value) if value else (required(node), "default")


def module_routers(root, imports, python):
    routers = {}
    clients = set()
    for node in declarations(root):
        if node.type not in {"assignment", "variable_declarator"}:
            continue
        name = field_node(node, "left" if python else "name")
        value = field_node(node, "right" if python else "value")
        if name is None or name.type != "identifier" or value is None or value.type not in {"call", "call_expression"}:
            continue
        module, constructor = imported_value(field_node(value, "function"), imports)
        args = named(field_node(value, "arguments"))
        if python and module == "fastapi" and constructor in {"FastAPI", "APIRouter"}:
            prefix = keywords(args).get("prefix")
            path = literal(prefix, python=True) if prefix is not None else "/"
            if normalize_route(path) is not None:
                routers[text(name)] = [constructor == "FastAPI", normalize_route(path)]
        elif not python and module == "express" and constructor in {"default", "*", "Router"}:
            routers[text(name)] = [constructor != "Router", "/"]
        elif not python and module == "axios" and constructor == "create":
            if not args or (args[0].type == "object" and "baseURL" not in properties(args[0])):
                clients.add(text(name))
    return routers, clients


@dataclass(slots=True)
class WebFacts:
    path: str = ""
    imports: dict = field(default_factory=dict)
    exports: dict = field(default_factory=dict)
    stars: list = field(default_factory=list)
    routers: dict = field(default_factory=dict)
    clients: set = field(default_factory=set)
    sites: list = field(default_factory=list)
    bindings: dict | None = None
    inline_handlers: dict = field(default_factory=dict)

    @classmethod
    def from_tree(cls, root, language, path):
        if language not in WEB_JS | {"python"}:
            return None
        python = language == "python"
        imports = python_imports(root) if python else js_imports(root)
        exports, stars = ({}, []) if python else js_exports(root)
        routers, clients = module_routers(root, imports, python)
        return cls(path, imports, exports, stars, routers, clients, bindings=None if python else js_bindings(root))

    def payload(self):
        return {"imports": self.imports, "exports": self.exports, "stars": self.stars,
                "routers": self.routers, "sites": self.sites, "bindings": self.bindings}

    def collect(self, node, language, owner, lexical):
        if node.has_error and node.type != "decorated_definition":
            return
        if language == "python":
            self.collect_python(node)
        elif node.type in {"jsx_opening_element", "jsx_self_closing_element"}:
            self.collect_jsx(node, owner, lexical)
        elif node.type == "call_expression":
            self.collect_js_call(node, owner, lexical)
        elif node.type == "export_statement" and PurePosixPath(self.path).name in {"route.ts", "route.js", "route.tsx", "route.jsx"}:
            self.collect_next_route(node)

    def collect_next_route(self, node):
        parts = PurePosixPath(self.path).parts
        if "app" not in parts or any(child.type in {"default", "type"} for child in node.children):
            return
        segments = [part for part in parts[parts.index("app") + 1:-1]
                    if not (part.startswith("(") and part.endswith(")"))]
        route = normalize_route("/" + "/".join(segments)) if segments and segments[0] == "api" else None
        if not route:
            return
        declaration = field_node(node, "declaration")
        clause = next((child for child in named(node) if child.type == "export_clause"), None)
        if clause is not None:
            methods = [text(field_node(item, "alias") or field_node(item, "name")) for item in named(clause)]
        elif declaration is not None and declaration.type in {"lexical_declaration", "variable_declaration"}:
            methods = [text(field_node(item, "name")) for item in named(declaration)]
        else:
            methods = [text(field_node(declaration, "name"))]
        for method in methods:
            if method in HTTP_METHODS:
                self.sites.append(["route", None, method, route, ["export", method], span(node)])

    def collect_python(self, node):
        if node.type == "decorated_definition":
            definition = field_node(node, "definition")
            if definition is not None and definition.type == "function_definition":
                for decorator in named(node):
                    if decorator.type == "decorator" and named(decorator):
                        self.python_route(named(decorator)[0], reference(definition))
        elif node.type == "call" and (node.parent.type == "module" or node.parent.type == "expression_statement"
                                      and node.parent.parent.type == "module"):
            self.python_route(node, None)

    def python_route(self, node, handler):
        if node.type != "call":
            return
        receiver, method = member(field_node(node, "function"))
        router = text(receiver)
        args = named(field_node(node, "arguments"))
        if router not in self.routers or not args:
            return
        verb = text(method)
        options = keywords(args)
        if handler and verb.upper() in HTTP_METHODS:
            path = normalize_route(literal(options.get("path", args[0]), python=True))
            if path:
                self.sites.append(["route", router, verb.upper(), path, handler, span(node)])
        if verb == "include_router" and handler is None:
            prefix = options.get("prefix")
            path = normalize_route(literal(prefix, python=True)) if prefix is not None else "/"
            target = reference(options.get("router", args[0]))
            if path and target:
                self.sites.append(["mount", router, path, target, span(node)])

    def collect_js_call(self, node, owner, lexical):
        callee = field_node(node, "function")
        receiver, method = member(callee)
        router, verb = text(receiver), text(method)
        args = named(field_node(node, "arguments"))
        if not args:
            return
        if owner is None and router in self.routers and receiver.type == "identifier":
            if verb in {"get", "post", "put", "patch", "delete", "head", "options"} and len(args) >= 2:
                path = normalize_route(literal(args[0]))
                handler = reference(args[-1])
                if path and handler:
                    if handler[0] == "span":
                        self.inline_handlers[handler[1]] = f"{verb.upper()} {path}"
                    self.sites.append(["route", router, verb.upper(), path, handler, span(node)])
            elif verb == "use":
                path = normalize_route(literal(args[0])) if len(args) > 1 else "/"
                ref = reference(args[-1])
                source = required(args[-1])
                if path and (ref or source):
                    self.sites.append(["mount", router, path, ref or ["import", source, "*"], span(node)])
        if owner is None:
            return
        method_name = None
        if text(callee) == "fetch" and callee.type == "identifier" and "fetch" not in lexical:
            if len(args) == 1:
                method_name = "GET"
            elif args[1].type == "object":
                entries = named(args[1])
                if all(item.type in {"pair", "shorthand_property_identifier"} for item in entries) and not any(
                    item.type == "shorthand_property_identifier" and text(item) == "method" for item in entries
                ):
                    options = properties(args[1])
                    method_name = literal(options["method"]) if "method" in options else "GET"
        elif receiver is not None and receiver.type == "identifier" and verb in {"get", "post", "put", "patch", "delete"}:
            binding = lexical.get(router)
            imported = binding is not None and binding.kind == "import" and (
                binding.import_raw == "axios" or router == "api" and binding.import_symbol in {"api", "default"}
            )
            conventional = router in {"axios", "api"} and binding is None
            client = router in self.clients and binding is not None and binding.kind == "local"
            if imported or conventional or client:
                method_name = verb.upper()
        path = normalize_route(literal(args[0]))
        if method_name and method_name.upper() in HTTP_METHODS and path:
            self.sites.append(["request", owner, method_name.upper(), path, span(node)])

    def collect_jsx(self, node, owner, lexical):
        tag = text(field_node(node, "name"))
        if not tag:
            return
        if tag[0].isupper() or "." in tag:
            ref = jsx_reference(tag, lexical)
            if owner is not None and ref:
                self.sites.append(["render", owner, ref, span(node)])
        if tag not in INTERACTIVE:
            return
        attributes = {}
        events = {}
        for attr in node.children_by_field_name("attribute"):
            children = named(attr)
            if attr.type != "jsx_attribute" or len(children) != 2:
                continue
            key, value = text(children[0]), children[1]
            if key in EVENTS and value.type == "jsx_expression" and len(named(value)) == 1:
                event = named(value)[0]
                ref = jsx_reference(text(event), lexical)
                if ref:
                    events[key] = ref
            elif key in {"aria-label", "title", "value", "placeholder"}:
                string = literal_attribute(value)
                if string:
                    attributes[key] = unescape(string)
        label = attributes.get("aria-label") or visible_text(node)
        label = " ".join((label or attributes.get("value") or attributes.get("title")
                          or attributes.get("placeholder") or tag).split())
        self.sites.append(["ui", tag, label or tag, span(node), node.start_point.row + 1, events])


def jsx_reference(name, lexical):
    if not name:
        return None
    root, _, prop = name.partition(".")
    if not root.isidentifier() or (prop and not prop.isidentifier()):
        return None
    binding = lexical.get(root)
    if binding is None:
        return None
    if binding.kind == "fn" and not prop and binding.fn_key:
        return ["lexical", binding.fn_key]
    if binding.kind == "import" and binding.import_raw:
        if prop and binding.import_symbol != "*":
            return None
        return ["import", binding.import_raw, prop or binding.import_symbol or "default"]
    return None


def visible_text(node):
    if node.type != "jsx_opening_element":
        return ""
    pieces = []
    stack = list(reversed(named(node.parent)))
    while stack:
        current = stack.pop()
        if current.type in {"jsx_text", "html_character_reference"}:
            pieces.append(current.text.decode("utf-8", "replace"))
        elif current.type == "jsx_element":
            stack.extend(reversed(named(current)))
        elif current.type == "jsx_expression":
            children = named(current)
            if len(children) == 1:
                pieces.append(literal(children[0]) or "")
    return unescape("".join(pieces))


class WebIndex:
    def __init__(self, modules, find_module, functions):
        self.modules = modules
        self.find_module = find_module
        self.spans = {}
        self.locals = defaultdict(list)
        self.lexical = defaultdict(list)
        for node_id, path, name, qualified, kind, line, start in functions:
            self.spans[path, start] = node_id
            self.lexical[path, f"{qualified.split('#', 1)[0]}@{line}"].append(node_id)
            if kind in {"function", "arrow"} and qualified == name:
                self.locals[path, name].append(node_id)

    def exposes(self, path, name):
        module = self.modules.get(path, {})
        return name in module.get("exports", {}) or (name != "default" and bool(module.get("stars")))

    def exported(self, path, name, depth=0, visited=frozenset()):
        key = (path, name)
        if key in visited:
            return set()
        module = self.modules.get(path, {})
        exports = module.get("exports", {})
        if name in exports:
            return self.symbols(path, exports[name], depth, visited | {key})
        if name in {"default", "*"} or depth == 3:
            return set()
        results = set()
        for source in module.get("stars", ()):
            target = self.find_module(path, source)
            if target:
                results.update(self.exported(target, name, depth + 1, visited | {key}))
        return results

    def symbols(self, path, ref, depth=0, visited=frozenset()):
        module = self.modules.get(path, {})
        imports = module.get("imports", {})
        bindings = module.get("bindings")
        aliases = set()
        while ref and ref[0] == "local" and bindings is not None:
            name = ref[1]
            if name in imports or name in module.get("routers", {}):
                break
            if name in aliases:
                return set()
            aliases.add(name)
            ref = bindings.get(name)
        if not ref:
            return set()
        kind, name, *rest = ref
        if kind == "export":
            return self.exported(path, name, max(0, depth), visited)
        if kind not in {"import", "member", "local"}:
            return {(path, kind, name)}
        if kind == "member" and name in imports and imports[name][1] in {"*", "default"}:
            name, kind = imports[name][0], "import"
        if kind == "local":
            if name not in imports:
                return {(path, kind, name)}
            name, imported = imports[name]
            rest = [imported]
            kind = "import"
        if kind != "import":
            return set()
        target = self.find_module(path, name)
        if target is None or depth == 3:
            return set()
        imported = rest[0]
        if PurePosixPath(target).suffix == ".py":
            return {(target, "local", imported)}
        if imported == "*":
            imported = "default"
        return self.exported(target, imported, depth + 1, visited)

    def functions_for(self, symbols):
        nodes = set()
        for path, kind, value in symbols:
            if kind == "span":
                if (path, value) in self.spans:
                    nodes.add(self.spans[path, value])
            elif kind == "lexical":
                nodes.update(self.lexical[path, value])
            elif kind == "local":
                nodes.update(self.locals[path, value])
        return nodes

    def function(self, path, ref):
        values = self.functions_for(self.symbols(path, ref, -1))
        return next(iter(values)) if len(values) == 1 else None

    def router_prefixes(self):
        mounted = defaultdict(list)
        prefixes = defaultdict(set)
        for path, module in self.modules.items():
            for router, (app, prefix) in module["routers"].items():
                if app:
                    prefixes[path, router].add(prefix)
            for site in module["sites"]:
                if site[0] != "mount":
                    continue
                _, parent, prefix, ref, _ = site
                candidates = [(target, name) for target, kind, name in self.symbols(path, ref, -1)
                              if kind == "local" and name in self.modules.get(target, {}).get("routers", {})]
                if len(candidates) == 1:
                    mounted[path, parent].append((candidates[0], prefix))
        pending = [(key, prefix, {key}) for key, values in prefixes.items() for prefix in values]
        while pending:
            key, prefix, seen = pending.pop()
            for child, mount in mounted.get(key, ()):
                if child in seen:
                    continue
                own_prefix = self.modules[child[0]]["routers"][child[1]][1]
                url = join_route(join_route(prefix, mount), own_prefix)
                if url:
                    prefixes[child].add(url)
                    pending.append((child, url, seen | {child}))
        return prefixes

    def graph(self, ui_node):
        routes = defaultdict(list)
        requests = []
        edges = []
        prefixes = self.router_prefixes()
        for path, module in self.modules.items():
            for site in module["sites"]:
                kind, *args = site
                if kind == "route":
                    router, method, endpoint, handler, location = args
                    target = self.function(path, handler)
                    if target is not None:
                        bases = prefixes[path, router] if router else {"/"}
                        for base in bases:
                            routes[method, join_route(base, endpoint)].append((target, path, location))
                elif kind == "request":
                    requests.append((path, *args))
                elif kind == "render":
                    owner, ref, location = args
                    src = self.spans.get((path, owner))
                    dst = self.function(path, ref)
                    if src is not None and dst is not None:
                        edges.append((src, dst, "RENDERS", path, location, {"component": ref}))
                elif kind == "ui":
                    tag, label, location, line, events = args
                    src = ui_node(path, tag, label, location, line)
                    for event, ref in events.items():
                        dst = self.function(path, ref)
                        if dst is not None:
                            edges.append((src, dst, "UI_BINDS_HANDLER", path, location, {"event": event}))
        for path, owner, method, url, location in requests:
            src = self.spans.get((path, owner))
            matches = routes[method, url]
            if src is None or len({target for target, _, _ in matches}) != 1:
                continue
            for target, backend, backend_site in matches:
                edges.append((src, target, "FETCHES_API_ROUTE", path, location, {
                    "method": method, "path": url, "registration_file": backend, "registration_span": backend_site,
                }))
        return edges
