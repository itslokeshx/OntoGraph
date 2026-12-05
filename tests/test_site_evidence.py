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
