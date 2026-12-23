"""Strict typed Pydantic input models for the 7 OntoGraph MCP tools."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

BudgetArg = Literal["minimal", "balanced", "deep"] | int
BugModeArg = Literal["auto", "fast", "graph", "light"]
IntentArg = Literal[
    "architecture_understanding",
    "feature_implementation",
    "code_navigation",
    "refactoring",
    "dependency_analysis",
    "change_impact",
    "testing",
    "bug_localization",
    "unknown",
]
DirectionArg = Literal["both", "out", "in"]
RelationArg = Literal[
    "CONTAINS",
    "IMPORTS",
    "CALLS",
    "INHERITS",
    "UI_LINK",
    "HTTP_LINK",
    "ACCESSES_DATA",
    "TESTS",
]


QUERY_MAX_UTF8_BYTES = 16 * 1024
STACK_MAX_UTF8_BYTES = 256 * 1024
INLINE_LOG_HARD_MAX_UTF8_BYTES = 16 * 1024 * 1024


def _check_utf8_bytes(v: str, *, field: str, max_bytes: int, hint: str = "") -> str:
    n = len(v.encode("utf-8", "surrogatepass"))
    if n > max_bytes:
        extra = f" {hint}" if hint else ""
        raise ValueError(f"{field} exceeds {max_bytes} UTF-8 bytes (got {n}).{extra}")
    return v


def _validate_budget(v: str | int | None) -> str | int | None:
    if v is None or isinstance(v, str):
        if isinstance(v, str) and v not in ("minimal", "balanced", "deep"):
            raise ValueError("budget string must be minimal, balanced, or deep")
        return v
    if not (128 <= int(v) <= 16384):
        raise ValueError("numeric budget must be in [128, 16384] estimated tokens")
    return int(v)


class _StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class CodebaseContextArgs(_StrictInput):
    budget: BudgetArg | None = Field(
        default=None,
        description=(
            "Budget profile: omit for balanced (1600, default); minimal (800) for quick checks; "
            "deep (3200) only when balanced + expand_context are insufficient; or int."
        ),
    )
    check_live: bool = Field(
        default=False, description="Check disk mtimes/sizes to detect stale index entries."
    )

    @field_validator("budget")
    @classmethod
    def _chk_budget(cls, v: str | int | None) -> str | int | None:
        return _validate_budget(v)


class TaskContextArgs(_StrictInput):
    query: str = Field(
        ...,
        min_length=1,
        max_length=16384,
        description="Natural-language development task or refactoring goal.",
    )
    intent: IntentArg | None = Field(
        default=None, description="Optional explicit task-intent override."
    )
    paths: list[str] = Field(
        default_factory=list,
        max_length=32,
        description="Optional workspace-relative paths to seed relevance.",
    )
    symbols: list[str] = Field(
        default_factory=list,
        max_length=32,
        description="Optional symbol names to seed relevance.",
    )
    routes: list[str] = Field(
        default_factory=list,
        max_length=16,
        description="Optional HTTP/UI routes to seed relevance.",
    )
    use_graph: bool = Field(
        default=True, description="Include bounded ontology-graph neighborhood expansion."
    )
    include_excerpts: bool = Field(
        default=False, description="Include bounded redacted source excerpts when budget allows."
    )
    force: bool = Field(
        default=False,
        description="Resend excerpts even if already delivered in this snapshot session.",
    )
    limit: int = Field(default=10, ge=1, le=25, description="Max candidate files to retrieve.")
    budget: BudgetArg | None = Field(
        default=None,
        description=(
            "Budget profile: omit for balanced (1600, default); minimal (800) for quick checks; "
            "deep (3200) only when balanced + expand_context are insufficient; or int."
        ),
    )
    check_live: bool = Field(default=False, description="Check live files for index staleness.")

    @field_validator("query")
    @classmethod
    def _chk_query_bytes(cls, v: str) -> str:
        return _check_utf8_bytes(v, field="query", max_bytes=QUERY_MAX_UTF8_BYTES)

    @field_validator("budget")
    @classmethod
    def _chk_budget(cls, v: str | int | None) -> str | int | None:
        return _validate_budget(v)


class LocateBugArgs(_StrictInput):
    query: str = Field(
        default="",
        max_length=16384,
        description="Bug summary, failing behavior, or error description.",
    )
    log: str = Field(
        default="",
        max_length=INLINE_LOG_HARD_MAX_UTF8_BYTES,
        description=(
            "Optional inline terminal/log output (distilled locally, never echoed raw). "
            "Use workspace-relative log_path for logs exceeding transport inline limits."
        ),
    )
    stack: str = Field(
        default="",
        max_length=STACK_MAX_UTF8_BYTES,
        description="Optional inline stack trace or exception traceback.",
    )
    log_path: str | None = Field(
        default=None,
        max_length=512,
        description="Optional workspace-relative local log file path.",
    )
    paths: list[str] = Field(
        default_factory=list,
        max_length=32,
        description="Optional workspace-relative suspect paths.",
    )
    symbols: list[str] = Field(
        default_factory=list,
        max_length=32,
        description="Optional suspect symbol names.",
    )
    routes: list[str] = Field(
        default_factory=list,
        max_length=16,
        description="Optional failing HTTP/UI routes.",
    )
    mode: BugModeArg | None = Field(
        default=None,
        description="auto (compact_gnn->lgb_tuned->light_c1), graph, fast, or light.",
    )
    limit: int = Field(default=10, ge=1, le=25, description="Max ranked suspect files.")
    include_tests: bool = Field(default=False, description="Include test files in ranking.")
    include_docs: bool = Field(default=False, description="Include doc files in ranking.")
    budget: BudgetArg | None = Field(
        default=None,
        description=(
            "Budget profile: omit for balanced (1600, default); minimal (800) for quick checks; "
            "deep (3200) only when balanced + expand_context are insufficient; or int."
        ),
    )

    @field_validator("query")
    @classmethod
    def _chk_query_bytes(cls, v: str) -> str:
        return _check_utf8_bytes(v, field="query", max_bytes=QUERY_MAX_UTF8_BYTES)

    @field_validator("stack")
    @classmethod
    def _chk_stack_bytes(cls, v: str) -> str:
        return _check_utf8_bytes(v, field="stack", max_bytes=STACK_MAX_UTF8_BYTES)

    @field_validator("log")
    @classmethod
    def _chk_log_bytes(cls, v: str) -> str:
        return _check_utf8_bytes(
            v,
            field="log",
            max_bytes=INLINE_LOG_HARD_MAX_UTF8_BYTES,
            hint="Use an authorized workspace-relative log_path (up to 64 MiB).",
        )

    @field_validator("budget")
    @classmethod
    def _chk_budget(cls, v: str | int | None) -> str | int | None:
        return _validate_budget(v)


class FindSymbolArgs(_StrictInput):
    symbol: str | None = Field(
        default=None,
        max_length=256,
        description="Canonical symbol name to locate.",
    )
    query: str | None = Field(
        default=None,
        max_length=256,
        description="Alias for symbol.",
    )
    kind: str | None = Field(
        default=None, max_length=64, description="Optional symbol kind filter."
    )
    path_hint: str | None = Field(
        default=None,
        max_length=512,
        description="Optional workspace-relative path substring/prefix hint.",
    )
    allow_partial: bool = Field(
        default=True, description="Allow bounded substring matching when no exact match exists."
    )
    limit: int = Field(default=25, ge=1, le=50, description="Max definitions to return.")
    budget: BudgetArg | None = Field(default=None)
    check_live: bool = Field(default=False)

    @model_validator(mode="after")
    def _chk_symbol_or_query(self) -> FindSymbolArgs:
        s = self.symbol.strip() if isinstance(self.symbol, str) else ""
        q = self.query.strip() if isinstance(self.query, str) else ""
        if s and q and s != q:
            raise ValueError(
                "Conflicting arguments: 'symbol' and 'query' differ; pass only one or equal values."
            )
        resolved = s or q
        if not resolved:
            raise ValueError(
                "Provide 'symbol' (or alias 'query'). "
                'Example: {"symbol": "authenticateUser"}'
            )
        self.symbol = resolved
        return self

    @property
    def resolved_symbol(self) -> str:
        return self.symbol or ""

    @field_validator("budget")
    @classmethod
    def _chk_budget(cls, v: str | int | None) -> str | int | None:
        return _validate_budget(v)


class TraceDependenciesArgs(_StrictInput):
    target: str = Field(
        ...,
        min_length=1,
        max_length=512,
        description="Symbol name or workspace-relative file path to trace.",
    )
    mode: Literal["trace", "impact"] = Field(
        default="trace",
        description="trace: dependency neighborhood; impact: incoming blast radius & tests.",
    )
    direction: DirectionArg = Field(
        default="both", description="Traversal direction (used in trace mode)."
    )
    relations: list[RelationArg] = Field(
        default_factory=list,
        max_length=8,
        description=(
            "Optional relation filter. Defaults to semantic dependencies "
            "(CALLS/IMPORTS/INHERITS/HTTP_LINK/UI_LINK/ACCESSES_DATA/TESTS); "
            "specify ['CONTAINS'] only for explicit structural containment."
        ),
    )
    max_depth: int = Field(default=2, ge=1, le=5, description="Maximum traversal hops.")
    max_nodes: int = Field(default=128, ge=8, le=256, description="Maximum visited nodes.")
    max_edges: int = Field(default=256, ge=8, le=512, description="Maximum returned edges.")
    include_inferred: bool = Field(
        default=True, description="Include lower-confidence inferred references (labeled)."
    )
    budget: BudgetArg | None = Field(default=None)
    check_live: bool = Field(default=False)

    @field_validator("budget")
    @classmethod
    def _chk_budget(cls, v: str | int | None) -> str | int | None:
        return _validate_budget(v)


class ExpandContextArgs(_StrictInput):
    handle: str = Field(
        ...,
        min_length=4,
        max_length=128,
        description="Opaque snapshot-bound context handle from a prior OntoGraph tool call.",
    )
    line_start: int | None = Field(
        default=None, ge=1, description="Optional 1-based start line for source_excerpt handles."
    )
    line_end: int | None = Field(
        default=None, ge=1, description="Optional 1-based end line for source_excerpt handles."
    )
    max_items: int = Field(default=20, ge=1, le=50, description="Max expanded items to return.")
    force: bool = Field(
        default=False, description="Resend full content even if sent earlier in this session."
    )
    budget: BudgetArg | None = Field(default=None)


class IndexStatusArgs(_StrictInput):
    check_live: bool = Field(
        default=False, description="Inspect workspace files on disk for index freshness."
    )
    budget: BudgetArg | None = Field(default=None)

    @field_validator("budget")
    @classmethod
    def _chk_budget(cls, v: str | int | None) -> str | int | None:
        return _validate_budget(v)


__all__ = [
    "CodebaseContextArgs",
    "ExpandContextArgs",
    "FindSymbolArgs",
    "IndexStatusArgs",
    "LocateBugArgs",
    "TaskContextArgs",
    "TraceDependenciesArgs",
]
