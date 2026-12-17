from __future__ import annotations

from pathlib import Path
import time
import pytest

from indexer.graph_store import GraphStore
from indexer.indexer import index_repo
from tests.conftest import FULL_LANGUAGES


def _assert_equal_to_full(repo: Path, inc_db: Path, full_db: Path, label: str, mine_cochange: bool = False) -> None:
    if full_db.exists():
        full_db.unlink()
    for sfx in ("-wal", "-shm"):
        side = Path(f"{full_db}{sfx}")
        if side.exists():
            side.unlink()
    index_repo(repo, db_path=full_db, force=True, mine_cochange=mine_cochange)
    with GraphStore.open(inc_db) as sa, GraphStore.open(full_db) as sb:
        assert sa.canonical_dump() == sb.canonical_dump(), f"mismatch after {label}"


def _bump_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    now = time.time_ns() + 5_000_000
    import os

    os.utime(path, ns=(now, now))


def test_python_mutation_sequence_and_scoped_resolution(copy_fixture, tmp_path: Path) -> None:
    repo = copy_fixture("python", with_git=True)
    inc_db = tmp_path / "inc.db"
    full_db = tmp_path / "full.db"

    s0 = index_repo(repo, db_path=inc_db, mine_cochange=True)
    assert not s0.noop
    _assert_equal_to_full(repo, inc_db, full_db, "initial", mine_cochange=True)

    s_noop = index_repo(repo, db_path=inc_db, mine_cochange=True)
    assert s_noop.noop is True

    _bump_write(
        repo / "dup_b.py",
        "def shared_op(x):\n    y = x\n    return y\n",
    )
    s_body = index_repo(repo, db_path=inc_db, mine_cochange=True)
    assert not s_body.noop
    assert s_body.files_resolved < s_body.files_total
    _assert_equal_to_full(repo, inc_db, full_db, "edit body", mine_cochange=True)

    _bump_write(
        repo / "utils.py",
        "def clean_v2(value):\n    return _strip_spaces(value)\n\ndef _strip_spaces(value):\n    return value.strip()\n",
    )
    index_repo(repo, db_path=inc_db, mine_cochange=True)
    _assert_equal_to_full(repo, inc_db, full_db, "rename function", mine_cochange=True)

    _bump_write(
        repo / "extra.py",
        "from utils import clean_v2\n\ndef extra_entry(x):\n    return clean_v2(x)\n\ndef unique_global_helper(x):\n    return x\n",
    )
    index_repo(repo, db_path=inc_db, mine_cochange=True)
    _assert_equal_to_full(repo, inc_db, full_db, "add file introducing ambiguity", mine_cochange=True)

    (repo / "dup_a.py").unlink()
    index_repo(repo, db_path=inc_db, mine_cochange=True)
    _assert_equal_to_full(repo, inc_db, full_db, "delete dup resolving ambiguity", mine_cochange=True)

    _bump_write(
        repo / "app.py",
        "from extra import extra_entry\n\ndef dispatch(req):\n    return extra_entry(req)\n",
    )
    index_repo(repo, db_path=inc_db, mine_cochange=True)
    _assert_equal_to_full(repo, inc_db, full_db, "change import", mine_cochange=True)


@pytest.mark.parametrize(
    ("lang", "target", "new_file", "new_content", "edit_content"),
    [
        (
            "javascript",
            "utils.js",
            "added.js",
            "import { cleanRenamed } from './utils';\nexport function runAdded(x) { return cleanRenamed(x); }\n",
            "export function cleanRenamed(x) { return x.trim(); }\n",
        ),
        (
            "typescript",
            "utils/index.ts",
            "added.ts",
            "import { formatText } from './utils';\nexport function runAdded(x: string) { return formatText(x); }\n",
            "export function formatText(v: string): string { return v + '!'; }\n",
        ),
        (
            "tsx",
            "format.tsx",
            "Badge.tsx",
            "import { formatLabel } from './format';\nexport const Badge = () => <span>{formatLabel('x')}</span>;\n",
            "export function formatLabel(raw: string): string { return raw.toUpperCase(); }\n",
        ),
        (
            "java",
            "src/demo/Utils.java",
            "src/demo/Extra.java",
            "package demo;\nimport demo.Utils;\npublic class Extra { public static String go(String s) { return Utils.clean(s); } }\n",
            "package demo;\npublic class Utils { public static String clean(String v) { return v; } }\n",
        ),
        (
            "go",
            "util/util.go",
            "util/more.go",
            "package util\nfunc ExtraGo(s string) string { return Clean(s) }\n",
            "package util\nfunc Clean(s string) string { return s + s }\n",
        ),
        (
            "cpp",
            "include/util.hpp",
            "src/more.cpp",
            '#include "util.hpp"\nint more_fn(int x) { return clean_value(x); }\n',
            "inline int clean_value(int x) { return x * 3; }\n",
        ),
        (
            "rust",
            "src/util.rs",
            "src/more.rs",
            "use crate::util::clean_text;\npub fn more_fn(s: &str) -> usize { clean_text(s) }\n",
            "pub fn clean_text(s: &str) -> usize { s.len() + 1 }\n",
        ),
    ],
)
def test_all_core_fixtures_incremental_equals_full(
    copy_fixture,
    tmp_path: Path,
    lang: str,
    target: str,
    new_file: str,
    new_content: str,
    edit_content: str,
) -> None:
    repo = copy_fixture(lang)
    inc_db = tmp_path / f"{lang}_inc.db"
    full_db = tmp_path / f"{lang}_full.db"

    index_repo(repo, db_path=inc_db, mine_cochange=False)
    _assert_equal_to_full(repo, inc_db, full_db, f"{lang}:initial")

    _bump_write(repo / target, edit_content)
    index_repo(repo, db_path=inc_db, mine_cochange=False)
    _assert_equal_to_full(repo, inc_db, full_db, f"{lang}:edit")

    _bump_write(repo / new_file, new_content)
    index_repo(repo, db_path=inc_db, mine_cochange=False)
    _assert_equal_to_full(repo, inc_db, full_db, f"{lang}:add")

    (repo / new_file).unlink()
    index_repo(repo, db_path=inc_db, mine_cochange=False)
    _assert_equal_to_full(repo, inc_db, full_db, f"{lang}:delete")


def test_larger_synthetic_incremental_equals_full(tmp_path: Path) -> None:
    repo = tmp_path / "synth"
    repo.mkdir()
    for pkg in range(4):
        pdir = repo / f"pkg{pkg}"
        pdir.mkdir()
        (pdir / "__init__.py").write_text("", encoding="utf-8")
        for mod in range(15):
            prev_imp = f"from pkg{pkg}.m{mod - 1} import worker_{pkg}_{mod - 1}\n" if mod > 0 else ""
            call_line = f"    worker_{pkg}_{mod - 1}(x)\n" if mod > 0 else ""
            (pdir / f"m{mod}.py").write_text(
                f"{prev_imp}def worker_{pkg}_{mod}(x):\n{call_line}    return x + {mod}\n",
                encoding="utf-8",
            )

    inc_db = tmp_path / "s_inc.db"
    full_db = tmp_path / "s_full.db"
    s0 = index_repo(repo, db_path=inc_db, mine_cochange=False)
    assert s0.files_total == 64

    _bump_write(
        repo / "pkg2" / "m7.py",
        "from pkg2.m6 import worker_2_6\ndef worker_2_7(x):\n    worker_2_6(x)\n    return x + 700\n",
    )
    s1 = index_repo(repo, db_path=inc_db, mine_cochange=False)
    assert s1.files_resolved <= 5
    _assert_equal_to_full(repo, inc_db, full_db, "synth:single-edit")

    _bump_write(
        repo / "pkg1" / "m3.py",
        "from pkg1.m2 import worker_1_2\ndef worker_1_3_renamed(x):\n    worker_1_2(x)\n    return x\n",
    )
    index_repo(repo, db_path=inc_db, mine_cochange=False)
    _assert_equal_to_full(repo, inc_db, full_db, "synth:rename")

    (repo / "pkg0" / "m10.py").unlink()
    index_repo(repo, db_path=inc_db, mine_cochange=False)
    _assert_equal_to_full(repo, inc_db, full_db, "synth:delete")

    _bump_write(
        repo / "pkg3" / "added.py",
        "from pkg3.m1 import worker_3_1\ndef brand_new(x):\n    return worker_3_1(x)\n",
    )
    index_repo(repo, db_path=inc_db, mine_cochange=False)
    _assert_equal_to_full(repo, inc_db, full_db, "synth:add")
    assert len(FULL_LANGUAGES) == 8


def test_precision_fixtures_incremental_equals_full(copy_fixture, tmp_path: Path) -> None:
    go_repo = copy_fixture("precision_go")
    go_inc = tmp_path / "pgo_inc.db"
    go_full = tmp_path / "pgo_full.db"
    index_repo(go_repo, db_path=go_inc, mine_cochange=False)
    _assert_equal_to_full(go_repo, go_inc, go_full, "precision_go:initial")

    _bump_write(
        go_repo / "other" / "unrelated2.go",
        "package other\ntype UnrelatedTwo struct{}\nfunc (u *UnrelatedTwo) OnlyUniqueMethod() string { return \"dup\" }\n",
    )
    index_repo(go_repo, db_path=go_inc, mine_cochange=False)
    _assert_equal_to_full(go_repo, go_inc, go_full, "precision_go:ambiguity-shift")

    (go_repo / "cmd" / "extra.go").unlink()
    index_repo(go_repo, db_path=go_inc, mine_cochange=False)
    _assert_equal_to_full(go_repo, go_inc, go_full, "precision_go:delete-same-pkg")

    java_repo = copy_fixture("precision_java")
    java_inc = tmp_path / "pjava_inc.db"
    java_full = tmp_path / "pjava_full.db"
    index_repo(java_repo, db_path=java_inc, mine_cochange=False)
    _assert_equal_to_full(java_repo, java_inc, java_full, "precision_java:initial")

    _bump_write(
        java_repo / "src" / "demo" / "Value.java",
        "package demo;\npublic class Value { public static Value newBuilder() { return new Value(); } }\n",
    )
    index_repo(java_repo, db_path=java_inc, mine_cochange=False)
    _assert_equal_to_full(java_repo, java_inc, java_full, "precision_java:add-value-class")

    (java_repo / "src" / "demo" / "Value.java").unlink()
    index_repo(java_repo, db_path=java_inc, mine_cochange=False)
    _assert_equal_to_full(java_repo, java_inc, java_full, "precision_java:delete-value-class")


def test_lexical_shadowing_incremental_equals_full(tmp_path: Path) -> None:
    repo = tmp_path / "lex_inc"
    repo.mkdir()
    _bump_write(
        repo / "store.ts",
        "export function helper() { return 1; }\nexport function useStore() { return { helper: () => 2 }; }\n",
    )
    _bump_write(
        repo / "app.tsx",
        "import { helper, useStore } from './store';\nexport function Widget() { return helper(); }\n",
    )
    inc_db = tmp_path / "inc.db"
    full_db = tmp_path / "full.db"
    index_repo(repo, db_path=inc_db, mine_cochange=False)
    _assert_equal_to_full(repo, inc_db, full_db, "lex:initial")

    _bump_write(
        repo / "app.tsx",
        "import { helper, useStore } from './store';\nexport function Widget() { const { helper } = useStore(); return helper(); }\n",
    )
    index_repo(repo, db_path=inc_db, mine_cochange=False)
    _assert_equal_to_full(repo, inc_db, full_db, "lex:add-shadow")

    _bump_write(
        repo / "app.tsx",
        "import { helper as h, useStore } from './store';\nexport function Widget() { return h(); }\n",
    )
    index_repo(repo, db_path=inc_db, mine_cochange=False)
    _assert_equal_to_full(repo, inc_db, full_db, "lex:alias-import")

