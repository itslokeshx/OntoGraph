"""M18 tests: optional SCIP importer, semantic pairs (post-edit), and 1-repo UI->DB path."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from ontograph.api import get_index_status
from ontograph.config import IndexPolicy
from ontograph.graph.ontology import NodeKind, RelationFamily
from ontograph.index.hashing import sha256_bytes
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.resolve.scip import convert_scip_range_to_bytes
from ontograph.snapshots import pin_snapshot


def test_m18_scip_unicode_crlf_conversion_and_admission(tmp_path: Path) -> None:
    """Exact UTF-8/UTF-16/CRLF/non-BMP span mapping, conflict quarantine & lifecycle."""
    repo = tmp_path / "repo"
    repo.mkdir()
    # Non-BMP emoji 🚀 (4 UTF-8 B, 2 UTF-16 code units, 1 UTF-32 unit) + combining e\u0301 + CRLF
    src_text = "const lbl = '🚀e\u0301';\r\nexport function targetFn() { return 1; }\r\n"
    src_bytes = src_text.encode("utf-8")
    (repo / "src.ts").write_bytes(src_bytes)
    (repo / "other.ts").write_text(
        "import { targetFn } from './src';\n"
        "export function helperA() { return targetFn(); }\n"
        "export function helperB() { return 2; }\n",
        encoding="utf-8",
    )

    # Verify UTF-16 & UTF-8 coordinate conversion on line 0 (`lbl` vs after emoji)
    # Line 0: `const lbl = '🚀e\u0301';` -> '🚀' ends at UTF-16 col 15, UTF-8 byte 17
    span_u16 = convert_scip_range_to_bytes(
        src_bytes, [0, 15, 17], "UTF16CodeUnitOffsetFromLineStart"
    )
    span_u8 = convert_scip_range_to_bytes(
        src_bytes, [0, 17, 20], "UTF8CodeUnitOffsetFromLineStart"
    )
    assert span_u16 == span_u8
    assert span_u16 is not None
    assert src_bytes[span_u16[0] : span_u16[1]] == "e\u0301".encode()
    # Surrogate-pair interior rejected cleanly (col 14 is inside 🚀)
    assert (
        convert_scip_range_to_bytes(src_bytes, [0, 14, 15], "UTF16CodeUnitOffsetFromLineStart")
        is None
    )
    # Inverted range & unknown encoding rejected
    assert (
        convert_scip_range_to_bytes(src_bytes, [1, 10, 5], "UTF8CodeUnitOffsetFromLineStart")
        is None
    )
    assert convert_scip_range_to_bytes(src_bytes, [0, 0, 1], "UTF7") is None

    cdir = tmp_path / "cache"
    pol_off = IndexPolicy(cochange_enabled=False, enable_scip_provider=False)
    r0 = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol_off))
    assert r0.generation == 1
    assert get_index_status(repo, cache_dir=cdir)["provider_state"] == "disabled"

    # Missing artifact -> unavailable (never crashes)
    missing_scip = tmp_path / "does_not_exist.scip.json"
    pol_miss = IndexPolicy(
        cochange_enabled=False,
        enable_scip_provider=True,
        scip_index_path=str(missing_scip),
    )
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol_miss))
    assert get_index_status(repo, cache_dir=cdir)["provider_state"] == "unavailable"

    # Find exact static ref byte offset for targetFn() inside other.ts
    with pin_snapshot(repo, cache_dir=cdir) as snap0:
        row_ref = snap0.conn.execute(
            "SELECT byte_start, byte_end, target_key FROM refs "
            "WHERE source_file = 'other.ts' AND kind = 'call'"
        ).fetchone()
        call_b0, call_b1, static_target = int(row_ref[0]), int(row_ref[1]), str(row_ref[2])
        assert static_target == "sym:src.ts:targetFn:function"

    other_bytes = (repo / "other.ts").read_bytes()
    other_sha = sha256_bytes(other_bytes)
    src_sha = sha256_bytes(src_bytes)

    scip_file = tmp_path / "index.scip.json"
    companion = tmp_path / "index.scip.json.manifest.json"
    companion.write_text(
        json.dumps(
            {
                "workspace_root": str(repo.resolve()),
                "file_hashes": {"src.ts": src_sha, "other.ts": other_sha},
            }
        ),
        encoding="utf-8",
    )
    scip_payload = {
        "metadata": {"tool_info": {"name": "scip-typescript", "version": "0.3.0"}},
        "documents": [
            {
                "relative_path": "../escape.ts",
                "position_encoding": "UTF8CodeUnitOffsetFromLineStart",
                "occurrences": [],
            },
            {
                "relative_path": "src.ts",
                "position_encoding": "UTF16CodeUnitOffsetFromLineStart",
                "occurrences": [
                    {
                        "symbol": "local 1",
                        "range": [0, 15, 17],
                        "symbol_roles": 1,
                        "expected_token": "e\u0301",
                    }
                ],
            },
            {
                "relative_path": "other.ts",
                "position_encoding": "UTF8CodeUnitOffsetFromLineStart",
                "occurrences": [
                    # Conflicts intentionally with static targetFn -> helperB
                    {
                        "symbol": "sym:other.ts:helperB:function",
                        "range": [
                            1,
                            call_b0 - len(b"import { targetFn } from './src';\n"),
                            call_b1 - len(b"import { targetFn } from './src';\n"),
                        ],
                        "symbol_roles": 8,
                        "syntax_kind": "call",
                        "target_symbol": "sym:other.ts:helperB:function",
                    },
                    # External symbol must never bind to local file
                    {
                        "symbol": "scip-typescript npm lodash 4.17.21 src/targetFn().",
                        "range": [2, 0, 6],
                        "symbol_roles": 8,
                    },
                ],
            },
        ],
    }
    scip_file.write_text(json.dumps(scip_payload), encoding="utf-8")

    # Import SCIP without reparsing untouched source files!
    pol_scip = IndexPolicy(
        cochange_enabled=False,
        enable_scip_provider=True,
        scip_index_path=str(scip_file),
    )
    r_imp = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol_scip))
    assert r_imp.parsed_this_run == 0
    assert r_imp.work_counts["scip_admitted"] == 3
    assert r_imp.work_counts["scip_conflicts"] == 1
    assert get_index_status(repo, cache_dir=cdir)["provider_state"] == "active"

    # Re-importing identical SCIP artifact is idempotent (noop=True)
    r_idem = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol_scip))
    assert r_idem.noop is True

    # Confirm static target preserved despite SCIP conflict!
    with pin_snapshot(repo, cache_dir=cdir) as snap1:
        ref_after = snap1.conn.execute(
            "SELECT target_key FROM refs WHERE source_file = 'other.ts' AND kind = 'call'"
        ).fetchone()
        assert str(ref_after[0]) == static_target
        ev_rows = snap1.conn.execute(
            "SELECT file_path, status, kind, byte_start, byte_end, detail_json FROM scip_evidence "
            "ORDER BY evidence_id"
        ).fetchall()
        statuses = [str(r[1]) for r in ev_rows]
        assert "CONFLICT" in statuses
        assert "ADMITTED" in statuses

    # Removing/disabling SCIP clears scip_evidence cleanly without source reparse
    r_dis = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol_off))
    assert r_dis.parsed_this_run == 0
    assert get_index_status(repo, cache_dir=cdir)["provider_state"] == "disabled"
    with pin_snapshot(repo, cache_dir=cdir) as snap2:
        assert snap2.conn.execute("SELECT COUNT(*) FROM scip_evidence").fetchone()[0] == 0

    # Stale companion hash rejects stale doc cleanly
    companion.write_text(
        json.dumps(
            {
                "workspace_root": str(repo.resolve()),
                "file_hashes": {"src.ts": "0" * 64, "other.ts": "0" * 64},
            }
        ),
        encoding="utf-8",
    )
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol_scip))
    assert get_index_status(repo, cache_dir=cdir)["provider_state"] == "stale"


def test_m18_continuous_single_repo_ui_to_db_path_and_negatives(tmp_path: Path) -> None:
    """Prove 1 continuous UI->handler->client->route->controller->service->DB path in 1 graph."""
    src_fix = Path(__file__).parents[1] / "fixtures" / "full_stack_web"
    repo = shutil.copytree(src_fix, tmp_path / "full_stack_115")

    # Extend server/services/orders.js with explicit SQL DB access inside persist()
    (repo / "server" / "services" / "orders.js").write_text(
        "function persist(id) {\n"
        "  db.query('INSERT INTO orders (id) VALUES (?)', [id]);\n"
        "  return { id, status: 'pending' };\n"
        "}\n"
        "exports.persist = persist;\n",
        encoding="utf-8",
    )

    # Add 105 distracting mixed files plus negative route controls (wrong method, dup service)
    dist = repo / "distractors"
    dist.mkdir()
    for i in range(105):
        if i % 3 == 0:
            (dist / f"helper_{i}.ts").write_text(
                f"export function save(x: number) {{ return x + {i}; }}\n"
                f"export const note_{i} = 'SELECT * FROM fake_orders_{i}';\n",
                encoding="utf-8",
            )
        elif i % 3 == 1:
            (dist / f"widget_{i}.tsx").write_text(
                f"export function Widget_{i}() {{ return <div>Item {i}</div>; }}\n",
                encoding="utf-8",
            )
        else:
            (dist / f"job_{i}.py").write_text(
                f"def persist(val):\n    return val * {i + 1}\n",
                encoding="utf-8",
            )
    # Wrong method negative (DELETE /api/orders/:id) & unknown base URL negative
    (dist / "neg_clients.ts").write_text(
        "export function deleteOrder(id: string) {\n"
        "  return fetch(`/api/orders/${id}`, { method: 'DELETE' });\n"
        "}\n"
        "export function externalOrder(id: string) {\n"
        "  return fetch(`https://unknown.example.com/api/orders/${id}`, { method: 'POST' });\n"
        "}\n",
        encoding="utf-8",
    )

    cdir = tmp_path / "cache"
    pol = IndexPolicy(cochange_enabled=False)
    rep = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    assert rep.indexed_files >= 115

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        # Locate single Express route POST /api/orders/:param
        r_row = snap.conn.execute(
            "SELECT symbol_key FROM nodes WHERE kind = ? AND qualname = ?",
            (int(NodeKind.ROUTE), "POST /api/orders/:param"),
        ).fetchone()
        assert r_row is not None
        route_key = str(r_row[0])

        expected_hops = [
            (
                RelationFamily.UI_LINK,
                "sym:web/src/app.tsx:App:component",
                "sym:web/src/features/orders/orders-panel.tsx:OrdersPanel:component",
            ),
            (
                RelationFamily.UI_LINK,
                "sym:web/src/features/orders/orders-panel.tsx:OrdersPanel:component",
                "sym:web/src/features/orders/orders-panel.tsx:OrdersPanel.sendOrder:function",
            ),
            (
                RelationFamily.CALLS,
                "sym:web/src/features/orders/orders-panel.tsx:OrdersPanel.sendOrder:function",
                "sym:web/src/features/orders/submit.ts:submitOrder:function",
            ),
            (
                RelationFamily.HTTP_LINK,
                "sym:web/src/features/orders/submit.ts:submitOrder:function",
                route_key,
            ),
            (
                RelationFamily.HTTP_LINK,
                route_key,
                "sym:server/controllers/orders.js:save:function",
            ),
            (
                RelationFamily.CALLS,
                "sym:server/controllers/orders.js:save:function",
                "sym:server/services/orders.js:persist:function",
            ),
            (
                RelationFamily.ACCESSES_DATA,
                "sym:server/services/orders.js:persist:function",
                "data:sql:table:orders",
            ),
        ]

        chain_records = []
        for idx, (fam, src_k, dst_k) in enumerate(expected_hops):
            erow = snap.conn.execute(
                "SELECT e.source_file, e.byte_start, e.byte_end, e.line_start, e.line_end, "
                "e.provenance, e.source_sha256, e.trusted "
                "FROM edges e "
                "JOIN nodes ns ON ns.node_id = e.src_id "
                "JOIN nodes nd ON nd.node_id = e.dst_id "
                "WHERE e.family = ? AND ns.symbol_key = ? AND nd.symbol_key = ?",
                (int(fam), src_k, dst_k),
            ).fetchone()
            assert erow is not None and int(erow[7]) == 1, f"Missing hop {idx}: {src_k}->{dst_k}"
            if idx > 0:
                assert chain_records[-1]["dst"] == src_k
            chain_records.append(
                {
                    "hop": idx + 1,
                    "relation": fam.name,
                    "src": src_k,
                    "dst": dst_k,
                    "source_file": str(erow[0]),
                    "byte_span": [int(erow[1]), int(erow[2])],
                    "line_span": [int(erow[3]), int(erow[4])],
                    "provenance": str(erow[5]),
                    "source_sha256": str(erow[6]),
                }
            )

        # Negative checks: DELETE /api/orders/:id & external origin are not resolved/persisted
        del_ref = snap.conn.execute(
            "SELECT resolution_status FROM refs "
            "WHERE source_file = 'distractors/neg_clients.ts' AND raw_name LIKE 'DELETE%'"
        ).fetchone()
        assert del_ref is None
        ext_ref = snap.conn.execute(
            "SELECT resolution_status FROM refs "
            "WHERE source_file = 'distractors/neg_clients.ts' AND kind = 'http_request' "
            "AND raw_name LIKE '%unknown.example.com%'"
        ).fetchone()
        assert ext_ref is None
        neg_http_edges = snap.conn.execute(
            "SELECT COUNT(*) FROM edges "
            "WHERE source_file = 'distractors/neg_clients.ts' AND family = ?",
            (int(RelationFamily.HTTP_LINK),),
        ).fetchone()[0]
        assert neg_http_edges == 0
        # Doc-like string literal in helper_0.ts must NOT create ACCESSES_DATA edge to fake_orders_0
        fake_tbl = snap.conn.execute(
            "SELECT COUNT(*) FROM nodes WHERE symbol_key = 'data:sql:table:fake_orders_0'"
        ).fetchone()[0]
        assert fake_tbl == 0

    # Mount-prefix mutation breaks the bridge; restoring restores it cleanly!
    srv_file = repo / "server" / "main.js"
    orig_srv = srv_file.read_text(encoding="utf-8")
    assert "/api" in orig_srv
    srv_file.write_text(orig_srv.replace("/api", "/v2", 1), encoding="utf-8")
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    with pin_snapshot(repo, cache_dir=cdir) as s_brk:
        st_brk = s_brk.conn.execute(
            "SELECT resolution_status FROM refs "
            "WHERE source_file = 'web/src/features/orders/submit.ts' AND kind = 'http_request' "
            "AND raw_name LIKE 'POST%'"
        ).fetchone()
        assert st_brk is None

    srv_file.write_text(orig_srv, encoding="utf-8")
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    with pin_snapshot(repo, cache_dir=cdir) as s_rst:
        st_rst = s_rst.conn.execute(
            "SELECT resolution_status FROM refs "
            "WHERE source_file = 'web/src/features/orders/submit.ts' AND kind = 'http_request' "
            "AND raw_name LIKE 'POST%'"
        ).fetchone()
        assert st_rst is not None and str(st_rst[0]) == "ROUTE_MATCH"


def test_m18_incremental_semantic_regression_pairs(tmp_path: Path) -> None:
    """Verify key M18.2 positive/negative pairs survive incremental mutation cleanly."""
    repo = tmp_path / "sem_repo"
    repo.mkdir()
    (repo / "ext_mod.js").write_text(
        "const send = require('send');\n"
        "const response = { send() { return 'local'; } };\n"
        "function handle(req, res) { return send(req, 'a'); }\n",
        encoding="utf-8",
    )
    (repo / "rec.py").write_text(
        "class Base:\n"
        "    def save(self):\n"
        "        return 1\n"
        "class Sub(Base):\n"
        "    def save(self):\n"
        "        return super().save()\n"
        "def indexOf(delegate, val):\n"
        "    return delegate.indexOf(val)\n",
        encoding="utf-8",
    )
    (repo / "top.py").write_text(
        "def boot():\n    return 1\nboot()\nref_only = boot\n",
        encoding="utf-8",
    )

    cdir = tmp_path / "cache"
    pol = IndexPolicy(cochange_enabled=False)
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))

    # Edit unrelated comment in top.py -> trigger incremental delta path
    (repo / "top.py").write_text(
        "# comment\ndef boot():\n    return 1\nboot()\nref_only = boot\n",
        encoding="utf-8",
    )
    sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        # require('send') never binds to local response.send (external refs omitted from SQLite)
        send_ref = snap.conn.execute(
            "SELECT resolution_status, target_key FROM refs "
            "WHERE source_file = 'ext_mod.js' AND raw_name LIKE 'send(%'"
        ).fetchone()
        assert send_ref is None
        send_edges = snap.conn.execute(
            "SELECT COUNT(*) FROM edges WHERE source_file = 'ext_mod.js' AND family = ?",
            (int(RelationFamily.CALLS),),
        ).fetchone()[0]
        assert send_edges == 0

        # delegate.indexOf must NOT bind as self-edge to wrapper indexOf
        del_edge = snap.conn.execute(
            "SELECT COUNT(*) FROM edges e "
            "JOIN nodes ns ON ns.node_id = e.src_id "
            "JOIN nodes nd ON nd.node_id = e.dst_id "
            "WHERE ns.symbol_key = 'sym:rec.py:indexOf:function' "
            "AND nd.symbol_key = 'sym:rec.py:indexOf:function'"
        ).fetchone()[0]
        assert del_edge == 0

        # super().save() resolves to Base.save
        sup_edge = snap.conn.execute(
            "SELECT COUNT(*) FROM edges e "
            "JOIN nodes ns ON ns.node_id = e.src_id "
            "JOIN nodes nd ON nd.node_id = e.dst_id "
            "WHERE ns.symbol_key = 'sym:rec.py:Sub.save:method' "
            "AND nd.symbol_key = 'sym:rec.py:Base.save:method'"
        ).fetchone()[0]
        assert sup_edge == 1

        # Top-level executable call boot() has module FILE owner; ref_only creates no CALLS edge
        top_edges = snap.conn.execute(
            "SELECT COUNT(*) FROM edges WHERE source_file = 'top.py' AND family = ?",
            (int(RelationFamily.CALLS),),
        ).fetchone()[0]
        assert top_edges == 1
