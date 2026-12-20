"""Regression tests for OntoGraph v1.1.1 generalization correctness repairs."""

from __future__ import annotations

import shutil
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
        shutil.rmtree(c_fresh)
    _index(repo, c_fresh)
    with (
        pin_snapshot(repo, cache_dir=c_inc) as s_inc,
        pin_snapshot(repo, cache_dir=c_fresh) as s_fresh,
    ):
        assert canonical_dump(s_inc.conn, s_inc.graph) == canonical_dump(
            s_fresh.conn, s_fresh.graph
        )


def test_v111_framework_provenance_fastapi_flask_and_unknown(tmp_path: Path) -> None:
    repo = tmp_path / "fw_prov"
    (repo / "fa_svc").mkdir(parents=True)
    (repo / "fl_svc").mkdir(parents=True)
    (repo / "other").mkdir(parents=True)

    (repo / "fa_svc" / "router.py").write_text(
        "from fastapi import APIRouter as R\n"
        "rt = R()\n"
        "@rt.get('/orders/{order_id}')\n"
        "async def get_order(order_id: int):\n"
        "    return {'id': order_id}\n",
        encoding="utf-8",
    )
    (repo / "fa_svc" / "main.py").write_text(
        "import fastapi as fa\n"
        "from fa_svc.router import rt\n"
        "app = fa.FastAPI()\n"
        "app.include_router(rt, prefix='/v1')\n",
        encoding="utf-8",
    )
    (repo / "fl_svc" / "bp.py").write_text(
        "from flask import Blueprint as BP\n"
        "admin = BP('admin', __name__, url_prefix='/admin')\n"
        "@admin.get('/items/<int:item_id>')\n"
        "def get_item(item_id: int):\n"
        "    return {'id': item_id}\n",
        encoding="utf-8",
    )
    (repo / "fl_svc" / "app.py").write_text(
        "from flask import Flask\n"
        "from fl_svc.bp import admin\n"
        "web = Flask(__name__)\n"
        "web.register_blueprint(admin, url_prefix='/api')\n"
        "@web.route('/submit', methods=['POST', 'PUT'])\n"
        "def submit_form():\n"
        "    return 'ok'\n",
        encoding="utf-8",
    )
    (repo / "fl_svc" / "typed_ext.py").write_text(
        "import flask\n"
        "def attach(app: flask.Flask):\n"
        "    @app.get('/ping')\n"
        "    def ping():\n"
        "        return 'pong'\n",
        encoding="utf-8",
    )
    (repo / "other" / "custom.py").write_text(
        "from custom_framework import FastAPI\n"
        "fake = FastAPI()\n"
        "@fake.get('/not-fastapi')\n"
        "def fake_handler():\n"
        "    return 1\n"
        "def unverified_fixture(app):\n"
        "    @app.get('/mystery')\n"
        "    def mystery():\n"
        "        return 2\n",
        encoding="utf-8",
    )

    cdir = tmp_path / "cache"
    _index(repo, cdir)

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        handle_rows = snap.conn.execute(
            "SELECT ns.qualname, ns.subtype, nd.qualname, e.provenance, ns.file_path "
            "FROM edges e "
            "JOIN nodes ns ON ns.node_id = e.src_id "
            "JOIN nodes nd ON nd.node_id = e.dst_id "
            "WHERE e.family = ? AND e.subtype = 'handle' AND e.trusted = 1",
            (int(RelationFamily.HTTP_LINK),),
        ).fetchall()
        found = {(str(r[0]), str(r[1]), str(r[2]), str(r[3]), str(r[4])) for r in handle_rows}

        # Verified FastAPI with alias & include_router prefix
        assert (
            "GET /v1/orders/:param",
            "fastapi",
            "get_order",
            "fastapi_route",
            "fa_svc/router.py",
        ) in found

        # Verified Flask Blueprint with nested url_prefix + converter normalization
        assert (
            "GET /api/admin/items/:param",
            "flask",
            "get_item",
            "flask_route",
            "fl_svc/bp.py",
        ) in found

        # Verified Flask @app.route(methods=['POST', 'PUT'])
        assert (
            "POST /submit",
            "flask",
            "submit_form",
            "flask_route",
            "fl_svc/app.py",
        ) in found
        assert (
            "PUT /submit",
            "flask",
            "submit_form",
            "flask_route",
            "fl_svc/app.py",
        ) in found

        # Verified typed Flask parameter fixture
        assert (
            "GET /ping",
            "flask",
            "attach.ping",
            "flask_route",
            "fl_svc/typed_ext.py",
        ) in found

        # Neither custom_framework.FastAPI nor untyped `app` may become fastapi_route!
        bad_routes = snap.conn.execute(
            "SELECT file_path, qualname, subtype FROM nodes "
            "WHERE kind = ? AND file_path = 'other/custom.py'",
            (int(NodeKind.ROUTE),),
        ).fetchall()
        assert bad_routes == [], f"Unverified decorators misclassified as routes: {bad_routes}"

        unres_routes = snap.conn.execute(
            "SELECT raw_name, provenance FROM refs "
            "WHERE source_file = 'other/custom.py' AND kind = 'http_route' "
            "AND resolution_status = ?",
            (str(ResolutionTier.UNRESOLVED),),
        ).fetchall()
        assert len(unres_routes) == 2
        assert all(str(r[1]) == "unverified_route_framework" for r in unres_routes)


def test_v111_python_import_stdlib_shadowing_and_roots(tmp_path: Path) -> None:
    repo = tmp_path / "py_imports"
    (repo / "src" / "myutil" / "json").mkdir(parents=True)
    (repo / "svc_a").mkdir(parents=True)
    (repo / "svc_b").mkdir(parents=True)
    (repo / "services" / "billing" / "src" / "billing").mkdir(parents=True)
    (repo / "shadow_proj" / "src").mkdir(parents=True)

    # Nested stdlib-named subpackage MUST NOT self-resolve `import json as _std_json`
    (repo / "src" / "myutil" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "myutil" / "json" / "__init__.py").write_text(
        "import json as _std_json\n"
        "def dumps(obj):\n"
        "    return _std_json.dumps(obj)\n",
        encoding="utf-8",
    )

    # Arbitrary sibling directory MUST NOT resolve bare `import helper`
    (repo / "svc_a" / "main.py").write_text(
        "import helper\n"
        "def run():\n"
        "    return helper.compute()\n",
        encoding="utf-8",
    )
    (repo / "svc_b" / "helper.py").write_text(
        "def compute():\n"
        "    return 42\n",
        encoding="utf-8",
    )

    # Nested pyproject.toml src-layout project root MUST resolve cleanly
    (repo / "services" / "billing" / "pyproject.toml").write_text(
        "[project]\nname = 'billing'\nversion = '0.1.0'\n",
        encoding="utf-8",
    )
    (repo / "services" / "billing" / "src" / "billing" / "__init__.py").write_text(
        "", encoding="utf-8"
    )
    (repo / "services" / "billing" / "src" / "billing" / "core.py").write_text(
        "def charge():\n"
        "    return True\n",
        encoding="utf-8",
    )
    (repo / "services" / "billing" / "src" / "billing" / "api.py").write_text(
        "from billing.core import charge\n"
        "from . import core\n"
        "def execute():\n"
        "    return charge() and core.charge()\n",
        encoding="utf-8",
    )

    # Intentional stdlib shadow sitting at a real configured src root MUST resolve locally!
    (repo / "shadow_proj" / "pyproject.toml").write_text(
        "[project]\nname = 'shadow-proj'\nversion = '0.1.0'\n",
        encoding="utf-8",
    )
    (repo / "shadow_proj" / "src" / "csv.py").write_text(
        "def custom_reader():\n"
        "    return []\n",
        encoding="utf-8",
    )
    (repo / "shadow_proj" / "src" / "use_csv.py").write_text(
        "import csv\n"
        "def read_all():\n"
        "    return csv.custom_reader()\n",
        encoding="utf-8",
    )

    cdir = tmp_path / "cache"
    _index(repo, cdir)

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        # 1. Zero self-edge `dumps -> dumps` in src/myutil/json/__init__.py
        self_calls = snap.conn.execute(
            "SELECT COUNT(*) FROM edges e "
            "WHERE e.source_file = 'src/myutil/json/__init__.py' "
            "AND e.family = ? AND e.src_id = e.dst_id",
            (int(RelationFamily.CALLS),),
        ).fetchone()[0]
        assert self_calls == 0

        json_imp = snap.conn.execute(
            "SELECT resolution_status, provenance FROM refs "
            "WHERE source_file = 'src/myutil/json/__init__.py' AND kind = 'import' "
            "AND raw_name = 'json'"
        ).fetchone()
        assert json_imp is not None
        assert str(json_imp[0]) == str(ResolutionTier.EXTERNAL)
        assert str(json_imp[1]) == "stdlib_python_module"

        # 2. Arbitrary sibling dir svc_b/helper.py MUST NOT satisfy svc_a/main.py `import helper`
        sib_edge = snap.conn.execute(
            "SELECT COUNT(*) FROM edges e "
            "JOIN nodes nd ON nd.node_id = e.dst_id "
            "WHERE e.source_file = 'svc_a/main.py' AND e.family = ? "
            "AND nd.file_path = 'svc_b/helper.py'",
            (int(RelationFamily.IMPORTS),),
        ).fetchone()[0]
        assert sib_edge == 0

        # 3. Nested pyproject.toml src-layout resolves billing.core and relative .core
        bill_imp = snap.conn.execute(
            "SELECT resolution_status FROM refs "
            "WHERE source_file = 'services/billing/src/billing/api.py' "
            "AND kind = 'import' AND raw_name = 'billing.core'"
        ).fetchone()
        assert bill_imp is not None and str(bill_imp[0]) == str(ResolutionTier.IMPORT_BINDING)

        # 4. Intentional local stdlib shadow at legitimate src root IS preserved
        shadow_edge = snap.conn.execute(
            "SELECT e.provenance, nd.file_path FROM edges e "
            "JOIN nodes nd ON nd.node_id = e.dst_id "
            "WHERE e.source_file = 'shadow_proj/src/use_csv.py' AND e.family = ?",
            (int(RelationFamily.IMPORTS),),
        ).fetchone()
        assert shadow_edge is not None
        assert str(shadow_edge[1]) == "shadow_proj/src/csv.py"
        assert "shadows_stdlib" in str(shadow_edge[0])


def test_v111_js_ts_lexical_shadowing_and_object_properties(tmp_path: Path) -> None:
    repo = tmp_path / "js_shadow"
    repo.mkdir()
    (repo / "hooks.tsx").write_text(
        "function onSuccess() { return 'module'; }\n"
        "function handler() { return 'module'; }\n"
        "function transform(x: number) { return x; }\n"
        "export function useAction({ onSuccess, onDone = () => {} }: any) {\n"
        "  return {\n"
        "    onSuccess: (val: any) => {\n"
        "      onSuccess?.(val);\n"
        "      onDone();\n"
        "    },\n"
        "    run: function run(n: number): number {\n"
        "      return n > 0 ? run(n - 1) : 0;\n"
        "    },\n"
        "    transform(v: number) {\n"
        "      return transform(v);\n"
        "    },\n"
        "  };\n"
        "}\n"
        "export function higherOrder(cb: any, items: any[]) {\n"
        "  return items.map((item) => cb?.(item));\n"
        "}\n"
        "export function localShadow(makeFn: any) {\n"
        "  const handler = makeFn();\n"
        "  return handler();\n"
        "}\n"
        "export function factorial(n: number): number {\n"
        "  return n <= 1 ? 1 : n * factorial(n - 1);\n"
        "}\n"
        "export function outer() {\n"
        "  function inner() { return 1; }\n"
        "  return inner();\n"
        "}\n"
        "export function echo(echo: any) {\n"
        "  return echo();\n"
        "}\n",
        encoding="utf-8",
    )

    cdir = tmp_path / "cache"
    _index(repo, cdir)

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        call_pairs = {
            (str(r[0]), str(r[1]), str(r[2]))
            for r in snap.conn.execute(
                "SELECT ns.qualname, nd.qualname, e.provenance FROM edges e "
                "JOIN nodes ns ON ns.node_id = e.src_id "
                "JOIN nodes nd ON nd.node_id = e.dst_id "
                "WHERE e.source_file = 'hooks.tsx' AND e.family = ? AND e.trusted = 1",
                (int(RelationFamily.CALLS),),
            ).fetchall()
        }

        # Object-property arrow MUST NOT self-edge on destructured parameter `onSuccess?.()`
        assert not any(
            s == "useAction.onSuccess" and d == "useAction.onSuccess" for s, d, _p in call_pairs
        ), f"False onSuccess self-edge found: {call_pairs}"
        # Parameter MUST also shadow module-level `onSuccess`!
        assert not any(
            s == "useAction.onSuccess" and d == "onSuccess" for s, d, _p in call_pairs
        )

        # Object shorthand method `transform(v)` MUST NOT self-edge; calls module `transform`!
        assert not any(
            s == "useAction.transform" and d == "useAction.transform" for s, d, _p in call_pairs
        )
        assert any(
            s == "useAction.transform" and d == "transform" for s, d, _p in call_pairs
        )

        # Local `const handler = makeFn()` MUST shadow module-level `handler`!
        assert not any(
            s == "localShadow" and d == "handler" for s, d, _p in call_pairs
        )

        # Parameter `echo` shadowing function name `echo` MUST NOT self-edge!
        assert not any(
            s == "echo" and d == "echo" for s, d, _p in call_pairs
        )

        # Positive cases preserved: named fn expr recursion, factorial recursion, nested fn!
        assert any(
            s == "useAction.run" and d == "useAction.run" for s, d, _p in call_pairs
        )
        assert any(
            s == "factorial" and d == "factorial" for s, d, _p in call_pairs
        )
        assert any(
            s == "outer" and d == "outer.inner" for s, d, _p in call_pairs
        )

        # Check explicit UNRESOLVED reason for callable parameters
        cb_ref = snap.conn.execute(
            "SELECT resolution_status, provenance FROM refs "
            "WHERE source_file = 'hooks.tsx' AND kind = 'call' AND raw_name LIKE 'cb%'"
        ).fetchone()
        assert cb_ref is not None
        assert str(cb_ref[0]) == str(ResolutionTier.UNRESOLVED)
        assert str(cb_ref[1]) == "callable_parameter"


def test_v111_incremental_parity_after_v111_fixes(tmp_path: Path) -> None:
    repo = tmp_path / "v111_inc"
    (repo / "src" / "pkg" / "json").mkdir(parents=True)
    (repo / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "pkg" / "json" / "__init__.py").write_text(
        "import json as _std\n"
        "def dumps(v):\n"
        "    return _std.dumps(v)\n",
        encoding="utf-8",
    )
    (repo / "app.py").write_text(
        "from fastapi import FastAPI\n"
        "app = FastAPI()\n"
        "@app.get('/items/{id}')\n"
        "def read_item(id: int):\n"
        "    return id\n",
        encoding="utf-8",
    )
    (repo / "comp.ts").write_text(
        "export function make({ onSave }: any) {\n"
        "  return { onSave: () => onSave?.() };\n"
        "}\n",
        encoding="utf-8",
    )
    c_inc = tmp_path / "c_inc"
    c_fresh = tmp_path / "c_fresh"
    _index(repo, c_inc)
    _assert_inc_eq_fresh(repo, c_inc, c_fresh)

    # Switch app.py from FastAPI -> Flask and add an intentional root json.py shadow
    (repo / "app.py").write_text(
        "from flask import Flask\n"
        "app = Flask(__name__)\n"
        "@app.get('/items/<int:id>')\n"
        "def read_item(id: int):\n"
        "    return id\n",
        encoding="utf-8",
    )
    (repo / "json.py").write_text(
        "def dumps(v):\n"
        "    return str(v)\n",
        encoding="utf-8",
    )
    _index(repo, c_inc)
    _assert_inc_eq_fresh(repo, c_inc, c_fresh)

    # Remove shadow json.py and verify revert parity
    (repo / "json.py").unlink()
    _index(repo, c_inc)
    _assert_inc_eq_fresh(repo, c_inc, c_fresh)
