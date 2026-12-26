"""Typed configuration and provenance constants for Phase 4A production inference."""

from __future__ import annotations

import importlib.resources as importlib_resources
import os
import sys
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

# Frozen training provenance recorded from Phase 3 exports.
# Runtime schema compatibility is always derived from actual code constants in
# `ontograph.retrieval.features`, `ontograph.graph.ontology`, and `ontograph.training.schema`.
EXPECTED_TRAINING_COMMIT = "ddcfaf36e4d2451731d166d799b989f1b950115d"
EXPECTED_TRAINING_DATASET_DIGEST = (
    "c48d1f6c8771c38b3717c037f9575b109b7522cbae59ad2210b5516e29a8ecb1"
)

DEFAULT_LIGHTGBM_BUNDLE_REL = Path("lightgbm_lambdamart_s42_tuned")
DEFAULT_COMPACT_GNN_BUNDLE_REL = Path("compact_typed_s42_full_v1")
DEFAULT_MODELS_SUBDIR = Path("artifacts/models")

EXPECTED_LIGHTGBM_MODEL_FAMILY = "lightgbm_lambdamart"
EXPECTED_LIGHTGBM_MODEL_ID = "lightgbm_lambdamart_s42_tuned"
EXPECTED_LIGHTGBM_BEST_ITERATION = 366

EXPECTED_COMPACT_GNN_MODEL_ID = "compact_typed_s42_full_v1"
EXPECTED_COMPACT_GNN_ARCH = "RelGATv2Reranker"
EXPECTED_COMPACT_GNN_VARIANT = "compact"
EXPECTED_COMPACT_GNN_PARAM_COUNT = 126_151
EXPECTED_COMPACT_GNN_WEIGHTS_SIZE_BYTES = 523_908

DEFAULT_MAX_ARTIFACT_BYTES = 2 * 1024 * 1024  # 2 MiB target per selected production model
DEFAULT_CPU_THREADS = 2


class RankingMode(StrEnum):
    """Production ranking modes supported by OntoGraph Phase 4A."""

    AUTO = "auto"
    FAST = "fast"
    GRAPH = "graph"
    LIGHT = "light"


@dataclass(frozen=True)
class InferenceConfig:
    """Configuration for lazy, verified local CPU ranker inference."""

    default_mode: RankingMode = RankingMode.AUTO
    model_root: Path | None = None
    lightgbm_bundle_dir: Path | None = None
    compact_gnn_bundle_dir: Path | None = None
    prefer_safetensors: bool = False
    cpu_threads: int = DEFAULT_CPU_THREADS
    require_expected_training_digest: bool = True
    require_compact_param_count: bool = True
    max_artifact_bytes: int = DEFAULT_MAX_ARTIFACT_BYTES
    allow_gnn: bool = True
    max_gnn_nodes: int | None = None
    max_gnn_edges: int | None = None
    enable_lifted_graph: bool = True
    enable_lifted_ppr: bool = True
    graph_rrf_weight: float = 0.0
    enable_v2_semantic: bool = True
    enable_bounded_semantic: bool = True
    max_semantic_candidates: int = 192
    adaptive_routing: bool = True

    def validate(self) -> None:
        if self.cpu_threads < 1 or self.cpu_threads > 32:
            raise ValueError(f"cpu_threads must be in [1, 32], got {self.cpu_threads}")
        if self.max_artifact_bytes < 1024:
            raise ValueError(
                f"max_artifact_bytes must be >= 1024, got {self.max_artifact_bytes}"
            )
        if self.max_gnn_nodes is not None and self.max_gnn_nodes < 0:
            raise ValueError(f"max_gnn_nodes must be >= 0, got {self.max_gnn_nodes}")
        if self.max_gnn_edges is not None and self.max_gnn_edges < 0:
            raise ValueError(f"max_gnn_edges must be >= 0, got {self.max_gnn_edges}")


def _trusted_user_models_roots() -> list[Path]:
    roots: list[Path] = []
    env_home = os.environ.get("ONTOGRAPH_HOME")
    if env_home:
        roots.append(Path(env_home).expanduser() / "models")
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            roots.append(Path(local_app) / "ontograph" / "models")
    xdg = os.environ.get("XDG_DATA_HOME")
    roots.append(
        (Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share"))
        / "ontograph"
        / "models"
    )
    return roots


def _bundled_models_root() -> Path | None:
    try:
        res = importlib_resources.files("ontograph.data.models")
        cand = Path(str(res))
        if cand.is_dir():
            return cand
    except Exception:
        return None
    return None


def _allow_cwd_models() -> bool:
    return os.environ.get("ONTOGRAPH_ALLOW_CWD_MODELS", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def _find_default_models_root(explicit_root: Path | None) -> Path | None:
    if explicit_root is not None:
        return explicit_root
    env_root = os.environ.get("ONTOGRAPH_MODELS_DIR")
    if env_root:
        return Path(env_root).expanduser()
    for root in _trusted_user_models_roots():
        if root.is_dir():
            return root
    bundled = _bundled_models_root()
    if bundled is not None:
        return bundled
    if _allow_cwd_models():
        cwd_cand = Path.cwd() / DEFAULT_MODELS_SUBDIR
        if cwd_cand.is_dir():
            return cwd_cand
    return None


def resolve_lightgbm_bundle_dir(config: InferenceConfig) -> Path | None:
    """Resolve the tuned LightGBM bundle directory without untrusted cwd overrides."""
    if config.lightgbm_bundle_dir is not None:
        return config.lightgbm_bundle_dir
    env_dir = os.environ.get("ONTOGRAPH_LIGHTGBM_MODEL_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    if config.model_root is not None:
        return config.model_root / DEFAULT_LIGHTGBM_BUNDLE_REL
    env_root = os.environ.get("ONTOGRAPH_MODELS_DIR")
    if env_root:
        return Path(env_root).expanduser() / DEFAULT_LIGHTGBM_BUNDLE_REL
    for root in _trusted_user_models_roots():
        cand = root / DEFAULT_LIGHTGBM_BUNDLE_REL
        if cand.is_dir():
            return cand
    pkg_cand = Path(__file__).resolve().parents[3] / DEFAULT_MODELS_SUBDIR / (
        DEFAULT_LIGHTGBM_BUNDLE_REL
    )
    if pkg_cand.is_dir():
        return pkg_cand
    if _allow_cwd_models():
        cwd_cand = Path.cwd() / DEFAULT_MODELS_SUBDIR / DEFAULT_LIGHTGBM_BUNDLE_REL
        if cwd_cand.is_dir():
            return cwd_cand
    return None


def resolve_compact_gnn_bundle_source(config: InferenceConfig) -> tuple[Path | None, str]:
    """Resolve Compact Rel-GATv2 bundle path and provenance source label deterministically."""
    if config.compact_gnn_bundle_dir is not None:
        return config.compact_gnn_bundle_dir, "explicit_bundle_override"
    env_dir = os.environ.get("ONTOGRAPH_COMPACT_GNN_MODEL_DIR")
    if env_dir:
        return Path(env_dir).expanduser(), "env_bundle_override"
    if config.model_root is not None:
        return config.model_root / DEFAULT_COMPACT_GNN_BUNDLE_REL, "explicit_model_root"
    env_root = os.environ.get("ONTOGRAPH_MODELS_DIR")
    if env_root:
        return Path(env_root).expanduser() / DEFAULT_COMPACT_GNN_BUNDLE_REL, "env_model_root"
    for root in _trusted_user_models_roots():
        cand = root / DEFAULT_COMPACT_GNN_BUNDLE_REL
        if cand.is_dir():
            return cand, "trusted_user_models"
    bundled = _bundled_models_root()
    if bundled is not None:
        cand = bundled / DEFAULT_COMPACT_GNN_BUNDLE_REL
        if cand.is_dir():
            return cand, "bundled_package"
    if _allow_cwd_models():
        cwd_cand = Path.cwd() / DEFAULT_MODELS_SUBDIR / DEFAULT_COMPACT_GNN_BUNDLE_REL
        if cwd_cand.is_dir():
            return cwd_cand, "cwd_dev_opt_in"
    return None, "missing"


def resolve_compact_gnn_bundle_dir(config: InferenceConfig) -> Path | None:
    """Resolve the Compact Rel-GATv2 bundle directory without untrusted cwd overrides."""
    bdir, _source = resolve_compact_gnn_bundle_source(config)
    return bdir


__all__ = [
    "DEFAULT_COMPACT_GNN_BUNDLE_REL",
    "DEFAULT_CPU_THREADS",
    "DEFAULT_LIGHTGBM_BUNDLE_REL",
    "DEFAULT_MAX_ARTIFACT_BYTES",
    "DEFAULT_MODELS_SUBDIR",
    "EXPECTED_COMPACT_GNN_ARCH",
    "EXPECTED_COMPACT_GNN_MODEL_ID",
    "EXPECTED_COMPACT_GNN_PARAM_COUNT",
    "EXPECTED_COMPACT_GNN_VARIANT",
    "EXPECTED_COMPACT_GNN_WEIGHTS_SIZE_BYTES",
    "EXPECTED_LIGHTGBM_BEST_ITERATION",
    "EXPECTED_LIGHTGBM_MODEL_FAMILY",
    "EXPECTED_LIGHTGBM_MODEL_ID",
    "EXPECTED_TRAINING_COMMIT",
    "EXPECTED_TRAINING_DATASET_DIGEST",
    "InferenceConfig",
    "RankingMode",
    "resolve_compact_gnn_bundle_dir",
    "resolve_compact_gnn_bundle_source",
    "resolve_lightgbm_bundle_dir",
]
