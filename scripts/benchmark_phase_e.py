"""Phase E reproducible benchmark matrix: E0 (b288ee7) vs E1..E4, cache states & concurrency."""

from __future__ import annotations

import argparse
import contextlib
import gc
import json
import math
import os
import platform
import resource
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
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
    stack: str = ""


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
    (root / "src" / "inventory" / "bin_ledger.py").write_text(
        "BINS = {'SKU-1': 10}\n\n"
        "def decrement_shelf_units(sku: str, qty: int) -> int:\n"
        "    BINS[sku] = BINS.get(sku, 0) - qty\n"
        "    return BINS[sku]\n",
        encoding="utf-8",
    )
    (root / "src" / "auth" / "session_guard.py").write_text(
        "from src.auth.token_codec import verify_signed_claim\n\n"
        "def authenticate_bearer_request(header: str) -> str:\n"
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
        "  return fetch('/api/checkout', { method: 'POST', body: sku });\n"
        "}\n",
        encoding="utf-8",
    )
    filler_n = max(0, total_files - 8)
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
            "E01_exact_sym",
            "exact",
            "calculate_prorated_tax",
            ("src/billing/invoice_tax.py",),
        ),
        BenchCase(
            "E02_exact_path",
            "exact",
            "src/auth/token_codec.py",
            ("src/auth/token_codec.py",),
            explicit_paths=("src/auth/token_codec.py",),
        ),
        BenchCase(
            "E03_diag_trace",
            "diag",
            "HTTP 502 SQLSTATE 23505 checkout failure",
            ("src/gateway/zzz_checkout.py", "src/orders/reservation.py"),
            stack='File "src/gateway/zzz_checkout.py", line 7, in submit_checkout_order',
        ),
        BenchCase(
            "E04_vague_bug",
            "vague",
            "prorated billing tax calculation off by factor of ten",
            ("src/billing/invoice_tax.py",),
        ),
        BenchCase(
            "E05_vague_cross",
            "vague",
            "bearer authentication fails on malformed signed claim header",
            ("src/auth/session_guard.py", "src/auth/token_codec.py"),
        ),
        BenchCase(
            "E06_vague_zero",
            "vague",
            "conceptual discrepancy when reserving warehouse goods",
            ("src/orders/reservation.py", "src/inventory/bin_ledger.py"),
        ),
    ]


def _extract_e0_source(dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    tar_path = dest / "e0.tar"
    subprocess.run(
        ["git", "archive", "--format=tar", "-o", str(tar_path), "b288ee7", "src/ontograph"],
        cwd=REPO_ROOT,
        check=True,
    )
    with tarfile.open(tar_path, "r") as tf:
        tf.extractall(dest)
    return dest / "src"


def _eval_engine_cases(
    ws: Path,
    cases: list[BenchCase],
    *,
    variant: str,
    sample_symbol: str,
    repeats: int,
    enable_bounded_semantic: bool = True,
    max_semantic_candidates: int = 192,
    clear_disk_sem: bool = False,
) -> dict[str, Any]:
    from ontograph.config import default_workspace_cache_dir
    from ontograph.inference.config import InferenceConfig, RankingMode
    from ontograph.inference.engine import InferenceEngine
    from ontograph.intelligence.contracts import RouteRequest
    from ontograph.intelligence.router import AdaptiveOptimizationController
    from ontograph.mcp.config import MCPServerConfig
    from ontograph.mcp.handlers import LocateBugArgs, handle_locate_bug
    from ontograph.mcp.lifecycle import MCPAppState

    cdir = default_workspace_cache_dir(ws)
    if clear_disk_sem:
        for suf in ("", "-wal", "-shm"):
            p = cdir / f"semantic_cache.sqlite{suf}"
            with contextlib.suppress(OSError):
                if p.exists():
                    p.unlink()

    cfg_kwargs: dict[str, Any] = {"default_mode": RankingMode.AUTO, "adaptive_routing": True}
    if hasattr(InferenceConfig, "enable_bounded_semantic"):
        cfg_kwargs["enable_bounded_semantic"] = enable_bounded_semantic
        cfg_kwargs["max_semantic_candidates"] = max_semantic_candidates
    eng = InferenceEngine(InferenceConfig(**cfg_kwargs))
    ctrl = AdaptiveOptimizationController(enabled=True)

    # Measure deadline overshoot on live 50 ms deadline!
    t_dl0 = time.perf_counter()
    dl_res = eng.locate(
        ws,
        query="conceptual discrepancy across modules without exact names",
        deadline_ms=50.0,
        mode=RankingMode.AUTO,
    )
    dl_elapsed_ms = (time.perf_counter() - t_dl0) * 1000.0
    dl_overshoot_ms = round(max(0.0, dl_elapsed_ms - 50.0), 3)

    # Measure exact MCP warm p50
    st = MCPAppState(
        MCPServerConfig(
            workspace=ws,
            auto_index=False,
            live_sync=False,
            wire_format="markdown",
            tool_profile="compact",
        )
    )
    exact_warm: list[float] = []
    exact_bytes = 0
    try:
        gc.collect()
        handle_locate_bug(st, LocateBugArgs(query=sample_symbol))
        for _ in range(12):
            te = time.perf_counter()
            res_ex = handle_locate_bug(st, LocateBugArgs(query=sample_symbol))
            exact_warm.append((time.perf_counter() - te) * 1000.0)
        exact_bytes = len(getattr(res_ex.content[0], "text", "").encode("utf-8"))
    finally:
        st.close()

    # Clear sem cache before cold measurement if requested
    if clear_disk_sem:
        for suf in ("", "-wal", "-shm"):
            p = cdir / f"semantic_cache.sqlite{suf}"
            with contextlib.suppress(OSError):
                if p.exists():
                    p.unlink()
        eng = InferenceEngine(InferenceConfig(**cfg_kwargs))

    cold_ms: list[float] = []
    warm_ms: list[float] = []
    vague_cold_ms: list[float] = []
    vague_warm_ms: list[float] = []
    gnn_ms: list[float] = []
    top1 = 0
    hit3 = 0
    hit10 = 0
    mrr_sum = 0.0
    ndcg_sum = 0.0
    gnn_n = 0
    per_case: list[dict[str, Any]] = []
    t_cpu0 = time.process_time()

    for case in cases:
        gold = set(case.gold_paths)
        trial_ms: list[float] = []
        last_paths: list[str] = []
        last_ranker = "unknown"
        for rep in range(repeats + 1):
            t0 = time.perf_counter()
            plan = ctrl.decide(
                RouteRequest(
                    query=case.query,
                    tool_name="locate_bug",
                    explicit_paths=case.explicit_paths,
                    stack=case.stack,
                )
            )
            ex_st = ctrl.begin_execution(plan)
            loc = eng.locate(
                ws,
                query=case.query,
                explicit_paths=case.explicit_paths,
                stack_text=case.stack,
                route_plan=plan,
                exec_state=ex_st,
                limit=10,
            )
            dt = (time.perf_counter() - t0) * 1000.0
            if rep == 0:
                cold_ms.append(dt)
                if case.category == "vague":
                    vague_cold_ms.append(dt)
            else:
                warm_ms.append(dt)
                trial_ms.append(dt)
                if case.category == "vague":
                    vague_warm_ms.append(dt)
            last_paths = [c.path for c in loc.candidates]
            last_ranker = loc.ranking.actual_ranker
            if "gnn" in last_ranker and rep > 0:
                gnn_ms.append(float(loc.ranking.ranking_ms))
        if "gnn" in last_ranker:
            gnn_n += 1
        t1 = bool(last_paths and last_paths[0] in gold)
        h3 = any(p in gold for p in last_paths[:3])
        h10 = any(p in gold for p in last_paths[:10])
        rr = next((1.0 / i for i, p in enumerate(last_paths[:10], 1) if p in gold), 0.0)
        ndcg = _dcg_at_k(last_paths, gold, 10)
        top1 += int(t1)
        hit3 += int(h3)
        hit10 += int(h10)
        mrr_sum += rr
        ndcg_sum += ndcg
        per_case.append(
            {
                "id": case.cid,
                "category": case.category,
                "warm_p50_ms": _pct(trial_ms, 50),
                "ranker": last_ranker,
                "top3": last_paths[:3],
                "top1": t1,
                "ndcg10": round(ndcg, 4),
            }
        )

    cpu_ms = round((time.process_time() - t_cpu0) * 1000.0, 2)
    sem_c = eng._retrieval._sem_cache
    card_c = getattr(eng._retrieval, "_card_cache", None)
    sem_disk_b = sum(
        (cdir / f"semantic_cache.sqlite{s}").stat().st_size
        for s in ("", "-wal", "-shm")
        if (cdir / f"semantic_cache.sqlite{s}").is_file()
    )
    n_c = max(1, len(cases))
    return {
        "variant": variant,
        "cases": len(cases),
        "cold_p50_ms": _pct(cold_ms, 50),
        "warm_p50_ms": _pct(warm_ms, 50),
        "warm_p95_ms": _pct(warm_ms, 95),
        "vague_cold_p50_ms": _pct(vague_cold_ms, 50),
        "vague_warm_p50_ms": _pct(vague_warm_ms, 50),
        "exact_warm_p50_ms": _pct(exact_warm, 50),
        "exact_warm_p95_ms": _pct(exact_warm, 95),
        "exact_bytes": exact_bytes,
        "gnn_p50_ms": _pct(gnn_ms, 50),
        "gnn_invocations": gnn_n,
        "cpu_time_ms": cpu_ms,
        "deadline_50ms_status": dl_res.retrieval_status,
        "deadline_50ms_elapsed_ms": round(dl_elapsed_ms, 2),
        "deadline_50ms_overshoot_ms": dl_overshoot_ms,
        "sem_cache_hits": sem_c.hits,
        "sem_cache_misses": sem_c.misses,
        "card_cache_hits": card_c.hits if card_c else 0,
        "card_cache_misses": card_c.misses if card_c else 0,
        "sem_disk_bytes": sem_disk_b,
        "top1": round(top1 / n_c, 4),
        "hit3": round(hit3 / n_c, 4),
        "hit10": round(hit10 / n_c, 4),
        "mrr": round(mrr_sum / n_c, 4),
        "ndcg10": round(ndcg_sum / n_c, 4),
        "torch_imported": "torch" in sys.modules,
        "peak_rss_kib": int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),
        "per_case": per_case,
    }


def _run_e0_worker(payload_path: str) -> None:
    cfg = json.loads(Path(payload_path).read_text(encoding="utf-8"))
    e0_src = str(cfg["e0_src"])
    sys.path.insert(0, e0_src)
    import ontograph as _og_e0

    if not str(Path(_og_e0.__file__ or "").resolve()).startswith(str(Path(e0_src).resolve())):
        raise RuntimeError(f"E0 worker imported wrong ontograph: {_og_e0.__file__}")
    out = _eval_engine_cases(
        Path(cfg["workspace"]),
        [BenchCase(**c) for c in cfg["cases"]],
        variant="E0_phase_d_b288ee7",
        sample_symbol=str(cfg["sample_symbol"]),
        repeats=int(cfg["repeats"]),
        clear_disk_sem=True,
    )
    Path(cfg["output_path"]).write_text(json.dumps(out), encoding="utf-8")


def _run_e0_subprocess(
    e0_src: Path, ws: Path, cases: list[BenchCase], *, sample_symbol: str, repeats: int, tmp: Path
) -> dict[str, Any]:
    req_p = tmp / f"e0_req_{ws.name}.json"
    out_p = tmp / f"e0_out_{ws.name}.json"
    req_p.write_text(
        json.dumps(
            {
                "e0_src": str(e0_src),
                "workspace": str(ws),
                "cases": [asdict(c) for c in cases],
                "sample_symbol": sample_symbol,
                "repeats": repeats,
                "output_path": str(out_p),
            }
        ),
        encoding="utf-8",
    )
    env = {**os.environ, "PYTHONPATH": str(e0_src)}
    subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--e0-worker", str(req_p)],
        check=True,
        env=env,
    )
    return dict(json.loads(out_p.read_text(encoding="utf-8")))


def _benchmark_concurrency_and_batching(ws: Path) -> dict[str, Any]:
    from ontograph.inference.config import InferenceConfig, RankingMode
    from ontograph.inference.engine import InferenceEngine
    from ontograph.retrieval.semantic import (
        LocalSubwordSemanticAdapter,
        SemanticVectorCache,
        run_optional_semantic_channel,
    )

    # 1. Microbatch size sweep (16, 32, 64) on 192 cards
    ad = LocalSubwordSemanticAdapter(dim=256)
    cards = [
        (
            i,
            f"src/mod_{i}.py",
            "python",
            f"sha_{i}",
            "PARSED",
            f"path:src/mod_{i}.py\nlang:python\nsym:handle_order_{i} validate_payload_{i}",
        )
        for i in range(192)
    ]
    batch_bench: dict[str, float] = {}
    for bs in (16, 32, 64):
        trials: list[float] = []
        for _ in range(3):
            t0 = time.perf_counter()
            run_optional_semantic_channel(
                adapter=ad,
                cache=SemanticVectorCache(),
                workspace_id="mb_ws",
                generation=1,
                query_text="validate order payload",
                file_cards=cards,
                batch_size=bs,
            )
            trials.append((time.perf_counter() - t0) * 1000.0)
        batch_bench[f"batch_{bs}_p50_ms"] = _pct(trials, 50)

    # 2. Concurrency scaling (1, 4, 8 concurrent threads) & cpu_threads comparison (1, 2, 4)
    eng = InferenceEngine(InferenceConfig(default_mode=RankingMode.AUTO, cpu_threads=2))
    # Warm once
    eng.locate(ws, query="morphological query term tokenization", mode=RankingMode.AUTO)
    queries = [
        "morphological query term tokenization",
        "dangling node probability mass pagerank",
        "bounded graph candidate discovery",
        "adaptive route selection escalation",
        "SQLSTATE HTTP 502 error extraction",
        "workspace jail symlink authorization",
        "semantic vector cache quota eviction",
        "snapshot generation lease rotation",
    ]
    conc_out: dict[str, Any] = {}
    for conc in (1, 4, 8):
        latencies: list[float] = []
        t_wall0 = time.perf_counter()

        def _task(q: str) -> float:
            ts = time.perf_counter()
            eng.locate(ws, query=q, mode=RankingMode.AUTO)
            return (time.perf_counter() - ts) * 1000.0

        with ThreadPoolExecutor(max_workers=conc) as ex:
            latencies = list(ex.map(_task, queries))
        wall_ms = round((time.perf_counter() - t_wall0) * 1000.0, 2)
        conc_out[f"conc_{conc}"] = {
            "wall_total_ms": wall_ms,
            "p50_ms": _pct(latencies, 50),
            "p95_ms": _pct(latencies, 95),
            "qps": round(len(queries) / max(0.001, wall_ms / 1000.0), 2),
        }

    # 3. CPU threads comparison (1, 2, 4)
    thr_out: dict[str, float] = {}
    for ct in (1, 2, 4):
        eng_t = InferenceEngine(InferenceConfig(default_mode=RankingMode.AUTO, cpu_threads=ct))
        eng_t.locate(ws, query="morphological query term tokenization", mode=RankingMode.AUTO)
        ts_list: list[float] = []
        for q in queries[:4]:
            ts = time.perf_counter()
            eng_t.locate(ws, query=q, mode=RankingMode.AUTO)
            ts_list.append((time.perf_counter() - ts) * 1000.0)
        thr_out[f"cpu_threads_{ct}_p50_ms"] = _pct(ts_list, 50)

    # 4. Cancellation responsiveness (pre-set & active cancel)
    ev = threading.Event()
    ev.set()
    tc0 = time.perf_counter()
    rc = eng.locate(ws, query="morphological query term tokenization", cancel_event=ev)
    cancel_ms = round((time.perf_counter() - tc0) * 1000.0, 3)

    return {
        "microbatch_192_cards": batch_bench,
        "concurrency_8_queries": conc_out,
        "cpu_threads_sweep": thr_out,
        "cancel_responsiveness_ms": cancel_ms,
        "cancel_status": rc.retrieval_status,
    }


def _benchmark_cache_lifecycle(tmp_root: Path) -> dict[str, Any]:
    """Measure cold, warm-mem, warm-disk, post-edit, and post-branch-switch semantic latencies."""
    from ontograph.api import sync
    from ontograph.inference.config import InferenceConfig, RankingMode
    from ontograph.inference.engine import InferenceEngine

    ws = tmp_root / "cache_life_ws"
    _build_synthetic_repo(ws, 300)

    def _git(*args: str) -> None:
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "T",
            "GIT_AUTHOR_EMAIL": "t@e.com",
            "GIT_COMMITTER_NAME": "T",
            "GIT_COMMITTER_EMAIL": "t@e.com",
        }
        subprocess.run(["git", *args], cwd=ws, check=True, capture_output=True, env=env)

    _git("init", "-b", "main")
    _git("add", "src")
    _git("commit", "-m", "init")
    sync(ws)

    q = "conceptual discrepancy when reserving warehouse goods"
    eng1 = InferenceEngine(InferenceConfig(default_mode=RankingMode.AUTO))
    t0 = time.perf_counter()
    eng1.locate(ws, query=q, mode=RankingMode.AUTO)
    cold_all_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    t1 = time.perf_counter()
    eng1.locate(ws, query=q, mode=RankingMode.AUTO)
    warm_mem_ms = round((time.perf_counter() - t1) * 1000.0, 2)

    # Fresh engine (cold mem cache, warm disk semantic_cache.sqlite)
    eng2 = InferenceEngine(InferenceConfig(default_mode=RankingMode.AUTO))
    t2 = time.perf_counter()
    eng2.locate(ws, query=q, mode=RankingMode.AUTO)
    warm_disk_ms = round((time.perf_counter() - t2) * 1000.0, 2)

    # Post 1-file incremental edit
    p_ed = ws / "src" / "orders" / "reservation.py"
    p_ed.write_text(p_ed.read_text(encoding="utf-8") + "\n# minor comment\n", encoding="utf-8")
    sync(ws)
    t3 = time.perf_counter()
    eng1.locate(ws, query=q, mode=RankingMode.AUTO)
    post_edit_ms = round((time.perf_counter() - t3) * 1000.0, 2)

    # Post branch switch
    _git("checkout", "-b", "feat/e-life")
    (ws / "src" / "orders" / "extra_branch.py").write_text(
        "def branch_calc(x: int) -> int:\n    return x * 2\n", encoding="utf-8"
    )
    _git("add", "src/orders/extra_branch.py")
    _git("commit", "-m", "branch")
    sync(ws)
    t4 = time.perf_counter()
    eng1.locate(ws, query=q, mode=RankingMode.AUTO)
    post_branch_ms = round((time.perf_counter() - t4) * 1000.0, 2)

    return {
        "cold_process_and_cache_ms": cold_all_ms,
        "warm_process_warm_mem_ms": warm_mem_ms,
        "fresh_engine_warm_disk_ms": warm_disk_ms,
        "post_1file_edit_ms": post_edit_ms,
        "post_branch_switch_ms": post_branch_ms,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--e0-worker", default="")
    args = parser.parse_args()
    if args.e0_worker:
        _run_e0_worker(args.e0_worker)
        return

    if str(REPO_ROOT / "src") not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / "src"))
    import numpy as np
    import scipy

    from ontograph.api import sync

    report: dict[str, Any] = {
        "benchmark_version": "phase_e_v1",
        "phase_d_baseline_commit": "b288ee7",
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "cpu_count": os.cpu_count() or 1,
            "sqlite_version": sqlite3.sqlite_version,
            "numpy_version": np.__version__,
            "scipy_version": scipy.__version__,
        },
        "scales": {},
        "notes": [
            "E0_phase_d_b288ee7 runs real git-archived Phase D commit b288ee7 in an isolated "
            "subprocess against the exact same indexed snapshots and query cases.",
            "100K+ real local repository is not present on disk; real OntoGraph, website/ TS, "
            "and 300/2K/10K/50K synthetic multi-module repos were benchmarked.",
            "Do not extrapolate full multi-turn coding-session token savings from single-call "
            "benchmarks (Phase J).",
        ],
    }

    with tempfile.TemporaryDirectory(prefix="og_phase_e_bench_") as td:
        td_path = Path(td)
        os.environ["ONTOGRAPH_CACHE_DIR"] = str(td_path / "cache_root")
        e0_src = _extract_e0_source(td_path / "e0_phase_d")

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
            e0 = _run_e0_subprocess(
                e0_src, ws, cases, sample_symbol=sample_sym, repeats=repeats, tmp=td_path
            )
            e1 = _eval_engine_cases(
                ws,
                cases,
                variant="E1_deadlines_unbounded_sem",
                sample_symbol=sample_sym,
                repeats=repeats,
                enable_bounded_semantic=False,
                clear_disk_sem=True,
            )
            e2 = _eval_engine_cases(
                ws,
                cases,
                variant="E2_bounded_sem_cold_cache",
                sample_symbol=sample_sym,
                repeats=repeats,
                enable_bounded_semantic=True,
                max_semantic_candidates=192,
                clear_disk_sem=True,
            )
            e4 = _eval_engine_cases(
                ws,
                cases,
                variant="E4_full_phase_e_warm_disk",
                sample_symbol=sample_sym,
                repeats=repeats,
                enable_bounded_semantic=True,
                max_semantic_candidates=192,
                clear_disk_sem=False,
            )
            entry: dict[str, Any] = {
                "index_time_s": idx_s,
                "variants": {
                    "E0_phase_d_b288ee7": e0,
                    "E1_deadlines_unbounded_sem": e1,
                    "E2_bounded_sem_cold_cache": e2,
                    "E4_full_phase_e_warm_disk": e4,
                },
            }
            if n_files is not None:
                entry["indexed_files"] = n_files
            report["scales"][label] = entry

        # 1. Real OntoGraph repository
        real_cases = [
            BenchCase(
                "R1_exact",
                "exact",
                "compile_diagnostics",
                ("src/ontograph/retrieval/diagnostics.py",),
            ),
            BenchCase(
                "R2_exact_path",
                "exact",
                "src/ontograph/retrieval/discovery.py",
                ("src/ontograph/retrieval/discovery.py",),
                explicit_paths=("src/ontograph/retrieval/discovery.py",),
            ),
            BenchCase(
                "R3_diag",
                "diag",
                "SQLSTATE[42P01] HTTP 502 error extraction",
                ("src/ontograph/retrieval/diagnostics.py", "src/ontograph/retrieval/lexical.py"),
                stack='File "src/ontograph/retrieval/diagnostics.py", line 86',
            ),
            BenchCase(
                "R4_vague_lex",
                "vague",
                "morphological query term tokenization and FTS5 escaping",
                ("src/ontograph/retrieval/lexical.py",),
            ),
            BenchCase(
                "R5_vague_pr",
                "vague",
                "dangling node probability mass lost in lifted repo map pagerank",
                ("src/ontograph/graph/lifted.py",),
            ),
            BenchCase(
                "R6_vague_uni",
                "vague",
                "caféHandler über literal FTS escaping",
                ("src/ontograph/retrieval/lexical.py",),
            ),
        ]
        _eval_scale("real_ontograph", REPO_ROOT, real_cases, "compile_diagnostics", repeats=3)

        # 2. Real website/ Astro+TS repository
        web_root = REPO_ROOT / "website"
        if web_root.is_dir():
            web_cases = [
                BenchCase(
                    "W1_path",
                    "exact",
                    "src/pages/setup.astro",
                    ("src/pages/setup.astro",),
                    explicit_paths=("src/pages/setup.astro",),
                ),
                BenchCase(
                    "W2_vague",
                    "vague",
                    "client installer setup instructions selector",
                    ("src/components/Installer.tsx", "src/pages/setup.astro"),
                ),
                BenchCase(
                    "W3_vague_search",
                    "vague",
                    "documentation search dialog modal keyboard shortcut",
                    ("src/components/DocsSearch.tsx",),
                ),
            ]
            _eval_scale("real_website_ts", web_root, web_cases, "Installer", repeats=2)

        # 3. Synthetic multi-module scales: 300, 2,000, 10,000, 50,000
        for label, n_files, reps in (
            ("small_300", 300, 3),
            ("medium_2000", 2000, 3),
            ("large_10000", 10000, 2),
            ("xlarge_50000", 50000, 2),
        ):
            ws = td_path / label
            cases = _build_synthetic_repo(ws, n_files)
            _eval_scale(label, ws, cases, "calculate_prorated_tax", repeats=reps, n_files=n_files)

        report["concurrency_and_cpu"] = _benchmark_concurrency_and_batching(REPO_ROOT)
        report["cache_lifecycle"] = _benchmark_cache_lifecycle(td_path)

    out_path = REPO_ROOT / "reports" / "phase08" / "phase_e_benchmarks.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out_path}")
    for sname, sdata in report["scales"].items():
        print(f"\n=== {sname} (idx={sdata['index_time_s']}s) ===")
        for vn, vd in sdata["variants"].items():
            print(
                f"  {vn:28s} | exact={vd['exact_warm_p50_ms']:5.2f}ms "
                f"v_cold={vd['vague_cold_p50_ms']:6.1f}ms v_warm={vd['vague_warm_p50_ms']:6.1f}ms "
                f"p95={vd['warm_p95_ms']:6.1f}ms | dl50={vd['deadline_50ms_elapsed_ms']:5.1f}ms "
                f"({vd['deadline_50ms_status']}) | t1={vd['top1']:.3f} ndcg={vd['ndcg10']:.3f} "
                f"sem_disk={vd['sem_disk_bytes']//1024}KiB"
            )
    print("\n=== Concurrency & CPU ===")
    print(json.dumps(report["concurrency_and_cpu"], indent=2))
    print("\n=== Cache Lifecycle ===")
    print(json.dumps(report["cache_lifecycle"], indent=2))


if __name__ == "__main__":
    main()
