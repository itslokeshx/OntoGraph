"""Cross-platform isolated release-artifact installation and end-to-end smoke verifier.

Runs cleanly on Linux, macOS, and Windows with zero checkout `PYTHONPATH` leakage.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Any

MAX_WHEEL_BYTES = 750 * 1024
FORBIDDEN_ARCHIVE_EXTS = (".pt", ".pth", ".ckpt", ".npz", ".safetensors", ".parquet", ".onnx")
FORBIDDEN_ARCHIVE_PARTS = ("artifacts/", "website/", "reports/", "corpus/", ".git/", "__pycache__/")


def check_archive_hygiene(dist_path: Path) -> dict[str, Any]:
    size = dist_path.stat().st_size
    sha256 = hashlib.sha256(dist_path.read_bytes()).hexdigest()
    if dist_path.suffix == ".whl":
        with zipfile.ZipFile(dist_path) as zf:
            names = zf.namelist()
        if size > MAX_WHEEL_BYTES:
            raise SystemExit(
                f"Wheel {dist_path.name} is {size} B ({size / 1024:.2f} KiB), "
                f"exceeding ceiling {MAX_WHEEL_BYTES} B (750 KiB)."
            )
    elif dist_path.name.endswith(".tar.gz"):
        with tarfile.open(dist_path, "r:gz") as tf:
            names = [m.name for m in tf.getmembers() if m.isfile()]
    else:
        raise SystemExit(f"Unsupported distribution artifact: {dist_path}")

    violations: list[str] = []
    for raw_name in names:
        low = raw_name.replace("\\", "/").lower()
        if any(low.endswith(ext) for ext in FORBIDDEN_ARCHIVE_EXTS):
            violations.append(f"forbidden_ext:{raw_name}")
        if any(part in low for part in FORBIDDEN_ARCHIVE_PARTS):
            violations.append(f"forbidden_path:{raw_name}")
    if violations:
        raise SystemExit(f"Archive hygiene violations in {dist_path.name}: {violations[:10]}")
    return {
        "artifact": dist_path.name,
        "size_bytes": size,
        "size_kib": round(size / 1024.0, 2),
        "sha256": sha256,
        "file_count": len(names),
    }


def _find_installed_bin(bin_dir: Path) -> Path:
    candidates = (
        ("ontograph.exe", "ontograph.cmd", "ontograph")
        if sys.platform == "win32"
        else ("ontograph",)
    )
    for name in candidates:
        cand = bin_dir / name
        if cand.is_file():
            return cand
    raise SystemExit(
        f"Installed ontograph binary not found in {bin_dir}: {list(bin_dir.iterdir())}"
    )


def _run(
    cmd: list[str], *, cwd: Path, env: dict[str, str], check: bool = True
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if check and proc.returncode != 0:
        raise SystemExit(
            f"Command failed (rc={proc.returncode}): {cmd}\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc


def _snapshot_files(root: Path, skip_names: set[str] | None = None) -> dict[str, str]:
    out: dict[str, str] = {}
    skip = skip_names or set()
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if any(part in skip for part in rel.split("/")):
            continue
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _make_sample_repo(parent: Path, name: str, token: str) -> Path:
    repo = parent / name
    repo.mkdir(parents=True, exist_ok=True)
    (repo / ".git").mkdir(exist_ok=True)
    (repo / "billing.py").write_text(
        f"def compute_{token}(subtotal: float, tax_rate: float) -> float:\n"
        "    if subtotal < 0:\n"
        "        raise ValueError('negative subtotal')\n"
        "    return round(subtotal * (1.0 + tax_rate), 2)\n",
        encoding="utf-8",
    )
    (repo / "checkout.py").write_text(
        f"from billing import compute_{token}\n\n"
        "def finalize_order(subtotal: float, tax_rate: float) -> float:\n"
        f"    return compute_{token}(subtotal, tax_rate)\n",
        encoding="utf-8",
    )
    return repo


async def _verify_live_mcp_calls(exe: Path, ws: Path, env: dict[str, str]) -> dict[str, Any]:
    from mcp import Client, StdioServerParameters

    params = StdioServerParameters(
        command=str(exe),
        args=[
            "serve",
            "--workspace",
            str(ws),
            "--transport",
            "stdio",
            "--bug-mode",
            "auto",
            "--tool-profile",
            "compact",
            "--wire-format",
            "markdown",
            "--output-mode",
            "text",
            "--no-auto-index",
            "--no-live-sync",
        ],
        cwd=str(ws),
        env=env,
    )
    async with Client(params) as client:
        tools_res = await client.list_tools()
        names = sorted(t.name for t in tools_res.tools)
        wire_bytes = len(
            tools_res.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8")
        )
        if names != ["expand_context", "inspect_symbol", "locate_bug"]:
            raise SystemExit(f"Unexpected compact tool list: {names}")
        if wire_bytes > 1_900:
            raise SystemExit(f"Compact tools/list exceeded 1,900 B: {wire_bytes}")

        loc = await client.call_tool(
            "locate_bug", {"query": "negative subtotal checkout tax billing"}
        )
        loc_txt = getattr(loc.content[0], "text", "") if loc.content else ""
        loc_bytes = len(loc_txt.encode("utf-8"))
        if getattr(loc, "is_error", False) or loc_bytes > 9_800 or "billing.py" not in loc_txt:
            raise SystemExit(f"locate_bug failed/unexpected ({loc_bytes} B): {loc_txt[:400]}")

        ins = await client.call_tool("inspect_symbol", {"symbol": "finalize_order"})
        ins_txt = getattr(ins.content[0], "text", "") if ins.content else ""
        ins_bytes = len(ins_txt.encode("utf-8"))
        if getattr(ins, "is_error", False) or ins_bytes > 9_800 or "finalize_order" not in ins_txt:
            raise SystemExit(f"inspect_symbol failed ({ins_bytes} B): {ins_txt[:400]}")

        st = await client.call_tool("expand_context", {"handle": "status"})
        st_txt = getattr(st.content[0], "text", "") if st.content else ""
        if getattr(st, "is_error", False) or "light_c1" not in st_txt:
            raise SystemExit(f"expand_context(status) failed: {st_txt[:400]}")

        return {
            "tools": names,
            "tools_wire_bytes": wire_bytes,
            "locate_bytes": loc_bytes,
            "inspect_bytes": ins_bytes,
        }


def run_isolated_e2e(dist_path: Path, *, check_archive: bool) -> dict[str, Any]:
    uv_bin = shutil.which("uv")
    if not uv_bin:
        raise SystemExit("uv executable is required on PATH")

    summary: dict[str, Any] = {}
    if check_archive:
        summary["archive"] = check_archive_hygiene(dist_path)

    temp_base = os.environ.get("RUNNER_TEMP") if sys.platform == "win32" else None
    with tempfile.TemporaryDirectory(prefix="ontograph_release_e2e_", dir=temp_base) as td:
        root = Path(td)
        home = root / "home"
        tool_dir = root / "uv_tools"
        bin_dir = root / "uv_bin"
        xdg_cfg = root / "xdg_cfg"
        xdg_cache = root / "xdg_cache"
        xdg_state = root / "xdg_state"
        empty_models = root / "empty_models"
        for d in (home, tool_dir, bin_dir, xdg_cfg, xdg_cache, xdg_state, empty_models):
            d.mkdir(parents=True, exist_ok=True)

        env = dict(os.environ)
        for drop in (
            "PYTHONPATH",
            "VIRTUAL_ENV",
            "ONTOGRAPH_WORKSPACE",
            "CLAUDE_PROJECT_DIR",
            "ONTOGRAPH_SETUP_PROBE",
        ):
            env.pop(drop, None)
        env["HOME"] = str(home)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        if sys.platform == "win32":
            env["USERPROFILE"] = str(home)
            env["LOCALAPPDATA"] = str(xdg_cache)
            env["APPDATA"] = str(xdg_cfg)
            env["TEMP"] = str(root / "tmp")
            env["TMP"] = str(root / "tmp")
            (root / "tmp").mkdir(exist_ok=True)
        env["XDG_CONFIG_HOME"] = str(xdg_cfg)
        env["XDG_CACHE_HOME"] = str(xdg_cache)
        env["XDG_STATE_HOME"] = str(xdg_state)
        env["ONTOGRAPH_CACHE_DIR"] = str(xdg_cache / "ontograph")
        env["ONTOGRAPH_STATE_DIR"] = str(xdg_state / "ontograph")
        env["ONTOGRAPH_MODELS_DIR"] = str(empty_models)
        env["UV_TOOL_DIR"] = str(tool_dir)
        env["UV_TOOL_BIN_DIR"] = str(bin_dir)
        env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")

        # 1. Install cleanly outside source checkout
        _run(
            [uv_bin, "tool", "install", "--no-cache", "--reinstall", str(dist_path.resolve())],
            cwd=home,
            env=env,
        )
        exe = _find_installed_bin(bin_dir)
        summary["installed_executable"] = str(exe)

        # 2. Version identifies ontograph-mcp
        ver = _run([str(exe), "--version"], cwd=home, env=env).stdout.strip()
        if "2.0.0" not in ver or "ontograph-mcp" not in ver:
            raise SystemExit(f"Unexpected --version output: {ver!r}")
        summary["version"] = ver

        # 3. Home-directory refusal + parent-folder dynamic authorization without child indexing
        projects_dir = home / "My Projects"
        repo_a = _make_sample_repo(projects_dir, "café app", "invoice_total")
        repo_b = _make_sample_repo(projects_dir, "beta svc", "shipping_fee")

        bad_home = _run(
            [str(exe), "setup", "--client", "opencode", "--yes", "--skip-handshake", "--json"],
            cwd=home,
            env=env,
            check=False,
        )
        if bad_home.returncode != 1:
            raise SystemExit(f"Expected home refusal rc=1, got {bad_home.returncode}")
        bad_payload = json.loads(bad_home.stdout)
        if bad_payload.get("ok") is not False or "--workspace" not in bad_payload.get(
            "next_action", ""
        ):
            raise SystemExit(f"Missing home refusal guidance: {bad_payload}")

        parent_ok = _run(
            [
                str(exe),
                "setup",
                "--client",
                "opencode",
                "--dynamic",
                "--allowed-root",
                str(projects_dir),
                "--scope",
                "global",
                "--yes",
                "--json",
            ],
            cwd=home,
            env=env,
        )
        parent_payload = json.loads(parent_ok.stdout)
        if (
            not parent_payload.get("ok")
            or parent_payload.get("indexing_status") != "ON_DEMAND"
            or not parent_payload.get("runtime_verified")
        ):
            raise SystemExit(f"Parent-folder setup failed: {parent_payload}")
        cache_root = xdg_cache / "ontograph"
        if cache_root.exists() and list(cache_root.rglob("index.db")):
            raise SystemExit("Parent-folder authorization eagerly indexed child repositories!")

        # 4. Project setup preserves unrelated config + real STDIO handshake + read-only repo
        pre_cfg = repo_a / "opencode.json"
        pre_cfg.write_text(
            json.dumps({"mcp": {"servers": {"keep-me": {"type": "local", "command": ["echo"]}}}}),
            encoding="utf-8",
        )
        before_hashes = _snapshot_files(repo_a, skip_names={"opencode.json", ".opencode"})

        proj_res = _run(
            [
                str(exe),
                "setup",
                "--client",
                "opencode",
                "--workspace",
                str(repo_a),
                "--yes",
                "--json",
            ],
            cwd=home,
            env=env,
        )
        proj_payload = json.loads(proj_res.stdout)
        if (
            not proj_payload.get("ok")
            or not proj_payload.get("runtime_verified")
            or proj_payload.get("connection_state") != "RESTART_REQUIRED"
        ):
            raise SystemExit(f"Project setup failed: {proj_payload}")
        merged_cfg = json.loads(pre_cfg.read_text(encoding="utf-8"))
        srv_map = merged_cfg["mcp"]["servers"]
        if "keep-me" not in srv_map or "ontograph" not in srv_map:
            raise SystemExit(f"Existing config was not preserved cleanly: {merged_cfg}")

        after_hashes = _snapshot_files(repo_a, skip_names={"opencode.json", ".opencode"})
        if before_hashes != after_hashes:
            raise SystemExit("Target repository source files were modified!")

        # Idempotent re-run
        rerun_payload = json.loads(
            _run(
                [
                    str(exe),
                    "setup",
                    "--client",
                    "opencode",
                    "--workspace",
                    str(repo_a),
                    "--yes",
                    "--skip-handshake",
                    "--json",
                ],
                cwd=home,
                env=env,
            ).stdout
        )
        if rerun_payload.get("config_action") != "unchanged":
            raise SystemExit(f"Setup re-run was not idempotent: {rerun_payload}")

        # 5. Live MCP tool calls (compact tools/list, locate_bug, inspect_symbol, status)
        try:
            summary["mcp"] = asyncio.run(_verify_live_mcp_calls(exe, repo_a, env))
        except ImportError:
            summary["mcp"] = {"note": "host python lacks mcp client; subprocess handshake verified"}

        # 6. Incremental update freshness + multi-repo index isolation
        _run([str(exe), "index", str(repo_b), "--json"], cwd=home, env=env)
        st1_proc = _run(
            [str(exe), "status", "--workspace", str(repo_a), "--json"], cwd=home, env=env
        )
        st1 = json.loads(st1_proc.stdout)
        (repo_a / "billing.py").write_text(
            "def compute_invoice_total(subtotal: float, tax_rate: float) -> float:\n"
            "    if subtotal <= 0:\n"
            "        raise ValueError('non-positive subtotal')\n"
            "    return round(subtotal * (1.0 + tax_rate), 2)\n",
            encoding="utf-8",
        )
        _run([str(exe), "index", str(repo_a), "--json"], cwd=home, env=env)
        st2_proc = _run(
            [str(exe), "status", "--workspace", str(repo_a), "--json"], cwd=home, env=env
        )
        st2 = json.loads(st2_proc.stdout)
        if st2["generation"] <= st1["generation"]:
            raise SystemExit(f"Incremental update did not advance generation: {st1} -> {st2}")
        summary["incremental_generations"] = [st1["generation"], st2["generation"]]

        # 7. Doctor & status from home
        _run([str(exe), "doctor", "--mcp", "--workspace", str(repo_a)], cwd=home, env=env)
        st_home = json.loads(_run([str(exe), "status", "--json"], cwd=home, env=env).stdout)
        if not st_home.get("ok") or st_home.get("state") != "no_project":
            raise SystemExit(f"Unexpected home status: {st_home}")

        # 8. Terminal wrapper exit-code preservation & compression
        ok_run = _run(
            [
                str(exe),
                "run",
                "--workspace",
                str(repo_a),
                "--",
                sys.executable,
                "-c",
                "print('ok')",
            ],
            cwd=repo_a,
            env=env,
        )
        if ok_run.returncode != 0 or "ok" not in ok_run.stdout:
            raise SystemExit(f"ontograph run ok case failed: {ok_run.returncode}")

        noisy_code = (
            "import sys\n"
            "for i in range(180): print(f'PASSED tests/test_mod.py::test_case_{i}')\n"
            "print('FAILED tests/test_billing.py::test_negative - AssertionError: bad tax')\n"
            "sys.exit(3)\n"
        )
        fail_run = _run(
            [str(exe), "run", "--workspace", str(repo_a), "--", sys.executable, "-c", noisy_code],
            cwd=repo_a,
            env=env,
            check=False,
        )
        if fail_run.returncode != 3:
            raise SystemExit(f"ontograph run did not preserve exit code 3: {fail_run.returncode}")
        if "test_billing.py" not in fail_run.stdout or "AssertionError" not in fail_run.stdout:
            raise SystemExit(f"ontograph run dropped diagnostic evidence: {fail_run.stdout[:400]}")
        summary["terminal_compressed_bytes"] = len(fail_run.stdout.encode("utf-8"))

        # 9. Disconnect preserves unrelated server + clean uninstall
        _run(
            [
                str(exe),
                "setup",
                "--disconnect",
                "--client",
                "opencode",
                "--workspace",
                str(repo_a),
                "--yes",
                "--json",
            ],
            cwd=home,
            env=env,
        )
        after_disc = json.loads(pre_cfg.read_text(encoding="utf-8"))
        after_srvs = after_disc["mcp"]["servers"]
        if "ontograph" in after_srvs or "keep-me" not in after_srvs:
            raise SystemExit(f"Disconnect did not cleanly preserve unrelated config: {after_disc}")

        _run([uv_bin, "tool", "uninstall", "ontograph-mcp"], cwd=home, env=env)
        summary["ok"] = True
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify isolated OntoGraph release artifact.")
    parser.add_argument("--dist", required=True, help="Path to built .whl or .tar.gz artifact")
    parser.add_argument(
        "--check-archive",
        action="store_true",
        help="Validate wheel size ceiling (<=750 KiB) and forbidden file exclusions",
    )
    args = parser.parse_args()
    result = run_isolated_e2e(Path(args.dist), check_archive=bool(args.check_archive))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
