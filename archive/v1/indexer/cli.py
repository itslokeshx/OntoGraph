from __future__ import annotations

import argparse
from collections import Counter
import json
import logging
from pathlib import Path
import random
import shutil
import sys
from typing import Any, Sequence

from dataclasses import asdict
import sqlite3
from indexer.audit import audit, file_view
from indexer.export import records, projection
from indexer.inventory import discover
from indexer.graph_store import GraphStore
from indexer.handcheck import archived_lines, run_handcheck
from indexer.indexer import index_repo
from indexer.languages import LANGUAGE_CONFIGS
from indexer.models import GrammarUnavailable, OntoGraphError, TRUSTED_EDGE_CONFIDENCE
from indexer.parsing import (
    get_parser,
    grammar_cache_info,
    installed_versions,
    node_kind_exists,
    prefetch_grammars,
)

logger = logging.getLogger(__name__)


def _db_path_for(repo: Path, db_arg: Path | None) -> Path:
    return db_arg.resolve() if db_arg is not None else GraphStore.default_path(repo.resolve())


def _open_existing_store(repo: Path, db_arg: Path | None) -> GraphStore:
    db = _db_path_for(repo, db_arg)
    if not db.is_file():
        raise OntoGraphError(f"database not found: {db} (run 'ontograph index' first)")
    store = GraphStore.open(db)
    store._conn.execute("BEGIN")
    if store.get_meta("repo_root") != str(repo.resolve()):
        store.close()
        raise OntoGraphError("database belongs to a different repository or has no published graph")
    return store


def _cmd_index(args: argparse.Namespace) -> int:
    stats = index_repo(
        repo_root=args.repo,
        db_path=args.db,
        base_commit=args.base_commit,
        force=args.force,
        jobs=args.jobs,
        mine_cochange=not args.no_cochange,
        refresh_cochange=args.refresh_cochange,
        typescript_compiler=args.typescript_compiler,
        java_executable=args.java_executable,
    )
    if args.json:
        print(json.dumps(stats.as_dict(), indent=2, sort_keys=True))
    else:
        print(stats.format())
    return 6 if stats.read_errors or stats.files_parse_failed or stats.syntax_errors or stats.analysis_limitations else 0


def _compute_repo_stats(repo: Path, store: GraphStore) -> dict[str, Any]:
    files = store.files_by_path()
    by_lang: Counter[str] = Counter()
    by_tier: Counter[str] = Counter()
    parse_failures: list[dict[str, str | None]] = []
    for f in files.values():
        by_lang[f.language] += 1
        by_tier[f.tier] += 1
        if not f.parse_ok:
            parse_failures.append({"path": f.path, "error": f.parse_error})

    ecounts = store.edge_counts()
    imp_raw, call_raw = store.raw_counts()
    imp_resolved = ecounts.get("IMPORTS", 0)
    call_by_tier = store.call_edges_by_tier()
    call_prec_by_tier = store.call_edges_by_tier(min_confidence=TRUSTED_EDGE_CONFIDENCE)
    site_totals = store.call_site_totals()

    resolved_sites = site_totals["resolved"]
    trusted_sites = site_totals["trusted"]
    speculative_sites = site_totals["speculative"]
    external_sites = site_totals["external"]
    ambiguous = site_totals["ambiguous"]
    unresolved = site_totals["unresolved"]

    call_edges_total = sum(call_by_tier.values())
    call_edges_trusted = sum(call_prec_by_tier.values())
    call_edges_speculative = call_edges_total - call_edges_trusted

    imp_pct = (imp_resolved / imp_raw * 100.0) if imp_raw else 0.0
    resolved_site_pct = (resolved_sites / call_raw * 100.0) if call_raw else 0.0
    trusted_site_pct = (trusted_sites / call_raw * 100.0) if call_raw else 0.0
    edge_share_pcts = {
        tier: round((cnt / call_edges_total * 100.0), 2) if call_edges_total else 0.0
        for tier, cnt in sorted(call_by_tier.items())
    }
    trusted_edge_share_pcts = {
        tier: round((cnt / call_edges_trusted * 100.0), 2) if call_edges_trusted else 0.0
        for tier, cnt in sorted(call_prec_by_tier.items())
    }

    return {
        "repo_root": str(repo.resolve()),
        "db_path": str(store.db_path),
        "schema_version": store.get_meta("schema_version"),
        "root_hash": store.get_meta("root_hash"),
        "cochange_base_commit": store.get_meta("cochange_base_commit"),
        "files_total": len(files),
        "files_by_language": dict(sorted(by_lang.items())),
        "files_by_tier": dict(sorted(by_tier.items())),
        "parse_failures": len(parse_failures),
        "parse_failure_details": parse_failures[:20],
        "nodes_by_type": store.node_counts(),
        "edges_by_type": ecounts,
        "resolution": {
            "imports_raw": imp_raw,
            "imports_resolved": imp_resolved,
            "imports_resolved_pct": round(imp_pct, 2),
            "calls_raw": call_raw,
            "resolved_call_sites": resolved_sites,
            "trusted_call_sites": trusted_sites,
            "speculative_call_sites": speculative_sites,
            "external_call_sites": external_sites,
            "resolved_call_sites_pct": round(resolved_site_pct, 2),
            "trusted_call_sites_pct": round(trusted_site_pct, 2),
            "distinct_calls_edges": call_edges_total,
            "trusted_calls_edges": call_edges_trusted,
            "speculative_calls_edges": call_edges_speculative,
            "calls_resolved": call_edges_total,
            "calls_resolved_by_tier": call_by_tier,
            "calls_edges_by_tier": call_by_tier,
            "calls_edges_share_pct_by_tier": edge_share_pcts,
            "calls_precision_resolved": call_edges_trusted,
            "calls_precision_by_tier": call_prec_by_tier,
            "calls_precision_share_pct_by_tier": trusted_edge_share_pcts,
            "ambiguous_calls": ambiguous,
            "unresolved_calls": unresolved,
        },
    }


def _cmd_stats(args: argparse.Namespace) -> int:
    with _open_existing_store(args.repo, args.db) as store:
        data = _compute_repo_stats(args.repo, store)
    if args.json:
        print(json.dumps(data, indent=2, sort_keys=True))
        return 0

    res = data["resolution"]
    print(f"repo: {data['repo_root']}")
    print(f"db: {data['db_path']}")
    print(f"files: {data['files_total']} (parse_failures={data['parse_failures']})")
    print(f"files_by_language: {data['files_by_language']}")
    print(f"files_by_tier: {data['files_by_tier']}")
    print(f"nodes_by_type: {data['nodes_by_type']}")
    print(f"edges_by_type: {data['edges_by_type']}")
    print(
        f"imports_resolution: {res['imports_resolved']}/{res['imports_raw']} "
        f"({res['imports_resolved_pct']:.1f}%)"
    )
    print(
        f"call_sites: resolved={res['resolved_call_sites']}/{res['calls_raw']} "
        f"({res['resolved_call_sites_pct']:.1f}%) "
        f"(trusted={res['trusted_call_sites']} [{res['trusted_call_sites_pct']:.1f}%] "
        f"speculative={res['speculative_call_sites']}) "
        f"external={res['external_call_sites']} "
        f"ambiguous={res['ambiguous_calls']} unresolved={res['unresolved_calls']}"
    )
    print(
        f"calls_edges (distinct): total={res['distinct_calls_edges']} "
        f"trusted={res['trusted_calls_edges']} speculative={res['speculative_calls_edges']} "
        f"by_tier={res['calls_resolved_by_tier']} "
        f"share_pct={res['calls_edges_share_pct_by_tier']}"
    )
    print(
        f"calls_precision (conf>={TRUSTED_EDGE_CONFIDENCE:.1f}): "
        f"trusted_edges={res['calls_precision_resolved']} "
        f"by_tier={res['calls_precision_by_tier']} "
        f"share_pct={res['calls_precision_share_pct_by_tier']}"
    )
    if data["parse_failure_details"]:
        print("parse_failure_samples:")
        for item in data["parse_failure_details"]:
            print(f"  - {item['path']}: {item['error']}")
    return 0


def _pick_function(store: GraphStore, name: str, pick: int | None):
    matches = store.find_functions(name)
    if not matches:
        raise OntoGraphError(f"function not found: {name}")
    if len(matches) == 1:
        return matches[0]
    if pick is None:
        print(f"multiple functions match '{name}'; re-run with --pick N:")
        for idx, node in enumerate(matches, start=1):
            print(f"  [{idx}] {node.path}:{node.start_line} {node.qualified_name} | {node.signature}")
        return None
    if pick < 1 or pick > len(matches):
        raise OntoGraphError(f"--pick must be between 1 and {len(matches)}, got {pick}")
    return matches[pick - 1]


def _cmd_query(args: argparse.Namespace) -> int:
    kind = args.query_kind
    target = args.target
    with _open_existing_store(args.repo, args.db) as store:
        if kind in ("callers", "callees"):
            fn = _pick_function(store, target, args.pick)
            if fn is None:
                return 0
            edge_type = "CALLED_BY" if kind == "callers" else "CALLS"
            if args.include_speculative:
                nbrs = store.neighbors(fn.id, [edge_type], direction="out")
            else:
                nbrs = store.trusted_neighbors(fn.id, [edge_type], direction="out")
            print(f"{kind} of {fn.path}:{fn.start_line} {fn.qualified_name} ({len(nbrs)}):")
            for node, edge in nbrs:
                print(
                    f"  {node.path}:{node.start_line} {node.qualified_name} "
                    f"[{edge.tier} conf={edge.confidence:.2f}] | {node.signature}"
                )
            return 0

        if kind == "functions-in":
            fns = store.functions_in_file(target)
            if not fns and store.file_row(target) is None:
                raise OntoGraphError(f"file not indexed: {target}")
            print(f"functions in {target} ({len(fns)}):")
            for fn in fns:
                print(f"  {fn.path}:{fn.start_line}-{fn.end_line} {fn.qualified_name} ({fn.kind}) | {fn.signature}")
            return 0

        if kind in ("imports-of", "importers-of", "cochange"):
            try:
                fnode = store.file_node_id(target)
            except KeyError as exc:
                raise OntoGraphError(f"file not indexed: {target}") from exc
            etype = {
                "imports-of": "IMPORTS",
                "importers-of": "IMPORTED_BY",
                "cochange": "GIT_CO_CHANGE",
            }[kind]
            nbrs = store.neighbors(fnode, [etype], direction="out")
            if kind == "cochange":
                nbrs.sort(key=lambda item: (-item[1].weight, item[0].path))
            print(f"{kind} {target} ({len(nbrs)}):")
            for node, edge in nbrs:
                if kind == "cochange":
                    print(f"  {node.path}:1 weight={edge.weight:.4f}")
                else:
                    print(f"  {node.path}:1")
            return 0

    raise OntoGraphError(f"unknown query kind: {kind}")


def _cmd_sample_edges(args: argparse.Namespace) -> int:
    repo = args.repo.resolve()
    with _open_existing_store(repo, args.db) as store:
        rows = store.sample_call_rows(
            language=args.language,
            tier=args.tier,
            min_confidence=args.min_confidence,
            include_guesses=args.include_guesses,
        )
        if not rows:
            print("no CALLS edges matched the filter.")
            return 0
        rng = random.Random(args.seed)
        chosen = rows if len(rows) <= args.n else rng.sample(rows, args.n)
        for idx, row in enumerate(chosen, start=1):
            call_line = store.find_call_line(
                int(row["caller_id"]),
                str(row["callee_name"]),
                callee_qname=str(row["callee_qname"]),
                tier=row["tier"],
            )
            focus = call_line if call_line is not None else int(row["caller_start"])
            lines = archived_lines(store, row["caller_path"])
            snippet = (
                lines[focus - 1].strip()
                if (lines is not None and 1 <= focus <= len(lines))
                else "<source unavailable>"
            )
            print(f"[{idx}] ({row['caller_language']}) tier={row['tier']} confidence={float(row['confidence']):.2f}")
            print(f"  caller: {row['caller_path']}:{row['caller_start']} {row['caller_sig']}")
            print(f"  call@{focus}: {snippet}")
            print(f"  callee: {row['callee_path']}:{row['callee_start']} {row['callee_sig']}")
    return 0


def _cmd_handcheck(args: argparse.Namespace) -> int:
    repo = args.repo.resolve()
    with _open_existing_store(repo, args.db) as store:
        run_handcheck(
            repo_root=repo,
            store=store,
            n=args.n,
            language=args.language,
            seed=args.seed,
            out_path=args.out,
            include_guesses=args.include_guesses,
        )
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    versions = installed_versions()
    git_bin = shutil.which("git")
    cache = grammar_cache_info()

    if args.prefetch:
        to_fetch = [cfg.grammar for cfg in LANGUAGE_CONFIGS.values() if cfg.grammar]
        prefetch_grammars(to_fetch)
        cache = grammar_cache_info()

    print(f"python: {sys.version.split()[0]}")
    print(f"tree-sitter: {versions['tree-sitter']}")
    print(f"tree-sitter-language-pack: {versions['tree-sitter-language-pack']}")
    print(f"grammar_delivery: {cache['mode']} (cache_dir={cache['cache_dir']})")
    print(f"git: {git_bin if git_bin else 'missing'}")
    print("languages:")

    full_failed = False
    for name in sorted(LANGUAGE_CONFIGS):
        cfg = LANGUAGE_CONFIGS[name]
        try:
            get_parser(cfg.grammar)
        except GrammarUnavailable as exc:
            print(f"  {name:12s} tier={cfg.tier:4s} grammar={cfg.grammar:12s} status=FAIL ({exc})")
            if cfg.tier == "full":
                full_failed = True
            continue
        kinds = (
            cfg.function_types
            + cfg.class_types
            + cfg.import_types
            + cfg.call_types
            + cfg.binding_function_types
            + cfg.identifier_types
            + cfg.member_types
        )
        invalid = [k for k in kinds if not node_kind_exists(cfg.grammar, k)]
        if invalid:
            print(
                f"  {name:12s} tier={cfg.tier:4s} grammar={cfg.grammar:12s} "
                f"status=INVALID_NODES {invalid}"
            )
            if cfg.tier == "full":
                full_failed = True
        else:
            print(
                f"  {name:12s} tier={cfg.tier:4s} grammar={cfg.grammar:12s} "
                f"status=ok ({len(set(kinds))} node types verified)"
            )
    return 1 if full_failed else 0


def _cmd_archive(args: argparse.Namespace) -> int:
    root = args.repo.resolve()
    if not root.is_dir():
        raise OntoGraphError("repository does not exist")
    if args.command == "inventory":
        print(json.dumps([asdict(e) for e in discover(root, _db_path_for(root, args.db))], sort_keys=True))
        return 0
    with _open_existing_store(root, args.db) as store:
        current = store.get_meta("snapshot")
        if args.command == "source":
            sys.stdout.buffer.write(store.archive.source(args.snapshot or current, args.path))
            return 0
        if args.command in {"audit", "verify-source", "verify-graph"}:
            result = audit(store, root, disk=args.command != "verify-graph", syntax=args.command != "verify-source", reparse=getattr(args,"reparse",False))
            print(json.dumps(result, sort_keys=True))
            if not result["valid"]:
                return 5
            return 6 if result["counts"].get("read_error") or result["counts"].get("unparsed_source_files") else 0
        entries = store.archive.manifest(current)
        if args.command == "export":
            if args.canonical:
                for record in records(store,embed=True):
                    print(json.dumps(record,sort_keys=True))
            else:
                print(json.dumps(projection(store),sort_keys=True))
        else:
            entry = next((e for e in entries if e.path == args.path), None)
            if entry is None:
                raise OntoGraphError("unknown inventory path")
            print(json.dumps(file_view(store,entry,syntax=args.syntax,identifiers=args.identifiers), sort_keys=True))
        return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ontograph", description="OntoGraph Phase 1 code graph indexer")
    sub = parser.add_subparsers(dest="command", required=True)

    p_idx = sub.add_parser("index", help="Index or incrementally update a repository")
    p_idx.add_argument("repo", type=Path)
    p_idx.add_argument("--db", type=Path, default=None)
    p_idx.add_argument("--base-commit", default=None)
    p_idx.add_argument("--force", action="store_true")
    p_idx.add_argument("--jobs", type=int, default=1)
    p_idx.add_argument("--no-cochange", action="store_true")
    p_idx.add_argument("--refresh-cochange", action="store_true")
    p_idx.add_argument("--json", action="store_true")
    p_idx.add_argument("--typescript-compiler", type=Path, help="Trusted absolute path to typescript.js")
    p_idx.add_argument("--java-executable", type=Path, help="Trusted JDK java executable for declaration evidence")
    p_idx.set_defaults(handler=_cmd_index)

    p_stats = sub.add_parser("stats", help="Print graph counts and resolution statistics")
    p_stats.add_argument("repo", type=Path)
    p_stats.add_argument("--db", type=Path, default=None)
    p_stats.add_argument("--json", action="store_true")
    p_stats.set_defaults(handler=_cmd_stats)

    p_query = sub.add_parser("query", help="Query callers, callees, functions, imports, or cochange")
    p_query.add_argument("repo", type=Path)
    p_query.add_argument(
        "query_kind",
        choices=("callers", "callees", "functions-in", "imports-of", "importers-of", "cochange"),
    )
    p_query.add_argument("target")
    p_query.add_argument("--db", type=Path, default=None)
    p_query.add_argument("--pick", type=int, default=None)
    p_query.add_argument("--include-speculative", action="store_true")
    p_query.set_defaults(handler=_cmd_query)

    p_sample = sub.add_parser("sample-edges", help="Sample CALLS edges for manual inspection")
    p_sample.add_argument("repo", type=Path)
    p_sample.add_argument("--db", type=Path, default=None)
    p_sample.add_argument("--n", type=int, default=10)
    p_sample.add_argument("--language", default=None)
    p_sample.add_argument("--tier", default=None)
    p_sample.add_argument("--seed", type=int, default=1)
    p_sample.add_argument("--min-confidence", type=float, default=None)
    p_sample.add_argument("--include-guesses", "--experimental", dest="include_guesses", action="store_true")
    p_sample.set_defaults(handler=_cmd_sample_edges)

    p_hc = sub.add_parser("handcheck", help="Interactively verify sampled CALLS edges")
    p_hc.add_argument("repo", type=Path)
    p_hc.add_argument("--db", type=Path, default=None)
    p_hc.add_argument("--n", type=int, default=10)
    p_hc.add_argument("--language", default=None)
    p_hc.add_argument("--seed", type=int, default=1)
    p_hc.add_argument("--out", type=Path, default=Path("handcheck_results.json"))
    p_hc.add_argument("--include-guesses", "--experimental", dest="include_guesses", action="store_true")
    p_hc.set_defaults(handler=_cmd_handcheck)

    p_doc = sub.add_parser("doctor", help="Check environment, grammars, and configured node types")
    p_doc.add_argument("--prefetch", action="store_true")
    p_doc.set_defaults(handler=_cmd_doctor)

    for name in ("inventory", "source", "inspect", "audit", "verify-source", "verify-graph", "export"):
        cmd = sub.add_parser(name)
        cmd.add_argument("repo", type=Path)
        cmd.add_argument("--db", type=Path)
        if name in {"inspect", "source"}:
            cmd.add_argument("path")
        if name in {"audit","verify-graph"}:
            cmd.add_argument("--reparse",action="store_true")
        if name == "source":
            cmd.add_argument("--snapshot")
        if name == "export":
            cmd.add_argument("--canonical",action="store_true",help="Stream lossless snapshot records as JSON Lines")
        if name == "inspect":
            cmd.add_argument("--syntax", action="store_true")
            cmd.add_argument("--identifiers", action="store_true")
        cmd.set_defaults(handler=_cmd_archive, command=name)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except OntoGraphError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 7 if getattr(exc, "stage", None) == "provider" else 1
    except (sqlite3.Error, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
