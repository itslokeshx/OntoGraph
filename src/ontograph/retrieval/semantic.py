"""Isolated optional Tier 1/2 semantic adapter (zero ML imports on default Tier 0 path)."""

from __future__ import annotations

import contextlib
import functools
import hashlib
import math
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from ontograph.retrieval.diagnostics import redact_text

_SUBWORD_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_SUBWORD_TOK_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{1,48}")
_SUBWORD_STOP: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "are",
        "was",
        "were",
        "not",
        "have",
        "has",
        "had",
        "can",
        "will",
        "into",
        "when",
        "where",
        "what",
        "why",
        "how",
        "path",
        "lang",
        "sym",
        "route",
        "src",
        "lib",
        "app",
        "def",
        "class",
        "return",
        "import",
        "const",
        "let",
        "var",
        "function",
        "async",
        "await",
        "self",
        "none",
        "true",
        "false",
        "null",
        "undefined",
    }
)

CARD_VERSION = "card-v2"
DEFAULT_MAX_CACHE_BYTES = 32 * 1024 * 1024  # 32 MiB bounded in-memory LRU cache
DEFAULT_MAX_DISK_CACHE_BYTES = 32 * 1024 * 1024  # 32 MiB bounded SQLite+WAL disk quota
SEMANTIC_MICROBATCH_SIZE = 32
TIER1_MODEL_ID = "blink-code-16M-int8"
TIER2_MODEL_ID = "bge-small-en-v1.5"


@dataclass(frozen=True)
class EncoderSpec:
    """Strict model/cache compatibility specification."""

    tier: str  # "tier0_disabled" | "tier1" | "tier2" | "test_double"
    model_id: str
    model_digest: str
    tokenizer_id: str
    dim: int
    max_tokens: int = 256
    pooling: str = "mean"
    normalization: str = "l2"
    dtype: str = "float32"


class EncoderAdapter(Protocol):
    """Protocol for optional pretrained local encoders (zero training or network calls)."""

    spec: EncoderSpec

    def available(self) -> bool: ...

    def encode_texts(
        self, texts: list[str], *, deadline_monotonic: float | None = None
    ) -> np.ndarray: ...


class DisabledAdapter:
    """Default Tier 0 adapter performing zero imports, zero allocations, and zero inference."""

    spec = EncoderSpec(
        tier="tier0_disabled",
        model_id="disabled",
        model_digest="none",
        tokenizer_id="none",
        dim=0,
    )

    def available(self) -> bool:
        return False

    def encode_texts(
        self, texts: list[str], *, deadline_monotonic: float | None = None
    ) -> np.ndarray:
        del texts, deadline_monotonic
        return np.zeros((0, 0), dtype=np.float32)


class DeterministicDoubleAdapter:
    """Deterministic unit-vector test double for verifying cache/cancel/parity contracts offline.

    Never claims pretrained semantic quality; used exclusively in automated contract tests.
    """

    def __init__(self, *, dim: int = 16, model_digest: str = "double-v1", sleep_s: float = 0.0):
        self.spec = EncoderSpec(
            tier="test_double",
            model_id="deterministic-hash-double",
            model_digest=model_digest,
            tokenizer_id="sha256-bytes-v1",
            dim=dim,
        )
        self._sleep_s = sleep_s
        self.encode_calls = 0

    def available(self) -> bool:
        return True

    def encode_texts(
        self, texts: list[str], *, deadline_monotonic: float | None = None
    ) -> np.ndarray:
        out = np.zeros((len(texts), self.spec.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
                raise TimeoutError("Semantic encoding deadline exceeded")
            if self._sleep_s > 0:
                time.sleep(self._sleep_s)
            self.encode_calls += 1
            digest = hashlib.sha256(t.encode("utf-8", "replace")).digest()
            raw_u32 = np.frombuffer(
                (digest * ((self.spec.dim * 4 // len(digest)) + 1))[: self.spec.dim * 4],
                dtype=np.uint32,
            ).astype(np.float32)
            vec = ((raw_u32 / np.float32(2**31)) - np.float32(1.0)).astype(np.float32)
            norm = float(np.linalg.norm(vec))
            out[i] = vec / norm if norm > 1e-9 else vec
        return out


def _stem_subword(tok: str) -> str:
    s = tok.lower()
    if len(s) <= 4:
        return s
    for suf in (
        "ations",
        "ation",
        "ments",
        "ment",
        "ings",
        "ing",
        "ities",
        "ity",
        "ed",
        "es",
        "er",
        "ly",
        "s",
    ):
        if s.endswith(suf) and len(s) - len(suf) >= 3:
            return s[: -len(suf)]
    return s


@functools.lru_cache(maxsize=8192)
def _hash_slot_cached(dim: int, feature: str) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8", "replace"), digest_size=8).digest()
    val = int.from_bytes(digest, "little")
    slot = val % dim
    sign = 1.0 if ((val >> 63) & 1) == 0 else -1.0
    return slot, sign


class LocalSubwordSemanticAdapter:
    """Zero-dependency Pure-NumPy CPU subword + char n-gram semantic bridge.

    Bridges morphological variants, compound identifiers, and vague-query vocabulary gaps
    strictly locally in <15 ms without PyTorch, external APIs, or hardcoded domain dictionaries.
    """

    def __init__(self, *, dim: int = 256) -> None:
        self.spec = EncoderSpec(
            tier="tier1_subword",
            model_id="local-subword-charngram-256",
            model_digest="subword-v2",
            tokenizer_id="ident-char34-v2",
            dim=max(64, int(dim)),
            max_tokens=256,
            pooling="sum",
            normalization="l2",
            dtype="float32",
        )

    def available(self) -> bool:
        return True

    def _hash_slot(self, feature: str) -> tuple[int, float]:
        return _hash_slot_cached(self.spec.dim, feature)

    def encode_texts(
        self,
        texts: list[str],
        *,
        deadline_monotonic: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> np.ndarray:
        dim = self.spec.dim
        out = np.zeros((len(texts), dim), dtype=np.float32)
        for i, text in enumerate(texts):
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Local subword semantic encoding cancelled")
            if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
                raise TimeoutError("Local subword semantic encoding deadline exceeded")
            vec = np.zeros(dim, dtype=np.float32)
            stems: list[str] = []
            for raw in _SUBWORD_TOK_RE.findall(text)[:256]:
                for part in _SUBWORD_CAMEL_RE.sub(" ", raw).split():
                    for sub in part.split("_"):
                        low = sub.lower()
                        if len(low) < 2 or low in _SUBWORD_STOP:
                            continue
                        st = _stem_subword(low)
                        stems.append(st)
                        # Exact stem feature (highest weight)
                        sl, sg = self._hash_slot(f"w:{st}")
                        vec[sl] += sg * 2.0
                        # Character 3-grams & 4-grams bridge compound & morphological drift
                        padded = f"^{st}$"
                        if len(padded) >= 4:
                            for n_len, weight in ((3, 0.75), (4, 0.90)):
                                if len(padded) < n_len:
                                    continue
                                for k in range(len(padded) - n_len + 1):
                                    gram = f"c{n_len}:{padded[k : k + n_len]}"
                                    g_sl, g_sg = self._hash_slot(gram)
                                    vec[g_sl] += g_sg * weight
            # Adjacent stem bigrams capture multi-word concept phrases
            for a, b in zip(stems, stems[1:], strict=False):
                if a != b:
                    b_sl, b_sg = self._hash_slot(f"bg:{a}_{b}")
                    vec[b_sl] += b_sg * 1.15
            norm = float(np.linalg.norm(vec))
            if norm > 1e-9:
                out[i] = vec / np.float32(norm)
        return out


def build_redacted_file_card(
    *,
    path: str,
    language: str,
    symbols: tuple[str, ...] = (),
    routes: tuple[str, ...] = (),
    signatures: tuple[str, ...] = (),
    snippet: str = "",
) -> str:
    """Build deterministic secret-redacted compact file card (~40-60 tok, never full body)."""
    safe_snip = redact_text(snippet)[:240]
    parts = [f"path:{path}", f"lang:{language}"]
    if symbols:
        parts.append("sym:" + " ".join(symbols[:24]))
    if routes:
        parts.append("route:" + " ".join(routes[:10]))
    if signatures:
        sig_text = " ; ".join(redact_text(s)[:80] for s in signatures[:6] if s)
        if sig_text:
            parts.append("sig:" + sig_text[:280])
    if safe_snip:
        parts.append(safe_snip)
    return "\n".join(parts)


def _validate_vector(vec: np.ndarray, spec: EncoderSpec) -> np.ndarray:
    if vec.ndim != 1 or vec.shape[0] != spec.dim:
        raise ValueError(f"Expected vector shape ({spec.dim},), got {vec.shape}")
    arr = np.asarray(vec, dtype=np.float32)
    if not np.all(np.isfinite(arr)):
        raise ValueError("Non-finite value in encoded vector")
    norm = float(np.linalg.norm(arr))
    if spec.normalization == "l2" and norm > 1e-9:
        arr = arr / norm
    return arr


def _cache_key(
    workspace_id: str,
    spec: EncoderSpec,
    input_sha256: str,
    *,
    content_sha256: str = "",
) -> str:
    raw = "|".join(
        [
            workspace_id,
            spec.model_id,
            spec.model_digest,
            spec.tokenizer_id,
            CARD_VERSION,
            str(spec.dim),
            str(spec.max_tokens),
            spec.normalization,
            spec.pooling,
            spec.dtype,
            content_sha256,
            input_sha256,
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class FileCardCache:
    """Bounded in-memory structural card cache keyed by (ws, fid, content_sha, card_ver, path)."""

    def __init__(self, *, max_entries: int = 4096) -> None:
        self._max = max(64, int(max_entries))
        self._entries: OrderedDict[tuple[str, int, str, str, str], str] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(
        self, workspace_id: str, file_id: int, content_sha256: str, path: str
    ) -> str | None:
        key = (workspace_id, int(file_id), content_sha256, CARD_VERSION, path)
        with self._lock:
            val = self._entries.get(key)
            if val is None:
                self.misses += 1
                return None
            self._entries.move_to_end(key)
            self.hits += 1
            return val

    def put(
        self, workspace_id: str, file_id: int, content_sha256: str, path: str, card_text: str
    ) -> None:
        key = (workspace_id, int(file_id), content_sha256, CARD_VERSION, path)
        with self._lock:
            self._entries[key] = card_text
            self._entries.move_to_end(key)
            while len(self._entries) > self._max:
                self._entries.popitem(last=False)


class _InFlightSlot:
    __slots__ = ("event", "result", "error", "waiters")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.result: np.ndarray | None = None
        self.error: BaseException | None = None
        self.waiters = 1


class _SingleFlight:
    """Bounded per-(workspace, cache_key) single-flight coordinator with independent timeouts."""

    def __init__(self, *, max_inflight: int = 256) -> None:
        self._max = max(16, int(max_inflight))
        self._lock = threading.Lock()
        self._slots: dict[tuple[str, str], _InFlightSlot] = {}

    def acquire(self, workspace_id: str, key: str) -> tuple[bool, _InFlightSlot | None]:
        k = (workspace_id, key)
        with self._lock:
            existing = self._slots.get(k)
            if existing is not None:
                existing.waiters += 1
                return False, existing
            if len(self._slots) >= self._max:
                return True, None
            slot = _InFlightSlot()
            self._slots[k] = slot
            return True, slot

    def complete(
        self,
        workspace_id: str,
        key: str,
        slot: _InFlightSlot | None,
        *,
        result: np.ndarray | None = None,
        error: BaseException | None = None,
    ) -> None:
        if slot is None:
            return
        slot.result = result
        slot.error = error
        with self._lock:
            self._slots.pop((workspace_id, key), None)
        slot.event.set()

    def wait(
        self,
        slot: _InFlightSlot,
        *,
        deadline_monotonic: float | None,
        cancel_event: threading.Event | None,
    ) -> tuple[np.ndarray | None, bool]:
        while not slot.event.is_set():
            if cancel_event is not None and cancel_event.is_set():
                return None, False
            if deadline_monotonic is not None:
                rem = deadline_monotonic - time.monotonic()
                if rem <= 0.0:
                    return None, False
                slot.event.wait(min(0.02, rem))
            else:
                slot.event.wait(0.02)
        if slot.error is not None or slot.result is None:
            return None, False
        return slot.result, True


_SEM_SINGLE_FLIGHT = _SingleFlight()


class SemanticVectorCache:
    """Byte-limited LRU embedding cache keyed strictly by content/model/tokenizer digests.

    Separates generation->input_sha256 pointers from vector storage so file edit+revert
    reuses identical vectors cleanly without cross-workspace or stale-model contamination.
    """

    def __init__(self, *, max_bytes: int = DEFAULT_MAX_CACHE_BYTES) -> None:
        self._max_bytes = max(1024, int(max_bytes))
        self._used_bytes = 0
        self._entries: OrderedDict[str, tuple[np.ndarray, int]] = OrderedDict()
        self._gen_index: dict[tuple[str, int, str], str] = {}  # (ws, gen, path) -> input_sha256
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def get(
        self,
        workspace_id: str,
        spec: EncoderSpec,
        input_sha256: str,
        *,
        content_sha256: str = "",
    ) -> np.ndarray | None:
        key = _cache_key(workspace_id, spec, input_sha256, content_sha256=content_sha256)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self.misses += 1
                return None
            self._entries.move_to_end(key)
            self.hits += 1
            return entry[0]

    def put(
        self,
        workspace_id: str,
        spec: EncoderSpec,
        input_sha256: str,
        vector: np.ndarray,
        *,
        content_sha256: str = "",
        generation: int | None = None,
        path: str | None = None,
    ) -> None:
        arr = _validate_vector(vector, spec)
        nbytes = int(arr.nbytes)
        if nbytes > self._max_bytes:
            return
        key = _cache_key(workspace_id, spec, input_sha256, content_sha256=content_sha256)
        with self._lock:
            if key in self._entries:
                _, old_b = self._entries.pop(key)
                self._used_bytes -= old_b
            while self._used_bytes + nbytes > self._max_bytes and self._entries:
                _, (_, ev_b) = self._entries.popitem(last=False)
                self._used_bytes -= ev_b
                self.evictions += 1
            self._entries[key] = (arr.copy(), nbytes)
            self._used_bytes += nbytes
            if generation is not None and path is not None:
                self._gen_index[(workspace_id, generation, path)] = input_sha256

    def lookup_gen_sha(self, workspace_id: str, generation: int, path: str) -> str | None:
        with self._lock:
            return self._gen_index.get((workspace_id, generation, path))


class PersistentSemanticStore:
    """Quota-bounded SQLite int8 vector cache inside cache_dir with LRU & corruption recovery."""

    def __init__(
        self, cache_dir: Path, *, max_disk_bytes: int = DEFAULT_MAX_DISK_CACHE_BYTES
    ) -> None:
        self._db_path = cache_dir / "semantic_cache.sqlite"
        self._max_disk_bytes = max(32 * 1024, int(max_disk_bytes))
        self._lock = threading.Lock()
        self._ready = False
        self._writes_since_maint = 0
        self.evictions = 0
        self.corruption_resets = 0

    def disk_usage_bytes(self) -> int:
        """Total disk bytes including SQLite main DB and -wal/-shm auxiliary files."""
        total = 0
        for suf in ("", "-wal", "-shm"):
            p = Path(str(self._db_path) + suf)
            with contextlib.suppress(OSError):
                if p.is_file():
                    total += p.stat().st_size
        return total

    def _reset_corrupt_store(self) -> None:
        for suf in ("", "-wal", "-shm"):
            p = Path(str(self._db_path) + suf)
            with contextlib.suppress(OSError):
                if p.exists():
                    p.unlink()
        self._ready = False
        self.corruption_resets += 1

    def _connect(self) -> sqlite3.Connection:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._db_path), timeout=1.5)
        if not self._ready:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sem_vectors (
                    cache_key TEXT PRIMARY KEY,
                    dim INTEGER NOT NULL,
                    scale REAL NOT NULL,
                    vec_i8 BLOB NOT NULL,
                    last_access REAL NOT NULL DEFAULT 0.0,
                    nbytes INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(sem_vectors)").fetchall()}
            if "last_access" not in cols:
                conn.execute(
                    "ALTER TABLE sem_vectors ADD COLUMN last_access REAL NOT NULL DEFAULT 0.0"
                )
            if "nbytes" not in cols:
                conn.execute(
                    "ALTER TABLE sem_vectors ADD COLUMN nbytes INTEGER NOT NULL DEFAULT 0"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_sem_vectors_lru "
                "ON sem_vectors(last_access ASC)"
            )
            conn.commit()
            self._ready = True
        return conn

    def _evict_if_needed(self, conn: sqlite3.Connection) -> None:
        self._writes_since_maint += 1
        disk_b = self.disk_usage_bytes()
        if disk_b <= self._max_disk_bytes and self._writes_since_maint < 32:
            return
        self._writes_since_maint = 0
        if disk_b > self._max_disk_bytes:
            row_n = int(conn.execute("SELECT COUNT(*) FROM sem_vectors").fetchone()[0] or 0)
            drop_n = max(16, row_n // 3)
            if row_n > 0:
                cur = conn.execute(
                    "DELETE FROM sem_vectors WHERE cache_key IN "
                    "(SELECT cache_key FROM sem_vectors ORDER BY last_access ASC LIMIT ?)",
                    (drop_n,),
                )
                self.evictions += max(0, int(cur.rowcount or 0))
                conn.commit()
            with contextlib.suppress(sqlite3.Error):
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                if self.disk_usage_bytes() > self._max_disk_bytes:
                    conn.execute("VACUUM")
        else:
            with contextlib.suppress(sqlite3.Error):
                conn.execute("PRAGMA wal_checkpoint(PASSIVE)")

    def get_many(self, keys: list[str], expected_dim: int) -> dict[str, np.ndarray]:
        if not keys or expected_dim <= 0:
            return {}
        out: dict[str, np.ndarray] = {}
        now_ts = time.time()
        with self._lock:
            for attempt in range(2):
                conn: sqlite3.Connection | None = None
                try:
                    conn = self._connect()
                    hit_keys: list[str] = []
                    for start in range(0, len(keys), 400):
                        chunk = keys[start : start + 400]
                        ph = ",".join("?" for _ in chunk)
                        rows = conn.execute(
                            f"SELECT cache_key, dim, scale, vec_i8 FROM sem_vectors "
                            f"WHERE cache_key IN ({ph})",
                            chunk,
                        ).fetchall()
                        for ck, dim, scale, blob in rows:
                            if int(dim) != expected_dim or not isinstance(blob, (bytes, bytearray)):
                                continue
                            sc_f = float(scale)
                            if not math.isfinite(sc_f) or sc_f <= 0.0:
                                continue
                            arr_i8 = np.frombuffer(blob, dtype=np.int8)
                            if arr_i8.shape[0] != expected_dim:
                                continue
                            vec = arr_i8.astype(np.float32) * np.float32(sc_f)
                            if not np.all(np.isfinite(vec)):
                                continue
                            ck_s = str(ck)
                            out[ck_s] = vec
                            hit_keys.append(ck_s)
                    if hit_keys:
                        for start in range(0, len(hit_keys), 400):
                            ch = hit_keys[start : start + 400]
                            ph = ",".join("?" for _ in ch)
                            conn.execute(
                                f"UPDATE sem_vectors SET last_access = ? "
                                f"WHERE cache_key IN ({ph})",
                                (now_ts, *ch),
                            )
                        conn.commit()
                    break
                except sqlite3.DatabaseError:
                    if conn is not None:
                        with contextlib.suppress(Exception):
                            conn.close()
                        conn = None
                    if attempt == 0:
                        self._reset_corrupt_store()
                        out.clear()
                        continue
                    break
                except Exception:
                    break
                finally:
                    if conn is not None:
                        with contextlib.suppress(Exception):
                            conn.close()
        return out

    def put_many(self, items: list[tuple[str, np.ndarray]]) -> None:
        if not items:
            return
        now_ts = time.time()
        rows: list[tuple[str, int, float, bytes, float, int]] = []
        for ck, vec in items:
            arr = np.asarray(vec, dtype=np.float32).reshape(-1)
            if not arr.size or not np.all(np.isfinite(arr)):
                continue
            max_abs = float(np.max(np.abs(arr)))
            scale = max_abs / 127.0 if max_abs > 1e-9 else 1.0
            q_i8 = np.clip(np.rint(arr / np.float32(scale)), -127, 127).astype(np.int8)
            raw_b = q_i8.tobytes()
            rows.append((ck, int(arr.size), float(scale), raw_b, now_ts, len(raw_b) + len(ck) + 32))
        if not rows:
            return
        with self._lock:
            for attempt in range(2):
                conn: sqlite3.Connection | None = None
                try:
                    conn = self._connect()
                    conn.executemany(
                        "INSERT OR REPLACE INTO sem_vectors "
                        "(cache_key, dim, scale, vec_i8, last_access, nbytes) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        rows,
                    )
                    conn.commit()
                    self._evict_if_needed(conn)
                    break
                except sqlite3.DatabaseError:
                    if conn is not None:
                        with contextlib.suppress(Exception):
                            conn.close()
                        conn = None
                    if attempt == 0:
                        self._reset_corrupt_store()
                        continue
                    break
                except Exception:
                    break
                finally:
                    if conn is not None:
                        with contextlib.suppress(Exception):
                            conn.close()


_DISK_STORE_LOCK = threading.Lock()
_DISK_STORES: OrderedDict[tuple[str, int], PersistentSemanticStore] = OrderedDict()


def _get_disk_store(
    cache_dir: Path, *, max_disk_bytes: int = DEFAULT_MAX_DISK_CACHE_BYTES
) -> PersistentSemanticStore:
    key = (str(cache_dir), int(max_disk_bytes))
    with _DISK_STORE_LOCK:
        st = _DISK_STORES.get(key)
        if st is not None:
            _DISK_STORES.move_to_end(key)
            return st
        st = PersistentSemanticStore(cache_dir, max_disk_bytes=max_disk_bytes)
        _DISK_STORES[key] = st
        while len(_DISK_STORES) > 16:
            _DISK_STORES.popitem(last=False)
        return st


def _encode_batch_compat(
    adapter: EncoderAdapter,
    texts: list[str],
    *,
    deadline_monotonic: float | None,
    cancel_event: threading.Event | None,
    is_query: bool = False,
) -> np.ndarray:
    """Invoke adapter.encode_texts while staying compatible with minimal Protocol doubles."""
    kwargs: dict[str, Any] = {"deadline_monotonic": deadline_monotonic}
    try:
        import inspect

        params = inspect.signature(adapter.encode_texts).parameters
        if "cancel_event" in params:
            kwargs["cancel_event"] = cancel_event
        if "is_query" in params:
            kwargs["is_query"] = is_query
    except Exception:
        pass
    return adapter.encode_texts(texts, **kwargs)


def run_optional_semantic_channel(
    *,
    adapter: EncoderAdapter,
    cache: SemanticVectorCache,
    workspace_id: str,
    generation: int,
    query_text: str,
    file_cards: list[tuple[int, str, str, str, str, str]],  # (fid, path, lang, sha, parse, card)
    max_extra: int = 128,
    deadline_monotonic: float | None = None,
    cancel_event: threading.Event | None = None,
    disk_cache_dir: Path | None = None,
    batch_size: int = SEMANTIC_MICROBATCH_SIZE,
    max_disk_cache_bytes: int = DEFAULT_MAX_DISK_CACHE_BYTES,
) -> tuple[list[tuple[int, str, str, str, str, float, int]], dict[str, Any]]:
    """Run bounded microbatched semantic ranking with single-flight dedup & cooperative cancel."""
    stats: dict[str, Any] = {
        "enabled": adapter.available(),
        "tier": adapter.spec.tier,
        "model_id": adapter.spec.model_id,
        "status": "DISABLED",
        "candidates_evaluated": len(file_cards),
        "hits": 0,
        "disk_hits": 0,
        "misses": 0,
        "encoded_count": 0,
        "batches_run": 0,
        "dedup_waits": 0,
        "elapsed_ms": 0.0,
    }
    if not adapter.available() or not query_text.strip() or not file_cards:
        return [], stats
    if cancel_event is not None and cancel_event.is_set():
        stats["status"] = "CANCELLED"
        return [], stats

    t0 = time.perf_counter()
    try:
        # 1. Encode query once per request (deduplicated across identical concurrent queries).
        q_sha = hashlib.sha256(query_text.encode("utf-8", "replace")).hexdigest()
        q_ck = _cache_key(workspace_id, adapter.spec, q_sha)
        q_vec = cache.get(workspace_id, adapter.spec, q_sha)
        if q_vec is None:
            is_leader, q_slot = _SEM_SINGLE_FLIGHT.acquire(workspace_id, q_ck)
            if not is_leader and q_slot is not None:
                stats["dedup_waits"] += 1
                waited_q, ok_q = _SEM_SINGLE_FLIGHT.wait(
                    q_slot, deadline_monotonic=deadline_monotonic, cancel_event=cancel_event
                )
                if ok_q and waited_q is not None:
                    q_vec = waited_q
                    stats["hits"] += 1
            if q_vec is None:
                if cancel_event is not None and cancel_event.is_set():
                    _SEM_SINGLE_FLIGHT.complete(workspace_id, q_ck, q_slot if is_leader else None)
                    stats["status"] = "CANCELLED"
                    stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
                    return [], stats
                if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
                    _SEM_SINGLE_FLIGHT.complete(workspace_id, q_ck, q_slot if is_leader else None)
                    stats["status"] = "TIMEOUT"
                    stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
                    return [], stats
                try:
                    q_mat = _encode_batch_compat(
                        adapter,
                        [query_text],
                        deadline_monotonic=deadline_monotonic,
                        cancel_event=cancel_event,
                        is_query=True,
                    )
                    q_vec = _validate_vector(q_mat[0], adapter.spec)
                    cache.put(workspace_id, adapter.spec, q_sha, q_vec)
                    stats["encoded_count"] += 1
                    _SEM_SINGLE_FLIGHT.complete(
                        workspace_id, q_ck, q_slot if is_leader else None, result=q_vec
                    )
                except BaseException as q_exc:
                    _SEM_SINGLE_FLIGHT.complete(
                        workspace_id, q_ck, q_slot if is_leader else None, error=q_exc
                    )
                    raise

        n_cards = len(file_cards)
        card_vecs: list[np.ndarray | None] = [None] * n_cards
        miss_indices: list[int] = []
        miss_shas: list[str] = []
        miss_c_shas: list[str] = []
        miss_keys: list[str] = []

        for idx, (_fid, _path, _lang, f_sha, _parse, card_text) in enumerate(file_cards):
            if cancel_event is not None and cancel_event.is_set():
                stats["status"] = "CANCELLED"
                stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
                return [], stats
            c_sha = hashlib.sha256(card_text.encode("utf-8", "replace")).hexdigest()
            cached = cache.get(workspace_id, adapter.spec, c_sha, content_sha256=f_sha)
            if cached is not None:
                card_vecs[idx] = cached
                stats["hits"] += 1
            else:
                miss_indices.append(idx)
                miss_shas.append(c_sha)
                miss_c_shas.append(f_sha)
                miss_keys.append(
                    _cache_key(workspace_id, adapter.spec, c_sha, content_sha256=f_sha)
                )

        disk_store: PersistentSemanticStore | None = (
            _get_disk_store(disk_cache_dir, max_disk_bytes=max_disk_cache_bytes)
            if disk_cache_dir is not None
            else None
        )
        disk_hits: dict[str, np.ndarray] = (
            disk_store.get_many(miss_keys, adapter.spec.dim)
            if (disk_store is not None and miss_keys)
            else {}
        )

        pending_items: list[tuple[int, str, str, str, str]] = []
        wait_items: list[tuple[int, str, str, str, _InFlightSlot]] = []
        leader_slots: dict[int, _InFlightSlot | None] = {}
        for idx, c_sha, f_sha, ck in zip(
            miss_indices, miss_shas, miss_c_shas, miss_keys, strict=True
        ):
            dv = disk_hits.get(ck)
            if dv is not None:
                card_vecs[idx] = dv
                cache.put(
                    workspace_id,
                    adapter.spec,
                    c_sha,
                    dv,
                    content_sha256=f_sha,
                    generation=generation,
                    path=file_cards[idx][1],
                )
                stats["hits"] += 1
                stats["disk_hits"] += 1
            else:
                is_ld, sl = _SEM_SINGLE_FLIGHT.acquire(workspace_id, ck)
                if not is_ld and sl is not None:
                    wait_items.append((idx, c_sha, f_sha, ck, sl))
                else:
                    leader_slots[idx] = sl
                    pending_items.append((idx, c_sha, f_sha, ck, file_cards[idx][5]))
                    stats["misses"] += 1

        # 2. Microbatched encoding with cooperative cancel & deadline checks between chunks.
        partial_timeout = False
        cancelled_mid = False
        eff_bs = max(1, min(64, int(batch_size)))
        processed_leader_indices: set[int] = set()
        try:
            for start_b in range(0, len(pending_items), eff_bs):
                if cancel_event is not None and cancel_event.is_set():
                    cancelled_mid = True
                    break
                if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
                    partial_timeout = True
                    break
                chunk = pending_items[start_b : start_b + eff_bs]
                chunk_texts = [it[4] for it in chunk]
                try:
                    mat = _encode_batch_compat(
                        adapter,
                        chunk_texts,
                        deadline_monotonic=deadline_monotonic,
                        cancel_event=cancel_event,
                    )
                except InterruptedError:
                    cancelled_mid = True
                    break
                except TimeoutError:
                    partial_timeout = True
                    break
                stats["batches_run"] += 1
                to_persist: list[tuple[str, np.ndarray]] = []
                for (idx, c_sha, f_sha, ck, _txt), row in zip(chunk, mat, strict=True):
                    vec = _validate_vector(row, adapter.spec)
                    card_vecs[idx] = vec
                    cache.put(
                        workspace_id,
                        adapter.spec,
                        c_sha,
                        vec,
                        content_sha256=f_sha,
                        generation=generation,
                        path=file_cards[idx][1],
                    )
                    _SEM_SINGLE_FLIGHT.complete(
                        workspace_id, ck, leader_slots.get(idx), result=vec
                    )
                    processed_leader_indices.add(idx)
                    if disk_store is not None:
                        to_persist.append((ck, vec))
                if disk_store is not None and to_persist:
                    disk_store.put_many(to_persist)
                stats["encoded_count"] += len(chunk)
        finally:
            # Always release any unfinished single-flight slots without caching partial/failed work.
            for idx, _c_sha, _f_sha, ck, _txt in pending_items:
                if idx not in processed_leader_indices:
                    _SEM_SINGLE_FLIGHT.complete(workspace_id, ck, leader_slots.get(idx))

        if cancelled_mid or (cancel_event is not None and cancel_event.is_set()):
            stats["status"] = "CANCELLED"
            stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
            return [], stats

        # 3. Collect deduplicated vectors completed by sibling concurrent requests.
        for idx, c_sha, f_sha, _ck, sl in wait_items:
            stats["dedup_waits"] += 1
            vec_w, ok_w = _SEM_SINGLE_FLIGHT.wait(
                sl, deadline_monotonic=deadline_monotonic, cancel_event=cancel_event
            )
            if ok_w and vec_w is not None:
                card_vecs[idx] = vec_w
                cache.put(
                    workspace_id,
                    adapter.spec,
                    c_sha,
                    vec_w,
                    content_sha256=f_sha,
                    generation=generation,
                    path=file_cards[idx][1],
                )
                stats["hits"] += 1
            elif deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
                partial_timeout = True
                break

        valid_indices = [i for i, v in enumerate(card_vecs) if v is not None]
        if not valid_indices:
            stats["status"] = "TIMEOUT" if partial_timeout else "OK"
            stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
            return [], stats

        valid_vecs: list[np.ndarray] = [
            vec for vec in (card_vecs[i] for i in valid_indices) if vec is not None
        ]
        card_mat = np.vstack(valid_vecs)
        sims = (card_mat @ q_vec).astype(np.float64, copy=False)
        scored: list[tuple[float, int, str, str, str, str]] = []
        for pos, idx in enumerate(valid_indices):
            sim = float(sims[pos])
            if not math.isfinite(sim):
                continue
            fid, path, lang, sha, parse, _card = file_cards[idx]
            scored.append((sim, fid, path, lang, sha, parse))

        scored.sort(key=lambda t: (-t[0], t[2].encode("utf-8"), t[1]))
        out: list[tuple[int, str, str, str, str, float, int]] = []
        for rank, (sim, fid, path, lang, sha, parse) in enumerate(scored[:max_extra], start=1):
            out.append((fid, path, lang, sha, parse, sim, rank))
        stats["status"] = "PARTIAL_TIMEOUT" if partial_timeout else "OK"
        stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
        return out, stats
    except InterruptedError:
        stats["status"] = "CANCELLED"
        stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
        return [], stats
    except TimeoutError:
        stats["status"] = "TIMEOUT"
        stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
        return [], stats
    except Exception as exc:
        stats["status"] = f"ERROR:{type(exc).__name__}"
        stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
        return [], stats
