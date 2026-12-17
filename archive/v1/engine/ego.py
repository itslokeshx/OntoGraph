"""Deterministic, two-hop candidate graph with labels supplied separately."""

from collections import defaultdict
from engine.features import ontology


def build_ego(database, ranking, seed_k=10, cap=300):
    if not 0 < seed_k <= cap <= 300:
        raise ValueError("Expected 0 < seed_k <= cap <= 300")
    scores = {row["path"]: row["score"] for row in ranking["files"]}
    with ontology(database) as db:
        snap = db.execute("SELECT value FROM meta WHERE key='snapshot'").fetchone()[0]
        if ranking["snapshot"] != snap:
            raise ValueError("Ranking and ontology snapshots differ")
        nodes = {}
        files = {}
        for nid, path, kind, name, start, end, digest in db.execute("""
                SELECT n.id,f.path,n.type,n.qualified_name,n.start_byte,n.end_byte,f.sha256
                FROM nodes n JOIN files f ON f.id=n.file_id"""):
            nodes[nid] = (path, kind, name, start or 0, end or 0, digest)
            if kind == "File":
                files[path] = nid
        edges = list(
            db.execute(
                "SELECT src,dst,type,weight,confidence,tier FROM edges WHERE confidence>=0.5"
            )
        )
    adjacency = defaultdict(list)
    for a, b, kind, weight, confidence, tier in edges:
        adjacency[a].append((b, weight * confidence))
    seeds = [files[p] for p in list(scores)[:seed_k] if p in files]
    seen = {n: (0, scores[nodes[n][0]]) for n in seeds}
    frontier = set(seeds)
    for hop in (1, 2):
        following = {}
        for n in frontier:
            for dst, strength in adjacency[n]:
                if dst not in seen:
                    score = strength * seen[n][1] / max(1, len(adjacency[n])) ** 0.5
                    following[dst] = max(score, following.get(dst, 0))
        seen.update({n: (hop, s) for n, s in following.items()})
        frontier = set(following)
    ordered = sorted(seen, key=lambda n: (seen[n][0], -seen[n][1], nodes[n]))
    selected = {}
    for n in ordered:
        parent = files[nodes[n][0]]
        group = [i for i in dict.fromkeys((parent, n)) if i not in selected]
        if len(selected) + len(group) <= cap:
            for i in group:
                selected[i] = len(selected)
    rows = []
    for n, i in selected.items():
        p, k, name, start, end, digest = nodes[n]
        hop, strength = seen.get(n, (None, 0))
        rows.append(
            dict(
                id=i,
                path=p,
                type=k,
                symbol=name,
                span=[start, end],
                parent=selected[files[p]],
                seed=n in seeds,
                hop=hop,
                relevance=scores.get(p, 0),
                strength=strength,
                embedding_ref=[p, digest],
            )
        )
    relations = sorted(
        (
            [selected[a], selected[b], k, w, c, t]
            for a, b, k, w, c, t in edges
            if a in selected and b in selected
        ),
        key=lambda row: tuple(row[:3]),
    )
    return {"version": 1, "snapshot": snap, "nodes": rows, "relations": relations}, {
        "seeds": [nodes[n][0] for n in seeds],
        "before_cap": sorted({nodes[n][0] for n in seen}),
        "after_cap": sorted({nodes[n][0] for n in selected}),
    }
