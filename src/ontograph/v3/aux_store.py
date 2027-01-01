"""Snapshot-versioned V3 auxiliary resolution store & multi-language static analyzer (Section 7A).

Stores derived receiver/type/generic/override/callsite/protocol/symbol-FTS data in an
immutable generation-scoped SQLite database (`v3_aux_gen_<gen>.sqlite`) strictly outside
the frozen OGCSR v1 ontology and core `index.db` schema.

Supports:
- Python: full `ast`-based generic base parameterization, C3 MRO linearization,
  constructor/field/property/cached_property type bindings, chained receiver callsites,
  decorator HTTP route extraction, container vs element preservation.
- TypeScript / JavaScript: class heritage & generics, constructor/field types, typed
  returns, awaited vs un-awaited Promise distinction, re-exports, UI/event callbacks,
  RPC client calls & HTTP handlers.
- Go: struct typed fields, embedded field promotion with Go selector ambiguity checks,
  pointer/value receiver methods, qualified package imports, tuple returns, RPC/HTTP
  method handlers.
- Java: generic superclass parameterization, explicit `@Override`, interface
  implementations & multi-target interface ambiguity.
- All other languages: graceful degradation (symbol FTS + explicit coverage reporting).
"""

from __future__ import annotations

import ast
import contextlib
import json
import os
import re
import shutil
import sqlite3
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ontograph.graph.ontology import NodeKind
from ontograph.retrieval.lexical import split_code_identifier
from ontograph.retrieval.source_classifier import SourceCategory, classify_source_path
from ontograph.snapshots import SnapshotHandle
from ontograph.v3.contracts import Binding, BindingStatus, SymbolRef

V3_AUX_SCHEMA_VERSION = 8

_CONTAINER_TYPES: frozenset[str] = frozenset(
    {
        "list",
        "set",
        "frozenset",
        "dict",
        "tuple",
        "sequence",
        "iterable",
        "iterator",
        "mapping",
        "array",
        "readonlyarray",
        "map",
        "record",
        "collection",
        "vector",
        "slice",
    }
)
_PROMISE_TYPES: frozenset[str] = frozenset({"promise", "awaitable", "coroutine", "future", "task"})
_NULLISH_TYPES: frozenset[str] = frozenset({"none", "null", "undefined", "nil", "void"})
_JS_KEYWORDS: frozenset[str] = frozenset(
    {
        "if",
        "else",
        "for",
        "while",
        "switch",
        "catch",
        "return",
        "typeof",
        "new",
        "await",
        "function",
        "super",
        "import",
        "export",
        "throw",
    }
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS v3_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS v3_files (
    file_path TEXT PRIMARY KEY,
    language TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    source_category TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS v3_classes (
    class_id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path TEXT NOT NULL,
    node_id INTEGER,
    qualname TEXT NOT NULL,
    short_name TEXT NOT NULL,
    language TEXT NOT NULL,
    kind TEXT NOT NULL,
    bases_json TEXT NOT NULL,
    type_params_json TEXT NOT NULL,
    type_args_json TEXT NOT NULL,
    embedded_json TEXT NOT NULL,
    line_start INTEGER NOT NULL,
    line_end INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v3_classes_short ON v3_classes(short_name);
CREATE INDEX IF NOT EXISTS idx_v3_classes_qual ON v3_classes(qualname);
CREATE INDEX IF NOT EXISTS idx_v3_classes_file ON v3_classes(file_path);

CREATE TABLE IF NOT EXISTS v3_imports (
    file_path TEXT NOT NULL,
    local_name TEXT NOT NULL,
    target_module TEXT NOT NULL,
    orig_name TEXT NOT NULL,
    resolved_file TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v3_imports_file ON v3_imports(file_path, local_name);

CREATE TABLE IF NOT EXISTS v3_bindings (
    binding_id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path TEXT NOT NULL,
    owner_qualname TEXT NOT NULL,
    var_name TEXT NOT NULL,
    binding_kind TEXT NOT NULL,
    declared_type TEXT NOT NULL,
    type_args_json TEXT NOT NULL,
    init_expr TEXT NOT NULL,
    is_awaited INTEGER NOT NULL,
    is_ambiguous INTEGER NOT NULL,
    line INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v3_bindings_owner
    ON v3_bindings(file_path, owner_qualname, var_name);
CREATE INDEX IF NOT EXISTS idx_v3_bindings_var ON v3_bindings(var_name);

CREATE TABLE IF NOT EXISTS v3_callsites (
    call_id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path TEXT NOT NULL,
    caller_qualname TEXT NOT NULL,
    caller_node_id INTEGER,
    receiver_expr TEXT NOT NULL,
    member_name TEXT NOT NULL,
    arg_count INTEGER NOT NULL,
    is_chained INTEGER NOT NULL,
    is_awaited INTEGER NOT NULL,
    line INTEGER NOT NULL,
    snippet TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v3_callsites_caller ON v3_callsites(file_path, caller_qualname);
CREATE INDEX IF NOT EXISTS idx_v3_callsites_member ON v3_callsites(member_name);
CREATE INDEX IF NOT EXISTS idx_v3_callsites_recv ON v3_callsites(receiver_expr, member_name);

CREATE TABLE IF NOT EXISTS v3_protocols (
    proto_id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path TEXT NOT NULL,
    symbol_qualname TEXT NOT NULL,
    protocol TEXT NOT NULL,
    method TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    role TEXT NOT NULL,
    line_start INTEGER NOT NULL,
    line_end INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v3_protocols_endpoint ON v3_protocols(endpoint);
CREATE INDEX IF NOT EXISTS idx_v3_protocols_file ON v3_protocols(file_path);

CREATE TABLE IF NOT EXISTS v3_data_refs (
    ref_id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path TEXT NOT NULL,
    caller_qualname TEXT NOT NULL,
    caller_node_id INTEGER,
    ref_expr TEXT NOT NULL,
    target_name TEXT NOT NULL,
    ref_kind TEXT NOT NULL,
    line INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v3_datarefs_caller ON v3_data_refs(file_path, caller_qualname);
CREATE INDEX IF NOT EXISTS idx_v3_datarefs_target ON v3_data_refs(target_name);

CREATE TABLE IF NOT EXISTS v3_symbols_meta (
    node_id INTEGER PRIMARY KEY,
    symbol_key TEXT NOT NULL,
    file_path TEXT NOT NULL,
    language TEXT NOT NULL,
    qualname TEXT NOT NULL,
    short_name TEXT NOT NULL,
    subtype TEXT NOT NULL,
    line_start INTEGER NOT NULL,
    line_end INTEGER NOT NULL,
    signature TEXT NOT NULL,
    symbol_role TEXT NOT NULL,
    source_category TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v3_sym_file ON v3_symbols_meta(file_path);
CREATE INDEX IF NOT EXISTS idx_v3_sym_short ON v3_symbols_meta(short_name);
CREATE INDEX IF NOT EXISTS idx_v3_sym_qual ON v3_symbols_meta(qualname);
CREATE INDEX IF NOT EXISTS idx_v3_sym_role ON v3_symbols_meta(symbol_role);

CREATE VIRTUAL TABLE IF NOT EXISTS v3_symbol_fts USING fts5(
    node_id UNINDEXED,
    file_path,
    qualname,
    short_name,
    split_tokens,
    signature,
    body_summary,
    symbol_role UNINDEXED,
    source_category UNINDEXED,
    tokenize='porter unicode61'
);
"""


def aux_db_path(cache_dir: Path, generation: int) -> Path:
    return cache_dir / f"v3_aux_gen_{generation}.sqlite"


def _split_tokens_text(name: str) -> str:
    toks = [t.lower() for t in split_code_identifier(name) if len(t) >= 2]
    return " ".join(dict.fromkeys(toks))


def _infer_symbol_role(
    *,
    file_path: str,
    qualname: str,
    short_name: str,
    subtype: str,
    signature: str,
    body_text: str,
    source_category: str,
) -> str:
    """Classify a symbol's generic structural role without any repository-specific names."""
    if source_category == "test":
        return "test"
    if source_category == "generated":
        return "generated_const" if subtype in ("constant", "variable", "field") else "generated"
    sub_low = subtype.lower()
    short_low = short_name.lower()
    path_low = file_path.lower()
    body_low = body_text[:1200].lower()

    if sub_low in ("constant", "variable", "field", "property", "type_alias"):
        if (
            "select " in body_low
            and " from " in body_low
            and (" where " in body_low or " join " in body_low or " union " in body_low)
        ):
            return "query_contract"
        return "declaration"
    if sub_low in ("class", "struct", "interface", "enum"):
        if any(k in path_low for k in ("/schema", "/schemas", "/dto", "/types", "/proto")):
            return "schema_dto"
        if any(k in path_low for k in ("/model", "/models", "/entity", "/entities", "/db/")):
            return "data_model"
        return "container"

    # Executable function/method/constructor roles based purely on structural cues.
    if short_low in ("__init__", "constructor") or (
        short_name.startswith("New") and len(short_name) > 3 and short_name[3:4].isupper()
    ):
        if any(
            k in body_low
            for k in ("raise ", "errors.new", "errors.errorf", "throw new", "return nil,")
        ):
            return "constructor_validator"
        if short_low in ("__init__", "constructor"):
            return "model_init"
    if any(
        dec in body_low[:260]
        for dec in (
            "@router.",
            "@app.",
            "@api_view",
            "@getmapping",
            "@postmapping",
            "@patchmapping",
            "@putmapping",
        )
    ):
        return "route_handler"
    if any(
        k in short_low
        for k in ("validate", "allowconfirm", "cansubmit", "check", "verify", "guard", "authorize")
    ):
        return "validator"
    if any(
        k in short_low
        for k in (
            "patch",
            "update",
            "create",
            "save",
            "upsert",
            "delete",
            "remove",
            "merge",
            "write",
            "signin",
            "login",
            "exchange",
        )
    ):
        if any(
            k in body_low
            for k in (
                ".commit(",
                ".flush(",
                ".save(",
                "insert into ",
                "delete from ",
                "session.",
            )
        ) or bool(re.search(r"\bupdate\s+[a-z_][a-z0-9_]*\s+set\b", body_low)):
            return "repo_mutation"
        return "mutation_or_flow"
    if any(
        k in body_low
        for k in (
            ".query(",
            ".queryrow(",
            "select ",
            ".transaction(",
            ".bulkget(",
            ".bulkput(",
            "new websocket(",
            "new eventsource(",
        )
    ) or any(
        k in short_low
        for k in (
            "aftermarker",
            "since",
            "replay",
            "poll",
            "subscribe",
            "reconnect",
            "redirect",
            "deliver",
        )
    ):
        return "query_or_replay"
    if file_path.endswith((".tsx", ".jsx", ".vue", ".svelte")) and any(
        k in body_low for k in ("onclick", "onsubmit", "disabled", "handleconfirm", "form")
    ):
        return "ui_handler"
    if any(k in path_low for k in ("/schema", "/schemas", "/dto")):
        return "schema_helper"
    return "executable"


# ---------------------------------------------------------------------------
# Multi-Language Per-File Extractors (Python AST + TS/JS, Go, Java Structural)
# ---------------------------------------------------------------------------


@dataclass
class _FileAuxData:
    classes: list[tuple[Any, ...]]
    imports: list[tuple[Any, ...]]
    bindings: list[tuple[Any, ...]]
    callsites: list[tuple[Any, ...]]
    protocols: list[tuple[Any, ...]]
    data_refs: list[tuple[Any, ...]] = field(default_factory=list)


def _strip_nullish_union(expr: str) -> tuple[str, bool]:
    """Unwrap `Optional[T]` or `T | None` / `T | undefined`, keeping multi-type unions ambiguous."""
    s = expr.strip()
    if not s:
        return "", False
    # Handle Union[...] or Optional[...]
    base, args = _parse_type_expr_generic(s)
    if base.split(".")[-1].lower() == "optional" and len(args) == 1:
        return _strip_nullish_union(args[0])
    if base.split(".")[-1].lower() == "union" and args:
        non_null = [a for a in args if a.strip().lower() not in _NULLISH_TYPES]
        if len(non_null) == 1:
            return _strip_nullish_union(non_null[0])
        return s, True
    # Split top-level `|`
    parts: list[str] = []
    depth = 0
    cur: list[str] = []
    for ch in s:
        if ch in "[<(":
            depth += 1
            cur.append(ch)
        elif ch in "]>)":
            depth = max(0, depth - 1)
            cur.append(ch)
        elif ch == "|" and depth == 0:
            tok = "".join(cur).strip()
            if tok:
                parts.append(tok)
            cur = []
        else:
            cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    if len(parts) > 1:
        non_null = [p for p in parts if p.lower() not in _NULLISH_TYPES]
        if len(non_null) == 1:
            return _strip_nullish_union(non_null[0])
        return s, True
    return s, False


def _resolve_relative_module_prefix(context_file: str, target_module: str) -> str:
    """Resolve Python (`.foo`, `..bar`) or TS/JS (`./foo`, `../bar`) relative module specifiers."""
    tm = target_module.strip()
    if not tm:
        return ""
    parent = Path(context_file).parent
    if tm.startswith(("./", "../")):
        norm = Path(os.path.normpath(str(parent / tm))).as_posix()
        return norm.lstrip("./")
    if tm.startswith("."):
        dots = len(tm) - len(tm.lstrip("."))
        rest = tm[dots:].replace(".", "/")
        base = parent
        for _ in range(max(0, dots - 1)):
            base = base.parent
        joined = (base / rest) if rest else base
        return Path(os.path.normpath(str(joined))).as_posix().lstrip("./")
    if "/" in tm:
        return tm.lstrip("/")
    return tm.replace(".", "/").lstrip("/")


def _parse_type_expr_generic(expr: str) -> tuple[str, list[str]]:
    """Split `GenericBase[Arg1, Arg2]` or `GenericBase<Arg1, Arg2>` into `(base, [args])`."""
    s = expr.strip()
    if not s:
        return "", []
    # Strip pointer / slice / optional markers conservatively while preserving container name!
    if s.startswith("*"):
        s = s[1:].strip()
    if s.startswith("[]"):
        return "slice", [s[2:].strip()]
    for open_ch, close_ch in (("[", "]"), ("<", ">")):
        idx = s.find(open_ch)
        if idx > 0 and s.endswith(close_ch):
            base = s[:idx].strip()
            inner = s[idx + 1 : -1].strip()
            args: list[str] = []
            depth = 0
            cur: list[str] = []
            for ch in inner:
                if ch in "[<(":
                    depth += 1
                    cur.append(ch)
                elif ch in "]>)":
                    depth = max(0, depth - 1)
                    cur.append(ch)
                elif ch == "," and depth == 0:
                    tok = "".join(cur).strip()
                    if tok:
                        args.append(tok)
                    cur = []
                else:
                    cur.append(ch)
            tail = "".join(cur).strip()
            if tail:
                args.append(tail)
            return base, args
    return s, []


def _py_unparse_safe(node: ast.AST | None) -> str:
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except Exception:
        return ""


def _py_attr_chain(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _py_attr_chain(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    if isinstance(node, ast.Call):
        return _py_attr_chain(node.func)
    if isinstance(node, ast.Subscript):
        return _py_attr_chain(node.value)
    return ""


_PY_CLASS_RE = re.compile(r"^\s*class\s+([A-Za-z_]\w*)\s*(?:\(([^)]*)\))?\s*:")
_PY_IMPORT_FROM_RE = re.compile(r"^\s*from\s+(\.*[A-Za-z0-9_.]*)\s+import\s+(.+)$")
_PY_IMPORT_RE = re.compile(r"^\s*import\s+(.+)$")
_PY_DEF_RET_RE = re.compile(
    r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\([^)]*\)\s*(?:->\s*([^:]+))?\s*:"
)
_PY_CALL_QUAL_RE = re.compile(r"([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)\s*\(")
_PY_CALL_BARE_RE = re.compile(r"(?<![.\w])([A-Za-z_]\w*)\s*\(")
_PY_KEYWORDS: frozenset[str] = frozenset(
    {
        "if",
        "elif",
        "else",
        "for",
        "while",
        "with",
        "def",
        "class",
        "return",
        "yield",
        "raise",
        "except",
        "assert",
        "lambda",
        "await",
        "not",
        "and",
        "or",
        "in",
        "is",
        "del",
        "from",
        "import",
    }
)


def _extract_python_fallback(
    file_path: str,
    text: str,
    sym_rows: list[tuple[int, str, str, str, int, int]],
) -> _FileAuxData:
    """Fault-tolerant structural Python extractor when newer Python syntax breaks `ast.parse`."""
    classes: list[tuple[Any, ...]] = []
    imports: list[tuple[Any, ...]] = []
    bindings: list[tuple[Any, ...]] = []
    callsites: list[tuple[Any, ...]] = []
    protocols: list[tuple[Any, ...]] = []
    lines = text.splitlines()

    def _enclosing_sym(lineno: int) -> tuple[str, int | None]:
        best: tuple[int, str, int] | None = None
        for nid, qn, _sn, sub, ls, le in sym_rows:
            if ls <= lineno <= le and sub not in ("class", "module"):
                span = le - ls
                if best is None or span < best[0]:
                    best = (span, qn, nid)
        return (best[1], best[2]) if best else ("<module>", None)

    def _enclosing_class(lineno: int) -> str:
        for _nid, qn, _sn, sub, ls, le in sym_rows:
            if ls <= lineno <= le and sub == "class":
                return qn
        return ""

    prev_was_prop = False
    for idx, raw_line in enumerate(lines, start=1):
        code_line = raw_line.split("#", 1)[0]
        stripped = code_line.strip()
        if not stripped:
            continue
        if stripped.startswith("@"):
            if "property" in stripped:
                prev_was_prop = True
            continue
        m_if = _PY_IMPORT_FROM_RE.match(code_line)
        if m_if:
            mod = m_if.group(1).strip()
            for part in m_if.group(2).strip(" ()").split(","):
                toks = [t.strip() for t in part.strip().split(" as ") if t.strip()]
                if toks:
                    imports.append((file_path, toks[-1], mod, toks[0], ""))
            prev_was_prop = False
            continue
        m_im = _PY_IMPORT_RE.match(code_line)
        if m_im:
            for part in m_im.group(1).split(","):
                toks = [t.strip() for t in part.strip().split(" as ") if t.strip()]
                if toks:
                    local = toks[-1] if len(toks) > 1 else toks[0].split(".")[-1]
                    imports.append((file_path, local, toks[0], toks[0], ""))
            prev_was_prop = False
            continue
        m_cls = _PY_CLASS_RE.match(code_line)
        if m_cls:
            cname = m_cls.group(1)
            raw_bases = m_cls.group(2) or ""
            bases: list[str] = []
            tparams: list[str] = []
            targs_map: dict[str, list[str]] = {}
            for b_part in [p.strip() for p in raw_bases.split(",") if p.strip()]:
                bn, ba = _parse_type_expr_generic(b_part)
                if bn.split(".")[-1] == "Generic":
                    tparams.extend(ba)
                elif bn:
                    bases.append(bn)
                    if ba:
                        targs_map[bn.split(".")[-1]] = ba
            classes.append(
                (
                    file_path,
                    None,
                    cname,
                    cname,
                    "python",
                    "class",
                    json.dumps(bases),
                    json.dumps(tparams),
                    json.dumps(targs_map),
                    "[]",
                    idx,
                    idx,
                )
            )
            prev_was_prop = False
            continue

        owner_q, owner_nid = _enclosing_sym(idx)
        m_def = _PY_DEF_RET_RE.match(code_line)
        if m_def:
            fn_nm = m_def.group(1)
            ret_raw = (m_def.group(2) or "").strip()
            cls_q = _enclosing_class(idx)
            sym_q = owner_q if owner_q != "<module>" else (f"{cls_q}.{fn_nm}" if cls_q else fn_nm)
            if ret_raw:
                ret_s, u_amb = _strip_nullish_union(ret_raw)
                rb, ra = _parse_type_expr_generic(ret_s)
                bindings.append(
                    (
                        file_path,
                        sym_q,
                        "__return__",
                        "return",
                        rb,
                        json.dumps(ra),
                        ret_raw[:120],
                        0,
                        1 if u_amb else 0,
                        idx,
                    )
                )
                if prev_was_prop and cls_q:
                    bindings.append(
                        (
                            file_path,
                            cls_q,
                            fn_nm,
                            "property",
                            rb,
                            json.dumps(ra),
                            ret_raw[:120],
                            0,
                            1 if u_amb else 0,
                            idx,
                        )
                    )
            prev_was_prop = False
            continue
        prev_was_prop = False

        # Assignments `self.x: T = ...` or `x = ...`
        m_ann = re.match(
            r"^\s*(self\.[A-Za-z_]\w*|[A-Za-z_]\w*)\s*:\s*([^=]+?)(?:\s*=\s*(.+))?$", code_line
        )
        if m_ann:
            lhs = m_ann.group(1).strip()
            ann_s, u_amb = _strip_nullish_union(m_ann.group(2).strip())
            ab, aa = _parse_type_expr_generic(ann_s)
            rhs = (m_ann.group(3) or "").strip()
            cls_q = _enclosing_class(idx)
            if lhs.startswith("self.") and cls_q:
                bindings.append(
                    (
                        file_path,
                        cls_q,
                        lhs[5:],
                        "field",
                        ab,
                        json.dumps(aa),
                        rhs[:160],
                        0,
                        1 if u_amb else 0,
                        idx,
                    )
                )
            elif owner_q != "<module>":
                bindings.append(
                    (
                        file_path,
                        owner_q,
                        lhs,
                        "local",
                        ab,
                        json.dumps(aa),
                        rhs[:160],
                        0,
                        1 if u_amb else 0,
                        idx,
                    )
                )
            elif cls_q:
                bindings.append(
                    (
                        file_path,
                        cls_q,
                        lhs,
                        "class_field",
                        ab,
                        json.dumps(aa),
                        rhs[:160],
                        0,
                        1 if u_amb else 0,
                        idx,
                    )
                )
        else:
            m_eq = re.match(r"^\s*(self\.[A-Za-z_]\w*|[A-Za-z_]\w*)\s*=\s*([^=].+)$", code_line)
            if m_eq:
                lhs = m_eq.group(1).strip()
                rhs = m_eq.group(2).strip()
                cls_q = _enclosing_class(idx)
                t_inf = ""
                mc_c = re.match(r"^([A-Z][A-Za-z0-9_.]*)\s*\(", rhs)
                if mc_c:
                    t_inf = mc_c.group(1)
                if lhs.startswith("self.") and cls_q:
                    bindings.append(
                        (file_path, cls_q, lhs[5:], "field", t_inf, "[]", rhs[:160], 0, 0, idx)
                    )
                elif owner_q != "<module>":
                    bindings.append(
                        (file_path, owner_q, lhs, "local", t_inf, "[]", rhs[:160], 0, 0, idx)
                    )

        for mc in _PY_CALL_QUAL_RE.finditer(code_line):
            chain = mc.group(1)
            recv, mem = chain.rsplit(".", 1)
            callsites.append(
                (
                    file_path,
                    owner_q,
                    owner_nid,
                    recv,
                    mem,
                    0,
                    1 if "." in recv else 0,
                    0,
                    idx,
                    stripped[:140],
                )
            )
        for mb in _PY_CALL_BARE_RE.finditer(code_line):
            fn_nm = mb.group(1)
            if fn_nm in _PY_KEYWORDS or fn_nm == owner_q.split(".")[-1]:
                continue
            callsites.append(
                (file_path, owner_q, owner_nid, "", fn_nm, 0, 0, 0, idx, stripped[:140])
            )

    return _FileAuxData(classes, imports, bindings, callsites, protocols)


def _extract_python_aux(
    file_path: str,
    text: str,
    sym_node_by_qual: dict[str, int],
    sym_rows: list[tuple[int, str, str, str, int, int]] | None = None,
) -> _FileAuxData:
    classes: list[tuple[Any, ...]] = []
    imports: list[tuple[Any, ...]] = []
    bindings: list[tuple[Any, ...]] = []
    callsites: list[tuple[Any, ...]] = []
    protocols: list[tuple[Any, ...]] = []

    try:
        tree = ast.parse(text, filename=file_path)
    except SyntaxError:
        return _extract_python_fallback(file_path, text, sym_rows or [])

    lines = text.splitlines()

    # Collect module-level TypeVar names so PEP 484 implicit generic subclasses capture type_params.
    typevars: set[str] = set()
    for top_tv in tree.body:
        if isinstance(top_tv, ast.Assign) and isinstance(top_tv.value, ast.Call):
            fn_tv = _py_attr_chain(top_tv.value.func).split(".")[-1]
            if fn_tv in ("TypeVar", "ParamSpec"):
                for tgt_tv in top_tv.targets:
                    if isinstance(tgt_tv, ast.Name):
                        typevars.add(tgt_tv.id)

    def _snip(lineno: int) -> str:
        if 1 <= lineno <= len(lines):
            return lines[lineno - 1].strip()[:140]
        return ""

    # Imports
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for al in node.names:
                local = al.asname or al.name.split(".")[-1]
                imports.append((file_path, local, al.name, al.name, ""))
        elif isinstance(node, ast.ImportFrom):
            mod = ("." * int(node.level or 0)) + (node.module or "")
            for al in node.names:
                local = al.asname or al.name
                imports.append((file_path, local, mod, al.name, ""))

    def _walk_func(
        fn: ast.FunctionDef | ast.AsyncFunctionDef,
        qualname: str,
        class_qual: str | None,
    ) -> None:
        caller_nid = sym_node_by_qual.get(qualname)
        is_prop = False
        for dec in fn.decorator_list:
            dec_s = _py_unparse_safe(dec)
            if dec_s.endswith(("property", "cached_property")):
                is_prop = True
            m_rt = re.search(
                r"\.(get|post|put|patch|delete|options|head)\(\s*['\"]([^'\"]+)['\"]",
                dec_s,
                re.IGNORECASE,
            )
            if m_rt:
                protocols.append(
                    (
                        file_path,
                        qualname,
                        "http",
                        m_rt.group(1).upper(),
                        m_rt.group(2),
                        "handler",
                        int(fn.lineno),
                        int(getattr(fn, "end_lineno", fn.lineno) or fn.lineno),
                    )
                )

        if fn.returns is not None:
            ret_raw = _py_unparse_safe(fn.returns)
            ret_s, union_amb = _strip_nullish_union(ret_raw)
            ret_base, ret_args = _parse_type_expr_generic(ret_s)
            is_amb = 1 if (union_amb or ret_base == "Any") else 0
            bindings.append(
                (
                    file_path,
                    qualname,
                    "__return__",
                    "return",
                    ret_base,
                    json.dumps(ret_args),
                    ret_raw,
                    0,
                    is_amb,
                    int(fn.lineno),
                )
            )
            if is_prop and class_qual:
                bindings.append(
                    (
                        file_path,
                        class_qual,
                        fn.name,
                        "property",
                        ret_base,
                        json.dumps(ret_args),
                        ret_raw,
                        0,
                        is_amb,
                        int(fn.lineno),
                    )
                )

        all_args = [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs]
        for a in all_args:
            if a.annotation is not None:
                ann_raw = _py_unparse_safe(a.annotation)
                ann_s, union_amb = _strip_nullish_union(ann_raw)
                ann_base, ann_args = _parse_type_expr_generic(ann_s)
                is_amb = 1 if (union_amb or ann_base == "Any") else 0
                bindings.append(
                    (
                        file_path,
                        qualname,
                        a.arg,
                        "param",
                        ann_base,
                        json.dumps(ann_args),
                        ann_raw,
                        0,
                        is_amb,
                        int(a.lineno),
                    )
                )

        seen_locals: dict[str, str] = {}

        def _record_assign(
            var_name: str,
            owner: str,
            kind: str,
            type_s: str,
            init_s: str,
            awaited: bool,
            lineno: int,
        ) -> None:
            clean_t, union_amb = _strip_nullish_union(type_s)
            t_base, t_args = _parse_type_expr_generic(clean_t)
            is_amb = 1 if union_amb else 0
            prev = seen_locals.get(f"{owner}:{var_name}")
            if prev is not None and prev != (t_base or init_s):
                is_amb = 1
            seen_locals[f"{owner}:{var_name}"] = t_base or init_s
            bindings.append(
                (
                    file_path,
                    owner,
                    var_name,
                    kind,
                    t_base,
                    json.dumps(t_args),
                    init_s[:160],
                    1 if awaited else 0,
                    is_amb,
                    lineno,
                )
            )

        awaited_call_ids: set[int] = set()
        for sub_aw in ast.walk(fn):
            if isinstance(sub_aw, ast.Await) and isinstance(sub_aw.value, ast.Call):
                awaited_call_ids.add(id(sub_aw.value))

        unannotated_return_ctors: set[str] = set()
        unannotated_return_non_ctor = False

        for sub in ast.walk(fn):
            if sub is not fn and isinstance(
                sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            ):
                continue
            if isinstance(sub, ast.Return) and fn.returns is None and not is_prop:
                if isinstance(sub.value, ast.Call):
                    cc_ret = _py_attr_chain(sub.value.func)
                    if cc_ret and cc_ret.split(".")[-1][:1].isupper():
                        unannotated_return_ctors.add(cc_ret)
                    else:
                        unannotated_return_non_ctor = True
                elif sub.value is not None:
                    unannotated_return_non_ctor = True
            if isinstance(sub, ast.AnnAssign):
                ann_s = _py_unparse_safe(sub.annotation)
                val_node = sub.value
                awaited = isinstance(val_node, ast.Await)
                inner_val = val_node.value if isinstance(val_node, ast.Await) else val_node
                init_s = _py_unparse_safe(inner_val)
                if isinstance(sub.target, ast.Name):
                    _record_assign(
                        sub.target.id, qualname, "local", ann_s, init_s, awaited, int(sub.lineno)
                    )
                elif (
                    isinstance(sub.target, ast.Attribute)
                    and isinstance(sub.target.value, ast.Name)
                    and sub.target.value.id == "self"
                    and class_qual
                ):
                    _record_assign(
                        sub.target.attr,
                        class_qual,
                        "field",
                        ann_s,
                        init_s,
                        awaited,
                        int(sub.lineno),
                    )
            elif isinstance(sub, ast.Assign):
                val_node = sub.value
                awaited = isinstance(val_node, ast.Await)
                inner_val = val_node.value if isinstance(val_node, ast.Await) else val_node
                init_s = _py_unparse_safe(inner_val)
                inferred_type = ""
                if isinstance(inner_val, ast.Call):
                    cal_chain = _py_attr_chain(inner_val.func)
                    tail_nm = cal_chain.split(".")[-1]
                    if tail_nm and tail_nm[0].isupper():
                        inferred_type = cal_chain
                for tgt in sub.targets:
                    if isinstance(tgt, ast.Name):
                        _record_assign(
                            tgt.id,
                            qualname,
                            "local",
                            inferred_type,
                            init_s,
                            awaited,
                            int(sub.lineno),
                        )
                    elif (
                        isinstance(tgt, ast.Attribute)
                        and isinstance(tgt.value, ast.Name)
                        and tgt.value.id == "self"
                        and class_qual
                    ):
                        _record_assign(
                            tgt.attr,
                            class_qual,
                            "field",
                            inferred_type,
                            init_s,
                            awaited,
                            int(sub.lineno),
                        )
            elif (
                isinstance(sub, ast.Return)
                and is_prop
                and fn.returns is None
                and class_qual
                and sub.value is not None
            ):
                val_s = _py_unparse_safe(sub.value)
                t_inf = ""
                if isinstance(sub.value, ast.Call):
                    cc = _py_attr_chain(sub.value.func)
                    if cc and cc.split(".")[-1][:1].isupper():
                        t_inf = cc
                bindings.append(
                    (
                        file_path,
                        class_qual,
                        fn.name,
                        "property_expr",
                        t_inf,
                        "[]",
                        val_s[:160],
                        0,
                        0,
                        int(sub.lineno),
                    )
                )
            elif isinstance(sub, ast.Call):
                is_aw = 1 if id(sub) in awaited_call_ids else 0
                if isinstance(sub.func, ast.Attribute):
                    recv = _py_attr_chain(sub.func.value)
                    mem = sub.func.attr
                    callsites.append(
                        (
                            file_path,
                            qualname,
                            caller_nid,
                            recv,
                            mem,
                            len(sub.args) + len(sub.keywords),
                            1 if "." in recv else 0,
                            is_aw,
                            int(sub.lineno),
                            _snip(int(sub.lineno)),
                        )
                    )
                elif isinstance(sub.func, ast.Name):
                    callsites.append(
                        (
                            file_path,
                            qualname,
                            caller_nid,
                            "",
                            sub.func.id,
                            len(sub.args) + len(sub.keywords),
                            0,
                            is_aw,
                            int(sub.lineno),
                            _snip(int(sub.lineno)),
                        )
                    )

        if (
            fn.returns is None
            and not is_prop
            and not unannotated_return_non_ctor
            and len(unannotated_return_ctors) == 1
        ):
            ctor_ret = next(iter(unannotated_return_ctors))
            bindings.append(
                (
                    file_path,
                    qualname,
                    "__return__",
                    "return_ctor",
                    ctor_ret,
                    "[]",
                    ctor_ret,
                    0,
                    0,
                    int(fn.lineno),
                )
            )

    for top in tree.body:
        if isinstance(top, ast.ClassDef):
            cls_q = top.name
            bases: list[str] = []
            type_params: list[str] = []
            type_args_by_base: dict[str, list[str]] = {}
            for b in top.bases:
                b_raw = _py_unparse_safe(b)
                b_name, b_args = _parse_type_expr_generic(b_raw)
                if b_name.split(".")[-1] == "Generic":
                    for tp in b_args:
                        if tp not in type_params:
                            type_params.append(tp)
                elif b_name:
                    bases.append(b_name)
                    if b_args:
                        type_args_by_base[b_name.split(".")[-1]] = b_args
                        # PEP 484: free TypeVars in base subscripts parameterize this subclass!
                        for ba in b_args:
                            if ba in typevars and ba not in type_params:
                                type_params.append(ba)
            classes.append(
                (
                    file_path,
                    sym_node_by_qual.get(cls_q),
                    cls_q,
                    top.name,
                    "python",
                    "class",
                    json.dumps(bases),
                    json.dumps(type_params),
                    json.dumps(type_args_by_base),
                    "[]",
                    int(top.lineno),
                    int(getattr(top, "end_lineno", top.lineno) or top.lineno),
                )
            )
            for item in top.body:
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    ann_raw = _py_unparse_safe(item.annotation)
                    ann_s, u_amb = _strip_nullish_union(ann_raw)
                    ab, aa = _parse_type_expr_generic(ann_s)
                    bindings.append(
                        (
                            file_path,
                            cls_q,
                            item.target.id,
                            "class_field",
                            ab,
                            json.dumps(aa),
                            _py_unparse_safe(item.value)[:160],
                            0,
                            1 if u_amb else 0,
                            int(item.lineno),
                        )
                    )
                elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    _walk_func(item, f"{cls_q}.{item.name}", cls_q)
        elif isinstance(top, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _walk_func(top, top.name, None)

    return _FileAuxData(classes, imports, bindings, callsites, protocols)


_TS_CLASS_RE = re.compile(
    r"\b(?:export\s+)?(?:abstract\s+)?(?:class|interface)\s+([A-Za-z_]\w*)"
    r"(?:\s*<([^>]+)>)?(?:\s+extends\s+([A-Za-z_][\w.]*(?:\s*<[^>]+>)?))?"
    r"(?:\s+implements\s+([^{]+))?"
)
_TS_IMPORT_RE = re.compile(
    r"import\s+(?:type\s+)?(?:\{([^}]+)\}|([A-Za-z_]\w*))\s+from\s+['\"]([^'\"]+)['\"]"
)
_TS_REEXPORT_RE = re.compile(
    r"export\s+\{([^}]+)\}\s+from\s+['\"]([^'\"]+)['\"]"
)
_TS_CALL_RE = re.compile(r"(await\s+)?([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+)\s*\(")
_TS_ASSIGN_RE = re.compile(
    r"(?:const|let|var|private|public|protected|readonly)?\s*(this\.[A-Za-z_$]\w*|[A-Za-z_$]\w*)"
    r"(?:\s*:\s*([A-Za-z_][\w.<>\[\]| ]+))?\s*=\s*(await\s+)?([^\n;]+)"
)
_TS_FUNC_RET_RE = re.compile(
    r"(?:async\s+)?(?:function\s+([A-Za-z_$]\w*)|([A-Za-z_$]\w*)\s*)\([^)]*\)"
    r"\s*:\s*([A-Za-z_][\w.<>\[\]| ]+)"
)
_TS_BARE_CALL_RE = re.compile(r"(?<![.\w$])(await\s+)?([A-Za-z_$]\w*)\s*\(")
_TS_JSX_CB_RE = re.compile(r"\b(on[A-Z]\w*)\s*=\s*\{\s*([A-Za-z_$]\w*)\s*\}")
_TS_LISTENER_CB_RE = re.compile(
    r"\b(?:register\w*(?:Listener|Callback|Handler)|addEventListener)\s*\([^)]*?\b([A-Za-z_$]\w*)\s*\)"
)
_TS_QUERY_PARAM_RE = re.compile(r"[?&]([a-zA-Z][a-zA-Z0-9_]{3,24})=")
_TS_CONST_SQL_REF_RE = re.compile(r"\b([A-Z][A-Z0-9_]{4,}|[a-zA-Z_]\w*(?:Query|SQL|Stmt))\b")


def _extract_ts_js_aux(
    file_path: str,
    text: str,
    language: str,
    sym_rows: list[tuple[int, str, str, str, int, int]],
) -> _FileAuxData:
    classes: list[tuple[Any, ...]] = []
    imports: list[tuple[Any, ...]] = []
    bindings: list[tuple[Any, ...]] = []
    callsites: list[tuple[Any, ...]] = []
    protocols: list[tuple[Any, ...]] = []
    data_refs: list[tuple[Any, ...]] = []
    lines = text.splitlines()
    sym_short_names = {sn for _nid, _qn, sn, _sub, _ls, _le in sym_rows}

    for m in _TS_IMPORT_RE.finditer(text):
        mod = m.group(3)
        if m.group(1):
            for spec in m.group(1).split(","):
                parts = [p.strip() for p in spec.strip().split(" as ") if p.strip()]
                if parts:
                    orig = parts[0]
                    local = parts[-1]
                    imports.append((file_path, local, mod, orig, ""))
        elif m.group(2):
            imports.append((file_path, m.group(2), mod, "default", ""))
    for m in _TS_REEXPORT_RE.finditer(text):
        mod = m.group(2)
        for spec in m.group(1).split(","):
            parts = [p.strip() for p in spec.strip().split(" as ") if p.strip()]
            if parts:
                imports.append((file_path, parts[-1], mod, parts[0], ""))

    for m in _TS_CLASS_RE.finditer(text):
        ln = text.count("\n", 0, m.start()) + 1
        cname = m.group(1)
        tparams = [t.strip().split()[0] for t in (m.group(2) or "").split(",") if t.strip()]
        bases: list[str] = []
        targs_map: dict[str, list[str]] = {}
        if m.group(3):
            bn, ba = _parse_type_expr_generic(m.group(3).strip())
            bases.append(bn)
            if ba:
                targs_map[bn.split(".")[-1]] = ba
        if m.group(4):
            for impl in m.group(4).split(","):
                bn, ba = _parse_type_expr_generic(impl.strip())
                if bn:
                    bases.append(bn)
                    if ba:
                        targs_map[bn.split(".")[-1]] = ba
        classes.append(
            (
                file_path,
                None,
                cname,
                cname,
                language,
                "class",
                json.dumps(bases),
                json.dumps(tparams),
                json.dumps(targs_map),
                "[]",
                ln,
                ln,
            )
        )

    def _enclosing_sym(lineno: int) -> tuple[str, int | None]:
        best: tuple[int, str, int] | None = None
        for nid, qn, _sn, sub, ls, le in sym_rows:
            if ls <= lineno <= le and sub not in ("class", "interface"):
                span = le - ls
                if best is None or span < best[0]:
                    best = (span, qn, nid)
        return (best[1], best[2]) if best else ("<module>", None)

    in_block_comment = False
    for idx, line in enumerate(lines, start=1):
        stripped_ln = line.lstrip()
        if in_block_comment:
            if "*/" in stripped_ln:
                in_block_comment = False
            continue
        if stripped_ln.startswith("/*"):
            if "*/" not in stripped_ln[2:]:
                in_block_comment = True
            continue
        if stripped_ln.startswith("//"):
            continue
        code_line = re.sub(r"(?<!:)//.*$", "", line)
        owner_q, owner_nid = _enclosing_sym(idx)
        m_ret = _TS_FUNC_RET_RE.search(code_line)
        if m_ret:
            fn_nm = m_ret.group(1) or m_ret.group(2) or ""
            if fn_nm and fn_nm not in _JS_KEYWORDS:
                ret_clean, u_amb = _strip_nullish_union(m_ret.group(3).strip())
                rb, ra = _parse_type_expr_generic(ret_clean)
                bindings.append(
                    (
                        file_path,
                        owner_q if owner_q != "<module>" else fn_nm,
                        "__return__",
                        "return",
                        rb,
                        json.dumps(ra),
                        m_ret.group(3).strip()[:120],
                        0,
                        1 if u_amb else 0,
                        idx,
                    )
                )
        m_as = _TS_ASSIGN_RE.search(code_line)
        if m_as:
            var = m_as.group(1).strip()
            t_raw = (m_as.group(2) or "").strip()
            aw = bool(m_as.group(3))
            rhs = m_as.group(4).strip()
            t_clean, u_amb = _strip_nullish_union(t_raw)
            t_base, t_args = _parse_type_expr_generic(t_clean)
            if not t_base:
                m_new = re.match(r"new\s+([A-Za-z_][\w.]*)", rhs)
                if m_new:
                    t_base = m_new.group(1)
            target_owner = owner_q
            if var.startswith("this.") and "." in owner_q:
                target_owner = owner_q.rsplit(".", 1)[0]
                var = var[5:]
            bindings.append(
                (
                    file_path,
                    target_owner,
                    var,
                    "field" if m_as.group(1).startswith("this.") else "local",
                    t_base,
                    json.dumps(t_args),
                    rhs[:160],
                    1 if aw else 0,
                    1 if u_amb else 0,
                    idx,
                )
            )
        for mc in _TS_CALL_RE.finditer(code_line):
            chain = mc.group(2)
            recv, mem = chain.rsplit(".", 1)
            callsites.append(
                (
                    file_path,
                    owner_q,
                    owner_nid,
                    recv,
                    mem,
                    0,
                    1 if "." in recv else 0,
                    1 if mc.group(1) else 0,
                    idx,
                    line.strip()[:140],
                )
            )
            if "client" in recv.lower() and mem and mem[0].islower():
                rpc_method = mem[0].upper() + mem[1:]
                protocols.append(
                    (file_path, owner_q, "rpc", "CALL", rpc_method, "client_call", idx, idx)
                )
        for mb in _TS_BARE_CALL_RE.finditer(code_line):
            fn_nm = mb.group(2)
            if fn_nm in _JS_KEYWORDS or fn_nm == owner_q.split(".")[-1]:
                continue
            callsites.append(
                (
                    file_path,
                    owner_q,
                    owner_nid,
                    "",
                    fn_nm,
                    0,
                    0,
                    1 if mb.group(1) else 0,
                    idx,
                    line.strip()[:140],
                )
            )
        for mj in _TS_JSX_CB_RE.finditer(code_line):
            cb_name = mj.group(2)
            if cb_name not in _JS_KEYWORDS:
                callsites.append(
                    (
                        file_path,
                        owner_q,
                        owner_nid,
                        "",
                        cb_name,
                        0,
                        0,
                        0,
                        idx,
                        line.strip()[:140],
                    )
                )
        for ml in _TS_LISTENER_CB_RE.finditer(code_line):
            cb_name = ml.group(1)
            if cb_name not in _JS_KEYWORDS and cb_name in sym_short_names:
                callsites.append(
                    (
                        file_path,
                        owner_q,
                        owner_nid,
                        "",
                        cb_name,
                        0,
                        0,
                        0,
                        idx,
                        line.strip()[:140],
                    )
                )
        # Generic streaming & query-parameter client protocol markers
        if "new WebSocket(" in code_line:
            protocols.append(
                (file_path, owner_q, "stream", "WS", "websocket", "client_call", idx, idx)
            )
        elif "new EventSource(" in code_line:
            protocols.append(
                (file_path, owner_q, "stream", "SSE", "eventsource", "client_call", idx, idx)
            )
        for mq in _TS_QUERY_PARAM_RE.finditer(code_line):
            p_nm = mq.group(1).lower()
            protocols.append(
                (file_path, owner_q, "query_param", "GET", p_nm, "client_call", idx, idx)
            )
        if owner_q != "<module>":
            for mdr in _TS_CONST_SQL_REF_RE.finditer(code_line):
                ident = mdr.group(1)
                if ident != owner_q.split(".")[-1]:
                    data_refs.append(
                        (file_path, owner_q, owner_nid, ident, ident, "const_ref", idx)
                    )

    # Connect parent functions/methods/hooks to directly nested named event/callback handlers
    # (e.g. Connection.start -> Connection.start.this.ws.onmessage, hook -> handleMessage).
    func_rows = [
        (nid, qn, sn, sub, ls, le)
        for nid, qn, sn, sub, ls, le in sym_rows
        if sub not in ("class", "interface", "module")
    ]
    for p_nid, p_qn, _p_sn, _p_sub, p_ls, p_le in func_rows:
        p_pref = f"{p_qn}."
        for _c_nid, c_qn, _c_sn, _c_sub, c_ls, c_le in func_rows:
            if c_qn.startswith(p_pref) and p_ls < c_ls <= c_le <= p_le:
                callsites.append(
                    (
                        file_path,
                        p_qn,
                        p_nid,
                        "",
                        c_qn,
                        0,
                        0,
                        0,
                        c_ls,
                        f"nested:{c_qn}"[:140],
                    )
                )

    return _FileAuxData(classes, imports, bindings, callsites, protocols, data_refs)


_GO_STRUCT_RE = re.compile(r"type\s+([A-Za-z_]\w*)\s+struct\s*\{([^}]*)\}", re.DOTALL)
_GO_METHOD_RE = re.compile(
    r"func\s*\(\s*([A-Za-z_]\w*)\s+(\*?)([A-Za-z_]\w*)\s*\)\s+"
    r"([A-Za-z_]\w*)\s*\(([^)]*)\)\s*([^{]*)\{"
)
_GO_FUNC_RE = re.compile(r"func\s+([A-Za-z_]\w*)\s*\(([^)]*)\)\s*([^{]*)\{")
_GO_IMPORT_LINE_RE = re.compile(r'(?:([A-Za-z_]\w*)\s+)?"([^"]+)"')
_GO_CALL_RE = re.compile(r"([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)\s*\(")
_GO_BARE_CALL_RE = re.compile(r"(?<![.\w])([A-Za-z_]\w*)\s*\(")
_GO_FIELD_VAL_RE = re.compile(r"^\s*([A-Za-z_]\w*)\s*:\s*([A-Za-z_]\w*)\s*,?\s*$")
_GO_CHAIN_FIELD_READ_RE = re.compile(
    r"(?<![.\w])([A-Za-z_]\w*(?:\.[A-Za-z_]\w*){2,3})(?!\s*\()"
)
_GO_QUERY_CONST_REF_RE = re.compile(r"\b([A-Za-z_]\w*(?:Query|SQL|Stmt|Sql))\b")
_GO_QUERY_PARAM_RE = re.compile(
    r'(?:Query\(\)\.Get|FormValue|readParam|readBoolParam|readIntParam|readStrParam)'
    r'\s*\([^)]*"([a-zA-Z][a-zA-Z0-9_]{3,24})"'
)
_GO_KEYWORDS: frozenset[str] = frozenset(
    {
        "if",
        "for",
        "switch",
        "select",
        "func",
        "return",
        "defer",
        "go",
        "make",
        "new",
        "len",
        "cap",
        "true",
        "false",
        "nil",
        "string",
        "int",
        "bool",
        "error",
        "byte",
    }
)


def _extract_go_aux(
    file_path: str,
    text: str,
    sym_rows: list[tuple[int, str, str, str, int, int]],
) -> _FileAuxData:
    classes: list[tuple[Any, ...]] = []
    imports: list[tuple[Any, ...]] = []
    bindings: list[tuple[Any, ...]] = []
    callsites: list[tuple[Any, ...]] = []
    protocols: list[tuple[Any, ...]] = []
    data_refs: list[tuple[Any, ...]] = []
    lines = text.splitlines()

    def _enclosing_sym(lineno: int) -> tuple[str, int | None]:
        best: tuple[int, str, int] | None = None
        for nid, qn, _sn, sub, ls, le in sym_rows:
            if ls <= lineno <= le and sub not in ("struct", "interface", "type", "class", "module"):
                span = le - ls
                if best is None or span < best[0]:
                    best = (span, qn, nid)
        return (best[1], best[2]) if best else ("<module>", None)

    in_imp = False
    for raw_line in lines:
        s = raw_line.strip()
        if s.startswith("import ("):
            in_imp = True
            continue
        if in_imp and s == ")":
            in_imp = False
            continue
        if in_imp or s.startswith("import "):
            imp_body = s.removeprefix("import ").strip() if s.startswith("import ") else s
            mi = _GO_IMPORT_LINE_RE.search(imp_body)
            if mi:
                pkg = mi.group(2)
                alias = mi.group(1) or pkg.rsplit("/", 1)[-1]
                imports.append((file_path, alias, pkg, alias, ""))

    for m in _GO_STRUCT_RE.finditer(text):
        sname = m.group(1)
        body = m.group(2)
        ln_start = text.count("\n", 0, m.start()) + 1
        end_ln = text.count("\n", 0, m.end()) + 1
        embedded: list[str] = []
        for idx_f, raw_fl in enumerate(body.splitlines(), start=ln_start):
            fl = raw_fl.split("//", 1)[0].split("`", 1)[0].strip()
            if not fl:
                continue
            parts = fl.split()
            if len(parts) == 1:
                emb = parts[0].lstrip("*")
                embedded.append(emb)
            elif len(parts) >= 2:
                fname = parts[0]
                ftype = parts[1]
                fb, fa = _parse_type_expr_generic(ftype)
                bindings.append(
                    (
                        file_path,
                        sname,
                        fname,
                        "struct_field",
                        fb,
                        json.dumps(fa),
                        ftype,
                        0,
                        0,
                        idx_f,
                    )
                )
        classes.append(
            (
                file_path,
                None,
                sname,
                sname,
                "go",
                "struct",
                json.dumps(embedded),
                "[]",
                "{}",
                json.dumps(embedded),
                ln_start,
                end_ln,
            )
        )

    for m in _GO_METHOD_RE.finditer(text):
        recv_var, _ptr, recv_type, mname, params, ret = m.groups()
        ln_m = text.count("\n", 0, m.start()) + 1
        enc_q, _enc_nid = _enclosing_sym(ln_m)
        sym_q = enc_q if enc_q != "<module>" else mname
        # Map Go receiver method -> actual indexed symbol qualname (often bare `mname` in Go).
        bindings.append(
            (file_path, recv_type, mname, "go_method", recv_type, "[]", sym_q, 0, 0, ln_m)
        )
        bindings.append(
            (file_path, sym_q, recv_var, "receiver", recv_type, "[]", recv_type, 0, 0, ln_m)
        )
        ret_s = ret.strip().strip("()")
        for part in [p.strip() for p in ret_s.split(",") if p.strip()]:
            if part != "error":
                rb, ra = _parse_type_expr_generic(part.split()[-1])
                bindings.append(
                    (
                        file_path,
                        sym_q,
                        "__return__",
                        "return",
                        rb,
                        json.dumps(ra),
                        ret_s[:120],
                        0,
                        0,
                        ln_m,
                    )
                )
                break
        for p_part in [p.strip() for p in params.split(",") if p.strip()]:
            p_toks = p_part.split()
            if len(p_toks) >= 2:
                p_nm = p_toks[0]
                p_t = p_toks[-1].lstrip("*")
                p_base = p_t.rsplit(".", 1)[-1]
                if p_nm not in _GO_KEYWORDS and p_base[:1].isupper():
                    bindings.append(
                        (file_path, sym_q, p_nm, "param", p_base, "[]", p_t, 0, 0, ln_m)
                    )
        if "context.Context" in params and "Request" in params and mname[:1].isupper():
            protocols.append((file_path, sym_q, "rpc", "HANDLER", mname, "handler", ln_m, ln_m))

    for m in _GO_FUNC_RE.finditer(text):
        fname, f_params, ret = m.groups()
        ln_f = text.count("\n", 0, m.start()) + 1
        for p_part in [p.strip() for p in f_params.split(",") if p.strip()]:
            p_toks = p_part.split()
            if len(p_toks) >= 2:
                p_nm = p_toks[0]
                p_t = p_toks[-1].lstrip("*")
                p_base = p_t.rsplit(".", 1)[-1]
                if p_nm not in _GO_KEYWORDS and p_base[:1].isupper():
                    bindings.append(
                        (file_path, fname, p_nm, "param", p_base, "[]", p_t, 0, 0, ln_f)
                    )
        ret_s = ret.strip().strip("()")
        for part in [p.strip() for p in ret_s.split(",") if p.strip()]:
            if part != "error":
                rb, ra = _parse_type_expr_generic(part.split()[-1])
                bindings.append(
                    (
                        file_path,
                        fname,
                        "__return__",
                        "return",
                        rb,
                        json.dumps(ra),
                        ret_s[:120],
                        0,
                        0,
                        ln_f,
                    )
                )
                break

    for idx, line in enumerate(lines, start=1):
        code_line = line.split("//", 1)[0]
        owner_q, owner_nid = _enclosing_sym(idx)
        for mc in _GO_CALL_RE.finditer(code_line):
            chain = mc.group(1)
            recv, mem = chain.rsplit(".", 1)
            callsites.append(
                (
                    file_path,
                    owner_q,
                    owner_nid,
                    recv,
                    mem,
                    0,
                    1 if "." in recv else 0,
                    0,
                    idx,
                    line.strip()[:140],
                )
            )
        for mb in _GO_BARE_CALL_RE.finditer(code_line):
            fn_nm = mb.group(1)
            if fn_nm in _GO_KEYWORDS or fn_nm == owner_q.split(".")[-1]:
                continue
            if code_line.lstrip().startswith("func "):
                continue
            callsites.append(
                (
                    file_path,
                    owner_q,
                    owner_nid,
                    "",
                    fn_nm,
                    0,
                    0,
                    0,
                    idx,
                    line.strip()[:140],
                )
            )
        m_short = re.match(
            r"^\s*([A-Za-z_]\w*)(?:\s*,\s*[A-Za-z_]\w*)?\s*:=\s*([^\n]+)", code_line
        )
        if m_short:
            bindings.append(
                (
                    file_path,
                    owner_q,
                    m_short.group(1),
                    "local",
                    "",
                    "[]",
                    m_short.group(2).strip()[:160],
                    0,
                    0,
                    idx,
                )
            )
        # Struct-literal field-to-identifier mappings (e.g. query tables, driver configs)
        m_fv = _GO_FIELD_VAL_RE.match(code_line)
        if m_fv:
            f_key, f_val = m_fv.group(1), m_fv.group(2)
            if f_key not in _GO_KEYWORDS and f_val not in _GO_KEYWORDS and len(f_val) >= 4:
                bindings.append(
                    (
                        file_path,
                        "<module>",
                        f_key,
                        "field_value_ref",
                        "",
                        "[]",
                        f_val,
                        0,
                        0,
                        idx,
                    )
                )
        # Structural data/constant references inside Go executable bodies (e.g. c.queries.foo)
        if owner_q != "<module>":
            for mfr in _GO_CHAIN_FIELD_READ_RE.finditer(code_line):
                expr_r = mfr.group(1)
                tgt_f = expr_r.rsplit(".", 1)[-1]
                if len(tgt_f) >= 4 and tgt_f not in _GO_KEYWORDS:
                    data_refs.append(
                        (file_path, owner_q, owner_nid, expr_r, tgt_f, "field_read", idx)
                    )
            for mqr in _GO_QUERY_CONST_REF_RE.finditer(code_line):
                ident_q = mqr.group(1)
                if ident_q != owner_q.split(".")[-1]:
                    data_refs.append(
                        (file_path, owner_q, owner_nid, ident_q, ident_q, "const_ref", idx)
                    )
            if ".Upgrade(" in code_line or "websocket.Upgrader" in code_line:
                protocols.append(
                    (file_path, owner_q, "stream", "WS", "websocket", "handler", idx, idx)
                )
            elif "text/event-stream" in code_line:
                protocols.append(
                    (file_path, owner_q, "stream", "SSE", "eventsource", "handler", idx, idx)
                )
            for mqp in _GO_QUERY_PARAM_RE.finditer(code_line):
                p_nm = mqp.group(1).lower()
                protocols.append(
                    (file_path, owner_q, "query_param", "GET", p_nm, "handler", idx, idx)
                )

    return _FileAuxData(classes, imports, bindings, callsites, protocols, data_refs)


_JAVA_CLASS_RE = re.compile(
    r"\b(?:public\s+|protected\s+|private\s+|abstract\s+|final\s+)*"
    r"(class|interface)\s+([A-Za-z_]\w*)(?:\s*<([^>]+)>)?"
    r"(?:\s+extends\s+([A-Za-z_][\w.]*(?:\s*<[^>]+>)?))?"
    r"(?:\s+implements\s+([^{]+))?"
)
_JAVA_IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z_][\w.]*)\.([A-Za-z_]\w*)\s*;", re.MULTILINE)
_JAVA_CALL_RE = re.compile(r"([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)\s*\(")
_JAVA_FIELD_OR_LOCAL_RE = re.compile(
    r"^\s*(?:private|protected|public)?\s*(?:static\s+)?(?:final\s+)?"
    r"([A-Z][A-Za-z0-9_<>., ]*?)\s+([a-z_][A-Za-z0-9_]*)\s*(?:=\s*([^;]+))?;"
)


def _extract_java_aux(
    file_path: str,
    text: str,
    sym_rows: list[tuple[int, str, str, str, int, int]],
) -> _FileAuxData:
    classes: list[tuple[Any, ...]] = []
    imports: list[tuple[Any, ...]] = []
    bindings: list[tuple[Any, ...]] = []
    callsites: list[tuple[Any, ...]] = []
    protocols: list[tuple[Any, ...]] = []
    lines = text.splitlines()

    for m in _JAVA_IMPORT_RE.finditer(text):
        imports.append((file_path, m.group(2), m.group(1), m.group(2), ""))

    for m in _JAVA_CLASS_RE.finditer(text):
        ln_c = text.count("\n", 0, m.start()) + 1
        kind, cname = m.group(1), m.group(2)
        tparams = [t.strip().split()[0] for t in (m.group(3) or "").split(",") if t.strip()]
        bases: list[str] = []
        targs_map: dict[str, list[str]] = {}
        if m.group(4):
            bn, ba = _parse_type_expr_generic(m.group(4).strip())
            bases.append(bn)
            if ba:
                targs_map[bn.split(".")[-1]] = ba
        if m.group(5):
            for impl in m.group(5).split(","):
                bn, ba = _parse_type_expr_generic(impl.strip())
                if bn:
                    bases.append(bn)
                    if ba:
                        targs_map[bn.split(".")[-1]] = ba
        classes.append(
            (
                file_path,
                None,
                cname,
                cname,
                "java",
                kind,
                json.dumps(bases),
                json.dumps(tparams),
                json.dumps(targs_map),
                "[]",
                ln_c,
                ln_c,
            )
        )

    def _enclosing_sym(lineno: int) -> tuple[str, int | None]:
        best: tuple[int, str, int] | None = None
        for nid, qn, _sn, sub, ls, le in sym_rows:
            if ls <= lineno <= le and sub not in ("class", "interface"):
                span = le - ls
                if best is None or span < best[0]:
                    best = (span, qn, nid)
        return (best[1], best[2]) if best else ("<module>", None)

    def _enclosing_class(lineno: int) -> str:
        for _nid, qn, _sn, sub, ls, le in sym_rows:
            if ls <= lineno <= le and sub in ("class", "interface"):
                return qn
        return ""

    for idx, line in enumerate(lines, start=1):
        code_line = line.split("//", 1)[0]
        owner_q, owner_nid = _enclosing_sym(idx)
        m_fl = _JAVA_FIELD_OR_LOCAL_RE.match(code_line)
        if m_fl:
            t_raw, v_nm, rhs = m_fl.group(1).strip(), m_fl.group(2).strip(), (m_fl.group(3) or "")
            tb, ta = _parse_type_expr_generic(t_raw)
            b_owner = owner_q if owner_q != "<module>" else _enclosing_class(idx)
            if b_owner and tb:
                bindings.append(
                    (
                        file_path,
                        b_owner,
                        v_nm,
                        "local" if owner_q != "<module>" else "field",
                        tb,
                        json.dumps(ta),
                        rhs.strip()[:160],
                        0,
                        0,
                        idx,
                    )
                )
        for mc in _JAVA_CALL_RE.finditer(code_line):
            chain = mc.group(1)
            recv, mem = chain.rsplit(".", 1)
            callsites.append(
                (
                    file_path,
                    owner_q,
                    owner_nid,
                    recv,
                    mem,
                    0,
                    1 if "." in recv else 0,
                    0,
                    idx,
                    line.strip()[:140],
                )
            )

    return _FileAuxData(classes, imports, bindings, callsites, protocols)


def _extract_proto_aux(file_path: str, text: str) -> _FileAuxData:
    protocols: list[tuple[Any, ...]] = []
    cur_svc = ""
    for idx, line in enumerate(text.splitlines(), start=1):
        ms = re.match(r"^\s*service\s+([A-Za-z_]\w*)", line)
        if ms:
            cur_svc = ms.group(1)
            continue
        mr = re.match(r"^\s*rpc\s+([A-Za-z_]\w*)\s*\(", line)
        if mr:
            rpc_name = mr.group(1)
            qual = f"{cur_svc}.{rpc_name}" if cur_svc else rpc_name
            protocols.append((file_path, qual, "rpc", "RPC", rpc_name, "declaration", idx, idx))
    return _FileAuxData([], [], [], [], protocols)


# ---------------------------------------------------------------------------
# Atomic Snapshot-Versioned Auxiliary Index Builder & Incremental Updater
# ---------------------------------------------------------------------------


def _build_or_update_aux_db(
    snap: SnapshotHandle,
    *,
    force_rebuild: bool = False,
) -> tuple[Path, bool, float]:
    """Ensure immutable `v3_aux_gen_<gen>.sqlite` exists atomically; return `(path, reused, ms)`."""
    t0 = time.perf_counter()
    target = aux_db_path(snap.cache_dir, snap.generation)
    if target.is_file() and not force_rebuild:
        try:
            chk = sqlite3.connect(f"{target.resolve().as_uri()}?mode=ro", uri=True, timeout=2.0)
            try:
                row = chk.execute(
                    "SELECT value FROM v3_meta WHERE key = 'snapshot_id'"
                ).fetchone()
                ver = chk.execute(
                    "SELECT value FROM v3_meta WHERE key = 'schema_version'"
                ).fetchone()
                if (
                    row is not None
                    and str(row[0]) == snap.snapshot_id
                    and ver is not None
                    and int(ver[0]) == V3_AUX_SCHEMA_VERSION
                ):
                    return target, True, round((time.perf_counter() - t0) * 1000.0, 2)
            finally:
                chk.close()
        except Exception:
            pass

    tmp_path = snap.cache_dir / f".tmp_v3_aux_gen_{snap.generation}.{os.getpid()}.sqlite"
    with contextlib.suppress(OSError):
        tmp_path.unlink()

    # Check if an earlier generation's aux DB exists for safe incremental reuse!
    prev_db: Path | None = None
    if not force_rebuild and snap.generation > 1:
        cand_prev = aux_db_path(snap.cache_dir, snap.generation - 1)
        if cand_prev.is_file():
            prev_db = cand_prev

    cur_files_rows = snap.conn.execute(
        "SELECT path, language, sha256 FROM files ORDER BY path ASC"
    ).fetchall()
    cur_files: dict[str, tuple[str, str]] = {
        str(r["path"]): (str(r["language"] or "unknown"), str(r["sha256"] or ""))
        for r in cur_files_rows
    }

    dirty_paths: set[str] = set(cur_files.keys())
    deleted_paths: set[str] = set()
    incremental_ok = False

    if prev_db is not None:
        try:
            shutil.copy2(prev_db, tmp_path)
            conn = sqlite3.connect(str(tmp_path), isolation_level=None)
            try:
                ver_r = conn.execute(
                    "SELECT value FROM v3_meta WHERE key = 'schema_version'"
                ).fetchone()
                if ver_r is None or int(ver_r[0]) != V3_AUX_SCHEMA_VERSION:
                    raise RuntimeError("schema_version_mismatch")
                prev_files = {
                    str(r[0]): str(r[1])
                    for r in conn.execute("SELECT file_path, sha256 FROM v3_files").fetchall()
                }
                changed = {
                    p for p, (_l, sha) in cur_files.items() if prev_files.get(p) != sha
                }
                deleted_paths = set(prev_files.keys()) - set(cur_files.keys())
                # Transitive invalidation for files importing or subclassing changed/deleted files.
                affected = set(changed) | set(deleted_paths)
                if affected:
                    aff_stems = {Path(p).stem for p in affected}
                    imp_rows = conn.execute(
                        "SELECT DISTINCT file_path, target_module FROM v3_imports"
                    ).fetchall()
                    for fp_i, tm_i in imp_rows:
                        if any(st in str(tm_i) for st in aff_stems if len(st) >= 3):
                            affected.add(str(fp_i))
                    cls_names = {
                        str(r[0])
                        for r in conn.execute(
                            f"SELECT short_name FROM v3_classes WHERE file_path IN "
                            f"({','.join('?' for _ in affected)})",
                            sorted(affected),
                        ).fetchall()
                    }
                    if cls_names:
                        for fp_c, b_json in conn.execute(
                            "SELECT file_path, bases_json FROM v3_classes"
                        ).fetchall():
                            if any(cn in str(b_json) for cn in cls_names):
                                affected.add(str(fp_c))
                dirty_paths = {p for p in affected if p in cur_files}
                drop_paths = affected | deleted_paths
                if drop_paths:
                    conn.execute("BEGIN IMMEDIATE")
                    for tbl in (
                        "v3_files",
                        "v3_classes",
                        "v3_imports",
                        "v3_bindings",
                        "v3_callsites",
                        "v3_protocols",
                        "v3_data_refs",
                        "v3_symbols_meta",
                    ):
                        for dp in drop_paths:
                            conn.execute(f"DELETE FROM {tbl} WHERE file_path = ?", (dp,))
                    for dp in drop_paths:
                        conn.execute("DELETE FROM v3_symbol_fts WHERE file_path = ?", (dp,))
                    conn.execute("COMMIT")
                incremental_ok = True
            finally:
                conn.close()
        except Exception:
            with contextlib.suppress(OSError):
                tmp_path.unlink()
            dirty_paths = set(cur_files.keys())
            incremental_ok = False

    conn = sqlite3.connect(str(tmp_path), isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode = OFF")
        conn.execute("PRAGMA synchronous = OFF")
        conn.execute("PRAGMA temp_store = MEMORY")
        if not incremental_ok:
            conn.executescript(_SCHEMA_SQL)

        # Batch fetch nodes for dirty paths only
        nodes_by_file: dict[str, list[tuple[int, str, str, str, str, int, int, str]]] = defaultdict(
            list
        )
        if dirty_paths:
            dirty_list = sorted(dirty_paths)
            for i in range(0, len(dirty_list), 400):
                chunk = dirty_list[i : i + 400]
                ph = ",".join("?" for _ in chunk)
                rows = snap.conn.execute(
                    f"SELECT node_id, symbol_key, file_path, qualname, short_name, subtype, "
                    f"line_start, line_end, signature FROM nodes "
                    f"WHERE kind = ? AND file_path IN ({ph}) ORDER BY file_path, line_start",
                    [int(NodeKind.SYMBOL), *chunk],
                ).fetchall()
                for r in rows:
                    nodes_by_file[str(r["file_path"])].append(
                        (
                            int(r["node_id"]),
                            str(r["symbol_key"]),
                            str(r["qualname"]),
                            str(r["short_name"]),
                            str(r["subtype"]),
                            int(r["line_start"]),
                            int(r["line_end"]),
                            str(r["signature"] or ""),
                        )
                    )

        file_rows_ins: list[tuple[Any, ...]] = []
        cls_ins: list[tuple[Any, ...]] = []
        imp_ins: list[tuple[Any, ...]] = []
        bind_ins: list[tuple[Any, ...]] = []
        call_ins: list[tuple[Any, ...]] = []
        proto_ins: list[tuple[Any, ...]] = []
        dref_ins: list[tuple[Any, ...]] = []
        sym_meta_ins: list[tuple[Any, ...]] = []
        sym_fts_ins: list[tuple[Any, ...]] = []

        for rel_path in sorted(dirty_paths):
            lang, fsha = cur_files[rel_path]
            cat = classify_source_path(rel_path).value
            file_rows_ins.append((rel_path, lang, fsha, cat))
            if cat == "vendor":
                continue

            try:
                sl = snap.read_source(rel_path)
                text = sl.text or ""
            except Exception:
                text = ""
            file_lines = text.splitlines() if text else []
            f_nodes = nodes_by_file.get(rel_path, [])
            sym_node_by_qual = {qn: nid for nid, _sk, qn, _sn, _sub, _ls, _le, _sig in f_nodes}
            sym_rows_simple = [
                (nid, qn, sn, sub, ls, le)
                for nid, _sk, qn, sn, sub, ls, le, _sig in f_nodes
                if not sn.startswith("<")
            ]

            for nid, sk, qn, sn, sub, ls, le, sig in f_nodes:
                if sn.startswith("<"):
                    continue
                if cat == "generated":
                    body_snip = ""
                else:
                    # Include up to 4 contiguous decorator or doc-comment lines immediately above
                    # the symbol plus up to 28 lines of its body (capped at 560 chars) so route
                    # decorators, behavioral contracts, and SQL queries are searchable without
                    # giant-function bloat bias.
                    doc_start = max(0, ls - 1)
                    scan_c = doc_start - 1
                    while scan_c >= max(0, doc_start - 4):
                        st_ln = file_lines[scan_c].strip()
                        if st_ln.startswith(("@", "//", "#", "/*", "*", '"""', "'''")):
                            doc_start = scan_c
                            scan_c -= 1
                        else:
                            break
                    body_end = min(len(file_lines), max(ls, min(le, ls + 28)))
                    body_lines = file_lines[doc_start:body_end]
                    body_snip = "\n".join(body_lines)[:560]
                role = _infer_symbol_role(
                    file_path=rel_path,
                    qualname=qn,
                    short_name=sn,
                    subtype=sub,
                    signature=sig,
                    body_text=body_snip,
                    source_category=cat,
                )
                split_toks = _split_tokens_text(f"{qn} {sn} {Path(rel_path).stem}")
                sym_meta_ins.append(
                    (nid, sk, rel_path, lang, qn, sn, sub, ls, le, sig[:200], role, cat)
                )
                sym_fts_ins.append(
                    (nid, rel_path, qn, sn, split_toks, sig[:200], body_snip, role, cat)
                )

            if not text or len(text) > 512_000 or cat == "generated":
                continue

            if lang == "python":
                aux = _extract_python_aux(rel_path, text, sym_node_by_qual, sym_rows_simple)
            elif lang in ("typescript", "tsx", "javascript", "jsx"):
                aux = _extract_ts_js_aux(rel_path, text, lang, sym_rows_simple)
            elif lang == "go":
                aux = _extract_go_aux(rel_path, text, sym_rows_simple)
            elif lang == "java":
                aux = _extract_java_aux(rel_path, text, sym_rows_simple)
            elif rel_path.endswith(".proto"):
                aux = _extract_proto_aux(rel_path, text)
            else:
                aux = _FileAuxData([], [], [], [], [])

            cls_ins.extend(aux.classes)
            imp_ins.extend(aux.imports)
            bind_ins.extend(aux.bindings)
            call_ins.extend(aux.callsites)
            proto_ins.extend(aux.protocols)
            dref_ins.extend(aux.data_refs)

        conn.execute("BEGIN IMMEDIATE")
        conn.executemany(
            "INSERT OR REPLACE INTO v3_files(file_path, language, sha256, source_category) "
            "VALUES (?, ?, ?, ?)",
            file_rows_ins,
        )
        conn.executemany(
            "INSERT INTO v3_classes(file_path, node_id, qualname, short_name, language, kind, "
            "bases_json, type_params_json, type_args_json, embedded_json, line_start, line_end) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            cls_ins,
        )
        conn.executemany(
            "INSERT INTO v3_imports("
            "file_path, local_name, target_module, orig_name, resolved_file"
            ") VALUES (?, ?, ?, ?, ?)",
            imp_ins,
        )
        conn.executemany(
            "INSERT INTO v3_bindings(file_path, owner_qualname, var_name, binding_kind, "
            "declared_type, type_args_json, init_expr, is_awaited, is_ambiguous, line) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            bind_ins,
        )
        conn.executemany(
            "INSERT INTO v3_callsites(file_path, caller_qualname, caller_node_id, receiver_expr, "
            "member_name, arg_count, is_chained, is_awaited, line, snippet) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            call_ins,
        )
        conn.executemany(
            "INSERT INTO v3_protocols(file_path, symbol_qualname, protocol, method, endpoint, "
            "role, line_start, line_end) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            proto_ins,
        )
        conn.executemany(
            "INSERT INTO v3_data_refs(file_path, caller_qualname, caller_node_id, ref_expr, "
            "target_name, ref_kind, line) VALUES (?, ?, ?, ?, ?, ?, ?)",
            dref_ins,
        )
        conn.executemany(
            "INSERT OR REPLACE INTO v3_symbols_meta(node_id, symbol_key, file_path, language, "
            "qualname, short_name, subtype, line_start, line_end, signature, symbol_role, "
            "source_category) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            sym_meta_ins,
        )
        conn.executemany(
            "INSERT INTO v3_symbol_fts(node_id, file_path, qualname, short_name, split_tokens, "
            "signature, body_summary, symbol_role, source_category) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            sym_fts_ins,
        )
        conn.executemany(
            "INSERT OR REPLACE INTO v3_meta(key, value) VALUES (?, ?)",
            [
                ("schema_version", str(V3_AUX_SCHEMA_VERSION)),
                ("snapshot_id", snap.snapshot_id),
                ("generation", str(snap.generation)),
                ("workspace_id", snap.cache_dir.name),
            ],
        )
        conn.execute("COMMIT")
    finally:
        conn.close()

    with contextlib.suppress(OSError):
        os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, target)

    # Clean up unreferenced older v3_aux_gen_*.sqlite files beyond latest 2 generations.
    for old_f in snap.cache_dir.glob("v3_aux_gen_*.sqlite"):
        try:
            g_str = old_f.name.removeprefix("v3_aux_gen_").removesuffix(".sqlite")
            if g_str.isdigit() and int(g_str) < snap.generation - 1:
                old_f.unlink()
        except OSError:
            pass

    return target, False, round((time.perf_counter() - t0) * 1000.0, 2)


# ---------------------------------------------------------------------------
# Read-Only Query Interface: C3 MRO, Chained Receiver & Protocol Resolution
# ---------------------------------------------------------------------------


def _c3_merge(seqs: list[list[str]]) -> list[str] | None:
    """Exact Python C3 MRO linearization merge (returns None on inconsistent hierarchy)."""
    res: list[str] = []
    work = [list(s) for s in seqs if s]
    while work:
        cand: str | None = None
        for seq in work:
            head = seq[0]
            if all(head not in other[1:] for other in work):
                cand = head
                break
        if cand is None:
            return None
        res.append(cand)
        next_work: list[list[str]] = []
        for seq in work:
            if seq[0] == cand:
                tail = seq[1:]
                if tail:
                    next_work.append(tail)
            else:
                next_work.append(seq)
        work = next_work
    return res


class V3AuxIndex:
    """Read-only handle over one generation-pinned `v3_aux_gen_<gen>.sqlite` store."""

    def __init__(
        self,
        snap: SnapshotHandle,
        db_path: Path,
        *,
        reused: bool,
        build_ms: float,
    ) -> None:
        self.snap = snap
        self.db_path = db_path
        self.reused = reused
        self.build_ms = build_ms
        self.conn = sqlite3.connect(
            f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0
        )
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA query_only = ON")
        self._mro_cache: dict[str, tuple[list[dict[str, Any]], dict[str, str]]] = {}
        self._dispatch_cache: dict[
            tuple[str, str, str, tuple[str, ...]], tuple[list[SymbolRef], BindingStatus, str]
        ] = {}

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.conn.close()

    def __enter__(self) -> V3AuxIndex:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @classmethod
    def open_for_snapshot(
        cls,
        snap: SnapshotHandle,
        *,
        force_rebuild: bool = False,
    ) -> V3AuxIndex:
        db_path, reused, build_ms = _build_or_update_aux_db(snap, force_rebuild=force_rebuild)
        return cls(snap, db_path, reused=reused, build_ms=build_ms)

    def _row_to_symbol_ref(self, row: sqlite3.Row) -> SymbolRef:
        return SymbolRef(
            workspace_id=self.snap.cache_dir.name,
            snapshot_id=self.snap.snapshot_id,
            language=str(row["language"]),
            node_id=int(row["node_id"]),
            symbol_key=str(row["symbol_key"]),
            qualname=str(row["qualname"]),
            short_name=str(row["short_name"]),
            subtype=str(row["subtype"]),
            file_path=str(row["file_path"]),
            line_start=int(row["line_start"]),
            line_end=int(row["line_end"]),
            signature=str(row["signature"]),
            symbol_role=str(row["symbol_role"]),
        )

    def get_symbol_by_node_id(self, node_id: int) -> SymbolRef | None:
        row = self.conn.execute(
            "SELECT * FROM v3_symbols_meta WHERE node_id = ?", (int(node_id),)
        ).fetchone()
        return self._row_to_symbol_ref(row) if row is not None else None

    def find_symbol_refs(
        self,
        qual_or_short: str,
        *,
        file_path: str | None = None,
        limit: int = 12,
    ) -> list[SymbolRef]:
        sql = "SELECT * FROM v3_symbols_meta WHERE (qualname = ? OR short_name = ?)"
        params: list[Any] = [qual_or_short, qual_or_short]
        if file_path:
            clean_fp = file_path.strip().replace("\\", "/").rstrip("/")
            if clean_fp and clean_fp != ".":
                sql += " AND (file_path = ? OR file_path LIKE ?)"
                params.extend([clean_fp, f"{clean_fp}/%"])
        sql += " ORDER BY (qualname = ?) DESC, line_start ASC LIMIT ?"
        params.extend([qual_or_short, max(1, int(limit))])
        return [self._row_to_symbol_ref(r) for r in self.conn.execute(sql, params).fetchall()]

    def search_symbol_fts(
        self,
        query_terms: list[str],
        *,
        limit: int = 40,
        exclude_categories: tuple[str, ...] = ("vendor",),
    ) -> list[tuple[SymbolRef, float]]:
        """Run independent symbol-level FTS5 BM25 search over split names, sigs, and bodies."""
        clean = [re.sub(r"[^A-Za-z0-9_]", "", t).lower() for t in query_terms]
        clean = [t for t in dict.fromkeys(clean) if len(t) >= 2][:16]
        if not clean:
            return []
        fts_expr = " OR ".join(f'"{t}"' for t in clean)
        sql = (
            "SELECT m.*, "
            "bm25(v3_symbol_fts, 0.0, 2.0, 6.0, 6.0, 5.0, 3.0, 1.5, 0.0, 0.0) AS score "
            "FROM v3_symbol_fts "
            "JOIN v3_symbols_meta m ON m.node_id = v3_symbol_fts.node_id "
            "WHERE v3_symbol_fts MATCH ?"
        )
        params: list[Any] = [fts_expr]
        if exclude_categories:
            ph = ",".join("?" for _ in exclude_categories)
            sql += f" AND m.source_category NOT IN ({ph})"
            params.extend(exclude_categories)
        sql += " ORDER BY score ASC LIMIT ?"
        params.append(max(1, int(limit)))
        try:
            rows = self.conn.execute(sql, params).fetchall()
        except sqlite3.Error:
            return []
        return [(self._row_to_symbol_ref(r), -float(r["score"])) for r in rows]

    def search_symbol_fts_in_files(
        self,
        file_paths: list[str],
        query_terms: list[str],
        *,
        limit: int = 48,
    ) -> list[tuple[SymbolRef, float]]:
        """Run symbol-level FTS5 BM25 restricted to a shortlisted set of high-ranked files."""
        if not file_paths:
            return []
        clean = [re.sub(r"[^A-Za-z0-9_]", "", t).lower() for t in query_terms]
        clean = [t for t in dict.fromkeys(clean) if len(t) >= 2][:16]
        if not clean:
            return []
        fts_expr = " OR ".join(f'"{t}"' for t in clean)
        ph = ",".join("?" for _ in file_paths)
        sql = (
            "SELECT m.*, "
            "bm25(v3_symbol_fts, 0.0, 1.0, 6.0, 6.0, 5.0, 3.0, 2.5, 0.0, 0.0) AS score "
            "FROM v3_symbol_fts "
            "JOIN v3_symbols_meta m ON m.node_id = v3_symbol_fts.node_id "
            f"WHERE v3_symbol_fts MATCH ? AND m.file_path IN ({ph}) "
            "ORDER BY score ASC LIMIT ?"
        )
        params: list[Any] = [fts_expr, *file_paths, max(1, int(limit))]
        try:
            rows = self.conn.execute(sql, params).fetchall()
        except sqlite3.Error:
            return []
        return [(self._row_to_symbol_ref(r), -float(r["score"])) for r in rows]

    def term_document_frequencies(
        self, terms: list[str]
    ) -> tuple[int, dict[str, int]]:
        """Return `(total_prod_symbols, {term: matching_symbol_count})` for soft specificity."""
        total_row = self.conn.execute(
            "SELECT COUNT(*) FROM v3_symbols_meta WHERE source_category = 'production'"
        ).fetchone()
        total = int(total_row[0]) if total_row is not None else 0
        out: dict[str, int] = {}
        for t in dict.fromkeys(re.sub(r"[^A-Za-z0-9_]", "", x).lower() for x in terms):
            if len(t) < 2:
                continue
            try:
                r = self.conn.execute(
                    "SELECT COUNT(*) FROM v3_symbol_fts WHERE v3_symbol_fts MATCH ?",
                    (f'"{t}"',),
                ).fetchone()
                out[t] = int(r[0]) if r is not None else 0
            except sqlite3.Error:
                out[t] = 0
        return total, out

    def symbol_body_summary(self, node_ids: list[int]) -> dict[int, str]:
        """Fetch indexed `body_summary` snippets from `v3_symbol_fts` for given node IDs."""
        if not node_ids:
            return {}
        ph = ",".join("?" for _ in node_ids)
        try:
            rows = self.conn.execute(
                f"SELECT node_id, body_summary FROM v3_symbol_fts WHERE node_id IN ({ph})",
                node_ids,
            ).fetchall()
        except sqlite3.Error:
            return {}
        return {int(r["node_id"]): str(r["body_summary"] or "") for r in rows}

    def _resolve_class_in_scope(
        self, class_name: str, context_file: str | None = None
    ) -> list[dict[str, Any]]:
        """Resolve a class/struct/interface name honoring declaring file imports first."""
        short = class_name.split(".")[-1].strip()
        if not short:
            return []
        # 1. Check same-file or same-directory-prefix declaration first
        if context_file:
            clean_cf = context_file.strip().replace("\\", "/").rstrip("/")
            same = self.conn.execute(
                "SELECT * FROM v3_classes WHERE (file_path = ? OR file_path LIKE ?) "
                "AND (qualname = ? OR short_name = ?)",
                (clean_cf, f"{clean_cf}/%", class_name, short),
            ).fetchall()
            if same:
                return [dict(r) for r in same]
            # 2. Check imports in context_file to locate target module!
            imps = self.conn.execute(
                "SELECT target_module, orig_name FROM v3_imports "
                "WHERE file_path = ? AND local_name = ?",
                (context_file, short),
            ).fetchall()
            if imps:
                matched: list[dict[str, Any]] = []
                for imp in imps:
                    mod_s = _resolve_relative_module_prefix(context_file, str(imp["target_module"]))
                    orig_nm = str(imp["orig_name"]).split(".")[-1]
                    cands = self.conn.execute(
                        "SELECT * FROM v3_classes WHERE short_name = ?",
                        (orig_nm,),
                    ).fetchall()
                    for c in cands:
                        cf = str(c["file_path"])
                        cf_no_ext = cf.rsplit(".", 1)[0]
                        if (
                            not mod_s
                            or cf_no_ext.endswith(mod_s)
                            or mod_s in cf
                            or Path(cf).stem == mod_s.rsplit("/", 1)[-1]
                        ):
                            matched.append(dict(c))
                if matched:
                    return matched
        # 3. Fallback: exact class short_name across index, prioritizing production over migrations.
        rows = self.conn.execute(
            "SELECT c.* FROM v3_classes c "
            "LEFT JOIN v3_files f ON f.file_path = c.file_path "
            "WHERE c.qualname = ? OR c.short_name = ? "
            "ORDER BY CASE COALESCE(f.source_category, 'production') "
            "WHEN 'production' THEN 0 WHEN 'type_declaration' THEN 1 "
            "WHEN 'config_migration' THEN 3 WHEN 'test' THEN 4 ELSE 2 END ASC, "
            "c.file_path ASC LIMIT 8",
            (class_name, short),
        ).fetchall()
        return [dict(r) for r in rows]

    def resolve_class_mro(
        self,
        class_name: str,
        *,
        context_file: str | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """Compute C3 MRO linearization and accumulated generic type-parameter substitutions."""
        ckey = f"{context_file or ''}:{class_name}"
        if ckey in self._mro_cache:
            return self._mro_cache[ckey]

        roots = self._resolve_class_in_scope(class_name, context_file)
        if not roots:
            return [], {}
        root_cls = roots[0]
        by_key: dict[str, dict[str, Any]] = {}
        type_subs: dict[str, str] = {}

        def _cls_id(c: dict[str, Any]) -> str:
            return f"{c['file_path']}::{c['qualname']}"

        def _linearize(c: dict[str, Any], visiting: set[str]) -> list[str]:
            cid = _cls_id(c)
            by_key[cid] = c
            if cid in visiting:
                return [cid]
            visiting.add(cid)
            bases = json.loads(str(c["bases_json"] or "[]"))
            targs_by_base: dict[str, list[str]] = json.loads(str(c["type_args_json"] or "{}"))
            parent_mros: list[list[str]] = []
            parent_ids: list[str] = []
            for bname in bases:
                bcands = self._resolve_class_in_scope(str(bname), str(c["file_path"]))
                if not bcands:
                    continue
                bcls = bcands[0]
                bshort = str(bcls["short_name"])
                b_tparams: list[str] = json.loads(str(bcls["type_params_json"] or "[]"))
                if not b_tparams:
                    # Infer implicit generic parameters from base's own base type-arg usage.
                    b_sub_args: dict[str, list[str]] = json.loads(
                        str(bcls["type_args_json"] or "{}")
                    )
                    inferred_tp: list[str] = []
                    for arg_list in b_sub_args.values():
                        for a_nm in arg_list:
                            if a_nm not in inferred_tp:
                                inferred_tp.append(a_nm)
                    b_tparams = inferred_tp
                passed_args = targs_by_base.get(bshort, [])
                for tp, ta in zip(b_tparams, passed_args, strict=False):
                    type_subs[tp] = type_subs.get(ta, ta)
                bid = _cls_id(bcls)
                parent_ids.append(bid)
                parent_mros.append(_linearize(bcls, set(visiting)))
            if not parent_mros:
                return [cid]
            merged = _c3_merge([*parent_mros, parent_ids])
            if merged is None:
                # Diamond/inconsistent hierarchy fallback: preserve unique BFS order
                seen = {cid}
                out = [cid]
                for pm in parent_mros:
                    for item in pm:
                        if item not in seen:
                            seen.add(item)
                            out.append(item)
                return out
            return [cid, *merged]

        order_ids = _linearize(root_cls, set())
        mro_classes = [by_key[cid] for cid in order_ids if cid in by_key]
        self._mro_cache[ckey] = (mro_classes, dict(type_subs))
        return mro_classes, dict(type_subs)

    def resolve_member_dispatch(
        self,
        receiver_class: str,
        member_name: str,
        *,
        context_file: str | None = None,
        type_args: tuple[str, ...] = (),
    ) -> tuple[list[SymbolRef], BindingStatus, str]:
        """Resolve `receiver_class.member_name` using language-correct MRO / promotion rules."""
        cache_key = (context_file or "", receiver_class, member_name, type_args)
        if cache_key in self._dispatch_cache:
            return self._dispatch_cache[cache_key]

        mro, _subs = self.resolve_class_mro(receiver_class, context_file=context_file)
        if not mro:
            res: tuple[list[SymbolRef], BindingStatus, str] = (
                [],
                "unresolved",
                "receiver_class_not_found",
            )
            self._dispatch_cache[cache_key] = res
            return res

        lang = str(mro[0].get("language") or "")
        # Go selector rule: direct method in same package wins; if multiple embedded structs at
        # the same promotion depth define `member_name`, Go forbids ambiguous promotion!
        if lang == "go":
            def _find_go_method(struct_cls: dict[str, Any], mem: str) -> list[SymbolRef]:
                pkg_dir = Path(str(struct_cls["file_path"])).parent.as_posix()
                s_qual = str(struct_cls["qualname"])
                gm_rows = self.conn.execute(
                    "SELECT file_path, init_expr FROM v3_bindings "
                    "WHERE binding_kind = 'go_method' AND owner_qualname = ? AND var_name = ?",
                    (s_qual, mem),
                ).fetchall()
                hits_g: list[SymbolRef] = []
                for gr in gm_rows:
                    gfp = str(gr["file_path"])
                    if Path(gfp).parent.as_posix() != pkg_dir:
                        continue
                    sym_q = str(gr["init_expr"] or mem)
                    hits_g.extend(self.find_symbol_refs(sym_q, file_path=gfp, limit=1))
                if not hits_g:
                    hits_g = self.find_symbol_refs(
                        f"{s_qual}.{mem}", file_path=str(struct_cls["file_path"]), limit=2
                    )
                return hits_g

            direct = _find_go_method(mro[0], member_name)
            if direct:
                res = (direct[:1], "verified", "go_direct_receiver_method")
                self._dispatch_cache[cache_key] = res
                return res
            embedded_names: list[str] = json.loads(str(mro[0].get("embedded_json") or "[]"))
            promoted: list[SymbolRef] = []
            for emb in embedded_names:
                ecands = self._resolve_class_in_scope(emb, str(mro[0]["file_path"]))
                for ec in ecands[:1]:
                    promoted.extend(_find_go_method(ec, member_name)[:1])
            if len(promoted) == 1:
                res = (promoted, "verified", "go_embedded_promoted_method")
            elif len(promoted) > 1:
                res = (promoted[:4], "ambiguous", "go_ambiguous_promoted_selector")
            else:
                res = ([], "unresolved", "go_member_not_found")
            self._dispatch_cache[cache_key] = res
            return res

        # Java interface check: if receiver is an interface, gather concrete implementing classes!
        if lang == "java" and str(mro[0].get("kind")) == "interface":
            iface_name = str(mro[0]["short_name"])
            impl_rows = self.conn.execute(
                "SELECT * FROM v3_classes WHERE language = 'java' AND kind = 'class' "
                "AND bases_json LIKE ?",
                (f'%"{iface_name}"%',),
            ).fetchall()
            impl_hits: list[SymbolRef] = []
            for ir in impl_rows:
                hits = self.find_symbol_refs(
                    f"{ir['qualname']}.{member_name}", file_path=str(ir["file_path"]), limit=2
                )
                impl_hits.extend(hits[:1])
            if len(impl_hits) == 1:
                res = (impl_hits, "verified", "java_unique_interface_impl")
            elif len(impl_hits) > 1:
                res = (impl_hits[:4], "ambiguous", "java_multiple_interface_impls")
            else:
                res = ([], "unresolved", "java_interface_no_impl")
            self._dispatch_cache[cache_key] = res
            return res

        # Python / TypeScript / Java class C3 MRO dispatch!
        for idx, cls_d in enumerate(mro):
            hits = self.find_symbol_refs(
                f"{cls_d['qualname']}.{member_name}", file_path=str(cls_d["file_path"]), limit=2
            )
            if hits:
                note = (
                    "exact_owner_member"
                    if idx == 0
                    else f"inherited_via_mro:{cls_d['qualname']}"
                )
                res = (hits[:1], "verified", note)
                self._dispatch_cache[cache_key] = res
                return res
        res = ([], "unresolved", "member_not_in_mro")
        self._dispatch_cache[cache_key] = res
        return res

    def _lookup_binding_type(
        self,
        file_path: str,
        owner_qualname: str,
        var_name: str,
        *,
        active_receiver: str,
        type_subs: dict[str, str],
        is_awaited_ctx: bool = False,
        _depth: int = 0,
    ) -> tuple[str, BindingStatus, str]:
        """Resolve variable/field/property type in declaring scope or active receiver MRO."""
        if _depth > 6:
            return "", "unresolved", "binding_depth_limit"
        rows = self.conn.execute(
            "SELECT * FROM v3_bindings WHERE file_path = ? AND owner_qualname = ? AND var_name = ? "
            "AND binding_kind != 'go_method' ORDER BY line ASC",
            (file_path, owner_qualname, var_name),
        ).fetchall()
        # If not found in method scope, search enclosing/active receiver class MRO (fields/props)!
        if not rows and active_receiver:
            mro, mro_subs = self.resolve_class_mro(active_receiver, context_file=file_path)
            type_subs = {**mro_subs, **type_subs}
            for cls_d in mro:
                c_rows = self.conn.execute(
                    "SELECT * FROM v3_bindings WHERE file_path = ? AND owner_qualname = ? "
                    "AND var_name = ? AND binding_kind != 'go_method' ORDER BY line ASC",
                    (str(cls_d["file_path"]), str(cls_d["qualname"]), var_name),
                ).fetchall()
                if c_rows:
                    rows = c_rows
                    break
        if not rows:
            return "", "unresolved", "no_binding_found"

        # Prefer an unambiguous explicitly typed binding (property/param/field) over untyped exprs!
        row = rows[-1]
        if not str(row["declared_type"] or "").strip() and int(row["is_ambiguous"]) == 0:
            for cand_r in reversed(rows):
                if str(cand_r["declared_type"] or "").strip() and int(cand_r["is_ambiguous"]) == 0:
                    row = cand_r
                    break
        if int(row["is_ambiguous"]) != 0:
            return "", "ambiguous", "reassigned_or_union_type"
        decl_t = str(row["declared_type"] or "").strip()
        t_args: list[str] = json.loads(str(row["type_args_json"] or "[]"))
        init_expr = str(row["init_expr"] or "").strip()
        was_awaited = bool(int(row["is_awaited"])) or is_awaited_ctx
        row_file = str(row["file_path"])
        row_owner = str(row["owner_qualname"])

        if decl_t.lower() in _PROMISE_TYPES:
            if was_awaited and t_args:
                inner = type_subs.get(t_args[0], t_args[0])
                return inner, "verified", "awaited_promise_unwrapped"
            return decl_t, "ambiguous", "unawaited_promise_not_unwrapped"

        if decl_t.lower() in _CONTAINER_TYPES:
            return decl_t, "verified", "container_preserved"

        if decl_t.lower() == "type" and t_args:
            return type_subs.get(t_args[0], t_args[0]), "verified", "type_class_binding"

        if decl_t:
            subbed = type_subs.get(decl_t, decl_t)
            return subbed, "verified", f"binding:{row['binding_kind']}"

        if init_expr:
            m_call = re.match(r"^(?:await\s+)?([A-Za-z_][\w.]*)\s*\(", init_expr)
            if m_call:
                callee = m_call.group(1)
                # Extract any trailing `.attr1.attr2` chain after the balanced call parens!
                trailing_attrs: list[str] = []
                open_pos = init_expr.find("(", m_call.start(1))
                if open_pos >= 0:
                    p_depth = 0
                    close_pos = -1
                    for i_ch in range(open_pos, len(init_expr)):
                        ch = init_expr[i_ch]
                        if ch == "(":
                            p_depth += 1
                        elif ch == ")":
                            p_depth -= 1
                            if p_depth == 0:
                                close_pos = i_ch
                                break
                    if close_pos >= 0:
                        tail_s = init_expr[close_pos + 1 :].strip()
                        if tail_s.startswith("."):
                            m_tail = re.match(r"^\.([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)$", tail_s)
                            if m_tail:
                                trailing_attrs = m_tail.group(1).split(".")

                def _follow_trailing(
                    base_type: str, base_st: BindingStatus, base_nt: str
                ) -> tuple[str, BindingStatus, str]:
                    if not trailing_attrs or base_st != "verified" or not base_type:
                        return base_type, base_st, base_nt
                    cur_t = base_type
                    c_hits = self._resolve_class_in_scope(cur_t, row_file)
                    cur_f = str(c_hits[0]["file_path"]) if c_hits else row_file
                    for t_attr in trailing_attrs:
                        nt_v, nst_v, nnt_v = self._lookup_binding_type(
                            cur_f,
                            cur_t,
                            t_attr,
                            active_receiver=cur_t,
                            type_subs=type_subs,
                            _depth=_depth + 1,
                        )
                        if nst_v != "verified" or not nt_v:
                            return "", nst_v, nnt_v
                        cur_t = nt_v
                        c_hits2 = self._resolve_class_in_scope(cur_t, cur_f)
                        if c_hits2:
                            cur_f = str(c_hits2[0]["file_path"])
                    return cur_t, "verified", f"{base_nt}+attr_chain"

                if "." in callee:
                    c_recv, c_mem = callee.rsplit(".", 1)
                    if c_recv in ("self", "this") and active_receiver:
                        targets, st, _nt = self.resolve_member_dispatch(
                            active_receiver, c_mem, context_file=row_file
                        )
                        if targets and st == "verified":
                            ret_row = self.conn.execute(
                                "SELECT declared_type, type_args_json, is_ambiguous "
                                "FROM v3_bindings WHERE file_path = ? AND owner_qualname = ? "
                                "AND var_name = '__return__' LIMIT 1",
                                (targets[0].file_path, targets[0].qualname),
                            ).fetchone()
                            if ret_row is not None and not int(ret_row["is_ambiguous"]):
                                rt = str(ret_row["declared_type"] or "").strip()
                                ra = json.loads(str(ret_row["type_args_json"] or "[]"))
                                if rt.lower() in _PROMISE_TYPES:
                                    if was_awaited and ra:
                                        return _follow_trailing(
                                            type_subs.get(ra[0], ra[0]),
                                            "verified",
                                            "awaited_call_return",
                                        )
                                    return rt, "ambiguous", "unawaited_promise_return"
                                if rt and rt.lower() not in _CONTAINER_TYPES:
                                    return _follow_trailing(
                                        type_subs.get(rt, rt),
                                        "verified",
                                        "method_return_type",
                                    )
                    else:
                        fn_hits = self.find_symbol_refs(c_mem, limit=3)
                        if len(fn_hits) == 1:
                            ret_row = self.conn.execute(
                                "SELECT declared_type, type_args_json, is_ambiguous "
                                "FROM v3_bindings WHERE file_path = ? AND owner_qualname = ? "
                                "AND var_name = '__return__' LIMIT 1",
                                (fn_hits[0].file_path, fn_hits[0].qualname),
                            ).fetchone()
                            if ret_row is not None and not int(ret_row["is_ambiguous"]):
                                rt = str(ret_row["declared_type"] or "").strip()
                                if rt and rt.lower() not in _CONTAINER_TYPES:
                                    return _follow_trailing(rt, "verified", "factory_return_type")
                else:
                    if callee[:1].isupper():
                        return _follow_trailing(callee, "verified", "constructor_call")
                    fn_hits = self.find_symbol_refs(
                        callee, file_path=row_file, limit=2
                    ) or self.find_symbol_refs(callee, limit=2)
                    if len(fn_hits) == 1:
                        ret_row = self.conn.execute(
                            "SELECT declared_type, type_args_json, is_ambiguous "
                            "FROM v3_bindings WHERE file_path = ? AND owner_qualname = ? "
                            "AND var_name = '__return__' LIMIT 1",
                            (fn_hits[0].file_path, fn_hits[0].qualname),
                        ).fetchone()
                        if ret_row is not None and not int(ret_row["is_ambiguous"]):
                            rt = str(ret_row["declared_type"] or "").strip()
                            ra = json.loads(str(ret_row["type_args_json"] or "[]"))
                            if rt.lower() in _PROMISE_TYPES:
                                if was_awaited and ra:
                                    return _follow_trailing(
                                        type_subs.get(ra[0], ra[0]),
                                        "verified",
                                        "awaited_factory_return",
                                    )
                                return rt, "ambiguous", "unawaited_promise_return"
                            if rt and rt.lower() not in _CONTAINER_TYPES:
                                return _follow_trailing(
                                    type_subs.get(rt, rt),
                                    "verified",
                                    "local_factory_return",
                                )
            elif "." in init_expr and not any(ch in init_expr for ch in " ()[]{}"):
                resolved, r_st, _r_nt = self.resolve_receiver_chain(
                    row_file,
                    row_owner,
                    init_expr,
                    active_receiver=active_receiver,
                    _depth=_depth + 1,
                )
                if resolved and r_st == "verified":
                    return resolved, "verified", "property_chain_expr"

        return "", "unresolved", "unknown_initializer_type"

    def resolve_receiver_chain(
        self,
        file_path: str,
        caller_qualname: str,
        receiver_expr: str,
        *,
        active_receiver: str = "",
        is_awaited: bool = False,
        _depth: int = 0,
    ) -> tuple[str, BindingStatus, str]:
        """Walk chained receiver (`self.a.b` / `this.svc` / `entry`) -> concrete receiver type."""
        if _depth > 6:
            return "", "unresolved", "receiver_depth_limit"
        parts = [p.strip() for p in receiver_expr.split(".") if p.strip()]
        if not parts:
            return "", "unresolved", "empty_receiver"

        decl_class = caller_qualname.rsplit(".", 1)[0] if "." in caller_qualname else ""
        eff_recv = active_receiver or decl_class
        _, type_subs = (
            self.resolve_class_mro(eff_recv, context_file=file_path) if eff_recv else ([], {})
        )

        head = parts[0]
        if head in ("self", "this", "cls"):
            cur_type = eff_recv
            cur_file = file_path
            cur_status: BindingStatus = "verified" if cur_type else "unresolved"
            start_idx = 1
        elif head == "super":
            mro, _ = (
                self.resolve_class_mro(eff_recv, context_file=file_path) if eff_recv else ([], {})
            )
            if len(mro) >= 2:
                if len(mro) >= 4:
                    return "", "ambiguous", "diamond_super_resolution_requires_mro_context"
                cur_type = str(mro[1]["qualname"])
                cur_file = str(mro[1]["file_path"])
                cur_status = "verified"
            else:
                return "", "unresolved", "super_base_missing"
            start_idx = 1
        else:
            t0, st0, nt0 = self._lookup_binding_type(
                file_path,
                caller_qualname,
                head,
                active_receiver=eff_recv,
                type_subs=type_subs,
                is_awaited_ctx=is_awaited and len(parts) == 1,
                _depth=_depth + 1,
            )
            if st0 == "ambiguous":
                return "", "ambiguous", nt0
            if t0:
                cur_type = t0
                cur_file = file_path
                cur_status = st0
                start_idx = 1
            else:
                imp_row = self.conn.execute(
                    "SELECT target_module, orig_name FROM v3_imports "
                    "WHERE file_path = ? AND local_name = ? LIMIT 1",
                    (file_path, head),
                ).fetchone()
                if imp_row is not None:
                    return f"module:{imp_row['target_module']}", "verified", "imported_module_alias"
                return "", "unresolved", "head_symbol_unresolved"

        for step_idx in range(start_idx, len(parts)):
            attr = parts[step_idx]
            if not cur_type:
                return "", "unresolved", f"lost_type_before:{attr}"
            if cur_type.lower() in _CONTAINER_TYPES:
                return "", "ambiguous", f"container_type_cannot_dispatch:{cur_type}.{attr}"
            next_t, next_st, next_nt = self._lookup_binding_type(
                cur_file,
                cur_type,
                attr,
                active_receiver=cur_type,
                type_subs=type_subs,
                is_awaited_ctx=is_awaited and (step_idx == len(parts) - 1),
                _depth=_depth + 1,
            )
            if next_st != "verified" or not next_t:
                return "", next_st, next_nt
            cur_type = next_t
            c_hits = self._resolve_class_in_scope(cur_type, cur_file)
            if c_hits:
                cur_file = str(c_hits[0]["file_path"])
        return cur_type, cur_status, "chained_receiver_resolved"

    def resolve_callsites_from(
        self,
        caller: SymbolRef,
        *,
        active_receiver: str = "",
        limit: int = 64,
    ) -> list[Binding]:
        """Resolve outgoing callsites from `caller` with concrete receiver preservation."""
        rows = self.conn.execute(
            "SELECT * FROM v3_callsites WHERE file_path = ? AND caller_qualname = ? "
            "ORDER BY line ASC LIMIT ?",
            (caller.file_path, caller.qualname, max(1, int(limit))),
        ).fetchall()
        out: list[Binding] = []
        for r in rows:
            recv_expr = str(r["receiver_expr"] or "")
            mem = str(r["member_name"] or "")
            ln = int(r["line"])
            is_aw = bool(int(r["is_awaited"]))
            if not mem:
                continue

            if not recv_expr:
                # Direct function call in same file or imported symbol
                same = self.find_symbol_refs(mem, file_path=caller.file_path, limit=2)
                if same:
                    out.append(
                        Binding(
                            callsite_file=caller.file_path,
                            callsite_line=ln,
                            caller_qualname=caller.qualname,
                            receiver_expr="",
                            member_name=mem,
                            target_options=(same[0],),
                            relation="calls",
                            evidence_spans=((caller.file_path, ln, ln),),
                            status="verified",
                            note="same_file_call",
                        )
                    )
                    continue
                imp = self.conn.execute(
                    "SELECT target_module, orig_name FROM v3_imports "
                    "WHERE file_path = ? AND local_name = ? LIMIT 1",
                    (caller.file_path, mem),
                ).fetchone()
                if imp is not None:
                    mod_s = _resolve_relative_module_prefix(
                        caller.file_path, str(imp["target_module"])
                    )
                    orig_nm = str(imp["orig_name"]).split(".")[-1]
                    cands = [
                        c
                        for c in self.find_symbol_refs(orig_nm, limit=6)
                        if not mod_s or mod_s in c.file_path or Path(c.file_path).stem in mod_s
                    ]
                    if cands:
                        st: BindingStatus = "verified" if len(cands) == 1 else "ambiguous"
                        out.append(
                            Binding(
                                callsite_file=caller.file_path,
                                callsite_line=ln,
                                caller_qualname=caller.qualname,
                                receiver_expr="",
                                member_name=mem,
                                target_options=tuple(cands[:3]),
                                relation="calls",
                                evidence_spans=((caller.file_path, ln, ln),),
                                status=st,
                                note="imported_call",
                            )
                        )
                continue

            recv_type, recv_st, recv_nt = self.resolve_receiver_chain(
                caller.file_path,
                caller.qualname,
                recv_expr,
                active_receiver=active_receiver,
                is_awaited=is_aw,
            )
            if recv_st == "verified" and recv_type.startswith("module:"):
                mod_path = _resolve_relative_module_prefix(
                    caller.file_path, recv_type.removeprefix("module:")
                )
                mod_tail = mod_path.rsplit("/", 1)[-1]
                cands = [
                    c
                    for c in self.find_symbol_refs(mem, limit=8)
                    if mod_path in c.file_path or f"/{mod_tail}/" in f"/{c.file_path}"
                ]
                if cands:
                    st_m: BindingStatus = "verified" if len(cands) == 1 else "ambiguous"
                    out.append(
                        Binding(
                            callsite_file=caller.file_path,
                            callsite_line=ln,
                            caller_qualname=caller.qualname,
                            receiver_expr=recv_expr,
                            member_name=mem,
                            target_options=tuple(cands[:3]),
                            relation="calls",
                            evidence_spans=((caller.file_path, ln, ln),),
                            status=st_m,
                            note="module_qualified_call",
                        )
                    )
                continue

            if recv_st == "verified" and recv_type:
                targets, disp_st, disp_nt = self.resolve_member_dispatch(
                    recv_type, mem, context_file=caller.file_path
                )
                if targets:
                    is_override = (
                        recv_expr in ("self", "this")
                        and bool(active_receiver)
                        and targets[0].qualname.startswith(f"{active_receiver}.")
                    )
                    rel = (
                        "override_dispatch"
                        if is_override
                        else ("inherited_dispatch" if "inherited" in disp_nt else "calls")
                    )
                    out.append(
                        Binding(
                            callsite_file=caller.file_path,
                            callsite_line=ln,
                            caller_qualname=caller.qualname,
                            receiver_expr=recv_expr,
                            member_name=mem,
                            target_options=tuple(targets),
                            relation=rel,
                            evidence_spans=((caller.file_path, ln, ln),),
                            status=disp_st,
                            resolved_receiver_type=recv_type,
                            note=disp_nt,
                        )
                    )
            elif recv_st == "ambiguous":
                out.append(
                    Binding(
                        callsite_file=caller.file_path,
                        callsite_line=ln,
                        caller_qualname=caller.qualname,
                        receiver_expr=recv_expr,
                        member_name=mem,
                        target_options=(),
                        relation="calls",
                        evidence_spans=((caller.file_path, ln, ln),),
                        status="ambiguous",
                        note=recv_nt,
                    )
                )
        return out

    def resolve_data_refs_from(
        self,
        caller: SymbolRef,
        *,
        limit: int = 12,
    ) -> list[Binding]:
        """Resolve structural constant / query-table field references from `caller`."""
        rows = self.conn.execute(
            "SELECT * FROM v3_data_refs WHERE file_path = ? AND caller_qualname = ? "
            "ORDER BY line ASC LIMIT ?",
            (caller.file_path, caller.qualname, max(1, int(limit) * 3)),
        ).fetchall()
        if not rows:
            return []
        caller_dir = Path(caller.file_path).parent.as_posix()
        dir_like = f"{caller_dir}/%" if caller_dir and caller_dir != "." else "%"
        out: list[Binding] = []
        seen_targets: set[tuple[str, int]] = set()
        for r in rows:
            if len(out) >= limit:
                break
            ref_expr = str(r["ref_expr"] or "")
            tgt_name = str(r["target_name"] or "")
            ref_kind = str(r["ref_kind"] or "")
            ln = int(r["line"])
            if not tgt_name:
                continue

            targets: list[SymbolRef] = []
            note = "constant_ref"
            # 1) Direct SQL/query contract constant in same file or package directory
            #    (never match struct fields or arbitrary enum declarations!).
            direct_rows = self.conn.execute(
                "SELECT * FROM v3_symbols_meta WHERE short_name = ? "
                "AND (file_path = ? OR file_path LIKE ?) "
                "AND symbol_role = 'query_contract' "
                "AND source_category = 'production' LIMIT 4",
                (tgt_name, caller.file_path, dir_like),
            ).fetchall()
            for dr in direct_rows:
                ref_s = self._row_to_symbol_ref(dr)
                if ref_s.node_id != caller.node_id:
                    targets.append(ref_s)

            # 2) Indirect struct/object field-to-constant initializer in same package directory
            #    (e.g. `c.queries.selectFoo` -> `selectFoo: sqliteSelectFooQuery`).
            if not targets and ref_kind == "field_read":
                fv_rows = self.conn.execute(
                    "SELECT DISTINCT file_path, init_expr FROM v3_bindings "
                    "WHERE binding_kind = 'field_value_ref' AND var_name = ? "
                    "AND (file_path = ? OR file_path LIKE ?) LIMIT 6",
                    (tgt_name, caller.file_path, dir_like),
                ).fetchall()
                for fvr in fv_rows:
                    val_ident = str(fvr["init_expr"] or "").strip()
                    fv_file = str(fvr["file_path"] or "")
                    if not val_ident:
                        continue
                    c_rows = self.conn.execute(
                        "SELECT * FROM v3_symbols_meta WHERE short_name = ? "
                        "AND (file_path = ? OR file_path LIKE ?) "
                        "AND symbol_role = 'query_contract' "
                        "AND source_category = 'production' LIMIT 2",
                        (val_ident, fv_file, dir_like),
                    ).fetchall()
                    for cr in c_rows:
                        ref_s = self._row_to_symbol_ref(cr)
                        if ref_s.node_id != caller.node_id and all(
                            t.node_id != ref_s.node_id for t in targets
                        ):
                            targets.append(ref_s)
                if targets:
                    note = "struct_field_query_ref"

            if not targets:
                continue
            # Prefer `query_contract` SQL definitions first when multiple backends define the field
            targets.sort(
                key=lambda s: (
                    0 if s.symbol_role == "query_contract" else 1,
                    s.file_path,
                    s.line_start,
                )
            )
            key_t = (tgt_name, targets[0].node_id)
            if key_t in seen_targets:
                continue
            seen_targets.add(key_t)
            out.append(
                Binding(
                    callsite_file=caller.file_path,
                    callsite_line=ln,
                    caller_qualname=caller.qualname,
                    receiver_expr=ref_expr,
                    member_name=tgt_name,
                    target_options=tuple(targets[:3]),
                    relation="data_ref",
                    evidence_spans=((caller.file_path, ln, ln),),
                    status="verified" if len(targets) == 1 else "inferred",
                    note=note,
                )
            )
        return out

    def find_callers_of(
        self,
        target: SymbolRef,
        *,
        limit: int = 16,
        include_tests: bool = False,
    ) -> list[Binding]:
        """Reverse lookup of callsites invoking `target.short_name`, prioritizing production."""
        rows = self.conn.execute(
            "SELECT * FROM v3_callsites WHERE member_name = ? "
            "ORDER BY CASE WHEN file_path LIKE '%_test.%' OR file_path LIKE '%test_%' "
            "OR file_path LIKE 'tests/%' OR file_path LIKE '%/__tests__/%' "
            "OR file_path LIKE '%.test.%' OR file_path LIKE '%.spec.%' THEN 1 ELSE 0 END, "
            "file_path, line LIMIT 160",
            (target.short_name,),
        ).fetchall()
        out: list[Binding] = []
        target_owner = target.qualname.rsplit(".", 1)[0] if "." in target.qualname else ""
        for r in rows:
            if len(out) >= limit:
                break
            c_file = str(r["file_path"])
            c_qual = str(r["caller_qualname"])
            if c_file == target.file_path and c_qual == target.qualname:
                continue
            c_cat = classify_source_path(c_file)
            if c_cat in (
                SourceCategory.VENDOR,
                SourceCategory.GENERATED,
                SourceCategory.EXAMPLE_TUTORIAL,
            ):
                continue
            if c_cat == SourceCategory.TEST and not include_tests:
                continue
            caller_refs = self.find_symbol_refs(c_qual, file_path=c_file, limit=1)
            if not caller_refs:
                continue
            caller_ref = caller_refs[0]
            # Verify receiver compatibility so unrelated same-named methods are not falsely linked!
            recv_expr = str(r["receiver_expr"] or "")
            if recv_expr:
                rt, rst, _ = self.resolve_receiver_chain(c_file, c_qual, recv_expr)
                if rst != "verified" or not rt:
                    # Never fabricate a reverse callsite link when the receiver is unverified!
                    continue
                if rt.startswith("module:"):
                    mod_p = _resolve_relative_module_prefix(
                        c_file, rt.removeprefix("module:")
                    )
                    mod_tail = mod_p.rsplit("/", 1)[-1]
                    if (
                        mod_p not in target.file_path
                        and f"/{mod_tail}/" not in f"/{target.file_path}"
                    ):
                        continue
                elif target_owner:
                    mro, _ = self.resolve_class_mro(rt, context_file=c_file)
                    mro_names = {str(c["short_name"]) for c in mro} | {
                        str(c["qualname"]) for c in mro
                    }
                    if (
                        target_owner not in mro_names
                        and target_owner.split(".")[-1] not in mro_names
                    ):
                        continue
            elif target.short_name.startswith("__"):
                continue
            else:
                # Bare unqualified call in `c_file` can only reach `target` if same file,
                # same Go package directory, or explicitly imported in `c_file`!
                same_file = c_file == target.file_path
                same_go_pkg = (
                    c_file.endswith(".go")
                    and target.file_path.endswith(".go")
                    and Path(c_file).parent == Path(target.file_path).parent
                )
                if not same_file and not same_go_pkg:
                    imp_hit = self.conn.execute(
                        "SELECT target_module, orig_name FROM v3_imports "
                        "WHERE file_path = ? AND local_name = ? LIMIT 1",
                        (c_file, target.short_name),
                    ).fetchone()
                    if imp_hit is None:
                        continue
                    mod_p = _resolve_relative_module_prefix(
                        c_file, str(imp_hit["target_module"] or "")
                    )
                    if (
                        mod_p
                        and mod_p not in target.file_path
                        and Path(target.file_path).stem not in mod_p
                    ):
                        continue
            out.append(
                Binding(
                    callsite_file=c_file,
                    callsite_line=int(r["line"]),
                    caller_qualname=c_qual,
                    receiver_expr=recv_expr,
                    member_name=target.short_name,
                    target_options=(caller_ref,),
                    relation="calls",
                    evidence_spans=((c_file, int(r["line"]), int(r["line"])),),
                    status="verified" if recv_expr else "inferred",
                    note="reverse_callsite",
                )
            )
        return out

    def find_protocol_bridges(
        self,
        sym: SymbolRef,
        *,
        direction: str = "both",
    ) -> list[Binding]:
        """Connect HTTP / ConnectRPC / gRPC client calls and handlers directionally."""
        rows = self.conn.execute(
            "SELECT * FROM v3_protocols WHERE file_path = ? AND symbol_qualname = ?",
            (sym.file_path, sym.qualname),
        ).fetchall()
        if not rows:
            return []
        bridges: list[Binding] = []
        for r in rows:
            endpoint = str(r["endpoint"])
            role = str(r["role"])
            proto = str(r["protocol"])
            # Enforce directionality: forward = client_call -> handler; backward = handler -> client
            if direction == "forward" and role != "client_call":
                continue
            if direction == "backward" and role != "handler":
                continue
            want_role = "handler" if role == "client_call" else "client_call"
            peers = self.conn.execute(
                "SELECT * FROM v3_protocols "
                "WHERE protocol = ? AND endpoint = ? AND role = ? LIMIT 12",
                (proto, endpoint, want_role),
            ).fetchall()
            targets: list[SymbolRef] = []
            for pr in peers:
                pf = str(pr["file_path"])
                if proto in ("stream", "query_param") and (
                    classify_source_path(pf) != SourceCategory.PRODUCTION
                ):
                    continue
                hits = self.find_symbol_refs(str(pr["symbol_qualname"]), file_path=pf, limit=1)
                for h in hits:
                    if all(t.node_id != h.node_id for t in targets):
                        targets.append(h)
            if proto in ("stream", "query_param") and len(targets) > 4:
                # Skip overly generic query params / streams shared by many unrelated handlers
                continue
            if targets:
                st_br: BindingStatus = (
                    "inferred"
                    if proto in ("stream", "query_param")
                    else ("verified" if len(targets) == 1 else "ambiguous")
                )
                bridges.append(
                    Binding(
                        callsite_file=sym.file_path,
                        callsite_line=int(r["line_start"]),
                        caller_qualname=sym.qualname,
                        receiver_expr=f"{proto}:{endpoint}",
                        member_name=endpoint,
                        target_options=tuple(targets[:3]),
                        relation="protocol_bridge",
                        evidence_spans=(
                            (sym.file_path, int(r["line_start"]), int(r["line_end"])),
                        ),
                        status=st_br,
                        note=f"{proto}_{role}_to_{want_role}",
                    )
                )
        return bridges


__all__ = [
    "V3_AUX_SCHEMA_VERSION",
    "V3AuxIndex",
    "aux_db_path",
]
