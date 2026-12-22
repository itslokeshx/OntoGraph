"""Phase 4B intelligent input processing and deterministic diagnostic distillation.

Thin production adapter reusing Phase 2's `Redactor`, `_DiagnosticAccumulator`,
`CompiledDiagnostics`, `SessionEvidenceStore`, and `compact_query_text` without
introducing a competing log parser or mutating frozen Phase 1-3 retrieval semantics.
"""

from __future__ import annotations

from ontograph.inputs.contracts import (
    DEFAULT_INLINE_LOG_MAX_BYTES,
    QUERY_MAX_BYTES,
    STACK_MAX_BYTES,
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
)
from ontograph.inputs.processor import InputProcessor
from ontograph.inputs.security import (
    SUPPORTED_REDACTION_PATTERNS,
    ProductionRedactor,
    open_authorized_log_fd,
    redact_production_text,
    sanitize_error_message,
)

__all__ = [
    "DEFAULT_INLINE_LOG_MAX_BYTES",
    "QUERY_MAX_BYTES",
    "STACK_MAX_BYTES",
    "SUPPORTED_REDACTION_PATTERNS",
    "DiagnosticInput",
    "ErrorEvidence",
    "FrameEvidence",
    "HttpEvidence",
    "InputLimits",
    "InputMode",
    "InputProcessor",
    "InputStatus",
    "InputValidationError",
    "ProcessedInput",
    "ProductionRedactor",
    "RuntimeIdEvidence",
    "open_authorized_log_fd",
    "redact_production_text",
    "sanitize_error_message",
]
