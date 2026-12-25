"""Optional local prebuilt SCIP JSON importer with exact Unicode/CRLF span mapping."""

from __future__ import annotations

import json
import posixpath
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ontograph.index.hashing import sha256_bytes

MAX_SCIP_ARTIFACT_BYTES = 64 * 1024 * 1024
SUPPORTED_ENCODINGS = frozenset(
    {
        "UTF8CodeUnitOffsetFromLineStart",
        "UTF16CodeUnitOffsetFromLineStart",
        "UTF32CodeUnitOffsetFromLineStart",
    }
)

# SCIP SymbolRole bit flags
ROLE_DEFINITION = 1
ROLE_IMPORT = 2
ROLE_WRITE = 4
ROLE_READ = 8


@dataclass(frozen=True)
class ScipImportResult:
    """Summary of admitted, converted, conflicted, and rejected SCIP records."""

    provider_state: str  # "disabled" | "unavailable" | "active" | "stale" | "invalid"
    provider_version: str
    artifact_sha256: str | None
    admitted_records: int = 0
    verified_hash_docs: int = 0
    unverified_hash_docs: int = 0
    stale_docs: int = 0
    rejected_docs: int = 0
    rejected_ranges: int = 0
    conflicts_count: int = 0
    external_symbols: int = 0
    reasons: tuple[str, ...] = ()
    rows_to_store: tuple[tuple[Any, ...], ...] = ()
    stats: dict[str, int] = field(default_factory=dict)


def _split_lines_keepends(raw: bytes) -> list[bytes]:
    if not raw:
        return [b""]
    return raw.splitlines(keepends=True)


def _line_col_to_byte_offset(
    raw: bytes,
    line_starts: list[int],
    lines: list[bytes],
    line_0: int,
    col_units: int,
    position_encoding: str,
) -> int | None:
    if line_0 < 0 or col_units < 0 or line_0 >= len(lines):
        return None
    line_bytes = lines[line_0]
    # Strip trailing CRLF or LF before measuring code units
    content_bytes = line_bytes
    if content_bytes.endswith(b"\r\n"):
        content_bytes = content_bytes[:-2]
    elif content_bytes.endswith((b"\n", b"\r")):
        content_bytes = content_bytes[:-1]

    if position_encoding == "UTF8CodeUnitOffsetFromLineStart":
        if col_units > len(content_bytes):
            return None
        return line_starts[line_0] + col_units

    try:
        line_text = content_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return None

    if position_encoding == "UTF16CodeUnitOffsetFromLineStart":
        units = 0
        for idx, ch in enumerate(line_text):
            if units == col_units:
                return line_starts[line_0] + len(line_text[:idx].encode("utf-8"))
            units += 2 if ord(ch) > 0xFFFF else 1
            if units > col_units:
                return None  # falls inside a surrogate pair
        if units == col_units:
            return line_starts[line_0] + len(content_bytes)
        return None

    if position_encoding == "UTF32CodeUnitOffsetFromLineStart":
        if col_units > len(line_text):
            return None
        return line_starts[line_0] + len(line_text[:col_units].encode("utf-8"))

    return None


def convert_scip_range_to_bytes(
    raw: bytes,
    scip_range: list[int],
    position_encoding: str,
) -> tuple[int, int] | None:
    """Convert SCIP 0-based [startL, startC, endC] or [sL, sC, eL, eC] to [b0, b1) bytes."""
    if position_encoding not in SUPPORTED_ENCODINGS:
        return None
    if len(scip_range) == 3:
        s_l, s_c, e_c = scip_range
        e_l = s_l
    elif len(scip_range) == 4:
        s_l, s_c, e_l, e_c = scip_range
    else:
        return None
    if s_l < 0 or e_l < s_l or (e_l == s_l and e_c < s_c):
        return None

    lines = _split_lines_keepends(raw)
    starts: list[int] = []
    acc = 0
    for ln in lines:
        starts.append(acc)
        acc += len(ln)

    b0 = _line_col_to_byte_offset(raw, starts, lines, s_l, s_c, position_encoding)
    b1 = _line_col_to_byte_offset(raw, starts, lines, e_l, e_c, position_encoding)
    if b0 is None or b1 is None or b1 < b0 or b1 > len(raw):
        return None
    return (b0, b1)


def _is_safe_rel_path(rel_path: str) -> bool:
    if (
        not rel_path
        or rel_path.startswith(("/", "\\"))
        or "\x00" in rel_path
        or (len(rel_path) >= 2 and rel_path[1] == ":")
    ):
        return False
    norm = posixpath.normpath(rel_path.replace("\\", "/"))
    return norm not in ("", ".", "..") and not norm.startswith("../")


def _is_local_symbol(symbol_id: str) -> bool:
    return symbol_id.startswith("local ")


def _is_external_symbol(symbol_id: str) -> bool:
    return not _is_local_symbol(symbol_id) and symbol_id.startswith(
        ("scip-typescript npm ", "scip-python pypi ", "npm ", "pypi ")
    )


def _role_kind(symbol_roles: int, syntax_kind: str | None) -> str:
    if symbol_roles & ROLE_DEFINITION:
        return "definition"
    if symbol_roles & ROLE_IMPORT:
        return "import"
    if symbol_roles & ROLE_WRITE:
        return "write"
    if syntax_kind == "call":
        return "call"
    if symbol_roles & ROLE_READ:
        return "read"
    return "reference"


def import_scip_artifact(
    *,
    scip_path: Path,
    workspace_root: Path,
    file_hashes: dict[str, str],
    read_source_bytes: Any,
    static_refs_by_span: dict[tuple[str, int], tuple[str, str | None]],
    static_symbol_keys: dict[str, str],
) -> ScipImportResult:
    """Validate, convert, and align an explicitly supplied local SCIP JSON artifact."""
    if not scip_path.is_file():
        return ScipImportResult(
            provider_state="unavailable",
            provider_version="unknown",
            artifact_sha256=None,
            reasons=("scip_artifact_missing",),
        )
    try:
        st = scip_path.stat()
        if st.st_size > MAX_SCIP_ARTIFACT_BYTES:
            return ScipImportResult(
                provider_state="invalid",
                provider_version="unknown",
                artifact_sha256=None,
                reasons=("scip_artifact_too_large",),
            )
        raw_artifact = scip_path.read_bytes()
    except OSError:
        return ScipImportResult(
            provider_state="unavailable",
            provider_version="unknown",
            artifact_sha256=None,
            reasons=("scip_artifact_unreadable",),
        )

    art_sha = sha256_bytes(raw_artifact)
    try:
        payload = json.loads(raw_artifact.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return ScipImportResult(
            provider_state="invalid",
            provider_version="unknown",
            artifact_sha256=art_sha,
            reasons=("scip_malformed_json",),
        )
    if not isinstance(payload, dict) or not isinstance(payload.get("documents"), list):
        return ScipImportResult(
            provider_state="invalid",
            provider_version="unknown",
            artifact_sha256=art_sha,
            reasons=("scip_schema_invalid",),
        )

    raw_meta = payload.get("metadata")
    meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    raw_tool = meta.get("tool_info")
    tool_info: dict[str, Any] = raw_tool if isinstance(raw_tool, dict) else {}
    provider_ver = (
        f"{tool_info.get('name', 'scip')}@{tool_info.get('version', 'unknown')}"
    )

    # Optional companion manifest `<artifact>.manifest.json` supplying expected source SHA-256s
    companion_hashes: dict[str, str] = {}
    companion_path = scip_path.with_name(scip_path.name + ".manifest.json")
    if companion_path.is_file():
        try:
            comp = json.loads(companion_path.read_text(encoding="utf-8"))
            if isinstance(comp, dict):
                proj_root = comp.get("workspace_root")
                if proj_root and Path(str(proj_root)).resolve() != workspace_root.resolve():
                    return ScipImportResult(
                        provider_state="invalid",
                        provider_version=provider_ver,
                        artifact_sha256=art_sha,
                        reasons=("scip_workspace_root_mismatch",),
                    )
                fh_map = comp.get("file_hashes")
                if isinstance(fh_map, dict):
                    companion_hashes = {str(k): str(v) for k, v in fh_map.items()}
        except (OSError, json.JSONDecodeError):
            return ScipImportResult(
                provider_state="invalid",
                provider_version=provider_ver,
                artifact_sha256=art_sha,
                reasons=("scip_companion_manifest_invalid",),
            )

    rows: list[tuple[Any, ...]] = []
    verified_docs = 0
    unverified_docs = 0
    stale_docs = 0
    rejected_docs = 0
    rejected_ranges = 0
    conflicts = 0
    ext_syms = 0
    reasons: list[str] = []

    for doc in payload["documents"]:
        if not isinstance(doc, dict):
            rejected_docs += 1
            continue
        rel = str(doc.get("relative_path", ""))
        if not _is_safe_rel_path(rel):
            rejected_docs += 1
            reasons.append("rejected_outside_or_unsafe_path")
            continue
        norm_rel = posixpath.normpath(rel.replace("\\", "/"))
        if norm_rel not in file_hashes:
            rejected_docs += 1
            continue

        pos_enc = str(doc.get("position_encoding", "UTF8CodeUnitOffsetFromLineStart"))
        if pos_enc not in SUPPORTED_ENCODINGS:
            rejected_docs += 1
            reasons.append(f"unsupported_position_encoding:{pos_enc}")
            continue

        declared_sha = doc.get("source_sha256") or companion_hashes.get(norm_rel)
        live_sha = file_hashes[norm_rel]
        if declared_sha is not None:
            if str(declared_sha) != live_sha:
                stale_docs += 1
                reasons.append(f"stale_source_hash:{norm_rel}")
                continue
            verified_docs += 1
        else:
            unverified_docs += 1

        try:
            raw_bytes: bytes = read_source_bytes(norm_rel)
        except Exception:
            rejected_docs += 1
            continue

        # Map document definitions so local symbols stay strictly document-scoped
        doc_defs: dict[str, str] = {}
        for occ in doc.get("occurrences", []):
            if not isinstance(occ, dict):
                continue
            roles = int(occ.get("symbol_roles", 0))
            sym_id = str(occ.get("symbol", ""))
            if not sym_id or not (roles & ROLE_DEFINITION):
                continue
            rng = occ.get("range")
            if not isinstance(rng, list):
                continue
            bspan = convert_scip_range_to_bytes(raw_bytes, [int(x) for x in rng], pos_enc)
            if bspan is None:
                continue
            if _is_local_symbol(sym_id):
                doc_defs[f"{norm_rel}::{sym_id}"] = f"local:{norm_rel}:{sym_id}"

        for occ in doc.get("occurrences", []):
            if not isinstance(occ, dict):
                continue
            sym_id = str(occ.get("symbol", ""))
            rng = occ.get("range")
            if not sym_id or not isinstance(rng, list):
                rejected_ranges += 1
                continue
            try:
                rng_ints = [int(x) for x in rng]
            except (TypeError, ValueError):
                rejected_ranges += 1
                continue
            bspan = convert_scip_range_to_bytes(raw_bytes, rng_ints, pos_enc)
            if bspan is None:
                rejected_ranges += 1
                continue
            b0, b1 = bspan
            exp_tok = occ.get("expected_token")
            if exp_tok is not None and raw_bytes[b0:b1].decode("utf-8", "replace") != str(exp_tok):
                rejected_ranges += 1
                continue

            roles = int(occ.get("symbol_roles", 0))
            syn_kind = str(occ.get("syntax_kind")) if occ.get("syntax_kind") else None
            kind = _role_kind(roles, syn_kind)
            is_local = _is_local_symbol(sym_id)
            is_ext = _is_external_symbol(sym_id)
            if is_ext:
                ext_syms += 1

            scoped_sym = f"{norm_rel}::{sym_id}" if is_local else sym_id
            prov_target = str(occ["target_symbol"]) if occ.get("target_symbol") else scoped_sym

            status = "ADMITTED"
            detail: dict[str, Any] = {
                "position_encoding": pos_enc,
                "hash_verified": declared_sha is not None,
                "is_local": is_local,
                "is_external": is_ext,
                "artifact_sha256": art_sha,
            }
            ref_key = f"scip:{norm_rel}:{b0}"
            static_hit = static_refs_by_span.get((norm_rel, b0))
            if static_hit is not None:
                s_ref_key, s_target = static_hit
                ref_key = s_ref_key
                if (
                    s_target is not None
                    and not is_ext
                    and prov_target in static_symbol_keys
                    and static_symbol_keys[prov_target] != s_target
                ):
                    status = "CONFLICT"
                    conflicts += 1
                    detail["static_target"] = s_target
                    detail["provider_target"] = static_symbol_keys[prov_target]
                    detail["provider_symbol_id"] = prov_target
                    detail["resolution_policy"] = "abstain_preserve_static"
                elif s_target is not None and is_ext:
                    # External symbol must never be matched to a local workspace file
                    status = "CONFLICT"
                    conflicts += 1
                    detail["static_target"] = s_target
                    detail["provider_external"] = prov_target
                    detail["resolution_policy"] = "abstain_external_collision"
            elif kind == "definition" and is_local:
                detail["local_scope"] = doc_defs.get(scoped_sym, scoped_sym)

            rows.append(
                (
                    norm_rel,
                    live_sha,
                    provider_ver,
                    ref_key,
                    scoped_sym,
                    kind,
                    b0,
                    b1,
                    prov_target if kind != "definition" else None,
                    status,
                    f"scip:{provider_ver}",
                    json.dumps(detail, sort_keys=True),
                )
            )

    p_state = "stale" if stale_docs > 0 and not rows else "active"
    if rejected_docs > 0 and not rows and stale_docs == 0:
        p_state = "invalid"
    return ScipImportResult(
        provider_state=p_state,
        provider_version=provider_ver,
        artifact_sha256=art_sha,
        admitted_records=len(rows),
        verified_hash_docs=verified_docs,
        unverified_hash_docs=unverified_docs,
        stale_docs=stale_docs,
        rejected_docs=rejected_docs,
        rejected_ranges=rejected_ranges,
        conflicts_count=conflicts,
        external_symbols=ext_syms,
        reasons=tuple(dict.fromkeys(reasons)),
        rows_to_store=tuple(rows),
        stats={
            "admitted": len(rows),
            "verified_hash_docs": verified_docs,
            "unverified_hash_docs": unverified_docs,
            "stale_docs": stale_docs,
            "rejected_docs": rejected_docs,
            "rejected_ranges": rejected_ranges,
            "conflicts": conflicts,
            "external_symbols": ext_syms,
        },
    )


def persist_scip_evidence(conn: sqlite3.Connection, result: ScipImportResult) -> None:
    """Replace scip_evidence rows atomically inside the caller's write transaction."""
    conn.execute("DELETE FROM scip_evidence")
    if result.rows_to_store:
        conn.executemany(
            "INSERT INTO scip_evidence(file_path, source_sha256, provider_version, ref_key, "
            "symbol_id, kind, byte_start, byte_end, target_symbol_id, status, provenance, "
            "detail_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            list(result.rows_to_store),
        )


_AUTO_SCIP_CANDIDATES: tuple[str, ...] = (
    "index.scip.json",
    ".ontograph/scip.json",
    ".scip/index.scip.json",
)


def discover_local_scip_artifact(workspace_root: Path) -> Path | None:
    import stat

    root_resolved = workspace_root.resolve()
    for rel in _AUTO_SCIP_CANDIDATES:
        cand = root_resolved / rel
        try:
            lst = cand.lstat()
        except OSError:
            continue
        if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
            continue
        if lst.st_size <= 0 or lst.st_size > MAX_SCIP_ARTIFACT_BYTES:
            continue
        try:
            if not cand.resolve().is_relative_to(root_resolved):
                continue
        except OSError:
            continue
        return cand
    return None
