"""Required regression tests covering Cases 1–12 from Phase 1 specification."""

from __future__ import annotations

from pathlib import Path

from ontograph.extractors import parse
from ontograph.graph.models import GraphEdge, ReferenceSite
from ontograph.graph.ontology import RelationFamily, ResolutionTier
from ontograph.index.inventory import discover_inventory
from ontograph.resolve.calls import resolve_all_calls
from ontograph.resolve.imports import resolve_all_imports
from ontograph.resolve.receivers import build_inheritance_edges
from ontograph.resolve.symbols import build_symbol_table


def _resolve_repo(repo: Path) -> tuple[list[GraphEdge], list[ReferenceSite]]:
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
    edges = table.contains_edges + imp_res.edges + inh_edges + call_res.edges
    refs = imp_res.refs + call_res.refs
    return edges, refs


def test_case1_external_member_collision_no_false_edge(tmp_path: Path) -> None:
    (tmp_path / "local.ts").write_text("export class Helper { String(x: number) { return x; } }\n")
    (tmp_path / "app.ts").write_text(
        "import { extObj } from 'external-lib';\n"
        "export function run() { return extObj.String(1); }\n"
    )
    edges, refs = _resolve_repo(tmp_path)
    calls = [e for e in edges if e.family == RelationFamily.CALLS and e.trusted]
    assert calls == []
    assert any(r.kind == "call" and r.resolution_status == ResolutionTier.EXTERNAL for r in refs)


def test_case2_incorrect_self_call_delegation(tmp_path: Path) -> None:
    (tmp_path / "wrap.ts").write_text(
        "export class Wrapper {\n"
        "  private delegate: any;\n"
        "  indexOf(value: string) { return this.delegate.indexOf(value); }\n"
        "}\n"
    )
    edges, refs = _resolve_repo(tmp_path)
    calls = [e for e in edges if e.family == RelationFamily.CALLS and e.trusted]
    assert calls == []
    assert any(r.kind == "call" and r.resolution_status == ResolutionTier.UNRESOLVED for r in refs)


def test_case3_wrong_class_owner_external_type(tmp_path: Path) -> None:
    (tmp_path / "gson.py").write_text(
        "class Gson:\n    @staticmethod\n    def newBuilder():\n        return 1\n"
    )
    (tmp_path / "use.py").write_text(
        "from external_pkg import Value\n"
        "def build():\n    return Value.newBuilder()\n"
    )
    edges, _refs = _resolve_repo(tmp_path)
    calls = [e for e in edges if e.family == RelationFamily.CALLS and e.trusted]
    assert calls == []


def test_case4_imported_commonjs_binding_vs_local_method(tmp_path: Path) -> None:
    (tmp_path / "app.js").write_text(
        "const send = require('send');\n"
        "const response = { send(v) { return v; } };\n"
        "function handler(req, path, options) { return send(req, path, options); }\n"
    )
    edges, refs = _resolve_repo(tmp_path)
    calls = [e for e in edges if e.family == RelationFamily.CALLS and e.trusted]
    assert calls == []
    send_ref = next(r for r in refs if r.kind == "call" and "send(req" in r.raw_name)
    assert send_ref.resolution_status == ResolutionTier.EXTERNAL


def test_case5_destructuring_collision(tmp_path: Path) -> None:
    (tmp_path / "other.tsx").write_text("export function inc() { return 1; }\n")
    (tmp_path / "view.tsx").write_text(
        "import { useStore } from 'zustand';\n"
        "export function Counter() {\n"
        "  const { inc } = useStore();\n"
        "  return <button onClick={() => inc()}>+</button>;\n"
        "}\n"
    )
    edges, _refs = _resolve_repo(tmp_path)
    calls = [e for e in edges if e.family == RelationFamily.CALLS and e.trusted]
    assert calls == []


def test_case6_external_free_function_vs_method(tmp_path: Path) -> None:
    (tmp_path / "resp.js").write_text(
        "class Response { deliver(x) { return x; } }\n"
    )
    (tmp_path / "app.js").write_text(
        "function handle() { return deliver(123); }\n"
    )
    edges, _refs = _resolve_repo(tmp_path)
    calls = [e for e in edges if e.family == RelationFamily.CALLS and e.trusted]
    assert calls == []


def test_case7_correct_typed_receiver_and_module_isolation(tmp_path: Path) -> None:
    (tmp_path / "lib.ts").write_text(
        "export class Box { open(x: number) { return x; } }\n"
    )
    (tmp_path / "other.ts").write_text(
        "export class Box { open(x: number) { return x + 1; } }\n"
    )
    (tmp_path / "use.ts").write_text(
        "import { Box } from './lib';\n"
        "export function use(b: Box) { return b.open(42); }\n"
    )
    edges, _refs = _resolve_repo(tmp_path)
    calls = [e for e in edges if e.family == RelationFamily.CALLS and e.trusted]
    assert len(calls) == 1
    assert calls[0].dst_key == "sym:lib.ts:Box.open:method"


def test_case8_three_hop_reexport_chain(tmp_path: Path) -> None:
    (tmp_path / "core.ts").write_text("export function compute() { return 7; }\n")
    (tmp_path / "b1.ts").write_text("export { compute } from './core';\n")
    (tmp_path / "b2.ts").write_text("export { compute as runCompute } from './b1';\n")
    (tmp_path / "b3.ts").write_text("export * from './b2';\n")
    (tmp_path / "app.ts").write_text(
        "import { runCompute } from './b3';\n"
        "export function main() { return runCompute(); }\n"
    )
    edges, _refs = _resolve_repo(tmp_path)
    calls = [e for e in edges if e.family == RelationFamily.CALLS and e.trusted]
    assert len(calls) == 1
    assert calls[0].dst_key == "sym:core.ts:compute:function"


def test_case9_alias_config_edit_redirects_resolution(tmp_path: Path) -> None:
    (tmp_path / "v1").mkdir()
    (tmp_path / "v2").mkdir()
    (tmp_path / "v1" / "mod.ts").write_text("export function greet() { return 1; }\n")
    (tmp_path / "v2" / "mod.ts").write_text("export function greet() { return 2; }\n")
    (tmp_path / "app.ts").write_text(
        "import { greet } from '@target';\nexport function run() { return greet(); }\n"
    )
    (tmp_path / "tsconfig.json").write_text(
        '{"compilerOptions":{"baseUrl":".","paths":{"@target":["v1/mod.ts"]}}}'
    )
    edges1, _ = _resolve_repo(tmp_path)
    calls1 = [e for e in edges1 if e.family == RelationFamily.CALLS and e.trusted]
    assert calls1[0].dst_key == "sym:v1/mod.ts:greet:function"

    (tmp_path / "tsconfig.json").write_text(
        '{"compilerOptions":{"baseUrl":".","paths":{"@target":["v2/mod.ts"]}}}'
    )
    edges2, _ = _resolve_repo(tmp_path)
    calls2 = [e for e in edges2 if e.family == RelationFamily.CALLS and e.trusted]
    assert calls2[0].dst_key == "sym:v2/mod.ts:greet:function"


def test_case10_and_11_missing_dependency_appears_and_deleted_target(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("from helper import work\n\ndef run():\n    return work()\n")
    edges1, refs1 = _resolve_repo(tmp_path)
    assert [e for e in edges1 if e.family == RelationFamily.CALLS and e.trusted] == []
    assert any(r.resolution_status == ResolutionTier.EXTERNAL for r in refs1)

    (tmp_path / "helper.py").write_text("def work():\n    return 99\n")
    edges2, _ = _resolve_repo(tmp_path)
    calls2 = [e for e in edges2 if e.family == RelationFamily.CALLS and e.trusted]
    assert len(calls2) == 1
    assert calls2[0].dst_key == "sym:helper.py:work:function"

    (tmp_path / "helper.py").unlink()
    edges3, _ = _resolve_repo(tmp_path)
    assert [e for e in edges3 if e.family == RelationFamily.CALLS and e.trusted] == []


def test_case12_disambiguating_duplicate_names(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text(
        "class A:\n"
        "    def validate(self): return 1\n"
        "    def save(self): return self.validate()\n"
    )
    (tmp_path / "b.py").write_text(
        "class B:\n"
        "    def validate(self): return 2\n"
        "    def handle(self, x): return x.validate()\n"
    )
    edges, _ = _resolve_repo(tmp_path)
    calls = {
        (e.src_key, e.dst_key)
        for e in edges
        if e.family == RelationFamily.CALLS and e.trusted
    }
    assert calls == {("sym:a.py:A.save:method", "sym:a.py:A.validate:method")}
