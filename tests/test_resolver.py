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


def test_rust_free_vs_trait_method_and_drop_isolation(tmp_path: Path) -> None:
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "demo_crate"\nversion = "0.1.0"\n', encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text(
        "pub struct DetectDrop;\n"
        "impl Drop for DetectDrop {\n"
        "    fn drop(&mut self) {}\n"
        "}\n"
        "pub struct Worker;\n"
        "impl Worker {\n"
        "    pub fn new() -> Self { Worker }\n"
        "    pub fn run(&self) {}\n"
        "    pub fn helper(&self) { self.run(); }\n"
        "}\n"
        "pub fn compute_local(x: i32) -> i32 { x + 1 }\n"
        "pub fn caller_fn() -> i32 {\n"
        "    let boxed = DetectDrop;\n"
        "    drop(boxed);\n"
        "    std::mem::drop(DetectDrop);\n"
        "    let w = Worker::new();\n"
        "    w.helper();\n"
        "    compute_local(1)\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "other.rs").write_text(
        "use std::fs::File;\n"
        "pub trait CustomTrait { fn trait_only(&self); }\n"
        "pub struct Other;\n"
        "impl CustomTrait for Other {\n"
        "    fn trait_only(&self) {}\n"
        "}\n"
        "pub fn use_prelude(x: Other) {\n"
        "    drop(x);\n"
        "    trait_only();\n"
        "}\n",
        encoding="utf-8",
    )
    db = tmp_path / "rust_own.db"
    stats = index_repo(tmp_path, db_path=db, mine_cochange=False)
    assert stats.external_call_sites >= 1
    with GraphStore.open(db) as store:
        caller = store.find_functions("caller_fn")[0]
        callees = {(n.qualified_name, e.tier) for n, e in store.neighbors(caller.id, ["CALLS"])}
        assert ("DetectDrop.drop", "same_file") not in callees
        assert all(n.name != "drop" for n, _ in store.neighbors(caller.id, ["CALLS"]))
        assert ("Worker.new", "same_file") in callees
        assert ("Worker.helper", "typed_member") in callees
        assert ("compute_local", "same_file") in callees

        use_prelude = store.find_functions("use_prelude")[0]
        assert store.neighbors(use_prelude.id, ["CALLS"]) == []


def test_rust_named_import_does_not_leak_prelude_ok(tmp_path: Path) -> None:
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "demo_anyhow"\nversion = "0.1.0"\n', encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text(
        "pub struct Error;\n"
        "pub type Result<T> = std::result::Result<T, Error>;\n"
        "pub fn Ok<T>(value: T) -> Result<T> { std::result::Result::Ok(value) }\n"
        "pub fn custom_result_fn() -> i32 { 1 }\n",
        encoding="utf-8",
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "check.rs").write_text(
        "use demo_anyhow::{Result, custom_result_fn};\n"
        "fn test_ok() -> Result<i32> {\n"
        "    let x = custom_result_fn();\n"
        "    Ok(x)\n"
        "}\n",
        encoding="utf-8",
    )
    db = tmp_path / "rust_imp.db"
    index_repo(tmp_path, db_path=db, mine_cochange=False)
    with GraphStore.open(db) as store:
        tfn = store.find_functions("test_ok")[0]
        out = [(n.name, e.tier) for n, e in store.neighbors(tfn.id, ["CALLS"])]
        assert out == [("custom_result_fn", "imported")]


def test_go_free_vs_receiver_method_ownership(tmp_path: Path) -> None:
    (tmp_path / "go.mod").write_text("module example.com/mycli\n\ngo 1.22\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "helper.go").write_text(
        "package sub\nfunc PackageHelper() int { return 7 }\n",
        encoding="utf-8",
    )
    (tmp_path / "cmd.go").write_text(
        "package mycli\n"
        "import (\n"
        '    "bytes"\n'
        '    "example.com/mycli/sub"\n'
        ")\n"
        "type Command struct{}\n"
        "func (c *Command) Flags() int { return 1 }\n"
        "func (c *Command) MarkFlagFilename(name string) int {\n"
        "    return MarkFlagFilename(c.Flags(), name)\n"
        "}\n"
        "func (c *Command) OtherMethod(name string) int {\n"
        "    return sub.PackageHelper()\n"
        "}\n"
        "func MarkFlagFilename(flags int, name string) int {\n"
        "    var buf bytes.Buffer\n"
        "    _ = buf.String()\n"
        "    return flags\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "other.go").write_text(
        "package other\n"
        "type Printer struct{}\n"
        "func (p *Printer) String() string { return \"p\" }\n",
        encoding="utf-8",
    )
    db = tmp_path / "go_own.db"
    index_repo(tmp_path, db_path=db, mine_cochange=False)
    with GraphStore.open(db) as store:
        methods = [f for f in store.find_functions("MarkFlagFilename") if f.qualified_name == "Command.MarkFlagFilename"]
        assert len(methods) == 1
        out = {(n.qualified_name, n.kind, e.tier) for n, e in store.neighbors(methods[0].id, ["CALLS"])}
        assert ("Command.Flags", "method", "same_file") in out
        assert ("MarkFlagFilename", "function", "same_file") in out
        assert ("Command.MarkFlagFilename", "method", "same_file") not in out

        other_m = store.find_functions("OtherMethod")[0]
        assert [(n.qualified_name, e.tier) for n, e in store.neighbors(other_m.id, ["CALLS"])] == [
            ("PackageHelper", "imported")
        ]

        free_m = [f for f in store.find_functions("MarkFlagFilename") if f.qualified_name == "MarkFlagFilename"][0]
        assert store.neighbors(free_m.id, ["CALLS"]) == []


def test_javascript_require_and_named_fn_shadowing(tmp_path: Path) -> None:
    (tmp_path / "response.js").write_text(
        "var send = require('send');\n"
        "var res = {};\n"
        "res.send = function send(body) {\n"
        "    return body;\n"
        "};\n"
        "res.sendFile = function sendFile(pathname, opts) {\n"
        "    return send(pathname, opts);\n"
        "};\n"
        "res.json = function json(obj) {\n"
        "    return this.send(obj);\n"
        "};\n"
        "var runner = function innerStep(n) {\n"
        "    if (n <= 0) return 0;\n"
        "    return innerStep(n - 1);\n"
        "};\n"
        "function innerStep(n) {\n"
        "    return 99;\n"
        "}\n"
        "function outerCaller() {\n"
        "    return innerStep(1);\n"
        "}\n",
        encoding="utf-8",
    )
    db = tmp_path / "js_lex.db"
    stats = index_repo(tmp_path, db_path=db, mine_cochange=False)
    assert stats.external_call_sites >= 1
    with GraphStore.open(db) as store:
        send_file = store.find_functions("sendFile")[0]
        assert store.neighbors(send_file.id, ["CALLS"]) == []

        json_fn = store.find_functions("json")[0]
        assert [(n.qualified_name, e.tier) for n, e in store.neighbors(json_fn.id, ["CALLS"])] == [
            ("res.send", "same_file")
        ]

        runner_fn = store.find_functions("runner")[0]
        assert [(n.qualified_name, e.tier) for n, e in store.neighbors(runner_fn.id, ["CALLS"])] == [
            ("runner", "same_file")
        ]

        outer_fn = store.find_functions("outerCaller")[0]
        assert [(n.qualified_name, e.tier) for n, e in store.neighbors(outer_fn.id, ["CALLS"])] == [
            ("innerStep", "same_file")
        ]


def test_tsx_destructuring_shadowing_and_callback_isolation(tmp_path: Path) -> None:
    (tmp_path / "store.ts").write_text(
        "export function useBoundStore() {\n"
        "    return { count: 0, inc: () => {} };\n"
        "}\n"
        "export function formatCount(n: number) {\n"
        "    return String(n);\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "App.test.tsx").write_text(
        "import { useBoundStore, formatCount } from './store';\n"
        "export function Counter() {\n"
        "    const { count, inc } = useBoundStore();\n"
        "    inc();\n"
        "    return <div>{formatCount(count)}</div>;\n"
        "}\n"
        "it('updates store', () => {\n"
        "    const inc = () => 42;\n"
        "    return inc();\n"
        "});\n",
        encoding="utf-8",
    )
    db = tmp_path / "tsx_lex.db"
    index_repo(tmp_path, db_path=db, mine_cochange=False)
    with GraphStore.open(db) as store:
        counter = store.find_functions("Counter")[0]
        callees = {(n.qualified_name, e.tier) for n, e in store.neighbors(counter.id, ["CALLS"])}
        assert ("useBoundStore", "imported") in callees
        assert ("formatCount", "imported") in callees
        assert all(qn != "inc" for qn, _ in callees)


def test_cpp_external_fclose_and_same_namespace_preserved(tmp_path: Path) -> None:
    (tmp_path / "util.hpp").write_text(
        "namespace myns {\n"
        "inline int ns_helper(int x) { return x + 1; }\n"
        "}\n"
        "namespace test {\n"
        "inline int fclose(void* f) { return 0; }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "app.cpp").write_text(
        "#include <stdio.h>\n"
        '#include "util.hpp"\n'
        "namespace myns {\n"
        "int caller(int x) {\n"
        "    fclose(nullptr);\n"
        "    std::fclose(nullptr);\n"
        "    return ns_helper(x);\n"
        "}\n"
        "}\n",
        encoding="utf-8",
    )
    db = tmp_path / "cpp_ext.db"
    stats = index_repo(tmp_path, db_path=db, mine_cochange=False)
    assert stats.external_call_sites >= 1
    with GraphStore.open(db) as store:
        caller = store.find_functions("caller")[0]
        trusted = [(n.qualified_name, e.tier) for n, e in store.trusted_neighbors(caller.id, ["CALLS"])]
        all_edges = [(n.qualified_name, e.tier) for n, e in store.neighbors(caller.id, ["CALLS"])]
        assert trusted == [("myns::ns_helper", "imported")]
        assert all_edges == [("myns::ns_helper", "imported")]


