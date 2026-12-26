# OntoGraph Model Card — `compact_typed_s42_full_v1`

- **Model ID:** `compact_typed_s42_full_v1`
- **Architecture:** `RelGATv2Reranker` (`compact`, 2 layers, hidden 64, 4 heads)
- **Parameters:** `126,151` (`float32`, Pure-NumPy/SciPy CPU, zero PyTorch)
- **Input schema:** Frozen `features-v1` (40 dims)
  `1347d8e6ea62edae0af02394c5b8e55cfff2b26488c85db3ce6ce3fb95552bb2`
- **Ontology:** `OGCSR v1` (6 node kinds, 18 directional relations)
  `9e4fbd6ff8a04394a55fc75d82e427ba8aed631e9998970db72043affbed1ebc`
- **Training provenance:** Commit `ddcfaf36e4d2451731d166d799b989f1b950115d`,
  dataset `c48d1f6c8771c38b3717c037f9575b109b7522cbae59ad2210b5516e29a8ecb1`,
  seed `42`, best epoch `20`.
- **Held-out eval (`n = 1,892`, 912 repo families, seed 42):**
  `nDCG@10 = 0.6116`, `MRR = 0.6345`, `Hit@10 = 0.8916`
  (vs `graph_assisted_c1` `0.5490` / `0.5717` / `0.8462` and
  `mlp_control` `0.6013` / `0.6262` / `0.8795`).
- **Intended use:** Candidate-file reranking on vague bug-localization and
  diagnostic queries inside local OntoGraph MCP sessions (not exact lookups).
- **Limitations:** Single seed (`42`); weights contain derived float32 numerical
  parameters only (no raw source code, issue text, URLs, or credentials).
