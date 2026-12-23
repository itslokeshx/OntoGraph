#!/usr/bin/env python3
"""Independent 16-task, 8-category dev evaluation harness for Phase 5A retrieval/ranking.

All fixtures and queries are strictly independent synthetic development scenarios
covering 8 engineering task classes (zero held-out labels, zero Nexus/Aegis terms).
Compares: weighted_bm25, light_c1, lgb_tuned, compact_gnn, and auto (when ML installed).
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.inference import (
    InferenceConfig,
    InferenceEngine,
    build_inputs_from_retrieval,
)
from ontograph.inference.contracts import deterministic_rank_order
from ontograph.retrieval.contracts import RetrievalProfile, RetrievalRequest
from ontograph.retrieval.lexical import WEIGHTED_BM25_WEIGHTS, run_fts_bm25
from ontograph.retrieval.service import RetrievalService
from ontograph.snapshots import pin_snapshot

DEV_FILES: dict[str, str] = {
    "package.json": '{"name": "ledger-desk", "version": "1.0.0"}\n',
    "src/billing/invoiceCalc.ts": (
        "export interface InvoiceLine { qty: number; unitCents: number; taxable: boolean; }\n"
        "export function computeInvoiceTotal(lines: InvoiceLine[], taxRate: number): number {\n"
        "  let subtotal = 0;\n"
        "  for (const l of lines) {\n"
        "    subtotal += l.qty * l.unitCents;\n"
        "  }\n"
        "  const tax = Math.floor(subtotal * (taxRate / 1000));\n"
        "  return subtotal + tax;\n"
        "}\n"
    ),
    "src/billing/invoiceHandler.ts": (
        'import { computeInvoiceTotal, InvoiceLine } from "./invoiceCalc";\n'
        "export function finalizeInvoice(lines: InvoiceLine[], taxRate: number) {\n"
        "  const totalCents = computeInvoiceTotal(lines, taxRate);\n"
        '  return { totalCents, status: "FINAL" };\n'
        "}\n"
    ),
    "src/billing/billingUi.tsx": (
        'import { submitBillingDraft } from "../client/billingClient";\n'
        "export function BillingSummaryPanel() {\n"
        '  return submitBillingDraft({ accountId: "a1", promo_tag: "SPRING" });\n'
        "}\n"
    ),
    "src/client/billingClient.ts": (
        "export interface BillingDraft { accountId: string; promo_tag: string; }\n"
        "export async function submitBillingDraft(draft: BillingDraft) {\n"
        '  const res = await fetch("/api/billing/draft", {\n'
        '    method: "POST",\n'
        '    headers: { "Content-Type": "application/json" },\n'
        "    body: JSON.stringify(draft),\n"
        "  });\n"
        "  return res.json();\n"
        "}\n"
    ),
    "src/app/api/billing/draft/route.ts": (
        'import { finalizeInvoice } from "../../../billing/invoiceHandler";\n'
        "export async function POST(req: Request) {\n"
        "  const body = await req.json();\n"
        "  const promo = String(body.promoTag ?? '');\n"
        "  return Response.json({ ok: true, promo, inv: finalizeInvoice([], 8) });\n"
        "}\n"
    ),
    "src/wallet/balanceService.ts": (
        "const balances = new Map<string, number>();\n"
        "export async function debitWallet(accountId: string, amountCents: number) {\n"
        "  const cur = balances.get(accountId) ?? 0;\n"
        "  if (cur < amountCents) throw new Error('Insufficient funds');\n"
        "  await Promise.resolve();\n"
        "  balances.set(accountId, cur - amountCents);\n"
        "  return cur - amountCents;\n"
        "}\n"
    ),
    "src/wallet/transferController.ts": (
        'import { debitWallet } from "./balanceService";\n'
        "export async function executeTransfer(fromId: string, toId: string, amount: number) {\n"
        "  debitWallet(fromId, amount);\n"
        '  return { fromId, toId, state: "SENT" };\n'
        "}\n"
    ),
    "src/auth/tenantGuard.ts": (
        "export function assertTenantAccess(actorOrg: string, resourceOrg: string): boolean {\n"
        '  if (actorOrg === "admin") return true;\n'
        "  return actorOrg.toLowerCase() === resourceOrg.toLowerCase();\n"
        "}\n"
    ),
    "src/auth/tokenParser.py": (
        "def verify_bearer_claims(claims: dict[str, object]) -> bool:\n"
        "    exp = claims.get('exp')\n"
        "    if exp is None:\n"
        "        return True\n"
        "    return int(str(exp)) > 0\n"
    ),
    "src/reports/exportService.py": (
        "def build_csv_export(rows: list[dict[str, str]]) -> str:\n"
        "    header = rows[0].keys()\n"
        "    return ','.join(header)\n"
    ),
    "src/reports/reportEndpoint.py": (
        "from src.reports.exportService import build_csv_export\n"
        "def download_report(rows: list[dict[str, str]]) -> str:\n"
        "    return build_csv_export(rows)\n"
    ),
    "src/scheduler/quotaLimiter.py": (
        "class WindowQuota:\n"
        "    def __init__(self, limit: int) -> None:\n"
        "        self.limit = limit\n"
        "        self.used: dict[str, int] = {}\n"
        "    def consume(self, tenant: str, count: int) -> bool:\n"
        "        prev = self.used.get(tenant, 0)\n"
        "        if prev + count >= self.limit:\n"
        "            return False\n"
        "        self.used[tenant] = prev + count\n"
        "        return True\n"
    ),
    "src/search/filterEngine.py": (
        "def filter_records(records: list[dict[str, str]], prefix: str) -> list[dict[str, str]]:\n"
        "    return [r for r in records if r.get('title', '').startswith(prefix)]\n"
    ),
    "src/notifications/emailDispatcher.py": (
        "def send_digest(recipient: str, entries: list[str]) -> dict[str, object]:\n"
        "    body = '\\n'.join(entries)\n"
        "    return {'to': recipient, 'count': len(entries), 'body': body}\n"
    ),
    "src/notifications/webhookRetry.py": (
        "def retry_backoff_seconds(attempt: int) -> int:\n"
        "    if attempt <= 0:\n"
        "        return 1\n"
        "    return min(60, 2 ** attempt)\n"
    ),
    "src/client/webhookPanel.tsx": (
        'import { fetchWebhookStatus } from "./webhookClient";\n'
        "export function WebhookPanel() {\n"
        '  return fetchWebhookStatus("wh_1");\n'
        "}\n"
    ),
    "src/client/webhookClient.ts": (
        "export async function fetchWebhookStatus(hookId: string) {\n"
        "  const res = await fetch(`/api/webhooks/${hookId}`);\n"
        "  return res.json();\n"
        "}\n"
    ),
    "src/app/api/webhooks/route.ts": (
        "export async function GET() {\n"
        '  return Response.json({ status: "healthy", retries: 0 });\n'
        "}\n"
    ),
    "src/jobs/lockManager.py": (
        "class LeaseLock:\n"
        "    def __init__(self) -> None:\n"
        "        self.holders: dict[str, str] = {}\n"
        "    def acquire(self, key: str, worker: str) -> bool:\n"
        "        if key in self.holders:\n"
        "            return False\n"
        "        self.holders[key] = worker\n"
        "        return True\n"
    ),
    "src/audit/auditLogger.py": (
        "def record_event(events: list[dict[str, str]], kind: str, meta: dict[str, str]) -> None:\n"
        "    events.append({'kind': kind, **meta})\n"
    ),
    "logs/billing_runtime.log": (
        "INFO starting billing worker for draft invoices and accounts\n"
        "WARN requests of customers delayed during batch sync\n"
        "ERROR timeout waiting for database snapshot\n"
    ),
    "logs/transfer_runtime.log": (
        "INFO processing accounts and balances of tenants\n"
        "WARN repeated transfers from stale session cache\n"
    ),
    "tests/test_invoice_calc.py": (
        "from src.billing.invoiceCalc import computeInvoiceTotal\n"
        "def test_invoice(): pass\n"
    ),
    "tests/test_balance.py": (
        "def test_debit_wallet(): pass\n"
    ),
}

for _i in range(45):
    DEV_FILES[f"src/widgets/widget_{_i:02d}.ts"] = (
        f"export function renderWidget{_i}(account: string, status: string) {{\n"
        f"  return {{ id: {_i}, account, status, route: '/api/widgets/{_i}' }};\n"
        f"}}\n"
    )

DEV_TASKS: list[dict[str, Any]] = [
    {
        "id": "logic_1",
        "category": "silent_logic",
        "query": "Invoices calculate tax ten times smaller than expected for taxable lines.",
        "gold": ["src/billing/invoiceCalc.ts"],
    },
    {
        "id": "logic_2",
        "category": "silent_logic",
        "query": "Tenant quotas reject valid requests when usage equals the exact limit.",
        "gold": ["src/scheduler/quotaLimiter.py"],
    },
    {
        "id": "conc_1",
        "category": "concurrency",
        "query": "Accounts can be overdrawn during simultaneous wallet debit transfers.",
        "gold": ["src/wallet/balanceService.ts", "src/wallet/transferController.ts"],
    },
    {
        "id": "conc_2",
        "category": "concurrency",
        "query": "Two background workers acquire the same lease locks at the same time.",
        "gold": ["src/jobs/lockManager.py"],
    },
    {
        "id": "contract_1",
        "category": "api_contract_mismatch",
        "query": "Submitted promo tags are always empty inside the billing draft route handler.",
        "gold": ["src/client/billingClient.ts", "src/app/api/billing/draft/route.ts"],
    },
    {
        "id": "contract_2",
        "category": "api_contract_mismatch",
        "query": "Webhook status panel shows mismatched retry fields from the API endpoint.",
        "gold": ["src/client/webhookClient.ts", "src/app/api/webhooks/route.ts"],
    },
    {
        "id": "auth_1",
        "category": "authorization",
        "query": "Users from one tenant can access resources belonging to another organization.",
        "gold": ["src/auth/tenantGuard.ts"],
    },
    {
        "id": "auth_2",
        "category": "authorization",
        "query": "Expired bearer tokens without an expiration claim are still accepted.",
        "gold": ["src/auth/tokenParser.py"],
    },
    {
        "id": "exc_1",
        "category": "runtime_exception",
        "query": "Downloading CSV exports crashes with IndexError when rows are empty.",
        "gold": ["src/reports/exportService.py", "src/reports/reportEndpoint.py"],
    },
    {
        "id": "exc_2",
        "category": "runtime_exception",
        "query": "Webhook retry backoff raises errors for negative attempts.",
        "gold": ["src/notifications/webhookRetry.py"],
    },
    {
        "id": "beh_1",
        "category": "incorrect_behavior",
        "query": "Search filters miss matching titles because prefix matching is case sensitive.",
        "gold": ["src/search/filterEngine.py"],
    },
    {
        "id": "beh_2",
        "category": "incorrect_behavior",
        "query": "Email digests deliver empty lines when entries are duplicated.",
        "gold": ["src/notifications/emailDispatcher.py"],
    },
    {
        "id": "feat_1",
        "category": "feature_implementation",
        "query": "Add structured audit logging events when invoices are finalized.",
        "gold": ["src/audit/auditLogger.py", "src/billing/invoiceHandler.ts"],
    },
    {
        "id": "feat_2",
        "category": "feature_implementation",
        "query": "Support per-tenant quota reset endpoints with custom limits.",
        "gold": ["src/scheduler/quotaLimiter.py"],
    },
    {
        "id": "xstack_1",
        "category": "cross_stack_dependency",
        "query": "Trace changes from billing summary panel through draft client to invoice total.",
        "gold": [
            "src/billing/billingUi.tsx",
            "src/client/billingClient.ts",
            "src/app/api/billing/draft/route.ts",
        ],
    },
    {
        "id": "xstack_2",
        "category": "cross_stack_dependency",
        "query": "Update webhook status response schema across panel, client, and route.",
        "gold": [
            "src/client/webhookPanel.tsx",
            "src/client/webhookClient.ts",
            "src/app/api/webhooks/route.ts",
        ],
    },
]


def _ndcg_at_k(ranked_paths: list[str], gold: set[str], k: int = 10) -> float:
    if not gold:
        return 0.0
    dcg = 0.0
    for i, p in enumerate(ranked_paths[:k], start=1):
        if p in gold:
            dcg += 1.0 / math.log2(i + 1)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, min(k, len(gold)) + 1))
    return dcg / idcg if idcg > 0 else 0.0


def _score_list(ranked_paths: list[str], gold: list[str]) -> dict[str, Any]:
    gset = set(gold)
    ranks = [ranked_paths.index(g) + 1 for g in gold if g in ranked_paths]
    top10 = set(ranked_paths[:10])
    cov = len(gset & top10) / len(gset)
    return {
        "gold_ranks": {g: (ranked_paths.index(g) + 1 if g in ranked_paths else None) for g in gold},
        "in_pool": len(ranks),
        "gold_count": len(gold),
        "hit@1": float(any(r == 1 for r in ranks)),
        "hit@5": float(any(r <= 5 for r in ranks)),
        "hit@10": float(any(r <= 10 for r in ranks)),
        "recall@10": cov,
        "all_gold@10": float(cov == 1.0),
        "ndcg@10": _ndcg_at_k(ranked_paths, gset, 10),
    }


def _agg(rows: list[dict[str, Any]]) -> dict[str, float]:
    n = max(1, len(rows))
    return {
        "pool_recall": round(sum(r["in_pool"] / r["gold_count"] for r in rows) / n, 4),
        "hit@1": round(sum(r["hit@1"] for r in rows) / n, 4),
        "hit@5": round(sum(r["hit@5"] for r in rows) / n, 4),
        "hit@10": round(sum(r["hit@10"] for r in rows) / n, 4),
        "recall@10": round(sum(r["recall@10"] for r in rows) / n, 4),
        "all_gold@10": round(sum(r["all_gold@10"] for r in rows) / n, 4),
        "ndcg@10": round(sum(r["ndcg@10"] for r in rows) / n, 4),
        "multi_file_all_gold@10": round(
            sum(r["all_gold@10"] for r in rows if r["gold_count"] > 1)
            / max(1, sum(1 for r in rows if r["gold_count"] > 1)),
            4,
        ),
        "mean_retrieval_ms": round(sum(r["retrieval_ms"] for r in rows) / n, 3),
        "mean_rank_ms": round(sum(r["rank_ms"] for r in rows) / n, 3),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="ontograph_p5a_dev_"))
    try:
        repo = tmp / "ledger_desk"
        cache = tmp / "cache"
        for rel, body in DEV_FILES.items():
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body, encoding="utf-8")
        sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))

        svc = RetrievalService()
        eng = InferenceEngine(InferenceConfig())
        health = eng.health()
        systems = ["weighted_bm25", "light_c1"]
        if health["fast"].runtime_available and health["fast"].bundle_verified:
            systems.append("lgb_tuned")
        if health["graph"].runtime_available and health["graph"].bundle_verified:
            systems.append("compact_gnn")
        systems.append("auto")

        per_system: dict[str, list[dict[str, Any]]] = {s: [] for s in systems}
        with pin_snapshot(repo, cache_dir=cache) as snap:
            for task in DEV_TASKS:
                q = str(task["query"])
                gold = list(task["gold"])

                t0 = time.perf_counter()
                bm = run_fts_bm25(
                    snap,
                    q,
                    limit=64,
                    weights=WEIGHTED_BM25_WEIGHTS,
                    include_tests=False,
                    include_docs=False,
                )
                bm_ms = (time.perf_counter() - t0) * 1000.0
                bm_paths = [h.path for h in bm.hits]
                per_system["weighted_bm25"].append(
                    {
                        "id": task["id"],
                        "category": task["category"],
                        **_score_list(bm_paths, gold),
                        "retrieval_ms": round(bm_ms, 3),
                        "rank_ms": 0.0,
                    }
                )

                tr0 = time.perf_counter()
                req = RetrievalRequest(
                    workspace_root=str(repo),
                    cache_dir=str(cache),
                    query_text=q,
                    profile=RetrievalProfile.DEFAULT,
                    include_tests=False,
                    include_docs=False,
                    limit=20,
                    deadline_ms=10000.0,
                )
                resp, _pk, fb = svc.retrieve(
                    req,
                    emit_projection=True,
                    emit_features=True,
                    include_reverse_edges=True,
                    deterministic_offline=True,
                )
                ret_ms = (time.perf_counter() - tr0) * 1000.0
                assert fb is not None
                inputs = build_inputs_from_retrieval(query_id=resp.request_id, feature_bundle=fb)

                mode_map = {
                    "light_c1": "light",
                    "lgb_tuned": "fast",
                    "compact_gnn": "graph",
                    "auto": "auto",
                }
                for sname, mval in mode_map.items():
                    if sname not in per_system:
                        continue
                    rk0 = time.perf_counter()
                    sc, meta = eng.rank(inputs, mode=mval)
                    rk_ms = (time.perf_counter() - rk0) * 1000.0
                    order = deterministic_rank_order(sc)
                    ranked_p = [inputs.paths[i] for i in order.tolist()]
                    per_system[sname].append(
                        {
                            "id": task["id"],
                            "category": task["category"],
                            "actual_ranker": meta.actual_ranker,
                            **_score_list(ranked_p, gold),
                            "retrieval_ms": round(ret_ms, 3),
                            "rank_ms": round(rk_ms, 3),
                        }
                    )

        report = {
            "schema_version": "ontograph-phase05a-dev-eval-v1",
            "task_count": len(DEV_TASKS),
            "file_count": len(DEV_FILES),
            "systems": systems,
            "summary": {s: _agg(rows) for s, rows in per_system.items()},
            "per_task": per_system,
        }
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report["summary"], indent=2))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
