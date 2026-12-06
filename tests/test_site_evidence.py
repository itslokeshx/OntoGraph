from indexer.audit import audit, file_view
from indexer.graph_store import GraphStore
from indexer.indexer import index_repo


def test_repeat_calls_builtin_and_callback_have_exact_sites(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    code = b"function hit() {}\nfunction run(xs) { hit(); hit(); xs.map(x => console.log(x)); }\n"
    (root / "a.js").write_bytes(code)
    db = tmp_path / "db"
    index_repo(root, db, mine_cochange=False)
    with GraphStore.open(db) as store:
        entry, = store.archive.manifest(store.get_meta("snapshot"))
        records = file_view(store, entry)["facts"]
        sites = [s for s in records if s["kind"] == "call"]
        assert [code[s["start"]:s["end"]] for s in sites] == [
            b"hit()", b"hit()", b"xs.map(x => console.log(x))", b"console.log(x)"]
        assert [s["evidence"].get("target_name") for s in sites[:2]] == ["hit", "hit"]
        callback, = [s for s in records if s["grammar"] == "arrow_function"]
        assert sites[-1]["owner"] == callback["node"]
        report = audit(store, root)
        assert report["valid"], report["failures"]
        assert sum(report["outcomes"].values()) == 4


def test_imported_receiver_type_cannot_escape_declaring_module(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root/"lib.ts").write_text("export interface Box { open(): number }")
    (root/"other.ts").write_text("export class Box { open() { return 1 } }")
    (root/"use.ts").write_text("import {Box} from './lib';\nexport function use(b: Box) {return b.open()}")
    db = tmp_path/"db"
    index_repo(root,db,mine_cochange=False)
    with GraphStore.open(db) as store:
        entry = next(e for e in store.archive.manifest(store.get_meta("snapshot")) if e.path=="use.ts")
        sites = [s for s in file_view(store,entry)["facts"] if s["kind"]=="call"]
        assert len(sites)==1
        assert sites[0]["evidence"]["outcome"]!="internal"


def test_grouped_go_parameters_are_distinct_symbols(tmp_path):
    root = tmp_path/"repo"
    root.mkdir()
    (root/"blend.go").write_text("package image\nfunc Blend(x, y float64) float64 {return x*y}")
    db = tmp_path/"db"
    index_repo(root,db,mine_cochange=False)
    with GraphStore.open(db) as store:
        entry, = store.archive.manifest(store.get_meta("snapshot"))
        symbols = [s for s in file_view(store,entry)["facts"] if s["kind"]=="parameter"]
        assert [(s["name"],s["start"]) for s in symbols] == [("x",25),("y",28)]


def test_object_method_does_not_shadow_lexical_function(tmp_path):
    root = tmp_path/"repo"
    root.mkdir()
    (root/"app.ts").write_text("function safeParse(x: number){return x}\n"
                               "const ops = {safeParse() { return safeParse(1) }};\n")
    db = tmp_path/"db"
    index_repo(root,db,mine_cochange=False)
    with GraphStore.open(db) as store:
        entry,=store.archive.manifest(store.get_meta("snapshot"))
        call,=[f for f in file_view(store,entry)["facts"] if f["kind"]=="call"]
        assert call["evidence"]["target_line"] == 1


def test_ambiguous_cpp_overloads_preserve_candidate_locations(tmp_path):
    root=tmp_path/"repo"
    root.mkdir()
    (root/"x.cpp").write_text("int draw(int x){return x;}\nint draw(double x){return 2;}\n"
                             "template<class T> int render(T x){return draw(x);}")
    db=tmp_path/"db"
    index_repo(root,db,mine_cochange=False)
    with GraphStore.open(db) as store:
        entry,=store.archive.manifest(store.get_meta("snapshot"))
        call,=[f for f in file_view(store,entry)["facts"] if f["kind"]=="call"]
        assert call["evidence"]["outcome"]=="ambiguous"
        assert [row[2] for row in call["evidence"]["candidates"]]==[1,2]


def test_java_call_cannot_select_an_incompatible_method_arity(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "Base.java").write_text("class Base { int read(){ return 0; } }")
    (root / "Child.java").write_text("class Child extends Base { int read(String key){ return 1; } }")
    (root / "Use.java").write_text("class Use { int run(Child value){ return value.read(); } }")
    db = tmp_path / "db"
    index_repo(root, db, mine_cochange=False)
    with GraphStore.open(db) as store:
        entry = next(e for e in store.archive.manifest(store.get_meta("snapshot")) if e.path == "Use.java")
        call, = [fact for fact in file_view(store, entry)["facts"] if fact["kind"] == "call"]
        assert call["evidence"]["argument_count"] == 0
        assert call["evidence"]["outcome"] == "unresolved"
        assert call["evidence"]["rule"] == "incompatible_arity"


def test_single_arrow_parameter_and_jsx_component_have_own_facts(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "View.tsx").write_text("const View = props => <Widget text={props.text} />;")
    db = tmp_path / "db"
    index_repo(root, db, mine_cochange=False)
    with GraphStore.open(db) as store:
        entry, = store.archive.manifest(store.get_meta("snapshot"))
        facts = file_view(store, entry)["facts"]
        parameter, = [fact for fact in facts if fact["kind"] == "parameter"]
        component, = [fact for fact in facts if fact["kind"] == "component_site"]
        assert parameter["name"] == "props"
        assert component["name"] == "Widget"
        assert component["evidence"]["outcome"] == "unresolved"
        assert component["owner_id"] == parameter["owner_id"]


def test_go_interface_method_is_an_owned_callable_declaration(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "reader.go").write_text("package reader\ntype Reader interface { Read(key string) int }")
    db = tmp_path / "db"
    index_repo(root, db, mine_cochange=False)
    with GraphStore.open(db) as store:
        entry, = store.archive.manifest(store.get_meta("snapshot"))
        facts = file_view(store, entry)["facts"]
        declaration, = [fact for fact in facts if fact["kind"] == "callable"]
        owner, = [fact for fact in facts if fact["kind"] == "type"]
        assert declaration["name"] == "Read"
        assert declaration["body"] is None
        assert declaration["owner_id"] == owner["id"]
