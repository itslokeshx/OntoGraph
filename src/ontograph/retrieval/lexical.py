"""Snapshot-safe exact dictionaries, safe FTS5 grammar, and BM25 lexical retrieval."""

from __future__ import annotations

import hashlib
import math
import posixpath
import re
import sqlite3
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from ontograph.extractors.web import normalize_route
from ontograph.graph.ontology import NodeKind
from ontograph.snapshots import SnapshotHandle
from ontograph.storage.source_store import line_starts_from_bytes

# Default field weights (verified column order in fts_files: path, identifiers, literals, body).
PLAIN_BM25_WEIGHTS: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0)
WEIGHTED_BM25_WEIGHTS: tuple[float, float, float, float] = (5.0, 4.0, 3.0, 1.0)

_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_ALNUM_BOUNDARY_RE = re.compile(r"(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])")
_DIAG_CODE_TOKEN_RE = re.compile(
    r"^(?:TS\d{3,6}|E\d{4,5}|ORA\d{4,5}|HTTP[45]\d{2}|[0-9]{2}[A-Z][0-9A-Z]{2})$",
    re.IGNORECASE,
)
_DIAG_NUM_CTX_PREV: frozenset[str] = frozenset(
    {"http", "status", "code", "sqlstate", "errno", "error", "exit", "signal", "ora"}
)
_GENERIC_CODE_TERMS: frozenset[str] = frozenset(
    {"get", "set", "data", "request", "handler", "process", "error", "value", "item", "info"}
)
_TOKEN_EXTRACT_RE = re.compile(r"[^\s,;:(){}\[\]<>\"'`|!?=+*&^%$#@~]+")
_IDENT_PART_RE = re.compile(r"[0-9A-Za-z_]+", re.UNICODE)
_MAX_QUERY_TERMS = 32
_MAX_TERM_LEN = 80
_LOG_NOISE_ISO_TS_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\b")
_LOG_NOISE_TIME_RE = re.compile(r"\b\d{2}:\d{2}:\d{2}(?:[.,]\d{1,6})?\b")
_LOG_NOISE_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_LOG_NOISE_HEX_RE = re.compile(r"\b0x[0-9a-fA-F]{4,}\b")
_LOG_NOISE_IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?\b")
_LOG_MULTILINE_BOILERPLATE: frozenset[str] = frozenset(
    {
        "info",
        "debug",
        "trace",
        "warn",
        "warning",
        "utc",
        "gmt",
        "stdout",
        "stderr",
        "localhost",
        "timestamp",
        "level",
        "logger",
        "heartbeat",
        "healthcheck",
        "ok",
        "pid",
        "tid",
        "ms",
        "redacted",
        "ts",
        "uuid",
    }
)
_LINE_ERR_PRIO_RE = re.compile(
    r"(?i)\b(error|exception|fatal|panic|failed|failure|timeout|timed\s+out|"
    r"refused|denied|rejected|expired|corrupt|invalid|missing|deadlock|"
    r"caused\s+by|traceback|uncaught|unhandled|http\s*[45]\d{2}|"
    r"status(?:_code)?\s*[=:]\s*[45]\d{2}|ts\d{4,5}|err_[a-z0-9_]+)\b"
)
_LINE_FRAME_PRIO_RE = re.compile(
    r'(?:File "[^"]+", line \d+|^\s*at\s+\S+|\.[cm]?[jt]sx?:\d+|'
    r"\.(?:py|go|rs|java|kt|rb|php|cpp|c|h):\d+)"
)
_LINE_ROUTE_PRIO_RE = re.compile(
    r"\b(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+/[A-Za-z0-9_./:{}\[\]-]+"
)
_LINE_ROUTINE_RE = re.compile(
    r"(?i)^\s*(?:\[?(?:info|debug|trace)\]?[\s:|>-]|"
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\s+\[?(?:info|debug|trace)\]?\b)"
)
_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "but",
        "not",
        "are",
        "was",
        "were",
        "have",
        "has",
        "had",
        "can",
        "will",
        "into",
        "after",
        "before",
        "when",
        "where",
        "what",
        "why",
        "how",
        "still",
        "shows",
        "show",
        "our",
        "your",
        "their",
        "its",
        "about",
        "of",
        "in",
        "on",
        "at",
        "to",
        "by",
        "as",
        "is",
        "it",
        "or",
        "an",
        "be",
        "do",
        "no",
        "so",
        "up",
        "if",
        "we",
        "he",
        "me",
        "my",
        "out",
        "off",
        "all",
        "any",
        "few",
        "too",
        "who",
        "via",
        "per",
        "also",
        "been",
        "being",
        "both",
        "does",
        "did",
        "each",
        "even",
        "here",
        "just",
        "more",
        "most",
        "much",
        "must",
        "only",
        "onto",
        "over",
        "same",
        "some",
        "such",
        "than",
        "them",
        "then",
        "they",
        "very",
        "again",
        "always",
        "could",
        "never",
        "often",
        "other",
        "quite",
        "since",
        "there",
        "these",
        "those",
        "under",
        "until",
        "using",
        "while",
        "would",
        "across",
        "already",
        "although",
        "another",
        "because",
        "between",
        "during",
        "either",
        "however",
        "instead",
        "might",
        "rather",
        "really",
        "should",
        "through",
        "toward",
        "towards",
        "usually",
        "whether",
        "within",
        "without",
        "actually",
        "especially",
        "sometimes",
        "successfully",
        "though",
        "seem",
        "seems",
        "seemed",
        "almost",
        "something",
        "anything",
        "everything",
        "nothing",
        "doesn",
        "isn",
        "won",
        "don",
        "wasn",
        "weren",
        "hasn",
        "haven",
        "couldn",
        "wouldn",
        "shouldn",
        "didn",
        "aren",
        "fails",
        "failing",
        "broken",
        "wrong",
        "expected",
        "actual",
        "happens",
        "returns",
        "causing",
        "problem",
        "missing",
        "appears",
        "looks",
        "gives",
        "takes",
        "makes",
        "keeps",
        "tries",
        "needs",
        "wants",
        "please",
        "bug",
        "issue",
    }
)
_CODE_ABBREV_MAP: dict[str, tuple[str, ...]] = {
    "cfg": ("config", "configuration"),
    "config": ("cfg",),
    "auth": ("authenticate", "authentication"),
    "err": ("error",),
    "msg": ("message",),
    "req": ("request",),
    "resp": ("response",),
    "ctx": ("context",),
    "db": ("database",),
    "env": ("environment",),
    "fn": ("function",),
    "func": ("function",),
    "idx": ("index",),
    "impl": ("implement",),
    "init": ("initialize",),
    "len": ("length",),
    "num": ("number",),
    "param": ("parameter",),
    "pkg": ("package",),
    "prev": ("previous",),
    "repo": ("repository",),
    "src": ("source",),
    "str": ("string",),
    "sync": ("synchronize",),
    "tmp": ("temporary",),
    "temp": ("temporary",),
    "tx": ("transaction",),
    "txn": ("transaction",),
    "val": ("value",),
}
_NO_SINGULAR_SUFFIXES: tuple[str, ...] = ("ss", "us", "is", "os", "as", "ics", "ies")
_SINGULAR_EXACT_GUARD: frozenset[str] = frozenset(
    {
        "alias",
        "always",
        "basis",
        "boss",
        "cors",
        "does",
        "goes",
        "https",
        "less",
        "loss",
        "mass",
        "miss",
        "pass",
        "plus",
        "redis",
        "series",
        "status",
        "this",
        "thus",
    }
)
_DOC_TOKEN_SPLIT_RE = re.compile(r"[^\W]+", re.UNICODE)


def _add_unique(out: list[str], seen: set[str], value: str) -> None:
    low = value.lower()
    if len(low) >= 3 and low not in _STOPWORDS and low not in seen:
        seen.add(low)
        out.append(value)


def split_code_identifier(token: str) -> tuple[str, ...]:
    """Split a code identifier into normalized parts preserving acronyms & alnum transitions."""
    if not token:
        return ()
    out: list[str] = []
    seen: set[str] = set()
    for seg in re.split(r"(?:::|->|[\\/:\-.]+)", token):
        p = seg.strip("_")
        if not p or len(p) > _MAX_TERM_LEN:
            continue
        for sub_raw in _CAMEL_RE.sub(" ", p).split():
            for sub in sub_raw.split("_"):
                sub_c = sub.strip()
                if not sub_c:
                    continue
                low_s = sub_c.lower()
                if low_s not in seen:
                    seen.add(low_s)
                    out.append(sub_c)
                if not _DIAG_CODE_TOKEN_RE.match(sub_c):
                    for apart in _ALNUM_BOUNDARY_RE.sub(" ", sub_c).split():
                        alow = apart.lower()
                        if len(alow) >= 2 and alow not in seen:
                            seen.add(alow)
                            out.append(apart)
    return tuple(out)


def expand_query_morph_variants(term: str) -> tuple[str, ...]:
    if not term or len(term) < 4 or not term.isascii() or not term.isalpha():
        return (term,) if term else ()
    if term != term.lower() and not (term[0].isupper() and term[1:].islower()):
        return (term,)
    low = term.lower()
    if low in _SINGULAR_EXACT_GUARD:
        return (term,)
    out: list[str] = [term]
    seen: set[str] = {low}
    for alias in _CODE_ABBREV_MAP.get(low, ()):
        _add_unique(out, seen, alias)
    if (
        (low.endswith("ies") and len(low) >= 5 and low != "cookies")
        or (low.endswith("ied") and len(low) >= 5)
    ):
        _add_unique(out, seen, low[:-3] + "y")
    elif low in ("statuses", "aliases") or (
        (low.endswith("sses") and len(low) >= 6)
        or (low.endswith(("shes", "tches", "nches", "xes", "zes")) and len(low) >= 5)
    ):
        _add_unique(out, seen, low[:-2])
    elif (
        low.endswith("s")
        and not low.endswith(_NO_SINGULAR_SUFFIXES)
        and len(low) >= 4
    ):
        _add_unique(out, seen, low[:-1])
    if len(low) >= 6 and low.endswith("ing"):
        base = low[:-3]
        if len(base) >= 4 and base[-1] == base[-2] and base[-1] not in "lsz":
            _add_unique(out, seen, base[:-1])
        elif len(base) >= 3:
            _add_unique(out, seen, base)
            if base[-1] not in "aeiouy":
                _add_unique(out, seen, base + "e")
    elif len(low) >= 5 and low.endswith("ed"):
        base = low[:-2]
        if len(base) >= 4 and base[-1] == base[-2] and base[-1] not in "lsz":
            _add_unique(out, seen, base[:-1])
        elif len(base) >= 3:
            _add_unique(out, seen, base)
            if base[-1] not in "aeiouy":
                _add_unique(out, seen, base + "e")
    elif len(low) >= 6 and low.endswith(("ly", "al")):
        _add_unique(out, seen, low[:-2])
    elif len(low) >= 6 and low.endswith("er") and low not in ("server", "caller", "helper"):
        base = low[:-2]
        if len(base) >= 4:
            _add_unique(out, seen, base)
            if base[-1] not in "aeiouy":
                _add_unique(out, seen, base + "e")
    elif len(low) >= 8 and low.endswith(("ization", "isation")):
        _add_unique(out, seen, low[:-5] + "e")
    elif len(low) >= 8 and low.endswith("ation"):
        base5 = low[:-5]
        if len(base5) >= 4 and base5[-1] in "rvzsnml":
            _add_unique(out, seen, base5 + "e")
        else:
            _add_unique(out, seen, low[:-3] + "e")
            if len(base5) >= 4 and base5[-1] not in "aeiou":
                _add_unique(out, seen, base5)
    elif len(low) >= 7 and low.endswith("tion"):
        base3 = low[:-3]
        if base3.endswith(("ct", "pt", "rt", "st", "nt")):
            _add_unique(out, seen, base3)
        elif len(base3) >= 4:
            _add_unique(out, seen, base3 + "e")
    elif len(low) >= 7 and low.endswith("ssion"):
        _add_unique(out, seen, low[:-3])
    elif len(low) >= 7 and low.endswith(("ment", "ness", "able", "ible")):
        base = low[:-4]
        if len(base) >= 4:
            _add_unique(out, seen, base)
    elif len(low) >= 6 and low.endswith("ity") or len(low) >= 6 and low.endswith(("ize", "ify")):
        _add_unique(out, seen, low[:-3])
    return tuple(out)


def derive_recovery_prefixes(terms: tuple[str, ...], *, max_prefixes: int = 8) -> tuple[str, ...]:
    prefixes: list[str] = []
    seen: set[str] = set()
    suffixes = (
        "ingly",
        "edly",
        "ation",
        "tion",
        "sion",
        "ment",
        "ness",
        "able",
        "ible",
        "ing",
        "ies",
        "ied",
        "ers",
        "ed",
        "es",
        "er",
        "ly",
        "al",
        "s",
    )
    for raw in terms:
        if not raw.isascii() or not raw.isalpha() or len(raw) < 5:
            continue
        if raw != raw.lower() and not (raw[0].isupper() and raw[1:].islower()):
            continue
        low = raw.lower()
        if low in _STOPWORDS or low in _SINGULAR_EXACT_GUARD:
            continue
        stem = low
        for suf in suffixes:
            if low.endswith(suf) and len(low) - len(suf) >= 4:
                stem = low[: -len(suf)]
                break
        if len(stem) >= 5 and stem.endswith("e") and stem[-2] not in "aeiouy":
            stem = stem[:-1]
        if len(stem) >= 4 and stem not in _STOPWORDS and stem not in seen:
            seen.add(stem)
            prefixes.append(stem)
            if len(prefixes) >= max_prefixes:
                break
    return tuple(prefixes)


def _extract_doc_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for raw in set(_DOC_TOKEN_SPLIT_RE.findall(text)):
        low = raw.lower()
        tokens.add(low)
        if "_" in raw:
            for part in raw.split("_"):
                if part:
                    tokens.add(part.lower())
        if low != raw:
            for sub in _CAMEL_RE.sub(" ", raw.replace("_", " ")).split():
                if sub:
                    tokens.add(sub.lower())
    return tokens


@dataclass(frozen=True)
class ExactMatch:
    """Exact dictionary hit tied to a pinned snapshot generation."""

    file_id: int
    path: str
    language: str
    sha256: str
    parse_status: str
    match_kind: str  # "explicit_path" | "stack_frame" | "exact_symbol" | "exact_route" | "literal"
    anchor_text: str
    ambiguous: bool
    node_id: int | None = None
    symbol_key: str | None = None
    source_byte_span: tuple[int, int] | None = None
    source_line_span: tuple[int, int] | None = None
    log_byte_span: tuple[int, int] | None = None
    log_line: int | None = None


@dataclass(frozen=True)
class LexicalHit:
    """BM25 lexical search result with deterministic rank and true matched fields."""

    file_id: int
    path: str
    language: str
    sha256: str
    parse_status: str
    raw_bm25: float  # SQLite FTS5 BM25: lower (more negative) is better!
    rank: int  # 1-based rank
    norm_score: float  # [0, 1] normalized within returned batch
    matched_fields: tuple[str, ...]
    matched_terms: tuple[str, ...]
    sample_byte_span: tuple[int, int] | None = None
    sample_line_span: tuple[int, int] | None = None


@dataclass(frozen=True)
class LexicalSearchOutput:
    """Full lexical response including query terms, expression, coverage, and ties."""

    hits: list[LexicalHit] = field(default_factory=list)
    query_terms: tuple[str, ...] = ()
    fts_expr: str = ""
    total_indexed_files: int = 0
    total_fts_docs: int = 0
    missing_fts_count: int = 0
    matched_term_fraction: float = 0.0
    query_duration_ms: float = 0.0
    exhausted: bool = False
    all_bm25_by_id: dict[int, float] = field(default_factory=dict)


def _is_pure_noise_number(token: str) -> bool:
    if not (token.isascii() and token.isdigit()):
        return False
    val = int(token)
    return not (400 <= val <= 599)


def _strip_log_noise(text: str) -> str:
    s = _LOG_NOISE_ISO_TS_RE.sub(" ", text)
    s = _LOG_NOISE_TIME_RE.sub(" ", s)
    s = _LOG_NOISE_UUID_RE.sub(" ", s)
    s = _LOG_NOISE_HEX_RE.sub(" ", s)
    s = _LOG_NOISE_IP_RE.sub(" ", s)
    return s


def _prioritize_multiline_lines(raw_text: str) -> list[str]:
    """Reorder multi-line queries/logs so error, route, frame, and rare anomaly lines lead."""
    raw_lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    if len(raw_lines) < 4:
        return raw_lines
    tpl_counts: dict[str, int] = {}
    normed: list[str] = []
    for ln in raw_lines:
        t = re.sub(r"\d+", "<N>", _strip_log_noise(ln)).strip().lower()[:120]
        normed.append(t)
        tpl_counts[t] = tpl_counts.get(t, 0) + 1
    scored: list[tuple[int, int, str]] = []
    seen_tpl: set[str] = set()
    for idx, (ln, tpl) in enumerate(zip(raw_lines, normed, strict=True)):
        if tpl in seen_tpl and tpl_counts[tpl] >= 3:
            continue
        seen_tpl.add(tpl)
        is_routine = bool(_LINE_ROUTINE_RE.match(ln))
        has_err = bool(_LINE_ERR_PRIO_RE.search(ln))
        has_frame = bool(_LINE_FRAME_PRIO_RE.search(ln))
        has_route = bool(_LINE_ROUTE_PRIO_RE.search(ln))
        has_quote = '"' in ln or "'" in ln
        cnt = tpl_counts[tpl]
        sc = 0
        if has_err:
            sc += 120
        if has_frame:
            sc += 100
        if has_route:
            sc += 80
        if has_quote and not is_routine:
            sc += 35
        if idx < 2 and not is_routine and not _LOG_NOISE_ISO_TS_RE.match(ln):
            sc += 65
        if cnt <= 2 and not is_routine:
            sc += 40
        if is_routine and not has_err:
            sc -= 90
        if cnt >= 4 and not has_err:
            sc -= 60
        scored.append((-sc, idx, _strip_log_noise(ln)))
    scored.sort(key=lambda item: (item[0], item[1]))
    return [ln for _neg, _idx, ln in scored]


def tokenize_query_terms(raw_text: str, *, include_stopwords: bool = False) -> tuple[str, ...]:
    """Deterministic Unicode + camelCase/snake_case/kebab-case/path/error-code tokenizer."""
    if not raw_text:
        return ()
    non_empty_lines = [ln for ln in raw_text.splitlines() if ln.strip()]
    is_multiline_log = len(non_empty_lines) >= 4
    text_to_scan = (
        "\n".join(_prioritize_multiline_lines(raw_text))
        if is_multiline_log
        else _LOG_NOISE_ISO_TS_RE.sub(" ", raw_text)
    )
    out: list[str] = []
    seen: set[str] = set()
    prev_low = ""
    for chunk in _TOKEN_EXTRACT_RE.findall(text_to_scan):
        cleaned = chunk.strip("._-:/\\")
        if not cleaned:
            continue
        # Split paths/URLs/dotted/namespaced identifiers before checking _MAX_TERM_LEN.
        for part in re.split(r"(?:::|->|[\\/:\-.]+)", cleaned):
            p = part.strip("_")
            if not p or len(p) > _MAX_TERM_LEN:
                continue
            low_p = p.lower()
            is_diag_num = p.isdigit() and (
                not _is_pure_noise_number(p)
                or prev_low in _DIAG_NUM_CTX_PREV
                or (len(p) == 5 and prev_low == "sqlstate")
            )
            if is_multiline_log and (
                low_p in _LOG_MULTILINE_BOILERPLATE
                or (p.isdigit() and not is_diag_num)
            ):
                prev_low = low_p
                continue
            if (
                (include_stopwords or low_p not in _STOPWORDS)
                and low_p not in seen
                and (len(low_p) >= 2 or (low_p.isdigit() and not is_multiline_log))
            ):
                seen.add(low_p)
                out.append(p)
            # Split camelCase / PascalCase / snake_case / mixed alphanumeric transitions.
            for sub_c in split_code_identifier(p):
                low_s = sub_c.lower()
                if is_multiline_log and (
                    low_s in _LOG_MULTILINE_BOILERPLATE
                    or (
                        sub_c.isdigit()
                        and _is_pure_noise_number(sub_c)
                        and prev_low not in _DIAG_NUM_CTX_PREV
                    )
                ):
                    continue
                if (
                    len(low_s) >= 2
                    and (include_stopwords or low_s not in _STOPWORDS)
                    and low_s not in seen
                ):
                    seen.add(low_s)
                    out.append(sub_c)
            prev_low = low_p
            if len(out) >= _MAX_QUERY_TERMS:
                return tuple(out[:_MAX_QUERY_TERMS])
    return tuple(out[:_MAX_QUERY_TERMS])


def distill_log_query_terms(diag: Any, *, max_terms: int = 24) -> tuple[str, ...]:
    """Extract high-signal FTS & span-selection terms from all distilled diagnostic channels."""
    if diag is None or max_terms <= 0:
        return ()
    parts: list[str] = []
    parts.extend(str(x) for x in (getattr(diag, "error_codes", ()) or ())[:8])
    parts.extend(str(x) for x in (getattr(diag, "failing_tests", ()) or ())[:4])
    parts.extend(str(x) for x in (getattr(diag, "exception_chain", ()) or ())[:6])
    parts.extend(str(x) for x in (getattr(diag, "error_messages", ()) or ())[:10])
    for item in (getattr(diag, "http_routes", ()) or ())[:8]:
        if isinstance(item, (tuple, list)) and len(item) >= 2:
            parts.append(str(item[1]))
    parts.extend(str(x) for x in (getattr(diag, "literals", ()) or ())[:12])
    parts.extend(str(x) for x in (getattr(diag, "rare_templates", ()) or ())[:8])
    if not parts:
        return ()
    cleaned_blob = "\n".join(_strip_log_noise(p) for p in parts if p)
    terms: list[str] = []
    seen: set[str] = set()
    for tok in tokenize_query_terms(cleaned_blob):
        low = tok.lower()
        if low in _LOG_MULTILINE_BOILERPLATE or _is_pure_noise_number(low):
            continue
        if low in seen:
            continue
        seen.add(low)
        terms.append(tok)
        if len(terms) >= max_terms:
            break
    return tuple(terms)


def build_literal_safe_fts_expr(
    terms: tuple[str, ...],
    *,
    operator: str = "OR",
    max_terms: int = 24,
) -> str:
    """Build an injection-proof FTS5 MATCH expression strictly quoting every token."""
    use_and = operator.upper() == "AND"
    op = " AND " if use_and else " OR "
    clauses: list[str] = []
    seen: set[str] = set()
    max_total_clauses = max_terms * 3
    total_quoted = 0
    for raw in terms:
        if not raw:
            continue
        # Preserve Phase 5E single-literal collapsing on injection metacharacters while keeping
        # clean multi-part diagnostics ("HTTP 502", "SQLSTATE[42P01]") as distinct quoted terms.
        cleaned_raw = raw.replace("\x00", "")
        if any(ch in cleaned_raw for ch in ('"', "'", ";", "=", "*", "^", "(", ")")):
            collapsed = re.sub(r"[^\w]", "", cleaned_raw)
            pieces = [collapsed] if collapsed else []
        else:
            pieces = re.findall(r"\w+", cleaned_raw)
        for clean in pieces:
            if not clean or len(clean) > _MAX_TERM_LEN:
                continue
            low_clean = clean.lower()
            morph_cands = (
                (clean,)
                if low_clean in _GENERIC_CODE_TERMS
                else expand_query_morph_variants(clean)[:3]
            )
            variants: list[str] = []
            for cand in morph_cands:
                key = cand.lower()
                if key in seen:
                    continue
                seen.add(key)
                variants.append(f'"{cand}"')
                total_quoted += 1
                if total_quoted >= max_total_clauses:
                    break
            if variants:
                if use_and and len(variants) > 1:
                    clauses.append("(" + " OR ".join(variants) + ")")
                else:
                    clauses.extend(variants)
            if len(clauses) >= max_total_clauses or total_quoted >= max_total_clauses:
                break
        if len(clauses) >= max_total_clauses or total_quoted >= max_total_clauses:
            break
    return op.join(clauses)


def _line_to_file_byte_span(
    snap: SnapshotHandle,
    sha256: str,
    line_start: int,
    line_end: int,
) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
    """Compute true file-relative [byte_start, byte_end) from archived CAS bytes."""
    if line_start < 1:
        return None, None
    try:
        raw = snap.source_store.recover_bytes(sha256)
    except Exception:
        return None, None
    starts = line_starts_from_bytes(raw)
    n_lines = len(starts)
    if line_start > n_lines:
        return None, None
    le = min(max(line_start, line_end), n_lines)
    bs = starts[line_start - 1]
    be = starts[le] if le < n_lines else len(raw)
    return (bs, be), (line_start, le)


def check_fts_readiness(conn: sqlite3.Connection) -> tuple[int, int, int]:
    """Return (total_files, total_fts_docs, missing_fts_docs)."""
    files_n = int(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0])
    docs_n = int(conn.execute("SELECT COUNT(*) FROM fts_docs").fetchone()[0])
    missing = int(
        conn.execute(
            "SELECT COUNT(*) FROM files f LEFT JOIN fts_docs d ON d.file_id = f.file_id "
            "WHERE d.file_id IS NULL"
        ).fetchone()[0]
    )
    return files_n, docs_n, missing


def _normalize_bm25_scores(raw_scores: list[float]) -> list[float]:
    """Map FTS5 BM25 (more negative = better) into deterministic [0, 1] scores."""
    if not raw_scores:
        return []
    mags = [-s if math.isfinite(s) else 0.0 for s in raw_scores]
    lo = min(mags)
    hi = max(mags)
    if hi - lo <= 1e-12:
        return [1.0 if hi > 0 else 0.5 for _ in mags]
    return [max(0.0, min(1.0, (m - lo) / (hi - lo))) for m in mags]


_FTS_READINESS_LOCK = threading.Lock()
_FTS_READINESS_CACHE: OrderedDict[tuple[str, int, str], tuple[int, int, int]] = OrderedDict()
_FTS_READINESS_MAX = 16


def _cached_fts_readiness(snap: SnapshotHandle) -> tuple[int, int, int]:
    """Return exact `(files_n, docs_n, missing)`, cached per immutable published snapshot."""
    snap_id = str(getattr(snap, "snapshot_id", ""))
    cdir = getattr(snap, "cache_dir", None)
    gen = int(getattr(snap, "generation", 0))
    if not snap_id.startswith("gen:") or cdir is None or gen <= 0:
        return check_fts_readiness(snap.conn)
    key = (str(cdir), gen, snap_id)
    with _FTS_READINESS_LOCK:
        hit = _FTS_READINESS_CACHE.get(key)
        if hit is not None:
            _FTS_READINESS_CACHE.move_to_end(key)
            return hit
    res = check_fts_readiness(snap.conn)
    with _FTS_READINESS_LOCK:
        while len(_FTS_READINESS_CACHE) >= _FTS_READINESS_MAX:
            _FTS_READINESS_CACHE.popitem(last=False)
        _FTS_READINESS_CACHE[key] = res
    return res


_MATCH_LOCK = threading.Lock()
_MATCH_MASKS: OrderedDict[bytes, tuple[float, int]] = OrderedDict()


_ALNUM_CHARS: frozenset[str] = frozenset(
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
)


def _variant_in_doc_fast(value: str, lowered: str, variant_low: str) -> bool:
    pos = lowered.find(variant_low, 0)
    if pos == -1:
        return False
    n = len(value)
    vlen = len(variant_low)
    alnum = _ALNUM_CHARS
    while pos != -1:
        left_ok = (
            pos == 0
            or (value[pos - 1] not in alnum)
            or (
                value[pos].isupper()
                and (
                    value[pos - 1].islower()
                    or value[pos - 1].isdigit()
                    or (pos + 1 < n and value[pos + 1].islower())
                )
            )
        )
        if left_ok:
            end_p = pos + vlen
            right_ok = (
                end_p == n
                or (value[end_p] not in alnum)
                or (
                    value[end_p].isupper()
                    and (
                        value[end_p - 1].islower()
                        or value[end_p - 1].isdigit()
                        or (end_p + 1 < n and value[end_p + 1].islower())
                    )
                )
            )
            if right_ok:
                return True
        pos = lowered.find(variant_low, pos + 1)
    return False


def _field_mask(
    value: str,
    variants: list[tuple[str, tuple[str, ...]]],
    scope: bytes,
    *,
    cache_id: str = "",
    skip_bits: int = 0,
) -> int:
    if not value:
        return 0
    key: bytes | None = None
    if len(value) >= 1024 and len(variants) <= 64 and skip_bits == 0:
        raw_k = cache_id.encode("ascii", "ignore") if cache_id else value.encode()
        key = hashlib.blake2b(scope + raw_k, digest_size=16).digest()
        with _MATCH_LOCK:
            cached = _MATCH_MASKS.get(key)
            if cached is not None and cached[0] > time.monotonic():
                _MATCH_MASKS.move_to_end(key)
                return cached[1]
    lowered = value.lower()
    if len(value) <= 2048:
        possible = [(i, vs) for i, (_, vs) in enumerate(variants) if any(v in lowered for v in vs)]
        if not possible:
            mask = 0
        elif value.isascii():
            mask = sum(
                1 << i
                for i, vs in possible
                if any(_variant_in_doc_fast(value, lowered, v) for v in vs)
            )
        else:
            tokens = _extract_doc_tokens(value)
            mask = sum(1 << i for i, vs in possible if any(v in tokens for v in vs))
    else:
        mask = 0
        need_any_hit = skip_bits != 0
        for i, (_, vs) in enumerate(variants):
            bit = 1 << i
            if skip_bits & bit:
                if need_any_hit and any(_variant_in_doc_fast(value, lowered, v) for v in vs):
                    mask |= bit
                    need_any_hit = False
                continue
            if any(_variant_in_doc_fast(value, lowered, v) for v in vs):
                mask |= bit
                need_any_hit = False
    if key is not None:
        with _MATCH_LOCK:
            _MATCH_MASKS[key] = (time.monotonic() + 60, mask)
            if len(_MATCH_MASKS) > 2048:
                _MATCH_MASKS.popitem(last=False)
    return mask


def run_fts_bm25(
    snap: SnapshotHandle,
    query_text: str,
    *,
    limit: int = 160,
    weights: tuple[float, float, float, float] = WEIGHTED_BM25_WEIGHTS,
    operator: str = "OR",
    relaxed_terms: tuple[str, ...] | None = None,
    include_tests: bool = True,
    include_docs: bool = True,
    deadline_monotonic: float | None = None,
    cancel_event: threading.Event | None = None,
) -> LexicalSearchOutput:
    """Run parameterized weighted or plain BM25 search over the pinned snapshot."""
    import time

    from ontograph.retrieval.policy import scoped_sqlite_interrupt

    t0 = time.perf_counter()
    if (cancel_event is not None and cancel_event.is_set()) or (
        deadline_monotonic is not None and time.monotonic() >= deadline_monotonic
    ):
        return LexicalSearchOutput(
            hits=[],
            query_terms=(),
            fts_expr="",
            query_duration_ms=(time.perf_counter() - t0) * 1000.0,
        )
    files_n, docs_n, missing = _cached_fts_readiness(snap)
    terms = relaxed_terms if relaxed_terms is not None else tokenize_query_terms(query_text)
    fts_expr = build_literal_safe_fts_expr(terms, operator=operator)
    if limit <= 0 or not fts_expr:
        return LexicalSearchOutput(
            hits=[],
            query_terms=terms,
            fts_expr=fts_expr,
            total_indexed_files=files_n,
            total_fts_docs=docs_n,
            missing_fts_count=missing,
            matched_term_fraction=0.0,
            query_duration_ms=(time.perf_counter() - t0) * 1000.0,
        )

    w_p, w_i, w_l, w_b = weights
    fetch_cap = limit if (include_tests and include_docs) else min(max(limit * 3, 200), 2000)
    raw_fts_rows: list[Any] = []
    try:
        with scoped_sqlite_interrupt(
            snap.conn, deadline_monotonic=deadline_monotonic, cancel_event=cancel_event
        ):
            if docs_n > 5000:
                sql_cap = min(max(fetch_cap, 2048), 5000)
                raw_fts_rows = list(
                    snap.conn.execute(
                        "SELECT rowid, bm25(fts_files, ?, ?, ?, ?) AS s FROM fts_files "
                        "WHERE fts_files MATCH ? ORDER BY s ASC, rowid ASC LIMIT ?",
                        (w_p, w_i, w_l, w_b, fts_expr, sql_cap),
                    ).fetchall()
                )
            else:
                raw_fts_rows = list(
                    snap.conn.execute(
                        "SELECT rowid, bm25(fts_files, ?, ?, ?, ?) "
                        "FROM fts_files WHERE fts_files MATCH ?",
                        (w_p, w_i, w_l, w_b, fts_expr),
                    ).fetchall()
                )
            if include_docs:
                from ontograph.storage.fts import has_doc_fts_table

                if has_doc_fts_table(snap.conn):
                    if docs_n > 5000:
                        sql_cap_d = min(max(fetch_cap, 2048), 5000)
                        doc_fts_rows = snap.conn.execute(
                            "SELECT rowid, bm25(fts_doc_files, ?, ?, ?, ?) AS s "
                            "FROM fts_doc_files WHERE fts_doc_files MATCH ? "
                            "ORDER BY s ASC, rowid ASC LIMIT ?",
                            (w_p, w_i, w_l, w_b, fts_expr, sql_cap_d),
                        ).fetchall()
                    else:
                        doc_fts_rows = snap.conn.execute(
                            "SELECT rowid, bm25(fts_doc_files, ?, ?, ?, ?) "
                            "FROM fts_doc_files WHERE fts_doc_files MATCH ?",
                            (w_p, w_i, w_l, w_b, fts_expr),
                        ).fetchall()
                    seen_r = {int(r[0]) for r in raw_fts_rows}
                    for dr in doc_fts_rows:
                        if int(dr[0]) not in seen_r:
                            raw_fts_rows.append(dr)
                            seen_r.add(int(dr[0]))
    except sqlite3.OperationalError as exc:
        if "interrupt" in str(exc).lower():
            return LexicalSearchOutput(
                hits=[],
                query_terms=terms,
                fts_expr=fts_expr,
                total_indexed_files=files_n,
                total_fts_docs=docs_n,
                missing_fts_count=missing,
                matched_term_fraction=0.0,
                query_duration_ms=(time.perf_counter() - t0) * 1000.0,
            )
        raise
    all_bm25_by_id: dict[int, float] = {int(r[0]): float(r[1]) for r in raw_fts_rows}
    if len(raw_fts_rows) <= fetch_cap:
        top_pairs = sorted(raw_fts_rows, key=lambda x: (float(x[1]), int(x[0])))
    else:
        import heapq

        top_pairs = heapq.nsmallest(
            fetch_cap, raw_fts_rows, key=lambda x: (float(x[1]), int(x[0]))
        )
    rows: list[tuple[Any, ...]] = []
    if top_pairs:
        top_fids = [int(p[0]) for p in top_pairs]
        fmeta: dict[int, tuple[Any, ...]] = {}
        for start_i in range(0, len(top_fids), 500):
            chunk = top_fids[start_i : start_i + 500]
            ph = ",".join("?" for _ in chunk)
            for fr in snap.conn.execute(
                f"SELECT file_id, path, language, sha256, parse_status FROM files "
                f"WHERE file_id IN ({ph})",
                chunk,
            ).fetchall():
                fmeta[int(fr[0])] = fr
        for fid_p, sc_p in top_pairs:
            fm = fmeta.get(int(fid_p))
            if fm is not None:
                rows.append((fm[0], fm[1], fm[2], fm[3], fm[4], float(sc_p)))
        rows.sort(key=lambda r: (float(r[5]), str(r[1]), int(r[0])))

    filtered = []
    deferred_examples = []
    wants_example = any(t.lower() in _EXAMPLE_QUERY_TERMS for t in terms)
    for r in rows:
        p = str(r[1])
        if not include_tests and is_test_path(p):
            continue
        if not include_docs and is_doc_path(p):
            continue
        if not include_docs and not wants_example and is_example_or_tutorial_path(p):
            deferred_examples.append(r)
            continue
        filtered.append(r)
        if len(filtered) >= limit:
            break
    if len(filtered) < limit and deferred_examples:
        filtered.extend(deferred_examples[: limit - len(filtered)])

    docs_by_id: dict[int, tuple[object, object, object, object]] = {}
    if filtered:
        fids = [int(r[0]) for r in filtered]
        for start_i in range(0, len(fids), 500):
            chunk = fids[start_i : start_i + 500]
            ph = ",".join("?" for _ in chunk)
            for dr in snap.conn.execute(
                f"SELECT file_id, path, identifiers, literals, body "
                f"FROM fts_docs WHERE file_id IN ({ph})",
                chunk,
            ).fetchall():
                docs_by_id[int(dr[0])] = (dr[1], dr[2], dr[3], dr[4])

    raw_scores = [float(r[5]) for r in filtered]
    norm_scores = _normalize_bm25_scores(raw_scores)
    term_variants = [
        (t.lower(), tuple(v.lower() for v in expand_query_morph_variants(t))) for t in terms
    ]
    scope = hashlib.sha256(
        repr(
            (
                getattr(snap, "cache_dir", None),
                snap.snapshot_id,
                include_tests,
                include_docs,
                term_variants,
            )
        ).encode()
    ).digest()
    any_term_matched: set[str] = set()
    hits: list[LexicalHit] = []

    full_term_mask = (1 << len(term_variants)) - 1
    for idx, (r, nsc) in enumerate(zip(filtered, norm_scores, strict=True), start=1):
        fid = int(r[0])
        fsha = str(r[3] or "")[:16]
        d_p, d_i, d_l, d_b = docs_by_id.get(fid, ("", "", "", ""))
        matched_fields: list[str] = []
        matched_terms: set[str] = set()
        seen_bits = 0
        for fname, fval in zip(
            ("path", "identifiers", "literals"),
            (d_p, d_i, d_l),
            strict=True,
        ):
            cid = f"{fsha}:{fname}" if fsha else ""
            mask = _field_mask(
                str(fval or ""),
                term_variants,
                scope,
                cache_id=cid,
                skip_bits=0,
            )
            if mask:
                matched_fields.append(fname)
                seen_bits |= mask
                matched_terms.update(q for i, (q, _) in enumerate(term_variants) if mask & (1 << i))
        if seen_bits != full_term_mask or not matched_fields:
            body_str = str(d_b or "")
            if not body_str and idx <= 40:
                try:
                    src_slice = snap.read_source(str(r[1]))
                    body_str = src_slice.content_bytes.decode("utf-8", "replace")
                except Exception:
                    body_str = ""
            if body_str:
                cid_b = f"{fsha}:body" if fsha else ""
                mask_b = _field_mask(
                    body_str,
                    term_variants,
                    scope,
                    cache_id=cid_b,
                    skip_bits=seen_bits,
                )
                if mask_b:
                    matched_fields.append("body")
                    seen_bits |= mask_b
                    matched_terms.update(
                        q for i, (q, _) in enumerate(term_variants) if mask_b & (1 << i)
                    )
        any_term_matched.update(matched_terms)

        hits.append(
            LexicalHit(
                file_id=fid,
                path=str(r[1]),
                language=str(r[2]),
                sha256=str(r[3]),
                parse_status=str(r[4]),
                raw_bm25=float(r[5]),
                rank=idx,
                norm_score=nsc,
                matched_fields=tuple(matched_fields) if matched_fields else ("body",),
                matched_terms=tuple(sorted(matched_terms)),
            )
        )

    cov = (len(any_term_matched) / len(term_variants)) if term_variants else 0.0
    return LexicalSearchOutput(
        hits=hits,
        query_terms=terms,
        fts_expr=fts_expr,
        total_indexed_files=files_n,
        total_fts_docs=docs_n,
        missing_fts_count=missing,
        matched_term_fraction=round(cov, 4),
        query_duration_ms=(time.perf_counter() - t0) * 1000.0,
        exhausted=len(raw_fts_rows) < fetch_cap,
        all_bm25_by_id=all_bm25_by_id,
    )


def is_test_path(rel_path: str) -> bool:
    low = rel_path.lower()
    base = posixpath.basename(low)
    return (
        "/tests/" in f"/{low}"
        or "/test/" in f"/{low}"
        or "__tests__" in low
        or ".test." in base
        or ".spec." in base
        or base.startswith("test_")
        or base.endswith("_test.py")
    )


def is_doc_path(rel_path: str) -> bool:
    low = rel_path.lower()
    return (
        low.endswith((".md", ".mdx", ".rst", ".txt", ".log"))
        or "/docs/" in f"/{low}"
        or "/doc/" in f"/{low}"
    )


_EXAMPLE_QUERY_TERMS: frozenset[str] = frozenset(
    {"docs_src", "example", "examples", "sample", "samples", "tutorial", "tutorials"}
)


def is_example_or_tutorial_path(rel_path: str) -> bool:
    low = f"/{rel_path.lower()}"
    return any(
        seg in low
        for seg in (
            "/docs_src/",
            "/examples/",
            "/example/",
            "/samples/",
            "/sample/",
            "/tutorials/",
            "/tutorial/",
        )
    )


def is_vendor_or_example_path(rel_path: str) -> bool:
    if is_example_or_tutorial_path(rel_path):
        return True
    low = f"/{rel_path.lower()}"
    return any(seg in low for seg in ("/vendor/", "/fixtures/"))


_PATH_IDF_LOCK = threading.Lock()
_PATH_IDF_CACHE: OrderedDict[str, dict[str, float]] = OrderedDict()
_PATH_IDF_CACHE_MAX = 16


def extract_dir_path_segments(rel_path: str) -> tuple[str, ...]:
    """Extract normalized directory/package segments from a repository-relative path."""
    dpath = posixpath.dirname(rel_path.replace("\\", "/"))
    if not dpath:
        return ()
    out: list[str] = []
    seen: set[str] = set()
    for part in dpath.split("/"):
        if not part or part in (".", ".."):
            continue
        low_part = part.lower()
        if len(low_part) >= 2 and low_part not in seen:
            seen.add(low_part)
            out.append(low_part)
        clean_p = _CAMEL_RE.sub(" ", part).replace("-", " ").replace("_", " ").replace(".", " ")
        for sub in clean_p.split():
            low_sub = sub.lower()
            if len(low_sub) >= 2 and low_sub not in seen:
                seen.add(low_sub)
                out.append(low_sub)
    return tuple(out)


def extract_query_path_tokens(query_text: str) -> set[str]:
    """Extract lowercase query tokens (whole, split, and singularized) for path-segment matching."""
    toks: set[str] = set()
    for raw in re.findall(r"[A-Za-z0-9_]+", query_text):
        raw_low = raw.lower()
        if len(raw_low) >= 3 and raw_low not in _STOPWORDS:
            toks.add(raw_low)
            if len(raw_low) >= 4 and raw_low.endswith("s") and not raw_low.endswith("ss"):
                toks.add(raw_low[:-1])
        for sub in _CAMEL_RE.sub(" ", raw).replace("_", " ").split():
            low = sub.lower()
            if len(low) >= 2 and low not in _STOPWORDS:
                toks.add(low)
                if len(low) >= 4 and low.endswith("s") and not low.endswith("ss"):
                    toks.add(low[:-1])
    return toks


def _path_idf_cache_key(conn: sqlite3.Connection, snapshot_id: str) -> str:
    if not snapshot_id:
        return ""
    db_row = conn.execute("PRAGMA database_list").fetchone()
    db_path = str(db_row[2]) if db_row and len(db_row) >= 3 else ""
    return f"{db_path}|{snapshot_id}"


def compute_repo_path_segment_idf(
    conn: sqlite3.Connection,
    snapshot_id: str,
    *,
    workspace_id: str = "",
) -> dict[str, float]:
    """Compute normalized IDF weights dynamically over the repository's own directory segments."""
    cache_key = (
        f"{workspace_id}|{snapshot_id}"
        if (workspace_id and snapshot_id)
        else _path_idf_cache_key(conn, snapshot_id)
    )
    if cache_key:
        with _PATH_IDF_LOCK:
            cached = _PATH_IDF_CACHE.get(cache_key)
            if cached is not None:
                _PATH_IDF_CACHE.move_to_end(cache_key)
                return cached

    df: dict[str, int] = {}
    total_files = 0
    for row in conn.execute("SELECT path FROM files"):
        total_files += 1
        segs = extract_dir_path_segments(str(row[0]))
        for seg in segs:
            df[seg] = df.get(seg, 0) + 1

    idf: dict[str, float] = {}
    if total_files >= 2:
        max_idf = math.log((total_files + 1.0) / 2.0)
        if max_idf > 1e-9:
            df_cap = 0.85 * total_files
            for seg, count in df.items():
                if count < df_cap:
                    raw_idf = math.log((total_files + 1.0) / (count + 1.0))
                    if raw_idf > 0.0:
                        idf[seg] = min(1.0, raw_idf / max_idf)

    if cache_key:
        with _PATH_IDF_LOCK:
            while (
                len(_PATH_IDF_CACHE) >= _PATH_IDF_CACHE_MAX
                and cache_key not in _PATH_IDF_CACHE
            ):
                _PATH_IDF_CACHE.popitem(last=False)
            _PATH_IDF_CACHE[cache_key] = idf
            _PATH_IDF_CACHE.move_to_end(cache_key)
    return idf


def get_cached_repo_path_segment_idf(
    snapshot_id: str,
    *,
    workspace_id: str = "",
) -> dict[str, float]:
    """Return cached repo path-segment IDF map for a snapshot if already computed."""
    if not snapshot_id:
        return {}
    key = f"{workspace_id}|{snapshot_id}" if workspace_id else ""
    with _PATH_IDF_LOCK:
        if key and key in _PATH_IDF_CACHE:
            return _PATH_IDF_CACHE[key]
        return {}


def score_path_segment_alignment(
    rel_path: str,
    query_tokens: set[str],
    path_segment_idf: dict[str, float],
    *,
    max_bonus: float = 0.25,
) -> float:
    """Return bounded path-alignment bonus [0.0, max_bonus] from repo-adaptive segment IDF."""
    if not query_tokens or not path_segment_idf:
        return 0.0
    idf_sum = 0.0
    for seg in extract_dir_path_segments(rel_path):
        w = path_segment_idf.get(seg, 0.0)
        if w <= 0.0:
            continue
        is_pl = len(seg) >= 4 and seg.endswith("s") and not seg.endswith("ss")
        seg_sing = seg[:-1] if is_pl else seg
        if seg in query_tokens or seg_sing in query_tokens:
            idf_sum += w
    if idf_sum <= 0.0:
        return 0.0
    return min(max_bonus, 0.12 * idf_sum)


def resolve_exact_anchors(
    snap: SnapshotHandle,
    *,
    explicit_paths: tuple[str, ...] = (),
    explicit_symbols: tuple[str, ...] = (),
    explicit_routes: tuple[str, ...] = (),
    stack_frames: Sequence[tuple[str, int, tuple[int, int] | None, int | None]] = (),
    literals: tuple[str, ...] = (),
    max_matches_per_anchor: int = 200,
) -> tuple[list[ExactMatch], bool]:
    """Resolve exact path/frame/symbol/route/literal anchors over the full pinned generation.

    Returns `(matches, overflowed)`. Never guesses a single owner when ambiguous.
    """
    conn = snap.conn
    out: list[ExactMatch] = []
    overflowed = False

    by_path: dict[str, sqlite3.Row] = {}
    by_base: dict[str, list[sqlite3.Row]] = {}
    loaded_all_files = False
    ws_root = str(snap.workspace_root).replace("\\", "/").rstrip("/")

    def _ensure_all_files_loaded() -> None:
        nonlocal loaded_all_files
        if loaded_all_files:
            return
        loaded_all_files = True
        all_files = conn.execute(
            "SELECT file_id, path, language, sha256, parse_status FROM files ORDER BY path ASC"
        ).fetchall()
        for fr in all_files:
            p = str(fr["path"])
            by_path[p] = fr
            by_base.setdefault(posixpath.basename(p).lower(), []).append(fr)

    def _probe_exact(path_str: str) -> sqlite3.Row | None:
        if not path_str:
            return None
        if loaded_all_files:
            return by_path.get(path_str)
        row: sqlite3.Row | None = conn.execute(
            "SELECT file_id, path, language, sha256, parse_status FROM files WHERE path = ?",
            (path_str,),
        ).fetchone()
        return row

    def _match_path_string(raw: str) -> list[sqlite3.Row]:
        norm = raw.strip().replace("\\", "/")
        if norm.startswith("file://"):
            norm = norm[len("file://") :]
        while norm.startswith("./"):
            norm = norm[2:]
        direct = _probe_exact(norm)
        if direct is not None:
            return [direct]
        ws_cmp = ws_root.lower() if sys.platform == "win32" else ws_root
        norm_cmp = norm.lower() if sys.platform == "win32" else norm
        if norm_cmp.startswith(ws_cmp + "/"):
            rel = norm[len(ws_root) + 1 :]
            rel_hit = _probe_exact(rel)
            if rel_hit is not None:
                return [rel_hit]
        if not loaded_all_files and "/" in norm:
            parts = [seg for seg in norm.lstrip("/").split("/") if seg]
            suffixes: list[str] = []
            for start_idx in range(len(parts)):
                cand = "/".join(parts[start_idx:])
                if cand != norm:
                    suffixes.append(cand)
            if suffixes:
                probe_list = suffixes[:16]
                ph = ",".join("?" for _ in probe_list)
                s_rows = conn.execute(
                    f"SELECT file_id, path, language, sha256, parse_status "
                    f"FROM files WHERE path IN ({ph}) ORDER BY path ASC LIMIT ?",
                    [*probe_list, max_matches_per_anchor],
                ).fetchall()
                if s_rows:
                    return list(s_rows)

        _ensure_all_files_loaded()
        hits: list[sqlite3.Row] = []
        norm_low = norm.lower()
        for p, fr in by_path.items():
            if norm_low.endswith("/" + p.lower()) or norm_low == p.lower():
                hits.append(fr)
                if len(hits) >= max_matches_per_anchor:
                    break
        if hits:
            return hits
        base = posixpath.basename(norm).lower()
        if base and base in by_base:
            return by_base[base][:max_matches_per_anchor]
        return []

    # 1. Explicit structured paths
    for ep in explicit_paths:
        if ".." in ep.split("/") or "\x00" in ep:
            continue
        matched = _match_path_string(ep)
        norm_ep = ep.strip().replace("\\", "/")
        while norm_ep.startswith("./"):
            norm_ep = norm_ep[2:]
        ambig = len(matched) > 1 or (len(matched) == 1 and str(matched[0]["path"]) != norm_ep)
        for fr in matched:
            out.append(
                ExactMatch(
                    file_id=int(fr["file_id"]),
                    path=str(fr["path"]),
                    language=str(fr["language"]),
                    sha256=str(fr["sha256"]),
                    parse_status=str(fr["parse_status"]),
                    match_kind="explicit_path",
                    anchor_text=ep,
                    ambiguous=ambig,
                )
            )
        if len(matched) >= max_matches_per_anchor:
            overflowed = True

    # 2. Stack frames / runtime observations with exact file-relative line/byte coordinates
    for raw_p, ln, log_span, log_ln in stack_frames:
        if ".." in raw_p.split("/") or "\x00" in raw_p:
            continue
        matched = _match_path_string(raw_p)
        ambig = len(matched) > 1
        for fr in matched:
            bspan, lspan = _line_to_file_byte_span(snap, str(fr["sha256"]), ln, ln)
            out.append(
                ExactMatch(
                    file_id=int(fr["file_id"]),
                    path=str(fr["path"]),
                    language=str(fr["language"]),
                    sha256=str(fr["sha256"]),
                    parse_status=str(fr["parse_status"]),
                    match_kind="stack_frame",
                    anchor_text=f"{raw_p}:{ln}",
                    ambiguous=ambig,
                    source_byte_span=bspan,
                    source_line_span=lspan,
                    log_byte_span=log_span,
                    log_line=log_ln,
                )
            )

    # 3. Exact symbols (qualified or short name; preserves all matches when ambiguous!)
    for sym in explicit_symbols:
        clean = sym.strip()
        if not clean:
            continue
        rows = conn.execute(
            "SELECT n.node_id, n.symbol_key, n.file_path, n.byte_start, n.byte_end, "
            "n.line_start, n.line_end, f.file_id, f.language, f.sha256, f.parse_status "
            "FROM nodes n JOIN files f ON f.file_id = n.file_id "
            "WHERE +n.kind = ? AND (n.qualname = ? OR n.short_name = ? OR n.symbol_key = ?) "
            "ORDER BY f.path ASC, n.line_start ASC LIMIT ?",
            (int(NodeKind.SYMBOL), clean, clean, clean, max_matches_per_anchor),
        ).fetchall()
        ambig = len(rows) > 1
        for r in rows:
            out.append(
                ExactMatch(
                    file_id=int(r["file_id"]),
                    path=str(r["file_path"]),
                    language=str(r["language"]),
                    sha256=str(r["sha256"]),
                    parse_status=str(r["parse_status"]),
                    match_kind="exact_symbol",
                    anchor_text=clean,
                    ambiguous=ambig,
                    node_id=int(r["node_id"]),
                    symbol_key=str(r["symbol_key"]),
                    source_byte_span=(int(r["byte_start"]), int(r["byte_end"])),
                    source_line_span=(int(r["line_start"]), int(r["line_end"])),
                )
            )
        if len(rows) >= max_matches_per_anchor:
            overflowed = True

    # 4. Exact route method/path pairs
    for raw_r in explicit_routes:
        parts = raw_r.strip().split(None, 1)
        if len(parts) == 2 and parts[0].upper() in (
            "GET",
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
            "HEAD",
            "OPTIONS",
        ):
            meth = parts[0].upper()
            npath = normalize_route(parts[1])
            qstr = f"{meth} {npath}"
            rows = conn.execute(
                "SELECT n.node_id, n.symbol_key, n.file_path, n.byte_start, n.byte_end, "
                "n.line_start, n.line_end, f.file_id, f.language, f.sha256, f.parse_status "
                "FROM nodes n JOIN files f ON f.file_id = n.file_id "
                "WHERE +n.kind = ? AND n.qualname = ? ORDER BY f.path ASC LIMIT ?",
                (int(NodeKind.ROUTE), qstr, max_matches_per_anchor),
            ).fetchall()
        else:
            npath = normalize_route(raw_r)
            rows = conn.execute(
                "SELECT n.node_id, n.symbol_key, n.file_path, n.byte_start, n.byte_end, "
                "n.line_start, n.line_end, f.file_id, f.language, f.sha256, f.parse_status "
                "FROM nodes n JOIN files f ON f.file_id = n.file_id "
                "WHERE +n.kind = ? AND n.short_name = ? ORDER BY f.path ASC LIMIT ?",
                (int(NodeKind.ROUTE), npath, max_matches_per_anchor),
            ).fetchall()
        ambig = len(rows) > 1
        for r in rows:
            out.append(
                ExactMatch(
                    file_id=int(r["file_id"]),
                    path=str(r["file_path"]),
                    language=str(r["language"]),
                    sha256=str(r["sha256"]),
                    parse_status=str(r["parse_status"]),
                    match_kind="exact_route",
                    anchor_text=raw_r,
                    ambiguous=ambig,
                    node_id=int(r["node_id"]),
                    symbol_key=str(r["symbol_key"]),
                    source_byte_span=(int(r["byte_start"]), int(r["byte_end"])),
                    source_line_span=(int(r["line_start"]), int(r["line_end"])),
                )
            )
        if len(rows) >= max_matches_per_anchor:
            overflowed = True

    # 5. Exact literal anchors (quoted identifiers/errors via FTS literals column, BM25 ordered)
    for lit in literals[:16]:
        toks = [t for t in _IDENT_PART_RE.findall(lit) if len(t) >= 2]
        if not toks or len("".join(toks)) < 4:
            continue
        if len(toks) == 1:
            expr = f'literals:"{toks[0]}"'
        else:
            phrase = " ".join(toks[:8])
            expr = f'literals:"{phrase}"'
        try:
            rows = conn.execute(
                "SELECT f.file_id, f.path, f.language, f.sha256, f.parse_status, "
                "bm25(fts_files, 0.0, 0.0, 1.0, 0.0) AS lscore "
                "FROM fts_files JOIN files f ON f.file_id = fts_files.rowid "
                "WHERE fts_files MATCH ? ORDER BY lscore ASC, f.path ASC LIMIT ?",
                (expr, 65),
            ).fetchall()
        except sqlite3.DatabaseError:
            continue
        if len(rows) > 64:
            # High-DF prose literal (e.g. 'user', 'error') — skip promoting as anchor
            continue
        ambig = len(rows) > 1
        for r in rows:
            out.append(
                ExactMatch(
                    file_id=int(r["file_id"]),
                    path=str(r["path"]),
                    language=str(r["language"]),
                    sha256=str(r["sha256"]),
                    parse_status=str(r["parse_status"]),
                    match_kind="literal",
                    anchor_text=lit,
                    ambiguous=ambig,
                )
            )

    return out, overflowed


def lookup_corpus_bm25_for_files(
    snap: SnapshotHandle,
    query_text: str,
    file_ids: list[int],
    *,
    weights: tuple[float, float, float, float] = WEIGHTED_BM25_WEIGHTS,
) -> dict[int, float]:
    """Fetch whole-corpus BM25 raw scores for graph-discovered files outside top-K lexical."""
    if not file_ids:
        return {}
    terms = tokenize_query_terms(query_text)
    fts_expr = build_literal_safe_fts_expr(terms, operator="OR")
    if not fts_expr:
        return {}
    w_p, w_i, w_l, w_b = weights
    want = sorted({int(fid) for fid in file_ids})
    out: dict[int, float] = {}
    for i in range(0, len(want), 400):
        chunk = want[i : i + 400]
        ph = ",".join("?" for _ in chunk)
        rows = snap.conn.execute(
            f"SELECT rowid, bm25(fts_files, ?, ?, ?, ?) FROM fts_files "
            f"WHERE fts_files MATCH ? AND rowid IN ({ph})",
            (w_p, w_i, w_l, w_b, fts_expr, *chunk),
        ).fetchall()
        for r in rows:
            out[int(r[0])] = float(r[1])
    missing_fids = [fid for fid in want if fid not in out]
    if missing_fids:
        from ontograph.storage.fts import has_doc_fts_table

        if has_doc_fts_table(snap.conn):
            for i in range(0, len(missing_fids), 400):
                chunk = missing_fids[i : i + 400]
                ph = ",".join("?" for _ in chunk)
                rows = snap.conn.execute(
                    f"SELECT rowid, bm25(fts_doc_files, ?, ?, ?, ?) FROM fts_doc_files "
                    f"WHERE fts_doc_files MATCH ? AND rowid IN ({ph})",
                    (w_p, w_i, w_l, w_b, fts_expr, *chunk),
                ).fetchall()
                for r in rows:
                    out[int(r[0])] = float(r[1])
    return out


def run_fts_bm25_prefix_recovery(
    snap: SnapshotHandle,
    query_text: str,
    *,
    limit: int = 100,
    weights: tuple[float, float, float, float] = WEIGHTED_BM25_WEIGHTS,
    include_tests: bool = True,
    include_docs: bool = True,
    max_prefixes: int = 8,
    deadline_monotonic: float | None = None,
    cancel_event: threading.Event | None = None,
) -> LexicalSearchOutput:
    """Bounded literal-safe FTS5 prefix recovery strictly for zero-candidate pools."""
    import time

    from ontograph.retrieval.policy import scoped_sqlite_interrupt

    t0 = time.perf_counter()
    if (cancel_event is not None and cancel_event.is_set()) or (
        deadline_monotonic is not None and time.monotonic() >= deadline_monotonic
    ):
        return LexicalSearchOutput(
            hits=[],
            query_terms=(),
            fts_expr="",
            query_duration_ms=(time.perf_counter() - t0) * 1000.0,
            exhausted=False,
        )
    files_n, docs_n, missing = _cached_fts_readiness(snap)
    terms = tokenize_query_terms(query_text)
    prefixes = derive_recovery_prefixes(terms, max_prefixes=max_prefixes)
    fts_expr = " OR ".join(f'"{p}"*' for p in prefixes if p.isascii() and p.isalpha())
    if limit <= 0 or not fts_expr:
        return LexicalSearchOutput(
            hits=[],
            query_terms=terms,
            fts_expr=fts_expr,
            total_indexed_files=files_n,
            total_fts_docs=docs_n,
            missing_fts_count=missing,
            matched_term_fraction=0.0,
            query_duration_ms=(time.perf_counter() - t0) * 1000.0,
            exhausted=True,
        )

    w_p, w_i, w_l, w_b = weights
    sql = (
        "SELECT f.file_id, f.path, f.language, f.sha256, f.parse_status, "
        "bm25(fts_files, ?, ?, ?, ?) AS bm25_score, "
        "d.path, d.identifiers, d.literals, d.body "
        "FROM fts_files "
        "JOIN files f ON f.file_id = fts_files.rowid "
        "JOIN fts_docs d ON d.file_id = f.file_id "
        "WHERE fts_files MATCH ? "
        "ORDER BY bm25_score ASC, f.path ASC, f.file_id ASC "
        "LIMIT ?"
    )
    fetch_cap = min(max(limit, 50), 250)
    try:
        with scoped_sqlite_interrupt(
            snap.conn, deadline_monotonic=deadline_monotonic, cancel_event=cancel_event
        ):
            rows = list(
                snap.conn.execute(sql, (w_p, w_i, w_l, w_b, fts_expr, fetch_cap)).fetchall()
            )
            if include_docs:
                from ontograph.storage.fts import has_doc_fts_table

                if has_doc_fts_table(snap.conn):
                    sql_doc = (
                        "SELECT f.file_id, f.path, f.language, f.sha256, f.parse_status, "
                        "bm25(fts_doc_files, ?, ?, ?, ?) AS bm25_score, "
                        "d.path, d.identifiers, d.literals, d.body "
                        "FROM fts_doc_files "
                        "JOIN files f ON f.file_id = fts_doc_files.rowid "
                        "JOIN fts_docs d ON d.file_id = f.file_id "
                        "WHERE fts_doc_files MATCH ? "
                        "ORDER BY bm25_score ASC, f.path ASC, f.file_id ASC "
                        "LIMIT ?"
                    )
                    seen_p = {int(r[0]) for r in rows}
                    for dr in snap.conn.execute(
                        sql_doc, (w_p, w_i, w_l, w_b, fts_expr, fetch_cap)
                    ).fetchall():
                        if int(dr[0]) not in seen_p:
                            rows.append(dr)
                            seen_p.add(int(dr[0]))
                    rows.sort(key=lambda r: (float(r[5]), str(r[1]), int(r[0])))
    except sqlite3.OperationalError as exc:
        if "interrupt" in str(exc).lower():
            return LexicalSearchOutput(
                hits=[],
                query_terms=terms,
                fts_expr=fts_expr,
                total_indexed_files=files_n,
                total_fts_docs=docs_n,
                missing_fts_count=missing,
                matched_term_fraction=0.0,
                query_duration_ms=(time.perf_counter() - t0) * 1000.0,
                exhausted=False,
            )
        raise
    filtered = []
    deferred_examples = []
    wants_example = any(t.lower() in _EXAMPLE_QUERY_TERMS for t in terms)
    for r in rows:
        p = str(r[1])
        if not include_tests and is_test_path(p):
            continue
        if not include_docs and is_doc_path(p):
            continue
        if not include_docs and not wants_example and is_example_or_tutorial_path(p):
            deferred_examples.append(r)
            continue
        filtered.append(r)
        if len(filtered) >= limit:
            break
    if len(filtered) < limit and deferred_examples:
        filtered.extend(deferred_examples[: limit - len(filtered)])

    raw_scores = [float(r[5]) for r in filtered]
    norm_scores = _normalize_bm25_scores(raw_scores)
    hits: list[LexicalHit] = []
    matched_stems: set[str] = set()
    for idx, (r, nsc) in enumerate(zip(filtered, norm_scores, strict=True), start=1):
        matched_fields: list[str] = []
        hit_stems: set[str] = set()
        body_rec = str(r[9] or "")
        for fname, fval in zip(
            ("path", "identifiers", "literals"),
            (r[6], r[7], r[8]),
            strict=True,
        ):
            tok_set = _extract_doc_tokens(str(fval or ""))
            hit_here = False
            for st in prefixes:
                if any(tok.startswith(st) for tok in tok_set):
                    hit_here = True
                    hit_stems.add(st)
                    matched_stems.add(st)
            if hit_here:
                matched_fields.append(fname)
        if (len(hit_stems) < len(prefixes) or not matched_fields) and (body_rec or idx <= 40):
            if not body_rec:
                try:
                    body_rec = snap.read_source(str(r[1])).content_bytes.decode("utf-8", "replace")
                except Exception:
                    body_rec = ""
            if body_rec:
                tok_set_b = _extract_doc_tokens(body_rec)
                hit_b = False
                for st in prefixes:
                    if any(tok.startswith(st) for tok in tok_set_b):
                        hit_b = True
                        hit_stems.add(st)
                        matched_stems.add(st)
                if hit_b:
                    matched_fields.append("body")
        hits.append(
            LexicalHit(
                file_id=int(r[0]),
                path=str(r[1]),
                language=str(r[2]),
                sha256=str(r[3]),
                parse_status=str(r[4]),
                raw_bm25=float(r[5]),
                rank=idx,
                norm_score=nsc,
                matched_fields=tuple(matched_fields) if matched_fields else ("body",),
                matched_terms=tuple(sorted(hit_stems)),
            )
        )
    cov = (len(matched_stems) / len(prefixes)) if prefixes else 0.0
    return LexicalSearchOutput(
        hits=hits,
        query_terms=terms,
        fts_expr=fts_expr,
        total_indexed_files=files_n,
        total_fts_docs=docs_n,
        missing_fts_count=missing,
        matched_term_fraction=round(cov, 4),
        query_duration_ms=(time.perf_counter() - t0) * 1000.0,
        exhausted=len(rows) < fetch_cap,
    )
