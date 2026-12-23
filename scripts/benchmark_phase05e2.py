import hashlib
import json
import math
import resource
import statistics
import sys
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from ontograph.api import SyncOptions, pin_snapshot, sync
from ontograph.mcp import handlers
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import LocateBugArgs

DATA = Path(__file__).resolve().parents[1] / "eval/phase05e2"
DENSE = (
    "tags created by one organization occasionally appear in another organization's "
    "data cross-organization tenant isolation leak tag"
)


def stats(values):
    return [
        len(values),
        round(statistics.median(values), 3),
        round(sorted(values)[math.ceil(len(values) * 0.95) - 1], 3),
        round(max(values), 3),
    ]


def bench(root, cache, query, mode):
    start = time.perf_counter()
    report = sync(root, SyncOptions(cache_dir=cache))
    out = {
        "index_ms": round((time.perf_counter() - start) * 1000, 2),
        "files": report.indexed_files,
    }
    with pin_snapshot(root, cache_dir=cache) as snap:
        out.update(
            nodes=snap.graph.node_count,
            edges=snap.graph.canonical_edge_count,
            source_bytes=snap.conn.execute("SELECT sum(size) FROM files").fetchone()[0],
        )
        out["plan"] = [
            r[3]
            for r in snap.conn.execute(
                "EXPLAIN QUERY PLAN SELECT n.short_name FROM files f "
                "JOIN nodes n ON n.file_id=f.file_id WHERE f.path=? AND +n.kind=?",
                ("x", 1),
            )
        ]
    state = MCPAppState(MCPServerConfig(workspace=root, cache_dir=cache))
    engine = state.get_bug_engine()
    rank = engine.rank
    retrieve = engine._retrieval.retrieve
    bundle = handlers._build_bug_evidence_bundle
    pack = handlers.pack_bug_localization
    times = defaultdict(list)
    frozen = []

    def measured_rank(inputs, **kwargs):
        frozen[:] = [inputs]
        scores, meta = rank(inputs, **kwargs)
        times["rank"].append(meta.ranking_ms)
        times["load"].append(meta.weights_load_ms)
        return scores, meta

    def measured_retrieve(req, **kwargs):
        result = retrieve(replace(req, emit_receipt=True), **kwargs)
        if result[0].receipt:
            for stage, ms in result[0].receipt.stage_timings_ms.items():
                times[stage].append(ms)
        return result

    def timed(name, fn):
        def wrapper(*args, **kwargs):
            t = time.perf_counter()
            result = fn(*args, **kwargs)
            times[name].append(1000 * (time.perf_counter() - t))
            return result

        return wrapper

    engine.rank = measured_rank
    engine._retrieval.retrieve = measured_retrieve
    handlers._build_bug_evidence_bundle = timed("bundle", bundle)
    handlers.pack_bug_localization = timed("pack", pack)
    args = LocateBugArgs(query=query, mode=mode)

    def run(_):
        start = time.perf_counter()
        res = handlers.handle_locate_bug(state, args, protocol_version="2026-07-28")
        elapsed = 1000 * (time.perf_counter() - start)
        doc = res.structured_content
        assert not res.is_error and doc["st"] in ("OK", "WEAK_EVIDENCE", "NO_MATCH")
        assert doc["tok"]["b"] <= doc["tok"]["bcap"]
        return elapsed, doc

    try:
        cold, doc = run(0)
        out.update(
            cold_ms=round(cold, 3),
            cold_stages={k: v[-1] for k, v in times.items()},
            pool=doc.get("pool"),
            size=doc["tok"]["b"],
            ranker=doc.get("ranker"),
            status=doc["st"],
        )
        times.clear()
        out["warm"] = stats([run(i)[0] for i in range(30)])
        out["stages"] = {k: stats(v) for k, v in times.items()}
        engine.rank = rank
        engine._retrieval.retrieve = retrieve
        handlers._build_bug_evidence_bundle = bundle
        handlers.pack_bug_localization = pack
        out["peak_mib"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2)
        out["concurrent"] = {}
        for n in (1, 4, 8):
            with ThreadPoolExecutor(n) as executor:
                out["concurrent"][n] = stats(
                    [elapsed for elapsed, _ in executor.map(run, range(n))]
                )
        out["modes"] = {}
        for requested in ("light", "fast", "graph", "auto"):
            scores, meta = rank(frozen[0], mode=requested)
            out["modes"][requested] = [
                meta.actual_ranker,
                meta.selection_reason,
                meta.degraded,
                hashlib.sha256(scores.tobytes()).hexdigest(),
            ]
        out["pool_digest"] = hashlib.sha256(json.dumps(frozen[0].paths).encode()).hexdigest()
        return out
    finally:
        state.close()


if __name__ == "__main__":
    cases = json.loads((DATA / "queries.json").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        kind = sys.argv[2]
        query = {
            "dense": DENSE,
            "ordinary": cases["G2-2"]["query"],
            "empty": "fzwmxtplol",
            "sparse": "api.processBatch",
            "ambiguous": "processBatch",
        }[kind]
        print(
            json.dumps(
                bench(
                    Path(sys.argv[1]), Path(tmp), query, "auto" if kind == "ordinary" else "light"
                )
            )
        )
