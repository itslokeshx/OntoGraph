"""Index, audit, benchmark, and stratify-sample real pinned OSS repositories."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

from benchmarks.level_a import _dir_bytes, _percentiles, _run_cold_subprocess
from eval.review_edges import score_review_queue

from ontograph.api import audit_snapshot, pin_snapshot, sample_edges_for_review, search_lexical
from ontograph.config import IndexPolicy
from ontograph.graph.ontology import RelationFamily
from ontograph.index.pipeline import SyncOptions, sync_workspace


def _raw_repo_stats(repo_dir: Path) -> tuple[int, int]:
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=repo_dir)
    paths = [p.decode("utf-8", "replace") for p in tracked.split(b"\x00") if p]
    total_bytes = 0
    for rel in paths:
        fp = repo_dir / rel
        if fp.is_file() and not fp.is_symlink():
            total_bytes += fp.stat().st_size
    return len(paths), total_bytes


def main() -> int:
    manifest_path = Path("benchmarks/manifests/real_repos.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    base_dir = Path("/tmp/ontograph_real_repos")

    results: list[dict[str, Any]] = []
    review_items: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="og_real_caches_") as td:
        cache_root = Path(td)
        for idx, meta in enumerate(manifest["repositories"]):
            name = meta["name"]
            repo_dir = base_dir / name
            if not repo_dir.is_dir():
                raise SystemExit(f"Missing real repo checkout: {repo_dir}")

            actual_sha = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=repo_dir, text=True
            ).strip()
            tracked_count, tracked_bytes = _raw_repo_stats(repo_dir)

            cdir = cache_root / name
            cold = _run_cold_subprocess(repo_dir, cdir, force=False)
            rep = cold["report"]

            # Measure no-op + 100 warm lexical queries
            t0 = time.perf_counter()
            noop_rep = sync_workspace(
                repo_dir,
                SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)),
            )
            noop_ms = round((time.perf_counter() - t0) * 1000.0, 2)

            with pin_snapshot(repo_dir, cache_dir=cdir, validate_checksums=False) as snap:
                audit_res = audit_snapshot(snap, verify_sources=True, reparse=False)
                search_ms: list[float] = []
                for term in ("router", "schema", "validate", "parse", "error"):
                    for _ in range(20):
                        ts = time.perf_counter()
                        search_lexical(snap, term, limit=20)
                        search_ms.append((time.perf_counter() - ts) * 1000.0)

                # Edge family & tier breakdown for Graph Quality Table
                edge_rel_counts = Counter(
                    RelationFamily(int(r[0])).name
                    for r in snap.conn.execute(
                        "SELECT family FROM edges WHERE trusted = 1"
                    ).fetchall()
                )
                ref_tier_counts = Counter(
                    str(r[0])
                    for r in snap.conn.execute("SELECT resolution_status FROM refs").fetchall()
                )
                exclusions = Counter(
                    str(r[0])
                    for r in snap.conn.execute(
                        "SELECT reason FROM inventory WHERE status = 'EXCLUDED'"
                    ).fetchall()
                )

                # Sample stratified edges per repo (30/repo -> ~240 blank-verdict samples)
                sampled = sample_edges_for_review(snap, n=30, seed=100 + idx)
                for item in sampled:
                    item["repository_name"] = name
                    item["repository_url"] = meta["url"]
                    item["commit"] = actual_sha
                    review_items.append(item)

            sqlite_bytes = (cdir / "index.db").stat().st_size if (cdir / "index.db").exists() else 0
            cas_bytes = _dir_bytes(cdir / "cas")
            ogcsr_bytes = sum(_dir_bytes(p) for p in cdir.glob("graph_gen_*"))
            total_disk = _dir_bytes(cdir)

            rec = {
                "name": name,
                "url": meta["url"],
                "commit": actual_sha,
                "license": meta["license"],
                "primary_language": meta["primary_language"],
                "checkout_type": meta["checkout_type"],
                "tracked_files": tracked_count,
                "tracked_bytes": tracked_bytes,
                "cold_wall_ms": cold["wall_ms"],
                "cold_cpu_ms": cold["cpu_ms"],
                "peak_rss_mb": cold["peak_rss_mb"],
                "noop_ms": noop_ms,
                "noop_confirmed": noop_rep.noop,
                "search_latency": _percentiles(search_ms),
                "stage_timings_ms": rep["stage_timings_ms"],
                "inventory": {
                    "discovered_entries": rep["discovered_entries"],
                    "indexed_files": rep["indexed_files"],
                    "partial_files": rep["partial_files"],
                    "failed_files": rep["failed_files"],
                    "excluded_entries": rep["excluded_entries"],
                    "exclusion_reasons": dict(sorted(exclusions.items())),
                },
                "language_breakdown": rep["language_breakdown"],
                "graph": {
                    "packages": rep["packages_count"],
                    "symbols": rep["symbols_count"],
                    "routes": rep["routes_count"],
                    "data_entities": rep["data_entities_count"],
                    "unresolved_nodes": rep["unresolved_nodes_count"],
                    "trusted_edges": rep["distinct_canonical_edges"],
                    "directional_edges": rep["directional_graph_edges"],
                    "trusted_edges_by_family": dict(sorted(edge_rel_counts.items())),
                    "refs_by_tier": dict(sorted(ref_tier_counts.items())),
                },
                "disk_bytes": {
                    "sqlite_db": sqlite_bytes,
                    "cas": cas_bytes,
                    "ogcsr": ogcsr_bytes,
                    "total_cache": total_disk,
                },
                "audit_valid": audit_res["valid"],
                "byte_recovery_pct": audit_res["byte_recovery_pct"],
            }
            results.append(rec)
            print(
                f"[real] {name} ({actual_sha[:8]}): "
                f"indexed={rep['indexed_files']}/{rep['discovered_entries']} "
                f"symbols={rep['symbols_count']} edges={rep['distinct_canonical_edges']} "
                f"cold={cold['wall_ms']}ms rss={cold['peak_rss_mb']}MB audit={audit_res['valid']}",
                flush=True,
            )

    out_results = {
        "python": sys.version.split()[0],
        "repositories": results,
    }
    Path("reports/phase01/real_repo_results.json").write_text(
        json.dumps(out_results, indent=2), encoding="utf-8"
    )

    queue_path = Path("reports/phase01/independent_review_queue.jsonl")
    queue_path.write_text(
        "\n".join(json.dumps(it) for it in review_items) + ("\n" if review_items else ""),
        encoding="utf-8",
    )
    hc_summary = score_review_queue(review_items)
    Path("reports/phase01/handcheck_results.json").write_text(
        json.dumps(hc_summary, indent=2), encoding="utf-8"
    )
    print(
        f"[review] Wrote {len(review_items)} blank-verdict samples -> {queue_path} "
        f"(gate={hc_summary['gate_status']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
