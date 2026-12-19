# 19 — Hierarchical agent orchestration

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

## Behavior and limits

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


- Authorize tenant, user and target at each boundary; use TLS, service token, ACL and trusted registry. Local allowlist is not authorization. Never propagate parent transaction state or confirmation to the child.
- MCP_GATEWAY_AGENT_ID is process-wide; the lab shares technical identity. For profile ACLs use separate processes or implement secure per-call identity.
- Budget end-to-end latency: 150 s HTTP timeout is per operation, not a total deadline; readiness plus POST may exceed channel timeout. Add total deadline, cancellation and circuit breaker in production.
- Do not repeat POST after timeout without checking state; implement durable idempotency, reconciliation and tenant/session/message correlation. orchestrator.delegation records target, status and IDs, not proof of commit.
- Protect checkpoints and personal data; test isolation and concurrency. Design explicit contracts before adding domain switching, aggregation, streaming, distributed confirmation or compensation.


### Hybrid routing

Set `mode: hybrid` in `config/orchestrator.yaml` and configure `supervisor` in the orchestrator's `llm_profiles.yaml`. The LLM is called only without binding or keyword matches; multiple matches clarify. The response must be an allowlisted ID. See Developer Guide chapter 17 for complete YAML, decision flow, provider configuration, tests and workflow customization.

## Implementation and tests
- [Developer 17](../../developer/en/17_agent_orchestration.md)
- [Lab](../../../Tuning-Performance/Orchestrator_Agent/README.md)
