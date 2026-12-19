"""Regression tests for v1.1 Semantic Correctness Repair (R1-R4 + incremental parity)."""

from __future__ import annotations

from pathlib import Path

from eval.equivalence import canonical_dump

from ontograph.config import IndexPolicy
from ontograph.graph.ontology import NodeKind, RelationFamily, ResolutionTier
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.snapshots import pin_snapshot


def _index(repo: Path, cache: Path) -> None:
    sync_workspace(
        repo,
        SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)),
    )


def _assert_inc_eq_fresh(repo: Path, c_inc: Path, c_fresh: Path) -> None:
    if c_fresh.exists():
        import shutil

        shutil.rmtree(c_fresh)
    _index(repo, c_fresh)
    with (
        pin_snapshot(repo, cache_dir=c_inc) as s_inc,
        pin_snapshot(repo, cache_dir=c_fresh) as s_fresh,
    ):
        assert canonical_dump(s_inc.conn, s_inc.graph) == canonical_dump(
            s_fresh.conn, s_fresh.graph
        )


def test_r1_express_inline_arrow_named_middleware_and_no_enclosing_fallback(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "r1_express"
    repo.mkdir()
    (repo / "routes.js").write_text(
        "const express = require('express');\n"
        "function authMw(req, res, next) { next(); }\n"
        "function auditMw(req, res, next) { next(); }\n"
        "function makeHandler() { return (req, res) => res.end(); }\n"
        "describe('suite', function () {\n"
        "  it('inline function expr', function (done) {\n"
        "    const app = express();\n"
        "    app.get('/fn', function (req, res) { res.end('fn'); });\n"
        "    done();\n"
        "  });\n"
        "  it('arrow + middleware array', function (done) {\n"
        "    const app = express();\n"
        "    app.post('/arr', [authMw, auditMw], (req, res) => { res.end('arr'); });\n"
        "    done();\n"
        "  });\n"
        "  it('named handler expr', function (done) {\n"
        "    const app = express();\n"
        "    app.put('/named', function handleUpdate(req, res) { res.end('upd'); });\n"
        "    done();\n"
        "  });\n"
        "  it('dynamic factory handler must not point to it()', function (done) {\n"
        "    const app = express();\n"
        "    app.delete('/dyn', makeHandler());\n"
        "    done();\n"
        "  });\n"
        "});\n",
        encoding="utf-8",
    )
    cdir = tmp_path / "cache"
    _index(repo, cdir)

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        handle_rows = snap.conn.execute(
            "SELECT ns.qualname, nd.symbol_key, nd.qualname, nd.line_start, e.subtype "
            "FROM edges e "
            "JOIN nodes ns ON ns.node_id = e.src_id "
            "JOIN nodes nd ON nd.node_id = e.dst_id "
            "WHERE e.family = ? AND e.trusted = 1",
            (int(RelationFamily.HTTP_LINK),),
        ).fetchall()

        by_route: dict[str, list[tuple[str, str, int, str]]] = {}
        for rq, dkey, dq, dline, sub in handle_rows:
            by_route.setdefault(str(rq), []).append((str(dkey), str(dq), int(dline), str(sub)))

        # /fn handler must be line 8 inline callback, NOT line 6 it() callback!
        fn_handles = [x for x in by_route.get("GET /fn", []) if x[3] == "handle"]
        assert len(fn_handles) == 1
        assert fn_handles[0][2] == 8, f"Expected inline handler on line 8, got {fn_handles}"

        # /arr has terminal arrow handler on line 13 + middleware authMw/auditMw
        arr_handles = [x for x in by_route.get("POST /arr", []) if x[3] == "handle"]
        assert len(arr_handles) == 1
        assert arr_handles[0][2] == 13, f"Expected arrow handler on line 13, got {arr_handles}"
        arr_mws = {x[1] for x in by_route.get("POST /arr", []) if x[3] == "middleware"}
        assert {"authMw", "auditMw"}.issubset(arr_mws), f"Missing middleware edges: {arr_mws}"

        # /named handler must be named symbol handleUpdate on line 18
        named_handles = [x for x in by_route.get("PUT /named", []) if x[3] == "handle"]
        assert len(named_handles) == 1
        assert "handleUpdate" in named_handles[0][1]
        assert named_handles[0][2] == 18

        # /dyn factory handler must NOT fall back to the enclosing it() callback (line 21)!
        dyn_handles = [x for x in by_route.get("DELETE /dyn", []) if x[3] == "handle"]
        assert dyn_handles == [], f"Unexpected enclosing fallback for /dyn: {dyn_handles}"


def test_r2_app_and_service_route_isolation_and_ambiguity(tmp_path: Path) -> None:
    repo = tmp_path / "r2_isolation"
    (repo / "exp_a").mkdir(parents=True)
    (repo / "exp_b").mkdir(parents=True)
    (repo / "py_a").mkdir(parents=True)
    (repo / "py_b").mkdir(parents=True)

    (repo / "exp_a" / "app.js").write_text(
        "const express = require('express');\n"
        "const app1 = express();\n"
        "const app2 = express();\n"
        "function handlerOne(req, res) { res.end('1'); }\n"
        "function handlerTwo(req, res) { res.end('2'); }\n"
        "app1.get('/health', handlerOne);\n"
        "app2.get('/health', handlerTwo);\n",
        encoding="utf-8",
    )
    (repo / "exp_b" / "app.js").write_text(
        "const express = require('express');\n"
        "const app = express();\n"
        "function handlerThree(req, res) { res.end('3'); }\n"
        "app.get('/health', handlerThree);\n",
        encoding="utf-8",
    )
    (repo / "py_a" / "main.py").write_text(
        "from fastapi import FastAPI\n"
        "app = FastAPI()\n"
        "@app.get('/items/{item_id}')\n"
        "def get_item_a(item_id: int):\n"
        "    return {'svc': 'a'}\n",
        encoding="utf-8",
    )
    (repo / "py_b" / "main.py").write_text(
        "from fastapi import FastAPI\n"
        "app = FastAPI()\n"
        "@app.get('/items/{item_id}')\n"
        "def get_item_b(item_id: int):\n"
        "    return {'svc': 'b'}\n",
        encoding="utf-8",
    )
    (repo / "client.ts").write_text(
        "export function fetchItem(id: string) {\n"
        "  return fetch(`/items/${id}`);\n"
        "}\n",
        encoding="utf-8",
    )

    cdir = tmp_path / "cache"
    _index(repo, cdir)

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        # Three distinct Express /health ROUTE nodes — zero cross-app/file collisions!
        health_edges = snap.conn.execute(
            "SELECT ns.symbol_key, ns.file_path, nd.qualname, nd.file_path "
            "FROM edges e "
            "JOIN nodes ns ON ns.node_id = e.src_id "
            "JOIN nodes nd ON nd.node_id = e.dst_id "
            "WHERE e.family = ? AND e.subtype = 'handle' AND ns.qualname = 'GET /health'",
            (int(RelationFamily.HTTP_LINK),),
        ).fetchall()
        assert len(health_edges) == 3
        health_route_keys = {str(r[0]) for r in health_edges}
        assert len(health_route_keys) == 3, f"Expected 3 distinct route keys, got {health_edges}"
        for _rk, rf, _hq, hf in health_edges:
            assert rf == hf, f"Cross-file Express route mix: {rf} -> {hf}"

        # Two distinct FastAPI /items/:param ROUTE nodes — zero cross-file collision!
        item_edges = snap.conn.execute(
            "SELECT ns.symbol_key, ns.file_path, nd.qualname, nd.file_path "
            "FROM edges e "
            "JOIN nodes ns ON ns.node_id = e.src_id "
            "JOIN nodes nd ON nd.node_id = e.dst_id "
            "WHERE e.family = ? AND e.subtype = 'handle' AND ns.qualname = 'GET /items/:param'",
            (int(RelationFamily.HTTP_LINK),),
        ).fetchall()
        assert len(item_edges) == 2
        assert len({str(r[0]) for r in item_edges}) == 2
        for _rk, rf, _hq, hf in item_edges:
            assert rf == hf, f"Cross-file FastAPI route mix: {rf} -> {hf}"

        # Client request matching two independent apps must be AMBIGUOUS (trusted=False)!
        req_ref = snap.conn.execute(
            "SELECT resolution_status FROM refs "
            "WHERE source_file = 'client.ts' AND kind = 'http_request'"
        ).fetchone()
        assert req_ref is not None
        assert str(req_ref[0]) == str(ResolutionTier.AMBIGUOUS)
        trusted_req = snap.conn.execute(
            "SELECT COUNT(*) FROM edges WHERE source_file = 'client.ts' "
            "AND family = ? AND trusted = 1",
            (int(RelationFamily.HTTP_LINK),),
        ).fetchone()[0]
        assert trusted_req == 0


def test_r3_http_client_vs_server_discrimination_and_url_normalization(tmp_path: Path) -> None:
    repo = tmp_path / "r3_http"
    (repo / "src" / "utils").mkdir(parents=True)
    (repo / "src" / "machines").mkdir(parents=True)
    (repo / "backend").mkdir(parents=True)

    (repo / "src" / "utils" / "asyncUtils.ts").write_text(
        "import axios from 'axios';\n"
        "const httpClient = axios.create({ withCredentials: true });\n"
        "httpClient.interceptors.request.use((cfg) => cfg);\n"
        "export { httpClient };\n",
        encoding="utf-8",
    )
    (repo / "src" / "utils" / "portUtils.ts").write_text(
        "export const backendPort = process.env.VITE_BACKEND_PORT;\n",
        encoding="utf-8",
    )
    (repo / "src" / "machines" / "txMachine.ts").write_text(
        "import { httpClient } from '../utils/asyncUtils';\n"
        "import { backendPort } from '../utils/portUtils';\n"
        "export async function fetchPublic(params: object) {\n"
        "  return httpClient.get(`http://localhost:${backendPort}/transactions/public`, {\n"
        "    params,\n"
        "  });\n"
        "}\n"
        "export async function callExternal() {\n"
        "  return fetch('https://external.example.com/transactions/public');\n"
        "}\n"
        "export function cacheLookup(store: Map<string, string>) {\n"
        "  return store.get('/transactions/public', 'fallback');\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "backend" / "tx-routes.ts").write_text(
        "import express from 'express';\n"
        "const router = express.Router();\n"
        "router.get('/public', (req, res) => {\n"
        "  return res.json({ items: [] });\n"
        "});\n"
        "export default router;\n",
        encoding="utf-8",
    )
    (repo / "backend" / "app.ts").write_text(
        "import express from 'express';\n"
        "import txRoutes from './tx-routes';\n"
        "const app = express();\n"
        "app.use('/transactions', txRoutes);\n",
        encoding="utf-8",
    )

    cdir = tmp_path / "cache"
    _index(repo, cdir)

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        # Must NOT create any bogus route inside src/machines/txMachine.ts or asyncUtils.ts!
        bad_routes = snap.conn.execute(
            "SELECT symbol_key, file_path, qualname FROM nodes "
            "WHERE kind = ? AND file_path LIKE 'src/%'",
            (int(NodeKind.ROUTE),),
        ).fetchall()
        assert bad_routes == [], f"Frontend HTTP client misclassified as ROUTE: {bad_routes}"

        # Must establish real client -> ROUTE -> backend handler bridge!
        tx_routes = snap.conn.execute(
            "SELECT symbol_key FROM nodes WHERE kind = ? AND qualname = 'GET /transactions/public'",
            (int(NodeKind.ROUTE),),
        ).fetchall()
        assert len(tx_routes) == 1
        rk = str(tx_routes[0][0])

        req_edge = snap.conn.execute(
            "SELECT COUNT(*) FROM edges e "
            "JOIN nodes ns ON ns.node_id = e.src_id "
            "JOIN nodes nd ON nd.node_id = e.dst_id "
            "WHERE e.family = ? AND e.subtype = 'request' AND e.trusted = 1 "
            "AND ns.qualname = 'fetchPublic' AND nd.symbol_key = ?",
            (int(RelationFamily.HTTP_LINK), rk),
        ).fetchone()[0]
        assert req_edge == 1

        handle_edge = snap.conn.execute(
            "SELECT nd.file_path, nd.line_start FROM edges e "
            "JOIN nodes ns ON ns.node_id = e.src_id "
            "JOIN nodes nd ON nd.node_id = e.dst_id "
            "WHERE e.family = ? AND e.subtype = 'handle' AND e.trusted = 1 "
            "AND ns.symbol_key = ?",
            (int(RelationFamily.HTTP_LINK), rk),
        ).fetchone()
        assert handle_edge is not None
        assert tuple(handle_edge) == ("backend/tx-routes.ts", 3)

        # External origin fetch MUST remain EXTERNAL, never matched to local route!
        ext_ref = snap.conn.execute(
            "SELECT resolution_status FROM refs "
            "WHERE source_file = 'src/machines/txMachine.ts' AND kind = 'http_request' "
            "AND raw_name LIKE '%external.example.com%'"
        ).fetchone()
        assert ext_ref is not None and str(ext_ref[0]) == str(ResolutionTier.EXTERNAL)


def test_r4_jsx_qualified_member_resolution_and_self_recursion(tmp_path: Path) -> None:
    repo = tmp_path / "r4_jsx"
    repo.mkdir()
    (repo / "icons.tsx").write_text(
        "export function Logo() { return <svg />; }\n",
        encoding="utf-8",
    )
    (repo / "compound.tsx").write_text(
        "export function Card({ children }: { children: any }) { return <div>{children}</div>; }\n"
        "export function Header() { return <header>H</header>; }\n"
        "Card.Header = Header;\n",
        encoding="utf-8",
    )
    (repo / "vercel.tsx").write_text(
        "import { Command } from 'cmdk';\n"
        "import * as Icons from './icons';\n"
        "import { Card } from './compound';\n"
        "function Item({ children }: { children: any }) {\n"
        "  return <Command.Item>{children}</Command.Item>;\n"
        "}\n"
        "function Widget() {\n"
        "  return <UnknownObj.Widget />;\n"
        "}\n"
        "export function Page() {\n"
        "  return (\n"
        "    <section>\n"
        "      <Icons.Logo />\n"
        "      <Card.Header />\n"
        "      <Item>hi</Item>\n"
        "      <Widget />\n"
        "    </section>\n"
        "  );\n"
        "}\n"
        "export function TreeNode({ depth }: { depth: number }) {\n"
        "  return depth > 0 ? <TreeNode depth={depth - 1} /> : null;\n"
        "}\n",
        encoding="utf-8",
    )

    cdir = tmp_path / "cache"
    _index(repo, cdir)

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        ui_pairs = {
            (str(r[0]), str(r[1]))
            for r in snap.conn.execute(
                "SELECT ns.symbol_key, nd.symbol_key FROM edges e "
                "JOIN nodes ns ON ns.node_id = e.src_id "
                "JOIN nodes nd ON nd.node_id = e.dst_id "
                "WHERE e.family = ? AND e.subtype = 'component_render'",
                (int(RelationFamily.UI_LINK),),
            ).fetchall()
        }

        # <Command.Item> inside local Item MUST NOT produce Item -> Item!
        assert (
            "sym:vercel.tsx:Item:component",
            "sym:vercel.tsx:Item:component",
        ) not in ui_pairs
        # <UnknownObj.Widget> inside local Widget MUST NOT produce Widget -> Widget!
        assert (
            "sym:vercel.tsx:Widget:component",
            "sym:vercel.tsx:Widget:component",
        ) not in ui_pairs
        # Positive: namespace import <Icons.Logo /> resolves cleanly
        assert (
            "sym:vercel.tsx:Page:component",
            "sym:icons.tsx:Logo:component",
        ) in ui_pairs
        # Positive: legitimate recursive <TreeNode /> preserved
        assert (
            "sym:vercel.tsx:TreeNode:component",
            "sym:vercel.tsx:TreeNode:component",
        ) in ui_pairs
        # Positive: compound component <Card.Header /> resolves cleanly
        assert (
            "sym:vercel.tsx:Page:component",
            "sym:compound.tsx:Header:component",
        ) in ui_pairs


def test_r5_incremental_route_and_client_mutations_equal_fresh(tmp_path: Path) -> None:
    repo = tmp_path / "r5_inc"
    repo.mkdir()
    (repo / "clientLib.ts").write_text(
        "import axios from 'axios';\n"
        "export const apiClient = axios.create({ baseURL: '/api' });\n",
        encoding="utf-8",
    )
    (repo / "consumer.ts").write_text(
        "import { apiClient } from './clientLib';\n"
        "export function getOrders() { return apiClient.get('/orders'); }\n",
        encoding="utf-8",
    )
    (repo / "ordersRouter.js").write_text(
        "const { Router } = require('express');\n"
        "const router = Router();\n"
        "router.get('/orders', (req, res) => res.json([]));\n"
        "module.exports = router;\n",
        encoding="utf-8",
    )
    (repo / "serverA.js").write_text(
        "const express = require('express');\n"
        "const orders = require('./ordersRouter');\n"
        "const app = express();\n"
        "app.use('/api', orders);\n",
        encoding="utf-8",
    )
    c_inc = tmp_path / "c_inc"
    c_fresh = tmp_path / "c_fresh"
    _index(repo, c_inc)
    _assert_inc_eq_fresh(repo, c_inc, c_fresh)

    # Change clientLib to stop being an axios instance -> old client bridge must disappear!
    (repo / "clientLib.ts").write_text(
        "export const apiClient = { get: (u: string) => u };\n",
        encoding="utf-8",
    )
    _index(repo, c_inc)
    _assert_inc_eq_fresh(repo, c_inc, c_fresh)
    with pin_snapshot(repo, cache_dir=c_inc) as snap:
        cnt = snap.conn.execute(
            "SELECT COUNT(*) FROM edges WHERE source_file = 'consumer.ts' AND family = ?",
            (int(RelationFamily.HTTP_LINK),),
        ).fetchone()[0]
        assert cnt == 0

    # Restore axios.create + move mount to serverB.js -> route ownership moves cleanly!
    (repo / "clientLib.ts").write_text(
        "import axios from 'axios';\n"
        "export const apiClient = axios.create({ baseURL: '/api' });\n",
        encoding="utf-8",
    )
    (repo / "serverA.js").unlink()
    (repo / "serverB.js").write_text(
        "const express = require('express');\n"
        "const orders = require('./ordersRouter');\n"
        "const app = express();\n"
        "app.use('/api', orders);\n",
        encoding="utf-8",
    )
    _index(repo, c_inc)
    _assert_inc_eq_fresh(repo, c_inc, c_fresh)


def test_r6_relative_parent_root_directory_import_resolution(tmp_path: Path) -> None:
    repo = tmp_path / "r6_rel_parent"
    (repo / "examples" / "demo").mkdir(parents=True)
    (repo / "sub").mkdir(parents=True)
    (repo / "package.json").write_text(
        '{"name": "express", "main": "index.js"}\n', encoding="utf-8"
    )
    (repo / "index.js").write_text(
        "module.exports = function () { return { get() {} }; };\n",
        encoding="utf-8",
    )
    (repo / "examples" / "demo" / "user.js").write_text(
        "exports.view = function view(req, res) { res.end('ok'); };\n",
        encoding="utf-8",
    )
    (repo / "examples" / "demo" / "index.js").write_text(
        "const express = require('../..');\n"
        "const user = require('./user');\n"
        "const app = express();\n"
        "app.get('/user/:id', user.view);\n",
        encoding="utf-8",
    )
    (repo / "sub" / "helper.js").write_text(
        "const rootMod = require('..');\n"
        "module.exports = rootMod;\n",
        encoding="utf-8",
    )

    cdir = tmp_path / "cache"
    _index(repo, cdir)

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        imp_targets = {
            (str(r[0]), str(r[1]), str(r[2]))
            for r in snap.conn.execute(
                "SELECT source_file, raw_name, resolution_status FROM refs "
                "WHERE kind = 'import' AND raw_name IN ('..', '../..')"
            ).fetchall()
        }
        assert (
            "examples/demo/index.js",
            "../..",
            str(ResolutionTier.IMPORT_BINDING),
        ) in imp_targets
        assert ("sub/helper.js", "..", str(ResolutionTier.IMPORT_BINDING)) in imp_targets

        handle = snap.conn.execute(
            "SELECT ns.qualname, nd.file_path, nd.qualname FROM edges e "
            "JOIN nodes ns ON ns.node_id = e.src_id "
            "JOIN nodes nd ON nd.node_id = e.dst_id "
            "WHERE e.family = ? AND e.subtype = 'handle' AND e.trusted = 1 "
            "AND ns.file_path = 'examples/demo/index.js'",
            (int(RelationFamily.HTTP_LINK),),
        ).fetchone()
        assert handle is not None
        assert tuple(handle) == ("GET /user/:param", "examples/demo/user.js", "view")

