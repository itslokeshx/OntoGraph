"""Hypothesis property-based tests: canonical incremental == fresh under random mutations."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from ontograph.config import IndexPolicy
from ontograph.index.incremental import canonical_dump
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.snapshots import pin_snapshot

_MUTATIONS = st.lists(
    st.tuples(
        st.sampled_from(
            [
                "add_ts",
                "edit_body",
                "format_only",
                "rename_file",
                "delete_file",
                "tsconfig_alias",
                "route_edit",
                "add_py_dup",
            ]
        ),
        st.integers(min_value=0, max_value=4),
        st.integers(min_value=1, max_value=99),
    ),
    min_size=3,
    max_size=10,
)


@settings(
    max_examples=12,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
@given(ops=_MUTATIONS)
def test_property_incremental_equals_fresh(ops: list[tuple[str, int, int]]) -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        repo = tmp / "repo"
        repo.mkdir()
        (repo / "src").mkdir()
        (repo / "src" / "core.ts").write_text("export function baseFn(x: number) { return x; }\n")
        (repo / "src" / "alt.ts").write_text(
            "export function baseFn(x: number) { return x + 10; }\n"
        )
        (repo / "tsconfig.json").write_text(
            '{"compilerOptions":{"baseUrl":".","paths":{"@core":["src/core.ts"]}}}'
        )
        (repo / "src" / "app.ts").write_text(
            "import { baseFn } from '@core';\nexport function run() { return baseFn(1); }\n"
        )

        inc_cache = tmp / "inc_cache"
        pol = IndexPolicy(cochange_enabled=False)
        sync_workspace(repo, SyncOptions(cache_dir=inc_cache, policy=pol))

        for step, (kind, slot, val) in enumerate(ops):
            target = repo / "src" / f"mod_{slot}.ts"
            if kind == "add_ts":
                target.write_text(
                    f"import {{ baseFn }} from '@core';\n"
                    f"export function work_{slot}() {{ return baseFn({val}); }}\n"
                )
            elif kind == "edit_body" and target.exists():
                target.write_text(
                    f"import {{ baseFn }} from '@core';\n"
                    f"export function work_{slot}() {{ return baseFn({val + step}); }}\n"
                )
            elif kind == "format_only" and target.exists():
                txt = target.read_text()
                target.write_text("\n\n  " + txt.strip() + "\n\n")
            elif kind == "rename_file" and target.exists():
                dest = repo / "src" / f"moved_{slot}_{step}.ts"
                target.rename(dest)
            elif kind == "delete_file" and target.exists():
                target.unlink()
            elif kind == "tsconfig_alias":
                tgt = "src/alt.ts" if val % 2 == 0 else "src/core.ts"
                (repo / "tsconfig.json").write_text(
                    f'{{"compilerOptions":{{"baseUrl":".","paths":{{"@core":["{tgt}"]}}}}}}'
                )
            elif kind == "route_edit":
                (repo / "src" / "api.py").write_text(
                    "from fastapi import FastAPI\n"
                    "app = FastAPI()\n"
                    f"@app.get('/items/{slot}/{{id}}')\n"
                    f"def get_item(id: str):\n    return {val}\n"
                )
            elif kind == "add_py_dup":
                (repo / "src" / f"dup_{slot}.py").write_text(
                    f"class Worker:\n    def validate(self):\n        return {val}\n"
                )

            sync_workspace(repo, SyncOptions(cache_dir=inc_cache, policy=pol))

        fresh_cache = tmp / "fresh_cache"
        shutil.rmtree(fresh_cache, ignore_errors=True)
        sync_workspace(repo, SyncOptions(cache_dir=fresh_cache, policy=pol, force=True))

        with (
            pin_snapshot(repo, cache_dir=inc_cache) as s_inc,
            pin_snapshot(repo, cache_dir=fresh_cache) as s_fresh,
        ):
            assert canonical_dump(s_inc.conn, s_inc.graph) == canonical_dump(
                s_fresh.conn, s_fresh.graph
            )
