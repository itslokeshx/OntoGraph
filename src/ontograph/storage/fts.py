"""External-content SQLite FTS5 indexing, code-aware tokenization, and safe search."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import Any

_IDENT_SPLIT_RE = re.compile(r"[^\W]+", re.UNICODE)
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_TOKEN_RE = re.compile(r"[^\W]+", re.UNICODE)

_FTS_STOPWORDS: frozenset[str] = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
        "have", "has", "had", "not", "but", "you", "your", "can", "will", "would",
        "could", "should", "does", "did", "when", "where", "what", "which", "who",
        "why", "how", "into", "onto", "upon", "about", "after", "before", "over",
        "under", "between", "through", "during", "without", "within", "along",
        "across", "also", "then", "than", "just", "only", "still", "been", "being",
        "some", "such", "more", "most", "very", "here", "there", "their", "them",
        "they", "its", "his", "her", "our", "out", "off", "all", "any", "each",
        "doesn", "isn", "won", "don", "wasn", "weren", "hasn", "haven", "couldn",
        "wouldn", "shouldn", "didn", "aren",
    }
)


@dataclass(frozen=True)
class FtsSearchHit:
    """Ranked lexical search match tied to a pinned snapshot."""

    file_id: int
    path: str
    score: float
    language: str
    sha256: str
    snapshot_id: str
    matched_fields: tuple[str, ...]


def expand_identifier_tokens(text: str, *, include_raw: bool = True) -> str:
    """Expand camelCase, PascalCase, snake_case, and dotted names into searchable tokens."""
    out: list[str] = []
    for raw in _IDENT_SPLIT_RE.findall(text):
        if include_raw:
            out.append(raw)
        camel_split = _CAMEL_RE.sub(" ", raw)
        for part in camel_split.split():
            for sub in part.split("_"):
                if sub and sub != raw:
                    out.append(sub)
    return " ".join(out)


_MAX_BODY_SUBTOKENS = 768


def _extract_body_subtokens(body: str) -> str:
    """Extract bounded unique subtokens from compound identifiers in body/comments/docstrings."""
    if not body:
        return ""
    out: list[str] = []
    seen: set[str] = set()
    for raw in _IDENT_SPLIT_RE.findall(body):
        if len(raw) < 4 or ("_" not in raw and not any(c.isupper() for c in raw[1:])):
            continue
        for part in _CAMEL_RE.sub(" ", raw).split():
            for sub in part.split("_"):
                if len(sub) >= 2 and sub != raw:
                    low = sub.lower()
                    if low not in seen:
                        seen.add(low)
                        out.append(sub)
                        if len(out) >= _MAX_BODY_SUBTOKENS:
                            return " ".join(out)
    return " ".join(out)


def prepare_fts_fields(
    path: str,
    identifiers: str,
    literals: str,
    body: str,
) -> tuple[str, str, str, str]:
    """Produce normalized weighted FTS5 fields preserving raw & split tokens."""
    path_tokens = f"{path} {expand_identifier_tokens(path)}"
    ident_tokens = f"{identifiers} {expand_identifier_tokens(identifiers)}".strip()
    lit_tokens = literals.strip()
    if not ident_tokens:
        extra = _extract_body_subtokens(body)
        body_tokens = f"{body}\n{extra}" if extra else body
    else:
        body_tokens = body
    return path_tokens, ident_tokens, lit_tokens, body_tokens


def is_doc_fts_path(rel_path: str) -> bool:
    """Return True if a path belongs to documentation rather than the code BM25 corpus."""
    low = rel_path.lower()
    return (
        low.endswith((".md", ".mdx", ".rst", ".txt", ".log"))
        or "/docs/" in f"/{low}"
        or "/doc/" in f"/{low}"
    )


def is_excluded_fts_path(rel_path: str) -> bool:
    """Return True if a path is a non-code asset or locale JSON excluded from FTS."""
    low = rel_path.lower()
    if low.endswith((".svg", ".lock", ".map")):
        return True
    if low.endswith(".json"):
        norm = f"/{low}"
        if any(seg in norm for seg in ("/i18n/", "/locales/", "/translations/")):
            return True
    return False


def is_pure_data_fts_excluded(size_bytes: int, symbol_count: int) -> bool:
    """Return True if a file is a large (>32 KiB) pure-data blob with zero executable symbols."""
    return size_bytes > 32_768 and symbol_count == 0


def has_doc_fts_table(conn: sqlite3.Connection) -> bool:
    """Return True if the separate documentation FTS5 virtual table exists."""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fts_doc_files'"
    ).fetchone()
    return row is not None


def is_contentless_fts_table(
    conn: sqlite3.Connection,
    table_name: str = "fts_files",
) -> bool:
    """Return True if an FTS5 table uses `content='', contentless_delete=1` (SQLite >= 3.43)."""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name = ?",
        (table_name,),
    ).fetchone()
    if row is None or not row[0]:
        return False
    return "contentless_delete" in str(row[0]).lower()


def _in_doc_fts(conn: sqlite3.Connection, file_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM fts_doc_files_docsize WHERE id = ?",
        (file_id,),
    ).fetchone()
    return row is not None


def upsert_fts_document(
    conn: sqlite3.Connection,
    file_id: int,
    path: str,
    identifiers: str,
    literals: str,
    body: str,
) -> None:
    """Transactionally synchronize FTS5 (omitting duplicate fts_docs.body on SQLite >= 3.43)."""
    if is_excluded_fts_path(path):
        delete_fts_document(conn, file_id)
        return
    p_tok, i_tok, l_tok, b_tok = prepare_fts_fields(path, identifiers, literals, body)
    has_doc_tbl = has_doc_fts_table(conn)
    code_cl = is_contentless_fts_table(conn, "fts_files")
    doc_cl = has_doc_tbl and is_contentless_fts_table(conn, "fts_doc_files")
    target_is_doc = has_doc_tbl and is_doc_fts_path(path)
    stored_body = "" if (doc_cl if target_is_doc else code_cl) else b_tok

    old = conn.execute(
        "SELECT path, identifiers, literals, body FROM fts_docs WHERE file_id = ?",
        (file_id,),
    ).fetchone()
    if old is not None:
        if has_doc_tbl and _in_doc_fts(conn, file_id):
            if doc_cl:
                conn.execute("DELETE FROM fts_doc_files WHERE rowid = ?", (file_id,))
            else:
                conn.execute(
                    "INSERT INTO fts_doc_files(fts_doc_files, rowid, path, identifiers, "
                    "literals, body) VALUES ('delete', ?, ?, ?, ?, ?)",
                    (file_id, old[0], old[1], old[2], old[3]),
                )
        else:
            if code_cl:
                conn.execute("DELETE FROM fts_files WHERE rowid = ?", (file_id,))
            else:
                conn.execute(
                    "INSERT INTO fts_files(fts_files, rowid, path, identifiers, literals, body) "
                    "VALUES ('delete', ?, ?, ?, ?, ?)",
                    (file_id, old[0], old[1], old[2], old[3]),
                )
        conn.execute(
            "UPDATE fts_docs SET path = ?, identifiers = ?, literals = ?, body = ? "
            "WHERE file_id = ?",
            (p_tok, i_tok, l_tok, stored_body, file_id),
        )
    else:
        conn.execute(
            "INSERT INTO fts_docs(file_id, path, identifiers, literals, body) "
            "VALUES (?, ?, ?, ?, ?)",
            (file_id, p_tok, i_tok, l_tok, stored_body),
        )

    if target_is_doc:
        conn.execute(
            "INSERT INTO fts_doc_files(rowid, path, identifiers, literals, body) "
            "VALUES (?, ?, ?, ?, ?)",
            (file_id, p_tok, i_tok, l_tok, b_tok),
        )
    else:
        conn.execute(
            "INSERT INTO fts_files(rowid, path, identifiers, literals, body) "
            "VALUES (?, ?, ?, ?, ?)",
            (file_id, p_tok, i_tok, l_tok, b_tok),
        )


def bulk_insert_fts_documents(
    conn: sqlite3.Connection,
    rows: list[tuple[int, str, str, str, str]],
) -> None:
    """Batch-insert new FTS5 documents for empty cold rebuilds (splitting code vs docs)."""
    if not rows:
        return
    has_doc_tbl = has_doc_fts_table(conn)
    code_cl = is_contentless_fts_table(conn, "fts_files")
    doc_cl = has_doc_tbl and is_contentless_fts_table(conn, "fts_doc_files")
    doc_rows: list[tuple[int, str, str, str, str]] = []
    code_fts_rows: list[tuple[int, str, str, str, str]] = []
    doc_fts_rows: list[tuple[int, str, str, str, str]] = []
    for fid, path, identifiers, literals, body in rows:
        if is_excluded_fts_path(path):
            continue
        p_tok, i_tok, l_tok, b_tok = prepare_fts_fields(path, identifiers, literals, body)
        row_t = (fid, p_tok, i_tok, l_tok, b_tok)
        if has_doc_tbl and is_doc_fts_path(path):
            doc_rows.append((fid, p_tok, i_tok, l_tok, "" if doc_cl else b_tok))
            doc_fts_rows.append(row_t)
        else:
            doc_rows.append((fid, p_tok, i_tok, l_tok, "" if code_cl else b_tok))
            code_fts_rows.append(row_t)
    if not doc_rows:
        return
    conn.executemany(
        "INSERT INTO fts_docs(file_id, path, identifiers, literals, body) VALUES (?, ?, ?, ?, ?)",
        doc_rows,
    )
    if code_fts_rows:
        conn.executemany(
            "INSERT INTO fts_files(rowid, path, identifiers, literals, body) "
            "VALUES (?, ?, ?, ?, ?)",
            code_fts_rows,
        )
    if doc_fts_rows:
        conn.executemany(
            "INSERT INTO fts_doc_files(rowid, path, identifiers, literals, body) "
            "VALUES (?, ?, ?, ?, ?)",
            doc_fts_rows,
        )


def delete_fts_document(conn: sqlite3.Connection, file_id: int) -> None:
    """Remove an existing FTS5 document safely for both contentless_delete and external modes."""
    old = conn.execute(
        "SELECT path, identifiers, literals, body FROM fts_docs WHERE file_id = ?",
        (file_id,),
    ).fetchone()
    if old is None:
        return
    has_doc_tbl = has_doc_fts_table(conn)
    if has_doc_tbl and _in_doc_fts(conn, file_id):
        if is_contentless_fts_table(conn, "fts_doc_files"):
            conn.execute("DELETE FROM fts_doc_files WHERE rowid = ?", (file_id,))
        else:
            conn.execute(
                "INSERT INTO fts_doc_files(fts_doc_files, rowid, path, identifiers, "
                "literals, body) VALUES ('delete', ?, ?, ?, ?, ?)",
                (file_id, old[0], old[1], old[2], old[3]),
            )
    else:
        if is_contentless_fts_table(conn, "fts_files"):
            conn.execute("DELETE FROM fts_files WHERE rowid = ?", (file_id,))
        else:
            conn.execute(
                "INSERT INTO fts_files(fts_files, rowid, path, identifiers, literals, body) "
                "VALUES ('delete', ?, ?, ?, ?, ?)",
                (file_id, old[0], old[1], old[2], old[3]),
            )
    conn.execute("DELETE FROM fts_docs WHERE file_id = ?", (file_id,))


def build_safe_fts_query(raw_query: str) -> str:
    """Sanitize arbitrary user/error text into a crash-free FTS5 MATCH expression."""
    cleaned = raw_query.strip()
    if not cleaned:
        return ""
    tokens: list[str] = []
    fallback_tokens: list[str] = []
    seen: set[str] = set()
    for match in _TOKEN_RE.findall(cleaned):
        tok = match.strip("_")
        if not tok:
            continue
        lower = tok.lower()
        if lower in ("and", "or", "not", "near"):
            quoted = f'"{tok}"'
            if lower not in seen:
                seen.add(lower)
                fallback_tokens.append(quoted)
            continue
        if lower in _FTS_STOPWORDS:
            if lower not in seen:
                seen.add(lower)
                fallback_tokens.append(f'"{tok}"')
            continue
        if lower not in seen:
            seen.add(lower)
            tokens.append(f'"{tok}"')
        for sub in expand_identifier_tokens(tok, include_raw=False).split():
            sub_low = sub.lower()
            if len(sub) >= 2 and sub_low not in seen and sub_low not in _FTS_STOPWORDS:
                seen.add(sub_low)
                tokens.append(f'"{sub}"')
    chosen = tokens if tokens else fallback_tokens
    if not chosen:
        return ""
    return " OR ".join(chosen[:32])


def search_fts(
    conn: sqlite3.Connection,
    query: str,
    *,
    limit: int = 20,
    weights: tuple[float, float, float, float] = (3.0, 2.5, 2.0, 1.0),
    snapshot_id: str = "",
    include_docs: bool = True,
) -> list[FtsSearchHit]:
    """Run weighted BM25 FTS5 lexical search across code (and optionally docs)."""
    if limit <= 0:
        return []
    match_expr = build_safe_fts_query(query)
    if not match_expr:
        return []

    w_p, w_i, w_l, w_b = weights
    sql_code = (
        "SELECT files.file_id, files.path, "
        "bm25(fts_files, ?, ?, ?, ?) AS bm25_score, "
        "files.language, files.sha256, "
        "d.path, d.identifiers, d.literals, d.body "
        "FROM fts_files "
        "JOIN files ON files.file_id = fts_files.rowid "
        "JOIN fts_docs d ON d.file_id = files.file_id "
        "WHERE fts_files MATCH ? "
        "ORDER BY bm25_score ASC, files.path ASC "
        "LIMIT ?"
    )
    rows = list(conn.execute(sql_code, (w_p, w_i, w_l, w_b, match_expr, limit)).fetchall())
    if include_docs and has_doc_fts_table(conn):
        sql_doc = (
            "SELECT files.file_id, files.path, "
            "bm25(fts_doc_files, ?, ?, ?, ?) AS bm25_score, "
            "files.language, files.sha256, "
            "d.path, d.identifiers, d.literals, d.body "
            "FROM fts_doc_files "
            "JOIN files ON files.file_id = fts_doc_files.rowid "
            "JOIN fts_docs d ON d.file_id = files.file_id "
            "WHERE fts_doc_files MATCH ? "
            "ORDER BY bm25_score ASC, files.path ASC "
            "LIMIT ?"
        )
        seen_fids = {int(r[0]) for r in rows}
        for r in conn.execute(sql_doc, (w_p, w_i, w_l, w_b, match_expr, limit)).fetchall():
            if int(r[0]) not in seen_fids:
                rows.append(r)
                seen_fids.add(int(r[0]))
        rows.sort(key=lambda r: (float(r[2]), str(r[1])))
        rows = rows[:limit]
    query_terms = {t.strip('"').lower() for t in match_expr.split(" OR ") if t.strip('"')}
    hits: list[FtsSearchHit] = []
    for row in rows:
        matched: list[str] = []
        for field_name, field_val in zip(
            ("path", "identifiers", "literals", "body"),
            row[5:9],
            strict=True,
        ):
            field_tokens = {
                tok.lower() for tok in _TOKEN_RE.findall(field_val or "")
            }
            if field_tokens & query_terms:
                matched.append(field_name)
        hits.append(
            FtsSearchHit(
                file_id=int(row[0]),
                path=str(row[1]),
                score=float(row[2]),
                language=str(row[3]),
                sha256=str(row[4]),
                snapshot_id=snapshot_id,
                matched_fields=tuple(matched) if matched else ("body",),
            )
        )
    return hits


def verify_fts_integrity(conn: sqlite3.Connection) -> dict[str, Any]:
    """Run FTS5 integrity-check (on writable DB) and reconcile doc/file/docsize counts."""
    query_only = int(conn.execute("PRAGMA query_only").fetchone()[0])
    has_doc_tbl = has_doc_fts_table(conn)
    integrity_ok = True
    mode = "fts5_integrity_check"
    error: str | None = None
    if query_only == 0:
        try:
            conn.execute("INSERT INTO fts_files(fts_files) VALUES ('integrity-check')")
            if has_doc_tbl:
                conn.execute("INSERT INTO fts_doc_files(fts_doc_files) VALUES ('integrity-check')")
        except sqlite3.DatabaseError as exc:
            if "readonly" in str(exc).lower():
                mode = "readonly_reconciled"
            else:
                integrity_ok = False
                error = str(exc)
    else:
        mode = "readonly_reconciled"

    docs_count = int(conn.execute("SELECT COUNT(*) FROM fts_docs").fetchone()[0])
    files_count = int(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0])
    docsize_count = int(conn.execute("SELECT COUNT(*) FROM fts_files_docsize").fetchone()[0])
    if has_doc_tbl:
        docsize_count += int(
            conn.execute("SELECT COUNT(*) FROM fts_doc_files_docsize").fetchone()[0]
        )
    mismatched_ids = int(
        conn.execute(
            "SELECT COUNT(*) FROM files f LEFT JOIN fts_docs d ON d.file_id = f.file_id "
            "WHERE d.file_id IS NULL "
            "AND (f.size <= 32768 OR EXISTS ("
            "SELECT 1 FROM nodes n WHERE n.file_id = f.file_id AND n.kind = 2))"
        ).fetchone()[0]
    )
    ok = (
        integrity_ok
        and docs_count <= files_count
        and docsize_count == docs_count
        and mismatched_ids == 0
    )
    return {
        "integrity_ok": ok,
        "mode": mode,
        "fts_integrity_check": integrity_ok,
        "fts_docs_count": docs_count,
        "fts_docsize_count": docsize_count,
        "files_count": files_count,
        "mismatched_ids": mismatched_ids,
        "error": error,
    }
