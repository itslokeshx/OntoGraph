from __future__ import annotations

from pathlib import Path

from indexer.extractor import extract_file
from indexer.languages import LANGUAGE_CONFIGS, language_for_path
from tests.conftest import FIXTURES_DIR


def _extract(lang_dir: str, rel: str):
    path = FIXTURES_DIR / lang_dir / rel
    cfg = language_for_path(path)
    return extract_file(rel, path.read_bytes(), cfg)


def test_python_extraction() -> None:
    ex = _extract("python", "app.py")
    assert ex.parse_ok
    assert ex.language == "python"
    assert [(f.name, f.qualified_name, f.kind, f.start_line, f.end_line) for f in ex.functions] == [
        ("process", "Handler.process", "method", 7, 14),
        ("inner", "Handler.process.inner", "nested", 8, 9),
        ("finalize", "Handler.finalize", "method", 16, 17),
        ("dispatch", "dispatch", "function", 20, 22),
    ]
    assert ex.functions[0].signature == "def process(self, req):"
    assert [(i.raw, i.kind) for i in ex.imports] == [
        ("json", "absolute"),
        ("utils", "absolute"),
        ("pkg.sub", "absolute"),
    ]
    call_pairs = [(c.callee_name, c.qualifier, c.is_member, c.caller_index) for c in ex.calls]
    assert ("clean", None, False, 1) in call_pairs
    assert ("normalize", None, False, 0) in call_pairs
    assert ("shared_op", None, False, 0) in call_pairs
    assert ("finalize", "self", True, 0) in call_pairs
    assert ("unique_global_helper", None, False, 2) in call_pairs

    sub = _extract("python", "pkg/sub.py")
    assert [(i.raw, i.kind) for i in sub.imports] == [(".helper", "relative")]


def test_javascript_extraction() -> None:
    ex = _extract("javascript", "app.js")
    assert ex.parse_ok
    assert [(f.name, f.qualified_name, f.kind) for f in ex.functions] == [
        ("handle", "Service.handle", "method"),
        ("wrapped", "Service.handle.wrapped", "nested"),
        ("finish", "Service.finish", "method"),
        ("runService", "runService", "arrow"),
    ]
    assert [(i.raw, i.kind) for i in ex.imports] == [
        ("./utils", "relative"),
        ("./legacy", "relative"),
    ]
    callees = {c.callee_name for c in ex.calls}
    assert {"clean", "sharedOp", "externalCall", "convert", "finish", "Service", "handle"} <= callees

    legacy = _extract("javascript", "legacy.js")
    assert [f.name for f in legacy.functions] == ["convert"]


def test_typescript_and_tsx_extraction() -> None:
    ts = _extract("typescript", "app.ts")
    assert ts.parse_ok
    assert [(f.name, f.qualified_name, f.kind) for f in ts.functions] == [
        ("execute", "Runner.execute", "method"),
        ("wrap", "Runner.wrap", "method"),
        ("startRunner", "startRunner", "arrow"),
    ]
    assert [(i.raw, i.kind) for i in ts.imports] == [("./utils", "relative")]

    tsx = _extract("tsx", "App.tsx")
    assert tsx.parse_ok
    assert [(f.name, f.kind) for f in tsx.functions] == [
        ("Card", "arrow"),
        ("renderTitle", "function"),
    ]
    assert [(i.raw, i.kind) for i in tsx.imports] == [("./format", "relative")]
    assert {"formatLabel", "sharedBadge", "externalRender", "renderTitle"} <= {c.callee_name for c in tsx.calls}


def test_java_extraction() -> None:
    ex = _extract("java", "src/demo/App.java")
    assert ex.parse_ok
    assert [(f.name, f.qualified_name, f.kind) for f in ex.functions] == [
        ("App", "App.App", "constructor"),
        ("handle", "App.handle", "method"),
        ("finish", "App.finish", "method"),
    ]
    assert [(i.raw, i.kind) for i in ex.imports] == [
        ("demo.Utils", "absolute"),
        ("java.util.List", "absolute"),
    ]
    assert {"clean", "sharedOp", "externalApi", "finish"} <= {c.callee_name for c in ex.calls}


def test_go_extraction() -> None:
    ex = _extract("go", "main.go")
    assert ex.parse_ok
    assert [(f.name, f.qualified_name, f.kind) for f in ex.functions] == [
        ("Handle", "Service.Handle", "method"),
        ("finish", "Service.finish", "method"),
        ("main", "main", "function"),
    ]
    assert [(i.raw, i.kind) for i in ex.imports] == [
        ("fmt", "absolute"),
        ("example.com/demo/util", "absolute"),
    ]
    assert {"Clean", "SharedOp", "Println", "finish", "Handle"} <= {c.callee_name for c in ex.calls}


def test_cpp_extraction() -> None:
    main_ex = _extract("cpp", "src/main.cpp")
    assert main_ex.parse_ok
    assert [(i.raw, i.kind) for i in main_ex.imports] == [
        ("vector", "include_angle"),
        ("util.hpp", "include_quoted"),
    ]
    assert [f.qualified_name for f in main_ex.functions] == ["local_step", "run_app"]
    assert {"clean_value", "shared_op", "external_fn", "local_step"} <= {c.callee_name for c in main_ex.calls}

    util_ex = _extract("cpp", "src/util.cpp")
    assert [(f.name, f.qualified_name, f.kind) for f in util_ex.functions] == [
        ("finish", "Cleaner::finish", "method"),
        ("shared_op", "shared_op", "function"),
    ]

    hdr_ex = _extract("cpp", "include/util.hpp")
    assert [(f.name, f.qualified_name, f.kind) for f in hdr_ex.functions] == [
        ("Cleaner", "Cleaner::Cleaner", "constructor"),
        ("clean_value", "clean_value", "function"),
    ]


def test_rust_extraction() -> None:
    ex = _extract("rust", "src/main.rs")
    assert ex.parse_ok
    assert [(f.name, f.qualified_name, f.kind) for f in ex.functions] == [
        ("handle", "Service.handle", "method"),
        ("finish", "Service.finish", "method"),
        ("entry", "entry", "function"),
    ]
    assert [(i.raw, i.kind) for i in ex.imports] == [
        ("util", "relative"),
        ("crate::util::clean_text", "relative"),
    ]
    assert {"clean_text", "shared_op", "external_rust_fn", "finish", "handle"} <= {
        c.callee_name for c in ex.calls
    }


def test_file_tier_and_unknown_language() -> None:
    data = b"SELECT 1;\nSELECT 2;\n"
    sql = extract_file("q.sql", data, LANGUAGE_CONFIGS["sql"])
    assert sql.parse_ok
    assert sql.tier == "file"
    assert sql.line_count == 2
    assert sql.token_estimate == len(data) // 4
    assert sql.functions == []

    txt = extract_file("notes.txt", b"hello world", None)
    assert txt.language == "text"
    assert txt.tier == "file"
    assert txt.parse_ok
    assert txt.line_count == 1
    assert txt.token_estimate == 2


def test_body_truncation_at_30k() -> None:
    big = "def huge():\n    x = '" + ("a" * 35_000) + "'\n    return x\n"
    ex = extract_file("huge.py", big.encode("utf-8"), LANGUAGE_CONFIGS["python"])
    assert ex.parse_ok
    assert len(ex.functions) == 1
    assert ex.functions[0].body_truncated is True
    assert len(ex.functions[0].body_text) == 30_000


def test_unknown_grammar_downgrades_gracefully() -> None:
    bad_cfg = LANGUAGE_CONFIGS["python"].__class__(
        name="broken",
        grammar="nonexistent_grammar_xyz",
        extensions=(".brk",),
        tier="full",
    )
    ex = extract_file("a.brk", b"x = 1\n", bad_cfg)
    assert ex.parse_ok is False
    assert ex.tier == "file"
    assert ex.parse_error is not None
    assert Path(ex.path).name == "a.brk"


def test_cpp_macro_class_boundaries_and_initializer_calls() -> None:
    code = (
        "#define GTEST_API_\n"
        "class GTEST_API_ AssertionException : public internal::GoogleTestFailureException {\n"
        " public:\n"
        "  void bad_class_body_call() { inside_macro_class(); }\n"
        "};\n"
        "class CleanBox {\n"
        " public:\n"
        "  explicit CleanBox(int x) : Base(make_msg(x)) {\n"
        "    record_err();\n"
        "  }\n"
        "};\n"
        "template <typename T>\n"
        "struct size_padding {\n"
        "  static int helper_ignored_outside;\n"
        "};\n"
        "int outside_decl = top_level_ignored();\n"
        "int real_func(int x) {\n"
        "  return compute_real(x);\n"
        "}\n"
    ).encode("utf-8")
    ex = extract_file("sample.hpp", code, LANGUAGE_CONFIGS["cpp"])
    assert ex.parse_ok
    qnames = [f.qualified_name for f in ex.functions]
    assert "GTEST_API_" not in qnames
    assert "AssertionException" not in qnames
    assert all("GoogleTestFailureException" not in q for q in qnames)
    assert "size_padding" not in qnames
    assert "CleanBox::CleanBox" in qnames
    assert "real_func" in qnames

    ctor_idx = qnames.index("CleanBox::CleanBox")
    real_idx = qnames.index("real_func")
    ctor_calls = {c.callee_name for c in ex.calls if c.caller_index == ctor_idx}
    real_calls = {c.callee_name for c in ex.calls if c.caller_index == real_idx}
    assert {"make_msg", "record_err"} <= ctor_calls
    assert "compute_real" in real_calls
    assert "compute_real" not in ctor_calls
    for c in ex.calls:
        if c.callee_name in ("top_level_ignored", "inside_macro_class"):
            assert c.caller_index is None


def test_js_callback_and_tsx_lexical_extraction() -> None:
    js = (
        "var send = require('send');\n"
        "res.send = function send(body) { return body; };\n"
        "res.sendFile = function sendFile(p, opts) { return send(p, opts); };\n"
    ).encode("utf-8")
    js_ex = extract_file("response.js", js, LANGUAGE_CONFIGS["javascript"])
    assert [(f.name, f.qualified_name, f.kind) for f in js_ex.functions] == [
        ("send", "res.send", "method"),
        ("sendFile", "res.sendFile", "method"),
    ]
    send_call = [c for c in js_ex.calls if c.callee_name == "send"][0]
    assert send_call.lexical_kind == "import"
    assert send_call.lexical_target == "send"

    tsx = (
        "export function Counter() {\n"
        "  const { count, inc } = useStore();\n"
        "  inc();\n"
        "  return count;\n"
        "}\n"
        "it('case', () => {\n"
        "  const inc = () => 1;\n"
        "  return inc();\n"
        "});\n"
    ).encode("utf-8")
    tsx_ex = extract_file("counter.test.tsx", tsx, LANGUAGE_CONFIGS["tsx"])
    inc_fns = [f for f in tsx_ex.functions if f.name == "inc"]
    assert len(inc_fns) == 1
    assert inc_fns[0].kind == "nested"
    counter_inc = [c for c in tsx_ex.calls if c.callee_name == "inc" and c.caller_index == 0][0]
    assert counter_inc.lexical_kind == "local_shadow"
