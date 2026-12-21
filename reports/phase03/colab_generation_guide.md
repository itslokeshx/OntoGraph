# Google Colab Graph Generation Guide (CPU Only)

Notebook: [01_generate_graph_dataset.ipynb](file:///home/loki/Code/OntoGraph/notebooks/01_generate_graph_dataset.ipynb)

## 1. Prerequisites
- **Runtime:** Google Colab **CPU** runtime only (do **not** select GPU; OntoGraph indexing, retrieval, query compaction, and graph projection require zero GPU, LLM, or PyTorch).
- **Local storage note:** Colab gives ~70–100 GB local SSD; [run_phase03_batch.py](file:///home/loki/Code/OntoGraph/scripts/run_phase03_batch.py) deletes every repository checkout and OntoGraph cache immediately after that repository group finishes and enforces `--min-free-disk-gb 10.0`. Single large monorepos can peak around **`1.4 GB`** checkout+cache (measured on `appsmithorg/appsmith`: `671.6 MB` checkout + `741.2 MB` cache).
- **Dataset staging:** Either:
  - Upload a **reviewed** private dataset revision of `Corpus/OntoGraph-20K-v1.1/` to Hugging Face and set `HF_DATASET_REPO_ID` + `HF_DATASET_REVISION` (exact commit SHA), **or**
  - Stage `Corpus/OntoGraph-20K-v1.1/` directly in Google Drive and set `DATASET_SOURCE = 'drive'`.
  - *Do not upload unreviewed source material or expose credentials in cells.*

## 2. Colab Secrets Setup
Open the key icon (**Secrets**) in Colab and add:
- `GITHUB_TOKEN` *(required only while `itslokeshx/OntoGraph` is private; scope: `repo` read-only)*.
- `HF_TOKEN` *(required only if downloading from a private Hugging Face dataset)*.

Secrets are read via `google.colab.userdata` and never printed or written into `.git/config`.

## 3. Recommended Run Order
1. Pin `PINNED_COMMIT_SHA` in Cell 2 to the Step 4 commit SHA after pushing.
2. Run **5-case smoke test first**: `SPLIT = 'validation'`, `SMOKE_5_MODE = True`. Confirm Cell 7 prints `bad_shards=0` and `ok=5`, `fail=0`.
3. Process **`validation`** (`1,955` eligible cases) with `SMOKE_5_MODE = False`, `BATCH_SIZE = 250`.
4. Process **`train`** (`13,277` eligible cases) across sessions with `BATCH_SIZE = 250`–`500` (each completed shard is verified by SHA-256 and resumed automatically).
5. Process **`test`** (`1,892` eligible cases) **in a separate session** (`SPLIT = 'test'`). Output goes to `shards/test/`, strictly isolated from `shards/train/` and `shards/validation/`. **Never load `shards/test/` labels during training.**

## 4. Expected Resource Profile
- Serialized graphs (uncompressed): `~68 KB/case` (`~1.09 GB` total for `17,124` cases); `tar.gz` shards are smaller.
- Working SSD footprint: bounded to active repo group (`~0.1–2.0 GB` per repo; large monorepos like `appsmithorg/appsmith` measured `1.41 GB`).
- Runtime estimate: pilot fresh mean `14.35 s/case` (`99/99` unique repos); repo-grouped reuse across `4,670` unique repos in the `17,124`-case corpus (`2,538` multi-task repos, up to `30` tasks/repo) reduces fetch and index overhead significantly.
- Interruptions/disconnects are safe: re-running Cell 6 skips every case recorded inside a checksum-verified completed shard.

## 5. Do Not Start Training Yet
After generating and verifying shards, download/inspect the shard manifests and failure logs before launching any LightGBM or GNN training run.
