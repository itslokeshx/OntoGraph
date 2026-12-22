"""Unified Phase 4A production inference engine with explicit fallback and health reporting."""

from __future__ import annotations

import threading
import time
from pathlib import Path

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
    CandidateGraphInputs,
    LocateResult,
    ModelHealth,
    RankedCandidate,
    RankerHealthReport,
    RankingMetadata,
    build_inputs_from_retrieval,
    deterministic_rank_order,
)
from ontograph.inference.gnn_ranker import CompactGNNRanker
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
from ontograph.retrieval.service import RetrievalService
from ontograph.training.features import compute_c1_baseline_score
from ontograph.workspace import WorkspaceJail


class InferenceEngine:
    """Thread-safe, lazy-loading local CPU inference engine for OntoGraph (`fast|graph|light`).

    Fallback contract:
      - `light`: deterministic `C1` floor only (never loads ML artifacts or PyTorch).
      - `fast`:  `lgb_tuned` -> `light` (never imports PyTorch).
      - `graph`: `compact_gnn` -> `lgb_tuned` -> `light`.
    """

    def __init__(
        self,
        config: InferenceConfig | None = None,
        *,
        input_limits: InputLimits | None = None,
    ) -> None:
        self.config = config if config is not None else InferenceConfig()
        self.config.validate()
        self._lock = threading.Lock()
        self._lgb = LightGBMRanker(self.config)
        self._gnn = CompactGNNRanker(self.config)
        self._retrieval = RetrievalService()
        self._input_processor = InputProcessor(limits=input_limits)

    def _run_light(
        self,
        inputs: CandidateGraphInputs,
        *,
        requested_mode: RankingMode,
        degraded: bool,
        fallback_reason: str | None,
        ranking_t0: float,
    ) -> tuple[np.ndarray, RankingMetadata]:
        scores = (
            compute_c1_baseline_score(inputs.features)
            if inputs.num_candidates > 0
            else np.zeros(0, dtype=np.float32)
        )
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
        )
        return scores, meta

    def _try_lightgbm(
        self,
        inputs: CandidateGraphInputs,
        *,
        requested_mode: RankingMode,
        prior_reason: str | None,
        ranking_t0: float,
    ) -> tuple[np.ndarray, RankingMetadata]:
        with self._lock:
            was_loaded = self._lgb.loaded
            scores = self._lgb.score(inputs)
            bundle = self._lgb.bundle
            load_ms = 0.0 if was_loaded else self._lgb.load_ms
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
        )
        return scores, meta

    def _try_compact_gnn(
        self,
        inputs: CandidateGraphInputs,
        *,
        requested_mode: RankingMode,
        ranking_t0: float,
    ) -> tuple[np.ndarray, RankingMetadata]:
        with self._lock:
            was_loaded = self._gnn.loaded
            scores = self._gnn.score(inputs)
            bundle = self._gnn.bundle
            gnn_cfg = self._gnn.gnn_config
            load_ms = 0.0 if was_loaded else self._gnn.load_ms
        assert bundle is not None and gnn_cfg is not None
        elapsed_ms = (time.perf_counter() - ranking_t0) * 1000.0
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
        )
        return scores, meta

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

        if req_mode == RankingMode.LIGHT:
            return self._run_light(
                inputs,
                requested_mode=req_mode,
                degraded=False,
                fallback_reason=None,
                ranking_t0=t0,
            )

        if req_mode == RankingMode.FAST:
            try:
                return self._try_lightgbm(
                    inputs,
                    requested_mode=req_mode,
                    prior_reason=None,
                    ranking_t0=t0,
                )
            except Exception as exc:
                reason = f"fast_unavailable:{type(exc).__name__}:{str(exc)[:160]}"
                return self._run_light(
                    inputs,
                    requested_mode=req_mode,
                    degraded=True,
                    fallback_reason=reason,
                    ranking_t0=t0,
                )

        # req_mode == RankingMode.GRAPH: Compact GNN -> LightGBM -> deterministic light
        gnn_err: str | None = None
        try:
            return self._try_compact_gnn(
                inputs,
                requested_mode=req_mode,
                ranking_t0=t0,
            )
        except Exception as exc:
            gnn_err = f"graph_unavailable:{type(exc).__name__}:{str(exc)[:140]}"

        try:
            return self._try_lightgbm(
                inputs,
                requested_mode=req_mode,
                prior_reason=gnn_err,
                ranking_t0=t0,
            )
        except Exception as exc:
            full_reason = f"{gnn_err};fast_unavailable:{type(exc).__name__}:{str(exc)[:120]}"
            return self._run_light(
                inputs,
                requested_mode=req_mode,
                degraded=True,
                fallback_reason=full_reason,
                ranking_t0=t0,
            )

    def health(self) -> dict[str, RankerHealthReport]:
        """Inspect artifact verification readiness without loading PyTorch or LightGBM."""
        reports: dict[str, RankerHealthReport] = {
            RankingMode.LIGHT.value: RankerHealthReport(
                mode=RankingMode.LIGHT.value,
                model_id="deterministic_c1",
                health_status=ModelHealth.READY,
                bundle_dir=None,
                loaded=True,
                reason=None,
                artifact_size_bytes=0,
            )
        }

        lgb_dir = resolve_lightgbm_bundle_dir(self.config)
        try:
            if lgb_dir is None:
                raise FileNotFoundError("LightGBM bundle dir not configured or not found")
            lb = verify_lightgbm_bundle(lgb_dir, self.config)
            reports[RankingMode.FAST.value] = RankerHealthReport(
                mode=RankingMode.FAST.value,
                model_id=lb.model_id,
                health_status=ModelHealth.READY,
                bundle_dir=str(lb.bundle_dir),
                loaded=self._lgb.loaded,
                reason=None,
                artifact_size_bytes=lb.model_size_bytes,
            )
        except Exception as exc:
            reports[RankingMode.FAST.value] = RankerHealthReport(
                mode=RankingMode.FAST.value,
                model_id="lightgbm_lambdamart_s42_tuned",
                health_status=ModelHealth.UNAVAILABLE,
                bundle_dir=str(lgb_dir) if lgb_dir is not None else None,
                loaded=self._lgb.loaded,
                reason=f"{type(exc).__name__}:{str(exc)[:160]}",
            )

        gnn_dir = resolve_compact_gnn_bundle_dir(self.config)
        try:
            if gnn_dir is None:
                raise FileNotFoundError("Compact GNN bundle dir not configured or not found")
            gb = verify_compact_gnn_bundle(gnn_dir, self.config)
            reports[RankingMode.GRAPH.value] = RankerHealthReport(
                mode=RankingMode.GRAPH.value,
                model_id=gb.model_id,
                health_status=ModelHealth.READY,
                bundle_dir=str(gb.bundle_dir),
                loaded=self._gnn.loaded,
                reason=None,
                artifact_size_bytes=gb.weights_size_bytes,
            )
        except Exception as exc:
            reports[RankingMode.GRAPH.value] = RankerHealthReport(
                mode=RankingMode.GRAPH.value,
                model_id="compact_typed_s42_full_v1",
                health_status=ModelHealth.UNAVAILABLE,
                bundle_dir=str(gnn_dir) if gnn_dir is not None else None,
                loaded=self._gnn.loaded,
                reason=f"{type(exc).__name__}:{str(exc)[:160]}",
            )

        return reports

    def locate_input(
        self,
        workspace_root: str | Path,
        diagnostic_input: DiagnosticInput,
        *,
        mode: RankingMode | str | None = None,
        cache_dir: str | Path | None = None,
    ) -> LocateResult:
        """Process untrusted input safely (Phase 4B), retrieve, and rank (Phase 4A).

        Never auto-authorizes `log_path.parent`; local log files are permitted strictly inside
        `workspace_root` or explicitly configured `diagnostic_input.authorized_log_roots`.
        """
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

        deadline_mono = time.monotonic() + (diagnostic_input.deadline_ms / 1000.0)
        processed = self._input_processor.process(
            diagnostic_input,
            workspace_root=canon_ws,
            deadline_monotonic=deadline_mono,
        )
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

        verified_log_path = processed.source_provenance.get("verified_log_path")
        # User assertions stay distinct; extracted evidence flows via precompiled_diagnostics
        # so the large diagnostic input is never compiled twice.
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
            profile=RetrievalProfile.DEFAULT,
            include_tests=diagnostic_input.include_tests,
            include_docs=diagnostic_input.include_docs,
            enable_semantic=False,
            deadline_ms=diagnostic_input.deadline_ms,
            limit=max(1, min(200, int(diagnostic_input.limit))),
        )
        t_ret = time.perf_counter()
        resp, _packed, feat_bundle = self._retrieval.retrieve(
            req,
            emit_projection=True,
            emit_features=True,
            include_reverse_edges=True,
            deterministic_offline=True,
            precompiled_diagnostics=processed.compiled_diagnostics,
        )
        retrieval_ms = (time.perf_counter() - t_ret) * 1000.0

        degraded_base = list(resp.degraded_reasons)
        for w in processed.warnings:
            if w not in degraded_base:
                degraded_base.append(w)

        if feat_bundle is None:
            _, rmeta = self.rank(_empty_inputs(resp.request_id), mode=req_mode)
            total_ms = (time.perf_counter() - t_total) * 1000.0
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
        scores, rmeta = self.rank(inputs, mode=req_mode)
        base_scores = (
            compute_c1_baseline_score(inputs.features)
            if inputs.num_candidates > 0
            else np.zeros(0, dtype=np.float32)
        )
        order = deterministic_rank_order(scores)
        pool_by_fid = {c.file_id: c for c in resp.full_pool}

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
        return self.locate_input(workspace_root, inp, mode=mode, cache_dir=cache_dir)


__all__ = ["InferenceEngine"]
