"""Targeted regression tests for Phase 3C resilience, network outage, recovery, and scaling.

Simulates network outages, Retry-After headers, stale Git lock files, crashed worker temp dirs,
thermal/RAM/swap/battery safeguards, rolling throughput, and adaptive concurrency WITHOUT
disconnecting host internet or modifying Phase 1/2 code.
"""

from __future__ import annotations

import email.utils
import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest


def _load_script(name: str) -> Any:
    script_path = Path(__file__).resolve().parents[2] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_connectivity_vs_repo_error_classification_and_retry_after() -> None:
    res = _load_script("phase03_resilience")
    # Connectivity / transient errors must trigger retry & outage handling, never permanent fail.
    for msg in (
        "fatal: unable to access 'https://github.com/a/b.git/': Could not resolve host: github.com",
        "Temporary failure in name resolution",
        "error: RPC failed; curl 56 Recv failure: Connection reset by peer",
        "HTTP 429 Too Many Requests",
        "the requested URL returned error: 503",
        "TLS handshake timed out",
    ):
        assert res.is_connectivity_error(msg) is True, msg

    # Repo-specific / integrity errors must NOT look like network outages.
    for msg in (
        "ERROR: Repository not found.",
        "the requested URL returned error: 404",
        "fatal: couldn't find remote ref abc123",
        "HEAD mismatch: expected aaa, got bbb",
        "fatal: Authentication failed",
        "hard_watchdog_timeout_300.0s",
    ):
        assert res.is_connectivity_error(msg) is False, msg

    # Retry-After integer seconds and HTTP-date parsing.
    assert res.parse_retry_after("45") == 45.0
    assert res.extract_retry_after_from_text("HTTP 429; Retry-After: 75\n") == 75.0
    future = datetime.now(tz=UTC) + timedelta(seconds=90)
    http_date = email.utils.format_datetime(future, usegmt=True)
    parsed = res.parse_retry_after(http_date)
    assert parsed is not None and 80.0 <= parsed <= 95.0


def test_network_controller_outage_backoff_and_auto_recovery(tmp_path: Path) -> None:
    res = _load_script("phase03_resilience")
    probes: list[dict[str, Any]] = [
        {"ok": False, "status_code": None, "retry_after_s": None, "error": "dns_down"},
        {"ok": False, "status_code": 429, "retry_after_s": 40.0, "error": "http_429"},
        {"ok": True, "status_code": 200, "retry_after_s": None, "error": ""},
        {"ok": True, "status_code": 200, "retry_after_s": None, "error": ""},
    ]
    idx = [0]

    def fake_probe() -> dict[str, Any]:
        out = probes[min(idx[0], len(probes) - 1)]
        idx[0] += 1
        return out

    st_file = tmp_path / "network_state.json"
    nc = res.NetworkController(
        outage_threshold=3,
        stable_probes_required=2,
        probe_fn=fake_probe,
        state_path=st_file,
        jitter_fn=lambda _lo, _hi: 1.0,
    )
    assert nc.state == "ONLINE"
    assert nc.record_connectivity_failure("Connection reset") is False
    assert nc.state == "DEGRADED"
    assert nc.record_connectivity_failure("Connection reset") is False
    # Third consecutive failure triggers probe -> confirms outage -> WAITING_FOR_NETWORK.
    assert nc.record_connectivity_failure("Connection reset") is True
    assert nc.state == "WAITING_FOR_NETWORK"
    assert nc.outage_count == 1
    assert nc.last_delay_s == 5.0
    assert json.loads(st_file.read_text())["state"] == "WAITING_FOR_NETWORK"

    # Next failed recovery probe respects Retry-After: 40s (overrides 10s schedule).
    assert nc.check_recovery_once() is False
    assert nc.state == "WAITING_FOR_NETWORK"
    assert nc.last_delay_s == 40.0

    # Backoff caps strictly at 120s without Retry-After.
    assert res.compute_backoff_delay(99, jitter_fn=lambda _lo, _hi: 1.0) == 120.0
    assert [
        res.compute_backoff_delay(i, jitter_fn=lambda _lo, _hi: 1.0) for i in range(6)
    ] == [5.0, 10.0, 20.0, 30.0, 60.0, 120.0]

    # Two consecutive healthy probes required to exit WAITING_FOR_NETWORK.
    assert nc.check_recovery_once() is False
    assert nc.state == "WAITING_FOR_NETWORK"
    assert nc.check_recovery_once() is True
    assert nc.state == "ONLINE"
    assert nc.consecutive_failures == 0


def test_stale_git_lock_detection_and_cleanup(tmp_path: Path) -> None:
    res = _load_script("phase03_resilience")
    prep = _load_script("prepare_phase03_graphs")
    err = "fatal: Unable to create '/tmp/r/.git/shallow.lock': File exists."
    assert res.is_stale_git_lock_error(err) is True
    assert res.is_stale_git_lock_error("Repository not found") is False

    git_dir = tmp_path / ".git"
    (git_dir / "refs" / "heads").mkdir(parents=True)
    for rel in ("shallow.lock", "index.lock", "refs/heads/main.lock"):
        (git_dir / rel).write_text("stale", encoding="utf-8")
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    removed = prep.clear_stale_git_locks(tmp_path)
    assert removed == 3
    assert not (git_dir / "shallow.lock").exists()
    assert not (git_dir / "index.lock").exists()
    assert not (git_dir / "refs" / "heads" / "main.lock").exists()
    assert (git_dir / "HEAD").is_file()

    # Orphaned tmp_pack_* cleanup must remove temp packs while keeping real packs untouched.
    pack_dir = git_dir / "objects" / "pack"
    pack_dir.mkdir(parents=True)
    tmp_pack = pack_dir / "tmp_pack_ABC123"
    real_pack = pack_dir / "pack-deadbeef.pack"
    tmp_pack.write_bytes(b"partial")
    real_pack.write_bytes(b"valid")
    assert prep.clear_stale_tmp_packs(tmp_path) == 1
    assert not tmp_pack.exists()
    assert real_pack.is_file()


def test_adaptive_concurrency_and_rolling_throughput() -> None:
    res = _load_script("phase03_resilience")
    rt = res.RollingThroughput(window_s=600.0)
    rt.record(20, now_mono=60.0)
    rt.record(40, now_mono=120.0)
    assert rt.cpm(session_start_mono=0.0, now_mono=120.0) == pytest.approx(30.0)
    # Events older than 600s drop out of rolling 10-min window.
    rt.record(10, now_mono=700.0)
    assert rt.cpm(session_start_mono=0.0, now_mono=700.0) == pytest.approx(5.0)

    ac = res.AdaptiveConcurrency(
        initial=6, min_workers=2, max_workers=8, window_s=60.0, min_samples=5
    )
    # Pre-existing boot-time throttle count must NOT trigger a false-positive downshift.
    w = ac.observe(
        20,
        avail_ram_gb=8.0,
        swap_pps=0.0,
        cpu_temp_c=72.0,
        throttle_events=138,
        network_state="ONLINE",
        now_mono=ac._window_start + 61.0,
    )
    assert w == 8
    # Throughput deterioration after scale-up steps back cleanly 8 -> 6 and caps ceiling.
    w = ac.observe(
        10,
        avail_ram_gb=8.0,
        swap_pps=0.0,
        cpu_temp_c=72.0,
        throttle_events=138,
        network_state="ONLINE",
        now_mono=ac._window_start + 61.0,
    )
    assert w == 6
    assert "throughput_drop" in ac.last_reason
    # High temperature triggers immediate safety downshift.
    w = ac.observe(
        1,
        avail_ram_gb=8.0,
        swap_pps=0.0,
        cpu_temp_c=92.0,
        throttle_events=138,
        network_state="ONLINE",
        now_mono=ac._window_start + 5.0,
    )
    assert w == 5
    assert "high_temp" in ac.last_reason


def test_adaptive_thermal_cooldown_and_recovery_to_max_4() -> None:
    """Thermal spike drops workers safely; sustained cool temp recovers back up to max=4."""
    res = _load_script("phase03_resilience")
    t0 = 1000.0
    ac = res.AdaptiveConcurrency(
        initial=4,
        min_workers=2,
        max_workers=4,
        cooldown_s=45.0,
        recovery_s=120.0,
        fixed=False,
    )
    # Anchor baseline historical throttles (e.g. 138).
    assert (
        ac.observe(
            0,
            avail_ram_gb=10.0,
            swap_pps=0.0,
            cpu_temp_c=70.0,
            throttle_events=138,
            network_state="ONLINE",
            now_mono=t0,
        )
        == 4
    )
    # Single spike at 94C steps down 4 -> 3; immediate repeat reading respects cooldown (stays 3).
    assert (
        ac.observe(
            1,
            avail_ram_gb=10.0,
            swap_pps=0.0,
            cpu_temp_c=94.0,
            throttle_events=12840,
            network_state="ONLINE",
            now_mono=t0 + 10.0,
        )
        == 3
    )
    assert (
        ac.observe(
            1,
            avail_ram_gb=10.0,
            swap_pps=0.0,
            cpu_temp_c=94.0,
            throttle_events=12840,
            network_state="ONLINE",
            now_mono=t0 + 20.0,
        )
        == 3
    )
    # Emergency >=95C bypasses cooldown and steps down 3 -> 2.
    assert (
        ac.observe(
            1,
            avail_ram_gb=10.0,
            swap_pps=0.0,
            cpu_temp_c=95.0,
            throttle_events=12840,
            network_state="ONLINE",
            now_mono=t0 + 25.0,
        )
        == 2
    )
    assert ac.ceiling == 2
    # Returning to 68C starts recovery timer even with historical throttle count=12840!
    assert (
        ac.observe(
            0,
            avail_ram_gb=11.5,
            swap_pps=0.0,
            cpu_temp_c=68.0,
            throttle_events=12840,
            network_state="ONLINE",
            now_mono=t0 + 60.0,
        )
        == 2
    )
    # After 120s cool -> recovers 2 -> 3.
    assert (
        ac.observe(
            0,
            avail_ram_gb=11.5,
            swap_pps=0.0,
            cpu_temp_c=70.0,
            throttle_events=12840,
            network_state="ONLINE",
            now_mono=t0 + 181.0,
        )
        == 3
    )
    assert ac.ceiling == 3
    assert "thermal_recovery" in ac.last_reason
    # After another 120s cool -> recovers 3 -> 4 and stops at max_workers=4.
    assert (
        ac.observe(
            0,
            avail_ram_gb=11.5,
            swap_pps=0.0,
            cpu_temp_c=72.0,
            throttle_events=12840,
            network_state="ONLINE",
            now_mono=t0 + 302.0,
        )
        == 4
    )
    assert ac.ceiling == 4
    assert (
        ac.observe(
            0,
            avail_ram_gb=11.5,
            swap_pps=0.0,
            cpu_temp_c=65.0,
            throttle_events=12840,
            network_state="ONLINE",
            now_mono=t0 + 500.0,
        )
        == 4
    )


def test_transient_swap_and_minor_turbo_throttles_do_not_trap_at_min_workers() -> None:
    """One-off swap burst w/ ample RAM & minor turbo throttle ticks must not trap at w=2."""
    res = _load_script("phase03_resilience")
    t0 = 2000.0
    ac = res.AdaptiveConcurrency(
        initial=3, min_workers=2, max_workers=3, cooldown_s=45.0, recovery_s=90.0
    )
    assert (
        ac.observe(
            0,
            avail_ram_gb=9.3,
            swap_pps=0.0,
            cpu_temp_c=74.0,
            throttle_events=20000,
            network_state="ONLINE",
            now_mono=t0,
        )
        == 3
    )
    # Single transient swap spike with 9.3 GiB free must NOT downshift!
    assert (
        ac.observe(
            1,
            avail_ram_gb=9.3,
            swap_pps=13000.0,
            cpu_temp_c=78.0,
            throttle_events=20000,
            network_state="ONLINE",
            now_mono=t0 + 10.0,
        )
        == 3
    )
    # Modest turbo throttle ticks (+122) at 75C must NOT downshift or block recovery!
    assert (
        ac.observe(
            0,
            avail_ram_gb=9.3,
            swap_pps=0.0,
            cpu_temp_c=75.0,
            throttle_events=20122,
            network_state="ONLINE",
            now_mono=t0 + 30.0,
        )
        == 3
    )
    # Sustained real swap under <6 GiB RAM DOES downshift safely.
    assert (
        ac.observe(
            0,
            avail_ram_gb=4.2,
            swap_pps=400.0,
            cpu_temp_c=79.0,
            throttle_events=20122,
            network_state="ONLINE",
            now_mono=t0 + 40.0,
        )
        == 3
    )
    assert (
        ac.observe(
            0,
            avail_ram_gb=4.2,
            swap_pps=400.0,
            cpu_temp_c=79.0,
            throttle_events=20122,
            network_state="ONLINE",
            now_mono=t0 + 55.0,
        )
        == 2
    )
    # Once cool/healthy with low swap for 90s -> recovers 2 -> 3 despite old throttle count!
    assert (
        ac.observe(
            0,
            avail_ram_gb=9.3,
            swap_pps=0.0,
            cpu_temp_c=74.0,
            throttle_events=20250,
            network_state="ONLINE",
            now_mono=t0 + 70.0,
        )
        == 2
    )
    assert (
        ac.observe(
            0,
            avail_ram_gb=9.3,
            swap_pps=0.0,
            cpu_temp_c=74.0,
            throttle_events=20250,
            network_state="ONLINE",
            now_mono=t0 + 161.0,
        )
        == 3
    )


def test_crash_recovery_skips_incomplete_tmp_and_prevents_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    batch = _load_script("run_phase03_batch")
    work = tmp_path / "work"
    graphs = work / "graphs"
    shards = tmp_path / "shards"
    graphs.mkdir(parents=True)

    # Incomplete temp dir (power loss mid-write) must be deleted and ignored.
    bad_tmp = graphs / ".case_bad.tmp.123"
    bad_tmp.mkdir()
    (bad_tmp / "metadata.json").write_text("{}", encoding="utf-8")

    # Dir missing .complete.json marker (crashed before seal) must be ignored.
    unsealed = graphs / "case_unsealed"
    unsealed.mkdir()
    (unsealed / "metadata.json").write_text("{}", encoding="utf-8")

    # Already-completed case present on disk must NOT be duplicated.
    dup = graphs / "case_dup"
    dup.mkdir()
    (dup / ".complete.json").write_text('{"ok": true}', encoding="utf-8")
    (dup / "metadata.json").write_text(json.dumps({"split": "train"}), encoding="utf-8")

    # Valid unflushed case with .complete.json marker MUST be recovered into a shard.
    good = graphs / "case_good"
    good.mkdir()
    (good / ".complete.json").write_text('{"ok": true}', encoding="utf-8")
    (good / "metadata.json").write_text(
        json.dumps(
            {
                "instance_id": "case_good",
                "split": "train",
                "canonical_repo": "o/r",
                "base_commit": "abc",
                "determinism": {"identical": True, "run1_numerical_sha256": "deadbeef"},
                "validation": {"valid": True, "num_nodes": 3, "num_edges": 2},
                "ground_truth_post_hoc": {
                    "gold_in_candidate_pool": 1,
                    "gold_in_graph_projection": 1,
                    "gold_file_count": 1,
                },
                "query_compaction": {"was_compacted": False},
                "resources": {"vm_hwm_bytes": 100, "serialized_case_bytes": 50},
            }
        ),
        encoding="utf-8",
    )

    import prepare_phase03_graphs as prep

    monkeypatch.setattr(
        prep,
        "validate_serialized_case",
        lambda _p: {"valid": True, "num_nodes": 3, "num_edges": 2},
    )

    cfg = {
        "dataset_revision": "r1",
        "ontograph_commit_sha": "c1",
        "feature_schema_version": "features-v1",
        "feature_schema_digest": "d1",
        "retrieval_config_hash": "h1",
        "eligibility_manifest_sha256": "e1",
    }
    recovered, next_idx = batch.recover_unflushed_graphs(
        work_root=work,
        shards_dir=shards,
        split="train",
        config_hashes=cfg,
        completed_ids={"case_dup"},
        next_shard_idx=5,
        eligible_ids={"case_dup", "case_good", "case_unsealed"},
    )
    assert recovered == ["case_good"]
    assert next_idx == 6
    assert not bad_tmp.exists()
    assert not unsealed.exists()
    assert not dup.exists()
    assert not good.exists()
    assert (shards / "shard_train_0005.manifest.json").is_file()


def test_compatible_commit_reuse_checks_src_tree_sha(tmp_path: Path) -> None:
    batch = _load_script("run_phase03_batch")
    cfg_old = {
        "dataset_revision": "r1",
        "ontograph_commit_sha": "old_sha",
        "feature_schema_version": "features-v1",
        "feature_schema_digest": "d1",
        "retrieval_config_hash": "h1",
        "eligibility_manifest_sha256": "e1",
    }
    cfg_new = {**cfg_old, "ontograph_commit_sha": "new_sha"}

    # Without allowlist -> strict rejection preserved.
    ok, _ = batch.is_config_compatible(cfg_old, cfg_new)
    assert ok is False

    # With explicitly verified compatible commit allowlist -> accepted if all other hashes match.
    ok, _ = batch.is_config_compatible(cfg_old, cfg_new, compatible_commits={"old_sha"})
    assert ok is True

    # Any change to feature/retrieval/dataset/eligibility hash -> STILL rejected!
    ok, _ = batch.is_config_compatible(
        {**cfg_old, "feature_schema_digest": "TAMPERED"},
        cfg_new,
        compatible_commits={"old_sha"},
    )
    assert ok is False


def test_repo_group_cooperative_stop_file_and_determinism(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    batch = _load_script("run_phase03_batch")
    stop_file = tmp_path / "stop.flag"
    called: list[str] = []

    def _fake_sub(**kwargs: Any) -> dict[str, Any]:
        called.append(kwargs["instance_id"])
        stop_file.write_text("pause", encoding="utf-8")
        return {
            "instance_id": kwargs["instance_id"],
            "status": "ok",
            "numerical_sha256": "abc123",
            "worker_elapsed_ms": 1.0,
        }

    monkeypatch.setattr(batch, "_run_case_subprocess", _fake_sub)
    out = batch._process_repo_group(
        {
            "repo_slug": "org/bigrepo",
            "cases": [{"instance_id": "c1"}, {"instance_id": "c2"}, {"instance_id": "c3"}],
            "split": "train",
            "dataset_dir": str(tmp_path),
            "eligibility_dir": str(tmp_path),
            "work_root": str(tmp_path / "work"),
            "watchdog_timeout_s": 10.0,
            "force": False,
            "keep_repos": False,
            "stop_file": str(stop_file),
        }
    )
    # Stopped cooperatively after c1; c2 and c3 left untouched as pending!
    assert called == ["c1"]
    assert [r["instance_id"] for r in out["results"]] == ["c1"]
    assert out["stopped_early"] is True
    assert out["remaining_cases"] == 2
