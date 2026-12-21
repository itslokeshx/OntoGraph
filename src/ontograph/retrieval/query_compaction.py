"""Deterministic, label-free query compaction shared by offline prep and production inference.

Compacts oversized bug reports (>16,384 characters) without LLMs, embeddings, or
ground-truth hints while preserving:
  - Opening problem summary and closing evidence/conclusion.
  - Expected vs actual behavior / reproduction sections.
  - Error messages, exception types, HTTP/TS error codes, and failing tests.
  - Stack trace frames and source file references.
  - Code identifiers (backticked symbols, qualified names, camelCase/snake_case).
  - Deduplicated repeated log lines with explicit repeat counts.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from ontograph.retrieval.diagnostics import (
    _ERR_CODE_RE,
    _FAIL_TEST_RE,
    _HTTP_LINE_RE,
    _ISO_TS_RE,
    _JS_FRAME_RE,
    _NUM_RE,
    _PY_FRAME_RE,
    _QUAL_SYM_RE,
    _TS_DIAG_RE,
    _UUID_RE,
)

MAX_QUERY_TEXT_CHARS = 16384

_HEADER_BEHAVIOR_RE = re.compile(
    r"(?i)(?:^#+\s*|\b)(expected|actual|reproduc|steps?\s+to|behavior|behaviour|"
    r"summary|problem|bug\s+description|root\s+cause|describe\s+the\s+bug|"
    r"environment|what\s+happened|instead|workaround|regression)\b"
)
_EXTRA_ERROR_RE = re.compile(
    r"(?i)\b(error|exception|traceback|panic|fatal|caused\s+by|assertionerror|"
    r"typeerror|referenceerror|valueerror|keyerror|runtimeerror|nil\s+pointer|"
    r"segmentation\s+fault|uncaught|unhandled|timeout|refused|denied|crash|"
    r"segfault|stack\s+overflow|nullpointerexception|oom)\b"
)
_EXTRA_FRAME_RE = re.compile(
    r"(?:^\s*at\s+|goroutine\s+\d+|"
    r"[A-Za-z0-9_./-]{1,240}\.(?:[cm]?[jt]sx?|py|go|rs|java|kt|php|rb|cs|cpp|c|h|vue|svelte|sql|css|scss|less|html)"
    r":\d{1,7})"
)
_FILE_REF_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\."
    r"(?:[cm]?[jt]sx?|py|go|rs|java|kt|php|rb|cs|cpp|cc|hpp|c|h|vue|svelte|sql|css|scss|less|html|json|yaml|yml|toml|xml)"
    r"(?![A-Za-z0-9])"
    r"|"
    r"\b[A-Za-z0-9_-]{2,80}\."
    r"(?:[cm]?[jt]sx?|py|go|rs|java|kt|php|rb|cs|cpp|hpp|vue|svelte|sql|css|scss|less|html)\b"
)
_BACKTICK_RE = re.compile(r"`[^`\r\n]{2,120}`")
_IDENT_RE = re.compile(
    r"\b(?:[a-z]+[A-Z][A-Za-z0-9]*|[a-z]+_[a-z0-9_]{2,}|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)\b"
)
_WS_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class QueryCompactionResult:
    """Deterministic compaction output with provenance and preservation statistics."""

    text: str
    was_compacted: bool
    original_chars: int
    compacted_chars: int
    original_sha256: str
    compacted_sha256: str
    original_lines: int
    deduped_lines: int
    omitted_lines: int
    preserved_head_chars: int
    preserved_tail_chars: int
    preserved_error_lines: int
    preserved_frame_lines: int
    preserved_file_ref_lines: int

    def to_dict(self) -> dict[str, int | bool | str]:
        return {
            "was_compacted": self.was_compacted,
            "original_chars": self.original_chars,
            "compacted_chars": self.compacted_chars,
            "original_sha256": self.original_sha256,
            "compacted_sha256": self.compacted_sha256,
            "original_lines": self.original_lines,
            "deduped_lines": self.deduped_lines,
            "omitted_lines": self.omitted_lines,
            "preserved_head_chars": self.preserved_head_chars,
            "preserved_tail_chars": self.preserved_tail_chars,
            "preserved_error_lines": self.preserved_error_lines,
            "preserved_frame_lines": self.preserved_frame_lines,
            "preserved_file_ref_lines": self.preserved_file_ref_lines,
        }


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _normalize_line_template(line: str) -> str:
    s = line.strip()
    if not s:
        return ""
    s = _ISO_TS_RE.sub("<TS>", s)
    s = _UUID_RE.sub("<UUID>", s)
    s = _NUM_RE.sub("<N>", s)
    s = _WS_RE.sub(" ", s)
    return s.lower()


def _deduplicate_lines(raw_lines: list[str]) -> tuple[list[str], int]:
    """Collapse repeated exact/templated log lines while keeping first occurrence and last count."""
    if not raw_lines:
        return [], 0

    out: list[str] = []
    seen_counts: dict[str, int] = {}
    deduped = 0
    prev_tpl: str | None = None
    run_count = 0

    def _flush_run() -> None:
        nonlocal run_count
        if run_count > 1:
            out.append(f"... [previous line repeated {run_count - 1} more times]")
        run_count = 0

    for raw in raw_lines:
        line = raw.rstrip("\r")
        tpl = _normalize_line_template(line)
        if not tpl:
            _flush_run()
            prev_tpl = ""
            # Collapse consecutive blank lines to at most one.
            if out and out[-1] == "":
                deduped += 1
            else:
                out.append("")
            continue

        if tpl == prev_tpl:
            run_count += 1
            deduped += 1
            seen_counts[tpl] = seen_counts.get(tpl, 1) + 1
            continue

        _flush_run()
        prev_tpl = tpl
        run_count = 1

        prev_n = seen_counts.get(tpl, 0)
        seen_counts[tpl] = prev_n + 1
        # Allow each distinct non-empty template at most twice globally (first + second context).
        if prev_n >= 2 and len(tpl) >= 12:
            deduped += 1
            if prev_n == 2:
                out.append(f"... [repeated log template omitted: {tpl[:80]}]")
            continue
        out.append(line)

    _flush_run()
    return out, deduped


def _clip_single_line(line: str, max_len: int) -> str:
    if len(line) <= max_len:
        return line
    if max_len <= 16:
        return line[:max_len]
    # Preserve both head and tail of a single oversized line.
    marker = " ... [line clipped] ... "
    avail = max_len - len(marker)
    if avail <= 2:
        return line[:max_len]
    head_n = int(avail * 0.65)
    tail_n = avail - head_n
    return f"{line[:head_n]}{marker}{line[-tail_n:]}"


def _classify_line(line: str) -> tuple[int, bool, bool, bool]:
    """Return (priority_score, is_error, is_frame, is_file_ref) strictly from text signals."""
    stripped = line.strip()
    if not stripped:
        return (0, False, False, False)

    is_frame = bool(
        _PY_FRAME_RE.search(stripped)
        or _JS_FRAME_RE.search(stripped)
        or _TS_DIAG_RE.search(stripped)
        or _EXTRA_FRAME_RE.search(stripped)
    )
    is_error = bool(
        _ERR_CODE_RE.search(stripped)
        or _FAIL_TEST_RE.search(stripped)
        or _EXTRA_ERROR_RE.search(stripped)
    )
    is_file_ref = bool(_FILE_REF_RE.search(stripped))
    is_header = bool(_HEADER_BEHAVIOR_RE.search(stripped))
    has_http = bool(_HTTP_LINE_RE.search(stripped))
    has_code_id = bool(
        _BACKTICK_RE.search(stripped)
        or _QUAL_SYM_RE.search(stripped)
        or _IDENT_RE.search(stripped)
    )

    score = 0
    if is_header:
        score += 120
    if is_error:
        score += 100
    if is_frame:
        score += 95
    if has_http:
        score += 75
    if is_file_ref:
        score += 60
    if has_code_id:
        score += 25
    # Prefer concise informative lines over giant raw dumps when scores tie.
    if len(stripped) <= 240:
        score += 10
    elif len(stripped) > 1000:
        score -= 20
    return (score, is_error, is_frame, is_file_ref)


def compact_query_text(
    raw_text: str,
    *,
    max_chars: int = MAX_QUERY_TEXT_CHARS,
    head_reserve: int = 3500,
    tail_reserve: int = 2500,
) -> QueryCompactionResult:
    """Deterministically compact query text to `<= max_chars` without gold/LLM/embeddings."""
    orig_chars = len(raw_text)
    orig_sha = _sha256_text(raw_text)
    raw_lines = raw_text.split("\n")

    if orig_chars <= max_chars:
        return QueryCompactionResult(
            text=raw_text,
            was_compacted=False,
            original_chars=orig_chars,
            compacted_chars=orig_chars,
            original_sha256=orig_sha,
            compacted_sha256=orig_sha,
            original_lines=len(raw_lines),
            deduped_lines=0,
            omitted_lines=0,
            preserved_head_chars=orig_chars,
            preserved_tail_chars=0,
            preserved_error_lines=0,
            preserved_frame_lines=0,
            preserved_file_ref_lines=0,
        )

    dedup_lines, deduped_count = _deduplicate_lines(raw_lines)
    # Fast path: deduplication alone fit inside max_chars.
    joined_dedup = "\n".join(dedup_lines)
    if len(joined_dedup) <= max_chars:
        err_c = frame_c = file_c = 0
        for ln in dedup_lines:
            _sc, ie, ifr, ifi = _classify_line(ln)
            err_c += int(ie)
            frame_c += int(ifr)
            file_c += int(ifi)
        return QueryCompactionResult(
            text=joined_dedup,
            was_compacted=True,
            original_chars=orig_chars,
            compacted_chars=len(joined_dedup),
            original_sha256=orig_sha,
            compacted_sha256=_sha256_text(joined_dedup),
            original_lines=len(raw_lines),
            deduped_lines=deduped_count,
            omitted_lines=0,
            preserved_head_chars=min(len(joined_dedup), head_reserve),
            preserved_tail_chars=min(len(joined_dedup), tail_reserve),
            preserved_error_lines=err_c,
            preserved_frame_lines=frame_c,
            preserved_file_ref_lines=file_c,
        )

    # Cap per-line length cleanly so one giant minified blob cannot starve other evidence.
    per_line_cap = max(512, min(2000, max_chars // 4))
    clipped_lines = [_clip_single_line(ln, per_line_cap) for ln in dedup_lines]
    n = len(clipped_lines)

    # Reserve head lines and tail lines first (leaving room for omission markers).
    selected: set[int] = set()
    used_chars = 0
    head_chars = 0
    tail_chars = 0
    eff_head = min(head_reserve, max_chars // 3)
    eff_tail = min(tail_reserve, max_chars // 4)
    marker_reserve = 512
    usable_budget = max(128, max_chars - marker_reserve)

    for idx in range(n):
        cost = len(clipped_lines[idx]) + 1
        if head_chars + cost > eff_head and selected:
            break
        if used_chars + cost > usable_budget:
            break
        selected.add(idx)
        head_chars += cost
        used_chars += cost

    for idx in range(n - 1, -1, -1):
        if idx in selected:
            break
        cost = len(clipped_lines[idx]) + 1
        if tail_chars + cost > eff_tail and tail_chars > 0:
            break
        if used_chars + cost > usable_budget:
            break
        selected.add(idx)
        tail_chars += cost
        used_chars += cost

    # Rank remaining middle lines strictly by diagnostic priority (ties broken deterministically).
    scored_mid: list[tuple[int, int, bool, bool, bool]] = []
    line_flags: dict[int, tuple[bool, bool, bool]] = {}
    for idx, ln in enumerate(clipped_lines):
        sc, ie, ifr, ifi = _classify_line(ln)
        line_flags[idx] = (ie, ifr, ifi)
        if idx not in selected:
            scored_mid.append((-sc, idx, ie, ifr, ifi))

    scored_mid.sort(key=lambda t: (t[0], t[1]))
    for _neg_sc, idx, _ie, _ifr, _ifi in scored_mid:
        cost = len(clipped_lines[idx]) + 1
        if cost <= 1:
            continue
        if used_chars + cost > usable_budget:
            continue
        selected.add(idx)
        used_chars += cost

    # Assemble in original chronological order with omission markers between gaps.
    ordered_idx = sorted(selected)
    assembled: list[str] = []
    prev_idx = -1
    for idx in ordered_idx:
        if prev_idx >= 0 and idx > prev_idx + 1:
            omitted_gap = idx - prev_idx - 1
            assembled.append(f"[... {omitted_gap} lines omitted ...]")
        assembled.append(clipped_lines[idx])
        prev_idx = idx
    if prev_idx < n - 1:
        assembled.append(f"[... {n - 1 - prev_idx} trailing lines omitted ...]")

    final_text = "\n".join(assembled)
    if len(final_text) > max_chars:
        final_text = _clip_single_line(final_text, max_chars)

    err_c = sum(1 for idx in ordered_idx if line_flags[idx][0])
    frame_c = sum(1 for idx in ordered_idx if line_flags[idx][1])
    file_c = sum(1 for idx in ordered_idx if line_flags[idx][2])
    omitted_total = max(0, n - len(selected))

    return QueryCompactionResult(
        text=final_text,
        was_compacted=True,
        original_chars=orig_chars,
        compacted_chars=len(final_text),
        original_sha256=orig_sha,
        compacted_sha256=_sha256_text(final_text),
        original_lines=len(raw_lines),
        deduped_lines=deduped_count,
        omitted_lines=omitted_total,
        preserved_head_chars=head_chars,
        preserved_tail_chars=tail_chars,
        preserved_error_lines=err_c,
        preserved_frame_lines=frame_c,
        preserved_file_ref_lines=file_c,
    )
