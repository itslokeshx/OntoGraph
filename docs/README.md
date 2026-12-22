# OntoGraph Documentation Index

## Start Here
- [`../README.md`](../README.md) — End-user installation, quick start, MCP tools, and CLI cheat sheet.
- [`TECHNICAL_OVERVIEW.md`](TECHNICAL_OVERVIEW.md) — Full architecture, technology stack, schema, benchmarks, validation gates (`G1`–`G5`), phase-by-phase progress, limitations, and repository layout.

## MCP & Agent Integration
- [`mcp/README.md`](mcp/README.md) — Universal client compatibility matrix and honest verification labels.
- [`mcp/clients.md`](mcp/clients.md) — Setup snippets for all 13 client config generators.
- [`mcp/AGENT_INSTRUCTIONS.md`](mcp/AGENT_INSTRUCTIONS.md) — Optional `AGENTS.md` / `CLAUDE.md` guidance snippet.

## Release & Licensing
- [`release/release_notes_v0.1.0.md`](release/release_notes_v0.1.0.md) — `0.1.0rc1` highlights and dependency license inventory.
- [`release/licensing_review.md`](release/licensing_review.md) — MIT license adoption, dataset compliance findings, and model redistribution notes.
- [`release/model_provenance.md`](release/model_provenance.md) — Production model bundle digests and verification rules.

## Website & Design System
- [`../website/README.md`](../website/README.md) — Static Astro website local dev, demo-data export, and Vercel deployment guide.
- [`design/DESIGN_SYSTEM.md`](design/DESIGN_SYSTEM.md) · [`design/INTERACTION_GUIDELINES.md`](design/INTERACTION_GUIDELINES.md) · [`design/EFFECTS_ARCHITECTURE.md`](design/EFFECTS_ARCHITECTURE.md) — Visual tokens, motion rules, and WebGL/effect architecture.
- [`design/DESIGN_RESEARCH.md`](design/DESIGN_RESEARCH.md) · [`design/DX_IMPLEMENTATION_PLAN.md`](design/DX_IMPLEMENTATION_PLAN.md) — Design research notes and DX rollout plan.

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

## Phase 1 Details, Blueprints & Research
- [`architecture.md`](architecture.md) · [`phase01.md`](phase01.md) — Phase 1 subsystem notes.
- [`blueprints/v1-final-architecture.pdf`](blueprints/v1-final-architecture.pdf) — **Binding v1 engineering specification** (27 pp.).
- [`plan/implementation-plan.html`](plan/implementation-plan.html) — Interactive 21-day sprint, 5-phase checklist.
- [`research/ontograph-research.pdf`](research/ontograph-research.pdf) — Foundational research investigation (71 pp.).
- [`blueprints/v1-blueprint-chatgpt.pdf`](blueprints/v1-blueprint-chatgpt.pdf) · [`blueprints/v1-blueprint-gemini.pdf`](blueprints/v1-blueprint-gemini.pdf) — Earlier reference blueprints.
