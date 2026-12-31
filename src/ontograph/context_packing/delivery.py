from __future__ import annotations

from pathlib import Path
from typing import Any

from ontograph.context_packing.excerpts import count_exact_lines
from ontograph.context_packing.expansion import BudgetedExpansionStore


def _edge_sig(e: list[Any], packed_paths: list[str]) -> str:
    if len(e) >= 5:
        sp = (
            packed_paths[e[1]]
            if isinstance(e[1], int) and 0 <= e[1] < len(packed_paths)
            else e[1]
        )
        dp = (
            packed_paths[e[4]]
            if isinstance(e[4], int) and 0 <= e[4] < len(packed_paths)
            else e[4]
        )
        return f"{e[0]}@{sp}:{e[2]}:{e[3]}@{dp}"
    return f"{e[0]}:{e[2]}:{e[3]}"


def _span_survived_final_text(
    final_rendered_text: str | None,
    *,
    path: str,
    line_start: int,
    line_end: int,
    raw_excerpt: str,
) -> tuple[bool, bool]:
    """Verify a span actually survived Markdown rendering and clamping verbatim.

    Returns `(present_in_final, degraded_during_render)`.
    When `final_rendered_text` is None (JSON wire format), returns `(True, False)`.
    """
    if final_rendered_text is None:
        return True, False
    if not final_rendered_text:
        return False, True
    if "[REDACTED" in raw_excerpt:
        return True, True
    needle = f"{path}:{line_start}-{line_end}"
    idx = final_rendered_text.find(needle)
    if idx < 0:
        return False, True
    line_end_idx = final_rendered_text.find("\n", idx)
    hdr_line = (
        final_rendered_text[idx:line_end_idx] if line_end_idx >= 0 else final_rendered_text[idx:]
    )
    degraded_tags = (
        "[COMPACTED",
        "[FOLDED",
        "[REDACTED",
        "[PARTIAL",
        "[STALE",
        ", COMPACTED",
        ", FOLDED",
        ", REDACTED",
        ", PARTIAL",
        ", STALE",
    )
    if any(tag in hdr_line for tag in degraded_tags):
        return True, True
    # Confirm the span was not truncated mid-block by clamp_inline_markdown.
    tail_block = final_rendered_text[idx:]
    fence_open = tail_block.find("```")
    if fence_open < 0:
        return False, True
    after_open = tail_block.find("\n", fence_open)
    if after_open < 0:
        return False, True
    fence_close = tail_block.find("\n```", after_open)
    if fence_close < 0:
        return False, True
    rendered_body = tail_block[after_open + 1 : fence_close]
    if (
        "... [truncated;" in rendered_body
        or "/* ... " in rendered_body
        or "# ... " in rendered_body
    ):
        return True, True
    raw_lines = raw_excerpt.splitlines()
    if len(rendered_body.splitlines()) != len(raw_lines):
        return True, True
    last_non_empty = next((ln.strip() for ln in reversed(raw_lines) if ln.strip()), "")
    if last_non_empty and last_non_empty not in rendered_body:
        return False, True
    return True, False


def record_packed_delivery(
    store: BudgetedExpansionStore,
    doc: dict[str, Any],
    raw: bytes,
    *,
    workspace_id: str,
    snapshot_id: str,
    principal_id: str | None = None,
    family_id: str | None = None,
    mirror_default_scope: bool = False,
    path_sha: dict[str, str] | None = None,
    eof_paths: set[str] | None = None,
    symbols: list[str] | tuple[str, ...] = (),
    is_expansion: bool = False,
    sent_path_override: str | None = None,
    incomplete_line: bool = False,
    session_scope: str = "",
    ledger_session_scope: str = "",
    delivered_symbols: list[tuple[str, str, int, int, str]] | None = None,
    session_ledger: Any | None = None,
    workspace_root: Path | None = None,
    snapshot_gen: int = 0,
    host_app: str = "mcp",
    final_rendered_text: str | None = None,
) -> dict[str, tuple[int, int]]:
    delivered_primary: dict[str, tuple[int, int]] = {}
    if not workspace_id or not snapshot_id:
        return delivered_primary

    sha_map = path_sha or {}
    eof_set = eof_paths or set()
    rtype = str(doc.get("type") or "")
    packed_paths = list(doc.get("paths", [])) if isinstance(doc.get("paths"), list) else []

    def _mark(
        rel_path: str,
        ls: int,
        le: int,
        text: str,
        *,
        eof: bool = False,
        inc_line: bool = False,
        family_only: bool = False,
    ) -> None:
        target = sent_path_override or rel_path
        sha = sha_map.get(rel_path)
        if family_id:
            store.mark_sent(
                workspace_id=workspace_id,
                snapshot_id=snapshot_id,
                path=target,
                line_start=ls,
                line_end=le,
                principal_id=principal_id,
                content_sha256=sha,
                text=text,
                eof=eof,
                family_id=family_id,
                incomplete_line=inc_line,
                record_stats=not mirror_default_scope and (family_only or not session_scope),
            )
        if family_only:
            return
        if mirror_default_scope:
            store.mark_sent(
                workspace_id=workspace_id,
                snapshot_id=snapshot_id,
                path=target,
                line_start=ls,
                line_end=le,
                principal_id=principal_id,
                content_sha256=sha,
                text=text,
                eof=eof,
                family_id=None,
                incomplete_line=inc_line,
                record_stats=True,
            )
        if session_scope:
            store.mark_sent(
                workspace_id=workspace_id,
                snapshot_id=snapshot_id,
                path=target,
                line_start=ls,
                line_end=le,
                principal_id=principal_id,
                content_sha256=sha,
                text=text,
                eof=eof,
                family_id=f"scope:{session_scope}",
                incomplete_line=inc_line,
                record_stats=not mirror_default_scope,
            )

    if rtype == "bug_localization":
        for it in doc.get("items", ()):
            if not isinstance(it, dict):
                continue
            p_idx = it.get("p")
            if not isinstance(p_idx, int) or not (0 <= p_idx < len(packed_paths)):
                continue
            p_str = str(packed_paths[p_idx])
            ex = it.get("ex")
            if (
                isinstance(ex, str)
                and ex
                and isinstance(it.get("ls"), int)
                and isinstance(it.get("le"), int)
            ):
                ls_i, le_i = int(it["ls"]), int(it["le"])
                present, degraded = _span_survived_final_text(
                    final_rendered_text,
                    path=p_str,
                    line_start=ls_i,
                    line_end=le_i,
                    raw_excerpt=ex,
                )
                if not present:
                    continue
                delivered_primary[p_str] = (ls_i, le_i)
                exact_it = count_exact_lines(ex) == (le_i - ls_i + 1)
                is_exact_unredacted = (
                    not degraded
                    and not it.get("folded")
                    and not it.get("compacted")
                    and not it.get("red")
                    and "[REDACTED" not in ex
                    and exact_it
                )
                is_clean = (
                    is_exact_unredacted
                    and not it.get("partial")
                    and bool(it.get("complete") or it.get("whole"))
                )
                if is_clean:
                    _mark(
                        p_str,
                        ls_i,
                        le_i,
                        ex,
                        eof=bool(it.get("complete") and p_str in eof_set),
                        inc_line=False,
                    )
                elif is_exact_unredacted and family_id:
                    # Verbatim partial excerpt: record ONLY inside this single response's
                    # continuation handle family so handle-based repeat expansion deduplicates
                    # without polluting cross-call conversation visibility or session_ledger.
                    _mark(
                        p_str,
                        ls_i,
                        le_i,
                        ex,
                        eof=False,
                        inc_line=bool(ls_i == le_i),
                        family_only=True,
                    )
            for sp in it.get("spans", ()):
                if not isinstance(sp, dict) or sp.get("folded") or sp.get("compacted"):
                    continue
                sp_ex = sp.get("ex")
                if (
                    isinstance(sp_ex, str)
                    and sp_ex
                    and isinstance(sp.get("ls"), int)
                    and isinstance(sp.get("le"), int)
                ):
                    s_ls, s_le = int(sp["ls"]), int(sp["le"])
                    if count_exact_lines(sp_ex) != (s_le - s_ls + 1):
                        continue
                    sp_present, sp_degraded = _span_survived_final_text(
                        final_rendered_text,
                        path=p_str,
                        line_start=s_ls,
                        line_end=s_le,
                        raw_excerpt=sp_ex,
                    )
                    if not sp_present or sp_degraded:
                        continue
                    if sp.get("red") or "[REDACTED" in sp_ex or sp.get("partial"):
                        continue
                    if not sp.get("complete"):
                        continue
                    _mark(p_str, s_ls, s_le, sp_ex, eof=False, inc_line=False)
                    if session_scope and sp.get("sym"):
                        store.record_delivered_symbol_span(
                            workspace_id=workspace_id,
                            snapshot_id=snapshot_id,
                            path=p_str,
                            qualname=str(sp["sym"]),
                            line_start=s_ls,
                            line_end=s_le,
                            content_sha256=sha_map.get(p_str, ""),
                            principal_id=principal_id,
                            session_scope=session_scope,
                        )

        raw_edges = doc.get("edges")
        if isinstance(raw_edges, list) and raw_edges:
            edge_sigs = [
                _edge_sig(e, packed_paths)
                for e in raw_edges
                if isinstance(e, list) and len(e) >= 4
            ]
            store.record_delivered_symbols_edges(
                workspace_id=workspace_id,
                snapshot_id=snapshot_id,
                edges=edge_sigs,
                principal_id=principal_id,
            )
            if session_scope:
                store.record_scope_edges(
                    workspace_id=workspace_id,
                    snapshot_id=snapshot_id,
                    edges=edge_sigs,
                    principal_id=principal_id,
                    session_scope=session_scope,
                )

    elif rtype == "task_context":
        for it in doc.get("items", ()):
            if not isinstance(it, dict):
                continue
            p_idx = it.get("p")
            ex = it.get("ex")
            if (
                isinstance(ex, str)
                and ex
                and isinstance(p_idx, int)
                and 0 <= p_idx < len(packed_paths)
            ):
                p_str = str(packed_paths[p_idx])
                ls_i = int(it["ls"]) if isinstance(it.get("ls"), int) else 1
                n_lines = max(1, count_exact_lines(ex))
                le_i = int(it["le"]) if isinstance(it.get("le"), int) else (ls_i + n_lines - 1)
                delivered_primary[p_str] = (ls_i, le_i)
                inc = bool(it.get("partial") and ls_i == le_i and not it.get("complete"))
                _mark(
                    p_str,
                    ls_i,
                    le_i,
                    ex,
                    eof=bool(p_str in eof_set and not it.get("partial")),
                    inc_line=inc,
                )

    elif rtype == "expansion":
        data = doc.get("data")
        if (
            doc.get("st") == "OK"
            and doc.get("kind") in ("file_detail", "source_excerpt")
            and isinstance(data, dict)
            and not data.get("already_sent")
            and isinstance(data.get("excerpt"), str)
            and data["excerpt"]
            and isinstance(data.get("lines"), list)
            and len(data["lines"]) == 2
        ):
            rel_p = str(data.get("path") or doc.get("key") or "")
            ls_i, le_i = int(data["lines"][0]), int(data["lines"][1])
            sha_val = str(data.get("sha") or "")
            if sha_val and rel_p and rel_p not in sha_map:
                sha_map = {**sha_map, rel_p: sha_val}
            if rel_p:
                ex_s = str(data["excerpt"])
                exp_present, exp_degraded = _span_survived_final_text(
                    final_rendered_text,
                    path=rel_p,
                    line_start=ls_i,
                    line_end=max(ls_i, le_i),
                    raw_excerpt=ex_s,
                )
                if exp_present:
                    delivered_primary[rel_p] = (ls_i, le_i)
                    if not exp_degraded and "[REDACTED" not in ex_s and not doc.get("trunc"):
                        inc = incomplete_line or bool(doc.get("trunc") and ls_i == le_i)
                        _mark(
                            rel_p,
                            ls_i,
                            max(ls_i, le_i),
                            ex_s,
                            eof=bool(data.get("eof") and not doc.get("trunc")),
                            inc_line=inc,
                        )

    elif rtype == "dependency_trace":
        raw_edges = doc.get("edges")
        if isinstance(raw_edges, list) and raw_edges:
            edge_sigs = [
                _edge_sig(e, packed_paths)
                for e in raw_edges
                if isinstance(e, list) and len(e) >= 4
            ]
            store.record_delivered_symbols_edges(
                workspace_id=workspace_id,
                snapshot_id=snapshot_id,
                edges=edge_sigs,
                principal_id=principal_id,
            )
            if session_scope:
                store.record_scope_edges(
                    workspace_id=workspace_id,
                    snapshot_id=snapshot_id,
                    edges=edge_sigs,
                    principal_id=principal_id,
                    session_scope=session_scope,
                )

    elif rtype == "symbol_lookup":
        if symbols:
            store.record_delivered_symbols_edges(
                workspace_id=workspace_id,
                snapshot_id=snapshot_id,
                symbols=symbols,
                principal_id=principal_id,
            )
        for m in doc.get("matches", ()):
            if not isinstance(m, dict):
                continue
            ex = m.get("ex")
            p_idx = m.get("p")
            if (
                isinstance(ex, str)
                and ex
                and isinstance(p_idx, int)
                and 0 <= p_idx < len(packed_paths)
            ):
                p_str = str(packed_paths[p_idx])
                if isinstance(m.get("ls"), int) and isinstance(m.get("le"), int):
                    ls_i, le_i = int(m["ls"]), int(m["le"])
                else:
                    ln = m.get("l")
                    if isinstance(ln, list) and len(ln) == 2 and m.get("complete"):
                        ls_i, le_i = int(ln[0]), int(ln[1])
                    else:
                        ls_i = int(m.get("ls", 1))
                        le_i = ls_i + max(0, count_exact_lines(ex) - 1)
                if count_exact_lines(ex) == (le_i - ls_i + 1):
                    sym_present, sym_degraded = _span_survived_final_text(
                        final_rendered_text,
                        path=p_str,
                        line_start=ls_i,
                        line_end=max(ls_i, le_i),
                        raw_excerpt=ex,
                    )
                    if (
                        sym_present
                        and not sym_degraded
                        and not m.get("red")
                        and "[REDACTED" not in ex
                        and m.get("complete")
                        and not m.get("partial")
                    ):
                        _mark(p_str, ls_i, max(ls_i, le_i), ex, eof=False, inc_line=False)
                        if session_scope and m.get("q"):
                            store.record_delivered_symbol_span(
                                workspace_id=workspace_id,
                                snapshot_id=snapshot_id,
                                path=p_str,
                                qualname=str(m["q"]),
                                line_start=ls_i,
                                line_end=max(ls_i, le_i),
                                content_sha256=sha_map.get(p_str, ""),
                                principal_id=principal_id,
                                session_scope=session_scope,
                            )

    if session_scope and delivered_symbols:
        for d_path, d_qual, d_ls, d_le, d_sha in delivered_symbols:
            if final_rendered_text is not None:
                # Only record symbol spans that survived into final rendered Markdown cleanly.
                hdr_needle = f"{d_path}:{d_ls}-{d_le}"
                h_idx = final_rendered_text.find(hdr_needle)
                if h_idx < 0:
                    continue
                eol = final_rendered_text.find("\n", h_idx)
                hline = final_rendered_text[h_idx:eol] if eol >= 0 else final_rendered_text[h_idx:]
                if any(
                    bad in hline
                    for bad in ("COMPACTED", "FOLDED", "REDACTED", "PARTIAL", "STALE")
                ):
                    continue
            store.record_delivered_symbol_span(
                workspace_id=workspace_id,
                snapshot_id=snapshot_id,
                path=d_path,
                qualname=d_qual,
                line_start=d_ls,
                line_end=d_le,
                content_sha256=d_sha or sha_map.get(d_path, ""),
                principal_id=principal_id,
                session_scope=session_scope,
            )

    store.record_tool_call(
        workspace_id=workspace_id,
        snapshot_id=snapshot_id,
        response_bytes=len(raw),
        is_expansion=is_expansion,
        principal_id=principal_id,
    )
    eff_ledger_sid = ledger_session_scope or session_scope
    if session_ledger is not None and eff_ledger_sid:
        try:
            from ontograph.intelligence.session_ledger import (
                current_git_head,
                resolve_session_identity,
            )

            s_ident = resolve_session_identity(
                workspace_id=workspace_id,
                host_app=host_app,
                host_session_id=eff_ledger_sid,
                principal_id=principal_id,
                trusted_source=True,
            )
            g_head = current_git_head(workspace_root) if workspace_root is not None else ""
            if rtype == "bug_localization":
                for it in doc.get("items", ()):
                    if not isinstance(it, dict):
                        continue
                    p_idx = it.get("p")
                    ex = it.get("ex")
                    if (
                        isinstance(ex, str)
                        and ex
                        and isinstance(p_idx, int)
                        and 0 <= p_idx < len(packed_paths)
                        and isinstance(it.get("ls"), int)
                        and isinstance(it.get("le"), int)
                    ):
                        p_s = str(packed_paths[p_idx])
                        pres_l, deg_l = _span_survived_final_text(
                            final_rendered_text,
                            path=p_s,
                            line_start=int(it["ls"]),
                            line_end=int(it["le"]),
                            raw_excerpt=ex,
                        )
                        if not pres_l:
                            continue
                        is_red = bool(it.get("red") or "[REDACTED" in ex)
                        is_f = bool(it.get("folded"))
                        is_c = bool(it.get("compacted") or deg_l)
                        is_comp = bool(it.get("complete") or it.get("whole"))
                        line_ok = count_exact_lines(ex) == (int(it["le"]) - int(it["ls"]) + 1)
                        rk = (
                            "redacted"
                            if is_red
                            else ("folded" if is_f else ("compacted" if is_c else (
                                "complete_original"
                                if (is_comp and not it.get("partial") and line_ok)
                                else "partial"
                            )))
                        )
                        session_ledger.record_source_delivery(
                            s_ident,
                            rel_path=p_s,
                            content_sha256=sha_map.get(p_s, ""),
                            snapshot_gen=snapshot_gen,
                            line_start=int(it["ls"]),
                            line_end=int(it["le"]),
                            lines=ex.splitlines(),
                            repr_kind=rk,
                            complete=rk == "complete_original",
                            redacted=is_red,
                            delivery_state="serialized",
                            surface="mcp",
                            git_head=g_head,
                        )
            elif rtype == "expansion":
                data = doc.get("data")
                if (
                    doc.get("st") == "OK"
                    and doc.get("kind") in ("file_detail", "source_excerpt")
                    and isinstance(data, dict)
                    and not data.get("already_sent")
                    and isinstance(data.get("excerpt"), str)
                    and data["excerpt"]
                    and isinstance(data.get("lines"), list)
                    and len(data["lines"]) == 2
                ):
                    rel_p = str(data.get("path") or doc.get("key") or "")
                    ex_t = str(data["excerpt"])
                    is_red = "[REDACTED" in ex_t
                    rk_e = "redacted" if is_red else (
                        "partial" if (incomplete_line or doc.get("trunc")) else "complete_original"
                    )
                    if rel_p:
                        session_ledger.record_source_delivery(
                            s_ident,
                            rel_path=rel_p,
                            content_sha256=sha_map.get(rel_p, str(data.get("sha") or "")),
                            snapshot_gen=snapshot_gen,
                            line_start=int(data["lines"][0]),
                            line_end=max(int(data["lines"][0]), int(data["lines"][1])),
                            lines=ex_t.splitlines(),
                            repr_kind=rk_e,
                            complete=rk_e == "complete_original",
                            redacted=is_red,
                            delivery_state="serialized",
                            surface="mcp",
                            git_head=g_head,
                        )
            session_ledger.record_metrics(
                s_ident,
                retrieved_bytes=len(raw),
                serialized_bytes=len(raw),
                source_deliveries=len(delivered_primary),
            )
        except Exception:
            pass
    return delivered_primary


__all__ = ["record_packed_delivery"]
