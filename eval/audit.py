"""Repository audit CLI (`python -m eval.audit`)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from ontograph.api import audit_snapshot, get_index_status, pin_snapshot


def audit_repository(
    repo: str | Path,
    *,
    cache_dir: Path | None = None,
    reparse: bool = False,
) -> dict[str, Any]:
    """Run full Phase 1 integrity and byte-recovery audit on an indexed repository."""
    status = get_index_status(repo, cache_dir=cache_dir)
    with pin_snapshot(repo, cache_dir=cache_dir) as snap:
        rep = audit_snapshot(snap, verify_sources=True, reparse=reparse)
    rep["index_status"] = status
    return rep


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit indexed OntoGraph snapshots")
    parser.add_argument("repo", nargs="?", default=".")
    parser.add_argument("--manifest", default=None, help="Optional JSON manifest of repos to audit")
    parser.add_argument("--reparse", action="store_true")
    parser.add_argument("--cache-dir", default=None)
    args = parser.parse_args(argv)

    if args.manifest:
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        entries = manifest.get("repositories", [])
        results = [
            audit_repository(entry["path"], reparse=args.reparse) for entry in entries
        ]
        print(json.dumps({"results": results}, indent=2))
        return 0 if all(r["valid"] for r in results) else 1

    cdir = Path(args.cache_dir) if args.cache_dir else None
    rep = audit_repository(args.repo, cache_dir=cdir, reparse=args.reparse)
    print(json.dumps(rep, indent=2))
    return 0 if rep["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
