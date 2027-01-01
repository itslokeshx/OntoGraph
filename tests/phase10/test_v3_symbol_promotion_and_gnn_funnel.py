"""Phase C & D regression tests: executable/SQL symbol survival and full GNN funnel diagnostics."""

from __future__ import annotations

import sys
from pathlib import Path

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.snapshots import pin_snapshot
from ontograph.v3 import V3Config
from ontograph.v3.aux_store import V3AuxIndex
from ontograph.v3.engine import run_v3_locate_bug
from ontograph.v3.retrieval import parse_intent, retrieve_candidates


def test_executable_and_sql_contract_symbols_survive_promotion_over_update_distractors(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "promo_repo"
    cache = tmp_path / "cache"
    (repo / "srv").mkdir(parents=True)
    (repo / "web").mkdir(parents=True)

    (repo / "srv" / "replay_store.go").write_text(
        """package srv

// selectEventsAfterCursor returns events after cursor id or same-second events.
const selectEventsAfterCursor = `
SELECT eid, ts, payload FROM events
WHERE channel = ?1 AND ts >= ?3 AND id <> ?2
`

func (s *Store) updateTelemetryCounters(delta int64) {
    s.counter += delta
}

// FetchEventsAfterCursor replays cached events after a resolved cursor marker.
// Events published in the same second before the marker may be replayed as duplicates.
func (s *Store) FetchEventsAfterCursor(channel string, cursorID int64, ts int64) []string {
    rows, err := s.db.Query(selectEventsAfterCursor, channel, cursorID, ts)
    if err != nil {
        return nil
    }
    return readRows(rows)
}
""",
        encoding="utf-8",
    )
    (repo / "web" / "stream_client.js").write_text(
        """class StreamClient {
  updateBillingPlan(tier) {
    return fetch("/billing", { method: "PUT", body: tier });
  }

  // Reconnects websocket using stored cursor marker after unclean disconnect.
  reconnectStream() {
    const url = `${this.baseUrl}?since=${this.cursorId}`;
    this.ws = new WebSocket(url);
    this.ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      this.cursorId = msg.id;
      this.onEvent(msg);
    };
  }
}
""",
        encoding="utf-8",
    )
    sync(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))

    q = (
        "After a websocket reconnect with since cursor, duplicate events are replayed "
        "from the same second in SQL cache. Trace replay and reconnect."
    )
    with pin_snapshot(repo, cache_dir=cache) as snap, V3AuxIndex.open_for_snapshot(snap) as aux:
        intent = parse_intent(q)
        assert "update" not in intent.operations
        ret = retrieve_candidates(
            snap, aux, intent, config=V3Config(v3_engine=True, v3_use_gnn=False)
        )
        sym_map = {c.symbol.short_name: i for i, c in enumerate(ret.all_symbol_candidates, 1)}
        assert "FetchEventsAfterCursor" in sym_map
        assert "reconnectStream" in sym_map
        assert "selectEventsAfterCursor" in sym_map
        # Decisive executable/replay functions MUST outrank unrelated update* distractors!
        if "updateTelemetryCounters" in sym_map:
            assert sym_map["FetchEventsAfterCursor"] < sym_map["updateTelemetryCounters"]
        if "updateBillingPlan" in sym_map:
            assert sym_map["reconnectStream"] < sym_map["updateBillingPlan"]


def test_gnn_executes_genuinely_and_records_full_funnel_even_with_override(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "gnn_funnel_repo"
    cache = tmp_path / "cache"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "handler.py").write_text(
        "from pkg.store import read_after_marker\n\n"
        "def stream_handler(topic: str, marker: str):\n"
        "    return read_after_marker(topic, marker)\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "store.py").write_text(
        "def read_after_marker(topic: str, marker: str):\n"
        "    return [topic, marker]\n",
        encoding="utf-8",
    )
    sync(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))

    with pin_snapshot(repo, cache_dir=cache) as snap:
        # 1. Normal behavioral localization: GNN runs genuinely & records full funnel fields
        res_beh = run_v3_locate_bug(
            snap,
            query="Streaming handler replays duplicate entries after marker reconnect.",
            config=V3Config(v3_engine=True, v3_use_gnn=True, v3_gnn_mode="adaptive"),
        )
        d_beh = res_beh.retrieval.gnn_diagnostics
        assert d_beh.gnn_executed is True
        assert d_beh.model_id == "compact_typed_s42_full_v1"
        assert d_beh.torch_imported is False
        assert isinstance(d_beh.pre_gnn_top10_files, tuple)
        assert isinstance(d_beh.fused_top10_files, tuple)
        assert "gnn_promoted_files_in_delivered_evidence" in d_beh.to_dict()
        assert "torch" not in sys.modules

        # 2. Exact anchor query: GNN still executes genuinely for audit, then adaptive override=0.0
        res_ex = run_v3_locate_bug(
            snap,
            query="read_after_marker in pkg/store.py",
            config=V3Config(v3_engine=True, v3_use_gnn=True, v3_gnn_mode="adaptive"),
        )
        d_ex = res_ex.retrieval.gnn_diagnostics
        assert d_ex.gnn_executed is True
        assert d_ex.override_applied is True
        assert d_ex.override_reason == "exact_anchor_override"
        assert d_ex.effective_weight == 0.0
        assert d_ex.gnn_active is False
