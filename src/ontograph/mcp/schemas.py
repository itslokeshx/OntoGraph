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
QUERY_MULTILINE_LOG_MAX_UTF8_BYTES = 256 * 1024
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
    budget: BudgetArg | None = Field(default=None)
    check_live: bool = Field(default=False)

    @field_validator("budget")
    @classmethod
    def _chk_budget(cls, v: str | int | None) -> str | int | None:
        return _validate_budget(v)


class TaskContextArgs(_StrictInput):
    query: str = Field(..., min_length=1, max_length=16384)
    intent: IntentArg | None = Field(default=None)
    paths: list[str] = Field(default_factory=list, max_length=32)
    symbols: list[str] = Field(default_factory=list, max_length=32)
    routes: list[str] = Field(default_factory=list, max_length=16)
    use_graph: bool = Field(default=True)
    include_excerpts: bool = Field(default=False)
    force: bool = Field(default=False)
    limit: int = Field(default=10, ge=1, le=25)
    budget: BudgetArg | None = Field(default=None)
    check_live: bool = Field(default=False)

    @field_validator("query")
    @classmethod
    def _chk_query_bytes(cls, v: str) -> str:
        return _check_utf8_bytes(v, field="query", max_bytes=QUERY_MAX_UTF8_BYTES)

    @field_validator("budget")
    @classmethod
    def _chk_budget(cls, v: str | int | None) -> str | int | None:
        return _validate_budget(v)


class LocateBugArgs(_StrictInput):
    query: str = Field(default="", max_length=QUERY_MULTILINE_LOG_MAX_UTF8_BYTES)
    log: str = Field(default="", max_length=INLINE_LOG_HARD_MAX_UTF8_BYTES)
    stack: str = Field(default="", max_length=STACK_MAX_UTF8_BYTES)
    log_path: str | None = Field(default=None, max_length=512)
    paths: list[str] = Field(default_factory=list, max_length=32)
    symbols: list[str] = Field(default_factory=list, max_length=32)
    routes: list[str] = Field(default_factory=list, max_length=16)
    mode: BugModeArg | None = Field(default=None)
    limit: int = Field(default=10, ge=1, le=25)
    include_tests: bool = Field(default=False)
    include_docs: bool = Field(default=False)
    force: bool = Field(default=False)
    budget: BudgetArg | None = Field(default=None)

    @field_validator("query")
    @classmethod
    def _chk_query_bytes(cls, v: str) -> str:
        limit = (
            QUERY_MULTILINE_LOG_MAX_UTF8_BYTES
            if v.count("\n") >= 8
            else QUERY_MAX_UTF8_BYTES
        )
        return _check_utf8_bytes(v, field="query", max_bytes=limit)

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
    symbol: str | None = Field(default=None, max_length=256)
    query: str | None = Field(default=None, max_length=256)
    kind: str | None = Field(default=None, max_length=64)
    path_hint: str | None = Field(default=None, max_length=512)
    allow_partial: bool = Field(default=True)
    limit: int = Field(default=25, ge=1, le=50)
    force: bool = Field(default=False)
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
    target: str = Field(..., min_length=1, max_length=512)
    mode: Literal["trace", "impact"] = Field(default="trace")
    direction: DirectionArg = Field(default="both")
    relations: list[RelationArg] = Field(default_factory=list, max_length=8)
    max_depth: int = Field(default=2, ge=1, le=5)
    max_nodes: int = Field(default=128, ge=8, le=256)
    max_edges: int = Field(default=256, ge=8, le=512)
    include_inferred: bool = Field(default=True)
    budget: BudgetArg | None = Field(default=None)
    check_live: bool = Field(default=False)

    @field_validator("budget")
    @classmethod
    def _chk_budget(cls, v: str | int | None) -> str | int | None:
        return _validate_budget(v)


class ExpandContextArgs(_StrictInput):
    handle: str | None = Field(default=None, min_length=4, max_length=128)
    id: str | None = Field(default=None, min_length=4, max_length=128)
    ids: list[str] | None = Field(default=None, max_length=6)
    line_start: int | None = Field(default=None, ge=1)
    line_end: int | None = Field(default=None, ge=1)
    max_items: int = Field(default=20, ge=1, le=50)
    force: bool = Field(default=False)
    budget: BudgetArg | None = Field(default=None)

    @model_validator(mode="after")
    def _chk_handle_or_alias(self) -> ExpandContextArgs:
        h = self.handle.strip() if isinstance(self.handle, str) else ""
        if not h and isinstance(self.id, str):
            h = self.id.strip()
        if not h and self.ids:
            first = next((str(x).strip() for x in self.ids if str(x).strip()), "")
            h = first
        if not h or len(h) < 4:
            raise ValueError(
                "Provide 'handle' (or alias 'ids'). Example: {\"handle\": \"exp_...\"}"
            )
        if (
            self.line_start is not None
            and self.line_end is not None
            and self.line_end < self.line_start
        ):
            raise ValueError(
                f"line_end ({self.line_end}) must be >= line_start ({self.line_start})."
            )
        self.handle = h
        return self

    @property
    def resolved_handle(self) -> str:
        return self.handle or ""

    @field_validator("budget")
    @classmethod
    def _chk_budget(cls, v: str | int | None) -> str | int | None:
        return _validate_budget(v)


class IndexStatusArgs(_StrictInput):
    check_live: bool = Field(default=False)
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
