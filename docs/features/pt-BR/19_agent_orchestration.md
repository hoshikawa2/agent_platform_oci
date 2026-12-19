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
![Arquitetura do laboratório](../../../Tuning-Performance/Orchestrator_Agent/diagrams/architecture.svg)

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
- [Developer 17](../../developer/pt/17_orquestracao_de_agentes.md)
- [Lab](../../../Tuning-Performance/Orchestrator_Agent/README_pt.md)
