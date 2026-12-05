from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from typing import Callable, Iterator

import pytest

FIXTURES_DIR = Path(__file__).parent / "fixtures"

FULL_LANGUAGES = (
    "python",
    "javascript",
    "typescript",
    "tsx",
    "java",
    "go",
    "cpp",
    "rust",
)


def git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_AUTHOR_NAME"] = "OntoGraph Test"
    env["GIT_AUTHOR_EMAIL"] = "test@ontograph.local"
    env["GIT_COMMITTER_NAME"] = "OntoGraph Test"
    env["GIT_COMMITTER_EMAIL"] = "test@ontograph.local"
    return env


def init_git_repo(repo_dir: Path) -> None:
    env = git_env()
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, env=env, check=True)
    subprocess.run(["git", "add", "."], cwd=repo_dir, env=env, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "initial"],
        cwd=repo_dir,
        env=env,
        check=True,
    )


@pytest.fixture
def copy_fixture(tmp_path: Path) -> Callable[[str, bool], Path]:
    def _copy(language: str, with_git: bool = False) -> Path:
        src = FIXTURES_DIR / language
        dst = tmp_path / f"repo_{language}"
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst)
        if with_git:
            init_git_repo(dst)
        return dst

    return _copy


@pytest.fixture
def open_store(tmp_path: Path) -> Iterator[Callable[[str], object]]:
    from indexer.graph_store import GraphStore

    opened: list[GraphStore] = []

    def _open(name: str = "test.db") -> GraphStore:
        store = GraphStore.open(tmp_path / name)
        opened.append(store)
        return store

    yield _open
    for store in opened:
        store.close()
