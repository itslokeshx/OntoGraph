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


def test_go_precision_fixture(copy_fixture, tmp_path: Path) -> None:
    repo = copy_fixture("precision_go")
    db = tmp_path / "precision_go.db"
    stats = index_repo(repo, db_path=db, mine_cochange=False)
    assert stats.ambiguous_calls >= 1

    with GraphStore.open(db) as store:
        for caller_name in ("InvokeParam", "InvokeLocal", "InvokeNew", "ExecField"):
            caller = store.find_functions(caller_name)[0]
            out = [(n.qualified_name, e.tier, round(e.confidence, 2)) for n, e in store.neighbors(caller.id, ["CALLS"])]
            assert out == [("Command.Flag", "typed_member", 0.9)], caller_name

        run_fn = store.find_functions("Run")[0]
        run_out = [(n.qualified_name, e.tier, round(e.confidence, 2)) for n, e in store.neighbors(run_fn.id, ["CALLS"])]
        assert run_out == [("Command.Flag", "same_file", 1.0)]

        pkg_fn = store.find_functions("UseSamePkg")[0]
        pkg_out = [(n.qualified_name, e.tier, round(e.confidence, 2)) for n, e in store.neighbors(pkg_fn.id, ["CALLS"])]
        assert pkg_out == [("samePkgHelper", "same_package", 0.9)]

        stdlib_fn = store.find_functions("UseStdlib")[0]
        stdlib_out = [(n.qualified_name, e.tier, round(e.confidence, 2)) for n, e in store.neighbors(stdlib_fn.id, ["CALLS"])]
        assert stdlib_out == []

        untyped_fn = store.find_functions("UseUntyped")[0]
        untyped_out = [(n.qualified_name, e.tier, round(e.confidence, 2)) for n, e in store.neighbors(untyped_fn.id, ["CALLS"])]
        assert untyped_out == [("Unrelated.OnlyUniqueMethod", "member_guess", 0.2)]


def test_go_untyped_buf_string_and_f_name_give_no_typed_edge(tmp_path: Path) -> None:
    (tmp_path / "a.go").write_text(
        "package main\n"
        "func run() string {\n"
        "    buf := makeBuf()\n"
        "    f := openFile()\n"
        "    return buf.String() + f.Name()\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "b.go").write_text(
        "package other\n"
        "type Widget struct{}\n"
        "func (w *Widget) String() string { return \"w\" }\n"
        "func (w *Widget) Name() string { return \"n\" }\n",
        encoding="utf-8",
    )
    db = tmp_path / "untyped_go.db"
    index_repo(tmp_path, db_path=db, mine_cochange=False)
    with GraphStore.open(db) as store:
        run_fn = store.find_functions("run")[0]
        edges = store.neighbors(run_fn.id, ["CALLS"])
        assert all(e.tier != "typed_member" and e.confidence < 0.5 for _n, e in edges)
        assert all(e.tier == "member_guess" and round(e.confidence, 2) == 0.2 for _n, e in edges)


def test_java_precision_fixture(copy_fixture, tmp_path: Path) -> None:
    repo = copy_fixture("precision_java")
    db = tmp_path / "precision_java.db"
    index_repo(repo, db_path=db, mine_cochange=False)

    with GraphStore.open(db) as store:
        idx_fn = store.find_functions("indexOf")[0]
        assert store.neighbors(idx_fn.id, ["CALLS"]) == []

        idx_untyped = store.find_functions("indexOfUntyped")[0]
        assert store.neighbors(idx_untyped.id, ["CALLS"]) == []

        bad_static = store.find_functions("badStatic")[0]
        assert store.neighbors(bad_static.id, ["CALLS"]) == []

        for caller_name in ("readParam", "readLocal", "readNew", "readField"):
            caller = store.find_functions(caller_name)[0]
            out = [(n.qualified_name, e.tier, round(e.confidence, 2)) for n, e in store.neighbors(caller.id, ["CALLS"])]
            assert out == [("JsonReader.nextNull", "typed_member", 0.9)], caller_name

        self_fn = store.find_functions("selfCalls")[0]
        self_out = {(n.qualified_name, e.tier, round(e.confidence, 2)) for n, e in store.neighbors(self_fn.id, ["CALLS"])}
        assert self_out == {
            ("DelegatingList.helper", "same_file", 1.0),
            ("DelegatingList.staticHelper", "same_file", 1.0),
        }

        pkg_fn = store.find_functions("callSamePackage")[0]
        pkg_out = [(n.qualified_name, e.tier, round(e.confidence, 2)) for n, e in store.neighbors(pkg_fn.id, ["CALLS"])]
        assert pkg_out == [("PackageSibling.ping", "same_package", 0.9)]


def test_self_this_cls_super_and_no_non_self_self_edge(tmp_path: Path) -> None:
    (tmp_path / "hier.py").write_text(
        "class Base:\n"
        "    def action(self):\n"
        "        return 1\n\n"
        "class Child(Base):\n"
        "    @classmethod\n"
        "    def make(cls):\n"
        "        return cls.build()\n"
        "    @classmethod\n"
        "    def build(cls):\n"
        "        return 2\n"
        "    def action(self):\n"
        "        return super().action()\n"
        "    def bounce(self, other):\n"
        "        return other.bounce(None)\n",
        encoding="utf-8",
    )
    db = tmp_path / "hier.db"
    index_repo(tmp_path, db_path=db, mine_cochange=False)
    with GraphStore.open(db) as store:
        make_fn = store.find_functions("make")[0]
        assert [(n.qualified_name, e.tier) for n, e in store.neighbors(make_fn.id, ["CALLS"])] == [
            ("Child.build", "same_file")
        ]

        child_action = [f for f in store.find_functions("action") if f.qualified_name == "Child.action"][0]
        assert [(n.qualified_name, e.tier) for n, e in store.neighbors(child_action.id, ["CALLS"])] == [
            ("Base.action", "same_file")
        ]

        bounce_fn = store.find_functions("bounce")[0]
        assert store.neighbors(bounce_fn.id, ["CALLS"]) == []


def test_unique_global_only_applies_to_plain_calls(tmp_path: Path) -> None:
    (tmp_path / "target.py").write_text(
        "def solo_operation(x):\n"
        "    return x\n",
        encoding="utf-8",
    )
    (tmp_path / "caller.py").write_text(
        "def call_plain(x):\n"
        "    return solo_operation(x)\n\n"
        "def call_member(obj, x):\n"
        "    return obj.solo_operation(x)\n",
        encoding="utf-8",
    )
    db = tmp_path / "ug.db"
    index_repo(tmp_path, db_path=db, mine_cochange=False)
    with GraphStore.open(db) as store:
        plain = store.find_functions("call_plain")[0]
        assert [(n.name, e.tier, round(e.confidence, 2)) for n, e in store.neighbors(plain.id, ["CALLS"])] == [
            ("solo_operation", "unique_global", 0.4)
        ]
        member = store.find_functions("call_member")[0]
        assert [(n.name, e.tier, round(e.confidence, 2)) for n, e in store.neighbors(member.id, ["CALLS"])] == [
            ("solo_operation", "member_guess", 0.2)
        ]


def test_same_package_tier_for_kotlin_and_csharp(tmp_path: Path) -> None:
    kt_repo = tmp_path / "kt"
    kt_repo.mkdir()
    (kt_repo / "Lib.kt").write_text(
        "package demo.kt\n"
        "fun sharedHelper(): Int = 42\n"
        "class Reader {\n"
        "    fun nextNull(): Int = 1\n"
        "}\n",
        encoding="utf-8",
    )
    (kt_repo / "App.kt").write_text(
        "package demo.kt\n"
        "fun entry(r: Reader): Int {\n"
        "    r.nextNull()\n"
        "    return sharedHelper()\n"
        "}\n",
        encoding="utf-8",
    )
    index_repo(kt_repo, db_path=tmp_path / "kt.db", mine_cochange=False)
    with GraphStore.open(tmp_path / "kt.db") as store:
        entry = store.find_functions("entry")[0]
        out = {(n.qualified_name, e.tier, round(e.confidence, 2)) for n, e in store.neighbors(entry.id, ["CALLS"])}
        assert ("sharedHelper", "same_package", 0.9) in out
        assert ("Reader.nextNull", "typed_member", 0.9) in out

    cs_repo = tmp_path / "cs"
    cs_repo.mkdir()
    (cs_repo / "Lib.cs").write_text(
        "namespace Demo.Cs {\n"
        "    public class Helper {\n"
        "        public static int Compute() { return 7; }\n"
        "    }\n"
        "    public class Reader {\n"
        "        public void NextNull() {}\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    (cs_repo / "App.cs").write_text(
        "namespace Demo.Cs {\n"
        "    public class App {\n"
        "        public int Entry(Reader r) {\n"
        "            r.NextNull();\n"
        "            return Helper.Compute();\n"
        "        }\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    index_repo(cs_repo, db_path=tmp_path / "cs.db", mine_cochange=False)
    with GraphStore.open(tmp_path / "cs.db") as store:
        entry = store.find_functions("Entry")[0]
        out = {(n.qualified_name, e.tier, round(e.confidence, 2)) for n, e in store.neighbors(entry.id, ["CALLS"])}
        assert ("Helper.Compute", "same_package", 0.9) in out
        assert ("Reader.NextNull", "typed_member", 0.9) in out

