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

MAX_WHEEL_BYTES = 2 * 1024 * 1024
TARGET_WHEEL_BYTES = int(1.5 * 1024 * 1024)
ALWAYS_FORBIDDEN_ARCHIVE_EXTS = (".pt", ".pth", ".ckpt", ".parquet", ".onnx", ".safetensors")
MODEL_ONLY_ARCHIVE_EXTS = (".npz",)
FORBIDDEN_ARCHIVE_PARTS = ("artifacts/", "website/", "reports/", "corpus/", ".git/", "__pycache__/")
BUNDLED_GNN_PREFIX = "ontograph/data/models/compact_typed_s42_full_v1/"
PINNED_BUNDLED_GNN_SHA256: dict[str, str] = {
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


def _normalize_bundled_gnn_rel(raw_name: str) -> str | None:
    norm = raw_name.replace("\\", "/")
    idx = norm.find(BUNDLED_GNN_PREFIX)
    if idx < 0:
        return None
    if idx == 0 or norm[idx - 1] == "/":
        return norm[idx + len(BUNDLED_GNN_PREFIX) :]
    return None


def check_archive_hygiene(dist_path: Path) -> dict[str, Any]:
    size = dist_path.stat().st_size
    sha256 = hashlib.sha256(dist_path.read_bytes()).hexdigest()
    bundled_digests: dict[str, str] = {}
    extra_bundled: list[str] = []
    if dist_path.suffix == ".whl":
        with zipfile.ZipFile(dist_path) as zf:
            names = zf.namelist()
            if size > MAX_WHEEL_BYTES:
                raise SystemExit(
                    f"Wheel {dist_path.name} is {size} B ({size / 1024:.2f} KiB), "
                    f"exceeding ceiling {MAX_WHEEL_BYTES} B (2 MiB)."
                )
            for raw_name in names:
                rel = _normalize_bundled_gnn_rel(raw_name)
                if rel is None or not rel:
                    continue
                if rel in PINNED_BUNDLED_GNN_SHA256:
                    bundled_digests[rel] = hashlib.sha256(zf.read(raw_name)).hexdigest()
                elif not raw_name.endswith("/"):
                    extra_bundled.append(rel)
    elif dist_path.name.endswith(".tar.gz"):
        with tarfile.open(dist_path, "r:gz") as tf:
            members = [m for m in tf.getmembers() if m.isfile()]
            names = [m.name for m in members]
            for m in members:
                rel = _normalize_bundled_gnn_rel(m.name)
                if rel is None or not rel:
                    continue
                if rel in PINNED_BUNDLED_GNN_SHA256:
                    fh = tf.extractfile(m)
                    if fh is not None:
                        bundled_digests[rel] = hashlib.sha256(fh.read()).hexdigest()
                else:
                    extra_bundled.append(rel)
    else:
        raise SystemExit(f"Unsupported distribution artifact: {dist_path}")

    violations: list[str] = []
    for raw_name in names:
        low = raw_name.replace("\\", "/").lower()
        rel = _normalize_bundled_gnn_rel(raw_name)
        is_pinned_gnn = rel is not None and rel in PINNED_BUNDLED_GNN_SHA256
        if any(low.endswith(ext) for ext in ALWAYS_FORBIDDEN_ARCHIVE_EXTS):
            violations.append(f"forbidden_ext:{raw_name}")
        if any(low.endswith(ext) for ext in MODEL_ONLY_ARCHIVE_EXTS) and not is_pinned_gnn:
            violations.append(f"unpinned_model_ext:{raw_name}")
        if any(part in low for part in FORBIDDEN_ARCHIVE_PARTS):
            violations.append(f"forbidden_path:{raw_name}")

    missing_gnn = sorted(set(PINNED_BUNDLED_GNN_SHA256) - set(bundled_digests))
    if missing_gnn:
        violations.append(f"missing_bundled_gnn:{missing_gnn}")
    if extra_bundled:
        violations.append(f"unexpected_bundled_gnn_files:{sorted(extra_bundled)}")
    for fname, expected in PINNED_BUNDLED_GNN_SHA256.items():
        actual = bundled_digests.get(fname)
        if actual is not None and actual != expected:
            violations.append(f"gnn_sha256_mismatch:{fname}")

    if violations:
        raise SystemExit(f"Archive hygiene violations in {dist_path.name}: {violations[:10]}")
    return {
        "artifact": dist_path.name,
        "size_bytes": size,
        "size_kib": round(size / 1024.0, 2),
        "within_1_5_mib_target": size <= TARGET_WHEEL_BYTES if dist_path.suffix == ".whl" else None,
        "sha256": sha256,
        "file_count": len(names),
        "bundled_gnn_verified": True,
        "bundled_gnn_file_count": len(bundled_digests),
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
            "locate_bug", {"query": "unexpected tax miscalculation when subtotal fails check"}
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
        if getattr(st, "is_error", False) or "compact_gnn" not in st_txt:
            raise SystemExit(f"expand_context(status) did not report compact_gnn: {st_txt[:400]}")

        return {
            "tools": names,
            "tools_wire_bytes": wire_bytes,
            "locate_bytes": loc_bytes,
            "inspect_bytes": ins_bytes,
            "active_ranker_compact_gnn": True,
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
        for d in (home, tool_dir, bin_dir, xdg_cfg, xdg_cache, xdg_state):
            d.mkdir(parents=True, exist_ok=True)

        env = dict(os.environ)
        for drop in (
            "PYTHONPATH",
            "VIRTUAL_ENV",
            "ONTOGRAPH_WORKSPACE",
            "CLAUDE_PROJECT_DIR",
            "ONTOGRAPH_SETUP_PROBE",
            "ONTOGRAPH_MODELS_DIR",
            "ONTOGRAPH_COMPACT_GNN_MODEL_DIR",
            "ONTOGRAPH_LIGHTGBM_MODEL_DIR",
            "ONTOGRAPH_HOME",
            "ONTOGRAPH_ALLOW_CWD_MODELS",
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

        # 2. Version identifies ontograph-mcp and matches built archive version
        expected_ver = "2.1.1"
        name_parts = dist_path.name.split("-")
        if len(name_parts) >= 2 and name_parts[1][0].isdigit():
            expected_ver = name_parts[1].removesuffix(".tar.gz")
        ver = _run([str(exe), "--version"], cwd=home, env=env).stdout.strip()
        if expected_ver not in ver or "ontograph-mcp" not in ver:
            raise SystemExit(
                f"Unexpected --version output (expected {expected_ver!r}): {ver!r}"
            )
        summary["version"] = ver

        # 2b. Verify bundled Pure-NumPy Compact GNN self-test with zero env overrides
        gnn_doc_proc = _run([str(exe), "doctor", "--gnn", "--json"], cwd=home, env=env)
        gnn_doc = json.loads(gnn_doc_proc.stdout).get("gnn", {})
        if (
            not gnn_doc.get("ok")
            or gnn_doc.get("state") != "APPLIED"
            or gnn_doc.get("model_source") != "bundled_package"
            or gnn_doc.get("torch_loaded") is not False
            or gnn_doc.get("parameter_count") != 126151
        ):
            raise SystemExit(f"Isolated GNN doctor self-test failed: {gnn_doc}")
        summary["gnn_selftest"] = {
            "state": gnn_doc["state"],
            "model_source": gnn_doc["model_source"],
            "model_id": gnn_doc["model_id"],
            "parameter_count": gnn_doc["parameter_count"],
            "torch_loaded": gnn_doc["torch_loaded"],
            "max_abs_diff_vs_reference": gnn_doc["max_abs_diff_vs_reference"],
        }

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
        help="Validate wheel size ceiling (<=2 MiB), pinned GNN bundle, and archive hygiene",
    )
    args = parser.parse_args()
    result = run_isolated_e2e(Path(args.dist), check_archive=bool(args.check_archive))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
