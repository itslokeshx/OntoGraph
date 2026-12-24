from __future__ import annotations

from pathlib import Path

import pytest

from ontograph.api import audit_snapshot, search_lexical
from ontograph.config import IndexPolicy
from ontograph.extractors import parse
from ontograph.index import pipeline as pipe_mod
from ontograph.index.incremental import canonical_dump
from ontograph.index.inventory import discover_inventory
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.snapshots import pin_snapshot


def test_nested_fluent_calls_bound_raw_expr_and_receiver_expr() -> None:
    inner_fields = ",\n".join(
        f'  field_{i}: builder.string().meta({{ desc: "value from which option {i} applies" }})'
        for i in range(60)
    )
    ts_src = (
        "export const BigSchema = builder\n"
        f"  .object({{\n{inner_fields}\n  }})\n"
        "  .describe('outer schema')\n"
        "  .optional();\n"
        "export function runSql(db: any) {\n"
        "  return db.query('SELECT * FROM orders');\n"
        "}\n"
    ).encode()
    ext_ts = parse(ts_src, "typescript", "src/schema.ts")
    assert len(ext_ts.calls) > 100
    assert max(len(c.raw_expr) for c in ext_ts.calls) <= 240
    assert max(len(c.receiver_expr or "") for c in ext_ts.calls) <= 160
    assert sum(len(c.raw_expr) for c in ext_ts.calls) < len(ts_src) * 6
    sql_tables = {df.entity_key for df in ext_ts.data_facts if df.domain == "sql"}
    assert "table:orders" in sql_tables
    assert "table:which" not in sql_tables

    py_inner = ",\n".join(
        f'    k_{i}=make_field("{"x" * 80}", idx={i})'
        for i in range(30)
    )
    py_src = f"res = root_builder(\n{py_inner}\n).finalize().build()\n".encode()
    ext_py = parse(py_src, "python", "pkg/builder.py")
    assert len(ext_py.calls) > 25
    assert max(len(c.raw_expr) for c in ext_py.calls) <= 240
    assert max(len(c.receiver_expr or "") for c in ext_py.calls) <= 160


def test_discover_inventory_content_budget_retains_configs_and_skips_text(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").write_text('{"name": "demo"}', encoding="utf-8")
    for i in range(8):
        (repo / f"mod_{i}.py").write_text(
            f"def fn_{i}():\n    return '{'a' * 400}'\n", encoding="utf-8"
        )
    inv = discover_inventory(
        repo,
        policy=IndexPolicy(cochange_enabled=False),
        retain_contents_max_bytes=600,
        retain_text=False,
    )
    assert "package.json" in inv.contents
    assert len(inv.contents) < 9
    for _raw, obs in inv.contents.values():
        assert obs.text is None


def test_large_repo_streaming_path_matches_standard_build_exactly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pkg" / "core.py").write_text(
        "def compute_total(price: int, tax: int) -> int:\n"
        "    return price + tax\n",
        encoding="utf-8",
    )
    for i in range(6):
        (repo / "pkg" / f"svc_{i}.py").write_text(
            "from .core import compute_total\n"
            f"def handler_{i}(x: int) -> int:\n"
            f"    msg = 'unique_literal_token_{i}'\n"
            f"    unknown_helper_{i}(msg)\n"
            "    return compute_total(x, 1)\n",
            encoding="utf-8",
        )
    pol = IndexPolicy(cochange_enabled=False, pack_cas_blobs=True)

    cdir_std = tmp_path / "cache_std"
    sync_workspace(repo, SyncOptions(cache_dir=cdir_std, policy=pol))
    with pin_snapshot(repo, cache_dir=cdir_std) as snap_std:
        dump_std = canonical_dump(snap_std.conn, snap_std.graph)
        audit_std = audit_snapshot(snap_std, verify_sources=True, reparse=True)
        assert audit_std["valid"] is True

    monkeypatch.setattr(pipe_mod, "_STREAM_LARGE_REPO_THRESHOLD", 2)
    monkeypatch.setattr(pipe_mod, "_DISCOVERY_CONTENT_BUDGET_BYTES", 256)
    monkeypatch.setattr(pipe_mod, "_CAS_PACK_BATCH_FILES", 2)
    monkeypatch.setattr(pipe_mod, "_FTS_BATCH_FILES", 2)
    monkeypatch.setattr(pipe_mod, "_SQL_BATCH_ROWS", 3)

    cdir_stream = tmp_path / "cache_stream"
    sync_workspace(repo, SyncOptions(cache_dir=cdir_stream, policy=pol))
    with pin_snapshot(repo, cache_dir=cdir_stream) as snap_stream:
        dump_stream = canonical_dump(snap_stream.conn, snap_stream.graph)
        audit_stream = audit_snapshot(snap_stream, verify_sources=True, reparse=True)
        assert audit_stream["valid"] is True
        hits = search_lexical(snap_stream, "unique_literal_token_4", limit=5)
        assert any(h.path == "pkg/svc_4.py" for h in hits)

    assert dump_stream == dump_std
