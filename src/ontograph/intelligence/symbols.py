"""Symbol lookup, cycle-safe dependency tracing, and change-impact analysis (Phase 4C)."""

from __future__ import annotations

import re
import time
from collections import deque
from pathlib import PurePosixPath
from typing import Any

from ontograph.api import find_symbol as _p1_find_symbol
from ontograph.graph.ontology import (
    DIRECTIONAL_RELATION_NAMES,
    NodeKind,
    RelationFamily,
    relation_family_from_directional,
)
from ontograph.graph.traversal import neighbors_for_node
from ontograph.inputs.security import redact_production_text
from ontograph.intelligence.contracts import (
    ChangeImpactResult,
    DependencyEdgeView,
    DependencyTraceResult,
    EvidenceConfidence,
    SymbolDetail,
    SymbolLookupResult,
)
from ontograph.retrieval.source_classifier import (
    SourceCategory,
    category_priority_rank,
    classify_source_path,
    is_test_path,
)
from ontograph.snapshots import SnapshotHandle

_SYNTH_CALLBACK_RE = re.compile(r"<[A-Za-z_][A-Za-z0-9_]*@\d+>")
_CONTAINER_SPECIFIC_SUBTYPES: frozenset[str] = frozenset(
    {"struct", "class", "interface", "enum", "module", "namespace", "trait", "impl"}
)

_MAX_DEPTH_CEILING = 5
_MAX_NODES_CEILING = 256
_MAX_EDGES_CEILING = 512
_DEFAULT_FANOUT = 32
SEMANTIC_DEPENDENCY_RELATIONS: frozenset[RelationFamily] = frozenset(
    {
        RelationFamily.IMPORTS,
        RelationFamily.CALLS,
        RelationFamily.INHERITS,
        RelationFamily.UI_LINK,
        RelationFamily.HTTP_LINK,
        RelationFamily.ACCESSES_DATA,
        RelationFamily.TESTS,
    }
)
STRUCTURAL_RELATIONS: frozenset[RelationFamily] = frozenset({RelationFamily.CONTAINS})
_IMPACT_RELATIONS: set[RelationFamily] = set(SEMANTIC_DEPENDENCY_RELATIONS)


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _split_qualified_symbol(q: str) -> tuple[str, str] | None:
    """Split `Owner.member` or `Owner::member` into `(owner, member)` if qualified."""
    if "::" in q:
        owner, member = q.rsplit("::", 1)
        if owner.strip() and member.strip():
            return owner.strip(), member.strip()
    if "." in q:
        owner, member = q.rsplit(".", 1)
        if owner.strip() and member.strip():
            return owner.strip(), member.strip()
    return None


def _is_valid_partial_match(query: str, cand_qualname: str, cand_short_name: str) -> bool:
    """Reject prefix/inflection collisions like `update -> updated_at` in partial fallback."""
    from ontograph.retrieval.lexical import split_code_identifier

    q = query.strip()
    if not q:
        return False
    c_short = cand_short_name.strip()
    c_qual = cand_qualname.strip()
    q_split = _split_qualified_symbol(q)
    if q_split is not None:
        q_owner, q_member = q_split
        q_m_low = q_member.lower()
        c_s_low = c_short.lower()
        q_m_toks = [t.lower() for t in split_code_identifier(q_member) if t]
        c_s_toks = [t.lower() for t in split_code_identifier(c_short) if t]
        member_ok = (c_s_low == q_m_low) or (bool(q_m_toks) and q_m_toks == c_s_toks)
        if not member_ok:
            return False
        c_split = _split_qualified_symbol(c_qual)
        if c_split is None:
            return False
        c_owner = c_split[0]
        q_o_toks = [t.lower() for t in split_code_identifier(q_owner) if t]
        c_o_toks = [t.lower() for t in split_code_identifier(c_owner) if t]
        if c_owner.lower() == q_owner.lower() or c_owner.lower().endswith(f".{q_owner.lower()}"):
            return True
        return bool(
            q_o_toks
            and c_o_toks
            and (
                q_o_toks == c_o_toks[-len(q_o_toks) :]
                or set(q_o_toks).issubset(set(c_o_toks))
            )
        )

    q_toks = [t.lower() for t in split_code_identifier(q) if t]
    c_toks = [t.lower() for t in split_code_identifier(c_short) if t]
    if not q_toks or not c_toks:
        return c_short.lower() == q.lower()
    if q_toks == c_toks:
        return True
    if len(q_toks) == 1:
        # Single-word query (e.g. `update`): require whole identifier token match, never
        # mid-word inflection like `updated_at` (`['updated', 'at']`).
        return q_toks[0] in c_toks
    # Multi-token partial query (e.g. `authServ` -> `authService`): allow prefix on final token.
    for start in range(len(c_toks)):
        if start + len(q_toks) > len(c_toks):
            break
        if (
            c_toks[start : start + len(q_toks) - 1] == q_toks[:-1]
            and c_toks[start + len(q_toks) - 1].startswith(q_toks[-1])
        ):
            return True
    return False


def _node_meta_map(snapshot: SnapshotHandle, node_ids: list[int]) -> dict[int, dict[str, Any]]:
    if not node_ids:
        return {}
    uniq = sorted(set(node_ids))
    placeholders = ",".join("?" for _ in uniq)
    rows = snapshot.conn.execute(
        f"SELECT node_id, symbol_key, kind, subtype, qualname, short_name, "
        f"file_path, line_start, line_end FROM nodes WHERE node_id IN ({placeholders})",
        uniq,
    ).fetchall()
    return {
        int(r["node_id"]): {
            "node_id": int(r["node_id"]),
            "symbol_key": str(r["symbol_key"]),
            "kind": NodeKind(int(r["kind"])).name,
            "subtype": str(r["subtype"]),
            "qualname": str(r["qualname"]),
            "short_name": str(r["short_name"]),
            "file_path": str(r["file_path"]) if r["file_path"] else None,
            "line_start": int(r["line_start"]),
            "line_end": int(r["line_end"]),
        }
        for r in rows
    }


def _file_meta_map(
    snapshot: SnapshotHandle, paths: list[str]
) -> dict[str, tuple[str, str]]:
    uniq = sorted({p for p in paths if p})
    if not uniq:
        return {}
    placeholders = ",".join("?" for _ in uniq)
    rows = snapshot.conn.execute(
        f"SELECT path, language, parse_status FROM files WHERE path IN ({placeholders})",
        uniq,
    ).fetchall()
    return {str(r["path"]): (str(r["language"]), str(r["parse_status"])) for r in rows}


def _dedupe_same_span_symbols(
    raw_rows: list[tuple[Any, str]],
) -> list[tuple[Any, str]]:
    """Collapse duplicate same-span entries (e.g., generic `type` vs specific `struct`)."""
    if len(raw_rows) <= 1:
        return raw_rows
    best_by_span: dict[tuple[str, str, int, int], tuple[int, tuple[Any, str]]] = {}
    order: list[tuple[str, str, int, int]] = []
    for item in raw_rows:
        m = item[0]
        key = (
            str(m.file_path or ""),
            str(m.short_name or m.qualname or ""),
            int(m.line_start),
            int(m.line_end),
        )
        sub = str(m.subtype or "").lower()
        spec = (
            2
            if sub in ("function", "method", "async_function", "constructor")
            else (1 if sub in _CONTAINER_SPECIFIC_SUBTYPES else 0)
        )
        prev = best_by_span.get(key)
        if prev is None:
            best_by_span[key] = (spec, item)
            order.append(key)
        elif spec > prev[0]:
            best_by_span[key] = (spec, item)
    return [best_by_span[k][1] for k in order]


def _symbol_behavioral_rank(
    m: Any,
    mk: str,
    query_symbol: str,
    requested_kind: str | None,
    *,
    prefer_tests: bool = False,
    hint_category: SourceCategory | None = None,
) -> tuple[int, int, int, int, str, int]:
    """Prefer exact production implementations over tests/generated/stubs unless requested."""
    mk_pri = {"exact_key": 0, "exact_qualname": 1, "exact_short": 2, "partial": 3}.get(mk, 4)
    m_path = str(m.file_path or "")
    cat = classify_source_path(m_path)
    cat_pri = (
        0
        if (hint_category is not None and cat == hint_category)
        else category_priority_rank(m_path, prefer_tests=prefer_tests)
    )
    sub = str(m.subtype or "").lower()
    span = max(0, int(m.line_end) - int(m.line_start))
    wants_contract = bool(requested_kind) or query_symbol.endswith(
        ("Error", "Exception", "Warning", "Fault", "Protocol", "Interface", "Type", "Schema")
    )
    if wants_contract or (
        sub in ("function", "method", "async_function", "constructor") and span >= 2
    ):
        beh_pri = 0
    elif sub in ("class", "struct", "interface", "enum", "type_alias"):
        beh_pri = 1
    else:
        beh_pri = 2
    case_pri = 0 if (m.short_name == query_symbol or m.qualname == query_symbol) else 1
    return (mk_pri, cat_pri, case_pri, beh_pri, str(m.file_path or ""), int(m.line_start))


def find_symbols_detailed(
    snapshot: SnapshotHandle,
    query_symbol: str,
    *,
    workspace_id: str,
    freshness: str,
    kind: str | None = None,
    path_hint: str | None = None,
    allow_partial: bool = True,
    limit: int = 25,
) -> SymbolLookupResult:
    """Find exact symbols via Phase 1 API with optional bounded partial fallback."""
    t0 = time.perf_counter()
    q = query_symbol.strip()
    cap = max(1, min(100, int(limit)))
    if not q:
        return SymbolLookupResult(
            workspace_id=workspace_id,
            snapshot_id=snapshot.snapshot_id,
            generation=snapshot.generation,
            freshness=freshness,
            query_symbol=q,
            match_mode="none",
            ambiguous=False,
            matches=(),
            truncated=False,
            coverage_notes=("empty_symbol_query",),
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    exact = _p1_find_symbol(snapshot, q, kind=kind, path_hint=path_hint, limit=cap + 1)
    truncated = len(exact) > cap
    exact = exact[:cap]
    match_mode = "exact" if exact else "none"
    notes: list[str] = []

    raw_rows: list[tuple[Any, str]] = []
    rejected_partial_hints: list[str] = []
    if exact:
        for m in exact:
            mk = (
                "exact_key"
                if m.symbol_key == q
                else ("exact_qualname" if m.qualname == q else "exact_short")
            )
            raw_rows.append((m, mk))
    elif allow_partial and len(q) >= 2:
        pat = f"%{_escape_like(q)}%"
        sql = (
            "SELECT node_id, symbol_key, kind, subtype, qualname, short_name, file_path, "
            "signature, line_start, line_end, byte_start, byte_end FROM nodes "
            "WHERE (qualname LIKE ? ESCAPE '\\' OR short_name LIKE ? ESCAPE '\\') AND kind != ?"
        )
        params: list[Any] = [pat, pat, int(NodeKind.UNRESOLVED)]
        if kind is not None:
            sql += " AND subtype = ?"
            params.append(kind)
        path_hint_is_exact = False
        if path_hint is not None:
            exists = snapshot.conn.execute("SELECT 1 FROM files WHERE path=?", (path_hint,))
            path_hint_is_exact = exists.fetchone() is not None
            sql += " AND file_path = ?" if path_hint_is_exact else " AND instr(file_path, ?) > 0"
            params.append(path_hint)
        sql += (
            " ORDER BY (short_name LIKE ? ESCAPE '\\') DESC, file_path ASC, "
            "line_start ASC LIMIT ?"
        )
        params.extend([f"{_escape_like(q)}%", cap + 1])
        prows = snapshot.conn.execute(sql, params).fetchall()
        if not prows and (any(c.isupper() for c in q[1:]) or "_" in q):
            from ontograph.retrieval.lexical import split_code_identifier

            parts = [p.lower() for p in split_code_identifier(q) if len(p) >= 2]
            if len(parts) >= 2:
                alt_pats = {
                    f"%{_escape_like('_'.join(parts))}%",
                    f"%{_escape_like(''.join(parts))}%",
                }
                for apat in sorted(alt_pats):
                    sql_a = (
                        "SELECT node_id, symbol_key, kind, subtype, qualname, short_name, "
                        "file_path, signature, line_start, line_end, byte_start, byte_end "
                        "FROM nodes WHERE (lower(qualname) LIKE ? ESCAPE '\\' "
                        "OR lower(short_name) LIKE ? ESCAPE '\\') AND kind != ?"
                    )
                    p_a: list[Any] = [apat, apat, int(NodeKind.UNRESOLVED)]
                    if kind is not None:
                        sql_a += " AND subtype = ?"
                        p_a.append(kind)
                    if path_hint is not None:
                        sql_a += (
                            " AND file_path = ?"
                            if path_hint_is_exact
                            else " AND instr(file_path, ?) > 0"
                        )
                        p_a.append(path_hint)
                    sql_a += " ORDER BY file_path ASC, line_start ASC LIMIT ?"
                    p_a.append(cap + 1)
                    prows = snapshot.conn.execute(sql_a, p_a).fetchall()
                    if prows:
                        break
        valid_prows = []
        for r in prows:
            rq = str(r["qualname"])
            rs = str(r["short_name"])
            if _is_valid_partial_match(q, rq, rs):
                valid_prows.append(r)
            elif len(rejected_partial_hints) < 5:
                lbl = f"{rq}@L{int(r['line_start'])}"
                if lbl not in rejected_partial_hints:
                    rejected_partial_hints.append(lbl)
        truncated = len(valid_prows) > cap
        prows = valid_prows[:cap]
        if prows:
            match_mode = "partial"
            notes.append("no_exact_match_used_partial_substring")
            from ontograph.api import SymbolMatch

            amb = len(prows) > 1
            for r in prows:
                raw_rows.append(
                    (
                        SymbolMatch(
                            node_id=int(r["node_id"]),
                            symbol_key=str(r["symbol_key"]),
                            kind=NodeKind(int(r["kind"])).name,
                            subtype=str(r["subtype"]),
                            qualname=str(r["qualname"]),
                            short_name=str(r["short_name"]),
                            file_path=str(r["file_path"]) if r["file_path"] else None,
                            signature=str(r["signature"]),
                            line_start=int(r["line_start"]),
                            line_end=int(r["line_end"]),
                            byte_start=int(r["byte_start"]),
                            byte_end=int(r["byte_end"]),
                            snapshot_id=snapshot.snapshot_id,
                            ambiguous=amb,
                        ),
                        "partial",
                    )
                )

    raw_rows = _dedupe_same_span_symbols(raw_rows)
    hint_cat = classify_source_path(path_hint) if path_hint else None
    prefer_tests = (
        q.lower().startswith("test")
        or (path_hint is not None and is_test_path(path_hint))
    )
    raw_rows.sort(
        key=lambda item: _symbol_behavioral_rank(
            item[0],
            item[1],
            q,
            kind,
            prefer_tests=prefer_tests,
            hint_category=hint_cat,
        )
    )
    meta_map = _file_meta_map(snapshot, [m.file_path for m, _mk in raw_rows if m.file_path])
    ambiguous = truncated or len(raw_rows) > 1
    details: list[SymbolDetail] = []
    partial_ast_files = 0
    for m, mk in raw_rows:
        sig_safe, _, _ = redact_production_text(m.signature[:240])
        lang_v, pstat_v = meta_map.get(m.file_path or "", ("unknown", "UNKNOWN"))
        if pstat_v not in ("PARSED", "UNKNOWN"):
            partial_ast_files += 1
        details.append(
            SymbolDetail(
                node_id=m.node_id,
                symbol_key=m.symbol_key,
                kind=m.kind,
                subtype=m.subtype,
                qualname=m.qualname,
                short_name=m.short_name,
                file_path=m.file_path,
                language=lang_v,
                signature=sig_safe,
                line_start=m.line_start,
                line_end=m.line_end,
                byte_start=m.byte_start,
                byte_end=m.byte_end,
                match_kind=mk,
                ambiguous=ambiguous,
                evidence_kind=(
                    EvidenceConfidence.VERIFIED_FACT
                    if (mk != "partial" and pstat_v == "PARSED")
                    else EvidenceConfidence.INFERRED_HEURISTIC
                ),
            )
        )
    if partial_ast_files > 0:
        notes.append(f"partial_ast_coverage_files:{partial_ast_files}")
    if ambiguous:
        notes.append(f"ambiguous_symbol_matched_{len(details)}_definitions")
    if not details:
        notes.append("no_matching_symbol_found_in_indexed_snapshot")
        if path_hint is not None:
            notes.append(f"path_hint_preserved:{path_hint}")
            hint_exists = snapshot.conn.execute(
                "SELECT 1 FROM files WHERE path = ?", (path_hint,)
            ).fetchone()
            if hint_exists is not None:
                h_syms = snapshot.conn.execute(
                    "SELECT short_name, line_start FROM nodes "
                    "WHERE file_path = ? AND kind = ? AND short_name NOT LIKE '<%' "
                    "ORDER BY line_start ASC LIMIT 10",
                    (path_hint, int(NodeKind.SYMBOL)),
                ).fetchall()
                if h_syms:
                    sym_list = ",".join(
                        f"{r['short_name']}@L{int(r['line_start'])}" for r in h_syms
                    )
                    notes.append(f"path_hint_symbols:{sym_list}")
            else:
                dir_pref = path_hint.rstrip("/") + "/"
                dir_exists = snapshot.conn.execute(
                    "SELECT 1 FROM files WHERE path LIKE ? ESCAPE '\\' LIMIT 1",
                    (f"{_escape_like(dir_pref)}%",),
                ).fetchone()
                if dir_exists is None:
                    notes.append("path_hint_not_indexed_exact_match")
            elsewhere = _p1_find_symbol(snapshot, q, kind=kind, path_hint=None, limit=3)
            if elsewhere:
                other_paths = sorted(
                    {
                        str(em.file_path)
                        for em in elsewhere
                        if em.file_path and em.file_path != path_hint
                    }
                )[:3]
                if other_paths:
                    notes.append(
                        f"exists_outside_path_hint:{','.join(other_paths)}"
                    )
        # Surface bounded, clearly labeled suggestions for qualified misses (e.g. token-reordered
        # owner like RecipeRepository.update -> RepositoryRecipes.update) strictly inside scope.
        q_split_miss = _split_qualified_symbol(q)
        if q_split_miss is not None and len(rejected_partial_hints) < 5:
            from ontograph.retrieval.lexical import split_code_identifier

            q_own_toks = {t.lower() for t in split_code_identifier(q_split_miss[0]) if len(t) >= 2}
            q_mem = q_split_miss[1]
            s_sql = (
                "SELECT qualname, line_start FROM nodes "
                "WHERE lower(short_name) = ? AND kind = ?"
            )
            s_params: list[Any] = [q_mem.lower(), int(NodeKind.SYMBOL)]
            if path_hint is not None:
                s_sql += " AND instr(file_path, ?) > 0"
                s_params.append(path_hint)
            s_sql += " ORDER BY file_path ASC, line_start ASC LIMIT 40"
            for sr in snapshot.conn.execute(s_sql, s_params).fetchall():
                sq = str(sr["qualname"])
                sp_parts = _split_qualified_symbol(sq)
                if sp_parts is None:
                    continue
                c_own_toks = {t.lower() for t in split_code_identifier(sp_parts[0]) if len(t) >= 2}
                if q_own_toks and c_own_toks and (q_own_toks & c_own_toks):
                    lbl = f"{sq}@L{int(sr['line_start'])}"
                    if lbl not in rejected_partial_hints:
                        rejected_partial_hints.append(lbl)
                    if len(rejected_partial_hints) >= 5:
                        break
        if rejected_partial_hints:
            notes.append(f"similar_symbols:{','.join(rejected_partial_hints[:5])}")
        if any(ch.isspace() for ch in q):
            notes.append("multi_term_query_use_single_symbol_or_get_task_context")
        else:
            non_code = (
                "markdown",
                "text",
                "json",
                "yaml",
                "toml",
                "config",
                "html",
                "css",
                "scss",
                "less",
                "svg",
                "xml",
                "shell",
                "ini",
                "csv",
                "rst",
                "plaintext",
            )
            ph_nc = ",".join("?" for _ in non_code)
            has_level_c = snapshot.conn.execute(
                f"SELECT 1 FROM files WHERE parse_status = 'SKIPPED' "
                f"AND lower(language) NOT IN ({ph_nc}) LIMIT 1",
                non_code,
            ).fetchone()
            if has_level_c is not None:
                notes.append("level_c_lexical_only_check_native_search")
            else:
                notes.append("not_a_top_level_symbol_may_be_attribute_or_local")
    if freshness != "verified":
        notes.append(f"index_freshness:{freshness}")

    return SymbolLookupResult(
        workspace_id=workspace_id,
        snapshot_id=snapshot.snapshot_id,
        generation=snapshot.generation,
        freshness=freshness,
        query_symbol=q,
        match_mode=match_mode,
        ambiguous=ambiguous,
        matches=tuple(details),
        truncated=truncated,
        coverage_notes=tuple(notes),
        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
    )


def _resolve_seed_nodes(
    snapshot: SnapshotHandle,
    target: str,
    *,
    max_seeds: int = 8,
) -> tuple[list[dict[str, Any]], bool]:
    """Resolve a symbol name, node ID, or repo-relative file path to node metadata."""
    t = target.strip()
    if not t:
        return [], False
    if t.isdigit():
        nid = snapshot.resolve_node_id(int(t))
        if nid is not None:
            meta = _node_meta_map(snapshot, [nid])
            return ([meta[nid]] if nid in meta else []), False

    # Try exact file path first via UNIQUE files(path) -> idx_nodes_file_id.
    f_row = snapshot.conn.execute(
        "SELECT n.node_id FROM files f JOIN nodes n ON n.file_id = f.file_id "
        "WHERE f.path = ? AND n.kind = ? LIMIT 1",
        (t, int(NodeKind.FILE)),
    ).fetchone()
    if f_row is not None:
        nid = int(f_row[0])
        meta = _node_meta_map(snapshot, [nid])
        return ([meta[nid]] if nid in meta else []), False

    syms = _p1_find_symbol(snapshot, t, limit=max_seeds + 1)
    if not syms:
        return [], False
    ambig = len(syms) > 1
    meta = _node_meta_map(snapshot, [s.node_id for s in syms[:max_seeds]])
    return [meta[s.node_id] for s in syms[:max_seeds] if s.node_id in meta], ambig


def _detect_cycles_bounded(
    adjacency: dict[int, list[int]],
    meta_map: dict[int, dict[str, Any]],
    *,
    max_cycles: int = 8,
) -> tuple[tuple[str, ...], ...]:
    """Find deterministic elementary cycles within the already-collected bounded subgraph."""
    cycles: list[tuple[str, ...]] = []
    seen_canon: set[tuple[str, ...]] = set()
    state: dict[int, int] = {}  # 0=unvisited, 1=active, 2=done
    stack: list[int] = []

    def _label(nid: int) -> str:
        m = meta_map.get(nid)
        if not m:
            return str(nid)
        return str(m["symbol_key"]) if m["file_path"] else str(m["qualname"])

    def _dfs(u: int) -> None:
        if len(cycles) >= max_cycles:
            return
        state[u] = 1
        stack.append(u)
        for v in adjacency.get(u, ()):
            if len(cycles) >= max_cycles:
                break
            st = state.get(v, 0)
            if st == 1:
                idx = stack.index(v)
                raw_loop = [_label(x) for x in stack[idx:]]
                if raw_loop:
                    # Canonicalize rotation for deduplication.
                    min_i = min(range(len(raw_loop)), key=lambda i: raw_loop[i])
                    canon = tuple(raw_loop[min_i:] + raw_loop[:min_i])
                    if canon not in seen_canon:
                        seen_canon.add(canon)
                        cycles.append((*canon, canon[0]))
            elif st == 0:
                _dfs(v)
        stack.pop()
        state[u] = 2

    for start in sorted(adjacency.keys()):
        if len(cycles) >= max_cycles:
            break
        if state.get(start, 0) == 0:
            _dfs(start)
    return tuple(cycles)


def _query_refs_for_nodes(
    snapshot: SnapshotHandle,
    node_ids: list[int],
    source_paths: list[str],
    *,
    limit: int = 64,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (inferred_refs, unresolved_refs) strictly separated from confirmed OGCSR edges."""
    inferred: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    if not node_ids and not source_paths:
        return inferred, unresolved

    clauses: list[str] = []
    params: list[Any] = []
    if node_ids:
        ph = ",".join("?" for _ in node_ids[:64])
        clauses.append(f"owner_node_id IN ({ph})")
        params.extend(node_ids[:64])
    if source_paths:
        ph2 = ",".join("?" for _ in source_paths[:64])
        clauses.append(f"source_file IN ({ph2})")
        params.extend(source_paths[:64])
    where = " OR ".join(clauses)
    rows = snapshot.conn.execute(
        f"SELECT source_file, raw_name, kind, line_start, resolution_status, "
        f"target_key, confidence, provenance FROM refs "
        f"WHERE ({where}) AND resolution_status IN "
        f"('SPECULATIVE', 'AMBIGUOUS', 'EXTERNAL', 'UNRESOLVED') "
        f"ORDER BY source_file ASC, line_start ASC, raw_name ASC LIMIT ?",
        [*params, limit],
    ).fetchall()
    for r in rows:
        item = {
            "source_file": str(r["source_file"]),
            "raw_name": str(r["raw_name"]),
            "ref_kind": str(r["kind"]),
            "line": int(r["line_start"]),
            "resolution_status": str(r["resolution_status"]),
            "target_key": str(r["target_key"]) if r["target_key"] else None,
            "confidence": round(float(r["confidence"]), 4),
            "provenance": str(r["provenance"]),
        }
        if item["resolution_status"] in ("SPECULATIVE", "AMBIGUOUS"):
            inferred.append(item)
        else:
            unresolved.append(item)
    return inferred, unresolved


def trace_dependencies_detailed(
    snapshot: SnapshotHandle,
    seed_query: str,
    *,
    workspace_id: str,
    freshness: str,
    direction: str = "both",
    relations: set[RelationFamily] | None = None,
    max_depth: int = 2,
    max_nodes: int = 128,
    max_edges: int = 256,
    per_node_fanout: int = _DEFAULT_FANOUT,
    include_inferred: bool = True,
    deadline_monotonic: float | None = None,
) -> DependencyTraceResult:
    """Bounded, cycle-safe dependency trace separating confirmed vs inferred/unresolved refs."""
    t0 = time.perf_counter()
    if direction not in ("out", "in", "both"):
        raise ValueError(f"Unsupported direction: {direction!r}")
    depth = max(1, min(_MAX_DEPTH_CEILING, int(max_depth)))
    node_cap = max(1, min(_MAX_NODES_CEILING, int(max_nodes)))
    edge_cap = max(1, min(_MAX_EDGES_CEILING, int(max_edges)))
    fanout = max(1, min(64, int(per_node_fanout)))

    seeds, ambig = _resolve_seed_nodes(snapshot, seed_query)
    if not seeds or snapshot.graph is None:
        note = (
            "no_matching_seed_found"
            if not seeds
            else "structural_graph_unavailable_cannot_trace"
        )
        return DependencyTraceResult(
            workspace_id=workspace_id,
            snapshot_id=snapshot.snapshot_id,
            generation=snapshot.generation,
            freshness=freshness,
            seed_query=seed_query,
            ambiguous_seeds=ambig,
            seed_matches=tuple(seeds),
            direction=direction,
            max_depth=depth,
            nodes=tuple(seeds),
            edges=(),
            cycles_detected=(),
            unresolved_refs=(),
            truncated=False,
            exhaustiveness_note=note,
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    effective_relations: set[RelationFamily] = (
        set(relations) if relations is not None else set(SEMANTIC_DEPENDENCY_RELATIONS)
    )
    includes_structural = RelationFamily.CONTAINS in effective_relations

    visited: set[int] = {int(s["node_id"]) for s in seeds}
    hop_map: dict[int, int] = {int(s["node_id"]): 0 for s in seeds}
    queue: deque[tuple[int, int]] = deque((int(s["node_id"]), 0) for s in seeds)
    raw_edges: list[tuple[int, int, int, str, str, int, float]] = []
    seen_edges: set[tuple[int, int, int]] = set()
    # Store semantic edges strictly in their canonical forward direction so traversing an
    # edge and its REV_* inverse never produces a false 2-node cycle.
    adj_sem: dict[int, set[int]] = {}
    truncated = False

    while queue:
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            truncated = True
            break
        cur, hop = queue.popleft()
        if hop >= depth:
            continue
        nbrs = neighbors_for_node(
            snapshot.graph,
            cur,
            direction=direction,
            relations=effective_relations,
            limit=fanout,
        )
        if len(nbrs) >= fanout:
            truncated = True
        for h in nbrs:
            if len(raw_edges) >= edge_cap:
                truncated = True
                break
            dst = h.dst_db_id
            ekey = (cur, dst, h.directional_id)
            if ekey not in seen_edges:
                seen_edges.add(ekey)
                raw_edges.append(
                    (
                        cur,
                        dst,
                        h.directional_id,
                        h.relation_name,
                        h.direction,
                        hop + 1,
                        h.confidence,
                    )
                )
                if h.family not in (RelationFamily.CONTAINS, RelationFamily.CO_CHANGE):
                    if h.direction == "out":
                        adj_sem.setdefault(cur, set()).add(dst)
                    elif h.direction == "in":
                        adj_sem.setdefault(dst, set()).add(cur)
            if dst not in visited:
                if len(visited) >= node_cap:
                    truncated = True
                    continue
                visited.add(dst)
                hop_map[dst] = hop + 1
                queue.append((dst, hop + 1))

    meta_map = _node_meta_map(snapshot, list(visited))
    # Sort semantic adjacency deterministically for cycle detection.
    adj_dir: dict[int, list[int]] = {k: sorted(vs) for k, vs in adj_sem.items()}
    cycles = _detect_cycles_bounded(adj_dir, meta_map)

    nodes_out = tuple(
        {**meta_map[nid], "hop": hop_map.get(nid, 0)}
        for nid in sorted(visited, key=lambda i: (hop_map.get(i, 99), i))
        if nid in meta_map
    )
    def _edge_sort_key(
        item: tuple[int, int, int, str, str, int, float],
    ) -> tuple[int, int, int, int, int, int, int]:
        s_id, d_id, dir_id_i, rname_i, _edir, hop_i, _conf = item
        sm_i = meta_map.get(s_id, {})
        dm_i = meta_map.get(d_id, {})
        sq_i = str(sm_i.get("qualname", ""))
        dq_i = str(dm_i.get("qualname", ""))
        sp_i = str(sm_i.get("file_path") or "")
        dp_i = str(dm_i.get("file_path") or "")
        same_file = bool(sp_i and sp_i == dp_i)
        is_ui_http = rname_i in ("UI_LINK", "REV_UI_LINK", "HTTP_LINK", "REV_HTTP_LINK")
        is_synth_noise = (
            same_file
            and not is_ui_http
            and bool(_SYNTH_CALLBACK_RE.search(sq_i) or _SYNTH_CALLBACK_RE.search(dq_i))
        )
        dst_cat_pri = category_priority_rank(classify_source_path(dp_i)) if dp_i else 0
        return (
            1 if is_synth_noise else 0,
            hop_i,
            0 if (sp_i and dp_i and not same_file) else 1,
            dst_cat_pri,
            dir_id_i,
            s_id,
            d_id,
        )

    edges_out: list[DependencyEdgeView] = []
    for src_id, dst_id, dir_id, rel_name, e_dir, e_hop, conf in sorted(
        raw_edges, key=_edge_sort_key
    ):
        is_confirmed = conf >= 0.7
        if not include_inferred and not is_confirmed:
            continue
        sm = meta_map.get(src_id, {})
        dm = meta_map.get(dst_id, {})
        fam = relation_family_from_directional(dir_id)
        edges_out.append(
            DependencyEdgeView(
                src_node_id=src_id,
                src_symbol=str(sm.get("qualname", src_id)),
                src_path=sm.get("file_path"),
                dst_node_id=dst_id,
                dst_symbol=str(dm.get("qualname", dst_id)),
                dst_path=dm.get("file_path"),
                relation=rel_name if rel_name in DIRECTIONAL_RELATION_NAMES else fam.name,
                direction=e_dir,
                hop=e_hop,
                confidence=round(conf, 4),
                resolution_tier="TRUSTED_GRAPH" if is_confirmed else "TAGS_HEURISTIC",
                evidence_kind="confirmed" if is_confirmed else "inferred",
            )
        )

    seed_paths = [str(s["file_path"]) for s in seeds if s.get("file_path")]
    inferred_refs, unresolved_refs = _query_refs_for_nodes(
        snapshot, [int(s["node_id"]) for s in seeds], seed_paths, limit=48
    )
    if include_inferred:
        for ir in inferred_refs[:24]:
            edges_out.append(
                DependencyEdgeView(
                    src_node_id=None,
                    src_symbol=ir["source_file"],
                    src_path=ir["source_file"],
                    dst_node_id=None,
                    dst_symbol=ir["raw_name"],
                    dst_path=None,
                    relation=ir["ref_kind"].upper(),
                    direction="out",
                    hop=1,
                    confidence=ir["confidence"],
                    resolution_tier=ir["resolution_status"],
                    evidence_kind="inferred",
                )
            )

    if not raw_edges and not (include_inferred and inferred_refs):
        note = (
            "no_verified_dependencies_found: Static analysis trace found no matching "
            "semantic dependency edges (CALLS/IMPORTS/INHERITS/HTTP_LINK/UI_LINK/"
            "ACCESSES_DATA/TESTS). Trace is not exhaustive for dynamic imports, "
            "reflection, monkey-patching, or unresolved/external references."
        )
    elif includes_structural:
        note = (
            "Explicit structural traversal enabled (includes CONTAINS). "
            "Static analysis trace is not exhaustive for dynamic imports, reflection, "
            "monkey-patching, or unresolved/external references."
        )
    else:
        note = (
            "Semantic dependency trace excludes structural containment (CONTAINS) by default; "
            "static analysis trace is not exhaustive for dynamic imports, reflection, "
            "monkey-patching, or unresolved/external references."
        )
    if unresolved_refs:
        note += f" {len(unresolved_refs)} unresolved/external ref(s) recorded."
    if truncated:
        note += " Results truncated by traversal bounds."

    return DependencyTraceResult(
        workspace_id=workspace_id,
        snapshot_id=snapshot.snapshot_id,
        generation=snapshot.generation,
        freshness=freshness,
        seed_query=seed_query,
        ambiguous_seeds=ambig,
        seed_matches=tuple(seeds),
        direction=direction,
        max_depth=depth,
        nodes=nodes_out,
        edges=tuple(edges_out),
        cycles_detected=cycles,
        unresolved_refs=tuple(unresolved_refs),
        truncated=truncated,
        exhaustiveness_note=note,
        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
    )


def analyze_change_impact_detailed(
    snapshot: SnapshotHandle,
    targets: list[str],
    *,
    workspace_id: str,
    freshness: str,
    max_depth: int = 2,
    max_nodes: int = 128,
    max_edges: int = 256,
    deadline_monotonic: float | None = None,
) -> ChangeImpactResult:
    """Compute bounded incoming change impact separating direct, transitive, routes, data, tests."""
    t0 = time.perf_counter()
    depth = max(1, min(_MAX_DEPTH_CEILING, int(max_depth)))
    node_cap = max(1, min(_MAX_NODES_CEILING, int(max_nodes)))
    edge_cap = max(1, min(_MAX_EDGES_CEILING, int(max_edges)))

    resolved_targets: list[dict[str, Any]] = []
    seed_ids: list[int] = []
    target_paths: set[str] = set()
    for t in targets[:16]:
        matches, amb = _resolve_seed_nodes(snapshot, t, max_seeds=4)
        for m in matches:
            resolved_targets.append({**m, "query_target": t, "ambiguous": amb})
            nid = int(m["node_id"])
            if nid not in seed_ids:
                seed_ids.append(nid)
            if m.get("file_path"):
                target_paths.add(str(m["file_path"]))

    if not seed_ids or snapshot.graph is None:
        return ChangeImpactResult(
            workspace_id=workspace_id,
            snapshot_id=snapshot.snapshot_id,
            generation=snapshot.generation,
            freshness=freshness,
            targets=tuple(resolved_targets),
            direct_dependents=(),
            transitive_dependents=(),
            affected_routes=(),
            affected_data_entities=(),
            affected_tests=(),
            cycles_detected=(),
            unresolved_refs=(),
            risk_notes=("no_targets_resolved_or_graph_unavailable",),
            truncated=False,
            exhaustiveness_note="Impact could not be traced without resolved graph seeds.",
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    visited: set[int] = set(seed_ids)
    hop_map: dict[int, int] = {nid: 0 for nid in seed_ids}
    via_rel: dict[int, tuple[str, float]] = {}
    queue: deque[tuple[int, int]] = deque((nid, 0) for nid in seed_ids)
    adj_dir: dict[int, list[int]] = {}
    edges_used = 0
    truncated = False

    while queue:
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            truncated = True
            break
        cur, hop = queue.popleft()
        if hop >= depth:
            continue
        nbrs = neighbors_for_node(
            snapshot.graph,
            cur,
            direction="in",
            relations=_IMPACT_RELATIONS,
            limit=_DEFAULT_FANOUT,
        )
        if len(nbrs) >= _DEFAULT_FANOUT:
            truncated = True
        for h in nbrs:
            if edges_used >= edge_cap:
                truncated = True
                break
            edges_used += 1
            dst = h.dst_db_id
            adj_dir.setdefault(cur, []).append(dst)
            if dst not in visited:
                if len(visited) >= node_cap:
                    truncated = True
                    continue
                visited.add(dst)
                hop_map[dst] = hop + 1
                via_rel[dst] = (h.relation_name, round(h.confidence, 4))
                queue.append((dst, hop + 1))

    # Also check outgoing ACCESSES_DATA / HTTP_LINK from seeds to report connected routes/models.
    related_extra_ids: set[int] = set()
    for sid in seed_ids:
        out_n = neighbors_for_node(
            snapshot.graph,
            sid,
            direction="out",
            relations={RelationFamily.ACCESSES_DATA, RelationFamily.HTTP_LINK},
            limit=16,
        )
        for h in out_n:
            related_extra_ids.add(h.dst_db_id)

    meta_map = _node_meta_map(snapshot, list(visited | related_extra_ids))
    for k in adj_dir:
        adj_dir[k].sort()
    cycles = _detect_cycles_bounded(adj_dir, meta_map)

    direct: list[dict[str, Any]] = []
    transitive: list[dict[str, Any]] = []
    affected_routes: list[dict[str, Any]] = []
    affected_data: list[dict[str, Any]] = []
    affected_tests: list[dict[str, Any]] = []
    seen_tests: set[str] = set()

    for nid in sorted(visited - set(seed_ids), key=lambda i: (hop_map.get(i, 99), i)):
        nm = meta_map.get(nid)
        if not nm:
            continue
        hop = hop_map[nid]
        rel_name, conf = via_rel.get(nid, ("UNKNOWN", 0.0))
        entry = {
            **nm,
            "hop": hop,
            "via_relation": rel_name,
            "confidence": conf,
            "evidence_kind": "confirmed",
        }
        if hop == 1:
            direct.append(entry)
        else:
            transitive.append(entry)
        if nm["kind"] == NodeKind.ROUTE.name:
            affected_routes.append(entry)
        elif nm["kind"] == NodeKind.DATA_ENTITY.name:
            affected_data.append(entry)
        if rel_name in ("TESTS", "REV_TESTS") or (
            nm["file_path"] and is_test_path(str(nm["file_path"]))
        ):
            tp = str(nm["file_path"] or nm["qualname"])
            if tp not in seen_tests:
                seen_tests.add(tp)
                affected_tests.append(entry)

    for eid in sorted(related_extra_ids):
        em = meta_map.get(eid)
        if not em:
            continue
        if em["kind"] == NodeKind.ROUTE.name and not any(
            r["node_id"] == eid for r in affected_routes
        ):
            affected_routes.append({**em, "hop": 1, "evidence_kind": "confirmed"})
        elif em["kind"] == NodeKind.DATA_ENTITY.name and not any(
            d["node_id"] == eid for d in affected_data
        ):
            affected_data.append({**em, "hop": 1, "evidence_kind": "confirmed"})

    # Heuristic test-name fallback clearly tagged `heuristic_name_match`.
    for tp in sorted(target_paths):
        stem = PurePosixPath(tp).stem.lower()
        if len(stem) < 3:
            continue
        esc_stem = stem.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        trows = snapshot.conn.execute(
            "SELECT path FROM files "
            "WHERE (LOWER(path) LIKE ? ESCAPE '\\' OR LOWER(path) LIKE ? ESCAPE '\\' "
            "OR LOWER(path) LIKE ? ESCAPE '\\' OR LOWER(path) LIKE ? ESCAPE '\\') LIMIT 8",
            (
                f"%test_{esc_stem}%",
                f"%{esc_stem}.test.%",
                f"%{esc_stem}_test.%",
                f"%{esc_stem}test.%",
            ),
        ).fetchall()
        for tr in trows:
            p_str = str(tr[0])
            if p_str not in seen_tests and p_str != tp:
                seen_tests.add(p_str)
                affected_tests.append(
                    {
                        "file_path": p_str,
                        "evidence_kind": EvidenceConfidence.INFERRED_HEURISTIC.value,
                        "reason": "heuristic_name_match",
                    }
                )

    _inf_refs, unres_refs = _query_refs_for_nodes(
        snapshot, seed_ids, sorted(target_paths), limit=32
    )
    risk_notes: list[str] = []
    if len(direct) >= 10:
        risk_notes.append(f"high_direct_fan_in:{len(direct)}")
    if affected_routes:
        risk_notes.append(f"touches_routes:{len(affected_routes)}")
    if affected_data:
        risk_notes.append(f"touches_data_entities:{len(affected_data)}")
    if cycles:
        risk_notes.append(f"cycles_in_neighborhood:{len(cycles)}")
    if not affected_tests:
        risk_notes.append("no_related_tests_detected")
    if unres_refs:
        risk_notes.append(f"unresolved_or_external_refs:{len(unres_refs)}")

    note = (
        "Change-impact analysis is not exhaustive; it reflects indexed static dependencies only. "
        "Dynamic dispatch, reflection, runtime config, and unresolved references may widen "
        "actual blast radius."
    )
    if truncated:
        note += " Results truncated by traversal bounds."

    return ChangeImpactResult(
        workspace_id=workspace_id,
        snapshot_id=snapshot.snapshot_id,
        generation=snapshot.generation,
        freshness=freshness,
        targets=tuple(resolved_targets),
        direct_dependents=tuple(direct),
        transitive_dependents=tuple(transitive),
        affected_routes=tuple(affected_routes),
        affected_data_entities=tuple(affected_data),
        affected_tests=tuple(affected_tests),
        cycles_detected=cycles,
        unresolved_refs=tuple(unres_refs),
        risk_notes=tuple(risk_notes),
        truncated=truncated,
        exhaustiveness_note=note,
        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
    )


__all__ = [
    "SEMANTIC_DEPENDENCY_RELATIONS",
    "STRUCTURAL_RELATIONS",
    "analyze_change_impact_detailed",
    "find_symbols_detailed",
    "trace_dependencies_detailed",
]
