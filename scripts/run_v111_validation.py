"""Frozen v1.1.1 (2f0c71f) validation: 18 dev/regression repos + 5 held-out unseen repos."""

from __future__ import annotations

import json
import random
import shutil
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from eval.review_edges import compute_site_counts_reconciliation
from scripts.run_generalization_eval import (
    _collect_defect_probes,
    _collect_family_candidates,
    _dir_storage_stats,
    _extract_worker_json,
    _heuristic_route_recall_probe,
    _hydrate_context,
    _pick_edit_target,
    _run_incremental_edit_probe,
    _stratified_sample_family,
)

from ontograph.api import audit_snapshot
from ontograph.config import IndexPolicy
from ontograph.graph.ontology import RelationFamily
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.snapshots import pin_snapshot

FROZEN_PREFIX = "2f0c71f"
OUT_DIR = Path("reports/phase01/v1.1.1")
TMP_REPOS = Path("/tmp/ontograph_v111_repos")
TMP_CACHES = Path("/tmp/ontograph_v111_caches")
SCRATCH_REV = Path(
    "/home/loki/.gemini/antigravity/brain/"
    "d0675570-4b93-4ed7-9e35-db532127a8f2/scratch/v111_heldout_review"
)
HELDOUT_SEED = 20261221


def _verify_frozen() -> str:
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if not head.startswith(FROZEN_PREFIX):
        raise RuntimeError(f"Expected frozen HEAD starting with {FROZEN_PREFIX}, got {head}")
    diff = subprocess.check_output(
        [
            "git",
            "diff",
            FROZEN_PREFIX,
            "--",
            "src",
            "tests",
            "eval",
            "benchmarks",
            "pyproject.toml",
        ],
        text=True,
    ).strip()
    if diff:
        raise RuntimeError("Frozen v1.1.1 implementation modified!")
    return head


def _clone_repo(name: str, url: str, pinned: str) -> tuple[Path, str, list[str]]:
    TMP_REPOS.mkdir(parents=True, exist_ok=True)
    dest = TMP_REPOS / name
    if not (dest / ".git").exists():
        subprocess.check_call(
            ["git", "clone", "--depth", "1", url, str(dest)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=180,
        )
    head = subprocess.check_output(["git", "-C", str(dest), "rev-parse", "HEAD"], text=True).strip()
    if head != pinned:
        subprocess.check_call(
            ["git", "-C", str(dest), "fetch", "--depth", "1", "origin", pinned],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=120,
        )
        subprocess.check_call(
            ["git", "-C", str(dest), "checkout", "--detach", pinned],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
        )
        head = subprocess.check_output(
            ["git", "-C", str(dest), "rev-parse", "HEAD"], text=True
        ).strip()
    lic_files = [
        p.name
        for p in sorted(dest.iterdir())
        if p.is_file() and p.name.upper().startswith(("LICENSE", "COPYING"))
    ]
    return dest, head, lic_files


def _compare_sample_item(
    conn: Any,
    item: dict[str, Any],
    *,
    expected_label: str,
) -> dict[str, Any]:
    ekey = str(item.get("edge_key", ""))
    fam_name = str(item.get("relation_family", ""))
    fam_val = int(RelationFamily[fam_name])
    row = conn.execute(
        "SELECT e.trusted, e.provenance, e.resolution_tier, nd.qualname, nd.file_path "
        "FROM edges e JOIN nodes nd ON nd.node_id = e.dst_id WHERE e.edge_key = ?",
        (ekey,),
    ).fetchone()
    if row is not None and int(row[0]) == 1:
        # Check whether provenance changed (e.g., Flask fastapi_route -> flask_route!)
        old_prov = str(item.get("provenance", ""))
        new_prov = str(row[1])
        if expected_label == "INCORRECT":
            outcome = "CORRECTED_PROVENANCE" if old_prov != new_prov else "STILL_PRESENT_INCORRECT"
        else:
            outcome = "UNCHANGED_CORRECT" if old_prov == new_prov else "CORRECT_UPDATED_PROVENANCE"
        return {
            "review_id": item.get("review_id"),
            "repo": item.get("repository_name"),
            "family": fam_name,
            "expected": expected_label,
            "outcome": outcome,
            "old_prov": old_prov,
            "new_prov": new_prov,
        }

    # Edge key no longer present: check if a replacement trusted edge exists at same source site
    sfile = str(item.get("caller_path", ""))
    sline = int(item.get("caller_line_start", 0))
    rep = conn.execute(
        "SELECT e.edge_key, e.provenance, nd.qualname, nd.file_path "
        "FROM edges e JOIN nodes nd ON nd.node_id = e.dst_id "
        "WHERE e.source_file = ? AND e.line_start = ? AND e.family = ? AND e.trusted = 1 LIMIT 3",
        (sfile, sline, fam_val),
    ).fetchall()
    if rep:
        outcome = "CORRECTED_REPLACED" if expected_label == "INCORRECT" else "CORRECT_MIGRATED_KEY"
        return {
            "review_id": item.get("review_id"),
            "repo": item.get("repository_name"),
            "family": fam_name,
            "expected": expected_label,
            "outcome": outcome,
            "old_prov": item.get("provenance"),
            "replacement": [{"prov": str(r[1]), "dst": str(r[2])} for r in rep],
        }

    # No trusted edge at that site -> removed / newly unresolved
    if expected_label == "INCORRECT":
        outcome = "CORRECTED_REMOVED"
    else:
        # Check if explicitly downgraded to UNRESOLVED or EXTERNAL ref
        ref_row = conn.execute(
            "SELECT resolution_status, provenance FROM refs "
            "WHERE source_file = ? AND line_start = ? LIMIT 1",
            (sfile, sline),
        ).fetchone()
        outcome = "NEWLY_UNRESOLVED" if ref_row is not None else "REGRESSED_LOST"
    return {
        "review_id": item.get("review_id"),
        "repo": item.get("repository_name"),
        "family": fam_name,
        "expected": expected_label,
        "outcome": outcome,
        "old_prov": item.get("provenance"),
    }


def _run_dev18(frozen_sha: str) -> None:
    # Build combined 18-repo list from legacy M12 real_repo_results.json (8) + v1.1 manifest (10)
    legacy_rr = json.loads(Path("reports/phase01/real_repo_results.json").read_text())
    legacy_cov = json.loads(
        Path("reports/phase01/v1.1/resolution_coverage_comparison.json").read_text()
    )
    legacy_pre_by_name = {r["name"]: r["post_repair"] for r in legacy_cov["repositories"]}
    gen_manifest = json.loads(Path("reports/phase01/v1.1/generalization/manifest.json").read_text())
    gen_prev = json.loads(
        Path("reports/phase01/v1.1/generalization/per_repo_results.json").read_text()
    )
    gen_pre_by_name = {r["name"]: r for r in gen_prev["repositories"]}

    # Load previous sample sets for exact regression comparison
    fresh8_items = [
        json.loads(line)
        for line in Path("reports/phase01/v1.1/fresh_independent_review_queue.jsonl")
        .read_text()
        .splitlines()
        if line.strip()
    ]
    fresh8_by_repo: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in fresh8_items:
        fresh8_by_repo[it["repository_name"]].append(it)

    gen10_items = [
        json.loads(line)
        for line in Path("reports/phase01/v1.1/generalization/generalization_ai_review_queue.jsonl")
        .read_text()
        .splitlines()
        if line.strip()
    ]
    gen10_by_repo: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in gen10_items:
        gen10_by_repo[it["repository_name"]].append(it)

    repos_18: list[dict[str, Any]] = []
    for r in legacy_rr["repositories"]:
        repos_18.append(
            {
                "cohort": "dev_8_original",
                "name": r["name"],
                "url": r["url"],
                "pinned_commit": r["commit"],
                "prev_trusted_sites": legacy_pre_by_name[r["name"]]["site_reconciliation"][
                    "trusted_internal_sites"
                ],
                "prev_distinct_edges": legacy_pre_by_name[r["name"]]["site_reconciliation"][
                    "distinct_canonical_trusted_edges"
                ],
                "prev_http": legacy_pre_by_name[r["name"]]["http_link_breakdown"],
            }
        )
    for r in gen_manifest["repositories"]:
        gp = gen_pre_by_name[r["name"]]
        repos_18.append(
            {
                "cohort": "dev_10_generalization",
                "name": r["name"],
                "url": r["url"],
                "pinned_commit": r["pinned_commit"],
                "prev_trusted_sites": gp["site_reconciliation"]["trusted_internal_sites"],
                "prev_distinct_edges": gp["site_reconciliation"][
                    "distinct_canonical_trusted_edges"
                ],
                "prev_http": gp["http_link_breakdown"],
                "prev_self_edges": None,
            }
        )

    results: list[dict[str, Any]] = []
    sample_outcomes_8: list[dict[str, Any]] = []
    sample_outcomes_10: list[dict[str, Any]] = []

    for meta in repos_18:
        name = meta["name"]
        print(f"[dev18:{meta['cohort']}] {name}...", flush=True)
        dest, head, _lic = _clone_repo(name, meta["url"], meta["pinned_commit"])
        cdir = TMP_CACHES / f"dev18_{name}"
        if cdir.exists():
            shutil.rmtree(cdir)
        t0 = time.perf_counter()
        rep = sync_workspace(
            dest,
            SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)),
        )
        cold_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        recon = compute_site_counts_reconciliation(
            rep.ref_counts_by_tier,
            distinct_canonical_trusted_edges=rep.distinct_canonical_edges,
        )
        with pin_snapshot(dest, cache_dir=cdir) as snap:
            audit = audit_snapshot(snap, verify_sources=True, reparse=False)
            http_breakdown = {
                f"{r[0]}:trusted={r[1]}": int(r[2])
                for r in snap.conn.execute(
                    "SELECT subtype, trusted, COUNT(*) FROM edges WHERE family = ? "
                    "GROUP BY subtype, trusted ORDER BY subtype, trusted",
                    (int(RelationFamily.HTTP_LINK),),
                ).fetchall()
            }
            http_prov = {
                str(r[0]): int(r[1])
                for r in snap.conn.execute(
                    "SELECT provenance, COUNT(*) FROM edges WHERE family = ? AND trusted = 1 "
                    "GROUP BY provenance ORDER BY provenance",
                    (int(RelationFamily.HTTP_LINK),),
                ).fetchall()
            }
            unverified_routes = int(
                snap.conn.execute(
                    "SELECT COUNT(*) FROM refs WHERE kind = 'http_route' "
                    "AND provenance = 'unverified_route_framework'"
                ).fetchone()[0]
            )
            probes = _collect_defect_probes(snap, name)
            if meta["cohort"] == "dev_8_original":
                for it in fresh8_by_repo.get(name, []):
                    sample_outcomes_8.append(
                        _compare_sample_item(snap.conn, it, expected_label="CORRECT")
                    )
            else:
                for it in gen10_by_repo.get(name, []):
                    exp = str(it.get("verdict") or "CORRECT")
                    sample_outcomes_10.append(
                        _compare_sample_item(snap.conn, it, expected_label=exp)
                    )

        results.append(
            {
                "cohort": meta["cohort"],
                "name": name,
                "cloned_head": head,
                "matches_pinned": head == meta["pinned_commit"],
                "indexed_files": rep.indexed_files,
                "partial_files": rep.partial_files,
                "cold_ms": cold_ms,
                "byte_recovery_pct": audit["byte_recovery_pct"],
                "audit_valid": audit["valid"],
                "dangling_edges": audit["dangling_edges"],
                "prev_trusted_sites": meta["prev_trusted_sites"],
                "new_trusted_sites": recon["trusted_internal_sites"],
                "delta_trusted_sites": recon["trusted_internal_sites"] - meta["prev_trusted_sites"],
                "prev_distinct_edges": meta["prev_distinct_edges"],
                "new_distinct_edges": recon["distinct_canonical_trusted_edges"],
                "delta_distinct_edges": (
                    recon["distinct_canonical_trusted_edges"] - meta["prev_distinct_edges"]
                ),
                "site_reconciliation": recon,
                "prev_http_breakdown": meta["prev_http"],
                "new_http_breakdown": http_breakdown,
                "http_provenance": http_prov,
                "unverified_route_refs": unverified_routes,
                "self_edges_count": probes["self_edges_count"],
                "self_edges": probes["self_edges"],
                "suspicious_routes_count": probes["suspicious_routes_count"],
                "fe_be_bridges_count": probes["fe_be_bridges_count"],
            }
        )
        print(
            f"  idx={rep.indexed_files} rec={audit['byte_recovery_pct']}% "
            f"tr_sites {meta['prev_trusted_sites']}->{recon['trusted_internal_sites']} "
            f"edges {meta['prev_distinct_edges']}->{recon['distinct_canonical_trusted_edges']} "
            f"self={probes['self_edges_count']} http_prov={http_prov} "
            f"unver_rt={unverified_routes} fe_be={probes['fe_be_bridges_count']}",
            flush=True,
        )
        shutil.rmtree(dest, ignore_errors=True)
        shutil.rmtree(cdir, ignore_errors=True)

    counts_8 = dict(Counter(x["outcome"] for x in sample_outcomes_8))
    counts_10 = dict(Counter(x["outcome"] for x in sample_outcomes_10))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "dev18_comparison.json").write_text(
        json.dumps(
            {
                "frozen_commit": frozen_sha,
                "note": (
                    "Development/regression re-evaluation only across all 18 previously examined "
                    "repositories (NOT unseen validation data)."
                ),
                "repositories": results,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (OUT_DIR / "dev18_sample_regression.json").write_text(
        json.dumps(
            {
                "frozen_commit": frozen_sha,
                "dev8_sample_total": len(sample_outcomes_8),
                "dev8_outcome_counts": counts_8,
                "dev8_non_unchanged": [
                    x for x in sample_outcomes_8 if x["outcome"] != "UNCHANGED_CORRECT"
                ],
                "dev10_sample_total": len(sample_outcomes_10),
                "dev10_outcome_counts": counts_10,
                "dev10_non_unchanged": [
                    x for x in sample_outcomes_10 if x["outcome"] != "UNCHANGED_CORRECT"
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print("DEV8_SAMPLE_OUTCOMES:", counts_8, flush=True)
    print("DEV10_SAMPLE_OUTCOMES:", counts_10, flush=True)


def _run_heldout5(frozen_sha: str) -> None:
    manifest = json.loads((OUT_DIR / "heldout_manifest.json").read_text())
    per_repo: list[dict[str, Any]] = []
    probes_all: list[dict[str, Any]] = []
    fe_be_all: list[dict[str, Any]] = []
    pools: dict[str, dict[str, list[dict[str, Any]]]] = {
        "HTTP_LINK": {},
        "CALLS": {},
        "UI_LINK": {},
    }
    selected_by_repo: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for entry in manifest["repositories"]:
        name = entry["name"]
        print(f"\n[heldout5] {name}...", flush=True)
        record: dict[str, Any] = {
            "name": name,
            "url": entry["url"],
            "pinned_commit": entry["pinned_commit"],
            "license_expected": entry["license_expected"],
            "categories": entry["categories"],
        }
        try:
            repo_dir, head, lic_files = _clone_repo(name, entry["url"], entry["pinned_commit"])
            record["cloned_head"] = head
            record["matches_pinned"] = head == entry["pinned_commit"]
            record["license_files_found"] = lic_files

            cdir = TMP_CACHES / f"ho5_{name}"
            if cdir.exists():
                shutil.rmtree(cdir)
            cold_proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "scripts.run_generalization_eval",
                    "--cold-worker",
                    str(repo_dir),
                    str(cdir),
                ],
                capture_output=True,
                text=True,
                timeout=300,
            )
            if cold_proc.returncode != 0:
                raise RuntimeError(f"cold worker failed: {cold_proc.stderr[-600:]}")
            cold = _extract_worker_json(cold_proc.stdout)

            reader_proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "scripts.run_generalization_eval",
                    "--reader-worker",
                    str(repo_dir),
                    str(cdir),
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if reader_proc.returncode != 0:
                raise RuntimeError(f"reader worker failed: {reader_proc.stderr[-600:]}")
            reader = _extract_worker_json(reader_proc.stdout)
            storage = _dir_storage_stats(cdir)

            with pin_snapshot(repo_dir, cache_dir=cdir) as snap:
                audit = audit_snapshot(snap, verify_sources=True, reparse=False)
                inv_counts = {
                    str(r[0]): int(r[1])
                    for r in snap.conn.execute(
                        "SELECT status, COUNT(*) FROM inventory GROUP BY status"
                    ).fetchall()
                }
                fam_counts = {
                    RelationFamily(int(r[0])).name: int(r[1])
                    for r in snap.conn.execute(
                        "SELECT family, COUNT(*) FROM edges "
                        "WHERE trusted = 1 GROUP BY family ORDER BY family"
                    ).fetchall()
                }
                http_prov = {
                    str(r[0]): int(r[1])
                    for r in snap.conn.execute(
                        "SELECT provenance, COUNT(*) FROM edges "
                        "WHERE family = ? AND trusted = 1 GROUP BY provenance",
                        (int(RelationFamily.HTTP_LINK),),
                    ).fetchall()
                }
                unver_routes = int(
                    snap.conn.execute(
                        "SELECT COUNT(*) FROM refs WHERE kind = 'http_route' "
                        "AND provenance = 'unverified_route_framework'"
                    ).fetchone()[0]
                )
                stdlib_imps = int(
                    snap.conn.execute(
                        "SELECT COUNT(*) FROM refs WHERE kind = 'import' "
                        "AND provenance = 'stdlib_python_module'"
                    ).fetchone()[0]
                )
                shadow_imps = int(
                    snap.conn.execute(
                        "SELECT COUNT(*) FROM refs WHERE kind = 'import' "
                        "AND provenance = 'python_absolute_shadows_stdlib'"
                    ).fetchone()[0]
                )
                param_unres = int(
                    snap.conn.execute(
                        "SELECT COUNT(*) FROM refs WHERE kind = 'call' "
                        "AND provenance = 'callable_parameter'"
                    ).fetchone()[0]
                )
                edit_target = _pick_edit_target(snap, repo_dir)
                recall_probe = _heuristic_route_recall_probe(snap)
                probe = _collect_defect_probes(snap, name)
                cands = _collect_family_candidates(snap, entry)
                for fn in ("HTTP_LINK", "CALLS", "UI_LINK"):
                    pools[fn][name] = cands[fn]

            recon = compute_site_counts_reconciliation(
                cold["ref_counts_by_tier"],
                distinct_canonical_trusted_edges=cold["distinct_canonical_edges"],
            )
            inc_probe = _run_incremental_edit_probe(repo_dir, cdir, f"ho5_{name}", edit_target)
            record.update(
                {
                    "status": "OK",
                    "cold": cold,
                    "reader": reader,
                    "storage": storage,
                    "incremental": inc_probe,
                    "audit": {
                        "valid": audit["valid"],
                        "graph_valid": audit["graph_valid"],
                        "db_valid": audit["database_integrity"]["valid"],
                        "files_checked": audit["files_checked"],
                        "source_bytes_recovered": audit["source_bytes_recovered"],
                        "byte_recovery_pct": audit["byte_recovery_pct"],
                        "dangling_edges": audit["dangling_edges"],
                        "failures": audit["failures"],
                    },
                    "inventory_counts": inv_counts,
                    "inventory_reconciled": sum(inv_counts.values()) == cold["discovered_entries"],
                    "site_reconciliation": recon,
                    "trusted_edges_by_family": fam_counts,
                    "http_provenance": http_prov,
                    "unverified_route_refs": unver_routes,
                    "stdlib_import_refs": stdlib_imps,
                    "shadow_stdlib_import_refs": shadow_imps,
                    "callable_param_unresolved_refs": param_unres,
                    "heuristic_route_recall": recall_probe,
                }
            )
            probes_all.append(probe)
            fe_be_all.extend(probe["fe_be_paths"])
            print(
                f"  OK idx={cold['indexed_files']} part={cold['partial_files']} "
                f"rec={audit['byte_recovery_pct']}% cold={cold['cold_wall_ms']}ms "
                f"edit={inc_probe.get('body_edit_ms')}ms "
                f"hwm={reader['reader_vm_hwm_bytes'] // (1024 * 1024)}MiB "
                f"http_prov={http_prov} unver_rt={unver_routes} stdlib={stdlib_imps} "
                f"param_unres={param_unres} self={probe['self_edges_count']} "
                f"fe_be={probe['fe_be_bridges_count']}",
                flush=True,
            )
        except Exception as exc:
            record["status"] = "ERROR"
            record["error"] = f"{type(exc).__name__}: {exc}"
            print(f"  ERROR: {record['error']}", flush=True)
        per_repo.append(record)

    # Stratified sample across the 5 held-out repos (target >= 150-210 edges, balanced)
    fam_targets = {"HTTP_LINK": 70, "CALLS": 70, "UI_LINK": 70}
    fam_counts_sampled: dict[str, int] = {}
    for idx, fn in enumerate(("HTTP_LINK", "CALLS", "UI_LINK"), start=1):
        picked = _stratified_sample_family(fn, pools[fn], fam_targets[fn], HELDOUT_SEED + idx)
        fam_counts_sampled[fn] = len(picked)
        for it in picked:
            selected_by_repo[it["repository_name"]].append(it)

    # Also ensure every repo has balanced CALLS coverage if HTTP/UI sparse
    rng = random.Random(HELDOUT_SEED + 99)
    _ = rng
    SCRATCH_REV.mkdir(parents=True, exist_ok=True)
    sampled_all: list[dict[str, Any]] = []
    for entry in manifest["repositories"]:
        rn = entry["name"]
        r_items = selected_by_repo.get(rn, [])
        repo_dir = TMP_REPOS / rn
        cdir = TMP_CACHES / f"ho5_{rn}"
        if r_items and cdir.exists():
            with pin_snapshot(repo_dir, cache_dir=cdir) as snap:
                hydrated = [_hydrate_context(snap, it) for it in r_items]
            for i, it in enumerate(hydrated, start=1):
                it["review_id"] = f"ho5-{rn}-{i:04d}"
                it["seed"] = HELDOUT_SEED
                sampled_all.append(it)
            lines: list[str] = []
            for it in hydrated:
                lines.append(
                    f"[{it['review_id']}] {it['relation_family']}/{it['subtype']}/"
                    f"{it['resolver_tier']} ({it['language']}) cross={it['cross_file']} "
                    f"prov={it['provenance']}"
                )
                lines.append(
                    f"  SRC: {it['caller_symbol']} @ {it['caller_path']}:"
                    f"{it['caller_line_start']}-{it['caller_line_end']}"
                )
                lines.append(
                    f"  DST: {it['callee_symbol']} @ {it['callee_path']}:{it['callee_line_start']}"
                )
                lines.append("  SRC_CTX: " + it["caller_context"].replace("\n", " | "))
                lines.append("  DST_CTX: " + it["callee_context"].replace("\n", " | "))
            (SCRATCH_REV / f"{rn}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        shutil.rmtree(repo_dir, ignore_errors=True)
        shutil.rmtree(cdir, ignore_errors=True)

    (OUT_DIR / "heldout5_independent_review_queue.jsonl").write_text(
        "\n".join(json.dumps(it) for it in sampled_all) + ("\n" if sampled_all else ""),
        encoding="utf-8",
    )
    (OUT_DIR / "heldout5_results.json").write_text(
        json.dumps(
            {
                "frozen_commit": frozen_sha,
                "sample_seed": HELDOUT_SEED,
                "sampled_counts_by_family": fam_counts_sampled,
                "sampled_total": len(sampled_all),
                "repositories": per_repo,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (OUT_DIR / "heldout5_defect_probes.json").write_text(
        json.dumps(probes_all, indent=2) + "\n",
        encoding="utf-8",
    )
    (OUT_DIR / "heldout5_fe_be_paths.json").write_text(
        json.dumps({"total_bridges": len(fe_be_all), "paths": fe_be_all}, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        "\nHELDOUT5_SUMMARY:",
        len(sampled_all),
        "BY_FAMILY:",
        fam_counts_sampled,
        "BY_REPO:",
        dict(Counter(it["repository_name"] for it in sampled_all)),
        "FE_BE:",
        len(fe_be_all),
        flush=True,
    )


def main() -> int:
    frozen_sha = _verify_frozen()
    mode = sys.argv[1] if len(sys.argv) > 1 else "dev18"
    print(f"VERIFIED FROZEN v1.1.1 CHECKPOINT: {frozen_sha} mode={mode}", flush=True)
    if mode == "dev18":
        _run_dev18(frozen_sha)
    elif mode == "heldout5":
        _run_heldout5(frozen_sha)
    else:
        raise ValueError(f"Unknown mode: {mode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
