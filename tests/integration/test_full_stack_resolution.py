"""Full-stack integration tests covering React/Express, React/FastAPI, Next.js & Data."""

from __future__ import annotations

import shutil
from pathlib import Path

from ontograph.extractors import parse
from ontograph.graph.models import GraphEdge, GraphNode
from ontograph.graph.ontology import NodeKind, RelationFamily
from ontograph.index.inventory import discover_inventory
from ontograph.resolve.calls import resolve_all_calls
from ontograph.resolve.data import resolve_data_access
from ontograph.resolve.imports import resolve_all_imports
from ontograph.resolve.receivers import build_inheritance_edges
from ontograph.resolve.routes import resolve_web_relationships
from ontograph.resolve.symbols import build_symbol_table


def _build_full_graph(repo: Path) -> tuple[dict[str, GraphNode], list[GraphEdge]]:
    inv = discover_inventory(repo)
    extractions = {}
    file_hashes = {}
    for entry in inv.entries:
        if entry.path in inv.contents:
            raw, obs = inv.contents[entry.path]
            file_hashes[entry.path] = obs.sha256
            extractions[entry.path] = parse(raw, entry.language or "text", entry.path)
    table = build_symbol_table(extractions, inv.contents, file_hashes, generation=1)
    imp_res = resolve_all_imports(table, inv.contents, file_hashes, generation=1)
    inh_edges, supers = build_inheritance_edges(table, imp_res, file_hashes, generation=1)
    call_res = resolve_all_calls(table, imp_res, supers, file_hashes, generation=1)
    web_res = resolve_web_relationships(table, imp_res, file_hashes, generation=1)
    data_res = resolve_data_access(table, file_hashes, generation=1)
    nodes = dict(table.nodes)
    nodes.update(imp_res.unresolved_nodes)
    nodes.update(call_res.unresolved_nodes)
    nodes.update(web_res.route_nodes)
    nodes.update(data_res.data_nodes)
    edges = (
        table.contains_edges
        + imp_res.edges
        + inh_edges
        + call_res.edges
        + web_res.edges
        + data_res.edges
    )
    return nodes, edges


def test_legacy_full_stack_web_fixture_end_to_end(tmp_path: Path) -> None:
    repo = shutil.copytree(Path(__file__).parents[1] / "fixtures/full_stack_web", tmp_path / "web")
    nodes, edges = _build_full_graph(repo)
    trusted_pairs = {
        (e.family, e.src_key, e.dst_key) for e in edges if e.trusted
    }

    # React App -> OrdersPanel -> sendOrder -> submitOrder -> POST -> save -> persist
    assert (
        RelationFamily.UI_LINK,
        "sym:web/src/app.tsx:App:component",
        "sym:web/src/features/orders/orders-panel.tsx:OrdersPanel:component",
    ) in trusted_pairs
    assert (
        RelationFamily.UI_LINK,
        "sym:web/src/features/orders/orders-panel.tsx:OrdersPanel:component",
        "sym:web/src/features/orders/orders-panel.tsx:OrdersPanel.sendOrder:function",
    ) in trusted_pairs
    assert (
        RelationFamily.CALLS,
        "sym:web/src/features/orders/orders-panel.tsx:OrdersPanel.sendOrder:function",
        "sym:web/src/features/orders/submit.ts:submitOrder:function",
    ) in trusted_pairs

    express_routes = [
        k for k, n in nodes.items()
        if n.kind == NodeKind.ROUTE and "POST /api/orders/:param" in n.qualname
    ]
    assert len(express_routes) == 1
    route_post = express_routes[0]
    assert (
        RelationFamily.HTTP_LINK,
        "sym:web/src/features/orders/submit.ts:submitOrder:function",
        route_post,
    ) in trusted_pairs
    assert (
        RelationFamily.HTTP_LINK,
        route_post,
        "sym:server/controllers/orders.js:save:function",
    ) in trusted_pairs
    assert (
        RelationFamily.CALLS,
        "sym:server/controllers/orders.js:save:function",
        "sym:server/services/orders.js:persist:function",
    ) in trusted_pairs

    # FastAPI PUT /api/archive/orders/:param & Next.js GET /api/stock/:param
    fastapi_routes = [
        k for k, n in nodes.items()
        if n.kind == NodeKind.ROUTE and "PUT /api/archive/orders/:param" in n.qualname
    ]
    assert len(fastapi_routes) == 1
    assert (
        RelationFamily.HTTP_LINK,
        "sym:web/src/features/orders/submit.ts:reviseOrder:function",
        fastapi_routes[0],
    ) in trusted_pairs
    assert (
        RelationFamily.HTTP_LINK,
        fastapi_routes[0],
        "sym:python_api/orders.py:revise:function",
    ) in trusted_pairs

    next_routes = [
        k for k, n in nodes.items()
        if n.kind == NodeKind.ROUTE and "GET /api/stock/:param" in n.qualname
    ]
    assert len(next_routes) == 1
    assert (
        RelationFamily.HTTP_LINK,
        "sym:web/src/features/orders/submit.ts:readStock:function",
        next_routes[0],
    ) in trusted_pairs


def test_http_method_mismatch_and_data_access_fixture(tmp_path: Path) -> None:
    (tmp_path / "client.ts").write_text(
        "export function removeOrder(id: string) {\n"
        "  return fetch(`/api/orders/${id}`, { method: 'DELETE' });\n"
        "}\n"
    )
    (tmp_path / "server.py").write_text(
        "from fastapi import FastAPI\n"
        "app = FastAPI()\n"
        "@app.get('/api/orders/{id}')\n"
        "def fetch_order(id: str):\n"
        "    return session.query(OrderModel).all()\n"
    )
    nodes, edges = _build_full_graph(tmp_path)
    # DELETE request must NOT bridge to GET route!
    http_req_edges = [
        e for e in edges if e.family == RelationFamily.HTTP_LINK and e.subtype == "request"
    ]
    assert http_req_edges == []
    assert any(
        e.family == RelationFamily.ACCESSES_DATA
        and e.dst_key == "data:sqlalchemy:model:ordermodel"
        for e in edges
    )
    assert "data:sqlalchemy:model:ordermodel" in nodes


def test_controlled_100plus_file_full_stack_with_zero_lexical_overlap(tmp_path: Path) -> None:
    """Controlled Fixture (100+ files): UI symptom differs lexically from backend DB entity."""
    # Create 105 distractor modules with duplicate validate/save names
    for i in range(55):
        mod_dir = tmp_path / "distractors"
        mod_dir.mkdir(exist_ok=True)
        (mod_dir / f"service_{i}.ts").write_text(
            f"export function validate(x: number) {{ return x + {i}; }}\n"
            f"export function save(id: string) {{ return id; }}\n"
        )
        (mod_dir / f"handler_{i}.py").write_text(
            f"def validate(x):\n    return x + {i}\n\n"
            f"def save(item):\n    return item\n"
        )

    # Zero-lexical-overlap scenario: UI says "CheckoutSpinner", backend uses "ledger_settlements"
    (tmp_path / "ui").mkdir()
    (tmp_path / "ui" / "CheckoutSpinner.tsx").write_text(
        "import { triggerFlow } from './apiClient';\n"
        "export function CheckoutSpinner() {\n"
        "  const onConfirm = () => triggerFlow('inv-9');\n"
        "  return <button onClick={() => triggerFlow('inv-9')}>Confirm</button>;\n"
        "}\n"
        "export function triggerConfirm() {\n"
        "  return triggerFlow('inv-9');\n"
        "}\n"
    )
    (tmp_path / "ui" / "apiClient.ts").write_text(
        "export function triggerFlow(id: string) {\n"
        "  return fetch(`/api/settlements/${id}`, { method: 'POST' });\n"
        "}\n"
    )
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "app.py").write_text(
        "from fastapi import FastAPI\n"
        "from .settlement_routes import router as settlement_router\n"
        "app = FastAPI()\n"
        "app.include_router(settlement_router, prefix='/api')\n"
    )
    (tmp_path / "backend" / "settlement_routes.py").write_text(
        "from fastapi import APIRouter\n"
        "from .ledger_repo import record_entry\n"
        "router = APIRouter()\n"
        "@router.post('/settlements/{item_id}')\n"
        "async def finalize_tx(item_id: str):\n"
        "    return record_entry(item_id)\n"
    )
    (tmp_path / "backend" / "ledger_repo.py").write_text(
        "def record_entry(item_id: str):\n"
        "    db.execute('INSERT INTO ledger_settlements VALUES (?)', item_id)\n"
        "    return True\n"
    )

    nodes, edges = _build_full_graph(tmp_path)
    file_nodes = [n for n in nodes.values() if n.kind == NodeKind.FILE]
    assert len(file_nodes) >= 115

    trusted = {(e.family, e.src_key, e.dst_key) for e in edges if e.trusted}
    route_key = next(
        k
        for k, n in nodes.items()
        if n.kind == NodeKind.ROUTE and "POST /api/settlements/:param" in n.qualname
    )
    assert (
        RelationFamily.CALLS,
        "sym:ui/CheckoutSpinner.tsx:triggerConfirm:function",
        "sym:ui/apiClient.ts:triggerFlow:function",
    ) in trusted
    assert (
        RelationFamily.HTTP_LINK,
        "sym:ui/apiClient.ts:triggerFlow:function",
        route_key,
    ) in trusted
    assert (
        RelationFamily.HTTP_LINK,
        route_key,
        "sym:backend/settlement_routes.py:finalize_tx:function",
    ) in trusted
    assert (
        RelationFamily.CALLS,
        "sym:backend/settlement_routes.py:finalize_tx:function",
        "sym:backend/ledger_repo.py:record_entry:function",
    ) in trusted
    assert (
        RelationFamily.ACCESSES_DATA,
        "sym:backend/ledger_repo.py:record_entry:function",
        "data:sql:table:ledger_settlements",
    ) in trusted

