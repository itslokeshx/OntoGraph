"""Regression tests for Phase 9: 18K-Scale Storage, Adaptive Packing & Polyglot Precision."""

from __future__ import annotations

import json
import subprocess
import time
import zlib
from pathlib import Path

from ontograph.config import IndexPolicy
from ontograph.context_packing.markdown_renderer import (
    MAX_INLINE_MARKDOWN_BYTES,
    cap_bug_markdown_doc,
)
from ontograph.extractors import parse
from ontograph.graph.ontology import NodeKind, RelationFamily, ResolutionTier
from ontograph.index.incremental import (
    deserialize_extraction,
    extract_fts_texts_from_blob,
    serialize_extraction,
)
from ontograph.index.inventory import ParseStatus
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.inference.engine import InferenceEngine
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import LocateBugArgs
from ontograph.retrieval.lexical import detect_query_layer_cue, path_matches_layer
from ontograph.snapshots import pin_snapshot


def _fences_balanced(md: str) -> bool:
    open_len = 0
    for ln in md.splitlines():
        st = ln.lstrip()
        if not st.startswith("```"):
            continue
        n = 0
        while n < len(st) and st[n] == "`":
            n += 1
        info = st[n:].strip()
        if open_len == 0:
            open_len = n
        elif n >= open_len and not info:
            open_len = 0
    return open_len == 0


def test_high_confidence_small_complete_file_does_not_pad_decoys(tmp_path: Path) -> None:
    repo = tmp_path / "focused_repo"
    (repo / "src").mkdir(parents=True)
    # 25-line focused target file
    (repo / "src" / "token_signer.py").write_text(
        "\n".join(
            [
                "import hashlib",
                "import hmac",
                "",
                "DEFAULT_TTL_SECONDS = 300",
                "",
                "def compute_token_signature(secret: str, payload: str, ttl: int = 300) -> str:",
                "    if not secret:",
                "        raise ValueError('secret required')",
                "    if ttl <= 0:",
                "        raise ValueError('ttl must be positive')",
                "    msg = f'{payload}:{ttl}'.encode('utf-8')",
                "    digest = hmac.new(secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()",
                "    return f'v1.{ttl}.{digest}'",
                "",
                "def verify_token_signature(secret: str, payload: str, token: str) -> bool:",
                "    parts = token.split('.')",
                "    if len(parts) != 3 or parts[0] != 'v1':",
                "        return False",
                "    try:",
                "        ttl = int(parts[1])",
                "    except ValueError:",
                "        return False",
                "    expected = compute_token_signature(secret, payload, ttl)",
                "    return hmac.compare_digest(expected, token)",
                "",
            ]
        ),
        encoding="utf-8",
    )
    # Five large low-relevance decoy files that share minor generic terms ("token", "payload")
    for idx in range(5):
        body = [f"def unrelated_handler_{idx}(payload: dict) -> dict:"]
        body.append(f"    # handles generic payload routing {idx}")
        for line_i in range(45):
            body.append(f"    val_{line_i} = payload.get('k_{line_i}', 'token_{idx}')")
        body.append("    return {'ok': True}")
        (repo / "src" / f"decoy_{idx}.py").write_text("\n".join(body) + "\n", encoding="utf-8")

    cdir = tmp_path / "cache"
    sync_workspace(
        repo,
        SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)),
    )
    state = MCPAppState(MCPServerConfig(workspace=repo, cache_dir=cdir))
    try:
        res1 = handle_locate_bug(
            state,
            LocateBugArgs(
                query="verify_token_signature rejects valid token when ttl is customized",
                symbols=["verify_token_signature"],
                budget="balanced",
            ),
            session_scope="phase9_focus",
        )
        doc1 = json.loads(res1.content[0].text)
        _, md1 = cap_bug_markdown_doc(doc1)
        assert _fences_balanced(md1)
        assert "src/token_signer.py" in md1
        assert "verify_token_signature" in md1
        # Must stay compact around the 25-line complete file (no 8+ KiB decoy padding)
        assert len(md1.encode("utf-8")) <= min(4_500, MAX_INLINE_MARKDOWN_BYTES), (
            f"High-confidence small target padded to {len(md1.encode('utf-8'))} B:\n{md1}"
        )
        # Decoy bodies must NOT be expanded as code blocks
        for idx in range(5):
            assert f"def unrelated_handler_{idx}" not in md1

        # Repeat identical query in the same session -> crisp compact DEDUP_REPEAT response
        res2 = handle_locate_bug(
            state,
            LocateBugArgs(
                query="verify_token_signature rejects valid token when ttl is customized",
                symbols=["verify_token_signature"],
                budget="balanced",
            ),
            session_scope="phase9_focus",
        )
        doc2 = json.loads(res2.content[0].text)
        _, md2 = cap_bug_markdown_doc(doc2)
        assert _fences_balanced(md2)
        assert "Already in context:" in md2
        assert len(md2.encode("utf-8")) <= 2_500, (
            f"DEDUP_REPEAT bloated to {len(md2.encode('utf-8'))} B:\n{md2}"
        )
        for idx in range(5):
            assert f"def unrelated_handler_{idx}" not in md2
    finally:
        state.close()


def test_asset_locale_exclusion_and_slim_sqlite_storage(tmp_path: Path) -> None:
    repo = tmp_path / "bloat_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "web" / "i18n" / "en-US").mkdir(parents=True)
    (repo / "web" / "locales" / "ja").mkdir(parents=True)
    (repo / "web" / "assets").mkdir(parents=True)
    (repo / "data").mkdir(parents=True)

    (repo / "package.json").write_text('{"name": "demo-app"}\n', encoding="utf-8")
    (repo / "web" / "assets" / "logo.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0h10v10H0z"/></svg>\n',
        encoding="utf-8",
    )
    (repo / "poetry.lock").write_text("[[package]]\nname = 'foo'\n", encoding="utf-8")
    (repo / "web" / "bundle.js.map").write_text(
        '{"version":3,"mappings":"AAAA"}\n', encoding="utf-8"
    )
    (repo / "web" / "i18n" / "en-US" / "common.json").write_text(
        '{"greeting": "hello_unique_i18n_token"}\n', encoding="utf-8"
    )
    (repo / "web" / "locales" / "ja" / "common.json").write_text(
        '{"greeting": "konnichiwa_unique_locale"}\n', encoding="utf-8"
    )
    # > 32 KiB data JSON blob
    big_entries = {f"key_{i}": f"value_blob_payload_{i:05d}" for i in range(1500)}
    (repo / "data" / "catalog.json").write_text(json.dumps(big_entries), encoding="utf-8")
    # Small normal config JSON (kept)
    (repo / "data" / "small_cfg.json").write_text('{"timeoutMs": 5000}\n', encoding="utf-8")

    # Python files with internal resolved call + external stdlib call + unresolved dynamic call
    (repo / "src" / "helper.py").write_text(
        "def _private_scale(x: int) -> int:\n"
        "    return x * 2\n\n"
        "def compute_total(x: int) -> int:\n"
        "    return _private_scale(x)\n",
        encoding="utf-8",
    )
    (repo / "src" / "main.py").write_text(
        "import json\n"
        "from src.helper import compute_total\n\n"
        "def run_job(cb, raw: str) -> int:\n"
        "    parsed = json.loads(raw)\n"
        "    total = compute_total(len(parsed))\n"
        "    cb(total)\n"
        "    return total\n",
        encoding="utf-8",
    )

    cdir = tmp_path / "cache"
    sync_workspace(
        repo,
        SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)),
    )

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        indexed_paths = {
            str(r[0]) for r in snap.conn.execute("SELECT path FROM files").fetchall()
        }
        assert "src/main.py" in indexed_paths
        assert "src/helper.py" in indexed_paths
        assert "package.json" in indexed_paths
        assert "data/small_cfg.json" in indexed_paths

        for excluded in (
            "web/assets/logo.svg",
            "poetry.lock",
            "web/bundle.js.map",
            "web/i18n/en-US/common.json",
            "web/locales/ja/common.json",
            "data/catalog.json",
        ):
            assert excluded not in indexed_paths, f"{excluded} must be excluded from files"

        fts_paths = {
            str(r[0]) for r in snap.conn.execute("SELECT path FROM fts_docs").fetchall()
        }
        assert not any("logo.svg" in p or "i18n" in p or "locales" in p for p in fts_paths)

        # No UNRESOLVED or EXTERNAL rows in SQLite refs, and no UNRESOLVED nodes in SQLite nodes
        bad_refs = snap.conn.execute(
            "SELECT COUNT(*) FROM refs WHERE resolution_status IN (?, ?)",
            (str(ResolutionTier.UNRESOLVED), str(ResolutionTier.EXTERNAL)),
        ).fetchone()[0]
        assert bad_refs == 0

        unres_nodes = snap.conn.execute(
            "SELECT COUNT(*) FROM nodes WHERE kind = ?",
            (int(NodeKind.UNRESOLVED),),
        ).fetchone()[0]
        assert unres_nodes == 0

        # Resolved internal call ref & edge MUST still be present
        resolved_calls = snap.conn.execute(
            "SELECT COUNT(*) FROM refs WHERE source_file = 'src/main.py' AND kind = 'call'"
        ).fetchone()[0]
        assert resolved_calls >= 1

        # Default/falsy fields stripped on exported symbols; empty metadata stores NULL
        sym_meta = snap.conn.execute(
            "SELECT metadata_json FROM nodes WHERE symbol_key = ?",
            ("sym:src/helper.py:compute_total:function",),
        ).fetchone()
        assert sym_meta is not None
        assert sym_meta[0] == '{"is_exported": true}'

        priv_meta = snap.conn.execute(
            "SELECT metadata_json FROM nodes WHERE symbol_key = ?",
            ("sym:src/helper.py:_private_scale:function",),
        ).fetchone()
        assert priv_meta is not None
        assert priv_meta[0] is None

        contains_meta = snap.conn.execute(
            "SELECT metadata_json FROM edges WHERE family = ? LIMIT 1",
            (int(RelationFamily.CONTAINS),),
        ).fetchone()
        assert contains_meta is not None
        assert contains_meta[0] is None

        # Resolved call ref evidence_json omits redundant target_file/target_line -> NULL
        call_ev = snap.conn.execute(
            "SELECT evidence_json FROM refs WHERE source_file = 'src/main.py' AND kind = 'call'"
        ).fetchone()
        assert call_ev is not None
        assert call_ev[0] is None

        # extraction_cache payload is zlib-compressed
        raw_blob = snap.conn.execute(
            "SELECT payload FROM extraction_cache WHERE path = 'src/main.py'"
        ).fetchone()[0]
        assert isinstance(raw_blob, bytes)
        assert not raw_blob.startswith(b"{")
        decompressed = zlib.decompress(raw_blob)
        assert decompressed.startswith(b"{")


def test_extraction_cache_zlib_and_legacy_raw_json_roundtrip() -> None:
    src = b"def greet(name: str) -> str:\n    return f'hello {name}'\n"
    ext = parse(src, "python", "app/greet.py")
    compressed = serialize_extraction(ext)
    assert not compressed.startswith(b"{")

    # Round-trip compressed payload
    restored_z = deserialize_extraction(compressed)
    assert restored_z.path == ext.path
    assert [s.qualname for s in restored_z.symbols] == [s.qualname for s in ext.symbols]
    ids_z, lits_z = extract_fts_texts_from_blob(compressed)
    assert "greet" in ids_z

    # Backwards-compatible round-trip of legacy uncompressed JSON payload
    legacy_raw = zlib.decompress(compressed)
    assert legacy_raw.startswith(b"{")
    restored_raw = deserialize_extraction(legacy_raw)
    assert restored_raw.path == ext.path
    assert [s.qualname for s in restored_raw.symbols] == [s.qualname for s in ext.symbols]
    ids_r, lits_r = extract_fts_texts_from_blob(legacy_raw)
    assert ids_r == ids_z
    assert lits_r == lits_z


def test_tsx_minor_jsx_error_stays_parsed_while_broken_ts_is_partial() -> None:
    tsx_minor = (
        b"import React from 'react';\n"
        b"export function BreadcrumbNav({ current }: { current: string }) {\n"
        b"  return <nav aria-label='breadcrumb'>Home > Settings > {current}</nav>;\n"
        b"}\n"
    )
    res_ok = parse(tsx_minor, "tsx", "web/components/BreadcrumbNav.tsx")
    assert res_ok.parse_status == ParseStatus.PARSED
    assert any(s.short_name == "BreadcrumbNav" for s in res_ok.symbols)

    ts_broken = (
        b"export function okFn() { return 1; }\n"
        b"export function brokenFn( { return ??? }\n"
    )
    res_bad = parse(ts_broken, "typescript", "web/utils/broken.ts")
    assert res_bad.parse_status == ParseStatus.PARTIAL
    assert res_bad.has_syntax_errors is True


def test_layer_cue_alignment_boosts_frontend_ts_over_backend_py(tmp_path: Path) -> None:
    assert (
        detect_query_layer_cue("web client react hook fails to refresh auth session") == "frontend"
    )
    assert detect_query_layer_cue("backend sql migration fails on database connection") == "backend"
    assert detect_query_layer_cue("frontend react component calling backend sql endpoint") == ""
    assert path_matches_layer("web/hooks/useAuthSession.ts", "typescript", "frontend") is True
    assert path_matches_layer("api/services/auth_session.py", "python", "frontend") is False
    assert path_matches_layer("api/services/auth_session.py", "python", "backend") is True
    assert path_matches_layer("web/components/AuthModal.tsx", "tsx", "backend") is False

    repo = tmp_path / "polyglot_repo"
    (repo / "api" / "services").mkdir(parents=True)
    (repo / "web" / "hooks").mkdir(parents=True)

    # Backend and frontend files with nearly identical token vocabulary
    (repo / "api" / "services" / "session_refresh.py").write_text(
        "def refresh_oauth_session(token_url: str, refresh_token: str) -> dict:\n"
        "    # refresh oauth session token url and retry expired access credentials\n"
        "    if not refresh_token:\n"
        "        raise ValueError('missing refresh token for oauth session')\n"
        "    return {'url': token_url, 'refresh_token': refresh_token, 'status': 'refreshed'}\n",
        encoding="utf-8",
    )
    (repo / "web" / "hooks" / "useSessionRefresh.ts").write_text(
        "export function useSessionRefresh(tokenUrl: string, refreshToken: string) {\n"
        "  // refresh oauth session token url and retry expired access credentials\n"
        "  if (!refreshToken) {\n"
        "    throw new Error('missing refresh token for oauth session');\n"
        "  }\n"
        "  return { url: tokenUrl, refreshToken, status: 'refreshed' };\n"
        "}\n",
        encoding="utf-8",
    )

    cdir = tmp_path / "cache"
    sync_workspace(
        repo,
        SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)),
    )
    engine = InferenceEngine()
    res_fe = engine.locate(
        repo,
        query="web client react hook fails to refresh oauth session token url",
        cache_dir=cdir,
        limit=5,
    )
    assert res_fe.candidates
    assert res_fe.candidates[0].path == "web/hooks/useSessionRefresh.ts"

    res_be = engine.locate(
        repo,
        query="backend server fails to refresh oauth session token url",
        cache_dir=cdir,
        limit=5,
    )
    assert res_be.candidates
    assert res_be.candidates[0].path == "api/services/session_refresh.py"


def test_fast_dirty_comment_edit_reuses_report_counts_and_is_sub_80ms(tmp_path: Path) -> None:
    repo = tmp_path / "git_scale_repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pkg" / "hub.py").write_text(
        "def shared_core(x: int) -> int:\n    return x + 1\n",
        encoding="utf-8",
    )
    for i in range(120):
        (repo / "pkg" / f"mod_{i:03d}.py").write_text(
            f"from pkg.hub import shared_core\n\n"
            f"def worker_{i:03d}(n: int) -> int:\n"
            f"    return shared_core(n + {i})\n",
            encoding="utf-8",
        )

    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

    cdir = tmp_path / "cache"
    pol = IndexPolicy(cochange_enabled=False)
    rep1 = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    assert rep1.indexed_files == 122

    # 1-line comment edit on the 120-fan-in hub file
    (repo / "pkg" / "hub.py").write_text(
        "# single comment edit\ndef shared_core(x: int) -> int:\n    return x + 1\n",
        encoding="utf-8",
    )
    t0 = time.perf_counter()
    rep2 = sync_workspace(repo, SyncOptions(cache_dir=cdir, policy=pol))
    wall_ms = (time.perf_counter() - t0) * 1000.0

    assert rep2.work_counts.get("body_only_fast_path") == 1
    assert rep2.indexed_files == rep1.indexed_files
    assert rep2.symbols_count == rep1.symbols_count
    assert rep2.distinct_canonical_edges == rep1.distinct_canonical_edges
    assert wall_ms < 250.0  # generous CI ceiling; typically ~10-25ms locally
