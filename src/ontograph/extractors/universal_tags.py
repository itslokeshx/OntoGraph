"""Universal query-driven Tree-sitter tags extractor backed by optional `grammars` extra."""

from __future__ import annotations

import importlib.util
import os
import re
import threading
from typing import Any

import tree_sitter

from ontograph.extractors.base import (
    ExtractedCall,
    ExtractedImport,
    ExtractedSymbol,
    ExtractionResult,
    classify_parse_status,
    node_lines,
    node_text,
    unquote_string,
)
from ontograph.index.inventory import ParseStatus

UNIVERSAL_TAGS_VERSION = "tslp-tags-v1"

_CONTAINER_SUBTYPES: frozenset[str] = frozenset(
    {"class", "interface", "struct", "enum", "trait", "module"}
)
_DEF_CAPTURE_MAP: dict[str, str] = {
    "definition.class": "class",
    "definition.interface": "interface",
    "definition.struct": "struct",
    "definition.enum": "enum",
    "definition.trait": "interface",
    "definition.type": "type",
    "definition.function": "function",
    "definition.method": "method",
    "definition.constructor": "constructor",
    "definition.field": "field",
    "definition.constant": "constant",
    "definition.module": "module",
    "definition.namespace": "module",
    "definition.macro": "function",
}
_IMPORT_NODE_TYPES: frozenset[str] = frozenset(
    {
        "import_declaration",
        "import_spec",
        "use_declaration",
        "using_directive",
        "namespace_use_declaration",
        "preproc_include",
        "import_list",
        "import_or_export",
        "mod_item",
    }
)
_IDENT_NODE_TYPES: frozenset[str] = frozenset(
    {
        "identifier",
        "type_identifier",
        "field_identifier",
        "property_identifier",
        "simple_identifier",
        "constant",
        "name",
    }
)
_LITERAL_NODE_TYPES: frozenset[str] = frozenset(
    {
        "string_literal",
        "interpreted_string_literal",
        "raw_string_literal",
        "string_content",
        "string",
    }
)
_RECV_RE = re.compile(r"(\$?[A-Za-z_][\w.]*)\s*(?:\.|::|->)\s*([A-Za-z_]\w*)\s*\(")
_SPEC_RE = re.compile(
    r'["<]([^">\n]+)[">]|(?:import|use|using|mod)\s+([A-Za-z_][\w.:\\/*]+)'
)
_MAX_IDENT_TOKENS = 2048
_MAX_LITERAL_TOKENS = 256
_MAX_IMPORTS = 256
_MAX_QUERY_MATCHES = 8192

_CACHE_LOCK = threading.Lock()
_LANG_CACHE: dict[str, tuple[tree_sitter.Language, tree_sitter.Query | None] | None] = {}


_TAGS_AVAIL_CACHE: bool | None = None


def is_universal_tags_available() -> bool:
    """Return True when optional `tree-sitter-language-pack` is installed and enabled."""
    global _TAGS_AVAIL_CACHE
    if os.environ.get("ONTOGRAPH_DISABLE_UNIVERSAL_TAGS") == "1":
        return False
    if _TAGS_AVAIL_CACHE is not None:
        return _TAGS_AVAIL_CACHE
    try:
        avail = importlib.util.find_spec("tree_sitter_language_pack") is not None
    except (ImportError, ValueError):
        avail = False
    _TAGS_AVAIL_CACHE = avail
    return avail


def _load_language_and_query(
    tslp_name: str,
) -> tuple[tree_sitter.Language, tree_sitter.Query | None] | None:
    if not is_universal_tags_available():
        return None
    with _CACHE_LOCK:
        if tslp_name in _LANG_CACHE:
            return _LANG_CACHE[tslp_name]
    try:
        import tree_sitter_language_pack as tslp

        lang: tree_sitter.Language = tslp.get_language(tslp_name)
        scm: str | None = tslp.get_tags_query(tslp_name)
        query: tree_sitter.Query | None = None
        if scm:
            try:
                query = tree_sitter.Query(lang, scm)
            except Exception:
                query = None
        entry: tuple[tree_sitter.Language, tree_sitter.Query | None] | None = (lang, query)
    except Exception:
        entry = None
    with _CACHE_LOCK:
        _LANG_CACHE[tslp_name] = entry
    return entry


def probe_tags_language(tslp_name: str) -> dict[str, Any]:
    """Return doctor metadata for a tags-backed grammar without raising."""
    if not is_universal_tags_available():
        return {"tags_available": False, "tags_query_ok": False}
    loaded = _load_language_and_query(tslp_name)
    if loaded is None:
        return {"tags_available": False, "tags_query_ok": False}
    lang, query = loaded
    return {
        "tags_available": True,
        "abi_version": int(lang.abi_version),
        "tags_query_ok": query is not None,
    }


def _extract_arity(expr: str, name: str) -> int:
    idx = expr.find(f"{name}(")
    if idx < 0:
        idx = expr.find("(")
    else:
        idx += len(name)
    if idx < 0 or idx >= len(expr) or expr[idx] != "(":
        return 0
    depth = 0
    in_q = ""
    commas = 0
    has_token = False
    i = idx
    while i < len(expr):
        ch = expr[i]
        if in_q:
            if ch == "\\" and i + 1 < len(expr):
                i += 2
                continue
            if ch == in_q:
                in_q = ""
        elif ch in ("'", '"', "`"):
            in_q = ch
            has_token = True
        elif ch in ("(", "[", "{"):
            depth += 1
            if depth > 1:
                has_token = True
        elif ch in (")", "]", "}"):
            depth -= 1
            if depth == 0:
                return (commas + 1) if has_token else 0
        elif ch == "," and depth == 1:
            commas += 1
        elif depth == 1 and not ch.isspace():
            has_token = True
        i += 1
    return 0


def _extract_signature(src: bytes, node: tree_sitter.Node) -> str:
    raw = node_text(src, node)
    first = raw.split("\n", 1)[0].strip()
    return re.sub(r"\s+", " ", first)[:240]


def _extract_imports(
    src: bytes, root: tree_sitter.Node, imports_out: list[ExtractedImport]
) -> None:
    stack: list[tuple[tree_sitter.Node, int]] = [(root, 0)]
    while stack and len(imports_out) < _MAX_IMPORTS:
        node, depth = stack.pop()
        if node.type in _IMPORT_NODE_TYPES:
            if node.type == "mod_item" and node.child_by_field_name("body") is not None:
                continue
            txt = node_text(src, node).strip()
            for m in _SPEC_RE.finditer(txt):
                spec = (m.group(1) or m.group(2) or "").strip().rstrip(";")
                if not spec or len(spec) > 180:
                    continue
                alias = spec.replace("\\", "/").replace("::", "/").rstrip("/").split("/")[-1]
                alias = alias.split(".")[-1]
                ls, le = node_lines(node)
                imports_out.append(
                    ExtractedImport(
                        scope_qualname="<module>",
                        module_specifier=spec,
                        imported_names=((alias, alias),) if alias and alias != "*" else (),
                        byte_start=node.start_byte,
                        byte_end=node.end_byte,
                        line_start=ls,
                        line_end=le,
                    )
                )
                if len(imports_out) >= _MAX_IMPORTS:
                    break
            continue
        if depth < 2:
            for ch in reversed(node.children):
                if ch.is_named:
                    stack.append((ch, depth + 1))


def _collect_fts_tokens(src: bytes, root: tree_sitter.Node) -> tuple[str, str]:
    idents: list[str] = []
    seen_i: set[str] = set()
    lits: list[str] = []
    seen_l: set[str] = set()
    stack: list[tree_sitter.Node] = [root]
    visited = 0
    while stack and visited < 50_000:
        node = stack.pop()
        visited += 1
        ntype = node.type
        if ntype in _IDENT_NODE_TYPES and node.child_count == 0:
            tok = node_text(src, node).strip()
            if 1 <= len(tok) <= 80 and tok not in seen_i:
                seen_i.add(tok)
                idents.append(tok)
                if len(idents) >= _MAX_IDENT_TOKENS and len(lits) >= _MAX_LITERAL_TOKENS:
                    break
            continue
        if ntype in _LITERAL_NODE_TYPES and len(lits) < _MAX_LITERAL_TOKENS:
            val = unquote_string(node_text(src, node)).strip()
            if 2 <= len(val) <= 120 and "\n" not in val and val not in seen_l:
                seen_l.add(val)
                lits.append(val)
            if node.child_count == 0:
                continue
        for ch in reversed(node.children):
            stack.append(ch)
    return " ".join(idents), " ".join(lits)


def extract_universal_tags(
    source_bytes: bytes,
    language: str,
    path: str,
    tslp_name: str,
) -> ExtractionResult:
    """Extract symbols, call refs, imports, and FTS identifiers via Tree-sitter tags.scm."""
    loaded = _load_language_and_query(tslp_name)
    if loaded is None:
        return ExtractionResult(path=path, language=language, parse_status=ParseStatus.SKIPPED)
    lang, query = loaded
    parser = tree_sitter.Parser(lang)
    tree = parser.parse(source_bytes)
    root = tree.root_node
    lines = source_bytes.decode("utf-8", "replace").splitlines()

    raw_defs: list[tuple[int, int, int, int, str, str, str, bool]] = []
    raw_calls: list[tuple[int, int, int, int, str, str, str | None]] = []
    seen_defs: set[tuple[int, int, str, str]] = set()
    seen_calls: set[tuple[int, int, str]] = set()

    if query is not None:
        cursor = tree_sitter.QueryCursor(query)
        cursor.match_limit = _MAX_QUERY_MATCHES
        for _pat_idx, caps in cursor.matches(root):
            name_nodes = caps.get("name") or []
            if not name_nodes:
                continue
            name_node = name_nodes[0]
            name = node_text(source_bytes, name_node).strip()
            if not name or len(name) > 160:
                continue
            for cap_name, nodes in caps.items():
                if not nodes:
                    continue
                target_node = nodes[0]
                if cap_name in _DEF_CAPTURE_MAP:
                    subtype = _DEF_CAPTURE_MAP[cap_name]
                    key = (target_node.start_byte, target_node.end_byte, subtype, name)
                    if key in seen_defs:
                        continue
                    seen_defs.add(key)
                    ls, le = node_lines(target_node)
                    prev_ln = lines[ls - 2].strip() if 2 <= ls <= len(lines) + 1 else ""
                    is_test = (
                        name.startswith(("test_", "Test"))
                        or name.endswith("_test")
                        or "@Test" in prev_ln
                        or "#[test]" in prev_ln
                    )
                    raw_defs.append(
                        (
                            target_node.start_byte,
                            target_node.end_byte,
                            ls,
                            le,
                            name,
                            subtype,
                            _extract_signature(source_bytes, target_node),
                            is_test,
                        )
                    )
                elif cap_name == "reference.call":
                    ckey = (target_node.start_byte, target_node.end_byte, name)
                    if ckey in seen_calls:
                        continue
                    seen_calls.add(ckey)
                    ls, le = node_lines(target_node)
                    expr = node_text(source_bytes, target_node).strip()[:200]
                    recv: str | None = None
                    rm = _RECV_RE.search(expr)
                    if rm is not None and rm.group(2) == name:
                        recv = rm.group(1)
                        if recv == "$this":
                            recv = "this"
                    raw_calls.append(
                        (target_node.start_byte, target_node.end_byte, ls, le, name, expr, recv)
                    )

    raw_defs.sort(key=lambda d: (d[0], -(d[1] - d[0]), d[5], d[4]))
    symbols: list[ExtractedSymbol] = []
    # Track enclosing spans as (byte_start, byte_end, qualname, subtype).
    containers: list[tuple[int, int, str, str]] = []
    all_sym_spans: list[tuple[int, int, str]] = []
    for bs, be, ls, le, name, subtype, sig, is_test in raw_defs:
        while containers and not (containers[-1][0] <= bs and be <= containers[-1][1]):
            containers.pop()
        parent_q: str | None = None
        if subtype != "module":
            for c_bs, c_be, c_q, c_sub in reversed(containers):
                if c_sub != "module" and c_bs <= bs and be <= c_be and (c_bs, c_be) != (bs, be):
                    parent_q = c_q
                    break
        qualname = f"{parent_q}.{name}" if parent_q else name
        symbols.append(
            ExtractedSymbol(
                qualname=qualname,
                short_name=name,
                subtype=subtype,
                byte_start=bs,
                byte_end=be,
                line_start=ls,
                line_end=le,
                parent_qualname=parent_q,
                signature=sig,
                is_test=is_test,
                reliability="tags_ast",
            )
        )
        all_sym_spans.append((bs, be, qualname))
        if subtype in _CONTAINER_SUBTYPES:
            containers.append((bs, be, qualname, subtype))

    all_sym_spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    raw_calls_sorted = sorted(raw_calls, key=lambda c: (c[0], -(c[1] - c[0])))
    sym_idx = 0
    sym_n = len(all_sym_spans)
    active_syms: list[tuple[int, int, str]] = []
    calls: list[ExtractedCall] = []
    for bs, be, ls, le, name, expr, recv in raw_calls_sorted:
        while sym_idx < sym_n and all_sym_spans[sym_idx][0] <= bs:
            active_syms.append(all_sym_spans[sym_idx])
            sym_idx += 1
        active_syms = [sp for sp in active_syms if sp[1] >= bs]
        owner = "<module>"
        best_span = 1 << 60
        for s_bs, s_be, s_q in active_syms:
            if s_bs <= bs and be <= s_be:
                width = s_be - s_bs
                if width < best_span:
                    best_span = width
                    owner = s_q
        calls.append(
            ExtractedCall(
                owner_qualname=owner,
                raw_name=name,
                raw_expr=expr,
                byte_start=bs,
                byte_end=be,
                line_start=ls,
                line_end=le,
                receiver_expr=recv,
                arity=_extract_arity(expr, name),
                reliability="tags_ast",
            )
        )

    imports: list[ExtractedImport] = []
    _extract_imports(source_bytes, root, imports)
    ident_txt, lit_txt = _collect_fts_tokens(source_bytes, root)
    pstatus, has_err_final, err_spans = classify_parse_status(root, len(source_bytes), len(symbols))
    return ExtractionResult(
        path=path,
        language=language,
        parse_status=pstatus,
        has_syntax_errors=has_err_final,
        error_spans=err_spans,
        symbols=symbols,
        imports=imports,
        calls=calls,
        identifiers_text=ident_txt,
        literals_text=lit_txt,
    )


__all__ = [
    "UNIVERSAL_TAGS_VERSION",
    "extract_universal_tags",
    "is_universal_tags_available",
    "probe_tags_language",
]
