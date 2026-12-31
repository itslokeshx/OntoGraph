from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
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


DEFAULT_SESSION_SOFT_CAP_BYTES = 65_536
MAX_EXPANSION_SLICES_PER_FILE = 4
MAX_FORCE_EXPANSIONS_PER_FILE = 3
MAX_SESSION_EXPANSION_BYTES = 49_152


@dataclass(frozen=True)
class _Entry:
    handle: ExpansionHandle
    principal_id: str | None
    expires_at: float
    meta: dict[str, Any]
    family_id: str = ""


@dataclass
class _SessionStats:
    tool_calls: int = 0
    expansion_calls: int = 0
    unique_evidence_bytes: int = 0
    repeated_evidence_bytes: int = 0
    delivered_bytes_total: int = 0
    symbols: set[str] = field(default_factory=set)
    edges: set[str] = field(default_factory=set)
    expires_at: float = 0.0


@dataclass
class _QuotaState:
    expand_bytes: int = 0
    in_flight_bytes: int = 0
    expand_slices: dict[str, set[tuple[int, int]]] = field(default_factory=dict)
    in_flight_slices: dict[str, dict[tuple[int, int], int]] = field(default_factory=dict)
    force_expansions: dict[str, int] = field(default_factory=dict)
    in_flight_forces: dict[str, int] = field(default_factory=dict)
    expires_at: float = 0.0


def _split_novel_and_dup_bytes(
    ranges: list[tuple[int, int, str, bool]],
    line_start: int,
    line_end: int,
    sha12: str,
    text: str | None,
    byte_count: int,
) -> tuple[int, int]:
    def _line_covered(ln: int) -> bool:
        return any(
            rs <= ln <= re_ and (not sha12 or not rh or rh == sha12)
            for rs, re_, rh, _reof in ranges
        )

    if text is not None and text:
        raw_lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        novel_lines: list[str] = []
        dup_lines: list[str] = []
        for idx, line in enumerate(raw_lines):
            if _line_covered(line_start + idx):
                dup_lines.append(line)
            else:
                novel_lines.append(line)
        novel_b = len("\n".join(novel_lines).encode("utf-8")) if novel_lines else 0
        dup_b = len("\n".join(dup_lines).encode("utf-8")) if dup_lines else 0
        return novel_b, dup_b

    if byte_count <= 0:
        return 0, 0
    total_lines = max(1, line_end - line_start + 1)
    covered = sum(1 for ln in range(line_start, line_end + 1) if _line_covered(ln))
    if covered == 0:
        return int(byte_count), 0
    if covered >= total_lines:
        return 0, int(byte_count)
    dup_b = round(byte_count * (covered / total_lines))
    return max(0, int(byte_count) - dup_b), dup_b


class BudgetedExpansionStore:
    def __init__(
        self,
        *,
        max_handles: int = 128,
        ttl_s: float = 900.0,
        session_soft_cap_bytes: int = DEFAULT_SESSION_SOFT_CAP_BYTES,
    ) -> None:
        self._max_handles = max(8, int(max_handles))
        self._ttl_s = max(0.05, float(ttl_s))
        self._session_soft_cap_bytes = max(1024, int(session_soft_cap_bytes))
        self._entries: OrderedDict[str, _Entry] = OrderedDict()
        self._sent: OrderedDict[
            tuple[str, str, str, str, str], tuple[list[tuple[int, int, str, bool]], float]
        ] = OrderedDict()
        self._sessions: OrderedDict[tuple[str, str, str], _SessionStats] = OrderedDict()
        self._quotas: OrderedDict[tuple[str, str, str, str], _QuotaState] = OrderedDict()
        self._scope_edges: OrderedDict[
            tuple[str, str, str, str], tuple[set[str], float]
        ] = OrderedDict()
        self._scope_queries: OrderedDict[
            tuple[str, str, str, str],
            tuple[list[tuple[str, str, frozenset[str], int, frozenset[str]]], float],
        ] = OrderedDict()
        self._scope_symbols: OrderedDict[
            tuple[str, str, str, str],
            tuple[dict[tuple[str, str, str], list[tuple[int, int]]], float],
        ] = OrderedDict()
        self._lock = threading.Lock()

    def new_family_id(self) -> str:
        return f"fam_{secrets.token_urlsafe(9)}"

    def _touch_session(
        self, workspace_id: str, snapshot_id: str, principal_id: str | None, now: float
    ) -> _SessionStats:
        skey = (workspace_id, snapshot_id, principal_id or "")
        st = self._sessions.get(skey)
        if st is None or st.expires_at <= now:
            while len(self._sessions) >= 64 and skey not in self._sessions:
                self._sessions.popitem(last=False)
            st = _SessionStats(expires_at=now + self._ttl_s)
            self._sessions[skey] = st
        else:
            st.expires_at = now + self._ttl_s
            self._sessions.move_to_end(skey)
        return st

    def _touch_quota(
        self,
        workspace_id: str,
        snapshot_id: str,
        principal_id: str | None,
        family_id: str,
        now: float,
    ) -> _QuotaState:
        qkey = (workspace_id, snapshot_id, principal_id or "", family_id)
        q = self._quotas.get(qkey)
        if q is None or q.expires_at <= now:
            while len(self._quotas) >= 128 and qkey not in self._quotas:
                self._quotas.popitem(last=False)
            q = _QuotaState(expires_at=now + self._ttl_s)
            self._quotas[qkey] = q
        else:
            q.expires_at = now + self._ttl_s
            self._quotas.move_to_end(qkey)
        return q

    def record_tool_call(
        self,
        *,
        workspace_id: str,
        snapshot_id: str,
        response_bytes: int,
        is_expansion: bool = False,
        principal_id: str | None = None,
    ) -> dict[str, Any]:
        if not workspace_id or not snapshot_id:
            return {}
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            st = self._touch_session(workspace_id, snapshot_id, principal_id, now)
            st.tool_calls += 1
            if is_expansion:
                st.expansion_calls += 1
            st.delivered_bytes_total += max(0, int(response_bytes))
            return self._format_session_locked(st)

    def record_evidence_bytes(
        self,
        *,
        workspace_id: str,
        snapshot_id: str,
        unique_bytes: int = 0,
        repeated_bytes: int = 0,
        principal_id: str | None = None,
    ) -> None:
        if not workspace_id or not snapshot_id:
            return
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            st = self._touch_session(workspace_id, snapshot_id, principal_id, now)
            st.unique_evidence_bytes += max(0, int(unique_bytes))
            st.repeated_evidence_bytes += max(0, int(repeated_bytes))

    def record_delivered_symbols_edges(
        self,
        *,
        workspace_id: str,
        snapshot_id: str,
        symbols: list[str] | tuple[str, ...] = (),
        edges: list[str] | tuple[str, ...] = (),
        principal_id: str | None = None,
    ) -> None:
        if not workspace_id or not snapshot_id:
            return
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            st = self._touch_session(workspace_id, snapshot_id, principal_id, now)
            for s in symbols:
                if len(st.symbols) >= 256:
                    break
                st.symbols.add(s)
            for e in edges:
                if len(st.edges) >= 256:
                    break
                st.edges.add(e)

    def _format_session_locked(self, st: _SessionStats) -> dict[str, Any]:
        out: dict[str, Any] = {
            "calls": st.tool_calls,
            "exp": st.expansion_calls,
            "uniq_b": st.unique_evidence_bytes,
            "dup_b": st.repeated_evidence_bytes,
            "tot_b": st.delivered_bytes_total,
            "cap_b": self._session_soft_cap_bytes,
            "rem_b": max(0, self._session_soft_cap_bytes - st.delivered_bytes_total),
        }
        if st.delivered_bytes_total > self._session_soft_cap_bytes:
            out["soft_cap"] = True
        return out

    def session_summary(
        self,
        *,
        workspace_id: str,
        snapshot_id: str,
        principal_id: str | None = None,
    ) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            skey = (workspace_id, snapshot_id, principal_id or "")
            st = self._sessions.get(skey)
            if st is None or st.expires_at <= now:
                return {
                    "calls": 0,
                    "exp": 0,
                    "uniq_b": 0,
                    "dup_b": 0,
                    "tot_b": 0,
                    "cap_b": self._session_soft_cap_bytes,
                    "rem_b": self._session_soft_cap_bytes,
                }
            return self._format_session_locked(st)

    def mark_sent(
        self,
        *,
        workspace_id: str,
        snapshot_id: str,
        path: str,
        line_start: int,
        line_end: int,
        principal_id: str | None = None,
        content_sha256: str | None = None,
        byte_count: int = 0,
        eof: bool = False,
        text: str | None = None,
        family_id: str | None = None,
        incomplete_line: bool = False,
        record_stats: bool = True,
    ) -> tuple[int, int]:
        if line_end < line_start:
            return 0, 0
        sha12 = (content_sha256 or "")[:12]
        store_end = int(line_end)
        scope_id = family_id or ""
        key = (workspace_id, snapshot_id, principal_id or "", scope_id, path)
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            prev = self._sent.get(key)
            ranges: list[tuple[int, int, str, bool]] = (
                [
                    (rs, re_, rh, reof)
                    for rs, re_, rh, reof in prev[0]
                    if not sha12 or not rh or rh == sha12
                ]
                if prev is not None and prev[1] > now
                else []
            )
            eff_bytes = (
                len(text.encode("utf-8", "replace"))
                if text is not None
                else max(0, int(byte_count))
            )
            novel_b, dup_b = _split_novel_and_dup_bytes(
                ranges, int(line_start), int(line_end), sha12, text, eff_bytes
            )
            if not incomplete_line:
                ranges.append((int(line_start), store_end, sha12, bool(eof)))
                ranges.sort(key=lambda t: (t[0], t[1]))
                merged: list[tuple[int, int, str, bool]] = []
                for s, e, h, ef in ranges:
                    if (
                        merged
                        and s <= merged[-1][1] + 1
                        and (merged[-1][2] == h or not merged[-1][2] or not h)
                    ):
                        merged[-1] = (
                            merged[-1][0],
                            max(merged[-1][1], e),
                            merged[-1][2] or h,
                            merged[-1][3] or ef,
                        )
                    else:
                        merged.append((s, e, h, ef))
                if len(merged) > 16:
                    merged = merged[-16:]
                while len(self._sent) >= self._max_handles * 4 and key not in self._sent:
                    self._sent.popitem(last=False)
                self._sent[key] = (merged, now + self._ttl_s)
                self._sent.move_to_end(key)
            if record_stats and (novel_b > 0 or dup_b > 0):
                st = self._touch_session(workspace_id, snapshot_id, principal_id, now)
                st.unique_evidence_bytes += novel_b
                st.repeated_evidence_bytes += dup_b
            return novel_b, dup_b

    def _sent_sha_if_covered(
        self,
        workspace_id: str,
        snapshot_id: str,
        path: str,
        ls: int,
        le: int,
        principal_id: str | None = None,
        content_sha256: str | None = None,
        family_id: str | None = None,
    ) -> tuple[bool, str]:
        now = time.monotonic()
        sha12 = (content_sha256 or "")[:12]
        key = (workspace_id, snapshot_id, principal_id or "", family_id or "", path)
        with self._lock:
            self._prune(now)
            rec = self._sent.get(key)
            if rec is None or rec[1] <= now:
                return False, ""
            merged: list[tuple[int, int]] = []
            match_sha = ""
            for r_s, r_e, r_h, r_eof in rec[0]:
                if sha12 and r_h and r_h != sha12:
                    continue
                eff_e = max(r_e, le) if r_eof and r_s <= ls else r_e
                if r_h and not match_sha:
                    match_sha = r_h
                merged.append((r_s, eff_e))
            if not merged:
                return False, ""
            merged.sort(key=lambda t: (t[0], t[1]))
            coalesced: list[tuple[int, int]] = []
            for ms, me in merged:
                if coalesced and ms <= coalesced[-1][1] + 1:
                    coalesced[-1] = (coalesced[-1][0], max(coalesced[-1][1], me))
                else:
                    coalesced.append((ms, me))
            for cs, ce in coalesced:
                if cs <= ls and ce >= le:
                    return True, match_sha
            return False, ""

    def _trim_uncovered_range(
        self,
        workspace_id: str,
        snapshot_id: str,
        path: str,
        ls: int,
        le: int,
        principal_id: str | None = None,
        content_sha256: str | None = None,
        family_id: str | None = None,
    ) -> tuple[int, int, bool]:
        """Trim already-delivered leading/trailing lines; return (new_ls, new_le, trimmed)."""
        now = time.monotonic()
        sha12 = (content_sha256 or "")[:12]
        key = (workspace_id, snapshot_id, principal_id or "", family_id or "", path)
        with self._lock:
            self._prune(now)
            rec = self._sent.get(key)
            if rec is None or rec[1] <= now:
                return ls, le, False
            n_ls, n_le = ls, le
            changed = False
            for _ in range(len(rec[0])):
                step = False
                for r_s, r_e, r_h, _r_eof in rec[0]:
                    if sha12 and r_h and r_h != sha12:
                        continue
                    if r_s <= n_ls <= r_e < n_le:
                        n_ls = r_e + 1
                        changed = True
                        step = True
                    elif n_ls < r_s <= n_le <= r_e:
                        n_le = r_s - 1
                        changed = True
                        step = True
                if not step or n_ls > n_le:
                    break
            if n_ls > n_le:
                return ls, le, False
            return n_ls, n_le, changed

    def _was_sent(
        self,
        workspace_id: str,
        snapshot_id: str,
        path: str,
        ls: int,
        le: int,
        principal_id: str | None = None,
        content_sha256: str | None = None,
        family_id: str | None = None,
    ) -> bool:
        covered, _ = self._sent_sha_if_covered(
            workspace_id,
            snapshot_id,
            path,
            ls,
            le,
            principal_id,
            content_sha256,
            family_id=family_id,
        )
        return covered

    def is_range_delivered(
        self,
        *,
        workspace_id: str,
        snapshot_id: str,
        path: str,
        line_start: int,
        line_end: int,
        principal_id: str | None = None,
        content_sha256: str | None = None,
        session_scope: str = "",
    ) -> bool:
        if not session_scope or not workspace_id or not snapshot_id or not path:
            return False
        covered, _ = self._sent_sha_if_covered(
            workspace_id,
            snapshot_id,
            path,
            line_start,
            line_end,
            principal_id,
            content_sha256,
            family_id=f"scope:{session_scope}",
        )
        return covered

    def record_delivered_symbol_span(
        self,
        *,
        workspace_id: str,
        snapshot_id: str,
        path: str,
        qualname: str,
        line_start: int,
        line_end: int,
        content_sha256: str = "",
        principal_id: str | None = None,
        session_scope: str = "",
    ) -> None:
        if (
            not session_scope
            or not workspace_id
            or not snapshot_id
            or not path
            or not qualname
            or line_start < 1
            or line_end < line_start
        ):
            return
        now = time.monotonic()
        skey = (workspace_id, snapshot_id, principal_id or "", session_scope)
        sha12 = (content_sha256 or "")[:12]
        sym_entry = (path, qualname, sha12)
        with self._lock:
            self._prune(now)
            prev = self._scope_symbols.get(skey)
            smap: dict[tuple[str, str, str], list[tuple[int, int]]] = (
                {k: list(v) for k, v in prev[0].items()}
                if (prev is not None and prev[1] > now)
                else {}
            )
            if len(smap) >= 256 and sym_entry not in smap:
                smap.pop(next(iter(smap)))
            existing = list(smap.get(sym_entry, ()))
            existing.append((int(line_start), int(line_end)))
            existing.sort(key=lambda t: (t[0], t[1]))
            merged_iv: list[tuple[int, int]] = []
            for iv_s, iv_e in existing:
                if merged_iv and iv_s <= merged_iv[-1][1] + 1:
                    merged_iv[-1] = (merged_iv[-1][0], max(merged_iv[-1][1], iv_e))
                else:
                    merged_iv.append((iv_s, iv_e))
            if len(merged_iv) > 16:
                merged_iv = merged_iv[-16:]
            smap[sym_entry] = merged_iv
            while len(self._scope_symbols) >= 128 and skey not in self._scope_symbols:
                self._scope_symbols.popitem(last=False)
            self._scope_symbols[skey] = (smap, now + self._ttl_s)
            self._scope_symbols.move_to_end(skey)

    def is_symbol_delivered(
        self,
        *,
        workspace_id: str,
        snapshot_id: str,
        path: str,
        qualname: str,
        content_sha256: str = "",
        line_start: int = 0,
        line_end: int = 0,
        principal_id: str | None = None,
        session_scope: str = "",
    ) -> tuple[int, int] | None:
        if not session_scope or not workspace_id or not snapshot_id or not path:
            return None
        now = time.monotonic()
        skey = (workspace_id, snapshot_id, principal_id or "", session_scope)
        sha12 = (content_sha256 or "")[:12]
        req_bounded = line_start >= 1 and line_end >= line_start

        def _match_intervals(ivs: list[tuple[int, int]]) -> tuple[int, int] | None:
            if not ivs:
                return None
            if not req_bounded:
                return max(ivs, key=lambda t: (t[1] - t[0], t[1]))
            for rs, re_ in ivs:
                if rs <= line_start and re_ >= line_end:
                    return (rs, re_)
            return None

        with self._lock:
            self._prune(now)
            rec = self._scope_symbols.get(skey)
            if rec is not None and rec[1] > now:
                if qualname:
                    hit_ivs = rec[0].get((path, qualname, sha12))
                    if hit_ivs:
                        matched = _match_intervals(hit_ivs)
                        if matched is not None:
                            return matched
                # Coalesce all delivered intervals on the same path with compatible SHA
                # (handles multi-symbol adjacent/overlapping ranges covering a requested span).
                combined_ivs: list[tuple[int, int]] = []
                for (sp, sq, sh), ivs in rec[0].items():
                    if sp != path:
                        continue
                    if not req_bounded and qualname and sq != qualname:
                        continue
                    if sha12 and sh and sh != sha12:
                        continue
                    combined_ivs.extend(ivs)
                if combined_ivs:
                    combined_ivs.sort(key=lambda t: (t[0], t[1]))
                    merged_all: list[tuple[int, int]] = []
                    for rs, re_ in combined_ivs:
                        if merged_all and rs <= merged_all[-1][1] + 1:
                            merged_all[-1] = (
                                merged_all[-1][0],
                                max(merged_all[-1][1], re_),
                            )
                        else:
                            merged_all.append((rs, re_))
                    matched = _match_intervals(merged_all)
                    if matched is not None:
                        return matched
        if (
            req_bounded
            and self.is_range_delivered(
                workspace_id=workspace_id,
                snapshot_id=snapshot_id,
                path=path,
                line_start=line_start,
                line_end=line_end,
                principal_id=principal_id,
                content_sha256=content_sha256,
                session_scope=session_scope,
            )
        ):
            return (int(line_start), int(line_end))
        return None

    def invalidate_path(self, workspace_id: str, path: str) -> int:
        """Invalidate all cached delivery state for `path` within `workspace_id`."""
        if not workspace_id or not path:
            return 0
        removed = 0
        with self._lock:
            sent_drop = [
                k for k in self._sent if k[0] == workspace_id and k[4] == path
            ]
            for k in sent_drop:
                del self._sent[k]
                removed += 1
            for skey, (smap, exp_t) in list(self._scope_symbols.items()):
                if skey[0] != workspace_id:
                    continue
                keep = {ek: ivs for ek, ivs in smap.items() if ek[0] != path}
                if len(keep) != len(smap):
                    removed += len(smap) - len(keep)
                    if keep:
                        self._scope_symbols[skey] = (keep, exp_t)
                    else:
                        del self._scope_symbols[skey]
            for qkey, (qlist, exp_t) in list(self._scope_queries.items()):
                if qkey[0] != workspace_id:
                    continue
                new_q = [
                    (tn, cs, qt, bb, frozenset(p for p in ps if p != path))
                    for tn, cs, qt, bb, ps in qlist
                ]
                new_q = [row for row in new_q if row[4]]
                if len(new_q) != len(qlist):
                    removed += 1
                if new_q:
                    self._scope_queries[qkey] = (new_q, exp_t)
                else:
                    del self._scope_queries[qkey]
        return removed

    def invalidate_scope(self, workspace_id: str, session_scope: str) -> int:
        """Invalidate all delivery state tied to `session_scope` (reset/fork/compaction)."""
        if not workspace_id or not session_scope:
            return 0
        scope_fam = f"scope:{session_scope}"
        scope_prefix = f"{session_scope}:"
        fam_prefix = f"scope:{session_scope}:"
        removed = 0
        with self._lock:
            sent_drop = [
                k
                for k in self._sent
                if k[0] == workspace_id
                and (k[3] == scope_fam or k[3].startswith(fam_prefix))
            ]
            for k in sent_drop:
                del self._sent[k]
                removed += 1
            for store_map in (self._scope_symbols, self._scope_edges, self._scope_queries):
                drop = [
                    k_s
                    for k_s in store_map
                    if k_s[0] == workspace_id
                    and (k_s[3] == session_scope or k_s[3].startswith(scope_prefix))
                ]
                for k_s in drop:
                    del store_map[k_s]
                    removed += 1
        return removed

    def record_scope_edges(
        self,
        *,
        workspace_id: str,
        snapshot_id: str,
        edges: list[str] | tuple[str, ...],
        principal_id: str | None = None,
        session_scope: str = "",
    ) -> None:
        if not session_scope or not workspace_id or not snapshot_id or not edges:
            return
        now = time.monotonic()
        ekey = (workspace_id, snapshot_id, principal_id or "", session_scope)
        with self._lock:
            self._prune(now)
            prev = self._scope_edges.get(ekey)
            eset = set(prev[0]) if (prev is not None and prev[1] > now) else set()
            for e in edges:
                if len(eset) >= 512:
                    break
                eset.add(e)
            while len(self._scope_edges) >= 128 and ekey not in self._scope_edges:
                self._scope_edges.popitem(last=False)
            self._scope_edges[ekey] = (eset, now + self._ttl_s)
            self._scope_edges.move_to_end(ekey)

    def get_scope_edges(
        self,
        *,
        workspace_id: str,
        snapshot_id: str,
        principal_id: str | None = None,
        session_scope: str = "",
    ) -> frozenset[str]:
        if not session_scope or not workspace_id or not snapshot_id:
            return frozenset()
        now = time.monotonic()
        ekey = (workspace_id, snapshot_id, principal_id or "", session_scope)
        with self._lock:
            self._prune(now)
            rec = self._scope_edges.get(ekey)
            if rec is None or rec[1] <= now:
                return frozenset()
            return frozenset(rec[0])

    def check_repeat_query(
        self,
        *,
        workspace_id: str,
        snapshot_id: str,
        tool_name: str,
        query_terms: set[str] | frozenset[str],
        budget_bytes: int,
        principal_id: str | None = None,
        session_scope: str = "",
        context_sig: str = "",
    ) -> tuple[bool, set[str]]:
        if not session_scope or not workspace_id or not snapshot_id or not query_terms:
            return False, set()
        now = time.monotonic()
        qkey = (workspace_id, snapshot_id, principal_id or "", session_scope)
        cur_terms = frozenset(query_terms)
        with self._lock:
            self._prune(now)
            rec = self._scope_queries.get(qkey)
            if rec is None or rec[1] <= now:
                return False, set()
            matched_paths: set[str] = set()
            found_dup = False
            for prev_tool, prev_ctx, prev_terms, prev_budget, prev_paths in rec[0]:
                if (
                    prev_tool != tool_name
                    or prev_ctx != context_sig
                    or budget_bytes > prev_budget
                ):
                    continue
                union_n = len(cur_terms | prev_terms)
                if union_n == 0:
                    continue
                jaccard = len(cur_terms & prev_terms) / union_n
                if jaccard >= 0.75:
                    found_dup = True
                    matched_paths.update(prev_paths)
            return found_dup, matched_paths

    def record_query_delivery(
        self,
        *,
        workspace_id: str,
        snapshot_id: str,
        tool_name: str,
        query_terms: set[str] | frozenset[str],
        budget_bytes: int,
        delivered_paths: set[str] | frozenset[str],
        principal_id: str | None = None,
        session_scope: str = "",
        context_sig: str = "",
    ) -> None:
        if not session_scope or not workspace_id or not snapshot_id or not query_terms:
            return
        now = time.monotonic()
        qkey = (workspace_id, snapshot_id, principal_id or "", session_scope)
        entry = (
            tool_name,
            context_sig,
            frozenset(query_terms),
            int(budget_bytes),
            frozenset(delivered_paths),
        )
        with self._lock:
            self._prune(now)
            rec = self._scope_queries.get(qkey)
            hist = list(rec[0]) if (rec is not None and rec[1] > now) else []
            hist.append(entry)
            if len(hist) > 16:
                hist = hist[-16:]
            while len(self._scope_queries) >= 128 and qkey not in self._scope_queries:
                self._scope_queries.popitem(last=False)
            self._scope_queries[qkey] = (hist, now + self._ttl_s)
            self._scope_queries.move_to_end(qkey)

    def handle_family_id(self, token: str) -> str:
        with self._lock:
            entry = self._entries.get(token)
            return entry.family_id if entry is not None else ""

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
        family_id: str | None = None,
    ) -> ExpansionHandle:
        if target_kind not in SUPPORTED_EXPANSION_KINDS:
            raise ValueError(f"Unsupported expansion target_kind: {target_kind!r}")
        if "\x00" in target_key or ".." in PurePosixPath(target_key.replace("\\", "/")).parts:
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
                family_id=family_id or "",
            )
        return handle

    def _reserve_quota(
        self,
        workspace_id: str,
        snapshot_id: str,
        principal_id: str | None,
        family_id: str,
        target_key: str,
        slice_key: tuple[int, int],
        force: bool,
        est_bytes: int,
    ) -> tuple[str | None, int, bool]:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            q = self._touch_quota(workspace_id, snapshot_id, principal_id, family_id, now)
            seen_slices = q.expand_slices.get(target_key, set())
            inflight_map = q.in_flight_slices.get(target_key, {})
            active_slices = seen_slices | set(inflight_map.keys())
            force_n = q.force_expansions.get(target_key, 0) + q.in_flight_forces.get(
                target_key, 0
            )
            is_new_slice = slice_key not in active_slices
            if q.expand_bytes + q.in_flight_bytes >= MAX_SESSION_EXPANSION_BYTES:
                return "session_expansion_byte_cap", 0, False
            if force and force_n >= MAX_FORCE_EXPANSIONS_PER_FILE:
                return "force_expansion_storm_blocked", 0, False
            if is_new_slice and len(active_slices) >= MAX_EXPANSION_SLICES_PER_FILE:
                return "file_slice_loop_blocked", 0, False
            rem = MAX_SESSION_EXPANSION_BYTES - (q.expand_bytes + q.in_flight_bytes)
            reserved_b = min(rem, max(1, int(est_bytes)))
            q.in_flight_bytes += reserved_b
            if force:
                q.in_flight_forces[target_key] = q.in_flight_forces.get(target_key, 0) + 1
            if is_new_slice:
                imap = q.in_flight_slices.setdefault(target_key, {})
                imap[slice_key] = imap.get(slice_key, 0) + 1
            return None, reserved_b, is_new_slice

    def _settle_quota(
        self,
        workspace_id: str,
        snapshot_id: str,
        principal_id: str | None,
        family_id: str,
        target_key: str,
        slice_key: tuple[int, int],
        force: bool,
        reserved_b: int,
        reserved_slice: bool,
        committed: bool,
        actual_bytes: int,
    ) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._touch_quota(workspace_id, snapshot_id, principal_id, family_id, now)
            q.in_flight_bytes = max(0, q.in_flight_bytes - reserved_b)
            if force:
                cur_f = q.in_flight_forces.get(target_key, 0) - 1
                if cur_f <= 0:
                    q.in_flight_forces.pop(target_key, None)
                else:
                    q.in_flight_forces[target_key] = cur_f
            if reserved_slice:
                imap = q.in_flight_slices.get(target_key)
                if imap is not None:
                    cnt = imap.get(slice_key, 0) - 1
                    if cnt <= 0:
                        imap.pop(slice_key, None)
                    else:
                        imap[slice_key] = cnt
                    if not imap:
                        q.in_flight_slices.pop(target_key, None)
            if committed:
                q.expand_bytes += max(0, int(actual_bytes))
                if len(q.expand_slices) < 64 or target_key in q.expand_slices:
                    s_set = q.expand_slices.setdefault(target_key, set())
                    if len(s_set) < 16:
                        s_set.add(slice_key)
                if force and (
                    len(q.force_expansions) < 64 or target_key in q.force_expansions
                ):
                    q.force_expansions[target_key] = (
                        q.force_expansions.get(target_key, 0) + 1
                    )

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
        isolate_handle: bool = False,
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
        fam_id = entry.family_id
        sent_path = token if isolate_handle else h.target_key

        if h.target_kind in ("file_detail", "source_excerpt"):
            from ontograph.index.inventory import require_visible_source

            require_visible_source(snapshot.workspace_root, h.target_key)
            row = snapshot.conn.execute(
                "SELECT path, language, parse_status, sha256 FROM files WHERE path = ?",
                (h.target_key,),
            ).fetchone()
            if row is None:
                return self._not_found(t0, token, workspace_id, snapshot, h, "file_not_in_snapshot")
            file_sha = str(row["sha256"] or "")
            if file_sha:
                from ontograph.intelligence.session_ledger import verify_file_freshness

                ok_live, live_sha, _ = verify_file_freshness(
                    snapshot.workspace_root, h.target_key
                )
                if not ok_live or live_sha != file_sha:
                    self.invalidate_path(workspace_id, h.target_key)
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
                        reason="source_changed_on_disk_since_handle_issued",
                        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    )
            from ontograph.context_packing.p3_policy import active_p3_policy

            p3_ex = active_p3_policy()
            default_win = 79 if p3_ex.mcp_ergonomics else 39
            max_win = 139 if p3_ex.mcp_ergonomics else 79
            explicit_range = (line_start is not None) or (line_end is not None)
            ls = max(1, int(line_start or entry.meta.get("line_start", 1)))
            if line_end is not None:
                req_le = int(line_end)
            elif entry.meta.get("line_end") is not None and int(entry.meta["line_end"]) >= ls:
                req_le = int(entry.meta["line_end"])
            else:
                req_le = ls + default_win
                if explicit_range or p3_ex.mcp_ergonomics:
                    srow = snapshot.conn.execute(
                        "SELECT n.line_end FROM files f JOIN nodes n ON n.file_id = f.file_id "
                        "WHERE f.path = ? AND n.kind = ? AND n.line_start <= ? AND n.line_end >= ? "
                        "ORDER BY (n.line_end - n.line_start) ASC LIMIT 1",
                        (h.target_key, int(NodeKind.SYMBOL), ls, ls),
                    ).fetchone()
                    if srow is not None and ls <= int(srow[0]) <= ls + max_win:
                        req_le = max(req_le, int(srow[0]))
            le = max(ls, min(ls + max_win, req_le))

            covered, sent_sha = (False, "")
            trimmed_overlap = False
            if not force:
                covered, sent_sha = self._sent_sha_if_covered(
                    workspace_id,
                    snapshot.snapshot_id,
                    sent_path,
                    ls,
                    le,
                    principal_id,
                    file_sha,
                    family_id=fam_id,
                )
                if not covered:
                    new_ls, new_le, trimmed_overlap = self._trim_uncovered_range(
                        workspace_id,
                        snapshot.snapshot_id,
                        sent_path,
                        ls,
                        le,
                        principal_id,
                        file_sha,
                        family_id=fam_id,
                    )
                    if trimmed_overlap:
                        ls, le = new_ls, new_le
            if covered:
                pay_dup: dict[str, Any] = {
                    "already_sent": True,
                    "path": h.target_key,
                    "lines": [ls, le],
                    "hint": "pass force=true to resend",
                }
                if sent_sha or file_sha:
                    pay_dup["sha"] = sent_sha or file_sha[:12]
                return ExpandedContextResult(
                    status="OK",
                    handle_token=token,
                    workspace_id=workspace_id,
                    generation=snapshot.generation,
                    snapshot_id=snapshot.snapshot_id,
                    target_kind=h.target_kind,
                    target_key=h.target_key,
                    payload=pay_dup,
                    redacted=False,
                    reason=None,
                    elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                )

            est_bytes = max(64, (le - ls + 1) * 96)
            limit_reason, reserved_b, reserved_slice = self._reserve_quota(
                workspace_id,
                snapshot.snapshot_id,
                principal_id,
                fam_id,
                h.target_key,
                (ls, le),
                force,
                est_bytes,
            )
            if limit_reason is not None:
                return ExpandedContextResult(
                    status="BUDGET_EXCEEDED",
                    handle_token=token,
                    workspace_id=workspace_id,
                    generation=snapshot.generation,
                    snapshot_id=snapshot.snapshot_id,
                    target_kind=h.target_kind,
                    target_key=h.target_key,
                    payload={
                        "path": h.target_key,
                        "limit_reason": limit_reason,
                        "hint": (
                            "Expansion loop limit reached. Use locate_bug, find_symbol, "
                            "or one targeted file read instead of slicing via expand_context."
                        ),
                    },
                    redacted=False,
                    reason=limit_reason,
                    elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                )

            excerpt = ""
            eff_le = ls
            read_ok = False
            eof_reached = False
            past_eof = False
            committed = False
            actual_bytes = 0
            try:
                require_visible_source(snapshot.workspace_root, h.target_key)
                try:
                    sl = snapshot.read_source(h.target_key, line_start=ls, line_end=le)
                    raw_text = sl.text or ""
                    raw_lines = raw_text.splitlines()
                    if raw_lines:
                        norm_text = "\n".join(raw_lines)
                        excerpt, rc, _ = redact_production_text(norm_text)
                        eff_le = ls + len(raw_lines) - 1
                        redacted_any = rc > 0
                        read_ok = True
                        eof_reached = len(raw_lines) < (le - ls + 1)
                    else:
                        past_eof = True
                except ValueError:
                    past_eof = True
                except Exception:
                    excerpt = ""
                if read_ok:
                    actual_bytes = len(excerpt.encode("utf-8", "replace"))
                    committed = True
            finally:
                self._settle_quota(
                    workspace_id,
                    snapshot.snapshot_id,
                    principal_id,
                    fam_id,
                    h.target_key,
                    (ls, le),
                    force,
                    reserved_b,
                    reserved_slice,
                    committed,
                    actual_bytes,
                )

            if record_sent and read_ok:
                self.mark_sent(
                    workspace_id=workspace_id,
                    snapshot_id=snapshot.snapshot_id,
                    path=sent_path,
                    line_start=ls,
                    line_end=max(ls, eff_le),
                    principal_id=principal_id,
                    content_sha256=file_sha,
                    text=excerpt,
                    eof=eof_reached,
                    family_id=fam_id,
                )
            syms: list[dict[str, Any]] = []
            if h.target_kind == "file_detail" and not explicit_range:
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
                "lines": [ls, eff_le] if read_ok else [],
                "excerpt": excerpt,
                **({"eof": True} if eof_reached else {}),
                **({"trimmed_overlap": True} if trimmed_overlap else {}),
                **({"note": "range_past_eof"} if past_eof else {}),
                **({"sha": file_sha[:12]} if file_sha else {}),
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
        expired_ses = [esk for esk, v in self._sessions.items() if v.expires_at <= now]
        for esk in expired_ses:
            del self._sessions[esk]
        expired_q = [qk for qk, v in self._quotas.items() if v.expires_at <= now]
        for qk in expired_q:
            del self._quotas[qk]
        expired_se = [ek for ek, v in self._scope_edges.items() if v[1] <= now]
        for ek in expired_se:
            del self._scope_edges[ek]
        expired_sq = [sqk for sqk, v in self._scope_queries.items() if v[1] <= now]
        for sqk in expired_sq:
            del self._scope_queries[sqk]
        expired_ss = [ssk for ssk, v in self._scope_symbols.items() if v[1] <= now]
        for ssk in expired_ss:
            del self._scope_symbols[ssk]


__all__ = [
    "DEFAULT_SESSION_SOFT_CAP_BYTES",
    "MAX_EXPANSION_SLICES_PER_FILE",
    "MAX_FORCE_EXPANSIONS_PER_FILE",
    "MAX_SESSION_EXPANSION_BYTES",
    "SUPPORTED_EXPANSION_KINDS",
    "BudgetedExpansionStore",
]
