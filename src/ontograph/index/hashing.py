"""Deterministic hashing, stable IDs, and raw-byte encoding observation."""

from __future__ import annotations

import codecs
import hashlib
from dataclasses import dataclass


@dataclass(frozen=True)
class SourceObservation:
    """Raw-byte inspection preserving BOM, line endings, and encoding reliability."""

    sha256: str
    size: int
    is_binary: bool
    encoding: str
    encoding_reliable: bool
    bom: str | None
    line_ending: str
    text: str | None


def sha256_bytes(data: bytes) -> str:
    """Return lowercase hexadecimal SHA-256 of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    """Return lowercase hexadecimal SHA-256 of UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()


def stable_id(namespace: str, *parts: str) -> str:
    """Derive a deterministic 24-char hex identifier independent of PYTHONHASHSEED."""
    h = hashlib.sha256()
    h.update(namespace.encode("utf-8"))
    for part in parts:
        h.update(b"\x00")
        h.update(part.encode("utf-8", "surrogateescape"))
    return h.hexdigest()[:24]


def detect_line_ending(data: bytes) -> str:
    """Classify dominant line endings without mutating source bytes."""
    crlf = data.count(b"\r\n")
    lf_only = data.count(b"\n") - crlf
    cr_only = data.count(b"\r") - crlf
    if crlf and not lf_only and not cr_only:
        return "crlf"
    if lf_only and not crlf and not cr_only:
        return "lf"
    if crlf or lf_only or cr_only:
        return "mixed"
    return "none"


def _detect_bom(data: bytes) -> str | None:
    if data.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if data.startswith(codecs.BOM_UTF32_LE):
        return "utf-32-le"
    if data.startswith(codecs.BOM_UTF32_BE):
        return "utf-32-be"
    if data.startswith(codecs.BOM_UTF16_LE):
        return "utf-16-le"
    if data.startswith(codecs.BOM_UTF16_BE):
        return "utf-16-be"
    return None


def observe_source_bytes(data: bytes, *, retain_text: bool = True) -> SourceObservation:
    """Inspect raw source bytes without mutating or normalizing canonical content."""
    digest = sha256_bytes(data)
    size = len(data)
    bom = _detect_bom(data)

    # UTF-16/UTF-32 BOM files legitimately contain NUL bytes; decode those first.
    if bom in ("utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be"):
        try:
            text = data.decode(bom)
            return SourceObservation(
                sha256=digest,
                size=size,
                is_binary=False,
                encoding=bom,
                encoding_reliable=False,
                bom=bom,
                line_ending=detect_line_ending(data),
                text=text if retain_text else None,
            )
        except UnicodeDecodeError:
            pass

    if b"\x00" in data:
        return SourceObservation(
            sha256=digest,
            size=size,
            is_binary=True,
            encoding="binary",
            encoding_reliable=False,
            bom=bom,
            line_ending="none",
            text=None,
        )

    try:
        text = data.decode("utf-8")
        return SourceObservation(
            sha256=digest,
            size=size,
            is_binary=False,
            encoding="utf-8-sig" if bom == "utf-8-sig" else "utf-8",
            encoding_reliable=True,
            bom=bom,
            line_ending=detect_line_ending(data),
            text=text if retain_text else None,
        )
    except UnicodeDecodeError:
        # Fallback for non-UTF-8 text: searchable, explicitly marked unreliable for byte spans
        fallback_text: str | None = data.decode("latin-1") if retain_text else None
        return SourceObservation(
            sha256=digest,
            size=size,
            is_binary=False,
            encoding="latin-1-fallback",
            encoding_reliable=False,
            bom=bom,
            line_ending=detect_line_ending(data),
            text=fallback_text,
        )
