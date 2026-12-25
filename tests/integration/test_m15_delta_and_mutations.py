"""M15 integration tests: ChangePlan, SQL/OGCSR locality invariants, and all 17 mutation rows."""

from __future__ import annotations

import os
import random
import shutil
import subprocess
import time
from pathlib import Path

from ontograph.config import DEFAULT_EXCLUDED_DIRS, IndexPolicy
from ontograph.graph.ontology import RelationFamily
from ontograph.index.incremental import canonical_dump
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.snapshots import pin_snapshot
from ontograph.storage.fts import search_fts


def _assert_inc_equals_fresh(
    repo: Path, inc_cache: Path, tmp_fresh: Path, pol: IndexPolicy
) -> None:
    if tmp_fresh.exists():
        shutil.rmtree(tmp_fresh)
    sync_workspace(repo, SyncOptions(cache_dir=tmp_fresh, policy=pol, force=True))
    with (
        pin_snapshot(repo, cache_dir=inc_cache) as s_i,
        pin_snapshot(repo, cache_dir=tmp_fresh) as s_f,
    ):
        assert canonical_dump(s_i.conn, s_i.graph) == canonical_dump(s_f.conn, s_f.graph)


def _node_ids_by_key(repo: Path, cache_dir: Path) -> dict[str, int]:
    with pin_snapshot(repo, cache_dir=cache_dir) as snap:
        return {
            str(r[0]): int(r[1])
            for r in snap.conn.execute("SELECT symbol_key, node_id FROM nodes").fetchall()
        }


def test_m15_change_plan_work_counts_and_zero_churn(tmp_path: Path) -> None:
    """Verify ChangePlan fields, zero no-op work, and zero untouched row churn on body edits."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "src").mkdir()
    for i in range(15):
        (repo / "src" / f"mod_{i}.py").write_text(
            f"def fn_{i}(x):\n    return x + {i}\n",
            encoding="utf-8",
        )
    (repo / "src" / "app.py").write_text(
        "from .mod_0 import fn_0\n\ndef run():\n    return fn_0(111999)\n",
        encoding="utf-8",
    )

    c_inc = tmp_path / "c_inc"
    c_fresh = tmp_path / "c_fresh"
    pol = IndexPolicy(cochange_enabled=False)

    r1 = sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert r1.generation == 1
    assert r1.change_plan is not None
    assert r1.change_plan["full_rebuild_reason"] == "initial_cold_index"

    # Row 1 (baseline): identical re-save / touch -> noop, 0 parser/FTS/resolve/graph work
    st_before = (repo / "src" / "app.py").stat()
    (repo / "src" / "app.py").write_text(
        "from .mod_0 import fn_0\n\ndef run():\n    return fn_0(111999)\n",
        encoding="utf-8",
    )
    os.utime(
        repo / "src" / "app.py",
        ns=(st_before.st_atime_ns + 5_000_000, st_before.st_mtime_ns + 5_000_000),
    )
    r_noop = sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert r_noop.noop is True
    assert r_noop.generation == r1.generation
    assert r_noop.parsed_this_run == 0
    assert r_noop.work_counts["sources_parsed"] == 0
    assert r_noop.work_counts["fts_docs_changed"] == 0
    assert r_noop.work_counts["sql_nodes_touched"] == 0
    assert r_noop.work_counts["sql_edges_touched"] == 0
    assert r_noop.work_counts["graph_bytes_written"] == 0

    before_ids = _node_ids_by_key(repo, c_inc)
    max_id_before = max(before_ids.values())

    # Row 2: same-length literal edit in app.py
    (repo / "src" / "app.py").write_text(
        "from .mod_0 import fn_0\n\ndef run():\n    return fn_0(222888)\n",
        encoding="utf-8",
    )
    r_edit = sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert r_edit.noop is False
    assert r_edit.generation == 2
    assert r_edit.parsed_this_run == 1
    assert r_edit.change_plan is not None
    assert r_edit.change_plan["full_rebuild_reason"] is None
    assert r_edit.change_plan["changed_paths"] == ("src/app.py",)
    assert r_edit.work_counts["sql_nodes_deleted"] == 0
    assert r_edit.work_counts["sql_nodes_inserted"] == 0
    assert r_edit.work_counts["sql_edges_deleted"] == 0
    assert r_edit.work_counts["sql_edges_inserted"] == 0
    assert r_edit.work_counts["sql_fts_touched"] == 1
    assert r_edit.work_counts["payload_reused"] == 1
    assert r_edit.work_counts["graph_bytes_written"] == 0

    after_ids = _node_ids_by_key(repo, c_inc)
    assert max(after_ids.values()) == max_id_before
    assert after_ids == before_ids

    with pin_snapshot(repo, cache_dir=c_inc) as snap:
        assert search_fts(snap.conn, "111999", snapshot_id=snap.snapshot_id) == []
        hits = search_fts(snap.conn, "222888", snapshot_id=snap.snapshot_id)
        assert len(hits) == 1 and hits[0].path == "src/app.py"

    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol)


def test_m15_comments_call_sites_shadowing_and_ambiguity(tmp_path: Path) -> None:
    """Cover M15.3 rows 3, 4, 5, 6, 7, 8, 9 (comments, sites, shadowing, ambiguity, add/del)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "src").mkdir()
    (repo / "src" / "lib.py").write_text(
        "def alpha():\n    return 1\n\ndef beta():\n    return 2\n",
        encoding="utf-8",
    )
    (repo / "src" / "caller.py").write_text(
        "from .lib import alpha, beta\n\n"
        "def main():\n"
        "    x = alpha()\n"
        "    y = alpha()\n"
        "    return x + y\n",
        encoding="utf-8",
    )
    (repo / "src" / "other_caller.py").write_text(
        "from .lib import alpha\n\ndef other():\n    return alpha()\n",
        encoding="utf-8",
    )
    (repo / "src" / "bare_user.py").write_text(
        "def run_bare():\n    return uniqueGlobTarget()\n",
        encoding="utf-8",
    )
    (repo / "src" / "target1.py").write_text(
        "def uniqueGlobTarget():\n    return 10\n",
        encoding="utf-8",
    )
    (repo / "src" / "missing_imp.py").write_text(
        "from .later_mod import later_fn\n\ndef call_later():\n    return later_fn()\n",
        encoding="utf-8",
    )

    c_inc = tmp_path / "c_inc"
    c_fresh = tmp_path / "c_fresh"
    pol = IndexPolicy(cochange_enabled=False)
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))

    with pin_snapshot(repo, cache_dir=c_inc) as s1:
        r_alpha_id = s1.conn.execute(
            "SELECT node_id FROM nodes WHERE symbol_key = ?",
            ("sym:src/lib.py:alpha:function",),
        ).fetchone()[0]
        edge_row = s1.conn.execute(
            "SELECT metadata_json FROM edges WHERE edge_key = ?",
            ("calls:sym:src/caller.py:main:function->sym:src/lib.py:alpha:function",),
        ).fetchone()
        assert '"support_count": 2' in edge_row[0]

    # Row 3: add comments before exported alpha() -> shifts lines, preserves node_id & caller edges
    (repo / "src" / "lib.py").write_text(
        "# c1\n# c2\n# c3\n"
        "def alpha():\n    return 1\n\ndef beta():\n    return 2\n",
        encoding="utf-8",
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    with pin_snapshot(repo, cache_dir=c_inc) as s2:
        row_a = s2.conn.execute(
            "SELECT node_id, line_start FROM nodes WHERE symbol_key = ?",
            ("sym:src/lib.py:alpha:function",),
        ).fetchone()
        assert int(row_a[0]) == int(r_alpha_id)
        assert int(row_a[1]) == 4
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol)

    # Row 5: delete one of two identical call sites in main() -> support_count 2->1, edge survives
    (repo / "src" / "caller.py").write_text(
        "from .lib import alpha, beta\n\n"
        "def main():\n"
        "    x = alpha()\n"
        "    return x\n",
        encoding="utf-8",
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    with pin_snapshot(repo, cache_dir=c_inc) as s3:
        edge_row = s3.conn.execute(
            "SELECT metadata_json FROM edges WHERE edge_key = ?",
            ("calls:sym:src/caller.py:main:function->sym:src/lib.py:alpha:function",),
        ).fetchone()
        assert '"support_count": 1' in edge_row[0]
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol)

    # Row 4: replace remaining alpha() in main() with beta() -> alpha edge removed from main(),
    # beta() added to main(), other_caller->alpha preserved!
    (repo / "src" / "caller.py").write_text(
        "from .lib import alpha, beta\n\n"
        "def main():\n"
        "    x = beta()\n"
        "    return x\n",
        encoding="utf-8",
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    with pin_snapshot(repo, cache_dir=c_inc) as s4:
        assert (
            s4.conn.execute(
                "SELECT COUNT(*) FROM edges WHERE edge_key = ?",
                ("calls:sym:src/caller.py:main:function->sym:src/lib.py:alpha:function",),
            ).fetchone()[0]
            == 0
        )
        assert (
            s4.conn.execute(
                "SELECT COUNT(*) FROM edges WHERE edge_key = ?",
                ("calls:sym:src/caller.py:main:function->sym:src/lib.py:beta:function",),
            ).fetchone()[0]
            == 1
        )
        assert (
            s4.conn.execute(
                "SELECT COUNT(*) FROM edges WHERE edge_key = ?",
                ("calls:sym:src/other_caller.py:other:function->sym:src/lib.py:alpha:function",),
            ).fetchone()[0]
            == 1
        )
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol)

    # Row 7: local definition shadows import only inside inner function scope
    (repo / "src" / "caller.py").write_text(
        "from .lib import alpha, beta\n\n"
        "def outer():\n"
        "    def beta():\n"
        "        return 99\n"
        "    return beta()\n\n"
        "def main():\n"
        "    return beta()\n",
        encoding="utf-8",
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    with pin_snapshot(repo, cache_dir=c_inc) as s5:
        outer_call = s5.conn.execute(
            "SELECT target_key FROM refs WHERE source_file = 'src/caller.py' "
            "AND raw_name = 'beta()' AND line_start = 6",
        ).fetchone()
        main_call = s5.conn.execute(
            "SELECT target_key FROM refs WHERE source_file = 'src/caller.py' "
            "AND raw_name = 'beta()' AND line_start = 9",
        ).fetchone()
        assert outer_call and outer_call[0] == "sym:src/caller.py:outer.beta:function"
        assert main_call and main_call[0] == "sym:src/lib.py:beta:function"
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol)

    # Row 8: adding second matching declaration turns SPECULATIVE unique into AMBIGUOUS
    (repo / "src" / "target2.py").write_text(
        "def uniqueGlobTarget():\n    return 20\n",
        encoding="utf-8",
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    with pin_snapshot(repo, cache_dir=c_inc) as s6:
        st_bare = s6.conn.execute(
            "SELECT resolution_status FROM refs "
            "WHERE source_file = 'src/bare_user.py' AND kind = 'call'"
        ).fetchone()[0]
        assert st_bare == "AMBIGUOUS"
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol)

    # Row 9: create missing module then delete it
    (repo / "src" / "later_mod.py").write_text(
        "def later_fn():\n    return 'xylophonezzz'\n", encoding="utf-8"
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    with pin_snapshot(repo, cache_dir=c_inc) as s7:
        assert (
            s7.conn.execute(
                "SELECT resolution_status FROM refs "
                "WHERE source_file = 'src/missing_imp.py' AND kind = 'call'"
            ).fetchone()[0]
            == "IMPORT_BINDING"
        )
        assert len(search_fts(s7.conn, "xylophonezzz", snapshot_id=s7.snapshot_id)) == 1
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol)

    (repo / "src" / "later_mod.py").unlink()
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    with pin_snapshot(repo, cache_dir=c_inc) as s8:
        assert (
            s8.conn.execute(
                "SELECT resolution_status FROM refs "
                "WHERE source_file = 'src/missing_imp.py' AND kind = 'call'"
            ).fetchone()
            is None
        )
        assert (
            s8.conn.execute(
                "SELECT COUNT(*) FROM edges "
                "WHERE source_file = 'src/missing_imp.py' AND family = ?",
                (int(RelationFamily.CALLS),),
            ).fetchone()[0]
            == 0
        )
        assert search_fts(s8.conn, "xylophonezzz", snapshot_id=s8.snapshot_id) == []
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol)


def test_m15_receiver_barrel_route_policy_and_lifecycle_mutations(tmp_path: Path) -> None:
    """Cover M15.3 rows 6, 10, 11, 12, 13, 15, 16, 17, plus empty repo."""
    repo = tmp_path / "web_repo"
    repo.mkdir()
    (repo / "pkg_a").mkdir()
    (repo / "pkg_b").mkdir()
    (repo / "pkg_a" / "package.json").write_text('{"name":"@ws/a"}', encoding="utf-8")
    (repo / "pkg_b" / "package.json").write_text('{"name":"@ws/b"}', encoding="utf-8")

    # Identical content move test target + typed receiver (Row 6 + Row 10)
    (repo / "pkg_a" / "svc.ts").write_text(
        "export class StoreA { save() { return 1; } }\n"
        "export class StoreB { save() { return 2; } }\n"
        "export function persist(s: StoreA) { return s.save(); }\n",
        encoding="utf-8",
    )
    (repo / "pkg_a" / "helper.ts").write_text(
        "export function crossPkgHelper(x: number) { return x + 42; }\n",
        encoding="utf-8",
    )
    (repo / "pkg_a" / "use_h.ts").write_text(
        "import { crossPkgHelper } from './helper';\nexport const v = crossPkgHelper(1);\n",
        encoding="utf-8",
    )

    # Barrel cycle (Row 11)
    (repo / "pkg_a" / "impl1.ts").write_text(
        "export function act() { return 1; }\n", encoding="utf-8"
    )
    (repo / "pkg_a" / "impl2.ts").write_text(
        "export function act() { return 2; }\n", encoding="utf-8"
    )
    (repo / "pkg_a" / "b1.ts").write_text(
        "export * from './b2';\nexport { act } from './impl1';\n",
        encoding="utf-8",
    )
    (repo / "pkg_a" / "b2.ts").write_text("export * from './b1';\n", encoding="utf-8")
    (repo / "pkg_a" / "consumer.ts").write_text(
        "import { act } from './b2';\nexport function go() { return act(); }\n",
        encoding="utf-8",
    )

    # Express mounted route + client (Row 12)
    (repo / "pkg_b" / "orders.ts").write_text(
        "const router = Router();\n"
        "export function getOrders(req, res) { return res.json([]); }\n"
        "router.get('/orders', getOrders);\n"
        "export default router;\n",
        encoding="utf-8",
    )
    (repo / "pkg_b" / "server.ts").write_text(
        "import express from 'express';\n"
        "import ordersRouter from './orders';\n"
        "const app = express();\n"
        "app.use('/api', ordersRouter);\n",
        encoding="utf-8",
    )
    (repo / "pkg_b" / "client.ts").write_text(
        "export async function loadOrders() { return fetch('/api/orders'); }\n",
        encoding="utf-8",
    )

    # Broken/invalid -> valid -> invalid file (Row 15)
    (repo / "pkg_b" / "flaky.ts").write_text(
        "export function brokenFn( { return ;;; }\n",
        encoding="utf-8",
    )

    c_inc = tmp_path / "c_inc"
    c_fresh = tmp_path / "c_fresh"
    pol = IndexPolicy(cochange_enabled=False)
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol)

    # Row 6: change receiver type StoreA -> StoreB
    (repo / "pkg_a" / "svc.ts").write_text(
        "export class StoreA { save() { return 1; } }\n"
        "export class StoreB { save() { return 2; } }\n"
        "export function persist(s: StoreB) { return s.save(); }\n",
        encoding="utf-8",
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    with pin_snapshot(repo, cache_dir=c_inc) as s_rx:
        assert (
            s_rx.conn.execute(
                "SELECT COUNT(*) FROM edges WHERE edge_key = ?",
                ("calls:sym:pkg_a/svc.ts:persist:function->sym:pkg_a/svc.ts:StoreA.save:method",),
            ).fetchone()[0]
            == 0
        )
        assert (
            s_rx.conn.execute(
                "SELECT COUNT(*) FROM edges WHERE edge_key = ?",
                ("calls:sym:pkg_a/svc.ts:persist:function->sym:pkg_a/svc.ts:StoreB.save:method",),
            ).fetchone()[0]
            == 1
        )
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol)

    # Row 10: move helper.ts identically across packages pkg_a -> pkg_b, reusing CAS
    helper_bytes = (repo / "pkg_a" / "helper.ts").read_bytes()
    (repo / "pkg_b" / "helper.ts").write_bytes(helper_bytes)
    (repo / "pkg_a" / "helper.ts").unlink()
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol)

    # Row 11: barrel export cycle rebind impl1 -> impl2
    (repo / "pkg_a" / "b1.ts").write_text(
        "export * from './b2';\nexport { act } from './impl2';\n",
        encoding="utf-8",
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    with pin_snapshot(repo, cache_dir=c_inc) as s_bar:
        assert (
            s_bar.conn.execute(
                "SELECT target_key FROM refs "
                "WHERE source_file = 'pkg_a/consumer.ts' AND kind = 'call'"
            ).fetchone()[0]
            == "sym:pkg_a/impl2.ts:act:function"
        )
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol)

    # Row 12: route mount prefix & HTTP verb mutation
    (repo / "pkg_b" / "server.ts").write_text(
        "import express from 'express';\n"
        "import ordersRouter from './orders';\n"
        "const app = express();\n"
        "app.use('/v2', ordersRouter);\n",
        encoding="utf-8",
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    with pin_snapshot(repo, cache_dir=c_inc) as s_rt:
        assert (
            s_rt.conn.execute(
                "SELECT resolution_status FROM refs "
                "WHERE source_file = 'pkg_b/client.ts' AND kind = 'http_request'"
            ).fetchone()
            is None
        )
        assert (
            s_rt.conn.execute(
                "SELECT COUNT(*) FROM edges WHERE source_file = 'pkg_b/client.ts' AND family = ?",
                (int(RelationFamily.HTTP_LINK),),
            ).fetchone()[0]
            == 0
        )
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol)

    # Row 15: invalid -> valid -> invalid -> noop
    (repo / "pkg_b" / "flaky.ts").write_text(
        "export function recoveredFn() { return 12345; }\n",
        encoding="utf-8",
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol)

    (repo / "pkg_b" / "flaky.ts").write_text(
        "export function brokenAgain( { return 99999 }\n",
        encoding="utf-8",
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol)
    r_fnoop = sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol))
    assert r_fnoop.noop is True

    # Row 13 + lease protection: hold reader lease while changing ignore policy to exclude pkg_b
    with pin_snapshot(repo, cache_dir=c_inc) as pinned_old:
        pol_ex = IndexPolicy(
            cochange_enabled=False,
            excluded_dirs=DEFAULT_EXCLUDED_DIRS | {"pkg_b"},
        )
        sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol_ex))
        assert pinned_old.read_source("pkg_b/client.ts").text.startswith("export async function")
        _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol_ex)
        with pin_snapshot(repo, cache_dir=c_inc) as s_new:
            assert search_fts(s_new.conn, "loadOrders", snapshot_id=s_new.snapshot_id) == []

    # Row 16: edit, revert, and reapply on pkg_a/svc.ts
    orig_svc = (repo / "pkg_a" / "svc.ts").read_text(encoding="utf-8")
    (repo / "pkg_a" / "svc.ts").write_text(
        orig_svc + "\nexport function extraTmp() { return 7; }\n"
    )
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol_ex))
    (repo / "pkg_a" / "svc.ts").write_text(orig_svc)
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol_ex))
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol_ex)

    # Row 17: concurrent mutation during parse marks freshness='stale'
    def _mutate_during_parse(stage: str) -> None:
        if stage == "before_parse":
            p = repo / "pkg_a" / "svc.ts"
            time.sleep(0.01)
            p.write_text(
                p.read_text(encoding="utf-8") + "\n// concurrent write\n", encoding="utf-8"
            )

    (repo / "pkg_a" / "svc.ts").write_text(
        orig_svc + "\nexport const trig = 1;\n", encoding="utf-8"
    )
    r_stale = sync_workspace(
        repo,
        SyncOptions(cache_dir=c_inc, policy=pol_ex),
        _fault_hook=_mutate_during_parse,
    )
    assert r_stale.freshness == "stale"
    assert r_stale.dirty_count >= 1

    # Edge case: entire repository becomes empty after deleting remaining eligible files
    for p in list(repo.rglob("*.ts")):
        p.unlink()
    for p in list(repo.rglob("*.json")):
        p.unlink()
    sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol_ex))
    _assert_inc_equals_fresh(repo, c_inc, c_fresh, pol_ex)


def test_m15_base_commit_only_cochange_and_randomized_sequence(tmp_path: Path) -> None:
    """Cover M15.3 Row 14 (base_commit-only change) and deterministic seeded edit sequence."""
    repo = tmp_path / "git_co"
    repo.mkdir()
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    subprocess.run(["git", "init", "-q"], cwd=repo, env=env, check=True)
    shas: list[str] = []
    for i in range(6):
        (repo / "a.py").write_text(f"def fa():\n    return {i}\n", encoding="utf-8")
        (repo / "b.py").write_text(f"def fb():\n    return {i}\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=repo, env=env, check=True)
        subprocess.run(["git", "commit", "-q", "-m", f"c{i}"], cwd=repo, env=env, check=True)
        sha_out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=repo, env=env, text=True
        ).strip()
        shas.append(sha_out)

    c_inc = tmp_path / "c_inc"
    c_fresh = tmp_path / "c_fresh"
    pol = IndexPolicy(cochange_enabled=True, cochange_min_cooccurrence=2)
    r0 = sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol, base_commit=shas[5]))
    assert r0.cochange_boundary == f"strict_ancestors_of:{shas[5]}"

    # Row 14: switch base_commit backwards without editing -> 0 reparses & exact parity
    r1 = sync_workspace(repo, SyncOptions(cache_dir=c_inc, policy=pol, base_commit=shas[2]))
    assert r1.parsed_this_run == 0
    assert r1.change_plan is not None
    assert r1.change_plan["expected_work_counts"].get("cochange_only") == 1
    assert r1.cochange_boundary == f"strict_ancestors_of:{shas[2]}"
    sync_workspace(
        repo, SyncOptions(cache_dir=c_fresh, policy=pol, base_commit=shas[2], force=True)
    )
    with (
        pin_snapshot(repo, cache_dir=c_inc) as si,
        pin_snapshot(repo, cache_dir=c_fresh) as sf,
    ):
        assert canonical_dump(si.conn, si.graph) == canonical_dump(sf.conn, sf.graph)

    # Seeded randomized edit/rename/delete sequence over clean repo
    r_rand = tmp_path / "rand_repo"
    r_rand.mkdir()
    (r_rand / "base.ts").write_text("export function baseFn(n: number) { return n; }\n")
    ci = tmp_path / "r_ci"
    cf = tmp_path / "r_cf"
    pol_nc = IndexPolicy(cochange_enabled=False)
    sync_workspace(r_rand, SyncOptions(cache_dir=ci, policy=pol_nc))

    rng = random.Random(202615)
    for step in range(20):
        slot = rng.randint(0, 4)
        op = rng.choice(["add_edit", "rename", "delete"])
        p = r_rand / f"f_{slot}.ts"
        if op == "add_edit":
            p.write_text(
                f"import {{ baseFn }} from './base';\n"
                f"export function work_{slot}() {{ return baseFn({step}); }}\n"
            )
        elif op == "rename" and p.exists():
            p.rename(r_rand / f"mv_{slot}_{step}.ts")
        elif op == "delete" and p.exists():
            p.unlink()
        sync_workspace(r_rand, SyncOptions(cache_dir=ci, policy=pol_nc))
        if step in (5, 12, 19):
            _assert_inc_equals_fresh(r_rand, ci, cf, pol_nc)
