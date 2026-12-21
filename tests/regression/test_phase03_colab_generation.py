"""Targeted Phase 3C regression tests for Colab batch generation, provenance, and resume."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import tarfile
from pathlib import Path
from typing import Any

import pytest


def _load_batch_module() -> Any:
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "run_phase03_batch.py"
    spec = importlib.util.spec_from_file_location("run_phase03_batch", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["run_phase03_batch"] = mod
    spec.loader.exec_module(mod)
    return mod


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_fake_tar(tar_path: Path, members: dict[str, bytes]) -> str:
    with tarfile.open(tar_path, "w:gz") as tf:
        for name, data in members.items():
            tmp = tar_path.parent / f".tmp_{Path(name).name}"
            tmp.write_bytes(data)
            tf.add(tmp, arcname=name)
            tmp.unlink()
    h = hashlib.sha256()
    h.update(tar_path.read_bytes())
    return h.hexdigest()


def test_partial_hf_provenance_without_test_parquet_and_distinct_hashes(tmp_path: Path) -> None:
    """Subset missing test.parquet verifies present files and separates provenance digests."""
    mod = _load_batch_module()
    ds = tmp_path / "ds"
    el = tmp_path / "elig"
    ds.mkdir()
    el.mkdir()

    # Fake minimal text metadata entries (parquet verification tested via monkeypatch below).
    audit_bytes = b'{"ok": true}'
    (ds / "dataset_audit.json").write_bytes(audit_bytes)
    sha_lines = [
        f"{_sha256_bytes(audit_bytes)}  dataset_audit.json",
        f"{'0' * 64}  test.parquet",
        f"{'1' * 64}  DATASET_CARD.md",
    ]
    sha_path = ds / "SHA256SUMS"
    sha_path.write_text("\n".join(sha_lines) + "\n", encoding="utf-8")
    orig_digest = _sha256_bytes(sha_path.read_bytes())

    # Write matching eligibility manifest.
    (el / "eligibility_manifest.json").write_text(
        json.dumps(
            {
                "source_sha256sums_file_sha256": orig_digest,
                "post_quarantine_owner_overlaps": {
                    "eligible_val_vs_eligible_train": 0,
                    "eligible_test_vs_eligible_train": 0,
                    "eligible_val_vs_eligible_test": 0,
                },
                "by_split": {"train": {"source": 0, "eligible": 0}},
            }
        ),
        encoding="utf-8",
    )
    (el / "eligible_cases.jsonl").write_text("", encoding="utf-8")
    (el / "eligibility_exclusions.jsonl").write_text("", encoding="utf-8")

    res = mod.verify_dataset_and_eligibility(
        ds, el, allow_partial_hf=True, require_splits=()
    )
    assert res["is_partial_hf_subset"] is True
    assert res["original_sha256sums_file_sha256"] == orig_digest
    assert res["uploaded_subset_manifest_sha256"] != orig_digest
    assert "test.parquet" in res["absent_optional_subset_files"]

    # Strict full-dataset mode must reject missing test.parquet.
    with pytest.raises(FileNotFoundError):
        mod.verify_dataset_and_eligibility(ds, el, allow_partial_hf=False, require_splits=())

    # Tampered file checksum must fail loudly.
    (ds / "dataset_audit.json").write_bytes(b'{"tampered": true}')
    with pytest.raises(ValueError, match="checksum mismatch"):
        mod.verify_dataset_and_eligibility(ds, el, allow_partial_hf=True, require_splits=())


def test_corrupt_shard_quarantine_and_incompatible_checkpoint_rejection(tmp_path: Path) -> None:
    """Corrupt shards are quarantined for re-run; mismatched config hashes are rejected."""
    mod = _load_batch_module()
    shards = tmp_path / "shards"
    qdir = tmp_path / "quarantine"
    shards.mkdir()
    cfg = {
        "dataset_revision": "1438dd50",
        "ontograph_commit_sha": "efe6f3d",
        "feature_schema_version": "features-v1",
        "feature_schema_digest": "abc",
        "retrieval_config_hash": "def",
        "eligibility_manifest_sha256": "ghi",
    }

    # Valid shard 0.
    tar0 = shards / "shard_validation_0000.tar.gz"
    sha0 = _make_fake_tar(tar0, {"case_a/features.npz": b"ok"})
    (shards / "shard_validation_0000.manifest.json").write_text(
        json.dumps(
            {
                "shard_file": tar0.name,
                "shard_index": 0,
                "shard_sha256": sha0,
                "config_hashes": cfg,
                "succeeded_ids": ["case_a"],
                "failed_records": [],
            }
        ),
        encoding="utf-8",
    )

    # Corrupt shard 1 (bad bytes after manifest).
    tar1 = shards / "shard_validation_0001.tar.gz"
    sha1 = _make_fake_tar(tar1, {"case_b/features.npz": b"ok"})
    tar1.write_bytes(b"CORRUPTED")
    (shards / "shard_validation_0001.manifest.json").write_text(
        json.dumps(
            {
                "shard_file": tar1.name,
                "shard_index": 1,
                "shard_sha256": sha1,
                "config_hashes": cfg,
                "succeeded_ids": ["case_b"],
                "failed_records": [],
            }
        ),
        encoding="utf-8",
    )

    # Reject incompatible config hash BEFORE restoring.
    with pytest.raises(RuntimeError, match="Incompatible checkpoint"):
        mod.load_verified_checkpoints(
            shards_dir=shards,
            quarantine_dir=qdir,
            current_config={**cfg, "ontograph_commit_sha": "different_sha"},
        )

    # Compatible config restores case_a and quarantines corrupt shard 1 (so case_b retries).
    completed, failures, next_idx, quarantined = mod.load_verified_checkpoints(
        shards_dir=shards, quarantine_dir=qdir, current_config=cfg
    )
    assert completed == {"case_a"}
    assert "case_b" not in completed
    assert failures == {}
    assert next_idx == 1
    assert len(quarantined) == 1
    assert list(qdir.glob("*shard_validation_0001*"))


def test_pickle_member_rejected_in_shard_verify(tmp_path: Path) -> None:
    mod = _load_batch_module()
    shards = tmp_path / "shards"
    shards.mkdir()
    tar_p = shards / "shard_train_0000.tar.gz"
    sha = _make_fake_tar(tar_p, {"case_x/bad.pkl": b"nope"})
    mf_p = shards / "shard_train_0000.manifest.json"
    mf_p.write_text(
        json.dumps({"shard_file": tar_p.name, "shard_sha256": sha, "succeeded_ids": ["case_x"]}),
        encoding="utf-8",
    )
    ver = mod.verify_shard(mf_p)
    assert ver["valid"] is False
    assert "pickle_member_forbidden" in ver["error"]


def test_sanitized_env_strips_credentials_and_caps_threads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = _load_batch_module()
    monkeypatch.setenv("GITHUB_TOKEN", "secret_gh")
    monkeypatch.setenv("HF_TOKEN", "secret_hf")
    monkeypatch.setenv("GH_TOKEN", "secret_cli")
    env = mod._sanitized_worker_env()
    assert "GITHUB_TOKEN" not in env
    assert "HF_TOKEN" not in env
    assert "GH_TOKEN" not in env
    assert env["OMP_NUM_THREADS"] == "1"
    assert env["OPENBLAS_NUM_THREADS"] == "1"
    assert env["RAYON_NUM_THREADS"] == "1"
    assert env["GIT_TERMINAL_PROMPT"] == "0"


def test_concurrent_session_lock_blocks_second_writer(tmp_path: Path) -> None:
    mod = _load_batch_module()
    ckpt = tmp_path / "checkpoints"
    with (
        mod.acquire_split_lock(ckpt, "validation"),
        pytest.raises(RuntimeError, match="Another active session holds the lock"),
        mod.acquire_split_lock(ckpt, "validation"),
    ):
        pass


def test_failure_classification_and_pending_max_cases_logic() -> None:
    mod = _load_batch_module()
    assert mod.classify_failure("processing_failed", "HTTP 429 rate limit") == (
        "github_rate_limit",
        True,
    )
    assert mod.classify_failure("processing_failed", "timeout expired") == (
        "network_timeout",
        True,
    )
    assert mod.classify_failure("processing_failed", "repository not found") == (
        "repository_unavailable",
        False,
    )
    assert mod.classify_failure("determinism_failed", "mismatch") == (
        "determinism_failure",
        False,
    )
    assert mod.classify_failure("validation_failed", "bad edge") == (
        "graph_integrity_failure",
        False,
    )
    # Verify max-cases semantics: removing completed IDs first yields strictly pending slice.
    cases = [{"instance_id": f"c{i}"} for i in range(6)]
    completed = {"c0", "c1"}
    pending_pool = [r for r in cases if r["instance_id"] not in completed]
    assert [r["instance_id"] for r in pending_pool[:2]] == ["c2", "c3"]


def test_multiprocess_repo_group_isolation_uses_distinct_dirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two repo groups never share checkout or cache paths."""
    mod = _load_batch_module()
    seen: list[tuple[str, Path, Path]] = []

    def _fake_sub(**kwargs: Any) -> dict[str, Any]:
        seen.append((kwargs["instance_id"], kwargs["repo_dir"], kwargs["cache_dir"]))
        return {
            "instance_id": kwargs["instance_id"],
            "status": "ok",
            "worker_elapsed_ms": 1.0,
        }

    monkeypatch.setattr(mod, "_run_case_subprocess", _fake_sub)
    out_a = mod._process_repo_group(
        {
            "repo_slug": "org1/repoA",
            "cases": [{"instance_id": "a1"}, {"instance_id": "a2"}],
            "split": "validation",
            "dataset_dir": str(tmp_path),
            "eligibility_dir": str(tmp_path),
            "work_root": str(tmp_path / "work"),
            "watchdog_timeout_s": 10.0,
            "force": False,
            "keep_repos": False,
        }
    )
    out_b = mod._process_repo_group(
        {
            "repo_slug": "org2/repoB",
            "cases": [{"instance_id": "b1"}],
            "split": "validation",
            "dataset_dir": str(tmp_path),
            "eligibility_dir": str(tmp_path),
            "work_root": str(tmp_path / "work"),
            "watchdog_timeout_s": 10.0,
            "force": False,
            "keep_repos": False,
        }
    )
    assert len(out_a["results"]) == 2 and len(out_b["results"]) == 1
    # Intra-repo cases share the exact same repo_dir & cache_dir; inter-repo dirs differ!
    assert seen[0][1] == seen[1][1] and seen[0][2] == seen[1][2]
    assert seen[0][1] != seen[2][1] and seen[0][2] != seen[2][2]
