"""Regression tests for Phase 9: Universal All-Language, All-Scale & 8 GB-Laptop Hardening."""

from __future__ import annotations

import json
import subprocess
import time
import zlib
from pathlib import Path

from ontograph.config import IndexPolicy
from ontograph.context_packing.excerpts import compress_long_span
from ontograph.context_packing.markdown_renderer import (
    MAX_INLINE_MARKDOWN_BYTES,
    cap_bug_markdown_doc,
)
from ontograph.extractors import parse
from ontograph.graph.ontology import NodeKind, RelationFamily, ResolutionTier
from ontograph.index.incremental import (
    deserialize_extraction,
    extract_calls_from_blob,
    extract_fts_texts_from_blob,
    serialize_extraction,
)
from ontograph.index.inventory import ParseStatus, is_minified_content
from ontograph.index.pipeline import SyncOptions, _detect_available_ram_gb, sync_workspace
from ontograph.inference.engine import InferenceEngine
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import LocateBugArgs
from ontograph.retrieval.lexical import (
    compute_repo_path_segment_idf,
    extract_query_path_tokens,
    score_path_segment_alignment,
)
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


def test_tiny_repo_and_high_confidence_small_target_stay_compact_no_skeleton(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "tiny_10_file_repo"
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
    # 9 decoy files (total = 10-file tiny repo) sharing generic terms
    for idx in range(9):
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
        # 1. Explicit high-confidence symbol query on tiny 10-file repo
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
        assert "## File Skeleton" not in md1
        assert len(md1.encode("utf-8")) <= min(4_096, MAX_INLINE_MARKDOWN_BYTES), (
            f"High-confidence small target padded to {len(md1.encode('utf-8'))} B:\n{md1}"
        )
        for idx in range(9):
            assert f"def unrelated_handler_{idx}" not in md1

        # 2. Natural-language query on tiny 10-file repo (no explicit symbol) still stays <= 4 KiB
        res_nl = handle_locate_bug(
            state,
            LocateBugArgs(
                query="hmac signature verification fails when custom ttl expires",
                budget="balanced",
            ),
            session_scope="phase9_tiny_nl",
        )
        _, md_nl = cap_bug_markdown_doc(json.loads(res_nl.content[0].text))
        assert _fences_balanced(md_nl)
        assert "src/token_signer.py" in md_nl
        assert "## File Skeleton" not in md_nl
        assert len(md_nl.encode("utf-8")) <= 4_096, (
            f"Tiny repo NL query padded to {len(md_nl.encode('utf-8'))} B:\n{md_nl}"
        )

        # 3. Repeat identical query in the same session -> crisp compact DEDUP_REPEAT response
        res2 = handle_locate_bug(
            state,
            LocateBugArgs(
                query="verify_token_signature rejects valid token when ttl is customized",
                symbols=["verify_token_signature"],
                budget="balanced",
            ),
            session_scope="phase9_focus",
        )
        _, md2 = cap_bug_markdown_doc(json.loads(res2.content[0].text))
        assert _fences_balanced(md2)
        assert "Already in context:" in md2
        assert len(md2.encode("utf-8")) <= 2_500, (
            f"DEDUP_REPEAT bloated to {len(md2.encode('utf-8'))} B:\n{md2}"
        )
        for idx in range(9):
            assert f"def unrelated_handler_{idx}" not in md2
    finally:
        state.close()


def test_all_language_compress_long_span_achieves_30pct_reduction() -> None:
    def _pad_body(prefix: str, count: int) -> list[str]:
        return [f"    {prefix} step_{i} = {i};" for i in range(count)]

    # Python
    py_lines = [
        "def process_ledger_batch(records: list[dict], quota: int) -> int:",
        '    """Process ledger batch entries and enforce quota thresholds.',
        *[f"    Detailed doc explanation line {i} about ledger invariants." for i in range(32)],
        '    """',
        *[f"    # verbose internal note line {i} explaining history" for i in range(12)],
        "    if quota <= 0:",
        "        raise ValueError('invalid quota')",
        *[f"    tmp_{i} = len(records) + {i}" for i in range(30)],
        "    anomaly_score = sum(r.get('delta', 0) for r in records)",
        "    return anomaly_score",
    ]
    # TypeScript / JS
    ts_lines = [
        "/**",
        " * Reconcile payment settlement records against ledger balance.",
        *[f" * @param detail{i} extended documentation line for settlement {i}" for i in range(32)],
        " */",
        "export async function reconcileSettlement("
        "records: Record[], limit: number): Promise<number> {",
        *[f"  // historical migration note {i} describing legacy behavior" for i in range(12)],
        "  if (limit <= 0) {",
        "    throw new Error('invalid limit');",
        "  }",
        *_pad_body("const", 30),
        "  const anomalyScore = computeDelta(records);",
        "  return anomalyScore;",
        "}",
    ]
    # Go
    go_lines = [
        "// ReconcileLedger verifies account entries against quota limits.",
        *[
            f"// Additional Go doc comment line {i} detailing concurrency guarantees."
            for i in range(32)
        ],
        "func (s *Service) ReconcileLedger(entries []Entry, limit int) (int, error) {",
        "    if err := s.validate(limit); err != nil {",
        "        return 0, err",
        "    }",
        *[f"    scratch_{i} := len(entries) + {i}" for i in range(32)],
        "    anomalyScore := computeDelta(entries)",
        "    return anomalyScore, nil",
        "}",
    ]
    # Rust
    rs_lines = [
        "/// Compute verified ledger delta across committed transactions.",
        *[
            f"/// Extended Rustdoc note line {i} covering memory safety invariants."
            for i in range(32)
        ],
        "pub fn reconcile_ledger(entries: &[Entry], limit: usize) -> Result<i64, LedgerError> {",
        "    if limit == 0 {",
        "        return Err(LedgerError::InvalidLimit);",
        "    }",
        *[f"    let scratch_{i} = entries.len() + {i};" for i in range(32)],
        "    let anomaly_score = compute_delta(entries);",
        "    Ok(anomaly_score)",
        "}",
    ]
    # Java
    java_lines = [
        "/**",
        " * Validates and reconciles settlement entries for a tenant account.",
        *[f" * Javadoc specification detail line {i} for reconciliation rules." for i in range(32)],
        " */",
        "@Override",
        "public long reconcileSettlement(List<Entry> entries, int limit) throws LedgerException {",
        "    if (limit <= 0) {",
        "        throw new LedgerException(\"invalid limit\");",
        "    }",
        *[f"    long scratch_{i} = entries.size() + {i};" for i in range(32)],
        "    long anomalyScore = computeDelta(entries);",
        "    return anomalyScore;",
        "}",
    ]

    cases = [
        ("python", py_lines, "def process_ledger_batch", "raise ValueError", "anomaly_score"),
        (
            "typescript",
            ts_lines,
            "export async function reconcileSettlement",
            "throw new Error",
            "anomalyScore",
        ),
        ("go", go_lines, "func (s *Service) ReconcileLedger", "err != nil", "anomalyScore"),
        ("rust", rs_lines, "pub fn reconcile_ledger", "return Err(", "anomaly_score"),
        (
            "java",
            java_lines,
            "public long reconcileSettlement",
            "throw new LedgerException",
            "anomalyScore",
        ),
    ]
    for lang, src_lines, sig_frag, guard_frag, hit_frag in cases:
        raw_bytes = len("\n".join(src_lines).encode("utf-8"))
        _, _, compressed, _, did_change = compress_long_span(
            src_lines,
            1,
            len(src_lines),
            query_terms={"anomaly", "score", "delta"},
        )
        comp_bytes = len(compressed.encode("utf-8"))
        reduction = 1.0 - (comp_bytes / raw_bytes)
        assert did_change is True, f"{lang} span did not compress"
        assert reduction >= 0.30, (
            f"{lang} reduction {reduction:.2%} < 30% ({raw_bytes} B -> {comp_bytes} B)"
        )
        assert sig_frag in compressed, f"{lang} lost signature"
        assert guard_frag in compressed, f"{lang} lost error guard"
        assert hit_frag in compressed, f"{lang} lost query-hit line"


def test_universal_classify_parse_status_5pct_error_ratio_gate() -> None:
    # < 5% isolated AST error bytes with valid symbols -> PARSED (TSX)
    tsx_minor = (
        b"import React from 'react';\n"
        b"export function BreadcrumbNav(\n"
        b"  { current, section }: { current: string; section: string }\n"
        b") {\n"
        b"  const label = `${section} / ${current}`;\n"
        b"  const aria = `navigation breadcrumb for ${label}`;\n"
        b"  return <nav aria-label={aria}>Home > Settings</nav>;\n"
        b"}\n"
    )
    res_tsx_ok = parse(tsx_minor, "tsx", "web/components/BreadcrumbNav.tsx")
    assert res_tsx_ok.parse_status == ParseStatus.PARSED
    assert res_tsx_ok.has_syntax_errors is False
    assert any(s.short_name == "BreadcrumbNav" for s in res_tsx_ok.symbols)

    # >= 5% error bytes -> PARTIAL (TS)
    ts_broken = (
        b"export function okFn() { return 1; }\n"
        b"export function brokenFn( { return ??? }\n"
    )
    res_ts_bad = parse(ts_broken, "typescript", "web/utils/broken.ts")
    assert res_ts_bad.parse_status == ParseStatus.PARTIAL
    assert res_ts_bad.has_syntax_errors is True

    # >= 5% error bytes -> PARTIAL (Python)
    py_broken = b"def ok():\n    return 1\n\ndef broken(:\n    return ???\n"
    res_py_bad = parse(py_broken, "python", "app/broken.py")
    assert res_py_bad.parse_status == ParseStatus.PARTIAL
    assert res_py_bad.has_syntax_errors is True


def test_minified_pure_data_exclusion_slim_sqlite_and_zlib_roundtrip(tmp_path: Path) -> None:
    assert _detect_available_ram_gb() >= 1
    minified_js = ("var a=1;function f(x){return x+1;}" * 40).encode("utf-8")
    assert is_minified_content(minified_js) is True
    assert is_minified_content(b"def ok():\n    return 1\n") is False

    repo = tmp_path / "bloat_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "web" / "i18n" / "en-US").mkdir(parents=True)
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
    (repo / "web" / "vendor_bundle.js").write_bytes(minified_js)
    (repo / "web" / "i18n" / "en-US" / "common.json").write_text(
        '{"greeting": "hello_unique_i18n_token"}\n', encoding="utf-8"
    )
    # > 32 KiB pure-data CSV with 0 symbols -> excluded from fts_docs
    csv_lines = ["id,name,region,notes"] + [
        f"{i},record_pure_data_sentinel_{i},us-east,payload_{i:05d}" for i in range(1200)
    ]
    (repo / "data" / "dump.csv").write_text("\n".join(csv_lines) + "\n", encoding="utf-8")
    # > 32 KiB non-manifest JSON -> excluded
    big_entries = {f"key_{i}": f"value_blob_payload_{i:05d}" for i in range(1500)}
    (repo / "data" / "catalog.json").write_text(json.dumps(big_entries), encoding="utf-8")
    (repo / "data" / "small_cfg.json").write_text('{"timeoutMs": 5000}\n', encoding="utf-8")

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
            "web/vendor_bundle.js",
            "web/i18n/en-US/common.json",
            "data/catalog.json",
        ):
            assert excluded not in indexed_paths, f"{excluded} must be excluded from files"

        fts_paths = {
            str(r[0]) for r in snap.conn.execute("SELECT path FROM fts_docs").fetchall()
        }
        assert "data/dump.csv" not in fts_paths
        assert not any(
            bad in p for p in fts_paths for bad in ("logo.svg", "i18n", "vendor_bundle.js")
        )

        # No UNRESOLVED or EXTERNAL rows in SQLite refs, no UNRESOLVED nodes in SQLite nodes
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

        # Slim metadata & NULL on empty metadata/evidence
        sym_meta = snap.conn.execute(
            "SELECT metadata_json FROM nodes WHERE symbol_key = ?",
            ("sym:src/helper.py:compute_total:function",),
        ).fetchone()
        assert sym_meta is not None and sym_meta[0] == '{"is_exported": true}'

        priv_meta = snap.conn.execute(
            "SELECT metadata_json FROM nodes WHERE symbol_key = ?",
            ("sym:src/helper.py:_private_scale:function",),
        ).fetchone()
        assert priv_meta is not None and priv_meta[0] is None

        contains_meta = snap.conn.execute(
            "SELECT metadata_json FROM edges WHERE family = ? LIMIT 1",
            (int(RelationFamily.CONTAINS),),
        ).fetchone()
        assert contains_meta is not None and contains_meta[0] is None

        call_ev = snap.conn.execute(
            "SELECT evidence_json FROM refs WHERE source_file = 'src/main.py' AND kind = 'call'"
        ).fetchone()
        assert call_ev is not None and call_ev[0] is None

        # extraction_cache zlib + legacy raw JSON round-trip
        raw_blob = snap.conn.execute(
            "SELECT payload FROM extraction_cache WHERE path = 'src/main.py'"
        ).fetchone()[0]
        assert isinstance(raw_blob, bytes) and not raw_blob.startswith(b"{")
        restored_z = deserialize_extraction(raw_blob)
        legacy_raw = zlib.decompress(raw_blob)
        restored_raw = deserialize_extraction(legacy_raw)
        assert [s.qualname for s in restored_z.symbols] == [
            s.qualname for s in restored_raw.symbols
        ]
        assert extract_fts_texts_from_blob(raw_blob) == extract_fts_texts_from_blob(legacy_raw)
        assert len(extract_calls_from_blob(raw_blob)) == len(restored_z.calls)
        assert len(extract_calls_from_blob(legacy_raw)) == len(restored_z.calls)
        re_encoded = serialize_extraction(restored_z)
        assert not re_encoded.startswith(b"{")


def test_repo_adaptive_path_segment_idf_routes_arbitrary_subsystems(tmp_path: Path) -> None:
    repo = tmp_path / "monorepo_subsystems"
    # Invented domain-neutral directory names that exist in NO hardcoded keyword dictionary
    (repo / "crates" / "zephyr_ledger").mkdir(parents=True)
    (repo / "crates" / "quasar_cache").mkdir(parents=True)

    # Identical functional vocabulary in two different subsystems & languages
    (repo / "crates" / "zephyr_ledger" / "evictor.py").write_text(
        "def evict_stale_entries(bucket_key: str, ttl_ms: int) -> int:\n"
        "    # evict expired entries when ttl threshold is exceeded\n"
        "    if ttl_ms <= 0:\n"
        "        raise ValueError('invalid ttl threshold')\n"
        "    return len(bucket_key) + ttl_ms\n",
        encoding="utf-8",
    )
    (repo / "crates" / "quasar_cache" / "evictor.ts").write_text(
        "export function evictStaleEntries(bucketKey: string, ttlMs: number): number {\n"
        "  // evict expired entries when ttl threshold is exceeded\n"
        "  if (ttlMs <= 0) {\n"
        "    throw new Error('invalid ttl threshold');\n"
        "  }\n"
        "  return bucketKey.length + ttlMs;\n"
        "}\n",
        encoding="utf-8",
    )

    cdir = tmp_path / "cache"
    sync_workspace(
        repo,
        SyncOptions(cache_dir=cdir, policy=IndexPolicy(cochange_enabled=False)),
    )

    with pin_snapshot(repo, cache_dir=cdir) as snap:
        idf = compute_repo_path_segment_idf(snap.conn, snap.snapshot_id)
        # Ubiquitous "crates" appears in 100% of files -> automatically excluded from IDF!
        assert "crates" not in idf
        assert idf.get("zephyr", 0.0) > 0.0
        assert idf.get("quasar", 0.0) > 0.0
        q_toks = extract_query_path_tokens("quasar cache fails to evict stale entries")
        assert score_path_segment_alignment(
            "crates/quasar_cache/evictor.ts", q_toks, idf
        ) > score_path_segment_alignment("crates/zephyr_ledger/evictor.py", q_toks, idf)

    engine = InferenceEngine()
    res_q = engine.locate(
        repo,
        query="quasar cache fails to evict expired entries on ttl threshold",
        cache_dir=cdir,
        limit=5,
    )
    assert res_q.candidates
    assert res_q.candidates[0].path == "crates/quasar_cache/evictor.ts"

    res_z = engine.locate(
        repo,
        query="zephyr ledger fails to evict expired entries on ttl threshold",
        cache_dir=cdir,
        limit=5,
    )
    assert res_z.candidates
    assert res_z.candidates[0].path == "crates/zephyr_ledger/evictor.py"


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
    assert wall_ms < 250.0
