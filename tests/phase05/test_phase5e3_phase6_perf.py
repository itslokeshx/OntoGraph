from __future__ import annotations

import math
from pathlib import Path

from ontograph.api import IndexPolicy, SyncOptions, pin_snapshot, sync
from ontograph.context_packing.selection import select_spans
from ontograph.graph.ontology import (
    DIRECTIONAL_RELATION_NAMES,
    RelationFamily,
    relation_family_from_directional,
)
from ontograph.graph.traversal import NeighborHit, neighbors_for_node
from ontograph.retrieval.lexical import resolve_exact_anchors, run_fts_bm25


def _make_repo(tmp_path: Path, name: str, files: dict[str, str]) -> tuple[Path, Path]:
    repo = tmp_path / name
    cache = tmp_path / f"{name}_cache"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    return repo, cache


def test_explain_query_plan_and_anchor_fts_differential_parity(tmp_path: Path) -> None:
    files: dict[str, str] = {
        "src/core/engine.py": "def run_engine(cfg):\n    return cfg['rate']\n",
        "src/sub/engine.py": "def alt_engine(cfg):\n    return cfg['rate'] * 2\n",
        "tests/test_engine.py": "def test_engine():\n    assert run_engine({'rate': 1})\n",
        "docs/engine.md": "# Engine\nrate documentation\n",
    }
    for i in range(90):
        files[f"pkg/mod_{i:03d}.py"] = (
            "from src.core.engine import run_engine\n"
            f"def f_{i}():\n    return run_engine({{'rate': {i}}})\n"
        )
    repo, cache = _make_repo(tmp_path, "p6_parity", files)

    with pin_snapshot(repo, cache_dir=cache) as snap:
        plan_exact = " ".join(
            str(r[3])
            for r in snap.conn.execute(
                "EXPLAIN QUERY PLAN SELECT file_id, path, language, sha256, parse_status "
                "FROM files WHERE path = ?",
                ("src/core/engine.py",),
            ).fetchall()
        )
        assert "SEARCH files USING INDEX" in plan_exact

        m_exact, ov1 = resolve_exact_anchors(snap, explicit_paths=("src/core/engine.py",))
        assert not ov1 and [m.path for m in m_exact] == ["src/core/engine.py"]
        assert not m_exact[0].ambiguous

        m_ws, _ = resolve_exact_anchors(
            snap, stack_frames=((f"{repo}/src/core/engine.py", 1, None, None),)
        )
        assert [m.path for m in m_ws] == ["src/core/engine.py"]

        m_suf, _ = resolve_exact_anchors(
            snap, stack_frames=(("/container/app/src/core/engine.py", 2, None, None),)
        )
        assert [m.path for m in m_suf] == ["src/core/engine.py"]

        m_ci, _ = resolve_exact_anchors(snap, explicit_paths=("SRC/CORE/ENGINE.PY",))
        assert [m.path for m in m_ci] == ["src/core/engine.py"]
        assert m_ci[0].ambiguous is True

        m_base, _ = resolve_exact_anchors(snap, explicit_paths=("engine.py",))
        assert sorted(m.path for m in m_base) == ["src/core/engine.py", "src/sub/engine.py"]
        assert all(m.ambiguous for m in m_base)

        fts_no_td = run_fts_bm25(
            snap, "run_engine rate", limit=20, include_tests=False, include_docs=False
        )
        assert all("tests/" not in h.path and "docs/" not in h.path for h in fts_no_td.hits)
        assert any(h.path == "src/core/engine.py" for h in fts_no_td.hits)
        fts_all = run_fts_bm25(
            snap, "run_engine rate", limit=20, include_tests=True, include_docs=True
        )
        assert len(fts_all.hits) >= len(fts_no_td.hits)


def test_vectorized_hub_neighbors_exact_parity_with_naive_sort(tmp_path: Path) -> None:
    files: dict[str, str] = {"hub.py": "def shared_hub(v):\n    return v\n"}
    for i in range(110):
        files[f"c_{i:03d}.py"] = (
            f"from hub import shared_hub\ndef call_{i}():\n    return shared_hub({i})\n"
        )
    repo, cache = _make_repo(tmp_path, "p6_hub", files)

    with pin_snapshot(repo, cache_dir=cache) as snap:
        row = snap.conn.execute(
            "SELECT node_id FROM nodes WHERE qualname = 'shared_hub' LIMIT 1"
        ).fetchone()
        assert row is not None
        hub_id = int(row[0])
        g = snap.graph
        dense = g.dense_index(hub_id)
        assert dense is not None
        deg_u = g.out_degree(dense) + g.in_degree(dense)
        assert deg_u >= 100

        for direction in ("both", "in", "out"):
            for rels in (None, {RelationFamily.CALLS}):
                fast = neighbors_for_node(
                    g, hub_id, direction=direction, relations=rels, limit=16
                )
                naive: list[NeighborHit] = []
                if direction in ("out", "both"):
                    for pos in range(int(g.indptr[dense]), int(g.indptr[dense + 1])):
                        rid = int(g.edge_type[pos])
                        fam = RelationFamily(rid)
                        if rels is not None and fam not in rels:
                            continue
                        c = float(g.conf[pos])
                        dd = int(g.indices[pos])
                        dv = g.out_degree(dd) + g.in_degree(dd)
                        naive.append(
                            NeighborHit(
                                hub_id,
                                g.db_node_id(dd),
                                rid,
                                DIRECTIONAL_RELATION_NAMES[rid],
                                fam,
                                "out",
                                c,
                                c / math.sqrt((1 + deg_u) * (1 + dv)),
                            )
                        )
                if direction in ("in", "both"):
                    for pos in range(int(g.rev_indptr[dense]), int(g.rev_indptr[dense + 1])):
                        rid = int(g.rev_edge_type[pos])
                        fam = relation_family_from_directional(rid)
                        if rels is not None and fam not in rels:
                            continue
                        c = float(g.rev_conf[pos])
                        sd = int(g.rev_indices[pos])
                        dv = g.out_degree(sd) + g.in_degree(sd)
                        naive.append(
                            NeighborHit(
                                hub_id,
                                g.db_node_id(sd),
                                rid,
                                DIRECTIONAL_RELATION_NAMES[rid],
                                fam,
                                "in",
                                c,
                                c / math.sqrt((1 + deg_u) * (1 + dv)),
                            )
                        )
                naive.sort(
                    key=lambda h: (-h.confidence, -h.dampened_weight, h.directional_id, h.dst_db_id)
                )
                expected = naive[:16]
                assert len(fast) == len(expected)
                for a, b in zip(fast, expected, strict=True):
                    assert (a.src_db_id, a.dst_db_id, a.directional_id, a.direction) == (
                        b.src_db_id,
                        b.dst_db_id,
                        b.directional_id,
                        b.direction,
                    )
                    assert math.isclose(a.confidence, b.confidence, rel_tol=1e-12)
                    assert math.isclose(a.dampened_weight, b.dampened_weight, rel_tol=1e-12)


def test_sync_invalidates_position_fts_and_source_caches(tmp_path: Path) -> None:
    repo, cache = _make_repo(
        tmp_path,
        "p6_cache",
        {"mod.py": "def alpha_token():\n    return 'zyxoldmarker'\n"},
    )
    with pin_snapshot(repo, cache_dir=cache) as s1:
        sels1 = select_spans(s1, ["mod.py"], {"zyxoldmarker", "alpha"}, {})
        assert sels1 and "zyxoldmarker" in sels1[0].render(500)[2]

    (repo / "mod.py").write_text(
        "def alpha_token():\n    return 'qwrnewmarker'\n", encoding="utf-8"
    )
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))

    with pin_snapshot(repo, cache_dir=cache) as s2:
        fts_old = run_fts_bm25(s2, "zyxoldmarker")
        assert not fts_old.hits
        fts_new = run_fts_bm25(s2, "qwrnewmarker")
        assert [h.path for h in fts_new.hits] == ["mod.py"]
        sels2 = select_spans(s2, ["mod.py"], {"qwrnewmarker", "alpha"}, {})
        assert sels2 and "qwrnewmarker" in sels2[0].render(500)[2]
