from __future__ import annotations

import hashlib
import math
import re
import threading
import time
from bisect import bisect_left, bisect_right
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from ontograph.context_packing.excerpts import (
    clip_lines_preserving_boundaries,
    compress_long_span,
    fold_oversized_function,
)
from ontograph.graph.ontology import NodeKind
from ontograph.retrieval.lexical import (
    expand_query_morph_variants,
    is_doc_path,
    is_test_path,
    is_vendor_or_example_path,
    tokenize_query_terms,
)

_POSITIONS: OrderedDict[bytes, tuple[float, tuple[tuple[int, int], ...]]] = OrderedDict()
_POSITION_LOCK = threading.Lock()
_HASH_COMMENT_SUFFIXES: tuple[str, ...] = (
    ".py",
    ".pyi",
    ".sh",
    ".bash",
    ".zsh",
    ".rb",
    ".yaml",
    ".yml",
    ".toml",
)
_DOC_SECTION_SUFFIXES: tuple[str, ...] = (".md", ".markdown", ".rst", ".txt")

_CONTAINER_SUBTYPES: frozenset[str] = frozenset(
    {"class", "interface", "struct", "enum", "trait", "type", "type_alias", "module", "namespace"}
)
_STRUCTURAL_CONTAINER_SUBTYPES: frozenset[str] = frozenset(
    {"class", "module", "namespace", "interface"}
)
_PASSIVE_TYPE_SUBTYPES: frozenset[str] = frozenset(
    {"interface", "type", "type_alias", "enum", "struct", "typedef", "protocol", "record"}
)
_DEFINITION_QUERY_CONCEPTS: frozenset[str] = frozenset(
    {"interface", "typedef", "struct", "enum", "schema", "protocol"}
)
_GENERATED_HEADER_RE = re.compile(
    r"(?:@generated\b|auto-?generated\b|do\s+not\s+edit\b|generated\s+by\b|this\s+file\s+is\s+generated\b)",
    re.IGNORECASE,
)
_TRIVIAL_BODY_TOKENS: frozenset[str] = frozenset({"pass", "...", "return", "super()"})
_CONTROL_FLOW_RE = re.compile(
    r"\b(?:if|elif|else|for|while|try|except|catch|finally|raise|throw"
    r"|return|await|yield|switch|match|assert|defer|panic|with|using)\b"
)
_MUTATION_RE = re.compile(r"(?<![=!<>+\-*/|&^])=(?!=)|(?:\+=|-=|\*=|/=|\|=|&=|\+\+|--)")
_ERROR_BEHAVIOR_RE = re.compile(r"\b(?:raise|throw|except|catch|finally|panic|assert|if|elif)\b")
_BRANCH_HEADER_PY_RE = re.compile(
    r"^(?:if|elif|else|try|except|finally|for|async\s+for|while|with|async\s+with|match|case)\b"
)
_BRANCH_HEADER_BRACE_RE = re.compile(
    r"\b(?:if|else\s+if|else|try|catch|finally|switch|case|for|while)\b"
)
_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_ERROR_NAME_RE = re.compile(r"^[A-Z][A-Za-z0-9_]*(?:Error|Exception|Fault|Panic)$")
_GENERIC_SYMPTOM_CONCEPTS: frozenset[str] = frozenset(
    {
        "error",
        "err",
        "exception",
        "fail",
        "failure",
        "throw",
        "raise",
        "crash",
        "panic",
        "bug",
        "issue",
        "broken",
        "wrong",
        "invalid",
        "unexpected",
        "silent",
        "intermittent",
        "return",
        "call",
        "data",
        "value",
        "result",
        "input",
        "output",
        "500",
        "400",
        "404",
        "403",
        "401",
    }
)


_READ_PARSE_VERBS: frozenset[str] = frozenset(
    {
        "parse",
        "parser",
        "parsing",
        "decode",
        "decoder",
        "decoding",
        "deserialize",
        "deserializer",
        "unmarshal",
        "read",
        "reader",
        "load",
        "loader",
        "extract",
        "scan",
        "tokenize",
        "lex",
        "unpack",
    }
)
_WRITE_FORMAT_VERBS: frozenset[str] = frozenset(
    {
        "make",
        "format",
        "formatter",
        "formatting",
        "encode",
        "encoder",
        "encoding",
        "serialize",
        "serializer",
        "serializing",
        "marshal",
        "stringify",
        "write",
        "writer",
        "dump",
        "pack",
        "emit",
        "render",
        "generate",
    }
)
_LINE_TOK_RE = re.compile(r"[0-9A-Za-z_]+", re.UNICODE)
_LINE_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def _fast_doc_tokens(text: str) -> set[str]:
    """Fast line/identifier tokenizer matching camelCase & snake_case without log-noise passes."""
    toks: set[str] = set()
    for raw in _LINE_TOK_RE.findall(text):
        low = raw.lower()
        toks.add(low)
        if "_" in raw:
            for part in raw.split("_"):
                if part:
                    toks.add(part.lower())
        if low != raw:
            for sub in _LINE_CAMEL_RE.sub(" ", raw.replace("_", " ")).split():
                if sub:
                    toks.add(sub.lower())
    return toks


def _strip_inline_comment(line: str, *, hash_comments: bool) -> str:
    if hash_comments:
        if "#" not in line:
            return line
    elif "//" not in line:
        return line
    quote = ""
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if hash_comments and ch == "#":
            return line[:i]
        if (
            not hash_comments
            and ch == "/"
            and i + 1 < n
            and line[i + 1] == "/"
            and (i == 0 or line[i - 1] != ":")
        ):
            return line[:i]
        i += 1
    return line


def _extract_inline_header_body(header_line: str, *, hash_comments: bool) -> str:
    cleaned = _strip_inline_comment(header_line, hash_comments=hash_comments).strip()
    if not cleaned:
        return ""
    if hash_comments:
        depth = 0
        quote = ""
        i = 0
        n = len(cleaned)
        colon_idx = -1
        while i < n:
            ch = cleaned[i]
            if quote:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == quote:
                    quote = ""
                i += 1
                continue
            if ch in ("'", '"'):
                quote = ch
            elif ch in "([{":
                depth += 1
            elif ch in ")]}" and depth > 0:
                depth -= 1
            elif ch == ":" and depth == 0:
                colon_idx = i
                break
            i += 1
        if colon_idx >= 0:
            return cleaned[colon_idx + 1 :].strip()
        return ""

    quote = ""
    i = 0
    n = len(cleaned)
    arrow_idx = -1
    brace_idx = -1
    while i < n:
        ch = cleaned[i]
        if quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if ch == "=" and i + 1 < n and cleaned[i + 1] == ">" and arrow_idx < 0:
            arrow_idx = i
            i += 2
            continue
        if ch == "{" and brace_idx < 0:
            brace_idx = i
            break
        i += 1
    if brace_idx >= 0:
        inner = cleaned[brace_idx + 1 :].strip()
        if inner.endswith(";"):
            inner = inner[:-1].strip()
        if inner.endswith("}"):
            inner = inner[:-1].strip()
        return inner
    if arrow_idx >= 0:
        return cleaned[arrow_idx + 2 :].strip().rstrip(";").strip()
    return ""


def _expand_enclosing_block(
    lines: list[str],
    focus: int,
    *,
    hash_comments: bool,
    max_lines: int = 80,
) -> tuple[int, int]:
    total = len(lines)
    if focus < 1 or focus > total:
        return max(1, focus - 5), min(total, focus + 9)
    if hash_comments:
        def _indent(s: str) -> int:
            return len(s) - len(s.lstrip(" \t"))

        f_idx = focus - 1
        base_ind = _indent(lines[f_idx]) if lines[f_idx].strip() else 0
        start = f_idx
        while start > 0 and f_idx - start < max_lines // 2:
            prev = lines[start - 1]
            st = prev.strip()
            if not st:
                start -= 1
                continue
            if _indent(prev) < base_ind and st.startswith(("def ", "async def ", "class ")):
                start -= 1
                base_ind = _indent(prev)
                break
            if _indent(prev) < base_ind:
                base_ind = _indent(prev)
            start -= 1
        end = f_idx
        header_ind = _indent(lines[start]) if lines[start].strip() else 0
        while end + 1 < total and end - start + 1 < max_lines:
            nxt = lines[end + 1]
            if nxt.strip() and _indent(nxt) <= header_ind and not nxt.lstrip().startswith("#"):
                break
            end += 1
        while end > f_idx and not lines[end].strip():
            end -= 1
        return start + 1, end + 1
    start = focus - 1
    depth = 0
    while start > 0 and focus - 1 - start < max_lines // 2:
        cleaned = _strip_inline_comment(lines[start], hash_comments=False)
        depth += cleaned.count("}") - cleaned.count("{")
        if depth < 0 and "{" in cleaned:
            break
        start -= 1
    end = focus - 1
    depth = 0
    for idx in range(start, min(total, start + max_lines)):
        cleaned = _strip_inline_comment(lines[idx], hash_comments=False)
        depth += cleaned.count("{") - cleaned.count("}")
        end = idx
        if idx >= focus - 1 and depth <= 0 and "}" in cleaned:
            break
    if end - start + 1 <= 2:
        return max(1, focus - 5), min(total, focus + 9)
    return start + 1, end + 1


def _find_enclosing_branch(
    lines: list[str],
    sym_start: int,
    sym_end: int,
    focus: int,
    *,
    hash_comments: bool,
) -> tuple[int, int]:
    if not (sym_start <= focus <= sym_end):
        return sym_start, sym_end
    if hash_comments:
        def _indent(s: str) -> int:
            return len(s) - len(s.lstrip(" \t"))

        f_idx = focus - 1
        min_idx = sym_start - 1
        max_idx = sym_end - 1
        f_ind = _indent(lines[f_idx]) if lines[f_idx].strip() else 0
        b_start = f_idx
        cur_ind = f_ind
        if _BRANCH_HEADER_PY_RE.match(lines[f_idx].strip()):
            b_start = f_idx
        else:
            idx = f_idx - 1
            while idx > min_idx:
                raw = lines[idx]
                st = raw.strip()
                if not st or st.startswith("#"):
                    idx -= 1
                    continue
                ind = _indent(raw)
                if ind < cur_ind:
                    cur_ind = ind
                    if _BRANCH_HEADER_PY_RE.match(st):
                        b_start = idx
                        if ind <= _indent(lines[min_idx]) + 4:
                            break
                idx -= 1
        hdr_ind = _indent(lines[b_start]) if lines[b_start].strip() else 0
        b_end = f_idx
        idx = b_start + 1
        while idx <= max_idx:
            raw = lines[idx]
            st = raw.strip()
            if st and not st.startswith("#") and _indent(raw) <= hdr_ind:
                break
            b_end = idx
            idx += 1
        while b_end > f_idx and not lines[b_end].strip():
            b_end -= 1
        return b_start + 1, max(f_idx + 1, b_end + 1)

    f_idx = focus - 1
    min_idx = sym_start - 1
    max_idx = sym_end - 1
    b_start = f_idx
    depth = 0
    idx = f_idx
    while idx > min_idx:
        cl = _strip_inline_comment(lines[idx], hash_comments=False)
        if idx < f_idx:
            depth += cl.count("}") - cl.count("{")
        if depth < 0 and "{" in cl and _BRANCH_HEADER_BRACE_RE.search(cl):
            b_start = idx
            break
        idx -= 1
    b_end = f_idx
    depth = 0
    for j in range(b_start, max_idx + 1):
        cl = _strip_inline_comment(lines[j], hash_comments=False)
        depth += cl.count("{") - cl.count("}")
        b_end = j
        if j >= f_idx and depth <= 0 and "}" in cl:
            break
    return b_start + 1, max(f_idx + 1, b_end + 1)


def _strip_docstrings_and_comments(body_lines: list[str], *, hash_comments: bool) -> list[str]:
    out: list[str] = []
    in_doc: str = ""
    in_block = False
    for raw in body_lines:
        s = raw.strip()
        if not s:
            continue
        if in_doc:
            if s.endswith(in_doc) or in_doc in s:
                in_doc = ""
            continue
        if in_block:
            if "*/" in s:
                in_block = False
            continue
        if hash_comments:
            if s.startswith("#"):
                continue
            for q in ('"""', "'''"):
                if s.startswith(q):
                    if s.count(q) == 1:
                        in_doc = q
                    s = ""
                    break
            if not s:
                continue
            cleaned = _strip_inline_comment(s, hash_comments=True).strip()
        else:
            if s.startswith("//"):
                continue
            if s.startswith("/*"):
                if "*/" not in s[2:]:
                    in_block = True
                continue
            cleaned = _strip_inline_comment(s, hash_comments=False).strip()
        cleaned = cleaned.strip("{}();").strip()
        if cleaned:
            out.append(cleaned)
    return out


def _find_signature_end(
    lines: list[str],
    start: int,
    end: int,
    *,
    hash_comments: bool,
) -> tuple[int, int, bool]:
    """Return (hdr_0idx, sig_end_0idx, has_inline_body) for a declaration span."""
    lo = max(0, start - 1)
    hi = min(len(lines), end)
    hdr = lo
    while hdr < hi:
        st = lines[hdr].strip()
        if (
            not st
            or (hash_comments and (st.startswith("@") or st.startswith("#")))
            or (
                not hash_comments
                and (
                    st.startswith(("@", "#[", "//", "/*"))
                    or (st.startswith("[") and st.endswith("]"))
                )
            )
        ):
            hdr += 1
            continue
        break
    if hdr >= hi:
        return lo, lo, False

    depth = 0
    in_doc = ""
    sig_end = hdr
    has_inline = False
    for idx in range(hdr, hi):
        raw = lines[idx]
        sig_end = idx
        if in_doc:
            if in_doc in raw:
                in_doc = ""
            continue
        cleaned = _strip_inline_comment(raw, hash_comments=hash_comments)
        quote = ""
        i = 0
        n = len(cleaned)
        terminated = False
        while i < n:
            ch = cleaned[i]
            if quote:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == quote:
                    quote = ""
                i += 1
                continue
            if hash_comments and cleaned[i : i + 3] in ('"""', "'''"):
                delim = cleaned[i : i + 3]
                close_pos = cleaned.find(delim, i + 3)
                if close_pos >= 0:
                    i = close_pos + 3
                    continue
                in_doc = delim
                break
            if ch in ("'", '"', "`"):
                quote = ch
            elif ch in "([":
                depth += 1
            elif ch in ")]" and depth > 0:
                depth -= 1
            elif hash_comments and ch == ":" and depth == 0:
                tail = cleaned[i + 1 :].strip()
                has_inline = bool(tail)
                terminated = True
                break
            elif not hash_comments and ch == "{" and (
                depth == 0 or cleaned[:i].rstrip().endswith("=>")
            ):
                tail = cleaned[i + 1 :].strip().rstrip("};").strip()
                has_inline = bool(tail)
                terminated = True
                break
            elif (
                not hash_comments
                and ch == "="
                and i + 1 < n
                and cleaned[i + 1] == ">"
                and depth == 0
            ):
                tail = cleaned[i + 2 :].strip().rstrip(";").strip()
                has_inline = bool(tail and not tail.startswith("{"))
                terminated = True
                break
            i += 1
        if terminated:
            break
    return hdr, sig_end, has_inline


def _classify_span_lines(
    lines: list[str],
    start: int,
    end: int,
    *,
    hash_comments: bool,
) -> tuple[set[int], set[int], set[int]]:
    """Classify 1-based lines in [start, end] into (exec_lines, sig_lines, doc_comment_lines)."""
    exec_lines: set[int] = set()
    sig_lines: set[int] = set()
    doc_lines: set[int] = set()
    if not lines or start < 1 or end < start:
        return exec_lines, sig_lines, doc_lines
    lo = max(0, start - 1)
    hi = min(len(lines), end)
    _hdr, sig_end, has_inline = _find_signature_end(lines, start, end, hash_comments=hash_comments)
    for idx in range(lo, min(hi, sig_end + 1)):
        if has_inline and idx == sig_end:
            exec_lines.add(idx + 1)
        else:
            sig_lines.add(idx + 1)

    in_doc = ""
    in_block = False
    for idx in range(sig_end + 1, hi):
        ln_no = idx + 1
        s = lines[idx].strip()
        if in_doc:
            doc_lines.add(ln_no)
            if in_doc in s:
                in_doc = ""
            continue
        if in_block:
            doc_lines.add(ln_no)
            if "*/" in s:
                in_block = False
            continue
        if not s:
            continue
        if hash_comments:
            if s.startswith("#"):
                doc_lines.add(ln_no)
                continue
            doc_body = (
                s[1:]
                if len(s) >= 4 and s[0] in ("r", "u", "f", "b", "R", "U", "F", "B")
                else s
            )
            matched_q = ""
            for q in ('"""', "'''"):
                if doc_body.startswith(q):
                    matched_q = q
                    break
            if matched_q:
                doc_lines.add(ln_no)
                rest = doc_body[3:]
                if matched_q not in rest:
                    in_doc = matched_q
                continue
            cleaned = _strip_inline_comment(s, hash_comments=True).strip()
            if cleaned:
                exec_lines.add(ln_no)
            else:
                doc_lines.add(ln_no)
        else:
            if s.startswith("//"):
                doc_lines.add(ln_no)
                continue
            if s.startswith("/*"):
                doc_lines.add(ln_no)
                if "*/" not in s[2:]:
                    in_block = True
                continue
            cleaned = _strip_inline_comment(s, hash_comments=False).strip()
            if cleaned:
                exec_lines.add(ln_no)
            else:
                doc_lines.add(ln_no)
    return exec_lines, sig_lines, doc_lines


def _extract_body_statements(
    lines: list[str], start: int, end: int, *, hash_comments: bool
) -> list[str]:
    if not lines or start < 1 or end < start:
        return []
    hi = min(len(lines), end)
    hdr, sig_end, has_inline = _find_signature_end(lines, start, end, hash_comments=hash_comments)
    if hdr >= hi:
        return []
    out: list[str] = []
    if has_inline:
        inline = _extract_inline_header_body(lines[sig_end], hash_comments=hash_comments)
        if inline:
            out.extend(_strip_docstrings_and_comments([inline], hash_comments=hash_comments))
    if sig_end + 1 < hi:
        out.extend(
            _strip_docstrings_and_comments(
                lines[sig_end + 1 : hi], hash_comments=hash_comments
            )
        )
    return out


def _is_trivial_declaration(
    lines: list[str], start: int, end: int, *, hash_comments: bool
) -> bool:
    if end - start + 1 > 16:
        return False
    body = _extract_body_statements(lines, start, end, hash_comments=hash_comments)
    if not body:
        return True
    return len(body) <= 1 and body[0].lower() in _TRIVIAL_BODY_TOKENS


def _has_behavioral_logic(
    lines: list[str], start: int, end: int, *, hash_comments: bool
) -> bool:
    body = _extract_body_statements(lines, start, end, hash_comments=hash_comments)
    return any(_CONTROL_FLOW_RE.search(ln) or _MUTATION_RE.search(ln) for ln in body)


def _has_error_or_guard(
    lines: list[str], start: int, end: int, *, hash_comments: bool
) -> bool:
    body = _extract_body_statements(lines, start, end, hash_comments=hash_comments)
    return any(_ERROR_BEHAVIOR_RE.search(ln) for ln in body)


def _is_behavioral_call_handler(
    lines: list[str], start: int, end: int, *, hash_comments: bool
) -> bool:
    if (end - start + 1) < 4:
        return False
    if not _has_behavioral_logic(lines, start, end, hash_comments=hash_comments):
        return False
    if not (1 <= start <= len(lines)):
        return False
    hdr = _strip_inline_comment(lines[start - 1], hash_comments=hash_comments)
    prev = (
        _strip_inline_comment(lines[start - 2], hash_comments=hash_comments).rstrip()
        if start >= 2
        else ""
    )
    in_call_arg = False
    if "(" in hdr:
        before_fn = re.split(r"\b(?:async\s+)?(?:function\b|fn\b|lambda\b)|=>", hdr, maxsplit=1)[0]
        if "(" in before_fn:
            in_call_arg = True
    if not in_call_arg and prev.endswith(("(", ",")):
        in_call_arg = True
    return in_call_arg


def _select_doc_section(
    lines: list[str],
    q_concepts: set[str],
    match_fn: Any,
) -> tuple[int, int, int, str, float] | None:
    if not lines:
        return None
    headings: list[tuple[int, str]] = []
    for idx, ln in enumerate(lines, 1):
        m = _MD_HEADING_RE.match(ln)
        if m:
            headings.append((idx, m.group(2).strip()))
    if not headings:
        return None
    sections: list[tuple[int, int, str]] = []
    for i, (h_ln, h_title) in enumerate(headings):
        s_end = (headings[i + 1][0] - 1) if i + 1 < len(headings) else len(lines)
        while s_end > h_ln and not lines[s_end - 1].strip():
            s_end -= 1
        sections.append((h_ln, max(h_ln, s_end), h_title))

    best: tuple[float, int, int, int, str] | None = None
    for s_start, s_end, title in sections:
        h_hits = match_fn(title) & q_concepts
        body_hits: set[str] = set()
        focus_ln = s_start
        best_ln_hits = len(h_hits)
        for ln_no in range(s_start + 1, min(s_end, s_start + 80) + 1):
            lh = match_fn(lines[ln_no - 1]) & q_concepts
            if lh:
                body_hits |= lh
                if len(lh) > best_ln_hits:
                    best_ln_hits = len(lh)
                    focus_ln = ln_no
        sc = 3.0 * len(h_hits) + 1.5 * len(body_hits)
        if sc <= 0:
            continue
        cand = (sc, s_start, s_end, focus_ln, title)
        if best is None or cand[0] > best[0]:
            best = cand
    if best is None:
        return None
    return best[1], best[2], best[3], best[4], best[0]


@dataclass(frozen=True)
class SelectionBreakdown:
    file_rank_score: float = 0.0
    frame_score: float = 0.0
    explicit_score: float = 0.0
    qualname_score: float = 0.0
    body_idf_score: float = 0.0
    behavior_score: float = 0.0
    size_penalty: float = 0.0
    enclosing_bonus: float = 0.0


@dataclass(frozen=True)
class Selection:
    path: str
    start: int
    end: int
    focus: int
    name: str
    score: float
    lines: list[str]
    anchored: bool
    trivial_stub: bool = False
    wide_container: bool = False
    superseded_by_child: bool = False
    passive_type: bool = False
    kind: str = ""
    breakdown: SelectionBreakdown | None = None

    def next_range(self, delivered_ls: int, delivered_le: int) -> tuple[int, int] | None:
        if delivered_ls <= self.start and delivered_le >= self.end:
            return None
        if delivered_le < self.end:
            return delivered_le + 1, min(self.end, delivered_le + 40)
        if delivered_ls > self.start:
            return max(self.start, delivered_ls - 40), delivered_ls - 1
        return None

    def render(
        self,
        cap: int,
        *,
        expand_short_lines: int = 12,
        expand_short_bytes: int = 480,
        max_lines: int | None = None,
    ) -> tuple[int, int, str, bool, bool, bool]:
        start, end = self.start, self.end
        lines = self.lines
        hash_comments = self.path.lower().endswith(_HASH_COMMENT_SUFFIXES)
        if (
            len(lines) <= expand_short_lines
            and len("\n".join(lines).encode()) <= min(expand_short_bytes, cap)
        ):
            start, end = 1, len(lines)
        if max_lines is not None and max_lines > 0 and (end - start + 1) > max_lines:
            foc = self.focus if start <= self.focus <= end else start
            b_ls, b_le = _find_enclosing_branch(
                lines, start, end, foc, hash_comments=hash_comments
            )
            if (b_le - b_ls + 1) <= max_lines:
                lo, hi = b_ls, b_le
                while (hi - lo + 1) < max_lines and (lo > start or hi < end):
                    if lo > start and (hi >= end or (b_ls - lo) <= (hi - b_le)):
                        lo -= 1
                    elif hi < end:
                        hi += 1
                    else:
                        break
                start, end = lo, hi
            else:
                half = max_lines // 2
                w_lo = max(start, foc - half)
                w_hi = min(end, w_lo + max_lines - 1)
                w_lo = max(start, w_hi - max_lines + 1)
                start, end = w_lo, w_hi
        raw_est = sum(len(s.encode()) + 1 for s in lines[start - 1 : end]) - 1
        if raw_est > cap and self.start < self.end:
            b_ls, b_le = _find_enclosing_branch(
                lines, start, end, self.focus, hash_comments=hash_comments
            )
            branch_est = sum(len(s.encode()) + 1 for s in lines[b_ls - 1 : b_le]) - 1
            if branch_est <= cap:
                lo, hi = b_ls, b_le
                used = branch_est
                while used < cap and (lo > start or hi < end):
                    can_up = lo > start
                    can_dn = hi < end
                    pick_up = can_up and (not can_dn or (b_ls - lo) <= (hi - b_le))
                    cand = (lo - 1) if pick_up else (hi + 1)
                    cost = 1 + len(lines[cand - 1].encode())
                    if used + cost <= cap:
                        used += cost
                        if pick_up:
                            lo -= 1
                        else:
                            hi += 1
                    elif can_up and can_dn:
                        alt = (hi + 1) if pick_up else (lo - 1)
                        alt_cost = 1 + len(lines[alt - 1].encode())
                        if used + alt_cost <= cap:
                            used += alt_cost
                            if pick_up:
                                hi += 1
                            else:
                                lo -= 1
                        else:
                            break
                    else:
                        break
                start, end = lo, hi
        out_ls, out_le, text, red, cut, inc = clip_lines_preserving_boundaries(
            lines, start, end, cap, focus=self.focus
        )
        whole = out_ls == 1 and out_le == len(lines) and not cut and not inc
        complete = whole or bool(
            self.name and not cut and not inc and out_ls == self.start and out_le == self.end
        )
        return out_ls, out_le, text, bool(red), complete, whole

    def render_with_folding(
        self,
        cap: int,
        *,
        query_terms: set[str] | None = None,
        expand_short_lines: int = 12,
        expand_short_bytes: int = 480,
        fold_min_lines: int = 36,
        max_lines: int | None = None,
    ) -> tuple[int, int, str, bool, bool, bool, bool]:
        lines = self.lines
        span_len = self.end - self.start + 1
        raw_est = sum(len(s.encode()) + 1 for s in lines[self.start - 1 : self.end]) - 1
        hash_comments = self.path.lower().endswith(_HASH_COMMENT_SUFFIXES)
        if span_len > 60 and raw_est > cap and not self.wide_container:
            c_ls, c_le, c_txt, c_red, did_c = compress_long_span(
                lines,
                self.start,
                self.end,
                cap_bytes=cap,
                query_terms=query_terms,
                focus=self.focus,
                hash_comments=hash_comments,
            )
            if (
                did_c
                and c_txt
                and len(c_txt.encode("utf-8", "replace")) <= cap
                and (max_lines is None or c_txt.count("\n") + 1 <= max_lines)
            ):
                return c_ls, c_le, c_txt, bool(c_red), False, False, True
        if span_len >= fold_min_lines and raw_est > cap:
            f_ls, f_le, f_txt, f_red, did_fold = fold_oversized_function(
                lines,
                self.start,
                self.end,
                cap,
                focus=self.focus,
                query_terms=query_terms,
                hash_comments=hash_comments,
            )
            if did_fold and f_txt and (max_lines is None or f_txt.count("\n") + 1 <= max_lines):
                return f_ls, f_le, f_txt, bool(f_red), False, False, True
        out_ls, out_le, text, red, complete, whole = self.render(
            cap,
            expand_short_lines=expand_short_lines,
            expand_short_bytes=expand_short_bytes,
            max_lines=max_lines,
        )
        return out_ls, out_le, text, red, complete, whole, False


def _build_concept_map(terms: set[str]) -> tuple[dict[str, str], set[str]]:
    variant_to_concept: dict[str, str] = {}
    error_concepts: set[str] = set()
    for raw_t in sorted(terms)[:64]:
        low = raw_t.lower()
        vars_t = expand_query_morph_variants(low)
        canon = min(vars_t, key=lambda s: (len(s), s))
        for v in vars_t:
            existing = variant_to_concept.get(v)
            if existing is None or len(canon) < len(existing):
                variant_to_concept[v] = canon
        if len(low) > 8 and low.endswith(("error", "exception", "fault", "panic")):
            error_concepts.add(canon)
    return variant_to_concept, error_concepts


def select_spans(
    snap: Any,
    paths: list[str],
    terms: set[str],
    frames: dict[str, int],
    *,
    identifiers: set[str] | None = None,
    compound_identifiers: set[str] | None = None,
    deadline: float | None = None,
    metrics: dict[str, int] | None = None,
    ranks: dict[str, int] | None = None,
    fallback_paths: set[str] | None = None,
    recovery_prefixes: tuple[str, ...] = (),
    by_file_out: dict[str, list[Selection]] | None = None,
    prefer_definitions: bool = False,
    prefer_tests: bool = False,
    diagnostics_out: dict[str, Any] | None = None,
) -> list[Selection]:
    if not paths:
        return []
    variants, error_concepts = _build_concept_map(terms)
    names = identifiers or set()
    error_idents = {nm for nm in names if _ERROR_NAME_RE.match(nm)}
    for eid in error_idents:
        error_concepts.add(eid.lower())

    variant_re = (
        re.compile("|".join(re.escape(v) for v in sorted(variants, key=len, reverse=True)))
        if variants
        else None
    )

    def matches(value: str) -> set[str]:
        if not value or variant_re is None:
            return set()
        lowered = value.lower()
        if variant_re.search(lowered) is None:
            return set()
        return {variants[t] for t in _fast_doc_tokens(value) if t in variants}

    vocabulary = sorted(set(variants.values()))
    bits = {v: 1 << i for i, v in enumerate(vocabulary)}
    bit_to_concept = {1 << i: v for i, v in enumerate(vocabulary)}
    scope = hashlib.sha256(repr((snap.cache_dir, snap.snapshot_id, variants)).encode()).digest()
    marks = ",".join("?" for _ in paths)
    files = snap.conn.execute(f"SELECT path,size FROM files WHERE path IN ({marks})", paths)
    sizes = dict(files)

    staged_files: list[dict[str, Any]] = []
    all_raw_cands: list[dict[str, Any]] = []
    df_counts: dict[str, int] = {}

    for rank, path in enumerate(paths, 1):
        if deadline is not None and time.perf_counter() >= deadline:
            break
        if sizes.get(path, 0) > 524288 or not sizes.get(path):
            continue
        source = snap.read_source(path)
        lines = (source.text or "").splitlines()
        if not lines or any(len(line) > 16384 for line in lines):
            continue
        frame = frames.get(path, 0)
        if not 1 <= frame <= len(lines):
            frame = 0
        key = hashlib.sha256(scope + source.sha256.encode()).digest()
        with _POSITION_LOCK:
            cached = _POSITIONS.get(key)
        hits: dict[int, int] = {}
        low_path = path.lower()
        hash_comments = low_path.endswith(_HASH_COMMENT_SUFFIXES)
        if cached and cached[0] > time.monotonic():
            hits = dict(cached[1])
            if metrics is not None:
                metrics["hits"] = metrics.get("hits", 0) + 1
        else:
            for i, line in enumerate(lines, 1):
                if i % 256 == 0 and deadline is not None and time.perf_counter() >= deadline:
                    break
                stripped = line.lstrip()
                if hash_comments and stripped.startswith("#"):
                    continue
                if not hash_comments and stripped.startswith(("//", "/*", "*")):
                    continue
                found = matches(_strip_inline_comment(line, hash_comments=hash_comments))
                if found:
                    hits[i] = sum(bits[t] for t in found)
            if len(hits) <= 256:
                with _POSITION_LOCK:
                    _POSITIONS[key] = (time.monotonic() + 60, tuple(hits.items()))
                    if len(_POSITIONS) > 128:
                        _POSITIONS.popitem(last=False)
        positions = list(hits)
        focus = frame or max(hits, key=lambda i: hits[i].bit_count(), default=0)
        exact = sorted(names)[:64] + sorted(variants)[:128]
        placeholders = ",".join("?" for _ in exact) or "NULL"
        rows = snap.conn.execute(
            "SELECT n.short_name,n.qualname,n.line_start,n.line_end,n.subtype FROM files f "
            "JOIN nodes n ON n.file_id=f.file_id WHERE f.path=? AND +n.kind=? "
            "ORDER BY (? BETWEEN n.line_start AND n.line_end) DESC, "
            f"(n.qualname IN ({placeholders}) OR n.short_name IN ({placeholders})) DESC, "
            "(? BETWEEN n.line_start AND n.line_end) DESC,n.line_start LIMIT 512",
            [path, int(NodeKind.SYMBOL), frame, *exact, *exact, focus],
        ).fetchall()
        if metrics is not None:
            metrics["rows"] = metrics.get("rows", 0) + len(rows)
            metrics["bytes"] = metrics.get("bytes", 0) + sizes[path]

        file_score = (
            2.0 * len(matches(path.rsplit("/", 1)[-1])) + 3.0 / (ranks or {}).get(path, rank)
        )
        if is_test_path(path):
            file_score += 2.0 if prefer_tests else -3.0
        elif is_doc_path(path) or is_vendor_or_example_path(path):
            file_score -= 3.0
        is_generated = any(_GENERATED_HEADER_RE.search(ln) for ln in lines[:6])
        n_exec_syms = sum(
            1
            for _s, _q, _st, _en, sub in rows
            if str(sub or "").lower() not in _PASSIVE_TYPE_SUBTYPES
            and str(sub or "").lower() not in ("module", "namespace")
        )
        is_type_only_file = len(rows) >= 3 and n_exec_syms == 0
        want_defs = prefer_definitions or bool(set(vocabulary) & _DEFINITION_QUERY_CONCEPTS)
        if (is_generated or is_type_only_file) and not want_defs and not frame:
            file_score -= 10.0

        file_cands: list[dict[str, Any]] = []
        for short, qual, start, end, subtype in rows:
            if not 1 <= start <= end <= len(lines):
                continue
            direct = qual in names or short in names
            contains = start <= frame <= end
            if frame and not contains and not direct:
                continue
            keys = positions[bisect_left(positions, start) : bisect_right(positions, end)]
            fields = matches(qual or short or "")
            if not (contains or direct or fields or keys):
                continue
            sub_low = str(subtype or "").lower()
            is_container = sub_low in _CONTAINER_SUBTYPES
            body_mask = 0
            for line_number in keys:
                if is_container and line_number == start:
                    continue
                body_mask |= hits[line_number]
            body_concepts = {
                bit_to_concept[b] for b in bit_to_concept if body_mask & b
            }
            sym_concepts = fields | body_concepts
            for c in sym_concepts:
                df_counts[c] = df_counts.get(c, 0) + 1
            rec = {
                "path": path,
                "short": short,
                "qual": qual,
                "start": start,
                "end": end,
                "subtype": sub_low,
                "is_container": is_container,
                "direct": direct,
                "contains": contains,
                "keys": keys,
                "fields": fields,
                "body_concepts": body_concepts,
                "lines": lines,
                "hits": hits,
                "hash_comments": hash_comments,
                "file_score": file_score,
                "frame": frame,
            }
            file_cands.append(rec)
            all_raw_cands.append(rec)

        staged_files.append(
            {
                "path": path,
                "lines": lines,
                "hits": hits,
                "focus": focus,
                "frame": frame,
                "file_score": file_score,
                "hash_comments": hash_comments,
                "is_doc_file": low_path.endswith(_DOC_SECTION_SUFFIXES),
                "cands": file_cands,
            }
        )

    n_syms = len(all_raw_cands)

    def _idf(concept: str) -> float:
        if n_syms < 4:
            return 1.0
        df = df_counts.get(concept, 1)
        return min(3.0, math.log((n_syms + 1.0) / (df + 1.0)) + 1.0)

    results: list[Selection] = []
    q_concept_set = set(vocabulary)
    raw_q_terms_low = {t.lower() for t in terms}
    q_wants_read_parse = bool(raw_q_terms_low & _READ_PARSE_VERBS)
    q_wants_write_fmt = bool(raw_q_terms_low & _WRITE_FORMAT_VERBS)
    # Detect explicit compound query identifiers (camelCase/snake_case >= 6 chars).
    compound_q_idents = {
        t.lower()
        for t in terms
        if len(t) >= 6 and ("_" in t or any(ch.isupper() for ch in t[1:]))
    }
    if compound_identifiers:
        compound_q_idents |= {c.lower() for c in compound_identifiers if len(c) >= 6}

    for fdata in staged_files:
        path = fdata["path"]
        lines = fdata["lines"]
        hits = fdata["hits"]
        focus = fdata["focus"]
        frame = fdata["frame"]
        file_score = fdata["file_score"]
        hash_comments = fdata["hash_comments"]
        file_cands = fdata["cands"]

        candidates_in_file: list[Selection] = []
        for rec in file_cands:
            short = rec["short"]
            qual = rec["qual"]
            start = rec["start"]
            end = rec["end"]
            sub_low = rec["subtype"]
            is_container = rec["is_container"]
            direct = rec["direct"]
            contains = rec["contains"]
            keys = rec["keys"]
            fields = rec["fields"]
            body_concepts = rec["body_concepts"]

            span_len = end - start + 1
            raw_trivial = _is_trivial_declaration(lines, start, end, hash_comments=hash_comments)
            trivial_stub = (not contains) and raw_trivial and not (prefer_definitions and direct)
            wide_container = (
                (not contains) and (sub_low in _STRUCTURAL_CONTAINER_SUBTYPES) and span_len > 60
            )
            parent_concepts = set(body_concepts) | set(fields)
            superseded_by_child = (
                (not contains)
                and (not direct)
                and (not is_container)
                and span_len > 120
                and bool(parent_concepts)
                and any(
                    other is not rec
                    and not other["is_container"]
                    and other["start"] >= start
                    and other["end"] <= end
                    and (other["end"] - other["start"] + 1) >= 10
                    and (other["end"] - other["start"]) < (end - start)
                    and "<anon" not in other["short"]
                    and len((set(other["body_concepts"]) | set(other["fields"])) & parent_concepts)
                    >= 0.8 * len(parent_concepts)
                    for other in file_cands
                )
            )
            passive_type = (
                (not contains)
                and (not (prefer_definitions and direct))
                and (sub_low in _PASSIVE_TYPE_SUBTYPES)
                and not bool(q_concept_set & _DEFINITION_QUERY_CONCEPTS)
            )
            has_logic = (not is_container) and (not raw_trivial) and _has_behavioral_logic(
                lines, start, end, hash_comments=hash_comments
            )
            has_guard = (not is_container) and (not raw_trivial) and _has_error_or_guard(
                lines, start, end, hash_comments=hash_comments
            )

            eff_fields = set(fields)
            if raw_trivial and is_container and (eff_fields & error_concepts):
                eff_fields = {next(iter(eff_fields & error_concepts))}

            def _concept_weight(c: str) -> float:
                base = _idf(c)
                if c in _GENERIC_SYMPTOM_CONCEPTS:
                    return 0.55 * min(1.5, base)
                return base

            qual_sc = 2.5 * sum(_concept_weight(c) for c in eff_fields) + (
                1.5 if len(eff_fields) >= 2 else 0.0
            )
            exec_lines: set[int] = set()
            sig_lines: set[int] = set()
            doc_lines: set[int] = set()
            if not is_container:
                exec_lines, sig_lines, doc_lines = _classify_span_lines(
                    lines, start, end, hash_comments=hash_comments
                )
                exec_mask = 0
                doc_sig_mask = 0
                for ln_no in keys:
                    if ln_no in exec_lines:
                        exec_mask |= hits[ln_no]
                    else:
                        doc_sig_mask |= hits[ln_no]
                exec_concepts = {
                    bit_to_concept[b] for b in bit_to_concept if exec_mask & b
                }
                doc_sig_only_concepts = {
                    bit_to_concept[b] for b in bit_to_concept if doc_sig_mask & b
                } - exec_concepts
                body_sc = 2.2 * (
                    sum(_concept_weight(c) for c in exec_concepts)
                    + 0.25 * sum(_concept_weight(c) for c in doc_sig_only_concepts)
                )
            else:
                exec_concepts = set(body_concepts)
                body_sc = 2.2 * sum(_concept_weight(c) for c in body_concepts)

            max_line_domain = 0
            for ln_no in keys:
                if is_container and ln_no == start:
                    continue
                if not is_container and exec_lines and ln_no not in exec_lines:
                    continue
                ln_cs = {
                    bit_to_concept[b]
                    for b in bit_to_concept
                    if (hits[ln_no] & b) and bit_to_concept[b] not in _GENERIC_SYMPTOM_CONCEPTS
                }
                if len(ln_cs) > max_line_domain:
                    max_line_domain = len(ln_cs)
            if max_line_domain >= 2 and not is_container and not trivial_stub:
                body_sc += 1.5 * (max_line_domain - 1)
            frame_sc = 200.0 if contains else 0.0
            explicit_sc = 100.0 if direct else 0.0
            beh_sc = (2.0 if has_logic else 0.0) + (0.5 if has_guard else 0.0)
            pen = 0.0
            is_anon_sym = "<anon" in short
            enclosing_named_len: int | None = None
            if is_anon_sym:
                for other in file_cands:
                    if (
                        other is not rec
                        and not other["is_container"]
                        and "<anon" not in other["short"]
                        and other["start"] <= start
                        and other["end"] >= end
                        and (other["end"] - other["start"]) > (end - start)
                    ):
                        olen = other["end"] - other["start"] + 1
                        if enclosing_named_len is None or olen < enclosing_named_len:
                            enclosing_named_len = olen
                if raw_trivial or not _is_behavioral_call_handler(
                    lines, start, end, hash_comments=hash_comments
                ):
                    pen -= 8.0
                elif enclosing_named_len is not None:
                    # Named enclosing function owns signature/context; prefer over inner callback.
                    pen -= 6.0 if enclosing_named_len <= 80 else 3.0
            elif contains and end - start < 3 and not direct:
                pen -= 8.0
            if trivial_stub:
                pen -= 10.0
            if wide_container or superseded_by_child:
                pen -= 15.0
            if passive_type:
                pen -= 18.0
            if (
                not is_container
                and not direct
                and not contains
                and span_len >= 12
                and (len(sig_lines) + len(doc_lines)) / span_len > 0.70
            ):
                pen -= 14.0 if not exec_concepts else 10.0
            if (
                not is_container
                and not direct
                and not contains
                and short.startswith("_")
                and not (short.startswith("__") and short.endswith("__"))
                and short.lower() not in raw_q_terms_low
            ):
                pen -= 2.0

            # Calibrated exact compound-identifier match and action-verb role alignment.
            role_adj = 0.0
            if not is_container and not trivial_stub and not is_anon_sym:
                short_low = short.lower()
                sym_parts = _fast_doc_tokens(short)
                sym_is_read = bool(sym_parts & _READ_PARSE_VERBS)
                sym_is_write = bool(sym_parts & _WRITE_FORMAT_VERBS)
                prose_read = bool(
                    raw_q_terms_low & {"parsing", "decoding", "deserializing", "reading"}
                )
                prose_write = bool(
                    raw_q_terms_low & {"formatting", "encoding", "serializing", "writing"}
                )
                want_read = (q_wants_read_parse and not q_wants_write_fmt) or (
                    q_wants_read_parse and q_wants_write_fmt and prose_read and not prose_write
                )
                want_write = (q_wants_write_fmt and not q_wants_read_parse) or (
                    q_wants_read_parse and q_wants_write_fmt and prose_write and not prose_read
                )
                is_aligned = (want_read and sym_is_read and not sym_is_write) or (
                    want_write and sym_is_write and not sym_is_read
                )
                is_opposing = (want_read and sym_is_write and not sym_is_read) or (
                    want_write and sym_is_read and not sym_is_write
                )
                if short_low in compound_q_idents and not is_opposing:
                    role_adj += 6.5
                if is_aligned:
                    role_adj += 5.0
                elif is_opposing:
                    role_adj -= 5.0
            qual_sc += role_adj

            enc_bonus = 0.0
            if not is_container and not trivial_stub and not is_anon_sym and body_concepts:
                for other in file_cands:
                    if (
                        other is not rec
                        and not other["is_container"]
                        and other["start"] <= start
                        and other["end"] >= end
                        and (other["end"] - other["start"]) > (end - start)
                        and body_concepts >= other["body_concepts"]
                    ):
                        enc_bonus = 1.5
                        break

            total_sc = (
                file_score
                + frame_sc
                + explicit_sc
                + qual_sc
                + body_sc
                + beh_sc
                + pen
                + enc_bonus
            )
            exec_hit_keys = [ln for ln in keys if ln in exec_lines] if not is_container else keys
            anchor_keys = exec_hit_keys or keys
            anchor = (
                frame
                if contains
                else max(
                    anchor_keys,
                    key=lambda ln: sum(
                        _concept_weight(bit_to_concept[b])
                        for b in bit_to_concept
                        if hits[ln] & b
                    ),
                    default=start,
                )
            )
            bd = SelectionBreakdown(
                file_rank_score=round(file_score, 3),
                frame_score=frame_sc,
                explicit_score=explicit_sc,
                qualname_score=round(qual_sc, 3),
                body_idf_score=round(body_sc, 3),
                behavior_score=beh_sc,
                size_penalty=pen,
                enclosing_bonus=enc_bonus,
            )
            candidates_in_file.append(
                Selection(
                    path,
                    start,
                    end,
                    anchor,
                    qual,
                    total_sc,
                    lines,
                    direct or contains,
                    trivial_stub=trivial_stub,
                    wide_container=wide_container,
                    superseded_by_child=superseded_by_child,
                    passive_type=passive_type,
                    kind=sub_low,
                    breakdown=bd,
                )
            )

        has_behavioral = any(
            not c.trivial_stub
            and not c.wide_container
            and not c.superseded_by_child
            and not c.passive_type
            for c in candidates_in_file
        )
        candidates_in_file.sort(
            key=lambda c: (
                0
                if (
                    not has_behavioral
                    or (
                        not c.trivial_stub
                        and not c.wide_container
                        and not c.superseded_by_child
                        and not c.passive_type
                    )
                )
                else 1,
                -c.score,
                c.end - c.start,
            )
        )
        best = candidates_in_file[0] if candidates_in_file else None
        if diagnostics_out is not None and candidates_in_file:
            top_c = candidates_in_file[0]
            rej_c = candidates_in_file[1] if len(candidates_in_file) > 1 else None
            diagnostics_out[path] = {
                "selected": {
                    "name": top_c.name,
                    "lines": [top_c.start, top_c.end],
                    "score": round(top_c.score, 3),
                    "breakdown": top_c.breakdown,
                },
                "top_rejected": (
                    {
                        "name": rej_c.name,
                        "lines": [rej_c.start, rej_c.end],
                        "score": round(rej_c.score, 3),
                        "breakdown": rej_c.breakdown,
                    }
                    if rej_c is not None
                    else None
                ),
            }
        if by_file_out is not None and candidates_in_file:
            beh_list = [
                c
                for c in candidates_in_file
                if not c.trivial_stub
                and not c.wide_container
                and not c.superseded_by_child
                and not c.passive_type
            ]
            dedup_list: list[Selection] = []
            for cand_s in beh_list or candidates_in_file:
                if any(
                    k.start <= cand_s.start
                    and cand_s.end <= k.end
                    and (k.end - k.start) <= 60
                    for k in dedup_list
                ):
                    continue
                dedup_list.append(cand_s)
                if len(dedup_list) >= 8:
                    break
            by_file_out[path] = dedup_list or candidates_in_file[:4]

        if best is None and fdata["is_doc_file"]:
            sec = _select_doc_section(lines, q_concept_set, matches)
            if sec is not None:
                s_ls, s_le, s_foc, s_title, s_sc = sec
                best = Selection(
                    path,
                    s_ls,
                    s_le,
                    s_foc,
                    s_title,
                    file_score + s_sc,
                    lines,
                    False,
                    kind="section",
                )

        if focus and (best is None or (frame and not best.start <= frame <= best.end)):
            blk_s, blk_e = _expand_enclosing_block(lines, focus, hash_comments=hash_comments)
            best = Selection(
                path,
                blk_s,
                blk_e,
                focus,
                "",
                file_score + hits.get(focus, 0).bit_count() + 200 * bool(frame),
                lines,
                bool(frame),
                kind="window",
            )
        if best is None and recovery_prefixes:
            pref_focus = 0
            for idx, ln in enumerate(lines, 1):
                toks = [t.lower() for t in tokenize_query_terms(ln)]
                if any(t.startswith(p) for t in toks for p in recovery_prefixes):
                    pref_focus = idx
                    break
            if pref_focus:
                blk_s, blk_e = _expand_enclosing_block(
                    lines, pref_focus, hash_comments=hash_comments
                )
                best = Selection(
                    path, blk_s, blk_e, pref_focus, "", file_score, lines, False, kind="window"
                )
        if best is None and fallback_paths and path in fallback_paths:
            best = Selection(
                path, 1, min(len(lines), 25), 1, "", file_score - 0.5, lines, False, kind="fallback"
            )
        if best:
            results.append(best)
    return sorted(results, key=lambda r: -r.score)


def build_file_skeleton(
    snap: Any,
    path: str,
    *,
    max_items: int = 16,
    exclude_ranges: tuple[tuple[int, int], ...] = (),
) -> list[tuple[str, str, int, int]]:
    rows = snap.conn.execute(
        "SELECT n.qualname, n.short_name, n.subtype, n.line_start, n.line_end "
        "FROM files f JOIN nodes n ON n.file_id = f.file_id "
        "WHERE f.path = ? AND +n.kind = ? "
        "ORDER BY n.line_start ASC LIMIT 256",
        (path, int(NodeKind.SYMBOL)),
    ).fetchall()
    if not rows:
        return []
    exec_rows = [
        r
        for r in rows
        if "<anon" not in str(r[1] or r[0] or "")
        and str(r[2] or "").lower() not in _PASSIVE_TYPE_SUBTYPES
    ]
    pool = exec_rows if exec_rows else [r for r in rows if "<anon" not in str(r[1] or r[0] or "")]
    out: list[tuple[str, str, int, int]] = []
    for qn, sn, sub, ls, le in pool:
        ls_i, le_i = int(ls or 0), int(le or 0)
        if ls_i < 1 or le_i < ls_i:
            continue
        if any(rs <= ls_i and re_ >= le_i for rs, re_ in exclude_ranges):
            continue
        name = str(qn or sn or "")
        if not name:
            continue
        out.append((name, str(sub or ""), ls_i, le_i))
        if len(out) >= max_items:
            break
    return out


def query_identifiers(text: str) -> set[str]:
    return set(re.findall(r"\b[A-Za-z_$][\w$]*(?:\.[\w$]+)+\b", text))
