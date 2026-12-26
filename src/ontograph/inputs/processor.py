"""Deterministic Phase 4B input processing & streaming diagnostic distillation adapter.

Reuses Phase 2's `_DiagnosticAccumulator`, `CompiledDiagnostics`, `DiagnosticFrame`,
`SessionEvidenceStore`, and `compact_query_text` in a single streaming pass over inline
logs or descriptor-verified local log files (never writes pasted logs to disk).
"""

from __future__ import annotations

import codecs
import hashlib
import json
import os
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ontograph.errors import WorkspaceSecurityError
from ontograph.inputs.contracts import (
    DEFAULT_MAX_TEMPLATES_SUMMARY,
    DiagnosticInput,
    ErrorEvidence,
    FrameEvidence,
    HttpEvidence,
    InputLimits,
    InputMode,
    InputStatus,
    InputValidationError,
    ProcessedInput,
    RuntimeIdEvidence,
    UserAssertions,
)
from ontograph.inputs.security import (
    ProductionRedactor,
    open_authorized_log_fd,
    redact_production_text,
    sanitize_error_message,
)
from ontograph.retrieval.diagnostics import (
    _ERR_CODE_RE,
    _HTTP_LINE_RE,
    SESSION_DEFAULT_TTL_S,
    CompiledDiagnostics,
    DiagnosticFrame,
    Redactor,
    SessionEvidenceStore,
    _DiagnosticAccumulator,
    _is_third_party_frame,
    _normalize_log_path,
)
from ontograph.retrieval.query_compaction import compact_query_text


class _NoopRedactor(Redactor):
    """Avoids double-running redaction inside Phase 2's accumulator."""

    def redact_line(self, line: str) -> str:
        return line

# Additive bounded regexes (fast keyword-gated) for formats Phase 2 did not deeply parse.
_JAVA_FRAME_RE = re.compile(
    r"^\s*at\s+([A-Za-z0-9_.$]{1,160})\(([A-Za-z0-9_.-]{1,120}\.(?:java|kt)):(\d{1,7})\)"
)
_GO_LOC_RE = re.compile(
    r"^\s*((?:/|\.{1,2}/|[A-Za-z0-9_.-]+/)[^\s:()]{1,300}\.go):(\d{1,7})(?:\s+\+0x[0-9a-fA-F]+)?\s*$"
)
_GO_FUNC_RE = re.compile(r"^([A-Za-z0-9_./*()-]{1,160})\([^)]{0,200}\)\s*$")
_CAUSE_RE = re.compile(
    r"(?i)^\s*(?:Caused by:|\[cause\]:|The above exception was the direct cause|"
    r"During handling of the above exception)"
)
_PRIMARY_ERR_LINE_RE = re.compile(
    r"(?i)\b([A-Z][A-Za-z0-9_.$]{1,64}(?:Error|Exception|Fault|Panic)|panic:|"
    r"FATAL|ERROR|UnhandledPromiseRejection|Uncaught)\b"
)
_PLAIN_ERR_LINE_RE = re.compile(
    r"(?i)(?:(?:^|\s|\[)(ERROR|FATAL|CRITICAL|ERR|FAIL(?:ED)?|PANIC)(?:\]|\s*:|\s+)|"
    r"\b(timeout|timed\s+out|refused|denied|rejected|expired|corrupt|deadlock|"
    r"unable\s+to|could\s+not)\b)"
)
_ROUTINE_PREFIX_RE = re.compile(
    r"(?i)^\s*(?:\[?(?:info|debug|trace)\]?[\s:|>-]|"
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\s+\[?(?:info|debug|trace)\]?\b)"
)
MAX_RAW_MULTILINE_QUERY_BYTES = 256 * 1024
_DB_ERR_RE = re.compile(
    r"(?i)\b(SQLException|OperationalError|IntegrityError|ProgrammingError|DatabaseError|"
    r"PrismaClient[A-Za-z]*Error|SQLSTATE\[[0-9A-Z]{5}\]|deadlock detected|"
    r"ER_[A-Z_]{3,32}|ECONNREFUSED|connection refused.*(?:5432|3306|6379|27017))\b"
)
_HTTP_STATUS_RE = re.compile(
    r'(?:status(?:_code)?["\']?\s*[:=]\s*|HTTP/\d\.\d"\s+|HTTP\s+|->\s*|returned\s+)([45]\d{2})\b'
)
_RUNTIME_ID_RE = re.compile(
    r"(?i)\b(request_id|req_id|trace_id|correlation_id|error_id|job_id|order_id|req)"
    r"\s*[:=]\s*['\"]?([A-Za-z0-9_.:-]{4,64})"
)
_BUG_SIGNAL_RE = re.compile(
    r"(?i)\b(traceback|exception|error|panic|crash|failed|failure|stack\s*trace|"
    r"http\s*[45]\d{2}|status\s*[=:]\s*[45]\d{2}|caused\s+by|segfault|timeout|econnrefused)\b"
)


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8", errors="surrogatepass"))


def _detect_input_mode(inp: DiagnosticInput) -> InputMode:
    has_inline = bool(inp.log)
    has_file = inp.log_path is not None
    has_stack = bool(inp.stack)
    has_explicit = bool(inp.paths or inp.symbols or inp.routes)
    has_query = bool(inp.query.strip())

    diag_sources = int(has_inline) + int(has_file) + int(has_stack)
    if diag_sources > 1 or (diag_sources >= 1 and has_explicit):
        return InputMode.MIXED
    if has_file:
        return InputMode.LOCAL_LOG
    if has_inline:
        return InputMode.INLINE_LOG
    if has_stack:
        return InputMode.INLINE_LOG
    if has_explicit:
        return InputMode.EXPLICIT_EVIDENCE
    if has_query:
        return InputMode.NATURAL_LANGUAGE
    return InputMode.NATURAL_LANGUAGE


def _is_bug_diagnostic(inp: DiagnosticInput, query_text: str) -> bool:
    if inp.log or inp.log_path is not None or inp.stack:
        return True
    return bool(_BUG_SIGNAL_RE.search(query_text))


class _BoundedErrorTracker:
    """Tracks distinct errors (incl. rare early/late ones) independently of noisy templates."""

    def __init__(self, max_items: int) -> None:
        self._max_items = max_items
        self._items: dict[tuple[str, str], ErrorEvidence] = {}

    def record(
        self,
        *,
        kind: str,
        message: str,
        error_type: str | None,
        line_no: int | None,
        span: tuple[int, int] | None,
        source: str,
    ) -> None:
        norm_msg = " ".join(message.split())[:220]
        key = (kind, norm_msg.lower())
        existing = self._items.get(key)
        if existing is not None:
            self._items[key] = ErrorEvidence(
                kind=existing.kind,
                message=existing.message,
                error_type=existing.error_type or error_type,
                count=existing.count + 1,
                first_line=existing.first_line,
                last_line=line_no if line_no is not None else existing.last_line,
                first_byte_span=existing.first_byte_span,
                last_byte_span=span if span is not None else existing.last_byte_span,
                source=existing.source,
            )
            return
        if len(self._items) >= self._max_items:
            return
        self._items[key] = ErrorEvidence(
            kind=kind,
            message=norm_msg,
            error_type=error_type,
            count=1,
            first_line=line_no,
            last_line=line_no,
            first_byte_span=span,
            last_byte_span=span,
            source=source,
        )

    def values(self) -> tuple[ErrorEvidence, ...]:
        # Prioritize causes, DB errors, primary errors, HTTP errors, then codes; keep rare ones.
        priority = {
            "exception_cause": 0,
            "db_error": 1,
            "primary_error": 2,
            "http_error": 3,
            "error_code": 4,
        }
        return tuple(
            sorted(
                self._items.values(),
                key=lambda e: (priority.get(e.kind, 9), e.first_line or 0, e.message),
            )
        )


class _EnrichedAccumulator:
    """Wraps Phase 2 `_DiagnosticAccumulator` + `ProductionRedactor` in a single streaming pass."""

    def __init__(self, limits: InputLimits) -> None:
        self.limits = limits
        self.redactor = ProductionRedactor()
        self.base = _DiagnosticAccumulator()
        self.base.redactor = _NoopRedactor()
        self.errors = _BoundedErrorTracker(limits.max_errors_kept)
        self.causes: list[str] = []
        self._seen_causes: set[str] = set()
        self._http_map: dict[tuple[str, str, int | None], HttpEvidence] = {}
        self.runtime_ids: list[RuntimeIdEvidence] = []
        self._seen_rids: set[tuple[str, str]] = set()
        self.frame_sources: list[tuple[DiagnosticFrame, str]] = []
        self._pending_go_func: str | None = None
        self._pending_go_line: int | None = None
        self._total_non_empty_lines = 0
        self._base_frames_len = 0

    def _sync_new_base_frames(self, source: str) -> None:
        cur_len = len(self.base.result.frames)
        if cur_len > self._base_frames_len:
            for fr in self.base.result.frames[self._base_frames_len : cur_len]:
                self.frame_sources.append((fr, source))
            self._base_frames_len = cur_len

    def feed_line(
        self,
        raw_line: str,
        *,
        source: str,
        byte_start: int | None,
        byte_end: int | None,
        line_no: int | None,
        truncated_line: bool = False,
        extract_bugs: bool = True,
    ) -> None:
        sanitized_for_check = self.redactor.redact_line(raw_line)
        self.base.feed_line(
            sanitized_for_check,
            byte_start=byte_start,
            byte_end=byte_end,
            line_no=line_no,
            truncated_line=truncated_line,
        )

        self._sync_new_base_frames(source)
        stripped = sanitized_for_check.strip()
        if not stripped:
            return
        self._total_non_empty_lines += 1

        if "[REDACTED_PRIVATE_KEY" in stripped or not extract_bugs:
            return

        span = (byte_start, byte_end) if byte_start is not None and byte_end is not None else None

        # 1. Java stack frames
        if ".java:" in stripped or ".kt:" in stripped:
            mj = _JAVA_FRAME_RE.match(stripped)
            if mj:
                sym = mj.group(1)
                jpath = mj.group(2)
                jline = int(mj.group(3))
                lang = "kotlin" if jpath.endswith(".kt") else "java"
                fr = DiagnosticFrame(
                    raw_path=jpath,
                    line=jline,
                    column=None,
                    symbol=sym,
                    lang_hint=lang,
                    log_byte_span=span,
                    log_line=line_no,
                    origin="java_trace",
                    third_party_hint=jpath.startswith(("java/", "javax/", "sun/"))
                    or sym.startswith(("java.", "javax.", "sun.", "org.springframework.")),
                )
                self.base.result.frames.append(fr)
                self._sync_new_base_frames(source)
                if jpath not in self.base._seen_paths and len(self.base._seen_paths) < 512:
                    self.base._seen_paths.add(jpath)
                    self.base.result.anchor_paths.append(jpath)
                if sym not in self.base._seen_syms and len(self.base._seen_syms) < 256:
                    self.base._seen_syms.add(sym)
                    self.base.result.symbols.append(sym)
                self.base._add_record("java_frame", f"{jpath}:{jline}", span, line_no)

        # 2. Go panic trace frames (pair function header line with following file.go:line)
        if ".go:" in stripped:
            mg = _GO_LOC_RE.match(stripped)
            if mg:
                gpath = _normalize_log_path(mg.group(1))
                gline = int(mg.group(2))
                gsym = (
                    self._pending_go_func
                    if self._pending_go_line is not None
                    and line_no is not None
                    and line_no - self._pending_go_line <= 1
                    else None
                )
                fr = DiagnosticFrame(
                    raw_path=gpath,
                    line=gline,
                    column=None,
                    symbol=gsym,
                    lang_hint="go",
                    log_byte_span=span,
                    log_line=line_no,
                    origin="go_panic_trace",
                    third_party_hint=_is_third_party_frame(gpath) or "/pkg/mod/" in gpath,
                )
                self.base.result.frames.append(fr)
                self._sync_new_base_frames(source)
                if gpath not in self.base._seen_paths and len(self.base._seen_paths) < 512:
                    self.base._seen_paths.add(gpath)
                    self.base.result.anchor_paths.append(gpath)
                if gsym and gsym not in self.base._seen_syms and len(self.base._seen_syms) < 256:
                    self.base._seen_syms.add(gsym)
                    self.base.result.symbols.append(gsym)
                self.base._add_record("go_frame", f"{gpath}:{gline}", span, line_no)
                self._pending_go_func = None
        elif (
            "(" in stripped
            and stripped.endswith(")")
            and not stripped.startswith(("at ", "File "))
        ):
            mgf = _GO_FUNC_RE.match(stripped)
            if mgf and ("/" in mgf.group(1) or "." in mgf.group(1)):
                self._pending_go_func = mgf.group(1)
                self._pending_go_line = line_no

        # 3. Nested exception causes
        if (
            "Caused by:" in stripped
            or "[cause]:" in stripped
            or "direct cause of" in stripped
            or "During handling of the above exception" in stripped
        ) and _CAUSE_RE.match(stripped):
            cmsg = stripped[:200]
            if cmsg not in self._seen_causes and len(self.causes) < 32:
                self._seen_causes.add(cmsg)
                self.causes.append(cmsg)
            self.errors.record(
                kind="exception_cause",
                message=cmsg,
                error_type=None,
                line_no=line_no,
                span=span,
                source=source,
            )

        # 4. Database errors
        if (
            "SQL" in stripped
            or "Error" in stripped
            or "deadlock" in stripped.lower()
            or "ER_" in stripped
            or "ECONNREFUSED" in stripped
        ):
            mdb = _DB_ERR_RE.search(stripped)
            if mdb:
                self.errors.record(
                    kind="db_error",
                    message=stripped,
                    error_type=mdb.group(1),
                    line_no=line_no,
                    span=span,
                    source=source,
                )

        # 5. Primary error messages (case-insensitive; skip routine INFO/DEBUG chatter)
        is_routine_log = stripped.startswith(
            ("INFO ", "DEBUG ", "TRACE ", "[INFO]", "[DEBUG]", "[TRACE]")
        )
        if not is_routine_log:
            low_s = stripped.lower()
            if (
                "error" in low_s
                or "exception" in low_s
                or "panic" in low_s
                or "fatal" in low_s
                or "fault" in low_s
                or "uncaught" in low_s
                or "unhandled" in low_s
                or "failed" in low_s
                or "timeout" in low_s
                or "timed out" in low_s
                or "rejected" in low_s
                or "refused" in low_s
                or "denied" in low_s
                or "expired" in low_s
                or "deadlock" in low_s
            ) and not _ROUTINE_PREFIX_RE.match(stripped):
                mp = _PRIMARY_ERR_LINE_RE.search(stripped)
                if mp:
                    etype = mp.group(1).rstrip(":")
                    self.errors.record(
                        kind="primary_error",
                        message=stripped,
                        error_type=etype,
                        line_no=line_no,
                        span=span,
                        source=source,
                    )
                    if (
                        etype.lower() not in ("error", "fatal", "panic")
                        and etype not in self.base._seen_errs
                        and len(self.base._seen_errs) < 128
                    ):
                        em = _ERR_CODE_RE.search(etype)
                        tok = em.group(1) if em else etype
                        if tok not in self.base._seen_errs:
                            self.base._seen_errs.add(tok)
                            self.base.result.error_codes.append(tok)
                else:
                    m_plain = _PLAIN_ERR_LINE_RE.search(stripped)
                    if m_plain:
                        etype_p = (m_plain.group(1) or m_plain.group(2) or "ERROR").upper()
                        self.errors.record(
                            kind="primary_error",
                            message=stripped,
                            error_type=etype_p,
                            line_no=line_no,
                            span=span,
                            source=source,
                        )

        # 6. HTTP (method, route, status_code)
        if " /" in stripped:
            m_http = _HTTP_LINE_RE.search(stripped)
            if m_http:
                meth = m_http.group(1).upper()
                route = m_http.group(2)
                m_st = _HTTP_STATUS_RE.search(stripped)
                status_code = int(m_st.group(1)) if m_st else None
                key = (meth, route, status_code)
                old_h = self._http_map.get(key)
                if old_h is not None:
                    self._http_map[key] = HttpEvidence(
                        method=meth,
                        route=route,
                        status_code=status_code,
                        count=old_h.count + 1,
                        first_line=old_h.first_line,
                        last_line=line_no if line_no is not None else old_h.last_line,
                        source=old_h.source,
                    )
                elif len(self._http_map) < 64:
                    self._http_map[key] = HttpEvidence(
                        method=meth,
                        route=route,
                        status_code=status_code,
                        count=1,
                        first_line=line_no,
                        last_line=line_no,
                        source=source,
                    )
                if status_code is not None and status_code >= 400:
                    self.errors.record(
                        kind="http_error",
                        message=f"{meth} {route} HTTP {status_code}",
                        error_type=f"HTTP_{status_code}",
                        line_no=line_no,
                        span=span,
                        source=source,
                    )

        # 7. Runtime correlation identifiers (bounded, skip redacted values)
        if len(self.runtime_ids) < self.limits.max_runtime_ids and (
            "_id" in stripped.lower() or "req=" in stripped.lower() or "req:" in stripped.lower()
        ):
            for rk, rv in _RUNTIME_ID_RE.findall(stripped):
                if "[REDACTED" in rv:
                    continue
                pair = (rk.lower(), rv)
                if (
                    pair not in self._seen_rids
                    and len(self.runtime_ids) < self.limits.max_runtime_ids
                ):
                    self._seen_rids.add(pair)
                    self.runtime_ids.append(
                        RuntimeIdEvidence(kind=rk.lower(), value=rv, line=line_no, source=source)
                    )

    def select_frames(self) -> tuple[tuple[FrameEvidence, ...], int]:
        """Keep all app frames plus boundary third-party frames (or all if zero app frames)."""
        has_app = any(not fr.third_party_hint for fr, _src in self.frame_sources)
        kept: list[FrameEvidence] = []
        dropped_tp = 0
        total = len(self.frame_sources)
        for idx, (fr, src) in enumerate(self.frame_sources):
            keep_reason: str | None = None
            if fr.third_party_hint:
                if not has_app:
                    keep_reason = "no_app_frames_present"
                else:
                    prev_app = idx > 0 and not self.frame_sources[idx - 1][0].third_party_hint
                    next_app = (
                        idx + 1 < total and not self.frame_sources[idx + 1][0].third_party_hint
                    )
                    if prev_app or next_app:
                        keep_reason = "boundary_to_app_frame"
                if keep_reason is None:
                    dropped_tp += 1
                    continue
            if len(kept) < self.limits.max_frames_kept:
                kept.append(
                    FrameEvidence(
                        frame=fr,
                        source=src,
                        third_party_kept_reason=keep_reason,
                    )
                )
        return tuple(kept), dropped_tp


@dataclass(frozen=True)
class _CacheEntry:
    workspace_id: str
    expires_at: float
    processed: ProcessedInput


class _WorkspaceEvidenceCache:
    """Bounded, TTL-enforced, workspace-isolated cache avoiding duplicate log reads."""

    def __init__(self, *, max_entries: int = 32, default_ttl_s: float = SESSION_DEFAULT_TTL_S):
        self._max_entries = max(4, int(max_entries))
        self._default_ttl_s = max(1.0, float(default_ttl_s))
        self._entries: OrderedDict[tuple[str, str, str], _CacheEntry] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, session_id: str, workspace_id: str, key_digest: str) -> ProcessedInput | None:
        now = time.monotonic()
        full_key = (workspace_id, session_id, key_digest)
        with self._lock:
            self._prune(now)
            entry = self._entries.get(full_key)
            if entry is None or entry.workspace_id != workspace_id:
                return None
            self._entries.move_to_end(full_key)
            return entry.processed

    def put(
        self, session_id: str, workspace_id: str, key_digest: str, value: ProcessedInput
    ) -> None:
        now = time.monotonic()
        full_key = (workspace_id, session_id, key_digest)
        with self._lock:
            self._prune(now)
            self._entries.pop(full_key, None)
            while len(self._entries) >= self._max_entries:
                self._entries.popitem(last=False)
            self._entries[full_key] = _CacheEntry(
                workspace_id=workspace_id,
                expires_at=now + self._default_ttl_s,
                processed=value,
            )

    def _prune(self, now: float) -> None:
        expired = [k for k, v in self._entries.items() if v.expires_at <= now]
        for k in expired:
            del self._entries[k]


def _stream_bytes_source(
    read_chunk: Any,
    *,
    acc: _EnrichedAccumulator,
    source: str,
    max_bytes: int,
    max_lines: int,
    max_line_bytes: int,
    chunk_bytes: int,
    deadline_monotonic: float | None,
    extract_bugs: bool,
) -> tuple[int, int, str, bool, list[str], int]:
    """Stream raw bytes (file fd or in-memory UTF-8 view) strictly on LF with exact offsets."""
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    raw_buf = bytearray()
    line_buf_start = 0
    bytes_read = 0
    line_no = 0
    dropping_overlong = False
    truncated = False
    trunc_reasons: list[str] = []
    decode_errors = 0
    hasher = hashlib.sha256()

    while True:
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            truncated = True
            trunc_reasons.append("deadline_exceeded")
            break
        remaining = max_bytes - bytes_read
        if remaining <= 0:
            truncated = True
            trunc_reasons.append("max_bytes_exceeded")
            break
        chunk = read_chunk(min(chunk_bytes, remaining))
        if not chunk:
            break
        bytes_read += len(chunk)
        hasher.update(chunk)
        pos = 0
        clen = len(chunk)
        while pos < clen:
            nl = chunk.find(b"\n", pos)
            if nl == -1:
                seg = chunk[pos:]
                pos = clen
                if not dropping_overlong:
                    space = max_line_bytes - len(raw_buf)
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
            if line_no > max_lines:
                truncated = True
                trunc_reasons.append("max_lines_exceeded")
                raw_buf.clear()
                break
            if not dropping_overlong:
                space = max_line_bytes - len(raw_buf)
                if len(seg) > space:
                    raw_buf.extend(seg[:space])
                    dropping_overlong = True
                else:
                    raw_buf.extend(seg)

            line_bytes = bytes(raw_buf[:-1]) if raw_buf.endswith(b"\r") else bytes(raw_buf)
            decoded = decoder.decode(line_bytes, final=True)
            decoder.reset()
            if "\ufffd" in decoded:
                decode_errors += 1
            acc.feed_line(
                decoded,
                source=source,
                byte_start=line_buf_start,
                byte_end=line_end,
                line_no=line_no,
                truncated_line=dropping_overlong,
                extract_bugs=extract_bugs,
            )
            raw_buf.clear()
            dropping_overlong = False
            line_buf_start = line_end

        if truncated:
            break

    if raw_buf and not truncated and line_no < max_lines:
        line_no += 1
        line_bytes = bytes(raw_buf[:-1]) if raw_buf.endswith(b"\r") else bytes(raw_buf)
        decoded = decoder.decode(line_bytes, final=True)
        if "\ufffd" in decoded:
            decode_errors += 1
        acc.feed_line(
            decoded,
            source=source,
            byte_start=line_buf_start,
            byte_end=bytes_read,
            line_no=line_no,
            truncated_line=dropping_overlong,
            extract_bugs=extract_bugs,
        )

    return bytes_read, line_no, hasher.hexdigest(), truncated, trunc_reasons, decode_errors


def _rejected_result(
    *,
    input_mode: InputMode,
    reason: str,
    query_bytes: int,
    stack_bytes: int,
    inline_bytes: int,
    elapsed_ms: float,
) -> ProcessedInput:
    safe_reason = sanitize_error_message(reason)
    return ProcessedInput(
        input_mode=input_mode,
        status=InputStatus.REJECTED,
        normalized_query="",
        query_compacted=False,
        is_bug_diagnostic=False,
        user_assertions=UserAssertions(),
        extracted_errors=(),
        exception_causes=(),
        http_evidence=(),
        frames=(),
        dropped_third_party_frames=0,
        runtime_ids=(),
        failing_tests=(),
        literals=(),
        extracted_paths=(),
        extracted_symbols=(),
        repeated_templates=(),
        duplicate_lines_collapsed=0,
        source_provenance={},
        input_bytes=query_bytes + stack_bytes + inline_bytes,
        input_lines=0,
        query_utf8_bytes=query_bytes,
        stack_utf8_bytes=stack_bytes,
        inline_log_utf8_bytes=inline_bytes,
        log_file_bytes=0,
        distilled_bytes=0,
        truncated=False,
        truncation_reasons=(),
        overlong_lines=0,
        decode_errors=0,
        redacted=False,
        redactions_applied=0,
        redaction_categories=(),
        warnings=(safe_reason,),
        cache_hit=False,
        elapsed_ms=elapsed_ms,
        compiled_diagnostics=CompiledDiagnostics(),
    )


class InputProcessor:
    """Thread-safe Phase 4B input validation, redaction, and streaming diagnostic compiler."""

    def __init__(
        self,
        *,
        limits: InputLimits | None = None,
        session_ttl_s: float = SESSION_DEFAULT_TTL_S,
        max_cached_sessions: int = 32,
    ) -> None:
        self.limits = limits if limits is not None else InputLimits()
        self.limits.validate()
        self._cache = _WorkspaceEvidenceCache(
            max_entries=max_cached_sessions,
            default_ttl_s=session_ttl_s,
        )
        self._sessions = SessionEvidenceStore(
            max_sessions=max_cached_sessions,
            default_ttl_s=session_ttl_s,
        )

    def process(
        self,
        inp: DiagnosticInput,
        *,
        workspace_root: Path,
        workspace_id: str | None = None,
        deadline_monotonic: float | None = None,
    ) -> ProcessedInput:
        """Validate, redact, and distill input into one CompiledDiagnostics pass."""
        t0 = time.perf_counter()
        mode = _detect_input_mode(inp)
        q_bytes = _utf8_len(inp.query) if isinstance(inp.query, str) else 0
        s_bytes = _utf8_len(inp.stack) if isinstance(inp.stack, str) else 0
        l_bytes = _utf8_len(inp.log) if isinstance(inp.log, str) else 0

        try:
            inp.validate_shape()
        except InputValidationError as exc:
            return _rejected_result(
                input_mode=mode,
                reason=str(exc),
                query_bytes=q_bytes,
                stack_bytes=s_bytes,
                inline_bytes=l_bytes,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # Enforce actual UTF-8 byte lengths (not only Python char counts).
        # Multi-line pasted logs (>16 KiB, <=256 KiB) are auto-compacted via compact_query_text
        # before applying the 16 KiB limit; non-multiline oversized blobs reject immediately.
        allow_multiline_compact = (
            inp.query.count("\n") >= 8 and q_bytes <= MAX_RAW_MULTILINE_QUERY_BYTES
        )
        if q_bytes > self.limits.max_query_bytes and not allow_multiline_compact:
            return _rejected_result(
                input_mode=mode,
                reason=(
                    f"query exceeds {self.limits.max_query_bytes} UTF-8 bytes "
                    f"(got {q_bytes}); shorten query or supply a local log_path"
                ),
                query_bytes=q_bytes,
                stack_bytes=s_bytes,
                inline_bytes=l_bytes,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        if s_bytes > self.limits.max_stack_bytes:
            return _rejected_result(
                input_mode=mode,
                reason=(
                    f"stack exceeds {self.limits.max_stack_bytes} UTF-8 bytes "
                    f"(got {s_bytes}); supply a local log_path instead"
                ),
                query_bytes=q_bytes,
                stack_bytes=s_bytes,
                inline_bytes=l_bytes,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        if l_bytes > self.limits.max_inline_log_bytes:
            return _rejected_result(
                input_mode=mode,
                reason=(
                    f"inline log exceeds {self.limits.max_inline_log_bytes} UTF-8 bytes "
                    f"(got {l_bytes}); save it locally and pass log_path"
                ),
                query_bytes=q_bytes,
                stack_bytes=s_bytes,
                inline_bytes=l_bytes,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        if len(inp.paths) > self.limits.max_explicit_paths:
            return _rejected_result(
                input_mode=mode,
                reason=f"paths exceeds {self.limits.max_explicit_paths} entries",
                query_bytes=q_bytes,
                stack_bytes=s_bytes,
                inline_bytes=l_bytes,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        if len(inp.symbols) > self.limits.max_explicit_symbols:
            return _rejected_result(
                input_mode=mode,
                reason=f"symbols exceeds {self.limits.max_explicit_symbols} entries",
                query_bytes=q_bytes,
                stack_bytes=s_bytes,
                inline_bytes=l_bytes,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        if len(inp.routes) > self.limits.max_explicit_routes:
            return _rejected_result(
                input_mode=mode,
                reason=f"routes exceeds {self.limits.max_explicit_routes} entries",
                query_bytes=q_bytes,
                stack_bytes=s_bytes,
                inline_bytes=l_bytes,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        ws_id = (
            workspace_id
            or hashlib.sha256(str(workspace_root.resolve()).encode()).hexdigest()[:16]
        )
        if deadline_monotonic is None:
            deadline_monotonic = time.monotonic() + (inp.deadline_ms / 1000.0)

        # Open & verify local log file strictly via descriptor traversal (never auto-authorizes).
        fd: int | None = None
        verified_log_path: str | None = None
        log_file_stat_key = ""
        if inp.log_path is not None:
            try:
                fd, verified_log_path, fsize = open_authorized_log_fd(
                    inp.log_path,
                    workspace_root=workspace_root,
                    authorized_roots=inp.authorized_log_roots,
                )
                st = os.fstat(fd)
                log_file_stat_key = f"{verified_log_path}:{st.st_ino}:{fsize}:{st.st_mtime_ns}"
            except WorkspaceSecurityError as exc:
                return _rejected_result(
                    input_mode=mode,
                    reason=str(exc),
                    query_bytes=q_bytes,
                    stack_bytes=s_bytes,
                    inline_bytes=l_bytes,
                    elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                )

        # Check workspace-isolated session cache before streaming unchanged inputs.
        key_digest = ""
        if inp.session_id:
            h = hashlib.sha256()
            h.update(inp.query.encode("utf-8", errors="replace"))
            h.update(b"\x00")
            h.update(inp.stack.encode("utf-8", errors="replace"))
            h.update(b"\x00")
            h.update(inp.log.encode("utf-8", errors="replace"))
            h.update(b"\x00")
            h.update(log_file_stat_key.encode("utf-8"))
            h.update(b"\x00")
            h.update(repr((inp.paths, inp.symbols, inp.routes)).encode("utf-8"))
            key_digest = h.hexdigest()[:24]
            cached = self._cache.get(inp.session_id, ws_id, key_digest)
            if cached is not None:
                if fd is not None:
                    os.close(fd)
                return replace(
                    cached,
                    cache_hit=True,
                    elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                )

        try:
            # Redact user query & explicit references before retrieval or caching.
            red_query, q_red_cnt, q_red_cats = redact_production_text(inp.query)
            compacted = compact_query_text(red_query, max_chars=self.limits.max_query_bytes)
            norm_query = compacted.text
            if _utf8_len(norm_query) > self.limits.max_query_bytes:
                norm_query = norm_query.encode("utf-8")[: self.limits.max_query_bytes].decode(
                    "utf-8", errors="ignore"
                )

            red_paths = tuple(redact_production_text(p)[0] for p in inp.paths)
            red_syms = tuple(redact_production_text(s)[0] for s in inp.symbols)
            red_routes = tuple(redact_production_text(r)[0] for r in inp.routes)
            assertions = UserAssertions(
                explicit_paths=red_paths,
                explicit_symbols=red_syms,
                explicit_routes=red_routes,
            )

            bug_diag = _is_bug_diagnostic(inp, red_query)
            acc = _EnrichedAccumulator(self.limits)
            acc.redactor.extra_redaction_count += q_red_cnt
            acc.redactor.categories.update(q_red_cats)

            warnings: list[str] = []
            trunc_reasons: list[str] = []
            truncated = False
            total_bytes = q_bytes
            total_lines = len(red_query.splitlines()) if red_query else 0
            decode_errors = 0
            log_file_bytes = 0
            log_sha256: str | None = None
            sources_used: list[str] = []

            if red_query:
                sources_used.append("query")
                for line in red_query.splitlines():
                    acc.feed_line(
                        line,
                        source="query",
                        byte_start=None,
                        byte_end=None,
                        line_no=None,
                        extract_bugs=bug_diag,
                    )

            # Inline stack trace (in-memory only, never written to disk).
            inline_lines_used = 0
            if inp.stack:
                sources_used.append("stack")
                stack_raw = inp.stack.encode("utf-8", errors="replace")
                s_off = 0

                def _read_stack(n: int) -> bytes:
                    nonlocal s_off
                    chunk = stack_raw[s_off : s_off + n]
                    s_off += len(chunk)
                    return chunk

                sb, sl, _ssha, s_tr, s_reasons, s_dec = _stream_bytes_source(
                    _read_stack,
                    acc=acc,
                    source="stack",
                    max_bytes=self.limits.max_stack_bytes,
                    max_lines=self.limits.max_log_lines,
                    max_line_bytes=self.limits.max_line_bytes,
                    chunk_bytes=self.limits.chunk_bytes,
                    deadline_monotonic=deadline_monotonic,
                    extract_bugs=True,
                )
                inline_lines_used += sl
                total_bytes += sb
                total_lines += sl
                decode_errors += s_dec
                if s_tr:
                    truncated = True
                    trunc_reasons.extend(f"stack:{r}" for r in s_reasons)

            # Inline pasted terminal log (in-memory only, never written to disk).
            if inp.log:
                sources_used.append("inline_log")
                log_raw = inp.log.encode("utf-8", errors="replace")
                l_off = 0

                def _read_inline(n: int) -> bytes:
                    nonlocal l_off
                    chunk = log_raw[l_off : l_off + n]
                    l_off += len(chunk)
                    return chunk

                rem_lines = max(0, self.limits.max_log_lines - inline_lines_used)
                ib, il, isha, i_tr, i_reasons, i_dec = _stream_bytes_source(
                    _read_inline,
                    acc=acc,
                    source="inline_log",
                    max_bytes=self.limits.max_inline_log_bytes,
                    max_lines=rem_lines,
                    max_line_bytes=self.limits.max_line_bytes,
                    chunk_bytes=self.limits.chunk_bytes,
                    deadline_monotonic=deadline_monotonic,
                    extract_bugs=True,
                )
                inline_lines_used += il
                total_bytes += ib
                total_lines += il
                decode_errors += i_dec
                log_sha256 = isha
                if i_tr:
                    truncated = True
                    trunc_reasons.extend(f"inline_log:{r}" for r in i_reasons)

            # Authorized local log file (descriptor-based streaming, zero double-open).
            if fd is not None:
                sources_used.append("log_file")
                fd_local = fd
                fd = None
                try:
                    rem_file_lines = max(0, self.limits.max_log_lines - inline_lines_used)
                    fb, fl, fsha, f_tr, f_reasons, f_dec = _stream_bytes_source(
                        lambda n: os.read(fd_local, n),
                        acc=acc,
                        source="log_file",
                        max_bytes=self.limits.max_log_file_bytes,
                        max_lines=rem_file_lines,
                        max_line_bytes=self.limits.max_line_bytes,
                        chunk_bytes=self.limits.chunk_bytes,
                        deadline_monotonic=deadline_monotonic,
                        extract_bugs=True,
                    )
                finally:
                    os.close(fd_local)
                log_file_bytes = fb
                total_bytes += fb
                total_lines += fl
                decode_errors += f_dec
                log_sha256 = fsha
                acc.base.result.log_path_verified = verified_log_path
                if f_tr:
                    truncated = True
                    trunc_reasons.extend(f"log_file:{r}" for r in f_reasons)
        finally:
            if fd is not None:
                os.close(fd)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        diag = acc.base.finalize(elapsed_ms)
        for cmsg in acc.causes:
            if cmsg not in diag.exception_chain and len(diag.exception_chain) < 32:
                diag.exception_chain.append(cmsg)
        for e_ev in acc.errors.values():
            if e_ev.message not in diag.error_messages and len(diag.error_messages) < 32:
                diag.error_messages.append(e_ev.message)
        diag.bytes_processed = total_bytes
        diag.lines_processed = total_lines
        diag.truncated = truncated
        diag.truncation_reasons = list(trunc_reasons)
        diag.decode_errors = decode_errors
        diag.log_sha256 = log_sha256
        diag.redactions_applied = acc.redactor.redaction_count

        if truncated:
            warnings.append("diagnostic_input_truncated:" + ",".join(trunc_reasons))
        if diag.overlong_lines > 0:
            warnings.append(f"overlong_lines_clipped:{diag.overlong_lines}")
        if decode_errors > 0:
            warnings.append(f"utf8_decode_replacements:{decode_errors}")
        if compacted.was_compacted:
            warnings.append("query_compacted")

        frames_kept, dropped_tp = acc.select_frames()
        # Sort templates by descending repeat count for concise summary (never echoes full log).
        top_tpls = tuple(
            sorted(diag.templates, key=lambda t: (-t.count, t.first_line))[
                :DEFAULT_MAX_TEMPLATES_SUMMARY
            ]
        )
        dup_collapsed = sum(max(0, t.count - 1) for t in diag.templates)

        errors_tuple = acc.errors.values()
        # Ensure error_codes from Phase 2 also surface if no richer line captured them.
        seen_types = {e.error_type for e in errors_tuple if e.error_type}
        extra_errs = list(errors_tuple)
        for code in diag.error_codes:
            if code not in seen_types and len(extra_errs) < self.limits.max_errors_kept:
                extra_errs.append(
                    ErrorEvidence(
                        kind="error_code",
                        message=code,
                        error_type=code,
                        count=1,
                        first_line=None,
                        last_line=None,
                        first_byte_span=None,
                        last_byte_span=None,
                        source=sources_used[-1] if sources_used else "query",
                    )
                )

        # Preserve any HTTP routes extracted by Phase 2 that lacked status parsing
        http_out = list(acc._http_map.values())
        seen_mr = {(h.method, h.route) for h in http_out}
        for meth, route in diag.http_routes:
            if (meth, route) not in seen_mr and len(http_out) < 64:
                http_out.append(
                    HttpEvidence(
                        method=meth,
                        route=route,
                        status_code=None,
                        count=1,
                        first_line=None,
                        last_line=None,
                        source=sources_used[-1] if sources_used else "query",
                    )
                )

        provenance: dict[str, Any] = {
            "sources": sources_used,
            "verified_log_path": verified_log_path,
            "log_sha256": log_sha256,
            "deep_parsed_formats": [
                "python_trace",
                "js_v8_trace",
                "ts_diagnostic",
                "java_trace",
                "go_panic_trace",
            ],
            "lexical_fallback_formats": ["rust", "php", "ruby", "sql_unstructured", "generic_text"],
            "assertions_verified_in_repo": False,
            "extracted_evidence_verified_in_repo": False,
        }

        status = InputStatus.PARTIAL if truncated else InputStatus.OK
        tmp_processed = ProcessedInput(
            input_mode=mode,
            status=status,
            normalized_query=norm_query,
            query_compacted=compacted.was_compacted,
            is_bug_diagnostic=bug_diag,
            user_assertions=assertions,
            extracted_errors=tuple(extra_errs),
            exception_causes=tuple(acc.causes),
            http_evidence=tuple(http_out),
            frames=frames_kept,
            dropped_third_party_frames=dropped_tp,
            runtime_ids=tuple(acc.runtime_ids),
            failing_tests=tuple(diag.failing_tests),
            literals=tuple(diag.literals),
            extracted_paths=tuple(diag.anchor_paths),
            extracted_symbols=tuple(diag.symbols),
            repeated_templates=top_tpls,
            duplicate_lines_collapsed=dup_collapsed,
            source_provenance=provenance,
            input_bytes=total_bytes,
            input_lines=total_lines,
            query_utf8_bytes=q_bytes,
            stack_utf8_bytes=s_bytes,
            inline_log_utf8_bytes=l_bytes,
            log_file_bytes=log_file_bytes,
            distilled_bytes=0,
            truncated=truncated,
            truncation_reasons=tuple(trunc_reasons),
            overlong_lines=diag.overlong_lines,
            decode_errors=decode_errors,
            redacted=acc.redactor.redaction_count > 0,
            redactions_applied=acc.redactor.redaction_count,
            redaction_categories=tuple(sorted(acc.redactor.categories)),
            warnings=tuple(warnings),
            cache_hit=False,
            elapsed_ms=elapsed_ms,
            compiled_diagnostics=diag,
        )
        dist_bytes = len(
            json.dumps(
                tmp_processed.to_compact_summary(), ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        )
        final = replace(tmp_processed, distilled_bytes=dist_bytes)
        if inp.session_id and key_digest:
            self._cache.put(inp.session_id, ws_id, key_digest, final)
            self._sessions.put(inp.session_id, ws_id, diag)
        return final


__all__ = ["InputProcessor"]
