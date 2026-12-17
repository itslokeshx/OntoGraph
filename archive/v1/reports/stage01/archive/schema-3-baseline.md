# Schema 3 baseline

These measurements describe the original Stage 01 milestone.

## Historical Schema-3 Benchmark

Generated with `python scripts/make_synthetic_repo.py /tmp/ontograph_synth_500 --files 500 --seed 1` and measured with `python scripts/bench_index.py /tmp/ontograph_synth_500 --runs 3` (Linux, Python 3.12, single-threaded `jobs=1`).

Graph size: **500 files**, **1,500 functions**, **8,936 total directed edges** (`1,500 DEFINES`, `1,500 DEFINED_BY`, `1,070 IMPORTS`, `1,070 IMPORTED_BY`, `1,883 CALLS`, `1,883 CALLED_BY`, `30 GIT_CO_CHANGE`).

| Scenario | Target | Measured Median (ms) | Files Resolved |
| --- | --- | ---: | ---: |
| 1. Full index (`--force`) | < 15,000 ms | **781.19 ms** | 500 |
| 2. No-op re-index | < 500 ms | **44.90 ms** | 0 |
| 3. Single-file body edit | < 1,000 ms | **174.72 ms** | 163 |
| 4. Widely-called fn rename | — | **135.62 ms** | 99 |

Stage breakdown (median ms):

- **Full index:** `scan=41.68`, `parse=441.48`, `store=55.45`, `resolve=153.79`, `cochange=17.15`, `finalize=3.61`
- **Single-file body edit:** `scan=38.19`, `parse=1.60`, `store=5.90`, `resolve=91.05`, `finalize=5.30`
- **Widely-called fn rename:** `scan=25.29`, `parse=0.46`, `store=6.49`, `resolve=65.88`, `finalize=3.32`

## Historical Schema-3 Resolution Statistics

| Language | Repository | Files | Functions | Imports Resolved | Raw Call Sites | Resolved Sites (`Trusted` / `Spec`) | External Sites | Ambig / Unres Sites | Distinct `CALLS` (`Trusted` / `Spec`) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `python` | `pallets/click` | 177 | 1,915 | 165/685 (24.1%) | 5,310 | 996 (855 / 141) | 729 | 681 / 2,904 | 775 (648 / 127) |
| `javascript` | `expressjs/express` | 216 | 234 | 58/405 (14.3%) | 704 | 169 (75 / 94) | 83 | 19 / 433 | 122 (58 / 64) |
| `typescript` | `pmndrs/zustand` | 89 | 242 | 38/170 (22.4%) | 1,053 | 77 (76 / 1) | 240 | 22 / 714 | 53 (52 / 1) |
| `tsx` | `pacocoursey/cmdk` | 70 | 119 | 11/75 (14.7%) | 248 | 33 (32 / 1) | 57 | 0 / 158 | 30 (29 / 1) |
| `java` | `google/gson` | 319 | 3,642 | 1,085/2,830 (38.3%) | 24,242 | 6,503 (5,864 / 639) | 6,962 | 5,217 / 5,560 | 4,828 (4,323 / 505) |
| `go` | `spf13/cobra` | 65 | 595 | 159/190 (83.7%) | 4,125 | 2,298 (2,000 / 298) | 1,461 | 2 / 364 | 1,604 (1,414 / 190) |
| `cpp` | `fmtlib/fmt` | 148 | 4,942 | 172/799 (21.5%) | 19,078 | 4,106 (3,207 / 899) | 1,409 | 4,246 / 9,317 | 2,960 (2,323 / 637) |
| `rust` | `dtolnay/anyhow` | 54 | 262 | 55/221 (24.9%) | 736 | 267 (239 / 28) | 126 | 68 / 275 | 157 (136 / 21) |

## Historical Schema-3 Milestone

The original Stage 01 implementation used schema 3 and is archived at `v0.1.0-indexer` (`35869e6`):

- **Automated verification:** `95 / 95` tests passing (`pytest -q`), `0` SQLite integrity violations across indexed benchmark repositories, and verified incremental-equals-full canonical equivalence.
- **Language sample precision (`89 / 89` recorded verdicts across `8 / 8` configs; threshold `>= 85%`):**
  - `python` (`pallets/click`): `10 / 10`
  - `javascript` (`expressjs/express`): `19 / 19`
  - `typescript` (`pmndrs/zustand`): `10 / 10`
  - `tsx` (`pacocoursey/cmdk`): `10 / 10`
  - `java` (`google/gson`): `10 / 10`
  - `go` (`spf13/cobra`): `10 / 10`
  - `cpp` (`fmtlib/fmt`): `10 / 10`
  - `rust` (`dtolnay/anyhow`): `10 / 10`
- **Limitations identified at that milestone:**
  - Dynamic dispatch and complex type inference remain limited.
  - JavaScript and TypeScript call-graph coverage remains relatively low.
  - Speculative edges (`confidence < 0.5`) must stay excluded from default GNN inputs (`trusted_only=True`).
  - Small sampled sets demonstrate practical engineering readiness rather than repository-wide 100% precision.
  - Sample verification combined human review and AI-assisted source inspection rather than fully independent evaluation.
  - Pre-`base_commit` Git co-change leakage prevention must be explicitly verified before constructing Stage 02 training datasets.
