"""Unit tests for OGCSR v1 compiler, validator, mmap reader, and bounded traversal."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from ontograph.errors import GraphValidationError, SnapshotCorruptError
from ontograph.graph.compiler import compile_ogcsr_generation
from ontograph.graph.ontology import NodeKind, RelationFamily
from ontograph.graph.reader import GraphReader
from ontograph.graph.traversal import bounded_traverse, neighbors_for_node
from ontograph.graph.validation import validate_graph_directory
from ontograph.storage.database import open_database, write_transaction


def _insert_node(
    conn: sqlite3.Connection,
    key: str,
    kind: NodeKind,
    qual: str,
) -> int:
    conn.execute(
        "INSERT INTO nodes(symbol_key, kind, subtype, qualname, short_name) "
        "VALUES (?, ?, 'test', ?, ?)",
        (key, int(kind), qual, qual),
    )
    return int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])


def _insert_edge(
    conn: sqlite3.Connection,
    key: str,
    src: int,
    dst: int,
    fam: RelationFamily,
    conf: float,
    trusted: int = 1,
) -> None:
    conn.execute(
        "INSERT INTO edges(edge_key, src_id, dst_id, family, subtype, confidence, "
        "provenance, resolution_tier, trusted, generation) "
        "VALUES (?, ?, ?, ?, 't', ?, 'unit', 'EXACT_BINDING', ?, 1)",
        (key, src, dst, int(fam), conf, trusted),
    )


def test_empty_and_isolated_ogcsr_graphs(tmp_path: Path) -> None:
    db = tmp_path / "empty.db"
    conn = open_database(db)
    g0 = tmp_path / "graph_gen_0"
    m0 = compile_ogcsr_generation(conn, g0, generation=0)
    assert m0["node_count"] == 0
    assert m0["canonical_edge_count"] == 0
    validate_graph_directory(g0)

    with GraphReader(g0) as reader:
        assert reader.node_count == 0
        assert neighbors_for_node(reader, 1) == []

    # Isolated nodes with 0 edges
    with write_transaction(conn):
        n1 = _insert_node(conn, "file:a.py", NodeKind.FILE, "a.py")
        _insert_node(conn, "file:b.py", NodeKind.FILE, "b.py")
        _insert_node(conn, "unres:x", NodeKind.UNRESOLVED, "missing()")

    g1 = tmp_path / "graph_gen_1"
    m1 = compile_ogcsr_generation(conn, g1, generation=1)
    assert m1["node_count"] == 2  # UNRESOLVED excluded from trusted CSR
    assert m1["canonical_edge_count"] == 0
    with GraphReader(g1) as reader:
        assert neighbors_for_node(reader, n1) == []
    conn.close()


def test_ogcsr_compile_symmetry_untrusted_filter_and_corruption(tmp_path: Path) -> None:
    db = tmp_path / "g.db"
    conn = open_database(db)
    with write_transaction(conn):
        a = _insert_node(conn, "sym:a", NodeKind.SYMBOL, "a")
        b = _insert_node(conn, "sym:b", NodeKind.SYMBOL, "b")
        c = _insert_node(conn, "sym:c", NodeKind.SYMBOL, "c")
        f1 = _insert_node(conn, "file:a.py", NodeKind.FILE, "a.py")
        f2 = _insert_node(conn, "file:b.py", NodeKind.FILE, "b.py")
        _insert_edge(conn, "e1", a, b, RelationFamily.CALLS, 0.9, trusted=1)
        _insert_edge(conn, "e2", b, c, RelationFamily.CALLS, 0.85, trusted=1)
        _insert_edge(conn, "e_cycle", c, a, RelationFamily.CALLS, 0.8, trusted=1)
        _insert_edge(conn, "e_spec", a, c, RelationFamily.CALLS, 0.35, trusted=0)  # filtered
        _insert_edge(conn, "co1", f1, f2, RelationFamily.CO_CHANGE, 0.7, trusted=1)

    g1 = tmp_path / "graph_gen_1"
    m1 = compile_ogcsr_generation(conn, g1, generation=1)
    assert m1["canonical_edge_count"] == 4  # speculative edge excluded
    validate_graph_directory(g1)

    with GraphReader(g1) as reader:
        # Forward + reverse + cycle-safe 2-hop traversal
        steps = bounded_traverse(reader, [a], depth=2, direction="out", max_nodes=10)
        assert [(s.db_node_id, s.hop) for s in steps] == [(b, 1), (c, 2)]

        # Symmetric CO_CHANGE works from either side regardless of direction
        co_from_1 = neighbors_for_node(
            reader, f1, direction="out", relations={RelationFamily.CO_CHANGE}
        )
        co_from_2 = neighbors_for_node(
            reader, f2, direction="out", relations={RelationFamily.CO_CHANGE}
        )
        assert [h.dst_db_id for h in co_from_1] == [f2]
        assert [h.dst_db_id for h in co_from_2] == [f1]

    # Corruption detection: tamper with conf.f32
    (g1 / "conf.f32").write_bytes(b"\x00" * (g1 / "conf.f32").stat().st_size)
    with pytest.raises(SnapshotCorruptError):
        validate_graph_directory(g1)

    # Corrupt magic in manifest
    mpath = g1 / "manifest.json"
    bad_m = json.loads(mpath.read_text())
    bad_m["magic"] = "BAD"
    mpath.write_text(json.dumps(bad_m))
    with pytest.raises(GraphValidationError):
        validate_graph_directory(g1)

    conn.close()
