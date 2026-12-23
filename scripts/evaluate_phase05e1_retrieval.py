#!/usr/bin/env python3
"""Reproducible Phase 5E.1 evaluation on independent polyglot dev fixtures + Titan replay."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import tempfile
import time
import tracemalloc
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ontograph.config import IndexPolicy  # noqa: E402
from ontograph.context_packing.budget import (  # noqa: E402
    estimate_tokens_conservative,
    resolve_budget_policy,
)
from ontograph.context_packing.packers import pack_bug_localization  # noqa: E402
from ontograph.index.pipeline import SyncOptions, sync_workspace  # noqa: E402
from ontograph.inference.config import InferenceConfig, RankingMode  # noqa: E402
from ontograph.inference.engine import InferenceEngine  # noqa: E402
from ontograph.inputs.contracts import DiagnosticInput  # noqa: E402
from ontograph.retrieval.contracts import RetrievalProfile, RetrievalRequest  # noqa: E402
from ontograph.retrieval.lexical import WEIGHTED_BM25_WEIGHTS, run_fts_bm25  # noqa: E402
from ontograph.retrieval.service import RetrievalService  # noqa: E402
from ontograph.snapshots import pin_snapshot  # noqa: E402

TITAN_WS = Path("/home/loki/Desktop/testing/ontograph_500k_suite/titan-polyglot")
TITAN_TARGET = "java/src/main/java/io/titan/TenantRouter.java"
TITAN_QUERIES: tuple[tuple[str, str], ...] = (
    (
        "titan_orig_vague",
        "Some requests are silently routed incorrectly even though the input appears valid.",
    ),
    (
        "titan_run2_vague",
        "requests silently routed incorrectly even though input appears valid "
        "routing misrouted wrong route",
    ),
    ("titan_precise", "TenantRouter resolveCluster regionHeader eu-west cluster-us"),
)

_FIXTURE_FILES: dict[str, str] = {
    "py/audit/marker.py": (
        "def attach_labels(item_id: str, labels: list[str] = []) -> dict[str, object]:\n"
        "    labels.append(f'item:{item_id}')\n"
        "    return {'item_id': item_id, 'labels': labels}\n"
    ),
    "py/billing/ledger.py": (
        "LEDGER: dict[str, dict[str, object]] = {}\n\n"
        "def record_payment(entry_id: str, amount_cents: int) -> None:\n"
        "    if not entry_id or amount_cents <= 0:\n"
        "        raise ValueError('Invalid payment entry')\n"
        "    LEDGER[entry_id] = {'paid': True, 'amount_cents': amount_cents}\n"
    ),
    "py/billing/webhook.py": (
        "from py.billing.ledger import record_payment\n\n"
        "def ingest_settlement(payload: dict[str, object]) -> dict[str, object]:\n"
        "    data = payload.get('data', {})\n"
        "    entry_id = data.get('entry_id') if isinstance(data, dict) else None\n"
        "    try:\n"
        "        record_payment(str(entry_id or ''), int(data['amount_cents']))\n"
        "    except Exception:\n"
        "        pass\n"
        "    return {'status': 'ok', 'entry_id': entry_id}\n"
    ),
    "java/src/main/java/com/acme/TierSelector.java": (
        "package com.acme;\n\n"
        "public class TierSelector {\n"
        "    public String selectPlan(String planHeader) {\n"
        '        if (planHeader == "enterprise") {\n'
        '            return "tier-enterprise";\n'
        "        }\n"
        '        return "tier-standard";\n'
        "    }\n"
        "}\n"
    ),
    "ts/billing/discountCalc.ts": (
        "export interface PromoRule {\n"
        "  code: string;\n"
        "  percentOff: number;\n"
        "  minSubtotalCents: number;\n"
        "}\n\n"
        "export function computePromoDiscount(\n"
        "  subtotalCents: number,\n"
        "  rule: PromoRule | null,\n"
        "): number {\n"
        "  if (!rule || subtotalCents <= rule.minSubtotalCents) {\n"
        "    return 0;\n"
        "  }\n"
        "  const savings = (subtotalCents / 100) * (rule.percentOff / 100);\n"
        "  return Math.floor(savings);\n"
        "}\n"
    ),
    "ts/billing/ledgerClient.ts": (
        "export interface LedgerEntry {\n"
        "  orderId: string;\n"
        "  totalCents: number;\n"
        "}\n\n"
        "export function persistLedgerEntry(entry: LedgerEntry): string {\n"
        "  return `ledger:${entry.orderId}:${entry.totalCents}`;\n"
        "}\n"
    ),
    "ts/api/checkoutHandler.ts": (
        "import { computePromoDiscount, PromoRule } from '../billing/discountCalc';\n"
        "import { persistLedgerEntry } from '../billing/ledgerClient';\n\n"
        "export function checkoutHandler(\n"
        "  orderId: string,\n"
        "  subtotalCents: number,\n"
        "  rule: PromoRule | null,\n"
        ") {\n"
        "  const discountCents = computePromoDiscount(subtotalCents, rule);\n"
        "  const totalCents = Math.max(0, subtotalCents - discountCents);\n"
        "  const receipt = persistLedgerEntry({ orderId, totalCents });\n"
        "  return { orderId, discountCents, totalCents, receipt };\n"
        "}\n"
    ),
    "ts/web/voucherClient.ts": (
        "export async function submitVoucher(cartId: string, voucherCode: string) {\n"
        "  const res = await fetch('/api/voucher', {\n"
        "    method: 'POST',\n"
        "    headers: { 'Content-Type': 'application/json' },\n"
        "    body: JSON.stringify({ cartId, voucherCode }),\n"
        "  });\n"
        "  return res.json();\n"
        "}\n"
    ),
    "ts/api/voucherEndpoint.ts": (
        "import { computePromoDiscount } from '../billing/discountCalc';\n\n"
        "export async function POST(body: Record<string, unknown>) {\n"
        "  const code = typeof body.voucher_code === 'string' ? body.voucher_code : '';\n"
        "  const rule = code ? { code, percentOff: 15, minSubtotalCents: 5000 } : null;\n"
        "  const discount = computePromoDiscount(10000, rule);\n"
        "  return { ok: true, discount };\n"
        "}\n"
    ),
    "go/pkg/limiter/bucket.go": (
        "package limiter\n\n"
        "type TokenLedger struct {\n"
        "    quotas map[string]int\n"
        "}\n\n"
        "func (l *TokenLedger) Take(account string, n int) bool {\n"
        "    cur := l.quotas[account]\n"
        "    if cur < n {\n"
        "        return false\n"
        "    }\n"
        "    l.quotas[account] = cur - n\n"
        "    return true\n"
        "}\n"
    ),
    "rust/src/packet_parser.rs": (
        "pub fn parse_packet_size(raw_len: usize, meta_opt: Option<&str>) -> (u16, String) {\n"
        "    let meta = meta_opt.unwrap().to_string();\n"
        "    let compact = raw_len as u16;\n"
        "    (compact, meta)\n"
        "}\n"
    ),
    "cpp/src/circular_queue.cpp": (
        "#include <vector>\n#include <cstdint>\n\n"
        "class CircularQueue {\npublic:\n"
        "    explicit CircularQueue(size_t cap) : buf_(cap, 0) {}\n"
        "    int32_t fetchSigned(int32_t offset) const {\n"
        "        return buf_.at(static_cast<size_t>(offset));\n"
        "    }\nprivate:\n"
        "    std::vector<int32_t> buf_;\n};\n"
    ),
    "php/app/Security/TokenMatcher.php": (
        "<?php\nnamespace App\\Security;\n\n"
        "class TokenMatcher {\n"
        "    public function verifyDigest(string $expected, string $provided): bool {\n"
        "        return $expected == $provided;\n"
        "    }\n}\n"
    ),
}


def build_independent_workspace(root: Path, distractors_per_lang: int = 40) -> None:
    for rel, body in _FIXTURE_FILES.items():
        fp = root / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(body, encoding="utf-8")

    # Add polyglot distractors so retrieval is non-trivial without encoding answers in names.
    for i in range(distractors_per_lang):
        _write(
            root / f"py/misc/helper_{i:03d}.py",
            f"def helper_{i}(x: int) -> int:\n    return x + {i}\n",
        )
        _write(
            root / f"java/src/main/java/com/acme/misc/Worker{i:03d}.java",
            f"package com.acme.misc;\n"
            f"public class Worker{i:03d} {{ public int run(int v) {{ return v + {i}; }} }}\n",
        )
        _write(
            root / f"ts/misc/util_{i:03d}.ts",
            f"export function transformUtil{i}(n: number): number {{ return n * 2 + {i}; }}\n",
        )
        _write(
            root / f"go/pkg/misc/job_{i:03d}.go",
            f"package misc\nfunc RunJob{i}(v int) int {{ return v + {i} }}\n",
        )
        _write(
            root / f"rust/src/misc/node_{i:03d}.rs",
            f"pub fn compute_node_{i}(v: i32) -> i32 {{ v + {i} }}\n",
        )
        _write(
            root / f"cpp/src/misc/unit_{i:03d}.cpp",
            f"int unitCalc{i}(int x) {{ return x + {i}; }}\n",
        )
        _write(
            root / f"php/app/Misc/Adapter{i:03d}.php",
            f"<?php\nnamespace App\\Misc;\n"
            f"class Adapter{i:03d} {{\n"
            f"  public function exec(int $x): int {{ return $x + {i}; }}\n"
            f"}}\n",
        )


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _dcg_at_10(ranked_paths: list[str], gold: set[str]) -> float:
    dcg = 0.0
    for idx, p in enumerate(ranked_paths[:10], start=1):
        if p in gold:
            dcg += 1.0 / math.log2(idx + 1.0)
    idcg = sum(1.0 / math.log2(i + 1.0) for i in range(1, min(len(gold), 10) + 1))
    return (dcg / idcg) if idcg > 0 else 0.0


def _pctl(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return round(s[idx], 3)


def evaluate_suite(
    ws: Path,
    cache_dir: Path,
    tasks_path: Path,
    *,
    mode: str,
) -> dict[str, Any]:
    raw_tasks = json.loads(tasks_path.read_text(encoding="utf-8"))["tasks"]
    pol = resolve_budget_policy("balanced")
    rows: list[dict[str, Any]] = []
    latencies: list[float] = []
    bytes_list: list[int] = []
    tokens_list: list[int] = []

    tracemalloc.start()
    svc = RetrievalService()
    eng = (
        InferenceEngine(InferenceConfig(default_mode=RankingMode(mode)))
        if mode in ("light", "fast", "graph", "auto")
        else None
    )

    for task in raw_tasks:
        gold = set(task["gold_files"])
        for q in task["queries"]:
            qtext = str(q["text"])
            t0 = time.perf_counter()
            if mode == "weighted_bm25":
                snap = pin_snapshot(ws, cache_dir=cache_dir)
                try:
                    out = run_fts_bm25(snap, qtext, limit=256, weights=WEIGHTED_BM25_WEIGHTS)
                    ranked_paths = [h.path for h in out.hits]
                    pool_n = len(ranked_paths)
                    resp_b = 0
                    resp_t = 0
                    status = "OK" if ranked_paths else "NO_MATCH"
                    ranker = "weighted_bm25"
                    degraded: list[str] = []
                finally:
                    snap.close()
            elif mode == "c1":
                resp, packed, _ = svc.retrieve(
                    RetrievalRequest(
                        workspace_root=str(ws),
                        cache_dir=str(cache_dir),
                        query_text=qtext,
                        profile=RetrievalProfile.DEFAULT,
                        limit=20,
                    )
                )
                ranked_paths = [c.path for c in resp.results]
                pool_n = resp.counts.unique_total
                raw_b = json.dumps(packed, separators=(",", ":")).encode("utf-8")
                resp_b = len(raw_b)
                resp_t = estimate_tokens_conservative(raw_b)
                status = resp.status.value
                ranker = "c1_service"
                degraded = list(resp.degraded_reasons)
            else:
                assert eng is not None
                loc = eng.locate_input(
                    ws,
                    DiagnosticInput(query=qtext, limit=20),
                    mode=RankingMode(mode),
                    cache_dir=cache_dir,
                )
                ranked_paths = [c.path for c in loc.candidates]
                pool_n = loc.total_pool_size
                _, raw_bytes, _ = pack_bug_localization(loc, pol)
                resp_b = len(raw_bytes)
                resp_t = estimate_tokens_conservative(raw_bytes)
                status = loc.retrieval_status
                ranker = loc.ranking.actual_ranker
                degraded = [loc.ranking.fallback_reason] if loc.ranking.fallback_reason else []
            ms = (time.perf_counter() - t0) * 1000.0
            latencies.append(ms)
            bytes_list.append(resp_b)
            tokens_list.append(resp_t)

            first_rank = next((i + 1 for i, p in enumerate(ranked_paths) if p in gold), None)
            all_in_pool = gold.issubset(set(ranked_paths))
            all_in_top10 = gold.issubset(set(ranked_paths[:10]))
            rows.append(
                {
                    "task_id": task["id"],
                    "category": task["category"],
                    "query_kind": q["kind"],
                    "query": qtext,
                    "gold_files": sorted(gold),
                    "status": status,
                    "ranker": ranker,
                    "pool_size": pool_n,
                    "first_gold_rank": first_rank,
                    "any_in_pool": first_rank is not None,
                    "all_in_pool": all_in_pool,
                    "all_in_top10": all_in_top10,
                    "hit1": first_rank == 1,
                    "hit5": first_rank is not None and first_rank <= 5,
                    "hit10": first_rank is not None and first_rank <= 10,
                    "rr": round((1.0 / first_rank) if first_rank else 0.0, 4),
                    "ndcg10": round(_dcg_at_10(ranked_paths, gold), 4),
                    "latency_ms": round(ms, 2),
                    "response_bytes": resp_b,
                    "est_tokens": resp_t,
                    "top3": ranked_paths[:3],
                    "degraded": degraded,
                }
            )
    _cur, peak_b = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    n = len(rows)
    return {
        "mode": mode,
        "query_count": n,
        "candidate_recall_any": round(sum(1 for r in rows if r["any_in_pool"]) / n, 4),
        "multifile_pool_coverage": round(sum(1 for r in rows if r["all_in_pool"]) / n, 4),
        "multifile_top10_coverage": round(sum(1 for r in rows if r["all_in_top10"]) / n, 4),
        "zero_candidate_rate": round(sum(1 for r in rows if r["pool_size"] == 0) / n, 4),
        "no_match_rate": round(sum(1 for r in rows if r["status"] == "NO_MATCH") / n, 4),
        "hit_at_1": round(sum(1 for r in rows if r["hit1"]) / n, 4),
        "hit_at_5": round(sum(1 for r in rows if r["hit5"]) / n, 4),
        "hit_at_10": round(sum(1 for r in rows if r["hit10"]) / n, 4),
        "mrr": round(float(statistics.mean(r["rr"] for r in rows)), 4),
        "ndcg_at_10": round(float(statistics.mean(r["ndcg10"] for r in rows)), 4),
        "latency_p50_ms": _pctl(latencies, 50),
        "latency_p95_ms": _pctl(latencies, 95),
        "mean_response_bytes": round(float(statistics.mean(bytes_list)), 1),
        "mean_est_tokens": round(float(statistics.mean(tokens_list)), 1),
        "peak_py_alloc_mib": round(peak_b / (1024 * 1024), 2),
        "rows": rows,
    }


def evaluate_titan_replay() -> list[dict[str, Any]]:
    if not TITAN_WS.is_dir():
        return []
    out: list[dict[str, Any]] = []
    eng = InferenceEngine(InferenceConfig(default_mode=RankingMode.AUTO))
    for qid, qtext in TITAN_QUERIES:
        for mode in (RankingMode.LIGHT, RankingMode.FAST, RankingMode.GRAPH):
            t0 = time.perf_counter()
            res = eng.locate_input(TITAN_WS, DiagnosticInput(query=qtext, limit=10), mode=mode)
            ms = (time.perf_counter() - t0) * 1000.0
            tr = next((c.rank for c in res.candidates if c.path == TITAN_TARGET), None)
            out.append(
                {
                    "query_id": qid,
                    "mode": mode.value,
                    "actual_ranker": res.ranking.actual_ranker,
                    "status": res.retrieval_status,
                    "pool_size": res.total_pool_size,
                    "tenant_router_rank": tr,
                    "ranking_ms": round(res.ranking.ranking_ms, 3),
                    "total_ms": round(ms, 2),
                    "top5": [c.path for c in res.candidates[:5]],
                    "degraded": res.ranking.fallback_reason,
                }
            )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--tasks-file", type=Path, default=REPO_ROOT / "eval" / "phase05e1_dev_tasks.json"
    )
    parser.add_argument("--modes", default="weighted_bm25,c1,light,fast,graph")
    parser.add_argument("--distractors-per-lang", type=int, default=40)
    parser.add_argument("--skip-titan", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    with tempfile.TemporaryDirectory(prefix="og_p5e1_ws_") as ws_tmp, tempfile.TemporaryDirectory(
        prefix="og_p5e1_cache_"
    ) as cache_tmp:
        ws = Path(ws_tmp)
        cdir = Path(cache_tmp)
        build_independent_workspace(ws, distractors_per_lang=args.distractors_per_lang)
        t_idx = time.perf_counter()
        sync_workspace(ws, options=SyncOptions(policy=IndexPolicy(), cache_dir=cdir))
        idx_ms = (time.perf_counter() - t_idx) * 1000.0

        dev_results = {
            m: evaluate_suite(ws, cdir, args.tasks_file, mode=m) for m in modes
        }

    titan_results = [] if args.skip_titan else evaluate_titan_replay()
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "tasks_file": str(args.tasks_file),
        "distractors_per_lang": args.distractors_per_lang,
        "fixture_index_ms": round(idx_ms, 2),
        "independent_dev_eval": dev_results,
        "titan_replay_diagnostic_only": titan_results,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    for m, d in dev_results.items():
        print(
            f"DEV[{m:13s}] recall={d['candidate_recall_any']:.3f} "
            f"zero={d['zero_candidate_rate']:.3f} "
            f"h@1={d['hit_at_1']:.3f} h@5={d['hit_at_5']:.3f} h@10={d['hit_at_10']:.3f} "
            f"mrr={d['mrr']:.3f} ndcg10={d['ndcg_at_10']:.3f} "
            f"mf10={d['multifile_top10_coverage']:.3f} "
            f"p50={d['latency_p50_ms']:.2f}ms p95={d['latency_p95_ms']:.2f}ms"
        )
    if titan_results:
        for t in titan_results:
            print(
                f"TITAN[{t['query_id']:17s}|{t['mode']:5s}] st={t['status']:8s} "
                f"pool={t['pool_size']:3d} tr_rank={t['tenant_router_rank']} "
                f"rk_ms={t['ranking_ms']:.2f} tot_ms={t['total_ms']:.2f}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
