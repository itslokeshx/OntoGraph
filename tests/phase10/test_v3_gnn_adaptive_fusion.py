"""Phase 10 tests: Mandatory academic GNN adaptive fusion, overrides, and local diagnostics."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.inference.contracts import (
    LocateResult,
    ModelHealth,
    RankedCandidate,
    RankingMetadata,
)
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import LocateBugArgs
from ontograph.snapshots import pin_snapshot
from ontograph.v3 import V3Config, default_v3_config_from_env
from ontograph.v3.contracts import SlicedSpan
from ontograph.v3.engine import run_v3_locate_bug
from ontograph.v3.packer import _trim_span_to_budget
from ontograph.v3.retrieval import (
    _GNNPriorOutcome,
    _resolve_adaptive_gnn_weight,
)


def _build_multi_file_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "gnn_fusion_repo"
    (repo / "app").mkdir(parents=True)
    (repo / "app" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "app" / "routes.py").write_text(
        "from app.service import InvoiceService\n\n"
        "class InvoiceRouter:\n"
        "    def __init__(self) -> None:\n"
        "        self.svc = InvoiceService()\n\n"
        "    def patch_invoice(self, inv_id: str, payload: dict) -> dict:\n"
        "        return self.svc.patch_invoice(inv_id, payload)\n",
        encoding="utf-8",
    )
    (repo / "app" / "service.py").write_text(
        "from app.validator import validate_tax_payload\n"
        "from app.repo import InvoiceRepository\n\n"
        "class InvoiceService:\n"
        "    def __init__(self) -> None:\n"
        "        self.repo = InvoiceRepository()\n\n"
        "    def patch_invoice(self, inv_id: str, payload: dict) -> dict:\n"
        "        validate_tax_payload(payload)\n"
        "        return self.repo.merge_and_save(inv_id, payload)\n",
        encoding="utf-8",
    )
    (repo / "app" / "validator.py").write_text(
        "def normalize_label(raw: str) -> str:\n"
        "    return raw.strip().lower()\n\n"
        "def validate_tax_payload(payload: dict) -> None:\n"
        "    label = normalize_label(str(payload.get('label', '')))\n"
        "    if not payload.get('tax_code'):\n"
        "        raise ValueError('tax_code is required')\n"
        "    if not payload.get('currency'):\n"
        "        raise ValueError('currency is required')\n"
        "    if label == 'invalid':\n"
        "        raise ValueError('invalid label')\n",
        encoding="utf-8",
    )
    (repo / "app" / "repo.py").write_text(
        "class InvoiceRepository:\n"
        "    def merge_and_save(self, inv_id: str, partial: dict) -> dict:\n"
        "        merged = {'id': inv_id, 'items': ['a', 'b']}\n"
        "        merged.update(partial)\n"
        "        return merged\n",
        encoding="utf-8",
    )
    cache = tmp_path / "cache"
    sync(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))
    return repo, cache


def test_v3_gnn_config_defaults_and_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ONTOGRAPH_V3_USE_GNN", raising=False)
    monkeypatch.delenv("ONTOGRAPH_V3_GNN_MODE", raising=False)
    cfg = default_v3_config_from_env()
    assert cfg.v3_use_gnn is True
    assert cfg.v3_gnn_mode == "adaptive"
    assert cfg.effective_gnn_mode() == "adaptive"

    monkeypatch.setenv("ONTOGRAPH_V3_GNN_MODE", "fixed")
    assert default_v3_config_from_env().effective_gnn_mode() == "fixed"

    monkeypatch.setenv("ONTOGRAPH_V3_GNN_MODE", "off")
    assert default_v3_config_from_env().effective_gnn_mode() == "off"

    monkeypatch.setenv("ONTOGRAPH_V3_GNN_MODE", "adaptive")
    monkeypatch.setenv("ONTOGRAPH_V3_USE_GNN", "0")
    assert default_v3_config_from_env().effective_gnn_mode() == "off"


def test_v3_default_adaptive_runs_frozen_numpy_gnn_with_zero_llm_overhead(
    tmp_path: Path,
) -> None:
    repo, cache = _build_multi_file_repo(tmp_path)
    with pin_snapshot(repo, cache_dir=cache) as snap:
        res = run_v3_locate_bug(
            snap,
            query=(
                "Invoice patch fails when tax_code or currency is missing; "
                "trace validation and persistence."
            ),
            max_bytes=4800,
            config=V3Config(v3_engine=True),
        )

    diag = res.retrieval.gnn_diagnostics
    assert diag.requested_mode == "adaptive"
    assert diag.gnn_executed is True
    assert diag.actual_ranker == "compact_gnn"
    assert diag.model_id == "compact_typed_s42_full_v1"
    assert diag.torch_imported is False
    assert "torch" not in sys.modules
    assert res.metrics.extra["gnn_mode"] == "adaptive"
    assert res.metrics.extra["gnn_diagnostics"]["model_id"] == "compact_typed_s42_full_v1"

    # Zero LLM-visible diagnostic text leakage!
    for forbidden in (
        "gnn_diagnostics",
        "effective_weight",
        "lexical_concentration",
        "compact_typed_s42_full_v1",
        "override_reason",
    ):
        assert forbidden not in res.markdown


def test_v3_exact_anchor_overrides_gnn_to_zero(tmp_path: Path) -> None:
    repo, cache = _build_multi_file_repo(tmp_path)
    with pin_snapshot(repo, cache_dir=cache) as snap:
        res = run_v3_locate_bug(
            snap,
            query="InvoiceRepository.merge_and_save in app/repo.py",
            max_bytes=4800,
            config=V3Config(v3_engine=True, v3_use_gnn=True, v3_gnn_mode="adaptive"),
        )

    diag = res.retrieval.gnn_diagnostics
    assert diag.requested_mode == "adaptive"
    assert diag.override_applied is True
    assert diag.override_reason == "exact_anchor_override"
    assert diag.effective_weight == 0.0
    assert diag.gnn_active is False
    assert "merge_and_save" in res.markdown


def test_v3_gnn_off_mode_preserved_for_ablation(tmp_path: Path) -> None:
    repo, cache = _build_multi_file_repo(tmp_path)
    with pin_snapshot(repo, cache_dir=cache) as snap:
        res = run_v3_locate_bug(
            snap,
            query="Invoice patch fails when tax_code is missing.",
            max_bytes=4800,
            config=V3Config(v3_engine=True, v3_use_gnn=False),
        )

    diag = res.retrieval.gnn_diagnostics
    assert diag.requested_mode == "off"
    assert diag.gnn_executed is False
    assert diag.gnn_active is False
    assert diag.effective_weight == 0.0
    assert diag.gnn_ms == 0.0
    assert diag.override_reason == "disabled_by_config"


def test_adaptive_weight_evidence_overrides_and_sensitivity() -> None:
    good_outcome = _GNNPriorOutcome(
        priors={"app/a.py": 0.95, "app/b.py": 0.50, "app/c.py": 0.15},
        ms=12.0,
        ok=True,
        degraded=False,
        model_id="compact_typed_s42_full_v1",
        actual_ranker="compact_gnn",
        torch_imported=False,
        candidates_count=3,
        score_span=0.80,
        top_margin=0.45,
    )

    # 1. Diffuse lexical evidence gives higher GNN weight than sharp lexical consensus.
    w_diff, ov_d, _, _ = _resolve_adaptive_gnn_weight(
        requested_mode="adaptive",
        outcome=good_outcome,
        anchor_files=set(),
        lexical_concentration=0.05,
    )
    w_sharp, ov_s, _, _ = _resolve_adaptive_gnn_weight(
        requested_mode="adaptive",
        outcome=good_outcome,
        anchor_files=set(),
        lexical_concentration=0.95,
    )
    assert not ov_d and not ov_s
    assert 0.008 <= w_sharp < w_diff <= 0.045

    # 2. Fixed mode uses constant 0.024 regardless of lexical concentration.
    w_fix, ov_f, _, _ = _resolve_adaptive_gnn_weight(
        requested_mode="fixed",
        outcome=good_outcome,
        anchor_files=set(),
        lexical_concentration=0.95,
    )
    assert not ov_f and w_fix == 0.024

    # 3. Strong explicit anchor contradiction overrides GNN cleanly down to 0.0.
    w_con, ov_c, reason_c, agree_c = _resolve_adaptive_gnn_weight(
        requested_mode="adaptive",
        outcome=good_outcome,
        anchor_files={"app/x.py", "app/y.py"},
        lexical_concentration=0.30,
    )
    assert w_con == 0.0
    assert ov_c is True
    assert reason_c == "strong_anchor_contradiction"
    assert agree_c == 0.0

    # 4. Degenerate / flat GNN scores override to 0.0.
    flat_outcome = _GNNPriorOutcome(
        priors={"app/a.py": 0.5, "app/b.py": 0.5},
        ms=10.0,
        ok=True,
        degraded=False,
        model_id="compact_typed_s42_full_v1",
        actual_ranker="compact_gnn",
        torch_imported=False,
        candidates_count=2,
        score_span=0.0,
        top_margin=0.0,
    )
    w_flat, ov_fl, reason_fl, _ = _resolve_adaptive_gnn_weight(
        requested_mode="adaptive",
        outcome=flat_outcome,
        anchor_files=set(),
        lexical_concentration=0.20,
    )
    assert w_flat == 0.0
    assert ov_fl is True
    assert reason_fl == "degenerate_gnn_scores"

    # 5. Degraded fallback overrides to 0.0.
    deg_outcome = _GNNPriorOutcome(
        priors={"app/a.py": 0.9},
        ms=5.0,
        ok=True,
        degraded=True,
        model_id="deterministic_lexical",
        actual_ranker="light_c1",
        torch_imported=False,
        candidates_count=1,
        score_span=0.5,
        top_margin=0.0,
        fallback_reason="missing_gnn_bundle",
    )
    w_deg, ov_deg, reason_deg, _ = _resolve_adaptive_gnn_weight(
        requested_mode="adaptive",
        outcome=deg_outcome,
        anchor_files=set(),
        lexical_concentration=0.10,
    )
    assert w_deg == 0.0
    assert ov_deg is True
    assert reason_deg == "missing_gnn_bundle"


def test_gnn_discovers_and_promotes_unretrieved_file_before_symbol_seeding(
    tmp_path: Path,
) -> None:
    repo, cache = _build_multi_file_repo(tmp_path)
    # Add a structurally connected file whose name doesn't overlap the query words
    (repo / "app" / "hidden_guard.py").write_text(
        "def validate_invariant_gate(obj: dict) -> None:\n"
        "    if not obj:\n"
        "        raise ValueError('empty payload rejected')\n",
        encoding="utf-8",
    )
    sync(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))

    class _StubGNNEngine:
        def locate(self, *_args: Any, **_kwargs: Any) -> LocateResult:
            rm = RankingMetadata(
                requested_mode="graph",
                actual_ranker="compact_gnn",
                model_id="compact_typed_s42_full_v1",
                model_version="1.0",
                health_status=ModelHealth.READY,
                degraded=False,
                fallback_reason=None,
                protect_direct_anchors=True,
                anchor_retention_enforced=True,
                schema_digest="sha",
                ontology_schema_hash="onto",
                dataset_digest=None,
                ranking_ms=1.0,
                weights_load_ms=0.1,
                artifact_size_bytes=100,
            )
            cands = (
                RankedCandidate(
                    rank=1,
                    file_id=1,
                    path="app/hidden_guard.py",
                    score=3.5,
                    base_score=1.0,
                    c1_rank=1,
                    is_direct_anchor=False,
                    anchor_retained_in_pool=False,
                    in_projected_graph=True,
                    channels=("graph",),
                    protection="none",
                    parse_status="OK",
                    sha256="",
                ),
                RankedCandidate(
                    rank=2,
                    file_id=2,
                    path="app/routes.py",
                    score=1.0,
                    base_score=1.0,
                    c1_rank=2,
                    is_direct_anchor=False,
                    anchor_retained_in_pool=False,
                    in_projected_graph=True,
                    channels=("graph",),
                    protection="none",
                    parse_status="OK",
                    sha256="",
                ),
            )
            return LocateResult(
                snapshot_id="s",
                generation=1,
                workspace_id="w",
                retrieval_status="OK",
                evidence_strength="strong",
                regime="graph",
                degraded_reasons=(),
                candidates=cands,
                ranking=rm,
                retrieval_ms=1.0,
                total_ms=2.0,
                projected_nodes=4,
                projected_edges=3,
                total_pool_size=2,
                query_compacted=False,
            )

    with pin_snapshot(repo, cache_dir=cache) as snap:
        res = run_v3_locate_bug(
            snap,
            query="Why does invoice patch fail validation?",
            max_bytes=4800,
            config=V3Config(v3_engine=True, v3_use_gnn=True, v3_gnn_mode="adaptive"),
            engine=_StubGNNEngine(),  # type: ignore[arg-type]
        )

    diag = res.retrieval.gnn_diagnostics
    assert diag.gnn_active is True
    assert "app/hidden_guard.py" in diag.files_promoted_by_gnn
    # Because GNN ran BEFORE prelim_files symbol promotion, validate_invariant_gate joined symbols!
    sym_names = {c.symbol.short_name for c in res.retrieval.all_symbol_candidates}
    assert "validate_invariant_gate" in sym_names


def test_mcp_v3_logs_local_gnn_diagnostics_without_llm_leakage(
    tmp_path: Path,
) -> None:
    import json

    repo, cache = _build_multi_file_repo(tmp_path)
    log_path = tmp_path / "mcp_v3.jsonl"
    cfg = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        wire_format="markdown",
        tool_profile="compact",
        log_file=log_path,
        v3_engine=True,
        v3_gnn_mode="adaptive",
    )
    state = MCPAppState(cfg)
    try:
        res = handle_locate_bug(
            state,
            LocateBugArgs(query="Invoice patch fails when tax_code or currency is missing."),
            protocol_version="2025-03-26",
        )
        assert not res.is_error
        txt = str(getattr(res.content[0], "text", ""))
        assert "validate_tax_payload" in txt
        assert "gnn_weight" not in txt
        assert "compact_typed_s42_full_v1" not in txt
    finally:
        state.close()

    rows = [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    v3_rows = [r for r in rows if r.get("msg") == "tool.locate_bug.v3"]
    assert len(v3_rows) == 1
    ev = v3_rows[0]
    assert ev["gnn_mode"] == "adaptive"
    assert ev["gnn_executed"] is True
    assert ev["gnn_model_id"] == "compact_typed_s42_full_v1"
    assert ev["torch_imported"] is False
    assert isinstance(ev["gnn_weight"], float) and ev["gnn_weight"] > 0.0


def test_focus_centered_trimming_preserves_late_callsite_and_idf_guards() -> None:
    lines = [
        "def process_config(cfg):",
        "    # boiler 1",
        "    # boiler 2",
        "    # boiler 3",
        "    # boiler 4",
        "    # boiler 5",
        "    # boiler 6",
        "    if cfg.alpha == '':",
        "        return False",
        "    if cfg.beta == '':",
        "        return False",
        "    if cfg.missing_token == '':",
        "        return False",
        "    return dispatch_downstream(cfg)",
    ]
    sp = SlicedSpan(
        file_path="pkg/config_handler.py",
        symbol_qualname="process_config",
        line_start=100,
        line_end=100 + len(lines) - 1,
        text="\n".join(lines),
        file_sha256="abc",
        is_complete_body=True,
        is_excerpt=False,
        role="validator",
    )
    # Focus line is the very last line (L113: dispatch_downstream); naive top-down trim drops it!
    trimmed = _trim_span_to_budget(
        sp,
        290,
        focus_lines=(113,),
        stems=("missing", "token"),
    )
    assert trimmed is not None
    assert "dispatch_downstream" in trimmed.text
    assert "missing_token" in trimmed.text
    assert trimmed.line_start > 100
    assert trimmed.line_end == 113
    assert trimmed.is_excerpt is True
