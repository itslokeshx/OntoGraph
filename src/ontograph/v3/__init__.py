"""OntoGraph V3 reversible configuration switches and package exports.

Legacy route (`v3_engine=False`) remains the default until live pilot gates justify
promotion. Enable the complete V3 candidate pipeline via `ONTOGRAPH_V3_ENGINE=1`,
`MCPServerConfig(v3_engine=True)`, CLI `--v3-engine`, or `override_v3_config(...)`.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class V3Config:
    """Reversible feature switches for OntoGraph V3 components."""

    v3_engine: bool = False
    v3_use_gnn: bool = True
    v3_semantic: bool = False
    v3_trace: bool = True
    v3_host_fast_path: bool = False


def default_v3_config_from_env() -> V3Config:
    """Build V3Config honoring environment overrides while keeping legacy default off."""
    return V3Config(
        v3_engine=_env_flag("ONTOGRAPH_V3_ENGINE", False),
        v3_use_gnn=_env_flag("ONTOGRAPH_V3_USE_GNN", True),
        v3_semantic=_env_flag("ONTOGRAPH_V3_SEMANTIC", False),
        v3_trace=_env_flag("ONTOGRAPH_V3_TRACE", True),
        v3_host_fast_path=_env_flag("ONTOGRAPH_V3_HOST_FAST_PATH", False),
    )


_ACTIVE_V3_CONFIG: ContextVar[V3Config | None] = ContextVar(
    "ontograph_active_v3_config", default=None
)


def active_v3_config() -> V3Config:
    """Return active V3 configuration (ContextVar override or environment default)."""
    cfg = _ACTIVE_V3_CONFIG.get()
    return cfg if cfg is not None else default_v3_config_from_env()


@contextmanager
def override_v3_config(config: V3Config) -> Iterator[V3Config]:
    """Temporarily override V3 configuration (for tests, ablations, and explicit calls)."""
    tok = _ACTIVE_V3_CONFIG.set(config)
    try:
        yield config
    finally:
        _ACTIVE_V3_CONFIG.reset(tok)


__all__ = [
    "V3Config",
    "active_v3_config",
    "default_v3_config_from_env",
    "override_v3_config",
]
