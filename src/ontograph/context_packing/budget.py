"""Deterministic offline budget accounting and compact JSON serialization (Phase 4D)."""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from ontograph.errors import OntoGraphError

MIN_BUDGET_TOKENS = 128
HARD_MAX_TOKENS = 16_384
MIN_BUDGET_BYTES = 384
HARD_MAX_BYTES = 65_536
BYTES_PER_TOKEN_CONSERVATIVE = 3  # 1 token ≈ 3 UTF-8 bytes for code/JSON (explicit estimate)


class ResponseProfile(StrEnum):
    """Standard Phase 4D token budget profiles."""

    MINIMAL = "minimal"  # 800 reference tokens
    BALANCED = "balanced"  # 1,600 reference tokens (default)
    DEEP = "deep"  # 3,200 reference tokens


PROFILE_TOKENS: dict[ResponseProfile, int] = {
    ResponseProfile.MINIMAL: 800,
    ResponseProfile.BALANCED: 1_600,
    ResponseProfile.DEEP: 3_200,
}


class BudgetExceededError(OntoGraphError):
    """Raised when a budget configuration is invalid or minimum envelope cannot fit."""


def estimate_tokens_conservative(raw_utf8: bytes) -> int:
    """Explicit conservative byte-based estimator (NOT an exact LLM tokenizer count).

    Uses ceil(utf8_bytes / 3) because dense JSON/code syntax often packs ~2.8-3.5 bytes/token.
    """
    if not raw_utf8:
        return 0
    return math.ceil(len(raw_utf8) / BYTES_PER_TOKEN_CONSERVATIVE)


@dataclass(frozen=True)
class TokenEstimator:
    """Reference token accounting contract (default offline conservative byte estimator)."""

    name: str = "est_utf8_div3"
    exact: bool = False
    fn: Callable[[bytes], int] = estimate_tokens_conservative

    def count(self, raw_utf8: bytes) -> int:
        return int(self.fn(raw_utf8))


DEFAULT_ESTIMATOR = TokenEstimator()


@dataclass(frozen=True)
class BudgetPolicy:
    """Validated token & independent UTF-8 byte ceiling policy."""

    profile: str  # "minimal" | "balanced" | "deep" | "custom"
    max_tokens: int
    max_bytes: int
    estimator: TokenEstimator = DEFAULT_ESTIMATOR

    def validate(self) -> None:
        if isinstance(self.max_tokens, bool) or not isinstance(self.max_tokens, int):
            raise BudgetExceededError("max_tokens must be an integer")
        if isinstance(self.max_bytes, bool) or not isinstance(self.max_bytes, int):
            raise BudgetExceededError("max_bytes must be an integer")
        if not (MIN_BUDGET_TOKENS <= self.max_tokens <= HARD_MAX_TOKENS):
            raise BudgetExceededError(
                f"max_tokens must be in [{MIN_BUDGET_TOKENS}, {HARD_MAX_TOKENS}], "
                f"got {self.max_tokens}"
            )
        if not (MIN_BUDGET_BYTES <= self.max_bytes <= HARD_MAX_BYTES):
            raise BudgetExceededError(
                f"max_bytes must be in [{MIN_BUDGET_BYTES}, {HARD_MAX_BYTES}], "
                f"got {self.max_bytes}"
            )


def resolve_budget_policy(
    budget: str | int | ResponseProfile | None = None,
    *,
    max_bytes: int | None = None,
    estimator: TokenEstimator = DEFAULT_ESTIMATOR,
) -> BudgetPolicy:
    """Resolve a profile name (`minimal|balanced|deep`) or integer token cap into BudgetPolicy."""
    if budget is None:
        prof = ResponseProfile.BALANCED
        tokens = PROFILE_TOKENS[prof]
        pname = prof.value
    elif isinstance(budget, ResponseProfile):
        tokens = PROFILE_TOKENS[budget]
        pname = budget.value
    elif isinstance(budget, bool):
        raise BudgetExceededError("budget must be a profile name or integer, not bool")
    elif isinstance(budget, int):
        tokens = budget
        pname = "custom"
    else:
        raw = str(budget).strip().lower()
        if raw in {p.value for p in ResponseProfile}:
            rp = ResponseProfile(raw)
            tokens = PROFILE_TOKENS[rp]
            pname = rp.value
        elif raw.isascii() and raw.isdigit():
            tokens = int(raw)
            pname = "custom"
        else:
            raise BudgetExceededError(
                f"Unsupported budget profile or value: {budget!r} "
                f"(use minimal|balanced|deep or integer in "
                f"[{MIN_BUDGET_TOKENS}, {HARD_MAX_TOKENS}])"
            )

    if max_bytes is None:
        eff_bytes = min(HARD_MAX_BYTES, tokens * BYTES_PER_TOKEN_CONSERVATIVE)
    else:
        eff_bytes = int(max_bytes)

    pol = BudgetPolicy(profile=pname, max_tokens=tokens, max_bytes=eff_bytes, estimator=estimator)
    pol.validate()
    return pol


def serialize_compact_json(payload: dict[str, Any]) -> bytes:
    """Serialize deterministically to compact UTF-8 JSON (preserving Unicode code points)."""
    return json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def finalize_with_accounting(
    payload: dict[str, Any],
    policy: BudgetPolicy,
) -> tuple[dict[str, Any], bytes, int, bool]:
    """Attach self-consistent `tok` accounting covering the complete serialized JSON response.

    Returns `(final_dict, serialized_bytes, est_tokens, fits)`.
    """
    est = policy.estimator
    doc = dict(payload)
    doc["tok"] = {
        "m": est.name,
        "x": est.exact,
        "t": 0,
        "tcap": policy.max_tokens,
        "b": 0,
        "bcap": policy.max_bytes,
    }
    raw = serialize_compact_json(doc)
    t_cnt = est.count(raw)
    b_cnt = len(raw)
    for _ in range(4):
        tok_obj = doc["tok"]
        if tok_obj["t"] == t_cnt and tok_obj["b"] == b_cnt:
            break
        tok_obj["t"] = t_cnt
        tok_obj["b"] = b_cnt
        raw = serialize_compact_json(doc)
        t_cnt = est.count(raw)
        b_cnt = len(raw)
    fits = t_cnt <= policy.max_tokens and b_cnt <= policy.max_bytes
    return doc, raw, t_cnt, fits


def fits_budget(payload: dict[str, Any], policy: BudgetPolicy) -> bool:
    """Return True iff full serialized JSON satisfies both token estimate and byte ceiling."""
    _doc, _raw, _t, ok = finalize_with_accounting(payload, policy)
    return ok


__all__ = [
    "BYTES_PER_TOKEN_CONSERVATIVE",
    "DEFAULT_ESTIMATOR",
    "HARD_MAX_BYTES",
    "HARD_MAX_TOKENS",
    "MIN_BUDGET_BYTES",
    "MIN_BUDGET_TOKENS",
    "PROFILE_TOKENS",
    "BudgetExceededError",
    "BudgetPolicy",
    "ResponseProfile",
    "TokenEstimator",
    "estimate_tokens_conservative",
    "finalize_with_accounting",
    "fits_budget",
    "resolve_budget_policy",
    "serialize_compact_json",
]
