"""Shared Phase 3D-3F training infrastructure (LightGBM & Relational GATv2).

Core modules (`schema`, `dataset`, `features`, `metrics`, `batching`, `evaluation`)
depend only on Python stdlib + NumPy/SciPy so they stay importable in the lightweight
core OntoGraph environment. Optional ML modules (`lightgbm_ranker`, `gnn`, `losses`,
`checkpoints`, `trainer`, `export`) import `lightgbm`, `torch`, `safetensors`, or `yaml`
lazily at call time.
"""

from __future__ import annotations

__all__ = [
    "batching",
    "checkpoints",
    "dataset",
    "evaluation",
    "export",
    "features",
    "gnn",
    "lightgbm_ranker",
    "losses",
    "metrics",
    "schema",
    "trainer",
]
