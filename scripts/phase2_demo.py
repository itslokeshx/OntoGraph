import argparse
import json
from pathlib import Path
import resource
import subprocess
import time

from engine.ego import build_ego
from engine.features import MiniLM, ontology, sidecar
from engine.ranker import RepoContext, rank
from eval.phase2_audit import audit_graph
from indexer.indexer import index_repo


def main():
    parser = argparse.ArgumentParser(
        description="Run the pinned React and Express retrieval demo"
    )
    parser.add_argument("project", type=Path)
    parser.add_argument("database", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    project, db = args.project.resolve(), args.database.resolve()
    if db.is_relative_to(project) or args.output.resolve().is_relative_to(project):
        parser.error("Store the database and report outside the demo checkout")
    sha = subprocess.check_output(
        ["git", "-C", str(project), "rev-parse", "HEAD"], text=True
    ).strip()
    if sha != "0729f68ac220f7cda4ad09c5693dba11d7c532c6" or subprocess.check_output(
        ["git", "-C", str(project), "status", "--porcelain", "--ignored"], text=True
    ):
        parser.error("Check out the clean pinned demo revision")
    started = time.perf_counter()
    stats = index_repo(project, db, base_commit=sha, mine_cochange=False)
    index_time = time.perf_counter() - started
    encoder = MiniLM()
    started = time.perf_counter()
    ctx = RepoContext.prepare(db, encoder, fusion="rrf", variant="graph")
    sync_time = time.perf_counter() - started
    with ontology(db) as sql:
        bridges = sql.execute("""SELECT DISTINCT a.path,b.path,e.confidence
                                FROM edges e JOIN nodes n ON n.id=e.src
                                JOIN nodes m ON m.id=e.dst JOIN files a ON a.id=n.file_id
                                JOIN files b ON b.id=m.file_id WHERE e.type='FETCHES_API_ROUTE'
                                ORDER BY a.path,b.path""").fetchall()
    queries = [
        (
            "A payment fails after pressing the final button in the new transaction form",
            [
                "src/components/TransactionCreateStepThree.tsx",
                "src/machines/createTransactionMachine.ts",
                "backend/transaction-routes.ts",
            ],
        ),
        (
            "A correct username and password no longer signs me in",
            ["src/machines/authMachine.ts", "backend/auth.ts"],
        ),
        (
            "Transaction detail screen never loads the selected payment",
            [
                "src/machines/transactionDetailMachine.ts",
                "backend/transaction-routes.ts",
            ],
        ),
    ]
    rows = []
    for text, expected in queries:
        start = time.perf_counter()
        result = rank(ctx, text, 300, detail="diagnostic")
        elapsed = time.perf_counter() - start
        graph, coverage = build_ego(db, result)
        audit_graph(graph)
        ranks = {r["path"]: i for i, r in enumerate(result["files"], 1)}
        rows.append(
            dict(
                query=text,
                expected=expected,
                top_10=result["files"][:10],
                expected_rank={p: ranks.get(p) for p in expected},
                graph_expected=sorted(
                    set(expected).intersection(coverage["after_cap"])
                ),
                graph_nodes=len(graph["nodes"]),
                latency_seconds=elapsed,
            )
        )
    out = dict(
        repo="cypress-io/cypress-realworld-app",
        base=sha,
        preserved_sources=stats.sources_preserved,
        index_seconds=index_time,
        sync_seconds=sync_time,
        route_edges=bridges,
        cache_bytes=sidecar(db).stat().st_size,
        peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        configuration="graph/rrf/max",
        queries=rows,
    )
    args.output.write_text(json.dumps(out, indent=2) + "\n")


if __name__ == "__main__":
    main()
