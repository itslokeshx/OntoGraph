"""Regression tests for Phase 9 follow-up (#2 MP, #5 compaction+git, #1 FTS, #3 imports)."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import threading
import warnings
from pathlib import Path

import pytest

from ontograph.config import IndexPolicy
from ontograph.context_packing.excerpts import compact_verbose_docstrings
from ontograph.context_packing.markdown_renderer import (
    MAX_INLINE_MARKDOWN_BYTES,
    cap_bug_markdown_doc,
)
from ontograph.extractors.base import ExtractedImport
from ontograph.extractors.universal_tags import is_universal_tags_available
from ontograph.graph.ontology import RelationFamily
from ontograph.index.pipeline import (
    SyncOptions,
    _collect_git_dirty_snapshot,
    _safe_mp_context,
    sync_workspace,
)
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import LocateBugArgs
from ontograph.resolve.imports import (
    c_cpp_include_roots,
    load_cargo_crate_map,
    load_go_mod_map,
    resolve_c_cpp_import,
    resolve_go_import,
    resolve_java_kotlin_import,
    resolve_rust_import,
    rust_crate_roots,
)
from ontograph.retrieval.lexical import run_fts_bm25
from ontograph.snapshots import pin_snapshot
from ontograph.storage.database import open_database
from ontograph.storage.fts import (
    bulk_insert_fts_documents,
    delete_fts_document,
    is_contentless_fts_table,
    upsert_fts_document,
    verify_fts_integrity,
)
from ontograph.storage.schema import FTS5_SUPPORTS_CONTENTLESS_DELETE


def _init_git(repo: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "ci@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "CI"], cwd=repo, check=True)


def _git_commit_all(repo: Path, msg: str) -> None:
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", msg], cwd=repo, check=True)


def _edges_by_family(db_path: Path, family: RelationFamily) -> list[tuple[str, str, str]]:
    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute(
            """
            SELECT ns.symbol_key, nd.symbol_key, e.provenance
            FROM edges e
            JOIN nodes ns ON ns.node_id = e.src_id
            JOIN nodes nd ON nd.node_id = e.dst_id
            WHERE e.family = ?
            ORDER BY ns.symbol_key, nd.symbol_key
            """,
            (int(family),),
        ).fetchall()
        return [(str(r[0]), str(r[1]), str(r[2])) for r in rows]
    finally:
        conn.close()


def _run_locate_bug_markdown(repo: Path, cache: Path, query: str) -> str:
    state = MCPAppState(MCPServerConfig(workspace=repo, cache_dir=cache))
    try:
        res = handle_locate_bug(
            state,
            LocateBugArgs(query=query, budget="balanced", include_docs=False),
            session_scope="followup_impact",
        )
        doc = json.loads(res.content[0].text)
        _, md = cap_bug_markdown_doc(doc)
        return md
    finally:
        state.close()


# ---------------------------------------------------------------------------
# #2: Fork-free parallel parsing (zero multi-threaded fork() warnings)
# ---------------------------------------------------------------------------


def test_safe_mp_context_never_uses_raw_fork() -> None:
    ctx = _safe_mp_context()
    assert ctx.get_start_method() != "fork"
    assert ctx.get_start_method() in ("forkserver", "spawn")


def test_parallel_parse_with_active_thread_emits_zero_fork_warning(tmp_path: Path) -> None:
    repo = tmp_path / "mp_repo"
    cache = tmp_path / "cache"
    src_dir = repo / "pkg"
    src_dir.mkdir(parents=True)
    for i in range(1060):
        (src_dir / f"m_{i:04d}.py").write_text(
            f"def compute_{i}(x: int) -> int:\n    return x + {i}\n",
            encoding="utf-8",
        )

    stop_evt = threading.Event()
    bg = threading.Thread(target=stop_evt.wait, args=(30.0,), daemon=True)
    bg.start()
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", DeprecationWarning)
            rep = sync_workspace(
                repo,
                SyncOptions(
                    cache_dir=cache,
                    policy=IndexPolicy(cochange_enabled=False),
                ),
            )
    finally:
        stop_evt.set()
        bg.join(timeout=2.0)

    assert rep.indexed_files == 1060
    fork_warnings = [
        str(w.message)
        for w in caught
        if issubclass(w.category, DeprecationWarning) and "fork" in str(w.message).lower()
    ]
    assert fork_warnings == [], f"Unexpected multi-threaded fork() warnings: {fork_warnings}"


# ---------------------------------------------------------------------------
# #5: Unified all-language compaction (<=60L spans) & faster git dirty check
# ---------------------------------------------------------------------------


def test_compact_verbose_docstrings_all_languages_on_short_spans() -> None:
    rust_code = "\n".join(
        [
            "/// Computes adjusted invoice balance.",
            "/// Applies tiered rounding across currencies.",
            "/// Rejects negative principals early.",
            "/// Emits structured audit metadata.",
            "/// Thread-safe and allocation free.",
            "pub fn compute_balance(cents: i64) -> i64 {",
            "    if cents < 0 { return 0; }",
            "    cents + 42",
            "}",
        ]
    )
    comp_rs = compact_verbose_docstrings(rust_code, 1, min_block_lines=4)
    assert "/// ... doc L1-L5 (5 lines):" in comp_rs
    assert "pub fn compute_balance" in comp_rs
    assert "cents + 42" in comp_rs
    assert len(comp_rs) < len(rust_code)

    go_code = "\n".join(
        [
            "import (",
            '    "context"',
            '    "errors"',
            '    "fmt"',
            '    "math"',
            '    "strings"',
            '    "time"',
            ")",
            "// ComputeInvoice calculates total due.",
            "// Applies regional tax brackets.",
            "// Validates non-negative base totals.",
            "// Returns rounded minor units.",
            "func ComputeInvoice(amount int) int {",
            "    return amount * 2",
            "}",
        ]
    )
    comp_go = compact_verbose_docstrings(go_code, 1, min_block_lines=4)
    assert "imports L2-L8" in comp_go
    assert "// ... doc L9-L12 (4 lines):" in comp_go
    assert "func ComputeInvoice" in comp_go

    ts_code = "\n".join(
        [
            "/**",
            " * Formats ledger settlement rows.",
            " * Keeps deterministic ordering.",
            " * Handles multi-currency rounding.",
            " * Returns normalized string.",
            " */",
            "export function formatLedger(amount: number): string {",
            "  return `${amount}`;",
            "}",
        ]
    )
    comp_ts = compact_verbose_docstrings(ts_code, 1, min_block_lines=4)
    assert "/* ... doc L1-L6 (6 lines):" in comp_ts
    assert "export function formatLedger" in comp_ts

    py_code = "\n".join(
        [
            "# Guarded settlement calculator.",
            "# Ensures positive principal.",
            "# Avoids silent truncation.",
            "# Keeps deterministic rounding.",
            "def settle(val: int) -> int:",
            "    return val * 3",
        ]
    )
    comp_py = compact_verbose_docstrings(py_code, 1, min_block_lines=4)
    assert "# ... doc L1-L4 (4 lines):" in comp_py
    assert "def settle" in comp_py


def test_markdown_renderer_compacts_short_non_python_spans() -> None:
    rust_short = "\n".join(
        [
            "//! Module-level settlement docs.",
            "//! Enforces strict non-negative bounds.",
            "//! Preserves deterministic rounding.",
            "//! Zero heap allocations.",
            "pub fn settle(cents: i64) -> i64 {",
            "    cents + 1",
            "}",
        ]
    )
    doc = {
        "status": "OK",
        "mode": "compact_gnn",
        "paths": ["src/settle.rs"],
        "items": [
            {
                "rk": 1,
                "p": 0,
                "primary": True,
                "whole": True,
                "ls": 1,
                "le": 7,
                "ex": rust_short,
            }
        ],
    }
    _, md = cap_bug_markdown_doc(doc)
    assert "//! ... doc L1-L4 (4 lines):" in md
    assert "pub fn settle" in md
    assert "[PRIMARY, COMPACTED]" in md
    assert len(md.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES


def test_git_dirty_snapshot_expands_untracked_dirs_and_syncs(tmp_path: Path) -> None:
    repo = tmp_path / "git_repo"
    cache = tmp_path / "cache"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "base.py").write_text("def base_fn() -> int:\n    return 1\n", encoding="utf-8")
    _init_git(repo)
    _git_commit_all(repo, "init")

    rep1 = sync_workspace(
        repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False))
    )
    assert rep1.indexed_files == 1

    # 1. Modify tracked file, 2. untracked file in tracked dir, 3. nested untracked dir
    (repo / "src" / "base.py").write_text("def base_fn() -> int:\n    return 2\n", encoding="utf-8")
    (repo / "src" / "extra.py").write_text(
        "def extra_fn() -> int:\n    return 3\n", encoding="utf-8"
    )
    (repo / "new_pkg" / "sub").mkdir(parents=True)
    (repo / "new_pkg" / "sub" / "deep.py").write_text(
        "def deep_fn() -> int:\n    return 4\n", encoding="utf-8"
    )

    head, dirty_paths, overflow = _collect_git_dirty_snapshot(repo)
    assert head is not None
    assert overflow is False
    assert set(dirty_paths) == {"src/base.py", "src/extra.py", "new_pkg/sub/deep.py"}

    rep2 = sync_workspace(
        repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False))
    )
    assert rep2.indexed_files == 3
    with pin_snapshot(repo, cache_dir=cache) as p:
        assert "return 2" in p.read_source("src/base.py").text
        assert "def deep_fn" in p.read_source("new_pkg/sub/deep.py").text


# ---------------------------------------------------------------------------
# #1: Contentless FTS5 body drop + SQLite < 3.43 backwards compatibility
# ---------------------------------------------------------------------------


def test_contentless_fts_drops_duplicate_body_and_preserves_bm25_and_lifecycle(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "fts_repo"
    cache = tmp_path / "cache"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "alpha.py").write_text(
        "# xylophone_unique_body_marker_991\n"
        "def process_order(total: int) -> int:\n"
        "    return total + 7\n",
        encoding="utf-8",
    )
    (repo / "src" / "beta.py").write_text(
        "def helper_beta(n: int) -> int:\n    return n * 2\n",
        encoding="utf-8",
    )
    sync_workspace(
        repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False))
    )

    conn = sqlite3.connect(str(cache / "index.db"))
    try:
        assert is_contentless_fts_table(conn, "fts_files") is FTS5_SUPPORTS_CONTENTLESS_DELETE
        assert verify_fts_integrity(conn)["integrity_ok"] is True
        if FTS5_SUPPORTS_CONTENTLESS_DELETE:
            bodies = [str(r[0]) for r in conn.execute("SELECT body FROM fts_docs").fetchall()]
            assert bodies and all(b == "" for b in bodies)
    finally:
        conn.close()

    with pin_snapshot(repo, cache_dir=cache) as snap:
        res = run_fts_bm25(snap, "xylophone_unique_body_marker_991", limit=10)
        assert res.hits
        assert res.hits[0].path == "src/alpha.py"
        assert "body" in res.hits[0].matched_fields
        assert "xylophone_unique_body_marker_991" in res.hits[0].matched_terms

    # Update + delete lifecycle must keep FTS index clean
    (repo / "src" / "alpha.py").write_text(
        "# zebra_updated_marker_442\ndef process_order(total: int) -> int:\n    return total + 8\n",
        encoding="utf-8",
    )
    (repo / "src" / "beta.py").unlink()
    sync_workspace(
        repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False))
    )

    conn2 = sqlite3.connect(str(cache / "index.db"))
    try:
        assert verify_fts_integrity(conn2)["integrity_ok"] is True
    finally:
        conn2.close()

    with pin_snapshot(repo, cache_dir=cache) as snap2:
        assert run_fts_bm25(snap2, "xylophone_unique_body_marker_991", limit=10).hits == []
        res_new = run_fts_bm25(snap2, "zebra_updated_marker_442", limit=10)
        assert res_new.hits and res_new.hits[0].path == "src/alpha.py"


def test_legacy_external_content_fts_compat_for_sqlite_pre_343(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_pre343.db"
    conn = open_database(db_path)
    try:
        # Replace FTS virtual tables with SQLite < 3.43 (e.g. 3.40.1) external-content schema
        conn.execute("DROP TABLE fts_files")
        conn.execute("DROP TABLE fts_doc_files")
        conn.execute(
            """
            CREATE VIRTUAL TABLE fts_files USING fts5(
                path, identifiers, literals, body,
                content='fts_docs',
                content_rowid='file_id',
                tokenize='unicode61 tokenchars _'
            )
            """
        )
        conn.execute(
            """
            CREATE VIRTUAL TABLE fts_doc_files USING fts5(
                path, identifiers, literals, body,
                content='fts_docs',
                content_rowid='file_id',
                tokenize='unicode61 tokenchars _'
            )
            """
        )
        conn.execute(
            """
            INSERT INTO files(
                file_id, path, language, sha256, size, mtime_ns, parse_status,
                generation, encoding, encoding_reliable, line_ending
            )
            VALUES (1, 'src/a.py', 'python', 'aaa', 50, 1, 'PARSED', 1, 'utf-8', 1, 'LF'),
                   (2, 'docs/readme.md', 'markdown', 'bbb', 40, 1, 'NOT_APPLICABLE', 1,
                    'utf-8', 1, 'LF')
            """
        )
        assert is_contentless_fts_table(conn, "fts_files") is False
        assert is_contentless_fts_table(conn, "fts_doc_files") is False

        bulk_insert_fts_documents(
            conn,
            [
                (1, "src/a.py", "compute_tax", "", "def compute_tax(): return 1"),
                (2, "docs/readme.md", "", "", "architecture overview guide"),
            ],
        )
        assert verify_fts_integrity(conn)["integrity_ok"] is True
        rows = conn.execute(
            "SELECT rowid FROM fts_files WHERE fts_files MATCH 'compute_tax'"
        ).fetchall()
        assert [int(r[0]) for r in rows] == [1]

        upsert_fts_document(
            conn, 1, "src/a.py", "recompute_fee", "", "def recompute_fee(): return 2"
        )
        assert verify_fts_integrity(conn)["integrity_ok"] is True
        rows2 = conn.execute(
            "SELECT rowid FROM fts_files WHERE fts_files MATCH 'recompute_fee'"
        ).fetchall()
        assert [int(r[0]) for r in rows2] == [1]

        delete_fts_document(conn, 1)
        conn.execute("DELETE FROM files WHERE file_id = 1")
        assert verify_fts_integrity(conn)["integrity_ok"] is True
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# #3: Structural import resolvers (unit tests, no optional grammars required)
# ---------------------------------------------------------------------------


def test_go_import_resolver_with_go_mod() -> None:
    known = {
        "go.mod",
        "cmd/app/main.go",
        "pkg/billing/billing.go",
        "pkg/billing/invoice.go",
        "pkg/billing/invoice_test.go",
        "services/auth/go.mod",
        "services/auth/token/verify.go",
    }
    contents: dict[str, tuple[bytes, object]] = {
        "go.mod": (b"module github.com/acme/proj\n\ngo 1.22\n", None),
        "services/auth/go.mod": (b"module github.com/acme/proj/services/auth\n\ngo 1.22\n", None),
    }
    mods = load_go_mod_map(contents)
    tgt, is_ext, note = resolve_go_import(
        "cmd/app/main.go", "github.com/acme/proj/pkg/billing", known, mods
    )
    assert tgt == "pkg/billing/billing.go"
    assert not is_ext
    assert note == "go_mod_prefix"

    tgt2, is_ext2, _ = resolve_go_import(
        "cmd/app/main.go", "github.com/acme/proj/services/auth/token", known, mods
    )
    assert tgt2 == "services/auth/token/verify.go"
    assert not is_ext2

    tgt_ext, is_ext_std, _ = resolve_go_import("cmd/app/main.go", "fmt", known, mods)
    assert tgt_ext is None and is_ext_std is True


def test_rust_import_resolver_crate_super_self_mod_and_workspace() -> None:
    known = {
        "Cargo.toml",
        "crates/core/Cargo.toml",
        "crates/core/src/lib.rs",
        "crates/core/src/ledger/mod.rs",
        "crates/core/src/ledger/balance.rs",
        "crates/core/src/shared.rs",
        "crates/util/Cargo.toml",
        "crates/util/src/lib.rs",
        "crates/util/src/math.rs",
    }
    contents: dict[str, tuple[bytes, object]] = {
        "crates/core/Cargo.toml": (b'[package]\nname = "acme-core"\n', None),
        "crates/util/Cargo.toml": (b'[package]\nname = "acme-util"\n', None),
    }
    roots = rust_crate_roots(known)
    crates = load_cargo_crate_map(contents, known)

    # mod ledger;
    t_mod, ext_mod, _ = resolve_rust_import(
        "crates/core/src/lib.rs",
        ExtractedImport(
            "<module>", "ledger", (("ledger", "ledger"),), 0, 10, 1, 1, relative_level=1
        ),
        known,
        roots,
        cargo_crates=crates,
    )
    assert t_mod == "crates/core/src/ledger/mod.rs" and not ext_mod

    # use crate::ledger::balance::compute_balance;
    t_crate, ext_crate, _ = resolve_rust_import(
        "crates/core/src/lib.rs",
        ExtractedImport("<module>", "crate::ledger::balance::compute_balance", (), 0, 10, 1, 1),
        known,
        roots,
        cargo_crates=crates,
    )
    assert t_crate == "crates/core/src/ledger/balance.rs" and not ext_crate

    # use super::super::shared::apply_fee; from leaf file crates/core/src/ledger/balance.rs
    t_sup, ext_sup, _ = resolve_rust_import(
        "crates/core/src/ledger/balance.rs",
        ExtractedImport("<module>", "super::super::shared::apply_fee", (), 0, 10, 1, 1),
        known,
        roots,
        cargo_crates=crates,
    )
    assert t_sup == "crates/core/src/shared.rs" and not ext_sup

    # use self::balance::compute_balance; from crates/core/src/ledger/mod.rs
    t_self, ext_self, _ = resolve_rust_import(
        "crates/core/src/ledger/mod.rs",
        ExtractedImport("<module>", "self::balance::compute_balance", (), 0, 10, 1, 1),
        known,
        roots,
        cargo_crates=crates,
    )
    assert t_self == "crates/core/src/ledger/balance.rs" and not ext_self

    # Cross-crate workspace import
    t_ws, ext_ws, _ = resolve_rust_import(
        "crates/core/src/lib.rs",
        ExtractedImport("<module>", "acme_util::math::round_cents", (), 0, 10, 1, 1),
        known,
        roots,
        cargo_crates=crates,
    )
    assert t_ws == "crates/util/src/math.rs" and not ext_ws

    # External std crate
    t_std, ext_std, _ = resolve_rust_import(
        "crates/core/src/lib.rs",
        ExtractedImport("<module>", "std::collections::HashMap", (), 0, 10, 1, 1),
        known,
        roots,
        cargo_crates=crates,
    )
    assert t_std is None and ext_std is True


def test_java_kotlin_import_resolver() -> None:
    known = {
        "src/main/java/com/acme/app/OrderController.java",
        "src/main/java/com/acme/billing/InvoiceService.java",
        "src/main/java/com/acme/billing/TaxUtils.java",
        "src/main/kotlin/com/acme/billing/DiscountEngine.kt",
    }
    t1, ext1, _ = resolve_java_kotlin_import(
        "src/main/java/com/acme/app/OrderController.java",
        "com.acme.billing.InvoiceService",
        known,
    )
    assert t1 == "src/main/java/com/acme/billing/InvoiceService.java" and not ext1

    # import static com.acme.billing.TaxUtils.computeTax
    t2, ext2, _ = resolve_java_kotlin_import(
        "src/main/java/com/acme/app/OrderController.java",
        "com.acme.billing.TaxUtils.computeTax",
        known,
    )
    assert t2 == "src/main/java/com/acme/billing/TaxUtils.java" and not ext2

    # Kotlin target
    t3, ext3, _ = resolve_java_kotlin_import(
        "src/main/kotlin/com/acme/app/Main.kt",
        "com.acme.billing.DiscountEngine",
        known,
    )
    assert t3 == "src/main/kotlin/com/acme/billing/DiscountEngine.kt" and not ext3

    # External stdlib
    t4, ext4, _ = resolve_java_kotlin_import(
        "src/main/java/com/acme/app/OrderController.java",
        "java.util.List",
        known,
    )
    assert t4 is None and ext4 is True


def test_c_cpp_import_resolver_quoted_vs_system() -> None:
    known = {
        "include/core/engine.hpp",
        "src/core/engine.cpp",
        "src/shared/calc.hpp",
        "src/app/main.cpp",
    }
    exp_roots, all_roots = c_cpp_include_roots(known)

    # Quoted include from workspace include/ dir
    t1, ext1, _ = resolve_c_cpp_import(
        "src/app/main.cpp",
        ExtractedImport("<module>", "core/engine.hpp", (), 0, 10, 1, 1, relative_level=1),
        known,
        all_roots,
        exp_roots,
    )
    assert t1 == "include/core/engine.hpp" and not ext1

    # Quoted relative include
    t2, ext2, _ = resolve_c_cpp_import(
        "src/app/main.cpp",
        ExtractedImport("<module>", "../shared/calc.hpp", (), 0, 10, 1, 1, relative_level=1),
        known,
        all_roots,
        exp_roots,
    )
    assert t2 == "src/shared/calc.hpp" and not ext2

    # Angle-bracket workspace include in include/
    t3, ext3, _ = resolve_c_cpp_import(
        "src/app/main.cpp",
        ExtractedImport("<module>", "core/engine.hpp", (), 0, 10, 1, 1, relative_level=0),
        known,
        all_roots,
        exp_roots,
    )
    assert t3 == "include/core/engine.hpp" and not ext3

    # System header <vector> must stay external
    t4, ext4, _ = resolve_c_cpp_import(
        "src/app/main.cpp",
        ExtractedImport("<module>", "vector", (), 0, 10, 1, 1, relative_level=0),
        known,
        all_roots,
        exp_roots,
    )
    assert t4 is None and ext4 is True


# ---------------------------------------------------------------------------
# #3: End-to-end IMPORTS + CALLS + ## Impact tests (guarded on [grammars])
# ---------------------------------------------------------------------------


def test_e2e_go_imports_calls_and_impact(tmp_path: Path) -> None:
    if not is_universal_tags_available():
        pytest.skip("optional [grammars] extra not installed")
    repo = tmp_path / "go_proj"
    cache = tmp_path / "cache"
    (repo / "cmd" / "app").mkdir(parents=True)
    (repo / "pkg" / "billing").mkdir(parents=True)
    (repo / "go.mod").write_text("module github.com/acme/proj\n\ngo 1.22\n", encoding="utf-8")
    (repo / "pkg" / "billing" / "invoice.go").write_text(
        "package billing\n\n"
        "func ComputeInvoiceTotal(cents int) int {\n"
        "    if cents < 0 {\n"
        "        return 0\n"
        "    }\n"
        "    return cents * 2\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "cmd" / "app" / "main.go").write_text(
        "package main\n\n"
        "import (\n"
        '    "fmt"\n'
        '    bill "github.com/acme/proj/pkg/billing"\n'
        ")\n\n"
        "func RunOrderPipeline(cents int) int {\n"
        "    total := bill.ComputeInvoiceTotal(cents)\n"
        "    fmt.Println(total)\n"
        "    return total\n"
        "}\n",
        encoding="utf-8",
    )

    sync_workspace(
        repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False))
    )
    db = cache / "index.db"
    imp_edges = _edges_by_family(db, RelationFamily.IMPORTS)
    call_edges = _edges_by_family(db, RelationFamily.CALLS)

    assert any(
        s == "file:cmd/app/main.go" and d == "file:pkg/billing/invoice.go" and p == "go_mod_prefix"
        for s, d, p in imp_edges
    ), f"Missing Go IMPORTS edge: {imp_edges}"
    assert any(
        "RunOrderPipeline" in s and "ComputeInvoiceTotal" in d for s, d, _ in call_edges
    ), f"Missing Go CALLS edge: {call_edges}"

    md = _run_locate_bug_markdown(repo, cache, "ComputeInvoiceTotal negative cents bug")
    assert len(md.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
    assert "## Impact" in md
    assert "cmd/app/main.go" in md


def test_e2e_rust_imports_calls_and_impact(tmp_path: Path) -> None:
    if not is_universal_tags_available():
        pytest.skip("optional [grammars] extra not installed")
    repo = tmp_path / "rust_proj"
    cache = tmp_path / "cache"
    (repo / "src" / "ledger").mkdir(parents=True)
    (repo / "Cargo.toml").write_text('[package]\nname = "acme-ledger"\n', encoding="utf-8")
    (repo / "src" / "shared.rs").write_text(
        "pub fn apply_fee(cents: i64) -> i64 {\n    cents + 5\n}\n",
        encoding="utf-8",
    )
    (repo / "src" / "ledger" / "mod.rs").write_text(
        "pub mod balance;\n\n"
        "pub fn reconcile(cents: i64) -> i64 {\n    cents + 1\n}\n\n"
        "pub fn audit(cents: i64) -> i64 {\n    cents + 2\n}\n",
        encoding="utf-8",
    )
    (repo / "src" / "ledger" / "balance.rs").write_text(
        "use super::super::shared::apply_fee;\n\n"
        "pub fn compute_balance(cents: i64) -> i64 {\n"
        "    if cents < 0 {\n"
        "        return 0;\n"
        "    }\n"
        "    apply_fee(cents)\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "src" / "main.rs").write_text(
        "mod ledger;\n"
        "mod shared;\n"
        "use crate::ledger::balance::compute_balance;\n"
        "use crate::ledger::{reconcile, audit as ledger_audit};\n\n"
        "fn run_pipeline(x: i64) -> i64 {\n"
        "    let a = compute_balance(x);\n"
        "    let b = reconcile(a);\n"
        "    ledger_audit(b)\n"
        "}\n",
        encoding="utf-8",
    )

    sync_workspace(
        repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False))
    )
    db = cache / "index.db"
    imp_edges = _edges_by_family(db, RelationFamily.IMPORTS)
    call_edges = _edges_by_family(db, RelationFamily.CALLS)

    assert any(
        s == "file:src/main.rs" and d == "file:src/ledger/balance.rs" for s, d, _ in imp_edges
    ), f"Missing Rust crate:: IMPORTS edge: {imp_edges}"
    assert any(
        s == "file:src/ledger/balance.rs" and d == "file:src/shared.rs" for s, d, _ in imp_edges
    ), f"Missing Rust super::super:: IMPORTS edge: {imp_edges}"
    assert any(
        "run_pipeline" in s and "compute_balance" in d for s, d, _ in call_edges
    ), f"Missing Rust compute_balance CALLS edge: {call_edges}"
    assert any(
        "run_pipeline" in s and "audit" in d for s, d, _ in call_edges
    ), f"Missing Rust aliased audit CALLS edge: {call_edges}"
    assert any(
        "compute_balance" in s and "apply_fee" in d for s, d, _ in call_edges
    ), f"Missing Rust apply_fee CALLS edge: {call_edges}"

    md = _run_locate_bug_markdown(repo, cache, "compute_balance negative cents bug")
    assert len(md.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
    assert "## Impact" in md
    assert "src/main.rs" in md


def test_e2e_java_and_kotlin_imports_calls_and_impact(tmp_path: Path) -> None:
    if not is_universal_tags_available():
        pytest.skip("optional [grammars] extra not installed")
    repo = tmp_path / "jvm_proj"
    cache = tmp_path / "cache"
    (repo / "src" / "main" / "java" / "com" / "acme" / "app").mkdir(parents=True)
    (repo / "src" / "main" / "java" / "com" / "acme" / "billing").mkdir(parents=True)
    (repo / "src" / "main" / "kotlin" / "com" / "acme" / "app").mkdir(parents=True)
    (repo / "src" / "main" / "kotlin" / "com" / "acme" / "billing").mkdir(parents=True)

    (repo / "src" / "main" / "java" / "com" / "acme" / "billing" / "TaxUtils.java").write_text(
        "package com.acme.billing;\n\n"
        "public class TaxUtils {\n"
        "    public static int computeTax(int cents) {\n"
        "        return cents / 10;\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "src" / "main" / "java" / "com" / "acme" / "app" / "OrderController.java").write_text(
        "package com.acme.app;\n\n"
        "import java.util.List;\n"
        "import static com.acme.billing.TaxUtils.computeTax;\n\n"
        "public class OrderController {\n"
        "    public int checkout(int cents) {\n"
        "        return cents + computeTax(cents);\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "src" / "main" / "kotlin" / "com" / "acme" / "billing" / "RateCalc.kt").write_text(
        "package com.acme.billing\n\n"
        "object RateCalc {\n"
        "    fun calculateRate(cents: Int): Int = cents / 5\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "src" / "main" / "kotlin" / "com" / "acme" / "app" / "OrderHandler.kt").write_text(
        "package com.acme.app\n\n"
        "import com.acme.billing.RateCalc as RC\n\n"
        "class OrderHandler {\n"
        "    fun handleOrder(cents: Int): Int {\n"
        "        return RC.calculateRate(cents)\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )

    sync_workspace(
        repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False))
    )
    db = cache / "index.db"
    imp_edges = _edges_by_family(db, RelationFamily.IMPORTS)
    call_edges = _edges_by_family(db, RelationFamily.CALLS)

    assert any(
        s == "file:src/main/java/com/acme/app/OrderController.java"
        and d == "file:src/main/java/com/acme/billing/TaxUtils.java"
        for s, d, _ in imp_edges
    ), f"Missing Java import static edge: {imp_edges}"
    assert any(
        s == "file:src/main/kotlin/com/acme/app/OrderHandler.kt"
        and d == "file:src/main/kotlin/com/acme/billing/RateCalc.kt"
        for s, d, _ in imp_edges
    ), f"Missing Kotlin aliased import edge: {imp_edges}"
    assert any(
        "OrderController.checkout" in s and "TaxUtils.computeTax" in d for s, d, _ in call_edges
    ), f"Missing Java static CALLS edge: {call_edges}"
    assert any(
        "OrderHandler.handleOrder" in s and "RateCalc.calculateRate" in d for s, d, _ in call_edges
    ), f"Missing Kotlin aliased CALLS edge: {call_edges}"

    md = _run_locate_bug_markdown(repo, cache, "computeTax rounding bug")
    assert len(md.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
    assert "## Impact" in md
    assert "OrderController.java" in md


def test_e2e_cpp_imports_calls_and_impact(tmp_path: Path) -> None:
    if not is_universal_tags_available():
        pytest.skip("optional [grammars] extra not installed")
    repo = tmp_path / "cpp_proj"
    cache = tmp_path / "cache"
    (repo / "include" / "core").mkdir(parents=True)
    (repo / "src" / "core").mkdir(parents=True)
    (repo / "src" / "shared").mkdir(parents=True)
    (repo / "src" / "app").mkdir(parents=True)

    (repo / "include" / "core" / "engine.hpp").write_text(
        "#pragma once\nint compute_torque(int rpm);\n",
        encoding="utf-8",
    )
    (repo / "src" / "shared" / "calc.hpp").write_text(
        "#pragma once\ninline int scale_rpm(int rpm) { return rpm * 2; }\n",
        encoding="utf-8",
    )
    (repo / "src" / "core" / "engine.cpp").write_text(
        '#include "core/engine.hpp"\n'
        '#include "../shared/calc.hpp"\n\n'
        "int compute_torque(int rpm) {\n"
        "    if (rpm <= 0) return 0;\n"
        "    return scale_rpm(rpm) * 3;\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "src" / "app" / "main.cpp").write_text(
        "#include <vector>\n"
        '#include "core/engine.hpp"\n\n'
        "int run_engine(int rpm) {\n"
        "    return compute_torque(rpm);\n"
        "}\n",
        encoding="utf-8",
    )

    sync_workspace(
        repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False))
    )
    db = cache / "index.db"
    imp_edges = _edges_by_family(db, RelationFamily.IMPORTS)
    call_edges = _edges_by_family(db, RelationFamily.CALLS)

    assert any(
        s == "file:src/app/main.cpp" and d == "file:include/core/engine.hpp"
        for s, d, _ in imp_edges
    ), f"Missing C++ include-dir IMPORTS edge: {imp_edges}"
    assert any(
        s == "file:src/core/engine.cpp" and d == "file:src/shared/calc.hpp"
        for s, d, _ in imp_edges
    ), f"Missing C++ relative IMPORTS edge: {imp_edges}"
    assert any(
        "run_engine" in s and "compute_torque" in d for s, d, _ in call_edges
    ), f"Missing C++ header->cpp CALLS edge: {call_edges}"

    md = _run_locate_bug_markdown(repo, cache, "compute_torque scale_rpm negative bug")
    assert len(md.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
    assert "## Impact" in md
    assert "src/app/main.cpp" in md
