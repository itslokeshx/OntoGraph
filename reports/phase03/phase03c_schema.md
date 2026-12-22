# OntoGraph Phase 3C — Feature & Graph Schema Specification

- **Feature Schema Version:** `features-v1` (`FEATURE_DIM=40`)
- **Feature Schema Digest:** `1347d8e6ea62edae0af02394c5b8e55cfff2b26488c85db3ce6ce3fb95552bb2`
- **Ontology Schema Hash:** `9e4fbd6ff8a04394a55fc75d82e427ba8aed631e9998970db72043affbed1ebc` (`18` directional relations)
- **Graph Caps:** `MAX_PROJECTION_NODES=512`, `MAX_PROJECTION_EDGES=8192`
- **Serialization:** Pickle-free NumPy `.npz` (`allow_pickle=False`) + JSON inside `.tar.gz` shards
- **Embeddings / Co-change:** Bulk embeddings disabled; `cochange_verified_prebase=False`

## Per-Case Archive Layout (`<instance_id>/`)
1. `features.npz`:
   - `features` `(N, 40)` `float32` — ordered candidate-file feature matrix (slots `0..39`).
   - `file_ids` `(N,)` `int64` — Phase 1 snapshot file IDs aligned with rows `0..N-1`.
   - `node_db_ids` `(M,)` `int64` — dense graph node DB IDs (`M <= 512`).
   - `node_kinds` `(M,)` `int8` — node kind enum distinguishing file vs context nodes.
   - `file_mask` `(M,)` `int8` — `1` for file nodes, `0` for context nodes.
   - `selected_file_ids` `(F,)` `int64` — file IDs for the `F` file nodes (`file_mask == 1`).
   - `node_file_ids` `(M,)` `int64` — owning file ID per graph node.
   - `edge_src` `(E,)` `int32`, `edge_dst` `(E,)` `int32` — directed endpoints (`0 <= idx < M`, `E <= 8192`).
   - `edge_rel` `(E,)` `int8` — directional relation ID (`0..17`).
   - `edge_conf` `(E,)` `float32` — finite edge confidence in `[0, 1]`.
2. `alignment_and_labels.npz` (ground-truth kept strictly separate from retrieval inputs):
   - `cand_to_proj_node` `(N,)` `int32` — candidate row → dense graph node index (`-1` if truncated).
   - `node_to_cand_idx` `(M,)` `int32` — graph node index → candidate row (`-1` for context/non-cand).
   - `gt_cand_label` `(N,)` `int8` — post-hoc binary gold label on candidates.
   - `gt_node_label` `(M,)` `int8` — post-hoc binary gold label on file nodes.
3. `features.manifest.json` — `schema_version`, `schema_digest`, `paths`, `file_ids`, `node_keys`, `selected_file_ids`, `include_reverse_edges`, `cochange_verified_prebase`, truncation counts.
4. `metadata.json` — provenance (`canonical_repo`, `base_commit`, `split`, `license`, `statement_origin`), `request_fields_sent=["query_text"]`, `ground_truth_post_hoc`, `bm25_baseline`, `determinism`, `validation`, timings & resource telemetry.

## 18 Directional Relations
| ID | Name | Reverse ID |
| ---: | --- | ---: |
| 0 | `CONTAINS` | 9 |
| 1 | `IMPORTS` | 10 |
| 2 | `CALLS` | 11 |
| 3 | `INHERITS` | 12 |
| 4 | `UI_LINK` | 13 |
| 5 | `HTTP_LINK` | 14 |
| 6 | `ACCESSES_DATA` | 15 |
| 7 | `TESTS` | 16 |
| 8 | `CO_CHANGE` | 17 |
| 9 | `REV_CONTAINS` | 0 |
| 10 | `REV_IMPORTS` | 1 |
| 11 | `REV_CALLS` | 2 |
| 12 | `REV_INHERITS` | 3 |
| 13 | `REV_UI_LINK` | 4 |
| 14 | `REV_HTTP_LINK` | 5 |
| 15 | `REV_ACCESSES_DATA` | 6 |
| 16 | `REV_TESTS` | 7 |
| 17 | `REV_CO_CHANGE` | 8 |

## 40 Ordered Feature Slots (`features-v1`)
| Slot | Name | Group | Transform | Null Rule | Range | Source |
| ---: | --- | --- | --- | --- | --- | --- |
| 0 | `bm25_raw_neg_norm` | lexical | `min_max_pool` | `0.0` | `[0.0, 1.0]` | `fts5` |
| 1 | `bm25_recip_rank` | lexical | `1/(10+rank)` | `0.0` | `[0.0, 1.0]` | `fts5` |
| 2 | `bm25_margin_top1` | lexical | `max_minus_self` | `1.0` | `[0.0, 1.0]` | `fts5` |
| 3 | `path_field_hit` | lexical | `binary` | `0.0` | `[0.0, 1.0]` | `fts5_fields` |
| 4 | `ident_field_hit` | lexical | `binary` | `0.0` | `[0.0, 1.0]` | `fts5_fields` |
| 5 | `literal_field_hit` | lexical | `binary` | `0.0` | `[0.0, 1.0]` | `fts5_fields` |
| 6 | `body_field_hit` | lexical | `binary` | `0.0` | `[0.0, 1.0]` | `fts5_fields` |
| 7 | `query_term_coverage` | lexical | `ratio` | `0.0` | `[0.0, 1.0]` | `lexical_match` |
| 8 | `is_direct_anchor` | exact | `binary` | `0.0` | `[0.0, 1.0]` | `channel_a` |
| 9 | `is_stack_frame` | exact | `binary` | `0.0` | `[0.0, 1.0]` | `diagnostics` |
| 10 | `is_explicit_path` | exact | `binary` | `0.0` | `[0.0, 1.0]` | `channel_a` |
| 11 | `is_exact_symbol` | exact | `binary` | `0.0` | `[0.0, 1.0]` | `channel_a` |
| 12 | `is_exact_route` | exact | `binary` | `0.0` | `[0.0, 1.0]` | `channel_a` |
| 13 | `is_literal_anchor` | exact | `binary` | `0.0` | `[0.0, 1.0]` | `channel_a` |
| 14 | `anchor_ambiguous` | exact | `binary` | `0.0` | `[0.0, 1.0]` | `channel_a` |
| 15 | `log_frame_count_norm` | exact | `log1p/log1p(16)` | `0.0` | `[0.0, 1.0]` | `diagnostics` |
| 16 | `sem_t1_score` | semantic | `cosine_clip` | `0.0` | `[-1.0, 1.0]` | `encoder_t1` |
| 17 | `sem_t1_recip_rank` | semantic | `1/(10+rank)` | `0.0` | `[0.0, 1.0]` | `encoder_t1` |
| 18 | `sem_t1_available` | semantic | `binary` | `0.0` | `[0.0, 1.0]` | `encoder_t1` |
| 19 | `sem_t2_score` | semantic | `cosine_clip` | `0.0` | `[-1.0, 1.0]` | `encoder_t2` |
| 20 | `sem_t2_recip_rank` | semantic | `1/(10+rank)` | `0.0` | `[0.0, 1.0]` | `encoder_t2` |
| 21 | `sem_t2_available` | semantic | `binary` | `0.0` | `[0.0, 1.0]` | `encoder_t2` |
| 22 | `in_projected_graph` | graph | `binary` | `0.0` | `[0.0, 1.0]` | `projection` |
| 23 | `graph_discovered` | graph | `binary` | `0.0` | `[0.0, 1.0]` | `channel_c` |
| 24 | `graph_hop_inv` | graph | `1/(1+hop)` | `0.0` | `[0.0, 1.0]` | `channel_c` |
| 25 | `graph_dampened_score` | graph | `clip01` | `0.0` | `[0.0, 1.0]` | `ogcsr_v1` |
| 26 | `graph_out_deg_log` | graph | `log1p/log1p(256)` | `0.0` | `[0.0, 1.0]` | `ogcsr_v1` |
| 27 | `graph_in_deg_log` | graph | `log1p/log1p(256)` | `0.0` | `[0.0, 1.0]` | `ogcsr_v1` |
| 28 | `graph_total_deg_log` | graph | `log1p/log1p(512)` | `0.0` | `[0.0, 1.0]` | `ogcsr_v1` |
| 29 | `rel_calls_touch` | graph | `binary` | `0.0` | `[0.0, 1.0]` | `ogcsr_v1` |
| 30 | `rel_http_ui_touch` | graph | `binary` | `0.0` | `[0.0, 1.0]` | `ogcsr_v1` |
| 31 | `rel_import_data_touch` | graph | `binary` | `0.0` | `[0.0, 1.0]` | `ogcsr_v1` |
| 32 | `log_file_size_norm` | file | `log1p/log1p(1e6)` | `0.0` | `[0.0, 1.0]` | `files_tbl` |
| 33 | `is_parsed_ok` | file | `binary` | `0.0` | `[0.0, 1.0]` | `files_tbl` |
| 34 | `is_partial_parse` | file | `binary` | `0.0` | `[0.0, 1.0]` | `files_tbl` |
| 35 | `is_test_file` | file | `binary` | `0.0` | `[0.0, 1.0]` | `path_policy` |
| 36 | `is_doc_file` | file | `binary` | `0.0` | `[0.0, 1.0]` | `path_policy` |
| 37 | `is_vendor_example` | file | `binary` | `0.0` | `[0.0, 1.0]` | `path_policy` |
| 38 | `channel_count_norm` | meta | `ratio` | `0.0` | `[0.0, 1.0]` | `union_pool` |
| 39 | `cochange_prebase_score` | history | `clip01` | `0.0` | `[0.0, 1.0]` | `prebase_git` |
