from __future__ import annotations

import ast
import re
import textwrap
from dataclasses import dataclass

from ontograph.inputs.security import redact_production_text

_CTRL_FLOW_PY_RE = re.compile(
    r"^(?:if|elif|else|for|async\s+for|while|try|except|finally|with|async\s+with|match|case)\b"
)
_CTRL_FLOW_BRACE_RE = re.compile(
    r"^(?:\}?\s*(?:else\s+if|else|catch|finally|rescue|ensure)\b|"
    r"(?:if|for|foreach|while|loop|try|switch|case|default|match|select|defer|when|guard|do)\b)"
)
_GUARD_RET_RE = re.compile(
    r"^(?:return\b|raise\b|throw\b|assert\b|panic\s*!?\s*\(|yield\b|abort\s*\(|"
    r"bail!\s*\(|ensure!\s*\(|unreachable!\s*\(|require\s*\(|err\s*(?:!=|==)\s*nil\b|Err\s*\()"
)
_INLINE_GUARD_RE = re.compile(
    r"(?:\bif\s+err\s*!=\s*nil\b|\breturn\s+Err\s*\(|\bthrow\s+new\b|\bpanic!\s*\()"
)
_IMPORT_LINE_RE = re.compile(
    r"^(?:import\b|from\s+[\w.]+\s+import\b|use\s+[\w:]+|using\s+[\w.]+|"
    r"#include\s*[<\"']|require\s*\(|package\s+[\w.]+|const\s+.*=\s*require\s*\()"
)

_FOLD_STOPWORDS: frozenset[str] = frozenset(
    {
        "this",
        "that",
        "with",
        "from",
        "have",
        "been",
        "when",
        "then",
        "else",
        "true",
        "false",
        "null",
        "none",
        "self",
        "return",
        "const",
        "async",
        "await",
        "function",
        "class",
        "import",
        "export",
        "default",
        "error",
        "value",
        "data",
        "item",
        "items",
        "name",
        "type",
        "string",
        "number",
        "boolean",
        "object",
        "array",
        "list",
        "dict",
        "does",
        "doesn",
        "should",
        "would",
        "could",
        "after",
        "before",
        "still",
        "shows",
        "show",
        "using",
        "where",
        "which",
        "their",
        "there",
        "these",
        "those",
        "about",
        "into",
        "only",
        "also",
        "more",
        "some",
        "than",
        "very",
        "just",
        "like",
        "make",
        "made",
    }
)


@dataclass(frozen=True)
class ExcerptSpan:
    path: str
    line_start: int
    line_end: int
    text: str
    language: str = ""
    redacted: bool = False


@dataclass(frozen=True)
class EvidenceSpan:
    path: str
    line_start: int
    line_end: int
    text: str = ""
    file_id: int | None = None
    symbol_id: int | None = None
    snapshot_id: str = ""
    content_sha256: str = ""
    qualname: str = ""
    kind: str = ""
    byte_start: int | None = None
    byte_end: int | None = None
    focus_line: int = 0
    provenance: str = ""
    reason: str = ""
    complete: bool = False
    partial: bool = False
    redacted: bool = False
    whole_file: bool = False
    incomplete_line: bool = False
    folded: bool = False


def count_exact_lines(text: str) -> int:
    if not text:
        return 0
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    return norm.count("\n") + 1


def clip_text_unicode_safe(text: str, max_utf8_bytes: int) -> tuple[str, bool]:
    if max_utf8_bytes <= 0:
        return "", bool(text)
    raw = text.encode("utf-8")
    if len(raw) <= max_utf8_bytes:
        return text, False

    lines = text.splitlines(keepends=True)
    kept: list[str] = []
    used = 0
    for line in lines:
        lb = len(line.encode("utf-8"))
        if used + lb <= max_utf8_bytes:
            kept.append(line)
            used += lb
        else:
            break
    if kept:
        joined = "".join(kept)
        if joined.endswith("\r\n"):
            joined = joined[:-2]
        elif joined.endswith("\n") or joined.endswith("\r"):
            joined = joined[:-1]
        return joined, True

    safe_bytes = raw[:max_utf8_bytes]
    while safe_bytes:
        try:
            return safe_bytes.decode("utf-8", errors="strict"), True
        except UnicodeDecodeError:
            safe_bytes = safe_bytes[:-1]
    return "", True


def clip_lines_preserving_boundaries(
    lines: list[str],
    start: int,
    end: int,
    cap_bytes: int,
    focus: int = 0,
) -> tuple[int, int, str, bool, bool, bool]:
    total = len(lines)
    if total == 0 or cap_bytes <= 0:
        return start, start, "", False, True, False
    ls = max(1, min(total, int(start)))
    le = max(ls, min(total, int(end)))
    raw_slice = [ln.rstrip("\r\n") for ln in lines[ls - 1 : le]]
    red_lines: list[str] = []
    red_any = False
    for ln in raw_slice:
        safe_ln, rc, _ = redact_production_text(ln)
        red_lines.append(safe_ln)
        if rc > 0:
            red_any = True

    full_text = "\n".join(red_lines)
    if len(full_text.encode("utf-8")) <= cap_bytes:
        return ls, le, full_text, red_any, False, False

    rel_focus = max(0, min(len(red_lines) - 1, (focus - ls) if ls <= focus <= le else 0))
    focus_line = red_lines[rel_focus]
    focus_bytes = len(focus_line.encode("utf-8"))
    if focus_bytes > cap_bytes:
        clipped, _ = clip_text_unicode_safe(focus_line, cap_bytes)
        ln_no = ls + rel_focus
        return ln_no, ln_no, clipped, red_any, True, True

    lo = hi = rel_focus
    used = focus_bytes
    while lo > 0 or hi + 1 < len(red_lines):
        can_before = lo > 0
        can_after = hi + 1 < len(red_lines)
        if rel_focus == 0:
            pick_before = False
        elif can_before and can_after:
            pick_before = (rel_focus - lo) <= (hi - rel_focus)
        else:
            pick_before = can_before
        cand_idx = (lo - 1) if pick_before else (hi + 1)
        cost = 1 + len(red_lines[cand_idx].encode("utf-8"))
        if used + cost <= cap_bytes:
            used += cost
            if pick_before:
                lo -= 1
            else:
                hi += 1
        elif can_before and can_after:
            alt_idx = (hi + 1) if pick_before else (lo - 1)
            alt_cost = 1 + len(red_lines[alt_idx].encode("utf-8"))
            if used + alt_cost <= cap_bytes:
                used += alt_cost
                if pick_before:
                    hi += 1
                else:
                    lo -= 1
            else:
                break
        else:
            break

    out_ls = ls + lo
    out_le = ls + hi
    out_text = "\n".join(red_lines[lo : hi + 1])
    return out_ls, out_le, out_text, red_any, True, False


def dedupe_evidence_spans(spans: list[EvidenceSpan]) -> list[EvidenceSpan]:
    """Deterministically drop duplicate or overlapping spans on the same file."""
    if len(spans) <= 1:
        return list(spans)
    kept: list[EvidenceSpan] = []
    used_ranges: dict[str, list[tuple[int, int]]] = {}
    for sp in spans:
        if not sp.text or sp.line_start < 1 or sp.line_end < sp.line_start:
            continue
        ranges = used_ranges.setdefault(sp.path, [])
        if any(not (sp.line_end < rs or sp.line_start > re_) for rs, re_ in ranges):
            continue
        ranges.append((sp.line_start, sp.line_end))
        kept.append(sp)
    return kept


def merge_and_dedupe_spans(spans: list[ExcerptSpan]) -> list[ExcerptSpan]:
    if not spans:
        return []
    by_path: dict[str, list[ExcerptSpan]] = {}
    for sp in spans:
        if not sp.text:
            continue
        safe_txt, rc, _ = redact_production_text(sp.text)
        by_path.setdefault(sp.path, []).append(
            ExcerptSpan(
                path=sp.path,
                line_start=max(1, int(sp.line_start)),
                line_end=max(max(1, int(sp.line_start)), int(sp.line_end)),
                text=safe_txt,
                language=sp.language,
                redacted=bool(sp.redacted or rc > 0),
            )
        )

    merged: list[ExcerptSpan] = []
    for path in sorted(by_path.keys()):
        items = sorted(by_path[path], key=lambda s: (s.line_start, s.line_end))
        cur = items[0]
        for nxt in items[1:]:
            if nxt.line_start <= cur.line_end + 1:
                if nxt.line_end <= cur.line_end:
                    cur = ExcerptSpan(
                        path=cur.path,
                        line_start=cur.line_start,
                        line_end=cur.line_end,
                        text=cur.text,
                        language=cur.language or nxt.language,
                        redacted=cur.redacted or nxt.redacted,
                    )
                else:
                    cur_lines = cur.text.splitlines()
                    nxt_lines = nxt.text.splitlines()
                    overlap = max(0, cur.line_end - nxt.line_start + 1)
                    combined_lines = cur_lines + nxt_lines[overlap:]
                    cur = ExcerptSpan(
                        path=cur.path,
                        line_start=cur.line_start,
                        line_end=nxt.line_end,
                        text="\n".join(combined_lines),
                        language=cur.language or nxt.language,
                        redacted=cur.redacted or nxt.redacted,
                    )
            else:
                merged.append(cur)
                cur = nxt
        merged.append(cur)
    return merged


def fold_oversized_function(
    lines: list[str],
    start: int,
    end: int,
    cap_bytes: int,
    *,
    focus: int = 0,
    query_terms: set[str] | None = None,
    hash_comments: bool = False,
    min_fold_lines: int = 8,
) -> tuple[int, int, str, bool, bool]:
    total = len(lines)
    if total == 0 or cap_bytes <= 0:
        return start, start, "", False, False
    ls = max(1, min(total, int(start)))
    le = max(ls, min(total, int(end)))
    span_len = le - ls + 1
    if span_len < max(24, min_fold_lines + 8):
        return ls, le, "", False, False

    raw_terms = {
        t.lower()
        for t in (query_terms or set())
        if len(t) >= 4 and t.lower() not in _FOLD_STOPWORDS
    }
    if not raw_terms and query_terms:
        raw_terms = {
            t.lower() for t in query_terms if len(t) >= 3 and t.lower() not in _FOLD_STOPWORDS
        }
    sorted_terms = sorted(raw_terms, key=lambda s: (-len(s), s))[:24]
    term_pat = (
        r"(?<![A-Za-z0-9_])(?:" + "|".join(re.escape(t) for t in sorted_terms) + r")"
        if sorted_terms
        else ""
    )
    term_re = re.compile(term_pat, re.IGNORECASE) if term_pat else None

    raw_slice = [ln.rstrip("\r\n") for ln in lines[ls - 1 : le]]
    red_lines: list[str] = []
    red_any = False
    for ln in raw_slice:
        safe_ln, rc, _ = redact_production_text(ln)
        red_lines.append(safe_ln)
        if rc > 0:
            red_any = True

    def _indent_level(txt: str) -> int:
        expanded = txt.expandtabs(4)
        return len(expanded) - len(expanded.lstrip(" "))

    header_ind = _indent_level(red_lines[0])
    term_hits = [bool(term_re and term_re.search(ln)) for ln in red_lines]
    ret_hits = [
        ln.lower().strip().startswith(("return ", "return;", "raise ", "throw ", "panic("))
        for ln in red_lines
    ]

    def _build_fold(
        hdr_n: int,
        tail_n: int,
        focus_pad: int,
        keep_returns: bool,
        pad_neighbors: bool,
        min_run: int,
    ) -> tuple[str, bool]:
        keep_mask = [False] * span_len
        for i in range(span_len):
            ln_no = ls + i
            if (
                i < hdr_n
                or i >= span_len - tail_n
                or (focus and abs(ln_no - focus) <= focus_pad)
                or term_hits[i]
                or (keep_returns and ret_hits[i])
            ):
                keep_mask[i] = True

        expanded_keep = list(keep_mask)
        for i, kept in enumerate(keep_mask):
            if kept and hdr_n <= i < span_len - tail_n:
                if pad_neighbors:
                    if i > 0:
                        expanded_keep[i - 1] = True
                    if i + 1 < span_len:
                        expanded_keep[i + 1] = True
                cur_ind = _indent_level(red_lines[i])
                if cur_ind > header_ind:
                    for back in range(i - 1, max(-1, i - 16), -1):
                        bt = red_lines[back].strip()
                        if bt and _indent_level(red_lines[back]) < cur_ind:
                            expanded_keep[back] = True
                            break

        out_parts: list[str] = []
        folded_any = False
        i = 0
        while i < span_len:
            if expanded_keep[i]:
                out_parts.append(red_lines[i])
                i += 1
                continue
            j = i
            while j < span_len and not expanded_keep[j]:
                j += 1
            run_len = j - i
            if run_len >= min_run:
                b_ls = ls + i
                b_le = ls + j - 1
                indent = " " * max(header_ind + 2, _indent_level(red_lines[i]))
                marker = (
                    f"{indent}# ... folded L{b_ls}-L{b_le} ({run_len} lines) ..."
                    if hash_comments
                    else f"{indent}/* ... folded L{b_ls}-L{b_le} ({run_len} lines) ... */"
                )
                out_parts.append(marker)
                folded_any = True
            else:
                out_parts.extend(red_lines[i:j])
            i = j
        return "\n".join(out_parts), folded_any

    passes = (
        (3, 3, 2, True, True, min_fold_lines),
        (2, 2, 1, True, False, max(4, min_fold_lines // 2)),
        (2, 1, 1, False, False, 2),
    )
    last_folded = ""
    for hdr_n, tail_n, f_pad, k_ret, p_nbr, m_run in passes:
        folded_text, did_fold = _build_fold(hdr_n, tail_n, f_pad, k_ret, p_nbr, m_run)
        if not did_fold:
            continue
        last_folded = folded_text
        if len(folded_text.encode("utf-8")) <= cap_bytes:
            return ls, le, folded_text, red_any, True

    if last_folded:
        f_lines = last_folded.splitlines()
        clip_focus = 1
        if term_re is not None:
            for fi, fln in enumerate(f_lines, start=1):
                if "... folded L" not in fln and term_re.search(fln):
                    clip_focus = fi
                    break
        _, _, clipped, _, _, inc = clip_lines_preserving_boundaries(
            f_lines, 1, len(f_lines), cap_bytes, focus=clip_focus
        )
        if clipped and not inc and ("... folded L" in clipped):
            return ls, le, clipped, red_any, True
    return ls, le, "", red_any, False


def _ast_python_span_metadata(
    red_lines: list[str],
) -> tuple[list[tuple[int, int]], set[int], set[int]]:
    """Return (docstring_0idx_ranges, signature_0idx_lines, semantic_keep_0idx_lines) via AST."""
    doc_ranges: list[tuple[int, int]] = []
    sig_lines: set[int] = set()
    keep_lines: set[int] = set()
    src = textwrap.dedent("\n".join(red_lines))
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return doc_ranges, sig_lines, keep_lines

    n = len(red_lines)

    def _add_doc(body: list[ast.stmt]) -> None:
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
            and body[0].lineno is not None
            and body[0].end_lineno is not None
        ):
            s0 = max(0, body[0].lineno - 1)
            e0 = min(n - 1, body[0].end_lineno - 1)
            if e0 - s0 + 1 > 3:
                doc_ranges.append((s0, e0))

    _add_doc(tree.body)
    if tree.body and isinstance(
        tree.body[0], (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    ):
        top = tree.body[0]
        top_start = top.lineno
        for dec in top.decorator_list:
            if dec.lineno < top_start:
                top_start = dec.lineno
        body_first = top.body[0].lineno if top.body else (top.end_lineno or top.lineno) + 1
        for idx in range(max(0, top_start - 1), min(n, max(top.lineno, body_first - 1))):
            sig_lines.add(idx)

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            _add_doc(node.body)
            if node.lineno:
                keep_lines.add(max(0, min(n - 1, node.lineno - 1)))
            for dec in node.decorator_list:
                if dec.lineno:
                    keep_lines.add(max(0, min(n - 1, dec.lineno - 1)))
        elif isinstance(node, (ast.Return, ast.Raise, ast.Assert)):
            s0 = max(0, (node.lineno or 1) - 1)
            e0 = min(n - 1, (node.end_lineno or node.lineno or 1) - 1)
            for idx in range(s0, min(e0 + 1, s0 + 4)):
                keep_lines.add(idx)
        elif isinstance(node, ast.match_case):
            pat_ln = getattr(node.pattern, "lineno", None)
            if isinstance(pat_ln, int) and pat_ln > 0:
                keep_lines.add(max(0, min(n - 1, pat_ln - 1)))
        elif isinstance(
            node,
            (
                ast.If,
                ast.For,
                ast.AsyncFor,
                ast.While,
                ast.Try,
                ast.ExceptHandler,
                ast.With,
                ast.AsyncWith,
                ast.Match,
            ),
        ):
            ln_v = getattr(node, "lineno", None)
            if isinstance(ln_v, int) and ln_v > 0:
                keep_lines.add(max(0, min(n - 1, ln_v - 1)))
            for attr in ("orelse", "finalbody"):
                branch = getattr(node, attr, None)
                if isinstance(branch, list) and branch:
                    b_ln = getattr(branch[0], "lineno", None)
                    if b_ln and b_ln >= 2:
                        hdr_idx = b_ln - 2
                        while hdr_idx >= 0 and not red_lines[hdr_idx].strip():
                            hdr_idx -= 1
                        if hdr_idx >= 0:
                            keep_lines.add(hdr_idx)

    doc_ranges.sort()
    return doc_ranges, sig_lines, keep_lines


def _detect_hash_comments(red_lines: list[str]) -> bool:
    """Infer comment syntax (Python/Ruby/Shell vs C/JS/TS/Go/Rust/Java) from lines."""
    brace_signals = 0
    py_signals = 0
    for ln in red_lines[:80]:
        st = ln.strip()
        if not st:
            continue
        if st.startswith(("/*", "/**", "//", "///", "//!")):
            brace_signals += 2
        elif st.startswith(("def ", "async def ", "elif ", "except ")):
            py_signals += 2
        elif st.startswith(
            (
                "func ",
                "fn ",
                "pub fn ",
                "pub async fn ",
                "function ",
                "export ",
                "public ",
                "private ",
                "protected ",
            )
        ):
            brace_signals += 2
        elif st.endswith("{") or st.endswith(";"):
            brace_signals += 1
        elif st.startswith("#") and not st.startswith(("#[", "#include")):
            py_signals += 1
    return py_signals >= brace_signals


def _structural_sig_range_0idx(red_lines: list[str], *, hash_comments: bool) -> tuple[int, int]:
    """Return (sig_start_0idx, sig_end_0idx) excluding leading doc/comment blocks."""
    n = len(red_lines)
    hdr = 0
    in_block_comment = False
    while hdr < n:
        st = red_lines[hdr].strip()
        if in_block_comment:
            if "*/" in st:
                in_block_comment = False
            hdr += 1
            continue
        if not st:
            hdr += 1
            continue
        if st.startswith("/*"):
            if "*/" not in st[2:]:
                in_block_comment = True
            hdr += 1
            continue
        if st.startswith(("//", "#")) and not st.startswith(("#[", "#include")):
            hdr += 1
            continue
        break
    sig_start = hdr
    while hdr < n:
        st = red_lines[hdr].strip()
        if st.startswith(("@", "#[")):
            hdr += 1
            continue
        break
    if hdr >= n:
        return (sig_start, min(n - 1, sig_start)) if n > 0 else (0, 0)
    depth = 0
    for idx in range(hdr, min(n, hdr + 64)):
        ln = red_lines[idx]
        for ch in ln:
            if ch in "([":
                depth += 1
            elif ch in ")]" and depth > 0:
                depth -= 1
            elif depth == 0 and (
                (hash_comments and ch == ":") or (not hash_comments and ch == "{")
            ):
                return sig_start, idx
    return sig_start, hdr


def compress_long_span(
    lines: list[str] | str,
    start: int = 1,
    end: int | None = None,
    *,
    cap_bytes: int | None = None,
    query_terms: set[str] | None = None,
    focus: int = 0,
    hash_comments: bool | None = None,
    min_span_lines: int = 61,
    context_radius: int = 3,
) -> tuple[int, int, str, bool, bool]:
    """AST-aware semantic compression for long functions (> 60 lines) across all languages.

    Stage A collapses >3-line docstrings and block/line comment blocks (`\"\"\"`, `/* */`, `/** */`,
    `///`, `//!`, `//`, `#`) to their first summary line + `... [comment/docstring Lx-Ly]`,
    and collapses long boilerplate import runs (>5 lines).
    Stage B (when `cap_bytes` is set and Stage A still exceeds `cap_bytes`) folds
    non-essential boilerplate while preserving 100% of decorators/signatures, returns,
    raise/throw/err guards, control-flow headers, and query-hit lines (+/- context_radius).
    """
    if isinstance(lines, str):
        all_lines = lines.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        ls = max(1, int(start))
        le = ls + len(all_lines) - 1 if end is None else max(ls, int(end))
        raw_slice = all_lines[: le - ls + 1]
    else:
        total = len(lines)
        if total == 0:
            return start, start, "", False, False
        ls = max(1, min(total, int(start)))
        le = total if end is None else max(ls, min(total, int(end)))
        raw_slice = [ln.rstrip("\r\n") for ln in lines[ls - 1 : le]]

    span_len = len(raw_slice)
    if span_len == 0 or (cap_bytes is not None and cap_bytes <= 0):
        return ls, ls, "", False, False

    red_lines: list[str] = []
    red_any = False
    for ln in raw_slice:
        safe_ln, rc, _ = redact_production_text(ln)
        red_lines.append(safe_ln)
        if rc > 0:
            red_any = True

    raw_text = "\n".join(red_lines)
    if span_len < min_span_lines:
        return ls, le, raw_text, red_any, False

    use_hash = _detect_hash_comments(red_lines) if hash_comments is None else hash_comments

    raw_terms = {
        t.lower()
        for t in (query_terms or set())
        if len(t) >= 3 and t.lower() not in _FOLD_STOPWORDS
    }
    sorted_terms = sorted(raw_terms, key=lambda s: (-len(s), s))[:24]
    term_re = (
        re.compile(
            r"(?<![A-Za-z0-9_])(?:" + "|".join(re.escape(t) for t in sorted_terms) + r")",
            re.IGNORECASE,
        )
        if sorted_terms
        else None
    )

    ast_docs: list[tuple[int, int]] = []
    ast_sig: set[int] = set()
    ast_keep: set[int] = set()
    if use_hash:
        ast_docs, ast_sig, ast_keep = _ast_python_span_metadata(red_lines)

    if not ast_sig:
        sig_s, sig_e = _structural_sig_range_0idx(red_lines, hash_comments=use_hash)
        ast_sig = set(range(sig_s, sig_e + 1))

    doc_by_start: dict[int, int] = {s0: e0 for s0, e0 in ast_docs}

    # Stage A: collapse >3-line docstrings/comments and >5-line boilerplate import headers.
    stage_a: list[tuple[int, str, bool]] = []  # (abs_line, text, is_protected)
    i = 0
    changed = False
    while i < span_len:
        ln = red_lines[i]
        stripped = ln.lstrip()
        indent = ln[: len(ln) - len(stripped)]

        if i in doc_by_start:
            j = doc_by_start[i]
            delim = '"""' if '"""' in stripped else ("'''" if "'''" in stripped else '"""')
            summary = ""
            for k in range(i, j + 1):
                cand = red_lines[k].strip()
                if k == i:
                    for pref in ('r"""', 'u"""', 'f"""', '"""', "r'''", "u'''", "f'''", "'''"):
                        if cand.startswith(pref):
                            cand = cand[len(pref) :].strip()
                            break
                cand = cand.rstrip("\"'").strip()
                if cand:
                    summary = cand[:96]
                    break
            abs_s = ls + i
            abs_e = ls + j
            marker = (
                f"{indent}{delim}{summary} ... [docstring L{abs_s}-L{abs_e}]{delim}"
                if summary
                else f"{indent}{delim}... [docstring L{abs_s}-L{abs_e}]{delim}"
            )
            stage_a.append((abs_s, marker, True))
            i = j + 1
            changed = True
            continue

        if use_hash and i not in ast_sig:
            doc_body = (
                stripped[1:]
                if len(stripped) >= 4 and stripped[0] in ("r", "u", "f", "R", "U", "F")
                else stripped
            )
            if doc_body.startswith(('"""', "'''")):
                delim = doc_body[:3]
                rest = doc_body[3:]
                if delim not in rest:
                    j = i + 1
                    while j < span_len and delim not in red_lines[j]:
                        j += 1
                    if j < span_len and (j - i + 1) > 3:
                        summary = rest.strip()[:96]
                        if not summary:
                            for k in range(i + 1, j + 1):
                                cand = red_lines[k].strip().rstrip("\"'").strip()
                                if cand:
                                    summary = cand[:96]
                                    break
                        abs_s = ls + i
                        abs_e = ls + j
                        marker = (
                            f"{indent}{delim}{summary} ... [docstring L{abs_s}-L{abs_e}]{delim}"
                            if summary
                            else f"{indent}{delim}... [docstring L{abs_s}-L{abs_e}]{delim}"
                        )
                        stage_a.append((abs_s, marker, True))
                        i = j + 1
                        changed = True
                        continue

        if stripped.startswith("/*") and "*/" not in stripped[2:]:
            j = i + 1
            while j < span_len and "*/" not in red_lines[j]:
                j += 1
            if j < span_len and (j - i + 1) > 3:
                summary = ""
                for k in range(i, min(j + 1, i + 6)):
                    cand = red_lines[k].strip().lstrip("/*").rstrip("*/").strip()
                    if cand:
                        summary = cand[:96]
                        break
                abs_s = ls + i
                abs_e = ls + j
                open_tok = "/**" if stripped.startswith("/**") else "/*"
                marker = (
                    f"{indent}{open_tok} {summary} ... [comment L{abs_s}-L{abs_e}] */"
                    if summary
                    else f"{indent}{open_tok} ... [comment L{abs_s}-L{abs_e}] */"
                )
                stage_a.append((abs_s, marker, True))
                i = j + 1
                changed = True
                continue

        comment_prefix = ""
        if stripped.startswith("///"):
            comment_prefix = "///"
        elif stripped.startswith("//!"):
            comment_prefix = "//!"
        elif stripped.startswith("//"):
            comment_prefix = "//"
        elif use_hash and stripped.startswith("#") and not stripped.startswith(("#[", "#include")):
            comment_prefix = "#"
        if comment_prefix and i not in ast_sig:
            j = i + 1
            while j < span_len:
                sj = red_lines[j].lstrip()
                if (
                    comment_prefix == "#"
                    and sj.startswith("#")
                    and not sj.startswith(("#[", "#include"))
                ) or (comment_prefix.startswith("//") and sj.startswith("//")):
                    j += 1
                else:
                    break
            if (j - i) > 3:
                summary = ""
                for k in range(i, min(j, i + 4)):
                    cand = red_lines[k].lstrip()
                    if comment_prefix == "#":
                        cand = cand.lstrip("#").strip()
                    else:
                        cand = cand.lstrip("/!").strip()
                    if cand:
                        summary = cand[:96]
                        break
                abs_s = ls + i
                abs_e = ls + j - 1
                cnt = j - i
                if comment_prefix == "#":
                    marker = (
                        f"{indent}# {summary} ... [comments L{abs_s}-L{abs_e} ({cnt} lines)]"
                        if summary
                        else f"{indent}# ... [comments L{abs_s}-L{abs_e} ({cnt} lines)]"
                    )
                else:
                    marker = (
                        f"{indent}{comment_prefix} {summary} ... [comment L{abs_s}-L{abs_e}]"
                        if summary
                        else f"{indent}{comment_prefix} ... [comment L{abs_s}-L{abs_e}]"
                    )
                stage_a.append((abs_s, marker, False))
                i = j
                changed = True
                continue

        if i not in ast_sig and _IMPORT_LINE_RE.match(stripped):
            j = i + 1
            in_go_import_grp = stripped.startswith("import (") and ")" not in stripped
            while j < span_len:
                sj = red_lines[j].strip()
                if in_go_import_grp:
                    j += 1
                    if sj.startswith(")"):
                        in_go_import_grp = False
                    continue
                if _IMPORT_LINE_RE.match(sj):
                    if sj.startswith("import (") and ")" not in sj:
                        in_go_import_grp = True
                    j += 1
                else:
                    break
            run_lines = red_lines[i:j]
            if (j - i) > 5 and not (term_re and any(term_re.search(x) for x in run_lines)):
                abs_s = ls + i
                abs_e = ls + j - 1
                c_pref = "#" if use_hash else "//"
                stage_a.append((abs_s, red_lines[i], False))
                stage_a.append(
                    (
                        abs_s + 1,
                        f"{indent}{c_pref} ... [imports L{abs_s + 1}-L{abs_e} ({j - i - 1} lines)]",
                        False,
                    )
                )
                i = j
                changed = True
                continue

        is_prot = (i in ast_sig) or (i in ast_keep)
        if not is_prot:
            low_s = stripped.lower()
            if (
                _GUARD_RET_RE.match(stripped)
                or _GUARD_RET_RE.match(low_s)
                or _INLINE_GUARD_RE.search(stripped)
                or (
                    _CTRL_FLOW_PY_RE.match(low_s)
                    if use_hash
                    else _CTRL_FLOW_BRACE_RE.match(low_s)
                )
            ):
                is_prot = True
        stage_a.append((ls + i, ln, is_prot))
        i += 1

    stage_a_text = "\n".join(txt for _, txt, _ in stage_a)
    if cap_bytes is None or len(stage_a_text.encode("utf-8", "replace")) <= cap_bytes:
        return ls, le, stage_a_text, red_any, changed

    # Stage B: semantic budget-fitting compression preserving signature, guards, control flow,
    # and query hits (+/- context_radius).
    m = len(stage_a)
    hit_mask = [bool(term_re and term_re.search(txt)) for _, txt, _ in stage_a]

    def _indent_level(txt: str) -> int:
        exp = txt.expandtabs(4)
        return len(exp) - len(exp.lstrip(" "))

    hdr_ind = _indent_level(stage_a[0][1]) if stage_a else 0

    for rad in (context_radius, max(1, context_radius - 1), 1, 0):
        keep = [prot for _, _, prot in stage_a]
        for idx in range(m):
            abs_ln = stage_a[idx][0]
            if hit_mask[idx] or (focus and abs_ln == focus):
                for nb in range(max(0, idx - rad), min(m, idx + rad + 1)):
                    keep[nb] = True
        if m >= 2:
            keep[m - 1] = True

        out_parts: list[str] = []
        folded_b = False
        idx = 0
        while idx < m:
            if keep[idx]:
                out_parts.append(stage_a[idx][1])
                idx += 1
                continue
            j = idx
            while j < m and not keep[j]:
                j += 1
            if (j - idx) >= 3:
                o_ls = stage_a[idx][0]
                o_le = stage_a[j - 1][0]
                ind = " " * max(hdr_ind + 2, _indent_level(stage_a[idx][1]))
                marker = (
                    f"{ind}# ... [omitted L{o_ls}-L{o_le} ({j - idx} lines)]"
                    if use_hash
                    else f"{ind}/* ... [omitted L{o_ls}-L{o_le} ({j - idx} lines)] */"
                )
                out_parts.append(marker)
                folded_b = True
            else:
                out_parts.extend(stage_a[k][1] for k in range(idx, j))
            idx = j
        cand_txt = "\n".join(out_parts)
        if (changed or folded_b) and len(cand_txt.encode("utf-8", "replace")) <= cap_bytes:
            return ls, le, cand_txt, red_any, True

    return ls, le, stage_a_text, red_any, changed


def compact_verbose_docstrings(
    text: str,
    line_start: int = 1,
    *,
    hash_comments: bool | None = None,
    min_block_lines: int = 4,
) -> str:
    """Collapse verbose docstrings, comment blocks, and import headers across all languages."""
    if not text or min_block_lines < 4:
        return text
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    n = len(lines)
    if n < min_block_lines + 2:
        return text

    use_hash = _detect_hash_comments(lines) if hash_comments is None else hash_comments
    out: list[str] = []
    i = 0
    changed = False
    while i < n:
        ln = lines[i]
        stripped = ln.lstrip()
        indent = ln[: len(ln) - len(stripped)]

        if use_hash:
            doc_body = (
                stripped[1:]
                if len(stripped) >= 4 and stripped[0] in ("r", "u", "f", "R", "U", "F")
                else stripped
            )
            if doc_body.startswith(('"""', "'''")):
                delim = doc_body[:3]
                rest = doc_body[3:]
                if delim not in rest:
                    j = i + 1
                    while j < n and delim not in lines[j]:
                        j += 1
                    if j < n and (j - i + 1) >= min_block_lines:
                        summary = rest.strip()
                        if not summary:
                            for k in range(i + 1, j + 1):
                                cand = lines[k].strip().rstrip("\"'").strip()
                                if cand:
                                    summary = cand
                                    break
                        ls_b = line_start + i
                        le_b = line_start + j
                        omitted = j - i + 1
                        sum_part = f" {summary[:72]}" if summary else ""
                        out.append(
                            f"{indent}# ... doc L{ls_b}-L{le_b} ({omitted} lines):{sum_part} ..."
                        )
                        i = j + 1
                        changed = True
                        continue

        if stripped.startswith("/*") and "*/" not in stripped[2:]:
            j = i + 1
            while j < n and "*/" not in lines[j]:
                j += 1
            if j < n and (j - i + 1) >= min_block_lines:
                summary = ""
                for k in range(i, min(j + 1, i + 6)):
                    cand = lines[k].strip().lstrip("/*").rstrip("*/").strip()
                    if cand:
                        summary = cand
                        break
                ls_b = line_start + i
                le_b = line_start + j
                omitted = j - i + 1
                sum_part = f" {summary[:72]}" if summary else ""
                out.append(
                    f"{indent}/* ... doc L{ls_b}-L{le_b} ({omitted} lines):{sum_part} */"
                )
                i = j + 1
                changed = True
                continue

        c_pref = ""
        if stripped.startswith("///"):
            c_pref = "///"
        elif stripped.startswith("//!"):
            c_pref = "//!"
        elif stripped.startswith("//"):
            c_pref = "//"
        elif use_hash and stripped.startswith("#") and not stripped.startswith(("#[", "#include")):
            c_pref = "#"
        if c_pref:
            j = i + 1
            while j < n:
                sj = lines[j].lstrip()
                if (
                    c_pref == "#" and sj.startswith("#") and not sj.startswith(("#[", "#include"))
                ) or (c_pref.startswith("//") and sj.startswith("//")):
                    j += 1
                else:
                    break
            if (j - i) >= min_block_lines:
                summary = ""
                for k in range(i, min(j, i + 4)):
                    cand = lines[k].lstrip()
                    cand = cand.lstrip("#").strip() if c_pref == "#" else cand.lstrip("/!").strip()
                    if cand:
                        summary = cand
                        break
                ls_b = line_start + i
                le_b = line_start + j - 1
                omitted = j - i
                sum_part = f" {summary[:72]}" if summary else ""
                out.append(
                    f"{indent}{c_pref} ... doc L{ls_b}-L{le_b} ({omitted} lines):{sum_part}"
                )
                i = j
                changed = True
                continue

        if _IMPORT_LINE_RE.match(stripped):
            j = i + 1
            in_go_grp = stripped.startswith("import (") and ")" not in stripped
            while j < n:
                sj = lines[j].strip()
                if in_go_grp:
                    j += 1
                    if sj.startswith(")"):
                        in_go_grp = False
                    continue
                if _IMPORT_LINE_RE.match(sj):
                    if sj.startswith("import (") and ")" not in sj:
                        in_go_grp = True
                    j += 1
                else:
                    break
            if (j - i) > 5:
                ls_b = line_start + i
                le_b = line_start + j - 1
                ipref = "#" if use_hash else "//"
                out.append(ln)
                out.append(
                    f"{indent}{ipref} ... [imports L{ls_b + 1}-L{le_b} ({j - i - 1} lines)]"
                )
                i = j
                changed = True
                continue

        out.append(ln)
        i += 1

    return "\n".join(out) if changed else text


__all__ = [
    "EvidenceSpan",
    "ExcerptSpan",
    "clip_lines_preserving_boundaries",
    "clip_text_unicode_safe",
    "compact_verbose_docstrings",
    "compress_long_span",
    "count_exact_lines",
    "dedupe_evidence_spans",
    "fold_oversized_function",
    "merge_and_dedupe_spans",
]
