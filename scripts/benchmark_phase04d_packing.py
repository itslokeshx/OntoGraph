"""Phase 4D context-packaging benchmarks, budget compliance & retention evaluation.

Measures packing overhead strictly separately from indexing, retrieval, and inference.
Evaluates all 3 profiles (`minimal=800`, `balanced=1600`, `deep=3200`) across:
  - 13-file fixture (`tests/fixtures/full_stack_web`)
  - 400-file repository (OntoGraph itself, temp cache)
  - Phase 4B 500 / 5,000 / 50,000-line noisy log fixtures

Does NOT claim actual end-to-end LLM token savings (Phase 5).
"""

from __future__ import annotations

import json
import platform
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict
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
        "mean_ms": round(float(arr.mean()), 4),
        "p50_ms": round(float(np.percentile(arr, 50)), 4),
        "p95_ms": round(float(np.percentile(arr, 95)), 4),
        "max_ms": round(float(arr.max()), 4),
    }


def _build_noisy_log(n_lines: int) -> str:
    lines = [
        "ERROR RareEarlyPaymentTimeoutError: gateway shard 7 timeout",
        "Authorization: Bearer sk-BENCH_SECRET_TOKEN_9876543210",
        "POST /api/orders status=500 req_id=req_01",
    ]
    noise_n = max(0, n_lines - len(lines) - 2)
    lines.extend(
        f"INFO 2026-12-22T00:00:{i % 60:02d}Z heartbeat tick {i % 13}" for i in range(noise_n)
    )
    lines.append('  File "python_api/orders.py", line 12, in create_order')
    lines.append("    at submitOrder (web/src/features/orders/submit.ts:10:5)")
    return "\n".join(lines)


def _measure_packer(
    name: str,
    orig_obj: Any,
    pack_fn: Any,
    gold_paths: set[str] | None = None,
    trials: int = 30,
) -> dict[str, Any]:
    from ontograph.context_packing import estimate_tokens_conservative, resolve_budget_policy

    orig_bytes = len(
        json.dumps(asdict(orig_obj), ensure_ascii=False, separators=(",", ":"), default=str).encode(
            "utf-8"
        )
    )
    orig_toks = estimate_tokens_conservative(b"x" * orig_bytes)
    by_prof: dict[str, Any] = {}
    all_compliant = True

    for prof in ("minimal", "balanced", "deep"):
        pol = resolve_budget_policy(prof)
        lats: list[float] = []
        doc: dict[str, Any] = {}
        raw = b""
        est_t = 0
        for _ in range(trials):
            t0 = time.perf_counter()
            doc, raw, est_t = pack_fn(orig_obj, pol)
            lats.append((time.perf_counter() - t0) * 1000.0)
            if len(raw) > pol.max_bytes or est_t > pol.max_tokens:
                all_compliant = False

        ret_ratio: float | None = None
        if gold_paths:
            path_table = doc.get("paths", [])
            kept_paths: set[str] = set()
            for it in doc.get("items", []):
                pi = it.get("p")
                if isinstance(pi, int) and 0 <= pi < len(path_table):
                    kept_paths.add(path_table[pi])
            ret_ratio = round(len(kept_paths & gold_paths) / len(gold_paths), 4)

        by_prof[prof] = {
            "packed_bytes": len(raw),
            "packed_est_tokens": est_t,
            "byte_reduction_pct": round(100.0 * (1.0 - len(raw) / max(1, orig_bytes)), 2),
            "budget_compliant": len(raw) <= pol.max_bytes and est_t <= pol.max_tokens,
            "truncated": bool(doc.get("trunc", False)),
            "dropped": doc.get("drop", {}),
            "has_continuation": bool(doc.get("cont")),
            "has_provenance": bool(doc.get("snap") and doc.get("gen")),
            "relevant_file_retention": ret_ratio,
            "latency": _stats(lats),
        }

    return {
        "case": name,
        "original_bytes": orig_bytes,
        "original_est_tokens": orig_toks,
        "all_profiles_compliant": all_compliant,
        "profiles": by_prof,
    }


def _run_repo_pack_suite(
    label: str, repo_path: Path, query: str, sym: str, target: str
) -> dict[str, Any]:
    from ontograph.api import IndexPolicy, SyncOptions, sync
    from ontograph.context_packing import (
        pack_bug_localization,
        pack_change_impact,
        pack_codebase_context,
        pack_dependency_trace,
        pack_symbol_lookup,
        pack_task_context,
    )
    from ontograph.inference import InferenceConfig, InferenceEngine, RankingMode
    from ontograph.intelligence import CodebaseIntelligenceService

    with tempfile.TemporaryDirectory() as td:
        cache = Path(td) / "cache"
        sync(repo_path, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
        svc = CodebaseIntelligenceService()
        eng = InferenceEngine(InferenceConfig(model_root=Path("/nonexistent_models")))

        ctx = svc.get_codebase_context(repo_path, cache_dir=cache)
        tc = svc.get_task_context(
            repo_path,
            query,
            use_graph=True,
            use_bug_ranker=False,
            include_excerpts=True,
            cache_dir=cache,
        )
        sm = svc.find_symbol(repo_path, sym, cache_dir=cache)
        tr = svc.trace_dependencies(repo_path, sym, max_depth=2, cache_dir=cache)
        im = svc.analyze_change_impact(repo_path, [target], max_depth=2, cache_dir=cache)
        gold_web = (
            {
                "web/src/features/orders/submit.ts",
                "server/controllers/orders.js",
                "server/services/orders.js",
            }
            if label == "full_stack_web_13f"
            else {"src/ontograph/retrieval/service.py", "src/ontograph/intelligence/context.py"}
        )

        cases = [
            _measure_packer(f"{label}:codebase_context", ctx, pack_codebase_context),
            _measure_packer(f"{label}:task_context", tc, pack_task_context, gold_paths=gold_web),
            _measure_packer(f"{label}:symbol_lookup", sm, pack_symbol_lookup),
            _measure_packer(f"{label}:dependency_trace", tr, pack_dependency_trace),
            _measure_packer(f"{label}:change_impact", im, pack_change_impact),
        ]

        # Bug localization packing across 500 / 5,000 / 50,000-line logs on small fixture
        if label == "full_stack_web_13f":
            for n_lines in (500, 5_000, 50_000):
                log_str = _build_noisy_log(n_lines)
                loc = eng.locate(
                    repo_path,
                    query="orders submit fails",
                    log=log_str,
                    mode=RankingMode.LIGHT,
                    cache_dir=cache,
                )
                c = _measure_packer(f"bug_locate_{n_lines}_lines", loc, pack_bug_localization)
                # Verify critical error/frame retention on balanced profile
                b_doc, _br, _bt = pack_bug_localization(loc, "balanced")
                c["balanced_retains_error"] = any(
                    "RareEarlyPaymentTimeoutError" in str(e.get("m", ""))
                    for e in b_doc.get("errs", [])
                )
                c["balanced_retains_frame"] = bool(b_doc.get("frames"))
                c["original_log_bytes"] = len(log_str.encode("utf-8"))
                cases.append(c)

        return {"label": label, "cases": cases, "memory_mib": _read_vm_mib()}


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "--small":
        print(
            json.dumps(
                _run_repo_pack_suite(
                    "full_stack_web_13f",
                    FIXTURE_SMALL,
                    "Add validation before submitting orders",
                    "submitOrder",
                    "server/services/orders.js",
                )
            )
        )
        return 0
    if len(sys.argv) >= 2 and sys.argv[1] == "--self":
        print(
            json.dumps(
                _run_repo_pack_suite(
                    "ontograph_400f",
                    REPO_ROOT,
                    "Add caching to task context retrieval",
                    "RetrievalService",
                    "src/ontograph/retrieval/service.py",
                )
            )
        )
        return 0

    p1 = subprocess.run(
        [sys.executable, __file__, "--small"], capture_output=True, text=True, check=True
    )
    p2 = subprocess.run(
        [sys.executable, __file__, "--self"], capture_output=True, text=True, check=True
    )
    s1 = json.loads(p1.stdout.strip().splitlines()[-1])
    s2 = json.loads(p2.stdout.strip().splitlines()[-1])
    all_cases = [*s1["cases"], *s2["cases"]]
    max_p95 = max(
        p["latency"]["p95_ms"] for c in all_cases for p in c["profiles"].values()
    )
    all_ok = all(c["all_profiles_compliant"] for c in all_cases)

    payload = {
        "hardware": {"platform": platform.platform(), "python": sys.version.split()[0]},
        "estimator": "est_utf8_div3 (conservative UTF-8 bytes/3; exact=False)",
        "target_warm_packing_p95_ms": 20.0,
        "observed_max_p95_ms": round(max_p95, 4),
        "meets_latency_target": max_p95 <= 20.0,
        "budget_compliance_pct": 100.0 if all_ok else 0.0,
        "note": (
            "Packing overhead only (excludes indexing, retrieval, and inference). "
            "Conservative byte-estimated reference tokens do NOT establish end-to-end "
            "LLM token savings or task-completion improvements (Phase 5)."
        ),
        "suites": {"small": s1, "medium_ontograph_self": s2},
    }
    out = REPO_ROOT / "reports" / "phase04" / "phase04d_benchmarks.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
