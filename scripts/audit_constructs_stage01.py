"""Probe representative constructs beyond the scalar-library gold manifests."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import textwrap

from indexer.audit import audit, file_view
from indexer.graph_store import GraphStore
from indexer.indexer import index_repo
from scripts.evaluate_stage01 import environment

# Each check selects one source-authored span or independently specified symbol name.
# JSX component sites are tested separately from explicit call expressions.
CASES = {
    "python": ("pipeline.py", """
        class Filter:
            def apply(self, fn):
                def inner(value=1):
                    return fn(value)
                adapt = lambda value: inner(value + 1)
                return adapt(2)
        """, [
        ("type","Filter"), ("callable","apply"), ("callable","inner"), ("parameter","value"),
        ("binding","adapt"), ("call","fn(value)"), ("call","inner(value + 1)"), ("call","adapt(2)"),
    ]),
    "javascript": ("adapter.js", """
        export function sample(fn) {
          const adapt = value => fn(value);
          return adapt(2);
        }
        """, [
        ("callable","sample"), ("callable","adapt"), ("parameter","fn"), ("parameter","value"),
        ("call","fn(value)"), ("call","adapt(2)"),
    ]),
    "typescript": ("adapter.ts", """
        export interface Reader { read(key: string): number; }
        export function decode(value: string): number;
        export function decode(value: string) { return value.length; }
        export function apply(reader: Reader) { return reader.read("key"); }
        """, [
        ("type","Reader"), ("callable","read"), ("callable","decode"), ("callable","apply"),
        ("parameter","reader"), ("call",'reader.read("key")'),
    ]),
    "tsx": ("adapter.tsx", """
        function Label(props: { text: string }) { return <span>{props.text}</span>; }
        function clean(value: string) { return value.trim(); }
        export function Example() { return <Label text={clean("label")} />; }
        """, [
        ("callable","Label"), ("callable","Example"), ("parameter","props"),
        ("call",'clean("label")'), ("call",'value.trim()'), ("component_site",'<Label text={clean("label")} />'),
    ]),
    "java": ("Reader.java", """
        interface Reader { int read(String key); }
        class Parent { Parent(int count) {} }
        final class Child extends Parent implements Reader {
            Child() { super(1); }
            public int read(String key) { return key.length(); }
        }
        """, [
        ("type","Reader"), ("type","Child"), ("callable","Parent"), ("callable","Child"),
        ("parameter","key"), ("call","super(1);"), ("call","key.length()"),
    ]),
    "go": ("adapter.go", """
        package adapter
        type Reader interface { Read(key string) int }
        func Apply(fn func(int) int, x, y int) int {
            step := func(v int) int { return fn(v) }
            return step(x + y)
        }
        """, [
        ("type","Reader"), ("callable","Read"), ("callable","Apply"), ("parameter","x"),
        ("parameter","y"), ("binding","step"), ("call","fn(v)"), ("call","step(x + y)"),
    ]),
    "cpp": ("adapter.cpp", """
        struct Counter {
            int total;
            ~Counter() = default;
            int operator()(int value) { return total + value; }
        };
        template<class F> int apply(F callback) { return callback(2); }
        """, [
        ("type","Counter"), ("callable","~Counter"), ("callable","operator()"),
        ("binding","total"), ("callable","apply"), ("parameter","callback"), ("call","callback(2)"),
    ]),
    "rust": ("adapter.rs", """
        pub trait Reader { fn read(&self, key: usize) -> usize; }
        pub struct BoxReader;
        impl Reader for BoxReader { fn read(&self, key: usize) -> usize { key + 1 } }
        pub fn apply(f: impl Fn(usize) -> usize) -> usize {
            let adapt = |key| f(key);
            adapt(2)
        }
        """, [
        ("type","Reader"), ("type","BoxReader"), ("callable","read"), ("callable","apply"),
        ("parameter","key"), ("binding","adapt"), ("call","f(key)"), ("call","adapt(2)"),
    ]),
}


def run(work: Path) -> dict:
    work.mkdir(exist_ok=False, parents=True)
    results = {}
    for language, (path, fixture, expectations) in CASES.items():
        root = work / language
        root.mkdir()
        source = textwrap.dedent(fixture).lstrip("\n").encode()
        (root / path).write_bytes(source)
        database = work / f"{language}.sqlite"
        index_repo(root, database, mine_cochange=False)
        with GraphStore.open(database) as store:
            entry, = store.archive.manifest(store.get_meta("snapshot"))
            view = file_view(store, entry)
            actual = []
            for fact in view["facts"]:
                key = (source[fact["start"]:fact["end"]].decode()
                       if fact["kind"] in {"call","component_site"} else fact["name"])
                actual.append((fact["kind"], key))
            checks = [dict(kind=kind, expectation=expected, found=(kind, expected) in actual)
                      for kind, expected in expectations]
            report = audit(store, root, reparse=True)
        results[language] = dict(path=path, source_sha256=sha256(source).hexdigest(), checks=checks,
                                 syntax_valid=report["valid"], diagnostics=view["diagnostic"],
                                 matched=sum(check["found"] for check in checks), expected=len(checks))
    return dict(schema=1, environment=environment(), languages=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("work", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(run(args.work), indent=2, sort_keys=True)+"\n")
