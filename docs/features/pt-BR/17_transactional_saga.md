# Saga transacional com compensação

> Feature do `agent_framework_oci` — guia em português.

**Implementação principal:** `workflows/models.py`, `workflows/runtime.py`, `workflows/tool_executor.py`, `runtime/agent_runtime.py`.

### 1. O que é e quando usar

Use Saga quando uma única operação de negócio confirmada requer vários efeitos independentes, como reservar estoque e cobrar pagamento. Diferentemente de um workflow determinístico comum, a Saga define operações compensatórias para etapas previamente concluídas. Não é uma transação distribuída de banco de dados. Não se aplica a uma simples consulta read-only nem substitui a consistência dos serviços de domínio.

### 2. Como se integra ao agente

```text
Routing / intent → coleta de parâmetros → confirmação
 → policy da tool transacional → WorkflowToolExecutor → Saga versionada
 → etapas MCP → sucesso ou compensação em ordem inversa → evidência → resposta
```

O LLM pode extrair parâmetros ou compor a resposta; o framework controla sequência do workflow, gate de confirmação e ordem de compensação. O domínio controla os efeitos, a idempotência e a semântica da compensação. O exemplo roteia `retail_checkout` para `orders_agent`.

### 3. Como habilitar o exemplo

1. Suba o servidor MCP de varejo e o backend conforme o tutorial existente. Verifique o servidor `retail` em `config/mcp_servers.yaml` e as tools habilitadas no catálogo `config/tools.yaml`.
2. No `.env` local do backend, ajuste os valores a seguir, preservando endpoints, credenciais e perfis LLM locais.

```dotenv
ENABLE_TRANSACTIONAL_WORKFLOWS=true
WORKFLOWS_PATH=./workflows
```

3. Mescle a entrada a seguir sob `tool_policies` de `config/tool_policies.yaml` (não substitua o restante do arquivo).

```yaml
tool_policies:
  concluir_checkout:
    operation_type: transactional
    require_confirmation: true
    requires: [cart_id, amount]
    execution:
      mode: saga
      workflow: checkout_saga
      version: active
```

4. Registre a operação lógica `concluir_checkout` na rota/catálogo e os parâmetros obrigatórios `cart_id` e `amount`. `reserve_inventory` e `charge_payment` são transacionais; `release_inventory`, `refund_payment` e `validate_checkout` são internas e não exigem confirmação. Não exponha tools de execução isolada para seleção de intent. O runtime valida as políticas MCP antes da execução Saga.
5. Coloque o YAML abaixo em `workflows/checkout_saga.v1.yaml`. Em `checkout_saga.active.yaml` defina `version: 1`.

### 4. Definição completa do workflow

Esta é a definição demonstrativa distribuída no pacote, não pseudocódigo.

```yaml
name: checkout_saga
version: 1
start: reserve
saga:
  enabled: true
  failure_strategy: compensate
nodes:
  - id: reserve
    action: mcp_tool
    side_effect: true
    input:
      tool_name: reserve_inventory
      arguments:
        cart_id: $.input.cart_id
        idempotency_key: $.saga.current_step.idempotency_key
    compensation:
      action: mcp_tool
      retry: 2
      input:
        tool_name: release_inventory
        arguments:
          reservation_id: $.nodes.reserve.result.reservation_id
          idempotency_key: $.saga.current_compensation.idempotency_key
  - id: charge
    action: mcp_tool
    side_effect: true
    input:
      tool_name: charge_payment
      arguments:
        cart_id: $.input.cart_id
        amount: $.input.amount
        idempotency_key: $.saga.current_step.idempotency_key
    compensation:
      action: mcp_tool
      retry: 2
      input:
        tool_name: refund_payment
        arguments:
          payment_id: $.nodes.charge.result.payment_id
          idempotency_key: $.saga.current_compensation.idempotency_key
  - id: validate
    action: mcp_tool
    input:
      tool_name: validate_checkout
      arguments:
        cart_id: $.input.cart_id
        simulate_rejection: $.input.simulate_rejection
edges:
  - from: reserve
    to: charge
  - from: charge
    to: validate
  - from: validate
    to: END
```

### 5. Teste de sucesso e falha forçada

Use novos IDs de carrinho e sessões novas no ambiente demo, nunca produção. Envie `Concluir checkout do carrinho TESTE-SAGA-001 no valor de 10` e confirme com `sim` somente quando solicitado. Esperado: reserve, charge, validate, então `status=COMPLETED` e `saga.status=SUCCEEDED`.

Para rollback, use `Concluir checkout do carrinho TESTE-SAGA-002-FORCE-FAIL no valor de 10` e confirme. A validação demo gera erro para o sufixo `-FORCE-FAIL` (ou `simulate_rejection=true`). Esperado: reserva → cobrança → validação rejeitada → estorno → liberação; workflow `FAILED`, Saga `COMPENSATED`. `retry: 2` significa até três tentativas compensatórias, não duas.

### 6. Como comprovar o resultado na observabilidade

Localize `IC.TRANSACTIONAL_WORKFLOW_STARTED` e o terminal `IC.TRANSACTIONAL_WORKFLOW_COMPLETED`/`IC.TRANSACTIONAL_WORKFLOW_FAILED` pelo mesmo execution ID e trace. Examine `saga_status`, `saga_failed_step`, `saga_completed_steps`, `saga_compensation_trace` e `saga_compensation_errors`. Um workflow falho pode estar integralmente compensado, ter falhado antes da compensação ou esgotado uma compensação. `FAILED` sozinho não é evidência suficiente. Confira resultados MCP de `refund_payment` (`REFUNDED`) e `release_inventory` (`RELEASED`) e os registros de domínio. `ALREADY_ABSENT` é o retorno explícito de ausência do demo e deve ser interpretado com a evidência do domínio. No sucesso a Saga usa `SUCCEEDED`, não um evento separado `COMMITTED`.

### 7. Checklist de falha e produção

- Teste ausência de confirmação, tool ausente/policy inválida, falha em etapa direta, rejeição final e falha injetada de compensação. Confirme que as compensações restantes são tentadas mesmo se uma falhar.
- Uma etapa falha que possivelmente aplicou efeito remoto não entra automaticamente em `completed_steps`. Reconcilie resultado incerto pela chave de idempotência antes de retry ou compensação manual. Não reenvie `sim` indiscriminadamente.
- O demo usa dicionários locais ao processo e IDs estáveis com hash; não é serviço de negócio durável. Persista chaves de idempotência, estado de negócio, evidências e checkpoints em produção. Defina responsabilidade pela recuperação, escalonamento manual e teste após restart.
- Action de domínio ausente (ex.: `validar_pedido` no workflow de devolução separado) é problema de registro/import, não de compensação Saga nem de KBDB. Ver [correção de registro](../../../FIX_WORKFLOW_ACTION_REGISTRATION.md).

### 8. Referências no repositório

- [SPEC-021 — Saga Transacional](../../../specs/SPEC-021-Transactional-Saga.md) · [Timeout e resiliência](18_timeouts_and_resilience.md) · [Idempotência durável](12_durable_idempotency.md) · [Recuperação de erro](10_workflow_error_recovery.md).
- [Routing](../../../templates/agent_template_backend/config/routing.yaml), [catálogo](../../../templates/agent_template_backend/config/tools.yaml), [policy](../../../templates/agent_template_backend/config/tool_policies.yaml), [versão ativa](../../../templates/agent_template_backend/workflows/checkout_saga.active.yaml), [definição](../../../templates/agent_template_backend/workflows/checkout_saga.v1.yaml).
- [Serviços MCP demo](../../../mcp/servers/retail_mcp_server/saga_services.py), [runtime de workflow](../../../libs/agent_framework/src/agent_framework/workflows/runtime.py), [executor de policies](../../../libs/agent_framework/src/agent_framework/workflows/tool_executor.py), [runtime do agente](../../../libs/agent_framework/src/agent_framework/runtime/agent_runtime.py), [modelo de workflow](../../../libs/agent_framework/src/agent_framework/workflows/models.py).
- [Workflow no backend EN](../../../templates/agent_template_backend_en/workflows/checkout_saga.v1.yaml), [exemplo de tuning determinístico](../../../Tuning-Performance/Deterministic_Transactional_Workflow/agent_template_backend/workflows/checkout_saga.v1.yaml).
- [English guide](../en/17_transactional_saga.md) · [Índice de features](README.md).
