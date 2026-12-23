import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

from ontograph.api import SyncOptions, pin_snapshot, sync
from ontograph.context_packing.selection import query_identifiers, select_spans
from ontograph.retrieval.lexical import tokenize_query_terms

DATA = Path(__file__).resolve().parents[1] / "eval/phase05e2"


def main(repo, cache):
    t = time.perf_counter()
    sync(repo, SyncOptions(cache_dir=cache))
    out = {"index_ms": round(1000 * (time.perf_counter() - t), 2), "runs": []}
    with pin_snapshot(repo, cache_dir=cache) as snap:
        for key, case in json.loads((DATA / "queries.json").read_text()).items():
            q = case["query"]
            terms = tokenize_query_terms(q)
            durations = []
            for _ in range(31):
                metrics = {}
                t = time.perf_counter()
                choices = select_spans(
                    snap,
                    case["paths"],
                    {v.lower() for v in terms},
                    {},
                    identifiers=query_identifiers(q),
                    metrics=metrics,
                )
                best = choices[0]
                best.render(3500)
                durations.append(round((time.perf_counter() - t) * 1000, 3))
            samples = sorted(durations[1:])
            out["runs"].append(
                dict(
                    id=key,
                    path=best.path,
                    symbol=best.name,
                    span=[best.start, best.end],
                    first=durations[0],
                    n=len(samples),
                    median=statistics.median(samples),
                    p95=samples[28],
                    maximum=max(samples),
                    **metrics,
                )
            )
    print(json.dumps(out))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        main(Path(sys.argv[1]), Path(tmp))
