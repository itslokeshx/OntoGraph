"""Unit tests for hashing, language registry, and deterministic inventory."""

from __future__ import annotations

import subprocess
from pathlib import Path

from ontograph.config import IndexPolicy
from ontograph.index.hashing import observe_source_bytes, sha256_bytes, stable_id
from ontograph.index.inventory import EntryKind, InventoryStatus, discover_inventory
from ontograph.index.languages import DEFAULT_REGISTRY


def test_source_observation_preserves_bom_crlf_and_non_utf8() -> None:
    utf8_crlf = b"\xef\xbb\xbfdef a():\r\n    return '\xc3\xa9'\r\n"
    obs = observe_source_bytes(utf8_crlf)
    assert not obs.is_binary
    assert obs.bom == "utf-8-sig"
    assert obs.encoding == "utf-8-sig"
    assert obs.encoding_reliable
    assert obs.line_ending == "crlf"
    assert obs.sha256 == sha256_bytes(utf8_crlf)

    latin1 = b"# caf\xe9\n"
    obs_l1 = observe_source_bytes(latin1)
    assert not obs_l1.is_binary
    assert obs_l1.encoding == "latin-1-fallback"
    assert not obs_l1.encoding_reliable
    assert obs_l1.text is not None

    binary = b"\x89PNG\r\n\x1a\n\x00\x00"
    obs_bin = observe_source_bytes(binary)
    assert obs_bin.is_binary
    assert obs_bin.text is None


def test_stable_id_is_deterministic() -> None:
    a = stable_id("symbol", "a.py", "Foo.bar", "method")
    b = stable_id("symbol", "a.py", "Foo.bar", "method")
    c = stable_id("symbol", "a.py", "Foo.baz", "method")
    assert a == b
    assert a != c
    assert len(a) == 24


def test_language_registry_doctor_capabilities() -> None:
    caps = {c["language_id"]: c for c in DEFAULT_REGISTRY.doctor_capabilities()}
    for lid in ("javascript", "jsx", "typescript", "tsx", "python"):
        assert caps[lid]["support_level"] == "A"
        assert caps[lid]["smoke_ok"] is True
        assert isinstance(caps[lid]["abi_version"], int)
    assert caps["jsonc"]["support_level"] == "B"
    assert caps["rust"]["support_level"] == "C"


def test_inventory_accounting_git_and_dist_policy(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)

    (repo / ".gitignore").write_text("ignored.py\nignored_dir/\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "uni file \u03bb.ts").write_text("export const x = 1;\n", encoding="utf-8")
    (repo / "empty.py").write_bytes(b"")
    (repo / "ignored.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "ignored_dir").mkdir()
    (repo / "ignored_dir" / "a.js").write_text("export {};\n", encoding="utf-8")
    (repo / "dist").mkdir()
    (repo / "dist" / "lib.js").write_text("export const d = 1;\n", encoding="utf-8")
    (repo / ".env").write_text("SECRET=123\n", encoding="utf-8")
    (repo / ".env.example").write_text("SECRET=changeme\n", encoding="utf-8")
    (repo / "big.txt").write_bytes(b"a" * 1024)

    subprocess.run(
        ["git", "add", "src/uni file \u03bb.ts", "empty.py", ".env.example"],
        cwd=repo,
        check=True,
    )
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

    # Default policy excludes dist, ignored files, .env, oversized (>500B)
    res = discover_inventory(repo, IndexPolicy(max_file_bytes=500))
    by_path = {e.path: e for e in res.entries}

    assert by_path["src/uni file \u03bb.ts"].status == InventoryStatus.INDEXED
    assert by_path["src/uni file \u03bb.ts"].git_tracked is True
    assert by_path["empty.py"].status == InventoryStatus.INDEXED
    assert by_path[".env.example"].status == InventoryStatus.INDEXED
    assert by_path[".env"].reason == "sensitive_file"
    assert by_path["ignored.py"].reason == "gitignore"
    assert by_path["ignored_dir"].entry_kind == EntryKind.PRUNED_DIR
    assert by_path["ignored_dir"].reason == "gitignore"
    assert by_path["dist"].entry_kind == EntryKind.PRUNED_DIR
    assert by_path["dist"].reason == "build_dir:dist"
    assert by_path["big.txt"].reason == "oversized_file"
    assert by_path[".git"].entry_kind == EntryKind.PRUNED_DIR

    # Explicit allow_paths lets dist/ be indexed when configured
    res_allow = discover_inventory(
        repo,
        IndexPolicy(max_file_bytes=500, allow_paths=frozenset({"dist"})),
    )
    by_path_allow = {e.path: e for e in res_allow.entries}
    assert by_path_allow["dist/lib.js"].status == InventoryStatus.INDEXED
