# Workflows transacionais determinísticos e Saga

## Objetivo

O framework passa a oferecer um executor genérico de transações multi-etapas usando LangGraph como detalhe interno. O LLM permanece responsável por interpretação, roteamento, clarification e preparação da confirmação. Depois da confirmação explícita, passos críticos podem ser executados por um grafo determinístico, auditável e versionado.

## Separação de responsabilidades

O framework fornece carregamento, validação, compilação, cache, execução, retry por nó e integração com `tool_policies.yaml`. O projeto do agente mantém os YAMLs do domínio e as actions que chamam APIs ou MCPs.

```text
LLM/router -> clarification -> transactional confirmation
           -> WorkflowToolExecutor -> WorkflowRuntime/LangGraph
           -> actions de domínio -> APIs/MCP
```

## Política

```yaml
tool_policies:
  solicitar_devolucao:
    operation_type: transactional
    require_confirmation: true
    requires: [order_id, reason]
    execution:
      mode: workflow
      workflow: devolucao_pedido
      version: active
```

`direct_tool` é o padrão e mantém compatibilidade. `workflow` ativa o executor determinístico. `saga` ativa o mesmo runtime com compensações em caso de falha. `agent` fica reservado para orquestrações não determinísticas explicitamente autorizadas.

## Arquivos e versionamento

```text
workflows/devolucao_pedido.active.yaml   # version: 1
workflows/devolucao_pedido.v1.yaml       # definição imutável
```

Uma execução resolve a versão ativa no início. Para reprodutibilidade, integrações persistentes devem guardar `workflow_name`, `workflow_version` e `execution_id`.

## Actions

```python
from agent_framework.workflows import workflow_action

@workflow_action("registrar_devolucao")
async def registrar_devolucao(params: dict, state: dict) -> dict:
    return {"protocol": "...", "status": "REQUESTED"}
```

As actions devem ser idempotentes quando causarem efeitos externos. O framework aceita `retry` por nó, mas retry seguro depende de chave idempotente no serviço de destino.

## Condições suportadas

Cada edge aceita `path` JSON-like (`$.input...` ou `$.nodes...`) e um operador: `equals`, `not_equals`, `exists` ou `in`. Transições críticas não são escolhidas por LLM.

## Uso programático

```python
from agent_framework.workflows import FileWorkflowRepository, WorkflowRuntime

runtime = WorkflowRuntime(FileWorkflowRepository(settings.WORKFLOWS_PATH))
result = await runtime.arun("devolucao_pedido", payload)
```

Para integração com policy:

```python
from agent_framework.workflows import WorkflowToolExecutor

executor = WorkflowToolExecutor(runtime)
result = await executor.execute_from_policy(
    tool_name=tool_name,
    arguments=arguments,
    policy=resolved_policy,
)
```

Quando o retorno for `None`, a aplicação continua pelo caminho legado `direct_tool`.

## Saga para operações distribuídas

Use Saga quando uma operação atravessa serviços sem transação ACID compartilhada. A policy seleciona `execution.mode: saga`; a operação lógica deve ser `transactional`, exigir confirmação explícita e apontar para workflow com `saga.enabled: true`. Cada etapa que altera estado declara `side_effect: true` e uma compensação. Após falha, o runtime tenta as compensações das etapas concluídas em ordem inversa.

O framework fornece a action MCP genérica `mcp_tool`. Ela dispensa código Python de cola para chamadas MCP; cada serviço de domínio continua implementando a operação e sua compensação. `tool_name` é estático no YAML e `arguments` aceita valores do estado por paths `$.input.*`, `$.nodes.<id>.result.*` e chaves de idempotência do Saga.

```yaml
# tool_policies.yaml
concluir_checkout:
  operation_type: transactional
  require_confirmation: true
  requires: [cart_id, amount]
  execution: {mode: saga, workflow: checkout_saga, version: active}
```

```yaml
# workflows/checkout_saga.v1.yaml
name: checkout_saga
version: 1
start: reserve
saga: {enabled: true, failure_strategy: compensate}
nodes:
  - id: reserve
    action: mcp_tool
    side_effect: true
    input:
      tool_name: reserve_inventory
      arguments: {cart_id: $.input.cart_id, idempotency_key: $.saga.current_step.idempotency_key}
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
      arguments: {cart_id: $.input.cart_id, simulate_rejection: $.input.simulate_rejection}
edges:
  - {from: reserve, to: charge}
  - {from: charge, to: validate}
  - {from: validate, to: END}
```

O executor valida no catálogo todas as ferramentas declaradas. Escritas precisam ser `transactional` ou `internal`; compensações precisam ser `internal` e não exigir confirmação, pois são chamadas pelo runtime sob a autorização confirmada da operação lógica. Cadastre os parâmetros e políticas das ferramentas em `config/tools.yaml` e `config/tool_policies.yaml`. Mantenha as ferramentas internas sem palavras-chave de seleção para que não sejam oferecidas como ações diretas ao usuário.

Retries do nó ocorrem antes da compensação. O runtime passa chaves determinísticas em `$.saga.current_step.idempotency_key` e `$.saga.current_compensation.idempotency_key`; os serviços devem persistir seus efeitos e essas chaves de forma durável. Estado de demonstração do retail MCP server é em memória, portanto reiniciar o processo apaga os registros e não oferece garantias de produção.

A falha de um passo retorna `status: FAILED` e mantém `saga.status` como `COMPENSATED` ou `COMPENSATION_FAILED`, além de `failed_step`, `compensation_trace` e erros para reconciliação. `COMPENSATION_FAILED` exige ação operacional. Uma Saga não cria atomicidade distribuída, não substitui autorização/guardrails e não desfaz automaticamente efeitos de resultado ambíguo. Em produção, use checkpointer persistente, serviços idempotentes e fluxo de reconciliação.

## Produção

Antes de habilitar em produção, configure checkpointer persistente, idempotência nas actions, autorização, timeout na camada de integração e telemetria com `transaction_id`, `workflow_execution_id`, versão, nó e tentativa. O runtime não transforma automaticamente uma API não idempotente em uma operação segura.
