"""Generate eight pinned scalar image-filter libraries and independent span manifests."""
from collections import Counter
from hashlib import sha256
import argparse
import json
import os
from pathlib import Path
import subprocess

from indexer.audit import file_view, audit
from indexer.graph_store import GraphStore
from indexer.indexer import index_repo
from scripts.evaluate_stage01 import environment

EXT = dict(python="py",javascript="js",typescript="ts",tsx="tsx",go="go",java="java",cpp="hpp",rust="rs")
# Ranges are the caller's responsibility; kernels operate on floating-point channels.
KERNELS = {
    "Average":"(x + y) * 0.5", "Multiply":"x * y", "Screen":"1.0 - (1.0 - x) * (1.0 - y)",
    "Difference":"x - y", "InvertBase":"1.0 - x", "InvertLayer":"1.0 - y",
    "SquareBase":"x * x", "SquareLayer":"y * y", "Exclusion":"x + y - 2.0 * x * y",
    "DarkBias":"x * x * y", "LightBias":"1.0 - (1.0 - x) * (1.0 - y) * (1.0 - y)",
    "Interpolate":"x + x * (y - x)", "GrainExtract":"x - y + 0.5", "GrainMerge":"x + y - 0.5",
    "WeightedBase":"0.75 * x + 0.25 * y", "WeightedLayer":"0.25 * x + 0.75 * y",
}


def render(lang, group, name, deps, coefficient, idx):
    folder = group.lower()
    unit = name + ("Unit" if lang=="java" else "")
    path = f"{folder}/{unit}.{EXT[lang]}"
    header = []
    if lang=="go":
        header = ["package "+folder] + (['import "imagefilters/kernels"'] if deps else [])
    elif lang=="java":
        header = ["package "+folder+";"] + [f"import kernels.{d}Unit;" for d in deps]
    elif lang=="rust":
        header = [f"use crate::kernels::{d}::{d};" for d in deps]
    elif lang=="cpp":
        header = ["#pragma once"] + [f'#include "../kernels/{d}.hpp"' for d in deps]
    elif lang=="python":
        header = [f"from kernels.{d} import {d}" for d in deps]
    else:
        header = [f'import {{ {d} }} from "../kernels/{d}";' for d in deps]
    comment = "#" if lang=="python" else "//"
    header.append(f"{comment} Linear channel transfer · {name}")
    typed = "x: number, y: number" if lang in {"typescript","tsx"} else "x, y"
    signature = {
        "python":f"def {name}(x, y):","go":f"func {name}(x, y float64) float64 {{",
        "cpp":f"inline double {name}(double x, double y) {{",
        "java":f"  public static double {name}(double x, double y) {{",
        "rust":f"pub fn {name}(x: f64, y: f64) -> f64 {{",
    }.get(lang, f"export function {name}({typed}) {{")
    if lang=="java":
        header.append(f"public class {unit} {{")
    header.append(signature)
    calls = []
    if deps:
        def call(dep,x,y):
            prefix = "kernels." if lang=="go" else dep+"Unit." if lang=="java" else ""
            return f"{prefix}{dep}({x}, {y})"
        first = call(deps[0],"x","y")
        second = call(deps[1],"y","x")
        # Alternate ordering and response curves. Unequal layer values exercise the distinct transfer functions.
        expr = [f"({first} + {second}) * {coefficient}",f"{first} + ({second} - x) * {coefficient}",
                f"{first} * (1.0 - {coefficient}) + {second} * {coefficient}",
                f"({first} - {second}) * {coefficient} + 0.5"][idx % 4]
        calls = list(zip((first,second),deps))
    else:
        expr = KERNELS[name]
    header.append("    return "+expr+("" if lang in {"python","go"} else ";"))
    if lang!="python":
        header.append("}")
    if lang=="java":
        header.append("}")
    data=("\r\n" if idx%3==0 else "\n").join(header).encode()+b"\n"
    expected=[]
    for expression,dep in calls:
        start=data.index(expression.encode())
        target = "kernels/"+dep+("Unit" if lang=="java" else "")+"."+EXT[lang]
        expected.append([start,start+len(expression.encode()),target,dep])
    return path,data,dict(callables=[name],calls=expected,parameters=["x","y"],types=[unit] if lang=="java" else [])


def generate(root, lang):
    root.mkdir(parents=True,exist_ok=False)
    expected={}
    groups={"kernels":[],"blends":[]}
    names=list(KERNELS)
    specs=[("Kernels",n,[],0) for n in names]
    for i, first in enumerate(names):
        for j in range(1,7):
            second=names[(i+j*2)%len(names)]
            specs.append(("Blends",first+"With"+second,[first,second],j))
    for idx,(group,name,deps,j) in enumerate(specs):
        path,data,record=render(lang,group,name,deps,f"{j/8:.3f}",idx)
        dest=root/path
        dest.parent.mkdir(exist_ok=True)
        dest.write_bytes(data)
        expected[path]=record
        groups[group.lower()].append(name)
    if lang=="rust":
        for group,names in groups.items():
            (root/group/"mod.rs").write_text("".join(f"pub mod {n};\n" for n in names))
        (root/"lib.rs").write_text("pub mod kernels;\npub mod blends;\n")
    if lang=="go":
        (root/"go.mod").write_text("module imagefilters\n\ngo 1.19\n")
    env={**os.environ,"GIT_AUTHOR_NAME":"OntoGraph fixtures","GIT_COMMITTER_NAME":"OntoGraph fixtures",
         "GIT_AUTHOR_EMAIL":"fixtures@localhost","GIT_COMMITTER_EMAIL":"fixtures@localhost",
         "GIT_AUTHOR_DATE":"2020-01-01T00:00:00Z","GIT_COMMITTER_DATE":"2020-01-01T00:00:00Z"}
    for args in (["init","-q"],["add","."],["commit","-qm","Controlled image filters"]):
        subprocess.run(["git","-c","core.hooksPath=/dev/null",*args],cwd=root,env=env,check=True)
    return expected


def metrics(expected, observed):
    exp,obs=Counter(expected),Counter(observed)
    tp=sum((exp & obs).values()); fp=sum((obs-exp).values()); fn=sum((exp-obs).values())
    return dict(expected=sum(exp.values()),extracted=sum(obs.values()),tp=tp,fp=fp,fn=fn,
                precision=tp/(tp+fp) if tp+fp else None,recall=tp/(tp+fn) if tp+fn else None,
                f1=2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None)


def evaluate(work, out, lang):
    root=work/lang
    expect=generate(root,lang)
    manifest=json.dumps(expect,sort_keys=True,separators=(",",":"))
    (work/(lang+".manifest.json")).write_text(manifest+"\n")
    db=work/(lang+".db")
    stats=index_repo(root,db,mine_cochange=False)
    populations={k:([],[]) for k in ["callables","types","parameters","sites","relationships"]}
    differences=[]
    with GraphStore.open(db) as store:
        for entry in store.archive.manifest(stats.snapshot):
            view=file_view(store,entry)
            records=view.get("facts",[])
            exp=expect.get(entry.path,dict(callables=[],types=[],parameters=[],calls=[]))
            for key,kind in (("callables","callable"),("parameters","parameter"),("types","type")):
                expected=[(entry.path,name) for name in exp[key]]
                actual=[(entry.path,f["name"]) for f in records if f["kind"]==kind]
                populations[key][0].extend(expected);populations[key][1].extend(actual)
                if Counter(expected)!=Counter(actual):
                    differences.append([entry.path,key,expected,actual])
            for site in exp["calls"]:
                populations["sites"][0].append((entry.path,*site[:2]))
                populations["relationships"][0].append((entry.path,*site))
            for f in records:
                if f["kind"]!="call":
                    continue
                site=(entry.path,f["start"],f["end"])
                populations["sites"][1].append(site)
                ev=f["evidence"]
                if ev["outcome"]=="internal":
                    populations["relationships"][1].append((*site,ev["target_path"],ev["target_name"].rsplit(".",1)[-1]))
        report=audit(store,root)
    out.mkdir(exist_ok=True,parents=True)
    (out/(lang+".json")).write_text(json.dumps(dict(commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip(),
        manifest_sha256=sha256(manifest.encode()).hexdigest(),metrics={k:metrics(*v) for k,v in populations.items()},
        differences=differences,audit=report,environment=environment()),indent=1)+"\n")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("work",type=Path,help="new scratch directory")
    p.add_argument("--output",type=Path,default=Path("reports/stage01/controlled"))
    a=p.parse_args();a.work.mkdir(exist_ok=False,parents=True)
    for language in EXT:
        evaluate(a.work,a.output,language)
