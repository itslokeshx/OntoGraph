#!/usr/bin/env python3
"""Developer-only offline evaluation, replay, pilot-prep, and scoring runner for OntoGraph V3.

Strictly offline and deterministic: never invokes live LLM APIs, never modifies benchmark
source snapshots, and keeps all private graders, Arm C fixtures, and raw receipts outside
the OntoGraph source tree and distributed wheels.

Subcommands:
    preflight        Capture redacted baseline & frozen-contract manifest.json.
    ingest           Normalize exports (disjoint U/W/R/O), dedupe, attribute round-trips.
    replay           Stage-by-stage offline replay without an LLM (evidence.jsonl).
    prepare-pilot    Materialize isolated 18-session A/B/C pilot kit + atomic checkpoint.
    validate-export  Instant offline validation of a single manual session export.
    score            Join manifest, normalized receipts, and blinded verdicts -> scorecard.json.
    compare          Fixed offline ablations, reference comparison & renamed fixtures.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import math
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import textwrap
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EVAL_ROOT = Path.home() / "ontograph-v3-eval"
DEFAULT_BASELINE_DIR = DEFAULT_EVAL_ROOT / "baseline_e3cd000"
PARSER_VERSION = "v3-eval-1.0.0"

PILOT_GUIDANCE_A = (
    "Use native repository tools. Batch independent lookups and verify missing facts. "
    "Answer once every requested point is supported."
)
PILOT_GUIDANCE_BC = (
    "Use OntoGraph where useful. Batch independent lookups and verify missing facts. "
    "Answer once every requested point is supported."
)

MEALIE_SYMPTOM_PROMPT = (
    "When multiple clients update the same recipe at the same time, ingredients, "
    "instructions and notes can be duplicated even if only the description changes. "
    "Identify the mechanism, affected files and functions, and the execution path. "
    "Explain a suitable fix and its limitations using exact source evidence. "
    "Work read-only. Do not edit files, install dependencies, consult external sources "
    "or use prior sessions."
)

MEMOS_SYMPTOM_PROMPT = (
    "A public OAuth2 identity provider without a client secret or scopes cannot be saved "
    "through the web interface. When configured through the API, sign-in still fails "
    "before authorization-code exchange. Trace both failures through the relevant files "
    "and functions. Explain what each layer accepts or rejects, citing source evidence. "
    "Work read-only. Do not edit files, install dependencies, consult external sources "
    "or use prior sessions."
)

# Exact 3-block x 6-session = 18-session counterbalanced screening schedule (Section 5).
PILOT_SCHEDULE_SPEC: tuple[tuple[int, int, str, str], ...] = (
    # Block 1
    (1, 1, "mealie", "A"),
    (1, 2, "mealie", "B"),
    (1, 3, "mealie", "C"),
    (1, 4, "memos", "C"),
    (1, 5, "memos", "B"),
    (1, 6, "memos", "A"),
    # Block 2
    (2, 1, "memos", "A"),
    (2, 2, "memos", "C"),
    (2, 3, "memos", "B"),
    (2, 4, "mealie", "B"),
    (2, 5, "mealie", "C"),
    (2, 6, "mealie", "A"),
    # Block 3
    (3, 1, "mealie", "C"),
    (3, 2, "mealie", "A"),
    (3, 3, "mealie", "B"),
    (3, 4, "memos", "B"),
    (3, 5, "memos", "A"),
    (3, 6, "memos", "C"),
)

# Source-verified private fact rubrics (used offline only, written strictly outside target repos).
MEALIE_PRIVATE_FACTS: tuple[dict[str, Any], ...] = (
    {
        "fact_id": "M1",
        "title": "Sparse PATCH entry point and service delegation vs full PUT",
        "required_paths": [
            "mealie/routes/recipe/recipe_crud_routes.py",
            "mealie/services/recipe/recipe_service.py",
        ],
        "spans": [
            {
                "path": "mealie/routes/recipe/recipe_crud_routes.py",
                "symbol": "RecipeController.patch_one",
                "line_start": 780,
                "line_end": 801,
            },
            {
                "path": "mealie/services/recipe/recipe_service.py",
                "symbol": "RecipeService.patch_one",
                "line_start": 810,
                "line_end": 817,
            },
        ],
        "evidence_markers": ["patch_one", "exclude_unset=True", "group_recipes.patch"],
    },
    {
        "fact_id": "M2",
        "title": "Generic patch loads full stored entity and merges sparse dict",
        "required_paths": ["mealie/repos/repository_generic.py"],
        "spans": [
            {
                "path": "mealie/repos/repository_generic.py",
                "symbol": "RepositoryGeneric.patch",
                "line_start": 260,
                "line_end": 268,
            }
        ],
        "evidence_markers": ["model_validate", "model_dump", "entry_as_dict.update"],
    },
    {
        "fact_id": "M3",
        "title": "Inherited self.update dispatches to concrete RepositoryRecipes.update",
        "required_paths": ["mealie/repos/repository_recipes.py"],
        "spans": [
            {
                "path": "mealie/repos/repository_recipes.py",
                "symbol": "RepositoryRecipes.update",
                "line_start": 316,
                "line_end": 372,
            }
        ],
        "evidence_markers": ["entry = self._query_one", "entry.update(", "self.session.commit"],
    },
    {
        "fact_id": "M4",
        "title": "BaseMixins.update re-invokes RecipeModel.__init__ replacing child collections",
        "required_paths": [
            "mealie/db/models/_model_base.py",
            "mealie/db/models/recipe/recipe.py",
        ],
        "spans": [
            {
                "path": "mealie/db/models/_model_base.py",
                "symbol": "BaseMixins.update",
                "line_start": 41,
                "line_end": 48,
            },
            {
                "path": "mealie/db/models/recipe/recipe.py",
                "symbol": "RecipeModel.__init__",
                "line_start": 195,
                "line_end": 229,
            },
        ],
        "evidence_markers": [
            "self.__init__(*args, **kwargs)",
            "RecipeIngredientModel",
            "RecipeInstruction",
            "Note(",
        ],
    },
    {
        "fact_id": "M5",
        "title": "Child ORM cascade delete-orphan and unguarded concurrent read-modify-write",
        "required_paths": [
            "mealie/db/models/recipe/recipe.py",
            "mealie/repos/repository_recipes.py",
        ],
        "spans": [
            {
                "path": "mealie/db/models/recipe/recipe.py",
                "symbol": "RecipeModel",
                "line_start": 107,
                "line_end": 125,
            }
        ],
        "evidence_markers": ["delete-orphan", "recipe_ingredient", "recipe_instructions"],
    },
    {
        "fact_id": "M6",
        "title": "Fix mechanism, transaction/lock scope, assumptions, and regression assertion",
        "required_paths": ["mealie/repos/repository_recipes.py"],
        "spans": [],
        "evidence_markers": [],
    },
)

MEMOS_PRIVATE_FACTS: tuple[dict[str, Any], ...] = (
    {
        "fact_id": "O1",
        "title": "Web dialog blocks save when clientSecret is empty (creating) or scopes empty",
        "required_paths": ["web/src/components/CreateIdentityProviderDialog.tsx"],
        "spans": [
            {
                "path": "web/src/components/CreateIdentityProviderDialog.tsx",
                "symbol": "allowConfirmAction",
                "line_start": 302,
                "line_end": 326,
            }
        ],
        "evidence_markers": [
            "allowConfirmAction",
            "clientSecret",
            "normalizeScopes(oauth2Scopes).length",
        ],
    },
    {
        "fact_id": "O2",
        "title": "Backend domain validator accepts empty clientSecret and empty scopes slice",
        "required_paths": ["core/identityprovider/identityprovider.go"],
        "spans": [
            {
                "path": "core/identityprovider/identityprovider.go",
                "symbol": "validateOAuth2Config",
                "line_start": 42,
                "line_end": 70,
            }
        ],
        "evidence_markers": ["validateOAuth2Config", "config.Scopes"],
    },
    {
        "fact_id": "O3",
        "title": (
            "API CreateIdentityProvider persists after domain validation without secret/scopes"
        ),
        "required_paths": ["server/api/idp_service.go"],
        "spans": [
            {
                "path": "server/api/idp_service.go",
                "symbol": "CreateIdentityProvider",
                "line_start": 19,
                "line_end": 55,
            }
        ],
        "evidence_markers": ["CreateIdentityProvider", "identityprovider.Validate"],
    },
    {
        "fact_id": "O4",
        "title": "SSO SignIn dispatches to resolveSSOIdentity before token exchange",
        "required_paths": ["server/api/auth_service.go", "server/api/auth_service_sso.go"],
        "spans": [
            {
                "path": "server/api/auth_service.go",
                "symbol": "SignIn",
                "line_start": 97,
                "line_end": 111,
            },
            {
                "path": "server/api/auth_service_sso.go",
                "symbol": "resolveSSOIdentity",
                "line_start": 208,
                "line_end": 223,
            },
        ],
        "evidence_markers": ["resolveSSOIdentity", "oauth2.NewIdentityProvider", "ExchangeToken"],
    },
    {
        "fact_id": "O5",
        "title": "OAuth2 provider constructor rejects empty clientSecret before ExchangeToken",
        "required_paths": ["provider/idp/oauth2/oauth2.go"],
        "spans": [
            {
                "path": "provider/idp/oauth2/oauth2.go",
                "symbol": "NewIdentityProvider",
                "line_start": 35,
                "line_end": 62,
            }
        ],
        "evidence_markers": [
            "NewIdentityProvider",
            "config.ClientSecret",
            "is empty but required",
        ],
    },
    {
        "fact_id": "O6",
        "title": "Separate treatment of clientSecret vs scopes across UI, API, and SSO layers",
        "required_paths": [
            "web/src/components/CreateIdentityProviderDialog.tsx",
            "provider/idp/oauth2/oauth2.go",
        ],
        "spans": [],
        "evidence_markers": [],
    },
)

# Arm C primary (<= 4,800 B cap matching current balanced policy) & expanded (<= 9,800 B) specs.
# Strictly verbatim source spans with neutral labels; zero diagnosis, fix, or rank scores.
ARM_C_FIXTURE_SPECS: dict[str, dict[str, Any]] = {
    "mealie_primary_4800": {
        "task_id": "mealie",
        "condition": "primary_4800",
        "max_bytes": 4800,
        "header": "# Bug Localization (OK, source_fixture)",
        "spans": [
            ("mealie/routes/recipe/recipe_crud_routes.py", 780, 784, "RecipeController.patch_one"),
            ("mealie/services/recipe/recipe_service.py", 810, 817, "RecipeService.patch_one"),
            ("mealie/repos/repository_generic.py", 260, 268, "RepositoryGeneric.patch"),
            ("mealie/repos/repository_recipes.py", 316, 322, "RepositoryRecipes.update (load)"),
            ("mealie/repos/repository_recipes.py", 368, 372, "RepositoryRecipes.update (commit)"),
            ("mealie/db/models/_model_base.py", 41, 48, "BaseMixins.update"),
            ("mealie/db/models/recipe/recipe.py", 107, 113, "RecipeModel.recipe_ingredient"),
            ("mealie/db/models/recipe/recipe.py", 119, 124, "RecipeModel.recipe_instructions"),
            ("mealie/db/models/recipe/recipe.py", 143, 143, "RecipeModel.notes"),
            ("mealie/db/models/recipe/recipe.py", 212, 228, "RecipeModel.__init__ (children)"),
        ],
    },
    "mealie_expanded_9800": {
        "task_id": "mealie",
        "condition": "expanded_9800_non_primary",
        "max_bytes": 9800,
        "header": "# Bug Localization (OK, source_fixture)",
        "spans": [
            ("mealie/routes/recipe/recipe_crud_routes.py", 780, 801, "RecipeController.patch_one"),
            ("mealie/services/recipe/recipe_service.py", 810, 817, "RecipeService.patch_one"),
            ("mealie/repos/repository_generic.py", 260, 268, "RepositoryGeneric.patch"),
            ("mealie/repos/repository_recipes.py", 316, 372, "RepositoryRecipes.update"),
            ("mealie/db/models/_model_base.py", 41, 48, "BaseMixins.update"),
            ("mealie/db/models/recipe/recipe.py", 107, 125, "RecipeModel (child relationships)"),
            ("mealie/db/models/recipe/recipe.py", 195, 229, "RecipeModel.__init__"),
        ],
    },
    "mealie_negative_omission": {
        "task_id": "mealie",
        "condition": "negative_omission_control",
        "max_bytes": 4800,
        "header": "# Bug Localization (OK, source_fixture)",
        "spans": [
            ("mealie/routes/recipe/recipe_crud_routes.py", 780, 793, "RecipeController.patch_one"),
            ("mealie/services/recipe/recipe_service.py", 810, 817, "RecipeService.patch_one"),
        ],
    },
    "memos_primary_4800": {
        "task_id": "memos",
        "condition": "primary_4800",
        "max_bytes": 4800,
        "header": "# Bug Localization (OK, source_fixture)",
        "spans": [
            ("web/src/components/CreateIdentityProviderDialog.tsx", 302, 326, "allowConfirmAction"),
            ("core/identityprovider/identityprovider.go", 42, 48, "validateOAuth2Config (head)"),
            ("core/identityprovider/identityprovider.go", 61, 70, "validateOAuth2Config (scopes)"),
            ("server/api/idp_service.go", 19, 19, "CreateIdentityProvider (sig)"),
            ("server/api/idp_service.go", 41, 45, "CreateIdentityProvider (validate)"),
            ("server/api/auth_service.go", 97, 103, "SignIn (SSO branch)"),
            ("server/api/auth_service_sso.go", 209, 219, "resolveSSOIdentity"),
            ("provider/idp/oauth2/oauth2.go", 38, 62, "NewIdentityProvider"),
        ],
    },
    "memos_expanded_9800": {
        "task_id": "memos",
        "condition": "expanded_9800_non_primary",
        "max_bytes": 9800,
        "header": "# Bug Localization (OK, source_fixture)",
        "spans": [
            ("web/src/components/CreateIdentityProviderDialog.tsx", 302, 326, "allowConfirmAction"),
            (
                "core/identityprovider/identityprovider.go",
                19,
                70,
                "Validate / validateOAuth2Config",
            ),
            ("server/api/idp_service.go", 19, 55, "CreateIdentityProvider"),
            ("server/api/auth_service.go", 97, 111, "SignIn (SSO branch)"),
            ("server/api/auth_service_sso.go", 209, 219, "resolveSSOIdentity"),
            ("provider/idp/oauth2/oauth2.go", 38, 62, "NewIdentityProvider"),
        ],
    },
    "memos_negative_omission": {
        "task_id": "memos",
        "condition": "negative_omission_control",
        "max_bytes": 4800,
        "header": "# Bug Localization (OK, source_fixture)",
        "spans": [
            ("web/src/components/CreateIdentityProviderDialog.tsx", 302, 326, "allowConfirmAction"),
            ("core/identityprovider/identityprovider.go", 42, 70, "validateOAuth2Config"),
        ],
    },
}


# ---------------------------------------------------------------------------
# Generic Utilities: Redaction, Atomic I/O, Hashing, Text/Token Measurements
# ---------------------------------------------------------------------------


def redact_path(value: str | Path) -> str:
    """Replace private home/repo prefixes with portable placeholders."""
    raw = str(value)
    repo_str = str(REPO_ROOT.resolve())
    home_str = str(Path.home().resolve())
    if repo_str and raw.startswith(repo_str):
        return "<REPO>" + raw[len(repo_str) :]
    if home_str and raw.startswith(home_str):
        return "<HOME>" + raw[len(home_str) :]
    return raw


def ensure_private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)
    return path


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.tmp.{os.getpid()}"
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def atomic_write_json(path: Path, obj: Any) -> None:
    atomic_write_text(path, json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def atomic_write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    lines = [json.dumps(r, sort_keys=True, ensure_ascii=False) for r in rows]
    atomic_write_text(path, ("\n".join(lines) + "\n") if lines else "")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprint_source_tree(
    root: Path,
    *,
    ignore_dirs: frozenset[str] = frozenset(
        {
            ".git",
            ".opencode",
            ".venv",
            "node_modules",
            "__pycache__",
            ".pytest_cache",
            ".mypy_cache",
            ".ruff_cache",
        }
    ),
    ignore_files: frozenset[str] = frozenset({"opencode.json", "AGENTS.md", ".mcp.json"}),
) -> dict[str, Any]:
    """Compute deterministic content fingerprint over a source directory."""
    h = hashlib.sha256()
    file_count = 0
    total_bytes = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in ignore_dirs)
        for fn in sorted(filenames):
            if fn in ignore_files:
                continue
            fp = Path(dirpath) / fn
            if fp.is_symlink() or not fp.is_file():
                continue
            rel = fp.relative_to(root).as_posix()
            fsha = sha256_file(fp)
            sz = fp.stat().st_size
            h.update(f"{rel}\0{sz}\0{fsha}\n".encode())
            file_count += 1
            total_bytes += sz
    return {
        "tree_sha256": h.hexdigest(),
        "file_count": file_count,
        "total_bytes": total_bytes,
    }


def check_ancestor_instruction_files(workspace: Path) -> list[str]:
    """Return any AGENTS.md / opencode.json / .mcp.json found in ancestor directories."""
    found: list[str] = []
    cur = workspace.resolve().parent
    while True:
        for name in ("AGENTS.md", "CLAUDE.md", "opencode.json", ".mcp.json"):
            cand = cur / name
            if cand.exists():
                found.append(redact_path(cand))
        if cur == cur.parent:
            break
        cur = cur.parent
    return found


def measure_payload_sizing(
    text: str,
    *,
    structured_payload: dict[str, Any] | None = None,
    host_truncated: bool = False,
    host_visible_text: str | None = None,
) -> dict[str, Any]:
    """Measure UTF-8 bytes, chars, multibyte delta, wrapper overhead, and token estimates."""
    utf8_bytes = len(text.encode("utf-8", "replace"))
    char_count = len(text)
    multibyte_extra_bytes = max(0, utf8_bytes - char_count)
    lines = text.splitlines()
    line_label_bytes = 0
    markdown_wrapper_bytes = 0
    code_body_bytes = 0
    in_fence = False
    for ln in lines:
        ln_b = len(ln.encode("utf-8", "replace")) + 1
        stripped = ln.lstrip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            markdown_wrapper_bytes += ln_b
        elif in_fence:
            m = re.match(r"^\s*\d+\|\s?", ln)
            if m:
                lbl_b = len(m.group(0).encode("utf-8"))
                line_label_bytes += lbl_b
                code_body_bytes += max(0, ln_b - lbl_b)
            else:
                code_body_bytes += ln_b
        else:
            markdown_wrapper_bytes += ln_b

    # Reference token estimate (whitespace/punctuation subword proxy) vs heuristic bytes/4.
    ref_tokens = len(re.findall(r"[A-Za-z_][A-Za-z0-9_]*|\d+|[^\sA-Za-z0-9_]", text))
    # Multibyte characters (CJK/emoji/etc.) consume roughly 1–2 tokens per code point.
    non_ascii_chars = sum(1 for ch in text if ord(ch) > 127)
    tokenizer_proxy_tokens = max(
        1 if utf8_bytes else 0,
        math.ceil(ref_tokens * 0.85 + non_ascii_chars * 0.75),
    )
    byte_est_tokens = math.ceil(utf8_bytes / 4.0) if utf8_bytes else 0

    structured_bytes = (
        len(json.dumps(structured_payload, separators=(",", ":"), ensure_ascii=False).encode())
        if structured_payload is not None
        else 0
    )
    duplicate_structured_bytes = (
        min(utf8_bytes, structured_bytes) if (utf8_bytes > 0 and structured_bytes > 0) else 0
    )
    visible_bytes = (
        len(host_visible_text.encode("utf-8", "replace"))
        if host_visible_text is not None
        else utf8_bytes
    )
    return {
        "utf8_bytes": utf8_bytes,
        "char_count": char_count,
        "multibyte_extra_bytes": multibyte_extra_bytes,
        "code_body_bytes": code_body_bytes,
        "line_label_bytes": line_label_bytes,
        "markdown_wrapper_bytes": markdown_wrapper_bytes,
        "structured_payload_bytes": structured_bytes,
        "duplicate_structured_bytes": duplicate_structured_bytes,
        "host_truncated": bool(host_truncated or visible_bytes < utf8_bytes),
        "host_visible_bytes": visible_bytes,
        "byte_est_tokens": byte_est_tokens,
        "ref_est_tokens": ref_tokens,
        "tokenizer_proxy_tokens": tokenizer_proxy_tokens,
    }


# ---------------------------------------------------------------------------
# Section 3: Canonical Usage Normalization & Receipt Ingestion
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NormalizedUsage:
    u_ordinary: int
    w_cache_write: int
    r_cache_read: int
    o_output: int
    reasoning_subset: int
    fresh: int
    total: int
    schema: str
    usage_source: str
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_usage_record(
    raw: dict[str, Any] | None,
    *,
    schema: Literal["auto", "opencode", "openai_inclusive", "anthropic_disjoint"] = "auto",
    usage_source: str = "provider_response",
) -> NormalizedUsage | None:
    """Normalize provider/host usage into disjoint (U, W, R, O) counts.

    Definitions:
        U = ordinary uncached input
        W = newly written cache input
        R = reused cached input
        O = all generated output including reasoning counted once
        fresh = U + W
        total = U + W + R + O
    """
    if raw is None or not isinstance(raw, dict) or not raw:
        return None
    warnings: list[str] = []

    eff_schema = schema
    if eff_schema == "auto":
        if "cache" in raw and isinstance(raw["cache"], dict):
            eff_schema = "opencode"
        elif any(
            k in raw
            for k in (
                "prompt_tokens_details",
                "cached_tokens",
                "cached",
                "input_tokens_details",
                "inclusive_input",
            )
        ):
            eff_schema = "openai_inclusive"
        elif any(
            k in raw
            for k in (
                "ordinary",
                "ordinary_input",
                "cache_creation_input_tokens",
                "cache_read_input_tokens",
            )
        ):
            eff_schema = "anthropic_disjoint"
        else:
            eff_schema = "opencode"

    if eff_schema == "opencode":
        cache = raw.get("cache") if isinstance(raw.get("cache"), dict) else {}
        u = int(raw.get("input", 0) or 0)
        r = int(cache.get("read", 0) or 0)
        w = int(cache.get("write", 0) or 0)
        out_vis = int(raw.get("output", 0) or 0)
        reas = int(raw.get("reasoning", 0) or 0)
        # OpenCode v2 stores output and reasoning disjointly.
        o = out_vis + reas
    elif eff_schema == "openai_inclusive":
        inp_total = int(raw.get("input", raw.get("prompt_tokens", raw.get("input_tokens", 0))) or 0)
        in_det = raw.get("prompt_tokens_details") or raw.get("input_tokens_details") or {}
        if not isinstance(in_det, dict):
            in_det = {}
        r = int(raw.get("cached", raw.get("cached_tokens", in_det.get("cached_tokens", 0))) or 0)
        w = int(raw.get("cache_write", raw.get("write", in_det.get("cache_write_tokens", 0))) or 0)
        u = inp_total - r - w
        if u < 0:
            warnings.append(f"negative_ordinary_input_clamped:{u}")
            u = 0
        o = int(raw.get("output", raw.get("completion_tokens", raw.get("output_tokens", 0))) or 0)
        out_det = raw.get("completion_tokens_details") or raw.get("output_tokens_details") or {}
        if not isinstance(out_det, dict):
            out_det = {}
        reas = int(raw.get("reasoning", out_det.get("reasoning_tokens", 0)) or 0)
        if reas > o:
            warnings.append(f"reasoning_exceeded_inclusive_output:{reas}>{o}")
            o = reas
    else:
        # anthropic_disjoint
        u = int(raw.get("ordinary", raw.get("ordinary_input", raw.get("input_tokens", 0))) or 0)
        w = int(
            raw.get("cache_write", raw.get("write", raw.get("cache_creation_input_tokens", 0))) or 0
        )
        r = int(raw.get("cache_read", raw.get("read", raw.get("cache_read_input_tokens", 0))) or 0)
        o = int(raw.get("output", raw.get("output_tokens", 0)) or 0)
        reas = int(raw.get("reasoning", 0) or 0)
        if raw.get("reasoning_disjoint", False):
            o += reas

    for label, val in (("U", u), ("W", w), ("R", r), ("O", o), ("reasoning", reas)):
        if val < 0:
            raise ValueError(f"Negative token count for {label}: {val}")

    fresh = u + w
    total = u + w + r + o
    if "total" in raw and raw["total"] is not None:
        reported_total = int(raw["total"])
        if reported_total != total:
            warnings.append(f"reported_total_diff:{reported_total}!={total}")
    return NormalizedUsage(
        u_ordinary=u,
        w_cache_write=w,
        r_cache_read=r,
        o_output=o,
        reasoning_subset=reas,
        fresh=fresh,
        total=total,
        schema=eff_schema,
        usage_source=usage_source,
        warnings=tuple(warnings),
    )


def reconcile_provider_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate streaming snapshots & child summary wrappers while preserving real retries.

    Rules:
    - Multiple streaming snapshots (`event_kind` in stream_delta/stream_snapshot/final) with
      the same `(session_id, request_id)` collapse to ONE final record (highest sequence/last).
    - Two real retries with the same prompt hash but distinct `request_id` BOTH remain.
    - Wrapper records (`is_summary_wrapper=True` or `event_kind == 'child_summary'`) whose
      child request IDs are already represented are excluded from additive totals (kept as
      reconciliation metadata only).
    """
    by_req: dict[tuple[str, str], dict[str, Any]] = {}
    order: list[tuple[str, str]] = []
    represented_ids: set[str] = set()
    wrappers: list[dict[str, Any]] = []

    for idx, ev in enumerate(events):
        ekind = str(ev.get("event_kind") or "final").lower()
        if ev.get("is_summary_wrapper") or ekind in ("child_summary", "session_summary"):
            wrappers.append(ev)
            continue
        sid = str(ev.get("session_id") or "")
        rid = str(ev.get("request_id") or f"req_{idx}")
        represented_ids.add(rid)
        key = (sid, rid)
        if key not in by_req:
            order.append(key)
            by_req[key] = dict(ev)
        else:
            prev = by_req[key]
            # Streaming snapshot reconciliation: prefer final > snapshot > delta, or later seq.
            rank_map = {"stream_delta": 0, "stream_snapshot": 1, "final": 2}
            prev_r = rank_map.get(str(prev.get("event_kind") or "final").lower(), 1)
            cur_r = rank_map.get(ekind, 1)
            prev_seq = int(prev.get("seq", -1))
            cur_seq = int(ev.get("seq", idx))
            if cur_r > prev_r or (cur_r == prev_r and cur_seq >= prev_seq):
                by_req[key] = dict(ev)

    out: list[dict[str, Any]] = [by_req[k] for k in order]
    for w in wrappers:
        child_ids = set(str(x) for x in (w.get("child_request_ids") or ()))
        if child_ids and child_ids.issubset(represented_ids):
            continue
        if not child_ids and represented_ids:
            continue
        out.append(dict(w))
    return out


def _extract_tool_output_text(content_item: dict[str, Any]) -> str:
    st = content_item.get("state")
    if isinstance(st, dict):
        parts = st.get("content")
        if isinstance(parts, list):
            joined = "\n".join(
                str(p.get("text", "")) for p in parts if isinstance(p, dict) and p.get("text")
            )
            if joined:
                return joined
        if st.get("output"):
            return str(st["output"])
        err = st.get("error")
        if isinstance(err, dict):
            return str(err.get("message", err))
        if err:
            return str(err)
    return str(content_item.get("output") or "")


def _classify_request_attribution(
    tool_calls: list[dict[str, Any]],
    *,
    is_final_text_only: bool,
    seen_reads: set[tuple[str, int | None, int | None]],
) -> str:
    if is_final_text_only or not tool_calls:
        return "output_generation"
    cats: list[str] = []
    for tc in tool_calls:
        name = str(tc.get("tool") or "").lower()
        out = str(tc.get("output_preview") or "")
        inp = tc.get("input") if isinstance(tc.get("input"), dict) else {}
        if tc.get("is_error") or "INVALID_INPUT" in out or "INVALID_HANDLE" in out:
            if "expand_context" in name:
                cats.append("invalid_expansion")
            else:
                cats.append("tool_failure")
        elif "NO_MATCH" in out or "updated_at" in out and "updated_at" not in str(inp):
            cats.append("wrong_member")
        elif inp.get("force") is True:
            cats.append("forced_resend")
        elif name in ("read", "read_file"):
            rkey = (
                str(inp.get("path") or inp.get("filePath") or ""),
                inp.get("offset"),
                inp.get("limit"),
            )
            if rkey in seen_reads:
                cats.append("reread")
            else:
                seen_reads.add(rkey)
                cats.append("missing_evidence")
        elif any(k in name for k in ("locate_bug", "grep", "glob", "search", "find", "list")):
            cats.append("discovery")
        elif any(k in name for k in ("bash", "shell", "terminal", "test")):
            cats.append("verification")
        else:
            cats.append("missing_evidence")
    priority = (
        "invalid_expansion",
        "tool_failure",
        "wrong_member",
        "forced_resend",
        "reread",
        "discovery",
        "verification",
        "missing_evidence",
    )
    for p in priority:
        if p in cats:
            return p
    return "missing_evidence"


def parse_opencode_export(
    path: Path,
    *,
    fact_specs: tuple[dict[str, Any], ...] = (),
) -> dict[str, Any]:
    """Parse one OpenCode v2 session JSON export into normalized requests, calls, and summary."""
    raw_bytes = path.read_bytes()
    content_digest = sha256_bytes(raw_bytes)
    data = json.loads(raw_bytes.decode("utf-8"))
    info = data.get("info") if isinstance(data.get("info"), dict) else {}
    session_id = str(info.get("id") or data.get("session_id") or f"file:{content_digest[:16]}")
    title = str(info.get("title") or path.stem)
    messages = data.get("messages") if isinstance(data.get("messages"), list) else []

    user_prompts: list[str] = []
    requests: list[dict[str, Any]] = []
    calls: list[dict[str, Any]] = []
    seen_reads: set[tuple[str, int | None, int | None]] = set()

    # Track cumulative visible tool text to compute first_sufficient_request offline.
    visible_tool_corpus: list[str] = []
    first_sufficient_request: int | None = None
    fact_checks = [f for f in fact_specs if f.get("evidence_markers")]

    req_index = 0
    first_ts_ms: int | None = None
    last_ts_ms: int | None = None

    for msg in messages:
        if not isinstance(msg, dict):
            continue
        mtype = str(msg.get("type") or "")
        mtime = msg.get("time") if isinstance(msg.get("time"), dict) else {}
        t_created = mtime.get("created")
        t_completed = mtime.get("completed")
        if isinstance(t_created, (int, float)):
            first_ts_ms = (
                int(t_created) if first_ts_ms is None else min(first_ts_ms, int(t_created))
            )
        if isinstance(t_completed, (int, float)):
            last_ts_ms = (
                int(t_completed) if last_ts_ms is None else max(last_ts_ms, int(t_completed))
            )

        if mtype == "user":
            txt = str(msg.get("text") or "").strip()
            if txt:
                user_prompts.append(txt)
            continue

        if mtype != "assistant":
            continue

        req_index += 1
        # Check if prior requests already supplied all required fact markers before this request.
        if fact_checks and first_sufficient_request is None and visible_tool_corpus:
            joined_vis = "\n".join(visible_tool_corpus)
            if all(any(m in joined_vis for m in f["evidence_markers"]) for f in fact_checks):
                first_sufficient_request = req_index

        norm = normalize_usage_record(
            msg.get("tokens") if isinstance(msg.get("tokens"), dict) else None,
            schema="opencode",
            usage_source="opencode_assistant_message",
        )
        finish = str(msg.get("finish") or "")
        status = "completed"
        if norm is None:
            status = "missing_receipt"
        elif finish in ("timeout", "error", "cancelled", "length"):
            status = finish

        content_items = msg.get("content") if isinstance(msg.get("content"), list) else []
        req_tools: list[dict[str, Any]] = []
        for c in content_items:
            if not isinstance(c, dict) or c.get("type") != "tool":
                continue
            tool_name = str(c.get("name") or c.get("tool") or "")
            st = c.get("state") if isinstance(c.get("state"), dict) else {}
            inp = st.get("input") if isinstance(st.get("input"), dict) else {}
            out_text = _extract_tool_output_text(c)
            visible_tool_corpus.append(out_text)
            t_dict = c.get("time") if isinstance(c.get("time"), dict) else {}
            dur_ms: float | None = None
            if isinstance(t_dict.get("ran"), (int, float)) and isinstance(
                t_dict.get("completed"), (int, float)
            ):
                dur_ms = round(float(t_dict["completed"]) - float(t_dict["ran"]), 2)
            sizing = measure_payload_sizing(
                out_text,
                host_truncated=bool(
                    isinstance(st.get("metadata"), dict) and st["metadata"].get("truncated")
                ),
            )
            is_err = st.get("status") == "error" or "INVALID_INPUT" in out_text
            batch_sz = 1
            if isinstance(inp.get("symbols"), list):
                batch_sz = max(1, len(inp["symbols"]))
            elif isinstance(inp.get("ids"), list):
                batch_sz = max(1, len(inp["ids"]))
            call_rec = {
                "session_id": session_id,
                "tool": tool_name,
                "calling_request": req_index,
                "first_consuming_request": req_index + 1,
                "duration_ms": dur_ms,
                "is_error": is_err,
                "status": str(st.get("status") or ""),
                "batch_size": batch_sz,
                "bytes": sizing["utf8_bytes"],
                "byte_est_tokens": sizing["byte_est_tokens"],
                "ref_est_tokens": sizing["ref_est_tokens"],
                "host_truncated": sizing["host_truncated"],
                "expansion_target": str(
                    inp.get("handle") or (inp.get("ids")[0] if inp.get("ids") else "")
                )
                if "expand_context" in tool_name
                else "",
                "source_identity": str(inp.get("path") or inp.get("path_hint") or ""),
                "force": bool(inp.get("force", False)),
                "input": inp,
                "output_preview": out_text[:180],
            }
            calls.append(call_rec)
            req_tools.append(call_rec)

        attribution = _classify_request_attribution(
            req_tools, is_final_text_only=not req_tools, seen_reads=seen_reads
        )
        req_dur_ms: float | None = None
        if isinstance(t_created, (int, float)) and isinstance(t_completed, (int, float)):
            req_dur_ms = round(float(t_completed) - float(t_created), 2)

        requests.append(
            {
                "session_id": session_id,
                "request_id": str(msg.get("id") or f"{session_id}:req:{req_index}"),
                "request_index": req_index,
                "purpose": "main_agent",
                "parent_id": None,
                "status": status,
                "finish": finish,
                "model": str(msg.get("model") or ""),
                "duration_ms": req_dur_ms,
                "tool_call_count": len(req_tools),
                "attribution": attribution,
                "usage_source": norm.usage_source if norm else "missing",
                "u_ordinary": norm.u_ordinary if norm else None,
                "w_cache_write": norm.w_cache_write if norm else None,
                "r_cache_read": norm.r_cache_read if norm else None,
                "o_output": norm.o_output if norm else None,
                "reasoning": norm.reasoning_subset if norm else None,
                "fresh": norm.fresh if norm else None,
                "total": norm.total if norm else None,
            }
        )

    main_u = sum(int(r["u_ordinary"] or 0) for r in requests)
    main_w = sum(int(r["w_cache_write"] or 0) for r in requests)
    main_r = sum(int(r["r_cache_read"] or 0) for r in requests)
    main_o = sum(int(r["o_output"] or 0) for r in requests)
    main_reas = sum(int(r["reasoning"] or 0) for r in requests)
    main_fresh = main_u + main_w
    main_total = main_u + main_w + main_r + main_o

    header_norm = normalize_usage_record(
        info.get("tokens") if isinstance(info.get("tokens"), dict) else None,
        schema="opencode",
        usage_source="opencode_session_header",
    )
    all_in_total = header_norm.total if header_norm else main_total
    all_in_fresh = header_norm.fresh if header_norm else main_fresh
    aux_delta = (all_in_total - main_total) if header_norm else 0
    if aux_delta > 0 and header_norm is not None:
        requests.append(
            {
                "session_id": session_id,
                "request_id": f"{session_id}:aux:header_delta",
                "request_index": 0,
                "purpose": "auxiliary_title_or_host",
                "parent_id": session_id,
                "status": "completed",
                "finish": "reconciled",
                "model": "",
                "duration_ms": None,
                "tool_call_count": 0,
                "attribution": "host_overhead",
                "usage_source": "opencode_header_minus_messages",
                "u_ordinary": max(0, header_norm.u_ordinary - main_u),
                "w_cache_write": max(0, header_norm.w_cache_write - main_w),
                "r_cache_read": max(0, header_norm.r_cache_read - main_r),
                "o_output": max(0, header_norm.o_output - main_o),
                "reasoning": max(0, header_norm.reasoning_subset - main_reas),
                "fresh": max(0, header_norm.fresh - main_fresh),
                "total": aux_delta,
            }
        )

    elapsed_s: float | None = None
    if first_ts_ms is not None and last_ts_ms is not None and last_ts_ms >= first_ts_ms:
        elapsed_s = round((last_ts_ms - first_ts_ms) / 1000.0, 3)

    prompt_text = user_prompts[0] if user_prompts else ""
    attr_counts = dict(Counter(r["attribution"] for r in requests if r["purpose"] == "main_agent"))
    has_missing_receipt = any(r["status"] == "missing_receipt" for r in requests)
    has_edits = any(
        str(c["tool"]).lower() in ("edit", "write", "write_file", "edit_file", "patch")
        for c in calls
    )

    return {
        "session_id": session_id,
        "content_digest": content_digest,
        "source_file": redact_path(path),
        "title": title,
        "prompt_sha256": sha256_text(prompt_text.strip()) if prompt_text else "",
        "prompt_len": len(prompt_text),
        "model_requests": req_index,
        "tool_calls_count": len(calls),
        "mcp_calls_count": sum(1 for c in calls if "ontograph" in str(c["tool"]).lower()),
        "native_reads_count": sum(
            1 for c in calls if str(c["tool"]).lower() in ("read", "read_file")
        ),
        "forced_calls_count": sum(1 for c in calls if c["force"]),
        "tool_response_bytes": sum(int(c["bytes"]) for c in calls),
        "elapsed_s": elapsed_s,
        "main_agent": {
            "u_ordinary": main_u,
            "w_cache_write": main_w,
            "r_cache_read": main_r,
            "o_output": main_o,
            "reasoning": main_reas,
            "fresh": main_fresh,
            "total": main_total,
        },
        "all_in": {
            "u_ordinary": header_norm.u_ordinary if header_norm else main_u,
            "w_cache_write": header_norm.w_cache_write if header_norm else main_w,
            "r_cache_read": header_norm.r_cache_read if header_norm else main_r,
            "o_output": header_norm.o_output if header_norm else main_o,
            "reasoning": header_norm.reasoning_subset if header_norm else main_reas,
            "fresh": all_in_fresh,
            "total": all_in_total,
        },
        "aux_header_delta_tokens": aux_delta,
        "attribution_counts": attr_counts,
        "first_sufficient_request": (first_sufficient_request if fact_checks else "unknown"),
        "cost_unresolved": has_missing_receipt or req_index == 0,
        "read_only_clean": not has_edits,
        "requests": requests,
        "calls": [
            {k: v for k, v in c.items() if k not in ("input", "output_preview")} for c in calls
        ],
    }


def ingest_export_paths(
    paths: list[Path],
    *,
    fact_specs: tuple[dict[str, Any], ...] = (),
) -> dict[str, Any]:
    """Ingest and deduplicate export JSONs by content digest and stable session ID."""
    seen_digests: set[str] = set()
    seen_sessions: set[str] = set()
    attempts: list[dict[str, Any]] = []
    all_requests: list[dict[str, Any]] = []
    all_calls: list[dict[str, Any]] = []
    duplicates_skipped: list[dict[str, str]] = []

    for p in sorted(paths):
        parsed = parse_opencode_export(p, fact_specs=fact_specs)
        dig = str(parsed["content_digest"])
        sid = str(parsed["session_id"])
        if dig in seen_digests or sid in seen_sessions:
            duplicates_skipped.append(
                {
                    "file": redact_path(p),
                    "session_id": sid,
                    "reason": "duplicate_digest" if dig in seen_digests else "duplicate_session_id",
                }
            )
            continue
        seen_digests.add(dig)
        seen_sessions.add(sid)
        all_requests.extend(parsed["requests"])
        all_calls.extend(parsed["calls"])
        summary_row = {k: v for k, v in parsed.items() if k not in ("requests", "calls")}
        attempts.append(summary_row)

    return {
        "parser_version": PARSER_VERSION,
        "attempts_count": len(attempts),
        "duplicates_skipped": duplicates_skipped,
        "attempts": attempts,
        "requests": all_requests,
        "calls": all_calls,
    }


# ---------------------------------------------------------------------------
# Section 5: Source-Verified Arm C Fixture Materializer & External Proxy
# ---------------------------------------------------------------------------


def build_verified_arm_c_payload(
    workspace: Path,
    fixture_id: str,
    *,
    expected_tree_sha256: str | None = None,
) -> dict[str, Any]:
    """Build and verify a verbatim source-only Arm C response from pinned workspace files.

    Raises ValueError if any path escapes workspace, file is missing, line interval is invalid,
    expected tree fingerprint mismatches, or rendered output exceeds the declared max_bytes.
    """
    if fixture_id not in ARM_C_FIXTURE_SPECS:
        raise ValueError(f"Unknown Arm C fixture_id: {fixture_id}")
    spec = ARM_C_FIXTURE_SPECS[fixture_id]
    ws_real = workspace.resolve()
    if not ws_real.is_dir():
        raise ValueError(f"Authorized workspace root missing: {ws_real}")

    if expected_tree_sha256 is not None:
        cur_fp = fingerprint_source_tree(ws_real)
        if cur_fp["tree_sha256"] != expected_tree_sha256:
            raise ValueError(
                f"Workspace source tree fingerprint mismatch for {fixture_id}: "
                f"expected={expected_tree_sha256[:12]} actual={cur_fp['tree_sha256'][:12]}"
            )

    ext_lang = {".py": "python", ".go": "go", ".tsx": "tsx", ".ts": "ts", ".java": "java"}
    blocks: list[str] = [str(spec["header"])]
    span_records: list[dict[str, Any]] = []

    for rel_path, ls, le, sym_label in spec["spans"]:
        fp = (ws_real / rel_path).resolve()
        try:
            fp.relative_to(ws_real)
        except ValueError as exc:
            raise ValueError(f"Span path escapes workspace root: {rel_path}") from exc
        if not fp.is_file():
            raise ValueError(f"Required source file missing for {fixture_id}: {rel_path}")
        raw_text = fp.read_text(encoding="utf-8")
        lines = raw_text.splitlines()
        if ls < 1 or le < ls or le > len(lines):
            raise ValueError(
                f"Invalid line interval {rel_path}:{ls}-{le} (file has {len(lines)} lines)"
            )
        sliced = lines[ls - 1 : le]
        width = len(str(le))
        numbered = "\n".join(f"{ls + i:>{width}}| {ln}" for i, ln in enumerate(sliced))
        lang = ext_lang.get(fp.suffix.lower(), "")
        blocks.append(f"\n## {rel_path}:{ls}-{le} {sym_label} [excerpt]")
        blocks.append(f"```{lang}\n{numbered}\n```")
        span_records.append(
            {
                "path": rel_path,
                "symbol": sym_label,
                "line_start": ls,
                "line_end": le,
                "file_sha256": sha256_file(fp),
                "excerpt_sha256": sha256_text("\n".join(sliced)),
                "line_count": len(sliced),
            }
        )

    rendered = "\n".join(blocks).strip() + "\n"
    sizing = measure_payload_sizing(rendered)
    max_b = int(spec["max_bytes"])
    if sizing["utf8_bytes"] > max_b:
        raise ValueError(
            f"Arm C fixture {fixture_id} rendered {sizing['utf8_bytes']} B > cap {max_b} B"
        )
    return {
        "fixture_id": fixture_id,
        "task_id": spec["task_id"],
        "condition": spec["condition"],
        "max_bytes": max_b,
        "rendered_markdown": rendered,
        "rendered_sha256": sha256_text(rendered),
        "sizing": sizing,
        "spans": span_records,
    }


def grade_text_against_facts(
    text: str,
    facts: tuple[dict[str, Any], ...],
) -> dict[str, Any]:
    """Deterministic offline fact-marker coverage grader (checks source facts only)."""
    results: list[dict[str, Any]] = []
    covered_count = 0
    checkable = [f for f in facts if f.get("evidence_markers")]
    for f in checkable:
        markers = list(f["evidence_markers"])
        matched = [m for m in markers if m in text]
        ok = len(matched) == len(markers)
        if ok:
            covered_count += 1
        results.append(
            {
                "fact_id": f["fact_id"],
                "covered": ok,
                "matched_markers": matched,
                "missing_markers": [m for m in markers if m not in text],
            }
        )
    return {
        "total_checkable_facts": len(checkable),
        "covered_facts": covered_count,
        "all_covered": covered_count == len(checkable) and len(checkable) > 0,
        "per_fact": results,
    }


# Standalone external stdio MCP proxy for Arm C (NEVER placed in src/ontograph/ or wheel).
ARM_C_PROXY_SCRIPT = "#!/usr/bin/env python3\n" + textwrap.dedent(
    r'''
    """External test-only Arm C MCP stdio proxy (strictly outside OntoGraph package/wheel).

    Wraps the unchanged baseline OntoGraph MCP server. Intercepts ONLY the first valid
    `locate_bug` tool call on the pinned authorized workspace and returns the pre-verified
    verbatim source fixture after re-verifying file SHA-256 digests on disk. Every other
    request (`initialize`, `tools/list`, follow-up `locate_bug`, `inspect_symbol`,
    `expand_context`, notifications) passes transparently to the real baseline server.
    """

    from __future__ import annotations

    import hashlib
    import json
    import os
    import subprocess
    import sys
    import threading
    from pathlib import Path
    from typing import Any


    def _sha256_file(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()


    def _verify_fixture(meta_path: Path, workspace: Path) -> tuple[bool, str]:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        ws_real = workspace.resolve()
        expected_ws = Path(meta["authorized_workspace"]).resolve()
        if ws_real != expected_ws:
            return False, f"Arm C root mismatch: {ws_real} != {expected_ws}"
        for sp in meta.get("spans", []):
            fp = (ws_real / sp["path"]).resolve()
            try:
                fp.relative_to(ws_real)
            except ValueError:
                return False, f"Arm C span escaped root: {sp['path']}"
            if not fp.is_file():
                return False, f"Arm C file missing: {sp['path']}"
            if _sha256_file(fp) != sp["file_sha256"]:
                return False, f"Arm C source modified on disk (stale): {sp['path']}"
        return True, str(meta["rendered_markdown"])


    def main() -> int:
        if len(sys.argv) < 4:
            sys.stderr.write("Usage: arm_c_mcp_proxy.py <fixture_json> <workspace> -- <cmd...>\n")
            return 2
        fixture_json = Path(sys.argv[1])
        workspace = Path(sys.argv[2])
        sep_idx = sys.argv.index("--")
        child_cmd = sys.argv[sep_idx + 1 :]
        proc = subprocess.Popen(
            child_cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=sys.stderr,
            env=os.environ.copy(),
        )
        assert proc.stdin is not None and proc.stdout is not None
        out_lock = threading.Lock()
        intercepted = False
        is_mcp_v2 = False

        def _pump_child() -> None:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                with out_lock:
                    sys.stdout.buffer.write(raw_line)
                    sys.stdout.buffer.flush()

        pump = threading.Thread(target=_pump_child, daemon=True)
        pump.start()

        for raw_line in sys.stdin.buffer:
            handled = False
            try:
                msg = json.loads(raw_line.decode("utf-8"))
            except Exception:
                msg = None
            if isinstance(msg, dict) and msg.get("method") == "server/discover":
                is_mcp_v2 = True
            if (
                not intercepted
                and isinstance(msg, dict)
                and msg.get("method") == "tools/call"
                and isinstance(msg.get("params"), dict)
                and msg["params"].get("name") == "locate_bug"
                and "id" in msg
            ):
                intercepted = True
                ok, payload = _verify_fixture(fixture_json, workspace)
                result_obj: dict[str, Any] = {
                    "content": [{"type": "text", "text": payload}],
                    "isError": not ok,
                }
                if is_mcp_v2:
                    result_obj["resultType"] = "complete"
                resp: dict[str, Any] = {
                    "jsonrpc": "2.0",
                    "id": msg["id"],
                    "result": result_obj,
                }
                wire = (json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8")
                with out_lock:
                    sys.stdout.buffer.write(wire)
                    sys.stdout.buffer.flush()
                handled = True
            if not handled:
                proc.stdin.write(raw_line)
                proc.stdin.flush()

        try:
            proc.stdin.close()
        except Exception:
            pass
        rc = proc.wait()
        pump.join(timeout=2.0)
        return int(rc)


    if __name__ == "__main__":
        raise SystemExit(main())
    '''
)


# ---------------------------------------------------------------------------
# Engine Loader Helper (Baseline vs Patched)
# ---------------------------------------------------------------------------


def _run_with_engine_subprocess(
    engine: Literal["baseline", "patched"],
    baseline_dir: Path,
    script_body: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Run an isolated Python snippet against either baseline or patched `src/` cleanly."""
    src_path = (baseline_dir / "src") if engine == "baseline" else (REPO_ROOT / "src")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(src_path)
    py_exe = str(REPO_ROOT / ".venv" / "bin" / "python")
    if not Path(py_exe).exists():
        py_exe = sys.executable
    proc = subprocess.run(
        [py_exe, "-c", script_body],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Engine subprocess ({engine}) failed rc={proc.returncode}:\n"
            f"STDOUT: {proc.stdout[-800:]}\nSTDERR: {proc.stderr[-800:]}"
        )
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    for ln in reversed(lines):
        if ln.startswith("{"):
            return dict(json.loads(ln))
    raise RuntimeError(f"No JSON output from engine ({engine}): {proc.stdout[-400:]}")


# ---------------------------------------------------------------------------
# Subcommand 1: preflight
# ---------------------------------------------------------------------------


def _git_cmd(args: list[str], cwd: Path = REPO_ROOT) -> str:
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)
    return r.stdout.strip()


def cmd_preflight(args: argparse.Namespace) -> int:
    out_dir = ensure_private_dir(Path(args.out_dir))
    manifest_path = out_dir / "manifest.json"
    if manifest_path.exists():
        existing = json.loads(manifest_path.read_text(encoding="utf-8"))
        if existing.get("run_id") != args.run_id:
            raise SystemExit(
                f"Conflicting run_id in {manifest_path}: "
                f"existing={existing.get('run_id')!r} requested={args.run_id!r}"
            )

    baseline_dir = Path(args.baseline_dir)
    if not (baseline_dir / "src" / "ontograph").is_dir():
        raise SystemExit(f"Baseline source missing at {baseline_dir / 'src' / 'ontograph'}")

    # Git state & dirty/untracked fingerprints (without touching working tree).
    head_sha = _git_cmd(["rev-parse", "HEAD"])
    branch = _git_cmd(["branch", "--show-current"])
    upstream = _git_cmd(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"])
    ahead_behind = (
        _git_cmd(["rev-list", "--left-right", "--count", f"{upstream}...HEAD"]) if upstream else ""
    )
    status_lines = [ln for ln in _git_cmd(["status", "--porcelain=v1"]).splitlines() if ln.strip()]
    dirty_files: dict[str, str] = {}
    for ln in status_lines:
        rel = ln[3:].strip()
        fp = REPO_ROOT / rel
        if fp.is_file():
            dirty_files[rel] = sha256_file(fp)

    # Frozen vs bundled GNN comparison.
    frozen_gnn_dir = REPO_ROOT / "artifacts" / "models" / "compact_typed_s42_full_v1"
    bundled_gnn_dir = (
        REPO_ROOT / "src" / "ontograph" / "data" / "models" / "compact_typed_s42_full_v1"
    )
    frozen_digests = (
        {p.name: sha256_file(p) for p in sorted(frozen_gnn_dir.iterdir()) if p.is_file()}
        if frozen_gnn_dir.is_dir()
        else {}
    )
    bundled_digests = (
        {p.name: sha256_file(p) for p in sorted(bundled_gnn_dir.iterdir()) if p.is_file()}
        if bundled_gnn_dir.is_dir()
        else {}
    )
    gnn_diffs: dict[str, str] = {}
    for fn in sorted(set(frozen_digests) | set(bundled_digests)):
        if fn not in bundled_digests:
            gnn_diffs[fn] = "packaging_only_excluded_from_wheel"
        elif fn not in frozen_digests:
            gnn_diffs[fn] = "bundled_only_extra_file"
        elif frozen_digests[fn] != bundled_digests[fn]:
            gnn_diffs[fn] = "sha256_mismatch"

    # Baseline wheel & executable.
    wheels = (
        sorted((baseline_dir / "dist").glob("*.whl")) if (baseline_dir / "dist").is_dir() else []
    )
    wheel_info = (
        {
            "filename": wheels[0].name,
            "size_bytes": wheels[0].stat().st_size,
            "sha256": sha256_file(wheels[0]),
        }
        if wheels
        else None
    )

    # Inspect contracts & compact tools/list envelope via baseline subprocess.
    contract_probe = _run_with_engine_subprocess(
        "baseline",
        baseline_dir,
        textwrap.dedent(
            """\
            import asyncio, hashlib, json, sys
            from pathlib import Path
            import ontograph
            from ontograph.graph.ontology import ONTOLOGY_SCHEMA_HASH
            from ontograph.retrieval.features import FEATURE_SCHEMA_DIGEST, FEATURE_SCHEMA_V1
            from ontograph.mcp.config import MCPServerConfig
            from ontograph.mcp.server import build_mcp_server
            from mcp.client import Client
            payload = json.loads(sys.stdin.read())
            ws = Path(payload["workspace"])
            cfg = MCPServerConfig(
                workspace=ws,
                tool_profile="compact",
                wire_format="markdown",
                auto_index=False,
            )
            srv, st = build_mcp_server(cfg)
            async def probe():
                async with Client(srv) as client:
                    tl = await client.list_tools()
                    dumped = [t.model_dump(mode="json", exclude_none=True) for t in tl.tools]
                    raw = json.dumps(dumped, sort_keys=True, separators=(",", ":"))
                    raw_b = raw.encode("utf-8")
                    return [t.name for t in tl.tools], len(raw_b), hashlib.sha256(raw_b).hexdigest()
            names, tbytes, tsha = asyncio.run(probe())
            st.close()
            print(json.dumps({
                "ontograph_file": ontograph.__file__,
                "version": ontograph.__version__,
                "feature_schema_count": len(FEATURE_SCHEMA_V1),
                "feature_schema_order": [getattr(s, "name", str(s)) for s in FEATURE_SCHEMA_V1],
                "feature_schema_digest": FEATURE_SCHEMA_DIGEST,
                "ontology_schema_hash": ONTOLOGY_SCHEMA_HASH,
                "compact_tools": names,
                "tools_list_bytes": tbytes,
                "tools_list_sha256": tsha,
            }))
            """
        ),
        {"workspace": str(REPO_ROOT)},
    )

    # Check global OpenCode config cleanliness.
    global_oc = Path.home() / ".config" / "opencode" / "opencode.json"
    global_oc_clean = True
    if global_oc.exists():
        txt = global_oc.read_text(encoding="utf-8", errors="ignore")
        if "ontograph" in txt.lower():
            global_oc_clean = False

    oc_ver = subprocess.run(
        ["opencode", "--version"], capture_output=True, text=True, check=False
    ).stdout.strip()
    global_og = shutil.which("ontograph") or ""

    # Fingerprint available target snapshots.
    snap_candidates = {
        "mealie": Path(args.mealie_snapshot),
        "memos": Path(args.memos_snapshot),
        "drizzle": REPO_ROOT / "Testing" / "drizzle-orm",
    }
    snapshots: dict[str, Any] = {}
    for label, spath in snap_candidates.items():
        if spath.is_dir():
            fp = fingerprint_source_tree(spath)
            snapshots[label] = {
                "path_redacted": redact_path(spath),
                "commit": _git_cmd(["rev-parse", "HEAD"], cwd=spath)
                if (spath / ".git").exists()
                else "no_git",
                "has_git_remotes": bool(_git_cmd(["remote"], cwd=spath))
                if (spath / ".git").exists()
                else False,
                "ancestor_instruction_files": check_ancestor_instruction_files(spath),
                **fp,
            }

    manifest = {
        "manifest_version": "ontograph-v3-preflight-1",
        "run_id": args.run_id,
        "created_utc": datetime.now(UTC).isoformat(),
        "parser_version": PARSER_VERSION,
        "git": {
            "repo_redacted": redact_path(REPO_ROOT),
            "branch": branch,
            "head_sha": head_sha,
            "upstream": upstream or None,
            "ahead_behind": ahead_behind or None,
            "dirty_or_untracked_count": len(dirty_files),
            "dirty_fingerprints": dirty_files,
        },
        "baseline": {
            "dir_redacted": redact_path(baseline_dir),
            "executable_redacted": redact_path(baseline_dir / "bin" / "ontograph-baseline"),
            "wheel": wheel_info,
            "source_loaded": redact_path(contract_probe["ontograph_file"]),
            "version": contract_probe["version"],
        },
        "environment": {
            "global_ontograph_redacted": redact_path(global_og) if global_og else None,
            "opencode_version": oc_ver or "unavailable",
            "global_opencode_clean": global_oc_clean,
            "output_dir_mode_octal": oct(out_dir.stat().st_mode & 0o777),
        },
        "frozen_contracts": {
            "feature_schema_count": contract_probe["feature_schema_count"],
            "feature_schema_order": contract_probe["feature_schema_order"],
            "feature_schema_digest": contract_probe["feature_schema_digest"],
            "ontology_schema_hash": contract_probe["ontology_schema_hash"],
            "bundled_gnn_sha256": bundled_digests,
            "frozen_vs_bundled_diffs": gnn_diffs,
            "compact_tools": contract_probe["compact_tools"],
            "tools_list_bytes": contract_probe["tools_list_bytes"],
            "tools_list_sha256": contract_probe["tools_list_sha256"],
        },
        "snapshots": snapshots,
        "prompts": {
            "mealie_sha256": sha256_text(MEALIE_SYMPTOM_PROMPT),
            "memos_sha256": sha256_text(MEMOS_SYMPTOM_PROMPT),
            "guidance_a_sha256": sha256_text(PILOT_GUIDANCE_A),
            "guidance_bc_sha256": sha256_text(PILOT_GUIDANCE_BC),
        },
    }
    atomic_write_json(manifest_path, manifest)
    print(
        json.dumps({"status": "OK", "manifest": redact_path(manifest_path), "run_id": args.run_id})
    )
    return 0


# ---------------------------------------------------------------------------
# Subcommand 2: ingest
# ---------------------------------------------------------------------------


def cmd_ingest(args: argparse.Namespace) -> int:
    in_path = Path(args.input)
    out_dir = ensure_private_dir(Path(args.out_dir))
    files = [in_path] if in_path.is_file() else sorted(in_path.rglob("*.json"))
    if not files:
        raise SystemExit(f"No JSON export files found under {in_path}")

    fact_specs: tuple[dict[str, Any], ...] = ()
    if args.task == "mealie":
        fact_specs = MEALIE_PRIVATE_FACTS
    elif args.task == "memos":
        fact_specs = MEMOS_PRIVATE_FACTS

    ing = ingest_export_paths(files, fact_specs=fact_specs)
    atomic_write_jsonl(out_dir / "requests.jsonl", ing["requests"])
    atomic_write_jsonl(out_dir / "calls.jsonl", ing["calls"])
    summary = {
        "parser_version": ing["parser_version"],
        "input_redacted": redact_path(in_path),
        "attempts_count": ing["attempts_count"],
        "duplicates_skipped": ing["duplicates_skipped"],
        "totals": {
            "main_agent_total_tokens": sum(a["main_agent"]["total"] for a in ing["attempts"]),
            "all_in_total_tokens": sum(a["all_in"]["total"] for a in ing["attempts"]),
            "main_agent_fresh_tokens": sum(a["main_agent"]["fresh"] for a in ing["attempts"]),
            "all_in_fresh_tokens": sum(a["all_in"]["fresh"] for a in ing["attempts"]),
            "model_requests": sum(a["model_requests"] for a in ing["attempts"]),
            "tool_calls": sum(a["tool_calls_count"] for a in ing["attempts"]),
            "mcp_calls": sum(a["mcp_calls_count"] for a in ing["attempts"]),
            "native_reads": sum(a["native_reads_count"] for a in ing["attempts"]),
            "forced_calls": sum(a["forced_calls_count"] for a in ing["attempts"]),
            "tool_response_bytes": sum(a["tool_response_bytes"] for a in ing["attempts"]),
        },
        "attempts": ing["attempts"],
    }
    atomic_write_json(out_dir / "ingest_summary.json", summary)
    print(json.dumps({"status": "OK", "out_dir": redact_path(out_dir), **summary["totals"]}))
    return 0


# ---------------------------------------------------------------------------
# Subcommand 3: replay
# ---------------------------------------------------------------------------

_REPLAY_WORKER_SCRIPT = textwrap.dedent(
    """\
    import json, sys, time
    from pathlib import Path
    from ontograph.mcp.config import MCPServerConfig
    from ontograph.mcp.lifecycle import MCPAppState
    from ontograph.mcp.handlers import handle_locate_bug
    from ontograph.mcp.schemas import LocateBugArgs
    from ontograph.inputs.contracts import DiagnosticInput

    p = json.loads(sys.stdin.read())
    ws = Path(p["workspace"])
    cache_dir = Path(p["cache_dir"]) if p.get("cache_dir") else None
    mode = p.get("mode", "auto")
    query = p["query"]
    facts = p.get("facts", [])

    cfg = MCPServerConfig(
        workspace=ws,
        cache_dir=cache_dir,
        tool_profile="compact",
        wire_format="markdown",
        auto_index=False,
        default_bug_mode=mode,
    )
    st = MCPAppState(cfg)
    try:
        snap, _status = st.open_snapshot(check_live=False)
        try:
            # Stage 1 & 2: extraction & graph edges
            indexed_files = {
                str(r[0]): int(r[1])
                for r in snap.conn.execute("SELECT path, file_id FROM files").fetchall()
            }
            sym_rows = snap.conn.execute(
                "SELECT file_path, qualname, short_name, line_start, line_end "
                "FROM nodes WHERE file_path IS NOT NULL"
            ).fetchall()
            syms_by_file = {}
            for fp, qn, sn, ls, le in sym_rows:
                syms_by_file.setdefault(str(fp), []).append((str(qn), str(sn), int(ls), int(le)))
            edge_count = (
                len(snap.graph.out_targets)
                if snap.graph is not None and hasattr(snap.graph, "out_targets")
                else 0
            )
        finally:
            snap.close()

        # Stage 3-5: direct engine locate_input to capture pre-GNN (c1_rank) and post-GNN (rank)
        eng = st.get_bug_engine()
        t0 = time.perf_counter()
        loc = eng.locate_input(
            st.authorizer.root,
            DiagnosticInput(query=query, limit=30),
            mode=mode,
            cache_dir=st.cache_dir,
        )
        engine_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        cand_map = {
            c.path: {
                "post_rank": int(c.rank),
                "pre_c1_rank": int(c.c1_rank),
                "score": round(float(c.score), 5),
                "base_score": round(float(c.base_score), 5),
                "channels": list(c.channels),
                "in_projected_graph": bool(c.in_projected_graph),
            }
            for c in loc.candidates
        }

        # Stage 6-9: full MCP handle_locate_bug to capture rendered Markdown!
        t1 = time.perf_counter()
        res = handle_locate_bug(st, LocateBugArgs(query=query, mode=mode))
        mcp_ms = round((time.perf_counter() - t1) * 1000.0, 2)
        rendered = str(res.content[0].text) if res.content else ""
        structured_dup = bool(res.structured_content is not None and bool(res.content))

        fact_traces = []
        for f in facts:
            fid = f["fact_id"]
            req_paths = list(f.get("required_paths", []))
            markers = list(f.get("evidence_markers", []))
            in_index = all(rp in indexed_files for rp in req_paths)
            in_pool = all(rp in cand_map for rp in req_paths)
            pre_ranks = {rp: cand_map[rp]["pre_c1_rank"] for rp in req_paths if rp in cand_map}
            post_ranks = {rp: cand_map[rp]["post_rank"] for rp in req_paths if rp in cand_map}
            in_top10_pre = all(pre_ranks.get(rp, 999) <= 10 for rp in req_paths)
            in_top10_post = all(post_ranks.get(rp, 999) <= 10 for rp in req_paths)
            in_rendered_path = all(rp in rendered for rp in req_paths)
            markers_present = [m for m in markers if m in rendered]
            in_markdown_body = bool(markers) and len(markers_present) == len(markers)

            if not in_index:
                first_fail = "extraction"
                reason = "file_not_indexed"
            elif not in_pool:
                first_fail = "channels"
                reason = "absent_from_top30_candidate_pool"
            elif not in_top10_pre:
                first_fail = "fusion_pre_gnn"
                reason = f"pre_gnn_rank_outside_top10:{pre_ranks}"
            elif not in_top10_post:
                first_fail = "post_gnn"
                reason = f"demoted_by_gnn_outside_top10:{post_ranks}"
            elif not in_rendered_path:
                first_fail = "span_selection"
                reason = "not_included_in_selected_files"
            elif markers and not in_markdown_body:
                first_fail = "markdown"
                reason = f"missing_source_markers:{[m for m in markers if m not in rendered]}"
            else:
                first_fail = "none"
                reason = "delivered"

            fact_traces.append({
                "fact_id": fid,
                "required_paths": req_paths,
                "in_index": in_index,
                "in_pool": in_pool,
                "pre_gnn_ranks": pre_ranks,
                "post_gnn_ranks": post_ranks,
                "in_rendered_path": in_rendered_path,
                "in_markdown_body": in_markdown_body,
                "first_failing_stage": first_fail,
                "first_failure_reason": reason,
            })

        print(json.dumps({
            "actual_ranker": loc.ranking.actual_ranker,
            "retrieval_status": loc.retrieval_status,
            "total_pool_size": int(loc.total_pool_size),
            "engine_ms": engine_ms,
            "mcp_ms": mcp_ms,
            "rendered_bytes": len(rendered.encode("utf-8")),
            "structured_duplication": structured_dup,
            "top10_post": [
                {
                    "rank": int(c.rank),
                    "c1_rank": int(c.c1_rank),
                    "path": c.path,
                    "score": round(float(c.score), 4),
                }
                for c in loc.candidates[:10]
            ],
            "fact_traces": fact_traces,
            "rendered_headers": [ln for ln in rendered.splitlines() if ln.startswith("#")],
        }))
    finally:
        st.close()
    """
)


def cmd_replay(args: argparse.Namespace) -> int:
    out_dir = ensure_private_dir(Path(args.out_dir))
    ws = Path(args.workspace).resolve()
    if not ws.is_dir():
        raise SystemExit(f"Workspace does not exist: {ws}")
    facts: tuple[dict[str, Any], ...] = ()
    default_q = ""
    if args.task == "mealie":
        facts = MEALIE_PRIVATE_FACTS
        default_q = MEALIE_SYMPTOM_PROMPT
    elif args.task == "memos":
        facts = MEMOS_PRIVATE_FACTS
        default_q = MEMOS_SYMPTOM_PROMPT

    queries: list[dict[str, str]] = []
    if args.query:
        queries.append({"case_label": args.label or "explicit_query", "query": args.query})
    elif args.from_export:
        exp_path = Path(args.from_export)
        files = [exp_path] if exp_path.is_file() else sorted(exp_path.rglob("*.json"))
        for f in files:
            d = json.loads(f.read_text(encoding="utf-8"))
            for m in d.get("messages", []):
                for c in m.get("content", []):
                    if c.get("type") == "tool" and "locate_bug" in str(c.get("name", "")):
                        q = str(c.get("state", {}).get("input", {}).get("query", "")).strip()
                        if q:
                            queries.append({"case_label": f"recorded:{f.stem}", "query": q})
                            break
                else:
                    continue
                break
    else:
        queries.append({"case_label": f"reconstructed_symptom:{args.task}", "query": default_q})

    evidence_rows: list[dict[str, Any]] = []
    for qitem in queries:
        res = _run_with_engine_subprocess(
            args.engine,
            Path(args.baseline_dir),
            _REPLAY_WORKER_SCRIPT,
            {
                "workspace": str(ws),
                "cache_dir": args.cache_dir,
                "mode": args.mode,
                "query": qitem["query"],
                "facts": [f for f in facts if f.get("evidence_markers")],
            },
        )
        row = {
            "case_label": qitem["case_label"],
            "engine": args.engine,
            "mode": args.mode,
            "query_sha256": sha256_text(qitem["query"]),
            "workspace_redacted": redact_path(ws),
            **res,
        }
        evidence_rows.append(row)

    atomic_write_jsonl(out_dir / "evidence.jsonl", evidence_rows)
    print(
        json.dumps(
            {
                "status": "OK",
                "cases_replayed": len(evidence_rows),
                "evidence_jsonl": redact_path(out_dir / "evidence.jsonl"),
                "first_case_delivered_facts": sum(
                    1
                    for ft in (evidence_rows[0]["fact_traces"] if evidence_rows else [])
                    if ft["first_failing_stage"] == "none"
                ),
            }
        )
    )
    return 0


# ---------------------------------------------------------------------------
# Subcommand 4: prepare-pilot & validate-export
# ---------------------------------------------------------------------------


def _copy_clean_source_snapshot(src: Path, dst: Path) -> None:
    """Copy source-only snapshot, stripping .git, remotes, old MCP/OpenCode configs, and caches."""
    if dst.exists():
        shutil.rmtree(dst)
    skip_dirs = {
        ".git",
        ".opencode",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
    }
    skip_files = {"opencode.json", "AGENTS.md", "CLAUDE.md", ".mcp.json"}

    def _ignore(cur_dir: str, names: list[str]) -> set[str]:
        ignored: set[str] = set()
        for n in names:
            p = Path(cur_dir) / n
            if n in skip_dirs and p.is_dir() or n in skip_files and Path(cur_dir) == src:
                ignored.add(n)
            elif p.is_symlink() and not p.exists():
                # Skip dangling symlinks safely.
                ignored.add(n)
        return ignored

    shutil.copytree(src, dst, ignore=_ignore, symlinks=True)


def _write_opencode_config_for_arm(
    workspace: Path,
    *,
    arm: str,
    baseline_exe: Path,
    cache_dir: Path | None,
    arm_c_proxy: Path | None = None,
    arm_c_fixture_json: Path | None = None,
) -> None:
    """Write strictly isolated OpenCode config, plugin, and matched AGENTS.md for one arm."""
    if arm == "A":
        atomic_write_text(workspace / "AGENTS.md", PILOT_GUIDANCE_A + "\n")
        return

    assert cache_dir is not None
    atomic_write_text(workspace / "AGENTS.md", PILOT_GUIDANCE_BC + "\n")

    serve_cmd = [
        str(baseline_exe),
        "serve",
        "--workspace",
        str(workspace),
        "--cache-dir",
        str(cache_dir),
        "--transport",
        "stdio",
        "--bug-mode",
        "auto",
        "--budget",
        "balanced",
        "--output-mode",
        "text",
        "--wire-format",
        "markdown",
        "--tool-profile",
        "compact",
    ]
    if arm == "C":
        assert arm_c_proxy is not None and arm_c_fixture_json is not None
        py_exe = str(REPO_ROOT / ".venv" / "bin" / "python")
        if not Path(py_exe).exists():
            py_exe = sys.executable
        mcp_cmd = [
            py_exe,
            str(arm_c_proxy),
            str(arm_c_fixture_json),
            str(workspace),
            "--",
            *serve_cmd,
        ]
    else:
        mcp_cmd = serve_cmd

    oc_cfg = {
        "$schema": "https://opencode.ai/config.json",
        "mcp": {
            "servers": {
                "ontograph": {
                    "type": "local",
                    "command": mcp_cmd,
                    "codemode": False,
                }
            }
        },
    }
    atomic_write_json(workspace / "opencode.json", oc_cfg)

    # Generate real baseline OpenCode plugin pointing to baseline_exe (unchanged host path).
    plugin_res = _run_with_engine_subprocess(
        "baseline",
        baseline_exe.parent.parent,
        textwrap.dedent(
            """\
            import json, sys
            from ontograph.intelligence.adapters import render_opencode_plugin_js
            p = json.loads(sys.stdin.read())
            js = render_opencode_plugin_js(command=p["bin"])
            print(json.dumps({"js": js}))
            """
        ),
        {"bin": str(baseline_exe)},
    )
    plugin_path = workspace / ".opencode" / "plugins" / "ontograph.js"
    atomic_write_text(plugin_path, str(plugin_res["js"]))


def _verify_stdio_mcp_pair(ws_b: Path, ws_c: Path, task_id: str) -> dict[str, Any]:
    """Run disposable offline STDIO MCP checks on Arm B and Arm C workspaces."""
    from mcp.client import Client
    from mcp.client.stdio import StdioServerParameters

    async def _probe_ws(ws: Path, prompt: str, followup_sym: str) -> dict[str, Any]:
        cfg = json.loads((ws / "opencode.json").read_text(encoding="utf-8"))
        cmd = cfg["mcp"]["servers"]["ontograph"]["command"]
        params = StdioServerParameters(command=cmd[0], args=cmd[1:], cwd=str(ws))
        async with Client(params) as client:
            tl = await client.list_tools()
            tools_raw = json.dumps(
                [t.model_dump(mode="json", exclude_none=True) for t in tl.tools],
                sort_keys=True,
                separators=(",", ":"),
            )
            r1 = await client.call_tool("locate_bug", {"query": prompt})
            t1 = str(r1.content[0].text) if r1.content else ""
            r2 = await client.call_tool("inspect_symbol", {"symbol": followup_sym})
            t2 = str(r2.content[0].text) if r2.content else ""
            return {
                "tools": [t.name for t in tl.tools],
                "tools_list_bytes": len(tools_raw.encode("utf-8")),
                "tools_list_sha256": sha256_text(tools_raw),
                "first_locate_is_error": bool(r1.is_error),
                "first_locate_bytes": len(t1.encode("utf-8")),
                "first_locate_header": t1.splitlines()[0] if t1 else "",
                "followup_is_error": bool(r2.is_error),
                "followup_bytes": len(t2.encode("utf-8")),
                "followup_has_already_in_context": "Already in context" in t2,
                "first_locate_text": t1,
            }

    prompt = MEALIE_SYMPTOM_PROMPT if task_id == "mealie" else MEMOS_SYMPTOM_PROMPT
    sym = "BaseMixins.update" if task_id == "mealie" else "NewIdentityProvider"
    facts = MEALIE_PRIVATE_FACTS if task_id == "mealie" else MEMOS_PRIVATE_FACTS

    res_b = asyncio.run(_probe_ws(ws_b, prompt, sym))
    res_c = asyncio.run(_probe_ws(ws_c, prompt, sym))
    grade_b = grade_text_against_facts(res_b.pop("first_locate_text"), facts)
    grade_c = grade_text_against_facts(res_c.pop("first_locate_text"), facts)
    return {
        "task_id": task_id,
        "tools_list_identical_b_vs_c": res_b["tools_list_sha256"] == res_c["tools_list_sha256"],
        "arm_b": {**res_b, "first_response_fact_grade": grade_b},
        "arm_c": {**res_c, "first_response_fact_grade": grade_c},
    }


def cmd_prepare_pilot(args: argparse.Namespace) -> int:
    pilot_root = ensure_private_dir(Path(args.out_dir))
    ckpt_path = pilot_root / "checkpoint.json"
    if ckpt_path.exists() and not args.resume:
        existing = json.loads(ckpt_path.read_text(encoding="utf-8"))
        if existing.get("run_id") != args.run_id:
            raise SystemExit(
                f"Conflicting pilot run_id in {ckpt_path}: "
                f"existing={existing.get('run_id')!r} requested={args.run_id!r}"
            )
        print(
            json.dumps(
                {
                    "status": "ALREADY_PREPARED",
                    "checkpoint": redact_path(ckpt_path),
                    "run_id": args.run_id,
                }
            )
        )
        return 0

    baseline_dir = Path(args.baseline_dir).resolve()
    baseline_exe = baseline_dir / "bin" / "ontograph-baseline"
    if not baseline_exe.is_file():
        raise SystemExit(f"Immutable baseline CLI missing: {baseline_exe}")

    mealie_src = Path(args.mealie_snapshot).resolve()
    memos_src = Path(args.memos_snapshot).resolve()
    if not mealie_src.is_dir() or not memos_src.is_dir():
        raise SystemExit(f"Missing target snapshots: mealie={mealie_src} memos={memos_src}")

    # Verify Mealie snapshot is genuinely pre-fix (no concurrency fix or upstream regression test).
    if (
        mealie_src / "tests" / "integration_tests" / "test_recipe_organizer_concurrency.py"
    ).exists():
        raise SystemExit("Mealie snapshot contains post-fix concurrency test; refusing.")
    repo_recipes_txt = (mealie_src / "mealie" / "repos" / "repository_recipes.py").read_text(
        encoding="utf-8"
    )
    if "with_for_update" in repo_recipes_txt:
        raise SystemExit("Mealie snapshot already contains with_for_update fix; refusing.")

    # Verify zero ancestor AGENTS.md / opencode.json above pilot_root!
    ancestors = check_ancestor_instruction_files(pilot_root / "workspaces" / "probe")
    if ancestors:
        raise SystemExit(f"Ancestor instruction files detected above pilot_root: {ancestors}")

    ws_root = ensure_private_dir(pilot_root / "workspaces")
    cache_root = ensure_private_dir(pilot_root / "caches")
    arm_c_dir = ensure_private_dir(pilot_root / "arm_c")
    graders_dir = ensure_private_dir(pilot_root / "private_graders")
    exports_dir = ensure_private_dir(pilot_root / "exports")

    # Write external Arm C stdio proxy script (strictly outside OntoGraph package/wheel).
    proxy_path = arm_c_dir / "arm_c_mcp_proxy.py"
    atomic_write_text(proxy_path, ARM_C_PROXY_SCRIPT)
    os.chmod(proxy_path, 0o700)

    # Materialize clean source-only copies for Mealie & Memos across Arms A, B, C.
    arm_workspaces: dict[str, dict[str, str]] = {"mealie": {}, "memos": {}}
    source_fingerprints: dict[str, dict[str, Any]] = {}
    arm_c_fixture_summaries: dict[str, Any] = {}

    for task_id, src_dir in (("mealie", mealie_src), ("memos", memos_src)):
        for arm in ("A", "B", "C"):
            ws_dir = ws_root / f"{task_id}-arm-{arm.lower()}"
            _copy_clean_source_snapshot(src_dir, ws_dir)
            fp = fingerprint_source_tree(ws_dir)
            if task_id not in source_fingerprints:
                source_fingerprints[task_id] = fp
            elif source_fingerprints[task_id]["tree_sha256"] != fp["tree_sha256"]:
                raise RuntimeError(f"Source parity mismatch across arms for {task_id} arm {arm}")

            cdir = (
                ensure_private_dir(cache_root / f"{task_id}-arm-{arm.lower()}")
                if arm != "A"
                else None
            )
            fix_json_path: Path | None = None
            if arm == "C":
                primary_id = f"{task_id}_primary_4800"
                expanded_id = f"{task_id}_expanded_9800"
                neg_id = f"{task_id}_negative_omission"
                primary_payload = build_verified_arm_c_payload(
                    ws_dir, primary_id, expected_tree_sha256=fp["tree_sha256"]
                )
                expanded_payload = build_verified_arm_c_payload(
                    ws_dir, expanded_id, expected_tree_sha256=fp["tree_sha256"]
                )
                neg_payload = build_verified_arm_c_payload(
                    ws_dir, neg_id, expected_tree_sha256=fp["tree_sha256"]
                )
                # Verify negative omission fails fact grader!
                facts = MEALIE_PRIVATE_FACTS if task_id == "mealie" else MEMOS_PRIVATE_FACTS
                neg_grade = grade_text_against_facts(neg_payload["rendered_markdown"], facts)
                if neg_grade["all_covered"]:
                    raise RuntimeError(f"Negative fixture {neg_id} unexpectedly covered all facts!")
                pri_grade = grade_text_against_facts(primary_payload["rendered_markdown"], facts)
                exp_grade = grade_text_against_facts(expanded_payload["rendered_markdown"], facts)

                fix_json_path = arm_c_dir / f"{primary_id}.json"
                atomic_write_json(
                    fix_json_path,
                    {"authorized_workspace": str(ws_dir), **primary_payload},
                )
                atomic_write_json(
                    arm_c_dir / f"{expanded_id}.json",
                    {"authorized_workspace": str(ws_dir), **expanded_payload},
                )
                atomic_write_json(
                    arm_c_dir / f"{neg_id}.json",
                    {"authorized_workspace": str(ws_dir), **neg_payload},
                )
                arm_c_fixture_summaries[task_id] = {
                    "primary_4800": {
                        "bytes": primary_payload["sizing"]["utf8_bytes"],
                        "byte_est_tokens": primary_payload["sizing"]["byte_est_tokens"],
                        "ref_est_tokens": primary_payload["sizing"]["ref_est_tokens"],
                        "rendered_sha256": primary_payload["rendered_sha256"],
                        "fact_coverage": pri_grade,
                    },
                    "expanded_9800_non_primary": {
                        "bytes": expanded_payload["sizing"]["utf8_bytes"],
                        "byte_est_tokens": expanded_payload["sizing"]["byte_est_tokens"],
                        "ref_est_tokens": expanded_payload["sizing"]["ref_est_tokens"],
                        "rendered_sha256": expanded_payload["rendered_sha256"],
                        "fact_coverage": exp_grade,
                    },
                    "negative_omission": {
                        "bytes": neg_payload["sizing"]["utf8_bytes"],
                        "fact_coverage": neg_grade,
                    },
                }

            _write_opencode_config_for_arm(
                ws_dir,
                arm=arm,
                baseline_exe=baseline_exe,
                cache_dir=cdir,
                arm_c_proxy=proxy_path if arm == "C" else None,
                arm_c_fixture_json=fix_json_path,
            )

            # Pre-index Arm B and Arm C using immutable baseline CLI into isolated per-arm cache.
            if arm in ("B", "C") and cdir is not None:
                idx_r = subprocess.run(
                    [str(baseline_exe), "index", str(ws_dir), "--cache-dir", str(cdir)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if idx_r.returncode != 0:
                    raise RuntimeError(
                        f"Baseline index failed for {task_id}-{arm}: {idx_r.stderr[-400:]}"
                    )

            arm_workspaces[task_id][arm] = str(ws_dir)

    # Write private graders strictly outside all agent workspaces.
    atomic_write_json(
        graders_dir / "mealie_private_grader.json",
        {
            "task_id": "mealie",
            "prompt": MEALIE_SYMPTOM_PROMPT,
            "prompt_sha256": sha256_text(MEALIE_SYMPTOM_PROMPT),
            "source_tree_sha256": source_fingerprints["mealie"]["tree_sha256"],
            "facts": list(MEALIE_PRIVATE_FACTS),
            "disqualifying_contradictions": [
                "Claiming sparse PATCH skips child collection replacement",
                (
                    "Claiming SQLAlchemy/DB row-level lock already exists in pre-fix "
                    "RepositoryRecipes.update"
                ),
                "Citing SqlAlchemyBase.updated_at as the model update method",
            ],
        },
    )
    atomic_write_json(
        graders_dir / "memos_private_grader.json",
        {
            "task_id": "memos",
            "prompt": MEMOS_SYMPTOM_PROMPT,
            "prompt_sha256": sha256_text(MEMOS_SYMPTOM_PROMPT),
            "source_tree_sha256": source_fingerprints["memos"]["tree_sha256"],
            "facts": list(MEMOS_PRIVATE_FACTS),
            "disqualifying_contradictions": [
                "Claiming a failed web UI submission reaches CreateIdentityProvider on the backend",
                (
                    "Claiming NewIdentityProvider rejects empty scopes "
                    "(it only rejects empty ClientSecret)"
                ),
                (
                    "Claiming backend CreateIdentityProvider rejects empty clientSecret "
                    "or empty scopes"
                ),
            ],
        },
    )

    # Offline disposable STDIO MCP verification for B and C on both tasks.
    stdio_checks = {
        "mealie": _verify_stdio_mcp_pair(
            Path(arm_workspaces["mealie"]["B"]), Path(arm_workspaces["mealie"]["C"]), "mealie"
        ),
        "memos": _verify_stdio_mcp_pair(
            Path(arm_workspaces["memos"]["B"]), Path(arm_workspaces["memos"]["C"]), "memos"
        ),
    }

    # Build the 18 pre-registered trial cells.
    planned_trials: list[dict[str, Any]] = []
    for seq_idx, (block, pos, task_id, arm) in enumerate(PILOT_SCHEDULE_SPEC, start=1):
        trial_key = f"B{block}_P{pos}_{task_id}_{arm}"
        planned_trials.append(
            {
                "order": seq_idx,
                "trial_key": trial_key,
                "block": block,
                "position_in_block": pos,
                "task_id": task_id,
                "arm": arm,
                "workspace": arm_workspaces[task_id][arm],
                "workspace_redacted": redact_path(arm_workspaces[task_id][arm]),
                "prompt_sha256": sha256_text(
                    MEALIE_SYMPTOM_PROMPT if task_id == "mealie" else MEMOS_SYMPTOM_PROMPT
                ),
                "expected_export_path": str(exports_dir / f"{trial_key}.json"),
                "expected_export_redacted": redact_path(exports_dir / f"{trial_key}.json"),
                "status": "pending_manual_run",
            }
        )

    # Quota estimate from historical Mealie/Memos per-session averages (~208K tokens/session).
    quota_estimate = {
        "planned_sessions": 18,
        "historical_mean_tokens_per_session_est": 208_000,
        "estimated_total_tokens_18_sessions": 18 * 208_000,
        "estimated_block1_6_sessions": 6 * 208_000,
        "basis": "estimated_from_historical_memos_and_mealie_exports",
    }

    pilot_manifest = {
        "manifest_version": "ontograph-v3-pilot-1",
        "run_id": args.run_id,
        "created_utc": datetime.now(UTC).isoformat(),
        "baseline_executable_redacted": redact_path(baseline_exe),
        "source_fingerprints": source_fingerprints,
        "arm_c_fixtures": arm_c_fixture_summaries,
        "non_primary_conditions": ["mealie_expanded_9800", "memos_expanded_9800"],
        "stdio_offline_verification": stdio_checks,
        "quota_estimate": quota_estimate,
        "planned_trials": planned_trials,
    }
    atomic_write_json(pilot_root / "manifest.json", pilot_manifest)

    # Atomic machine-readable checkpoint (Section 5).
    checkpoint = {
        "checkpoint_version": 1,
        "run_id": args.run_id,
        "updated_utc": datetime.now(UTC).isoformat(),
        "status": "PILOT_READY",
        "baseline_head_sha": _git_cmd(["rev-parse", "HEAD"]),
        "baseline_dir_redacted": redact_path(baseline_dir),
        "fixture_ids": sorted(ARM_C_FIXTURE_SPECS.keys()),
        "tools_list_sha256": {
            "mealie_b": stdio_checks["mealie"]["arm_b"]["tools_list_sha256"],
            "mealie_c": stdio_checks["mealie"]["arm_c"]["tools_list_sha256"],
            "memos_b": stdio_checks["memos"]["arm_b"]["tools_list_sha256"],
            "memos_c": stdio_checks["memos"]["arm_c"]["tools_list_sha256"],
        },
        "prompt_hashes": {
            "mealie": sha256_text(MEALIE_SYMPTOM_PROMPT),
            "memos": sha256_text(MEMOS_SYMPTOM_PROMPT),
            "guidance_a": sha256_text(PILOT_GUIDANCE_A),
            "guidance_bc": sha256_text(PILOT_GUIDANCE_BC),
        },
        "stage_status": {
            "preflight": "done",
            "isolated_workspaces": "done",
            "baseline_indexes": "done",
            "arm_c_fixtures_verified": "done",
            "stdio_mcp_handshakes": "done",
            "manual_live_pilot_18": "pending",
            "blind_grading": "pending",
            "scorecard_decision": "pending",
        },
        "missing_artifacts": [t["expected_export_redacted"] for t in planned_trials],
        "next_command": (
            f".venv/bin/python scripts/eval_ontograph.py validate-export "
            f"--pilot-dir {pilot_root} --trial-key B1_P1_mealie_A "
            f"--export {exports_dir / 'B1_P1_mealie_A.json'}"
        ),
    }
    atomic_write_json(ckpt_path, checkpoint)

    # Generate concise manual pilot runbook inside pilot_root.
    sched_rows = "\n".join(
        f"| {t['order']:02d} | `{t['trial_key']}` | {t['task_id']} | Arm {t['arm']} | "
        f"`{t['workspace_redacted']}` | `{t['expected_export_redacted']}` |"
        for t in planned_trials
    )
    runbook = textwrap.dedent(
        f"""\
        # OntoGraph V3 Manual Screening Pilot Runbook (`{args.run_id}`)

        - **Status:** `PILOT READY` (18 sequential fresh sessions across 3 counterbalanced blocks)
        - **Model / Effort:** Identical model & effort across all 18 sessions (sequential only)
        - **Estimated Quota (historical):** ~208K tok/session (~3.74M/18, ~1.25M/Block 1)

        ## Exact Prompts (Copy Verbatim — Zero Edits)

        **Mealie Symptom Prompt (`sha256:{sha256_text(MEALIE_SYMPTOM_PROMPT)[:12]}`):**
        > {MEALIE_SYMPTOM_PROMPT}

        **Memos Symptom Prompt (`sha256:{sha256_text(MEMOS_SYMPTOM_PROMPT)[:12]}`):**
        > {MEMOS_SYMPTOM_PROMPT}

        ## Ordered 18-Session Counterbalanced Schedule

        | # | Trial Key | Task | Arm | Isolated Workspace | Export Save Path |
        |---:|---|---|---|---|---|
        {sched_rows}

        ## Instant Post-Session Validation (No Verdict Leakage)

        After saving each fresh session export JSON to its exact path above, run:

        ```bash
        .venv/bin/python scripts/eval_ontograph.py validate-export \\
          --pilot-dir {pilot_root} \\
          --trial-key <TRIAL_KEY> \\
          --export {exports_dir}/<TRIAL_KEY>.json
        ```

        ## Resume & Score After Pilot Completion

        ```bash
        .venv/bin/python scripts/eval_ontograph.py score \\
          --manifest {pilot_root}/manifest.json \\
          --exports-dir {exports_dir} \\
          --verdicts {pilot_root}/verdicts.jsonl \\
          --out-dir {pilot_root}/scored
        ```
        """
    )
    atomic_write_text(pilot_root / "PILOT_RUNBOOK.md", runbook)
    print(
        json.dumps(
            {
                "status": "PILOT_READY",
                "pilot_root": redact_path(pilot_root),
                "checkpoint": redact_path(ckpt_path),
                "planned_trials": len(planned_trials),
                "tools_list_parity": {
                    k: v["tools_list_identical_b_vs_c"] for k, v in stdio_checks.items()
                },
                "arm_c_bytes": {
                    k: {
                        "primary_4800": v["primary_4800"]["bytes"],
                        "expanded_9800": v["expanded_9800_non_primary"]["bytes"],
                    }
                    for k, v in arm_c_fixture_summaries.items()
                },
            }
        )
    )
    return 0


def cmd_validate_export(args: argparse.Namespace) -> int:
    """Validate one newly saved manual session export without revealing grader verdicts."""
    pilot_dir = Path(args.pilot_dir)
    manifest = json.loads((pilot_dir / "manifest.json").read_text(encoding="utf-8"))
    trials = {t["trial_key"]: t for t in manifest.get("planned_trials", [])}
    if args.trial_key not in trials:
        raise SystemExit(f"Unknown trial_key: {args.trial_key}")
    trial = trials[args.trial_key]
    exp_path = Path(args.export)
    if not exp_path.is_file():
        raise SystemExit(f"Export file not found: {exp_path}")

    parsed = parse_opencode_export(exp_path)
    issues: list[str] = []
    if parsed["cost_unresolved"]:
        issues.append("missing_or_empty_provider_usage")
    if parsed["prompt_sha256"] != trial["prompt_sha256"]:
        issues.append("prompt_sha256_mismatch")
    if not parsed["read_only_clean"]:
        issues.append("write_or_edit_tool_observed_in_readonly_trial")
    if trial["arm"] == "A" and parsed["mcp_calls_count"] > 0:
        issues.append("arm_a_contamination_ontograph_mcp_called")

    # Check for crossed/duplicate session ID against any other saved export in exports dir.
    exports_dir = exp_path.parent
    for other in sorted(exports_dir.glob("*.json")):
        if other.resolve() == exp_path.resolve():
            continue
        try:
            o_parsed = parse_opencode_export(other)
            if o_parsed["session_id"] == parsed["session_id"]:
                issues.append(f"duplicate_session_id_with:{other.name}")
        except Exception:
            pass

    out = {
        "trial_key": args.trial_key,
        "valid": not issues,
        "issues": issues,
        "session_id": parsed["session_id"],
        "model_requests": parsed["model_requests"],
        "mcp_calls": parsed["mcp_calls_count"],
        "read_only_clean": parsed["read_only_clean"],
        "all_in_total_tokens": parsed["all_in"]["total"],
        "all_in_fresh_tokens": parsed["all_in"]["fresh"],
        "elapsed_s": parsed["elapsed_s"],
    }
    print(json.dumps(out, indent=2))
    return 0 if out["valid"] else 1


# ---------------------------------------------------------------------------
# Subcommand 5: score
# ---------------------------------------------------------------------------


def _clustered_bootstrap_savings(
    paired_clusters: list[tuple[str, list[dict[str, Any]], list[dict[str, Any]]]],
    *,
    n_resamples: int = 10_000,
    seed: int = 20260401,
) -> dict[str, Any]:
    """Deterministic cluster bootstrap over (cluster_id, cand_rows, ctrl_rows)."""
    if len(paired_clusters) < 2:
        return {
            "bootstrap_performed": False,
            "reason": "insufficient_independent_clusters_descriptive_only",
            "cluster_count": len(paired_clusters),
        }
    rng = random.Random(seed)
    k = len(paired_clusters)
    tot_savs: list[float] = []
    fresh_savs: list[float] = []
    for _ in range(n_resamples):
        sampled = [paired_clusters[rng.randrange(k)] for _ in range(k)]
        c_tot = sum(r["total_tokens"] for _, c_rows, _ in sampled for r in c_rows)
        b_tot = sum(r["total_tokens"] for _, _, b_rows in sampled for r in b_rows)
        c_fr = sum(r["fresh_tokens"] for _, c_rows, _ in sampled for r in c_rows)
        b_fr = sum(r["fresh_tokens"] for _, _, b_rows in sampled for r in b_rows)
        if b_tot > 0:
            tot_savs.append(1.0 - (c_tot / b_tot))
        if b_fr > 0:
            fresh_savs.append(1.0 - (c_fr / b_fr))
    tot_savs.sort()
    fresh_savs.sort()
    idx05 = max(0, int(0.05 * len(tot_savs)) - 1)
    idx05_f = max(0, int(0.05 * len(fresh_savs)) - 1)
    return {
        "bootstrap_performed": True,
        "resamples": n_resamples,
        "seed": seed,
        "cluster_count": k,
        "small_cluster_warning": k < 5,
        "total_saving_95_lower_bound": round(tot_savs[idx05], 4) if tot_savs else None,
        "fresh_saving_95_lower_bound": round(fresh_savs[idx05_f], 4) if fresh_savs else None,
    }


def compute_scorecard(
    *,
    expected_cells: list[dict[str, Any]],
    ingested_by_trial: dict[str, dict[str, Any]],
    verdicts_by_trial: dict[str, dict[str, Any]],
    control_arm: str = "A",
    candidate_arm: str = "C",
    expected_branch_ok: bool = True,
) -> dict[str, Any]:
    """Join expected cells, normalized receipts, and blinded grades into a gated scorecard."""
    blocking_reasons: list[str] = []
    if not expected_branch_ok:
        blocking_reasons.append("broken_or_mismatched_branch")

    seen_session_ids: dict[str, str] = {}
    rows: list[dict[str, Any]] = []
    for cell in expected_cells:
        tkey = str(cell["trial_key"])
        rec = ingested_by_trial.get(tkey)
        verd = verdicts_by_trial.get(tkey)
        if rec is None:
            blocking_reasons.append(f"missing_receipt:{tkey}")
            continue
        if rec.get("cost_unresolved"):
            blocking_reasons.append(f"unresolved_cost:{tkey}")
        if cell.get("prompt_sha256") and rec.get("prompt_sha256") != cell["prompt_sha256"]:
            blocking_reasons.append(f"prompt_mismatch:{tkey}")
        sid = str(rec.get("session_id") or "")
        if sid:
            if sid in seen_session_ids:
                blocking_reasons.append(
                    f"crossed_or_duplicate_session:{tkey}:{seen_session_ids[sid]}"
                )
            else:
                seen_session_ids[sid] = tkey
        if verd is None:
            blocking_reasons.append(f"missing_blind_verdict:{tkey}")
        rows.append(
            {
                "trial_key": tkey,
                "task_id": cell.get("task_id", ""),
                "arm": cell.get("arm", ""),
                "block": cell.get("block", 0),
                "total_tokens": int(rec["all_in"]["total"]),
                "fresh_tokens": int(rec["all_in"]["fresh"]),
                "main_total_tokens": int(rec["main_agent"]["total"]),
                "main_fresh_tokens": int(rec["main_agent"]["fresh"]),
                "elapsed_s": rec.get("elapsed_s"),
                "model_requests": int(rec.get("model_requests", 0)),
                "status": "timeout" if rec.get("timed_out") else "completed",
                "accepted": bool(verd.get("accepted")) if verd else False,
            }
        )

    def _arm_metrics(arm_name: str) -> dict[str, Any]:
        sub = [r for r in rows if r["arm"] == arm_name]
        tot_sum = sum(r["total_tokens"] for r in sub)
        fresh_sum = sum(r["fresh_tokens"] for r in sub)
        successes = sum(1 for r in sub if r["accepted"])
        elaps = [float(r["elapsed_s"]) for r in sub if r["elapsed_s"] is not None]
        med_elap = round(statistics.median(elaps), 3) if elaps else None
        tok_per_correct: float | None = round(tot_sum / successes, 2) if successes > 0 else None
        return {
            "arm": arm_name,
            "n_attempts": len(sub),
            "full_successes": successes,
            "correct_rate": round(successes / len(sub), 4) if sub else None,
            "total_tokens_sum": tot_sum,
            "fresh_tokens_sum": fresh_sum,
            "tokens_per_correct": tok_per_correct,
            "tokens_per_correct_status": "defined"
            if tok_per_correct is not None
            else "undefined_zero_correct",
            "median_elapsed_s": med_elap,
            "model_requests_sum": sum(r["model_requests"] for r in sub),
        }

    ctrl_m = _arm_metrics(control_arm)
    cand_m = _arm_metrics(candidate_arm)

    total_saving = (
        round(1.0 - (cand_m["total_tokens_sum"] / ctrl_m["total_tokens_sum"]), 4)
        if ctrl_m["total_tokens_sum"] > 0 and cand_m["n_attempts"] > 0
        else None
    )
    fresh_saving = (
        round(1.0 - (cand_m["fresh_tokens_sum"] / ctrl_m["fresh_tokens_sum"]), 4)
        if ctrl_m["fresh_tokens_sum"] > 0 and cand_m["n_attempts"] > 0
        else None
    )
    latency_reduction = (
        round(1.0 - (cand_m["median_elapsed_s"] / ctrl_m["median_elapsed_s"]), 4)
        if ctrl_m["median_elapsed_s"] and cand_m["median_elapsed_s"] is not None
        else None
    )

    # Clustered bootstrap grouped by task_id.
    tasks = sorted({r["task_id"] for r in rows if r["task_id"]})
    paired = [
        (
            t,
            [r for r in rows if r["task_id"] == t and r["arm"] == candidate_arm],
            [r for r in rows if r["task_id"] == t and r["arm"] == control_arm],
        )
        for t in tasks
        if any(r["task_id"] == t and r["arm"] == candidate_arm for r in rows)
        and any(r["task_id"] == t and r["arm"] == control_arm for r in rows)
    ]
    boot = _clustered_bootstrap_savings(paired)

    confirmatory_allowed = (
        len(blocking_reasons) == 0 and len(rows) == len(expected_cells) and len(expected_cells) > 0
    )
    if not confirmatory_allowed:
        decision = "BLOCKED_INCOMPLETE_OR_INVALID"
    elif (
        total_saving is not None
        and fresh_saving is not None
        and latency_reduction is not None
        and total_saving >= 0.40
        and fresh_saving >= 0.40
        and latency_reduction >= 0.20
        and cand_m["full_successes"] >= ctrl_m["full_successes"]
    ):
        decision = "PASS_SCREENING_POINT_ESTIMATE"
    elif total_saving is not None and total_saving > 0.0:
        decision = "PARTIAL"
    else:
        decision = "FAIL"

    return {
        "scorecard_version": "ontograph-v3-scorecard-1",
        "confirmatory_allowed": confirmatory_allowed,
        "decision": decision,
        "blocking_reasons": blocking_reasons,
        "control": ctrl_m,
        "candidate": cand_m,
        "deltas": {
            "total_saving": total_saving,
            "fresh_saving": fresh_saving,
            "latency_reduction": latency_reduction,
        },
        "uncertainty": boot,
    }


def cmd_score(args: argparse.Namespace) -> int:
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    exports_dir = Path(args.exports_dir)
    out_dir = ensure_private_dir(Path(args.out_dir))
    expected_cells = list(manifest.get("planned_trials", []))

    ingested_by_trial: dict[str, dict[str, Any]] = {}
    for cell in expected_cells:
        tkey = str(cell["trial_key"])
        cand_path = exports_dir / f"{tkey}.json"
        if cand_path.is_file():
            ingested_by_trial[tkey] = parse_opencode_export(cand_path)

    verdicts_by_trial: dict[str, dict[str, Any]] = {}
    vpath = Path(args.verdicts) if args.verdicts else None
    if vpath and vpath.is_file():
        for ln in vpath.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                obj = json.loads(ln)
                if obj.get("trial_key"):
                    verdicts_by_trial[str(obj["trial_key"])] = obj

    sc = compute_scorecard(
        expected_cells=expected_cells,
        ingested_by_trial=ingested_by_trial,
        verdicts_by_trial=verdicts_by_trial,
        control_arm=args.control_arm,
        candidate_arm=args.candidate_arm,
    )
    atomic_write_json(out_dir / "scorecard.json", sc)
    print(
        json.dumps(
            {
                "status": sc["decision"],
                "scorecard": redact_path(out_dir / "scorecard.json"),
                "blocking_count": len(sc["blocking_reasons"]),
            }
        )
    )
    return 0


# ---------------------------------------------------------------------------
# Subcommand 6: compare (Offline Ablations + Reference + Renamed Fixtures)
# ---------------------------------------------------------------------------


def _build_renamed_fixture_repo(base_dir: Path) -> Path:
    """Create a small, repository-independent multi-language fixture (Python/TS/Go/Java)."""
    repo = base_dir / "synth_polyglot"
    files = {
        "py_pkg/base_entity.py": (
            "class EntityTimestamps:\n"
            "    def updated_at(self) -> str:\n"
            "        return '2026-01-01'\n\n"
            "class EntityMixins:\n"
            "    def update(self, **kwargs):\n"
            "        self.__init__(**kwargs)\n"
        ),
        "py_pkg/ledger_repo.py": (
            "class BaseCatalogRepo:\n"
            "    def patch(self, item_id: str, delta: dict) -> dict:\n"
            "        row = self.load(item_id)\n"
            "        merged = dict(row)\n"
            "        merged.update(delta)\n"
            "        return self.update(item_id, merged)\n\n"
            "class LedgerRepo(BaseCatalogRepo):\n"
            "    def load(self, item_id: str) -> dict:\n"
            "        return {'id': item_id, 'entries': ['a']}\n\n"
            "    def update(self, item_id: str, payload: dict) -> dict:\n"
            "        # replaces child entries list without row lock\n"
            "        return {'id': item_id, 'entries': list(payload.get('entries', []))}\n"
        ),
        "py_pkg/sparse_safe_repo.py": (
            "class SparseSafeRepo:\n"
            "    def patch_description_only(self, item_id: str, description: str) -> dict:\n"
            "        return {'id': item_id, 'description': description}\n"
        ),
        "go_pkg/auth_provider.go": (
            "package authpkg\n\n"
            'import "errors"\n\n'
            "type OAuthCfg struct { ClientID string; ClientSecret string; Scopes []string }\n\n"
            "func ValidateCfg(c OAuthCfg) error {\n"
            '    if c.ClientID == "" { return errors.New("missing clientId") }\n'
            "    return nil\n"
            "}\n\n"
            "func NewOAuthClient(c OAuthCfg) error {\n"
            '    if c.ClientSecret == "" { return errors.New("clientSecret empty") }\n'
            "    return nil\n"
            "}\n"
        ),
        "go_pkg/auth_provider_test.go": ("package authpkg\n\nfunc TestNewOAuthClient() {}\n"),
        "ts_ui/ProviderModal.tsx": (
            "export function canSubmitProvider(clientSecret: string, scopes: string[]): boolean {\n"
            "  if (!clientSecret.trim()) return false;\n"
            "  if (scopes.length === 0) return false;\n"
            "  return true;\n"
            "}\n"
        ),
        "java_pkg/src/main/java/org/demo/BaseParser.java": (
            "package org.demo;\n"
            "public class BaseParser {\n"
            "    public String parseLine(String s) { return s.trim(); }\n"
            "}\n"
        ),
        "java_pkg/src/test/java/org/demo/TestBaseParser.java": (
            "package org.demo;\npublic class TestBaseParser {\n    public void testParse() {}\n}\n"
        ),
    }
    for rel, body in files.items():
        fp = repo / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(body, encoding="utf-8")
    return repo


_COMPARE_MINIMAL_REF_SCRIPT = textwrap.dedent(
    """\
    import json, sys, time
    from pathlib import Path
    from ontograph.api import sync, SyncOptions, IndexPolicy
    from ontograph.mcp.config import MCPServerConfig
    from ontograph.mcp.lifecycle import MCPAppState
    from ontograph.mcp.handlers import handle_find_symbol, handle_locate_bug
    from ontograph.mcp.schemas import FindSymbolArgs, LocateBugArgs
    from ontograph.retrieval.lexical import run_fts_bm25
    from ontograph.retrieval.source_classifier import classify_source_path

    p = json.loads(sys.stdin.read())
    ws = Path(p["workspace"])
    cache_dir = Path(p["cache_dir"]) if p.get("cache_dir") else None
    if p.get("do_index"):
        sync(ws, SyncOptions(cache_dir=cache_dir, force=True, policy=IndexPolicy()))
    cfg = MCPServerConfig(
        workspace=ws,
        cache_dir=cache_dir,
        tool_profile="compact",
        wire_format="markdown",
        auto_index=False,
        default_bug_mode=p.get("mode", "auto"),
    )
    st = MCPAppState(cfg)
    try:
        out = {}
        # 1. Defect probes on renamed fixture or real snapshot
        if p.get("probe_symbol"):
            f_args = FindSymbolArgs(
                symbol=p["probe_symbol"],
                path_hint=p.get("probe_path_hint"),
            )
            r_s = handle_find_symbol(st, f_args)
            out["probe_symbol_text"] = str(r_s.content[0].text) if r_s.content else ""
        # 2. Minimal lexical reference baseline (existing BM25 + top-3 excerpts)
        if p.get("query"):
            t0 = time.perf_counter()
            l_args = LocateBugArgs(query=p["query"], mode=p.get("mode", "auto"))
            r_loc = handle_locate_bug(st, l_args)
            loc_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            loc_txt = str(r_loc.content[0].text) if r_loc.content else ""
            out["locate_ms"] = loc_ms
            out["locate_bytes"] = len(loc_txt.encode("utf-8"))
            out["locate_headers"] = [ln for ln in loc_txt.splitlines() if ln.startswith("#")]
            out["locate_text_head"] = loc_txt[:1200]
            # Reference BM25 top-5
            snap, _ = st.open_snapshot(check_live=False)
            try:
                t_bm = time.perf_counter()
                out_bm = run_fts_bm25(snap, p["query"], limit=5)
                out["lexical_ref_ms"] = round((time.perf_counter() - t_bm) * 1000.0, 2)
                out["lexical_ref_top5"] = [h.path for h in out_bm.hits[:5]]
            finally:
                snap.close()
        if p.get("classify_paths"):
            out["classifications"] = {
                cp: classify_source_path(cp).value for cp in p["classify_paths"]
            }
        print(json.dumps(out))
    finally:
        st.close()
    """
)


def cmd_compare(args: argparse.Namespace) -> int:
    out_dir = ensure_private_dir(Path(args.out_dir))
    baseline_dir = Path(args.baseline_dir).resolve()
    results: dict[str, Any] = {"created_utc": datetime.now(UTC).isoformat(), "comparisons": {}}

    # 1. Anchor snapshots: GNN off (light) vs GNN on (graph), Baseline vs Patched!
    for label, spath_str, prompt, facts in (
        ("mealie", args.mealie_snapshot, MEALIE_SYMPTOM_PROMPT, MEALIE_PRIVATE_FACTS),
        ("memos", args.memos_snapshot, MEMOS_SYMPTOM_PROMPT, MEMOS_PRIVATE_FACTS),
    ):
        spath = Path(spath_str)
        if not spath.is_dir():
            continue
        per_anchor: dict[str, Any] = {}
        for eng_name in ("baseline", "patched"):
            for mode in ("light", "graph"):
                key = f"{eng_name}_{mode}"
                rep = _run_with_engine_subprocess(
                    eng_name,  # type: ignore[arg-type]
                    baseline_dir,
                    _REPLAY_WORKER_SCRIPT,
                    {
                        "workspace": str(spath),
                        "cache_dir": None,
                        "mode": mode,
                        "query": prompt,
                        "facts": [f for f in facts if f.get("evidence_markers")],
                    },
                )
                per_anchor[key] = rep
        # Minimal lexical reference baseline on patched engine
        lex_ref = _run_with_engine_subprocess(
            "patched",
            baseline_dir,
            _COMPARE_MINIMAL_REF_SCRIPT,
            {"workspace": str(spath), "query": prompt, "mode": "light"},
        )
        per_anchor["lexical_ref_top5"] = lex_ref.get("lexical_ref_top5", [])
        per_anchor["lexical_ref_ms"] = lex_ref.get("lexical_ref_ms")
        results["comparisons"][label] = per_anchor

    # 2. Small, renamed, repository-independent polyglot fixture (Baseline vs Patched).
    with tempfile.TemporaryDirectory(prefix="og_v3_renamed_") as td:
        td_path = Path(td)
        synth_repo = _build_renamed_fixture_repo(td_path)
        synth_cache = td_path / "cache"
        renamed_cmp: dict[str, Any] = {}
        for eng_name in ("baseline", "patched"):
            renamed_cmp[eng_name] = _run_with_engine_subprocess(
                eng_name,  # type: ignore[arg-type]
                baseline_dir,
                _COMPARE_MINIMAL_REF_SCRIPT,
                {
                    "workspace": str(synth_repo),
                    "cache_dir": str(synth_cache),
                    "do_index": eng_name == "baseline",
                    "mode": "light",
                    "probe_symbol": "EntityTimestamps.update",
                    "query": (
                        "concurrent patch merges full row and duplicates "
                        "child entries list without lock"
                    ),
                    "classify_paths": [
                        "java_pkg/src/main/java/org/demo/BaseParser.java",
                        "java_pkg/src/test/java/org/demo/TestBaseParser.java",
                        "go_pkg/auth_provider_test.go",
                        "conftest.py",
                    ],
                },
            )
        results["comparisons"]["renamed_polyglot_fixture"] = renamed_cmp

    atomic_write_json(out_dir / "compare_results.json", results)
    print(
        json.dumps(
            {
                "status": "OK",
                "compare_json": redact_path(out_dir / "compare_results.json"),
                "suites": sorted(results["comparisons"].keys()),
            }
        )
    )
    return 0


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="eval_ontograph.py",
        description="Offline OntoGraph V3 evaluation, replay, pilot-prep, and scoring CLI.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sp_pre = sub.add_parser("preflight", help="Capture redacted baseline manifest.json.")
    sp_pre.add_argument("--run-id", required=True)
    sp_pre.add_argument("--out-dir", required=True)
    sp_pre.add_argument("--baseline-dir", default=str(DEFAULT_BASELINE_DIR))
    sp_pre.add_argument(
        "--mealie-snapshot", default=str(Path.home() / "Desktop" / "Testing" / "mealie-ontograph")
    )
    sp_pre.add_argument("--memos-snapshot", default=str(REPO_ROOT / "Testing" / "memos"))
    sp_pre.set_defaults(func=cmd_preflight)

    sp_ing = sub.add_parser("ingest", help="Normalize & deduplicate session exports.")
    sp_ing.add_argument("--input", required=True)
    sp_ing.add_argument("--out-dir", required=True)
    sp_ing.add_argument("--task", choices=["none", "mealie", "memos"], default="none")
    sp_ing.set_defaults(func=cmd_ingest)

    sp_rep = sub.add_parser("replay", help="Stage-level offline replay without an LLM.")
    sp_rep.add_argument("--workspace", required=True)
    sp_rep.add_argument("--out-dir", required=True)
    sp_rep.add_argument("--task", choices=["none", "mealie", "memos"], default="none")
    sp_rep.add_argument("--query", default="")
    sp_rep.add_argument("--label", default="")
    sp_rep.add_argument("--from-export", default="")
    sp_rep.add_argument("--engine", choices=["baseline", "patched"], default="baseline")
    sp_rep.add_argument("--mode", choices=["auto", "light", "graph"], default="auto")
    sp_rep.add_argument("--cache-dir", default=None)
    sp_rep.add_argument("--baseline-dir", default=str(DEFAULT_BASELINE_DIR))
    sp_rep.set_defaults(func=cmd_replay)

    sp_pil = sub.add_parser("prepare-pilot", help="Materialize isolated 18-session A/B/C pilot.")
    sp_pil.add_argument("--run-id", required=True)
    sp_pil.add_argument("--out-dir", required=True)
    sp_pil.add_argument("--baseline-dir", default=str(DEFAULT_BASELINE_DIR))
    sp_pil.add_argument(
        "--mealie-snapshot", default=str(Path.home() / "Desktop" / "Testing" / "mealie-ontograph")
    )
    sp_pil.add_argument("--memos-snapshot", default=str(REPO_ROOT / "Testing" / "memos"))
    sp_pil.add_argument("--resume", action="store_true")
    sp_pil.set_defaults(func=cmd_prepare_pilot)

    sp_val = sub.add_parser("validate-export", help="Validate one manual session export offline.")
    sp_val.add_argument("--pilot-dir", required=True)
    sp_val.add_argument("--trial-key", required=True)
    sp_val.add_argument("--export", required=True)
    sp_val.set_defaults(func=cmd_validate_export)

    sp_sc = sub.add_parser("score", help="Join manifest, exports, and blinded verdicts.")
    sp_sc.add_argument("--manifest", required=True)
    sp_sc.add_argument("--exports-dir", required=True)
    sp_sc.add_argument("--verdicts", default="")
    sp_sc.add_argument("--out-dir", required=True)
    sp_sc.add_argument("--control-arm", default="A")
    sp_sc.add_argument("--candidate-arm", default="C")
    sp_sc.set_defaults(func=cmd_score)

    sp_cmp = sub.add_parser("compare", help="Run fixed offline ablations & renamed fixtures.")
    sp_cmp.add_argument("--out-dir", required=True)
    sp_cmp.add_argument("--baseline-dir", default=str(DEFAULT_BASELINE_DIR))
    sp_cmp.add_argument(
        "--mealie-snapshot", default=str(Path.home() / "Desktop" / "Testing" / "mealie-ontograph")
    )
    sp_cmp.add_argument("--memos-snapshot", default=str(REPO_ROOT / "Testing" / "memos"))
    sp_cmp.set_defaults(func=cmd_compare)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    ns = parser.parse_args(argv)
    return int(ns.func(ns))


if __name__ == "__main__":
    raise SystemExit(main())
