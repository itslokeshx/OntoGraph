"""Phase G, H, & J regression tests: slicing, value-density packing, candidate map, and status."""

from __future__ import annotations

from pathlib import Path

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.snapshots import pin_snapshot
from ontograph.v3 import V3Config
from ontograph.v3.contracts import SlicedSpan
from ontograph.v3.engine import run_v3_locate_bug
from ontograph.v3.packer import _trim_span_to_budget, pack_and_render_evidence
from ontograph.v3.retrieval import parse_intent
from ontograph.v3.tracer import TraceResult


def _index_repo(tmp_path: Path, files: dict[str, str]):
    ws = tmp_path / "repo"
    cache = tmp_path / "cache"
    ws.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        fp = ws / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    sync(ws, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))
    return pin_snapshot(ws, cache_dir=cache)


def test_trim_span_never_prefers_comment_block_over_executable_code() -> None:
    src = "\n".join(
        [
            "function handleEvent(msg) {",
            "  // This duplicate notification logic is duplicated in mobile and desktop workers.",
            "  // Duplicate messages from reconnect replay should be checked carefully.",
            "  // See also duplicate handling notes in docs.",
            "  if (msg.sequence_id) {",
            "    store.deleteBySequenceId(msg.sequence_id);",
            "  }",
            "  const added = store.addNotification(msg);",
            "  if (added) {",
            "    notifier.notify(msg);",
            "  }",
            "}",
        ]
    )
    sp = SlicedSpan(
        file_path="ui/handler.js",
        symbol_qualname="handleEvent",
        line_start=10,
        line_end=21,
        text=src,
        file_sha256="abc",
        is_complete_body=True,
        is_excerpt=False,
        role="executable",
    )
    trimmed = _trim_span_to_budget(
        sp,
        340,
        stems=("duplicat", "duplicate", "notification", "reconnect", "message"),
    )
    assert trimmed is not None
    assert "deleteBySequenceId" in trimmed.text or "addNotification" in trimmed.text
    code_lines = [
        ln for ln in trimmed.text.splitlines() if ln.strip() and not ln.strip().startswith("//")
    ]
    assert len(code_lines) >= 3


def test_evidence_status_is_insufficient_when_zero_spans_rendered(tmp_path: Path) -> None:
    snap = _index_repo(
        tmp_path,
        {"pkg/math_ops.py": "def add(a: int, b: int) -> int:\n    return a + b\n"},
    )
    try:
        empty_trace = TraceResult(
            branches=[],
            unresolved_items=[],
            limit_reasons=[],
            states_explored=0,
            edges_scanned=0,
            bodies_parsed=0,
            bytes_read=0,
            trace_ms=0.1,
        )
        intent = parse_intent("Why does OAuth2 token refresh fail on expired session?")
        res = pack_and_render_evidence(snap, empty_trace, intent, max_bytes=4800)
        assert res.evidence_set.status == "insufficient"
        assert res.markdown.startswith("Evidence: insufficient |")
        assert res.delivered_spans == []
    finally:
        snap.close()


def test_inferred_cross_layer_bridge_never_claims_supported_and_exposes_candidates(
    tmp_path: Path,
) -> None:
    files = {
        "client/Socket.js": (
            "export class Socket {\n"
            "  start() {\n"
            "    this.ws = new WebSocket('/stream?cursor=' + this.cursor);\n"
            "    this.ws.onmessage = (ev) => {\n"
            "      const d = JSON.parse(ev.data);\n"
            "      this.cursor = d.id;\n"
            "    };\n"
            "    this.ws.onclose = () => { setTimeout(() => this.start(), 1000); };\n"
            "  }\n"
            "}\n"
        ),
        "client/AlertManager.js": (
            "export class AlertManager {\n"
            "  handleAlert(msg) {\n"
            "    this.deleteBySeq(msg.seq);\n"
            "    const added = this.addAlert(msg);\n"
            "    if (added) { this.showToast(msg); }\n"
            "  }\n"
            "  deleteBySeq(seq) { return seq; }\n"
            "  addAlert(msg) { return true; }\n"
            "  showToast(msg) { return msg; }\n"
            "}\n"
        ),
        "backend/replay.go": (
            "package backend\n\n"
            "const selectAfterCursorQuery = `\n"
            "SELECT id, ts, body FROM events WHERE topic = ?1 AND ts >= ?3 AND id <> ?2\n"
            "`\n\n"
            "func HandleStreamWS(w ResponseWriter, r *Request) error {\n"
            "    cursor := r.URL.Query().Get(\"cursor\")\n"
            "    _, err := upgrader.Upgrade(w, r, nil)\n"
            "    if err != nil { return err }\n"
            "    return ReplayAfterCursor(cursor)\n"
            "}\n\n"
            "func ReplayAfterCursor(cursor string) error {\n"
            "    _, err := db.Query(selectAfterCursorQuery, cursor)\n"
            "    return err\n"
            "}\n"
        ),
    }
    snap = _index_repo(tmp_path, files)
    try:
        out = run_v3_locate_bug(
            snap,
            query=(
                "After WebSocket reconnect with cursor, duplicate alerts appear for already "
                "replayed events. Trace frontend and backend."
            ),
            max_bytes=4800,
            config=V3Config(v3_engine=True, v3_use_gnn=False, v3_gnn_mode="off"),
        )
        # Inferred cross-layer bridge must NEVER falsely claim `supported`!
        assert out.status in ("partial", "ambiguous")
        assert out.packed.rendered_bytes <= 4800
        # Decisive SQL predicate or cursor state must survive packing
        assert "selectAfterCursorQuery" in out.markdown or "ReplayAfterCursor" in out.markdown
        # Candidate map entries must never duplicate already-delivered spans
        delivered_keys = {
            (d.file_path, d.symbol_qualname, d.line_start, d.line_end) for d in out.delivered_spans
        }
        for ec in out.expansion_candidates:
            ec_key = (ec.file_path, ec.symbol_qualname, ec.line_start, ec.line_end)
            assert ec_key not in delivered_keys
    finally:
        snap.close()


def test_js_comments_never_fabricate_phantom_callsites(tmp_path: Path) -> None:
    from ontograph.v3.aux_store import V3AuxIndex

    files = {
        "web/store.js": (
            "export class Store {\n"
            "  addOne(item) {\n"
            "    // Note: addMany() duplicates this logic in worker.\n"
            "    return this.insert(item);\n"
            "  }\n"
            "  addMany(items) { return items; }\n"
            "  insert(item) { return item; }\n"
            "}\n"
        )
    }
    snap = _index_repo(tmp_path, files)
    try:
        with V3AuxIndex.open_for_snapshot(snap) as aux:
            refs = aux.find_symbol_refs("Store.addOne", file_path="web/store.js", limit=1)
            assert refs
            fwd = aux.resolve_callsites_from(refs[0])
            called = {t.short_name for b in fwd for t in b.target_options}
            assert "insert" in called
            assert "addMany" not in called
    finally:
        snap.close()
