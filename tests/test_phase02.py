import hashlib
import json
import shutil
import sqlite3

import pytest

np = pytest.importorskip("numpy")
from engine.ego import build_ego
from engine.features import sidecar, synchronize, terms
from engine.ranker import RepoContext, rank
from eval.phase2_audit import audit_graph
from indexer.indexer import index_repo


class FixtureEncoder:
    config = "fixture-only"

    def query(self, text):
        vector = np.zeros(384, dtype="<f4")
        for token in terms(text):
            vector[hashlib.sha256(token.encode()).digest()[0]] += 1
        return vector / max(1, np.linalg.norm(vector))

    def encode_chunks(self, path, text):
        yield self.query(path + " " + text)


def test_rank_and_graph_incremental(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "client.py").write_text(
        "from api import submit_order\ndef checkout(): return submit_order()\n"
    )
    (repo / "api.py").write_text("def submit_order(): return 'saved'\n")
    db = tmp_path / "ontology.sqlite"
    index_repo(repo, db, mine_cochange=False)
    encoder = FixtureEncoder()
    ctx = RepoContext.prepare(db, encoder)
    assert synchronize(db, encoder) == 0
    query = "checkout submit_order"
    result = rank(ctx, query)
    assert len(result["files"]) == 2
    graph, cover = build_ego(db, result, seed_k=1, cap=3)
    audit_graph(graph)
    assert len(cover["seeds"]) == 1 and len(graph["nodes"]) <= 3
    assert rank(ctx, "")["status"] == "low_evidence"
    (repo / "api.py").rename(repo / "service.py")
    (repo / "client.py").write_text(
        (repo / "client.py").read_text().replace("from api", "from service")
    )
    index_repo(repo, db, mine_cochange=False)
    with pytest.raises(ValueError, match="stale"):
        rank(ctx, query)
    assert synchronize(db, encoder) == 2
    incremental = rank(ctx, query)
    incremental_graph = build_ego(db, incremental)
    fresh = tmp_path / "fresh.sqlite"
    index_repo(repo, fresh, mine_cochange=False)
    rebuilt = rank(RepoContext.prepare(fresh, encoder), query)
    assert incremental == rebuilt
    assert incremental_graph == build_ego(fresh, rebuilt)
    with sqlite3.connect(sidecar(db)) as sql:
        sql.execute("UPDATE docs SET embedding=x'01' WHERE path='client.py'")
    assert synchronize(db, encoder) == 1
    assert rank(ctx, query) == rebuilt


def test_transaction_rollback_and_readonly_ontology(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "module.ts").write_text("export const getHTTPStatus = () => 200;")
    db = tmp_path / "index.db"
    index_repo(repo, db, mine_cochange=False)
    original = db.read_bytes()

    class Broken(FixtureEncoder):
        def encode_chunks(self, path, text):
            raise RuntimeError("forced interruption")

    with pytest.raises(RuntimeError, match="forced"):
        synchronize(db, Broken())
    ctx = RepoContext.prepare(db, FixtureEncoder())
    assert rank(ctx, "getHTTPStatus")["files"][0]["path"] == "module.ts"
    assert db.read_bytes() == original
    assert set(terms("getHTTPStatus x send_order")) >= {
        "gethttpstatus",
        "http",
        "status",
        "x",
        "send_order",
        "send",
        "order",
    }


def test_reuses_exact_embedding_after_file_version_returns(tmp_path):
    class CountingEncoder(FixtureEncoder):
        def __init__(self):
            self.calls = 0

        def encode_chunks(self, path, text):
            self.calls += 1
            yield from super().encode_chunks(path, text)

    repo = tmp_path / "repo"
    repo.mkdir()
    source = repo / "module.py"
    db = tmp_path / "index.sqlite"
    encoder = CountingEncoder()

    def update(body):
        source.write_text(body)
        index_repo(repo, db, mine_cochange=False)
        synchronize(db, encoder)
        with sqlite3.connect(sidecar(db)) as cache:
            return cache.execute("SELECT embedding FROM docs").fetchone()[0]

    first = update("def old_name(): return 1\n")
    second = update("def new_name(): return 2\n")
    assert first != second
    assert encoder.calls == 2
    assert update("def old_name(): return 1\n") == first
    assert encoder.calls == 2


def test_reuses_identical_token_batches_after_reopening_sidecar(tmp_path):
    from engine.features import MiniLM

    class BatchedFixture(MiniLM):
        config = "batch-fixture"
        query = FixtureEncoder.query

        def __init__(self):
            self.encoded = []

        def chunk_batches(self, path, text):
            yield [[1, 4], [2, 4]]
            yield [[5 if "before" in text else 6]]

        def encode_batch(self, inputs):
            self.encoded.append(inputs)
            result = np.zeros((len(inputs), 384), dtype="<f4")
            for i, values in enumerate(inputs):
                result[i, values[0]] = 1
            return result

    repo = tmp_path / "repo"
    repo.mkdir()
    file = repo / "example.py"
    db = tmp_path / "graph.sqlite"
    file.write_text("def before(): return 1\n")
    index_repo(repo, db, mine_cochange=False)
    first = BatchedFixture()
    assert synchronize(db, first) == 1
    assert first.encoded == [[[1, 4], [2, 4]], [[5]]]

    file.write_text("def after(): return 2\n")
    index_repo(repo, db, mine_cochange=False)
    reopened = BatchedFixture()
    assert synchronize(db, reopened) == 1
    assert reopened.encoded == [[[6]]]
    with sqlite3.connect(sidecar(db)) as cache:
        blob = cache.execute("SELECT embedding FROM docs").fetchone()[0]
    assert np.frombuffer(blob, dtype="<f4").reshape(-1, 384).argmax(
        axis=1
    ).tolist() == [1, 2, 6]
