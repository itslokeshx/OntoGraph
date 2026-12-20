"""Verify canonical equivalence between incremental and fresh repository indexes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ontograph.config import IndexPolicy
from ontograph.index.incremental import canonical_dump
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.snapshots import pin_snapshot


def compare_incremental_vs_fresh(
    repo: Path,
    inc_cache: Path,
    fresh_cache: Path,
    *,
    policy: IndexPolicy | None = None,
    base_commit: str | None = None,
) -> dict[str, Any]:
    """Build a fresh index from scratch and compare canonical_dump against incremental cache."""
    pol = policy or IndexPolicy()
    sync_workspace(
        repo,
        SyncOptions(policy=pol, base_commit=base_commit, cache_dir=fresh_cache, force=True),
    )
    with (
        pin_snapshot(repo, cache_dir=inc_cache) as s_inc,
        pin_snapshot(repo, cache_dir=fresh_cache) as s_fresh,
    ):
        dump_inc = canonical_dump(s_inc.conn, s_inc.graph)
        dump_fresh = canonical_dump(s_fresh.conn, s_fresh.graph)

    diffs = [
        section
        for section in dump_fresh
        if dump_inc.get(section) != dump_fresh.get(section)
    ]
    return {
        "equivalent": len(diffs) == 0,
        "mismatched_sections": diffs,
        "inc_counts": {k: len(v) for k, v in dump_inc.items()},
        "fresh_counts": {k: len(v) for k, v in dump_fresh.items()},
    }
