"""Adversarial security, untrusted input, zero-execution, and resilience tests."""

from __future__ import annotations

import os
import random
from pathlib import Path

from ontograph.api import audit_snapshot, search_lexical
from ontograph.config import IndexPolicy
from ontograph.index.inventory import InventoryStatus
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.snapshots import pin_snapshot


def test_never_executes_repo_code_or_leaks_secrets(tmp_path: Path) -> None:
    repo = tmp_path / "hostile_repo"
    repo.mkdir()
    marker = tmp_path / "pwned_marker.txt"

    # Top-level malicious side effects in Python and JS MUST NEVER execute
    (repo / "evil.py").write_text(
        f"import pathlib\npathlib.Path({str(marker)!r}).write_text('EXECUTED')\n"
        "raise SystemExit(1)\n",
        encoding="utf-8",
    )
    (repo / "evil.js").write_text(
        f"require('fs').writeFileSync({str(marker)!r}, 'EXECUTED');\n",
        encoding="utf-8",
    )
    (repo / "package.json").write_text(
        f'{{"name":"hostile","scripts":{{"postinstall":"touch {marker}"}}}}',
        encoding="utf-8",
    )
    # Sensitive credential files must be excluded and never enter CAS/FTS
    (repo / ".env").write_text("STRIPE_LIVE_KEY=sk_live_secret_xyz_999\n", encoding="utf-8")
    (repo / "prod.pem").write_text("-----BEGIN PRIVATE KEY-----\nSECRET\n", encoding="utf-8")
    (repo / "id_rsa").write_text("SECRET_RSA_KEY_MATERIAL\n", encoding="utf-8")

    # Malformed config & broken syntax
    (repo / "tsconfig.json").write_text("{ invalid jsonc [[[", encoding="utf-8")
    (repo / "broken.ts").write_text("export function broken( { return ;;", encoding="utf-8")

    # Cyclic symlink
    (repo / "cyc_a").symlink_to(repo / "cyc_b")
    (repo / "cyc_b").symlink_to(repo / "cyc_a")

    # Arbitrary random bytes / invalid UTF-8
    rng = random.Random(99)
    for i in range(5):
        (repo / f"rand_{i}.py").write_bytes(rng.randbytes(40))

    # Unreadable file (skip permission assertion only if running as root uid 0)
    unreadable = repo / "locked.py"
    unreadable.write_text("x = 1\n", encoding="utf-8")
    os.chmod(unreadable, 0o000)

    cdir = tmp_path / "cache"
    try:
        report = sync_workspace(
            repo,
            SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)),
        )
        assert not marker.exists(), "Indexed repository code was executed!"
        assert report.discovered_entries >= 10
        if os.geteuid() != 0:
            assert report.failed_files >= 1

        with pin_snapshot(repo, cache_dir=cdir) as snap:
            # Verify secrets are NEVER searchable in FTS5 or stored in files table
            assert search_lexical(snap, "sk_live_secret_xyz_999") == []
            assert search_lexical(snap, "SECRET_RSA_KEY_MATERIAL") == []
            rows = {
                r["path"]: r["status"]
                for r in snap.conn.execute("SELECT path, status FROM inventory").fetchall()
            }
            assert rows[".env"] == str(InventoryStatus.EXCLUDED)
            assert rows["prod.pem"] == str(InventoryStatus.EXCLUDED)
            assert rows["id_rsa"] == str(InventoryStatus.EXCLUDED)
            assert rows["cyc_a"] == str(InventoryStatus.EXCLUDED)
            aud = audit_snapshot(snap, verify_sources=True)
            assert aud["valid"] is True
            assert aud["byte_recovery_pct"] == 100.0
    finally:
        os.chmod(unreadable, 0o644)
