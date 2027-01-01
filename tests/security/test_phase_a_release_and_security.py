"""Phase A release correctness, defaults, model verification, and session-safe security tests."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from mcp import Client, StdioServerParameters, types
from mcp.server.auth.provider import AccessToken, TokenVerifier

from ontograph.api import IndexPolicy, SyncOptions, pin_snapshot, sync
from ontograph.cli import main as cli_main
from ontograph.config import workspace_id_for
from ontograph.context_packing.expansion import BudgetedExpansionStore
from ontograph.errors import WorkspaceSecurityError
from ontograph.inference.contracts import ArtifactVerificationError
from ontograph.mcp.client_configs import generate_client_config
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.server import build_http_app, build_mcp_server
from ontograph.mcp.workspace_resolver import WorkspaceResolutionError, WorkspaceStateRegistry
from ontograph.retrieval.semantic_onnx import (
    SEMANTIC_MANIFEST_SCHEMA_VERSION,
    SEMANTIC_MODEL_CATALOG,
    OnnxLocalEncoderAdapter,
    compute_semantic_config_fingerprint,
    install_semantic_model,
    pool_and_normalize_embeddings,
    verify_semantic_model_bundle,
)
from ontograph.runtime_manager import (
    FROZEN_COMPACT_GNN_FILE_SHA256,
    provision_local_model_bundle,
    setup_gnn_model,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FROZEN_GNN_DIR = REPO_ROOT / "artifacts" / "models" / "compact_typed_s42_full_v1"


def _make_indexed_repo(root: Path, name: str, marker: str) -> tuple[Path, Path]:
    repo = root / name
    (repo / "app").mkdir(parents=True)
    (repo / "app" / "core.py").write_text(
        f"def {marker}_handler(value: int) -> int:\n"
        f"    '''Handle {marker} workflow.'''\n"
        f"    return value + 1\n",
        encoding="utf-8",
    )
    cache = root / "cache" / workspace_id_for(repo.resolve())
    sync(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))
    return repo, cache


# ---------------------------------------------------------------------------
# A1: Lockfile consistency & package metadata
# ---------------------------------------------------------------------------


def test_a1_pyproject_and_uv_lock_consistent() -> None:
    from ontograph import __version__ as pkg_ver

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["name"] == "ontograph-mcp"
    assert pyproject["project"]["version"] == pkg_ver == "2.1.1"
    assert "ontograph-mcp" in pyproject["project"]["scripts"]

    lock_txt = (REPO_ROOT / "uv.lock").read_text(encoding="utf-8")
    assert f'name = "ontograph-mcp"\nversion = "{pkg_ver}"' in lock_txt
    assert 'name = "ontograph"\nversion = "1.0.0"' not in lock_txt
    assert 'name = "watchfiles"' in lock_txt
    assert 'name = "onnxruntime"' in lock_txt
    assert 'name = "tokenizers"' in lock_txt


# ---------------------------------------------------------------------------
# A2: V2 production defaults, explicit legacy compat, and setup consent
# ---------------------------------------------------------------------------


def test_a2_cli_serve_defaults_and_explicit_legacy_compat(tmp_path: Path) -> None:
    repo, cache = _make_indexed_repo(tmp_path, "defaults_repo", "alpha")
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT / "src")}

    # 1. Default `ontograph serve` uses compact (3 tools, <=1900B) + markdown + no rules write.
    before_files = sorted(p.relative_to(repo).as_posix() for p in repo.rglob("*"))
    params_default = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "ontograph.cli",
            "serve",
            "--workspace",
            str(repo),
            "--cache-dir",
            str(cache),
            "--bug-mode",
            "light",
            "--no-auto-index",
            "--no-live-sync",
        ],
        env=env,
    )

    async def _check_default() -> None:
        async with Client(params_default) as client:
            tools_res = await client.list_tools()
            names = sorted(t.name for t in tools_res.tools)
            assert names == ["expand_context", "inspect_symbol", "locate_bug"]
            wire_b = len(
                tools_res.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8")
            )
            assert wire_b <= 1_900
            st = await client.call_tool("expand_context", {"handle": "status"})
            assert st.content and st.content[0].text.startswith("# Status: OK")

    asyncio.run(_check_default())
    after_files = sorted(p.relative_to(repo).as_posix() for p in repo.rglob("*"))
    assert after_files == before_files, "Starting MCP server must never write IDE rules or files"

    # 2. Explicit `--tool-profile full --wire-format json` preserves legacy 7-tool JSON contract.
    params_legacy = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "ontograph.cli",
            "serve",
            "--workspace",
            str(repo),
            "--cache-dir",
            str(cache),
            "--tool-profile",
            "full",
            "--wire-format",
            "json",
            "--bug-mode",
            "light",
            "--no-auto-index",
            "--no-live-sync",
        ],
        env=env,
    )

    async def _check_legacy() -> None:
        async with Client(params_legacy) as client:
            tools_res = await client.list_tools()
            assert len(tools_res.tools) == 7
            st = await client.call_tool("get_index_status", {})
            doc = st.structured_content or json.loads(st.content[0].text)
            assert doc["st"] == "OK"

    asyncio.run(_check_legacy())


def test_a2_client_configs_and_setup_consent_no_rules(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache_a2"))
    repo, _ = _make_indexed_repo(tmp_path, "consent_repo", "beta")

    # Client config generator defaults to compact + markdown, preserves explicit full + json.
    cfg_v2 = generate_client_config("cursor", repo)
    assert '"--tool-profile",\n        "compact"' in cfg_v2.content
    assert '"--wire-format",\n        "markdown"' in cfg_v2.content
    cfg_legacy = generate_client_config(
        "cursor", repo, wire_format="json", tool_profile="full"
    )
    assert '"--tool-profile",\n        "full"' in cfg_legacy.content
    assert '"--wire-format",\n        "json"' in cfg_legacy.content

    # `--no-rules` suppresses rules even when `--install-rules` is passed.
    rc = cli_main(
        [
            "setup",
            "--client",
            "claude-code",
            "--workspace",
            str(repo),
            "--install-rules",
            "--no-rules",
            "--yes",
            "--skip-handshake",
            "--json",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["rules_action"] is None
    assert not (repo / "CLAUDE.md").exists()

    # Manifest parity & PS1 CRLF invariant.
    src_m = (REPO_ROOT / "src/ontograph/data/install_manifest.json").read_bytes()
    web_m = (REPO_ROOT / "website/src/data/install_manifest.json").read_bytes()
    assert src_m == web_m
    ps1 = (REPO_ROOT / "scripts/install.ps1").read_bytes()
    assert b"\r\n" in ps1 and b"\n" not in ps1.replace(b"\r\n", b"")


# ---------------------------------------------------------------------------
# A3: Model provisioning (`setup-gnn`), concurrency, tamper checks & `doctor`
# ---------------------------------------------------------------------------


def test_a3_setup_gnn_local_pinned_online_blocker_tamper_and_concurrency(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert FROZEN_GNN_DIR.is_dir(), "Frozen GNN reference directory missing"
    models_root = tmp_path / "models"

    # 1. Online provisioning is blocked cleanly until redistribution rights are approved.
    rc_online = cli_main(["setup-gnn", "--online", "--json"])
    assert rc_online == 2
    online_doc = json.loads(capsys.readouterr().out)
    assert online_doc["ok"] is False and online_doc["blocked"] is True
    assert "license_commit_verified=False" in online_doc["message"]

    # Remote URL in --from is also blocked.
    res_url = setup_gnn_model(source_dir=Path("https://example.com/gnn"), models_root=models_root)
    assert res_url["ok"] is False and res_url["blocked"] is True

    # 2. Local provisioning verifies all frozen SHA-256 hashes without importing torch.
    rc_dry = cli_main(
        [
            "setup-gnn",
            "--from",
            str(FROZEN_GNN_DIR),
            "--models-root",
            str(models_root),
            "--dry-run",
            "--json",
        ]
    )
    assert rc_dry == 0
    dry_doc = json.loads(capsys.readouterr().out)
    assert dry_doc["ok"] is True and dry_doc["pinned_digests_verified"] is True

    rc_inst = cli_main(
        ["setup-gnn", "--from", str(FROZEN_GNN_DIR), "--models-root", str(models_root), "--json"]
    )
    assert rc_inst == 0
    inst_doc = json.loads(capsys.readouterr().out)
    assert inst_doc["ok"] is True and inst_doc["torch_imported"] is False
    assert "torch" not in sys.modules

    # 3. Verify-only passes on valid installation.
    rc_ver = cli_main(["setup-gnn", "--verify-only", "--models-root", str(models_root), "--json"])
    assert rc_ver == 0
    ver_doc = json.loads(capsys.readouterr().out)
    assert ver_doc["weights_verified"] is True and ver_doc["weights_absent"] is False

    # 4. Concurrent provisioning calls serialize via provisioning_lock without corruption.
    def _prov() -> bool:
        r = provision_local_model_bundle(
            FROZEN_GNN_DIR, kind="compact_gnn", models_root=models_root
        )
        return bool(r["ok"])

    with ThreadPoolExecutor(max_workers=4) as ex:
        assert all(ex.submit(_prov).result() for _ in range(4))

    # 5. Tampered bundle fails AND preserves the existing valid installation intact.
    tampered = tmp_path / "tampered_gnn"
    shutil.copytree(FROZEN_GNN_DIR, tampered)
    (tampered / "ontograph_compact.npz").write_bytes(b"corrupted-bytes")
    with pytest.raises(ArtifactVerificationError):
        provision_local_model_bundle(tampered, kind="compact_gnn", models_root=models_root)
    # Existing valid installation still verifies cleanly!
    post_check = setup_gnn_model(models_root=models_root, verify_only=True)
    assert post_check["ok"] is True and post_check["weights_verified"] is True

    # 6. Symlink inside bundle and extra pickle file are rejected.
    sym_bundle = tmp_path / "sym_gnn"
    shutil.copytree(FROZEN_GNN_DIR, sym_bundle)
    (sym_bundle / "escape.txt").symlink_to(tmp_path)
    with pytest.raises(WorkspaceSecurityError):
        provision_local_model_bundle(sym_bundle, kind="compact_gnn", models_root=models_root)

    pkl_bundle = tmp_path / "pkl_gnn"
    shutil.copytree(FROZEN_GNN_DIR, pkl_bundle)
    (pkl_bundle / "evil.pkl").write_bytes(b"not-allowed")
    with pytest.raises(ArtifactVerificationError):
        provision_local_model_bundle(pkl_bundle, kind="compact_gnn", models_root=models_root)

    # 7. Doctor distinguishes absent/verified/lazy/override-unavailable/C1-fallback states.
    empty_models = tmp_path / "empty_models"
    empty_models.mkdir()
    assert cli_main(["doctor", "--mcp", "--model-dir", str(empty_models), "--json"]) == 0
    doc_absent = json.loads(capsys.readouterr().out)["mcp"]["ranker_diagnostics"]
    assert doc_absent["weights_absent"] is True
    assert doc_absent["weights_available"] is False
    assert doc_absent["weights_verified"] is False
    assert doc_absent["ranker_selected"] == "light_c1"
    assert doc_absent["normal_c1_fallback"] is True
    assert doc_absent["requested_override_unavailable"] is False
    assert doc_absent["ranker_lazily_loaded"] is False
    assert doc_absent["torch_loaded"] is False

    # Override unavailable when `--bug-mode graph` requested with missing weights.
    assert (
        cli_main(
            ["doctor", "--mcp", "--model-dir", str(empty_models), "--bug-mode", "graph", "--json"]
        )
        == 0
    )
    doc_ov = json.loads(capsys.readouterr().out)["mcp"]["ranker_diagnostics"]
    assert doc_ov["requested_override_unavailable"] is True
    assert doc_ov["normal_c1_fallback"] is False

    # Provisioned models dir shows weights_verified=True and compact_gnn selected lazily.
    monkeypatch.delenv("ONTOGRAPH_GNN_BACKEND", raising=False)
    assert cli_main(["doctor", "--mcp", "--model-dir", str(models_root), "--json"]) == 0
    doc_ok = json.loads(capsys.readouterr().out)["mcp"]["ranker_diagnostics"]
    assert doc_ok["weights_absent"] is False
    assert doc_ok["weights_available"] is True
    assert doc_ok["weights_verified"] is True
    assert doc_ok["ranker_selected"] == "compact_gnn"
    assert doc_ok["ranker_lazily_loaded"] is False
    assert doc_ok["normal_c1_fallback"] is False
    assert len(FROZEN_COMPACT_GNN_FILE_SHA256) == 9


# ---------------------------------------------------------------------------
# A4: Hardened ONNX semantic verification, immutable pins, & exact pooling
# ---------------------------------------------------------------------------


def _write_fake_custom_semantic_bundle(
    dest: Path,
    *,
    model_name: str = "custom-test-encoder",
    pooling: str = "cls",
    dim: int = 4,
    query_prefix: str = "query: ",
) -> dict[str, Any]:
    dest.mkdir(parents=True, exist_ok=True)
    files_data = {
        "model_quantized.onnx": b"FAKE_ONNX_MODEL_BYTES",
        "tokenizer.json": b'{"version":"1.0"}',
        "vocab.txt": b"[PAD]\n[UNK]\n[CLS]\n[SEP]\nhello\nworld\n",
        "config.json": json.dumps({"hidden_size": dim}).encode("utf-8"),
        "tokenizer_config.json": json.dumps({"do_lower_case": True}).encode("utf-8"),
    }
    sha_map: dict[str, str] = {}
    sizes: dict[str, int] = {}
    for fn, raw in files_data.items():
        (dest / fn).write_bytes(raw)
        sha_map[fn] = hashlib.sha256(raw).hexdigest()
        sizes[fn] = len(raw)
    rev = "a" * 40
    cfg_fp = compute_semantic_config_fingerprint(
        config_sha256=sha_map["config.json"],
        tokenizer_config_sha256=sha_map["tokenizer_config.json"],
        pooling=pooling,
        dim=dim,
        query_prefix=query_prefix,
        max_length=256,
    )
    manifest = {
        "schema_version": SEMANTIC_MANIFEST_SCHEMA_VERSION,
        "model": model_name,
        "repo_id": "local/custom",
        "revision": rev,
        "license": "MIT",
        "pooling": pooling,
        "query_prefix": query_prefix,
        "dim": dim,
        "max_length": 256,
        "model_digest": sha_map["model_quantized.onnx"],
        "tokenizer_digest": sha_map["tokenizer.json"],
        "config_fingerprint": cfg_fp,
        "sizes": sizes,
        "sha256": sha_map,
    }
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def test_a4_onnx_catalog_pins_manifest_verification_and_pooling(tmp_path: Path) -> None:
    # 1. Catalog models use 40-char immutable revisions, pinned SHA-256s, and exact pooling.
    assert SEMANTIC_MODEL_CATALOG["bge-small-en-v1.5"]["pooling"] == "cls"
    assert "Represent this sentence" in SEMANTIC_MODEL_CATALOG["bge-small-en-v1.5"]["query_prefix"]
    assert SEMANTIC_MODEL_CATALOG["all-MiniLM-L6-v2"]["pooling"] == "mean"
    assert SEMANTIC_MODEL_CATALOG["all-MiniLM-L6-v2"]["query_prefix"] == ""
    for name, spec in SEMANTIC_MODEL_CATALOG.items():
        assert len(spec["revision"]) == 40 and spec["revision"] != "main", name
        for fn, fmeta in spec["files"].items():
            assert len(fmeta["sha256"]) == 64 and int(fmeta["size"]) > 0, (name, fn)

    # 2. Missing manifest MUST fail verification (no silent verified=True).
    no_mf = tmp_path / "no_manifest"
    no_mf.mkdir()
    (no_mf / "model_quantized.onnx").write_bytes(b"abc")
    (no_mf / "vocab.txt").write_text("[CLS]\n[SEP]\n", encoding="utf-8")
    with pytest.raises(ArtifactVerificationError, match="manifest.json"):
        verify_semantic_model_bundle(no_mf)
    ver_res = install_semantic_model("bge-small-en-v1.5", target_dir=no_mf, verify_only=True)
    assert ver_res["ok"] is False and ver_res["checksums_verified"] is False

    # Load path rejects unverified bundle even when files exist.
    ad_unverified = OnnxLocalEncoderAdapter(model_dir=no_mf)
    assert ad_unverified.available() is False
    assert ad_unverified.verification_error is not None
    with pytest.raises(ArtifactVerificationError):
        ad_unverified._ensure_loaded()

    # 3. Valid custom manifest verifies cleanly and exposes content digests & exact pooling.
    valid_dir = tmp_path / "valid_custom"
    _write_fake_custom_semantic_bundle(valid_dir, pooling="cls", dim=4)
    vb = verify_semantic_model_bundle(valid_dir)
    assert vb.pooling == "cls" and vb.dim == 4
    ad_ok = OnnxLocalEncoderAdapter(model_dir=valid_dir)
    assert ad_ok.spec.pooling == "cls"
    assert ad_ok.spec.model_digest == vb.model_digest[:16]
    assert ad_ok.spec.tokenizer_id == f"tok:{vb.tokenizer_digest[:16]}"

    # 4. Tampering any file invalidates verification on load path.
    (valid_dir / "tokenizer.json").write_bytes(b'{"tampered":true}')
    with pytest.raises(ArtifactVerificationError, match="SHA-256 mismatch"):
        verify_semantic_model_bundle(valid_dir)
    with pytest.raises(ArtifactVerificationError):
        ad_ok._ensure_loaded()

    # 5. Pooling math matches reference CLS (BGE) vs attention-masked mean (MiniLM) and rejects NaN.
    tokens = np.array(
        [[[3.0, 4.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0], [99.0, 99.0, 99.0, 99.0]]],
        dtype=np.float32,
    )
    mask = np.array([[1, 1, 0]], dtype=np.int64)
    cls_vec = pool_and_normalize_embeddings(tokens, mask, pooling="cls", expected_dim=4)
    np.testing.assert_allclose(cls_vec[0], [0.6, 0.8, 0.0, 0.0], atol=1e-6)

    mean_vec = pool_and_normalize_embeddings(tokens, mask, pooling="mean", expected_dim=4)
    # Mean of [3,4,0,0] and [1,0,0,0] = [2,2,0,0] -> L2 normalized = [sqrt(2)/2, sqrt(2)/2, 0, 0]
    exp_mean = np.array([2.0, 2.0, 0.0, 0.0], dtype=np.float32)
    exp_mean /= np.linalg.norm(exp_mean)
    np.testing.assert_allclose(mean_vec[0], exp_mean, atol=1e-6)

    with pytest.raises(ValueError, match="Unsupported pooling"):
        pool_and_normalize_embeddings(tokens, mask, pooling="max", expected_dim=4)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="dim mismatch"):
        pool_and_normalize_embeddings(tokens, mask, pooling="cls", expected_dim=8)
    nan_tokens = tokens.copy()
    nan_tokens[0, 0, 0] = np.nan
    with pytest.raises(ValueError, match="non-finite"):
        pool_and_normalize_embeddings(nan_tokens, mask, pooling="cls", expected_dim=4)


# ---------------------------------------------------------------------------
# A5: Session-safe workspace & resource resolution (all 9 security scenarios)
# ---------------------------------------------------------------------------


def test_a5_session_safe_multi_client_eviction_restart_and_outside_root(tmp_path: Path) -> None:
    allowed_parent = tmp_path / "allowed"
    allowed_parent.mkdir()
    outside_parent = tmp_path / "outside"
    outside_parent.mkdir()

    repo_a, _ = _make_indexed_repo(allowed_parent, "repo_a", "alpha_only")
    repo_b, _ = _make_indexed_repo(allowed_parent, "repo_b", "beta_only")
    repo_out, _ = _make_indexed_repo(outside_parent, "repo_secret", "outside_secret")

    cache_root = tmp_path / "dyn_cache"
    for r in (repo_a, repo_b):
        sync(
            r,
            SyncOptions(
                cache_dir=cache_root / workspace_id_for(r.resolve()),
                policy=IndexPolicy(cochange_enabled=False),
            ),
        )

    cfg = MCPServerConfig(
        workspace=repo_a,
        cache_dir=cache_root,
        dynamic_workspace=True,
        allowed_roots=(allowed_parent,),
        auto_index=False,
        live_sync=False,
        output_mode="text",
        wire_format="markdown",
        tool_profile="compact",
        default_bug_mode="light",
    )
    srv, state = build_mcp_server(cfg)
    reg: WorkspaceStateRegistry = state._workspace_registry  # type: ignore[attr-defined]
    assert not hasattr(reg, "most_recent_state"), "Process-global most_recent_state must be removed"

    async def _run_scenarios() -> None:
        async def _roots_a(_ctx: object) -> types.ListRootsResult:
            return types.ListRootsResult(roots=[types.Root(uri=repo_a.resolve().as_uri())])

        async def _roots_b(_ctx: object) -> types.ListRootsResult:
            return types.ListRootsResult(roots=[types.Root(uri=repo_b.resolve().as_uri())])

        async def _roots_ambig(_ctx: object) -> types.ListRootsResult:
            return types.ListRootsResult(
                roots=[
                    types.Root(uri=repo_a.resolve().as_uri()),
                    types.Root(uri=repo_b.resolve().as_uri()),
                ]
            )

        async def _roots_outside(_ctx: object) -> types.ListRootsResult:
            return types.ListRootsResult(roots=[types.Root(uri=repo_out.resolve().as_uri())])

        # 1 & 3. Multiple concurrent clients on different repos stay strictly isolated.
        async with (
            Client(srv, list_roots_callback=_roots_a, mode="legacy") as client_a,
            Client(srv, list_roots_callback=_roots_b, mode="legacy") as client_b,
        ):
            rm_a, rm_b = await asyncio.gather(
                client_a.read_resource("ontograph://repo-map"),
                client_b.read_resource("ontograph://repo-map"),
            )
            assert "alpha_only_handler" in rm_a.contents[0].text
            assert "beta_only_handler" not in rm_a.contents[0].text
            assert "beta_only_handler" in rm_b.contents[0].text
            assert "alpha_only_handler" not in rm_b.contents[0].text

            # Cross-workspace explicit URI rejected when client roots only authorize repo_a.
            wid_b = workspace_id_for(repo_b.resolve())
            with pytest.raises(Exception, match="WORKSPACE_UNAUTHORIZED"):
                await client_a.read_resource(f"ontograph://workspaces/{wid_b}/repo-map")

        # 2. Ambiguous multi-root declaration returns recoverable error instead of guessing.
        async with Client(srv, list_roots_callback=_roots_ambig, mode="legacy") as c_ambig:
            with pytest.raises(Exception, match="AMBIGUOUS_WORKSPACE"):
                await c_ambig.read_resource("ontograph://repo-map")

        # 8. Outside-root client declaration NEVER expands allowed_roots.
        async with Client(srv, list_roots_callback=_roots_outside, mode="legacy") as c_out:
            with pytest.raises(Exception, match="WORKSPACE_UNAUTHORIZED"):
                await c_out.read_resource("ontograph://repo-map")
            r_tool = await c_out.call_tool("locate_bug", {"query": "outside_secret"})
            assert r_tool.is_error is True

        # 9. Session restart: unbound client without roots does NOT inherit prior session's repo.
        async with Client(srv, mode="legacy") as c_restarted:
            with pytest.raises(Exception, match="AMBIGUOUS_WORKSPACE|WORKSPACE_UNRESOLVED"):
                await c_restarted.read_resource("ontograph://repo-map")

    try:
        asyncio.run(_run_scenarios())
    finally:
        reg.close_all()
        state.close()

    # 4. Workspace registry LRU eviction still safely re-authorizes bound workspace.
    tiny_reg = WorkspaceStateRegistry(cfg, max_workspaces=1)
    try:
        st1 = tiny_reg.bind_session("sess-1", repo_a, principal_id="alice")
        assert st1.workspace_id == workspace_id_for(repo_a.resolve())
        st2 = tiny_reg.bind_session("sess-2", repo_b, principal_id="bob")
        assert st2.workspace_id == workspace_id_for(repo_b.resolve())
        assert len(tiny_reg.active_workspaces()) == 1
        # Evicted sess-1 still resolves repo_a (never repo_b!) and re-enforces allowed_roots.
        st1_again = tiny_reg.get_bound_state("sess-1", principal_id="alice")
        assert st1_again is not None
        assert st1_again.workspace_id == workspace_id_for(repo_a.resolve())
        # Cross-principal lookup on same session key returns None.
        assert tiny_reg.get_bound_state("sess-1", principal_id="bob") is None
        with pytest.raises(WorkspaceResolutionError):
            tiny_reg.bind_session("sess-bad", repo_out, principal_id="eve")
    finally:
        tiny_reg.close_all()


class _FakeMultiPrincipalVerifier(TokenVerifier):
    def __init__(self, allowed_ws: str) -> None:
        self._allowed_ws = allowed_ws

    async def verify_token(self, token: str) -> AccessToken | None:
        if token == "tok-alice":
            return AccessToken(
                token=token,
                client_id="http-client",
                scopes=["ontograph:read"],
                subject="alice",
                claims={"workspaces": [self._allowed_ws]},
            )
        if token == "tok-mallory":
            return AccessToken(
                token=token,
                client_id="http-client",
                scopes=["ontograph:read"],
                subject="mallory",
                claims={"workspaces": ["other_workspace_id"]},
            )
        return None


def test_a5_shared_http_auth_resources_cross_principal_handles_and_snapshot_invalidation(
    tmp_path: Path,
) -> None:
    from mcp.server.auth.settings import AuthSettings
    from pydantic import AnyHttpUrl
    from starlette.testclient import TestClient

    repo, cache = _make_indexed_repo(tmp_path, "http_repo", "gamma")
    ws_id = workspace_id_for(repo.resolve())

    # 5. Shared HTTP runtime enforces workspace claim on BOTH tools and resources.
    cfg = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        transport="streamable-http",
        host="127.0.0.1",
        port=8765,
        auto_index=False,
        live_sync=False,
        output_mode="text",
        wire_format="markdown",
        tool_profile="compact",
        default_bug_mode="light",
    )
    auth_settings = AuthSettings(
        issuer_url=AnyHttpUrl("https://auth.example.test"),
        resource_server_url=AnyHttpUrl("http://127.0.0.1:8765/mcp"),
        required_scopes=["ontograph:read"],
        validate_token_resource=False,
    )
    app, app_state = build_http_app(
        cfg,
        token_verifier=_FakeMultiPrincipalVerifier(ws_id),
        auth_settings=auth_settings,
    )

    try:
        with TestClient(app) as tc:
            hdrs_ok = {
                "Host": "127.0.0.1:8765",
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
                "Authorization": "Bearer tok-alice",
            }
            hdrs_denied = {**hdrs_ok, "Authorization": "Bearer tok-mallory"}
            read_req = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "resources/read",
                "params": {"uri": "ontograph://repo-map"},
            }
            r_ok = tc.post("/mcp", headers=hdrs_ok, json=read_req)
            assert r_ok.status_code == 200
            body_ok = r_ok.json()
            assert "result" in body_ok
            assert "gamma_handler" in body_ok["result"]["contents"][0]["text"]

            r_bad = tc.post("/mcp", headers=hdrs_denied, json=read_req)
            assert r_bad.status_code == 200
            body_bad = r_bad.json()
            assert "error" in body_bad and "WORKSPACE_UNAUTHORIZED" in body_bad["error"]["message"]
    finally:
        app_state.close()

    # 6 & 7. Cross-principal expansion handles & snapshot invalidation after re-index.
    store = BudgetedExpansionStore(max_handles=16, ttl_s=60.0)
    with pin_snapshot(repo, cache_dir=cache) as snap1:
        h = store.register(
            workspace_id=ws_id,
            generation=snap1.generation,
            snapshot_id=snap1.snapshot_id,
            target_kind="file_detail",
            target_key="app/core.py",
            principal_id="http-client:alice",
        )
        assert store.expand(
            snap1, token=h.token, workspace_id=ws_id, principal_id="http-client:alice"
        ).status == "OK"
        r_cross = store.expand(
            snap1, token=h.token, workspace_id=ws_id, principal_id="http-client:bob"
        )
        assert r_cross.status == "INVALID_HANDLE" and "principal" in (r_cross.reason or "")

    # Mutate file & sync -> new generation invalidates old snapshot handle.
    (repo / "app" / "core.py").write_text(
        "def gamma_handler(value: int) -> int:\n    return value + 2\n",
        encoding="utf-8",
    )
    sync(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))
    with pin_snapshot(repo, cache_dir=cache) as snap2:
        r_stale = store.expand(
            snap2, token=h.token, workspace_id=ws_id, principal_id="http-client:alice"
        )
        assert r_stale.status == "STALE_HANDLE"
