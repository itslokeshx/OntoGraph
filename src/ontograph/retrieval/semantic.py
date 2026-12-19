"""Isolated optional Tier 1/2 semantic adapter (zero ML imports on default Tier 0 path)."""

from __future__ import annotations

import hashlib
import math
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

from ontograph.retrieval.diagnostics import redact_text

CARD_VERSION = "card-v1"
DEFAULT_MAX_CACHE_BYTES = 32 * 1024 * 1024  # 32 MiB bounded cache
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


def build_redacted_file_card(
    *,
    path: str,
    language: str,
    symbols: tuple[str, ...] = (),
    routes: tuple[str, ...] = (),
    snippet: str = "",
) -> str:
    """Build deterministic secret-redacted text card for optional semantic encoding."""
    safe_snip = redact_text(snippet)[:600]
    parts = [f"path:{path}", f"lang:{language}"]
    if symbols:
        parts.append("sym:" + " ".join(symbols[:24]))
    if routes:
        parts.append("route:" + " ".join(routes[:12]))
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


def _cache_key(workspace_id: str, spec: EncoderSpec, input_sha256: str) -> str:
    raw = "|".join(
        [
            workspace_id,
            spec.model_id,
            spec.model_digest,
            spec.tokenizer_id,
            CARD_VERSION,
            str(spec.max_tokens),
            spec.normalization,
            spec.pooling,
            spec.dtype,
            input_sha256,
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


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

    def get(self, workspace_id: str, spec: EncoderSpec, input_sha256: str) -> np.ndarray | None:
        key = _cache_key(workspace_id, spec, input_sha256)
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
        generation: int | None = None,
        path: str | None = None,
    ) -> None:
        arr = _validate_vector(vector, spec)
        nbytes = int(arr.nbytes)
        if nbytes > self._max_bytes:
            return
        key = _cache_key(workspace_id, spec, input_sha256)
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
) -> tuple[list[tuple[int, str, str, str, str, float, int]], dict[str, Any]]:
    """Run optional semantic ranking strictly inside budget; returns empty cleanly if disabled."""
    stats: dict[str, Any] = {
        "enabled": adapter.available(),
        "tier": adapter.spec.tier,
        "model_id": adapter.spec.model_id,
        "status": "DISABLED",
        "hits": 0,
        "misses": 0,
        "encoded_count": 0,
        "elapsed_ms": 0.0,
    }
    if not adapter.available() or not query_text.strip() or not file_cards:
        return [], stats

    t0 = time.perf_counter()
    try:
        q_sha = hashlib.sha256(query_text.encode("utf-8", "replace")).hexdigest()
        q_vec = cache.get(workspace_id, adapter.spec, q_sha)
        if q_vec is None:
            q_mat = adapter.encode_texts([query_text], deadline_monotonic=deadline_monotonic)
            q_vec = _validate_vector(q_mat[0], adapter.spec)
            cache.put(workspace_id, adapter.spec, q_sha, q_vec)
            stats["encoded_count"] += 1

        pending_idx: list[int] = []
        pending_cards: list[str] = []
        pending_shas: list[str] = []
        card_vecs: list[np.ndarray | None] = [None] * len(file_cards)

        for idx, (_fid, _path, _lang, _sha, _parse, card_text) in enumerate(file_cards):
            c_sha = hashlib.sha256(card_text.encode("utf-8", "replace")).hexdigest()
            cached = cache.get(workspace_id, adapter.spec, c_sha)
            if cached is not None:
                card_vecs[idx] = cached
                stats["hits"] += 1
            else:
                pending_idx.append(idx)
                pending_cards.append(card_text)
                pending_shas.append(c_sha)
                stats["misses"] += 1

        if pending_cards:
            if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
                stats["status"] = "TIMEOUT"
                stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
                return [], stats
            mat = adapter.encode_texts(pending_cards, deadline_monotonic=deadline_monotonic)
            for idx, c_sha, row in zip(pending_idx, pending_shas, mat, strict=True):
                vec = _validate_vector(row, adapter.spec)
                card_vecs[idx] = vec
                cache.put(
                    workspace_id,
                    adapter.spec,
                    c_sha,
                    vec,
                    generation=generation,
                    path=file_cards[idx][1],
                )
            stats["encoded_count"] += len(pending_cards)

        scored: list[tuple[float, int, str, str, str, str]] = []
        for (fid, path, lang, sha, parse, _card), cvec in zip(file_cards, card_vecs, strict=True):
            if cvec is None:
                continue
            sim = float(np.dot(q_vec, cvec))
            if not math.isfinite(sim):
                continue
            scored.append((sim, fid, path, lang, sha, parse))

        scored.sort(key=lambda t: (-t[0], t[2].encode("utf-8"), t[1]))
        out: list[tuple[int, str, str, str, str, float, int]] = []
        for rank, (sim, fid, path, lang, sha, parse) in enumerate(scored[:max_extra], start=1):
            out.append((fid, path, lang, sha, parse, sim, rank))
        stats["status"] = "OK"
        stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
        return out, stats
    except TimeoutError:
        stats["status"] = "TIMEOUT"
        stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
        return [], stats
    except Exception as exc:
        stats["status"] = f"ERROR:{type(exc).__name__}"
        stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
        return [], stats
