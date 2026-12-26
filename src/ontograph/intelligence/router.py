"""Deterministic task-aware intent router and Phase C Adaptive Optimization Controller.

Consolidates Phase 4C `route_task()` with the Phase C cost-aware execution controller:
  - Six internal execution strategies (not new MCP tools):
      1. native_passthrough
      2. exact_structural
      3. diagnostic_localization
      4. hybrid_retrieval
      5. structural_context
      6. output_compression
  - Deterministic, lightweight (<2 ms p95 pure routing), zero-LLM, zero-I/O decision path.
  - Preserves explicit user mode/intent/budget overrides and deterministic ablation toggle.
  - Provides O(log N) indexed exact path/line/symbol resolution and bounded escalation.
"""

from __future__ import annotations

import os
import re
import stat
import time
from collections import Counter
from pathlib import Path
from typing import Any

from ontograph.context_packing.budget import BudgetPolicy, resolve_budget_policy
from ontograph.errors import WorkspaceSecurityError
from ontograph.graph.ontology import NodeKind
from ontograph.inputs.contracts import ProcessedInput
from ontograph.intelligence.contracts import (
    AdaptiveExecutionState,
    AdaptiveRouteDecision,
    EscalationReason,
    ExactStructuralMatch,
    ExactStructuralResolution,
    ExecutionRoute,
    InputKind,
    ResourceConstraints,
    RetrievalStage,
    RouteAnchorEvidence,
    RouteExecutionTrace,
    RouteRequest,
    RoutingDecision,
    TaskIntent,
)

# ---------------------------------------------------------------------------
# Phase 4C intent patterns (preserved for backward-compatible `route_task`)
# ---------------------------------------------------------------------------

_INTENT_PATTERNS: tuple[tuple[TaskIntent, tuple[tuple[str, re.Pattern[str]], ...]], ...] = (
    (
        TaskIntent.BUG_LOCALIZATION,
        (
            (
                "bug_fix",
                re.compile(
                    r"(?i)\b(fix|debug|investigate|diagnos\w*|troubleshoot)\b.{0,24}"
                    r"\b(bug|error|issue|crash|failure|exception|500|404|regression|broken)\b"
                ),
            ),
            (
                "bug_kw",
                re.compile(
                    r"(?i)\b(failing|broken|crashes?|traceback|exception|stack\s*trace|"
                    r"null\s*pointer|typeerror|referenceerror|keyerror|valueerror|"
                    r"http\s*[45]\d{2}|regression|not\s+working|segfault|panic)\b"
                ),
            ),
        ),
    ),
    (
        TaskIntent.CHANGE_IMPACT,
        (
            (
                "impact_kw",
                re.compile(
                    r"(?i)\b(blast\s+radius|change\s+impact|what\s+(?:will\s+)?break\w*|"
                    r"affected\s+by|impact\s+of|safe\s+to\s+(?:change|modify|delete|remove)|"
                    r"if\s+i\s+(?:change|modify|rename|remove))\b"
                ),
            ),
        ),
    ),
    (
        TaskIntent.DEPENDENCY_ANALYSIS,
        (
            (
                "dep_kw",
                re.compile(
                    r"(?i)\b(dependenc\w*|depends?\s+on|who\s+calls|callers?|callees?|"
                    r"imports?\s+graph|trace\s+dep\w*|upstream|downstream|"
                    r"circular\s+depend\w*|dependency\s+cycle|reference\s+chain)\b"
                ),
            ),
        ),
    ),
    (
        TaskIntent.ARCHITECTURE_UNDERSTANDING,
        (
            (
                "arch_kw",
                re.compile(
                    r"(?i)\b(architecture|overview|codebase\s+structure|"
                    r"repo(?:sitory)?\s+(?:structure|layout|overview)|"
                    r"how\s+does\s+(?:this|the)\s+(?:repo|codebase|app|system|service)\s+work|"
                    r"entry\s*points?|onboard\w*|module\s+boundaries|high[- ]level\s+design|"
                    r"explain\s+(?:the\s+)?(?:repo|codebase|architecture))\b"
                ),
            ),
        ),
    ),
    (
        TaskIntent.TESTING,
        (
            (
                "test_kw",
                re.compile(
                    r"(?i)\b(add|write|create|improve|update)\s+"
                    r"(?:unit\s+|integration\s+|regression\s+)?tests?\b|"
                    r"\btest\s+(?:suite|coverage|plan|cases?)\b|\bpytest\b|\bjest\b|\bvitest\b"
                ),
            ),
        ),
    ),
    (
        TaskIntent.REFACTORING,
        (
            (
                "refactor_kw",
                re.compile(
                    r"(?i)\b(refactor\w*|rename\s+|"
                    r"extract\s+(?:method|function|class|module|helper)|"
                    r"decompose|split\s+(?:up\s+)?module|decouple|clean\s+up|"
                    r"simplify|restructure)\b"
                ),
            ),
        ),
    ),
    (
        TaskIntent.CODE_NAVIGATION,
        (
            (
                "nav_kw",
                re.compile(
                    r"(?i)\b(where\s+is|where\s+are|"
                    r"find\s+(?:the\s+)?(?:symbol|function|class|method|file|definition)|"
                    r"definition\s+of|which\s+file\s+(?:defines|contains|implements)|"
                    r"locate\s+(?:the\s+)?(?:exact\s+)?(?:symbol|function|class|method|definition)|"
                    r"go\s+to\s+definition|"
                    r"show\s+(?:me\s+)?(?:where|the\s+definition))\b"
                ),
            ),
        ),
    ),
    (
        TaskIntent.FEATURE_IMPLEMENTATION,
        (
            (
                "feat_kw",
                re.compile(
                    r"(?i)\b(add|implement|create|build|introduce|support|"
                    r"integrate|wire\s+up|enable|expose)\s+[A-Za-z0-9_/-]+"
                ),
            ),
        ),
    ),
)

_TARGET_BY_INTENT: dict[TaskIntent, str] = {
    TaskIntent.BUG_LOCALIZATION: "bug_ranker",
    TaskIntent.ARCHITECTURE_UNDERSTANDING: "architecture",
    TaskIntent.CODE_NAVIGATION: "symbol_or_trace",
    TaskIntent.DEPENDENCY_ANALYSIS: "symbol_or_trace",
    TaskIntent.CHANGE_IMPACT: "symbol_or_trace",
    TaskIntent.FEATURE_IMPLEMENTATION: "task_context",
    TaskIntent.REFACTORING: "task_context",
    TaskIntent.TESTING: "task_context",
    TaskIntent.UNKNOWN: "task_context",
}

# ---------------------------------------------------------------------------
# Phase C bounded, backtracking-safe structural & diagnostic detectors
# ---------------------------------------------------------------------------

_KNOWN_CODE_AND_TEXT_EXTS: frozenset[str] = frozenset(
    {
        "py", "pyi", "ts", "tsx", "js", "jsx", "mjs", "cjs", "go", "rs",
        "java", "kt", "kts", "scala", "cs", "cpp", "cc", "cxx", "c", "h", "hpp",
        "rb", "php", "swift", "dart", "lua", "sh", "bash", "zsh", "ps1",
        "sql", "graphql", "gql", "proto", "vue", "svelte", "astro",
        "html", "css", "scss", "less", "json", "yaml", "yml", "toml",
        "xml", "ini", "cfg", "md", "rst", "txt", "dockerfile", "makefile",
    }
)
_DOC_EXTS: frozenset[str] = frozenset({"md", "rst", "txt"})

# File path with optional :line or :line1-line2 or #Lline (supports Unicode & quoted spaces).
_QUOTED_PATH_REF_RE = re.compile(
    r'["\']([^\r\n"\']{1,240}\.[A-Za-z0-9]{1,10})(?:(?::(\d{1,7})(?:-(\d{1,7}))?)|(?:#L(\d{1,7})(?:-L?(\d{1,7}))?))?["\']'
)
_BARE_PATH_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_/@])((?:\.{1,2}/)?(?:[^\s\"'<>|:*?()\[\],;]{1,180}/)?[^\s\"'<>|:*?()\[\],;/]{1,120}\.[A-Za-z0-9]{1,10})"
    r"(?:(?::(\d{1,7})(?:-(\d{1,7}))?)|(?:#L(\d{1,7})(?:-L?(\d{1,7}))?))?"
)
_PATH_LINES_PHRASE_RE = re.compile(
    r"(?i)\blines?\s+(\d{1,7})(?:\s*(?:-|to|through)\s*(\d{1,7}))?\b"
)
_DOT_SECRET_PATH_RE = re.compile(
    r"(?:^|[\s`'\"])((?:[^\s`'\"/]+/)*(?:\.env(?:\.[A-Za-z0-9_.-]+)?|\.npmrc|\.pypirc|\.netrc))"
    r"(?=[\s`'\",;:?!]|$)"
)

# Qualified & exact symbol patterns across languages (Python, JS/TS, Java, Rust, Go, C++, PHP).
_QUALIFIED_SYM_RE = re.compile(
    r"\b([A-Za-z_][A-Za-z0-9_]{0,64}(?:(?:::|\.|\\|#)[A-Za-z_][A-Za-z0-9_]{1,64}){1,4})\b"
)
_SINGLE_IDENT_RE = re.compile(
    r"^[^\W\d][\w$]{1,127}(?:(?:::|\.|\\|#)[A-Za-z_][\w$]{0,127}){0,4}$", re.UNICODE
)
_EXACT_LOOKUP_SYMBOL_RE = re.compile(
    r"(?i)\b(?:where\s+is|"
    r"find\s+(?:the\s+)?(?:exact\s+)?(?:symbol|function|class|method|definition)(?:\s+of)?|"
    r"definition\s+of|"
    r"locate\s+(?:the\s+)?(?:exact\s+)?(?:symbol|function|class|method|definition)(?:\s+of)?|"
    r"show\s+(?:me\s+)?(?:the\s+)?(?:definition|source|implementation)\s+of|"
    r"go\s+to\s+definition(?:\s+of)?|"
    r"(?:class|function|method|symbol|def|struct|interface|trait))\s+"
    r"`?([^\W\d][\w$]{1,127}(?:(?:::|\.|\\|#)[A-Za-z_][\w$]{0,127}){0,4})`?",
    re.UNICODE,
)
_COMPOUND_IDENT_RE = re.compile(
    r"\b([a-z][a-z0-9]*(?:_[a-z0-9]+)+|[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*|[a-z][a-z0-9]*[A-Z][A-Za-z0-9]*)\b"
)

# Real diagnostic evidence detectors (C.4 — distinct from documentation mentions of "error").
_PY_TRACEBACK_RE = re.compile(
    r'Traceback \(most recent call last\):|File "[^"\r\n]{1,400}", line \d{1,7}'
)
_JS_STACK_RE = re.compile(
    r"(?m)^\s*at\s+(?:async\s+)?[A-Za-z0-9_$.<>]{1,120}\s*\([^)\r\n]{1,300}:\d{1,7}(?::\d{1,6})?\)"
    r"|\bUnhandledPromiseRejection\b"
)
_JAVA_EXC_RE = re.compile(
    r"(?m)^\s*at\s+[A-Za-z0-9_.$]{1,160}\([A-Za-z0-9_.-]{1,120}\.(?:java|kt):\d{1,7}\)"
    r"|Exception in thread\s+[\"']|^\s*Caused by:\s+[A-Za-z0-9_.$]+"
)
_RUST_PANIC_RE = re.compile(
    r"thread '[^'\r\n]{1,120}' panicked at"
    r"|error\[E\d{4}\]:"
    r"|^\s*-->\s*[^\s\r\n]{1,240}\.rs:\d{1,7}:\d{1,6}",
    re.MULTILINE,
)
_GO_PANIC_RE = re.compile(
    r"(?m)^panic:|goroutine\s+\d+\s+\[running\]:|[^\s:()]{1,240}\.go:\d{1,7}\s+\+0x[0-9a-fA-F]+"
)
_COMPILER_DIAG_RE = re.compile(
    r"[^\s()]{1,240}\.[cm]?tsx?\(\d{1,7},\d{1,6}\):\s*error\s+TS\d{3,6}:"
    r"|error\[E\d{4}\]:"
    r"|[^\s:]{1,240}\.(?:c|cc|cpp|cxx|h|hpp|go|rs|java|kt):\d{1,7}(?::\d{1,6})?:\s*(?:fatal\s+)?error:"
    r"|\b(?:SyntaxError|IndentationError|ImportError|ModuleNotFoundError|CompileError)\s*:"
)
_EXCEPTION_COLON_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9_]{1,48}(?:Error|Exception|Fault|Panic))\s*:"
)
_SQL_ERR_RE = re.compile(
    r"(?i)\b(?:SQLSTATE\[[0-9A-Z]{5}\]|OperationalError|IntegrityError|ProgrammingError|"
    r"DatabaseError|SQLException|PrismaClient[A-Za-z]*Error|deadlock detected|"
    r"syntax error at or near|ER_[A-Z_]{3,32}|relation\s+['\"][^'\"]+['\"]\s+does not exist)\b"
)
_HTTP_FAILURE_RE = re.compile(
    r"(?i)(?:\b(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+/\S{0,180}.{0,48}\b([45]\d{2})\b"
    r"|HTTP/\d\.\d[\"']?\s+([45]\d{2})\b"
    r"|\bstatus(?:_code)?\s*[:=]\s*([45]\d{2})\b"
    r"|\b(?:returned|responded(?:\s+with)?|failed\s+with|throwing|throws?)\s+(?:HTTP\s+)?([45]\d{2})\b)"
)
_FAILED_TEST_RE = re.compile(
    r"(?m)(?:^\s*(?:FAILED|FAIL)\s+\S{2,200}"
    r"|\bAssertionError\s*:"
    r"|\btest\s+[A-Za-z0-9_.:/-]{2,120}\s+\.\.\.\s+FAILED\b"
    r"|^\s*E\s+assert\s+)"
)
_DIAG_CODE_RE = re.compile(
    r"\b(TS\d{4,5}|E\d{4}|ERR_[A-Z0-9_]{2,32})\b|\b(SQLSTATE\[[0-9A-Z]{5}\])"
)

# Documentation-about-errors guard (distinguish docs edit mentioning "error" from actual bug).
_DOC_EDIT_GUARD_RE = re.compile(
    r"(?i)\b(?:document|docs?|documentation|readme|changelog|comment|typo|spelling|"
    r"grammar|reword|phrasing|format(?:ting)?|indent(?:ation)?|whitespace|markdown)\b"
)
_TRIVIAL_DOC_OR_FORMAT_RE = re.compile(
    r"(?i)^(?:please\s+)?(?:fix\s+(?:a\s+)?typo|correct\s+(?:a\s+)?typo|"
    r"update\s+(?:the\s+)?(?:one[- ]line\s+)?(?:doc|docs|documentation|readme|comment|changelog)|"
    r"one[- ]line\s+(?:doc|documentation|comment|readme)\s+(?:edit|change|fix|update)|"
    r"format\s+(?:the\s+)?(?:whitespace|indentation|markdown|bullet|bullets|file)|"
    r"rewrite\s+(?:this|the)\s+commit\s+message|"
    r"document\s+(?:what\s+)?(?:http\s+\d{3}\s+)?(?:error|status|flag|option|config))"
)
_NON_CODE_GENERAL_RE = re.compile(
    r"(?i)^(?:"
    r"(?:hi|hello|hey|thanks|thank\s+you|good\s+(?:morning|afternoon|evening))[\s!?.]*$"
    r"|what\s+is\s+\d+\s*[+\-*/^]\s*\d+\s*\??$"
    r"|what(?:'s|\s+is)\s+the\s+(?:weather|capital|population|time|date)\b"
    r"|translate\s+.{1,120}\s+(?:to|into)\s+[A-Za-z]{3,24}\s*\??$"
    r"|(?:explain|what\s+(?:is|does))\s+(?:what\s+)?(?:rest|http|tcp|udp|dns|json|yaml|oauth|sql|git)\s+(?:stand\s+for|mean)\s*\??$"
    r"|tell\s+me\s+a\s+joke\b"
    r")"
)
_REPO_ANALYSIS_CUE_RE = re.compile(
    r"(?i)\b(?:repo(?:sitory)?|codebase|module|service|controller|handler|endpoint|"
    r"function|method|class|symbol|caller|callee|import|dependency|dependencies|"
    r"blast\s+radius|refactor|architect\w*|pipeline|bug|crash|race|leak|corrupt|"
    r"concurrent|intermittent|regression|broken|failing|stack\s*trace|traceback|"
    r"root\s+cause|investigat\w*|analy[sz]\w*|implement|integrate|wire\s+up)\b"
)

# Complex / multi-module / behavioral bug symptom indicators (C.5).
_COMPLEX_BUG_SYMPTOM_RE = re.compile(
    r"(?i)\b(?:intermittent\w*|flaky|race\s+condition|race\b|concurren\w*|deadlock|"
    r"memory\s+leak|leak\w*|state\s+corrupt\w*|corrupt\w*|silent(?:ly)?|"
    r"cross[- ](?:module|service|stack|file)|across\s+(?:modules|services|layers)|"
    r"wrong\s+(?:totals?|prices?|amounts?|calculations?|values?|results?|balances?|discounts?|tax(?:es)?)|"
    r"off[- ]by[- ]one|miscalculat\w*|duplicate\s+(?:charges?|orders?|events?|deliver\w*|writes?)|"
    r"stale\s+(?:cache|state|data|read)|hangs?|infinite\s+loop|never\s+(?:completes|returns)|"
    r"root\s+cause|sometimes\s+(?:fails|returns|drops|skips|negative)|"
    r"unexpectedly|incorrect\s+(?:business|calculation|total|billing|state)|"
    r"rejects?\s+valid|allows?\s+(?:negative|invalid|unauthorized))\b"
)
_GENERAL_BUG_SYMPTOM_RE = re.compile(
    r"(?i)\b(?:bug|broken|fails?|failing|failure|crash(?:es|ing)?|regression|"
    r"not\s+working|exception|error|invalid|mismatch|denied|rejected|expired|negative|timeout)\b"
)

# Everyday structural development indicators (C.6).
_STRUCTURAL_ARCH_RE = re.compile(
    r"(?i)\b(?:architecture|overview|codebase\s+structure|"
    r"repo(?:sitory)?\s+(?:structure|layout|overview)|"
    r"module\s+boundaries|high[- ]level\s+design|"
    r"explain\s+(?:the\s+)?(?:repo|codebase|architecture)|"
    r"how\s+does\s+(?:this|the)\s+(?:repo|codebase|app|system|service)\s+work|onboard\w*)\b"
)
_STRUCTURAL_DEV_RE = re.compile(
    r"(?i)\b(?:add|implement|create|build|introduce|support|integrate|wire\s+up|enable|expose|"
    r"refactor\w*|rename|extract\s+(?:method|function|class|module|helper)|decompose|decouple|"
    r"blast\s+radius|change\s+impact|what\s+(?:will\s+)?break\w*|impact\s+of|"
    r"dependenc\w*|who\s+calls|callers?|callees?|imports?\s+graph|upstream|downstream|"
    r"how\s+does\s+.{1,60}\s+(?:connect|interact|integrate|work|communicate|dispatch)|"
    r"ui[- ]to[- ]backend|frontend[- ]to[- ]backend|api\s+behavior|implementation\s+pattern|"
    r"(?:add|write|create|update)\s+(?:unit\s+|integration\s+|regression\s+)?tests?)\b"
)
_DIRECT_READ_INTENT_RE = re.compile(
    r"(?i)^(?:please\s+)?(?:read|open|show|view|print|display|inspect|cat|check|look\s+at|"
    r"where\s+is|find|locate|go\s+to|definition\s+of)\b"
)

_ALL_STAGES: frozenset[RetrievalStage] = frozenset(RetrievalStage)

_SMALL_OUTPUT_MAX_BYTES = 512
_SMALL_OUTPUT_MAX_LINES = 8


def is_adaptive_routing_enabled(explicit: bool | None = None) -> bool:
    """Resolve adaptive routing toggle: explicit flag wins, then ONTOGRAPH_ADAPTIVE_ROUTING."""
    if explicit is not None:
        return bool(explicit)
    raw = os.environ.get("ONTOGRAPH_ADAPTIVE_ROUTING", "").strip().lower()
    return raw not in ("0", "false", "off", "no", "disabled")


def _has_known_file_extension(path_str: str) -> bool:
    base = path_str.rsplit("/", 1)[-1]
    if "." not in base:
        return False
    ext = base.rsplit(".", 1)[-1].lower()
    return ext in _KNOWN_CODE_AND_TEXT_EXTS


def _looks_like_doc_only_path(path_str: str) -> bool:
    low = path_str.lower()
    base = low.rsplit("/", 1)[-1]
    if base in ("readme", "license", "changelog", "contributing"):
        return True
    if "." in base and base.rsplit(".", 1)[-1] in _DOC_EXTS:
        return True
    return low.startswith("docs/") or "/docs/" in low


def _is_small_non_noisy_output(text: str) -> bool:
    raw_b = len(text.encode("utf-8", "replace"))
    if raw_b > _SMALL_OUTPUT_MAX_BYTES:
        return False
    non_empty = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(non_empty) > _SMALL_OUTPUT_MAX_LINES:
        return False
    if non_empty:
        counts = Counter(non_empty)
        if max(counts.values()) >= 3:
            return False
    return True


def _extract_anchor_evidence(req: RouteRequest) -> RouteAnchorEvidence:
    """Extract structural & diagnostic anchors from request fields in linear time (zero I/O)."""
    query = (req.query or "").strip()
    processed: ProcessedInput | None = req.processed

    # Explicit command output classification (C.7).
    if req.input_kind in (InputKind.TERMINAL_OUTPUT, InputKind.STRUCTURED_COMMAND_RESULT) or (
        req.tool_name in ("compress", "compress_output")
    ):
        txt = req.command_output or query
        raw_b = len(txt.encode("utf-8", "replace"))
        n_lines = len(txt.splitlines()) if txt else 0
        eff_kind = (
            req.input_kind
            if req.input_kind in (InputKind.TERMINAL_OUTPUT, InputKind.STRUCTURED_COMMAND_RESULT)
            else InputKind.TERMINAL_OUTPUT
        )
        return RouteAnchorEvidence(
            input_kind=eff_kind,
            command_output_bytes=raw_b,
            command_output_lines=n_lines,
        )

    explicit_paths = tuple(dict.fromkeys(p.strip() for p in req.explicit_paths if p and p.strip()))
    explicit_symbols = tuple(
        dict.fromkeys(s.strip() for s in req.explicit_symbols if s and s.strip())
    )
    explicit_routes = tuple(
        dict.fromkeys(r.strip() for r in req.explicit_routes if r and r.strip())
    )
    if processed is not None:
        if not explicit_paths and processed.user_assertions.explicit_paths:
            explicit_paths = processed.user_assertions.explicit_paths
        if not explicit_symbols and processed.user_assertions.explicit_symbols:
            explicit_symbols = processed.user_assertions.explicit_symbols
        if not explicit_routes and processed.user_assertions.explicit_routes:
            explicit_routes = processed.user_assertions.explicit_routes

    inline_paths: list[str] = []
    line_refs: list[tuple[str, int, int | None]] = []
    seen_paths: set[str] = set()

    def _record_path(raw_p: str, l1_s: str | None, l2_s: str | None) -> None:
        norm = raw_p.strip().replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        if not norm or "://" in norm or not _has_known_file_extension(norm):
            return
        # Reject dotted language qualified names (e.g. `AuthService.verify`, `pkg.mod`) unless
        # extension is an actual known file extension AND either has slash or is a real file ext
        # (avoid mistaking `foo.bar` for a path when `bar` is not an extension — already guarded).
        if norm not in seen_paths:
            seen_paths.add(norm)
            inline_paths.append(norm)
        if l1_s and l1_s.isdigit():
            ls = max(1, int(l1_s))
            le = max(ls, int(l2_s)) if (l2_s and l2_s.isdigit()) else None
            ref = (norm, ls, le)
            if ref not in line_refs:
                line_refs.append(ref)

    if query:
        for mq in _QUOTED_PATH_REF_RE.finditer(query):
            _record_path(mq.group(1), mq.group(2) or mq.group(4), mq.group(3) or mq.group(5))
        for mb in _BARE_PATH_REF_RE.finditer(query):
            cand = mb.group(1)
            # Avoid extracting middle token inside a quoted path already captured with spaces.
            if any(cand in ip and cand != ip for ip in inline_paths):
                continue
            _record_path(cand, mb.group(2) or mb.group(4), mb.group(3) or mb.group(5))
        for md_s in _DOT_SECRET_PATH_RE.finditer(query):
            dp = md_s.group(1).strip()
            if dp and dp not in seen_paths:
                seen_paths.add(dp)
                inline_paths.append(dp)
        # Capture "lines 10-25" paired with a single path anchor.
        if not line_refs and len(inline_paths) == 1:
            ml = _PATH_LINES_PHRASE_RE.search(query)
            if ml:
                ls = max(1, int(ml.group(1)))
                le = max(ls, int(ml.group(2))) if ml.group(2) else None
                line_refs.append((inline_paths[0], ls, le))
        elif not line_refs and len(explicit_paths) == 1:
            ml = _PATH_LINES_PHRASE_RE.search(query)
            if ml:
                ls = max(1, int(ml.group(1)))
                le = max(ls, int(ml.group(2))) if ml.group(2) else None
                line_refs.append((explicit_paths[0], ls, le))

    # Inline symbol extraction (qualified names, explicit lookup target, or single identifier).
    inline_symbols: list[str] = []
    seen_syms: set[str] = set()

    def _add_sym(s: str) -> None:
        sc = s.strip().strip("`'\"")
        if not sc or sc in seen_paths or _has_known_file_extension(sc):
            return
        if sc not in seen_syms:
            seen_syms.add(sc)
            inline_symbols.append(sc)

    if query:
        # 1. Exact single identifier query (e.g., "Router", "calculate_price", "pkg::Foo::bar")
        stripped_q = query.strip("`'\"?! ")
        if (
            stripped_q
            and " " not in stripped_q
            and _SINGLE_IDENT_RE.match(stripped_q)
            and not _has_known_file_extension(stripped_q)
            and stripped_q.lower()
            not in (
                "hi",
                "hello",
                "hey",
                "thanks",
                "help",
                "status",
                "overview",
                "architecture",
            )
        ):
            _add_sym(stripped_q)
        # 2. Explicit lookup phrasing ("Where is authenticateUser defined?", "class Router")
        for me in _EXACT_LOOKUP_SYMBOL_RE.finditer(query):
            cand_s = me.group(1)
            if cand_s.lower() not in (
                "the",
                "this",
                "that",
                "all",
                "any",
                "our",
                "codebase",
                "repository",
                "repo",
                "module",
                "file",
                "files",
                "error",
                "bug",
            ):
                _add_sym(cand_s)
        # 3. Qualified symbols (`OrderService.create`, `com.acme.Router`, `auth::verify`)
        for mq_sym in _QUALIFIED_SYM_RE.finditer(query):
            cand_q = mq_sym.group(1)
            if not _has_known_file_extension(cand_q):
                _add_sym(cand_q)
        # 4. Compound identifiers (`calculate_tax_rate`, `authenticateUser`) when lookup-shaped
        if not inline_symbols and _DIRECT_READ_INTENT_RE.search(query):
            for mc in _COMPOUND_IDENT_RE.finditer(query):
                _add_sym(mc.group(1))

    # Real diagnostic evidence extraction (C.4).
    combined_diag_src = "\n".join(p for p in (req.stack, req.log, query) if p)
    has_inline_log = bool(req.log.strip()) or (
        processed is not None and processed.inline_log_utf8_bytes > 0
    )
    has_log_file = bool(req.log_path) or (
        processed is not None and bool(processed.source_provenance.get("verified_log_path"))
    )
    has_stack_field = bool(req.stack.strip()) or (
        processed is not None and processed.stack_utf8_bytes > 0
    )

    is_doc_prose_only = (
        not has_inline_log
        and not has_log_file
        and not has_stack_field
        and bool(_DOC_EDIT_GUARD_RE.search(query))
        and not _PY_TRACEBACK_RE.search(query)
        and not _JS_STACK_RE.search(query)
        and not _JAVA_EXC_RE.search(query)
        and not _RUST_PANIC_RE.search(query)
        and not _GO_PANIC_RE.search(query)
        and not _COMPILER_DIAG_RE.search(query)
    )

    has_stack_trace = has_stack_field or bool(
        _PY_TRACEBACK_RE.search(combined_diag_src)
        or _JS_STACK_RE.search(combined_diag_src)
        or _JAVA_EXC_RE.search(combined_diag_src)
        or _RUST_PANIC_RE.search(combined_diag_src)
        or _GO_PANIC_RE.search(combined_diag_src)
    )
    has_compiler_diag = bool(_COMPILER_DIAG_RE.search(combined_diag_src))
    has_sql_err = (not is_doc_prose_only) and bool(_SQL_ERR_RE.search(combined_diag_src))
    http_fail_matches = (
        [] if is_doc_prose_only else list(_HTTP_FAILURE_RE.finditer(combined_diag_src))
    )
    failed_test_matches = (
        [] if is_doc_prose_only else list(_FAILED_TEST_RE.finditer(combined_diag_src))
    )
    exc_colon_matches = (
        [] if is_doc_prose_only else list(_EXCEPTION_COLON_RE.finditer(combined_diag_src))
    )

    err_codes: list[str] = []
    seen_codes: set[str] = set()
    for mc_d in _DIAG_CODE_RE.finditer(combined_diag_src):
        code = mc_d.group(1) or mc_d.group(2)
        if code and code not in seen_codes:
            seen_codes.add(code)
            err_codes.append(code)
    for mh in http_fail_matches:
        st_code = next((g for g in mh.groups() if g), None)
        if st_code:
            lbl = f"HTTP_{st_code}"
            if lbl not in seen_codes:
                seen_codes.add(lbl)
                err_codes.append(lbl)
    for me_c in exc_colon_matches:
        et = me_c.group(1)
        if et not in seen_codes:
            seen_codes.add(et)
            err_codes.append(et)

    diag_frames = len(processed.frames) if processed is not None else 0
    if diag_frames == 0 and has_stack_trace:
        diag_frames = max(1, len(line_refs))
    diag_errors = (
        len(processed.extracted_errors)
        if (processed is not None and not is_doc_prose_only)
        else (len(exc_colon_matches) + (1 if has_compiler_diag else 0) + (1 if has_sql_err else 0))
    )
    failing_tests = (
        len(processed.failing_tests)
        if (processed is not None and processed.failing_tests)
        else len(failed_test_matches)
    )
    http_err_cnt = len(http_fail_matches)
    if processed is not None and not is_doc_prose_only:
        http_err_cnt = max(
            http_err_cnt,
            sum(1 for h in processed.http_evidence if h.status_code and h.status_code >= 400),
        )

    eff_input_kind = req.input_kind
    if eff_input_kind == InputKind.QUERY:
        if has_inline_log or has_log_file:
            eff_input_kind = InputKind.USER_LOG
        elif (
            has_stack_trace
            or has_compiler_diag
            or has_sql_err
            or http_err_cnt > 0
            or failing_tests > 0
        ):
            eff_input_kind = InputKind.DIAGNOSTIC_EVIDENCE

    return RouteAnchorEvidence(
        input_kind=eff_input_kind,
        explicit_paths=explicit_paths,
        explicit_symbols=explicit_symbols,
        explicit_routes=explicit_routes,
        inline_paths=tuple(inline_paths[:8]),
        line_references=tuple(line_refs[:8]),
        inline_symbols=tuple(inline_symbols[:8]),
        diagnostic_frame_count=diag_frames,
        diagnostic_error_count=diag_errors,
        failing_test_count=failing_tests,
        http_error_count=http_err_cnt,
        error_codes=tuple(err_codes[:12]),
        has_compiler_diagnostic=has_compiler_diag,
        has_sql_error=has_sql_err,
        has_stack_trace=has_stack_trace,
        has_inline_log=has_inline_log,
        has_log_file=has_log_file,
    )


def _stages_for_route(
    route: ExecutionRoute,
    *,
    mode_override: str | None = None,
    has_direct_anchor: bool = False,
    use_graph: bool = True,
) -> tuple[frozenset[RetrievalStage], tuple[str, ...], tuple[str, ...], str]:
    """Return `(permitted_stages, required_capabilities, escalation_conditions, default_budget)`."""
    if route == ExecutionRoute.NATIVE_PASSTHROUGH:
        return (
            frozenset(),
            (),
            (),
            "minimal",
        )
    if route == ExecutionRoute.OUTPUT_COMPRESSION:
        return (
            frozenset({RetrievalStage.OUTPUT_COMPRESSION}),
            ("output_distiller",),
            (),
            "minimal",
        )
    if route == ExecutionRoute.EXACT_STRUCTURAL:
        return (
            frozenset(
                {
                    RetrievalStage.EXACT_RESOLUTION,
                    RetrievalStage.DIRECT_SOURCE_READ,
                    RetrievalStage.EVIDENCE_PACKING,
                }
            ),
            ("snapshot_read", "symbol_index"),
            (
                EscalationReason.AMBIGUOUS_SYMBOL.value,
                EscalationReason.MISSING_FILE_OR_SYMBOL.value,
                EscalationReason.STALE_INDEX_OR_FILE.value,
                EscalationReason.INSUFFICIENT_STRUCTURAL_EVIDENCE.value,
            ),
            "balanced",
        )
    if route == ExecutionRoute.STRUCTURAL_CONTEXT:
        stages = {
            RetrievalStage.INPUT_PROCESSING,
            RetrievalStage.EXACT_RESOLUTION,
            RetrievalStage.LEXICAL_BM25,
            RetrievalStage.STRUCTURAL_MAP,
            RetrievalStage.EVIDENCE_PACKING,
        }
        caps = ["snapshot_read", "fts_lexical"]
        if use_graph:
            stages.add(RetrievalStage.DEPENDENCY_GRAPH)
            caps.append("graph_csr")
        return (
            frozenset(stages),
            tuple(caps),
            (
                EscalationReason.MISSING_FILE_OR_SYMBOL.value,
                EscalationReason.DEPENDENCY_UNAVAILABLE.value,
            ),
            "balanced",
        )
    if route == ExecutionRoute.DIAGNOSTIC_LOCALIZATION:
        stages = {
            RetrievalStage.INPUT_PROCESSING,
            RetrievalStage.DIAGNOSTIC_DISTILLATION,
            RetrievalStage.EXACT_RESOLUTION,
            RetrievalStage.LEXICAL_BM25,
            RetrievalStage.DETERMINISTIC_RANKING,
            RetrievalStage.EVIDENCE_PACKING,
        }
        caps = ["snapshot_read", "fts_lexical", "diagnostic_distiller"]
        if use_graph:
            stages.add(RetrievalStage.DEPENDENCY_GRAPH)
            caps.append("graph_csr")
        if mode_override != "light":
            stages.update(
                {
                    RetrievalStage.GNN_RANKING,
                    RetrievalStage.LIGHTGBM_RANKING,
                    RetrievalStage.LIFTED_PROPAGATION,
                }
            )
            caps.append("learned_ranker_optional")
            if not has_direct_anchor:
                stages.add(RetrievalStage.SEMANTIC_RETRIEVAL)
        return (
            frozenset(stages),
            tuple(caps),
            (
                EscalationReason.DIAGNOSTIC_ANCHOR_INSUFFICIENT.value,
                EscalationReason.CROSS_MODULE_SYMPTOM.value,
            ),
            "balanced",
        )
    # HYBRID_RETRIEVAL
    stages = {
        RetrievalStage.INPUT_PROCESSING,
        RetrievalStage.EXACT_RESOLUTION,
        RetrievalStage.LEXICAL_BM25,
        RetrievalStage.DETERMINISTIC_RANKING,
        RetrievalStage.EVIDENCE_PACKING,
    }
    caps = ["snapshot_read", "fts_lexical"]
    if use_graph:
        stages.add(RetrievalStage.DEPENDENCY_GRAPH)
        caps.append("graph_csr")
    if mode_override != "light":
        stages.update(
            {
                RetrievalStage.GNN_RANKING,
                RetrievalStage.LIGHTGBM_RANKING,
                RetrievalStage.LIFTED_PROPAGATION,
            }
        )
        caps.append("learned_ranker_optional")
        if not has_direct_anchor:
            stages.add(RetrievalStage.SEMANTIC_RETRIEVAL)
    return (
        frozenset(stages),
        tuple(caps),
        (),
        "balanced",
    )


def _classify_intent_lightweight(query: str, evidence: RouteAnchorEvidence) -> TaskIntent:
    """Fast regex intent classification consistent with Phase 4C `route_task`."""
    if evidence.has_diagnostic_evidence:
        return TaskIntent.BUG_LOCALIZATION
    if not query:
        return TaskIntent.UNKNOWN
    matched: list[TaskIntent] = []
    for intent, patterns in _INTENT_PATTERNS:
        if any(pat.search(query) for _lbl, pat in patterns):
            matched.append(intent)
    if not matched:
        return TaskIntent.UNKNOWN
    if len(matched) == 1:
        return matched[0]
    iset = set(matched)
    if iset == {TaskIntent.CHANGE_IMPACT, TaskIntent.DEPENDENCY_ANALYSIS}:
        return TaskIntent.CHANGE_IMPACT
    if iset == {TaskIntent.FEATURE_IMPLEMENTATION, TaskIntent.TESTING}:
        return TaskIntent.TESTING
    if iset == {TaskIntent.FEATURE_IMPLEMENTATION, TaskIntent.REFACTORING}:
        return TaskIntent.REFACTORING
    if iset == {TaskIntent.FEATURE_IMPLEMENTATION, TaskIntent.CODE_NAVIGATION}:
        return TaskIntent.CODE_NAVIGATION
    return TaskIntent.UNKNOWN


class AdaptiveOptimizationController:
    """Shared Phase C cost-aware routing, budget compatibility, and bounded escalation controller.

    Safe for concurrent use across MCP handlers, CLI commands, `CodebaseIntelligenceService`,
    and future Phase H native host adapters.
    """

    def __init__(self, *, enabled: bool | None = None, max_escalations: int = 2) -> None:
        self._enabled = is_adaptive_routing_enabled(enabled)
        self._max_escalations = max(0, min(4, int(max_escalations)))

    @property
    def enabled(self) -> bool:
        return self._enabled

    def decide(self, req: RouteRequest) -> AdaptiveRouteDecision:
        """Select the least expensive execution route sufficient for `req` (pure, zero I/O)."""
        query = (req.query or "").strip()
        evidence = _extract_anchor_evidence(req)
        deadline_mono = (
            req.deadline_monotonic
            if req.deadline_monotonic is not None
            else (time.monotonic() + max(0.001, float(req.deadline_ms) / 1000.0))
        )
        raw_mode = (req.mode_override or "").strip().lower() or None
        explicit_ranker_mode = raw_mode if raw_mode in ("fast", "graph", "light") else None

        # Ablation toggle: replay Phase B behavior cleanly without changing index/models.
        if not self._enabled:
            return self._decide_ablation_disabled(
                req=req,
                query=query,
                evidence=evidence,
                explicit_ranker_mode=explicit_ranker_mode,
                deadline_mono=deadline_mono,
            )

        # 1. Explicit command / terminal output routing boundary (C.7 & C.2).
        if evidence.input_kind in (
            InputKind.TERMINAL_OUTPUT,
            InputKind.STRUCTURED_COMMAND_RESULT,
        ) or req.tool_name in ("compress", "compress_output"):
            out_txt = req.command_output or query
            if _is_small_non_noisy_output(out_txt):
                return self._build_decision(
                    route=ExecutionRoute.NATIVE_PASSTHROUGH,
                    reason_code="small_command_output_passthrough",
                    task_intent=TaskIntent.UNKNOWN,
                    explicit_override=(
                        "tool:compress"
                        if req.tool_name in ("compress", "compress_output")
                        else None
                    ),
                    evidence=evidence,
                    req=req,
                    deadline_mono=deadline_mono,
                    passthrough_message="small_command_output_no_compression_needed",
                )
            return self._build_decision(
                route=ExecutionRoute.OUTPUT_COMPRESSION,
                reason_code="command_output_compression",
                task_intent=TaskIntent.UNKNOWN,
                explicit_override=(
                    "tool:compress" if req.tool_name in ("compress", "compress_output") else None
                ),
                evidence=evidence,
                req=req,
                deadline_mono=deadline_mono,
            )

        # 2. Explicit raw short file read passthrough boundary (for future Phase H native adapters).
        if req.input_kind == InputKind.RAW_SOURCE and not _COMPLEX_BUG_SYMPTOM_RE.search(query):
            return self._build_decision(
                route=ExecutionRoute.NATIVE_PASSTHROUGH,
                reason_code="known_short_file_read_passthrough",
                task_intent=TaskIntent.CODE_NAVIGATION,
                explicit_override=None,
                evidence=evidence,
                req=req,
                deadline_mono=deadline_mono,
                passthrough_message="direct_native_file_read_sufficient",
            )

        # 3. Explicit tool-specific structural operations (never replaced silently).
        if req.tool_name in ("find_symbol", "inspect_symbol"):
            return self._build_decision(
                route=ExecutionRoute.EXACT_STRUCTURAL,
                reason_code=f"explicit_tool:{req.tool_name}",
                task_intent=TaskIntent.CODE_NAVIGATION,
                explicit_override=f"tool:{req.tool_name}",
                evidence=evidence,
                req=req,
                deadline_mono=deadline_mono,
            )
        if req.tool_name in ("get_codebase_context", "trace_dependencies", "diff_impact"):
            t_int = (
                TaskIntent.ARCHITECTURE_UNDERSTANDING
                if req.tool_name == "get_codebase_context"
                else TaskIntent.DEPENDENCY_ANALYSIS
            )
            return self._build_decision(
                route=ExecutionRoute.STRUCTURAL_CONTEXT,
                reason_code=f"explicit_tool:{req.tool_name}",
                task_intent=t_int,
                explicit_override=f"tool:{req.tool_name}",
                evidence=evidence,
                req=req,
                deadline_mono=deadline_mono,
            )

        # 4. Explicit user intent override (C.10 / Phase 4C compatibility).
        if req.intent_override is not None:
            intent_ov = (
                req.intent_override
                if isinstance(req.intent_override, TaskIntent)
                else TaskIntent(str(req.intent_override).strip().lower())
            )
            if intent_ov == TaskIntent.BUG_LOCALIZATION:
                route_ov = (
                    ExecutionRoute.DIAGNOSTIC_LOCALIZATION
                    if evidence.has_diagnostic_evidence
                    else ExecutionRoute.HYBRID_RETRIEVAL
                )
            elif intent_ov == TaskIntent.CODE_NAVIGATION and evidence.has_exact_anchor:
                route_ov = ExecutionRoute.EXACT_STRUCTURAL
            else:
                route_ov = ExecutionRoute.STRUCTURAL_CONTEXT
            return self._build_decision(
                route=route_ov,
                reason_code=f"explicit_intent_override:{intent_ov.value}",
                task_intent=intent_ov,
                explicit_override=f"intent:{intent_ov.value}",
                evidence=evidence,
                req=req,
                deadline_mono=deadline_mono,
                mode_override=explicit_ranker_mode,
            )

        # 5. Explicit ranker mode override (`graph` | `fast` | `light`) on bug tools.
        if explicit_ranker_mode is not None:
            eff_route = (
                ExecutionRoute.DIAGNOSTIC_LOCALIZATION
                if evidence.has_diagnostic_evidence
                else ExecutionRoute.HYBRID_RETRIEVAL
            )
            return self._build_decision(
                route=eff_route,
                reason_code=f"explicit_mode_override:{explicit_ranker_mode}",
                task_intent=TaskIntent.BUG_LOCALIZATION,
                explicit_override=f"mode:{explicit_ranker_mode}",
                evidence=evidence,
                req=req,
                deadline_mono=deadline_mono,
                mode_override=explicit_ranker_mode,
            )

        # 6. Explicit task_type hints from compact MCP (`diff`, `architecture`, `task`).
        tt = (req.task_type or "").strip().lower()
        if tt == "diff":
            return self._build_decision(
                route=ExecutionRoute.STRUCTURAL_CONTEXT,
                reason_code="explicit_task_type:diff",
                task_intent=TaskIntent.CHANGE_IMPACT,
                explicit_override="task_type:diff",
                evidence=evidence,
                req=req,
                deadline_mono=deadline_mono,
            )
        if tt == "architecture" and not evidence.has_diagnostic_evidence:
            return self._build_decision(
                route=ExecutionRoute.STRUCTURAL_CONTEXT,
                reason_code=(
                    "architecture_overview_structural"
                    if not query
                    else "architecture_query_structural"
                ),
                task_intent=TaskIntent.ARCHITECTURE_UNDERSTANDING,
                explicit_override="task_type:architecture",
                evidence=evidence,
                req=req,
                deadline_mono=deadline_mono,
            )

        # 7. Real diagnostic evidence -> DIAGNOSTIC_LOCALIZATION (C.4).
        if evidence.has_diagnostic_evidence:
            reason = (
                "diagnostic_traceback_anchors"
                if evidence.has_stack_trace
                else (
                    "diagnostic_compiler_error"
                    if evidence.has_compiler_diagnostic
                    else (
                        "diagnostic_sql_error"
                        if evidence.has_sql_error
                        else (
                            "diagnostic_http_failure"
                            if evidence.http_error_count > 0
                            else (
                                "diagnostic_failing_test"
                                if evidence.failing_test_count > 0
                                else "diagnostic_log_evidence"
                            )
                        )
                    )
                )
            )
            return self._build_decision(
                route=ExecutionRoute.DIAGNOSTIC_LOCALIZATION,
                reason_code=reason,
                task_intent=TaskIntent.BUG_LOCALIZATION,
                explicit_override=None,
                evidence=evidence,
                req=req,
                deadline_mono=deadline_mono,
            )

        # 8. Non-code / trivial doc-edit / formatting passthrough (C.2).
        # Never dismiss if user requests repository/code analysis or supplies code symbols.
        has_repo_analysis_cue = bool(_REPO_ANALYSIS_CUE_RE.search(query))
        all_paths = (*evidence.explicit_paths, *evidence.inline_paths)
        all_paths_are_docs = bool(all_paths) and all(
            _looks_like_doc_only_path(p) for p in all_paths
        )
        if (
            query
            and not evidence.explicit_symbols
            and not evidence.explicit_routes
            and not evidence.inline_symbols
            and not _COMPLEX_BUG_SYMPTOM_RE.search(query)
        ):
            if _NON_CODE_GENERAL_RE.search(query) and not all_paths and not has_repo_analysis_cue:
                return self._build_decision(
                    route=ExecutionRoute.NATIVE_PASSTHROUGH,
                    reason_code="non_code_general_query",
                    task_intent=TaskIntent.UNKNOWN,
                    explicit_override=None,
                    evidence=evidence,
                    req=req,
                    deadline_mono=deadline_mono,
                    passthrough_message="non_code_query_no_repo_retrieval_required",
                )
            if _TRIVIAL_DOC_OR_FORMAT_RE.search(query) and (
                not all_paths or all_paths_are_docs
            ) and not _STRUCTURAL_ARCH_RE.search(query):
                return self._build_decision(
                    route=ExecutionRoute.NATIVE_PASSTHROUGH,
                    reason_code="trivial_doc_or_format_edit",
                    task_intent=TaskIntent.UNKNOWN,
                    explicit_override=None,
                    evidence=evidence,
                    req=req,
                    deadline_mono=deadline_mono,
                    passthrough_message="trivial_doc_or_formatting_task",
                )

        # Classify lightweight intent & symptom signals.
        intent = _classify_intent_lightweight(query, evidence)
        has_complex_symptom = bool(_COMPLEX_BUG_SYMPTOM_RE.search(query))
        has_general_bug_cue = bool(_GENERAL_BUG_SYMPTOM_RE.search(query))
        has_structural_arch = bool(_STRUCTURAL_ARCH_RE.search(query))
        has_structural_dev = bool(_STRUCTURAL_DEV_RE.search(query))
        words = query.split()

        # 9. Exact structural retrieval (C.3): verifiable anchors without complex symptom.
        if evidence.has_exact_anchor and not has_complex_symptom:
            # Explicit structured args (`paths` / `symbols` / `routes`) without complex bug
            # or architecture/dependency traversal take exact_structural directly.
            if (
                evidence.explicit_paths or evidence.explicit_symbols or evidence.explicit_routes
            ) and not (
                has_structural_arch
                or intent in (TaskIntent.CHANGE_IMPACT, TaskIntent.DEPENDENCY_ANALYSIS)
            ):
                r_code = (
                    "exact_line_reference_anchor"
                    if evidence.line_references
                    else (
                        "exact_explicit_path_anchor"
                        if evidence.explicit_paths
                        else (
                            "exact_explicit_symbol_anchor"
                            if evidence.explicit_symbols
                            else "exact_explicit_route_anchor"
                        )
                    )
                )
                return self._build_decision(
                    route=ExecutionRoute.EXACT_STRUCTURAL,
                    reason_code=r_code,
                    task_intent=TaskIntent.CODE_NAVIGATION,
                    explicit_override=None,
                    evidence=evidence,
                    req=req,
                    deadline_mono=deadline_mono,
                )

            # Inline path:line or bare path lookup without bug symptom or dev-task framing.
            if (evidence.line_references or evidence.inline_paths) and not (
                has_general_bug_cue or has_structural_arch or has_structural_dev
            ):
                return self._build_decision(
                    route=ExecutionRoute.EXACT_STRUCTURAL,
                    reason_code=(
                        "exact_inline_line_reference"
                        if evidence.line_references
                        else "exact_inline_path_anchor"
                    ),
                    task_intent=TaskIntent.CODE_NAVIGATION,
                    explicit_override=None,
                    evidence=evidence,
                    req=req,
                    deadline_mono=deadline_mono,
                )

            # Single exact identifier, qualified symbol, or lookup (even in a long prompt).
            is_pure_single_token = len(words) == 1 and bool(evidence.inline_symbols)
            is_nav_lookup = (
                intent == TaskIntent.CODE_NAVIGATION
                or bool(_DIRECT_READ_INTENT_RE.search(query))
                or bool(_EXACT_LOOKUP_SYMBOL_RE.search(query))
            ) and bool(evidence.inline_symbols or evidence.inline_paths or evidence.line_references)
            if (is_pure_single_token or is_nav_lookup) and not (
                has_general_bug_cue or has_structural_arch
            ):
                return self._build_decision(
                    route=ExecutionRoute.EXACT_STRUCTURAL,
                    reason_code=(
                        "exact_single_identifier"
                        if is_pure_single_token
                        else "exact_symbol_navigation_lookup"
                    ),
                    task_intent=TaskIntent.CODE_NAVIGATION,
                    explicit_override=None,
                    evidence=evidence,
                    req=req,
                    deadline_mono=deadline_mono,
                )

        # 10. Structural context for everyday development (C.6) — NEVER apply bug GNN!
        is_non_bug_task_ctx = (
            req.tool_name == "get_task_context"
            and not has_complex_symptom
            and not has_general_bug_cue
            and intent != TaskIntent.BUG_LOCALIZATION
        )
        if (
            tt == "task"
            or is_non_bug_task_ctx
            or has_structural_arch
            or (
                intent
                in (
                    TaskIntent.ARCHITECTURE_UNDERSTANDING,
                    TaskIntent.FEATURE_IMPLEMENTATION,
                    TaskIntent.REFACTORING,
                    TaskIntent.DEPENDENCY_ANALYSIS,
                    TaskIntent.CHANGE_IMPACT,
                    TaskIntent.TESTING,
                )
                and not has_complex_symptom
            )
            or (has_structural_dev and not has_complex_symptom and not has_general_bug_cue)
        ):
            if has_structural_arch or intent == TaskIntent.ARCHITECTURE_UNDERSTANDING:
                sc_reason = "architecture_overview_structural"
                sc_intent = TaskIntent.ARCHITECTURE_UNDERSTANDING
            elif intent == TaskIntent.CHANGE_IMPACT:
                sc_reason = "change_impact_structural"
                sc_intent = TaskIntent.CHANGE_IMPACT
            elif intent == TaskIntent.DEPENDENCY_ANALYSIS:
                sc_reason = "dependency_analysis_structural"
                sc_intent = TaskIntent.DEPENDENCY_ANALYSIS
            elif intent == TaskIntent.REFACTORING:
                sc_reason = "refactoring_impact_structural"
                sc_intent = TaskIntent.REFACTORING
            elif intent == TaskIntent.TESTING:
                sc_reason = "testing_structural"
                sc_intent = TaskIntent.TESTING
            elif intent == TaskIntent.FEATURE_IMPLEMENTATION:
                sc_reason = "feature_implementation_structural"
                sc_intent = TaskIntent.FEATURE_IMPLEMENTATION
            else:
                sc_reason = "everyday_development_structural"
                sc_intent = intent
            return self._build_decision(
                route=ExecutionRoute.STRUCTURAL_CONTEXT,
                reason_code=sc_reason,
                task_intent=sc_intent,
                explicit_override=("task_type:task" if tt == "task" else None),
                evidence=evidence,
                req=req,
                deadline_mono=deadline_mono,
            )

        # 11. Complex / silent / vague / cross-module bug localization -> HYBRID_RETRIEVAL (C.5).
        if has_complex_symptom:
            h_reason = "complex_symptom_hybrid_retrieval"
        elif has_general_bug_cue or intent == TaskIntent.BUG_LOCALIZATION:
            h_reason = "bug_symptom_hybrid_retrieval"
        elif not query:
            # Empty query with no anchors -> passthrough (avoids wasted retrieval/GNN).
            return self._build_decision(
                route=ExecutionRoute.NATIVE_PASSTHROUGH,
                reason_code="empty_query_passthrough",
                task_intent=TaskIntent.UNKNOWN,
                explicit_override=None,
                evidence=evidence,
                req=req,
                deadline_mono=deadline_mono,
                passthrough_message="empty_query_nothing_to_retrieve",
            )
        else:
            # Unanchored short or behavioral query on locate_bug (e.g., "negative invoice tax_rate",
            # "duplicate charges", "idempotent webhook dispatcher") -> hybrid_retrieval.
            h_reason = "behavioral_or_vague_hybrid_retrieval"

        return self._build_decision(
            route=ExecutionRoute.HYBRID_RETRIEVAL,
            reason_code=h_reason,
            task_intent=TaskIntent.BUG_LOCALIZATION,
            explicit_override=None,
            evidence=evidence,
            req=req,
            deadline_mono=deadline_mono,
        )

    def _decide_ablation_disabled(
        self,
        *,
        req: RouteRequest,
        query: str,
        evidence: RouteAnchorEvidence,
        explicit_ranker_mode: str | None,
        deadline_mono: float | None,
    ) -> AdaptiveRouteDecision:
        """Replay Phase B execution without bypassing existing retrieval/ranker stages."""
        if req.tool_name in ("compress", "compress_output") or req.input_kind in (
            InputKind.TERMINAL_OUTPUT,
            InputKind.STRUCTURED_COMMAND_RESULT,
        ):
            route = ExecutionRoute.OUTPUT_COMPRESSION
            intent = TaskIntent.UNKNOWN
        elif req.tool_name in ("find_symbol", "inspect_symbol"):
            route = ExecutionRoute.EXACT_STRUCTURAL
            intent = TaskIntent.CODE_NAVIGATION
        elif req.tool_name in ("get_codebase_context", "get_task_context", "trace_dependencies"):
            route = ExecutionRoute.STRUCTURAL_CONTEXT
            intent = _classify_intent_lightweight(query, evidence)
        else:
            route = ExecutionRoute.HYBRID_RETRIEVAL
            intent = TaskIntent.BUG_LOCALIZATION

        permitted, caps, _esc, rec_budget = _stages_for_route(
            route,
            mode_override=explicit_ranker_mode,
            has_direct_anchor=bool(evidence.explicit_paths or evidence.has_stack_trace),
            use_graph=req.use_graph,
        )
        # In Phase B ablation mode, semantic was permitted even when explicit_symbols were supplied.
        if (
            route == ExecutionRoute.HYBRID_RETRIEVAL
            and explicit_ranker_mode != "light"
            and not (evidence.explicit_paths or evidence.has_stack_trace)
        ):
            permitted = permitted | {RetrievalStage.SEMANTIC_RETRIEVAL}
        return AdaptiveRouteDecision(
            route=route,
            reason_code="adaptive_routing_disabled",
            task_intent=intent,
            explicit_override=(
                f"mode:{explicit_ranker_mode}" if explicit_ranker_mode else "adaptive_disabled"
            ),
            evidence=evidence,
            required_capabilities=caps,
            permitted_stages=permitted,
            avoided_stages=_ALL_STAGES - permitted,
            escalation_conditions=(),
            deadline_monotonic=deadline_mono,
            constraints=ResourceConstraints(
                explicit_budget=req.budget_override,
                configured_default_budget=req.default_budget,
                recommended_budget=rec_budget,
                deadline_ms=req.deadline_ms,
                max_escalations=0,
                allow_gnn=explicit_ranker_mode != "light",
                allow_semantic=explicit_ranker_mode != "light",
                allow_graph=req.use_graph,
            ),
            adaptive_enabled=False,
            escalation_depth=0,
        )

    def _build_decision(
        self,
        *,
        route: ExecutionRoute,
        reason_code: str,
        task_intent: TaskIntent,
        explicit_override: str | None,
        evidence: RouteAnchorEvidence,
        req: RouteRequest,
        deadline_mono: float | None,
        mode_override: str | None = None,
        passthrough_message: str | None = None,
        escalation_depth: int = 0,
    ) -> AdaptiveRouteDecision:
        has_direct = bool(
            evidence.explicit_paths
            or evidence.explicit_symbols
            or evidence.has_stack_trace
            or evidence.line_references
        )
        permitted, caps, esc_conds, rec_budget = _stages_for_route(
            route,
            mode_override=mode_override,
            has_direct_anchor=has_direct,
            use_graph=req.use_graph,
        )
        return AdaptiveRouteDecision(
            route=route,
            reason_code=reason_code,
            task_intent=task_intent,
            explicit_override=explicit_override,
            evidence=evidence,
            required_capabilities=caps,
            permitted_stages=permitted,
            avoided_stages=_ALL_STAGES - permitted,
            escalation_conditions=esc_conds,
            deadline_monotonic=deadline_mono,
            constraints=ResourceConstraints(
                explicit_budget=req.budget_override,
                configured_default_budget=req.default_budget,
                recommended_budget=rec_budget,
                deadline_ms=req.deadline_ms,
                max_escalations=self._max_escalations,
                allow_gnn=RetrievalStage.GNN_RANKING in permitted,
                allow_semantic=RetrievalStage.SEMANTIC_RETRIEVAL in permitted,
                allow_graph=RetrievalStage.DEPENDENCY_GRAPH in permitted,
            ),
            adaptive_enabled=self._enabled,
            escalation_depth=escalation_depth,
            passthrough_message=passthrough_message,
        )

    def begin_execution(
        self,
        decision: AdaptiveRouteDecision,
        *,
        cancel_event: Any | None = None,
    ) -> AdaptiveExecutionState:
        """Create per-request execution tracker to record stages and guard escalations."""
        return AdaptiveExecutionState(
            initial_decision=decision,
            current_decision=decision,
            cancel_event=cancel_event,
        )

    def escalate(
        self,
        state: AdaptiveExecutionState,
        reason: EscalationReason,
        *,
        prefer_bug_hybrid: bool = False,
        min_remaining_ms: float = 25.0,
    ) -> AdaptiveRouteDecision | None:
        """Perform one bounded, evidence-driven escalation if budget, deadline, and policy allow."""
        cur = state.current_decision
        if not cur.adaptive_enabled:
            return None
        if state.is_cancelled():
            return None
        if len(state.escalations) >= cur.constraints.max_escalations:
            return None
        if cur.deadline_monotonic is not None:
            rem_ms = (cur.deadline_monotonic - time.monotonic()) * 1000.0
            if rem_ms < min_remaining_ms:
                state.deadline_exhausted = True
                return None

        target: ExecutionRoute | None = None
        if cur.route == ExecutionRoute.EXACT_STRUCTURAL:
            if prefer_bug_hybrid and (
                cur.task_intent == TaskIntent.BUG_LOCALIZATION
                or reason
                in (
                    EscalationReason.MISSING_FILE_OR_SYMBOL,
                    EscalationReason.STALE_INDEX_OR_FILE,
                    EscalationReason.CROSS_MODULE_SYMPTOM,
                )
            ):
                target = ExecutionRoute.HYBRID_RETRIEVAL
            else:
                target = ExecutionRoute.STRUCTURAL_CONTEXT
        elif cur.route == ExecutionRoute.DIAGNOSTIC_LOCALIZATION:
            if reason in (
                EscalationReason.DIAGNOSTIC_ANCHOR_INSUFFICIENT,
                EscalationReason.CROSS_MODULE_SYMPTOM,
                EscalationReason.MISSING_FILE_OR_SYMBOL,
            ):
                target = ExecutionRoute.HYBRID_RETRIEVAL
        elif cur.route == ExecutionRoute.STRUCTURAL_CONTEXT:
            # Never auto-escalate everyday development tasks to the bug-trained GNN (C.6).
            return None
        elif cur.route == ExecutionRoute.HYBRID_RETRIEVAL:
            return None

        if target is None or target == cur.route:
            return None

        # On escalation from diagnostic/exact due to missing/insufficient anchor, allow semantic.
        allow_sem_on_esc = reason in (
            EscalationReason.DIAGNOSTIC_ANCHOR_INSUFFICIENT,
            EscalationReason.MISSING_FILE_OR_SYMBOL,
            EscalationReason.CROSS_MODULE_SYMPTOM,
        )
        permitted, caps, esc_conds, rec_budget = _stages_for_route(
            target,
            mode_override=(
                "light"
                if cur.explicit_override == "mode:light"
                else None
            ),
            has_direct_anchor=not allow_sem_on_esc,
            use_graph=cur.constraints.allow_graph,
        )
        next_dec = AdaptiveRouteDecision(
            route=target,
            reason_code=f"escalated:{reason.value}",
            task_intent=(
                TaskIntent.BUG_LOCALIZATION
                if target == ExecutionRoute.HYBRID_RETRIEVAL
                else cur.task_intent
            ),
            explicit_override=cur.explicit_override,
            evidence=cur.evidence,
            required_capabilities=caps,
            permitted_stages=permitted,
            avoided_stages=_ALL_STAGES - permitted,
            escalation_conditions=esc_conds,
            deadline_monotonic=cur.deadline_monotonic,
            constraints=ResourceConstraints(
                explicit_budget=cur.constraints.explicit_budget,
                configured_default_budget=cur.constraints.configured_default_budget,
                recommended_budget=rec_budget,
                deadline_ms=cur.constraints.deadline_ms,
                max_escalations=cur.constraints.max_escalations,
                allow_gnn=RetrievalStage.GNN_RANKING in permitted,
                allow_semantic=RetrievalStage.SEMANTIC_RETRIEVAL in permitted,
                allow_graph=RetrievalStage.DEPENDENCY_GRAPH in permitted,
            ),
            adaptive_enabled=cur.adaptive_enabled,
            escalation_depth=cur.escalation_depth + 1,
        )
        state.escalations.append(f"{cur.route.value}->{target.value}:{reason.value}")
        state.current_decision = next_dec
        return next_dec

    def select_budget(
        self,
        decision: AdaptiveRouteDecision,
        *,
        explicit_budget: str | int | None = None,
        configured_default: str | int = "balanced",
    ) -> BudgetPolicy:
        """Select a route-compatible BudgetPolicy honoring explicit caller overrides & ceilings."""
        if explicit_budget is not None:
            return resolve_budget_policy(explicit_budget)
        if decision.constraints.explicit_budget is not None:
            return resolve_budget_policy(decision.constraints.explicit_budget)

        ceiling = resolve_budget_policy(configured_default)
        if not decision.adaptive_enabled:
            return ceiling

        if decision.route in (
            ExecutionRoute.NATIVE_PASSTHROUGH,
            ExecutionRoute.OUTPUT_COMPRESSION,
        ):
            rec = resolve_budget_policy("minimal")
            return rec if rec.max_tokens <= ceiling.max_tokens else ceiling
        if decision.route in (
            ExecutionRoute.EXACT_STRUCTURAL,
            ExecutionRoute.STRUCTURAL_CONTEXT,
        ):
            rec = resolve_budget_policy("balanced")
            return rec if rec.max_tokens <= ceiling.max_tokens else ceiling
        return ceiling

    def build_trace(
        self,
        state: AdaptiveExecutionState,
        *,
        candidate_count: int = 0,
        final_ranker: str | None = None,
        serialized_bytes: int = 0,
        fallback_reason: str | None = None,
        budget_selected: str = "balanced",
        truncated: bool = False,
    ) -> RouteExecutionTrace:
        """Build a safe, bounded diagnostic trace for local logging/debugging (zero secrets)."""
        executed = tuple(s.value for s in state.stages_executed)
        exec_set = set(state.stages_executed)
        avoided = tuple(
            sorted(s.value for s in (_ALL_STAGES - exec_set))
        )
        return RouteExecutionTrace(
            initial_route=state.initial_decision.route,
            final_route=state.current_decision.route,
            reason_code=state.current_decision.reason_code,
            adaptive_enabled=state.current_decision.adaptive_enabled,
            explicit_override=state.current_decision.explicit_override,
            escalations=tuple(state.escalations),
            stages_executed=executed,
            stages_avoided=avoided,
            candidate_count=int(candidate_count),
            stage_timings_ms=dict(state.stage_timings_ms),
            final_ranker=final_ranker,
            serialized_bytes=int(serialized_bytes),
            fallback_reason=fallback_reason,
            budget_selected=str(budget_selected),
            truncated=bool(truncated),
            deadline_exhausted=bool(state.deadline_exhausted),
            cancelled=bool(state.cancelled),
        )


# ---------------------------------------------------------------------------
# Indexed exact structural resolution helper (C.3 — zero repo-wide scans)
# ---------------------------------------------------------------------------


def _symbol_lookup_variants(sym: str) -> tuple[str, ...]:
    """Generate cross-language exact symbol lookup keys (`.`, `::`, `\\`, `#`)."""
    clean = sym.strip().strip("`'\"")
    if not clean:
        return ()
    variants: list[str] = [clean]
    if "::" in clean:
        variants.append(clean.replace("::", "."))
    if "\\" in clean:
        variants.append(clean.replace("\\", "."))
    if "#" in clean:
        variants.append(clean.replace("#", "."))
    if "->" in clean:
        variants.append(clean.replace("->", "."))
    return tuple(dict.fromkeys(v for v in variants if v))


def _check_file_live_state(
    workspace_root: Path | None,
    rel_path: str,
    indexed_size: int | None,
    indexed_mtime_ns: int | None = None,
) -> tuple[bool, bool]:
    """Fast single-file live check `(missing_on_disk, modified_on_disk)` using O(1) lstat."""
    if workspace_root is None:
        return False, False
    abs_p = workspace_root / rel_path
    try:
        lst = os.lstat(abs_p)
    except OSError:
        return True, False
    if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
        return True, False
    if indexed_size is not None and indexed_size >= 0 and int(lst.st_size) != int(indexed_size):
        return False, True
    if (
        indexed_mtime_ns is not None
        and indexed_mtime_ns > 0
        and int(lst.st_mtime_ns) != int(indexed_mtime_ns)
    ):
        return False, True
    return False, False


def resolve_exact_structural_candidates(
    snap: Any,
    decision: AdaptiveRouteDecision,
    *,
    authorizer: Any | None = None,
    check_live: bool = False,
    max_matches_per_anchor: int = 16,
) -> ExactStructuralResolution:
    """Resolve exact paths, line refs, routes, and symbols via O(log N) SQLite index queries.

    Enforces workspace jail & secret-path rejection when `authorizer` is supplied.
    Never scans the entire repository and never picks an arbitrary candidate when ambiguous.
    """
    ev = decision.evidence
    conn = snap.conn
    ws_root: Path | None = (
        authorizer.root
        if authorizer is not None
        else (Path(snap.workspace_root) if getattr(snap, "workspace_root", None) else None)
    )

    matches: list[ExactStructuralMatch] = []
    seen_match_keys: set[tuple[int, int | None]] = set()
    ambiguous_anchors: list[str] = []
    missing_anchors: list[str] = []
    stale_paths: list[str] = []
    missing_on_disk: list[str] = []
    line_focus: dict[str, int] = {}
    notes: list[str] = []

    def _validate_path(raw_path: str, *, strict_security: bool) -> str | None:
        norm = raw_path.strip().replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        if not norm:
            return None
        if authorizer is not None:
            try:
                return str(authorizer.validate_relative_path(norm, allow_missing=True))
            except WorkspaceSecurityError:
                if strict_security:
                    raise
                return None
        if ".." in norm.split("/") or "\x00" in norm:
            if strict_security:
                raise WorkspaceSecurityError(f"Path traversal rejected: {raw_path}")
            return None
        return norm

    def _add_match(
        m: ExactStructuralMatch,
        *,
        indexed_size: int | None = None,
        indexed_mtime_ns: int | None = None,
    ) -> None:
        if authorizer is not None:
            # Always re-validate resolved DB paths against jail + secret exclusions.
            authorizer.validate_relative_path(m.path, allow_missing=True)
        miss_disk, mod_disk = _check_file_live_state(
            ws_root, m.path, indexed_size, indexed_mtime_ns
        )
        if miss_disk:
            if m.path not in missing_on_disk:
                missing_on_disk.append(m.path)
            if m.path not in stale_paths:
                stale_paths.append(m.path)
            if "stale_indexed_file_missing_on_disk" not in notes:
                notes.append("stale_indexed_file_missing_on_disk")
            return
        if mod_disk and m.path not in stale_paths:
            stale_paths.append(m.path)
            if "index_stale_file_modified_on_disk" not in notes:
                notes.append("index_stale_file_modified_on_disk")
        k = (m.file_id, m.node_id)
        if k not in seen_match_keys:
            seen_match_keys.add(k)
            matches.append(m)

    # 1. Exact file paths & file:line references via UNIQUE files(path).
    line_ref_map: dict[str, tuple[int, int | None]] = {}
    for lp, ls, le in ev.line_references:
        norm_lp = _validate_path(lp, strict_security=True)
        if norm_lp:
            line_ref_map.setdefault(norm_lp, (ls, le))

    ordered_paths = list(dict.fromkeys([*ev.explicit_paths, *ev.inline_paths]))
    explicit_path_set = set(ev.explicit_paths)
    for raw_p in ordered_paths[:16]:
        safe_p = _validate_path(
            raw_p, strict_security=(raw_p in explicit_path_set or authorizer is not None)
        )
        if not safe_p:
            continue
        row = conn.execute(
            "SELECT file_id, path, language, sha256, parse_status, size, mtime_ns "
            "FROM files WHERE path = ? LIMIT 1",
            (safe_p,),
        ).fetchone()
        if row is None and "/" not in safe_p:
            # Bounded suffix match via LIKE only when basename supplied (no full-table Python scan).
            esc = safe_p.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            rows = conn.execute(
                "SELECT file_id, path, language, sha256, parse_status, size, mtime_ns FROM files "
                "WHERE path LIKE ? ESCAPE '\\' ORDER BY LENGTH(path) ASC, path ASC LIMIT ?",
                (f"%/{esc}", max_matches_per_anchor),
            ).fetchall()
            if not rows:
                missing_anchors.append(raw_p)
                continue
            if len(rows) > 1 and raw_p not in ambiguous_anchors:
                ambiguous_anchors.append(raw_p)
            for r in rows:
                fp = str(r[1])
                lref = line_ref_map.get(safe_p) or line_ref_map.get(fp)
                if lref is not None:
                    line_focus[fp] = lref[0]
                _add_match(
                    ExactStructuralMatch(
                        file_id=int(r[0]),
                        path=fp,
                        language=str(r[2]),
                        sha256=str(r[3]),
                        parse_status=str(r[4]),
                        match_kind="line_ref" if lref is not None else "exact_path",
                        anchor_text=raw_p,
                        line_start=lref[0] if lref is not None else None,
                        line_end=lref[1] if lref is not None else None,
                    ),
                    indexed_size=int(r[5]),
                    indexed_mtime_ns=int(r[6]),
                )
            continue
        if row is None:
            missing_anchors.append(raw_p)
            continue
        fp = str(row[1])
        lref = line_ref_map.get(safe_p) or line_ref_map.get(fp)
        if lref is not None:
            line_focus[fp] = lref[0]
        _add_match(
            ExactStructuralMatch(
                file_id=int(row[0]),
                path=fp,
                language=str(row[2]),
                sha256=str(row[3]),
                parse_status=str(row[4]),
                match_kind="line_ref" if lref is not None else "exact_path",
                anchor_text=raw_p,
                line_start=lref[0] if lref is not None else None,
                line_end=lref[1] if lref is not None else None,
            ),
            indexed_size=int(row[5]),
            indexed_mtime_ns=int(row[6]),
        )

    # 2. Exact routes via indexed nodes(kind, qualname/short_name).
    if ev.explicit_routes:
        from ontograph.extractors.web import normalize_route

        for raw_r in ev.explicit_routes[:8]:
            parts = raw_r.strip().split(None, 1)
            if len(parts) == 2 and parts[0].upper() in (
                "GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS",
            ):
                qstr = f"{parts[0].upper()} {normalize_route(parts[1])}"
                rrows = conn.execute(
                    "SELECT n.node_id, n.symbol_key, n.qualname, n.subtype, "
                    "n.line_start, n.line_end, "
                    "f.file_id, f.path, f.language, f.sha256, f.parse_status, f.size, f.mtime_ns "
                    "FROM nodes n JOIN files f ON f.file_id = n.file_id "
                    "WHERE +n.kind = ? AND n.qualname = ? ORDER BY f.path ASC LIMIT ?",
                    (int(NodeKind.ROUTE), qstr, max_matches_per_anchor),
                ).fetchall()
            else:
                npath = normalize_route(raw_r)
                rrows = conn.execute(
                    "SELECT n.node_id, n.symbol_key, n.qualname, n.subtype, "
                    "n.line_start, n.line_end, "
                    "f.file_id, f.path, f.language, f.sha256, f.parse_status, f.size, f.mtime_ns "
                    "FROM nodes n JOIN files f ON f.file_id = n.file_id "
                    "WHERE +n.kind = ? AND n.short_name = ? ORDER BY f.path ASC LIMIT ?",
                    (int(NodeKind.ROUTE), npath, max_matches_per_anchor),
                ).fetchall()
            if not rrows:
                missing_anchors.append(raw_r)
                continue
            if len(rrows) > 1 and raw_r not in ambiguous_anchors:
                ambiguous_anchors.append(raw_r)
            for r in rrows:
                fp = str(r[7])
                ls = int(r[4])
                if ls >= 1 and fp not in line_focus:
                    line_focus[fp] = ls
                _add_match(
                    ExactStructuralMatch(
                        file_id=int(r[6]),
                        path=fp,
                        language=str(r[8]),
                        sha256=str(r[9]),
                        parse_status=str(r[10]),
                        match_kind="exact_route",
                        anchor_text=raw_r,
                        node_id=int(r[0]),
                        symbol_key=str(r[1]),
                        qualname=str(r[2]),
                        subtype=str(r[3]),
                        line_start=ls,
                        line_end=int(r[5]),
                    ),
                    indexed_size=int(r[11]),
                    indexed_mtime_ns=int(r[12]),
                )

    # 3. Exact symbols (qualified, namespaced, overloaded, or short name) via indexed nodes columns.
    ordered_syms = list(dict.fromkeys([*ev.explicit_symbols, *ev.inline_symbols]))
    for raw_s in ordered_syms[:12]:
        variants = _symbol_lookup_variants(raw_s)
        if not variants:
            continue
        ph = ",".join("?" for _ in variants)
        srows = conn.execute(
            f"SELECT n.node_id, n.symbol_key, n.qualname, n.short_name, n.subtype, "
            f"n.line_start, n.line_end, f.file_id, f.path, f.language, "
            f"f.sha256, f.parse_status, f.size, f.mtime_ns "
            f"FROM nodes n JOIN files f ON f.file_id = n.file_id "
            f"WHERE +n.kind = ? AND ("
            f"n.symbol_key IN ({ph}) OR n.qualname IN ({ph}) OR n.short_name IN ({ph})) "
            f"ORDER BY f.path ASC, n.line_start ASC LIMIT ?",
            (int(NodeKind.SYMBOL), *variants, *variants, *variants, max_matches_per_anchor),
        ).fetchall()
        # Handle qualified/namespaced lookup (e.g. `Class.method` or `pkg::fn` or `a.b.Cls.m`)
        # strictly via indexed short_name match + qualname/path-segment prefix check (O(log N)).
        if not srows:
            for v in variants:
                if "." in v:
                    parts_v = [p for p in v.split(".") if p]
                    tail = parts_v[-1]
                    prefix_parts = parts_v[:-1]
                    cand_rows = conn.execute(
                        "SELECT n.node_id, n.symbol_key, n.qualname, n.short_name, n.subtype, "
                        "n.line_start, n.line_end, f.file_id, f.path, f.language, "
                        "f.sha256, f.parse_status, f.size, f.mtime_ns "
                        "FROM nodes n JOIN files f ON f.file_id = n.file_id "
                        "WHERE +n.kind = ? AND n.short_name = ? "
                        "ORDER BY f.path ASC, n.line_start ASC LIMIT ?",
                        (int(NodeKind.SYMBOL), tail, max_matches_per_anchor * 2),
                    ).fetchall()
                    matched_q: list[Any] = []
                    for cr in cand_rows:
                        qn_s = str(cr[2])
                        if qn_s == v or qn_s.endswith("." + v):
                            matched_q.append(cr)
                            continue
                        # Match namespace segments against file path + qualname parts
                        # (e.g. `engine::compute_fee` -> `src/engine/calc.rs`).
                        fp_no_ext = str(cr[8]).rsplit(".", 1)[0]
                        path_segs = [seg for seg in fp_no_ext.split("/") if seg]
                        qn_segs = [seg for seg in qn_s.split(".") if seg][:-1]
                        combined_ctx = path_segs + qn_segs
                        # Check ordered subsequence of prefix_parts in combined_ctx
                        pos = 0
                        for seg in combined_ctx:
                            if pos < len(prefix_parts) and seg == prefix_parts[pos]:
                                pos += 1
                        if prefix_parts and pos == len(prefix_parts):
                            matched_q.append(cr)
                    srows = matched_q[:max_matches_per_anchor]
                    if srows:
                        break
        if not srows:
            missing_anchors.append(raw_s)
            continue
        # Ambiguity detection: multiple distinct definitions (across files or overloaded methods).
        if len(srows) > 1:
            if raw_s not in ambiguous_anchors:
                ambiguous_anchors.append(raw_s)
            notes.append(f"ambiguous_symbol_matched_{len(srows)}_definitions")
        for r in srows:
            fp = str(r[8])
            ls = int(r[5])
            if ls >= 1 and fp not in line_focus:
                line_focus[fp] = ls
            _add_match(
                ExactStructuralMatch(
                    file_id=int(r[7]),
                    path=fp,
                    language=str(r[9]),
                    sha256=str(r[10]),
                    parse_status=str(r[11]),
                    match_kind="exact_symbol",
                    anchor_text=raw_s,
                    node_id=int(r[0]),
                    symbol_key=str(r[1]),
                    qualname=str(r[2]),
                    subtype=str(r[4]),
                    line_start=ls,
                    line_end=int(r[6]),
                ),
                indexed_size=int(r[12]),
                indexed_mtime_ns=int(r[13]),
            )

    is_ambiguous = bool(ambiguous_anchors)
    return ExactStructuralResolution(
        matches=tuple(matches),
        ambiguous=is_ambiguous,
        ambiguous_anchors=tuple(ambiguous_anchors),
        missing_anchors=tuple(missing_anchors),
        stale_paths=tuple(stale_paths),
        missing_on_disk_paths=tuple(missing_on_disk),
        line_focus=line_focus,
        notes=tuple(dict.fromkeys(notes)),
    )


# ---------------------------------------------------------------------------
# Phase 4C `route_task` (preserved & enriched with Phase C route metadata)
# ---------------------------------------------------------------------------


def route_task(
    processed: ProcessedInput,
    *,
    intent_override: TaskIntent | str | None = None,
) -> RoutingDecision:
    """Deterministically route a `ProcessedInput` without LLM calls or learned models.

    Conservative fallback:
      - Explicit override wins (never fabricates signals).
      - Inline/file logs, stack traces, or extracted bug errors trigger `bug_localization`.
      - Multiple competing non-bug intents yield `unknown` with `is_ambiguous=True` and
        explicit `mixed_intents` (routing safely to general `task_context`, never forcing
        bug-trained rankers onto non-bug work).
      - Zero matching signals yield `unknown` (`task_context` lexical+graph fallback).
    """
    ctrl = AdaptiveOptimizationController(enabled=True)
    adaptive = ctrl.decide(
        RouteRequest(
            query=processed.normalized_query,
            explicit_paths=processed.user_assertions.explicit_paths,
            explicit_symbols=processed.user_assertions.explicit_symbols,
            explicit_routes=processed.user_assertions.explicit_routes,
            intent_override=intent_override,
            processed=processed,
        )
    )

    if intent_override is not None:
        intent = (
            intent_override
            if isinstance(intent_override, TaskIntent)
            else TaskIntent(str(intent_override).strip().lower())
        )
        return RoutingDecision(
            intent=intent,
            explicit_override=True,
            is_ambiguous=False,
            mixed_intents=(),
            route_target=_TARGET_BY_INTENT[intent],
            rationale=f"explicit_override:{intent.value}",
            heuristic_signals=(f"override={intent.value}",),
            execution_route=adaptive.route,
            reason_code=adaptive.reason_code,
        )

    query = processed.normalized_query.strip()
    has_diag_artifacts = bool(
        processed.source_provenance.get("verified_log_path")
        or processed.inline_log_utf8_bytes > 0
        or processed.stack_utf8_bytes > 0
        or processed.extracted_errors
        or processed.frames
        or processed.failing_tests
    )

    if has_diag_artifacts:
        sigs: list[str] = []
        if processed.frames:
            sigs.append(f"frames={len(processed.frames)}")
        if processed.extracted_errors:
            sigs.append(f"errors={len(processed.extracted_errors)}")
        if processed.failing_tests:
            sigs.append(f"failing_tests={len(processed.failing_tests)}")
        if processed.inline_log_utf8_bytes > 0:
            sigs.append("inline_log_present")
        if processed.source_provenance.get("verified_log_path"):
            sigs.append("log_file_present")
        if processed.stack_utf8_bytes > 0:
            sigs.append("stack_present")
        return RoutingDecision(
            intent=TaskIntent.BUG_LOCALIZATION,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=(),
            route_target="bug_ranker",
            rationale="diagnostic_evidence_present",
            heuristic_signals=tuple(sigs),
            execution_route=adaptive.route,
            reason_code=adaptive.reason_code,
        )

    if not query:
        return RoutingDecision(
            intent=TaskIntent.UNKNOWN,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=(),
            route_target="task_context",
            rationale="empty_query_conservative_fallback",
            heuristic_signals=(),
            execution_route=adaptive.route,
            reason_code=adaptive.reason_code,
        )

    matched: list[tuple[TaskIntent, list[str]]] = []
    for intent, patterns in _INTENT_PATTERNS:
        hits = [label for label, pat in patterns if pat.search(query)]
        if hits:
            matched.append((intent, hits))

    if not matched:
        return RoutingDecision(
            intent=TaskIntent.UNKNOWN,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=(),
            route_target="task_context",
            rationale="no_intent_signals_conservative_fallback",
            heuristic_signals=(),
            execution_route=adaptive.route,
            reason_code=adaptive.reason_code,
        )

    if len(matched) == 1:
        only_intent, only_hits = matched[0]
        return RoutingDecision(
            intent=only_intent,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=(),
            route_target=_TARGET_BY_INTENT[only_intent],
            rationale=f"matched_single_intent:{only_intent.value}",
            heuristic_signals=tuple(only_hits),
            execution_route=adaptive.route,
            reason_code=adaptive.reason_code,
        )

    intents_set = {m[0] for m in matched}
    all_signals = tuple(sig for _it, hs in matched for sig in hs)
    mixed_names = tuple(it.value for it, _hs in matched)

    if intents_set == {TaskIntent.CHANGE_IMPACT, TaskIntent.DEPENDENCY_ANALYSIS}:
        return RoutingDecision(
            intent=TaskIntent.CHANGE_IMPACT,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=mixed_names,
            route_target="symbol_or_trace",
            rationale="change_impact_subsumes_dependency_keywords",
            heuristic_signals=all_signals,
            execution_route=adaptive.route,
            reason_code=adaptive.reason_code,
        )
    if intents_set == {TaskIntent.FEATURE_IMPLEMENTATION, TaskIntent.TESTING}:
        return RoutingDecision(
            intent=TaskIntent.TESTING,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=mixed_names,
            route_target="task_context",
            rationale="testing_pattern_more_specific_than_generic_add",
            heuristic_signals=all_signals,
            execution_route=adaptive.route,
            reason_code=adaptive.reason_code,
        )
    if intents_set == {TaskIntent.FEATURE_IMPLEMENTATION, TaskIntent.REFACTORING}:
        return RoutingDecision(
            intent=TaskIntent.REFACTORING,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=mixed_names,
            route_target="task_context",
            rationale="refactoring_pattern_more_specific_than_generic_add",
            heuristic_signals=all_signals,
            execution_route=adaptive.route,
            reason_code=adaptive.reason_code,
        )
    if intents_set == {TaskIntent.FEATURE_IMPLEMENTATION, TaskIntent.CODE_NAVIGATION}:
        return RoutingDecision(
            intent=TaskIntent.CODE_NAVIGATION,
            explicit_override=False,
            is_ambiguous=False,
            mixed_intents=mixed_names,
            route_target="symbol_or_trace",
            rationale="navigation_pattern_more_specific",
            heuristic_signals=all_signals,
            execution_route=adaptive.route,
            reason_code=adaptive.reason_code,
        )

    return RoutingDecision(
        intent=TaskIntent.UNKNOWN,
        explicit_override=False,
        is_ambiguous=True,
        mixed_intents=mixed_names,
        route_target="task_context",
        rationale="mixed_or_ambiguous_intents_conservative_fallback",
        heuristic_signals=all_signals,
        execution_route=adaptive.route,
        reason_code=adaptive.reason_code,
    )


__all__ = [
    "AdaptiveOptimizationController",
    "is_adaptive_routing_enabled",
    "resolve_exact_structural_candidates",
    "route_task",
]
