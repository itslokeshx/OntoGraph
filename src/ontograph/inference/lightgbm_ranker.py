"""Production LightGBM LambdaMART CPU inference adapter (zero PyTorch dependency)."""

from __future__ import annotations

import time
from typing import Any

import numpy as np

from ontograph.inference.artifacts import VerifiedLightGBMBundle, verify_lightgbm_bundle
from ontograph.inference.config import InferenceConfig, resolve_lightgbm_bundle_dir
from ontograph.inference.contracts import ArtifactVerificationError, CandidateGraphInputs
from ontograph.training.features import enforce_direct_anchor_protection
from ontograph.training.schema import FEATURE_DIM


class LightGBMRanker:
    """Lazy, verified CPU adapter for the tuned LightGBM LambdaMART ranker (`fast` mode)."""

    def __init__(self, config: InferenceConfig) -> None:
        self._config = config
        self._bundle: VerifiedLightGBMBundle | None = None
        self._booster: Any = None
        self._load_ms: float = 0.0

    @property
    def loaded(self) -> bool:
        return self._booster is not None

    @property
    def bundle(self) -> VerifiedLightGBMBundle | None:
        return self._bundle

    @property
    def load_ms(self) -> float:
        return self._load_ms

    def load(self) -> VerifiedLightGBMBundle:
        """Verify bundle integrity and lazily load the native LightGBM text booster."""
        if self._booster is not None and self._bundle is not None:
            return self._bundle
        bdir = resolve_lightgbm_bundle_dir(self._config)
        if bdir is None:
            raise ArtifactVerificationError(
                "LightGBM model bundle directory not configured or not found"
            )
        t0 = time.perf_counter()
        bundle = verify_lightgbm_bundle(bdir, self._config)
        try:
            import lightgbm as lgb
        except ImportError as exc:
            raise ArtifactVerificationError(
                "Optional dependency 'lightgbm' is not installed"
            ) from exc

        if not bundle.model_text:
            raise ArtifactVerificationError(
                "Verified LightGBM bundle missing in-memory model text "
                f"for {bundle.model_path.name}"
            )
        try:
            booster = lgb.Booster(model_str=bundle.model_text)
        except Exception as exc:
            raise ArtifactVerificationError(
                f"Failed to load LightGBM model string for {bundle.model_path.name}: {exc}"
            ) from exc

        if int(booster.num_feature()) != FEATURE_DIM:
            raise ArtifactVerificationError(
                f"LightGBM booster feature count {booster.num_feature()} != {FEATURE_DIM}"
            )
        if bundle.best_iteration > int(booster.num_trees()):
            raise ArtifactVerificationError(
                f"LightGBM best_iteration {bundle.best_iteration} exceeds "
                f"num_trees {booster.num_trees()}"
            )

        self._bundle = bundle
        self._booster = booster
        self._load_ms = (time.perf_counter() - t0) * 1000.0
        return bundle

    def score(self, inputs: CandidateGraphInputs) -> np.ndarray:
        """Score raw unnormalized `features-v1` rows without GNN preprocessing."""
        inputs.validate()
        bundle = self.load()
        if inputs.num_candidates == 0:
            return np.zeros(0, dtype=np.float32)
        raw_preds = self._booster.predict(
            inputs.features,
            num_iteration=bundle.best_iteration,
            num_threads=self._config.cpu_threads,
        )
        scores = np.asarray(raw_preds, dtype=np.float32)
        if scores.shape != (inputs.num_candidates,):
            raise RuntimeError(
                f"LightGBM returned unexpected shape {scores.shape} "
                f"for {inputs.num_candidates} candidates"
            )
        if not np.all(np.isfinite(scores)):
            raise RuntimeError("LightGBM produced non-finite prediction scores")
        if bundle.protect_direct_anchors:
            scores = enforce_direct_anchor_protection(scores, inputs.is_direct_anchor)
        return scores


__all__ = ["LightGBMRanker"]
