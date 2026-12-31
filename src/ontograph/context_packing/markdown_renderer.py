from __future__ import annotations

import hashlib
from pathlib import PurePosixPath
from typing import Any

from ontograph.context_packing.contracts import verify_edit_ready_span
from ontograph.context_packing.excerpts import (
    clip_text_unicode_safe,
    compact_verbose_docstrings,
    count_exact_lines,
)
from ontograph.retrieval.lexical import is_test_path


def format_edit_ready_lines(
    text: str,
    start_line: int = 1,
    *,
    include_hash: bool = False,
) -> str:
    """Format verbatim lines with 1-based line numbers (and optional 3-char visual tag)."""
    if not text:
        return text
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not lines:
        return text
    width = len(str(start_line + len(lines) - 1))
    out: list[str] = []
    for offset, ln in enumerate(lines):
        lno = start_line + offset
        if include_hash:
            h3 = hashlib.blake2b(ln.encode("utf-8", "replace"), digest_size=2).hexdigest()[:3]
            out.append(f"{lno:>{width}}:{h3}| {ln}")
        else:
            out.append(f"{lno:>{width}}| {ln}")
    return "\n".join(out)

_EXT_LANG: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "ts",
    ".tsx": "tsx",
    ".js": "js",
    ".jsx": "jsx",
    ".mjs": "js",
    ".cjs": "js",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".kt": "kotlin",
    ".cs": "csharp",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".c": "c",
    ".h": "c",
    ".hpp": "cpp",
    ".rb": "ruby",
    ".php": "php",
    ".swift": "swift",
    ".dart": "dart",
    ".sql": "sql",
    ".sh": "bash",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".md": "md",
}


def _lang_for_path(path: str) -> str:
    suf = PurePosixPath(path.lower()).suffix
    return _EXT_LANG.get(suf, "")


def _resolve_path(paths: list[str], idx: Any) -> str:
    if isinstance(idx, int) and 0 <= idx < len(paths):
        return str(paths[idx])
    return str(idx or "")


def _code_fence(text: str, lang: str) -> list[str]:
    max_run = 0
    cur = 0
    for ch in text:
        if ch == "`":
            cur += 1
            if cur > max_run:
                max_run = cur
        else:
            cur = 0
    fence = "`" * max(3, max_run + 1)
    return [f"{fence}{lang}", text, fence]


MAX_INLINE_MARKDOWN_BYTES = 9_800


def _fence_prefix_run(line: str) -> tuple[int, str]:
    stripped = line.lstrip()
    if not stripped.startswith("```"):
        return 0, ""
    n = 0
    while n < len(stripped) and stripped[n] == "`":
        n += 1
    return n, stripped[n:].strip()


def clamp_inline_markdown(
    text: str,
    max_bytes: int = MAX_INLINE_MARKDOWN_BYTES,
    *,
    handle: str | None = None,
) -> str:
    """Guarantee valid UTF-8 Markdown <= max_bytes with balanced code fences."""
    if max_bytes <= 0:
        return ""
    if len(text.encode("utf-8", "replace")) <= max_bytes:
        return text
    footer = (
        f"... [truncated; use expand_context(handle={handle!r})]"
        if handle
        else "... [truncated; use expand_context(handle=...)]"
    )
    footer_b = len(footer.encode("utf-8"))
    if footer_b >= max_bytes:
        clipped, _ = clip_text_unicode_safe(footer, max_bytes)
        return clipped

    lines = text.splitlines()
    kept: list[str] = []
    used = 0
    open_fence_len = 0
    for ln in lines:
        ln_b = len(ln.encode("utf-8", "replace"))
        sep_b = 1 if kept else 0
        run_n, info = _fence_prefix_run(ln)
        next_open = open_fence_len
        if run_n >= 3:
            if open_fence_len == 0:
                next_open = run_n
            elif run_n >= open_fence_len and not info:
                next_open = 0
        close_b = (1 + next_open) if next_open > 0 else 0
        tail_b = close_b + 1 + footer_b
        if used + sep_b + ln_b + tail_b <= max_bytes:
            kept.append(ln)
            used += sep_b + ln_b
            open_fence_len = next_open
        else:
            break

    if not kept and lines:
        avail = max_bytes - 1 - footer_b
        if avail > 0:
            first_clip, _ = clip_text_unicode_safe(lines[0], avail)
            if first_clip:
                kept.append(first_clip)
                run_n, _info = _fence_prefix_run(first_clip)
                if run_n >= 3:
                    open_fence_len = run_n
                    first_len = len(first_clip.encode("utf-8"))
                    if first_len + 1 + open_fence_len + 1 + footer_b > max_bytes:
                        kept.clear()
                        open_fence_len = 0

    if open_fence_len > 0:
        kept.append("`" * open_fence_len)
    kept.append(footer)
    out = "\n".join(kept)
    if len(out.encode("utf-8", "replace")) > max_bytes:
        clipped, _ = clip_text_unicode_safe(out, max_bytes)
        return clipped
    return out


def _drop_item_body(it: dict[str, Any]) -> None:
    for k_drop in (
        "ex",
        "spans",
        "complete",
        "whole",
        "ls",
        "le",
        "folded",
        "partial",
        "compacted",
        "red",
    ):
        it.pop(k_drop, None)


def _effective_md_cap(doc: dict[str, Any], max_bytes: int | None) -> int:
    cap = MAX_INLINE_MARKDOWN_BYTES
    if isinstance(max_bytes, int) and max_bytes > 0:
        cap = min(cap, max_bytes)
    else:
        tok = doc.get("tok")
        if isinstance(tok, dict) and isinstance(tok.get("cap"), int) and tok["cap"] > 0:
            cap = min(cap, int(tok["cap"]))
    return max(128, cap)


def _mark_trimmed(trimmed: dict[str, Any], reason: str) -> None:
    trimmed["trunc"] = True
    lim = list(trimmed.get("lim", ())) if isinstance(trimmed.get("lim"), list) else []
    tag = f"budget_trimmed:{reason}"
    if tag not in lim:
        lim.append(tag)
        trimmed["lim"] = lim[:4]


def cap_bug_markdown_doc(
    doc: dict[str, Any],
    *,
    omit_tests: bool = False,
    edit_ready: bool = False,
    line_numbers: bool = False,
    max_bytes: int | None = None,
) -> tuple[dict[str, Any], str]:
    """Trim bug_localization doc so rendered Markdown <= cap; return (actual_doc, text)."""
    eff_cap = _effective_md_cap(doc, max_bytes)

    def _render(d: dict[str, Any]) -> str:
        return _render_bug_localization_raw(
            d,
            omit_tests=omit_tests,
            edit_ready=edit_ready,
            line_numbers=line_numbers,
        )

    rendered = _render(doc)
    if len(rendered.encode("utf-8", "replace")) <= eff_cap:
        return doc, rendered
    trimmed = dict(doc)
    items = [dict(it) for it in doc.get("items", ()) if isinstance(it, dict)]
    trimmed["items"] = items

    # Pass 0: progressively trim verbose continuation labels and optional ## Impact footer
    if isinstance(trimmed.get("cont_meta"), list) and len(trimmed["cont_meta"]) > 3:
        trimmed["cont_meta"] = trimmed["cont_meta"][:3]
        _mark_trimmed(trimmed, "cont_labels")
        cand = _render(trimmed)
        if len(cand.encode("utf-8", "replace")) <= eff_cap:
            return trimmed, cand
    if trimmed.get("impact"):
        trimmed.pop("impact", None)
        _mark_trimmed(trimmed, "impact")
        cand = _render(trimmed)
        if len(cand.encode("utf-8", "replace")) <= eff_cap:
            return trimmed, cand
    if trimmed.get("cont_meta"):
        trimmed.pop("cont_meta", None)
        _mark_trimmed(trimmed, "cont_labels")
        cand = _render(trimmed)
        if len(cand.encode("utf-8", "replace")) <= eff_cap:
            return trimmed, cand

    # Pass 1: drop verbose file skeleton if needed
    if trimmed.get("outline"):
        trimmed["outline"] = trimmed["outline"][:4]
        _mark_trimmed(trimmed, "outline")
        cand = _render(trimmed)
        if len(cand.encode("utf-8", "replace")) <= eff_cap:
            return trimmed, cand
        trimmed["outline"] = []
        cand = _render(trimmed)
        if len(cand.encode("utf-8", "replace")) <= eff_cap:
            return trimmed, cand

    # Pass 1.5: drop folded secondary spans across all items BEFORE dropping complete
    # cross-file bodies (#2/#3) so coverage-critical target files are preserved first.
    dropped_folded_sp = False
    for it in reversed(items):
        spans = it.get("spans")
        if isinstance(spans, list) and any(isinstance(s, dict) and s.get("folded") for s in spans):
            it["spans"] = [s for s in spans if not (isinstance(s, dict) and s.get("folded"))]
            dropped_folded_sp = True
    if dropped_folded_sp:
        _mark_trimmed(trimmed, "folded_subspans")
        cand = _render(trimmed)
        if len(cand.encode("utf-8", "replace")) <= eff_cap:
            return trimmed, cand

    # Pass 1.6: if >= 2 files carry complete bodies, trim trailing sub-spans beyond the first
    # sub-span on primary (#1) before dropping a complete #2/#3 cross-file body.
    if sum(1 for it in items if it.get("ex")) >= 2:
        trimmed_prim_extra = False
        for it in items:
            if not it.get("primary"):
                continue
            spans = it.get("spans")
            while isinstance(spans, list) and len(spans) > 1:
                it["spans"] = list(spans[:-1])
                spans = it["spans"]
                trimmed_prim_extra = True
                _mark_trimmed(trimmed, "primary_extra_subspans")
                cand = _render(trimmed)
                if len(cand.encode("utf-8", "replace")) <= eff_cap:
                    return trimmed, cand
        if trimmed_prim_extra:
            cand = _render(trimmed)
            if len(cand.encode("utf-8", "replace")) <= eff_cap:
                return trimmed, cand

    # Pass 1.7: drop optional ## Verification footer before dropping primary/secondary code
    if trimmed.get("ver"):
        trimmed.pop("ver", None)
        _mark_trimmed(trimmed, "verification")
        cand = _render(trimmed)
        if len(cand.encode("utf-8", "replace")) <= eff_cap:
            return trimmed, cand

    # Pass 1.8: trim excess graph links (keep top 2) before dropping any cross-file code body
    if isinstance(trimmed.get("edges"), list) and len(trimmed["edges"]) > 2:
        trimmed["edges"] = list(trimmed["edges"][:2])
        _mark_trimmed(trimmed, "edges")
        cand = _render(trimmed)
        if len(cand.encode("utf-8", "replace")) <= eff_cap:
            return trimmed, cand

    # Pass 2: drop lower-ranked non-primary file bodies (#3, #4, ...) first
    for idx in range(len(items) - 1, 1, -1):
        it = items[idx]
        if it.get("primary") or not it.get("ex"):
            continue
        _drop_item_body(it)
        _mark_trimmed(trimmed, "secondary_files")
        cand = _render(trimmed)
        if len(cand.encode("utf-8", "replace")) <= eff_cap:
            return trimmed, cand

    # Pass 2a: after dropping #3+ decoys, drop remaining secondary sub-spans on primary
    # before dropping a complete #1/#2 cross-file body.
    if sum(1 for it in items if it.get("ex")) >= 2:
        dropped_prim_sp = False
        for it in items:
            if not it.get("primary"):
                continue
            spans = it.get("spans")
            while isinstance(spans, list) and spans:
                it["spans"] = list(spans[:-1])
                spans = it["spans"]
                dropped_prim_sp = True
                _mark_trimmed(trimmed, "primary_subspans")
                cand = _render(trimmed)
                if len(cand.encode("utf-8", "replace")) <= eff_cap:
                    return trimmed, cand
        if dropped_prim_sp:
            cand = _render(trimmed)
            if len(cand.encode("utf-8", "replace")) <= eff_cap:
                return trimmed, cand

    # Pass 2b: trim secondary spans then body of remaining non-primary files (e.g. #2)
    for it in reversed(items):
        if it.get("primary"):
            continue
        spans = it.get("spans")
        while isinstance(spans, list) and spans:
            it["spans"] = list(spans[:-1])
            spans = it["spans"]
            _mark_trimmed(trimmed, "secondary_spans")
            cand = _render(trimmed)
            if len(cand.encode("utf-8", "replace")) <= eff_cap:
                return trimmed, cand
        if it.get("ex"):
            _drop_item_body(it)
            _mark_trimmed(trimmed, "secondary_files")
            cand = _render(trimmed)
            if len(cand.encode("utf-8", "replace")) <= eff_cap:
                return trimmed, cand

    # Pass 3: only now pop trailing secondary spans from primary (#1) file
    while True:
        popped = False
        for it in reversed(items):
            spans = it.get("spans")
            if isinstance(spans, list) and spans:
                it["spans"] = list(spans[:-1])
                popped = True
                break
        if not popped:
            break
        _mark_trimmed(trimmed, "primary_subspans")
        cand = _render(trimmed)
        if len(cand.encode("utf-8", "replace")) <= eff_cap:
            return trimmed, cand

    # Pass 4: clamp oversized primary excerpt safely to guarantee <= eff_cap
    for it in items:
        if it.get("ex"):
            it.pop("complete", None)
            it.pop("whole", None)
            it["partial"] = True
    _mark_trimmed(trimmed, "primary_clamped")
    cand = _render(trimmed)
    cont_list = trimmed.get("cont")
    cont_hint = str(cont_list[0]) if isinstance(cont_list, list) and cont_list else None
    return trimmed, clamp_inline_markdown(cand, eff_cap, handle=cont_hint)


def _render_bug_localization(
    doc: dict[str, Any],
    *,
    omit_tests: bool = False,
    edit_ready: bool = False,
    line_numbers: bool = False,
    max_bytes: int | None = None,
) -> str:
    _trimmed, rendered = cap_bug_markdown_doc(
        doc,
        omit_tests=omit_tests,
        edit_ready=edit_ready,
        line_numbers=line_numbers,
        max_bytes=max_bytes,
    )
    return rendered


def _render_impact_footer(
    doc: dict[str, Any], paths: list[str], *, omit_tests: bool = False
) -> list[str]:
    """Render compact <=4-line, <=500B ## Impact footer (up to 3 callers + up to 2 tests)."""
    imp = doc.get("impact")
    if not isinstance(imp, dict):
        return []
    raw_callers = imp.get("callers") or []
    raw_tests = [] if omit_tests else (imp.get("tests") or [])
    caller_parts: list[str] = []
    for entry in raw_callers[:3]:
        if isinstance(entry, list) and len(entry) >= 2:
            cp = _resolve_path(paths, entry[0])
            cln = int(entry[1] or 0)
            csym = str(entry[2]) if len(entry) >= 3 and entry[2] else ""
            if cp and cln > 0:
                caller_parts.append(f"{cp}:{cln} ({csym})" if csym else f"{cp}:{cln}")
    test_parts = [
        _resolve_path(paths, tp)
        for tp in raw_tests[:2]
        if _resolve_path(paths, tp)
    ]
    if not caller_parts and not test_parts:
        return []
    lines: list[str] = ["\n## Impact"]
    if caller_parts:
        c_line = f"Callers: {', '.join(caller_parts)}"
        if len(c_line.encode("utf-8", "replace")) > 320:
            c_line, _ = clip_text_unicode_safe(c_line, 320)
        lines.append(c_line)
    if test_parts:
        t_line = f"Tests: {', '.join(test_parts)}"
        if len(t_line.encode("utf-8", "replace")) > 160:
            t_line, _ = clip_text_unicode_safe(t_line, 160)
        lines.append(t_line)
    block = "\n".join(lines)
    if len(block.encode("utf-8", "replace")) > 500:
        clipped, _ = clip_text_unicode_safe(block, 500)
        return clipped.splitlines()
    return lines


def _render_bug_localization_raw(
    doc: dict[str, Any],
    *,
    omit_tests: bool = False,
    edit_ready: bool = False,
    line_numbers: bool = False,
) -> str:
    paths = [str(p) for p in doc.get("paths", ())]
    st = str(doc.get("st", "OK"))
    ranker = str(doc.get("ranker", ""))
    fresh = str(doc.get("fresh") or "verified")
    is_stale = fresh not in ("", "verified")
    snap_id = str(doc.get("snap") or "")
    items = [it for it in doc.get("items", ()) if isinstance(it, dict)]
    stale_hdr = f", STALE:{fresh}" if is_stale else ""
    out: list[str] = [f"# Bug Localization ({st}, {ranker}{stale_hdr})"]

    prim_it = next((it for it in items if it.get("primary") and it.get("ex")), None)
    if prim_it is None:
        prim_it = next((it for it in items if it.get("ex")), None)
    prim_complete_verified = bool(
        prim_it is not None
        and not is_stale
        and not prim_it.get("folded")
        and not prim_it.get("compacted")
        and not prim_it.get("partial")
        and not prim_it.get("red")
        and (prim_it.get("whole") or prim_it.get("complete"))
    )
    if prim_complete_verified:
        out.append(
            "> Verified code below; reuse delivered line ranges without re-reading."
        )
    elif prim_it is not None:
        out.append(
            "> Partial, compacted, redacted, or stale evidence below; "
            "expand missing lines via expand_context if needed to verify root cause "
            "or before editing."
        )

    if doc.get("errs"):
        errs = ", ".join(
            f"{e.get('t') or e.get('k') or 'err'}: {e.get('m', '')}"
            for e in doc["errs"]
            if isinstance(e, dict)
        )
        if errs:
            out.append(f"Errors: {errs}")
    if doc.get("frames"):
        frs = ", ".join(
            f"{_resolve_path(paths, f.get('p'))}:{f.get('ln', '')}"
            for f in doc["frames"]
            if isinstance(f, dict)
        )
        if frs:
            out.append(f"Frames: {frs}")

    if doc.get("already_in_ctx"):
        for ptr in doc["already_in_ctx"]:
            if isinstance(ptr, str) and ptr.strip():
                out.append(ptr.strip())

    unexpanded: list[str] = []
    for it in items:
        p = _resolve_path(paths, it.get("p"))
        rk = it.get("rk", "")
        ex = it.get("ex")
        if isinstance(ex, str) and ex:
            ls, le = int(it.get("ls") or 1), int(it.get("le") or 1)
            it_red = bool(it.get("red") or "[REDACTED" in ex)
            it_folded = bool(it.get("folded"))
            it_compacted = bool(it.get("compacted"))
            it_complete = bool(it.get("complete") or it.get("whole"))
            it_partial = bool(it.get("partial")) or not it_complete
            flags: list[str] = []
            if it.get("primary"):
                flags.append("PRIMARY")
            if it.get("whole") and not it_folded and not it_compacted and not it_partial:
                flags.append("COMPLETE FILE")
            elif it_complete and not it_folded and not it_compacted and not it_partial:
                flags.append("COMPLETE")
            elif it_folded:
                flags.append("FOLDED")
            elif it_compacted:
                flags.append("COMPACTED")
            elif it_partial:
                flags.append("PARTIAL")
            lang = _lang_for_path(p)
            is_hash = lang in ("python", "ruby", "bash")
            want_er_prim = bool(
                (edit_ready or doc.get("edit_ready"))
                and it.get("primary")
                and len(ex.encode("utf-8", "replace")) <= 4_200
            )
            verified_er = want_er_prim and verify_edit_ready_span(
                ex,
                ls,
                le,
                snapshot_id=snap_id,
                complete=it_complete,
                folded=it_folded,
                partial=it_partial,
                redacted=it_red,
                compacted=it_compacted,
                freshness=fresh,
            )
            allow_compact = (
                not verified_er
                and not it_folded
                and lang not in ("markdown", "json", "yaml", "toml", "text", "")
            )
            rendered_ex = (
                compact_verbose_docstrings(
                    ex, ls, hash_comments=is_hash, min_block_lines=4
                )
                if allow_compact
                else ex
            )
            did_compact = rendered_ex != ex
            if did_compact:
                it_compacted = True
                if "COMPLETE FILE" in flags:
                    flags = [f for f in flags if f != "COMPLETE FILE"] + ["COMPACTED"]
                elif "COMPLETE" in flags:
                    flags = [f for f in flags if f != "COMPLETE"] + ["COMPACTED"]
                elif "COMPACTED" not in flags:
                    flags.append("COMPACTED")
            if it_red:
                flags.append("REDACTED")
            if is_stale:
                flags.append("STALE")
            is_edit_ready_primary = verified_er and not did_compact
            if is_edit_ready_primary:
                flags.append("EDIT-READY")
            exact_rendered = (
                not it_folded
                and not it_compacted
                and count_exact_lines(rendered_ex) == (le - ls + 1)
            )
            if line_numbers and exact_rendered:
                rendered_ex = format_edit_ready_lines(rendered_ex, ls, include_hash=False)
            ftag = f" [{', '.join(flags)}]" if flags else ""
            out.append(f"\n## #{rk} {p}:{ls}-{le}{ftag}")
            out.extend(_code_fence(rendered_ex, lang))
            for sp in it.get("spans", ()):
                if not isinstance(sp, dict) or not sp.get("ex"):
                    continue
                sym = f" {sp['sym']}" if sp.get("sym") else ""
                sp_ls = int(sp.get("ls") or 1)
                sp_le = int(sp.get("le") or sp_ls)
                sp_raw = str(sp["ex"])
                sp_folded = bool(sp.get("folded"))
                sp_comp = bool(sp.get("compacted"))
                sp_red = bool(sp.get("red") or "[REDACTED" in sp_raw)
                sp_allow_c = (
                    not sp_folded
                    and lang not in ("markdown", "json", "yaml", "toml", "text", "")
                )
                sp_rendered = (
                    compact_verbose_docstrings(
                        sp_raw, sp_ls, hash_comments=is_hash, min_block_lines=4
                    )
                    if sp_allow_c
                    else sp_raw
                )
                sp_flags: list[str] = []
                if sp.get("complete") and sp_rendered == sp_raw and not sp_folded and not sp_comp:
                    sp_flags.append("COMPLETE")
                elif sp_rendered != sp_raw or sp_comp:
                    sp_flags.append("COMPACTED")
                elif sp_folded:
                    sp_flags.append("FOLDED")
                else:
                    sp_flags.append("PARTIAL")
                if sp_red:
                    sp_flags.append("REDACTED")
                if is_stale:
                    sp_flags.append("STALE")
                sflag = f" [{', '.join(sp_flags)}]"
                if (
                    line_numbers
                    and not sp_folded
                    and sp_rendered == sp_raw
                    and not sp_comp
                    and count_exact_lines(sp_rendered) == (sp_le - sp_ls + 1)
                ):
                    sp_rendered = format_edit_ready_lines(sp_rendered, sp_ls, include_hash=False)
                out.append(f"### {p}:{sp_ls}-{sp_le}{sym}{sflag}")
                out.extend(_code_fence(sp_rendered, lang))
        else:
            if not (omit_tests and is_test_path(p)):
                unexpanded.append(f"#{rk} {p}")

    if unexpanded:
        out.append("\n## Other Ranked Files")
        out.append(", ".join(unexpanded))

    if doc.get("edges"):
        out.append("\n## Links")
        for e in doc["edges"]:
            if isinstance(e, list) and len(e) >= 5:
                sp = _resolve_path(paths, e[1])
                dp = _resolve_path(paths, e[4])
                out.append(f"- {e[0]} ({sp}) -[{e[2]}]-> {e[3]} ({dp})")

    if doc.get("outline"):
        whole_paths = {
            _resolve_path(paths, it.get("p"))
            for it in items
            if isinstance(it, dict) and it.get("whole")
        }
        primary_whole = any(
            isinstance(it, dict) and it.get("primary") and it.get("whole") for it in items
        )
        has_non_whole_expanded = any(
            isinstance(it, dict) and it.get("ex") and not it.get("whole") for it in items
        )
        if not (primary_whole and not has_non_whole_expanded):
            filtered_ol = [
                o
                for o in doc["outline"]
                if isinstance(o, list)
                and len(o) >= 4
                and _resolve_path(paths, o[0]) not in whole_paths
            ]
            if filtered_ol:
                out.append("\n## File Skeleton")
                for o in filtered_ol:
                    op = _resolve_path(paths, o[0])
                    out.append(f"- {op}:{o[2]}-{o[3]} {o[1]}")

    if doc.get("ver") and not omit_tests:
        from ontograph.intelligence.verification import format_verification_markdown

        ver_lines = format_verification_markdown(doc.get("ver"))
        if ver_lines:
            out.extend(ver_lines)

    impact_lines = _render_impact_footer(doc, paths, omit_tests=omit_tests)
    if (
        doc.get("tests")
        and not omit_tests
        and not doc.get("ver")
        and not any(ln.startswith("Tests: ") for ln in impact_lines)
    ):
        out.append("\n## Tests")
        out.append(
            ", ".join(
                _resolve_path(paths, t.get("p"))
                for t in doc["tests"]
                if isinstance(t, dict)
            )
        )
    if impact_lines:
        out.extend(impact_lines)

    if doc.get("lim"):
        out.append(f"\nNotes: {', '.join(str(x) for x in doc['lim'])}")
    if doc.get("cont"):
        cont_list_b = [str(c) for c in doc["cont"][:6]]
        handles_s = ", ".join(cont_list_b)
        out.append(f'Expand handles (pass handle="..."): {handles_s}')
        cmeta = doc.get("cont_meta")
        if isinstance(cmeta, list) and cmeta:
            for cm in cmeta[:6]:
                if not isinstance(cm, dict):
                    continue
                h_tok = str(cm.get("h") or "")
                if not h_tok and isinstance(cm.get("i"), int) and 0 <= cm["i"] < len(cont_list_b):
                    h_tok = cont_list_b[cm["i"]]
                if not h_tok:
                    continue
                hk = str(cm.get("k") or "src")
                hp = str(cm.get("p") or "")
                if omit_tests and hp and is_test_path(hp):
                    continue
                hl = cm.get("l")
                lr = (
                    f":L{hl[0]}-{hl[1]}"
                    if isinstance(hl, list) and len(hl) == 2
                    else ""
                )
                hsym = f" {cm['sym']}" if cm.get("sym") else ""
                hr = f" ({cm['r']})" if cm.get("r") else ""
                out.append(f"- {h_tok} [{hk}] {hp}{lr}{hsym}{hr}".rstrip())
    return "\n".join(out)


def _render_task_context(
    doc: dict[str, Any], *, edit_ready: bool = False, line_numbers: bool = False
) -> str:
    paths = [str(p) for p in doc.get("paths", ())]
    items = [it for it in doc.get("items", ()) if isinstance(it, dict)]
    fresh = str(doc.get("fresh") or "verified")
    is_stale = fresh not in ("", "verified")
    snap_id = str(doc.get("snap") or "")
    stale_hdr = f", STALE:{fresh}" if is_stale else ""
    out: list[str] = [
        f"# Task Context ({doc.get('st', 'OK')}, intent={doc.get('intent', '')}{stale_hdr})"
    ]
    has_complete = (
        not is_stale
        and any(
            isinstance(it.get("ex"), str)
            and it.get("ex")
            and not it.get("red")
            and not it.get("partial")
            and (it.get("whole") or it.get("complete"))
            for it in items
        )
    )
    if has_complete:
        out.append(
            "> Complete code included below. Reuse delivered line ranges without re-reading; "
            "fetch any still-missing lines in ONE parallel batch."
        )
    for it in items:
        p = _resolve_path(paths, it.get("p"))
        syms = f" syms={','.join(str(s) for s in it['sym'])}" if it.get("sym") else ""
        exp = f" exp={it['exp']}" if it.get("exp") else ""
        ex = it.get("ex")
        if isinstance(ex, str) and ex:
            ls, le = int(it.get("ls") or 1), int(it.get("le") or 1)
            it_red = bool(it.get("red") or "[REDACTED" in ex)
            it_comp = bool(it.get("complete") or it.get("whole"))
            it_part = bool(it.get("partial")) or not it_comp
            flags: list[str] = []
            if it.get("primary"):
                flags.append("PRIMARY")
            if it.get("whole") and not it_part:
                flags.append("COMPLETE FILE")
            elif it_comp and not it_part:
                flags.append("COMPLETE")
            else:
                flags.append("PARTIAL")
            if it_red:
                flags.append("REDACTED")
            if is_stale:
                flags.append("STALE")
            is_er = bool(
                (edit_ready or doc.get("edit_ready"))
                and it.get("primary")
                and verify_edit_ready_span(
                    ex,
                    ls,
                    le,
                    snapshot_id=snap_id,
                    complete=it_comp,
                    partial=it_part,
                    redacted=it_red,
                    freshness=fresh,
                )
            )
            if is_er:
                flags.append("EDIT-READY")
            exact_tc = count_exact_lines(ex) == (le - ls + 1)
            rendered = (
                format_edit_ready_lines(ex, ls, include_hash=False)
                if (line_numbers and exact_tc)
                else ex
            )
            fl = f" [{', '.join(flags)}]"
            out.append(f"\n## #{it.get('rk')} {p}:{ls}-{le} ({it.get('rl', '')}){fl}{exp}")
            out.extend(_code_fence(rendered, _lang_for_path(p)))
        else:
            out.append(f"- #{it.get('rk')} {p} ({it.get('rl', '')}){syms}{exp}")
    if doc.get("tests"):
        out.append("\n## Tests")
        out.append(
            ", ".join(
                _resolve_path(paths, t.get("p"))
                for t in doc["tests"]
                if isinstance(t, dict)
            )
        )
    if doc.get("cont"):
        out.append(f"\nHandles: {', '.join(str(c) for c in doc['cont'][:6])}")
    return "\n".join(out)


def _render_symbol_lookup(
    doc: dict[str, Any],
    *,
    edit_ready: bool = False,
    line_numbers: bool = False,
) -> str:
    paths = [str(p) for p in doc.get("paths", ())]
    fresh = str(doc.get("fresh") or "verified")
    is_stale = fresh not in ("", "verified")
    snap_id = str(doc.get("snap") or "")
    stale_hdr = f", STALE:{fresh}" if is_stale else ""
    out: list[str] = [f"# Symbol: {doc.get('q', '')} ({doc.get('st', 'OK')}{stale_hdr})"]
    for idx_m, m in enumerate(doc.get("matches", ())):
        if not isinstance(m, dict):
            continue
        p = _resolve_path(paths, m.get("p"))
        ln = m.get("l")
        lrange = f":{ln[0]}-{ln[1]}" if isinstance(ln, list) and len(ln) == 2 else ""
        if m.get("already_sent"):
            lr_fmt = (
                f" L{ln[0]}-{ln[1]}"
                if isinstance(ln, list) and len(ln) == 2
                else ""
            )
            out.append(
                f"- ALREADY DELIVERED — Already in context: {p}:{m.get('q')}{lr_fmt} "
                "(pass force=true to resend)"
            )
            continue
        hdls: list[str] = []
        if m.get("src_exp"):
            hdls.append(f"src={m['src_exp']}")
        if m.get("refs_exp"):
            hdls.append(f"refs={m['refs_exp']}")
        hstr = f" ({', '.join(hdls)})" if hdls else ""
        ex = m.get("ex")
        if isinstance(ex, str) and ex:
            ls_m = int(m.get("ls") or 1)
            le_m = int(m.get("le") or ls_m)
            m_red = bool(m.get("red") or "[REDACTED" in ex)
            m_comp = bool(m.get("complete"))
            m_part = bool(m.get("partial")) or not m_comp
            flags_s: list[str] = ["COMPLETE" if (m_comp and not m_part) else "PARTIAL"]
            if m_red:
                flags_s.append("REDACTED")
            if is_stale:
                flags_s.append("STALE")
            is_er_sym = bool(
                (edit_ready or doc.get("edit_ready"))
                and idx_m == 0
                and verify_edit_ready_span(
                    ex,
                    ls_m,
                    le_m,
                    snapshot_id=snap_id,
                    complete=m_comp,
                    partial=m_part,
                    redacted=m_red,
                    freshness=fresh,
                )
            )
            if is_er_sym:
                flags_s.append("EDIT-READY")
            fl = f" [{', '.join(flags_s)}]"
            exact_sym = count_exact_lines(ex) == (le_m - ls_m + 1)
            rendered_sym = (
                format_edit_ready_lines(ex, ls_m, include_hash=False)
                if (line_numbers and exact_sym)
                else ex
            )
            hdr = f"\n## {m.get('q')} ({m.get('k', '')}) {p}:{ls_m}-{le_m}{fl}{hstr}"
            out.append(hdr)
            out.extend(_code_fence(rendered_sym, _lang_for_path(p)))
        elif m.get("methods"):
            out.append(f"\n## {m.get('q')} ({m.get('k', '')}) {p}{lrange}{hstr}")
            for mt in m["methods"]:
                if isinstance(mt, dict):
                    ml = mt.get("l", [])
                    ml_s = f"L{ml[0]}-{ml[1]}" if isinstance(ml, list) and len(ml) == 2 else ""
                    out.append(f"- {mt.get('q')} ({mt.get('k', '')}) {ml_s}")
        else:
            sig = f" `{m['sig']}`" if m.get("sig") else ""
            out.append(f"- {m.get('q')} ({m.get('k', '')}) {p}{lrange}{sig}{hstr}")
    if doc.get("notes"):
        out.append(f"\nNotes: {', '.join(str(n) for n in doc['notes'])}")
    return "\n".join(out)


def _render_dependency_trace(doc: dict[str, Any]) -> str:
    paths = [str(p) for p in doc.get("paths", ())]
    seed = doc.get("seed", "")
    st_s = doc.get("st", "OK")
    dir_s = doc.get("dir", "")
    out: list[str] = [f"# Dependency Trace: {seed} ({st_s}, dir={dir_s})"]
    if doc.get("already_sent"):
        out.append(
            "All static edges for this target were already delivered earlier in this session. "
            "Reuse delivered edges instead of re-tracing; inspect source if still needed."
        )
        if doc.get("cycles"):
            out.append("\n## Cycles")
            for c in doc["cycles"]:
                out.append(f"- {' -> '.join(str(x) for x in c)}")
        if doc.get("note"):
            out.append(f"\nNote: {doc['note']}")
        return "\n".join(out)
    for e in doc.get("edges", ()):
        if isinstance(e, list) and len(e) >= 5:
            sp = _resolve_path(paths, e[1])
            dp = _resolve_path(paths, e[4])
            out.append(f"- {e[0]} ({sp}) -[{e[2]}]-> {e[3]} ({dp})")
    if doc.get("cycles"):
        out.append("\n## Cycles")
        for c in doc["cycles"]:
            out.append(f"- {' -> '.join(str(x) for x in c)}")
    if doc.get("note"):
        out.append(f"\nNote: {doc['note']}")
    if doc.get("cont"):
        cont_list_d = [str(c) for c in doc["cont"][:4]]
        out.append(f"Handles: {', '.join(cont_list_d)}")
        cmeta = doc.get("cont_meta")
        if isinstance(cmeta, list) and cmeta:
            for cm in cmeta[:4]:
                if not isinstance(cm, dict):
                    continue
                h_tok = str(cm.get("h") or "")
                if not h_tok and isinstance(cm.get("i"), int) and 0 <= cm["i"] < len(cont_list_d):
                    h_tok = cont_list_d[cm["i"]]
                if not h_tok:
                    continue
                hk = str(cm.get("k") or "deps")
                hp = str(cm.get("p") or "")
                hsym = f" {cm['sym']}" if cm.get("sym") else ""
                hr = f" ({cm['r']})" if cm.get("r") else ""
                out.append(f"- {h_tok} [{hk}] {hp}{hsym}{hr}".rstrip())
    return "\n".join(out)


def _render_change_impact(doc: dict[str, Any]) -> str:
    paths = [str(p) for p in doc.get("paths", ())]
    out: list[str] = [f"# Change Impact ({doc.get('st', 'OK')})"]
    if doc.get("targets"):
        out.append(f"Targets: {', '.join(str(t) for t in doc['targets'])}")
    for d in doc.get("direct", ()):
        if isinstance(d, dict):
            out.append(f"- {d.get('q')} ({_resolve_path(paths, d.get('p'))}) via {d.get('r')}")
    if doc.get("tests"):
        out.append("\n## Tests")
        out.append(
            ", ".join(_resolve_path(paths, t.get("p")) for t in doc["tests"] if isinstance(t, dict))
        )
    if doc.get("cont"):
        out.append(f"\nHandles: {', '.join(str(c) for c in doc['cont'][:4])}")
    return "\n".join(out)


def _render_codebase_context(doc: dict[str, Any]) -> str:
    out: list[str] = [f"# Codebase Context ({doc.get('st', 'OK')})"]
    if doc.get("already_sent"):
        out.append(
            str(
                doc.get("hint")
                or "Architecture summary already delivered (pass force=true to resend)."
            )
        )
        return "\n".join(out)
    if doc.get("langs"):
        out.append("Languages: " + ", ".join(f"{k}:{v}" for k, v in doc["langs"].items()))
    if doc.get("fw"):
        fws = ", ".join(str(f.get("n")) for f in doc["fw"] if isinstance(f, dict))
        out.append(f"Frameworks: {fws}")
    if doc.get("mods"):
        out.append("\n## Modules")
        for m in doc["mods"]:
            if isinstance(m, dict):
                out.append(f"- {m.get('m')} ({m.get('n')} files, {m.get('l')})")
    if doc.get("entry"):
        out.append("\n## Entry Points")
        for ep in doc["entry"]:
            if isinstance(ep, dict):
                out.append(f"- {ep.get('p')} ({ep.get('l')})")
    if doc.get("routes"):
        out.append("\n## Routes")
        for r in doc["routes"]:
            if isinstance(r, dict):
                out.append(f"- {r.get('r')} ({r.get('p')}:{r.get('ln', '')})")
    if doc.get("cont"):
        out.append(f"\nHandles: {', '.join(str(c) for c in doc['cont'][:4])}")
    return "\n".join(out)


def _render_expansion(doc: dict[str, Any]) -> str:
    st = str(doc.get("st", "OK"))
    kind = str(doc.get("kind", ""))
    data = doc.get("data")
    if not isinstance(data, dict) or not data:
        hdr_kind = f", {kind}" if kind else ""
        parts = [f"# Expand ({st}{hdr_kind})"]
        if doc.get("h"):
            parts.append(f"Handle: {doc['h']}")
        detail = doc.get("reason") or doc.get("err")
        if detail:
            parts.append(f"Reason: {detail}")
        hint = doc.get("hint")
        if not hint and st in ("INVALID_HANDLE", "STALE_HANDLE"):
            hint = "Re-run locate_bug or inspect_symbol to obtain a fresh handle."
        if hint:
            parts.append(f"Hint: {hint}")
        return "\n".join(parts)
    if data.get("already_sent"):
        p = data.get("path") or doc.get("key") or ""
        lns = data.get("lines", [])
        lr = f":{lns[0]}-{lns[1]}" if isinstance(lns, list) and len(lns) == 2 else ""
        return (
            f"# ALREADY DELIVERED: {p}{lr}\n"
            "Lines were already sent earlier in this session (pass force=true only if lost)."
        )
    if isinstance(data.get("excerpt"), str) and data["excerpt"]:
        p = str(data.get("path") or doc.get("key") or "")
        lns = data.get("lines", [1, 1])
        ls, le = (lns[0], lns[1]) if isinstance(lns, list) and len(lns) == 2 else (1, 1)
        ex_flags: list[str] = []
        if data.get("eof"):
            ex_flags.append("EOF")
        if doc.get("red") or "[REDACTED" in data["excerpt"]:
            ex_flags.append("REDACTED")
        ftag_e = f" [{', '.join(ex_flags)}]" if ex_flags else ""
        out = [f"# {p}:{ls}-{le}{ftag_e}", *_code_fence(data["excerpt"], _lang_for_path(p))]
        return "\n".join(out)
    import json

    dumped = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"# Expand ({st}, {kind})\n{dumped}"


def _render_status_or_error(doc: dict[str, Any]) -> str:
    parts = [f"# Status: {doc.get('st', 'OK')}"]
    if doc.get("err"):
        parts.append(f"Error: {doc['err']}")
    if doc.get("hint"):
        parts.append(f"Hint: {doc['hint']}")
    if doc.get("fresh"):
        parts.append(f"Freshness: {doc['fresh']}")
    if isinstance(doc.get("caps"), dict):
        caps = doc["caps"]
        parts.append(
            f"Ranker: active={caps.get('active_ranker')} default={caps.get('default')} "
            f"modes={','.join(caps.get('modes', ()))}"
        )
    if isinstance(doc.get("lc"), dict):
        lc = doc["lc"]
        parts.append(
            f"Lifecycle: state={lc.get('st')} files={lc.get('proc', 0)}/{lc.get('disc', 0)}"
        )
    if isinstance(doc.get("ses"), dict):
        ses = doc["ses"]
        parts.append(
            f"Session: calls={ses.get('calls', 0)} unique_B={ses.get('uniq_b', 0)} "
            f"dup_B={ses.get('dup_b', 0)}"
        )
    if isinstance(doc.get("roi"), dict):
        roi = doc["roi"]
        obs = roi.get("observed_local") if isinstance(roi.get("observed_local"), dict) else roi
        parts.append(
            f"Telemetry: calls={obs.get('calls_total', 0)} "
            f"delivered={int(obs.get('bytes_delivered', 0)):,}B "
            f"removed={int(obs.get('bytes_removed', 0)):,}B "
            f"dedup={obs.get('dedup_hits', 0)} "
            f"provider_usage=unavailable"
        )
    return "\n".join(parts)


def render_pack_markdown(
    doc: dict[str, Any],
    *,
    omit_tests: bool = False,
    edit_ready: bool | None = None,
    line_numbers: bool | None = None,
    max_bytes: int | None = None,
) -> str:
    """Render any packed `ontograph-pack-v1` response dict into lean, token-native Markdown."""
    rtype = str(doc.get("type") or "")
    cont_list = doc.get("cont")
    cont_hint = str(cont_list[0]) if isinstance(cont_list, list) and cont_list else None
    code_rtype = rtype in ("bug_localization", "task_context", "symbol_lookup")
    eff_er = code_rtype if edit_ready is None else edit_ready
    eff_ln = code_rtype if line_numbers is None else line_numbers
    eff_cap = _effective_md_cap(doc, max_bytes)
    if rtype == "bug_localization":
        return _render_bug_localization(
            doc,
            omit_tests=omit_tests,
            edit_ready=eff_er,
            line_numbers=eff_ln,
            max_bytes=eff_cap,
        )
    if rtype == "task_context":
        return clamp_inline_markdown(
            _render_task_context(doc, edit_ready=eff_er, line_numbers=eff_ln),
            eff_cap,
            handle=cont_hint,
        )
    if rtype == "symbol_lookup":
        return clamp_inline_markdown(
            _render_symbol_lookup(doc, edit_ready=eff_er, line_numbers=eff_ln),
            eff_cap,
            handle=cont_hint,
        )
    if rtype == "dependency_trace":
        return clamp_inline_markdown(_render_dependency_trace(doc), eff_cap, handle=cont_hint)
    if rtype == "change_impact":
        return clamp_inline_markdown(_render_change_impact(doc), eff_cap, handle=cont_hint)
    if rtype == "codebase_context":
        return clamp_inline_markdown(_render_codebase_context(doc), eff_cap, handle=cont_hint)
    if rtype == "expansion":
        exp_h = doc.get("h") or cont_hint
        return clamp_inline_markdown(
            _render_expansion(doc), eff_cap, handle=str(exp_h) if exp_h else None
        )
    return clamp_inline_markdown(_render_status_or_error(doc), eff_cap, handle=cont_hint)


__all__ = [
    "MAX_INLINE_MARKDOWN_BYTES",
    "cap_bug_markdown_doc",
    "clamp_inline_markdown",
    "format_edit_ready_lines",
    "render_pack_markdown",
]
