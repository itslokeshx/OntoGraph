# Phase R — Production Model Loading & Routing Verification

- **Deterministic trusted precedence (`resolve_compact_gnn_bundle_source` in [config.py](file:///home/loki/Code/OntoGraph/src/ontograph/inference/config.py)):**
  1. `config.compact_gnn_bundle_dir` (`explicit_bundle_override`)
  2. `ONTOGRAPH_COMPACT_GNN_MODEL_DIR` (`env_bundle_override`)
  3. `config.model_root` (`explicit_model_root`)
  4. `ONTOGRAPH_MODELS_DIR` (`env_model_root`)
  5. Trusted user-provisioned directory (`ONTOGRAPH_HOME/models`, `%LOCALAPPDATA%\ontograph\models`, `~/.local/share/ontograph/models`) only when `compact_typed_s42_full_v1/` exists
  6. Bundled production model via `importlib.resources.files("ontograph.data.models")` (`bundled_package`)
  7. Opt-in dev-only `ONTOGRAPH_ALLOW_CWD_MODELS=1` (`cwd_dev_opt_in`)
- **Security fix verified:** An untrusted repository containing `artifacts/models/compact_typed_s42_full_v1/gnn_model_manifest.json` in `cwd` **cannot** override `bundled_package` (`test_bundled_gnn_digests_and_untrusted_cwd_cannot_override` passed).
- **Independent reference verification:** When `source == "bundled_package"`, `CompactGNNRanker.load()` verifies every file against `BUNDLED_COMPACT_GNN_FILE_SHA256` inside `runtime_manager.py`, independent of the mutable manifest file.
- **Safety rules preserved:** `allow_pickle=False`, `O_NOFOLLOW`, regular-file checks, strict `float32`, finite-value checks, tensor sidecar validation, single-flight `_lock`, and zero `torch` imports on read path.
- **Routing parity:** Default `--bug-mode auto` automatically ran `compact_gnn` on vague bug localization in all 3 isolated E2E installs (`wheel`, `sdist`, `rebuilt-from-sdist`) with `degraded=false` and zero `ONTOGRAPH_MODELS_DIR` override. Existing `InferenceEngine.rank(..., mode=RankingMode.GRAPH)` fallback contract preserved for backward compatibility while `ontograph doctor --gnn` returns exit code `1` on missing/corrupt weights.
