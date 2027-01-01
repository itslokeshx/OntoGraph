"""OntoGraph V3 multi-channel retrieval, intent parsing, RRF, and GNN file prior (Section 7B).

Zero repository-specific heuristics:
- Strips prompt-instruction filler ONLY in lexical channels while preserving exact literals.
- Splits multi-symptom reports into independent symptom clauses so one symptom cannot starve
  another during candidate discovery.
- Runs independent File BM25, Symbol BM25 (`v3_symbol_fts`), exact anchors, protocol/route
  matching, and optional bounded Pure-NumPy subword similarity with per-category quotas.
- Uses Reciprocal Rank Fusion (`1 / (60 + rank)`) and blends the frozen file-level Rel-GATv2
  GNN prior (`compact_typed_s42_full_v1`) additively when `v3_use_gnn=True` WITHOUT filtering
  out independently justified symbol anchors.
"""

from __future__ import annotations

import math
import re
import sys
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from ontograph.retrieval.lexical import run_fts_bm25, split_code_identifier
from ontograph.retrieval.source_classifier import SourceCategory, classify_source_path
from ontograph.snapshots import SnapshotHandle
from ontograph.v3 import GNNFusionMode, V3Config, active_v3_config
from ontograph.v3.aux_store import V3AuxIndex
from ontograph.v3.contracts import Intent, SymbolRef, TaskMode

if TYPE_CHECKING:
    from ontograph.inference.engine import InferenceEngine

# Generic prompt-instruction sentences / boilerplate separated from software symptoms.
_INSTRUCTION_SENTENCE_RE = re.compile(
    r"(?i)^(?:please\s+)?(?:"
    r"identify\b"
    r"|trace\b"
    r"|find\s+(?:the\s+)?(?:root\s+cause|where|which|affected|all|exact)\b"
    r"|determine\b"
    r"|investigate\b"
    r"|explain\b"
    r"|describe\b"
    r"|show\s+(?:me\s+)?(?:the\s+)?(?:exact|affected|relevant|code|source|files?)\b"
    r"|return\s+(?:the\s+)?(?:exact|affected|filenames?|files?|functions?|lines?)\b"
    r"|list\s+(?:the\s+)?(?:affected|relevant|filenames?|files?|functions?)\b"
    r"|cite\b"
    r"|provide\s+(?:exact|source|evidence|a\s+fix)\b"
    r"|work\s+read[- ]?only\b"
    r"|do\s+not\s+(?:edit|modify|change|install|consult|use\s+prior|run)\b"
    r"|don'?t\s+(?:edit|modify|change|install|consult|run)\b"
    r"|use\s+(?:ontograph|native\s+repository\s+tools)\b"
    r"|batch\s+independent\s+lookups\b"
    r"|answer\s+once\s+every\s+requested\s+point\b"
    r"|verify\s+missing\s+facts\b"
    r"|report\s+(?:only|exact|the)\b"
    r")"
)

_LEXICAL_FILLER_WORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "when",
        "where",
        "what",
        "which",
        "while",
        "whenever",
        "still",
        "even",
        "only",
        "same",
        "time",
        "both",
        "each",
        "also",
        "can",
        "could",
        "would",
        "should",
        "does",
        "did",
        "are",
        "was",
        "were",
        "been",
        "being",
        "have",
        "has",
        "had",
        "not",
        "but",
        "its",
        "their",
        "they",
        "them",
        "through",
        "before",
        "after",
        "about",
        "at",
        "be",
        "by",
        "if",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "to",
        "as",
        "an",
        "no",
        "so",
        "do",
        "identify",
        "mechanism",
        "affected",
        "files",
        "file",
        "filenames",
        "filename",
        "functions",
        "function",
        "methods",
        "method",
        "execution",
        "path",
        "explain",
        "describe",
        "determine",
        "investigate",
        "find",
        "root",
        "cause",
        "suitable",
        "fix",
        "limitations",
        "using",
        "exact",
        "source",
        "code",
        "evidence",
        "work",
        "read",
        "readonly",
        "edit",
        "modify",
        "install",
        "dependencies",
        "consult",
        "external",
        "sources",
        "prior",
        "sessions",
        "trace",
        "failures",
        "failure",
        "relevant",
        "layer",
        "layers",
        "citing",
        "cite",
        "bug",
        "defect",
        "issue",
        "problem",
        "error",
        "multiple",
        "clients",
        "client",
        "changes",
        "change",
        "fails",
        "fail",
        "failing",
        "cannot",
        "without",
        "configured",
        "accepts",
        "rejects",
        "properly",
        "correctly",
        "please",
        "show",
        "shows",
        "shown",
        "display",
        "displays",
        "displayed",
        "frontend",
        "backend",
        "across",
        "happen",
        "happens",
        "happening",
        "instead",
        "actually",
        "currently",
        "expected",
        "unexpected",
        "brief",
        "keeps",
        "keep",
        "getting",
        "provides",
        "provide",
        "report",
        "return",
        "list",
        "behavior",
        "behaviour",
    }
)

_EXPLICIT_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+\.[A-Za-z0-9]{1,8}"
    r"|[A-Za-z0-9_-]+\.(?:py|ts|tsx|js|jsx|go|java|rs|rb|php|cs|kt|cpp|cc|h|proto|sql))\b"
)
_EXPLICIT_SYM_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*"
    r"|[A-Z][a-z0-9]+[A-Z][A-Za-z0-9_]*"
    r"|[a-z][a-z0-9]*(?:_[a-z0-9]+){1,})\b"
)
_EXPLICIT_ROUTE_RE = re.compile(r"(?<![A-Za-z0-9_])(/[a-zA-Z0-9_{}:-]+(?:/[a-zA-Z0-9_{}:-]+)+)")
_QUOTED_LITERAL_RE = re.compile(r'["\'`]([^"\'`\n]{3,90})["\'`]')
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{1,}")

_OPERATION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "patch": ("patch", "partial", "description", "subset", "sparse"),
    "update": ("update", "modify", "edit", "overwrite", "mutate"),
    "create": ("create", "save", "saved", "add", "insert", "register", "submit"),
    "delete": ("delete", "remove", "drop", "purge", "orphan"),
    "signin": ("signin", "sign-in", "sign_in", "login", "log-in", "sso", "authenticate", "auth"),
    "exchange": ("exchange", "token", "callback", "authorize", "authorization", "oauth", "oauth2"),
    "validate": ("validate", "validation", "reject", "rejects", "invalid", "required", "disabled"),
    "query": ("query", "select", "filter", "search", "sql", "dialect", "join", "where"),
    "render": ("render", "dialog", "form", "modal", "button", "ui", "interface", "component"),
    "replay": (
        "replay",
        "replayed",
        "reconnect",
        "reconnection",
        "reconnecting",
        "resume",
        "resync",
        "cursor",
        "marker",
        "since",
        "websocket",
    ),
    "notify": ("notify", "notification", "notifications", "alert", "alerts", "emit", "broadcast"),
    "dedup": (
        "duplicate",
        "duplicated",
        "duplicates",
        "dedup",
        "deduplicate",
        "deduplication",
        "twice",
        "idempotent",
    ),
    "redirect": ("redirect", "redirects", "location", "forward"),
    "deliver": ("deliver", "delivery", "webhook", "dispatch", "retry", "retries"),
}

_CONCURRENCY_CUES: tuple[str, ...] = (
    "concurrent",
    "simultaneous",
    "same time",
    "at the same time",
    "multiple clients",
    "two clients",
    "race condition",
    "interleav",
    "lock",
    "deadlock",
    "mutex",
    "transaction",
    "parallel",
)
_TEMPORAL_AND_IDENTITY_CUES: tuple[tuple[str, str], ...] = (
    ("before", r"\bbefore\b"),
    ("after", r"\bafter\b"),
    ("same_second", r"\bsame\s+second\b"),
    ("same", r"\bsame\b"),
    ("different", r"\bdifferent\b"),
    ("first", r"\bfirst\b"),
    ("subsequent", r"\bsubsequent\b"),
    ("repeated", r"\b(?:repeated|again|twice)\b"),
    ("duplicate", r"\bduplicat\w*\b"),
    ("without", r"\bwithout\b"),
    ("only_when", r"\bonly\s+(?:when|if)\b"),
    ("already", r"\balready\b"),
    ("missing", r"\bmissing\b"),
    ("unexpected", r"\bunexpected\b"),
    ("reconnect", r"\breconnect\w*\b"),
    ("reload", r"\breload\w*\b"),
    ("still", r"\bstill\b"),
)
_TRIGGER_CLAUSE_RE = re.compile(
    r"(?i)\b((?:after|when|whenever|during|upon|on)\s+[^,.;!?]{4,90})"
)
_VALIDATION_CUES: tuple[str, ...] = (
    "cannot be saved",
    "can't be saved",
    "validate",
    "validation",
    "reject",
    "disabled",
    "without a ",
    "without ",
    "missing ",
    "empty ",
    "required",
    "invalid",
)
_SCHEMA_CUES: tuple[str, ...] = (
    "schema definition",
    "type definition",
    "pydantic model",
    "protobuf definition",
    "interface definition",
    "what fields",
    "list fields",
    "columns on",
)
_TEST_CUES: tuple[str, ...] = (
    "unit test",
    "integration test",
    "pytest",
    "jest",
    "vitest",
    "failing test",
    "test suite",
    "spec file",
)


def _clean_lexical_terms(text: str) -> list[str]:
    """Extract informative domain/code lexical terms with prompt filler removed."""
    out: list[str] = []
    seen: set[str] = set()
    for m in _WORD_RE.finditer(text):
        raw = m.group(0)
        low = raw.lower()
        # Keep hyphen/underscore-split subtokens as well (e.g. `sign-in` -> `sign`, `signin`).
        pieces = [low]
        if "-" in low or "_" in low:
            pieces.extend(re.split(r"[-_]+", low))
            joined = low.replace("-", "").replace("_", "")
            if len(joined) >= 3:
                pieces.append(joined)
        for sub in split_code_identifier(raw):
            sl = sub.lower()
            if len(sl) >= 2:
                pieces.append(sl)
        for p in pieces:
            p = p.strip("-_")
            if len(p) < 2 or p in _LEXICAL_FILLER_WORDS or p in seen:
                continue
            seen.add(p)
            out.append(p)
    return out


def _partition_query_sentences(raw_query: str) -> tuple[list[str], list[str]]:
    """Separate genuine software symptom sentences from format/tool instruction sentences."""
    raw_parts = re.split(r"(?:(?<=[.!?])\s+|\n+)", raw_query.strip())
    symptoms: list[str] = []
    instructions: list[str] = []
    for part in raw_parts:
        s = part.strip()
        if not s:
            continue
        if _INSTRUCTION_SENTENCE_RE.match(s):
            instructions.append(s)
            continue
        if len(_clean_lexical_terms(s)) >= 2:
            symptoms.append(s)
        else:
            instructions.append(s)
    if not symptoms:
        # Query consists solely of imperative/investigative phrasing (e.g. "Trace how X fails"):
        # keep technical clauses as the single symptom rather than dropping the query!
        fallback = [s for s in instructions if len(_clean_lexical_terms(s)) >= 2]
        if fallback:
            return [fallback[0]], instructions[1:]
        return ([raw_query.strip()] if raw_query.strip() else []), []
    return symptoms[:4], instructions


def _split_symptom_clauses(raw_query: str) -> list[str]:
    """Split query into substantive non-instruction symptom sentences."""
    symptoms, _instructions = _partition_query_sentences(raw_query)
    return symptoms


def parse_intent(
    query: str,
    *,
    log: str = "",
    explicit_paths: tuple[str, ...] = (),
    explicit_symbols: tuple[str, ...] = (),
    explicit_routes: tuple[str, ...] = (),
) -> Intent:
    """Parse runtime query intent, anchors, operations, cues, and independent symptom clauses."""
    combined = f"{query}\n{log}".strip() if log else query.strip()

    paths = list(dict.fromkeys(p.strip().lstrip("./") for p in explicit_paths if p.strip()))
    for mp in _EXPLICIT_PATH_RE.finditer(combined):
        cand = mp.group(1).strip().lstrip("./")
        if cand not in paths and not cand.startswith(("http://", "https://")):
            paths.append(cand)

    syms = list(dict.fromkeys(s.strip() for s in explicit_symbols if s.strip()))
    for ms in _EXPLICIT_SYM_RE.finditer(combined):
        cand = ms.group(1).strip()
        # Avoid matching ordinary capitalized English sentence openers without dot/camel/underscore.
        if (
            ("." in cand or "_" in cand or any(ch.isupper() for ch in cand[1:]))
            and cand not in syms
            and cand.lower() not in ("oauth2", "http2", "utf8")
        ):
            syms.append(cand)

    routes = list(dict.fromkeys(r.strip() for r in explicit_routes if r.strip()))
    for mr in _EXPLICIT_ROUTE_RE.finditer(combined):
        rc = mr.group(1).strip()
        if rc not in routes and not any(rc.endswith(ext) for ext in (".py", ".ts", ".go", ".java")):
            routes.append(rc)

    literals = list(
        dict.fromkeys(m.group(1).strip() for m in _QUOTED_LITERAL_RE.finditer(combined))
    )

    symptoms, instruction_clauses = _partition_query_sentences(query)
    symptom_text = " ".join(symptoms) if symptoms else query
    sym_low = symptom_text.lower()
    sym_word_tokens = set(re.findall(r"[a-z0-9]+", sym_low))
    cleaned_terms = _clean_lexical_terms(symptom_text)
    # Preserve genuine technical domain terms mentioned inside instruction sentences without
    # creating fake symptom branches or leaking meta-instruction filler words.
    instr_terms_all = _clean_lexical_terms(" ".join(instruction_clauses))
    instr_terms = [t for t in instr_terms_all if t not in cleaned_terms and len(t) >= 3][:8]
    merged_cleaned = [*cleaned_terms, *instr_terms][:26]
    cleaned_query = " ".join(merged_cleaned)

    ops: list[str] = []
    op_hay_low = f"{sym_low} {' '.join(instr_terms)}".strip()
    op_word_tokens = sym_word_tokens | set(instr_terms)
    for op_name, kws in _OPERATION_KEYWORDS.items():
        if any(
            (kw in op_word_tokens) if len(kw) <= 4 else (kw in op_hay_low)
            for kw in kws
        ):
            ops.append(op_name)

    constraints: list[str] = []
    for cue in ("without ", "empty ", "missing ", "only ", "before ", "after ", "when ", "still "):
        if cue in sym_low:
            constraints.append(cue.strip())

    temporal_constraints: list[str] = []
    for cname, cpat in _TEMPORAL_AND_IDENTITY_CUES:
        if re.search(cpat, sym_low):
            temporal_constraints.append(cname)

    triggers: list[str] = []
    for tm in _TRIGGER_CLAUSE_RE.finditer(symptom_text):
        t_clean = tm.group(1).strip()
        if t_clean and t_clean not in triggers:
            triggers.append(t_clean)
    observed_behaviors = tuple(symptoms)

    has_conc = any(c in sym_low for c in _CONCURRENCY_CUES)
    has_val = any(c in sym_low for c in _VALIDATION_CUES)
    wants_schema = any(c in sym_low for c in _SCHEMA_CUES)
    wants_tests = any(c in sym_low for c in _TEST_CUES)

    anchors = tuple(dict.fromkeys([*paths, *syms, *routes, *literals]))

    # Determine whether query is a direct exact-anchor lookup (few non-anchor words).
    residual_q = query
    for tok in (*paths, *syms, *routes):
        residual_q = residual_q.replace(tok, " ")
    residual_terms = _clean_lexical_terms(residual_q)

    mode: TaskMode = "behavioral"
    if wants_schema:
        mode = "schema_or_contract"
    elif (paths or syms) and len(residual_terms) <= 3 and not has_conc and not has_val:
        mode = "exact"
    elif len(symptoms) >= 2:
        mode = "multi_symptom"

    return Intent(
        raw_query=query,
        cleaned_query=cleaned_query,
        anchors=anchors,
        explicit_paths=tuple(paths),
        explicit_symbols=tuple(syms),
        explicit_routes=tuple(routes),
        literals=tuple(literals),
        operations=tuple(ops),
        symptoms=tuple(symptoms),
        constraints=tuple(constraints),
        temporal_constraints=tuple(temporal_constraints),
        observed_behaviors=observed_behaviors,
        triggers=tuple(triggers[:4]),
        instruction_clauses=tuple(instruction_clauses),
        instruction_terms=tuple(instr_terms),
        exclusions=(),
        mode=mode,
        has_concurrency_cue=has_conc,
        has_validation_cue=has_val,
        wants_schema_or_type=wants_schema,
        wants_tests=wants_tests,
    )


@dataclass
class RankedFileCandidate:
    file_path: str
    source_category: SourceCategory
    rrf_score: float
    gnn_prior: float = 0.0
    combined_score: float = 0.0
    channel_ranks: dict[str, int] = field(default_factory=dict)
    symptom_hits: set[int] = field(default_factory=set)
    is_anchor: bool = False


@dataclass
class RankedSymbolCandidate:
    symbol: SymbolRef
    source_category: SourceCategory
    rrf_score: float
    role_multiplier: float = 1.0
    file_prior: float = 0.0
    semantic_bonus: float = 0.0
    combined_score: float = 0.0
    channel_ranks: dict[str, int] = field(default_factory=dict)
    symptom_hits: set[int] = field(default_factory=set)
    is_anchor: bool = False


@dataclass(frozen=True)
class GNNFusionDiagnostics:
    """Local-only diagnostic trace for frozen GNN adaptive fusion (never LLM-visible)."""

    requested_mode: GNNFusionMode = "adaptive"
    gnn_executed: bool = False
    gnn_active: bool = False
    model_id: str = ""
    actual_ranker: str = ""
    torch_imported: bool = False
    gnn_ms: float = 0.0
    gnn_candidates_count: int = 0
    gnn_score_span: float = 0.0
    gnn_top_margin: float = 0.0
    lexical_concentration: float = 0.0
    anchor_count: int = 0
    anchor_gnn_agreement: float | None = None
    effective_weight: float = 0.0
    override_applied: bool = False
    override_reason: str | None = None
    pre_gnn_top10_files: tuple[str, ...] = ()
    gnn_top10_files: tuple[str, ...] = ()
    fused_top10_files: tuple[str, ...] = ()
    files_promoted_by_gnn: tuple[str, ...] = ()
    files_demoted_by_gnn: tuple[str, ...] = ()
    gnn_promoted_files_with_selected_symbols: tuple[str, ...] = ()
    gnn_promoted_files_in_delivered_evidence: tuple[str, ...] = ()
    rank_deltas_top10: dict[str, int | None] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "requested_mode": self.requested_mode,
            "gnn_executed": self.gnn_executed,
            "gnn_active": self.gnn_active,
            "model_id": self.model_id,
            "actual_ranker": self.actual_ranker,
            "torch_imported": self.torch_imported,
            "gnn_ms": self.gnn_ms,
            "gnn_candidates_count": self.gnn_candidates_count,
            "gnn_score_span": self.gnn_score_span,
            "gnn_top_margin": self.gnn_top_margin,
            "lexical_concentration": self.lexical_concentration,
            "anchor_count": self.anchor_count,
            "anchor_gnn_agreement": self.anchor_gnn_agreement,
            "effective_weight": self.effective_weight,
            "override_applied": self.override_applied,
            "override_reason": self.override_reason,
            "pre_gnn_top10_files": list(self.pre_gnn_top10_files),
            "gnn_top10_files": list(self.gnn_top10_files),
            "fused_top10_files": list(self.fused_top10_files),
            "files_promoted_by_gnn": list(self.files_promoted_by_gnn),
            "files_demoted_by_gnn": list(self.files_demoted_by_gnn),
            "gnn_promoted_files_with_selected_symbols": list(
                self.gnn_promoted_files_with_selected_symbols
            ),
            "gnn_promoted_files_in_delivered_evidence": list(
                self.gnn_promoted_files_in_delivered_evidence
            ),
            "rank_deltas_top10": dict(self.rank_deltas_top10),
        }


@dataclass
class RetrievalResult:
    intent: Intent
    file_candidates: list[RankedFileCandidate]
    all_symbol_candidates: list[RankedSymbolCandidate]
    symbol_seeds_by_symptom: dict[int, list[RankedSymbolCandidate]]
    retrieval_ms: float
    gnn_ms: float
    gnn_active: bool
    semantic_active: bool
    gnn_diagnostics: GNNFusionDiagnostics = field(default_factory=GNNFusionDiagnostics)
    stage_debug: dict[str, Any] = field(default_factory=dict)


def _category_multiplier(cat: SourceCategory, intent: Intent) -> float:
    """Consistent category prior respecting explicit intent (never blanket exclusion)."""
    if cat == SourceCategory.PRODUCTION:
        return 1.0
    if cat == SourceCategory.TEST:
        return 1.0 if intent.wants_tests else 0.28
    if cat == SourceCategory.GENERATED:
        return 0.70 if intent.wants_schema_or_type else 0.18
    if cat == SourceCategory.CONFIG_MIGRATION:
        return 0.22
    if cat == SourceCategory.FIXTURE_MOCK:
        return 0.20
    if cat == SourceCategory.DOCS:
        return 0.25
    if cat == SourceCategory.EXAMPLE_TUTORIAL:
        return 0.22
    if cat == SourceCategory.TYPE_DECLARATION:
        return 0.95 if intent.wants_schema_or_type else 0.55
    if cat == SourceCategory.VENDOR:
        return 0.05
    return 0.5


def _symbol_role_multiplier(role: str, intent: Intent) -> float:
    """Balanced structural role multiplier aligned to parsed intent operations."""
    if intent.wants_schema_or_type:
        if role in ("schema_dto", "schema_helper", "data_model", "declaration", "container"):
            return 1.35
        return 0.90
    if role == "repo_mutation":
        is_mut_q = (
            intent.has_concurrency_cue
            or "update" in intent.operations
            or "patch" in intent.operations
        )
        return 1.45 if is_mut_q else 1.12
    if role == "route_handler":
        return 1.35
    if role == "query_or_replay":
        is_q = any(
            op in intent.operations
            for op in ("replay", "query", "redirect", "deliver")
        )
        return 1.30 if is_q else 1.05
    if role == "query_contract":
        is_q = any(op in intent.operations for op in ("replay", "query", "dedup"))
        return 1.25 if is_q else 1.05
    if role == "mutation_or_flow":
        is_mut_q = intent.has_concurrency_cue or any(
            op in intent.operations
            for op in ("patch", "update", "create", "delete", "signin", "exchange")
        )
        return 1.35 if is_mut_q else 1.05
    if role in ("validator", "constructor_validator"):
        return 1.45 if intent.has_validation_cue else 1.18
    if role == "ui_handler":
        return 1.35 if ("render" in intent.operations or intent.has_validation_cue) else 1.10
    if role == "model_init":
        return 1.30 if intent.has_concurrency_cue else 1.05
    if role == "executable":
        return 1.08
    if role == "data_model":
        return 0.95
    if role in ("schema_dto", "schema_helper"):
        return 0.48
    if role in ("declaration", "container"):
        return 0.55
    if role == "test":
        return 1.0 if intent.wants_tests else 0.25
    if role in ("generated", "generated_const"):
        return 0.15
    return 0.85


def _char_trigram_vec(text: str, dim: int = 256) -> np.ndarray:
    """Deterministic hashed character 3-gram vector in Pure NumPy (zero external encoder)."""
    vec = np.zeros(dim, dtype=np.float32)
    clean = re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
    if len(clean) < 3:
        return vec
    padded = f" {clean} "
    for i in range(len(padded) - 2):
        tri = padded[i : i + 3]
        h = (ord(tri[0]) * 131 + ord(tri[1]) * 17 + ord(tri[2])) % dim
        vec[h] += 1.0
    norm = float(np.linalg.norm(vec))
    if norm > 0.0:
        vec /= norm
    return vec


@dataclass(frozen=True)
class _GNNPriorOutcome:
    priors: dict[str, float]
    ms: float
    ok: bool
    degraded: bool
    model_id: str
    actual_ranker: str
    torch_imported: bool
    candidates_count: int
    score_span: float
    top_margin: float
    fallback_reason: str | None = None


def _compute_gnn_file_prior(
    snap: SnapshotHandle,
    intent: Intent,
    *,
    engine: InferenceEngine | None,
    deadline_monotonic: float | None,
    cancel_event: threading.Event | None,
) -> _GNNPriorOutcome:
    """Run the frozen file-level Rel-GATv2 GNN prior without touching trained weights/schema."""
    t0 = time.perf_counter()
    try:
        from ontograph.inference.config import RankingMode
        from ontograph.inference.engine import InferenceEngine as _IE

        eng = engine if engine is not None else _IE()
        loc = eng.locate(
            snap.workspace_root,
            query=intent.cleaned_query or intent.raw_query,
            mode=RankingMode.GRAPH,
            cache_dir=snap.cache_dir,
            explicit_paths=intent.explicit_paths,
            explicit_symbols=intent.explicit_symbols,
            explicit_routes=intent.explicit_routes,
            include_tests=intent.wants_tests,
            include_docs=False,
            limit=32,
            deadline_monotonic=deadline_monotonic,
            cancel_event=cancel_event,
        )
        priors: dict[str, float] = {}
        raw_scores = [float(c.score) for c in loc.candidates]
        score_span = 0.0
        top_margin = 0.0
        if raw_scores:
            max_s = max(raw_scores)
            min_s = min(raw_scores)
            score_span = max(0.0, max_s - min_s)
            ref_idx = min(4, len(raw_scores) - 1)
            top_margin = max(0.0, raw_scores[0] - raw_scores[ref_idx])
            denom = max(score_span, 1e-6)
            for idx, cand in enumerate(loc.candidates):
                # Combine normalized GNN score and reciprocal rank cleanly into [0, 1].
                norm_s = (float(cand.score) - min_s) / denom if score_span >= 1e-6 else 0.5
                rr = 1.0 / (1.0 + 0.15 * idx)
                priors[cand.path] = 0.5 * norm_s + 0.5 * rr

        rm = loc.ranking
        is_genuine_gnn = rm.actual_ranker == "compact_gnn" and not rm.degraded
        ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return _GNNPriorOutcome(
            priors=priors,
            ms=ms,
            ok=True,
            degraded=not is_genuine_gnn,
            model_id=str(rm.model_id or ""),
            actual_ranker=str(rm.actual_ranker or ""),
            torch_imported="torch" in sys.modules,
            candidates_count=len(loc.candidates),
            score_span=round(score_span, 6),
            top_margin=round(top_margin, 6),
            fallback_reason=rm.fallback_reason,
        )
    except Exception as exc:
        ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return _GNNPriorOutcome(
            priors={},
            ms=ms,
            ok=False,
            degraded=True,
            model_id="",
            actual_ranker="unavailable",
            torch_imported="torch" in sys.modules,
            candidates_count=0,
            score_span=0.0,
            top_margin=0.0,
            fallback_reason=f"gnn_error:{type(exc).__name__}",
        )


def _compute_lexical_concentration(
    file_scores: dict[str, float],
    anchor_files: set[str],
    intent: Intent,
) -> float:
    """Measure how concentrated pre-GNN lexical/structural scores are on a single top file."""
    weighted: list[float] = []
    for fp, sc in file_scores.items():
        cat = classify_source_path(fp)
        mult = 1.0 if fp in anchor_files else _category_multiplier(cat, intent)
        val = sc * mult + (0.25 if fp in anchor_files else 0.0)
        if val > 0.0:
            weighted.append(val)
    if not weighted:
        return 0.0
    if len(weighted) == 1:
        return 1.0
    weighted.sort(reverse=True)
    top5 = weighted[:5]
    denom = sum(top5)
    if denom <= 0.0:
        return 0.0
    top1_share = top5[0] / denom
    uniform_share = 1.0 / len(top5)
    norm = (top1_share - uniform_share) / max(1e-6, 1.0 - uniform_share)
    return round(max(0.0, min(1.0, norm)), 4)


def _resolve_adaptive_gnn_weight(
    *,
    requested_mode: GNNFusionMode,
    outcome: _GNNPriorOutcome,
    anchor_files: set[str],
    lexical_concentration: float,
    is_exact_mode: bool = False,
) -> tuple[float, bool, str | None, float | None]:
    """Compute evidence-based GNN fusion weight, allowing clean override down to 0.0."""
    top15_gnn = {
        fp
        for fp, _ in sorted(outcome.priors.items(), key=lambda kv: (-kv[1], kv[0]))[:15]
    }
    anchor_agree: float | None = None
    if anchor_files:
        hits = sum(1 for af in anchor_files if af in top15_gnn)
        anchor_agree = round(hits / len(anchor_files), 4)

    if not outcome.ok or outcome.degraded or outcome.candidates_count == 0:
        reason = outcome.fallback_reason or "gnn_unavailable_or_degraded"
        return 0.0, True, reason, anchor_agree

    if outcome.candidates_count >= 2 and outcome.score_span < 1e-4:
        return 0.0, True, "degenerate_gnn_scores", anchor_agree

    if requested_mode == "fixed":
        return 0.024, False, None, anchor_agree

    # Adaptive mode: permit strong exact-anchor or anchor-contradiction evidence to override
    # GNN weight cleanly down to 0.0 AFTER genuine GNN inference has been evaluated!
    if is_exact_mode and anchor_files:
        return 0.0, True, "exact_anchor_override", anchor_agree
    if len(anchor_files) >= 2 and anchor_agree is not None and anchor_agree == 0.0:
        return 0.0, True, "strong_anchor_contradiction", anchor_agree
    if (
        len(anchor_files) >= 1
        and anchor_agree is not None
        and anchor_agree == 0.0
        and lexical_concentration >= 0.65
    ):
        return 0.0, True, "strong_anchor_lexical_override", anchor_agree

    # Otherwise adapt weight inversely to lexical concentration and proportionally to GNN margin.
    w_base = 0.044 * (1.0 - 0.60 * lexical_concentration)
    conf = min(1.0, max(0.40, outcome.score_span / 0.15))
    anchor_mod = (0.45 + 0.55 * anchor_agree) if anchor_agree is not None else 1.0
    eff_w = round(max(0.008, min(0.045, w_base * conf * anchor_mod)), 6)
    return eff_w, False, None, anchor_agree


def retrieve_candidates(
    snap: SnapshotHandle,
    aux: V3AuxIndex,
    intent: Intent,
    *,
    config: V3Config | None = None,
    engine: InferenceEngine | None = None,
    deadline_monotonic: float | None = None,
    cancel_event: threading.Event | None = None,
    file_pool_limit: int = 144,
    symbol_pool_limit: int = 120,
) -> RetrievalResult:
    """Execute Section 7B multi-channel retrieval, RRF fusion, and optional GNN file prior."""
    t0 = time.perf_counter()
    cfg = config if config is not None else active_v3_config()
    rrf_k = 60.0

    file_scores: dict[str, float] = defaultdict(float)
    file_channels: dict[str, dict[str, int]] = defaultdict(dict)
    file_symptoms: dict[str, set[int]] = defaultdict(set)
    anchor_files: set[str] = set()

    sym_by_id: dict[int, SymbolRef] = {}
    sym_scores: dict[int, float] = defaultdict(float)
    sym_channels: dict[int, dict[str, int]] = defaultdict(dict)
    sym_symptoms: dict[int, set[int]] = defaultdict(set)
    anchor_syms: set[int] = set()

    def _add_file_hit(
        fp: str, channel: str, rank: int, weight: float, s_idx: int | None = None
    ) -> None:
        if not fp:
            return
        if channel not in file_channels[fp] or rank < file_channels[fp][channel]:
            file_channels[fp][channel] = rank
        file_scores[fp] += weight / (rrf_k + rank)
        if s_idx is not None:
            file_symptoms[fp].add(s_idx)

    def _add_sym_hit(
        sym: SymbolRef, channel: str, rank: int, weight: float, s_idx: int | None = None
    ) -> None:
        sym_by_id[sym.node_id] = sym
        if channel not in sym_channels[sym.node_id] or rank < sym_channels[sym.node_id][channel]:
            sym_channels[sym.node_id][channel] = rank
        sym_scores[sym.node_id] += weight / (rrf_k + rank)
        if s_idx is not None:
            sym_symptoms[sym.node_id].add(s_idx)

    # ------------------------------------------------------------------
    # Channel 1: Exact Anchors (paths, symbols, quoted literals, routes)
    # ------------------------------------------------------------------
    for idx_p, ep in enumerate(intent.explicit_paths, start=1):
        matched_rows = aux.conn.execute(
            "SELECT file_path FROM v3_files WHERE file_path = ? OR file_path LIKE ? LIMIT 6",
            (ep, f"%/{ep}"),
        ).fetchall()
        for r in matched_rows:
            fp = str(r["file_path"])
            anchor_files.add(fp)
            _add_file_hit(fp, "exact_path", idx_p, 4.0)
            for sref in aux.conn.execute(
                "SELECT * FROM v3_symbols_meta WHERE file_path = ? ORDER BY line_start LIMIT 12",
                (fp,),
            ).fetchall():
                sym = aux._row_to_symbol_ref(sref)
                _add_sym_hit(sym, "exact_path_sym", idx_p, 1.5)

    for idx_s, es in enumerate(intent.explicit_symbols, start=1):
        hits = aux.find_symbol_refs(es, limit=8)
        for h_i, sym in enumerate(hits, start=1):
            anchor_syms.add(sym.node_id)
            anchor_files.add(sym.file_path)
            _add_sym_hit(sym, "exact_symbol", idx_s + h_i - 1, 5.0)
            _add_file_hit(sym.file_path, "exact_symbol_file", idx_s + h_i - 1, 3.0)

    for idx_l, lit in enumerate(intent.literals, start=1):
        lit_terms = _clean_lexical_terms(lit)
        if lit_terms:
            for r_i, (sym, _sc) in enumerate(aux.search_symbol_fts(lit_terms, limit=10), start=1):
                _add_sym_hit(sym, f"literal_{idx_l}", r_i, 2.2)
                _add_file_hit(sym.file_path, f"literal_file_{idx_l}", r_i, 1.5)

    # ------------------------------------------------------------------
    # Channel 2: File BM25 (global cleaned query + per-symptom clauses)
    # ------------------------------------------------------------------
    symptom_list = (
        list(intent.symptoms) if intent.symptoms else [intent.cleaned_query or intent.raw_query]
    )
    file_queries: list[tuple[str, str, float, int | None]] = []
    if intent.cleaned_query:
        file_queries.append(("file_bm25_all", intent.cleaned_query, 1.4, None))
    for s_idx, clause in enumerate(symptom_list):
        c_terms = _clean_lexical_terms(clause)
        if c_terms:
            file_queries.append((f"file_bm25_s{s_idx}", " ".join(c_terms[:14]), 1.6, s_idx))

    for ch_name, q_str, w_f, s_idx_f in file_queries:
        if cancel_event is not None and cancel_event.is_set():
            break
        lex_out = run_fts_bm25(
            snap,
            q_str,
            limit=max(60, file_pool_limit),
            include_tests=True,
            include_docs=False,
            deadline_monotonic=deadline_monotonic,
            cancel_event=cancel_event,
        )
        # Apply independent per-category quotas so generated/test files never drown production!
        cat_counts: dict[SourceCategory, int] = defaultdict(int)
        cat_caps: dict[SourceCategory, int] = {
            SourceCategory.PRODUCTION: 64,
            SourceCategory.TYPE_DECLARATION: 12,
            SourceCategory.TEST: 16 if intent.wants_tests else 6,
            SourceCategory.GENERATED: 4,
            SourceCategory.CONFIG_MIGRATION: 4,
            SourceCategory.FIXTURE_MOCK: 4,
            SourceCategory.DOCS: 4,
            SourceCategory.EXAMPLE_TUTORIAL: 4,
            SourceCategory.VENDOR: 0,
        }
        kept_rank = 0
        for hit in lex_out.hits:
            cat = classify_source_path(hit.path)
            if cat_counts[cat] >= cat_caps.get(cat, 6):
                continue
            cat_counts[cat] += 1
            kept_rank += 1
            _add_file_hit(hit.path, ch_name, kept_rank, w_f, s_idx=s_idx_f)

    # ------------------------------------------------------------------
    # Channel 3: Independent Symbol BM25 (`v3_symbol_fts`) + Symptom Split
    # ------------------------------------------------------------------
    sym_queries: list[tuple[str, list[str], float, int | None]] = []
    all_terms = _clean_lexical_terms(intent.cleaned_query or intent.raw_query)
    if all_terms:
        sym_queries.append(("sym_bm25_all", all_terms, 1.8, None))
    for s_idx, clause in enumerate(symptom_list):
        c_terms = _clean_lexical_terms(clause)
        if c_terms:
            # Also include operation keywords explicitly implied by this symptom clause!
            c_low = clause.lower()
            extra_ops = [
                op
                for op, kws in _OPERATION_KEYWORDS.items()
                if any(kw in c_low for kw in kws) and op not in c_terms
            ]
            sym_queries.append((f"sym_bm25_s{s_idx}", [*c_terms[:12], *extra_ops[:4]], 2.2, s_idx))

    for ch_name, q_terms, w_s, s_idx_s in sym_queries:
        if cancel_event is not None and cancel_event.is_set():
            break
        excl = ("vendor",) if intent.wants_tests else ("vendor", "generated")
        sym_hits = aux.search_symbol_fts(q_terms, limit=56, exclude_categories=excl)
        # Per-file quota inside symbol channel prevents one noisy file from taking 20 slots.
        per_file_cnt: dict[str, int] = defaultdict(int)
        kept = 0
        for sym, _score in sym_hits:
            if per_file_cnt[sym.file_path] >= 5:
                continue
            per_file_cnt[sym.file_path] += 1
            kept += 1
            _add_sym_hit(sym, ch_name, kept, w_s, s_idx=s_idx_s)
            _add_file_hit(sym.file_path, f"{ch_name}_file", kept, w_s * 0.45, s_idx=s_idx_s)

    # ------------------------------------------------------------------
    # Channel 4: Protocol / Route / UI-Action Structural Matching
    # ------------------------------------------------------------------
    proto_terms = [t for t in all_terms if len(t) >= 4][:10]
    if proto_terms or intent.explicit_routes:
        proto_rows = aux.conn.execute(
            "SELECT DISTINCT file_path, symbol_qualname, protocol, method, endpoint, role "
            "FROM v3_protocols LIMIT 600"
        ).fetchall()
        p_scored: list[tuple[float, str, str, int | None]] = []
        for pr in proto_rows:
            fp = str(pr["file_path"])
            sq = str(pr["symbol_qualname"])
            ep = str(pr["endpoint"]).lower()
            meth = str(pr["method"]).lower()
            fp_low = fp.lower()
            sc = 0.0
            if any(rt.lower() in ep for rt in intent.explicit_routes):
                sc += 4.0
            for t in proto_terms:
                if t in ep or t in sq.lower():
                    sc += 1.2
                elif t in fp_low:
                    sc += 0.4
            if meth in intent.operations:
                sc += 1.5
            if sc >= 1.5:
                # Attribute protocol match to whichever symptom clause overlaps best
                best_si: int | None = None
                best_ov = 0
                for s_idx, clause in enumerate(symptom_list):
                    c_low = clause.lower()
                    ov = sum(
                        1
                        for tok in split_code_identifier(f"{sq} {ep}")
                        if len(tok) >= 3 and tok.lower() in c_low
                    )
                    if ov > best_ov:
                        best_ov = ov
                        best_si = s_idx
                p_scored.append((sc, fp, sq, best_si))
        p_scored.sort(key=lambda x: (-x[0], x[1], x[2]))
        for p_rank, (_sc, fp, sq, best_si) in enumerate(p_scored[:20], start=1):
            hits = aux.find_symbol_refs(sq, file_path=fp, limit=1)
            for sym in hits:
                _add_sym_hit(sym, "protocol_match", p_rank, 1.9, s_idx=best_si)
                _add_file_hit(fp, "protocol_file", p_rank, 1.3, s_idx=best_si)

    # ------------------------------------------------------------------
    # Channel 5: Frozen Rel-GATv2 GNN Adaptive Ranking Fusion
    # Runs BEFORE prelim_files symbol promotion so structurally connected files discovered
    # or boosted by GNN genuinely participate in symbol seeding and downstream causal tracing,
    # while stronger anchor/lexical evidence can override GNN weight cleanly down to 0.0.
    # ------------------------------------------------------------------
    def _pre_gnn_key(kv: tuple[str, float]) -> tuple[float, str]:
        fp_k, sc_k = kv
        mult_k = (
            1.0
            if fp_k in anchor_files
            else _category_multiplier(classify_source_path(fp_k), intent)
        )
        return (-(sc_k * mult_k + (0.25 if fp_k in anchor_files else 0.0)), fp_k)

    pre_gnn_sorted = sorted(file_scores.items(), key=_pre_gnn_key)
    pre_gnn_ranks: dict[str, int] = {
        fp: idx for idx, (fp, _sc) in enumerate(pre_gnn_sorted, start=1)
    }
    lex_conc = _compute_lexical_concentration(file_scores, anchor_files, intent)

    eff_gnn_mode = cfg.effective_gnn_mode()
    gnn_priors: dict[str, float] = {}
    gnn_ms = 0.0
    gnn_executed = False
    gnn_active = False
    gnn_weight = 0.0
    override_applied = False
    override_reason: str | None = None
    anchor_gnn_agree: float | None = None
    gnn_outcome: _GNNPriorOutcome | None = None

    if eff_gnn_mode == "off":
        override_reason = "disabled_by_config"
    elif cancel_event is not None and cancel_event.is_set():
        override_applied = True
        override_reason = "cancelled"
    else:
        # Execute genuine frozen Rel-GATv2 GNN inference on fault localization whenever available;
        # stronger exact-anchor or contradiction evidence can still override weight cleanly to 0.0.
        gnn_executed = True
        gnn_outcome = _compute_gnn_file_prior(
            snap,
            intent,
            engine=engine,
            deadline_monotonic=deadline_monotonic,
            cancel_event=cancel_event,
        )
        gnn_ms = gnn_outcome.ms
        gnn_priors = gnn_outcome.priors
        (
            gnn_weight,
            override_applied,
            override_reason,
            anchor_gnn_agree,
        ) = _resolve_adaptive_gnn_weight(
            requested_mode=eff_gnn_mode,
            outcome=gnn_outcome,
            anchor_files=anchor_files,
            lexical_concentration=lex_conc,
            is_exact_mode=(intent.mode == "exact" and bool(anchor_files or anchor_syms)),
        )
        gnn_active = gnn_weight > 0.0
        if gnn_active:
            disc_w = round(0.85 * (gnn_weight / 0.024), 4)
            for g_rank, (fp, _gp) in enumerate(
                sorted(gnn_priors.items(), key=lambda kv: (-kv[1], kv[0]))[:24], start=1
            ):
                if "gnn_prior" not in file_channels[fp] or g_rank < file_channels[fp]["gnn_prior"]:
                    file_channels[fp]["gnn_prior"] = g_rank
                if fp not in file_scores:
                    cat_g = classify_source_path(fp)
                    if cat_g in (SourceCategory.PRODUCTION, SourceCategory.TYPE_DECLARATION) or (
                        intent.wants_tests and cat_g == SourceCategory.TEST
                    ):
                        _add_file_hit(fp, "gnn_prior", g_rank, disc_w)

    # Promote relevant executable & query-contract symbols across top-24 fused files (AFTER GNN
    # fusion!). NEVER exclude ordinary `executable` functions: score every eligible symbol inside
    # each top file by FTS5 BM25 match, distinct corpus-specific query-term coverage, and role!
    total_prod_syms, term_dfs = aux.term_document_frequencies(all_terms[:16])
    term_spec: dict[str, float] = {}
    for t_k in all_terms[:16]:
        tk_norm = re.sub(r"[^A-Za-z0-9_]", "", t_k).lower()
        if len(tk_norm) < 2:
            continue
        df_val = term_dfs.get(tk_norm, 0)
        df_ratio = (df_val / max(1, total_prod_syms)) if total_prod_syms > 0 else 0.0
        # Softly downweight ubiquitous repo-wide terms without any hard DF cutoff.
        term_spec[tk_norm] = 1.0 / (1.0 + math.log1p(df_ratio * 18.0))

    prelim_files = sorted(
        file_scores.items(),
        key=lambda kv: (
            -(
                (
                    kv[1]
                    * (
                        1.0
                        if kv[0] in anchor_files
                        else _category_multiplier(classify_source_path(kv[0]), intent)
                    )
                )
                + (
                    gnn_weight
                    * gnn_priors.get(kv[0], 0.0)
                    * (
                        1.0
                        if kv[0] in anchor_files
                        else _category_multiplier(classify_source_path(kv[0]), intent)
                    )
                )
                + (0.25 if kv[0] in anchor_files else 0.0)
            ),
            kv[0],
        ),
    )[:24]
    prelim_prod_paths = [
        fp
        for fp, _fs in prelim_files
        if classify_source_path(fp) in (SourceCategory.PRODUCTION, SourceCategory.TYPE_DECLARATION)
    ]

    # Recall-only FTS5 recovery inside top-24 fused production files (including GNN-promoted!):
    # strictly skip symbols already scored by global FTS channels to avoid double-counting BM25!
    if prelim_prod_paths and all_terms:
        in_file_fts = aux.search_symbol_fts_in_files(prelim_prod_paths, all_terms[:16], limit=72)
        per_f_fts: dict[str, int] = defaultdict(int)
        fts_kept = 0
        for sym, _bm_sc in in_file_fts:
            if sym.node_id in sym_scores:
                continue
            if (
                sym.symbol_role in ("declaration", "container", "schema_dto", "generated_const")
                and not intent.wants_schema_or_type
            ):
                continue
            if per_f_fts[sym.file_path] >= 4:
                continue
            per_f_fts[sym.file_path] += 1
            fts_kept += 1
            matched_sis = sorted(file_symptoms.get(sym.file_path, set())) or [0]
            for si in matched_sis:
                _add_sym_hit(sym, "file_fts_recover", fts_kept, 0.90, s_idx=si)

    for f_rank, (fp, _fs) in enumerate(prelim_files, start=1):
        f_cat = classify_source_path(fp)
        if f_cat not in (SourceCategory.PRODUCTION, SourceCategory.TYPE_DECLARATION):
            continue
        f_syms = aux.conn.execute(
            "SELECT * FROM v3_symbols_meta WHERE file_path = ? "
            "AND symbol_role NOT IN ('test','generated','generated_const','declaration',"
            "'container','schema_dto') ORDER BY line_start ASC",
            (fp,),
        ).fetchall()
        if not f_syms:
            continue
        node_ids_f = [int(r["node_id"]) for r in f_syms]
        body_map = aux.symbol_body_summary(node_ids_f)
        # Rank ALL executable / query-contract / validator / mutation symbols in this file fairly,
        # using BM25-style body length normalization so long boilerplate methods never drown tight
        # focal functions (e.g. concise route handlers, constructors, or cursor helpers)!
        name_op_promos: list[tuple[float, SymbolRef, list[int]]] = []
        body_promos: list[tuple[float, SymbolRef, list[int]]] = []
        for r in f_syms:
            sym = aux._row_to_symbol_ref(r)
            s_name_low = f"{sym.qualname} {sym.short_name}".lower()
            s_body_low = body_map.get(sym.node_id, "").lower()
            s_sig_low = sym.signature.lower()
            op_match = sum(1 for op in intent.operations if op in s_name_low)
            name_spec = sum(
                w for tok, w in term_spec.items() if len(tok) >= 3 and tok in s_name_low
            )
            sig_spec = sum(
                w for tok, w in term_spec.items() if len(tok) >= 3 and tok in s_sig_low
            )
            raw_body_spec = sum(
                w for tok, w in term_spec.items() if len(tok) >= 3 and tok in s_body_low
            )
            body_len_norm = math.log2(2.0 + len(s_body_low) / 180.0)
            body_spec = raw_body_spec / body_len_norm
            role_is_special = sym.symbol_role in (
                "validator",
                "constructor_validator",
                "route_handler",
                "repo_mutation",
                "query_or_replay",
                "query_contract",
                "ui_handler",
                "model_init",
            )
            if name_spec == 0.0 and raw_body_spec == 0.0 and op_match == 0 and not role_is_special:
                continue
            matched_sis = [
                si
                for si, cl in enumerate(symptom_list)
                if any(
                    tok.lower() in cl.lower()
                    for tok in split_code_identifier(sym.short_name)
                    if len(tok) >= 3
                )
                or any(
                    op in s_name_low
                    and any(kw in cl.lower() for kw in _OPERATION_KEYWORDS.get(op, ()))
                    for op in intent.operations
                )
            ]
            if not matched_sis:
                matched_sis = sorted(file_symptoms.get(fp, set()))
            sis_out = matched_sis or [0]

            if op_match > 0 or sym.symbol_role in (
                "validator",
                "constructor_validator",
                "route_handler",
                "repo_mutation",
                "ui_handler",
                "model_init",
            ):
                base_op = 1.65 if op_match > 0 else 0.85
                sc_no = (
                    base_op
                    + 0.35 * min(op_match, 2)
                    + 0.15 * min(name_spec, 2.5)
                    + 0.10 * min(sig_spec, 2.0)
                    + (0.25 if role_is_special else 0.0)
                )
                name_op_promos.append((sc_no, sym, sis_out))
            if (
                sym.node_id not in sym_scores
                and (raw_body_spec > 0.0 or name_spec > 0.0)
                and sym.symbol_role
                in (
                    "executable",
                    "query_or_replay",
                    "query_contract",
                )
            ):
                sc_bd = (
                    0.70 * min(body_spec, 3.5)
                    + 0.45 * min(name_spec, 2.5)
                    + 0.25 * min(sig_spec, 2.0)
                    + 0.20
                )
                body_promos.append((sc_bd, sym, sis_out))

        name_op_promos.sort(key=lambda x: (-x[0], x[1].line_start))
        body_promos.sort(key=lambda x: (-x[0], x[1].line_start))
        seen_p: set[int] = set()
        merged_promos: list[tuple[float, SymbolRef, list[int]]] = []
        for entry in (*name_op_promos[:6], *body_promos[:4]):
            if entry[1].node_id not in seen_p:
                seen_p.add(entry[1].node_id)
                merged_promos.append(entry)
        for _p_idx, (sc_p, sym, sis) in enumerate(merged_promos[:9], start=1):
            w_p = min(1.55, max(0.55, sc_p * 0.65))
            for si in sis:
                _add_sym_hit(sym, "file_role_promote", f_rank, w_p, s_idx=si)

    # ------------------------------------------------------------------
    # Final File Ranking (bounded pool, default 144)
    # ------------------------------------------------------------------
    ranked_files: list[RankedFileCandidate] = []
    for fp, rrf_s in file_scores.items():
        cat = classify_source_path(fp)
        is_anc = fp in anchor_files
        cat_mult = 1.0 if is_anc else _category_multiplier(cat, intent)
        gp = gnn_priors.get(fp, 0.0) if gnn_active else 0.0
        # Adaptive additive GNN fusion: stronger anchor/lexical signals override cleanly!
        comb = (rrf_s * cat_mult) + (gnn_weight * gp * cat_mult)
        if is_anc:
            comb += 0.25
        ranked_files.append(
            RankedFileCandidate(
                file_path=fp,
                source_category=cat,
                rrf_score=round(rrf_s, 6),
                gnn_prior=round(gp, 6),
                combined_score=round(comb, 6),
                channel_ranks=dict(file_channels[fp]),
                symptom_hits=set(file_symptoms[fp]),
                is_anchor=is_anc,
            )
        )
    ranked_files.sort(key=lambda c: (-c.combined_score, -c.rrf_score, c.file_path))
    ranked_files = ranked_files[:file_pool_limit]
    file_prior_map = {c.file_path: c.combined_score for c in ranked_files}

    # Compute local-only GNN ranking contribution diagnostics (zero LLM token cost).
    promoted_by_gnn: list[str] = []
    demoted_by_gnn: list[str] = []
    rank_deltas_top10: dict[str, int | None] = {}
    pre_gnn_top10 = tuple(fp for fp, _sc in pre_gnn_sorted[:10])
    gnn_top10 = tuple(
        fp for fp, _gp in sorted(gnn_priors.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    )
    fused_top10 = tuple(fc.file_path for fc in ranked_files[:10])
    if gnn_active:
        for post_rank, fc in enumerate(ranked_files[:20], start=1):
            pre_r = pre_gnn_ranks.get(fc.file_path)
            if pre_r is None:
                promoted_by_gnn.append(fc.file_path)
                if post_rank <= 10:
                    rank_deltas_top10[fc.file_path] = None
            else:
                delta = pre_r - post_rank
                if delta > 0:
                    promoted_by_gnn.append(fc.file_path)
                elif delta < 0:
                    demoted_by_gnn.append(fc.file_path)
                if post_rank <= 10 and delta != 0:
                    rank_deltas_top10[fc.file_path] = delta

    # Final Symbol Ranking & Per-Symptom Seed Partitioning (with soft rare-term coverage bonus)
    sem_active = False
    q_vec: np.ndarray | None = None
    if cfg.v3_semantic and sym_by_id:
        q_vec = _char_trigram_vec(intent.cleaned_query or intent.raw_query)
        sem_active = float(np.linalg.norm(q_vec)) > 0.0

    all_sym_bodies = aux.symbol_body_summary(list(sym_by_id.keys()))
    ranked_syms: list[RankedSymbolCandidate] = []
    for nid, sym in sym_by_id.items():
        cat = classify_source_path(sym.file_path)
        is_anc = nid in anchor_syms
        cat_mult = 1.0 if is_anc else _category_multiplier(cat, intent)
        role_mult = 1.0 if is_anc else _symbol_role_multiplier(sym.symbol_role, intent)
        f_prior = file_prior_map.get(sym.file_path, 0.0)
        sem_bonus = 0.0
        if sem_active and q_vec is not None:
            s_vec = _char_trigram_vec(f"{sym.file_path} {sym.qualname} {sym.signature}")
            cos = float(np.dot(q_vec, s_vec))
            if not math.isnan(cos) and cos > 0.0:
                sem_bonus = 0.015 * cos

        # Gentle distinct rare-term tie-breaker normalized by body length (no bloat bias).
        body_txt = all_sym_bodies.get(nid, "").lower()
        name_hay = f"{sym.qualname} {sym.short_name} {sym.signature}".lower()
        name_spec_s = sum(
            w for tok, w in term_spec.items() if len(tok) >= 3 and tok in name_hay
        )
        body_spec_s = sum(
            w for tok, w in term_spec.items() if len(tok) >= 3 and tok in body_txt
        ) / math.log2(2.0 + len(body_txt) / 180.0)
        cov_bonus = 0.004 * min(name_spec_s, 2.5) + 0.003 * min(body_spec_s, 2.5)

        base_rrf = sym_scores[nid]
        comb = (
            (base_rrf * cat_mult * role_mult)
            + (0.35 * f_prior * role_mult)
            + (cov_bonus * cat_mult)
            + sem_bonus
        )
        if is_anc:
            comb += 0.30
        ranked_syms.append(
            RankedSymbolCandidate(
                symbol=sym,
                source_category=cat,
                rrf_score=round(base_rrf, 6),
                role_multiplier=round(role_mult, 4),
                file_prior=round(f_prior, 6),
                semantic_bonus=round(sem_bonus, 6),
                combined_score=round(comb, 6),
                channel_ranks=dict(sym_channels[nid]),
                symptom_hits=set(sym_symptoms[nid]),
                is_anchor=is_anc,
            )
        )
    ranked_syms.sort(
        key=lambda c: (-c.combined_score, -c.rrf_score, c.symbol.file_path, c.symbol.line_start)
    )
    ranked_syms = ranked_syms[:symbol_pool_limit]

    selected_sym_files = {c.symbol.file_path for c in ranked_syms[:32]}
    gnn_promoted_with_syms = tuple(fp for fp in promoted_by_gnn[:10] if fp in selected_sym_files)

    gnn_diagnostics = GNNFusionDiagnostics(
        requested_mode=eff_gnn_mode,
        gnn_executed=gnn_executed,
        gnn_active=gnn_active,
        model_id=gnn_outcome.model_id if gnn_outcome is not None else "",
        actual_ranker=gnn_outcome.actual_ranker if gnn_outcome is not None else "",
        torch_imported=(
            gnn_outcome.torch_imported if gnn_outcome is not None else ("torch" in sys.modules)
        ),
        gnn_ms=gnn_ms,
        gnn_candidates_count=gnn_outcome.candidates_count if gnn_outcome is not None else 0,
        gnn_score_span=gnn_outcome.score_span if gnn_outcome is not None else 0.0,
        gnn_top_margin=gnn_outcome.top_margin if gnn_outcome is not None else 0.0,
        lexical_concentration=lex_conc,
        anchor_count=len(anchor_files) + len(anchor_syms),
        anchor_gnn_agreement=anchor_gnn_agree,
        effective_weight=gnn_weight,
        override_applied=override_applied,
        override_reason=override_reason,
        pre_gnn_top10_files=pre_gnn_top10,
        gnn_top10_files=gnn_top10,
        fused_top10_files=fused_top10,
        files_promoted_by_gnn=tuple(promoted_by_gnn[:10]),
        files_demoted_by_gnn=tuple(demoted_by_gnn[:10]),
        gnn_promoted_files_with_selected_symbols=gnn_promoted_with_syms,
        rank_deltas_top10=rank_deltas_top10,
    )

    # Partition seeds per independent symptom clause (strictly respecting per-symptom hits!).
    n_symptoms = max(1, len(symptom_list))
    symptom_term_sets = [set(_clean_lexical_terms(cl)) for cl in symptom_list]
    seeds_by_symptom: dict[int, list[RankedSymbolCandidate]] = {i: [] for i in range(n_symptoms)}
    def _select_diverse_seeds(
        cands: list[RankedSymbolCandidate], limit: int = 16, max_per_file: int = 4
    ) -> list[RankedSymbolCandidate]:
        chosen: list[RankedSymbolCandidate] = []
        overflow: list[RankedSymbolCandidate] = []
        per_f: dict[str, int] = defaultdict(int)
        for c in cands:
            if len(chosen) >= limit:
                break
            if c.is_anchor or per_f[c.symbol.file_path] < max_per_file:
                chosen.append(c)
                per_f[c.symbol.file_path] += 1
            else:
                overflow.append(c)
        if len(chosen) < limit and overflow:
            chosen.extend(overflow[: limit - len(chosen)])
        return chosen

    if n_symptoms == 1:
        seeds_by_symptom[0] = _select_diverse_seeds(ranked_syms, limit=16, max_per_file=4)
    else:
        for si in range(n_symptoms):
            s_terms = symptom_term_sets[si]
            cl_low = symptom_list[si].lower()
            s_ops = {
                op
                for op, kws in _OPERATION_KEYWORDS.items()
                if any((kw in cl_low.split()) if len(kw) <= 4 else (kw in cl_low) for kw in kws)
            }
            scored_si: list[tuple[float, RankedSymbolCandidate]] = []
            for sym_cand in ranked_syms:
                ch_hit = f"sym_bm25_s{si}" in sym_cand.channel_ranks or (
                    si in sym_cand.symptom_hits and len(sym_cand.symptom_hits) == 1
                )
                hay = f"{sym_cand.symbol.file_path} {sym_cand.symbol.qualname}".lower()
                ov_t = sum(1 for t in s_terms if len(t) >= 3 and t in hay)
                ov_op = sum(1 for op in s_ops if op in sym_cand.symbol.short_name.lower())
                if not ch_hit and si not in sym_cand.symptom_hits and ov_t == 0 and ov_op == 0:
                    continue
                # Prefer symbols specifically matching THIS symptom clause over other clauses!
                spec = sym_cand.combined_score
                if f"sym_bm25_s{si}" in sym_cand.channel_ranks:
                    spec += 0.08 / (1.0 + 0.1 * sym_cand.channel_ranks[f"sym_bm25_s{si}"])
                spec += 0.025 * min(ov_t, 4) + 0.04 * min(ov_op, 2)
                # Boost UI handlers/validators when this specific symptom mentions web/form/save!
                ui_cues = ("web", "ui", "interface", "dialog", "form", "button", "saved")
                if any(k in cl_low for k in ui_cues) and sym_cand.symbol.symbol_role in (
                    "ui_handler",
                    "validator",
                ):
                    spec += 0.08
                scored_si.append((spec, sym_cand))
            scored_si.sort(
                key=lambda x: (-x[0], x[1].symbol.file_path, x[1].symbol.line_start)
            )
            seeds_by_symptom[si] = _select_diverse_seeds(
                [c for _, c in scored_si], limit=16, max_per_file=4
            ) or _select_diverse_seeds(ranked_syms, limit=8, max_per_file=3)

    retrieval_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return RetrievalResult(
        intent=intent,
        file_candidates=ranked_files,
        all_symbol_candidates=ranked_syms,
        symbol_seeds_by_symptom=seeds_by_symptom,
        retrieval_ms=retrieval_ms,
        gnn_ms=gnn_ms,
        gnn_active=gnn_active,
        semantic_active=sem_active,
        gnn_diagnostics=gnn_diagnostics,
        stage_debug={
            "symptom_count": n_symptoms,
            "file_pool": len(ranked_files),
            "symbol_pool": len(ranked_syms),
            "anchor_files": len(anchor_files),
            "anchor_symbols": len(anchor_syms),
            "gnn": gnn_diagnostics.to_dict(),
        },
    )


__all__ = [
    "GNNFusionDiagnostics",
    "RankedFileCandidate",
    "RankedSymbolCandidate",
    "RetrievalResult",
    "parse_intent",
    "retrieve_candidates",
]
