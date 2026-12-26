"""Phase 4D model-independent, token-budgeted context packaging & progressive delivery.

Zero external LLM, embedding, network, PyTorch, or LightGBM dependencies.
Default offline accounting uses an explicitly labeled conservative UTF-8 byte estimator
(`est_utf8_div3`, `exact=False`) plus an independent serialized UTF-8 byte ceiling.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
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
        EvidenceState,
        verify_edit_ready_span,
    )
    from ontograph.context_packing.excerpts import (
        ExcerptSpan,
        clip_text_unicode_safe,
        compress_long_span,
        dedupe_evidence_spans,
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

_LAZY_MAP: dict[str, tuple[str, str]] = {
    "HARD_MAX_BYTES": ("ontograph.context_packing.budget", "HARD_MAX_BYTES"),
    "HARD_MAX_TOKENS": ("ontograph.context_packing.budget", "HARD_MAX_TOKENS"),
    "MIN_BUDGET_TOKENS": ("ontograph.context_packing.budget", "MIN_BUDGET_TOKENS"),
    "PROFILE_TOKENS": ("ontograph.context_packing.budget", "PROFILE_TOKENS"),
    "BudgetExceededError": ("ontograph.context_packing.budget", "BudgetExceededError"),
    "BudgetPolicy": ("ontograph.context_packing.budget", "BudgetPolicy"),
    "ResponseProfile": ("ontograph.context_packing.budget", "ResponseProfile"),
    "TokenEstimator": ("ontograph.context_packing.budget", "TokenEstimator"),
    "estimate_tokens_conservative": (
        "ontograph.context_packing.budget",
        "estimate_tokens_conservative",
    ),
    "fits_budget": ("ontograph.context_packing.budget", "fits_budget"),
    "resolve_budget_policy": ("ontograph.context_packing.budget", "resolve_budget_policy"),
    "serialize_compact_json": ("ontograph.context_packing.budget", "serialize_compact_json"),
    "CONTEXT_PACK_SCHEMA_VERSION": (
        "ontograph.context_packing.contracts",
        "CONTEXT_PACK_SCHEMA_VERSION",
    ),
    "EPISTEMIC_LEGEND": ("ontograph.context_packing.contracts", "EPISTEMIC_LEGEND"),
    "EvidenceState": ("ontograph.context_packing.contracts", "EvidenceState"),
    "verify_edit_ready_span": ("ontograph.context_packing.contracts", "verify_edit_ready_span"),
    "ExcerptSpan": ("ontograph.context_packing.excerpts", "ExcerptSpan"),
    "clip_text_unicode_safe": ("ontograph.context_packing.excerpts", "clip_text_unicode_safe"),
    "compress_long_span": ("ontograph.context_packing.excerpts", "compress_long_span"),
    "dedupe_evidence_spans": ("ontograph.context_packing.excerpts", "dedupe_evidence_spans"),
    "merge_and_dedupe_spans": ("ontograph.context_packing.excerpts", "merge_and_dedupe_spans"),
    "BudgetedExpansionStore": ("ontograph.context_packing.expansion", "BudgetedExpansionStore"),
    "pack_bug_localization": ("ontograph.context_packing.packers", "pack_bug_localization"),
    "pack_change_impact": ("ontograph.context_packing.packers", "pack_change_impact"),
    "pack_codebase_context": ("ontograph.context_packing.packers", "pack_codebase_context"),
    "pack_dependency_trace": ("ontograph.context_packing.packers", "pack_dependency_trace"),
    "pack_expansion_result": ("ontograph.context_packing.packers", "pack_expansion_result"),
    "pack_status_or_error": ("ontograph.context_packing.packers", "pack_status_or_error"),
    "pack_symbol_lookup": ("ontograph.context_packing.packers", "pack_symbol_lookup"),
    "pack_task_context": ("ontograph.context_packing.packers", "pack_task_context"),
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
    "CONTEXT_PACK_SCHEMA_VERSION",
    "EPISTEMIC_LEGEND",
    "EvidenceState",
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
    "compress_long_span",
    "dedupe_evidence_spans",
    "estimate_tokens_conservative",
    "fits_budget",
    "merge_and_dedupe_spans",
    "verify_edit_ready_span",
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
