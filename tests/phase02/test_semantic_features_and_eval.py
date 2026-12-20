"""Phase 2 tests for semantic adapter isolation, 40-slot features, eval, and CLI."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.retrieval.contracts import RetrievalProfile, RetrievalRequest
from ontograph.retrieval.evaluation import (
    EvalGold,
    EvalIssue,
    run_blinded_evaluation,
    validate_phase02_bundle,
)
from ontograph.retrieval.features import (
    FEATURE_DIM,
    FEATURE_SCHEMA_DIGEST,
    load_feature_bundle,
    save_feature_bundle,
    schema_as_dict,
)
from ontograph.retrieval.semantic import (
    DeterministicDoubleAdapter,
    SemanticVectorCache,
    build_redacted_file_card,
    run_optional_semantic_channel,
)
from ontograph.retrieval.service import RetrievalService


def _make_repo(tmp_path: Path, name: str, files: dict[str, str]) -> tuple[Path, Path]:
    repo = tmp_path / name
    cache = tmp_path / f"{name}_cache"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, txt in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    return repo, cache


def test_tier0_zero_ml_imports() -> None:
    for mod in ("torch", "transformers", "sentence_transformers", "onnxruntime", "lightgbm"):
        assert mod not in sys.modules


def test_semantic_double_cache_revert_reuse_and_redaction() -> None:
    adapter = DeterministicDoubleAdapter(dim=16, model_digest="v1")
    cache = SemanticVectorCache(max_bytes=16 * 1024)

    card = build_redacted_file_card(
        path="src/pay.py",
        language="python",
        symbols=("charge",),
        snippet="Authorization: Bearer sk-SECRETKEY1234567890123456",
    )
    assert "sk-SECRETKEY" not in card

    cards_v1 = [(1, "src/pay.py", "python", "sha1", "PARSED", card)]
    hits1, st1 = run_optional_semantic_channel(
        adapter=adapter,
        cache=cache,
        workspace_id="ws1",
        generation=1,
        query_text="pay",
        file_cards=cards_v1,
    )
    assert st1["status"] == "OK" and len(hits1) == 1
    calls_after_1 = adapter.encode_calls

    # Edit card -> miss & re-encode
    cards_v2 = [(1, "src/pay.py", "python", "sha2", "PARSED", card + "\nextra line")]
    _h2, st2 = run_optional_semantic_channel(
        adapter=adapter,
        cache=cache,
        workspace_id="ws1",
        generation=2,
        query_text="pay",
        file_cards=cards_v2,
    )
    assert st2["misses"] == 1
    assert adapter.encode_calls == calls_after_1 + 1

    # Revert back to v1 content -> cache HIT, zero re-encode!
    _h3, st3 = run_optional_semantic_channel(
        adapter=adapter,
        cache=cache,
        workspace_id="ws1",
        generation=3,
        query_text="pay",
        file_cards=cards_v1,
    )
    assert st3["hits"] == 1
    assert st3["encoded_count"] == 0

    # Cross-workspace isolation -> cache MISS
    _h4, st4 = run_optional_semantic_channel(
        adapter=adapter,
        cache=cache,
        workspace_id="ws2",
        generation=1,
        query_text="pay",
        file_cards=cards_v1,
    )
    assert st4["misses"] == 1


def test_feature_schema_v1_40_slot_roundtrip_and_parity(tmp_path: Path) -> None:
    repo, cache = _make_repo(
        tmp_path,
        "feat_repo",
        {
            "src/order.py": "def update_order(oid):\n    return {'oid': oid, 'status': 'paid'}\n",
            "src/invoice.py": (
                "from src.order import update_order\ndef run(o): return update_order(o)\n"
            ),
        },
    )
    schema = schema_as_dict()
    assert schema["feature_dim"] == FEATURE_DIM == 40
    assert len(schema["slots"]) == 40

    svc = RetrievalService()
    resp, _packed, fbundle = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo),
            cache_dir=str(cache),
            query_text="update_order paid",
            emit_receipt=True,
        ),
        emit_features=True,
    )
    assert fbundle is not None
    mat = fbundle["features"]
    assert mat.dtype == np.float32
    assert mat.shape == (len(resp.full_pool), 40)
    assert np.all(np.isfinite(mat))
    # Slot 39 cochange_prebase_score must stay 0.0 without verified pre-base input
    assert np.all(mat[:, 39] == 0.0)

    npz_p, json_p = save_feature_bundle(
        tmp_path / "out",
        stem="sample",
        features=mat,
        manifest=fbundle["manifest"],
        projection=fbundle["projection"],
    )
    reloaded, rman = load_feature_bundle(npz_p, json_p)
    assert rman["schema_digest"] == FEATURE_SCHEMA_DIGEST
    assert np.array_equal(reloaded["features"], mat)


def test_fresh_vs_incremental_search_parity(tmp_path: Path) -> None:
    base_files = {
        "src/a.py": "def checkout_alpha():\n    return 'alpha'\n",
        "src/b.py": "def checkout_beta():\n    return 'beta'\n",
        "src/c.py": "def checkout_gamma():\n    return 'gamma'\n",
    }
    repo_inc, cache_inc = _make_repo(tmp_path, "inc", base_files)
    # Modify incrementally
    (repo_inc / "src/b.py").write_text(
        "def checkout_beta():\n    return 'checkout beta payment'\n", encoding="utf-8"
    )
    sync(repo_inc, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache_inc))

    # Fresh clean build of identical final state
    final_files = {
        **base_files,
        "src/b.py": "def checkout_beta():\n    return 'checkout beta payment'\n",
    }
    repo_fresh, cache_fresh = _make_repo(tmp_path, "fresh", final_files)

    svc = RetrievalService()
    r1, _, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo_inc),
            cache_dir=str(cache_inc),
            query_text="checkout beta payment",
        )
    )
    r2, _, _ = svc.retrieve(
        RetrievalRequest(
            workspace_root=str(repo_fresh),
            cache_dir=str(cache_fresh),
            query_text="checkout beta payment",
        )
    )
    assert [c.path for c in r1.full_pool] == [c.path for c in r2.full_pool]
    assert [round(c.score, 6) for c in r1.full_pool] == [round(c.score, 6) for c in r2.full_pool]


def test_blinded_eval_label_swap_invariance_and_validator(tmp_path: Path) -> None:
    repo, cache = _make_repo(
        tmp_path,
        "eval_repo",
        {
            "src/checkout.py": "def charge_order():\n    return 'charged'\n",
            "src/other.py": "def render_footer():\n    return 'footer'\n",
        },
    )
    issues = [
        EvalIssue("i1", "famA", str(repo), str(cache), "charge_order failure"),
        EvalIssue("i2", "famB", str(repo), str(cache), "nonexistent_qqq_xyz", cohort="no_answer"),
    ]
    golds_1 = [
        EvalGold("i1", ("src/checkout.py",)),
        EvalGold("i2", (), no_answer=True),
    ]
    golds_swapped = [
        EvalGold("i1", ("src/other.py",)),
        EvalGold("i2", (), no_answer=True),
    ]
    sb1, er1 = run_blinded_evaluation(issues, golds_1, n_resamples=200, seed=7)
    sb2, er2 = run_blinded_evaluation(issues, golds_swapped, n_resamples=200, seed=7)

    # Counterfactual label-swap invariance: sealed predictions must be byte-for-byte identical!
    assert sb1["sealed_sha256"] == sb2["sealed_sha256"]
    assert er1["arms"]["E"]["hit@1"] == 1.0
    assert er2["arms"]["E"]["hit@1"] == 0.0
    assert er1["arms"]["E"]["no_answer_false_confident"] == 0
    assert er1["arms"]["F"]["status"] == "NOT_RUN"
    assert er1["arms"]["G"]["status"] == "NOT_RUN"
    assert er1["arms"]["E"]["ndcg@10"]["status"] == "INCONCLUSIVE_FEW_CLUSTERS"

    # Tampered hash caught by validator
    bdir = tmp_path / "bundle"
    bdir.mkdir()
    (bdir / "predictions_sealed.json").write_text(json.dumps(sb1), encoding="utf-8")
    er_bad = {**er1, "sealed_predictions_sha256": "0" * 64}
    (bdir / "eval_results.json").write_text(json.dumps(er_bad), encoding="utf-8")
    vres = validate_phase02_bundle(bdir)
    assert not vres["valid"]
    assert "eval_results_sealed_sha256_mismatch" in vres["errors"]


def test_cli_smoke_retrieve_page_and_dogfood_ontograph(tmp_path: Path) -> None:
    repo, cache = _make_repo(
        tmp_path,
        "cli_repo",
        {f"src/f_{i}.py": f"def billing_handler_{i}():\n    return {i}\n" for i in range(10)},
    )
    bin_path = str(Path(sys.executable).parent / "ontograph")
    proc = subprocess.run(
        [
            bin_path,
            "retrieve",
            str(repo),
            "--query",
            "billing_handler",
            "--limit",
            "3",
            "--cache-dir",
            str(cache),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert out["status"] == "OK"
    assert len(out["results"]) == 3
    assert out["page"]["cursor"]
    assert out["bytes"] <= 4096

    # Page 2 works across separate CLI subprocesses
    proc2 = subprocess.run(
        [
            bin_path,
            "retrieve-page",
            str(repo),
            out["page"]["cursor"],
            "--cache-dir",
            str(cache),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    out2 = json.loads(proc2.stdout)
    assert out2["status"] == "OK"
    assert len(out2["results"]) == 3
    assert out2["offset"] == 3

    # Also test broad profile + zero-match honesty
    proc3 = subprocess.run(
        [
            bin_path,
            "retrieve",
            str(repo),
            "--query",
            "zzzyyyxxx_no_hit",
            "--profile",
            RetrievalProfile.DEFAULT.value,
            "--cache-dir",
            str(cache),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    out3 = json.loads(proc3.stdout)
    assert out3["status"] == "NO_MATCH"
