# OntoGraph License, Dataset Attribution & Model Redistribution Review

> **Selected license:** The repository owner selected the **MIT License** ([`LICENSE`](../../LICENSE)) for OntoGraph's source code (`src/ontograph` and repository tooling). Private research datasets (`Corpus/`, `data/phase03*`) remain **excluded** from public redistribution, and trained model weights stay outside the wheel pending upstream dataset-term verification below.

## 1. Software Dependency Licenses (Core + Optional `[mcp]`)

All core and optional `[mcp]` runtime dependencies use permissive OSI-approved licenses:
- **MIT:** `mcp==2.4.0`, `mcp-types==2.4.0`, `pydantic`, `anyio`, `jsonschema`, `PyJWT`, `tree-sitter-python`, `tree-sitter-javascript`, `tree-sitter-typescript` (note: `tree-sitter==0.27.0` wheel omits a `License` metadata field; upstream repository uses MIT).
- **BSD-3-Clause:** `scipy`, `starlette`, `uvicorn`, `sse-starlette`, `httpx2`.
- **Apache-2.0 / Dual:** `opentelemetry-api`, `python-multipart` (`Apache-2.0`), `cryptography` (`Apache-2.0 OR BSD-3-Clause`).
- **Multi-permissive:** `numpy` (`BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0`).
- **Optional ML (not bundled in wheel):** `lightgbm` (MIT), `torch` (BSD-3-Clause), `safetensors` (Apache-2.0).

## 2. Dataset Provenance & Licensing Risks (`OntoGraph-20K v1.1`)

Upstream sources recorded in `Corpus/OntoGraph-20K-v1.1/source_manifest.json`:
- `PrimeIntellect/Multi-SWE-RL-Verified` (`64b3ebf6...`)
- `ByteDance-Seed/Multi-SWE-RL` (`97776489...`)
- `ibragim-bad/SWE-rebench-V2.1`, `nebius/SWE-rebench-V2`, `nebius/SWE-rebench-V2-PRs` (train-only bug-filtered)
- `Logics-MLLM/Logics-SWE-Env-2.5K` (`62659675...`)
- `BugsJS/bug-dataset` (`7abbad3e...`)
- GitHub GraphQL/REST live mined cases (train-only)
- `PrimeIntellect/SWE-rebench-V2-Filtered-Verified` (exclusion lists)

**Critical compliance findings (must keep raw corpus & graph releases PRIVATE):**
- **`license_commit_verified = False`** on **`12,685`** train/val cases and **all `1,892`** eligible test cases.
- `1,216` test rows lack `source_url` and `1,888` lack `issue_url`.
- `1` expired `2021-06-14` presigned S3 URL hit exists in upstream test issue text (`nvidia__hpc-container-maker-378/metadata.json`).
- Inner shard `metadata.json` files retain local filesystem paths.
- Therefore, **do not redistribute** `Corpus/`, `data/phase03/`, or `data/phase03_test_release_*` publicly without independent legal/license review of every upstream repository commit and dataset card.

## 3. Trained Model Weight Redistribution Considerations

Production bundles (`lightgbm_lambdamart_s42_tuned` `976.5 KB` text, `compact_typed_s42_full_v1` `511.6 KB` `.npz` / `498.6 KB` `.safetensors`) contain **derived numerical ranking parameters only** (no copied source code or raw issues). However, because they were trained on `OntoGraph-20K v1.1` where `license_commit_verified=False` for many upstream repositories, review whether any upstream dataset terms restrict commercial redistribution of derived model weights before publishing them alongside the code wheel. Keep weights **outside** the lean Python wheel until cleared.

## 4. Project License Selection (Adopted: MIT)

| Option | Summary | Best Fit |
| --- | --- | --- |
| **MIT License** | Minimal permissive license; allows commercial use, modification, and redistribution with attribution notice. | Maximum adoption for an open-source developer tool / MCP server. |
| **Apache-2.0** | Permissive like MIT, plus explicit **patent grant** and `NOTICE` file support. | Enterprise/corporate adoption and alignment with `opentelemetry-api` / `safetensors`. |
| **BSD-3-Clause** | Permissive with non-endorsement clause (matches `numpy`/`scipy`/`starlette`/`uvicorn`). | Academic / research-first Python tooling. |
| **Dual / Proprietary (code open, weights restricted)** | Permissive license (MIT/Apache-2.0) for `src/ontograph`, separate research/non-commercial terms for trained weights until upstream dataset licenses are audited. | Conservative option while `license_commit_verified=False` remains unresolved. |

*(Adopted: **MIT License** in [`LICENSE`](../../LICENSE) for OntoGraph source code. Upstream datasets with `license_commit_verified=False` are not relicensed by this file and remain private.)*
