# Agentes do Template Backend Enterprise

Os arquivos desta pasta preservam a estrutura real esperada pelo workflow, mas
não executam lógica de negócio pronta.

Cada agente mostra:

- como emitir IC;
- como emitir NOC;
- como emitir GRL;
- como coletar MCP via `_collect_tool_context()`;
- como recuperar RAG via `_retrieve_rag_context()`;
- onde chamar LLM/cache.

A implementação original do exemplo está comentada no fim de cada arquivo.

## Transactional Saga with compensation

The shared framework runtime executes deterministic workflows in Saga mode. The logical operation still requires explicit confirmation; the runtime then executes the configured MCP steps and, on failure, invokes compensation services in reverse order. Set `ENABLE_TRANSACTIONAL_WORKFLOWS=true` and `WORKFLOWS_PATH=./workflows`. The `checkout_saga` demo and its `reserve_inventory`, `release_inventory`, `charge_payment`, `refund_payment`, and `validate_checkout` tools are included in this template.

Select the Saga in `config/tool_policies.yaml` with `execution.mode: saga` and the workflow name. Compensation tools must be `internal`, require no confirmation, and accept an idempotency key. The included retail MCP server demonstrates reservation, charge, refund, and release with in-memory state only. For production, implement durable idempotency and business state in the domain services and configure persistence/checkpointing to match your operational policy.

See [Advanced transactional workflows](../../../../docs/developer/en/13_advanced_transactional_workflows.md) for the contract, recovery, and operational limits.
