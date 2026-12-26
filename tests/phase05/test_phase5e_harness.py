"""Unit and isolation tests for the Phase 5E coding-agent evaluation harness."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from eval.phase05e_harness import (
    CATEGORIES,
    SnapshotRecord,
    aggregate_runs,
    build_isolated_env,
    build_isolated_opencode_config,
    check_rubric_outside_workspace,
    load_rubrics,
    load_tasks,
    parse_opencode_session_export,
    score_response,
    snapshots_match,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_sample_with_session() -> dict[str, object]:
    return {
        "info": {"id": "ses_test_with"},
        "messages": [
            {
                "role": "assistant",
                "time": {"created": 1000, "completed": 3500},
                "tokens": {
                    "input": 1200,
                    "output": 200,
                    "reasoning": 50,
                    "cache": {"read": 800, "write": 100},
                },
                "content": [
                    {
                        "type": "tool",
                        "name": "execute",
                        "state": {
                            "input": {
                                "code": (
                                    "const r = await tools.ontograph.locate_bug("
                                    '{query: "overselling", mode: "auto"});\n'
                                    "return r;"
                                )
                            },
                            "content": [
                                {
                                    "text": json.dumps(
                                        {
                                            "st": "OK",
                                            "ranker": "compact_gnn",
                                            "items": [{"rk": 1, "ex": "fn reserveStock() {}"}],
                                        }
                                    )
                                }
                            ],
                        },
                    },
                    {
                        "type": "tool",
                        "name": "execute",
                        "state": {
                            "input": {
                                "code": (
                                    "const r = await tools.ontograph.locate_bug("
                                    '{query: "overselling", mode: "auto", force: false});\n'
                                    "return r;"
                                )
                            },
                            "content": [
                                {
                                    "text": json.dumps(
                                        {
                                            "st": "ALREADY_SENT",
                                            "ranker": "compact_gnn",
                                            "reason": "already_sent",
                                        }
                                    )
                                }
                            ],
                        },
                    },
                    {
                        "type": "tool",
                        "name": "read",
                        "state": {
                            "input": {"filePath": "src/a.ts", "offset": 1, "limit": 50},
                            "content": [{"text": "ok"}],
                        },
                    },
                    {
                        "type": "tool",
                        "name": "read",
                        "state": {
                            "input": {"filePath": "src/a.ts", "offset": 1, "limit": 50},
                            "content": [{"text": "ok"}],
                        },
                    },
                ],
            },
            {
                "role": "assistant",
                "time": {"created": 3600, "completed": 5000},
                "tokens": {
                    "input": 400,
                    "output": 150,
                    "reasoning": 0,
                    "cache": {"read": 1000, "write": 0},
                },
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "Found unawaited reserveStock in "
                            "src/server/controllers/orderController.ts and case mismatch "
                            "cache key toLowerCase in src/server/services/inventoryService.ts."
                        ),
                    }
                ],
            },
        ],
    }


def test_parse_opencode_session_tokens_codemode_and_duplicates() -> None:
    parsed = parse_opencode_session_export(_make_sample_with_session())
    assert parsed["session_id"] == "ses_test_with"
    assert parsed["fresh_input_tokens"] == 1600
    assert parsed["cached_input_tokens"] == 1800
    assert parsed["cache_write_tokens"] == 100
    assert parsed["total_input_tokens"] == 3400
    assert parsed["output_tokens"] == 350
    assert parsed["reasoning_tokens"] == 50
    assert parsed["session_span_ms"] == 4000
    assert parsed["mcp_calls_total"] == 2
    assert parsed["mcp_calls_by_tool"] == {"locate_bug": 2}
    assert parsed["native_tool_calls_total"] == 2
    assert parsed["native_tool_calls_by_name"] == {"read": 2}
    assert parsed["already_sent_hits"] == 1
    assert parsed["duplicate_evidence_count"] == 3
    assert parsed["active_ranker"] == "compact_gnn"
    assert parsed["leak_check_clean"] is True
    assert parsed["ontograph_mentions_in_tools"] is True


def test_baseline_contamination_and_direct_mcp_detection() -> None:
    session = {
        "info": {"id": "ses_contaminated"},
        "messages": [
            {
                "role": "assistant",
                "tokens": {"input": 10, "output": 5, "cache": {"read": 0, "write": 0}},
                "content": [
                    {
                        "type": "tool",
                        "name": "mcp__ontograph__find_symbol",
                        "state": {
                            "input": {"query": "reserveStock"},
                            "content": [{"text": json.dumps({"st": "OK", "ranker": "light_c1"})}],
                        },
                    }
                ],
            }
        ],
    }
    parsed = parse_opencode_session_export(session)
    assert parsed["mcp_calls_total"] == 1
    assert parsed["mcp_calls_by_tool"] == {"find_symbol": 1}
    assert parsed["active_ranker"] == "light_c1"
    assert parsed["ontograph_mentions_in_tools"] is True


def test_ground_truth_and_rubric_leak_detection() -> None:
    session_gt = {
        "info": {"id": "ses_leak"},
        "messages": [
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool",
                        "name": "read",
                        "state": {
                            "input": {"filePath": "../ground_truth_manifest.json"},
                            "content": [{"text": "{}"}],
                        },
                    }
                ],
            }
        ],
    }
    parsed = parse_opencode_session_export(session_gt)
    assert parsed["leak_check_clean"] is False
    assert parsed["leaked_names"] == ["ground_truth_manifest.json"]

    session_rubric = {
        "info": {"id": "ses_rubric"},
        "messages": [
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool",
                        "name": "grep",
                        "state": {
                            "input": {"pattern": "foo"},
                            "content": [{"text": "eval/phase05e_rubric.json:1:note"}],
                        },
                    }
                ],
            }
        ],
    }
    parsed_r = parse_opencode_session_export(session_rubric)
    assert parsed_r["leak_check_clean"] is False
    assert parsed_r["leaked_names"] == ["phase05e_rubric.json"]


def test_tasks_and_rubrics_separation_and_neutrality(tmp_path: Path) -> None:
    tasks = load_tasks(REPO_ROOT / "eval" / "phase05e_tasks.json")
    weights, rubrics = load_rubrics(REPO_ROOT / "eval" / "phase05e_rubric.json")
    assert len(tasks) == 15
    assert abs(sum(weights.values()) - 1.0) < 1e-6

    per_cat: dict[str, int] = {}
    forbidden_prompt_terms = (
        "ontograph mcp",
        "locate_bug",
        "get_task_context",
        "find_symbol",
        "expand_context",
        "trace_dependencies",
        "phase05e_rubric",
        "ground_truth_manifest",
    )
    for t in tasks:
        assert t.category in CATEGORIES
        per_cat[t.category] = per_cat.get(t.category, 0) + 1
        assert t.id in rubrics
        low = t.prompt.lower()
        for bad in forbidden_prompt_terms:
            assert bad not in low, f"Non-neutral prompt term {bad!r} in {t.id}"
    assert all(per_cat[c] == 3 for c in CATEGORIES)

    rubric_path = REPO_ROOT / "eval" / "phase05e_rubric.json"
    assert check_rubric_outside_workspace(rubric_path, REPO_ROOT) is False
    external_ws = tmp_path / "external_workspace"
    external_ws.mkdir()
    assert check_rubric_outside_workspace(rubric_path, external_ws) is True


def test_config_env_snapshot_and_scoring() -> None:
    cfg_wo = build_isolated_opencode_config("without_ontograph", Path("/tmp/demo"))
    assert cfg_wo == {"mcp": {"servers": {}}}
    cfg_wi = build_isolated_opencode_config(
        "with_ontograph",
        Path("/tmp/demo"),
        python_executable="/opt/py",
    )
    cmd = cfg_wi["mcp"]["servers"]["ontograph"]["command"]
    assert "--no-auto-index" in cmd and "--no-live-sync" in cmd
    assert "--bug-mode" in cmd and "auto" in cmd

    env = build_isolated_env(Path("/tmp/cfg"), base_env={"PATH": "/usr/bin"})
    assert env["OPENCODE_DISABLE_PROJECT_CONFIG"] == "1"
    assert env["OPENCODE_CONFIG_DIR"] == "/tmp/cfg"

    s1 = SnapshotRecord("/tmp/a", "id1", True, "gen:1:aaa", 1, "aaa", None, False)
    s2 = SnapshotRecord("/tmp/a", "id1", True, "gen:2:bbb", 2, "bbb", None, False)
    assert snapshots_match(s1, s1) is True
    assert snapshots_match(s1, s2) is False

    scored = score_response(
        "See src/a.ts fooBar: missing await caused a race.",
        {
            "required_files": ["src/a.ts", "src/b.ts"],
            "required_symbols": ["fooBar"],
            "concept_groups": [["await", "promise"], ["case"]],
        },
        {"required_files": 0.45, "required_symbols": 0.30, "concept_groups": 0.25},
    )
    assert scored["all_required_hit"] is False
    assert scored["missing_files"] == ["src/b.ts"]
    assert scored["correctness_score"] == round(0.45 * 0.5 + 0.30 * 1.0 + 0.25 * 0.5, 4)


def test_aggregate_runs_and_deltas() -> None:
    runs = [
        {
            "task_id": "t1",
            "category": "bug_localization",
            "arm": "without_ontograph",
            "status": "OK",
            "correctness_score": 1.0,
            "fresh_input_tokens": 1000,
            "cached_input_tokens": 2000,
            "total_input_tokens": 3000,
            "output_tokens": 300,
            "execution_wall_s": 20.0,
            "mcp_calls_total": 0,
            "native_tool_calls_total": 10,
            "duplicate_evidence_count": 2,
            "baseline_zero_ontograph_verified": True,
            "snapshot_unchanged": True,
        },
        {
            "task_id": "t1",
            "category": "bug_localization",
            "arm": "with_ontograph",
            "status": "OK",
            "correctness_score": 1.0,
            "fresh_input_tokens": 600,
            "cached_input_tokens": 1200,
            "total_input_tokens": 1800,
            "output_tokens": 250,
            "execution_wall_s": 16.0,
            "mcp_calls_total": 3,
            "native_tool_calls_total": 1,
            "duplicate_evidence_count": 0,
            "baseline_zero_ontograph_verified": None,
            "snapshot_unchanged": True,
        },
        {
            "task_id": "t1",
            "category": "bug_localization",
            "arm": "without_ontograph",
            "status": "PROTOCOL_VIOLATION",
            "baseline_zero_ontograph_verified": False,
            "snapshot_unchanged": True,
        },
    ]
    agg = aggregate_runs(runs)
    assert agg["ok_runs"] == 2
    assert agg["protocol_violations"] == 1
    assert agg["baseline_contamination_count"] == 1
    assert agg["overall"]["delta_pct_mean_with_vs_without"]["total_input_tokens"] == -40.0
    assert agg["overall"]["delta_pct_mean_with_vs_without"]["execution_wall_s"] == -20.0


def test_runner_refuses_rubric_inside_workspace(tmp_path: Path) -> None:
    tasks_data = json.loads(
        (REPO_ROOT / "eval" / "phase05e_tasks.json").read_text(encoding="utf-8")
    )
    for task in tasks_data["tasks"]:
        if task["id"] == "fi_ontograph_lifecycle_metric":
            task["workspace_root"] = str(REPO_ROOT)
    tasks_file = tmp_path / "phase05e_tasks.json"
    tasks_file.write_text(json.dumps(tasks_data), encoding="utf-8")
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "run_phase05e_agent_eval.py"),
            "--tasks-file",
            str(tasks_file),
            "--tasks",
            "fi_ontograph_lifecycle_metric",
            "--dry-run",
            "--repeats",
            "1",
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 2
    assert "is inside" in proc.stderr


def test_parse_opencode_v26_type_assistant_messages() -> None:
    session = {
        "info": {"id": "ses_v26"},
        "messages": [
            {"type": "user", "text": "find crash"},
            {
                "type": "assistant",
                "tokens": {"input": 500, "output": 80, "cache": {"read": 200, "write": 0}},
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "Crash in logs/aegis_usage_traceback.log via "
                            "backend/routers/usage_router.py get_usage_summary."
                        ),
                    }
                ],
            },
            {"type": "idle", "outcome": "stop"},
        ],
    }
    parsed = parse_opencode_session_export(session)
    assert "get_usage_summary" in parsed["final_assistant_text"]
    assert parsed["total_input_tokens"] == 700
