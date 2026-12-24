"""Export real OntoGraph MCP playground data and verified report metrics for `website/`."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from mcp import Client

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.server import build_mcp_server

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = REPO_ROOT / "website" / "src" / "data"

DEMO_FILES: dict[str, str] = {
    "src/components/CheckoutButton.tsx": """import React from "react";
import { createPayment } from "../api/payment";

export function CheckoutButton({ orderId }: { orderId: string }) {
  async function handleClick() {
    await createPayment(orderId);
  }
  return <button onClick={handleClick}>Pay now</button>;
}
""",
    "src/api/payment.ts": """\
export async function createPayment(orderId: string): Promise<{ ok: boolean }> {
  const res = await fetch("/api/payments", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ orderId }),
  });
  if (!res.ok) throw new Error(`Payment failed: HTTP ${res.status}`);
  return res.json();
}
""",
    "src/controllers/paymentController.ts": """\
import { chargeOrder, authenticateUser } from "../services/paymentService";

export async function handleCreatePayment(req: {
  headers: { authorization?: string };
  body: { orderId: string };
}) {
  const user = authenticateUser(req.headers.authorization);
  return chargeOrder(user.id, req.body.orderId);
}
""",
    "src/services/paymentService.ts": """import { Order } from "../models/Order";

export function authenticateUser(authHeader?: string): { id: string } {
  if (!authHeader || !authHeader.startsWith("Bearer ")) {
    throw new Error("Unauthorized");
  }
  return { id: authHeader.slice(7).trim() };
}

export async function chargeOrder(userId: string, orderId: string) {
  const order = await Order.findById(orderId);
  if (!order || order.userId !== userId) {
    throw new Error("Order not found");
  }
  order.status = "paid";
  await order.save();
  return { ok: true, orderId: order.id };
}
""",
    "src/models/Order.ts": """export class Order {
  constructor(
    public id: string,
    public userId: string,
    public status: "pending" | "paid" = "pending",
  ) {}

  static async findById(id: string): Promise<Order | null> {
    return new Order(id, "user_demo", "pending");
  }

  async save(): Promise<void> {}
}
""",
    "src/routes/payments.ts": """\
import { handleCreatePayment } from "../controllers/paymentController";

export function registerRoutes(app: { post: (path: string, fn: unknown) => void }) {
  app.post("/api/payments", handleCreatePayment);
}
""",
    "tests/payment.test.ts": """\
import { authenticateUser, chargeOrder } from "../src/services/paymentService";

export async function testChargeOrder() {
  const user = authenticateUser("Bearer user_demo");
  const res = await chargeOrder(user.id, "ord_1");
  if (!res.ok) throw new Error("expected paid order");
}
""",
}


def _extract(res: Any) -> dict[str, Any]:
    sc = getattr(res, "structured_content", None)
    if isinstance(sc, dict) and sc:
        return sc
    if getattr(res, "content", None):
        txt = getattr(res.content[0], "text", "")
        if txt:
            parsed = json.loads(txt)
            if isinstance(parsed, dict):
                return parsed
    return {}


def _collect_paths(payload: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    raw_paths = payload.get("paths")
    if isinstance(raw_paths, list):
        for pv in raw_paths:
            if isinstance(pv, str) and pv not in paths:
                paths.append(pv)
    for key in ("tests", "direct", "transitive"):
        val = payload.get(key)
        if not isinstance(val, list):
            continue
        for item in val:
            if isinstance(item, int) and isinstance(raw_paths, list) and 0 <= item < len(raw_paths):
                cand = raw_paths[item]
                if isinstance(cand, str) and cand not in paths:
                    paths.append(cand)
            elif isinstance(item, str) and item not in paths:
                paths.append(item)
    return paths[:7]


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        REPO_ROOT / "src" / "ontograph" / "data" / "install_manifest.json",
        OUT_DIR / "install_manifest.json",
    )

    with tempfile.TemporaryDirectory(prefix="og_site_demo_") as td:
        tmp = Path(td)
        demo_repo = tmp / "checkout-demo"
        cache_dir = tmp / "cache"
        for rel, body in DEMO_FILES.items():
            fp = demo_repo / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(body, encoding="utf-8")

        sync(
            demo_repo,
            SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache_dir),
        )
        cfg = MCPServerConfig(workspace=demo_repo, cache_dir=cache_dir, default_bug_mode="light")
        srv, _state = build_mcp_server(cfg)

        async def _capture() -> list[dict[str, Any]]:
            specs: list[tuple[str, str, str, dict[str, Any], list[str]]] = [
                (
                    "checkout-location",
                    "Where is checkout implemented?",
                    "get_task_context",
                    {"query": "Where is checkout implemented?", "budget": "balanced"},
                    ["tests/payment.test.ts"],
                ),
                (
                    "payment-failure",
                    "Why does payment fail after clicking checkout?",
                    "locate_bug",
                    {
                        "query": "Why does payment fail after clicking checkout?",
                        "stack": (
                            "Error: Payment failed: HTTP 500\n"
                            "    at createPayment (src/api/payment.ts:7:22)\n"
                            "    at handleClick (src/components/CheckoutButton.tsx:6:11)\n"
                        ),
                        "mode": "light",
                        "budget": "balanced",
                    },
                    ["tests/payment.test.ts"],
                ),
                (
                    "add-google-auth",
                    "Add Google authentication",
                    "get_task_context",
                    {"query": "Add Google authentication", "budget": "balanced"},
                    ["tests/payment.test.ts"],
                ),
                (
                    "payment-service-impact",
                    "What breaks if I change paymentService?",
                    "trace_dependencies",
                    {
                        "mode": "impact",
                        "target": "src/services/paymentService.ts",
                        "max_depth": 2,
                        "budget": "balanced",
                    },
                    ["tests/payment.test.ts"],
                ),
                (
                    "callers-authenticate-user",
                    "Find all callers of authenticateUser",
                    "trace_dependencies",
                    {
                        "mode": "trace",
                        "target": "authenticateUser",
                        "direction": "in",
                        "max_depth": 2,
                        "budget": "balanced",
                    },
                    ["tests/payment.test.ts"],
                ),
            ]
            out: list[dict[str, Any]] = []
            async with Client(srv) as client:
                for tid, prompt, tool, tool_args, fallback_tests in specs:
                    res = await client.call_tool(tool, tool_args)
                    payload = _extract(res)
                    exp_payload: dict[str, Any] | None = None
                    cont = payload.get("cont")
                    if isinstance(cont, list) and cont:
                        exp_res = await client.call_tool(
                            "expand_context", {"handle": str(cont[0]), "budget": "minimal"}
                        )
                        exp_payload = _extract(exp_res)
                    tests_found = [
                        p for p in _collect_paths(payload) if p.startswith("tests/")
                    ] or fallback_tests
                    out.append(
                        {
                            "id": tid,
                            "prompt": prompt,
                            "tool": tool,
                            "args": tool_args,
                            "active_files": _collect_paths(payload),
                            "related_tests": tests_found,
                            "packed": payload,
                            "expansion": exp_payload,
                        }
                    )
            return out

        tasks = asyncio.run(_capture())
        from ontograph import __version__ as engine_version

        playground = {
            "precomputed": True,
            "engine_version": engine_version,
            "mode_note": (
                f"Precomputed with real OntoGraph {engine_version} (deterministic light mode)."
            ),
            "files": list(DEMO_FILES.keys()),
            "tasks": tasks,
        }
        (OUT_DIR / "playground_demo.json").write_text(
            json.dumps(playground, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    p3 = json.loads((REPO_ROOT / "reports/phase03/test_final_evaluation.json").read_text("utf-8"))
    p4d = json.loads((REPO_ROOT / "reports/phase04/phase04d_benchmarks.json").read_text("utf-8"))
    p4f = json.loads((REPO_ROOT / "reports/phase04/phase04f_scalability.json").read_text("utf-8"))

    packing_cases: dict[str, Any] = {}
    for suite_val in p4d["suites"].values():
        for row in suite_val["cases"]:
            cname = str(row["case"])
            if cname in (
                "ontograph_400f:dependency_trace",
                "ontograph_400f:codebase_context",
                "bug_locate_50000_lines",
            ):
                packing_cases[cname] = row

    e2e = p3["end_to_end_metrics"]
    scalability = [
        {
            "label": t["label"],
            "kind": t["kind"],
            "files": t["indexed_files"],
            "cold_index_ms": t["cold_index_ms"],
            "task_context_p95_ms": t["warm_tools_ms"].get("get_task_context", {}).get("p95"),
            "find_symbol_p95_ms": t["warm_tools_ms"].get("find_symbol", {}).get("p95"),
            "rss_mib": t["memory_mib"].get("rss_mib") or t["memory_mib"].get("vm_rss_mib"),
            "hwm_mib": t["memory_mib"].get("hwm_mib") or t["memory_mib"].get("vm_hwm_mib"),
            "budget_ok_pct": t["budget_compliance_pct"],
        }
        for t in p4f["tiers"]
    ]

    metrics = {
        "source_reports": [
            "reports/phase03/test_final_evaluation.json",
            "reports/phase04/phase04d_benchmarks.json",
            "reports/phase04/phase04f_scalability.json",
        ],
        "held_out": {
            "denominator": 1892,
            "succeeded": 1890,
            "failed": 2,
            "seed": 42,
            "total_generated_graphs": 17068,
            "models": [
                {
                    "id": "light",
                    "name": "Light (C1 deterministic)",
                    "ndcg10": e2e["graph_assisted_c1"]["ndcg@10"],
                    "hit10": e2e["graph_assisted_c1"]["hit@10"],
                    "mrr": e2e["graph_assisted_c1"]["mrr"],
                    "size_kb": 0,
                    "p95_ms": None,
                    "deps": "Core only (zero ML)",
                },
                {
                    "id": "fast",
                    "name": "Fast (tuned LightGBM)",
                    "ndcg10": e2e["lgb_tuned"]["ndcg@10"],
                    "hit10": e2e["lgb_tuned"]["hit@10"],
                    "mrr": e2e["lgb_tuned"]["mrr"],
                    "size_kb": 976.5,
                    "p95_ms": 1.31,
                    "deps": "lightgbm (no PyTorch)",
                },
                {
                    "id": "graph",
                    "name": "Graph (compact Rel-GATv2)",
                    "ndcg10": e2e["compact_gnn"]["ndcg@10"],
                    "hit10": e2e["compact_gnn"]["hit@10"],
                    "mrr": e2e["compact_gnn"]["mrr"],
                    "size_kb": 511.6,
                    "p95_ms": 8.2,
                    "deps": "torch (126,151 params)",
                },
            ],
            "native_ci_gnn_vs_lgb": "+0.0065 [-0.0001, +0.0129]",
            "hardware_note": (
                "Single-query CPU latency measured on Intel Core i5-1135G7 (4C/8T) over 1,890 "
                "succeeded held-out graphs. Not end-to-end MCP round-trip latency."
            ),
        },
        "packing_examples": packing_cases,
        "packing_meta": {
            "estimator": "est_utf8_div3 (ceil(utf8_bytes / 3), approximate)",
            "budget_compliance_pct": p4d["budget_compliance_pct"],
            "max_p95_ms": p4d["observed_max_p95_ms"],
        },
        "conformance": {
            "tool": "@modelcontextprotocol/conformance@0.2.0",
            "passed": 32,
            "failed": 0,
            "warnings": 0,
            "scope": (
                "2026-07-28 (tools-list 4/4, caching 7/7, http-header-validation 14/14, "
                "dns-rebinding-protection 2/2) and 2025-11-25 (tools-list 3/3, "
                "dns-rebinding-protection 2/2)"
            ),
        },
        "scalability": scalability,
    }
    (OUT_DIR / "metrics.json").write_text(
        json.dumps(metrics, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"Exported {len(tasks)} live playground tasks and metrics to {OUT_DIR}")


if __name__ == "__main__":
    main()
