from __future__ import annotations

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
    delivered_symbols: list[tuple[str, str, int, int, str]] | None = None,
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
                record_stats=not mirror_default_scope,
            )
        if mirror_default_scope or not family_id:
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
                record_stats=False,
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
                delivered_primary[p_str] = (ls_i, le_i)
                exact_it = count_exact_lines(ex) == (le_i - ls_i + 1)
                if not it.get("folded") and not it.get("compacted") and exact_it:
                    inc = bool(it.get("partial") and ls_i == le_i and not it.get("complete"))
                    _mark(
                        p_str,
                        ls_i,
                        le_i,
                        ex,
                        eof=bool(it.get("complete") and p_str in eof_set),
                        inc_line=inc,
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
                    s_inc = bool(sp.get("partial") and s_ls == s_le and not sp.get("complete"))
                    _mark(p_str, s_ls, s_le, sp_ex, eof=False, inc_line=s_inc)
                    if session_scope and sp.get("complete") and sp.get("sym"):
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
                delivered_primary[rel_p] = (ls_i, le_i)
                inc = incomplete_line or bool(doc.get("trunc") and ls_i == le_i)
                _mark(
                    rel_p,
                    ls_i,
                    max(ls_i, le_i),
                    str(data["excerpt"]),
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
                    inc = bool(m.get("partial") and ls_i == le_i and not m.get("complete"))
                    _mark(p_str, ls_i, max(ls_i, le_i), ex, eof=False, inc_line=inc)
                    if session_scope and m.get("complete") and not m.get("partial") and m.get("q"):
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
    return delivered_primary


__all__ = ["record_packed_delivery"]
