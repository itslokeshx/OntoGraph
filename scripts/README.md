# Evaluation scripts

Run these modules from the repository root. The Stage 01 reproduction guide records arguments, pinned inputs, and expected evidence. [Reproduction guide](../reports/stage01/reproduce.md)

| Work | Modules and assets |
| --- | --- |
| Evaluate pinned repositories | `evaluate_stage01.py`, `aggregate_stage01.py`, `summarize_stage01.py` |
| Build and validate controlled fixtures | `controlled_stage01.py`, `validate_controlled_stage01.py`, `audit_constructs_stage01.py` |
| Generate and replay semantic oracles | `oracle_stage01.py`, `replay_stage01_semantics.py`, `oracles/` |
| Select human review samples | `sample_stage01.py` |
| Profile indexing and generate workloads | `profile_stage01.py`, `bench_index.py`, `make_synthetic_repo.py` |

For example, run `python -m scripts.replay_stage01_semantics --help` to inspect the oracle replay options.
