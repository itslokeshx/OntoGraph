from __future__ import annotations

import re
from dataclasses import dataclass

from ontograph.inputs.security import redact_production_text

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
        _, _, clipped, _, _, inc = clip_lines_preserving_boundaries(
            f_lines, 1, len(f_lines), cap_bytes, focus=1
        )
        if clipped and not inc and ("... folded L" in clipped):
            return ls, le, clipped, red_any, True
    return ls, le, "", red_any, False


def compact_verbose_docstrings(
    text: str,
    line_start: int = 1,
    *,
    hash_comments: bool = False,
    min_block_lines: int = 6,
) -> str:
    """Collapse verbose multi-line docstrings/block comments, keeping code & line numbers."""
    if not text or min_block_lines < 4:
        return text
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    n = len(lines)
    if n < min_block_lines + 4:
        return text

    out: list[str] = []
    i = 0
    changed = False
    while i < n:
        ln = lines[i]
        stripped = ln.lstrip()
        indent = ln[: len(ln) - len(stripped)]

        if hash_comments and (stripped.startswith('"""') or stripped.startswith("'''")):
            delim = stripped[:3]
            rest = stripped[3:]
            if delim not in rest:
                j = i + 1
                while j < n and delim not in lines[j]:
                    j += 1
                if j < n and (j - i + 1) >= min_block_lines:
                    summary = rest.strip()
                    if not summary and i + 1 < j:
                        summary = lines[i + 1].strip()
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

        if not hash_comments and stripped.startswith("/*") and "*/" not in stripped[2:]:
            j = i + 1
            while j < n and "*/" not in lines[j]:
                j += 1
            if j < n and (j - i + 1) >= min_block_lines:
                summary = ""
                for k in range(i, min(j + 1, i + 4)):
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

        out.append(ln)
        i += 1

    return "\n".join(out) if changed else text


__all__ = [
    "EvidenceSpan",
    "ExcerptSpan",
    "clip_lines_preserving_boundaries",
    "clip_text_unicode_safe",
    "compact_verbose_docstrings",
    "count_exact_lines",
    "fold_oversized_function",
    "merge_and_dedupe_spans",
]
