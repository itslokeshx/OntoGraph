# Phase 1 Benchmark Summary

- **Git SHA:** `875cea3d38ff73ee46e049e738b599fd27895bcd`
- **Generated:** `2026-12-19T11:31:53.221335+00:00`
- **Hardware:** `Linux-6.8.0-136-generic-x86_64-with-glibc2.39`, 8 logical CPUs (`i5-1135G7 @ 2.40GHz`, 15 GiB RAM)
- **Python:** `3.12.3`

## Synthetic Multi-Package Workloads (100 – 50,000 Files)

| Workload | Cold Median (ms) | No-Op (ms) | 1-File Edit (ms) | Search p95 (ms, n=100) | Peak RSS (MB) | Total Cache (MB) | Audit |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| synthetic_100 | 184.23 | 9.32 | 77.56 | 0.355 | 45.40 | 4.04 | PASS |
| synthetic_500 | 744.71 | 30.41 | 403.65 | 0.609 | 56.61 | 18.01 | PASS |
| synthetic_1000 | 1258.51 | 60.40 | 696.99 | 1.199 | 69.29 | 35.54 | PASS |
| synthetic_5000 | 6224.35 | 254.25 | 3728.93 | 3.814 | 166.82 | 175.58 | PASS |
| synthetic_10000 | 12303.81 | 432.95 | 6799.66 | 4.830 | 291.54 | 354.28 | PASS |
| synthetic_50000 | 78431.64 | 2868.82 | 53960.87 | 23.865 | 1275.96 | 878.04 | PASS |

## Pinned Real Open-Source Repositories (8 Repositories)

| Repository | Commit | Indexed / Discovered | Symbols | Trusted Edges | Cold (ms) | No-Op (ms) | Search p95 (ms) | Peak RSS (MB) | Byte Recovery |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| express | `43fca52d` | 209 / 212 | 3110 | 3984 | 1655.79 | 51.17 | 2.592 | 77.16 | 100.0% |
| mocha | `7ba3304e` | 640 / 669 | 5557 | 8146 | 2879.77 | 87.13 | 3.848 | 102.71 | 100.0% |
| zod | `e3309646` | 660 / 735 | 10195 | 13824 | 6721.46 | 95.54 | 4.221 | 188.72 | 100.0% |
| zustand | `e76346b3` | 72 / 90 | 1518 | 2163 | 879.63 | 18.91 | 1.279 | 60.30 | 100.0% |
| cmdk | `dd2250ed` | 68 / 75 | 301 | 671 | 213.16 | 11.26 | 0.240 | 55.48 | 100.0% |
| click | `656c391b` | 165 / 170 | 2107 | 4013 | 1140.01 | 19.66 | 3.029 | 65.88 | 100.0% |
| fastapi | `be154114` | 3075 / 3269 | 7564 | 18845 | 8679.91 | 251.17 | 3.698 | 218.23 | 100.0% |
| cypress-realworld-app | `0729f68a` | 210 / 221 | 1074 | 2353 | 1017.25 | 30.04 | 1.316 | 67.10 | 100.0% |

## Notes & Limitations
- Synthetic 100–5,000 workloads ran 5 cold repetitions (`10,000` ran 2; `50,000` ran 1 cold + core incremental/query scenarios due to single-machine execution budget).
- Target thresholds (`5K < 15 s` -> `6.22 s` measured; `50K < 120 s` -> `78.43 s` measured; peak RSS `< 1.5 GB` -> `1,275.96 MB` measured) were met on this host.
- Incremental edits currently refresh SQLite node/edge tables cleanly to guarantee 100% `incremental == fresh` equivalence, making 1-file edit scale linearly (~54 s at 50K).
