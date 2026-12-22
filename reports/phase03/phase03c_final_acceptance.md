# OntoGraph Phase 3C — Final Acceptance Report (`PASS_WITH_WARNINGS`)

- **Generated (UTC):** `2026-12-22T02:21:58.733009+00:00`
- **Status:** **`PASS_WITH_WARNINGS`**
- **HEAD:** `968c889ef0cb68bc3a49e2ef1e0099ec2517cbe4` (`src/ontograph` tree: `7d00fdef65f181aebf070a9f5c21776a31117395`)
- **Release Package:** `data/phase03/release_OntoGraph_20K_graphs_v1` (`198.83 MB` compressed shards)
- **Original Artifacts Untouched:** `data/phase03/full_generation`

## Counts & Integrity
- Train: **`13,227 / 13,277`** (`50` unresolved)
- Validation: **`1,951 / 1,955`** (`4` unresolved)
- Total valid: **`15,178 / 15,232`** (`99.65%`)
- Held-out test (`1,892` eligible): **isolated, untouched**
- Bad shards / Dup IDs / Audit errors: **`0` / `0` / `0`**
- Train-val overlap (ID / Owner / Family): **`0` / `0` / `0`**
- Secret token hits: **`0`**

## Key Warnings
- 54 eligible cases unresolved/excluded ({'upstream_repo_http_404_unavailable': 22, 'open_mercato_scale_limit_31k_files': 20, 'phase1_security_backslash_in_fixture_path': 5, 'monorepo_watchdog_timeout_300s': 4, 'protected_anchors_exceed_512_node_cap': 2, 'phase1_fts_surrogate_unicode': 1})
- 99 recovered pilot graphs originated in 07ee4a2/efe6f3d (src/ontograph tree identical)
- license_commit_verified=False on 12685 cases
- constant features across corpus: ['16:sem_t1_score', '17:sem_t1_recip_rank', '18:sem_t1_available', '19:sem_t2_score', '20:sem_t2_recip_rank', '21:sem_t2_available', '39:cochange_prebase_score']
- inner shard metadata.json files retain local artifact_dir paths; 0 secret tokens detected
