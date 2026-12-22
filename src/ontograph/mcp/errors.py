"""Bounded, redacted, traceback-free error packing for OntoGraph MCP tools."""

from __future__ import annotations

from typing import Any

from ontograph.context_packing.budget import BudgetExceededError, BudgetPolicy
from ontograph.context_packing.packers import pack_status_or_error
from ontograph.errors import (
    OntoGraphError,
    SnapshotNotFoundError,
    WorkspaceSecurityError,
)
from ontograph.inputs.security import sanitize_error_message


def classify_error_status(exc: BaseException) -> tuple[str, str]:
    """Map internal exception types to safe bounded status codes & redacted messages."""
    if isinstance(exc, BudgetExceededError):
        return "BUDGET_EXCEEDED", sanitize_error_message(str(exc))
    if isinstance(exc, WorkspaceSecurityError):
        return "UNAUTHORIZED_PATH", sanitize_error_message(str(exc))
    if isinstance(exc, SnapshotNotFoundError):
        return "NOT_INDEXED", sanitize_error_message(str(exc))
    if isinstance(exc, TimeoutError):
        return "TIMEOUT", "Request exceeded configured execution timeout"
    if isinstance(exc, ValueError):
        return "INVALID_INPUT", sanitize_error_message(str(exc))
    if isinstance(exc, OntoGraphError):
        return "ERROR", sanitize_error_message(str(exc))
    return "INTERNAL_ERROR", "Internal error while processing request"


_RECOVERY_HINTS: dict[str, str] = {
    "BUDGET_EXCEEDED": "increase budget profile or pass a higher numeric budget",
    "UNAUTHORIZED_PATH": "use a workspace-relative path to a non-secret file",
    "NOT_INDEXED": "run `ontograph index <workspace>` first",
    "TIMEOUT": "narrow query scope or reduce limit/max_depth",
    "INVALID_INPUT": "check required tool arguments and retry",
    "ERROR": "check `ontograph doctor --mcp` and retry",
    "INTERNAL_ERROR": "retry once or inspect stderr logs",
}


def pack_error_response(
    exc: BaseException,
    policy: BudgetPolicy,
    *,
    workspace_id: str = "",
) -> tuple[dict[str, Any], bytes, int]:
    """Pack an error into a bounded `ontograph-pack-v1` envelope with zero tracebacks."""
    status, msg = classify_error_status(exc)
    return pack_status_or_error(
        {"workspace_id": workspace_id, "ready": False},
        policy,
        status=status,
        error_reason=msg,
        hint=_RECOVERY_HINTS.get(status),
    )


__all__ = ["classify_error_status", "pack_error_response"]
