"""Unit tests for Tree-sitter Level A and Level B structural extractors."""

from __future__ import annotations

from ontograph.extractors import parse
from ontograph.extractors.web import (
    clean_jsonc,
    join_route_paths,
    nextjs_route_from_path,
    normalize_route,
)
from ontograph.index.inventory import ParseStatus


def test_tsx_extracts_components_hooks_handlers_classes_and_calls() -> None:
    code = b"""import React, { useState } from 'react';
import { submitOrder as saveOrder } from './orders';

export class Box extends Base {
  static create(id: string) { return new Box(); }
}

export function OrdersPanel({ onDone }: Props) {
  const [n, setN] = useState(0);
  const { inc } = useCounter();
  const handleSubmit = async (e: Event) => await saveOrder?.(e);
  return <OrderButton onClick={handleSubmit} />;
}
"""
    res = parse(code, "tsx", "web/OrdersPanel.tsx")
    assert res.parse_status == ParseStatus.PARSED
    by_q = {s.qualname: s for s in res.symbols}
    assert by_q["Box"].subtype == "class"
    assert by_q["Box"].superclasses == ("Base",)
    assert by_q["Box.create"].subtype == "method"
    assert by_q["Box.create"].is_static is True
    assert by_q["OrdersPanel"].subtype == "component"
    assert by_q["OrdersPanel"].destructuring_bindings["inc"] == ("useCounter()", "inc")
    assert any(u.fact_kind == "hook_call" and u.component_name == "useState" for u in res.ui_facts)
    assert any(
        u.fact_kind == "event_binding"
        and u.event_name == "onClick"
        and u.handler_expr == "handleSubmit"
        for u in res.ui_facts
    )
    assert any(
        u.fact_kind == "component_render" and u.component_name == "OrderButton"
        for u in res.ui_facts
    )
    assert any(c.raw_name == "saveOrder" and c.arity == 1 for c in res.calls)
    assert len(res.imports) == 2


def test_javascript_commonjs_express_and_top_level_calls() -> None:
    code = b"""const send = require('send');
const { a: renamed } = require('./mod');
const BASE = '/api';

module.exports = { run, helper: () => 1 };
exports.foo = function bar() { return send(1); };

boot();
app.use(BASE, ordersRouter);
router.post('/orders/:id', ctrl.save);
fetch(`${BASE}/orders/${id}`, { method: 'POST' });
axios.get('/api/items');
"""
    res = parse(code, "javascript", "server/main.js")
    assert res.parse_status == ParseStatus.PARSED
    assert any(i.is_require and i.module_specifier == "send" for i in res.imports)
    assert any(i.is_require and ("a", "renamed") in i.imported_names for i in res.imports)
    assert any(c.owner_qualname == "<module>" and c.raw_name == "boot" for c in res.calls)
    http_kinds = {(h.fact_kind, h.method, h.raw_path) for h in res.http_facts}
    assert ("router_mount", "USE", "/api") in http_kinds
    assert ("server_route", "POST", "/orders/:id") in http_kinds
    assert ("client_request", "POST", "/api/orders/${id}") in http_kinds
    assert ("client_request", "GET", "/api/items") in http_kinds


def test_python_extracts_classes_fastapi_routes_orm_and_env() -> None:
    code = b"""import os
from fastapi import APIRouter
from .svc import OrderService

router = APIRouter()

class BaseRepo:
    def load(self) -> None:
        pass

class OrderRepo(BaseRepo):
    @router.post("/orders/{order_id}")
    async def create_order(self, svc: OrderService) -> None:
        self.load()
        client: Client = Client()
        client.run()
        session.query(OrderModel).all()
        os.getenv("DB_URL")
"""
    res = parse(code, "python", "python_api/orders.py")
    assert res.parse_status == ParseStatus.PARSED
    by_q = {s.qualname: s for s in res.symbols}
    assert by_q["OrderRepo"].superclasses == ("BaseRepo",)
    co = by_q["OrderRepo.create_order"]
    assert co.subtype == "method"
    assert co.is_async is True
    assert co.param_types == {"svc": "OrderService"}
    assert co.local_var_types["client"] == "Client"
    assert any(
        h.fact_kind == "server_route" and h.raw_path == "/orders/{order_id}"
        for h in res.http_facts
    )
    data_keys = {(d.domain, d.entity_key) for d in res.data_facts}
    assert ("sqlalchemy", "model:ordermodel") in data_keys
    assert ("config", "env:DB_URL") in data_keys


def test_syntax_errors_produce_partial_without_crashing() -> None:
    broken = b"def good():\n    return 1\n\ndef broken(:\n    return ???\n"
    res = parse(broken, "python", "broken.py")
    assert res.parse_status == ParseStatus.PARTIAL
    assert res.has_syntax_errors is True
    assert len(res.error_spans) >= 1
    assert any(s.short_name == "good" for s in res.symbols)


def test_level_b_and_route_helpers() -> None:
    import json

    decoded = json.loads(
        clean_jsonc('{"url":"https://a/b/*", // line\n "baseUrl": "src", /* block */ "a": [1,],}')
    )
    assert decoded["url"] == "https://a/b/*"
    assert {
        normalize_route(p)
        for p in ("/api/orders/${id}", "/api/orders/:id", "/api/orders/{id}", "/api/orders/[id]")
    } == {"/api/orders/:param"}
    assert join_route_paths("/api", "/orders/:id") == "/api/orders/:param"
    assert nextjs_route_from_path("next/app/api/stock/[sku]/route.ts") == "/api/stock/:param"

    sql_res = parse(b"SELECT * FROM orders JOIN users ON orders.uid = users.id;", "sql", "q.sql")
    assert {d.entity_key for d in sql_res.data_facts} == {"table:orders", "table:users"}

    env_res = parse(b"DB_PASSWORD=supersecret_do_not_leak\nAPI_KEY=xyz\n", "config", ".env.example")
    assert {d.entity_key for d in env_res.data_facts} == {"env:DB_PASSWORD", "env:API_KEY"}
    assert "supersecret" not in env_res.identifiers_text
    assert "supersecret" not in env_res.literals_text
