"""Compare source-first independent declaration locations with the default compact resolver."""
from __future__ import annotations

import argparse
import ast
import base64
from collections import Counter, defaultdict
import gzip
import hashlib
import json
import os
from pathlib import Path
import random
import sqlite3
import subprocess
import tempfile

from indexer.inventory import discover, read_bytes, physical_path
from indexer.graph_store import GraphStore
from scripts.evaluate_stage01 import environment

PRIMARY = dict(pytest="python",mocha="javascript",zod="typescript",primitives="tsx",
               gson="java",echo="go",catch2="cpp",clap="rust")


def python_oracle(sources):
    for path, text in sources.items():
        try:
            module = ast.parse(text)
        except (SyntaxError,ValueError):
            continue
        defs = {n.name:n for n in module.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}
        top_counts=Counter(getattr(n,"name",None) for n in module.body)
        # Exclude shadowed/rebound names conservatively across the whole file.
        shadow=set()
        for n in ast.walk(module):
            if isinstance(n,ast.Name) and isinstance(n.ctx,(ast.Store,ast.Del)): shadow.add(n.id)
            if isinstance(n,ast.arg): shadow.add(n.arg)
            if isinstance(n,ast.alias): shadow.add(n.asname or n.name.split(".")[0])
            if isinstance(n,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)) and n is not defs.get(n.name): shadow.add(n.name)
        offsets=[0]
        for line in text.encode().splitlines(keepends=True): offsets.append(offsets[-1]+len(line))
        for n in ast.walk(module):
            if isinstance(n,ast.Call) and isinstance(n.func,ast.Name):
                name=n.func.id
                if name in defs and name not in shadow and "*" not in shadow and top_counts[name]==1:
                    yield (path,offsets[n.lineno-1]+n.col_offset,offsets[n.end_lineno-1]+n.end_col_offset,
                           path,defs[name].lineno,name)


def cpp_oracle(sources):
    from clang import cindex
    # A virtual filesystem supplies only copied source. The frontend gets no host include paths or plugins.
    with tempfile.TemporaryDirectory() as scratch:
        base=Path(scratch)
        roots=[]
        for i,(p,text) in enumerate(sources.items()):
            physical=base/str(i)
            physical.write_bytes(text.encode())
            roots.append({"type":"file","name":"/src/"+p,"external-contents":str(physical)})
        overlay=base/"vfs.json"
        overlay.write_text(json.dumps({"version":0,"use-external-names":False,"fallthrough":False,"roots":roots}))
        index=cindex.Index.create()
        files=sorted(p for p in sources if p.endswith((".cpp",".cc",".cxx")))
        for path in random.Random(1).sample(files,min(40,len(files))):
            args=["-x","c++","-std=c++17","-nostdinc","-nostdinc++","-fno-modules","-I/src/src",
                  "-ivfsoverlay",str(overlay),"-ferror-limit=0"]
            unit=index.parse("/src/"+path,args=args)
            stack=[unit.cursor]
            while stack:
                n=stack.pop()
                loc=n.location.file
                if loc and loc.name!="/src/"+path:
                    continue
                if n.kind==cindex.CursorKind.CALL_EXPR and loc:
                    ref=n.referenced
                    if ref and ref.kind in {cindex.CursorKind.FUNCTION_DECL,cindex.CursorKind.CXX_METHOD,
                                            cindex.CursorKind.CONSTRUCTOR,cindex.CursorKind.FUNCTION_TEMPLATE}:
                        ref=ref.get_definition() or ref
                        dest=ref.location.file
                        if dest and dest.name.startswith("/src/") and dest.name[5:] in sources:
                            a,b=n.extent.start.offset,n.extent.end.offset
                            if a<b:
                                yield (path,a,b,dest.name[5:],ref.extent.start.line,ref.spelling)
                stack.extend(n.get_children())


def native_oracle(command, sources):
    result=subprocess.run(command,input=json.dumps(sources).encode(),capture_output=True,timeout=180,check=True)
    return [json.loads(line) for line in result.stdout.splitlines()]


def java_oracle(sources):
    # Real source paths never reach javac. The directory contains only the input .java files.
    with tempfile.TemporaryDirectory() as scratch:
        base=Path(scratch); root=base/"source"; empty=base/"empty"; empty.mkdir()
        paths=[]
        for path,data in sources.items():
            dest=root/path; dest.parent.mkdir(exist_ok=True,parents=True); dest.write_bytes(data.encode())
            paths.append(base64.b64encode(path.encode()).decode())
        result=subprocess.run(["java","-Xmx1g","scripts/oracles/JavaCalls.java",str(root),str(empty)],
                              input="\n".join(paths),capture_output=True,text=True,timeout=180,check=True)
        dec=lambda v:base64.b64decode(v).decode()
        for line in result.stdout.splitlines():
            p,a,b,t,l,n=line.split("\t")
            yield (dec(p),int(a),int(b),dec(t),int(l),dec(n))


def run(args, name, lang):
    db=args.work/(name+".stage01.sqlite")
    root=args.work/"real"/name
    entries=discover(root,db)
    sources={}
    for e in entries:
        if e.digest and e.source and (e.language==lang or
                lang in {"tsx","javascript","typescript"} and e.language in {"tsx","javascript","typescript"}):
            try:
                sources[e.path]=read_bytes(root,physical_path(e.path)).decode("utf8")
            except UnicodeDecodeError:
                continue
    with GraphStore.open(db) as store:
        c=store._conn
        anchors = {}
        if lang=="java":
            records=list(java_oracle(sources))
        elif lang=="python":
            records=list(python_oracle(sources))
        elif lang=="cpp":
            records=list(cpp_oracle(sources))
        elif lang in {"rust","go"}:
            records=native_oracle([str(args.go_oracle if lang=="go" else args.rust_oracle)],sources)
        else:
            # Fresh compiler run. This independent comparison uses the compiler's positive
            # declaration set and all syntax sites, including ones the resolver never saw.
            from indexer.providers import TypeScriptProvider
            report=TypeScriptProvider(args.typescript_compiler,root).analyze(sources)
            records=[]
            byte_sources = {path: source.encode() for path, source in sources.items()}
            for p,a,b,t in report["sites"]:
                if t and t[5]:
                    dest,start,end=t[5]
                    records.append((p,a,b,dest,byte_sources[dest].count(b"\n",0,start)+1,None))
                    anchors[p,a,b]=(start,end)
        paths={e.path for e in entries if e.language==lang}
        gold=defaultdict(set)
        for p,a,b,t,l,n in records:
            if p in paths: gold[(p,a,b)].add((t,l,n))
        actual={}
        for r in c.execute("""SELECT f.path,c.start_byte,c.end_byte,c.outcome,c.rule,t.path,n.start_line,n.name,n.end_line,n.start_byte,n.end_byte
                FROM raw_calls c JOIN files f ON c.file_id=f.id LEFT JOIN nodes n ON c.target=n.id
                LEFT JOIN files t ON n.file_id=t.id WHERE f.language=?""",(lang,)):
            actual[tuple(r[:3])]=tuple(r[3:])
        results=[]; tp=fp=fn=excluded=0
        for site,targets in sorted(gold.items()):
            outcome,rule,*candidate=actual.get(site,("unresolved",None,None,None,None,None,None,None))
            if len(targets)!=1:
                excluded+=1;continue
            t,l,n=next(iter(targets))
            same_target=candidate[0]==t and candidate[1] is not None
            anchor = anchors.get(site)
            if n is None:
                # The compiler includes export/modifier tokens that Tree-sitter can put in a wrapper.
                # A shared end and overlapping declaration spans exclude matching another declaration.
                start,end=anchor
                same_target = same_target and candidate[4] is not None and (
                    candidate[4] <= start < end <= candidate[5]
                    or start <= candidate[4] < end == candidate[5]
                )
            else:
                same_target = same_target and candidate[1]<=l<=candidate[3] and n==candidate[2]
            correct=outcome=="internal" and same_target
            tp+=int(correct)
            fn+=int(not correct)
            fp+=int(outcome=="internal" and not correct)
            results.append([*site,t,l,n,outcome,rule,*candidate,anchor,correct])
        oracle_name={"go":"go/types package-local","cpp":"libclang 18.1.1, 40 sampled translation units",
                     "rust":"syn 2.0.117 module-local free functions","java":"JDK javac Trees",
                     "python":"CPython ast unshadowed module functions"}.get(lang,"TypeScript Compiler API")
        summary=dict(repository=name,commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip(),
                     snapshot=store.get_meta("snapshot"),language=lang,population="source-first positive internal declaration sites",
                     oracle=oracle_name,total_oracle_sites=len(gold),eligible=len(results),excluded_nonunique=excluded,
                     tp=tp,fp=fp,fn=fn,conditional_precision=tp/(tp+fp) if tp+fp else None,
                     conditional_recall=tp/(tp+fn) if tp+fn else None,environment=environment())
    args.output.mkdir(exist_ok=True,parents=True)
    data=b"".join((json.dumps(r,separators=(",",":"))+"\n").encode() for r in results)
    summary["rows_sha256"]=hashlib.sha256(data).hexdigest()
    (args.output/(lang+".jsonl.gz")).write_bytes(gzip.compress(data,mtime=0))
    (args.output/(lang+".json")).write_text(json.dumps(summary,indent=2)+"\n")
    print(lang,tp,fp,fn,flush=True)


if __name__=="__main__":
    a=argparse.ArgumentParser();a.add_argument("work",type=Path)
    a.add_argument("--typescript-compiler",type=Path);a.add_argument("--go-oracle",type=Path)
    a.add_argument("--rust-oracle",type=Path);a.add_argument("--name",choices=PRIMARY)
    a.add_argument("--output",type=Path,default=Path("reports/stage01/oracles"))
    args=a.parse_args()
    for name,lang in PRIMARY.items():
        if not args.name or args.name==name:run(args,name,lang)
