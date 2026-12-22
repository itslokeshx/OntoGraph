"""Atomic, checksummed training checkpoints, RNG restoration, and safe deployment weights."""

from __future__ import annotations

import contextlib
import json
import os
import random
import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.training.schema import sha256_file


class CheckpointMismatchError(ValueError):
    """Raised when resuming from a checkpoint with incompatible schema or dataset hashes."""


def capture_rng_state() -> dict[str, Any]:
    """Capture Python, NumPy, PyTorch CPU, and CUDA RNG states for resumable runs."""
    import torch

    state: dict[str, Any] = {
        "python": random.getstate(),
        "numpy": np.random.get_state(),
        "torch_cpu": torch.get_rng_state(),
    }
    if torch.cuda.is_available():
        state["torch_cuda_all"] = torch.cuda.get_rng_state_all()
    return state


def restore_rng_state(state: Mapping[str, Any] | None) -> None:
    """Restore captured RNG states when compatible with the current device."""
    if not state:
        return
    import torch

    if "python" in state:
        random.setstate(state["python"])
    if "numpy" in state:
        np.random.set_state(state["numpy"])
    if "torch_cpu" in state:
        torch.set_rng_state(state["torch_cpu"])
    if "torch_cuda_all" in state and torch.cuda.is_available():
        with contextlib.suppress(Exception):
            torch.cuda.set_rng_state_all(state["torch_cuda_all"])


def save_checkpoint_atomic(
    state: Mapping[str, Any],
    target_path: Path,
    *,
    temp_dir: Path | None = None,
    keep_backup: bool = True,
) -> dict[str, Any]:
    """Write checkpoint via local temp file + fsync + SHA-256 verification, keeping previous."""
    import torch

    target_path.parent.mkdir(parents=True, exist_ok=True)
    stage_parent = temp_dir if temp_dir is not None else target_path.parent
    stage_parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_name = tempfile.mkstemp(prefix="ontograph_ckpt_", suffix=".pt", dir=str(stage_parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with tmp_path.open("wb") as fh:
            torch.save(dict(state), fh, _use_new_zipfile_serialization=True)
            fh.flush()
            os.fsync(fh.fileno())
        digest = sha256_file(tmp_path)
        size_bytes = tmp_path.stat().st_size

        # Write to destination sibling temp file first so Drive never observes partial writes.
        dest_tmp = target_path.with_suffix(target_path.suffix + ".tmp")
        if tmp_path.parent.resolve() == target_path.parent.resolve():
            tmp_path.replace(dest_tmp)
        else:
            shutil.copy2(tmp_path, dest_tmp)
            tmp_path.unlink(missing_ok=True)
            if sha256_file(dest_tmp) != digest:
                dest_tmp.unlink(missing_ok=True)
                raise OSError(f"Copied checkpoint checksum mismatch for {target_path}")

        if keep_backup and target_path.is_file():
            backup_path = target_path.with_suffix(target_path.suffix + ".prev")
            shutil.copy2(target_path, backup_path)

        os.replace(dest_tmp, target_path)
        sha_path = target_path.with_suffix(target_path.suffix + ".sha256")
        sha_tmp = sha_path.with_suffix(sha_path.suffix + ".tmp")
        sha_tmp.write_text(f"{digest}  {target_path.name}\n", encoding="utf-8")
        os.replace(sha_tmp, sha_path)
        return {
            "path": str(target_path),
            "sha256": digest,
            "size_bytes": size_bytes,
        }
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def load_checkpoint_verified(
    path: Path,
    *,
    expected_hashes: Mapping[str, str] | None = None,
    map_location: str = "cpu",
    verify_sha256: bool = True,
) -> dict[str, Any]:
    """Load and verify a local/Drive training checkpoint (never silently resume stale schemas)."""
    import torch

    if not path.is_file():
        raise FileNotFoundError(f"Checkpoint not found: {path}")
    sha_path = path.with_suffix(path.suffix + ".sha256")
    if verify_sha256 and sha_path.is_file():
        expected = sha_path.read_text(encoding="utf-8").strip().split()[0].lower()
        actual = sha256_file(path)
        if actual != expected:
            raise CheckpointMismatchError(
                f"Checkpoint SHA-256 mismatch for {path.name}: {actual} != {expected}"
            )
    # Full training checkpoints carry optimizer & RNG state; load only verified local files.
    obj = torch.load(path, map_location=map_location, weights_only=False)
    if not isinstance(obj, dict):
        raise CheckpointMismatchError(f"Unexpected checkpoint payload type: {type(obj).__name__}")
    if expected_hashes:
        for key, exp_val in expected_hashes.items():
            got = obj.get(key)
            if got != exp_val:
                raise CheckpointMismatchError(
                    f"Checkpoint {key} mismatch: got {got!r}, expected {exp_val!r}"
                )
    return obj


def save_deployment_weights_safe(
    model_state_dict: Mapping[str, Any],
    out_dir: Path,
    *,
    stem: str = "ontograph_gnn_weights",
) -> dict[str, Any]:
    """Save pickle-free deployment weights (`.npz` always + `.safetensors` when available)."""
    npz_path = out_dir / f"{stem}.npz"
    arrays: dict[str, np.ndarray] = {}
    tensor_meta: list[dict[str, Any]] = []
    for name in sorted(model_state_dict):
        tensor = model_state_dict[name].detach().cpu().contiguous()
        arr = tensor.numpy()
        arrays[name] = arr
        tensor_meta.append(
            {
                "name": name,
                "shape": list(arr.shape),
                "dtype": str(arr.dtype),
            }
        )
    np.savez(npz_path, **arrays)  # type: ignore[arg-type]
    artifacts: dict[str, Any] = {
        "npz_file": npz_path.name,
        "npz_sha256": sha256_file(npz_path),
        "npz_size_bytes": npz_path.stat().st_size,
        "tensors": tensor_meta,
    }
    try:
        from safetensors.torch import save_file

        st_path = out_dir / f"{stem}.safetensors"
        clean_sd = {k: v.detach().cpu().contiguous() for k, v in sorted(model_state_dict.items())}
        save_file(clean_sd, str(st_path))
        artifacts["safetensors_file"] = st_path.name
        artifacts["safetensors_sha256"] = sha256_file(st_path)
        artifacts["safetensors_size_bytes"] = st_path.stat().st_size
    except ImportError:
        artifacts["safetensors_file"] = None
    (out_dir / f"{stem}_tensors.json").write_text(
        json.dumps(artifacts, indent=2, sort_keys=True), encoding="utf-8"
    )
    return artifacts


def load_deployment_weights_safe(
    weights_path: Path,
) -> dict[str, np.ndarray]:
    """Load deployment weights strictly without pickle (`.safetensors` or `.npz`)."""
    suffix = weights_path.suffix.lower()
    if suffix == ".safetensors":
        from safetensors.numpy import load_file

        return dict(load_file(str(weights_path)))
    if suffix == ".npz":
        with np.load(weights_path, allow_pickle=False) as z:
            return {k: z[k].copy() for k in z.files}
    raise ValueError(f"Unsupported safe weights extension {suffix!r} (expected .safetensors/.npz)")
