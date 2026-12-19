# 19 — Orquestração de agentes / Agent orchestration

# 19 — Orquestração hierárquica de agentes

## Motivação e responsabilidades
Um agente orquestrador é um agente de negócio que decide **quem** executa uma demanda, aplica políticas antes e depois da delegação e mantém continuidade. Existe para evitar que regras de domínio contaminem o Agent Gateway, que cada canal implemente roteamento próprio ou que um único agente concentre todas as ferramentas e prompts. A composição permite equipes, configurações e deployments independentes. Não é um novo gateway nem substitui o supervisor local.

| Componente | Responsabilidade |
|---|---|
| Channel Gateway | Ingresso, normalização/proxy e transporte; aponta ao orquestrador. |
| OrchestratorWorkflow | Seleção de domínio, continuidade, delegação e políticas de entrada/saída. |
| Agent Gateway / Global Supervisor | Resolve agent_id no catálogo, encaminha ao backend e verifica prontidão. |
| AgentWorkflow / supervisor local | Decide intents, ferramentas, RAG, confirmação e transações dentro do agente subordinado. |
| MCP Gateway / MCP Server | Autoriza e executa ferramentas; não decide a delegação. |

## Arquitetura visual
![Arquitetura do laboratório](../../Tuning-Performance/Orchestrator_Agent/diagrams/architecture.svg)

O frontend (8080) envia ao Channel Gateway (7000), que encaminha ao orquestrador (8003). Este chama a API nativa do Agent Gateway (8010). Os perfis telecom_contas e retail_orders compartilham o backend original (8000). O backend chama MCP Gateway (8300), que acessa os simuladores Telecom (8100) e Retail (8200). O retorno percorre o caminho inverso. Não há registro do orquestrador no catálogo subordinado.

## Quando utilizar
| Caso | Benefício | Escopo atual |
|---|---|---|
| Atendimento unificado telecom/varejo | Selecionar especialista sem expor a topologia ao canal | Implementado |
| Triagem de contas, ofertas e suporte | Política de entrada centralizada | Adicionar perfis e catálogo |
| Concierge com persona, benefícios e atendimento | Pré-processamento e pós-processamento próprios | Extensão de nodes; não incluída |
| Processo envolvendo vários especialistas ou Saga distribuída | Coordenação de dependências e compensações | Extensão futura; não implementada |

Se apenas precisa encaminhar por domínio, use o Agent Gateway diretamente. Se os subagentes pertencem ao mesmo workflow e compartilham o ciclo de vida, considere composição local (capítulo 16). O orquestrador adiciona uma chamada de rede e um checkpoint; justifica-se quando há política de negócio transversal.

## Comportamento e limites

```text
START -> input_guardrails -> load_long_term_memory -> select_agent
            | blocked                                 | selected
            |                                         v
            |                                    invoke_agent
            |                                         |
            +----------> output_guardrails <----------+
                              ^ (clarification/replay também chegam aqui)
                              | 
                         select_agent (skip)
output_guardrails -> judge -> persist_long_term_memory -> persist -> END
                  -> persist -> END (bloqueado)
```
`selected` autoriza a chamada; `returned` indica retorno textual validado, não commit de negócio; `uncertain` indica resultado não confirmado; `clarification` evita chamada; `replay` reutiliza a última resposta registrada (ou mensagem de incerteza). O replay é limitado ao último ID no checkpoint, não equivale a idempotência durável nem garante exactly-once. O vínculo permanece mesmo após conclusão do filho; nova sessão é necessária para mudar domínio. Não há fan-out, fila multi-intent ou rebind automático.


- Autorize tenant, usuário e alvo em cada fronteira; use TLS, token de serviço, ACL e catálogo confiável. A allowlist local não substitui autorização. Não propague estado transacional pai nem confirmação para o filho.
- O MCP_GATEWAY_AGENT_ID é por processo; o laboratório compartilha identidade técnica. Para ACL por perfil use processos separados ou implemente identidade segura por chamada.
- Defina orçamento de latência ponta a ponta: o timeout HTTP de 150 s é por operação, não deadline total; readiness + POST podem exceder o timeout do canal. Configure deadline total, cancelamento e circuit breaker em produção.
- Não repita POST após timeout sem consultar estado; implemente idempotência durável, reconciliação e correlação por tenant/sessão/mensagem. O evento orchestrator.delegation registra alvo, status e IDs; não é prova de commit.
- Proteja checkpoints e dados pessoais, teste isolamento e concorrência. Para troca de domínio, agregação, streaming, confirmação distribuída ou compensação, projete contratos explícitos antes de estender o grafo.


### Roteamento híbrido

Defina `mode: hybrid` em `config/orchestrator.yaml` e configure o perfil `supervisor` no `llm_profiles.yaml` do orquestrador. A LLM é acionada apenas sem vínculo e sem correspondências por keywords; múltiplos matches geram clarificação. A resposta deve ser um ID permitido. Consulte o capítulo 17 do Developer Guide para YAML completo, fluxo, configuração do provider, testes e customização do workflow.

## Implementação e testes
- [Developer 17](../developer/pt/17_orquestracao_de_agentes.md)
- [Lab](../../Tuning-Performance/Orchestrator_Agent/README_pt.md)

---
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
![Lab architecture](../../Tuning-Performance/Orchestrator_Agent/diagrams/architecture.svg)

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
- [Developer 17](../developer/en/17_agent_orchestration.md)
- [Lab](../../Tuning-Performance/Orchestrator_Agent/README.md)
