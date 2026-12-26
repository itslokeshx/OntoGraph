"""Typed, validated Phase 4B production input and internal diagnostic contracts."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from ontograph.errors import OntoGraphError
from ontograph.retrieval.diagnostics import (
    LOG_CHUNK_BYTES,
    LOG_MAX_BYTES,
    LOG_MAX_LINE_BYTES,
    LOG_MAX_LINES,
    CompiledDiagnostics,
    DiagnosticFrame,
    TemplateCounter,
)

# Hard UTF-8 byte ceilings matching Phase 2 specification (never exceeded by configuration).
QUERY_MAX_BYTES = 16 * 1024  # 16 KiB UTF-8
STACK_MAX_BYTES = 256 * 1024  # 256 KiB UTF-8
HARD_LOG_MAX_BYTES = LOG_MAX_BYTES  # 64 MiB
HARD_LOG_MAX_LINES = LOG_MAX_LINES  # 500,000
HARD_LOG_MAX_LINE_BYTES = LOG_MAX_LINE_BYTES  # 64 KiB
DEFAULT_INLINE_LOG_MAX_BYTES = 16 * 1024 * 1024  # 16 MiB default (fits 50K+ lines in RAM)
DEFAULT_MAX_FRAMES_KEPT = 128
DEFAULT_MAX_ERRORS_KEPT = 64
DEFAULT_MAX_RUNTIME_IDS = 32
DEFAULT_MAX_TEMPLATES_SUMMARY = 20


class InputValidationError(OntoGraphError):
    """Raised when caller input fails safe UTF-8 size, structure, or path validation."""


class InputMode(StrEnum):
    """Detected request input shape (keeps NL tasks distinct from diagnostic logs)."""

    NATURAL_LANGUAGE = "natural_language"
    INLINE_LOG = "inline_log"
    LOCAL_LOG = "local_log"
    EXPLICIT_EVIDENCE = "explicit_evidence"
    MIXED = "mixed"


class InputStatus(StrEnum):
    """Outcome of input validation, redaction, and deterministic diagnostic distillation."""

    OK = "OK"
    PARTIAL = "PARTIAL"
    REJECTED = "REJECTED"


@dataclass(frozen=True)
class InputLimits:
    """Configurable input bounds that strictly cannot exceed Phase 2 safe hard limits."""

    max_query_bytes: int = QUERY_MAX_BYTES
    max_stack_bytes: int = STACK_MAX_BYTES
    max_inline_log_bytes: int = DEFAULT_INLINE_LOG_MAX_BYTES
    max_log_file_bytes: int = HARD_LOG_MAX_BYTES
    max_log_lines: int = HARD_LOG_MAX_LINES
    max_line_bytes: int = HARD_LOG_MAX_LINE_BYTES
    chunk_bytes: int = LOG_CHUNK_BYTES
    max_explicit_paths: int = 1000
    max_explicit_symbols: int = 500
    max_explicit_routes: int = 200
    max_frames_kept: int = DEFAULT_MAX_FRAMES_KEPT
    max_errors_kept: int = DEFAULT_MAX_ERRORS_KEPT
    max_runtime_ids: int = DEFAULT_MAX_RUNTIME_IDS

    def validate(self) -> None:
        if not (1 <= self.max_query_bytes <= QUERY_MAX_BYTES):
            raise ValueError(f"max_query_bytes must be in [1, {QUERY_MAX_BYTES}]")
        if not (1 <= self.max_stack_bytes <= STACK_MAX_BYTES):
            raise ValueError(f"max_stack_bytes must be in [1, {STACK_MAX_BYTES}]")
        if not (1 <= self.max_inline_log_bytes <= HARD_LOG_MAX_BYTES):
            raise ValueError(f"max_inline_log_bytes must be in [1, {HARD_LOG_MAX_BYTES}]")
        if not (1 <= self.max_log_file_bytes <= HARD_LOG_MAX_BYTES):
            raise ValueError(f"max_log_file_bytes must be in [1, {HARD_LOG_MAX_BYTES}]")
        if not (1 <= self.max_log_lines <= HARD_LOG_MAX_LINES):
            raise ValueError(f"max_log_lines must be in [1, {HARD_LOG_MAX_LINES}]")
        if not (256 <= self.max_line_bytes <= HARD_LOG_MAX_LINE_BYTES):
            raise ValueError(f"max_line_bytes must be in [256, {HARD_LOG_MAX_LINE_BYTES}]")
        if not (4096 <= self.chunk_bytes <= 1024 * 1024):
            raise ValueError("chunk_bytes must be in [4096, 1048576]")
        if self.max_frames_kept < 1 or self.max_errors_kept < 1 or self.max_runtime_ids < 1:
            raise ValueError("evidence retention caps must be >= 1")


@dataclass(frozen=True)
class DiagnosticInput:
    """Validated internal input contract (not the final MCP tool JSON schema).

    Keeps query, inline logs, local log file path, stack trace, and explicit user assertions
    distinct. `authorized_log_roots` is trusted application-owner configuration only and must
    never be derived from a caller-supplied `log_path`.
    """

    query: str = ""
    log: str = ""
    log_path: str | None = None
    stack: str = ""
    paths: tuple[str, ...] = ()
    symbols: tuple[str, ...] = ()
    routes: tuple[str, ...] = ()
    session_id: str | None = None
    authorized_log_roots: tuple[str, ...] = ()
    include_tests: bool = False
    include_docs: bool = False
    deadline_ms: float = 1500.0
    limit: int = 10

    def validate_shape(self) -> None:
        if not isinstance(self.query, str):
            raise InputValidationError("query must be a string")
        if not isinstance(self.log, str):
            raise InputValidationError("log must be a string")
        if not isinstance(self.stack, str):
            raise InputValidationError("stack must be a string")
        if self.log_path is not None and not isinstance(self.log_path, str):
            raise InputValidationError("log_path must be a string or None")
        if not math.isfinite(self.deadline_ms) or self.deadline_ms <= 0:
            raise InputValidationError("deadline_ms must be positive and finite")
        if self.limit < 1 or self.limit > 200:
            raise InputValidationError("limit must be between 1 and 200")
        if self.session_id is not None and (
            not self.session_id or len(self.session_id) > 128 or "\x00" in self.session_id
        ):
            raise InputValidationError("session_id must be a non-empty string <= 128 chars")


@dataclass(frozen=True)
class ErrorEvidence:
    """Deduplicated primary/rare/cause/db/http error message extracted from diagnostics."""

    kind: str  # "primary_error" | "exception_cause" | "db_error" | "http_error" | "error_code"
    message: str
    error_type: str | None
    count: int
    first_line: int | None
    last_line: int | None
    first_byte_span: tuple[int, int] | None
    last_byte_span: tuple[int, int] | None
    source: str  # "query" | "stack" | "inline_log" | "log_file"
    verified_in_repo: bool = False


@dataclass(frozen=True)
class HttpEvidence:
    """HTTP method, route, and optional status code extracted from diagnostic lines."""

    method: str
    route: str
    status_code: int | None
    count: int
    first_line: int | None
    last_line: int | None
    source: str


@dataclass(frozen=True)
class FrameEvidence:
    """Extracted stack frame preserving provenance and third-party retention rationale."""

    frame: DiagnosticFrame
    source: str
    third_party_kept_reason: str | None = None
    verified_in_repo: bool = False


@dataclass(frozen=True)
class RuntimeIdEvidence:
    """Relevant runtime correlation/request identifier extracted from redacted diagnostics."""

    kind: str
    value: str
    line: int | None
    source: str


@dataclass(frozen=True)
class UserAssertions:
    """Caller-supplied explicit hints kept strictly distinct from extracted evidence."""

    explicit_paths: tuple[str, ...] = ()
    explicit_symbols: tuple[str, ...] = ()
    explicit_routes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProcessedInput:
    """Bounded internal diagnostic representation (never echoes full raw logs or secrets).

    Maintains explicit separation across:
      1. `user_assertions` (caller-provided paths/symbols/routes)
      2. extracted diagnostic evidence (`extracted_errors`, `frames`, `http_evidence`, etc.)
      3. verified repository facts (resolved only later during snapshot retrieval; all input
         records carry `verified_in_repo=False`).
    """

    input_mode: InputMode
    status: InputStatus
    normalized_query: str
    query_compacted: bool
    is_bug_diagnostic: bool
    user_assertions: UserAssertions
    extracted_errors: tuple[ErrorEvidence, ...]
    exception_causes: tuple[str, ...]
    http_evidence: tuple[HttpEvidence, ...]
    frames: tuple[FrameEvidence, ...]
    dropped_third_party_frames: int
    runtime_ids: tuple[RuntimeIdEvidence, ...]
    failing_tests: tuple[str, ...]
    literals: tuple[str, ...]
    extracted_paths: tuple[str, ...]
    extracted_symbols: tuple[str, ...]
    repeated_templates: tuple[TemplateCounter, ...]
    duplicate_lines_collapsed: int
    source_provenance: dict[str, Any]
    input_bytes: int
    input_lines: int
    query_utf8_bytes: int
    stack_utf8_bytes: int
    inline_log_utf8_bytes: int
    log_file_bytes: int
    distilled_bytes: int
    truncated: bool
    truncation_reasons: tuple[str, ...]
    overlong_lines: int
    decode_errors: int
    redacted: bool
    redactions_applied: int
    redaction_categories: tuple[str, ...]
    warnings: tuple[str, ...]
    cache_hit: bool
    elapsed_ms: float
    compiled_diagnostics: CompiledDiagnostics = field(repr=False)

    def to_compact_summary(self) -> dict[str, Any]:
        """Return a bounded, redacted metadata summary without raw log text or secrets."""
        return {
            "input_mode": self.input_mode.value,
            "status": self.status.value,
            "is_bug_diagnostic": self.is_bug_diagnostic,
            "query_compacted": self.query_compacted,
            "input_bytes": self.input_bytes,
            "input_lines": self.input_lines,
            "query_utf8_bytes": self.query_utf8_bytes,
            "stack_utf8_bytes": self.stack_utf8_bytes,
            "inline_log_utf8_bytes": self.inline_log_utf8_bytes,
            "log_file_bytes": self.log_file_bytes,
            "distilled_bytes": self.distilled_bytes,
            "duplicate_lines_collapsed": self.duplicate_lines_collapsed,
            "truncated": self.truncated,
            "truncation_reasons": list(self.truncation_reasons),
            "overlong_lines": self.overlong_lines,
            "decode_errors": self.decode_errors,
            "redacted": self.redacted,
            "redactions_applied": self.redactions_applied,
            "redaction_categories": list(self.redaction_categories),
            "user_assertions": {
                "paths": len(self.user_assertions.explicit_paths),
                "symbols": len(self.user_assertions.explicit_symbols),
                "routes": len(self.user_assertions.explicit_routes),
            },
            "extracted": {
                "errors": [
                    {
                        "kind": e.kind,
                        "type": e.error_type,
                        "message": e.message,
                        "count": e.count,
                        "line": e.first_line,
                        "source": e.source,
                    }
                    for e in self.extracted_errors[:12]
                ],
                "causes": list(self.exception_causes[:8]),
                "http": [
                    {
                        "method": h.method,
                        "route": h.route,
                        "status": h.status_code,
                        "count": h.count,
                    }
                    for h in self.http_evidence[:8]
                ],
                "frames": [
                    {
                        "path": f.frame.raw_path,
                        "line": f.frame.line,
                        "symbol": f.frame.symbol,
                        "lang": f.frame.lang_hint,
                        "origin": f.frame.origin,
                        "third_party": f.frame.third_party_hint,
                        "kept_reason": f.third_party_kept_reason,
                        "log_line": f.frame.log_line,
                        "verified_in_repo": f.verified_in_repo,
                    }
                    for f in self.frames[:16]
                ],
                "dropped_third_party_frames": self.dropped_third_party_frames,
                "runtime_ids": [
                    {"kind": r.kind, "value": r.value, "line": r.line}
                    for r in self.runtime_ids[:8]
                ],
                "failing_tests": list(self.failing_tests[:8]),
                "literals": list(self.literals[:12]),
                "rare_templates": list(self.compiled_diagnostics.rare_templates[:8]),
                "anchor_paths_count": len(self.extracted_paths),
                "symbols_count": len(self.extracted_symbols),
            },
            "provenance": self.source_provenance,
            "warnings": list(self.warnings),
            "cache_hit": self.cache_hit,
            "elapsed_ms": round(self.elapsed_ms, 3),
        }


__all__ = [
    "DEFAULT_INLINE_LOG_MAX_BYTES",
    "DEFAULT_MAX_ERRORS_KEPT",
    "DEFAULT_MAX_FRAMES_KEPT",
    "DEFAULT_MAX_RUNTIME_IDS",
    "DEFAULT_MAX_TEMPLATES_SUMMARY",
    "HARD_LOG_MAX_BYTES",
    "HARD_LOG_MAX_LINE_BYTES",
    "HARD_LOG_MAX_LINES",
    "QUERY_MAX_BYTES",
    "STACK_MAX_BYTES",
    "DiagnosticInput",
    "ErrorEvidence",
    "FrameEvidence",
    "HttpEvidence",
    "InputLimits",
    "InputMode",
    "InputStatus",
    "InputValidationError",
    "ProcessedInput",
    "RuntimeIdEvidence",
    "UserAssertions",
]
