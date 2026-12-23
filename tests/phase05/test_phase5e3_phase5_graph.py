from __future__ import annotations

import math
from pathlib import Path

from ontograph.api import IndexPolicy, SyncOptions, pin_snapshot, sync


def _make_repo(tmp_path: Path, name: str, files: dict[str, str]) -> tuple[Path, Path]:
    repo = tmp_path / name
    cache = tmp_path / f"{name}_cache"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    return repo, cache


def test_five_node_ppr_diagnostic_and_logger_hub_behavior() -> None:
    from ontograph.context_packing.graph_evidence import run_local_ppr

    nodes = [10, 20, 30, 40, 50]
    seeds = {10: 0.5, 20: 0.5}

    edges_both = [
        (10, 30, 1.0),
        (10, 40, 1.0),
        (20, 30, 1.0),
        (20, 50, 1.0),
    ]
    res_both = run_local_ppr(nodes, edges_both, seeds, damping=0.75, max_iters=12, tol=1e-5)
    assert math.isclose(sum(res_both.scores.values()), 1.0, abs_tol=1e-6)
    assert all(math.isfinite(v) for v in res_both.scores.values())
    assert math.isclose(res_both.scores[30], 0.2075, abs_tol=5e-3)
    assert math.isclose(res_both.scores[40], 0.10375, abs_tol=5e-3)
    assert math.isclose(res_both.scores[50], 0.10375, abs_tol=5e-3)
    assert res_both.scores[10] > res_both.scores[30]
    assert res_both.scores[30] > res_both.scores[40]

    edges_missing = [
        (10, 30, 1.0),
        (10, 40, 1.0),
        (20, 50, 1.0),
    ]
    res_miss = run_local_ppr(nodes, edges_missing, seeds, damping=0.75, max_iters=12, tol=1e-5)
    assert math.isclose(sum(res_miss.scores.values()), 1.0, abs_tol=1e-6)
    assert math.isclose(res_miss.scores[50], 0.2075, abs_tol=5e-3)
    assert math.isclose(res_miss.scores[30], 0.10375, abs_tol=5e-3)
    assert res_miss.scores[50] > res_miss.scores[30]

    damped_logger_edges = [
        (10, 30, 1.0 / math.sqrt(500.0)),
        (10, 40, 1.0 / math.sqrt(4.0)),
        (20, 30, 1.0 / math.sqrt(500.0)),
        (20, 50, 1.0 / math.sqrt(4.0)),
    ]
    res_hub = run_local_ppr(nodes, damped_logger_edges, seeds, damping=0.75, max_iters=12, tol=1e-5)
    assert res_hub.scores[40] > res_hub.scores[30]
    assert res_hub.scores[50] > res_hub.scores[30]


def test_graph_evidence_topologies_cycle_hub_disconnected_and_short_names(tmp_path: Path) -> None:
    from ontograph.context_packing.graph_evidence import collect_graph_evidence

    files = {
        "pkg/entry.py": (
            "from pkg.mid import bridge_call\n"
            "from pkg.logger import log_event\n\n"
            "def entry_handler(req):\n"
            "    log_event('start')\n"
            "    return bridge_call(req)\n"
        ),
        "pkg/mid.py": (
            "from pkg.leaf import apply_mutation\n"
            "from pkg.logger import log_event\n\n"
            "def bridge_call(req):\n"
            "    log_event('mid')\n"
            "    return apply_mutation(req)\n"
        ),
        "pkg/leaf.py": (
            "def apply_mutation(req):\n"
            "    req['mutated'] = True\n"
            "    return req\n"
        ),
        "pkg/logger.py": (
            "def log_event(msg):\n"
            "    return msg\n"
        ),
        "pkg/isolated.py": (
            "def orphan_fn(x):\n"
            "    return x + 1\n"
        ),
        "pkg/cycle.py": (
            "def cyc_a(n):\n"
            "    return cyc_b(n - 1) if n > 0 else 0\n\n"
            "def cyc_b(n):\n"
            "    return cyc_a(n - 1) if n > 0 else 0\n"
        ),
        "pkg/dup_a.py": "def run(x):\n    return x + 1\n",
        "pkg/dup_b.py": "def run(x):\n    return x * 2\n",
        "tests/test_entry.py": (
            "from pkg.entry import entry_handler\n\n"
            "def test_entry():\n"
            "    assert entry_handler({})\n"
        ),
    }
    for i in range(12):
        files[f"pkg/caller_{i}.py"] = (
            f"from pkg.logger import log_event\ndef c_{i}():\n    return log_event('{i}')\n"
        )
    repo, cache = _make_repo(tmp_path, "p5_graph", files)
    with pin_snapshot(repo, cache_dir=cache) as snap:
        row_e = snap.conn.execute(
            "SELECT node_id FROM nodes WHERE qualname = 'entry_handler' LIMIT 1"
        ).fetchone()
        assert row_e is not None
        seed_id = int(row_e[0])

        variants = {}
        for mode in ("one_hop", "typed_bfs", "local_ppr", "none"):
            variants[mode] = collect_graph_evidence(
                snap,
                seed_node_ids=[seed_id],
                query_terms={"entry", "mutation", "bridge"},
                pool_paths={"pkg/entry.py", "pkg/mid.py", "pkg/leaf.py"},
                mode=mode,
            )

        assert variants["none"].edges == ()
        assert variants["none"].ranked_nodes == ()
        assert variants["typed_bfs"].edges_examined >= len(variants["typed_bfs"].edges)
        assert variants["local_ppr"].edges_examined == variants["typed_bfs"].edges_examined
        assert any(n.path == "pkg/leaf.py" for n in variants["typed_bfs"].ranked_nodes)
        assert any(n.path == "pkg/leaf.py" for n in variants["local_ppr"].ranked_nodes)
        assert not any(
            n.path == "tests/test_entry.py" for n in variants["typed_bfs"].ranked_nodes
        )

        row_iso = snap.conn.execute(
            "SELECT node_id FROM nodes WHERE qualname = 'orphan_fn' LIMIT 1"
        ).fetchone()
        assert row_iso is not None
        iso_res = collect_graph_evidence(
            snap,
            seed_node_ids=[int(row_iso[0])],
            query_terms={"orphan"},
            pool_paths={"pkg/isolated.py"},
            mode="local_ppr",
        )
        assert iso_res.edges == ()

        row_cyc = snap.conn.execute(
            "SELECT node_id FROM nodes WHERE qualname = 'cyc_a' LIMIT 1"
        ).fetchone()
        assert row_cyc is not None
        cyc_res = collect_graph_evidence(
            snap,
            seed_node_ids=[int(row_cyc[0])],
            query_terms={"cyc"},
            pool_paths={"pkg/cycle.py"},
            mode="local_ppr",
        )
        assert all(math.isfinite(n.score) for n in cyc_res.ranked_nodes)
        assert any(e[3] == "cyc_b" for e in cyc_res.edges)
