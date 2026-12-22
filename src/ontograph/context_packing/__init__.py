"""Phase 4D model-independent, token-budgeted context packaging & progressive delivery.

Zero external LLM, embedding, network, PyTorch, or LightGBM dependencies.
Default offline accounting uses an explicitly labeled conservative UTF-8 byte estimator
(`est_utf8_div3`, `exact=False`) plus an independent serialized UTF-8 byte ceiling.
"""

from __future__ import annotations

from ontograph.context_packing.budget import (
    HARD_MAX_BYTES,
    HARD_MAX_TOKENS,
    MIN_BUDGET_TOKENS,
    PROFILE_TOKENS,
    BudgetExceededError,
    BudgetPolicy,
    ResponseProfile,
    TokenEstimator,
    estimate_tokens_conservative,
    fits_budget,
    resolve_budget_policy,
    serialize_compact_json,
)
from ontograph.context_packing.contracts import (
    CONTEXT_PACK_SCHEMA_VERSION,
    EPISTEMIC_LEGEND,
)
from ontograph.context_packing.excerpts import (
    ExcerptSpan,
    clip_text_unicode_safe,
    merge_and_dedupe_spans,
)
from ontograph.context_packing.expansion import BudgetedExpansionStore
from ontograph.context_packing.packers import (
    pack_bug_localization,
    pack_change_impact,
    pack_codebase_context,
    pack_dependency_trace,
    pack_expansion_result,
    pack_status_or_error,
    pack_symbol_lookup,
    pack_task_context,
)

__all__ = [
    "CONTEXT_PACK_SCHEMA_VERSION",
    "EPISTEMIC_LEGEND",
    "HARD_MAX_BYTES",
    "HARD_MAX_TOKENS",
    "MIN_BUDGET_TOKENS",
    "PROFILE_TOKENS",
    "BudgetExceededError",
    "BudgetPolicy",
    "BudgetedExpansionStore",
    "ExcerptSpan",
    "ResponseProfile",
    "TokenEstimator",
    "clip_text_unicode_safe",
    "estimate_tokens_conservative",
    "fits_budget",
    "merge_and_dedupe_spans",
    "pack_bug_localization",
    "pack_change_impact",
    "pack_codebase_context",
    "pack_dependency_trace",
    "pack_expansion_result",
    "pack_status_or_error",
    "pack_symbol_lookup",
    "pack_task_context",
    "resolve_budget_policy",
    "serialize_compact_json",
]
