from __future__ import annotations

import json
from pathlib import Path

import pytest

from ontograph.api import IndexPolicy, SyncOptions, pin_snapshot, sync
from ontograph.cli import main as cli_main
from ontograph.extractors.registry import parse
from ontograph.extractors.universal_tags import is_universal_tags_available
from ontograph.graph.ontology import NodeKind
from ontograph.index.inventory import ParseStatus


@pytest.mark.parametrize(
    ("lang", "path", "src", "expect_sym"),
    [
        (
            "java",
            "src/io/acme/Router.java",
            "package io.acme;\n"
            "import io.acme.Helper;\n"
            "public class Router {\n"
            "    public String route(String region) {\n"
            '        if (region.equals("eu")) { return Helper.fmt("eu"); }\n'
            '        return "us";\n'
            "    }\n"
            "}\n",
            "Router.route",
        ),
        (
            "go",
            "pkg/srv/handler.go",
            "package srv\n"
            'import "fmt"\n'
            "type Handler struct{}\n"
            "func (h *Handler) Serve(id string) string {\n"
            "    return fmt.Sprintf(\"%s\", id)\n"
            "}\n"
            "func BuildHandler() *Handler { return &Handler{} }\n",
            "BuildHandler",
        ),
        (
            "rust",
            "src/decoder.rs",
            "pub struct Decoder;\n"
            "pub fn decode_size(n: usize) -> u16 {\n"
            "    helper_cast(n)\n"
            "}\n"
            "fn helper_cast(n: usize) -> u16 { n as u16 }\n",
            "decode_size",
        ),
        (
            "cpp",
            "src/calc.cpp",
            '#include "math_util.hpp"\n'
            "class Calculator {\n"
            "public:\n"
            "    int compute(int x) { return add_one(x); }\n"
            "};\n",
            "compute",
        ),
        (
            "php",
            "app/Billing.php",
            "<?php\n"
            "class Billing {\n"
            "    public function charge($amt) { return $amt + 1; }\n"
            "}\n",
            "charge",
        ),
        (
            "ruby",
            "lib/worker.rb",
            "class Worker\n"
            "  def perform(job)\n"
            "    execute_job(job)\n"
            "  end\n"
            "end\n",
            "perform",
        ),
        (
            "csharp",
            "src/OrderService.cs",
            "namespace App {\n"
            "  public class OrderService {\n"
            "    public int Total(int a, int b) { return a + b; }\n"
            "  }\n"
            "}\n",
            "Total",
        ),
    ],
)
def test_universal_tags_extracts_polyglot_symbols_and_idents(
    lang: str, path: str, src: str, expect_sym: str
) -> None:
    if not is_universal_tags_available():
        pytest.skip("optional [grammars] extra not installed")
    res = parse(src.encode("utf-8"), lang, path)
    assert res.parse_status == ParseStatus.PARSED
    names = {s.qualname for s in res.symbols} | {s.short_name for s in res.symbols}
    assert expect_sym in names, f"Missing {expect_sym} in {names}"
    assert res.identifiers_text.strip()
    assert all(s.reliability == "tags_ast" for s in res.symbols)
    assert all(c.reliability == "tags_ast" for c in res.calls)


def test_universal_tags_fallback_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ONTOGRAPH_DISABLE_UNIVERSAL_TAGS", "1")
    assert not is_universal_tags_available()
    res = parse(b"public class A { void f() {} }\n", "java", "A.java")
    assert res.parse_status == ParseStatus.SKIPPED
    assert not res.symbols


def test_universal_tags_indexes_resolves_imports_and_keeps_edges_heuristic(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    if not is_universal_tags_available():
        pytest.skip("optional [grammars] extra not installed")
    repo = tmp_path / "poly"
    cache = tmp_path / "cache"
    (repo / "src" / "io" / "acme").mkdir(parents=True)
    (repo / "src" / "io" / "acme" / "Helper.java").write_text(
        "package io.acme;\n"
        "public class Helper {\n"
        "    public static String fmt(String v) { return v.trim(); }\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "src" / "io" / "acme" / "Router.java").write_text(
        "package io.acme;\n"
        "import io.acme.Helper;\n"
        "public class Router {\n"
        "    public String route(String region) {\n"
        '        if (region.equals("eu")) { return Helper.fmt("eu"); }\n'
        '        return "us";\n'
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "src" / "decoder.rs").write_text(
        "pub fn decode_size(n: usize) -> u16 { helper_cast(n) }\n"
        "fn helper_cast(n: usize) -> u16 { n as u16 }\n",
        encoding="utf-8",
    )
    rep1 = sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    assert rep1.indexed_files == 3

    with pin_snapshot(repo, cache_dir=cache) as snap:
        statuses = {
            r[0]: r[1]
            for r in snap.conn.execute("SELECT path, parse_status FROM files").fetchall()
        }
        assert all(st == "PARSED" for st in statuses.values())
        syms = {
            r[0]
            for r in snap.conn.execute(
                "SELECT qualname FROM nodes WHERE kind = ?", (int(NodeKind.SYMBOL),)
            ).fetchall()
        }
        assert "Router.route" in syms
        assert "decode_size" in syms
        call_edges = snap.conn.execute(
            "SELECT confidence, provenance FROM edges WHERE family = 2"
        ).fetchall()
        assert len(call_edges) >= 2
        assert all(
            0.0 < float(conf) <= 0.65 and str(prov).startswith("tags:")
            for conf, prov in call_edges
        )
        from ontograph.intelligence.symbols import trace_dependencies_detailed

        tr_inc = trace_dependencies_detailed(
            snap,
            "Router.route",
            workspace_id="poly",
            freshness="verified",
            direction="out",
            include_inferred=True,
        )
        assert any(
            e.dst_symbol == "Helper.fmt" and e.evidence_kind == "inferred"
            for e in tr_inc.edges
        )
        tr_no_inf = trace_dependencies_detailed(
            snap,
            "Router.route",
            workspace_id="poly",
            freshness="verified",
            direction="out",
            include_inferred=False,
        )
        assert not any(e.dst_symbol == "Helper.fmt" for e in tr_no_inf.edges)
        imp_edges = snap.conn.execute("SELECT COUNT(*) FROM edges WHERE family = 1").fetchone()[0]
        assert int(imp_edges) >= 1
        cache_rows = snap.conn.execute(
            "SELECT COUNT(*) FROM extraction_cache WHERE parser_version = 'tslp-tags-v1'"
        ).fetchone()[0]
        assert int(cache_rows) == 3

    rep2 = sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    assert rep2.generation == rep1.generation

    rc = cli_main(["doctor", "--json"])
    assert rc == 0
    doc = json.loads(capsys.readouterr().out)
    lang_map = {c["language_id"]: c for c in doc["languages"]}
    assert lang_map["java"]["support_level"] == "C"
    assert lang_map["java"]["effective_support_level"] == "T"
    assert lang_map["java"]["tags_available"] is True
