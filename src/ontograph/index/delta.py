"""Delta planner, invalidation closure, staged SQL views, and surgical updates."""

from __future__ import annotations

import hashlib
import json
import posixpath
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ontograph.extractors.base import ExtractionResult
from ontograph.extractors.web import normalize_route
from ontograph.graph.models import GraphEdge, GraphNode, ReferenceSite
from ontograph.graph.ontology import NodeKind, RelationFamily
from ontograph.index.incremental import (
    ChangeKind,
    deserialize_extraction,
    is_config_affecting_path,
)
from ontograph.index.inventory import InventoryEntry, InventoryResult, InventoryStatus
from ontograph.resolve.calls import CallResolutionResult
from ontograph.resolve.data import DataResolutionResult
from ontograph.resolve.imports import (
    ImportResolutionResult,
    StructuralImportContext,
    python_import_roots,
    resolve_js_ts_specifier,
    resolve_python_import,
    resolve_structural_import,
)
from ontograph.resolve.routes import WebResolutionResult
from ontograph.resolve.symbols import (
    SymbolTable,
    _discover_packages,
    data_node_key,
    load_tsconfig_map,
    package_node_key,
)
from ontograph.storage.fts import (
    delete_fts_document,
    is_pure_data_fts_excluded,
    upsert_fts_document,
)
from ontograph.storage.source_store import SourceStore

_STRIP_EXTS: tuple[str, ...] = (
    ".d.ts",
    ".tsx",
    ".ts",
    ".jsx",
    ".js",
    ".mjs",
    ".cjs",
    ".pyi",
    ".py",
)

_ROOT_PACKAGE_CONFIGS: frozenset[str] = frozenset(
    {"package.json", "pyproject.toml", "go.mod", "Cargo.toml"}
)


@dataclass(frozen=True)
class FileSurface:
    """Compact summary of a file's externally observable symbols, routes, and data facts."""

    file_path: str
    exports_digest: str
    decl_lines_digest: str
    free_names: tuple[str, ...]
    routes: tuple[str, ...]
    data_keys: tuple[str, ...]
    cfg_dir: str = ""
    mount_targets: tuple[str, ...] = ()


@dataclass(frozen=True)
class ChangePlan:
    """Explicit delta execution plan inspectable independently of SQLite execution."""

    workspace_id: str
    expected_parent: int
    policy_hash: str
    history_key: str
    added_paths: tuple[str, ...]
    changed_paths: tuple[str, ...]
    removed_paths: tuple[str, ...]
    moved_pairs: tuple[tuple[str, str], ...]
    parse_sources: tuple[str, ...]
    search_document_changes: tuple[str, ...]
    source_hash_changes: tuple[str, ...]
    definition_additions: tuple[str, ...]
    removals: tuple[str, ...]
    metadata_changes: tuple[str, ...]
    invalidated_lookup_keys: tuple[str, ...]
    affected_reference_ids: tuple[str, ...]
    affected_scope_ids: tuple[str, ...]
    changed_edge_keys: tuple[str, ...]
    changed_graph_partitions: tuple[str, ...]
    full_rebuild_reason: str | None
    unresolved_dependencies: tuple[str, ...]
    expected_work_counts: dict[str, int] = field(default_factory=dict)


def _strip_known_ext(rel_path: str) -> str:
    for ext in _STRIP_EXTS:
        if rel_path.endswith(ext):
            return rel_path[: -len(ext)]
    return rel_path


def _nearest_dir_from_set(rel_path: str, dirs: set[str]) -> str:
    cur = posixpath.dirname(rel_path)
    while True:
        if cur in dirs:
            return cur
        if not cur:
            return ""
        cur = posixpath.dirname(cur)


def compute_file_surface(
    rel_path: str,
    ext: ExtractionResult,
    *,
    pkg_dir: str = "",
) -> FileSurface:
    """Compute canonical external export/symbol/route/data surface for invalidation diffs."""
    # Structural declaration & export identity (independent of line offsets within same decls)
    exp_items = sorted(
        (
            e.exported_name,
            e.local_name,
            e.source_specifier or "",
            e.is_default,
            e.is_star,
        )
        for e in ext.exports
    )
    sym_items = sorted(
        (
            s.qualname,
            s.subtype,
            s.signature,
            s.is_exported,
            s.is_static,
            s.is_async,
            s.is_test,
            tuple(s.superclasses),
            tuple(sorted(s.param_types.items())),
        )
        for s in ext.symbols
    )
    mount_items = sorted(
        (hf.mount_target or "", hf.raw_path)
        for hf in ext.http_facts
        if hf.fact_kind == "router_mount"
    )
    exp_payload = json.dumps(
        {
            "exports": exp_items,
            "symbols": sym_items,
            "mounts": mount_items,
            "http_clients": sorted(ext.http_client_bindings.items()),
            "express_bindings": sorted(ext.express_bindings.items()),
            "web_bindings": sorted(ext.web_bindings.items()),
            "compound_exports": sorted(ext.compound_exports.items()),
        },
        separators=(",", ":"),
    ).encode("utf-8")
    exports_digest = hashlib.sha256(exp_payload).hexdigest()[:16]

    line_items = sorted(
        (s.qualname, s.subtype, s.byte_start, s.byte_end, s.line_start, s.line_end)
        for s in ext.symbols
    )
    decl_lines_digest = hashlib.sha256(
        json.dumps(line_items, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:16]

    free_names = tuple(
        sorted(
            {
                s.short_name
                for s in ext.symbols
                if s.subtype not in ("method", "constructor")
                and "." not in s.qualname
                and s.parent_qualname in (None, "<module>")
            }
        )
    )
    routes = tuple(
        sorted(
            {
                f"{hf.method.upper()}:{normalize_route(hf.raw_path)}"
                for hf in ext.http_facts
                if hf.fact_kind in ("server_route", "next_route")
            }
        )
    )
    data_keys = tuple(sorted({f"{df.domain}:{df.entity_key}" for df in ext.data_facts}))
    mount_targets = tuple(sorted({m[0] for m in mount_items if m[0]}))
    return FileSurface(
        file_path=rel_path,
        exports_digest=exports_digest,
        decl_lines_digest=decl_lines_digest,
        free_names=free_names,
        routes=routes,
        data_keys=data_keys,
        cfg_dir=pkg_dir,
        mount_targets=mount_targets,
    )


def producer_keys_for_path(
    rel_path: str,
    old_surface: FileSurface | None,
    new_surface: FileSurface | None,
    *,
    path_changed: bool,
) -> set[str]:
    """Generate dependency keys invalidated when `rel_path` is added, edited, or deleted."""
    keys: set[str] = set()
    if (
        path_changed
        or old_surface is None
        or new_surface is None
        or old_surface.exports_digest != new_surface.exports_digest
        or old_surface.cfg_dir != new_surface.cfg_dir
    ):
        keys.add(f"file:{rel_path}")
    if path_changed:
        stem = _strip_known_ext(rel_path)
        keys.add(f"cand:{stem}")
        keys.add(f"spec:{rel_path}")
        keys.add(f"spec:{stem}")
        base = posixpath.basename(stem)
        parent = posixpath.dirname(rel_path)
        if base == "index":
            keys.add(f"cand:{parent or '.'}")
        if rel_path.endswith((".py", ".pyi")):
            if base == "__init__" and parent:
                keys.add(f"cand_py:{parent}")
                mod_parts = parent.split("/")
            else:
                keys.add(f"cand_py:{stem}")
                mod_parts = stem.split("/")
            for i in range(len(mod_parts)):
                dotted = ".".join(mod_parts[i:])
                if dotted:
                    keys.add(f"mod_py:{dotted}")

    if is_config_affecting_path(rel_path):
        cfg_dir = posixpath.dirname(rel_path)
        keys.add(f"pkg_cfg:{cfg_dir}")
        if posixpath.basename(rel_path) == "__init__.py" and cfg_dir:
            keys.add(f"cand_py:{cfg_dir}")
            for i in range(len(cfg_dir.split("/"))):
                keys.add(f"mod_py:{'.'.join(cfg_dir.split('/')[i:])}")

    old_free = set(old_surface.free_names) if old_surface else set()
    new_free = set(new_surface.free_names) if new_surface else set()
    for name in old_free ^ new_free:
        keys.add(f"bare:{name}")

    old_routes = set(old_surface.routes) if old_surface else set()
    new_routes = set(new_surface.routes) if new_surface else set()
    for rkey in old_routes ^ new_routes:
        keys.add(f"route:{rkey}")

    old_data = set(old_surface.data_keys) if old_surface else set()
    new_data = set(new_surface.data_keys) if new_surface else set()
    for dkey in old_data ^ new_data:
        keys.add(f"data:{dkey}")

    return keys


def collect_file_lookup_deps(
    *,
    target_paths: set[str] | None,
    table: SymbolTable,
    imp_res: ImportResolutionResult,
    call_res: CallResolutionResult,
    web_res: WebResolutionResult,
    data_res: DataResolutionResult,
    edges: list[GraphEdge],
) -> dict[str, set[str]]:
    """Collect forward dependency keys per consumer file for future invalidation lookups."""
    deps: dict[str, set[str]] = {}
    paths = sorted(table.extractions) if target_paths is None else sorted(target_paths)

    for rel_path in paths:
        s = deps.setdefault(rel_path, set())
        pkg_dir = table.file_to_package.get(rel_path, "")
        s.add(f"pkg_cfg:{pkg_dir}")
        ext = table.extractions.get(rel_path)
        if ext is None:
            continue

        for imp in ext.imports:
            spec = imp.module_specifier
            tfile = imp_res.specifier_map.get(rel_path, {}).get(spec)
            if tfile is not None:
                s.add(f"file:{tfile}")
            if ext.language == "python":
                if imp.relative_level > 0:
                    cur = posixpath.dirname(rel_path)
                    for _ in range(imp.relative_level - 1):
                        cur = posixpath.dirname(cur)
                    mod = spec.lstrip(".").replace(".", "/")
                    base = f"{cur}/{mod}" if (cur and mod) else (cur or mod)
                    if base:
                        s.add(f"cand_py:{base}")
                    if not mod:
                        for orig, _alias in imp.imported_names:
                            if orig not in ("*", "__side_effect__"):
                                sib = f"{cur}/{orig}" if cur else orig
                                s.add(f"cand_py:{sib}")
                else:
                    s.add(f"mod_py:{spec}")
                    for orig, _alias in imp.imported_names:
                        if orig not in ("*", "__side_effect__"):
                            s.add(f"mod_py:{spec}.{orig}")
            else:
                if spec.startswith(("./", "../")) or spec in (".", ".."):
                    norm = posixpath.normpath(posixpath.join(posixpath.dirname(rel_path), spec))
                    s.add(f"cand:{_strip_known_ext(norm)}")
                else:
                    s.add(f"spec:{spec}")
                    pkg_pfx = (
                        "/".join(spec.split("/")[:2])
                        if spec.startswith("@")
                        else spec.split("/")[0]
                    )
                    s.add(f"pkg_name:{pkg_pfx}")

        for hf in ext.http_facts:
            if hf.fact_kind in ("server_route", "next_route", "client_request"):
                s.add(f"route:{hf.method.upper()}:{normalize_route(hf.raw_path)}")
            elif hf.fact_kind == "router_mount" and hf.mount_target:
                bind = imp_res.local_import_bindings.get(rel_path, {}).get(hf.mount_target.strip())
                if bind and not bind[2] and bind[0]:
                    s.add(f"file:{bind[0]}")
                    s.add(f"mount:{bind[0]}")

        for df in ext.data_facts:
            s.add(f"data:{df.domain}:{df.entity_key}")

    for src_file, call_name in call_res.bare_fallback_calls:
        if target_paths is None or src_file in target_paths:
            deps.setdefault(src_file, set()).add(f"bare:{call_name}")

    for ed in edges:
        sf = ed.source_file
        if not sf or (target_paths is not None and sf not in target_paths):
            continue
        if ed.family in (
            RelationFamily.IMPORTS,
            RelationFamily.CALLS,
            RelationFamily.INHERITS,
            RelationFamily.UI_LINK,
            RelationFamily.TESTS,
        ) and ed.dst_key.startswith(("sym:", "file:")):
            if ed.dst_key.startswith("file:"):
                tpath = ed.dst_key[5:]
            else:
                gnode = table.nodes.get(ed.dst_key)
                tpath = gnode.file_path if gnode and gnode.file_path else ""
            if tpath and tpath != sf:
                deps.setdefault(sf, set()).add(f"file:{tpath}")

    return deps


def load_old_surfaces(
    conn: sqlite3.Connection, paths: set[str] | None = None
) -> dict[str, FileSurface]:
    """Load persisted FileSurface records from SQLite (all or selected paths)."""
    if paths is not None and not paths:
        return {}
    if paths is None:
        rows = conn.execute(
            "SELECT file_path, exports_digest, decl_lines_digest, free_names_json, "
            "routes_json, data_keys_json, cfg_dir FROM file_surfaces"
        ).fetchall()
    else:
        plist = sorted(paths)
        rows = []
        for i in range(0, len(plist), 500):
            chunk = plist[i : i + 500]
            ph = ",".join("?" for _ in chunk)
            rows.extend(
                conn.execute(
                    f"SELECT file_path, exports_digest, decl_lines_digest, free_names_json, "
                    f"routes_json, data_keys_json, cfg_dir FROM file_surfaces "
                    f"WHERE file_path IN ({ph})",
                    chunk,
                ).fetchall()
            )
    out: dict[str, FileSurface] = {}
    for r in rows:
        out[str(r[0])] = FileSurface(
            file_path=str(r[0]),
            exports_digest=str(r[1]),
            decl_lines_digest=str(r[2]),
            free_names=tuple(json.loads(str(r[3]))),
            routes=tuple(json.loads(str(r[4]))),
            data_keys=tuple(json.loads(str(r[5]))),
            cfg_dir=str(r[6]),
        )
    return out


def _query_consumers_for_keys(conn: sqlite3.Connection, keys: set[str]) -> set[str]:
    if not keys:
        return set()
    klist = sorted(keys)
    found: set[str] = set()
    for i in range(0, len(klist), 500):
        chunk = klist[i : i + 500]
        ph = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"SELECT DISTINCT file_path FROM lookup_deps WHERE dep_key IN ({ph})",
            chunk,
        ).fetchall()
        for r in rows:
            found.add(str(r[0]))
    return found


def _filter_active_paths(
    paths: set[str],
    eligible_entries: dict[str, InventoryEntry],
    conn: sqlite3.Connection,
    removed: set[str],
    *,
    partial_inventory: bool,
) -> set[str]:
    """Keep paths in `eligible_entries`, or active SQLite `files` rows on sparse delta runs."""
    if not paths:
        return set()
    active = {p for p in paths if p in eligible_entries}
    if not partial_inventory:
        return active
    unknown = sorted(p for p in paths if p not in active and p not in removed)
    for i in range(0, len(unknown), 500):
        chunk = unknown[i : i + 500]
        ph = ",".join("?" for _ in chunk)
        for row in conn.execute(
            f"SELECT path FROM files WHERE path IN ({ph})", chunk
        ).fetchall():
            active.add(str(row[0]))
    return active


def plan_and_expand_closure(
    *,
    ws_id: str,
    last_ready_gen: int,
    inv: InventoryResult,
    changes: dict[str, ChangeKind],
    new_base_commit: str | None,
    prev_policy_fp: str | None,
    prev_base_commit: str | None,
    force_rebuild: bool,
    rebuild_threshold_ratio: float,
    conn: sqlite3.Connection,
    newly_parsed: dict[str, ExtractionResult],
    eligible_entries: dict[str, InventoryEntry],
    has_scip_change: bool = False,
    total_eligible_override: int | None = None,
    pkg_cfg_dirs_override: set[str] | None = None,
    partial_inventory: bool = False,
) -> tuple[ChangePlan, set[str], dict[str, FileSurface]]:
    """Construct a bounded ChangePlan and expand invalidation closure via SQLite lookup_deps."""
    added = tuple(sorted(p for p, k in changes.items() if k == ChangeKind.ADDED))
    modified = tuple(sorted(p for p, k in changes.items() if k == ChangeKind.MODIFIED))
    renamed = tuple(sorted(p for p, k in changes.items() if k == ChangeKind.RENAMED))
    removed = tuple(sorted(p for p, k in changes.items() if k == ChangeKind.DELETED))
    direct_changed = set(added) | set(modified) | set(renamed)

    moved_pairs: list[tuple[str, str]] = []
    if renamed and removed:
        del_sha_map: dict[str, str] = {}
        for d in removed:
            row = conn.execute("SELECT sha256 FROM files WHERE path = ?", (d,)).fetchone()
            if row is not None:
                del_sha_map[str(row[0])] = d
        for r_new in renamed:
            sha_new = eligible_entries[r_new].sha256
            if sha_new and sha_new in del_sha_map:
                moved_pairs.append((del_sha_map[sha_new], r_new))

    history_key = new_base_commit or "HEAD"
    only_cochange = (
        not force_rebuild
        and last_ready_gen > 0
        and prev_policy_fp == inv.policy_fingerprint
        and prev_base_commit != new_base_commit
        and not direct_changed
        and not removed
        and not has_scip_change
    )

    total_eligible = max(
        1,
        total_eligible_override if total_eligible_override is not None else len(eligible_entries),
    )
    change_ratio = (len(direct_changed) + len(removed)) / total_eligible

    full_reason: str | None = None
    if force_rebuild:
        full_reason = "forced_or_corrupt_recovery"
    elif last_ready_gen <= 0:
        full_reason = "initial_cold_index"
    elif prev_policy_fp != inv.policy_fingerprint:
        full_reason = "policy_changed"
    elif has_scip_change:
        full_reason = "scip_provider_changed"
    elif (
        conn.execute("SELECT 1 FROM file_surfaces LIMIT 1").fetchone() is None
        and total_eligible > 0
    ):
        full_reason = "missing_surface_index"
    elif any(
        posixpath.basename(p) in _ROOT_PACKAGE_CONFIGS and posixpath.dirname(p) == ""
        for p in (direct_changed | set(removed))
    ):
        full_reason = "root_package_config_changed"
    elif change_ratio > rebuild_threshold_ratio and total_eligible >= 25:
        full_reason = f"change_ratio_exceeded:{change_ratio:.2f}"

    if only_cochange:
        plan = ChangePlan(
            workspace_id=ws_id,
            expected_parent=last_ready_gen,
            policy_hash=inv.policy_fingerprint,
            history_key=history_key,
            added_paths=(),
            changed_paths=(),
            removed_paths=(),
            moved_pairs=(),
            parse_sources=(),
            search_document_changes=(),
            source_hash_changes=(),
            definition_additions=(),
            removals=(),
            metadata_changes=("base_commit",),
            invalidated_lookup_keys=("git:cochange",),
            affected_reference_ids=(),
            affected_scope_ids=(),
            changed_edge_keys=("cochange:*",),
            changed_graph_partitions=("cochange",),
            full_rebuild_reason=None,
            unresolved_dependencies=(),
            expected_work_counts={"parse": 0, "resolve_files": 0, "fts": 0, "cochange_only": 1},
        )
        return plan, set(), {}

    # Compute producer surfaces for newly parsed files and load old surfaces for touched paths
    check_surface_paths = direct_changed | set(removed)
    old_surfaces = load_old_surfaces(conn, check_surface_paths)
    _cfg_set = (
        "package.json",
        "pyproject.toml",
        "tsconfig.json",
        "jsconfig.json",
        "go.mod",
        "Cargo.toml",
    )
    pkg_cfg_dirs = (
        set(pkg_cfg_dirs_override)
        if pkg_cfg_dirs_override is not None
        else {
            posixpath.dirname(p)
            for p in eligible_entries
            if posixpath.basename(p) in _cfg_set
        }
    )
    pkg_cfg_dirs.add("")
    new_surfaces: dict[str, FileSurface] = {}
    for p, ext in newly_parsed.items():
        new_surfaces[p] = compute_file_surface(
            p, ext, pkg_dir=_nearest_dir_from_set(p, pkg_cfg_dirs)
        )

    if full_reason is not None:
        all_active = set(eligible_entries)
        plan = ChangePlan(
            workspace_id=ws_id,
            expected_parent=last_ready_gen,
            policy_hash=inv.policy_fingerprint,
            history_key=history_key,
            added_paths=added,
            changed_paths=modified + renamed,
            removed_paths=removed,
            moved_pairs=tuple(moved_pairs),
            parse_sources=tuple(sorted(newly_parsed)),
            search_document_changes=tuple(sorted(direct_changed | set(removed))),
            source_hash_changes=tuple(sorted(direct_changed | set(removed))),
            definition_additions=added,
            removals=removed,
            metadata_changes=(),
            invalidated_lookup_keys=("*",),
            affected_reference_ids=(),
            affected_scope_ids=tuple(sorted(all_active)),
            changed_edge_keys=(),
            changed_graph_partitions=tuple(sorted(pkg_cfg_dirs)),
            full_rebuild_reason=full_reason,
            unresolved_dependencies=(),
            expected_work_counts={
                "parse": len(newly_parsed),
                "resolve_files": len(all_active),
                "fts": len(direct_changed | set(removed)),
            },
        )
        return plan, all_active, new_surfaces

    # Incremental bounded invalidation closure
    seed_keys: set[str] = set()
    propagate_files: set[str] = set(added) | set(renamed) | set(removed)
    direct_only_dependents: set[str] = set()
    extra_dir_files: set[str] = set()

    for p in direct_changed:
        old_s = old_surfaces.get(p)
        new_s = new_surfaces.get(p)
        is_path_mut = p in added or p in renamed
        pkeys = producer_keys_for_path(p, old_s, new_s, path_changed=is_path_mut)
        seed_keys.update(pkeys)
        if (
            old_s is None
            or new_s is None
            or old_s.exports_digest != new_s.exports_digest
            or is_path_mut
        ):
            propagate_files.add(p)

        # Mounted router consistency: wake mounters or mounted child routers & route consumers
        old_r = set(old_s.routes) if old_s else set()
        new_r = set(new_s.routes) if new_s else set()
        if old_r ^ new_r:
            mounters = _query_consumers_for_keys(conn, {f"mount:{p}"})
            extra_dir_files.update(mounters)
            if mounters:
                for rk in old_r ^ new_r:
                    meth_s, _, path_s = rk.partition(":")
                    esc_path = path_s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                    for rrow in conn.execute(
                        "SELECT DISTINCT file_path FROM lookup_deps "
                        "WHERE dep_key LIKE ? ESCAPE '\\'",
                        (f"route:{meth_s}:%{esc_path}",),
                    ).fetchall():
                        extra_dir_files.add(str(rrow[0]))

        mounted_rows = conn.execute(
            "SELECT dep_key FROM lookup_deps WHERE file_path = ? AND dep_key LIKE 'mount:%'",
            (p,),
        ).fetchall()
        mounted_targets = {str(r[0])[6:] for r in mounted_rows}
        if new_s and new_s.mount_targets and old_s != new_s:
            imp_file_rows = conn.execute(
                "SELECT dep_key FROM lookup_deps WHERE file_path = ? AND dep_key LIKE 'file:%'",
                (p,),
            ).fetchall()
            mounted_targets.update(str(r[0])[5:] for r in imp_file_rows)
        if mounted_targets:
            extra_dir_files.update(mounted_targets)
            mt_surfs = load_old_surfaces(conn, mounted_targets)
            for mf_s in mt_surfs.values():
                for rk in mf_s.routes:
                    seed_keys.add(f"route:{rk}")
                    meth_s, _, path_s = rk.partition(":")
                    esc_path = path_s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                    for rrow in conn.execute(
                        "SELECT DISTINCT file_path FROM lookup_deps "
                        "WHERE dep_key LIKE ? ESCAPE '\\'",
                        (f"route:{meth_s}:%{esc_path}",),
                    ).fetchall():
                        extra_dir_files.add(str(rrow[0]))

    for p in removed:
        old_s = old_surfaces.get(p)
        pkeys = producer_keys_for_path(p, old_s, None, path_changed=True)
        seed_keys.update(pkeys)
        if old_s and old_s.routes:
            mounters = _query_consumers_for_keys(conn, {f"mount:{p}"})
            extra_dir_files.update(mounters)
        mounted_rows = conn.execute(
            "SELECT dep_key FROM lookup_deps WHERE file_path = ? AND dep_key LIKE 'mount:%'",
            (p,),
        ).fetchall()
        if mounted_rows:
            mt_set = {str(r[0])[6:] for r in mounted_rows}
            extra_dir_files.update(mt_set)
            mt_surfs = load_old_surfaces(conn, mt_set)
            for mf_s in mt_surfs.values():
                for rk in mf_s.routes:
                    seed_keys.add(f"route:{rk}")

    # Also handle newly added/removed subdirectory or root configs (tsconfig/jsconfig/__init__)
    for p in direct_changed | set(removed):
        if is_config_affecting_path(p):
            cdir_p = posixpath.dirname(p)
            bname = posixpath.basename(p)
            if cdir_p:
                esc_cdir = cdir_p.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                rows = conn.execute(
                    "SELECT path FROM files WHERE path LIKE ? ESCAPE '\\'", (f"{esc_cdir}/%",)
                ).fetchall()
                for r in rows:
                    extra_dir_files.add(str(r[0]))
                for ep in eligible_entries:
                    if ep.startswith(f"{cdir_p}/"):
                        extra_dir_files.add(ep)
            elif bname in ("tsconfig.json", "jsconfig.json"):
                for ep in eligible_entries:
                    if ep.endswith((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")):
                        extra_dir_files.add(ep)
            else:
                seed_keys.add("pkg_cfg:")

    # Data entity re-ownership on delete/removal: wake surviving producers
    data_keys_affected = {k for k in seed_keys if k.startswith("data:")}
    if data_keys_affected:
        extra_dir_files.update(_query_consumers_for_keys(conn, data_keys_affected))

    removed_set = set(removed)
    consumer_hits = _query_consumers_for_keys(conn, seed_keys)
    affected_active: set[str] = _filter_active_paths(
        direct_changed | direct_only_dependents | extra_dir_files | consumer_hits,
        eligible_entries,
        conn,
        removed_set,
        partial_inventory=partial_inventory,
    )

    # Cycle-safe multi-hop BFS across exporters / mounts / heritage (including newly woken hops)
    initial_frontier = propagate_files | (affected_active - direct_changed)
    frontier = [p for p in sorted(initial_frontier) if p in affected_active or p in removed_set]
    visited_prop: set[str] = set(frontier)
    prop_surfaces = dict(old_surfaces)
    prop_surfaces.update(new_surfaces)

    while frontier:
        batch_keys = {f"file:{p}" for p in frontier}
        seed_keys.update(batch_keys)
        dependents = _query_consumers_for_keys(conn, batch_keys)
        active_deps = _filter_active_paths(
            dependents,
            eligible_entries,
            conn,
            removed_set,
            partial_inventory=partial_inventory,
        )
        next_frontier: list[str] = []
        missing_surf = {d for d in active_deps if d not in prop_surfaces}
        if missing_surf:
            prop_surfaces.update(load_old_surfaces(conn, missing_surf))
        for dep in sorted(active_deps):
            affected_active.add(dep)
            if dep not in visited_prop:
                visited_prop.add(dep)
                surf_d = prop_surfaces.get(dep)
                if (
                    surf_d is None
                    or surf_d.mount_targets
                    or is_config_affecting_path(dep)
                    or dep.endswith(".py")
                    or bool(surf_d.exports_digest)
                ):
                    next_frontier.append(dep)
        frontier = next_frontier

    # Note any affected files referencing unresolved specs stay tracked in plan
    def_adds = tuple(sorted(added))
    partitions = tuple(
        sorted({_nearest_dir_from_set(p, pkg_cfg_dirs) or "." for p in affected_active})
    )
    unres_deps = tuple(
        sorted(k for k in seed_keys if k.startswith(("spec:", "cand:", "mod_py:", "bare:")))
    )
    plan = ChangePlan(
        workspace_id=ws_id,
        expected_parent=last_ready_gen,
        policy_hash=inv.policy_fingerprint,
        history_key=history_key,
        added_paths=added,
        changed_paths=modified + renamed,
        removed_paths=removed,
        moved_pairs=tuple(moved_pairs),
        parse_sources=tuple(sorted(newly_parsed)),
        search_document_changes=tuple(sorted(direct_changed | set(removed))),
        source_hash_changes=tuple(sorted(direct_changed | set(removed))),
        definition_additions=def_adds,
        removals=removed,
        metadata_changes=(),
        invalidated_lookup_keys=tuple(sorted(seed_keys)),
        affected_reference_ids=(),
        affected_scope_ids=tuple(sorted(affected_active)),
        changed_edge_keys=(),
        changed_graph_partitions=partitions,
        full_rebuild_reason=None,
        unresolved_dependencies=unres_deps,
        expected_work_counts={
            "parse": len(newly_parsed),
            "resolve_files": len(affected_active),
            "fts": len(direct_changed | set(removed)),
        },
    )
    return plan, affected_active, new_surfaces


def gather_context_paths_for_delta(
    conn: sqlite3.Connection,
    active_affected: set[str],
    eligible_entries: dict[str, InventoryEntry],
    *,
    newly_parsed: Mapping[str, ExtractionResult] | None = None,
    cfg_contents: Mapping[str, tuple[bytes, object]] | None = None,
    all_known_override: set[str] | None = None,
) -> set[str]:
    """Expand `active_affected` with transitive outbound targets/mounts/configs for delta runs."""
    all_known = all_known_override if all_known_override is not None else set(eligible_entries)
    ctx: set[str] = set(active_affected)
    for p in eligible_entries:
        fname = posixpath.basename(p)
        if fname in (
            "package.json",
            "tsconfig.json",
            "jsconfig.json",
            "pyproject.toml",
            "go.mod",
            "Cargo.toml",
        ):
            ctx.add(p)

    # Pull in any mounting parent files so route prefixes remain accurate for child routers
    if active_affected:
        mount_keys = {f"mount:{p}" for p in active_affected}
        for m in _query_consumers_for_keys(conn, mount_keys):
            if m in all_known:
                ctx.add(m)

    cfg_map = cfg_contents or {}
    tsconfigs = load_tsconfig_map(cfg_map)
    _, pkg_names = _discover_packages(cfg_map)
    pkg_roots = python_import_roots(all_known)
    struct_ctx = StructuralImportContext()
    parsed_now = newly_parsed or {}

    # Bounded BFS along outbound `file:<target>` & fresh import targets up to 8 hops
    frontier = sorted(ctx)
    seen = set(frontier)
    for _ in range(8):
        if not frontier:
            break
        targets: set[str] = set()
        sql_lookup_paths: list[str] = []
        for p in frontier:
            if p in parsed_now:
                ext = parsed_now[p]
                for imp in ext.imports:
                    if ext.language == "python":
                        tgt, _ext_flag, _note = resolve_python_import(p, imp, all_known, pkg_roots)
                    elif ext.language in ("javascript", "jsx", "typescript", "tsx"):
                        tgt, _ext_flag, _note = resolve_js_ts_specifier(
                            p,
                            imp.module_specifier,
                            all_known,
                            tsconfigs,
                            pkg_names,
                            cfg_map,
                        )
                    else:
                        tgt, _ext_flag, _note = resolve_structural_import(
                            p,
                            ext.language,
                            imp,
                            all_known,
                            cfg_map,
                            struct_ctx,
                        )
                    if tgt is not None and tgt in all_known:
                        targets.add(tgt)
            else:
                sql_lookup_paths.append(p)

        for i in range(0, len(sql_lookup_paths), 500):
            fchunk = sql_lookup_paths[i : i + 500]
            ph = ",".join("?" for _ in fchunk)
            rows = conn.execute(
                f"SELECT dep_key FROM lookup_deps "
                f"WHERE file_path IN ({ph}) AND dep_key LIKE 'file:%'",
                fchunk,
            ).fetchall()
            for r in rows:
                t = str(r[0])[5:]
                if t in all_known:
                    targets.add(t)

        new_nodes = sorted(t for t in targets if t not in seen)
        if not new_nodes:
            break
        seen.update(new_nodes)
        ctx.update(new_nodes)
        frontier = new_nodes
    return ctx


def load_cached_extractions_for_paths(
    conn: sqlite3.Connection,
    paths: set[str],
    eligible_entries: dict[str, InventoryEntry],
    registry: Any,
    already_parsed: dict[str, ExtractionResult],
    cas: SourceStore,
    parse_fn: Callable[[str, bytes, str, Any], ExtractionResult],
) -> dict[str, ExtractionResult]:
    """Load extraction_cache ONLY for `paths - already_parsed` instead of full-table scan."""
    out: dict[str, ExtractionResult] = {
        p: ext for p, ext in already_parsed.items() if p in paths
    }
    needed = sorted(p for p in paths if p not in out and p in eligible_entries)
    if not needed:
        return out

    cached_blobs: dict[tuple[str, str, str, str], bytes] = {}
    for i in range(0, len(needed), 400):
        chunk = needed[i : i + 400]
        ph = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"SELECT path, sha256, language, parser_version, payload FROM extraction_cache "
            f"WHERE path IN ({ph})",
            chunk,
        ).fetchall()
        for r in rows:
            cached_blobs[(str(r[0]), str(r[1]), str(r[2]), str(r[3]))] = bytes(r[4])

    for p in needed:
        entry = eligible_entries[p]
        lang = entry.language or "text"
        spec = registry.get(lang)
        pver = spec.parser_version if spec else "builtin"
        assert entry.sha256 is not None
        blob = cached_blobs.get((p, entry.sha256, lang, pver))
        if blob is not None:
            out[p] = deserialize_extraction(blob)
        else:
            raw = cas.recover_bytes(entry.sha256)
            out[p] = parse_fn(p, raw, lang, registry)
    return out


def make_staged_short_name_lookup(
    conn: sqlite3.Connection,
    table: SymbolTable,
    excluded_paths: set[str],
) -> Callable[[str], list[GraphNode]]:
    """Return StagedView short-name lookup combining fresh context table + untouched SQLite."""
    cache: dict[str, list[GraphNode]] = {}

    def _lookup(short_name: str) -> list[GraphNode]:
        if short_name in cache:
            return cache[short_name]
        merged: dict[str, GraphNode] = {
            nd.symbol_key: nd for nd in table.by_short_name.get(short_name, ())
        }
        rows = conn.execute(
            "SELECT symbol_key, file_path, kind, subtype, qualname, short_name, signature, "
            "byte_start, byte_end, line_start, line_end, metadata_json "
            "FROM nodes WHERE short_name = ? AND kind = ?",
            (short_name, int(NodeKind.SYMBOL)),
        ).fetchall()
        for r in rows:
            skey = str(r[0])
            fpath = str(r[1]) if r[1] else None
            if fpath and fpath in excluded_paths:
                continue
            if skey not in merged:
                merged[skey] = GraphNode(
                    symbol_key=skey,
                    kind=NodeKind(int(r[2])),
                    subtype=str(r[3]),
                    qualname=str(r[4]),
                    short_name=str(r[5]),
                    file_path=fpath,
                    signature=str(r[6]),
                    byte_start=int(r[7]),
                    byte_end=int(r[8]),
                    line_start=int(r[9]),
                    line_end=int(r[10]),
                    metadata=json.loads(str(r[11])) if r[11] else {},
                )
        res = list(merged.values())
        cache[short_name] = res
        return res

    return _lookup


def make_staged_external_routes_lookup(
    conn: sqlite3.Connection,
    excluded_paths: set[str],
) -> Callable[[str, str], list[GraphNode]]:
    """Return StagedView ROUTE node lookup for untouched backend files via idx_nodes_qualname."""
    cache: dict[tuple[str, str], list[GraphNode]] = {}

    def _lookup(method: str, norm_path: str) -> list[GraphNode]:
        key = (method, norm_path)
        if key in cache:
            return cache[key]
        qname = f"{method.upper()} {norm_path}"
        rows = conn.execute(
            "SELECT symbol_key, file_path, kind, subtype, qualname, short_name, signature, "
            "byte_start, byte_end, line_start, line_end, metadata_json "
            "FROM nodes WHERE qualname = ? AND kind = ?",
            (qname, int(NodeKind.ROUTE)),
        ).fetchall()
        out: list[GraphNode] = []
        for r in rows:
            fpath = str(r[1]) if r[1] else None
            if fpath and fpath in excluded_paths:
                continue
            out.append(
                GraphNode(
                    symbol_key=str(r[0]),
                    kind=NodeKind(int(r[2])),
                    subtype=str(r[3]),
                    qualname=str(r[4]),
                    short_name=str(r[5]),
                    file_path=fpath,
                    signature=str(r[6]),
                    byte_start=int(r[7]),
                    byte_end=int(r[8]),
                    line_start=int(r[9]),
                    line_end=int(r[10]),
                    metadata=json.loads(str(r[11])) if r[11] else {},
                )
            )
        cache[key] = out
        return out

    return _lookup


def _filter_edges_by_sources(
    edges: list[GraphEdge],
    allowed_sources: set[str],
) -> list[GraphEdge]:
    return [ed for ed in edges if ed.source_file in allowed_sources]


def _reconcile_table_rows(
    conn: sqlite3.Connection,
    *,
    active_affected: set[str],
    removed_paths: set[str],
    inv: InventoryResult,
    final_inventory: list[InventoryEntry],
    eligible_entries: dict[str, InventoryEntry],
    extractions: dict[str, ExtractionResult],
    table: SymbolTable,
    all_refs: list[ReferenceSite],
    all_edges: list[GraphEdge],
    all_nodes: dict[str, GraphNode],
    new_surfaces: dict[str, FileSurface],
    new_deps: dict[str, set[str]],
    cas: SourceStore,
    next_gen: int,
    partial_inventory: bool = False,
    last_ready_gen: int = 0,
) -> dict[str, int]:
    """Surgically update only changed inventory, files, FTS, nodes, refs, and edges."""
    wc: dict[str, int] = {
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
        "ogcsr_topology_changed": 0,
    }

    inv_new_map = {e.path: e for e in final_inventory}
    if partial_inventory:
        inv_deletes = sorted(removed_paths)
        old_inv_rows: dict[str, tuple[Any, ...]] = {}
        inv_keys = sorted(inv_new_map)
        for i in range(0, len(inv_keys), 400):
            chunk = inv_keys[i : i + 400]
            ph = ",".join("?" for _ in chunk)
            for r in conn.execute(
                f"SELECT path, entry_kind, status, reason, language, support_level, size, "
                f"mtime_ns, sha256, parse_status, git_tracked, is_binary, encoding, "
                f"encoding_reliable, line_ending FROM inventory WHERE path IN ({ph})",
                chunk,
            ).fetchall():
                old_inv_rows[str(r[0])] = (
                    str(r[1]),
                    str(r[2]),
                    r[3],
                    r[4],
                    r[5],
                    int(r[6]),
                    int(r[7]),
                    r[8],
                    str(r[9]),
                    int(r[10]),
                    int(r[11]),
                    r[12],
                    int(r[13]),
                    r[14],
                )
    else:
        old_inv_rows = {
            str(r[0]): (
                str(r[1]),
                str(r[2]),
                r[3],
                r[4],
                r[5],
                int(r[6]),
                int(r[7]),
                r[8],
                str(r[9]),
                int(r[10]),
                int(r[11]),
                r[12],
                int(r[13]),
                r[14],
            )
            for r in conn.execute(
                "SELECT path, entry_kind, status, reason, language, support_level, size, mtime_ns, "
                "sha256, parse_status, git_tracked, is_binary, encoding, encoding_reliable, "
                "line_ending FROM inventory"
            ).fetchall()
        }
        inv_deletes = sorted(p for p in old_inv_rows if p not in inv_new_map)
    if inv_deletes:
        for i in range(0, len(inv_deletes), 400):
            chunk = inv_deletes[i : i + 400]
            ph = ",".join("?" for _ in chunk)
            conn.execute(f"DELETE FROM inventory WHERE path IN ({ph})", chunk)
        wc["sql_inventory_touched"] += len(inv_deletes)

    inv_upserts: list[tuple[Any, ...]] = []
    for p, e in inv_new_map.items():
        status_str = str(e.status)
        reason_val = e.reason
        pstat_str = str(e.parse_status)
        # Preserve parsed inventory status/parse_status for untouched files not loaded into delta
        if p not in extractions and p not in active_affected and p in old_inv_rows:
            old_r_inv = old_inv_rows[p]
            if (
                old_r_inv[0] == str(e.entry_kind)
                and old_r_inv[7] == e.sha256
                and e.status == InventoryStatus.INDEXED
            ):
                status_str = old_r_inv[1]
                reason_val = old_r_inv[2]
                pstat_str = old_r_inv[8]
        sig_new = (
            str(e.entry_kind),
            status_str,
            reason_val,
            e.language,
            e.support_level,
            e.size,
            e.mtime_ns,
            e.sha256,
            pstat_str,
            int(e.git_tracked),
            int(e.is_binary),
            e.encoding,
            int(e.encoding_reliable),
            e.line_ending,
        )
        if old_inv_rows.get(p) != sig_new:
            inv_upserts.append((*((p,) + sig_new), next_gen, inv.policy_version))
    if inv_upserts:
        conn.executemany(
            "INSERT OR REPLACE INTO inventory(path, entry_kind, status, reason, language, "
            "support_level, size, mtime_ns, sha256, parse_status, git_tracked, is_binary, "
            "encoding, encoding_reliable, line_ending, generation, policy_version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            inv_upserts,
        )
        wc["sql_inventory_touched"] += len(inv_upserts)

    if partial_inventory:
        existing_files: dict[str, tuple[int, str, str]] = {}
        file_q_paths = sorted(active_affected | removed_paths)
        for i in range(0, len(file_q_paths), 400):
            chunk = file_q_paths[i : i + 400]
            ph = ",".join("?" for _ in chunk)
            for r in conn.execute(
                f"SELECT path, file_id, sha256, parse_status FROM files WHERE path IN ({ph})",
                chunk,
            ).fetchall():
                existing_files[str(r[0])] = (int(r[1]), str(r[2]), str(r[3]))
        del_file_paths = sorted(p for p in removed_paths if p in existing_files)
    else:
        existing_files = {
            str(r[0]): (int(r[1]), str(r[2]), str(r[3]))
            for r in conn.execute(
                "SELECT path, file_id, sha256, parse_status FROM files"
            ).fetchall()
        }
        del_file_paths = sorted(p for p in existing_files if p not in eligible_entries)
    prev_sha_for_gs: dict[str, str] = {
        p: existing_files[p][1] for p in (active_affected | removed_paths) if p in existing_files
    }
    changed_gs_rows: list[tuple[int, str, str]] = []
    for p in del_file_paths:
        fid = existing_files[p][0]
        if partial_inventory and last_ready_gen > 0 and p in prev_sha_for_gs:
            changed_gs_rows.append((last_ready_gen, p, prev_sha_for_gs[p]))
        delete_fts_document(conn, fid)
        conn.execute("DELETE FROM files WHERE file_id = ?", (fid,))
        wc["sql_files_touched"] += 1
        wc["sql_fts_touched"] += 1

    file_id_map: dict[str, int] = {
        p: v[0] for p, v in existing_files.items() if p in eligible_entries
    }
    for p in sorted(active_affected):
        if p not in eligible_entries:
            continue
        entry = eligible_entries[p]
        ext = extractions[p]
        assert entry.sha256 is not None
        pstat_str = str(ext.parse_status)
        stored_sz = cas.stored_size(entry.sha256)
        comp_size = stored_sz if stored_sz is not None else entry.size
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
        if p in existing_files:
            fid, old_sha, old_pstat = existing_files[p]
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
            if old_sha != entry.sha256 or old_pstat != pstat_str:
                wc["sql_files_touched"] += 1
            if old_sha != entry.sha256:
                if partial_inventory:
                    if last_ready_gen > 0:
                        changed_gs_rows.append((last_ready_gen, p, old_sha))
                    changed_gs_rows.append((next_gen, p, entry.sha256))
                if p in inv.contents:
                    raw_bytes, obs = inv.contents[p]
                    if obs.text is not None:
                        body_txt = obs.text
                    else:
                        try:
                            body_txt = raw_bytes.decode(entry.encoding or "utf-8", "replace")
                        except LookupError:
                            body_txt = raw_bytes.decode("utf-8", "replace")
                else:
                    raw_rec = cas.recover_bytes(entry.sha256)
                    try:
                        body_txt = raw_rec.decode(entry.encoding or "utf-8", "replace")
                    except LookupError:
                        body_txt = raw_rec.decode("utf-8", "replace")
                if is_pure_data_fts_excluded(entry.size, len(ext.symbols)):
                    delete_fts_document(conn, fid)
                else:
                    upsert_fts_document(
                        conn, fid, p, ext.identifiers_text, ext.literals_text, body_txt
                    )
                wc["sql_fts_touched"] += 1
        else:
            conn.execute(
                "INSERT INTO files(path, language, sha256, size, mtime_ns, "
                "parse_status, generation, encoding, encoding_reliable, line_ending) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    p,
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
            file_id_map[p] = fid
            wc["sql_files_touched"] += 1
            if partial_inventory:
                changed_gs_rows.append((next_gen, p, entry.sha256))
            if p in inv.contents:
                raw_bytes, obs = inv.contents[p]
                if obs.text is not None:
                    body_txt = obs.text
                else:
                    try:
                        body_txt = raw_bytes.decode(entry.encoding or "utf-8", "replace")
                    except LookupError:
                        body_txt = raw_bytes.decode("utf-8", "replace")
            else:
                raw_rec = cas.recover_bytes(entry.sha256)
                try:
                    body_txt = raw_rec.decode(entry.encoding or "utf-8", "replace")
                except LookupError:
                    body_txt = raw_rec.decode("utf-8", "replace")
            if not is_pure_data_fts_excluded(entry.size, len(ext.symbols)):
                upsert_fts_document(
                    conn, fid, p, ext.identifiers_text, ext.literals_text, body_txt
                )
                wc["sql_fts_touched"] += 1

    if partial_inventory and last_ready_gen > 0:
        if changed_gs_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO generation_sources(gen, path, sha256) VALUES (?, ?, ?)",
                changed_gs_rows,
            )
    else:
        conn.execute(
            "INSERT OR REPLACE INTO generation_sources(gen, path, sha256) "
            "SELECT ?, path, sha256 FROM files",
            (next_gen,),
        )

    # 3. Surgical nodes diff for touched paths + PACKAGE/ROUTE/DATA_ENTITY reconciliation
    from ontograph.index.incremental import (
        encode_slim_json,
        should_persist_ref_tier,
        table_col_is_nullable,
    )

    nodes_meta_null = table_col_is_nullable(conn, "nodes", "metadata_json")
    refs_ev_null = table_col_is_nullable(conn, "refs", "evidence_json")
    edges_meta_null = table_col_is_nullable(conn, "edges", "metadata_json")

    touched_scope = active_affected | removed_paths
    scope_list = sorted(touched_scope)

    desired_nodes: dict[str, GraphNode] = {}
    for nd in all_nodes.values():
        if nd.kind == NodeKind.UNRESOLVED:
            continue
        if (
            nd.kind == NodeKind.PACKAGE
            or nd.file_path in active_affected
            or nd.kind in (NodeKind.ROUTE, NodeKind.DATA_ENTITY)
        ):
            desired_nodes[nd.symbol_key] = nd

    old_scope_nodes: dict[str, tuple[int, tuple[Any, ...]]] = {}
    _node_cols = (
        "SELECT symbol_key, node_id, file_id, file_path, kind, subtype, qualname, short_name, "
        "signature, byte_start, byte_end, line_start, line_end, metadata_json FROM nodes "
    )

    def _add_old_node_rows(rows_list: list[Any]) -> None:
        for r in rows_list:
            old_scope_nodes[str(r[0])] = (
                int(r[1]),
                (
                    int(r[2]) if r[2] is not None else None,
                    str(r[3]) if r[3] is not None else None,
                    int(r[4]),
                    str(r[5]),
                    str(r[6]),
                    str(r[7]),
                    str(r[8]),
                    int(r[9]),
                    int(r[10]),
                    int(r[11]),
                    int(r[12]),
                    str(r[13]) if r[13] is not None else None,
                ),
            )

    scope_fids = sorted({file_id_map[p] for p in scope_list if p in file_id_map})
    for i in range(0, len(scope_fids), 400):
        fid_chunk = scope_fids[i : i + 400]
        ph = ",".join("?" for _ in fid_chunk)
        _add_old_node_rows(
            conn.execute(f"{_node_cols} WHERE file_id IN ({ph})", fid_chunk).fetchall()
        )
    if removed_paths:
        rem_only = sorted(removed_paths)
        for i in range(0, len(rem_only), 400):
            chunk = rem_only[i : i + 400]
            ph = ",".join("?" for _ in chunk)
            _add_old_node_rows(
                conn.execute(f"{_node_cols} WHERE file_path IN ({ph})", chunk).fetchall()
            )

    _add_old_node_rows(
        conn.execute(f"{_node_cols} WHERE kind = ?", (int(NodeKind.PACKAGE),)).fetchall()
    )

    shared_desired_keys = sorted(
        k
        for k, nd in desired_nodes.items()
        if k not in old_scope_nodes and nd.kind in (NodeKind.ROUTE, NodeKind.DATA_ENTITY)
    )
    for i in range(0, len(shared_desired_keys), 400):
        chunk = shared_desired_keys[i : i + 400]
        ph = ",".join("?" for _ in chunk)
        _add_old_node_rows(
            conn.execute(f"{_node_cols} WHERE symbol_key IN ({ph})", chunk).fetchall()
        )

    # Identify surviving DATA_ENTITY keys on untouched files when a producer disappeared
    all_touched_data_keys = sorted(
        sk
        for sk, (_nid, rsig) in old_scope_nodes.items()
        if int(rsig[2]) == int(NodeKind.DATA_ENTITY)
        and rsig[1] in touched_scope
        and sk not in desired_nodes
    )
    for dk_sym in all_touched_data_keys:
        dep_key = dk_sym
        surv_rows = conn.execute(
            "SELECT file_path FROM lookup_deps WHERE dep_key = ? ORDER BY file_path ASC",
            (dep_key,),
        ).fetchall()
        for r_sf in surv_rows:
            fp_sf = str(r_sf[0])
            if fp_sf in removed_paths or fp_sf in active_affected:
                continue
            blob_row = conn.execute(
                "SELECT e.payload FROM files f "
                "JOIN extraction_cache e ON e.path = f.path AND e.sha256 = f.sha256 "
                "AND e.language = f.language "
                "WHERE f.path = ? LIMIT 1",
                (fp_sf,),
            ).fetchone()
            if blob_row is None:
                continue
            ext_surv = deserialize_extraction(bytes(blob_row[0]))
            for df in ext_surv.data_facts:
                if data_node_key(df.domain, df.entity_key) == dk_sym:
                    desired_nodes[dk_sym] = GraphNode(
                        symbol_key=dk_sym,
                        kind=NodeKind.DATA_ENTITY,
                        subtype=df.domain,
                        qualname=df.entity_key,
                        short_name=df.entity_key.split(":")[-1],
                        file_path=fp_sf,
                        byte_start=df.byte_start,
                        byte_end=df.byte_end,
                        line_start=df.line_start,
                        line_end=df.line_end,
                        metadata={"domain": df.domain},
                    )
                    break
            break

    # Preserve existing PACKAGE/ROUTE/DATA_ENTITY nodes belonging to untouched files
    _pkg_cfg_names = (
        "package.json",
        "tsconfig.json",
        "jsconfig.json",
        "pyproject.toml",
        "go.mod",
        "Cargo.toml",
    )
    active_pkg_keys = {
        package_node_key(posixpath.dirname(p))
        for p in eligible_entries
        if posixpath.basename(p) in _pkg_cfg_names
    } | {package_node_key("")}

    node_deletes: list[int] = []
    for skey, (nid, row_sig) in old_scope_nodes.items():
        k_int = int(row_sig[2])
        old_fp = row_sig[1]
        if skey in desired_nodes:
            continue
        if k_int == int(NodeKind.PACKAGE):
            if skey not in active_pkg_keys:
                node_deletes.append(nid)
        elif k_int in (int(NodeKind.ROUTE), int(NodeKind.DATA_ENTITY)):
            if old_fp in touched_scope:
                node_deletes.append(nid)
        else:
            node_deletes.append(nid)

    if node_deletes:
        for i in range(0, len(node_deletes), 400):
            nid_chunk = node_deletes[i : i + 400]
            ph = ",".join("?" for _ in nid_chunk)
            conn.execute(f"DELETE FROM nodes WHERE node_id IN ({ph})", nid_chunk)
        wc["sql_nodes_deleted"] += len(node_deletes)

    node_updates: list[tuple[Any, ...]] = []
    node_inserts: list[tuple[Any, ...]] = []
    for nd in sorted(desired_nodes.values(), key=lambda x: (int(x.kind), x.symbol_key)):
        # Keep canonical lexicographically smaller owner if untouched file owns DATA_ENTITY/ROUTE
        existing_entry = old_scope_nodes.get(nd.symbol_key)
        if existing_entry is not None and nd.kind in (NodeKind.DATA_ENTITY, NodeKind.ROUTE):
            ex_fp = existing_entry[1][1]
            if ex_fp and ex_fp not in touched_scope and nd.file_path and ex_fp < nd.file_path:
                continue

        fid_val = file_id_map.get(nd.file_path) if nd.file_path else None
        meta_s = encode_slim_json(
            nd.metadata,
            nullable=nodes_meta_null,
            strip_default_reliability=(nd.kind == NodeKind.SYMBOL),
        )
        new_sig = (
            fid_val,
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
            meta_s,
        )
        if existing_entry is not None:
            nid, old_sig = existing_entry
            if old_sig != new_sig:
                node_updates.append((*new_sig, nid))
                if int(old_sig[2]) != int(new_sig[2]):
                    wc["ogcsr_topology_changed"] = 1
        else:
            node_inserts.append((nd.symbol_key, *new_sig))

    if node_updates:
        conn.executemany(
            "UPDATE nodes SET file_id=?, file_path=?, kind=?, subtype=?, qualname=?, short_name=?, "
            "signature=?, byte_start=?, byte_end=?, line_start=?, line_end=?, metadata_json=? "
            "WHERE node_id=?",
            node_updates,
        )
        wc["sql_nodes_updated"] += len(node_updates)

    if node_inserts:
        conn.executemany(
            "INSERT INTO nodes(symbol_key, file_id, file_path, kind, subtype, "
            "qualname, short_name, signature, byte_start, byte_end, line_start, "
            "line_end, metadata_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            node_inserts,
        )
        wc["sql_nodes_inserted"] += len(node_inserts)

    # Build targeted symbol_key -> node_id lookup ONLY for symbols touched by refs & edges
    needed_sym_keys: set[str] = {rf.owner_key for rf in all_refs}
    needed_sym_keys.update(rf.target_key for rf in all_refs if rf.target_key)
    for ed in all_edges:
        needed_sym_keys.add(ed.src_key)
        needed_sym_keys.add(ed.dst_key)
    node_key_to_id: dict[str, int] = {}
    need_list = sorted(needed_sym_keys)
    for i in range(0, len(need_list), 400):
        chunk = need_list[i : i + 400]
        ph = ",".join("?" for _ in chunk)
        for r in conn.execute(
            f"SELECT symbol_key, node_id FROM nodes WHERE symbol_key IN ({ph})", chunk
        ).fetchall():
            node_key_to_id[str(r[0])] = int(r[1])

    # 4. Surgical refs diff for active_affected (removed files already cascaded via files)
    act_list = sorted(active_affected)
    act_fids = sorted({file_id_map[p] for p in act_list if p in file_id_map})
    old_refs_map: dict[str, tuple[int, tuple[Any, ...]]] = {}
    for i in range(0, len(act_fids), 400):
        fid_chunk = act_fids[i : i + 400]
        ph = ",".join("?" for _ in fid_chunk)
        for r in conn.execute(
            f"SELECT ref_key, ref_id, owner_node_id, owner_key, source_file_id, source_file, "
            f"raw_name, kind, byte_start, byte_end, line_start, line_end, receiver_expr, arity, "
            f"resolution_status, target_node_id, target_key, confidence, provenance, evidence_json "
            f"FROM refs WHERE source_file_id IN ({ph})",
            fid_chunk,
        ).fetchall():
            old_refs_map[str(r[0])] = (
                int(r[1]),
                tuple(r[2:]),
            )

    dedup_refs: dict[str, ReferenceSite] = {
        r.ref_key: r
        for r in all_refs
        if r.source_file in active_affected
        and r.source_file in file_id_map
        and should_persist_ref_tier(r.resolution_status)
    }
    del_ref_ids = [v[0] for rk, v in old_refs_map.items() if rk not in dedup_refs]
    if del_ref_ids:
        for i in range(0, len(del_ref_ids), 400):
            rid_chunk = del_ref_ids[i : i + 400]
            ph = ",".join("?" for _ in rid_chunk)
            conn.execute(f"DELETE FROM refs WHERE ref_id IN ({ph})", rid_chunk)
        wc["sql_refs_deleted"] += len(del_ref_ids)

    ref_updates: list[tuple[Any, ...]] = []
    ref_inserts: list[tuple[Any, ...]] = []
    for rkey, rf in dedup_refs.items():
        onid = node_key_to_id.get(rf.owner_key)
        tnid = node_key_to_id.get(rf.target_key) if rf.target_key else None
        ev_s = encode_slim_json(
            rf.evidence,
            nullable=refs_ev_null,
            drop_keys=("target_file", "target_line"),
        )
        tkey_val = (
            rf.target_key
            if (rf.target_key and not rf.target_key.startswith("unres:"))
            else None
        )
        rsig = (
            onid,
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
            tnid,
            tkey_val,
            rf.confidence,
            rf.provenance,
            ev_s,
        )
        old_r = old_refs_map.get(rkey)
        if old_r is not None:
            rid, old_sig = old_r
            if old_sig != rsig:
                ref_updates.append((*rsig, rid))
        else:
            ref_inserts.append((rkey, *rsig))
    if ref_updates:
        conn.executemany(
            "UPDATE refs SET owner_node_id=?, owner_key=?, source_file_id=?, source_file=?, "
            "raw_name=?, kind=?, byte_start=?, byte_end=?, line_start=?, line_end=?, "
            "receiver_expr=?, arity=?, resolution_status=?, target_node_id=?, target_key=?, "
            "confidence=?, provenance=?, evidence_json=? WHERE ref_id=?",
            ref_updates,
        )
        wc["sql_refs_updated"] += len(ref_updates)
    if ref_inserts:
        conn.executemany(
            "INSERT INTO refs(ref_key, owner_node_id, owner_key, source_file_id, "
            "source_file, raw_name, kind, byte_start, byte_end, line_start, line_end, "
            "receiver_expr, arity, resolution_status, target_node_id, target_key, "
            "confidence, provenance, evidence_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ref_inserts,
        )
        wc["sql_refs_inserted"] += len(ref_inserts)

    # 5. Surgical edges diff for source_file IN active_affected | removed_paths
    old_edges_map: dict[str, tuple[int, tuple[Any, ...]]] = {}
    for i in range(0, len(scope_list), 400):
        chunk = scope_list[i : i + 400]
        ph = ",".join("?" for _ in chunk)
        for r in conn.execute(
            f"SELECT edge_key, edge_id, src_id, dst_id, family, subtype, confidence, "
            f"provenance, resolution_tier, trusted, source_file, byte_start, byte_end, "
            f"line_start, line_end, source_sha256, metadata_json FROM edges "
            f"WHERE source_file IN ({ph}) AND family != ?",
            (*chunk, int(RelationFamily.CO_CHANGE)),
        ).fetchall():
            old_edges_map[str(r[0])] = (int(r[1]), tuple(r[2:]))

    dedup_edges: dict[str, GraphEdge] = {}
    for ed in _filter_edges_by_sources(all_edges, active_affected):
        if ed.family == RelationFamily.CO_CHANGE:
            continue
        if ed.src_key not in node_key_to_id or ed.dst_key not in node_key_to_id:
            continue
        prev = dedup_edges.get(ed.edge_key)
        if prev is None or ed.confidence > prev.confidence:
            dedup_edges[ed.edge_key] = ed

    del_edge_ids = [v[0] for ek, v in old_edges_map.items() if ek not in dedup_edges]
    if del_edge_ids:
        for i in range(0, len(del_edge_ids), 400):
            eid_chunk = del_edge_ids[i : i + 400]
            ph = ",".join("?" for _ in eid_chunk)
            conn.execute(f"DELETE FROM edges WHERE edge_id IN ({ph})", eid_chunk)
        wc["sql_edges_deleted"] += len(del_edge_ids)

    edge_updates: list[tuple[Any, ...]] = []
    edge_inserts: list[tuple[Any, ...]] = []
    for ek, ed in dedup_edges.items():
        meta_s = encode_slim_json(ed.metadata, nullable=edges_meta_null)
        esig = (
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
            meta_s,
        )
        old_e = old_edges_map.get(ek)
        if old_e is not None:
            eid, old_sig = old_e
            if old_sig != esig:
                edge_updates.append((*esig, next_gen, eid))
                if (
                    old_sig[0] != esig[0]
                    or old_sig[1] != esig[1]
                    or old_sig[2] != esig[2]
                    or old_sig[4] != esig[4]
                    or old_sig[7] != esig[7]
                ):
                    wc["ogcsr_topology_changed"] = 1
        else:
            edge_inserts.append((ek, *esig, next_gen))

    if edge_updates:
        conn.executemany(
            "UPDATE edges SET src_id=?, dst_id=?, family=?, subtype=?, confidence=?, "
            "provenance=?, resolution_tier=?, trusted=?, source_file=?, byte_start=?, "
            "byte_end=?, line_start=?, line_end=?, source_sha256=?, metadata_json=?, "
            "generation=? WHERE edge_id=?",
            edge_updates,
        )
        wc["sql_edges_updated"] += len(edge_updates)
    if edge_inserts:
        conn.executemany(
            "INSERT INTO edges(edge_key, src_id, dst_id, family, subtype, confidence, "
            "provenance, resolution_tier, trusted, source_file, byte_start, byte_end, "
            "line_start, line_end, source_sha256, metadata_json, generation) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            edge_inserts,
        )
        wc["sql_edges_inserted"] += len(edge_inserts)

    # 6. Update file_surfaces and lookup_deps cleanly for touched paths only
    if removed_paths:
        rem_list = sorted(removed_paths)
        for i in range(0, len(rem_list), 400):
            chunk = rem_list[i : i + 400]
            ph = ",".join("?" for _ in chunk)
            conn.execute(f"DELETE FROM file_surfaces WHERE file_path IN ({ph})", chunk)
            conn.execute(f"DELETE FROM lookup_deps WHERE file_path IN ({ph})", chunk)

    if new_surfaces:
        conn.executemany(
            "INSERT OR REPLACE INTO file_surfaces(file_path, exports_digest, decl_lines_digest, "
            "free_names_json, routes_json, data_keys_json, cfg_dir) VALUES (?, ?, ?, ?, ?, ?, ?)",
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
                for sf in new_surfaces.values()
            ],
        )

    for i in range(0, len(act_list), 400):
        chunk = act_list[i : i + 400]
        ph = ",".join("?" for _ in chunk)
        conn.execute(f"DELETE FROM lookup_deps WHERE file_path IN ({ph})", chunk)
    dep_rows = [
        (fp, dk)
        for fp in act_list
        for dk in sorted(new_deps.get(fp, ()))
    ]
    if dep_rows:
        conn.executemany(
            "INSERT OR IGNORE INTO lookup_deps(file_path, dep_key) VALUES (?, ?)", dep_rows
        )

    if (
        del_file_paths
        or removed_paths
        or wc["sql_nodes_inserted"]
        or wc["sql_nodes_deleted"]
        or wc["sql_edges_inserted"]
        or wc["sql_edges_deleted"]
    ):
        wc["ogcsr_topology_changed"] = 1

    return wc
