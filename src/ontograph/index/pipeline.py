"""Atomic 18-step indexing pipeline orchestrating inventory, CAS, parsing, resolution, and OGCSR."""

from __future__ import annotations

import contextlib
import gc
import json
import multiprocessing
import multiprocessing.context
import os
import posixpath
import sqlite3
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ontograph.config import (
    SCHEMA_VERSION,
    IndexPolicy,
    default_workspace_cache_dir,
    workspace_id_for,
)
from ontograph.errors import IndexCancelledError, StorageSpaceError, WorkspaceSecurityError
from ontograph.extractors import ExtractionResult, parse
from ontograph.extractors.base import ExtractedCall
from ontograph.graph.compiler import compile_ogcsr_generation, reuse_ogcsr_generation
from ontograph.graph.models import GraphEdge, GraphNode, ReferenceSite
from ontograph.graph.ontology import NodeKind, RelationFamily
from ontograph.index.delta import (
    ChangePlan,
    FileSurface,
    _nearest_dir_from_set,
    _reconcile_table_rows,
    collect_file_lookup_deps,
    compute_file_surface,
    gather_context_paths_for_delta,
    load_cached_extractions_for_paths,
    make_staged_external_routes_lookup,
    make_staged_short_name_lookup,
    plan_and_expand_closure,
)
from ontograph.index.git_cochange import CoChangeAnalysis, mine_git_cochange
from ontograph.index.incremental import (
    ChangeKind,
    classify_changes,
    encode_slim_json,
    extract_calls_from_blob,
    extract_fts_texts_from_blob,
    is_config_affecting_path,
    serialize_extraction,
    should_persist_ref_tier,
    table_col_is_nullable,
)
from ontograph.index.inventory import (
    InventoryEntry,
    InventoryStatus,
    ParseStatus,
    discover_inventory,
    is_minified_content,
    is_path_excluded_for_delta,
)
from ontograph.index.languages import DEFAULT_REGISTRY, LanguageRegistry
from ontograph.resolve.calls import (
    CallResolutionResult,
    iter_resolved_call_batches,
    resolve_all_calls,
)
from ontograph.resolve.data import resolve_data_access
from ontograph.resolve.imports import resolve_all_imports
from ontograph.resolve.receivers import build_inheritance_edges
from ontograph.resolve.routes import resolve_web_relationships
from ontograph.resolve.scip import (
    ScipImportResult,
    discover_local_scip_artifact,
    import_scip_artifact,
    persist_scip_evidence,
)
from ontograph.resolve.symbols import SymbolTable, build_symbol_table
from ontograph.snapshots import WriterLock, recover_and_cleanup_orphans
from ontograph.storage.database import open_database, write_transaction
from ontograph.storage.fts import (
    bulk_insert_fts_documents,
    delete_fts_document,
    is_pure_data_fts_excluded,
    upsert_fts_document,
)
from ontograph.storage.migrations import backup_and_reinitialize
from ontograph.storage.quotas import check_free_disk_space, enforce_cache_quotas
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
    staged_publication: bool = False
    abort_on_stale_enrichment: bool = False
    dirty_paths: tuple[str, ...] | None = None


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
    work_counts: dict[str, int] = field(default_factory=dict)
    change_plan: dict[str, Any] | None = None
    freshness: str = "verified"
    dirty_count: int = 0
    lexical_ready: bool = True
    structural_ready: bool = True
    source_scope: str = "saved_files"
    skipped_stages: list[str] = field(default_factory=list)
    degraded_reasons: list[str] = field(default_factory=list)
    stale_rejected: bool = False


_DISCOVERY_CONTENT_BUDGET_BYTES = 32 * 1024 * 1024
_STREAM_LARGE_REPO_THRESHOLD = 1000
_CAS_PACK_BATCH_FILES = 512
_CAS_PACK_BATCH_BYTES = 16 * 1024 * 1024
_SQL_BATCH_ROWS = 10_000
_FTS_BATCH_FILES = 256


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


def _parse_and_serialize_chunk(
    items: list[tuple[str, str, str, str, bytes]],
) -> list[tuple[str, str, str, str, ExtractionResult, bytes]]:
    out: list[tuple[str, str, str, str, ExtractionResult, bytes]] = []
    for path, sha_v, lang, pver, raw_bytes in items:
        ext = _parse_single_file(path, raw_bytes, lang, DEFAULT_REGISTRY)
        out.append((path, sha_v, lang, pver, ext, serialize_extraction(ext)))
    return out


def _detect_available_ram_gb() -> int:
    """Return available system RAM in GiB (safe cross-platform fallback = 8 GiB)."""
    if sys.platform.startswith("linux"):
        try:
            mem_avail_kb: int | None = None
            mem_total_kb: int | None = None
            with open("/proc/meminfo", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if line.startswith("MemAvailable:"):
                        mem_avail_kb = int(line.split()[1])
                        break
                    if line.startswith("MemTotal:"):
                        mem_total_kb = int(line.split()[1])
            kb = mem_avail_kb if mem_avail_kb is not None else mem_total_kb
            if kb and kb > 0:
                return max(1, int(kb // (1024 * 1024)))
        except OSError:
            pass
    elif sys.platform == "win32":
        try:
            import ctypes

            class _MemStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            ms = _MemStatusEx()
            ms.dwLength = ctypes.sizeof(_MemStatusEx)
            if (
                ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))  # type: ignore[attr-defined]
                and ms.ullAvailPhys > 0
            ):
                return max(1, int(ms.ullAvailPhys // (1024**3)))
        except Exception:
            pass
    else:
        try:
            pg = os.sysconf("SC_PAGE_SIZE")
            pages = os.sysconf("SC_PHYS_PAGES")
            if pg > 0 and pages > 0:
                return max(1, int((pg * pages) // (1024**3)))
        except (AttributeError, OSError, ValueError):
            pass
    return 8


def _safe_mp_context() -> multiprocessing.context.BaseContext:
    """Return a fork-safe multiprocessing context (never raw fork in multi-threaded processes)."""
    avail = multiprocessing.get_all_start_methods()
    if "forkserver" in avail:
        return multiprocessing.get_context("forkserver")
    return multiprocessing.get_context("spawn")


def _parse_and_serialize_chunk_strip_fts(
    items: list[tuple[str, str, str, str, bytes]],
) -> list[tuple[str, str, str, str, ExtractionResult, bytes]]:
    out: list[tuple[str, str, str, str, ExtractionResult, bytes]] = []
    for path, sha_v, lang, pver, raw_bytes in items:
        ext = _parse_single_file(path, raw_bytes, lang, DEFAULT_REGISTRY)
        payload = serialize_extraction(ext)
        ext.identifiers_text = ""
        ext.literals_text = ""
        out.append((path, sha_v, lang, pver, ext, payload))
    return out


def _parse_and_serialize_chunk_stream(
    items: list[tuple[str, str, str, str, bytes]],
) -> list[tuple[str, str, str, str, ExtractionResult, bytes]]:
    """Parse, serialize full extraction to compressed bytes, and strip FTS + calls from RAM."""
    out: list[tuple[str, str, str, str, ExtractionResult, bytes]] = []
    for path, sha_v, lang, pver, raw_bytes in items:
        ext = _parse_single_file(path, raw_bytes, lang, DEFAULT_REGISTRY)
        payload = serialize_extraction(ext)
        ext.identifiers_text = ""
        ext.literals_text = ""
        ext.calls.clear()
        out.append((path, sha_v, lang, pver, ext, payload))
    return out


def _load_file_entries_by_paths(
    conn: sqlite3.Connection,
    paths: set[str],
) -> dict[str, InventoryEntry]:
    from ontograph.index.inventory import EntryKind

    out: dict[str, InventoryEntry] = {}
    plist = sorted(paths)
    for i in range(0, len(plist), 400):
        chunk = plist[i : i + 400]
        ph = ",".join("?" for _ in chunk)
        for r in conn.execute(
            f"SELECT path, language, sha256, size, mtime_ns, parse_status, "
            f"encoding, encoding_reliable, line_ending FROM files WHERE path IN ({ph})",
            chunk,
        ).fetchall():
            out[str(r[0])] = InventoryEntry(
                path=str(r[0]),
                entry_kind=EntryKind.FILE,
                status=InventoryStatus.INDEXED,
                language=str(r[1]),
                sha256=str(r[2]),
                size=int(r[3]),
                mtime_ns=int(r[4]),
                parse_status=ParseStatus(str(r[5])),
                encoding=str(r[6]),
                encoding_reliable=bool(r[7]),
                line_ending=str(r[8]),
            )
    return out


def _sync_fault(hook: Callable[[str], None] | None, point: str) -> None:
    if hook is not None:
        hook(point)


def _decode_source_bytes(raw_bytes: bytes, encoding: str | None) -> str:
    enc = encoding or "utf-8"
    try:
        return raw_bytes.decode(enc, "replace")
    except LookupError:
        return raw_bytes.decode("utf-8", "replace")


def _parse_git_porcelain_z(
    raw_st: bytes, max_entries: int = 512
) -> tuple[list[str], list[str], bool]:
    """Parse `git status --porcelain=v1 -z` bytes into (files, untracked_dirs, overflow)."""
    parts_st = raw_st.split(b"\x00")
    dirty: list[str] = []
    untracked_dirs: list[str] = []
    idx_st = 0
    while idx_st < len(parts_st):
        rec = parts_st[idx_st]
        idx_st += 1
        if not rec:
            continue
        if len(rec) < 4:
            return [], [], True
        xy = rec[:2].decode("ascii", "ignore")
        p_rel = rec[3:].decode("utf-8", "surrogateescape").replace("\\", "/")
        if xy == "??" and p_rel.endswith("/"):
            untracked_dirs.append(p_rel.rstrip("/"))
        else:
            dirty.append(p_rel)
        if xy[0] in ("R", "C") and idx_st < len(parts_st):
            p_old = parts_st[idx_st].decode("utf-8", "surrogateescape").replace("\\", "/")
            idx_st += 1
            dirty.append(p_old)
        if len(dirty) > max_entries:
            return [], [], True
    return dirty, untracked_dirs, False


def _collect_git_dirty_snapshot(root: Path) -> tuple[str | None, list[str], bool]:
    """Return (git_head_sha, dirty_paths_up_to_512, overflow) for read-only git repos."""
    if not (root / ".git").exists():
        return None, [], False
    try:
        head_sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=15,
        ).strip()
        raw_st = subprocess.check_output(
            ["git", "status", "--porcelain=v1", "-z", "--untracked-files=normal"],
            cwd=root,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None, [], True
    dirty, untracked_dirs, overflow = _parse_git_porcelain_z(raw_st, max_entries=512)
    if overflow:
        return head_sha, [], True
    if untracked_dirs:
        if len(untracked_dirs) > 32:
            return head_sha, [], True
        try:
            raw_sub = subprocess.check_output(
                [
                    "git",
                    "status",
                    "--porcelain=v1",
                    "-z",
                    "--untracked-files=all",
                    "--",
                    *untracked_dirs,
                ],
                cwd=root,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            return head_sha, [], True
        sub_dirty, _sub_dirs, sub_ov = _parse_git_porcelain_z(raw_sub, max_entries=512)
        if sub_ov:
            return head_sha, [], True
        dirty.extend(sub_dirty)
        if len(dirty) > 512:
            return head_sha, [], True
    return head_sha, sorted(set(dirty)), False


def _escape_like_pattern(raw: str) -> str:
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _extraction_structural_sig(
    ext: ExtractionResult, *, include_spans: bool
) -> tuple[Any, ...]:
    syms: tuple[Any, ...]
    imps: tuple[Any, ...]
    exps: tuple[Any, ...]
    calls: tuple[Any, ...]
    uis: tuple[Any, ...]
    https: tuple[Any, ...]
    datas: tuple[Any, ...]
    if include_spans:
        syms = tuple(
            (
                s.qualname,
                s.short_name,
                s.subtype,
                s.parent_qualname,
                s.signature,
                s.is_exported,
                s.is_static,
                s.is_async,
                s.is_test,
                s.decorators,
                s.superclasses,
                tuple(sorted(s.param_types.items())),
                tuple(sorted(s.local_var_types.items())),
                tuple(sorted(s.destructuring_bindings.items())),
                tuple(sorted(s.var_bindings.items())),
                s.param_names,
                s.is_object_property,
                s.reliability,
                s.byte_start,
                s.byte_end,
                s.line_start,
                s.line_end,
            )
            for s in ext.symbols
        )
        imps = tuple(
            (
                i.scope_qualname,
                i.module_specifier,
                i.imported_names,
                i.is_reexport,
                i.is_require,
                i.relative_level,
                i.byte_start,
                i.byte_end,
                i.line_start,
                i.line_end,
            )
            for i in ext.imports
        )
        exps = tuple(
            (
                e.exported_name,
                e.local_name,
                e.source_specifier,
                e.is_default,
                e.is_star,
                e.byte_start,
                e.byte_end,
                e.line_start,
                e.line_end,
            )
            for e in ext.exports
        )
        calls = tuple(
            (
                c.owner_qualname,
                c.raw_name,
                c.raw_expr,
                c.receiver_expr,
                c.arity,
                c.is_constructor,
                c.reliability,
                c.byte_start,
                c.byte_end,
                c.line_start,
                c.line_end,
            )
            for c in ext.calls
        )
        uis = tuple(
            (
                u.owner_qualname,
                u.fact_kind,
                u.component_name,
                u.handler_expr,
                u.event_name,
                u.byte_start,
                u.byte_end,
                u.line_start,
                u.line_end,
            )
            for u in ext.ui_facts
        )
        https = tuple(
            (
                h.owner_qualname,
                h.fact_kind,
                h.method,
                h.raw_path,
                h.handler_expr,
                h.framework,
                h.router_var,
                h.mount_target,
                h.handler_exprs,
                h.receiver_expr,
                h.receiver_kind,
                h.router_scope,
                h.has_dynamic_leading_segment,
                h.byte_start,
                h.byte_end,
                h.line_start,
                h.line_end,
            )
            for h in ext.http_facts
        )
        datas = tuple(
            (
                d.owner_qualname,
                d.domain,
                d.entity_key,
                d.access_mode,
                d.byte_start,
                d.byte_end,
                d.line_start,
                d.line_end,
            )
            for d in ext.data_facts
        )
    else:
        syms = tuple(
            (
                s.qualname,
                s.short_name,
                s.subtype,
                s.parent_qualname,
                s.signature,
                s.is_exported,
                s.is_static,
                s.is_async,
                s.is_test,
                s.decorators,
                s.superclasses,
                tuple(sorted(s.param_types.items())),
                tuple(sorted(s.local_var_types.items())),
                tuple(sorted(s.destructuring_bindings.items())),
                tuple(sorted(s.var_bindings.items())),
                s.param_names,
                s.is_object_property,
                s.reliability,
            )
            for s in ext.symbols
        )
        imps = tuple(
            (
                i.scope_qualname,
                i.module_specifier,
                i.imported_names,
                i.is_reexport,
                i.is_require,
                i.relative_level,
            )
            for i in ext.imports
        )
        exps = tuple(
            (e.exported_name, e.local_name, e.source_specifier, e.is_default, e.is_star)
            for e in ext.exports
        )
        calls = tuple(
            (
                c.owner_qualname,
                c.raw_name,
                c.raw_expr,
                c.receiver_expr,
                c.arity,
                c.is_constructor,
                c.reliability,
            )
            for c in ext.calls
        )
        uis = tuple(
            (u.owner_qualname, u.fact_kind, u.component_name, u.handler_expr, u.event_name)
            for u in ext.ui_facts
        )
        https = tuple(
            (
                h.owner_qualname,
                h.fact_kind,
                h.method,
                h.raw_path,
                h.handler_expr,
                h.framework,
                h.router_var,
                h.mount_target,
                h.handler_exprs,
                h.receiver_expr,
                h.receiver_kind,
                h.router_scope,
                h.has_dynamic_leading_segment,
            )
            for h in ext.http_facts
        )
        datas = tuple(
            (d.owner_qualname, d.domain, d.entity_key, d.access_mode) for d in ext.data_facts
        )
    return (
        ext.language,
        ext.parse_status,
        ext.has_syntax_errors,
        tuple(sorted(ext.string_constants.items())),
        tuple(sorted(ext.http_client_bindings.items())),
        tuple(sorted(ext.express_bindings.items())),
        tuple(sorted(ext.web_bindings.items())),
        tuple(sorted(ext.compound_exports.items())),
        syms,
        imps,
        exps,
        calls,
        uis,
        https,
        datas,
    )


def _prepare_body_only_fast_path(
    conn: sqlite3.Connection,
    active_affected: set[str],
    newly_parsed: dict[str, ExtractionResult],
    new_surfaces: dict[str, FileSurface],
    eligible_entries: dict[str, InventoryEntry],
    registry: LanguageRegistry,
) -> dict[str, Any] | None:
    """Verify changed files only modified body/comments and prepare SQL-only span updates."""
    from ontograph.index.delta import load_old_surfaces
    from ontograph.index.incremental import deserialize_extraction, is_config_affecting_path
    from ontograph.resolve.symbols import symbol_node_key

    if not active_affected or len(active_affected) > 64:
        return None
    paths_sorted = sorted(active_affected)
    for p in paths_sorted:
        if (
            p not in newly_parsed
            or p not in new_surfaces
            or p not in eligible_entries
            or is_config_affecting_path(p)
        ):
            return None

    old_surfaces = load_old_surfaces(conn, active_affected)
    for p in paths_sorted:
        old_s = old_surfaces.get(p)
        new_s = new_surfaces[p]
        if old_s is None:
            return None
        if (
            old_s.exports_digest != new_s.exports_digest
            or old_s.free_names != new_s.free_names
            or old_s.routes != new_s.routes
            or old_s.data_keys != new_s.data_keys
            or old_s.cfg_dir != new_s.cfg_dir
            or old_s.mount_targets != new_s.mount_targets
        ):
            return None

    ph = ",".join("?" for _ in paths_sorted)
    file_rows = {
        str(r[0]): (int(r[1]), str(r[2]), str(r[3]), str(r[4]))
        for r in conn.execute(
            f"SELECT path, file_id, sha256, language, parse_status "
            f"FROM files WHERE path IN ({ph})",
            paths_sorted,
        ).fetchall()
    }
    if len(file_rows) != len(paths_sorted):
        return None

    old_blobs: dict[str, bytes] = {}
    for r in conn.execute(
        f"SELECT path, sha256, language, parser_version, payload "
        f"FROM extraction_cache WHERE path IN ({ph})",
        paths_sorted,
    ).fetchall():
        rp = str(r[0])
        _fid, old_sha, old_lang, _old_ps = file_rows[rp]
        spec = registry.get(old_lang)
        want_pver = spec.parser_version if spec else "builtin"
        if str(r[1]) == old_sha and str(r[2]) == old_lang and str(r[3]) == want_pver:
            old_blobs[rp] = bytes(r[4])
    if len(old_blobs) != len(paths_sorted):
        return None

    node_span_updates: list[tuple[int, int, int, int, str]] = []
    ref_replacements: dict[str, list[tuple[Any, ...]]] = {}
    edge_span_updates: list[tuple[int, int, int, int, str, int]] = []
    decl_lines_updates: list[tuple[str, str]] = []

    for p in paths_sorted:
        old_ext = deserialize_extraction(old_blobs[p])
        new_ext = newly_parsed[p]
        if _extraction_structural_sig(old_ext, include_spans=False) != _extraction_structural_sig(
            new_ext, include_spans=False
        ):
            return None
        if _extraction_structural_sig(old_ext, include_spans=True) == _extraction_structural_sig(
            new_ext, include_spans=True
        ):
            continue

        # Pure span/line shift inside file p (e.g. comment/whitespace inserted above symbols)
        fid_p = file_rows[p][0]
        unres_hit = conn.execute(
            "SELECT 1 FROM nodes WHERE file_id = ? AND +kind = ? LIMIT 1",
            (fid_p, int(NodeKind.UNRESOLVED)),
        ).fetchone()
        if unres_hit is not None:
            return None

        span_map: dict[tuple[int, int], tuple[int, int, int, int]] = {}
        span_pairs: list[tuple[Any, Any]] = [
            *zip(old_ext.symbols, new_ext.symbols, strict=True),
            *zip(old_ext.imports, new_ext.imports, strict=True),
            *zip(old_ext.calls, new_ext.calls, strict=True),
            *zip(old_ext.ui_facts, new_ext.ui_facts, strict=True),
            *zip(old_ext.http_facts, new_ext.http_facts, strict=True),
            *zip(old_ext.data_facts, new_ext.data_facts, strict=True),
        ]
        for o_it, n_it in span_pairs:
            okey = (int(o_it.byte_start), int(o_it.byte_end))
            nval = (
                int(n_it.byte_start),
                int(n_it.byte_end),
                int(n_it.line_start),
                int(n_it.line_end),
            )
            prev_v = span_map.get(okey)
            if prev_v is not None and prev_v != nval:
                return None
            span_map[okey] = nval

        for sym in new_ext.symbols:
            skey = symbol_node_key(p, sym.qualname, sym.subtype)
            node_span_updates.append(
                (sym.byte_start, sym.byte_end, sym.line_start, sym.line_end, skey)
            )

        existing_refs = conn.execute(
            "SELECT ref_key, owner_node_id, owner_key, source_file_id, source_file, raw_name, "
            "kind, byte_start, byte_end, line_start, line_end, receiver_expr, arity, "
            "resolution_status, target_node_id, target_key, confidence, provenance, evidence_json "
            "FROM refs WHERE source_file_id = ?",
            (fid_p,),
        ).fetchall()
        if existing_refs:
            new_ref_rows: list[tuple[Any, ...]] = []
            seen_rkeys: set[str] = set()
            for rr in existing_refs:
                rk_old = str(rr[0])
                obs, obe = int(rr[7]), int(rr[8])
                if obs == 0 and obe == 0:
                    mapped = (0, 0, int(rr[9]), int(rr[10]))
                    rk_new = rk_old
                else:
                    mapped_opt = span_map.get((obs, obe))
                    if mapped_opt is None:
                        return None
                    mapped = mapped_opt
                    suffix = f":{obs}"
                    if not rk_old.endswith(suffix):
                        return None
                    rk_new = f"{rk_old[:-len(suffix)]}:{mapped[0]}"
                if rk_new in seen_rkeys:
                    return None
                seen_rkeys.add(rk_new)
                new_ref_rows.append(
                    (
                        rk_new,
                        rr[1],
                        rr[2],
                        rr[3],
                        rr[4],
                        rr[5],
                        rr[6],
                        mapped[0],
                        mapped[1],
                        mapped[2],
                        mapped[3],
                        rr[11],
                        rr[12],
                        rr[13],
                        rr[14],
                        rr[15],
                        rr[16],
                        rr[17],
                        rr[18],
                    )
                )
            ref_replacements[p] = new_ref_rows

        new_sha = str(eligible_entries[p].sha256 or "")
        for er in conn.execute(
            "SELECT edge_id, byte_start, byte_end, line_start, line_end "
            "FROM edges WHERE source_file = ?",
            (p,),
        ).fetchall():
            eid = int(er[0])
            obs, obe = int(er[1]), int(er[2])
            if obs == 0 and obe == 0:
                continue
            mapped_opt = span_map.get((obs, obe))
            if mapped_opt is None:
                return None
            edge_span_updates.append(
                (mapped_opt[0], mapped_opt[1], mapped_opt[2], mapped_opt[3], new_sha, eid)
            )
        if old_surfaces[p].decl_lines_digest != new_surfaces[p].decl_lines_digest:
            decl_lines_updates.append((new_surfaces[p].decl_lines_digest, p))

    return {
        "paths": paths_sorted,
        "file_rows": file_rows,
        "node_span_updates": node_span_updates,
        "ref_replacements": ref_replacements,
        "edge_span_updates": edge_span_updates,
        "decl_lines_updates": decl_lines_updates,
    }


def _publish_lexical_snapshot(
    *,
    conn: sqlite3.Connection,
    jail: WorkspaceJail,
    ws_id: str,
    cdir: Path,
    pol: IndexPolicy,
    inv: Any,
    eligible_entries: dict[str, InventoryEntry],
    cas: SourceStore,
    base_commit: str | None,
    cur_history_key: str,
    next_gen: int,
) -> None:
    """Publish a coherent lexical-ready generation (FTS5 + minimal FILE/PACKAGE OGCSR graph)."""
    from ontograph.resolve.symbols import package_node_key

    now_iso = _now_iso()
    admitted = len(eligible_entries)
    partial_cnt = sum(1 for e in inv.entries if e.status == InventoryStatus.PARTIAL)
    caps_json = json.dumps(
        {
            "lexical": True,
            "structural": False,
            "lexical_ready": True,
            "structural_ready": False,
            "inventory_complete": True,
            "admitted_count": admitted,
            "searchable_count": admitted,
            "partial_count": partial_cnt,
            "skipped_stages": ["extract", "resolve"],
            "degraded_reasons": ["structural_enrichment_pending"],
            "source_scope": "saved_files",
            "scip": False,
            "history_key": cur_history_key,
        },
        sort_keys=True,
    )
    graph_dir = cdir / f"graph_gen_{next_gen}"
    with write_transaction(conn):
        conn.execute(
            "INSERT INTO workspaces(workspace_id, canonical_root, schema_version, ready_gen, "
            "updated_at, lexical_ready, structural_ready, provider_state, freshness, "
            "source_scope, dirty_count, last_reconcile, degraded_reasons) "
            "VALUES (?, ?, ?, ?, ?, 1, 0, 'disabled', 'verified', 'saved_files', 0, ?, ?) "
            "ON CONFLICT(workspace_id) DO UPDATE SET "
            "schema_version = excluded.schema_version, updated_at = excluded.updated_at, "
            "lexical_ready = 1, structural_ready = 0, freshness = 'verified', dirty_count = 0, "
            "last_reconcile = excluded.last_reconcile, "
            "degraded_reasons = excluded.degraded_reasons",
            (
                ws_id,
                str(jail.root),
                SCHEMA_VERSION,
                0,
                now_iso,
                now_iso,
                json.dumps(["structural_enrichment_pending"]),
            ),
        )
        conn.execute(
            "INSERT INTO generations(gen, workspace_id, parent_gen, state, graph_dir, "
            "manifest_sha256, policy_fingerprint, base_commit, created_at, capabilities_json) "
            "VALUES (?, ?, 0, 'STAGING', ?, '', ?, ?, ?, ?) "
            "ON CONFLICT(gen) DO UPDATE SET state='STAGING', graph_dir=excluded.graph_dir, "
            "capabilities_json=excluded.capabilities_json",
            (
                next_gen,
                ws_id,
                str(graph_dir),
                inv.policy_fingerprint,
                base_commit,
                now_iso,
                caps_json,
            ),
        )
        conn.execute("DELETE FROM inventory")
        conn.executemany(
            "INSERT INTO inventory(path, entry_kind, status, reason, language, support_level, "
            "size, mtime_ns, sha256, parse_status, git_tracked, is_binary, encoding, "
            "encoding_reliable, line_ending, generation, policy_version) "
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
                for e in inv.entries
            ],
        )
        conn.execute("DELETE FROM edges")
        conn.execute("DELETE FROM refs")
        conn.execute("DELETE FROM nodes")
        conn.execute("DELETE FROM files")
        conn.executemany(
            "INSERT OR IGNORE INTO source_blobs(sha256, size, compressed_size, encoding, "
            "encoding_reliable, line_ending, bom, ref_count, created_gen) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)",
            [
                (
                    e.sha256,
                    e.size,
                    e.size,
                    e.encoding or "utf-8",
                    int(e.encoding_reliable),
                    e.line_ending or "none",
                    None,
                    next_gen,
                )
                for e in eligible_entries.values()
                if e.sha256 is not None
            ],
        )
        conn.executemany(
            "INSERT INTO files(path, language, sha256, size, mtime_ns, parse_status, "
            "generation, encoding, encoding_reliable, line_ending) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    p,
                    e.language or "text",
                    e.sha256,
                    e.size,
                    e.mtime_ns,
                    str(e.parse_status),
                    next_gen,
                    e.encoding or "utf-8",
                    int(e.encoding_reliable),
                    e.line_ending or "none",
                )
                for p, e in sorted(eligible_entries.items())
            ],
        )
        fid_map = {
            str(r[1]): int(r[0])
            for r in conn.execute("SELECT file_id, path FROM files").fetchall()
        }
        bulk_lex_rows: list[tuple[int, str, str, str, str]] = []
        for path in sorted(eligible_entries):
            entry = eligible_entries[path]
            assert entry.sha256 is not None
            if path in inv.contents:
                raw_b, obs = inv.contents[path]
                body_txt = (
                    obs.text
                    if obs.text is not None
                    else _decode_source_bytes(raw_b, entry.encoding)
                )
            else:
                body_txt = _decode_source_bytes(
                    cas.recover_bytes(entry.sha256), entry.encoding
                )
            bulk_lex_rows.append((fid_map[path], path, "", "", body_txt))
        for lx_off in range(0, len(bulk_lex_rows), _FTS_BATCH_FILES):
            bulk_insert_fts_documents(conn, bulk_lex_rows[lx_off : lx_off + _FTS_BATCH_FILES])

        conn.execute(
            "INSERT OR REPLACE INTO generation_sources(gen, path, sha256) "
            "SELECT ?, path, sha256 FROM files",
            (next_gen,),
        )
        root_pkey = package_node_key("")
        conn.execute(
            "INSERT INTO nodes(symbol_key, file_id, file_path, kind, subtype, qualname, "
            "short_name, signature, byte_start, byte_end, line_start, line_end, metadata_json) "
            "VALUES (?, NULL, NULL, ?, 'workspace', 'root', 'root', '', 0, 0, 0, 0, '{}')",
            (root_pkey, int(NodeKind.PACKAGE)),
        )
        root_nid = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
        conn.executemany(
            "INSERT INTO nodes(symbol_key, file_id, file_path, kind, subtype, qualname, "
            "short_name, signature, byte_start, byte_end, line_start, line_end, metadata_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, '', 0, 0, 0, 0, ?)",
            [
                (
                    f"file:{p}",
                    fid_map[p],
                    p,
                    int(NodeKind.FILE),
                    e.language or "text",
                    p,
                    posixpath.basename(p),
                    json.dumps({"sha256": e.sha256}, sort_keys=True),
                )
                for p, e in sorted(eligible_entries.items())
            ],
        )
        fnids = {
            str(r[1]): int(r[0])
            for r in conn.execute(
                "SELECT node_id, file_path FROM nodes WHERE kind = ?", (int(NodeKind.FILE),)
            ).fetchall()
        }
        conn.executemany(
            "INSERT INTO edges(edge_key, src_id, dst_id, family, subtype, confidence, "
            "provenance, resolution_tier, trusted, source_file, byte_start, byte_end, "
            "line_start, line_end, source_sha256, generation, metadata_json) "
            "VALUES (?, ?, ?, ?, 'package_file', 1.0, 'lexical_stage', 'EXACT_BINDING', "
            "1, ?, 0, 0, 0, 0, ?, ?, '{}')",
            [
                (
                    f"contains:{root_pkey}->file:{p}",
                    root_nid,
                    fnids[p],
                    int(RelationFamily.CONTAINS),
                    p,
                    e.sha256,
                    next_gen,
                )
                for p, e in sorted(eligible_entries.items())
            ],
        )
        manifest = compile_ogcsr_generation(
            conn,
            graph_dir,
            generation=next_gen,
            build_config_id=inv.policy_fingerprint,
            payload_root=cdir / "graph_payloads",
        )
        conn.execute(
            "UPDATE generations SET state = 'READY', manifest_sha256 = ? WHERE gen = ?",
            (str(manifest["manifest_sha256"]), next_gen),
        )
        conn.execute(
            "UPDATE workspaces SET ready_gen = ?, updated_at = ? WHERE workspace_id = ?",
            (next_gen, now_iso, ws_id),
        )


def _check_pause_cancel(
    cancel_event: threading.Event | None,
    pause_event: threading.Event | None,
    *,
    emit_paused: Callable[[], None] | None = None,
) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise IndexCancelledError("Indexing cancelled before publication.")
    if pause_event is not None and pause_event.is_set():
        if emit_paused is not None:
            emit_paused()
        while pause_event.is_set():
            if cancel_event is not None and cancel_event.is_set():
                raise IndexCancelledError("Indexing cancelled while paused.")
            time.sleep(0.05)


def sync_workspace(
    workspace: str | Path,
    options: SyncOptions | None = None,
    *,
    registry: LanguageRegistry = DEFAULT_REGISTRY,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    _fault_hook: Callable[[str], None] | None = None,
    _stage_barrier: Callable[[str], None] | None = None,
    _disk_free_fn: Callable[[Path], int] | None = None,
) -> SyncReport:
    """Execute the atomic single-writer 18-step indexing/sync pipeline."""
    opts = options or SyncOptions()
    pol = opts.policy
    t_start = time.perf_counter()
    sync_start_ns = time.time_ns()
    timings: dict[str, float] = {}

    jail = WorkspaceJail(workspace)
    ws_id = workspace_id_for(jail.root)
    cdir = ensure_private_dir(opts.cache_dir or default_workspace_cache_dir(jail.root))
    db_path = cdir / "index.db"

    def _emit_prog(
        state: str,
        stage: str,
        *,
        discovered: int = 0,
        eligible: int = 0,
        processed: int = 0,
        indexed: int = 0,
        partial: int = 0,
        excluded: int = 0,
        failed: int = 0,
        parse_total: int = 0,
        parse_processed: int = 0,
        stage_elapsed_ms: float = 0.0,
        generation: int = 0,
        snapshot_id: str = "",
    ) -> None:
        if progress_callback is None:
            return
        with contextlib.suppress(Exception):
            progress_callback(
                {
                    "state": state,
                    "stage": stage,
                    "files_discovered": discovered,
                    "files_eligible": eligible,
                    "files_processed": processed,
                    "files_indexed": indexed,
                    "files_partial": partial,
                    "files_excluded": excluded,
                    "files_failed": failed,
                    "parse_total": parse_total,
                    "parse_processed": parse_processed,
                    "stage_elapsed_ms": round(stage_elapsed_ms, 2),
                    "generation": generation,
                    "snapshot_id": snapshot_id,
                    "elapsed_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
                }
            )

    _check_pause_cancel(
        cancel_event,
        pause_event,
        emit_paused=lambda: _emit_prog("PAUSED", "pre_lock"),
    )
    _emit_prog("DISCOVERING", "discovery")

    expected_lex_gen: int | None = None
    if opts.staged_publication or _stage_barrier is not None:
        with WriterLock(cdir, blocking=opts.blocking_lock):
            if opts.force and db_path.exists():
                backup_and_reinitialize(db_path)
            conn_pre = open_database(db_path, synchronous=opts.synchronous)
            try:
                ws_pre = conn_pre.execute(
                    "SELECT ready_gen FROM workspaces WHERE canonical_root = ?",
                    (str(jail.root),),
                ).fetchone()
                pre_ready_gen = int(ws_pre[0]) if ws_pre else 0
                if pre_ready_gen == 0:
                    now_pre = _now_iso()
                    with write_transaction(conn_pre):
                        conn_pre.execute(
                            "INSERT OR IGNORE INTO workspaces(workspace_id, canonical_root, "
                            "schema_version, ready_gen, updated_at, lexical_ready, "
                            "structural_ready, provider_state, freshness, source_scope, "
                            "dirty_count, degraded_reasons) "
                            "VALUES (?, ?, ?, 0, ?, 0, 0, 'disabled', 'pending', "
                            "'saved_files', 0, ?)",
                            (
                                ws_id,
                                str(jail.root),
                                SCHEMA_VERSION,
                                now_pre,
                                json.dumps(["initial_discovery_in_progress"]),
                            ),
                        )
            finally:
                conn_pre.close()
        _sync_fault(_stage_barrier, "during_discovery")

        if opts.staged_publication:
            with WriterLock(cdir, blocking=opts.blocking_lock):
                conn_lex = open_database(db_path, synchronous=opts.synchronous)
                try:
                    ws_lex = conn_lex.execute(
                        "SELECT ready_gen FROM workspaces WHERE canonical_root = ?",
                        (str(jail.root),),
                    ).fetchone()
                    lex_ready_gen = int(ws_lex[0]) if ws_lex else 0
                    if lex_ready_gen == 0:
                        t0_disc = time.perf_counter()
                        inv_lex = discover_inventory(
                            jail,
                            policy=pol,
                            registry=registry,
                            cache_dir=cdir,
                            retain_contents_max_bytes=_DISCOVERY_CONTENT_BUDGET_BYTES,
                            retain_text=False,
                        )
                        timings["lexical_discovery_ms"] = (time.perf_counter() - t0_disc) * 1000.0
                        cur_hk = opts.base_commit or "HEAD"
                        if opts.base_commit is None and inv_lex.git_repo and pol.cochange_enabled:
                            with contextlib.suppress(OSError, subprocess.CalledProcessError):
                                cur_hk = subprocess.check_output(
                                    ["git", "rev-parse", "HEAD"],
                                    cwd=jail.root,
                                    stderr=subprocess.DEVNULL,
                                    text=True,
                                ).strip()
                        cas_lex = SourceStore(cdir / "cas", pack_conn=conn_lex)
                        try:
                            eligible_lex = {
                                e.path: e
                                for e in inv_lex.entries
                                if e.status in (InventoryStatus.INDEXED, InventoryStatus.PARTIAL)
                                and e.sha256 is not None
                            }
                            lex_verified_dirs: set[str] = set()
                            if pol.pack_cas_blobs:
                                lex_batch: list[tuple[bytes, str | None]] = []
                                lex_batch_bytes = 0
                                with write_transaction(conn_lex):
                                    for path_l, entry_l in eligible_lex.items():
                                        if path_l in inv_lex.contents:
                                            raw_l, _obs_l = inv_lex.contents[path_l]
                                        else:
                                            raw_l = jail.safe_open_read(
                                                path_l,
                                                max_bytes=pol.max_file_bytes,
                                                retries=pol.read_retries,
                                                verified_dirs=lex_verified_dirs,
                                            ).data
                                        lex_batch.append((raw_l, entry_l.sha256))
                                        lex_batch_bytes += len(raw_l)
                                        if (
                                            len(lex_batch) >= _CAS_PACK_BATCH_FILES
                                            or lex_batch_bytes >= _CAS_PACK_BATCH_BYTES
                                        ):
                                            cas_lex.put_packed_batch(lex_batch, conn_lex)
                                            lex_batch.clear()
                                            lex_batch_bytes = 0
                                    if lex_batch:
                                        cas_lex.put_packed_batch(lex_batch, conn_lex)
                                        lex_batch.clear()
                            else:
                                for path_l, entry_l in eligible_lex.items():
                                    if path_l in inv_lex.contents:
                                        raw_l, _obs_l = inv_lex.contents[path_l]
                                    else:
                                        raw_l = jail.safe_open_read(
                                            path_l,
                                            max_bytes=pol.max_file_bytes,
                                            retries=pol.read_retries,
                                            verified_dirs=lex_verified_dirs,
                                        ).data
                                    cas_lex.put_bytes(
                                        raw_l, expected_sha256=entry_l.sha256, fsync_each=False
                                    )
                            cas_lex.flush_storage()
                            max_gr = conn_lex.execute(
                                "SELECT COALESCE(MAX(gen), 0) FROM generations"
                            ).fetchone()
                            expected_lex_gen = (int(max_gr[0]) if max_gr else 0) + 1
                            _publish_lexical_snapshot(
                                conn=conn_lex,
                                jail=jail,
                                ws_id=ws_id,
                                cdir=cdir,
                                pol=pol,
                                inv=inv_lex,
                                eligible_entries=eligible_lex,
                                cas=cas_lex,
                                base_commit=opts.base_commit,
                                cur_history_key=cur_hk,
                                next_gen=expected_lex_gen,
                            )
                        finally:
                            cas_lex.close()
                        timings["time_to_first_search_ms"] = (
                            time.perf_counter() - t_start
                        ) * 1000.0
                finally:
                    conn_lex.close()

            if expected_lex_gen is not None:
                _sync_fault(_stage_barrier, "after_lexical_before_enrichment")

    with WriterLock(cdir, blocking=opts.blocking_lock):
        if opts.force and expected_lex_gen is None and db_path.exists():
            backup_and_reinitialize(db_path)

        conn = open_database(db_path, synchronous=opts.synchronous)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS dir_merkle ("
            "rel_dir TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, "
            "child_count INTEGER NOT NULL, subtree_hash TEXT NOT NULL, "
            "generation INTEGER NOT NULL)"
        )
        cas: SourceStore | None = None
        try:
            # Step 2: Recover/cleanup orphans and determine last committed generation
            recovery_actions = recover_and_cleanup_orphans(cdir, conn)
            if any(a.startswith("corrupt_active_gen:") for a in recovery_actions):
                force_rebuild = True
            else:
                force_rebuild = opts.force and expected_lex_gen is None

            ws_row = conn.execute(
                "SELECT ready_gen, structural_ready, dirty_count FROM workspaces "
                "WHERE canonical_root = ?",
                (str(jail.root),),
            ).fetchone()
            last_ready_gen = int(ws_row[0]) if ws_row else 0
            prev_struct_ready = bool(ws_row[1]) if ws_row else False
            prev_dirty_cnt = int(ws_row[2]) if ws_row else 0

            if expected_lex_gen is not None and last_ready_gen != expected_lex_gen:
                timings["total"] = (time.perf_counter() - t_start) * 1000.0
                return _build_report_from_db(
                    conn=conn,
                    workspace_root=jail.root,
                    cache_dir=cdir,
                    generation=last_ready_gen,
                    noop=False,
                    parsed_this_run=0,
                    reused_this_run=0,
                    changes={},
                    timings=timings,
                    recovery_actions=recovery_actions,
                    freshness="verified",
                    degraded_reasons=["stale_enrichment_superseded"],
                    stale_rejected=True,
                )

            prev_policy_fp: str | None = None
            prev_base_commit: str | None = None
            from ontograph.extractors.universal_tags import is_universal_tags_available

            tags_on = is_universal_tags_available()
            member_versions = {
                s.language_id: (
                    s.parser_version
                    if s.symbol_strategy == "js_ts_ast"
                    else (s.parser_version if tags_on else "lexical")
                )
                for s in registry.all_specs()
                if s.symbol_strategy == "js_ts_ast" or s.tags_language is not None
            }
            previous_versions = {}
            prev_history_key: str | None = None
            prev_scip_sha: str | None = None
            prev_git_head: str | None = None
            prev_git_dirty_paths: list[str] = []
            prev_git_dirty_overflow = False
            prev_sync_start_ns: int | None = None
            prev_caps_dict: dict[str, Any] = {}
            prev_report_counts: dict[str, Any] | None = None
            if last_ready_gen > 0:
                g_row = conn.execute(
                    "SELECT policy_fingerprint, base_commit, capabilities_json "
                    "FROM generations WHERE gen = ?",
                    (last_ready_gen,),
                ).fetchone()
                if g_row is not None:
                    prev_policy_fp = str(g_row[0]) if g_row[0] is not None else None
                    prev_base_commit = str(g_row[1]) if g_row[1] is not None else None
                    if g_row[2]:
                        with contextlib.suppress(json.JSONDecodeError):
                            caps_old = json.loads(str(g_row[2]))
                            if isinstance(caps_old, dict):
                                prev_caps_dict = caps_old
                            previous_versions = caps_old.get("member_versions", {})
                            hk = caps_old.get("history_key")
                            prev_history_key = str(hk) if hk is not None else None
                            ss = caps_old.get("scip_sha256")
                            prev_scip_sha = str(ss) if ss is not None else None
                            gh = caps_old.get("git_head")
                            prev_git_head = str(gh) if isinstance(gh, str) else None
                            dp_old = caps_old.get("git_dirty_paths")
                            if isinstance(dp_old, list):
                                prev_git_dirty_paths = [str(x) for x in dp_old]
                            prev_git_dirty_overflow = bool(caps_old.get("git_dirty_overflow"))
                            ssn = caps_old.get("sync_start_ns")
                            if isinstance(ssn, int):
                                prev_sync_start_ns = ssn
                            rc_old = caps_old.get("report_counts")
                            if isinstance(rc_old, dict):
                                prev_report_counts = rc_old

            # Step 3: Discovery & SHA-256 inventory (fast dirty_paths or git-status path when safe)
            t0 = time.perf_counter()
            from ontograph.index.hashing import SourceObservation, observe_source_bytes
            from ontograph.index.inventory import EntryKind, InventoryResult

            eff_dirty_paths: list[str] | None = None
            observed_git_head: str | None = None
            observed_git_dirty: list[str] = []
            observed_git_dirty_overflow = False
            can_fast_delta = (
                not opts.verify_hashes
                and not force_rebuild
                and last_ready_gen > 0
                and prev_struct_ready
                and prev_policy_fp == pol.policy_fingerprint()
                and prev_base_commit == opts.base_commit
                and previous_versions == member_versions
            )
            if can_fast_delta and opts.dirty_paths is not None:
                norm_dirty: set[str] = set()
                for raw_dp in opts.dirty_paths:
                    nd = raw_dp.replace("\\", "/")
                    while nd.startswith("./"):
                        nd = nd[2:]
                    nd = nd.lstrip("/")
                    if (
                        not nd
                        or "\x00" in nd
                        or ".." in nd.split("/")
                        or (len(nd) >= 2 and nd[1] == ":")
                    ):
                        continue
                    norm_dirty.add(nd)
                eff_dirty_paths = sorted(norm_dirty)
            elif (
                can_fast_delta
                and (jail.root / ".git").exists()
                and not prev_git_dirty_overflow
                and not pol.allow_paths
            ):
                cur_gh, cur_gd, cur_gov = _collect_git_dirty_snapshot(jail.root)
                observed_git_head = cur_gh
                observed_git_dirty = cur_gd
                observed_git_dirty_overflow = cur_gov
                ref_head = prev_git_head if prev_git_head is not None else prev_history_key
                if (
                    cur_gh is not None
                    and not cur_gov
                    and ref_head is not None
                    and ref_head != "HEAD"
                    and cur_gh == ref_head
                ):
                    merged_dirty = set(cur_gd) | set(prev_git_dirty_paths)
                    if len(merged_dirty) <= 512 and not any(
                        p.endswith(".gitignore") for p in merged_dirty
                    ):
                        eff_dirty_paths = sorted(merged_dirty)

            def _disc_prog(disc_n: int, _opened_n: int) -> None:
                _emit_prog(
                    "DISCOVERING",
                    f"scanning ({disc_n} files)",
                    discovered=disc_n,
                    processed=0,
                    generation=last_ready_gen,
                )

            racy_cutoff_ns: int | None = prev_sync_start_ns

            used_fast_dirty = False
            if eff_dirty_paths is not None and len(eff_dirty_paths) <= 512:
                used_fast_dirty = True
                inv_contents_fast: dict[str, tuple[bytes, SourceObservation]] = {}
                changes_fast: dict[str, ChangeKind] = {}
                entries_fast: list[InventoryEntry] = []
                dirty_eligible: dict[str, InventoryEntry] = {}
                prev_dirty_rows: dict[str, tuple[str, int, int, str, str, bool, str]] = {}
                tracked_dirty_map: dict[str, bool] = {}
                if eff_dirty_paths:
                    ph_d = ",".join("?" for _ in eff_dirty_paths)
                    for row_d in conn.execute(
                        f"SELECT path, sha256, size, mtime_ns, language, encoding, "
                        f"encoding_reliable, line_ending FROM files WHERE path IN ({ph_d})",
                        eff_dirty_paths,
                    ).fetchall():
                        prev_dirty_rows[str(row_d[0])] = (
                            str(row_d[1]),
                            int(row_d[2]),
                            int(row_d[3]),
                            str(row_d[4]),
                            str(row_d[5]),
                            bool(row_d[6]),
                            str(row_d[7]),
                        )
                    for row_t in conn.execute(
                        f"SELECT path, git_tracked FROM inventory WHERE path IN ({ph_d})",
                        eff_dirty_paths,
                    ).fetchall():
                        tracked_dirty_map[str(row_t[0])] = bool(row_t[1])
                for dp in eff_dirty_paths:
                    is_excl_dp, _excl_reason = is_path_excluded_for_delta(
                        jail.root,
                        dp,
                        pol,
                        is_tracked=tracked_dirty_map.get(dp, False),
                    )
                    if is_excl_dp:
                        if dp in prev_dirty_rows:
                            changes_fast[dp] = ChangeKind.DELETED
                        continue
                    spec_lang = registry.detect(dp)
                    lang_id = spec_lang.language_id if spec_lang else "text"
                    sup_lvl = spec_lang.support_level if spec_lang else "C"
                    abs_dp = jail.root / dp
                    if not abs_dp.exists() or abs_dp.is_symlink() or abs_dp.is_dir():
                        if dp in prev_dirty_rows:
                            changes_fast[dp] = ChangeKind.DELETED
                        continue
                    try:
                        safe_dp = jail.safe_open_read(
                            dp, max_bytes=pol.max_file_bytes, retries=pol.read_retries
                        )
                    except ValueError:
                        if dp in prev_dirty_rows:
                            changes_fast[dp] = ChangeKind.DELETED
                        continue
                    except WorkspaceSecurityError:
                        if dp in prev_dirty_rows:
                            changes_fast[dp] = ChangeKind.DELETED
                        continue
                    except OSError:
                        if not abs_dp.exists() and dp in prev_dirty_rows:
                            changes_fast[dp] = ChangeKind.DELETED
                        continue
                    obs_dp = observe_source_bytes(safe_dp.data)
                    is_excl_sz, _excl_sz_reason = is_path_excluded_for_delta(
                        jail.root,
                        dp,
                        pol,
                        is_tracked=tracked_dirty_map.get(dp, False),
                        file_size=safe_dp.size,
                    )
                    _cfg_keep = (
                        "package.json",
                        "tsconfig.json",
                        "jsconfig.json",
                        "pyproject.toml",
                        "go.mod",
                        "Cargo.toml",
                    )
                    if (
                        obs_dp.is_binary
                        or is_excl_sz
                        or (
                            posixpath.basename(dp) not in _cfg_keep
                            and is_minified_content(safe_dp.data)
                        )
                    ):
                        if dp in prev_dirty_rows:
                            changes_fast[dp] = ChangeKind.DELETED
                        continue
                    ent_dp = InventoryEntry(
                        path=dp,
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.INDEXED,
                        reason=None,
                        language=lang_id,
                        support_level=sup_lvl,
                        size=safe_dp.size,
                        mtime_ns=safe_dp.mtime_ns,
                        sha256=obs_dp.sha256,
                        parse_status=ParseStatus.NOT_APPLICABLE,
                        git_tracked=tracked_dirty_map.get(dp, False),
                        is_binary=False,
                        encoding=obs_dp.encoding,
                        encoding_reliable=obs_dp.encoding_reliable,
                        line_ending=obs_dp.line_ending,
                    )
                    prev_r = prev_dirty_rows.get(dp)
                    if prev_r is None:
                        changes_fast[dp] = ChangeKind.ADDED
                    elif prev_r[0] != obs_dp.sha256:
                        changes_fast[dp] = ChangeKind.MODIFIED
                    else:
                        continue
                    inv_contents_fast[dp] = (safe_dp.data, obs_dp)
                    entries_fast.append(ent_dp)
                    dirty_eligible[dp] = ent_dp
                inv = InventoryResult(
                    workspace_root=jail.root,
                    policy_version=pol.policy_version,
                    policy_fingerprint=pol.policy_fingerprint(),
                    entries=entries_fast,
                    contents=inv_contents_fast,
                    git_repo=(jail.root / ".git").exists(),
                    directories_scanned=len({posixpath.dirname(p) for p in eff_dirty_paths}),
                    files_opened=len(inv_contents_fast),
                    bytes_read=sum(len(v[0]) for v in inv_contents_fast.values()),
                    bytes_hashed=sum(len(v[0]) for v in inv_contents_fast.values()),
                )
            else:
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
                inv = discover_inventory(
                    jail,
                    policy=pol,
                    registry=registry,
                    cache_dir=cdir,
                    known_hints=known_hints,
                    retain_contents_max_bytes=_DISCOVERY_CONTENT_BUDGET_BYTES,
                    retain_text=False,
                    progress_callback=_disc_prog,
                    racy_cutoff_ns=racy_cutoff_ns,
                )
                if inv.git_repo and observed_git_head is None:
                    observed_git_head, observed_git_dirty, observed_git_dirty_overflow = (
                        _collect_git_dirty_snapshot(jail.root)
                    )
            timings["discovery_and_hash"] = (time.perf_counter() - t0) * 1000.0
            _active_label = "UPDATING" if last_ready_gen > 0 else "INDEXING"
            _disc_total = len(inv.entries)
            _elig_total = sum(
                1
                for e in inv.entries
                if e.status in (InventoryStatus.INDEXED, InventoryStatus.PARTIAL)
                and e.sha256 is not None
            )
            _excl_total = sum(1 for e in inv.entries if e.status != InventoryStatus.INDEXED)
            _emit_prog(
                _active_label,
                "classified",
                discovered=_disc_total,
                eligible=_elig_total,
                excluded=_excl_total,
                generation=last_ready_gen,
            )
            _check_pause_cancel(
                cancel_event,
                pause_event,
                emit_paused=lambda: _emit_prog(
                    "PAUSED",
                    "after_discovery",
                    discovered=_disc_total,
                    excluded=_excl_total,
                    generation=last_ready_gen,
                ),
            )

            cur_history_key = opts.base_commit or "HEAD"
            if opts.base_commit is None and inv.git_repo and pol.cochange_enabled:
                if observed_git_head:
                    cur_history_key = observed_git_head
                else:
                    try:
                        cur_history_key = subprocess.check_output(
                            ["git", "rev-parse", "HEAD"],
                            cwd=jail.root,
                            stderr=subprocess.DEVNULL,
                            text=True,
                        ).strip()
                    except (OSError, subprocess.CalledProcessError):
                        cur_history_key = "HEAD"

            history_changed = (
                last_ready_gen > 0
                and prev_history_key is not None
                and prev_history_key != cur_history_key
            )

            if used_fast_dirty:
                changes = changes_fast
                has_changes = bool(changes)
                history_changed = False
                if any(
                    posixpath.basename(p)
                    in (
                        "tsconfig.json",
                        "jsconfig.json",
                        "package.json",
                        "pyproject.toml",
                        "go.mod",
                        "Cargo.toml",
                        "__init__.py",
                    )
                    for p in changes
                ):
                    used_fast_dirty = False
                    inv = discover_inventory(
                        jail,
                        policy=pol,
                        registry=registry,
                        cache_dir=cdir,
                        retain_contents_max_bytes=_DISCOVERY_CONTENT_BUDGET_BYTES,
                        retain_text=False,
                    )
                    changes, has_changes = classify_changes(
                        inv,
                        conn,
                        prev_policy_fp=prev_policy_fp,
                        prev_base_commit=prev_base_commit,
                        new_base_commit=opts.base_commit,
                        force=force_rebuild,
                    )
            else:
                changes, has_changes = classify_changes(
                    inv,
                    conn,
                    prev_policy_fp=prev_policy_fp,
                    prev_base_commit=prev_base_commit,
                    new_base_commit=opts.base_commit,
                    force=force_rebuild,
                )
            if last_ready_gen and not force_rebuild and previous_versions != member_versions:
                for member_spec in registry.all_specs():
                    if (
                        member_spec.symbol_strategy != "js_ts_ast"
                        and member_spec.tags_language is None
                    ):
                        continue
                    want_ver = (
                        member_spec.parser_version
                        if (member_spec.symbol_strategy == "js_ts_ast" or tags_on)
                        else "lexical"
                    )
                    outdated = conn.execute(
                        "SELECT f.path FROM files f WHERE f.language = ? AND NOT EXISTS "
                        "(SELECT 1 FROM extraction_cache e WHERE e.path=f.path "
                        "AND e.sha256=f.sha256 AND e.language=? AND e.parser_version=?)",
                        (
                            member_spec.language_id,
                            member_spec.language_id,
                            want_ver,
                        ),
                    )
                    for (path,) in outdated:
                        if changes.get(path) == ChangeKind.UNCHANGED:
                            changes[path] = ChangeKind.MODIFIED
                            has_changes = True
            if history_changed or (last_ready_gen > 0 and not prev_struct_ready):
                has_changes = True

            # Verify CAS blobs exist if --verify-hashes or recovery asked
            cas = SourceStore(cdir / "cas", pack_conn=conn)
            eff_scip_path: Path | None = None
            eff_scip_enabled = bool(pol.enable_scip_provider and pol.scip_index_path)
            if eff_scip_enabled and pol.scip_index_path:
                eff_scip_path = Path(pol.scip_index_path)
            elif pol.auto_discover_scip and not pol.scip_index_path:
                auto_scip = discover_local_scip_artifact(jail.root)
                if auto_scip is not None:
                    eff_scip_path = auto_scip
                    eff_scip_enabled = True
            cur_scip_sha: str | None = None
            if eff_scip_enabled and eff_scip_path is not None:
                if eff_scip_path.is_file():
                    from ontograph.index.hashing import sha256_bytes as _sha_scip

                    with contextlib.suppress(OSError):
                        cur_scip_sha = _sha_scip(eff_scip_path.read_bytes())
                else:
                    cur_scip_sha = "MISSING:" + str(eff_scip_path)
            scip_changed = (
                (prev_scip_sha or None) != (cur_scip_sha or None)
                if (eff_scip_enabled or prev_scip_sha is not None)
                else False
            )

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

            if not has_changes and scip_changed and last_ready_gen > 0:
                fhashes_scip = {
                    str(r[0]): str(r[1])
                    for r in conn.execute("SELECT path, sha256 FROM files").fetchall()
                }
                srefs_scip = {
                    (str(r[0]), int(r[1])): (str(r[2]), str(r[3]) if r[3] else None)
                    for r in conn.execute(
                        "SELECT source_file, byte_start, ref_key, target_key FROM refs"
                    ).fetchall()
                }
                ssyms_scip = {
                    str(r[0]): str(r[0])
                    for r in conn.execute("SELECT symbol_key FROM nodes").fetchall()
                }
                scip_res_only = (
                    import_scip_artifact(
                        scip_path=eff_scip_path,
                        workspace_root=jail.root,
                        file_hashes=fhashes_scip,
                        read_source_bytes=lambda rp: cas.recover_bytes(fhashes_scip[rp]),
                        static_refs_by_span=srefs_scip,
                        static_symbol_keys=ssyms_scip,
                    )
                    if eff_scip_enabled and eff_scip_path is not None
                    else ScipImportResult(
                        provider_state="disabled",
                        provider_version="none",
                        artifact_sha256=None,
                    )
                )
                with write_transaction(conn):
                    persist_scip_evidence(conn, scip_res_only)
                    g_cap_row = conn.execute(
                        "SELECT capabilities_json FROM generations WHERE gen = ?",
                        (last_ready_gen,),
                    ).fetchone()
                    caps_d = (
                        json.loads(str(g_cap_row[0]))
                        if g_cap_row and g_cap_row[0]
                        else {}
                    )
                    caps_d["scip"] = scip_res_only.provider_state == "active"
                    caps_d["scip_sha256"] = cur_scip_sha
                    caps_d["scip_stats"] = scip_res_only.stats
                    conn.execute(
                        "UPDATE generations SET capabilities_json = ? WHERE gen = ?",
                        (json.dumps(caps_d, sort_keys=True), last_ready_gen),
                    )
                    conn.execute(
                        "UPDATE workspaces SET provider_state = ?, updated_at = ? "
                        "WHERE workspace_id = ?",
                        (scip_res_only.provider_state, _now_iso(), ws_id),
                    )
                timings["total"] = (time.perf_counter() - t_start) * 1000.0
                return _build_report_from_db(
                    conn=conn,
                    workspace_root=jail.root,
                    cache_dir=cdir,
                    generation=last_ready_gen,
                    noop=False,
                    parsed_this_run=0,
                    reused_this_run=len(fhashes_scip),
                    changes=changes,
                    timings=timings,
                    recovery_actions=recovery_actions,
                    work_counts={
                        "sources_parsed": 0,
                        "scip_admitted": scip_res_only.admitted_records,
                        "scip_conflicts": scip_res_only.conflicts_count,
                        "graph_bytes_written": 0,
                    },
                )

            if not has_changes and last_ready_gen > 0:
                if prev_dirty_cnt > 0:
                    with write_transaction(conn):
                        conn.execute(
                            "UPDATE workspaces SET freshness = 'verified', dirty_count = 0, "
                            "last_reconcile = ?, degraded_reasons = '[]' WHERE workspace_id = ?",
                            (_now_iso(), ws_id),
                        )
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
                    cached_counts=prev_report_counts,
                    work_counts={
                        "files_scanned": inv.directories_scanned,
                        "files_opened": inv.files_opened,
                        "bytes_read": inv.bytes_read,
                        "bytes_hashed": inv.bytes_hashed,
                        "sources_parsed": 0,
                        "fts_docs_changed": 0,
                        "sql_nodes_touched": 0,
                        "sql_refs_touched": 0,
                        "sql_edges_touched": 0,
                        "graph_bytes_written": 0,
                    },
                )

            # Enforce free-disk-space safeguard before staging CAS/SQL/graph writes
            space_ok, avail_bytes = check_free_disk_space(
                cdir, pol.min_free_disk_bytes, disk_free_fn=_disk_free_fn
            )
            if not space_ok:
                if last_ready_gen > 0:
                    with contextlib.suppress(sqlite3.Error), write_transaction(conn):
                        conn.execute(
                            "UPDATE workspaces SET degraded_reasons = ? WHERE workspace_id = ?",
                            (json.dumps(["insufficient_disk_space"]), ws_id),
                        )
                raise StorageSpaceError(
                    f"Insufficient free disk space at {cdir}: {avail_bytes} B available, "
                    f"minimum required is {pol.min_free_disk_bytes} B"
                )

            _sync_fault(_fault_hook, "before_source_blobs")

            # Step 4-5: Prepare & durably publish changed source blobs in CAS
            t0 = time.perf_counter()
            all_known_fast: set[str] | None = None
            total_eligible_fast: int | None = None
            pkg_cfg_dirs_fast: set[str] | None = None
            deferred_fast_cfg_load = False
            cfg_names_fast = (
                "package.json",
                "tsconfig.json",
                "jsconfig.json",
                "pyproject.toml",
                "go.mod",
                "Cargo.toml",
            )

            def _load_fast_pkg_configs() -> tuple[set[str], dict[str, InventoryEntry]]:
                pkg_keys = [
                    str(r[0])
                    for r in conn.execute(
                        "SELECT symbol_key FROM nodes WHERE kind = ?", (int(NodeKind.PACKAGE),)
                    ).fetchall()
                ]
                pkg_dirs_list = [
                    (pk.removeprefix("pkg:").strip("/") if pk.startswith("pkg:") else "")
                    for pk in pkg_keys
                ]
                if "" not in pkg_dirs_list:
                    pkg_dirs_list.append("")
                cand_cfg_paths = sorted(
                    {
                        f"{d}/{cn}" if d else cn
                        for d in pkg_dirs_list
                        for cn in cfg_names_fast
                    }
                )
                cfg_rows: list[Any] = []
                for i_cfg in range(0, len(cand_cfg_paths), 400):
                    ch_cfg = cand_cfg_paths[i_cfg : i_cfg + 400]
                    ph_cfg = ",".join("?" for _ in ch_cfg)
                    cfg_rows.extend(
                        conn.execute(
                            f"SELECT path, language, sha256, size, mtime_ns, parse_status, "
                            f"encoding, encoding_reliable, line_ending FROM files "
                            f"WHERE path IN ({ph_cfg})",
                            ch_cfg,
                        ).fetchall()
                    )
                cfg_entries: dict[str, InventoryEntry] = {
                    str(r[0]): InventoryEntry(
                        path=str(r[0]),
                        entry_kind=EntryKind.FILE,
                        status=InventoryStatus.INDEXED,
                        language=str(r[1]),
                        sha256=str(r[2]),
                        size=int(r[3]),
                        mtime_ns=int(r[4]),
                        parse_status=ParseStatus(str(r[5])),
                        encoding=str(r[6]),
                        encoding_reliable=bool(r[7]),
                        line_ending=str(r[8]),
                    )
                    for r in cfg_rows
                    if str(r[0]) not in changes
                }
                return set(pkg_dirs_list), cfg_entries

            if used_fast_dirty:
                small_mod_only = (
                    0 < len(changes) <= 10
                    and all(ck == ChangeKind.MODIFIED for ck in changes.values())
                    and not any(is_config_affecting_path(p) for p in changes)
                )
                if small_mod_only:
                    ch_paths = sorted(changes)
                    ph_sf = ",".join("?" for _ in ch_paths)
                    sf_dirs = {
                        str(r[0])
                        for r in conn.execute(
                            f"SELECT cfg_dir FROM file_surfaces WHERE file_path IN ({ph_sf})",
                            ch_paths,
                        ).fetchall()
                    }
                    sf_dirs.add("")
                    pkg_cfg_dirs_fast = sf_dirs
                    eligible_entries: dict[str, InventoryEntry] = dict(dirty_eligible)
                    deferred_fast_cfg_load = True
                else:
                    pkg_cfg_dirs_fast, eligible_entries = _load_fast_pkg_configs()
                    eligible_entries.update(dirty_eligible)
                prev_admitted = prev_caps_dict.get("admitted_count")
                if isinstance(prev_admitted, int) and prev_admitted > 0:
                    total_files_db = prev_admitted
                else:
                    total_files_db = int(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0])
                delta_added = sum(1 for ck_d in changes.values() if ck_d == ChangeKind.ADDED)
                delta_deleted = sum(1 for ck_d in changes.values() if ck_d == ChangeKind.DELETED)
                total_eligible_fast = max(0, total_files_db + delta_added - delta_deleted)
            else:
                eligible_entries = {
                    e.path: e
                    for e in inv.entries
                    if e.status in (InventoryStatus.INDEXED, InventoryStatus.PARTIAL)
                    and e.sha256 is not None
                }
            wrote_cas = False
            pack_conn_tx = write_transaction(conn) if pol.pack_cas_blobs else None
            if pack_conn_tx is not None:
                pack_conn_tx.__enter__()
            try:
                cas_iter = (
                    dirty_eligible.items()
                    if used_fast_dirty
                    else eligible_entries.items()
                )
                packed_batch: list[tuple[bytes, str | None]] = []
                packed_batch_bytes = 0
                cas_verified_dirs: set[str] = set()
                cas_done = 0
                cas_total = len(dirty_eligible) if used_fast_dirty else len(eligible_entries)
                cas_last_ts = time.perf_counter()
                for path, entry in cas_iter:
                    cas_done += 1
                    ck = changes.get(path)
                    if (
                        not force_rebuild
                        and not opts.verify_hashes
                        and ck in (
                            ChangeKind.UNCHANGED,
                            ChangeKind.CONFIG_CHANGED,
                            ChangeKind.POLICY_CHANGED,
                        )
                        and entry.sha256 is not None
                        and cas.exists(entry.sha256)
                    ):
                        continue
                    if path not in inv.contents:
                        safe = jail.safe_open_read(
                            path,
                            max_bytes=pol.max_file_bytes,
                            retries=pol.read_retries,
                            verified_dirs=cas_verified_dirs,
                        )
                        raw_to_put = safe.data
                    else:
                        raw_to_put, _obs = inv.contents[path]
                    if pol.pack_cas_blobs:
                        packed_batch.append((raw_to_put, entry.sha256))
                        packed_batch_bytes += len(raw_to_put)
                        if (
                            len(packed_batch) >= _CAS_PACK_BATCH_FILES
                            or packed_batch_bytes >= _CAS_PACK_BATCH_BYTES
                        ):
                            if cas.put_packed_batch(packed_batch, conn) > 0:
                                wrote_cas = True
                            packed_batch.clear()
                            packed_batch_bytes = 0
                    else:
                        cas.put_bytes(
                            raw_to_put, expected_sha256=entry.sha256, fsync_each=False
                        )
                        wrote_cas = True
                    if cas_total >= 512 and (time.perf_counter() - cas_last_ts) >= 0.25:
                        cas_last_ts = time.perf_counter()
                        _emit_prog(
                            _active_label,
                            f"storing_cas ({cas_done}/{cas_total})",
                            discovered=_disc_total,
                            eligible=cas_total,
                            processed=cas_done,
                            excluded=_excl_total,
                            generation=last_ready_gen,
                        )
                if (
                    pol.pack_cas_blobs
                    and packed_batch
                    and cas.put_packed_batch(packed_batch, conn) > 0
                ):
                    wrote_cas = True
                packed_batch.clear()
            except BaseException as exc_pack:
                if pack_conn_tx is not None:
                    pack_conn_tx.__exit__(type(exc_pack), exc_pack, exc_pack.__traceback__)
                raise
            else:
                if pack_conn_tx is not None:
                    pack_conn_tx.__exit__(None, None, None)
            if wrote_cas:
                cas.flush_storage()
            cfg_names = (
                "package.json",
                "tsconfig.json",
                "jsconfig.json",
                "pyproject.toml",
                "go.mod",
                "Cargo.toml",
            )
            if len(eligible_entries) >= _STREAM_LARGE_REPO_THRESHOLD and inv.contents:
                inv.contents = {
                    p: v for p, v in inv.contents.items() if posixpath.basename(p) in cfg_names
                }
            timings["source_cas"] = (time.perf_counter() - t0) * 1000.0

            _sync_fault(_fault_hook, "before_parse")

            # Step 6b: Parse ONLY changed/uncached files in bounded-RAM streaming batches
            t0 = time.perf_counter()
            newly_parsed: dict[str, ExtractionResult] = {}
            parsed_paths: set[str] = set()
            new_cache_rows: list[tuple[str, str, str, str, bytes]] = []
            if used_fast_dirty:
                check_pool = sorted(dirty_eligible)
                cached_keys: set[tuple[str, str, str, str]] = set()
                if check_pool:
                    ph_ck = ",".join("?" for _ in check_pool)
                    cached_keys = {
                        (str(r[0]), str(r[1]), str(r[2]), str(r[3]))
                        for r in conn.execute(
                            f"SELECT path, sha256, language, parser_version "
                            f"FROM extraction_cache WHERE path IN ({ph_ck})",
                            check_pool,
                        ).fetchall()
                    }
            else:
                check_pool = sorted(eligible_entries)
                cached_keys = {
                    (str(r[0]), str(r[1]), str(r[2]), str(r[3]))
                    for r in conn.execute(
                        "SELECT path, sha256, language, parser_version FROM extraction_cache"
                    ).fetchall()
                }

            parse_specs: list[tuple[str, str, str, str]] = []
            for path in check_pool:
                entry = eligible_entries[path]
                lang = entry.language or "text"
                spec = registry.get(lang)
                pver = spec.parser_version if spec else "builtin"
                assert entry.sha256 is not None
                ckey = (path, entry.sha256, lang, pver)
                if not force_rebuild and ckey in cached_keys:
                    continue
                parse_specs.append((path, entry.sha256, lang, pver))
            cached_keys.clear()

            stream_cache_flush = len(parse_specs) >= 1000
            strip_fts_texts = (
                len(eligible_entries) >= _STREAM_LARGE_REPO_THRESHOLD and not used_fast_dirty
            )
            stream_calls_from_cache = strip_fts_texts and len(parse_specs) > 64

            def _load_parse_items(
                specs_batch: list[tuple[str, str, str, str]],
            ) -> list[tuple[str, str, str, str, bytes]]:
                items: list[tuple[str, str, str, str, bytes]] = []
                for p_s, sha_s, lang_s, pver_s in specs_batch:
                    rb_s = (
                        inv.contents[p_s][0] if p_s in inv.contents else cas.recover_bytes(sha_s)
                    )
                    items.append((p_s, sha_s, lang_s, pver_s, rb_s))
                return items

            def _flush_extraction_cache_batch() -> None:
                if not new_cache_rows:
                    return
                with write_transaction(conn):
                    conn.executemany(
                        "INSERT OR REPLACE INTO extraction_cache"
                        "(path, sha256, language, parser_version, payload) VALUES (?, ?, ?, ?, ?)",
                        new_cache_rows,
                    )
                new_cache_rows.clear()

            _parse_stage_t0 = time.perf_counter()
            _prog_last_ts = _parse_stage_t0
            _parse_total = len(parse_specs)
            _parse_done = 0
            _elig_now = len(eligible_entries)
            _prog_processed = _elig_now - _parse_total
            _prog_partial = 0
            _prog_failed = 0
            _cpu_n = max(1, os.cpu_count() or 1)
            _avail_ram_gb = _detect_available_ram_gb()
            _ram_worker_cap = min(_cpu_n, max(2, _avail_ram_gb // 2))
            max_workers = (
                min(pol.parse_workers, _ram_worker_cap)
                if pol.parse_workers > 1
                else min(6, _ram_worker_cap)
            )
            _main_mod = sys.modules.get("__main__")
            _main_file = getattr(_main_mod, "__file__", None)
            _can_spawn_mp = bool(
                isinstance(_main_file, str) and _main_file and os.path.isfile(_main_file)
            )
            _use_proc_pool = (
                len(parse_specs) >= (2048 if sys.platform == "win32" else 1024)
                and max_workers > 1
                and registry is DEFAULT_REGISTRY
                and _can_spawn_mp
            )
            if _use_proc_pool:
                chunk_size = 128
                max_in_flight = max_workers
                worker_fn = (
                    _parse_and_serialize_chunk_stream
                    if stream_calls_from_cache
                    else (
                        _parse_and_serialize_chunk_strip_fts
                        if strip_fts_texts
                        else _parse_and_serialize_chunk
                    )
                )
                pending_futs: set[
                    Future[list[tuple[str, str, str, str, ExtractionResult, bytes]]]
                ] = set()
                spec_off = 0
                with ProcessPoolExecutor(
                    max_workers=max_workers, mp_context=_safe_mp_context()
                ) as p_exec:
                    while spec_off < len(parse_specs) and len(pending_futs) < max_in_flight:
                        batch_items = _load_parse_items(
                            parse_specs[spec_off : spec_off + chunk_size]
                        )
                        pending_futs.add(p_exec.submit(worker_fn, batch_items))
                        spec_off += chunk_size
                    while pending_futs:
                        done_batch = next(as_completed(pending_futs))
                        pending_futs.remove(done_batch)
                        res_chunk = done_batch.result()
                        try:
                            _check_pause_cancel(cancel_event, pause_event)
                        except BaseException:
                            for pf in pending_futs:
                                pf.cancel()
                            raise
                        for path, sha_v, lang, pver, ext, payload in res_chunk:
                            _prog_processed += 1
                            _parse_done += 1
                            if ext.parse_status == ParseStatus.PARTIAL:
                                _prog_partial += 1
                            elif ext.parse_status == ParseStatus.FAILED:
                                _prog_failed += 1
                            newly_parsed[path] = ext
                            parsed_paths.add(path)
                            new_cache_rows.append((path, sha_v, lang, pver, payload))
                        if stream_cache_flush and len(new_cache_rows) >= 1000:
                            _flush_extraction_cache_batch()
                        while spec_off < len(parse_specs) and len(pending_futs) < max_in_flight:
                            batch_items = _load_parse_items(
                                parse_specs[spec_off : spec_off + chunk_size]
                            )
                            pending_futs.add(p_exec.submit(worker_fn, batch_items))
                            spec_off += chunk_size
                        _now_p = time.perf_counter()
                        if (_now_p - _prog_last_ts) >= 0.15:
                            _prog_last_ts = _now_p
                            _emit_prog(
                                _active_label,
                                "parsing",
                                discovered=_disc_total,
                                eligible=_elig_now,
                                processed=_prog_processed,
                                indexed=max(0, _prog_processed - _prog_failed),
                                partial=_prog_partial,
                                excluded=_excl_total,
                                failed=_prog_failed,
                                parse_total=_parse_total,
                                parse_processed=_parse_done,
                                stage_elapsed_ms=(_now_p - _parse_stage_t0) * 1000.0,
                                generation=last_ready_gen,
                            )
            elif len(parse_specs) >= 16 and max_workers > 1:
                chunk_size = 256
                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    for offset in range(0, len(parse_specs), chunk_size):
                        _check_pause_cancel(cancel_event, pause_event)
                        chunk = _load_parse_items(parse_specs[offset : offset + chunk_size])
                        futs = [
                            (
                                item,
                                executor.submit(
                                    _parse_single_file, item[0], item[4], item[2], registry
                                ),
                            )
                            for item in chunk
                        ]
                        for (path, sha_v, lang, pver, _rb), fut in futs:
                            ext = fut.result()
                            _prog_processed += 1
                            _parse_done += 1
                            if ext.parse_status == ParseStatus.PARTIAL:
                                _prog_partial += 1
                            elif ext.parse_status == ParseStatus.FAILED:
                                _prog_failed += 1
                            payload = serialize_extraction(ext)
                            if strip_fts_texts:
                                ext.identifiers_text = ""
                                ext.literals_text = ""
                            if stream_calls_from_cache:
                                ext.calls.clear()
                            newly_parsed[path] = ext
                            parsed_paths.add(path)
                            new_cache_rows.append((path, sha_v, lang, pver, payload))
                        if stream_cache_flush and len(new_cache_rows) >= 1000:
                            _flush_extraction_cache_batch()
                        _now_p = time.perf_counter()
                        if (_now_p - _prog_last_ts) >= 0.15:
                            _prog_last_ts = _now_p
                            _emit_prog(
                                _active_label,
                                "parsing",
                                discovered=_disc_total,
                                eligible=_elig_now,
                                processed=_prog_processed,
                                indexed=max(0, _prog_processed - _prog_failed),
                                partial=_prog_partial,
                                excluded=_excl_total,
                                failed=_prog_failed,
                                parse_total=_parse_total,
                                parse_processed=_parse_done,
                                stage_elapsed_ms=(_now_p - _parse_stage_t0) * 1000.0,
                                generation=last_ready_gen,
                            )
            else:
                for path, sha_v, lang, pver, raw_bytes in _load_parse_items(parse_specs):
                    _prog_processed += 1
                    _parse_done += 1
                    _check_pause_cancel(cancel_event, pause_event)
                    ext = _parse_single_file(path, raw_bytes, lang, registry)
                    if ext.parse_status == ParseStatus.PARTIAL:
                        _prog_partial += 1
                    elif ext.parse_status == ParseStatus.FAILED:
                        _prog_failed += 1
                    payload = serialize_extraction(ext)
                    if strip_fts_texts:
                        ext.identifiers_text = ""
                        ext.literals_text = ""
                    if stream_calls_from_cache:
                        ext.calls.clear()
                    newly_parsed[path] = ext
                    parsed_paths.add(path)
                    new_cache_rows.append((path, sha_v, lang, pver, payload))
                    _now_p = time.perf_counter()
                    if _prog_processed % 64 == 0 or (_now_p - _prog_last_ts) >= 0.15:
                        _prog_last_ts = _now_p
                        _emit_prog(
                            _active_label,
                            "parsing",
                            discovered=_disc_total,
                            eligible=_elig_now,
                            processed=_prog_processed,
                            indexed=max(0, _prog_processed - _prog_failed),
                            partial=_prog_partial,
                            excluded=_excl_total,
                            failed=_prog_failed,
                            parse_total=_parse_total,
                            parse_processed=_parse_done,
                            stage_elapsed_ms=(_now_p - _parse_stage_t0) * 1000.0,
                            generation=last_ready_gen,
                        )
            if stream_cache_flush and new_cache_rows:
                _flush_extraction_cache_batch()
            parsed_count = len(parsed_paths)
            reused_count = len(eligible_entries) - parsed_count
            timings["parse_and_extract"] = (time.perf_counter() - t0) * 1000.0
            _check_pause_cancel(
                cancel_event,
                pause_event,
                emit_paused=lambda: _emit_prog(
                    "PAUSED",
                    "before_resolve",
                    discovered=_disc_total,
                    processed=_prog_processed,
                    indexed=max(0, _prog_processed - _prog_failed),
                    partial=_prog_partial,
                    excluded=_excl_total,
                    failed=_prog_failed,
                    generation=last_ready_gen,
                ),
            )
            _emit_prog(
                "FINALIZING",
                "resolving_and_compiling",
                discovered=_disc_total,
                eligible=len(eligible_entries),
                processed=_prog_processed,
                indexed=max(0, _prog_processed - _prog_failed),
                partial=_prog_partial,
                excluded=_excl_total,
                failed=_prog_failed,
                generation=last_ready_gen,
            )

            _sync_fault(_fault_hook, "before_resolve")

            # Step 7: Build explicit ChangePlan & expand bounded dependency closure
            max_gen_row = conn.execute("SELECT COALESCE(MAX(gen), 0) FROM generations").fetchone()
            next_gen = max(last_ready_gen, int(max_gen_row[0]) if max_gen_row else 0) + 1

            change_plan, active_affected, new_surfaces = plan_and_expand_closure(
                ws_id=ws_id,
                last_ready_gen=last_ready_gen,
                inv=inv,
                changes=changes,
                new_base_commit=opts.base_commit,
                prev_policy_fp=prev_policy_fp,
                prev_base_commit=prev_base_commit,
                force_rebuild=force_rebuild,
                rebuild_threshold_ratio=pol.rebuild_threshold_ratio,
                conn=conn,
                newly_parsed=newly_parsed,
                eligible_entries=eligible_entries,
                total_eligible_override=total_eligible_fast,
                pkg_cfg_dirs_override=pkg_cfg_dirs_fast,
                partial_inventory=used_fast_dirty,
            )

            file_hashes = {p: str(e.sha256) for p, e in eligible_entries.items()}
            cfg_names = (
                "package.json",
                "tsconfig.json",
                "jsconfig.json",
                "pyproject.toml",
                "go.mod",
                "Cargo.toml",
            )
            pkg_cfg_dirs = (
                set(pkg_cfg_dirs_fast)
                if pkg_cfg_dirs_fast is not None
                else {
                    posixpath.dirname(p)
                    for p in eligible_entries
                    if posixpath.basename(p) in cfg_names
                }
            )
            pkg_cfg_dirs.add("")

            only_cochange = (
                change_plan.full_rebuild_reason is None
                and change_plan.expected_work_counts.get("cochange_only") == 1
            )
            body_only_plan: dict[str, Any] | None = None
            if (
                change_plan.full_rebuild_reason is None
                and not only_cochange
                and not history_changed
                and not scip_changed
                and not (eff_scip_enabled and eff_scip_path is not None)
                and last_ready_gen > 0
                and not change_plan.added_paths
                and not change_plan.removed_paths
                and not change_plan.moved_pairs
                and bool(change_plan.changed_paths)
                and active_affected == set(change_plan.changed_paths)
            ):
                body_only_plan = _prepare_body_only_fast_path(
                    conn,
                    active_affected,
                    newly_parsed,
                    new_surfaces,
                    eligible_entries,
                    registry,
                )

            cochange = CoChangeAnalysis([], inv.git_repo, False, None, 0, 0)
            extractions: dict[str, ExtractionResult] = {}
            sym_count_by_path: dict[str, int] = {}
            all_nodes: dict[str, GraphNode] = {}
            all_edges: list[GraphEdge] = []
            all_refs: list[ReferenceSite] = []
            new_deps: dict[str, set[str]] = {}
            ctx_table: SymbolTable | None = None
            full_call_ctx: tuple[SymbolTable, Any, dict[str, list[GraphNode]]] | None = None

            if only_cochange:
                timings["resolve"] = 0.0
                t0_co = time.perf_counter()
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
                timings["cochange"] = (time.perf_counter() - t0_co) * 1000.0
            elif body_only_plan is not None:
                extractions = {p: newly_parsed[p] for p in body_only_plan["paths"]}
                timings["resolve"] = 0.0
                timings["cochange"] = 0.0
            elif change_plan.full_rebuild_reason is not None:
                if used_fast_dirty:
                    used_fast_dirty = False
                    all_known_fast = None
                    inv = discover_inventory(
                        jail,
                        policy=pol,
                        registry=registry,
                        cache_dir=cdir,
                        retain_contents_max_bytes=_DISCOVERY_CONTENT_BUDGET_BYTES,
                        retain_text=False,
                        progress_callback=_disc_prog,
                    )
                    if inv.git_repo and observed_git_head is None:
                        observed_git_head, observed_git_dirty, observed_git_dirty_overflow = (
                            _collect_git_dirty_snapshot(jail.root)
                        )
                    changes, has_changes = classify_changes(
                        inv,
                        conn,
                        prev_policy_fp=prev_policy_fp,
                        prev_base_commit=prev_base_commit,
                        new_base_commit=opts.base_commit,
                        force=force_rebuild,
                    )
                    eligible_entries = {
                        e.path: e
                        for e in inv.entries
                        if e.status in (InventoryStatus.INDEXED, InventoryStatus.PARTIAL)
                        and e.sha256 is not None
                    }
                    fb_verified_dirs: set[str] = set()
                    if pol.pack_cas_blobs:
                        fb_batch: list[tuple[bytes, str | None]] = []
                        fb_bytes = 0
                        with write_transaction(conn):
                            for fb_p, fb_e in eligible_entries.items():
                                if fb_e.sha256 is None or cas.exists(fb_e.sha256):
                                    continue
                                if fb_p in inv.contents:
                                    fb_raw = inv.contents[fb_p][0]
                                else:
                                    fb_raw = jail.safe_open_read(
                                        fb_p,
                                        max_bytes=pol.max_file_bytes,
                                        retries=pol.read_retries,
                                        verified_dirs=fb_verified_dirs,
                                    ).data
                                fb_batch.append((fb_raw, fb_e.sha256))
                                fb_bytes += len(fb_raw)
                                if (
                                    len(fb_batch) >= _CAS_PACK_BATCH_FILES
                                    or fb_bytes >= _CAS_PACK_BATCH_BYTES
                                ):
                                    if cas.put_packed_batch(fb_batch, conn) > 0:
                                        wrote_cas = True
                                    fb_batch.clear()
                                    fb_bytes = 0
                            if fb_batch and cas.put_packed_batch(fb_batch, conn) > 0:
                                wrote_cas = True
                    else:
                        for fb_p, fb_e in eligible_entries.items():
                            if fb_e.sha256 is None or cas.exists(fb_e.sha256):
                                continue
                            if fb_p in inv.contents:
                                fb_raw = inv.contents[fb_p][0]
                            else:
                                fb_raw = jail.safe_open_read(
                                    fb_p,
                                    max_bytes=pol.max_file_bytes,
                                    retries=pol.read_retries,
                                    verified_dirs=fb_verified_dirs,
                                ).data
                            cas.put_bytes(fb_raw, expected_sha256=fb_e.sha256, fsync_each=False)
                            wrote_cas = True
                    if wrote_cas:
                        cas.flush_storage()
                    file_hashes = {p: str(e.sha256) for p, e in eligible_entries.items()}
                    pkg_cfg_dirs = {
                        posixpath.dirname(p)
                        for p in eligible_entries
                        if posixpath.basename(p) in cfg_names
                    }
                    pkg_cfg_dirs.add("")
                # Full resolution build (cold index, >30% rewrite, policy or root config change)
                t0_load = time.perf_counter()
                extractions = load_cached_extractions_for_paths(
                    conn,
                    set(eligible_entries),
                    eligible_entries,
                    registry,
                    newly_parsed,
                    cas,
                    _parse_single_file,
                )
                if strip_fts_texts:
                    for ext_item in extractions.values():
                        if ext_item.identifiers_text or ext_item.literals_text:
                            ext_item.identifiers_text = ""
                            ext_item.literals_text = ""
                        if stream_calls_from_cache and ext_item.calls:
                            ext_item.calls.clear()
                timings["parse_and_extract"] += (time.perf_counter() - t0_load) * 1000.0

                resolve_contents: dict[str, tuple[bytes, object]] = {}
                for path, entry in eligible_entries.items():
                    if posixpath.basename(path) not in cfg_names:
                        continue
                    if path in inv.contents:
                        resolve_contents[path] = inv.contents[path]
                    elif entry.sha256 is not None:
                        resolve_contents[path] = (cas.recover_bytes(entry.sha256), None)

                t0_res = time.perf_counter()
                table = build_symbol_table(extractions, resolve_contents, file_hashes, next_gen)
                imp_res = resolve_all_imports(table, resolve_contents, file_hashes, next_gen)
                resolve_contents.clear()
                inh_edges, supers_map = build_inheritance_edges(
                    table, imp_res, file_hashes, next_gen
                )
                call_res = CallResolutionResult()
                full_call_ctx = (table, imp_res, supers_map)
                web_res = resolve_web_relationships(table, imp_res, file_hashes, next_gen)
                data_res = resolve_data_access(table, file_hashes, next_gen)
                ctx_table = table
                timings["resolve"] = (time.perf_counter() - t0_res) * 1000.0

                t0_co = time.perf_counter()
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
                timings["cochange"] = (time.perf_counter() - t0_co) * 1000.0

                all_nodes.update(table.nodes)
                all_nodes.update(web_res.route_nodes)
                all_nodes.update(data_res.data_nodes)
                all_edges = (
                    table.contains_edges
                    + imp_res.edges
                    + inh_edges
                    + web_res.edges
                    + data_res.edges
                    + cochange.edges
                )
                all_refs = [
                    r
                    for r in (imp_res.refs + web_res.refs)
                    if should_persist_ref_tier(r.resolution_status)
                ]
                for p, ext in extractions.items():
                    if p not in new_surfaces:
                        new_surfaces[p] = compute_file_surface(
                            p, ext, pkg_dir=_nearest_dir_from_set(p, pkg_cfg_dirs)
                        )
                eff_routes_by_file: dict[str, set[str]] = {}
                for rn in web_res.route_nodes.values():
                    if rn.file_path:
                        m_s = str(rn.metadata.get("method", ""))
                        p_s = str(rn.metadata.get("path_template", ""))
                        if m_s and p_s:
                            eff_routes_by_file.setdefault(rn.file_path, set()).add(f"{m_s}:{p_s}")
                for fp, rset in eff_routes_by_file.items():
                    if fp in new_surfaces:
                        sf_old = new_surfaces[fp]
                        merged_r = tuple(sorted(set(sf_old.routes) | rset))
                        if merged_r != sf_old.routes:
                            new_surfaces[fp] = FileSurface(
                                file_path=sf_old.file_path,
                                exports_digest=sf_old.exports_digest,
                                decl_lines_digest=sf_old.decl_lines_digest,
                                free_names=sf_old.free_names,
                                routes=merged_r,
                                data_keys=sf_old.data_keys,
                                cfg_dir=sf_old.cfg_dir,
                                mount_targets=sf_old.mount_targets,
                            )
                new_deps = collect_file_lookup_deps(
                    target_paths=None,
                    table=table,
                    imp_res=imp_res,
                    call_res=call_res,
                    web_res=web_res,
                    data_res=data_res,
                    edges=all_edges,
                )
                del web_res, data_res, inh_edges
                sym_count_by_path = {
                    p_sc: len(ext_sc.symbols) for p_sc, ext_sc in extractions.items()
                }
                if strip_fts_texts:
                    for ext_rel in extractions.values():
                        ext_rel.symbols.clear()
                        ext_rel.imports.clear()
                        ext_rel.exports.clear()
                        ext_rel.ui_facts.clear()
                        ext_rel.http_facts.clear()
                        ext_rel.data_facts.clear()
                    gc.collect()
            else:
                if deferred_fast_cfg_load:
                    pkg_cfg_dirs_loaded, cfg_entries_loaded = _load_fast_pkg_configs()
                    pkg_cfg_dirs.update(pkg_cfg_dirs_loaded)
                    for cp, cent in cfg_entries_loaded.items():
                        if cp not in eligible_entries:
                            eligible_entries[cp] = cent
                            if cent.sha256 is not None:
                                file_hashes[cp] = cent.sha256
                # Surgical bounded delta resolution over `active_affected` + outbound `ctx_paths`
                cfg_contents: dict[str, tuple[bytes, object]] = {}
                for path, entry in eligible_entries.items():
                    if posixpath.basename(path) in cfg_names:
                        if path in inv.contents:
                            cfg_contents[path] = inv.contents[path]
                        elif entry.sha256 is not None:
                            cfg_contents[path] = (cas.recover_bytes(entry.sha256), None)

                if used_fast_dirty and (
                    any(k != ChangeKind.MODIFIED for k in changes.values())
                    or bool(active_affected - set(newly_parsed))
                    or any(
                        bool(newly_parsed[p].imports)
                        for p in active_affected
                        if p in newly_parsed
                    )
                ):
                    all_known_fast = {
                        str(r[0]) for r in conn.execute("SELECT path FROM files").fetchall()
                    }
                    for p_chg, ck_chg in changes.items():
                        if ck_chg == ChangeKind.DELETED:
                            all_known_fast.discard(p_chg)
                        elif p_chg in dirty_eligible:
                            all_known_fast.add(p_chg)

                ctx_paths = gather_context_paths_for_delta(
                    conn,
                    active_affected,
                    eligible_entries,
                    newly_parsed=newly_parsed,
                    cfg_contents=cfg_contents,
                    all_known_override=all_known_fast,
                )
                if used_fast_dirty:
                    missing_ctx = {
                        p for p in (ctx_paths | active_affected) if p not in eligible_entries
                    }
                    if all_known_fast is not None:
                        missing_ctx &= all_known_fast
                    if missing_ctx:
                        loaded_ctx = _load_file_entries_by_paths(conn, missing_ctx)
                        eligible_entries.update(loaded_ctx)
                        for lp, lent in loaded_ctx.items():
                            if lent.sha256 is not None:
                                file_hashes[lp] = lent.sha256
                t0_load = time.perf_counter()
                extractions = load_cached_extractions_for_paths(
                    conn,
                    ctx_paths,
                    eligible_entries,
                    registry,
                    newly_parsed,
                    cas,
                    _parse_single_file,
                )
                timings["parse_and_extract"] += (time.perf_counter() - t0_load) * 1000.0

                ctx_hashes = {p: file_hashes[p] for p in ctx_paths if p in file_hashes}
                ctx_contents: dict[str, tuple[bytes, object]] = dict(cfg_contents)

                all_known = all_known_fast if all_known_fast is not None else set(eligible_entries)
                removed_set = set(change_plan.removed_paths)
                excluded_sql = active_affected | removed_set

                t0_res = time.perf_counter()
                table = build_symbol_table(extractions, ctx_contents, ctx_hashes, next_gen)
                imp_res = resolve_all_imports(
                    table,
                    ctx_contents,
                    ctx_hashes,
                    next_gen,
                    known_files=all_known,
                    target_files=None,
                )
                inh_edges, supers_map = build_inheritance_edges(
                    table, imp_res, ctx_hashes, next_gen, target_files=active_affected
                )
                short_lookup = make_staged_short_name_lookup(conn, table, excluded_sql)
                route_lookup = make_staged_external_routes_lookup(conn, excluded_sql)
                call_res = resolve_all_calls(
                    table,
                    imp_res,
                    supers_map,
                    ctx_hashes,
                    next_gen,
                    target_files=active_affected,
                    global_short_lookup=short_lookup,
                )
                web_res = resolve_web_relationships(
                    table,
                    imp_res,
                    ctx_hashes,
                    next_gen,
                    target_files=active_affected,
                    external_routes_lookup=route_lookup,
                )
                data_res = resolve_data_access(
                    table, ctx_hashes, next_gen, target_files=active_affected
                )
                ctx_table = table
                timings["resolve"] = (time.perf_counter() - t0_res) * 1000.0

                if history_changed and pol.cochange_enabled:
                    t0_co = time.perf_counter()
                    cochange = mine_git_cochange(
                        jail.root,
                        all_known,
                        base_commit=opts.base_commit,
                        max_files_per_commit=pol.cochange_max_files_per_commit,
                        min_cooccurrence=pol.cochange_min_cooccurrence,
                        top_partners=pol.cochange_top_partners,
                        generation=next_gen,
                    )
                    timings["cochange"] = (time.perf_counter() - t0_co) * 1000.0
                else:
                    timings["cochange"] = 0.0

                all_nodes.update(table.nodes)
                all_nodes.update(web_res.route_nodes)
                all_nodes.update(data_res.data_nodes)
                imp_edges_filtered = [e for e in imp_res.edges if e.source_file in active_affected]
                imp_refs_filtered = [
                    r
                    for r in imp_res.refs
                    if r.source_file in active_affected
                    and should_persist_ref_tier(r.resolution_status)
                ]
                contains_filtered = [
                    e for e in table.contains_edges if e.source_file in active_affected
                ]
                all_edges = (
                    contains_filtered
                    + imp_edges_filtered
                    + inh_edges
                    + call_res.edges
                    + web_res.edges
                    + data_res.edges
                    + cochange.edges
                )
                all_refs = [
                    r
                    for r in (imp_refs_filtered + call_res.refs + web_res.refs)
                    if should_persist_ref_tier(r.resolution_status)
                ]
                for p in active_affected:
                    if p in extractions and p not in new_surfaces:
                        new_surfaces[p] = compute_file_surface(
                            p, extractions[p], pkg_dir=_nearest_dir_from_set(p, pkg_cfg_dirs)
                        )
                eff_routes_by_file_d: dict[str, set[str]] = {}
                for rn in web_res.route_nodes.values():
                    if rn.file_path:
                        m_s = str(rn.metadata.get("method", ""))
                        p_s = str(rn.metadata.get("path_template", ""))
                        if m_s and p_s:
                            eff_routes_by_file_d.setdefault(rn.file_path, set()).add(
                                f"{m_s}:{p_s}"
                            )
                for fp, rset in eff_routes_by_file_d.items():
                    if fp in new_surfaces:
                        sf_old = new_surfaces[fp]
                        merged_r = tuple(sorted(set(sf_old.routes) | rset))
                        if merged_r != sf_old.routes:
                            new_surfaces[fp] = FileSurface(
                                file_path=sf_old.file_path,
                                exports_digest=sf_old.exports_digest,
                                decl_lines_digest=sf_old.decl_lines_digest,
                                free_names=sf_old.free_names,
                                routes=merged_r,
                                data_keys=sf_old.data_keys,
                                cfg_dir=sf_old.cfg_dir,
                                mount_targets=sf_old.mount_targets,
                            )
                new_deps = collect_file_lookup_deps(
                    target_paths=active_affected,
                    table=table,
                    imp_res=imp_res,
                    call_res=call_res,
                    web_res=web_res,
                    data_res=data_res,
                    edges=all_edges,
                )

            # Detect mid-run mutations on newly parsed paths so stale bytes aren't marked verified
            mid_run_dirty = 0
            for path in parsed_paths:
                entry = eligible_entries[path]
                try:
                    st_now = os.lstat(jail.root / path)
                    if st_now.st_size != entry.size or st_now.st_mtime_ns != entry.mtime_ns:
                        mid_run_dirty += 1
                except OSError:
                    mid_run_dirty += 1
            freshness_str = "stale" if mid_run_dirty > 0 else "verified"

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
            now_iso = _now_iso()
            partial_cnt_final = sum(
                1 for e in final_inventory if e.status == InventoryStatus.PARTIAL
            )
            degraded_final = (
                ["mid_run_mutation_detected"] if mid_run_dirty > 0 else []
            )
            defer_full_scip = (
                full_call_ctx is not None
                and eff_scip_enabled
                and eff_scip_path is not None
            )
            scip_res_full = (
                import_scip_artifact(
                    scip_path=eff_scip_path,
                    workspace_root=jail.root,
                    file_hashes=file_hashes,
                    read_source_bytes=lambda rp: (
                        inv.contents[rp][0]
                        if rp in inv.contents
                        else cas.recover_bytes(file_hashes[rp])
                    ),
                    static_refs_by_span={
                        (rf.source_file, rf.byte_start): (rf.ref_key, rf.target_key)
                        for rf in all_refs
                    },
                    static_symbol_keys={k: k for k in all_nodes},
                )
                if (eff_scip_enabled and eff_scip_path is not None and not defer_full_scip)
                else ScipImportResult(
                    provider_state="disabled",
                    provider_version="none",
                    artifact_sha256=None,
                )
            )
            eff_admitted_count = (
                total_eligible_fast if total_eligible_fast is not None else len(eligible_entries)
            )
            caps_dict: dict[str, Any] = {
                "lexical": True,
                "structural": True,
                "lexical_ready": True,
                "structural_ready": True,
                "inventory_complete": True,
                "admitted_count": eff_admitted_count,
                "searchable_count": eff_admitted_count,
                "partial_count": partial_cnt_final,
                "skipped_stages": [],
                "degraded_reasons": degraded_final,
                "source_scope": "saved_files",
                "scip": scip_res_full.provider_state == "active",
                "scip_sha256": cur_scip_sha,
                "scip_stats": scip_res_full.stats,
                "history_key": cur_history_key,
                "git_head": observed_git_head,
                "git_dirty_paths": observed_git_dirty,
                "git_dirty_overflow": observed_git_dirty_overflow,
                "sync_start_ns": sync_start_ns,
                "member_versions": member_versions,
            }
            caps_json = json.dumps(caps_dict, sort_keys=True)
            nodes_meta_null = table_col_is_nullable(conn, "nodes", "metadata_json")
            refs_ev_null = table_col_is_nullable(conn, "refs", "evidence_json")
            edges_meta_null = table_col_is_nullable(conn, "edges", "metadata_json")
            cold_chunked = (
                change_plan.full_rebuild_reason is not None
                and last_ready_gen == 0
                and _fault_hook is None
                and len(eligible_entries) >= 1000
            )
            cold_bulk_mode = False
            if cold_chunked:
                from ontograph.storage.schema import BULK_SECONDARY_INDEXES

                conn.execute("PRAGMA foreign_keys = OFF")
                conn.execute("PRAGMA cache_size = -65536")
                conn.execute("PRAGMA wal_autocheckpoint = 16000")
                with write_transaction(conn):
                    for idx_name, _ in BULK_SECONDARY_INDEXES:
                        conn.execute(f"DROP INDEX IF EXISTS {idx_name}")
                cold_bulk_mode = True
            bo_parse_status_changed = False
            wc: dict[str, int] = {
                "files_scanned": inv.directories_scanned,
                "files_opened": inv.files_opened,
                "bytes_read": inv.bytes_read,
                "bytes_hashed": inv.bytes_hashed,
                "sources_parsed": parsed_count,
                "refs_revisited": len(all_refs),
                "sql_inventory_touched": 0,
                "sql_files_touched": 0,
                "sql_fts_touched": 0,
                "sql_nodes_inserted": 0,
                "sql_nodes_updated": 0,
                "sql_nodes_deleted": 0,
                "sql_refs_inserted": 0,
                "sql_refs_updated": 0,
                "sql_refs_deleted": 0,
                "sql_edges_inserted": 0,
                "sql_edges_updated": 0,
                "sql_edges_deleted": 0,
            }
            with write_transaction(conn):
                persist_scip_evidence(conn, scip_res_full)
                conn.execute(
                    "INSERT INTO workspaces(workspace_id, canonical_root, "
                    "schema_version, ready_gen, updated_at, lexical_ready, structural_ready, "
                    "provider_state, freshness, source_scope, dirty_count, last_reconcile, "
                    "degraded_reasons) "
                    "VALUES (?, ?, ?, ?, ?, 1, 1, ?, ?, 'saved_files', ?, ?, ?) "
                    "ON CONFLICT(workspace_id) DO UPDATE SET "
                    "schema_version = excluded.schema_version, "
                    "updated_at = excluded.updated_at, "
                    "lexical_ready = 1, "
                    "structural_ready = 1, "
                    "provider_state = excluded.provider_state, "
                    "freshness = excluded.freshness, "
                    "dirty_count = excluded.dirty_count, "
                    "last_reconcile = excluded.last_reconcile, "
                    "degraded_reasons = excluded.degraded_reasons",
                    (
                        ws_id,
                        str(jail.root),
                        SCHEMA_VERSION,
                        last_ready_gen,
                        now_iso,
                        scip_res_full.provider_state,
                        freshness_str,
                        mid_run_dirty,
                        now_iso,
                        json.dumps(degraded_final),
                    ),
                )
                conn.execute(
                    "INSERT INTO generations(gen, workspace_id, parent_gen, state, "
                    "graph_dir, manifest_sha256, policy_fingerprint, base_commit, created_at, "
                    "capabilities_json) "
                    "VALUES (?, ?, ?, 'STAGING', ?, '', ?, ?, ?, ?) "
                    "ON CONFLICT(gen) DO UPDATE SET "
                    "parent_gen = excluded.parent_gen, state = 'STAGING', "
                    "graph_dir = excluded.graph_dir, manifest_sha256 = '', "
                    "policy_fingerprint = excluded.policy_fingerprint, "
                    "base_commit = excluded.base_commit, created_at = excluded.created_at, "
                    "capabilities_json = excluded.capabilities_json",
                    (
                        next_gen,
                        ws_id,
                        last_ready_gen,
                        str(graph_dir),
                        inv.policy_fingerprint,
                        opts.base_commit,
                        now_iso,
                        caps_json,
                    ),
                )

                # Cache newly parsed ExtractionResults
                if new_cache_rows:
                    conn.executemany(
                        "INSERT OR REPLACE INTO extraction_cache"
                        "(path, sha256, language, parser_version, payload) VALUES (?, ?, ?, ?, ?)",
                        new_cache_rows,
                    )

                if only_cochange:
                    del_cur = conn.execute(
                        "DELETE FROM edges WHERE family = ?",
                        (int(RelationFamily.CO_CHANGE),),
                    )
                    wc["sql_edges_deleted"] = int(del_cur.rowcount or 0)
                    node_key_to_id = {
                        str(r[1]): int(r[0])
                        for r in conn.execute(
                            "SELECT node_id, symbol_key FROM nodes WHERE kind = ?",
                            (int(NodeKind.FILE),),
                        ).fetchall()
                    }
                    co_rows = [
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
                            encode_slim_json(ed.metadata, nullable=edges_meta_null),
                        )
                        for ed in cochange.edges
                        if ed.src_key in node_key_to_id and ed.dst_key in node_key_to_id
                    ]
                    if co_rows:
                        conn.executemany(
                            "INSERT OR REPLACE INTO edges(edge_key, src_id, dst_id, family, "
                            "subtype, confidence, provenance, resolution_tier, trusted, "
                            "source_file, byte_start, byte_end, line_start, line_end, "
                            "source_sha256, generation, metadata_json) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            co_rows,
                        )
                        wc["sql_edges_inserted"] = len(co_rows)
                    conn.execute(
                        "INSERT OR REPLACE INTO generation_sources(gen, path, sha256) "
                        "SELECT ?, path, sha256 FROM files",
                        (next_gen,),
                    )
                elif change_plan.full_rebuild_reason is not None:
                    # Full cold / threshold rebuild (batched + streaming calls to bound RAM)
                    conn.execute("DELETE FROM inventory")
                    for inv_off in range(0, len(final_inventory), _SQL_BATCH_ROWS):
                        conn.executemany(
                            "INSERT INTO inventory(path, entry_kind, status, reason, language, "
                            "support_level, size, mtime_ns, sha256, parse_status, git_tracked, "
                            "is_binary, encoding, encoding_reliable, line_ending, generation, "
                            "policy_version) "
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
                                for e in final_inventory[inv_off : inv_off + _SQL_BATCH_ROWS]
                            ],
                        )
                    wc["sql_inventory_touched"] = len(final_inventory)
                    final_inventory.clear()

                    existing_file_rows: dict[str, tuple[int, str, str]] = {
                        str(r[1]): (int(r[0]), str(r[2]), str(r[3]))
                        for r in conn.execute(
                            "SELECT file_id, path, sha256, language FROM files"
                        ).fetchall()
                    }
                    for old_path, (fid, _old_sha, _old_lang) in existing_file_rows.items():
                        if old_path not in eligible_entries:
                            delete_fts_document(conn, fid)
                            conn.execute("DELETE FROM files WHERE file_id = ?", (fid,))
                            wc["sql_files_touched"] += 1
                            wc["sql_fts_touched"] += 1

                    blob_rows: list[tuple[Any, ...]] = []
                    new_file_rows: list[tuple[Any, ...]] = []
                    upd_file_rows: list[tuple[Any, ...]] = []
                    file_id_map: dict[str, int] = {}
                    fts_updates: list[tuple[int, str, InventoryEntry]] = []
                    for path in sorted(eligible_entries):
                        entry = eligible_entries[path]
                        ext = extractions[path]
                        assert entry.sha256 is not None
                        pstat_str = str(ext.parse_status)
                        stored_sz = cas.stored_size(entry.sha256)
                        blob_rows.append(
                            (
                                entry.sha256,
                                entry.size,
                                stored_sz if stored_sz is not None else entry.size,
                                entry.encoding or "utf-8",
                                int(entry.encoding_reliable),
                                entry.line_ending or "none",
                                None,
                                next_gen,
                            )
                        )
                        if path in existing_file_rows:
                            fid, old_sha, old_lang = existing_file_rows[path]
                            file_id_map[path] = fid
                            cur_lang = entry.language or "text"
                            upd_file_rows.append(
                                (
                                    cur_lang,
                                    entry.sha256,
                                    entry.size,
                                    entry.mtime_ns,
                                    pstat_str,
                                    next_gen,
                                    entry.encoding or "utf-8",
                                    int(entry.encoding_reliable),
                                    entry.line_ending or "none",
                                    fid,
                                )
                            )
                            if (
                                old_sha != entry.sha256
                                or old_lang != cur_lang
                                or path in parsed_paths
                                or force_rebuild
                            ):
                                fts_updates.append((fid, path, entry))
                        else:
                            new_file_rows.append(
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
                                )
                            )

                    for b_off in range(0, len(blob_rows), _SQL_BATCH_ROWS):
                        conn.executemany(
                            "INSERT OR IGNORE INTO source_blobs(sha256, size, compressed_size, "
                            "encoding, encoding_reliable, line_ending, bom, ref_count, "
                            "created_gen) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)",
                            blob_rows[b_off : b_off + _SQL_BATCH_ROWS],
                        )
                    blob_rows.clear()
                    if upd_file_rows:
                        for u_off in range(0, len(upd_file_rows), _SQL_BATCH_ROWS):
                            conn.executemany(
                                "UPDATE files SET language=?, sha256=?, size=?, mtime_ns=?, "
                                "parse_status=?, generation=?, encoding=?, encoding_reliable=?, "
                                "line_ending=? WHERE file_id=?",
                                upd_file_rows[u_off : u_off + _SQL_BATCH_ROWS],
                            )
                        wc["sql_files_touched"] += len(upd_file_rows)
                        upd_file_rows.clear()
                    if new_file_rows:
                        for n_off in range(0, len(new_file_rows), _SQL_BATCH_ROWS):
                            conn.executemany(
                                "INSERT INTO files(path, language, sha256, size, mtime_ns, "
                                "parse_status, generation, encoding, encoding_reliable, "
                                "line_ending) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                new_file_rows[n_off : n_off + _SQL_BATCH_ROWS],
                            )
                        wc["sql_files_touched"] += len(new_file_rows)
                        new_file_rows.clear()
                        inserted_map = {
                            str(r[1]): int(r[0])
                            for r in conn.execute("SELECT file_id, path FROM files").fetchall()
                        }
                        for path in sorted(eligible_entries):
                            if path not in file_id_map:
                                fid_new = inserted_map[path]
                                file_id_map[path] = fid_new
                                fts_updates.append((fid_new, path, eligible_entries[path]))
                        inserted_map.clear()

                    use_bulk_fts = (
                        last_ready_gen == 0 and not existing_file_rows and bool(fts_updates)
                    )
                    fts_chunk_since_commit = 0
                    for fts_off in range(0, len(fts_updates), _FTS_BATCH_FILES):
                        fts_slice = fts_updates[fts_off : fts_off + _FTS_BATCH_FILES]
                        cached_fts_map: dict[str, tuple[str, str]] = {}
                        if strip_fts_texts:
                            slice_paths = [p_f for _, p_f, _ in fts_slice]
                            ph_f = ",".join("?" for _ in slice_paths)
                            wanted_pks: dict[str, tuple[str, str, str]] = {}
                            for _, p_f, e_f in fts_slice:
                                l_f = e_f.language or "text"
                                sp_f = registry.get(l_f)
                                pv_f = sp_f.parser_version if sp_f else "builtin"
                                wanted_pks[p_f] = (str(e_f.sha256), l_f, pv_f)
                            for r_fc in conn.execute(
                                f"SELECT path, sha256, language, parser_version, payload "
                                f"FROM extraction_cache WHERE path IN ({ph_f})",
                                slice_paths,
                            ).fetchall():
                                rp_fc = str(r_fc[0])
                                key_fc = (str(r_fc[1]), str(r_fc[2]), str(r_fc[3]))
                                if key_fc == wanted_pks.get(rp_fc):
                                    cached_fts_map[rp_fc] = extract_fts_texts_from_blob(
                                        bytes(r_fc[4])
                                    )
                        if use_bulk_fts:
                            bulk_rows: list[tuple[int, str, str, str, str]] = []
                            for fid, path, entry in fts_slice:
                                sym_n = sym_count_by_path.get(path, len(extractions[path].symbols))
                                if is_pure_data_fts_excluded(entry.size, sym_n):
                                    continue
                                if path in cached_fts_map:
                                    id_txt, lit_txt = cached_fts_map[path]
                                else:
                                    ext_f = extractions[path]
                                    id_txt = ext_f.identifiers_text
                                    lit_txt = ext_f.literals_text
                                if path in inv.contents:
                                    raw_bytes, obs = inv.contents[path]
                                    body_txt = (
                                        obs.text
                                        if obs.text is not None
                                        else _decode_source_bytes(raw_bytes, entry.encoding)
                                    )
                                else:
                                    assert entry.sha256 is not None
                                    body_txt = _decode_source_bytes(
                                        cas.recover_bytes(entry.sha256), entry.encoding
                                    )
                                bulk_rows.append((fid, path, id_txt, lit_txt, body_txt))
                            bulk_insert_fts_documents(conn, bulk_rows)
                            wc["sql_fts_touched"] += len(bulk_rows)
                            bulk_rows.clear()
                        else:
                            for fid, path, entry in fts_slice:
                                sym_n = sym_count_by_path.get(path, len(extractions[path].symbols))
                                if is_pure_data_fts_excluded(entry.size, sym_n):
                                    delete_fts_document(conn, fid)
                                    continue
                                if path in cached_fts_map:
                                    id_txt, lit_txt = cached_fts_map[path]
                                else:
                                    ext_f = extractions[path]
                                    id_txt = ext_f.identifiers_text
                                    lit_txt = ext_f.literals_text
                                if path in inv.contents:
                                    raw_bytes, obs = inv.contents[path]
                                    body_txt = (
                                        obs.text
                                        if obs.text is not None
                                        else _decode_source_bytes(raw_bytes, entry.encoding)
                                    )
                                else:
                                    assert entry.sha256 is not None
                                    body_txt = _decode_source_bytes(
                                        cas.recover_bytes(entry.sha256), entry.encoding
                                    )
                                upsert_fts_document(conn, fid, path, id_txt, lit_txt, body_txt)
                                wc["sql_fts_touched"] += 1
                        fts_chunk_since_commit += len(fts_slice)
                        if cold_chunked and fts_chunk_since_commit >= 4000:
                            conn.execute("COMMIT")
                            conn.execute("BEGIN IMMEDIATE")
                            fts_chunk_since_commit = 0
                    fts_updates.clear()
                    if cold_chunked:
                        conn.execute("COMMIT")
                        conn.execute("BEGIN IMMEDIATE")

                    conn.execute(
                        "INSERT OR REPLACE INTO generation_sources(gen, path, sha256) "
                        "SELECT ?, path, sha256 FROM files",
                        (next_gen,),
                    )

                    conn.execute("DELETE FROM edges")
                    conn.execute("DELETE FROM refs")
                    conn.execute("DELETE FROM nodes")

                    sorted_nodes = sorted(
                        (nd for nd in all_nodes.values() if nd.kind != NodeKind.UNRESOLVED),
                        key=lambda nd: (int(nd.kind), nd.symbol_key),
                    )
                    for nd_off in range(0, len(sorted_nodes), _SQL_BATCH_ROWS):
                        conn.executemany(
                            "INSERT INTO nodes(symbol_key, file_id, file_path, kind, subtype, "
                            "qualname, short_name, signature, byte_start, byte_end, line_start, "
                            "line_end, metadata_json) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                                    encode_slim_json(
                                        nd.metadata,
                                        nullable=nodes_meta_null,
                                        strip_default_reliability=(nd.kind == NodeKind.SYMBOL),
                                    ),
                                )
                                for nd in sorted_nodes[nd_off : nd_off + _SQL_BATCH_ROWS]
                            ],
                        )
                    wc["sql_nodes_inserted"] = len(sorted_nodes)
                    sorted_nodes.clear()
                    all_nodes.clear()

                    node_key_to_id = {}
                    for r_nd in conn.execute("SELECT node_id, symbol_key, kind FROM nodes"):
                        if int(r_nd[2]) != int(NodeKind.UNRESOLVED):
                            node_key_to_id[str(r_nd[1])] = int(r_nd[0])

                    ref_batch: list[tuple[Any, ...]] = []
                    refs_written = 0
                    for rf in all_refs:
                        if (
                            rf.source_file not in file_id_map
                            or not should_persist_ref_tier(rf.resolution_status)
                        ):
                            continue
                        ref_batch.append(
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
                                (
                                    rf.target_key
                                    if rf.target_key and not rf.target_key.startswith("unres:")
                                    else None
                                ),
                                rf.confidence,
                                rf.provenance,
                                encode_slim_json(
                                    rf.evidence,
                                    nullable=refs_ev_null,
                                    drop_keys=("target_file", "target_line"),
                                ),
                            )
                        )
                        if len(ref_batch) >= _SQL_BATCH_ROWS:
                            conn.executemany(
                                "INSERT OR IGNORE INTO refs(ref_key, owner_node_id, owner_key, "
                                "source_file_id, source_file, raw_name, kind, byte_start, "
                                "byte_end, line_start, line_end, receiver_expr, arity, "
                                "resolution_status, target_node_id, target_key, confidence, "
                                "provenance, evidence_json) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                ref_batch,
                            )
                            refs_written += len(ref_batch)
                            ref_batch.clear()
                    if ref_batch:
                        conn.executemany(
                            "INSERT OR IGNORE INTO refs(ref_key, owner_node_id, owner_key, "
                            "source_file_id, source_file, raw_name, kind, byte_start, byte_end, "
                            "line_start, line_end, receiver_expr, arity, resolution_status, "
                            "target_node_id, target_key, confidence, provenance, evidence_json) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            ref_batch,
                        )
                        refs_written += len(ref_batch)
                        ref_batch.clear()
                    all_refs.clear()
                    wc["sql_refs_inserted"] = refs_written

                    edge_batch: list[tuple[Any, ...]] = []
                    edges_written = 0
                    _edge_upsert_sql = (
                        "INSERT INTO edges(edge_key, src_id, dst_id, family, subtype, "
                        "confidence, provenance, resolution_tier, trusted, source_file, "
                        "byte_start, byte_end, line_start, line_end, source_sha256, "
                        "generation, metadata_json) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(edge_key) DO UPDATE SET "
                        "src_id=excluded.src_id, dst_id=excluded.dst_id, "
                        "family=excluded.family, subtype=excluded.subtype, "
                        "confidence=excluded.confidence, provenance=excluded.provenance, "
                        "resolution_tier=excluded.resolution_tier, trusted=excluded.trusted, "
                        "source_file=excluded.source_file, byte_start=excluded.byte_start, "
                        "byte_end=excluded.byte_end, line_start=excluded.line_start, "
                        "line_end=excluded.line_end, source_sha256=excluded.source_sha256, "
                        "generation=excluded.generation, metadata_json=excluded.metadata_json "
                        "WHERE excluded.confidence > edges.confidence"
                    )
                    for ed in all_edges:
                        if ed.src_key not in node_key_to_id or ed.dst_key not in node_key_to_id:
                            continue
                        edge_batch.append(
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
                                encode_slim_json(ed.metadata, nullable=edges_meta_null),
                            )
                        )
                        if len(edge_batch) >= _SQL_BATCH_ROWS:
                            conn.executemany(_edge_upsert_sql, edge_batch)
                            edges_written += len(edge_batch)
                            edge_batch.clear()
                    if edge_batch:
                        conn.executemany(_edge_upsert_sql, edge_batch)
                        edges_written += len(edge_batch)
                        edge_batch.clear()
                    all_edges.clear()
                    wc["sql_edges_inserted"] = edges_written
                    if cold_chunked:
                        conn.execute("COMMIT")
                        conn.execute("BEGIN IMMEDIATE")
                        gc.collect()

                    if full_call_ctx is not None:
                        t0_calls = time.perf_counter()
                        c_table, c_imp_res, c_supers = full_call_ctx
                        call_batch_idx = 0

                        def _load_calls_batch(
                            batch_paths: list[str],
                        ) -> dict[str, list[ExtractedCall]]:
                            out_calls: dict[str, list[ExtractedCall]] = {}
                            if not batch_paths:
                                return out_calls
                            wanted_cb: dict[str, tuple[str, str, str]] = {}
                            for bp_c in batch_paths:
                                ent_c = eligible_entries.get(bp_c)
                                if ent_c is None or ent_c.sha256 is None:
                                    continue
                                lang_c = ent_c.language or "text"
                                sp_c = registry.get(lang_c)
                                pver_c = sp_c.parser_version if sp_c else "builtin"
                                wanted_cb[bp_c] = (ent_c.sha256, lang_c, pver_c)
                            for c_off in range(0, len(batch_paths), 400):
                                ch_c = batch_paths[c_off : c_off + 400]
                                ph_c = ",".join("?" for _ in ch_c)
                                for r_cb in conn.execute(
                                    f"SELECT path, sha256, language, parser_version, payload "
                                    f"FROM extraction_cache WHERE path IN ({ph_c})",
                                    ch_c,
                                ).fetchall():
                                    rp_cb = str(r_cb[0])
                                    key_cb = (str(r_cb[1]), str(r_cb[2]), str(r_cb[3]))
                                    if key_cb == wanted_cb.get(rp_cb):
                                        out_calls[rp_cb] = extract_calls_from_blob(bytes(r_cb[4]))
                            return out_calls

                        for batch in iter_resolved_call_batches(
                            c_table,
                            c_imp_res,
                            c_supers,
                            file_hashes,
                            next_gen,
                            batch_size=500,
                            include_unresolved=False,
                            release_calls=strip_fts_texts,
                            calls_loader=_load_calls_batch if stream_calls_from_cache else None,
                        ):
                            call_batch_idx += 1
                            if batch.refs:
                                b_dedup_refs: dict[str, ReferenceSite] = {
                                    r.ref_key: r
                                    for r in batch.refs
                                    if should_persist_ref_tier(r.resolution_status)
                                }
                                b_ref_rows = [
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
                                        (
                                            node_key_to_id.get(rf.target_key)
                                            if rf.target_key
                                            else None
                                        ),
                                        (
                                            rf.target_key
                                            if (
                                                rf.target_key
                                                and not rf.target_key.startswith("unres:")
                                            )
                                            else None
                                        ),
                                        rf.confidence,
                                        rf.provenance,
                                        encode_slim_json(
                                            rf.evidence,
                                            nullable=refs_ev_null,
                                            drop_keys=("target_file", "target_line"),
                                        ),
                                    )
                                    for rf in b_dedup_refs.values()
                                    if rf.source_file in file_id_map
                                ]
                                if b_ref_rows:
                                    _ref_sql = (
                                        "INSERT OR IGNORE INTO refs(ref_key, owner_node_id, "
                                        if cold_bulk_mode
                                        else "INSERT OR REPLACE INTO refs(ref_key, owner_node_id, "
                                    )
                                    conn.executemany(
                                        _ref_sql
                                        + "owner_key, source_file_id, source_file, raw_name, kind, "
                                        "byte_start, byte_end, line_start, line_end, "
                                        "receiver_expr, arity, resolution_status, target_node_id, "
                                        "target_key, confidence, provenance, evidence_json) "
                                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                                        "?, ?, ?)",
                                        b_ref_rows,
                                    )
                                    wc["refs_revisited"] += len(b_ref_rows)
                                    wc["sql_refs_inserted"] += len(b_ref_rows)

                            if batch.edges:
                                b_edge_map: dict[str, tuple[Any, ...]] = {}
                                for ed in batch.edges:
                                    s_id_c = node_key_to_id.get(ed.src_key)
                                    d_id_c = node_key_to_id.get(ed.dst_key)
                                    if s_id_c is None or d_id_c is None:
                                        continue
                                    prev_row = b_edge_map.get(ed.edge_key)
                                    if prev_row is not None and float(prev_row[5]) >= ed.confidence:
                                        continue
                                    b_edge_map[ed.edge_key] = (
                                        ed.edge_key,
                                        s_id_c,
                                        d_id_c,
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
                                        encode_slim_json(
                                            ed.metadata, nullable=edges_meta_null
                                        ),
                                    )
                                    sf_c = ed.source_file
                                    if sf_c and ed.dst_key.startswith(("sym:", "file:")):
                                        if ed.dst_key.startswith("file:"):
                                            tp_c = ed.dst_key[5:]
                                        else:
                                            gn_c = c_table.nodes.get(ed.dst_key)
                                            tp_c = gn_c.file_path if gn_c and gn_c.file_path else ""
                                        if tp_c and tp_c != sf_c:
                                            new_deps.setdefault(sf_c, set()).add(f"file:{tp_c}")
                                if b_edge_map:
                                    b_edge_rows = list(b_edge_map.values())
                                    conn.executemany(
                                        "INSERT OR REPLACE INTO edges(edge_key, src_id, dst_id, "
                                        "family, subtype, confidence, provenance, "
                                        "resolution_tier, trusted, source_file, byte_start, "
                                        "byte_end, line_start, line_end, source_sha256, "
                                        "generation, metadata_json) "
                                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                                        "?, ?)",
                                        b_edge_rows,
                                    )
                                    wc["sql_edges_inserted"] += len(b_edge_rows)

                            for src_f_c, cname_c in batch.bare_fallback_calls:
                                new_deps.setdefault(src_f_c, set()).add(f"bare:{cname_c}")
                            if cold_chunked and call_batch_idx % 8 == 0:
                                conn.execute("COMMIT")
                                conn.execute("BEGIN IMMEDIATE")
                        call_ms = (time.perf_counter() - t0_calls) * 1000.0
                        timings["resolve_calls"] = call_ms
                        timings["resolve"] = timings.get("resolve", 0.0) + call_ms
                        full_call_ctx = None
                        del c_table, c_imp_res, c_supers
                        if cold_chunked:
                            conn.execute("COMMIT")
                            conn.execute("BEGIN IMMEDIATE")
                            gc.collect()

                    if defer_full_scip and eff_scip_path is not None:
                        srefs_db = {
                            (str(r[0]), int(r[1])): (str(r[2]), str(r[3]) if r[3] else None)
                            for r in conn.execute(
                                "SELECT source_file, byte_start, ref_key, target_key FROM refs"
                            )
                        }
                        scip_res_full = import_scip_artifact(
                            scip_path=eff_scip_path,
                            workspace_root=jail.root,
                            file_hashes=file_hashes,
                            read_source_bytes=lambda rp: (
                                inv.contents[rp][0]
                                if rp in inv.contents
                                else cas.recover_bytes(file_hashes[rp])
                            ),
                            static_refs_by_span=srefs_db,
                            static_symbol_keys={k: k for k in node_key_to_id},
                        )
                        srefs_db.clear()
                        persist_scip_evidence(conn, scip_res_full)
                        caps_dict["scip"] = scip_res_full.provider_state == "active"
                        caps_dict["scip_sha256"] = cur_scip_sha
                        caps_dict["scip_stats"] = scip_res_full.stats
                        caps_json = json.dumps(caps_dict, sort_keys=True)
                        conn.execute(
                            "UPDATE workspaces SET provider_state = ? WHERE workspace_id = ?",
                            (scip_res_full.provider_state, ws_id),
                        )
                        conn.execute(
                            "UPDATE generations SET capabilities_json = ? WHERE gen = ?",
                            (caps_json, next_gen),
                        )

                    node_key_to_id.clear()
                    file_id_map.clear()

                    # Store file_surfaces and lookup_deps cleanly for subsequent delta runs
                    conn.execute("DELETE FROM file_surfaces")
                    surf_vals = list(new_surfaces.values())
                    new_surfaces.clear()
                    for sf_off in range(0, len(surf_vals), _SQL_BATCH_ROWS):
                        conn.executemany(
                            "INSERT INTO file_surfaces(file_path, exports_digest, "
                            "decl_lines_digest, free_names_json, routes_json, data_keys_json, "
                            "cfg_dir) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            [
                                (
                                    sf.file_path,
                                    sf.exports_digest,
                                    sf.decl_lines_digest,
                                    json.dumps(list(sf.free_names)),
                                    json.dumps(list(sf.routes)),
                                    json.dumps(list(sf.data_keys)),
                                    sf.cfg_dir,
                                )
                                for sf in surf_vals[sf_off : sf_off + _SQL_BATCH_ROWS]
                            ],
                        )
                    surf_vals.clear()

                    conn.execute("DELETE FROM lookup_deps")
                    dep_batch: list[tuple[str, str]] = []
                    for fp, dset in new_deps.items():
                        for dk in dset:
                            dep_batch.append((fp, dk))
                            if len(dep_batch) >= _SQL_BATCH_ROWS:
                                conn.executemany(
                                    "INSERT OR IGNORE INTO lookup_deps(file_path, dep_key) "
                                    "VALUES (?, ?)",
                                    dep_batch,
                                )
                                dep_batch.clear()
                    if dep_batch:
                        conn.executemany(
                            "INSERT OR IGNORE INTO lookup_deps(file_path, dep_key) VALUES (?, ?)",
                            dep_batch,
                        )
                        dep_batch.clear()
                    new_deps.clear()

                    import hashlib as _hl_m

                    dir_agg: dict[str, list[tuple[str, int, str]]] = {}
                    for fp_m, ent_m in eligible_entries.items():
                        dm = posixpath.dirname(fp_m)
                        dir_agg.setdefault(dm, []).append(
                            (posixpath.basename(fp_m), ent_m.mtime_ns, ent_m.sha256 or "")
                        )
                    merkle_rows: list[tuple[str, int, int, str, int]] = []
                    for dm, kids in sorted(dir_agg.items()):
                        kids_s = sorted(kids)
                        h_obj = _hl_m.sha256()
                        for kn, km, ks in kids_s:
                            h_obj.update(f"{kn}:{km}:{ks}\n".encode())
                        try:
                            d_st = os.stat(jail.root / dm if dm else jail.root)
                            d_mt = d_st.st_mtime_ns
                        except OSError:
                            d_mt = 0
                        merkle_rows.append(
                            (dm, d_mt, len(kids_s), h_obj.hexdigest()[:16], next_gen)
                        )
                    dir_agg.clear()
                    conn.execute("DELETE FROM dir_merkle")
                    for m_off in range(0, len(merkle_rows), _SQL_BATCH_ROWS):
                        conn.executemany(
                            "INSERT INTO dir_merkle"
                            "(rel_dir, mtime_ns, child_count, subtree_hash, generation) "
                            "VALUES (?, ?, ?, ?, ?)",
                            merkle_rows[m_off : m_off + _SQL_BATCH_ROWS],
                        )
                    merkle_rows.clear()

                    # Release all in-memory AST & symbol tables before OGCSR compilation
                    extractions.clear()
                    newly_parsed.clear()
                    inv.contents.clear()
                    ctx_table = None
                    gc.collect()
                    if cold_bulk_mode:
                        from ontograph.storage.schema import BULK_SECONDARY_INDEXES

                        t0_reidx = time.perf_counter()
                        conn.execute("COMMIT")
                        conn.execute("BEGIN IMMEDIATE")
                        for _, idx_sql in BULK_SECONDARY_INDEXES:
                            conn.execute(idx_sql)
                        conn.execute("COMMIT")
                        conn.execute("BEGIN IMMEDIATE")
                        timings["sqlite_recreate_indexes"] = (
                            (time.perf_counter() - t0_reidx) * 1000.0
                        )
                elif body_only_plan is not None:
                    # Body/comment-only fast path: skip resolution & OGCSR rebuild
                    wc["ogcsr_topology_changed"] = 0
                    wc["body_only_fast_path"] = 1
                    bo_paths: list[str] = body_only_plan["paths"]
                    bo_file_rows: dict[str, tuple[int, str, str, str]] = body_only_plan[
                        "file_rows"
                    ]
                    bo_inv_by_path = {e.path: e for e in final_inventory}
                    bo_gs_rows: list[tuple[int, str, str]] = []
                    for bp in bo_paths:
                        ent_b = bo_inv_by_path.get(bp, eligible_entries[bp])
                        ext_b = newly_parsed[bp]
                        fid_b, old_sha_b, _old_lang_b, old_pstat_b = bo_file_rows[bp]
                        assert ent_b.sha256 is not None
                        pstat_b = str(ext_b.parse_status)
                        stored_sz_b = cas.stored_size(ent_b.sha256)
                        comp_sz_b = stored_sz_b if stored_sz_b is not None else ent_b.size
                        conn.execute(
                            "INSERT OR IGNORE INTO source_blobs(sha256, size, compressed_size, "
                            "encoding, encoding_reliable, line_ending, bom, ref_count, "
                            "created_gen) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)",
                            (
                                ent_b.sha256,
                                ent_b.size,
                                comp_sz_b,
                                ent_b.encoding or "utf-8",
                                int(ent_b.encoding_reliable),
                                ent_b.line_ending or "none",
                                None,
                                next_gen,
                            ),
                        )
                        conn.execute(
                            "INSERT OR REPLACE INTO inventory(path, entry_kind, status, reason, "
                            "language, support_level, size, mtime_ns, sha256, parse_status, "
                            "git_tracked, is_binary, encoding, encoding_reliable, line_ending, "
                            "generation, policy_version) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                ent_b.path,
                                str(ent_b.entry_kind),
                                str(ent_b.status),
                                ent_b.reason,
                                ent_b.language,
                                ent_b.support_level,
                                ent_b.size,
                                ent_b.mtime_ns,
                                ent_b.sha256,
                                pstat_b,
                                int(ent_b.git_tracked),
                                int(ent_b.is_binary),
                                ent_b.encoding,
                                int(ent_b.encoding_reliable),
                                ent_b.line_ending,
                                next_gen,
                                inv.policy_version,
                            ),
                        )
                        wc["sql_inventory_touched"] += 1
                        conn.execute(
                            "UPDATE files SET language=?, sha256=?, size=?, mtime_ns=?, "
                            "parse_status=?, generation=?, encoding=?, encoding_reliable=?, "
                            "line_ending=? WHERE file_id=?",
                            (
                                ent_b.language or "text",
                                ent_b.sha256,
                                ent_b.size,
                                ent_b.mtime_ns,
                                pstat_b,
                                next_gen,
                                ent_b.encoding or "utf-8",
                                int(ent_b.encoding_reliable),
                                ent_b.line_ending or "none",
                                fid_b,
                            ),
                        )
                        if old_pstat_b != pstat_b:
                            bo_parse_status_changed = True
                        if old_sha_b != ent_b.sha256 or old_pstat_b != pstat_b:
                            wc["sql_files_touched"] += 1
                        if old_sha_b != ent_b.sha256:
                            if used_fast_dirty:
                                if last_ready_gen > 0:
                                    bo_gs_rows.append((last_ready_gen, bp, old_sha_b))
                                bo_gs_rows.append((next_gen, bp, ent_b.sha256))
                            if bp in inv.contents:
                                rb_b, obs_b = inv.contents[bp]
                                body_b = (
                                    obs_b.text
                                    if obs_b.text is not None
                                    else _decode_source_bytes(rb_b, ent_b.encoding)
                                )
                            else:
                                body_b = _decode_source_bytes(
                                    cas.recover_bytes(ent_b.sha256), ent_b.encoding
                                )
                            if is_pure_data_fts_excluded(ent_b.size, len(ext_b.symbols)):
                                delete_fts_document(conn, fid_b)
                            else:
                                upsert_fts_document(
                                    conn,
                                    fid_b,
                                    bp,
                                    ext_b.identifiers_text,
                                    ext_b.literals_text,
                                    body_b,
                                )
                            wc["sql_fts_touched"] += 1
                        fnode_r = conn.execute(
                            "SELECT node_id, metadata_json FROM nodes WHERE symbol_key = ?",
                            (f"file:{bp}",),
                        ).fetchone()
                        if fnode_r is not None:
                            try:
                                fmeta = json.loads(str(fnode_r[1] or "{}"))
                            except json.JSONDecodeError:
                                fmeta = {}
                            if isinstance(fmeta, dict) and fmeta.get("sha256") != ent_b.sha256:
                                fmeta["sha256"] = ent_b.sha256
                                conn.execute(
                                    "UPDATE nodes SET metadata_json = ? WHERE node_id = ?",
                                    (json.dumps(fmeta, sort_keys=True), int(fnode_r[0])),
                                )
                        conn.execute(
                            "UPDATE edges SET source_sha256 = ?, generation = ? "
                            "WHERE source_file = ?",
                            (ent_b.sha256, next_gen, bp),
                        )
                    if used_fast_dirty and last_ready_gen > 0:
                        if bo_gs_rows:
                            conn.executemany(
                                "INSERT OR REPLACE INTO generation_sources(gen, path, sha256) "
                                "VALUES (?, ?, ?)",
                                bo_gs_rows,
                            )
                    else:
                        conn.execute(
                            "INSERT OR REPLACE INTO generation_sources(gen, path, sha256) "
                            "SELECT ?, path, sha256 FROM files",
                            (next_gen,),
                        )
                    if body_only_plan["node_span_updates"]:
                        conn.executemany(
                            "UPDATE nodes SET byte_start=?, byte_end=?, line_start=?, "
                            "line_end=? WHERE symbol_key=?",
                            body_only_plan["node_span_updates"],
                        )
                        wc["sql_nodes_updated"] += len(body_only_plan["node_span_updates"])
                    for rp_b, new_rrows in body_only_plan["ref_replacements"].items():
                        conn.execute(
                            "DELETE FROM refs WHERE source_file_id = ?",
                            (bo_file_rows[rp_b][0],),
                        )
                        conn.executemany(
                            "INSERT INTO refs(ref_key, owner_node_id, owner_key, source_file_id, "
                            "source_file, raw_name, kind, byte_start, byte_end, line_start, "
                            "line_end, receiver_expr, arity, resolution_status, target_node_id, "
                            "target_key, confidence, provenance, evidence_json) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            new_rrows,
                        )
                        wc["sql_refs_updated"] += len(new_rrows)
                    if body_only_plan["edge_span_updates"]:
                        conn.executemany(
                            "UPDATE edges SET byte_start=?, byte_end=?, line_start=?, "
                            "line_end=?, source_sha256=?, generation=? WHERE edge_id=?",
                            [
                                (bs, be, ls, le, sha, next_gen, eid)
                                for bs, be, ls, le, sha, eid in body_only_plan["edge_span_updates"]
                            ],
                        )
                        wc["sql_edges_updated"] += len(body_only_plan["edge_span_updates"])
                    if body_only_plan["decl_lines_updates"]:
                        conn.executemany(
                            "UPDATE file_surfaces SET decl_lines_digest = ? WHERE file_path = ?",
                            body_only_plan["decl_lines_updates"],
                        )
                    if used_fast_dirty and bo_paths:
                        import hashlib as _hl_bo

                        for dm in sorted({posixpath.dirname(p) for p in bo_paths}):
                            if dm:
                                d_rows = conn.execute(
                                    "SELECT path, mtime_ns, sha256 FROM files "
                                    "WHERE path >= ? AND path < ? ORDER BY path ASC",
                                    (f"{dm}/", f"{dm}0"),
                                ).fetchall()
                            else:
                                d_rows = conn.execute(
                                    "SELECT path, mtime_ns, sha256 FROM files "
                                    "WHERE instr(path, '/') = 0 ORDER BY path ASC"
                                ).fetchall()
                            kids_d = [
                                (posixpath.basename(str(r[0])), int(r[1]), str(r[2]))
                                for r in d_rows
                                if posixpath.dirname(str(r[0])) == dm
                            ]
                            if not kids_d:
                                conn.execute("DELETE FROM dir_merkle WHERE rel_dir = ?", (dm,))
                                continue
                            kids_d.sort()
                            h_d = _hl_bo.sha256()
                            for kn, km, ks in kids_d:
                                h_d.update(f"{kn}:{km}:{ks}\n".encode())
                            try:
                                d_mt = os.stat(jail.root / dm if dm else jail.root).st_mtime_ns
                            except OSError:
                                d_mt = 0
                            conn.execute(
                                "INSERT OR REPLACE INTO dir_merkle"
                                "(rel_dir, mtime_ns, child_count, subtree_hash, generation) "
                                "VALUES (?, ?, ?, ?, ?)",
                                (dm, d_mt, len(kids_d), h_d.hexdigest()[:16], next_gen),
                            )
                else:
                    # Surgical delta reconciliation
                    assert ctx_table is not None
                    delta_wc = _reconcile_table_rows(
                        conn,
                        active_affected=active_affected,
                        removed_paths=set(change_plan.removed_paths),
                        inv=inv,
                        final_inventory=final_inventory,
                        eligible_entries=eligible_entries,
                        extractions=extractions,
                        table=ctx_table,
                        all_refs=all_refs,
                        all_edges=all_edges,
                        all_nodes=all_nodes,
                        new_surfaces=new_surfaces,
                        new_deps=new_deps,
                        cas=cas,
                        next_gen=next_gen,
                        partial_inventory=used_fast_dirty,
                        last_ready_gen=last_ready_gen,
                    )
                    wc.update(delta_wc)
                    if used_fast_dirty and changes:
                        import hashlib as _hl_md

                        touched_dirs = sorted({posixpath.dirname(p) for p in changes})
                        for dm in touched_dirs:
                            if dm:
                                d_rows = conn.execute(
                                    "SELECT path, mtime_ns, sha256 FROM files "
                                    "WHERE path >= ? AND path < ? ORDER BY path ASC",
                                    (f"{dm}/", f"{dm}0"),
                                ).fetchall()
                            else:
                                d_rows = conn.execute(
                                    "SELECT path, mtime_ns, sha256 FROM files "
                                    "WHERE instr(path, '/') = 0 ORDER BY path ASC"
                                ).fetchall()
                            kids_d = [
                                (posixpath.basename(str(r[0])), int(r[1]), str(r[2]))
                                for r in d_rows
                                if posixpath.dirname(str(r[0])) == dm
                            ]
                            if not kids_d:
                                conn.execute("DELETE FROM dir_merkle WHERE rel_dir = ?", (dm,))
                                continue
                            kids_d.sort()
                            h_d = _hl_md.sha256()
                            for kn, km, ks in kids_d:
                                h_d.update(f"{kn}:{km}:{ks}\n".encode())
                            try:
                                d_mt = os.stat(jail.root / dm if dm else jail.root).st_mtime_ns
                            except OSError:
                                d_mt = 0
                            conn.execute(
                                "INSERT OR REPLACE INTO dir_merkle"
                                "(rel_dir, mtime_ns, child_count, subtree_hash, generation) "
                                "VALUES (?, ?, ?, ?, ?)",
                                (dm, d_mt, len(kids_d), h_d.hexdigest()[:16], next_gen),
                            )
                    if history_changed and pol.cochange_enabled:
                        wc["ogcsr_topology_changed"] = 1
                        conn.execute(
                            "DELETE FROM edges WHERE family = ?",
                            (int(RelationFamily.CO_CHANGE),),
                        )
                        node_key_to_id_co = {
                            str(r[1]): int(r[0])
                            for r in conn.execute(
                                "SELECT node_id, symbol_key FROM nodes WHERE kind = ?",
                                (int(NodeKind.FILE),),
                            ).fetchall()
                        }
                        co_rows = [
                            (
                                ed.edge_key,
                                node_key_to_id_co[ed.src_key],
                                node_key_to_id_co[ed.dst_key],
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
                                encode_slim_json(ed.metadata, nullable=edges_meta_null),
                            )
                            for ed in cochange.edges
                            if ed.src_key in node_key_to_id_co and ed.dst_key in node_key_to_id_co
                        ]
                        if co_rows:
                            conn.executemany(
                                "INSERT OR REPLACE INTO edges(edge_key, src_id, dst_id, family, "
                                "subtype, confidence, provenance, resolution_tier, trusted, "
                                "source_file, byte_start, byte_end, line_start, line_end, "
                                "source_sha256, generation, metadata_json) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                co_rows,
                            )

                timings["sqlite_stage"] = (time.perf_counter() - t0_db) * 1000.0
                _sync_fault(_fault_hook, "before_graph_compile")

                # Steps 10–14: Compile & validate OGCSR v1 (reusing unchanged payload)
                t0_g = time.perf_counter()
                manifest: dict[str, Any] | None = None
                if (
                    change_plan.full_rebuild_reason is None
                    and not only_cochange
                    and last_ready_gen > 0
                    and wc.get("ogcsr_topology_changed", 1) == 0
                ):
                    manifest = reuse_ogcsr_generation(
                        cdir / f"graph_gen_{last_ready_gen}",
                        graph_dir,
                        generation=next_gen,
                        build_config_id=inv.policy_fingerprint,
                    )
                if manifest is None:
                    manifest = compile_ogcsr_generation(
                        conn,
                        graph_dir,
                        generation=next_gen,
                        build_config_id=inv.policy_fingerprint,
                        payload_root=cdir / "graph_payloads",
                    )
                manifest_sha = str(manifest["manifest_sha256"])
                wc["graph_bytes_written"] = int(manifest.get("arrays_bytes_written", 0))
                wc["payload_reused"] = 1 if manifest.get("payload_reused") else 0
                timings["graph_compile"] = (time.perf_counter() - t0_g) * 1000.0

                _sync_fault(_fault_hook, "after_graph_publish_before_sql_commit")

                # Step 15–16: Flip ready_gen and mark generation READY, then commit
                if (
                    body_only_plan is not None
                    and prev_report_counts is not None
                    and not bo_parse_status_changed
                ):
                    final_report_counts = prev_report_counts
                else:
                    final_report_counts = _query_report_counts(conn)
                caps_dict["report_counts"] = final_report_counts
                caps_json = json.dumps(caps_dict, sort_keys=True)
                conn.execute(
                    "UPDATE generations SET state = 'READY', manifest_sha256 = ?, "
                    "capabilities_json = ? WHERE gen = ?",
                    (manifest_sha, caps_json, next_gen),
                )
                conn.execute(
                    "UPDATE workspaces SET ready_gen = ?, updated_at = ? WHERE workspace_id = ?",
                    (next_gen, _now_iso(), ws_id),
                )

            _sync_fault(_fault_hook, "after_sql_commit")
            _emit_prog(
                "READY",
                "published",
                discovered=_disc_total,
                eligible=len(eligible_entries),
                processed=_prog_processed,
                indexed=len(eligible_entries) - _prog_failed,
                partial=_prog_partial,
                excluded=_excl_total,
                failed=_prog_failed,
                generation=next_gen,
                snapshot_id=f"gen:{next_gen}:{manifest_sha[:12]}",
            )

            # Step 18: Clean up prior unleased graph generations & old unreferenced CAS blobs
            if last_ready_gen > 0 and not (used_fast_dirty and len(changes) <= 16):
                gc_actions = recover_and_cleanup_orphans(cdir, conn)
                recovery_actions.extend(gc_actions)

            skip_cas_gc = last_ready_gen == 0 or (
                used_fast_dirty
                and len(changes) <= 16
                and next_gen % 16 != 0
                and pol.max_cache_bytes is None
            )
            if not skip_cas_gc:
                kept_gens_gc: list[int] = [next_gen]
                for item in cdir.iterdir():
                    if item.name.startswith("graph_gen_") and item.is_dir():
                        with contextlib.suppress(ValueError):
                            kept_gens_gc.append(int(item.name.removeprefix("graph_gen_")))
                min_kept_gen = min(kept_gens_gc)
                retained_hashes: set[str] = {
                    str(r[0])
                    for r in conn.execute("SELECT DISTINCT sha256 FROM files").fetchall()
                }
                for r in conn.execute(
                    "SELECT DISTINCT sha256 FROM generation_sources WHERE gen >= ?",
                    (min_kept_gen,),
                ).fetchall():
                    retained_hashes.add(str(r[0]))
                cas.gc_unreferenced(retained_hashes)
            quota_res = enforce_cache_quotas(
                cdir,
                conn,
                pol,
                dry_run=False,
                measure_breakdown=(pol.max_cache_bytes is not None),
            )
            recovery_actions.extend(quota_res["evicted_actions"])
            quota_warning = quota_res.get("warning")
            if quota_warning and quota_warning not in degraded_final:
                degraded_final.append(str(quota_warning))
                with contextlib.suppress(sqlite3.Error), write_transaction(conn):
                    conn.execute(
                        "UPDATE workspaces SET degraded_reasons = ? WHERE workspace_id = ?",
                        (json.dumps(degraded_final), ws_id),
                    )

            wc["sql_nodes_touched"] = (
                wc["sql_nodes_inserted"] + wc["sql_nodes_updated"] + wc["sql_nodes_deleted"]
            )
            wc["sql_refs_touched"] = (
                wc["sql_refs_inserted"] + wc["sql_refs_updated"] + wc["sql_refs_deleted"]
            )
            wc["sql_edges_touched"] = (
                wc["sql_edges_inserted"] + wc["sql_edges_updated"] + wc["sql_edges_deleted"]
            )

            timings["total"] = (time.perf_counter() - t_start) * 1000.0
            with contextlib.suppress(sqlite3.Error):
                if cold_bulk_mode:
                    conn.execute("PRAGMA foreign_keys = ON")
                    conn.execute("PRAGMA wal_autocheckpoint = 1000")
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                else:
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
                work_counts=wc,
                change_plan=change_plan,
                freshness=freshness_str,
                dirty_count=mid_run_dirty,
                lexical_ready=True,
                structural_ready=True,
                degraded_reasons=degraded_final,
                cached_counts=final_report_counts,
            )
        except Exception as exc:
            if expected_lex_gen is not None and conn is not None:
                with contextlib.suppress(Exception):
                    reason = f"enrichment_failed:{type(exc).__name__}"
                    with write_transaction(conn):
                        conn.execute(
                            "UPDATE workspaces SET degraded_reasons = ? WHERE workspace_id = ?",
                            (json.dumps([reason]), ws_id),
                        )
            raise
        finally:
            if cas is not None:
                cas.close()
            with contextlib.suppress(sqlite3.Error):
                conn.execute("PRAGMA foreign_keys = ON")
            conn.close()


def _query_report_counts(conn: sqlite3.Connection) -> dict[str, Any]:
    """Compute summary table counts once for SyncReport and generation cache."""
    inv_counts = {
        str(r[0]): int(r[1])
        for r in conn.execute("SELECT status, COUNT(*) FROM inventory GROUP BY status").fetchall()
    }
    lang_counts = {
        str(r[0]): int(r[1])
        for r in conn.execute("SELECT language, COUNT(*) FROM files GROUP BY language").fetchall()
    }
    parse_fail_count = int(
        conn.execute(
            "SELECT COUNT(*) FROM inventory WHERE parse_status = ?",
            (str(ParseStatus.FAILED),),
        ).fetchone()[0]
    )
    node_counts = {
        str(int(r[0])): int(r[1])
        for r in conn.execute("SELECT kind, COUNT(*) FROM nodes GROUP BY kind").fetchall()
    }
    ref_counts = {
        str(r[0]): int(r[1])
        for r in conn.execute(
            "SELECT resolution_status, COUNT(*) FROM refs GROUP BY resolution_status"
        ).fetchall()
    }
    trusted_edges = int(
        conn.execute("SELECT COUNT(*) FROM edges WHERE trusted = 1").fetchone()[0]
    )
    return {
        "inv": inv_counts,
        "lang": lang_counts,
        "parse_fail": parse_fail_count,
        "nodes": node_counts,
        "refs": ref_counts,
        "trusted_edges": trusted_edges,
    }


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
    work_counts: dict[str, int] | None = None,
    change_plan: ChangePlan | None = None,
    freshness: str = "verified",
    dirty_count: int = 0,
    lexical_ready: bool = True,
    structural_ready: bool = True,
    skipped_stages: list[str] | None = None,
    degraded_reasons: list[str] | None = None,
    stale_rejected: bool = False,
    cached_counts: dict[str, Any] | None = None,
) -> SyncReport:
    from dataclasses import asdict as _asdict

    counts = (
        cached_counts
        if (
            isinstance(cached_counts, dict)
            and "inv" in cached_counts
            and "lang" in cached_counts
            and "nodes" in cached_counts
            and "refs" in cached_counts
            and "trusted_edges" in cached_counts
        )
        else _query_report_counts(conn)
    )
    inv_counts: dict[str, int] = {str(k): int(v) for k, v in counts["inv"].items()}
    lang_counts: dict[str, int] = {str(k): int(v) for k, v in counts["lang"].items()}
    parse_fail_count = int(counts.get("parse_fail", 0))
    node_counts: dict[int, int] = {int(k): int(v) for k, v in counts["nodes"].items()}
    ref_counts: dict[str, int] = {str(k): int(v) for k, v in counts["refs"].items()}
    trusted_edges = int(counts["trusted_edges"])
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
        work_counts=work_counts or {},
        change_plan=_asdict(change_plan) if change_plan is not None else None,
        freshness=freshness,
        dirty_count=dirty_count,
        lexical_ready=lexical_ready,
        structural_ready=structural_ready,
        skipped_stages=list(skipped_stages or []),
        degraded_reasons=list(degraded_reasons or []),
        stale_rejected=stale_rejected,
    )
