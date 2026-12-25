"""Optional local-only CPU ONNX Runtime semantic encoder adapter (zero PyTorch, zero network).

Supports standard local quantized/FP32 ONNX text/code embedding bundles placed in
`ONTOGRAPH_SEMANTIC_MODEL_DIR` or `~/.local/share/ontograph/semantic/` containing:
  - `model_quantized.onnx` or `model.onnx`
  - `tokenizer.json` (when `tokenizers` is installed) or `vocab.txt` (WordPiece fallback)
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import re
import time
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.retrieval.semantic import (
    EncoderAdapter,
    EncoderSpec,
    LocalSubwordSemanticAdapter,
)

_WORD_RE = re.compile(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]")


def _default_onnx_model_dir() -> Path | None:
    env_dir = os.environ.get("ONTOGRAPH_SEMANTIC_MODEL_DIR")
    if env_dir:
        p = Path(env_dir).expanduser()
        if p.is_dir():
            return p
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")
    cand = base / "ontograph" / "semantic"
    if cand.is_dir():
        return cand
    return None


def _find_onnx_file(model_dir: Path) -> Path | None:
    for name in ("model_quantized.onnx", "model_int8.onnx", "model.onnx"):
        cand = model_dir / name
        if cand.is_file():
            return cand
    return None


class _SimpleWordPieceTokenizer:
    """Minimal zero-dependency WordPiece fallback when `tokenizers` is unavailable."""

    def __init__(self, vocab_path: Path, max_tokens: int = 256) -> None:
        self._max_tokens = max_tokens
        self._vocab: dict[str, int] = {}
        raw_lines = vocab_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        for idx, line in enumerate(raw_lines):
            tok = line.strip()
            if tok:
                self._vocab[tok] = idx
        self._cls = self._vocab.get("[CLS]", 101)
        self._sep = self._vocab.get("[SEP]", 102)
        self._unk = self._vocab.get("[UNK]", 100)
        self._pad = self._vocab.get("[PAD]", 0)

    def encode_batch(self, texts: list[str]) -> tuple[np.ndarray, np.ndarray]:
        seqs: list[list[int]] = []
        max_len = 2
        for text in texts:
            ids = [self._cls]
            for word in _WORD_RE.findall(text.lower()):
                if len(ids) >= self._max_tokens - 1:
                    break
                if word in self._vocab:
                    ids.append(self._vocab[word])
                    continue
                pos = 0
                wlen = len(word)
                matched_any = False
                while pos < wlen and len(ids) < self._max_tokens - 1:
                    end = wlen
                    found: int | None = None
                    while end > pos:
                        piece = word[pos:end] if pos == 0 else f"##{word[pos:end]}"
                        vid = self._vocab.get(piece)
                        if vid is not None:
                            found = vid
                            break
                        end -= 1
                    if found is None:
                        ids.append(self._unk)
                        break
                    ids.append(found)
                    matched_any = True
                    pos = end
                if not matched_any and len(ids) < self._max_tokens - 1:
                    ids.append(self._unk)
            ids.append(self._sep)
            seqs.append(ids)
            if len(ids) > max_len:
                max_len = len(ids)

        bsz = len(seqs)
        input_ids = np.full((bsz, max_len), self._pad, dtype=np.int64)
        attn_mask = np.zeros((bsz, max_len), dtype=np.int64)
        for i, seq in enumerate(seqs):
            ln = len(seq)
            input_ids[i, :ln] = seq
            attn_mask[i, :ln] = 1
        return input_ids, attn_mask


class OnnxLocalEncoderAdapter:
    """Lazy-loading local ONNX Runtime CPU semantic encoder (strictly offline, zero PyTorch)."""

    def __init__(
        self,
        model_dir: Path | None = None,
        *,
        max_tokens: int = 256,
        cpu_threads: int = 2,
    ) -> None:
        self._model_dir = model_dir if model_dir is not None else _default_onnx_model_dir()
        self._max_tokens = max(32, min(512, int(max_tokens)))
        self._cpu_threads = max(1, min(8, int(cpu_threads)))
        self._session: Any = None
        self._tokenizer: Any = None
        self._onnx_path: Path | None = (
            _find_onnx_file(self._model_dir) if self._model_dir is not None else None
        )
        digest = "unavailable"
        model_id = "onnx-local-unavailable"
        if self._onnx_path is not None and self._model_dir is not None:
            st = self._onnx_path.stat()
            digest = hashlib.sha256(
                f"{self._onnx_path.name}:{st.st_size}:{st.st_mtime_ns}".encode()
            ).hexdigest()[:16]
            model_id = f"onnx:{self._model_dir.name}"
        self.spec = EncoderSpec(
            tier="tier2_onnx",
            model_id=model_id,
            model_digest=digest,
            tokenizer_id="local-tokenizer-v1",
            dim=384,
            max_tokens=self._max_tokens,
            pooling="mean",
            normalization="l2",
            dtype="float32",
        )

    def available(self) -> bool:
        if self._onnx_path is None or self._model_dir is None:
            return False
        if importlib.util.find_spec("onnxruntime") is None:
            return False
        has_tok_json = (self._model_dir / "tokenizer.json").is_file() and (
            importlib.util.find_spec("tokenizers") is not None
        )
        has_vocab = (self._model_dir / "vocab.txt").is_file()
        return has_tok_json or has_vocab

    def _ensure_loaded(self) -> None:
        if self._session is not None and self._tokenizer is not None:
            return
        if not self.available() or self._onnx_path is None or self._model_dir is None:
            raise RuntimeError("Local ONNX semantic encoder is unavailable")
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = self._cpu_threads
        opts.inter_op_num_threads = 1
        self._session = ort.InferenceSession(
            str(self._onnx_path),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        tok_json = self._model_dir / "tokenizer.json"
        if tok_json.is_file() and importlib.util.find_spec("tokenizers") is not None:
            from tokenizers import Tokenizer

            tok = Tokenizer.from_file(str(tok_json))
            tok.enable_truncation(max_length=self._max_tokens)
            tok.enable_padding(pad_id=0, pad_token="[PAD]")
            self._tokenizer = tok
        else:
            self._tokenizer = _SimpleWordPieceTokenizer(
                self._model_dir / "vocab.txt", max_tokens=self._max_tokens
            )
        # Update dim from ONNX output shape when static
        outs = self._session.get_outputs()
        if outs and isinstance(outs[0].shape, list) and len(outs[0].shape) >= 2:
            last_d = outs[0].shape[-1]
            if isinstance(last_d, int) and last_d > 0:
                self.spec = EncoderSpec(
                    tier=self.spec.tier,
                    model_id=self.spec.model_id,
                    model_digest=self.spec.model_digest,
                    tokenizer_id=self.spec.tokenizer_id,
                    dim=last_d,
                    max_tokens=self._max_tokens,
                    pooling="mean",
                    normalization="l2",
                    dtype="float32",
                )

    def encode_texts(
        self, texts: list[str], *, deadline_monotonic: float | None = None
    ) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.spec.dim), dtype=np.float32)
        self._ensure_loaded()
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            raise TimeoutError("ONNX semantic encoding deadline exceeded")

        if isinstance(self._tokenizer, _SimpleWordPieceTokenizer):
            input_ids, attn_mask = self._tokenizer.encode_batch(texts)
        else:
            encs = self._tokenizer.encode_batch(texts)
            input_ids = np.asarray([e.ids for e in encs], dtype=np.int64)
            attn_mask = np.asarray([e.attention_mask for e in encs], dtype=np.int64)

        input_names = {inp.name for inp in self._session.get_inputs()}
        feed: dict[str, np.ndarray] = {"input_ids": input_ids}
        if "attention_mask" in input_names:
            feed["attention_mask"] = attn_mask
        if "token_type_ids" in input_names:
            feed["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)

        raw_out = self._session.run(None, feed)[0]
        arr = np.asarray(raw_out, dtype=np.float32)
        if arr.ndim == 3:
            mask_f = attn_mask.astype(np.float32)[:, :, None]
            denom = np.maximum(np.sum(mask_f, axis=1), 1e-6)
            pooled = np.sum(arr * mask_f, axis=1) / denom
        else:
            pooled = arr
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        normed: np.ndarray = pooled / np.maximum(norms, 1e-9)
        return normed.astype(np.float32, copy=False)


def resolve_local_semantic_adapter(
    *,
    model_dir: Path | None = None,
    allow_subword_fallback: bool = True,
) -> EncoderAdapter:
    """Return local ONNX encoder when installed+configured, else Pure-NumPy subword encoder."""
    onnx_ad = OnnxLocalEncoderAdapter(model_dir=model_dir)
    if onnx_ad.available():
        return onnx_ad
    if allow_subword_fallback:
        return LocalSubwordSemanticAdapter()
    from ontograph.retrieval.semantic import DisabledAdapter

    return DisabledAdapter()


__all__ = [
    "OnnxLocalEncoderAdapter",
    "resolve_local_semantic_adapter",
]
