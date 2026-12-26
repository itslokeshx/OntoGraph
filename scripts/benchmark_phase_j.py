#!/usr/bin/env python3
"""Phase J reproducible evaluation harness: multi-language V1 vs V2, ablations,
installation UX verification, and live paired multi-repetition real-LLM benchmarks.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import hashlib
import io
import json
import os
import platform
import re
import resource
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ontograph.index.pipeline import SyncOptions, sync_workspace  # noqa: E402
from ontograph.intelligence.adapters import render_opencode_plugin_js  # noqa: E402
from ontograph.intelligence.terminal import run_wrapped_command  # noqa: E402
from ontograph.mcp.client_configs import (  # noqa: E402
    generate_client_config,
    generate_ide_rules,
)
from ontograph.mcp.config import MCPServerConfig  # noqa: E402
from ontograph.mcp.handlers import LocateBugArgs, handle_locate_bug  # noqa: E402
from ontograph.mcp.lifecycle import MCPAppState  # noqa: E402
from ontograph.mcp.roi import normalize_provider_usage  # noqa: E402

MANIFEST_PATH = REPO_ROOT / "benchmarks" / "phase_j_manifest.json"
OUT_JSON = REPO_ROOT / "reports" / "phase08" / "phase_j_benchmarks.json"
LIVE_JSONL = REPO_ROOT / "reports" / "phase08" / "phase_j_live_runs.jsonl"
UNSEEN_ROOT = Path("/tmp/og_phase_j_unseen")
V1_BIN = Path("/tmp/og_phase_j_v1/venv/bin/ontograph")
V1_PY = Path("/tmp/og_phase_j_v1/venv/bin/python")
V2_BIN = REPO_ROOT / ".venv" / "bin" / "ontograph"
V2_PY = REPO_ROOT / ".venv" / "bin" / "python"
V2_PYTEST = REPO_ROOT / ".venv" / "bin" / "pytest"

_JSONL_LOCK = threading.Lock()


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            with contextlib.suppress(OSError):
                total += p.stat().st_size
    return total


def _percentile(vals: list[float], pct: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return round(s[idx], 2)


def build_commerce_fixture(dest: Path, *, buggy: bool = False) -> Path:
    """Create a fresh 38-file multi-module Python commerce service with runnable pytest."""
    if dest.exists():
        shutil.rmtree(dest)
    for sub in ("services", "api", "jobs", "models", "utils", "tests"):
        (dest / sub).mkdir(parents=True, exist_ok=True)
        (dest / sub / "__init__.py").write_text("", encoding="utf-8")

    (dest / "models" / "order.py").write_text(
        "from dataclasses import dataclass\n\n"
        "@dataclass\n"
        "class OrderSummary:\n"
        "    subtotal_cents: int\n"
        "    discount_cents: int\n"
        "    tax_cents: int\n"
        "    shipping_cents: int\n"
        "    total_cents: int\n",
        encoding="utf-8",
    )
    (dest / "models" / "customer.py").write_text(
        "from dataclasses import dataclass\n\n"
        "@dataclass(frozen=True)\n"
        "class CustomerProfile:\n"
        "    customer_id: str\n"
        "    tier: str = 'standard'\n"
        "    tax_exempt: bool = False\n",
        encoding="utf-8",
    )
    (dest / "models" / "sku.py").write_text(
        "from dataclasses import dataclass\n\n"
        "@dataclass(frozen=True)\n"
        "class CatalogSku:\n"
        "    sku: str\n"
        "    unit_price_cents: int\n"
        "    weight_g: int\n",
        encoding="utf-8",
    )
    (dest / "utils" / "currency.py").write_text(
        "def clamp_non_negative(amount: int) -> int:\n"
        "    return amount if amount > 0 else 0\n\n"
        "def format_cents(amount: int) -> str:\n"
        "    return f'${amount / 100:.2f}'\n",
        encoding="utf-8",
    )
    (dest / "utils" / "dates.py").write_text(
        "def business_days_for_zone(zone: int) -> int:\n"
        "    return max(1, min(10, zone + 1))\n",
        encoding="utf-8",
    )
    # 15 domain helper modules for realistic multi-file navigation surface
    for idx in range(1, 16):
        (dest / "utils" / f"ledger_helper_{idx:02d}.py").write_text(
            f"def normalize_entry_{idx:02d}(code: str, value: int) -> dict[str, object]:\n"
            f"    \"\"\"Normalize accounting ledger entry #{idx:02d}.\"\"\"\n"
            f"    clean = code.strip().upper()\n"
            f"    adjusted = value + {idx} if value >= 0 else 0\n"
            f"    return {{'code': clean, 'slot': {idx}, 'adjusted': adjusted}}\n",
            encoding="utf-8",
        )

    cap_pct = 90 if buggy else 80
    (dest / "services" / "pricing.py").write_text(
        "from utils.currency import clamp_non_negative\n\n"
        f"MAX_COUPON_PCT = {cap_pct}\n\n"
        "def apply_coupon_discount(subtotal_cents: int, coupon_pct: int) -> int:\n"
        "    \"\"\"Compute integer discount in cents capped at MAX_COUPON_PCT (80%).\"\"\"\n"
        "    if subtotal_cents <= 0 or coupon_pct <= 0:\n"
        "        return 0\n"
        "    eff_pct = min(coupon_pct, MAX_COUPON_PCT)\n"
        "    return clamp_non_negative((subtotal_cents * eff_pct) // 100)\n",
        encoding="utf-8",
    )
    tax_div = 1000 if buggy else 10000
    (dest / "services" / "tax.py").write_text(
        "def compute_tax_cents(taxable_cents: int, rate_bps: int = 750) -> int:\n"
        "    \"\"\"Compute tax in cents from basis points (10000 bps = 100%).\"\"\"\n"
        "    if taxable_cents <= 0 or rate_bps <= 0:\n"
        "        return 0\n"
        f"    return (taxable_cents * rate_bps) // {tax_div}\n",
        encoding="utf-8",
    )
    (dest / "services" / "shipping.py").write_text(
        "FREE_SHIPPING_THRESHOLD_CENTS = 5000\n"
        "BASE_SHIPPING_CENTS = 499\n\n"
        "def compute_shipping_cents(weight_g: int, subtotal_cents: int) -> int:\n"
        "    \"\"\"Calculate shipping cost in cents based on weight and subtotal.\"\"\"\n"
        "    if subtotal_cents >= FREE_SHIPPING_THRESHOLD_CENTS:\n"
        "        return 0\n"
        "    extra = max(0, (weight_g - 1000) // 500) * 150\n"
        "    return BASE_SHIPPING_CENTS + extra\n",
        encoding="utf-8",
    )
    (dest / "services" / "inventory.py").write_text(
        "def reserve_units(stock: dict[str, int], sku: str, qty: int) -> bool:\n"
        "    if qty <= 0 or stock.get(sku, 0) < qty:\n"
        "        return False\n"
        "    stock[sku] -= qty\n"
        "    return True\n",
        encoding="utf-8",
    )
    (dest / "services" / "audit.py").write_text(
        "def format_audit_tag(order_id: str, total_cents: int) -> str:\n"
        "    return f'audit:{order_id}:{total_cents}'\n",
        encoding="utf-8",
    )
    (dest / "services" / "fraud.py").write_text(
        "def is_high_risk(total_cents: int, velocity: int) -> bool:\n"
        "    return total_cents > 250000 and velocity >= 5\n",
        encoding="utf-8",
    )
    (dest / "services" / "notifications.py").write_text(
        "def build_receipt_subject(order_id: str) -> str:\n"
        "    return f'Receipt for order {order_id}'\n",
        encoding="utf-8",
    )
    (dest / "services" / "checkout.py").write_text(
        "from services.pricing import apply_coupon_discount\n"
        "from services.shipping import compute_shipping_cents\n"
        "from services.tax import compute_tax_cents\n\n"
        "def process_order(\n"
        "    item_prices_cents: list[int],\n"
        "    *,\n"
        "    coupon_pct: int = 0,\n"
        "    weight_g: int = 500,\n"
        "    tax_bps: int = 750,\n"
        ") -> dict[str, int]:\n"
        "    subtotal = sum(item_prices_cents)\n"
        "    discount = apply_coupon_discount(subtotal, coupon_pct)\n"
        "    taxable = max(0, subtotal - discount)\n"
        "    tax = compute_tax_cents(taxable, tax_bps)\n"
        "    shipping = compute_shipping_cents(weight_g, taxable)\n"
        "    return {\n"
        "        'subtotal_cents': subtotal,\n"
        "        'discount_cents': discount,\n"
        "        'tax_cents': tax,\n"
        "        'shipping_cents': shipping,\n"
        "        'total_cents': taxable + tax + shipping,\n"
        "    }\n",
        encoding="utf-8",
    )
    (dest / "api" / "orders.py").write_text(
        "from services.checkout import process_order\n\n"
        "def create_order_endpoint(\n"
        "    prices: list[int], *, coupon_pct: int = 0, weight_g: int = 500\n"
        ") -> dict[str, int]:\n"
        "    return process_order(prices, coupon_pct=coupon_pct, weight_g=weight_g)\n",
        encoding="utf-8",
    )
    (dest / "api" / "catalog.py").write_text(
        "def list_active_skus(skus: list[str]) -> list[str]:\n"
        "    return sorted(s for s in skus if s)\n",
        encoding="utf-8",
    )
    (dest / "api" / "health.py").write_text(
        "def health_check() -> dict[str, str]:\n"
        "    return {'status': 'ok'}\n",
        encoding="utf-8",
    )
    (dest / "jobs" / "fulfillment.py").write_text(
        "from services.checkout import process_order\n\n"
        "def schedule_fulfillment(prices: list[int], *, weight_g: int = 800) -> dict[str, int]:\n"
        "    return process_order(prices, weight_g=weight_g)\n",
        encoding="utf-8",
    )
    (dest / "jobs" / "reconcile.py").write_text(
        "def reconcile_totals(expected: int, observed: int) -> int:\n"
        "    return observed - expected\n",
        encoding="utf-8",
    )
    (dest / "jobs" / "settlement.py").write_text(
        "def batch_settlement_fee(count: int) -> int:\n"
        "    return count * 30\n",
        encoding="utf-8",
    )
    (dest / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\npythonpath = [\".\"]\ntestpaths = [\"tests\"]\n",
        encoding="utf-8",
    )
    (dest / "tests" / "test_checkout.py").write_text(
        "from api.orders import create_order_endpoint\n"
        "from jobs.fulfillment import schedule_fulfillment\n"
        "from services.checkout import process_order\n"
        "from services.pricing import apply_coupon_discount\n"
        "from services.shipping import compute_shipping_cents\n"
        "from services.tax import compute_tax_cents\n\n"
        "def test_basic_order_flow() -> None:\n"
        "    res = process_order([3000, 3000], coupon_pct=10, weight_g=500)\n"
        "    assert res['subtotal_cents'] == 6000\n"
        "    assert res['discount_cents'] == 600\n"
        "    assert res['tax_cents'] == 405\n"
        "    assert res['shipping_cents'] == 0\n"
        "    assert res['total_cents'] == 5805\n\n"
        "def test_coupon_cap_enforced_at_80_percent() -> None:\n"
        "    assert apply_coupon_discount(10000, 95) == 8000\n\n"
        "def test_tax_basis_points_calculation() -> None:\n"
        "    assert compute_tax_cents(10000, 750) == 750\n\n"
        "def test_shipping_threshold_and_weight() -> None:\n"
        "    assert compute_shipping_cents(500, 6000) == 0\n"
        "    assert compute_shipping_cents(2000, 2000) == 799\n\n"
        "def test_api_and_fulfillment_callers() -> None:\n"
        "    assert create_order_endpoint([6000])['total_cents'] == 6450\n"
        "    assert schedule_fulfillment([6000])['shipping_cents'] == 0\n",
        encoding="utf-8",
    )
    # 180 verbose parametrized passing tests to create genuine ~28-35 KiB `pytest -vv` logs
    (dest / "tests" / "test_catalog_bulk.py").write_text(
        "import pytest\n"
        "from utils.currency import clamp_non_negative, format_cents\n\n"
        "@pytest.mark.parametrize('idx', range(180))\n"
        "def test_catalog_price_formatting_and_validation_item_case(idx: int) -> None:\n"
        "    val = clamp_non_negative(idx * 125)\n"
        "    assert format_cents(val).startswith('$')\n",
        encoding="utf-8",
    )

    subprocess.run(["git", "init", "-q"], cwd=dest, check=True)
    subprocess.run(["git", "config", "user.email", "bench@ontograph.local"], cwd=dest, check=True)
    subprocess.run(["git", "config", "user.name", "Bench"], cwd=dest, check=True)
    subprocess.run(["git", "add", "."], cwd=dest, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial fixture"], cwd=dest, check=True)
    return dest


def _resolve_repo_source(repo_id: str, tmp_fixtures: Path) -> Path:
    if repo_id == "commerce-svc-fixture":
        p = tmp_fixtures / "commerce-svc-fixture"
        if not p.is_dir():
            build_commerce_fixture(p, buggy=False)
        return p
    if repo_id == "commerce-svc-fixture-buggy":
        p = tmp_fixtures / "commerce-svc-fixture-buggy"
        if not p.is_dir():
            build_commerce_fixture(p, buggy=True)
        return p
    if repo_id in ("requests", "date-fns", "chi", "petgraph", "gson", "spdlog"):
        return UNSEEN_ROOT / repo_id
    if repo_id == "sqlalchemy":
        return Path("/home/loki/benchmarks/unseen_sqlalchemy_src")
    if repo_id == "posthog":
        return Path("/home/loki/benchmarks/posthog")
    if repo_id == "nestjs":
        return Path("/home/loki/benchmarks/unseen_nestjs_src")
    if repo_id == "ontograph":
        return REPO_ROOT
    raise ValueError(f"Unknown repo_id: {repo_id}")


def _stdio_probe(
    exe: Path,
    repo: Path,
    cache_dir: Path,
    query: str,
    *,
    bug_mode: str = "auto",
) -> dict[str, Any]:
    env = dict(os.environ)
    env["ONTOGRAPH_CACHE_DIR"] = str(cache_dir)
    t_boot = time.perf_counter()
    proc = subprocess.Popen(
        [
            str(exe),
            "serve",
            "--workspace",
            str(repo),
            "--cache-dir",
            str(cache_dir),
            "--tool-profile",
            "compact",
            "--wire-format",
            "markdown",
            "--bug-mode",
            bug_mode,
            "--no-auto-index",
            "--no-live-sync",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None

    def send(msg: dict[str, Any]) -> None:
        assert proc.stdin is not None
        proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        proc.stdin.flush()

    def recv() -> tuple[bytes, dict[str, Any]]:
        assert proc.stdout is not None
        ln = proc.stdout.readline()
        if not ln:
            err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
            raise RuntimeError(f"EOF from {exe}: {err[:400]}")
        return ln, json.loads(ln)

    try:
        send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "phase-j-probe", "version": "1.0"},
                },
            }
        )
        recv()
        send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tl_raw, tl_doc = recv()
        tl_res_b = len(json.dumps(tl_doc["result"], separators=(",", ":")).encode("utf-8"))
        tl_env_b = len(tl_raw.strip())
        init_ms = (time.perf_counter() - t_boot) * 1000.0

        t_q = time.perf_counter()
        send(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "locate_bug", "arguments": {"query": query}},
            }
        )
        _, call_doc = recv()
        q_ms = (time.perf_counter() - t_q) * 1000.0
        txt = str(call_doc.get("result", {}).get("content", [{}])[0].get("text", ""))
        is_err = bool(call_doc.get("result", {}).get("isError", False))
        return {
            "ok": not is_err,
            "init_ms": round(init_ms, 2),
            "query_ms": round(q_ms, 2),
            "tools_list_result_bytes": tl_res_b,
            "tools_list_envelope_bytes": tl_env_b,
            "response_bytes": len(txt.encode("utf-8")),
            "edit_ready": "EDIT-READY" in txt,
            "response_preview": txt[:320],
            "response_text": txt,
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def run_part_a_offline_v1_vs_v2() -> dict[str, Any]:
    """Compare real historical V1 (f029286) vs V2 across 6 unseen languages + scale repos."""
    probes = [
        (
            "requests",
            "unseen_generalization",
            "python",
            "TooManyRedirects max_redirects",
            "sessions.py",
        ),
        (
            "date-fns",
            "unseen_generalization",
            "typescript",
            "getISOWeekYear startOfISOWeek",
            "getISOWeekYear/index.ts",
        ),
        ("chi", "unseen_generalization", "go", "routeHTTP methodNotAllowed", "mux.go"),
        ("petgraph", "unseen_generalization", "rust", "DirectedGraph Predecessors", "directed.rs"),
        ("gson", "unseen_generalization", "java", "getAdapter FutureTypeAdapter", "Gson.java"),
        ("spdlog", "unseen_generalization", "cpp", "SPDLOG_TO_VERSION", "version.h"),
        (
            "sqlalchemy",
            "prior_benchmark_clean_of_training",
            "python",
            "QueuePool _do_get overflow",
            "pool",
        ),
        (
            "ontograph",
            "dev_regression",
            "python",
            "SharedSessionLedger evaluate_native_read",
            "session_ledger.py",
        ),
        (
            "nestjs",
            "dev_regression_train_overlap",
            "typescript",
            "RoutesResolver registerRouters",
            "routes-resolver",
        ),
    ]
    tmp_root = Path(tempfile.mkdtemp(prefix="og_j_part_a_"))
    results: list[dict[str, Any]] = []
    try:
        for repo_id, cls, lang, query, expected_sub in probes:
            repo_dir = _resolve_repo_source(repo_id, tmp_root)
            if not repo_dir.is_dir():
                continue
            row: dict[str, Any] = {
                "repo_id": repo_id,
                "classification": cls,
                "language": lang,
                "query": query,
                "expected_path_substring": expected_sub,
            }
            for tag, exe in (("V1_f029286", V1_BIN), ("V2_head", V2_BIN)):
                if not exe.is_file():
                    row[tag] = {"available": False}
                    continue
                cdir = tmp_root / f"cache_{repo_id}_{tag}"
                t0 = time.perf_counter()
                idx_p = subprocess.run(
                    [str(exe), "index", str(repo_dir), "--cache-dir", str(cdir)],
                    capture_output=True,
                    text=True,
                    timeout=180,
                )
                idx_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                disk_b = _dir_size_bytes(cdir)
                if idx_p.returncode != 0:
                    row[tag] = {
                        "ok": False,
                        "index_rc": idx_p.returncode,
                        "err": idx_p.stderr[:240],
                    }
                    continue
                pr = _stdio_probe(exe, repo_dir, cdir, query)
                hit = expected_sub.lower() in pr["response_text"].lower()
                row[tag] = {
                    "ok": pr["ok"],
                    "cold_index_ms": idx_ms,
                    "cache_disk_bytes": disk_b,
                    "tools_list_result_bytes": pr["tools_list_result_bytes"],
                    "tools_list_envelope_bytes": pr["tools_list_envelope_bytes"],
                    "query_ms": pr["query_ms"],
                    "response_bytes": pr["response_bytes"],
                    "within_9800_cap": pr["response_bytes"] <= 9800,
                    "edit_ready": pr["edit_ready"],
                    "expected_hit": hit,
                }
            print(
                f"  [Part A] {repo_id:12s} ({lang:10s}) "
                f"V1_hit={row.get('V1_f029286', {}).get('expected_hit')} "
                f"V2_hit={row.get('V2_head', {}).get('expected_hit')} "
                f"V1_ms={row.get('V1_f029286', {}).get('query_ms')} "
                f"V2_ms={row.get('V2_head', {}).get('query_ms')}",
                flush=True,
            )
            results.append(row)

        # Very-large scale check on PostHog (73K+ files): use warm local index if present
        # and record the observed >300s cold-index timeout honestly.
        posthog_dir = Path("/home/loki/benchmarks/posthog_nogit")
        posthog_entry: dict[str, Any] = {
            "available": posthog_dir.is_dir(),
            "cold_index_note": (
                "Fresh cold index of 73,771-file posthog exceeded 300s timeout (~3.6 GiB RSS "
                "observed at 206s during Phase J preflight); warm index latency measured below."
            ),
            "cold_index_exceeded_300s": True,
        }
        if posthog_dir.is_dir():
            from ontograph.config import default_workspace_cache_dir

            cdir_ph = default_workspace_cache_dir(posthog_dir)
            if (cdir_ph / "index.db").is_file():
                posthog_entry["warm_cache_disk_bytes"] = _dir_size_bytes(cdir_ph)
                pr_ex = _stdio_probe(V2_BIN, posthog_dir, cdir_ph, "HogQLExecutor")
                pr_nl = _stdio_probe(
                    V2_BIN, posthog_dir, cdir_ph, "cohort query person properties filter"
                )
                posthog_entry["warm_exact_lookup"] = {
                    "query_ms": pr_ex["query_ms"],
                    "response_bytes": pr_ex["response_bytes"],
                    "ok": pr_ex["ok"],
                }
                posthog_entry["warm_vague_nl"] = {
                    "query_ms": pr_nl["query_ms"],
                    "response_bytes": pr_nl["response_bytes"],
                    "ok": pr_nl["ok"],
                }

        # Synthetic 10,000-file scale check (V1 vs V2 cold index + warm query)
        syn_dir = tmp_root / "synthetic_10k"
        syn_dir.mkdir(parents=True, exist_ok=True)
        for mod_i in range(100):
            mdir = syn_dir / f"pkg_{mod_i:02d}"
            mdir.mkdir(exist_ok=True)
            for f_i in range(100):
                idx_n = mod_i * 100 + f_i
                (mdir / f"mod_{f_i:02d}.py").write_text(
                    f"def compute_metric_{idx_n}(val: int) -> int:\n"
                    f"    return (val * {f_i + 1}) + {mod_i}\n",
                    encoding="utf-8",
                )
        syn_entry: dict[str, Any] = {"file_count": 10000}
        for tag, exe in (("V1_f029286", V1_BIN), ("V2_head", V2_BIN)):
            if not exe.is_file():
                continue
            cdir_s = tmp_root / f"cache_syn10k_{tag}"
            t0 = time.perf_counter()
            sp = subprocess.run(
                [str(exe), "index", str(syn_dir), "--cache-dir", str(cdir_s)],
                capture_output=True,
                text=True,
                timeout=180,
            )
            s_idx_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            if sp.returncode == 0:
                pr_s = _stdio_probe(exe, syn_dir, cdir_s, "compute_metric_7421")
                syn_entry[tag] = {
                    "cold_index_ms": s_idx_ms,
                    "cache_disk_bytes": _dir_size_bytes(cdir_s),
                    "exact_query_ms": pr_s["query_ms"],
                    "response_bytes": pr_s["response_bytes"],
                    "expected_hit": "compute_metric_7421" in pr_s["response_text"],
                }
        print(f"  [Part A] synthetic_10k done: {json.dumps(syn_entry)}", flush=True)
        return {
            "repo_comparisons": results,
            "very_large_posthog_73k": posthog_entry,
            "synthetic_10k_scale": syn_entry,
        }
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def run_part_b_ablations() -> dict[str, Any]:
    """Controlled J.13 component ablations (adaptive controller, GNN, terminal, session)."""
    tmp = Path(tempfile.mkdtemp(prefix="og_j_part_b_"))
    try:
        repo = build_commerce_fixture(tmp / "fix", buggy=True)
        cdir = tmp / "cache"
        sync_workspace(repo, options=SyncOptions(cache_dir=cdir))

        # 1. Adaptive controller ON vs OFF (exact identifier vs vague symptom)
        exact_q = "compute_tax_cents"
        vague_q = "order discount exceeds maximum allowed percentage or tax is ten times too high"
        ctrl_res: dict[str, Any] = {}
        for mode_label, adaptive_on in (("adaptive_on", True), ("adaptive_off_forced_gnn", False)):
            cfg = MCPServerConfig(
                workspace=repo,
                cache_dir=cdir,
                tool_profile="compact",
                wire_format="markdown",
                auto_index=False,
                live_sync=False,
                default_bug_mode="auto",
                adaptive_routing=adaptive_on,
            )
            st = MCPAppState(cfg)
            try:
                t0 = time.perf_counter()
                r_ex = handle_locate_bug(st, LocateBugArgs(query=exact_q))
                ms_ex = round((time.perf_counter() - t0) * 1000.0, 2)
                tr_ex = st.recent_route_diagnostics(limit=1)[-1]
                txt_ex = str(getattr(r_ex.content[0], "text", ""))

                t1 = time.perf_counter()
                r_vg = handle_locate_bug(st, LocateBugArgs(query=vague_q))
                ms_vg = round((time.perf_counter() - t1) * 1000.0, 2)
                tr_vg = st.recent_route_diagnostics(limit=1)[-1]
                txt_vg = str(getattr(r_vg.content[0], "text", ""))

                ctrl_res[mode_label] = {
                    "exact": {
                        "ms": ms_ex,
                        "route": tr_ex.get("final_route"),
                        "ranker": tr_ex.get("final_ranker"),
                        "bytes": len(txt_ex.encode("utf-8")),
                        "hit": "def compute_tax_cents" in txt_ex,
                    },
                    "vague": {
                        "ms": ms_vg,
                        "route": tr_vg.get("final_route"),
                        "ranker": tr_vg.get("final_ranker"),
                        "bytes": len(txt_vg.encode("utf-8")),
                        "hit": ("tax.py" in txt_vg or "pricing.py" in txt_vg),
                    },
                }
            finally:
                st.close()

        # 2. Terminal compression ON vs OFF on real noisy buggy pytest -vv
        o_buf, e_buf = io.BytesIO(), io.BytesIO()
        with contextlib.chdir(repo):
            rc_t, m_t = run_wrapped_command(
                [str(V2_PYTEST), "-vv"],
                workspace=repo,
                cache_dir=cdir,
                stdout_io=o_buf,
                stderr_io=e_buf,
                session_id="ses_ablation_b",
            )
        out_txt = o_buf.getvalue().decode("utf-8", "replace")
        term_res = {
            "exit_code": rc_t,
            "raw_bytes": m_t["raw_bytes"],
            "compressed_bytes": m_t["compressed_bytes"],
            "reduction_pct": m_t["reduction_pct"],
            "retains_tax_failure": "test_tax_basis_points_calculation" in out_txt,
            "retains_coupon_failure": "test_coupon_cap_enforced_at_80_percent" in out_txt,
            "recovery_handle_present": bool(m_t.get("recovery_handle")),
        }

        # 3. Cite frozen Phase 3 held-out GNN metrics directly from frozen JSON (read-only)
        p3_path = REPO_ROOT / "reports" / "phase03" / "test_final_evaluation.json"
        p3_gnn: dict[str, Any] = {}
        if p3_path.is_file():
            p3 = json.loads(p3_path.read_text(encoding="utf-8"))
            e2e = p3.get("end_to_end_metrics", {})
            for k in (
                "weighted_bm25",
                "graph_assisted_c1",
                "mlp_control",
                "compact_gnn",
                "lgb_tuned",
            ):
                if k in e2e:
                    p3_gnn[k] = {
                        "ndcg_at_10": e2e[k].get("ndcg@10"),
                        "mrr": e2e[k].get("mrr"),
                        "hit_at_10": e2e[k].get("hit@10"),
                    }

        return {
            "adaptive_controller": ctrl_res,
            "terminal_compression_pytest_vv": term_res,
            "frozen_phase03_gnn_heldout_n1892": p3_gnn,
            "torch_imported": "torch" in sys.modules,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_part_c_install_ux_check() -> dict[str, Any]:
    """Verify J.16 two-command installation & setup UX contract end-to-end."""
    tmp = Path(tempfile.mkdtemp(prefix="og_j_part_c_"))
    try:
        dist_dir = tmp / "dist"
        tool_dir = tmp / "tools"
        bin_dir = tmp / "bin"
        home_dir = tmp / "home"
        proj_parent = tmp / "Projects"
        repo_a = build_commerce_fixture(proj_parent / "repo_a", buggy=False)
        repo_b = build_commerce_fixture(proj_parent / "repo_b", buggy=False)
        for d in (dist_dir, tool_dir, bin_dir, home_dir):
            d.mkdir(parents=True, exist_ok=True)

        subprocess.run(
            ["uv", "build", "--wheel", "--out-dir", str(dist_dir)],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
        )
        whls = list(dist_dir.glob("*.whl"))
        assert len(whls) == 1
        whl = whls[0]
        whl_bytes = whl.stat().st_size
        with zipfile.ZipFile(whl) as zf:
            names = zf.namelist()
            meta = [n for n in names if n.endswith("/METADATA")][0]
            meta_txt = zf.read(meta).decode("utf-8")
            core_deps = [
                ln
                for ln in meta_txt.splitlines()
                if ln.startswith("Requires-Dist:") and "; extra ==" not in ln
            ]
            stray = [
                n
                for n in names
                if any(
                    bad in n
                    for bad in (
                        "reports/",
                        "artifacts/",
                        "benchmarks/",
                        "Corpus/",
                        ".onnx",
                        ".safetensors",
                        ".pt",
                        ".sqlite",
                        "tests/",
                    )
                )
            ]

        env_inst = dict(os.environ)
        env_inst["UV_TOOL_DIR"] = str(tool_dir)
        env_inst["UV_TOOL_BIN_DIR"] = str(bin_dir)
        subprocess.run(
            ["uv", "tool", "install", "--force", "--offline", "--no-build-isolation", str(whl)],
            env=env_inst,
            check=True,
            capture_output=True,
        )
        og_exe = bin_dir / "ontograph"
        assert og_exe.is_file()

        clean_env = {
            "PATH": f"{bin_dir}:/usr/local/bin:/usr/bin:/bin",
            "HOME": str(home_dir),
            "XDG_CONFIG_HOME": str(home_dir / ".config"),
            "ONTOGRAPH_CACHE_DIR": str(tmp / "og_cache"),
        }
        # Fake detected OpenCode & VS Code config dirs under isolated HOME
        (home_dir / ".config" / "opencode").mkdir(parents=True, exist_ok=True)
        (home_dir / ".copilot").mkdir(parents=True, exist_ok=True)

        # 1. Verify home-directory refusal
        refuse_home = subprocess.run(
            [
                str(og_exe),
                "setup",
                "--client",
                "opencode",
                "--workspace",
                str(home_dir),
                "--scope",
                "global",
                "--dynamic",
                "--allowed-root",
                str(home_dir),
                "--yes",
            ],
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        # 2. Authorize Projects/ parent for multi-client dynamic switching (no per-repo setup)
        setup_ok = subprocess.run(
            [
                str(og_exe),
                "setup",
                "--client",
                "opencode",
                "--client",
                "vscode",
                "--workspace",
                str(repo_a),
                "--scope",
                "global",
                "--dynamic",
                "--allowed-root",
                str(proj_parent),
                "--yes",
            ],
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        status_a = subprocess.run(
            [str(og_exe), "status", "--workspace", str(repo_a), "--json"],
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        status_b = subprocess.run(
            [str(og_exe), "status", "--workspace", str(repo_b), "--json"],
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        oc_plugin = home_dir / ".config" / "opencode" / "plugins" / "ontograph.js"
        oc_cfg = home_dir / ".config" / "opencode" / "opencode.json"
        return {
            "wheel_name": whl.name,
            "wheel_bytes": whl_bytes,
            "wheel_kib": round(whl_bytes / 1024.0, 2),
            "wheel_within_750_kib": whl_bytes <= 750 * 1024,
            "wheel_entries": len(names),
            "core_deps_count": len(core_deps),
            "stray_artifacts_count": len(stray),
            "home_dir_refused": refuse_home.returncode != 0,
            "multi_client_dynamic_setup_rc": setup_ok.returncode,
            "opencode_mcp_config_written": oc_cfg.is_file(),
            "opencode_plugin_written": oc_plugin.is_file(),
            "status_repo_a_rc": status_a.returncode,
            "status_repo_b_rc": status_b.returncode,
            "status_repo_a_state": (
                json.loads(status_a.stdout).get("state")
                if status_a.returncode == 0 and status_a.stdout.strip().startswith("{")
                else "error"
            ),
            "status_repo_b_state": (
                json.loads(status_b.stdout).get("state")
                if status_b.returncode == 0 and status_b.stdout.strip().startswith("{")
                else "error"
            ),
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _score_rubric_text(answer: str, rubric: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    low = answer.lower()
    paths_ok = all(p.lower() in low for p in rubric.get("required_paths", ()))
    syms_ok = all(s.lower() in low for s in rubric.get("required_symbols", ()))
    concepts_ok = all(
        any(opt.lower() in low for opt in group)
        for group in rubric.get("required_concepts_any", ())
    )
    ok = bool(paths_ok and syms_ok and concepts_ok)
    return ok, {
        "paths_ok": paths_ok,
        "symbols_ok": syms_ok,
        "concepts_ok": concepts_ok,
    }


def _score_executable_task(
    repo: Path, verify_expr: str, *, min_tests: int = 185
) -> tuple[bool, dict[str, Any]]:
    pt = subprocess.run(
        [str(V2_PYTEST), "-q"],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=60,
    )
    m_pass = re.search(r"(\d+)\s+passed", pt.stdout)
    passed_n = int(m_pass.group(1)) if m_pass else 0
    expr_p = subprocess.run(
        [str(V2_PY), "-c", verify_expr],
        cwd=repo,
        env={**os.environ, "PYTHONPATH": str(repo)},
        capture_output=True,
        text=True,
        timeout=30,
    )
    ok = pt.returncode == 0 and passed_n >= min_tests and expr_p.returncode == 0
    return ok, {
        "pytest_rc": pt.returncode,
        "passed_tests": passed_n,
        "min_tests_met": passed_n >= min_tests,
        "verify_expr_rc": expr_p.returncode,
        "verify_expr_err": (expr_p.stderr or "")[:200],
    }


def _run_one_live_trial(
    task: dict[str, Any],
    variant: str,
    rep: int,
    *,
    model: str,
    timeout_s: int,
    fixtures_root: Path,
) -> dict[str, Any]:
    task_id = str(task["task_id"])
    repo_id = str(task["repo_id"])
    prompt = str(task["prompt"])
    prompt_sha = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]
    run_id = f"{task_id}_{variant}_r{rep}"
    started = datetime.now(UTC).isoformat()

    tmp = Path(tempfile.mkdtemp(prefix=f"og_j_live_{run_id}_"))
    repo_src = _resolve_repo_source(repo_id, fixtures_root)
    repo = tmp / "repo"
    shutil.copytree(repo_src, repo, symlinks=True)
    cdir = tmp / "og_cache"
    xdg_cfg = tmp / "xdg_cfg"
    (xdg_cfg / "opencode" / "plugins").mkdir(parents=True, exist_ok=True)

    index_ms = 0.0
    index_disk_b = 0
    oc_cfg: dict[str, Any] = {"$schema": "https://opencode.ai/config.json"}
    mcp_expected = variant in ("J1", "J2", "J3")

    if variant == "J1":
        t_idx = time.perf_counter()
        subprocess.run(
            [str(V1_BIN), "index", str(repo), "--cache-dir", str(cdir)],
            check=True,
            capture_output=True,
            timeout=120,
        )
        index_ms = round((time.perf_counter() - t_idx) * 1000.0, 1)
        index_disk_b = _dir_size_bytes(cdir)
        v1_rules = subprocess.run(
            [
                str(V1_PY),
                "-c",
                "from ontograph.mcp.client_configs import generate_ide_rules; "
                "print(generate_ide_rules('opencode').content)",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        ).stdout
        (repo / "AGENTS.md").write_text(v1_rules, encoding="utf-8")
        oc_cfg["mcp"] = {
            "servers": {
                "ontograph": {
                    "type": "local",
                    "command": [
                        str(V1_BIN),
                        "serve",
                        "--workspace",
                        str(repo),
                        "--cache-dir",
                        str(cdir),
                        "--tool-profile",
                        "compact",
                        "--wire-format",
                        "markdown",
                        "--bug-mode",
                        "auto",
                        "--no-auto-index",
                        "--no-live-sync",
                    ],
                }
            }
        }
    elif variant in ("J2", "J3"):
        t_idx = time.perf_counter()
        subprocess.run(
            [str(V2_BIN), "index", str(repo), "--cache-dir", str(cdir)],
            check=True,
            capture_output=True,
            timeout=120,
        )
        index_ms = round((time.perf_counter() - t_idx) * 1000.0, 1)
        index_disk_b = _dir_size_bytes(cdir)
        (repo / "AGENTS.md").write_text(generate_ide_rules("opencode").content, encoding="utf-8")
        gen_cfg = json.loads(
            generate_client_config(
                "opencode",
                repo,
                command=str(V2_BIN),
                tool_profile="compact",
                wire_format="markdown",
            ).content
        )
        gen_cfg["mcp"]["servers"]["ontograph"]["command"].extend(
            ["--cache-dir", str(cdir), "--no-auto-index", "--no-live-sync"]
        )
        oc_cfg["mcp"] = gen_cfg["mcp"]
        if variant == "J3":
            (xdg_cfg / "opencode" / "plugins" / "ontograph.js").write_text(
                render_opencode_plugin_js(command=str(V2_BIN)), encoding="utf-8"
            )

    (xdg_cfg / "opencode" / "opencode.json").write_text(
        json.dumps(oc_cfg, indent=2), encoding="utf-8"
    )

    # Ensure identical PATH with pytest available across ALL variants (J0, J1, J2, J3)
    env = dict(os.environ)
    env["PATH"] = f"{REPO_ROOT / '.venv' / 'bin'}:{env.get('PATH', '')}"
    env["ONTOGRAPH_CACHE_DIR"] = str(cdir)
    env["XDG_CONFIG_HOME"] = str(xdg_cfg)
    env["XDG_DATA_HOME"] = str(tmp / "xdg_data")
    env["XDG_STATE_HOME"] = str(tmp / "xdg_state")
    env["XDG_CACHE_HOME"] = str(tmp / "xdg_cache")
    env["OPENCODE_PASSWORD"] = f"og_j_{run_id}"
    env.pop("ONTOGRAPH_EXPERIMENTAL_MASKING", None)

    oc_srv = subprocess.Popen(
        ["opencode", "serve", "--port", "0"],
        cwd=str(repo),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    t_run0 = time.perf_counter()
    timed_out = False
    mcp_connected = False
    proc_rc = -1
    events: list[dict[str, Any]] = []
    stderr_snip = ""
    try:
        oc_url = ""
        assert oc_srv.stdout is not None
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            ln = oc_srv.stdout.readline()
            if not ln:
                break
            m = re.search(r"http://127\.0\.0\.1:\d+", ln)
            if m:
                oc_url = m.group(0)
                break
        if not oc_url:
            raise RuntimeError("opencode serve did not bind loopback port")

        if mcp_expected:
            for _ in range(35):
                ml = subprocess.run(
                    ["opencode", "mcp", "list", "--server", oc_url],
                    cwd=str(repo),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if "ontograph" in ml.stdout and "connected" in ml.stdout.lower():
                    mcp_connected = True
                    break
                time.sleep(0.3)

        t_run0 = time.perf_counter()
        try:
            proc = subprocess.run(
                [
                    "opencode",
                    "run",
                    "--server",
                    oc_url,
                    "--auto",
                    "--model",
                    model,
                    "--format",
                    "json",
                    prompt,
                ],
                cwd=str(repo),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
            proc_rc = proc.returncode
            stderr_snip = (proc.stderr or "")[:300]
            for line in proc.stdout.splitlines():
                line = line.strip()
                if line.startswith("{"):
                    with contextlib.suppress(json.JSONDecodeError):
                        events.append(json.loads(line))
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            proc_rc = 124
            raw_out = (
                exc.stdout.decode("utf-8", "replace")
                if isinstance(exc.stdout, bytes)
                else (exc.stdout or "")
            )
            for line in raw_out.splitlines():
                line = line.strip()
                if line.startswith("{"):
                    with contextlib.suppress(json.JSONDecodeError):
                        events.append(json.loads(line))

        wall_ms = round((time.perf_counter() - t_run0) * 1000.0, 1)

        # Parse real provider-reported usage & tool calls
        fresh_in = cache_r = cache_w = out_tok = reas_tok = 0
        steps = 0
        tool_calls_total = mcp_calls = failed_mcp_calls = native_shell_calls = 0
        native_read_calls = repeated_reads = terminal_out_bytes = 0
        seen_reads: set[tuple[str, int, int]] = set()
        tool_trace: list[dict[str, Any]] = []
        texts: list[str] = []

        for ev in events:
            et = ev.get("type")
            part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
            if et == "step_finish":
                steps += 1
                tk = part.get("tokens")
                norm = normalize_provider_usage(
                    tk if isinstance(tk, dict) else None,
                    semantics="cached_excluded_from_input",
                )
                if norm["available"]:
                    fresh_in += int(norm["fresh_input_tokens"] or 0)
                    cache_r += int(norm["cache_read_tokens"] or 0)
                    cache_w += int(norm["cache_write_tokens"] or 0)
                    out_tok += int(norm["output_tokens"] or 0)
                    reas_tok += int(norm["reasoning_tokens"] or 0)
            elif et == "tool_use":
                tool_calls_total += 1
                tname = str(part.get("tool") or "")
                st = part.get("state") if isinstance(part.get("state"), dict) else {}
                status = str(st.get("status") or "")
                inp = st.get("input") if isinstance(st.get("input"), dict) else {}
                out_s = str(st.get("output") or "")
                out_b = len(out_s.encode("utf-8", "replace"))
                inp_s = json.dumps(inp, ensure_ascii=False)
                is_mcp = tname.startswith("ontograph") or (
                    tname == "execute" and "ontograph" in inp_s
                )
                if is_mcp:
                    mcp_calls += 1
                    if status != "completed" or "error" in status.lower():
                        failed_mcp_calls += 1
                if tname in ("shell", "bash"):
                    native_shell_calls += 1
                    terminal_out_bytes += out_b
                if tname == "read":
                    native_read_calls += 1
                    key = (
                        str(inp.get("path") or ""),
                        int(inp.get("offset") or 0),
                        int(inp.get("limit") or 0),
                    )
                    if key in seen_reads:
                        repeated_reads += 1
                    seen_reads.add(key)
                tool_trace.append(
                    {
                        "tool": tname,
                        "status": status,
                        "is_mcp": is_mcp,
                        "output_bytes": out_b,
                    }
                )
            elif et == "text":
                texts.append(str(part.get("text") or ""))

        answer = "\n".join(texts)
        scorer = str(task["scorer"])
        if timed_out or proc_rc != 0:
            solved = False
            score_detail: dict[str, Any] = {
                "timed_out": timed_out,
                "proc_rc": proc_rc,
                "stderr": stderr_snip,
            }
        elif scorer == "rubric_text":
            solved, score_detail = _score_rubric_text(answer, task["rubric"])
        elif scorer in ("pytest_and_diff", "pytest_bugfix"):
            min_t = 187 if scorer == "pytest_and_diff" and task_id == "J-D1" else 185
            solved, score_detail = _score_executable_task(
                repo, str(task["verify_test_expr"]), min_tests=min_t
            )
        else:
            solved, score_detail = False, {"error": f"unknown scorer {scorer}"}

        total_in = fresh_in + cache_r + cache_w
        total_tok = total_in + out_tok + reas_tok
        cache_hit_ratio = round(cache_r / total_in, 4) if total_in > 0 else None

        rec: dict[str, Any] = {
            "run_id": run_id,
            "task_id": task_id,
            "category": task["category"],
            "repo_id": repo_id,
            "language": task["language"],
            "variant": variant,
            "rep": rep,
            "model": model,
            "host": "opencode v2.6.6",
            "prompt_sha256": prompt_sha,
            "started_at_utc": started,
            "finished_at_utc": datetime.now(UTC).isoformat(),
            "mcp_expected": mcp_expected,
            "mcp_connected": mcp_connected,
            "cold_index_ms": index_ms,
            "index_disk_bytes": index_disk_b,
            "wall_ms": wall_ms,
            "proc_rc": proc_rc,
            "timed_out": timed_out,
            "steps": steps,
            "tool_calls_total": tool_calls_total,
            "mcp_calls": mcp_calls,
            "failed_mcp_calls": failed_mcp_calls,
            "native_shell_calls": native_shell_calls,
            "native_read_calls": native_read_calls,
            "repeated_reads": repeated_reads,
            "terminal_output_bytes": terminal_out_bytes,
            "provider_usage": {
                "available": total_tok > 0,
                "accounting_semantics": "cached_excluded_from_input",
                "fresh_input_tokens": fresh_in,
                "cache_read_tokens": cache_r,
                "cache_write_tokens": cache_w,
                "total_input_tokens": total_in,
                "output_tokens": out_tok,
                "reasoning_tokens": reas_tok,
                "total_tokens": total_tok,
                "cache_hit_ratio": cache_hit_ratio,
                "cost_usd": 0.0,
            },
            "solved": solved,
            "score_detail": score_detail,
            "tool_trace": tool_trace,
        }
        with _JSONL_LOCK:
            LIVE_JSONL.parent.mkdir(parents=True, exist_ok=True)
            with LIVE_JSONL.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec
    finally:
        oc_srv.terminate()
        try:
            oc_srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            oc_srv.kill()
            oc_srv.wait(timeout=5)
        shutil.rmtree(tmp, ignore_errors=True)


def run_part_d_live(
    manifest: dict[str, Any], *, workers: int = 2, reset: bool = False
) -> list[dict[str, Any]]:
    """Run counterbalanced multi-repetition live real-LLM evaluation."""
    if reset and LIVE_JSONL.is_file():
        LIVE_JSONL.unlink()

    existing: dict[tuple[str, str, int], dict[str, Any]] = {}
    if LIVE_JSONL.is_file():
        for line in LIVE_JSONL.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                key = (str(obj["task_id"]), str(obj["variant"]), int(obj["rep"]))
                existing[key] = obj
            except Exception:
                pass

    pol = manifest["provider_policy"]
    model = str(pol["model"])
    timeout_s = int(pol["per_run_timeout_s"])
    orders: list[list[str]] = list(pol["counterbalance_orders"])
    tasks: list[dict[str, Any]] = list(manifest["live_tasks"])

    fixtures_root = Path(tempfile.mkdtemp(prefix="og_j_fixtures_"))
    try:
        build_commerce_fixture(fixtures_root / "commerce-svc-fixture", buggy=False)
        build_commerce_fixture(fixtures_root / "commerce-svc-fixture-buggy", buggy=True)

        schedule: list[tuple[dict[str, Any], str, int]] = []
        for rep, order in enumerate(orders):
            for task in tasks:
                for variant in order:
                    key = (str(task["task_id"]), variant, rep)
                    if key not in existing:
                        schedule.append((task, variant, rep))

        print(
            f"[Phase J Live] Total scheduled={len(orders)*len(tasks)*4}, "
            f"already_done={len(existing)}, remaining={len(schedule)}, workers={workers}",
            flush=True,
        )

        if workers <= 1:
            for task, variant, rep in schedule:
                r = _run_one_live_trial(
                    task,
                    variant,
                    rep,
                    model=model,
                    timeout_s=timeout_s,
                    fixtures_root=fixtures_root,
                )
                existing[(r["task_id"], r["variant"], int(r["rep"]))] = r
                pu = r["provider_usage"]
                print(
                    f"  DONE {r['run_id']:14s} solved={str(r['solved']):5s} "
                    f"tot={pu['total_tokens']:6d} fresh={pu['fresh_input_tokens']:5d} "
                    f"cache={pu['cache_read_tokens']:6d} mcp={r['mcp_calls']} "
                    f"tools={r['tool_calls_total']} ms={r['wall_ms']}",
                    flush=True,
                )
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                futs = [
                    pool.submit(
                        _run_one_live_trial,
                        task,
                        variant,
                        rep,
                        model=model,
                        timeout_s=timeout_s,
                        fixtures_root=fixtures_root,
                    )
                    for task, variant, rep in schedule
                ]
                for fut in concurrent.futures.as_completed(futs):
                    r = fut.result()
                    existing[(r["task_id"], r["variant"], int(r["rep"]))] = r
                    pu = r["provider_usage"]
                    print(
                        f"  DONE {r['run_id']:14s} solved={str(r['solved']):5s} "
                        f"tot={pu['total_tokens']:6d} fresh={pu['fresh_input_tokens']:5d} "
                        f"cache={pu['cache_read_tokens']:6d} mcp={r['mcp_calls']} "
                        f"tools={r['tool_calls_total']} ms={r['wall_ms']}",
                        flush=True,
                    )
    finally:
        shutil.rmtree(fixtures_root, ignore_errors=True)

    return [existing[k] for k in sorted(existing)]


def aggregate_live_runs(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute J.10 / J.11 metrics strictly including failed trials in numerator."""
    variants = ("J0", "J1", "J2", "J3")
    by_var: dict[str, Any] = {}
    for v in variants:
        vr = [r for r in runs if r["variant"] == v]
        n = len(vr)
        solved_n = sum(1 for r in vr if r["solved"])
        tot_tok_all = sum(int(r["provider_usage"]["total_tokens"]) for r in vr)
        tot_in_all = sum(int(r["provider_usage"]["total_input_tokens"]) for r in vr)
        fresh_all = sum(int(r["provider_usage"]["fresh_input_tokens"]) for r in vr)
        cache_r_all = sum(int(r["provider_usage"]["cache_read_tokens"]) for r in vr)
        cache_w_all = sum(int(r["provider_usage"]["cache_write_tokens"]) for r in vr)
        out_all = sum(int(r["provider_usage"]["output_tokens"]) for r in vr)
        reas_all = sum(int(r["provider_usage"]["reasoning_tokens"]) for r in vr)
        walls = [float(r["wall_ms"]) for r in vr]
        by_var[v] = {
            "trials": n,
            "solved": solved_n,
            "solve_rate_pct": round((solved_n / n) * 100.0, 2) if n else 0.0,
            "sum_total_tokens_all_trials": tot_tok_all,
            "tokens_per_solved_task": round(tot_tok_all / solved_n, 1) if solved_n > 0 else None,
            "fresh_input_per_solved_task": round(fresh_all / solved_n, 1) if solved_n > 0 else None,
            "mean_total_tokens_per_trial": round(tot_tok_all / n, 1) if n else None,
            "mean_total_input_per_trial": round(tot_in_all / n, 1) if n else None,
            "mean_fresh_input_per_trial": round(fresh_all / n, 1) if n else None,
            "mean_cache_read_per_trial": round(cache_r_all / n, 1) if n else None,
            "mean_cache_write_per_trial": round(cache_w_all / n, 1) if n else None,
            "mean_output_per_trial": round(out_all / n, 1) if n else None,
            "mean_reasoning_per_trial": round(reas_all / n, 1) if n else None,
            "aggregate_cache_hit_ratio": (
                round(cache_r_all / tot_in_all, 4) if tot_in_all > 0 else None
            ),
            "median_wall_ms": round(statistics.median(walls), 1) if walls else None,
            "p95_wall_ms": _percentile(walls, 95.0),
            "mean_tool_calls": (
                round(sum(int(r["tool_calls_total"]) for r in vr) / n, 2) if n else 0.0
            ),
            "mean_mcp_calls": round(sum(int(r["mcp_calls"]) for r in vr) / n, 2) if n else 0.0,
            "failed_mcp_calls_total": sum(int(r["failed_mcp_calls"]) for r in vr),
            "repeated_reads_total": sum(int(r["repeated_reads"]) for r in vr),
            "terminal_output_bytes_total": sum(int(r["terminal_output_bytes"]) for r in vr),
            "timeouts_total": sum(1 for r in vr if r.get("timed_out")),
        }

    # Per-task breakdown
    task_ids = sorted({str(r["task_id"]) for r in runs})
    per_task: dict[str, Any] = {}
    for tid in task_ids:
        per_task[tid] = {}
        for v in variants:
            tr = [r for r in runs if r["task_id"] == tid and r["variant"] == v]
            if not tr:
                continue
            sn = sum(1 for r in tr if r["solved"])
            tt = sum(int(r["provider_usage"]["total_tokens"]) for r in tr)
            fi = sum(int(r["provider_usage"]["fresh_input_tokens"]) for r in tr)
            cr = sum(int(r["provider_usage"]["cache_read_tokens"]) for r in tr)
            ti = sum(int(r["provider_usage"]["total_input_tokens"]) for r in tr)
            per_task[tid][v] = {
                "trials": len(tr),
                "solved": sn,
                "tokens_per_solved_task": round(tt / sn, 1) if sn > 0 else None,
                "mean_total_tokens": round(tt / len(tr), 1),
                "mean_fresh_input": round(fi / len(tr), 1),
                "mean_cache_read": round(cr / len(tr), 1),
                "cache_hit_ratio": round(cr / ti, 4) if ti > 0 else None,
                "median_wall_ms": round(statistics.median([float(r["wall_ms"]) for r in tr]), 1),
                "mean_tool_calls": round(sum(int(r["tool_calls_total"]) for r in tr) / len(tr), 2),
                "mean_mcp_calls": round(sum(int(r["mcp_calls"]) for r in tr) / len(tr), 2),
                "terminal_output_bytes_mean": round(
                    sum(int(r["terminal_output_bytes"]) for r in tr) / len(tr), 1
                ),
            }

    def _pct_delta(new_val: float | None, base_val: float | None) -> float | None:
        if new_val is None or base_val is None or base_val == 0:
            return None
        return round(((new_val - base_val) / base_val) * 100.0, 2)

    comparisons = {
        "J3_vs_J0_tokens_per_solved_pct": _pct_delta(
            by_var["J3"]["tokens_per_solved_task"], by_var["J0"]["tokens_per_solved_task"]
        ),
        "J3_vs_J0_fresh_input_per_solved_pct": _pct_delta(
            by_var["J3"]["fresh_input_per_solved_task"], by_var["J0"]["fresh_input_per_solved_task"]
        ),
        "J3_vs_J1_tokens_per_solved_pct": _pct_delta(
            by_var["J3"]["tokens_per_solved_task"], by_var["J1"]["tokens_per_solved_task"]
        ),
        "J3_vs_J2_tokens_per_solved_pct": _pct_delta(
            by_var["J3"]["tokens_per_solved_task"], by_var["J2"]["tokens_per_solved_task"]
        ),
        "J2_vs_J1_tokens_per_solved_pct": _pct_delta(
            by_var["J2"]["tokens_per_solved_task"], by_var["J1"]["tokens_per_solved_task"]
        ),
        "J2_vs_J0_tokens_per_solved_pct": _pct_delta(
            by_var["J2"]["tokens_per_solved_task"], by_var["J0"]["tokens_per_solved_task"]
        ),
    }
    return {
        "by_variant": by_var,
        "per_task": per_task,
        "paired_comparisons": comparisons,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="OntoGraph Phase J benchmark runner")
    ap.add_argument(
        "--part",
        choices=("all", "offline", "part_b", "live", "aggregate"),
        default="all",
    )
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--reset-live", action="store_true")
    args = ap.parse_args()

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    doc: dict[str, Any] = {}
    if OUT_JSON.is_file():
        try:
            doc = json.loads(OUT_JSON.read_text(encoding="utf-8"))
        except Exception:
            doc = {}

    doc["benchmark"] = "phase_j_real_world_validation"
    doc["manifest_version"] = manifest["manifest_version"]
    doc["generated_at_utc"] = datetime.now(UTC).isoformat()
    doc["environment"] = {
        "os": platform.platform(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count() or 1,
        "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2),
        "torch_imported": "torch" in sys.modules,
    }

    if args.part in ("all", "offline"):
        print("[Phase J] Running Part A: Multi-Language & Multi-Scale V1 vs V2...", flush=True)
        doc["part_a_offline_v1_vs_v2"] = run_part_a_offline_v1_vs_v2()
        print("[Phase J] Running Part B: Controlled Component Ablations...", flush=True)
        doc["part_b_ablations"] = run_part_b_ablations()
        print("[Phase J] Running Part C: Installation UX Check (J.16)...", flush=True)
        doc["part_c_install_ux"] = run_part_c_install_ux_check()
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")

    if args.part in ("all", "live"):
        runs = run_part_d_live(manifest, workers=args.workers, reset=args.reset_live)
        doc["part_d_live_llm_summary"] = aggregate_live_runs(runs)
        doc["part_d_live_runs_file"] = str(LIVE_JSONL.relative_to(REPO_ROOT))
        doc["part_d_total_runs_recorded"] = len(runs)

    if args.part == "part_b":
        print("[Phase J] Running Part B: Controlled Component Ablations...", flush=True)
        doc["part_b_ablations"] = run_part_b_ablations()

    if args.part == "aggregate" and LIVE_JSONL.is_file():
        runs = [
            json.loads(ln)
            for ln in LIVE_JSONL.read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        doc["part_d_live_llm_summary"] = aggregate_live_runs(runs)
        by_tr: dict[tuple[str, int], list[dict[str, Any]]] = {}
        for r in runs:
            by_tr.setdefault((str(r["task_id"]), int(r["rep"])), []).append(r)
        clean_runs = [
            r
            for _k, grp in sorted(by_tr.items())
            if len(grp) == 4
            and all(
                int(x["provider_usage"]["total_tokens"]) > 0 and int(x["proc_rc"]) in (0, 124)
                for x in grp
            )
            for r in grp
        ]
        doc["part_d_clean_paired_cohort_summary"] = aggregate_live_runs(clean_runs)
        doc["part_d_clean_paired_runs_count"] = len(clean_runs)
        doc["part_d_provider_zero_token_errors"] = sum(
            1 for r in runs if int(r["provider_usage"]["total_tokens"]) == 0
        )
        doc["part_d_live_runs_file"] = str(LIVE_JSONL.relative_to(REPO_ROOT))
        doc["part_d_total_runs_recorded"] = len(runs)

    doc["environment"]["peak_rss_mib"] = round(
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2
    )
    doc["environment"]["torch_imported"] = "torch" in sys.modules
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print(f"[Phase J] Wrote {OUT_JSON}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
