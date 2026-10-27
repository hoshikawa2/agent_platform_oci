# English agent_template_backend — locale `en` test variant

This package is a **standalone copy** of `templates/agent_template_backend` extracted from the supplied `agent_framework_oci_a2a_frontend(1).zip` project. It is prepared to exercise English-language business prompts and routing.

## What has been changed
- Agent names, descriptions and system prefixes for both business domains.
- Primary agent LLM system prompts, user-facing tool parameter prompts, and selected configuration descriptions.
- English routing examples and extra English keywords (original Portuguese keywords are retained for backward compatibility).
- Original Python module names, API endpoints, intents, IDs, MCP tool identifiers, workflow names, transactional state names, and confirmation enum tokens (`SIM`, `NAO`, `CONTINUAR`) were intentionally **not renamed**.

## Installation
1. Extract `agent_template_backend_en.zip` and use the resulting folder in place of the template backend **in a separate test environment**.
2. Keep the existing gateway, MCP services and corresponding tool registrations available.
3. Configure **the framework's existing locale file** to `en` using your actual deployment settings. This archive does not contain the framework locale module or `en` locale file.
4. Start the backend with the commands documented by your original framework deployment.
5. Run the English test messages below, and inspect the resolved locale and final replies.

## Test messages
- `I want my invoice.` (expect billing_agent)
- `What plan am I on?` (expect product_agent)
- `Where is my order?` (expect orders_agent)
- `I want to return order 12345.` (expect support_agent and confirmation safeguards)
- `Yes, confirm.` (in the context of a pending transaction; confirm correctness of semantics)

## Known limitations / important distinctions
- This is an **English business-agent template**, not the actual `en` locale resource from your running framework. Seeing English output alone does NOT prove that locale `en` has been loaded; log/config instrumentation is still required.
- `month_name_pt` is preserved because the source config uses a Portuguese-specific parsing strategy. It may not extract English months correctly; change it only if an English strategy is implemented and registered.
- The `SIM/NAO/CONTINUAR` classification tokens are protocol values. They remain unchanged intentionally; classification prompt is written in English.
- Source archive may not match your most recently modified framework. Merge changes into your current version before production use.
- Technical documents under `docs/` and legacy internal texts may remain in Portuguese. This package is for controlled functional testing, not a certified full localization of all internal messages.

## Validation checklist
Check for evidence of (a) loading the `en` locale file, (b) resolving `en` as the effective locale, (c) applying locale policies to agent/tool/fallback/confirmation messages, and (d) responding in English even when the user switches languages. Review fallback text and MCP renderer output separately from LLM-generated replies.
