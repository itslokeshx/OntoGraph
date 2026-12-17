from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from indexer.syntax import Syntax

TRUSTED_EDGE_CONFIDENCE = 0.5


class OntoGraphError(Exception):
    pass


class SchemaVersionError(OntoGraphError):
    pass


class StageError(OntoGraphError):
    def __init__(self, stage: str, message: str) -> None:
        super().__init__(f"[{stage}] {message}")
        self.stage = stage
        self.message = message


class GrammarUnavailable(OntoGraphError):
    pass


@dataclass(slots=True)
class FunctionRecord:
    name: str
    qualified_name: str
    kind: str
    start_line: int
    end_line: int
    signature: str
    body_text: str
    body_truncated: bool
    parent_index: int | None
    start_byte: int | None = None
    end_byte: int | None = None
    fixed_arity: int | None = None


@dataclass(slots=True)
class ImportRecord:
    raw: str
    kind: str
    line: int
    start_byte: int | None = None
    end_byte: int | None = None


@dataclass(slots=True)
class CallRecord:
    callee_name: str
    qualifier: str | None
    is_member: bool
    line: int
    caller_index: int | None
    receiver_type: str | None = None
    receiver_is_self: bool = False
    call_kind: str = "call"
    lexical_kind: str | None = None
    lexical_target: str | None = None
    lexical_symbol: str | None = None
    receiver_pkg: str | None = None
    start_byte: int | None = None
    end_byte: int | None = None
    argument_count: int | None = None


@dataclass(slots=True)
class FileExtraction:
    path: str
    language: str
    tier: str
    functions: list[FunctionRecord] = field(default_factory=list)
    imports: list[ImportRecord] = field(default_factory=list)
    calls: list[CallRecord] = field(default_factory=list)
    parse_ok: bool = True
    parse_error: str | None = None
    line_count: int = 0
    token_estimate: int = 0
    package_name: str | None = None
    syntax: Syntax | None = None
    web: dict | None = None


@dataclass(slots=True)
class ScanEntry:
    path: str
    size_bytes: int
    mtime_ns: int
    sha256: str
    language: str
    tier: str


@dataclass(slots=True)
class StoredFile:
    id: int
    path: str
    language: str
    tier: str
    sha256: str
    size_bytes: int
    mtime_ns: int
    line_count: int
    token_estimate: int
    parse_ok: bool
    parse_error: str | None
    indexed_at: str
    package_name: str | None = None


FileRow = StoredFile


@dataclass(slots=True)
class SyncDiff:
    added: list[str]
    modified: list[str]
    deleted: list[str]
    unchanged_count: int


@dataclass(slots=True)
class NodeRow:
    id: int
    type: str
    file_id: int
    path: str
    name: str
    qualified_name: str
    kind: str
    start_line: int
    end_line: int
    signature: str
    body_text: str
    body_truncated: bool


@dataclass(slots=True)
class EdgeRow:
    id: int
    src: int
    dst: int
    type: str
    weight: float
    confidence: float
    tier: str | None


@dataclass(slots=True)
class RawImportRow:
    id: int
    file_id: int
    raw: str
    kind: str
    line: int
    end_byte: int | None = None


@dataclass(slots=True)
class RawCallRow:
    id: int
    file_id: int
    caller_node_id: int | None
    callee_name: str
    qualifier: str | None
    is_member: bool
    line: int
    receiver_type: str | None = None
    receiver_is_self: bool = False
    call_kind: str = "call"
    lexical_kind: str | None = None
    lexical_target: str | None = None
    lexical_symbol: str | None = None
    receiver_pkg: str | None = None
    start_byte: int | None = None
    end_byte: int | None = None
    argument_count: int | None = None


@dataclass(slots=True)
class ResolvedEdge:
    src: int
    dst: int
    type: str
    weight: float = 1.0
    confidence: float = 1.0
    tier: str | None = None


@dataclass(slots=True)
class CoChangeEdge:
    src_path: str
    dst_path: str
    weight: float
    co_count: int


@dataclass(slots=True)
class ResolutionStats:
    imports_raw: int = 0
    imports_resolved: int = 0
    calls_raw: int = 0
    resolved_call_sites: int = 0
    trusted_call_sites: int = 0
    speculative_call_sites: int = 0
    external_call_sites: int = 0
    calls_resolved_by_tier: dict[str, int] = field(default_factory=dict)
    calls_edges_trusted: int = 0
    calls_edges_speculative: int = 0
    ambiguous_calls: int = 0
    unresolved_calls: int = 0
    files_resolved: int = 0


@dataclass(slots=True)
class IndexStats:
    snapshot: str = ""
    inventory_entries: int = 0
    sources_preserved: int = 0
    read_errors: int = 0
    syntax_errors: int = 0
    canonical_call_sites: int = 0
    canonical_call_outcomes: dict[str, int] = field(default_factory=dict)
    analysis_limitations: int = 0
    files_total: int = 0
    files_added: int = 0
    files_modified: int = 0
    files_deleted: int = 0
    files_skipped: int = 0
    files_parse_failed: int = 0
    files_by_language: dict[str, int] = field(default_factory=dict)
    files_by_tier: dict[str, int] = field(default_factory=dict)
    functions: int = 0
    imports_raw: int = 0
    imports_resolved: int = 0
    calls_raw: int = 0
    resolved_call_sites: int = 0
    trusted_call_sites: int = 0
    speculative_call_sites: int = 0
    external_call_sites: int = 0
    distinct_calls_edges: int = 0
    trusted_calls_edges: int = 0
    speculative_calls_edges: int = 0
    calls_resolved_by_tier: dict[str, int] = field(default_factory=dict)
    calls_precision_by_tier: dict[str, int] = field(default_factory=dict)
    ambiguous_calls: int = 0
    unresolved_calls: int = 0
    edges_by_type: dict[str, int] = field(default_factory=dict)
    cochange_edges: int = 0
    files_resolved: int = 0
    timings: dict[str, float] = field(default_factory=dict)
    noop: bool = False
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def format(self) -> str:
        calls_line = (
            f"call_sites: raw={self.calls_raw} "
            f"resolved={self.resolved_call_sites} "
            f"(trusted={self.trusted_call_sites} speculative={self.speculative_call_sites}) "
            f"external={self.external_call_sites}"
        )
        if not self.noop:
            calls_line += f" ambiguous={self.ambiguous_calls} unresolved={self.unresolved_calls}"
        edges_line = (
            f"calls_edges: distinct={self.distinct_calls_edges} "
            f"trusted={self.trusted_calls_edges} speculative={self.speculative_calls_edges} "
            f"by_tier={dict(sorted(self.calls_resolved_by_tier.items()))}"
        )
        lines = [
            f"status: {'noop' if self.noop else 'indexed'}",
            (
                f"files: total={self.files_total} added={self.files_added} "
                f"modified={self.files_modified} deleted={self.files_deleted} "
                f"skipped={self.files_skipped} parse_failed={self.files_parse_failed}"
            ),
            f"functions: {self.functions}",
            f"imports: {self.imports_resolved}/{self.imports_raw} resolved",
            calls_line,
            edges_line,
            (
                f"calls_precision (conf>={TRUSTED_EDGE_CONFIDENCE:.1f}): "
                f"trusted_edges={self.trusted_calls_edges} "
                f"by_tier={dict(sorted(self.calls_precision_by_tier.items()))}"
            ),
            f"files_resolved: {self.files_resolved}",
            f"cochange_edges: {self.cochange_edges}",
            f"edges_by_type: {dict(sorted(self.edges_by_type.items()))}",
            f"files_by_language: {dict(sorted(self.files_by_language.items()))}",
            f"files_by_tier: {dict(sorted(self.files_by_tier.items()))}",
        ]
        if self.timings:
            timing_parts = [f"{k}={v * 1000:.1f}ms" for k, v in self.timings.items()]
            lines.append("timings: " + " ".join(timing_parts))
        if self.warnings:
            lines.append(f"warnings ({len(self.warnings)}):")
            for w in self.warnings:
                lines.append(f"  - {w}")
        return "\n".join(lines)
