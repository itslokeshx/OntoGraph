"""Hybrid retrieval over a pinned, read-only feature snapshot."""

from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import sqlite3

import numpy as np

from engine.diagnostics import parse_diagnostics
from engine.features import MiniLM, ontology, pagerank, sidecar, synchronize, terms


def normalize(scores):
    if not scores:
        return {}
    low, high = min(scores.values()), max(scores.values())
    if high == low:
        return dict.fromkeys(scores, 1.0) if len(scores) == 1 and high > 0 else {}
    return {p: (v - low) / (high - low) for p, v in scores.items()}


@dataclass
class RepoContext:
    database: Path
    encoder: object
    active_files: tuple = ()
    fusion: str = "weighted"
    variant: str = "graph"
    pooling: str = "max"

    @classmethod
    def prepare(cls, database, encoder=None, **options):
        encoder = encoder or MiniLM()
        synchronize(database, encoder)
        return cls(Path(database), encoder, **options)


def rank(repo_context, issue_text, top_k=10, *, detail="compact"):
    ctx = repo_context
    if top_k < 0 or detail not in {"compact", "evidence", "diagnostic"}:
        raise ValueError("Invalid result options")
    if (
        ctx.fusion not in {"rrf", "weighted"}
        or ctx.variant
        not in {"bm25", "semantic", "hybrid", "global", "personalized", "graph"}
        or ctx.pooling not in {"max", "mean"}
    ):
        raise ValueError("Unknown ranking configuration")
    with (
        ontology(ctx.database) as graph,
        closing(
            sqlite3.connect(sidecar(ctx.database).as_uri() + "?mode=ro", uri=True)
        ) as cache,
    ):
        cache.execute("BEGIN")
        meta = dict(cache.execute("SELECT k,v FROM metadata"))
        snapshot = meta["snapshot"]
        import json

        if json.loads(meta["identity"])[-1] != ctx.encoder.config:
            raise ValueError("Feature model configuration mismatch")
        if (
            graph.execute("SELECT value FROM meta WHERE key='snapshot'").fetchone()[0]
            != snapshot
        ):
            raise ValueError("Feature cache is stale; synchronize this snapshot first")
        paths = [r[0] for r in cache.execute("SELECT path FROM docs ORDER BY path")]
        query_terms = sorted(set(terms(issue_text)))
        signals = {}
        if query_terms and ctx.variant != "semantic":
            expr = " OR ".join('"' + word + '"' for word in query_terms)
            signals["lexical"] = {
                p: -score
                for p, score in cache.execute(
                    "SELECT path,bm25(postings,0,8,5,1) FROM postings WHERE postings MATCH ?",
                    (expr,),
                )
            }
        if query_terms and ctx.variant != "bm25":
            q = ctx.encoder.query(issue_text)
            sem = {}
            for p, data in cache.execute(
                "SELECT path,embedding FROM docs ORDER BY path"
            ):
                chunks = np.frombuffer(data, dtype="<f4").reshape(-1, 384)
                similarities = chunks @ q
                sem[p] = float(
                    similarities.max() if ctx.pooling == "max" else similarities.mean()
                )
            if max(sem.values(), default=0) >= 0.25:
                signals["semantic"] = sem
        mentions, frame = parse_diagnostics(issue_text)
        diagnostics = {p: 1.0 for p in ctx.active_files if p in paths}
        for item in mentions:
            if not item.raw_path:
                continue
            raw = item.raw_path.replace("\\", "/")
            matches = (
                [raw]
                if raw in paths
                else [
                    p for p in paths if raw.endswith("/" + p) or p.endswith("/" + raw)
                ]
            )
            if len(matches) == 1:
                score = (
                    1.0
                    if item.source_kind
                    in {
                        "python_traceback",
                        "js_stack",
                        "java_exception",
                        "native_frame",
                    }
                    else 0.65
                )
                diagnostics[matches[0]] = max(score, diagnostics.get(matches[0], 0))
        if ctx.variant in {"global", "personalized", "graph"} and diagnostics:
            signals["diagnostic"] = diagnostics
        weights = {"lexical": 1.0, "semantic": 0.8, "diagnostic": 1.8, "graph": 0.45}

        def fuse():
            result = defaultdict(float)
            for name, raw_scores in signals.items():
                if name in {"lexical", "diagnostic"} and raw_scores:
                    peak = max(raw_scores.values())
                    scaled = (
                        {p: v / peak for p, v in raw_scores.items()} if peak else {}
                    )
                else:
                    scaled = normalize(raw_scores)
                ordered = sorted(
                    (p for p in scaled if scaled[p] > 0), key=lambda p: (-scaled[p], p)
                )
                for i, p in enumerate(ordered):
                    result[p] += weights[name] * (
                        1 / (60 + i + 1) if ctx.fusion == "rrf" else scaled[p]
                    )
            return result

        score = fuse()
        if score and ctx.variant in {"global", "personalized", "graph"}:
            seeds = sorted(score, key=lambda p: (-score[p], p))[:10]
            if ctx.variant == "global":
                signals["graph"] = {
                    p: v
                    for p, v in cache.execute("SELECT path,score FROM centrality")
                    if p in score
                }
            else:
                links = list(
                    cache.execute(
                        "SELECT src,dst,weight FROM links ORDER BY src,dst,kind"
                    )
                )
                signals["graph"] = pagerank(
                    paths,
                    links,
                    {p: score[p] for p in seeds},
                    iterations=2 if ctx.variant == "graph" else 30,
                )
            score = fuse()
        rows = []
        for p in sorted(score, key=lambda p: (-score[p], p))[:top_k]:
            row = {"path": p, "score": round(score[p], 8)}
            if detail != "compact":
                exact = [
                    dict(symbol=q, span=[a, b])
                    for q, a, b in graph.execute(
                        "SELECT n.qualified_name,n.start_byte,n.end_byte FROM nodes n JOIN files f ON n.file_id=f.id "
                        "WHERE f.path=? AND n.type!='File' ORDER BY n.start_byte,n.qualified_name",
                        (p,),
                    )
                    if q.casefold() in issue_text.casefold() and q
                ]
                if exact:
                    row["symbols"] = exact
                row["signals"] = {
                    k: round(v[p], 6) for k, v in signals.items() if p in v
                }
            rows.append(row)
        out = {
            "snapshot": snapshot,
            "status": "ranked" if score else "low_evidence",
            "files": rows,
        }
        if detail == "diagnostic":
            out.update(
                traceback=frame,
                variant=ctx.variant,
                fusion=ctx.fusion,
                pooling=ctx.pooling,
            )
        return out
