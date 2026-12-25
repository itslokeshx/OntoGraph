"""Public Phase 1 Python interfaces for querying, traversing, and auditing snapshots."""

from __future__ import annotations

import json
import random
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ontograph.config import IndexPolicy, default_workspace_cache_dir
from ontograph.graph.models import SourceSlice
from ontograph.graph.ontology import (
    ONTOLOGY_SCHEMA_HASH,
    NodeKind,
    RelationFamily,
)
from ontograph.index.hashing import sha256_bytes
from ontograph.storage.database import check_database_integrity, open_database
from ontograph.storage.fts import FtsSearchHit, search_fts
from ontograph.workspace import WorkspaceJail

if TYPE_CHECKING:
    from ontograph.extractors import parse as parse
    from ontograph.index.inventory import inventory as inventory
    from ontograph.index.pipeline import SyncOptions, SyncReport
    from ontograph.snapshots import SnapshotHandle as SnapshotHandle
    from ontograph.snapshots import pin_snapshot as pin_snapshot


@dataclass(frozen=True)
class SymbolMatch:
    """Symbol lookup result with exact location and ambiguity metadata."""

    node_id: int
    symbol_key: str
    kind: str
    subtype: str
    qualname: str
    short_name: str
    file_path: str | None
    signature: str
    line_start: int
    line_end: int
    byte_start: int
    byte_end: int
    snapshot_id: str
    ambiguous: bool = False


@dataclass(frozen=True)
class EnrichedNeighbor:
    """Graph neighbor enriched with SQLite node attributes."""

    src_node_id: int
    dst_node_id: int
    dst_symbol_key: str
    dst_qualname: str
    dst_kind: str
    dst_file_path: str | None
    dst_line_start: int
    relation_name: str
    directional_id: int
    direction: str
    confidence: float
    dampened_weight: float


@dataclass(frozen=True)
class EnrichedTraversalNode:
    """Multi-hop traversal hit enriched with SQLite node attributes."""

    node_id: int
    symbol_key: str
    qualname: str
    kind: str
    file_path: str | None
    line_start: int
    hop: int
    score: float
    via_src_node_id: int
    relation_name: str
    confidence: float


def sync(
    workspace: str | Path,
    options: SyncOptions | None = None,
    *,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
) -> SyncReport:
    """Synchronize (or freshly build) the workspace repository index."""
    from ontograph.index.pipeline import sync_workspace

    return sync_workspace(
        workspace,
        options=options,
        progress_callback=progress_callback,
        cancel_event=cancel_event,
        pause_event=pause_event,
    )


def search_lexical(
    snapshot: SnapshotHandle,
    query: str,
    *,
    limit: int = 20,
    weights: tuple[float, float, float, float] = (3.0, 2.5, 2.0, 1.0),
) -> list[FtsSearchHit]:
    """Run weighted BM25 FTS5 lexical search anchored to a pinned snapshot."""
    return search_fts(
        snapshot.conn,
        query,
        limit=limit,
        weights=weights,
        snapshot_id=snapshot.snapshot_id,
    )


def find_symbol(
    snapshot: SnapshotHandle,
    name: str,
    *,
    kind: str | None = None,
    path_hint: str | None = None,
    limit: int = 50,
) -> list[SymbolMatch]:
    """Find symbols by exact symbol_key, qualname, or short_name with explicit ambiguity flag."""
    if not name.strip():
        return []

    sql = (
        "SELECT node_id, symbol_key, kind, subtype, qualname, short_name, file_path, "
        "signature, line_start, line_end, byte_start, byte_end FROM nodes "
        "WHERE (symbol_key = ? OR qualname = ? OR short_name = ?) AND kind != ?"
    )
    params: list[Any] = [name, name, name, int(NodeKind.UNRESOLVED)]
    if kind is not None:
        sql += " AND subtype = ?"
        params.append(kind)
    if path_hint is not None:
        norm_hint = path_hint.replace("\\", "/")
        if snapshot.conn.execute("SELECT 1 FROM files WHERE path=?", (norm_hint,)).fetchone():
            sql += " AND file_path = ?"
        else:
            sql += " AND instr(file_path, ?) > 0"
        params.append(norm_hint)
    sql += (
        " ORDER BY (symbol_key = ?) DESC, (qualname = ?) DESC, "
        "file_path ASC, line_start ASC LIMIT ?"
    )
    params.extend([name, name, limit])

    rows = snapshot.conn.execute(sql, params).fetchall()
    ambig = len(rows) > 1
    out: list[SymbolMatch] = []
    for r in rows:
        out.append(
            SymbolMatch(
                node_id=int(r["node_id"]),
                symbol_key=str(r["symbol_key"]),
                kind=NodeKind(int(r["kind"])).name,
                subtype=str(r["subtype"]),
                qualname=str(r["qualname"]),
                short_name=str(r["short_name"]),
                file_path=str(r["file_path"]) if r["file_path"] else None,
                signature=str(r["signature"]),
                line_start=int(r["line_start"]),
                line_end=int(r["line_end"]),
                byte_start=int(r["byte_start"]),
                byte_end=int(r["byte_end"]),
                snapshot_id=snapshot.snapshot_id,
                ambiguous=ambig,
            )
        )
    return out


def neighbors(
    snapshot: SnapshotHandle,
    node: int | str,
    *,
    direction: str = "both",
    relations: set[RelationFamily] | None = None,
    min_confidence: float = 0.0,
    limit: int = 128,
) -> list[EnrichedNeighbor]:
    """Return 1-hop graph neighbors from OGCSR v1 enriched with node metadata."""
    nid = snapshot.resolve_node_id(node)
    if nid is None:
        return []
    from ontograph.graph.traversal import neighbors_for_node

    raw_hits = neighbors_for_node(
        snapshot.graph,
        nid,
        direction=direction,
        relations=relations,
        min_confidence=min_confidence,
        limit=limit,
    )
    if not raw_hits:
        return []
    dst_ids = sorted({h.dst_db_id for h in raw_hits})
    node_map: dict[int, sqlite3.Row] = {}
    for i in range(0, len(dst_ids), 400):
        chunk = dst_ids[i : i + 400]
        placeholders = ",".join("?" for _ in chunk)
        for r in snapshot.conn.execute(
            f"SELECT node_id, symbol_key, qualname, kind, file_path, line_start "
            f"FROM nodes WHERE node_id IN ({placeholders})",
            chunk,
        ).fetchall():
            node_map[int(r["node_id"])] = r
    out: list[EnrichedNeighbor] = []
    for h in raw_hits:
        nr = node_map.get(h.dst_db_id)
        if nr is None:
            continue
        out.append(
            EnrichedNeighbor(
                src_node_id=h.src_db_id,
                dst_node_id=h.dst_db_id,
                dst_symbol_key=str(nr["symbol_key"]),
                dst_qualname=str(nr["qualname"]),
                dst_kind=NodeKind(int(nr["kind"])).name,
                dst_file_path=str(nr["file_path"]) if nr["file_path"] else None,
                dst_line_start=int(nr["line_start"]),
                relation_name=h.relation_name,
                directional_id=h.directional_id,
                direction=h.direction,
                confidence=h.confidence,
                dampened_weight=h.dampened_weight,
            )
        )
    return out


def traverse(
    snapshot: SnapshotHandle,
    seeds: list[int | str],
    *,
    depth: int = 2,
    direction: str = "both",
    relations: set[RelationFamily] | None = None,
    min_confidence: float = 0.0,
    max_nodes: int = 256,
    max_edges: int = 2048,
) -> list[EnrichedTraversalNode]:
    """Run bounded cycle-safe graph traversal from one or more seed nodes."""
    seed_ids = [nid for s in seeds if (nid := snapshot.resolve_node_id(s)) is not None]
    if not seed_ids:
        return []
    from ontograph.graph.traversal import bounded_traverse

    steps = bounded_traverse(
        snapshot.graph,
        seed_ids,
        depth=depth,
        direction=direction,
        relations=relations,
        min_confidence=min_confidence,
        max_nodes=max_nodes,
        max_edges=max_edges,
    )
    if not steps:
        return []
    ids = sorted({st.db_node_id for st in steps})
    node_map: dict[int, sqlite3.Row] = {}
    for i in range(0, len(ids), 400):
        chunk = ids[i : i + 400]
        placeholders = ",".join("?" for _ in chunk)
        for r in snapshot.conn.execute(
            f"SELECT node_id, symbol_key, qualname, kind, file_path, line_start "
            f"FROM nodes WHERE node_id IN ({placeholders})",
            chunk,
        ).fetchall():
            node_map[int(r["node_id"])] = r
    out: list[EnrichedTraversalNode] = []
    for st in steps:
        nr = node_map.get(st.db_node_id)
        if nr is None:
            continue
        out.append(
            EnrichedTraversalNode(
                node_id=st.db_node_id,
                symbol_key=str(nr["symbol_key"]),
                qualname=str(nr["qualname"]),
                kind=NodeKind(int(nr["kind"])).name,
                file_path=str(nr["file_path"]) if nr["file_path"] else None,
                line_start=int(nr["line_start"]),
                hop=st.hop,
                score=st.score,
                via_src_node_id=st.via_src_db_id,
                relation_name=st.relation_name,
                confidence=st.confidence,
            )
        )
    return out


def read_source(
    snapshot: SnapshotHandle,
    file_id_or_path: int | str,
    *,
    byte_start: int | None = None,
    byte_end: int | None = None,
    line_start: int | None = None,
    line_end: int | None = None,
    verify_live: bool = False,
) -> SourceSlice:
    """Recover pinned source bytes or line/byte slice from CAS."""
    return snapshot.read_source(
        file_id_or_path,
        byte_start=byte_start,
        byte_end=byte_end,
        line_start=line_start,
        line_end=line_end,
        verify_live=verify_live,
    )


def mark_workspace_dirty(
    workspace: str | Path,
    *,
    cache_dir: Path | None = None,
    dirty_delta: int = 1,
    freshness: str = "pending",
    reason: str | None = None,
) -> bool:
    """Record pending dirty edits on an initialized workspace without full rebuild."""
    jail = WorkspaceJail(workspace)
    cdir = cache_dir if cache_dir is not None else default_workspace_cache_dir(jail.root)
    db_path = cdir / "index.db"
    if not db_path.is_file():
        return False
    from ontograph.snapshots import WriterLock
    from ontograph.storage.database import write_transaction

    with WriterLock(cdir, blocking=True):
        conn = open_database(db_path)
        try:
            ws = conn.execute(
                "SELECT workspace_id, dirty_count, degraded_reasons FROM workspaces "
                "WHERE canonical_root = ?",
                (str(jail.root),),
            ).fetchone()
            if ws is None:
                return False
            new_dirty = max(0, int(ws["dirty_count"]) + int(dirty_delta))
            reasons: list[str] = []
            if ws["degraded_reasons"]:
                try:
                    reasons = [str(x) for x in json.loads(str(ws["degraded_reasons"]))]
                except json.JSONDecodeError:
                    reasons = []
            if reason and reason not in reasons:
                reasons.append(reason)
            with write_transaction(conn):
                conn.execute(
                    "UPDATE workspaces SET freshness = ?, dirty_count = ?, degraded_reasons = ? "
                    "WHERE workspace_id = ?",
                    (freshness, new_dirty, json.dumps(reasons), str(ws["workspace_id"])),
                )
            return True
        finally:
            conn.close()


def get_index_status(
    workspace: str | Path,
    *,
    cache_dir: Path | None = None,
    check_live: bool = False,
) -> dict[str, Any]:
    """Inspect active index status, capabilities, freshness, and generation without mutating."""
    from ontograph.config import SCHEMA_VERSION, workspace_id_for

    jail = WorkspaceJail(workspace)
    cdir = cache_dir if cache_dir is not None else default_workspace_cache_dir(jail.root)
    db_path = cdir / "index.db"
    ws_id_default = workspace_id_for(jail.root)
    if not db_path.is_file():
        return {
            "ready": False,
            "workspace_root": str(jail.root),
            "workspace_id": ws_id_default,
            "cache_dir": str(cdir),
            "generation": 0,
            "parent_generation": 0,
            "manifest_hash": "",
            "inventory_complete": False,
            "admitted_count": 0,
            "searchable_count": 0,
            "partial_count": 0,
            "lexical_ready": False,
            "structural_ready": False,
            "provider_state": "disabled",
            "freshness": "unknown",
            "source_scope": "saved_files",
            "dirty_count": 0,
            "last_reconcile": None,
            "skipped_stages": [],
            "degraded_reasons": ["not_indexed"],
            "reason": "not_indexed",
        }
    conn = open_database(db_path, readonly=True)
    try:
        try:
            ws = conn.execute(
                "SELECT workspace_id, schema_version, ready_gen, updated_at, "
                "lexical_ready, structural_ready, provider_state, freshness, "
                "source_scope, dirty_count, last_reconcile, degraded_reasons "
                "FROM workspaces WHERE canonical_root = ?",
                (str(jail.root),),
            ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return {
                    "ready": False,
                    "workspace_root": str(jail.root),
                    "workspace_id": ws_id_default,
                    "cache_dir": str(cdir),
                    "generation": 0,
                    "parent_generation": 0,
                    "manifest_hash": "",
                    "inventory_complete": False,
                    "admitted_count": 0,
                    "searchable_count": 0,
                    "partial_count": 0,
                    "lexical_ready": False,
                    "structural_ready": False,
                    "provider_state": "disabled",
                    "freshness": "unknown",
                    "source_scope": "saved_files",
                    "dirty_count": 0,
                    "last_reconcile": None,
                    "skipped_stages": [],
                    "degraded_reasons": ["initializing"],
                    "reason": "initializing",
                }
            raise
        if ws is None:
            return {
                "ready": False,
                "workspace_root": str(jail.root),
                "workspace_id": ws_id_default,
                "cache_dir": str(cdir),
                "generation": 0,
                "parent_generation": 0,
                "manifest_hash": "",
                "inventory_complete": False,
                "admitted_count": 0,
                "searchable_count": 0,
                "partial_count": 0,
                "lexical_ready": False,
                "structural_ready": False,
                "provider_state": "disabled",
                "freshness": "unknown",
                "source_scope": "saved_files",
                "dirty_count": 0,
                "last_reconcile": None,
                "skipped_stages": [],
                "degraded_reasons": ["workspace_not_registered"],
                "reason": "workspace_not_registered",
            }
        ready_gen = int(ws["ready_gen"])
        gen_row = conn.execute(
            "SELECT parent_gen, state, graph_dir, manifest_sha256, policy_fingerprint, "
            "base_commit, created_at, capabilities_json FROM generations WHERE gen = ?",
            (ready_gen,),
        ).fetchone()
        caps_obj: dict[str, Any] = {}
        if gen_row is not None and gen_row["capabilities_json"]:
            try:
                loaded = json.loads(str(gen_row["capabilities_json"]))
                if isinstance(loaded, dict):
                    caps_obj = loaded
            except json.JSONDecodeError:
                caps_obj = {}

        degraded_ws: list[str] = []
        if ws["degraded_reasons"]:
            try:
                parsed_dr = json.loads(str(ws["degraded_reasons"]))
                if isinstance(parsed_dr, list):
                    degraded_ws = [str(x) for x in parsed_dr]
            except json.JSONDecodeError:
                degraded_ws = []

        inv_counts = {
            str(r[0]): int(r[1])
            for r in conn.execute(
                "SELECT status, COUNT(*) FROM inventory GROUP BY status"
            ).fetchall()
        }
        parse_counts = {
            str(r[0]): int(r[1])
            for r in conn.execute(
                "SELECT parse_status, COUNT(*) FROM inventory GROUP BY parse_status"
            ).fetchall()
        }
        lang_counts = {
            str(r[0]): int(r[1])
            for r in conn.execute(
                "SELECT language, COUNT(*) FROM files GROUP BY language"
            ).fetchall()
        }
        node_counts = {
            NodeKind(int(r[0])).name: int(r[1])
            for r in conn.execute(
                "SELECT kind, COUNT(*) FROM nodes GROUP BY kind"
            ).fetchall()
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
        total_edges = int(conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0])
        searchable_count = int(conn.execute("SELECT COUNT(*) FROM fts_docs").fetchone()[0])
        msha = str(gen_row["manifest_sha256"]) if gen_row and gen_row["manifest_sha256"] else ""
        is_ready = bool(ready_gen > 0 and gen_row is not None and gen_row["state"] == "READY")
        lex_ready = bool(
            is_ready and caps_obj.get("lexical_ready", bool(ws["lexical_ready"]))
        )
        struct_ready = bool(
            is_ready and caps_obj.get("structural_ready", bool(ws["structural_ready"]))
        )
        inv_complete = bool(
            is_ready
            and caps_obj.get("inventory_complete", bool(sum(inv_counts.values()) > 0 or is_ready))
        )
        dirty_cnt = int(ws["dirty_count"])
        freshness = str(ws["freshness"] or ("verified" if is_ready else "pending"))
        if check_live and is_ready:
            import os
            import subprocess

            live_drifts = 0
            known_paths: set[str] = set()
            for frow in conn.execute("SELECT path, size, mtime_ns FROM files").fetchall():
                fp_rel = str(frow[0])
                known_paths.add(fp_rel)
                fpath_live = jail.root / fp_rel
                try:
                    st = os.lstat(fpath_live)
                    if st.st_size != int(frow[1]) or st.st_mtime_ns != int(frow[2]):
                        live_drifts += 1
                except OSError:
                    live_drifts += 1
            if live_drifts == 0 and (jail.root / ".git").exists():
                prev_gh = caps_obj.get("git_head")
                prev_dirty_list = caps_obj.get("git_dirty_paths")
                if prev_dirty_list:
                    live_drifts += 1
                else:
                    try:
                        cur_gh = subprocess.check_output(
                            ["git", "rev-parse", "HEAD"],
                            cwd=jail.root,
                            stderr=subprocess.DEVNULL,
                            text=True,
                            timeout=5,
                        ).strip()
                        if isinstance(prev_gh, str) and prev_gh and cur_gh != prev_gh:
                            live_drifts += 1
                        else:
                            raw_st = subprocess.check_output(
                                [
                                    "git",
                                    "status",
                                    "--porcelain=v1",
                                    "-z",
                                    "--untracked-files=all",
                                ],
                                cwd=jail.root,
                                stderr=subprocess.DEVNULL,
                                timeout=5,
                            )
                            if raw_st:
                                for rec in raw_st.split(b"\x00"):
                                    if len(rec) >= 4:
                                        rel_d = (
                                            rec[3:]
                                            .decode("utf-8", "surrogateescape")
                                            .replace("\\", "/")
                                        )
                                        if rel_d not in known_paths:
                                            live_drifts += 1
                                            break
                    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
                        pass
            if live_drifts > 0:
                freshness = "stale"
                dirty_cnt = max(dirty_cnt, live_drifts)

        skipped_stages = [str(x) for x in caps_obj.get("skipped_stages", [])]
        cap_degraded = [str(x) for x in caps_obj.get("degraded_reasons", [])]
        degraded_all = list(dict.fromkeys([*degraded_ws, *cap_degraded]))
        indexed_cnt = inv_counts.get("INDEXED", 0)
        partial_cnt = inv_counts.get("PARTIAL", 0)
        failed_cnt = inv_counts.get("FAILED", 0)
        admitted_cnt = indexed_cnt + partial_cnt + failed_cnt

        return {
            "ready": is_ready,
            "workspace_root": str(jail.root),
            "workspace_id": str(ws["workspace_id"]),
            "cache_dir": str(cdir),
            "schema_version": int(ws["schema_version"] or SCHEMA_VERSION),
            "ontology_hash": ONTOLOGY_SCHEMA_HASH,
            "generation": ready_gen,
            "parent_generation": int(gen_row["parent_gen"]) if gen_row else 0,
            "manifest_hash": msha,
            "snapshot_id": f"gen:{ready_gen}:{msha[:12]}",
            "updated_at": str(ws["updated_at"]),
            "base_commit": gen_row["base_commit"] if gen_row else None,
            "inventory_complete": inv_complete,
            "admitted_count": admitted_cnt,
            "searchable_count": searchable_count,
            "partial_count": partial_cnt,
            "lexical_ready": lex_ready,
            "structural_ready": struct_ready,
            "provider_state": str(ws["provider_state"] or "disabled"),
            "freshness": freshness,
            "source_scope": str(ws["source_scope"] or "saved_files"),
            "dirty_count": dirty_cnt,
            "last_reconcile": ws["last_reconcile"],
            "skipped_stages": skipped_stages,
            "degraded_reasons": degraded_all,
            "discovered_entries": sum(inv_counts.values()),
            "indexed_files": indexed_cnt,
            "partial_files": partial_cnt,
            "failed_files": failed_cnt,
            "excluded_entries": inv_counts.get("EXCLUDED", 0),
            "parsed_files": parse_counts.get("PARSED", 0),
            "parse_failures": parse_counts.get("FAILED", 0),
            "languages": dict(sorted(lang_counts.items())),
            "nodes": dict(sorted(node_counts.items())),
            "raw_refs": sum(ref_counts.values()),
            "refs_by_tier": dict(sorted(ref_counts.items())),
            "distinct_canonical_edges": trusted_edges,
            "total_stored_edges": total_edges,
            "directional_graph_edges": 2 * trusted_edges,
        }
    finally:
        conn.close()


def get_index_ready_meta(
    workspace: str | Path,
    *,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Fast O(1) readiness/freshness/generation lookup (avoids full-table status counts)."""
    from ontograph.config import workspace_id_for

    jail = WorkspaceJail(workspace)
    cdir = cache_dir if cache_dir is not None else default_workspace_cache_dir(jail.root)
    db_path = cdir / "index.db"
    ws_id_default = workspace_id_for(jail.root)
    if not db_path.is_file():
        return {
            "ready": False,
            "workspace_root": str(jail.root),
            "workspace_id": ws_id_default,
            "generation": 0,
            "freshness": "unknown",
            "dirty_count": 0,
            "degraded_reasons": ["not_indexed"],
            "reason": "not_indexed",
        }
    conn = open_database(db_path, readonly=True)
    try:
        try:
            ws = conn.execute(
                "SELECT workspace_id, ready_gen, freshness, dirty_count, degraded_reasons "
                "FROM workspaces WHERE canonical_root = ?",
                (str(jail.root),),
            ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return {
                    "ready": False,
                    "workspace_root": str(jail.root),
                    "workspace_id": ws_id_default,
                    "generation": 0,
                    "freshness": "unknown",
                    "dirty_count": 0,
                    "degraded_reasons": ["initializing"],
                    "reason": "initializing",
                }
            raise
        if ws is None:
            return {
                "ready": False,
                "workspace_root": str(jail.root),
                "workspace_id": ws_id_default,
                "generation": 0,
                "freshness": "unknown",
                "dirty_count": 0,
                "degraded_reasons": ["workspace_not_registered"],
                "reason": "workspace_not_registered",
            }
        ready_gen = int(ws["ready_gen"])
        gen_row = conn.execute(
            "SELECT state, manifest_sha256, capabilities_json FROM generations WHERE gen = ?",
            (ready_gen,),
        ).fetchone()
        is_ready = bool(ready_gen > 0 and gen_row is not None and gen_row["state"] == "READY")
        degraded_ws: list[str] = []
        if ws["degraded_reasons"]:
            try:
                parsed_dr = json.loads(str(ws["degraded_reasons"]))
                if isinstance(parsed_dr, list):
                    degraded_ws = [str(x) for x in parsed_dr]
            except json.JSONDecodeError:
                degraded_ws = []
        cap_degraded: list[str] = []
        if gen_row is not None and gen_row["capabilities_json"]:
            try:
                loaded = json.loads(str(gen_row["capabilities_json"]))
                if isinstance(loaded, dict):
                    cap_degraded = [str(x) for x in loaded.get("degraded_reasons", [])]
            except json.JSONDecodeError:
                cap_degraded = []
        msha = str(gen_row["manifest_sha256"]) if gen_row and gen_row["manifest_sha256"] else ""
        return {
            "ready": is_ready,
            "workspace_root": str(jail.root),
            "workspace_id": str(ws["workspace_id"]),
            "generation": ready_gen,
            "manifest_hash": msha,
            "snapshot_id": f"gen:{ready_gen}:{msha[:12]}" if is_ready else "",
            "freshness": str(ws["freshness"] or ("verified" if is_ready else "pending")),
            "dirty_count": int(ws["dirty_count"]),
            "degraded_reasons": list(dict.fromkeys([*degraded_ws, *cap_degraded])),
            "reason": "" if is_ready else "index_not_ready",
        }
    finally:
        conn.close()


def audit_snapshot(
    snapshot: SnapshotHandle,
    *,
    verify_sources: bool = True,
    reparse: bool = False,
) -> dict[str, Any]:
    """Audit SQLite integrity, FTS5 sync, OGCSR v1 invariants, and byte-exact CAS recovery."""
    db_check = check_database_integrity(snapshot.conn)
    failures: list[str] = []
    if not db_check["valid"]:
        failures.append(f"database_integrity_failed:{db_check}")

    # Validate OGCSR v1 binary graph
    graph_ok = True
    try:
        from ontograph.graph.validation import validate_graph_directory

        validate_graph_directory(snapshot.graph.graph_dir)
    except Exception as exc:
        graph_ok = False
        failures.append(f"graph_validation_failed:{exc}")

    # Reconcile SQLite trusted node/edge counts with OGCSR dense arrays
    sql_non_unres = int(
        snapshot.conn.execute(
            "SELECT COUNT(*) FROM nodes WHERE kind != ?", (int(NodeKind.UNRESOLVED),)
        ).fetchone()[0]
    )
    if snapshot.graph.node_count != sql_non_unres:
        failures.append(
            f"node_count_mismatch:ogcsr={snapshot.graph.node_count},sql={sql_non_unres}"
        )

    # Check source CAS byte-exact recovery & optional reparse consistency
    file_rows = snapshot.conn.execute(
        "SELECT path, language, sha256, size FROM files ORDER BY path ASC"
    ).fetchall()
    recovered_ok = 0
    reparse_ok = 0
    if verify_sources:
        for fr in file_rows:
            fpath = str(fr["path"])
            sha = str(fr["sha256"])
            try:
                raw = snapshot.source_store.recover_bytes(sha)
            except Exception as exc:
                failures.append(f"source_recovery_failed:{fpath}:{exc}")
                continue
            if sha256_bytes(raw) != sha or len(raw) != int(fr["size"]):
                failures.append(f"source_size_hash_mismatch:{fpath}")
                continue
            recovered_ok += 1
            if reparse:
                from ontograph.extractors import parse as _parse_fn

                ext = _parse_fn(raw, str(fr["language"]), fpath)
                sym_rows = snapshot.conn.execute(
                    "SELECT COUNT(*) FROM nodes WHERE file_path = ? AND kind = ?",
                    (fpath, int(NodeKind.SYMBOL)),
                ).fetchone()[0]
                if len(ext.symbols) != int(sym_rows):
                    failures.append(
                        f"reparse_symbol_mismatch:{fpath}:ext={len(ext.symbols)},db={sym_rows}"
                    )
                else:
                    reparse_ok += 1

    # Check no dangling edges
    dangling = int(
        snapshot.conn.execute(
            "SELECT COUNT(*) FROM edges e "
            "WHERE NOT EXISTS (SELECT 1 FROM nodes n WHERE n.node_id = e.src_id) "
            "OR NOT EXISTS (SELECT 1 FROM nodes n WHERE n.node_id = e.dst_id)"
        ).fetchone()[0]
    )
    if dangling > 0:
        failures.append(f"dangling_edges:{dangling}")

    total_files = len(file_rows)
    recovery_pct = (100.0 * recovered_ok / total_files) if total_files else 100.0
    return {
        "valid": len(failures) == 0,
        "snapshot_id": snapshot.snapshot_id,
        "generation": snapshot.generation,
        "database_integrity": db_check,
        "graph_valid": graph_ok,
        "files_checked": total_files,
        "source_bytes_recovered": recovered_ok,
        "byte_recovery_pct": round(recovery_pct, 4),
        "reparse_checked": len(file_rows) if reparse else 0,
        "reparse_matched": reparse_ok if reparse else 0,
        "dangling_edges": dangling,
        "failures": failures,
    }


def sample_edges_for_review(
    snapshot: SnapshotHandle,
    *,
    n: int = 20,
    seed: int = 42,
    families: tuple[RelationFamily, ...] = (
        RelationFamily.CALLS,
        RelationFamily.UI_LINK,
        RelationFamily.HTTP_LINK,
    ),
) -> list[dict[str, Any]]:
    """Deterministically stratify-sample trusted edges with context & BLANK human verdicts."""
    fam_ints = [int(f) for f in families]
    placeholders = ",".join("?" for _ in fam_ints)
    rows = snapshot.conn.execute(
        f"""
        SELECT
            e.edge_id, e.edge_key, e.family, e.subtype, e.confidence, e.provenance,
            e.resolution_tier, e.source_file, e.byte_start, e.byte_end, e.line_start, e.line_end,
            s.symbol_key AS src_key, s.qualname AS src_qualname, s.file_path AS src_file,
            s.line_start AS src_line, s.line_end AS src_line_end,
            d.symbol_key AS dst_key, d.qualname AS dst_qualname, d.file_path AS dst_file,
            d.line_start AS dst_line, d.line_end AS dst_line_end,
            f.language AS src_lang
        FROM edges e
        JOIN nodes s ON s.node_id = e.src_id
        JOIN nodes d ON d.node_id = e.dst_id
        LEFT JOIN files f ON f.path = e.source_file
        WHERE e.trusted = 1 AND e.family IN ({placeholders})
        ORDER BY e.family ASC, e.edge_key ASC
        """,
        fam_ints,
    ).fetchall()

    if not rows:
        return []

    # Group into strata by (language, relation_family, cross_file) to avoid trivial same-file bias
    strata: dict[tuple[str, int, bool], list[Any]] = {}
    for r in rows:
        lang = str(r["src_lang"] or "unknown")
        fam = int(r["family"])
        cross = str(r["src_file"] or "") != str(r["dst_file"] or "")
        strata.setdefault((lang, fam, cross), []).append(r)

    rng = random.Random(seed)
    for bucket in strata.values():
        rng.shuffle(bucket)

    # Round-robin stratified draw prioritizing cross-file samples
    ordered_keys = sorted(strata.keys(), key=lambda k: (not k[2], k[1], k[0]))
    picked: list[Any] = []
    idx = 0
    while len(picked) < n and any(strata.values()):
        progressed = False
        for k in ordered_keys:
            bucket = strata[k]
            if idx < len(bucket):
                picked.append(bucket[idx])
                progressed = True
                if len(picked) >= n:
                    break
        if not progressed:
            break
        idx += 1

    samples: list[dict[str, Any]] = []
    for i, r in enumerate(picked, start=1):
        src_ctx = ""
        dst_ctx = ""
        if r["source_file"]:
            try:
                ls = max(1, int(r["line_start"]) - 2)
                le = max(ls, int(r["line_end"]) + 2)
                src_ctx = (
                    snapshot.read_source(str(r["source_file"]), line_start=ls, line_end=le).text
                    or ""
                )
            except Exception:
                src_ctx = ""
        if r["dst_file"] and int(r["dst_line"] or 0) > 0:
            try:
                ls = max(1, int(r["dst_line"]) - 1)
                le = max(ls, int(r["dst_line"]) + 3)
                dst_ctx = (
                    snapshot.read_source(str(r["dst_file"]), line_start=ls, line_end=le).text
                    or ""
                )
            except Exception:
                dst_ctx = ""

        fam_name = RelationFamily(int(r["family"])).name
        samples.append(
            {
                "review_id": f"rev-{seed}-{i:04d}",
                "seed": seed,
                "snapshot_id": snapshot.snapshot_id,
                "generation": snapshot.generation,
                "repository": str(snapshot.workspace_root),
                "language": str(r["src_lang"] or "unknown"),
                "relation_family": fam_name,
                "subtype": str(r["subtype"]),
                "resolver_tier": str(r["resolution_tier"]),
                "confidence": round(float(r["confidence"]), 4),
                "provenance": str(r["provenance"]),
                "cross_file": str(r["src_file"] or "") != str(r["dst_file"] or ""),
                "caller_path": r["src_file"],
                "caller_symbol": r["src_qualname"],
                "caller_line_start": int(r["line_start"]),
                "caller_line_end": int(r["line_end"]),
                "caller_byte_span": [int(r["byte_start"]), int(r["byte_end"])],
                "caller_context": src_ctx,
                "callee_path": r["dst_file"],
                "callee_symbol": r["dst_qualname"],
                "callee_line_start": int(r["dst_line"]),
                "callee_context": dst_ctx,
                "edge_key": str(r["edge_key"]),
                "verdict": None,  # MUST remain blank until human review!
                "reviewer": None,
                "notes": "",
            }
        )
    return samples


def export_graph_json(snapshot: SnapshotHandle) -> dict[str, Any]:
    """Export deterministic snapshot summary, nodes, edges, and inventory as JSON."""
    from ontograph.index.incremental import canonical_dump

    dump = canonical_dump(snapshot.conn, snapshot.graph)
    dump["snapshot_id"] = snapshot.snapshot_id
    dump["generation"] = snapshot.generation
    dump["workspace_root"] = str(snapshot.workspace_root)
    return dump


_API_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "SyncOptions": ("ontograph.index.pipeline", "SyncOptions"),
    "SyncReport": ("ontograph.index.pipeline", "SyncReport"),
    "inventory": ("ontograph.index.inventory", "inventory"),
    "parse": ("ontograph.extractors", "parse"),
    "pin_snapshot": ("ontograph.snapshots", "pin_snapshot"),
    "SnapshotHandle": ("ontograph.snapshots", "SnapshotHandle"),
}


def __getattr__(name: str) -> Any:
    spec = _API_LAZY_EXPORTS.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    mod = importlib.import_module(spec[0])
    val = getattr(mod, spec[1])
    globals()[name] = val
    return val


__all__ = [
    "EnrichedNeighbor",
    "EnrichedTraversalNode",
    "IndexPolicy",
    "SourceSlice",
    "SymbolMatch",
    "SyncOptions",
    "SyncReport",
    "audit_snapshot",
    "export_graph_json",
    "find_symbol",
    "get_index_status",
    "inventory",
    "mark_workspace_dirty",
    "neighbors",
    "parse",
    "pin_snapshot",
    "read_source",
    "sample_edges_for_review",
    "search_lexical",
    "sync",
    "traverse",
]
