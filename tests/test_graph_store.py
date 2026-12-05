from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from indexer.extractor import extract_file
from indexer.graph_store import GraphStore
from indexer.languages import LANGUAGE_CONFIGS
from indexer.models import CoChangeEdge, ResolvedEdge, ScanEntry, SchemaVersionError, TRUSTED_EDGE_CONFIDENCE


def _entry(path: str, sha: str, size: int = 10) -> ScanEntry:
    return ScanEntry(
        path=path,
        size_bytes=size,
        mtime_ns=100,
        sha256=sha,
        language="python",
        tier="full",
    )


def test_schema_version_mismatch_raises(tmp_path: Path) -> None:
    db = tmp_path / "ver.db"
    store = GraphStore.open(db)
    store.set_meta("schema_version", "999")
    store.close()

    with pytest.raises(SchemaVersionError):
        GraphStore.open(db)


def test_upsert_read_api_and_cascade_delete(open_store) -> None:
    store: GraphStore = open_store("graph.db")
    src_a = b"from b import helper\ndef main_fn():\n    return helper()\n"
    src_b = b"def helper():\n    return 42\n"

    ex_a = extract_file("a.py", src_a, LANGUAGE_CONFIGS["python"])
    ex_b = extract_file("b.py", src_b, LANGUAGE_CONFIGS["python"])
    fid_a = store.upsert_file(_entry("a.py", "sha_a", len(src_a)), ex_a)
    store.upsert_file(_entry("b.py", "sha_b", len(src_b)), ex_b)

    assert set(store.files_by_path()) == {"a.py", "b.py"}
    assert store.file_row("a.py") is not None
    assert store.node_counts() == {"File": 2, "Function": 2}
    assert store.edge_counts() == {"DEFINED_BY": 2, "DEFINES": 2}

    fnode_a = store.file_node_id("a.py")
    fnode_b = store.file_node_id("b.py")
    fn_main = store.find_functions("main_fn")[0]
    fn_helper = store.find_functions("helper")[0]
    assert store.node(fn_main.id).qualified_name == "main_fn"
    assert [n.name for n in store.functions_in_file("a.py")] == ["main_fn"]

    store.replace_resolved_edges(
        [fid_a],
        [
            ResolvedEdge(fnode_a, fnode_b, "IMPORTS", 1.0, 1.0, None),
            ResolvedEdge(fn_main.id, fn_helper.id, "CALLS", 1.0, 0.8, "imported"),
        ],
    )
    assert store.edge_counts() == {
        "CALLED_BY": 1,
        "CALLS": 1,
        "DEFINED_BY": 2,
        "DEFINES": 2,
        "IMPORTED_BY": 1,
        "IMPORTS": 1,
    }

    callees = store.neighbors(fn_main.id, ["CALLS"], direction="out")
    assert len(callees) == 1 and callees[0][0].name == "helper"
    assert callees[0][1].tier == "imported"
    assert callees[0][1].confidence == pytest.approx(0.8)

    callers = store.neighbors(fn_helper.id, ["CALLED_BY"], direction="out")
    assert len(callers) == 1 and callers[0][0].name == "main_fn"

    assert len(list(store.iter_nodes("Function"))) == 2
    assert len(list(store.iter_edges(["CALLS", "CALLED_BY"]))) == 2

    store.replace_cochange_edges([CoChangeEdge("a.py", "b.py", 0.75, 3)])
    assert store.edge_counts()["GIT_CO_CHANGE"] == 2

    src_a2 = b"def renamed():\n    return 1\n"
    ex_a2 = extract_file("a.py", src_a2, LANGUAGE_CONFIGS["python"])
    store.upsert_file(_entry("a.py", "sha_a2", len(src_a2)), ex_a2)
    assert store.find_functions("main_fn") == []
    assert len(store.find_functions("renamed")) == 1
    assert store.edge_counts().get("CALLS", 0) == 0
    assert store.edge_counts().get("IMPORTS", 0) == 0

    store.delete_file("b.py")
    assert set(store.files_by_path()) == {"a.py"}
    assert store.find_functions("helper") == []


def test_canonical_dump_stable_across_runs(tmp_path: Path) -> None:
    dumps = []
    for name, order in (("r1.db", ("a.py", "b.py")), ("r2.db", ("b.py", "a.py"))):
        store = GraphStore.open(tmp_path / name)
        for p in order:
            data = f"def fn_{p[0]}():\n    return 1\n".encode("utf-8")
            store.upsert_file(_entry(p, f"sha_{p}"), extract_file(p, data, LANGUAGE_CONFIGS["python"]))
        dumps.append(store.canonical_dump())
        store.close()
    assert dumps[0] == dumps[1]


def test_pragmas_enabled(tmp_path: Path) -> None:
    db = tmp_path / "p.db"
    store = GraphStore.open(db)
    store.close()
    conn = sqlite3.connect(str(db))
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    conn.close()
    assert str(mode).lower() == "wal"


def test_trusted_vs_speculative_views_and_integrity_check(tmp_path: Path) -> None:
    db = tmp_path / "views.db"
    src_a = b"def caller():\n    helper()\n    guess()\n"
    src_b = b"def helper():\n    return 1\n\ndef guess():\n    return 2\n"
    ex_a = extract_file("a.py", src_a, LANGUAGE_CONFIGS["python"])
    ex_b = extract_file("b.py", src_b, LANGUAGE_CONFIGS["python"])

    with GraphStore.open(db) as store:
        fid_a = store.upsert_file(_entry("a.py", "sha_a", len(src_a)), ex_a)
        store.upsert_file(_entry("b.py", "sha_b", len(src_b)), ex_b)
        fn_caller = store.find_functions("caller")[0]
        fn_helper = store.find_functions("helper")[0]
        fn_guess = store.find_functions("guess")[0]
        store.replace_resolved_edges(
            [fid_a],
            [
                ResolvedEdge(fn_caller.id, fn_helper.id, "CALLS", 1.0, 0.8, "imported"),
                ResolvedEdge(fn_caller.id, fn_guess.id, "CALLS", 1.0, 0.2, "member_guess"),
            ],
            edge_families=("CALLS",),
        )

        trusted_nbrs = store.trusted_neighbors(fn_caller.id, ["CALLS"], direction="out")
        assert [(n.name, e.tier) for n, e in trusted_nbrs] == [("helper", "imported")]

        all_nbrs = store.neighbors(fn_caller.id, ["CALLS"], direction="out")
        assert {(n.name, e.tier) for n, e in all_nbrs} == {("helper", "imported"), ("guess", "member_guess")}

        trusted_graph = store.graph_edges(trusted_only=True, edge_types=["CALLS"])
        exp_graph = store.graph_edges(trusted_only=False, edge_types=["CALLS"])
        assert all(e.confidence >= TRUSTED_EDGE_CONFIDENCE for e in trusted_graph)
        assert len(trusted_graph) == 1
        assert len(exp_graph) == 2

        ic = store.integrity_check()
        assert ic == {
            "foreign_key_violations": 0,
            "dangling_edges": 0,
            "calls_called_by_asymmetry": 0,
        }
