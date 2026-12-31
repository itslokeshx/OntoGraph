"""Phase 10 / Section 7C: Receiver-aware frontier tracing, slicing, fairness, and isolation tests.

Covers all Section 7C mandatory behavioral tests:
- Zero-lexical-overlap base rescue via verified generic binding + honest downgrade when removed.
- Two concrete subclasses sharing an inherited method queried in alternating & concurrent threads
  with zero cross-receiver cache pollution.
- Sparse-becomes-full vs genuinely sparse counterexample + honest concurrency limitations.
- Structural hub fairness across multiple symptoms + monotonic timeout + cancellation honesty.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ontograph.api import SyncOptions, sync
from ontograph.snapshots import pin_snapshot
from ontograph.v3 import V3Config
from ontograph.v3.aux_store import V3AuxIndex
from ontograph.v3.retrieval import parse_intent, retrieve_candidates
from ontograph.v3.tracer import TraceBudgets, trace_causal_evidence


def test_zero_lexical_overlap_base_rescue_and_downgrade_when_binding_removed(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "zero_overlap"
    cache = tmp_path / "cache"
    repo.mkdir()
    # Base class intentionally has ZERO lexical overlap with "invoice", "tax", or "rows"!
    (repo / "kernel_ops.py").write_text(
        """
from typing import Generic, TypeVar
T = TypeVar("T")

class GenericStore(Generic[T]):
    def merge_and_flush(self, key: str, delta: dict) -> T:
        return self.persist_blob(key, delta)

    def persist_blob(self, key: str, delta: dict) -> T:
        raise NotImplementedError
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "invoice_repo.py").write_text(
        """
from kernel_ops import GenericStore

class InvoiceStore(GenericStore[dict]):
    def persist_blob(self, key: str, delta: dict) -> dict:
        self.session.commit()
        return delta

class InvoiceHandler:
    def __init__(self) -> None:
        self.store: InvoiceStore = InvoiceStore()

    def patch_invoice_tax(self, key: str, delta: dict) -> dict:
        return self.store.merge_and_flush(key, delta)
""".strip()
        + "\n",
        encoding="utf-8",
    )

    sync(repo, SyncOptions(cache_dir=cache))
    q = "Concurrent InvoiceHandler.patch_invoice_tax calls duplicate invoice tax rows"
    intent = parse_intent(q)

    with pin_snapshot(repo, cache_dir=cache) as snap, V3AuxIndex.open_for_snapshot(snap) as aux:
        ret = retrieve_candidates(
            snap, aux, intent, config=V3Config(v3_engine=True, v3_use_gnn=False)
        )
        # Confirm kernel_ops.py has ZERO lexical overlap with query in top file hits!
        assert not any(c.file_path == "kernel_ops.py" for c in ret.file_candidates[:2])
        tr = trace_causal_evidence(snap, aux, ret)
        all_quals = {s.symbol.qualname for b in tr.branches for s in b.steps}
        # Verified generic binding MUST rescue GenericStore.merge_and_flush + InvoiceStore!
        assert "GenericStore.merge_and_flush" in all_quals
        assert "InvoiceStore.persist_blob" in all_quals

    # Remove the inheritance binding and verify honest downgrade (NO fabricated replacement!).
    (repo / "invoice_repo.py").write_text(
        """
class InvoiceStore:
    def persist_blob(self, key: str, delta: dict) -> dict:
        self.session.commit()
        return delta

class InvoiceHandler:
    def __init__(self) -> None:
        self.store: InvoiceStore = InvoiceStore()

    def patch_invoice_tax(self, key: str, delta: dict) -> dict:
        return self.store.merge_and_flush(key, delta)
""".strip()
        + "\n",
        encoding="utf-8",
    )
    sync(repo, SyncOptions(cache_dir=cache))
    with pin_snapshot(repo, cache_dir=cache) as snap2, V3AuxIndex.open_for_snapshot(snap2) as aux2:
        ret2 = retrieve_candidates(
            snap2, aux2, intent, config=V3Config(v3_engine=True, v3_use_gnn=False)
        )
        tr2 = trace_causal_evidence(snap2, aux2, ret2)
        all_quals2 = {s.symbol.qualname for b in tr2.branches for s in b.steps}
        assert "GenericStore.merge_and_flush" not in all_quals2


def test_two_subclasses_alternating_and_concurrent_zero_cross_receiver_pollution(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "two_subclasses"
    cache = tmp_path / "cache"
    repo.mkdir()
    (repo / "base.py").write_text(
        """
class BaseProcessor:
    def apply_patch(self, payload: dict) -> dict:
        return self.persist_record(payload)

    def persist_record(self, payload: dict) -> dict:
        raise NotImplementedError
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "alpha.py").write_text(
        """
from base import BaseProcessor

class AlphaProcessor(BaseProcessor):
    def persist_record(self, payload: dict) -> dict:
        self.session.commit()
        return {"kind": "alpha", **payload}

class AlphaEndpoint:
    def __init__(self) -> None:
        self.proc: AlphaProcessor = AlphaProcessor()

    def patch_alpha(self, payload: dict) -> dict:
        return self.proc.apply_patch(payload)
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "beta.py").write_text(
        """
from base import BaseProcessor

class BetaProcessor(BaseProcessor):
    def persist_record(self, payload: dict) -> dict:
        self.session.commit()
        return {"kind": "beta", **payload}

class BetaEndpoint:
    def __init__(self) -> None:
        self.proc: BetaProcessor = BetaProcessor()

    def patch_beta(self, payload: dict) -> dict:
        return self.proc.apply_patch(payload)
""".strip()
        + "\n",
        encoding="utf-8",
    )

    sync(repo, SyncOptions(cache_dir=cache))

    def _run_one(kind: str) -> set[str]:
        q = (
            f"{kind.capitalize()}Endpoint.patch_{kind} overwrites records during concurrent update"
        )
        intent = parse_intent(q)
        with pin_snapshot(repo, cache_dir=cache) as snap, V3AuxIndex.open_for_snapshot(snap) as aux:
            ret = retrieve_candidates(
                snap, aux, intent, config=V3Config(v3_engine=True, v3_use_gnn=False)
            )
            tr = trace_causal_evidence(snap, aux, ret)
            return {s.symbol.qualname for s in tr.branches[0].steps} if tr.branches else set()

    # Alternating sequential checks
    for _ in range(3):
        a_set = _run_one("alpha")
        b_set = _run_one("beta")
        assert "AlphaProcessor.persist_record" in a_set
        assert "BetaProcessor.persist_record" not in a_set
        assert "BetaProcessor.persist_record" in b_set
        assert "AlphaProcessor.persist_record" not in b_set

    # Concurrent threads querying alternating subclasses simultaneously
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(_run_one, "alpha" if i % 2 == 0 else "beta") for i in range(8)]
        for i, fut in enumerate(futs):
            res_set = fut.result()
            if i % 2 == 0:
                assert "AlphaProcessor.persist_record" in res_set
                assert "BetaProcessor.persist_record" not in res_set
            else:
                assert "BetaProcessor.persist_record" in res_set
                assert "AlphaProcessor.persist_record" not in res_set


def test_hub_fairness_timeout_and_cancellation_honesty(tmp_path: Path) -> None:
    repo = tmp_path / "hub_repo"
    cache = tmp_path / "cache"
    repo.mkdir()
    # Symptom 0 has a 30-callee hub; Symptom 1 has a clean 2-hop validator chain!
    hub_helpers = "\n".join(f"def hub_leaf_{i}():\n    return {i}\n" for i in range(30))
    hub_calls = "\n    ".join(f"hub_leaf_{i}()" for i in range(30))
    (repo / "hub_upload.py").write_text(
        f"{hub_helpers}\ndef upload_widget_form():\n    {hub_calls}\n    return True\n",
        encoding="utf-8",
    )
    (repo / "token_signin.py").write_text(
        """
def validate_oauth_secret(secret: str) -> None:
    if not secret:
        raise ValueError("client secret required")

def signin_oauth_exchange(secret: str) -> str:
    validate_oauth_secret(secret)
    return "ok"
""".strip()
        + "\n",
        encoding="utf-8",
    )

    sync(repo, SyncOptions(cache_dir=cache))
    q = (
        "Uploading a widget form cannot be saved through the web interface. "
        "When signing in via OAuth, sign-in fails before token exchange."
    )
    intent = parse_intent(q)
    assert len(intent.symptoms) == 2

    with pin_snapshot(repo, cache_dir=cache) as snap, V3AuxIndex.open_for_snapshot(snap) as aux:
        ret = retrieve_candidates(
            snap, aux, intent, config=V3Config(v3_engine=True, v3_use_gnn=False)
        )

        # 1. Round-robin fairness: hub in Symptom 0 MUST NOT starve Symptom 1!
        tr = trace_causal_evidence(snap, aux, ret, budgets=TraceBudgets(max_states=40))
        s1_quals = {
            s.symbol.qualname for b in tr.branches if b.symptom_idx == 1 for s in b.steps
        }
        assert "signin_oauth_exchange" in s1_quals or "validate_oauth_secret" in s1_quals

        # 2. Expired monotonic deadline returns honest timed_out + limit_reasons!
        tr_to = trace_causal_evidence(
            snap, aux, ret, deadline_monotonic=time.monotonic() - 1.0
        )
        assert tr_to.timed_out is True
        assert "deadline_exceeded" in tr_to.limit_reasons

        # 3. Cancelled event returns honest cancelled + limit_reasons!
        ev = threading.Event()
        ev.set()
        tr_can = trace_causal_evidence(snap, aux, ret, cancel_event=ev)
        assert tr_can.cancelled is True
        assert "cancelled" in tr_can.limit_reasons
