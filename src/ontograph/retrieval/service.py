"""Snapshot-pinned RetrievalService with opaque cursors, broadening, and corrupt-graph fallback."""

from __future__ import annotations

import contextlib
import hashlib
import json
import secrets
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ontograph.config import default_workspace_cache_dir
from ontograph.errors import SnapshotNotFoundError, WorkspaceSecurityError
from ontograph.retrieval.baseline import (
    assess_evidence_strength,
    merge_candidate_channels,
    rank_candidates,
)
from ontograph.retrieval.contracts import (
    DEFAULT_MAX_REASONS,
    DEFAULT_PAGE_SIZE,
    RANKING_POLICY_VERSION,
    RETRIEVAL_SCHEMA_VERSION,
    CandidateRecord,
    EvidenceStrength,
    GraphProjection,
    PaginationInfo,
    PoolCounts,
    ProtectionKind,
    QueryRegime,
    RetrievalProfile,
    RetrievalReceipt,
    RetrievalRequest,
    RetrievalResponse,
    RetrievalStatus,
    error_response,
    pack_response_to_budget,
)
from ontograph.retrieval.diagnostics import (
    CompiledDiagnostics,
    SessionEvidenceStore,
    compile_diagnostics,
)
from ontograph.retrieval.discovery import (
    MAX_PROJECTION_EDGES,
    MAX_PROJECTION_NODES,
    DiscoveryOutput,
    build_graph_projection,
    discover_graph_candidates,
)
from ontograph.retrieval.features import extract_feature_matrix
from ontograph.retrieval.lexical import (
    PLAIN_BM25_WEIGHTS,
    WEIGHTED_BM25_WEIGHTS,
    LexicalSearchOutput,
    compute_repo_path_segment_idf,
    extract_query_path_tokens,
    lookup_corpus_bm25_for_files,
    resolve_exact_anchors,
    run_fts_bm25,
    run_fts_bm25_prefix_recovery,
)
from ontograph.retrieval.policy import (
    MAX_SEMANTIC_EXTRA,
    StageDeadline,
    is_graph_discovery_enabled,
    select_initial_regime,
    should_auto_broaden,
)
from ontograph.retrieval.semantic import (
    DisabledAdapter,
    EncoderAdapter,
    FileCardCache,
    SemanticVectorCache,
    build_redacted_file_card,
    run_optional_semantic_channel,
)
from ontograph.snapshots import (
    _acquire_generation_lease,
    _release_generation_lease,
    pin_snapshot,
)
from ontograph.storage.database import open_database
from ontograph.storage.source_store import SourceStore
from ontograph.workspace import WorkspaceJail

DEFAULT_CURSOR_TTL_S = 600.0
MAX_CURSOR_ENTRIES = 128


@dataclass(frozen=True)
class _CursorState:
    token: str
    kind: str  # "page" | "broaden"
    workspace_id: str
    workspace_root: str
    cache_dir: str | None
    generation: int
    snapshot_id: str
    session_id: str
    request_digest: str
    profile: RetrievalProfile
    regime: QueryRegime
    ranking_policy: str
    created_at: float
    expires_at: float
    ranked_pool: tuple[CandidateRecord, ...]
    protected_refs: tuple[CandidateRecord, ...]
    counts: PoolCounts
    original_request: RetrievalRequest
    offset: int
    page_size: int
    broaden_step: int = 0  # 0 -> 500, 1 -> 1000


class CursorStore:
    """Bounded opaque local handle store bound to workspace/gen/session/request/order/expiry."""

    def __init__(
        self, *, max_entries: int = MAX_CURSOR_ENTRIES, ttl_s: float = DEFAULT_CURSOR_TTL_S
    ):
        self._max_entries = max(8, int(max_entries))
        self._ttl_s = max(0.05, float(ttl_s))
        self._entries: OrderedDict[str, _CursorState] = OrderedDict()
        self._lock = threading.Lock()

    def put(self, state: _CursorState) -> str:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            while len(self._entries) >= self._max_entries:
                self._entries.popitem(last=False)
            self._entries[state.token] = state
            return state.token

    def get(self, token: str) -> _CursorState | None:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            st = self._entries.get(token)
            if st is None:
                return None
            self._entries.move_to_end(token)
            return st

    def _prune(self, now: float) -> None:
        expired = [k for k, v in self._entries.items() if v.expires_at <= now]
        for k in expired:
            del self._entries[k]


@dataclass
class _LexicalOnlyHandle:
    """Fallback handle pinned to SQLite+CAS when OGCSR v1 files are corrupt or missing."""

    workspace_root: Path
    cache_dir: Path
    generation: int
    snapshot_id: str
    conn: Any
    source_store: SourceStore
    _lease_path: Path
    _lease_fh: Any
    lexical_ready: bool = True
    structural_ready: bool = False
    freshness: str = "degraded"
    source_scope: str = "saved_files"
    graph: Any = None
    _closed: bool = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        with contextlib.suppress(Exception):
            self.conn.close()
        _release_generation_lease(self._lease_path, self._lease_fh)


def _open_snapshot_or_lexical_fallback(
    workspace_root: Path,
    *,
    cache_dir: Path | None,
    cached_graph_provider: Any = None,
) -> tuple[Any, str | None, str]:
    """Pin SnapshotHandle; on corrupt CSR files fall back to same-gen SQLite+CAS lexical handle."""
    cdir = cache_dir if cache_dir is not None else default_workspace_cache_dir(workspace_root)
    db_path = cdir / "index.db"
    if not db_path.is_file():
        raise SnapshotNotFoundError(f"No index database at {db_path}")

    try:
        snap = pin_snapshot(
            workspace_root,
            cache_dir=cdir,
            cached_graph_provider=cached_graph_provider,
        )
        ws_row = snap.conn.execute(
            "SELECT workspace_id FROM workspaces WHERE canonical_root = ?",
            (str(workspace_root),),
        ).fetchone()
        ws_id = (
            str(ws_row[0])
            if ws_row
            else hashlib.sha256(str(workspace_root).encode()).hexdigest()[:16]
        )
        return snap, None, ws_id
    except SnapshotNotFoundError:
        raise
    except Exception as exc:
        # Attempt same-generation lexical fallback strictly when SQLite ready_gen is intact.
        conn = open_database(db_path, readonly=True)
        try:
            conn.execute("BEGIN DEFERRED")
            ws_row = conn.execute(
                "SELECT workspace_id, ready_gen, lexical_ready, freshness, source_scope "
                "FROM workspaces WHERE canonical_root = ?",
                (str(workspace_root),),
            ).fetchone()
            if ws_row is None or int(ws_row["ready_gen"]) <= 0:
                conn.close()
                raise SnapshotNotFoundError(
                    f"No published generation for {workspace_root}"
                ) from exc
            gen = int(ws_row["ready_gen"])
            ws_id = str(ws_row["workspace_id"])
            gen_row = conn.execute(
                "SELECT manifest_sha256 FROM generations WHERE gen = ?", (gen,)
            ).fetchone()
            msha = str(gen_row[0] or "") if gen_row else ""
            snap_id = f"gen:{gen}:{msha[:12]}:lexonly"
            lpath, lfh = _acquire_generation_lease(cdir, gen)
            handle = _LexicalOnlyHandle(
                workspace_root=workspace_root,
                cache_dir=cdir,
                generation=gen,
                snapshot_id=snap_id,
                conn=conn,
                source_store=SourceStore(cdir / "cas", pack_conn=conn),
                _lease_path=lpath,
                _lease_fh=lfh,
                lexical_ready=bool(ws_row["lexical_ready"]),
                freshness=str(ws_row["freshness"] or "degraded"),
                source_scope=str(ws_row["source_scope"] or "saved_files"),
            )
            return handle, f"graph_unavailable_lexical_fallback:{type(exc).__name__}", ws_id
        except Exception:
            with contextlib.suppress(Exception):
                conn.close()
            raise


def _canonical_request_digest(req: RetrievalRequest) -> str:
    payload = {
        "q": req.query_text,
        "p": list(req.explicit_paths),
        "s": list(req.explicit_symbols),
        "r": list(req.explicit_routes),
        "st": req.stack_text[:4096],
        "log": req.log_path or "",
        "prof": req.profile.value,
        "fus": req.fusion_mode,
        "it": req.include_tests,
        "id": req.include_docs,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:24]


def _pick_page_one(
    ranked: list[CandidateRecord],
    *,
    limit: int,
) -> tuple[list[CandidateRecord], list[CandidateRecord], int]:
    """Build visible page + protected_refs, keeping >=1 alternative slot when feasible."""
    direct_all = [c for c in ranked if c.protection == ProtectionKind.DIRECT_ANCHOR]
    non_direct = [c for c in ranked if c.protection != ProtectionKind.DIRECT_ANCHOR]
    if not direct_all:
        vis = ranked[:limit]
        return vis, [], 0

    max_prot_vis = limit - 1 if limit >= 2 and non_direct else limit
    prot_vis = direct_all[:max_prot_vis]
    rem_prot = max(0, len(direct_all) - len(prot_vis))
    alt_slots = max(0, limit - len(prot_vis))
    vis = [*prot_vis, *non_direct[:alt_slots]]
    return vis, prot_vis, rem_prot


class RetrievalService:
    """Thread-safe local retrieval service enforcing single-snapshot leases & 4 KiB envelopes."""

    def __init__(
        self,
        *,
        encoder: EncoderAdapter | None = None,
        cursor_ttl_s: float = DEFAULT_CURSOR_TTL_S,
        session_ttl_s: float = 900.0,
        cached_graph_provider: Any = None,
    ) -> None:
        self._encoder: EncoderAdapter = encoder if encoder is not None else DisabledAdapter()
        self._sem_cache = SemanticVectorCache()
        self._card_cache = FileCardCache()
        self._cursors = CursorStore(ttl_s=cursor_ttl_s)
        self._sessions = SessionEvidenceStore(default_ttl_s=session_ttl_s)
        self._cached_graph_provider = cached_graph_provider

    def retrieve(
        self,
        request: RetrievalRequest,
        *,
        cancel_event: threading.Event | None = None,
        deadline_monotonic: float | None = None,
        explicit_broaden: bool = False,
        broaden_cap: int | None = None,
        emit_projection: bool = False,
        emit_features: bool = False,
        include_reverse_edges: bool = False,
        deterministic_offline: bool = False,
        precompiled_diagnostics: CompiledDiagnostics | None = None,
        task_hint: str | None = None,
        graph_rrf_weight: float = 0.0,
        max_semantic_candidates: int = 192,
        enable_bounded_semantic: bool = True,
    ) -> tuple[RetrievalResponse, dict[str, Any], dict[str, Any] | None]:
        """Run one immutable-snapshot retrieval request.

        Returns `(response, compact_packed_dict, optional_feature_bundle)`.
        """
        req_id = uuid.uuid4().hex[:12]
        t_total = time.perf_counter()
        deadline = StageDeadline(
            request.deadline_ms,
            deadline_monotonic=None if deterministic_offline else deadline_monotonic,
        )
        stage_ms: dict[str, float] = {}

        ok, err_msg = request.validate()
        if not ok:
            resp = error_response(
                request=request,
                request_id=req_id,
                status=RetrievalStatus.INVALID_INPUT,
                reason=err_msg or "invalid_request",
                next_action="Fix invalid request fields and retry.",
            )
            packed, nbytes, _ = (
                pack_response_to_budget(resp, budget_bytes=max(request.response_budget_bytes, 512))
                if request.response_budget_bytes >= 512
                else (resp.to_compact_dict(), 0, False)
            )
            return replace(resp, serialized_bytes=nbytes), packed, None

        # Reject unauthorized workspace paths, traversal, or remote URIs before opening DB.
        if "://" in request.workspace_root:
            resp = error_response(
                request=request,
                request_id=req_id,
                status=RetrievalStatus.INVALID_INPUT,
                reason="remote_uri_workspace_forbidden",
                next_action="Provide an authorized local workspace directory path.",
            )
            packed, nbytes, _ = pack_response_to_budget(
                resp, budget_bytes=request.response_budget_bytes
            )
            return replace(resp, serialized_bytes=nbytes), packed, None

        try:
            jail = WorkspaceJail(request.workspace_root)
            cdir = Path(request.cache_dir) if request.cache_dir else None
            snap, fallback_reason, ws_id = _open_snapshot_or_lexical_fallback(
                jail.root,
                cache_dir=cdir,
                cached_graph_provider=self._cached_graph_provider,
            )
        except SnapshotNotFoundError as exc:
            resp = error_response(
                request=request,
                request_id=req_id,
                status=RetrievalStatus.INDEX_NOT_READY,
                reason=str(exc)[:120],
                next_action="Run `ontograph index <repo>` first to build a snapshot.",
                retryable=True,
            )
            packed, nbytes, _ = pack_response_to_budget(
                resp, budget_bytes=request.response_budget_bytes
            )
            return replace(resp, serialized_bytes=nbytes), packed, None
        except WorkspaceSecurityError as exc:
            resp = error_response(
                request=request,
                request_id=req_id,
                status=RetrievalStatus.INVALID_INPUT,
                reason=str(exc)[:120],
                next_action="Select a valid local workspace directory.",
            )
            packed, nbytes, _ = pack_response_to_budget(
                resp, budget_bytes=request.response_budget_bytes
            )
            return replace(resp, serialized_bytes=nbytes), packed, None

        try:
            if request.workspace_id and request.workspace_id != ws_id:
                resp = error_response(
                    request=request,
                    request_id=req_id,
                    status=RetrievalStatus.INVALID_INPUT,
                    reason="workspace_id_mismatch",
                    next_action=(
                        "Pass matching workspace_id or omit it to resolve from workspace_root."
                    ),
                    workspace_id=ws_id,
                    generation=snap.generation,
                    snapshot_id=snap.snapshot_id,
                )
                packed, nbytes, _ = pack_response_to_budget(
                    resp, budget_bytes=request.response_budget_bytes
                )
                return replace(resp, serialized_bytes=nbytes), packed, None

            if request.generation is not None and request.generation != snap.generation:
                resp = error_response(
                    request=request,
                    request_id=req_id,
                    status=RetrievalStatus.STALE_SNAPSHOT,
                    reason=f"requested_gen_{request.generation}_active_gen_{snap.generation}",
                    next_action="Retry request without generation or pin the active generation.",
                    workspace_id=ws_id,
                    generation=snap.generation,
                    snapshot_id=snap.snapshot_id,
                    retryable=True,
                )
                packed, nbytes, _ = pack_response_to_budget(
                    resp, budget_bytes=request.response_budget_bytes
                )
                return replace(resp, serialized_bytes=nbytes), packed, None

            degraded: list[str] = []
            if fallback_reason:
                degraded.append(fallback_reason)
            if not snap.lexical_ready:
                degraded.append("lexical_index_not_ready")

            # Check cancellation / deadline before Stage 1 (offline mode uses work budgets only).
            if (cancel_event and cancel_event.is_set()) or (
                not deterministic_offline and deadline.expired()
            ):
                resp = error_response(
                    request=request,
                    request_id=req_id,
                    status=RetrievalStatus.DEADLINE_EXCEEDED,
                    reason="cancelled_or_deadline_before_diagnostics",
                    next_action="Retry with a higher deadline_ms.",
                    workspace_id=ws_id,
                    generation=snap.generation,
                    snapshot_id=snap.snapshot_id,
                    retryable=True,
                )
                packed, nbytes, _ = pack_response_to_budget(
                    resp, budget_bytes=request.response_budget_bytes
                )
                return replace(resp, serialized_bytes=nbytes), packed, None

            # Stage 1: Diagnostics (skipped in DIAGNOSTIC_OFF or PLAIN_BM25)
            t_s = time.perf_counter()
            if request.profile in (RetrievalProfile.DIAGNOSTIC_OFF, RetrievalProfile.PLAIN_BM25):
                diag = CompiledDiagnostics()
            elif precompiled_diagnostics is not None:
                diag = precompiled_diagnostics
                if diag.truncated:
                    degraded.append("diagnostics_truncated")
                if request.session_id:
                    self._sessions.put(request.session_id, ws_id, diag)
            else:
                try:
                    diag = compile_diagnostics(
                        query_text=request.query_text,
                        stack_text=request.stack_text,
                        log_path=request.log_path,
                        authorized_log_roots=request.authorized_log_roots,
                        runtime_observations=request.runtime_observations,
                        source_map_path=request.source_map_path,
                        deadline_monotonic=(
                            None
                            if deterministic_offline
                            else deadline.stage_deadline("diagnostics")
                        ),
                    )
                except WorkspaceSecurityError as exc:
                    resp = error_response(
                        request=request,
                        request_id=req_id,
                        status=RetrievalStatus.INVALID_INPUT,
                        reason=str(exc)[:120],
                        next_action="Ensure log/source-map paths stay inside authorized_log_roots.",
                        workspace_id=ws_id,
                        generation=snap.generation,
                        snapshot_id=snap.snapshot_id,
                    )
                    packed, nbytes, _ = pack_response_to_budget(
                        resp, budget_bytes=request.response_budget_bytes
                    )
                    return replace(resp, serialized_bytes=nbytes), packed, None
                if diag.truncated:
                    degraded.append("diagnostics_truncated")
                if request.session_id:
                    self._sessions.put(request.session_id, ws_id, diag)
            stage_ms["diagnostics"] = (time.perf_counter() - t_s) * 1000.0

            # Stage 2: Exact anchors (Channel A) + initial lexical probe for regime routing
            t_s = time.perf_counter()
            exact_matches: list[Any] = []
            exact_overflow = False
            if request.profile != RetrievalProfile.PLAIN_BM25:
                exp_paths = list(request.explicit_paths)
                exp_syms = list(request.explicit_symbols)
                exp_routes = list(request.explicit_routes)
                for ap in diag.anchor_paths:
                    if ap not in exp_paths:
                        exp_paths.append(ap)
                for sy in diag.symbols:
                    if sy not in exp_syms:
                        exp_syms.append(sy)
                for m, rp in diag.http_routes:
                    rs = f"{m} {rp}"
                    if rs not in exp_routes:
                        exp_routes.append(rs)
                sframes = [
                    (f.raw_path, f.line, f.log_byte_span, f.log_line)
                    for f in diag.frames
                    if not f.third_party_hint
                ]
                exact_matches, exact_overflow = resolve_exact_anchors(
                    snap,
                    explicit_paths=tuple(exp_paths),
                    explicit_symbols=tuple(exp_syms),
                    explicit_routes=tuple(exp_routes),
                    stack_frames=sframes,
                    literals=tuple(diag.literals),
                )
                if exact_overflow:
                    degraded.append("exact_anchor_overflow")

            has_verified_path_or_frame = any(
                m.match_kind in ("explicit_path", "stack_frame") for m in exact_matches
            )
            has_exact_sym_or_route = any(
                m.match_kind in ("exact_symbol", "exact_route") for m in exact_matches
            )
            has_literal_anchor = any(m.match_kind == "literal" for m in exact_matches)

            weights = (
                PLAIN_BM25_WEIGHTS
                if request.profile == RetrievalProfile.PLAIN_BM25
                else WEIGHTED_BM25_WEIGHTS
            )
            query_for_fts = request.query_text
            if request.profile not in (
                RetrievalProfile.DIAGNOSTIC_OFF,
                RetrievalProfile.PLAIN_BM25,
            ):
                from ontograph.retrieval.lexical import distill_log_query_terms

                extra_terms = list(distill_log_query_terms(diag, max_terms=24))
                if extra_terms:
                    has_external_diag = bool(
                        request.stack_text
                        or request.log_path
                        or diag.error_messages
                        or diag.rare_templates
                        or diag.http_routes
                    )
                    if has_external_diag:
                        query_for_fts = f"{' '.join(extra_terms)} {query_for_fts}".strip()
                    else:
                        query_for_fts = f"{query_for_fts} {' '.join(extra_terms)}".strip()

            # Initial lexical query uses max regime ceiling (256 or broaden_cap) only after routing
            if request.profile == RetrievalProfile.EXACT_ONLY:
                lex_probe = LexicalSearchOutput()
            else:
                lex_probe = run_fts_bm25(
                    snap,
                    query_for_fts,
                    limit=max(48, broaden_cap or request.max_broaden_files)
                    if explicit_broaden
                    else 256,
                    weights=weights,
                    include_tests=request.include_tests
                    or request.profile == RetrievalProfile.PLAIN_BM25,
                    include_docs=request.include_docs
                    or request.profile == RetrievalProfile.PLAIN_BM25,
                    deadline_monotonic=(
                        None if deterministic_offline else deadline.stage_deadline("lexical")
                    ),
                    cancel_event=cancel_event,
                )

            top_gap = 0.0
            if len(lex_probe.hits) >= 2:
                top_gap = lex_probe.hits[0].norm_score - lex_probe.hits[1].norm_score
            elif len(lex_probe.hits) == 1:
                top_gap = 1.0

            budget = select_initial_regime(
                profile=request.profile,
                has_verified_path_or_frame=has_verified_path_or_frame,
                has_exact_symbol_or_route=has_exact_sym_or_route,
                has_literal_anchor=has_literal_anchor,
                diagnostics=diag,
                query_term_count=len(lex_probe.query_terms),
                matched_term_fraction=lex_probe.matched_term_fraction,
                top_bm25_gap=top_gap,
                explicit_broaden=explicit_broaden,
                max_broaden_files=broaden_cap or request.max_broaden_files,
            )
            lex_hits = lex_probe.hits[: budget.flat_k] if budget.flat_k > 0 else []
            if lex_probe.missing_fts_count > 0:
                degraded.append(f"fts_missing:{lex_probe.missing_fts_count}")
            stage_ms["lexical"] = (time.perf_counter() - t_s) * 1000.0

            if (cancel_event and cancel_event.is_set()) or (
                not deterministic_offline and deadline.work_expired()
            ):
                resp = error_response(
                    request=request,
                    request_id=req_id,
                    status=RetrievalStatus.DEADLINE_EXCEEDED,
                    reason="cancelled_or_deadline_after_lexical",
                    next_action="Retry with higher deadline_ms or exact_only/lexical profile.",
                    workspace_id=ws_id,
                    generation=snap.generation,
                    snapshot_id=snap.snapshot_id,
                    retryable=True,
                )
                packed, nbytes, _ = pack_response_to_budget(
                    resp, budget_bytes=request.response_budget_bytes
                )
                return replace(resp, serialized_bytes=nbytes), packed, None

            # Build P0 structural+lexical seeds deterministically before graph discovery & semantic.
            p0_seed_ids: list[int] = []
            p0_seen: set[int] = set()
            p0_seed_weights: dict[int, float] = {}
            evidence_sym_ids: list[int] = []
            literal_matches: list[Any] = []
            for em in exact_matches:
                if em.match_kind == "literal":
                    literal_matches.append(em)
                    continue
                if em.file_id not in p0_seen:
                    p0_seen.add(em.file_id)
                    p0_seed_ids.append(em.file_id)
                p0_seed_weights[em.file_id] = max(p0_seed_weights.get(em.file_id, 0.0), 1.0)
                if em.node_id is not None:
                    evidence_sym_ids.append(em.node_id)
            for lh in lex_hits:
                if lh.file_id not in p0_seen:
                    p0_seen.add(lh.file_id)
                    p0_seed_ids.append(lh.file_id)
                p0_seed_weights[lh.file_id] = max(
                    p0_seed_weights.get(lh.file_id, 0.0),
                    max(0.2, 0.85 * float(lh.norm_score)),
                )
            for em in literal_matches:
                if em.file_id not in p0_seen:
                    p0_seen.add(em.file_id)
                    p0_seed_ids.append(em.file_id)
                p0_seed_weights[em.file_id] = max(p0_seed_weights.get(em.file_id, 0.0), 0.75)

            # Stage 3: Directed OGCSR v1 graph discovery (Channel C) — runs BEFORE selective sem
            # so semantic reuses bounded lexical+anchor+graph pools instead of scanning all files.
            t_s = time.perf_counter()
            disc = DiscoveryOutput()
            graph_enabled = (
                is_graph_discovery_enabled(request.profile, budget)
                and snap.graph is not None
                and not (cancel_event and cancel_event.is_set())
                and (deterministic_offline or not deadline.work_expired())
            )
            if graph_enabled:
                q_low = request.query_text.lower()
                import re as _re_ui

                has_ui_hint = bool(
                    _re_ui.search(r"\b(?:button|click|ui|form|modal|page|render)\b", q_low)
                )
                disc = discover_graph_candidates(
                    snap,
                    p0_seed_ids,
                    existing_file_ids=p0_seen,
                    evidence_symbol_ids=evidence_sym_ids,
                    seed_weights=p0_seed_weights,
                    task_hint=task_hint,
                    max_new_files=budget.graph_k,
                    max_hops=2,
                    regime_hint=budget.regime.value,
                    has_failing_test=bool(diag.failing_tests),
                    has_ui_hint=has_ui_hint,
                    deadline_monotonic=(
                        None
                        if deterministic_offline
                        else deadline.stage_deadline("graph_features")
                    ),
                    cancel_event=cancel_event,
                )
                if disc.stats.deadline_hit:
                    degraded.append("graph_deadline_truncated")
                if disc.stats.scan_cap_hit:
                    degraded.append("graph_scan_capped")
            elif is_graph_discovery_enabled(request.profile, budget) and snap.graph is None:
                degraded.append("graph_skipped_corrupt")

            # Fetch whole-corpus BM25 scores for graph-discovered files outside top-K lexical
            if (
                disc.discovered
                and request.profile != RetrievalProfile.EXACT_ONLY
                and not (cancel_event and cancel_event.is_set())
                and (deterministic_offline or not deadline.work_expired())
            ):
                if lex_probe.all_bm25_by_id:
                    extra_bm25 = {
                        g.file_id: lex_probe.all_bm25_by_id[g.file_id]
                        for g in disc.discovered
                        if g.file_id in lex_probe.all_bm25_by_id
                    }
                else:
                    extra_bm25 = lookup_corpus_bm25_for_files(
                        snap,
                        query_for_fts,
                        [g.file_id for g in disc.discovered],
                        weights=weights,
                    )
            else:
                extra_bm25 = {}
            stage_ms["graph_discovery"] = (time.perf_counter() - t_s) * 1000.0

            # Stage 4: Bounded Selective Optional Semantic Channel S (NEVER full-repo scan!)
            t_s = time.perf_counter()
            sem_hits: list[tuple[int, str, str, str, str, float, int]] = []
            sem_stats: dict[str, Any] = {
                "enabled": False,
                "status": "DISABLED",
                "tier": "tier0_disabled",
                "candidates_evaluated": 0,
            }
            sem_gate = (
                request.enable_semantic
                and budget.regime != QueryRegime.VERIFIED_PATH_OR_TRACE
            ) or (
                request.profile == RetrievalProfile.EXPERIMENTAL and budget.semantic_allowed
            )
            if (
                sem_gate
                and self._encoder.available()
                and not (cancel_event and cancel_event.is_set())
                and (deterministic_offline or not deadline.work_expired())
            ):
                from ontograph.graph.lifted import select_top_structural_file_ids
                from ontograph.graph.ontology import NodeKind as _SemNodeKind
                from ontograph.retrieval.policy import scoped_sqlite_interrupt

                base_cap = (
                    max(64, int(max_semantic_candidates))
                    if enable_bounded_semantic
                    else 4000
                )
                sem_cap = (
                    min(base_cap, 256)
                    if (
                        enable_bounded_semantic
                        and (explicit_broaden or budget.regime == QueryRegime.VAGUE_OR_ZERO_OVERLAP)
                    )
                    else (min(base_cap, 192) if enable_bounded_semantic else base_cap)
                )
                chosen_rows: list[tuple[int, str, str, str, str]] = []
                seen_sem_fids: set[int] = set()

                def _add_sem_row(row_t: tuple[int, str, str, str, str]) -> bool:
                    if len(chosen_rows) >= sem_cap:
                        return False
                    if row_t[0] not in seen_sem_fids:
                        seen_sem_fids.add(row_t[0])
                        chosen_rows.append(row_t)
                    return len(chosen_rows) < sem_cap

                # Hierarchy: 1) exact anchors -> 2) lexical hits -> 3) graph-discovered
                for em in exact_matches:
                    if not _add_sem_row(
                        (em.file_id, em.path, em.language, em.sha256, em.parse_status)
                    ):
                        break
                for lh in lex_hits:
                    if not _add_sem_row(
                        (lh.file_id, lh.path, lh.language, lh.sha256, lh.parse_status)
                    ):
                        break
                for gd in disc.discovered:
                    if not _add_sem_row(
                        (gd.file_id, gd.path, gd.language, gd.sha256, gd.parse_status)
                    ):
                        break

                # 4) Bounded structural metadata supplement strictly for vague/open pools
                # (uses snapshot-cached top structural files; zero full-table scans or git spawns).
                total_files_n = lex_probe.total_indexed_files or int(
                    snap.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] or 0
                )
                if len(chosen_rows) < sem_cap and (
                    not enable_bounded_semantic
                    or budget.regime in (QueryRegime.ORDINARY_NL, QueryRegime.VAGUE_OR_ZERO_OVERLAP)
                    or len(chosen_rows) < 24
                ):
                    struct_limit = min(sem_cap, max(64, sem_cap - len(chosen_rows) + 32))
                    for row_hub in select_top_structural_file_ids(
                        snap.conn,
                        limit=struct_limit,
                        include_tests=request.include_tests,
                        include_docs=request.include_docs,
                        skip_data_assets=not request.include_docs,
                    ):
                        if not _add_sem_row(row_hub):
                            break

                # Reuse versioned FileCardCache; fetch SQLite nodes strictly for missing cards.
                sem_dl = None if deterministic_offline else deadline.stage_deadline("semantic")
                cards_by_fid: dict[int, str] = {}
                missing_card_rows: list[tuple[int, str, str, str, str]] = []
                for row_c in chosen_rows:
                    fid_c, fp_c, _fl_c, sha_c, _ps_c = row_c
                    cached_card = self._card_cache.get(ws_id, fid_c, sha_c, fp_c)
                    if cached_card is not None:
                        cards_by_fid[fid_c] = cached_card
                    else:
                        missing_card_rows.append(row_c)

                if missing_card_rows and not (cancel_event and cancel_event.is_set()):
                    syms_by_fid: dict[int, list[str]] = {}
                    sigs_by_fid: dict[int, list[str]] = {}
                    routes_by_fid: dict[int, list[str]] = {}
                    miss_fids = [r[0] for r in missing_card_rows]
                    with contextlib.suppress(Exception), scoped_sqlite_interrupt(
                        snap.conn, deadline_monotonic=sem_dl, cancel_event=cancel_event
                    ):
                        for st_i in range(0, len(miss_fids), 200):
                            if cancel_event and cancel_event.is_set():
                                break
                            if sem_dl is not None and time.monotonic() >= sem_dl:
                                break
                            ch_fids = miss_fids[st_i : st_i + 200]
                            ph_s = ",".join("?" for _ in ch_fids)
                            for nr in snap.conn.execute(
                                f"SELECT file_id, kind, qualname, short_name, signature "
                                f"FROM nodes WHERE file_id IN ({ph_s}) AND +kind IN (?, ?) "
                                f"ORDER BY file_id ASC, line_start ASC",
                                (
                                    *ch_fids,
                                    int(_SemNodeKind.SYMBOL),
                                    int(_SemNodeKind.ROUTE),
                                ),
                            ).fetchall():
                                nfid = int(nr[0])
                                nkind = int(nr[1])
                                nqn = str(nr[2] or nr[3] or "")
                                nsig = str(nr[4] or "")
                                if not nqn:
                                    continue
                                if nkind == int(_SemNodeKind.ROUTE):
                                    lst_r = routes_by_fid.setdefault(nfid, [])
                                    if len(lst_r) < 10:
                                        lst_r.append(nqn)
                                else:
                                    lst_s = syms_by_fid.setdefault(nfid, [])
                                    if len(lst_s) < 20:
                                        lst_s.append(nqn)
                                    if nsig:
                                        lst_sg = sigs_by_fid.setdefault(nfid, [])
                                        if len(lst_sg) < 6:
                                            lst_sg.append(nsig)
                    for fid_c, fp_c, fl_c, sha_c, _ps_c in missing_card_rows:
                        card_txt = build_redacted_file_card(
                            path=fp_c,
                            language=fl_c,
                            symbols=tuple(syms_by_fid.get(fid_c, ())),
                            routes=tuple(routes_by_fid.get(fid_c, ())),
                            signatures=tuple(sigs_by_fid.get(fid_c, ())),
                            snippet="",
                        )
                        cards_by_fid[fid_c] = card_txt
                        self._card_cache.put(ws_id, fid_c, sha_c, fp_c, card_txt)

                cards = [
                    (fid, fp, fl, fsha, fps, cards_by_fid[fid])
                    for fid, fp, fl, fsha, fps in chosen_rows
                    if fid in cards_by_fid
                ]
                sem_hits, sem_stats = run_optional_semantic_channel(
                    adapter=self._encoder,
                    cache=self._sem_cache,
                    workspace_id=ws_id,
                    generation=snap.generation,
                    query_text=query_for_fts or request.query_text,
                    file_cards=cards,
                    max_extra=MAX_SEMANTIC_EXTRA,
                    deadline_monotonic=sem_dl,
                    cancel_event=cancel_event,
                    disk_cache_dir=getattr(snap, "cache_dir", None),
                )
                sem_stats["corpus_files"] = total_files_n
                sem_stats["exhaustive"] = len(cards) >= total_files_n
                sem_stats["card_cache_hits"] = len(chosen_rows) - len(missing_card_rows)
                sem_stats["card_cache_misses"] = len(missing_card_rows)
                if sem_stats["status"] not in ("OK", "DISABLED"):
                    degraded.append(f"semantic_{sem_stats['status'].lower()}")
                if (
                    budget.regime == QueryRegime.VAGUE_OR_ZERO_OVERLAP
                    and total_files_n > len(cards)
                    and len(cards) > 0
                ):
                    degraded.append(f"semantic_subset:{len(cards)}/{total_files_n}")
                for sh in sem_hits:
                    if sh[0] not in p0_seen:
                        p0_seen.add(sh[0])
                        p0_seed_ids.append(sh[0])
                    p0_seed_weights[sh[0]] = max(
                        p0_seed_weights.get(sh[0], 0.0),
                        max(0.15, 0.65 * float(sh[5])),
                    )
            stage_ms["semantic"] = (time.perf_counter() - t_s) * 1000.0

            # Stage 5: Optional single automatic recovery broaden pass (Channel D)
            t_s = time.perf_counter()
            recovery_hits = []
            top_tied = (
                len(lex_hits) >= 2 and abs(lex_hits[0].norm_score - lex_hits[1].norm_score) <= 1e-6
            )
            chan_disagree = bool(
                exact_matches
                and lex_hits
                and {m.file_id for m in exact_matches}.isdisjoint({h.file_id for h in lex_hits[:5]})
            )
            do_auto, broaden_reason = should_auto_broaden(
                budget=budget,
                already_broadened=explicit_broaden,
                remaining_ms=(
                    float("inf") if deterministic_offline else deadline.work_remaining_ms()
                ),
                pool_size=len(p0_seen) + len(disc.discovered),
                matched_term_fraction=lex_probe.matched_term_fraction,
                top_scores_tied=top_tied,
                channel_disagreement=chan_disagree,
                exact_anchor_count=len(exact_matches),
                fts_exhausted=lex_probe.exhausted,
            )
            if (
                do_auto
                and not (cancel_event and cancel_event.is_set())
                and request.profile
                not in (
                    RetrievalProfile.EXACT_ONLY,
                    RetrievalProfile.LEXICAL,
                    RetrievalProfile.PLAIN_BM25,
                )
            ):
                rec_dl = None if deterministic_offline else deadline.work_deadline_monotonic
                cur_pool_n = len(p0_seen) + len(disc.discovered)
                if cur_pool_n < 10 or lex_probe.matched_term_fraction < 0.35:
                    rec_out = run_fts_bm25_prefix_recovery(
                        snap,
                        query_for_fts,
                        limit=100,
                        weights=weights,
                        include_tests=request.include_tests,
                        include_docs=request.include_docs,
                        deadline_monotonic=rec_dl,
                        cancel_event=cancel_event,
                    )
                    if cur_pool_n == 0:
                        recovery_hits = rec_out.hits
                        if recovery_hits:
                            degraded.append("auto_broadened:zero_pool_prefix_recovery")
                        elif broaden_reason:
                            degraded.append(f"auto_broadened:{broaden_reason}")
                    else:
                        wide_out = run_fts_bm25(
                            snap,
                            query_for_fts,
                            limit=500,
                            weights=weights,
                            include_tests=request.include_tests,
                            include_docs=request.include_docs,
                            deadline_monotonic=rec_dl,
                            cancel_event=cancel_event,
                        )
                        seen_w = {h.file_id for h in wide_out.hits}
                        recovery_hits = list(wide_out.hits) + [
                            h for h in rec_out.hits if h.file_id not in seen_w
                        ]
                        degraded.append("auto_broadened:low_coverage_prefix_recovery")
                else:
                    wide_out = run_fts_bm25(
                        snap,
                        query_for_fts,
                        limit=500,
                        weights=weights,
                        include_tests=request.include_tests,
                        include_docs=request.include_docs,
                        deadline_monotonic=rec_dl,
                        cancel_event=cancel_event,
                    )
                    recovery_hits = wide_out.hits
                    if broaden_reason:
                        degraded.append(f"auto_broadened:{broaden_reason}")
            stage_ms["recovery"] = (time.perf_counter() - t_s) * 1000.0

            # Stage 6: Union, bounded graph projection, C1 deterministic ranking, and packing
            t_s = time.perf_counter()
            pool = merge_candidate_channels(
                exact_matches=exact_matches,
                lexical_hits=lex_hits,
                recovery_hits=recovery_hits,
                semantic_hits=sem_hits,
                graph_hits=disc.discovered,
                corpus_bm25_extra=extra_bm25,
            )

            allow_aux = request.profile == RetrievalProfile.PLAIN_BM25
            q_path_toks = (
                set() if allow_aux else extract_query_path_tokens(request.query_text)
            )
            path_idf = (
                {}
                if allow_aux or not q_path_toks
                else compute_repo_path_segment_idf(
                    snap.conn, snap.snapshot_id, workspace_id=ws_id
                )
            )
            graph_ppr_ranks: dict[int, int] | None = None
            if (
                graph_rrf_weight > 0.0
                and graph_enabled
                and len(pool) >= 2
                and not (cancel_event and cancel_event.is_set())
            ):
                from ontograph.graph.lifted import (
                    build_lifted_file_subgraph,
                    compute_personalized_lifted_pagerank,
                )

                ppr_fids = list(pool.keys())[:96]
                ppr_build_dl = (
                    None
                    if deterministic_offline
                    else min(time.monotonic() + 0.025, deadline.work_deadline_monotonic)
                )
                lg_ppr = build_lifted_file_subgraph(
                    snap,
                    ppr_fids,
                    max_nodes_per_file=96,
                    deadline_monotonic=ppr_build_dl,
                    cancel_event=cancel_event,
                )
                if lg_ppr.edges:
                    ppr_run_dl = (
                        None
                        if deterministic_offline
                        else min(time.monotonic() + 0.015, deadline.work_deadline_monotonic)
                    )
                    ppr_scores, _ppr_meta = compute_personalized_lifted_pagerank(
                        lg_ppr,
                        p0_seed_weights,
                        alpha=0.65,
                        reverse_weight=0.35,
                        deadline_monotonic=ppr_run_dl,
                        cancel_event=cancel_event,
                    )
                    if ppr_scores:
                        ordered_ppr = sorted(
                            ppr_scores.items(),
                            key=lambda kv: (-kv[1], kv[0]),
                        )
                        graph_ppr_ranks = {
                            fid_k: rk_i for rk_i, (fid_k, _sc) in enumerate(ordered_ppr, start=1)
                        }

            ranked = rank_candidates(
                pool,
                profile=request.profile,
                regime=budget.regime,
                fusion_mode=request.fusion_mode,
                projected_file_ids=frozenset(),
                include_tests=request.include_tests or allow_aux,
                include_docs=request.include_docs or allow_aux,
                query_path_tokens=q_path_toks,
                path_segment_idf=path_idf,
                graph_ppr_ranks=graph_ppr_ranks,
                graph_rrf_weight=graph_rrf_weight,
            )

            # Build bounded 512-node / 8,192-edge projection (NEVER shrinks the ranked pool!)
            # Uses rank-preserving deterministic order with protected direct anchors strictly first.
            proj: GraphProjection | None = None
            proj_file_ids: set[int] = set()
            if snap.graph is not None and (emit_projection or emit_features or graph_enabled):
                protected_fids = [
                    c.file_id for c in ranked if c.protection == ProtectionKind.DIRECT_ANCHOR
                ]
                cand_fids_order: list[int] = []
                seen_order: set[int] = set()
                for c_fid in [*protected_fids, *(c.file_id for c in ranked)]:
                    if c_fid not in seen_order:
                        seen_order.add(c_fid)
                        cand_fids_order.append(c_fid)
                proj = build_graph_projection(
                    snap,
                    cand_fids_order,
                    protected_file_ids=protected_fids,
                    extra_context_node_ids=disc.visited_node_ids[:256],
                    max_nodes=MAX_PROJECTION_NODES,
                    max_edges=MAX_PROJECTION_EDGES,
                    include_reverse_edges=include_reverse_edges,
                )
                proj_file_ids = set(proj.selected_file_ids)
                ranked = [
                    replace(c, in_projected_graph=(c.file_id in proj_file_ids)) for c in ranked
                ]

            # Optional 40-slot float32 Feature Schema v1 extraction (Phase 3 ready, no training!)
            feat_bundle: dict[str, Any] | None = None
            if emit_features:
                ordered_states = [pool[c.file_id] for c in ranked]
                wanted_fids = sorted({st.file_id for st in ordered_states})
                file_sizes: dict[int, int] = {}
                for i_fs in range(0, len(wanted_fids), 400):
                    ch_fs = wanted_fids[i_fs : i_fs + 400]
                    ph_fs = ",".join("?" for _ in ch_fs)
                    for r_fs in snap.conn.execute(
                        f"SELECT file_id, size FROM files WHERE file_id IN ({ph_fs})", ch_fs
                    ).fetchall():
                        file_sizes[int(r_fs[0])] = int(r_fs[1])
                frame_counts: dict[int, int] = {}
                for em in exact_matches:
                    if em.match_kind == "stack_frame":
                        frame_counts[em.file_id] = frame_counts.get(em.file_id, 0) + 1
                fmat, fman = extract_feature_matrix(
                    ordered_states=ordered_states,
                    query_term_count=len(lex_probe.query_terms),
                    file_sizes=file_sizes,
                    file_degrees=disc.file_degrees,
                    file_touch_families=disc.file_touch_families,
                    file_dampened_scores=disc.file_dampened_scores,
                    projected_file_ids=proj_file_ids,
                    frame_hits_by_file=frame_counts,
                    semantic_tier=str(sem_stats.get("tier", "tier0_disabled")),
                    cochange_prebase=None,
                )
                feat_bundle = {"features": fmat, "manifest": fman, "projection": proj}

            ev_strength, ev_notes, next_act = assess_evidence_strength(
                ranked,
                matched_term_fraction=lex_probe.matched_term_fraction,
                has_verified_anchor=has_verified_path_or_frame or has_exact_sym_or_route,
                include_tests=request.include_tests,
                include_docs=request.include_docs,
            )
            has_stack_frame = any(m.match_kind == "stack_frame" for m in exact_matches)
            if has_stack_frame and request.query_text.strip():
                from ontograph.retrieval.lexical import tokenize_query_terms as _tok_u

                user_q_terms = [t.lower() for t in _tok_u(request.query_text)]
                matched_all = {
                    mt.lower() for lh in lex_probe.hits for mt in lh.matched_terms
                }
                user_q_matched = any(ut in matched_all for ut in user_q_terms)
                if len(user_q_terms) >= 2 and (
                    lex_probe.matched_term_fraction == 0.0 or not user_q_matched
                ):
                    degraded.append("diagnostic_anchor_query_mismatch")
            degraded.extend(n for n in ev_notes if n not in degraded)

            if not ranked:
                status = RetrievalStatus.NO_MATCH
            elif fallback_reason or any(
                d.startswith(("graph_deadline", "diagnostics_truncated", "exact_anchor_overflow"))
                for d in degraded
            ):
                status = RetrievalStatus.PARTIAL
            elif ev_strength == EvidenceStrength.WEAK:
                status = RetrievalStatus.WEAK_EVIDENCE
            else:
                status = RetrievalStatus.OK

            # Origin & protection counts
            origin_counts: dict[str, int] = {}
            for c in ranked:
                origin_counts[c.first_channel] = origin_counts.get(c.first_channel, 0) + 1
            prot_direct = sum(1 for c in ranked if c.protection == ProtectionKind.DIRECT_ANCHOR)
            prot_lex = sum(1 for c in ranked if c.protection == ProtectionKind.LEXICAL_LEADER)
            vis, prot_vis, rem_prot = _pick_page_one(ranked, limit=request.limit)

            counts = PoolCounts(
                unique_total=len(ranked),
                enumerated_exact=len({m.file_id for m in exact_matches}),
                enumerated_lexical=len(lex_hits),
                protected_total=prot_direct + prot_lex,
                protected_direct=prot_direct,
                protected_lexical=prot_lex,
                graph_added=origin_counts.get("graph", 0),
                semantic_added=origin_counts.get("semantic", 0),
                recovery_added=origin_counts.get("recovery", 0),
                scored_total=len(ranked),
                projected_files=len(proj_file_ids),
                omitted_context=proj.truncated_nodes if proj else 0,
                origin_counts=origin_counts,
            )

            session_id = request.session_id or "default"
            req_digest = _canonical_request_digest(request)
            now = time.monotonic()
            has_more = len(ranked) > len(vis)
            cursor_tok: str | None = None
            if has_more:
                cursor_tok = f"cur_{secrets.token_urlsafe(12)}"
                self._cursors.put(
                    _CursorState(
                        token=cursor_tok,
                        kind="page",
                        workspace_id=ws_id,
                        workspace_root=str(jail.root),
                        cache_dir=request.cache_dir,
                        generation=snap.generation,
                        snapshot_id=snap.snapshot_id,
                        session_id=session_id,
                        request_digest=req_digest,
                        profile=request.profile,
                        regime=budget.regime,
                        ranking_policy=RANKING_POLICY_VERSION,
                        created_at=now,
                        expires_at=now + self._cursors._ttl_s,
                        ranked_pool=tuple(ranked),
                        protected_refs=tuple(
                            c for c in ranked if c.protection == ProtectionKind.DIRECT_ANCHOR
                        ),
                        counts=counts,
                        original_request=request,
                        offset=len(vis),
                        page_size=request.limit,
                    )
                )

            can_broaden = (not explicit_broaden) or ((broaden_cap or 500) < 1000)
            broaden_tok: str | None = None
            if can_broaden and request.profile != RetrievalProfile.PLAIN_BM25:
                broaden_tok = f"brd_{secrets.token_urlsafe(12)}"
                self._cursors.put(
                    _CursorState(
                        token=broaden_tok,
                        kind="broaden",
                        workspace_id=ws_id,
                        workspace_root=str(jail.root),
                        cache_dir=request.cache_dir,
                        generation=snap.generation,
                        snapshot_id=snap.snapshot_id,
                        session_id=session_id,
                        request_digest=req_digest,
                        profile=request.profile,
                        regime=budget.regime,
                        ranking_policy=RANKING_POLICY_VERSION,
                        created_at=now,
                        expires_at=now + self._cursors._ttl_s,
                        ranked_pool=tuple(ranked),
                        protected_refs=tuple(prot_vis),
                        counts=counts,
                        original_request=request,
                        offset=0,
                        page_size=request.limit,
                        broaden_step=1 if explicit_broaden else 0,
                    )
                )

            pagination = PaginationInfo(
                offset=0,
                page_size=request.limit,
                total_unique=len(ranked),
                visible_count=len(vis),
                remaining_protected=rem_prot,
                has_more=has_more,
                cursor=cursor_tok,
                can_broaden=broaden_tok is not None,
                broaden_token=broaden_tok,
            )

            stage_ms["ranking_packing"] = (time.perf_counter() - t_s) * 1000.0
            total_ms = (time.perf_counter() - t_total) * 1000.0

            resp = RetrievalResponse(
                schema_version=RETRIEVAL_SCHEMA_VERSION,
                workspace_id=ws_id,
                generation=snap.generation,
                snapshot_id=snap.snapshot_id,
                request_id=req_id,
                profile=request.profile.value,
                regime=budget.regime.value,
                policy_version=RANKING_POLICY_VERSION,
                status=status,
                degraded_reasons=tuple(degraded),
                evidence_strength=ev_strength,
                next_action=next_act,
                results=tuple(vis),
                protected_refs=tuple(prot_vis),
                pagination=pagination,
                counts=counts,
                diagnostics_digest=diag.to_digest()
                if (diag.bytes_processed or diag.frames or diag.error_codes)
                else {},
                full_pool=tuple(ranked),
                graph_projection=proj,
            )

            packed, nbytes, trunc_budget = pack_response_to_budget(
                resp, budget_bytes=request.response_budget_bytes
            )
            if request.emit_receipt:
                receipt = RetrievalReceipt(
                    request_id=req_id,
                    workspace_id=ws_id,
                    generation=snap.generation,
                    snapshot_id=snap.snapshot_id,
                    profile=request.profile.value,
                    regime=budget.regime.value,
                    route_reason=budget.route_reason,
                    stage_timings_ms={k: round(v, 3) for k, v in stage_ms.items()},
                    query_terms=lex_probe.query_terms,
                    fts_expr=lex_probe.fts_expr,
                    diagnostics_summary=diag.to_digest(),
                    graph_stats={
                        "seed_files": disc.stats.seed_files_used,
                        "seed_nodes": disc.stats.seed_nodes_used,
                        "seed_lifts": disc.stats.seed_lifts,
                        "owner_lifts": disc.stats.owner_lifts,
                        "edges_scanned": disc.stats.edges_scanned,
                        "self_loops_skipped": disc.stats.self_loops_skipped,
                        "ineligible_skipped": disc.stats.ineligible_nodes_skipped,
                        "fanout_capped": disc.stats.fanout_capped,
                        "by_family": disc.stats.discovered_by_family,
                        "elapsed_ms": round(disc.stats.elapsed_ms, 3),
                    },
                    semantic_stats=sem_stats,
                    pool_counts={
                        "unique_total": counts.unique_total,
                        "exact": counts.enumerated_exact,
                        "lexical": counts.enumerated_lexical,
                        "protected": counts.protected_total,
                        "graph_added": counts.graph_added,
                        "semantic_added": counts.semantic_added,
                        "recovery_added": counts.recovery_added,
                        "projected_files": counts.projected_files,
                    },
                    total_elapsed_ms=round(total_ms, 3),
                    deadline_exceeded=(
                        False if deterministic_offline else deadline.expired()
                    ),
                    truncated_for_budget=trunc_budget,
                    serialized_bytes=nbytes,
                    all_candidate_ids=tuple(c.file_id for c in ranked),
                    all_candidate_paths=tuple(c.path for c in ranked),
                )
                resp = replace(resp, receipt=receipt, serialized_bytes=nbytes)
            else:
                resp = replace(resp, serialized_bytes=nbytes)

            return resp, packed, feat_bundle
        finally:
            snap.close()

    def page(
        self,
        cursor: str,
        *,
        workspace_id: str | None = None,
        session_id: str | None = None,
        limit: int | None = None,
        response_budget_bytes: int = 4096,
    ) -> tuple[RetrievalResponse, dict[str, Any]]:
        """Return next deterministic page from a snapshot-bound cursor (never mixes generations)."""
        req_id = uuid.uuid4().hex[:12]
        st = self._cursors.get(cursor)
        if st is None:
            dummy = RetrievalRequest(
                workspace_root=".", response_budget_bytes=response_budget_bytes
            )
            resp = error_response(
                request=dummy,
                request_id=req_id,
                status=RetrievalStatus.INVALID_INPUT,
                reason="cursor_unknown_or_expired",
                next_action="Run a fresh retrieve query to obtain a new cursor.",
            )
            packed, nbytes, _ = pack_response_to_budget(resp, budget_bytes=response_budget_bytes)
            return replace(resp, serialized_bytes=nbytes), packed

        if workspace_id is not None and workspace_id != st.workspace_id:
            dummy = RetrievalRequest(
                workspace_root=".", response_budget_bytes=response_budget_bytes
            )
            resp = error_response(
                request=dummy,
                request_id=req_id,
                status=RetrievalStatus.INVALID_INPUT,
                reason="cursor_workspace_mismatch",
                next_action="Do not reuse cursors across workspaces.",
            )
            packed, nbytes, _ = pack_response_to_budget(resp, budget_bytes=response_budget_bytes)
            return replace(resp, serialized_bytes=nbytes), packed

        if session_id is not None and session_id != st.session_id:
            dummy = RetrievalRequest(
                workspace_root=".", response_budget_bytes=response_budget_bytes
            )
            resp = error_response(
                request=dummy,
                request_id=req_id,
                status=RetrievalStatus.INVALID_INPUT,
                reason="cursor_session_mismatch",
                next_action="Run a fresh retrieve query for this session.",
            )
            packed, nbytes, _ = pack_response_to_budget(resp, budget_bytes=response_budget_bytes)
            return replace(resp, serialized_bytes=nbytes), packed

        # Verify workspace has not moved silently past pinned cursor generation
        cdir = Path(st.cache_dir) if st.cache_dir else None
        try:
            snap, _fb, _ws = _open_snapshot_or_lexical_fallback(
                Path(st.workspace_root),
                cache_dir=cdir,
                cached_graph_provider=self._cached_graph_provider,
            )
            try:
                cur_gen = snap.generation
            finally:
                snap.close()
        except Exception:
            cur_gen = -1

        if cur_gen != st.generation:
            dummy = RetrievalRequest(
                workspace_root=st.workspace_root, response_budget_bytes=response_budget_bytes
            )
            resp = error_response(
                request=dummy,
                request_id=req_id,
                status=RetrievalStatus.STALE_SNAPSHOT,
                reason=f"cursor_gen_{st.generation}_superseded_by_{cur_gen}",
                next_action="Snapshot updated; re-run retrieve to query the new generation.",
                workspace_id=st.workspace_id,
                generation=cur_gen,
                retryable=True,
            )
            packed, nbytes, _ = pack_response_to_budget(resp, budget_bytes=response_budget_bytes)
            return replace(resp, serialized_bytes=nbytes), packed

        psize = limit if limit is not None else st.page_size
        psize = max(1, min(200, psize))
        slice_items = st.ranked_pool[st.offset : st.offset + psize]
        new_off = st.offset + len(slice_items)
        has_more = new_off < len(st.ranked_pool)
        next_cur: str | None = None
        if has_more:
            next_cur = f"cur_{secrets.token_urlsafe(12)}"
            now = time.monotonic()
            self._cursors.put(
                replace(
                    st,
                    token=next_cur,
                    offset=new_off,
                    page_size=psize,
                    created_at=now,
                    expires_at=now + self._cursors._ttl_s,
                )
            )
        rem_prot = sum(
            1 for c in st.ranked_pool[new_off:] if c.protection == ProtectionKind.DIRECT_ANCHOR
        )

        resp = RetrievalResponse(
            schema_version=RETRIEVAL_SCHEMA_VERSION,
            workspace_id=st.workspace_id,
            generation=st.generation,
            snapshot_id=st.snapshot_id,
            request_id=req_id,
            profile=st.profile.value,
            regime=st.regime.value,
            policy_version=st.ranking_policy,
            status=RetrievalStatus.OK if slice_items else RetrievalStatus.NO_MATCH,
            degraded_reasons=(),
            evidence_strength=EvidenceStrength.MODERATE if slice_items else EvidenceStrength.NONE,
            next_action="Continue paging or inspect returned files.",
            results=tuple(slice_items),
            protected_refs=(),
            pagination=PaginationInfo(
                offset=st.offset,
                page_size=psize,
                total_unique=len(st.ranked_pool),
                visible_count=len(slice_items),
                remaining_protected=rem_prot,
                has_more=has_more,
                cursor=next_cur,
            ),
            counts=st.counts,
            full_pool=st.ranked_pool,
        )
        packed, nbytes, _ = pack_response_to_budget(resp, budget_bytes=response_budget_bytes)
        return replace(resp, serialized_bytes=nbytes), packed

    def broaden(
        self,
        broaden_token: str,
        *,
        workspace_id: str | None = None,
        session_id: str | None = None,
        response_budget_bytes: int = 4096,
    ) -> tuple[RetrievalResponse, dict[str, Any]]:
        """Explicitly widen discovery up to 500 then 1,000 files on the same generation."""
        req_id = uuid.uuid4().hex[:12]
        st = self._cursors.get(broaden_token)
        if st is None or st.kind != "broaden":
            dummy = RetrievalRequest(
                workspace_root=".", response_budget_bytes=response_budget_bytes
            )
            resp = error_response(
                request=dummy,
                request_id=req_id,
                status=RetrievalStatus.INVALID_INPUT,
                reason="broaden_token_unknown_or_expired",
                next_action="Run a fresh retrieve query before broadening.",
            )
            packed, nbytes, _ = pack_response_to_budget(resp, budget_bytes=response_budget_bytes)
            return replace(resp, serialized_bytes=nbytes), packed

        if workspace_id is not None and workspace_id != st.workspace_id:
            dummy = RetrievalRequest(
                workspace_root=".", response_budget_bytes=response_budget_bytes
            )
            resp = error_response(
                request=dummy,
                request_id=req_id,
                status=RetrievalStatus.INVALID_INPUT,
                reason="broaden_workspace_mismatch",
                next_action="Do not reuse tokens across workspaces.",
            )
            packed, nbytes, _ = pack_response_to_budget(resp, budget_bytes=response_budget_bytes)
            return replace(resp, serialized_bytes=nbytes), packed

        if session_id is not None and session_id != st.session_id:
            dummy = RetrievalRequest(
                workspace_root=".", response_budget_bytes=response_budget_bytes
            )
            resp = error_response(
                request=dummy,
                request_id=req_id,
                status=RetrievalStatus.INVALID_INPUT,
                reason="broaden_session_mismatch",
                next_action="Start a fresh retrieve query for this session.",
            )
            packed, nbytes, _ = pack_response_to_budget(resp, budget_bytes=response_budget_bytes)
            return replace(resp, serialized_bytes=nbytes), packed

        next_cap = 1000 if st.broaden_step >= 1 else 500
        pinned_req = replace(
            st.original_request,
            generation=st.generation,
            response_budget_bytes=response_budget_bytes,
            max_broaden_files=next_cap,
            limit=DEFAULT_PAGE_SIZE if st.page_size < 1 else st.page_size,
        )
        resp, packed, _ = self.retrieve(pinned_req, explicit_broaden=True, broaden_cap=next_cap)
        return resp, packed


__all__ = ["DEFAULT_MAX_REASONS", "CursorStore", "RetrievalService"]
