# Phase 02 baseline

Base commit 6bc8db0534d0188f807f7e46bdd84dbd8e8a40b4, schema 8. The checkout had moved to /home/loki/code/OntoGraph. The initial run passed 125 tests and failed test_help_entrypoints because the installed console launcher referenced the previous virtual environment. Reinstalling the editable package regenerated it. All 126 original tests passed in 24.49 seconds before implementation, with the optional TypeScript provider enabled.

The previous 56/17/29 pilot used short truncated file representations, corpus-wide BM25 queries and validation/test selections with per-repository caps. Its results are historical. The new pipeline reuses the pilot's diagnostic parser and exact-path metrics.
