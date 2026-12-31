# Phase P.3 — Live Benchmark Protocol (Manual Execution Guide)

Under **Option B**, live `openai/gpt-6-luna` (Medium) benchmark trials were **not** executed automatically in order to conserve user API quota. All isolated sibling benchmark workspaces have been provisioned and verified for clean manual execution without confounds.

## 1. Isolated Sibling Workspaces (Zero Ancestor `AGENTS.md` Confound)

All three workspaces are clean clones of `usememos/memos` at exact commit `2f20b8d2c69dcdf4d52ca38eeb8afeee3dda84a5` placed directly under `/home/loki/` (strictly outside `/home/loki/Code/OntoGraph/` so `/home/loki/Code/OntoGraph/AGENTS.md` is never inherited):

| Arm | Directory | `AGENTS.md` Bytes | OntoGraph MCP | OpenCode Plugin | Index Status |
| --- | --- | ---: | --- | --- | --- |
| **Native Baseline** | `/home/loki/memos-native` | `14,610 B` | None | None | N/A |
| **Phase P.3 Guided** | `/home/loki/memos-ontograph` | `15,010 B` (`+400 B` rules) | `.venv/bin/ontograph` (`codemode: false`, `compact`, `markdown`, `auto`) | `.opencode/plugins/ontograph.js` | `gen:1:255bf3b53cc5` (`1,512` files, `0` errors) |
| **Phase P.3 Unguided** | `/home/loki/memos-ontograph-unguided` | `14,610 B` (**byte-identical** to Native) | `.venv/bin/ontograph` (`codemode: false`, `compact`, `markdown`, `auto`) | `.opencode/plugins/ontograph.js` | `gen:1:255bf3b53cc5` (`1,512` files, `0` errors) |

## 2. Pre-Flight Verification Checklist (Run Before Trials)

1. Confirm OpenCode model & reasoning settings are identical across all arms: **`openai/gpt-6-luna`**, reasoning **`medium`**.
2. Launch OpenCode **from inside the target workspace directory** (never from `/home/loki/Code/OntoGraph/Testing/`):
   - Native: `cd /home/loki/memos-native && opencode`
   - Guided: `cd /home/loki/memos-ontograph && opencode`
   - Unguided: `cd /home/loki/memos-ontograph-unguided && opencode`
3. Verify resolved config layers (`opencode debug config | tail -n 30`) show:
   - `memos-native`: zero OntoGraph MCP server, zero OntoGraph plugin.
   - `memos-ontograph` / `memos-ontograph-unguided`: `/home/loki/Code/OntoGraph/.venv/bin/ontograph`, `--workspace /home/loki/memos-ontograph*`, `codemode: false`, `.opencode/plugins/ontograph.js`.
4. Confirm global production install remains untouched: `/home/loki/.local/bin/ontograph --version` -> `ontograph 2.1.0 (ontograph-mcp==2.1.0)`.
5. Run trials **sequentially** (never launch 4 concurrent OpenCode sessions within 6 seconds, which inflated Phase P.2 wall-clock latency to `187.6s` via shared rate-limit/service queuing).

## 3. Frozen Prompts & Counterbalanced Execution Order

### Frozen Task Prompt (Unguided & Native — Identical Verbatim)
> Investigate the public OAuth2 provider configuration and SSO sign-in failure in this repository. Identify all root causes across the frontend settings/dialog, API validation/persistence, and OAuth2 provider sign-in flow, citing exact file paths, symbols, and line numbers. Do not modify files.

### Frozen Task Prompt (Guided — Minimal Product Directive Only)
> Use OntoGraph to investigate. Investigate the public OAuth2 provider configuration and SSO sign-in failure in this repository. Identify all root causes across the frontend settings/dialog, API validation/persistence, and OAuth2 provider sign-in flow, citing exact file paths, symbols, and line numbers. Do not modify files.

### Counterbalanced Pilot Schedule (3+3+3 Pilot, Expand to 5+5+5 If Verified)
1. Trial 1: `Native` -> `P.3 Guided` -> `P.3 Unguided`
2. Trial 2: `P.3 Guided` -> `P.3 Unguided` -> `Native`
3. Trial 3: `P.3 Unguided` -> `Native` -> `P.3 Guided`
- Start every trial in a **brand-new OpenCode session** (keep the persistent OpenCode daemon running to validate zero cross-session `"Already in context"` in real production operation!).
- Record whether provider prompt cache is cold (first call of a block) or warm.

## 4. Frozen Correctness & Completeness Rubric (5/5 Findings)

Score each trial independently on all 5 verified root-cause findings:
1. **Frontend dialog validation (`web/src/components/CreateIdentityProviderDialog.tsx`):** `allowConfirmAction` / form submission requires non-empty `clientSecret` even for public OAuth2/PKCE providers.
2. **Backend IDP API validation (`server/api/idp_service.go`):** `CreateIdentityProvider` / `UpdateIdentityProvider` validation & update handling for `clientSecret` / OAuth2 config.
3. **OAuth2 provider initialization (`provider/idp/oauth2/oauth2.go`):** `NewIdentityProvider` / `ExchangeToken` handling of empty `clientSecret` and token exchange.
4. **SSO sign-in caller (`server/api/auth_service_sso.go`):** `resolveSSOIdentity` / `SignInWithSSO` calling into `oauth2.NewIdentityProvider` and `ExchangeToken`.
5. **Supporting frontend display/callback handling (`web/src/components/Settings/SSOSection.tsx` / `web/src/utils/oauth.ts`).**

## 5. Receipt Export & Reporting Rules

- Export every single session JSON (`opencode export <session-id>`) into:
  - `results/memos_p3/native/`
  - `results/memos_p3/guided/`
  - `results/memos_p3/unguided/`
- **Never exclude slow, failed, timed-out, or token-expensive trials.**
- Report Guided and Unguided results separately against Native on:
  - Provider-reported total tokens (`info.tokens` & `sum(msg)`), fresh input tokens, cached input tokens, output + reasoning tokens
  - Total tokens per correctly solved (`5/5`) task
  - Model request count, MCP call count, native read count, `force=true` count, false `"Already in context"` count
  - Requests to obtain all critical causal excerpts, and end-to-end wall-clock + LLM latency
- Re-evaluate acceptance gate (`>= 40%` aggregate total token reduction vs Native, `>= 40%` fresh input reduction, `>= 20%` lower median latency, equivalent/better correctness) and update `reports/phase_p3/live_benchmark_results.json` and `reports/phase_p3/acceptance_report.md` only after real live receipts are collected.
