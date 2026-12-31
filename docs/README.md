# OntoGraph Documentation Index

## Start Here
- [`../README.md`](../README.md) — Concise overview, 2-step `uv` setup, compact MCP toolset, and calibrated results (published `ontograph-mcp==2.1.0` + current `main`).
- [`../CHANGELOG.md`](../CHANGELOG.md) — Release notes for `2.0.0`, `2.1.0`, and post-`2.1.0` `main` changes.
- [`TECHNICAL_OVERVIEW.md`](TECHNICAL_OVERVIEW.md) — Complete A–Z technical breakdown: stack, architecture, Pure-NumPy inference, context compiler, Phase P–P.3 isolation/classification/packing, ontology, `features-v1`, datasets, held-out & live benchmarks, limitations, and repo layout.
- [`DATASET_AND_TRAINING.md`](DATASET_AND_TRAINING.md) — Complete `OntoGraph-20K` v1.1 dataset documentation ([Hugging Face](https://huggingface.co/datasets/itslokeshx/OntoGraph-20K)), graph generation, `compact_gnn` training setup, held-out evaluation, and provenance.

## MCP & Agent Integration
- [`mcp/README.md`](mcp/README.md) — Universal client compatibility matrix and honest verification labels.
- [`mcp/clients.md`](mcp/clients.md) — Setup snippets for all 13 client config generators (`compact` / `full`, `markdown`, `--install-rules`).
- [`mcp/AGENT_INSTRUCTIONS.md`](mcp/AGENT_INSTRUCTIONS.md) — Optional marked rules snippet (`--install-rules`).

## Verified Reports & Live Results
- [`../reports/phase_p3/acceptance_report.md`](../reports/phase_p3/acceptance_report.md) — Phase P.3 acceptance scorecard (`PARTIAL`), verified session isolation, universal source classifier, and post-merge `results/` summary.
- [`../reports/phase_p3/generalization_report.md`](../reports/phase_p3/generalization_report.md) — Phase P.3 controlled `V0`–`V7` multi-language ablations (7 repos, 5 languages, zero-overlap Java).
- [`../reports/phase_p2/acceptance_report.md`](../reports/phase_p2/acceptance_report.md) — Phase P.2 direct MCP exposure vs Code Mode and unseen `fastapi/typer` validation.
- [`../reports/phase08/final_release_checklist.md`](../reports/phase08/final_release_checklist.md) — `ontograph-mcp` V2 release readiness, Phase J/K live OpenCode evaluations, and security gates.
- [`../reports/phase07_universal/phase07_final_report.md`](../reports/phase07_universal/phase07_final_report.md) — Phase 7 Universal Token Compiler & 3-scale live headless `agy` A/B results.
- [`../reports/phase06_research/frontier_upgrade_final_report.md`](../reports/phase06_research/frontier_upgrade_final_report.md) — Phase 6 Pure-NumPy `compact_gnn`, 50K fast sync, `poly10k` calls, and `R0`/`R1` ablations.
- [`../reports/phase03/test_final_evaluation.md`](../reports/phase03/test_final_evaluation.md) — Frozen held-out bug-localization benchmark (`n = 1,892`, seed `42`).
- [`../results/`](../results/) — Archived paired live OpenCode (`openai/gpt-6-luna (medium)`) session JSON receipts (`drizzle-orm`, `memos`, `mealine`).

## Release & Licensing
- [`release/release_notes_v1.0.0.md`](release/release_notes_v1.0.0.md) — `1.0.0` release highlights and scope notes.
- [`release/release_notes_v0.1.0.md`](release/release_notes_v0.1.0.md) — Historical `0.1.0rc1` Phase 4G release notes and dependency license inventory.
- [`release/licensing_review.md`](release/licensing_review.md) — MIT license adoption, dataset compliance findings, and model redistribution notes.
- [`release/model_provenance.md`](release/model_provenance.md) — Production model bundle digests and verification rules.

## Website & Design System
- [`../website/README.md`](../website/README.md) — Static Astro website local dev, demo-data export, and Vercel deployment guide.
- [`design/DESIGN_SYSTEM.md`](design/DESIGN_SYSTEM.md) · [`design/INTERACTION_GUIDELINES.md`](design/INTERACTION_GUIDELINES.md) · [`design/EFFECTS_ARCHITECTURE.md`](design/EFFECTS_ARCHITECTURE.md) — Visual tokens, motion rules, and WebGL/effect architecture.

## Contracts, ADRs & Security
- [`adr/README.md`](adr/README.md) — Architecture Decision Records (`A1`–`A9`).
- [`security/threat_model.md`](security/threat_model.md) — Local-first security boundaries and threat model.
- [`contracts/phase01_api_and_schema.md`](contracts/phase01_api_and_schema.md) — Phase 1 API and storage schema.
- [`contracts/phase04a_inference.md`](contracts/phase04a_inference.md) — Phase 4A local CPU inference.
- [`contracts/phase04b_input_processing.md`](contracts/phase04b_input_processing.md) — Phase 4B diagnostic distillation & redaction.
- [`contracts/phase04c_codebase_intelligence.md`](contracts/phase04c_codebase_intelligence.md) — Phase 4C general codebase intelligence.
- [`contracts/phase04d_context_packing.md`](contracts/phase04d_context_packing.md) — Phase 4D `ontograph-pack-v1` budget packing.
- [`contracts/phase04e_mcp.md`](contracts/phase04e_mcp.md) — Phase 4E MCP server contract.
- [`contracts/phase04f_production_hardening.md`](contracts/phase04f_production_hardening.md) — Phase 4F security & scalability hardening.
- [`contracts/phase04g_release.md`](contracts/phase04g_release.md) — Phase 4G release readiness boundaries.

## Blueprints & Research
- [`blueprints/v1-final-architecture.pdf`](blueprints/v1-final-architecture.pdf) — Binding v1 engineering specification (27 pp.).
- [`research/ontograph-research.pdf`](research/ontograph-research.pdf) — Foundational research investigation (71 pp.).
