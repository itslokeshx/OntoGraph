"""Phase B regression tests: intent parsing, instruction separation, & semantic constraints."""

from __future__ import annotations

from ontograph.v3.retrieval import parse_intent


def test_single_symptom_with_multiple_instructions_does_not_split() -> None:
    q = (
        "After a socket reconnect, the web app shows duplicate desktop alerts for "
        "messages that were already received. "
        "Find the root cause across frontend and backend. "
        "Trace the client and server replay and deduplication mechanism. "
        "Return exact filenames and functions. Work read-only. Do not edit files."
    )
    intent = parse_intent(q)
    assert intent.mode == "behavioral"
    assert len(intent.symptoms) == 1
    assert len(intent.instruction_clauses) >= 4
    # Meta words must not pollute lexical query
    for meta in ("root", "cause", "frontend", "backend", "filenames", "readonly"):
        assert meta not in intent.cleaned_query.split()
    # Technical terms from instruction sentences MUST survive cleanly
    assert "replay" in intent.instruction_terms
    assert "deduplication" in intent.instruction_terms
    assert "replay" in intent.cleaned_query.split()
    # "duplicate" alone must NOT force update op or concurrency cue!
    assert "update" not in intent.operations
    assert intent.has_concurrency_cue is False
    assert "dedup" in intent.operations
    assert "replay" in intent.operations
    # Temporal & identity constraints preserved
    for c in ("after", "duplicate", "already", "reconnect"):
        assert c in intent.temporal_constraints
    assert any("after a socket reconnect" in tr.lower() for tr in intent.triggers)


def test_genuine_concurrency_and_multi_symptom_preserved() -> None:
    q_conc = (
        "When multiple clients update the same record at the same time, child rows "
        "are duplicated even if only the summary changes. Identify the mechanism."
    )
    ic = parse_intent(q_conc)
    assert ic.mode == "behavioral"
    assert len(ic.symptoms) == 1
    assert ic.has_concurrency_cue is True
    assert "update" in ic.operations
    assert "same" in ic.temporal_constraints
    assert "duplicate" in ic.temporal_constraints

    q_multi = (
        "A provider without a secret or scopes cannot be saved in the web dialog. "
        "When configured via API, sign-in still fails before token exchange. "
        "Trace both failures and explain each layer."
    )
    im = parse_intent(q_multi)
    assert im.mode == "multi_symptom"
    assert len(im.symptoms) == 2
    assert "without" in im.temporal_constraints
    assert "before" in im.temporal_constraints
    assert "still" in im.temporal_constraints
    assert im.has_validation_cue is True


def test_paraphrases_and_imperative_only_queries_remain_consistent() -> None:
    p1 = (
        "My browser keeps showing the same notification twice whenever the websocket "
        "reconnects after a brief drop."
    )
    p2 = (
        "Investigate message replay after a marker id in SQLite cache and why the web "
        "client fires a duplicate notification after reconnect."
    )
    i1 = parse_intent(p1)
    i2 = parse_intent(p2)
    assert len(i1.symptoms) == 1
    assert len(i2.symptoms) == 1
    assert "dedup" in i1.operations and "dedup" in i2.operations
    assert "replay" in i1.operations and "replay" in i2.operations
    assert "update" not in i1.operations and "update" not in i2.operations
    assert i1.has_concurrency_cue is False and i2.has_concurrency_cue is False
    assert "same" in i1.temporal_constraints and "repeated" in i1.temporal_constraints
    assert "after" in i2.temporal_constraints and "reconnect" in i2.temporal_constraints


def test_exact_anchor_and_negative_constraints() -> None:
    i_exact = parse_intent("Inspect OrderRepo.save in app/repos/orders.py")
    assert i_exact.mode == "exact"
    assert "OrderRepo.save" in i_exact.explicit_symbols
    assert "app/repos/orders.py" in i_exact.explicit_paths

    i_neg = parse_intent(
        "The worker skips cleanup only when the lease token is missing and first retry fails."
    )
    assert "only_when" in i_neg.temporal_constraints
    assert "missing" in i_neg.temporal_constraints
    assert "first" in i_neg.temporal_constraints
    assert i_neg.raw_query.startswith("The worker skips cleanup")
