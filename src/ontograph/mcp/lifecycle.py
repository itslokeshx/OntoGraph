"""Application lifecycle, concurrency bounds, rate limiting, and expansion state."""

from __future__ import annotations

import contextlib
import logging
import sys
import threading
import time
from collections import OrderedDict, deque
from pathlib import Path
from typing import TYPE_CHECKING, Any

import anyio

from ontograph.config import default_workspace_cache_dir, workspace_id_for
from ontograph.context_packing.budget import BudgetPolicy, resolve_budget_policy
from ontograph.errors import SnapshotNotFoundError
from ontograph.mcp.auth import WorkspaceAuthorizer
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.observability import ServerMetrics, configure_mcp_logger

if TYPE_CHECKING:
    from ontograph.context_packing.expansion import BudgetedExpansionStore
    from ontograph.graph.reader import GraphReader
    from ontograph.index.lifecycle import WorkspaceLifecycleManager
    from ontograph.inputs.processor import InputProcessor
    from ontograph.intelligence.contracts import CodebaseContext, RouteExecutionTrace
    from ontograph.intelligence.router import AdaptiveOptimizationController
    from ontograph.intelligence.service import CodebaseIntelligenceService
    from ontograph.intelligence.session_ledger import SharedSessionLedger
    from ontograph.mcp.roi import WorkspaceROILedger
    from ontograph.snapshots import SnapshotHandle


class SlidingWindowRateLimiter:
    """Thread-safe bounded in-memory sliding-window rate limiter for HTTP requests."""

    def __init__(self, *, max_per_minute: int, max_keys: int = 256) -> None:
        self._limit = max(1, int(max_per_minute))
        self._max_keys = max(16, int(max_keys))
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            q = self._buckets.get(key)
            if q is None:
                if len(self._buckets) >= self._max_keys:
                    oldest_key = next(iter(self._buckets))
                    del self._buckets[oldest_key]
                q = deque()
                self._buckets[key] = q
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self._limit:
                return False
            q.append(now)
            return True


class MCPAppState:
    """Long-lived read-only application state shared across STDIO & Streamable HTTP transports.

    ML rankers (`lightgbm`, `torch`) remain lazily unloaded until `locate_bug` actually runs.
    """

    def __init__(self, config: MCPServerConfig, *, logger: logging.Logger | None = None) -> None:
        self.config = config
        self.logger = logger or configure_mcp_logger(log_file=config.log_file)
        self.authorizer = WorkspaceAuthorizer(config.workspace)
        self.workspace_id: str = workspace_id_for(self.authorizer.root)
        self.cache_dir: Path = (
            config.cache_dir
            if config.cache_dir is not None
            else default_workspace_cache_dir(self.authorizer.root)
        )
        self._input_processor: InputProcessor | None = None
        self._expansions: BudgetedExpansionStore | None = None
        self._intelligence: CodebaseIntelligenceService | None = None
        self._adaptive_controller: AdaptiveOptimizationController | None = None
        self._lifecycle: WorkspaceLifecycleManager | None = None
        self._roi: WorkspaceROILedger | None = None
        self._session_ledger: SharedSessionLedger | None = None
        self._lazy_lock = threading.RLock()
        self._route_traces_lock = threading.Lock()
        self._route_traces: deque[dict[str, Any]] = deque(maxlen=64)
        self._last_active_ranker: str | None = None
        self._graph_cache_lock = threading.Lock()
        self._cached_graph_key: tuple[int, str, str] | None = None
        self._cached_graph: GraphReader | None = None
        self._cached_graph_lease: tuple[Path, Any] | None = None
        self._context_cache_lock = threading.Lock()
        self._context_cache: OrderedDict[tuple[str, int, str, str, int], CodebaseContext] = (
            OrderedDict()
        )
        self._session_pins_lock = threading.Lock()
        self._session_pinned_gen: OrderedDict[str, tuple[int, str]] = OrderedDict()
        self.metrics = ServerMetrics()
        self.rate_limiter = SlidingWindowRateLimiter(max_per_minute=config.rate_limit_per_minute)
        self.initial_wait_lock = anyio.Lock()
        self._concurrency: anyio.Semaphore | None = None
        self._thread_limiter: anyio.CapacityLimiter | None = None
        self._worker_lock = threading.Lock()
        self._active_workers = 0
        self._bug_engine: Any = None
        self._bug_engine_lock = threading.Lock()
        self._prewarm_lock = threading.Lock()
        self._prewarm_started = False
        self._closed = False
        if not config.dynamic_workspace and (config.auto_index or config.live_sync):
            self.lifecycle.ensure_started(force_reconcile=config.live_sync)

    @property
    def input_processor(self) -> InputProcessor:
        if self._input_processor is None:
            with self._lazy_lock:
                if self._input_processor is None:
                    from ontograph.inputs.contracts import InputLimits
                    from ontograph.inputs.processor import InputProcessor

                    self._input_processor = InputProcessor(
                        limits=InputLimits(
                            max_inline_log_bytes=self.config.effective_inline_log_max_bytes
                        )
                    )
        return self._input_processor

    @input_processor.setter
    def input_processor(self, value: InputProcessor) -> None:
        with self._lazy_lock:
            self._input_processor = value

    @property
    def expansions(self) -> BudgetedExpansionStore:
        if self._expansions is None:
            with self._lazy_lock:
                if self._expansions is None:
                    from ontograph.context_packing.expansion import BudgetedExpansionStore

                    self._expansions = BudgetedExpansionStore(
                        max_handles=self.config.max_expansion_handles,
                        ttl_s=self.config.expansion_ttl_s,
                    )
        return self._expansions

    @expansions.setter
    def expansions(self, value: BudgetedExpansionStore) -> None:
        with self._lazy_lock:
            self._expansions = value

    @property
    def intelligence(self) -> CodebaseIntelligenceService:
        if self._intelligence is None:
            with self._lazy_lock:
                if self._intelligence is None:
                    from ontograph.intelligence.service import CodebaseIntelligenceService

                    self._intelligence = CodebaseIntelligenceService(
                        expansion_store=self.expansions,
                        expansion_ttl_s=self.config.expansion_ttl_s,
                        max_expansion_handles=self.config.max_expansion_handles,
                        snapshot_opener=self._open_cached_snapshot,
                        adaptive_routing=self.config.adaptive_routing,
                    )
        return self._intelligence

    @intelligence.setter
    def intelligence(self, value: CodebaseIntelligenceService) -> None:
        with self._lazy_lock:
            self._intelligence = value

    @property
    def adaptive_controller(self) -> AdaptiveOptimizationController:
        if self._adaptive_controller is None:
            with self._lazy_lock:
                if self._adaptive_controller is None:
                    from ontograph.intelligence.router import AdaptiveOptimizationController

                    self._adaptive_controller = AdaptiveOptimizationController(
                        enabled=self.config.adaptive_routing
                    )
        return self._adaptive_controller

    def record_active_ranker(self, ranker: str | None) -> None:
        if ranker:
            with self._bug_engine_lock:
                self._last_active_ranker = ranker

    @property
    def last_active_ranker(self) -> str | None:
        with self._bug_engine_lock:
            if self._bug_engine is not None and self._bug_engine.active_ranker is not None:
                return str(self._bug_engine.active_ranker)
            return self._last_active_ranker

    def record_route_trace(self, trace: RouteExecutionTrace) -> None:
        safe = trace.to_safe_dict()
        with self._route_traces_lock:
            self._route_traces.append(safe)
        self.metrics.record_route(
            trace.final_route.value,
            escalations=len(trace.escalations),
            used_gnn=("gnn_ranking" in trace.stages_executed),
            used_semantic=("semantic_retrieval" in trace.stages_executed),
        )

    def recent_route_diagnostics(self, limit: int = 16) -> list[dict[str, Any]]:
        """Return bounded, non-sensitive local routing traces (zero prompts/source/secrets)."""
        with self._route_traces_lock:
            items = list(self._route_traces)
        return items[-max(1, int(limit)) :]

    @property
    def lifecycle(self) -> WorkspaceLifecycleManager:
        if self._lifecycle is None:
            with self._lazy_lock:
                if self._lifecycle is None:
                    from ontograph.index.lifecycle import (
                        LifecycleConfig,
                        WorkspaceLifecycleManager,
                    )

                    self._lifecycle = WorkspaceLifecycleManager(
                        self.authorizer.root,
                        cache_dir=self.cache_dir,
                        config=LifecycleConfig(
                            auto_first_index=self.config.auto_index,
                            live_sync=self.config.live_sync,
                            max_concurrent_jobs=self.config.max_concurrent_index_jobs,
                            debounce_ms=self.config.index_debounce_ms,
                            max_queue_size=self.config.index_max_queue_size,
                            max_cache_bytes=self.config.max_cache_bytes,
                        ),
                    )
        return self._lifecycle

    @lifecycle.setter
    def lifecycle(self, value: WorkspaceLifecycleManager) -> None:
        with self._lazy_lock:
            self._lifecycle = value

    @property
    def roi(self) -> WorkspaceROILedger:
        if self._roi is None:
            with self._lazy_lock:
                if self._roi is None:
                    from ontograph.mcp.roi import WorkspaceROILedger

                    self._roi = WorkspaceROILedger(self.cache_dir)
        return self._roi

    @property
    def session_ledger(self) -> SharedSessionLedger:
        if self._session_ledger is None:
            with self._lazy_lock:
                if self._session_ledger is None:
                    from ontograph.intelligence.session_ledger import SharedSessionLedger

                    self._session_ledger = SharedSessionLedger(self.cache_dir)
        return self._session_ledger

    def start_prewarm(self) -> None:
        """Pre-warm read-only Snapshot + NumPy compact_gnn weights on a daemon thread."""
        if self.config.dynamic_workspace or self._closed:
            return
        with self._prewarm_lock:
            if self._prewarm_started:
                return
            self._prewarm_started = True
        threading.Thread(
            target=self._prewarm_worker,
            name=f"ontograph-prewarm-{self.workspace_id[:8]}",
            daemon=True,
        ).start()

    def _prewarm_worker(self) -> None:
        if self._closed:
            return
        with contextlib.suppress(Exception):
            snap, _st = self.open_snapshot(check_live=False)
            snap.close()
        if self._closed:
            return
        # Under adaptive routing in `auto` mode, keep GNN lazily unloaded until needed.
        if self.config.default_bug_mode == "graph" or (
            not self.config.adaptive_routing and self.config.default_bug_mode == "auto"
        ):
            with contextlib.suppress(Exception):
                from ontograph.inference.gnn_ranker import resolve_gnn_backend

                if resolve_gnn_backend() == "numpy":
                    eng = self.get_bug_engine()
                    eng.prewarm_numpy_gnn()

    def get_semaphore(self) -> anyio.Semaphore:
        if self._concurrency is None:
            self._concurrency = anyio.Semaphore(self.config.max_concurrent_requests)
        return self._concurrency

    def get_thread_limiter(self) -> anyio.CapacityLimiter:
        if self._thread_limiter is None:
            self._thread_limiter = anyio.CapacityLimiter(
                max(1, int(self.config.max_concurrent_requests))
            )
        return self._thread_limiter

    def worker_started(self) -> None:
        with self._worker_lock:
            self._active_workers += 1

    def worker_finished(self) -> None:
        with self._worker_lock:
            self._active_workers = max(0, self._active_workers - 1)

    @property
    def active_workers(self) -> int:
        with self._worker_lock:
            return self._active_workers

    def budget_policy(self, requested: str | int | None) -> BudgetPolicy:
        target = requested if requested is not None else self.config.default_budget
        return resolve_budget_policy(target)

    def index_status(self, *, check_live: bool = False) -> dict[str, Any]:
        from ontograph.api import get_index_status

        return get_index_status(
            self.authorizer.root,
            cache_dir=self.cache_dir,
            check_live=check_live,
        )

    def _get_cached_graph(
        self,
        cache_dir: Path,
        generation: int,
        manifest_sha: str,
        graph_dir: Path,
        validate_checksums: bool,
    ) -> GraphReader:
        """Cache the immutable mmap OGCSR v1 GraphReader pinned by a reader lease."""
        from ontograph.graph.reader import GraphReader
        from ontograph.snapshots import _acquire_generation_lease, _release_generation_lease

        key = (generation, manifest_sha, str(graph_dir))
        with self._graph_cache_lock:
            if self._cached_graph is not None and self._cached_graph_key == key:
                return self._cached_graph
            lease = _acquire_generation_lease(cache_dir, generation)
            try:
                reader = GraphReader(graph_dir, validate_checksums=validate_checksums)
            except Exception:
                _release_generation_lease(*lease)
                raise
            old_lease = self._cached_graph_lease
            self._cached_graph_key = key
            self._cached_graph = reader
            self._cached_graph_lease = lease
        if old_lease is not None:
            _release_generation_lease(*old_lease)
        return reader

    def _open_cached_snapshot(
        self, workspace: str | Path, *, cache_dir: Path | None = None
    ) -> SnapshotHandle:
        from ontograph.snapshots import pin_snapshot

        return pin_snapshot(
            workspace,
            cache_dir=cache_dir,
            validate_checksums=True,
            cached_graph_provider=self._get_cached_graph,
        )

    def get_codebase_context_cached(self, *, check_live: bool = False) -> CodebaseContext:
        """Return snapshot-keyed cached `CodebaseContext` (invalidated on gen/freshness change)."""
        snap, status = self.open_snapshot(check_live=check_live)
        try:
            key = (
                str(status["workspace_id"]),
                snap.generation,
                snap.snapshot_id,
                str(status["freshness"]),
                int(status["dirty_count"]),
            )
            with self._context_cache_lock:
                cached = self._context_cache.get(key)
                if cached is not None:
                    self._context_cache.move_to_end(key)
                    return cached
            from ontograph.intelligence.architecture import build_codebase_context

            ctx = build_codebase_context(
                snap,
                workspace_id=key[0],
                freshness=key[3],
                dirty_count=key[4],
                degraded_reasons=tuple(str(x) for x in status.get("degraded_reasons", ())),
            )
            with self._context_cache_lock:
                while len(self._context_cache) >= 2:
                    self._context_cache.popitem(last=False)
                self._context_cache[key] = ctx
            return ctx
        finally:
            snap.close()

    def pin_session_generation(
        self, session_scope: str, *, generation: int, snapshot_id: str
    ) -> None:
        if not session_scope or generation <= 0:
            return
        with self._session_pins_lock:
            self._session_pinned_gen[session_scope] = (generation, snapshot_id)
            self._session_pinned_gen.move_to_end(session_scope)
            while len(self._session_pinned_gen) > 64:
                self._session_pinned_gen.popitem(last=False)

    def get_pinned_session_generation(self, session_scope: str) -> tuple[int, str] | None:
        if not session_scope:
            return None
        with self._session_pins_lock:
            return self._session_pinned_gen.get(session_scope)

    def open_snapshot(
        self,
        *,
        check_live: bool = False,
        session_scope: str = "",
        refresh_pin: bool = False,
    ) -> tuple[SnapshotHandle, dict[str, Any]]:
        from ontograph.api import get_index_ready_meta
        from ontograph.snapshots import pin_snapshot

        status = (
            self.index_status(check_live=True)
            if check_live
            else get_index_ready_meta(self.authorizer.root, cache_dir=self.cache_dir)
        )
        if not status.get("ready"):
            lc = self.lifecycle.status()
            lc_state = str(lc.get("state", "NOT_INDEXED"))
            hint = "Check get_index_status for progress."
            raise SnapshotNotFoundError(
                f"Workspace index not ready (state={lc_state}, "
                f"processed={lc.get('files_processed', 0)}/"
                f"{lc.get('files_discovered', 0)}). {hint}"
            )
        if session_scope and not check_live and not refresh_pin:
            pinned = self.get_pinned_session_generation(session_scope)
            if pinned is not None:
                p_gen, _p_snap = pinned
                try:
                    snap_p = pin_snapshot(
                        self.authorizer.root,
                        cache_dir=self.cache_dir,
                        generation=p_gen,
                        validate_checksums=True,
                        cached_graph_provider=self._get_cached_graph,
                    )
                    return snap_p, status
                except Exception:
                    pass
        snap = self._open_cached_snapshot(self.authorizer.root, cache_dir=self.cache_dir)
        if session_scope:
            self.pin_session_generation(
                session_scope, generation=snap.generation, snapshot_id=snap.snapshot_id
            )
        return snap, status

    def get_bug_engine(self) -> Any:
        """Lazy initializer for Phase 4A `InferenceEngine` — never called for non-bug tools."""
        with self._bug_engine_lock:
            if self._bug_engine is not None:
                return self._bug_engine
            from ontograph.inference.config import InferenceConfig, RankingMode
            from ontograph.inference.engine import InferenceEngine

            cfg = InferenceConfig(
                default_mode=RankingMode(self.config.default_bug_mode),
                model_root=self.config.model_root,
                lightgbm_bundle_dir=self.config.lightgbm_dir,
                compact_gnn_bundle_dir=self.config.gnn_dir,
                cpu_threads=self.config.cpu_threads,
                adaptive_routing=self.config.adaptive_routing,
            )
            self._bug_engine = InferenceEngine(
                cfg, cached_graph_provider=self._get_cached_graph
            )
            return self._bug_engine

    def register_handles(
        self,
        *,
        workspace_id: str,
        generation: int,
        snapshot_id: str,
        principal_id: str | None,
        entries: list[tuple[str, str, str, dict[str, Any] | None]],
        family_id: str | None = None,
    ) -> list[str]:
        tokens: list[str] = []
        for kind, key, label, meta in entries[:8]:
            try:
                h = self.expansions.register(
                    workspace_id=workspace_id,
                    generation=generation,
                    snapshot_id=snapshot_id,
                    target_kind=kind,
                    target_key=key,
                    label=label,
                    principal_id=principal_id,
                    meta=meta,
                    family_id=family_id,
                )
                tokens.append(h.token)
            except ValueError:
                continue
        return tokens

    def health_snapshot(self) -> dict[str, Any]:
        """Non-sensitive readiness and capability snapshot (zero secrets/source/host paths)."""
        try:
            st = self.index_status(check_live=False)
            ready = bool(st.get("ready", False))
            freshness = str(st.get("freshness", "unknown"))
        except Exception:
            ready = False
            freshness = "error"
        ms = self.metrics.snapshot()
        return {
            "ok": True,
            "ready": ready,
            "freshness": freshness,
            "transport": self.config.transport,
            "auth_enabled": self.config.has_auth,
            "default_budget": self.config.default_budget,
            "default_bug_mode": self.config.default_bug_mode,
            "adaptive_routing": self.config.adaptive_routing,
            "torch_loaded": "torch" in sys.modules,
            "lightgbm_loaded": "lightgbm" in sys.modules,
            "requests_total": ms.requests_total,
            "requests_active": ms.requests_active,
            "errors_total": ms.errors_total,
            "timeouts_total": ms.timeouts_total,
            "degraded_fallbacks": ms.degraded_fallbacks,
        }

    def close(self) -> None:
        self._closed = True
        if self._lifecycle is not None:
            self._lifecycle.close()
        self._bug_engine = None
        with self._graph_cache_lock:
            old_lease = self._cached_graph_lease
            self._cached_graph = None
            self._cached_graph_key = None
            self._cached_graph_lease = None
        with self._context_cache_lock:
            self._context_cache.clear()
        if old_lease is not None:
            from ontograph.snapshots import _release_generation_lease

            _release_generation_lease(*old_lease)


__all__ = ["MCPAppState", "SlidingWindowRateLimiter"]
