"""Phase F reproducible benchmark: F0 (Phase E 32b2eef) vs F1 (Phase F Evidence Compiler)."""

from __future__ import annotations

import argparse
import contextlib
import gc
import hashlib
import json
import math
import os
import platform
import re
import resource
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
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
    gold_symbols: tuple[str, ...] = ()
    explicit_paths: tuple[str, ...] = ()
    explicit_symbols: tuple[str, ...] = ()
    stack: str = ""
    budget: str | int = "balanced"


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


def _est_tokens_div3(n_bytes: int) -> int:
    return math.ceil(n_bytes / 3) if n_bytes > 0 else 0


def _est_tokens_div4(n_bytes: int) -> int:
    return math.ceil(n_bytes / 4) if n_bytes > 0 else 0


def _fences_balanced(md: str) -> bool:
    open_len = 0
    for ln in md.splitlines():
        st = ln.lstrip()
        if not st.startswith("```"):
            continue
        n = 0
        while n < len(st) and st[n] == "`":
            n += 1
        info = st[n:].strip()
        if open_len == 0:
            open_len = n
        elif n >= open_len and not info:
            open_len = 0
    return open_len == 0


def _verify_markdown_provenance(repo: Path, md: str) -> dict[str, Any]:
    """Independently check delivered code blocks & line numbers against source files on disk."""
    lines = md.splitlines()
    hdr_re = re.compile(r"^#{2,3}\s+(?:#\d+\s+)?([^\s:]+):(\d+)-(\d+)\b")
    ln_re = re.compile(r"^\s*(\d+)(?::[0-9a-f]{3})?\|\s?(.*)$")
    delivered_files: list[str] = []
    verified_lines = 0
    mismatched_lines = 0
    false_edit_ready = 0
    corrupted_redactions = 0
    i = 0
    while i < len(lines):
        m = hdr_re.match(lines[i])
        if m:
            hdr_line = lines[i]
            rel_path, ls_s, le_s = m.group(1), int(m.group(2)), int(m.group(3))
            if rel_path not in delivered_files:
                delivered_files.append(rel_path)
            is_er = "EDIT-READY" in hdr_line
            if is_er and any(
                bad in hdr_line
                for bad in ("FOLDED", "PARTIAL", "COMPACTED", "REDACTED", "STALE")
            ):
                false_edit_ready += 1
            fp = repo / rel_path
            if fp.is_file() and i + 1 < len(lines) and lines[i + 1].startswith("```"):
                disk_lines = (
                    fp.read_text(encoding="utf-8", errors="replace")
                    .replace("\r\n", "\n")
                    .replace("\r", "\n")
                    .split("\n")
                )
                if disk_lines and disk_lines[-1] == "":
                    disk_lines = disk_lines[:-1]
                j = i + 2
                block_lines: list[str] = []
                while j < len(lines) and not lines[j].startswith("```"):
                    block_lines.append(lines[j])
                    j += 1
                block_txt = "\n".join(block_lines)
                if is_er and ("[REDACTED" in block_txt or "... doc L" in block_txt):
                    false_edit_ready += 1
                if ": [REDACTED]" in block_txt and "def " in block_txt:
                    corrupted_redactions += 1
                for b in block_lines:
                    nm = ln_re.match(b)
                    if nm is not None:
                        lno = int(nm.group(1))
                        txt = nm.group(2)
                        if (
                            ls_s <= lno <= le_s
                            and 1 <= lno <= len(disk_lines)
                            and disk_lines[lno - 1] == txt
                        ):
                            verified_lines += 1
                        else:
                            mismatched_lines += 1
                i = j
        i += 1
    return {
        "delivered_files": delivered_files,
        "verified_lines": verified_lines,
        "mismatched_lines": mismatched_lines,
        "false_edit_ready": false_edit_ready,
        "corrupted_redactions": corrupted_redactions,
    }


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
        "def submit_checkout_order(sku: str, qty: int, token: str) -> dict:\n"
        "    record_metric('checkout', qty)\n"
        "    if qty <= 0:\n"
        "        raise ValueError('HTTP 502 invalid order quantity')\n"
        "    route = '/api/checkout'\n"
        "    return {'route': route, 'slot': reserve_inventory_slot(sku, qty)}\n",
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
        "def authenticate_bearer_request(header: str, secret: str) -> str:\n"
        "    return verify_signed_claim(header, secret)\n",
        encoding="utf-8",
    )
    (root / "src" / "auth" / "token_codec.py").write_text(
        "def verify_signed_claim(raw: str, secret: str) -> str:\n"
        "    if not raw.startswith('Bearer ') or not secret:\n"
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
        "export async function submitCheckoutPayload(sku: string, token: string) {\n"
        "  return fetch('/api/checkout', { method: 'POST', body: sku + token });\n"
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
            "F01_exact_sym",
            "exact",
            "calculate_prorated_tax",
            ("src/billing/invoice_tax.py",),
            ("calculate_prorated_tax",),
            explicit_symbols=("calculate_prorated_tax",),
        ),
        BenchCase(
            "F02_exact_typed_sig",
            "exact",
            "verify_signed_claim",
            ("src/auth/token_codec.py",),
            ("verify_signed_claim",),
            explicit_symbols=("verify_signed_claim",),
        ),
        BenchCase(
            "F03_diag_trace",
            "diag",
            "HTTP 502 SQLSTATE 23505 checkout failure",
            ("src/gateway/zzz_checkout.py", "src/orders/reservation.py"),
            ("submit_checkout_order", "reserve_inventory_slot"),
            stack='File "src/gateway/zzz_checkout.py", line 7, in submit_checkout_order',
        ),
        BenchCase(
            "F04_vague_bug",
            "vague",
            "prorated billing tax calculation off by factor of ten",
            ("src/billing/invoice_tax.py",),
            ("calculate_prorated_tax",),
        ),
        BenchCase(
            "F05_fullstack_path",
            "fullstack",
            "submitCheckoutPayload POST /api/checkout reservation failure",
            ("src/web/orderApi.ts", "src/gateway/zzz_checkout.py"),
            ("submitCheckoutPayload", "submit_checkout_order"),
        ),
        BenchCase(
            "F06_tiny_budget",
            "tiny_budget",
            "reserve_inventory_slot oversold unit",
            ("src/orders/reservation.py",),
            ("reserve_inventory_slot",),
            budget=200,
        ),
    ]


def _real_ontograph_cases() -> list[BenchCase]:
    return [
        BenchCase(
            "OG01_exact_sym",
            "exact",
            "resolve_budget_policy",
            ("src/ontograph/context_packing/budget.py",),
            ("resolve_budget_policy",),
            explicit_symbols=("resolve_budget_policy",),
        ),
        BenchCase(
            "OG02_diag_trace",
            "diag",
            "BudgetExceededError finalize_with_accounting max_bytes exceeded",
            ("src/ontograph/context_packing/budget.py",),
            ("finalize_with_accounting",),
        ),
        BenchCase(
            "OG03_vague_bug",
            "vague",
            "markdown code fence truncated unbalanced response spills over byte limit",
            ("src/ontograph/context_packing/markdown_renderer.py",),
            ("clamp_inline_markdown",),
        ),
        BenchCase(
            "OG04_cross_module",
            "cross_module",
            "cap_bug_markdown_doc record_packed_delivery session ledger mismatch",
            (
                "src/ontograph/mcp/handlers.py",
                "src/ontograph/context_packing/markdown_renderer.py",
                "src/ontograph/context_packing/delivery.py",
            ),
            ("handle_locate_bug", "cap_bug_markdown_doc"),
        ),
        BenchCase(
            "OG05_tiny_budget",
            "tiny_budget",
            "clip_lines_preserving_boundaries unicode truncation",
            ("src/ontograph/context_packing/excerpts.py",),
            ("clip_lines_preserving_boundaries",),
            budget=200,
        ),
    ]


def _real_website_ts_cases() -> list[BenchCase]:
    return [
        BenchCase(
            "WEB01_layout",
            "exact",
            "BaseLayout",
            ("src/layouts/BaseLayout.astro",),
        ),
        BenchCase(
            "WEB02_benchmark_page",
            "vague",
            "benchmark tables phase03 nDCG metrics display",
            ("src/pages/benchmarks.astro",),
        ),
        BenchCase(
            "WEB03_setup_page",
            "vague",
            "install manifest client config setup instructions",
            ("src/pages/setup.astro", "src/data/install_manifest.json"),
        ),
        BenchCase(
            "WEB04_tiny_budget",
            "tiny_budget",
            "tokens css glacier blue color palette variables",
            ("src/styles/tokens.css",),
            budget=200,
        ),
    ]


def _extract_ranked_paths_from_md(md: str) -> list[str]:
    paths: list[str] = []
    for m in re.finditer(r"##\s+#\d+\s+([^\s:]+):\d+-\d+", md):
        p = m.group(1)
        if p not in paths:
            paths.append(p)
    other_idx = md.find("## Other Ranked Files")
    if other_idx >= 0:
        seg = md[other_idx:].split("\n\n", 1)[0]
        for m in re.finditer(r"#\d+\s+([^\s,]+)", seg):
            p = m.group(1)
            if p not in paths:
                paths.append(p)
    return paths


def _run_worker(
    *,
    repo: Path,
    cache_dir: Path,
    cases: list[BenchCase],
    variant: str,
    run_concurrency: bool,
) -> dict[str, Any]:
    from ontograph.context_packing.budget import resolve_budget_policy
    from ontograph.mcp.config import MCPServerConfig
    from ontograph.mcp.handlers import handle_locate_bug
    from ontograph.mcp.lifecycle import MCPAppState
    from ontograph.mcp.schemas import LocateBugArgs

    cfg = MCPServerConfig(
        workspace=repo,
        cache_dir=cache_dir,
        auto_index=False,
        live_sync=False,
        output_mode="text",
        wire_format="markdown",
        tool_profile="compact",
        default_bug_mode="auto",
    )

    per_query: list[dict[str, Any]] = []
    cold_ms_all: list[float] = []
    warm_ms_all: list[float] = []
    cpu_ms_all: list[float] = []
    dl_overshoot_all: list[float] = []
    failure_cases: list[dict[str, Any]] = []

    st = MCPAppState(cfg)
    try:
        for idx, tc in enumerate(cases):
            args = LocateBugArgs(
                query=tc.query,
                paths=list(tc.explicit_paths),
                symbols=list(tc.explicit_symbols),
                stack=tc.stack,
                budget=tc.budget,
            )
            q_in_b = len(
                (tc.query + " ".join(tc.explicit_paths) + " ".join(tc.explicit_symbols) + tc.stack)
                .encode("utf-8")
            )
            pol = resolve_budget_policy(tc.budget)

            # Cold-in-process run
            t0 = time.perf_counter()
            c0 = time.process_time()
            r1 = handle_locate_bug(st, args, session_scope=f"{variant}_cold_{idx}")
            cold_ms = (time.perf_counter() - t0) * 1000.0
            cpu_ms = (time.process_time() - c0) * 1000.0
            md1 = r1.content[0].text if r1.content else ""

            # Warm run (fresh session -> determinism check!)
            t1 = time.perf_counter()
            r2 = handle_locate_bug(st, args, session_scope=f"{variant}_warm_{idx}")
            warm_ms = (time.perf_counter() - t1) * 1000.0
            md2 = r2.content[0].text if r2.content else ""

            # Repeat in SAME session -> duplicate evidence reduction check
            r_dup = handle_locate_bug(st, args, session_scope=f"{variant}_cold_{idx}")
            md_dup = r_dup.content[0].text if r_dup.content else ""

            norm1 = re.sub(r"exp_[A-Za-z0-9_-]+", "exp_H", md1)
            norm2 = re.sub(r"exp_[A-Za-z0-9_-]+", "exp_H", md2)
            deterministic = (
                hashlib.sha256(norm1.encode()).hexdigest()
                == hashlib.sha256(norm2.encode()).hexdigest()
            )

            out_b = len(md1.encode("utf-8"))
            dup_b = len(md_dup.encode("utf-8"))
            ranked_paths = _extract_ranked_paths_from_md(md1)
            prov = _verify_markdown_provenance(repo, md1)
            deliv_files = prov["delivered_files"]

            gold_set = set(tc.gold_paths)
            top1 = bool(ranked_paths and ranked_paths[0] in gold_set)
            top5 = any(p in gold_set for p in ranked_paths[:5])
            ndcg10 = round(_dcg_at_k(ranked_paths, gold_set, 10), 4)

            hit_deliv = sum(1 for p in deliv_files if p in gold_set)
            ev_prec = round(hit_deliv / len(deliv_files), 4) if deliv_files else 0.0
            ev_rec = round(
                sum(1 for g in gold_set if g in deliv_files) / max(1, len(gold_set)), 4
            )
            crit_sym_ret = (
                round(
                    sum(1 for s in tc.gold_symbols if s in md1) / len(tc.gold_symbols), 4
                )
                if tc.gold_symbols
                else ev_rec
            )

            # Raw native size of delivered/ranked top-3 files on disk (baseline context reference)
            raw_top_b = 0
            for rp in (deliv_files or ranked_paths)[:3]:
                fp = repo / rp
                if fp.is_file():
                    with contextlib.suppress(OSError):
                        raw_top_b += fp.stat().st_size

            # Strict 50 ms deadline check
            dl_s = 0.050
            td0 = time.perf_counter()
            handle_locate_bug(
                st,
                args,
                session_scope=f"{variant}_dl_{idx}",
                deadline_monotonic=time.monotonic() + dl_s,
            )
            dl_ms = (time.perf_counter() - td0) * 1000.0
            dl_over = max(0.0, dl_ms - 50.0)

            cold_ms_all.append(cold_ms)
            warm_ms_all.append(warm_ms)
            cpu_ms_all.append(cpu_ms)
            dl_overshoot_all.append(dl_over)

            budget_ok = out_b <= min(9_800, pol.max_bytes)
            fences_ok = _fences_balanced(md1)
            rec = {
                "cid": tc.cid,
                "category": tc.category,
                "budget": tc.budget,
                "input_bytes": q_in_b,
                "output_bytes": out_b,
                "est_input_tok_div3": _est_tokens_div3(q_in_b),
                "est_output_tok_div3": _est_tokens_div3(out_b),
                "est_output_tok_div4": _est_tokens_div4(out_b),
                "repeat_output_bytes": dup_b,
                "dup_reduction_pct": (
                    round((1.0 - dup_b / out_b) * 100.0, 2) if out_b > 0 else 0.0
                ),
                "raw_top_files_bytes": raw_top_b,
                "budget_compliant": budget_ok,
                "fences_balanced": fences_ok,
                "deterministic": deterministic,
                "top1": top1,
                "top5": top5,
                "ndcg10": ndcg10,
                "evidence_precision": ev_prec,
                "evidence_recall": ev_rec,
                "critical_evidence_retention": crit_sym_ret,
                "verified_lines": prov["verified_lines"],
                "mismatched_lines": prov["mismatched_lines"],
                "false_edit_ready": prov["false_edit_ready"],
                "corrupted_redactions": prov["corrupted_redactions"],
                "cold_ms": round(cold_ms, 3),
                "warm_ms": round(warm_ms, 3),
                "cpu_ms": round(cpu_ms, 3),
                "dl50_ms": round(dl_ms, 3),
                "dl50_overshoot_ms": round(dl_over, 3),
            }
            per_query.append(rec)
            if (
                not budget_ok
                or not fences_ok
                or not deterministic
                or prov["mismatched_lines"] > 0
                or prov["false_edit_ready"] > 0
                or prov["corrupted_redactions"] > 0
                or (not top5 and tc.category != "tiny_budget")
            ):
                failure_cases.append(
                    {
                        "cid": tc.cid,
                        "budget_ok": budget_ok,
                        "fences_ok": fences_ok,
                        "deterministic": deterministic,
                        "top5": top5,
                        "mismatched_lines": prov["mismatched_lines"],
                        "false_edit_ready": prov["false_edit_ready"],
                        "corrupted_redactions": prov["corrupted_redactions"],
                    }
                )

        conc_stats: dict[str, Any] = {}
        if run_concurrency and cases:
            for n_thr in (4, 8):
                t_c0 = time.perf_counter()
                errs = 0
                lat_c: list[float] = []

                def _call_one(k: int, _nt: int = n_thr) -> float:
                    nonlocal errs
                    c_i = cases[k % len(cases)]
                    ts = time.perf_counter()
                    try:
                        rr = handle_locate_bug(
                            st,
                            LocateBugArgs(
                                query=c_i.query,
                                paths=list(c_i.explicit_paths),
                                symbols=list(c_i.explicit_symbols),
                                stack=c_i.stack,
                                budget=c_i.budget,
                            ),
                            session_scope=f"{variant}_conc_{_nt}_{k}",
                        )
                        if rr.is_error:
                            errs += 1
                    except Exception:
                        errs += 1
                    return (time.perf_counter() - ts) * 1000.0

                with ThreadPoolExecutor(max_workers=n_thr) as ex:
                    lat_c = list(ex.map(_call_one, range(n_thr * 2)))
                conc_stats[f"threads_{n_thr}"] = {
                    "requests": len(lat_c),
                    "errors": errs,
                    "wall_ms": round((time.perf_counter() - t_c0) * 1000.0, 2),
                    "p50_ms": _pct(lat_c, 50),
                    "p95_ms": _pct(lat_c, 95),
                }
    finally:
        st.close()

    rss_mib = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)
    n = max(1, len(per_query))
    return {
        "variant": variant,
        "summary": {
            "queries": len(per_query),
            "avg_output_bytes": round(sum(r["output_bytes"] for r in per_query) / n, 1),
            "avg_est_output_tok_div3": round(
                sum(r["est_output_tok_div3"] for r in per_query) / n, 1
            ),
            "avg_est_output_tok_div4": round(
                sum(r["est_output_tok_div4"] for r in per_query) / n, 1
            ),
            "avg_repeat_bytes": round(sum(r["repeat_output_bytes"] for r in per_query) / n, 1),
            "avg_dup_reduction_pct": round(sum(r["dup_reduction_pct"] for r in per_query) / n, 2),
            "budget_compliant_rate": round(
                sum(1 for r in per_query if r["budget_compliant"]) / n, 4
            ),
            "fences_balanced_rate": round(
                sum(1 for r in per_query if r["fences_balanced"]) / n, 4
            ),
            "deterministic_rate": round(sum(1 for r in per_query if r["deterministic"]) / n, 4),
            "top1_acc": round(sum(1 for r in per_query if r["top1"]) / n, 4),
            "top5_acc": round(sum(1 for r in per_query if r["top5"]) / n, 4),
            "mean_ndcg10": round(sum(r["ndcg10"] for r in per_query) / n, 4),
            "evidence_precision": round(sum(r["evidence_precision"] for r in per_query) / n, 4),
            "evidence_recall": round(sum(r["evidence_recall"] for r in per_query) / n, 4),
            "critical_evidence_retention": round(
                sum(r["critical_evidence_retention"] for r in per_query) / n, 4
            ),
            "total_verified_lines": sum(r["verified_lines"] for r in per_query),
            "total_mismatched_lines": sum(r["mismatched_lines"] for r in per_query),
            "total_false_edit_ready": sum(r["false_edit_ready"] for r in per_query),
            "total_corrupted_redactions": sum(r["corrupted_redactions"] for r in per_query),
            "cold_p50_ms": _pct(cold_ms_all, 50),
            "warm_p50_ms": _pct(warm_ms_all, 50),
            "warm_p95_ms": _pct(warm_ms_all, 95),
            "warm_p99_ms": _pct(warm_ms_all, 99),
            "cpu_total_ms": round(sum(cpu_ms_all), 2),
            "dl50_max_overshoot_ms": round(max(dl_overshoot_all, default=0.0), 3),
            "peak_rss_mib": rss_mib,
        },
        "concurrency": conc_stats,
        "per_query": per_query,
        "failure_cases": failure_cases,
    }


def _invoke_subprocess_worker(
    *,
    src_path: Path,
    repo: Path,
    cache_dir: Path,
    cases: list[BenchCase],
    variant: str,
    run_concurrency: bool,
) -> dict[str, Any]:
    payload = {
        "repo": str(repo),
        "cache_dir": str(cache_dir),
        "cases": [asdict(c) for c in cases],
        "variant": variant,
        "run_concurrency": run_concurrency,
    }
    env = dict(os.environ)
    env["PYTHONPATH"] = str(src_path)
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--worker-json", json.dumps(payload)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    for ln in reversed(proc.stdout.splitlines()):
        if ln.startswith("RESULT_JSON:"):
            out: dict[str, Any] = json.loads(ln[len("RESULT_JSON:") :])
            return out
    raise RuntimeError(f"Worker missing RESULT_JSON: {proc.stdout[-400:]} {proc.stderr[-400:]}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker-json", default="")
    ap.add_argument(
        "--out",
        default=str(REPO_ROOT / "reports" / "phase08" / "phase_f_benchmarks.json"),
    )
    ap.add_argument("--baseline-ref", default="32b2eef")
    args = ap.parse_args()

    if args.worker_json:
        cfg = json.loads(args.worker_json)
        cases = [
            BenchCase(
                cid=c["cid"],
                category=c["category"],
                query=c["query"],
                gold_paths=tuple(c["gold_paths"]),
                gold_symbols=tuple(c.get("gold_symbols", ())),
                explicit_paths=tuple(c.get("explicit_paths", ())),
                explicit_symbols=tuple(c.get("explicit_symbols", ())),
                stack=c.get("stack", ""),
                budget=c.get("budget", "balanced"),
            )
            for c in cfg["cases"]
        ]
        res = _run_worker(
            repo=Path(cfg["repo"]),
            cache_dir=Path(cfg["cache_dir"]),
            cases=cases,
            variant=str(cfg["variant"]),
            run_concurrency=bool(cfg["run_concurrency"]),
        )
        print("RESULT_JSON:" + json.dumps(res, separators=(",", ":")))
        return 0

    from ontograph.config import IndexPolicy
    from ontograph.index.pipeline import SyncOptions, sync_workspace

    tmp_root = Path(tempfile.mkdtemp(prefix="ontograph_phase_f_bench_"))
    base_dir = tmp_root / "baseline_src"
    base_dir.mkdir(parents=True)
    tar_path = tmp_root / "baseline.tar"
    subprocess.run(
        ["git", "archive", "--format=tar", "-o", str(tar_path), args.baseline_ref],
        cwd=str(REPO_ROOT),
        check=True,
    )
    with tarfile.open(tar_path) as tf:
        tf.extractall(base_dir, filter="data")

    variants = [
        ("F0_phase_e_32b2eef", base_dir / "src"),
        ("F1_phase_f_compiler", REPO_ROOT / "src"),
    ]

    datasets: list[tuple[str, Path, list[BenchCase], bool]] = [
        ("real_ontograph", REPO_ROOT, _real_ontograph_cases(), True),
        ("real_website_ts", REPO_ROOT / "website", _real_website_ts_cases(), False),
    ]
    for label, n_files, do_conc in (
        ("synth_300", 300, False),
        ("synth_1k", 1_000, False),
        ("synth_10k", 10_000, True),
        ("synth_50k", 50_000, False),
    ):
        sroot = tmp_root / label
        sroot.mkdir(parents=True)
        scases = _build_synthetic_repo(sroot, n_files)
        datasets.append((label, sroot, scases, do_conc))

    report: dict[str, Any] = {
        "schema": "ontograph-phase-f-benchmark-v1",
        "baseline_ref": args.baseline_ref,
        "methodology": {
            "exact_tokenizer_installed": False,
            "token_accounting_note": (
                "No external BPE tokenizer package (e.g. tiktoken) is installed in the "
                "lightweight runtime environment; all token counts are explicit UTF-8 byte "
                "estimates (est_utf8_div3 = ceil(bytes/3), est_bpe_div4 = ceil(bytes/4)) "
                "reported alongside exact UTF-8 wire bytes."
            ),
            "larger_real_repo_note": (
                "No >=100K real repository exists locally on disk; real_ontograph, "
                "real_website_ts, and synthetic scales 300/1K/10K/50K are measured."
            ),
        },
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "sqlite_version": sqlite3.sqlite_version,
        },
        "datasets": {},
    }

    for ds_name, ds_root, ds_cases, do_conc in datasets:
        cdir = tmp_root / f"cache_{ds_name}"
        t_idx = time.perf_counter()
        idx_rep = sync_workspace(
            ds_root, SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False))
        )
        idx_s = round(time.perf_counter() - t_idx, 3)
        ds_entry: dict[str, Any] = {
            "indexed_files": idx_rep.indexed_files,
            "cold_index_s": idx_s,
            "variants": {},
        }
        for v_name, src_p in variants:
            gc.collect()
            ds_entry["variants"][v_name] = _invoke_subprocess_worker(
                src_path=src_p,
                repo=ds_root,
                cache_dir=cdir,
                cases=ds_cases,
                variant=v_name,
                run_concurrency=do_conc,
            )
        f0_s = ds_entry["variants"]["F0_phase_e_32b2eef"]["summary"]
        f1_s = ds_entry["variants"]["F1_phase_f_compiler"]["summary"]
        b0 = float(f0_s["avg_output_bytes"])
        b1 = float(f1_s["avg_output_bytes"])
        ds_entry["delta_f1_vs_f0"] = {
            "context_reduction_pct": round((1.0 - b1 / b0) * 100.0, 2) if b0 > 0 else 0.0,
            "budget_compliant_delta": round(
                f1_s["budget_compliant_rate"] - f0_s["budget_compliant_rate"], 4
            ),
            "corrupted_redactions_delta": (
                f1_s["total_corrupted_redactions"] - f0_s["total_corrupted_redactions"]
            ),
            "false_edit_ready_delta": (
                f1_s["total_false_edit_ready"] - f0_s["total_false_edit_ready"]
            ),
            "mismatched_lines_delta": (
                f1_s["total_mismatched_lines"] - f0_s["total_mismatched_lines"]
            ),
            "evidence_recall_delta": round(
                f1_s["evidence_recall"] - f0_s["evidence_recall"], 4
            ),
            "warm_p95_delta_ms": round(f1_s["warm_p95_ms"] - f0_s["warm_p95_ms"], 3),
        }
        report["datasets"][ds_name] = ds_entry
        d_pct = ds_entry["delta_f1_vs_f0"]["context_reduction_pct"]
        print(
            f"[{ds_name}] files={idx_rep.indexed_files} idx={idx_s}s | "
            f"F0 bytes={b0:.0f} budget_ok={f0_s['budget_compliant_rate']} "
            f"false_er={f0_s['total_false_edit_ready']} "
            f"corrupt={f0_s['total_corrupted_redactions']} | "
            f"F1 bytes={b1:.0f} ({d_pct:+.1f}%) "
            f"budget_ok={f1_s['budget_compliant_rate']} "
            f"false_er={f1_s['total_false_edit_ready']} "
            f"corrupt={f1_s['total_corrupted_redactions']} "
            f"p95={f1_s['warm_p95_ms']}ms",
            flush=True,
        )

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"WROTE {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
