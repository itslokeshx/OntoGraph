"""Phase 4B diagnostic distillation benchmark (500 / 5,000 / 50,000 lines vs Phase 2).

Measures diagnostic processing strictly separately from retrieval, ranking, and full query
latency. Does NOT claim LLM token savings based on log compression ratios.
"""

from __future__ import annotations

import json
import platform
import subprocess
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]


def _read_vm_mib() -> dict[str, float]:
    out: dict[str, float] = {}
    p = Path("/proc/self/status")
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            for k in ("VmRSS", "VmHWM"):
                if line.startswith(f"{k}:"):
                    out[k] = round(int(line.split()[1]) / 1024.0, 3)
    return out


def _build_log(n_lines: int) -> bytes:
    lines: list[bytes] = [
        b"ERROR RareEarlyPaymentTimeoutError: gateway shard 7 timeout\r\n",
        b"Authorization: Bearer sk-BENCHMARK_SECRET_TOKEN_9876543210\r\n",
        b"DB_PASSWORD=BenchSecretPassword99\r\n",
        b"POST /api/checkout status=500 req_id=req_bench_01\r\n",
    ]
    noise_n = max(0, n_lines - len(lines) - 3)
    for i in range(noise_n):
        lines.append(
            f"INFO 2026-12-22T00:00:{i % 60:02d}Z worker tick {i % 17} ok\r\n".encode()
        )
    lines.append(b"Caused by: java.sql.SQLException: deadlock detected\r\n")
    lines.append(b'  File "backend/checkout.py", line 142, in charge_order\r\n')
    lines.append(b"    at submitOrder (web/src/features/orders/submit.ts:24:11)\r\n")
    return b"".join(lines)


def _stats(vals: list[float]) -> dict[str, Any]:
    arr = np.asarray(vals, dtype=np.float64)
    return {
        "n": int(arr.size),
        "mean_ms": round(float(arr.mean()), 3),
        "p50_ms": round(float(np.percentile(arr, 50)), 3),
        "p95_ms": round(float(np.percentile(arr, 95)), 3),
        "max_ms": round(float(arr.max()), 3),
    }


def _bench_one(n_lines: int, trials: int) -> dict[str, Any]:
    from ontograph.inputs import DiagnosticInput, InputProcessor
    from ontograph.retrieval.diagnostics import compile_diagnostics

    raw = _build_log(n_lines)
    raw_text = raw.decode("utf-8")
    with tempfile.TemporaryDirectory() as td:
        ws = Path(td)
        log_path = ws / "bench.log"
        log_path.write_bytes(raw)
        proc = InputProcessor()

        # Warmup
        proc.process(DiagnosticInput(query="checkout 500", log_path="bench.log"), workspace_root=ws)
        compile_diagnostics(log_path=str(log_path), authorized_log_roots=(str(ws),))

        p2_ms: list[float] = []
        p4b_file_ms: list[float] = []
        p4b_inline_ms: list[float] = []

        for _ in range(trials):
            t0 = time.perf_counter()
            d2 = compile_diagnostics(log_path=str(log_path), authorized_log_roots=(str(ws),))
            p2_ms.append((time.perf_counter() - t0) * 1000.0)

            t1 = time.perf_counter()
            r_file = proc.process(
                DiagnosticInput(query="checkout 500", log_path="bench.log"), workspace_root=ws
            )
            p4b_file_ms.append((time.perf_counter() - t1) * 1000.0)

            t2 = time.perf_counter()
            r_in = proc.process(
                DiagnosticInput(query="checkout 500", log=raw_text), workspace_root=ws
            )
            p4b_inline_ms.append((time.perf_counter() - t2) * 1000.0)

        # Peak Python heap measurement for 4B file streaming
        tracemalloc.start()
        _ = proc.process(
            DiagnosticInput(query="checkout 500", log_path="bench.log"), workspace_root=ws
        )
        cur_heap, peak_heap = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        vm = _read_vm_mib()

        retained = {
            "python_frame_checkout": any(
                f.frame.raw_path == "backend/checkout.py" for f in r_file.frames
            ),
            "ts_frame_submit": any(
                f.frame.raw_path == "web/src/features/orders/submit.ts" for f in r_file.frames
            ),
            "rare_early_error": any(
                "RareEarlyPaymentTimeoutError" in e.message for e in r_file.extracted_errors
            ),
            "exception_cause": any("SQLException" in c for c in r_file.exception_causes),
            "http_500": any(h.status_code == 500 for h in r_file.http_evidence),
        }

        return {
            "lines": n_lines,
            "original_bytes": len(raw),
            "phase2_file": {
                **_stats(p2_ms),
                "redactions_applied": d2.redactions_applied,
                "truncated": d2.truncated,
                "frames": len(d2.frames),
            },
            "phase4b_file": {
                **_stats(p4b_file_ms),
                "distilled_bytes": r_file.distilled_bytes,
                "duplicate_lines_collapsed": r_file.duplicate_lines_collapsed,
                "redactions_applied": r_file.redactions_applied,
                "redaction_categories": list(r_file.redaction_categories),
                "truncated": r_file.truncated,
                "critical_evidence_retained": retained,
                "all_critical_retained": all(retained.values()),
            },
            "phase4b_inline": {
                **_stats(p4b_inline_ms),
                "distilled_bytes": r_in.distilled_bytes,
                "duplicate_lines_collapsed": r_in.duplicate_lines_collapsed,
                "redactions_applied": r_in.redactions_applied,
                "truncated": r_in.truncated,
            },
            "memory": {
                "tracemalloc_current_kib": round(cur_heap / 1024.0, 2),
                "tracemalloc_peak_kib": round(peak_heap / 1024.0, 2),
                **vm,
            },
        }


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        n = int(sys.argv[2])
        trials = 10 if n >= 50_000 else 20
        print(json.dumps(_bench_one(n, trials)))
        return 0

    results: dict[str, Any] = {}
    for n in (500, 5_000, 50_000):
        proc = subprocess.run(
            [sys.executable, __file__, "--worker", str(n)],
            capture_output=True,
            text=True,
            check=True,
        )
        results[str(n)] = json.loads(proc.stdout.strip().splitlines()[-1])

    p50k_p95 = float(results["50000"]["phase4b_file"]["p95_ms"])
    p50k_in_p95 = float(results["50000"]["phase4b_inline"]["p95_ms"])
    payload = {
        "hardware": {
            "platform": platform.platform(),
            "python": sys.version.split()[0],
        },
        "target_50k_ms": 1500.0,
        "phase4b_50k_file_meets_target": p50k_p95 <= 1500.0,
        "phase4b_50k_inline_meets_target": p50k_in_p95 <= 1500.0,
        "note": (
            "Diagnostic distillation latency only (separate from retrieval/ranking). "
            "Distilled summary byte reduction does not represent measured end-to-end "
            "LLM token savings (scheduled for Phase 5)."
        ),
        "sizes": results,
    }
    out_path = REPO_ROOT / "reports" / "phase04" / "phase04b_benchmarks.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
