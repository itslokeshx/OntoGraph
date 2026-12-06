from __future__ import annotations

from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import logging
import json
from contextlib import nullcontext
from pathlib import Path
import sqlite3
import time

from indexer.extractor import extract_file
from indexer.git_cochange import (
    current_head,
    mine_cochange as run_mine_cochange,
    resolve_commit,
)
from indexer.graph_store import GraphStore, SCHEMA_VERSION
from indexer.languages import CONFIG_VERSION, language_for_path
from indexer.merkle_sync import MAX_FILE_BYTES, compute_merkle, diff
from indexer.providers import JavaProvider, SemanticProvider, TypeScriptProvider, refresh_providers
from indexer.inventory import discover, physical_path
from indexer.parsing import analysis_fingerprint, installed_versions
from indexer.snapshots import manifest_id
from indexer.models import (
    FileExtraction,
    IndexStats,
    OntoGraphError,
    ScanEntry,
    StageError,
    TRUSTED_EDGE_CONFIDENCE,
)
from indexer.resolver import affected_files, resolve_scope
from indexer.web import WEB_JS

logger = logging.getLogger(__name__)


def _parse_worker(work: tuple[str, bytes]) -> tuple[str, FileExtraction]:
    path, content = work
    return path, extract_file(path, content, language_for_path(physical_path(path)), canonical=True)


def _extract_batch(store: GraphStore, paths: list[str], entries: dict[str, ScanEntry], jobs: int):
    # Bound both source materialization and completed parser results.
    with ProcessPoolExecutor(max_workers=jobs) if jobs > 1 else nullcontext() as pool:
        for start in range(0, len(paths), jobs * 2):
            batch = [(p, store.archive.content(entries[p].sha256)) for p in paths[start:start + jobs * 2]]
            yield from (pool.map(_parse_worker, batch) if pool else map(_parse_worker, batch))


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


def index_repo(
    repo_root: str | Path,
    db_path: str | Path | None = None,
    base_commit: str | None = None,
    force: bool = False,
    jobs: int = 1,
    mine_cochange: bool = True,
    refresh_cochange: bool = False,
    typescript_compiler: Path | None = None,
    java_executable: Path | None = None,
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
        store = GraphStore.open(target_db, rebuild=force, repository=root)
    except OntoGraphError as exc:
        raise StageError("open", str(exc)) from exc

    try:
        with store.transaction():
            previous_root = store.get_meta("repo_root")
            if previous_root and previous_root != str(root):
                raise StageError("open", "database belongs to a different repository")
            providers: list[SemanticProvider] = []
            if typescript_compiler:
                providers.append(TypeScriptProvider(typescript_compiler, root))
            if java_executable:
                providers.append(JavaProvider(java_executable, root))
            config = json.dumps({"rules": CONFIG_VERSION, "analysis_digest": analysis_fingerprint(), "schema": SCHEMA_VERSION,
                                 "providers": [provider.identity() for provider in providers],
                                 "parsers": installed_versions()}, sort_keys=True)
            if store.get_meta("migration_backup"):
                stats.warnings.append("rebuilt schema with backup " + store.get_meta("migration_backup"))
            force = force or store.get_meta("analysis_configuration") != config
            if force:
                store.wipe_data()
            head = current_head(root) if (root / ".git").exists() else None
            base = resolve_commit(root, base_commit) if base_commit else head
            if base_commit and base is None:
                stats.warnings.append(f"invalid base commit for co-change: {base_commit}")
            history = json.dumps([head, base, bool(base_commit), mine_cochange])
            t0 = time.perf_counter()
            snapshot, inventory = store.archive.capture(root, target_db, config, history)
            stats.snapshot = snapshot
            stats.inventory_entries = len(inventory)
            stats.read_errors = sum(e.status == "read_error" for e in inventory)
            stats.sources_preserved = sum(e.source and e.digest is not None for e in inventory)
            stats.files_skipped = sum(e.digest is None or e.size > MAX_FILE_BYTES for e in inventory)
            entries = {e.path: ScanEntry(e.path, e.size, 0, e.digest, e.language,
                                         language_for_path(physical_path(e.path)).tier if language_for_path(physical_path(e.path)) else "file")
                       for e in inventory if e.digest}
            stored = store.files_by_path()
            projection = {p: e for p, e in entries.items() if e.size_bytes <= MAX_FILE_BYTES}
            sync = diff(list(projection.values()), stored)
            prev_snapshot = store.get_meta("snapshot")
            timings["scan"] = time.perf_counter() - t0
            if prev_snapshot == snapshot and not force and not refresh_cochange:
                stats.noop = True
            else:
                added = set(sync.added)
                changed = added | set(sync.modified)
                removed = set(sync.deleted)
                stats.files_added, stats.files_modified, stats.files_deleted = len(added), len(sync.modified), len(removed)
                store.set_meta("snapshot", snapshot)
                old_names = store.function_names_in_paths(changed | removed)
                web_changes = any(
                    p in changed and entries[p].language in WEB_JS or p in removed and stored[p].language in WEB_JS
                    for p in changed | removed
                )
                importers = store.files_importing_paths(changed | removed, depth=4 if web_changes else 1)
                for path in removed:
                    store.delete_file(path)
                extra_paths = {p for p in entries.keys() - projection.keys() if not store._conn.execute(
                    "SELECT 1 FROM syntax_trees WHERE digest=? AND language=? AND configuration=?",
                    (entries[p].sha256, entries[p].language, config)).fetchone()}
                t0 = time.perf_counter()
                for path, result in _extract_batch(store, sorted(changed | extra_paths), entries, jobs):
                    entry = entries[path]
                    syntax = result.syntax
                    if entry.language != "text":
                        store._conn.execute("INSERT OR REPLACE INTO syntax_trees VALUES (?,?,?,?,?,?,?,?,?)",
                                            (entry.sha256, entry.language, config, syntax.packed if syntax else None,
                                             syntax.nodes if syntax else 0, syntax.gaps if syntax else 0,
                                             syntax.errors if syntax else 0, syntax.calls if syntax else 0, result.parse_error))
                    if path in projection:
                        store.upsert_file(entry, result)
                    if result.parse_error:
                        stats.warnings.append(f"{path}: {result.parse_error}")
                timings["parse_and_store"] = time.perf_counter() - t0
                t0 = time.perf_counter()
                config_change = any(Path(p).name in {"tsconfig.json", "jsconfig.json", "Cargo.toml", "go.mod"}
                                    for p in changed | removed)
                scope = set(projection) if not stored or config_change or added or removed else affected_files(
                    changed=changed, removed=removed, store=store, old_function_names=old_names,
                    pre_importers=importers, added=added, repo_root=root)
                rebuild_web = web_changes or config_change or any(
                    p in changed and entries[p].language == "python" or p in removed and stored[p].language == "python"
                    for p in changed | removed
                )
                stats.files_resolved = resolve_scope(
                    store, sorted(scope), repo_root=root, rebuild_web=rebuild_web
                ).files_resolved
                timings["resolve"] = time.perf_counter() - t0
                if mine_cochange and base:
                    store.replace_cochange_edges(
                        run_mine_cochange(root, base, set(projection), include_base=not base_commit)
                    )
                else:
                    store.replace_cochange_edges([])
                store.set_meta("cochange_base_commit", base_commit or "")
                store.set_meta("cochange_head_seen", head or "")
                merkle = compute_merkle(list(entries.values()))
                store.save_merkle(merkle)
                store.set_meta("root_hash", merkle[""][1])
                store.set_meta("repo_root", str(root))
                store.set_meta("config_version", CONFIG_VERSION)
                store.set_meta("analysis_configuration", config)
                store.set_meta("snapshot", snapshot)
                if providers:
                    t0 = time.perf_counter()
                    refresh_providers(store, snapshot, providers, prev_snapshot)
                    timings["provider"] = time.perf_counter() - t0
                store.set_meta("indexed_at", datetime.now(timezone.utc).isoformat())
            t0 = time.perf_counter()
            if manifest_id(root, config, history, discover(root, target_db)) != snapshot or (
                    head and current_head(root) != head):
                raise StageError("publish", "working tree changed during indexing; retry")
            timings["verify_worktree"] = time.perf_counter() - t0
            stats.syntax_errors, stats.canonical_call_sites, stats.analysis_limitations = store._conn.execute(
                "SELECT coalesce(sum(t.errors),0),coalesce(sum(t.calls),0),coalesce(sum(t.diagnostic IS NOT NULL),0) FROM inventory i JOIN syntax_trees t USING(digest,language) "
                "WHERE i.snapshot=? AND t.configuration=?", (snapshot, config)).fetchone()
            outcomes = dict(store._conn.execute("SELECT outcome,count(*) FROM raw_calls GROUP BY outcome"))
            structural_only = stats.canonical_call_sites - sum(outcomes.values())
            if structural_only < 0:
                raise StageError("publish", "more raw calls than canonical syntax sites")
            if structural_only:
                outcomes["unresolved"] = outcomes.get("unresolved",0) + structural_only
            stats.canonical_call_outcomes = outcomes
            _populate_summary(store, stats)
            stats.timings = {**timings, "total": time.perf_counter() - t_total}
            return stats
    except sqlite3.Error as exc:
        raise StageError("database", str(exc)) from exc
    finally:
        store.close()
