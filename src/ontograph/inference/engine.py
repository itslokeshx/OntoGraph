"""Unified Phase 4A production inference engine with explicit fallback and health reporting."""

from __future__ import annotations

import importlib.util
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.errors import WorkspaceSecurityError
from ontograph.graph.ontology import ONTOLOGY_SCHEMA_HASH
from ontograph.inference.artifacts import verify_compact_gnn_bundle, verify_lightgbm_bundle
from ontograph.inference.config import (
    InferenceConfig,
    RankingMode,
    resolve_compact_gnn_bundle_dir,
    resolve_lightgbm_bundle_dir,
)
from ontograph.inference.contracts import (
    ArtifactVerificationError,
    CandidateGraphInputs,
    LocateResult,
    ModelHealth,
    RankedCandidate,
    RankerHealthReport,
    RankingMetadata,
    build_inputs_from_retrieval,
    deterministic_rank_order,
)
from ontograph.inference.gnn_ranker import CompactGNNRanker, resolve_gnn_backend
from ontograph.inference.lightgbm_ranker import LightGBMRanker
from ontograph.inputs.contracts import DiagnosticInput, InputLimits, InputStatus
from ontograph.inputs.processor import InputProcessor
from ontograph.inputs.security import sanitize_error_message
from ontograph.retrieval.contracts import (
    RANKING_POLICY_VERSION,
    ProtectionKind,
    RetrievalProfile,
    RetrievalRequest,
)
from ontograph.retrieval.features import FEATURE_SCHEMA_DIGEST
from ontograph.retrieval.semantic_onnx import resolve_local_semantic_adapter
from ontograph.retrieval.service import RetrievalService
from ontograph.training.features import (
    compute_c1_baseline_score,
    enforce_direct_anchor_protection,
)
from ontograph.workspace import WorkspaceJail


def _module_available(mod: str) -> bool:
    try:
        return importlib.util.find_spec(mod) is not None
    except (ImportError, ValueError):
        return False


def _gnn_runtime_available(backend: str | None = None) -> bool:
    eff = backend or resolve_gnn_backend()
    if eff == "numpy":
        return _module_available("numpy") and _module_available("scipy")
    return _module_available("torch")


class InferenceEngine:
    """Thread-safe, lazy-loading local CPU inference engine (`auto|fast|graph|light`)."""

    def __init__(
        self,
        config: InferenceConfig | None = None,
        *,
        input_limits: InputLimits | None = None,
        cached_graph_provider: Any = None,
    ) -> None:
        self.config = config if config is not None else InferenceConfig()
        self.config.validate()
        self._lock = threading.Lock()
        self._lgb = LightGBMRanker(self.config)
        self._gnn = CompactGNNRanker(self.config)
        self._active_ranker: str | None = None
        self._gnn_invocation_count = 0
        self._gnn_applied_count = 0
        self._gnn_bypass_count = 0
        self._last_gnn_outcome: str = "AVAILABLE"
        self._last_gnn_bypass_reason: str | None = None
        self._last_gnn_latency_ms: float = 0.0
        self._last_degradation_reason: str | None = None
        self._local_graph_lock = threading.Lock()
        self._local_graph_cache: OrderedDict[tuple[int, str, str], Any] = OrderedDict()
        eff_graph_provider = (
            cached_graph_provider
            if cached_graph_provider is not None
            else self._get_local_cached_graph
        )
        sem_adapter = (
            resolve_local_semantic_adapter(cpu_threads=self.config.cpu_threads)
            if self.config.enable_v2_semantic
            else None
        )
        self._retrieval = RetrievalService(
            encoder=sem_adapter,
            cached_graph_provider=eff_graph_provider,
        )
        self._input_processor = InputProcessor(limits=input_limits)

    def _get_local_cached_graph(
        self,
        _cache_dir: Path,
        generation: int,
        manifest_sha: str,
        graph_dir: Path,
        validate_checksums: bool,
    ) -> Any:
        """Reuse immutable mmap GraphReader across stages when no external provider is set."""
        from ontograph.graph.reader import GraphReader

        key = (int(generation), str(manifest_sha), str(graph_dir))
        with self._local_graph_lock:
            cached = self._local_graph_cache.get(key)
            if cached is not None and graph_dir.is_dir():
                self._local_graph_cache.move_to_end(key)
                return cached
        reader = GraphReader(graph_dir, validate_checksums=validate_checksums)
        with self._local_graph_lock:
            self._local_graph_cache[key] = reader
            self._local_graph_cache.move_to_end(key)
            while len(self._local_graph_cache) > 2:
                self._local_graph_cache.popitem(last=False)
        return reader

    @property
    def active_ranker(self) -> str | None:
        with self._lock:
            return self._active_ranker

    def gnn_telemetry(self) -> dict[str, Any]:
        with self._lock:
            return {
                "model_source": self._gnn.model_source,
                "loaded": self._gnn.loaded,
                "active_ranker": self._active_ranker,
                "gnn_invocation_count": self._gnn_invocation_count,
                "gnn_applied_count": self._gnn_applied_count,
                "gnn_bypass_count": self._gnn_bypass_count,
                "last_gnn_outcome": self._last_gnn_outcome,
                "last_gnn_bypass_reason": self._last_gnn_bypass_reason,
                "last_gnn_latency_ms": round(self._last_gnn_latency_ms, 4),
                "last_degradation_reason": self._last_degradation_reason,
            }

    def _gnn_resource_skip_reason(self, inputs: CandidateGraphInputs) -> str | None:
        if not self.config.allow_gnn:
            return "gnn_disabled_by_policy"
        if self.config.max_gnn_nodes is not None and inputs.num_nodes > self.config.max_gnn_nodes:
            return "gnn_resource_budget_nodes"
        if self.config.max_gnn_edges is not None and inputs.num_edges > self.config.max_gnn_edges:
            return "gnn_resource_budget_edges"
        return None

    def _run_light(
        self,
        inputs: CandidateGraphInputs,
        *,
        requested_mode: RankingMode,
        degraded: bool,
        fallback_reason: str | None,
        ranking_t0: float,
        selection_reason: str | None = None,
    ) -> tuple[np.ndarray, RankingMetadata]:
        scores = (
            compute_c1_baseline_score(inputs.features)
            if inputs.num_candidates > 0
            else np.zeros(0, dtype=np.float32)
        )
        with self._lock:
            self._active_ranker = "light_c1"
            if degraded:
                self._last_gnn_outcome = "DEGRADED"
                self._last_degradation_reason = fallback_reason
            else:
                self._gnn_bypass_count += 1
                self._last_gnn_outcome = "BYPASSED"
                self._last_gnn_bypass_reason = selection_reason
        elapsed_ms = (time.perf_counter() - ranking_t0) * 1000.0
        meta = RankingMetadata(
            requested_mode=requested_mode.value,
            actual_ranker="light_c1",
            model_id="deterministic_c1",
            model_version=RANKING_POLICY_VERSION,
            health_status=ModelHealth.DEGRADED if degraded else ModelHealth.READY,
            degraded=degraded,
            fallback_reason=fallback_reason,
            protect_direct_anchors=True,
            anchor_retention_enforced=True,
            schema_digest=FEATURE_SCHEMA_DIGEST,
            ontology_schema_hash=ONTOLOGY_SCHEMA_HASH,
            dataset_digest=None,
            ranking_ms=round(elapsed_ms, 4),
            weights_load_ms=0.0,
            artifact_size_bytes=0,
            selection_reason=selection_reason,
        )
        return scores, meta

    def _try_lightgbm(
        self,
        inputs: CandidateGraphInputs,
        *,
        requested_mode: RankingMode,
        prior_reason: str | None,
        ranking_t0: float,
        selection_reason: str | None = None,
    ) -> tuple[np.ndarray, RankingMetadata]:
        with self._lock:
            was_loaded = self._lgb.loaded
            scores = self._lgb.score(inputs)
            bundle = self._lgb.bundle
            load_ms = 0.0 if was_loaded else self._lgb.load_ms
            self._active_ranker = "lgb_tuned"
        assert bundle is not None
        elapsed_ms = (time.perf_counter() - ranking_t0) * 1000.0
        degraded = prior_reason is not None
        meta = RankingMetadata(
            requested_mode=requested_mode.value,
            actual_ranker="lgb_tuned",
            model_id=bundle.model_id,
            model_version=bundle.model_version,
            health_status=ModelHealth.DEGRADED if degraded else ModelHealth.READY,
            degraded=degraded,
            fallback_reason=prior_reason,
            protect_direct_anchors=bundle.protect_direct_anchors,
            anchor_retention_enforced=True,
            schema_digest=bundle.schema_digest,
            ontology_schema_hash=bundle.ontology_schema_hash,
            dataset_digest=bundle.dataset_digest,
            ranking_ms=round(elapsed_ms, 4),
            weights_load_ms=round(load_ms, 4),
            artifact_size_bytes=bundle.model_size_bytes,
            selection_reason=selection_reason,
        )
        return scores, meta

    def prewarm_numpy_gnn(self) -> bool:
        """Warm Pure-NumPy Compact GNN weights in the background without setting active_ranker."""
        if self._gnn.backend != "numpy" or self._gnn.loaded:
            return self._gnn.loaded
        with self._lock:
            if self._gnn.backend != "numpy" or self._gnn.loaded:
                return self._gnn.loaded
            self._gnn.load()
            return self._gnn.loaded

    def _try_compact_gnn(
        self,
        inputs: CandidateGraphInputs,
        *,
        requested_mode: RankingMode,
        ranking_t0: float,
        selection_reason: str | None = None,
    ) -> tuple[np.ndarray, RankingMetadata]:
        with self._lock:
            was_loaded = self._gnn.loaded
            scores = self._gnn.score(inputs)
            bundle = self._gnn.bundle
            gnn_cfg = self._gnn.gnn_config
            load_ms = 0.0 if was_loaded else self._gnn.load_ms
            self._active_ranker = "compact_gnn"
            self._gnn_invocation_count += 1
            self._gnn_applied_count += 1
            self._last_gnn_outcome = "APPLIED"
            self._last_gnn_bypass_reason = None
            self._last_degradation_reason = None
        assert bundle is not None and gnn_cfg is not None
        elapsed_ms = (time.perf_counter() - ranking_t0) * 1000.0
        with self._lock:
            self._last_gnn_latency_ms = elapsed_ms
        meta = RankingMetadata(
            requested_mode=requested_mode.value,
            actual_ranker="compact_gnn",
            model_id=bundle.model_id,
            model_version=bundle.model_version,
            health_status=ModelHealth.READY,
            degraded=False,
            fallback_reason=None,
            protect_direct_anchors=bool(gnn_cfg.protect_direct_anchors),
            anchor_retention_enforced=True,
            schema_digest=bundle.schema_digest,
            ontology_schema_hash=bundle.ontology_schema_hash,
            dataset_digest=bundle.dataset_digest,
            ranking_ms=round(elapsed_ms, 4),
            weights_load_ms=round(load_ms, 4),
            artifact_size_bytes=bundle.weights_size_bytes,
            selection_reason=selection_reason,
        )
        return scores, meta

    def _rank_auto(
        self,
        inputs: CandidateGraphInputs,
        *,
        ranking_t0: float,
    ) -> tuple[np.ndarray, RankingMetadata]:
        issues: list[str] = []
        skips: list[str] = []

        res_skip = self._gnn_resource_skip_reason(inputs)
        if res_skip is not None:
            skips.append(res_skip)
        elif self._gnn.loaded:
            try:
                return self._try_compact_gnn(
                    inputs,
                    requested_mode=RankingMode.AUTO,
                    ranking_t0=ranking_t0,
                    selection_reason="auto_selected_compact_gnn",
                )
            except Exception as exc:
                tag = (
                    "graph_bundle_invalid"
                    if isinstance(exc, ArtifactVerificationError)
                    else "graph_runtime_error"
                )
                issues.append(f"{tag}:{type(exc).__name__}:{str(exc)[:120]}")
        elif not _gnn_runtime_available(self._gnn.backend):
            skips.append("gnn_runtime_missing")
        else:
            gnn_dir = resolve_compact_gnn_bundle_dir(self.config)
            if gnn_dir is None or not gnn_dir.is_dir():
                skips.append("gnn_bundle_missing")
            else:
                try:
                    verify_compact_gnn_bundle(gnn_dir, self.config)
                    return self._try_compact_gnn(
                        inputs,
                        requested_mode=RankingMode.AUTO,
                        ranking_t0=ranking_t0,
                        selection_reason="auto_selected_compact_gnn",
                    )
                except Exception as exc:
                    tag = (
                        "graph_bundle_invalid"
                        if isinstance(exc, ArtifactVerificationError)
                        else "graph_runtime_error"
                    )
                    issues.append(f"{tag}:{type(exc).__name__}:{str(exc)[:120]}")

        if self._lgb.loaded:
            try:
                return self._try_lightgbm(
                    inputs,
                    requested_mode=RankingMode.AUTO,
                    prior_reason=";".join(issues) if issues else None,
                    ranking_t0=ranking_t0,
                    selection_reason=(
                        "auto_fallback_lgb_tuned"
                        if issues
                        else (
                            f"auto_selected_lgb_tuned:{skips[0]}"
                            if skips
                            else "auto_selected_lgb_tuned"
                        )
                    ),
                )
            except Exception as exc:
                tag = (
                    "fast_bundle_invalid"
                    if isinstance(exc, ArtifactVerificationError)
                    else "fast_runtime_error"
                )
                issues.append(f"{tag}:{type(exc).__name__}:{str(exc)[:120]}")
        elif not _module_available("lightgbm"):
            skips.append("lgb_runtime_missing")
        else:
            lgb_dir = resolve_lightgbm_bundle_dir(self.config)
            if lgb_dir is None or not lgb_dir.is_dir():
                skips.append("lgb_bundle_missing")
            else:
                try:
                    verify_lightgbm_bundle(lgb_dir, self.config)
                    return self._try_lightgbm(
                        inputs,
                        requested_mode=RankingMode.AUTO,
                        prior_reason=";".join(issues) if issues else None,
                        ranking_t0=ranking_t0,
                        selection_reason=(
                            "auto_fallback_lgb_tuned"
                            if issues
                            else (
                                f"auto_selected_lgb_tuned:{skips[0]}"
                                if skips
                                else "auto_selected_lgb_tuned"
                            )
                        ),
                    )
                except Exception as exc:
                    tag = (
                        "fast_bundle_invalid"
                        if isinstance(exc, ArtifactVerificationError)
                        else "fast_runtime_error"
                    )
                    issues.append(f"{tag}:{type(exc).__name__}:{str(exc)[:120]}")

        if issues:
            return self._run_light(
                inputs,
                requested_mode=RankingMode.AUTO,
                degraded=True,
                fallback_reason=";".join(issues),
                ranking_t0=ranking_t0,
                selection_reason="auto_fallback_light_c1",
            )
        reason_suffix = ",".join(skips[:2]) if skips else "no_learned_ranker_available"
        return self._run_light(
            inputs,
            requested_mode=RankingMode.AUTO,
            degraded=False,
            fallback_reason=None,
            ranking_t0=ranking_t0,
            selection_reason=f"auto_selected_light_c1:{reason_suffix}",
        )

    def rank(
        self,
        inputs: CandidateGraphInputs,
        *,
        mode: RankingMode | str | None = None,
    ) -> tuple[np.ndarray, RankingMetadata]:
        """Rank a strictly label-free candidate pool with explicit routing & fallback."""
        req_mode = (
            self.config.default_mode
            if mode is None
            else (mode if isinstance(mode, RankingMode) else RankingMode(str(mode).lower()))
        )
        t0 = time.perf_counter()

        try:
            inputs.validate()
        except Exception as exc:
            raise ValueError(f"Invalid CandidateGraphInputs: {exc}") from exc

        if inputs.num_candidates == 0:
            return self._run_light(
                inputs,
                requested_mode=req_mode,
                degraded=False,
                fallback_reason=None,
                ranking_t0=t0,
                selection_reason="empty_candidate_pool_skipped_ml",
            )

        if req_mode == RankingMode.AUTO:
            return self._rank_auto(inputs, ranking_t0=t0)

        if req_mode == RankingMode.LIGHT:
            return self._run_light(
                inputs,
                requested_mode=req_mode,
                degraded=False,
                fallback_reason=None,
                ranking_t0=t0,
                selection_reason="explicit_light",
            )

        if req_mode == RankingMode.FAST:
            try:
                return self._try_lightgbm(
                    inputs,
                    requested_mode=req_mode,
                    prior_reason=None,
                    ranking_t0=t0,
                    selection_reason="explicit_fast",
                )
            except Exception as exc:
                reason = f"fast_unavailable:{type(exc).__name__}:{str(exc)[:160]}"
                return self._run_light(
                    inputs,
                    requested_mode=req_mode,
                    degraded=True,
                    fallback_reason=reason,
                    ranking_t0=t0,
                    selection_reason="explicit_fast_fallback_light_c1",
                )

        gnn_err: str | None = None
        try:
            return self._try_compact_gnn(
                inputs,
                requested_mode=req_mode,
                ranking_t0=t0,
                selection_reason="explicit_graph",
            )
        except Exception as exc:
            gnn_err = f"graph_unavailable:{type(exc).__name__}:{str(exc)[:140]}"

        try:
            return self._try_lightgbm(
                inputs,
                requested_mode=req_mode,
                prior_reason=gnn_err,
                ranking_t0=t0,
                selection_reason="explicit_graph_fallback_lgb_tuned",
            )
        except Exception as exc:
            full_reason = f"{gnn_err};fast_unavailable:{type(exc).__name__}:{str(exc)[:120]}"
            return self._run_light(
                inputs,
                requested_mode=req_mode,
                degraded=True,
                fallback_reason=full_reason,
                ranking_t0=t0,
                selection_reason="explicit_graph_fallback_light_c1",
            )

    def health(self) -> dict[str, RankerHealthReport]:
        """Inspect runtime and bundle verification readiness without loading ML models."""
        active = self.active_ranker
        reports: dict[str, RankerHealthReport] = {
            RankingMode.LIGHT.value: RankerHealthReport(
                mode=RankingMode.LIGHT.value,
                model_id="deterministic_c1",
                health_status=ModelHealth.READY,
                bundle_dir=None,
                loaded=True,
                reason=None,
                artifact_size_bytes=0,
                runtime_available=True,
                bundle_available=False,
                bundle_verified=True,
                active=active == "light_c1",
            )
        }

        lgb_runtime = _module_available("lightgbm")
        lgb_dir = resolve_lightgbm_bundle_dir(self.config)
        lgb_bundle_avail = lgb_dir is not None and lgb_dir.is_dir()
        lgb_verified = False
        lgb_size = 0
        lgb_model_id = "lightgbm_lambdamart_s42_tuned"
        lgb_reason: str | None = None
        if lgb_bundle_avail and lgb_dir is not None:
            try:
                lb = verify_lightgbm_bundle(lgb_dir, self.config)
                lgb_verified = True
                lgb_size = lb.model_size_bytes
                lgb_model_id = lb.model_id
            except Exception as exc:
                lgb_reason = f"{type(exc).__name__}:{str(exc)[:160]}"
        else:
            lgb_reason = "bundle_not_found"
        if lgb_verified and not lgb_runtime:
            lgb_reason = "lightgbm_not_installed"
        reports[RankingMode.FAST.value] = RankerHealthReport(
            mode=RankingMode.FAST.value,
            model_id=lgb_model_id,
            health_status=(
                ModelHealth.READY if (lgb_runtime and lgb_verified) else ModelHealth.UNAVAILABLE
            ),
            bundle_dir=str(lgb_dir) if lgb_dir is not None else None,
            loaded=self._lgb.loaded,
            reason=lgb_reason,
            artifact_size_bytes=lgb_size,
            runtime_available=lgb_runtime,
            bundle_available=lgb_bundle_avail,
            bundle_verified=lgb_verified,
            active=active == "lgb_tuned",
        )

        gnn_runtime = _gnn_runtime_available(self._gnn.backend)
        gnn_dir = resolve_compact_gnn_bundle_dir(self.config)
        gnn_bundle_avail = gnn_dir is not None and gnn_dir.is_dir()
        gnn_verified = False
        gnn_size = 0
        gnn_model_id = "compact_typed_s42_full_v1"
        gnn_reason: str | None = None
        if gnn_bundle_avail and gnn_dir is not None:
            try:
                gb = verify_compact_gnn_bundle(gnn_dir, self.config)
                gnn_verified = True
                gnn_size = gb.weights_size_bytes
                gnn_model_id = gb.model_id
            except Exception as exc:
                gnn_reason = f"{type(exc).__name__}:{str(exc)[:160]}"
        else:
            gnn_reason = "bundle_not_found"
        if not self.config.allow_gnn and gnn_verified:
            gnn_reason = "gnn_disabled_by_policy"
        elif gnn_verified and not gnn_runtime:
            gnn_reason = (
                "torch_not_installed"
                if self._gnn.backend == "torch"
                else "numpy_or_scipy_not_installed"
            )
        reports[RankingMode.GRAPH.value] = RankerHealthReport(
            mode=RankingMode.GRAPH.value,
            model_id=gnn_model_id,
            health_status=(
                ModelHealth.READY
                if (gnn_runtime and gnn_verified and self.config.allow_gnn)
                else ModelHealth.UNAVAILABLE
            ),
            bundle_dir=str(gnn_dir) if gnn_dir is not None else None,
            loaded=self._gnn.loaded,
            reason=gnn_reason,
            artifact_size_bytes=gnn_size,
            runtime_available=gnn_runtime,
            bundle_available=gnn_bundle_avail,
            bundle_verified=gnn_verified,
            active=active == "compact_gnn",
        )

        return reports

    def locate_input(
        self,
        workspace_root: str | Path,
        diagnostic_input: DiagnosticInput,
        *,
        mode: RankingMode | str | None = None,
        cache_dir: str | Path | None = None,
        route_plan: Any | None = None,
        exec_state: Any | None = None,
        pre_processed: Any | None = None,
        cancel_event: threading.Event | None = None,
        deadline_monotonic: float | None = None,
        deterministic_offline: bool | None = None,
    ) -> LocateResult:
        """Process untrusted input safely (Phase 4B), retrieve, and rank (Phase 4A).

        Never auto-authorizes `log_path.parent`; local log files are permitted strictly inside
        `workspace_root` or explicitly configured `diagnostic_input.authorized_log_roots`.
        """
        from ontograph.intelligence.contracts import (
            EscalationReason,
            ExecutionRoute,
            RetrievalStage,
        )

        t_total = time.perf_counter()
        req_mode = (
            self.config.default_mode
            if mode is None
            else (mode if isinstance(mode, RankingMode) else RankingMode(str(mode).lower()))
        )

        def _empty_inputs(qid: str) -> CandidateGraphInputs:
            return CandidateGraphInputs(
                query_id=qid,
                features=np.zeros((0, 40), dtype=np.float32),
                file_ids=(),
                paths=(),
                cand_to_node=np.zeros(0, dtype=np.int32),
                node_kinds=np.zeros(0, dtype=np.int8),
                node_file_mask=np.zeros(0, dtype=np.int8),
                node_to_cand=np.zeros(0, dtype=np.int32),
                edge_src=np.zeros(0, dtype=np.int32),
                edge_dst=np.zeros(0, dtype=np.int32),
                edge_rel=np.zeros(0, dtype=np.int8),
                edge_conf=np.zeros(0, dtype=np.float32),
            )

        def _cancelled_result() -> LocateResult:
            if exec_state is not None:
                exec_state.cancelled = True
            _, rmeta_c = self._run_light(
                _empty_inputs("cancelled"),
                requested_mode=req_mode,
                degraded=False,
                fallback_reason=None,
                ranking_t0=time.perf_counter(),
                selection_reason="cancelled_before_execution",
            )
            return LocateResult(
                snapshot_id="",
                generation=0,
                workspace_id="",
                retrieval_status="CANCELLED",
                evidence_strength="none",
                regime="ordinary_nl",
                degraded_reasons=("request_cancelled",),
                candidates=(),
                ranking=rmeta_c,
                retrieval_ms=0.0,
                total_ms=round((time.perf_counter() - t_total) * 1000.0, 4),
                projected_nodes=0,
                projected_edges=0,
                total_pool_size=0,
                query_compacted=False,
                input_summary=None,
            )

        def _deadline_result() -> LocateResult:
            if exec_state is not None:
                exec_state.deadline_exhausted = True
            _, rmeta_d = self._run_light(
                _empty_inputs("deadline_exceeded"),
                requested_mode=req_mode,
                degraded=True,
                fallback_reason=None,
                ranking_t0=time.perf_counter(),
                selection_reason="deadline_exhausted_skipped_ml",
            )
            return LocateResult(
                snapshot_id="",
                generation=0,
                workspace_id="",
                retrieval_status="DEADLINE_EXCEEDED",
                evidence_strength="none",
                regime="ordinary_nl",
                degraded_reasons=("deadline_exhausted",),
                candidates=(),
                ranking=rmeta_d,
                retrieval_ms=0.0,
                total_ms=round((time.perf_counter() - t_total) * 1000.0, 4),
                projected_nodes=0,
                projected_edges=0,
                total_pool_size=0,
                query_compacted=False,
                input_summary=None,
            )

        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_result()
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            return _deadline_result()

        ws_raw = str(workspace_root)
        if not ws_raw or "://" in ws_raw or "\x00" in ws_raw:
            _, rmeta = self.rank(_empty_inputs("invalid_ws"), mode=req_mode)
            return LocateResult(
                snapshot_id="",
                generation=0,
                workspace_id="",
                retrieval_status="INVALID_INPUT",
                evidence_strength="none",
                regime="ordinary_nl",
                degraded_reasons=("invalid_or_remote_workspace_root",),
                candidates=(),
                ranking=rmeta,
                retrieval_ms=0.0,
                total_ms=round((time.perf_counter() - t_total) * 1000.0, 4),
                projected_nodes=0,
                projected_edges=0,
                total_pool_size=0,
                query_compacted=False,
                input_summary=None,
            )

        try:
            canon_ws = WorkspaceJail(ws_raw).root
        except WorkspaceSecurityError as exc:
            _, rmeta = self.rank(_empty_inputs("invalid_ws"), mode=req_mode)
            return LocateResult(
                snapshot_id="",
                generation=0,
                workspace_id="",
                retrieval_status="INVALID_INPUT",
                evidence_strength="none",
                regime="ordinary_nl",
                degraded_reasons=(sanitize_error_message(str(exc)),),
                candidates=(),
                ranking=rmeta,
                retrieval_ms=0.0,
                total_ms=round((time.perf_counter() - t_total) * 1000.0, 4),
                projected_nodes=0,
                projected_edges=0,
                total_pool_size=0,
                query_compacted=False,
                input_summary=None,
            )

        det_offline = bool(deterministic_offline)
        eff_deadline_mono = (
            None
            if det_offline
            else (
                deadline_monotonic
                if deadline_monotonic is not None
                else (time.monotonic() + (diagnostic_input.deadline_ms / 1000.0))
            )
        )
        total_budget_s = (
            max(0.001, eff_deadline_mono - time.monotonic())
            if eff_deadline_mono is not None
            else (diagnostic_input.deadline_ms / 1000.0)
        )
        work_deadline_mono = (
            eff_deadline_mono - min(0.035, total_budget_s * 0.2)
            if eff_deadline_mono is not None
            else None
        )
        t_inp = time.perf_counter()
        if pre_processed is not None:
            processed = pre_processed
        elif exec_state is not None and exec_state.cached_processed is not None:
            processed = exec_state.cached_processed
        else:
            processed = self._input_processor.process(
                diagnostic_input,
                workspace_root=canon_ws,
                deadline_monotonic=work_deadline_mono,
            )
            if exec_state is not None:
                exec_state.cached_processed = processed
                exec_state.mark_stage(
                    RetrievalStage.INPUT_PROCESSING, (time.perf_counter() - t_inp) * 1000.0
                )
                if processed.is_bug_diagnostic:
                    exec_state.mark_stage(RetrievalStage.DIAGNOSTIC_DISTILLATION, 0.0)
        summary = processed.to_compact_summary()
        if processed.status == InputStatus.REJECTED:
            _, rmeta = self.rank(_empty_inputs("rejected_input"), mode=req_mode)
            return LocateResult(
                snapshot_id="",
                generation=0,
                workspace_id="",
                retrieval_status="INVALID_INPUT",
                evidence_strength="none",
                regime="ordinary_nl",
                degraded_reasons=processed.warnings,
                candidates=(),
                ranking=rmeta,
                retrieval_ms=0.0,
                total_ms=round((time.perf_counter() - t_total) * 1000.0, 4),
                projected_nodes=0,
                projected_edges=0,
                total_pool_size=0,
                query_compacted=False,
                input_summary=summary,
            )

        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_result()
        if eff_deadline_mono is not None and time.monotonic() >= eff_deadline_mono:
            return _deadline_result()

        verified_log_path = processed.source_provenance.get("verified_log_path")
        # User assertions stay distinct; extracted evidence flows via precompiled_diagnostics
        # so the large diagnostic input is never compiled twice.
        plan = route_plan
        adaptive_on = bool(plan is not None and plan.adaptive_enabled)
        has_direct_frame_or_anchor = bool(
            processed.user_assertions.explicit_paths
            or (adaptive_on and processed.user_assertions.explicit_symbols)
            or any(not f.frame.third_party_hint for f in processed.frames)
        )
        plan_allows_sem = plan is None or plan.allows(RetrievalStage.SEMANTIC_RETRIEVAL)
        use_v2_sem = bool(
            self.config.enable_v2_semantic
            and req_mode != RankingMode.LIGHT
            and plan_allows_sem
            and not has_direct_frame_or_anchor
        )
        rem_ms = (
            max(1.0, (eff_deadline_mono - time.monotonic()) * 1000.0)
            if eff_deadline_mono is not None
            else diagnostic_input.deadline_ms
        )
        plan_allows_graph = plan is None or plan.allows(RetrievalStage.DEPENDENCY_GRAPH)
        ret_profile = (
            RetrievalProfile.DEFAULT if plan_allows_graph else RetrievalProfile.LEXICAL
        )
        req = RetrievalRequest(
            workspace_root=str(canon_ws),
            cache_dir=str(cache_dir) if cache_dir is not None else None,
            query_text=processed.normalized_query,
            explicit_paths=processed.user_assertions.explicit_paths,
            explicit_symbols=processed.user_assertions.explicit_symbols,
            explicit_routes=processed.user_assertions.explicit_routes,
            stack_text="",
            log_path=str(verified_log_path) if verified_log_path else None,
            authorized_log_roots=diagnostic_input.authorized_log_roots,
            session_id=diagnostic_input.session_id,
            profile=ret_profile,
            include_tests=diagnostic_input.include_tests,
            include_docs=diagnostic_input.include_docs,
            enable_semantic=use_v2_sem,
            deadline_ms=rem_ms,
            limit=max(1, min(200, int(diagnostic_input.limit))),
        )
        task_hint_str: str | None = None
        if plan is not None:
            ti_val = str(plan.task_intent.value)
            if plan.route == ExecutionRoute.DIAGNOSTIC_LOCALIZATION:
                task_hint_str = "diagnostic"
            elif ti_val in ("refactoring", "change_impact"):
                task_hint_str = "refactoring"
            elif ti_val == "feature_implementation":
                task_hint_str = "feature"
            elif ti_val == "bug_localization":
                task_hint_str = "bug"
        t_ret = time.perf_counter()
        resp, _packed, feat_bundle = self._retrieval.retrieve(
            req,
            cancel_event=cancel_event,
            deadline_monotonic=eff_deadline_mono,
            emit_projection=True,
            emit_features=True,
            include_reverse_edges=True,
            deterministic_offline=det_offline,
            precompiled_diagnostics=processed.compiled_diagnostics,
            task_hint=task_hint_str,
            graph_rrf_weight=self.config.graph_rrf_weight,
            max_semantic_candidates=self.config.max_semantic_candidates,
            enable_bounded_semantic=self.config.enable_bounded_semantic,
        )
        retrieval_ms = (time.perf_counter() - t_ret) * 1000.0

        # Evidence-driven escalation when diagnostic anchors didn't resolve any repo file (C.4/C.8).
        if (
            adaptive_on
            and plan is not None
            and plan.route == ExecutionRoute.DIAGNOSTIC_LOCALIZATION
            and exec_state is not None
            and not use_v2_sem
            and self.config.enable_v2_semantic
            and req_mode != RankingMode.LIGHT
            and (feat_bundle is None or resp.counts.enumerated_exact == 0)
            and (cancel_event is None or not cancel_event.is_set())
            and (work_deadline_mono is None or time.monotonic() < work_deadline_mono)
        ):
            from ontograph.intelligence.router import AdaptiveOptimizationController

            esc_dec = AdaptiveOptimizationController(enabled=True).escalate(
                exec_state,
                EscalationReason.DIAGNOSTIC_ANCHOR_INSUFFICIENT,
                prefer_bug_hybrid=True,
            )
            if esc_dec is not None and esc_dec.allows(RetrievalStage.SEMANTIC_RETRIEVAL):
                plan = esc_dec
                use_v2_sem = True
                rem_ms_esc = (
                    max(1.0, (eff_deadline_mono - time.monotonic()) * 1000.0)
                    if eff_deadline_mono is not None
                    else diagnostic_input.deadline_ms
                )
                req_esc = RetrievalRequest(
                    workspace_root=req.workspace_root,
                    cache_dir=req.cache_dir,
                    query_text=req.query_text,
                    explicit_paths=req.explicit_paths,
                    explicit_symbols=req.explicit_symbols,
                    explicit_routes=req.explicit_routes,
                    stack_text="",
                    log_path=req.log_path,
                    authorized_log_roots=req.authorized_log_roots,
                    session_id=req.session_id,
                    profile=ret_profile,
                    include_tests=req.include_tests,
                    include_docs=req.include_docs,
                    enable_semantic=True,
                    deadline_ms=rem_ms_esc,
                    limit=req.limit,
                )
                t_ret2 = time.perf_counter()
                resp, _packed, feat_bundle = self._retrieval.retrieve(
                    req_esc,
                    cancel_event=cancel_event,
                    deadline_monotonic=eff_deadline_mono,
                    emit_projection=True,
                    emit_features=True,
                    include_reverse_edges=True,
                    deterministic_offline=det_offline,
                    precompiled_diagnostics=processed.compiled_diagnostics,
                    task_hint=task_hint_str,
                    graph_rrf_weight=self.config.graph_rrf_weight,
                    max_semantic_candidates=self.config.max_semantic_candidates,
                    enable_bounded_semantic=self.config.enable_bounded_semantic,
                )
                retrieval_ms += (time.perf_counter() - t_ret2) * 1000.0

        if exec_state is not None:
            exec_state.mark_stage(RetrievalStage.LEXICAL_BM25, retrieval_ms)
            if plan_allows_graph:
                exec_state.mark_stage(RetrievalStage.DEPENDENCY_GRAPH, 0.0)
            if use_v2_sem:
                exec_state.mark_stage(RetrievalStage.SEMANTIC_RETRIEVAL, 0.0)

        degraded_base = list(resp.degraded_reasons)
        for w in processed.warnings:
            if w not in degraded_base:
                degraded_base.append(w)

        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_result()

        if feat_bundle is None:
            _, rmeta = self.rank(_empty_inputs(resp.request_id), mode=req_mode)
            total_ms = (time.perf_counter() - t_total) * 1000.0
            if exec_state is not None and resp.status.value == "DEADLINE_EXCEEDED":
                exec_state.deadline_exhausted = True
            return LocateResult(
                snapshot_id=resp.snapshot_id,
                generation=resp.generation,
                workspace_id=resp.workspace_id,
                retrieval_status=resp.status.value,
                evidence_strength=resp.evidence_strength.value,
                regime=resp.regime,
                degraded_reasons=tuple(degraded_base),
                candidates=(),
                ranking=rmeta,
                retrieval_ms=round(retrieval_ms, 4),
                total_ms=round(total_ms, 4),
                projected_nodes=0,
                projected_edges=0,
                total_pool_size=0,
                query_compacted=processed.query_compacted,
                input_summary=summary,
            )

        inputs = build_inputs_from_retrieval(
            query_id=resp.request_id,
            feature_bundle=feat_bundle,
        )
        t_rk = time.perf_counter()
        direct_anchor_cnt = int(np.sum(inputs.is_direct_anchor > 0.5))
        skip_ml_for_single_diag = (
            adaptive_on
            and plan is not None
            and plan.route == ExecutionRoute.DIAGNOSTIC_LOCALIZATION
            and req_mode == RankingMode.AUTO
            and direct_anchor_cnt == 1
            and inputs.num_candidates >= 1
            and bool(inputs.is_direct_anchor[0] > 0.5)
        )
        if adaptive_on and plan is not None and req_mode == RankingMode.AUTO and not plan.allows(
            RetrievalStage.GNN_RANKING
        ):
            scores, rmeta = self._run_light(
                inputs,
                requested_mode=req_mode,
                degraded=False,
                fallback_reason=None,
                ranking_t0=t_rk,
                selection_reason=f"auto_selected_light_c1:{plan.reason_code}",
            )
        elif skip_ml_for_single_diag:
            scores, rmeta = self._run_light(
                inputs,
                requested_mode=req_mode,
                degraded=False,
                fallback_reason=None,
                ranking_t0=t_rk,
                selection_reason="auto_selected_light_c1:diagnostic_single_verified_anchor",
            )
        elif (
            work_deadline_mono is not None
            and req_mode != RankingMode.LIGHT
            and (work_deadline_mono - time.monotonic()) < 0.015
        ):
            if exec_state is not None:
                exec_state.deadline_exhausted = True
            fb_reason = (
                "deadline_exceeded_graph_fallback"
                if req_mode == RankingMode.GRAPH
                else "deadline_budget_fallback_to_light"
            )
            scores, rmeta = self._run_light(
                inputs,
                requested_mode=req_mode,
                degraded=True,
                fallback_reason=fb_reason,
                ranking_t0=t_rk,
                selection_reason=fb_reason,
            )
        else:
            scores, rmeta = self.rank(inputs, mode=req_mode)

        if exec_state is not None:
            rk_ms = (time.perf_counter() - t_rk) * 1000.0
            if rmeta.actual_ranker == "compact_gnn":
                exec_state.mark_stage(RetrievalStage.GNN_RANKING, rk_ms)
            elif rmeta.actual_ranker == "lgb_tuned":
                exec_state.mark_stage(RetrievalStage.LIGHTGBM_RANKING, rk_ms)
            else:
                exec_state.mark_stage(RetrievalStage.DETERMINISTIC_RANKING, rk_ms)
        base_scores = (
            compute_c1_baseline_score(inputs.features)
            if inputs.num_candidates > 0
            else np.zeros(0, dtype=np.float32)
        )
        pool_by_fid = {c.file_id: c for c in resp.full_pool}
        # Phase 1.3: Bounded post-GNN semantic fusion (zero retraining, zero features.py diff).
        if use_v2_sem and len(scores) > 1:
            sem_vals = np.array(
                [
                    max(0.0, float(pool_by_fid[fid].semantic_score or 0.0))
                    if fid in pool_by_fid and pool_by_fid[fid].semantic_score is not None
                    else 0.0
                    for fid in inputs.file_ids
                ],
                dtype=np.float64,
            )
            max_sem = float(np.max(sem_vals)) if sem_vals.size else 0.0
            if max_sem > 1e-6:
                min_sem = float(np.min(sem_vals))
                sem_norm = (
                    (sem_vals - min_sem) / (max_sem - min_sem)
                    if (max_sem - min_sem) > 1e-6
                    else (sem_vals / max_sem)
                )
                s_arr_f = np.asarray(scores, dtype=np.float64)
                s_lo = float(np.min(s_arr_f))
                s_hi = float(np.max(s_arr_f))
                s_span = max(0.25, s_hi - s_lo)
                bm25_hits = [
                    c for c in resp.full_pool if c.bm25_rank is not None and c.bm25_rank <= 5
                ]
                is_weak_lex = (
                    resp.regime == "vague_or_zero_overlap"
                    or len(bm25_hits) == 0
                    or (
                        len(bm25_hits) >= 2
                        and abs(bm25_hits[0].score - bm25_hits[1].score) < 0.05
                    )
                )
                sem_weight = 0.42 if is_weak_lex else 0.16
                fused = s_arr_f.copy()
                for idx_i in range(len(fused)):
                    if bool(inputs.is_direct_anchor[idx_i] > 0.5):
                        continue
                    if sem_norm[idx_i] > 0.0:
                        fused[idx_i] += sem_weight * s_span * float(sem_norm[idx_i])
                scores = fused.astype(scores.dtype, copy=False)

        # Phase 1.4 / D.8 / E.3: Bounded lifted PPR strictly clamped to work_deadline_mono.
        lifted_allowed = plan is None or plan.allows(RetrievalStage.LIFTED_PROPAGATION)
        lifted_time_ok = (
            work_deadline_mono is None or (work_deadline_mono - time.monotonic()) >= 0.008
        )
        if (
            self.config.enable_lifted_graph
            and lifted_allowed
            and lifted_time_ok
            and (cancel_event is None or not cancel_event.is_set())
            and len(scores) > 1
            and req_mode != RankingMode.LIGHT
        ):
            t_lift = time.perf_counter()
            try:
                from ontograph.graph.lifted import (
                    build_lifted_file_subgraph,
                    compute_personalized_lifted_pagerank,
                    propagate_lifted_scores,
                )
                from ontograph.snapshots import pin_snapshot

                top_order = deterministic_rank_order(scores)
                top_fids_l = [inputs.file_ids[int(i)] for i in top_order[:80].tolist()]
                lifted_dl = (
                    min(time.monotonic() + 0.025, work_deadline_mono)
                    if work_deadline_mono is not None
                    else (time.monotonic() + 0.025)
                )
                lifted_snap = pin_snapshot(
                    canon_ws,
                    cache_dir=Path(cache_dir) if cache_dir is not None else None,
                    cached_graph_provider=self._retrieval._cached_graph_provider,
                )
                try:
                    lifted_g = build_lifted_file_subgraph(
                        lifted_snap,
                        top_fids_l,
                        max_nodes_per_file=128,
                        deadline_monotonic=lifted_dl,
                        cancel_event=cancel_event,
                    )
                finally:
                    lifted_snap.close()
                if lifted_g.edges and (cancel_event is None or not cancel_event.is_set()):
                    s_arr = np.asarray(scores, dtype=np.float64)
                    s_min = float(np.min(s_arr))
                    s_max = float(np.max(s_arr))
                    s_span = max(0.25, s_max - s_min)
                    seed_map = {
                        inputs.file_ids[int(i)]: max(0.0, float(s_arr[int(i)]) - s_min)
                        for i in top_order[:80].tolist()
                    }
                    if self.config.enable_lifted_ppr:
                        ppr_raw, ppr_meta = compute_personalized_lifted_pagerank(
                            lifted_g,
                            seed_map,
                            alpha=0.65,
                            reverse_weight=0.35,
                            max_iter=60,
                            tol=1e-5,
                            deadline_monotonic=lifted_dl,
                            cancel_event=cancel_event,
                        )
                        anchor_fids = {
                            inputs.file_ids[int(j)]
                            for j in range(len(inputs.file_ids))
                            if bool(inputs.is_direct_anchor[j] > 0.5)
                        }
                        if ppr_meta.graph_transfer is not None and ppr_meta.graph_transfer.size:
                            raw_flow = {
                                lifted_g.file_ids[k]: float(ppr_meta.graph_transfer[k])
                                for k in range(len(lifted_g.file_ids))
                                if ppr_meta.graph_transfer[k] > 1e-12
                                and lifted_g.file_ids[k] not in anchor_fids
                            }
                        else:
                            raw_flow = {
                                k: v for k, v in ppr_raw.items() if k not in anchor_fids
                            }
                        max_pr = max(raw_flow.values(), default=0.0)
                        prop_map = (
                            {k: v / max_pr for k, v in raw_flow.items()}
                            if max_pr > 1e-12
                            else {}
                        )
                    else:
                        prop_map = propagate_lifted_scores(lifted_g, seed_map, steps=2, alpha=0.22)
                    if prop_map:
                        adj_l = s_arr.copy()
                        anchor_mask = inputs.is_direct_anchor > 0.5
                        min_anchor = (
                            float(np.min(s_arr[anchor_mask])) if bool(np.any(anchor_mask)) else None
                        )
                        for idx_i, fid_i in enumerate(inputs.file_ids):
                            if bool(anchor_mask[idx_i]):
                                continue
                            p_val = prop_map.get(fid_i, 0.0)
                            if p_val > 0.0:
                                boosted = adj_l[idx_i] + 0.14 * s_span * p_val
                                if min_anchor is not None and boosted >= min_anchor:
                                    boosted = min_anchor - 1e-4
                                adj_l[idx_i] = boosted
                        scores = adj_l.astype(scores.dtype, copy=False)
            except Exception:
                pass
            if exec_state is not None:
                exec_state.mark_stage(
                    RetrievalStage.LIFTED_PROPAGATION, (time.perf_counter() - t_lift) * 1000.0
                )
        if len(scores) > 1 and req_mode != RankingMode.LIGHT:
            from ontograph.retrieval.lexical import (
                extract_query_path_tokens,
                get_cached_repo_path_segment_idf,
                score_path_segment_alignment,
            )

            q_path_toks = extract_query_path_tokens(processed.normalized_query)
            path_idf = get_cached_repo_path_segment_idf(
                resp.snapshot_id, workspace_id=resp.workspace_id
            )
            if q_path_toks and path_idf:
                adj_scores = np.array(scores, dtype=np.float64, copy=True)
                min_s = float(np.min(adj_scores))
                has_neg = min_s < 0.0
                for idx_i in range(len(adj_scores)):
                    if bool(inputs.is_direct_anchor[idx_i] > 0.5):
                        continue
                    path_bonus = score_path_segment_alignment(
                        inputs.paths[idx_i], q_path_toks, path_idf
                    )
                    if path_bonus > 0.0:
                        if has_neg:
                            adj_scores[idx_i] += path_bonus * max(
                                0.0, float(adj_scores[idx_i]) - min_s
                            )
                        elif adj_scores[idx_i] > 0.0:
                            adj_scores[idx_i] *= 1.0 + path_bonus
                scores = adj_scores.astype(scores.dtype, copy=False)
        # Strictly enforce direct-anchor protection so residual rankers never drop exact anchors
        if len(scores) > 1 and bool(np.any(inputs.is_direct_anchor > 0.5)):
            scores = enforce_direct_anchor_protection(
                scores, inputs.is_direct_anchor
            ).astype(scores.dtype, copy=False)
        order = deterministic_rank_order(scores)
        if len(order) > 3 and req_mode != RankingMode.LIGHT:
            order = self._diversify_top_candidates(
                order=order,
                scores=scores,
                inputs=inputs,
                pool_by_fid=pool_by_fid,
                normalized_query=processed.normalized_query,
                snapshot_id=resp.snapshot_id,
                workspace_id=resp.workspace_id,
            )
        from ontograph.context_packing.p3_policy import active_p3_policy

        if len(order) > 1 and active_p3_policy().source_classification:
            from ontograph.retrieval.lexical import tokenize_query_terms
            from ontograph.retrieval.source_classifier import (
                SourceCategory,
                classify_source_path,
                query_wants_category,
            )

            q_toks = {t.lower() for t in tokenize_query_terms(processed.normalized_query)}
            exp_paths = processed.user_assertions.explicit_paths
            wants_ex = query_wants_category(q_toks, exp_paths, SourceCategory.EXAMPLE_TUTORIAL)
            wants_docs = diagnostic_input.include_docs or query_wants_category(
                q_toks, exp_paths, SourceCategory.DOCS
            )
            wants_gen = query_wants_category(q_toks, exp_paths, SourceCategory.GENERATED)
            wants_fix = query_wants_category(q_toks, exp_paths, SourceCategory.FIXTURE_MOCK)
            wants_test = query_wants_category(q_toks, exp_paths, SourceCategory.TEST)

            primary_idx: list[int] = []
            test_demoted_idx: list[int] = []
            other_demoted_idx: list[int] = []
            for orig_idx in order.tolist():
                p_str = inputs.paths[orig_idx]
                is_anc_i = bool(inputs.is_direct_anchor[orig_idx] > 0.5)
                if is_anc_i:
                    primary_idx.append(orig_idx)
                    continue
                cat = classify_source_path(p_str)
                if cat == SourceCategory.TEST and not wants_test:
                    test_demoted_idx.append(orig_idx)
                elif (
                    (cat == SourceCategory.EXAMPLE_TUTORIAL and not wants_ex)
                    or (cat == SourceCategory.DOCS and not wants_docs)
                    or (cat == SourceCategory.GENERATED and not wants_gen)
                    or (cat == SourceCategory.FIXTURE_MOCK and not wants_fix)
                    or cat == SourceCategory.VENDOR
                ):
                    other_demoted_idx.append(orig_idx)
                else:
                    primary_idx.append(orig_idx)
            if primary_idx and (test_demoted_idx or other_demoted_idx):
                order = np.asarray(
                    primary_idx + test_demoted_idx + other_demoted_idx,
                    dtype=order.dtype,
                )

        ranked_out: list[RankedCandidate] = []
        top_n = max(1, min(200, int(diagnostic_input.limit)))
        for new_rank, orig_idx in enumerate(order[:top_n].tolist(), start=1):
            fid = inputs.file_ids[orig_idx]
            cand = pool_by_fid[fid]
            is_anc = bool(inputs.is_direct_anchor[orig_idx] > 0.5)
            ranked_out.append(
                RankedCandidate(
                    rank=new_rank,
                    file_id=fid,
                    path=inputs.paths[orig_idx],
                    score=float(scores[orig_idx]),
                    base_score=float(base_scores[orig_idx]),
                    c1_rank=int(cand.rank),
                    is_direct_anchor=is_anc,
                    anchor_retained_in_pool=(cand.protection == ProtectionKind.DIRECT_ANCHOR),
                    in_projected_graph=bool(inputs.cand_to_node[orig_idx] >= 0),
                    channels=cand.channels,
                    protection=cand.protection.value,
                    parse_status=cand.parse_status,
                    sha256=cand.sha256,
                )
            )

        if rmeta.degraded and rmeta.fallback_reason:
            degraded_base.append(rmeta.fallback_reason)

        total_ms = (time.perf_counter() - t_total) * 1000.0
        return LocateResult(
            snapshot_id=resp.snapshot_id,
            generation=resp.generation,
            workspace_id=resp.workspace_id,
            retrieval_status=resp.status.value,
            evidence_strength=resp.evidence_strength.value,
            regime=resp.regime,
            degraded_reasons=tuple(degraded_base),
            candidates=tuple(ranked_out),
            ranking=rmeta,
            retrieval_ms=round(retrieval_ms, 4),
            total_ms=round(total_ms, 4),
            projected_nodes=inputs.num_nodes,
            projected_edges=inputs.num_edges,
            total_pool_size=inputs.num_candidates,
            query_compacted=processed.query_compacted,
            input_summary=summary,
        )

    @staticmethod
    def _diversify_top_candidates(
        *,
        order: np.ndarray,
        scores: np.ndarray,
        inputs: CandidateGraphInputs,
        pool_by_fid: dict[int, Any],
        normalized_query: str,
        snapshot_id: str,
        workspace_id: str,
        top_window_n: int = 30,
        diversify_k: int = 5,
    ) -> np.ndarray:
        """Promote strong lexical hits covering uncovered high-IDF query aspects.

        Strictly preserves rank #1 and all direct anchors; zero repo/symbol hardcoding.
        """
        from ontograph.retrieval.lexical import (
            extract_dir_path_segments,
            extract_query_path_tokens,
            get_cached_repo_path_segment_idf,
        )

        win = [int(i) for i in order[: min(top_window_n, len(order))].tolist()]
        if len(win) <= 3:
            return order
        q_path_toks = extract_query_path_tokens(normalized_query)
        path_idf = get_cached_repo_path_segment_idf(snapshot_id, workspace_id=workspace_id)

        # Infer distinguishing directory cluster prefix dynamically from the candidate window.
        dir_parts_list: list[tuple[str, ...]] = []
        for idx in win:
            parts = tuple(p for p in inputs.paths[idx].replace("\\", "/").split("/")[:-1] if p)
            dir_parts_list.append(parts)
        prefix_depth = 0
        while True:
            segs_at_d = [dp[prefix_depth] for dp in dir_parts_list if len(dp) > prefix_depth]
            if not segs_at_d:
                break
            top_seg = max(set(segs_at_d), key=segs_at_d.count)
            if segs_at_d.count(top_seg) / len(win) >= 0.60:
                prefix_depth += 1
            else:
                break

        def _cluster_of(idx: int) -> str:
            parts = [p for p in inputs.paths[idx].replace("\\", "/").split("/")[:-1] if p]
            if len(parts) > prefix_depth:
                return "/".join(parts[: prefix_depth + 1])
            return "/".join(parts)

        # Build distinctive path aspects (explicit query tokens matching high-IDF dir segments)
        # and rare lexical aspects across the top window.
        lex_df: dict[str, int] = {}
        cand_lex: dict[int, set[str]] = {}
        cand_path_asp: dict[int, set[str]] = {}
        for idx in win:
            fid = inputs.file_ids[idx]
            cand = pool_by_fid.get(fid)
            mterms = set(getattr(cand, "matched_terms", ()) or ())
            cand_lex[idx] = mterms
            for t in mterms:
                lex_df[t] = lex_df.get(t, 0) + 1
            p_asp: set[str] = set()
            if q_path_toks and path_idf:
                for seg in extract_dir_path_segments(inputs.paths[idx]):
                    if path_idf.get(seg, 0.0) < 0.35:
                        continue
                    seg_sing = (
                        seg[:-1]
                        if (len(seg) >= 4 and seg.endswith("s") and not seg.endswith("ss"))
                        else seg
                    )
                    if seg in q_path_toks or seg_sing in q_path_toks:
                        p_asp.add(seg_sing if seg_sing in q_path_toks else seg)
            cand_path_asp[idx] = p_asp

        rare_cut = max(2, int(len(win) * 0.25))
        cand_rare_lex = {
            idx: {t for t in mterms if lex_df.get(t, 0) <= rare_cut}
            for idx, mterms in cand_lex.items()
        }

        has_any_distinct_aspect = len(set().union(*cand_path_asp.values())) >= 2
        if not has_any_distinct_aspect:
            return order

        s_vals = np.asarray([float(scores[idx]) for idx in win], dtype=np.float64)
        s_min = float(np.min(s_vals))
        s_span = max(1e-6, float(np.max(s_vals) - s_min))

        # Preserve rank #1 and all direct anchors in their exact order.
        selected: list[int] = [win[0]]
        selected_set: set[int] = {win[0]}
        for idx in win[1:]:
            if bool(inputs.is_direct_anchor[idx] > 0.5):
                selected.append(idx)
                selected_set.add(idx)

        covered_path: set[str] = set()
        covered_lex: set[str] = set()
        cluster_counts: dict[str, int] = {}
        for idx in selected:
            covered_path |= cand_path_asp[idx]
            covered_lex |= cand_rare_lex[idx]
            ck = _cluster_of(idx)
            if ck:
                cluster_counts[ck] = cluster_counts.get(ck, 0) + 1

        remaining = [idx for idx in win if idx not in selected_set]
        target_k = min(diversify_k, len(win))
        while len(selected) < target_k and remaining:
            best_idx = remaining[0]
            best_key = (-1e9, -1e9, -1)
            for pos, idx in enumerate(remaining):
                s_norm = (float(scores[idx]) - s_min) / s_span
                fid = inputs.file_ids[idx]
                cand = pool_by_fid.get(fid)
                bm25_rk = getattr(cand, "bm25_rank", None)
                strong_lex = bm25_rk is not None and int(bm25_rk) <= 10
                novel_p = cand_path_asp[idx] - covered_path
                novel_l = cand_rare_lex[idx] - covered_lex
                cov_bonus = 0.0
                if strong_lex:
                    cov_bonus = 0.30 * min(2, len(novel_p)) + 0.06 * min(2, len(novel_l))
                ck = _cluster_of(idx)
                c_cnt = cluster_counts.get(ck, 0) if ck else 0
                cluster_pen = 0.0
                if c_cnt >= 1 and not novel_p:
                    cluster_pen = (0.06 if strong_lex else 0.24) * c_cnt
                mmr_val = s_norm + cov_bonus - cluster_pen
                cand_key = (mmr_val, float(scores[idx]), -pos)
                if cand_key > best_key:
                    best_key = cand_key
                    best_idx = idx
            selected.append(best_idx)
            selected_set.add(best_idx)
            remaining.remove(best_idx)
            covered_path |= cand_path_asp[best_idx]
            covered_lex |= cand_rare_lex[best_idx]
            ck = _cluster_of(best_idx)
            if ck:
                cluster_counts[ck] = cluster_counts.get(ck, 0) + 1

        rest = [int(i) for i in order.tolist() if int(i) not in selected_set]
        return np.asarray(selected + rest, dtype=order.dtype)

    def locate(
        self,
        workspace_root: str | Path,
        *,
        query: str,
        mode: RankingMode | str | None = None,
        cache_dir: str | Path | None = None,
        log: str = "",
        explicit_paths: tuple[str, ...] = (),
        explicit_symbols: tuple[str, ...] = (),
        explicit_routes: tuple[str, ...] = (),
        stack_text: str = "",
        log_path: str | None = None,
        authorized_log_roots: tuple[str, ...] = (),
        session_id: str | None = None,
        include_tests: bool = False,
        include_docs: bool = False,
        deadline_ms: float = 1500.0,
        limit: int = 10,
        route_plan: Any | None = None,
        exec_state: Any | None = None,
        cancel_event: threading.Event | None = None,
        deadline_monotonic: float | None = None,
        deterministic_offline: bool | None = None,
    ) -> LocateResult:
        """Backward-compatible live localization entrypoint routed through Phase 4B inputs."""
        inp = DiagnosticInput(
            query=query,
            log=log,
            log_path=log_path,
            stack=stack_text,
            paths=explicit_paths,
            symbols=explicit_symbols,
            routes=explicit_routes,
            session_id=session_id,
            authorized_log_roots=authorized_log_roots,
            include_tests=include_tests,
            include_docs=include_docs,
            deadline_ms=deadline_ms,
            limit=limit,
        )
        return self.locate_input(
            workspace_root,
            inp,
            mode=mode,
            cache_dir=cache_dir,
            route_plan=route_plan,
            exec_state=exec_state,
            cancel_event=cancel_event,
            deadline_monotonic=deadline_monotonic,
            deterministic_offline=deterministic_offline,
        )


__all__ = ["InferenceEngine"]
