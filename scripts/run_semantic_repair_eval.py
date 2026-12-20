"""Evaluate v1.1 semantic repairs across 8 real repos, 240-item regression set & fresh queue."""

from __future__ import annotations

import json
import random
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

from benchmarks.generate_repository import generate_realistic_repository
from eval.review_edges import compute_site_counts_reconciliation

from ontograph.config import IndexPolicy
from ontograph.graph.ontology import NodeKind, RelationFamily
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.snapshots import pin_snapshot
from ontograph.storage.source_store import slice_by_lines


def _isolated_reader_probe(repo: Path, cdir: Path, query: str) -> dict[str, Any]:
    code = (
        "import json, pathlib, sys, time\n"
        "from ontograph.snapshots import pin_snapshot\n"
        "from ontograph.api import search_lexical\n"
        "from ontograph.storage.quotas import read_proc_memory_bytes\n"
        "repo, cdir, q = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]\n"
        "t0 = time.perf_counter()\n"
        "s = pin_snapshot(repo, cache_dir=cdir, validate_checksums=False)\n"
        "pin_ms = (time.perf_counter() - t0) * 1000.0\n"
        "t1 = time.perf_counter()\n"
        "hits = search_lexical(s, q, limit=20)\n"
        "q_ms = (time.perf_counter() - t1) * 1000.0\n"
        "mem = read_proc_memory_bytes()\n"
        "s.close()\n"
        "print(json.dumps({'pin_ms': round(pin_ms, 3), 'q_ms': round(q_ms, 3), "
        "'hits': len(hits), 'mem': mem}))\n"
    )
    out = subprocess.check_output(
        [sys.executable, "-c", code, str(repo), str(cdir), query], text=True
    )
    res: dict[str, Any] = json.loads(out)
    return res


def _snippet(repo: Path, rel_path: str | None, line_start: int, line_end: int) -> str:
    if not rel_path:
        return ""
    fp = repo / rel_path
    if not fp.is_file():
        return ""
    try:
        raw = fp.read_bytes()
        s = max(1, line_start - 2)
        e = max(s, line_end + 2)
        return slice_by_lines(raw, s, e).decode("utf-8", "replace")
    except Exception:
        return ""


def _sample_fresh_edges_for_repo(
    repo: Path,
    repo_name: str,
    repo_url: str,
    commit: str,
    cdir: Path,
    *,
    n_target: int = 30,
    seed: int = 20261219,
) -> list[dict[str, Any]]:
    """Sample diverse non-CONTAINS trusted edges favoring HTTP, UI, TYPED, INHERITED, cross_file."""
    rng = random.Random(f"{seed}:{repo_name}")
    with pin_snapshot(repo, cache_dir=cdir) as snap:
        rows = snap.conn.execute(
            "SELECT e.edge_key, e.family, e.subtype, e.confidence, e.provenance, "
            "e.resolution_tier, e.source_file, e.byte_start, e.byte_end, "
            "e.line_start, e.line_end, "
            "ns.symbol_key AS src_key, ns.qualname AS src_q, ns.file_path AS src_f, "
            "ns.line_start AS src_l, ns.subtype AS src_sub, "
            "nd.symbol_key AS dst_key, nd.qualname AS dst_q, nd.file_path AS dst_f, "
            "nd.line_start AS dst_l, nd.subtype AS dst_sub "
            "FROM edges e "
            "JOIN nodes ns ON ns.node_id = e.src_id "
            "JOIN nodes nd ON nd.node_id = e.dst_id "
            "WHERE e.trusted = 1 AND e.family IN (?, ?, ?)",
            (int(RelationFamily.CALLS), int(RelationFamily.UI_LINK), int(RelationFamily.HTTP_LINK)),
        ).fetchall()

        by_bucket: dict[str, list[Any]] = {}
        for r in rows:
            fam_name = RelationFamily(int(r["family"])).name
            tier = str(r["resolution_tier"])
            sub = str(r["subtype"])
            if fam_name == "HTTP_LINK":
                bkey = f"HTTP:{sub}"
            elif fam_name == "UI_LINK":
                bkey = f"UI:{sub.split(':', 1)[0]}"
            elif tier in ("TYPED_MEMBER", "INHERITED"):
                bkey = f"CALL:{tier}"
            elif r["src_f"] != r["dst_f"]:
                bkey = "CALL:cross_file"
            else:
                bkey = "CALL:same_file"
            by_bucket.setdefault(bkey, []).append(r)

        for lst in by_bucket.values():
            rng.shuffle(lst)

        # Ensure priority representation across HTTP, UI, TYPED_MEMBER, INHERITED, cross_file
        priority_quotas = [
            ("HTTP:request", 6),
            ("HTTP:middleware", 3),
            ("HTTP:handle", 8),
            ("CALL:TYPED_MEMBER", 3),
            ("CALL:INHERITED", 3),
            ("UI:component_render", 5),
            ("UI:bind", 3),
            ("UI:hook_call", 2),
            ("CALL:cross_file", 6),
            ("CALL:same_file", 4),
        ]
        chosen: list[Any] = []
        seen_keys: set[str] = set()
        for bkey, q in priority_quotas:
            for r in by_bucket.get(bkey, ())[:q]:
                ek = str(r["edge_key"])
                if ek not in seen_keys and len(chosen) < n_target:
                    seen_keys.add(ek)
                    chosen.append(r)

        # Top up deterministically from remaining pools if < n_target
        remaining: list[Any] = []
        for bkey in sorted(by_bucket):
            for r in by_bucket[bkey]:
                if str(r["edge_key"]) not in seen_keys:
                    remaining.append(r)
        rng.shuffle(remaining)
        for r in remaining:
            if len(chosen) >= n_target:
                break
            chosen.append(r)

        items: list[dict[str, Any]] = []
        for idx, r in enumerate(chosen, start=1):
            fam_name = RelationFamily(int(r["family"])).name
            src_f = str(r["src_f"]) if r["src_f"] else str(r["source_file"])
            dst_f = str(r["dst_f"]) if r["dst_f"] else ""
            cl_s = int(r["line_start"]) if int(r["line_start"]) > 0 else int(r["src_l"])
            cl_e = int(r["line_end"]) if int(r["line_end"]) > 0 else cl_s
            dl_s = int(r["dst_l"])
            lang_row = snap.conn.execute(
                "SELECT language FROM files WHERE path = ?", (src_f,)
            ).fetchone()
            lang = str(lang_row[0]) if lang_row else "unknown"
            items.append(
                {
                    "review_id": f"fresh-{repo_name}-{idx:04d}",
                    "seed": seed,
                    "snapshot_id": snap.snapshot_id,
                    "generation": snap.generation,
                    "repository_name": repo_name,
                    "repository_url": repo_url,
                    "commit": commit,
                    "language": lang,
                    "relation_family": fam_name,
                    "subtype": str(r["subtype"]),
                    "resolver_tier": str(r["resolution_tier"]),
                    "confidence": float(r["confidence"]),
                    "provenance": str(r["provenance"]),
                    "cross_file": src_f != dst_f,
                    "caller_path": str(r["source_file"]),
                    "caller_symbol": str(r["src_q"]),
                    "caller_line_start": cl_s,
                    "caller_line_end": cl_e,
                    "caller_byte_span": [int(r["byte_start"]), int(r["byte_end"])],
                    "caller_context": _snippet(repo, str(r["source_file"]), cl_s, cl_e),
                    "callee_path": dst_f,
                    "callee_symbol": str(r["dst_q"]),
                    "callee_line_start": dl_s,
                    "callee_context": _snippet(repo, dst_f, dl_s, dl_s + 2),
                    "edge_key": str(r["edge_key"]),
                    "verdict": None,
                    "reviewer": None,
                    "notes": "",
                }
            )
        return items


def main() -> None:
    v11 = Path("reports/phase01/v1.1")
    manifest = json.loads(Path("benchmarks/manifests/real_repos.json").read_text())
    m20_rr = {
        r["name"]: r
        for r in json.loads((v11 / "m20_real_repos.json").read_text())["repositories"]
    }
    m20_bench = {
        (r["cohort"], r["scale"]): r
        for r in json.loads((v11 / "m20_benchmarks.json").read_text())["runs"]
    }
    orig_items = [
        json.loads(line)
        for line in (v11 / "ai_prereview_queue.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    orig_by_repo: dict[str, list[dict[str, Any]]] = {}
    for it in orig_items:
        orig_by_repo.setdefault(str(it["repository_name"]), []).append(it)

    repo_base = Path("/tmp/ontograph_repair_repos")
    cache_base = Path("/tmp/ontograph_repair_caches")
    if cache_base.exists():
        shutil.rmtree(cache_base)
    cache_base.mkdir(parents=True)

    real_comparisons: list[dict[str, Any]] = []
    orig_item_results: list[dict[str, Any]] = []
    fresh_queue_all: list[dict[str, Any]] = []
    cypress_http_audit: dict[str, Any] = {}
    perf_real: list[dict[str, Any]] = []

    pol = IndexPolicy(cochange_enabled=False)

    for spec in manifest["repositories"]:
        name = spec["name"]
        repo = repo_base / name
        cdir = cache_base / name
        head_sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=repo, text=True
        ).strip()
        t0 = time.perf_counter()
        rep = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
        cold_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        t1 = time.perf_counter()
        rn = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
        noop_ms = round((time.perf_counter() - t1) * 1000.0, 2)
        rdr = _isolated_reader_probe(repo, cdir, "error")

        with pin_snapshot(repo, cache_dir=cdir) as snap:
            refs_tier = dict(
                Counter(
                    str(r[0])
                    for r in snap.conn.execute("SELECT resolution_status FROM refs").fetchall()
                )
            )
            te = int(
                snap.conn.execute("SELECT COUNT(*) FROM edges WHERE trusted = 1").fetchone()[0]
            )
            reconciled = compute_site_counts_reconciliation(
                refs_tier, distinct_canonical_trusted_edges=te
            )
            http_by_sub = dict(
                Counter(
                    f"{r[0]}:trusted={r[1]}"
                    for r in snap.conn.execute(
                        "SELECT subtype, trusted FROM edges WHERE family = ?",
                        (int(RelationFamily.HTTP_LINK),),
                    ).fetchall()
                )
            )
            fam_counts = dict(
                Counter(
                    RelationFamily(int(r[0])).name
                    for r in snap.conn.execute(
                        "SELECT family FROM edges WHERE trusted = 1"
                    ).fetchall()
                )
            )
            http_req_status = dict(
                Counter(
                    str(r[0])
                    for r in snap.conn.execute(
                        "SELECT resolution_status FROM refs WHERE kind = 'http_request'"
                    ).fetchall()
                )
            )
            http_handler_status = dict(
                Counter(
                    str(r[0])
                    for r in snap.conn.execute(
                        "SELECT resolution_status FROM refs WHERE kind = 'http_handler'"
                    ).fetchall()
                )
            )
            # Load exact edge tuples for comparing all 240 original regression items
            live_edge_keys: set[str] = set()
            live_by_src_dst_file_line: dict[tuple[str, str, int, str], list[dict[str, Any]]] = {}
            live_by_fam_dst_file_line: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
            for er in snap.conn.execute(
                "SELECT e.edge_key, e.family, e.subtype, e.trusted, e.source_file, "
                "e.line_start, e.provenance, "
                "ns.qualname AS src_q, ns.file_path AS src_f, "
                "nd.qualname AS dst_q, nd.file_path AS dst_f, nd.line_start AS dst_l "
                "FROM edges e "
                "JOIN nodes ns ON ns.node_id = e.src_id "
                "JOIN nodes nd ON nd.node_id = e.dst_id "
                "WHERE e.family IN (?, ?, ?)",
                (
                    int(RelationFamily.CALLS),
                    int(RelationFamily.UI_LINK),
                    int(RelationFamily.HTTP_LINK),
                ),
            ).fetchall():
                ek = str(er["edge_key"])
                if int(er["trusted"]) == 1:
                    live_edge_keys.add(ek)
                fam_n = RelationFamily(int(er["family"])).name
                rec_info = {
                    "edge_key": ek,
                    "trusted": bool(er["trusted"]),
                    "src_q": str(er["src_q"]),
                    "dst_q": str(er["dst_q"]),
                    "dst_f": str(er["dst_f"]),
                    "dst_l": int(er["dst_l"]),
                    "source_file": str(er["source_file"]),
                    "line_start": int(er["line_start"]),
                    "subtype": str(er["subtype"]),
                    "provenance": str(er["provenance"]),
                }
                live_by_src_dst_file_line.setdefault(
                    (fam_n, str(er["source_file"]), int(er["line_start"]), str(er["dst_q"])), []
                ).append(rec_info)
                live_by_fam_dst_file_line.setdefault(
                    (fam_n, str(er["source_file"]), int(er["line_start"])), []
                ).append(rec_info)

            if name == "cypress-realworld-app":
                c_routes = snap.conn.execute(
                    "SELECT COUNT(*) FROM nodes WHERE kind = ?", (int(NodeKind.ROUTE),)
                ).fetchone()[0]
                c_req_edges = [
                    dict(r)
                    for r in snap.conn.execute(
                        "SELECT ns.file_path AS client_file, ns.qualname AS client_sym, "
                        "nr.qualname AS route, nr.symbol_key AS route_key, "
                        "e.subtype, e.trusted, e.provenance, e.line_start "
                        "FROM edges e "
                        "JOIN nodes ns ON ns.node_id = e.src_id "
                        "JOIN nodes nr ON nr.node_id = e.dst_id "
                        "WHERE e.family = ? AND e.subtype IN ('request', 'request_ambiguous') "
                        "ORDER BY ns.file_path, e.line_start",
                        (int(RelationFamily.HTTP_LINK),),
                    ).fetchall()
                ]
                c_req_refs = [
                    dict(r)
                    for r in snap.conn.execute(
                        "SELECT source_file, line_start, raw_name, resolution_status, provenance "
                        "FROM refs WHERE kind = 'http_request' "
                        "ORDER BY source_file, line_start"
                    ).fetchall()
                ]
                c_src_routes = snap.conn.execute(
                    "SELECT COUNT(*) FROM nodes WHERE kind = ? AND file_path LIKE 'src/%'",
                    (int(NodeKind.ROUTE),),
                ).fetchone()[0]
                cypress_http_audit = {
                    "commit": head_sha,
                    "route_nodes_total": int(c_routes),
                    "frontend_src_bogus_routes": int(c_src_routes),
                    "http_link_breakdown": http_by_sub,
                    "http_request_refs_by_status": http_req_status,
                    "client_to_route_edges": c_req_edges,
                    "client_request_refs": c_req_refs,
                }

        # Re-evaluate each of the 30 original regression items for this repo
        for it in orig_by_repo.get(name, ()):
            was_verdict = str(it["verdict"])
            ek = str(it["edge_key"])
            fam = str(it["relation_family"])
            sf = str(it["caller_path"])
            ls = int(it["caller_line_start"])
            dq = str(it["callee_symbol"])
            exact_alive = ek in live_edge_keys
            if was_verdict == "CORRECT":
                if exact_alive:
                    outcome = "UNCHANGED_CORRECT"
                    detail = ek
                else:
                    # Check if same handler & line survived under new app-scoped ROUTE key
                    alt = [
                        c
                        for c in live_by_src_dst_file_line.get((fam, sf, ls, dq), ())
                        if c["trusted"]
                    ]
                    if alt:
                        outcome = "CORRECT_MIGRATED_KEY"
                        detail = alt[0]["edge_key"]
                    else:
                        outcome = "REGRESSED_LOST"
                        detail = "missing_after_repair"
            else:
                if exact_alive:
                    outcome = "STILL_PRESENT_INCORRECT"
                    detail = ek
                else:
                    alt_line = [
                        c
                        for c in live_by_fam_dst_file_line.get((fam, sf, ls), ())
                        if c["trusted"]
                    ]
                    if alt_line:
                        outcome = "CORRECTED_REPLACED"
                        detail = alt_line[0]["edge_key"]
                    else:
                        outcome = "CORRECTED_REMOVED"
                        detail = "removed_or_downgraded"
            orig_item_results.append(
                {
                    "review_id": it["review_id"],
                    "repository_name": name,
                    "relation_family": fam,
                    "pre_repair_verdict": was_verdict,
                    "pre_repair_edge_key": ek,
                    "post_repair_outcome": outcome,
                    "post_repair_detail": detail,
                }
            )

        before_rr = m20_rr[name]
        real_comparisons.append(
            {
                "name": name,
                "commit": head_sha,
                "indexed_files": rep.indexed_files,
                "partial_files": rep.partial_files,
                "pre_repair": {
                    "site_reconciliation": before_rr["site_reconciliation"],
                    "cold_ms": before_rr["cold_ms"],
                    "noop_ms": before_rr["noop_ms"],
                    "reader_vm_hwm_bytes": before_rr["reader"]["mem"]["vm_hwm_bytes"],
                },
                "post_repair": {
                    "site_reconciliation": reconciled,
                    "trusted_edges_by_family": fam_counts,
                    "http_link_breakdown": http_by_sub,
                    "http_request_status": http_req_status,
                    "http_handler_status": http_handler_status,
                    "cold_ms": cold_ms,
                    "noop_ms": noop_ms,
                    "noop_ok": rn.noop,
                    "reader_vm_hwm_bytes": rdr["mem"]["vm_hwm_bytes"],
                },
            }
        )
        perf_real.append(
            {
                "name": name,
                "pre_cold_ms": before_rr["cold_ms"],
                "post_cold_ms": cold_ms,
                "pre_noop_ms": before_rr["noop_ms"],
                "post_noop_ms": noop_ms,
                "pre_reader_hwm_bytes": before_rr["reader"]["mem"]["vm_hwm_bytes"],
                "post_reader_hwm_bytes": rdr["mem"]["vm_hwm_bytes"],
            }
        )

        fresh_items = _sample_fresh_edges_for_repo(
            repo, name, spec["url"], head_sha, cdir, n_target=30, seed=20261219
        )
        fresh_queue_all.extend(fresh_items)
        print(
            f"[{name}] idx={rep.indexed_files} partial={rep.partial_files} "
            f"cold={cold_ms}ms http={http_by_sub} req={http_req_status} fresh={len(fresh_items)}",
            flush=True,
        )

    # Cohort A 500 and 5000 performance regression comparison
    perf_synth: list[dict[str, Any]] = []
    for scale in (500, 5000):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            repo_s = p / "repo"
            cdir_s = p / "cache"
            generate_realistic_repository(repo_s, scale, seed=2026)
            t0 = time.perf_counter()
            sync_workspace(repo_s, SyncOptions(cache_dir=cdir_s, policy=pol))
            cold_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            t1 = time.perf_counter()
            rn = sync_workspace(repo_s, SyncOptions(cache_dir=cdir_s, policy=pol))
            noop_ms = round((time.perf_counter() - t1) * 1000.0, 2)
            assert rn.noop
            bf = repo_s / "packages/py_svc/svc/m0/svc_1.py"
            bf.write_text(bf.read_text(encoding="utf-8") + "\n# perf_check\n", encoding="utf-8")
            t2 = time.perf_counter()
            rb = sync_workspace(repo_s, SyncOptions(cache_dir=cdir_s, policy=pol))
            body_ms = round((time.perf_counter() - t2) * 1000.0, 2)
            rdr = _isolated_reader_probe(repo_s, cdir_s, "sendAction")
            prev = m20_bench[("A", scale)]
            perf_synth.append(
                {
                    "cohort": "A",
                    "scale": scale,
                    "pre_cold_ms": prev["cold"]["wall_ms"],
                    "post_cold_ms": cold_ms,
                    "pre_noop_p50_ms": prev["noop_ms"]["p50"],
                    "post_noop_ms": noop_ms,
                    "pre_body_p50_ms": prev["body_edit_ms"]["p50"],
                    "post_body_ms": body_ms,
                    "payload_reused": rb.work_counts.get("payload_reused"),
                    "graph_bytes_written": rb.work_counts.get("graph_bytes_written"),
                    "pre_reader_hwm_bytes": prev["isolated_reader"]["mem"]["vm_hwm_bytes"],
                    "post_reader_hwm_bytes": rdr["mem"]["vm_hwm_bytes"],
                }
            )
            print(
                f"[Synth A {scale}] cold={cold_ms}ms noop={noop_ms}ms body={body_ms}ms",
                flush=True,
            )

    # Save fresh independent review queue (strictly blank!)
    fq_path = v11 / "fresh_independent_review_queue.jsonl"
    fq_path.write_text("\n".join(json.dumps(x) for x in fresh_queue_all) + "\n", encoding="utf-8")

    # Save original_sample_comparison.json
    outcome_counts = dict(Counter(x["post_repair_outcome"] for x in orig_item_results))
    (v11 / "original_sample_comparison.json").write_text(
        json.dumps(
            {
                "note": "Original 240 M12 sample treated strictly as a regression set.",
                "total": len(orig_item_results),
                "outcome_counts": outcome_counts,
                "items": orig_item_results,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    # Save resolution_coverage_comparison.json
    (v11 / "resolution_coverage_comparison.json").write_text(
        json.dumps(
            {
                "repositories": real_comparisons,
                "cypress_realworld_app_http_audit": cypress_http_audit,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    # Save performance_regression.json
    (v11 / "performance_regression.json").write_text(
        json.dumps({"synthetic": perf_synth, "real_repositories": perf_real}, indent=2) + "\n",
        encoding="utf-8",
    )

    print("OUTCOME_COUNTS:", json.dumps(outcome_counts))
    print("FRESH_QUEUE_LEN:", len(fresh_queue_all))
    print("FRESH_QUEUE_RELS:", dict(Counter(x["relation_family"] for x in fresh_queue_all)))
    print("FRESH_QUEUE_TIERS:", dict(Counter(x["resolver_tier"] for x in fresh_queue_all)))
    print("CYPRESS_AUDIT:", json.dumps(cypress_http_audit, indent=2)[:2000])


if __name__ == "__main__":
    main()
