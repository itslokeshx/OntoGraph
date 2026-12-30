"""Phase I shared, bounded, workspace/session-isolated session intelligence ledger.

Extends the existing `<cache_dir>/terminal_recovery.sqlite` WAL database (avoiding
multiple overlapping SQLite databases) with zero heavy transitive imports (`mcp`,
`numpy`, `scipy`, `tree-sitter`, `torch` are never imported here).

Tracks canonical evidence identity across surfaces while explicitly distinguishing:
  - retrieved -> serialized -> delivered_to_host -> confirmed_model_visible
  - representation kind (complete_original vs partial/folded/compacted/redacted/stale/
    provisional/omitted/summary)
  - lifecycle/compaction epochs and trusted host visibility signals
  - session-aware terminal diagnostic deltas (never skipping command execution)
  - honest observed-only session accounting (zero double counting)
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import stat
import threading
import time
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ontograph.workspace import WorkspaceJail, ensure_private_dir

DeliveryState = Literal[
    "retrieved",
    "serialized",
    "delivered_to_host",
    "confirmed_model_visible",
    "visibility_dropped",
    "invalidated",
]

RepresentationKind = Literal[
    "complete_original",
    "partial",
    "folded",
    "compacted",
    "redacted",
    "stale",
    "provisional",
    "omitted",
    "summary",
]

DEFAULT_LEDGER_TTL_S = 3_600.0
MAX_SOURCE_RECORDS = 512
MAX_TERMINAL_RECORDS = 128
MAX_SESSION_EPOCHS = 64
MAX_LEDGER_DISK_BYTES = 16 * 1024 * 1024
MAX_HOT_CACHE_ENTRIES = 128
MAX_LINE_HASHES_PER_SPAN = 600
MAX_DIAG_FINGERPRINTS = 64
MIN_DEDUP_OVERLAP_LINES = 10
MIN_DEDUP_SAVED_BYTES = 256

_SAFE_SID_RE = re.compile(r"^[A-Za-z0-9_.:-]{4,128}$")
_UNTRUSTED_SID_TOKENS: frozenset[str] = frozenset(
    {"none", "null", "default", "anonymous", "anon", "unknown", "global", "shared", "all", "root"}
)
_OMISSION_MARKERS: tuple[str, ...] = (
    "... [docstring ",
    "... [comment ",
    "... [comments ",
    "... [imports ",
    "... [omitted ",
    "... [truncated",
    "... doc L",
    "... folded L",
    "[REDACTED",
)
_NON_COMPLETE_FLAGS: frozenset[str] = frozenset(
    {"PARTIAL", "FOLDED", "COMPACTED", "REDACTED", "STALE", "PROVISIONAL_UNINDEXED"}
)
_MD_SPAN_HDR_RE = re.compile(
    r"^#{1,3}\s+(?:(?:#\d+\s+)|(?:[^\s`]+\s+\([^)]*\)\s+))?"
    r"([^\s:\[\]`]+):(\d{1,7})-(\d{1,7})[^\n\[]*(?:\[([^\]]+)\])?[^\n]*$"
)
_LINE_NUM_PREFIX_RE = re.compile(r"^\s*(\d+)(?::[0-9a-f]{3})?\|\s?(.*)$")
_SECRET_BASENAME_RE = re.compile(
    r"(?i)(?:^\.env(?:\..+)?$|id_rsa|id_ed25519|\.pem$|\.key$|\.p12$|\.pfx$|"
    r"credentials\.json|secrets?\.(?:json|ya?ml|toml|env)|\.npmrc$|\.pypirc$|\.netrc$)"
)


def _sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8", "replace") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def line_fingerprint(line: str) -> str:
    """Compact 8-hex-char content hash of one source line (never stores raw source)."""
    norm = line.rstrip("\r\n")
    return hashlib.blake2b(norm.encode("utf-8", "replace"), digest_size=4).hexdigest()


def hash_lines(lines: Sequence[str]) -> list[str]:
    return [line_fingerprint(ln) for ln in lines[:MAX_LINE_HASHES_PER_SPAN]]


def is_secret_path_light(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").strip("/")
    if not norm:
        return True
    parts = norm.split("/")
    if any(p in ("..", "") for p in parts):
        return True
    return bool(_SECRET_BASENAME_RE.search(parts[-1]))


@dataclass(frozen=True)
class SessionIdentity:
    """Unified, authorization-bound session identity contract (I.2)."""

    workspace_id: str
    host_app: str
    host_session_id_hash: str
    principal_id: str
    install_id: str
    trusted_source: bool
    scope_key: str
    can_share_cross_surface: bool
    rejection_reason: str | None = None


def resolve_session_identity(
    *,
    workspace_id: str,
    host_app: str = "generic",
    host_session_id: str = "",
    principal_id: str | None = None,
    install_id: str = "local",
    trusted_source: bool = False,
) -> SessionIdentity:
    """Validate and bind session identity to workspace + principal + trusted host channel.

    Never trusts arbitrary session IDs from prompts, output, repo text, or untrusted
    metadata. When a trusted host session cannot be established, cross-surface sharing
    is disabled and an isolated scope key is returned.
    """
    ws = str(workspace_id or "").strip()
    app = re.sub(r"[^a-z0-9_.-]", "", str(host_app or "generic").strip().lower())[:32] or "generic"
    prin = str(principal_id or "local").strip()[:64] or "local"
    inst = str(install_id or "local").strip()[:48] or "local"
    raw_sid = str(host_session_id or "").strip()

    if not ws:
        iso = f"iso_{_sha256_hex(f'no_ws|{app}|{prin}|{time.monotonic_ns()}')[:24]}"
        return SessionIdentity(
            workspace_id="",
            host_app=app,
            host_session_id_hash="",
            principal_id=prin,
            install_id=inst,
            trusted_source=False,
            scope_key=iso,
            can_share_cross_surface=False,
            rejection_reason="missing_workspace_id",
        )

    if not trusted_source:
        iso = f"iso_{_sha256_hex(f'{ws}|{app}|{prin}|untrusted|{raw_sid}')[:24]}"
        return SessionIdentity(
            workspace_id=ws,
            host_app=app,
            host_session_id_hash="",
            principal_id=prin,
            install_id=inst,
            trusted_source=False,
            scope_key=iso,
            can_share_cross_surface=False,
            rejection_reason="untrusted_session_source",
        )

    if (
        not raw_sid
        or not _SAFE_SID_RE.fullmatch(raw_sid)
        or ".." in raw_sid
        or raw_sid.lower() in _UNTRUSTED_SID_TOKENS
    ):
        iso = f"iso_{_sha256_hex(f'{ws}|{app}|{prin}|invalid|{time.monotonic_ns()}')[:24]}"
        return SessionIdentity(
            workspace_id=ws,
            host_app=app,
            host_session_id_hash="",
            principal_id=prin,
            install_id=inst,
            trusted_source=False,
            scope_key=iso,
            can_share_cross_surface=False,
            rejection_reason="invalid_or_missing_session_id",
        )

    sid_hash = _sha256_hex(raw_sid)[:24]
    scope_key = _sha256_hex(f"v1|{ws}|{app}|{prin}|{sid_hash}|{inst}")[:32]
    return SessionIdentity(
        workspace_id=ws,
        host_app=app,
        host_session_id_hash=sid_hash,
        principal_id=prin,
        install_id=inst,
        trusted_source=True,
        scope_key=scope_key,
        can_share_cross_surface=True,
        rejection_reason=None,
    )


def merge_intervals(intervals: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    clean = sorted((int(s), int(e)) for s, e in intervals if int(s) >= 1 and int(e) >= int(s))
    if not clean:
        return []
    merged: list[tuple[int, int]] = [clean[0]]
    for s, e in clean[1:]:
        ps, pe = merged[-1]
        if s <= pe + 1:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged


def subtract_intervals(
    req_start: int, req_end: int, covered: Sequence[tuple[int, int]]
) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Return `(uncovered_ranges, overlapped_ranges)` for closed `[req_start, req_end]`."""
    rs, re_ = int(req_start), int(req_end)
    if rs < 1 or re_ < rs:
        return [], []
    cov = merge_intervals(covered)
    uncovered: list[tuple[int, int]] = []
    overlapped: list[tuple[int, int]] = []
    cur = rs
    for cs, ce in cov:
        if ce < cur:
            continue
        if cs > re_:
            break
        ov_s = max(cur, cs)
        ov_e = min(re_, ce)
        if ov_s > cur:
            uncovered.append((cur, ov_s - 1))
        overlapped.append((ov_s, ov_e))
        cur = ov_e + 1
        if cur > re_:
            break
    if cur <= re_:
        uncovered.append((cur, re_))
    return uncovered, overlapped


def current_git_head(workspace_root: Path) -> str:
    """Fast O(1) `.git/HEAD` resolution without spawning git (detects branch switches)."""
    try:
        git_p = workspace_root / ".git"
        if git_p.is_file():
            txt = git_p.read_text(encoding="utf-8", errors="ignore").strip()
            if txt.startswith("gitdir:"):
                gd = Path(txt[7:].strip())
                git_p = gd if gd.is_absolute() else (workspace_root / gd)
        head_f = git_p / "HEAD"
        if not head_f.is_file():
            return ""
        raw = head_f.read_text(encoding="utf-8", errors="ignore").strip()
        if raw.startswith("ref:"):
            ref_rel = raw[4:].strip()
            ref_f = git_p / ref_rel
            if ref_f.is_file():
                commit = ref_f.read_text(encoding="utf-8", errors="ignore").strip()[:16]
                return f"{ref_rel}:{commit}"
            return ref_rel[:64]
        return raw[:16]
    except OSError:
        return ""


def verify_file_freshness(
    workspace_root: Path, rel_path: str, *, max_bytes: int = 2 * 1024 * 1024
) -> tuple[bool, str, list[str]]:
    """Single-file jail-enforced freshness & content verification (`O_NOFOLLOW`, `<0.2ms`).

    Returns `(ok, sha256_hex, lines)`. Never scans or hashes the whole repository.
    """
    if not rel_path or is_secret_path_light(rel_path):
        return False, "", []
    try:
        jail = WorkspaceJail(workspace_root)
        norm = rel_path.replace("\\", "/").lstrip("/")
        if norm.startswith("./"):
            norm = norm[2:]
        abs_p = (jail.root / norm)
        if not jail.contains_real_path(abs_p):
            return False, "", []
        lst = os.lstat(abs_p)
        if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
            return False, "", []
        if lst.st_size > max_bytes:
            return False, "", []
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(abs_p, flags)
        try:
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode) or fst.st_size > max_bytes:
                return False, "", []
            chunks: list[bytes] = []
            tot = 0
            while tot < max_bytes:
                b = os.read(fd, 65_536)
                if not b:
                    break
                chunks.append(b)
                tot += len(b)
            raw = b"".join(chunks)
        finally:
            os.close(fd)
        if b"\x00" in raw[:4096]:
            return False, "", []
        sha = hashlib.sha256(raw).hexdigest()
        lines = raw.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if lines and lines[-1] == "":
            lines = lines[:-1]
        return True, sha, lines
    except Exception:
        return False, "", []


def normalize_command_key(argv: Sequence[str] | str, *, cwd: str = "") -> str:
    """Stable command identity for session-scoped terminal diagnostic comparison (I.8, P.2.8).

    Includes normalized working directory and preserves filter/target arguments so
    distinct test filters, subpackages, or targets never share a diagnostic identity.
    """
    if isinstance(argv, str):
        toks = argv.strip().split()
    else:
        toks = [str(a).strip() for a in argv if str(a).strip()]
    idx = 0
    env_vars: list[str] = []
    while idx < len(toks):
        t = toks[idx]
        if t == "env":
            idx += 1
            continue
        if "=" in t and not t.startswith("-") and t.split("=", 1)[0].isidentifier():
            k = t.split("=", 1)[0]
            # Preserve meaningful behavioral env vars while omitting volatile/secret-like ones.
            if not any(s in k.upper() for s in ("TOKEN", "SECRET", "KEY", "PASS", "AUTH")):
                env_vars.append(t[:64])
            idx += 1
            continue
        break
    core = toks[idx:]
    if not core:
        return ""
    exe = Path(core[0]).name.lower()
    cwd_tag = f"cwd={cwd.replace(chr(92), '/').rstrip('/')[:160]}" if cwd else "cwd=."
    norm_args = [cwd_tag, *sorted(env_vars)[:4], exe]
    skip_next = False
    for arg in core[1:64]:
        if skip_next:
            skip_next = False
            continue
        low = arg.lower()
        if low in ("--max-bytes", "--timeout", "--seed", "--junitxml"):
            skip_next = True
            continue
        if low.startswith(("--max-bytes=", "--timeout=", "--seed=", "--junitxml=")):
            continue
        norm_args.append(arg[:120])
    return _sha256_hex(" ".join(norm_args))[:24]


def _normalize_rel_path(workspace_root: Path, raw_path: str) -> str | None:
    if not raw_path or "\x00" in raw_path:
        return None
    try:
        jail = WorkspaceJail(workspace_root)
        p = Path(raw_path)
        if p.is_absolute():
            rp = Path(os.path.realpath(p))
            rel = rp.relative_to(jail.root).as_posix()
        else:
            norm = raw_path.replace("\\", "/").lstrip("/")
            if norm.startswith("./"):
                norm = norm[2:]
            cand = jail.root / norm
            rp = Path(os.path.realpath(cand))
            rel = rp.relative_to(jail.root).as_posix()
        if not rel or rel.startswith("..") or is_secret_path_light(rel):
            return None
        return rel
    except Exception:
        return None


def extract_verified_mcp_spans(
    markdown_text: str, workspace_root: Path
) -> list[dict[str, Any]]:
    """Parse OntoGraph Markdown spans and verify line-by-line against real disk files.

    Prevents prompt-injection spoofing and guarantees only exact, unredacted, complete
    source lines are recorded as `complete_original`.
    """
    if not markdown_text or "```" not in markdown_text:
        return []
    lines = markdown_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[dict[str, Any]] = []
    file_cache: dict[str, tuple[bool, str, list[str]]] = {}
    i = 0
    n = len(lines)
    while i < n:
        m = _MD_SPAN_HDR_RE.match(lines[i])
        if not m:
            i += 1
            continue
        raw_p, ls_s, le_s, flags_s = m.group(1), m.group(2), m.group(3), m.group(4) or ""
        ls, le = int(ls_s), int(le_s)
        flags = {f.strip().upper() for f in flags_s.split(",") if f.strip()}
        j = i + 1
        while j < n and not lines[j].strip():
            j += 1
        if j >= n or not lines[j].lstrip().startswith("```"):
            i += 1
            continue
        fence_line = lines[j].lstrip()
        fence_len = len(fence_line) - len(fence_line.lstrip("`"))
        k = j + 1
        code_lines: list[str] = []
        while k < n:
            st = lines[k].lstrip()
            if st.startswith("`" * fence_len) and st.strip("`").strip() == "":
                break
            code_lines.append(lines[k])
            k += 1
        i = k + 1
        if not code_lines or le < ls or (le - ls + 1) > MAX_LINE_HASHES_PER_SPAN:
            continue
        rel = _normalize_rel_path(workspace_root, raw_p)
        if not rel:
            continue
        has_non_complete = bool(flags & _NON_COMPLETE_FLAGS)
        block_txt = "\n".join(code_lines)
        has_omission = any(mk in block_txt for mk in _OMISSION_MARKERS)

        # Strip optional `12| ` or `12:abc| ` line prefixes when all lines match ls..le.
        unnumbered: list[str] = []
        numbered_ok = True
        for idx, cl in enumerate(code_lines):
            ml = _LINE_NUM_PREFIX_RE.match(cl)
            if ml and int(ml.group(1)) == ls + idx:
                unnumbered.append(ml.group(2))
            else:
                numbered_ok = False
                break
        cand_lines = unnumbered if numbered_ok else code_lines

        repr_kind: RepresentationKind = "complete_original"
        if "REDACTED" in flags or "[REDACTED" in block_txt:
            repr_kind = "redacted"
        elif "STALE" in flags:
            repr_kind = "stale"
        elif "PROVISIONAL_UNINDEXED" in flags:
            repr_kind = "provisional"
        elif "FOLDED" in flags:
            repr_kind = "folded"
        elif "COMPACTED" in flags:
            repr_kind = "compacted"
        elif "PARTIAL" in flags or has_omission or has_non_complete:
            repr_kind = "partial"

        if rel not in file_cache:
            file_cache[rel] = verify_file_freshness(workspace_root, rel)
        ok_f, fsha, disk_lines = file_cache[rel]
        if not ok_f or not fsha:
            continue
        exact_disk_match = (
            repr_kind == "complete_original"
            and len(cand_lines) == (le - ls + 1)
            and le <= len(disk_lines)
            and disk_lines[ls - 1 : le] == cand_lines
        )
        if not exact_disk_match and repr_kind == "complete_original":
            repr_kind = "partial"
        out.append(
            {
                "rel_path": rel,
                "sha256": fsha,
                "line_start": ls,
                "line_end": le,
                "lines": cand_lines,
                "repr_kind": repr_kind,
                "complete": exact_disk_match,
                "redacted": repr_kind == "redacted" or "[REDACTED" in block_txt,
            }
        )
    return out


class SharedSessionLedger:
    """Shared bounded SQLite session ledger reusing `terminal_recovery.sqlite` (I.3)."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        ttl_s: float = DEFAULT_LEDGER_TTL_S,
        max_source_records: int = MAX_SOURCE_RECORDS,
        max_terminal_records: int = MAX_TERMINAL_RECORDS,
        max_disk_bytes: int = MAX_LEDGER_DISK_BYTES,
    ) -> None:
        self._dir = cache_dir
        self._db = cache_dir / "terminal_recovery.sqlite"
        self._ttl_s = max(0.05, float(ttl_s))
        self._max_src = max(16, int(max_source_records))
        self._max_term = max(8, int(max_terminal_records))
        self._max_disk_b = max(65_536, int(max_disk_bytes))
        self._lock = threading.Lock()
        self._hot_epochs: OrderedDict[str, tuple[int, float]] = OrderedDict()

    @property
    def db_path(self) -> Path:
        return self._db

    def _reset(self) -> None:
        for suf in ("", "-wal", "-shm"):
            p = Path(str(self._db) + suf)
            with contextlib.suppress(OSError):
                if p.exists():
                    p.unlink()
        self._hot_epochs.clear()

    def _connect(self) -> sqlite3.Connection:
        ensure_private_dir(self._dir)
        for attempt in range(2):
            try:
                conn = sqlite3.connect(str(self._db), timeout=2.0)
                with contextlib.suppress(OSError):
                    os.chmod(self._db, 0o600)
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS session_epochs ("
                    "scope_key TEXT PRIMARY KEY, ws_id TEXT NOT NULL, host_app TEXT NOT NULL,"
                    "sh TEXT NOT NULL, principal TEXT NOT NULL, epoch INTEGER NOT NULL DEFAULT 1,"
                    "visible_ids TEXT NOT NULL DEFAULT '[]', vis_cap INTEGER NOT NULL DEFAULT 0,"
                    "recently_edited TEXT NOT NULL DEFAULT '{}',"
                    "updated_at REAL NOT NULL, expires_at REAL NOT NULL)"
                )
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS source_deliveries ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, scope_key TEXT NOT NULL,"
                    "ws_id TEXT NOT NULL, epoch INTEGER NOT NULL, rel_path TEXT NOT NULL,"
                    "content_sha256 TEXT NOT NULL, snap_gen INTEGER NOT NULL DEFAULT 0,"
                    "git_head TEXT NOT NULL DEFAULT '', line_start INTEGER NOT NULL,"
                    "line_end INTEGER NOT NULL, line_hashes TEXT NOT NULL,"
                    "repr_kind TEXT NOT NULL, complete INTEGER NOT NULL,"
                    "redacted INTEGER NOT NULL, delivery_state TEXT NOT NULL,"
                    "surface TEXT NOT NULL, host_call_id TEXT NOT NULL DEFAULT '',"
                    "created_at REAL NOT NULL, expires_at REAL NOT NULL)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_src_del_scope_path "
                    "ON source_deliveries(scope_key, rel_path, epoch)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_src_del_ws_path "
                    "ON source_deliveries(ws_id, rel_path)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_src_del_exp "
                    "ON source_deliveries(expires_at)"
                )
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS summary_deliveries ("
                    "scope_key TEXT NOT NULL, ws_id TEXT NOT NULL, epoch INTEGER NOT NULL,"
                    "kind TEXT NOT NULL, snap_gen INTEGER NOT NULL, git_head TEXT NOT NULL,"
                    "content_sha256 TEXT NOT NULL, host_call_id TEXT NOT NULL DEFAULT '',"
                    "delivery_state TEXT NOT NULL, bytes_count INTEGER NOT NULL DEFAULT 0,"
                    "updated_at REAL NOT NULL, expires_at REAL NOT NULL,"
                    "PRIMARY KEY(scope_key, kind))"
                )
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS terminal_history ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, scope_key TEXT NOT NULL,"
                    "ws_id TEXT NOT NULL, cmd_key TEXT NOT NULL, exit_code INTEGER NOT NULL,"
                    "fmt TEXT NOT NULL, diag_json TEXT NOT NULL, summary_line TEXT NOT NULL,"
                    "recovery_handle TEXT, created_at REAL NOT NULL, expires_at REAL NOT NULL)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_term_hist_key "
                    "ON terminal_history(scope_key, cmd_key, created_at DESC)"
                )
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS session_metrics ("
                    "scope_key TEXT PRIMARY KEY, ws_id TEXT NOT NULL,"
                    "retrieved_bytes INTEGER NOT NULL DEFAULT 0,"
                    "serialized_bytes INTEGER NOT NULL DEFAULT 0,"
                    "model_visible_bytes INTEGER NOT NULL DEFAULT 0,"
                    "repeated_source_bytes INTEGER NOT NULL DEFAULT 0,"
                    "novel_source_bytes INTEGER NOT NULL DEFAULT 0,"
                    "compression_in_bytes INTEGER NOT NULL DEFAULT 0,"
                    "compression_out_bytes INTEGER NOT NULL DEFAULT 0,"
                    "recovery_bytes INTEGER NOT NULL DEFAULT 0,"
                    "dedup_saved_bytes INTEGER NOT NULL DEFAULT 0,"
                    "masking_saved_bytes INTEGER NOT NULL DEFAULT 0,"
                    "source_deliveries INTEGER NOT NULL DEFAULT 0,"
                    "repeated_requests INTEGER NOT NULL DEFAULT 0,"
                    "command_executions INTEGER NOT NULL DEFAULT 0,"
                    "dedup_events INTEGER NOT NULL DEFAULT 0,"
                    "ledger_overhead_ms REAL NOT NULL DEFAULT 0.0,"
                    "direct_mcp_calls INTEGER NOT NULL DEFAULT 0,"
                    "indirect_mcp_calls INTEGER NOT NULL DEFAULT 0,"
                    "native_read_calls INTEGER NOT NULL DEFAULT 0,"
                    "native_terminal_calls INTEGER NOT NULL DEFAULT 0,"
                    "hook_calls INTEGER NOT NULL DEFAULT 0,"
                    "cli_fallback_calls INTEGER NOT NULL DEFAULT 0,"
                    "updated_at REAL NOT NULL, expires_at REAL NOT NULL)"
                )
                existing_mcols = {
                    str(r[1])
                    for r in conn.execute("PRAGMA table_info(session_metrics)").fetchall()
                }
                for mcol in (
                    "direct_mcp_calls",
                    "indirect_mcp_calls",
                    "native_read_calls",
                    "native_terminal_calls",
                    "hook_calls",
                    "cli_fallback_calls",
                ):
                    if mcol not in existing_mcols:
                        conn.execute(
                            f"ALTER TABLE session_metrics ADD COLUMN {mcol} "
                            "INTEGER NOT NULL DEFAULT 0"
                        )
                conn.commit()
                return conn
            except sqlite3.DatabaseError:
                if attempt == 0:
                    self._reset()
                    continue
                raise
        raise sqlite3.DatabaseError("Cannot open session ledger DB")

    def disk_usage_bytes(self) -> int:
        tot = 0
        for suf in ("", "-wal", "-shm"):
            p = Path(str(self._db) + suf)
            with contextlib.suppress(OSError):
                if p.exists():
                    tot += p.stat().st_size
        return tot

    def _evict_locked(self, conn: sqlite3.Connection, now: float) -> None:
        conn.execute("DELETE FROM source_deliveries WHERE expires_at <= ?", (now,))
        conn.execute("DELETE FROM summary_deliveries WHERE expires_at <= ?", (now,))
        conn.execute("DELETE FROM terminal_history WHERE expires_at <= ?", (now,))
        conn.execute("DELETE FROM session_epochs WHERE expires_at <= ?", (now,))
        conn.execute("DELETE FROM session_metrics WHERE expires_at <= ?", (now,))

        cnt_s = int(conn.execute("SELECT COUNT(*) FROM source_deliveries").fetchone()[0])
        if cnt_s > self._max_src:
            drop_n = cnt_s - self._max_src
            conn.execute(
                "DELETE FROM source_deliveries WHERE id IN "
                "(SELECT id FROM source_deliveries ORDER BY created_at ASC LIMIT ?)",
                (drop_n,),
            )
        cnt_t = int(conn.execute("SELECT COUNT(*) FROM terminal_history").fetchone()[0])
        if cnt_t > self._max_term:
            drop_t = cnt_t - self._max_term
            conn.execute(
                "DELETE FROM terminal_history WHERE id IN "
                "(SELECT id FROM terminal_history ORDER BY created_at ASC LIMIT ?)",
                (drop_t,),
            )
        cnt_e = int(conn.execute("SELECT COUNT(*) FROM session_epochs").fetchone()[0])
        if cnt_e > MAX_SESSION_EPOCHS:
            drop_e = cnt_e - MAX_SESSION_EPOCHS
            conn.execute(
                "DELETE FROM session_epochs WHERE scope_key IN "
                "(SELECT scope_key FROM session_epochs ORDER BY updated_at ASC LIMIT ?)",
                (drop_e,),
            )
        if self.disk_usage_bytes() > self._max_disk_b:
            conn.execute(
                "DELETE FROM source_deliveries WHERE id IN "
                "(SELECT id FROM source_deliveries ORDER BY created_at ASC LIMIT ?)",
                (max(16, self._max_src // 4),),
            )
            conn.execute(
                "DELETE FROM terminal_history WHERE id IN "
                "(SELECT id FROM terminal_history ORDER BY created_at ASC LIMIT ?)",
                (max(8, self._max_term // 4),),
            )
            conn.commit()
            with contextlib.suppress(sqlite3.DatabaseError):
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def _ensure_epoch_locked(
        self, conn: sqlite3.Connection, identity: SessionIdentity, now: float
    ) -> tuple[int, dict[str, float], bool]:
        row = conn.execute(
            "SELECT epoch, recently_edited, vis_cap, expires_at FROM session_epochs "
            "WHERE scope_key = ? AND ws_id = ?",
            (identity.scope_key, identity.workspace_id),
        ).fetchone()
        if row is not None and float(row[3]) > now:
            try:
                rec_ed = json.loads(str(row[1]))
                if not isinstance(rec_ed, dict):
                    rec_ed = {}
            except Exception:
                rec_ed = {}
            ep = int(row[0])
            self._cache_epoch(identity.scope_key, ep, now)
            return ep, {str(k): float(v) for k, v in rec_ed.items()}, bool(row[2])
        conn.execute(
            "INSERT OR REPLACE INTO session_epochs "
            "(scope_key, ws_id, host_app, sh, principal, epoch, visible_ids, vis_cap, "
            "recently_edited, updated_at, expires_at) VALUES (?,?,?,?,?,1,'[]',0,'{}',?,?)",
            (
                identity.scope_key,
                identity.workspace_id,
                identity.host_app,
                identity.host_session_id_hash,
                identity.principal_id,
                now,
                now + self._ttl_s,
            ),
        )
        self._cache_epoch(identity.scope_key, 1, now)
        return 1, {}, False

    def _cache_epoch(self, scope_key: str, epoch: int, now: float) -> None:
        self._hot_epochs[scope_key] = (epoch, now + min(30.0, self._ttl_s))
        self._hot_epochs.move_to_end(scope_key)
        while len(self._hot_epochs) > MAX_HOT_CACHE_ENTRIES:
            self._hot_epochs.popitem(last=False)

    def get_epoch(self, identity: SessionIdentity) -> int:
        now = time.time()
        with self._lock:
            cached = self._hot_epochs.get(identity.scope_key)
            if cached is not None and cached[1] > now:
                return cached[0]
            conn = self._connect()
            try:
                ep, _, _ = self._ensure_epoch_locked(conn, identity, now)
                conn.commit()
                return ep
            finally:
                conn.close()

    def advance_epoch(self, identity: SessionIdentity, *, reason: str = "compaction") -> int:
        """Invalidate session visibility on compaction/reset while preserving recovery handles."""
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                cur_ep, _, _ = self._ensure_epoch_locked(conn, identity, now)
                new_ep = cur_ep + 1
                conn.execute(
                    "UPDATE session_epochs SET epoch = ?, visible_ids = '[]', "
                    "updated_at = ?, expires_at = ? WHERE scope_key = ? AND ws_id = ?",
                    (new_ep, now, now + self._ttl_s, identity.scope_key, identity.workspace_id),
                )
                conn.execute(
                    "UPDATE source_deliveries SET delivery_state = 'visibility_dropped' "
                    "WHERE scope_key = ? AND ws_id = ? AND epoch < ?",
                    (identity.scope_key, identity.workspace_id, new_ep),
                )
                conn.execute(
                    "DELETE FROM summary_deliveries WHERE scope_key = ? AND ws_id = ?",
                    (identity.scope_key, identity.workspace_id),
                )
                self._evict_locked(conn, now)
                conn.commit()
                self._cache_epoch(identity.scope_key, new_ep, now)
                _ = reason
                return new_ep
            finally:
                conn.close()

    def on_session_fork(
        self, parent_identity: SessionIdentity, child_identity: SessionIdentity
    ) -> int:
        """Initialize a forked child session with clean visibility (never inherits parent state)."""
        _ = parent_identity
        return self.advance_epoch(child_identity, reason="fork")

    def sync_visible_call_ids(
        self, identity: SessionIdentity, retained_call_ids: Sequence[str]
    ) -> dict[str, int]:
        """Reconcile trusted host outgoing context with recorded deliveries (I.3 & I.7).

        Calls present in `retained_call_ids` upgrade to `confirmed_model_visible`.
        Previously visible calls missing from `retained_call_ids` transition to
        `visibility_dropped` so they can be cleanly redelivered after compaction/deletion.
        """
        if not identity.workspace_id:
            return {"confirmed": 0, "dropped": 0}
        now = time.time()
        kept = [str(cid)[:96] for cid in retained_call_ids if str(cid).strip()][:128]
        kept_set = set(kept)
        with self._lock:
            conn = self._connect()
            try:
                ep, _, _ = self._ensure_epoch_locked(conn, identity, now)
                conn.execute(
                    "UPDATE session_epochs SET visible_ids = ?, vis_cap = 1, "
                    "updated_at = ?, expires_at = ? WHERE scope_key = ? AND ws_id = ?",
                    (
                        json.dumps(kept, separators=(",", ":")),
                        now,
                        now + self._ttl_s,
                        identity.scope_key,
                        identity.workspace_id,
                    ),
                )
                rows = conn.execute(
                    "SELECT id, host_call_id, delivery_state FROM source_deliveries "
                    "WHERE scope_key = ? AND ws_id = ? AND epoch = ? AND host_call_id != ''",
                    (identity.scope_key, identity.workspace_id, ep),
                ).fetchall()
                confirmed = 0
                dropped = 0
                for rid, cid, st in rows:
                    if cid in kept_set:
                        if st != "confirmed_model_visible":
                            conn.execute(
                                "UPDATE source_deliveries SET delivery_state = ? WHERE id = ?",
                                ("confirmed_model_visible", int(rid)),
                            )
                            confirmed += 1
                    elif st in ("delivered_to_host", "confirmed_model_visible"):
                        conn.execute(
                            "UPDATE source_deliveries SET delivery_state = ? WHERE id = ?",
                            ("visibility_dropped", int(rid)),
                        )
                        dropped += 1
                conn.commit()
                return {"confirmed": confirmed, "dropped": dropped}
            finally:
                conn.close()

    def record_source_delivery(
        self,
        identity: SessionIdentity,
        *,
        rel_path: str,
        content_sha256: str,
        snapshot_gen: int,
        line_start: int,
        line_end: int,
        lines: Sequence[str],
        repr_kind: RepresentationKind,
        complete: bool,
        redacted: bool,
        delivery_state: DeliveryState,
        surface: str,
        host_call_id: str = "",
        git_head: str = "",
    ) -> int:
        """Record canonical source range identity + per-line hashes (zero raw code stored)."""
        if (
            not identity.workspace_id
            or not rel_path
            or is_secret_path_light(rel_path)
            or line_start < 1
            or line_end < line_start
        ):
            return 0
        now = time.time()
        lhashes = hash_lines(lines) if (complete and not redacted) else []
        eff_complete = 1 if (complete and not redacted and repr_kind == "complete_original") else 0
        with self._lock:
            conn = self._connect()
            try:
                ep, _, _ = self._ensure_epoch_locked(conn, identity, now)
                cur = conn.execute(
                    "INSERT INTO source_deliveries "
                    "(scope_key, ws_id, epoch, rel_path, content_sha256, snap_gen, git_head, "
                    "line_start, line_end, line_hashes, repr_kind, complete, redacted, "
                    "delivery_state, surface, host_call_id, created_at, expires_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        identity.scope_key,
                        identity.workspace_id,
                        ep,
                        rel_path.replace("\\", "/"),
                        str(content_sha256 or "")[:64],
                        int(snapshot_gen or 0),
                        str(git_head or "")[:64],
                        int(line_start),
                        int(line_end),
                        json.dumps(lhashes, separators=(",", ":")),
                        str(repr_kind),
                        eff_complete,
                        1 if redacted else 0,
                        str(delivery_state),
                        str(surface)[:32],
                        str(host_call_id or "")[:96],
                        now,
                        now + self._ttl_s,
                    ),
                )
                self._evict_locked(conn, now)
                conn.commit()
                return int(cur.lastrowid or 0)
            finally:
                conn.close()

    def invalidate_path(
        self,
        workspace_id: str,
        rel_path: str,
        *,
        identity: SessionIdentity | None = None,
        mark_recently_edited: bool = True,
    ) -> int:
        """Invalidate ONLY `rel_path` source records + graph summaries (keeps other files valid)."""
        if not workspace_id or not rel_path:
            return 0
        norm = rel_path.replace("\\", "/").lstrip("/")
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE source_deliveries SET delivery_state = 'invalidated' "
                    "WHERE ws_id = ? AND rel_path = ?",
                    (workspace_id, norm),
                )
                conn.execute(
                    "DELETE FROM summary_deliveries WHERE ws_id = ? "
                    "AND kind IN ('repo_map', 'architecture', 'dependency_edges')",
                    (workspace_id,),
                )
                if mark_recently_edited and identity is not None:
                    _ep, rec_ed, _vc = self._ensure_epoch_locked(conn, identity, now)
                    rec_ed[norm] = now + 300.0
                    # Keep bounded
                    if len(rec_ed) > 32:
                        oldest = sorted(rec_ed.items(), key=lambda kv: kv[1])[: len(rec_ed) - 32]
                        for ok_k, _ in oldest:
                            rec_ed.pop(ok_k, None)
                    conn.execute(
                        "UPDATE session_epochs SET recently_edited = ?, updated_at = ? "
                        "WHERE scope_key = ? AND ws_id = ?",
                        (
                            json.dumps(rec_ed, separators=(",", ":")),
                            now,
                            identity.scope_key,
                            identity.workspace_id,
                        ),
                    )
                conn.commit()
                return int(cur.rowcount or 0)
            finally:
                conn.close()

    def record_summary_delivery(
        self,
        identity: SessionIdentity,
        *,
        kind: str,
        snapshot_gen: int,
        git_head: str = "",
        content_sha256: str = "",
        host_call_id: str = "",
        delivery_state: DeliveryState = "delivered_to_host",
        bytes_count: int = 0,
    ) -> None:
        if not identity.workspace_id or not kind:
            return
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                ep, _, _ = self._ensure_epoch_locked(conn, identity, now)
                conn.execute(
                    "INSERT OR REPLACE INTO summary_deliveries "
                    "(scope_key, ws_id, epoch, kind, snap_gen, git_head, content_sha256, "
                    "host_call_id, delivery_state, bytes_count, updated_at, expires_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        identity.scope_key,
                        identity.workspace_id,
                        ep,
                        str(kind)[:32],
                        int(snapshot_gen or 0),
                        str(git_head or "")[:64],
                        str(content_sha256 or "")[:64],
                        str(host_call_id or "")[:96],
                        str(delivery_state),
                        max(0, int(bytes_count)),
                        now,
                        now + self._ttl_s,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def is_summary_fresh_in_session(
        self,
        identity: SessionIdentity,
        *,
        kind: str,
        snapshot_gen: int,
        git_head: str = "",
        min_bytes: int = 0,
    ) -> bool:
        if not identity.workspace_id or not kind:
            return False
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                ep, _, _ = self._ensure_epoch_locked(conn, identity, now)
                row = conn.execute(
                    "SELECT snap_gen, git_head, delivery_state, expires_at, bytes_count "
                    "FROM summary_deliveries "
                    "WHERE scope_key = ? AND ws_id = ? AND epoch = ? AND kind = ?",
                    (identity.scope_key, identity.workspace_id, ep, str(kind)[:32]),
                ).fetchone()
                if row is None or float(row[3]) <= now:
                    return False
                if int(row[0]) != int(snapshot_gen):
                    return False
                if git_head and str(row[1]) and str(row[1]) != git_head:
                    return False
                if min_bytes > 0 and int(row[4]) < min_bytes:
                    return False
                return str(row[2]) in ("delivered_to_host", "confirmed_model_visible")
            finally:
                conn.close()

    def evaluate_native_read(
        self,
        identity: SessionIdentity,
        *,
        workspace_root: Path,
        rel_path: str,
        line_start: int,
        line_end: int,
        returned_text: str,
        explicit_full_read: bool = False,
        host_call_id: str = "",
        snapshot_gen: int = 0,
        require_confirmed_visible: bool = False,
    ) -> dict[str, Any]:
        """Conservatively evaluate cross-surface source dedup for a native read result (I.4–I.7).

        Verifies actual returned content line-by-line against disk and prior verified
        `complete_original` deliveries. Never hides unsaved buffer edits, post-edit
        verification reads, redacted/folded/stale spans, or explicit full raw reads.
        """
        t0 = time.perf_counter()
        raw_bytes = len(returned_text.encode("utf-8", "replace"))
        norm_path = _normalize_rel_path(workspace_root, rel_path)
        if not norm_path:
            return {"modified": False, "reason": "outside_or_secret_path", "raw_bytes": raw_bytes}

        ret_lines = returned_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if ret_lines and ret_lines[-1] == "" and (line_end - line_start + 1) == len(ret_lines) - 1:
            ret_lines = ret_lines[:-1]
        eff_ls = max(1, int(line_start))
        eff_le = eff_ls + max(0, len(ret_lines) - 1)
        if not ret_lines:
            return {"modified": False, "reason": "empty_read", "raw_bytes": raw_bytes}

        if not identity.can_share_cross_surface:
            return {
                "modified": False,
                "reason": identity.rejection_reason or "untrusted_session",
                "raw_bytes": raw_bytes,
            }

        ok_disk, disk_sha, disk_lines = verify_file_freshness(workspace_root, norm_path)
        if not ok_disk or not disk_sha:
            self.invalidate_path(identity.workspace_id, norm_path, mark_recently_edited=False)
            return {
                "modified": False,
                "reason": "file_missing_or_unreadable",
                "raw_bytes": raw_bytes,
            }

        # Detect unsaved editor buffer / live race where returned_text != on-disk file.
        disk_matches_returned = (
            eff_le <= len(disk_lines) and disk_lines[eff_ls - 1 : eff_le] == ret_lines
        )
        if not disk_matches_returned:
            self.invalidate_path(identity.workspace_id, norm_path, mark_recently_edited=False)
            return {
                "modified": False,
                "reason": "unsaved_or_changed_content_preserved",
                "raw_bytes": raw_bytes,
            }

        g_head = current_git_head(workspace_root)
        now = time.time()
        allowed_states = (
            ("confirmed_model_visible",)
            if require_confirmed_visible
            else ("confirmed_model_visible", "delivered_to_host")
        )
        with self._lock:
            conn = self._connect()
            try:
                ep, rec_ed, vis_cap = self._ensure_epoch_locked(conn, identity, now)
                # Post-edit verification read must NEVER be deduplicated (I.5).
                if norm_path in rec_ed and float(rec_ed[norm_path]) > now:
                    rec_ed.pop(norm_path, None)
                    conn.execute(
                        "UPDATE session_epochs SET recently_edited = ?, updated_at = ? "
                        "WHERE scope_key = ? AND ws_id = ?",
                        (
                            json.dumps(rec_ed, separators=(",", ":")),
                            now,
                            identity.scope_key,
                            identity.workspace_id,
                        ),
                    )
                    conn.commit()
                    post_edit = True
                else:
                    post_edit = False

                eff_states = (
                    ("confirmed_model_visible",)
                    if (require_confirmed_visible or vis_cap)
                    else allowed_states
                )
                rows = conn.execute(
                    "SELECT line_start, line_end, line_hashes, content_sha256, delivery_state "
                    "FROM source_deliveries "
                    "WHERE scope_key = ? AND ws_id = ? AND epoch = ? AND rel_path = ? "
                    "AND repr_kind = 'complete_original' AND complete = 1 AND redacted = 0 "
                    "AND expires_at > ?",
                    (identity.scope_key, identity.workspace_id, ep, norm_path, now),
                ).fetchall()
            finally:
                conn.close()

        # Always preserve post-edit verification reads and explicit complete raw reads.
        if post_edit or explicit_full_read:
            self.record_source_delivery(
                identity,
                rel_path=norm_path,
                content_sha256=disk_sha,
                snapshot_gen=snapshot_gen,
                line_start=eff_ls,
                line_end=eff_le,
                lines=ret_lines,
                repr_kind="complete_original",
                complete=True,
                redacted=False,
                delivery_state="delivered_to_host",
                surface="native_read",
                host_call_id=host_call_id,
                git_head=g_head,
            )
            ms = round((time.perf_counter() - t0) * 1000.0, 3)
            self.record_metrics(
                identity,
                retrieved_bytes=raw_bytes,
                serialized_bytes=raw_bytes,
                model_visible_bytes=raw_bytes,
                novel_source_bytes=raw_bytes,
                source_deliveries=1,
                ledger_overhead_ms=ms,
            )
            return {
                "modified": False,
                "reason": "post_edit_verification_read" if post_edit else "explicit_full_read",
                "raw_bytes": raw_bytes,
                "elapsed_ms": ms,
            }

        # Verify exact line-by-line hashes of prior deliveries against actual returned lines.
        ret_hashes = hash_lines(ret_lines)
        verified_covered: list[tuple[int, int]] = []
        stale_detected = False
        for d_ls, d_le, d_lh_json, d_sha, d_state in rows:
            if d_state not in eff_states:
                continue
            if d_sha and d_sha != disk_sha:
                stale_detected = True
                continue
            ov_s = max(eff_ls, int(d_ls))
            ov_e = min(eff_le, int(d_le))
            if ov_e < ov_s:
                continue
            try:
                stored_lh = json.loads(str(d_lh_json))
            except Exception:
                continue
            if not isinstance(stored_lh, list) or len(stored_lh) < (ov_e - int(d_ls) + 1):
                continue
            if (ov_e - eff_ls) >= len(ret_hashes):
                continue
            all_match = all(
                stored_lh[ln - int(d_ls)] == ret_hashes[ln - eff_ls]
                for ln in range(ov_s, ov_e + 1)
            )
            if all_match:
                verified_covered.append((ov_s, ov_e))
            else:
                stale_detected = True

        if stale_detected and not verified_covered:
            self.invalidate_path(identity.workspace_id, norm_path, mark_recently_edited=False)

        uncovered, overlapped = subtract_intervals(eff_ls, eff_le, verified_covered)
        ov_lines = sum(e - s + 1 for s, e in overlapped)
        if ov_lines < MIN_DEDUP_OVERLAP_LINES:
            self.record_source_delivery(
                identity,
                rel_path=norm_path,
                content_sha256=disk_sha,
                snapshot_gen=snapshot_gen,
                line_start=eff_ls,
                line_end=eff_le,
                lines=ret_lines,
                repr_kind="complete_original",
                complete=True,
                redacted=False,
                delivery_state="delivered_to_host",
                surface="native_read",
                host_call_id=host_call_id,
                git_head=g_head,
            )
            ms = round((time.perf_counter() - t0) * 1000.0, 3)
            self.record_metrics(
                identity,
                retrieved_bytes=raw_bytes,
                serialized_bytes=raw_bytes,
                model_visible_bytes=raw_bytes,
                novel_source_bytes=raw_bytes,
                source_deliveries=1,
                ledger_overhead_ms=ms,
            )
            return {
                "modified": False,
                "reason": "insufficient_verified_overlap",
                "raw_bytes": raw_bytes,
                "elapsed_ms": ms,
            }

        # Render verified overlap pointers + verbatim numbered uncovered lines in exact order.
        segments: list[tuple[int, int, bool]] = [
            *((s, e, True) for s, e in overlapped),
            *((s, e, False) for s, e in uncovered),
        ]
        segments.sort(key=lambda t: t[0])
        out_lines = [f"Read file {norm_path}, lines {eff_ls}-{eff_le} (session-deduped)"]
        novel_text_parts: list[str] = []
        ov_text_parts: list[str] = []
        for s, e, is_ov in segments:
            seg_slice = ret_lines[s - eff_ls : e - eff_ls + 1]
            if is_ov:
                ov_text_parts.extend(seg_slice)
                out_lines.append(
                    f"[Already in context: {norm_path} L{s}-L{e} "
                    f"(sha256:{disk_sha[:12]}, verified unchanged; "
                    "pass explicit full read or expand_context(force=true) to resend)]"
                )
            else:
                novel_text_parts.extend(seg_slice)
                for idx, ln in enumerate(seg_slice):
                    out_lines.append(f"{s + idx}: {ln}")

        new_text = "\n".join(out_lines)
        new_bytes = len(new_text.encode("utf-8", "replace"))
        orig_wire_hdr = len(f"Read file {norm_path}, lines {eff_ls}-{eff_le}\n".encode())
        orig_wire_bytes = orig_wire_hdr + sum(
            len(f"{eff_ls + idx}: {ln}\n".encode("utf-8", "replace"))
            for idx, ln in enumerate(ret_lines)
        )
        saved_bytes = orig_wire_bytes - new_bytes
        if saved_bytes < MIN_DEDUP_SAVED_BYTES:
            self.record_source_delivery(
                identity,
                rel_path=norm_path,
                content_sha256=disk_sha,
                snapshot_gen=snapshot_gen,
                line_start=eff_ls,
                line_end=eff_le,
                lines=ret_lines,
                repr_kind="complete_original",
                complete=True,
                redacted=False,
                delivery_state="delivered_to_host",
                surface="native_read",
                host_call_id=host_call_id,
                git_head=g_head,
            )
            ms = round((time.perf_counter() - t0) * 1000.0, 3)
            return {
                "modified": False,
                "reason": "savings_below_threshold",
                "raw_bytes": raw_bytes,
                "elapsed_ms": ms,
            }

        # Record ONLY the newly delivered uncovered ranges!
        for us, ue in uncovered:
            self.record_source_delivery(
                identity,
                rel_path=norm_path,
                content_sha256=disk_sha,
                snapshot_gen=snapshot_gen,
                line_start=us,
                line_end=ue,
                lines=ret_lines[us - eff_ls : ue - eff_ls + 1],
                repr_kind="complete_original",
                complete=True,
                redacted=False,
                delivery_state="delivered_to_host",
                surface="native_read",
                host_call_id=host_call_id,
                git_head=g_head,
            )

        novel_b = len("\n".join(novel_text_parts).encode("utf-8", "replace"))
        rep_b = len("\n".join(ov_text_parts).encode("utf-8", "replace"))
        ms = round((time.perf_counter() - t0) * 1000.0, 3)
        self.record_metrics(
            identity,
            retrieved_bytes=raw_bytes,
            serialized_bytes=new_bytes,
            model_visible_bytes=new_bytes,
            repeated_source_bytes=rep_b,
            novel_source_bytes=novel_b,
            dedup_saved_bytes=saved_bytes,
            source_deliveries=1 if uncovered else 0,
            repeated_requests=1,
            dedup_events=1,
            ledger_overhead_ms=ms,
        )
        return {
            "modified": True,
            "reason": "verified_overlap_deduped",
            "output": new_text,
            "path": norm_path,
            "sha256": disk_sha[:12],
            "overlapped_ranges": overlapped,
            "uncovered_ranges": uncovered,
            "raw_bytes": raw_bytes,
            "output_bytes": new_bytes,
            "saved_bytes": saved_bytes,
            "elapsed_ms": ms,
        }

    def record_and_diff_terminal_run(
        self,
        identity: SessionIdentity,
        *,
        argv: Sequence[str],
        cwd: str = "",
        exit_code: int,
        fmt: str,
        groups: Sequence[dict[str, Any]],
        summary_line: str = "",
        recovery_handle: str | None = None,
    ) -> dict[str, Any]:
        """Record redacted terminal diagnostics & compute session delta vs prior run (I.8).

        Never suppresses command execution; always preserves latest exit code & summary.
        """
        cmd_key = normalize_command_key(argv, cwd=cwd)
        cur_map: dict[str, str] = {}
        for g in list(groups)[:MAX_DIAG_FINGERPRINTS]:
            fp = str(g.get("fp") or g.get("fingerprint") or g.get("sample") or "").strip()[:220]
            samp = str(g.get("sample") or fp).strip()[:200]
            if fp and fp not in cur_map:
                cur_map[fp] = samp

        if not identity.workspace_id or not identity.can_share_cross_surface or not cmd_key:
            return {
                "has_previous": False,
                "delta_markdown": "",
                "new_count": len(cur_map),
                "resolved_count": 0,
                "persisting_count": 0,
            }

        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                prev = conn.execute(
                    "SELECT exit_code, diag_json, summary_line FROM terminal_history "
                    "WHERE scope_key = ? AND ws_id = ? AND cmd_key = ? AND expires_at > ? "
                    "ORDER BY created_at DESC LIMIT 1",
                    (identity.scope_key, identity.workspace_id, cmd_key, now),
                ).fetchone()
                conn.execute(
                    "INSERT INTO terminal_history "
                    "(scope_key, ws_id, cmd_key, exit_code, fmt, diag_json, summary_line, "
                    "recovery_handle, created_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        identity.scope_key,
                        identity.workspace_id,
                        cmd_key,
                        int(exit_code),
                        str(fmt)[:32],
                        json.dumps(cur_map, separators=(",", ":")),
                        str(summary_line)[:220],
                        recovery_handle,
                        now,
                        now + self._ttl_s,
                    ),
                )
                # Retain only the latest 4 runs per (scope_key, cmd_key).
                conn.execute(
                    "DELETE FROM terminal_history WHERE scope_key = ? AND cmd_key = ? "
                    "AND id NOT IN ("
                    "SELECT id FROM terminal_history WHERE scope_key = ? AND cmd_key = ? "
                    "ORDER BY created_at DESC LIMIT 4)",
                    (identity.scope_key, cmd_key, identity.scope_key, cmd_key),
                )
                self._evict_locked(conn, now)
                conn.commit()
            finally:
                conn.close()

        if prev is None:
            return {
                "has_previous": False,
                "delta_markdown": "",
                "new_count": len(cur_map),
                "resolved_count": 0,
                "persisting_count": 0,
            }

        prev_rc = int(prev[0])
        try:
            prev_map = json.loads(str(prev[1]))
            if not isinstance(prev_map, dict):
                prev_map = {}
        except Exception:
            prev_map = {}

        cur_keys = set(cur_map.keys())
        prev_keys = set(prev_map.keys())
        new_keys = [k for k in cur_map if k not in prev_keys]
        resolved_keys = [k for k in prev_map if k not in cur_keys]
        persisting_keys = [k for k in cur_map if k in prev_keys]

        lines = [
            f"\n## Session Delta (vs prev run: exit={prev_rc} -> {exit_code})"
        ]
        if new_keys:
            lines.append(f"- NEW ({len(new_keys)}):")
            for k in new_keys[:8]:
                lines.append(f"  + {cur_map[k][:180]}")
        if resolved_keys:
            lines.append(f"- RESOLVED ({len(resolved_keys)}):")
            for k in resolved_keys[:6]:
                lines.append(f"  - {str(prev_map[k])[:180]}")
        if persisting_keys:
            lines.append(
                f"- PERSISTING ({len(persisting_keys)} still failing; fix not yet verified):"
            )
            for k in persisting_keys[:6]:
                lines.append(f"  = {cur_map[k][:180]}")
        elif exit_code == 0 and prev_rc != 0:
            lines.append("- Status: previously failing command now exited 0.")
        elif not new_keys and not resolved_keys and exit_code == prev_rc:
            lines.append(f"- Unchanged diagnostic state (exit={exit_code}).")

        return {
            "has_previous": True,
            "prev_exit_code": prev_rc,
            "exit_code": int(exit_code),
            "new_count": len(new_keys),
            "resolved_count": len(resolved_keys),
            "persisting_count": len(persisting_keys),
            "new_samples": [cur_map[k] for k in new_keys[:8]],
            "resolved_samples": [str(prev_map[k]) for k in resolved_keys[:6]],
            "persisting_samples": [cur_map[k] for k in persisting_keys[:6]],
            "delta_markdown": "\n".join(lines),
        }

    def record_metrics(
        self,
        identity: SessionIdentity,
        *,
        retrieved_bytes: int = 0,
        serialized_bytes: int = 0,
        model_visible_bytes: int = 0,
        repeated_source_bytes: int = 0,
        novel_source_bytes: int = 0,
        compression_in_bytes: int = 0,
        compression_out_bytes: int = 0,
        recovery_bytes: int = 0,
        dedup_saved_bytes: int = 0,
        masking_saved_bytes: int = 0,
        source_deliveries: int = 0,
        repeated_requests: int = 0,
        command_executions: int = 0,
        dedup_events: int = 0,
        ledger_overhead_ms: float = 0.0,
        direct_mcp_calls: int = 0,
        indirect_mcp_calls: int = 0,
        native_read_calls: int = 0,
        native_terminal_calls: int = 0,
        hook_calls: int = 0,
        cli_fallback_calls: int = 0,
    ) -> None:
        """Record observed-only session metrics without double counting (I.14)."""
        if not identity.workspace_id:
            return
        now = time.time()
        with self._lock, contextlib.suppress(Exception):
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO session_metrics "
                    "(scope_key, ws_id, updated_at, expires_at) VALUES (?,?,?,?)",
                    (identity.scope_key, identity.workspace_id, now, now + self._ttl_s),
                )
                conn.execute(
                    "UPDATE session_metrics SET "
                    "retrieved_bytes = retrieved_bytes + ?, "
                    "serialized_bytes = serialized_bytes + ?, "
                    "model_visible_bytes = model_visible_bytes + ?, "
                    "repeated_source_bytes = repeated_source_bytes + ?, "
                    "novel_source_bytes = novel_source_bytes + ?, "
                    "compression_in_bytes = compression_in_bytes + ?, "
                    "compression_out_bytes = compression_out_bytes + ?, "
                    "recovery_bytes = recovery_bytes + ?, "
                    "dedup_saved_bytes = dedup_saved_bytes + ?, "
                    "masking_saved_bytes = masking_saved_bytes + ?, "
                    "source_deliveries = source_deliveries + ?, "
                    "repeated_requests = repeated_requests + ?, "
                    "command_executions = command_executions + ?, "
                    "dedup_events = dedup_events + ?, "
                    "ledger_overhead_ms = ledger_overhead_ms + ?, "
                    "direct_mcp_calls = direct_mcp_calls + ?, "
                    "indirect_mcp_calls = indirect_mcp_calls + ?, "
                    "native_read_calls = native_read_calls + ?, "
                    "native_terminal_calls = native_terminal_calls + ?, "
                    "hook_calls = hook_calls + ?, "
                    "cli_fallback_calls = cli_fallback_calls + ?, "
                    "updated_at = ?, expires_at = ? "
                    "WHERE scope_key = ? AND ws_id = ?",
                    (
                        max(0, int(retrieved_bytes)),
                        max(0, int(serialized_bytes)),
                        max(0, int(model_visible_bytes)),
                        max(0, int(repeated_source_bytes)),
                        max(0, int(novel_source_bytes)),
                        max(0, int(compression_in_bytes)),
                        max(0, int(compression_out_bytes)),
                        max(0, int(recovery_bytes)),
                        max(0, int(dedup_saved_bytes)),
                        max(0, int(masking_saved_bytes)),
                        max(0, int(source_deliveries)),
                        max(0, int(repeated_requests)),
                        max(0, int(command_executions)),
                        max(0, int(dedup_events)),
                        max(0.0, float(ledger_overhead_ms)),
                        max(0, int(direct_mcp_calls)),
                        max(0, int(indirect_mcp_calls)),
                        max(0, int(native_read_calls)),
                        max(0, int(native_terminal_calls)),
                        max(0, int(hook_calls)),
                        max(0, int(cli_fallback_calls)),
                        now,
                        now + self._ttl_s,
                        identity.scope_key,
                        identity.workspace_id,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def get_metrics(self, identity: SessionIdentity) -> dict[str, Any]:
        if not identity.workspace_id:
            return {}
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT retrieved_bytes, serialized_bytes, model_visible_bytes, "
                    "repeated_source_bytes, novel_source_bytes, compression_in_bytes, "
                    "compression_out_bytes, recovery_bytes, dedup_saved_bytes, "
                    "masking_saved_bytes, source_deliveries, repeated_requests, "
                    "command_executions, dedup_events, ledger_overhead_ms, "
                    "direct_mcp_calls, indirect_mcp_calls, native_read_calls, "
                    "native_terminal_calls, hook_calls, cli_fallback_calls, expires_at "
                    "FROM session_metrics WHERE scope_key = ? AND ws_id = ?",
                    (identity.scope_key, identity.workspace_id),
                ).fetchone()
                if row is None or float(row[21]) <= now:
                    return {
                        "retrieved_bytes": 0,
                        "serialized_bytes": 0,
                        "model_visible_bytes": 0,
                        "repeated_source_bytes": 0,
                        "novel_source_bytes": 0,
                        "compression_in_bytes": 0,
                        "compression_out_bytes": 0,
                        "recovery_bytes": 0,
                        "dedup_saved_bytes": 0,
                        "masking_saved_bytes": 0,
                        "source_deliveries": 0,
                        "repeated_requests": 0,
                        "command_executions": 0,
                        "dedup_events": 0,
                        "ledger_overhead_ms": 0.0,
                        "direct_mcp_calls": 0,
                        "indirect_mcp_calls": 0,
                        "native_read_calls": 0,
                        "native_terminal_calls": 0,
                        "hook_calls": 0,
                        "cli_fallback_calls": 0,
                    }
                return {
                    "retrieved_bytes": int(row[0]),
                    "serialized_bytes": int(row[1]),
                    "model_visible_bytes": int(row[2]),
                    "repeated_source_bytes": int(row[3]),
                    "novel_source_bytes": int(row[4]),
                    "compression_in_bytes": int(row[5]),
                    "compression_out_bytes": int(row[6]),
                    "recovery_bytes": int(row[7]),
                    "dedup_saved_bytes": int(row[8]),
                    "masking_saved_bytes": int(row[9]),
                    "source_deliveries": int(row[10]),
                    "repeated_requests": int(row[11]),
                    "command_executions": int(row[12]),
                    "dedup_events": int(row[13]),
                    "ledger_overhead_ms": round(float(row[14]), 3),
                    "direct_mcp_calls": int(row[15]),
                    "indirect_mcp_calls": int(row[16]),
                    "native_read_calls": int(row[17]),
                    "native_terminal_calls": int(row[18]),
                    "hook_calls": int(row[19]),
                    "cli_fallback_calls": int(row[20]),
                }
            finally:
                conn.close()


_RECOV_HANDLE_RE = re.compile(r"ontograph recover (trun_[A-Za-z0-9_-]{8,48})")
_FAIL_INDICATOR_RE = re.compile(
    r"(?i)(?:exit(?:\s+code)?[:=]\s*[1-9]|FAILED\b|ERROR\b|Traceback|AssertionError|panic:)"
)


_READ_HDR_PATH_RE = re.compile(r"^Read file ([^\n,]+), lines (\d+)-(\d+)")


def plan_observation_masking(
    observations: Sequence[dict[str, Any]],
    *,
    enabled: bool = False,
    min_observations: int = 4,
    keep_recent: int = 3,
    checkpoint_stride: int = 2,
    min_obs_bytes: int = 600,
    min_batch_bytes: int = 0,
    require_recovery_for_shell: bool = True,
    edited_paths: Sequence[str] = (),
    include_stale_reads: bool = False,
    include_stale_searches: bool = False,
) -> dict[str, Any]:
    """Cache-aware, checkpoint-gated observation masking (I.10, P.2.9 — OFF by default).

    Operates strictly on outgoing tool-result observations without mutating persisted
    history. Preserves user/system/assistant messages, current failures, edits, active
    edited source files, recent observations, unrecoverable shell output, and tool-result
    protocol structure. Quantizes cutoffs to checkpoint strides and optional high-water
    byte batches (`min_batch_bytes`) to avoid per-turn KV prefix cache thrashing.
    """
    if not enabled:
        return {
            "enabled": False,
            "replacements": {},
            "masked_ids": [],
            "masked_count": 0,
            "saved_bytes": 0,
        }
    total = len(observations)
    if total < min_observations:
        return {
            "enabled": True,
            "replacements": {},
            "masked_ids": [],
            "masked_count": 0,
            "saved_bytes": 0,
        }

    # Quantize cutoff to checkpoint stride so prefix stays stable across turns between checkpoints.
    raw_cutoff = max(0, total - keep_recent)
    cutoff = (raw_cutoff // max(1, checkpoint_stride)) * max(1, checkpoint_stride)
    if cutoff <= 0:
        return {
            "enabled": True,
            "replacements": {},
            "masked_ids": [],
            "masked_count": 0,
            "saved_bytes": 0,
        }

    edited_norm = {
        str(p).replace("\\", "/").lstrip("./")
        for p in edited_paths
        if str(p).strip()
    }

    replacements: dict[str, str] = {}
    masked_ids: list[str] = []
    saved_bytes = 0
    for idx in range(cutoff):
        obs = observations[idx]
        cid = str(obs.get("id") or "")
        tname = str(obs.get("name") or "").lower()
        text = str(obs.get("text") or "")
        if not cid or not text:
            continue
        raw_b = len(text.encode("utf-8", "replace"))
        if raw_b < min_obs_bytes:
            continue
        # Never mask edit/write/patch confirmations or already-masked markers.
        if tname in ("edit", "write", "patch") or text.startswith("[Masked earlier "):
            continue
        rec_m = _RECOV_HANDLE_RE.search(text)
        has_fail = bool(_FAIL_INDICATOR_RE.search(text))
        is_shell = tname in ("shell", "bash", "terminal")
        is_search_tool = tname in ("grep", "glob", "search", "ripgrep")
        is_read = tname in ("read", "read_file", "view_file")
        is_dup_read = is_read and "(session-deduped)" in text

        eligible = False
        recover_note = ""
        if is_shell:
            if rec_m is not None:
                eligible = True
                recover_note = f" Recover via `ontograph recover {rec_m.group(1)}`."
            elif not require_recovery_for_shell and not has_fail:
                eligible = True
        elif is_search_tool and include_stale_searches:
            eligible = True
            if rec_m is not None:
                recover_note = f" Recover via `ontograph recover {rec_m.group(1)}`."
            else:
                recover_note = " Re-run narrow grep if needed."
        elif is_dup_read:
            eligible = True
        elif is_read and include_stale_reads:
            m_rd = _READ_HDR_PATH_RE.match(text)
            if m_rd:
                rpath = m_rd.group(1).strip().replace("\\", "/").lstrip("./")
                # Never mask active edited source files.
                is_active_edit = any(
                    rpath == ep or rpath.endswith("/" + ep) or ep.endswith("/" + rpath)
                    for ep in edited_norm
                )
                if not is_active_edit:
                    eligible = True
                    recover_note = (
                        f" Re-read `{rpath}` L{m_rd.group(2)}-L{m_rd.group(3)} if needed."
                    )

        if not eligible:
            continue
        marker = (
            f"[Masked earlier {tname} observation ({raw_b:,} B) at checkpoint #{cutoff}."
            f"{recover_note}]"
        )
        m_b = len(marker.encode("utf-8", "replace"))
        if m_b < raw_b:
            replacements[cid] = marker
            masked_ids.append(cid)
            saved_bytes += raw_b - m_b

    # Cache-aware high-water gate: avoid invalidating KV prefix cache for trivial savings.
    if min_batch_bytes > 0 and saved_bytes < min_batch_bytes:
        return {
            "enabled": True,
            "checkpoint": cutoff,
            "replacements": {},
            "masked_ids": [],
            "masked_count": 0,
            "saved_bytes": 0,
            "deferred_below_batch_threshold": True,
        }

    return {
        "enabled": True,
        "checkpoint": cutoff,
        "replacements": replacements,
        "masked_ids": masked_ids,
        "masked_count": len(replacements),
        "saved_bytes": saved_bytes,
    }


__all__ = [
    "DEFAULT_LEDGER_TTL_S",
    "MAX_LEDGER_DISK_BYTES",
    "MAX_SOURCE_RECORDS",
    "MAX_TERMINAL_RECORDS",
    "DeliveryState",
    "RepresentationKind",
    "SessionIdentity",
    "SharedSessionLedger",
    "current_git_head",
    "extract_verified_mcp_spans",
    "hash_lines",
    "is_secret_path_light",
    "line_fingerprint",
    "merge_intervals",
    "normalize_command_key",
    "plan_observation_masking",
    "resolve_session_identity",
    "subtract_intervals",
    "verify_file_freshness",
]
