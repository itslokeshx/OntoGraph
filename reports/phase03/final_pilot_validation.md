# OntoGraph Phase 3B Step 4 — Final Pilot Validation Report

- **Generated (UTC):** `2026-12-21T11:11:30Z`
- **Baseline:** `b92dfe9`
- **Eligible Pilot Pool:** `99` cases (`train=80`, `validation=19`; quarantined `imperialcollegelondon__drunc_ui-207` excluded)
- **Final Status:** **`PASS`** *(99/99 valid & deterministic, 0 failures, 0 `graph_deadline_truncated`, 0 integrity/alignment/leakage violations, 114 tests passing, Ruff clean, mypy clean)*

> [!IMPORTANT]
> Full dataset generation (`17,124` eligible cases) and model training have **not** been started. Do not claim the full-stack-heavy pilot (`100%` application, `93/99` multi-file, `72/99` cross-stack) is representative of the entire corpus.

---

## 1. Robustness Repairs Implemented

1. **Shared Deterministic Query Compaction** — [query_compaction.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/query_compaction.py) (exported from `ontograph.retrieval` for both offline prep and future production inference):
   - Zero LLM calls, zero embeddings, zero ground-truth access.
   - Deduplicates repeated exact/templated log lines (reusing `diagnostics.py` volatile-token regexes), reserves opening summary (`3,500` chars) and closing conclusion (`2,500` chars), prioritizes expected/actual/repro headers, errors/exceptions, stack frames, HTTP routes, file references, and code identifiers chronologically, and clips pathological single lines safely.
   - Full original `problem_statement` is preserved untouched in `metadata.json` alongside `query_compaction` statistics.
   - **All `45 / 45` oversized eligible queries (`16,512` to `187,778` chars) verified:** `0` failures, `max_compacted_len=16,384`, strictly deterministic (`c1 == c2`), preserving `300` error lines, `1,139` stack-frame lines, and `1,729` file-reference lines while deduplicating `4,987` repeated log lines.
2. **Deterministic Offline Work-Budget Mode** — [service.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/service.py):
   - Added `deterministic_offline: bool = False` (production default `False` keeps all wall-clock deadline safeguards intact).
   - Offline mode skips wall-clock `deadline.expired()` and passes `deadline_monotonic=None` into diagnostics, semantic, and graph discovery (relying solely on fixed node/edge/fanout/hop work budgets + `cancel_event`), while [run_phase03_batch.py](file:///home/loki/Code/OntoGraph/scripts/run_phase03_batch.py) enforces a separate subprocess hard watchdog (`--watchdog-timeout-s 300.0`).
3. **Repository-Grouped Ephemeral Batch Runner** — [run_phase03_batch.py](file:///home/loki/Code/OntoGraph/scripts/run_phase03_batch.py) + [prepare_phase03_graphs.py](file:///home/loki/Code/OntoGraph/scripts/prepare_phase03_graphs.py):
   - Groups cases by `canonical_repo`, reuses Git objects & incremental indexes across commits (always verifying `HEAD == base_commit`), deletes repo checkout and OntoGraph cache immediately after each repo group finishes, enforces `--min-free-disk-gb 10.0`, writes atomic compressed `tar.gz` shards + SHA-256 manifests (`batch_size=250..500`), resumes from verified shards, and isolates `shards/test/` strictly from `train`/`validation`.
   - **Live 2-case shard smoke (`validation`):** `atsign-foundation__noports-1332` (`50.1 MB` peak repo+cache, `8.2 s`) + `chainer__chainerui-241` (`16.0 MB`, `4.1 s`) → verified `shard_validation_0000.tar.gz` (`30 KB` compressed = `~15 KB/case`) + empty `repos/`, `caches/`, `graphs/` directories confirming ephemeral cleanup.

---

## 2. Pilot Regression Validation (`99 / 99`)

Neither `FEATURE_SCHEMA_V1` nor retrieval scoring formulas changed; Step 4 affects only queries `>16,384` chars (`1` pilot case) and cases that previously hit wall-clock `graph_deadline_truncated` (`3` pilot cases). We therefore reprocessed all `4` affected cases and verified bit-identical parity on `5` representative non-degraded cases.

### Reprocessed Cases (`4 / 4` Now Valid & Deterministic)

| Case | Previous Status | Step 4 Status | Degraded Reasons | Nodes / Edges | Gold in Graph | Peak Repo + Cache / `VmHWM` |
| --- | --- | --- | --- | ---: | ---: | ---: |
| `cuttle-cards__cuttle-981` | `processing_failed` (`20,745` chars > 16 KiB) | **`valid=True`, `identical=True`** (`9,765` chars, `356` deduped, `0` omitted) | `[]` | `379 / 1,010` | **`7 / 7`** (`100%`) | `180.4 MB` `VmHWM` |
| `javis603__token-monitor-1873` | `determinism_failed` (`graph_deadline_truncated`) | **`valid=True`, `identical=True`** (`e026f7bc...`) | `['graph_scan_capped']` | `419 / 1,190` | **`2 / 2`** (`100%`) | `402.8 MB` `VmHWM` |
| `appsmithorg__appsmith-42387` (`13,187` files) | `ok` (`graph_deadline_truncated`) | **`valid=True`, `identical=True`** | `[]` | `446 / 1,308` | `0 / 2` *(honest miss)* | `671.6 MB + 741.2 MB = 1.41 GB` / `420.5 MB` `VmHWM` |
| `nrwl__nx-38221` (`10,308` files) | `ok` (`graph_deadline_truncated`) | **`valid=True`, `identical=True`** | `[]` | `399 / 1,232` | `1 / 1` (`100%`) | `191.7 MB + 831.0 MB = 1.02 GB` / `411.8 MB` `VmHWM` |

*(Large-monorepo measurements confirm single-repo checkout+cache footprints can reach `1.0–1.4+ GB`, justifying strict ephemeral per-repo cleanup and disk floors rather than assuming small averages.)*

### Representative Parity Check (`5 / 5` Bit-Identical to Step 3)

- `busyorg__busy-989`: `match=True` (`4314b3d78fe67ce9`)
- `lektor__lektor-1214`: `match=True` (`44cab251a1c38d2d`)
- `joinmarket-webui__jam-697`: `match=True` (`53a4d85c4d520895`)
- `woodpecker-ci__woodpecker-5416`: `match=True` (`c6588a62b6c7c5e5`)
- `area17__twill-2672`: `match=True` (`540602218e692d44`)

### Final Pilot Verification Across All `99` Graphs on Disk

| Metric | Value | Notes |
| --- | ---: | --- |
| Accounted for / Valid & Deterministic | **`99 / 99`** | `BAD = 0`, `0` unexplained failures |
| Any-gold graph coverage | **`96 / 99` (`96.97%`)** | Gain vs Step 3 (`94/99`) comes solely from recovering the 2 failed cases (`cuttle-981`, `token-monitor-1873`); zero ranking/gold fabrication |
| All-gold graph coverage | **`63 / 99` (`63.64%`)** | — |
| Micro gold file coverage | **`312 / 391` (`79.80%`)** | `0` gold files lost during graph projection |
| Remaining degraded flags | `graph_scan_capped: 11`, `auto_broadened: 1`, `low_lexical_confidence: 1` | **`0` `graph_deadline_truncated`** |

---

## 3. Deliverables & Test Suite

- Colab notebook: [01_generate_graph_dataset.ipynb](file:///home/loki/Code/OntoGraph/notebooks/01_generate_graph_dataset.ipynb) (`8` cells, JSON + Python syntax valid, zero hardcoded tokens, CPU-only, 5-case smoke mode, isolated `shards/test/`).
- Colab guide: [colab_generation_guide.md](file:///home/loki/Code/OntoGraph/reports/phase03/colab_generation_guide.md).
- Regression tests: [test_phase03_step4_robustness.py](file:///home/loki/Code/OntoGraph/tests/regression/test_phase03_step4_robustness.py) (`4/4` passing, including concurrent 6-thread offline reproducibility and production deadline preservation).
- `uv run --locked --extra dev pytest -q`: **`114 passed in 16.68s`** (`0` failed, `0` skipped).
- `uv run --locked --extra dev ruff check` (incl. all 4 Phase 3 scripts): **`All checks passed!`**.
- `uv run --locked --extra dev mypy src/ontograph`: **`Success: no issues found in 58 source files`**.

**Stopped here before launching full dataset generation.**
