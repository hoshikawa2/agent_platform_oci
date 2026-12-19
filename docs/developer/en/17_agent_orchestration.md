# 17 — Hierarchical agent orchestration

## Motivation and responsibilities
A business orchestrator decides **which agent** executes a request, applies policies before and after delegation, and maintains continuity. It avoids embedding business rules in the Agent Gateway, duplicating routing in channels, or building a monolithic agent with every tool and prompt. Specialists can have independent teams, configurations and deployments. It is neither a new gateway nor a replacement for the local supervisor.

| Component | Responsibility |
|---|---|
| Channel Gateway | Ingress, normalization/proxy and transport to the orchestrator. |
| OrchestratorWorkflow | Domain selection, continuity, delegation and input/output policies. |
| Agent Gateway / Global Supervisor | Resolve agent_id in the registry, forward and check readiness. |
| AgentWorkflow / local supervisor | Resolve intents, tools, RAG, confirmation and transactions within the child. |
| MCP Gateway / MCP Server | Authorize and execute tools, not delegation decisions. |

## Visual architecture
![Lab architecture](../../../Tuning-Performance/Orchestrator_Agent/diagrams/architecture.svg)

Frontend (8080) calls Channel Gateway (7000), then orchestrator (8003), which calls the native Agent Gateway API (8010). Both telecom_contas and retail_orders share the original backend (8000). The backend calls MCP Gateway (8300), then Telecom (8100) or Retail (8200) simulators. Responses travel in reverse. Do not register the orchestrator in its downstream registry.

## Use cases
| Case | Benefit | Current scope |
|---|---|---|
| Unified telecom/retail service | Hide specialist topology from channels | Implemented |
| Billing, offers and support triage | Central ingress policy | Add profiles and registry entries |
| Concierge with persona, benefits and service | Custom pre/post processing | Node extension, not included |
| Multi-specialist process or distributed Saga | Dependency and compensation coordination | Future extension, not implemented |

For simple domain forwarding use Agent Gateway directly. For subagents sharing a workflow lifecycle consider local composition (chapter 16). An orchestrator adds a network hop and checkpoint; use it for cross-domain business policy.

## Implementation and source walkthrough
The template is an independent ASGI application derived from the canonical backend. `app/main.py` imports `OrchestratorWorkflow as AgentWorkflow`, retaining the backend API and lifecycle. No generated copies or core changes. Paths below are relative to the lab.

| Symbol | Operation and rationale |
|---|---|
| `orchestrator.py::normalized` | casefold, NFKD and removal of combining marks for accent/case independent matching. |
| `load_policy` | Reads ORCHESTRATOR_POLICY or config/orchestrator.yaml; rejects empty allowlist, invalid IDs, orchestrator and unknown mode. |
| `matching_targets` | Word-boundary regex with normalized terms; returns all candidates. |
| `select_target` | Prefers a valid active binding; otherwise requires exactly one candidate. Ambiguity does not invoke tools. |
| `child_session` | SHA-256 of conversation_key and target with delegated- prefix; stable pair without reusing parent session. |
| `AgentGatewayClient.__init__` | Fixed environment URL, default 150 s timeout, optional Bearer token and injectable test transport. |
| `AgentGatewayClient.invoke_agent` | Validates target, derives session and message ID, filters context, checks readiness, posts and verifies text and metadata.agent_id. No automatic POST retry. |
| `OrchestratorState` | Extends AgentState with delegated_agent, delegation_status, delegation_message_id and delegation_answer. |
| `OrchestratorWorkflow._build_graph` | Registers nodes and edges, reuses guardrails, memory, judge and persistence; compiles with framework checkpointer. |
| `select_agent` | Detects last-message replay; deterministic selection; hybrid calls supervisor only without matches or binding and accepts allowlisted IDs only. Failure or ambiguity clarifies. |
| `invoke_agent` | Calls client; handled failures mark uncertain and warn against repetition; success marks returned; emits orchestrator.delegation. |
| `ainvoke` | Resets turn-local response, guardrail and judge fields while preserving binding and replay fields in checkpoint. |

### Graph and states
```text
START -> input_guardrails -> load_long_term_memory -> select_agent
            | blocked                                 | selected
            |                                         v
            |                                    invoke_agent
            |                                         |
            +----------> output_guardrails <----------+
                              ^ (clarification/replay also arrive here)
                              |
                         select_agent (skip)
output_guardrails -> judge -> persist_long_term_memory -> persist -> END
                  -> persist -> END (blocked)
```
`selected` permits invocation; `returned` means validated text, not business commit; `uncertain` means unconfirmed outcome; `clarification` avoids invocation; `replay` reuses the last stored answer or uncertainty message. Replay covers only the last ID in the checkpoint, not durable idempotency or exactly-once. Binding persists even after child completion; a new session is needed to change domain. No fan-out, multi-intent queue or automatic rebind.

## Integration contract
`GET /agents/{target}/readiness` must return `ready: true`; then `POST /gateway/message` with channel web, tenant_id from state, explicit agent_id and payload. The client sends sanitized_input as message, derived session_id/session_key, message_id hash of session and original ID, user_id and filtered business_context (customer_key, contract_key, account_key, resource_key, interaction_key and new session_key). Metadata contains parent_message_id and delegation_source. It does not copy history, confirmation, transaction or arbitrary metadata. Response must contain nonempty text and matching metadata.agent_id. Only text is returned; structured protocols, events and streaming are not propagated by this template. Readiness does not guarantee POST success.

## Configuration and customization
```yaml
mode: deterministic
targets:
  telecom_contas:
    description: Faturas, pagamentos, planos e serviços de telecom.
    keywords: [fatura, conta, boleto, pagamento, plano, internet, telecom, serviço]
  retail_orders:
    description: Pedidos, entrega, troca e devolução de varejo.
    keywords: [pedido, entrega, rastreio, compra, troca, devolução, garantia, varejo]
```
```yaml
default_backend: shared_backend
backends:
  shared_backend:
    url: http://127.0.0.1:8000
    default_agent_id: telecom_contas
    agent_ids: [telecom_contas, retail_orders]
    readiness_path: /ready
    domains: [telecom, retail]
    keywords: [fatura, conta, plano, pedido, entrega, troca]
```
Edit `config/orchestrator.yaml` for policy, `config/backends.yaml` for registry, `app/orchestrator_graph.py` for business nodes, `app/orchestrator.py` for HTTP contract, `config/agents.yaml` for the orchestrator profile and `llm_profiles.yaml` for supervisor model. Registry and allowlist must agree. Register new profiles in the child backend, not just policy. Add pre/post nodes and edges while preserving guardrails and persistence; never invoke before input validation. Use deterministic mode for known paths and hybrid only for semantic gaps. Never use an LLM to decide authorization.

## Run and test from scratch
[Full tutorial: installation, eight services, frontend and smoke test](../../../Tuning-Performance/Orchestrator_Agent/README.md).

```bash
bash Tuning-Performance/Orchestrator_Agent/scripts/start.sh
python Tuning-Performance/Orchestrator_Agent/scripts/smoke.py
python -m pytest -q Tuning-Performance/Orchestrator_Agent/tests
```

Use separate sessions for “Quero consultar minha fatura” and “Quero rastrear meu pedido”. Test “fatura e pedido” and “Olá” in fresh sessions (clarification in deterministic mode), short follow-up in bound session, replay and unavailability. Inspect MCP logs to confirm actual execution. Mock output does not prove tool execution. Integrated execution was not run in this documentation revision.

## Production practices and limitations
- Authorize tenant, user and target at each boundary; use TLS, service token, ACL and trusted registry. Local allowlist is not authorization. Never propagate parent transaction state or confirmation to the child.
- MCP_GATEWAY_AGENT_ID is process-wide; the lab shares technical identity. For profile ACLs use separate processes or implement secure per-call identity.
- Budget end-to-end latency: 150 s HTTP timeout is per operation, not a total deadline; readiness plus POST may exceed channel timeout. Add total deadline, cancellation and circuit breaker in production.
- Do not repeat POST after timeout without checking state; implement durable idempotency, reconciliation and tenant/session/message correlation. orchestrator.delegation records target, status and IDs, not proof of commit.
- Protect checkpoints and personal data; test isolation and concurrency. Design explicit contracts before adding domain switching, aggregation, streaming, distributed confirmation or compensation.

## References
- [Feature 19](../../features/en/19_agent_orchestration.md)
- [Gateway](05_agent_gateway_mcp_gateway_and_auth.md)
- [Multi-agent / multiagente](16_multi_agent_composition_and_lifecycle.md)
- [Source: workflow](../../../Tuning-Performance/Orchestrator_Agent/app/orchestrator_graph.py) · [Source: client](../../../Tuning-Performance/Orchestrator_Agent/app/orchestrator.py)
