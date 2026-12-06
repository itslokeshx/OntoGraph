import shutil
from pathlib import Path

import pytest

from indexer.audit import audit
from indexer.export import digest
from indexer.graph_store import GraphStore
from indexer.indexer import index_repo
from indexer.web import clean_jsonc, normalize_route


@pytest.fixture
def web_repo(tmp_path):
    repo = Path(shutil.copytree(Path(__file__).parent / "fixtures/full_stack_web", tmp_path / "repo"))
    config = repo / "web/tsconfig.json"
    config.write_text(config.read_text().replace('"baseUrl"', '// frontend root\n    "baseUrl"')
                      .replace('"@/*"', '/* application modules */ "@/*"'))
    return repo


def neighbor(store, source, edge_type, name):
    target, edge = next((target, edge) for target, edge in store.trusted_neighbors(source.id, [edge_type])
                        if target.name == name)
    return target, edge


def test_button_to_express_service_and_other_routes(web_repo, tmp_path):
    db = tmp_path / "db"
    index_repo(web_repo, db, mine_cochange=False)
    with GraphStore.open(db) as store:
        button, = store.iter_nodes("UIElement")
        assert (button.kind, button.name) == ("button", "Submit order")
        handler, binding = neighbor(store, button, "UI_BINDS_HANDLER", "sendOrder")
        client, _ = neighbor(store, handler, "CALLS", "submitOrder")
        controller, route = neighbor(store, client, "FETCHES_API_ROUTE", "save")
        service, _ = neighbor(store, controller, "CALLS", "persist")
        assert binding.confidence == route.confidence == 0.9
        assert store.web_edge_evidence(binding.id)[0]["event"] == "onClick"
        assert store.web_edge_evidence(route.id)[0]["path"] == "/api/orders/:param"
        assert store.web_edge_evidence(route.id)[0]["registration_file"] == "server/orders/index.js"
        evidence = store.web_edge_evidence(route.id)[0]
        request_source = store.archive.source(store.get_meta("snapshot"), evidence["file"])
        assert request_source[slice(*evidence["span"])].startswith(b"axios.post(")
        assert service.path == "server/services/orders.js"
        assert neighbor(store, controller, "HANDLES_ROUTE", "submitOrder")[0] == client
        assert neighbor(store, handler, "HANDLER_BOUND_BY", "Submit order")[0] == button
        app, = store.find_functions("App")
        panel, renders = neighbor(store, app, "RENDERS", "OrdersPanel")
        assert renders.confidence == 0.9
        assert neighbor(store, panel, "RENDERED_BY", "App")[0] == app
        retry, = store.find_functions("retryOrder")
        assert neighbor(store, retry, "CALLS", "submitOrder")[0] == client
        py, = store.find_functions("reviseOrder")
        assert neighbor(store, py, "FETCHES_API_ROUTE", "revise")[0].path == "python_api/orders.py"
        read, = store.find_functions("readStock")
        assert neighbor(store, read, "FETCHES_API_ROUTE", "GET")[0].path == "next/app/api/stock/[sku]/route.ts"
        assert audit(store, web_repo, reparse=True)["valid"]


def test_incremental_equals_full_for_barrel_mount_and_ui_changes(web_repo, tmp_path):
    db = tmp_path / "db"
    previous = index_repo(web_repo, db, mine_cochange=False).snapshot
    barrel = web_repo / "web/src/features/orders/index.ts"
    barrel.write_text(barrel.read_text().replace("submitOrder as saveOrder", "submitOrder as retry"))
    server = web_repo / "server/main.js"
    server.write_text(server.read_text().replace('"/api"', '"/v2"'))
    panel = web_repo / "web/src/features/orders/orders-panel.tsx"
    panel.write_text(panel.read_text().replace("Submit", "Send"))
    index_repo(web_repo, db, mine_cochange=False)
    fresh = tmp_path / "fresh"
    index_repo(web_repo, fresh, mine_cochange=False, jobs=2)
    with GraphStore.open(db) as incremental, GraphStore.open(fresh) as full:
        assert digest(incremental) == digest(full)
        retry, = incremental.find_functions("retryOrder")
        assert not incremental.trusted_neighbors(retry.id, ["CALLS"])
        button, = incremental.iter_nodes("UIElement")
        assert button.name == "Send order"
        assert b"Submit" in incremental.archive.source(previous, "web/src/features/orders/orders-panel.tsx")
        client, = incremental.find_functions("submitOrder")
        assert not incremental.trusted_neighbors(client.id, ["FETCHES_API_ROUTE"])


def test_jsonc_and_route_normalization():
    import json

    decoded = json.loads(clean_jsonc('{"url":"https://a/b/*", // line\n "baseUrl": "src", /* block */}'))
    assert decoded["url"] == "https://a/b/*"
    assert decoded["baseUrl"] == "src"
    assert {normalize_route(value) for value in (
        "/api/orders/${id}", "/api/orders/:id", "/api/orders/{id}", "/api/orders/[id]"
    )} == {"/api/orders/:param"}
    assert normalize_route("https://a/api/orders") is None
    assert normalize_route("${host}/api/orders") is None


def write_sources(root, sources):
    for relative, source in sources.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)


def test_barrel_depth_default_and_commonjs(web_repo, tmp_path):
    write_sources(web_repo, {
        "exports/source/index.jsx": "export default function () { return 42; }",
        "exports/third/index.tsx": "export { default as result } from '../source';",
        "exports/second/index.js": "export * from '../third';",
        "exports/first/index.ts": "export { result } from '../second';",
        "exports/too-deep.ts": "export * from './first';",
        "exports/cycle.ts": "export * from './cyclic';",
        "exports/cyclic.ts": "export * from './cycle';",
        "exports/duplicate.ts": "export function result() { return 1; }",
        "exports/ambiguous.ts": "export * from './duplicate'; export * from './third';",
        "exports/alias.ts": """
import * as elsewhere from './duplicate';
const object = { result() { return 2; } };
export const result = elsewhere.result;
""",
        "exports/common.js": """
module.exports = { arrow: () => 1, method() { return 2; } };
module.exports.extra = () => 3;
""",
        "exports/client.js": """
import { result as allowed } from './first';
import { result as blocked } from './too-deep';
import { result as cycle } from './cycle';
import { result as ambiguous } from './ambiguous';
import { result as alias } from './alias';
const common = require('./common');
export function accepted() { return allowed(); }
export function useAlias() { return alias(); }
export function rejected() { return [blocked(), cycle(), ambiguous()]; }
export function invokeCommon() { return [common.arrow(), common.method(), common.extra()]; }
""",
    })
    db = tmp_path / "db"
    index_repo(web_repo, db, mine_cochange=False)
    with GraphStore.open(db) as store:
        accepted, = store.find_functions("accepted")
        default, = [target for target, _ in store.trusted_neighbors(accepted.id, ["CALLS"])]
        assert default.path == "exports/source/index.jsx"
        use_alias, = store.find_functions("useAlias")
        assert neighbor(store, use_alias, "CALLS", "result")[0].path == "exports/duplicate.ts"
        rejected, = store.find_functions("rejected")
        assert not store.trusted_neighbors(rejected.id, ["CALLS"])
        common, = store.find_functions("invokeCommon")
        assert {target.name for target, _ in store.trusted_neighbors(common.id, ["CALLS"])} == {
            "arrow", "method", "extra",
        }

    deep = web_repo / "exports/third/index.tsx"
    deep.write_text(deep.read_text().replace("as result", "as renamed"))
    index_repo(web_repo, db, mine_cochange=False)
    fresh = tmp_path / "fresh"
    index_repo(web_repo, fresh, mine_cochange=False)
    with GraphStore.open(db) as incremental, GraphStore.open(fresh) as full:
        assert digest(incremental) == digest(full)
        accepted, = incremental.find_functions("accepted")
        assert not incremental.trusted_neighbors(accepted.id, ["CALLS"])


def test_jsconfig_base_url_and_interactive_event_labels(tmp_path):
    repo = tmp_path / "repo"
    write_sources(repo, {
        "web/jsconfig.json": '{ "compilerOptions": { /* module root */ "baseUrl": "src" } }',
        "web/src/views/index.jsx": "export const Panel = () => <p>Orders</p>;",
        "web/src/handlers.js": "export function open() {}",
        "web/src/app.jsx": """
import * as Views from 'views';
import { open } from 'handlers';
const Local = () => <span>Local</span>;
export function Dashboard() {
  function save() {}
  const change = () => {};
  return <><Views.Panel /><Local /><a onClick={open}>Open &amp; edit</a>
    <form aria-label={'Order details'} onSubmit={save}>
      <input placeholder="Order number" onChange={change} />
    </form></>;
}
""",
    })
    db = tmp_path / "db"
    index_repo(repo, db, mine_cochange=False)
    with GraphStore.open(db) as store:
        dashboard, = store.find_functions("Dashboard")
        assert {target.name for target, _ in store.trusted_neighbors(dashboard.id, ["RENDERS"])} == {"Panel", "Local"}
        expectations = {
            "a": ("Open & edit", "open", "onClick"),
            "form": ("Order details", "save", "onSubmit"),
            "input": ("Order number", "change", "onChange"),
        }
        assert {element.kind for element in store.iter_nodes("UIElement")} == set(expectations)
        for element in store.iter_nodes("UIElement"):
            label, handler, event = expectations[element.kind]
            assert element.name == label
            _, edge = neighbor(store, element, "UI_BINDS_HANDLER", handler)
            assert edge.confidence == 0.9
            assert store.web_edge_evidence(edge.id)[0]["event"] == event


def test_route_matching_requires_known_method_and_unique_mounted_handler(web_repo, tmp_path):
    write_sources(web_repo, {
        "server/conflicts.js": """
const express = require("express");
const app = express();
const orphan = express.Router();
app.delete("/api/orders/:id", () => {});
app.get("/api/ambiguous/:id", () => {});
app.get("/api/ambiguous/:key", () => {});
orphan.get("/api/orphan/:id", () => {});
""",
        "web/src/requests.ts": """
import { api } from 'transport';
export function remove(id: string) { return api.delete(`/api/orders/${id}`); }
export function mismatch(id: string) { return fetch(`/api/orders/${id}`); }
export function ambiguous() { return fetch("/api/ambiguous/:id"); }
export function unmounted() { return fetch("/api/orphan/:id"); }
export function remote() { return fetch("https://other.example/api/stock/:sku"); }
export function local(fetch: (path: string) => unknown) { return fetch("/api/stock/:sku"); }
""",
    })
    db = tmp_path / "db"
    index_repo(web_repo, db, mine_cochange=False)
    with GraphStore.open(db) as store:
        remove, = store.find_functions("remove")
        (_, edge), = store.trusted_neighbors(remove.id, ["FETCHES_API_ROUTE"])
        assert store.web_edge_evidence(edge.id)[0]["method"] == "DELETE"
        for name in ("mismatch", "ambiguous", "unmounted", "remote", "local"):
            caller, = store.find_functions(name)
            assert not store.trusted_neighbors(caller.id, ["FETCHES_API_ROUTE"])
