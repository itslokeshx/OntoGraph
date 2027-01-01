"""OntoGraph V3 receiver-aware frontier tracing & local value/branch slicing (Section 7C).

Key invariants:
- Keeps concrete receiver and generic substitutions strictly separate from declaring scope.
- Caches per-query callsite resolutions by `(workspace_id, snapshot_id, node_id, declaring_scope,
  concrete_receiver, type_args)` so two subclasses inheriting the same method NEVER pollute
  each other's dispatch cache, even under alternating or concurrent queries.
- Enforces round-robin multi-symptom fairness so a structural hub in symptom 0 cannot starve
  symptom 1.
- Enforces hard monotonic deadline, cancellation, state, edge, body, and byte budgets, returning
  honest partial/cancelled results with explicit `limit_reasons` instead of fabricated proof.
- Reuses OntoGraph's production secret redactor (`redact_production_text`) on every verbatim slice.
"""

from __future__ import annotations

import heapq
import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from ontograph.inputs.security import redact_production_text
from ontograph.mcp.auth import is_secret_relative_path
from ontograph.retrieval.source_classifier import SourceCategory, classify_source_path
from ontograph.snapshots import SnapshotHandle
from ontograph.v3.aux_store import V3AuxIndex
from ontograph.v3.contracts import (
    Binding,
    BindingStatus,
    CausalFact,
    Intent,
    SlicedSpan,
    SymbolRef,
    TraversalState,
)
from ontograph.v3.retrieval import RankedSymbolCandidate, RetrievalResult

_BRANCH_OR_EFFECT_RE = re.compile(
    r"(?:\b(?:if|elif|else|switch|case|for|while|try|except|catch|raise|throw|return)\b"
    r"|\.(?:commit|flush|save|update|patch|delete|remove|merge|model_dump|execute|exchange)\s*\("
    r"|\b(?:setattr|getattr|hasattr|errors\.New|errors\.Errorf|status\.Errorf|disabled)\b"
    r"|cascade\s*=|delete-orphan|with_for_update|FOR\s+UPDATE|Mutex|Lock\()"
)
_LOCK_OR_TX_RE = re.compile(
    r"\b(?:with_for_update|FOR\s+UPDATE|Mutex|RLock|Lock|atomic|version_id_col|"
    r"optimistic|isolation_level|begin_nested|SELECT\s+.*FOR\s+UPDATE)\b",
    re.IGNORECASE,
)
_PERSIST_RE = re.compile(
    r"(?:\.(?:commit|flush|save|update|delete|merge)\s*\(|cascade\s*=\s*['\"][^'\"]*delete-orphan"
    r"|\bsetattr\s*\(|\bself\.__init__\s*\(|\bauto_init\b)",
    re.IGNORECASE,
)
_DECISIVE_GUARD_RE = re.compile(
    r"(?:\breturn\s+false\b|\breturn\s+nil\s*,|\berrors\.(?:New|Errorf|Wrap)\s*\("
    r"|\bstatus\.Errorf\s*\(|\braise\s+\w|\bthrow\s+new\b|\bValidate\w*\s*\("
    r"|===?\s*['\"]['\"]|\.trim\s*\(\s*\)\s*===?\s*['\"]['\"]"
    r"|\blen\s*\([^)]+\)\s*==\s*0|\.length\s*===?\s*0)",
)
_STATE_OR_SQL_RE = re.compile(
    r"(?:\b(?:this|self)\.[A-Za-z_]\w*\s*=(?!=)"
    r"|\b(?:const|let|var)\s+[A-Za-z_]\w*(?:since|cursor|marker|last|seq|offset|state|id)\w*\s*="
    r"|\b(?:setTimeout|setInterval|reconnect\w*|retry\w*|backoff)\b"
    r"|\b(?:SELECT|WHERE|UNION(?:\s+ALL)?|ORDER\s+BY)\b"
    r"|\b(?:delete\w*|remove\w*|add\w*|notify\w*|Query(?:Row)?)\s*\("
    r"|(?:>=|<=|<>|!=)\s*[?$0-9])",
    re.IGNORECASE,
)
_ASSIGN_LHS_RE = re.compile(r"^\s*(?:const|let|var)?\s*([A-Za-z_]\w*)\s*(?::=|=)(?!=)")
_IDENT_RE = re.compile(r"\b([A-Za-z_]\w*)\b")


def _expand_query_stems(query_terms: frozenset[str]) -> tuple[str, ...]:
    """Build deterministic stem set (len >= 4) so plurals match singular identifiers."""
    out: list[str] = []
    seen: set[str] = set()
    for t in sorted(query_terms):
        tl = t.lower().strip()
        if len(tl) < 4:
            continue
        if tl not in seen:
            seen.add(tl)
            out.append(tl)
        if tl.endswith("s") and len(tl) >= 5:
            stem = tl[:-1]
            if stem not in seen:
                seen.add(stem)
                out.append(stem)
    return tuple(out)


def _is_comment_line(line_txt: str) -> bool:
    st = line_txt.lstrip()
    return st.startswith(("//", "#", "/*", "*", "*/", '"""', "'''"))


def _line_relevance_score(
    line_txt: str,
    *,
    is_focus: bool,
    stems: tuple[str, ...],
) -> float:
    """Score a source line by active callsite focus, persistence/guard cues, and query overlap."""
    sc = 0.0
    if is_focus:
        sc += 8.0
    if _is_comment_line(line_txt):
        # Never let pure comments drown executable code during slicing!
        if stems:
            low = line_txt.lower()
            if any(st in low for st in stems):
                sc += 0.35
        return sc
    if _PERSIST_RE.search(line_txt):
        sc += 4.5
    if _DECISIVE_GUARD_RE.search(line_txt):
        sc += 3.5
    if _STATE_OR_SQL_RE.search(line_txt):
        sc += 3.5
    if _BRANCH_OR_EFFECT_RE.search(line_txt):
        sc += 1.0
    if stems:
        low = line_txt.lower()
        hits = 0
        for st in stems:
            if st in low:
                hits += 1
                if hits >= 3:
                    break
        sc += 2.0 * hits
    return sc

# Generic low-signal utility member names that should not dominate traversal fan-out.
_LOW_SIGNAL_MEMBERS: frozenset[str] = frozenset(
    {
        "get",
        "items",
        "keys",
        "values",
        "append",
        "extend",
        "strip",
        "lower",
        "upper",
        "split",
        "join",
        "format",
        "len",
        "str",
        "int",
        "bool",
        "isinstance",
        "hasattr",
        "getattr",
        "print",
        "log",
        "debug",
        "info",
        "warn",
        "warning",
        "error",
        "t",
        "translate",
        "Errorf",
        "New",
        "Wrap",
        "TrimSpace",
        "Compile",
        "MatchString",
        "toString",
        "valueOf",
        "push",
        "map",
        "filter",
        "forEach",
        "useState",
        "useEffect",
        "useMemo",
        "useCallback",
        "useRef",
        "useTranslate",
        "playSound",
        "encodeBase64",
        "browserSupported",
        "contextSupported",
        "pushSupported",
    }
)

# Generic architecture/directory words that frequently appear in bug reports ("web app", "server")
# and therefore must NOT falsely mark every file under `web/src/app/` or `server/` as grounded!
_GENERIC_PATH_STOPS: frozenset[str] = frozenset(
    {
        "web",
        "app",
        "src",
        "server",
        "client",
        "api",
        "lib",
        "pkg",
        "internal",
        "common",
        "utils",
        "util",
        "index",
        "main",
        "core",
        "base",
        "helper",
        "helpers",
        "component",
        "components",
        "service",
        "services",
        "model",
        "models",
        "handler",
        "handlers",
        "file",
        "files",
        "code",
        "data",
        "item",
        "items",
    }
)

# Pure cosmetic/audio/encoding/logging/capability leaf utilities that rarely explain functional
# root causes unless the user query explicitly asks about them.
_LOW_SIGNAL_UTILITY_RE = re.compile(
    r"(?:^|_)(?:playsound|sound|audio|ringtone|encodebase64|decodebase64|base64|"
    r"browsersupported|contextsupported|issupported|authparam|basicauth|maybewithauth|"
    r"formatdate|formattime|formatbytes|shorturl|displayname|telemetry|metrics|i18n|"
    r"localize|billing|phoneverification|attachmentlimit)$",
    re.IGNORECASE,
)

# Observable output-sink member names where upstream provenance (callers) explains WHY an output
# happened more often than leaf downstream helpers (e.g. sound/formatting).
_OUTPUT_SINK_RE = re.compile(
    r"(?:^|_)(?:notify|show|display|render|alert|toast|emit|publish|deliver|send|write)$",
    re.IGNORECASE,
)


def _runtime_layer(file_path: str) -> str:
    """Coarse runtime language layer for evidence-driven cross-layer fairness (zero repo names)."""
    ext = Path(file_path).suffix.lower()
    if ext in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte"):
        return "js_ts"
    if ext == ".go":
        return "go"
    if ext == ".py":
        return "python"
    if ext in (".java", ".kt", ".scala"):
        return "jvm"
    if ext == ".rs":
        return "rust"
    if ext in (".c", ".cc", ".cpp", ".cxx", ".h", ".hpp"):
        return "c_cpp"
    if ext in (".cs", ".rb", ".php"):
        return ext.lstrip(".")
    return "other"


def _is_low_signal_utility(sym: SymbolRef, query_terms: set[str]) -> bool:
    """Return True for pure cosmetic/encoding/audio/capability leaves absent from the query."""
    sn_low = sym.short_name.lower()
    if not _LOW_SIGNAL_UTILITY_RE.search(sn_low):
        return False
    # Never suppress if the user explicitly mentioned audio/sound/auth/billing/encoding!
    return not any(t in sn_low for t in query_terms if len(t) >= 4)


@dataclass(frozen=True)
class TraceBudgets:
    """Explicit bounded resource caps for query-time causal traversal (Section 7C)."""

    max_paths: int = 8
    max_depth: int = 6
    max_states: int = 256
    max_edges: int = 600
    max_bodies_parsed: int = 64
    max_bytes_read: int = 256_000
    max_fanout_per_state: int = 14
    deadline_ms: float = 800.0


@dataclass
class TracedStep:
    symbol: SymbolRef
    concrete_receiver: str
    role: str
    relation_from_prev: str
    binding_status: BindingStatus
    callsite_line: int = 0
    note: str = ""
    focus_lines: tuple[int, ...] = ()
    companion_spans: list[SlicedSpan] = field(default_factory=list)
    spans: list[SlicedSpan] = field(default_factory=list)


@dataclass
class TracedBranch:
    branch_id: str
    symptom_idx: int
    steps: list[TracedStep]
    bindings: list[Binding]
    facts: list[CausalFact]
    limitations: list[str]
    score: float
    status: BindingStatus
    has_entry: bool = False
    has_mutation_or_effect: bool = False
    has_guard_or_validator: bool = False
    unresolved_items: list[str] = field(default_factory=list)


@dataclass
class TraceResult:
    branches: list[TracedBranch]
    unresolved_items: list[str]
    limit_reasons: list[str]
    states_explored: int
    edges_scanned: int
    bodies_parsed: int
    bytes_read: int
    trace_ms: float
    cancelled: bool = False
    timed_out: bool = False


def _read_snapshot_file_cached(
    snap: SnapshotHandle,
    file_path: str,
    file_cache: dict[str, tuple[list[str], str]],
    budget_state: dict[str, int],
    max_bytes: int,
) -> tuple[list[str], str] | None:
    if is_secret_relative_path(file_path):
        return None
    if file_path in file_cache:
        return file_cache[file_path]
    try:
        sl = snap.read_source(file_path)
    except Exception:
        return None
    raw = sl.text or ""
    raw_bytes = len(raw.encode("utf-8", errors="ignore"))
    if budget_state["bytes_read"] + raw_bytes > max_bytes and budget_state["bytes_read"] > 0:
        # Still allow small slices when under hard cap, otherwise signal byte limit
        budget_state["byte_limit_hit"] = 1
        return None
    budget_state["bytes_read"] += raw_bytes
    lines = raw.splitlines()
    entry = (lines, str(sl.sha256 or ""))
    file_cache[file_path] = entry
    return entry


def slice_symbol_body(
    snap: SnapshotHandle,
    sym: SymbolRef,
    *,
    focus_lines: tuple[int, ...] = (),
    query_terms: frozenset[str] = frozenset(),
    file_cache: dict[str, tuple[list[str], str]],
    budget_state: dict[str, int],
    max_bytes_read: int = 256_000,
    enable_slicer: bool = True,
    max_full_lines: int = 34,
    max_full_bytes: int = 1400,
    max_slice_lines: int = 30,
) -> list[SlicedSpan]:
    """Extract verbatim complete body (when compact) or coherent value/branch-sliced windows."""
    loaded = _read_snapshot_file_cached(
        snap, sym.file_path, file_cache, budget_state, max_bytes_read
    )
    if loaded is None:
        return []
    lines, fsha = loaded
    if not lines:
        return []

    ls = max(1, min(sym.line_start, len(lines)))
    le = max(ls, min(sym.line_end, len(lines)))
    # Include immediate decorator line above Python/Java route handlers if present!
    if ls > 1 and lines[ls - 2].lstrip().startswith("@"):
        ls = ls - 1
    body_lines = lines[ls - 1 : le]
    full_text = "\n".join(body_lines)
    red_full, red_cnt, _ = redact_production_text(full_text)
    full_bytes = len(red_full.encode("utf-8", errors="ignore"))

    budget_state["bodies_parsed"] += 1
    if (not enable_slicer) or (len(body_lines) <= max_full_lines and full_bytes <= max_full_bytes):
        return [
            SlicedSpan(
                file_path=sym.file_path,
                symbol_qualname=sym.qualname,
                line_start=ls,
                line_end=le,
                text=red_full,
                file_sha256=fsha,
                is_complete_body=True,
                is_excerpt=False,
                role=sym.symbol_role,
                redacted=red_cnt > 0,
            )
        ]

    # Local value/branch/guard slicing for large bodies (> 28 lines or > 1150 B):
    n = len(body_lines)
    keep: set[int] = set()
    # Always keep declaration signature lines (first 3 lines of symbol)
    for off in range(min(4, n)):
        keep.add(off)

    # Mark focus callsites (from traversed bindings!) with +-2 lines of guard/context
    focus_offs: set[int] = set()
    for fl in focus_lines:
        if ls <= fl <= le:
            off = fl - ls
            focus_offs.add(off)
            for d in range(-2, 3):
                if 0 <= off + d < n:
                    keep.add(off + d)

    stems = _expand_query_stems(query_terms)
    line_scores = [
        _line_relevance_score(ln_txt, is_focus=(off in focus_offs), stems=stems)
        for off, ln_txt in enumerate(body_lines)
    ]

    # Mark controlling branches, guards, mutations, returns, errors, and query-matched lines
    anchor_vars: set[str] = set()
    for off, ln_txt in enumerate(body_lines):
        if line_scores[off] >= 3.0 or _BRANCH_OR_EFFECT_RE.search(ln_txt):
            keep.add(off)
            if line_scores[off] >= 3.0:
                if off > 0:
                    keep.add(off - 1)
                if off + 1 < n:
                    keep.add(off + 1)
            elif off + 1 < n and ln_txt.rstrip().endswith((":", "{")):
                keep.add(off + 1)
            for ident in _IDENT_RE.findall(ln_txt):
                if len(ident) >= 2 and ident not in ("self", "this", "None", "True", "False"):
                    anchor_vars.add(ident)
        if off in focus_offs:
            for ident in _IDENT_RE.findall(ln_txt):
                if len(ident) >= 2:
                    anchor_vars.add(ident)

    # Backward reaching definitions for variables referenced at focus/effect lines
    if anchor_vars:
        for off, ln_txt in enumerate(body_lines):
            m_as = _ASSIGN_LHS_RE.match(ln_txt)
            if m_as and m_as.group(1) in anchor_vars:
                keep.add(off)

    # Always include final return/commit lines of the function
    for off in range(max(0, n - 4), n):
        keep.add(off)

    # Merge kept offsets into contiguous coherent windows (fill small gaps <= 2 lines)
    sorted_offs = sorted(keep)
    windows: list[list[int]] = []
    for off in sorted_offs:
        if not windows or off > windows[-1][1] + 3:
            windows.append([off, off])
        else:
            windows[-1][1] = off

    def _best_subwindow(w0: int, w1: int, cap: int) -> list[int]:
        if w1 - w0 + 1 <= cap:
            return [w0, w1]
        best_score = -1.0
        best_lo = w0
        for lo in range(w0, w1 - cap + 2):
            hi = lo + cap - 1
            sc_win = sum(line_scores[lo : hi + 1])
            # Prefer windows that also include the signature if scores tie
            if lo == 0:
                sc_win += 0.5
            if sc_win > best_score:
                best_score = sc_win
                best_lo = lo
        return [best_lo, best_lo + cap - 1]

    # Prioritize window with highest decisive relevance (focus callsites, guards, query overlap)
    def _win_priority(w: list[int]) -> tuple[int, float, int, int]:
        has_focus = 1 if any(w[0] <= fo <= w[1] for fo in focus_offs) else 0
        win_sc = round(sum(line_scores[w[0] : w[1] + 1]), 3)
        has_persist = (
            1 if any(_PERSIST_RE.search(body_lines[i]) for i in range(w[0], w[1] + 1)) else 0
        )
        return (has_focus, win_sc + 2.0 * has_persist, -(w[1] - w[0]), -w[0])

    # Keep at most 2 windows within `max_slice_lines` total lines
    chosen_wins: list[list[int]] = []
    used_lines = 0
    for w in sorted(windows, key=_win_priority, reverse=True):
        w_len = w[1] - w[0] + 1
        if used_lines + w_len > max_slice_lines and chosen_wins:
            rem = max(0, max_slice_lines - used_lines)
            if rem >= 6:
                sub = _best_subwindow(w[0], w[1], rem)
                chosen_wins.append(sub)
                used_lines += sub[1] - sub[0] + 1
            continue
        if w_len > max_slice_lines:
            sub = _best_subwindow(w[0], w[1], max_slice_lines)
            chosen_wins.append(sub)
            used_lines += sub[1] - sub[0] + 1
        else:
            chosen_wins.append(w)
            used_lines += w_len
        if len(chosen_wins) >= 2:
            break

    chosen_wins.sort(key=lambda w: w[0])
    spans: list[SlicedSpan] = []
    for w0, w1 in chosen_wins:
        w_ls = ls + w0
        w_le = ls + w1
        seg = "\n".join(body_lines[w0 : w1 + 1])
        red_seg, r_cnt, _ = redact_production_text(seg)
        is_full = w_ls == ls and w_le == le
        spans.append(
            SlicedSpan(
                file_path=sym.file_path,
                symbol_qualname=sym.qualname,
                line_start=w_ls,
                line_end=w_le,
                text=red_seg,
                file_sha256=fsha,
                is_complete_body=is_full,
                is_excerpt=not is_full,
                role=sym.symbol_role,
                redacted=r_cnt > 0,
            )
        )
    return spans


def _extract_model_relationship_span(
    snap: SnapshotHandle,
    sym: SymbolRef,
    file_cache: dict[str, tuple[list[str], str]],
    budget_state: dict[str, int],
    max_bytes_read: int,
    *,
    query_terms: frozenset[str] = frozenset(),
) -> SlicedSpan | None:
    """For a model `__init__` under concurrency queries, capture query-relevant ORM cascades."""
    if "." not in sym.qualname or sym.short_name != "__init__":
        return None
    loaded = _read_snapshot_file_cached(
        snap, sym.file_path, file_cache, budget_state, max_bytes_read
    )
    if loaded is None:
        return None
    lines, fsha = loaded
    scan_end = min(len(lines), max(1, sym.line_start - 1))
    scan_start = max(1, scan_end - 160)
    stems = _expand_query_stems(query_terms)

    # Score every cascade/relationship declaration line by overlap with query domain terms.
    rel_line_scores: dict[int, float] = {}
    for ln_no in range(scan_start, scan_end + 1):
        low = lines[ln_no - 1].lower()
        if ("cascade" in low and ("delete-orphan" in low or "relationship(" in low)) or (
            "relationship(" in low
        ):
            ctx_lo = max(scan_start, ln_no - 2)
            ctx_hi = min(scan_end, ln_no + 2)
            ctx_low = "\n".join(lines[ctx_lo - 1 : ctx_hi]).lower()
            sc = 1.0
            if "cascade" in ctx_low and "delete-orphan" in ctx_low:
                sc += 1.5
            if stems:
                matched = sum(1 for st in stems if st in ctx_low)
                sc += 3.5 * matched
            rel_line_scores[ln_no] = sc

    if not rel_line_scores:
        return None

    # Pick the contiguous <= 22-line window maximizing query-relevant cascade coverage!
    win_h = 22
    hit_sorted = sorted(rel_line_scores)
    best_sc = -1.0
    best_ls = max(scan_start, hit_sorted[0] - 2)
    best_le = min(scan_end, best_ls + win_h)
    for anchor_ln in hit_sorted:
        for cand_ls in (max(scan_start, anchor_ln - 2), max(scan_start, anchor_ln - 1)):
            cand_le = min(scan_end, cand_ls + win_h)
            sc_w = sum(
                val for rln, val in rel_line_scores.items() if cand_ls <= rln <= cand_le
            )
            if sc_w > best_sc:
                best_sc = sc_w
                best_ls = cand_ls
                best_le = cand_le

    # Trim trailing blank/unrelated lines after the last relationship in the chosen window.
    in_win = [rln for rln in hit_sorted if best_ls <= rln <= best_le]
    if in_win:
        best_ls = max(scan_start, in_win[0] - 2)
        best_le = min(scan_end, min(in_win[-1] + 2, best_ls + win_h))

    seg = "\n".join(lines[best_ls - 1 : best_le])
    red_seg, r_cnt, _ = redact_production_text(seg)
    owner_cls = sym.qualname.rsplit(".", 1)[0]
    return SlicedSpan(
        file_path=sym.file_path,
        symbol_qualname=f"{owner_cls} (relationships)",
        line_start=best_ls,
        line_end=best_le,
        text=red_seg,
        file_sha256=fsha,
        is_complete_body=False,
        is_excerpt=True,
        role="data_model",
        redacted=r_cnt > 0,
    )


def _binding_priority(
    binding: Binding,
    intent: Intent,
    query_terms: set[str] | None = None,
) -> float:
    """Rank outgoing/incoming bindings toward causal operations, data refs, and validators."""
    if binding.member_name in _LOW_SIGNAL_MEMBERS:
        return -1.0
    q_terms = query_terms or set()
    score = 1.0
    if binding.status == "verified":
        score += 1.5
    elif binding.status == "inferred":
        score += 0.9
    elif binding.status == "ambiguous":
        score += 0.2
    if binding.relation == "override_dispatch":
        score += 1.8
    elif binding.relation == "inherited_dispatch":
        score += 1.5
    elif binding.relation in ("data_ref", "protocol_bridge"):
        score += 1.6
    m_low = binding.member_name.lower()
    if any(op in m_low for op in intent.operations):
        score += 1.4
    if binding.target_options:
        t0 = binding.target_options[0]
        if _is_low_signal_utility(t0, q_terms):
            return -0.5
        if t0.symbol_role in (
            "repo_mutation",
            "mutation_or_flow",
            "query_contract",
            "query_or_replay",
            "validator",
            "constructor_validator",
            "model_init",
            "route_handler",
            "ui_handler",
        ):
            score += 1.1
        cat = classify_source_path(t0.file_path)
        if cat != SourceCategory.PRODUCTION:
            score -= 1.8
    return score


def _classify_fact_kind(sym: SymbolRef, relation: str, text_joined: str) -> str:
    low = text_joined.lower()
    if sym.symbol_role in ("route_handler", "ui_handler"):
        return "entry"
    if sym.symbol_role in ("validator", "constructor_validator") or any(
        k in low for k in ("errors.new", "errors.errorf", "raise ", "disabled", "allowconfirm")
    ):
        return "guard"
    if _PERSIST_RE.search(text_joined):
        return "persistence"
    if relation in ("override_dispatch", "inherited_dispatch", "protocol_bridge"):
        return "dispatch"
    return "transformation"


def trace_causal_evidence(
    snap: SnapshotHandle,
    aux: V3AuxIndex,
    retrieval: RetrievalResult,
    *,
    budgets: TraceBudgets | None = None,
    enable_trace: bool = True,
    enable_slicer: bool = True,
    deadline_monotonic: float | None = None,
    cancel_event: threading.Event | None = None,
) -> TraceResult:
    """Run receiver-aware bidirectional frontier search with round-robin multi-symptom fairness."""
    t0 = time.perf_counter()
    cfg_b = budgets if budgets is not None else TraceBudgets()
    eff_deadline = (
        deadline_monotonic
        if deadline_monotonic is not None
        else (time.monotonic() + cfg_b.deadline_ms / 1000.0)
    )
    intent = retrieval.intent
    n_symptoms = max(1, len(retrieval.symbol_seeds_by_symptom))

    file_cache: dict[str, tuple[list[str], str]] = {}
    budget_state = {"bodies_parsed": 0, "bytes_read": 0, "byte_limit_hit": 0}
    limit_reasons: list[str] = []
    raw_unresolved: list[tuple[str, str, str, str]] = []
    unresolved_items: list[str] = []
    cancelled = False
    timed_out = False

    # Strictly per-call resolution cache keyed by
    # `(workspace_id, snapshot_id, node_id, declaring_scope, concrete_receiver, type_args)`!
    # NEVER shared across calls or different concrete receivers!
    fwd_cache: dict[tuple[str, str, int, str, str, tuple[str, ...]], list[Binding]] = {}
    rev_cache: dict[tuple[str, str, int], list[Binding]] = {}

    def _get_forward_bindings(st: TraversalState) -> list[Binding]:
        ckey = (
            st.symbol.workspace_id,
            st.symbol.snapshot_id,
            st.symbol.node_id,
            st.declaring_scope,
            st.concrete_receiver,
            st.type_args,
        )
        if ckey not in fwd_cache:
            calls = aux.resolve_callsites_from(
                st.symbol, active_receiver=st.concrete_receiver, limit=64
            )
            data_refs = aux.resolve_data_refs_from(st.symbol, limit=4)
            protos = aux.find_protocol_bridges(st.symbol, direction="forward")
            sib_guards: list[Binding] = []
            if st.symbol.symbol_role == "ui_handler" and "." in st.symbol.qualname:
                comp_prefix = st.symbol.qualname.rsplit(".", 1)[0] + "."
                g_rows = aux.conn.execute(
                    "SELECT * FROM v3_symbols_meta WHERE file_path = ? "
                    "AND qualname LIKE ? AND symbol_role = 'validator' LIMIT 3",
                    (st.symbol.file_path, f"{comp_prefix}%"),
                ).fetchall()
                for gr in g_rows:
                    g_ref = aux._row_to_symbol_ref(gr)
                    if g_ref.node_id != st.symbol.node_id:
                        sib_guards.append(
                            Binding(
                                callsite_file=st.symbol.file_path,
                                callsite_line=g_ref.line_start,
                                caller_qualname=st.symbol.qualname,
                                receiver_expr=comp_prefix.rstrip("."),
                                member_name=g_ref.short_name,
                                target_options=(g_ref,),
                                relation="calls",
                                evidence_spans=(
                                    (st.symbol.file_path, g_ref.line_start, g_ref.line_end),
                                ),
                                status="verified",
                                note="component_sibling_guard",
                            )
                        )
            fwd_cache[ckey] = [*sib_guards, *data_refs, *calls, *protos]
        return fwd_cache[ckey]

    def _get_reverse_bindings(sym: SymbolRef) -> list[Binding]:
        ckey = (sym.workspace_id, sym.snapshot_id, sym.node_id)
        if ckey not in rev_cache:
            callers = aux.find_callers_of(
                sym, limit=16, include_tests=intent.wants_tests
            )
            protos = aux.find_protocol_bridges(sym, direction="backward")
            rev_cache[ckey] = [*callers, *protos]
        return rev_cache[ckey]

    # When tracing is toggled off (ablation `v3_trace=False`), build 1-hop seed branches directly!
    if not enable_trace:
        flat_branches: list[TracedBranch] = []
        for si in range(n_symptoms):
            seeds = retrieval.symbol_seeds_by_symptom.get(si, [])[:4]
            for idx_s, sc in enumerate(seeds):
                spans = slice_symbol_body(
                    snap,
                    sc.symbol,
                    file_cache=file_cache,
                    budget_state=budget_state,
                    max_bytes_read=cfg_b.max_bytes_read,
                    enable_slicer=enable_slicer,
                )
                step = TracedStep(
                    symbol=sc.symbol,
                    concrete_receiver=(
                        sc.symbol.qualname.rsplit(".", 1)[0] if "." in sc.symbol.qualname else ""
                    ),
                    role=sc.symbol.symbol_role,
                    relation_from_prev="seed",
                    binding_status="verified",
                    spans=spans,
                )
                txt = "\n".join(sp.text for sp in spans)
                fk = _classify_fact_kind(sc.symbol, "seed", txt)
                fact = CausalFact(
                    statement_kind=fk,
                    related_symbols=(sc.symbol.qualname,),
                    supporting_spans=tuple(spans),
                    constraints=(),
                    status="verified",
                    symptom_idx=si,
                    path_label=f"S{si}.seed{idx_s}",
                )
                flat_branches.append(
                    TracedBranch(
                        branch_id=f"s{si}_seed{idx_s}",
                        symptom_idx=si,
                        steps=[step],
                        bindings=[],
                        facts=[fact],
                        limitations=[],
                        score=sc.combined_score,
                        status="verified",
                        has_entry=fk == "entry",
                        has_mutation_or_effect=fk in ("persistence", "transformation"),
                        has_guard_or_validator=fk == "guard",
                    )
                )
        return TraceResult(
            branches=flat_branches[: cfg_b.max_paths],
            unresolved_items=[],
            limit_reasons=["trace_disabled"],
            states_explored=len(flat_branches),
            edges_scanned=0,
            bodies_parsed=budget_state["bodies_parsed"],
            bytes_read=budget_state["bytes_read"],
            trace_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )

    # ------------------------------------------------------------------
    # Round-Robin Multi-Symptom & Evidence-Driven Cross-Layer Frontier Search
    # ------------------------------------------------------------------
    # Priority heap per active queue (one per symptom, or one per strong active runtime layer
    # when a single-symptom query surfaces independent production layers, e.g. backend + client):
    # (-priority, seq, root_seed_id, drift_streak, TraversalState, path_steps, path_bindings)
    from ontograph.v3.retrieval import _OPERATION_KEYWORDS, _clean_lexical_terms

    HeapItem = tuple[
        float, int, int, int, TraversalState, tuple[TracedStep, ...], tuple[Binding, ...]
    ]
    seq_counter = 0
    global_terms = {t.lower() for t in intent.cleaned_query.split() if len(t) >= 3}
    discriminative_global = (
        {t for t in global_terms if t not in _GENERIC_PATH_STOPS} or global_terms
    )
    symptom_terms: dict[int, set[str]] = {}
    symptom_ops: dict[int, set[str]] = {}
    for si in range(n_symptoms):
        if si < len(intent.symptoms):
            cl_low = intent.symptoms[si].lower()
            st_set = {
                t.lower()
                for t in _clean_lexical_terms(intent.symptoms[si])
                if len(t) >= 3 and t.lower() not in _GENERIC_PATH_STOPS
            }
            symptom_terms[si] = st_set or discriminative_global
            cl_words = set(re.findall(r"[a-z0-9]+", cl_low))
            symptom_ops[si] = {
                op
                for op, kws in _OPERATION_KEYWORDS.items()
                if any((kw in cl_words) if len(kw) <= 4 else (kw in cl_low) for kw in kws)
            } or set(intent.operations)
        else:
            symptom_terms[si] = discriminative_global
            symptom_ops[si] = set(intent.operations)

    # Top retrieved executable production symbols & cached body summaries for marginal-gain scoring
    top_retrieved_ids: set[int] = {
        sc.symbol.node_id for sc in retrieval.all_symbol_candidates[:40]
    }
    sym_body_cache: dict[int, str] = aux.symbol_body_summary(
        [sc.symbol.node_id for sc in retrieval.all_symbol_candidates[:60]]
    )

    def _get_sym_body_low(nid: int) -> str:
        if nid not in sym_body_cache:
            fetched = aux.symbol_body_summary([nid])
            sym_body_cache[nid] = fetched.get(nid, "")
        return sym_body_cache[nid].lower()

    # Evidence-driven cross-layer queue construction (Phase F):
    # Only partition a single-symptom query when >=2 distinct runtime language layers BOTH have
    # strong executable production candidates in the top-64 retrieved symbols (or top-12 files).
    queue_specs: list[tuple[int, str | None, list[RankedSymbolCandidate]]] = []
    if n_symptoms == 1:
        exec_prod = [
            sc
            for sc in retrieval.all_symbol_candidates[:64]
            if sc.source_category == SourceCategory.PRODUCTION
            and sc.symbol.symbol_role
            not in ("declaration", "container", "schema_dto", "generated_const", "test")
        ]
        top_file_layers = {
            _runtime_layer(fc.file_path)
            for fc in retrieval.file_candidates[:12]
            if fc.source_category == SourceCategory.PRODUCTION
        }
        by_layer: dict[str, list[RankedSymbolCandidate]] = defaultdict(list)
        for sc in exec_prod:
            by_layer[_runtime_layer(sc.symbol.file_path)].append(sc)
        top_sc_val = exec_prod[0].combined_score if exec_prod else 0.0
        strong_layers = [
            (lyr, cands)
            for lyr, cands in by_layer.items()
            if lyr != "other"
            and len(cands) >= 2
            and top_sc_val > 0.0
            and (
                cands[0].combined_score >= 0.45 * top_sc_val
                or (lyr in top_file_layers and cands[0].combined_score >= 0.30 * top_sc_val)
            )
        ]
        strong_layers.sort(key=lambda kv: (-kv[1][0].combined_score, kv[0]))
        if len(strong_layers) >= 2:
            for lyr, cands in strong_layers[:2]:
                full_lyr_cands = [
                    sc
                    for sc in retrieval.all_symbol_candidates
                    if sc.source_category == SourceCategory.PRODUCTION
                    and _runtime_layer(sc.symbol.file_path) == lyr
                    and sc.symbol.symbol_role
                    not in ("declaration", "container", "schema_dto", "generated_const", "test")
                ]
                queue_specs.append((0, lyr, full_lyr_cands or cands))
        else:
            queue_specs.append((0, None, retrieval.symbol_seeds_by_symptom.get(0, [])))
    else:
        for si in range(n_symptoms):
            queue_specs.append((si, None, retrieval.symbol_seeds_by_symptom.get(si, [])))

    n_queues = max(1, len(queue_specs))
    heaps: dict[int, list[HeapItem]] = {qi: [] for qi in range(n_queues)}

    def _is_step_grounded(sym: SymbolRef, relation: str, concrete_recv: str, si: int) -> bool:
        if _is_low_signal_utility(sym, global_terms):
            return False
        if relation in ("override_dispatch", "inherited_dispatch", "data_ref"):
            return True
        if sym.node_id in top_retrieved_ids:
            return True
        q_set = symptom_terms.get(si, discriminative_global) | discriminative_global
        ops_si = symptom_ops.get(si, set(intent.operations))
        # Match against filename stem + symbol qualname + receiver (NOT generic dir names!)
        stem = Path(sym.file_path).stem
        hay = f"{stem} {sym.qualname} {concrete_recv}".lower()
        if any(t in hay for t in q_set):
            return True
        if any(op in sym.short_name.lower() for op in ops_si):
            return True
        # Also ground helpers whose own body directly references >=2 discriminative query terms
        # (e.g. abbreviated helper names like `resolveSSOIdentity` calling `oauth2.New...`).
        body_low = _get_sym_body_low(sym.node_id)
        if body_low:
            body_hits = sum(1 for t in q_set if len(t) >= 4 and t in body_low)
            if body_hits >= 2:
                return True
        return False

    for qi, (si, _lyr, raw_seeds) in enumerate(queue_specs):
        # Allow up to 3 distinct seeds per file (e.g., handler + validator + flow) so one
        # helper function cannot drop the component's handler or validator!
        sym_seeds: list[RankedSymbolCandidate] = []
        per_file_seed: dict[str, int] = defaultdict(int)
        for sc in raw_seeds:
            if _is_low_signal_utility(sc.symbol, global_terms):
                continue
            if per_file_seed[sc.symbol.file_path] >= 3:
                continue
            per_file_seed[sc.symbol.file_path] += 1
            sym_seeds.append(sc)
            if len(sym_seeds) >= 14:
                break
        for idx_seed, sc in enumerate(sym_seeds):
            sym = sc.symbol
            decl_cls = sym.qualname.rsplit(".", 1)[0] if "." in sym.qualname else ""
            is_sink = bool(_OUTPUT_SINK_RE.search(sym.short_name))
            dirs: list[Literal["forward", "backward"]] = ["forward"]
            if (
                is_sink
                or idx_seed < 3
                or sym.symbol_role
                in (
                    "constructor_validator",
                    "validator",
                    "repo_mutation",
                    "query_or_replay",
                    "query_contract",
                    "model_init",
                )
            ):
                dirs.append("backward")
            role_seed_adj = (
                0.08
                if sym.symbol_role
                in (
                    "route_handler",
                    "ui_handler",
                    "repo_mutation",
                    "query_or_replay",
                    "query_contract",
                    "validator",
                    "constructor_validator",
                )
                else (0.04 if sym.symbol_role == "mutation_or_flow" else 0.0)
            )
            for direction in dirs:
                # For observable output sinks (e.g. `notify`, `render`, `show`), prioritize
                # upstream callers over leaf downstream helpers!
                if is_sink:
                    dir_bonus = 0.08 if direction == "backward" else 0.01
                else:
                    dir_bonus = 0.05 if direction == "forward" else 0.03
                seed_step = TracedStep(
                    symbol=sym,
                    concrete_receiver=decl_cls,
                    role=sym.symbol_role,
                    relation_from_prev="seed",
                    binding_status="verified",
                )
                st = TraversalState(
                    symbol=sym,
                    declaring_scope=sym.file_path,
                    concrete_receiver=decl_cls,
                    type_args=(),
                    callsite_line=sym.line_start,
                    direction=direction,
                    role=sym.symbol_role,
                    symptom_idx=si,
                    depth=0,
                    score=sc.combined_score + role_seed_adj + dir_bonus,
                )
                seq_counter += 1
                heapq.heappush(
                    heaps[qi], (-st.score, seq_counter, sym.node_id, 0, st, (seed_step,), ())
                )

    # Semantic dominance table: `(queue_idx, node_id, concrete_receiver, direction)` -> depth
    visited: dict[tuple[int, int, str, str], int] = {}
    seed_expansions: dict[tuple[int, int], int] = defaultdict(int)
    max_states_per_seed = max(12, cfg_b.max_states // max(4, n_queues * 5))
    completed_raw: list[
        tuple[float, int, int, int, tuple[TracedStep, ...], tuple[Binding, ...]]
    ] = []

    states_explored = 0
    edges_scanned = 0
    rr_cursor = 0

    while any(heaps[qi] for qi in range(n_queues)):
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            limit_reasons.append("cancelled")
            break
        if time.monotonic() >= eff_deadline:
            timed_out = True
            limit_reasons.append("deadline_exceeded")
            break
        if states_explored >= cfg_b.max_states:
            limit_reasons.append("state_budget")
            break
        if edges_scanned >= cfg_b.max_edges:
            limit_reasons.append("edge_budget")
            break

        picked_qi: int | None = None
        for offset in range(n_queues):
            cand_qi = (rr_cursor + offset) % n_queues
            if heaps[cand_qi]:
                picked_qi = cand_qi
                rr_cursor = (cand_qi + 1) % n_queues
                break
        if picked_qi is None:
            break

        neg_prio, _seq, root_sid, drift_streak, st, path_steps, path_bindings = heapq.heappop(
            heaps[picked_qi]
        )
        prio = -neg_prio

        if seed_expansions[(picked_qi, root_sid)] >= max_states_per_seed:
            continue
        dom_key = (picked_qi, st.symbol.node_id, st.concrete_receiver, st.direction)
        if dom_key in visited and visited[dom_key] <= st.depth:
            continue
        visited[dom_key] = st.depth
        seed_expansions[(picked_qi, root_sid)] += 1
        states_explored += 1

        # Score branch by MARGINAL diagnostic relevance (distinct discriminative terms covered,
        # connected independently-retrieved symbols, verified causal boundaries) — NEVER bare hop
        # or file count inflation into leaf utilities!
        ambig_hops = sum(1 for b in path_bindings if b.status == "ambiguous")
        dispatch_hops = sum(
            1
            for b in path_bindings
            if b.relation in ("override_dispatch", "inherited_dispatch", "protocol_bridge")
            and b.status == "verified"
        )
        data_ref_hops = sum(1 for b in path_bindings if b.relation == "data_ref")
        grounded_count = 0
        ungrounded_count = 0
        low_sig_count = 0
        grounded_files: set[str] = set()
        connected_retrieved: set[int] = set()
        covered_disc_terms: set[str] = set()
        si_terms = symptom_terms.get(st.symptom_idx, discriminative_global)
        si_ops = symptom_ops.get(st.symptom_idx, set(intent.operations))
        for step_i in path_steps:
            if _is_low_signal_utility(step_i.symbol, global_terms):
                low_sig_count += 1
            if step_i.symbol.node_id in top_retrieved_ids:
                connected_retrieved.add(step_i.symbol.node_id)
            if _is_step_grounded(
                step_i.symbol, step_i.relation_from_prev, step_i.concrete_receiver, st.symptom_idx
            ):
                grounded_count += 1
                grounded_files.add(step_i.symbol.file_path)
            else:
                ungrounded_count += 1
            stem_i = Path(step_i.symbol.file_path).stem
            step_hay = (
                f"{stem_i} {step_i.symbol.qualname} {_get_sym_body_low(step_i.symbol.node_id)}"
            ).lower()
            for dt in si_terms:
                if len(dt) >= 3 and dt in step_hay:
                    covered_disc_terms.add(dt)
        roles_hit = {s.role for s in path_steps}

        op_matched_steps = sum(
            1 for s in path_steps if any(op in s.symbol.short_name.lower() for op in si_ops)
        )
        chain_bonus = 0.0
        # Reward covering NEW distinct discriminative query terms across the branch
        chain_bonus += 0.08 * min(len(covered_disc_terms), 6)
        # Reward connecting multiple independently high-ranked symbols/files (not leaf wandering!)
        chain_bonus += 0.14 * min(max(0, len(connected_retrieved) - 1), 4)
        chain_bonus += 0.07 * min(max(0, len(grounded_files) - 1), 4)
        chain_bonus += 0.16 * min(dispatch_hops, 3)
        chain_bonus += 0.20 * min(data_ref_hops, 2)
        chain_bonus += 0.14 * min(op_matched_steps, 3)
        chain_bonus -= 0.20 * ungrounded_count
        chain_bonus -= 0.28 * low_sig_count
        non_proto_ambig = sum(
            1 for b in path_bindings if b.status == "ambiguous" and b.relation != "protocol_bridge"
        )
        chain_bonus -= 0.20 * non_proto_ambig
        chain_bonus -= 0.04 * (ambig_hops - non_proto_ambig)
        if roles_hit & {"route_handler", "ui_handler"}:
            chain_bonus += 0.14
        if roles_hit & {"repo_mutation", "model_init", "query_contract", "query_or_replay"}:
            chain_bonus += 0.16
        if roles_hit & {"validator", "constructor_validator"}:
            chain_bonus += 0.38 if intent.has_validation_cue else 0.22
        completed_raw.append(
            (prio + chain_bonus, picked_qi, st.symptom_idx, root_sid, path_steps, path_bindings)
        )

        # Do not keep wandering after 2 consecutive ungrounded utility/cache hops!
        if st.depth >= cfg_b.max_depth or drift_streak >= 2:
            continue

        already_bridged = any(b.relation == "protocol_bridge" for b in path_bindings)
        raw_bindings = (
            _get_forward_bindings(st)
            if st.direction == "forward"
            else _get_reverse_bindings(st.symbol)
        )
        scored_bindings: list[tuple[float, Binding]] = []
        for b in raw_bindings:
            edges_scanned += 1
            if edges_scanned > cfg_b.max_edges:
                break
            if b.relation == "protocol_bridge" and already_bridged:
                continue
            if b.status in ("ambiguous", "unresolved"):
                if b.note and len(raw_unresolved) < 32:
                    u_msg = (
                        f"{b.callsite_file}:{b.callsite_line} "
                        f"{b.receiver_expr}.{b.member_name} ({b.status}: {b.note})"
                    )
                    raw_unresolved.append((b.callsite_file, b.caller_qualname, b.relation, u_msg))
                if b.status == "unresolved":
                    continue
            bp = _binding_priority(b, intent, global_terms)
            if bp <= 0.0:
                continue
            scored_bindings.append((bp, b))

        scored_bindings.sort(key=lambda x: (-x[0], x[1].callsite_line, x[1].member_name))
        pushed_targets: set[tuple[int, str]] = set()
        for bp, b in scored_bindings:
            if len(pushed_targets) >= cfg_b.max_fanout_per_state:
                break
            for tgt in b.target_options[:2]:
                if any(ps.symbol.node_id == tgt.node_id for ps in path_steps):
                    continue
                tgt_cat = classify_source_path(tgt.file_path)
                if tgt_cat in (
                    SourceCategory.VENDOR,
                    SourceCategory.GENERATED,
                    SourceCategory.EXAMPLE_TUTORIAL,
                ):
                    continue
                if tgt_cat == SourceCategory.TEST and not intent.wants_tests:
                    continue
                if _is_low_signal_utility(tgt, global_terms):
                    continue
                if (
                    b.relation == "protocol_bridge"
                    and st.direction == "backward"
                    and b.status == "ambiguous"
                ):
                    continue

                tgt_decl_cls = tgt.qualname.rsplit(".", 1)[0] if "." in tgt.qualname else ""
                if st.direction == "forward":
                    if b.resolved_receiver_type:
                        child_recv = b.resolved_receiver_type
                    elif b.receiver_expr in ("self", "this") and st.concrete_receiver:
                        child_recv = st.concrete_receiver
                    else:
                        child_recv = tgt_decl_cls
                else:
                    child_recv = tgt_decl_cls

                tk = (tgt.node_id, child_recv)
                if tk in pushed_targets:
                    continue
                pushed_targets.add(tk)

                rel_step = b.relation if st.direction == "forward" else "called_by"
                is_g = _is_step_grounded(tgt, rel_step, child_recv, st.symptom_idx)
                # Do not follow generic executable leaf utilities past a terminal causal sink
                if (
                    st.direction == "forward"
                    and st.depth >= 2
                    and st.symbol.symbol_role
                    in ("validator", "constructor_validator", "model_init", "query_contract")
                    and tgt.symbol_role == "executable"
                ):
                    t_short = tgt.short_name.lower()
                    si_q = symptom_terms.get(st.symptom_idx, discriminative_global)
                    si_o = symptom_ops.get(st.symptom_idx, set(intent.operations))
                    if not any(t in t_short for t in si_q) and not any(
                        op in t_short for op in si_o
                    ):
                        continue
                next_drift = 0 if is_g else (drift_streak + 1)
                if next_drift >= 2 and not is_g:
                    continue

                same_file_pen = 0.03 if tgt.file_path == st.symbol.file_path else 0.0
                amb_pen = (
                    0.03
                    if b.status == "ambiguous" and b.relation == "protocol_bridge"
                    else (0.14 if b.status == "ambiguous" else 0.0)
                )
                drift_pen = 0.0 if is_g else 0.14
                child_prio = max(
                    0.01, prio * 0.92 + 0.06 * bp - same_file_pen - amb_pen - drift_pen
                )

                child_step = TracedStep(
                    symbol=tgt,
                    concrete_receiver=child_recv,
                    role=tgt.symbol_role,
                    relation_from_prev=rel_step,
                    binding_status=b.status,
                    callsite_line=b.callsite_line,
                    note=b.note,
                )
                next_steps = (
                    (*path_steps, child_step)
                    if st.direction == "forward"
                    else (child_step, *path_steps)
                )
                next_bindings = (*path_bindings, b)
                child_state = TraversalState(
                    symbol=tgt,
                    declaring_scope=tgt.file_path,
                    concrete_receiver=child_recv,
                    type_args=st.type_args,
                    callsite_line=b.callsite_line,
                    direction=st.direction,
                    role=tgt.symbol_role,
                    symptom_idx=st.symptom_idx,
                    depth=st.depth + 1,
                    score=child_prio,
                )
                seq_counter += 1
                heapq.heappush(
                    heaps[picked_qi],
                    (
                        -child_prio,
                        seq_counter,
                        root_sid,
                        next_drift,
                        child_state,
                        next_steps,
                        next_bindings,
                    ),
                )

    # ------------------------------------------------------------------
    # Select Diverse Top Branches Per Active Queue, Slice Verbatim Bodies, & Audit Concurrency
    # ------------------------------------------------------------------
    by_queue: dict[
        int, list[tuple[float, int, int, tuple[TracedStep, ...], tuple[Binding, ...]]]
    ] = defaultdict(list)
    for sc_val, qi, si, root_sid, steps_t, binds_t in completed_raw:
        by_queue[qi].append((sc_val, si, root_sid, steps_t, binds_t))

    kept_per_queue: list[
        list[tuple[float, int, tuple[TracedStep, ...], tuple[Binding, ...]]]
    ] = []
    per_q_quota = max(3, cfg_b.max_paths // n_queues)
    for qi in range(n_queues):
        q_cands = sorted(
            by_queue.get(qi, []),
            key=lambda x: (-x[0], -len(x[3]), x[3][0].symbol.file_path, x[3][0].symbol.line_start),
        )
        kept_q: list[tuple[float, int, int, tuple[TracedStep, ...], tuple[Binding, ...]]] = []
        root_counts: dict[int, int] = defaultdict(int)
        for sc_val, si, root_sid, steps_t, binds_t in q_cands:
            if root_counts[root_sid] >= 2:
                continue
            cur_ids = {s.symbol.node_id for s in steps_t}
            is_dup = False
            for _, _, _, k_steps, _ in kept_q:
                k_ids = {ks.symbol.node_id for ks in k_steps}
                if cur_ids.issubset(k_ids):
                    is_dup = True
                    break
                union_sz = len(cur_ids | k_ids)
                if union_sz > 0 and (len(cur_ids & k_ids) / union_sz) >= 0.65:
                    is_dup = True
                    break
            if is_dup:
                continue
            kept_q.append((sc_val, si, root_sid, steps_t, binds_t))
            root_counts[root_sid] += 1
            if len(kept_q) >= per_q_quota:
                break
        kept_per_queue.append(
            [(sc_val, si, steps_t, binds_t) for sc_val, si, _rs, steps_t, binds_t in kept_q]
        )

    # Interleave across queues round-robin so every active symptom or runtime layer gets its
    # highest-scoring branch ahead of secondary branches from a single queue!
    selected_raw: list[tuple[float, int, tuple[TracedStep, ...], tuple[Binding, ...]]] = []
    max_q_len = max((len(q) for q in kept_per_queue), default=0)
    for rank_idx in range(max_q_len):
        for q_list in kept_per_queue:
            if rank_idx < len(q_list):
                selected_raw.append(q_list[rank_idx])

    # Scope unresolved/ambiguous notices strictly to selected winning branches so discarded
    # exploration branches never pollute the Gap footer or waste model tokens!
    selected_slice = selected_raw[: cfg_b.max_paths]
    selected_callers: set[tuple[str, str]] = {
        (s.symbol.file_path, s.symbol.qualname)
        for _sc, _si, steps_t, _bt in selected_slice
        for s in steps_t
    }
    bridged_callers: set[tuple[str, str]] = {
        (b.callsite_file, b.caller_qualname)
        for _sc, _si, _st, binds_t in selected_slice
        for b in binds_t
        if b.relation == "protocol_bridge"
    }
    for cf, cq, rel_u, u_msg in raw_unresolved:
        if (cf, cq) not in selected_callers:
            continue
        if rel_u == "protocol_bridge" and (cf, cq) in bridged_callers:
            continue
        if u_msg not in unresolved_items:
            unresolved_items.append(u_msg)
        if len(unresolved_items) >= 4:
            break

    # Materialize verbatim slices + CausalFacts + Concurrency Scrutiny for selected branches
    branches: list[TracedBranch] = []
    for b_idx, (b_score, si, steps_t, binds_t) in enumerate(selected_slice):
        # Collect focus callsite lines per symbol so the local slicer always keeps traversed calls!
        focus_by_sym: dict[tuple[str, str], list[int]] = defaultdict(list)
        for b in binds_t:
            focus_by_sym[(b.callsite_file, b.caller_qualname)].append(b.callsite_line)
        si_q_terms = frozenset(symptom_terms.get(si, global_terms) | global_terms)

        mat_steps: list[TracedStep] = []
        facts: list[CausalFact] = []
        all_texts: list[str] = []
        has_entry = False
        has_mut = False
        has_guard = False
        branch_status: BindingStatus = "verified"

        for st_item in steps_t:
            if budget_state["bodies_parsed"] >= cfg_b.max_bodies_parsed:
                if "body_budget" not in limit_reasons:
                    limit_reasons.append("body_budget")
                break
            flines = tuple(
                focus_by_sym.get((st_item.symbol.file_path, st_item.symbol.qualname), [])
            )
            spans = slice_symbol_body(
                snap,
                st_item.symbol,
                focus_lines=flines,
                query_terms=si_q_terms,
                file_cache=file_cache,
                budget_state=budget_state,
                max_bytes_read=cfg_b.max_bytes_read,
                enable_slicer=enable_slicer,
            )
            # Keep primary chain step spans separate from companion guard/relationship spans so
            # the packer ALWAYS delivers every hop of the causal chain before secondary helpers!
            comp_spans: list[SlicedSpan] = []
            if intent.has_concurrency_cue and st_item.symbol.short_name == "__init__":
                rel_sp = _extract_model_relationship_span(
                    snap,
                    st_item.symbol,
                    file_cache,
                    budget_state,
                    cfg_b.max_bytes_read,
                    query_terms=si_q_terms,
                )
                if rel_sp is not None:
                    comp_spans.append(rel_sp)

            # Attach ONLY high-precision verified guards:
            # 1. UI component sibling submit guard (`component_sibling_guard`), OR
            # 2. Direct `constructor_validator` called by this step (validates before use).
            branch_nids = {s.symbol.node_id for s in steps_t}
            step_st = TraversalState(
                symbol=st_item.symbol,
                declaring_scope=st_item.symbol.file_path,
                concrete_receiver=st_item.concrete_receiver,
                type_args=(),
                callsite_line=st_item.symbol.line_start,
                direction="forward",
                role=st_item.role,
                symptom_idx=si,
                depth=0,
                score=0.0,
            )
            companion_added = 0
            comp_focus: list[int] = []
            # Avoid duplicating a query_contract companion if this branch already traversed a
            # `data_ref` from the same caller symbol (e.g. primary SQLite query already in chain).
            has_branch_dref = any(
                b.relation == "data_ref"
                and b.callsite_file == st_item.symbol.file_path
                and b.caller_qualname == st_item.symbol.qualname
                for b in binds_t
            )
            for cb in _get_forward_bindings(step_st):
                if companion_added >= 1 or budget_state["bodies_parsed"] >= cfg_b.max_bodies_parsed:
                    break
                if cb.status not in ("verified", "inferred") or not cb.target_options:
                    continue
                ct = cb.target_options[0]
                if ct.node_id in branch_nids:
                    continue
                if cb.relation == "data_ref" and has_branch_dref:
                    continue
                if (
                    (cb.status == "verified" and cb.note == "component_sibling_guard")
                    or (cb.status == "verified" and ct.symbol_role == "constructor_validator")
                    or (cb.relation == "data_ref" and ct.symbol_role == "query_contract")
                ):
                    c_spans = slice_symbol_body(
                        snap,
                        ct,
                        query_terms=si_q_terms,
                        file_cache=file_cache,
                        budget_state=budget_state,
                        max_bytes_read=cfg_b.max_bytes_read,
                        enable_slicer=enable_slicer,
                    )
                    if c_spans:
                        comp_spans.extend(c_spans)
                        if cb.callsite_line and cb.callsite_file == st_item.symbol.file_path:
                            comp_focus.append(cb.callsite_line)
                        branch_nids.add(ct.node_id)
                        companion_added += 1
                        if ct.symbol_role in ("validator", "constructor_validator"):
                            has_guard = True

            eff_flines = tuple(dict.fromkeys((*flines, *comp_focus)))
            # Re-slice primary step if a companion callsite (e.g. constructor validator) fell
            # outside the initial window so the calling link stays visible!
            if (
                comp_focus
                and spans
                and not any(
                    sp.line_start <= cf_ln <= sp.line_end
                    for cf_ln in comp_focus
                    for sp in spans
                )
            ):
                spans = slice_symbol_body(
                        snap,
                        st_item.symbol,
                        focus_lines=eff_flines,
                        query_terms=si_q_terms,
                        file_cache=file_cache,
                        budget_state=budget_state,
                        max_bytes_read=cfg_b.max_bytes_read,
                        enable_slicer=enable_slicer,
                    )

            mat_step = TracedStep(
                symbol=st_item.symbol,
                concrete_receiver=st_item.concrete_receiver,
                role=st_item.role,
                relation_from_prev=st_item.relation_from_prev,
                binding_status=st_item.binding_status,
                callsite_line=st_item.callsite_line,
                note=st_item.note,
                focus_lines=eff_flines,
                spans=spans,
                companion_spans=comp_spans,
            )
            mat_steps.append(mat_step)
            if st_item.binding_status == "ambiguous":
                branch_status = "ambiguous"
            elif st_item.binding_status == "inferred" and branch_status == "verified":
                branch_status = "inferred"

            joined = "\n".join(sp.text for sp in spans)
            all_texts.append(joined)
            fk = _classify_fact_kind(st_item.symbol, st_item.relation_from_prev, joined)
            if fk == "entry":
                has_entry = True
            if fk in ("persistence", "transformation"):
                has_mut = True
            if fk == "guard":
                has_guard = True
            facts.append(
                CausalFact(
                    statement_kind=fk,
                    related_symbols=(st_item.symbol.qualname,),
                    supporting_spans=tuple(spans),
                    constraints=(),
                    status=st_item.binding_status,
                    symptom_idx=si,
                    path_label=f"S{si}.B{b_idx}",
                )
            )

        # Concurrency scrutiny: report ONLY observed source cues & honest limitations!
        limitations: list[str] = []
        if intent.has_concurrency_cue:
            combined_src = "\n".join(all_texts)
            has_lock = bool(_LOCK_OR_TX_RE.search(combined_src))
            has_persist = bool(_PERSIST_RE.search(combined_src))
            if has_persist and not has_lock:
                limitations.append(
                    "No row lock (FOR UPDATE), mutex, or optimistic version guard observed in "
                    "traced snippets; database isolation level and external serialization require "
                    "separate runtime/config verification."
                )
        if timed_out:
            limitations.append("Traversal reached monotonic time budget; deeper paths unverified.")
        if cancelled:
            limitations.append("Traversal cancelled before frontier completion.")

        br_callers = {(s.symbol.file_path, s.symbol.qualname) for s in mat_steps}
        br_bridged = {
            (b.callsite_file, b.caller_qualname)
            for b in binds_t
            if b.relation == "protocol_bridge"
        }
        br_unresolved: list[str] = []
        for cf, cq, rel_u, u_msg in raw_unresolved:
            if (cf, cq) not in br_callers:
                continue
            if rel_u == "protocol_bridge" and (cf, cq) in br_bridged:
                continue
            if u_msg not in br_unresolved:
                br_unresolved.append(u_msg)
            if len(br_unresolved) >= 3:
                break

        branches.append(
            TracedBranch(
                branch_id=f"s{si}_b{b_idx}",
                symptom_idx=si,
                steps=mat_steps,
                bindings=list(binds_t),
                facts=facts,
                limitations=limitations,
                score=round(b_score, 6),
                status=branch_status,
                has_entry=has_entry,
                has_mutation_or_effect=has_mut,
                has_guard_or_validator=has_guard,
                unresolved_items=br_unresolved,
            )
        )

    if budget_state["byte_limit_hit"] and "byte_budget" not in limit_reasons:
        limit_reasons.append("byte_budget")

    return TraceResult(
        branches=branches,
        unresolved_items=unresolved_items,
        limit_reasons=limit_reasons,
        states_explored=states_explored,
        edges_scanned=edges_scanned,
        bodies_parsed=budget_state["bodies_parsed"],
        bytes_read=budget_state["bytes_read"],
        trace_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        cancelled=cancelled,
        timed_out=timed_out,
    )


__all__ = [
    "TraceBudgets",
    "TraceResult",
    "TracedBranch",
    "TracedStep",
    "slice_symbol_body",
    "trace_causal_evidence",
]
