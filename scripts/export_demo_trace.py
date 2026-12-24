from __future__ import annotations

import asyncio
import json
import tempfile
import time
from pathlib import Path
from typing import Any

from mcp import Client

from ontograph import __version__ as engine_version
from ontograph.api import (
    IndexPolicy,
    SyncOptions,
    export_graph_json,
    pin_snapshot,
    read_source,
    sync,
)
from ontograph.graph.ontology import NodeKind, RelationFamily
from ontograph.inputs.security import redact_production_text
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.server import build_mcp_server
from ontograph.retrieval.contracts import RetrievalProfile, RetrievalRequest
from ontograph.retrieval.service import RetrievalService

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_PATH = REPO_ROOT / "website" / "src" / "data" / "demo-trace.json"

SAMPLE_FILES: dict[str, str] = {
    "packages/web/package.json": '{\n  "name": "@demo/web",\n  "private": true\n}\n',
    "packages/api/package.json": '{\n  "name": "@demo/api",\n  "private": true\n}\n',
    "packages/core/package.json": '{\n  "name": "@demo/core",\n  "private": true\n}\n',
    "packages/tests/package.json": '{\n  "name": "@demo/tests",\n  "private": true\n}\n',
    "packages/web/src/CheckoutButton.tsx": """import React from "react";
import { submitPayment } from "./paymentClient";

export function CheckoutButton({ orderId, token }: { orderId: string; token: string }) {
  async function handleSubmit() {
    await submitPayment(orderId, token);
  }
  return <button onClick={handleSubmit}>Confirm payment</button>;
}
""",
    "packages/web/src/CartSummary.tsx": """import React from "react";
import { fetchOrderStatus } from "./paymentClient";

export function CartSummary({ orderId }: { orderId: string }) {
  async function refreshStatus() {
    await fetchOrderStatus(orderId);
  }
  return <button onClick={refreshStatus}>Refresh order</button>;
}
""",
    "packages/web/src/paymentClient.ts": (
        "export async function submitPayment("
        "orderId: string, token: string): Promise<{ ok: boolean }> {\n"
        """  const res = await fetch("/api/payments", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ orderId }),
  });
  if (!res.ok) {
    throw new Error(`Duplicate charge or HTTP ${res.status}`);
  }
  return res.json();
}

export async function fetchOrderStatus(orderId: string): Promise<{ status: string }> {
  const res = await fetch(`/api/orders/${orderId}`);
  if (!res.ok) {
    throw new Error(`Status lookup failed: ${res.status}`);
  }
  return res.json();
}
"""
    ),
    "packages/api/src/routes/payments.ts": """import express from "express";
import { handleCreatePayment, handleGetOrder } from "../controllers/paymentController";

export const paymentRouter = express.Router();

paymentRouter.post("/api/payments", handleCreatePayment);
paymentRouter.get("/api/orders/:id", handleGetOrder);
""",
    "packages/api/src/controllers/paymentController.ts": (
        'import { authenticateUser, chargeOrder, getOrderById } '
        'from "../../../core/src/services/paymentService";\n'
        """
export async function handleCreatePayment(req: {
  headers: { authorization?: string; "idempotency-key"?: string };
  body: { orderId: string };
}) {
  const user = authenticateUser(req.headers.authorization);
  const idemKey = req.headers["idempotency-key"] ?? req.body.orderId;
  return chargeOrder(user.id, req.body.orderId, idemKey);
}

export async function handleGetOrder(req: { params: { id: string } }) {
  return getOrderById(req.params.id);
}
"""
    ),
    "packages/core/src/services/baseGateway.ts": """export class BaseGateway {
  async authorize(amountCents: number): Promise<string> {
    return `auth_${amountCents}`;
  }

  async settle(orderId: string, amountCents: number): Promise<{ txId: string }> {
    const authId = await this.authorize(amountCents);
    return { txId: `${authId}_${orderId}` };
  }
}
""",
    "packages/core/src/services/stripeGateway.ts": """import { BaseGateway } from "./baseGateway";

declare const externalStripeSdk: {
  captureIntent: (orderId: string, amountCents: number) => Promise<{ txId: string }>;
};

export class StripeGateway extends BaseGateway {
  async settle(orderId: string, amountCents: number): Promise<{ txId: string }> {
    return externalStripeSdk.captureIntent(orderId, amountCents);
  }
}
""",
    "packages/core/src/services/idempotencyGuard.ts": """declare const prisma: {
  idempotency_keys: {
    upsert: (args: unknown) => Promise<{ key: string; locked: boolean }>;
    delete: (args: unknown) => Promise<void>;
  };
};

export async function acquirePaymentLock(idemKey: string): Promise<boolean> {
  const row = await prisma.idempotency_keys.upsert({
    where: { key: idemKey },
    create: { key: idemKey, locked: true },
    update: { locked: true },
  });
  return row.locked;
}

export async function releasePaymentLock(idemKey: string): Promise<void> {
  await prisma.idempotency_keys.delete({ where: { key: idemKey } });
}
""",
    "packages/core/src/services/paymentService.ts": (
        'import { acquirePaymentLock, releasePaymentLock } from "./idempotencyGuard";\n'
        """import { StripeGateway } from "./stripeGateway";

declare const prisma: {
  orders: {
    findUnique: (args: unknown) => Promise<{ """
        "id: string; userId: string; amountCents: number; status: string } | null>;\n"
        """    update: (args: unknown) => Promise<void>;
  };
  payment_ledger: {
    create: (args: unknown) => Promise<void>;
  };
};

const gateway = new StripeGateway();

export function authenticateUser(authHeader?: string): { id: string } {
  if (!authHeader || !authHeader.startsWith("Bearer ")) {
    throw new Error("Unauthorized");
  }
  return { id: authHeader.slice(7).trim() };
}

export async function chargeOrder(userId: string, orderId: string, idemKey: string) {
  const order = await prisma.orders.findUnique({ where: { id: orderId } });
  if (!order || order.userId !== userId) {
    throw new Error("Order not found");
  }
  const receipt = await gateway.settle(order.id, order.amountCents);
  await acquirePaymentLock(idemKey);
  await prisma.orders.update({ where: { id: order.id }, data: { status: "paid" } });
  await prisma.payment_ledger.create({ data: { orderId: order.id, txId: receipt.txId } });
  await releasePaymentLock(idemKey);
  return { ok: true, txId: receipt.txId };
}

export async function getOrderById(orderId: string) {
  return prisma.orders.findUnique({ where: { id: orderId } });
}
"""
    ),
    "packages/core/src/workers/receiptMailer.ts": """declare const prisma: {
  orders: {
    findUnique: (args: unknown) => Promise<{ id: string; status: string } | null>;
  };
};
declare const smtpTransport: {
  sendMail: (payload: { subject: string }) => Promise<void>;
};

export async function sendPaymentReceipt(orderId: string): Promise<void> {
  const order = await prisma.orders.findUnique({ where: { id: orderId } });
  if (!order || order.status !== "paid") return;
  await smtpTransport.sendMail({ subject: `Receipt for ${order.id}` });
}
""",
    "packages/tests/src/payment.test.ts": (
        'import { authenticateUser, chargeOrder } from "../../core/src/services/paymentService";\n'
        """import { acquirePaymentLock } from "../../core/src/services/idempotencyGuard";

export async function testDuplicateChargeGuard() {
  const user = authenticateUser("Bearer demo_tok");
  const locked = await acquirePaymentLock("idem_1");
  if (!locked) throw new Error("Lock expected");
  const result = await chargeOrder(user.id, "ord_4091", "idem_1");
  if (!result.ok) throw new Error("Expected settled order");
}
"""
    ),
}

SYMPTOM_QUERY = "Duplicate charge submitted when checkout retries after timeout"
SYMPTOM_STACK = (
    "Error: Duplicate charge or HTTP 500\n"
    "    at submitPayment (packages/web/src/paymentClient.ts:8:11)\n"
    "    at handleSubmit (packages/web/src/CheckoutButton.tsx:6:5)\n"
)


def _extract_mcp_payload(res: Any) -> tuple[dict[str, Any], str]:
    sc = getattr(res, "structured_content", None)
    txt = ""
    if getattr(res, "content", None):
        txt = str(getattr(res.content[0], "text", "") or "")
    if isinstance(sc, dict) and sc:
        return sc, txt
    if txt:
        try:
            parsed = json.loads(txt)
            if isinstance(parsed, dict):
                return parsed, txt
        except json.JSONDecodeError:
            pass
    return {}, txt


def _package_of_path(path: str | None) -> str:
    if not path:
        return "root"
    parts = Path(path).parts
    if len(parts) >= 2 and parts[0] == "packages":
        return f"packages/{parts[1]}"
    return "root"


def _classify_planes(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> tuple[dict[str, str], list[str]]:
    by_key = {str(n["symbol_key"]): n for n in nodes}
    interface_keys: set[str] = set()
    for e in edges:
        fam = int(e["family"])
        sk = str(e["src_key"])
        dk = str(e["dst_key"])
        if fam == int(RelationFamily.UI_LINK):
            if sk in by_key and int(by_key[sk]["kind"]) == int(NodeKind.SYMBOL):
                interface_keys.add(sk)
            if dk in by_key and int(by_key[dk]["kind"]) == int(NodeKind.SYMBOL):
                interface_keys.add(dk)
        elif fam == int(RelationFamily.HTTP_LINK) and (
            sk in by_key
            and dk in by_key
            and int(by_key[sk]["kind"]) == int(NodeKind.SYMBOL)
            and int(by_key[dk]["kind"]) == int(NodeKind.ROUTE)
        ):
            interface_keys.add(sk)

    planes: dict[str, str] = {}
    notes: list[str] = []
    for n in nodes:
        k = str(n["symbol_key"])
        kind = int(n["kind"])
        if kind == int(NodeKind.ROUTE):
            planes[k] = "Routes"
        elif kind == int(NodeKind.DATA_ENTITY):
            planes[k] = "Data"
        elif kind == int(NodeKind.SYMBOL):
            if k in interface_keys:
                planes[k] = "Interface"
            else:
                planes[k] = "Code"
        elif kind == int(NodeKind.UNRESOLVED):
            planes[k] = "Code"
        elif kind in (int(NodeKind.PACKAGE), int(NodeKind.FILE)):
            planes[k] = "Group"
        else:
            planes[k] = "Code"
            notes.append(f"{k}: unknown kind {kind}, placed in Code")
    return planes, notes


def main() -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="og_demo_trace_") as td:
        tmp = Path(td)
        demo_repo = tmp / "checkout-xray"
        cache_dir = tmp / "cache"
        for rel, body in SAMPLE_FILES.items():
            fp = demo_repo / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(body, encoding="utf-8")

        t0 = time.perf_counter()
        sync_rep = sync(
            demo_repo,
            SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache_dir),
        )
        sync_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        snap = pin_snapshot(demo_repo, cache_dir=cache_dir)
        try:
            dump = export_graph_json(snap)
            raw_nodes: list[dict[str, Any]] = dump["nodes"]
            raw_edges: list[dict[str, Any]] = [
                e for e in dump["edges"] if int(e["family"]) != int(RelationFamily.CO_CHANGE)
            ]
            raw_refs: list[dict[str, Any]] = dump["refs"]

            planes, plane_notes = _classify_planes(raw_nodes, raw_edges)

            excerpts_by_key: dict[str, dict[str, Any]] = {}
            for n in raw_nodes:
                fp = n.get("file_path")
                if not fp:
                    continue
                ls = max(1, int(n.get("line_start") or 1))
                le = max(ls, int(n.get("line_end") or ls))
                if int(n["kind"]) == int(NodeKind.FILE):
                    ls, le = 1, 80
                try:
                    sl = read_source(snap, str(fp), line_start=ls, line_end=le)
                    text = (
                        sl.text
                        if sl.text is not None
                        else sl.content_bytes.decode("utf-8", "replace")
                    )
                    redacted, _rc, _rules = redact_production_text(text)
                    excerpts_by_key[str(n["symbol_key"])] = {
                        "path": str(fp),
                        "line_start": ls,
                        "line_end": le,
                        "code": redacted.rstrip("\n"),
                    }
                except Exception:
                    continue

            file_plane_counts: dict[str, dict[str, int]] = {}
            for n in raw_nodes:
                fp = n.get("file_path")
                if not fp:
                    continue
                if int(n["kind"]) not in (
                    int(NodeKind.SYMBOL),
                    int(NodeKind.ROUTE),
                    int(NodeKind.DATA_ENTITY),
                ):
                    continue
                pl = planes.get(str(n["symbol_key"]), "Code")
                if pl in ("Interface", "Routes", "Code", "Data"):
                    bucket = file_plane_counts.setdefault(str(fp), {})
                    bucket[pl] = bucket.get(pl, 0) + 1

            def _dominant_file_plane(fp: str) -> str:
                counts = file_plane_counts.get(fp)
                if not counts:
                    return "Code"
                order = ("Routes", "Interface", "Data", "Code")
                best = max(counts.items(), key=lambda kv: (kv[1], -order.index(kv[0])))
                return best[0]

            out_nodes: list[dict[str, Any]] = []
            node_keys_present: set[str] = set()
            for n in raw_nodes:
                key = str(n["symbol_key"])
                node_keys_present.add(key)
                kind_enum = NodeKind(int(n["kind"]))
                fp = str(n["file_path"]) if n.get("file_path") else None
                plane = planes[key]
                if kind_enum == NodeKind.FILE and fp:
                    plane = _dominant_file_plane(fp)
                elif kind_enum == NodeKind.PACKAGE:
                    pkg_path = str(n.get("qualname") or "")
                    if "web" in pkg_path:
                        plane = "Interface"
                    elif "api" in pkg_path:
                        plane = "Routes"
                    else:
                        plane = "Code"
                label = str(n.get("short_name") or n.get("qualname") or key)
                if kind_enum == NodeKind.ROUTE and ":" in key:
                    parts = key.split(":")
                    if len(parts) >= 2 and parts[-2] in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                        label = f"{parts[-2]} {parts[-1]}"
                out_nodes.append(
                    {
                        "id": key,
                        "kind": kind_enum.name,
                        "subtype": str(n.get("subtype") or ""),
                        "qualname": str(n.get("qualname") or ""),
                        "label": label,
                        "file": fp,
                        "package": _package_of_path(fp),
                        "plane": plane,
                        "line_start": int(n.get("line_start") or 0),
                        "line_end": int(n.get("line_end") or 0),
                        "excerpt": excerpts_by_key.get(key),
                    }
                )

            out_edges: list[dict[str, Any]] = []
            for e in raw_edges:
                fam = RelationFamily(int(e["family"]))
                out_edges.append(
                    {
                        "id": str(e["edge_key"]),
                        "src": str(e["src_key"]),
                        "dst": str(e["dst_key"]),
                        "relation": fam.name,
                        "subtype": str(e.get("subtype") or ""),
                        "confidence": round(float(e["confidence"]), 3),
                        "tier": str(e.get("resolution_tier") or ""),
                        "trusted": bool(e.get("trusted", True)),
                        "source_file": str(e.get("source_file") or ""),
                    }
                )

            unres_seen: set[str] = set()
            for n in list(out_nodes):
                if n["kind"] == NodeKind.UNRESOLVED.name:
                    unres_seen.add(n["id"])
            for rf in raw_refs:
                if str(rf.get("resolution_status")) not in ("UNRESOLVED", "EXTERNAL"):
                    continue
                raw_name = str(rf.get("raw_name") or "").strip()
                owner_key = str(rf.get("owner_key") or "")
                if not raw_name or owner_key not in node_keys_present:
                    continue
                if raw_name not in (
                    "externalStripeSdk.captureIntent",
                    "smtpTransport.sendMail",
                    "gateway.settle",
                ):
                    continue
                ukey = f"unres:{raw_name}"
                if ukey not in unres_seen:
                    unres_seen.add(ukey)
                    owner_plane = planes.get(owner_key, "Code")
                    out_nodes.append(
                        {
                            "id": ukey,
                            "kind": NodeKind.UNRESOLVED.name,
                            "subtype": str(rf.get("resolution_status") or "UNRESOLVED").lower(),
                            "qualname": raw_name,
                            "label": raw_name,
                            "file": str(rf.get("source_file") or ""),
                            "package": _package_of_path(str(rf.get("source_file") or "")),
                            "plane": (
                                owner_plane
                                if owner_plane in ("Interface", "Routes", "Code", "Data")
                                else "Code"
                            ),
                            "line_start": 0,
                            "line_end": 0,
                            "excerpt": None,
                        }
                    )
                out_edges.append(
                    {
                        "id": f"unres_edge:{owner_key}->{ukey}",
                        "src": owner_key,
                        "dst": ukey,
                        "relation": "CALLS",
                        "subtype": "unresolved",
                        "confidence": 0.0,
                        "tier": str(rf.get("resolution_status") or "UNRESOLVED"),
                        "trusted": False,
                        "source_file": str(rf.get("source_file") or ""),
                    }
                )

            svc = RetrievalService()
            ret_resp, _ret_packed, _ret_feat = svc.retrieve(
                RetrievalRequest(
                    workspace_root=str(demo_repo),
                    cache_dir=str(cache_dir),
                    query_text=SYMPTOM_QUERY,
                    stack_text=SYMPTOM_STACK,
                    profile=RetrievalProfile.DEFAULT,
                    limit=12,
                )
            )

            lanes: dict[str, list[str]] = {
                "direct_anchors": [],
                "text_search": [],
                "graph": [],
                "recovery": [],
            }
            ranked_candidates: list[dict[str, Any]] = []
            pool = ret_resp.full_pool or ret_resp.results
            for idx, cand in enumerate(pool, start=1):
                channels = set(cand.channels)
                is_protected = cand.protection.value != "none"
                if (
                    ("exact" in channels or "diagnostic" in channels or is_protected)
                    and cand.path not in lanes["direct_anchors"]
                ):
                    lanes["direct_anchors"].append(cand.path)
                if "lexical" in channels and cand.path not in lanes["text_search"]:
                    lanes["text_search"].append(cand.path)
                if "graph" in channels and cand.path not in lanes["graph"]:
                    lanes["graph"].append(cand.path)
                if (
                    (
                        "recovery" in channels
                        or "prefix_recovery" in channels
                        or "lexical_recovery" in channels
                    )
                    and cand.path not in lanes["recovery"]
                ):
                    lanes["recovery"].append(cand.path)
                ranked_candidates.append(
                    {
                        "rank": idx,
                        "path": cand.path,
                        "score": round(float(cand.score), 4),
                        "lexical_score": round(float(cand.bm25_raw_score or 0.0), 4),
                        "graph_score": round(float(cand.graph_score or 0.0), 4),
                        "protected": is_protected,
                        "channels": list(cand.channels),
                        "reasons": [r.code for r in cand.reasons[:4]],
                    }
                )

            cfg_json = MCPServerConfig(
                workspace=demo_repo,
                cache_dir=cache_dir,
                default_bug_mode="auto",
                wire_format="json",
                tool_profile="compact",
            )
            srv_json, _st_json = build_mcp_server(cfg_json)
            cfg_md = MCPServerConfig(
                workspace=demo_repo,
                cache_dir=cache_dir,
                default_bug_mode="auto",
                wire_format="markdown",
                tool_profile="compact",
            )
            srv_md, _st_md = build_mcp_server(cfg_md)

            async def _run_mcp() -> tuple[dict[str, Any], str]:
                async with Client(srv_json) as c_json:
                    res_j = await c_json.call_tool(
                        "locate_bug",
                        {
                            "query": SYMPTOM_QUERY,
                            "stack": SYMPTOM_STACK,
                            "budget": "balanced",
                        },
                    )
                    j_payload, _ = _extract_mcp_payload(res_j)
                async with Client(srv_md) as c_md:
                    res_m = await c_md.call_tool(
                        "locate_bug",
                        {
                            "query": SYMPTOM_QUERY,
                            "stack": SYMPTOM_STACK,
                            "budget": "balanced",
                        },
                    )
                    _, md_text = _extract_mcp_payload(res_m)
                return j_payload, md_text

            mcp_json_packet, mcp_md_packet = asyncio.run(_run_mcp())

            raw_items = mcp_json_packet.get("items")
            mcp_items = raw_items if isinstance(raw_items, list) else []
            raw_paths = mcp_json_packet.get("paths")
            mcp_paths = raw_paths if isinstance(raw_paths, list) else []
            final_ranked_paths: list[dict[str, Any]] = []
            for item in mcp_items:
                p_idx = item.get("p")
                if isinstance(p_idx, int) and 0 <= p_idx < len(mcp_paths):
                    final_ranked_paths.append(
                        {
                            "rank": int(item.get("rk", len(final_ranked_paths) + 1)),
                            "path": str(mcp_paths[p_idx]),
                            "score": round(float(item.get("sc", 0.0)), 4),
                            "c1_rank": int(item.get("c1", 0) or 0),
                            "anchor": bool(item.get("anc", False)),
                            "channels": list(item.get("ch") or ()),
                        }
                    )

            bug_path_nodes: list[str] = []
            for target_label in (
                "CheckoutButton",
                "handleSubmit",
                "submitPayment",
                "POST /api/payments",
                "handleCreatePayment",
                "chargeOrder",
                "acquirePaymentLock",
                "orders",
                "payment_ledger",
            ):
                for nd in out_nodes:
                    if (
                        (nd["label"] == target_label or nd["qualname"].endswith(target_label))
                        and nd["id"] not in bug_path_nodes
                    ):
                        bug_path_nodes.append(nd["id"])
                        break

            redacted_md, _, _ = redact_production_text(mcp_md_packet)
            redacted_md = redacted_md.replace(str(demo_repo), "checkout-xray")

            trace = {
                "label": "Recorded run",
                "engine_version": engine_version,
                "snapshot_id": snap.snapshot_id,
                "generation": snap.generation,
                "sync_ms": sync_ms,
                "indexed_files": sync_rep.indexed_files,
                "disabled_relations": ["CO_CHANGE"],
                "plane_notes": plane_notes,
                "symptom": {
                    "query": SYMPTOM_QUERY,
                    "stack": SYMPTOM_STACK.strip(),
                },
                "graph": {
                    "nodes": out_nodes,
                    "edges": out_edges,
                },
                "retrieval": {
                    "ranker": str(mcp_json_packet.get("ranker") or ret_resp.policy_version),
                    "mode": str(mcp_json_packet.get("mode") or "auto"),
                    "lanes": lanes,
                    "candidates_c1": ranked_candidates,
                    "candidates_final": final_ranked_paths or ranked_candidates,
                    "bug_path_nodes": bug_path_nodes,
                },
                "delivery": {
                    "wire_bytes": len(redacted_md.encode("utf-8")),
                    "est_tokens": (len(redacted_md.encode("utf-8")) + 2) // 3,
                    "packet_markdown": redacted_md,
                    "packet_json_tok": mcp_json_packet.get("tok"),
                    "packet_paths": mcp_paths,
                },
            }

            raw_out = json.dumps(trace, indent=2, ensure_ascii=False) + "\n"
            if str(demo_repo) in raw_out or "/tmp/" in raw_out or "/home/" in raw_out:
                raise RuntimeError("Local absolute path leaked into demo-trace.json")

            OUT_PATH.write_text(raw_out, encoding="utf-8")
            print(
                json.dumps(
                    {
                        "out": str(OUT_PATH),
                        "nodes": len(out_nodes),
                        "edges": len(out_edges),
                        "kinds": {
                            k.name: sum(1 for n in out_nodes if n["kind"] == k.name)
                            for k in NodeKind
                        },
                        "relations": {
                            r.name: sum(1 for e in out_edges if e["relation"] == r.name)
                            for r in RelationFamily
                        },
                        "planes": {
                            p: sum(1 for n in out_nodes if n["plane"] == p)
                            for p in ("Interface", "Routes", "Code", "Data")
                        },
                        "ranker": trace["retrieval"]["ranker"],
                        "bug_path_count": len(bug_path_nodes),
                        "delivery_bytes": trace["delivery"]["wire_bytes"],
                        "plane_notes": plane_notes,
                    },
                    indent=2,
                )
            )
        finally:
            snap.close()


if __name__ == "__main__":
    main()
