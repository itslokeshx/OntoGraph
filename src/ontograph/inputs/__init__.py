"""Phase 4B intelligent input processing and deterministic diagnostic distillation.

Thin production adapter reusing Phase 2's `Redactor`, `_DiagnosticAccumulator`,
`CompiledDiagnostics`, `SessionEvidenceStore`, and `compact_query_text` without
introducing a competing log parser or mutating frozen Phase 1-3 retrieval semantics.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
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

_LAZY_MAP: dict[str, tuple[str, str]] = {
    "DEFAULT_INLINE_LOG_MAX_BYTES": ("ontograph.inputs.contracts", "DEFAULT_INLINE_LOG_MAX_BYTES"),
    "QUERY_MAX_BYTES": ("ontograph.inputs.contracts", "QUERY_MAX_BYTES"),
    "STACK_MAX_BYTES": ("ontograph.inputs.contracts", "STACK_MAX_BYTES"),
    "DiagnosticInput": ("ontograph.inputs.contracts", "DiagnosticInput"),
    "ErrorEvidence": ("ontograph.inputs.contracts", "ErrorEvidence"),
    "FrameEvidence": ("ontograph.inputs.contracts", "FrameEvidence"),
    "HttpEvidence": ("ontograph.inputs.contracts", "HttpEvidence"),
    "InputLimits": ("ontograph.inputs.contracts", "InputLimits"),
    "InputMode": ("ontograph.inputs.contracts", "InputMode"),
    "InputStatus": ("ontograph.inputs.contracts", "InputStatus"),
    "InputValidationError": ("ontograph.inputs.contracts", "InputValidationError"),
    "ProcessedInput": ("ontograph.inputs.contracts", "ProcessedInput"),
    "RuntimeIdEvidence": ("ontograph.inputs.contracts", "RuntimeIdEvidence"),
    "InputProcessor": ("ontograph.inputs.processor", "InputProcessor"),
    "SUPPORTED_REDACTION_PATTERNS": ("ontograph.inputs.security", "SUPPORTED_REDACTION_PATTERNS"),
    "ProductionRedactor": ("ontograph.inputs.security", "ProductionRedactor"),
    "open_authorized_log_fd": ("ontograph.inputs.security", "open_authorized_log_fd"),
    "redact_production_text": ("ontograph.inputs.security", "redact_production_text"),
    "sanitize_error_message": ("ontograph.inputs.security", "sanitize_error_message"),
}


def __getattr__(name: str) -> Any:
    spec = _LAZY_MAP.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    mod = importlib.import_module(spec[0])
    val = getattr(mod, spec[1])
    globals()[name] = val
    return val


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
