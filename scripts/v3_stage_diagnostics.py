#!/usr/bin/env python3
"""Phase A & L offline 17-stage diagnostic harness for OntoGraph V3 corrective engineering.

Strictly an offline developer/evaluation script — never imported by production `src/ontograph/`.
Captures all 17 pipeline stages, forced-input Experiments A-E, and multi-cohort metrics
(Group A regressions, Group B ntfy failure reproduction + 10 variants + paraphrases,
Group C held-out untouched repos, Group D adversarial/negative cases).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_expand_context, handle_find_symbol, handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import ExpandContextArgs, FindSymbolArgs, LocateBugArgs
from ontograph.retrieval.source_classifier import SourceCategory
from ontograph.snapshots import SnapshotHandle, pin_snapshot
from ontograph.v3 import GNNFusionMode, V3Config
from ontograph.v3.aux_store import V3AuxIndex
from ontograph.v3.engine import run_v3_locate_bug
from ontograph.v3.packer import pack_and_render_evidence
from ontograph.v3.retrieval import RankedSymbolCandidate, RetrievalResult, parse_intent
from ontograph.v3.tracer import (
    TracedBranch,
    TracedStep,
    TraceResult,
    slice_symbol_body,
    trace_causal_evidence,
)

# ---------------------------------------------------------------------------
# Benchmark Fixtures (Evaluation-Only — Never Referenced by `src/ontograph/`)
# ---------------------------------------------------------------------------

NTFY_PRIMARY_PROMPT = (
    "After a WebSocket reconnect, the web app shows duplicate desktop notifications "
    "for messages that were already received. Identify the mechanism, affected files "
    "and functions, and execution path using exact source evidence. Work read-only."
)

NTFY_QUERY_VARIANTS: list[tuple[str, str]] = [
    ("v01_primary", NTFY_PRIMARY_PROMPT),
    (
        "v02_short_reconnect",
        "Web app displays duplicate desktop notifications after reconnecting to the server. "
        "Find the root cause across frontend and backend.",
    ),
    (
        "v03_since_replay",
        "When the browser WebSocket disconnects and reconnects with since=lastMessageId, "
        "previously shown notifications reappear as duplicate desktop alerts.",
    ),
    (
        "v04_same_second_burst",
        "Multiple messages published within the same second trigger duplicate desktop "
        "notifications in the web UI after a brief WebSocket drop.",
    ),
    (
        "v05_dedup_failure",
        "Why does client-side notification deduplication fail when the server replays "
        "recent messages after WebSocket reconnect?",
    ),
    (
        "v06_ws_cursor",
        "Trace how the web client restores the last subscription message id on WebSocket "
        "reconnect, how the server queries cached messages, and why a duplicate desktop "
        "notification is shown.",
    ),
    (
        "v07_indexeddb_delete",
        "Replayed messages after reconnect are deleted and re-added in the web client, "
        "firing duplicate desktop notifications. Explain both server replay and client handling.",
    ),
    (
        "v08_sqlite_marker",
        "Investigate message replay after a marker id in SQLite cache and why the web "
        "frontend notifies the user twice for an already received notification.",
    ),
    (
        "v09_paraphrase_casual",
        "My browser keeps popping up the same desktop notification twice whenever my wifi "
        "blips and the websocket reconnects. Where in the frontend and server does this happen?",
    ),
    (
        "v10_paraphrase_strict",
        "A subscribed topic receives two events quickly; after WebSocket reconnection, "
        "an earlier event is replayed by the server and shown again as a new desktop "
        "notification instead of being ignored. Cite exact code.",
    ),
]

NTFY_TARGET_FILES: tuple[str, ...] = (
    "web/src/app/ConnectionManager.js",
    "web/src/app/Connection.js",
    "server/server.go",
    "message/cache.go",
    "message/cache_sqlite.go",
    "web/src/components/hooks.js",
    "web/src/app/SubscriptionManager.js",
    "web/src/app/Notifier.js",
)

NTFY_TARGET_SYMS: tuple[tuple[str, str], ...] = (
    ("web/src/app/ConnectionManager.js", "ConnectionManager.refresh"),
    ("web/src/app/Connection.js", "Connection.start"),
    ("web/src/app/Connection.js", "Connection.wsUrl"),
    ("server/server.go", "sendOldMessages"),
    ("message/cache.go", "MessagesAfterMarker"),
    ("message/cache_sqlite.go", "sqliteSelectMessagesSinceIDQuery"),
    ("web/src/components/hooks.js", "handleNotification"),
    ("web/src/app/SubscriptionManager.js", "SubscriptionManager.addNotification"),
    ("web/src/app/SubscriptionManager.js", "SubscriptionManager.deleteNotificationBySequenceId"),
    ("web/src/app/SubscriptionManager.js", "SubscriptionManager.notify"),
    ("web/src/app/Notifier.js", "Notifier.notify"),
)

NTFY_DECISIVE_STATEMENTS: dict[str, list[str]] = {
    "cursor_restore": ["subscription.last"],
    "ws_reconnect_since": ["since=${this.since}"],
    "replay_marker_fn": ["MessagesAfterMarker"],
    "same_second_sql": ["time >= ?3 AND id <> ?2"],
    "delete_by_seq": ["deleteNotificationBySequenceId"],
    "id_exists_check": ["this.db.notifications.get(notification.id)"],
    "reinsert_add": ["this.db.notifications.add("],
    "desktop_notify": ["subscriptionManager.notify("],
}

MEALIE_CHECKS: dict[str, list[str]] = {
    "M1_route_entry": ["def patch_one(", "self.service.patch_one"],
    "M2_sparse_dump": ["exclude_unset=True", "self.group_recipes.patch"],
    "M3_full_merge": [
        "model_validate(entry).model_dump()",
        "entry_as_dict.update(new_data)",
        "return self.update(",
    ],
    "M4_repo_commit": ["entry.update(session=self.session, **new_data)", "self.session.commit()"],
    "M5_base_reinit": ["self.__init__(*args, **kwargs)"],
    "M6_child_reconstruct_and_cascade": [
        "RecipeIngredientModel(",
        "Note(",
        'cascade="all, delete-orphan"',
    ],
}

MEMOS_CHECKS: dict[str, list[str]] = {
    "S1_ui_submit": ["createIdentityProvider("],
    "S1_ui_blocks_empty_scopes": ["normalizeScopes(oauth2Scopes).length === 0"],
    "S1_ui_blocks_empty_secret": ['oauth2Config.clientSecret.trim() === ""'],
    "S1_api_calls_validate": ["identityprovider.Validate("],
    "S1_core_validate_scopes_no_secret": [
        "validateOAuth2Config(",
        "for i, scope := range config.Scopes",
    ],
    "S2_signin_dispatches_sso_newidp": ["s.resolveSSOIdentity(", "oauth2.NewIdentityProvider("],
    "S2_ctor_rejects_empty_secret": [
        '"clientSecret", config.ClientSecret',
        "is empty but required",
    ],
}


def _estimate_tokens(text: str) -> dict[str, Any]:
    raw_bytes = len(text.encode("utf-8", errors="ignore"))
    out: dict[str, Any] = {
        "utf8_bytes": raw_bytes,
        "byte_est_tokens": max(1, (raw_bytes + 3) // 4),
        "tokenizer_tokens": None,
        "tokenizer_name": None,
    }
    try:
        import tiktoken  # type: ignore[import-not-found]

        enc = tiktoken.get_encoding("o200k_base")
        out["tokenizer_tokens"] = len(enc.encode(text))
        out["tokenizer_name"] = "tiktoken:o200k_base"
    except Exception:
        pass
    return out


def grade_statements(text: str, checks: dict[str, list[str]]) -> dict[str, Any]:
    per = {cid: all(n in text for n in needles) for cid, needles in checks.items()}
    passed = sum(1 for v in per.values() if v)
    return {
        "passed": passed,
        "total": len(checks),
        "rate": round(passed / max(1, len(checks)), 4),
        "checks": per,
    }


def _recall_at_k(ranked: list[str], targets: set[str], k: int) -> float:
    if not targets:
        return 0.0
    hits = sum(1 for t in targets if t in ranked[:k])
    return round(hits / len(targets), 4)


def capture_17_stage_trace(
    snap: SnapshotHandle,
    *,
    query: str,
    target_files: tuple[str, ...] = (),
    target_syms: tuple[tuple[str, str], ...] = (),
    statement_checks: dict[str, list[str]] | None = None,
    gnn_mode: GNNFusionMode = "adaptive",
    max_bytes: int = 4800,
) -> dict[str, Any]:
    """Capture all 17 pipeline stages for one query without modifying production behavior."""
    cfg = V3Config(v3_engine=True, v3_use_gnn=(gnn_mode != "off"), v3_gnn_mode=gnn_mode)
    t0 = time.perf_counter()
    res = run_v3_locate_bug(snap, query=query, max_bytes=max_bytes, config=cfg)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    ret = res.retrieval
    tr = res.trace
    pk = res.packed
    intent = ret.intent
    gdiag = ret.gnn_diagnostics.to_dict()

    post_files = [fc.file_path for fc in ret.file_candidates]
    pre_files_sorted = sorted(
        ret.file_candidates,
        key=lambda fc: (-fc.rrf_score, fc.file_path),
    )
    pre_files = [fc.file_path for fc in pre_files_sorted]

    post_syms = [
        f"{sc.symbol.file_path}:{sc.symbol.short_name}" for sc in ret.all_symbol_candidates
    ]
    pre_promo_syms = [
        f"{sc.symbol.file_path}:{sc.symbol.short_name}"
        for sc in ret.all_symbol_candidates
        if any(ch != "file_role_promote" for ch in sc.channel_ranks)
    ]

    tfile_set = set(target_files)
    tsym_set = {f"{fp}:{sn.split('.')[-1]}" for fp, sn in target_syms}

    rendered_spans = [
        {
            "file": s.file_path,
            "symbol": s.symbol_qualname,
            "lines": f"L{s.line_start}-L{s.line_end}",
            "tag": s.tag,
        }
        for s in res.delivered_spans
    ]
    unique_rendered_files = {s.file_path for s in res.delivered_spans}
    irrelevant_spans = (
        sum(1 for s in res.delivered_spans if s.file_path not in tfile_set) if tfile_set else 0
    )
    irr_pct = (
        round(irrelevant_spans / max(1, len(res.delivered_spans)), 4) if tfile_set else None
    )

    cov = (
        grade_statements(res.markdown, statement_checks)
        if statement_checks
        else {"passed": 0, "total": 0, "rate": None, "checks": {}}
    )

    return {
        "stage_01_raw_query": query,
        "stage_02_parsed_intent": {
            "mode": intent.mode,
            "cleaned_query": intent.cleaned_query,
            "anchors": list(intent.anchors),
            "has_concurrency_cue": intent.has_concurrency_cue,
            "has_validation_cue": intent.has_validation_cue,
            "wants_schema": intent.wants_schema_or_type,
            "wants_tests": intent.wants_tests,
        },
        "stage_03_symptoms_ops_constraints": {
            "symptoms": list(intent.symptoms),
            "operations": list(intent.operations),
            "constraints": list(intent.constraints),
            "temporal_constraints": list(getattr(intent, "temporal_constraints", ())),
            "instruction_clauses": list(getattr(intent, "instruction_clauses", ())),
        },
        "stage_04_files_pre_gnn": {
            "top15": pre_files[:15],
            "recall_at_1": _recall_at_k(pre_files, tfile_set, 1),
            "recall_at_5": _recall_at_k(pre_files, tfile_set, 5),
            "recall_at_10": _recall_at_k(pre_files, tfile_set, 10),
            "recall_at_20": _recall_at_k(pre_files, tfile_set, 20),
        },
        "stage_05_files_post_gnn": {
            "top15": post_files[:15],
            "recall_at_1": _recall_at_k(post_files, tfile_set, 1),
            "recall_at_5": _recall_at_k(post_files, tfile_set, 5),
            "recall_at_10": _recall_at_k(post_files, tfile_set, 10),
            "recall_at_20": _recall_at_k(post_files, tfile_set, 20),
            "gnn_diagnostics": gdiag,
        },
        "stage_06_symbols_pre_promotion": {
            "count": len(pre_promo_syms),
            "top15": pre_promo_syms[:15],
            "recall_at_10": _recall_at_k(pre_promo_syms, tsym_set, 10),
            "recall_at_20": _recall_at_k(pre_promo_syms, tsym_set, 20),
        },
        "stage_07_symbols_post_promotion": {
            "count": len(post_syms),
            "top15": post_syms[:15],
            "recall_at_1": _recall_at_k(post_syms, tsym_set, 1),
            "recall_at_5": _recall_at_k(post_syms, tsym_set, 5),
            "recall_at_10": _recall_at_k(post_syms, tsym_set, 10),
            "recall_at_20": _recall_at_k(post_syms, tsym_set, 20),
        },
        "stage_08_selected_seeds": {
            str(si): [f"{c.symbol.file_path}:{c.symbol.qualname}" for c in cands[:8]]
            for si, cands in ret.symbol_seeds_by_symptom.items()
        },
        "stage_09_explored_stats": {
            "states_explored": tr.states_explored,
            "edges_scanned": tr.edges_scanned,
            "bodies_parsed": tr.bodies_parsed,
            "bytes_read": tr.bytes_read,
            "limit_reasons": list(tr.limit_reasons),
        },
        "stage_10_candidate_branches": [
            {
                "branch_id": b.branch_id,
                "symptom_idx": b.symptom_idx,
                "score": b.score,
                "status": b.status,
                "steps": [f"{s.symbol.qualname}({s.symbol.file_path})" for s in b.steps],
            }
            for b in tr.branches[:8]
        ],
        "stage_11_selected_groups": [
            {
                "group_id": g.group_id,
                "symptom_idx": g.symptom_idx,
                "priority": g.priority,
                "is_alt": g.is_alternative,
                "span_count": len(g.spans),
            }
            for g in pk.evidence_set.groups
        ],
        "stage_12_13_sliced_spans": [
            {
                "file": sp.file_path,
                "symbol": sp.symbol_qualname,
                "lines": f"L{sp.line_start}-L{sp.line_end}",
                "complete": sp.is_complete_body,
                "bytes": len(sp.text.encode("utf-8", errors="ignore")),
            }
            for b in tr.branches[:4]
            for st in b.steps
            for sp in (*st.spans, *st.companion_spans)
        ][:24],
        "stage_14_15_rendered": {
            "sizing": _estimate_tokens(res.markdown),
            "delivered_spans": rendered_spans,
            "unique_files": sorted(unique_rendered_files),
            "irrelevant_span_rate": irr_pct,
            "elapsed_ms": elapsed_ms,
        },
        "stage_16_expansion_availability": {
            "next_actions": list(pk.evidence_set.next_actions),
            "expansion_candidates_count": len(getattr(pk, "expansion_candidates", ())),
        },
        "stage_17_coverage_and_status": {
            "status": res.status,
            "obligations_derived": list(pk.obligations_derived),
            "obligations_covered": list(pk.obligations_covered),
            "gaps": list(pk.evidence_set.gaps),
            "decisive_statements": cov,
            "torch_imported": "torch" in sys.modules,
        },
        "rendered_markdown": res.markdown,
    }


def run_forced_experiments(
    snap: SnapshotHandle,
    *,
    query: str,
    target_files: tuple[str, ...],
    target_syms: tuple[tuple[str, str], ...],
    statement_checks: dict[str, list[str]],
) -> dict[str, Any]:
    """Run controlled diagnostic Experiments A-E on one snapshot (diagnostic-only)."""
    intent = parse_intent(query)
    with V3AuxIndex.open_for_snapshot(snap) as aux:
        base = run_v3_locate_bug(
            snap,
            query=query,
            max_bytes=4800,
            config=V3Config(v3_engine=True, v3_use_gnn=True, v3_gnn_mode="adaptive"),
        )

        # Build forced known-symbol candidates
        forced_syms: list[RankedSymbolCandidate] = []
        target_roles: dict[str, str] = {}
        for fp, sn in target_syms:
            short = sn.split(".")[-1]
            row = aux.conn.execute(
                "SELECT * FROM v3_symbols_meta WHERE file_path = ? "
                "AND (qualname = ? OR short_name = ?) LIMIT 1",
                (fp, sn, short),
            ).fetchone()
            if row is not None:
                sref = aux._row_to_symbol_ref(row)
                target_roles[f"{fp}:{short}"] = sref.symbol_role
                forced_syms.append(
                    RankedSymbolCandidate(
                        symbol=sref,
                        source_category=SourceCategory.PRODUCTION,
                        rrf_score=0.2,
                        combined_score=0.25,
                    )
                )

        # Exp A: Survival of target symbols inside actual retrieval symbol pool
        pool_set = {
            (c.symbol.file_path, c.symbol.short_name)
            for c in base.retrieval.all_symbol_candidates
        }
        exp_a_survived = [
            f"{fp}:{sn.split('.')[-1]}"
            for fp, sn in target_syms
            if (fp, sn.split(".")[-1]) in pool_set
        ]

        # Exp B: Forced symbols -> tracer + packer
        forced_ret = RetrievalResult(
            intent=intent,
            file_candidates=base.retrieval.file_candidates,
            all_symbol_candidates=forced_syms,
            symbol_seeds_by_symptom={0: forced_syms},
            retrieval_ms=0.0,
            gnn_ms=0.0,
            gnn_active=False,
            semantic_active=False,
        )
        tr_b = trace_causal_evidence(snap, aux, forced_ret, enable_trace=True, enable_slicer=True)
        pk_b = pack_and_render_evidence(snap, tr_b, intent, max_bytes=4800)

        # Exp C: Forced symbols -> slicer only
        fcache: dict[str, tuple[list[str], str]] = {}
        bstate = {"bodies_parsed": 0, "bytes_read": 0, "byte_limit_hit": 0}
        q_terms = frozenset(t.lower() for t in intent.cleaned_query.split() if len(t) >= 3)
        sliced_all: list[str] = []
        for sc in forced_syms:
            for sp in slice_symbol_body(
                snap, sc.symbol, query_terms=q_terms, file_cache=fcache, budget_state=bstate
            ):
                sliced_all.append(sp.text)

        # Exp D: Forced 2-layer spans -> packer at 4,800 B
        steps_be: list[TracedStep] = []
        steps_fe: list[TracedStep] = []
        for sc in forced_syms:
            sps = slice_symbol_body(
                snap, sc.symbol, query_terms=q_terms, file_cache=fcache, budget_state=bstate
            )
            st = TracedStep(
                symbol=sc.symbol,
                concrete_receiver="",
                role=sc.symbol.symbol_role,
                relation_from_prev="seed",
                binding_status="verified",
                spans=sps,
            )
            if sc.symbol.file_path.startswith("web/"):
                steps_fe.append(st)
            else:
                steps_be.append(st)
        tr_d = TraceResult(
            branches=[
                TracedBranch(
                    branch_id="be",
                    symptom_idx=0,
                    steps=steps_be,
                    bindings=[],
                    facts=[],
                    limitations=[],
                    score=1.0,
                    status="verified",
                ),
                TracedBranch(
                    branch_id="fe",
                    symptom_idx=1,
                    steps=steps_fe,
                    bindings=[],
                    facts=[],
                    limitations=[],
                    score=1.0,
                    status="verified",
                ),
            ],
            unresolved_items=[],
            limit_reasons=[],
            states_explored=2,
            edges_scanned=0,
            bodies_parsed=len(forced_syms),
            bytes_read=0,
            trace_ms=0.0,
        )
        intent_2 = parse_intent(
            "Server replays cached messages after marker. "
            "Web client displays duplicate desktop notification after reconnect."
        )
        pk_d = pack_and_render_evidence(snap, tr_d, intent_2, max_bytes=4800)

        return {
            "exp_a_symbol_survival": {
                "survived": len(exp_a_survived),
                "total_targets": len(target_syms),
                "survived_list": exp_a_survived,
                "target_roles": target_roles,
            },
            "exp_b_forced_symbols_to_tracer_packer": {
                "bytes": pk_b.rendered_bytes,
                "status": pk_b.evidence_set.status,
                "grade": grade_statements(pk_b.markdown, statement_checks),
                "top_branches": [
                    " -> ".join(f"{s.symbol.qualname}({s.symbol.file_path})" for s in br.steps)
                    for br in tr_b.branches[:3]
                ],
            },
            "exp_c_forced_symbols_to_slicer": {
                "grade": grade_statements("\n".join(sliced_all), statement_checks),
            },
            "exp_d_forced_spans_to_packer_4800": {
                "bytes": pk_d.rendered_bytes,
                "status": pk_d.evidence_set.status,
                "grade": grade_statements(pk_d.markdown, statement_checks),
            },
            "exp_e_normal_baseline": {
                "bytes": base.metrics.rendered_bytes,
                "status": base.status,
                "grade": grade_statements(base.markdown, statement_checks),
            },
        }


def run_mcp_reliability_probes(ws: Path, cache_dir: Path | None = None) -> dict[str, Any]:
    """Probe MCP inspect_symbol (dir prefix, receiver) and expand_context reliability."""
    cfg = MCPServerConfig(
        workspace=ws,
        cache_dir=cache_dir,
        wire_format="markdown",
        tool_profile="compact",
        v3_engine=True,
        v3_gnn_mode="adaptive",
    )
    st = MCPAppState(cfg)
    try:
        loc_res = handle_locate_bug(st, LocateBugArgs(query=NTFY_PRIMARY_PROMPT))
        loc_txt = str(getattr(loc_res.content[0], "text", "")) if loc_res.content else ""

        inspect_probes: dict[str, Any] = {}
        for label, sym, hint in (
            ("dir_trailing_slash", "MessagesAfterMarker", "message/"),
            ("dir_no_slash", "MessagesAfterMarker", "message"),
            ("wrong_dir_hint", "MessagesAfterMarker", "server/"),
            ("exact_file", "MessagesAfterMarker", "message/cache.go"),
            ("go_receiver_ptr", "(*Cache).MessagesAfterMarker", "message/"),
            ("go_receiver_val", "Cache.MessagesAfterMarker", "message/cache.go"),
            ("nonexistent", "DefinitelyNoSuchSymbolXYZ", None),
        ):
            r = handle_find_symbol(st, FindSymbolArgs(symbol=sym, path_hint=hint))
            txt = str(getattr(r.content[0], "text", "")) if r.content else ""
            inspect_probes[label] = {
                "is_error": bool(r.is_error),
                "first_line": txt.splitlines()[0] if txt else "",
            }

        # Check minted handles in loc_txt AND raw path:range expansion fallback
        import re

        minted = re.findall(r"\b(exp_[A-Za-z0-9_-]{6,})\b", loc_txt)
        expand_probes: dict[str, Any] = {
            "minted_handles_in_locate_bug": minted[:6],
        }
        if minted:
            r_m = handle_expand_context(st, ExpandContextArgs(handle=minted[0]))
            t_m = str(getattr(r_m.content[0], "text", "")) if r_m.content else ""
            expand_probes["expand_minted_first"] = {
                "is_error": bool(r_m.is_error),
                "bytes": len(t_m.encode("utf-8")),
                "first_line": t_m.splitlines()[0] if t_m else "",
            }
        r_rng = handle_expand_context(st, ExpandContextArgs(handle="message/cache.go:L300-L315"))
        t_rng = str(getattr(r_rng.content[0], "text", "")) if r_rng.content else ""
        expand_probes["expand_path_range"] = {
            "is_error": bool(r_rng.is_error),
            "bytes": len(t_rng.encode("utf-8")),
            "first_line": t_rng.splitlines()[0] if t_rng else "",
            "has_marker_fn": "MessagesAfterMarker" in t_rng,
        }
        r_bad = handle_expand_context(st, ExpandContextArgs(handle="../etc/passwd:L1-L5"))
        t_bad = str(getattr(r_bad.content[0], "text", "")) if r_bad.content else ""
        expand_probes["expand_traversal_blocked"] = {
            "is_error": bool(r_bad.is_error),
            "first_line": t_bad.splitlines()[0] if t_bad else "",
        }
        return {"inspect_probes": inspect_probes, "expand_probes": expand_probes}
    finally:
        st.close()


def _ensure_indexed(ws: Path, cache_dir: Path) -> None:
    if not any(cache_dir.rglob("index.sqlite")):
        sync(ws, SyncOptions(cache_dir=cache_dir, policy=IndexPolicy(cochange_enabled=False)))


def main() -> int:
    home = Path.home()
    eval_root = home / "ontograph-v3-eval"
    ap = argparse.ArgumentParser(
        description="OntoGraph V3 17-stage offline failure-isolation harness."
    )
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--ntfy-ws", default=str(home / "Desktop" / "Testing" / "ntfy"))
    ap.add_argument(
        "--mealie-ws",
        default=str(eval_root / "pilot" / "v3_pilot_01" / "workspaces" / "mealie-arm-b"),
    )
    ap.add_argument(
        "--mealie-cache",
        default=str(eval_root / "runs" / "v3_gnn_validation" / "caches" / "mealie"),
    )
    ap.add_argument(
        "--memos-ws",
        default=str(eval_root / "pilot" / "v3_pilot_01" / "workspaces" / "memos-arm-b"),
    )
    ap.add_argument(
        "--memos-cache",
        default=str(eval_root / "runs" / "v3_gnn_validation" / "caches" / "memos"),
    )
    ap.add_argument("--include-variants", action="store_true")
    ap.add_argument("--include-heldout", action="store_true")
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    git_sha = os.popen("git rev-parse --short HEAD").read().strip()

    report: dict[str, Any] = {
        "generated_utc": datetime.now(UTC).isoformat(),
        "git_commit": git_sha,
        "torch_imported_start": "torch" in sys.modules,
        "ntfy_forced_experiments": {},
        "ntfy_gnn_ablation": {},
        "ntfy_mcp_probes": {},
        "ntfy_variants": {},
        "regressions": {},
        "heldout": {},
    }

    ntfy_ws = Path(args.ntfy_ws)
    if ntfy_ws.is_dir():
        with pin_snapshot(ntfy_ws) as snap:
            report["ntfy_forced_experiments"] = run_forced_experiments(
                snap,
                query=NTFY_PRIMARY_PROMPT,
                target_files=NTFY_TARGET_FILES,
                target_syms=NTFY_TARGET_SYMS,
                statement_checks=NTFY_DECISIVE_STATEMENTS,
            )
            for gmode in ("off", "fixed", "adaptive"):
                tr = capture_17_stage_trace(
                    snap,
                    query=NTFY_PRIMARY_PROMPT,
                    target_files=NTFY_TARGET_FILES,
                    target_syms=NTFY_TARGET_SYMS,
                    statement_checks=NTFY_DECISIVE_STATEMENTS,
                    gnn_mode=gmode,  # type: ignore[arg-type]
                )
                (out_dir / f"ntfy_gnn_{gmode}.md").write_text(
                    tr.pop("rendered_markdown"), encoding="utf-8"
                )
                report["ntfy_gnn_ablation"][gmode] = tr

            if args.include_variants:
                for vid, vq in NTFY_QUERY_VARIANTS:
                    tr_v = capture_17_stage_trace(
                        snap,
                        query=vq,
                        target_files=NTFY_TARGET_FILES,
                        target_syms=NTFY_TARGET_SYMS,
                        statement_checks=NTFY_DECISIVE_STATEMENTS,
                        gnn_mode="adaptive",
                    )
                    (out_dir / f"ntfy_{vid}.md").write_text(
                        tr_v.pop("rendered_markdown"), encoding="utf-8"
                    )
                    report["ntfy_variants"][vid] = {
                        "status": tr_v["stage_17_coverage_and_status"]["status"],
                        "bytes": tr_v["stage_14_15_rendered"]["sizing"]["utf8_bytes"],
                        "file_r10": tr_v["stage_05_files_post_gnn"]["recall_at_10"],
                        "sym_r20": tr_v["stage_07_symbols_post_promotion"]["recall_at_20"],
                        "statements": tr_v["stage_17_coverage_and_status"]["decisive_statements"],
                        "irrelevant_rate": tr_v["stage_14_15_rendered"]["irrelevant_span_rate"],
                        "gnn_executed": (
                            tr_v["stage_05_files_post_gnn"]["gnn_diagnostics"]["gnn_executed"]
                        ),
                    }
        report["ntfy_mcp_probes"] = run_mcp_reliability_probes(ntfy_ws)

    # Group A regressions: Mealie & Memos
    for rname, ws_s, c_s, rq, rchecks in (
        (
            "mealie",
            args.mealie_ws,
            args.mealie_cache,
            (
                "When multiple clients update the same recipe at the same time, ingredients, "
                "instructions and notes can be duplicated even if only the description changes. "
                "Identify the mechanism, affected files and functions, and the execution path. "
                "Explain a suitable fix and its limitations using exact source evidence."
            ),
            MEALIE_CHECKS,
        ),
        (
            "memos",
            args.memos_ws,
            args.memos_cache,
            (
                "A public OAuth2 identity provider without a client secret or scopes cannot be "
                "saved through the web interface. When configured through the API, sign-in "
                "still fails before authorization-code exchange. Trace both failures through "
                "the relevant files and functions. Explain what each layer accepts or rejects, "
                "citing source evidence."
            ),
            MEMOS_CHECKS,
        ),
    ):
        rws = Path(ws_s)
        rc = Path(c_s)
        if rws.is_dir() and rc.is_dir():
            with pin_snapshot(rws, cache_dir=rc) as snap:
                tr_r = capture_17_stage_trace(
                    snap, query=rq, statement_checks=rchecks, gnn_mode="adaptive"
                )
                (out_dir / f"{rname}_adaptive.md").write_text(
                    tr_r.pop("rendered_markdown"), encoding="utf-8"
                )
                report["regressions"][rname] = {
                    "status": tr_r["stage_17_coverage_and_status"]["status"],
                    "bytes": tr_r["stage_14_15_rendered"]["sizing"]["utf8_bytes"],
                    "statements": tr_r["stage_17_coverage_and_status"]["decisive_statements"],
                    "gnn_diagnostics": tr_r["stage_05_files_post_gnn"]["gnn_diagnostics"],
                }

    # Group C held-out untouched repos: httpx (Python) + gitea (Go + JS/TS)
    if args.include_heldout:
        ho_cache_root = out_dir / "heldout_caches"
        ho_cache_root.mkdir(parents=True, exist_ok=True)
        repo_root = Path(__file__).resolve().parents[1]
        for hid, hws_p, hq, hchecks in (
            (
                "httpx_redirects",
                repo_root / "Testing" / "httpx",
                (
                    "HTTP client drops or miscomputes Authorization headers and method when "
                    "following cross-origin redirects; trace redirect request construction "
                    "and header stripping."
                ),
                {
                    "redirect_build": ["_build_redirect_request"],
                    "redirect_headers": ["_redirect_headers"],
                    "auth_strip": ["Authorization"],
                },
            ),
            (
                "gitea_webhook_deliver",
                repo_root / "Testing" / "gitea",
                (
                    "Webhook delivery fails or retries unexpectedly when signing payload and "
                    "sending HTTP request; trace webhook task preparation and delivery."
                ),
                {
                    "deliver_fn": ["Deliver"],
                    "http_send": ["http"],
                },
            ),
        ):
            if not hws_p.is_dir():
                continue
            hc = ho_cache_root / hid
            hc.mkdir(parents=True, exist_ok=True)
            _ensure_indexed(hws_p, hc)
            with pin_snapshot(hws_p, cache_dir=hc) as snap:
                tr_h = capture_17_stage_trace(
                    snap, query=hq, statement_checks=hchecks, gnn_mode="adaptive"
                )
                (out_dir / f"heldout_{hid}.md").write_text(
                    tr_h.pop("rendered_markdown"), encoding="utf-8"
                )
                report["heldout"][hid] = {
                    "status": tr_h["stage_17_coverage_and_status"]["status"],
                    "bytes": tr_h["stage_14_15_rendered"]["sizing"]["utf8_bytes"],
                    "statements": tr_h["stage_17_coverage_and_status"]["decisive_statements"],
                    "gnn_diagnostics": tr_h["stage_05_files_post_gnn"]["gnn_diagnostics"],
                }

    report["torch_imported_end"] = "torch" in sys.modules
    out_json = out_dir / "stage_diagnostics.json"
    out_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("DIAGNOSTIC_RECEIPT:", out_json)
    fe = report.get("ntfy_forced_experiments", {})
    if fe:
        print(
            "EXP A-E:",
            f"A_sym={fe['exp_a_symbol_survival']['survived']}/{fe['exp_a_symbol_survival']['total_targets']}",
            f"B={fe['exp_b_forced_symbols_to_tracer_packer']['grade']['passed']}/8",
            f"C={fe['exp_c_forced_symbols_to_slicer']['grade']['passed']}/8",
            f"D={fe['exp_d_forced_spans_to_packer_4800']['grade']['passed']}/8",
            f"E={fe['exp_e_normal_baseline']['grade']['passed']}/8(st={fe['exp_e_normal_baseline']['status']})",
        )
    for rname, rinfo in report["regressions"].items():
        st_g = rinfo["statements"]
        print(
            f"REG {rname}: {st_g['passed']}/{st_g['total']} "
            f"bytes={rinfo['bytes']} st={rinfo['status']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
