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
