import gzip
import json
from pathlib import Path
import subprocess

import pytest

from eval.metrics import compute_instance_metrics
from indexer.git_cochange import mine_cochange


def test_lite_has_no_training_or_validation_overlap():
    report = Path(__file__).resolve().parents[1] / "reports" / "stage02"
    with gzip.open(report / "manifest.jsonl.gz", "rt") as manifest:
        rows = [json.loads(line) for line in manifest]
    lite = [row for row in rows if row["split"] == "lite"]
    assert len(lite) == 297
    with gzip.open(report / "exclusions.jsonl.gz", "rt") as exclusions:
        excluded_lite = {
            case_id
            for split, case_id, _ in map(json.loads, exclusions)
            if split == "lite"
        }
    assert len(excluded_lite) == 3
    for split in ("train", "validation"):
        other = [row for row in rows if row["split"] == split]
        assert other
        assert excluded_lite.isdisjoint(row["id"] for row in other)
        for fields in (
            ("id",),
            ("repo",),
            ("repo", "base"),
            ("issue_sha",),
            ("fix_sha",),
        ):
            lite_values = {tuple(row[field] for field in fields) for row in lite}
            other_values = {tuple(row[field] for field in fields) for row in other}
            assert lite_values.isdisjoint(other_values), (split, fields)


def test_cochange_uses_only_history_strictly_before_base(tmp_path):
    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(tmp_path), *args], text=True
        ).strip()

    def commit(message, files):
        for path in files:
            (tmp_path / path).write_text(message + "\n")
        git("add", ".")
        git(
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-qm",
            message,
        )
        return git("rev-parse", "HEAD")

    git("init", "-q")
    commit("prior", ["a.py", "b.py"])
    base = commit("anchor", ["a.py", "c.py"])
    commit("future", ["a.py", "d.py"])
    paths = {"a.py", "b.py", "c.py", "d.py"}
    edges = mine_cochange(tmp_path, base, paths, min_cooccurrence=1)
    assert {(e.src_path, e.dst_path) for e in edges} == {
        ("a.py", "b.py"),
        ("b.py", "a.py"),
    }


def test_metrics_require_exact_canonical_path():
    ranked = ["tests/orders.py", "src/Orders.py", "src/orders.py.bak", "src/orders.py"]
    metrics = compute_instance_metrics(ranked, ["src/orders.py", "src/helpers.py"])
    assert metrics["first_gold_rank"] == 4
    assert metrics["mrr"] == 0.25
    assert metrics["hit"]["3"] == metrics["recall"]["3"] == 0
    assert metrics["hit"]["5"] == 1
    assert metrics["recall"]["5"] == 0.5


def test_ego_graph_caps_nodes_and_preserves_all_endpoints(tmp_path):
    pytest.importorskip("numpy")
    from engine.ego import build_ego
    from engine.features import ontology
    from eval.phase2_audit import audit_graph
    from indexer.indexer import index_repo

    repo = tmp_path / "repo"
    repo.mkdir()
    source = "\n".join(f"def func_{i}(): return {i}" for i in range(330))
    (repo / "module.py").write_text(source)
    db = tmp_path / "graph.sqlite"
    index_repo(repo, db, mine_cochange=False)
    with ontology(db) as sql:
        snapshot = sql.execute(
            "SELECT value FROM meta WHERE key='snapshot'"
        ).fetchone()[0]
        assert sql.execute("SELECT COUNT(*) FROM nodes").fetchone()[0] > 300
    ranking = {"snapshot": snapshot, "files": [{"path": "module.py", "score": 1.0}]}
    graph, _ = build_ego(db, ranking)
    assert len(graph["nodes"]) == 300
    assert graph["relations"]
    audit_graph(graph)
    with pytest.raises(ValueError):
        build_ego(db, ranking, cap=301)
    graph["relations"][0][1] = 300
    with pytest.raises(AssertionError):
        audit_graph(graph)
