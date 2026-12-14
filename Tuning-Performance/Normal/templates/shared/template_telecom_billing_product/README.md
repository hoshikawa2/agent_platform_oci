# Template 1 — Telecom: Faturas + Produtos

Este template demonstra dois agentes especializados:

- `BillingAgent`: dúvidas de fatura, cobrança, vencimento e segunda via.
- `ProductAgent`: dúvidas de plano, pacote, VAS, roaming e benefícios.

O roteamento é definido por `config/routing.yaml` e usa:

1. política por estado;
2. keywords/intents;
3. LLM router opcional;
4. fallback.

Use este template quando o atendimento tiver domínios de negócio separados mas precisar manter uma única sessão conversacional.

## Saga transacional com compensação

O runtime compartilhado do framework executa workflows determinísticos em modo Saga. A operação lógica continua exigindo confirmação explícita; o runtime então executa as etapas MCP configuradas e, se uma falhar, chama os serviços compensatórios em ordem inversa. Ative `ENABLE_TRANSACTIONAL_WORKFLOWS=true` e configure `WORKFLOWS_PATH=./workflows`. O fluxo de demonstração `checkout_saga` e as ferramentas `reserve_inventory`, `release_inventory`, `charge_payment`, `refund_payment` e `validate_checkout` estão incluídos neste template.

Para selecionar a Saga em `config/tool_policies.yaml`, use `execution.mode: saga` e aponte para o workflow. Tools de compensação devem ser `internal`, não pedir confirmação e aceitar uma chave de idempotência. O servidor MCP de varejo incluído demonstra reserva, cobrança, estorno e liberação; ele mantém estado somente em memória. Em produção, implemente idempotência e estado duráveis nos serviços de negócio e configure persistência/checkpoint compatível com sua política operacional.

Consulte [Workflows transacionais avançados](../../../../../docs/developer/pt/13_workflows_transacionais_avancados.md) para o contrato, recuperação e limites operacionais.
