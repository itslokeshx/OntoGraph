"""Regression validation on preserved Phase 1 legacy P0 language fixtures."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from ontograph.api import audit_snapshot, find_symbol, neighbors, pin_snapshot, sync
from ontograph.config import IndexPolicy
from ontograph.graph.ontology import RelationFamily
from ontograph.index.pipeline import SyncOptions


@pytest.mark.parametrize("lang_dir", ["javascript", "typescript", "tsx", "python"])
def test_legacy_p0_fixtures_index_and_audit_cleanly(tmp_path: Path, lang_dir: str) -> None:
    repo = shutil.copytree(Path(__file__).parents[1] / "fixtures" / lang_dir, tmp_path / lang_dir)
    cdir = tmp_path / f"cache_{lang_dir}"
    rep = sync(repo, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)))
    assert rep.indexed_files >= 3
    assert rep.failed_files == 0
    assert rep.distinct_canonical_edges > 0

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        aud = audit_snapshot(snap, verify_sources=True, reparse=True)
        assert aud["valid"] is True, aud["failures"]
        assert aud["byte_recovery_pct"] == 100.0


def test_legacy_python_fixture_resolution_and_recursion(tmp_path: Path) -> None:
    repo = shutil.copytree(Path(__file__).parents[1] / "fixtures/python", tmp_path / "py")
    cdir = tmp_path / "cache_py"
    sync(repo, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)))

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        app_nodes = find_symbol(snap, "file:app.py")
        assert len(app_nodes) == 1
        imp_nbrs = neighbors(
            snap,
            app_nodes[0].node_id,
            direction="out",
            relations={RelationFamily.IMPORTS},
        )
        assert {n.dst_file_path for n in imp_nbrs} == {"utils.py", "pkg/sub.py"}

        rec = find_symbol(snap, "recurse")
        assert len(rec) == 1
        rec_calls = neighbors(
            snap, rec[0].node_id, direction="out", relations={RelationFamily.CALLS}
        )
        assert [n.dst_qualname for n in rec_calls] == ["recurse"]

        process = find_symbol(snap, "process")[0]
        proc_calls = {
            n.dst_qualname
            for n in neighbors(
                snap, process.node_id, direction="out", relations={RelationFamily.CALLS}
            )
        }
        assert "Handler.finalize" in proc_calls
        assert "normalize" in proc_calls
        assert "Handler.process.inner" in proc_calls
        # Ambiguous shared_op across dup_a/dup_b MUST NOT create a trusted edge
        assert "shared_op" not in proc_calls
