from __future__ import annotations

from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import logging
from pathlib import Path
import sqlite3
import time

from indexer.extractor import extract_file
from indexer.git_cochange import (
    current_head,
    mine_cochange as run_mine_cochange,
    resolve_commit,
)
from indexer.graph_store import GraphStore
from indexer.languages import CONFIG_VERSION, language_for_path
from indexer.merkle_sync import compute_merkle, diff, scan_with_stats
from indexer.models import (
    CoChangeEdge,
    FileExtraction,
    IndexStats,
    OntoGraphError,
    ScanEntry,
    SchemaVersionError,
    StageError,
    TRUSTED_EDGE_CONFIDENCE,
)
from indexer.resolver import affected_files, resolve_scope

logger = logging.getLogger(__name__)


def _parse_worker(args: tuple[str, str]) -> tuple[str, FileExtraction]:
    repo_root_str, rel_path = args
    full = Path(repo_root_str) / rel_path
    cfg = language_for_path(rel_path)
    try:
        data = full.read_bytes()
    except OSError as exc:
        lang = cfg.name if cfg else "text"
        return rel_path, FileExtraction(
            path=rel_path,
            language=lang,
            tier="file",
            parse_ok=False,
            parse_error=f"OSError: {exc}",
        )
    return rel_path, extract_file(rel_path, data, cfg)


def _extract_batch(
    repo_root: Path,
    paths: list[str],
    jobs: int,
) -> dict[str, FileExtraction]:
    if not paths:
        return {}
    sorted_paths = sorted(paths)
    results: dict[str, FileExtraction] = {}
    if jobs > 1 and len(sorted_paths) > 1:
        work = [(str(repo_root), p) for p in sorted_paths]
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            for rel, extraction in pool.map(_parse_worker, work):
                results[rel] = extraction
        return results
    for rel in sorted_paths:
        _p, extraction = _parse_worker((str(repo_root), rel))
        results[rel] = extraction
    return results


def _snapshot_cochange_for_paths(
    store: GraphStore,
    paths: set[str],
) -> list[CoChangeEdge]:
    if not paths:
        return []
    node_ids = store.file_node_ids_by_path()
    preserved: dict[tuple[str, str], float] = {}
    for p in sorted(paths):
        nid = node_ids.get(p)
        if nid is None:
            continue
        for nbr, edge in store.neighbors(nid, ["GIT_CO_CHANGE"], direction="out"):
            preserved[(p, nbr.path)] = edge.weight
    return [
        CoChangeEdge(src_path=s, dst_path=d, weight=w, co_count=0)
        for (s, d), w in sorted(preserved.items())
    ]


def _restore_cochange_edges(
    store: GraphStore,
    edges: list[CoChangeEdge],
) -> None:
    if not edges:
        return
    node_map = store.file_node_ids_by_path()
    existing_all: dict[tuple[str, str], float] = {}
    for edge in store.iter_edges(["GIT_CO_CHANGE"]):
        sn = store.node(edge.src)
        dn = store.node(edge.dst)
        existing_all[(sn.path, dn.path)] = edge.weight
    for ce in edges:
        if ce.src_path in node_map and ce.dst_path in node_map:
            existing_all[(ce.src_path, ce.dst_path)] = ce.weight
            existing_all[(ce.dst_path, ce.src_path)] = ce.weight
    merged = [
        CoChangeEdge(src_path=s, dst_path=d, weight=w, co_count=0)
        for (s, d), w in sorted(existing_all.items())
    ]
    store.replace_cochange_edges(merged)


def _populate_summary(store: GraphStore, stats: IndexStats) -> None:
    files = store.files_by_path()
    lang_counts: Counter[str] = Counter()
    tier_counts: Counter[str] = Counter()
    parse_failed = 0
    for f in files.values():
        lang_counts[f.language] += 1
        tier_counts[f.tier] += 1
        if not f.parse_ok:
            parse_failed += 1
    ncounts = store.node_counts()
    ecounts = store.edge_counts()
    imp_raw, cal_raw = store.raw_counts()

    stats.files_total = len(files)
    stats.files_parse_failed = parse_failed
    stats.files_by_language = dict(sorted(lang_counts.items()))
    stats.files_by_tier = dict(sorted(tier_counts.items()))
    stats.functions = ncounts.get("Function", 0)
    stats.edges_by_type = ecounts
    stats.cochange_edges = ecounts.get("GIT_CO_CHANGE", 0)
    stats.imports_raw = imp_raw
    stats.calls_raw = cal_raw
    stats.imports_resolved = ecounts.get("IMPORTS", 0)
    stats.calls_resolved_by_tier = store.call_edges_by_tier()
    stats.calls_precision_by_tier = store.call_edges_by_tier(min_confidence=TRUSTED_EDGE_CONFIDENCE)
    distinct_calls = sum(stats.calls_resolved_by_tier.values())
    trusted_calls = sum(stats.calls_precision_by_tier.values())
    site_totals = store.call_site_totals()
    stats.resolved_call_sites = site_totals["resolved"]
    stats.trusted_call_sites = site_totals["trusted"]
    stats.speculative_call_sites = site_totals["speculative"]
    stats.external_call_sites = site_totals["external"]
    stats.distinct_calls_edges = distinct_calls
    stats.trusted_calls_edges = trusted_calls
    stats.speculative_calls_edges = distinct_calls - trusted_calls
    stats.ambiguous_calls = site_totals["ambiguous"]
    stats.unresolved_calls = site_totals["unresolved"]


def _remove_sqlite_artifacts(db_path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        cand = Path(f"{db_path}{suffix}")
        if cand.exists():
            cand.unlink()


def index_repo(
    repo_root: str | Path,
    db_path: str | Path | None = None,
    base_commit: str | None = None,
    force: bool = False,
    jobs: int = 1,
    mine_cochange: bool = True,
    refresh_cochange: bool = False,
) -> IndexStats:
    root = Path(repo_root).resolve()
    if not root.is_dir():
        raise StageError("init", f"repository path is not a directory: {root}")
    if jobs < 1:
        raise StageError("init", f"jobs must be >= 1, got {jobs}")

    target_db = Path(db_path).resolve() if db_path is not None else GraphStore.default_path(root)
    stats = IndexStats()
    timings: dict[str, float] = {}
    t_total = time.perf_counter()

    try:
        store = GraphStore.open(target_db)
    except SchemaVersionError as exc:
        if not force:
            raise StageError("open", str(exc)) from exc
        _remove_sqlite_artifacts(target_db)
        stats.warnings.append(f"rebuilt {target_db} after schema version mismatch ({exc})")
        try:
            store = GraphStore.open(target_db)
        except OntoGraphError as inner_exc:
            raise StageError("open", str(inner_exc)) from inner_exc
    except OntoGraphError as exc:
        raise StageError("open", str(exc)) from exc

    try:
        if force:
            store.wipe_data()

        stored_before = store.files_by_path()
        is_first_index = force or len(stored_before) == 0

        t0 = time.perf_counter()
        try:
            outcome = scan_with_stats(root, stored_before, db_path=target_db, force_hash=force)
            sync = diff(outcome.entries, stored_before)
        except Exception as exc:
            raise StageError("scan", str(exc)) from exc
        timings["scan"] = time.perf_counter() - t0
        stats.files_skipped = outcome.skipped
        stats.warnings.extend(outcome.warnings)

        desired_base = base_commit if base_commit is not None else ""
        prev_base = store.get_meta("cochange_base_commit")
        need_cochange = mine_cochange and (
            force
            or refresh_cochange
            or prev_base is None
            or prev_base != desired_base
        )
        if not mine_cochange and (force or (prev_base is not None and refresh_cochange)):
            store.replace_cochange_edges([])

        has_changes = bool(sync.added or sync.modified or sync.deleted)
        if not has_changes and not need_cochange and not is_first_index:
            stats.noop = True
            _populate_summary(store, stats)
            timings["total"] = time.perf_counter() - t_total
            stats.timings = timings
            return stats

        stats.files_added = len(sync.added)
        stats.files_modified = len(sync.modified)
        stats.files_deleted = len(sync.deleted)

        changed_paths = sorted(sync.added + sync.modified)
        changed_set = set(changed_paths)
        added_set = set(sync.added)
        deleted_set = set(sync.deleted)

        t0 = time.perf_counter()
        try:
            extractions = _extract_batch(root, changed_paths, jobs=jobs)
        except Exception as exc:
            raise StageError("parse", str(exc)) from exc
        timings["parse"] = time.perf_counter() - t0

        for rel in changed_paths:
            ex = extractions[rel]
            if not ex.parse_ok and ex.parse_error:
                stats.warnings.append(f"parse fallback {rel}: {ex.parse_error}")
            elif ex.parse_error == "extraction capped":
                stats.warnings.append(f"extraction capped: {rel}")

        t0 = time.perf_counter()
        try:
            pre_importers = (
                set()
                if is_first_index
                else store.files_importing_paths(changed_set | deleted_set)
            )
            old_fn_names = (
                set()
                if is_first_index
                else store.function_names_in_paths(changed_set | deleted_set)
            )
            saved_cochange = (
                []
                if (is_first_index or need_cochange or not mine_cochange)
                else _snapshot_cochange_for_paths(store, changed_set)
            )
            entry_map: dict[str, ScanEntry] = {e.path: e for e in outcome.entries}
            now_ts = datetime.now(timezone.utc).isoformat()
            with store.transaction():
                for rel in sync.deleted:
                    store.delete_file(rel)
                for rel in changed_paths:
                    store.upsert_file(entry_map[rel], extractions[rel], indexed_at=now_ts)
            if saved_cochange:
                _restore_cochange_edges(store, saved_cochange)
        except sqlite3.Error as exc:
            raise StageError("store", str(exc)) from exc
        timings["store"] = time.perf_counter() - t0

        t0 = time.perf_counter()
        try:
            if is_first_index:
                scope = sorted(entry_map.keys())
            else:
                scope = sorted(
                    affected_files(
                        changed=changed_set,
                        removed=deleted_set,
                        store=store,
                        old_function_names=old_fn_names,
                        pre_importers=pre_importers,
                        added=added_set,
                        repo_root=root,
                    )
                )
            res = resolve_scope(store, scope, repo_root=root)
            stats.files_resolved = res.files_resolved
        except sqlite3.Error as exc:
            raise StageError("resolve", str(exc)) from exc
        timings["resolve"] = time.perf_counter() - t0

        t0 = time.perf_counter()
        if need_cochange:
            known = {e.path for e in outcome.entries}
            if base_commit is not None and resolve_commit(root, base_commit) is None:
                stats.warnings.append(f"invalid base commit for co-change: {base_commit}")
                store.replace_cochange_edges([])
            else:
                co_edges = run_mine_cochange(root, base_commit, known)
                store.replace_cochange_edges(co_edges)
            store.set_meta("cochange_base_commit", desired_base)
            head_sha = current_head(root)
            if head_sha:
                store.set_meta("cochange_head_seen", head_sha)
        timings["cochange"] = time.perf_counter() - t0

        t0 = time.perf_counter()
        try:
            merkle = compute_merkle(outcome.entries)
            store.save_merkle(merkle)
            with store.transaction():
                store.set_meta("repo_root", str(root))
                store.set_meta("root_hash", merkle[""][1])
                store.set_meta("indexed_at", datetime.now(timezone.utc).isoformat())
                store.set_meta("config_version", CONFIG_VERSION)
            store.optimize()
        except sqlite3.Error as exc:
            raise StageError("finalize", str(exc)) from exc
        timings["finalize"] = time.perf_counter() - t0

        _populate_summary(store, stats)
        timings["total"] = time.perf_counter() - t_total
        stats.timings = timings
        return stats
    finally:
        store.close()
