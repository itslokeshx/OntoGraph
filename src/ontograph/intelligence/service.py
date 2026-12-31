"""Unified read-only Phase 4C facade (`CodebaseIntelligenceService`).

Reuses Phase 1 snapshots/OGCSR/SQLite/FTS5, Phase 4B `InputProcessor`, and lazy
Phase 4A `InferenceEngine` (ONLY for genuine `bug_localization` requests — never
loads PyTorch or LightGBM for architecture, navigation, refactoring, or general tasks).
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ontograph.api import get_index_ready_meta, get_index_status
from ontograph.config import default_workspace_cache_dir
from ontograph.errors import OntoGraphError, SnapshotNotFoundError, WorkspaceSecurityError
from ontograph.graph.ontology import RelationFamily
from ontograph.inputs.contracts import DiagnosticInput, InputLimits, InputStatus
from ontograph.inputs.processor import InputProcessor
from ontograph.inputs.security import redact_production_text, sanitize_error_message
from ontograph.intelligence.architecture import build_codebase_context
from ontograph.intelligence.context import ContextExpansionStore, retrieve_task_context
from ontograph.intelligence.contracts import (
    ChangeImpactResult,
    CodebaseContext,
    DependencyTraceResult,
    EscalationReason,
    ExecutionRoute,
    ExpandedContextResult,
    RetrievalStage,
    RouteExecutionTrace,
    RouteRequest,
    RoutingDecision,
    SymbolLookupResult,
    TaskContextItem,
    TaskContextResult,
    TaskIntent,
)
from ontograph.intelligence.router import (
    _STRUCTURAL_ARCH_RE,
    AdaptiveOptimizationController,
    resolve_exact_structural_candidates,
    route_task,
)
from ontograph.intelligence.symbols import (
    analyze_change_impact_detailed,
    find_symbols_detailed,
    trace_dependencies_detailed,
)
from ontograph.snapshots import SnapshotHandle, pin_snapshot
from ontograph.workspace import WorkspaceJail


class CodebaseIntelligenceService:
    """Thread-safe read-only service providing general codebase & task-aware intelligence."""

    def __init__(
        self,
        *,
        input_limits: InputLimits | None = None,
        expansion_store: Any = None,
        expansion_ttl_s: float = 900.0,
        max_expansion_handles: int = 128,
        snapshot_opener: Callable[..., SnapshotHandle] | None = None,
        adaptive_routing: bool | None = None,
    ) -> None:
        self._input_processor = InputProcessor(limits=input_limits)
        self._expansions: Any = (
            expansion_store
            if expansion_store is not None
            else ContextExpansionStore(
                max_handles=max_expansion_handles,
                ttl_s=expansion_ttl_s,
            )
        )
        self._snapshot_opener = snapshot_opener
        self._adaptive = AdaptiveOptimizationController(enabled=adaptive_routing)
        self._route_traces: deque[dict[str, Any]] = deque(maxlen=64)
        self._bug_engine: Any = None
        self._bug_engine_key: tuple[Any, ...] | None = None
        self._lock = threading.Lock()

    @property
    def adaptive_controller(self) -> AdaptiveOptimizationController:
        return self._adaptive

    def _record_route_trace(self, trace: RouteExecutionTrace) -> None:
        with self._lock:
            self._route_traces.append(trace.to_safe_dict())

    def recent_route_diagnostics(self, limit: int = 16) -> list[dict[str, Any]]:
        """Return bounded, non-sensitive local routing traces (zero prompts/source/secrets)."""
        with self._lock:
            items = list(self._route_traces)
        return items[-max(1, int(limit)) :]

    def _validate_workspace(self, workspace: str | Path) -> Path:
        raw = str(workspace)
        if not raw or "\x00" in raw or "://" in raw:
            raise WorkspaceSecurityError("Invalid or remote workspace root forbidden")
        return WorkspaceJail(raw).root

    def _open_with_status(
        self,
        workspace: str | Path,
        *,
        cache_dir: str | Path | None = None,
        check_live: bool = False,
    ) -> tuple[SnapshotHandle, dict[str, Any]]:
        canon_ws = self._validate_workspace(workspace)
        cdir = Path(cache_dir) if cache_dir is not None else default_workspace_cache_dir(canon_ws)
        status = (
            get_index_status(canon_ws, cache_dir=cdir, check_live=True)
            if check_live
            else get_index_ready_meta(canon_ws, cache_dir=cdir)
        )
        if not status.get("ready"):
            raise SnapshotNotFoundError(
                f"Workspace index not ready for {canon_ws}: {status.get('reason', 'not_indexed')}"
            )
        if self._snapshot_opener is not None:
            snap = self._snapshot_opener(canon_ws, cache_dir=cdir)
        else:
            snap = pin_snapshot(canon_ws, cache_dir=cdir)
        return snap, status

    def _get_bug_engine(
        self,
        *,
        mode: str | None,
        model_root: Path | None,
        lightgbm_dir: Path | None,
        gnn_dir: Path | None,
        cpu_threads: int,
    ) -> Any:
        # Lazy import so non-bug tasks NEVER touch inference/lightgbm/torch modules.
        key = (
            str(model_root) if model_root else None,
            str(lightgbm_dir) if lightgbm_dir else None,
            str(gnn_dir) if gnn_dir else None,
            int(cpu_threads),
        )
        with self._lock:
            if self._bug_engine is not None and self._bug_engine_key == key:
                return self._bug_engine
            from ontograph.inference.config import InferenceConfig, RankingMode
            from ontograph.inference.engine import InferenceEngine

            cfg = InferenceConfig(
                default_mode=RankingMode(mode) if mode else RankingMode.AUTO,
                model_root=model_root,
                lightgbm_bundle_dir=lightgbm_dir,
                compact_gnn_bundle_dir=gnn_dir,
                cpu_threads=cpu_threads,
            )
            self._bug_engine = InferenceEngine(cfg)
            self._bug_engine_key = key
            return self._bug_engine

    def get_codebase_context(
        self,
        workspace: str | Path,
        *,
        cache_dir: str | Path | None = None,
        check_live: bool = False,
    ) -> CodebaseContext:
        """Return a bounded, evidence-backed repository architecture overview."""
        snap, status = self._open_with_status(
            workspace, cache_dir=cache_dir, check_live=check_live
        )
        try:
            return build_codebase_context(
                snap,
                workspace_id=str(status["workspace_id"]),
                freshness=str(status["freshness"]),
                dirty_count=int(status["dirty_count"]),
                degraded_reasons=tuple(str(x) for x in status.get("degraded_reasons", ())),
            )
        finally:
            snap.close()

    def find_symbol(
        self,
        workspace: str | Path,
        symbol: str,
        *,
        kind: str | None = None,
        path_hint: str | None = None,
        allow_partial: bool = True,
        limit: int = 25,
        cache_dir: str | Path | None = None,
        check_live: bool = False,
    ) -> SymbolLookupResult:
        """Find exact or partial symbol definitions with explicit ambiguity reporting."""
        snap, status = self._open_with_status(
            workspace, cache_dir=cache_dir, check_live=check_live
        )
        try:
            return find_symbols_detailed(
                snap,
                symbol,
                workspace_id=str(status["workspace_id"]),
                freshness=str(status["freshness"]),
                kind=kind,
                path_hint=path_hint,
                allow_partial=allow_partial,
                limit=limit,
            )
        finally:
            snap.close()

    def trace_dependencies(
        self,
        workspace: str | Path,
        symbol_or_path: str,
        *,
        direction: str = "both",
        relations: set[RelationFamily] | None = None,
        max_depth: int = 2,
        max_nodes: int = 128,
        max_edges: int = 256,
        per_node_fanout: int = 32,
        include_inferred: bool = True,
        deadline_ms: float = 1500.0,
        cache_dir: str | Path | None = None,
        check_live: bool = False,
    ) -> DependencyTraceResult:
        """Trace bounded, cycle-safe confirmed & inferred dependencies."""
        snap, status = self._open_with_status(
            workspace, cache_dir=cache_dir, check_live=check_live
        )
        try:
            dl = time.monotonic() + (max(1.0, float(deadline_ms)) / 1000.0)
            return trace_dependencies_detailed(
                snap,
                symbol_or_path,
                workspace_id=str(status["workspace_id"]),
                freshness=str(status["freshness"]),
                direction=direction,
                relations=relations,
                max_depth=max_depth,
                max_nodes=max_nodes,
                max_edges=max_edges,
                per_node_fanout=per_node_fanout,
                include_inferred=include_inferred,
                deadline_monotonic=dl,
            )
        finally:
            snap.close()

    def analyze_change_impact(
        self,
        workspace: str | Path,
        targets: list[str] | tuple[str, ...],
        *,
        max_depth: int = 2,
        max_nodes: int = 128,
        max_edges: int = 256,
        deadline_ms: float = 1500.0,
        cache_dir: str | Path | None = None,
        check_live: bool = False,
    ) -> ChangeImpactResult:
        """Analyze bounded incoming blast radius (dependents, routes, data models, tests)."""
        snap, status = self._open_with_status(
            workspace, cache_dir=cache_dir, check_live=check_live
        )
        try:
            dl = time.monotonic() + (max(1.0, float(deadline_ms)) / 1000.0)
            return analyze_change_impact_detailed(
                snap,
                list(targets),
                workspace_id=str(status["workspace_id"]),
                freshness=str(status["freshness"]),
                max_depth=max_depth,
                max_nodes=max_nodes,
                max_edges=max_edges,
                deadline_monotonic=dl,
            )
        finally:
            snap.close()

    def expand_context(
        self,
        workspace: str | Path,
        handle_token: str,
        *,
        principal_id: str | None = None,
        max_excerpt_lines: int = 40,
        cache_dir: str | Path | None = None,
    ) -> ExpandedContextResult:
        """Expand previously issued snapshot-bound handle without rescanning the repo."""
        snap, status = self._open_with_status(workspace, cache_dir=cache_dir, check_live=False)
        try:
            if hasattr(self._expansions, "expand"):
                return self._expansions.expand(  # type: ignore[no-any-return]
                    snap,
                    token=handle_token,
                    workspace_id=str(status["workspace_id"]),
                    principal_id=principal_id,
                    line_start=1,
                    line_end=max(1, min(80, int(max_excerpt_lines))),
                )
            return self._expansions.resolve_and_expand(  # type: ignore[no-any-return]
                snap,
                token=handle_token,
                workspace_id=str(status["workspace_id"]),
                max_excerpt_lines=max_excerpt_lines,
            )
        finally:
            snap.close()

    def get_task_context(
        self,
        workspace: str | Path,
        query: str = "",
        *,
        diagnostic_input: DiagnosticInput | None = None,
        intent_override: TaskIntent | str | None = None,
        use_graph: bool = True,
        use_bug_ranker: bool = True,
        bug_mode: str | None = None,
        model_root: Path | None = None,
        lightgbm_dir: Path | None = None,
        gnn_dir: Path | None = None,
        cpu_threads: int = 2,
        include_excerpts: bool = False,
        force: bool = False,
        principal_id: str | None = None,
        session_scope: str = "",
        limit: int = 10,
        deadline_ms: float = 1500.0,
        cache_dir: str | Path | None = None,
        check_live: bool = False,
        cancel_event: threading.Event | None = None,
        allow_exact_shortcut: bool = True,
    ) -> TaskContextResult:
        """Route a task via Phase 4B inputs and return bounded, evidence-backed context."""
        t0 = time.perf_counter()
        if cancel_event is not None and cancel_event.is_set():
            return TaskContextResult(
                workspace_id="",
                snapshot_id="",
                generation=0,
                freshness="unknown",
                dirty_count=0,
                routing=RoutingDecision(
                    intent=TaskIntent.UNKNOWN,
                    explicit_override=False,
                    is_ambiguous=False,
                    mixed_intents=(),
                    route_target="task_context",
                    rationale="cancelled_before_execution",
                ),
                items=(),
                related_tests=(),
                related_configs=(),
                dependencies_summary={},
                uncertainties=("request_cancelled",),
                coverage_limitations=(),
                status="CANCELLED",
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )

        try:
            canon_ws = self._validate_workspace(workspace)
        except WorkspaceSecurityError as exc:
            return TaskContextResult(
                workspace_id="",
                snapshot_id="",
                generation=0,
                freshness="unknown",
                dirty_count=0,
                routing=RoutingDecision(
                    intent=TaskIntent.UNKNOWN,
                    explicit_override=False,
                    is_ambiguous=False,
                    mixed_intents=(),
                    route_target="task_context",
                    rationale="invalid_workspace",
                ),
                items=(),
                related_tests=(),
                related_configs=(),
                dependencies_summary={},
                uncertainties=(sanitize_error_message(str(exc)),),
                coverage_limitations=(),
                status="INVALID_INPUT",
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )

        dl = time.monotonic() + (max(1.0, float(deadline_ms)) / 1000.0)
        d_inp = (
            diagnostic_input
            if diagnostic_input is not None
            else DiagnosticInput(query=query, deadline_ms=deadline_ms, limit=limit)
        )
        processed = self._input_processor.process(
            d_inp, workspace_root=canon_ws, deadline_monotonic=dl
        )
        if processed.status == InputStatus.REJECTED:
            return TaskContextResult(
                workspace_id="",
                snapshot_id="",
                generation=0,
                freshness="unknown",
                dirty_count=0,
                routing=RoutingDecision(
                    intent=TaskIntent.UNKNOWN,
                    explicit_override=False,
                    is_ambiguous=False,
                    mixed_intents=(),
                    route_target="task_context",
                    rationale="input_rejected",
                ),
                items=(),
                related_tests=(),
                related_configs=(),
                dependencies_summary={},
                uncertainties=processed.warnings,
                coverage_limitations=(),
                degraded_reasons=processed.warnings,
                input_summary=processed.to_compact_summary(),
                status="INVALID_INPUT",
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )

        try:
            routing = route_task(processed, intent_override=intent_override)
        except ValueError as exc:
            raise OntoGraphError(f"Invalid intent_override: {exc}") from exc

        route_req = RouteRequest(
            query=processed.normalized_query,
            tool_name="get_task_context",
            explicit_paths=processed.user_assertions.explicit_paths,
            explicit_symbols=processed.user_assertions.explicit_symbols,
            explicit_routes=processed.user_assertions.explicit_routes,
            log=d_inp.log,
            stack=d_inp.stack,
            log_path=d_inp.log_path,
            mode_override=bug_mode,
            intent_override=intent_override,
            deadline_ms=deadline_ms,
            deadline_monotonic=dl,
            use_graph=use_graph,
            processed=processed,
        )
        adaptive_dec = self._adaptive.decide(route_req)
        exec_state = self._adaptive.begin_execution(adaptive_dec, cancel_event=cancel_event)
        exec_state.cached_processed = processed
        exec_state.mark_stage(RetrievalStage.INPUT_PROCESSING, 0.0)

        # Native passthrough for non-code/trivial queries when adaptive routing is enabled.
        if (
            self._adaptive.enabled
            and adaptive_dec.route == ExecutionRoute.NATIVE_PASSTHROUGH
            and intent_override is None
            and not d_inp.paths
            and not d_inp.symbols
            and not d_inp.routes
        ):
            snap_p, status_p = self._open_with_status(
                canon_ws, cache_dir=cache_dir, check_live=check_live
            )
            try:
                ws_id_p = str(status_p["workspace_id"])
                snap_id_p = snap_p.snapshot_id
                gen_p = snap_p.generation
                fresh_p = str(status_p["freshness"])
                dirty_p = int(status_p["dirty_count"])
            finally:
                snap_p.close()
            note = adaptive_dec.passthrough_message or "native_passthrough_no_retrieval_needed"
            res_pt = TaskContextResult(
                workspace_id=ws_id_p,
                snapshot_id=snap_id_p,
                generation=gen_p,
                freshness=fresh_p,
                dirty_count=dirty_p,
                routing=routing,
                items=(),
                related_tests=(),
                related_configs=(),
                dependencies_summary={"graph_enabled": False, "seed_files": 0, "expanded": 0},
                uncertainties=(note,),
                coverage_limitations=(),
                input_summary=processed.to_compact_summary(),
                retrieval_mode="native_passthrough",
                status="NO_MATCH",
                truncated=False,
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
            self._record_route_trace(
                self._adaptive.build_trace(
                    exec_state,
                    candidate_count=0,
                    final_ranker="none",
                    budget_selected="minimal",
                )
            )
            return res_pt

        # Route genuine bug-localization requests through Phase 4A lazy inference.
        if routing.route_target == "bug_ranker" and use_bug_ranker:
            try:
                eng = self._get_bug_engine(
                    mode=bug_mode,
                    model_root=model_root,
                    lightgbm_dir=lightgbm_dir,
                    gnn_dir=gnn_dir,
                    cpu_threads=cpu_threads,
                )
                loc = eng.locate_input(
                    canon_ws,
                    d_inp,
                    mode=bug_mode,
                    cache_dir=cache_dir,
                    route_plan=adaptive_dec,
                    exec_state=exec_state,
                    pre_processed=processed,
                    cancel_event=cancel_event,
                    deadline_monotonic=dl,
                )
            except SnapshotNotFoundError as exc:
                raise exc
            items: list[TaskContextItem] = []
            handles = []
            for c in loc.candidates:
                if hasattr(self._expansions, "expand"):
                    h = self._expansions.register(
                        workspace_id=loc.workspace_id,
                        generation=loc.generation,
                        snapshot_id=loc.snapshot_id,
                        target_kind="file_detail",
                        target_key=c.path,
                        label=f"Details for {c.path}",
                        principal_id=principal_id,
                    )
                else:
                    h = self._expansions.register(
                        workspace_id=loc.workspace_id,
                        generation=loc.generation,
                        snapshot_id=loc.snapshot_id,
                        target_kind="file_detail",
                        target_key=c.path,
                        label=f"Details for {c.path}",
                    )
                handles.append(h)
                items.append(
                    TaskContextItem(
                        rank=c.rank,
                        path=c.path,
                        language="unknown",
                        role="bug_candidate",
                        score=round(c.score, 4),
                        reasons=tuple(
                            [f"bug_ranker:{loc.ranking.actual_ranker}", *c.channels]
                        ),
                        symbols=(),
                        graph_evidence=(),
                        source_excerpt=None,
                        excerpt_redacted=False,
                        hub_dampened=False,
                        expansion_token=h.token,
                    )
                )
            self._record_route_trace(
                self._adaptive.build_trace(
                    exec_state,
                    candidate_count=len(items),
                    final_ranker=loc.ranking.actual_ranker,
                    fallback_reason=loc.ranking.fallback_reason,
                    truncated=loc.total_pool_size > len(items),
                )
            )
            return TaskContextResult(
                workspace_id=loc.workspace_id,
                snapshot_id=loc.snapshot_id,
                generation=loc.generation,
                freshness="verified",
                dirty_count=0,
                routing=routing,
                items=tuple(items),
                related_tests=(),
                related_configs=(),
                dependencies_summary={
                    "graph_enabled": True,
                    "projected_nodes": loc.projected_nodes,
                    "projected_edges": loc.projected_edges,
                    "pool_size": loc.total_pool_size,
                },
                uncertainties=() if items else ("no_matching_bug_candidates",),
                coverage_limitations=loc.degraded_reasons,
                expansion_handles=tuple(handles),
                bug_ranking_meta=asdict(loc.ranking),
                degraded_reasons=loc.degraded_reasons,
                input_summary=loc.input_summary,
                retrieval_mode="bug_ranker",
                status=loc.retrieval_status,
                truncated=loc.total_pool_size > len(items),
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )

        # General development tasks: zero PyTorch / zero LightGBM / zero learned bug rankers!
        snap, status = self._open_with_status(
            canon_ws, cache_dir=cache_dir, check_live=check_live
        )
        try:
            ws_id_s = str(status["workspace_id"])
            fresh_s = str(status["freshness"])
            dirty_s = int(status["dirty_count"])
            deg_s = tuple(str(x) for x in status.get("degraded_reasons", ()))

            # Broad architecture overview uses structural repo map directly (C.6).
            if (
                self._adaptive.enabled
                and adaptive_dec.route == ExecutionRoute.STRUCTURAL_CONTEXT
                and (
                    adaptive_dec.reason_code == "architecture_overview_structural"
                    or (
                        adaptive_dec.task_intent == TaskIntent.ARCHITECTURE_UNDERSTANDING
                        and bool(_STRUCTURAL_ARCH_RE.search(d_inp.query))
                    )
                )
                and not d_inp.paths
                and not d_inp.symbols
                and not d_inp.routes
                and not adaptive_dec.evidence.inline_paths
                and not adaptive_dec.evidence.inline_symbols
            ):
                t_map = time.perf_counter()
                from ontograph.graph.lifted import rank_lifted_repo_map
                from ontograph.intelligence.context import _infer_file_role, _register_handle

                map_entries = rank_lifted_repo_map(snap, max_files=max(1, min(20, int(limit))))
                exec_state.mark_stage(
                    RetrievalStage.STRUCTURAL_MAP, (time.perf_counter() - t_map) * 1000.0
                )
                if map_entries:
                    arch_items: list[TaskContextItem] = []
                    arch_handles = []
                    for rk_i, me in enumerate(map_entries[:limit], start=1):
                        h_a = _register_handle(
                            self._expansions,
                            workspace_id=ws_id_s,
                            generation=snap.generation,
                            snapshot_id=snap.snapshot_id,
                            target_kind="file_detail",
                            target_key=me.path,
                            label=f"Details for {me.path}",
                            principal_id=principal_id,
                        )
                        arch_handles.append(h_a)
                        arch_items.append(
                            TaskContextItem(
                                rank=rk_i,
                                path=me.path,
                                language=me.language,
                                role=_infer_file_role(me.path, me.language),
                                score=round(float(me.rank_score), 4),
                                reasons=(
                                    f"structural_repo_map(in={me.in_degree},out={me.out_degree})",
                                ),
                                symbols=tuple(
                                    {"short_name": s, "qualname": s} for s in me.symbols[:4]
                                ),
                                graph_evidence=(),
                                expansion_token=h_a.token,
                            )
                        )
                    self._record_route_trace(
                        self._adaptive.build_trace(
                            exec_state,
                            candidate_count=len(arch_items),
                            final_ranker="none",
                        )
                    )
                    return TaskContextResult(
                        workspace_id=ws_id_s,
                        snapshot_id=snap.snapshot_id,
                        generation=snap.generation,
                        freshness=fresh_s,
                        dirty_count=dirty_s,
                        routing=routing,
                        items=tuple(arch_items),
                        related_tests=(),
                        related_configs=(),
                        dependencies_summary={
                            "graph_enabled": use_graph,
                            "structural_map_files": len(arch_items),
                        },
                        uncertainties=(),
                        coverage_limitations=deg_s,
                        expansion_handles=tuple(arch_handles),
                        bug_ranking_meta=None,
                        degraded_reasons=deg_s,
                        input_summary=processed.to_compact_summary(),
                        retrieval_mode="structural_map",
                        status="OK",
                        truncated=False,
                        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    )

            # Fast exact structural path for explicit/unambiguous symbol/path lookups (C.3).
            if (
                allow_exact_shortcut
                and self._adaptive.enabled
                and adaptive_dec.route == ExecutionRoute.EXACT_STRUCTURAL
                and not include_excerpts
            ):
                t_ex = time.perf_counter()
                ex_res = resolve_exact_structural_candidates(
                    snap, adaptive_dec, check_live=check_live
                )
                exec_state.cached_exact = ex_res
                exec_state.mark_stage(
                    RetrievalStage.EXACT_RESOLUTION, (time.perf_counter() - t_ex) * 1000.0
                )
                has_disambig_query = bool(
                    ex_res.ambiguous
                    and d_inp.query.strip()
                    and len(d_inp.query.split()) >= 2
                )
                if (
                    ex_res.matches
                    and not ex_res.missing_on_disk_paths
                    and not ex_res.stale_paths
                    and not has_disambig_query
                ):
                    from ontograph.intelligence.context import _infer_file_role, _register_handle

                    ex_items: list[TaskContextItem] = []
                    ex_handles = []
                    ex_fam_id = (
                        self._expansions.new_family_id()
                        if hasattr(self._expansions, "new_family_id")
                        else None
                    )
                    seen_p: set[str] = set()
                    for m in ex_res.matches:
                        if m.path in seen_p:
                            continue
                        seen_p.add(m.path)
                        rk_i = len(ex_items) + 1
                        h_e = _register_handle(
                            self._expansions,
                            workspace_id=ws_id_s,
                            generation=snap.generation,
                            snapshot_id=snap.snapshot_id,
                            target_kind="file_detail",
                            target_key=m.path,
                            label=f"Details for {m.path}",
                            principal_id=principal_id,
                            family_id=ex_fam_id,
                        )
                        ex_handles.append(h_e)
                        syms_here = tuple(
                            {
                                "short_name": mm.qualname or mm.anchor_text,
                                "qualname": mm.qualname or mm.anchor_text,
                                "line_start": mm.line_start or 1,
                                "line_end": mm.line_end or (mm.line_start or 1),
                            }
                            for mm in ex_res.matches
                            if mm.path == m.path and mm.qualname
                        )[:4]
                        ex_items.append(
                            TaskContextItem(
                                rank=rk_i,
                                path=m.path,
                                language=m.language,
                                role=_infer_file_role(m.path, m.language),
                                score=1.0,
                                reasons=(f"exact_{m.match_kind}",),
                                symbols=syms_here,
                                graph_evidence=(),
                                expansion_token=h_e.token,
                            )
                        )
                        if len(ex_items) >= limit:
                            break
                    self._record_route_trace(
                        self._adaptive.build_trace(
                            exec_state,
                            candidate_count=len(ex_items),
                            final_ranker="none",
                        )
                    )
                    return TaskContextResult(
                        workspace_id=ws_id_s,
                        snapshot_id=snap.snapshot_id,
                        generation=snap.generation,
                        freshness=fresh_s,
                        dirty_count=dirty_s,
                        routing=routing,
                        items=tuple(ex_items),
                        related_tests=(),
                        related_configs=(),
                        dependencies_summary={
                            "graph_enabled": False,
                            "exact_matches": len(ex_res.matches),
                        },
                        uncertainties=ex_res.notes,
                        coverage_limitations=deg_s,
                        expansion_handles=tuple(ex_handles),
                        bug_ranking_meta=None,
                        degraded_reasons=deg_s,
                        input_summary=processed.to_compact_summary(),
                        retrieval_mode="exact_structural",
                        status="OK",
                        truncated=len(seen_p) > limit,
                        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    )
                # Escalate cleanly to structural_context if missing, stale, or ambiguous+context.
                esc_r = (
                    EscalationReason.STALE_INDEX_OR_FILE
                    if (ex_res.missing_on_disk_paths or ex_res.stale_paths)
                    else (
                        EscalationReason.AMBIGUOUS_SYMBOL
                        if ex_res.ambiguous
                        else EscalationReason.MISSING_FILE_OR_SYMBOL
                    )
                )
                self._adaptive.escalate(exec_state, esc_r, prefer_bug_hybrid=False)

            t_tc = time.perf_counter()
            res = retrieve_task_context(
                snap,
                processed,
                routing,
                self._expansions,
                workspace_id=ws_id_s,
                freshness=fresh_s,
                dirty_count=dirty_s,
                limit=limit,
                use_graph=use_graph,
                include_excerpts=include_excerpts,
                force=force,
                principal_id=principal_id,
                session_scope=session_scope,
                degraded_reasons=deg_s,
                deadline_monotonic=dl,
            )
            exec_state.mark_stage(
                RetrievalStage.LEXICAL_BM25, (time.perf_counter() - t_tc) * 1000.0
            )
            if use_graph:
                exec_state.mark_stage(RetrievalStage.DEPENDENCY_GRAPH, 0.0)
            self._record_route_trace(
                self._adaptive.build_trace(
                    exec_state,
                    candidate_count=len(res.items),
                    final_ranker="none",
                    truncated=res.truncated,
                )
            )
            if include_excerpts:
                return res
            _ = redact_production_text
            return res
        finally:
            snap.close()


__all__ = ["CodebaseIntelligenceService"]
