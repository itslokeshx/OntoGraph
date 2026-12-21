"""Failing-first regression tests for Phase 3B Step 2 projection & export repairs."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.graph.ontology import NodeKind, RelationFamily, reverse_relation_id
from ontograph.retrieval.contracts import GraphProjection, ProtectionKind, RetrievalRequest
from ontograph.retrieval.discovery import (
    MAX_PROJECTION_EDGES,
    MAX_PROJECTION_NODES,
    build_graph_projection,
)
from ontograph.retrieval.features import (
    FEATURE_SCHEMA_DIGEST,
    load_feature_bundle,
    save_feature_bundle,
)
from ontograph.retrieval.service import RetrievalService
from ontograph.snapshots import pin_snapshot


def _build_repo(tmp_path: Path, name: str, files: dict[str, str]) -> tuple[Path, Path]:
    repo = tmp_path / name
    cache = tmp_path / f"{name}_cache"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, txt in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    return repo, cache


def test_projection_nodes_sorted_and_protected_anchors_preserved_past_448(tmp_path: Path) -> None:
    """When pool exceeds 448 files, direct anchors survive and node order is sorted."""
    files: dict[str, str] = {}
    for i in range(470):
        files[f"src/m_{i:03d}.py"] = f"def alpha_{i}():\n    return {i}\n"
    anchor_path = "src/zzz_critical_anchor.py"
    files[anchor_path] = "def rare_symbol_xyz():\n    return 999\n"

    repo, cache = _build_repo(tmp_path, "proj_cap", files)
    with pin_snapshot(repo, cache_dir=cache) as snap:
        rows = snap.conn.execute("SELECT file_id, path FROM files ORDER BY path ASC").fetchall()
        fid_by_path = {str(r[1]): int(r[0]) for r in rows}
        anchor_fid = fid_by_path[anchor_path]

        # Place anchor at the very end to simulate low lexical rank if unordered.
        all_fids = [int(r[0]) for r in rows if int(r[0]) != anchor_fid] + [anchor_fid]
        proj = build_graph_projection(
            snap,
            all_fids,
            protected_file_ids=(anchor_fid,),
            max_nodes=MAX_PROJECTION_NODES,
            max_edges=MAX_PROJECTION_EDGES,
        )
        assert anchor_fid in proj.selected_file_ids
        assert len(proj.node_db_ids) <= MAX_PROJECTION_NODES

        # Dense ordering must strictly satisfy (file_mask desc, node_id asc).
        keys = list(zip(proj.file_mask, proj.node_db_ids, strict=True))
        assert keys == sorted(keys, key=lambda pair: (-pair[0], pair[1]))

        # node_file_ids must align 1:1 with node_db_ids and match selected_file_ids for FILE nodes.
        assert len(proj.node_file_ids) == len(proj.node_db_ids)
        assert len(proj.node_keys) == len(proj.node_db_ids)
        file_node_fids = tuple(
            nfid
            for nfid, fm in zip(proj.node_file_ids, proj.file_mask, strict=True)
            if fm == 1
        )
        assert file_node_fids == proj.selected_file_ids


def test_projection_preserves_protected_anchors_in_service_retrieve(tmp_path: Path) -> None:
    """RetrievalService.retrieve keeps direct anchors inside projection even past 448 hits."""
    files: dict[str, str] = {}
    for i in range(480):
        files[f"src/d_{i:03d}.py"] = (
            f"def common_handler_{i}():\n"
            + ("    # shared payment retry token\n" * 4)
            + "    return 1\n"
        )
    anchor_rel = "src/zz_direct_anchor.py"
    files[anchor_rel] = "def anchor_only():\n    return 'ok'\n"

    repo, cache = _build_repo(tmp_path, "svc_anchor_proj", files)
    svc = RetrievalService()
    resp, _packed, bundle = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            query_text="shared payment retry token",
            explicit_paths=(anchor_rel,),
            limit=5,
        ),
        explicit_broaden=True,
        broaden_cap=500,
        emit_projection=True,
        emit_features=True,
    )
    assert resp.graph_projection is not None
    assert bundle is not None
    anchor_cand = next(c for c in resp.full_pool if c.path == anchor_rel)
    assert anchor_cand.protection == ProtectionKind.DIRECT_ANCHOR
    assert anchor_cand.file_id in resp.graph_projection.selected_file_ids
    assert anchor_cand.in_projected_graph is True

    # Verify repeated calls produce identical projection arrays and feature matrix.
    resp2, _packed2, bundle2 = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            query_text="shared payment retry token",
            explicit_paths=(anchor_rel,),
            limit=5,
        ),
        explicit_broaden=True,
        broaden_cap=500,
        emit_projection=True,
        emit_features=True,
    )
    assert resp2.graph_projection == resp.graph_projection
    assert bundle2 is not None
    assert np.array_equal(bundle["features"], bundle2["features"])


class _FakeGraphReader:
    def __init__(
        self,
        node_ids: list[int],
        edges: list[tuple[int, int, int, float]],
    ) -> None:
        self._db_to_dense = {nid: i for i, nid in enumerate(node_ids)}
        self.node_ids = np.asarray(node_ids, dtype="<u8")
        adj: list[list[tuple[int, int, float]]] = [[] for _ in node_ids]
        for s_db, d_db, rel, conf in edges:
            adj[self._db_to_dense[s_db]].append((self._db_to_dense[d_db], rel, conf))
        indptr = [0]
        indices: list[int] = []
        edge_type: list[int] = []
        confs: list[float] = []
        for nbrs in adj:
            nbrs.sort(key=lambda t: (t[1], t[0]))
            for dst_d, rel, conf in nbrs:
                indices.append(dst_d)
                edge_type.append(rel)
                confs.append(conf)
            indptr.append(len(indices))
        self.indptr = np.asarray(indptr, dtype="<u8")
        self.indices = np.asarray(indices, dtype="<u4")
        self.edge_type = np.asarray(edge_type, dtype="u1")
        self.conf = np.asarray(confs, dtype="<f4")

    def dense_index(self, db_node_id: int) -> int | None:
        return self._db_to_dense.get(db_node_id)

    def db_node_id(self, dense_idx: int) -> int:
        return int(self.node_ids[dense_idx])


class _FakeSnap:
    def __init__(self, conn: sqlite3.Connection, graph: _FakeGraphReader) -> None:
        self.conn = conn
        self.graph = graph


def _make_fake_snap(
    node_specs: list[tuple[int, int | None, str, int]],
    edges: list[tuple[int, int, int, float]],
) -> Any:
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE nodes (node_id INTEGER PRIMARY KEY, file_id INTEGER, "
        "symbol_key TEXT, kind INTEGER)"
    )
    conn.executemany("INSERT INTO nodes VALUES (?, ?, ?, ?)", node_specs)
    reader = _FakeGraphReader([n[0] for n in node_specs], edges)
    return _FakeSnap(conn, reader)


def test_projection_edge_cap_keeps_highest_relevance_and_confidence_plus_reverse() -> None:
    """Edge cap must keep high-relevance/high-conf edges (and reverse pairs when enabled)."""
    node_specs = [
        (1, 10, "file:a.py", int(NodeKind.FILE)),
        (2, 20, "file:b.py", int(NodeKind.FILE)),
        (3, 30, "file:c.py", int(NodeKind.FILE)),
        (4, 40, "file:d.py", int(NodeKind.FILE)),
    ]
    # Low-relevance CONTAINS edge has smallest (dst, rel, src) so old code wrongly kept it!
    edges = [
        (2, 1, int(RelationFamily.CONTAINS), 0.10),  # (dst=0, rel=0, src=1)
        (1, 3, int(RelationFamily.IMPORTS), 0.50),   # (dst=2, rel=1, src=0)
        (3, 4, int(RelationFamily.CALLS), 0.95),     # (dst=3, rel=2, src=2)
        (2, 4, int(RelationFamily.HTTP_LINK), 0.85), # (dst=3, rel=5, src=1)
    ]
    snap = _make_fake_snap(node_specs, edges)
    try:
        # Cap at 2 forward edges: must keep CALLS (0.95) and HTTP_LINK (0.85), drop CONTAINS/IMPORTS
        proj_fwd = build_graph_projection(
            snap,
            [40, 20, 30, 10],  # Intentionally unsorted candidate arrival order
            max_nodes=16,
            max_edges=2,
            context_reserve=0,
            include_reverse_edges=False,
        )
        assert proj_fwd.truncated_edges == 2
        kept_rels = sorted(proj_fwd.edge_rel)
        assert kept_rels == [int(RelationFamily.CALLS), int(RelationFamily.HTTP_LINK)]
        # Final emitted order must still be sorted by (dst, rel, src).
        sort_keys = list(
            zip(proj_fwd.edge_dst, proj_fwd.edge_rel, proj_fwd.edge_src, strict=True)
        )
        assert sort_keys == sorted(sort_keys)

        # Cap at 4 directed edges WITH reverse edges: keeps 2 canonical pairs (4 directed total).
        proj_bi = build_graph_projection(
            snap,
            [10, 20, 30, 40],
            max_nodes=16,
            max_edges=4,
            context_reserve=0,
            include_reverse_edges=True,
        )
        assert len(proj_bi.edge_src) == 4
        assert proj_bi.truncated_edges == 4  # 8 total directed - 4 kept
        assert set(proj_bi.edge_rel) == {
            int(RelationFamily.CALLS),
            reverse_relation_id(RelationFamily.CALLS),
            int(RelationFamily.HTTP_LINK),
            reverse_relation_id(RelationFamily.HTTP_LINK),
        }
        # Every forward edge must have its matching reverse companion with identical confidence.
        edge_map = {
            (s, d, r): c
            for s, d, r, c in zip(
                proj_bi.edge_src, proj_bi.edge_dst, proj_bi.edge_rel, proj_bi.edge_conf, strict=True
            )
        }
        for (s, d, r), c in edge_map.items():
            if r < 9:
                assert (d, s, reverse_relation_id(r)) in edge_map
                assert edge_map[(d, s, reverse_relation_id(r))] == c
        bi_sort_keys = list(
            zip(proj_bi.edge_dst, proj_bi.edge_rel, proj_bi.edge_src, strict=True)
        )
        assert bi_sort_keys == sorted(bi_sort_keys)
    finally:
        snap.conn.close()


def test_feature_bundle_exports_explicit_projection_mapping_metadata(tmp_path: Path) -> None:
    """save_feature_bundle must persist selected_file_ids, node_file_ids, and node_keys safely."""
    feats = np.zeros((2, 40), dtype=np.float32)
    manifest = {
        "schema_version": "features-v1",
        "schema_digest": FEATURE_SCHEMA_DIGEST,
        "dtype": "float32",
        "num_rows": 2,
        "num_cols": 40,
        "file_ids": [10, 20],
        "paths": ["src/a.py", "src/b.py"],
        "cochange_verified_prebase": False,
    }
    proj = GraphProjection(
        node_db_ids=(1, 2, 101),
        node_keys=("file:src/a.py", "file:src/b.py", "sym:src/a.py:foo"),
        node_kinds=(int(NodeKind.FILE), int(NodeKind.FILE), int(NodeKind.SYMBOL)),
        file_mask=(1, 1, 0),
        selected_file_ids=(10, 20),
        edge_src=(1, 0),
        edge_dst=(0, 1),
        edge_rel=(reverse_relation_id(RelationFamily.CALLS), int(RelationFamily.CALLS)),
        edge_conf=(0.9, 0.9),
        truncated_nodes=0,
        truncated_edges=0,
        isolated_count=1,
        context_reserved=1,
        node_file_ids=(10, 20, 10),
        truncated_protected_nodes=0,
        include_reverse_edges=True,
    )
    npz_p, json_p = save_feature_bundle(
        tmp_path / "bundle",
        stem="case",
        features=feats,
        manifest=manifest,
        projection=proj,
    )
    data, rman = load_feature_bundle(npz_p, json_p)
    assert np.array_equal(data["selected_file_ids"], np.asarray([10, 20], dtype=np.int64))
    assert np.array_equal(data["node_file_ids"], np.asarray([10, 20, 10], dtype=np.int64))
    raw_man = json.loads(json_p.read_text(encoding="utf-8"))
    assert raw_man["selected_file_ids"] == [10, 20]
    assert raw_man["node_keys"] == ["file:src/a.py", "file:src/b.py", "sym:src/a.py:foo"]
    assert raw_man["include_reverse_edges"] is True
    assert rman["isolated_count"] == 1
