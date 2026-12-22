"""Production Compact Rel-GATv2-Res CPU inference adapter (lazy PyTorch import)."""

from __future__ import annotations

import contextlib
import time
from typing import Any

import numpy as np

from ontograph.inference.artifacts import (
    VerifiedGNNBundle,
    load_gnn_weights_numpy,
    verify_compact_gnn_bundle,
)
from ontograph.inference.config import (
    EXPECTED_COMPACT_GNN_PARAM_COUNT,
    InferenceConfig,
    resolve_compact_gnn_bundle_dir,
)
from ontograph.inference.contracts import ArtifactVerificationError, CandidateGraphInputs
from ontograph.training.batching import batch_inputs_to_torch, collate_graph_batch
from ontograph.training.gnn import GNNConfig, build_model, count_parameters


class _SingleCaseAdapter:
    """Minimal label-free adapter satisfying `collate_graph_batch` without PackedGraphDataset."""

    def __init__(self, inputs: CandidateGraphInputs) -> None:
        self.instance_id = inputs.query_id
        self.cand_features = inputs.features
        self.cand_to_node = inputs.cand_to_node
        self.node_kinds = inputs.node_kinds
        self.node_file_mask = inputs.node_file_mask
        self.node_to_cand = inputs.node_to_cand
        self.edge_src = inputs.edge_src
        self.edge_dst = inputs.edge_dst
        self.edge_rel = inputs.edge_rel
        self.edge_conf = inputs.edge_conf
        # Unused zero placeholder required by `collate_graph_batch` signature;
        # returned GraphBatchLabels are immediately discarded and never touch model forward.
        self.cand_labels = np.zeros(inputs.num_candidates, dtype=np.int8)

    def get_case(self, _idx: int) -> _SingleCaseAdapter:
        return self


class CompactGNNRanker:
    """Lazy, verified CPU adapter for the Compact Relational GATv2 ranker (`graph` mode)."""

    def __init__(self, config: InferenceConfig) -> None:
        self._config = config
        self._bundle: VerifiedGNNBundle | None = None
        self._gnn_cfg: GNNConfig | None = None
        self._model: Any = None
        self._load_ms: float = 0.0

    @property
    def loaded(self) -> bool:
        return self._model is not None

    @property
    def bundle(self) -> VerifiedGNNBundle | None:
        return self._bundle

    @property
    def gnn_config(self) -> GNNConfig | None:
        return self._gnn_cfg

    @property
    def load_ms(self) -> float:
        return self._load_ms

    def load(self) -> VerifiedGNNBundle:
        """Verify bundle integrity and lazily build & load the CPU PyTorch model."""
        if self._model is not None and self._bundle is not None:
            return self._bundle
        bdir = resolve_compact_gnn_bundle_dir(self._config)
        if bdir is None:
            raise ArtifactVerificationError(
                "Compact GNN model bundle directory not configured or not found"
            )
        t0 = time.perf_counter()
        bundle = verify_compact_gnn_bundle(bdir, self._config)
        weights_np = load_gnn_weights_numpy(bundle)

        try:
            import torch
        except ImportError as exc:
            raise ArtifactVerificationError(
                "Optional dependency 'torch' is not installed"
            ) from exc

        with contextlib.suppress(RuntimeError):
            torch.set_num_threads(self._config.cpu_threads)

        gnn_cfg = GNNConfig.from_dict(bundle.model_config)
        model = build_model(gnn_cfg)
        param_info = count_parameters(model)
        actual_params = int(param_info["trainable_total"])
        if actual_params != bundle.parameter_count:
            raise ArtifactVerificationError(
                f"Instantiated GNN parameter count {actual_params} != manifest "
                f"{bundle.parameter_count}"
            )
        if self._config.require_compact_param_count and (
            actual_params != EXPECTED_COMPACT_GNN_PARAM_COUNT
        ):
            raise ArtifactVerificationError(
                f"Compact GNN parameter count {actual_params} != "
                f"{EXPECTED_COMPACT_GNN_PARAM_COUNT}"
            )

        state_dict = {k: torch.from_numpy(v.copy()) for k, v in weights_np.items()}
        try:
            model.load_state_dict(state_dict, strict=True)
        except Exception as exc:
            raise ArtifactVerificationError(
                f"GNN state_dict validation failed: {exc}"
            ) from exc

        model.eval()
        for param in model.parameters():
            param.requires_grad_(False)
        for name, param in model.named_parameters():
            if not bool(torch.isfinite(param).all().item()):
                raise ArtifactVerificationError(f"Non-finite parameter tensor after load: {name!r}")

        self._bundle = bundle
        self._gnn_cfg = gnn_cfg
        self._model = model
        self._load_ms = (time.perf_counter() - t0) * 1000.0
        return bundle

    def score(self, inputs: CandidateGraphInputs) -> np.ndarray:
        """Score one live query graph reusing exported preprocessor & training batching."""
        inputs.validate()
        bundle = self.load()
        if inputs.num_candidates == 0:
            return np.zeros(0, dtype=np.float32)

        import torch

        assert self._gnn_cfg is not None
        adapter = _SingleCaseAdapter(inputs)
        batch_in, _unused_labels = collate_graph_batch(
            adapter,
            [0],
            bundle.preprocessor,
            relation_mode="typed",
            use_edge_conf=self._gnn_cfg.use_edge_conf,
        )
        t_in = batch_inputs_to_torch(batch_in, torch.device("cpu"))
        with torch.inference_mode():
            out = self._model(t_in)
        scores = np.asarray(out.detach().cpu().numpy(), dtype=np.float32)
        if scores.shape != (inputs.num_candidates,):
            raise RuntimeError(
                f"Compact GNN returned unexpected shape {scores.shape} "
                f"for {inputs.num_candidates} candidates"
            )
        if not np.all(np.isfinite(scores)):
            raise RuntimeError("Compact GNN produced non-finite prediction scores")
        return scores


__all__ = ["CompactGNNRanker"]
