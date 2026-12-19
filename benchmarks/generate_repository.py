"""Deterministic realistic multi-package repository generator (100 to 50,000+ files)."""

from __future__ import annotations

import json
import random
import time
from pathlib import Path
from typing import Any


def generate_realistic_repository(
    dest: Path,
    target_files: int,
    *,
    seed: int = 2026,
) -> dict[str, Any]:
    """Generate a deterministic multi-package polyglot repository with real cross-file edges."""
    t0 = time.perf_counter()
    rng = random.Random(seed)
    dest.mkdir(parents=True, exist_ok=True)

    # Package roots: web (TSX/TS), api (Express JS), py_svc (Python/FastAPI), shared (TS)
    (dest / "packages" / "web" / "src").mkdir(parents=True, exist_ok=True)
    (dest / "packages" / "api" / "src").mkdir(parents=True, exist_ok=True)
    (dest / "packages" / "py_svc" / "svc").mkdir(parents=True, exist_ok=True)
    (dest / "packages" / "shared" / "src").mkdir(parents=True, exist_ok=True)
    (dest / "tests").mkdir(parents=True, exist_ok=True)

    files_written: dict[str, int] = {
        "typescript": 0,
        "tsx": 0,
        "javascript": 0,
        "python": 0,
        "json": 0,
    }
    total_bytes = 0

    def _write(rel: str, text: str, lang: str) -> None:
        nonlocal total_bytes
        p = dest / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        raw = text.encode("utf-8")
        p.write_bytes(raw)
        total_bytes += len(raw)
        files_written[lang] = files_written.get(lang, 0) + 1

    _write(
        "package.json",
        json.dumps(
            {"name": "ontograph-bench-monorepo", "private": True, "workspaces": ["packages/*"]}
        ),
        "json",
    )
    _write(
        "packages/web/tsconfig.json",
        json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {"@web/*": ["src/*"]}}}),
        "json",
    )
    _write("packages/web/package.json", json.dumps({"name": "@bench/web"}), "json")
    _write("packages/api/package.json", json.dumps({"name": "@bench/api"}), "json")
    _write("packages/shared/package.json", json.dumps({"name": "@bench/shared"}), "json")
    _write(
        "packages/py_svc/pyproject.toml",
        '[project]\nname = "py-svc"\nversion = "0.1.0"\n',
        "json",
    )

    fixed_count = 6
    remaining = max(0, target_files - fixed_count)
    # Distribute across 4 domain file cohorts in groups of ~4 files per feature slice
    n_features = max(1, remaining // 4)

    for idx in range(n_features):
        mod_bucket = f"m{idx // 200}"
        # 1. Shared TypeScript utility (with duplicate `validate` plus unique symbol)
        ts_extra = "\n".join(
            f"export function helper_{idx}_{j}(v: number): number {{ return v + {j}; }}"
            for j in range(2 if idx % 5 != 0 else 8)
        )
        _write(
            f"packages/shared/src/{mod_bucket}/util_{idx}.ts",
            f"export class Model_{idx} {{\n"
            f"  validate(v: number): number {{ return v + {idx}; }}\n"
            f"}}\n"
            f"export function computeItem_{idx}(x: number): number {{\n"
            f"  const m = new Model_{idx}();\n"
            f"  return m.validate(x);\n"
            f"}}\n"
            f"{ts_extra}\n",
            "typescript",
        )

        # 2. Frontend TSX component with click handler + fetch/axios call
        prev_idx = (idx - 1) % max(1, n_features)
        prev_path = f"../../../shared/src/m{prev_idx // 200}/util_{prev_idx}"
        cycle_imp = (
            f"import {{ computeItem_{prev_idx} }} from '{prev_path}';\n"
            if idx % 7 == 0 and n_features > 1
            else ""
        )
        _write(
            f"packages/web/src/{mod_bucket}/Panel_{idx}.tsx",
            f"import {{ computeItem_{idx} }} from '../../../shared/src/{mod_bucket}/util_{idx}';\n"
            f"{cycle_imp}"
            f"export function sendAction_{idx}(id: string) {{\n"
            f"  computeItem_{idx}({idx});\n"
            f"  return fetch(`/api/v1/items_{idx}/${{id}}`, {{ method: 'POST' }});\n"
            f"}}\n"
            f"export function Panel_{idx}() {{\n"
            f"  return <button onClick={{() => sendAction_{idx}('1')}}>Go {idx}</button>;\n"
            f"}}\n",
            "tsx",
        )

        # 3. Express JS controller + route
        _write(
            f"packages/api/src/{mod_bucket}/route_{idx}.js",
            f"const {{ Router }} = require('express');\n"
            f"const router = Router();\n"
            f"function save_{idx}(req, res) {{\n"
            f"  return db.query('SELECT * FROM items_{idx}');\n"
            f"}}\n"
            f"router.post('/api/v1/items_{idx}/:id', save_{idx});\n"
            f"module.exports = {{ router, save_{idx} }};\n",
            "javascript",
        )

        # 4. Python service + class inheritance / methods
        if idx % 4 == 0:
            _write(
                f"packages/py_svc/svc/{mod_bucket}/svc_{idx}.py",
                f"class BaseSvc_{idx}:\n"
                f"    def prepare(self) -> int:\n"
                f"        return {idx}\n\n"
                f"class Service_{idx}(BaseSvc_{idx}):\n"
                f"    def validate(self) -> int:\n"
                f"        return self.prepare()\n"
                f"    def run_step(self) -> int:\n"
                f"        return self.validate()\n",
                "python",
            )
        else:
            _write(
                f"packages/py_svc/svc/{mod_bucket}/svc_{idx}.py",
                f"def process_{idx}(val: int) -> int:\n"
                f"    return val + {rng.randint(1, 50)}\n",
                "python",
            )

    # Top up exact file count with test files if target_files % 4 != 0
    current_total = sum(files_written.values())
    extra_idx = 0
    while current_total < target_files:
        _write(
            f"tests/unit_extra_{extra_idx}.py",
            f"def test_smoke_{extra_idx}():\n    assert {extra_idx} >= 0\n",
            "python",
        )
        current_total += 1
        extra_idx += 1

    elapsed = time.perf_counter() - t0
    return {
        "seed": seed,
        "target_files": target_files,
        "actual_files": current_total,
        "total_bytes": total_bytes,
        "language_mix": files_written,
        "generation_time_s": round(elapsed, 3),
    }
