"""Regression tests for incremental importer invalidation and re-resolution (#9, #10, #11)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from ontograph.config import IndexPolicy
from ontograph.index.incremental import canonical_dump
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.snapshots import pin_snapshot


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)


def _commit_all(repo: Path, message: str) -> None:
    _git(repo, "add", "-A")
    _git(
        repo,
        "-c",
        "user.name=QA",
        "-c",
        "user.email=qa@example.org",
        "commit",
        "-qm",
        message,
    )


def _ref_targets(repo: Path, cache_dir: Path) -> list[tuple[str, str]]:
    with pin_snapshot(repo, cache_dir=cache_dir) as snap:
        return [
            (str(r[0]), str(r[1]))
            for r in snap.conn.execute(
                "SELECT resolution_status, target_key FROM refs ORDER BY target_key, ref_key"
            ).fetchall()
        ]


def _assert_matches_fresh(
    repo: Path,
    inc_cache: Path,
    fresh_cache: Path,
    policy: IndexPolicy,
) -> list[tuple[str, str]]:
    if fresh_cache.exists():
        shutil.rmtree(fresh_cache)
    sync_workspace(repo, SyncOptions(cache_dir=fresh_cache, policy=policy, force=True))
    with (
        pin_snapshot(repo, cache_dir=inc_cache) as s_inc,
        pin_snapshot(repo, cache_dir=fresh_cache) as s_fresh,
    ):
        assert canonical_dump(s_inc.conn, s_inc.graph) == canonical_dump(
            s_fresh.conn, s_fresh.graph
        )
        return [
            (str(r[0]), str(r[1]))
            for r in s_inc.conn.execute(
                "SELECT resolution_status, target_key FROM refs ORDER BY target_key, ref_key"
            ).fetchall()
        ]


@pytest.mark.parametrize("pack_cas", [True, False], ids=["packed", "unpacked"])
@pytest.mark.parametrize("state", ["staged", "committed"])
@pytest.mark.parametrize("mutation", ["delete", "rename", "move"])
def test_issue_9_js_module_delete_rename_move_refreshes_importer(
    tmp_path: Path,
    mutation: str,
    state: str,
    pack_cas: bool,
) -> None:
    repo = tmp_path / "project"
    _init_git_repo(repo)
    (repo / "pricing.js").write_text(
        "export function discount(x) { return x - 1; }\n", encoding="utf-8"
    )
    (repo / "cart.js").write_text(
        "import { discount } from './pricing.js';\n"
        "export function total(x) { return discount(x); }\n",
        encoding="utf-8",
    )
    _commit_all(repo, "baseline")

    pol = IndexPolicy(pack_cas_blobs=pack_cas)
    c_inc = tmp_path / "inc"
    c_fresh = tmp_path / "fresh"

    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    base_refs = _ref_targets(repo, c_inc)
    assert base_refs == [
        ("IMPORT_BINDING", "file:pricing.js"),
        ("IMPORT_BINDING", "sym:pricing.js:discount:function"),
    ]

    if mutation == "delete":
        _git(repo, "rm", "-q", "pricing.js")
    elif mutation == "rename":
        _git(repo, "mv", "pricing.js", "sale.js")
    elif mutation == "move":
        (repo / "sub").mkdir()
        _git(repo, "mv", "pricing.js", "sub/pricing.js")
    if state == "committed":
        _commit_all(repo, mutation)

    r_inc = sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert r_inc.generation == 2
    assert r_inc.failed_files == 0
    assert r_inc.partial_files == 0
    refs_after = _assert_matches_fresh(repo, c_inc, c_fresh, pol)
    assert refs_after == []


@pytest.mark.parametrize("pack_cas", [True, False], ids=["packed", "unpacked"])
@pytest.mark.parametrize("state", ["untracked", "staged", "committed"])
def test_issue_10_adding_missing_js_module_resolves_importer(
    tmp_path: Path,
    state: str,
    pack_cas: bool,
) -> None:
    repo = tmp_path / "project"
    _init_git_repo(repo)
    (repo / "cart.js").write_text(
        "import { discount } from './pricing.js';\n"
        "export function total(x) { return discount(x); }\n",
        encoding="utf-8",
    )
    _commit_all(repo, "baseline")

    pol = IndexPolicy(pack_cas_blobs=pack_cas)
    c_inc = tmp_path / "inc"
    c_fresh = tmp_path / "fresh"

    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert _ref_targets(repo, c_inc) == []

    (repo / "pricing.js").write_text(
        "export function discount(x) { return x - 1; }\n", encoding="utf-8"
    )
    if state == "staged":
        _git(repo, "add", "pricing.js")
    elif state == "committed":
        _commit_all(repo, "add pricing")

    r_inc = sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert r_inc.indexed_files == 2
    assert r_inc.failed_files == 0
    refs_after = _assert_matches_fresh(repo, c_inc, c_fresh, pol)
    assert refs_after == [
        ("IMPORT_BINDING", "file:pricing.js"),
        ("IMPORT_BINDING", "sym:pricing.js:discount:function"),
    ]


@pytest.mark.parametrize("pack_cas", [True, False], ids=["packed", "unpacked"])
@pytest.mark.parametrize("state", ["unstaged", "staged", "committed"])
def test_issue_11_renaming_exported_js_function_clears_stale_call_ref(
    tmp_path: Path,
    state: str,
    pack_cas: bool,
) -> None:
    repo = tmp_path / "project"
    _init_git_repo(repo)
    (repo / "pricing.js").write_text(
        "export function discount(x) { return x - 1; }\n", encoding="utf-8"
    )
    (repo / "cart.js").write_text(
        "import { discount } from './pricing.js';\n"
        "export function total(x) { return discount(x); }\n",
        encoding="utf-8",
    )
    _commit_all(repo, "baseline")

    pol = IndexPolicy(pack_cas_blobs=pack_cas)
    c_inc = tmp_path / "inc"
    c_fresh = tmp_path / "fresh"

    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert _ref_targets(repo, c_inc) == [
        ("IMPORT_BINDING", "file:pricing.js"),
        ("IMPORT_BINDING", "sym:pricing.js:discount:function"),
    ]

    (repo / "pricing.js").write_text(
        "export function rebate(x) { return x - 1; }\n", encoding="utf-8"
    )
    if state == "staged":
        _git(repo, "add", "pricing.js")
    elif state == "committed":
        _commit_all(repo, "rename discount")

    r_inc = sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert r_inc.failed_files == 0
    assert r_inc.partial_files == 0
    refs_after = _assert_matches_fresh(repo, c_inc, c_fresh, pol)
    assert refs_after == [("IMPORT_BINDING", "file:pricing.js")]


def test_export_rename_preserves_sibling_imports_on_unchanged_importer(tmp_path: Path) -> None:
    repo = tmp_path / "project"
    _init_git_repo(repo)
    (repo / "pricing.js").write_text(
        "export function discount(x) { return x - 1; }\n", encoding="utf-8"
    )
    (repo / "tax.js").write_text(
        "export function computeTax(x) { return x * 0.1; }\n", encoding="utf-8"
    )
    (repo / "cart.js").write_text(
        "import { discount } from './pricing.js';\n"
        "import { computeTax } from './tax.js';\n"
        "export function total(x) { return discount(x) + computeTax(x); }\n",
        encoding="utf-8",
    )
    _commit_all(repo, "baseline")

    pol = IndexPolicy()
    c_inc = tmp_path / "inc"
    c_fresh = tmp_path / "fresh"
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))

    (repo / "pricing.js").write_text(
        "export function rebate(x) { return x - 1; }\n", encoding="utf-8"
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))

    refs_after = _assert_matches_fresh(repo, c_inc, c_fresh, pol)
    assert refs_after == [
        ("IMPORT_BINDING", "file:pricing.js"),
        ("IMPORT_BINDING", "file:tax.js"),
        ("IMPORT_BINDING", "sym:tax.js:computeTax:function"),
    ]


def test_transitive_barrel_reexport_add_rename_and_delete(tmp_path: Path) -> None:
    repo = tmp_path / "project"
    _init_git_repo(repo)
    (repo / "index.js").write_text(
        "export { discount } from './pricing.js';\n", encoding="utf-8"
    )
    (repo / "cart.js").write_text(
        "import { discount } from './index.js'; export function total(x) { return discount(x); }\n",
        encoding="utf-8",
    )
    _commit_all(repo, "baseline")

    pol = IndexPolicy()
    c_inc = tmp_path / "inc"
    c_fresh = tmp_path / "fresh"
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert _ref_targets(repo, c_inc) == [("IMPORT_BINDING", "file:index.js")]

    # Add missing target module (untracked) -> barrel AND consumer resolve
    (repo / "pricing.js").write_text(
        "export function discount(x) { return x - 1; }\n", encoding="utf-8"
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    refs_added = _assert_matches_fresh(repo, c_inc, c_fresh, pol)
    assert ("IMPORT_BINDING", "sym:pricing.js:discount:function") in refs_added
    assert ("IMPORT_BINDING", "file:pricing.js") in refs_added

    # Rename exported symbol in place (unstaged) -> stale symbol disappears downstream
    (repo / "pricing.js").write_text(
        "export function rebate(x) { return x - 1; }\n", encoding="utf-8"
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    refs_renamed = _assert_matches_fresh(repo, c_inc, c_fresh, pol)
    assert ("IMPORT_BINDING", "sym:pricing.js:discount:function") not in refs_renamed
    assert ("IMPORT_BINDING", "file:pricing.js") in refs_renamed

    # Stage deletion -> stale file & symbol refs disappear downstream
    _git(repo, "add", "pricing.js")
    _commit_all(repo, "track pricing")
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    _git(repo, "rm", "-q", "pricing.js")
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    refs_deleted = _assert_matches_fresh(repo, c_inc, c_fresh, pol)
    assert refs_deleted == [("IMPORT_BINDING", "file:index.js")]


def test_python_incremental_add_export_rename_and_delete(tmp_path: Path) -> None:
    repo = tmp_path / "py_project"
    _init_git_repo(repo)
    (repo / "cart.py").write_text(
        "from pricing import discount\n\ndef total(x):\n    return discount(x)\n",
        encoding="utf-8",
    )
    _commit_all(repo, "baseline")

    pol = IndexPolicy()
    c_inc = tmp_path / "inc"
    c_fresh = tmp_path / "fresh"
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert _ref_targets(repo, c_inc) == []

    # Untracked add
    (repo / "pricing.py").write_text("def discount(x):\n    return x - 1\n", encoding="utf-8")
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert _assert_matches_fresh(repo, c_inc, c_fresh, pol) == [
        ("IMPORT_BINDING", "file:pricing.py"),
        ("IMPORT_BINDING", "sym:pricing.py:discount:function"),
    ]

    # Unstaged export rename
    (repo / "pricing.py").write_text("def rebate(x):\n    return x - 1\n", encoding="utf-8")
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert _assert_matches_fresh(repo, c_inc, c_fresh, pol) == [
        ("IMPORT_BINDING", "file:pricing.py"),
    ]

    # Staged deletion
    _git(repo, "add", "pricing.py")
    _commit_all(repo, "add pricing")
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    _git(repo, "rm", "-q", "pricing.py")
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert _assert_matches_fresh(repo, c_inc, c_fresh, pol) == []


def test_non_git_dirty_paths_add_rename_delete_and_root_index(tmp_path: Path) -> None:
    repo = tmp_path / "nongit"
    repo.mkdir()
    (repo / "sub").mkdir()
    (repo / "sub" / "consumer.js").write_text(
        "import { rootFn } from '..';\nexport const v = rootFn(1);\n",
        encoding="utf-8",
    )
    (repo / "caller.js").write_text(
        "import { rootFn } from '.';\nexport const w = rootFn(2);\n",
        encoding="utf-8",
    )

    pol = IndexPolicy(cochange_enabled=False)
    c_inc = tmp_path / "inc"
    c_fresh = tmp_path / "fresh"
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert _ref_targets(repo, c_inc) == []

    # Add root index.js via dirty_paths
    (repo / "index.js").write_text(
        "export function rootFn(x) { return x + 1; }\n", encoding="utf-8"
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol, dirty_paths=("index.js",)))
    refs_added = _assert_matches_fresh(repo, c_inc, c_fresh, pol)
    assert refs_added.count(("IMPORT_BINDING", "file:index.js")) == 2
    assert refs_added.count(("IMPORT_BINDING", "sym:index.js:rootFn:function")) == 2

    # Export rename via dirty_paths
    (repo / "index.js").write_text(
        "export function otherFn(x) { return x + 1; }\n", encoding="utf-8"
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol, dirty_paths=("index.js",)))
    refs_renamed = _assert_matches_fresh(repo, c_inc, c_fresh, pol)
    assert refs_renamed == [
        ("IMPORT_BINDING", "file:index.js"),
        ("IMPORT_BINDING", "file:index.js"),
    ]

    # Delete via dirty_paths
    (repo / "index.js").unlink()
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol, dirty_paths=("index.js",)))
    assert _assert_matches_fresh(repo, c_inc, c_fresh, pol) == []


def test_body_only_edit_in_git_repo_preserves_fast_path(tmp_path: Path) -> None:
    repo = tmp_path / "project"
    _init_git_repo(repo)
    (repo / "pricing.js").write_text(
        "export function discount(x) { return x - 1; }\n", encoding="utf-8"
    )
    (repo / "cart.js").write_text(
        "import { discount } from './pricing.js';\n"
        "export function total(x) { return discount(x); }\n",
        encoding="utf-8",
    )
    _commit_all(repo, "baseline")

    pol = IndexPolicy()
    c_inc = tmp_path / "inc"
    c_fresh = tmp_path / "fresh"
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))

    (repo / "pricing.js").write_text(
        "export function discount(x) { return x - 2; }\n", encoding="utf-8"
    )
    r_inc = sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert r_inc.work_counts.get("body_only_fast_path") == 1
    assert r_inc.work_counts.get("payload_reused") == 1
    assert _assert_matches_fresh(repo, c_inc, c_fresh, pol) == [
        ("IMPORT_BINDING", "file:pricing.js"),
        ("IMPORT_BINDING", "sym:pricing.js:discount:function"),
    ]
