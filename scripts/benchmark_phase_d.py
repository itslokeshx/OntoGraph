"""Phase D reproducible benchmark comparing V0 (a90115b) .. V5 across real & synthetic scales."""

from __future__ import annotations

import argparse
import contextlib
import gc
import json
import math
import os
import platform
import resource
import subprocess
import sys
import tarfile
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class BenchCase:
    cid: str
    category: str
    query: str
    gold_paths: tuple[str, ...]
    explicit_paths: tuple[str, ...] = ()
    explicit_symbols: tuple[str, ...] = ()
    stack: str = ""
    expected_symbol: str = ""


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(math.ceil((p / 100.0) * len(s))) - 1))
    return round(float(s[idx]), 4)


def _dcg_at_k(ranked_paths: list[str], gold: set[str], k: int = 10) -> float:
    dcg = 0.0
    for i, p in enumerate(ranked_paths[:k], start=1):
        if p in gold:
            dcg += 1.0 / math.log2(i + 1.0)
    idcg = sum(1.0 / math.log2(i + 1.0) for i in range(1, min(k, len(gold)) + 1))
    return (dcg / idcg) if idcg > 0 else 0.0


def _dir_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for root, _, files in os.walk(path):
        for fn in files:
            with contextlib.suppress(OSError):
                total += (Path(root) / fn).stat().st_size
    return total


def _build_synthetic_repo(root: Path, total_files: int) -> list[BenchCase]:
    """Generate a realistic multi-module repo of `total_files` files with known causal chains."""
    for sub in ("gateway", "orders", "inventory", "billing", "auth", "web", "util", "filler"):
        (root / "src" / sub).mkdir(parents=True, exist_ok=True)

    (root / "src" / "util" / "telemetry.py").write_text(
        "def record_metric(name: str, val: int) -> None:\n    _ = (name, val)\n",
        encoding="utf-8",
    )
    (root / "src" / "gateway" / "zzz_checkout.py").write_text(
        "from src.orders.reservation import reserve_inventory_slot\n"
        "from src.util.telemetry import record_metric\n\n"
        "def submit_checkout_order(sku: str, qty: int) -> dict:\n"
        "    record_metric('checkout', qty)\n"
        "    if qty <= 0:\n"
        "        raise ValueError('HTTP 502 invalid order quantity')\n"
        "    return reserve_inventory_slot(sku, qty)\n",
        encoding="utf-8",
    )
    (root / "src" / "orders" / "reservation.py").write_text(
        "from src.inventory.bin_ledger import decrement_shelf_units\n"
        "from src.util.telemetry import record_metric\n\n"
        "def reserve_inventory_slot(sku: str, qty: int) -> dict:\n"
        "    record_metric('reserve', qty)\n"
        "    left = decrement_shelf_units(sku, qty)\n"
        "    if left < 0:\n"
        "        raise RuntimeError('SQLSTATE 23505 oversold unit')\n"
        "    return {'sku': sku, 'left': left}\n",
        encoding="utf-8",
    )
    # Leaf file with zero checkout/order/reservation words — must be reached via graph!
    (root / "src" / "inventory" / "bin_ledger.py").write_text(
        "BINS = {'SKU-1': 10}\n\n"
        "def decrement_shelf_units(sku: str, qty: int) -> int:\n"
        "    BINS[sku] = BINS.get(sku, 0) - qty\n"
        "    return BINS[sku]\n",
        encoding="utf-8",
    )
    (root / "src" / "auth" / "session_guard.py").write_text(
        "from src.auth.token_codec import verify_signed_claim\n"
        "from src.util.telemetry import record_metric\n\n"
        "def authenticate_bearer_request(header: str) -> str:\n"
        "    record_metric('auth', 1)\n"
        "    return verify_signed_claim(header)\n",
        encoding="utf-8",
    )
    (root / "src" / "auth" / "token_codec.py").write_text(
        "def verify_signed_claim(raw: str) -> str:\n"
        "    if not raw.startswith('Bearer '):\n"
        "        raise PermissionError('HTTP 401 unauthorized token')\n"
        "    return raw[7:]\n",
        encoding="utf-8",
    )
    (root / "src" / "billing" / "invoice_tax.py").write_text(
        "def calculate_prorated_tax(subtotal: int, bps: int) -> int:\n"
        "    return (subtotal * bps) // 1000\n",
        encoding="utf-8",
    )
    (root / "src" / "web" / "orderApi.ts").write_text(
        "export async function submitCheckoutPayload(sku: string): Promise<Response> {\n"
        "  // TS2322 guard for checkout payload\n"
        "  return fetch('/api/checkout', { method: 'POST', body: sku });\n"
        "}\n",
        encoding="utf-8",
    )
    (root / "src" / "billing" / "norm_a.py").write_text(
        "def normalize_record(row: dict) -> dict:\n    return dict(row)\n",
        encoding="utf-8",
    )
    (root / "src" / "orders" / "norm_b.py").write_text(
        "def normalize_record(row: dict) -> dict:\n"
        "    return {k: str(v) for k, v in row.items()}\n",
        encoding="utf-8",
    )

    core_count = 10
    filler_n = max(0, total_files - core_count)
    for i in range(filler_n):
        subdir = root / "src" / "filler" / f"g{i // 500:03d}"
        subdir.mkdir(parents=True, exist_ok=True)
        imp = "from src.util.telemetry import record_metric\n" if i % 10 == 0 else ""
        call = "    record_metric('f', x)\n" if i % 10 == 0 else ""
        (subdir / f"a_mod_{i:05d}.py").write_text(
            f"{imp}def filler_compute_{i}(x: int) -> int:\n{call}    return x + {i}\n",
            encoding="utf-8",
        )

    return [
        BenchCase(
            "D01_exact_sym",
            "1_exact_symbol",
            "calculate_prorated_tax",
            ("src/billing/invoice_tax.py",),
            expected_symbol="calculate_prorated_tax",
        ),
        BenchCase(
            "D02_exact_path",
            "2_exact_path",
            "src/auth/token_codec.py",
            ("src/auth/token_codec.py",),
            explicit_paths=("src/auth/token_codec.py",),
        ),
        BenchCase(
            "D03_morph_nl",
            "3_nl_symptom",
            "bearer authentication fails when verifying signed token",
            ("src/auth/session_guard.py", "src/auth/token_codec.py"),
        ),
        BenchCase(
            "D04_diag_trace",
            "4_runtime_diag",
            "HTTP 502 error during checkout submission",
            ("src/gateway/zzz_checkout.py", "src/orders/reservation.py"),
            stack=(
                'Traceback:\n  File "src/gateway/zzz_checkout.py", line 8, '
                "in submit_checkout_order\nValueError: HTTP 502"
            ),
        ),
        BenchCase(
            "D05_silent_bug",
            "5_silent_bug",
            "prorated invoice tax amount is off by factor of ten",
            ("src/billing/invoice_tax.py",),
        ),
        BenchCase(
            "D06_cross_mod_diag",
            "6_cross_module_bug",
            "submit_checkout_order oversold SQLSTATE 23505 negative shelf units",
            ("src/orders/reservation.py", "src/inventory/bin_ledger.py"),
        ),
        BenchCase(
            "D07_graph_leaf_discovery",
            "6_cross_module_bug",
            "submit_checkout_order reservation fails after checkout",
            ("src/inventory/bin_ledger.py", "src/orders/reservation.py"),
        ),
        BenchCase(
            "D08_feature_ctx",
            "7_feature",
            "add retry support to submitCheckoutPayload TS2322 handling",
            ("src/web/orderApi.ts",),
        ),
        BenchCase(
            "D09_architecture",
            "8_architecture",
            "explain checkout order reservation and authentication flow architecture",
            ("src/gateway/zzz_checkout.py", "src/orders/reservation.py"),
        ),
        BenchCase(
            "D10_dep_impact",
            "9_dependency_impact",
            "what depends on decrement_shelf_units and reserve_inventory_slot",
            ("src/orders/reservation.py", "src/inventory/bin_ledger.py"),
        ),
        BenchCase(
            "D11_ambiguous",
            "10_ambiguous",
            "normalize_record billing dictionary",
            ("src/billing/norm_a.py",),
        ),
    ]


def _run_v0_worker(payload_path: str) -> None:
    """Subprocess entry point running against extracted Phase C `a90115b` source tree."""
    cfg = json.loads(Path(payload_path).read_text(encoding="utf-8"))
    v0_src_str = str(cfg["v0_src"])
    sys.path.insert(0, v0_src_str)
    import ontograph as _og_v0

    if not str(Path(_og_v0.__file__ or "").resolve()).startswith(str(Path(v0_src_str).resolve())):
        raise RuntimeError(f"V0 worker imported wrong ontograph: {_og_v0.__file__}")

    ws = Path(cfg["workspace"])
    cases = [BenchCase(**c) for c in cfg["cases"]]
    repeats = int(cfg["repeats"])
    sample_symbol = str(cfg["sample_symbol"])

    from ontograph.graph.lifted import rank_lifted_repo_map
    from ontograph.inference.config import InferenceConfig, RankingMode
    from ontograph.inference.engine import InferenceEngine
    from ontograph.intelligence.contracts import RouteRequest
    from ontograph.intelligence.router import AdaptiveOptimizationController
    from ontograph.mcp.config import MCPServerConfig
    from ontograph.mcp.handlers import LocateBugArgs, handle_locate_bug
    from ontograph.mcp.lifecycle import MCPAppState
    from ontograph.snapshots import pin_snapshot

    snap = pin_snapshot(ws)
    ctrl = AdaptiveOptimizationController(enabled=True)
    eng = InferenceEngine(InferenceConfig(default_mode=RankingMode.AUTO, adaptive_routing=True))

    cold_ms: list[float] = []
    warm_ms: list[float] = []
    exact_warm_ms: list[float] = []
    per_case: list[dict[str, Any]] = []
    top1_hits = 0
    hit3_hits = 0
    hit10_hits = 0
    mrr_sum = 0.0
    ndcg_sum = 0.0
    recall10_sum = 0.0
    pre_gnn_gold = 0
    graph_disc_gold = 0
    gnn_inv = 0

    try:
        t_rm = time.perf_counter()
        rm_cold = rank_lifted_repo_map(snap, max_files=25)
        rm_cold_ms = (time.perf_counter() - t_rm) * 1000.0
        rm_warm: list[float] = []
        for _ in range(3):
            tw = time.perf_counter()
            rank_lifted_repo_map(snap, max_files=25)
            rm_warm.append((time.perf_counter() - tw) * 1000.0)

        st = MCPAppState(
            MCPServerConfig(
                workspace=ws,
                auto_index=False,
                live_sync=False,
                wire_format="markdown",
                tool_profile="compact",
            )
        )
        ex_warm: list[float] = []
        try:
            gc.collect()
            handle_locate_bug(st, LocateBugArgs(query=sample_symbol))
            for _ in range(15):
                te = time.perf_counter()
                res_m = handle_locate_bug(st, LocateBugArgs(query=sample_symbol))
                ex_warm.append((time.perf_counter() - te) * 1000.0)
            ex_bytes = len(getattr(res_m.content[0], "text", "").encode("utf-8"))
        finally:
            st.close()

        for case in cases:
            gold_set = set(case.gold_paths)
            trial_ms: list[float] = []
            last_paths: list[str] = []
            last_graph_paths: set[str] = set()
            last_ranker = "unknown"
            for rep in range(repeats + 1):
                t0 = time.perf_counter()
                plan = ctrl.decide(
                    RouteRequest(
                        query=case.query,
                        tool_name="locate_bug",
                        explicit_paths=case.explicit_paths,
                        explicit_symbols=case.explicit_symbols,
                        stack=case.stack,
                    )
                )
                ex_st = ctrl.begin_execution(plan)
                loc = eng.locate(
                    ws,
                    query=case.query,
                    explicit_paths=case.explicit_paths,
                    explicit_symbols=case.explicit_symbols,
                    stack_text=case.stack,
                    route_plan=plan,
                    exec_state=ex_st,
                    limit=10,
                )
                dt_ms = (time.perf_counter() - t0) * 1000.0
                if rep == 0:
                    cold_ms.append(dt_ms)
                else:
                    warm_ms.append(dt_ms)
                    trial_ms.append(dt_ms)
                    if case.category in ("1_exact_symbol", "2_exact_path"):
                        exact_warm_ms.append(dt_ms)
                last_paths = [c.path for c in loc.candidates]
                last_graph_paths = {
                    c.path
                    for c in loc.candidates
                    if "graph" in c.channels and "lexical" not in c.channels
                }
                last_ranker = loc.ranking.actual_ranker
            if "gnn" in last_ranker:
                gnn_inv += 1
            t1 = bool(last_paths and last_paths[0] in gold_set)
            h3 = any(p in gold_set for p in last_paths[:3])
            h10 = any(p in gold_set for p in last_paths[:10])
            rec10 = len(gold_set & set(last_paths[:10])) / max(1, len(gold_set))
            rr = 0.0
            for idx_r, p_r in enumerate(last_paths[:10], start=1):
                if p_r in gold_set:
                    rr = 1.0 / idx_r
                    break
            ndcg = _dcg_at_k(last_paths, gold_set, 10)
            in_pool = bool(gold_set & set(last_paths))
            disc_gold = bool(gold_set & last_graph_paths)
            top1_hits += int(t1)
            hit3_hits += int(h3)
            hit10_hits += int(h10)
            mrr_sum += rr
            ndcg_sum += ndcg
            recall10_sum += rec10
            pre_gnn_gold += int(in_pool)
            graph_disc_gold += int(disc_gold)
            per_case.append(
                {
                    "id": case.cid,
                    "category": case.category,
                    "warm_p50_ms": _pct(trial_ms, 50),
                    "ranker": last_ranker,
                    "top3": last_paths[:3],
                    "top1": t1,
                    "hit3": h3,
                    "hit10": h10,
                    "recall10": round(rec10, 4),
                    "mrr": round(rr, 4),
                    "ndcg10": round(ndcg, 4),
                    "gold_in_pool": in_pool,
                    "gold_via_graph": disc_gold,
                }
            )
    finally:
        snap.close()

    n_c = max(1, len(cases))
    out = {
        "variant": "V0_phase_c_a90115b",
        "cases": len(cases),
        "cold_p50_ms": _pct(cold_ms, 50),
        "warm_p50_ms": _pct(warm_ms, 50),
        "warm_p95_ms": _pct(warm_ms, 95),
        "exact_warm_p50_ms": _pct(exact_warm_ms, 50),
        "top1": round(top1_hits / n_c, 4),
        "hit3": round(hit3_hits / n_c, 4),
        "hit10": round(hit10_hits / n_c, 4),
        "candidate_recall_at_10": round(recall10_sum / n_c, 4),
        "mrr": round(mrr_sum / n_c, 4),
        "ndcg10": round(ndcg_sum / n_c, 4),
        "pre_gnn_gold_inclusion": round(pre_gnn_gold / n_c, 4),
        "graph_discovered_gold_cases": graph_disc_gold,
        "gnn_invocations_on_cases": gnn_inv,
        "torch_imported": "torch" in sys.modules,
        "peak_rss_kib": int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),
        "repomap_and_exact": {
            "repomap_entries": len(rm_cold),
            "repomap_cold_ms": round(rm_cold_ms, 3),
            "repomap_warm_p50_ms": _pct(rm_warm, 50),
            "repomap_top3": [e.path for e in rm_cold[:3]],
            "repomap_mass_top25": round(sum(e.rank_score for e in rm_cold), 6),
            "mcp_exact_warm_p50_ms": _pct(ex_warm, 50),
            "mcp_exact_warm_p95_ms": _pct(ex_warm, 95),
            "mcp_exact_bytes": ex_bytes,
            "estimated_response_tokens": math.ceil(ex_bytes / 4),
        },
        "per_case": per_case,
    }
    Path(cfg["output_path"]).write_text(json.dumps(out), encoding="utf-8")


def _extract_v0_source(dest: Path) -> Path:
    """Extract committed Phase C `a90115b` src/ontograph cleanly via git archive."""
    dest.mkdir(parents=True, exist_ok=True)
    tar_path = dest / "v0.tar"
    subprocess.run(
        ["git", "archive", "--format=tar", "-o", str(tar_path), "a90115b", "src/ontograph"],
        cwd=REPO_ROOT,
        check=True,
    )
    with tarfile.open(tar_path, "r") as tf:
        tf.extractall(dest)
    return dest / "src"


def _run_v0_subprocess(
    v0_src: Path, ws: Path, cases: list[BenchCase], *, repeats: int, sample_symbol: str, tmp: Path
) -> dict[str, Any]:
    payload_p = tmp / f"v0_req_{ws.name}.json"
    out_p = tmp / f"v0_out_{ws.name}.json"
    payload_p.write_text(
        json.dumps(
            {
                "v0_src": str(v0_src),
                "workspace": str(ws),
                "cases": [asdict(c) for c in cases],
                "repeats": repeats,
                "sample_symbol": sample_symbol,
                "output_path": str(out_p),
            }
        ),
        encoding="utf-8",
    )
    env = {**os.environ, "PYTHONPATH": str(v0_src)}
    subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--v0-worker", str(payload_p)],
        check=True,
        env=env,
    )
    return dict(json.loads(out_p.read_text(encoding="utf-8")))


def _run_variant(
    ws: Path,
    cases: list[BenchCase],
    *,
    variant: str,
    repeats: int = 3,
) -> dict[str, Any]:
    """Evaluate one Phase D variant (V1..V5 + V5_opt_disabled) on identical snapshot."""
    from ontograph.graph.lifted import (
        build_lifted_file_subgraph,
        compute_personalized_lifted_pagerank,
    )
    from ontograph.inference.config import InferenceConfig, RankingMode
    from ontograph.inference.engine import InferenceEngine
    from ontograph.intelligence.contracts import RouteRequest
    from ontograph.intelligence.router import AdaptiveOptimizationController
    from ontograph.retrieval.contracts import RetrievalProfile, RetrievalRequest
    from ontograph.retrieval.service import RetrievalService
    from ontograph.snapshots import pin_snapshot

    snap = pin_snapshot(ws)
    ctrl = AdaptiveOptimizationController(enabled=True)
    ret_svc = RetrievalService()

    eng: InferenceEngine | None = None
    if variant == "V3_plus_lifted_ppr":
        eng = InferenceEngine(
            InferenceConfig(
                default_mode=RankingMode.LIGHT,
                enable_lifted_graph=True,
                enable_lifted_ppr=True,
                graph_rrf_weight=0.0,
                adaptive_routing=True,
            )
        )
    elif variant == "V4_plus_rrf_graph":
        eng = InferenceEngine(
            InferenceConfig(
                default_mode=RankingMode.AUTO,
                enable_lifted_graph=True,
                enable_lifted_ppr=True,
                graph_rrf_weight=0.35,
                adaptive_routing=True,
            )
        )
    elif variant == "V5_opt_disabled":
        eng = InferenceEngine(
            InferenceConfig(
                default_mode=RankingMode.AUTO,
                enable_lifted_graph=True,
                enable_lifted_ppr=False,
                graph_rrf_weight=0.0,
                adaptive_routing=True,
            )
        )
    elif variant == "V5_final_gnn":
        eng = InferenceEngine(
            InferenceConfig(
                default_mode=RankingMode.AUTO,
                enable_lifted_graph=True,
                enable_lifted_ppr=True,
                graph_rrf_weight=0.0,
                adaptive_routing=True,
            )
        )

    cold_ms: list[float] = []
    warm_ms: list[float] = []
    exact_warm_ms: list[float] = []
    lifted_build_ms: list[float] = []
    ppr_ms_list: list[float] = []
    gnn_ms_list: list[float] = []
    per_case: list[dict[str, Any]] = []
    top1_hits = 0
    hit3_hits = 0
    hit10_hits = 0
    mrr_sum = 0.0
    ndcg_sum = 0.0
    recall10_sum = 0.0
    pre_gnn_gold_in_pool = 0
    graph_discovered_gold = 0
    irrel_graph_sum = 0
    init_cands_sum = 0
    final_cands_sum = 0
    gnn_inv = 0

    try:
        for case in cases:
            gold_set = set(case.gold_paths)
            trial_ms: list[float] = []
            last_paths: list[str] = []
            last_pool_paths: set[str] = set()
            last_graph_paths: set[str] = set()
            last_init_n = 0
            last_final_n = 0
            last_ranker = "lexical"

            for rep in range(repeats + 1):
                t0 = time.perf_counter()
                if variant == "V1_lexical_only":
                    r_req = RetrievalRequest(
                        workspace_root=str(ws),
                        query_text=case.query,
                        explicit_paths=case.explicit_paths,
                        explicit_symbols=case.explicit_symbols,
                        stack_text=case.stack,
                        profile=RetrievalProfile.LEXICAL,
                        include_tests=False,
                        include_docs=False,
                        limit=10,
                    )
                    resp, _, _ = ret_svc.retrieve(r_req, deterministic_offline=True)
                    paths = [c.path for c in resp.full_pool]
                    pool_p = set(paths)
                    graph_p: set[str] = set()
                    last_init_n = len(resp.full_pool)
                    last_final_n = len(resp.results)
                    ranker_used = "lexical_only"
                elif variant == "V2_lex_plus_discovery":
                    r_req = RetrievalRequest(
                        workspace_root=str(ws),
                        query_text=case.query,
                        explicit_paths=case.explicit_paths,
                        explicit_symbols=case.explicit_symbols,
                        stack_text=case.stack,
                        profile=RetrievalProfile.DEFAULT,
                        include_tests=False,
                        include_docs=False,
                        limit=10,
                    )
                    resp, _, _ = ret_svc.retrieve(r_req, deterministic_offline=True)
                    paths = [c.path for c in resp.full_pool]
                    pool_p = set(paths)
                    graph_p = {c.path for c in resp.full_pool if c.first_channel == "graph"}
                    last_init_n = sum(1 for c in resp.full_pool if c.first_channel != "graph")
                    last_final_n = len(resp.full_pool)
                    ranker_used = "light_c1_discovery"
                elif variant == "V3_plus_lifted_ppr":
                    r_req = RetrievalRequest(
                        workspace_root=str(ws),
                        query_text=case.query,
                        explicit_paths=case.explicit_paths,
                        explicit_symbols=case.explicit_symbols,
                        stack_text=case.stack,
                        profile=RetrievalProfile.DEFAULT,
                        include_tests=False,
                        include_docs=False,
                        limit=10,
                    )
                    resp, _, _ = ret_svc.retrieve(
                        r_req, deterministic_offline=True, graph_rrf_weight=0.0
                    )
                    t_lb = time.perf_counter()
                    c_fids = [c.file_id for c in resp.full_pool[:80]]
                    lg = build_lifted_file_subgraph(
                        snap, c_fids, deadline_monotonic=time.monotonic() + 0.025
                    )
                    lifted_build_ms.append((time.perf_counter() - t_lb) * 1000.0)
                    if lg.edges:
                        t_ppr = time.perf_counter()
                        seeds = {
                            c.file_id: max(0.05, float(c.score)) for c in resp.full_pool[:40]
                        }
                        ppr_sc, ppr_meta = compute_personalized_lifted_pagerank(lg, seeds)
                        ppr_ms_list.append((time.perf_counter() - t_ppr) * 1000.0)
                        if ppr_meta.graph_transfer is not None and ppr_meta.graph_transfer.size:
                            flow_map = {
                                lg.file_ids[k]: float(ppr_meta.graph_transfer[k])
                                for k in range(len(lg.file_ids))
                            }
                        else:
                            flow_map = ppr_sc
                        max_p = max(flow_map.values(), default=0.0)
                        scored_v3 = sorted(
                            resp.full_pool,
                            key=lambda c: -(
                                c.score
                                + (
                                    0.14 * (flow_map.get(c.file_id, 0.0) / max_p)
                                    if max_p > 0
                                    else 0.0
                                )
                            ),
                        )
                    else:
                        scored_v3 = list(resp.full_pool)
                    paths = [c.path for c in scored_v3]
                    pool_p = set(paths)
                    graph_p = {c.path for c in resp.full_pool if c.first_channel == "graph"}
                    last_init_n = sum(1 for c in resp.full_pool if c.first_channel != "graph")
                    last_final_n = len(resp.full_pool)
                    ranker_used = "light_c1_ppr"
                else:
                    assert eng is not None
                    plan = ctrl.decide(
                        RouteRequest(
                            query=case.query,
                            tool_name="locate_bug",
                            explicit_paths=case.explicit_paths,
                            explicit_symbols=case.explicit_symbols,
                            stack=case.stack,
                        )
                    )
                    ex_st = ctrl.begin_execution(plan)
                    loc = eng.locate(
                        ws,
                        query=case.query,
                        explicit_paths=case.explicit_paths,
                        explicit_symbols=case.explicit_symbols,
                        stack_text=case.stack,
                        route_plan=plan,
                        exec_state=ex_st,
                        limit=10,
                    )
                    paths = [c.path for c in loc.candidates]
                    pool_p = set(paths)
                    graph_p = {
                        c.path
                        for c in loc.candidates
                        if "graph" in c.channels and "lexical" not in c.channels
                    }
                    last_init_n = loc.total_pool_size
                    last_final_n = len(loc.candidates)
                    ranker_used = loc.ranking.actual_ranker
                    if "gnn" in ranker_used:
                        gnn_ms_list.append(float(loc.ranking.ranking_ms))
                dt_ms = (time.perf_counter() - t0) * 1000.0
                if rep == 0:
                    cold_ms.append(dt_ms)
                else:
                    warm_ms.append(dt_ms)
                    trial_ms.append(dt_ms)
                    if case.category in ("1_exact_symbol", "2_exact_path"):
                        exact_warm_ms.append(dt_ms)
                last_paths = paths
                last_pool_paths = pool_p
                last_graph_paths = graph_p
                last_ranker = ranker_used

            if "gnn" in last_ranker:
                gnn_inv += 1
            t1 = bool(last_paths and last_paths[0] in gold_set)
            h3 = any(p in gold_set for p in last_paths[:3])
            h10 = any(p in gold_set for p in last_paths[:10])
            rec10 = len(gold_set & set(last_paths[:10])) / max(1, len(gold_set))
            rr = 0.0
            for idx_r, p_r in enumerate(last_paths[:10], start=1):
                if p_r in gold_set:
                    rr = 1.0 / idx_r
                    break
            ndcg = _dcg_at_k(last_paths, gold_set, 10)
            in_pool = bool(gold_set & last_pool_paths)
            disc_gold = bool(gold_set & last_graph_paths)
            irrel_g = len(last_graph_paths - gold_set)
            top1_hits += int(t1)
            hit3_hits += int(h3)
            hit10_hits += int(h10)
            mrr_sum += rr
            ndcg_sum += ndcg
            recall10_sum += rec10
            pre_gnn_gold_in_pool += int(in_pool)
            graph_discovered_gold += int(disc_gold)
            irrel_graph_sum += irrel_g
            init_cands_sum += last_init_n
            final_cands_sum += last_final_n
            per_case.append(
                {
                    "id": case.cid,
                    "category": case.category,
                    "warm_p50_ms": _pct(trial_ms, 50),
                    "ranker": last_ranker,
                    "top3": last_paths[:3],
                    "top1": t1,
                    "hit3": h3,
                    "hit10": h10,
                    "recall10": round(rec10, 4),
                    "mrr": round(rr, 4),
                    "ndcg10": round(ndcg, 4),
                    "gold_in_pool": in_pool,
                    "gold_via_graph": disc_gold,
                    "irrelevant_graph_candidates": irrel_g,
                }
            )
    finally:
        snap.close()

    n_c = max(1, len(cases))
    return {
        "variant": variant,
        "cases": len(cases),
        "cold_p50_ms": _pct(cold_ms, 50),
        "warm_p50_ms": _pct(warm_ms, 50),
        "warm_p95_ms": _pct(warm_ms, 95),
        "exact_warm_p50_ms": _pct(exact_warm_ms, 50),
        "lifted_build_p50_ms": _pct(lifted_build_ms, 50),
        "lifted_build_p95_ms": _pct(lifted_build_ms, 95),
        "ppr_p50_ms": _pct(ppr_ms_list, 50),
        "ppr_p95_ms": _pct(ppr_ms_list, 95),
        "gnn_p50_ms": _pct(gnn_ms_list, 50),
        "gnn_p95_ms": _pct(gnn_ms_list, 95),
        "initial_candidates_avg": round(init_cands_sum / n_c, 2),
        "final_candidates_avg": round(final_cands_sum / n_c, 2),
        "irrelevant_graph_candidates_avg": round(irrel_graph_sum / n_c, 2),
        "top1": round(top1_hits / n_c, 4),
        "hit3": round(hit3_hits / n_c, 4),
        "hit10": round(hit10_hits / n_c, 4),
        "candidate_recall_at_10": round(recall10_sum / n_c, 4),
        "mrr": round(mrr_sum / n_c, 4),
        "ndcg10": round(ndcg_sum / n_c, 4),
        "pre_gnn_gold_inclusion": round(pre_gnn_gold_in_pool / n_c, 4),
        "graph_discovered_gold_cases": graph_discovered_gold,
        "gnn_invocations_on_cases": gnn_inv,
        "torch_imported": "torch" in sys.modules,
        "peak_rss_kib": int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),
        "per_case": per_case,
    }


def _benchmark_stage_latencies(ws: Path, sample_symbol: str) -> dict[str, Any]:
    from ontograph.graph.lifted import clear_lifted_caches, rank_lifted_repo_map
    from ontograph.intelligence.symbols import find_symbols_detailed
    from ontograph.mcp.config import MCPServerConfig
    from ontograph.mcp.handlers import LocateBugArgs, handle_locate_bug
    from ontograph.mcp.lifecycle import MCPAppState
    from ontograph.retrieval.discovery import discover_graph_candidates
    from ontograph.retrieval.lexical import run_fts_bm25
    from ontograph.snapshots import pin_snapshot

    clear_lifted_caches()
    snap = pin_snapshot(ws)
    try:
        t0 = time.perf_counter()
        rm_cold = rank_lifted_repo_map(snap, max_files=25)
        rm_cold_ms = (time.perf_counter() - t0) * 1000.0
        rm_warm: list[float] = []
        for _ in range(5):
            tw = time.perf_counter()
            rank_lifted_repo_map(snap, max_files=25)
            rm_warm.append((time.perf_counter() - tw) * 1000.0)

        lex_ms: list[float] = []
        sym_ms: list[float] = []
        disc_ms: list[float] = []
        disc_nodes = 0
        disc_edges = 0
        seed_fids = [e.file_id for e in rm_cold[:3]]
        for _ in range(5):
            tl = time.perf_counter()
            run_fts_bm25(snap, sample_symbol, limit=20)
            lex_ms.append((time.perf_counter() - tl) * 1000.0)
            ts = time.perf_counter()
            find_symbols_detailed(snap, sample_symbol, workspace_id="b", freshness="verified")
            sym_ms.append((time.perf_counter() - ts) * 1000.0)
            if seed_fids:
                td = time.perf_counter()
                dr = discover_graph_candidates(
                    snap, seed_fids, existing_file_ids=set(seed_fids), max_new_files=20
                )
                disc_ms.append((time.perf_counter() - td) * 1000.0)
                disc_nodes = len(dr.visited_node_ids)
                disc_edges = int(dr.stats.edges_scanned)

        st = MCPAppState(
            MCPServerConfig(
                workspace=ws,
                auto_index=False,
                live_sync=False,
                wire_format="markdown",
                tool_profile="compact",
            )
        )
        ex_warm: list[float] = []
        try:
            gc.collect()
            handle_locate_bug(st, LocateBugArgs(query=sample_symbol))
            for _ in range(15):
                te = time.perf_counter()
                res = handle_locate_bug(st, LocateBugArgs(query=sample_symbol))
                ex_warm.append((time.perf_counter() - te) * 1000.0)
            ex_bytes = len(getattr(res.content[0], "text", "").encode("utf-8"))
        finally:
            st.close()

        return {
            "repomap_entries": len(rm_cold),
            "repomap_cold_ms": round(rm_cold_ms, 3),
            "repomap_warm_p50_ms": _pct(rm_warm, 50),
            "repomap_top3": [e.path for e in rm_cold[:3]],
            "repomap_mass_top25": round(sum(e.rank_score for e in rm_cold), 6),
            "lexical_p50_ms": _pct(lex_ms, 50),
            "lexical_p95_ms": _pct(lex_ms, 95),
            "symbol_lookup_p50_ms": _pct(sym_ms, 50),
            "symbol_lookup_p95_ms": _pct(sym_ms, 95),
            "discovery_p50_ms": _pct(disc_ms, 50),
            "discovery_p95_ms": _pct(disc_ms, 95),
            "discovery_visited_nodes": disc_nodes,
            "discovery_visited_edges": disc_edges,
            "mcp_exact_warm_p50_ms": _pct(ex_warm, 50),
            "mcp_exact_warm_p95_ms": _pct(ex_warm, 95),
            "mcp_exact_bytes": ex_bytes,
            "estimated_response_tokens": math.ceil(ex_bytes / 4),
        }
    finally:
        snap.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--v0-worker", default="", help="Internal worker flag for a90115b V0")
    args = parser.parse_args()
    if args.v0_worker:
        _run_v0_worker(args.v0_worker)
        return

    if str(REPO_ROOT / "src") not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / "src"))
    from ontograph.api import sync

    report: dict[str, Any] = {
        "benchmark_version": "phase_d_v2",
        "phase_c_baseline_commit": "a90115b",
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "cpu_count": os.cpu_count() or 1,
        "metric_definitions": {
            "top1": "Fraction of queries where ranked[0] is in gold_paths (file-level).",
            "hit3": "Fraction of queries with at least one gold file in ranked[:3] (file-level).",
            "hit10": "Fraction of queries with at least one gold file in ranked[:10] (NOT Recall).",
            "candidate_recall_at_10": "Mean |ranked[:10] ∩ gold_paths| / |gold_paths|.",
            "mrr": "Mean reciprocal rank of first gold file within top 10.",
            "ndcg10": "Normalized discounted cumulative gain at rank 10 over binary gold set.",
            "pre_gnn_gold_inclusion": "Fraction of queries with >=1 gold file in candidate pool.",
            "estimated_response_tokens": "ceil(utf8_bytes / 4) single-call estimate (not session).",
        },
        "scales": {},
        "notes": [
            (
                "V0_phase_c_a90115b runs real git-archived Phase C commit a90115b in an isolated "
                "subprocess against the exact same indexed snapshots and queries."
            ),
            (
                "100K+ file real local repository is not present on disk; two real repos "
                "(OntoGraph Python+TS root and website/ Astro+TS+React) plus 300, 2,000, 10,000, "
                "and 50,000-file synthetic multi-module repos were benchmarked."
            ),
            (
                "Do not extrapolate full multi-turn live-agent token savings from single-call "
                "retrieval benchmarks (Phase J)."
            ),
        ],
    }

    with tempfile.TemporaryDirectory(prefix="og_phase_d_bench_") as td:
        td_path = Path(td)
        cache_root = td_path / "cache_root"
        os.environ["ONTOGRAPH_CACHE_DIR"] = str(cache_root)
        v0_src = _extract_v0_source(td_path / "v0_phase_c")

        def _eval_scale(
            label: str,
            ws: Path,
            cases: list[BenchCase],
            sample_sym: str,
            *,
            repeats: int = 3,
            n_files: int | None = None,
        ) -> None:
            t_i = time.perf_counter()
            sync(ws)
            idx_s = round(time.perf_counter() - t_i, 3)
            v0_res = _run_v0_subprocess(
                v0_src, ws, cases, repeats=repeats, sample_symbol=sample_sym, tmp=td_path
            )
            variants_out: dict[str, Any] = {"V0_phase_c_a90115b": v0_res}
            for v in (
                "V1_lexical_only",
                "V2_lex_plus_discovery",
                "V3_plus_lifted_ppr",
                "V4_plus_rrf_graph",
                "V5_opt_disabled",
                "V5_final_gnn",
            ):
                variants_out[v] = _run_variant(ws, cases, variant=v, repeats=repeats)
            entry: dict[str, Any] = {
                "index_time_s": idx_s,
                "cache_storage_bytes": _dir_bytes(cache_root),
                "repomap_and_exact": _benchmark_stage_latencies(ws, sample_sym),
                "v0_repomap_and_exact": v0_res.get("repomap_and_exact", {}),
                "variants": variants_out,
            }
            if n_files is not None:
                entry["indexed_files"] = n_files
            report["scales"][label] = entry

        # 1. Real Repo A: OntoGraph (Python + TS/Astro full repository)
        real_cases = [
            BenchCase(
                "R01_exact_sym",
                "1_exact_symbol",
                "compile_diagnostics",
                ("src/ontograph/retrieval/diagnostics.py",),
            ),
            BenchCase(
                "R02_exact_path",
                "2_exact_path",
                "src/ontograph/retrieval/discovery.py",
                ("src/ontograph/retrieval/discovery.py",),
                explicit_paths=("src/ontograph/retrieval/discovery.py",),
            ),
            BenchCase(
                "R03_morph_nl",
                "3_nl_symptom",
                "morphological query term tokenization and FTS5 escaping",
                ("src/ontograph/retrieval/lexical.py",),
            ),
            BenchCase(
                "R04_diag",
                "4_runtime_diag",
                "SQLSTATE and HTTP 502 error code extraction in diagnostics",
                ("src/ontograph/retrieval/diagnostics.py", "src/ontograph/retrieval/lexical.py"),
            ),
            BenchCase(
                "R05_silent_bug",
                "5_silent_bug",
                "dangling node probability mass lost in lifted repo map pagerank",
                ("src/ontograph/graph/lifted.py",),
            ),
            BenchCase(
                "R06_cross_mod",
                "6_cross_module_bug",
                "bounded graph candidate discovery called from retrieval service",
                ("src/ontograph/retrieval/discovery.py", "src/ontograph/retrieval/service.py"),
            ),
            BenchCase(
                "R07_feature",
                "7_feature",
                "adaptive route selection and exact structural escalation",
                ("src/ontograph/intelligence/router.py",),
            ),
            BenchCase(
                "R08_architecture",
                "8_architecture",
                "overview of MCP server request handling and inference engine pipeline",
                ("src/ontograph/mcp/handlers.py", "src/ontograph/inference/engine.py"),
            ),
            BenchCase(
                "R09_dep_impact",
                "9_dependency_impact",
                "callers and dependents of pin_snapshot across retrieval and mcp",
                ("src/ontograph/snapshots.py", "src/ontograph/retrieval/service.py"),
            ),
            BenchCase(
                "R10_ambiguous",
                "10_ambiguous",
                "workspace jail path authorization check",
                ("src/ontograph/security/jail.py", "src/ontograph/mcp/workspace_resolver.py"),
            ),
        ]
        _eval_scale("real_ontograph", REPO_ROOT, real_cases, "compile_diagnostics", repeats=3)

        # 2. Real Repo B: website/ (Astro + React + TypeScript frontend structure)
        web_root = REPO_ROOT / "website"
        if web_root.is_dir():
            web_cases = [
                BenchCase(
                    "W01_exact_path",
                    "2_exact_path",
                    "src/pages/setup.astro",
                    ("src/pages/setup.astro",),
                    explicit_paths=("src/pages/setup.astro",),
                ),
                BenchCase(
                    "W02_nl_ui",
                    "3_nl_symptom",
                    "client installer setup instructions selector",
                    ("src/components/Installer.tsx", "src/pages/setup.astro"),
                ),
                BenchCase(
                    "W03_feature",
                    "7_feature",
                    "documentation search dialog modal keyboard shortcut",
                    ("src/components/DocsSearch.tsx",),
                ),
                BenchCase(
                    "W04_arch",
                    "8_architecture",
                    "documentation layout sidebar navigation links",
                    ("src/layouts/DocsLayout.astro", "src/layouts/BaseLayout.astro"),
                ),
                BenchCase(
                    "W05_bench",
                    "5_silent_bug",
                    "frontier benchmark comparison chart rendering",
                    ("src/components/FrontierBenchmarks.tsx", "src/pages/benchmarks.astro"),
                ),
            ]
            # Filter gold paths to files that actually exist in website/
            valid_web = [
                c
                for c in web_cases
                if any((web_root / g).exists() for g in c.gold_paths)
            ]
            if valid_web:
                _eval_scale("real_website_ts", web_root, valid_web, "Installer", repeats=2)

        # 3. Synthetic scales: 300, 2,000, 10,000, and 50,000 files
        for label, n_files, reps in (
            ("small_300", 300, 3),
            ("medium_2000", 2000, 3),
            ("large_10000", 10000, 3),
            ("xlarge_50000", 50000, 2),
        ):
            ws = td_path / label
            cases = _build_synthetic_repo(ws, n_files)
            _eval_scale(label, ws, cases, "calculate_prorated_tax", repeats=reps, n_files=n_files)

    out_path = REPO_ROOT / "reports" / "phase08" / "phase_d_benchmarks.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out_path}")
    for sname, sdata in report["scales"].items():
        rm = sdata["repomap_and_exact"]
        v0rm = sdata.get("v0_repomap_and_exact", {})
        v0_ex = v0rm.get("mcp_exact_warm_p50_ms")
        print(
            f"\n=== {sname} (idx={sdata['index_time_s']}s, "
            f"exact_p50={rm['mcp_exact_warm_p50_ms']}ms [V0={v0_ex}ms], "
            f"rm_cold={rm['repomap_cold_ms']}ms [V0={v0rm.get('repomap_cold_ms')}ms], "
            f"rm_mass={rm['repomap_mass_top25']} [V0={v0rm.get('repomap_mass_top25')}]) ==="
        )
        for vname, vd in sdata["variants"].items():
            print(
                f"  {vname:22s} | warm_p50={vd['warm_p50_ms']:6.1f}ms "
                f"p95={vd['warm_p95_ms']:6.1f}ms | "
                f"top1={vd['top1']:.3f} hit3={vd['hit3']:.3f} hit10={vd['hit10']:.3f} "
                f"rec10={vd['candidate_recall_at_10']:.3f} "
                f"mrr={vd['mrr']:.3f} ndcg10={vd['ndcg10']:.3f} | "
                f"pool={vd['pre_gnn_gold_inclusion']:.3f} "
                f"via_g={vd['graph_discovered_gold_cases']}"
            )


if __name__ == "__main__":
    main()
