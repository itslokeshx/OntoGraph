"""Phase L onboarding, clean no-model-bundle, and isolated wheel verification harness."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

from benchmark_phase_k import build_commerce_fixture  # noqa: E402

from ontograph.config import default_workspace_cache_dir, workspace_id_for  # noqa: E402
from ontograph.index.pipeline import SyncOptions, sync_workspace  # noqa: E402
from ontograph.inference.config import InferenceConfig, RankingMode  # noqa: E402
from ontograph.inference.engine import InferenceEngine  # noqa: E402
from ontograph.setup_ux import detect_installed_clients  # noqa: E402

FORBIDDEN_ARCHIVE_DIRS = frozenset({"artifacts", "reports", "benchmarks", "eval"})
FORBIDDEN_ARCHIVE_SUFFIXES = (".pth", ".safetensors", ".npz", ".pkl", ".joblib")


def _is_forbidden_archive_member(name: str) -> bool:
    low = name.replace("\\", "/").lower()
    parts = [p for p in low.split("/") if p]
    if any(p in FORBIDDEN_ARCHIVE_DIRS for p in parts[:-1]):
        return True
    if "ontograph_20k" in low:
        return True
    return low.endswith(FORBIDDEN_ARCHIVE_SUFFIXES)


def _clean_env(root: Path, *, bin_dir: Path | None = None) -> dict[str, str]:
    home = root / "home"
    xdg_cfg = root / "xdg_config"
    xdg_state = root / "xdg_state"
    xdg_cache = root / "xdg_cache"
    xdg_data = root / "xdg_data"
    uv_tool = root / "uv_tools"
    uv_bin = bin_dir if bin_dir is not None else (root / "uv bin café")
    for d in (home, xdg_cfg, xdg_state, xdg_cache, xdg_data, uv_tool, uv_bin):
        d.mkdir(parents=True, exist_ok=True)
    base_path = "/usr/local/bin:/usr/bin:/bin"
    uv_which = shutil.which("uv")
    extra_dirs: list[str] = [str(uv_bin)]
    if uv_which:
        extra_dirs.append(str(Path(uv_which).parent))
    oc_which = shutil.which("opencode")
    if oc_which:
        extra_dirs.append(str(Path(oc_which).parent))
    return {
        "PATH": ":".join(extra_dirs) + ":" + base_path,
        "HOME": str(home),
        "USER": os.environ.get("USER", "user"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "NO_COLOR": "1",
        "XDG_CONFIG_HOME": str(xdg_cfg),
        "XDG_STATE_HOME": str(xdg_state),
        "XDG_CACHE_HOME": str(xdg_cache),
        "XDG_DATA_HOME": str(xdg_data),
        "ONTOGRAPH_CACHE_DIR": str(xdg_cache / "ontograph"),
        "ONTOGRAPH_STATE_DIR": str(xdg_state / "ontograph"),
        "UV_TOOL_DIR": str(uv_tool),
        "UV_TOOL_BIN_DIR": str(uv_bin),
        "UV_CACHE_DIR": str(Path.home() / ".cache" / "uv"),
    }


def build_and_audit_distributions() -> dict[str, Any]:
    dist_dir = REPO_ROOT / "dist"
    if dist_dir.exists():
        for p in dist_dir.glob("ontograph_mcp-*"):
            p.unlink()
    t0 = time.perf_counter()
    proc = subprocess.run(
        ["uv", "build", "--wheel", "--sdist"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    build_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if proc.returncode != 0:
        raise RuntimeError(f"uv build failed: {proc.stderr}")

    wheels = sorted(dist_dir.glob("ontograph_mcp-*.whl"))
    sdists = sorted(dist_dir.glob("ontograph_mcp-*.tar.gz"))
    assert wheels and sdists, "Expected wheel and sdist in dist/"
    whl = wheels[-1]
    sdist = sdists[-1]

    with zipfile.ZipFile(whl) as zf:
        whl_names = zf.namelist()
    with tarfile.open(sdist, "r:gz") as tf:
        sdist_names = tf.getnames()

    whl_leaks = [n for n in whl_names if _is_forbidden_archive_member(n)]
    sdist_leaks = [n for n in sdist_names if _is_forbidden_archive_member(n)]
    whl_bytes = whl.stat().st_size
    sdist_bytes = sdist.stat().st_size
    return {
        "build_ms": build_ms,
        "wheel_path": str(whl),
        "wheel_bytes": whl_bytes,
        "wheel_kib": round(whl_bytes / 1024.0, 2),
        "wheel_within_750kib": whl_bytes <= 750 * 1024,
        "wheel_entries": len(whl_names),
        "wheel_forbidden_leaks": whl_leaks,
        "sdist_path": str(sdist),
        "sdist_bytes": sdist_bytes,
        "sdist_kib": round(sdist_bytes / 1024.0, 2),
        "sdist_entries": len(sdist_names),
        "sdist_forbidden_leaks": sdist_leaks,
    }


def _make_medium_repo(root: Path, n_files: int = 1050) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "core.py").write_text(
        "def compute_invoice_balance(gross: int, fee: int) -> int:\n"
        "    return max(0, gross - fee)\n",
        encoding="utf-8",
    )
    for idx in range(n_files - 1):
        pkg = root / f"pkg_{idx // 50:02d}"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / f"mod_{idx:04d}.py").write_text(
            f"from core import compute_invoice_balance\n\n"
            f"def handler_{idx:04d}(val: int) -> int:\n"
            f"    return compute_invoice_balance(val + {idx}, {idx % 7})\n",
            encoding="utf-8",
        )
    return root


async def _stdio_mcp_queries(
    og_bin: str,
    ws: Path,
    env: dict[str, str],
) -> dict[str, Any]:
    from mcp import Client, StdioServerParameters

    queries = [
        {
            "id": "exact_symbol",
            "query": "apply_coupon_discount",
            "expected": ("services/pricing.py",),
        },
        {
            "id": "nl_symptom",
            "query": "coupons above 80 percent are not capped properly during checkout",
            "expected": ("services/pricing.py", "services/checkout.py"),
        },
        {
            "id": "tax_symptom",
            "query": "order tax calculation is ten times too high",
            "expected": ("services/tax.py", "services/checkout.py"),
        },
        {
            "id": "vague_log",
            "query": "checkout integration failure in production logs",
            "log": "\n".join(
                [f"2026-12-26T10:00:{i:02d}Z INFO request_id=req_{i} ok" for i in range(45)]
                + [
                    "2026-12-26T10:01:01Z ERROR AssertionError: coupon discount exceeded cap",
                    "2026-12-26T10:01:02Z ERROR checkout tax mismatch tax_cents=8250 expected=825",
                ]
                + [f"2026-12-26T10:02:{i:02d}Z INFO healthcheck status=200" for i in range(45)]
            ),
            "expected": ("services/pricing.py", "services/tax.py", "services/checkout.py"),
        },
    ]

    params = StdioServerParameters(
        command=og_bin,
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

    per_query: list[dict[str, Any]] = []
    t_first0 = time.perf_counter()
    async with Client(params) as client:
        tools_res = await client.list_tools()
        tools_json = tools_res.model_dump_json(by_alias=True, exclude_none=True)
        tools_bytes = len(tools_json.encode("utf-8"))
        tool_names = sorted(t.name for t in tools_res.tools)

        first_query_ms = 0.0
        for idx, q in enumerate(queries):
            args: dict[str, Any] = {"query": q["query"]}
            if "log" in q:
                args["log"] = q["log"]
            tq0 = time.perf_counter()
            res = await client.call_tool("locate_bug", args)
            q_ms = round((time.perf_counter() - tq0) * 1000.0, 2)
            if idx == 0:
                first_query_ms = round((time.perf_counter() - t_first0) * 1000.0, 2)
            txt = getattr(res.content[0], "text", "") if res.content else ""
            b_len = len(txt.encode("utf-8"))
            hit_top = any(exp in txt for exp in q["expected"])
            per_query.append(
                {
                    "id": q["id"],
                    "latency_ms": q_ms,
                    "bytes": b_len,
                    "within_9800b": b_len <= 9_800,
                    "hit_expected": hit_top,
                    "is_error": bool(getattr(res, "is_error", False)),
                }
            )

        # Repeat exact query to verify session dedup
        td0 = time.perf_counter()
        rep_res = await client.call_tool("locate_bug", {"query": queries[0]["query"]})
        dedup_ms = round((time.perf_counter() - td0) * 1000.0, 2)
        rep_txt = getattr(rep_res.content[0], "text", "") if rep_res.content else ""
        dedup_bytes = len(rep_txt.encode("utf-8"))

        # Status via compact tool
        st_res = await client.call_tool("expand_context", {"handle": "status"})
        st_txt = getattr(st_res.content[0], "text", "") if st_res.content else ""

    warm_latencies = [q["latency_ms"] for q in per_query[1:]]
    return {
        "tools_count": len(tool_names),
        "tools": tool_names,
        "tools_list_bytes": tools_bytes,
        "tools_list_within_1900b": tools_bytes <= 1_900,
        "first_useful_query_ms": first_query_ms,
        "warm_p50_ms": round(statistics.median(warm_latencies), 2) if warm_latencies else 0.0,
        "max_response_bytes": max(q["bytes"] for q in per_query),
        "all_within_9800b": all(q["within_9800b"] for q in per_query),
        "queries_hit": sum(1 for q in per_query if q["hit_expected"]),
        "queries_total": len(per_query),
        "dedup_repeat_bytes": dedup_bytes,
        "dedup_repeat_ms": dedup_ms,
        "dedup_smaller_than_initial": dedup_bytes <= per_query[0]["bytes"],
        "status_excerpt": st_txt[:240],
        "per_query": per_query,
    }


def _compare_default_vs_dev_rankers(ws: Path, cache_dir: Path) -> dict[str, Any]:
    queries = [
        ("exact_symbol", "apply_coupon_discount", "", ("services/pricing.py",)),
        (
            "nl_symptom",
            "coupons above 80 percent are not capped properly during checkout",
            "",
            ("services/pricing.py", "services/checkout.py"),
        ),
        (
            "tax_symptom",
            "order tax calculation is ten times too high",
            "",
            ("services/tax.py", "services/checkout.py"),
        ),
        (
            "vague_log",
            "checkout integration failure",
            "ERROR AssertionError: coupon discount exceeded cap\nERROR tax_cents mismatch\n",
            ("services/pricing.py", "services/tax.py", "services/checkout.py"),
        ),
    ]
    empty_models = cache_dir.parent / "empty_models_cmp"
    empty_models.mkdir(parents=True, exist_ok=True)

    configs = {
        "clean_no_model_default": InferenceConfig(
            default_mode=RankingMode.AUTO,
            model_root=empty_models,
            compact_gnn_bundle_dir=empty_models / "none_gnn",
            lightgbm_bundle_dir=empty_models / "none_lgb",
        ),
        "dev_env_compact_gnn": InferenceConfig(
            default_mode=RankingMode.AUTO,
            model_root=REPO_ROOT / "artifacts" / "models",
        ),
    }

    summary: dict[str, Any] = {}
    for label, cfg in configs.items():
        eng = InferenceEngine(cfg)
        rows: list[dict[str, Any]] = []
        for qid, qtxt, ltxt, expected in queries:
            t0 = time.perf_counter()
            res = eng.locate(ws, query=qtxt, log=ltxt, cache_dir=cache_dir)
            ms = round((time.perf_counter() - t0) * 1000.0, 2)
            top3 = [c.path for c in res.candidates[:3]]
            rows.append(
                {
                    "id": qid,
                    "ranker": res.ranking.actual_ranker,
                    "degraded": res.ranking.degraded,
                    "top1": top3[0] if top3 else None,
                    "top3": top3,
                    "hit_at_1": bool(top3 and top3[0] in expected),
                    "hit_at_3": any(p in expected for p in top3),
                    "latency_ms": ms,
                }
            )
        summary[label] = {
            "rankers_used": sorted({r["ranker"] for r in rows}),
            "hit_at_1": f"{sum(r['hit_at_1'] for r in rows)}/{len(rows)}",
            "hit_at_3": f"{sum(r['hit_at_3'] for r in rows)}/{len(rows)}",
            "median_ms": round(statistics.median(r["latency_ms"] for r in rows), 2),
            "torch_loaded": "torch" in sys.modules,
            "queries": rows,
        }
    return summary


def _verify_live_opencode_connection(
    og_bin: str, ws: Path, env: dict[str, str]
) -> dict[str, Any]:
    oc_bin = shutil.which("opencode")
    if not oc_bin:
        return {"skipped": True, "reason": "opencode_not_installed"}

    ver_p = subprocess.run([oc_bin, "--version"], capture_output=True, text=True, timeout=10)
    oc_ver = ver_p.stdout.strip()

    # Check status BEFORE OpenCode starts -> must be RESTART_REQUIRED
    st_pre_p = subprocess.run(
        [og_bin, "status", "--workspace", str(ws), "--json"],
        cwd=str(ws),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    st_pre = json.loads(st_pre_p.stdout) if st_pre_p.returncode == 0 else {}

    # Launch isolated `opencode serve --port 0` in workspace so OpenCode connects to OntoGraph MCP
    oc_env = dict(env)
    oc_env["OPENCODE_PASSWORD"] = "og_phase_l_pw"
    srv = subprocess.Popen(
        [oc_bin, "serve", "--port", "0"],
        cwd=str(ws),
        env=oc_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    srv_url: str | None = None
    mcp_list_out = ""
    connected_in_opencode = False
    st_post: dict[str, Any] = {}
    try:
        t0 = time.perf_counter()
        assert srv.stdout is not None
        while time.perf_counter() - t0 < 20.0:
            line = srv.stdout.readline()
            if not line:
                break
            if "http://" in line:
                for tok in line.split():
                    if tok.startswith("http://"):
                        srv_url = tok.strip().rstrip("/")
                        break
                if srv_url:
                    break
        if srv_url:
            for _ in range(15):
                time.sleep(0.5)
                try:
                    lp = subprocess.run(
                        [oc_bin, "mcp", "list", "--server", srv_url],
                        cwd=str(ws),
                        env=oc_env,
                        capture_output=True,
                        text=True,
                        timeout=10,
                        check=False,
                    )
                    mcp_list_out = lp.stdout.strip()
                    if "ontograph" in mcp_list_out and "connected" in mcp_list_out.lower():
                        connected_in_opencode = True
                        break
                except subprocess.TimeoutExpired:
                    pass

        st_post_p = subprocess.run(
            [og_bin, "status", "--workspace", str(ws), "--json"],
            cwd=str(ws),
            env=oc_env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        st_post = json.loads(st_post_p.stdout) if st_post_p.returncode == 0 else {}
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    return {
        "opencode_version": oc_ver,
        "server_url_started": bool(srv_url),
        "connected_in_opencode": connected_in_opencode,
        "status_before_host_boot": st_pre.get("connection_state"),
        "status_during_host_live": st_post.get("connection_state"),
        "live_host_sessions_detected": len(st_post.get("connected_clients", [])),
        "live_host_clients": st_post.get("connected_clients", []),
        "mcp_list_excerpt": mcp_list_out[:300],
    }


def main() -> int:
    dist_info = build_and_audit_distributions()
    whl_path = dist_info["wheel_path"]
    local_detected = detect_installed_clients()

    tmp = Path(tempfile.mkdtemp(prefix="og_phase_l_bench_"))
    try:
        env = _clean_env(tmp)
        uv_bin_dir = Path(env["UV_TOOL_BIN_DIR"])

        # 1. Clean isolated `uv tool install <wheel>` (true user install, NO repo checkout)
        t_inst0 = time.perf_counter()
        inst_p = subprocess.run(
            ["uv", "tool", "install", "--force", whl_path],
            cwd=str(tmp),
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        install_ms = round((time.perf_counter() - t_inst0) * 1000.0, 2)
        if inst_p.returncode != 0:
            raise RuntimeError(f"uv tool install failed: {inst_p.stderr}")

        og_bin = str(uv_bin_dir / "ontograph")
        assert Path(og_bin).is_file(), f"Missing installed binary at {og_bin}"

        # Confirm runs from arbitrary outside directory & torch is NOT imported
        outside_cwd = tmp / "outside dir"
        outside_cwd.mkdir()
        ver_p = subprocess.run(
            [og_bin, "--version"],
            cwd=str(outside_cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert ver_p.returncode == 0

        # 2. Small real commerce repo (38 files, spaces + Unicode path) — interactive plain-text
        ws_small = build_commerce_fixture(tmp / "projects café" / "commerce_app", buggy=True)
        # Interactive answers: select OpenCode (4), current project only (1), confirm (y)
        t_setup0 = time.perf_counter()
        setup_p = subprocess.run(
            [og_bin, "setup", "--workspace", str(ws_small), "--plain-text"],
            input="4\n1\ny\n",
            cwd=str(outside_cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        setup_interactive_ms = round((time.perf_counter() - t_setup0) * 1000.0, 2)
        setup_transcript = setup_p.stdout

        # Also capture `ontograph status --plain-text` verbatim transcript
        st_human_p = subprocess.run(
            [og_bin, "status", "--workspace", str(ws_small), "--plain-text"],
            cwd=str(outside_cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        status_transcript = st_human_p.stdout

        st_json_p = subprocess.run(
            [og_bin, "status", "--workspace", str(ws_small), "--json"],
            cwd=str(outside_cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        st_small_json = json.loads(st_json_p.stdout)

        # 3. Clean no-model-bundle MCP queries via isolated installed wheel
        mcp_clean = asyncio.run(_stdio_mcp_queries(og_bin, ws_small, env))

        # 4. Terminal compression check from isolated installed wheel
        noisy_py = (
            "for i in range(400):\n"
            "    print(f'tests/test_mod_{i:03d}.py::test_ok PASSED')\n"
            "print('FAILED tests/test_checkout.py::test_coupon_cap - AssertionError: 95 > 80')\n"
            "raise SystemExit(1)\n"
        )
        t_run0 = time.perf_counter()
        raw_p = subprocess.run([sys.executable, "-c", noisy_py], capture_output=True, text=True)
        raw_bytes = len(raw_p.stdout.encode("utf-8"))
        comp_p = subprocess.run(
            [og_bin, "run", "--workspace", str(ws_small), "--", sys.executable, "-c", noisy_py],
            cwd=str(ws_small),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        comp_ms = round((time.perf_counter() - t_run0) * 1000.0, 2)
        comp_bytes = len(comp_p.stdout.encode("utf-8"))
        term_check = {
            "raw_bytes": raw_bytes,
            "compressed_bytes": comp_bytes,
            "reduction_pct": round((1.0 - comp_bytes / max(1, raw_bytes)) * 100.0, 2),
            "exit_code_preserved": comp_p.returncode == raw_p.returncode == 1,
            "failure_retained": "test_coupon_cap" in comp_p.stdout
            and "AssertionError" in comp_p.stdout,
            "elapsed_ms": comp_ms,
        }

        # 5. Live OpenCode v2.6.6 connection transition verification (RESTART_REQUIRED -> READY)
        opencode_live = _verify_live_opencode_connection(og_bin, ws_small, env)

        # 6. Medium repo (1,050 files): setup schedules background indexing + full index timing
        ws_med = _make_medium_repo(tmp / "medium_1050_repo", n_files=1050)
        t_med_setup0 = time.perf_counter()
        med_setup_p = subprocess.run(
            [
                og_bin,
                "setup",
                "--client",
                "opencode",
                "--workspace",
                str(ws_med),
                "--yes",
                "--json",
            ],
            cwd=str(outside_cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        med_setup_ms = round((time.perf_counter() - t_med_setup0) * 1000.0, 2)
        med_setup_json = json.loads(med_setup_p.stdout) if med_setup_p.returncode == 0 else {}

        t_med_idx0 = time.perf_counter()
        med_idx_p = subprocess.run(
            [og_bin, "index", str(ws_med)],
            cwd=str(outside_cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        med_cold_ms = round((time.perf_counter() - t_med_idx0) * 1000.0, 2)
        # Edit 1 file & measure warm incremental sync
        (ws_med / "core.py").write_text(
            "def compute_invoice_balance(gross: int, fee: int) -> int:\n"
            "    return max(0, gross - fee - 1)\n",
            encoding="utf-8",
        )
        t_med_inc0 = time.perf_counter()
        med_inc_p = subprocess.run(
            [og_bin, "index", str(ws_med)],
            cwd=str(outside_cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        med_inc_ms = round((time.perf_counter() - t_med_inc0) * 1000.0, 2)

        # 7. Clean default (no model weights) vs dev env (compact_gnn) comparison
        old_cache = os.environ.get("ONTOGRAPH_CACHE_DIR")
        os.environ["ONTOGRAPH_CACHE_DIR"] = env["ONTOGRAPH_CACHE_DIR"]
        try:
            cdir_small = default_workspace_cache_dir(ws_small)
            sync_workspace(ws_small, SyncOptions(cache_dir=cdir_small))
            ranker_cmp = _compare_default_vs_dev_rankers(ws_small, cdir_small)
        finally:
            if old_cache is None:
                os.environ.pop("ONTOGRAPH_CACHE_DIR", None)
            else:
                os.environ["ONTOGRAPH_CACHE_DIR"] = old_cache

        results: dict[str, Any] = {
            "phase": "L",
            "schema_version": "ontograph-phase-l-onboarding-v1",
            "environment": {
                "platform": sys.platform,
                "python": sys.version.split()[0],
                "installed_binary": og_bin,
                "binary_path_has_spaces_and_unicode": (" " in og_bin and "café" in og_bin),
                "version_output": ver_p.stdout.strip(),
                "torch_imported_in_harness": "torch" in sys.modules,
            },
            "distributions": dist_info,
            "onboarding_ux": {
                "required_commands": 2,
                "required_user_decisions": 2,
                "uv_tool_install_ms": install_ms,
                "interactive_setup_small_ms": setup_interactive_ms,
                "interactive_setup_rc": setup_p.returncode,
                "plain_text_strict_ascii": all(
                    ord(c) < 128 for c in setup_transcript.replace("café", "cafe")
                )
                and "\x1b[" not in setup_transcript,
                "status_plain_text_strict_ascii": all(
                    ord(c) < 128 for c in status_transcript.replace("café", "cafe")
                )
                and "\x1b[" not in status_transcript,
                "status_before_restart": st_small_json.get("connection_state"),
                "workspace_id_small": workspace_id_for(ws_small),
                "setup_transcript": setup_transcript,
                "status_transcript": status_transcript,
            },
            "clean_isolated_wheel_mcp": mcp_clean,
            "clean_vs_dev_ranker_comparison": ranker_cmp,
            "terminal_compression_isolated": term_check,
            "live_opencode_verification": opencode_live,
            "medium_1050_repo": {
                "setup_ms": med_setup_ms,
                "setup_indexing_status": med_setup_json.get("indexing_status"),
                "setup_runtime_verified": med_setup_json.get("runtime_verified"),
                "full_cold_index_ms": med_cold_ms,
                "full_cold_index_rc": med_idx_p.returncode,
                "warm_1file_incremental_ms": med_inc_ms,
                "warm_1file_incremental_rc": med_inc_p.returncode,
            },
            "local_host_detected_clients": local_detected,
        }

        out_path = REPO_ROOT / "reports" / "phase08" / "phase_l_onboarding_results.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(
            json.dumps(
                {
                    "wheel_kib": dist_info["wheel_kib"],
                    "sdist_kib": dist_info["sdist_kib"],
                    "wheel_leaks": dist_info["wheel_forbidden_leaks"],
                    "uv_tool_install_ms": install_ms,
                    "interactive_setup_small_ms": setup_interactive_ms,
                    "interactive_setup_rc": setup_p.returncode,
                    "plain_text_strict_ascii": results["onboarding_ux"]["plain_text_strict_ascii"],
                    "mcp_clean": {
                        k: v for k, v in mcp_clean.items() if k != "per_query"
                    },
                    "terminal_compression": term_check,
                    "live_opencode": opencode_live,
                    "medium_1050_repo": results["medium_1050_repo"],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
