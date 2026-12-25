"""Structural extraction models and helpers (pure extraction, no resolution)."""

from __future__ import annotations

from dataclasses import dataclass, field

import tree_sitter

from ontograph.index.inventory import ParseStatus


@dataclass(frozen=True, slots=True)
class ExtractedSymbol:
    """Declared or inferred code symbol extracted from CST/AST."""

    qualname: str
    short_name: str
    subtype: str  # function|method|constructor|class|interface|component|hook|test|module
    byte_start: int
    byte_end: int
    line_start: int
    line_end: int
    parent_qualname: str | None = None
    signature: str = ""
    is_exported: bool = False
    is_static: bool = False
    is_async: bool = False
    is_test: bool = False
    decorators: tuple[str, ...] = ()
    superclasses: tuple[str, ...] = ()
    param_types: dict[str, str] = field(default_factory=dict)
    local_var_types: dict[str, str] = field(default_factory=dict)
    destructuring_bindings: dict[str, tuple[str, str | None]] = field(default_factory=dict)
    var_bindings: dict[str, str] = field(default_factory=dict)
    param_names: tuple[str, ...] = ()
    is_object_property: bool = False
    reliability: str = "exact"


@dataclass(frozen=True, slots=True)
class ExtractedImport:
    """Module/symbol import or require site."""

    scope_qualname: str
    module_specifier: str
    imported_names: tuple[tuple[str, str], ...]  # (original_name, local_alias)
    byte_start: int
    byte_end: int
    line_start: int
    line_end: int
    is_reexport: bool = False
    is_require: bool = False
    relative_level: int = 0


@dataclass(frozen=True, slots=True)
class ExtractedExport:
    """Module export or re-export declaration."""

    exported_name: str
    local_name: str
    byte_start: int
    byte_end: int
    line_start: int
    line_end: int
    source_specifier: str | None = None
    is_default: bool = False
    is_star: bool = False


@dataclass(frozen=True, slots=True)
class ExtractedCall:
    """Call or constructor invocation site."""

    owner_qualname: str
    raw_name: str
    raw_expr: str
    byte_start: int
    byte_end: int
    line_start: int
    line_end: int
    receiver_expr: str | None = None
    arity: int = 0
    is_constructor: bool = False
    reliability: str = "exact"


@dataclass(frozen=True, slots=True)
class ExtractedUiFact:
    """React/JSX component rendering or event handler binding evidence."""

    owner_qualname: str
    fact_kind: str  # "component_render" | "event_binding" | "hook_call"
    component_name: str
    handler_expr: str | None
    event_name: str | None
    byte_start: int
    byte_end: int
    line_start: int
    line_end: int


@dataclass(frozen=True, slots=True)
class ExtractedHttpFact:
    """Frontend HTTP call, backend route definition, or Express/FastAPI router mount."""

    owner_qualname: str
    fact_kind: str  # "client_request" | "server_route" | "router_mount" | "next_route"
    method: str  # GET|POST|PUT|PATCH|DELETE|USE|UNKNOWN
    raw_path: str
    handler_expr: str | None
    framework: str
    byte_start: int
    byte_end: int
    line_start: int
    line_end: int
    router_var: str | None = None
    mount_target: str | None = None
    handler_exprs: tuple[str, ...] = ()
    receiver_expr: str | None = None
    receiver_kind: str = ""
    router_scope: str = ""
    has_dynamic_leading_segment: bool = False


@dataclass(frozen=True, slots=True)
class ExtractedDataFact:
    """Static database table, ORM model, or config/env key reference (never secrets)."""

    owner_qualname: str
    domain: str  # "prisma" | "mongoose" | "sqlalchemy" | "sql" | "config" | "dom"
    entity_key: str
    access_mode: str  # "read" | "write" | "schema" | "config"
    byte_start: int
    byte_end: int
    line_start: int
    line_end: int


@dataclass(slots=True)
class ExtractionResult:
    """Complete structural facts extracted from a single file."""

    path: str
    language: str
    parse_status: ParseStatus
    has_syntax_errors: bool = False
    error_spans: list[tuple[int, int]] = field(default_factory=list)
    symbols: list[ExtractedSymbol] = field(default_factory=list)
    imports: list[ExtractedImport] = field(default_factory=list)
    exports: list[ExtractedExport] = field(default_factory=list)
    calls: list[ExtractedCall] = field(default_factory=list)
    ui_facts: list[ExtractedUiFact] = field(default_factory=list)
    http_facts: list[ExtractedHttpFact] = field(default_factory=list)
    data_facts: list[ExtractedDataFact] = field(default_factory=list)
    identifiers_text: str = ""
    literals_text: str = ""
    string_constants: dict[str, str] = field(default_factory=dict)
    http_client_bindings: dict[str, str] = field(default_factory=dict)
    express_bindings: dict[str, str] = field(default_factory=dict)
    web_bindings: dict[str, str] = field(default_factory=dict)
    compound_exports: dict[str, str] = field(default_factory=dict)


def node_text(src: bytes, node: tree_sitter.Node) -> str:
    """Decode UTF-8 slice for a Tree-sitter node safely."""
    return src[node.start_byte : node.end_byte].decode("utf-8", "replace")


def collect_error_spans(root: tree_sitter.Node) -> list[tuple[int, int]]:
    """Collect Tree-sitter ERROR and missing-token byte spans."""
    spans: list[tuple[int, int]] = []
    if not root.has_error:
        return spans
    stack: list[tree_sitter.Node] = [root]
    while stack:
        node = stack.pop()
        if node.type == "ERROR" or node.is_missing:
            spans.append((node.start_byte, node.end_byte))
            continue
        if node.has_error:
            for ch in reversed(node.children):
                if ch.has_error or ch.type == "ERROR" or ch.is_missing:
                    stack.append(ch)
    spans.sort()
    return spans


def classify_parse_status(
    root: tree_sitter.Node,
    total_bytes: int,
    symbol_count: int,
    *,
    error_spans: list[tuple[int, int]] | None = None,
) -> tuple[ParseStatus, bool, list[tuple[int, int]]]:
    """Universally classify AST parse status by error byte ratio (< 5% & symbols -> PARSED)."""
    spans = error_spans if error_spans is not None else collect_error_spans(root)
    if not root.has_error or total_bytes <= 0:
        return ParseStatus.PARSED, False, spans
    if symbol_count <= 0:
        return ParseStatus.PARTIAL, True, spans
    err_bytes = 0
    if spans:
        cur_s, cur_e = spans[0]
        for s, e in spans[1:]:
            if s <= cur_e:
                cur_e = max(cur_e, e)
            else:
                err_bytes += (cur_e - cur_s) if cur_e > cur_s else 4
                cur_s, cur_e = s, e
        err_bytes += (cur_e - cur_s) if cur_e > cur_s else 4
    error_byte_ratio = err_bytes / max(1, total_bytes)
    if error_byte_ratio < 0.05:
        return ParseStatus.PARSED, False, spans
    return ParseStatus.PARTIAL, True, spans


def bounded_node_text(src: bytes, node: tree_sitter.Node, max_bytes: int = 240) -> str:
    """Decode a bounded UTF-8 slice without allocating giant nested subtrees."""
    start = node.start_byte
    end = node.end_byte
    if end - start <= max_bytes:
        return src[start:end].decode("utf-8", "replace")
    raw = src[start : start + max_bytes].decode("utf-8", "replace")
    return " ".join(raw.split())


def node_lines(node: tree_sitter.Node) -> tuple[int, int]:
    """Return 1-indexed inclusive (line_start, line_end) from a Tree-sitter node."""
    sp = node.start_point
    ep = node.end_point
    ls = int(sp[0]) + 1
    le = int(ep[0]) + 1
    if int(ep[1]) == 0 and le > ls:
        le -= 1
    return ls, le


def unquote_string(raw: str) -> str:
    """Strip surrounding quotes/backticks from a literal when simple."""
    s = raw.strip()
    for prefix in ("r", "u", "f", "b", "rf", "fr", "rb", "br"):
        if s.lower().startswith(prefix) and len(s) > len(prefix) and s[len(prefix)] in ("'", '"'):
            s = s[len(prefix) :]
            break
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"', "`"):
        return s[1:-1]
    return s
