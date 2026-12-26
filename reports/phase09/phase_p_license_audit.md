# Phase P — Model Provenance & Redistribution Audit (`OntoGraph V2.1.0`)

## P.1 Executive Summary
All `17,278` rows of `OntoGraph-20K v1.1` record permissive SPDX licenses (`MIT`, `Apache-2.0`, `BSD-3-Clause`, `BSD-2-Clause`, `ISC`, `CC0-1.0`, `Unlicense`, `MIT-0`, `PSF-2.0` — `0` GPL/AGPL/NC rows), and all 8 upstream dataset cards permit commercial and derived use **with attribution** (`CC-BY-4.0`, `ODC-BY-1.0`, `CC0-1.0` with ByteDance IP notice, `MIT`). None of the inspected dataset cards prohibit publishing derived numerical ranking weights.

However, the audit preserves two honest factual caveats rather than overclaiming legal certainty:
1. `license_commit_verified = False` remains recorded on `14,758 / 17,278` corpus rows (`14,605` eligible rows, `1,890 / 1,890` succeeded test rows), meaning SPDX license checks were recorded from repository metadata rather than re-verified at every historical `base_commit` SHA.
2. `OntoGraph` code (`MIT`) and the `compact_typed_s42_full_v1` derived model weights must carry **explicit upstream attribution notices** (`NOTICE`, `LICENSE_MODEL`, `MODEL_CARD.md`). Raw datasets (`Corpus/`, `data/phase03*`), issue descriptions, patches, and graph shards remain **strictly excluded** from the Python package.

## P.2 Model Weights Inspection (`ontograph_compact.npz`)
Inspected directly via `np.load(..., allow_pickle=False)` and regex scans across all 7 JSON metadata files:
- **`126,151` float32 parameters**, `0` non-float/object/string arrays, `0` NaN/Inf values.
- **`0`** raw source-code snippets, **`0`** issue descriptions, **`0`** PII/credentials, **`0`** local filesystem paths, **`0`** external URLs, **`0`** email addresses, **`0`** pickled objects.
- Excluded from the production bundle: `ontograph_compact.safetensors` (`510,524 B` duplicate format), `gnn_training_history.json` (`14,601 B`), `gnn_validation_metrics.json` (`85,640 B`), LightGBM bundles, PyTorch checkpoints, and raw training shards.

## P.3 Upstream Dataset License Summary
See [phase_p_source_matrix.json](file:///home/loki/Code/OntoGraph/reports/phase09/phase_p_source_matrix.json) for full per-source rows, revisions, and URLs:
- `nebius/SWE-rebench-V2`, `ibragim-bad/SWE-rebench-V2.1`, `nebius/SWE-rebench-V2-PRs`, `PrimeIntellect/SWE-rebench-V2-Filtered-Verified`: `CC-BY-4.0` (`ATTRIBUTION_REQUIRED`).
- `ByteDance-Seed/Multi-SWE-RL` & `PrimeIntellect/Multi-SWE-RL-Verified`: `CC0-1.0` with ByteDance IP notice (`ATTRIBUTION_REQUIRED`).
- `Logics-MLLM/Logics-SWE-Env-2.5K`: `ODC-BY-1.0` (`ATTRIBUTION_REQUIRED`).
- `BugsJS/bug-dataset`: `MIT` (`DOCUMENTED_PERMISSION`).
- `github_fullstack_mined_v11_and_prior` (`2,634` train-only rows): permissive SPDX metadata, `REQUIRES_LEGAL_REVIEW` solely for the unverified commit-level SPDX flag / missing URL metadata (raw source is not redistributed in the model).

## P.4 Public Distribution Audit
- **GitHub & PyPI (`v2.0.0`):** Source code is MIT-licensed; `ontograph-mcp==2.0.0` on PyPI excludes all trained weights.
- **Hugging Face (`itslokeshx/OntoGraph-20K`, rev `1438dd5`):** Hosts `train.parquet` + `validation.parquet` + metadata (`15,278` rows); isolated held-out test split and graph shards are not publicly uploaded.
- **Sensitive records check:** Historical `1` expired `2021-06-14` presigned S3 URL hit lives inside isolated upstream test metadata only (never in `src/ontograph/` or the model bundle).

*Factual findings above are distinct from formal legal advice. See [phase_p_model_distribution_decision.md](file:///home/loki/Code/OntoGraph/reports/phase09/phase_p_model_distribution_decision.md) for the exact release gate decision.*
