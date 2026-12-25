"""Incremental change classification, extraction serialization, and canonical dump."""

from __future__ import annotations

import json
import sqlite3
import zlib
from dataclasses import asdict
from enum import StrEnum
from typing import Any

from ontograph.extractors.base import (
    ExtractedCall,
    ExtractedDataFact,
    ExtractedExport,
    ExtractedHttpFact,
    ExtractedImport,
    ExtractedSymbol,
    ExtractedUiFact,
    ExtractionResult,
)
from ontograph.graph.ontology import ResolutionTier
from ontograph.graph.reader import GraphReader
from ontograph.index.inventory import InventoryEntry, InventoryResult, InventoryStatus, ParseStatus


class ChangeKind(StrEnum):
    UNCHANGED = "UNCHANGED"
    ADDED = "ADDED"
    MODIFIED = "MODIFIED"
    DELETED = "DELETED"
    RENAMED = "RENAMED"
    POLICY_CHANGED = "POLICY_CHANGED"
    CONFIG_CHANGED = "CONFIG_CHANGED"
    DEPENDENCY_INVALIDATED = "DEPENDENCY_INVALIDATED"


_CONFIG_FILENAMES: frozenset[str] = frozenset(
    {
        "tsconfig.json",
        "jsconfig.json",
        "package.json",
        "pyproject.toml",
        "go.mod",
        "Cargo.toml",
        "__init__.py",
    }
)


def is_config_affecting_path(rel_path: str) -> bool:
    name = rel_path.rsplit("/", 1)[-1]
    return name in _CONFIG_FILENAMES


def should_persist_ref_tier(tier: ResolutionTier | str) -> bool:
    """Return True if a reference tier should be persisted in SQLite refs."""
    t_str = str(tier)
    return t_str not in (str(ResolutionTier.UNRESOLVED), str(ResolutionTier.EXTERNAL))


def table_col_is_nullable(conn: sqlite3.Connection, table: str, col: str) -> bool:
    """Return True if a SQLite table column allows NULL (handles legacy NOT NULL DBs)."""
    for row in conn.execute(f"PRAGMA table_info({table})").fetchall():
        if str(row[1]) == col:
            return int(row[3]) == 0
    return False


def encode_slim_json(
    obj: dict[str, Any] | None,
    *,
    nullable: bool = True,
    drop_keys: tuple[str, ...] = (),
    strip_default_reliability: bool = False,
) -> str | None:
    """Serialize metadata/evidence compactly, storing NULL when empty on nullable columns."""
    if not obj:
        return None if nullable else "{}"
    slim: dict[str, Any] = {}
    for k, v in obj.items():
        if drop_keys and k in drop_keys:
            continue
        if v is None or v is False or v == "" or v == [] or v == {}:
            continue
        if strip_default_reliability and k == "reliability" and v == "exact":
            continue
        slim[k] = v
    if not slim:
        return None if nullable else "{}"
    return json.dumps(slim, sort_keys=True)


def serialize_extraction(ext: ExtractionResult) -> bytes:
    """Serialize ExtractionResult deterministically for SQLite extraction_cache."""
    payload = asdict(ext)
    payload["parse_status"] = str(ext.parse_status)
    return zlib.compress(json.dumps(payload, separators=(",", ":")).encode("utf-8"), level=1)


def _decompress_extraction_blob(blob: bytes) -> bytes:
    """Transparently decode zlib-compressed or legacy uncompressed JSON extraction blobs."""
    if not blob:
        return b"{}"
    if blob[:1] == b"{":
        return blob
    try:
        return zlib.decompress(blob)
    except zlib.error:
        return blob


def extract_fts_texts_from_blob(blob: bytes) -> tuple[str, str]:
    """Read only FTS identifier/literal texts from a cached extraction payload."""
    data = json.loads(_decompress_extraction_blob(blob).decode("utf-8"))
    return str(data.get("identifiers_text", "")), str(data.get("literals_text", ""))


def extract_calls_from_blob(blob: bytes) -> list[ExtractedCall]:
    """Read only ExtractedCall records from a cached extraction payload for streaming."""
    data = json.loads(_decompress_extraction_blob(blob).decode("utf-8"))
    raw_calls = data.get("calls")
    if not raw_calls:
        return []
    return [ExtractedCall(**c) for c in raw_calls]


def deserialize_extraction(blob: bytes) -> ExtractionResult:
    """Reconstruct ExtractionResult from extraction_cache blob."""
    data = json.loads(_decompress_extraction_blob(blob).decode("utf-8"))
    return ExtractionResult(
        path=str(data["path"]),
        language=str(data["language"]),
        parse_status=ParseStatus(str(data["parse_status"])),
        has_syntax_errors=bool(data["has_syntax_errors"]),
        error_spans=[(int(a), int(b)) for a, b in data["error_spans"]],
        symbols=[
            ExtractedSymbol(
                qualname=str(s["qualname"]),
                short_name=str(s["short_name"]),
                subtype=str(s["subtype"]),
                byte_start=int(s["byte_start"]),
                byte_end=int(s["byte_end"]),
                line_start=int(s["line_start"]),
                line_end=int(s["line_end"]),
                parent_qualname=s.get("parent_qualname"),
                signature=str(s.get("signature", "")),
                is_exported=bool(s.get("is_exported", False)),
                is_static=bool(s.get("is_static", False)),
                is_async=bool(s.get("is_async", False)),
                is_test=bool(s.get("is_test", False)),
                decorators=tuple(str(d) for d in s.get("decorators", ())),
                superclasses=tuple(str(sc) for sc in s.get("superclasses", ())),
                param_types={str(k): str(v) for k, v in s.get("param_types", {}).items()},
                local_var_types={str(k): str(v) for k, v in s.get("local_var_types", {}).items()},
                destructuring_bindings={
                    str(k): (str(v[0]), str(v[1]) if v[1] is not None else None)
                    for k, v in s.get("destructuring_bindings", {}).items()
                },
                var_bindings={str(k): str(v) for k, v in s.get("var_bindings", {}).items()},
                param_names=tuple(str(p) for p in s.get("param_names", ())),
                is_object_property=bool(s.get("is_object_property", False)),
                reliability=str(s.get("reliability", "exact")),
            )
            for s in data["symbols"]
        ],
        imports=[
            ExtractedImport(
                scope_qualname=i["scope_qualname"],
                module_specifier=i["module_specifier"],
                imported_names=tuple((str(a), str(b)) for a, b in i["imported_names"]),
                byte_start=int(i["byte_start"]),
                byte_end=int(i["byte_end"]),
                line_start=int(i["line_start"]),
                line_end=int(i["line_end"]),
                is_reexport=bool(i["is_reexport"]),
                is_require=bool(i["is_require"]),
                relative_level=int(i["relative_level"]),
            )
            for i in data["imports"]
        ],
        exports=[ExtractedExport(**e) for e in data["exports"]],
        calls=[ExtractedCall(**c) for c in data["calls"]],
        ui_facts=[ExtractedUiFact(**u) for u in data["ui_facts"]],
        http_facts=[
            ExtractedHttpFact(
                owner_qualname=str(h["owner_qualname"]),
                fact_kind=str(h["fact_kind"]),
                method=str(h["method"]),
                raw_path=str(h["raw_path"]),
                handler_expr=h.get("handler_expr"),
                framework=str(h["framework"]),
                byte_start=int(h["byte_start"]),
                byte_end=int(h["byte_end"]),
                line_start=int(h["line_start"]),
                line_end=int(h["line_end"]),
                router_var=h.get("router_var"),
                mount_target=h.get("mount_target"),
                handler_exprs=tuple(str(x) for x in h.get("handler_exprs", ())),
                receiver_expr=h.get("receiver_expr"),
                receiver_kind=str(h.get("receiver_kind", "")),
                router_scope=str(h.get("router_scope", "")),
                has_dynamic_leading_segment=bool(h.get("has_dynamic_leading_segment", False)),
            )
            for h in data["http_facts"]
        ],
        data_facts=[ExtractedDataFact(**d) for d in data["data_facts"]],
        identifiers_text=str(data["identifiers_text"]),
        literals_text=str(data["literals_text"]),
        string_constants=dict(data.get("string_constants", {})),
        http_client_bindings=dict(data.get("http_client_bindings", {})),
        express_bindings=dict(data.get("express_bindings", {})),
        web_bindings=dict(data.get("web_bindings", {})),
        compound_exports=dict(data.get("compound_exports", {})),
    )


def classify_changes(
    inv: InventoryResult,
    conn: sqlite3.Connection,
    *,
    prev_policy_fp: str | None,
    prev_base_commit: str | None,
    new_base_commit: str | None,
    force: bool = False,
) -> tuple[dict[str, ChangeKind], bool]:
    """Compare current inventory against committed SQLite files & policy state."""
    policy_changed = (
        force
        or prev_policy_fp is None
        or prev_policy_fp != inv.policy_fingerprint
        or prev_base_commit != new_base_commit
    )

    prev_files: dict[str, tuple[str, int, int]] = {}
    for row in conn.execute("SELECT path, sha256, size, mtime_ns FROM files").fetchall():
        prev_files[str(row[0])] = (str(row[1]), int(row[2]), int(row[3]))

    def _norm_inv(status: str, reason: str | None) -> tuple[str, str | None]:
        # Pre-parse inventory marks eligible files INDEXED before syntax errors mark PARTIAL.
        if status == str(InventoryStatus.PARTIAL) and reason in (None, "parse_error"):
            return (str(InventoryStatus.INDEXED), None)
        return (status, reason)

    prev_inv: dict[str, tuple[str, str | None]] = {}
    for row in conn.execute("SELECT path, status, reason FROM inventory").fetchall():
        prev_inv[str(row[0])] = _norm_inv(
            str(row[1]), str(row[2]) if row[2] is not None else None
        )

    cur_indexed: dict[str, InventoryEntry] = {
        e.path: e
        for e in inv.entries
        if e.status in (InventoryStatus.INDEXED, InventoryStatus.PARTIAL) and e.sha256 is not None
    }
    cur_inv_map: dict[str, tuple[str, str | None]] = {
        e.path: _norm_inv(str(e.status), e.reason) for e in inv.entries
    }

    changes: dict[str, ChangeKind] = {}
    added_by_sha: dict[str, list[str]] = {}
    deleted_paths: list[str] = []

    for path, entry in cur_indexed.items():
        if path not in prev_files:
            assert entry.sha256 is not None
            added_by_sha.setdefault(entry.sha256, []).append(path)
            changes[path] = ChangeKind.ADDED
        else:
            old_sha, _old_size, _old_mtime = prev_files[path]
            if entry.sha256 != old_sha:
                changes[path] = ChangeKind.MODIFIED
            elif policy_changed:
                changes[path] = ChangeKind.POLICY_CHANGED
            else:
                changes[path] = ChangeKind.UNCHANGED

    for old_path, (old_sha, _s, _m) in prev_files.items():
        if old_path not in cur_indexed:
            # Check for exact-hash rename pairing
            candidates = added_by_sha.get(old_sha, [])
            if candidates:
                new_path = candidates.pop(0)
                changes[new_path] = ChangeKind.RENAMED
            deleted_paths.append(old_path)
            changes[old_path] = ChangeKind.DELETED

    # Also catch inventory-level exclusion/failure changes (e.g., new excluded/failed entry)
    inventory_diff = cur_inv_map != prev_inv
    config_changed = any(
        is_config_affecting_path(p) and k != ChangeKind.UNCHANGED for p, k in changes.items()
    )
    if config_changed:
        for p, k in list(changes.items()):
            if k == ChangeKind.UNCHANGED:
                changes[p] = ChangeKind.CONFIG_CHANGED

    has_any_change = policy_changed or inventory_diff or any(
        k != ChangeKind.UNCHANGED for k in changes.values()
    )
    return changes, has_any_change


def canonical_dump(conn: sqlite3.Connection, reader: GraphReader | None = None) -> dict[str, Any]:
    """Produce a deterministic canonical dump independent of timestamps and volatile rowids."""
    inv_rows = [
        {
            "path": r["path"],
            "entry_kind": r["entry_kind"],
            "status": r["status"],
            "reason": r["reason"],
            "language": r["language"],
            "sha256": r["sha256"],
            "parse_status": r["parse_status"],
            "is_binary": bool(r["is_binary"]),
        }
        for r in conn.execute("SELECT * FROM inventory ORDER BY path ASC").fetchall()
    ]
    file_rows = [
        {
            "path": r["path"],
            "language": r["language"],
            "sha256": r["sha256"],
            "size": int(r["size"]),
            "parse_status": r["parse_status"],
            "encoding": r["encoding"],
            "encoding_reliable": bool(r["encoding_reliable"]),
            "line_ending": r["line_ending"],
        }
        for r in conn.execute("SELECT * FROM files ORDER BY path ASC").fetchall()
    ]
    node_rows = [
        {
            "symbol_key": r["symbol_key"],
            "kind": int(r["kind"]),
            "subtype": r["subtype"],
            "qualname": r["qualname"],
            "short_name": r["short_name"],
            "file_path": r["file_path"],
            "signature": r["signature"],
            "byte_start": int(r["byte_start"]),
            "byte_end": int(r["byte_end"]),
            "line_start": int(r["line_start"]),
            "line_end": int(r["line_end"]),
            "metadata": json.loads(r["metadata_json"]) if r["metadata_json"] else {},
        }
        for r in conn.execute("SELECT * FROM nodes ORDER BY kind ASC, symbol_key ASC").fetchall()
    ]
    id_to_key = {
        int(r["node_id"]): str(r["symbol_key"])
        for r in conn.execute("SELECT node_id, symbol_key FROM nodes").fetchall()
    }
    edge_rows = sorted(
        (
            {
                "edge_key": r["edge_key"],
                "src_key": id_to_key[int(r["src_id"])],
                "dst_key": id_to_key[int(r["dst_id"])],
                "family": int(r["family"]),
                "subtype": r["subtype"],
                "confidence": round(float(r["confidence"]), 6),
                "provenance": r["provenance"],
                "resolution_tier": r["resolution_tier"],
                "trusted": bool(r["trusted"]),
                "source_file": r["source_file"],
                "byte_start": int(r["byte_start"]),
                "byte_end": int(r["byte_end"]),
            }
            for r in conn.execute("SELECT * FROM edges").fetchall()
        ),
        key=lambda e: (e["family"], e["src_key"], e["dst_key"], e["edge_key"]),
    )
    ref_rows = sorted(
        (
            {
                "ref_key": r["ref_key"],
                "owner_key": r["owner_key"],
                "source_file": r["source_file"],
                "raw_name": r["raw_name"],
                "kind": r["kind"],
                "byte_start": int(r["byte_start"]),
                "byte_end": int(r["byte_end"]),
                "resolution_status": r["resolution_status"],
                "target_key": r["target_key"],
                "provenance": r["provenance"],
            }
            for r in conn.execute("SELECT * FROM refs").fetchall()
        ),
        key=lambda rf: (rf["source_file"], rf["byte_start"], rf["ref_key"]),
    )
    fts_rows = [
        {
            "path": r["path"],
            "identifiers": r["identifiers"],
            "literals": r["literals"],
        }
        for r in conn.execute(
            "SELECT f.path AS path, d.identifiers AS identifiers, d.literals AS literals "
            "FROM fts_docs d JOIN files f ON f.file_id = d.file_id ORDER BY f.path ASC"
        ).fetchall()
    ]

    graph_topology: list[tuple[str, str, int, float]] = []
    if reader is not None and reader.node_count > 0:
        for u in range(reader.node_count):
            ukey = id_to_key[reader.db_node_id(u)]
            for pos in range(int(reader.indptr[u]), int(reader.indptr[u + 1])):
                v = int(reader.indices[pos])
                vkey = id_to_key[reader.db_node_id(v)]
                graph_topology.append(
                    (ukey, vkey, int(reader.edge_type[pos]), round(float(reader.conf[pos]), 5))
                )
        graph_topology.sort()

    return {
        "inventory": inv_rows,
        "files": file_rows,
        "nodes": node_rows,
        "edges": edge_rows,
        "refs": ref_rows,
        "fts": fts_rows,
        "graph_topology": graph_topology,
    }
