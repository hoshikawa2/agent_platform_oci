# Template 2 — Retail/E-commerce: Pedidos + Suporte

Este template demonstra outro uso do mesmo framework, com dois agentes diferentes:

- `OrdersAgent`: status de pedido, entrega, troca, devolução e rastreamento.
- `SupportAgent`: problemas de acesso, cadastro, pagamento, cupom e atendimento geral.

A ideia é mostrar que o framework não é dependente de telecom. O desenvolvedor troca apenas:

- intents em `routing.yaml`;
- prompts dos agentes;
- tools de negócio;
- estados do workflow.

O core de LangGraph, guardrails, judges, supervisor, Langfuse, OCI Generative AI e sessão permanece igual.

## Saga transacional com compensação

O runtime compartilhado do framework executa workflows determinísticos em modo Saga. A operação lógica continua exigindo confirmação explícita; o runtime então executa as etapas MCP configuradas e, se uma falhar, chama os serviços compensatórios em ordem inversa. Ative `ENABLE_TRANSACTIONAL_WORKFLOWS=true` e configure `WORKFLOWS_PATH=./workflows`. O fluxo de demonstração `checkout_saga` e as ferramentas `reserve_inventory`, `release_inventory`, `charge_payment`, `refund_payment` e `validate_checkout` estão incluídos neste template.

Para selecionar a Saga em `config/tool_policies.yaml`, use `execution.mode: saga` e aponte para o workflow. Tools de compensação devem ser `internal`, não pedir confirmação e aceitar uma chave de idempotência. O servidor MCP de varejo incluído demonstra reserva, cobrança, estorno e liberação; ele mantém estado somente em memória. Em produção, implemente idempotência e estado duráveis nos serviços de negócio e configure persistência/checkpoint compatível com sua política operacional.

Consulte [Workflows transacionais avançados](../../../../../docs/developer/pt/13_workflows_transacionais_avancados.md) para o contrato, recuperação e limites operacionais.
