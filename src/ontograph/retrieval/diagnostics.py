"""Bounded streaming diagnostic compiler with secret redaction and session evidence."""

from __future__ import annotations

import codecs
import json
import os
import re
import stat
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ontograph.errors import WorkspaceSecurityError
from ontograph.index.hashing import sha256_bytes

# Streaming limits from OntoGraph v1.1 Phase 2 specification.
LOG_CHUNK_BYTES = 256 * 1024  # 256 KiB
LOG_MAX_BYTES = 64 * 1024 * 1024  # 64 MiB
LOG_MAX_LINES = 500_000
LOG_MAX_LINE_BYTES = 64 * 1024  # 64 KiB
MAX_TEMPLATES = 1_024
MAX_DETAILED_RECORDS = 64
MAX_SOURCE_MAP_BYTES = 4 * 1024 * 1024  # 4 MiB
SESSION_DEFAULT_TTL_S = 900.0

# Bounded, backtracking-safe regexes (no catastrophic quantifiers).
_ANSI_RE = re.compile(r"\x1b\[[0-9;]{0,32}[A-Za-z]")
_PEM_BEGIN_RE = re.compile(r"-----BEGIN [A-Z0-9 ]{1,32}PRIVATE KEY-----")
_PEM_END_RE = re.compile(r"-----END [A-Z0-9 ]{1,32}PRIVATE KEY-----")
_BEARER_RE = re.compile(
    r"(?i)(authorization\s*:\s*(?:bearer|basic)\s+|bearer\s+)([A-Za-z0-9._~+/=-]{6,256})"
)
_COOKIE_RE = re.compile(r"(?i)((?:set-)?cookie\s*:\s*)([^\r\n;]{4,256})")
_HEADER_SECRET_RE = re.compile(
    r"(?i)((?:x-api-key|api[-_]?key|x-auth-token|client[-_]?secret|access[-_]?token|password|passwd|secret)"
    r"\s*[:=]\s*['\"]?)([^\s'\",;&]{4,256})"
)
BENIGN_SECRET_SENTINELS: frozenset[str] = frozenset(
    {
        "null",
        "none",
        "empty",
        "missing",
        "invalid",
        "expired",
        "undefined",
        "false",
        "true",
        "error",
        "failed",
        "timeout",
        "blank",
        "unset",
        "changed",
        "wrong",
        "stale",
    }
)
_TYPE_ANNOTATION_TOKENS: frozenset[str] = frozenset(
    {
        "str",
        "string",
        "bytes",
        "byte",
        "int",
        "float",
        "bool",
        "boolean",
        "number",
        "any",
        "unknown",
        "never",
        "object",
        "dict",
        "list",
        "tuple",
        "set",
        "void",
        "char",
        "&str",
        "usize",
        "isize",
        "i32",
        "i64",
        "u32",
        "u64",
        "f32",
        "f64",
    }
)
_TYPE_GENERIC_PREFIXES: tuple[str, ...] = (
    "optional[",
    "union[",
    "annotated[",
    "sequence[",
    "mapping[",
    "dict[",
    "list[",
    "tuple[",
    "option<",
    "result<",
    "promise<",
    "record<",
    "readonly<",
    "vec<",
)


_CODE_DOTTED_EXPR_RE = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]{0,28}(?:\.[A-Za-z_][A-Za-z0-9_]{1,32}){1,5}(?:\(\))?$"
)
_CODE_RECEIVER_ROOTS: frozenset[str] = frozenset(
    {
        "self",
        "this",
        "cls",
        "req",
        "ctx",
        "cfg",
        "config",
        "opts",
        "options",
        "props",
        "state",
        "params",
        "args",
        "form",
        "settings",
        "model",
        "dto",
        "entity",
        "record",
        "row",
        "obj",
        "item",
        "data",
    }
)
_SECRET_SEGMENT_PREFIXES: tuple[str, ...] = (
    "eyj",
    "akia",
    "asia",
    "ghp_",
    "gho_",
    "ghu_",
    "ghs_",
    "ghr_",
    "sk_",
    "rk_",
    "pk_",
    "xox",
    "glpat",
    "aiza",
)
_LHS_KEY_TAIL_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_-]{2,48})\s*[:=]")


def _is_safe_code_member_access(prefix_or_sep: str, val: str, *, key_name: str = "") -> bool:
    """Return True only for unquoted dotted member-access code paths matching the LHS field stem.

    Strictly refuses quoted values, ALL_CAPS env assignments, JWT/provider prefixes,
    high-entropy/digit-heavy tokens, and mismatched property names so real credentials
    are never exempted.
    """
    if "'" in prefix_or_sep or '"' in prefix_or_sep:
        return False
    lhs_raw = key_name.strip()
    if not lhs_raw:
        m_lhs = _LHS_KEY_TAIL_RE.search(prefix_or_sep)
        if m_lhs is None:
            return False
        lhs_raw = m_lhs.group(1)
    # Never exempt ALL_CAPS environment-style keys (e.g. DB_PASSWORD=..., CLIENT_SECRET=...).
    alpha_lhs = [ch for ch in lhs_raw if ch.isalpha()]
    if not alpha_lhs or all(ch.isupper() for ch in alpha_lhs):
        return False
    stripped = val.rstrip("),}];:")
    if val.rstrip(",}];:").endswith("()"):
        stripped = val.rstrip(",}];:")
    if len(stripped) > 96 or not _CODE_DOTTED_EXPR_RE.match(stripped):
        return False
    is_call = stripped.endswith("()")
    body = stripped[:-2] if is_call else stripped
    segs = body.split(".")
    if len(segs) < 2:
        return False
    total_digits = sum(1 for ch in body if ch.isdigit())
    if total_digits > 3:
        return False
    for seg in segs:
        seg_low = seg.lower()
        if seg_low.startswith(_SECRET_SEGMENT_PREFIXES):
            return False
        seg_digits = sum(1 for ch in seg if ch.isdigit())
        if seg_digits > 2:
            return False
        if len(seg) >= 8 and seg_digits >= 1 and all(ch in "0123456789abcdef" for ch in seg_low):
            return False
    lhs_norm = re.sub(r"[^a-z0-9]", "", lhs_raw.lower())
    last_seg = segs[-1]
    last_norm = re.sub(r"[^a-z0-9]", "", last_seg.lower())
    if is_call:
        for gpref in ("get", "fetch", "read", "load"):
            if last_norm.startswith(gpref) and len(last_norm) > len(gpref) + 2:
                last_norm = last_norm[len(gpref) :]
                break
    if not lhs_norm or last_norm != lhs_norm:
        return False
    has_camel = any(
        body[i].islower() and body[i + 1].isupper() for i in range(len(body) - 1)
    )
    return is_call or has_camel or segs[0].lower() in _CODE_RECEIVER_ROOTS


def is_benign_secret_or_type(prefix_or_sep: str, val: str, *, key_name: str = "") -> bool:
    """Return True for benign sentinels, unquoted type annotations, or symmetric code field copies."""
    if val.startswith("[REDACTED"):
        return True
    core = val.rstrip("),}];:").lower()
    if core in BENIGN_SECRET_SENTINELS:
        return True
    if (
        ":" in prefix_or_sep
        and "=" not in prefix_or_sep
        and "'" not in prefix_or_sep
        and '"' not in prefix_or_sep
        and (core in _TYPE_ANNOTATION_TOKENS or core.startswith(_TYPE_GENERIC_PREFIXES))
    ):
        return True
    return _is_safe_code_member_access(prefix_or_sep, val, key_name=key_name)


_DB_URL_RE = re.compile(r"([a-z][a-z0-9+.-]{1,16}://[^:\s/@]{1,64}:)([^@\s/]{1,128})(@)")
_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:token|api_?key|access_?token|secret|password|sig|signature|key)=)([^&\s'\"]{2,256})"
)
_AWS_KEY_RE = re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")
_GH_TOKEN_RE = re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,80}\b")
_SK_TOKEN_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{16,128}\b")

# Frame & anchor extractors (bounded lengths).
_PY_FRAME_RE = re.compile(
    r'File "([^"\r\n]{1,512})", line (\d{1,7})(?:, in ([A-Za-z_][A-Za-z0-9_.<>]{0,128}))?'
)
_JS_FRAME_RE = re.compile(
    r"(?:at\s+(?:async\s+)?(?:([A-Za-z_$][A-Za-z0-9_$.<>]{0,128})\s+\()?|^\s*)"
    r"((?:file://)?(?:/|[A-Za-z]:\\|\.{1,2}/|[A-Za-z0-9_.-]+/)[^\s():\r\n]{1,400}\."
    r"(?:[cm]?[jt]sx?|py|go|rs|java|rb)):(\d{1,7})(?::(\d{1,6}))?"
)
_TS_DIAG_RE = re.compile(
    r"([A-Za-z0-9_./-]{1,300}\.[cm]?tsx?)\((\d{1,7}),(\d{1,6})\):\s*error\s+(TS\d{3,6}):"
)
_HTTP_LINE_RE = re.compile(
    r"\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(/[A-Za-z0-9_./:{}\[\]-]{0,200})"
)
_ERR_CODE_RE = re.compile(
    r"(\b(?:E(?:[A-Z0-9_]*\d[A-Z0-9_]*|AI_[A-Z0-9_]{2,24})|TS\d{3,6}|ERR_[A-Z0-9_]{2,32}|"
    r"ORA-\d{4,5}|HTTP\s?[45]\d{2}|[A-Z][A-Za-z0-9]{1,48}(?:Error|Exception|Warning|Fault))\b|"
    r"\bSQLSTATE(?:\[[0-9A-Z]{5}\]|\s*[=:]?\s*[0-9A-Z]{5}\b))"
)
_POSIX_ERRNO_RE = re.compile(
    r"\b(EACCES|EADDRINUSE|EADDRNOTAVAIL|EABORT|EAGAIN|EBADF|EBUSY|ECONNABORTED|"
    r"ECONNREFUSED|ECONNRESET|EDEADLK|EEXIST|EFAULT|EHOSTUNREACH|EINVAL|EIO|EISDIR|"
    r"ELOOP|EMFILE|EMSGSIZE|ENETDOWN|ENETRESET|ENETUNREACH|ENFILE|ENOBUFS|ENODEV|"
    r"ENOENT|ENOMEM|ENOSPC|ENOSYS|ENOTCONN|ENOTDIR|ENOTEMPTY|ENOTFOUND|EOPNOTSUPP|"
    r"EPERM|EPIPE|EPROTO|EPROTONOSUPPORT|ERANGE|EROFS|ESHUTDOWN|ESPIPE|ESRCH|"
    r"ETIMEDOUT|EWOULDBLOCK|EXDEV)\b"
)
_FAIL_TEST_RE = re.compile(
    r"(?:FAILED|FAIL)\s+([A-Za-z0-9_./:-]{1,200}::?[A-Za-z0-9_./: -]{1,120})"
)
_QUOTED_LIT_RE = re.compile(r"['\"]([A-Za-z0-9_.:/-]{4,96})['\"]")
_QUOTED_PHRASE_RE = re.compile(r"['\"]([A-Za-z][A-Za-z0-9_.:/\- ]{4,119})['\"]")
_ROUTINE_LOG_PREFIX_RE = re.compile(
    r"(?i)^\s*(?:\[?(?:info|debug|trace)\]?[\s:|>-]|"
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\s+\[?(?:info|debug|trace)\]?\b)"
)
_LOG_ERR_SIGNAL_RE = re.compile(
    r"(?i)\b(error|exception|fatal|panic|failed|failure|timeout|timed\s+out|"
    r"refused|denied|rejected|expired|corrupt|invalid|missing|unable\s+to|"
    r"could\s+not|crash|segfault|deadlock|uncaught|unhandled|"
    r"http\s*[45]\d{2}|status(?:_code)?\s*[=:]\s*[45]\d{2})\b"
)
_JSON_LOG_FIELD_RE = re.compile(
    r'(?i)"(error|err|message|msg|reason|detail|path|route)"\s*:\s*"([^"\r\n]{4,140})"'
)
_JSON_ERR_LEVEL_RE = re.compile(r'(?i)"level"\s*:\s*"(?:error|fatal|warn|warning|crit|critical)"')
_QUAL_SYM_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]{1,48}\.[A-Za-z_][A-Za-z0-9_]{1,48})\b")
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_ISO_TS_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\b")
_NUM_RE = re.compile(r"\b\d{4,}\b")


@dataclass(frozen=True)
class DiagnosticFrame:
    """Extracted stack frame or source coordinate from diagnostic text or log."""

    raw_path: str
    line: int
    column: int | None
    symbol: str | None
    lang_hint: str
    log_byte_span: tuple[int, int] | None
    log_line: int | None
    origin: str  # "python_trace" | "js_v8_trace" | "ts_diagnostic" | "runtime_obs"
    third_party_hint: bool = False


@dataclass(frozen=True)
class TemplateCounter:
    """Bounded repeated-event template summary."""

    template: str
    count: int
    first_byte_span: tuple[int, int]
    last_byte_span: tuple[int, int]
    first_line: int
    last_line: int


@dataclass(frozen=True)
class EvidenceRecord:
    """Redacted diagnostic evidence record (bounded to 64 detailed records)."""

    kind: str
    value: str
    log_byte_span: tuple[int, int] | None
    log_line: int | None
    order_index: int


@dataclass(frozen=True)
class RuntimeObservation:
    """Normalized session-local runtime observation (never creates permanent graph edges)."""

    build_id: str
    source_sha256: str | None
    time_window: tuple[float, float]
    event_kind: str
    provenance: str
    path: str | None
    line: int | None
    correlation_handle: str
    http_service: str | None = None
    http_method: str | None = None
    http_route: str | None = None
    passing_count: int | None = None
    failing_count: int | None = None


@dataclass
class CompiledDiagnostics:
    """Bounded, redacted diagnostic summary derived from text/stacks/logs/runtime data."""

    frames: list[DiagnosticFrame] = field(default_factory=list)
    anchor_paths: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    error_codes: list[str] = field(default_factory=list)
    error_messages: list[str] = field(default_factory=list)
    literals: list[str] = field(default_factory=list)
    http_routes: list[tuple[str, str]] = field(default_factory=list)
    failing_tests: list[str] = field(default_factory=list)
    exception_chain: list[str] = field(default_factory=list)
    detailed_records: list[EvidenceRecord] = field(default_factory=list)
    templates: list[TemplateCounter] = field(default_factory=list)
    rare_templates: list[str] = field(default_factory=list)
    runtime_notes: list[str] = field(default_factory=list)
    bytes_processed: int = 0
    lines_processed: int = 0
    truncated: bool = False
    truncation_reasons: list[str] = field(default_factory=list)
    overlong_lines: int = 0
    decode_errors: int = 0
    templates_evicted: int = 0
    records_evicted: int = 0
    redactions_applied: int = 0
    log_sha256: str | None = None
    log_path_verified: str | None = None
    elapsed_ms: float = 0.0
    source_map_verified: bool = False
    source_map_reason: str | None = None

    def to_digest(self) -> dict[str, Any]:
        return {
            "frames": len(self.frames),
            "anchors": len(self.anchor_paths),
            "errors": self.error_codes[:8],
            "routes": [f"{m} {p}" for m, p in self.http_routes[:6]],
            "bytes": self.bytes_processed,
            "lines": self.lines_processed,
            "truncated": self.truncated,
            "overlong": self.overlong_lines,
            "redactions": self.redactions_applied,
            "tpl_evicted": self.templates_evicted,
            "rec_evicted": self.records_evicted,
            "ms": round(self.elapsed_ms, 2),
        }


class Redactor:
    """Stateful streaming secret redactor handling multiline PEM keys & chunk boundaries."""

    def __init__(self) -> None:
        self.in_pem_block = False
        self.redaction_count = 0

    def redact_line(self, line: str) -> str:
        if self.in_pem_block:
            self.redaction_count += 1
            if _PEM_END_RE.search(line):
                self.in_pem_block = False
                return "[REDACTED_PRIVATE_KEY_END]"
            return "[REDACTED_PRIVATE_KEY_BODY]"

        if "-----BEGIN" in line and _PEM_BEGIN_RE.search(line):
            self.redaction_count += 1
            if not _PEM_END_RE.search(line):
                self.in_pem_block = True
            return "[REDACTED_PRIVATE_KEY]"

        out = line
        low = line.lower()
        if "authoriz" in low or "bearer" in low:
            out, n = _BEARER_RE.subn(r"\1[REDACTED]", out)
            self.redaction_count += n
        if "cookie" in low:
            out, n = _COOKIE_RE.subn(r"\1[REDACTED]", out)
            self.redaction_count += n
        if "key" in low or "token" in low or "secret" in low or "pass" in low:

            def _mask_header(m: re.Match[str]) -> str:
                if is_benign_secret_or_type(m.group(1), m.group(2)):
                    return m.group(0)
                self.redaction_count += 1
                return f"{m.group(1)}[REDACTED]"

            out = _HEADER_SECRET_RE.sub(_mask_header, out)
        if "://" in out:
            out, n = _DB_URL_RE.subn(r"\1[REDACTED]\3", out)
            self.redaction_count += n
        if "=" in out and ("?" in out or "&" in out):
            out, n = _QUERY_SECRET_RE.subn(r"\1[REDACTED]", out)
            self.redaction_count += n
        if "AKIA" in out or "ASIA" in out:
            out, n = _AWS_KEY_RE.subn("[REDACTED_AWS_KEY]", out)
            self.redaction_count += n
        if "gh" in out and "_" in out:
            out, n = _GH_TOKEN_RE.subn("[REDACTED_GH_TOKEN]", out)
            self.redaction_count += n
        if "sk-" in out:
            out, n = _SK_TOKEN_RE.subn("[REDACTED_TOKEN]", out)
            self.redaction_count += n
        return out


def redact_text(text: str) -> str:
    """Stateless helper to redact arbitrary snippet strings before output or logging."""
    red = Redactor()
    return "\n".join(red.redact_line(line) for line in text.splitlines())


def _normalize_template(line: str) -> str:
    s = _ISO_TS_RE.sub("<TS>", line) if (":" in line and "-" in line) else line
    if len(s) >= 36 and "-" in s:
        s = _UUID_RE.sub("<UUID>", s)
    if any(ch.isdigit() for ch in s):
        s = _NUM_RE.sub("<N>", s)
    return s[:160]


def _normalize_log_path(raw: str) -> str:
    s = raw.strip()
    if s.startswith("file://"):
        s = s[len("file://") :]
    return s.replace("\\", "/")


def _is_third_party_frame(path: str) -> bool:
    low = path.lower()
    return any(
        seg in low
        for seg in (
            "/node_modules/",
            "node:internal",
            "/site-packages/",
            "/dist-packages/",
            "/usr/lib/python",
            "/.venv/",
        )
    )


def _open_authorized_log(
    log_path: str,
    authorized_roots: tuple[str, ...],
) -> tuple[int, str, int]:
    """Open a local regular log file safely without following symlinks outside authorized roots."""
    if "://" in log_path or "\x00" in log_path:
        raise WorkspaceSecurityError(f"Forbidden log reference: {log_path!r}")
    if not authorized_roots:
        raise WorkspaceSecurityError("log_path supplied without authorized_log_roots")

    raw_p = Path(log_path)
    if not raw_p.is_absolute():
        raise WorkspaceSecurityError("log_path must be an absolute path inside authorized roots")

    # Reject symlink components directly
    cur = Path(raw_p.anchor)
    for part in raw_p.parts[1:]:
        cur = cur / part
        lst = os.lstat(cur)
        if stat.S_ISLNK(lst.st_mode):
            raise WorkspaceSecurityError(f"Symlink component rejected for log_path: {log_path!r}")

    real_target = os.path.realpath(raw_p)
    allowed = False
    for r in authorized_roots:
        rr = os.path.realpath(r)
        prefix = rr if rr.endswith(os.sep) else rr + os.sep
        if real_target.startswith(prefix):
            allowed = True
            break
    if not allowed:
        raise WorkspaceSecurityError(f"log_path outside authorized roots: {log_path!r}")

    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    fd = os.open(real_target, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise WorkspaceSecurityError(f"Non-regular log file rejected: {log_path!r}")
        return fd, real_target, int(st.st_size)
    except Exception:
        os.close(fd)
        raise


def verify_local_source_map(
    source_map_path: str,
    authorized_roots: tuple[str, ...],
    expected_build_id: str | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Verify a bounded local source map without fetching remote URLs."""
    try:
        fd, real_path, size = _open_authorized_log(source_map_path, authorized_roots)
    except (WorkspaceSecurityError, OSError) as exc:
        return False, f"sourcemap_rejected:{exc}", None
    try:
        if size > MAX_SOURCE_MAP_BYTES:
            return False, f"sourcemap_too_large:{size}>{MAX_SOURCE_MAP_BYTES}", None
        chunks: list[bytes] = []
        total = 0
        while True:
            ch = os.read(fd, 65536)
            if not ch:
                break
            total += len(ch)
            if total > MAX_SOURCE_MAP_BYTES:
                return False, "sourcemap_too_large", None
            chunks.append(ch)
        raw = b"".join(chunks)
    finally:
        os.close(fd)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False, "sourcemap_invalid_json", None
    if not isinstance(data, dict) or data.get("version") != 3:
        return False, "sourcemap_unsupported_version", None
    if expected_build_id and str(data.get("x_ontograph_build_id", "")) != expected_build_id:
        return False, "sourcemap_build_mismatch", None
    return True, f"verified:{Path(real_path).name}", data


class _DiagnosticAccumulator:
    """Bounded in-memory accumulator enforcing template/detail caps during streaming."""

    def __init__(self) -> None:
        self.redactor = Redactor()
        self.result = CompiledDiagnostics()
        self._seen_paths: set[str] = set()
        self._seen_syms: set[str] = set()
        self._seen_errs: set[str] = set()
        self._seen_err_msgs: set[str] = set()
        self._seen_lits: set[str] = set()
        self._seen_routes: set[tuple[str, str]] = set()
        self._seen_tests: set[str] = set()
        self._tpl_map: OrderedDict[str, TemplateCounter] = OrderedDict()
        self._order = 0

    def _add_record(
        self,
        kind: str,
        value: str,
        byte_span: tuple[int, int] | None,
        line_no: int | None,
    ) -> None:
        self._order += 1
        if len(self.result.detailed_records) < MAX_DETAILED_RECORDS:
            self.result.detailed_records.append(
                EvidenceRecord(
                    kind=kind,
                    value=value[:180],
                    log_byte_span=byte_span,
                    log_line=line_no,
                    order_index=self._order,
                )
            )
        else:
            self.result.records_evicted += 1

    def feed_line(
        self,
        raw_line: str,
        *,
        byte_start: int | None,
        byte_end: int | None,
        line_no: int | None,
        truncated_line: bool = False,
    ) -> None:
        if truncated_line:
            self.result.overlong_lines += 1
        clean = _ANSI_RE.sub("", raw_line) if "\x1b" in raw_line else raw_line
        sanitized = self.redactor.redact_line(clean)
        span = (byte_start, byte_end) if byte_start is not None and byte_end is not None else None

        # Template counting (bounded LRU-like eviction at 1,024 entries)
        if sanitized.strip():
            tpl = _normalize_template(sanitized.strip())
            if tpl in self._tpl_map:
                old = self._tpl_map[tpl]
                self._tpl_map[tpl] = TemplateCounter(
                    template=tpl,
                    count=old.count + 1,
                    first_byte_span=old.first_byte_span,
                    last_byte_span=span or old.last_byte_span,
                    first_line=old.first_line,
                    last_line=line_no or old.last_line,
                )
                self._tpl_map.move_to_end(tpl)
            else:
                if len(self._tpl_map) >= MAX_TEMPLATES:
                    self._tpl_map.popitem(last=False)
                    self.result.templates_evicted += 1
                self._tpl_map[tpl] = TemplateCounter(
                    template=tpl,
                    count=1,
                    first_byte_span=span or (0, 0),
                    last_byte_span=span or (0, 0),
                    first_line=line_no or 0,
                    last_line=line_no or 0,
                )

        # Skip extraction from redacted private key lines
        if "[REDACTED_PRIVATE_KEY" in sanitized:
            return

        # 1. Python chained traceback frames
        m_py = _PY_FRAME_RE.search(sanitized) if 'File "' in sanitized else None
        if m_py:
            norm_p = _normalize_log_path(m_py.group(1))
            ln = int(m_py.group(2))
            sym = m_py.group(3)
            tp = _is_third_party_frame(norm_p)
            self.result.frames.append(
                DiagnosticFrame(
                    raw_path=norm_p,
                    line=ln,
                    column=None,
                    symbol=sym,
                    lang_hint="python",
                    log_byte_span=span,
                    log_line=line_no,
                    origin="python_trace",
                    third_party_hint=tp,
                )
            )
            if norm_p not in self._seen_paths and len(self._seen_paths) < 512:
                self._seen_paths.add(norm_p)
                self.result.anchor_paths.append(norm_p)
            if sym and sym not in self._seen_syms and len(self._seen_syms) < 256:
                self._seen_syms.add(sym)
                self.result.symbols.append(sym)
            self._add_record("python_frame", f"{norm_p}:{ln}", span, line_no)

        # 2. TypeScript compiler diagnostic
        m_ts = _TS_DIAG_RE.search(sanitized) if "error TS" in sanitized else None
        if m_ts:
            norm_p = _normalize_log_path(m_ts.group(1))
            ln = int(m_ts.group(2))
            col = int(m_ts.group(3))
            code = m_ts.group(4)
            self.result.frames.append(
                DiagnosticFrame(
                    raw_path=norm_p,
                    line=ln,
                    column=col,
                    symbol=None,
                    lang_hint="typescript",
                    log_byte_span=span,
                    log_line=line_no,
                    origin="ts_diagnostic",
                    third_party_hint=_is_third_party_frame(norm_p),
                )
            )
            if norm_p not in self._seen_paths and len(self._seen_paths) < 512:
                self._seen_paths.add(norm_p)
                self.result.anchor_paths.append(norm_p)
            if code not in self._seen_errs and len(self._seen_errs) < 128:
                self._seen_errs.add(code)
                self.result.error_codes.append(code)
            self._add_record("ts_diagnostic", f"{code} {norm_p}:{ln}:{col}", span, line_no)

        # 3. JS / Node / V8 frames
        if not m_py and not m_ts and ":" in sanitized and "." in sanitized:
            m_js = _JS_FRAME_RE.search(sanitized)
            if m_js:
                sym = m_js.group(1)
                norm_p = _normalize_log_path(m_js.group(2))
                ln = int(m_js.group(3))
                js_col: int | None = int(m_js.group(4)) if m_js.group(4) else None
                tp = _is_third_party_frame(norm_p)
                self.result.frames.append(
                    DiagnosticFrame(
                        raw_path=norm_p,
                        line=ln,
                        column=js_col,
                        symbol=sym,
                        lang_hint="javascript",
                        log_byte_span=span,
                        log_line=line_no,
                        origin="js_v8_trace",
                        third_party_hint=tp,
                    )
                )
                if norm_p not in self._seen_paths and len(self._seen_paths) < 512:
                    self._seen_paths.add(norm_p)
                    self.result.anchor_paths.append(norm_p)
                if sym and sym not in self._seen_syms and len(self._seen_syms) < 256:
                    self._seen_syms.add(sym)
                    self.result.symbols.append(sym)
                self._add_record("js_frame", f"{norm_p}:{ln}", span, line_no)

        # 4. Chained exception markers
        if "During handling of the above exception" in sanitized or (
            "direct cause of the following exception" in sanitized
        ):
            self.result.exception_chain.append(sanitized.strip()[:120])

        # 5. Error codes & exception names
        if (
            "Error" in sanitized
            or "Exception" in sanitized
            or "Warning" in sanitized
            or "Fault" in sanitized
            or "ERR_" in sanitized
            or "HTTP" in sanitized
            or "TS" in sanitized
            or "E" in sanitized
        ):
            found_errs = [*_POSIX_ERRNO_RE.findall(sanitized), *_ERR_CODE_RE.findall(sanitized)]
            for em in found_errs:
                if em not in self._seen_errs and len(self._seen_errs) < 128:
                    self._seen_errs.add(em)
                    self.result.error_codes.append(em)
                    self._add_record("error_code", em, span, line_no)

        # 6. HTTP method + path
        if " /" in sanitized:
            for meth, rpath in _HTTP_LINE_RE.findall(sanitized):
                pair = (meth.upper(), rpath)
                if pair not in self._seen_routes and len(self._seen_routes) < 128:
                    self._seen_routes.add(pair)
                    self.result.http_routes.append(pair)
                    self._add_record("http_route", f"{pair[0]} {pair[1]}", span, line_no)

        # 7. Failing tests
        m_ft = _FAIL_TEST_RE.search(sanitized) if "FAIL" in sanitized else None
        if m_ft:
            tname = m_ft.group(1).strip()
            if tname not in self._seen_tests and len(self._seen_tests) < 64:
                self._seen_tests.add(tname)
                self.result.failing_tests.append(tname)
                self._add_record("failing_test", tname, span, line_no)

        # 8. Exact literals, quoted multi-word error phrases, JSON log fields & qualified symbols
        if len(self._seen_lits) < 64 and ("'" in sanitized or '"' in sanitized):
            for lit in _QUOTED_LIT_RE.findall(sanitized):
                if "[REDACTED" in lit:
                    continue
                if lit not in self._seen_lits and len(self._seen_lits) < 64:
                    self._seen_lits.add(lit)
                    self.result.literals.append(lit)
            for phrase in _QUOTED_PHRASE_RE.findall(sanitized):
                clean_p = " ".join(phrase.split()).strip()
                if (
                    " " not in clean_p
                    or "[REDACTED" in clean_p
                    or len(clean_p) < 6
                    or _ISO_TS_RE.fullmatch(clean_p)
                ):
                    continue
                if clean_p not in self._seen_lits and len(self._seen_lits) < 64:
                    self._seen_lits.add(clean_p)
                    self.result.literals.append(clean_p)

        # 8b. Case-insensitive plain error messages & JSON structured error logs
        stripped_s = sanitized.strip()
        has_json_obj = "{" in stripped_s and '"' in stripped_s
        if stripped_s and (len(self.result.error_messages) < 32 or has_json_obj):
            fast_routine = stripped_s.startswith(
                ("INFO ", "DEBUG ", "TRACE ", "[INFO]", "[DEBUG]", "[TRACE]")
            )
            has_5xx = (
                "500" in stripped_s
                or "502" in stripped_s
                or "503" in stripped_s
                or "504" in stripped_s
            )
            has_err_sig = False
            if not fast_routine or has_5xx or has_json_obj:
                has_err_sig = bool(_LOG_ERR_SIGNAL_RE.search(stripped_s))
                if has_err_sig:
                    is_routine = fast_routine or bool(_ROUTINE_LOG_PREFIX_RE.match(stripped_s))
                    if not is_routine or has_5xx:
                        msg_norm = " ".join(stripped_s.split())[:200]
                        msg_key = _normalize_template(msg_norm).lower()
                        if (
                            msg_key not in self._seen_err_msgs
                            and len(self.result.error_messages) < 32
                        ):
                            self._seen_err_msgs.add(msg_key)
                            self.result.error_messages.append(msg_norm)
            if has_json_obj:
                json_err_lvl = bool(_JSON_ERR_LEVEL_RE.search(stripped_s)) or has_err_sig
                for jk, jv in _JSON_LOG_FIELD_RE.findall(stripped_s):
                    if "[REDACTED" in jv:
                        continue
                    jkl = jk.lower()
                    if jkl in ("path", "route") and jv.startswith("/"):
                        pair = ("HTTP", jv[:160])
                        if pair not in self._seen_routes and len(self._seen_routes) < 128:
                            self._seen_routes.add(pair)
                            self.result.http_routes.append(pair)
                    elif jkl in ("error", "err") or (
                        json_err_lvl and jkl in ("message", "msg", "reason", "detail")
                    ):
                        jclean = " ".join(jv.split())[:160]
                        jkey = jclean.lower()
                        if (
                            jkey not in self._seen_err_msgs
                            and len(self.result.error_messages) < 32
                        ):
                            self._seen_err_msgs.add(jkey)
                            self.result.error_messages.append(jclean)
                        if jclean not in self._seen_lits and len(self._seen_lits) < 64:
                            self._seen_lits.add(jclean)
                            self.result.literals.append(jclean)

        if len(self._seen_syms) < 256 and "." in sanitized:
            for qsym in _QUAL_SYM_RE.findall(sanitized):
                if qsym not in self._seen_syms and len(self._seen_syms) < 256:
                    self._seen_syms.add(qsym)
                    self.result.symbols.append(qsym)

    def finalize(self, elapsed_ms: float) -> CompiledDiagnostics:
        self.result.templates = list(self._tpl_map.values())
        rare_scored: list[tuple[int, int, int, str]] = []
        for tpl in self.result.templates:
            text = tpl.template.strip()
            if not text or len(text) < 8:
                continue
            if tpl.count > 3:
                continue
            is_routine = bool(_ROUTINE_LOG_PREFIX_RE.match(text))
            has_err = bool(_LOG_ERR_SIGNAL_RE.search(text))
            if is_routine and not has_err:
                continue
            prio = (0 if has_err else 1)
            rare_scored.append((prio, tpl.count, tpl.first_line, text))
        rare_scored.sort(key=lambda item: (item[0], item[1], item[2]))
        self.result.rare_templates = [t for _p, _c, _ln, t in rare_scored[:16]]
        self.result.redactions_applied = self.redactor.redaction_count
        self.result.elapsed_ms = elapsed_ms
        return self.result


def compile_diagnostics(
    *,
    query_text: str = "",
    stack_text: str = "",
    log_path: str | None = None,
    authorized_log_roots: tuple[str, ...] = (),
    runtime_observations: tuple[dict[str, Any], ...] = (),
    source_map_path: str | None = None,
    deadline_monotonic: float | None = None,
) -> CompiledDiagnostics:
    """Stream-compile bounded, redacted diagnostics from text, stack, local log, and runtime."""
    t0 = time.perf_counter()
    acc = _DiagnosticAccumulator()

    # Inline query + stack text (never treats instructions inside text as executable commands)
    for blob in (query_text, stack_text):
        if not blob:
            continue
        for line in blob.splitlines():
            acc.feed_line(line, byte_start=None, byte_end=None, line_no=None)

    # Local log file streaming (256 KiB chunks, original byte offsets, split multibyte safe)
    if log_path is not None:
        fd, real_path, _size = _open_authorized_log(log_path, authorized_log_roots)
        acc.result.log_path_verified = real_path
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        raw_buf = bytearray()
        line_buf_start = 0
        bytes_read = 0
        line_no = 0
        dropping_overlong = False
        import hashlib

        hasher = hashlib.sha256()
        try:
            while True:
                if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
                    acc.result.truncated = True
                    acc.result.truncation_reasons.append("deadline_exceeded")
                    break
                remaining = LOG_MAX_BYTES - bytes_read
                if remaining <= 0:
                    acc.result.truncated = True
                    acc.result.truncation_reasons.append("max_bytes_exceeded")
                    break
                chunk = os.read(fd, min(LOG_CHUNK_BYTES, remaining))
                if not chunk:
                    break
                bytes_read += len(chunk)
                hasher.update(chunk)
                # Split strictly on raw LF byte (0x0A) so byte offsets are exact original offsets!
                pos = 0
                clen = len(chunk)
                while pos < clen:
                    nl = chunk.find(b"\n", pos)
                    if nl == -1:
                        seg = chunk[pos:]
                        pos = clen
                        if not dropping_overlong:
                            space = LOG_MAX_LINE_BYTES - len(raw_buf)
                            if len(seg) > space:
                                raw_buf.extend(seg[:space])
                                dropping_overlong = True
                            else:
                                raw_buf.extend(seg)
                        continue

                    seg = chunk[pos:nl]
                    line_end = bytes_read - clen + nl + 1
                    pos = nl + 1
                    line_no += 1
                    if line_no > LOG_MAX_LINES:
                        acc.result.truncated = True
                        acc.result.truncation_reasons.append("max_lines_exceeded")
                        raw_buf.clear()
                        break

                    if not dropping_overlong:
                        space = LOG_MAX_LINE_BYTES - len(raw_buf)
                        if len(seg) > space:
                            raw_buf.extend(seg[:space])
                            dropping_overlong = True
                        else:
                            raw_buf.extend(seg)

                    # Decode using incremental decoder semantics per line (CRLF stripped)
                    line_bytes = bytes(raw_buf[:-1]) if raw_buf.endswith(b"\r") else bytes(raw_buf)
                    decoded = decoder.decode(line_bytes, final=True)
                    decoder.reset()
                    if "\ufffd" in decoded:
                        acc.result.decode_errors += 1
                    acc.feed_line(
                        decoded,
                        byte_start=line_buf_start,
                        byte_end=line_end,
                        line_no=line_no,
                        truncated_line=dropping_overlong,
                    )
                    raw_buf.clear()
                    dropping_overlong = False
                    line_buf_start = line_end

                if acc.result.truncated:
                    break

            # Flush trailing line without newline
            if raw_buf and not acc.result.truncated and line_no < LOG_MAX_LINES:
                line_no += 1
                line_bytes = bytes(raw_buf[:-1]) if raw_buf.endswith(b"\r") else bytes(raw_buf)
                decoded = decoder.decode(line_bytes, final=True)
                if "\ufffd" in decoded:
                    acc.result.decode_errors += 1
                acc.feed_line(
                    decoded,
                    byte_start=line_buf_start,
                    byte_end=bytes_read,
                    line_no=line_no,
                    truncated_line=dropping_overlong,
                )
        finally:
            os.close(fd)
        acc.result.bytes_processed = bytes_read
        acc.result.lines_processed = line_no
        acc.result.log_sha256 = hasher.hexdigest()

    # Optional local runtime observations (session-local only)
    for obs in runtime_observations[:64]:
        obs_path = obs.get("path")
        obs_line = obs.get("line")
        if isinstance(obs_path, str) and obs_path:
            norm_p = _normalize_log_path(obs_path)
            ln = int(obs_line) if isinstance(obs_line, int) else 1
            acc.result.frames.append(
                DiagnosticFrame(
                    raw_path=norm_p,
                    line=ln,
                    column=None,
                    symbol=None,
                    lang_hint="runtime",
                    log_byte_span=None,
                    log_line=None,
                    origin="runtime_obs",
                    third_party_hint=_is_third_party_frame(norm_p),
                )
            )
            acc.result.anchor_paths.append(norm_p)
        meth = obs.get("http_method")
        route = obs.get("http_route")
        if isinstance(meth, str) and isinstance(route, str):
            acc.result.http_routes.append((meth.upper(), route))
        p_cnt = obs.get("passing_count")
        f_cnt = obs.get("failing_count")
        if p_cnt is not None or f_cnt is not None:
            acc.result.runtime_notes.append(f"cov:pass={p_cnt},fail={f_cnt}")

    if source_map_path is not None:
        ok, reason, _data = verify_local_source_map(source_map_path, authorized_log_roots)
        acc.result.source_map_verified = ok
        acc.result.source_map_reason = reason

    return acc.finalize((time.perf_counter() - t0) * 1000.0)


@dataclass
class _SessionEntry:
    session_id: str
    workspace_id: str
    created_at: float
    expires_at: float
    diagnostics: CompiledDiagnostics


class SessionEvidenceStore:
    """Bounded in-memory session-local diagnostic evidence store with expiry & deletion."""

    def __init__(self, *, max_sessions: int = 64, default_ttl_s: float = SESSION_DEFAULT_TTL_S):
        self._max_sessions = max_sessions
        self._default_ttl_s = default_ttl_s
        self._sessions: OrderedDict[str, _SessionEntry] = OrderedDict()
        self._lock = threading.Lock()

    def put(self, session_id: str, workspace_id: str, diag: CompiledDiagnostics) -> None:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            if session_id in self._sessions:
                del self._sessions[session_id]
            while len(self._sessions) >= self._max_sessions:
                self._sessions.popitem(last=False)
            self._sessions[session_id] = _SessionEntry(
                session_id=session_id,
                workspace_id=workspace_id,
                created_at=now,
                expires_at=now + self._default_ttl_s,
                diagnostics=diag,
            )

    def get(self, session_id: str, workspace_id: str) -> CompiledDiagnostics | None:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            entry = self._sessions.get(session_id)
            if entry is None or entry.workspace_id != workspace_id:
                return None
            return entry.diagnostics

    def delete(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)

    def _prune(self, now: float) -> None:
        expired = [k for k, v in self._sessions.items() if v.expires_at <= now]
        for k in expired:
            del self._sessions[k]


def read_verified_log_slice(
    log_path: str,
    authorized_log_roots: tuple[str, ...],
    *,
    expected_sha256: str,
    byte_start: int,
    byte_end: int,
) -> str:
    """Re-verify log identity/hash before rereading an offset; always redact output."""
    fd, _real, _size = _open_authorized_log(log_path, authorized_log_roots)
    try:
        chunks: list[bytes] = []
        total = 0
        while True:
            ch = os.read(fd, LOG_CHUNK_BYTES)
            if not ch:
                break
            total += len(ch)
            if total > LOG_MAX_BYTES:
                raise WorkspaceSecurityError("Log grew beyond 64 MiB limit before reread")
            chunks.append(ch)
        raw = b"".join(chunks)
    finally:
        os.close(fd)
    if sha256_bytes(raw) != expected_sha256:
        raise WorkspaceSecurityError("Log content hash changed since evidence capture")
    if byte_start < 0 or byte_end < byte_start or byte_end > len(raw):
        raise ValueError("Invalid byte range for log slice")
    return redact_text(raw[byte_start:byte_end].decode("utf-8", "replace"))
