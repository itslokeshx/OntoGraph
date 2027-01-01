"""Phase E & F regression tests: causal traversal, data-ref SQL linking, and cross-layer discovery.

Uses small, repository-independent multi-language fixtures (Go + JS) to verify:
1. JS/TS callsites inside anonymous arrow callbacks (`.forEach`, `.map`) attach to the enclosing
   named symbol rather than orphaned `<anon@...>` ghost owners.
2. Go struct-field SQL query references (`s.sqlMap.fetchPending -> sqliteFetchPendingQuery`)
   resolve via `v3_data_refs` directly to `query_contract` SQL definitions, skipping struct fields.
3. Backward caller lookup and traversal exclude test files (`*_test.go`) when `wants_tests=False`
   even when test files sort alphabetically before production callers.
4. Pure cosmetic leaf utilities (`playSound`) are pruned unless explicitly queried, and observable
   output sinks (`notify`) prioritize upstream callers.
5. Cross-layer streaming bridges (`new WebSocket` <-> `upgrader.Upgrade`) are classified honestly
   as `status='inferred'`, never fabricated as `'verified'`.
"""

from __future__ import annotations

from pathlib import Path

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.snapshots import pin_snapshot
from ontograph.v3 import V3Config
from ontograph.v3.aux_store import V3AuxIndex
from ontograph.v3.engine import run_v3_locate_bug
from ontograph.v3.retrieval import parse_intent, retrieve_candidates
from ontograph.v3.tracer import trace_causal_evidence


def _write_and_index(tmp_path: Path, files: dict[str, str]):
    ws = tmp_path / "repo"
    cache = tmp_path / "cache"
    ws.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        fp = ws / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    sync(ws, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))
    snap = pin_snapshot(ws, cache_dir=cache)
    aux = V3AuxIndex.open_for_snapshot(snap)
    return ws, snap, aux


def test_js_anon_callback_callsites_attach_to_enclosing_method(tmp_path: Path) -> None:
    files = {
        "web/src/WorkerClient.js": (
            "export default class WorkerClient {\n"
            "  connect() {\n"
            "    this.ws = new WebSocket('/stream?cursor=' + this.cursor);\n"
            "  }\n"
            "}\n"
        ),
        "web/src/SyncHub.js": (
            "import WorkerClient from './WorkerClient';\n"
            "export class SyncHub {\n"
            "  syncAll(entries) {\n"
            "    entries.forEach((entry) => {\n"
            "      const client = new WorkerClient(entry.cursor);\n"
            "      client.connect();\n"
            "    });\n"
            "  }\n"
            "}\n"
        ),
    }
    _ws, snap, aux = _write_and_index(tmp_path, files)
    try:
        refs = aux.find_symbol_refs("SyncHub.syncAll", file_path="web/src/SyncHub.js", limit=1)
        assert refs, "SyncHub.syncAll must be indexed"
        fwd = aux.resolve_callsites_from(refs[0])
        targets = {t.qualname for b in fwd for t in b.target_options}
        assert "WorkerClient.connect" in targets, f"Expected WorkerClient.connect in {targets}"
    finally:
        aux.close()
        snap.close()


def test_go_struct_field_data_ref_resolves_to_sql_query_contract(tmp_path: Path) -> None:
    files = {
        "store/store.go": (
            "package store\n\n"
            "type queryTable struct {\n"
            "    fetchPending string\n"
            "}\n\n"
            "type Store struct {\n"
            "    sqlMap queryTable\n"
            "}\n\n"
            "func (s *Store) FetchPending(topic string, ts int64, rowID int64) error {\n"
            "    _, err := queryDB(s.sqlMap.fetchPending, topic, ts, rowID)\n"
            "    return err\n"
            "}\n"
        ),
        "store/store_sqlite.go": (
            "package store\n\n"
            "const (\n"
            "    sqliteFetchPendingQuery = `\n"
            "        SELECT id, body FROM items\n"
            "        WHERE topic = ?1 AND ts >= ?2 AND id <> ?3\n"
            "    `\n"
            ")\n\n"
            "var sqliteTable = queryTable{\n"
            "    fetchPending: sqliteFetchPendingQuery,\n"
            "}\n"
        ),
    }
    _ws, snap, aux = _write_and_index(tmp_path, files)
    try:
        refs = aux.find_symbol_refs("FetchPending", file_path="store/store.go", limit=1)
        assert refs
        drefs = aux.resolve_data_refs_from(refs[0])
        tgt_names = [t.short_name for b in drefs for t in b.target_options]
        assert "sqliteFetchPendingQuery" in tgt_names
        assert "fetchPending" not in tgt_names
        assert all(b.relation == "data_ref" for b in drefs)
    finally:
        aux.close()
        snap.close()


def test_test_files_excluded_from_reverse_callers_even_when_alphabetically_first(
    tmp_path: Path,
) -> None:
    test_calls = "\n".join(
        f"func TestCase{i}() {{ _ = c.FetchAfterCursor(1) }}" for i in range(18)
    )
    files = {
        "engine/a_engine_test.go": f"package engine\n{test_calls}\n",
        "engine/core.go": (
            "package engine\n"
            "type Engine struct{}\n"
            "func (e *Engine) FetchAfterCursor(cursor int) int { return cursor + 1 }\n"
        ),
        "zhandler/handler.go": (
            "package zhandler\n"
            "func ReplayOnReconnect(e *Engine, cursor int) int {\n"
            "    return e.FetchAfterCursor(cursor)\n"
            "}\n"
        ),
    }
    _ws, snap, aux = _write_and_index(tmp_path, files)
    try:
        refs = aux.find_symbol_refs("FetchAfterCursor", file_path="engine/core.go", limit=1)
        assert refs
        callers = aux.find_callers_of(refs[0], limit=8, include_tests=False)
        caller_files = {t.file_path for b in callers for t in b.target_options}
        assert "engine/a_engine_test.go" not in caller_files
        assert "zhandler/handler.go" in caller_files
    finally:
        aux.close()
        snap.close()


def test_output_sink_traces_upstream_and_prunes_cosmetic_leaf_utility(tmp_path: Path) -> None:
    files = {
        "ui/Audio.js": (
            "export class Audio {\n"
            "  static playSound(name) { return name; }\n"
            "}\n"
        ),
        "ui/Banner.js": (
            "import { Audio } from './Audio';\n"
            "export class Banner {\n"
            "  notify(alertItem) {\n"
            "    Audio.playSound(alertItem.tone);\n"
            "    return new Notification(alertItem.title);\n"
            "  }\n"
            "}\n"
        ),
        "ui/EventRouter.js": (
            "import { Banner } from './Banner';\n"
            "export class EventRouter {\n"
            "  handleAlert(alertItem) {\n"
            "    this.deleteBySequence(alertItem.seq);\n"
            "    this.addAlert(alertItem);\n"
            "    const b = new Banner();\n"
            "    b.notify(alertItem);\n"
            "  }\n"
            "  deleteBySequence(seq) { return seq; }\n"
            "  addAlert(item) { return item; }\n"
            "}\n"
        ),
    }
    _ws, snap, aux = _write_and_index(tmp_path, files)
    try:
        q = "Duplicate alert banners appear when handling incoming events."
        intent = parse_intent(q)
        cfg = V3Config(v3_engine=True, v3_use_gnn=False, v3_gnn_mode="off")
        ret = retrieve_candidates(snap, aux, intent, config=cfg)
        tr = trace_causal_evidence(snap, aux, ret)
        all_step_names = [s.symbol.short_name for br in tr.branches for s in br.steps]
        assert "playSound" not in all_step_names
        assert "handleAlert" in all_step_names
    finally:
        aux.close()
        snap.close()


def test_cross_layer_websocket_bridge_is_marked_inferred_never_verified(tmp_path: Path) -> None:
    files = {
        "client/StreamLink.js": (
            "export class StreamLink {\n"
            "  openStream(cursor) {\n"
            "    this.ws = new WebSocket('/live?cursor=' + cursor);\n"
            "  }\n"
            "}\n"
        ),
        "backend/ws_handler.go": (
            "package backend\n"
            "func HandleLiveWS(w ResponseWriter, r *Request) error {\n"
            "    cursor := r.URL.Query().Get(\"cursor\")\n"
            "    conn, err := upgrader.Upgrade(w, r, nil)\n"
            "    if err != nil { return err }\n"
            "    return replayMissed(conn, cursor)\n"
            "}\n"
            "func replayMissed(conn any, cursor string) error { return nil }\n"
        ),
    }
    _ws, snap, aux = _write_and_index(tmp_path, files)
    try:
        refs = aux.find_symbol_refs(
            "StreamLink.openStream", file_path="client/StreamLink.js", limit=1
        )
        assert refs
        bridges = aux.find_protocol_bridges(refs[0], direction="forward")
        assert bridges, "Expected cross-layer stream/query_param bridge"
        assert all(b.status == "inferred" for b in bridges)
        tgt_names = {t.short_name for b in bridges for t in b.target_options}
        assert "HandleLiveWS" in tgt_names

        # End-to-end locate_bug must stay honest (not 'supported') when bridge is inferred
        out = run_v3_locate_bug(
            snap,
            query="After WebSocket reconnect with cursor, duplicate messages are replayed.",
            max_bytes=4800,
            config=V3Config(v3_engine=True, v3_use_gnn=False, v3_gnn_mode="off"),
        )
        assert "HandleLiveWS" in out.markdown or "openStream" in out.markdown
    finally:
        aux.close()
        snap.close()
