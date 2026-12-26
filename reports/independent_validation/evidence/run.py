import ast
import csv
import dataclasses as dc
import hashlib
import json
import statistics as st
import time
from pathlib import Path

from ontograph.inference.engine import InferenceConfig, InferenceEngine, deterministic_rank_order

base = Path(__file__).resolve().parent
repo = Path("django-5.2").resolve()


class Capture(InferenceEngine):
    def rank(self, inputs, **kw):
        self.pool = inputs
        return super().rank(inputs, **kw)


e = Capture(InferenceConfig(model_root=Path("OntoGraph-main/artifacts/models").resolve()))
tasks = (base / "tasks.txt").read_text(encoding="utf-8").encode("utf-8")
assert (
    hashlib.sha256(tasks).hexdigest()
    == "815bf02f07a248afc375a35ad7addab581f4d0499e1dba636d991fec47a8371e"
)
rows = []
raw = []
snap = set()
for i, line in enumerate(tasks.decode().splitlines(), 1):
    q, f, s = line.split("|")
    target = "django/" + f
    tree = ast.parse((repo / target).read_text(encoding="utf-8").encode("utf-8"))
    ln = [n.lineno for n in ast.walk(tree) if getattr(n, "name", "") == s]
    assert ln
    res = e.locate(repo, query=q, mode="graph", cache_dir=Path("dcache").resolve(), limit=10)
    p = e.pool
    assert p.paths and res.ranking.actual_ranker == "compact_gnn", res
    snap.add(res.snapshot_id)
    assert len(snap) == 1
    stripped = dc.replace(
        p,
        **{k: getattr(p, k)[:0].copy() for k in ("edge_src", "edge_dst", "edge_rel", "edge_conf")},
    )
    row = dict(
        id=i,
        target=target,
        symbol=s,
        lines=str(ln),
        pool=len(p.paths),
        edges=len(p.edge_src),
        present=int(target in p.paths),
        status=res.retrieval_status,
        warnings=str(res.degraded_reasons),
    )
    detail = dict(q=q, snapshot=res.snapshot_id, pool=list(p.paths), ranks={}, timings={})
    modes = ["light", "graph", "noedges"]
    for rep in range(3):
        a = (i + rep) % 3
        for name in modes[a:] + modes[:a]:
            start = time.perf_counter()
            scores, meta = e.rank(
                stripped if name == "noedges" else p, mode="light" if name == "light" else "graph"
            )
            elapsed = (time.perf_counter() - start) * 1000
            assert (
                meta.actual_ranker == ("light_c1" if name == "light" else "compact_gnn")
                and not meta.degraded
            )
            paths = [p.paths[j] for j in deterministic_rank_order(scores)]
            if name == "graph":
                assert paths[:10] == [c.path for c in res.candidates]
            assert detail["ranks"].setdefault(name, paths) == paths
            detail["timings"].setdefault(name, []).append(elapsed)
            row[name] = paths.index(target) + 1 if target in paths else 0
    for name in modes:
        row[name + "_ms"] = round(st.median(detail["timings"][name]), 4)
    rows.append(row)
    raw.append(detail)
    print(i, row["edges"], *[row[x] for x in modes], flush=True)
with open(base / "results.csv", "w", newline="") as out:
    w = csv.DictWriter(out, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
(base / "raw.json").write_text(json.dumps(raw))
for name in modes:
    r = [x[name] for x in rows]
    print(
        name,
        [sum(0 < v <= k for v in r) for k in [1, 5, 10]],
        sum(1 / v for v in r if 0 < v <= 10) / len(r),
        st.median(x[name + "_ms"] for x in rows),
    )
