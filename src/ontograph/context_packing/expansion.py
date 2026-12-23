"""Phase 4D progressive context expansion store extending Phase 4C handles.

Adds:
  - Optional `principal_id` isolation (ready for Phase 4E authenticated remote callers).
  - Support for all 6 targeted expansion kinds:
      `file_detail`, `symbol_neighbors`, `related_tests`,
      `source_excerpt`, `dependency_edges`, `diagnostic_evidence`.
  - Redaction, bounded TTL, deterministic ordering, deduplication, and zero arbitrary FS access.

Note: handles are process-local by design and do not persist across independent CLI invocations.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from ontograph.graph.ontology import NodeKind, RelationFamily
from ontograph.graph.traversal import neighbors_for_node
from ontograph.inputs.security import redact_production_text
from ontograph.intelligence.contracts import ExpandedContextResult, ExpansionHandle
from ontograph.snapshots import SnapshotHandle

SUPPORTED_EXPANSION_KINDS: frozenset[str] = frozenset(
    {
        "file_detail",
        "symbol_neighbors",
        "related_tests",
        "source_excerpt",
        "dependency_edges",
        "diagnostic_evidence",
    }
)
_SEMANTIC_EXPANSION_RELATIONS: frozenset[RelationFamily] = frozenset(
    {
        RelationFamily.IMPORTS,
        RelationFamily.CALLS,
        RelationFamily.INHERITS,
        RelationFamily.UI_LINK,
        RelationFamily.HTTP_LINK,
        RelationFamily.ACCESSES_DATA,
        RelationFamily.TESTS,
    }
)


def _resolve_graph_node(
    snapshot: SnapshotHandle,
    target_key: str,
) -> tuple[int | None, str]:
    """Resolve canonical symbol_key (or legacy digit node_id) to `(db_node_id, canonical_key)`."""
    nid = snapshot.resolve_node_id(target_key)
    canon_key = target_key
    if nid is None and target_key.isdigit():
        nid = snapshot.resolve_node_id(int(target_key))
    if nid is None:
        return None, canon_key
    row = snapshot.conn.execute(
        "SELECT symbol_key FROM nodes WHERE node_id = ?", (nid,)
    ).fetchone()
    if row is not None and row[0]:
        canon_key = str(row[0])
    if snapshot.graph is None or snapshot.graph.dense_index(nid) is None:
        return None, canon_key
    return nid, canon_key


@dataclass(frozen=True)
class _Entry:
    handle: ExpansionHandle
    principal_id: str | None
    expires_at: float
    meta: dict[str, Any]


class BudgetedExpansionStore:
    """Thread-safe bounded TTL store enforcing workspace, snapshot, and principal isolation."""

    def __init__(self, *, max_handles: int = 128, ttl_s: float = 900.0) -> None:
        self._max_handles = max(8, int(max_handles))
        self._ttl_s = max(0.05, float(ttl_s))
        self._entries: OrderedDict[str, _Entry] = OrderedDict()
        self._sent: OrderedDict[
            tuple[str, str, str, str], tuple[list[tuple[int, int]], float]
        ] = OrderedDict()
        self._lock = threading.Lock()

    def mark_sent(
        self,
        *,
        workspace_id: str,
        snapshot_id: str,
        path: str,
        line_start: int,
        line_end: int,
        principal_id: str | None = None,
    ) -> None:
        if line_end < line_start:
            return
        key = (workspace_id, snapshot_id, principal_id or "", path)
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            prev = self._sent.get(key)
            ranges: list[tuple[int, int]] = (
                list(prev[0]) if prev is not None and prev[1] > now else []
            )
            ranges.append((int(line_start), int(line_end)))
            ranges.sort()
            merged: list[tuple[int, int]] = []
            for s, e in ranges:
                if merged and s <= merged[-1][1] + 1:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], e))
                else:
                    merged.append((s, e))
            if len(merged) > 16:
                merged = merged[-16:]
            while len(self._sent) >= self._max_handles * 2 and key not in self._sent:
                self._sent.popitem(last=False)
            self._sent[key] = (merged, now + self._ttl_s)
            self._sent.move_to_end(key)

    def _was_sent(
        self,
        workspace_id: str,
        snapshot_id: str,
        path: str,
        ls: int,
        le: int,
        principal_id: str | None = None,
    ) -> bool:
        now = time.monotonic()
        key = (workspace_id, snapshot_id, principal_id or "", path)
        with self._lock:
            self._prune(now)
            rec = self._sent.get(key)
            if rec is None or rec[1] <= now:
                return False
            return any(r_s <= ls and r_e >= le for r_s, r_e in rec[0])

    def register(
        self,
        *,
        workspace_id: str,
        generation: int,
        snapshot_id: str,
        target_kind: str,
        target_key: str,
        label: str = "",
        principal_id: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> ExpansionHandle:
        if target_kind not in SUPPORTED_EXPANSION_KINDS:
            raise ValueError(f"Unsupported expansion target_kind: {target_kind!r}")
        if "\x00" in target_key or ".." in PurePosixPath(target_key).parts:
            raise ValueError(f"Unsafe expansion target_key rejected: {target_key!r}")
        token = f"exp_{secrets.token_urlsafe(12)}"
        handle = ExpansionHandle(
            token=token,
            workspace_id=workspace_id,
            generation=generation,
            snapshot_id=snapshot_id,
            target_kind=target_kind,
            target_key=target_key,
            label=(label or f"{target_kind}:{target_key}")[:120],
        )
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            while len(self._entries) >= self._max_handles:
                self._entries.popitem(last=False)
            self._entries[token] = _Entry(
                handle=handle,
                principal_id=principal_id,
                expires_at=now + self._ttl_s,
                meta=dict(meta or {}),
            )
        return handle

    def expand(
        self,
        snapshot: SnapshotHandle,
        *,
        token: str,
        workspace_id: str,
        principal_id: str | None = None,
        line_start: int | None = None,
        line_end: int | None = None,
        max_items: int = 20,
        force: bool = False,
        record_sent: bool = True,
    ) -> ExpandedContextResult:
        t0 = time.perf_counter()
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            entry = self._entries.get(token)
        if entry is None:
            return ExpandedContextResult(
                status="INVALID_HANDLE",
                handle_token=token,
                workspace_id=workspace_id,
                generation=snapshot.generation,
                snapshot_id=snapshot.snapshot_id,
                target_kind="",
                target_key="",
                payload={},
                redacted=False,
                reason="handle_unknown_or_expired",
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
        h = entry.handle
        if h.workspace_id != workspace_id:
            return ExpandedContextResult(
                status="INVALID_HANDLE",
                handle_token=token,
                workspace_id=workspace_id,
                generation=snapshot.generation,
                snapshot_id=snapshot.snapshot_id,
                target_kind=h.target_kind,
                target_key=h.target_key,
                payload={},
                redacted=False,
                reason="handle_workspace_mismatch",
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
        if entry.principal_id is not None and entry.principal_id != principal_id:
            return ExpandedContextResult(
                status="INVALID_HANDLE",
                handle_token=token,
                workspace_id=workspace_id,
                generation=snapshot.generation,
                snapshot_id=snapshot.snapshot_id,
                target_kind=h.target_kind,
                target_key=h.target_key,
                payload={},
                redacted=False,
                reason="handle_principal_mismatch",
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
        if h.generation != snapshot.generation or h.snapshot_id != snapshot.snapshot_id:
            return ExpandedContextResult(
                status="STALE_HANDLE",
                handle_token=token,
                workspace_id=workspace_id,
                generation=snapshot.generation,
                snapshot_id=snapshot.snapshot_id,
                target_kind=h.target_kind,
                target_key=h.target_key,
                payload={},
                redacted=False,
                reason=f"handle_pinned_to_{h.snapshot_id}_active_{snapshot.snapshot_id}",
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )

        cap = max(1, min(40, int(max_items)))
        redacted_any = False
        payload: dict[str, Any] = {}

        if h.target_kind in ("file_detail", "source_excerpt"):
            row = snapshot.conn.execute(
                "SELECT path, language, parse_status FROM files WHERE path = ?",
                (h.target_key,),
            ).fetchone()
            if row is None:
                return self._not_found(t0, token, workspace_id, snapshot, h, "file_not_in_snapshot")
            ls = max(1, int(line_start or entry.meta.get("line_start", 1)))
            le = max(ls, min(ls + 79, int(line_end or entry.meta.get("line_end", ls + 39))))
            if not force and self._was_sent(
                workspace_id, snapshot.snapshot_id, h.target_key, ls, le, principal_id
            ):
                return ExpandedContextResult(
                    status="OK",
                    handle_token=token,
                    workspace_id=workspace_id,
                    generation=snapshot.generation,
                    snapshot_id=snapshot.snapshot_id,
                    target_kind=h.target_kind,
                    target_key=h.target_key,
                    payload={
                        "already_sent": True,
                        "path": h.target_key,
                        "lines": [ls, le],
                        "hint": "pass force=true to resend",
                    },
                    redacted=False,
                    reason=None,
                    elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                )
            excerpt = ""
            eff_le = le
            read_ok = False
            try:
                sl = snapshot.read_source(h.target_key, line_start=ls, line_end=le)
                excerpt, rc, _ = redact_production_text(sl.text or "")
                eff_le = ls + max(0, len((sl.text or "").splitlines()) - 1)
                redacted_any = rc > 0
                read_ok = bool(sl.text)
            except Exception:
                excerpt = ""
            if record_sent and read_ok:
                eof_reached = len((sl.text or "").splitlines()) < (le - ls + 1)
                state_end = le if eof_reached else max(ls, min(le, eff_le))
                self.mark_sent(
                    workspace_id=workspace_id,
                    snapshot_id=snapshot.snapshot_id,
                    path=h.target_key,
                    line_start=ls,
                    line_end=state_end,
                    principal_id=principal_id,
                )
            syms: list[dict[str, Any]] = []
            if h.target_kind == "file_detail":
                for sr in snapshot.conn.execute(
                    "SELECT n.qualname, n.subtype, n.line_start, n.line_end "
                    "FROM files f JOIN nodes n ON n.file_id = f.file_id "
                    "WHERE f.path = ? AND n.kind = ? ORDER BY n.line_start ASC LIMIT ?",
                    (h.target_key, int(NodeKind.SYMBOL), cap),
                ).fetchall():
                    syms.append(
                        {
                            "q": str(sr["qualname"]),
                            "k": str(sr["subtype"]),
                            "l": [int(sr["line_start"]), int(sr["line_end"])],
                        }
                    )
            payload = {
                "path": str(row["path"]),
                "lang": str(row["language"]),
                "parse": str(row["parse_status"]),
                "lines": [ls, le],
                "excerpt": excerpt,
                **({"symbols": syms} if syms else {}),
            }

        elif h.target_kind in ("symbol_neighbors", "dependency_edges"):
            if snapshot.graph is None:
                return self._not_found(t0, token, workspace_id, snapshot, h, "graph_unavailable")
            nid, canon_key = _resolve_graph_node(snapshot, h.target_key)
            if nid is None:
                return self._not_found(t0, token, workspace_id, snapshot, h, "node_not_in_graph")
            direction = str(entry.meta.get("direction", "both"))
            raw_rels = entry.meta.get("relations")
            if isinstance(raw_rels, (list, tuple, set, frozenset)) and raw_rels:
                rel_filter: set[RelationFamily] = {
                    r if isinstance(r, RelationFamily) else RelationFamily[str(r)]
                    for r in raw_rels
                }
            else:
                rel_filter = set(_SEMANTIC_EXPANSION_RELATIONS)
            nbrs = neighbors_for_node(
                snapshot.graph,
                nid,
                direction=direction,
                relations=rel_filter,
                limit=cap,
            )
            ids = sorted({n.dst_db_id for n in nbrs})
            nmap: dict[int, tuple[str, str | None]] = {}
            if ids:
                ph = ",".join("?" for _ in ids)
                for nr in snapshot.conn.execute(
                    f"SELECT node_id, qualname, file_path FROM nodes WHERE node_id IN ({ph})",
                    ids,
                ).fetchall():
                    nmap[int(nr[0])] = (str(nr[1]), str(nr[2]) if nr[2] else None)
            edges_list = [
                {
                    "s": nmap.get(n.dst_db_id, (str(n.dst_db_id), None))[0],
                    "p": nmap.get(n.dst_db_id, ("", None))[1],
                    "r": n.relation_name,
                    "d": n.direction,
                    "c": round(n.confidence, 3),
                    "ev": "c",
                }
                for n in nbrs
            ]
            payload = {"edges": edges_list}
            if not edges_list:
                payload["note"] = "no_static_callers_found_not_proof_of_none"
            return ExpandedContextResult(
                status="OK",
                handle_token=token,
                workspace_id=workspace_id,
                generation=snapshot.generation,
                snapshot_id=snapshot.snapshot_id,
                target_kind=h.target_kind,
                target_key=canon_key,
                payload=payload,
                redacted=redacted_any,
                reason=None,
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )

        elif h.target_kind == "related_tests":
            seen: set[str] = set()
            tests_out: list[dict[str, str]] = []
            fnode = snapshot.conn.execute(
                "SELECT n.node_id FROM files f JOIN nodes n ON n.file_id = f.file_id "
                "WHERE f.path = ? AND n.kind = ? LIMIT 1",
                (h.target_key, int(NodeKind.FILE)),
            ).fetchone()
            if fnode is not None and snapshot.graph is not None:
                nbrs = neighbors_for_node(
                    snapshot.graph,
                    int(fnode[0]),
                    direction="in",
                    relations={RelationFamily.TESTS},
                    limit=cap,
                )
                if nbrs:
                    ids = sorted({n.dst_db_id for n in nbrs})
                    ph = ",".join("?" for _ in ids)
                    for nr in snapshot.conn.execute(
                        f"SELECT file_path FROM nodes WHERE node_id IN ({ph}) "
                        f"AND file_path IS NOT NULL ORDER BY file_path ASC",
                        ids,
                    ).fetchall():
                        tp = str(nr[0])
                        if tp not in seen:
                            seen.add(tp)
                            tests_out.append({"p": tp, "ev": "c"})
            stem = PurePosixPath(h.target_key).stem.lower()
            if len(stem) >= 3 and len(tests_out) < cap:
                for tr in snapshot.conn.execute(
                    "SELECT path FROM files WHERE (LOWER(path) LIKE ? OR LOWER(path) LIKE ?) "
                    "ORDER BY path ASC LIMIT ?",
                    (f"%test_{stem}%", f"%{stem}.test.%", cap),
                ).fetchall():
                    tp = str(tr[0])
                    if tp not in seen and tp != h.target_key:
                        seen.add(tp)
                        tests_out.append({"p": tp, "ev": "h"})
            payload = {"tests": tests_out[:cap]}

        elif h.target_kind == "diagnostic_evidence":
            # Only pre-redacted compact metadata stored in handle meta (never raw logs).
            raw_ev = entry.meta.get("evidence", {})
            safe_txt, rc, _ = redact_production_text(str(raw_ev))
            redacted_any = rc > 0
            payload = dict(raw_ev) if rc == 0 else {"summary": safe_txt[:1024]}

        return ExpandedContextResult(
            status="OK",
            handle_token=token,
            workspace_id=workspace_id,
            generation=snapshot.generation,
            snapshot_id=snapshot.snapshot_id,
            target_kind=h.target_kind,
            target_key=h.target_key,
            payload=payload,
            redacted=redacted_any,
            reason=None,
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    def resolve_and_expand(
        self,
        snapshot: SnapshotHandle,
        *,
        token: str,
        workspace_id: str,
        max_excerpt_lines: int = 40,
        principal_id: str | None = None,
    ) -> ExpandedContextResult:
        """Backward-compatible Phase 4C interface delegating to `expand()`."""
        return self.expand(
            snapshot,
            token=token,
            workspace_id=workspace_id,
            principal_id=principal_id,
            line_start=1,
            line_end=max(1, min(80, int(max_excerpt_lines))),
            max_items=24,
        )

    def _not_found(
        self,
        t0: float,
        token: str,
        workspace_id: str,
        snapshot: SnapshotHandle,
        handle: ExpansionHandle,
        reason: str,
    ) -> ExpandedContextResult:
        return ExpandedContextResult(
            status="NOT_FOUND",
            handle_token=token,
            workspace_id=workspace_id,
            generation=snapshot.generation,
            snapshot_id=snapshot.snapshot_id,
            target_kind=handle.target_kind,
            target_key=handle.target_key,
            payload={},
            redacted=False,
            reason=reason,
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    def _prune(self, now: float) -> None:
        expired = [k for k, v in self._entries.items() if v.expires_at <= now]
        for k in expired:
            del self._entries[k]
        expired_sent = [sk for sk, v in self._sent.items() if v[1] <= now]
        for sk in expired_sent:
            del self._sent[sk]


__all__ = ["SUPPORTED_EXPANSION_KINDS", "BudgetedExpansionStore"]
