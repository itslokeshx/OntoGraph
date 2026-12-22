"""Phase 4C general-task evaluation (lexical vs ontology-assisted) and latency/RSS benchmarks.

Evaluates strictly on independently authored task-context fixtures (never touches the
frozen Phase 3 held-out test split). Does NOT claim LLM token savings or agent task
completion improvements.
"""

from __future__ import annotations

import json
import math
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_SMALL = REPO_ROOT / "tests" / "fixtures" / "full_stack_web"


def _read_vm_mib() -> dict[str, float]:
    out: dict[str, float] = {}
    p = Path("/proc/self/status")
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            for k in ("VmRSS", "VmHWM"):
                if line.startswith(f"{k}:"):
                    out[k] = round(int(line.split()[1]) / 1024.0, 3)
    return out


def _stats(vals: list[float]) -> dict[str, Any]:
    arr = np.asarray(vals, dtype=np.float64)
    return {
        "n": int(arr.size),
        "mean_ms": round(float(arr.mean()), 3),
        "p50_ms": round(float(np.percentile(arr, 50)), 3),
        "p95_ms": round(float(np.percentile(arr, 95)), 3),
        "max_ms": round(float(arr.max()), 3),
    }


def _ndcg_at_k(ranked: list[str], gold: set[str], k: int = 10) -> float:
    if not gold:
        return 0.0
    dcg = sum(
        1.0 / math.log2(i + 2.0) for i, p in enumerate(ranked[:k]) if p in gold
    )
    idcg = sum(1.0 / math.log2(i + 2.0) for i in range(min(len(gold), k)))
    return dcg / idcg if idcg > 0 else 0.0


def _build_eval_repos(base: Path) -> list[tuple[str, Path, Path, list[tuple[str, set[str]]]]]:
    from ontograph.api import IndexPolicy, SyncOptions, sync

    # Repo 1: Multi-module SaaS backend where relevant callers/models share edges, not keywords.
    saas = base / "saas"
    saas_files = {
        "pyproject.toml": '[project]\ndependencies = ["fastapi", "sqlalchemy", "pytest"]\n',
        "src/api/billing.py": (
            "from src.services.invoice import issue_invoice\n"
            "def charge_handler(account_id: str):\n"
            "    return issue_invoice(account_id)\n"
        ),
        "src/services/invoice.py": (
            "from src.db.ledger import write_entry\n"
            "from src.utils.common import format_log\n"
            "def issue_invoice(account_id: str):\n"
            "    format_log(account_id)\n"
            "    return write_entry(account_id)\n"
        ),
        "src/db/ledger.py": (
            "def write_entry(account_id: str):\n"
            "    return {'acct': account_id}\n"
        ),
        "src/api/users.py": (
            "from src.services.profile import load_profile\n"
            "def profile_handler(uid: str):\n"
            "    return load_profile(uid)\n"
        ),
        "src/services/profile.py": (
            "from src.db.accounts import fetch_account\n"
            "def load_profile(uid: str):\n"
            "    return fetch_account(uid)\n"
        ),
        "src/db/accounts.py": (
            "def fetch_account(uid: str):\n"
            "    return {'uid': uid}\n"
        ),
        "src/utils/common.py": (
            "def format_log(msg: str):\n"
            "    return f'[LOG] {msg}'\n"
        ),
        "src/workers/cleanup.py": (
            "from src.utils.common import format_log\n"
            "def run_cleanup():\n"
            "    return format_log('clean')\n"
        ),
    }
    for rel, content in saas_files.items():
        p = saas / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    saas_cache = base / "saas_cache"
    sync(saas, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=saas_cache))

    # Repo 2: Full-stack web fixture (reusing existing repo fixture!)
    web_cache = base / "web_cache"
    sync(
        FIXTURE_SMALL,
        SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=web_cache),
    )

    return [
        (
            "saas_python",
            saas,
            saas_cache,
            [
                (
                    "Add tax calculation to charge_handler",
                    {"src/api/billing.py", "src/services/invoice.py", "src/db/ledger.py"},
                ),
                (
                    "Implement avatar field for load_profile",
                    {"src/services/profile.py", "src/db/accounts.py", "src/api/users.py"},
                ),
                (
                    "Refactor write_entry persistence logic",
                    {"src/db/ledger.py", "src/services/invoice.py"},
                ),
                (
                    "Add audit hook when issue_invoice runs",
                    {"src/services/invoice.py", "src/api/billing.py", "src/db/ledger.py"},
                ),
            ],
        ),
        (
            "full_stack_web",
            FIXTURE_SMALL,
            web_cache,
            [
                (
                    "Add validation before submitting orders",
                    {
                        "web/src/features/orders/submit.ts",
                        "web/src/features/orders/orders-panel.tsx",
                        "server/controllers/orders.js",
                        "server/services/orders.js",
                    },
                ),
                (
                    "Expose stock availability in orders controller",
                    {
                        "next/app/api/stock/[sku]/route.ts",
                        "server/controllers/orders.js",
                        "server/services/orders.js",
                    },
                ),
            ],
        ),
    ]


def _run_eval() -> dict[str, Any]:
    from ontograph.intelligence import CodebaseIntelligenceService

    svc = CodebaseIntelligenceService()
    results_by_mode: dict[str, list[dict[str, float]]] = {
        "lexical_only": [],
        "ontology_assisted": [],
    }
    task_rows: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as td:
        repos = _build_eval_repos(Path(td))
        for rname, rpath, rcache, tasks in repos:
            for query, gold in tasks:
                row: dict[str, Any] = {"repo": rname, "query": query, "gold_count": len(gold)}
                for mode_name, use_g in (("lexical_only", False), ("ontology_assisted", True)):
                    res = svc.get_task_context(
                        rpath,
                        query,
                        use_graph=use_g,
                        use_bug_ranker=False,
                        limit=10,
                        cache_dir=rcache,
                    )
                    ranked = [it.path for it in res.items]
                    m = {
                        "hit@3": 1.0 if any(p in gold for p in ranked[:3]) else 0.0,
                        "hit@5": 1.0 if any(p in gold for p in ranked[:5]) else 0.0,
                        "recall@5": len(set(ranked[:5]) & gold) / len(gold),
                        "recall@10": len(set(ranked[:10]) & gold) / len(gold),
                        "ndcg@10": _ndcg_at_k(ranked, gold, 10),
                    }
                    results_by_mode[mode_name].append(m)
                    row[mode_name] = {k: round(v, 4) for k, v in m.items()}
                task_rows.append(row)

    summary = {}
    for mode_name, mlist in results_by_mode.items():
        summary[mode_name] = {
            k: round(sum(x[k] for x in mlist) / len(mlist), 4)
            for k in ("hit@3", "hit@5", "recall@5", "recall@10", "ndcg@10")
        }
    return {
        "tasks_evaluated": len(task_rows),
        "dataset_note": (
            "Small independently authored task-context evaluation (6 tasks across 2 repos). "
            "Not statistically powered and strictly separate from the frozen Phase 3 test split."
        ),
        "summary": summary,
        "per_task": task_rows,
    }


def _bench_repo(
    label: str, repo_path: Path, query: str, sym: str, target_rel: str
) -> dict[str, Any]:
    from ontograph.api import IndexPolicy, SyncOptions, sync
    from ontograph.intelligence import CodebaseIntelligenceService

    with tempfile.TemporaryDirectory() as td:
        cache = Path(td) / "cache"
        t_idx = time.perf_counter()
        rep = sync(
            repo_path, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache)
        )
        index_ms = (time.perf_counter() - t_idx) * 1000.0

        svc = CodebaseIntelligenceService()
        # Cold first calls
        t0 = time.perf_counter()
        ctx = svc.get_codebase_context(repo_path, cache_dir=cache)
        cold_ctx_ms = (time.perf_counter() - t0) * 1000.0

        ctx_lats, tc_lex_lats, tc_ont_lats, sym_lats, tr_lats, imp_lats = (
            [],
            [],
            [],
            [],
            [],
            [],
        )
        n_trials = 25
        for _ in range(n_trials):
            t = time.perf_counter()
            c = svc.get_codebase_context(repo_path, cache_dir=cache)
            ctx_lats.append((time.perf_counter() - t) * 1000.0)

            t = time.perf_counter()
            tl = svc.get_task_context(
                repo_path, query, use_graph=False, use_bug_ranker=False, cache_dir=cache
            )
            tc_lex_lats.append((time.perf_counter() - t) * 1000.0)

            t = time.perf_counter()
            to = svc.get_task_context(
                repo_path, query, use_graph=True, use_bug_ranker=False, cache_dir=cache
            )
            tc_ont_lats.append((time.perf_counter() - t) * 1000.0)

            t = time.perf_counter()
            svc.find_symbol(repo_path, sym, cache_dir=cache)
            sym_lats.append((time.perf_counter() - t) * 1000.0)

            t = time.perf_counter()
            svc.trace_dependencies(repo_path, sym, max_depth=2, cache_dir=cache)
            tr_lats.append((time.perf_counter() - t) * 1000.0)

            t = time.perf_counter()
            svc.analyze_change_impact(repo_path, [target_rel], max_depth=2, cache_dir=cache)
            imp_lats.append((time.perf_counter() - t) * 1000.0)

        from dataclasses import asdict

        ctx_bytes = len(json.dumps(asdict(c), ensure_ascii=False, separators=(",", ":")).encode())
        tc_bytes = len(json.dumps(asdict(to), ensure_ascii=False, separators=(",", ":")).encode())
        return {
            "label": label,
            "indexed_files": rep.indexed_files,
            "canonical_edges": rep.distinct_canonical_edges,
            "cold_index_ms": round(index_ms, 2),
            "cold_context_ms": round(cold_ctx_ms, 2),
            "warm_context": _stats(ctx_lats),
            "warm_task_context_lexical": _stats(tc_lex_lats),
            "warm_task_context_ontology": _stats(tc_ont_lats),
            "warm_find_symbol": _stats(sym_lats),
            "warm_trace_dependencies": _stats(tr_lats),
            "warm_change_impact": _stats(imp_lats),
            "returned_context_json_bytes": ctx_bytes,
            "returned_task_context_json_bytes": tc_bytes,
            "lexical_items": len(tl.items),
            "ontology_items": len(to.items),
            "torch_imported": "torch" in sys.modules,
            "lightgbm_imported": "lightgbm" in sys.modules,
            "detected_frameworks": [f["name"] for f in ctx.detected_frameworks],
            "memory_mib": _read_vm_mib(),
        }


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "--worker-small":
        print(
            json.dumps(
                _bench_repo(
                    "full_stack_web_13f",
                    FIXTURE_SMALL,
                    "Add validation before submitting orders",
                    "submitOrder",
                    "server/services/orders.js",
                )
            )
        )
        return 0
    if len(sys.argv) >= 2 and sys.argv[1] == "--worker-self":
        print(
            json.dumps(
                _bench_repo(
                    "ontograph_repo",
                    REPO_ROOT,
                    "Add caching to task context retrieval",
                    "RetrievalService",
                    "src/ontograph/retrieval/service.py",
                )
            )
        )
        return 0

    eval_res = _run_eval()
    p_small = subprocess.run(
        [sys.executable, __file__, "--worker-small"], capture_output=True, text=True, check=True
    )
    p_self = subprocess.run(
        [sys.executable, __file__, "--worker-self"], capture_output=True, text=True, check=True
    )
    payload = {
        "hardware": {
            "platform": platform.platform(),
            "python": sys.version.split()[0],
        },
        "note": (
            "Measured offline without PyTorch or LightGBM. Returned JSON byte sizes do not "
            "establish LLM token savings or coding-agent task completion gains (Phase 5)."
        ),
        "task_context_eval": eval_res,
        "repo_benchmarks": {
            "small": json.loads(p_small.stdout.strip().splitlines()[-1]),
            "medium_ontograph_self": json.loads(p_self.stdout.strip().splitlines()[-1]),
        },
    }
    out_path = REPO_ROOT / "reports" / "phase04" / "phase04c_benchmarks.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
