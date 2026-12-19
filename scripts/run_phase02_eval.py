"""Resumable Phase 2 M08 evaluation, M09 benchmark, log benchmark, and CLI demo generator."""

from __future__ import annotations

import hashlib
import json
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.retrieval.contracts import (
    DEFAULT_RESPONSE_BUDGET_BYTES,
    RetrievalRequest,
)
from ontograph.retrieval.diagnostics import LOG_MAX_LINE_BYTES, compile_diagnostics
from ontograph.retrieval.evaluation import (
    EvalGold,
    EvalIssue,
    _canonical_predictions_for_seal,
    run_blinded_evaluation,
)
from ontograph.retrieval.features import (
    FEATURE_SCHEMA_DIGEST,
    load_feature_bundle,
    save_feature_bundle,
    schema_as_dict,
)
from ontograph.retrieval.service import RetrievalService

REPORT_DIR = Path("reports/phase02/v1.1")
WORK_ROOT = Path("/tmp/ontograph_p2_eval")


def _free_gb(path: str = "/") -> float:
    return shutil.disk_usage(path).free / (1024**3)


def _dir_bytes(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for p in path.rglob("*"):
        if p.is_file():
            total += p.stat().st_size
    return total


def _rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return round(s[idx], 3)


def _generate_fullstack_repo(
    repo_dir: Path, n_files: int, *, seed_tag: str = "s"
) -> dict[str, str]:
    """Generate deterministic mixed Python/JS/TS/JSX/MD/RB repo for controlled benchmarks."""
    repo_dir.mkdir(parents=True, exist_ok=True)
    special: dict[str, str] = {}
    # Core realistic full-stack workflow
    core = {
        "frontend/CheckoutPage.jsx": (
            "import React from 'react';\n"
            "import { submitPayment } from './apiClient';\n"
            "export function CheckoutPage() {\n"
            "  const onPay = () => submitPayment('order_1');\n"
            "  return <button onClick={onPay}>Pay Now</button>;\n"
            "}\n"
        ),
        "frontend/apiClient.js": (
            "export async function submitPayment(orderId) {\n"
            "  return fetch('/api/v1/checkout/pay', { method: 'POST', body: orderId });\n"
            "}\n"
        ),
        "backend/server.js": (
            "import express from 'express';\n"
            "import { settleOrder } from './orders.js';\n"
            "const app = express();\n"
            "export function handlePay(req, res) {\n"
            "  return res.json(settleOrder(req.body.orderId));\n"
            "}\n"
            "app.post('/api/v1/checkout/pay', handlePay);\n"
        ),
        "backend/orders.js": (
            "export function settleOrder(orderId) {\n"
            "  // intentional fixture symptom: returns pending status after payment succeeds\n"
            "  return { orderId, status: 'pending' };\n"
            "}\n"
        ),
        "backend/late_refund.py": (
            "def issue_refund_ledger(tx_id):\n"
            "    # rare token: pending\n"
            "    return {'tx': tx_id, 'ledger': 'queued'}\n"
        ),
        "backend/broken_parser.py": "def broken_invoice_handler(:\n    return 'partial_ast_ok'\n",
        "scripts/billing_sync.rb": "def sync_billing_cron_rb\n  puts 'ok'\nend\n",
        "docs/payments.md": "# Payments Guide\nOverview of checkout payment retry lifecycle.\n",
        "tests/test_orders.py": "def test_order_pending_status():\n    assert True\n",
    }
    for rel, txt in core.items():
        p = repo_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
        special[rel] = txt

    remaining = max(0, n_files - len(core))
    for i in range(remaining):
        mod = i % 10
        if mod < 4:
            rel = f"services/svc_{i // 100}/handler_{i:05d}.py"
            txt = (
                f"def process_item_{i}(payload):\n"
                f"    # {seed_tag} checkout order payment pending distractor {i}\n"
                f"    if not payload:\n"
                f"        return 'ERR_ITEM_{i}'\n"
                f"    return {{'id': {i}, 'status': 'ok'}}\n"
            )
        elif mod < 8:
            rel = f"web/components/cmp_{i // 100}/Widget_{i:05d}.tsx"
            txt = (
                f"import React from 'react';\n"
                f"export function Widget_{i}({{ label }}: {{ label: string }}) {{\n"
                f"  // {seed_tag} order view payment pending status {i}\n"
                f"  return <div>{{label}} {i}</div>;\n"
                f"}}\n"
            )
        else:
            rel = f"lib/utils/util_{i // 100}/mod_{i:05d}.js"
            txt = f"export function helper_{i}(x) {{\n  return x + {i};\n}}\n"
        p = repo_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
    return special


def run_log_benchmark() -> dict[str, Any]:
    results: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="ontograph_p2_log_") as td:
        tdir = Path(td)
        for n_lines in (5_000, 50_000):
            lp = tdir / f"bench_{n_lines}.log"
            chunks: list[bytes] = []
            for i in range(n_lines - 1):
                if i == 100:
                    chunks.append(b"X" * (LOG_MAX_LINE_BYTES + 1024) + b"\r\n")
                elif i == 250:
                    chunks.append(b"Authorization: Bearer sk-BENCHSECRETTOKEN999999999999\r\n")
                else:
                    chunks.append(
                        (
                            "\x1b[32mINFO\x1b[0m 2026-01-01T00:00:01Z "
                            f"worker tick={i} GET /api/v1/orders\r\n"
                        ).encode()
                    )
            chunks.append(b'  File "backend/orders.py", line 12, in settle_order\r\n')
            raw = b"".join(chunks)
            lp.write_bytes(raw)
            rss_before = _rss_mb()
            t0 = time.perf_counter()
            diag = compile_diagnostics(log_path=str(lp), authorized_log_roots=(str(tdir),))
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            rss_after = _rss_mb()
            results[f"{n_lines}_lines"] = {
                "log_bytes": len(raw),
                "lines_processed": diag.lines_processed,
                "overlong_lines": diag.overlong_lines,
                "frames_found": len(diag.frames),
                "redactions_applied": diag.redactions_applied,
                "truncated": diag.truncated,
                "elapsed_ms": round(elapsed_ms, 2),
                "rss_before_mb": round(rss_before, 2),
                "rss_after_mb": round(rss_after, 2),
                "under_1500ms": elapsed_ms <= 1500.0,
            }
    return results


def run_scale_benchmarks() -> dict[str, Any]:
    out: dict[str, Any] = {
        "disk_free_start_gb": round(_free_gb("/"), 2),
        "scales": {},
    }
    scales = [100, 500, 1000, 5000]
    if _free_gb("/") >= 3.0:
        scales.append(10_000)

    queries = [
        ("checkout order pending payment", ()),
        ("submitPayment apiClient", ()),
        ("settleOrder status", ()),
        ("handlePay express post", ()),
        ("CheckoutPage button pay", ()),
        ("broken_invoice_handler", ()),
        ("sync_billing_cron_rb", ()),
        ("issue_refund_ledger", ("backend/late_refund.py",)),
        ("nonexistent_token_zzz", ()),
        ("Widget handler payload status", ()),
    ]
    svc = RetrievalService()
    bin_path = str(Path(sys.executable).parent / "ontograph")

    for n in scales:
        if _free_gb("/") < 1.5:
            out["scales"][str(n)] = {
                "status": "SKIPPED_LOW_DISK",
                "free_gb": round(_free_gb("/"), 2),
            }
            continue
        rdir = WORK_ROOT / f"scale_{n}"
        cdir = WORK_ROOT / f"cache_{n}"
        if rdir.exists():
            shutil.rmtree(rdir)
        if cdir.exists():
            shutil.rmtree(cdir)
        _generate_fullstack_repo(rdir, n, seed_tag=f"sc{n}")
        t0 = time.perf_counter()
        rep = sync(
            rdir,
            SyncOptions(
                policy=IndexPolicy(cochange_enabled=False, pack_cas_blobs=(n >= 5000)),
                cache_dir=cdir,
            ),
        )
        cold_index_ms = (time.perf_counter() - t0) * 1000.0
        cache_bytes = _dir_bytes(cdir)

        # Warm 100 queries per scale (in-process)
        latencies: list[float] = []
        resp_bytes: list[int] = []
        under_4k = 0
        for qi in range(100):
            qt, eps = queries[qi % len(queries)]
            tq = time.perf_counter()
            resp, _pk, _ = svc.retrieve(
                RetrievalRequest(
                    workspace_root=str(rdir),
                    cache_dir=str(cdir),
                    query_text=qt,
                    explicit_paths=eps,
                    limit=5,
                )
            )
            latencies.append((time.perf_counter() - tq) * 1000.0)
            resp_bytes.append(resp.serialized_bytes)
            if resp.serialized_bytes <= DEFAULT_RESPONSE_BUDGET_BYTES:
                under_4k += 1

        # CLI cold-start latency sample (5 invocations on 1K/5K)
        cli_ms: list[float] = []
        if n in (1000, 5000):
            for _ in range(5):
                tc = time.perf_counter()
                subprocess.run(
                    [
                        bin_path,
                        "retrieve",
                        str(rdir),
                        "--query",
                        "checkout order pending",
                        "--cache-dir",
                        str(cdir),
                        "--json",
                    ],
                    capture_output=True,
                    check=True,
                )
                cli_ms.append((time.perf_counter() - tc) * 1000.0)

        # No-op sync + one-file edit sync + corrupt CSR fallback timing on 1K
        extra: dict[str, Any] = {}
        if n == 1000:
            tn = time.perf_counter()
            nrep = sync(
                rdir,
                SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cdir),
            )
            extra["noop_sync_ms"] = round((time.perf_counter() - tn) * 1000.0, 2)
            extra["noop_flag"] = nrep.noop
            (rdir / "backend/orders.js").write_text(
                "export function settleOrder(orderId) {\n"
                "  return { orderId, status: 'paid_ok' };\n}\n",
                encoding="utf-8",
            )
            te = time.perf_counter()
            sync(rdir, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cdir))
            extra["one_file_edit_sync_ms"] = round((time.perf_counter() - te) * 1000.0, 2)
            # Corrupt CSR check
            for target_dir in (*cdir.glob("graph_gen_*"), cdir / "graph_payloads"):
                if not target_dir.is_dir():
                    continue
                for nf in target_dir.rglob("*"):
                    if nf.is_file() and nf.suffix in (".npy", ".bin", ".json"):
                        nf.chmod(0o600)
                        nf.write_bytes(b"BAD")
            tf = time.perf_counter()
            fb_r, _fbp, _ = svc.retrieve(
                RetrievalRequest(
                    workspace_root=str(rdir), cache_dir=str(cdir), query_text="settleOrder"
                )
            )
            extra["corrupt_csr_fallback_ms"] = round((time.perf_counter() - tf) * 1000.0, 2)
            extra["corrupt_csr_status"] = fb_r.status.value

        out["scales"][str(n)] = {
            "indexed_files": rep.indexed_files,
            "cold_index_ms": round(cold_index_ms, 2),
            "cache_bytes": cache_bytes,
            "peak_rss_mb": round(_rss_mb(), 2),
            "warm_queries": 100,
            "p50_ms": _pct(latencies, 50),
            "p95_ms": _pct(latencies, 95),
            "p99_ms": _pct(latencies, 99),
            "max_ms": round(max(latencies), 3),
            "mean_bytes": round(sum(resp_bytes) / len(resp_bytes), 1),
            "max_bytes": max(resp_bytes),
            "under_4kb_pct": round(100.0 * under_4k / len(resp_bytes), 2),
            "cli_cold_start_ms": [round(x, 1) for x in cli_ms] if cli_ms else None,
            **extra,
        }
        shutil.rmtree(rdir, ignore_errors=True)
        shutil.rmtree(cdir, ignore_errors=True)
    out["disk_free_end_gb"] = round(_free_gb("/"), 2)
    return out


def run_feature_schema_export() -> dict[str, Any]:
    sdict = schema_as_dict()
    sdict["schema_digest"] = FEATURE_SCHEMA_DIGEST
    (REPORT_DIR / "feature_schema_v1.json").write_text(
        json.dumps(sdict, indent=2), encoding="utf-8"
    )

    rdir = WORK_ROOT / "feat_sample"
    cdir = WORK_ROOT / "feat_sample_cache"
    shutil.rmtree(rdir, ignore_errors=True)
    shutil.rmtree(cdir, ignore_errors=True)
    _generate_fullstack_repo(rdir, 20, seed_tag="feat")
    sync(rdir, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cdir))
    svc = RetrievalService()
    resp, _pk, fb = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(rdir),
            cache_dir=str(cdir),
            query_text="CheckoutPage submitPayment settleOrder pending",
            emit_receipt=True,
        ),
        emit_features=True,
    )
    assert fb is not None
    npz_p, man_p = save_feature_bundle(
        REPORT_DIR,
        stem="sample_features",
        features=fb["features"],
        manifest=fb["manifest"],
        projection=fb["projection"],
    )
    reloaded, rman = load_feature_bundle(npz_p, man_p)
    ok = (
        reloaded["features"].shape == fb["features"].shape
        and reloaded["features"].dtype == fb["features"].dtype
        and rman["schema_digest"] == FEATURE_SCHEMA_DIGEST
    )
    shutil.rmtree(rdir, ignore_errors=True)
    shutil.rmtree(cdir, ignore_errors=True)
    return {
        "schema_digest": FEATURE_SCHEMA_DIGEST,
        "shape": list(fb["features"].shape),
        "dtype": str(fb["features"].dtype),
        "round_trip_ok": ok,
        "npz": npz_p.name,
        "manifest": man_p.name,
        "pool_size": len(resp.full_pool),
    }


def _build_synthetic_eval_suite() -> tuple[list[EvalIssue], list[EvalGold], list[Path]]:
    """Build 6 independent synthetic repo families (18 positive + 4 no-answer issues)."""
    issues: list[EvalIssue] = []
    golds: list[EvalGold] = []
    cleanup: list[Path] = []
    families = ["shop_js", "pay_py", "clinic_ts", "ledger_mix", "booking_fs", "billing_api"]
    for idx, fam in enumerate(families):
        rdir = WORK_ROOT / f"eval_{fam}"
        cdir = WORK_ROOT / f"eval_{fam}_cache"
        shutil.rmtree(rdir, ignore_errors=True)
        shutil.rmtree(cdir, ignore_errors=True)
        _generate_fullstack_repo(rdir, 80 + idx * 10, seed_tag=fam)
        # Add family-specific service module with graph call chain (UI -> api -> route -> model)
        extra = {
            f"src/{fam}_ui.jsx": (
                f"import {{ call_{fam} }} from './{fam}_client';\n"
                f"export function Form_{fam}() {{ return call_{fam}(); }}\n"
            ),
            f"src/{fam}_client.js": (
                f"export function call_{fam}() {{\n"
                f"  return fetch('/api/{fam}/charge', {{method:'POST'}});\n}}\n"
            ),
            f"src/{fam}_srv.js": (
                f"import express from 'express';\n"
                f"import {{ persist_{fam} }} from './{fam}_db.js';\n"
                f"const app = express();\n"
                f"export function post_{fam}(req, res) {{\n"
                f"  return res.json(persist_{fam}(req.body));\n}}\n"
                f"app.post('/api/{fam}/charge', post_{fam});\n"
            ),
            f"src/{fam}_db.js": (
                f"export function persist_{fam}(payload) {{\n"
                f"  // stores invoice ledger state\n"
                f"  return {{ saved: true, state: 'stuck_pending' }};\n"
                f"}}\n"
            ),
            f"src/{fam}_dup_a/worker.py": "def run_task():\n    return 'a'\n",
            f"src/{fam}_dup_b/worker.py": "def run_task():\n    return 'b'\n",
        }
        for rel, txt in extra.items():
            p = rdir / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(txt, encoding="utf-8")
        sync(rdir, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cdir))
        cleanup.extend([rdir, cdir])

        # Issue 1: symptom pointing to UI + backend chain
        issues.append(
            EvalIssue(
                issue_id=f"{fam}_01_chain",
                repo_family=fam,
                workspace_root=str(rdir),
                cache_dir=str(cdir),
                query_text=f"Form_{fam} succeeds but charge state stuck pending",
                cohort="synthetic",
            )
        )
        golds.append(EvalGold(f"{fam}_01_chain", (f"src/{fam}_db.js", f"src/{fam}_srv.js")))

        # Issue 2: explicit path buried with distractors
        issues.append(
            EvalIssue(
                issue_id=f"{fam}_02_exact",
                repo_family=fam,
                workspace_root=str(rdir),
                cache_dir=str(cdir),
                query_text="payment order pending failure",
                explicit_paths=("backend/late_refund.py",),
                cohort="synthetic",
            )
        )
        golds.append(EvalGold(f"{fam}_02_exact", ("backend/late_refund.py",)))

        # Issue 3: stack trace / symbol
        issues.append(
            EvalIssue(
                issue_id=f"{fam}_03_sym",
                repo_family=fam,
                workspace_root=str(rdir),
                cache_dir=str(cdir),
                query_text="settleOrder returns wrong pending state after POST",
                explicit_routes=("POST /api/v1/checkout/pay",),
                cohort="synthetic",
            )
        )
        golds.append(EvalGold(f"{fam}_03_sym", ("backend/server.js", "backend/orders.js")))

    # 4 no-answer queries across existing families
    for i in range(4):
        fam = families[i]
        rdir = WORK_ROOT / f"eval_{fam}"
        cdir = WORK_ROOT / f"eval_{fam}_cache"
        issues.append(
            EvalIssue(
                issue_id=f"no_ans_{i:02d}",
                repo_family=fam,
                workspace_root=str(rdir),
                cache_dir=str(cdir),
                query_text=f"quantum_flux_capacitor_error_{i}_missing",
                cohort="no_answer",
            )
        )
        golds.append(EvalGold(f"no_ans_{i:02d}", (), no_answer=True))

    return issues, golds, cleanup


def _run_real_pilot_eval() -> tuple[list[EvalIssue], list[EvalGold], list[Path], dict[str, Any]]:
    """Clone 2 small permissive OSS repos shallowly (git only, zero API) for honest pilot check."""
    pilot_specs = [
        ("click_pilot", "https://github.com/pallets/click.git", "pallets/click", "BSD-3-Clause"),
        ("express_pilot", "https://github.com/expressjs/express.git", "expressjs/express", "MIT"),
    ]
    issues: list[EvalIssue] = []
    golds: list[EvalGold] = []
    cleanup: list[Path] = []
    meta: list[dict[str, Any]] = []

    for slug, url, label, lic in pilot_specs:
        if _free_gb("/") < 2.0:
            meta.append({"repo": label, "status": "SKIPPED_LOW_DISK"})
            continue
        rdir = WORK_ROOT / slug
        cdir = WORK_ROOT / f"{slug}_cache"
        shutil.rmtree(rdir, ignore_errors=True)
        shutil.rmtree(cdir, ignore_errors=True)
        try:
            subprocess.run(
                ["git", "clone", "--depth=25", "--quiet", url, str(rdir)],
                check=True,
                timeout=45,
            )
        except Exception as exc:
            meta.append({"repo": label, "status": f"CLONE_FAILED:{type(exc).__name__}"})
            continue
        cleanup.extend([rdir, cdir])
        log_out = subprocess.run(
            ["git", "-C", str(rdir), "log", "-n", "20", "--pretty=format:%H\t%s"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()

        mined = 0
        for line in log_out:
            parts = line.split("\t", 1)
            if len(parts) != 2:
                continue
            sha, subj = parts
            low = subj.lower()
            if not any(k in low for k in ("fix", "bug", "error", "issue", "crash", "handle")):
                continue
            files_changed = subprocess.run(
                ["git", "-C", str(rdir), "diff-tree", "--no-commit-id", "--name-only", "-r", sha],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.splitlines()
            src_changed = [f for f in files_changed if f.endswith((".py", ".js", ".ts"))][:5]
            if not src_changed:
                continue
            # Checkout parent (pre-fix state!) in isolated detached worktree
            parent = f"{sha}^"
            chk = subprocess.run(
                ["git", "-C", str(rdir), "rev-parse", "--verify", parent], capture_output=True
            )
            if chk.returncode != 0:
                continue
            wt = WORK_ROOT / f"{slug}_pre_{mined}"
            shutil.rmtree(wt, ignore_errors=True)
            wtc = WORK_ROOT / f"{slug}_prec_{mined}"
            shutil.rmtree(wtc, ignore_errors=True)
            subprocess.run(
                ["git", "-C", str(rdir), "checkout", "--quiet", "--detach", parent], check=True
            )
            shutil.copytree(rdir, wt, ignore=shutil.ignore_patterns(".git"))
            cleanup.extend([wt, wtc])
            sync(wt, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=wtc))
            # Verify gold files exist in pre-fix tree (skip creation-only)
            present = [f for f in src_changed if (wt / f).is_file()]
            if not present:
                continue
            iid = f"{slug}_{mined:02d}"
            issues.append(
                EvalIssue(
                    issue_id=iid,
                    repo_family=slug,
                    workspace_root=str(wt),
                    cache_dir=str(wtc),
                    query_text=subj,
                    cohort="real_pilot",
                )
            )
            golds.append(EvalGold(iid, tuple(present), notes=f"{label}@{sha[:8]}"))
            mined += 1
            if mined >= 2:
                break
        meta.append({"repo": label, "license": lic, "status": "OK", "mined_commits": mined})
    return (
        issues,
        golds,
        cleanup,
        {"repos": meta, "label": "pilot_only_inconclusive_under_5_clusters"},
    )


def run_cli_demo() -> str:
    rdir = WORK_ROOT / "cli_demo_repo"
    cdir = WORK_ROOT / "cli_demo_cache"
    shutil.rmtree(rdir, ignore_errors=True)
    shutil.rmtree(cdir, ignore_errors=True)
    _generate_fullstack_repo(rdir, 30, seed_tag="demo")
    bin_path = str(Path(sys.executable).parent / "ontograph")
    subprocess.run(
        [bin_path, "index", str(rdir), "--no-cochange", "--cache-dir", str(cdir)],
        check=True,
        capture_output=True,
    )

    demos: list[tuple[str, list[str]]] = [
        (
            "1. Symptom query with explicit path protection",
            [
                bin_path,
                "retrieve",
                str(rdir),
                "--query",
                "Payment succeeds but order shows pending",
                "--path",
                "backend/late_refund.py",
                "--cache-dir",
                str(cdir),
                "--json",
            ],
        ),
        (
            "2. Full-stack checkout trace",
            [
                bin_path,
                "retrieve",
                str(rdir),
                "--query",
                "CheckoutPage submitPayment settleOrder",
                "--cache-dir",
                str(cdir),
                "--json",
            ],
        ),
        (
            "3. Honest NO_MATCH failure case",
            [
                bin_path,
                "retrieve",
                str(rdir),
                "--query",
                "nonexistent_quantum_billing_error",
                "--cache-dir",
                str(cdir),
                "--json",
            ],
        ),
    ]
    md = ["# Phase 2 CLI Demo (Captured Live Outputs)", ""]
    for title, cmd in demos:
        p = subprocess.run(cmd, capture_output=True, text=True, check=True)
        md.append(f"## {title}")
        md.append("```json")
        md.append(p.stdout.strip())
        md.append("```")
        md.append("")

    # Also capture paging
    first_json = json.loads(
        subprocess.run(demos[1][1], capture_output=True, text=True, check=True).stdout
    )
    cur = first_json["page"]["cursor"]
    if cur:
        p_pg = subprocess.run(
            [bin_path, "retrieve-page", str(rdir), cur, "--cache-dir", str(cdir), "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        md.append("## 4. Snapshot-bound page 2 cursor")
        md.append("```json")
        md.append(p_pg.stdout.strip())
        md.append("```")
        md.append("")

    shutil.rmtree(rdir, ignore_errors=True)
    shutil.rmtree(cdir, ignore_errors=True)
    return "\n".join(md)


def main() -> int:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    t_start = time.perf_counter()
    print(f"[start] free_gb={_free_gb('/'):.2f}")

    # 1. Feature Schema v1 + sample .npz export
    feat_info = run_feature_schema_export()
    print(f"[features] round_trip_ok={feat_info['round_trip_ok']} shape={feat_info['shape']}")

    # 2. Log streaming benchmark
    log_bench = run_log_benchmark()
    (REPORT_DIR / "log_benchmark.json").write_text(
        json.dumps(log_bench, indent=2), encoding="utf-8"
    )
    b50 = log_bench["50000_lines"]
    print(f"[log_bench] 50k_ms={b50['elapsed_ms']} under_1500={b50['under_1500ms']}")

    # 3. Synthetic scale benchmarks
    scale_bench = run_scale_benchmarks()
    (REPORT_DIR / "benchmarks.json").write_text(
        json.dumps(scale_bench, indent=2), encoding="utf-8"
    )
    print(
        f"[scales] completed keys={list(scale_bench['scales'].keys())} "
        f"free_end_gb={scale_bench['disk_free_end_gb']}"
    )

    # 4. Blinded evaluation (synthetic 6-family + optional real OSS pilot)
    syn_issues, syn_golds, syn_clean = _build_synthetic_eval_suite()
    pilot_issues, pilot_golds, pilot_clean, pilot_meta = _run_real_pilot_eval()
    all_issues = [*syn_issues, *pilot_issues]

    manifest_obj = {
        "schema": "phase02-eval-manifest-v1.1",
        "cohorts": {
            "synthetic_families": 6,
            "synthetic_issues": len(syn_issues),
            "real_pilot_issues": len(pilot_issues),
            "real_pilot_meta": pilot_meta,
        },
        # Runtime blinded issue fields ONLY (zero gold_paths / patch_hash / diffs!)
        "issues": [
            {
                "issue_id": i.issue_id,
                "repo_family": i.repo_family,
                "cohort": i.cohort,
                "query_text": i.query_text,
                "explicit_paths": list(i.explicit_paths),
                "explicit_symbols": list(i.explicit_symbols),
                "explicit_routes": list(i.explicit_routes),
            }
            for i in all_issues
        ],
    }
    (REPORT_DIR / "eval_manifest.json").write_text(
        json.dumps(manifest_obj, indent=2), encoding="utf-8"
    )

    sealed_syn, eval_syn = run_blinded_evaluation(
        syn_issues, syn_golds, n_resamples=10_000, seed=42
    )
    sealed_pilot = None
    eval_pilot = None
    if pilot_issues:
        sealed_pilot, eval_pilot = run_blinded_evaluation(
            pilot_issues, pilot_golds, n_resamples=2_000, seed=42
        )

    combined_preds = {
        arm: [
            *sealed_syn["predictions"].get(arm, []),
            *(sealed_pilot["predictions"].get(arm, []) if sealed_pilot else []),
        ]
        for arm in sealed_syn["arms"]
    }
    comb_sha = hashlib.sha256(
        json.dumps(
            _canonical_predictions_for_seal(combined_preds),
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    (REPORT_DIR / "predictions_sealed.json").write_text(
        json.dumps(
            {
                "sealed_sha256": comb_sha,
                "arms": sealed_syn["arms"],
                "issue_count": len(all_issues),
                "predictions": combined_preds,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    eval_out = {
        "sealed_predictions_sha256": comb_sha,
        "synthetic_cohort": eval_syn,
        "real_pilot_cohort": eval_pilot or {"status": "NO_PILOT_COMMITS_MINED", "meta": pilot_meta},
        "real_pilot_meta": pilot_meta,
    }
    (REPORT_DIR / "eval_results.json").write_text(json.dumps(eval_out, indent=2), encoding="utf-8")
    (REPORT_DIR / "per_issue_table.json").write_text(
        json.dumps(
            {
                "synthetic": eval_syn["per_issue"],
                "real_pilot": eval_pilot["per_issue"] if eval_pilot else {},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    for p in (*syn_clean, *pilot_clean):
        shutil.rmtree(p, ignore_errors=True)

    # 5. Live CLI demo capture
    (REPORT_DIR / "cli_demo.md").write_text(run_cli_demo(), encoding="utf-8")
    shutil.rmtree(WORK_ROOT, ignore_errors=True)
    print(f"[done] elapsed_s={time.perf_counter() - t_start:.1f} free_gb={_free_gb('/'):.2f}")
    return 0


if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parent.parent)
    raise SystemExit(main())
