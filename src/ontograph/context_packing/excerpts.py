"""Safe, deduplicated, Unicode-preserving, secret-redacted source excerpt helpers (Phase 4D)."""

from __future__ import annotations

from dataclasses import dataclass

from ontograph.inputs.security import redact_production_text


@dataclass(frozen=True)
class ExcerptSpan:
    """Bounded repo-relative source span preserving indentation and redaction state."""

    path: str
    line_start: int
    line_end: int
    text: str
    language: str = ""
    redacted: bool = False


def clip_text_unicode_safe(text: str, max_utf8_bytes: int) -> tuple[str, bool]:
    """Clip text cleanly on line boundaries (or valid UTF-8 boundary), never cutting code points.

    Returns `(clipped_text, was_clipped)`.
    """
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
        return "".join(kept).rstrip("\r\n"), True

    # Single line exceeds max_utf8_bytes: cut safely on UTF-8 byte boundary (no broken char).
    safe_bytes = raw[:max_utf8_bytes]
    while safe_bytes:
        try:
            return safe_bytes.decode("utf-8", errors="strict"), True
        except UnicodeDecodeError:
            safe_bytes = safe_bytes[:-1]
    return "", True


def merge_and_dedupe_spans(spans: list[ExcerptSpan]) -> list[ExcerptSpan]:
    """Deduplicate identical/overlapping spans per path while preserving code semantics."""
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
                # Overlapping or immediately adjacent range on same file: combine cleanly.
                if nxt.line_end <= cur.line_end:
                    # Fully contained inside `cur`.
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


__all__ = ["ExcerptSpan", "clip_text_unicode_safe", "merge_and_dedupe_spans"]
