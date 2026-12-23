from __future__ import annotations

import hashlib
import re
import threading
import time
from bisect import bisect_left, bisect_right
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from ontograph.context_packing.excerpts import clip_text_unicode_safe
from ontograph.graph.ontology import NodeKind
from ontograph.inputs.security import redact_production_text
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


def _strip_inline_comment(line: str, *, hash_comments: bool) -> str:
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

    def render(
        self,
        cap: int,
        *,
        expand_short_lines: int = 12,
        expand_short_bytes: int = 480,
    ) -> tuple[int, int, str, bool, bool, bool]:
        start, end = self.start, self.end
        lines = self.lines
        if (
            len(lines) <= expand_short_lines
            and len("\n".join(lines).encode()) <= min(expand_short_bytes, cap)
        ):
            start, end = 1, len(lines)
        if sum(len(s.encode()) + 1 for s in lines[start - 1 : end]) - 1 > cap:
            start = end = self.focus
            remaining = cap - len(lines[start - 1].encode())
            while remaining > 0 and (start > self.start or end < self.end):
                before = start > self.start and (
                    end == self.end or self.focus - start <= end - self.focus
                )
                cost = 1 + len(lines[start - 2 if before else end].encode())
                if cost > remaining:
                    break
                remaining -= cost
                start -= int(before)
                end += int(not before)
        safe, red, _ = redact_production_text("\n".join(lines[start - 1 : end]))
        text, cut = clip_text_unicode_safe(safe, cap)
        last = start + max(0, len(text.splitlines()) - 1)
        whole = start == 1 and last == len(lines) and not cut
        complete = whole or bool(self.name and not cut and start == self.start and last == self.end)
        return start, last, text, bool(red), complete, whole


def select_spans(
    snap: Any,
    paths: list[str],
    terms: set[str],
    frames: dict[str, int],
    *,
    identifiers: set[str] | None = None,
    deadline: float | None = None,
    metrics: dict[str, int] | None = None,
    ranks: dict[str, int] | None = None,
    fallback_paths: set[str] | None = None,
    recovery_prefixes: tuple[str, ...] = (),
) -> list[Selection]:
    if not paths:
        return []
    variants = {
        v.lower(): t for t in sorted(terms)[:64] for v in expand_query_morph_variants(t)
    }
    names = identifiers or set()

    def matches(value: str) -> set[str]:
        lowered = value.lower()
        if not any(v in lowered for v in variants):
            return set()
        return {variants[t.lower()] for t in tokenize_query_terms(value) if t.lower() in variants}

    vocabulary = sorted(set(variants.values()))
    bits = {v: 1 << i for i, v in enumerate(vocabulary)}
    scope = hashlib.sha256(repr((snap.cache_dir, snap.snapshot_id, variants)).encode()).digest()
    marks = ",".join("?" for _ in paths)
    files = snap.conn.execute(f"SELECT path,size FROM files WHERE path IN ({marks})", paths)
    sizes = dict(files)
    results: list[Selection] = []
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
        hash_comments = path.lower().endswith(_HASH_COMMENT_SUFFIXES)
        if cached and cached[0] > time.monotonic():
            hits = dict(cached[1])
            if metrics is not None:
                metrics["hits"] = metrics.get("hits", 0) + 1
        else:
            for i, line in enumerate(lines, 1):
                if i % 256 == 0 and deadline is not None and time.perf_counter() >= deadline:
                    return sorted(results, key=lambda r: -r.score)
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
            "SELECT n.short_name,n.qualname,n.line_start,n.line_end FROM files f "
            "JOIN nodes n ON n.file_id=f.file_id WHERE f.path=? AND +n.kind=? "
            "ORDER BY (? BETWEEN n.line_start AND n.line_end) DESC, "
            f"(n.qualname IN ({placeholders}) OR n.short_name IN ({placeholders})) DESC, "
            "(? BETWEEN n.line_start AND n.line_end) DESC,n.line_start LIMIT 512",
            [path, int(NodeKind.SYMBOL), frame, *exact, *exact, focus],
        ).fetchall()
        if metrics is not None:
            metrics["rows"] = metrics.get("rows", 0) + len(rows)
            metrics["bytes"] = metrics.get("bytes", 0) + sizes[path]
        best = None
        file_score = 2 * len(matches(path.rsplit("/", 1)[-1])) + 1 / (ranks or {}).get(path, rank)
        if is_test_path(path) or is_doc_path(path) or is_vendor_or_example_path(path):
            file_score -= 3
        for short, qual, start, end in rows:
            if not 1 <= start <= end <= len(lines):
                continue
            direct = qual in names or short in names
            contains = start <= frame <= end
            if frame and not contains and not direct:
                continue
            keys = positions[bisect_left(positions, start) : bisect_right(positions, end)]
            fields = matches(short or "")
            if not (contains or direct or fields or keys):
                continue
            body = 0
            for line_number in keys:
                body |= hits[line_number]
            score = (
                file_score
                + 5 * len(fields)
                + 4 * (short.lower() in variants)
                + body.bit_count()
                + 100 * direct
                + 200 * contains
            )
            if "<anon" in short or (contains and end - start < 3 and not direct):
                score -= 8
            anchor = (
                frame if contains else max(keys, key=lambda i: hits[i].bit_count(), default=start)
            )
            choice = Selection(path, start, end, anchor, qual, score, lines, direct or contains)
            if best is None or (score, start - end) > (best.score, best.start - best.end):
                best = choice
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
                    path, blk_s, blk_e, pref_focus, "", file_score, lines, False
                )
        if best is None and fallback_paths and path in fallback_paths:
            best = Selection(
                path, 1, min(len(lines), 25), 1, "", file_score - 0.5, lines, False
            )
        if best:
            results.append(best)
    return sorted(results, key=lambda r: -r.score)


def query_identifiers(text: str) -> set[str]:
    return set(re.findall(r"\b[A-Za-z_$][\w$]*(?:\.[\w$]+)+\b", text))
