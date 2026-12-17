import os
from pathlib import Path
import shutil

import pytest

from indexer.audit import audit, file_view
from indexer.export import digest, projection
from indexer.graph_store import GraphStore
from indexer.indexer import index_repo
from indexer.models import StageError
from indexer.providers import JavaProvider


def facts_for(store, name):
    entry = next(e for e in store.archive.manifest(store.get_meta("snapshot")) if e.path == name)
    return file_view(store, entry)["facts"]


def calls_for(store, name):
    return [fact for fact in facts_for(store, name) if fact["kind"] == "call"]


def test_module_binding_evidence_tracks_order_and_incremental_targets(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    source = b"future_call()\ndef future_call(): pass\nfrom lib import helper as run\nrun()\n"
    (root / "main.py").write_bytes(source)
    lib = root / "lib.py"
    lib.write_text("def helper(): pass\n")
    db = tmp_path / "index.db"
    index_repo(root, db, mine_cochange=False)
    with GraphStore.open(db) as store:
        early, imported = calls_for(store, "main.py")
        assert early["evidence"]["outcome"] == "unresolved"
        assert imported["evidence"]["target_path"] == "lib.py"
        assert imported["evidence"]["target_name"] == "helper"
        assert imported["owner_id"] is None
        assert store.edge_counts().get("CALLS", 0) == 0
        assert store.raw_counts()[1] == 0
        assert store.archive.source(store.get_meta("snapshot"), "main.py") == source
    lib.write_text("def moved(): pass\n")
    index_repo(root, db, mine_cochange=False)
    clean = tmp_path / "clean.db"
    index_repo(root, clean, mine_cochange=False)
    with GraphStore.open(db) as store, GraphStore.open(clean) as reference:
        assert calls_for(store, "main.py")[-1]["evidence"]["outcome"] == "unresolved"
        assert digest(store) == digest(reference)
        assert audit(store, root, reparse=True)["valid"]


def test_ownerless_commonjs_uses_only_prior_imports(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "helper.js").write_text("exports.work = function () {}\n")
    (root / "app.js").write_text("run(); const {work: run} = require('./helper.js'); run();")
    db = tmp_path / "db"
    index_repo(root, db, mine_cochange=False)
    with GraphStore.open(db) as store:
        source = (root / "app.js").read_bytes()
        early, later = [
            fact for fact in calls_for(store, "app.js") if source[fact["start"]:fact["end"]] == b"run()"
        ]
        assert early["evidence"]["outcome"] == "unresolved"
        assert later["evidence"]["target_path"] == "helper.js"
        assert later["evidence"]["target_name"] == "work"
        assert store.edge_counts().get("CALLS", 0) == 0


def test_java_constructor_arity_keeps_same_arity_and_varargs_candidates(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "C.java").write_text("class C { C() {} C(int n) {} C(String text) {} }")
    (root / "V.java").write_text("class V { V() {} V(String... words) {} }")
    (root / "Main.java").write_text('class Main { void use() { new C(); new C(1); new V(); } }')
    db = tmp_path / "db"
    index_repo(root, db, mine_cochange=False)
    with GraphStore.open(db) as store:
        unique, overloads, varargs = calls_for(store, "Main.java")
        assert unique["evidence"]["target_path"] == "C.java"
        assert unique["evidence"]["target_name"] == "C.C"
        assert overloads["evidence"]["outcome"] == "ambiguous"
        assert len(overloads["evidence"]["candidates"]) == 2
        assert varargs["evidence"]["outcome"] == "ambiguous"
        assert len(varargs["evidence"]["candidates"]) == 2


def test_default_java_super_does_not_pick_unrelated_class(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "Base.java").write_text("class Base { int read(){return 1;} }")
    (root / "Child.java").write_text(
        "class Other { int read(){return 2;} }\n"
        "class Child extends Base { int run(){return super.read();} }"
    )
    db = tmp_path / "db"
    index_repo(root, db, mine_cochange=False)
    with GraphStore.open(db) as store:
        call, = calls_for(store, "Child.java")
        assert call["evidence"]["outcome"] == "unresolved"


def test_javac_provider_records_inheritance_overloads_and_explicit_constructor(tmp_path, monkeypatch):
    java = shutil.which("java")
    if not java or not shutil.which("javac"):
        pytest.skip("optional JDK unavailable")
    root = tmp_path / "repo"
    root.mkdir()
    (root / "Base.java").write_text(
        "class Base { Base(int n) {}\nint read(){return 1;}\n"
        "int read(String text){return 2;}\nint read(Integer value){return 3;} }"
    )
    code = 'class Child extends Base { Child() { super(1); }\n int run() { return super.read(); }\n}'
    (root / "Child.java").write_bytes(code.encode())
    (root / "Use.java").write_text(
        'class Use { int go(Child value) { return value.read("x"); }\n'
        'int ambiguous(Child value) { return value.read(null); } }'
    )
    db = tmp_path / "db"
    index_repo(root, db, mine_cochange=False, java_executable=Path(java))
    with GraphStore.open(db) as store:
        ctor, parent = calls_for(store, "Child.java")
        chosen, ambiguous = calls_for(store, "Use.java")
        assert ctor["compiler_declaration"][0] == "Base.java"
        assert ctor["compiler_declaration"][4] == "CONSTRUCTOR"
        assert parent["compiler_declaration"][3] == 2
        assert chosen["compiler_declaration"][3] == 3
        assert chosen["compiler_backend"] == "javac"
        assert "compiler_declaration" not in ambiguous
        assert store.archive.source(store.get_meta("snapshot"), "Child.java") == code.encode()
        assert audit(store, root, reparse=True)["valid"]
        edges = projection(store)["compiler_declaration_edges"]
        assert len(edges) == 3
    (root / "notes.txt").write_text("Compiler input is identical.\n")

    def unexpected_analysis(self, sources):
        pytest.fail("a non-Java change reran javac")

    monkeypatch.setattr(JavaProvider, "analyze", unexpected_analysis)
    index_repo(root, db, mine_cochange=False, java_executable=Path(java))
    with GraphStore.open(db) as store:
        assert projection(store)["compiler_declaration_edges"] == edges


def test_compiler_declines_executable_from_checkout(tmp_path):
    exe = tmp_path / "java"
    exe.write_text("#!/bin/sh\nexit 0\n")
    exe.chmod(0o755)
    with pytest.raises(StageError, match="outside the indexed checkout"):
        JavaProvider(exe, tmp_path)


def test_typescript_provider_reuses_checker_for_jsx_alias_binding(tmp_path):
    compiler = os.environ.get("ONTOGRAPH_TEST_TYPESCRIPT")
    if not compiler or not shutil.which("node"):
        pytest.skip("optional TypeScript compiler unavailable")
    root = tmp_path / "repo"
    root.mkdir()
    (root / "panel.tsx").write_text("export function Panel() { return <span />; }")
    (root / "view.tsx").write_text(
        'import { Panel as Renamed } from "./panel";\n'
        'const emoji = "🎨"; export function View() { return <Renamed />; }'
    )
    db = tmp_path / "db"
    index_repo(root, db, mine_cochange=False, typescript_compiler=Path(compiler))
    with GraphStore.open(db) as store:
        component, = [fact for fact in facts_for(store, "view.tsx") if fact["kind"] == "component_site"]
        assert component["name"] == "Renamed"
        assert component["compiler_backend"] == "typescript"
        assert component["compiler_declaration"][0] == "panel.tsx"
        assert component["compiler_declaration"][6] == "component_site"
        assert projection(store)["compiler_declaration_edges"][0]["site_kind"] == "component_site"
        assert store.edge_counts().get("CALLS", 0) == 0


def test_cpp_qualified_calls_use_terminal_name_and_visible_scope(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "visible.hpp").write_text("namespace A { namespace B { inline int get(){return 1;} } }")
    (root / "hidden.cpp").write_text("namespace Hidden { namespace B { int get(){return 2;} } }")
    (root / "main.cpp").write_text(
        '#include "visible.hpp"\nint run(){ return ::A::B::get() + Hidden::B::get(); }'
    )
    db = tmp_path / "db"
    index_repo(root, db, mine_cochange=False)
    with GraphStore.open(db) as store:
        visible, hidden = calls_for(store, "main.cpp")
        assert visible["evidence"]["qualifier"] == "::A::B"
        assert visible["evidence"]["callee_name"] == "get"
        assert visible["evidence"]["target_name"] == "A::B::get"
        assert hidden["evidence"]["outcome"] == "unresolved"
        assert audit(store, root, reparse=True)["valid"]
