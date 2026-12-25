"""Production local CPU inference and trained ranker integration (Phase 4A).

All heavy optional ML dependencies (`lightgbm`, `torch`, `safetensors`) are imported lazily
only when their corresponding ranking mode is explicitly invoked. Importing this package
never loads model weights or initializes PyTorch.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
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

_LAZY_MAP: dict[str, tuple[str, str]] = {
    "InferenceConfig": ("ontograph.inference.config", "InferenceConfig"),
    "RankingMode": ("ontograph.inference.config", "RankingMode"),
    "ArtifactVerificationError": ("ontograph.inference.contracts", "ArtifactVerificationError"),
    "CandidateGraphInputs": ("ontograph.inference.contracts", "CandidateGraphInputs"),
    "LocateResult": ("ontograph.inference.contracts", "LocateResult"),
    "ModelHealth": ("ontograph.inference.contracts", "ModelHealth"),
    "RankedCandidate": ("ontograph.inference.contracts", "RankedCandidate"),
    "RankerHealthReport": ("ontograph.inference.contracts", "RankerHealthReport"),
    "RankingMetadata": ("ontograph.inference.contracts", "RankingMetadata"),
    "build_alignment_arrays": ("ontograph.inference.contracts", "build_alignment_arrays"),
    "build_inputs_from_retrieval": ("ontograph.inference.contracts", "build_inputs_from_retrieval"),
    "deterministic_rank_order": ("ontograph.inference.contracts", "deterministic_rank_order"),
    "InferenceEngine": ("ontograph.inference.engine", "InferenceEngine"),
}


def __getattr__(name: str) -> Any:
    spec = _LAZY_MAP.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    mod = importlib.import_module(spec[0])
    val = getattr(mod, spec[1])
    globals()[name] = val
    return val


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
