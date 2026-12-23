from __future__ import annotations

from dataclasses import dataclass

from ontograph.inputs.security import redact_production_text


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


__all__ = [
    "EvidenceSpan",
    "ExcerptSpan",
    "clip_lines_preserving_boundaries",
    "clip_text_unicode_safe",
    "count_exact_lines",
    "merge_and_dedupe_spans",
]
