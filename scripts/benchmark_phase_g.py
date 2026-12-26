"""Reproducible Phase G benchmark: Phase F baseline vs Phase G streaming terminal intelligence."""

from __future__ import annotations

import io
import json
import math
import os
import platform
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from ontograph.config import workspace_id_for
from ontograph.intelligence.terminal import (
    TerminalRecoveryStore,
    run_wrapped_command,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINE_COMMIT = "4be695d"
OUT_JSON = REPO_ROOT / "reports" / "phase08" / "phase_g_benchmarks.json"


def _est_tokens(n_bytes: int) -> int:
    return int(math.ceil(max(0, n_bytes) / 4.0))


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(math.ceil((p / 100.0) * len(s))) - 1))
    return round(s[idx], 3)


def _workloads() -> list[dict[str, Any]]:
    w_a = "src/app.py\nsrc/utils.py\ntests/test_app.py\n"
    w_b = (
        "Traceback (most recent call last):\n"
        '  File "src/auth.py", line 42, in verify\n'
        "    raise ValueError('expired token')\n"
        "ValueError: expired token\n"
    )
    w_c = (
        "=== test session starts ===\n"
        + "".join(f"tests/test_mod_{i % 20}.py::test_case_{i} PASSED [ 50%]\n" for i in range(420))
        + "420 passed in 2.41s\n"
    )
    w_d = (
        "=== test session starts ===\n"
        + "".join(f"tests/test_ok_{i}.py::test_pass PASSED\n" for i in range(280))
        + "FAILED tests/test_billing.py::test_total - AssertionError: expected 8000, got 9980\n"
        + "E       assert 8000 == 9980\n"
        + "FAILED tests/test_billing.py::test_total - AssertionError: expected 0, got 4\n"
        + "E       assert 0 == 4\n"
        + "● AuthSuite › rejects expired JWT\n"
        + "--- FAIL: TestRateLimit (0.02s)\n"
        + "test parser::tests::strict_eof ... FAILED\n"
        + "".join(f"tests/test_post_{i}.py::test_pass PASSED\n" for i in range(40))
        + "5 failed, 320 passed in 3.12s\n"
    )
    w_e = (
        "".join(f"Checking module_{i}.ts ... ok\n" for i in range(280))
        + "src/a.ts(10,3): error TS2322: Type 'string' is not assignable to type 'number'.\n"
        + "src/b.ts(22,7): error TS2345: Argument of type 'null' is not assignable.\n"
        + "src/c.py:12:5: F401 'os' imported but unused\n"
        + "src/c.py:88:101: E501 Line too long (112 > 100)\n"
        + "src/d.py:42: error: Incompatible return value type [return-value]\n"
        + "error[E0308]: mismatched types\n"
        + "Found 6 errors in 4 files.\n"
    )
    w_f = (
        "diff --git a/src/core.py b/src/core.py\n"
        "--- a/src/core.py\n+++ b/src/core.py\n@@ -1,400 +1,400 @@\n"
        + "".join(f"+    val_{i} = compute_step({i}, 'payload_{i:04d}')\n" for i in range(520))
    )
    w_g = "".join(
        f"src/pkg_{i % 35}/mod_{i % 17}.py:{10 + (i % 90)}:def handle_req_{i}(ctx):\n"
        for i in range(600)
    )
    w_h = (
        "".join(
            f"2026-01-01T10:00:{i % 60:02d}Z INFO heartbeat worker={i % 8} ok latency_ms={i % 40}\n"
            for i in range(600)
        )
        + (
            "2026-01-01T10:01:00Z ERROR req_id=1001 upstream request failed HTTP 500 "
            "OPENAI_API_KEY=sk-proj-BENCHSECRET1234567890\n"
        )
        + "2026-01-01T10:01:01Z ERROR req_id=1002 upstream request failed HTTP 500\n"
        + "2026-01-01T10:01:02Z ERROR req_id=1003 upstream request failed HTTP 502\n"
        + "2026-01-01T10:01:03Z ERROR req_id=1004 upstream request failed HTTP 503\n"
        + "2026-01-01T10:01:04Z ERROR req_id=1005 upstream request failed HTTP 504\n"
        + "ERROR: db constraint violation SQLSTATE 23505\n"
        + "ERROR: db constraint violation SQLSTATE 23503\n"
        + "".join(
            f"2026-01-01T10:02:{i % 60:02d}Z INFO heartbeat worker={i % 8} ok latency_ms={i % 40}\n"
            for i in range(50)
        )
    )
    w_i = json.dumps(
        {
            "status": "error",
            "code": 503,
            "message": "downstream queue saturated",
            "failures": ["job_101", "job_204"],
            "records": [{"id": i, "state": "queued", "payload": "p" * 24} for i in range(240)],
        }
    )
    w_j = "".join(
        f"step_{i:04d} processed batch_alpha_{i} checksum_{i * 13:06d}\n" for i in range(420)
    )

    return [
        {
            "id": "A_short_success",
            "argv": ["git", "ls-files"],
            "exit_code": 0,
            "text": w_a,
            "expected_tokens": ["src/app.py", "src/utils.py"],
            "forbidden_tokens": [],
        },
        {
            "id": "B_small_fail",
            "argv": ["python", "src/auth.py"],
            "exit_code": 1,
            "text": w_b,
            "expected_tokens": ["src/auth.py", "ValueError: expired token"],
            "forbidden_tokens": [],
        },
        {
            "id": "C_verbose_passing_tests",
            "argv": ["pytest"],
            "exit_code": 0,
            "text": w_c,
            "expected_tokens": ["420 passed"],
            "forbidden_tokens": [],
        },
        {
            "id": "D_failing_tests_distinct_assertions",
            "argv": ["pytest"],
            "exit_code": 1,
            "text": w_d,
            "expected_tokens": [
                "expected 8000, got 9980",
                "expected 0, got 4",
                "AuthSuite",
                "TestRateLimit",
                "strict_eof",
                "5 failed",
            ],
            "forbidden_tokens": [],
        },
        {
            "id": "E_compiler_linter_errors",
            "argv": ["tsc"],
            "exit_code": 1,
            "text": w_e,
            "expected_tokens": ["TS2322", "TS2345", "F401", "E501", "E0308", "Found 6 errors"],
            "forbidden_tokens": [],
        },
        {
            "id": "F_git_diff_large",
            "argv": ["git", "diff"],
            "exit_code": 0,
            "text": w_f,
            "expected_tokens": ["diff --git a/src/core.py", "TRUNCATED"],
            "forbidden_tokens": [],
        },
        {
            "id": "G_search_output_large",
            "argv": ["rg", "handle_req"],
            "exit_code": 0,
            "text": w_g,
            "expected_tokens": ["src/pkg_0/mod_0.py"],
            "forbidden_tokens": [],
        },
        {
            "id": "H_repetitive_logs_http_sql_secret",
            "argv": ["server"],
            "exit_code": 1,
            "text": w_h,
            "expected_tokens": [
                "HTTP 500",
                "HTTP 502",
                "HTTP 503",
                "HTTP 504",
                "SQLSTATE 23505",
                "SQLSTATE 23503",
            ],
            "forbidden_tokens": ["sk-proj-BENCHSECRET1234567890"],
        },
        {
            "id": "I_structured_json",
            "argv": ["curl", "http://localhost/status"],
            "exit_code": 1,
            "text": w_i,
            "expected_tokens": ["downstream queue saturated", "503", "list[240]"],
            "forbidden_tokens": [],
        },
        {
            "id": "J_ordinary_noncompressible_log",
            "argv": ["batch-job"],
            "exit_code": 1,
            "text": w_j,
            "expected_tokens": ["step_0419"],
            "forbidden_tokens": [],
            "recovery_search": "step_0200",
        },
    ]


def _run_phase_f_baseline(workloads: list[dict[str, Any]], tmp: Path) -> dict[str, Any]:
    base_dir = tmp / "phase_f_src"
    base_dir.mkdir(parents=True, exist_ok=True)
    archive = subprocess.run(
        ["git", "archive", BASELINE_COMMIT, "src/"],
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        check=True,
    )
    subprocess.run(
        ["tar", "-x", "-C", str(base_dir)],
        input=archive.stdout,
        check=True,
    )
    in_path = tmp / "workloads.json"
    in_path.write_text(json.dumps(workloads), encoding="utf-8")
    runner = (
        "import json, sys, time\n"
        f"sys.path.insert(0, {str(base_dir / 'src')!r})\n"
        "from ontograph.intelligence.v2_tools import compress_cli_output\n"
        f"wls = json.loads(open({str(in_path)!r}).read())\n"
        "out = {}\n"
        "for w in wls:\n"
        "    times = []\n"
        "    md = ''\n"
        "    for _ in range(5):\n"
        "        t0 = time.perf_counter()\n"
        "        md, _ = compress_cli_output(w['text'], max_bytes=4096)\n"
        "        times.append((time.perf_counter() - t0) * 1000.0)\n"
        "    raw_b = len(w['text'].encode('utf-8'))\n"
        "    comp_b = len(md.encode('utf-8'))\n"
        "    kept = [tok for tok in w['expected_tokens'] if tok in md]\n"
        "    leaks = [tok for tok in w['forbidden_tokens'] if tok in md]\n"
        "    out[w['id']] = {\n"
        "        'raw_bytes': raw_b,\n"
        "        'output_bytes': comp_b,\n"
        "        'reduction_pct': round((1.0 - comp_b / max(1, raw_b)) * 100.0, 2),\n"
        "        'expected_retained': len(kept),\n"
        "        'expected_total': len(w['expected_tokens']),\n"
        "        'secret_leaks': len(leaks),\n"
        "        'wall_ms_p50': round(sorted(times)[len(times)//2], 3),\n"
        "    }\n"
        "print(json.dumps(out))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", runner],
        capture_output=True,
        text=True,
        check=True,
    )
    return dict(json.loads(proc.stdout))


def _bench_scale_subprocess(size_bytes: int, trials: int = 3) -> dict[str, Any]:
    code = (
        "import json, resource, time\n"
        "from ontograph.intelligence.terminal import StreamingTerminalCompressor\n"
        f"target = {size_bytes}\n"
        "line = b'2026-01-01T10:00:01Z INFO worker=1 heartbeat ok payload=0123456789abcdef\\n'\n"
        "err = b'2026-01-01T10:00:02Z ERROR req_id=x1 HTTP 503 upstream unavailable\\n'\n"
        "wall_ms, cpu_ms = [], []\n"
        "out_b, rec_b, trunc = 0, 0, False\n"
        f"for _ in range({trials}):\n"
        "    t0 = time.perf_counter()\n"
        "    c0 = time.process_time()\n"
        "    comp = StreamingTerminalCompressor(max_bytes=4096, capture_recovery=True)\n"
        "    sent = 0\n"
        "    chunk = line * 256\n"
        "    while sent < target:\n"
        "        rem = target - sent\n"
        "        c = chunk if rem >= len(chunk) else chunk[:rem]\n"
        "        comp.feed(c, stream='stdout')\n"
        "        sent += len(c)\n"
        "    if target > 2048:\n"
        "        comp.feed(err, stream='stderr')\n"
        "    res = comp.finish(exit_code=1 if target > 2048 else 0)\n"
        "    body, _, trunc = comp.build_recovery_payload()\n"
        "    wall_ms.append((time.perf_counter() - t0) * 1000.0)\n"
        "    cpu_ms.append((time.process_time() - c0) * 1000.0)\n"
        "    out_b = res.compressed_bytes\n"
        "    rec_b = len(body)\n"
        "rss_kib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss\n"
        "print(json.dumps({\n"
        "    'size_bytes': target,\n"
        "    'wall_ms': wall_ms,\n"
        "    'cpu_ms': cpu_ms,\n"
        "    'output_bytes': out_b,\n"
        "    'recovery_body_bytes': rec_b,\n"
        "    'truncated_storage': trunc,\n"
        "    'peak_rss_mib': round(rss_kib / 1024.0, 2),\n"
        "}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    d = json.loads(proc.stdout)
    return {
        "size_bytes": d["size_bytes"],
        "output_bytes": d["output_bytes"],
        "reduction_pct": round((1.0 - d["output_bytes"] / max(1, d["size_bytes"])) * 100.0, 2),
        "wall_ms_p50": _pct(d["wall_ms"], 50),
        "wall_ms_p95": _pct(d["wall_ms"], 95),
        "cpu_ms_p50": _pct(d["cpu_ms"], 50),
        "peak_rss_mib": d["peak_rss_mib"],
        "recovery_body_bytes": d["recovery_body_bytes"],
        "truncated_storage": d["truncated_storage"],
    }


def _bench_wrapper_e2e(workloads: list[dict[str, Any]], tmp: Path) -> list[dict[str, Any]]:
    ws = tmp / "ws"
    ws.mkdir(exist_ok=True)
    cache = tmp / "cache"
    ws_id = workspace_id_for(ws.resolve())
    rows: list[dict[str, Any]] = []

    for w in workloads:
        fixture = tmp / f"{w['id']}.txt"
        fixture.write_text(w["text"], encoding="utf-8")
        counter = tmp / f"{w['id']}.cnt"
        counter.write_text("0", encoding="utf-8")
        child_script = (
            "from pathlib import Path; import sys; "
            f"c = Path({str(counter)!r}); c.write_text(str(int(c.read_text()) + 1)); "
            f"sys.stdout.write(Path({str(fixture)!r}).read_text(encoding='utf-8')); "
            f"sys.exit({int(w['exit_code'])})"
        )
        cmd = [sys.executable, "-c", child_script]

        # Direct native execution baseline (3 trials).
        native_ms: list[float] = []
        for _ in range(3):
            t0 = time.perf_counter()
            subprocess.run(cmd, capture_output=True)
            native_ms.append((time.perf_counter() - t0) * 1000.0)

        # Reset counter and measure wrapped execution (3 trials).
        comp_times: list[float] = []
        child_times: list[float] = []
        last_rc = 0
        last_meta: dict[str, Any] = {}
        last_out = b""
        for _ in range(3):
            counter.write_text("0", encoding="utf-8")
            o_buf, e_buf = io.BytesIO(), io.BytesIO()
            last_rc, last_meta = run_wrapped_command(
                cmd,
                workspace=ws,
                cache_dir=cache,
                max_bytes=4096,
                stdout_io=o_buf,
                stderr_io=e_buf,
            )
            child_times.append(float(last_meta.get("child_ms", 0.0)))
            comp_times.append(float(last_meta.get("compression_ms", 0.0)))
            last_out = o_buf.getvalue()

        exec_count_after_run = int(counter.read_text())
        text_out = last_meta.get("markdown") or last_out.decode("utf-8", "replace")
        raw_b = len(w["text"].encode("utf-8"))
        out_b = int(last_meta.get("compressed_bytes", len(last_out)))
        kept = [tok for tok in w["expected_tokens"] if tok in text_out]
        leaks = [tok for tok in w["forbidden_tokens"] if tok in text_out]

        rec_bytes = 0
        rec_ok: bool | None = None
        handle = last_meta.get("recovery_handle")
        if handle and w.get("recovery_search"):
            r = TerminalRecoveryStore(cache).recover(
                str(handle), workspace_id=ws_id, search=str(w["recovery_search"])
            )
            rec_ok = bool(r.get("ok") and str(w["recovery_search"]) in str(r.get("markdown", "")))
            rec_bytes = int(r.get("recovered_bytes", 0))
        exec_count_after_recover = int(counter.read_text())

        cum_b = out_b + rec_bytes
        rows.append(
            {
                "id": w["id"],
                "expected_exit_code": w["exit_code"],
                "actual_exit_code": last_rc,
                "exit_code_preserved": last_rc == w["exit_code"],
                "bypassed": bool(last_meta.get("bypassed", False)),
                "fmt": last_meta.get("fmt", ""),
                "raw_bytes": raw_b,
                "model_facing_bytes": out_b,
                "est_raw_tokens_div4": _est_tokens(raw_b),
                "est_model_facing_tokens_div4": _est_tokens(out_b),
                "reduction_pct": round((1.0 - out_b / max(1, raw_b)) * 100.0, 2),
                "recovered_bytes": rec_bytes,
                "cumulative_model_bytes": cum_b,
                "cumulative_reduction_pct": round((1.0 - cum_b / max(1, raw_b)) * 100.0, 2),
                "recovery_ok": rec_ok,
                "command_executions_run": exec_count_after_run,
                "command_executions_after_recover": exec_count_after_recover,
                "expected_retained": len(kept),
                "expected_total": len(w["expected_tokens"]),
                "missing_expected": [t for t in w["expected_tokens"] if t not in text_out],
                "secret_leaks": len(leaks),
                "native_child_ms_p50": _pct(native_ms, 50),
                "wrapped_child_ms_p50": _pct(child_times, 50),
                "compression_overhead_ms_p50": _pct(comp_times, 50),
                "compression_overhead_ms_p95": _pct(comp_times, 95),
            }
        )

    store_disk = TerminalRecoveryStore(cache).disk_usage_bytes()
    return rows + [{"_recovery_store_disk_bytes": store_disk}]


def main() -> int:
    head = (
        subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            text=True,
            check=True,
        ).stdout.strip()
    )
    workloads = _workloads()
    with tempfile.TemporaryDirectory(prefix="og_bench_g_") as td:
        tmp = Path(td)
        phase_f = _run_phase_f_baseline(workloads, tmp)
        e2e_raw = _bench_wrapper_e2e(workloads, tmp)
        store_disk = int(e2e_raw[-1]["_recovery_store_disk_bytes"])
        e2e = e2e_raw[:-1]

    scales = [
        _bench_scale_subprocess(sz, trials=3 if sz <= 1_048_576 else 2)
        for sz in (512, 2_048, 16_384, 65_536, 1_048_576, 16_777_216)
    ]

    comparison = []
    for row in e2e:
        pf = phase_f[row["id"]]
        comparison.append(
            {
                "id": row["id"],
                "phase_f_output_bytes": pf["output_bytes"],
                "phase_g_output_bytes": row["model_facing_bytes"],
                "phase_f_retained": f"{pf['expected_retained']}/{pf['expected_total']}",
                "phase_g_retained": f"{row['expected_retained']}/{row['expected_total']}",
                "phase_f_reduction_pct": pf["reduction_pct"],
                "phase_g_reduction_pct": row["reduction_pct"],
                "phase_g_bypassed": row["bypassed"],
            }
        )

    total_raw = sum(r["raw_bytes"] for r in e2e)
    total_g = sum(r["model_facing_bytes"] for r in e2e)
    total_g_cum = sum(r["cumulative_model_bytes"] for r in e2e)
    total_f_ret = sum(phase_f[r["id"]]["expected_retained"] for r in e2e)
    total_g_ret = sum(r["expected_retained"] for r in e2e)
    total_exp = sum(r["expected_total"] for r in e2e)

    report: dict[str, Any] = {
        "benchmark": "phase_g_terminal_output_intelligence",
        "git_head": head,
        "phase_f_baseline_commit": BASELINE_COMMIT,
        "token_metric_note": (
            "est_*_tokens_div4 uses ceil(utf8_bytes / 4) approximation; "
            "all primary savings are measured in exact UTF-8 bytes."
        ),
        "environment": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "cpu_count": os.cpu_count(),
            "rtk_installed": shutil.which("rtk") is not None,
        },
        "summary": {
            "workloads_count": len(e2e),
            "all_exit_codes_preserved": all(r["exit_code_preserved"] for r in e2e),
            "all_zero_secret_leaks": all(r["secret_leaks"] == 0 for r in e2e),
            "all_single_command_execution": all(
                r["command_executions_run"] == 1 and r["command_executions_after_recover"] == 1
                for r in e2e
            ),
            "phase_f_diagnostic_retention": f"{total_f_ret}/{total_exp}",
            "phase_g_diagnostic_retention": f"{total_g_ret}/{total_exp}",
            "aggregate_raw_bytes": total_raw,
            "aggregate_phase_g_bytes": total_g,
            "aggregate_phase_g_cumulative_with_recovery_bytes": total_g_cum,
            "aggregate_phase_g_reduction_pct": round(
                (1.0 - total_g / max(1, total_raw)) * 100.0, 2
            ),
            "aggregate_phase_g_cumulative_reduction_pct": round(
                (1.0 - total_g_cum / max(1, total_raw)) * 100.0, 2
            ),
            "median_compression_overhead_ms": round(
                statistics.median(r["compression_overhead_ms_p50"] for r in e2e), 3
            ),
            "recovery_store_disk_bytes": store_disk,
            "scale_16mib_peak_rss_mib": scales[-1]["peak_rss_mib"],
            "scale_16mib_wall_ms_p50": scales[-1]["wall_ms_p50"],
        },
        "phase_f_vs_phase_g": comparison,
        "workloads": e2e,
        "scale_streaming": scales,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))
    print("\nPhase F vs Phase G retention & bytes:")
    for c in comparison:
        print(
            f"  {c['id']:38s}  F={c['phase_f_retained']} ({c['phase_f_output_bytes']:4d}B)  "
            f"G={c['phase_g_retained']} ({c['phase_g_output_bytes']:4d}B, "
            f"bypass={c['phase_g_bypassed']})"
        )
    print("\nScale streaming:")
    for s in scales:
        print(
            f"  {s['size_bytes']:10,d} B -> {s['output_bytes']:4d} B "
            f"({s['reduction_pct']:6.2f}%)  p50={s['wall_ms_p50']:7.2f} ms  "
            f"RSS={s['peak_rss_mib']:5.2f} MiB  trunc={s['truncated_storage']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
