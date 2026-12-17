from __future__ import annotations

import math
from pathlib import Path
import subprocess

import pytest

from indexer.git_cochange import mine_cochange
from tests.conftest import git_env


def _commit(repo: Path, updates: dict[str, str], msg: str) -> str:
    env = git_env()
    for rel, content in updates.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", msg], cwd=repo, env=env, check=True)
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return sha


def test_cochange_weights_filters_and_leak_safety(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = git_env()
    subprocess.run(["git", "init", "-q"], cwd=repo, env=env, check=True)

    _commit(repo, {"a.py": "1", "b.py": "1"}, "c1")
    _commit(repo, {"a.py": "2", "b.py": "2"}, "c2")
    _commit(repo, {"a.py": "3", "c.py": "1"}, "c3")
    bulk = {f"bulk_{i}.py": "x" for i in range(6)}
    bulk["a.py"] = "4"
    bulk["c.py"] = "2"
    _commit(repo, bulk, "bulk refactor")

    base_sha = _commit(repo, {"c.py": "3", "d.py": "1"}, "base commit itself")
    _commit(repo, {"c.py": "4", "d.py": "2"}, "future leak 1")
    _commit(repo, {"c.py": "5", "d.py": "3"}, "future leak 2")

    known = {"a.py", "b.py", "c.py", "d.py"} | {f"bulk_{i}.py" for i in range(6)}
    edges = mine_cochange(
        repo,
        base_commit=base_sha,
        known_paths=known,
        max_files_per_commit=4,
        min_cooccurrence=2,
        top_partners=10,
    )
    edge_map = {(e.src_path, e.dst_path): e.weight for e in edges}

    assert ("c.py", "d.py") not in edge_map
    assert ("d.py", "c.py") not in edge_map
    assert ("a.py", "c.py") not in edge_map

    expected_ab = 2 / math.sqrt(3 * 2)
    assert edge_map[("a.py", "b.py")] == pytest.approx(expected_ab)
    assert edge_map[("b.py", "a.py")] == pytest.approx(expected_ab)


def test_base_commit_itself_is_excluded(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, env=git_env(), check=True)

    _commit(repo, {"x.py": "1", "y.py": "1"}, "before")
    base = _commit(repo, {"x.py": "2", "y.py": "2"}, "at base")
    edges = mine_cochange(repo, base_commit=base, known_paths={"x.py", "y.py"}, min_cooccurrence=2)
    assert edges == []


def test_top_partners_limit(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, env=git_env(), check=True)

    for idx in range(4):
        for rep in range(idx + 2):
            _commit(repo, {"hub.py": f"{idx}-{rep}", f"p{idx}.py": f"{rep}"}, f"c-{idx}-{rep}")
    head = _commit(repo, {"marker.py": "1"}, "marker")
    known = {"hub.py", "p0.py", "p1.py", "p2.py", "p3.py", "marker.py"}
    edges = mine_cochange(
        repo,
        base_commit=head,
        known_paths=known,
        min_cooccurrence=2,
        top_partners=2,
    )
    hub_out = sorted(
        [(e.dst_path, e.weight) for e in edges if e.src_path == "hub.py"],
        key=lambda x: -x[1],
    )
    assert {d for d, _ in hub_out[:2]} == {"p3.py", "p2.py"}


def test_fail_soft_on_non_git_invalid_ref_and_missing_git(tmp_path: Path, monkeypatch) -> None:
    non_git = tmp_path / "plain"
    non_git.mkdir()
    (non_git / "a.py").write_text("x = 1\n", encoding="utf-8")
    assert mine_cochange(non_git, None, {"a.py"}) == []

    repo = tmp_path / "gitrepo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, env=git_env(), check=True)
    _commit(repo, {"a.py": "1", "b.py": "1"}, "c1")
    assert mine_cochange(repo, "deadbeef0000000000000000", {"a.py", "b.py"}) == []

    monkeypatch.setenv("PATH", "")
    assert mine_cochange(repo, None, {"a.py", "b.py"}) == []


def test_replaced_git_anchor_cannot_change_history(tmp_path):
    repo = tmp_path
    subprocess.run(["git", "init", "-q"], cwd=repo, env=git_env(), check=True)
    known = {"old_a.py", "old_b.py", "new_a.py", "new_b.py"}
    _commit(repo, {"old_a.py": "0", "old_b.py": "0"}, "ancestor")
    anchor = _commit(repo, {"old_a.py": "1", "old_b.py": "1"}, "anchor")
    _commit(repo, {"new_a.py": "0", "new_b.py": "0"}, "future 1")
    future = _commit(repo, {"new_a.py": "1", "new_b.py": "1"}, "future 2")
    subprocess.run(["git", "replace", anchor, future], cwd=repo, check=True)
    edges = mine_cochange(repo, anchor, known, min_cooccurrence=1)
    assert {(edge.src_path, edge.dst_path) for edge in edges} == {
        ("old_a.py", "old_b.py"), ("old_b.py", "old_a.py"),
    }
