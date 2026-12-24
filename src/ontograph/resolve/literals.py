"""Language-agnostic rare shared-literal cross-file evidence linker (post-ranking)."""

from __future__ import annotations

import re
import time
from typing import Any

from ontograph.graph.ontology import NodeKind
from ontograph.mcp.auth import is_secret_relative_path
from ontograph.retrieval.lexical import (
    is_doc_path,
    is_test_path,
    is_vendor_or_example_path,
)

_CALL_ARG_LITERAL_RE = re.compile(
    r"\(\s*[^()\n]{0,60}?(['\"])([A-Za-z0-9][A-Za-z0-9_.:/\-]{3,78})\1"
)
_CALL_ANY_LITERAL_RE = re.compile(
    r"\([^)\n]{0,160}(['\"])([A-Za-z0-9][A-Za-z0-9_.:/\-]{3,78})\1"
)
_STRUCTURED_RE = re.compile(r"[:._\-/]|[a-z][A-Z]")
_EXT_RE = re.compile(r"^\.[a-z0-9]{1,8}$")
_MIME_PREFIXES: tuple[str, ...] = (
    "application/",
    "text/",
    "image/",
    "audio/",
    "video/",
    "multipart/",
    "font/",
)
_LOCALE_SUFFIXES: tuple[str, ...] = (
    ".json",
    ".po",
    ".pot",
    ".mo",
    ".xlf",
    ".xliff",
    ".strings",
    ".properties",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".xml",
)
_STOP_LITERALS: frozenset[str] = frozenset(
    {
        "utf-8",
        "utf8",
        "utf-16",
        "ascii",
        "latin1",
        "base64",
        "hex",
        "content-type",
        "content-length",
        "authorization",
        "user-agent",
        "cache-control",
        "accept",
        "application",
        "localhost",
        "production",
        "development",
        "staging",
        "test",
        "error",
        "errors",
        "warning",
        "info",
        "debug",
        "trace",
        "message",
        "status",
        "success",
        "failed",
        "failure",
        "default",
        "index",
        "window",
        "document",
        "click",
        "change",
        "submit",
        "input",
        "keydown",
        "keyup",
        "keypress",
        "focus",
        "blur",
        "load",
        "loaded",
        "unload",
        "close",
        "open",
        "data",
        "end",
        "connect",
        "disconnect",
        "connection",
        "reconnect",
        "timeout",
        "abort",
        "cancel",
        "done",
        "ready",
        "start",
        "stop",
        "pause",
        "resume",
        "resize",
        "scroll",
        "mousemove",
        "mousedown",
        "mouseup",
        "pointerdown",
        "pointerup",
        "touchstart",
        "touchend",
        "true",
        "false",
        "null",
        "none",
        "undefined",
        "string",
        "number",
        "boolean",
        "object",
        "function",
        "array",
        "symbol",
        "unknown",
        "never",
        "void",
        "select",
        "insert",
        "update",
        "delete",
        "create",
        "drop",
        "alter",
        "where",
        "from",
        "post",
        "patch",
        "head",
        "options",
        "http",
        "https",
        "json",
        "html",
        "text",
        "plain",
        "binary",
        "stream",
        "no-cache",
        "keep-alive",
        "same-origin",
        "cross-origin",
        "cors",
        "bearer",
        "basic",
        "digest",
        "sha256",
        "sha1",
        "md5",
        "hmac",
        "rsa",
        "aes",
        "node",
        "main",
        "init",
        "setup",
        "teardown",
        "name",
        "value",
        "type",
        "kind",
        "code",
        "path",
        "file",
        "mode",
        "role",
        "user",
        "users",
        "item",
        "items",
        "list",
        "meta",
        "state",
        "event",
        "events",
        "action",
        "result",
        "response",
        "request",
        "header",
        "headers",
        "body",
        "query",
        "params",
        "token",
        "session",
        "cookie",
        "cookies",
        "config",
        "settings",
        "label",
        "title",
        "description",
        "version",
    }
)


def _is_candidate_channel_literal(value: str) -> bool:
    if not (4 <= len(value) <= 80):
        return False
    if any(ch.isspace() for ch in value):
        return False
    low = value.lower()
    if low in _STOP_LITERALS:
        return False
    if low.startswith(
        ("http://", "https://", "ws://", "wss://", "ftp://", "/", "./", "../", "#", ".")
    ):
        return False
    if low.startswith(_MIME_PREFIXES):
        return False
    if _EXT_RE.match(low):
        return False
    if value.isdigit() or not any(ch.isalpha() for ch in value):
        return False
    if not _STRUCTURED_RE.search(value):
        return False
    return value.count("/") < 3


def _is_locale_or_data_path(rel_path: str) -> bool:
    low = rel_path.lower()
    if low.endswith(_LOCALE_SUFFIXES):
        return True
    parts = low.split("/")
    return any(
        p in ("i18n", "l10n", "locale", "locales", "translations", "messages") for p in parts
    )


def extract_call_arg_literals(text: str, *, max_literals: int = 24) -> list[str]:
    if not text:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for pat in (_CALL_ARG_LITERAL_RE, _CALL_ANY_LITERAL_RE):
        for m in pat.finditer(text):
            val = m.group(2)
            if val in seen or not _is_candidate_channel_literal(val):
                continue
            seen.add(val)
            out.append(val)
            if len(out) >= max_literals:
                return out
    return out


def _enclosing_symbol_for_line(
    snap: Any,
    rel_path: str,
    line_no: int,
) -> str:
    row = snap.conn.execute(
        "SELECT n.qualname FROM files f JOIN nodes n ON n.file_id = f.file_id "
        "WHERE f.path = ? AND +n.kind = ? AND n.line_start <= ? AND n.line_end >= ? "
        "ORDER BY (n.line_end - n.line_start) ASC, n.line_start DESC LIMIT 1",
        (rel_path, int(NodeKind.SYMBOL), line_no, line_no),
    ).fetchone()
    if row and row[0]:
        return str(row[0])
    return rel_path.rsplit("/", 1)[-1]


def _find_call_literal_line(text: str, literal: str) -> int:
    q1 = f'"{literal}"'
    q2 = f"'{literal}'"
    for idx, ln in enumerate(text.splitlines(), 1):
        if "(" in ln and (q1 in ln or q2 in ln):
            return idx
    for idx, ln in enumerate(text.splitlines(), 1):
        if q1 in ln or q2 in ln:
            return idx
    return 0


def find_shared_literal_links(
    snap: Any,
    *,
    seed_paths: list[str],
    seed_texts: dict[str, str] | None = None,
    pool_paths: set[str] | None = None,
    min_df: int = 2,
    max_df: int = 8,
    max_links: int = 4,
    deadline: float | None = None,
) -> list[tuple[str, str, str, str, str, str]]:
    if not seed_paths or max_links <= 0:
        return []
    texts: dict[str, str] = dict(seed_texts or {})
    seed_set = set(seed_paths)
    cand_to_seeds: dict[str, list[str]] = {}
    for sp in seed_paths[:3]:
        if deadline is not None and time.perf_counter() >= deadline:
            break
        if is_secret_relative_path(sp) or _is_locale_or_data_path(sp):
            continue
        txt = texts.get(sp)
        if txt is None:
            try:
                src = snap.read_source(sp)
                txt = src.text or ""
                texts[sp] = txt
            except Exception:
                continue
        if len(txt) > 262_144:
            txt = txt[:262_144]
        for lit in extract_call_arg_literals(txt):
            cand_to_seeds.setdefault(lit, []).append(sp)

    if not cand_to_seeds:
        return []

    def _priority(lit: str) -> tuple[int, int, str]:
        has_delim = 0 if (":" in lit or "." in lit) else 1
        return (has_delim, -len(lit), lit)

    edges: list[tuple[str, str, str, str, str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()
    pool = pool_paths or set()
    for lit in sorted(cand_to_seeds, key=_priority)[:16]:
        if deadline is not None and time.perf_counter() >= deadline:
            break
        fts_q = 'literals:"' + lit.replace('"', '""') + '"'
        try:
            rows = snap.conn.execute(
                "SELECT fi.path FROM fts_files f JOIN files fi ON fi.file_id = f.rowid "
                "WHERE fts_files MATCH ? LIMIT ?",
                (fts_q, max_df + 12),
            ).fetchall()
        except Exception:
            continue
        matched_paths: list[str] = []
        for (mp,) in rows:
            rel_p = str(mp)
            if (
                is_secret_relative_path(rel_p)
                or is_test_path(rel_p)
                or is_doc_path(rel_p)
                or is_vendor_or_example_path(rel_p)
                or _is_locale_or_data_path(rel_p)
            ):
                continue
            if rel_p not in matched_paths:
                matched_paths.append(rel_p)
        if not (min_df <= len(matched_paths) <= max_df):
            continue

        matched_paths.sort(key=lambda p: (0 if p in pool else 1, p))
        for sp in cand_to_seeds[lit]:
            if len(edges) >= max_links:
                return edges
            sp_txt = texts.get(sp, "")
            src_ln = _find_call_literal_line(sp_txt, lit)
            if src_ln <= 0:
                continue
            src_qual = _enclosing_symbol_for_line(snap, sp, src_ln)
            for peer in matched_paths:
                if peer == sp or peer in seed_set and (peer, sp) in seen_pairs:
                    continue
                if (sp, peer) in seen_pairs:
                    continue
                if deadline is not None and time.perf_counter() >= deadline:
                    return edges
                try:
                    peer_txt = texts.get(peer)
                    if peer_txt is None:
                        p_src = snap.read_source(peer)
                        peer_txt = p_src.text or ""
                        if len(peer_txt) > 262_144:
                            continue
                        texts[peer] = peer_txt
                except Exception:
                    continue
                q1 = f'"{lit}"'
                q2 = f"'{lit}'"
                if not any("(" in ln and (q1 in ln or q2 in ln) for ln in peer_txt.splitlines()):
                    continue
                dst_ln = _find_call_literal_line(peer_txt, lit)
                dst_qual = _enclosing_symbol_for_line(snap, peer, max(1, dst_ln))
                seen_pairs.add((sp, peer))
                edges.append((src_qual, sp, "SHARED_LITERAL", dst_qual, peer, "i"))
                if len(edges) >= max_links:
                    return edges
    return edges


__all__ = [
    "extract_call_arg_literals",
    "find_shared_literal_links",
]
