"""Phase C (Adaptive Optimization Controller) reproducible performance benchmark harness.

Compares on identical pre-indexed snapshots, query sets (Categories A-F), frozen model
artifacts, ranker config (`mode="auto"`), and budgets (`budget="balanced"`):
  1. Phase B baseline (git worktree at commit `e6e63c7`)
  2. Phase C with adaptive routing enabled (`adaptive_routing=True`)
  3. Phase C with adaptive routing disabled (`adaptive_routing=False`, ablation)

Measures pure router latency (p50/p95), cold and repeated-run warm MCP handler latency
(p50/p95), GNN / semantic / BM25 / graph-discovery / escalation invocation counts,
response bytes and estimated tokens, file/symbol accuracy, evidence correctness, peak
process RSS, and `torch` import absence across Small (300), Medium (2,000), Large (10,000),
and real OntoGraph repository scales.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
FROZEN_MODEL_ROOT = REPO_ROOT / "artifacts" / "models"
PHASE_B_COMMIT = "e6e63c7"
DEFAULT_OUT = REPO_ROOT / "reports" / "phase08" / "phase_c_benchmarks.json"


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    xs = sorted(values)
    k = (len(xs) - 1) * (p / 100.0)
    lo = int(k)
    hi = min(len(xs) - 1, lo + 1)
    frac = k - lo
    return round(xs[lo] * (1.0 - frac) + xs[hi] * frac, 4)


def _generate_synthetic_repo(root: Path, total_files: int) -> None:
    """Create a deterministic polyglot repository with real cross-module edges."""
    (root / "src" / "billing").mkdir(parents=True, exist_ok=True)
    (root / "src" / "http").mkdir(parents=True, exist_ok=True)
    (root / "src" / "net").mkdir(parents=True, exist_ok=True)
    (root / "src" / "web").mkdir(parents=True, exist_ok=True)
    (root / "src" / "engine").mkdir(parents=True, exist_ok=True)
    (root / "tests").mkdir(parents=True, exist_ok=True)

    (root / "src" / "billing" / "pricing.py").write_text(
        '"""Core tiered pricing and coupon engine."""\n\n'
        "def compute_tiered_subtotal(amounts: list[float], tax_rate: float = 0.08) -> float:\n"
        "    total = sum(max(0.0, a) for a in amounts)\n"
        "    return round(total * (1.0 + tax_rate), 2)\n\n"
        "class PricingLedger:\n"
        "    def apply_discount_tier(self, amount: float, rate: float) -> float:\n"
        "        return max(0.0, round(amount * (1.0 - rate), 2))\n",
        encoding="utf-8",
    )
    (root / "src" / "billing" / "checkout.py").write_text(
        "from src.billing.pricing import PricingLedger, compute_tiered_subtotal\n\n"
        "def finalize_checkout(amounts: list[float], discount_rate: float = 0.0) -> float:\n"
        "    subtotal = compute_tiered_subtotal(amounts)\n"
        "    return PricingLedger().apply_discount_tier(subtotal, discount_rate)\n\n"
        "def dispatch_payment_webhook(order_id: str, total: float) -> dict[str, object]:\n"
        '    return {"order_id": order_id, "charged_total": total, "idempotent": True}\n',
        encoding="utf-8",
    )
    (root / "src" / "http" / "router.py").write_text(
        "class ServiceRouter:\n"
        "    def route_http(self, method: str, endpoint: str) -> str:\n"
        '        return f"{method} {endpoint}"\n',
        encoding="utf-8",
    )
    (root / "src" / "net" / "router.py").write_text(
        "class ServiceRouter:\n"
        "    def route_packet(self, dest: str, hops: int) -> int:\n"
        "        return max(0, hops - 1)\n",
        encoding="utf-8",
    )
    (root / "src" / "web" / "cart.ts").write_text(
        "export function applyCartCoupon(total: number, code: string): number {\n"
        "  if (!code) return total;\n"
        "  return Math.max(0, total - 10);\n"
        "}\n"
        "export async function submitOrder(coupon: string) {\n"
        '  return fetch("/api/v1/checkout", { method: "POST", '
        "body: JSON.stringify({ coupon }) });\n"
        "}\n",
        encoding="utf-8",
    )
    (root / "src" / "engine" / "ledger.rs").write_text(
        "pub fn reconcile_balance(credits: i64, debits: i64) -> i64 {\n"
        "    credits - debits\n"
        "}\n",
        encoding="utf-8",
    )
    (root / "tests" / "test_checkout.py").write_text(
        "from src.billing.checkout import finalize_checkout\n\n"
        "def test_finalize_checkout() -> None:\n"
        "    assert finalize_checkout([25.0, 15.0], 0.1) > 0\n",
        encoding="utf-8",
    )

    core_count = 7
    remaining = max(0, total_files - core_count)
    for i in range(remaining):
        mod_dir = root / "src" / f"domain_{i // 100:03d}"
        mod_dir.mkdir(parents=True, exist_ok=True)
        if i % 5 == 0:
            (mod_dir / f"worker_{i:05d}.ts").write_text(
                f"export function handleJob{i:05d}(x: number): number {{ return x + {i}; }}\n",
                encoding="utf-8",
            )
        else:
            prev_imp = (
                f"from src.domain_{(i - 1) // 100:03d}.mod_{i - 1:05d} import step_{i - 1:05d}\n"
                if (i > 0 and (i - 1) % 5 != 0 and i % 4 == 1)
                else ""
            )
            call_expr = (
                f"step_{i - 1:05d}(val) + {i}"
                if prev_imp
                else f"val + {i}"
            )
            (mod_dir / f"mod_{i:05d}.py").write_text(
                f"{prev_imp}def step_{i:05d}(val: int) -> int:\n    return {call_expr}\n",
                encoding="utf-8",
            )


def _synthetic_queries() -> list[dict[str, Any]]:
    return [
        # Category A: Exact symbol and file queries
        {
            "id": "A1",
            "category": "A_exact",
            "args": {"symbols": ["compute_tiered_subtotal"], "budget": "balanced"},
            "expected_paths": ["src/billing/pricing.py"],
            "expected_token": "compute_tiered_subtotal",
        },
        {
            "id": "A2",
            "category": "A_exact",
            "args": {"paths": ["src/billing/checkout.py"], "budget": "balanced"},
            "expected_paths": ["src/billing/checkout.py"],
            "expected_token": "finalize_checkout",
        },
        {
            "id": "A3",
            "category": "A_exact",
            "args": {"query": "PricingLedger.apply_discount_tier", "budget": "balanced"},
            "expected_paths": ["src/billing/pricing.py"],
            "expected_token": "apply_discount_tier",
        },
        # Category B: Crash and traceback investigations
        {
            "id": "B1",
            "category": "B_crash",
            "args": {
                "query": (
                    "Traceback (most recent call last):\n"
                    '  File "src/billing/pricing.py", line 4, in compute_tiered_subtotal\n'
                    "ZeroDivisionError: division by zero"
                ),
                "budget": "balanced",
            },
            "expected_paths": ["src/billing/pricing.py"],
            "expected_token": "compute_tiered_subtotal",
        },
        {
            "id": "B2",
            "category": "B_crash",
            "args": {
                "query": (
                    "Traceback (most recent call last):\n"
                    '  File "src/billing/checkout.py", line 4, in finalize_checkout\n'
                    '  File "src/billing/pricing.py", line 4, in compute_tiered_subtotal\n'
                    "ValueError: invalid tax rate"
                ),
                "budget": "balanced",
            },
            "expected_paths": ["src/billing/pricing.py", "src/billing/checkout.py"],
            "expected_token": "compute_tiered_subtotal",
        },
        # Category C: Vague silent bugs
        {
            "id": "C1",
            "category": "C_vague_bug",
            "args": {
                "query": "wrong total calculated for tiered checkout discounts and tax_rate",
                "budget": "balanced",
            },
            "expected_paths": ["src/billing/pricing.py", "src/billing/checkout.py"],
            "expected_token": "discount",
        },
        {
            "id": "C2",
            "category": "C_vague_bug",
            "args": {
                "query": "intermittent duplicate payment webhook charged_total mismatch",
                "budget": "balanced",
            },
            "expected_paths": ["src/billing/checkout.py"],
            "expected_token": "dispatch_payment_webhook",
        },
        # Category D: Cross-module feature requests
        {
            "id": "D1",
            "category": "D_feature",
            "args": {
                "query": "Implement retry backoff for dispatch_payment_webhook checkout delivery",
                "budget": "balanced",
            },
            "expected_paths": ["src/billing/checkout.py"],
            "expected_token": "dispatch_payment_webhook",
        },
        {
            "id": "D2",
            "category": "D_feature",
            "args": {
                "query": "Add promotional discount validation to finalize_checkout and pricing",
                "budget": "balanced",
            },
            "expected_paths": ["src/billing/checkout.py", "src/billing/pricing.py"],
            "expected_token": "finalize_checkout",
        },
        # Category E: Architecture understanding
        {
            "id": "E1",
            "category": "E_architecture",
            "args": {
                "query": "Explain the repository architecture and module boundaries",
                "budget": "balanced",
            },
            "expected_paths": [],  # Any valid non-empty repo-map architecture response
            "expected_token": "",
        },
        # Category F: Ambiguous requests
        {
            "id": "F1",
            "category": "F_ambiguous",
            "args": {"symbols": ["ServiceRouter"], "budget": "balanced"},
            "expected_paths": ["src/http/router.py", "src/net/router.py"],
            "expected_token": "ServiceRouter",
        },
        {
            "id": "F2",
            "category": "F_ambiguous",
            "args": {
                "symbols": ["ServiceRouter"],
                "query": "ServiceRouter packet hops network routing",
                "budget": "balanced",
            },
            "expected_paths": ["src/net/router.py"],
            "expected_token": "route_packet",
        },
    ]


def _ontograph_real_queries() -> list[dict[str, Any]]:
    return [
        {
            "id": "R_A1",
            "category": "A_exact",
            "args": {"symbols": ["resolve_durable_launcher"], "budget": "balanced"},
            "expected_paths": ["src/ontograph/setup_ux.py"],
            "expected_token": "resolve_durable_launcher",
        },
        {
            "id": "R_A2",
            "category": "A_exact",
            "args": {"paths": ["src/ontograph/mcp/config.py"], "budget": "balanced"},
            "expected_paths": ["src/ontograph/mcp/config.py"],
            "expected_token": "MCPServerConfig",
        },
        {
            "id": "R_B1",
            "category": "B_crash",
            "args": {
                "query": (
                    "Traceback (most recent call last):\n"
                    '  File "src/ontograph/workspace.py", line 40, in validate_relative_path\n'
                    "WorkspaceSecurityError: path escapes workspace jail"
                ),
                "budget": "balanced",
            },
            "expected_paths": ["src/ontograph/workspace.py"],
            "expected_token": "WorkspaceJail",
        },
        {
            "id": "R_C1",
            "category": "C_vague_bug",
            "args": {
                "query": "intermittent symlink escape during provisional lexical fallback scan",
                "budget": "balanced",
            },
            "expected_paths": ["src/ontograph/mcp/handlers.py", "src/ontograph/workspace.py"],
            "expected_token": "_quick_unindexed_lexical_fallback",
        },
        {
            "id": "R_D1",
            "category": "D_feature",
            "args": {
                "query": "Implement a new MCP client config generator in client_configs",
                "budget": "balanced",
            },
            "expected_paths": ["src/ontograph/mcp/client_configs.py"],
            "expected_token": "generate_client_config",
        },
        {
            "id": "R_E1",
            "category": "E_architecture",
            "args": {
                "query": "Explain the repository architecture and module boundaries",
                "budget": "balanced",
            },
            "expected_paths": [],
            "expected_token": "",
        },
    ]


def _benchmark_pure_router(iterations: int = 200) -> dict[str, Any]:
    """Measure pure AdaptiveOptimizationController.decide latency (zero I/O)."""
    sys.path.insert(0, str(REPO_ROOT / "src"))
    from ontograph.intelligence.contracts import InputKind, RouteRequest
    from ontograph.intelligence.router import AdaptiveOptimizationController

    ctrl = AdaptiveOptimizationController(enabled=True)
    requests = [
        RouteRequest(query="What is the weather on Mars?", tool_name="locate_bug"),
        RouteRequest(query="Fix a typo in README.md", tool_name="locate_bug"),
        RouteRequest(query="compute_tiered_subtotal", tool_name="locate_bug"),
        RouteRequest(explicit_symbols=("compute_tiered_subtotal",), tool_name="locate_bug"),
        RouteRequest(explicit_paths=("src/billing/pricing.py",), tool_name="locate_bug"),
        RouteRequest(query="src/billing/pricing.py:3-9", tool_name="locate_bug"),
        RouteRequest(query="PricingLedger.apply_discount_tier", tool_name="locate_bug"),
        RouteRequest(
            query="Could you please help me find the exact definition of compute_tiered_subtotal?",
            tool_name="locate_bug",
        ),
        RouteRequest(
            query=(
                "Traceback (most recent call last):\n"
                '  File "src/billing/pricing.py", line 4, in compute_tiered_subtotal\n'
                "ZeroDivisionError: division by zero"
            ),
            tool_name="locate_bug",
        ),
        RouteRequest(
            query="src/web/cart.ts(3,12): error TS2345: Type mismatch",
            tool_name="locate_bug",
        ),
        RouteRequest(
            query="OperationalError: SQLSTATE[42P01] relation orders does not exist",
            tool_name="locate_bug",
        ),
        RouteRequest(
            query="wrong total calculated for tiered discounts",
            tool_name="locate_bug",
        ),
        RouteRequest(
            query="intermittent cross-module state corruption across checkout and billing",
            tool_name="locate_bug",
        ),
        RouteRequest(
            query="Explain the repository architecture and module boundaries",
            tool_name="locate_bug",
        ),
        RouteRequest(
            query="Implement webhook retry backoff with exponential jitter",
            tool_name="locate_bug",
        ),
        RouteRequest(
            query="What is the blast radius of refactoring compute_tiered_subtotal?",
            tool_name="locate_bug",
        ),
        RouteRequest(
            tool_name="compress_output",
            input_kind=InputKind.TERMINAL_OUTPUT,
            command_output="3 passed in 0.10s\n",
        ),
        RouteRequest(
            tool_name="compress_output",
            input_kind=InputKind.TERMINAL_OUTPUT,
            command_output="\n".join(
                f"FAILED test_{i}.py::test_x - AssertionError" for i in range(25)
            ),
        ),
    ]
    # Warm up regex caches
    for r in requests:
        ctrl.decide(r)

    samples_ms: list[float] = []
    for _ in range(iterations):
        for r in requests:
            t0 = time.perf_counter()
            ctrl.decide(r)
            samples_ms.append((time.perf_counter() - t0) * 1000.0)

    return {
        "total_decisions": len(samples_ms),
        "unique_requests": len(requests),
        "iterations": iterations,
        "mean_ms": round(statistics.mean(samples_ms), 4),
        "p50_ms": _percentile(samples_ms, 50.0),
        "p95_ms": _percentile(samples_ms, 95.0),
        "p99_ms": _percentile(samples_ms, 99.0),
        "max_ms": round(max(samples_ms), 4),
        "target_p95_ms": 2.0,
        "meets_target": _percentile(samples_ms, 95.0) < 2.0,
    }


def _worker_mode(payload_path: Path) -> None:
    """Isolated subprocess worker executing one `(scale, variant)` benchmark cleanly."""
    spec = json.loads(payload_path.read_text(encoding="utf-8"))
    variant = str(spec["variant"])
    repo = Path(spec["repo"])
    cache = Path(spec["cache"])
    queries: list[dict[str, Any]] = spec["queries"]
    warm_repeats = int(spec["warm_repeats"])
    adaptive_routing = bool(spec["adaptive_routing"])

    import ontograph.inference.gnn_ranker as gnn_mod
    import ontograph.retrieval.service as rsvc
    from ontograph.mcp.config import MCPServerConfig
    from ontograph.mcp.handlers import LocateBugArgs, handle_locate_bug
    from ontograph.mcp.lifecycle import MCPAppState

    counts = {"bm25": 0, "semantic": 0, "graph_disc": 0, "gnn": 0}
    orig_bm25 = rsvc.run_fts_bm25
    orig_sem = rsvc.run_optional_semantic_channel
    orig_gdisc = rsvc.discover_graph_candidates
    orig_gnn = gnn_mod.CompactGNNRanker.score

    def _bm25(*a: Any, **kw: Any) -> Any:
        counts["bm25"] += 1
        return orig_bm25(*a, **kw)

    def _sem(*a: Any, **kw: Any) -> Any:
        counts["semantic"] += 1
        return orig_sem(*a, **kw)

    def _gdisc(*a: Any, **kw: Any) -> Any:
        counts["graph_disc"] += 1
        return orig_gdisc(*a, **kw)

    def _gnn(self: Any, *a: Any, **kw: Any) -> Any:
        counts["gnn"] += 1
        return orig_gnn(self, *a, **kw)

    rsvc.run_fts_bm25 = _bm25  # type: ignore[assignment]
    rsvc.run_optional_semantic_channel = _sem  # type: ignore[assignment]
    rsvc.discover_graph_candidates = _gdisc  # type: ignore[assignment]
    gnn_mod.CompactGNNRanker.score = _gnn  # type: ignore[method-assign]

    def _make_state(wire_format: str = "json") -> MCPAppState:
        kw: dict[str, Any] = {
            "workspace": repo,
            "cache_dir": cache,
            "auto_index": False,
            "live_sync": False,
            "wire_format": wire_format,
            "default_bug_mode": "auto",
            "model_root": FROZEN_MODEL_ROOT,
        }
        if variant != "phase_b":
            kw["adaptive_routing"] = adaptive_routing
        return MCPAppState(MCPServerConfig(**kw))

    def _extract_paths(doc: dict[str, Any]) -> list[str]:
        table = doc.get("paths", [])
        out: list[str] = []
        for it in doc.get("items", []):
            p = it.get("p")
            if isinstance(p, int) and 0 <= p < len(table):
                out.append(str(table[p]))
            elif isinstance(p, str):
                out.append(p)
        return out

    # 1. Cold run: fresh MCPAppState per query
    cold_records: list[dict[str, Any]] = []
    for q in queries:
        st_c = _make_state("json")
        try:
            snap_c = dict(counts)
            t0 = time.perf_counter()
            res = handle_locate_bug(st_c, LocateBugArgs(**q["args"]))
            ms = (time.perf_counter() - t0) * 1000.0
            raw_txt = res.content[0].text if res.content else "{}"
            doc = json.loads(raw_txt)
            paths = _extract_paths(doc)
            exp = list(q["expected_paths"])
            top1_ok = (len(paths) >= 1) if not exp else (bool(paths) and paths[0] in exp)
            top3_ok = (len(paths) >= 1) if not exp else any(p in exp for p in paths[:3])
            ev_tok = str(q.get("expected_token", ""))
            ev_ok = (
                (doc.get("st") == "OK" and len(paths) >= 1)
                if not ev_tok
                else (ev_tok in raw_txt and top3_ok)
            )
            esc_cnt = 0
            route_val = "phase_b_legacy"
            if variant != "phase_b":
                trs = st_c.recent_route_diagnostics(limit=1)
                if trs:
                    esc_cnt = len(trs[-1].get("escalations", []))
                    route_val = str(trs[-1].get("final_route", "unknown"))
            cold_records.append(
                {
                    "id": q["id"],
                    "category": q["category"],
                    "ms": round(ms, 4),
                    "status": doc.get("st"),
                    "ranker": doc.get("ranker"),
                    "route": route_val,
                    "bytes": len(raw_txt.encode("utf-8")),
                    "est_tokens": int(doc.get("tok", {}).get("t", len(raw_txt) // 3)),
                    "bm25": counts["bm25"] - snap_c["bm25"],
                    "semantic": counts["semantic"] - snap_c["semantic"],
                    "graph_disc": counts["graph_disc"] - snap_c["graph_disc"],
                    "gnn": counts["gnn"] - snap_c["gnn"],
                    "escalations": esc_cnt,
                    "top1_ok": top1_ok,
                    "top3_ok": top3_ok,
                    "evidence_ok": ev_ok,
                }
            )
        finally:
            st_c.close()

    # 2. Warm runs: single warmed MCPAppState, `warm_repeats` passes over all queries
    st_w = _make_state("json")
    warm_records: list[dict[str, Any]] = []
    try:
        # 1 warm-up pass
        for q in queries:
            handle_locate_bug(st_w, LocateBugArgs(**q["args"]))
        for _rep in range(warm_repeats):
            for q in queries:
                snap_w = dict(counts)
                t0 = time.perf_counter()
                res = handle_locate_bug(st_w, LocateBugArgs(**q["args"]))
                ms = (time.perf_counter() - t0) * 1000.0
                raw_txt = res.content[0].text if res.content else "{}"
                doc = json.loads(raw_txt)
                esc_cnt = 0
                if variant != "phase_b":
                    trs = st_w.recent_route_diagnostics(limit=1)
                    if trs:
                        esc_cnt = len(trs[-1].get("escalations", []))
                warm_records.append(
                    {
                        "id": q["id"],
                        "category": q["category"],
                        "ms": round(ms, 4),
                        "bytes": len(raw_txt.encode("utf-8")),
                        "est_tokens": int(doc.get("tok", {}).get("t", len(raw_txt) // 3)),
                        "bm25": counts["bm25"] - snap_w["bm25"],
                        "semantic": counts["semantic"] - snap_w["semantic"],
                        "graph_disc": counts["graph_disc"] - snap_w["graph_disc"],
                        "gnn": counts["gnn"] - snap_w["gnn"],
                        "escalations": esc_cnt,
                    }
                )
    finally:
        st_w.close()

    # 3. Markdown inline byte cap audit
    st_md = _make_state("markdown")
    md_max_bytes = 0
    try:
        for q in queries:
            r_md = handle_locate_bug(st_md, LocateBugArgs(**q["args"]))
            txt_md = r_md.content[0].text if r_md.content else ""
            md_max_bytes = max(md_max_bytes, len(txt_md.encode("utf-8")))
    finally:
        st_md.close()

    rss_kib = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)

    def _agg(recs: list[dict[str, Any]]) -> dict[str, Any]:
        ms_list = [float(r["ms"]) for r in recs]
        return {
            "runs": len(recs),
            "mean_ms": round(statistics.mean(ms_list), 4) if ms_list else 0.0,
            "p50_ms": _percentile(ms_list, 50.0),
            "p95_ms": _percentile(ms_list, 95.0),
            "gnn_calls": sum(int(r["gnn"]) for r in recs),
            "semantic_calls": sum(int(r["semantic"]) for r in recs),
            "bm25_calls": sum(int(r["bm25"]) for r in recs),
            "graph_disc_calls": sum(int(r["graph_disc"]) for r in recs),
            "escalations": sum(int(r["escalations"]) for r in recs),
            "mean_bytes": round(statistics.mean([int(r["bytes"]) for r in recs]), 1)
            if recs
            else 0.0,
            "mean_est_tokens": round(statistics.mean([int(r["est_tokens"]) for r in recs]), 1)
            if recs
            else 0.0,
        }

    cats = sorted({q["category"] for q in queries})
    by_category: dict[str, Any] = {}
    for cat in cats:
        c_recs = [r for r in cold_records if r["category"] == cat]
        w_recs = [r for r in warm_records if r["category"] == cat]
        by_category[cat] = {
            "cold": _agg(c_recs),
            "warm": _agg(w_recs),
            "top1_accuracy": round(sum(1 for r in c_recs if r["top1_ok"]) / max(1, len(c_recs)), 4),
            "top3_accuracy": round(sum(1 for r in c_recs if r["top3_ok"]) / max(1, len(c_recs)), 4),
            "evidence_accuracy": round(
                sum(1 for r in c_recs if r["evidence_ok"]) / max(1, len(c_recs)), 4
            ),
        }

    out = {
        "variant": variant,
        "adaptive_routing": adaptive_routing,
        "torch_imported": "torch" in sys.modules,
        "peak_rss_kib": rss_kib,
        "md_max_bytes": md_max_bytes,
        "overall_cold": _agg(cold_records),
        "overall_warm": _agg(warm_records),
        "overall_top1_accuracy": round(
            sum(1 for r in cold_records if r["top1_ok"]) / max(1, len(cold_records)), 4
        ),
        "overall_top3_accuracy": round(
            sum(1 for r in cold_records if r["top3_ok"]) / max(1, len(cold_records)), 4
        ),
        "overall_evidence_accuracy": round(
            sum(1 for r in cold_records if r["evidence_ok"]) / max(1, len(cold_records)), 4
        ),
        "by_category": by_category,
        "cold_queries": cold_records,
    }
    print(json.dumps(out))


def _run_subprocess_variant(
    *,
    src_dir: Path,
    variant: str,
    repo: Path,
    cache: Path,
    queries: list[dict[str, Any]],
    warm_repeats: int,
    adaptive_routing: bool,
) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
        json.dump(
            {
                "variant": variant,
                "repo": str(repo),
                "cache": str(cache),
                "queries": queries,
                "warm_repeats": warm_repeats,
                "adaptive_routing": adaptive_routing,
            },
            tf,
        )
        spec_path = Path(tf.name)
    try:
        env = {**os.environ, "PYTHONPATH": str(src_dir)}
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--worker", str(spec_path)],
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=240,
        )
        return json.loads(proc.stdout)  # type: ignore[no-any-return]
    finally:
        spec_path.unlink(missing_ok=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="Phase C Adaptive Controller Benchmark Harness")
    ap.add_argument("--worker", type=str, default=None, help="Internal subprocess worker mode")
    ap.add_argument("--out", type=str, default=str(DEFAULT_OUT))
    ap.add_argument("--warm-repeats", type=int, default=5)
    ap.add_argument("--router-iters", type=int, default=200)
    args = ap.parse_args()

    if args.worker:
        _worker_mode(Path(args.worker))
        return 0

    sys.path.insert(0, str(REPO_ROOT / "src"))
    from ontograph.index.pipeline import SyncOptions, sync_workspace

    router_micro = _benchmark_pure_router(iterations=args.router_iters)

    work_tmp = Path(tempfile.mkdtemp(prefix="ontograph_phase_c_bench_"))
    wt_dir = work_tmp / "phase_b_wt"
    results: dict[str, Any] = {
        "benchmark_version": "phase_c_v1",
        "phase_b_commit": PHASE_B_COMMIT,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
        "warm_repeats": args.warm_repeats,
        "pure_router_microbenchmark": router_micro,
        "scales": {},
        "notes": [
            "100K+ file real local repository not present on disk; Small (300), Medium (2,000), "
            "Large (10,000), and real OntoGraph repository scales were benchmarked.",
            "Do not extrapolate full multi-turn live-agent token savings from this "
            "single-request microbenchmark (full live-agent comparisons belong to Phase J).",
        ],
    }

    try:
        subprocess.run(
            ["git", "worktree", "add", "--detach", str(wt_dir), PHASE_B_COMMIT],
            cwd=str(REPO_ROOT),
            check=True,
            capture_output=True,
            text=True,
        )

        scale_defs: list[tuple[str, int | None, list[dict[str, Any]]]] = [
            ("real_ontograph", None, _ontograph_real_queries()),
            ("small_300", 300, _synthetic_queries()),
            ("medium_2000", 2000, _synthetic_queries()),
            ("large_10000", 10000, _synthetic_queries()),
        ]

        for scale_name, num_files, queries in scale_defs:
            cache_dir = work_tmp / f"cache_{scale_name}"
            if num_files is None:
                repo_dir = REPO_ROOT
            else:
                repo_dir = work_tmp / f"repo_{scale_name}"
                _generate_synthetic_repo(repo_dir, num_files)

            t_idx0 = time.perf_counter()
            rep = sync_workspace(repo_dir, SyncOptions(cache_dir=cache_dir))
            idx_s = round(time.perf_counter() - t_idx0, 3)

            scale_out: dict[str, Any] = {
                "indexed_files": int(rep.indexed_files),
                "index_time_s": idx_s,
                "query_count": len(queries),
                "variants": {},
            }
            for v_name, src_p, adap_flag in (
                ("phase_b", wt_dir / "src", False),
                ("phase_c_on", REPO_ROOT / "src", True),
                ("phase_c_off", REPO_ROOT / "src", False),
            ):
                scale_out["variants"][v_name] = _run_subprocess_variant(
                    src_dir=src_p,
                    variant=v_name,
                    repo=repo_dir,
                    cache=cache_dir,
                    queries=queries,
                    warm_repeats=args.warm_repeats,
                    adaptive_routing=adap_flag,
                )
            results["scales"][scale_name] = scale_out

    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(wt_dir)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
        )
        shutil.rmtree(work_tmp, ignore_errors=True)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")

    # Compact console summary
    print(f"Pure Router Microbenchmark ({router_micro['total_decisions']} decisions):")
    print(
        f"  p50={router_micro['p50_ms']:.4f} ms, p95={router_micro['p95_ms']:.4f} ms, "
        f"max={router_micro['max_ms']:.4f} ms (target < 2.0 ms: {router_micro['meets_target']})"
    )
    for s_name, s_data in results["scales"].items():
        print(
            f"\nScale: {s_name} (indexed={s_data['indexed_files']}, "
            f"idx={s_data['index_time_s']}s)"
        )
        for v_name, v_data in s_data["variants"].items():
            oc = v_data["overall_cold"]
            ow = v_data["overall_warm"]
            t1 = v_data["overall_top1_accuracy"]
            t3 = v_data["overall_top3_accuracy"]
            print(
                f"  {v_name:11s} | cold p50={oc['p50_ms']:6.2f}ms p95={oc['p95_ms']:6.2f}ms "
                f"| warm p50={ow['p50_ms']:5.2f}ms p95={ow['p95_ms']:6.2f}ms "
                f"| cold GNN={oc['gnn_calls']:2d} sem={oc['semantic_calls']:2d} "
                f"bm25={oc['bm25_calls']:2d} esc={oc['escalations']:2d} "
                f"| top1={t1:.2f} top3={t3:.2f} "
                f"| RSS={v_data['peak_rss_kib'] / 1024:.1f}MiB md_max={v_data['md_max_bytes']}B "
                f"torch={v_data['torch_imported']}"
            )
    print(f"\nSaved JSON receipt: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
