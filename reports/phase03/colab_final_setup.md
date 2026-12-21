# OntoGraph Phase 3C — Production Google Colab Setup Report

- **Generated (UTC):** `2026-12-21T11:21:30Z`
- **Colab Runtime Status:** **`COLAB_RUNTIME_NOT_YET_VERIFIED`** *(local integration, resume, shard verification, and `1/2/4` worker benchmarks executed locally; actual Google Colab T4/CPU execution not available in this environment)*
- **Notebook:** [01_generate_graph_dataset.ipynb](file:///home/loki/Code/OntoGraph/notebooks/01_generate_graph_dataset.ipynb) (`13` cells total: `1` markdown quick-start + `12` code cells; JSON & Python syntax verified; zero hardcoded tokens)
- **Batch Runner:** [run_phase03_batch.py](file:///home/loki/Code/OntoGraph/scripts/run_phase03_batch.py)
- **Regression Suite:** [test_phase03_colab_generation.py](file:///home/loki/Code/OntoGraph/tests/regression/test_phase03_colab_generation.py)

---

## 1. Pinned Provenance & Target Reconciliation

| Artifact | Pinned Value |
| --- | --- |
| GitHub repository | `https://github.com/itslokeshx/OntoGraph.git` (private) |
| OntoGraph baseline before Phase 3C | `efe6f3d8b055b29e74693e21f2f1fa08aa388b3d` *(set `PINNED_COMMIT_SHA` in Cell 2 to the pushed Phase 3C commit SHA returned in final summary)* |
| Hugging Face dataset | `itslokeshx/OntoGraph-20K` (`private: false`, `gated: false`) |
| HF short / full revision SHA | `1438dd5` → **`1438dd50d8ce4ecb1a27a4a86d1b5351861c2975`** |
| Original frozen `SHA256SUMS` file SHA-256 | `fe460c675aa9f293970c1989811022f687e6f17244f07857b46d1c1eed781b17` *(exact match on HF)* |
| Absent files in HF subset (expected) | `test.parquet`, `DATASET_CARD.md`, `rejected_cases.jsonl`, `build_ontograph_20k_v11.py` |
| Uploaded eligibility manifest match | `eligibility_manifest.json` (`7d48d936ff6352db...`), `eligibility_exclusions.jsonl` (`302c8bfa90e76e9c...`), `eligible_cases.jsonl` (`0d6e7f267a2ac329...`) — **bit-identical** to local frozen artifacts |
| Target counts | `train`: `13,278` source / **`13,277` eligible**; `validation`: `2,000` source / **`1,955` eligible**; **Total = `15,232` eligible** (`test` `1,892` held out separately) |
| `FEATURE_SCHEMA_DIGEST` | `1347d8e6ea62edae0af02394c5b8e55cfff2b26488c85db3ce6ce3fb95552bb2` (`features-v1`) |
| `retrieval_config_hash` | `e520ae0b56fa4c03477bbd042eca7afdf76256cfaf26a7c0d12f6ae3a2f3235e` |

`verify_dataset_and_eligibility()` records `original_sha256sums_file_sha256` separately from `uploaded_subset_manifest_sha256`, checks every present file in `SHA256SUMS` strictly, stages uploaded eligibility files directly (never regenerates without `test.parquet`), reconciles `train`/`validation` row counts and instance-ID membership, and verifies `0 / 0 / 0` post-quarantine owner overlaps.

---

## 2. Key Engineering Upgrades

- **Safe Repo-Level Multiprocessing (`ProcessPoolExecutor`):** Independent `canonical_repo` groups execute concurrently; tasks sharing a repository run sequentially inside one worker, reusing Git objects and incremental SQLite/OGCSR caches without concurrent cache access. Nested thread pools are capped (`OMP/OPENBLAS/MKL/NUMEXPR/VECLIB/RAYON_NUM_THREADS=1`).
- **Security:** Colab Secrets (`GITHUB_TOKEN`, optional `HF_TOKEN`) read via `google.colab.userdata`; cloning uses an ephemeral `0700` `GIT_ASKPASS` script deleted immediately in `finally:` (never in URLs, CLI args, `.git/config`, logs, or Drive). Worker subprocesses strip all token environment variables.
- **Checkpointing & Google Drive Layout (`/content/drive/MyDrive/OntoGraph/phase03/`):**
  - `shards/{train,validation}/`, `manifests/eligibility/`, `checkpoints/quarantine/`, `logs/`, `reports/`.
  - Shards staged locally on `/content`, verified (SHA-256 + safe pickle-free member names), then copied atomically (`.tmp` → `os.replace` → SHA-256 re-check) to Drive.
  - Exclusive POSIX `flock` prevents two sessions writing to the same split.
  - Incompatible `config_hashes` fail loudly; corrupt shards move to `checkpoints/quarantine/` so their cases regenerate.
  - `--max-cases` / `--smoke-5` now apply strictly to **pending** IDs after removing verified completed cases.
- **Structured Failure Taxonomy & Live ETA:** Classifies `network_timeout`, `github_rate_limit`, `repository_unavailable`, `commit_unavailable`, `parsing_failure`, `resource_exhaustion`, `watchdog_timeout`, `graph_integrity_failure`, `determinism_failure`, `invalid_dataset_field`, and `processing_failed`. Prints live `cases/min`, `elapsed_s`, `eta_min`, `workers`, `ram_gb`, `free_gb`, `pers_mb`, and latest checkpoint.

---

## 3. Local Verification & Benchmarks

- **Notebook validation:** Valid `nbformat=4` JSON, `12` code cells (`13` total), all cells compile cleanly, zero token patterns detected.
- **Live Resume & Pending `--max-cases` Integration Test (`validation`, `workers=2`):**
  - Run 1 (`--max-cases 2`): generated `shard_validation_0000.tar.gz` (`atsign-foundation__noports-1332`, `chainer__chainerui-241`), `completed_total=2`.
  - Run 2 (`--max-cases 2`): restored `completed=2`, `pending_total=17`, generated `shard_validation_0001.tar.gz` (`csml-by-clevy__csml-engine-264`, `codalab__codalab-worksheets-3663`), `completed_total=4` (`0` repeated IDs).
- **Local `1 / 2 / 4` Worker Benchmark (fixed 4-case `validation` subset, 8 CPU cores, 15 GiB RAM):**
  - `w=1`: `34.17 s` | **`7.02 cases/min`** | `ok=4, fail=0` | `peak_ram=8.25 GiB`
  - `w=2`: `13.41 s` | **`17.90 cases/min`** (`2.55×`) | `ok=4, fail=0` | `peak_ram=8.22 GiB`
  - `w=4`: `10.06 s` | **`23.87 cases/min`** (`3.40×`) | `ok=4, fail=0` | `peak_ram=8.24 GiB`
  - *(No GPU speedup claimed; Colab Cell 8 re-measures on the live Colab VM.)*
- **Automated Checks:**
  - `uv run --locked --extra dev pytest -q`: **`121 passed in 16.97s`** (`7/7` new Phase 3C tests in [test_phase03_colab_generation.py](file:///home/loki/Code/OntoGraph/tests/regression/test_phase03_colab_generation.py))
  - `uv run --locked --extra dev ruff check` (incl. all 4 Phase 3 scripts): **`All checks passed!`**
  - `uv run --locked --extra dev mypy src/ontograph`: **`Success: no issues found in 58 source files`**

---

## 4. Required Colab Secrets & Compliance Note

- **`GITHUB_TOKEN`** *(required while `itslokeshx/OntoGraph` is private; read-only repo access)*.
- **`HF_TOKEN`** *(optional for public revision `1438dd5`; required if dataset becomes private)*.
- Ensure cloud processing of third-party repositories complies with each repository's permissive license (`MIT`, `Apache-2.0`, `BSD-*`, `ISC`, `CC0-1.0`, `Unlicense`, `PSF-2.0`); note `license_commit_verified=false` remains flagged on `14,605` eligible rows as documented in Step 2.

---

## 5. Step-by-Step Colab Execution

1. Open [01_generate_graph_dataset.ipynb](file:///home/loki/Code/OntoGraph/notebooks/01_generate_graph_dataset.ipynb) in Google Colab and choose **T4 GPU** or **CPU** runtime.
2. Add `GITHUB_TOKEN` (and optional `HF_TOKEN`) in **Colab Secrets**.
3. Paste the exact pushed Phase 3C commit SHA into `PINNED_COMMIT_SHA` in **Cell 2**. Leave `SMOKE_5_MODE = True` and `RUN_FULL_GENERATION = False`.
4. Run **Cells 1–7** to detect resources, authenticate, clone the pinned SHA, mount Drive, download & verify HF `1438dd5`, and run the 5-case smoke test.
5. Run **Cell 8** to benchmark `1`, `2` (and `4`) workers on your Colab CPU allocation, then optionally update `MAX_WORKERS` in Cell 2 (`0` = adaptive safe default).
6. Set `SMOKE_5_MODE = False` and `RUN_FULL_GENERATION = True` in Cell 2 and run **Cell 9** to generate `validation` (`1,955`) and `train` (`13,277`) in verified compressed shards (`BATCH_SIZE = 250`).
7. On disconnect, re-run Cells 1–6 and Cell 9 — verified Drive shards resume automatically.
8. Run **Cells 10–12** to review/retry transient failures, verify all shard checksums & zero train/val overlap, and emit `manifests/training_dataset_index.json` (no model training started).
