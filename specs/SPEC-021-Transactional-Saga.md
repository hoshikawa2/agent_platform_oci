# SPEC-021 — Saga Transacional

**Escopo:** runtime de workflows, políticas de tools, catálogo MCP, execução compensatória e evidência. Esta especificação descreve a implementação presente no pacote de 02/12/2026; requisitos de produção adicionais são identificados separadamente.

## 1. Contratos e responsabilidades

- O roteador seleciona a intenção `retail_checkout` e o `orders_agent` no exemplo. A tool lógica `concluir_checkout` recolhe `cart_id` e `amount` e requer confirmação explícita.
- O runtime usa `execution.mode: saga` em `config/tool_policies.yaml`; `WorkflowToolExecutor` resolve a versão ativa ou a versão numérica e valida `saga.enabled`, a política transacional, `confirmed is True` e as tools referenciadas. Não substitui uma confirmação por inferência do LLM.
- `WorkflowDefinition` contém `saga.enabled`, `saga.failure_strategy: compensate`, `nodes`, `edges`, `side_effect` e `compensation`. Uma etapa marcada com efeito colateral exige compensação; grafos Saga não admitem ciclos. Retry é uma propriedade da etapa, não um ciclo no grafo.
- A action `mcp_tool` é do framework. Actions de domínio usam o registro de actions. As tools compensatórias devem estar ativas, ser `internal` e não exigir nova confirmação. Etapas MCP de escrita precisam ser `transactional` ou `internal`.
- A execução recebe autoridade de confirmação do workflow pai em `runtime_context.workflow_authorization`; o runtime propaga `confirmed` para chamadas internas que a exigem. O serviço de domínio deve preservar autorização, idempotência e consistência de negócio.

## 2. Fluxo e estado

```text
Intent → tool lógica → coleta → confirmação explícita
 → WorkflowToolExecutor → validação do catálogo e definição
 → reserve → charge → validate → SUCCEEDED
                              └→ erro → ROLLING_BACK
                                 → refund → release
                                 → COMPENSATED / COMPENSATION_FAILED
```

A sequência inversa acima corresponde à falha de `validate` após reserva e cobrança bem-sucedidas. O rollback percorre somente etapas com compensação registradas em `completed_steps`, em ordem inversa. Se `charge` falhar antes de ser registrada como concluída, apenas `reserve` é compensada. `ok: false` ou exceção após as tentativas configuradas pode iniciar compensação. Cada compensação admite `retry + 1` tentativas; a falha de uma não impede a tentativa das restantes.

| Campo | Semântica |
|---|---|
| `workflow_execution_id` / `execution_id` | Identidade da execução; o runtime usa `execution_id` como `thread_id` do workflow LangGraph |
| `workflow_name`, `workflow_version` | Identificação e versão resolvida |
| `saga.status` | `RUNNING`, `ROLLING_BACK`, `SUCCEEDED`, `COMPENSATED`, `COMPENSATION_FAILED` |
| `saga.completed_steps` | Etapas concluídas que possuem compensação |
| `saga.current_step`, `saga.current_compensation` | Etapa/fase e chave de idempotência |
| `saga.failed_step`, `saga.error` | Causa original |
| `saga.compensation_trace`, `saga.compensation_errors` | Resultado por etapa e erros de compensação |
| `WorkflowRunResult.status` | `COMPLETED` no sucesso; `FAILED` após rollback, mesmo quando compensado |

A chave de idempotência é SHA-256 de `execution_id:workflow_name:workflow_version:step_id:phase`, com fases `forward` e `compensate`. Ela permanece estável na mesma execução/etapa/fase. Uma nova execução gera outra chave; não confundir retry com nova compra.

## 3. Configuração

No template, habilitar `ENABLE_TRANSACTIONAL_WORKFLOWS=true` e `WORKFLOWS_PATH=./workflows`. A definição está em `checkout_saga.v1.yaml`; `checkout_saga.active.yaml` aponta para a versão 1. A política `concluir_checkout` usa `version: active`. Catálogo, routing, mapping e servidor MCP devem estar alinhados. O exemplo executável encontra-se no [guia de implementação](../docs/features/pt-BR/17_transactional_saga.md).

## 4. Observabilidade e contrato de resultado

O runtime emite `IC.TRANSACTIONAL_WORKFLOW_STARTED` e `IC.TRANSACTIONAL_WORKFLOW_COMPLETED` ou `IC.TRANSACTIONAL_WORKFLOW_FAILED`. O evento terminal inclui `execution_mode`, `execution_id`, `workflow_name`, `workflow_version`, `status`, `error` e, quando disponível, `saga_status`, `saga_failed_step`, `saga_completed_steps`, `saga_compensation_trace`, `saga_compensation_errors`. Correlacionar com `request_id`, `trace_id`, `session_id`, `message_id` e evidências MCP. O estado de compensação também é exposto em `saga_execution` e no `workflow_state.saga` do resultado. Não exigir eventos IC individuais chamados `COMPENSATED` ou `COMMITTED`: estes não são o contrato do código atual. Um `FAILED` isolado não prova estorno ou liberação.

## 5. Limites e requisitos de produção

Saga é compensação semântica, não rollback ACID distribuído. O exemplo MCP guarda reservas e pagamentos em memória. Para produção, persistir idempotência, efeitos e evidências, configurar checkpoints duráveis, reconciliar efeitos de resultado desconhecido (timeout após envio, falha de processo ou de rede) antes de repetir/compensar e encaminhar falhas de compensação para recuperação operacional. A versão atual não demonstra compensação automática do passo cujo efeito ocorreu mas não foi registrado como concluído, nem recuperação garantida após queda em qualquer instante. Não tratar timeout de transporte como prova de não execução. Não usar analytics best-effort como registro financeiro.

## 6. Critérios de aceite

| Cenário | Resultado a validar |
|---|---|
| Sem confirmação | Saga não inicia; nenhuma escrita |
| Definição inválida / tool desativada | Falha de validação; não iniciar efeitos |
| Reserva, cobrança e validação OK | `COMPLETED` / `SUCCEEDED`; nenhuma compensação |
| Validação rejeita após cobrança | `FAILED` / `COMPENSATED`; refund antes de release |
| Compensação esgota tentativas | `FAILED` / `COMPENSATION_FAILED`; erros e tentativas registrados |
| Repetição dentro da mesma execução | Chave estável por etapa/fase; serviço idempotente |
| Timeout de efeito desconhecido | Sem declaração de sucesso/rollback sem confirmação do serviço; reconciliação exigida em produção |

## 7. Referências

- [Workflow runtime](../libs/agent_framework/src/agent_framework/workflows/runtime.py), [modelos](../libs/agent_framework/src/agent_framework/workflows/models.py), [executor de policies](../libs/agent_framework/src/agent_framework/workflows/tool_executor.py), [runtime do agente](../libs/agent_framework/src/agent_framework/runtime/agent_runtime.py).
- [Workflow de exemplo](../templates/agent_template_backend/workflows/checkout_saga.v1.yaml), [políticas](../templates/agent_template_backend/config/tool_policies.yaml), [serviços MCP demo](../mcp/servers/retail_mcp_server/saga_services.py).
- [SPEC-002 — Runtime](SPEC-002-Agent-Runtime.md), [SPEC-004 — MCP](SPEC-004-MCP-Gateway.md), [SPEC-007 — Observabilidade](SPEC-007-Observability.md), [SPEC-022 — Timeout e resiliência](SPEC-022-Timeouts-and-Resilience.md).
- [English version](en/SPEC-021-Transactional-Saga.md) · [Índice de SPECs](README.md).
