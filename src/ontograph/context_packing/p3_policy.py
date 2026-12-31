"""Deterministic Phase P.3 retrieval/planning policy flags (all enabled by default).

Provides a lightweight ContextVar override solely for controlled offline ablations
(`V0`–`V7`) without mutating code or introducing external dependencies.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class PhaseP3Policy:
    """Feature switches for Phase P.3 components (all True in production)."""

    session_isolation: bool = True
    source_classification: bool = True
    symbol_correctness: bool = True
    causal_evidence: bool = True
    request_cost_planner: bool = True
    mcp_ergonomics: bool = True
    task_guidance: bool = True
    max_inline_markdown_bytes: int = 9_800


DEFAULT_P3_POLICY = PhaseP3Policy()
_ACTIVE_P3_POLICY: ContextVar[PhaseP3Policy] = ContextVar(
    "ontograph_active_p3_policy", default=DEFAULT_P3_POLICY
)


def active_p3_policy() -> PhaseP3Policy:
    """Return the currently active Phase P.3 policy."""
    return _ACTIVE_P3_POLICY.get()


@contextmanager
def override_p3_policy(policy: PhaseP3Policy) -> Iterator[PhaseP3Policy]:
    """Temporarily override Phase P.3 policy for controlled ablation experiments."""
    tok = _ACTIVE_P3_POLICY.set(policy)
    try:
        yield policy
    finally:
        _ACTIVE_P3_POLICY.reset(tok)


__all__ = [
    "DEFAULT_P3_POLICY",
    "PhaseP3Policy",
    "active_p3_policy",
    "override_p3_policy",
]
