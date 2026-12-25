"""Regression tests for friend-report fixes and full-codebase audit repairs."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from ontograph.config import IndexPolicy
from ontograph.context_packing.expansion import BudgetedExpansionStore
from ontograph.context_packing.markdown_renderer import _code_fence, cap_bug_markdown_doc
from ontograph.errors import GraphValidationError
from ontograph.extractors.web import clean_jsonc
from ontograph.graph.validation import resolve_array_path
from ontograph.index.lifecycle import format_progress_update
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.inputs.security import ProductionRedactor
from ontograph.mcp.auth import is_secret_relative_path
from ontograph.mcp.jsonc import parse_jsonc, remove_jsonc_nested_entry
from ontograph.retrieval.diagnostics import compile_diagnostics
from ontograph.retrieval.service import RetrievalRequest, RetrievalService
from ontograph.runtime_manager import inspect_runtime_status
from ontograph.setup_ux import apply_rules_update
from ontograph.snapshots import pin_snapshot
from ontograph.storage.database import open_database
from ontograph.storage.fts import search_fts
from ontograph.storage.source_store import SourceStore

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


def test_git_revert_and_deleted_untracked_refresh_on_normal_sync(tmp_path: Path) -> None:
    repo = tmp_path / "git_repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    target = repo / "billing.py"
    target.write_text(
        "def compute_total(x):\n    return x + 1  # original_marker\n",
        encoding="utf-8",
    )
    _git(repo, "add", "billing.py")
    _git(repo, "commit", "-m", "initial")

    cdir = tmp_path / "cache"
    pol = IndexPolicy(cochange_enabled=False)
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))

    # Modify tracked file and add untracked file; re-index captures both.
    target.write_text(
        "def compute_total(x):\n    return x + 999  # bug_marker_removed_later\n",
        encoding="utf-8",
    )
    scratch = repo / "temp_helper.py"
    scratch.write_text("def orphan_temp_symbol():\n    return 42\n", encoding="utf-8")
    r_dirty = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    assert not r_dirty.noop
    with pin_snapshot(repo, cache_dir=cdir) as snap_dirty:
        assert b"bug_marker_removed_later" in snap_dirty.read_source("billing.py").content_bytes
        assert b"orphan_temp_symbol" in snap_dirty.read_source("temp_helper.py").content_bytes

    # Revert tracked file to HEAD and remove untracked file; normal sync must clear both.
    _git(repo, "checkout", "--", "billing.py")
    scratch.unlink()
    r_revert = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    assert not r_revert.noop
    with pin_snapshot(repo, cache_dir=cdir) as snap_clean:
        src = snap_clean.read_source("billing.py").content_bytes
        assert b"original_marker" in src
        assert b"bug_marker_removed_later" not in src
        conn = open_database(cdir / "index.db", readonly=True)
        try:
            assert search_fts(conn, "bug_marker_removed_later") == []
            assert search_fts(conn, "orphan_temp_symbol") == []
            assert [h.path for h in search_fts(conn, "original_marker")] == ["billing.py"]
        finally:
            conn.close()


def test_vague_query_accuracy_and_diagnostic_noise_guards(tmp_path: Path) -> None:
    diag = compile_diagnostics(
        query_text="User saw EMPTY EMAIL ERROR EVENT EXPECTED on login; ECONNRESET occurred."
    )
    codes = set(diag.error_codes)
    assert "ECONNRESET" in codes
    for noise in ("EMPTY", "EMAIL", "ERROR", "EVENT", "EXPECTED"):
        assert noise not in codes

    red = ProductionRedactor()
    assert red.redact_line("token: expired password: empty api_key: missing") == (
        "token: expired password: empty api_key: missing"
    )
    redacted_real = red.redact_line("api_key: supersecretvalue1234")
    assert "supersecretvalue1234" not in redacted_real

    repo = tmp_path / "vague_repo"
    repo.mkdir()
    for i in range(40):
        (repo / f"module_{i:02d}.py").write_text(
            f"def worker_{i}(items):\n    return sum(items) + {i}\n",
            encoding="utf-8",
        )
    (repo / "cart_pricing.py").write_text(
        "def apply_coupon_value(subtotal, discount_rate):\n"
        "    # Checkout coupon discount calculation can produce negative total.\n"
        "    if discount_rate > 1:\n"
        "        return subtotal - subtotal * discount_rate\n"
        "    return subtotal * (1 - discount_rate)\n",
        encoding="utf-8",
    )
    cdir = tmp_path / "cache"
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)))

    svc = RetrievalService()
    resp, _, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cdir),
            query_text="when applying a coupon the checkout total becomes negative",
            include_tests=False,
            include_docs=False,
            limit=10,
        )
    )
    top_paths = [c.path for c in resp.full_pool[:10]]
    assert "cart_pricing.py" in top_paths


def test_gnn_diagnostics_reflect_pure_numpy_backend(tmp_path: Path) -> None:
    st = inspect_runtime_status(model_root=tmp_path / "runtime")
    assert st["compact_gnn_requires_torch"] is False

    proc = subprocess.run(
        [sys.executable, "-m", "ontograph.cli", "doctor", "--mcp", "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.stdout.strip()
    payload = json.loads(proc.stdout)
    assert isinstance(payload, dict)
    summary_text = json.dumps(payload).lower()
    assert "pytorch is required" not in summary_text
    assert "torch is required" not in summary_text


def test_packed_cas_default_rotation_stored_size_and_gc_compaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert IndexPolicy().pack_cas_blobs is True
    cdir = tmp_path / "cas_cache"
    db_path = cdir / "index.db"
    conn = open_database(db_path)
    store = SourceStore(cdir / "cas", pack_conn=conn)
    monkeypatch.setattr(SourceStore, "_PACK_ROTATE_BYTES", 200)
    try:
        import random

        rng = random.Random(42)
        blob_a = rng.randbytes(400)
        blob_b = rng.randbytes(400)
        blob_c = rng.randbytes(400)
        conn.execute("BEGIN IMMEDIATE")
        wrote = store.put_packed_batch([(blob_a, None), (blob_b, None), (blob_c, None)], conn)
        conn.execute("COMMIT")
        assert wrote == 3

        import hashlib

        sha_a = hashlib.sha256(blob_a).hexdigest()
        sha_b = hashlib.sha256(blob_b).hexdigest()
        sha_c = hashlib.sha256(blob_c).hexdigest()
        sz_a = store.stored_size(sha_a)
        assert sz_a is not None and sz_a > 0
        packs = sorted((cdir / "cas" / "packs").glob("*.bin"))
        assert len(packs) >= 2

        # Keep only blob_c; dead packs should be removed and live pack compacted/retained.
        removed = store.gc_unreferenced({sha_c})
        assert removed == 2
        assert store.recover_bytes(sha_c) == blob_c
        assert store.stored_size(sha_a) is None
        assert store.stored_size(sha_b) is None
        assert len(list((cdir / "cas" / "packs").glob("*.bin"))) == 1
    finally:
        store.close()
        conn.close()


def test_progress_percentage_eta_and_cli_stderr_isolation(tmp_path: Path) -> None:
    cur, total, msg = format_progress_update(
        {
            "st": "INDEXING",
            "stg": "extracting",
            "proc": 30,
            "disc": 120,
            "eta_ms": 4500,
            "eta_q": True,
        }
    )
    assert (cur, total) == (30.0, 120.0)
    assert "25.0%" in msg
    assert "eta 4.5s" in msg

    repo = tmp_path / "cli_repo"
    repo.mkdir()
    (repo / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    cdir = tmp_path / "cli_cache"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "ontograph.cli",
            "index",
            str(repo),
            "--cache-dir",
            str(cdir),
            "--progress",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    data = json.loads(proc.stdout)
    assert data["generation"] == 1
    assert "%" in proc.stderr or "INDEXING" in proc.stderr or "READY" in proc.stderr


def test_cap_bug_markdown_clears_dropped_delivery_flags_and_code_fence() -> None:
    fenced = _code_fence("```python\nx = 1\n```", "markdown")
    assert fenced[0].startswith("````")
    assert fenced[-1] == "````"

    big_body = "\n".join(f"line_{i} = {i}  # padding text for size cap" for i in range(300))
    doc = {
        "q": "bug query",
        "status": "OK",
        "items": [
            {
                "p": "primary.py",
                "primary": True,
                "ex": "def primary_fn():\n    return 1\n",
                "complete": True,
                "whole": True,
                "ls": 1,
                "le": 2,
            },
            {
                "p": "dropped.py",
                "primary": False,
                "ex": big_body,
                "complete": True,
                "whole": True,
                "ls": 1,
                "le": 300,
                "spans": [{"ls": 1, "le": 50, "ex": big_body[:2000]}],
            },
        ],
    }
    actual_doc, rendered = cap_bug_markdown_doc(doc)
    assert len(rendered.encode("utf-8")) <= 9_800
    dropped = next(it for it in actual_doc["items"] if it["p"] == "dropped.py")
    assert "ex" not in dropped
    assert "complete" not in dropped
    assert "whole" not in dropped
    assert "ls" not in dropped and "le" not in dropped

    exp = BudgetedExpansionStore(max_handles=8, ttl_s=60.0)
    exp.record_query_delivery(
        tool_name="locate_bug",
        workspace_id="ws1",
        snapshot_id="gen:1:abc",
        query_terms=frozenset({"error", "checkout"}),
        budget_bytes=8000,
        delivered_paths={"cart.py"},
        session_scope="s1",
        context_sig="paths:cart.py",
    )
    dup_same, _ = exp.check_repeat_query(
        tool_name="locate_bug",
        workspace_id="ws1",
        snapshot_id="gen:1:abc",
        query_terms=frozenset({"error", "checkout"}),
        budget_bytes=8000,
        session_scope="s1",
        context_sig="paths:cart.py",
    )
    dup_diff, _ = exp.check_repeat_query(
        tool_name="locate_bug",
        workspace_id="ws1",
        snapshot_id="gen:1:abc",
        query_terms=frozenset({"error", "checkout"}),
        budget_bytes=8000,
        session_scope="s1",
        context_sig="paths:billing.py",
    )
    assert dup_same is True
    assert dup_diff is False


def test_security_jsonc_and_rules_audit_fixes(tmp_path: Path) -> None:
    gdir = tmp_path / "graph_gen_1"
    gdir.mkdir()
    with pytest.raises(GraphValidationError):
        resolve_array_path(gdir, {}, "../secret.bin")
    with pytest.raises(GraphValidationError):
        resolve_array_path(gdir, {}, "sub\\arr.bin")

    assert is_secret_relative_path("DIR\\.ENV") is True
    assert is_secret_relative_path(".git") is True
    assert is_secret_relative_path("src/app.py") is False

    cleaned = clean_jsonc('{"msg": "a,}", "arr": [1, 2,],}')
    assert json.loads(cleaned) == {"msg": "a,}", "arr": [1, 2]}

    sample_jsonc = (
        '{\n  "mcpServers": {\n    "keep": {"cmd": "a"},\n    "drop": {"cmd": "b"}\n  }\n}\n'
    )
    updated, status, _ = remove_jsonc_nested_entry(
        sample_jsonc, root_key="mcpServers", server_name="drop"
    )
    assert status == "removed"
    assert parse_jsonc(updated) == {"mcpServers": {"keep": {"cmd": "a"}}}

    ws = tmp_path / "rules_ws"
    ws.mkdir()
    first = apply_rules_update(client="claude-code", workspace_root=ws)
    target = first.target_path
    # Reversed markers must not slice backwards or corrupt existing content.
    target.write_text(
        "<!-- ontograph:end -->\nCustom header\n<!-- ontograph:start -->\n",
        encoding="utf-8",
    )
    second = apply_rules_update(client="claude-code", workspace_root=ws)
    assert second.action == "merged"
    text = target.read_text(encoding="utf-8")
    assert "Custom header" in text
    assert "\n\n<!-- ontograph:rules:start -->" in text


def test_windows_installer_and_manifest_byte_equality() -> None:
    ps1 = (REPO_ROOT / "scripts" / "install.ps1").read_bytes()
    assert b"\r\n" in ps1
    assert b"\n" not in ps1.replace(b"\r\n", b"")
    assert ps1.startswith(b"\xef\xbb\xbf")
    text = ps1.decode("utf-8-sig")
    assert all(ord(ch) < 128 for ch in text)
    assert "LASTEXITCODE" in text
    assert "WindowsApps" in text
    assert "DisableDelayedExpansion" in text
    assert "requirements-ml-cpu.txt" in text

    pkg_manifest = (REPO_ROOT / "src" / "ontograph" / "data" / "install_manifest.json").read_bytes()
    web_manifest = (REPO_ROOT / "website" / "src" / "data" / "install_manifest.json").read_bytes()
    assert pkg_manifest == web_manifest
