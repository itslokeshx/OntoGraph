"""Acceptance tests for scripts/eval_ontograph.py (Section 3 & Section 5 invariants)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "eval_ontograph.py"


def _load_eval_module() -> Any:
    spec = importlib.util.spec_from_file_location("eval_ontograph", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["eval_ontograph"] = mod
    spec.loader.exec_module(mod)
    return mod


EV = _load_eval_module()


def test_runner_acceptance_1_inclusive_vs_disjoint_usage_normalization() -> None:
    """Inclusive OpenAI response and disjoint Anthropic event yield identical (U,W,R,O)."""
    inc = EV.normalize_usage_record(
        {
            "input": 1000,
            "cached": 600,
            "cache_write": 100,
            "output": 200,
            "reasoning": 70,
        },
        schema="openai_inclusive",
    )
    disj = EV.normalize_usage_record(
        {
            "ordinary": 300,
            "cache_write": 100,
            "cache_read": 600,
            "output": 200,
        },
        schema="anthropic_disjoint",
    )
    assert inc is not None and disj is not None
    assert inc.u_ordinary == 300
    assert inc.w_cache_write == 100
    assert inc.r_cache_read == 600
    assert inc.o_output == 200
    assert inc.reasoning_subset == 70
    assert inc.fresh == 400
    assert inc.total == 1200
    assert (disj.u_ordinary, disj.w_cache_write, disj.r_cache_read, disj.o_output) == (
        inc.u_ordinary,
        inc.w_cache_write,
        inc.r_cache_read,
        inc.o_output,
    )
    assert disj.fresh == inc.fresh == 400
    assert disj.total == inc.total == 1200


def test_runner_acceptance_2_streaming_dedup_retries_and_child_summary() -> None:
    """Streaming snapshots collapse to 1; distinct retry IDs both count; child wrapper skipped."""
    events = [
        {
            "session_id": "ses_1",
            "request_id": "req_a",
            "event_kind": "stream_snapshot",
            "seq": 1,
            "prompt_sha": "p1",
            "usage": {"ordinary": 100, "cache_write": 0, "cache_read": 0, "output": 20},
        },
        {
            "session_id": "ses_1",
            "request_id": "req_a",
            "event_kind": "final",
            "seq": 2,
            "prompt_sha": "p1",
            "usage": {"ordinary": 100, "cache_write": 0, "cache_read": 0, "output": 50},
        },
        # Real billed retry with identical prompt_sha but new request_id -> must count!
        {
            "session_id": "ses_1",
            "request_id": "req_a_retry",
            "event_kind": "final",
            "seq": 3,
            "prompt_sha": "p1",
            "usage": {"ordinary": 100, "cache_write": 0, "cache_read": 0, "output": 40},
        },
        # Duplicate child summary wrapper -> must not inflate cost!
        {
            "session_id": "ses_1",
            "request_id": "summary_1",
            "event_kind": "child_summary",
            "is_summary_wrapper": True,
            "child_request_ids": ["req_a", "req_a_retry"],
            "usage": {"ordinary": 200, "cache_write": 0, "cache_read": 0, "output": 90},
        },
    ]
    rec = EV.reconcile_provider_events(events)
    assert len(rec) == 2
    ids = [r["request_id"] for r in rec]
    assert ids == ["req_a", "req_a_retry"]
    # req_a must hold the final output (50), not the intermediate snapshot (20).
    assert rec[0]["usage"]["output"] == 50
    assert rec[1]["usage"]["output"] == 40


def test_runner_acceptance_3_timeout_missing_receipt_and_zero_correct_denominator(
    tmp_path: Path,
) -> None:
    """Timeout retains partial usage; missing receipt is unresolved; 0 correct -> undefined."""
    exp_timeout = tmp_path / "timeout.json"
    exp_timeout.write_text(
        json.dumps(
            {
                "info": {
                    "id": "ses_to",
                    "tokens": {
                        "input": 500,
                        "output": 30,
                        "reasoning": 10,
                        "cache": {"read": 200, "write": 0},
                    },
                },
                "messages": [
                    {"type": "user", "text": "bug prompt"},
                    {
                        "id": "m1",
                        "type": "assistant",
                        "finish": "timeout",
                        "tokens": {
                            "input": 500,
                            "output": 30,
                            "reasoning": 10,
                            "cache": {"read": 200, "write": 0},
                        },
                        "content": [],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    parsed_to = EV.parse_opencode_export(exp_timeout)
    assert parsed_to["all_in"]["total"] == 740
    assert parsed_to["requests"][0]["status"] == "timeout"

    exp_missing = tmp_path / "missing_usage.json"
    exp_missing.write_text(
        json.dumps(
            {
                "info": {"id": "ses_miss"},
                "messages": [
                    {"type": "user", "text": "bug prompt"},
                    {"id": "m1", "type": "assistant", "content": []},
                ],
            }
        ),
        encoding="utf-8",
    )
    parsed_miss = EV.parse_opencode_export(exp_missing)
    assert parsed_miss["cost_unresolved"] is True

    # Zero correct completions in candidate arm -> undefined tokens_per_correct.
    prompt_sha = parsed_to["prompt_sha256"]
    sc = EV.compute_scorecard(
        expected_cells=[
            {
                "trial_key": "t_ctrl",
                "task_id": "mealie",
                "arm": "A",
                "block": 1,
                "prompt_sha256": prompt_sha,
            },
            {
                "trial_key": "t_cand",
                "task_id": "mealie",
                "arm": "C",
                "block": 1,
                "prompt_sha256": prompt_sha,
            },
        ],
        ingested_by_trial={
            "t_ctrl": {**parsed_to, "session_id": "ses_ctrl"},
            "t_cand": {**parsed_to, "session_id": "ses_cand"},
        },
        verdicts_by_trial={
            "t_ctrl": {"trial_key": "t_ctrl", "accepted": True},
            "t_cand": {"trial_key": "t_cand", "accepted": False},
        },
        control_arm="A",
        candidate_arm="C",
    )
    assert sc["candidate"]["full_successes"] == 0
    assert sc["candidate"]["tokens_per_correct"] is None
    assert sc["candidate"]["tokens_per_correct_status"] == "undefined_zero_correct"


def test_runner_acceptance_4_confirmatory_blocks_and_reexport_dedup(tmp_path: Path) -> None:
    """Broken branch, prompt mismatch, missing trial, crossed session block; re-export dedupes."""
    base_export = {
        "info": {
            "id": "ses_dup_1",
            "tokens": {
                "input": 400,
                "output": 50,
                "reasoning": 0,
                "cache": {"read": 100, "write": 0},
            },
        },
        "messages": [
            {"type": "user", "text": "exact symptom prompt"},
            {
                "id": "m1",
                "type": "assistant",
                "finish": "stop",
                "tokens": {
                    "input": 400,
                    "output": 50,
                    "reasoning": 0,
                    "cache": {"read": 100, "write": 0},
                },
                "content": [],
            },
        ],
    }
    p1 = tmp_path / "run_a.json"
    p2 = tmp_path / "run_a_copy.json"
    p1.write_text(json.dumps(base_export), encoding="utf-8")
    p2.write_text(json.dumps(base_export), encoding="utf-8")

    # Re-exporting an existing session must NOT create a new repetition.
    ing = EV.ingest_export_paths([p1, p2])
    assert ing["attempts_count"] == 1
    assert len(ing["duplicates_skipped"]) == 1

    parsed = EV.parse_opencode_export(p1)
    good_sha = parsed["prompt_sha256"]

    # 1. Broken branch blocks.
    sc_branch = EV.compute_scorecard(
        expected_cells=[{"trial_key": "t1", "task_id": "m", "arm": "A", "prompt_sha256": good_sha}],
        ingested_by_trial={"t1": parsed},
        verdicts_by_trial={"t1": {"accepted": True}},
        expected_branch_ok=False,
    )
    assert sc_branch["confirmatory_allowed"] is False
    assert "broken_or_mismatched_branch" in sc_branch["blocking_reasons"]

    # 2. Prompt mismatch blocks.
    sc_pm = EV.compute_scorecard(
        expected_cells=[
            {"trial_key": "t1", "task_id": "m", "arm": "A", "prompt_sha256": "deadbeef"}
        ],
        ingested_by_trial={"t1": parsed},
        verdicts_by_trial={"t1": {"accepted": True}},
    )
    assert sc_pm["confirmatory_allowed"] is False
    assert any("prompt_mismatch" in r for r in sc_pm["blocking_reasons"])

    # 3. Missing planned trial blocks.
    sc_miss = EV.compute_scorecard(
        expected_cells=[
            {"trial_key": "t1", "task_id": "m", "arm": "A", "prompt_sha256": good_sha},
            {"trial_key": "t2", "task_id": "m", "arm": "C", "prompt_sha256": good_sha},
        ],
        ingested_by_trial={"t1": parsed},
        verdicts_by_trial={"t1": {"accepted": True}},
    )
    assert sc_miss["confirmatory_allowed"] is False
    assert any("missing_receipt:t2" in r for r in sc_miss["blocking_reasons"])

    # 4. Crossed / reused session ID across two trials blocks.
    sc_cross = EV.compute_scorecard(
        expected_cells=[
            {"trial_key": "t1", "task_id": "m", "arm": "A", "prompt_sha256": good_sha},
            {"trial_key": "t2", "task_id": "m", "arm": "C", "prompt_sha256": good_sha},
        ],
        ingested_by_trial={"t1": parsed, "t2": parsed},
        verdicts_by_trial={"t1": {"accepted": True}, "t2": {"accepted": True}},
    )
    assert sc_cross["confirmatory_allowed"] is False
    assert any("crossed_or_duplicate_session" in r for r in sc_cross["blocking_reasons"])


def test_runner_acceptance_5_bytes_tokens_multibyte_wrappers_and_duplication() -> None:
    """Separately measures UTF-8 bytes, multibyte delta, wrappers, duplication & host truncation."""
    md = "# Bug Localization\n```python\n10| def greet():\n11|     return 'héllo 世界 🚀'\n```\n"
    sizing = EV.measure_payload_sizing(
        md,
        structured_payload={"text": md},
        host_visible_text=md[:35],
    )
    assert sizing["utf8_bytes"] > sizing["char_count"]
    assert sizing["multibyte_extra_bytes"] > 0
    assert sizing["line_label_bytes"] > 0
    assert sizing["markdown_wrapper_bytes"] > 0
    assert sizing["code_body_bytes"] > 0
    assert sizing["structured_payload_bytes"] > 0
    assert sizing["duplicate_structured_bytes"] > 0
    assert sizing["host_truncated"] is True
    assert sizing["host_visible_bytes"] < sizing["utf8_bytes"]
    assert sizing["byte_est_tokens"] > 0
    assert sizing["ref_est_tokens"] > 0
    assert sizing["tokenizer_proxy_tokens"] > 0


def test_arm_c_fixture_rejects_stale_and_negative_omission_fails_grader(tmp_path: Path) -> None:
    """Arm C rejects source drift & missing files; negative omission fixture fails fact grader."""
    # Build miniature Memos-shaped fixture to verify build_verified_arm_c_payload validation.
    ws = tmp_path / "mini_memos"
    (ws / "web/src/components").mkdir(parents=True)
    (ws / "core/identityprovider").mkdir(parents=True)
    (ws / "server/api").mkdir(parents=True)
    (ws / "provider/idp/oauth2").mkdir(parents=True)

    # Create padded files matching line ranges so memos_negative_omission succeeds cleanly.
    dlg_lines = (
        ["// pad"] * 301
        + [
            "const allowConfirmAction = () => {",
            "  if (!clientSecret) return false;",
            "  if (normalizeScopes(oauth2Scopes).length === 0) return false;",
            "  return true;",
            "};",
        ]
        + ["// pad"] * 25
    )
    (ws / "web/src/components/CreateIdentityProviderDialog.tsx").write_text(
        "\n".join(dlg_lines) + "\n", encoding="utf-8"
    )
    idp_lines = (
        ["// pad"] * 41
        + [
            "func validateOAuth2Config(config *OAuth2Config) error {",
            "  for _, s := range config.Scopes { _ = s }",
            "  return nil",
            "}",
        ]
        + ["// pad"] * 30
    )
    (ws / "core/identityprovider/identityprovider.go").write_text(
        "\n".join(idp_lines) + "\n", encoding="utf-8"
    )

    fp = EV.fingerprint_source_tree(ws)
    neg = EV.build_verified_arm_c_payload(
        ws, "memos_negative_omission", expected_tree_sha256=fp["tree_sha256"]
    )
    grade = EV.grade_text_against_facts(neg["rendered_markdown"], EV.MEMOS_PRIVATE_FACTS)
    assert grade["all_covered"] is False

    # Mutate file -> fingerprint mismatch MUST raise ValueError!
    (ws / "core/identityprovider/identityprovider.go").write_text("// changed\n", encoding="utf-8")
    with pytest.raises(ValueError, match="fingerprint mismatch"):
        EV.build_verified_arm_c_payload(
            ws, "memos_negative_omission", expected_tree_sha256=fp["tree_sha256"]
        )

    # Verify zero Arm C proxy/fixture references leaked into src/ontograph/!
    for py_file in (REPO_ROOT / "src" / "ontograph").rglob("*.py"):
        body = py_file.read_text(encoding="utf-8", errors="ignore")
        assert "ARM_C_FIXTURE_SPECS" not in body
        assert "arm_c_mcp_proxy" not in body
        assert "mealie_primary_4800" not in body
