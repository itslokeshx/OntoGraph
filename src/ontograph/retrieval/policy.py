"""Observable query-regime routing, deadline sharing, protection rules, and auto-broaden policy."""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from ontograph.retrieval.contracts import (
    STAGE_BUDGET_MS,
    QueryRegime,
    RetrievalProfile,
)
from ontograph.retrieval.diagnostics import CompiledDiagnostics


@dataclass(frozen=True)
class RegimeBudget:
    """Observable retrieval budget for a query regime (never hides full corpus eligibility)."""

    regime: QueryRegime
    flat_k: int
    graph_k: int
    semantic_allowed: bool
    route_reason: str
    auto_broaden_eligible: bool


REGIME_CAPS: dict[QueryRegime, tuple[int, int, bool]] = {
    QueryRegime.VERIFIED_PATH_OR_TRACE: (48, 32, False),
    QueryRegime.STRONG_ERROR_OR_LEXICAL: (96, 48, False),
    QueryRegime.ORDINARY_NL: (160, 64, True),
    QueryRegime.VAGUE_OR_ZERO_OVERLAP: (256, 96, True),
    QueryRegime.BROADEN: (500, 96, False),
}

MAX_BROADEN_CAP = 1000
MAX_SEMANTIC_EXTRA = 128
MAX_GRAPH_TOTAL_CAP = 96


SERIALIZATION_RESERVE_MS = 25.0


class StageDeadline:
    """Monotonic request deadline sharing unused budget across stages with response headroom."""

    def __init__(
        self,
        total_budget_ms: float,
        *,
        start_monotonic: float | None = None,
        deadline_monotonic: float | None = None,
        reserve_ms: float = SERIALIZATION_RESERVE_MS,
    ) -> None:
        self._start = time.monotonic() if start_monotonic is None else start_monotonic
        if deadline_monotonic is not None:
            self._deadline = float(deadline_monotonic)
            self._total_ms = max(1.0, (self._deadline - self._start) * 1000.0)
        else:
            self._total_ms = max(1.0, float(total_budget_ms))
            self._deadline = self._start + (self._total_ms / 1000.0)
        eff_reserve_ms = min(max(0.0, float(reserve_ms)), self._total_ms * 0.25)
        self._work_deadline = max(self._start, self._deadline - (eff_reserve_ms / 1000.0))

    @property
    def deadline_monotonic(self) -> float:
        return self._deadline

    @property
    def work_deadline_monotonic(self) -> float:
        return self._work_deadline

    def elapsed_ms(self) -> float:
        return (time.monotonic() - self._start) * 1000.0

    def remaining_ms(self) -> float:
        return max(0.0, (self._deadline - time.monotonic()) * 1000.0)

    def work_remaining_ms(self) -> float:
        return max(0.0, (self._work_deadline - time.monotonic()) * 1000.0)

    def expired(self) -> bool:
        return time.monotonic() >= self._deadline

    def work_expired(self) -> bool:
        return time.monotonic() >= self._work_deadline

    def stage_deadline(self, stage_name: str, *, min_ms: float = 5.0) -> float:
        """Return monotonic deadline for a stage, clamped to work deadline (reserving packing)."""
        base_alloc = STAGE_BUDGET_MS.get(stage_name, 100.0)
        scale = self._total_ms / sum(STAGE_BUDGET_MS.values())
        alloc_ms = max(min_ms, base_alloc * min(scale, 2.0))
        return min(self._work_deadline, time.monotonic() + alloc_ms / 1000.0)


@contextlib.contextmanager
def scoped_sqlite_interrupt(
    conn: Any,
    *,
    deadline_monotonic: float | None = None,
    cancel_event: threading.Event | None = None,
    step_interval: int = 2000,
) -> Iterator[None]:
    """Install a request-scoped SQLite progress handler on a private connection.

    Safe strictly because each pinned snapshot holds its own private read-only sqlite3.Connection.
    Always removes the handler on exit so no callback leaks past the query scope.
    """
    if conn is None or (deadline_monotonic is None and cancel_event is None):
        yield
        return
    set_ph = getattr(conn, "set_progress_handler", None)
    if not callable(set_ph):
        yield
        return

    def _check_interrupt() -> int:
        if cancel_event is not None and cancel_event.is_set():
            return 1
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            return 1
        return 0

    set_ph(_check_interrupt, max(200, int(step_interval)))
    try:
        yield
    finally:
        with contextlib.suppress(Exception):
            set_ph(None, 0)


def select_initial_regime(
    *,
    profile: RetrievalProfile,
    has_verified_path_or_frame: bool,
    has_exact_symbol_or_route: bool,
    has_literal_anchor: bool,
    diagnostics: CompiledDiagnostics,
    query_term_count: int,
    matched_term_fraction: float,
    top_bm25_gap: float,
    explicit_broaden: bool = False,
    max_broaden_files: int = 500,
) -> RegimeBudget:
    """Choose retrieval regime strictly from observable request and index signals.

    Gold labels, patch hashes, and corpus-oracle overlap quartiles are never accepted here.
    """
    if explicit_broaden:
        cap = max(500, min(MAX_BROADEN_CAP, int(max_broaden_files)))
        return RegimeBudget(
            regime=QueryRegime.BROADEN,
            flat_k=cap,
            graph_k=MAX_GRAPH_TOTAL_CAP,
            semantic_allowed=(profile == RetrievalProfile.EXPERIMENTAL),
            route_reason="explicit_broaden_request",
            auto_broaden_eligible=False,
        )

    if profile == RetrievalProfile.EXACT_ONLY:
        return RegimeBudget(
            regime=QueryRegime.VERIFIED_PATH_OR_TRACE,
            flat_k=0,
            graph_k=0,
            semantic_allowed=False,
            route_reason="profile_exact_only",
            auto_broaden_eligible=False,
        )

    if has_verified_path_or_frame:
        fk, gk, sem = REGIME_CAPS[QueryRegime.VERIFIED_PATH_OR_TRACE]
        if profile in (RetrievalProfile.LEXICAL, RetrievalProfile.PLAIN_BM25):
            gk = 0
        return RegimeBudget(
            regime=QueryRegime.VERIFIED_PATH_OR_TRACE,
            flat_k=fk,
            graph_k=gk,
            semantic_allowed=sem and profile == RetrievalProfile.EXPERIMENTAL,
            route_reason="verified_first_party_path_or_trace",
            auto_broaden_eligible=(
                profile
                in (
                    RetrievalProfile.DEFAULT,
                    RetrievalProfile.LEXICAL_RECOVERY,
                    RetrievalProfile.EXPERIMENTAL,
                )
            ),
        )

    has_strong_error = bool(
        diagnostics.error_codes
        or diagnostics.failing_tests
        or diagnostics.http_routes
        or has_exact_symbol_or_route
        or has_literal_anchor
    )
    strong_lexical = query_term_count >= 1 and matched_term_fraction >= 0.6 and top_bm25_gap >= 0.08
    if has_strong_error or strong_lexical:
        fk, gk, sem = REGIME_CAPS[QueryRegime.STRONG_ERROR_OR_LEXICAL]
        if profile in (RetrievalProfile.LEXICAL, RetrievalProfile.PLAIN_BM25):
            gk = 0
        reason = "structured_error_or_anchor" if has_strong_error else "strong_lexical_overlap"
        return RegimeBudget(
            regime=QueryRegime.STRONG_ERROR_OR_LEXICAL,
            flat_k=fk,
            graph_k=gk,
            semantic_allowed=sem and profile == RetrievalProfile.EXPERIMENTAL,
            route_reason=reason,
            auto_broaden_eligible=(
                profile
                in (
                    RetrievalProfile.DEFAULT,
                    RetrievalProfile.LEXICAL_RECOVERY,
                    RetrievalProfile.EXPERIMENTAL,
                )
            ),
        )

    if query_term_count >= 2 and matched_term_fraction >= 0.25:
        fk, gk, sem = REGIME_CAPS[QueryRegime.ORDINARY_NL]
        if profile in (RetrievalProfile.LEXICAL, RetrievalProfile.PLAIN_BM25):
            gk = 0
        return RegimeBudget(
            regime=QueryRegime.ORDINARY_NL,
            flat_k=fk,
            graph_k=gk,
            semantic_allowed=sem and profile == RetrievalProfile.EXPERIMENTAL,
            route_reason="ordinary_nl_overlap",
            auto_broaden_eligible=(
                profile
                in (
                    RetrievalProfile.DEFAULT,
                    RetrievalProfile.LEXICAL_RECOVERY,
                    RetrievalProfile.EXPERIMENTAL,
                )
            ),
        )

    fk, gk, sem = REGIME_CAPS[QueryRegime.VAGUE_OR_ZERO_OVERLAP]
    if profile in (RetrievalProfile.LEXICAL, RetrievalProfile.PLAIN_BM25):
        gk = 0
    return RegimeBudget(
        regime=QueryRegime.VAGUE_OR_ZERO_OVERLAP,
        flat_k=fk,
        graph_k=gk,
        semantic_allowed=sem and profile == RetrievalProfile.EXPERIMENTAL,
        route_reason="vague_or_low_term_overlap",
        auto_broaden_eligible=(
            profile
            in (
                RetrievalProfile.DEFAULT,
                RetrievalProfile.LEXICAL_RECOVERY,
                RetrievalProfile.EXPERIMENTAL,
            )
        ),
    )


def should_auto_broaden(
    *,
    budget: RegimeBudget,
    already_broadened: bool,
    remaining_ms: float,
    pool_size: int,
    matched_term_fraction: float,
    top_scores_tied: bool,
    channel_disagreement: bool,
    exact_anchor_count: int,
    fts_exhausted: bool = False,
) -> tuple[bool, str | None]:
    """Allow at most ONE automatic broadening pass when first pass is weak and time remains."""
    if already_broadened or not budget.auto_broaden_eligible:
        return False, None
    if fts_exhausted and pool_size > 0:
        return False, None
    if remaining_ms < 80.0:
        return False, None
    if exact_anchor_count > 0 and pool_size >= 5:
        return False, None
    if pool_size == 0:
        return True, "zero_candidate_pool"
    if pool_size < 10:
        return True, "small_candidate_pool"
    if matched_term_fraction < 0.25:
        return True, "low_term_coverage"
    if top_scores_tied:
        return True, "tied_leaders"
    if channel_disagreement:
        return True, "channel_disagreement"
    return False, None


def is_graph_discovery_enabled(profile: RetrievalProfile, budget: RegimeBudget) -> bool:
    if profile in (
        RetrievalProfile.EXACT_ONLY,
        RetrievalProfile.LEXICAL,
        RetrievalProfile.PLAIN_BM25,
        RetrievalProfile.LEXICAL_RECOVERY,
    ):
        return False
    return budget.graph_k > 0
