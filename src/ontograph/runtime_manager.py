"""Runtime & verified local model bundle management (stdlib-only, zero dev paths)."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import venv
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from ontograph.errors import WorkspaceSecurityError
from ontograph.inference.artifacts import (
    verify_compact_gnn_bundle,
    verify_lightgbm_bundle,
)
from ontograph.inference.config import (
    DEFAULT_COMPACT_GNN_BUNDLE_REL,
    DEFAULT_LIGHTGBM_BUNDLE_REL,
    DEFAULT_MAX_ARTIFACT_BYTES,
    InferenceConfig,
    resolve_compact_gnn_bundle_dir,
    resolve_lightgbm_bundle_dir,
)
from ontograph.inference.contracts import ArtifactVerificationError

RuntimeTier = Literal["light", "lightgbm", "ml-cpu"]
PYTORCH_CPU_INDEX_URL = "https://download.pytorch.org/whl/cpu"
PINNED_LIGHTGBM_SPEC = "lightgbm==4.7.0"
PINNED_ML_CPU_SPECS: tuple[str, ...] = (
    "torch==2.16.0+cpu",
    "lightgbm==4.7.0",
    "safetensors==0.8.0",
    "pyyaml==6.0.5",
)
_PIN_RE = re.compile(r"^[A-Za-z0-9_.-]+==[A-Za-z0-9_.+-]+$")
_URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]{1,15}:/")


def _looks_like_remote_url(raw: str) -> bool:
    return "://" in raw or bool(_URL_SCHEME_RE.match(raw.strip()))

# Pinned expected SHA-256 digests from frozen `artifacts/models/compact_typed_s42_full_v1/`.
FROZEN_COMPACT_GNN_FILE_SHA256: dict[str, str] = {
    "gnn_config.json": "af2e327b9d5d6fa0cb09f5c4856905b669f491ae4a9a8e8ae1ab09972a47d3c3",
    "gnn_feature_schema.json": "9d364e513f77a9709a21751257376fb64dcac40f734eee781fa392469c775bda",
    "gnn_model_manifest.json": "7b776c5718b3dc34fe898843c8716c7550a67e7d6b8806c8be429d3487842d0a",
    "gnn_preprocessing.json": "3e0ce67d8c80374ee35388facebec55f3238bfe7782aef09948437f4daa90823",
    "gnn_training_history.json": "46cc2491ef876376eb7972e2d426cf95999682b63841e082a86e74fe5638eceb",
    "gnn_validation_metrics.json": (
        "bd9bb4a59809fd5e2d2507287167286fb1dce5e74785604efb1cb8a2479fa84b"
    ),
    "ontograph_compact.npz": "b9be7bbd6239f129db46933952f4eea0f999bd2e15068fd30f60eac83eb67640",
    "ontograph_compact.safetensors": (
        "5a575673d85283d09fd8826fd4c68da46546ae50e56e6438661c5ed9969ea5a8"
    ),
    "ontograph_compact_tensors.json": (
        "8a6c53166795ef6085ba719bdce937e138578b6d3a63620ef050404a97d23ef4"
    ),
}
BUNDLED_COMPACT_GNN_FILE_SHA256: dict[str, str] = {
    "LICENSE_MODEL": "22349c69750d95432ccb831fc5dddade98ff39ded63e7b2816c2c27fd42cb307",
    "MODEL_CARD.md": "3bab9f1aef1730bb7355c41e1f80c70e38dc5e5b2bf61fac543cb8c259ad6186",
    "NOTICE": "9983b1f610632b54c7443443a4cb81e5ce2aff3f34bca2a3a5f335f5add8f49c",
    "gnn_config.json": "af2e327b9d5d6fa0cb09f5c4856905b669f491ae4a9a8e8ae1ab09972a47d3c3",
    "gnn_feature_schema.json": "9d364e513f77a9709a21751257376fb64dcac40f734eee781fa392469c775bda",
    "gnn_model_manifest.json": "66c4b8a34277176b8c403e1366994cc9572d74426ace4a4ad656f4ca2b0af132",
    "gnn_preprocessing.json": "3e0ce67d8c80374ee35388facebec55f3238bfe7782aef09948437f4daa90823",
    "ontograph_compact.npz": "b9be7bbd6239f129db46933952f4eea0f999bd2e15068fd30f60eac83eb67640",
    "ontograph_compact_tensors.json": (
        "8a6c53166795ef6085ba719bdce937e138578b6d3a63620ef050404a97d23ef4"
    ),
}
GNN_ONLINE_REDISTRIBUTION_APPROVED: bool = False
GNN_ONLINE_BLOCKER_REASON: str = (
    "Online GNN weight provisioning is blocked because upstream dataset redistribution rights "
    "remain unresolved (license_commit_verified=False; see docs/release/licensing_review.md). "
    "Provision verified local weights with `ontograph setup-gnn --from <local_dir>`."
)


@contextlib.contextmanager
def provisioning_lock(lock_dir: Path, lock_name: str = ".provision.lock") -> Iterator[None]:
    """Cross-process exclusive lock serializing model installation and atomic activation."""
    lock_dir.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(lock_dir, 0o700)
    lock_path = lock_dir / lock_name
    if lock_path.is_symlink():
        raise WorkspaceSecurityError(f"Refusing symlinked lock path: {lock_path}")
    fh = lock_path.open("a+b")
    with contextlib.suppress(OSError):
        os.chmod(lock_path, 0o600)
    try:
        if sys.platform == "win32":
            import errno
            import msvcrt
            import time

            os.lseek(fh.fileno(), 0, os.SEEK_SET)
            while True:
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno in (errno.EACCES, errno.EDEADLK):
                        time.sleep(0.02)
                        continue
                    raise
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        with contextlib.suppress(OSError):
            if sys.platform == "win32":
                import msvcrt

                os.lseek(fh.fileno(), 0, os.SEEK_SET)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()


def verify_bundled_compact_gnn_digests(
    bundle_dir: Path,
    *,
    config: InferenceConfig | None = None,
) -> dict[str, str]:
    """Verify the minimal bundled Pure-NumPy Compact GNN against pinned SHA-256 digests."""
    inf_cfg = config or InferenceConfig(compact_gnn_bundle_dir=bundle_dir)
    canon = bundle_dir.resolve()
    if not canon.is_dir():
        raise ArtifactVerificationError(f"Bundled GNN directory missing: {bundle_dir}")
    _check_no_symlinks_in_tree(canon)
    verify_compact_gnn_bundle(canon, inf_cfg)
    actual_names = sorted(p.name for p in canon.iterdir() if p.is_file())
    expected_names = sorted(BUNDLED_COMPACT_GNN_FILE_SHA256)
    if actual_names != expected_names:
        raise ArtifactVerificationError(
            f"Bundled GNN file set mismatch: got={actual_names}, expected={expected_names}"
        )
    actual: dict[str, str] = {}
    for fname, exp_sha in sorted(BUNDLED_COMPACT_GNN_FILE_SHA256.items()):
        fp = canon / fname
        lst = os.lstat(fp)
        if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
            raise ArtifactVerificationError(f"Non-regular or symlinked bundled GNN file: {fname!r}")
        if not fp.resolve().is_relative_to(canon):
            raise ArtifactVerificationError(f"Bundled GNN file escapes bundle root: {fname!r}")
        h = hashlib.sha256()
        with fp.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        got_sha = h.hexdigest()
        if got_sha != exp_sha:
            raise ArtifactVerificationError(
                f"Bundled GNN SHA-256 mismatch for {fname!r}: "
                f"expected {exp_sha[:12]}..., got {got_sha[:12]}..."
            )
        actual[fname] = got_sha
    return actual


def verify_compact_gnn_pinned_digests(
    bundle_dir: Path,
    *,
    config: InferenceConfig | None = None,
    max_file_bytes: int = DEFAULT_MAX_ARTIFACT_BYTES,
) -> dict[str, str]:
    """Verify Compact GNN bundle against both manifest rules and frozen expected SHA-256 hashes."""
    _check_no_symlinks_in_tree(bundle_dir)
    canon = bundle_dir.resolve(strict=True)
    inf_cfg = config if config is not None else InferenceConfig(max_artifact_bytes=max_file_bytes)
    verify_compact_gnn_bundle(canon, inf_cfg)
    digests: dict[str, str] = {}
    for fname, expected_sha in sorted(FROZEN_COMPACT_GNN_FILE_SHA256.items()):
        if "/" in fname or "\\" in fname or fname in (".", ".."):
            raise ArtifactVerificationError(f"Unsafe expected file name: {fname!r}")
        fp = canon / fname
        if not fp.exists():
            raise ArtifactVerificationError(f"Frozen GNN bundle missing expected file: {fname!r}")
        lst = os.lstat(fp)
        if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
            raise ArtifactVerificationError(f"Non-regular or symlinked GNN file: {fname!r}")
        if not fp.resolve().is_relative_to(canon):
            raise ArtifactVerificationError(f"GNN file escapes bundle root: {fname!r}")
        if lst.st_size > max_file_bytes:
            raise ArtifactVerificationError(
                f"GNN file {fname!r} exceeds size ceiling ({lst.st_size} > {max_file_bytes})"
            )
        h = hashlib.sha256()
        with fp.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        actual = h.hexdigest()
        if actual != expected_sha:
            raise ArtifactVerificationError(
                f"Pinned SHA-256 mismatch for {fname!r}: "
                f"expected {expected_sha[:12]}..., got {actual[:12]}..."
            )
        digests[fname] = actual
    return digests


@dataclass(frozen=True)
class PlatformInfo:
    os_name: str
    arch: str
    python_version: str
    python_ok: bool
    uv_available: bool
    install_root: str
    bin_dir: str
    ml_venv_dir: str
    models_dir: str


def default_install_root() -> Path:
    env_home = os.environ.get("ONTOGRAPH_HOME")
    if env_home:
        return Path(env_home).expanduser()
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            return Path(local_app) / "ontograph"
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")
    return base / "ontograph"


def default_bin_dir() -> Path:
    env_bin = os.environ.get("ONTOGRAPH_BIN_DIR")
    if env_bin:
        return Path(env_bin).expanduser()
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            return Path(local_app) / "ontograph" / "bin"
    return Path.home() / ".local" / "bin"


def default_models_dir() -> Path:
    env_models = os.environ.get("ONTOGRAPH_MODELS_DIR")
    if env_models:
        return Path(env_models).expanduser()
    return default_install_root() / "models"


def detect_platform() -> PlatformInfo:
    raw_os = platform.system().lower()
    os_name = "windows" if raw_os == "windows" else ("macos" if raw_os == "darwin" else raw_os)
    raw_arch = platform.machine().lower()
    arch_map = {"amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64"}
    arch = arch_map.get(raw_arch, raw_arch)
    iroot = default_install_root()
    return PlatformInfo(
        os_name=os_name,
        arch=arch,
        python_version=sys.version.split()[0],
        python_ok=sys.version_info >= (3, 11),
        uv_available=shutil.which("uv") is not None,
        install_root=str(iroot),
        bin_dir=str(default_bin_dir()),
        ml_venv_dir=str(iroot / "ml-venv"),
        models_dir=str(default_models_dir()),
    )


def _mod_installed(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def verify_pinned_requirements(req_path: Path) -> tuple[bool, list[str], list[str]]:
    """Verify every non-comment requirement line is strictly pinned with `==`."""
    if not req_path.is_file():
        return False, [], [f"Requirements file not found: {req_path}"]
    specs: list[str] = []
    errors: list[str] = []
    for lineno, raw in enumerate(req_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(("-", "git+", "http://", "https://")):
            errors.append(f"Line {lineno}: unexpected option/URL requirement {line!r}")
            continue
        if not _PIN_RE.match(line):
            errors.append(f"Line {lineno}: requirement is not strictly pinned with ==: {line!r}")
            continue
        specs.append(line)
    if not specs:
        errors.append("Requirements file contains no package specifications.")
    return not errors, specs, errors


def _dir_sha256_tree(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.is_symlink():
            rel = p.relative_to(root).as_posix()
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _check_no_symlinks_in_tree(root: Path) -> None:
    def _is_link_or_reparse(lst: os.stat_result) -> bool:
        if stat.S_ISLNK(lst.st_mode):
            return True
        return sys.platform == "win32" and bool(
            int(getattr(lst, "st_file_attributes", 0)) & 0x0400
        )

    if _is_link_or_reparse(os.lstat(root)):
        raise WorkspaceSecurityError(f"Refusing symlink directory: {root}")
    for p in root.rglob("*"):
        lst = os.lstat(p)
        if _is_link_or_reparse(lst):
            raise WorkspaceSecurityError(f"Refusing symlink inside bundle: {p}")


def inspect_runtime_status(
    *,
    model_root: Path | None = None,
    active_ranker: str | None = None,
) -> dict[str, Any]:
    """Return honest status distinguishing installed, present, verified, loaded, and active."""
    plat = detect_platform()
    inf_cfg = InferenceConfig(model_root=model_root)
    lgb_dir = resolve_lightgbm_bundle_dir(inf_cfg)
    gnn_dir = resolve_compact_gnn_bundle_dir(inf_cfg)
    lgb_rt = _mod_installed("lightgbm")
    torch_rt = _mod_installed("torch")
    st_rt = _mod_installed("safetensors")
    yaml_rt = _mod_installed("yaml")
    mcp_rt = _mod_installed("mcp")

    def _bundle_entry(
        label: str,
        bdir: Path | None,
        rel: Path,
        verifier: Any,
        rt_ok: bool,
        loaded_mod: str | None,
    ) -> dict[str, Any]:
        target = bdir if bdir is not None else (default_models_dir() / rel)
        present = target.is_dir()
        verified = False
        err: str | None = None
        version: str | None = None
        weights_fmt: str | None = None
        if present:
            try:
                res: Any = verifier(target, inf_cfg)
                verified = True
                version = str(getattr(res, "model_version", "")) or None
                weights_fmt = str(getattr(res, "weights_format", "")) or None
            except Exception as exc:
                err = f"{type(exc).__name__}: {str(exc)[:160]}"
        return {
            "id": label,
            "runtime_installed": rt_ok,
            "bundle_present": present,
            "bundle_verified": verified,
            "loaded": (loaded_mod in sys.modules) if loaded_mod else True,
            "active": active_ranker == label,
            "bundle_path": str(target) if present else None,
            "model_version": version,
            "weights_format": weights_fmt,
            "error": err,
        }

    from ontograph.inference.gnn_ranker import resolve_gnn_backend

    gnn_backend = resolve_gnn_backend()
    gnn_rt = (
        (_mod_installed("numpy") and _mod_installed("scipy"))
        if gnn_backend == "numpy"
        else (torch_rt and st_rt)
    )
    gnn_loaded_mod = "ontograph.inference.numpy_gnn" if gnn_backend == "numpy" else "torch"
    rankers: dict[str, Any] = {
        "light_c1": {
            "id": "light_c1",
            "runtime_installed": True,
            "bundle_present": False,
            "bundle_verified": True,
            "loaded": True,
            "active": active_ranker == "light_c1",
            "bundle_path": None,
            "model_version": "deterministic_c1",
            "weights_format": None,
            "error": None,
        },
        "lgb_tuned": _bundle_entry(
            "lgb_tuned",
            lgb_dir,
            DEFAULT_LIGHTGBM_BUNDLE_REL,
            verify_lightgbm_bundle,
            lgb_rt,
            "lightgbm",
        ),
        "compact_gnn": _bundle_entry(
            "compact_gnn",
            gnn_dir,
            DEFAULT_COMPACT_GNN_BUNDLE_REL,
            verify_compact_gnn_bundle,
            gnn_rt,
            gnn_loaded_mod,
        ),
    }
    return {
        "schema_version": "ontograph-runtime-v1",
        "platform": asdict(plat),
        "default_bug_mode": "auto",
        "gnn_backend": gnn_backend,
        "mcp_installed": mcp_rt,
        "optional_packages": {
            "lightgbm": lgb_rt,
            "torch": torch_rt,
            "safetensors": st_rt,
            "pyyaml": yaml_rt,
        },
        "auto_download_allowed": False,
        "auto_download_reason": (
            "Model weights are not auto-downloaded until upstream training dataset "
            "distribution rights are cleared (see docs/release/licensing_review.md)."
        ),
        "compact_gnn_requires_torch": gnn_backend == "torch",
        "ml_venv_present": (Path(plat.ml_venv_dir) / "bin" / "python").is_file()
        or (Path(plat.ml_venv_dir) / "Scripts" / "python.exe").is_file(),
        "rankers": rankers,
    }


def _ml_venv_python(venv_dir: Path) -> Path:
    if sys.platform == "win32":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _write_install_state(state_path: Path, data: dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, state_path)


def install_ml_runtime(
    tier: RuntimeTier,
    *,
    install_root: Path | None = None,
    requirements_path: Path | None = None,
    source_spec: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Install optional pinned CPU ML packages into an isolated `<install_root>/ml-venv`."""
    if tier == "light":
        return {
            "ok": True,
            "tier": "light",
            "action": "noop",
            "message": "Zero-ML light runtime needs no extra packages; auto uses light_c1.",
        }

    root = (install_root or default_install_root()).expanduser().resolve()
    ml_dir = root / "ml-venv"
    stage_dir = root / "ml-venv.staging"
    state_file = root / ".ml_install_state.json"

    if tier == "lightgbm":
        specs = [PINNED_LIGHTGBM_SPEC]
        extra_args: list[str] = []
    else:
        if requirements_path is not None:
            ok_req, specs, errs = verify_pinned_requirements(requirements_path)
            if not ok_req:
                return {"ok": False, "tier": tier, "errors": errs}
        else:
            specs = list(PINNED_ML_CPU_SPECS)
        extra_args = ["--extra-index-url", PYTORCH_CPU_INDEX_URL]

    uv_bin = shutil.which("uv")
    install_specs = list(specs)
    if source_spec:
        if "://" in source_spec or "\x00" in source_spec or source_spec.startswith("-"):
            return {
                "ok": False,
                "tier": tier,
                "errors": ["Remote URLs and option flags are refused for source_spec."],
            }
        install_specs.append(source_spec)
    plan = {
        "tier": tier,
        "ml_venv": str(ml_dir),
        "specs": install_specs,
        "installer": "uv" if uv_bin else "venv+pip",
        "extra_index_url": PYTORCH_CPU_INDEX_URL if tier == "ml-cpu" else None,
        "sudo_required": False,
        "global_python_modified": False,
        "model_weights_downloaded": False,
    }
    if dry_run:
        return {"ok": True, "dry_run": True, **plan}

    root.mkdir(parents=True, exist_ok=True)
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    _write_install_state(state_file, {"status": "staging", "tier": tier, "specs": install_specs})
    try:
        if uv_bin:
            subprocess.run(
                [uv_bin, "venv", str(stage_dir), "--python", sys.executable],
                check=True,
            )
            st_py = _ml_venv_python(stage_dir)
            subprocess.run(
                [uv_bin, "pip", "install", "--python", str(st_py), *extra_args, *install_specs],
                check=True,
            )
        else:
            venv.EnvBuilder(with_pip=True, clear=True).create(stage_dir)
            st_py = _ml_venv_python(stage_dir)
            subprocess.run(
                [str(st_py), "-m", "pip", "install", "--no-input", *extra_args, *install_specs],
                check=True,
            )

        backup_dir = root / "ml-venv.prev"
        if backup_dir.exists():
            shutil.rmtree(backup_dir)
        if ml_dir.exists():
            os.replace(ml_dir, backup_dir)
        try:
            os.replace(stage_dir, ml_dir)
        except Exception:
            if backup_dir.exists() and not ml_dir.exists():
                os.replace(backup_dir, ml_dir)
            raise
        if backup_dir.exists():
            shutil.rmtree(backup_dir)
        _write_install_state(state_file, {"status": "complete", "tier": tier, "specs": specs})
        return {"ok": True, "action": "installed", **plan}
    except Exception as exc:
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)
        _write_install_state(
            state_file, {"status": "failed", "tier": tier, "error": str(exc)[:240]}
        )
        return {"ok": False, "action": "failed", "error": str(exc), **plan}


def provision_local_model_bundle(
    src_dir: Path | str,
    *,
    kind: Literal["lightgbm", "compact_gnn"],
    models_root: Path | None = None,
    dry_run: bool = False,
    strict_pinned: bool = True,
) -> dict[str, Any]:
    """Validate and copy a local verified model bundle into `<models_root>` safely.

    Refuses symlinks, path traversal, extra pickle files, oversized files, invalid SHA-256
    manifests, and remote URLs. Holds an exclusive lock during staging and atomic activation so
    concurrent runs or interrupted installs never corrupt an existing valid installation.
    """
    raw_src = str(src_dir)
    if _looks_like_remote_url(raw_src) or "\x00" in raw_src:
        raise WorkspaceSecurityError("Remote URLs are forbidden; pass a verified local directory.")
    src_path = Path(src_dir)
    if not src_path.exists() or not src_path.is_dir():
        raise WorkspaceSecurityError(f"Model bundle directory does not exist: {src_path}")
    _check_no_symlinks_in_tree(src_path)
    canon_src = src_path.resolve(strict=True)
    for member in canon_src.rglob("*"):
        if not member.resolve().is_relative_to(canon_src):
            raise WorkspaceSecurityError(f"Path traversal rejected inside bundle: {member}")
    inf_cfg = InferenceConfig()
    if kind == "lightgbm":
        verified: Any = verify_lightgbm_bundle(canon_src, inf_cfg)
        dest_rel = DEFAULT_LIGHTGBM_BUNDLE_REL
    else:
        verified = verify_compact_gnn_bundle(canon_src, inf_cfg)
        if strict_pinned:
            verify_compact_gnn_pinned_digests(canon_src, config=inf_cfg)
        dest_rel = DEFAULT_COMPACT_GNN_BUNDLE_REL

    target_root = (models_root or default_models_dir()).expanduser()
    if target_root.exists() and os.path.islink(target_root):
        raise WorkspaceSecurityError(f"Refusing symlinked models root: {target_root}")
    dest = target_root / dest_rel
    if dest.exists() and os.path.islink(dest):
        raise WorkspaceSecurityError(f"Refusing symlinked destination bundle: {dest}")
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "kind": kind,
            "model_id": verified.model_id,
            "model_version": verified.model_version,
            "pinned_digests_verified": kind == "compact_gnn" and strict_pinned,
            "source": str(canon_src),
            "target": str(dest),
        }

    target_root.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(target_root, 0o700)
    with provisioning_lock(target_root):
        if dest.exists() and os.path.islink(dest):
            raise WorkspaceSecurityError(f"Refusing symlinked destination bundle: {dest}")
        with tempfile.TemporaryDirectory(prefix=".ontograph-model-", dir=target_root) as td:
            stage = Path(td) / dest_rel.name
            shutil.copytree(canon_src, stage, symlinks=False)
            if kind == "lightgbm":
                verify_lightgbm_bundle(stage, inf_cfg)
            else:
                verify_compact_gnn_bundle(stage, inf_cfg)
                if strict_pinned:
                    verify_compact_gnn_pinned_digests(stage, config=inf_cfg)
            for f in stage.rglob("*"):
                if f.is_file():
                    with contextlib.suppress(OSError):
                        os.chmod(f, 0o600)
            old = target_root / f".{dest_rel.name}.prev"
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
        "action": "provisioned",
        "kind": kind,
        "model_id": verified.model_id,
        "model_version": verified.model_version,
        "pinned_digests_verified": kind == "compact_gnn" and strict_pinned,
        "target": str(dest),
        "file_digests": _dir_sha256_tree(dest),
    }


def setup_gnn_model(
    *,
    source_dir: Path | str | None = None,
    models_root: Path | None = None,
    online: bool = False,
    dry_run: bool = False,
    verify_only: bool = False,
) -> dict[str, Any]:
    """User-facing entry point for verified Pure-NumPy Compact GNN weight provisioning."""
    if (
        online or (source_dir is not None and _looks_like_remote_url(str(source_dir)))
    ) and not GNN_ONLINE_REDISTRIBUTION_APPROVED:
        return {
            "ok": False,
            "blocked": True,
            "reason": "online_redistribution_blocked",
            "message": GNN_ONLINE_BLOCKER_REASON,
        }
    target_root = (models_root or default_models_dir()).expanduser()
    dest = target_root / DEFAULT_COMPACT_GNN_BUNDLE_REL
    if verify_only:
        if not dest.is_dir():
            return {
                "ok": False,
                "verify_only": True,
                "weights_absent": True,
                "weights_available": False,
                "weights_verified": False,
                "target": str(dest),
                "message": (
                    f"Compact GNN weights not found at {dest}. "
                    "Provision locally with `ontograph setup-gnn --from <local_dir>`."
                ),
            }
        try:
            digests = verify_compact_gnn_pinned_digests(dest)
            return {
                "ok": True,
                "verify_only": True,
                "weights_absent": False,
                "weights_available": True,
                "weights_verified": True,
                "target": str(dest),
                "file_digests": digests,
                "torch_imported": "torch" in sys.modules,
            }
        except Exception as exc:
            return {
                "ok": False,
                "verify_only": True,
                "weights_absent": False,
                "weights_available": True,
                "weights_verified": False,
                "target": str(dest),
                "error": str(exc),
                "torch_imported": "torch" in sys.modules,
            }

    if source_dir is None:
        return {
            "ok": False,
            "blocked": not GNN_ONLINE_REDISTRIBUTION_APPROVED,
            "reason": "local_source_required",
            "message": GNN_ONLINE_BLOCKER_REASON,
            "target": str(dest),
        }

    res = provision_local_model_bundle(
        source_dir,
        kind="compact_gnn",
        models_root=models_root,
        dry_run=dry_run,
        strict_pinned=True,
    )
    res["torch_imported"] = "torch" in sys.modules
    return res


__all__ = [
    "BUNDLED_COMPACT_GNN_FILE_SHA256",
    "FROZEN_COMPACT_GNN_FILE_SHA256",
    "GNN_ONLINE_BLOCKER_REASON",
    "GNN_ONLINE_REDISTRIBUTION_APPROVED",
    "PINNED_LIGHTGBM_SPEC",
    "PINNED_ML_CPU_SPECS",
    "PYTORCH_CPU_INDEX_URL",
    "PlatformInfo",
    "RuntimeTier",
    "default_bin_dir",
    "default_install_root",
    "default_models_dir",
    "detect_platform",
    "inspect_runtime_status",
    "install_ml_runtime",
    "provision_local_model_bundle",
    "provisioning_lock",
    "setup_gnn_model",
    "verify_bundled_compact_gnn_digests",
    "verify_compact_gnn_pinned_digests",
    "verify_pinned_requirements",
]
