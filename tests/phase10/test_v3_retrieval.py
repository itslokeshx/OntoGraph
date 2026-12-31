"""Phase 10 / Section 7B: V3 multi-channel retrieval, intent parsing, RRF, and GNN prior tests."""

from __future__ import annotations

import sys
from pathlib import Path

from ontograph.api import SyncOptions, sync
from ontograph.snapshots import pin_snapshot
from ontograph.v3 import V3Config
from ontograph.v3.aux_store import V3AuxIndex
from ontograph.v3.retrieval import parse_intent, retrieve_candidates


def test_parse_intent_strips_filler_preserves_literals_and_splits_symptoms() -> None:
    q = (
        'A public client without a secret cannot be saved in the web form '
        'with error "missing secret". '
        "When configured through the API, sign-in still fails before token exchange. "
        "Identify the mechanism, affected files and functions, and the execution path. "
        "Explain a suitable fix using exact source evidence. Work read-only. Do not edit files."
    )
    intent = parse_intent(q)
    assert intent.mode == "multi_symptom"
    assert len(intent.symptoms) == 2
    assert "missing secret" in intent.literals
    assert "update" not in intent.operations  # "Do not edit files" must NOT trigger mutation op!
    assert "signin" in intent.operations
    assert "exchange" in intent.operations
    assert intent.has_validation_cue is True
    # Instruction boilerplate stripped from cleaned lexical query
    for filler in ("identify", "mechanism", "execution", "readonly", "suitable"):
        assert filler not in intent.cleaned_query.split()

    # Single-symptom behavioral prompt without UI keywords must not trigger "render" via "suitable"
    q2 = (
        "When two clients update the same document at the same time, items are duplicated. "
        "Explain a suitable fix. Work read-only. Do not edit files."
    )
    i2 = parse_intent(q2)
    assert i2.has_concurrency_cue is True
    assert "render" not in i2.operations
    assert "update" in i2.operations


def test_schema_demotion_on_behavioral_vs_validator_and_explicit_schema_query(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "schema_vs_mut"
    cache = tmp_path / "cache"
    (repo / "app" / "schema").mkdir(parents=True)
    (repo / "app" / "repo").mkdir(parents=True)

    # Noun-heavy schema file packed with domain terms + a real validator inside schema!
    (repo / "app" / "schema" / "order_schema.py").write_text(
        """
class OrderPayload:
    '''Order items, line_items, shipping_notes, description, customer_notes, subtotal.'''
    items: list[str]
    line_items: list[str]
    shipping_notes: list[str]
    description: str

def filter_order_search(order_items: list[str], shipping_notes: list[str], description: str) -> str:
    return f"{order_items} {shipping_notes} {description}"

def validate_order_discount(order_items: list[str], discount: float) -> None:
    if discount < 0 or discount > 100:
        raise ValueError("invalid order discount")
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "app" / "repo" / "order_repo.py").write_text(
        """
class OrderRepository:
    def patch_order(self, order_id: str, description: str) -> None:
        record = self.session.get(order_id)
        record.description = description
        self.session.commit()
""".strip()
        + "\n",
        encoding="utf-8",
    )

    sync(repo, SyncOptions(cache_dir=cache))
    with pin_snapshot(repo, cache_dir=cache) as snap, V3AuxIndex.open_for_snapshot(snap) as aux:
        # 1. Behavioral concurrent-update query: decisive repo mutation beats passive schema helper!
        i_beh = parse_intent(
            "When multiple clients update the same order at the same time, order items and "
            "shipping notes are duplicated even when only the description changes."
        )
        r_beh = retrieve_candidates(
            snap, aux, i_beh, config=V3Config(v3_engine=True, v3_use_gnn=False)
        )
        top_names = [s.symbol.qualname for s in r_beh.all_symbol_candidates[:4]]
        assert "OrderRepository.patch_order" in top_names
        patch_rank = top_names.index("OrderRepository.patch_order")
        filter_rank = (
            top_names.index("filter_order_search") if "filter_order_search" in top_names else 99
        )
        assert patch_rank < filter_rank

        # 2. Real validator defect inside schema/ MUST still surface `validate_order_discount`!
        i_val = parse_intent(
            "Order discount validation rejects valid discount percentages or fails to validate."
        )
        r_val = retrieve_candidates(
            snap, aux, i_val, config=V3Config(v3_engine=True, v3_use_gnn=False)
        )
        assert any(
            s.symbol.qualname == "validate_order_discount"
            for s in r_val.all_symbol_candidates[:3]
        )

        # 3. Explicit schema query MUST return the schema class `OrderPayload`!
        i_sch = parse_intent("What fields are in the OrderPayload schema definition?")
        assert i_sch.wants_schema_or_type is True
        r_sch = retrieve_candidates(
            snap, aux, i_sch, config=V3Config(v3_engine=True, v3_use_gnn=False)
        )
        assert any(s.symbol.qualname == "OrderPayload" for s in r_sch.all_symbol_candidates[:3])


def test_category_quotas_and_gnn_off_on_and_semantic_without_torch(tmp_path: Path) -> None:
    repo = tmp_path / "quota_repo"
    cache = tmp_path / "cache"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "gen").mkdir(parents=True)

    (repo / "src" / "billing.py").write_text(
        """
class BillingProcessor:
    def charge_invoice(self, invoice_id: str, amount: int) -> bool:
        self.session.commit()
        return amount > 0
""".strip()
        + "\n",
        encoding="utf-8",
    )
    for i in range(12):
        (repo / "tests" / f"test_billing_{i}.py").write_text(
            f"def test_charge_invoice_{i}():\n"
            f"    # invoice amount charge billing\n    assert True\n",
            encoding="utf-8",
        )
        (repo / "gen" / f"billing_{i}.pb.py").write_text(
            f"class InvoiceProto{i}:\n    # invoice amount charge billing\n    amount: int = {i}\n",
            encoding="utf-8",
        )

    sync(repo, SyncOptions(cache_dir=cache))
    with pin_snapshot(repo, cache_dir=cache) as snap, V3AuxIndex.open_for_snapshot(snap) as aux:
        intent = parse_intent("BillingProcessor.charge_invoice fails when charging an invoice")
        r_off = retrieve_candidates(
            snap,
            aux,
            intent,
            config=V3Config(v3_engine=True, v3_use_gnn=False, v3_semantic=False),
        )
        r_on = retrieve_candidates(
            snap,
            aux,
            intent,
            config=V3Config(v3_engine=True, v3_use_gnn=True, v3_semantic=True),
        )
        assert r_off.gnn_active is False and r_off.semantic_active is False
        assert r_on.semantic_active is True
        assert r_off.file_candidates[0].file_path == "src/billing.py"
        assert r_on.file_candidates[0].file_path == "src/billing.py"
        assert r_off.all_symbol_candidates[0].symbol.qualname == "BillingProcessor.charge_invoice"
        assert r_on.all_symbol_candidates[0].symbol.qualname == "BillingProcessor.charge_invoice"
        # Invariant: Pure NumPy path never imports torch!
        assert "torch" not in sys.modules
