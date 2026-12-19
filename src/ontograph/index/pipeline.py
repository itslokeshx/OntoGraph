"""Atomic 18-step indexing pipeline orchestrating inventory, CAS, parsing, resolution, and OGCSR."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from ontograph.config import (
    SCHEMA_VERSION,
    IndexPolicy,
    default_workspace_cache_dir,
    workspace_id_for,
)
from ontograph.extractors import ExtractionResult, parse
from ontograph.graph.compiler import compile_ogcsr_generation
from ontograph.graph.models import GraphEdge, GraphNode, ReferenceSite
from ontograph.graph.ontology import NodeKind
from ontograph.index.git_cochange import CoChangeAnalysis, mine_git_cochange
from ontograph.index.incremental import (
    ChangeKind,
    classify_changes,
    deserialize_extraction,
    serialize_extraction,
)
from ontograph.index.inventory import (
    InventoryEntry,
    InventoryStatus,
    ParseStatus,
    discover_inventory,
)
from ontograph.index.languages import DEFAULT_REGISTRY, LanguageRegistry
from ontograph.resolve.calls import resolve_all_calls
from ontograph.resolve.data import resolve_data_access
from ontograph.resolve.imports import resolve_all_imports
from ontograph.resolve.receivers import build_inheritance_edges
from ontograph.resolve.routes import resolve_web_relationships
from ontograph.resolve.symbols import build_symbol_table
from ontograph.snapshots import WriterLock, recover_and_cleanup_orphans
from ontograph.storage.database import open_database, write_transaction
from ontograph.storage.fts import delete_fts_document, upsert_fts_document
from ontograph.storage.migrations import backup_and_reinitialize
from ontograph.storage.source_store import SourceStore
from ontograph.workspace import WorkspaceJail, ensure_private_dir


@dataclass(frozen=True)
class SyncOptions:
    """Options controlling an indexing / synchronization invocation."""

    policy: IndexPolicy = field(default_factory=IndexPolicy)
    force: bool = False
    verify_hashes: bool = False
    base_commit: str | None = None
    cache_dir: Path | None = None
    blocking_lock: bool = True
    synchronous: str = "NORMAL"


@dataclass(frozen=True)
class SyncReport:
    """Separates work performed during this invocation from active index totals."""

    workspace_root: Path
    cache_dir: Path
    generation: int
    snapshot_id: str
    noop: bool
    discovered_entries: int
    indexed_files: int
    partial_files: int
    failed_files: int
    excluded_entries: int
    parsed_this_run: int
    reused_this_run: int
    parse_failures: int
    packages_count: int
    symbols_count: int
    routes_count: int
    data_entities_count: int
    unresolved_nodes_count: int
    raw_refs_count: int
    distinct_canonical_edges: int
    directional_graph_edges: int
    ref_counts_by_tier: dict[str, int]
    language_breakdown: dict[str, int]
    changes_summary: dict[str, int]
    stage_timings_ms: dict[str, float]
    orphan_recovery_actions: list[str]
    cochange_boundary: str | None = None
    shallow_clone: bool = False


def _now_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


def _parse_single_file(
    path: str,
    raw_bytes: bytes,
    lang: str,
    registry: LanguageRegistry,
) -> ExtractionResult:
    try:
        return parse(raw_bytes, lang, path, registry=registry)
    except Exception:
        return ExtractionResult(
            path=path,
            language=lang,
            parse_status=ParseStatus.FAILED,
            has_syntax_errors=True,
        )


def _sync_fault(hook: Callable[[str], None] | None, point: str) -> None:
    if hook is not None:
        hook(point)


def sync_workspace(
    workspace: str | Path,
    options: SyncOptions | None = None,
    *,
    registry: LanguageRegistry = DEFAULT_REGISTRY,
    _fault_hook: Callable[[str], None] | None = None,
) -> SyncReport:
    """Execute the atomic single-writer 18-step indexing/sync pipeline."""
    opts = options or SyncOptions()
    pol = opts.policy
    t_start = time.perf_counter()
    timings: dict[str, float] = {}

    jail = WorkspaceJail(workspace)
    ws_id = workspace_id_for(jail.root)
    cdir = ensure_private_dir(opts.cache_dir or default_workspace_cache_dir(jail.root))
    db_path = cdir / "index.db"

    with WriterLock(cdir, blocking=opts.blocking_lock):
        if opts.force and db_path.exists():
            backup_and_reinitialize(db_path)

        conn = open_database(db_path, synchronous=opts.synchronous)
        try:
            # Step 2: Recover/cleanup orphans and determine last committed generation
            recovery_actions = recover_and_cleanup_orphans(cdir, conn)
            if any(a.startswith("corrupt_active_gen:") for a in recovery_actions):
                # Re-sync cleanly if active generation was corrupted on disk
                force_rebuild = True
            else:
                force_rebuild = opts.force

            ws_row = conn.execute(
                "SELECT ready_gen FROM workspaces WHERE canonical_root = ?",
                (str(jail.root),),
            ).fetchone()
            last_ready_gen = int(ws_row[0]) if ws_row else 0

            prev_policy_fp: str | None = None
            prev_base_commit: str | None = None
            if last_ready_gen > 0:
                g_row = conn.execute(
                    "SELECT policy_fingerprint, base_commit FROM generations WHERE gen = ?",
                    (last_ready_gen,),
                ).fetchone()
                if g_row is not None:
                    prev_policy_fp = str(g_row[0]) if g_row[0] is not None else None
                    prev_base_commit = str(g_row[1]) if g_row[1] is not None else None

            # Step 3: Discovery & SHA-256 inventory (mtime+size hints unless verify_hashes/force)
            known_hints: dict[str, tuple[int, int, str, str, bool, str]] | None = None
            if not opts.verify_hashes and not force_rebuild and last_ready_gen > 0:
                known_hints = {
                    str(r[0]): (
                        int(r[1]),
                        int(r[2]),
                        str(r[3]),
                        str(r[4]),
                        bool(r[5]),
                        str(r[6]),
                    )
                    for r in conn.execute(
                        "SELECT path, size, mtime_ns, sha256, encoding, encoding_reliable, "
                        "line_ending FROM files"
                    ).fetchall()
                }
            t0 = time.perf_counter()
            inv = discover_inventory(
                jail,
                policy=pol,
                registry=registry,
                cache_dir=cdir,
                known_hints=known_hints,
            )
            timings["discovery_and_hash"] = (time.perf_counter() - t0) * 1000.0

            changes, has_changes = classify_changes(
                inv,
                conn,
                prev_policy_fp=prev_policy_fp,
                prev_base_commit=prev_base_commit,
                new_base_commit=opts.base_commit,
                force=force_rebuild,
            )

            # Verify CAS blobs exist if --verify-hashes or recovery asked
            cas = SourceStore(cdir / "cas")
            if opts.verify_hashes and last_ready_gen > 0 and not has_changes:
                for entry in inv.entries:
                    if entry.sha256 and entry.status in (
                        InventoryStatus.INDEXED,
                        InventoryStatus.PARTIAL,
                    ):
                        if not cas.exists(entry.sha256):
                            has_changes = True
                            break
                        cas.recover_bytes(entry.sha256)

            if not has_changes and last_ready_gen > 0:
                timings["total"] = (time.perf_counter() - t_start) * 1000.0
                return _build_report_from_db(
                    conn=conn,
                    workspace_root=jail.root,
                    cache_dir=cdir,
                    generation=last_ready_gen,
                    noop=True,
                    parsed_this_run=0,
                    reused_this_run=sum(
                        1 for k in changes.values() if k == ChangeKind.UNCHANGED
                    ),
                    changes=changes,
                    timings=timings,
                    recovery_actions=recovery_actions,
                )

            _sync_fault(_fault_hook, "before_source_blobs")

            # Step 4-5: Prepare & durably publish changed source blobs in CAS
            t0 = time.perf_counter()
            eligible_entries: dict[str, InventoryEntry] = {
                e.path: e
                for e in inv.entries
                if e.status in (InventoryStatus.INDEXED, InventoryStatus.PARTIAL)
                and e.sha256 is not None
            }
            wrote_cas = False
            for path, entry in eligible_entries.items():
                if (
                    not force_rebuild
                    and not opts.verify_hashes
                    and changes.get(path) == ChangeKind.UNCHANGED
                    and entry.sha256 is not None
                    and cas.exists(entry.sha256)
                ):
                    continue
                if path not in inv.contents:
                    # Hint skipped read earlier; read safely now if blob wasn't cached
                    safe = jail.safe_open_read(
                        path, max_bytes=pol.max_file_bytes, retries=pol.read_retries
                    )
                    cas.put_bytes(safe.data, expected_sha256=entry.sha256, fsync_each=False)
                else:
                    raw_bytes, _obs = inv.contents[path]
                    cas.put_bytes(raw_bytes, expected_sha256=entry.sha256, fsync_each=False)
                wrote_cas = True
            if wrote_cas:
                cas.flush_storage()
            timings["source_cas"] = (time.perf_counter() - t0) * 1000.0

            _sync_fault(_fault_hook, "before_parse")

            # Step 6b: Parse changed files or reuse cached ExtractionResult
            t0 = time.perf_counter()
            extractions: dict[str, ExtractionResult] = {}
            new_cache_rows: list[tuple[str, str, str, str, bytes]] = []
            parsed_count = 0
            reused_count = 0

            cached_rows: dict[tuple[str, str, str, str], bytes] = {}
            for r in conn.execute(
                "SELECT path, sha256, language, parser_version, payload FROM extraction_cache"
            ).fetchall():
                cached_rows[(str(r[0]), str(r[1]), str(r[2]), str(r[3]))] = bytes(r[4])

            for path in sorted(eligible_entries):
                entry = eligible_entries[path]
                lang = entry.language or "text"
                spec = registry.get(lang)
                pver = spec.parser_version if spec else "builtin"
                assert entry.sha256 is not None
                ckey = (path, entry.sha256, lang, pver)
                if not force_rebuild and ckey in cached_rows:
                    extractions[path] = deserialize_extraction(cached_rows[ckey])
                    reused_count += 1
                else:
                    if path in inv.contents:
                        raw_bytes, _obs = inv.contents[path]
                    else:
                        raw_bytes = cas.recover_bytes(entry.sha256)
                    ext = _parse_single_file(path, raw_bytes, lang, registry)
                    extractions[path] = ext
                    new_cache_rows.append(
                        (path, entry.sha256, lang, pver, serialize_extraction(ext))
                    )
                    parsed_count += 1
            timings["parse_and_extract"] = (time.perf_counter() - t0) * 1000.0

            _sync_fault(_fault_hook, "before_resolve")

            # Step 9: Resolve symbols, imports, inheritance, calls, UI/HTTP, data, and co-change
            max_gen_row = conn.execute("SELECT COALESCE(MAX(gen), 0) FROM generations").fetchone()
            next_gen = max(last_ready_gen, int(max_gen_row[0]) if max_gen_row else 0) + 1
            file_hashes = {p: str(e.sha256) for p, e in eligible_entries.items()}

            # Ensure package/tsconfig/json config bytes are available even on mtime-hint fast paths
            resolve_contents: dict[str, tuple[bytes, object]] = dict(inv.contents)
            cfg_names = ("package.json", "tsconfig.json", "jsconfig.json", "pyproject.toml")
            for path, entry in eligible_entries.items():
                if path not in resolve_contents and entry.sha256 is not None:
                    fname = path.rsplit("/", 1)[-1]
                    if fname in cfg_names:
                        resolve_contents[path] = (cas.recover_bytes(entry.sha256), None)

            t0 = time.perf_counter()
            table = build_symbol_table(extractions, resolve_contents, file_hashes, next_gen)
            imp_res = resolve_all_imports(table, resolve_contents, file_hashes, next_gen)
            inh_edges, supers_map = build_inheritance_edges(table, imp_res, file_hashes, next_gen)
            call_res = resolve_all_calls(table, imp_res, supers_map, file_hashes, next_gen)
            web_res = resolve_web_relationships(table, imp_res, file_hashes, next_gen)
            data_res = resolve_data_access(table, file_hashes, next_gen)
            timings["resolve"] = (time.perf_counter() - t0) * 1000.0

            t0 = time.perf_counter()
            cochange = CoChangeAnalysis([], inv.git_repo, False, None, 0, 0)
            if pol.cochange_enabled:
                cochange = mine_git_cochange(
                    jail.root,
                    set(eligible_entries),
                    base_commit=opts.base_commit,
                    max_files_per_commit=pol.cochange_max_files_per_commit,
                    min_cooccurrence=pol.cochange_min_cooccurrence,
                    top_partners=pol.cochange_top_partners,
                    generation=next_gen,
                )
            timings["cochange"] = (time.perf_counter() - t0) * 1000.0

            all_nodes: dict[str, GraphNode] = {}
            all_nodes.update(table.nodes)
            all_nodes.update(imp_res.unresolved_nodes)
            all_nodes.update(call_res.unresolved_nodes)
            all_nodes.update(web_res.route_nodes)
            all_nodes.update(data_res.data_nodes)

            all_edges: list[GraphEdge] = (
                table.contains_edges
                + imp_res.edges
                + inh_edges
                + call_res.edges
                + web_res.edges
                + data_res.edges
                + cochange.edges
            )
            all_refs: list[ReferenceSite] = imp_res.refs + call_res.refs + web_res.refs

            # Adjust inventory statuses when Level A parse failed/partial
            final_inventory: list[InventoryEntry] = []
            for entry in inv.entries:
                if entry.path in extractions:
                    ext = extractions[entry.path]
                    pstat = ext.parse_status
                    istat = (
                        InventoryStatus.PARTIAL
                        if pstat in (ParseStatus.PARTIAL, ParseStatus.FAILED)
                        and entry.status == InventoryStatus.INDEXED
                        else entry.status
                    )
                    final_inventory.append(
                        InventoryEntry(
                            path=entry.path,
                            entry_kind=entry.entry_kind,
                            status=istat,
                            reason="parse_error" if pstat == ParseStatus.FAILED else entry.reason,
                            language=entry.language,
                            support_level=entry.support_level,
                            size=entry.size,
                            mtime_ns=entry.mtime_ns,
                            sha256=entry.sha256,
                            parse_status=pstat,
                            git_tracked=entry.git_tracked,
                            is_binary=entry.is_binary,
                            encoding=entry.encoding,
                            encoding_reliable=entry.encoding_reliable,
                            line_ending=entry.line_ending,
                        )
                    )
                else:
                    final_inventory.append(entry)

            _sync_fault(_fault_hook, "before_db_transaction")

            # Steps 6–16: Stage in SQLite write transaction, compile OGCSR, then commit
            t0_db = time.perf_counter()
            graph_dir = cdir / f"graph_gen_{next_gen}"
            manifest_sha = ""
            with write_transaction(conn):
                conn.execute(
                    "INSERT INTO workspaces(workspace_id, canonical_root, "
                    "schema_version, ready_gen, updated_at) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(workspace_id) DO UPDATE SET "
                    "schema_version = excluded.schema_version, "
                    "updated_at = excluded.updated_at",
                    (ws_id, str(jail.root), SCHEMA_VERSION, last_ready_gen, _now_iso()),
                )
                conn.execute(
                    "INSERT INTO generations(gen, workspace_id, parent_gen, state, "
                    "graph_dir, manifest_sha256, policy_fingerprint, base_commit, created_at) "
                    "VALUES (?, ?, ?, 'STAGING', ?, '', ?, ?, ?) "
                    "ON CONFLICT(gen) DO UPDATE SET "
                    "parent_gen = excluded.parent_gen, state = 'STAGING', "
                    "graph_dir = excluded.graph_dir, manifest_sha256 = '', "
                    "policy_fingerprint = excluded.policy_fingerprint, "
                    "base_commit = excluded.base_commit, created_at = excluded.created_at",
                    (
                        next_gen,
                        ws_id,
                        last_ready_gen,
                        str(graph_dir),
                        inv.policy_fingerprint,
                        opts.base_commit,
                        _now_iso(),
                    ),
                )

                # Cache newly parsed ExtractionResults
                if new_cache_rows:
                    conn.executemany(
                        "INSERT OR REPLACE INTO extraction_cache"
                        "(path, sha256, language, parser_version, payload) VALUES (?, ?, ?, ?, ?)",
                        new_cache_rows,
                    )

                # Replace inventory snapshot
                conn.execute("DELETE FROM inventory")
                conn.executemany(
                    "INSERT INTO inventory(path, entry_kind, status, reason, language, "
                    "support_level, size, mtime_ns, sha256, parse_status, git_tracked, is_binary, "
                    "encoding, encoding_reliable, line_ending, generation, policy_version) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            e.path,
                            str(e.entry_kind),
                            str(e.status),
                            e.reason,
                            e.language,
                            e.support_level,
                            e.size,
                            e.mtime_ns,
                            e.sha256,
                            str(e.parse_status),
                            int(e.git_tracked),
                            int(e.is_binary),
                            e.encoding,
                            int(e.encoding_reliable),
                            e.line_ending,
                            next_gen,
                            pol.policy_version,
                        )
                        for e in final_inventory
                    ],
                )

                # Sync files + CAS metadata + FTS5 incrementally
                existing_file_rows: dict[str, tuple[int, str]] = {
                    str(r[1]): (int(r[0]), str(r[2]))
                    for r in conn.execute("SELECT file_id, path, sha256 FROM files").fetchall()
                }
                for old_path, (fid, _old_sha) in existing_file_rows.items():
                    if old_path not in eligible_entries:
                        delete_fts_document(conn, fid)
                        conn.execute("DELETE FROM files WHERE file_id = ?", (fid,))

                file_id_map: dict[str, int] = {}
                for path in sorted(eligible_entries):
                    entry = eligible_entries[path]
                    ext = extractions[path]
                    assert entry.sha256 is not None
                    pstat_str = str(ext.parse_status)
                    comp_path = cas.blob_path(entry.sha256)
                    comp_size = comp_path.stat().st_size if comp_path.is_file() else entry.size
                    conn.execute(
                        "INSERT OR IGNORE INTO source_blobs(sha256, size, compressed_size, "
                        "encoding, encoding_reliable, line_ending, bom, ref_count, created_gen) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)",
                        (
                            entry.sha256,
                            entry.size,
                            comp_size,
                            entry.encoding or "utf-8",
                            int(entry.encoding_reliable),
                            entry.line_ending or "none",
                            None,
                            next_gen,
                        ),
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO generation_sources(gen, path, sha256) "
                        "VALUES (?, ?, ?)",
                        (next_gen, path, entry.sha256),
                    )

                    if path in existing_file_rows:
                        fid, old_sha = existing_file_rows[path]
                        conn.execute(
                            "UPDATE files SET language=?, sha256=?, size=?, mtime_ns=?, "
                            "parse_status=?, generation=?, encoding=?, encoding_reliable=?, "
                            "line_ending=? WHERE file_id=?",
                            (
                                entry.language or "text",
                                entry.sha256,
                                entry.size,
                                entry.mtime_ns,
                                pstat_str,
                                next_gen,
                                entry.encoding or "utf-8",
                                int(entry.encoding_reliable),
                                entry.line_ending or "none",
                                fid,
                            ),
                        )
                        file_id_map[path] = fid
                        if old_sha != entry.sha256 or force_rebuild:
                            if path in inv.contents:
                                raw_bytes, obs = inv.contents[path]
                                body_txt = (
                                    obs.text
                                    if obs.text is not None
                                    else raw_bytes.decode("utf-8", "replace")
                                )
                            else:
                                body_txt = cas.recover_bytes(entry.sha256).decode(
                                    "utf-8", "replace"
                                )
                            upsert_fts_document(
                                conn, fid, path, ext.identifiers_text, ext.literals_text, body_txt
                            )
                    else:
                        conn.execute(
                            "INSERT INTO files(path, language, sha256, size, mtime_ns, "
                            "parse_status, generation, encoding, encoding_reliable, line_ending) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                path,
                                entry.language or "text",
                                entry.sha256,
                                entry.size,
                                entry.mtime_ns,
                                pstat_str,
                                next_gen,
                                entry.encoding or "utf-8",
                                int(entry.encoding_reliable),
                                entry.line_ending or "none",
                            ),
                        )
                        fid = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
                        file_id_map[path] = fid
                        if path in inv.contents:
                            raw_bytes, obs = inv.contents[path]
                            body_txt = (
                                obs.text
                                if obs.text is not None
                                else raw_bytes.decode("utf-8", "replace")
                            )
                        else:
                            body_txt = cas.recover_bytes(entry.sha256).decode("utf-8", "replace")
                        upsert_fts_document(
                            conn, fid, path, ext.identifiers_text, ext.literals_text, body_txt
                        )

                # Refresh canonical graph nodes, refs, and edges cleanly
                conn.execute("DELETE FROM edges")
                conn.execute("DELETE FROM refs")
                conn.execute("DELETE FROM nodes")

                sorted_nodes = sorted(
                    all_nodes.values(), key=lambda nd: (int(nd.kind), nd.symbol_key)
                )
                conn.executemany(
                    "INSERT INTO nodes(symbol_key, file_id, file_path, kind, subtype, "
                    "qualname, short_name, signature, byte_start, byte_end, line_start, "
                    "line_end, metadata_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            nd.symbol_key,
                            file_id_map.get(nd.file_path) if nd.file_path else None,
                            nd.file_path,
                            int(nd.kind),
                            nd.subtype,
                            nd.qualname,
                            nd.short_name,
                            nd.signature,
                            nd.byte_start,
                            nd.byte_end,
                            nd.line_start,
                            nd.line_end,
                            json.dumps(nd.metadata, sort_keys=True),
                        )
                        for nd in sorted_nodes
                    ],
                )
                node_key_to_id: dict[str, int] = {
                    str(r[1]): int(r[0])
                    for r in conn.execute("SELECT node_id, symbol_key FROM nodes").fetchall()
                }

                # Deduplicate refs by ref_key and insert
                dedup_refs: dict[str, ReferenceSite] = {r.ref_key: r for r in all_refs}
                conn.executemany(
                    "INSERT INTO refs(ref_key, owner_node_id, owner_key, source_file_id, "
                    "source_file, raw_name, kind, byte_start, byte_end, line_start, line_end, "
                    "receiver_expr, arity, resolution_status, target_node_id, target_key, "
                    "confidence, provenance, evidence_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            rf.ref_key,
                            node_key_to_id.get(rf.owner_key),
                            rf.owner_key,
                            file_id_map[rf.source_file],
                            rf.source_file,
                            rf.raw_name,
                            rf.kind,
                            rf.byte_start,
                            rf.byte_end,
                            rf.line_start,
                            rf.line_end,
                            rf.receiver_expr,
                            rf.arity,
                            str(rf.resolution_status),
                            node_key_to_id.get(rf.target_key) if rf.target_key else None,
                            rf.target_key,
                            rf.confidence,
                            rf.provenance,
                            json.dumps(rf.evidence, sort_keys=True),
                        )
                        for rf in dedup_refs.values()
                        if rf.source_file in file_id_map
                    ],
                )

                # Deduplicate canonical edges and insert
                dedup_edges: dict[str, GraphEdge] = {}
                for ed in all_edges:
                    if ed.src_key not in node_key_to_id or ed.dst_key not in node_key_to_id:
                        continue
                    prev = dedup_edges.get(ed.edge_key)
                    if prev is None or ed.confidence > prev.confidence:
                        dedup_edges[ed.edge_key] = ed

                conn.executemany(
                    "INSERT INTO edges(edge_key, src_id, dst_id, family, subtype, confidence, "
                    "provenance, resolution_tier, trusted, source_file, byte_start, byte_end, "
                    "line_start, line_end, source_sha256, generation, metadata_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            ed.edge_key,
                            node_key_to_id[ed.src_key],
                            node_key_to_id[ed.dst_key],
                            int(ed.family),
                            ed.subtype,
                            ed.confidence,
                            ed.provenance,
                            str(ed.resolution_tier),
                            int(ed.trusted),
                            ed.source_file,
                            ed.byte_start,
                            ed.byte_end,
                            ed.line_start,
                            ed.line_end,
                            ed.source_sha256,
                            next_gen,
                            json.dumps(ed.metadata, sort_keys=True),
                        )
                        for ed in dedup_edges.values()
                    ],
                )

                timings["sqlite_stage"] = (time.perf_counter() - t0_db) * 1000.0
                _sync_fault(_fault_hook, "before_graph_compile")

                # Steps 10–14: Compile & validate OGCSR v1 binary generation before SQL commit
                t0_g = time.perf_counter()
                manifest = compile_ogcsr_generation(
                    conn,
                    graph_dir,
                    generation=next_gen,
                    build_config_id=inv.policy_fingerprint,
                )
                manifest_sha = str(manifest["manifest_sha256"])
                timings["graph_compile"] = (time.perf_counter() - t0_g) * 1000.0

                _sync_fault(_fault_hook, "after_graph_publish_before_sql_commit")

                # Step 15–16: Flip ready_gen and mark generation READY, then commit
                conn.execute(
                    "UPDATE generations SET state = 'READY', manifest_sha256 = ? WHERE gen = ?",
                    (manifest_sha, next_gen),
                )
                conn.execute(
                    "UPDATE workspaces SET ready_gen = ?, updated_at = ? WHERE workspace_id = ?",
                    (next_gen, _now_iso(), ws_id),
                )

            _sync_fault(_fault_hook, "after_sql_commit")

            # Step 18: Clean up prior unleased graph generations & old unreferenced CAS blobs
            gc_actions = recover_and_cleanup_orphans(cdir, conn)
            recovery_actions.extend(gc_actions)

            # Retain only source hashes still referenced by active generation or leased generations
            retained_hashes: set[str] = {
                str(r[0])
                for r in conn.execute(
                    "SELECT DISTINCT sha256 FROM generation_sources WHERE gen = ?", (next_gen,)
                ).fetchall()
            }
            for item in cdir.iterdir():
                if item.name.startswith("graph_gen_") and item.is_dir():
                    with contextlib.suppress(ValueError):
                        g = int(item.name.removeprefix("graph_gen_"))
                        for r in conn.execute(
                            "SELECT DISTINCT sha256 FROM generation_sources WHERE gen = ?", (g,)
                        ).fetchall():
                            retained_hashes.add(str(r[0]))
            cas.gc_unreferenced(retained_hashes)

            timings["total"] = (time.perf_counter() - t_start) * 1000.0
            with contextlib.suppress(sqlite3.Error):
                conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
            return _build_report_from_db(
                conn=conn,
                workspace_root=jail.root,
                cache_dir=cdir,
                generation=next_gen,
                noop=False,
                parsed_this_run=parsed_count,
                reused_this_run=reused_count,
                changes=changes,
                timings=timings,
                recovery_actions=recovery_actions,
                cochange_boundary=cochange.history_boundary,
                shallow_clone=cochange.shallow_clone,
            )
        finally:
            conn.close()


def _build_report_from_db(
    *,
    conn: sqlite3.Connection,
    workspace_root: Path,
    cache_dir: Path,
    generation: int,
    noop: bool,
    parsed_this_run: int,
    reused_this_run: int,
    changes: dict[str, ChangeKind],
    timings: dict[str, float],
    recovery_actions: list[str],
    cochange_boundary: str | None = None,
    shallow_clone: bool = False,
) -> SyncReport:
    inv_counts = Counter(
        str(r[0]) for r in conn.execute("SELECT status FROM inventory").fetchall()
    )
    lang_counts = Counter(
        str(r[0]) for r in conn.execute("SELECT language FROM files").fetchall()
    )
    parse_fail_count = int(
        conn.execute(
            "SELECT COUNT(*) FROM inventory WHERE parse_status = ?",
            (str(ParseStatus.FAILED),),
        ).fetchone()[0]
    )
    node_counts = Counter(
        int(r[0]) for r in conn.execute("SELECT kind FROM nodes").fetchall()
    )
    ref_counts = Counter(
        str(r[0]) for r in conn.execute("SELECT resolution_status FROM refs").fetchall()
    )
    trusted_edges = int(
        conn.execute("SELECT COUNT(*) FROM edges WHERE trusted = 1").fetchone()[0]
    )
    g_row = conn.execute(
        "SELECT manifest_sha256 FROM generations WHERE gen = ?", (generation,)
    ).fetchone()
    msha = str(g_row[0]) if g_row and g_row[0] else ""
    snap_id = f"gen:{generation}:{msha[:12]}"

    change_counts = Counter(str(k) for k in changes.values())
    return SyncReport(
        workspace_root=workspace_root,
        cache_dir=cache_dir,
        generation=generation,
        snapshot_id=snap_id,
        noop=noop,
        discovered_entries=sum(inv_counts.values()),
        indexed_files=inv_counts.get(str(InventoryStatus.INDEXED), 0),
        partial_files=inv_counts.get(str(InventoryStatus.PARTIAL), 0),
        failed_files=inv_counts.get(str(InventoryStatus.FAILED), 0),
        excluded_entries=inv_counts.get(str(InventoryStatus.EXCLUDED), 0),
        parsed_this_run=parsed_this_run,
        reused_this_run=reused_this_run,
        parse_failures=parse_fail_count,
        packages_count=node_counts.get(int(NodeKind.PACKAGE), 0),
        symbols_count=node_counts.get(int(NodeKind.SYMBOL), 0),
        routes_count=node_counts.get(int(NodeKind.ROUTE), 0),
        data_entities_count=node_counts.get(int(NodeKind.DATA_ENTITY), 0),
        unresolved_nodes_count=node_counts.get(int(NodeKind.UNRESOLVED), 0),
        raw_refs_count=sum(ref_counts.values()),
        distinct_canonical_edges=trusted_edges,
        directional_graph_edges=2 * trusted_edges,
        ref_counts_by_tier=dict(sorted(ref_counts.items())),
        language_breakdown=dict(sorted(lang_counts.items())),
        changes_summary=dict(sorted(change_counts.items())),
        stage_timings_ms={k: round(v, 2) for k, v in timings.items()},
        orphan_recovery_actions=recovery_actions,
        cochange_boundary=cochange_boundary,
        shallow_clone=shallow_clone,
    )
