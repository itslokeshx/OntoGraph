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
    InferenceConfig,
    resolve_compact_gnn_bundle_dir,
    resolve_lightgbm_bundle_dir,
)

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
    src_dir: Path,
    *,
    kind: Literal["lightgbm", "compact_gnn"],
    models_root: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Validate and copy a local verified model bundle into `<models_root>` safely.

    Refuses symlinks, extra pickle files, oversized files, invalid SHA-256 manifests, and
    remote URLs. Never downloads weights automatically.
    """
    raw_src = str(src_dir)
    if "://" in raw_src or "\x00" in raw_src:
        raise WorkspaceSecurityError("Remote URLs are forbidden; pass a verified local directory.")
    if not src_dir.exists() or not src_dir.is_dir():
        raise WorkspaceSecurityError(f"Model bundle directory does not exist: {src_dir}")
    _check_no_symlinks_in_tree(src_dir)
    canon_src = src_dir.resolve(strict=True)
    inf_cfg = InferenceConfig()
    if kind == "lightgbm":
        verified: Any = verify_lightgbm_bundle(canon_src, inf_cfg)
        dest_rel = DEFAULT_LIGHTGBM_BUNDLE_REL
    else:
        verified = verify_compact_gnn_bundle(canon_src, inf_cfg)
        dest_rel = DEFAULT_COMPACT_GNN_BUNDLE_REL

    target_root = (models_root or default_models_dir()).expanduser()
    dest = target_root / dest_rel
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "kind": kind,
            "model_id": verified.model_id,
            "model_version": verified.model_version,
            "source": str(canon_src),
            "target": str(dest),
        }

    target_root.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(target_root, 0o700)
    with tempfile.TemporaryDirectory(prefix=".ontograph-model-", dir=target_root) as td:
        stage = Path(td) / dest_rel.name
        shutil.copytree(canon_src, stage, symlinks=False)
        if kind == "lightgbm":
            verify_lightgbm_bundle(stage, inf_cfg)
        else:
            verify_compact_gnn_bundle(stage, inf_cfg)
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
        "target": str(dest),
        "file_digests": _dir_sha256_tree(dest),
    }


__all__ = [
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
    "verify_pinned_requirements",
]
