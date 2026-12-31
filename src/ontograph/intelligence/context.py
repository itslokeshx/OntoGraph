"""Task-aware context retrieval and progressive snapshot-scoped expansion handles (Phase 4C)."""

from __future__ import annotations

import math
import secrets
import threading
import time
from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from ontograph.graph.ontology import NodeKind, RelationFamily
from ontograph.graph.traversal import bounded_traverse, neighbors_for_node
from ontograph.inputs.contracts import ProcessedInput
from ontograph.inputs.security import redact_production_text
from ontograph.intelligence.contracts import (
    ExpandedContextResult,
    ExpansionHandle,
    RoutingDecision,
    TaskContextItem,
    TaskContextResult,
    TaskIntent,
)
from ontograph.retrieval.lexical import WEIGHTED_BM25_WEIGHTS, run_fts_bm25, tokenize_query_terms
from ontograph.snapshots import SnapshotHandle

_GENERIC_HUB_STEMS: frozenset[str] = frozenset(
    {"utils", "util", "helpers", "helper", "common", "constants", "index", "types", "shared"}
)
_CONFIG_BASENAMES: frozenset[str] = frozenset(
    {"package.json", "pyproject.toml", "tsconfig.json", "go.mod", "cargo.toml", "requirements.txt"}
)
_DEFAULT_EXPANSION_TTL_S = 900.0
_MAX_EXPANSION_HANDLES = 128


@dataclass(frozen=True)
class _StoredHandle:
    handle: ExpansionHandle
    expires_at: float


class ContextExpansionStore:
    """Bounded TTL, workspace- and snapshot-pinned store for progressive context expansion."""

    def __init__(
        self,
        *,
        max_handles: int = _MAX_EXPANSION_HANDLES,
        ttl_s: float = _DEFAULT_EXPANSION_TTL_S,
    ) -> None:
        self._max_handles = max(8, int(max_handles))
        self._ttl_s = max(1.0, float(ttl_s))
        self._entries: OrderedDict[str, _StoredHandle] = OrderedDict()
        self._lock = threading.Lock()

    def register(
        self,
        *,
        workspace_id: str,
        generation: int,
        snapshot_id: str,
        target_kind: str,
        target_key: str,
        label: str,
    ) -> ExpansionHandle:
        token = f"exp_{secrets.token_urlsafe(12)}"
        handle = ExpansionHandle(
            token=token,
            workspace_id=workspace_id,
            generation=generation,
            snapshot_id=snapshot_id,
            target_kind=target_kind,
            target_key=target_key,
            label=label[:120],
        )
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            while len(self._entries) >= self._max_handles:
                self._entries.popitem(last=False)
            self._entries[token] = _StoredHandle(handle=handle, expires_at=now + self._ttl_s)
        return handle

    def resolve_and_expand(
        self,
        snapshot: SnapshotHandle,
        *,
        token: str,
        workspace_id: str,
        max_excerpt_lines: int = 40,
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
                reason=(
                    f"handle_pinned_to_{h.snapshot_id}_active_{snapshot.snapshot_id}"
                ),
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )

        redacted_any = False
        payload: dict[str, Any] = {}
        if h.target_kind in ("file_detail", "source_excerpt"):
            row = snapshot.conn.execute(
                "SELECT file_id, path, language, size, parse_status FROM files WHERE path = ?",
                (h.target_key,),
            ).fetchone()
            if row is None:
                return ExpandedContextResult(
                    status="NOT_FOUND",
                    handle_token=token,
                    workspace_id=workspace_id,
                    generation=snapshot.generation,
                    snapshot_id=snapshot.snapshot_id,
                    target_kind=h.target_kind,
                    target_key=h.target_key,
                    payload={},
                    redacted=False,
                    reason="target_file_missing_in_snapshot",
                    elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                )
            sym_rows = snapshot.conn.execute(
                "SELECT n.qualname, n.subtype, n.line_start, n.line_end, n.signature "
                "FROM files f JOIN nodes n ON n.file_id = f.file_id "
                "WHERE f.path = ? AND n.kind = ? "
                "ORDER BY n.line_start ASC LIMIT 24",
                (h.target_key, int(NodeKind.SYMBOL)),
            ).fetchall()
            syms = []
            for sr in sym_rows:
                sig_safe, rc, _ = redact_production_text(str(sr["signature"])[:180])
                redacted_any = redacted_any or rc > 0
                syms.append(
                    {
                        "qualname": str(sr["qualname"]),
                        "subtype": str(sr["subtype"]),
                        "line_start": int(sr["line_start"]),
                        "line_end": int(sr["line_end"]),
                        "signature": sig_safe,
                    }
                )
            excerpt = ""
            try:
                sl = snapshot.read_source(
                    h.target_key, line_start=1, line_end=max(1, min(80, max_excerpt_lines))
                )
                excerpt, rc_ex, _ = redact_production_text(sl.text or "")
                redacted_any = redacted_any or rc_ex > 0
            except Exception:
                excerpt = ""
            payload = {
                "path": str(row["path"]),
                "language": str(row["language"]),
                "parse_status": str(row["parse_status"]),
                "symbols": syms,
                "excerpt": excerpt[:4096],
            }
        elif h.target_kind == "symbol_neighbors" and snapshot.graph is not None:
            nid = snapshot.resolve_node_id(h.target_key)
            canon_key = h.target_key
            if nid is None and h.target_key.isdigit():
                nid = snapshot.resolve_node_id(int(h.target_key))
            if nid is None or snapshot.graph.dense_index(nid) is None:
                return ExpandedContextResult(
                    status="NOT_FOUND",
                    handle_token=token,
                    workspace_id=workspace_id,
                    generation=snapshot.generation,
                    snapshot_id=snapshot.snapshot_id,
                    target_kind=h.target_kind,
                    target_key=h.target_key,
                    payload={},
                    redacted=False,
                    reason="target_symbol_not_in_graph",
                    elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                )
            krow = snapshot.conn.execute(
                "SELECT symbol_key FROM nodes WHERE node_id = ?", (nid,)
            ).fetchone()
            if krow is not None and krow[0]:
                canon_key = str(krow[0])
            sem_rels: set[RelationFamily] = {
                RelationFamily.IMPORTS,
                RelationFamily.CALLS,
                RelationFamily.INHERITS,
                RelationFamily.UI_LINK,
                RelationFamily.HTTP_LINK,
                RelationFamily.ACCESSES_DATA,
                RelationFamily.TESTS,
            }
            nbrs = neighbors_for_node(
                snapshot.graph, nid, direction="both", relations=sem_rels, limit=24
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
            payload = {
                "neighbors": [
                    {
                        "symbol": nmap.get(n.dst_db_id, (str(n.dst_db_id), None))[0],
                        "file_path": nmap.get(n.dst_db_id, ("", None))[1],
                        "relation": n.relation_name,
                        "direction": n.direction,
                        "confidence": round(n.confidence, 4),
                    }
                    for n in nbrs
                ]
            }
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
        else:
            return ExpandedContextResult(
                status="NOT_FOUND",
                handle_token=token,
                workspace_id=workspace_id,
                generation=snapshot.generation,
                snapshot_id=snapshot.snapshot_id,
                target_kind=h.target_kind,
                target_key=h.target_key,
                payload={},
                redacted=False,
                reason="unsupported_target_kind_or_graph_unavailable",
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )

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

    def _prune(self, now: float) -> None:
        expired = [k for k, v in self._entries.items() if v.expires_at <= now]
        for k in expired:
            del self._entries[k]


def _split_base_stem(low_path: str) -> tuple[str, str, tuple[str, ...]]:
    idx = low_path.rfind("/")
    if idx < 0:
        base = low_path
        parents: tuple[str, ...] = ()
    else:
        base = low_path[idx + 1 :]
        parents = tuple(low_path[:idx].split("/"))
    dot = base.rfind(".")
    stem = base[:dot] if dot > 0 else base
    return base, stem, parents


_TEST_DIRS: frozenset[str] = frozenset({"test", "tests", "__tests__", "spec"})


def _infer_file_role(path: str, lang: str) -> str:
    low = path.lower()
    base, stem, parents = _split_base_stem(low)
    if (
        (parents and any(seg in _TEST_DIRS for seg in parents))
        or base.startswith("test_")
        or ".test." in base
    ):
        return "test"
    if base in _CONFIG_BASENAMES or base.endswith(".toml") or base.startswith("tsconfig"):
        return "config"
    if "route" in low or "router" in low:
        return "route"
    if "controller" in low or "handler" in low:
        return "controller"
    if "service" in low or "usecase" in low:
        return "service"
    if "model" in low or "schema" in low or "entit" in low:
        return "model"
    if lang in ("tsx", "jsx", "vue", "svelte") or "component" in low:
        return "ui_component"
    if stem in _GENERIC_HUB_STEMS:
        return "utility"
    return "module"


def _file_degree_total(snapshot: SnapshotHandle, file_node_id: int) -> int:
    if snapshot.graph is None:
        return 0
    dense = snapshot.graph.dense_index(file_node_id)
    if dense is None:
        return 0
    return int(snapshot.graph.out_degree(dense) + snapshot.graph.in_degree(dense))


def _escape_like_term(val: str) -> str:
    return val.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _collect_symbol_hits(
    snapshot: SnapshotHandle,
    tokens: tuple[str, ...] | list[str],
    *,
    explicit_symbols: tuple[str, ...],
    allow_partial_tokens: bool = True,
) -> dict[str, list[dict[str, Any]]]:
    by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    terms = [t for t in dict.fromkeys([*explicit_symbols[:16], *tokens[:12]]) if len(t) >= 3]
    if not terms:
        return by_file

    # 1. Single indexed exact lookup across all terms (uses idx_nodes_short_name / qualname).
    ph = ",".join("?" for _ in terms)
    rows = snapshot.conn.execute(
        f"SELECT node_id, qualname, short_name, subtype, file_path, line_start, line_end "
        f"FROM nodes WHERE +kind = ? AND file_path IS NOT NULL "
        f"AND (short_name IN ({ph}) OR qualname IN ({ph})) "
        f"ORDER BY file_path ASC, line_start ASC LIMIT 48",
        [int(NodeKind.SYMBOL), *terms, *terms],
    ).fetchall()
    term_set = set(terms)
    matched_terms: set[str] = set()
    for r in rows:
        sn = str(r["short_name"])
        qn = str(r["qualname"])
        if sn in term_set:
            matched_terms.add(sn)
        if qn in term_set:
            matched_terms.add(qn)
        fp = str(r["file_path"])
        entry = {
            "node_id": int(r["node_id"]),
            "qualname": qn,
            "short_name": sn,
            "subtype": str(r["subtype"]),
            "line_start": int(r["line_start"]),
            "line_end": int(r["line_end"]),
            "exact": True,
        }
        if (
            not any(e["node_id"] == entry["node_id"] for e in by_file[fp])
            and len(by_file[fp]) < 6
        ):
            by_file[fp].append(entry)

    # 2. Single combined LIKE fallback ONLY for explicit symbols that missed exact match,
    #    or (when FTS didn't already return rich hits) the top unmatched query terms.
    fallback_pool = [t for t in explicit_symbols[:8] if len(t) >= 3 and t not in matched_terms]
    if not fallback_pool and allow_partial_tokens:
        fallback_pool = [t for t in terms if t not in matched_terms][:4]
    if fallback_pool:
        clauses = " OR ".join("short_name LIKE ? ESCAPE '\\'" for _ in fallback_pool)
        like_params: list[Any] = [int(NodeKind.SYMBOL)]
        for t in fallback_pool:
            esc = t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like_params.append(f"%{esc}%")
        prows = snapshot.conn.execute(
            f"SELECT node_id, qualname, short_name, subtype, file_path, line_start, line_end "
            f"FROM nodes WHERE kind = ? AND file_path IS NOT NULL AND ({clauses}) "
            f"ORDER BY file_path ASC, line_start ASC LIMIT 24",
            like_params,
        ).fetchall()
        for r in prows:
            fp = str(r["file_path"])
            entry = {
                "node_id": int(r["node_id"]),
                "qualname": str(r["qualname"]),
                "short_name": str(r["short_name"]),
                "subtype": str(r["subtype"]),
                "line_start": int(r["line_start"]),
                "line_end": int(r["line_end"]),
                "exact": False,
            }
            if (
                not any(e["node_id"] == entry["node_id"] for e in by_file[fp])
                and len(by_file[fp]) < 6
            ):
                by_file[fp].append(entry)
    return by_file


def _fetch_file_meta_for_paths(
    snapshot: SnapshotHandle, paths: set[str] | list[str]
) -> dict[str, tuple[int, str, str, str]]:
    uniq = sorted({p for p in paths if p})
    if not uniq:
        return {}
    out: dict[str, tuple[int, str, str, str]] = {}
    for start in range(0, len(uniq), 400):
        chunk = uniq[start : start + 400]
        ph = ",".join("?" for _ in chunk)
        for r in snapshot.conn.execute(
            f"SELECT file_id, path, language, parse_status, sha256 FROM files WHERE path IN ({ph})",
            chunk,
        ).fetchall():
            out[str(r["path"])] = (
                int(r["file_id"]),
                str(r["language"]),
                str(r["parse_status"]),
                str(r["sha256"] or ""),
            )
    return out


def _fetch_file_node_ids_for_paths(
    snapshot: SnapshotHandle, paths: set[str] | list[str]
) -> dict[str, int]:
    uniq = sorted({p for p in paths if p})
    if not uniq:
        return {}
    out: dict[str, int] = {}
    for start in range(0, len(uniq), 400):
        chunk = uniq[start : start + 400]
        ph = ",".join("?" for _ in chunk)
        for r in snapshot.conn.execute(
            f"SELECT n.node_id, f.path FROM files f "
            f"JOIN nodes n ON n.file_id = f.file_id "
            f"WHERE f.path IN ({ph}) AND +n.kind = ?",
            [*chunk, int(NodeKind.FILE)],
        ).fetchall():
            out[str(r[1])] = int(r[0])
    return out


def _register_handle(
    expansion_store: Any,
    *,
    workspace_id: str,
    generation: int,
    snapshot_id: str,
    target_kind: str,
    target_key: str,
    label: str,
    principal_id: str | None,
    family_id: str | None = None,
) -> ExpansionHandle:
    if hasattr(expansion_store, "expand"):
        return expansion_store.register(  # type: ignore[no-any-return]
            workspace_id=workspace_id,
            generation=generation,
            snapshot_id=snapshot_id,
            target_kind=target_kind,
            target_key=target_key,
            label=label,
            principal_id=principal_id,
            family_id=family_id,
        )
    return expansion_store.register(  # type: ignore[no-any-return]
        workspace_id=workspace_id,
        generation=generation,
        snapshot_id=snapshot_id,
        target_kind=target_kind,
        target_key=target_key,
        label=label,
    )


def retrieve_task_context(
    snapshot: SnapshotHandle,
    processed: ProcessedInput,
    routing: RoutingDecision,
    expansion_store: ContextExpansionStore,
    *,
    workspace_id: str,
    freshness: str,
    dirty_count: int,
    limit: int = 10,
    use_graph: bool = True,
    include_excerpts: bool = False,
    force: bool = False,
    principal_id: str | None = None,
    session_scope: str = "",
    degraded_reasons: tuple[str, ...] = (),
    deadline_monotonic: float | None = None,
) -> TaskContextResult:
    """Retrieve task-aware context via lexical + symbol + hub-dampened ontology expansion."""
    t0 = time.perf_counter()
    cap = max(1, min(50, int(limit)))
    query = processed.normalized_query.strip()
    tokens = tokenize_query_terms(query)
    if not tokens and not processed.user_assertions.explicit_paths and (
        not processed.user_assertions.explicit_symbols
        and not processed.user_assertions.explicit_routes
    ):
        return TaskContextResult(
            workspace_id=workspace_id,
            snapshot_id=snapshot.snapshot_id,
            generation=snapshot.generation,
            freshness=freshness,
            dirty_count=dirty_count,
            routing=routing,
            items=(),
            related_tests=(),
            related_configs=(),
            dependencies_summary={"graph_enabled": use_graph, "seed_files": 0, "expanded": 0},
            uncertainties=("empty_or_non_informative_query",),
            coverage_limitations=degraded_reasons,
            degraded_reasons=degraded_reasons,
            input_summary=processed.to_compact_summary(),
            retrieval_mode="ontology_assisted" if use_graph else "lexical_only",
            status="NO_MATCH",
            truncated=False,
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    # Targeted SQLite queries instead of loading the full files/nodes tables on large repos.
    scores: dict[str, float] = defaultdict(float)
    reasons: dict[str, list[str]] = defaultdict(list)
    graph_ev: dict[str, list[dict[str, Any]]] = defaultdict(list)
    hub_flags: dict[str, bool] = {}

    def _add_reason(fp: str, msg: str) -> None:
        if msg not in reasons[fp] and len(reasons[fp]) < 6:
            reasons[fp].append(msg)

    # 2. Explicit user assertions (paths / symbols / routes).
    explicit_meta = _fetch_file_meta_for_paths(
        snapshot, list(processed.user_assertions.explicit_paths)
    )
    for ep in processed.user_assertions.explicit_paths:
        if ep in explicit_meta:
            scores[ep] += 3.0
            _add_reason(ep, "user_explicit_path")
    for er in processed.user_assertions.explicit_routes:
        esc_er = er.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        rrows = snapshot.conn.execute(
            "SELECT file_path, qualname FROM nodes "
            "WHERE kind = ? AND qualname LIKE ? ESCAPE '\\' LIMIT 8",
            (int(NodeKind.ROUTE), f"%{esc_er}%"),
        ).fetchall()
        for rr in rrows:
            if rr[0]:
                fp = str(rr[0])
                scores[fp] += 2.5
                _add_reason(fp, f"route_match:{rr[1]}")

    include_tests = routing.intent == TaskIntent.TESTING
    include_docs = routing.intent == TaskIntent.ARCHITECTURE_UNDERSTANDING
    is_exact_path_query = query in explicit_meta
    if is_exact_path_query:
        from ontograph.retrieval.lexical import LexicalSearchOutput

        lex = LexicalSearchOutput(query_terms=tokens, matched_term_fraction=1.0, exhausted=True)
    else:
        lex = run_fts_bm25(
            snapshot,
            query,
            limit=max(24, cap * 3),
            weights=WEIGHTED_BM25_WEIGHTS,
            include_tests=include_tests,
            include_docs=include_docs,
        )
    for rank_i, hit in enumerate(lex.hits, start=1):
        scores[hit.path] += 1.5 * hit.norm_score + 0.5 / (1.0 + 0.1 * rank_i)
        fields = ",".join(hit.matched_fields) if hit.matched_fields else "body"
        _add_reason(hit.path, f"lexical_bm25[{fields}]")

    sym_hits = _collect_symbol_hits(
        snapshot,
        () if is_exact_path_query else tokens,
        explicit_symbols=processed.user_assertions.explicit_symbols,
        allow_partial_tokens=(not is_exact_path_query and len(lex.hits) < 3),
    )
    for fp, syms in sym_hits.items():
        has_exact = any(s["exact"] for s in syms)
        scores[fp] += 1.6 if has_exact else 0.75
        tag = "" if has_exact else "(partial)"
        _add_reason(fp, f"symbol_match:{syms[0]['short_name']}{tag}")

    # 5. Path/directory & task-role relevance heuristic (FTS already indexes path w/ weight 3.0;
    #    run at most ONE combined SQL path scan when FTS + symbols found fewer than 3 hits).
    tok_list = [t.lower() for t in tokens if len(t) >= 3]
    if tok_list and len(scores) < 3:
        p_terms = tok_list[:4]
        p_clauses = " OR ".join("LOWER(path) LIKE ? ESCAPE '\\'" for _ in p_terms)
        p_params = [f"%{_escape_like_term(t)}%" for t in p_terms]
        for pr in snapshot.conn.execute(
            f"SELECT path FROM files WHERE ({p_clauses}) LIMIT 24",
            p_params,
        ).fetchall():
            scores.setdefault(str(pr[0]), 0.0)
    file_meta = dict(explicit_meta)
    file_meta.update(_fetch_file_meta_for_paths(snapshot, set(scores.keys())))
    for fp in list(scores.keys()):
        if fp not in file_meta:
            del scores[fp]
            continue
        _fid, lang, _ps, _fsha = file_meta[fp]
        low_fp = fp.lower()
        if tok_list:
            path_matches = sum(1 for t in tok_list if t in low_fp)
            if path_matches:
                scores[fp] += min(1.2, 0.35 * path_matches)
                _add_reason(fp, f"path_token_match:{path_matches}")
        role = _infer_file_role(fp, lang)
        if routing.intent == TaskIntent.TESTING and role == "test":
            scores[fp] += 0.6
            _add_reason(fp, "role_bonus:test")
        elif routing.intent == TaskIntent.FEATURE_IMPLEMENTATION and role in (
            "route",
            "controller",
            "service",
            "model",
            "ui_component",
        ):
            scores[fp] += 0.25
        elif routing.intent == TaskIntent.ARCHITECTURE_UNDERSTANDING and role in (
            "route",
            "config",
            "service",
        ):
            scores[fp] += 0.3

    # 6. Optional ontology-assisted hub-dampened graph neighborhood expansion.
    top_for_seeds = [fp for fp, _sc in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:8]]
    file_node_ids = _fetch_file_node_ids_for_paths(snapshot, top_for_seeds)
    seed_files = [fp for fp in top_for_seeds if fp in file_node_ids]
    expanded_count = 0
    truncated = False
    if (
        use_graph
        and snapshot.graph is not None
        and seed_files
        and (deadline_monotonic is None or time.monotonic() < deadline_monotonic)
    ):
        seed_nids = [file_node_ids[fp] for fp in seed_files]
        # Include top symbol nodes in seed files so symbol-level CALLS/UI_LINK/HTTP_LINK expand!
        for fp in seed_files[:6]:
            for s in sym_hits.get(fp, ())[:2]:
                seed_nids.append(int(s["node_id"]))
        expand_rels: set[RelationFamily] = {
            RelationFamily.IMPORTS,
            RelationFamily.CALLS,
            RelationFamily.INHERITS,
            RelationFamily.UI_LINK,
            RelationFamily.HTTP_LINK,
            RelationFamily.ACCESSES_DATA,
            RelationFamily.TESTS,
        }
        steps = bounded_traverse(
            snapshot.graph,
            seed_nids,
            depth=2,
            direction="both",
            relations=expand_rels,
            max_nodes=96,
            max_edges=512,
            per_node_fanout=24,
        )
        step_ids = sorted({st.db_node_id for st in steps})
        if step_ids:
            ph = ",".join("?" for _ in step_ids)
            nid_to_info = {
                int(r[0]): (str(r[1]), str(r[2]))
                for r in snapshot.conn.execute(
                    f"SELECT node_id, file_path, qualname FROM nodes "
                    f"WHERE node_id IN ({ph}) AND file_path IS NOT NULL",
                    step_ids,
                ).fetchall()
            }
            missing_meta_paths = {fp for fp, _q in nid_to_info.values() if fp not in file_meta}
            if missing_meta_paths:
                file_meta.update(_fetch_file_meta_for_paths(snapshot, missing_meta_paths))
                file_node_ids.update(_fetch_file_node_ids_for_paths(snapshot, missing_meta_paths))
            for st in steps:
                info = nid_to_info.get(st.db_node_id)
                if not info:
                    continue
                dst_fp, dst_q = info
                if dst_fp not in file_meta:
                    continue
                deg = _file_degree_total(snapshot, file_node_ids.get(dst_fp, -1))
                is_generic_hub = (
                    PurePosixPath(dst_fp.lower()).stem in _GENERIC_HUB_STEMS
                    and dst_fp not in scores
                )
                damp = 1.0
                if deg > 10:
                    damp /= math.sqrt(1.0 + deg / 10.0)
                    hub_flags[dst_fp] = True
                if is_generic_hub:
                    damp *= 0.35
                    hub_flags[dst_fp] = True
                # Role filter: keep tests in related_tests unless TESTING intent.
                dst_role = _infer_file_role(dst_fp, file_meta[dst_fp][1])
                if dst_role == "test" and routing.intent != TaskIntent.TESTING:
                    graph_ev[dst_fp].append(
                        {
                            "relation": st.relation_name,
                            "hop": st.hop,
                            "symbol": dst_q,
                            "confidence": round(st.confidence, 4),
                        }
                    )
                    continue
                boost = (0.85 if st.hop == 1 else 0.40) * st.confidence * damp
                if dst_fp not in scores:
                    expanded_count += 1
                    scores[dst_fp] += boost
                else:
                    # Diminishing marginal bonus so repeated edges from one seed cannot dwarf BM25
                    scores[dst_fp] = min(scores[dst_fp] + boost * 0.25, scores[dst_fp] + 0.5)
                _add_reason(dst_fp, f"graph_hop{st.hop}:{st.relation_name}")
                if len(graph_ev[dst_fp]) < 4:
                    graph_ev[dst_fp].append(
                        {
                            "relation": st.relation_name,
                            "hop": st.hop,
                            "symbol": dst_q,
                            "confidence": round(st.confidence, 4),
                        }
                    )

    # 7. Collect related tests & configs (never crowding out top implementation files).
    related_tests: list[dict[str, Any]] = []
    seen_t: set[str] = set()
    top_impl_paths = [
        fp
        for fp, _sc in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[: cap * 2]
        if _infer_file_role(fp, file_meta[fp][1]) != "test"
    ]
    for tp in list(graph_ev.keys()):
        if (
            tp in file_meta
            and _infer_file_role(tp, file_meta[tp][1]) == "test"
            and tp not in seen_t
        ):
            seen_t.add(tp)
            related_tests.append({"path": tp, "evidence_kind": "verified_graph_edge"})
    stems: list[str] = []
    impl_set: set[str] = set()
    for fp in top_impl_paths[:6]:
        _base, stem, _parents = _split_base_stem(fp.lower())
        if len(stem) >= 3 and stem not in stems:
            stems.append(stem)
            impl_set.add(fp)
    if stems and len(related_tests) < 10:
        import re as _re

        clean_stems = [
            "".join(_re.findall(r"[0-9A-Za-z_]+", s)) for s in stems
        ]
        clean_stems = [cs for cs in clean_stems if len(cs) >= 3]
        trows: list[Any] = []
        if clean_stems:
            fts_q = (
                "path:("
                + " OR ".join(f'"{cs}"' for cs in clean_stems)
                + ') AND path:("test" OR "tests" OR "spec")'
            )
            try:
                trows = snapshot.conn.execute(
                    "SELECT f.path FROM fts_files JOIN files f ON f.file_id = fts_files.rowid "
                    "WHERE fts_files MATCH ? ORDER BY f.path ASC LIMIT 24",
                    (fts_q,),
                ).fetchall()
            except Exception:
                trows = []
        if not trows and not is_exact_path_query:
            s_clauses = " OR ".join("LOWER(path) LIKE ? ESCAPE '\\'" for _ in stems)
            s_params = [f"%{_escape_like_term(s)}%" for s in stems]
            trows = snapshot.conn.execute(
                f"SELECT path FROM files WHERE ({s_clauses}) "
                "AND (LOWER(path) LIKE '%test_%' OR LOWER(path) LIKE '%.test.%' "
                "OR LOWER(path) LIKE '%/tests/%' OR LOWER(path) LIKE 'tests/%' "
                "OR LOWER(path) LIKE '%/test/%' OR LOWER(path) LIKE 'test/%' "
                "OR LOWER(path) LIKE '%__tests__%' OR LOWER(path) LIKE '%/spec/%') "
                "ORDER BY path ASC LIMIT 24",
                s_params,
            ).fetchall()
        for tr in trows:
            cand_fp = str(tr[0])
            if cand_fp in seen_t or cand_fp in impl_set:
                continue
            _cb, cand_stem, _cp = _split_base_stem(cand_fp.lower())
            if any(st in cand_stem for st in stems):
                seen_t.add(cand_fp)
                related_tests.append({"path": cand_fp, "evidence_kind": "heuristic_name_match"})
                if len(related_tests) >= 10:
                    break

    # Fast indexed lookup for root-level manifests first; nested scan only if none exist.
    cfg_names = sorted(_CONFIG_BASENAMES)
    cfg_ph = ",".join("?" for _ in cfg_names)
    related_configs = [
        str(r[0])
        for r in snapshot.conn.execute(
            f"SELECT path FROM files WHERE path IN ({cfg_ph}) ORDER BY path ASC LIMIT 8",
            cfg_names,
        ).fetchall()
    ]
    if not related_configs:
        cfg_clauses = " OR ".join("LOWER(path) LIKE ?" for _ in cfg_names)
        for r in snapshot.conn.execute(
            f"SELECT path FROM files WHERE ({cfg_clauses}) ORDER BY path ASC LIMIT 8",
            [f"%/{name}" for name in cfg_names],
        ).fetchall():
            related_configs.append(str(r[0]))

    # 8. Rank, dampen hub scores once more against direct matches, build items + handles.
    ranked_paths = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    if len(ranked_paths) > cap:
        truncated = True
    items: list[TaskContextItem] = []
    handles: list[ExpansionHandle] = []

    selected_by_path: dict[str, Any] = {}
    if include_excerpts and ranked_paths:
        from ontograph.context_packing.selection import query_identifiers, select_spans

        cand_paths = [fp for fp, _sc in ranked_paths[:5]]
        q_terms = {t.lower() for t in tokenize_query_terms(query)}
        q_ids = query_identifiers(query) | set(processed.user_assertions.explicit_symbols)
        rank_map = {fp: idx for idx, (fp, _sc) in enumerate(ranked_paths[:5], start=1)}
        for sp_sel in select_spans(
            snapshot,
            cand_paths,
            q_terms,
            {},
            identifiers=q_ids,
            ranks=rank_map,
            fallback_paths=set(cand_paths[:2]),
            prefer_tests=(routing.intent == TaskIntent.TESTING),
        ):
            selected_by_path.setdefault(sp_sel.path, sp_sel)

    tc_family_id = (
        expansion_store.new_family_id() if hasattr(expansion_store, "new_family_id") else None
    )
    scope_fam = f"scope:{session_scope}" if session_scope else ""
    for idx, (fp, sc) in enumerate(ranked_paths[:cap], start=1):
        _fid, lang, _ps, fsha = file_meta[fp]
        role = _infer_file_role(fp, lang)
        excerpt: str | None = None
        ex_red = False
        ex_ls = 1
        ex_le = 0
        ex_eof = False
        if include_excerpts and idx <= 5:
            sel = selected_by_path.get(fp)
            per_item_bytes = 3200 if idx == 1 else (2200 if idx == 2 else 1400)
            if sel is not None:
                r_ls, r_le, r_txt, r_red, _r_comp, r_whole = sel.render(
                    per_item_bytes,
                    expand_short_lines=25,
                    expand_short_bytes=900,
                )
                already_delivered = (
                    not force
                    and bool(scope_fam)
                    and bool(r_txt)
                    and hasattr(expansion_store, "_was_sent")
                    and bool(
                        expansion_store._was_sent(
                            workspace_id,
                            snapshot.snapshot_id,
                            fp,
                            r_ls,
                            r_le,
                            principal_id,
                            fsha,
                            family_id=scope_fam,
                        )
                    )
                )
                if already_delivered:
                    _add_reason(fp, "already_sent")
                elif r_txt:
                    excerpt = r_txt
                    ex_red = r_red
                    ex_ls = r_ls
                    ex_le = r_le
                    ex_eof = r_whole
            else:
                fallback_end = 60 if idx == 1 else 30
                already_delivered = (
                    not force
                    and bool(scope_fam)
                    and hasattr(expansion_store, "_was_sent")
                    and bool(
                        expansion_store._was_sent(
                            workspace_id,
                            snapshot.snapshot_id,
                            fp,
                            1,
                            fallback_end,
                            principal_id,
                            fsha,
                            family_id=scope_fam,
                        )
                    )
                )
                if already_delivered:
                    _add_reason(fp, "already_sent")
                else:
                    try:
                        sl = snapshot.read_source(fp, line_start=1, line_end=fallback_end)
                        raw_lines = (sl.text or "").splitlines()
                        if raw_lines:
                            ex_txt, rc, _ = redact_production_text("\n".join(raw_lines))
                            excerpt = ex_txt
                            ex_red = rc > 0
                            ex_ls = 1
                            ex_le = len(raw_lines)
                            ex_eof = len(raw_lines) < fallback_end
                    except Exception:
                        excerpt = None
        handle = _register_handle(
            expansion_store,
            workspace_id=workspace_id,
            generation=snapshot.generation,
            snapshot_id=snapshot.snapshot_id,
            target_kind="file_detail",
            target_key=fp,
            label=f"Details for {fp}",
            principal_id=principal_id,
            family_id=tc_family_id,
        )
        handles.append(handle)
        items.append(
            TaskContextItem(
                rank=idx,
                path=fp,
                language=lang,
                role=role,
                score=round(sc, 4),
                reasons=tuple(reasons[fp]),
                symbols=tuple(sym_hits.get(fp, ())[:4]),
                graph_evidence=tuple(graph_ev.get(fp, ())[:4]),
                source_excerpt=excerpt,
                excerpt_redacted=ex_red,
                hub_dampened=bool(hub_flags.get(fp, False)),
                expansion_token=handle.token,
                excerpt_line_start=ex_ls,
                excerpt_line_end=ex_le,
                excerpt_sha256=fsha,
                excerpt_eof=ex_eof,
            )
        )

    uncertainties: list[str] = []
    limitations: list[str] = list(degraded_reasons)
    if not items:
        uncertainties.append("no_relevant_files_matched_query")
    elif lex.matched_term_fraction < 0.35:
        uncertainties.append(
            f"low_lexical_term_coverage:{round(lex.matched_term_fraction, 2)}"
        )
    if routing.is_ambiguous:
        uncertainties.append(f"ambiguous_mixed_intents:{','.join(routing.mixed_intents)}")
    if not snapshot.structural_ready or snapshot.graph is None:
        limitations.append("structural_graph_unavailable")
    if freshness != "verified":
        limitations.append(f"index_freshness:{freshness}(dirty={dirty_count})")

    status = "OK" if items else "NO_MATCH"
    return TaskContextResult(
        workspace_id=workspace_id,
        snapshot_id=snapshot.snapshot_id,
        generation=snapshot.generation,
        freshness=freshness,
        dirty_count=dirty_count,
        routing=routing,
        items=tuple(items),
        related_tests=tuple(related_tests[:10]),
        related_configs=tuple(related_configs),
        dependencies_summary={
            "graph_enabled": use_graph,
            "seed_files": len(seed_files),
            "expanded_files": expanded_count,
        },
        uncertainties=tuple(uncertainties),
        coverage_limitations=tuple(dict.fromkeys(limitations)),
        expansion_handles=tuple(handles),
        bug_ranking_meta=None,
        degraded_reasons=degraded_reasons,
        input_summary=processed.to_compact_summary(),
        retrieval_mode="ontology_assisted" if use_graph else "lexical_only",
        status=status,
        truncated=truncated,
        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
    )


__all__ = ["ContextExpansionStore", "retrieve_task_context"]
