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

## Saga transacional com compensação

O runtime compartilhado do framework executa workflows determinísticos em modo Saga. A operação lógica continua exigindo confirmação explícita; o runtime então executa as etapas MCP configuradas e, se uma falhar, chama os serviços compensatórios em ordem inversa. Ative `ENABLE_TRANSACTIONAL_WORKFLOWS=true` e configure `WORKFLOWS_PATH=./workflows`. O fluxo de demonstração `checkout_saga` e as ferramentas `reserve_inventory`, `release_inventory`, `charge_payment`, `refund_payment` e `validate_checkout` estão incluídos neste template.

Para selecionar a Saga em `config/tool_policies.yaml`, use `execution.mode: saga` e aponte para o workflow. Tools de compensação devem ser `internal`, não pedir confirmação e aceitar uma chave de idempotência. O servidor MCP de varejo incluído demonstra reserva, cobrança, estorno e liberação; ele mantém estado somente em memória. Em produção, implemente idempotência e estado duráveis nos serviços de negócio e configure persistência/checkpoint compatível com sua política operacional.

Consulte [Workflows transacionais avançados](../../../../../../docs/developer/pt/13_workflows_transacionais_avancados.md) para o contrato, recuperação e limites operacionais.
