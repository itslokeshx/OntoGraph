# OntoGraph Phase 3C — Failure & Exclusion Report

- **Total Eligible Target:** `15,232` (`train=13,277`, `validation=1,955`)
- **Succeeded Valid Graphs:** `15,178` (`99.65%`)
- **Unresolved / Excluded Failures:** `54` (`train=50`, `validation=4`)

## Root Cause Breakdown
| Root Cause | Cases | Share of Target |
| --- | ---: | ---: |
| `upstream_repo_http_404_unavailable` | 22 | 0.144% |
| `open_mercato_scale_limit_31k_files` | 20 | 0.131% |
| `phase1_security_backslash_in_fixture_path` | 5 | 0.033% |
| `monorepo_watchdog_timeout_300s` | 4 | 0.026% |
| `protected_anchors_exceed_512_node_cap` | 2 | 0.013% |
| `phase1_fts_surrogate_unicode` | 1 | 0.007% |

## Language Impact of Unresolved Failures
| Language | Failed | Succeeded | Failure Rate |
| --- | ---: | ---: | ---: |
| `TypeScript/TSX` | 27 | 4958 | 0.54% |
| `Python` | 11 | 3857 | 0.28% |
| `Java` | 6 | 668 | 0.89% |
| `JavaScript/JSX` | 5 | 3007 | 0.17% |
| `PHP` | 5 | 503 | 0.98% |

## Notes
- No integrity check was bypassed. `protected_anchors_truncated` cases exceed the hard `MAX_PROJECTION_NODES=512` cap.
- All `10` HTTP-404 repositories were verified against both `canonical_repo` and `original_repo` (`repo_was_renamed=False`).
- All `5` backslash fixture-path errors reflect Phase 1 `WorkspaceSecurityError` policy.
- `direct-phonology__dphon-366` reflects a Phase 1 FTS surrogate-Unicode limitation.
