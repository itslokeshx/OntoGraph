"""Production local CPU inference and trained ranker integration (Phase 4A).

All heavy optional ML dependencies (`lightgbm`, `torch`, `safetensors`) are imported lazily
only when their corresponding ranking mode is explicitly invoked. Importing this package
never loads model weights or initializes PyTorch.
"""

from __future__ import annotations

from ontograph.inference.config import InferenceConfig, RankingMode
from ontograph.inference.contracts import (
    ArtifactVerificationError,
    CandidateGraphInputs,
    LocateResult,
    ModelHealth,
    RankedCandidate,
    RankerHealthReport,
    RankingMetadata,
    build_alignment_arrays,
    build_inputs_from_retrieval,
    deterministic_rank_order,
)
from ontograph.inference.engine import InferenceEngine

__all__ = [
    "ArtifactVerificationError",
    "CandidateGraphInputs",
    "InferenceConfig",
    "InferenceEngine",
    "LocateResult",
    "ModelHealth",
    "RankedCandidate",
    "RankerHealthReport",
    "RankingMetadata",
    "RankingMode",
    "build_alignment_arrays",
    "build_inputs_from_retrieval",
    "deterministic_rank_order",
]
