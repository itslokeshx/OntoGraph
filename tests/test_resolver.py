from __future__ import annotations

from pathlib import Path
import pytest

from indexer.graph_store import GraphStore
from indexer.indexer import index_repo
from tests.conftest import FULL_LANGUAGES


@pytest.mark.parametrize("lang", FULL_LANGUAGES)
def test_every_full_fixture_has_defines_imports_calls(copy_fixture, tmp_path: Path, lang: str) -> None:
    repo = copy_fixture(lang)
    db = tmp_path / f"{lang}.db"
    stats = index_repo(repo, db_path=db, mine_cochange=False)
    assert stats.files_total >= 3
    assert stats.edges_by_type.get("DEFINES", 0) > 0
    assert stats.edges_by_type.get("DEFINED_BY", 0) == stats.edges_by_type["DEFINES"]
    assert stats.edges_by_type.get("IMPORTS", 0) > 0
    assert stats.edges_by_type.get("IMPORTED_BY", 0) == stats.edges_by_type["IMPORTS"]
    assert stats.edges_by_type.get("CALLS", 0) > 0
    assert stats.edges_by_type.get("CALLED_BY", 0) == stats.edges_by_type["CALLS"]
    assert stats.ambiguous_calls >= 1


def test_python_resolution_tiers_and_recursion(copy_fixture, tmp_path: Path) -> None:
    repo = copy_fixture("python")
    db = tmp_path / "py.db"
    stats = index_repo(repo, db_path=db, mine_cochange=False)
    assert stats.ambiguous_calls == 1
    assert stats.unresolved_calls >= 1

    with GraphStore.open(db) as store:
        app_id = store.file_node_id("app.py")
        imports = {n.path for n, _e in store.neighbors(app_id, ["IMPORTS"])}
        assert imports == {"utils.py", "pkg/sub.py"}

        sub_id = store.file_node_id("pkg/sub.py")
        sub_imports = {n.path for n, _e in store.neighbors(sub_id, ["IMPORTS"])}
        assert sub_imports == {"pkg/helper.py"}

        inner = store.find_functions("inner")[0]
        inner_out = [(n.name, e.tier, e.confidence) for n, e in store.neighbors(inner.id, ["CALLS"])]
        assert inner_out == [("clean", "imported", pytest.approx(0.8))]

        process = store.find_functions("process")[0]
        proc_out = {(n.name, e.tier, round(e.confidence, 2)) for n, e in store.neighbors(process.id, ["CALLS"])}
        assert ("finalize", "same_file", 1.0) in proc_out
        assert ("normalize", "imported", 0.8) in proc_out
        assert ("inner", "same_file", 1.0) in proc_out
        assert all(name != "shared_op" for name, _, _ in proc_out)

        finalize = store.find_functions("finalize")[0]
        fin_out = [(n.name, e.tier, e.confidence) for n, e in store.neighbors(finalize.id, ["CALLS"])]
        assert fin_out == [("unique_global_helper", "unique_global", pytest.approx(0.4))]

        rec = store.find_functions("recurse")[0]
        rec_out = [(n.name, e.tier) for n, e in store.neighbors(rec.id, ["CALLS"])]
        assert rec_out == [("recurse", "same_file")]


def test_blocklist_short_names_and_module_level_calls(tmp_path: Path) -> None:
    (tmp_path / "defs.py").write_text(
        "def run():\n    return 1\n\ndef foo():\n    return 2\n\ndef custom_worker():\n    return 3\n",
        encoding="utf-8",
    )
    (tmp_path / "caller.py").write_text(
        "custom_worker()\n\ndef invoke():\n    run()\n    foo()\n    return custom_worker()\n",
        encoding="utf-8",
    )
    db = tmp_path / "g.db"
    stats = index_repo(tmp_path, db_path=db, mine_cochange=False)
    assert stats.edges_by_type.get("CALLS", 0) == 1
    with GraphStore.open(db) as store:
        inv = store.find_functions("invoke")[0]
        out = [(n.name, e.tier) for n, e in store.neighbors(inv.id, ["CALLS"])]
        assert out == [("custom_worker", "unique_global")]


def test_self_qualifier_prefers_enclosing_class(tmp_path: Path) -> None:
    (tmp_path / "cls.py").write_text(
        "class Alpha:\n"
        "    def step(self):\n"
        "        return 1\n"
        "    def go(self):\n"
        "        return self.step()\n\n"
        "class Beta:\n"
        "    def step(self):\n"
        "        return 2\n",
        encoding="utf-8",
    )
    db = tmp_path / "cls.db"
    index_repo(tmp_path, db_path=db, mine_cochange=False)
    with GraphStore.open(db) as store:
        go = store.find_functions("go")[0]
        out = [(n.qualified_name, e.tier) for n, e in store.neighbors(go.id, ["CALLS"])]
        assert out == [("Alpha.step", "same_file")]


def test_tsconfig_paths_and_java_wildcard_and_go_cap(tmp_path: Path) -> None:
    ts_repo = tmp_path / "ts"
    (ts_repo / "src" / "lib").mkdir(parents=True)
    (ts_repo / "tsconfig.json").write_text(
        '{"compilerOptions":{"baseUrl":".","paths":{"@lib/*":["src/lib/*"]}}}',
        encoding="utf-8",
    )
    (ts_repo / "src" / "lib" / "math.ts").write_text("export function computeSum(a: number) { return a; }\n", encoding="utf-8")
    (ts_repo / "src" / "app.ts").write_text(
        "import { computeSum } from '@lib/math';\nexport function entry() { return computeSum(1); }\n",
        encoding="utf-8",
    )
    index_repo(ts_repo, db_path=tmp_path / "ts.db", mine_cochange=False)
    with GraphStore.open(tmp_path / "ts.db") as store:
        app_id = store.file_node_id("src/app.ts")
        assert [n.path for n, _ in store.neighbors(app_id, ["IMPORTS"])] == ["src/lib/math.ts"]

    java_repo = tmp_path / "java"
    (java_repo / "src" / "p").mkdir(parents=True)
    (java_repo / "src" / "q").mkdir(parents=True)
    (java_repo / "src" / "p" / "A.java").write_text("package p; class A { static void alpha() {} }\n", encoding="utf-8")
    (java_repo / "src" / "p" / "B.java").write_text("package p; class B { static void beta() {} }\n", encoding="utf-8")
    (java_repo / "src" / "q" / "Main.java").write_text("package q; import p.*; class Main { void run() { A.alpha(); } }\n", encoding="utf-8")
    index_repo(java_repo, db_path=tmp_path / "java.db", mine_cochange=False)
    with GraphStore.open(tmp_path / "java.db") as store:
        mid = store.file_node_id("src/q/Main.java")
        assert {n.path for n, _ in store.neighbors(mid, ["IMPORTS"])} == {"src/p/A.java", "src/p/B.java"}

    go_repo = tmp_path / "go"
    (go_repo / "bigpkg").mkdir(parents=True)
    for idx in range(25):
        (go_repo / "bigpkg" / f"f{idx:02d}.go").write_text(f"package bigpkg\nfunc Fn{idx}() {{}}\n", encoding="utf-8")
    (go_repo / "bigpkg" / "f00_test.go").write_text("package bigpkg\nfunc TestFn() {}\n", encoding="utf-8")
    (go_repo / "main.go").write_text('package main\nimport "example.com/bigpkg"\nfunc main() { bigpkg.Fn1() }\n', encoding="utf-8")
    index_repo(go_repo, db_path=tmp_path / "go.db", mine_cochange=False)
    with GraphStore.open(tmp_path / "go.db") as store:
        gid = store.file_node_id("main.go")
        imps = [n.path for n, _ in store.neighbors(gid, ["IMPORTS"])]
        assert len(imps) == 20
        assert all(not p.endswith("_test.go") for p in imps)
