"""Structured exception hierarchy for OntoGraph Phase 1."""

from __future__ import annotations


class OntoGraphError(Exception):
    """Base exception for all OntoGraph errors."""


class WorkspaceSecurityError(OntoGraphError):
    """Raised when a path or filesystem access violates workspace confinement."""


class SchemaMismatchError(OntoGraphError):
    """Raised when an existing database or graph binary schema is incompatible."""


class SnapshotNotFoundError(OntoGraphError):
    """Raised when no valid committed snapshot exists or requested generation is absent."""


class SnapshotCorruptError(OntoGraphError):
    """Raised when snapshot metadata, graph arrays, or source CAS bytes fail verification."""


class SourceDriftError(OntoGraphError):
    """Raised when live workspace bytes no longer match a pinned snapshot hash."""


class GraphValidationError(OntoGraphError):
    """Raised when compiled OGCSR v1 graph invariants fail validation."""


class StorageLockError(OntoGraphError):
    """Raised when a single-writer lock or reader lease cannot be acquired."""


class StorageSpaceError(OntoGraphError):
    """Raised when disk free space or configured workspace cache quota blocks publication."""


class ParseError(OntoGraphError):
    """Raised for unrecoverable parsing failures outside normal per-file error accounting."""


class IndexCancelledError(OntoGraphError):
    """Raised when an in-progress indexing run is cancelled cleanly before publication."""
