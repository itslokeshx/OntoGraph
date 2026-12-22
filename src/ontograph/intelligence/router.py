"""Deterministic task-aware intent router consuming Phase 4B `ProcessedInput`."""

from __future__ import annotations

import re

from ontograph.inputs.contracts import ProcessedInput
from ontograph.intelligence.contracts import RoutingDecision, TaskIntent

# Ordered, bounded keyword patterns (heuristic signals — NOT calibrated probabilities).
_INTENT_PATTERNS: tuple[tuple[TaskIntent, tuple[tuple[str, re.Pattern[str]], ...]], ...] = (
    (
        TaskIntent.BUG_LOCALIZATION,
        (
            (
                "bug_fix",
                re.compile(
                    r"(?i)\b(fix|debug|investigate|diagnos\w*|troubleshoot)\b.{0,24}"
                    r"\b(bug|error|issue|crash|failure|exception|500|404|regression|broken)\b"
                ),
            ),
            (
                "bug_kw",
                re.compile(
                    r"(?i)\b(failing|broken|crashes?|traceback|exception|stack\s*trace|"
                    r"null\s*pointer|typeerror|referenceerror|keyerror|valueerror|"
                    r"http\s*[45]\d{2}|regression|not\s+working|segfault|panic)\b"
                ),
            ),
        ),
    ),
    (
        TaskIntent.CHANGE_IMPACT,
        (
            (
                "impact_kw",
                re.compile(
                    r"(?i)\b(blast\s+radius|change\s+impact|what\s+(?:will\s+)?break\w*|"
                    r"affected\s+by|impact\s+of|safe\s+to\s+(?:change|modify|delete|remove)|"
                    r"if\s+i\s+(?:change|modify|rename|remove))\b"
                ),
            ),
        ),
    ),
    (
        TaskIntent.DEPENDENCY_ANALYSIS,
        (
            (
                "dep_kw",
                re.compile(
                    r"(?i)\b(dependenc\w*|depends?\s+on|who\s+calls|callers?|callees?|"
                    r"imports?\s+graph|trace\s+dep\w*|upstream|downstream|"
                    r"circular\s+depend\w*|dependency\s+cycle|reference\s+chain)\b"
                ),
            ),
        ),
    ),
    (
        TaskIntent.ARCHITECTURE_UNDERSTANDING,
        (
            (
                "arch_kw",
                re.compile(
                    r"(?i)\b(architecture|overview|codebase\s+structure|"
                    r"repo(?:sitory)?\s+(?:structure|layout|overview)|"
                    r"how\s+does\s+(?:this|the)\s+(?:repo|codebase|app|system|service)\s+work|"
                    r"entry\s*points?|onboard\w*|module\s+boundaries|high[- ]level\s+design|"
                    r"explain\s+(?:the\s+)?(?:repo|codebase|architecture))\b"
                ),
            ),
        ),
    ),
    (
        TaskIntent.TESTING,
        (
            (
                "test_kw",
                re.compile(
                    r"(?i)\b(add|write|create|improve|update)\s+"
                    r"(?:unit\s+|integration\s+|regression\s+)?tests?\b|"
                    r"\btest\s+(?:suite|coverage|plan|cases?)\b|\bpytest\b|\bjest\b|\bvitest\b"
                ),
            ),
        ),
    ),
    (
        TaskIntent.REFACTORING,
        (
            (
                "refactor_kw",
                re.compile(
                    r"(?i)\b(refactor\w*|rename\s+|"
                    r"extract\s+(?:method|function|class|module|helper)|"
                    r"decompose|split\s+(?:up\s+)?module|decouple|clean\s+up|"
                    r"simplify|restructure)\b"
                ),
            ),
        ),
    ),
    (
        TaskIntent.CODE_NAVIGATION,
        (
            (
                "nav_kw",
                re.compile(
                    r"(?i)\b(where\s+is|where\s+are|"
                    r"find\s+(?:the\s+)?(?:symbol|function|class|method|file|definition)|"
                    r"definition\s+of|which\s+file\s+(?:defines|contains|implements)|"
                    r"locate\s+(?:symbol|function|class|definition)|go\s+to\s+definition|"
                    r"show\s+(?:me\s+)?(?:where|the\s+definition))\b"
                ),
            ),
        ),
    ),
    (
        TaskIntent.FEATURE_IMPLEMENTATION,
        (
            (
                "feat_kw",
                re.compile(
                    r"(?i)\b(add|implement|create|build|introduce|support|"
                    r"integrate|wire\s+up|enable|expose)\s+[A-Za-z0-9_/-]+"
                ),
            ),
        ),
    ),
)

_TARGET_BY_INTENT: dict[TaskIntent, str] = {
    TaskIntent.BUG_LOCALIZATION: "bug_ranker",
    TaskIntent.ARCHITECTURE_UNDERSTANDING: "architecture",
    TaskIntent.CODE_NAVIGATION: "symbol_or_trace",
    TaskIntent.DEPENDENCY_ANALYSIS: "symbol_or_trace",
    TaskIntent.CHANGE_IMPACT: "symbol_or_trace",
    TaskIntent.FEATURE_IMPLEMENTATION: "task_context",
    TaskIntent.REFACTORING: "task_context",
    TaskIntent.TESTING: "task_context",
    TaskIntent.UNKNOWN: "task_context",
}


def route_task(
    processed: ProcessedInput,
    *,
    intent_override: TaskIntent | str | None = None,
) -> RoutingDecision:
    """Deterministically route a `ProcessedInput` without LLM calls or learned models.

    Conservative fallback:
      - Explicit override wins (never fabricates signals).
      - Inline/file logs, stack traces, or extracted bug errors trigger `bug_localization`.
      - Multiple competing non-bug intents yield `unknown` with `is_ambiguous=True` and
        explicit `mixed_intents` (routing safely to general `task_context`, never forcing
        bug-trained rankers onto non-bug work).
      - Zero matching signals yield `unknown` (`task_context` lexical+graph fallback).
    """
    if intent_override is not None:
        intent = (
            intent_override
            if isinstance(intent_override, TaskIntent)
            else TaskIntent(str(intent_override).strip().lower())
        )
        return RoutingDecision(
            intent=intent,
            explicit_override=True,
            is_ambiguous=False,
            mixed_intents=(),
            route_target=_TARGET_BY_INTENT[intent],
            rationale=f"explicit_override:{intent.value}",
            heuristic_signals=(f"override={intent.value}",),
        )

    query = processed.normalized_query.strip()
    has_diag_artifacts = bool(
        processed.source_provenance.get("verified_log_path")
        or processed.inline_log_utf8_bytes > 0
        or processed.stack_utf8_bytes > 0
        or processed.extracted_errors
        or processed.frames
        or processed.failing_tests
    )

    if has_diag_artifacts:
        sigs: list[str] = []
        if processed.frames:
            sigs.append(f"frames={len(processed.frames)}")
        if processed.extracted_errors:
            sigs.append(f"errors={len(processed.extracted_errors)}")
        if processed.failing_tests:
            sigs.append(f"failing_tests={len(processed.failing_tests)}")
        if processed.inline_log_utf8_bytes > 0:
            sigs.append("inline_log_present")
        if processed.source_provenance.get("verified_log_path"):
            sigs.append("log_file_present")
        if processed.stack_utf8_bytes > 0:
            sigs.append("stack_present")
        return RoutingDecision(
            intent=TaskIntent.BUG_LOCALIZATION,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=(),
            route_target="bug_ranker",
            rationale="diagnostic_evidence_present",
            heuristic_signals=tuple(sigs),
        )

    if not query:
        return RoutingDecision(
            intent=TaskIntent.UNKNOWN,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=(),
            route_target="task_context",
            rationale="empty_query_conservative_fallback",
            heuristic_signals=(),
        )

    matched: list[tuple[TaskIntent, list[str]]] = []
    for intent, patterns in _INTENT_PATTERNS:
        hits = [label for label, pat in patterns if pat.search(query)]
        if hits:
            matched.append((intent, hits))

    if not matched:
        return RoutingDecision(
            intent=TaskIntent.UNKNOWN,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=(),
            route_target="task_context",
            rationale="no_intent_signals_conservative_fallback",
            heuristic_signals=(),
        )

    if len(matched) == 1:
        only_intent, only_hits = matched[0]
        return RoutingDecision(
            intent=only_intent,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=(),
            route_target=_TARGET_BY_INTENT[only_intent],
            rationale=f"matched_single_intent:{only_intent.value}",
            heuristic_signals=tuple(only_hits),
        )

    # Disambiguate narrow safe overlaps vs genuinely mixed intents.
    intents_set = {m[0] for m in matched}
    all_signals = tuple(sig for _it, hs in matched for sig in hs)
    mixed_names = tuple(it.value for it, _hs in matched)

    # Strong specific bug signal (with explicit error keywords) stays conservative unless mixed
    # with non-bug implementation requests like "add feature and fix bug".
    if intents_set == {TaskIntent.CHANGE_IMPACT, TaskIntent.DEPENDENCY_ANALYSIS}:
        return RoutingDecision(
            intent=TaskIntent.CHANGE_IMPACT,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=mixed_names,
            route_target="symbol_or_trace",
            rationale="change_impact_subsumes_dependency_keywords",
            heuristic_signals=all_signals,
        )
    if intents_set == {TaskIntent.FEATURE_IMPLEMENTATION, TaskIntent.TESTING}:
        # e.g. "add unit tests for auth" matches both "add <word>" and "add unit tests".
        return RoutingDecision(
            intent=TaskIntent.TESTING,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=mixed_names,
            route_target="task_context",
            rationale="testing_pattern_more_specific_than_generic_add",
            heuristic_signals=all_signals,
        )
    if intents_set == {TaskIntent.FEATURE_IMPLEMENTATION, TaskIntent.REFACTORING}:
        return RoutingDecision(
            intent=TaskIntent.REFACTORING,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=mixed_names,
            route_target="task_context",
            rationale="refactoring_pattern_more_specific_than_generic_add",
            heuristic_signals=all_signals,
        )
    if intents_set == {TaskIntent.FEATURE_IMPLEMENTATION, TaskIntent.CODE_NAVIGATION}:
        return RoutingDecision(
            intent=TaskIntent.CODE_NAVIGATION,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=mixed_names,
            route_target="symbol_or_trace",
            rationale="navigation_pattern_more_specific",
            heuristic_signals=all_signals,
        )

    # Genuine multi-intent / mixed request: conservative fallback to `unknown` (`task_context`),
    # never forcing bug-trained rankers onto ambiguous mixed prompts without diagnostic artifacts.
    return RoutingDecision(
        intent=TaskIntent.UNKNOWN,
        explicit_override=False,
        is_ambiguous=True,
        mixed_intents=mixed_names,
        route_target="task_context",
        rationale="mixed_or_ambiguous_intents_conservative_fallback",
        heuristic_signals=all_signals,
    )


__all__ = ["route_task"]
