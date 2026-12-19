"""OntoGraph Phase 1 CLI (`ontograph <command>`)."""

from __future__ import annotations

import argparse
import json
import platform
import sqlite3
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ontograph.api import (
    IndexPolicy,
    SyncOptions,
    audit_snapshot,
    export_graph_json,
    find_symbol,
    get_index_status,
    neighbors,
    pin_snapshot,
    read_source,
    sample_edges_for_review,
    search_lexical,
    sync,
    traverse,
)
from ontograph.config import SCHEMA_VERSION, default_cache_root
from ontograph.errors import OntoGraphError
from ontograph.graph.ontology import ONTOLOGY_SCHEMA_HASH, RelationFamily
from ontograph.index.languages import DEFAULT_REGISTRY


def _emit(data: Any, *, as_json: bool, human_text: str) -> None:
    if as_json:
        print(json.dumps(data, indent=2, default=str))
    else:
        print(human_text)


def _cmd_doctor(args: argparse.Namespace) -> int:
    import numpy
    import scipy

    con = sqlite3.connect(":memory:")
    try:
        con.execute("CREATE VIRTUAL TABLE _fts_probe USING fts5(x)")
        fts5_ok = True
    except sqlite3.DatabaseError:
        fts5_ok = False
    finally:
        con.close()

    caps = DEFAULT_REGISTRY.doctor_capabilities()
    p0_ok = all(c.get("smoke_ok") for c in caps if c["support_level"] == "A")
    payload = {
        "ok": fts5_ok and p0_ok,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "sqlite_version": sqlite3.sqlite_version,
        "fts5": fts5_ok,
        "numpy": numpy.__version__,
        "scipy": scipy.__version__,
        "schema_version": SCHEMA_VERSION,
        "ontology_hash": ONTOLOGY_SCHEMA_HASH,
        "default_cache_root": str(default_cache_root()),
        "languages": caps,
    }
    level_a = [
        f"{c['language_id']}(abi={c.get('abi_version')}, ok={c.get('smoke_ok')})"
        for c in caps
        if c["support_level"] == "A"
    ]
    human = "\n".join(
        [
            f"OntoGraph Doctor: {'OK' if payload['ok'] else 'FAILED'}",
            f"Python {payload['python']} | SQLite {payload['sqlite_version']} (FTS5={fts5_ok})",
            f"NumPy {payload['numpy']} | SciPy {payload['scipy']} | Schema v{SCHEMA_VERSION}",
            f"Cache root: {payload['default_cache_root']}",
            "Level A grammars: " + ", ".join(level_a),
        ]
    )
    _emit(payload, as_json=args.json, human_text=human)
    return 0 if payload["ok"] else 1


def _cmd_index(args: argparse.Namespace) -> int:
    pol = IndexPolicy(
        cochange_enabled=not args.no_cochange,
        enable_scip_provider=bool(args.scip_index),
        scip_index_path=args.scip_index,
        pack_cas_blobs=bool(args.pack_cas),
    )
    opts = SyncOptions(
        policy=pol,
        force=args.force,
        verify_hashes=args.verify_hashes,
        base_commit=args.base_commit,
        cache_dir=Path(args.cache_dir) if args.cache_dir else None,
        staged_publication=args.staged,
    )
    report = sync(args.repo, opts)
    payload = asdict(report)
    total_ms = report.stage_timings_ms.get("total", 0.0)
    human = "\n".join(
        [
            f"Indexed {report.workspace_root} -> {report.snapshot_id} (noop={report.noop})",
            f"Inventory: discovered={report.discovered_entries}, indexed={report.indexed_files}, "
            f"partial={report.partial_files}, failed={report.failed_files}, "
            f"excluded={report.excluded_entries}",
            f"Graph: packages={report.packages_count}, symbols={report.symbols_count}, "
            f"routes={report.routes_count}, data={report.data_entities_count}, "
            f"trusted_edges={report.distinct_canonical_edges} "
            f"(directional={report.directional_graph_edges})",
            f"Refs: raw={report.raw_refs_count}, tiers={report.ref_counts_by_tier}",
            f"Parsed={report.parsed_this_run}, Reused={report.reused_this_run}, "
            f"Time={total_ms:.1f} ms",
        ]
    )
    _emit(payload, as_json=args.json, human_text=human)
    return 0


def _cmd_stats(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    status = get_index_status(args.repo, cache_dir=cdir, check_live=args.check_live)
    if not status.get("ready"):
        _emit(status, as_json=args.json, human_text=f"Not ready: {status.get('reason')}")
        return 1
    human = "\n".join(
        [
            f"Stats {status['workspace_root']} ({status['snapshot_id']})",
            f"Files: indexed={status['indexed_files']}, partial={status['partial_files']}, "
            f"failed={status['failed_files']}, excluded={status['excluded_entries']} "
            f"(discovered={status['discovered_entries']})",
            f"Capabilities: lexical_ready={status['lexical_ready']}, "
            f"structural_ready={status['structural_ready']}, "
            f"freshness={status['freshness']}, dirty={status['dirty_count']}",
            f"Nodes: {status['nodes']}",
            f"Edges: trusted={status['distinct_canonical_edges']}, "
            f"directional={status['directional_graph_edges']}",
            f"Refs: {status['raw_refs']} ({status['refs_by_tier']})",
            f"Languages: {status['languages']}",
        ]
    )
    _emit(status, as_json=args.json, human_text=human)
    return 0


def _cmd_watch(args: argparse.Namespace) -> int:
    from ontograph.index.watcher import WorkspaceWatcher

    pol = IndexPolicy(cochange_enabled=not args.no_cochange)
    watcher = WorkspaceWatcher(
        args.repo,
        policy=pol,
        cache_dir=Path(args.cache_dir) if args.cache_dir else None,
        base_commit=args.base_commit,
        debounce_ms=args.debounce_ms,
        max_wait_ms=args.max_wait_ms,
        poll_interval_ms=args.poll_interval_ms,
    )
    recs = watcher.run_cycles(max_cycles=args.max_cycles, verify_on_startup=True)
    payload = {
        "backend": watcher.backend,
        "flushes": [asdict(r) for r in recs],
    }
    _emit(
        payload,
        as_json=args.json,
        human_text=f"Watcher ({watcher.backend}) completed {len(recs)} flush(es).",
    )
    return 0


def _cmd_search(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    with pin_snapshot(args.repo, cache_dir=cdir) as snap:
        hits = search_lexical(snap, args.query, limit=args.limit)
        payload = {
            "snapshot_id": snap.snapshot_id,
            "query": args.query,
            "hits": [asdict(h) for h in hits],
        }
        lines = [f"Search ({snap.snapshot_id}) [{len(hits)} hits]:"]
        for h in hits:
            lines.append(f"  {h.score:.4f}  {h.path}  [{','.join(h.matched_fields)}]")
        _emit(payload, as_json=args.json, human_text="\n".join(lines))
    return 0


def _cmd_symbol(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    with pin_snapshot(args.repo, cache_dir=cdir) as snap:
        hits = find_symbol(
            snap, args.name, kind=args.kind, path_hint=args.path, limit=args.limit
        )
        payload = {
            "snapshot_id": snap.snapshot_id,
            "name": args.name,
            "matches": [asdict(m) for m in hits],
        }
        lines = [f"Symbols matching {args.name!r} ({len(hits)}):"]
        for m in hits:
            lines.append(
                f"  [{m.node_id}] {m.subtype} {m.qualname} @ "
                f"{m.file_path}:{m.line_start}-{m.line_end}"
            )
        _emit(payload, as_json=args.json, human_text="\n".join(lines))
    return 0


def _parse_relations(rel_names: list[str] | None) -> set[RelationFamily] | None:
    if not rel_names:
        return None
    return {RelationFamily[r.upper()] for r in rel_names}


def _cmd_neighbors(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    node_arg: int | str = int(args.node) if args.node.isdigit() else args.node
    rels = _parse_relations(args.relation)
    with pin_snapshot(args.repo, cache_dir=cdir) as snap:
        nbrs = neighbors(
            snap,
            node_arg,
            direction=args.direction,
            relations=rels,
            limit=args.limit,
        )
        payload = {"snapshot_id": snap.snapshot_id, "neighbors": [asdict(n) for n in nbrs]}
        lines = [f"Neighbors ({len(nbrs)}):"]
        for n in nbrs:
            lines.append(
                f"  --[{n.relation_name} conf={n.confidence:.2f}]--> "
                f"[{n.dst_node_id}] {n.dst_qualname} ({n.dst_file_path}:{n.dst_line_start})"
            )
        _emit(payload, as_json=args.json, human_text="\n".join(lines))
    return 0


def _cmd_trace(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    node_arg: int | str = int(args.node) if args.node.isdigit() else args.node
    rels = _parse_relations(args.relation)
    with pin_snapshot(args.repo, cache_dir=cdir) as snap:
        steps = traverse(
            snap,
            [node_arg],
            depth=args.depth,
            direction=args.direction,
            relations=rels,
            max_nodes=args.max_nodes,
        )
        payload = {"snapshot_id": snap.snapshot_id, "steps": [asdict(s) for s in steps]}
        lines = [f"Trace depth={args.depth} ({len(steps)} nodes):"]
        for s in steps:
            lines.append(
                f"  hop={s.hop} score={s.score:.3f} [{s.relation_name}] -> "
                f"[{s.node_id}] {s.qualname} ({s.file_path}:{s.line_start})"
            )
        _emit(payload, as_json=args.json, human_text="\n".join(lines))
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    with pin_snapshot(args.repo, cache_dir=cdir) as snap:
        report = audit_snapshot(snap, verify_sources=True, reparse=args.reparse)
        human = (
            f"Audit {snap.snapshot_id}: {'PASS' if report['valid'] else 'FAIL'} | "
            f"files={report['files_checked']}, byte_recovery={report['byte_recovery_pct']}%"
        )
        _emit(report, as_json=args.json, human_text=human)
        return 0 if report["valid"] else 1


def _cmd_verify_source(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    with pin_snapshot(args.repo, cache_dir=cdir) as snap:
        if args.path:
            sl = read_source(
                snap,
                args.path,
                line_start=args.line_start,
                line_end=args.line_end,
                verify_live=True,
            )
            payload = {
                "snapshot_id": sl.snapshot_id,
                "path": sl.file_path,
                "sha256": sl.sha256,
                "lines": [sl.line_start, sl.line_end],
                "stale": sl.stale,
                "bytes": len(sl.content_bytes),
                "text": sl.text,
            }
            _emit(
                payload,
                as_json=args.json,
                human_text=f"{sl.file_path} ({sl.sha256[:12]} stale={sl.stale}):\n{sl.text}",
            )
            return 0
        report = audit_snapshot(snap, verify_sources=True, reparse=False)
        payload = {
            "snapshot_id": snap.snapshot_id,
            "files_checked": report["files_checked"],
            "recovered": report["source_bytes_recovered"],
            "byte_recovery_pct": report["byte_recovery_pct"],
            "valid": report["valid"],
        }
        _emit(
            payload,
            as_json=args.json,
            human_text=(
                f"Source recovery: {report['source_bytes_recovered']}/{report['files_checked']} "
                f"({report['byte_recovery_pct']}%)"
            ),
        )
        return 0 if report["valid"] else 1


def _cmd_sample_edges(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    with pin_snapshot(args.repo, cache_dir=cdir) as snap:
        samples = sample_edges_for_review(snap, n=args.n, seed=args.seed)
        if args.out:
            out_p = Path(args.out)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(
                "\n".join(json.dumps(item) for item in samples) + ("\n" if samples else ""),
                encoding="utf-8",
            )
        payload = {"snapshot_id": snap.snapshot_id, "count": len(samples), "samples": samples}
        lines = [f"Sampled {len(samples)} edges (seed={args.seed}, verdict=None):"]
        for s in samples:
            lines.append(
                f"  {s['review_id']} [{s['language']}/{s['relation_family']}] "
                f"{s['caller_symbol']} -> {s['callee_symbol']}"
            )
        _emit(payload, as_json=args.json, human_text="\n".join(lines))
    return 0


def _cmd_handcheck(args: argparse.Namespace) -> int:
    try:
        from eval.review_edges import run_interactive_handcheck, score_review_queue
    except ModuleNotFoundError:
        repo_root = Path(__file__).resolve().parents[2]
        if (repo_root / "eval" / "review_edges.py").is_file() and str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        from eval.review_edges import run_interactive_handcheck, score_review_queue

    if args.file:
        qpath = Path(args.file)
        if args.interactive:
            summary = run_interactive_handcheck(
                qpath,
                reviewer=args.reviewer or "independent_reviewer",
                resume=args.resume,
            )
        else:
            items = [
                json.loads(line)
                for line in qpath.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            summary = score_review_queue(items, strict_rubric=args.strict)
        _emit(
            summary,
            as_json=args.json,
            human_text=f"Handcheck gate={summary['gate_status']} | "
            f"sampled={summary['sampled']}, reviewed={summary['reviewed']}, "
            f"precision={summary['precision']}",
        )
        return 0
    return _cmd_sample_edges(args)


def _cmd_storage(args: argparse.Namespace) -> int:
    from ontograph.config import default_workspace_cache_dir
    from ontograph.storage.database import open_database
    from ontograph.storage.quotas import enforce_cache_quotas, purge_workspace_cache
    from ontograph.workspace import WorkspaceJail

    jail = WorkspaceJail(args.repo)
    cdir = Path(args.cache_dir) if args.cache_dir else default_workspace_cache_dir(jail.root)
    if args.purge:
        res = purge_workspace_cache(cdir, dry_run=args.dry_run)
        _emit(
            res,
            as_json=args.json,
            human_text=f"Purge (dry_run={args.dry_run}): purged={res['purged']}, "
            f"blocked={res['blocked_by_active_leases']}",
        )
        return 0 if not res["blocked_by_active_leases"] else 1

    db_path = cdir / "index.db"
    conn = open_database(db_path, readonly=True) if db_path.is_file() and args.dry_run else (
        open_database(db_path) if db_path.is_file() else None
    )
    try:
        if conn is None:
            res = {"error": "not_indexed", "cache_dir": str(cdir)}
            _emit(res, as_json=args.json, human_text=f"No index at {cdir}")
            return 1
        pol = IndexPolicy(
            max_cache_bytes=args.max_bytes,
            max_retained_generations=args.max_generations,
        )
        res = enforce_cache_quotas(cdir, conn, pol, dry_run=args.dry_run)
        bd = res["breakdown"]
        _emit(
            res,
            as_json=args.json,
            human_text=(
                f"Storage {cdir}: apparent={bd['total_apparent_bytes']} B, "
                f"allocated={bd['total_allocated_bytes']} B, "
                f"files={bd['total_files']}, over_quota={res['over_quota']}"
            ),
        )
        return 0
    finally:
        if conn is not None:
            conn.close()


def _cmd_export(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    with pin_snapshot(args.repo, cache_dir=cdir) as snap:
        data = export_graph_json(snap)
        serialized = json.dumps(data, indent=2)
        if args.out:
            Path(args.out).write_text(serialized + "\n", encoding="utf-8")
        else:
            print(serialized)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ontograph", description="OntoGraph Phase 1 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Check runtime, SQLite FTS5, and Tree-sitter ABIs")
    p_doc.add_argument("--json", action="store_true")
    p_doc.set_defaults(func=_cmd_doctor)

    p_idx = sub.add_parser("index", help="Index or incrementally sync a repository")
    p_idx.add_argument("repo")
    p_idx.add_argument("--force", action="store_true")
    p_idx.add_argument("--verify-hashes", action="store_true")
    p_idx.add_argument("--base-commit", default=None)
    p_idx.add_argument("--no-cochange", action="store_true")
    p_idx.add_argument("--staged", action="store_true")
    p_idx.add_argument("--scip-index", default=None)
    p_idx.add_argument("--pack-cas", action="store_true")
    p_idx.add_argument("--cache-dir", default=None)
    p_idx.add_argument("--json", action="store_true")
    p_idx.set_defaults(func=_cmd_index)

    p_stats = sub.add_parser("stats", help="Show index statistics and inventory denominators")
    p_stats.add_argument("repo")
    p_stats.add_argument("--check-live", action="store_true")
    p_stats.add_argument("--cache-dir", default=None)
    p_stats.add_argument("--json", action="store_true")
    p_stats.set_defaults(func=_cmd_stats)

    p_watch = sub.add_parser("watch", help="Opt-in debounced workspace watcher (scan fallback)")
    p_watch.add_argument("repo")
    p_watch.add_argument("--debounce-ms", type=float, default=120.0)
    p_watch.add_argument("--max-wait-ms", type=float, default=800.0)
    p_watch.add_argument("--poll-interval-ms", type=float, default=200.0)
    p_watch.add_argument("--max-cycles", type=int, default=1)
    p_watch.add_argument("--base-commit", default=None)
    p_watch.add_argument("--no-cochange", action="store_true")
    p_watch.add_argument("--cache-dir", default=None)
    p_watch.add_argument("--json", action="store_true")
    p_watch.set_defaults(func=_cmd_watch)

    p_search = sub.add_parser("search", help="Run weighted SQLite FTS5 lexical search")
    p_search.add_argument("repo")
    p_search.add_argument("query")
    p_search.add_argument("--limit", type=int, default=20)
    p_search.add_argument("--cache-dir", default=None)
    p_search.add_argument("--json", action="store_true")
    p_search.set_defaults(func=_cmd_search)

    p_sym = sub.add_parser("symbol", help="Look up symbols by qualname or short name")
    p_sym.add_argument("repo")
    p_sym.add_argument("name")
    p_sym.add_argument("--kind", default=None)
    p_sym.add_argument("--path", default=None)
    p_sym.add_argument("--limit", type=int, default=50)
    p_sym.add_argument("--cache-dir", default=None)
    p_sym.add_argument("--json", action="store_true")
    p_sym.set_defaults(func=_cmd_symbol)

    p_nbr = sub.add_parser("neighbors", help="Inspect 1-hop graph neighbors")
    p_nbr.add_argument("repo")
    p_nbr.add_argument("node")
    p_nbr.add_argument("--direction", choices=("both", "out", "in"), default="both")
    p_nbr.add_argument("--relation", action="append", default=None)
    p_nbr.add_argument("--limit", type=int, default=50)
    p_nbr.add_argument("--cache-dir", default=None)
    p_nbr.add_argument("--json", action="store_true")
    p_nbr.set_defaults(func=_cmd_neighbors)

    p_tr = sub.add_parser("trace", help="Bounded multi-hop graph traversal")
    p_tr.add_argument("repo")
    p_tr.add_argument("node")
    p_tr.add_argument("--depth", type=int, default=2)
    p_tr.add_argument("--direction", choices=("both", "out", "in"), default="both")
    p_tr.add_argument("--relation", action="append", default=None)
    p_tr.add_argument("--max-nodes", type=int, default=128)
    p_tr.add_argument("--cache-dir", default=None)
    p_tr.add_argument("--json", action="store_true")
    p_tr.set_defaults(func=_cmd_trace)

    p_aud = sub.add_parser("audit", help="Verify DB, FTS5, OGCSR v1, and CAS byte recovery")
    p_aud.add_argument("repo")
    p_aud.add_argument("--reparse", action="store_true")
    p_aud.add_argument("--cache-dir", default=None)
    p_aud.add_argument("--json", action="store_true")
    p_aud.set_defaults(func=_cmd_audit)

    p_vs = sub.add_parser("verify-source", help="Verify byte-exact source recovery")
    p_vs.add_argument("repo")
    p_vs.add_argument("--path", default=None)
    p_vs.add_argument("--line-start", type=int, default=None)
    p_vs.add_argument("--line-end", type=int, default=None)
    p_vs.add_argument("--cache-dir", default=None)
    p_vs.add_argument("--json", action="store_true")
    p_vs.set_defaults(func=_cmd_verify_source)

    p_se = sub.add_parser("sample-edges", help="Stratified edge sampling with blank verdicts")
    p_se.add_argument("repo")
    p_se.add_argument("--n", type=int, default=20)
    p_se.add_argument("--seed", type=int, default=42)
    p_se.add_argument("--out", default=None)
    p_se.add_argument("--cache-dir", default=None)
    p_se.add_argument("--json", action="store_true")
    p_se.set_defaults(func=_cmd_sample_edges)

    p_hc = sub.add_parser("handcheck", help="Sample or score independent edge adjudications")
    p_hc.add_argument("repo")
    p_hc.add_argument("--n", type=int, default=20)
    p_hc.add_argument("--seed", type=int, default=42)
    p_hc.add_argument("--out", default=None)
    p_hc.add_argument("--file", default=None)
    p_hc.add_argument("--interactive", action="store_true")
    p_hc.add_argument("--resume", action="store_true", default=True)
    p_hc.add_argument("--reviewer", default=None)
    p_hc.add_argument("--strict", action="store_true")
    p_hc.add_argument("--cache-dir", default=None)
    p_hc.add_argument("--json", action="store_true")
    p_hc.set_defaults(func=_cmd_handcheck)

    p_stor = sub.add_parser("storage", help="Inspect cache storage breakdown, quotas, or purge")
    p_stor.add_argument("repo")
    p_stor.add_argument("--dry-run", action="store_true")
    p_stor.add_argument("--purge", action="store_true")
    p_stor.add_argument("--max-bytes", type=int, default=None)
    p_stor.add_argument("--max-generations", type=int, default=2)
    p_stor.add_argument("--cache-dir", default=None)
    p_stor.add_argument("--json", action="store_true")
    p_stor.set_defaults(func=_cmd_storage)

    p_exp = sub.add_parser("export", help="Export canonical graph JSON")
    p_exp.add_argument("repo")
    p_exp.add_argument("--format", choices=("json",), default="json")
    p_exp.add_argument("--out", default=None)
    p_exp.add_argument("--cache-dir", default=None)
    p_exp.set_defaults(func=_cmd_export)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except OntoGraphError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
