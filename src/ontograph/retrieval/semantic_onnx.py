"""Optional local-only CPU ONNX Runtime semantic encoder adapter (zero PyTorch, zero auto-network).

Security & correctness invariants:
  - Never downloads models automatically during indexing or MCP serving.
  - Explicit opt-in provisioning (`ontograph setup-semantic`) uses pinned immutable Hugging Face
    commit revisions, independently pinned SHA-256 digests, per-file byte ceilings, cross-process
    locking, staged verification, and atomic activation with rollback.
  - Every load path (`available()` and `_ensure_loaded()`) strictly verifies `manifest.json`,
    pinned file SHA-256 digests, config/tokenizer fingerprints, non-symlink regular files, and
    model-specific pooling/tokenization contracts (`cls` for BGE-small-en-v1.5, `mean` for
    all-MiniLM-L6-v2) with zero silent pooling substitution.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np

from ontograph.config import default_cache_root
from ontograph.errors import WorkspaceSecurityError
from ontograph.inference.contracts import ArtifactVerificationError
from ontograph.retrieval.semantic import (
    EncoderAdapter,
    EncoderSpec,
    LocalSubwordSemanticAdapter,
)
from ontograph.runtime_manager import provisioning_lock

SEMANTIC_MANIFEST_SCHEMA_VERSION = "ontograph-semantic-manifest-v1"
MAX_SEMANTIC_FILE_BYTES = 128 * 1024 * 1024  # 128 MiB hard per-file ceiling
PoolingMode = Literal["cls", "mean"]

_WORD_RE = re.compile(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]")
_FORBIDDEN_SUFFIXES: frozenset[str] = frozenset(
    {".pkl", ".pickle", ".joblib", ".pt", ".pth", ".ckpt", ".bin"}
)
_REQUIRED_BUNDLE_FILES: frozenset[str] = frozenset(
    {
        "model_quantized.onnx",
        "tokenizer.json",
        "vocab.txt",
        "config.json",
        "tokenizer_config.json",
    }
)


@dataclass(frozen=True)
class VerifiedSemanticBundle:
    """Verified local ONNX semantic bundle ready for strictly offline CPU loading."""

    bundle_dir: Path
    model_name: str
    repo_id: str
    revision: str
    license: str
    pooling: PoolingMode
    query_prefix: str
    dim: int
    max_length: int
    do_lower_case: bool
    onnx_path: Path
    model_digest: str
    tokenizer_digest: str
    config_fingerprint: str
    file_sha256: dict[str, str]


SEMANTIC_MODEL_CATALOG: dict[str, dict[str, Any]] = {
    "bge-small-en-v1.5": {
        "repo_id": "Xenova/bge-small-en-v1.5",
        "revision": "ea104dacec62c0de699686887e3f920caeb4f3e3",
        "dir_name": "bge-small-en-v1.5-int8",
        "license": "MIT",
        "dim": 384,
        "pooling": "cls",
        "query_prefix": "Represent this sentence for searching relevant passages: ",
        "max_length": 512,
        "do_lower_case": True,
        "approx_mb": 33,
        "files": {
            "model_quantized.onnx": {
                "remote_path": "onnx/model_quantized.onnx",
                "size": 34_014_426,
                "sha256": "6c9c6101a956d62dfb5e7190c538226c0c5bb9cb27b651234b6df063ee7dbfe4",
            },
            "tokenizer.json": {
                "remote_path": "tokenizer.json",
                "size": 711_396,
                "sha256": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
            },
            "vocab.txt": {
                "remote_path": "vocab.txt",
                "size": 231_508,
                "sha256": "07eced375cec144d27c900241f3e339478dec958f92fddbc551f295c992038a3",
            },
            "config.json": {
                "remote_path": "config.json",
                "size": 683,
                "sha256": "fa73f90bf92c8cace1fbcb709626306f2bdbc9ea3e5b5f94b440df9b6aa56350",
            },
            "tokenizer_config.json": {
                "remote_path": "tokenizer_config.json",
                "size": 366,
                "sha256": "9261e7d79b44c8195c1cada2b453e55b00aeb81e907a6664974b4d7776172ab3",
            },
        },
    },
    "all-MiniLM-L6-v2": {
        "repo_id": "Xenova/all-MiniLM-L6-v2",
        "revision": "751bff37182d3f1213fa05d7196b954e230abad9",
        "dir_name": "all-MiniLM-L6-v2-int8",
        "license": "Apache-2.0",
        "dim": 384,
        "pooling": "mean",
        "query_prefix": "",
        "max_length": 256,
        "do_lower_case": True,
        "approx_mb": 23,
        "files": {
            "model_quantized.onnx": {
                "remote_path": "onnx/model_quantized.onnx",
                "size": 22_972_370,
                "sha256": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
            },
            "tokenizer.json": {
                "remote_path": "tokenizer.json",
                "size": 711_661,
                "sha256": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0",
            },
            "vocab.txt": {
                "remote_path": "vocab.txt",
                "size": 231_508,
                "sha256": "07eced375cec144d27c900241f3e339478dec958f92fddbc551f295c992038a3",
            },
            "config.json": {
                "remote_path": "config.json",
                "size": 650,
                "sha256": "7135149f7cffa1a573466c6e4d8423ed73b62fd2332c575bf738a0d033f70df7",
            },
            "tokenizer_config.json": {
                "remote_path": "tokenizer_config.json",
                "size": 366,
                "sha256": "9261e7d79b44c8195c1cada2b453e55b00aeb81e907a6664974b4d7776172ab3",
            },
        },
    },
}


def _pinned_download_url(repo_id: str, revision: str, remote_path: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError(f"Refusing non-immutable revision pin: {revision!r}")
    return f"https://huggingface.co/{repo_id}/resolve/{revision}/{remote_path}"


def _sha256_regular_file(root: Path, filename: str, *, max_bytes: int) -> tuple[str, int]:
    if (
        not filename
        or "\x00" in filename
        or "/" in filename
        or "\\" in filename
        or filename in (".", "..")
        or Path(filename).is_absolute()
    ):
        raise ArtifactVerificationError(f"Unsafe semantic bundle filename: {filename!r}")
    if Path(filename).suffix.lower() in _FORBIDDEN_SUFFIXES:
        raise ArtifactVerificationError(f"Forbidden pickle/checkpoint file: {filename!r}")
    candidate = root / filename
    if not candidate.resolve().is_relative_to(root):
        raise ArtifactVerificationError(f"Semantic file escapes bundle root: {filename!r}")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(candidate, flags)
    except OSError as exc:
        raise ArtifactVerificationError(
            f"Cannot safely open semantic file {filename!r}: {exc}"
        ) from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ArtifactVerificationError(f"Non-regular semantic file rejected: {filename!r}")
        if st.st_size > max_bytes:
            raise ArtifactVerificationError(
                f"Semantic file {filename!r} exceeds size cap ({st.st_size} > {max_bytes})"
            )
        h = hashlib.sha256()
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ArtifactVerificationError(
                    f"Semantic file {filename!r} grew past size cap ({total} > {max_bytes})"
                )
            h.update(chunk)
        return h.hexdigest(), total
    finally:
        os.close(fd)


def _safe_read_json(root: Path, filename: str, *, max_bytes: int = 512 * 1024) -> dict[str, Any]:
    _sha256_regular_file(root, filename, max_bytes=max_bytes)
    try:
        doc = json.loads((root / filename).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArtifactVerificationError(f"Invalid JSON in {filename!r}: {exc}") from exc
    if not isinstance(doc, dict):
        raise ArtifactVerificationError(f"Expected JSON object in {filename!r}")
    return doc


def compute_semantic_config_fingerprint(
    *,
    config_sha256: str,
    tokenizer_config_sha256: str,
    pooling: str,
    dim: int,
    query_prefix: str,
    max_length: int,
) -> str:
    payload = json.dumps(
        {
            "config_sha256": config_sha256,
            "tokenizer_config_sha256": tokenizer_config_sha256,
            "pooling": pooling,
            "dim": int(dim),
            "query_prefix": query_prefix,
            "max_length": int(max_length),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def verify_semantic_model_bundle(
    model_dir: Path,
    *,
    expected_model: str | None = None,
) -> VerifiedSemanticBundle:
    """Strictly verify local ONNX semantic bundle manifest, pinned hashes, and model config."""
    raw_dir = str(model_dir)
    if not raw_dir or "\x00" in raw_dir:
        raise ArtifactVerificationError("Empty or NUL-containing semantic model directory")
    if not model_dir.exists():
        raise ArtifactVerificationError(f"Semantic model directory does not exist: {model_dir}")
    lst = os.lstat(model_dir)
    if stat.S_ISLNK(lst.st_mode) or not stat.S_ISDIR(lst.st_mode):
        raise ArtifactVerificationError(
            f"Refusing non-directory or symlinked semantic model dir: {model_dir}"
        )
    root = model_dir.resolve(strict=True)
    for entry in root.iterdir():
        if entry.is_symlink():
            raise ArtifactVerificationError(
                f"Refusing symlink inside semantic bundle: {entry.name!r}"
            )
        if entry.suffix.lower() in _FORBIDDEN_SUFFIXES:
            raise ArtifactVerificationError(
                f"Forbidden pickle/checkpoint file in semantic bundle: {entry.name!r}"
            )

    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise ArtifactVerificationError(
            f"Semantic bundle missing required manifest.json in {root}"
        )
    mf = _safe_read_json(root, "manifest.json")
    if mf.get("schema_version") != SEMANTIC_MANIFEST_SCHEMA_VERSION:
        raise ArtifactVerificationError(
            f"Invalid semantic manifest schema_version: {mf.get('schema_version')!r}"
        )

    model_name = str(mf.get("model") or "")
    if not model_name:
        raise ArtifactVerificationError("Semantic manifest missing 'model' identifier")
    if expected_model is not None and model_name != expected_model:
        raise ArtifactVerificationError(
            f"Semantic bundle model mismatch: got {model_name!r}, expected {expected_model!r}"
        )

    pooling_raw = str(mf.get("pooling") or "")
    if pooling_raw not in ("cls", "mean"):
        raise ArtifactVerificationError(
            f"Unsupported or missing semantic pooling mode: {pooling_raw!r} (expected 'cls'|'mean')"
        )
    pooling: PoolingMode = "cls" if pooling_raw == "cls" else "mean"

    revision = str(mf.get("revision") or "")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ArtifactVerificationError(
            f"Semantic manifest missing pinned 40-char revision: {revision!r}"
        )

    dim = int(mf.get("dim") or 0)
    if dim <= 0 or dim > 4096:
        raise ArtifactVerificationError(f"Invalid semantic embedding dimension: {dim}")

    max_length = int(mf.get("max_length") or 0)
    if max_length < 32 or max_length > 2048:
        raise ArtifactVerificationError(f"Invalid semantic max_length: {max_length}")

    query_prefix = str(mf.get("query_prefix") or "")
    manifest_sha = mf.get("sha256")
    if not isinstance(manifest_sha, dict) or not manifest_sha:
        raise ArtifactVerificationError("Semantic manifest missing 'sha256' file digest map")

    catalog_spec = SEMANTIC_MODEL_CATALOG.get(model_name)
    if catalog_spec is not None:
        if revision != str(catalog_spec["revision"]):
            raise ArtifactVerificationError(
                f"Revision mismatch for {model_name!r}: {revision} != {catalog_spec['revision']}"
            )
        if pooling != str(catalog_spec["pooling"]):
            raise ArtifactVerificationError(
                f"Pooling mismatch for {model_name!r}: {pooling!r} != {catalog_spec['pooling']!r}"
            )
        if dim != int(catalog_spec["dim"]):
            raise ArtifactVerificationError(
                f"Dimension mismatch for {model_name!r}: {dim} != {catalog_spec['dim']}"
            )
        if query_prefix != str(catalog_spec["query_prefix"]):
            raise ArtifactVerificationError(f"Query prefix mismatch for {model_name!r}")
        required_files = set(catalog_spec["files"].keys())
    else:
        required_files = set(_REQUIRED_BUNDLE_FILES)

    missing_req = sorted(required_files - set(manifest_sha.keys()))
    if missing_req:
        raise ArtifactVerificationError(f"Semantic manifest missing required files: {missing_req}")

    actual_sha: dict[str, str] = {}
    for fname, expected_mf_sha in sorted(manifest_sha.items()):
        if not isinstance(expected_mf_sha, str) or not re.fullmatch(
            r"[0-9a-f]{64}", expected_mf_sha
        ):
            raise ArtifactVerificationError(f"Invalid SHA-256 entry in manifest for {fname!r}")
        max_b = MAX_SEMANTIC_FILE_BYTES
        if catalog_spec is not None and fname in catalog_spec["files"]:
            max_b = int(catalog_spec["files"][fname]["size"])
        got_sha, got_size = _sha256_regular_file(root, str(fname), max_bytes=max_b)
        if got_sha != expected_mf_sha:
            raise ArtifactVerificationError(
                f"Semantic file SHA-256 mismatch for {fname!r}: "
                f"expected {expected_mf_sha[:12]}..., got {got_sha[:12]}..."
            )
        if catalog_spec is not None and fname in catalog_spec["files"]:
            pinned_sha = str(catalog_spec["files"][fname]["sha256"])
            pinned_size = int(catalog_spec["files"][fname]["size"])
            if got_sha != pinned_sha:
                raise ArtifactVerificationError(
                    f"Catalog pinned SHA-256 mismatch for {fname!r}: "
                    f"expected {pinned_sha[:12]}..., got {got_sha[:12]}..."
                )
            if got_size != pinned_size:
                raise ArtifactVerificationError(
                    f"Catalog pinned size mismatch for {fname!r}: {got_size} != {pinned_size}"
                )
        actual_sha[str(fname)] = got_sha

    cfg_doc = _safe_read_json(root, "config.json")
    tok_cfg_doc = _safe_read_json(root, "tokenizer_config.json")
    if int(cfg_doc.get("hidden_size", -1)) != dim:
        raise ArtifactVerificationError(
            f"config.json hidden_size ({cfg_doc.get('hidden_size')}) != manifest dim ({dim})"
        )
    do_lower_case = bool(tok_cfg_doc.get("do_lower_case", True))

    expected_cfg_fp = compute_semantic_config_fingerprint(
        config_sha256=actual_sha["config.json"],
        tokenizer_config_sha256=actual_sha["tokenizer_config.json"],
        pooling=pooling,
        dim=dim,
        query_prefix=query_prefix,
        max_length=max_length,
    )
    if str(mf.get("config_fingerprint") or "") != expected_cfg_fp:
        raise ArtifactVerificationError("Semantic manifest config_fingerprint mismatch")

    model_digest = actual_sha["model_quantized.onnx"]
    if str(mf.get("model_digest") or "") != model_digest:
        raise ArtifactVerificationError("Semantic manifest model_digest mismatch")

    tokenizer_digest = actual_sha.get("tokenizer.json") or actual_sha["vocab.txt"]
    if str(mf.get("tokenizer_digest") or "") != tokenizer_digest:
        raise ArtifactVerificationError("Semantic manifest tokenizer_digest mismatch")

    return VerifiedSemanticBundle(
        bundle_dir=root,
        model_name=model_name,
        repo_id=str(mf.get("repo_id") or ""),
        revision=revision,
        license=str(mf.get("license") or ""),
        pooling=pooling,
        query_prefix=query_prefix,
        dim=dim,
        max_length=max_length,
        do_lower_case=do_lower_case,
        onnx_path=root / "model_quantized.onnx",
        model_digest=model_digest,
        tokenizer_digest=tokenizer_digest,
        config_fingerprint=expected_cfg_fp,
        file_sha256=actual_sha,
    )


def _default_onnx_model_dir() -> Path | None:
    env_dir = os.environ.get("ONTOGRAPH_SEMANTIC_MODEL_DIR")
    if env_dir:
        p = Path(env_dir).expanduser()
        if p.is_dir():
            return p
    cache_models = default_cache_root() / "models"
    for key in ("bge-small-en-v1.5", "all-MiniLM-L6-v2"):
        cand = cache_models / str(SEMANTIC_MODEL_CATALOG[key]["dir_name"])
        if cand.is_dir() and (cand / "manifest.json").is_file():
            return cand
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")
    legacy = base / "ontograph" / "semantic"
    if legacy.is_dir() and (legacy / "manifest.json").is_file():
        return legacy
    return None


def _download_verified_file(
    url: str,
    dest_path: Path,
    *,
    expected_sha256: str,
    expected_size: int,
) -> tuple[str, int]:
    if not url.startswith("https://"):
        raise ValueError(f"Refusing non-HTTPS semantic model URL: {url}")
    if expected_size <= 0 or expected_size > MAX_SEMANTIC_FILE_BYTES:
        raise ValueError(f"Unsafe expected size {expected_size} for {dest_path.name}")
    req = urllib.request.Request(url, headers={"User-Agent": "ontograph-mcp/2.0"})
    h = hashlib.sha256()
    total = 0
    with urllib.request.urlopen(req, timeout=120) as resp, dest_path.open("wb") as fh:
        while True:
            buf = resp.read(1 << 16)
            if not buf:
                break
            total += len(buf)
            if total > expected_size:
                raise ArtifactVerificationError(
                    f"Download for {dest_path.name!r} exceeded pinned size "
                    f"({total} > {expected_size})"
                )
            h.update(buf)
            fh.write(buf)
    got_sha = h.hexdigest()
    if total != expected_size:
        raise ArtifactVerificationError(
            f"Download size mismatch for {dest_path.name!r}: {total} != {expected_size}"
        )
    if got_sha != expected_sha256:
        raise ArtifactVerificationError(
            f"Download SHA-256 mismatch for {dest_path.name!r}: "
            f"expected {expected_sha256[:12]}..., got {got_sha[:12]}..."
        )
    return got_sha, total


def install_semantic_model(
    model_name: str = "bge-small-en-v1.5",
    *,
    source_dir: Path | str | None = None,
    target_dir: Path | None = None,
    dry_run: bool = False,
    verify_only: bool = False,
) -> dict[str, Any]:
    """Explicit opt-in installer for a verified local MIT/Apache quantized CPU ONNX encoder.

    Never called automatically during indexing or MCP serving.
    """
    if model_name not in SEMANTIC_MODEL_CATALOG:
        allowed = ", ".join(sorted(SEMANTIC_MODEL_CATALOG))
        raise ValueError(f"Unsupported semantic model {model_name!r}; choose from: {allowed}")
    spec = SEMANTIC_MODEL_CATALOG[model_name]
    dest = (
        target_dir.expanduser()
        if target_dir is not None
        else (default_cache_root() / "models" / str(spec["dir_name"]))
    )
    if dest.exists() and dest.is_symlink():
        raise WorkspaceSecurityError(f"Refusing symlinked semantic destination: {dest}")
    ort_installed = importlib.util.find_spec("onnxruntime") is not None
    tok_installed = importlib.util.find_spec("tokenizers") is not None
    files_meta: dict[str, dict[str, Any]] = dict(spec["files"])

    if verify_only:
        try:
            vb = verify_semantic_model_bundle(dest, expected_model=model_name)
            return {
                "ok": True,
                "model": vb.model_name,
                "revision": vb.revision,
                "license": vb.license,
                "pooling": vb.pooling,
                "dim": vb.dim,
                "target_dir": str(dest),
                "verify_only": True,
                "checksums_verified": True,
                "config_fingerprint": vb.config_fingerprint,
                "model_digest": vb.model_digest,
                "tokenizer_digest": vb.tokenizer_digest,
                "onnxruntime_installed": ort_installed,
                "tokenizers_installed": tok_installed,
                "sha256": vb.file_sha256,
            }
        except Exception as exc:
            return {
                "ok": False,
                "model": model_name,
                "revision": spec["revision"],
                "license": spec["license"],
                "target_dir": str(dest),
                "verify_only": True,
                "checksums_verified": False,
                "error": str(exc),
                "onnxruntime_installed": ort_installed,
                "tokenizers_installed": tok_installed,
            }

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "model": model_name,
            "repo_id": spec["repo_id"],
            "revision": spec["revision"],
            "license": spec["license"],
            "pooling": spec["pooling"],
            "query_prefix": spec["query_prefix"],
            "dim": spec["dim"],
            "max_length": spec["max_length"],
            "approx_mb": spec["approx_mb"],
            "target_dir": str(dest),
            "source_dir": str(source_dir) if source_dir is not None else None,
            "files": sorted(files_meta.keys()),
            "pinned_sha256": {k: v["sha256"] for k, v in sorted(files_meta.items())},
            "onnxruntime_installed": ort_installed,
            "tokenizers_installed": tok_installed,
        }

    dest.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(dest.parent, 0o700)

    with provisioning_lock(dest.parent, lock_name=f".{dest.name}.lock"):
        if dest.exists() and dest.is_symlink():
            raise WorkspaceSecurityError(f"Refusing symlinked semantic destination: {dest}")
        with tempfile.TemporaryDirectory(prefix=".ontograph-sem-", dir=dest.parent) as td:
            stage = Path(td) / dest.name
            stage.mkdir(parents=True, exist_ok=True)
            checksums: dict[str, str] = {}
            sizes: dict[str, int] = {}

            if source_dir is not None:
                raw_src = str(source_dir)
                if (
                    "://" in raw_src
                    or re.match(r"^[A-Za-z][A-Za-z0-9+.-]{1,15}:/", raw_src)
                    or "\x00" in raw_src
                ):
                    raise WorkspaceSecurityError("Remote URLs are forbidden in --from")
                src_path = Path(source_dir)
                if not src_path.is_dir() or src_path.is_symlink():
                    raise WorkspaceSecurityError(f"Invalid local semantic source dir: {src_path}")
                src_root = src_path.resolve(strict=True)
                for fname, fmeta in sorted(files_meta.items()):
                    got_sha, got_size = _sha256_regular_file(
                        src_root, fname, max_bytes=int(fmeta["size"])
                    )
                    if got_sha != str(fmeta["sha256"]) or got_size != int(fmeta["size"]):
                        raise ArtifactVerificationError(
                            f"Local semantic file {fname!r} failed pinned SHA-256/size verification"
                        )
                    shutil.copy2(src_root / fname, stage / fname)
                    checksums[fname] = got_sha
                    sizes[fname] = got_size
            else:
                for fname, fmeta in sorted(files_meta.items()):
                    url = _pinned_download_url(
                        str(spec["repo_id"]),
                        str(spec["revision"]),
                        str(fmeta["remote_path"]),
                    )
                    got_sha, got_size = _download_verified_file(
                        url,
                        stage / fname,
                        expected_sha256=str(fmeta["sha256"]),
                        expected_size=int(fmeta["size"]),
                    )
                    checksums[fname] = got_sha
                    sizes[fname] = got_size

            cfg_fp = compute_semantic_config_fingerprint(
                config_sha256=checksums["config.json"],
                tokenizer_config_sha256=checksums["tokenizer_config.json"],
                pooling=str(spec["pooling"]),
                dim=int(spec["dim"]),
                query_prefix=str(spec["query_prefix"]),
                max_length=int(spec["max_length"]),
            )
            manifest_doc = {
                "schema_version": SEMANTIC_MANIFEST_SCHEMA_VERSION,
                "model": model_name,
                "repo_id": spec["repo_id"],
                "revision": spec["revision"],
                "license": spec["license"],
                "pooling": spec["pooling"],
                "query_prefix": spec["query_prefix"],
                "dim": spec["dim"],
                "max_length": spec["max_length"],
                "model_digest": checksums["model_quantized.onnx"],
                "tokenizer_digest": checksums["tokenizer.json"],
                "config_fingerprint": cfg_fp,
                "installed_at": time.time(),
                "sizes": sizes,
                "sha256": checksums,
            }
            (stage / "manifest.json").write_text(
                json.dumps(manifest_doc, indent=2, sort_keys=True), encoding="utf-8"
            )
            # Strictly verify complete staged bundle before atomic swap.
            vb = verify_semantic_model_bundle(stage, expected_model=model_name)
            for f in stage.iterdir():
                if f.is_file():
                    with contextlib.suppress(OSError):
                        os.chmod(f, 0o600)

            old = dest.parent / f".{dest.name}.prev"
            if old.exists():
                shutil.rmtree(old)
            if dest.exists():
                os.replace(dest, old)
            try:
                os.replace(stage, dest)
            except Exception:
                if old.exists() and not dest.exists():
                    os.replace(old, dest)
                raise
            if old.exists():
                shutil.rmtree(old)

    return {
        "ok": True,
        "model": vb.model_name,
        "revision": vb.revision,
        "license": vb.license,
        "pooling": vb.pooling,
        "dim": vb.dim,
        "target_dir": str(dest),
        "config_fingerprint": vb.config_fingerprint,
        "model_digest": vb.model_digest,
        "tokenizer_digest": vb.tokenizer_digest,
        "sizes": sizes,
        "sha256": vb.file_sha256,
        "onnxruntime_installed": ort_installed,
        "tokenizers_installed": tok_installed,
    }


def pool_and_normalize_embeddings(
    raw_out: Any,
    attention_mask: np.ndarray,
    *,
    pooling: PoolingMode,
    expected_dim: int,
) -> np.ndarray:
    """Apply explicit verified pooling (`cls` or `mean`), shape/finiteness checks, and L2 norm."""
    if pooling not in ("cls", "mean"):
        raise ValueError(f"Unsupported pooling mode: {pooling!r}")
    arr = np.asarray(raw_out, dtype=np.float32)
    batch_size = int(attention_mask.shape[0])
    if arr.ndim == 3:
        if arr.shape[0] != batch_size or arr.shape[1] != attention_mask.shape[1]:
            raise ValueError(
                f"Unexpected 3D ONNX output shape {arr.shape} for mask {attention_mask.shape}"
            )
        if pooling == "cls":
            pooled = arr[:, 0, :]
        else:
            mask_f = attention_mask.astype(np.float32)[:, :, None]
            denom = np.maximum(np.sum(mask_f, axis=1), 1e-6)
            pooled = np.sum(arr * mask_f, axis=1) / denom
    elif arr.ndim == 2:
        if arr.shape[0] != batch_size:
            raise ValueError(
                f"Unexpected 2D ONNX output batch {arr.shape[0]} != expected {batch_size}"
            )
        pooled = arr
    else:
        raise ValueError(f"Unexpected ONNX output rank {arr.ndim}; expected 2D or 3D")

    if pooled.shape[1] != expected_dim:
        raise ValueError(
            f"ONNX output dim mismatch: got {pooled.shape[1]}, expected {expected_dim}"
        )
    if not np.all(np.isfinite(pooled)):
        raise ValueError("ONNX encoder produced non-finite (NaN/Inf) embedding values")

    norms = np.linalg.norm(pooled, axis=1, keepdims=True)
    if not np.all(np.isfinite(norms)):
        raise ValueError("ONNX encoder produced non-finite embedding norms")
    normed: np.ndarray = pooled / np.maximum(norms, 1e-9)
    return normed.astype(np.float32, copy=False)


class _SimpleWordPieceTokenizer:
    """Minimal zero-dependency WordPiece fallback when `tokenizers` is unavailable."""

    def __init__(
        self, vocab_path: Path, max_tokens: int = 256, *, do_lower_case: bool = True
    ) -> None:
        self._max_tokens = max_tokens
        self._do_lower_case = do_lower_case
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
            proc = text.lower() if self._do_lower_case else text
            ids = [self._cls]
            for word in _WORD_RE.findall(proc):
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
    """Lazy-loading verified local ONNX Runtime CPU semantic encoder (offline, zero PyTorch)."""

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
        self._load_lock = threading.Lock()
        self._verified: VerifiedSemanticBundle | None = None
        self._verification_error: str | None = None

        if self._model_dir is not None and self._model_dir.is_dir():
            try:
                self._verified = verify_semantic_model_bundle(self._model_dir)
            except Exception as exc:
                self._verification_error = str(exc)

        if self._verified is not None:
            eff_max = min(self._max_tokens, self._verified.max_length)
            self._max_tokens = eff_max
            self.spec = EncoderSpec(
                tier="tier2_onnx",
                model_id=f"onnx:{self._verified.model_name}@{self._verified.revision[:12]}",
                model_digest=self._verified.model_digest[:16],
                tokenizer_id=f"tok:{self._verified.tokenizer_digest[:16]}",
                dim=self._verified.dim,
                max_tokens=eff_max,
                pooling=self._verified.pooling,
                normalization="l2",
                dtype="float32",
            )
        else:
            self.spec = EncoderSpec(
                tier="tier2_onnx",
                model_id="onnx-local-unavailable",
                model_digest="unavailable",
                tokenizer_id="unavailable",
                dim=384,
                max_tokens=self._max_tokens,
                pooling="mean",
                normalization="l2",
                dtype="float32",
            )

    @property
    def verification_error(self) -> str | None:
        return self._verification_error

    def available(self) -> bool:
        if self._model_dir is None or self._verified is None:
            return False
        if importlib.util.find_spec("onnxruntime") is None:
            return False
        has_tok_json = (self._verified.bundle_dir / "tokenizer.json").is_file() and (
            importlib.util.find_spec("tokenizers") is not None
        )
        has_vocab = (self._verified.bundle_dir / "vocab.txt").is_file()
        return has_tok_json or has_vocab

    def _ensure_loaded(self) -> None:
        if self._session is not None and self._tokenizer is not None:
            return
        with self._load_lock:
            if self._session is not None and self._tokenizer is not None:
                return
            if self._model_dir is None:
                raise ArtifactVerificationError(
                    "No local ONNX semantic model directory configured"
                )
            # Strictly re-verify bundle integrity on the load path before initializing ORT.
            verified = verify_semantic_model_bundle(self._model_dir)
            self._verified = verified
            if importlib.util.find_spec("onnxruntime") is None:
                raise RuntimeError("Optional `onnxruntime` is not installed")
            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = self._cpu_threads
            opts.inter_op_num_threads = 1
            session = ort.InferenceSession(
                str(verified.onnx_path),
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            outs = session.get_outputs()
            if outs and isinstance(outs[0].shape, list) and len(outs[0].shape) >= 2:
                last_d = outs[0].shape[-1]
                if isinstance(last_d, int) and last_d > 0 and last_d != verified.dim:
                    raise ArtifactVerificationError(
                        f"ONNX model output dim ({last_d}) != verified manifest dim "
                        f"({verified.dim})"
                    )

            tok_json = verified.bundle_dir / "tokenizer.json"
            if tok_json.is_file() and importlib.util.find_spec("tokenizers") is not None:
                from tokenizers import Tokenizer

                tok = Tokenizer.from_file(str(tok_json))
                tok.enable_truncation(max_length=self._max_tokens)
                tok.enable_padding(pad_id=0, pad_token="[PAD]")
                tokenizer: Any = tok
            else:
                tokenizer = _SimpleWordPieceTokenizer(
                    verified.bundle_dir / "vocab.txt",
                    max_tokens=self._max_tokens,
                    do_lower_case=verified.do_lower_case,
                )

            self._session = session
            self._tokenizer = tokenizer

    def encode_texts(
        self,
        texts: list[str],
        *,
        deadline_monotonic: float | None = None,
        cancel_event: threading.Event | None = None,
        is_query: bool = False,
    ) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.spec.dim), dtype=np.float32)
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("ONNX semantic encoding cancelled")
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            raise TimeoutError("ONNX semantic encoding deadline exceeded")
        self._ensure_loaded()
        assert self._verified is not None
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("ONNX semantic encoding cancelled")
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            raise TimeoutError("ONNX semantic encoding deadline exceeded")

        prep_texts = (
            [f"{self._verified.query_prefix}{t}" for t in texts]
            if (is_query and self._verified.query_prefix)
            else texts
        )
        if isinstance(self._tokenizer, _SimpleWordPieceTokenizer):
            input_ids, attn_mask = self._tokenizer.encode_batch(prep_texts)
        else:
            encs = self._tokenizer.encode_batch(prep_texts)
            input_ids = np.asarray([e.ids for e in encs], dtype=np.int64)
            attn_mask = np.asarray([e.attention_mask for e in encs], dtype=np.int64)

        input_names = {inp.name for inp in self._session.get_inputs()}
        feed: dict[str, np.ndarray] = {"input_ids": input_ids}
        if "attention_mask" in input_names:
            feed["attention_mask"] = attn_mask
        if "token_type_ids" in input_names:
            feed["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)

        raw_out = self._session.run(None, feed)[0]
        return pool_and_normalize_embeddings(
            raw_out,
            attn_mask,
            pooling=self._verified.pooling,
            expected_dim=self._verified.dim,
        )


def resolve_local_semantic_adapter(
    *,
    model_dir: Path | None = None,
    allow_subword_fallback: bool = True,
    cpu_threads: int = 2,
) -> EncoderAdapter:
    """Return verified local ONNX encoder when installed+verified, else Pure-NumPy subword."""
    onnx_ad = OnnxLocalEncoderAdapter(model_dir=model_dir, cpu_threads=cpu_threads)
    if onnx_ad.available():
        return onnx_ad
    if allow_subword_fallback:
        return LocalSubwordSemanticAdapter()
    from ontograph.retrieval.semantic import DisabledAdapter

    return DisabledAdapter()


__all__ = [
    "MAX_SEMANTIC_FILE_BYTES",
    "SEMANTIC_MANIFEST_SCHEMA_VERSION",
    "SEMANTIC_MODEL_CATALOG",
    "OnnxLocalEncoderAdapter",
    "PoolingMode",
    "VerifiedSemanticBundle",
    "compute_semantic_config_fingerprint",
    "install_semantic_model",
    "pool_and_normalize_embeddings",
    "resolve_local_semantic_adapter",
    "verify_semantic_model_bundle",
]
