"""Frozen-checkpoint out-of-sample generalization evaluation at commit 8ba1277."""

from __future__ import annotations

import json
import os
import random
import re
import resource
import shutil
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from eval.review_edges import compute_site_counts_reconciliation

from ontograph.api import audit_snapshot, get_index_status, neighbors, search_lexical
from ontograph.config import IndexPolicy
from ontograph.graph.ontology import NodeKind, RelationFamily
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.snapshots import pin_snapshot

FROZEN_SHA_PREFIX = "8ba1277"
OUT_DIR = Path("reports/phase01/v1.1/generalization")
MANIFEST_PATH = OUT_DIR / "manifest.json"
REPOS_ROOT = Path("/tmp/ontograph_gen_repos")
CACHES_ROOT = Path("/tmp/ontograph_gen_caches")
INC_TMP_ROOT = Path("/tmp/ontograph_gen_inc")
SCRATCH_REVIEW = Path(
    "/home/loki/.gemini/antigravity/brain/d0675570-4b93-4ed7-9e35-db532127a8f2/scratch/gen_review"
)
SAMPLE_SEED = 20261220
FAMILY_TARGET = 110  # 110 * 3 = 330 >= 300, >= 100 per critical family where available

_FASTAPI_DEC_RE = re.compile(
    r"^\s*@[A-Za-z_][A-Za-z0-9_]*\.(?:get|post|put|patch|delete|options|head)\s*\(",
    re.MULTILINE,
)
_EXPRESS_CALL_RE = re.compile(
    r"\b(?:app|router|expressApp|api|subApp|v\d+Router)\."
    r"(?:get|post|put|patch|delete|all)\s*\(\s*['\"`/]",
)
_NEXT_ROUTE_EXPORT_RE = re.compile(
    r"\bexport\s+(?:async\s+)?function\s+(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b"
)


def _verify_frozen_checkpoint() -> str:
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if not head.startswith(FROZEN_SHA_PREFIX):
        raise RuntimeError(f"Expected frozen HEAD starting with {FROZEN_SHA_PREFIX}, got {head}")
    diff = subprocess.check_output(
        [
            "git",
            "diff",
            FROZEN_SHA_PREFIX,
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
        raise RuntimeError("Frozen implementation modified! Aborting generalization evaluation.")
    return head


def _dir_storage_stats(root: Path) -> dict[str, Any]:
    logical = 0
    allocated = 0
    file_count = 0
    by_bucket: dict[str, int] = defaultdict(int)
    for dirpath, _dirnames, filenames in os.walk(root):
        dp = Path(dirpath)
        rel_top = dp.relative_to(root).parts[0] if dp != root else "."
        for fn in filenames:
            fp = dp / fn
            try:
                st = fp.lstat()
            except OSError:
                continue
            logical += st.st_size
            allocated += st.st_blocks * 512
            file_count += 1
            if fn.endswith((".db", ".db-wal", ".db-shm")):
                by_bucket[fn] += st.st_size
            else:
                by_bucket[rel_top] += st.st_size
    return {
        "logical_bytes": logical,
        "allocated_bytes": allocated,
        "file_count": file_count,
        "breakdown_logical_bytes": dict(sorted(by_bucket.items())),
    }


def _read_vm_hwm_rss() -> tuple[int, int]:
    hwm = 0
    rss = 0
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmHWM:"):
                hwm = int(line.split()[1]) * 1024
            elif line.startswith("VmRSS:"):
                rss = int(line.split()[1]) * 1024
    except OSError:
        pass
    return hwm, rss


def _run_cold_worker(repo: str, cdir: str) -> None:
    t0 = time.perf_counter()
    c0 = resource.getrusage(resource.RUSAGE_SELF)
    rep = sync_workspace(
        Path(repo),
        SyncOptions(cache_dir=Path(cdir), policy=IndexPolicy(cochange_enabled=False)),
    )
    wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    c1 = resource.getrusage(resource.RUSAGE_SELF)
    cpu_ms = round(((c1.ru_utime - c0.ru_utime) + (c1.ru_stime - c0.ru_stime)) * 1000.0, 2)
    hwm, rss = _read_vm_hwm_rss()
    payload = {
        "cold_wall_ms": wall_ms,
        "cold_cpu_ms": cpu_ms,
        "indexer_vm_hwm_bytes": hwm,
        "indexer_vm_rss_bytes": rss,
        "generation": rep.generation,
        "snapshot_id": rep.snapshot_id,
        "discovered_entries": rep.discovered_entries,
        "indexed_files": rep.indexed_files,
        "partial_files": rep.partial_files,
        "failed_files": rep.failed_files,
        "excluded_entries": rep.excluded_entries,
        "parsed_this_run": rep.parsed_this_run,
        "parse_failures": rep.parse_failures,
        "packages_count": rep.packages_count,
        "symbols_count": rep.symbols_count,
        "routes_count": rep.routes_count,
        "data_entities_count": rep.data_entities_count,
        "unresolved_nodes_count": rep.unresolved_nodes_count,
        "raw_refs_count": rep.raw_refs_count,
        "distinct_canonical_edges": rep.distinct_canonical_edges,
        "directional_graph_edges": rep.directional_graph_edges,
        "ref_counts_by_tier": rep.ref_counts_by_tier,
        "language_breakdown": rep.language_breakdown,
        "stage_timings_ms": {k: round(v, 2) for k, v in rep.stage_timings_ms.items()},
        "work_counts": rep.work_counts,
    }
    print("RESULT_JSON:" + json.dumps(payload))


def _run_reader_worker(repo: str, cdir: str) -> None:
    t0 = time.perf_counter()
    with pin_snapshot(Path(repo), cache_dir=Path(cdir)) as snap:
        open_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        t1 = time.perf_counter()
        _ = search_lexical(snap, "router", limit=10)
        fts_ms = round((time.perf_counter() - t1) * 1000.0, 2)
        row = snap.conn.execute(
            "SELECT symbol_key FROM nodes WHERE kind = ? LIMIT 1",
            (int(NodeKind.SYMBOL),),
        ).fetchone()
        if row is not None:
            _ = neighbors(snap, str(row[0]), limit=10)
        hwm, rss = _read_vm_hwm_rss()
    print(
        "RESULT_JSON:"
        + json.dumps(
            {
                "reader_open_ms": open_ms,
                "reader_fts_ms": fts_ms,
                "reader_vm_hwm_bytes": hwm,
                "reader_vm_rss_bytes": rss,
            }
        )
    )


def _extract_worker_json(stdout: str) -> dict[str, Any]:
    for line in reversed(stdout.splitlines()):
        if line.startswith("RESULT_JSON:"):
            data: dict[str, Any] = json.loads(line[len("RESULT_JSON:") :])
            return data
    raise RuntimeError(f"Worker produced no RESULT_JSON:\n{stdout[-1000:]}")


def _clone_pinned(entry: dict[str, Any]) -> tuple[Path, str, list[str]]:
    name = entry["name"]
    url = entry["url"]
    pinned = entry["pinned_commit"]
    dest = REPOS_ROOT / name
    REPOS_ROOT.mkdir(parents=True, exist_ok=True)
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


def _pick_edit_target(snap: Any, repo_dir: Path) -> str | None:
    rows = snap.conn.execute(
        "SELECT path, language, size FROM files "
        "WHERE language IN ('typescript', 'tsx', 'javascript', 'jsx', 'python') "
        "AND size BETWEEN 200 AND 40000 ORDER BY size DESC, path ASC LIMIT 20"
    ).fetchall()
    for r in rows:
        p = str(r["path"])
        if (repo_dir / p).is_file():
            return p
    return None


def _run_incremental_edit_probe(
    repo_dir: Path,
    cdir: Path,
    name: str,
    target_rel: str | None,
) -> dict[str, Any]:
    if target_rel is None:
        return {"skipped": True, "reason": "no_eligible_edit_target"}
    tmp_repo = INC_TMP_ROOT / name
    tmp_cache = INC_TMP_ROOT / f"{name}.cache"
    for p in (tmp_repo, tmp_cache):
        if p.exists():
            shutil.rmtree(p)
    INC_TMP_ROOT.mkdir(parents=True, exist_ok=True)
    shutil.copytree(repo_dir, tmp_repo, symlinks=True, ignore=shutil.ignore_patterns(".git"))
    # Re-index once cleanly in tmp_repo so workspace_id matches tmp_repo path
    sync_workspace(
        tmp_repo,
        SyncOptions(cache_dir=tmp_cache, policy=IndexPolicy(cochange_enabled=False)),
    )
    t_noop = time.perf_counter()
    rep_noop = sync_workspace(
        tmp_repo,
        SyncOptions(cache_dir=tmp_cache, policy=IndexPolicy(cochange_enabled=False)),
    )
    noop_ms = round((time.perf_counter() - t_noop) * 1000.0, 2)

    tf = tmp_repo / target_rel
    orig = tf.read_bytes()
    comment = (
        "\n# ontograph_gen_probe\n" if target_rel.endswith(".py") else "\n// ontograph_gen_probe\n"
    )
    tf.write_bytes(orig + comment.encode("utf-8"))
    t_edit = time.perf_counter()
    rep_edit = sync_workspace(
        tmp_repo,
        SyncOptions(cache_dir=tmp_cache, policy=IndexPolicy(cochange_enabled=False)),
    )
    edit_ms = round((time.perf_counter() - t_edit) * 1000.0, 2)

    shutil.rmtree(tmp_repo, ignore_errors=True)
    shutil.rmtree(tmp_cache, ignore_errors=True)
    return {
        "target_file": target_rel,
        "noop_ms": noop_ms,
        "noop_flag": rep_noop.noop,
        "noop_parsed": rep_noop.parsed_this_run,
        "body_edit_ms": edit_ms,
        "body_edit_parsed": rep_edit.parsed_this_run,
        "body_edit_work_counts": rep_edit.work_counts,
        "body_edit_generation": rep_edit.generation,
        "body_edit_full_rebuild_reason": (
            (rep_edit.change_plan or {}).get("full_rebuild_reason")
            if isinstance(rep_edit.change_plan, dict)
            else None
        ),
    }


def _heuristic_route_recall_probe(snap: Any) -> dict[str, Any]:
    rows = snap.conn.execute(
        "SELECT path, language, sha256 FROM files "
        "WHERE language IN ('python', 'typescript', 'tsx', 'javascript', 'jsx')"
    ).fetchall()
    fastapi_decs = 0
    express_calls = 0
    next_route_verbs = 0
    for r in rows:
        fpath = str(r["path"])
        lang = str(r["language"])
        try:
            text = snap.source_store.recover_bytes(str(r["sha256"])).decode("utf-8", "replace")
        except Exception:
            continue
        if lang == "python":
            if "fastapi" in text.lower() or "apirouter" in text.lower() or "app." in text:
                fastapi_decs += len(_FASTAPI_DEC_RE.findall(text))
        else:
            if fpath.endswith(("route.ts", "route.js", "route.tsx", "route.jsx")):
                next_route_verbs += len(_NEXT_ROUTE_EXPORT_RE.findall(text))
            elif "express" in text.lower() or "router." in text.lower():
                express_calls += len(_EXPRESS_CALL_RE.findall(text))

    extracted_routes = int(
        snap.conn.execute(
            "SELECT COUNT(*) FROM nodes WHERE kind = ?", (int(NodeKind.ROUTE),)
        ).fetchone()[0]
    )
    by_fw = {
        str(r[0]): int(r[1])
        for r in snap.conn.execute(
            "SELECT COALESCE(subtype, 'unknown'), COUNT(*) FROM nodes "
            "WHERE kind = ? GROUP BY subtype",
            (int(NodeKind.ROUTE),),
        ).fetchall()
    }
    return {
        "note": (
            "Approximate regex count of static route declarations "
            "(NOT full runtime recall oracle)."
        ),
        "regex_fastapi_decorators": fastapi_decs,
        "regex_express_calls": express_calls,
        "regex_nextjs_route_exports": next_route_verbs,
        "regex_total_approx": fastapi_decs + express_calls + next_route_verbs,
        "extracted_route_nodes": extracted_routes,
        "extracted_routes_by_subtype": by_fw,
    }


def _collect_defect_probes(snap: Any, repo_name: str) -> dict[str, Any]:
    conn = snap.conn
    # 1. Self-edges (UI_LINK / CALLS)
    self_edges = [
        {
            "family": RelationFamily(int(r["family"])).name,
            "subtype": str(r["subtype"]),
            "tier": str(r["resolution_tier"]),
            "file": str(r["source_file"]),
            "line": int(r["line_start"]),
            "symbol": str(r["qualname"]),
            "symbol_key": str(r["symbol_key"]),
            "provenance": str(r["provenance"]),
        }
        for r in conn.execute(
            "SELECT e.family, e.subtype, e.resolution_tier, e.source_file, e.line_start, "
            "e.provenance, n.qualname, n.symbol_key "
            "FROM edges e JOIN nodes n ON n.node_id = e.src_id "
            "WHERE e.src_id = e.dst_id AND e.trusted = 1 AND e.family IN (?, ?) "
            "ORDER BY e.family, e.source_file, e.line_start",
            (int(RelationFamily.CALLS), int(RelationFamily.UI_LINK)),
        ).fetchall()
    ]

    # 2. Suspicious ROUTE nodes (URL schemes, localhost, frontend paths)
    suspicious_routes = [
        {
            "symbol_key": str(r["symbol_key"]),
            "file_path": str(r["file_path"]),
            "qualname": str(r["qualname"]),
            "subtype": str(r["subtype"]),
            "line_start": int(r["line_start"]),
        }
        for r in conn.execute(
            "SELECT symbol_key, file_path, qualname, subtype, line_start "
            "FROM nodes WHERE kind = ? ORDER BY symbol_key",
            (int(NodeKind.ROUTE),),
        ).fetchall()
        if any(
            tok in str(r["qualname"]).lower()
            for tok in ("http:/", "https:/", "localhost", "127.0.0.1")
        )
        or any(
            seg in str(r["file_path"]).lower()
            for seg in ("/components/", "/hooks/", "/machines/", "/frontend/src/")
        )
    ]

    # 3. Cross-file HTTP_LINK/handle edges
    cross_file_handles = [
        {
            "route_key": str(r["rkey"]),
            "route_file": str(r["rfile"]),
            "route_qualname": str(r["rq"]),
            "handler_file": str(r["hfile"]),
            "handler_qualname": str(r["hq"]),
            "handler_line": int(r["hline"]),
            "provenance": str(r["prov"]),
        }
        for r in conn.execute(
            "SELECT ns.symbol_key AS rkey, ns.file_path AS rfile, ns.qualname AS rq, "
            "nd.file_path AS hfile, nd.qualname AS hq, nd.line_start AS hline, "
            "e.provenance AS prov "
            "FROM edges e "
            "JOIN nodes ns ON ns.node_id = e.src_id "
            "JOIN nodes nd ON nd.node_id = e.dst_id "
            "WHERE e.family = ? AND e.subtype = 'handle' AND e.trusted = 1 "
            "AND ns.file_path != nd.file_path "
            "ORDER BY ns.file_path, ns.qualname",
            (int(RelationFamily.HTTP_LINK),),
        ).fetchall()
    ]

    # 4. Express handler line mismatch / enclosing test runner suspicion
    suspicious_express_handlers = [
        {
            "route_key": str(r["rkey"]),
            "route_file": str(r["rfile"]),
            "route_line": int(r["rline"]),
            "handler_file": str(r["hfile"]),
            "handler_qualname": str(r["hq"]),
            "handler_line": int(r["hline"]),
        }
        for r in conn.execute(
            "SELECT ns.symbol_key AS rkey, ns.file_path AS rfile, e.line_start AS rline, "
            "nd.file_path AS hfile, nd.qualname AS hq, nd.line_start AS hline "
            "FROM edges e "
            "JOIN nodes ns ON ns.node_id = e.src_id "
            "JOIN nodes nd ON nd.node_id = e.dst_id "
            "WHERE e.family = ? AND e.subtype = 'handle' AND e.trusted = 1 "
            "AND ns.file_path = nd.file_path AND nd.line_start < e.line_start "
            "AND nd.qualname LIKE '%<anon%'",
            (int(RelationFamily.HTTP_LINK),),
        ).fetchall()
    ]

    # 5. Multi-app route namespaces
    route_namespaces = sorted(
        {
            str(r[0]).split(":")[1] + ":" + str(r[0]).split(":")[2]
            if str(r[0]).count(":") >= 3
            else str(r[0])
            for r in conn.execute(
                "SELECT symbol_key FROM nodes WHERE kind = ?", (int(NodeKind.ROUTE),)
            ).fetchall()
        }
    )

    ambiguous_http_reqs = [
        {
            "source_file": str(r["source_file"]),
            "line_start": int(r["line_start"]),
            "raw_name": str(r["raw_name"]),
            "provenance": str(r["provenance"]),
        }
        for r in conn.execute(
            "SELECT source_file, line_start, raw_name, provenance FROM refs "
            "WHERE kind = 'http_request' AND resolution_status = 'AMBIGUOUS' "
            "ORDER BY source_file, line_start"
        ).fetchall()
    ]

    # 6. End-to-end frontend->backend HTTP_LINK/request bridges + downstream hops
    fe_be_paths = []
    for r in conn.execute(
        "SELECT ns.file_path AS cfile, ns.qualname AS csym, ns.symbol_key AS ckey, "
        "e.line_start AS cline, e.provenance AS cprov, "
        "nr.node_id AS rid, nr.symbol_key AS rkey, nr.file_path AS rfile, "
        "nr.qualname AS rq, nr.line_start AS rline "
        "FROM edges e "
        "JOIN nodes ns ON ns.node_id = e.src_id "
        "JOIN nodes nr ON nr.node_id = e.dst_id "
        "WHERE e.family = ? AND e.subtype = 'request' AND e.trusted = 1 "
        "ORDER BY ns.file_path, e.line_start",
        (int(RelationFamily.HTTP_LINK),),
    ).fetchall():
        handlers = [
            {
                "handler_file": str(h["hfile"]),
                "handler_symbol": str(h["hq"]),
                "handler_line": int(h["hline"]),
                "handler_subtype": str(h["hsub"]),
                "downstream_calls": [
                    f"{dc['dq']}@{dc['df']}:{dc['dl']}"
                    for dc in conn.execute(
                        "SELECT nd.qualname AS dq, nd.file_path AS df, nd.line_start AS dl "
                        "FROM edges e2 JOIN nodes nd ON nd.node_id = e2.dst_id "
                        "WHERE e2.src_id = ? AND e2.trusted = 1 AND e2.family IN (?, ?) LIMIT 5",
                        (
                            int(h["hid"]),
                            int(RelationFamily.CALLS),
                            int(RelationFamily.ACCESSES_DATA),
                        ),
                    ).fetchall()
                ],
            }
            for h in conn.execute(
                "SELECT nd.node_id AS hid, nd.file_path AS hfile, nd.qualname AS hq, "
                "nd.line_start AS hline, e1.subtype AS hsub "
                "FROM edges e1 JOIN nodes nd ON nd.node_id = e1.dst_id "
                "WHERE e1.src_id = ? AND e1.family = ? AND e1.trusted = 1 "
                "ORDER BY e1.subtype, nd.file_path",
                (int(r["rid"]), int(RelationFamily.HTTP_LINK)),
            ).fetchall()
        ]
        fe_be_paths.append(
            {
                "repository": repo_name,
                "client_file": str(r["cfile"]),
                "client_symbol": str(r["csym"]),
                "client_line": int(r["cline"]),
                "provenance": str(r["cprov"]),
                "route_key": str(r["rkey"]),
                "route_qualname": str(r["rq"]),
                "route_file": str(r["rfile"]),
                "route_line": int(r["rline"]),
                "handlers": handlers,
            }
        )

    return {
        "repository": repo_name,
        "self_edges_count": len(self_edges),
        "self_edges": self_edges,
        "suspicious_routes_count": len(suspicious_routes),
        "suspicious_routes": suspicious_routes,
        "cross_file_handle_count": len(cross_file_handles),
        "cross_file_handles_sample": cross_file_handles[:30],
        "suspicious_express_handlers_count": len(suspicious_express_handlers),
        "suspicious_express_handlers": suspicious_express_handlers[:20],
        "route_namespaces_count": len(route_namespaces),
        "route_namespaces_sample": route_namespaces[:20],
        "ambiguous_http_requests_count": len(ambiguous_http_reqs),
        "ambiguous_http_requests": ambiguous_http_reqs[:20],
        "fe_be_bridges_count": len(fe_be_paths),
        "fe_be_paths": fe_be_paths,
    }


def _collect_family_candidates(
    snap: Any,
    entry: dict[str, Any],
) -> dict[str, list[dict[str, Any]]]:
    rows = snap.conn.execute(
        """
        SELECT
            e.edge_key, e.family, e.subtype, e.confidence, e.provenance,
            e.resolution_tier, e.source_file, e.byte_start, e.byte_end,
            e.line_start, e.line_end,
            s.qualname AS src_qualname, s.file_path AS src_file,
            s.line_start AS src_line, s.line_end AS src_line_end,
            d.qualname AS dst_qualname, d.file_path AS dst_file,
            d.line_start AS dst_line,
            f.language AS src_lang
        FROM edges e
        JOIN nodes s ON s.node_id = e.src_id
        JOIN nodes d ON d.node_id = e.dst_id
        LEFT JOIN files f ON f.path = e.source_file
        WHERE e.trusted = 1 AND e.family IN (?, ?, ?)
        ORDER BY e.family ASC, e.edge_key ASC
        """,
        (int(RelationFamily.CALLS), int(RelationFamily.UI_LINK), int(RelationFamily.HTTP_LINK)),
    ).fetchall()

    out: dict[str, list[dict[str, Any]]] = {"HTTP_LINK": [], "CALLS": [], "UI_LINK": []}
    for r in rows:
        fam_name = RelationFamily(int(r["family"])).name
        out[fam_name].append(
            {
                "snapshot_id": snap.snapshot_id,
                "generation": snap.generation,
                "repository_name": entry["name"],
                "repository_url": entry["url"],
                "commit": entry["pinned_commit"],
                "language": str(r["src_lang"] or "unknown"),
                "relation_family": fam_name,
                "subtype": str(r["subtype"]),
                "resolver_tier": str(r["resolution_tier"]),
                "confidence": round(float(r["confidence"]), 4),
                "provenance": str(r["provenance"]),
                "cross_file": str(r["src_file"] or "") != str(r["dst_file"] or ""),
                "caller_path": str(r["src_file"] or ""),
                "caller_symbol": str(r["src_qualname"]),
                "caller_line_start": int(r["line_start"]),
                "caller_line_end": int(r["line_end"]),
                "caller_byte_span": [int(r["byte_start"]), int(r["byte_end"])],
                "callee_path": str(r["dst_file"] or ""),
                "callee_symbol": str(r["dst_qualname"]),
                "callee_line_start": int(r["dst_line"] or 0),
                "edge_key": str(r["edge_key"]),
                "_src_file_ref": str(r["source_file"] or ""),
            }
        )
    return out


def _hydrate_context(snap: Any, item: dict[str, Any]) -> dict[str, Any]:
    src_ctx = ""
    dst_ctx = ""
    sf = item.pop("_src_file_ref", "")
    if sf:
        try:
            ls = max(1, int(item["caller_line_start"]) - 2)
            le = max(ls, int(item["caller_line_end"]) + 2)
            src_ctx = snap.read_source(sf, line_start=ls, line_end=le).text or ""
        except Exception:
            src_ctx = ""
    df = item["callee_path"]
    dl = int(item["callee_line_start"] or 0)
    if df and dl > 0:
        try:
            ls = max(1, dl - 1)
            le = max(ls, dl + 3)
            dst_ctx = snap.read_source(df, line_start=ls, line_end=le).text or ""
        except Exception:
            dst_ctx = ""
    item["caller_context"] = src_ctx
    item["callee_context"] = dst_ctx
    item["verdict"] = None
    item["reviewer"] = None
    item["notes"] = ""
    return item


def _stratified_sample_family(
    fam_name: str,
    pool_by_repo: dict[str, list[dict[str, Any]]],
    target: int,
    seed: int,
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    # Build per-repo sub-strata to ensure cross-repo, cross-file, tier & subtype diversity
    repo_strata: dict[str, dict[tuple[str, str, bool], list[dict[str, Any]]]] = {}
    for rname in sorted(pool_by_repo):
        items = pool_by_repo[rname]
        if not items:
            continue
        st: dict[tuple[str, str, bool], list[dict[str, Any]]] = defaultdict(list)
        for it in items:
            key = (it["resolver_tier"], it["subtype"], bool(it["cross_file"]))
            st[key].append(it)
        for k in st:
            rng.shuffle(st[k])
        repo_strata[rname] = st

    if not repo_strata:
        return []

    def _strata_priority(k: tuple[str, str, bool]) -> tuple[int, int, int, str, str]:
        tier, sub, cross = k
        if fam_name == "HTTP_LINK":
            sub_rank = 0 if sub == "request" else (1 if sub == "middleware" else 2)
        elif fam_name == "CALLS":
            sub_rank = (
                0
                if tier == "TYPED_MEMBER"
                else (1 if tier == "INHERITED" else (2 if tier == "IMPORT_BINDING" else 3))
            )
        else:
            sub_rank = 0 if sub == "component_render" else (1 if sub == "event_binding" else 2)
        return (sub_rank, 0 if cross else 1, 0, tier, sub)

    repo_queues: dict[str, list[dict[str, Any]]] = {}
    for rname, st in repo_strata.items():
        ordered = sorted(st.keys(), key=_strata_priority)
        q: list[dict[str, Any]] = []
        idx = 0
        while True:
            progressed = False
            for k in ordered:
                if idx < len(st[k]):
                    q.append(st[k][idx])
                    progressed = True
            if not progressed:
                break
            idx += 1
        repo_queues[rname] = q

    picked: list[dict[str, Any]] = []
    rnames = sorted(repo_queues)
    idx = 0
    while len(picked) < target:
        progressed = False
        for rn in rnames:
            if idx < len(repo_queues[rn]):
                picked.append(repo_queues[rn][idx])
                progressed = True
                if len(picked) >= target:
                    break
        if not progressed:
            break
        idx += 1
    return picked


def main() -> int:
    if len(sys.argv) >= 4 and sys.argv[1] == "--cold-worker":
        _run_cold_worker(sys.argv[2], sys.argv[3])
        return 0
    if len(sys.argv) >= 4 and sys.argv[1] == "--reader-worker":
        _run_reader_worker(sys.argv[2], sys.argv[3])
        return 0

    frozen_sha = _verify_frozen_checkpoint()
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    print(
        f"VERIFIED FROZEN CHECKPOINT: {frozen_sha} ({len(manifest['repositories'])} repos)",
        flush=True,
    )

    per_repo_results: list[dict[str, Any]] = []
    defect_probes: list[dict[str, Any]] = []
    all_fe_be_paths: list[dict[str, Any]] = []
    pools: dict[str, dict[str, list[dict[str, Any]]]] = {
        "HTTP_LINK": {},
        "CALLS": {},
        "UI_LINK": {},
    }
    selected_by_repo: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for entry in manifest["repositories"]:
        name = entry["name"]
        print(f"\n=== [{name}] ===", flush=True)
        record: dict[str, Any] = {
            "name": name,
            "url": entry["url"],
            "pinned_commit": entry["pinned_commit"],
            "license": entry["license"],
            "categories": entry["categories"],
        }
        try:
            repo_dir, cloned_head, lic_files = _clone_pinned(entry)
            record["cloned_head"] = cloned_head
            record["matches_pinned"] = cloned_head == entry["pinned_commit"]
            record["license_files_found"] = lic_files

            cdir = CACHES_ROOT / name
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
                raise RuntimeError(
                    f"cold worker failed ({cold_proc.returncode}): {cold_proc.stderr[-800:]}"
                )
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
                raise RuntimeError(
                    f"reader worker failed ({reader_proc.returncode}): {reader_proc.stderr[-800:]}"
                )
            reader = _extract_worker_json(reader_proc.stdout)

            storage = _dir_storage_stats(cdir)
            idx_status = get_index_status(repo_dir, cache_dir=cdir)

            with pin_snapshot(repo_dir, cache_dir=cdir) as snap:
                audit = audit_snapshot(snap, verify_sources=True, reparse=False)
                inv_counts = {
                    str(r[0]): int(r[1])
                    for r in snap.conn.execute(
                        "SELECT status, COUNT(*) FROM inventory GROUP BY status"
                    ).fetchall()
                }
                partial_rows = [
                    {
                        "path": str(r[0]),
                        "language": str(r[1]),
                        "parse_status": str(r[2]),
                        "reason": str(r[3]),
                    }
                    for r in snap.conn.execute(
                        "SELECT path, language, parse_status, reason FROM inventory "
                        "WHERE status IN ('PARTIAL', 'FAILED') ORDER BY status, path LIMIT 50"
                    ).fetchall()
                ]
                fam_counts = {
                    RelationFamily(int(r[0])).name: int(r[1])
                    for r in snap.conn.execute(
                        "SELECT family, COUNT(*) FROM edges "
                        "WHERE trusted = 1 GROUP BY family ORDER BY family"
                    ).fetchall()
                }
                http_breakdown = {
                    f"{r[0]}:trusted={r[1]}": int(r[2])
                    for r in snap.conn.execute(
                        "SELECT subtype, trusted, COUNT(*) FROM edges WHERE family = ? "
                        "GROUP BY subtype, trusted ORDER BY subtype, trusted",
                        (int(RelationFamily.HTTP_LINK),),
                    ).fetchall()
                }
                http_req_status = {
                    str(r[0]): int(r[1])
                    for r in snap.conn.execute(
                        "SELECT resolution_status, COUNT(*) FROM refs "
                        "WHERE kind = 'http_request' GROUP BY resolution_status"
                    ).fetchall()
                }
                http_handler_status = {
                    str(r[0]): int(r[1])
                    for r in snap.conn.execute(
                        "SELECT resolution_status, COUNT(*) FROM refs "
                        "WHERE kind = 'http_handler' GROUP BY resolution_status"
                    ).fetchall()
                }
                edit_target = _pick_edit_target(snap, repo_dir)
                recall_probe = _heuristic_route_recall_probe(snap)
                probe = _collect_defect_probes(snap, name)
                repo_cands = _collect_family_candidates(snap, entry)
                for fam_name in ("HTTP_LINK", "CALLS", "UI_LINK"):
                    pools[fam_name][name] = repo_cands[fam_name]

            recon = compute_site_counts_reconciliation(
                cold["ref_counts_by_tier"],
                distinct_canonical_trusted_edges=cold["distinct_canonical_edges"],
            )
            inc_probe = _run_incremental_edit_probe(repo_dir, cdir, name, edit_target)

            record.update(
                {
                    "status": "OK",
                    "cold": cold,
                    "reader": reader,
                    "storage": storage,
                    "incremental": inc_probe,
                    "index_status_summary": {
                        "freshness": idx_status.get("freshness"),
                        "lexical_ready": idx_status.get("lexical_ready"),
                        "structural_ready": idx_status.get("structural_ready"),
                    },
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
                    "partial_and_failed_sample": partial_rows,
                    "site_reconciliation": recon,
                    "trusted_edges_by_family": fam_counts,
                    "http_link_breakdown": http_breakdown,
                    "http_request_status": http_req_status,
                    "http_handler_status": http_handler_status,
                    "heuristic_route_recall": recall_probe,
                }
            )
            defect_probes.append(probe)
            all_fe_be_paths.extend(probe["fe_be_paths"])
            print(
                f"  OK idx={cold['indexed_files']} partial={cold['partial_files']} "
                f"failed={cold['failed_files']} rec={audit['byte_recovery_pct']}% "
                f"cold={cold['cold_wall_ms']}ms edit={inc_probe.get('body_edit_ms')}ms "
                f"hwm={reader['reader_vm_hwm_bytes'] // (1024 * 1024)}MiB "
                f"http={http_breakdown} fe_be={probe['fe_be_bridges_count']} "
                f"self={probe['self_edges_count']} susp_rt={probe['suspicious_routes_count']}",
                flush=True,
            )
        except Exception as exc:
            record["status"] = "ERROR"
            record["error"] = f"{type(exc).__name__}: {exc}"
            print(f"  ERROR: {record['error']}", flush=True)
        per_repo_results.append(record)

    # Stratified sampling across all 10 repos targeting >= 100 per family, >= 300 total
    sampled_all: list[dict[str, Any]] = []
    fam_seed_offset = {"HTTP_LINK": 1, "CALLS": 2, "UI_LINK": 3}
    fam_picked_counts: dict[str, int] = {}
    for fam_name in ("HTTP_LINK", "CALLS", "UI_LINK"):
        picked = _stratified_sample_family(
            fam_name,
            pools[fam_name],
            FAMILY_TARGET,
            SAMPLE_SEED + fam_seed_offset[fam_name],
        )
        fam_picked_counts[fam_name] = len(picked)
        for it in picked:
            selected_by_repo[it["repository_name"]].append(it)

    # Hydrate source contexts cleanly per repo
    SCRATCH_REVIEW.mkdir(parents=True, exist_ok=True)
    hydrated_by_repo: dict[str, list[dict[str, Any]]] = {}
    for entry in manifest["repositories"]:
        rn = entry["name"]
        r_items = selected_by_repo.get(rn, [])
        if not r_items:
            continue
        repo_dir = REPOS_ROOT / rn
        cdir = CACHES_ROOT / rn
        with pin_snapshot(repo_dir, cache_dir=cdir) as snap:
            hydrated = [_hydrate_context(snap, it) for it in r_items]
        hydrated_by_repo[rn] = hydrated
        for i, it in enumerate(hydrated, start=1):
            it["review_id"] = f"gen-{rn}-{i:04d}"
            it["seed"] = SAMPLE_SEED
            sampled_all.append(it)

        txt_path = SCRATCH_REVIEW / f"{rn}.txt"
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
        txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Save strictly blank independent queue
    q_path = OUT_DIR / "generalization_independent_review_queue.jsonl"
    q_path.write_text(
        "\n".join(json.dumps(it) for it in sampled_all) + ("\n" if sampled_all else ""),
        encoding="utf-8",
    )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "per_repo_results.json").write_text(
        json.dumps(
            {
                "frozen_commit": frozen_sha,
                "sample_seed": SAMPLE_SEED,
                "sampled_counts_by_family": fam_picked_counts,
                "sampled_total": len(sampled_all),
                "repositories": per_repo_results,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (OUT_DIR / "defect_probes.json").write_text(
        json.dumps(defect_probes, indent=2) + "\n",
        encoding="utf-8",
    )
    (OUT_DIR / "frontend_backend_paths.json").write_text(
        json.dumps(
            {"total_bridges": len(all_fe_be_paths), "paths": all_fe_be_paths},
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    print("\n=== SUMMARY ===", flush=True)
    print("SAMPLED_TOTAL:", len(sampled_all), "BY_FAMILY:", fam_picked_counts, flush=True)
    print("BY_REPO:", dict(Counter(it["repository_name"] for it in sampled_all)), flush=True)
    print("BY_TIER:", dict(Counter(it["resolver_tier"] for it in sampled_all)), flush=True)
    print("CROSS_FILE:", sum(1 for it in sampled_all if it["cross_file"]), flush=True)
    print("TOTAL_FE_BE_BRIDGES:", len(all_fe_be_paths), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
